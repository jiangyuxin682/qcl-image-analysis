"""Offline comparison. Run from the repository root with PYTHONPATH=src.
No acquisition code is executed. The input data and app settings stay unchanged.
"""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import fft
from scipy import ndimage as ndi

from qcl_analysis.absorbance import calculate_absorbance, calculate_r0
from qcl_analysis.baseline import correct_absorbance_baselines
from qcl_analysis.flat_field import polynomial_flat_field
from qcl_analysis.injection import _metrics
from qcl_analysis.io import load_qcl_csv
from qcl_analysis.roi import ROI

OUT = Path("outputs/biresonant_filter_study/final")
CROP = ROI(35, 268, 12, 245)
BACKGROUND = ROI(70, 113, 159, 191)
TARGET = ROI(36, 46, 17, 26)
METHODS = ("Original", "A", "B", "C", "D", "E")
WIDTHS = (2, 3, 5, 8, 12, 18, 30)
GRID = (0.116, 0.253, 0.369)
PAD = 16
FC = 0.25
ORDER = 2
AMP = 0.02
SEED = 414
N = 10


def load(config):
    c = json.loads(Path(config).read_text())
    gold = ROI(**c["gold_roi"])
    images = {}
    scale = {}
    for w in c["bands"]:
        candidates = list(Path(c["path"]).glob(f"lineScan_{w}_0invcm.csv"))
        if len(candidates) != 1:
            raise ValueError(f"Expected a unique file for {w}")
        raw = load_qcl_csv(candidates[0])
        if raw.shape != (260, 320):
            raise ValueError("Check the fixed ROIs for this scan.")
        scale[w] = float(np.median(raw[gold.as_slices()]))
        images[w] = raw[CROP.as_slices()] / scale[w]
    refs = {int(w): v for w, v in c["mapping"].items()}
    return images, refs, scale, c


def regions(shape, halfwidth):
    fy, fx = np.meshgrid(*[abs(fft.fftfreq(n)) for n in shape], indexing="ij")

    # Region definitions are fixed across outcomes. Include both signs and the Nyquist edge.
    def near(x, c):
        return abs(x - c) <= halfwidth

    def grid(x):
        return np.logical_or.reduce([near(x, c) for c in GRID])

    return {
        "vertical": grid(fx) & near(fy, 0),
        "horizontal": grid(fy) & near(fx, 0),
        "alternating": (grid(fx) | near(fx, 0)) & near(fy, 0.5),
        "cross": (near(fx, 0.369) & near(fy, 0.116))
        | (near(fy, 0.369) & near(fx, 0.116)),
    }


def parity_component(a, y0):
    """Remove the slowly varying alternating envelope of coherent X carriers.
    Require forward/return coherence, local prominence in the alternating
    component and a nearby common-mode peak. No whole rows are shifted.
    """
    h, w = a.shape
    n = h // 2
    sign = 1 - 2 * ((np.arange(h) + y0) % 2)
    freq = fft.rfftfreq(w)
    z = fft.rfft((a - a.mean(axis=1, keepdims=True)) * np.hanning(w), axis=1)
    forward, backward = z[: 2 * n : 2], z[1 : 2 * n : 2]
    if y0 % 2:
        forward, backward = backward, forward
    coherence = abs((forward.conj() * backward).sum(axis=0)) / (
        np.linalg.norm(forward, axis=0) * np.linalg.norm(backward, axis=0) + 1e-20
    )
    candidates = np.flatnonzero(
        np.logical_or.reduce([abs(freq - f) < 0.018 for f in GRID])
    )
    ring = candidates[:, None] + np.r_[-12:-5, 6:13]

    def prominence(v):
        rms = np.sqrt(np.mean(abs(v) ** 2, axis=0))
        return rms[candidates] / (np.median(rms[ring], axis=1) + 1e-14)

    def ramp(v, lo, hi):
        return np.clip((v - lo) / (hi - lo), 0, 1)

    common = ndi.maximum_filter1d(prominence(forward + backward), size=3)
    ratio = prominence(forward - backward)
    gain = (
        ramp(coherence[candidates], 0.75, 0.95)
        * ramp(common, 1.1, 2)
        * ramp(ratio, 1.2, 3)
    )
    # Reduce endpoint leakage before estimating complex envelopes on full rows.
    slope = (a[:, -6:].mean(axis=1) - a[:, :6].mean(axis=1)) / (w - 6)
    detrended = a - slope[:, None] * np.arange(w)
    src = fft.rfft(detrended, axis=1)
    demod = src[:, candidates] * sign[:, None]
    envelope = ndi.gaussian_filter1d(demod, sigma=6, axis=0, mode="mirror")
    narrow = np.zeros_like(src)
    narrow[:, candidates] = envelope * gain[None, :] * sign[:, None]
    return fft.irfft(narrow, n=w, axis=1), freq[candidates[gain > 0]]


class Filters:
    def __init__(self, shape):
        padded = tuple(n + 2 * PAD for n in shape)
        fy, fx = np.meshgrid(*[fft.fftfreq(n) for n in padded], indexing="ij")
        self.radius = np.hypot(fy, fx)
        self.target = np.logical_or.reduce(list(regions(padded, 0.028).values()))
        self.locations = np.where(self.target)
        y, x = self.locations
        dy, dx = np.mgrid[-8:9, -8:9]
        ring = (dx * dx + dy * dy >= 25) & (dx * dx + dy * dy <= 64)
        self.ring = (
            (y[:, None] + dy[ring]) % padded[0],
            (x[:, None] + dx[ring]) % padded[1],
        )
        self.watch = regions(shape, 0.018)
        self.watch["grid"] = np.logical_or.reduce(list(self.watch.values()))
        self.window = np.outer(*[np.hanning(n) for n in shape])

    def suppress(self, spectrum):
        """Local amplitude cap on narrow families, preserving complex phase."""
        amp = abs(spectrum)
        samples = amp[self.ring]
        median = np.median(samples, axis=1)
        mad = np.median(abs(samples - median[:, None]), axis=1)
        ceiling = median + 3 * 1.4826 * mad
        gain = np.ones_like(amp)
        gain[self.locations] = np.minimum(
            1, ceiling / np.maximum(amp[self.locations], 1e-20)
        )
        # A soft shoulder attenuates immediate leakage without widening the peak core.
        gain = np.minimum(gain, ndi.gaussian_filter(gain, 0.75, mode="wrap"))
        return spectrum * gain

    def run(self, a, fc=FC, order=ORDER, y0=CROP.y_min):
        def spec(b):
            return fft.fft2(np.pad(b, PAD, mode="reflect"))

        def inv(z):
            b = fft.ifft2(z).real[PAD:-PAD, PAD:-PAD]
            return b + (a.mean() - b.mean())

        gauss = np.exp2(-((self.radius / fc) ** 2))
        butter = 1 / (1 + (self.radius / fc) ** (2 * order))
        alt, freqs = parity_component(a, y0)
        raw = spec(a)
        clean = self.suppress(raw)
        other = self.suppress(spec(a - alt))
        return (
            {
                "Original": a,
                "A": inv(raw * gauss),
                "B": inv(raw * butter),
                "C": inv(clean * butter),
                "D": inv(clean),
                "E": inv(other * butter),
            },
            alt,
            freqs,
        )

    def power(self, a):
        z = abs(fft.fft2((a - a.mean()) * self.window)) ** 2
        return {
            k: np.sqrt(z[m].sum() / (a.size * (self.window**2).sum()))
            for k, m in self.watch.items()
        }


def flat_and_abs(a):
    flat = polynomial_flat_field(a, order=1, fitting="huber")
    b = flat.corrected
    assert np.isfinite(b).all() and b.min() > 0
    r0 = calculate_r0(b, BACKGROUND)
    return b, calculate_absorbance(b, r0), r0, flat.converged


def edge_stats(a, ref):
    # Projection on the unfiltered gradient at its strongest interior locations.
    def grad(im):
        smooth = ndi.gaussian_filter(im, 1.5)
        return np.array(np.gradient(smooth[8:-8, 8:-8]))

    g = grad(ref)
    f = grad(a)
    weights = np.sum(g * g, axis=0)
    mask = weights >= np.percentile(weights, 90)
    return 100 * np.sum((g * f)[:, mask]) / weights[mask].sum()


def assess(filt, images, refs):
    frames = {}
    stats = []
    parity = []
    for w, a in images.items():
        result, alt, freqs = filt.run(a)
        frames[f"parity_{w}"] = alt
        parity.append(
            {
                "band": w,
                "bins": len(freqs),
                "frequencies": " ".join(f"{f:.6f}" for f in freqs),
                "alternating_rms_pct": 100 * alt.std() / a.mean(),
            }
        )
        for m, z in result.items():
            assert abs(z.mean() - a.mean()) < 1e-10
            b, t, r0, converged = flat_and_abs(z)
            frames[f"filter_{m}_{w}"] = z
            frames[f"abs_{m}_{w}"] = t
            frames[f"flat_{m}_{w}"] = b
            stats.append(
                dict(
                    stage="filter",
                    band=w,
                    method=m,
                    r0=r0,
                    converged=converged,
                    removed_rms_pct=100 * (a - z).std() / a.mean(),
                    **filt.power(z),
                )
            )
    for m in METHODS:
        corrected = correct_absorbance_baselines(
            {w: frames[f"abs_{m}_{w}"] for w in images}, refs
        )
        for w in refs:
            z = corrected[w].corrected
            assert np.isfinite(z).all()
            frames[f"baseline_{m}_{w}"] = z
            ref = frames[f"baseline_Original_{w}"]
            bg = z[BACKGROUND.as_slices()]
            contrast = z[TARGET.as_slices()].mean() - bg.mean()
            stats.append(
                dict(
                    stage="baseline",
                    band=w,
                    method=m,
                    edge_pct=edge_stats(z, ref),
                    contrast=contrast,
                    background_sd=bg.std(ddof=1),
                    cnr=abs(contrast) / bg.std(ddof=1),
                    **filt.power(z),
                )
            )
    df = pd.DataFrame(stats)
    for key in (*filt.watch, "contrast"):
        original = df.groupby(["stage", "band"])[key].transform("first")
        df[key + "_pct"] = 100 * df[key] / original
    return frames, df, pd.DataFrame(parity)


def trials(filt, images, refs, frames, fc=FC, widths=WIDTHS):
    rng = np.random.default_rng(SEED)
    yy, xx = np.indices(next(iter(images.values())).shape)
    points = []
    while len(points) < N:
        y, x = rng.integers(48, 185, size=2)
        if x < 146 and y > 122:
            continue
        if all(np.hypot(x - X, y - Y) > 24 for Y, X in points):
            points.append((y, x))
    rows = []
    for w in refs:
        print("Injection", w, flush=True)
        for width in widths:
            for i, (y, x) in enumerate(points):
                r2 = (yy - y) ** 2 + (xx - x) ** 2
                disk = r2 <= (1.5 * width) ** 2
                signal = AMP * np.exp2(-4 * r2 / width**2)
                # Change one center at a time. Unchanged endpoint terms cancel in the difference.
                res, _, _ = filt.run(images[w] * 10 ** (-signal), fc=fc)
                for m, z in res.items():
                    _, absorb, _, _ = flat_and_abs(z)
                    delta = absorb - frames[f"abs_{m}_{w}"]
                    rows.append(
                        dict(
                            band=w,
                            method=m,
                            width_px=width,
                            trial=i,
                            y=y,
                            x=x,
                            **_metrics(delta, signal, r2, width),
                            outside_rms_pct=100
                            * np.sqrt(np.mean(delta[~disk] ** 2))
                            / AMP,
                        )
                    )
    return pd.DataFrame(rows)


def sensitivity(filt, images, refs, frames):
    """Vary the shared cutoff and check both a field and a synthetic control."""
    rows = []
    y, x = np.indices(next(iter(images.values())).shape)
    # Noiseless synthetic reference with compact and broad spots plus a smooth slope.
    spots = [(60, 130, 3), (78, 70, 5), (165, 94, 12), (128, 175, 24)]
    clean = (
        0.7
        + 0.00004 * x
        - sum(
            0.04 * np.exp2(-4 * ((x - i) ** 2 + (y - j) ** 2) / d**2)
            for i, j, d in spots
        )
    )
    synth = []
    for fc in (0.15, 0.20, 0.25, 0.30, 0.35):
        filtered = {w: filt.run(a, fc=fc)[0] for w, a in images.items()}
        for m in METHODS:
            absorb = {w: flat_and_abs(data[m])[1] for w, data in filtered.items()}
            corrected = correct_absorbance_baselines(absorb, refs)
            for w in refs:
                z = corrected[w].corrected
                if m == "C" and fc in (0.30, 0.35):
                    frames[f"baseline_C{round(100 * fc)}_{w}"] = z
                ref = frames[f"baseline_Original_{w}"]
                rows.append(
                    {
                        "cutoff": fc,
                        "method": m,
                        "band": w,
                        "grid_pct": 100
                        * filt.power(z)["grid"]
                        / filt.power(ref)["grid"],
                        "edge_pct": edge_stats(z, ref),
                    }
                )
        # Independent phase offsets and sub-bin frequencies. Known additive ground truth.
        for k in range(6):
            rng = np.random.default_rng(101 + k)
            p, q, r = rng.uniform(0, 2 * np.pi, 3)
            fx = 0.369 + rng.uniform(-0.006, 0.006)
            a = (
                clean
                + 0.009 * (-1.0) ** y * np.cos(2 * np.pi * fx * x + 0.028 * y + p)
                + 0.003 * np.cos(2 * np.pi * fx * x + q)
            )
            a += 0.002 * np.sin(2 * np.pi * 0.116 * x + r) + 0.003 * np.cos(
                2 * np.pi * 0.362 * y + p
            )
            a += rng.normal(0, 0.0004, size=a.shape)
            result, _, _ = filt.run(a, fc=fc)
            for m, z in result.items():
                err = (z - clean)[10:-10, 10:-10]
                synth.append(
                    {
                        "cutoff": fc,
                        "method": m,
                        "trial": k,
                        "fx": fx,
                        "rmse": np.sqrt(np.mean(err**2)),
                        "peak3_pct": 100 * (0.7 + 0.00004 * 60 - z[130, 60]) / 0.04,
                    }
                )
    return pd.DataFrame(rows), pd.DataFrame(synth)


def detail_sweep(filt, images, refs):
    """Match each injection with its own unperturbed filtered frame."""
    tables = []
    for fc in (0.30, 0.35):
        frames = {
            f"abs_{m}_{w}": flat_and_abs(z)[1]
            for w in refs
            for m, z in filt.run(images[w], fc=fc)[0].items()
        }
        table = trials(filt, images, refs, frames, fc, (2, 3, 5))
        tables.append(table.assign(cutoff=fc))
    return pd.concat(tables, ignore_index=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="data/biresonant.json")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    out = args.out
    out.mkdir(exist_ok=True, parents=True)
    images, refs, scale, c = load(args.config)
    filt = Filters(next(iter(images.values())).shape)
    frames, stats, parity = assess(filt, images, refs)
    stats.to_csv(out / "metrics.csv", index=False)
    parity.to_csv(out / "parity.csv", index=False)
    meta = {
        "pattern": c["pattern"],
        "mapping": refs,
        "gold": c["gold_roi"],
        "gold_medians": scale,
        "crop": asdict(CROP),
        "background": asdict(BACKGROUND),
        "target": asdict(TARGET),
        "cutoff": FC,
        "order": ORDER,
        "pad": PAD,
        "grid": GRID,
        "seed": SEED,
        "widths": WIDTHS,
        "positions": N,
        "peak": AMP,
    }
    (out / "settings.json").write_text(json.dumps(meta, indent=2))
    sensitivity_tables = sensitivity(filt, images, refs, frames)
    np.savez_compressed(out / "images.npz", **frames)
    for table, name in zip(sensitivity_tables, ["cutoffs", "synthetic"], strict=True):
        table.to_csv(out / f"{name}.csv", index=False)
    detail_sweep(filt, images, refs).to_csv(out / "detail_sweep.csv", index=False)
    data = trials(filt, images, refs, frames)
    data.to_csv(out / "injections.csv", index=False)
    data.groupby(["method", "width_px"]).median(numeric_only=True).drop(
        columns=["band", "trial", "x", "y"]
    ).to_csv(out / "recovery.csv")


if __name__ == "__main__":
    main()
