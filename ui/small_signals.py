"""Review-only proposals for compact signals missed by framewise segmentation."""

import numpy as np
from scipy import ndimage as ndi


def candidates(frame, labels, *, invert=False, sensitivity=4.0, maximum=80):
    """Find isolated local peaks and propose their half-prominence footprints.

    Work at native resolution. Robust thresholds use unlabelled background,
    and the wider Gaussian estimates the local background around each spot.
    """
    if not 2 <= sensitivity <= 12 or not 1 <= maximum <= 500:
        raise ValueError("Use sensitivity 2–12 and maximum area 1–500 px².")
    signal = frame.astype(float)
    if invert:
        signal *= -1
    background = ndi.maximum_filter(labels, 5) == 0
    if not background.any():
        return []
    smooth = ndi.gaussian_filter(signal, 0.8)
    contrast = smooth - ndi.gaussian_filter(signal, 5)
    sample = contrast[background]
    center = np.median(sample)
    noise = 1.4826 * np.median(np.abs(sample - center))
    span = np.ptp(np.percentile(smooth, (1, 99)))
    threshold = max(center + sensitivity * noise, 0.12 * span)
    peaks = (
        background
        & (contrast > threshold)
        & (contrast == ndi.maximum_filter(contrast, 5))
    )
    # A single connected region is reviewed only once, at its strongest peak.
    spots, _ = ndi.label((contrast > threshold / 2) & (labels == 0), np.ones((3, 3)))
    output = []
    seen = set()
    for y, x in sorted(zip(*np.nonzero(peaks)), key=lambda p: -contrast[p]):
        key = spots[y, x]
        if key in seen:
            continue
        seen.add(key)
        radius = int(np.ceil(np.sqrt(maximum))) + 2
        top, left = max(0, y - radius), max(0, x - radius)
        roi = np.s_[top : y + radius + 1, left : x + radius + 1]
        parts, _ = ndi.label(contrast[roi] >= contrast[y, x] / 2, np.ones((3, 3)))
        region = parts == parts[y - top, x - left]
        if region.sum() > maximum or np.any(labels[roi][region]):
            continue
        ys, xs = np.nonzero(region)
        if (
            xs.min() == 0
            or ys.min() == 0
            or xs.max() == region.shape[1] - 1
            or ys.max() == region.shape[0] - 1
        ):
            continue
        xs += left
        ys += top
        output.append(
            {
                "box": [
                    int(xs.min()),
                    int(ys.min()),
                    int(xs.max() + 1),
                    int(ys.max() + 1),
                ],
                "points": np.column_stack([xs, ys]).tolist(),
            }
        )
    return output
