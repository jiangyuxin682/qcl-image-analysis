"""Gold-strip localization and reference estimators on full-image (y, x) pixels."""

from dataclasses import asdict, dataclass, replace

import numpy as np
from scipy.ndimage import find_objects, gaussian_filter, label

from .cropping import validate_roi
from .roi import ROI

DEFAULT_GOLD_INSET = 3


def sides(position):
    if position not in ("left", "right", "both"):
        raise ValueError("Choose left, right or both gold patches.")
    return ("left", "right") if position == "both" else (position,)


@dataclass(frozen=True, slots=True)
class GoldROI(ROI):
    """Half-open bounds at mid-height, with horizontal drift per image row."""

    slope: float = 0.0

    def __post_init__(self):
        ROI.__post_init__(self)
        if not np.isfinite(self.slope) or abs(self.slope) > 1:
            raise ValueError("Invalid gold tilt. Draw the ROI manually.")

    def offset(self, rows):
        middle = (self.y_min + self.y_max - 1) / 2
        return np.floor((rows - middle) * self.slope + 0.5).astype(int)

    def bounds(self):
        offsets = self.offset(np.array([self.y_min, self.y_max - 1]))
        return ROI(
            self.x_min + int(offsets.min()),
            self.x_max + int(offsets.max()),
            self.y_min,
            self.y_max,
        )

    def record(self):
        data = asdict(self)
        if not self.slope:
            del data["slope"]
        return data


def _strip_candidate(smooth, component, x, y):
    """Fit parallel edges to row spans, rejecting short, broad or irregular blobs."""
    height, width = smooth.shape
    h = y.stop - y.start
    rows = np.arange(y.start, y.stop)
    left = x.start + component.argmax(axis=1)
    right = x.stop - component[:, ::-1].argmax(axis=1)
    widths = right - left
    w = np.median(widths)
    if not (5 <= w <= 32 and h >= 2 * w):
        return None
    # Fit the midpoint of each pair of edges, then discard rows with distorted
    # widths or off-axis centers. The strip may stop before either image edge.
    centers = (left + right) / 2
    good = (component.sum(axis=1) >= widths * 0.8) & (
        abs(widths - w) <= max(2, 0.25 * w)
    )
    for _ in range(2):
        if good.sum() < 0.8 * h:
            return None
        slope, intercept = np.polyfit(rows[good], centers[good], 1)
        good &= abs(centers - (slope * rows + intercept)) <= 1.5
    if good.sum() < 0.8 * h or abs(slope) > 0.5:
        return None
    if abs(slope) * (h - 1) < 1:
        slope = 0.0
    # Identify the common interior after digitally aligning the measured rows.
    offsets = np.floor((rows - rows.mean()) * slope + 0.5).astype(int)
    lo = int(np.ceil(np.percentile((left - offsets)[good], 95)))
    hi = int(np.floor(np.percentile((right - offsets)[good], 5)))
    if hi - lo < 5 or lo + offsets.min() < 0 or hi + offsets.max() > width:
        return None
    yy = rows[good, None]
    xx = offsets[good, None] + np.arange(lo, hi)
    signal = np.median(smooth[yy, xx], axis=1)
    # Require dark flanks on both available sides, without assuming a gap width.
    contrasts = []
    for edge, step in ((lo, -1), (hi - 1, 1)):
        flank = offsets[good, None] + edge + step * np.arange(1, 7)
        valid = (flank >= 0) & (flank < width)
        usable = valid.any(axis=1)
        if usable.sum() < 0.5 * len(signal):
            continue
        samples = smooth[yy, flank.clip(0, width - 1)]
        background = np.nanmedian(np.where(valid, samples, np.nan)[usable], axis=1)
        contrasts.append(np.median(signal[usable] - background))
    center = np.median(signal)
    if not contrasts or center <= 0 or min(contrasts) < 0.04 * center:
        return None
    score = (
        good.mean()
        * np.sqrt(h / height)
        * np.exp(-abs(w - 15) / 9)
        * min(contrasts)
        * center
    )
    region = GoldROI(lo, hi, y.start, y.stop, float(slope))
    return score, region


def detect_gold(image, position, margin=DEFAULT_GOLD_INSET):
    """Detect tilted gold strips without assuming a fixed gap or full-height patch."""
    if not isinstance(margin, int) or margin < 0:
        raise ValueError("Gold margin must be a nonnegative pixel count.")
    smooth = gaussian_filter(image.astype(float), 0.8)
    height, width = smooth.shape
    candidates = {}
    floor, peak = np.percentile(smooth, [50, 99.9])
    levels = np.r_[
        floor + (peak - floor) * np.array([0.3, 0.5, 0.7]),
        np.percentile(smooth, [85, 92, 96, 98, 99, 99.5]),
    ]
    for level in np.unique(levels):
        objects, _ = label(smooth > level)
        for idx, bounds in enumerate(find_objects(objects), start=1):
            y, x = bounds
            if x.stop - x.start < 5 or y.stop - y.start < max(12, 0.10 * height):
                continue
            candidate = _strip_candidate(smooth, objects[bounds] == idx, x, y)
            if candidate is None:
                continue
            score, r = candidate
            side = "left" if r.x_min + r.x_max < width else "right"
            candidates.setdefault(side, []).append(candidate)
    result = {}
    for side in sides(position):
        if side not in candidates:
            raise ValueError(f"No clear {side} gold strip. Draw the ROI manually.")
        best, r = max(candidates[side], key=lambda item: item[0])
        for score, other in candidates[side]:
            # Thresholds often produce several fits to the same strip. A
            # separate strip of similar quality needs a human decision.
            if score >= 0.9 * best and (
                other.bounds().x_max <= r.bounds().x_min
                or other.bounds().x_min >= r.bounds().x_max
                or other.y_max <= r.y_min
                or other.y_min >= r.y_max
            ):
                raise ValueError(
                    f"Ambiguous {side} gold strips. Draw the ROI manually."
                )
        if min(r.x_max - r.x_min, r.y_max - r.y_min) <= 2 * margin:
            raise ValueError(
                "Detection margin is too large. Reduce it or draw manually."
            )
        result[side] = GoldROI(
            r.x_min + margin,
            r.x_max - margin,
            r.y_min + margin,
            r.y_max - margin,
            r.slope,
        ).record()
    return result


def _profile(image, roi):
    rows = np.arange(roi.y_min, roi.y_max)
    if not roi.slope:
        return np.median(image[roi.y_min : roi.y_max], axis=0)
    # Rectify only the matching profile. Do not resample the measurement.
    width = image.shape[1]
    columns = np.arange(width) + roi.offset(rows)[:, None]
    valid = (columns >= 0) & (columns < width)
    values = image[rows[:, None], columns.clip(0, width - 1)]
    return np.nanmedian(np.where(valid, values, np.nan), axis=0)


def _shift(reference, current, roi, limit, reference_profile=None):
    """Match the strip and its flanks with normalized 1-D correlation."""
    validate_roi(reference, roi.bounds())
    width = reference.shape[1]
    a = _profile(reference, roi) if reference_profile is None else reference_profile
    b = _profile(current, roi)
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
    base = {s: GoldROI(**settings["rois"][s]) for s in names}
    for roi in base.values():
        validate_roi(reference, roi.bounds())
    profiles = {}
    if mode == "auto" and committed is None:
        profiles = {s: _profile(reference, r) for s, r in base.items()}
    plan = {}
    for pattern in patterns:
        image = raw[pattern, band]
        try:
            if committed is not None:
                record = committed[pattern]
                regions = {s: GoldROI(**record["rois"][s]) for s in names}
            else:
                edits = (
                    settings.get("overrides", {}).get(pattern)
                    if mode != "fixed" and pattern != ref
                    else None
                )
                dx = 0
                if mode == "auto" and pattern != ref and not edits:
                    shifts = [
                        _shift(reference, image, r, limit, profiles[s])
                        for s, r in base.items()
                    ]
                    if max(shifts) - min(shifts) > 3:
                        raise ValueError(
                            "Left and right shifts disagree by more than 3 px"
                        )
                    dx = int(np.rint(np.mean(shifts)))
                if edits:
                    regions = {s: GoldROI(**edits[s]) for s in names}
                    # A local manual rectangle may sample a different part of a
                    # sloping strip. Compare centers at its own mid-height.
                    shifts = []
                    for side, region in regions.items():
                        r = base[side]
                        dy = (region.y_min + region.y_max - r.y_min - r.y_max) / 2
                        change = (region.x_min + region.x_max - r.x_min - r.x_max) / 2
                        shifts.append(change - r.slope * dy)
                    dx = int(np.rint(np.mean(shifts)))
                else:
                    regions = {
                        s: replace(r, x_min=r.x_min + dx, x_max=r.x_max + dx)
                        for s, r in base.items()
                    }
                record = {
                    "rois": {s: r.record() for s, r in regions.items()},
                    "dx": dx,
                    "dy": 0,
                    "manual": bool(edits),
                }
            for r in regions.values():
                validate_roi(image, r.bounds())
            if (
                len(names) == 2
                and regions["left"].bounds().x_max > regions["right"].bounds().x_min
            ):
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
        roi = GoldROI(**regions[side])
        validate_roi(image, roi.bounds())
        y, x = np.mgrid[roi.y_min : roi.y_max, roi.x_min : roi.x_max]
        x += roi.offset(y)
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
        r = GoldROI(**regions[side])
        local_x = x - r.offset(y)
        inside = (
            (local_x >= r.x_min) & (local_x < r.x_max) & (y >= r.y_min) & (y < r.y_max)
        )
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
