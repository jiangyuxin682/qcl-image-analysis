"""Independent cell-free reference selection and read-only temporal diagnostics."""
import numpy as np
from scipy.ndimage import (
    binary_erosion,
    binary_fill_holes,
    distance_transform_edt,
    find_objects,
    sobel,
    uniform_filter,
)
from skimage.filters import threshold_otsu

from .baseline import correct_absorbance_baselines
from .cropping import crop_image


def reference_statistic(values, statistic):
    if not np.isfinite(values).all() or (values <= 0).any():
        raise ValueError("Reference pixels must have finite positive signals.")
    if statistic == "mean":
        return float(np.mean(values))
    if statistic == "median":
        return float(np.median(values))
    if statistic == "trimmed":
        ordered = np.sort(values.ravel())
        trim = ordered.size // 10
        return float(ordered[trim:ordered.size - trim].mean())
    raise ValueError("Unknown reference statistic.")


def _upper_limit(values, multiple):
    median = np.median(values)
    scale = 1.4826 * np.median(abs(values - median))
    return median + multiple * max(scale, 1e-12)


def _intensity_class(a, valid, wn, polarity):
    """Return the oriented intensity class before any edge or uniformity tests."""
    lo, hi = np.percentile(a[valid], [1, 99])
    if hi <= lo:
        raise ValueError(f"No usable contrast at {wn} cm⁻¹. Choose another band or a manual ROI.")
    # Normalize each band separately. Keep the original signals for R0.
    scaled = (np.where(valid, a, lo) - lo) / (hi - lo)
    if polarity == "dark":
        scaled = 1 - scaled
    bounded = np.clip(scaled, 0, 1)
    samples = bounded[valid]
    threshold = threshold_otsu(samples)
    high = samples > threshold
    if high.all() or not high.any():
        raise ValueError(f"Cannot separate intensities at {wn} cm⁻¹. Try a manual ROI.")
    separation = (high.mean() * (~high).mean()
                  * (samples[high].mean() - samples[~high].mean()) ** 2 / samples.var())
    return scaled, bounded, threshold, separation


def cell_geometry(band_masks, closing_radius, boundary_margin):
    """Construct full-crop masks. A hole has no four-connected path to the edge."""
    combined = np.logical_or.reduce(list(band_masks.values()))
    original = binary_fill_holes(combined) & ~combined
    closed = combined
    if closing_radius and combined.any():
        # Euclidean disk closing. Extend the exterior so erosion cannot cut
        # artificial gaps in cells touching the image boundary.
        r = closing_radius
        padded = np.pad(combined, r + 1)
        grown = distance_transform_edt(~padded) <= r
        closed = (distance_transform_edt(grown) > r)[r+1:-r-1, r+1:-r-1]
    filled = binary_fill_holes(closed)
    # Closing may swallow a small original hole completely. Keep it in the
    # original mask. Pixels used only as bridges are not new enclosed areas.
    newly_enclosed = filled & ~closed & ~original
    excluded = filled
    if boundary_margin and filled.any():
        excluded = distance_transform_edt(~filled) <= boundary_margin
    return {
        **band_masks,
        "combined_cell_mask": combined,
        "closed_cell_mask": closed,
        "original_enclosed_region_mask": original,
        "closing_only_enclosed_region_mask": newly_enclosed,
        "enclosed_region_mask": original | newly_enclosed,
        "filled_cell_mask": filled,
        "cell_exclusion_mask": excluded,
    }


def cellpose_input(image, polarity):
    """Use a contrast-oriented log copy. Invalid values never enter the reference."""
    valid = np.isfinite(image) & (image > 0)
    if not valid.any():
        raise ValueError("No valid signal for Cellpose.")
    frame = np.log10(np.where(valid, image, np.median(image[valid])))
    return -frame if polarity == "bright" else frame


def instance_coverage(labels):
    """Fill holes within each individual cell before merging touching instances."""
    occupied = labels > 0
    filled = occupied.copy()
    for index, box in enumerate(find_objects(labels), 1):
        if box is not None:
            filled[box] |= binary_fill_holes(labels[box] == index)
    return filled, filled & ~occupied


def cellpose_geometry(coverages, boundary_margin):
    filled = np.logical_or.reduce([mask for mask, _ in coverages])
    holes = np.logical_or.reduce([holes for _, holes in coverages])
    excluded = distance_transform_edt(~filled) <= boundary_margin if boundary_margin else filled
    return {"filled_cell_mask": filled, "enclosed_region_mask": holes,
            "cell_exclusion_mask": excluded}


def cell_overlay(masks):
    if not masks:
        return {}
    filled = masks["filled_cell_mask"]
    contour = filled & ~binary_erosion(filled, border_value=1)
    overlay = {
        "cell_contour_pixels": np.argwhere(contour).tolist(),
        "enclosed_region_pixels": np.argwhere(masks["enclosed_region_mask"]).tolist(),
    }
    if "original_enclosed_region_mask" in masks:
        overlay.update(original_enclosed_count=int(masks["original_enclosed_region_mask"].sum()),
                       closing_only_count=int(masks["closing_only_enclosed_region_mask"].sum()))
    return overlay


def robust_reference(images, bands, search_roi=None, polarity="bright", minimum=25, *,
                     exclude_interiors=True, closing_radius=2, boundary_margin=2,
                     masks=None, coverage=None):
    """Intersect uniform candidate interiors in the selected bands of ONE pattern."""
    if polarity not in ("bright", "dark") or minimum < 1:
        raise ValueError("Choose bright or dark background and a positive minimum pixel count.")
    region = search_roi.as_slices() if search_roi else np.s_[:, :]
    if search_roi:
        crop_image(images[bands[0]], search_roi, copy=False)
    valid = np.logical_and.reduce([
        np.isfinite(a[region]) & (a[region] > 0) for a in images.values()
    ])
    if valid.sum() < minimum:
        raise ValueError("Too few valid reference pixels across bands. Expand the search area.")
    selected = valid.copy()
    weak = []
    cells = {}
    for wn in bands:
        image = images[wn]
        scaled, bounded, threshold, separation = _intensity_class(image[region], valid, wn, polarity)
        if separation < 0.70:
            weak.append(str(wn))
        if exclude_interiors and coverage is None:
            # Search rectangles constrain R0, but must not cut open a contour.
            usable = np.isfinite(image) & (image > 0)
            if search_roi or not np.array_equal(valid, usable):
                _, full, cutoff, _ = _intensity_class(image, usable, wn, polarity)
            else:
                full, cutoff = bounded, threshold
            cells[f"cell_mask_{wn}"] = usable & (full <= cutoff)
        candidate = valid & (bounded > threshold)
        candidate &= scaled <= _upper_limit(scaled[candidate], 4)
        # Exclude interfaces and neighborhoods of invalid pixels or hot spots.
        interior = binary_erosion(candidate, structure=np.ones((3, 3), bool))
        if not interior.any():
            raise ValueError(f"No uniform interior at {wn} cm⁻¹. Try another band or a manual ROI.")
        gradient = np.hypot(sobel(bounded, 0), sobel(bounded, 1))
        variance = uniform_filter(bounded**2, 3) - uniform_filter(bounded, 3)**2
        sd = np.sqrt(np.maximum(0, variance))
        selected &= (interior & (gradient <= _upper_limit(gradient[interior], 3))
                     & (sd <= _upper_limit(sd[interior], 3)))
    if coverage is not None:
        selected &= ~coverage["cell_exclusion_mask"][region]
    elif exclude_interiors:
        geometry = cell_geometry(cells, closing_radius, boundary_margin)
        selected &= ~geometry["cell_exclusion_mask"][region]
        if masks is not None:
            masks.update(geometry)
    pixels = np.argwhere(selected)
    if len(pixels) < minimum:
        raise ValueError(f"Only {len(pixels)} candidate pixels (minimum {minimum}). "
                         "Review the search area, choose a single band or use a manual ROI.")
    if search_roi:
        pixels += [search_roi.y_min, search_roi.x_min]
    warning = f"Weak intensity separation at {', '.join(weak)} cm⁻¹. Inspect the mask." if weak else ""
    return pixels, warning


def temporal_qc(records, selections, patterns, shape, mapping):
    """Annotate committed values only. No point selection or temporal smoothing."""
    index = {p: {} for p in patterns}
    for row in records:
        index[row["pattern"]][row["wavenumber"]] = row
    previous = None
    for pattern in patterns:
        current = np.zeros(shape, bool)
        current[tuple(selections[pattern].T)] = True
        overlap = None if previous is None else float(
            np.count_nonzero(current & previous) / np.count_nonzero(current | previous)
        )
        previous = current
        signal = {wn: np.array([[np.log10(row["r0"])]])
                  for wn, row in index[pattern].items()}
        offsets = correct_absorbance_baselines(signal, mapping) if mapping else {}
        for wn in signal:
            index[pattern][wn].update(
                mask_jaccard=overlap,
                baseline_reference_offset=float(offsets[wn].corrected[0, 0]) if wn in offsets else None,
            )
