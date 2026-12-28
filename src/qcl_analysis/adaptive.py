"""Band-level peak discovery and advisory low-pass selection for spatial FFTs."""

import itertools
from dataclasses import dataclass
from functools import lru_cache
from numbers import Integral

import numpy as np
from scipy.ndimage import maximum_filter, median_filter

from .fourier import (
    ADAPTIVE_PAD,
    BUTTERWORTH_ORDER,
    _grid_windows,
    _peak_windows,
    apply_adaptive_filter,
    fourier_spectrum,
)
from .spatial import _prominence, _sigma

# Keep the detection and analytical low-pass settings separate. Changing a
# cutoff or a display option must never move the detected peaks.
DETECTION_DEFAULTS = {
    "peak_source": "median",
    "source_pattern": None,
    "sensitivity": "normal",
    "min_persistence": 70,
    "peak_tolerance": 2,
    "min_frequency": 0.025,
}
ADAPTIVE_KEYS = {
    *DETECTION_DEFAULTS,
    "real_padding",
    "profile",
    "aps_strength",
    "butterworth_order",
}
FREQUENCIES = (np.arange(50) + 0.5) / 100
CUTOFFS = np.arange(15, 46) / 100


@dataclass
class Detection:
    image: np.ndarray
    fy: np.ndarray
    fx: np.ndarray
    peaks: list
    frames: int
    anchor: str | None


def _normalized_fft(image):
    z, fy, fx = fourier_spectrum(image, window=True)
    scale = max(abs(image.mean()), image.std(), 1e-15)
    return abs(z) / (scale * image.size), fy, fx


def detect(images, options, check=lambda: None):
    """Detect pairs on a median magnitude map. Match jitter on the FFT torus."""
    opts = {**DETECTION_DEFAULTS, **options}
    source = opts["peak_source"]
    if source not in ("median", "single"):
        raise ValueError("Select median FFT or a single reference image.")
    anchor = None
    if source == "single" or len(images) == 1:
        anchor = opts["source_pattern"] if source == "single" else None
        if anchor not in images:
            anchor = next(iter(images))
        images = {anchor: images[anchor]}
    n = len(images)
    tol = opts["peak_tolerance"]
    minimum = float(opts["min_frequency"])
    persist = float(opts["min_persistence"])
    threshold = {"conservative": 14, "normal": 10, "aggressive": 7}.get(
        opts["sensitivity"]
    )
    if (
        threshold is None
        or not isinstance(tol, Integral)
        or not 0 <= tol <= 8
        or not 0 <= minimum < 0.5
        or not 0 <= persist <= 100
    ):
        raise ValueError(
            "Check peak sensitivity, matching tolerance, protection and persistence."
        )
    # One or two patterns cannot establish strong persistence. Use stricter
    # prominence to avoid filtering weak features inconsistently across bands.
    if n < 3:
        threshold *= 1.4
    shape = next(iter(images.values())).shape
    h, w = shape
    hits = np.zeros(shape, dtype=int)
    stack = np.empty((n, h, w), dtype=float)
    for t, a in enumerate(images.values()):
        check()
        amp, fy, fx = _normalized_fft(a)
        stack[t] = amp
        local = _prominence(amp) > 5
        hits += maximum_filter(local, size=2 * tol + 1, mode="wrap")
    amp = np.median(stack, axis=0, overwrite_input=True)
    z = _prominence(amp)
    y, x = np.meshgrid(fy, fx, indexing="ij")
    radius = np.hypot(x, y)
    # One representative per conjugate pair, including Nyquist singletons.
    half = (
        (y > 0)
        | (((y == 0) | (y == -0.5)) & ((x > 0) | (x == -0.5)))
        | ((y == -0.5) & (x == 0))
    )
    candidate = half & (radius > minimum) & (z > 5)
    peaks = []
    min_amplitude = amp.max() * 1e-6
    for i, j in np.argwhere(candidate):
        support = 100 * hits[i, j] / n
        sy, sx = _sigma(amp[:, j], i) * h, _sigma(amp[i, :], j) * w
        # Broad objects and the center of the spectrum require extra evidence.
        # Very weak numerical maxima cannot become high confidence.
        sharp = min(sy, sx) <= 1.65 and max(sy, sx) <= 4
        required = threshold * (2 if radius[i, j] < 0.08 else 1)
        high = (
            sharp
            and z[i, j] >= required
            and support >= persist
            and amp[i, j] > min_amplitude
        )
        peaks.append(
            {
                "fx": fx[j],
                "fy": fy[i],
                "ix": int(j),
                "iy": int(i),
                "rx": (max(2, 2 * sx) + tol) / w,
                "ry": (max(2, 2 * sy) + tol) / h,
                "period_pixels": 1 / radius[i, j],
                "amplitude": amp[i, j],
                "prominence": z[i, j],
                "persistence": support,
                "confidence": "High" if high else "Review",
                "active": bool(high),
            }
        )
    peaks.sort(key=lambda row: (not row["active"], -row["amplitude"]))
    # Limit the interactive candidate list only for the uncertain peaks.
    peaks = [p for i, p in enumerate(peaks) if p["active"] or i < 64]
    return Detection(np.log1p(amp * amp.size), fy, fx, peaks, n, anchor)


def edited_peaks(detection, edits, minimum):
    """Overrides are saved in cycles/pixel, so neither orientation is special."""
    peaks = [dict(p) for p in detection.peaks]
    h, w = detection.image.shape
    if not isinstance(edits, list) or len(edits) > 500:
        raise ValueError("Check the adaptive peak edits.")
    for edit in edits:
        x, y = float(edit["fx"]), float(edit["fy"])
        if not (
            -0.5 <= x <= 0.5 and -0.5 <= y <= 0.5 and isinstance(edit["active"], bool)
        ):
            raise ValueError("Invalid peak frequency or state.")
        j = int(round(x * w) + w // 2) % w
        i = int(round(y * h) + h // 2) % h
        x, y = detection.fx[j], detection.fy[i]
        r = np.hypot(x, y)
        if r <= minimum:
            continue
        opposite = ((2 * (h // 2) - i) % h, (2 * (w // 2) - j) % w)
        found = next(
            (p for p in peaks if (p["iy"], p["ix"]) in ((i, j), opposite)), None
        )
        if found:
            found.setdefault("auto_active", found["active"])
            found.update(active=edit["active"], edited=True)
        elif edit["active"]:
            peaks.append(
                {
                    "fx": x,
                    "fy": y,
                    "ix": j,
                    "iy": i,
                    "rx": 4 / w,
                    "ry": 4 / h,
                    "period_pixels": 1 / r,
                    "active": True,
                    "confidence": "Manual",
                    "auto_active": False,
                    "edited": True,
                }
            )
    return [dict(p, rank=i) for i, p in enumerate(peaks, 1)]


def filter_options(f):
    return {
        "pad_pixels": f.get("pad_pixels", ADAPTIVE_PAD),
        "preserve_mean": f.get("preserve_mean", True),
        "order": f.get("butterworth_order", BUTTERWORTH_ORDER),
        "strength": float(f.get("aps_strength", 1)),
        "protection": float(f.get("min_frequency", 0.025))
        if f.get("profile") == "general"
        else 0,
    }


@lru_cache(maxsize=4)
def _annuli(shape):
    fy, fx = (np.fft.fftshift(np.fft.fftfreq(n)) for n in shape)
    bins = np.floor(np.hypot(fy[:, None], fx[None, :]) * 100).astype(int)
    index = np.argsort(bins.ravel(), kind="stable")
    limits = np.searchsorted(bins.ravel()[index], np.arange(51))
    return index, limits


def radial_power(image, *, targets=None):
    """Median annular power and optional excess power near active peaks."""
    amp, _, _ = _normalized_fft(image)
    index, limits = _annuli(amp.shape)
    values = amp.ravel()[index] ** 2
    power = np.array(
        [
            np.median(values[a:b]) if b > a else np.nan
            for a, b in itertools.pairwise(limits)
        ]
    )
    if targets is None:
        return power
    # Divide excess by all bins in the annulus to compare with radial power.
    # A high threshold discounts ordinary texture in the search windows.
    selected = targets.ravel()[index]
    grid = np.zeros_like(power)
    for i, (a, b) in enumerate(itertools.pairwise(limits)):
        if b > a:
            residual = values[a:b][selected[a:b]] - 5 * power[i]
            grid[i] = np.maximum(0, residual).sum() / (b - a)
    return power, grid


class BandAnalysis:
    """One cache entry per band, reset when input crops change."""

    def __init__(self):
        self.detection = None
        self.detection_key = None
        self.grid = None
        self.radial = None
        self.radial_key = None

    def plan(self, images, f, edits, check=lambda: None):
        profile = f.get("profile", "biresonant")
        if profile == "biresonant":
            return None, None
        if profile != "general":
            raise ValueError("Unknown adaptive profile.")
        key = tuple(f.get(k, v) for k, v in DETECTION_DEFAULTS.items())
        if self.detection_key != key:
            self.detection = detect(images, f, check)
            self.detection_key = key
        return self.detection, edited_peaks(
            self.detection, edits, float(f.get("min_frequency", 0.025))
        )

    def spectrum(self, images, f, edits, *, compute, context=None):
        # Only the applied APS matters here. Never include the current low-pass
        # cutoff in this key or in the input to the recommendation.
        key = (
            {
                k: f.get(k)
                for k in (
                    *DETECTION_DEFAULTS,
                    "profile",
                    "pad_pixels",
                    "real_padding",
                    "aps_strength",
                    "preserve_mean",
                )
            },
            edits,
        )
        if self.radial_key == key:
            return self.radial
        if not compute:
            return None
        _, peaks = self.plan(images, f, edits)
        fy, fx = (
            np.fft.fftshift(np.fft.fftfreq(n))
            for n in next(iter(images.values())).shape
        )
        targets = (
            _grid_windows(fy, fx) if peaks is None else _peak_windows(fy, fx, peaks)
        )
        targets[
            np.hypot(fy[:, None], fx[None, :]) <= filter_options(f)["protection"]
        ] = False
        curves, grids = [], []
        for pattern, a in images.items():
            out = apply_adaptive_filter(
                a,
                peaks=peaks,
                cutoff=None,
                context=context(pattern) if context else None,
                **filter_options(f),
            )
            curve, grid = radial_power(out.filtered, targets=targets)
            curves.append(curve)
            grids.append(grid)
        self.grid = np.median(grids, axis=0)
        stack = np.asarray(curves)
        valid = np.isfinite(stack).all(axis=0)
        result = np.full(len(FREQUENCIES), np.nan)
        result[valid] = np.median(stack[:, valid], axis=0)
        self.radial, self.radial_key = result, key
        return result


def transmission(r, cutoff, order):
    return 1 / (1 + (r / cutoff) ** (2 * order))


def estimate(power, order, preference):
    """Minimize radial signal loss plus residual noise under a white-tail model."""
    weight = {"balanced": 1, "detail": 2, "noise": 0.5}.get(preference)
    if weight is None or not isinstance(order, Integral) or not 1 <= order <= 8:
        raise ValueError("Check optimization preference or Butterworth order.")
    r = FREQUENCIES
    valid = np.isfinite(power)
    result = {
        "power": power,
        "frequency": r,
        "confidence": "Low",
        "cutoff": None,
        "floor": None,
    }
    if valid.sum() < 30 or valid[40:45].sum() < 3 or valid[45:].sum() < 3:
        return dict(
            result, reason="Crop too small for a reliable high-frequency estimate."
        )
    p = np.interp(r, r[valid], power[valid])
    floor = float(np.median(p[40:]))
    if floor <= 1e-26 or max(p) < floor * 2:
        return dict(result, reason="No distinct signal and noise floor.")
    H = transmission(r[None, :], CUTOFFS[:, None], order)

    def optimum(noise):
        signal = np.maximum(median_filter(p, 3) - noise, 0)
        costs = ((weight * (1 - H) ** 2 * signal + H**2 * noise) * r).sum(axis=1)
        return float(CUTOFFS[costs.argmin()])

    cutoff = optimum(floor)
    tails = [np.median(p[40:45]), np.median(p[45:])]
    spread = abs(optimum(tails[0]) - optimum(tails[1]))
    stable = min(tails) > 0 and max(tails) <= 1.5 * min(tails) and spread <= 0.030001
    return dict(
        result,
        cutoff=cutoff,
        floor=floor,
        signal=np.maximum(median_filter(p, 3) - floor, 0),
        confidence="High" if stable else "Low",
        spread=spread,
        reason="Stable high-frequency floor."
        if stable
        else "Estimate changes with the noise interval.",
    )


def _feature_profile(options):
    """Simulate a sampled 2D Gaussian through the low-pass alone."""
    width = float(options.get("width", 6))
    pixel = float(options.get("pixel_um", 2))
    target = float(options.get("recovery", 90))
    if not 0 < pixel < np.inf or not 0 < target <= 100:
        raise ValueError("Use a positive pixel size and recovery from 0 to 100%.")
    if options.get("unit", "um") == "um":
        width /= pixel
    if not 0 < width <= 512:
        raise ValueError("Feature width must be positive and at most 512 pixels.")
    # Separability gives the frequency weights of a centered 2D test spot.
    n = max(128, int(np.ceil(8 * width)))
    x = np.fft.fftfreq(n) * n
    line = np.exp2(-4 * (x / width) ** 2)
    weights = np.fft.rfft(line).real / n
    weights[1 : (n + 1) // 2] *= 2
    # Keep only numerically relevant coefficients for large features.
    keep = weights > 1e-13
    weights = weights[keep]
    freq = np.fft.rfftfreq(n)[keep]
    radius = np.hypot(freq[:, None], freq[None, :])
    return weights, radius, target


def feature_limit(options, order):
    weights, radius, target = _feature_profile(options)
    for k in range(1, 51):
        if 100 * (weights @ transmission(radius, k / 100, order) @ weights) >= target:
            return k / 100
    return None


def recommend(spectra, orders, options, band, grids=None):
    """Combine per-band estimates and optionally enforce a low-pass peak floor."""
    # Evaluate floor stability at a fixed reference order during the joint
    # search so accepting a suggestion cannot change its own band pool.
    estimates = {
        w: estimate(
            p,
            BUTTERWORTH_ORDER if options.get("joint") else orders[w],
            options.get("preference", "balanced"),
        )
        for w, p in spectra.items()
    }
    if options.get("joint") and any(
        d["cutoff"] is not None for d in estimates.values()
    ):
        return _joint_recommendation(estimates, grids or {}, options, band)
    high = [d["cutoff"] for d in estimates.values() if d["confidence"] == "High"]
    pool = high or [d["cutoff"] for d in estimates.values() if d["cutoff"] is not None]
    cutoff = float(np.median(pool)) if pool else None
    minimum = None
    reason = None
    if not pool:
        reason = (
            "No reliable cutoff estimate. Keep the current value or adjust it manually."
        )
    elif options.get("protect", False):
        limits = [feature_limit(options, o) for o in set(orders.values())]
        if None in limits:
            reason = (
                "Recovery target exceeds the low-pass limit. Try D or lower the target."
            )
            cutoff = None
        else:
            minimum = max(limits)
            cutoff = max(cutoff, minimum)
    return {
        "cutoff": cutoff,
        "minimum": minimum,
        "reason": reason,
        "used": len(pool),
        "confidence": "High"
        if cutoff is not None and high and len(high) * 2 >= len(estimates)
        else "Low",
        "count": len(estimates),
        "curve": estimates[band],
        "bands": [
            {
                "band": w,
                "cutoff": d["cutoff"],
                "confidence": d["confidence"],
                "reason": d["reason"],
            }
            for w, d in estimates.items()
        ],
    }


@lru_cache(maxsize=1)
def _step_ringing():
    """Overshoot of an ideal step, normalized to the unit jump."""
    freq = np.fft.fftfreq(512)
    impulse = transmission(
        freq[None, None, :], CUTOFFS[None, :, None], np.arange(2, 7)[:, None, None]
    )
    response = np.fft.fftshift(np.fft.ifft(impulse).real, axes=-1).cumsum(axis=-1)
    return np.maximum(response.max(axis=-1) - 1, -response.min(axis=-1))


def _joint_recommendation(estimates, grids, options, band):
    """Score order and cutoff together, giving each usable band equal weight."""
    orders = np.arange(2, 7)
    r = FREQUENCIES
    H = transmission(r[None, None, :], CUTOFFS[None, :, None], orders[:, None, None])
    weight = {"balanced": 1, "detail": 2, "noise": 0.5}[
        options.get("preference", "balanced")
    ]
    protect = options.get("protect", False)
    weights, radius, goal = _feature_profile(
        options if protect else {"unit": "px", "width": 3}
    )
    recovery = np.array(
        [
            [weights @ transmission(radius, c, n) @ weights for c in CUTOFFS]
            for n in orders
        ]
    )
    ringing = _step_ringing()
    # Relative squared error of the test spot and unit step. Both stay soft
    # unless the user explicitly requests a minimum spot recovery.
    penalty = weight * (1 - recovery) ** 2 + ringing**2
    if protect:
        penalty[100 * recovery < goal] = np.inf
    if not np.isfinite(penalty).any():
        return {
            "cutoff": None,
            "order": None,
            "minimum": None,
            "used": 0,
            "count": len(estimates),
            "confidence": "Low",
            "curve": estimates[band],
            "bands": [],
            "reason": "No pair from 0.15 to 0.45 meets the recovery target. Try a lower target or cutoff only.",
        }
    high = [w for w, d in estimates.items() if d["confidence"] == "High"]
    pool = high or [w for w, d in estimates.items() if d["cutoff"] is not None]
    scores, rows = [], []
    for w, d in estimates.items():
        row = {
            "band": w,
            "cutoff": None,
            "order": None,
            "confidence": d["confidence"],
            "reason": d["reason"],
        }
        rows.append(row)
        if d["cutoff"] is None:
            continue
        loss = weight * (1 - H) ** 2 * d["signal"]
        remaining = H**2 * (d["floor"] + grids.get(w, 0))
        cost = ((loss + remaining) * r).sum(axis=-1)
        score = cost / cost.min() - 1 + penalty
        i, j = np.unravel_index(score.argmin(), score.shape)
        row.update(order=int(orders[i]), cutoff=float(CUTOFFS[j]))
        if w in pool:
            scores.append(score)
    overall = np.mean(scores, axis=0)
    i, j = np.unravel_index(overall.argmin(), overall.shape)
    return {
        "cutoff": float(CUTOFFS[j]),
        "order": int(orders[i]),
        "recovery": float(100 * recovery[i, j]),
        "ringing": float(100 * ringing[i, j]),
        "minimum": float(CUTOFFS[np.isfinite(penalty[i])][0]) if protect else None,
        "confidence": "High" if len(high) * 2 >= len(estimates) else "Low",
        "used": len(pool),
        "count": len(estimates),
        "curve": estimates[band],
        "bands": rows,
    }
