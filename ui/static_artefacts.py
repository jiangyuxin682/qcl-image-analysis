"""Compact, stationary image defects in a QCL time series, in native pixels."""

import numpy as np
from scipy import ndimage as ndi

MIN_FRAMES = 12


def peaks(stack):
    """Find signed, persistent extrema. Process strips to bound temporary memory."""
    n, h, w = stack.shape
    if n < MIN_FRAMES:
        return []
    median = np.empty((h, w), np.float32)
    step = max(1, 8_000_000 // (n * w))

    # The halo covers the full support of the wider Gaussian.
    def contrast(y, stop):
        start = max(0, y - 10)
        a = np.asarray(stack[:, start : stop + 10], np.float32)
        result = ndi.gaussian_filter(a, (0, 0.8, 0.8)) - ndi.gaussian_filter(
            a, (0, 2.5, 2.5)
        )
        return result[:, y - start : stop - start]

    for y in range(0, h, step):
        median[y : y + step] = np.median(
            contrast(y, y + step), axis=0, overwrite_input=True
        )
    median -= np.median(median)
    strength = np.abs(median)
    noise = 1.4826 * np.median(strength)
    # A bright and a dark response can occur side by side. Keep distinct
    # extrema but reject weak opposite-sign rings of a stronger peak.
    extreme = ((median > 0) & (median == ndi.maximum_filter(median, 7))) | (
        (median < 0) & (median == ndi.minimum_filter(median, 7))
    )
    selected = (
        extreme
        & (strength > max(5 * noise, strength.max() * 1e-5))
        & (strength >= 0.5 * ndi.maximum_filter(strength, 7))
    )
    output = []
    for y0 in range(0, h, step):
        rows, cols = np.nonzero(selected[y0 : y0 + step])
        if not len(rows):
            continue
        values = contrast(y0, y0 + step)[:, rows, cols]
        for i, (dy, x) in enumerate(zip(rows, cols, strict=True)):
            x, y = int(x), int(dy + y0)
            peak = median[y, x]
            # Test both temporal coverage and stability in each third. A short
            # contraction that is absent for most frames cannot qualify.
            times = values[:, i] / peak
            present = times > 0.25
            if (
                present.mean() < 0.84
                or min(a.mean() for a in np.array_split(present, 3)) < 0.70
            ):
                continue
            if np.median(np.abs(times - 1)) > 0.50:
                continue
            top, left = max(0, y - 5), max(0, x - 5)
            patch = median[top : y + 6, left : x + 6] / peak
            ids, _ = ndi.label(patch >= 0.4, np.ones((3, 3)))
            yy, xx = np.nonzero(ids == ids[y - top, x - left])
            if len(xx) > 24 or max(np.ptp(yy), np.ptp(xx)) > 5:
                continue
            output.append(
                {
                    "x": x,
                    "y": y,
                    "bright": bool(peak > 0),
                    "hits": int(present.sum()),
                    "strong": bool(
                        abs(peak) > 9 * noise
                        and present.mean() >= 0.95
                        and np.median(np.abs(times - 1)) < 0.3
                    ),
                    "points": np.column_stack([xx + left, yy + top]).tolist(),
                }
            )
    return output


def confirmed(shape, primary, others, *, uncertain=None):
    """Match locations only. Band polarity and signal magnitude may differ."""
    mask = np.zeros(shape, bool)
    evidence = []
    for p in primary:
        bands = []
        for band, group in others.items():
            if any((q["x"] - p["x"]) ** 2 + (q["y"] - p["y"]) ** 2 <= 9 for q in group):
                bands.append(band)
        if not (bands if others else p["strong"]):
            continue
        if uncertain is not None and len(others) >= 2 and len(bands) == 1:
            uncertain.append({**p, "bands": bands})
            continue
        xx, yy = zip(*p["points"], strict=True)
        mask[yy, xx] = True
        evidence.append(
            {k: p[k] for k in ("x", "y", "bright", "hits")} | {"bands": bands}
        )
    return mask, evidence


def static_offset(stack, mask):
    """Estimate the fixed component only. A passing cell can still change intensity."""
    if not mask.any():
        return None
    if mask.all():
        raise ValueError("Leave some unmasked pixels for interpolation.")
    yy, xx = np.nonzero(mask)
    # Interpolate each region from its unmasked rim. Remove the median residual
    # across time rather than replacing a cell's changing signal in every frame.
    offsets = np.zeros(len(xx), np.float32)
    for i, (y, x) in enumerate(zip(yy, xx, strict=True)):
        roi = np.s_[max(0, y - 4) : y + 5, max(0, x - 4) : x + 5]
        clear = ~mask[roi]
        if not clear.any():
            raise ValueError("The static map must contain only small regions.")
        local = stack[:, roi[0], roi[1]][:, clear]
        offsets[i] = np.median(stack[:, y, x] - np.median(local, axis=1))
    return offsets


class StaticMap:
    def __init__(
        self,
        stack,
        mask=None,
        evidence=(),
        bands=(),
        skipped=(),
        *,
        uncertain=(),
        basis=None,
    ):
        self.detected = np.zeros(stack.shape[1:], bool) if mask is None else mask
        self.evidence = evidence
        self.bands = bands
        self.skipped = skipped
        self.basis = basis
        self.candidates = []
        for p in uncertain:
            x, y = p["x"], p["y"]
            if self.detected[max(0, y - 2) : y + 3, max(0, x - 2) : x + 3].any():
                continue
            if not any(
                (x - q["x"]) ** 2 + (y - q["y"]) ** 2 <= 9 for q in self.candidates
            ):
                self.candidates.append(p)
        self.decisions = {}
        self.refined = []
        self.warning = ""
        try:
            self.update(stack, self.detected, True)
        except ValueError as exc:
            # An overly dense candidate map must not block loading the images.
            self.warning = str(exc)
            self.detected = np.zeros(stack.shape[1:], bool)
            self.update(stack, self.detected, False)

    def update(self, stack, mask, enabled):
        if mask.shape != stack.shape[1:]:
            raise ValueError("Static map dimensions must match the image.")
        if mask.sum() > max(25, min(10000, mask.size * 0.05)):
            raise ValueError(
                "Static map covers too many pixels. Use only compact defects."
            )
        offset = static_offset(stack, mask) if enabled else None
        self.mask = mask
        self.enabled = enabled
        self.offset = offset
        # This margin is for review only. Never modify its intensity values.
        self.buffer = ndi.maximum_filter(mask, 5) if offset is not None else None

    @property
    def excluded(self):
        return self.mask if self.enabled and self.offset is not None else None

    def corrected(self, frame):
        if self.offset is None:
            return frame
        out = frame.astype(np.float32)
        out[self.mask] -= self.offset
        return out

    def covers(self, points):
        if self.excluded is None:
            return False
        xx, yy = zip(*points, strict=True)
        return bool(self.mask[yy, xx].mean() >= 0.5)

    def near(self, spot):
        if self.buffer is None:
            return False
        x, y, r, b = spot["box"]
        xx, yy = zip(*spot["points"], strict=True)
        return self.covers(spot["points"]) or (
            self.buffer[(y + b - 1) // 2, (x + r - 1) // 2]
            and self.buffer[yy, xx].mean() >= 0.75
        )

    def refine(self, stack, masks):
        """Check unresolved locations again using only exposed background."""
        if (
            not self.enabled
            or not self.candidates
            or not np.array_equal(self.mask, self.detected)
        ):
            return []
        updated = self.mask.copy()
        promoted = []
        for key, p in enumerate(self.candidates):
            if key in self.decisions:
                continue
            x, y = p["x"], p["y"]
            roi = np.s_[max(0, y - 4) : y + 5, max(0, x - 4) : x + 5]
            clear = [i for i in range(len(stack)) if not masks[i][roi].any()]
            if len(clear) < MIN_FRAMES or clear[-1] - clear[0] < len(stack) // 2:
                continue
            patches = stack[clear, roi[0], roi[1]]
            center = np.median(
                stack[clear, max(0, y - 1) : y + 2, max(0, x - 1) : x + 2], axis=(1, 2)
            )
            background = np.median(patches, axis=(1, 2))
            diff = center - background
            noise = 1.4826 * np.median(np.abs(patches - background[:, None, None]))
            level = np.median(diff)
            if abs(level) <= 3 * noise or np.mean(diff / level > 0.25) < 0.9:
                continue
            xx, yy = zip(*p["points"], strict=True)
            updated[yy, xx] = True
            promoted.append(key)
        if not promoted:
            return []
        added = updated & ~self.mask
        self.update(stack, updated, True)
        self.detected = updated
        self.refined.extend(promoted)
        self.decisions.update(dict.fromkeys(promoted, "refined"))
        # Rerun only if a small instance is primarily on newly confirmed pixels.
        affected = []
        for i, labels in masks.items():
            ids, counts = np.unique(labels[added], return_counts=True)
            for k, count in zip(ids, counts, strict=True):
                if k and np.count_nonzero(labels == k) <= min(80, 2 * count):
                    affected.append(i)
                    break
        return sorted(affected)

    def info(self):
        return {
            "enabled": self.enabled,
            "regions": ndi.label(self.mask, np.ones((3, 3)))[1],
            "pixels": int(self.mask.sum()),
            "bands": self.bands,
            "skipped": self.skipped,
            "basis": self.basis,
            "refined": len(self.refined),
            "uncertain": [
                {
                    "id": i,
                    "x": p["x"],
                    "y": p["y"],
                    "hits": p["hits"],
                    "bands": p["bands"],
                }
                for i, p in enumerate(self.candidates)
                if i not in self.decisions
            ],
            "warning": self.warning,
            "manual": not np.array_equal(self.mask, self.detected),
            "evidence": self.evidence,
        }
