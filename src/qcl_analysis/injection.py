"""Paired, single-band absorption injection. No R0 or downstream state needed."""

from copy import deepcopy
from itertools import product
from math import prod

import numpy as np
from scipy.ndimage import map_coordinates


def _settings(base, sweep):
    allowed = {
        "strength",
        "radius",
        "height_percent",
        "kernel_height",
        "order",
        "cutoff",
        "sigma",
    }
    if set(sweep) - allowed or not all(
        isinstance(v, list) and v for v in sweep.values()
    ):
        raise ValueError("Choose a supported sweep parameter and at least one value.")
    if prod(map(len, sweep.values())) > 256:
        raise ValueError("Use at most 256 parameter combinations per sweep.")
    f, r = base["fourier"], base["rolling"]
    if {"strength", "sigma", "cutoff"} & sweep.keys() and not f.get("enabled", True):
        raise ValueError("Enable Fourier filtering before sweeping it.")
    if {"strength", "sigma"} & sweep.keys() and (
        f.get("mode", "notch") not in ("combined", "notch")
        or not any(p.get("enabled", True) for p in f.get("notches", []))
        and not f.get("centers")
    ):
        raise ValueError("A notch sweep requires an enabled notch.")
    if "cutoff" in sweep and f.get("mode") not in (
        "lowpass",
        "combined",
        "adaptive_butterworth",
    ):
        raise ValueError("Enable a low-pass filter for a cutoff sweep.")
    if {"radius", "height_percent", "kernel_height", "order"} & sweep.keys():
        if not r.get("enabled", True):
            raise ValueError("Enable flat-field correction before sweeping it.")
        if r.get("method", "rolling") == "rolling":
            if "order" in sweep or {"height_percent", "kernel_height"} <= sweep.keys():
                raise ValueError(
                    "Choose one height mode and no polynomial order for rolling ball."
                )
        elif {"height_percent", "radius", "kernel_height"} & sweep.keys():
            raise ValueError("Choose rolling ball to sweep radius or height.")
    for values in product(*sweep.values()):
        changed = deepcopy(base)
        f, r = changed["fourier"], changed["rolling"]
        for k, v in zip(sweep, values, strict=True):
            if not np.isfinite(v):
                raise ValueError("Sweep values must be finite.")
            if k == "cutoff" and f.get("mode") == "adaptive_butterworth":
                f["butterworth_cutoff"] = v
            elif k == "cutoff":
                f["cutoff_x"] = f["cutoff_y"] = v
            elif k in ("strength", "sigma"):
                for target in [f, *f.get("notches", [])]:
                    if k == "strength":
                        target["strength"] = v
                    else:
                        target["sigma_x"] = target["sigma_y"] = v
            else:
                if k in ("radius", "order") and int(v) != v:
                    raise ValueError("Use integer radius and order.")
                if k in ("height_percent", "kernel_height"):
                    r["height_mode"] = (
                        "relative" if k == "height_percent" else "absolute"
                    )
                r[k] = int(v) if k in ("radius", "order") else v
        yield changed, dict(zip(sweep, values, strict=True))


def _metrics(actual, expected, d2, width):
    disk = d2 <= (1.5 * width) ** 2
    if not np.isfinite(actual[disk]).all():
        return {"peak_pct": None, "integral_pct": None, "width_pct": None}
    center = np.unravel_index(np.argmin(d2), d2.shape)
    peak = actual[center]
    # Interpolate first half-height crossings so a one-pixel step does not
    # dominate narrow peaks. Calibrate against the same sampled Gaussian.
    width_pct = None
    if peak > 0:
        theta = np.linspace(0, 2 * np.pi, 32, endpoint=False)
        radii = np.linspace(0, 1.5 * width, int(np.ceil(6 * width)) + 1)
        coords = (
            np.array(center)[:, None, None]
            + np.array([np.sin(theta), np.cos(theta)])[:, :, None] * radii
        )

        def half_radius(a):
            rays = map_coordinates(a, coords, order=1, cval=np.nan)
            half = a[center] / 2
            below = rays <= half
            if not below.any(axis=1).all():
                return None
            i = below.argmax(axis=1)
            idx = np.arange(len(theta))
            lo, hi = rays[idx, i - 1], rays[idx, i]
            r = radii[i - 1] + (lo - half) / (lo - hi) * radii[1]
            return np.sqrt(np.mean(r**2))

        measured = half_radius(actual)
        if measured is not None and np.isfinite(measured):
            width_pct = 100 * measured / half_radius(expected)
    return {
        "peak_pct": 100 * peak / expected[center],
        "integral_pct": 100 * actual[disk].sum() / expected[disk].sum(),
        "width_pct": width_pct,
    }


def validate_injection(image, settings, options, process, progress):
    widths = options.get("widths", [2, 3, 5, 8, 12, 18, 30, 60])
    count = options.get("positions", 20)
    seed = options.get("seed", 42)
    amp = float(options.get("amplitude", 0.02))
    pixel = float(options.get("pixel_um", 2))
    if (
        not isinstance(count, int)
        or not 1 <= count <= 500
        or not isinstance(seed, int)
        or seed < 0
    ):
        raise ValueError("Use 1 to 500 positions and a nonnegative integer seed.")
    if not np.isfinite([amp, pixel]).all() or not 0 < amp <= 10 or pixel <= 0:
        raise ValueError("Use a positive pixel size and an absorbance in (0, 10].")
    if not widths or not all(np.isfinite(w) and w >= 1 for w in widths):
        raise ValueError("Enter positive FWHM values of at least one pixel.")
    widths = sorted(set(widths))
    cases = list(_settings(settings, options.get("sweep", {})))
    m = int(np.ceil(max(widths) * 1.5))
    h, w = image.shape
    available = (h - 2 * m) * (w - 2 * m)
    if min(h, w) <= 2 * m or available < count:
        raise ValueError(
            f"Reduce widths or positions. A {h} × {w} crop needs room for 1.5 FWHM on every side."
        )
    total = len(cases) * (1 + count * len(widths))
    if total > 50000:
        raise ValueError("Reduce the sweep to at most 50,000 injection trials.")
    rng = np.random.default_rng(seed)
    positions = (
        np.column_stack(
            np.unravel_index(
                rng.choice(available, count, replace=False), (h - 2 * m, w - 2 * m)
            )
        )
        + m
    )
    y, x = np.ogrid[:h, :w]
    rows = []
    summaries = []
    completed = 0
    progress(0, total)
    for index, (params, changes) in enumerate(cases, 1):

        def pipeline(a, params=params):
            ff, both = process(a, params)
            if params["fourier"].get("enabled", True) and params["rolling"].get(
                "enabled", True
            ):
                flat = process(
                    a, {"fourier": {"enabled": False}, "rolling": params["rolling"]}
                )[1]
            else:
                flat = both
            return {
                "Original": a,
                "Fourier": ff.filtered,
                "Flat-field": flat.corrected
                if params["rolling"].get("enabled", True)
                else a,
                "Combined": both.corrected,
            }

        original = pipeline(image)
        completed += 1
        progress(completed, total)

        def variation(a):
            # Robust high-frequency variation proxy. Includes specimen detail.
            return np.nanmedian(abs(np.diff(a, n=2, axis=1))) + np.nanmedian(
                abs(np.diff(a, n=2, axis=0))
            )

        ref = variation(image)
        reduction = {
            name: 100 * (1 - variation(a) / ref) if ref else None
            for name, a in original.items()
        }
        for width in widths:
            start = len(rows)
            for cy, cx in positions:
                d2 = (y - cy) ** 2 + (x - cx) ** 2
                expected = amp * np.exp(-4 * np.log(2) * d2 / width**2)
                injected = pipeline(image * 10 ** (-expected))
                for name, a in injected.items():
                    valid = (
                        (a > 0)
                        & (original[name] > 0)
                        & np.isfinite(a)
                        & np.isfinite(original[name])
                    )
                    actual = np.full(a.shape, np.nan)
                    actual[valid] = -np.log10(a[valid] / original[name][valid])
                    rows.append(
                        {
                            "case": index,
                            **changes,
                            "stage": name,
                            "width_px": width,
                            "width_um": width * pixel,
                            "x": int(cx),
                            "y": int(cy),
                            "noise_reduction_pct": reduction[name],
                            **_metrics(actual, expected, d2, width),
                        }
                    )
                completed += 1
                progress(completed, total)
            for name in original:
                sample = [r for r in rows[start:] if r["stage"] == name]
                summary = {k: v for k, v in sample[0].items() if k not in ("x", "y")}
                for field in ("peak_pct", "integral_pct", "width_pct"):
                    finite = [r[field] for r in sample if r[field] is not None]
                    summary[field] = np.median(finite) if finite else None
                    summary[field + "_n"] = len(finite)
                summaries.append(summary)
    return {
        "summary": summaries,
        "rows": rows,
        "cases": [v for _, v in cases],
        "shape": [h, w],
        "settings": settings,
        "options": options,
    }
