"""Spatial FFT inspection and quantitative processing diagnostics."""

import numpy as np
from scipy.ndimage import maximum_filter

from .fourier import fourier_spectrum


def band_settings(parameters, bands):
    """Each active assignment must be a partition of the configured bands."""
    output = {w: {s: parameters[s] for s in ("fourier", "rolling")} for w in bands}
    for stage, assignment in parameters.get("assignments", {}).items():
        mode = assignment["mode"]
        if stage not in ("fourier", "rolling") or mode not in (
            "global",
            "grouped",
            "individual",
        ):
            raise ValueError("Unknown processing assignment.")
        if mode == "global":
            continue
        seen = set()
        for g in assignment["groups"]:
            if not g["bands"] or (mode == "individual" and len(g["bands"]) != 1):
                raise ValueError(f"Check the bands assigned to each {stage} group.")
            for w in g["bands"]:
                if w in seen or w not in output:
                    raise ValueError(f"Duplicate or unknown {stage} band {w}.")
                seen.add(w)
                output[w][stage] = {**parameters[stage], **g["settings"]}
        if set(output) != seen:
            raise ValueError(
                f"Assign every {stage} band. Missing {sorted(set(output) - seen)}"
            )
    return output


def _prominence(a):
    """Robust z at wrapped 5x5 maxima against an annulus 3-5 bins away."""
    z = np.zeros_like(a)
    yy, xx = np.nonzero(
        (a == maximum_filter(a, 5, mode="wrap")) & (a > a.max() * 1e-12)
    )
    dy, dx = np.mgrid[-5:6, -5:6]
    ring = (dx**2 + dy**2 >= 9) & (dx**2 + dy**2 <= 25)
    for start in range(0, len(yy), 4096):
        i, j = yy[start : start + 4096], xx[start : start + 4096]
        neighbors = a[
            (i[:, None] + dy[ring]) % a.shape[0], (j[:, None] + dx[ring]) % a.shape[1]
        ]
        med = np.median(neighbors, axis=1)
        mad = np.median(abs(neighbors - med[:, None]), axis=1)
        z[i, j] = (a[i, j] - med) / np.maximum(
            1.4826 * mad, max(a.max() * 1e-10, 1e-20)
        )
    return z


def _sigma(line, idx):
    # Half-height crossings, in bins, converted to an equivalent Gaussian sigma.
    length = len(line)
    half = line[idx] / 2
    span = 0
    for direction in (-1, 1):
        for k in range(1, min(12, length // 2) + 1):
            prev = line[(idx + direction * (k - 1)) % length]
            cur = line[(idx + direction * k) % length]
            if cur <= half:
                span += k - 1 + (prev - half) / max(prev - cur, 1e-30)
                break
        else:
            span += min(12, length // 2)
    return max(0.65, span / 2.355) / length


def inspect_spectra(images, options, progress=lambda n: None):
    source = options.get("source", "single")
    direction = options.get("direction", "all")
    minimum = float(options.get("min_frequency", 0.025))
    threshold = float(options.get("prominence", 5))
    persistence = float(options.get("persistence", 70))
    axis = float(options.get("axis", 0.015))
    count = options.get("limit", 20)
    if (
        not 0 <= minimum < 0.71
        or not 0 <= axis < 0.5
        or not 0 <= threshold < np.inf
        or not 0 <= persistence <= 100
        or not isinstance(count, int)
        or not 1 <= count <= 200
    ):
        raise ValueError(
            "Check FFT frequency, axis tolerance, prominence, persistence and candidate count."
        )
    if source not in ("single", "mean", "median", "persistence") or not images:
        raise ValueError("Choose a valid FFT source with at least one included frame.")
    hits = np.zeros(images[0].shape, dtype=np.int32)
    total = np.zeros_like(hits, dtype=float)
    stack = []
    for n, image in enumerate(images, 1):
        spectrum, fy, fx = fourier_spectrum(image, window=options.get("window", True))
        magnitude = np.abs(spectrum) / image.size
        if options.get("normalize", True):
            scale = abs(image.mean())
            if scale <= np.finfo(float).tiny:
                raise ValueError("Cannot normalize an FFT with zero image mean.")
            magnitude /= scale
        total += magnitude
        if source == "median":
            stack.append(magnitude)
        hits += _prominence(magnitude) > threshold
        progress(n)
    amp = np.median(stack, axis=0) if stack else total / len(images)
    frequency = hits * 100.0 / len(images)
    z = _prominence(amp)
    Y, X = np.meshgrid(fy, fx, indexing="ij")
    radius = np.hypot(Y, X)
    horizontal = (abs(X) <= axis) & (abs(Y) > axis)
    vertical = (abs(Y) <= axis) & (abs(X) > axis)
    allowed = {
        "all": True,
        "horizontal": horizontal,
        "vertical": vertical,
        "axes": horizontal | vertical,
        "grid": (abs(X) > axis) & (abs(Y) > axis),
    }
    if direction not in allowed:
        raise ValueError("Unknown stripe direction.")
    ok = (
        (z > threshold)
        & (radius > minimum)
        & allowed[direction]
        & (frequency >= persistence)
    )
    # Include the negative Nyquist row/column, even when the partner is itself.
    ok &= (
        (Y > 0)
        | (((Y == 0) | (Y == -0.5)) & ((X > 0) | (X == -0.5)))
        | ((Y == -0.5) & (X == 0))
    )
    score = amp * (frequency / 100) if source != "single" else amp
    order = np.argsort(-score[ok], kind="stable")[:count]
    peaks = []
    for rank, (i, j) in enumerate(np.argwhere(ok)[order], 1):
        peaks.append(
            {
                "rank": rank,
                "iy": int(i),
                "ix": int(j),
                "fy": fy[i],
                "fx": fx[j],
                "amplitude": amp[i, j],
                "period_pixels": 1 / radius[i, j],
                "prominence": z[i, j],
                "persistence": frequency[i, j],
                "sigma_y": _sigma(amp[:, j], i),
                "sigma_x": _sigma(amp[i, :], j),
            }
        )
    display = frequency if source == "persistence" else np.log1p(amp * amp.size)
    return display, {
        "fy": fy,
        "fx": fx,
        "peaks": peaks,
        "frames": len(images),
        "source": source,
    }


def _difference_sd(a):
    diff = np.concatenate([np.diff(a, axis=i).ravel() for i in (0, 1)])
    diff = diff[np.isfinite(diff)]
    if not diff.size:
        return None
    return 1.4826 * np.median(abs(diff - np.median(diff))) / np.sqrt(2)


def _spatial_stats(a):
    """Grid variation, signal SD, slopes and RMS gradient (unclipped)."""
    y, x = np.indices(a.shape, dtype=float)
    finite = np.isfinite(a)
    values = a[finite]
    if not len(values):
        return {}
    xx = x[finite] / (a.shape[1] - 1)
    yy = y[finite] / (a.shape[0] - 1)
    dx, dy, _ = np.linalg.lstsq(
        np.column_stack([xx, yy, np.ones_like(xx)]), values, rcond=None
    )[0]
    med = np.median(values)
    tiles = [
        np.median(cell[np.isfinite(cell)])
        for row in np.array_split(a, min(8, len(a)))
        for cell in np.array_split(row, min(8, a.shape[1]), axis=1)
        if np.isfinite(cell).any()
    ]
    gx, gy = np.gradient(a)
    return {
        "mean": values.mean(),
        "sd": values.std(),
        # Median absolute deviation of first differences, scaled for iid
        # Gaussian noise. Structure and correlated noise also affect it.
        "noise_proxy_sd": _difference_sd(a),
        "gradient_rms": np.sqrt(np.nanmean(gx**2 + gy**2)),
        "x_slope": dx,
        "y_slope": dy,
        "tile_spread_pct": 100 * np.ptp(np.percentile(tiles, [5, 95])) / abs(med)
        if med
        else None,
    }


def diagnostics(image, out, flat, options):
    f = options["fourier"]
    axis = float(f.get("axis", 0.015))
    Y, X = np.meshgrid(out.fy, out.fx, indexing="ij")
    non_dc = (X != 0) | (Y != 0)
    zones = {
        "AC": non_dc,
        "horizontal": (abs(X) <= axis) & (abs(Y) > axis),
        "vertical": (abs(Y) <= axis) & (abs(X) > axis),
    }
    before, after = abs(out.spectrum_before), abs(out.spectrum_after)
    power = {}
    for name, region in zones.items():
        p, q = [np.sum(a[region] ** 2) / a.size**2 for a in (before, after)]
        power[name] = {
            "before": p,
            "after": q,
            "removed_pct": 100 * (1 - q / p) if p else None,
        }
    peaks = []
    rows = f.get("notches", [{"fy": y, "fx": x} for y, x in f.get("centers", [])])
    for row in rows:
        if (
            not row.get("enabled", True)
            or not f.get("enabled", True)
            or f.get("mode", "notch") not in ("notch", "combined")
        ):
            continue
        i, j = [
            np.argmin(abs((axis_values - c + 0.5) % 1 - 0.5))
            for axis_values, c in [(out.fy, row["fy"]), (out.fx, row["fx"])]
        ]
        p, q = before[i, j] / before.size, after[i, j] / after.size
        peaks.append(
            {
                "fy": out.fy[i],
                "fx": out.fx[j],
                "before": p,
                "after": q,
                "attenuation_pct": 100 * (1 - q / p) if p else None,
            }
        )
    arrays = {"input": image, "fourier": out.filtered, "corrected": flat.corrected}
    profiles = {
        s: {"x": np.nanmedian(a, axis=0), "y": np.nanmedian(a, axis=1)}
        for s, a in arrays.items()
    }
    return {
        "power": power,
        "peaks": peaks,
        "spatial": {s: _spatial_stats(a) for s, a in arrays.items()},
        "profiles": profiles,
        "gain_min": np.nanmin(flat.gain),
        "gain_max": np.nanmax(flat.gain),
        "effective_height": flat.effective_height,
        "bright_outliers_replaced": flat.bright_outliers_replaced,
        "iterations": flat.iterations,
        "converged": flat.converged,
    }
