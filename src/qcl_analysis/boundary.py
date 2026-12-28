"""Use contiguous MS neighbors for Fourier padding, reflecting the remainder."""

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Margins:
    left: int = 0
    right: int = 0
    top: int = 0
    bottom: int = 0

    def extend(self, image, roi):
        return image[
            roi.y_min - self.top : roi.y_max + self.bottom,
            roi.x_min - self.left : roi.x_max + self.right,
        ]

    def pad(self, image, context, width):
        """Keep the center supplied by the caller, including validation injections."""
        h, w = image.shape
        expected = (h + self.top + self.bottom, w + self.left + self.right)
        if context.shape != expected:
            raise ValueError("Real padding does not match the selected crop.")
        area = context.copy()
        area[self.top : self.top + h, self.left : self.left + w] = image
        return np.pad(
            area,
            (
                (width - self.top, width - self.bottom),
                (width - self.left, width - self.right),
            ),
            mode="reflect",
        )


def _safe_depth(inner, outer):
    """Stop before the first suspect strip, even if another bright patch follows."""
    if not len(outer):
        return 0
    reference = np.median(inner, axis=0)
    if not np.isfinite(reference).all() or np.any(reference <= 0):
        return 0
    # Compare along the local normal to tolerate a gradual illumination gradient.
    # Check individual pixels as well as strip medians for tilted or short edges.
    deviation = np.abs(outer / reference - 1)
    suspect = (
        ~np.isfinite(deviation).all(axis=1)
        | (deviation.max(axis=1) > 0.25)
        | (np.median(deviation, axis=1) > 0.12)
    )
    stop = np.flatnonzero(suspect)
    return max(0, int(stop[0]) - 2) if len(stop) else len(outer)


def safe_margins(images, roi, width, gold=()):
    """Find a conservative rectangle shared by all bands of a tracked pattern.

    This estimates continuity, not physical material identity. Known gold ROIs
    are always excluded. Scan vertically last so both new corners are checked.
    """
    if width <= 0 or not images:
        return Margins()
    x, y, u, v = roi.x_min, roi.y_min, roi.x_max, roi.y_max
    h, w = images[0].shape
    if min(v - y, u - x) < 5 or any(a.shape != (h, w) for a in images):
        return Margins()
    # Inspect two extra pixels when possible to catch a nearby transition.
    left, right = min(x, width + 2), min(w - u, width + 2)
    top, bottom = min(y, width + 2), min(h - v, width + 2)
    for patch in gold:
        if patch.x_max <= x:
            left = min(left, max(0, x - patch.x_max - 2))
        elif patch.x_min >= u:
            right = min(right, max(0, patch.x_min - u - 2))
        elif patch.y_max <= y:
            top = min(top, max(0, y - patch.y_max - 2))
        elif patch.y_min >= v:
            bottom = min(bottom, max(0, patch.y_min - v - 2))
        else:
            return Margins()
    for a in images:
        region = a[y:v, x:u]
        left = min(left, _safe_depth(region[:, :5].T, a[y:v, x - left : x].T[::-1]))
        right = min(right, _safe_depth(region[:, -5:].T, a[y:v, u : u + right].T))
    left, right = min(width, left), min(width, right)
    for a in images:
        strip = a[:, x - left : u + right]
        top = min(top, _safe_depth(strip[y : y + 5], strip[y - top : y][::-1]))
        bottom = min(bottom, _safe_depth(strip[v - 5 : v], strip[v : v + bottom]))
    return Margins(left, right, min(width, top), min(width, bottom))
