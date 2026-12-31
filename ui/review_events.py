"""Associate nearby QC findings for inspection, without merging masks or assigning tracks."""

from collections import defaultdict
from math import dist

import numpy as np

COUNTS = {
    "Count increase",
    "Count decrease",
    "Possible merge",
    "Uncertain decrease",
    "Area loss",
}


def area(box):
    x, y, r, b = box
    return (r - x) * (b - y)


def intersection(a, b):
    x, y, r, h = a["box"]
    u, v, s, t = b["box"]
    return max(0, min(r, s) - max(x, u)) * max(0, min(h, t) - max(y, v))


def overlap(a, b):
    n = intersection(a, b)
    return n / (area(a["box"]) + area(b["box"]) - n)


def center(e):
    x, y, r, h = e["box"]
    return (x + r - 1) // 2, (y + h - 1) // 2


def loss(e):
    return e.get("evidence") or e["kind"] in ("Lost overlap", "Possible gap")


def group_findings(issues, masks, frames):
    """Keep independent decisions for each finding, even within one event."""
    members = {j: [j] for j in range(len(issues))}
    parent = list(members)
    by_frame = defaultdict(list)
    by_location = defaultdict(list)
    spots, losses, counts = [], [], []
    for j, e in enumerate(issues):
        if e.get("applied") or e["kind"] == "Possible artefact":
            continue
        by_frame[e["index"]].append(j)
        if e.get("action") == "spot":
            spots.append(j)
            x, y = center(e)
            by_location[x // 3, y // 3].append(j)
        elif loss(e):
            losses.append(j)
        elif e["kind"] in COUNTS:
            counts.append(j)

    def link(j, k, persistent=False):
        a, b = parent[j], parent[k]
        if a == b:
            return
        joined = members[a] + members[b]
        times = [issues[l]["index"] for l in joined]
        if not persistent and max(times) - min(times) > 6:
            return
        if sum(issues[l]["kind"] == "Possible division" for l in joined) > 1:
            return
        for l in members.pop(b):
            parent[l] = a
        members[a] = joined

    def anchor(j):
        e = issues[j]
        i = e.get(
            "reference",
            e["index"] - int(bool(loss(e)) or e["kind"] == "Count increase"),
        )
        for key, cell in frames[i].items():
            if cell.box == tuple(e["box"]):
                return masks[i] == key
        return None

    stationary = set()
    for j in spots:
        x, y = center(issues[j])
        near = [
            k
            for u in range(x // 3 - 1, x // 3 + 2)
            for v in range(y // 3 - 1, y // 3 + 2)
            for k in by_location.get((u, v), ())
            if dist((x, y), center(issues[k])) <= 2.5
        ]
        times = [issues[k]["index"] for k in near]
        if len(set(times)) >= 6 and max(times) - min(times) >= 12:
            stationary.update(near)
            for k in near:
                link(j, k, True)
    for j in spots:
        e = issues[j]
        for k in by_frame[e["index"] + 1]:
            c = issues[k]
            if (
                c.get("action") == "spot"
                and j not in stationary
                and k not in stationary
                and dist(center(e), center(c)) <= 5
            ):
                link(j, k)

    for j in losses:
        e = issues[j]
        if e["kind"] == "Possible division":
            continue
        for k in by_frame[e["index"] + 1]:
            c = issues[k]
            if (
                loss(c)
                and c["kind"] != "Possible division"
                and intersection(e, c) >= 0.72 * min(area(e["box"]), area(c["box"]))
            ):
                link(j, k)
    for j in spots:
        e = issues[j]
        x, y = center(e)
        choices = []
        for i in range(e["index"] - 2, e["index"] + 1):
            for k in by_frame[i]:
                c = issues[k]
                u, v, r, b = c["box"]
                if (
                    loss(c)
                    and u <= x < r
                    and v <= y < b
                    and c.get("return_frame", len(masks)) > e["index"]
                ):
                    choices.append((-i, dist((x, y), center(c)), k))
        if choices:
            k = min(choices)[2]
            ref = anchor(k)
            if ref is not None and ref[y, x]:
                link(k, j, j in stationary)
    for j in losses:
        e = issues[j]
        if e["kind"] != "Possible division":
            continue
        end = e["return_frame"]
        for i in range(e["index"] + 1, end + 2):
            for k in by_frame[i]:
                c = issues[k]
                if ("seed_frame" in c and i < end and overlap(e, c) > 0.1) or (
                    c["kind"] == "Count increase"
                    and i >= end - 1
                    and overlap(e, c) > 0.32
                ):
                    link(j, k)
    for j in counts:
        e = issues[j]
        for i in (e["index"] + 1, e["index"] + 2):
            for k in by_frame[i]:
                c = issues[k]
                if c["kind"] not in COUNTS or overlap(e, c) < 0.35:
                    continue
                a, b = anchor(j), anchor(k)
                if (
                    a is not None
                    and b is not None
                    and (a & b).sum() >= 0.55 * (a | b).sum()
                ):
                    link(j, k)
    for group in members.values():
        queue = (
            "edits"
            if any(issues[j]["points"] for j in group)
            else (
                "counts"
                if all(issues[j]["kind"] in COUNTS for j in group)
                else "continuity"
            )
        )
        for j in group:
            issues[j].update(group=min(group), queue=queue)


def edit_bounds(before, after):
    ys, xs = np.nonzero(before != after)
    if not len(xs):
        return None
    return list(map(int, (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1)))


def revised_labels(w, i, labels):
    # Identify only active, directly modified labels, never every cell in an edited frame.
    undo, redo = [], []
    for a in w.audit:
        if a["index"] != i:
            continue
        action = a["action"]
        if action == "undo":
            if undo:
                redo.append(undo.pop())
        elif action == "redo":
            if redo:
                undo.append(redo.pop())
        else:
            undo.append(a)
            redo.clear()
    changed = set()
    for a in undo:
        if a["action"] == "reset":
            changed.clear()
        if "example" not in a:
            continue
        x, y, r, b = a["box"]
        before, after = w.examples[a["example"]]
        now = labels[y:b, x:r]
        diff = (before != after) & (after == now)
        changed.update(map(int, np.unique(now[diff])))
        if (
            a["action"] in {"split", "temporal", "seeds", "watershed", "three", "erase"}
            and diff.any()
        ):
            changed.update(map(int, np.unique(before[diff])))
    return changed - {0}
