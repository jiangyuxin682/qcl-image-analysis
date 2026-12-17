"""Local temporal QC on immutable label snapshots, independent of track IDs."""

from dataclasses import dataclass

import numpy as np
from scipy import ndimage as ndi
from scipy.optimize import linear_sum_assignment
from scipy.spatial.distance import cdist


@dataclass(frozen=True)
class Options:
    window: int = 2
    margin: int = 10
    decrease: int = 20
    overlap: int = 30
    persistence: int = 2
    exclude_edges: bool = True
    suggest: bool = True
    increases: bool = True
    gaps: bool = True

    def __post_init__(self):
        for key, low, high in (
            ("window", 1, 12),
            ("margin", 0, 500),
            ("decrease", 0, 100),
            ("overlap", 1, 100),
            ("persistence", 1, self.window),
        ):
            v = getattr(self, key)
            if type(v) is not int or not low <= v <= high:
                raise ValueError(f"{key} must be an integer from {low} to {high}.")


@dataclass
class Cell:
    area: int
    center: tuple
    box: tuple
    edge: bool


def objects(labels):
    # Dense internal indices avoid allocating up to max ID for sparse imported TIFFs.
    ids, inv, areas = np.unique(labels, return_inverse=True, return_counts=True)
    offset = int(ids[0] != 0)
    dense = inv.reshape(labels.shape).astype(np.int32) + offset
    boxes = ndi.find_objects(dense)
    h, w = labels.shape
    cells = {}
    for k, (ys, xs) in enumerate(boxes):
        j = k + 1 - offset
        y, x = np.nonzero(dense[ys, xs] == k + 1)
        box = (xs.start, ys.start, xs.stop, ys.stop)
        cells[int(ids[j])] = Cell(
            int(areas[j]),
            (float(x.mean() + xs.start), float(y.mean() + ys.start)),
            box,
            xs.start == 0 or ys.start == 0 or xs.stop == w or ys.stop == h,
        )
    return cells


def match(anchor, label, source, other, cells, opt):
    """Fraction of each neighboring cell covered by the anchor, in a local search box."""
    x, y, r, b = anchor.box
    inside = source[y:b, x:r] == label
    ids, counts = np.unique(other[y:b, x:r][inside], return_counts=True)
    group = []
    m = opt.margin
    for id_, n in zip(ids, counts, strict=True):
        if not id_:
            continue
        cell = cells[int(id_)]
        u, v = cell.center
        if (
            x - m <= u < r + m
            and y - m <= v < b + m
            and 100 * int(n) >= opt.overlap * cell.area
        ):
            group.append(cell)
    return group


def event(i, cell, kind, previous, current, change):
    return {
        "index": i,
        "box": cell.box,
        "kind": kind,
        "previous": previous,
        "current": current,
        "change": round(change, 1),
        "points": [],
        "strong": False,
    }


def seeds(groups, region):
    # Pair centers geometrically, since labels can be permuted on every frame.
    centers = np.array([[c.center for c in group] for group in groups])
    for j in range(1, len(groups)):
        _, order = linear_sum_assignment(cdist(centers[0], centers[j]))
        centers[j] = centers[j, order]
    xy = np.argwhere(region)[:, ::-1]
    points = xy[cdist(centers.mean(axis=0), xy).argmin(axis=1)]
    if len(np.unique(points, axis=0)) != len(points):
        return []
    return points.tolist()


def consistent_parts(parts, ids, neighbors):
    """Require a separate matching neighbor for each proposed half on both sides."""
    for labels in neighbors:
        matched = set()
        for id_ in ids:
            region = parts == id_
            values, counts = np.unique(labels[region], return_counts=True)
            j = counts.argmax()
            other = values[j]
            union = region.sum() + np.count_nonzero(labels == other) - counts[j]
            if not other or other in matched or counts[j] / union < 0.5:
                return False
            matched.add(other)
    return True


def scan(masks, opt):
    """Only a decrease from *past* counts can trigger watershed."""
    frames = [objects(m) for m in masks]
    issues = []
    for i, labels in enumerate(masks):
        if not i:
            continue
        for id_, cell in frames[i].items():
            if opt.exclude_edges and cell.edge:
                continue

            def nearby(t, cell=cell, id_=id_, labels=labels):
                return match(cell, id_, labels, masks[t], frames[t], opt)

            past = [nearby(t) for t in range(i - 1, max(-1, i - opt.window - 1), -1)]
            n = len(past[0])
            if n < 2:
                continue
            future = [
                nearby(t) for t in range(i + 1, min(len(masks), i + opt.window + 1))
            ]
            if opt.exclude_edges and any(c.edge for g in past + future for c in g):
                continue
            stable = len(past) >= opt.persistence and all(
                len(g) == n for g in past[: opt.persistence]
            )
            recovered = bool(future) and len(future[0]) == n
            ref = [g for g in past + future if len(g) == n]
            area = float(np.median([sum(c.area for c in g) for g in ref]))
            change = 100 * (cell.area - area) / area
            if change < -opt.decrease:
                kind = "Area loss"
            elif not stable:
                kind = "Uncertain decrease"
            elif recovered:
                kind = "Possible merge"
            else:
                kind = "Count decrease"
            item = event(i, cell, kind, n, 1, change)
            if opt.suggest and stable and change >= -opt.decrease and 2 <= n <= 3:
                region = labels == id_
                if ndi.label(region)[1] == 1:
                    item["points"] = seeds(
                        [past[0], future[0]] if recovered else [past[0]], region
                    )
                    item["strong"] = bool(
                        item["points"]
                        and n == 2
                        and not cell.edge
                        and min(len(past), len(future)) >= max(2, opt.persistence)
                        and all(len(g) == 2 for g in past + future)
                        and abs(change) <= 10
                        and all(not c.edge for g in ref for c in g)
                    )
            issues.append(item)

        if not (opt.increases or opt.gaps):
            continue
        for id_, cell in frames[i - 1].items():
            if opt.exclude_edges and cell.edge:
                continue

            def observed(t, cell=cell, id_=id_, i=i):
                return match(cell, id_, masks[i - 1], masks[t], frames[t], opt)

            group = observed(i)
            if opt.exclude_edges and any(c.edge for c in group):
                continue
            n = len(group)
            if n >= 2 and opt.increases:
                # A return to the earlier count after a short merge is not a division.
                if any(
                    len(observed(t)) >= n for t in range(max(0, i - opt.window), i - 1)
                ):
                    continue
                sizes = [
                    len(observed(t)) for t in range(i, min(i + opt.window, len(masks)))
                ]
                sustained = len(sizes) >= opt.persistence and all(
                    v >= n for v in sizes[: opt.persistence]
                )
                change = 100 * (sum(c.area for c in group) - cell.area) / cell.area
                issues.append(
                    event(
                        i,
                        cell,
                        "Possible division" if sustained else "Count increase",
                        1,
                        n,
                        change,
                    )
                )
            elif not n and opt.gaps:
                # If most of this cell remains foreground it may be part of a larger mask.
                x, y, r, b = cell.box
                local = labels[y:b, x:r][masks[i - 1][y:b, x:r] == id_]
                covered = np.count_nonzero(local) / cell.area
                if covered >= opt.overlap / 100:
                    continue
                returns = any(
                    observed(t)
                    for t in range(i + 1, min(len(masks), i + opt.window + 1))
                )
                issues.append(
                    event(
                        i,
                        cell,
                        "Possible gap" if returns else "Lost overlap",
                        1,
                        0,
                        100 * (covered - 1),
                    )
                )
    return issues
