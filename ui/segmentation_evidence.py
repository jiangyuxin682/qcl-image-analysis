"""Independent QCL predictions and comparisons. Only explicit edits can change masks."""

from collections import defaultdict

import numpy as np
from scipy import ndimage as ndi

if __package__:
    from .review_events import overlap, revised_labels
    from .static_artefacts import StaticMap
    from .temporal import objects
else:
    from review_events import overlap, revised_labels
    from static_artefacts import StaticMap
    from temporal import objects


def normalize(frame):
    low, high = np.percentile(frame, [1, 99])
    return np.clip((frame - low) / (high - low + 1e-10), 0, 1)


def agreement_level(score):
    if score is None:
        return None
    if not score:
        return "Uncertain"
    return "High" if score >= 0.85 else "Medium" if score >= 0.70 else "Low"


def overlap_table(a, b):
    """Sparse intersections, including masks with large nonsequential IDs."""
    both = (a > 0) & (b > 0)
    pairs, sizes = np.unique(
        (a[both].astype(np.uint64) << 32) | b[both].astype(np.uint32),
        return_counts=True,
    )
    result = defaultdict(dict)
    for pair, n in zip(pairs.tolist(), sizes.tolist(), strict=True):
        result[pair >> 32][pair & 0xFFFFFFFF] = n
    return result


def boundary_score(a, b, k, j, box, other_box):
    """Symmetric fraction of inner boundary pixels within one pixel of the other rim."""
    x, y, r, s = box
    u, v, w, h = other_box
    sl = np.s_[min(y, v) : max(s, h), min(x, u) : max(r, w)]
    first, second = a[sl] == k, b[sl] == j
    first &= ~ndi.binary_erosion(first)
    second &= ~ndi.binary_erosion(second)
    hits = (first & ndi.binary_dilation(second)).sum() + (
        second & ndi.binary_dilation(first)
    ).sum()
    return float(hits / (first.sum() + second.sum()))


def compare(primary, cells, alternate):
    others = objects(alternate)
    counts = overlap_table(primary, alternate)
    parents = defaultdict(set)
    children = defaultdict(set)
    for k, overlaps in counts.items():
        for j, n in overlaps.items():
            if n >= 0.2 * cells[k].area and n >= 0.2 * others[j].area:
                parents[j].add(k)
                children[k].add(j)
    result = {}
    for k, cell in cells.items():

        def iou(j, k=k, cell=cell):
            n = counts[k][j]
            return n / (cell.area + others[j].area - n)

        best = max(counts[k], key=iou, default=None)
        if best is None:
            result[k] = (0.0, None, None, False, set())
            continue
        target = others[best]
        rim = boundary_score(primary, alternate, k, best, cell.box, target.box)
        result[k] = (
            iou(best),
            rim,
            abs(target.area - cell.area) / cell.area,
            len(children[k]) >= 2,
            parents[best] - {k},
        )
    return result


def missing_candidates(w, i, alternate):
    """Recover only spatially isolated omissions with two-sided evidence."""
    if not 0 < i < len(w.stack) - 1:
        return
    neighbors = {}
    for j in range(max(0, i - 2), min(i + 3, len(w.stack))):
        if j != i and j in w.masks:
            neighbors[j] = (objects(w.masks[j]), overlap_table(alternate, w.masks[j]))
    for k, cell in objects(alternate).items():
        if cell.edge or cell.area <= 80:
            continue
        x, y, r, b = cell.box
        sl = np.s_[y:b, x:r]
        empty = (alternate[sl] == k) & (w.masks[i][sl] == 0)
        if (
            empty.sum() <= 80
            or empty.sum() < 0.9 * cell.area
            or ndi.label(empty)[1] != 1
        ):
            continue
        # Skip compact, fixed artefacts. A large cell may span a few bad pixels.
        if w.static.enabled and (w.static.mask[sl] & empty).sum() > 0.1 * empty.sum():
            continue
        support = [0.0, 0.0]
        for j, (cells, counts) in neighbors.items():
            for key, n in counts[k].items():
                score = n / (cell.area + cells[key].area - n)
                support[int(j > i)] = max(support[int(j > i)], score)
        if min(support) < 0.30:
            continue
        ys, xs = np.where(empty)
        yield {
            "index": i,
            "kind": "Missing cell candidate",
            "action": "recover",
            "box": list(cell.box),
            "points": np.column_stack((xs + x, ys + y)).tolist(),
            "support": support,
            "queue": "edits",
            "enhanced": True,
        }


def hollow_centers(a, b, labels, defects):
    """Exploratory dual-band depressions. A missing hollow has no QC meaning."""
    blocked = ndi.maximum_filter(defects, 7)
    clear = (ndi.maximum_filter(labels, 9) == 0) & ~blocked
    if clear.sum() < 20:
        return []
    maps = []
    for image in (a, b):
        dark = ndi.gaussian_filter(image, 4) - ndi.gaussian_filter(image, 1)
        sample = dark[clear]
        noise = 1.4826 * np.median(np.abs(sample - np.median(sample)))
        if noise <= 0:
            return []
        maps.append(dark / noise)
    primary, other = maps
    peaks = (
        (primary == ndi.maximum_filter(primary, 7))
        & (primary >= 3)
        & (other >= 3)
        & ~blocked
    )
    centers = []
    for k, cell in objects(labels).items():
        x, y, r, s = cell.box
        sl = np.s_[y:s, x:r]
        region = labels[sl] == k
        depth = ndi.distance_transform_edt(np.pad(region, 1))[1:-1, 1:-1]
        candidates = np.argwhere(peaks[sl] & (depth >= 4))
        used = np.zeros_like(region)
        for v, u in sorted(candidates, key=lambda p: -primary[sl][tuple(p)]):
            if used[v, u]:
                continue
            parts, _ = ndi.label(
                (depth >= 2) & (primary[sl] >= primary[y + v, x + u] * 0.5)
            )
            spot = parts == parts[v, u]
            used |= spot
            if spot.sum() >= 4:
                centers.append((int(x + u), int(y + v)))
    return centers


class Evidence:
    def __init__(self):
        self.absorbance = None
        self.note = ""
        self.reset()

    def reset(self):
        self.maps = {}
        self.predictions = {"difference": {}, "blend": {}}
        self.active = ()
        self.missing = False
        self.scores = {}

    def info(self, w):
        source = w.source or {}
        eligible = (
            source.get("stage") == "baseline"
            and source.get("wavenumber") == 1555
            and w.stack.nbytes <= 256 * 1024**2
        )
        return {
            "eligible": eligible,
            "difference": eligible and self.absorbance is not None,
            "blend": eligible
            and w.secondary is not None
            and source.get("aux_band") == 1658,
            "active": list(self.active),
            "missing": self.missing,
            "note": self.note,
        }

    def corrected(self, w, name, stack, i):
        if not w.static.enabled or w.static.offset is None:
            return stack[i]
        if name not in self.maps:
            self.maps[name] = StaticMap(stack, w.static.mask)
        return self.maps[name].corrected(stack[i])

    def image(self, w, i, name):
        if name not in self.predictions or not self.info(w)[name]:
            raise ValueError("This comparison image is unavailable.")
        if name == "difference":
            a, l = self.absorbance
            return self.corrected(w, "1555", a, i) - self.corrected(w, "1502", l, i)
        a = w.static.corrected(w.stack[i])
        b = self.corrected(w, "1658", w.secondary, i)
        return 0.9 * normalize(a) + 0.1 * normalize(b)

    def step(self, w, i, names):
        if not (w.settings or {}).get("model") or i not in w.masks:
            raise ValueError(
                "A primary model result is required for image comparisons."
            )
        for name in names:
            if name not in self.predictions or not self.info(w)[name]:
                raise ValueError("Comparison input unavailable.")
            store = self.predictions[name]
            if i not in store:
                labels, _ = w.predict(self.image(w, i, name), w.settings)
                store[i] = labels.astype(np.uint32, copy=False)
        return {"done": i + 1}

    def frame(self, w, i):
        if (
            not self.active
            or i not in w.masks
            or any(i not in self.predictions[n] for n in self.active)
        ):
            return {}
        if i in self.scores:
            return self.scores[i]
        labels = w.masks[i]
        cells = objects(labels)
        checks = {
            name: compare(labels, cells, self.predictions[name][i])
            for name in self.active
        }
        result = {}
        for k in cells:
            items = [t[k] for t in checks.values()]
            agreement = min(m[0] for m in items)
            rim = min((m[1] for m in items if m[1] is not None), default=None)
            delta = max((m[2] for m in items if m[2] is not None), default=None)
            conflict = None
            joined = []
            if len(items) == 2:
                if all(m[3] for m in items):
                    conflict = "Possible merge"
                elif items[0][4] & items[1][4]:
                    conflict = "Possible over-segmentation"
                    joined = sorted(items[0][4] & items[1][4])
                elif max(m[0] for m in items) < 0.70:
                    conflict = "Uncertain boundary"
            result[k] = {
                "agreement": agreement,
                "confidence": agreement_level(agreement),
                "boundary_stability": rim,
                "comparison_area_delta": delta,
                "difference_iou": checks["difference"][k][0]
                if "difference" in checks
                else None,
                "blend_iou": checks["blend"][k][0] if "blend" in checks else None,
                "disagreement": conflict,
                "comparison_neighbors": joined,
            }
        self.scores[i] = result
        return result

    def activate(self, w, names, missing):
        if any(
            n not in self.predictions or not set(w.masks).issubset(self.predictions[n])
            for n in names
        ):
            raise ValueError("Finish the comparison pass before checking masks.")
        self.active = tuple(n for n in self.predictions if n in names)
        self.missing = bool(
            missing and "difference" in self.active and len(w.masks) == len(w.stack)
        )
        self.scores.clear()
        w.cell_qc = w.qc_job = None

    def review(self, w, issues):
        """Attach confidence to existing findings and add only corroborated new ones."""
        by_frame = defaultdict(list)
        for event in issues:
            if not event.get("applied"):
                by_frame[event["index"]].append(event)
        for i, labels in sorted(w.masks.items()):
            metrics = self.frame(w, i)
            manual = revised_labels(w, i, labels)
            if self.missing:
                for proposal in missing_candidates(
                    w, i, self.predictions["difference"][i]
                ):
                    for gap in by_frame[i]:
                        if (
                            gap["kind"] == "Possible gap"
                            and overlap(gap, proposal) >= 0.35
                        ):
                            proposal["group"] = gap["group"]
                            break
                    issues.append(proposal)
            if not metrics:
                continue
            covered = set()
            for event in by_frame[i]:
                x, y, r, b = event["box"]
                ids, counts = np.unique(labels[y:b, x:r], return_counts=True)
                ids = [
                    int(k)
                    for k, n in zip(ids, counts, strict=True)
                    if k and n >= 0.2 * (b - y) * (r - x)
                ]
                if not ids:
                    continue
                covered.update(ids)
                metric = min((metrics[k] for k in ids), key=lambda m: m["agreement"])
                event.update(
                    agreement=metric["agreement"], confidence=metric["confidence"]
                )
            cells = objects(labels)
            for k in cells:
                metric = metrics[k]
                related = {k, *metric["comparison_neighbors"]}
                if (
                    related & (covered | manual)
                    or any(cells[key].edge or cells[key].area <= 80 for key in related)
                    or not metric["disagreement"]
                    or metric["disagreement"] == "Uncertain boundary"
                    and metric["agreement"] >= 0.4
                ):
                    continue
                covered.update(related)
                boxes = np.array([cells[key].box for key in related])
                box = boxes.min(axis=0)[:2].tolist() + boxes.max(axis=0)[2:].tolist()
                metric = min(
                    (metrics[key] for key in related), key=lambda m: m["agreement"]
                )
                issues.append(
                    {
                        "index": i,
                        "kind": metrics[k]["disagreement"],
                        "box": box,
                        "points": [],
                        "queue": "continuity",
                        "enhanced": True,
                        "agreement": metric["agreement"],
                        "confidence": metric["confidence"],
                    }
                )

    def overlay(self, w, i, mode, preview):
        labels = w.masks.get(i)
        if labels is None:
            return preview(w.stack[i], None, "Original")
        if mode == "Hollows":
            if not self.info(w)["blend"]:
                raise ValueError(
                    "Hollow candidates need baseline-corrected 1555 and 1658."
                )
            points = hollow_centers(
                w.static.corrected(w.stack[i]),
                self.corrected(w, "1658", w.secondary, i),
                labels,
                w.static.mask,
            )
            return preview(w.stack[i], labels, mode, points)
        if mode == "Missing":
            out = labels.copy().astype(np.uint32)
            if self.missing:
                for event in missing_candidates(
                    w, i, self.predictions["difference"][i]
                ):
                    x, y = zip(*event["points"], strict=True)
                    out[y, x] = int(out.max()) + 1
            return preview(w.stack[i], out, "Suggested", labels)
        colors = {
            "High": "good",
            "Medium": "review",
            "Low": "low",
            "Uncertain": "unknown",
        }
        levels = {
            str(k): colors[row["confidence"]]
            for k, row in self.frame(w, i).items()
            if mode == "Confidence"
            or row["confidence"] != "High"
            or row["disagreement"]
        }
        return preview(w.stack[i], labels, "Quality", levels)
