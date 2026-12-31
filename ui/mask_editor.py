"""Frame-local, non-destructive edits to integer label images."""

from collections import deque

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi


def count_masks(labels):
    return int(np.count_nonzero(np.unique(labels)))


def split_at_line(region, stroke):
    pieces, n = ndi.label(region & ~stroke)
    if n != 2:
        raise ValueError(
            "Draw one line across the mask from outside to outside, leaving two pieces."
        )
    # Return cut pixels to the closest half so no signal is lost at the seam.
    nearest = ndi.distance_transform_edt(
        pieces == 0, return_distances=False, return_indices=True
    )
    return region & (pieces[tuple(nearest)] == 2)


def watershed_parts(region, frame, points, *, temporal=False):
    from skimage.feature import peak_local_max
    from skimage.segmentation import watershed

    if ndi.label(region)[1] != 1:
        raise ValueError("Watershed needs one connected mask.")
    distance = ndi.distance_transform_edt(np.pad(region, 1))[1:-1, 1:-1]
    if len(points) == 1:
        peaks = peak_local_max(
            distance,
            min_distance=max(2, int(distance.max() * 0.7)),
            num_peaks=2,
            exclude_border=False,
            labels=region.astype(int),
        )
    else:
        peaks = [(y, x) for x, y in points]
    if len(peaks) not in (2, 3, 4) or len(set(map(tuple, peaks))) != len(peaks):
        raise ValueError(
            "Use Two seeds and click two different cell centers inside the mask."
        )
    markers = np.zeros(region.shape, dtype=np.int32)
    for j, (y, x) in enumerate(peaks, 1):
        if not region[y, x]:
            raise ValueError("All seeds must be inside the same mask.")
        markers[y, x] = j
    gradient = ndi.gaussian_gradient_magnitude(frame.astype(float), 1)
    scale = np.percentile(gradient[region], 95)
    elevation = -distance / distance.max() + 0.35 * np.clip(
        gradient / (scale or 1), 0, 1
    )
    # A flat, merged footprint can have only one distance maximum. Give
    # neighboring-frame seeds comparable influence even on that single slope.
    compactness = 1.5 / np.sqrt(region.sum()) if temporal else 0
    return watershed(elevation, markers, mask=region, compactness=compactness)


def propose(labels, frame, action, coords):
    """All coordinates are image pixels in x,y order. Never mutate input."""
    h, w = labels.shape
    pts = [(int(x), int(y)) for x, y in coords]
    if not pts or any(not (0 <= x < w and 0 <= y < h) for x, y in pts):
        raise ValueError("Choose points inside the image.")
    values = [int(labels[y, x]) for x, y in pts]
    target = values[0]
    out = labels.astype(np.uint32, copy=True)
    new_id = int(out.max()) + 1
    if action in ("spot", "recover"):
        if len(pts) > (500 if action == "spot" else labels.size) or any(values):
            raise ValueError("Candidate overlaps an existing mask or is too large.")
        if new_id > np.iinfo(np.uint32).max:
            raise ValueError("No free mask label.")
        xs, ys = zip(*pts)
        out[ys, xs] = new_id
        if action == "recover" and (len(pts) <= 80 or ndi.label(out == new_id)[1] != 1):
            raise ValueError("Invalid missing cell proposal.")
    elif action in ("draw", "split"):
        canvas = Image.new("1", (w, h))
        pen = ImageDraw.Draw(canvas)
        if action == "draw":
            if len(set(pts)) < 3:
                raise ValueError("Trace a closed cell outline.")
            pen.polygon(pts, fill=1)
            area = np.asarray(canvas)
            if np.any(labels[area]):
                raise ValueError(
                    "Drawing overlaps a mask. Draw in background or delete that mask first."
                )
            out[area] = new_id
        else:
            pen.line(pts, fill=1)
            stroke = np.asarray(canvas)
            ids = np.unique(labels[stroke & (labels > 0)])
            if len(ids) != 1:
                raise ValueError(
                    "Cross exactly one mask. Zoom in or use Two seeds for touching cells."
                )
            out[split_at_line(labels == ids[0], stroke)] = new_id
    elif action in ("paint", "erase"):
        if not target:
            raise ValueError("Start the stroke inside a mask.")
        canvas = Image.new("1", (w, h))
        ImageDraw.Draw(canvas).line(pts, fill=1, width=3)
        brush = np.asarray(canvas)
        if action == "paint":
            out[brush & (labels == 0)] = target
        else:
            out[brush & (labels == target)] = 0
            if not 1 <= ndi.label(out == target)[1] <= ndi.label(labels == target)[1]:
                raise ValueError("Use Split or Delete to separate or remove a mask.")
    elif not target:
        raise ValueError("Click inside a mask.")
    elif action == "delete":
        out[labels == target] = 0
    elif action == "merge":
        if len(values) != 2 or values[1] in (0, target):
            raise ValueError("Click two different masks.")
        out[labels == values[1]] = target
    elif action in ("temporal", "three"):
        if len(pts) not in (2, 3, 4):
            raise ValueError("Expected two to four temporal seeds.")
        parts = watershed_parts(labels == target, frame, pts, temporal=True)
        for j in range(2, len(pts) + 1):
            out[parts == j] = new_id + j - 2
    elif action in ("watershed", "seeds"):
        if len(pts) != (1 if action == "watershed" else 2):
            raise ValueError("Select the required number of seeds.")
        out[watershed_parts(labels == target, frame, pts) == 2] = new_id
    else:
        raise ValueError("Unknown editing tool.")
    return out


class History:
    """Keep immutable source arrays and bounded per-frame undo stacks."""

    def __init__(self):
        self.original = {}
        self.undo = {}
        self.redo = {}

    def forget(self, i):
        for store in (self.original, self.undo, self.redo):
            store.pop(i, None)

    def change(self, i, current, action, candidate=None):
        undo = self.undo.setdefault(i, deque(maxlen=30))
        redo = self.redo.setdefault(i, deque(maxlen=30))
        if action in ("undo", "redo"):
            source, dest = (undo, redo) if action == "undo" else (redo, undo)
            if not source:
                raise ValueError("No more edits in this frame.")
            dest.append(current)
            return source.pop()
        if action == "reset":
            candidate = self.original.get(i)
        if candidate is None:
            raise ValueError("No edit to apply.")
        self.original.setdefault(i, current)
        undo.append(current)
        redo.clear()
        return candidate
