"""Gold-strip localization and reference estimators on full-image (y, x) pixels."""

from dataclasses import asdict

import numpy as np
from scipy.ndimage import find_objects, gaussian_filter, label

from .cropping import validate_roi
from .roi import ROI


DEFAULT_GOLD_INSET = 3


def sides(position):
    if position not in ("left", "right", "both"):
        raise ValueError("Choose left, right or both gold patches.")
    return ("left", "right") if position == "both" else (position,)


def detect_gold(image, position, margin=DEFAULT_GOLD_INSET):
    """Rank compact bright strips at several thresholds. Never assume an MS gap."""
    if not isinstance(margin, int) or margin < 0:
        raise ValueError("Gold margin must be a nonnegative pixel count.")
    smooth = gaussian_filter(image.astype(float), 0.8)
    height, width = smooth.shape
    candidates = {}
    # Absolute contrast levels catch unequal strips even if gold occupies much
    # of the frame. Percentiles handle very narrow strips and isolated hot spots.
    floor, peak = np.percentile(smooth, [50, 99.9])
    levels = np.r_[
        floor + (peak - floor) * np.array([0.3, 0.5, 0.7]),
        np.percentile(smooth, [85, 92, 96, 98, 99, 99.5]),
    ]
    for level in np.unique(levels):
        objects, _ = label(smooth > level)
        for idx, bounds in enumerate(find_objects(objects), start=1):
            y, x = bounds
            w, h = x.stop - x.start, y.stop - y.start
            if not (5 <= w <= 32 and h >= 6):
                continue
            fill = np.mean(objects[bounds] == idx)
            if fill < 0.72:
                continue
            side = "left" if x.start + x.stop < width else "right"
            # Require a strip brighter than its surroundings, including on the MS side.
            neighbors = np.hstack(
                [
                    smooth[y, max(0, x.start - 6) : x.start],
                    smooth[y, x.stop : x.stop + 6],
                ]
            )
            if not neighbors.size:
                continue
            center = np.median(smooth[bounds])
            contrast = center - np.median(neighbors)
            if contrast <= max(abs(center), 1.0) * 1e-6 or center <= 0:
                continue
            score = (
                fill
                * np.sqrt(h / height)
                * np.exp(-abs(w - 15) / 9)
                * contrast
                * center
            )
            if side not in candidates or score > candidates[side][0]:
                candidates[side] = (score, x, y)
    result = {}
    for side in sides(position):
        if side not in candidates:
            raise ValueError(f"No clear {side} gold strip. Draw the ROI manually.")
        _, x, y = candidates[side]
        if min(x.stop - x.start, y.stop - y.start) <= 2 * margin:
            raise ValueError(
                "Detection margin is too large. Reduce it or draw manually."
            )
        result[side] = asdict(
            ROI(x.start + margin, x.stop - margin, y.start + margin, y.stop - margin)
        )
    return result


def _shift(reference, current, roi, limit):
    """Match the strip and its flanks with normalized 1-D correlation."""
    validate_roi(reference, roi)
    width = reference.shape[1]
    rows = slice(roi.y_min, roi.y_max)
    a = np.median(reference[rows], axis=0)
    b = np.median(current[rows], axis=0)
    lo, hi = max(0, roi.x_min - 12), min(width, roi.x_max + 12)
    # Search beyond the allowed displacement to distinguish excess drift from a boundary fit.
    scores = []
    for dx in range(-min(limit + 4, width), min(limit + 4, width) + 1):
        left, right = max(lo, -dx), min(hi, width - dx)
        if left > roi.x_min or right < roi.x_max:
            continue
        u, v = a[left:right], b[left + dx : right + dx]
        u, v = u - u.mean(), v - v.mean()
        scale = np.linalg.norm(u) * np.linalg.norm(v)
        if (
            scale > 0
            and np.ptp(u) > 1e-8 * max(1, abs(a.mean()))
            and np.ptp(v) > 1e-8 * max(1, abs(b.mean()))
        ):
            scores.append((float(u @ v / scale), dx))
    if not scores or max(scores)[0] < 0.75:
        raise ValueError("Weak gold match")
    score, dx = max(scores)
    if any(abs(other - dx) > 2 and score - value < 0.01 for value, other in scores):
        raise ValueError("Ambiguous gold match")
    if abs(dx) > limit:
        raise ValueError("Maximum X drift exceeded")
    return dx


def gold_plan(raw, patterns, settings, *, committed=None):
    """Resolve fixed, tracked or manually edited positions, retaining failures by pattern."""
    names = sides(settings["position"])
    ref = settings["reference_pattern"]
    band = settings["reference_band"]
    mode = settings["tracking"]
    limit = settings["max_shift"]
    if mode not in ("fixed", "auto", "manual") or limit < 1 or (ref, band) not in raw:
        raise ValueError(
            "Check gold tracking mode, reference pattern, band and maximum shift."
        )
    reference = raw[ref, band]
    base = {s: ROI(**settings["rois"][s]) for s in names}
    for roi in base.values():
        validate_roi(reference, roi)
    plan = {}
    for pattern in patterns:
        image = raw[pattern, band]
        try:
            if committed is not None:
                record = committed[pattern]
                regions = {s: ROI(**record["rois"][s]) for s in names}
            else:
                edits = (
                    settings.get("overrides", {}).get(pattern)
                    if mode != "fixed" and pattern != ref
                    else None
                )
                dx = 0
                if mode == "auto" and pattern != ref and not edits:
                    shifts = [_shift(reference, image, r, limit) for r in base.values()]
                    if max(shifts) - min(shifts) > 3:
                        raise ValueError(
                            "Left and right shifts disagree by more than 3 px"
                        )
                    dx = int(np.rint(np.mean(shifts)))
                if edits:
                    regions = {s: ROI(**edits[s]) for s in names}
                    dx = int(
                        np.rint(
                            np.mean(
                                [
                                    (r.x_min + r.x_max - base[s].x_min - base[s].x_max)
                                    / 2
                                    for s, r in regions.items()
                                ]
                            )
                        )
                    )
                else:
                    regions = {
                        s: ROI(r.x_min + dx, r.x_max + dx, r.y_min, r.y_max)
                        for s, r in base.items()
                    }
                record = {
                    "rois": {s: asdict(r) for s, r in regions.items()},
                    "dx": dx,
                    "dy": 0,
                    "manual": bool(edits),
                }
            for r in regions.values():
                validate_roi(image, r)
            if len(names) == 2 and regions["left"].x_max > regions["right"].x_min:
                raise ValueError(
                    "Left and right gold ROIs must be separate and ordered."
                )
            plan[pattern] = record
        except ValueError as exc:
            plan[pattern] = {"error": str(exc)}
    return plan


def _select(values, settings):
    method = settings["statistic"]
    if method in ("mean", "median"):
        return np.arange(values.size)
    if method == "brightest":
        count = settings["count"]
        if not 1 <= count <= values.size:
            raise ValueError(f"Choose between 1 and {values.size} gold pixels.")
        return np.argsort(-values, kind="stable")[:count]
    if method == "trimmed":
        trim = settings["trim"]
        if not 0 <= trim < 50:
            raise ValueError("Trim per tail must be in [0, 50) percent.")
        n = int(values.size * trim / 100)
        return np.argsort(values, kind="stable")[n : values.size - n]
    if method == "percentile":
        low, high = settings["low"], settings["high"]
        if not 0 <= low < high <= 100:
            raise ValueError("Gold percentiles must satisfy 0 <= low < high <= 100.")
        lo, hi = np.percentile(values, [low, high])
        return np.flatnonzero((values >= lo) & (values <= hi))
    if method == "mad":
        threshold = settings["z"]
        if not np.isfinite(threshold) or threshold <= 0:
            raise ValueError("Gold MAD threshold must be finite and positive.")
        deviation = np.abs(values - np.median(values))
        # With zero MAD keep the tied median and reject nonzero deviations.
        return np.flatnonzero(
            0.67448975 * deviation <= threshold * np.median(deviation)
        )
    raise ValueError("Unknown gold statistic.")


def summarize_gold(values, total, statistic):
    n = values.size
    mean = float(values.mean()) if n else None
    sd = float(values.std(ddof=1)) if n > 1 else None
    median = float(np.median(values)) if n else None
    return {
        "total": total,
        "selected": n,
        "fraction": n / total,
        "mean": mean,
        "median": median,
        "sd": sd,
        "cv": 100 * sd / abs(mean) if sd is not None and mean else None,
        "signal": median if statistic == "median" else mean,
    }


def gold_reference(image, regions, settings, *, selection_image=None, saved=None):
    """Filter on the chosen band, then estimate on this image at those exact pixels."""
    equal = settings["weighting"] == "equal"
    if settings["weighting"] not in ("equal", "pooled"):
        raise ValueError("Choose pooled pixels or equal ROI weights.")
    pools = {}
    for side in sides(settings["position"]):
        roi = ROI(**regions[side])
        validate_roi(image, roi)
        y, x = np.mgrid[roi.y_min : roi.y_max, roi.x_min : roi.x_max]
        pools[side] = np.column_stack((y.ravel(), x.ravel()))
    all_pixels = np.concatenate(list(pools.values()))
    if saved is None:
        source = image if selection_image is None else selection_image
        groups = pools.values() if equal else [all_pixels]
        pixels = np.concatenate(
            [p[_select(source[tuple(p.T)], settings)] for p in groups]
        )
    else:
        pixels = saved
    values = image[tuple(pixels.T)]
    stats = {}
    y, x = pixels.T
    for side, pool in pools.items():
        r = ROI(**regions[side])
        inside = (x >= r.x_min) & (x < r.x_max) & (y >= r.y_min) & (y < r.y_max)
        stats[side] = summarize_gold(values[inside], len(pool), settings["statistic"])
    if sum(s["selected"] for s in stats.values()) != len(pixels):
        raise ValueError("Saved gold pixels must lie within the committed ROIs.")
    if not len(pixels) or (equal and not all(s["selected"] for s in stats.values())):
        raise ValueError("Gold selection is empty. Adjust the percentile range or ROI.")
    combined = summarize_gold(values, len(all_pixels), settings["statistic"])
    if equal:
        combined["signal"] = float(np.mean([s["signal"] for s in stats.values()]))
    stats["combined"] = combined
    if not np.isfinite(combined["signal"]) or combined["signal"] <= 0:
        raise ValueError("Gold-reference signal must be finite and positive.")
    return pixels, stats
