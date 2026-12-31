"""Local near-field evidence. No identities are propagated through a gap."""

import numpy as np
from scipy import ndimage as ndi

if __package__:
    from .small_signals import candidates
else:
    from small_signals import candidates


def signal_mask(frame, labels, invert=False, sigma=3.0, excluded=None):
    """Retain instance IDs only on pixels exceeding a background contrast limit."""
    if not 0 <= sigma <= 12:
        raise ValueError("Signal threshold must be between 0 and 12.")
    data = frame.astype(float)
    if invert:
        data = -data
    background = ndi.maximum_filter(labels, 3) == 0
    if excluded is not None:
        background[excluded] = False
    bg = data[background]
    if not bg.size:
        raise ValueError(
            "No clear background for the signal mask. Review the outlines."
        )
    center = np.median(bg)
    limit = center + sigma * 1.4826 * np.median(np.abs(bg - center))
    result = labels.copy()
    result[data <= limit] = 0
    if excluded is not None:
        result[excluded] = 0
    return result, float(-limit if invert else limit)


def supports_merge(frame, labels, points, invert):
    """Veto automatic joins at a visible valley or strong intensity step."""
    (x, y), (u, v) = points
    a, b = labels == labels[y, x], labels == labels[v, u]
    seam = (ndi.binary_dilation(a) & b) | (ndi.binary_dilation(b) & a)
    if seam.sum() < 6:
        return False
    signal = frame.astype(float)
    if invert:
        signal *= -1
    interior = signal[(a | b) & ~seam]
    if not interior.size or not np.any(~(a | b)):
        return False
    rim = ndi.binary_dilation(a | b, iterations=3) & (labels == 0)
    if not rim.any():
        return False
    contrast = np.median(interior) - np.median(signal[rim])
    if contrast <= 0:
        return False
    change = np.abs(np.median(signal[seam]) - np.median(interior))
    step = np.abs(np.median(signal[seam & a]) - np.median(signal[seam & b]))
    return bool(max(change, step) <= 0.15 * contrast)


def contraction_at_defect(stack, masks, frames, i, x, y, area, window, invert):
    """A passing footprint alone cannot override a fixed defect."""
    if not i:
        return False
    label = masks[i - 1][y, x]
    if not label:
        return False
    cell = frames[i - 1][label]
    cx, cy = cell.center
    if cell.area < 3 * area or (cx - x) ** 2 + (cy - y) ** 2 > 0.15 * cell.area:
        return False
    left, top, right, bottom = cell.box
    roi = np.s_[top:bottom, left:right]
    prior = masks[i - 1][roi] == label
    if np.count_nonzero(masks[i][roi][prior]) > 0.5 * cell.area:
        return False
    # Require a transient local contrast change beyond the usual residual.
    patch = stack[:, max(0, y - 4) : y + 5, max(0, x - 4) : x + 5]
    center = stack[:, max(0, y - 1) : y + 2, max(0, x - 1) : x + 2]
    contrast = np.median(center, axis=(1, 2)) - np.median(patch, axis=(1, 2))
    baseline = np.median(contrast)
    delta = (contrast[i] - baseline) * (-1 if invert else 1)
    if delta <= 3 * 1.4826 * np.median(abs(contrast - baseline)):
        return False
    for t in range(i + 1, min(i + 1 + window, len(masks))):
        if np.count_nonzero(masks[t][roi][prior]) >= 0.5 * cell.area:
            return True
    return False


def spot_review(
    stack,
    masks,
    frames,
    followup,
    *,
    static=None,
    invert=False,
    sensitivity=4,
    maximum=80,
):
    """Check peak persistence where background is visible and look both ways."""
    found = []
    hits = np.zeros(stack.shape[1:], dtype=np.int32)
    visible = np.zeros_like(hits)
    # Include small already-labelled objects when checking stationary peaks.
    # Their labels are never removed without an explicit user edit.
    detected = []
    for i, labels in enumerate(masks):
        peaks = np.zeros_like(hits, dtype=bool)
        clear = ndi.maximum_filter(labels, 5) == 0
        for key, obj in frames[i].items():
            if obj.edge or obj.area > maximum:
                continue
            x, y = map(round, obj.center)
            if labels[y, x] == key:
                if static and static.excluded is not None:
                    u, v, r, b = obj.box
                    if static.mask[v:b, u:r][labels[v:b, u:r] == key].mean() >= 0.5:
                        continue
                peaks[y, x] = True
                clear[max(0, y - 2) : y + 3, max(0, x - 2) : x + 3] = True
                detected.append((i, obj, x, y))
        visible += clear
        # Use the weaker threshold only for candidates independently supported
        # by a larger footprint on both sides.
        image = static.corrected(stack[i]) if static else stack[i]
        normal = candidates(
            image, labels, invert=invert, sensitivity=sensitivity, maximum=maximum
        )
        weak = candidates(
            image,
            labels,
            invert=invert,
            sensitivity=max(2, sensitivity * 0.7),
            maximum=maximum,
        )
        for spot in normal + weak:
            x, y, r, b = spot["box"]
            u, v = (x + r - 1) // 2, (y + b - 1) // 2
            if peaks[max(0, v - 2) : v + 3, max(0, u - 2) : u + 3].any():
                continue
            peaks[v, u] = True
            found.append((i, spot, u, v, spot not in normal))
        hits += ndi.maximum_filter(peaks, 5) & clear
    issues = []
    for i, obj, x, y in detected:
        if visible[y, x] >= max(4, followup) and hits[y, x] >= 0.8 * visible[y, x]:
            issues.append(
                {
                    "index": i,
                    "kind": "Possible artefact",
                    "box": obj.box,
                    "points": [[x, y]],
                    "action": "delete",
                    "strong": False,
                    "visible": int(visible[y, x]),
                    "repeated": int(hits[y, x]),
                }
            )
    # Keep a single representative of a recurring unlabelled artefact in
    # processing projects. Label deletions still require per-frame review.
    reported = np.zeros_like(hits, dtype=bool)
    for i, spot, x, y, weak in found:
        area = len(spot["points"])

        def supported(t, x=x, y=y, area=area):
            label = masks[t][y, x]
            return bool(label and frames[t][label].area >= 3 * area)

        before = any(supported(t) for t in range(max(0, i - followup), i))
        after = any(
            supported(t) for t in range(i + 1, min(i + 1 + followup, len(masks)))
        )
        if weak and not (before and after):
            continue
        observed = int(visible[y, x])
        repeated = int(min(hits[y, x], observed))
        persistent = observed >= max(4, followup) and repeated >= 0.8 * observed
        if (
            static
            and static.near(spot)
            and (
                persistent
                or not (before and after)
                or not contraction_at_defect(
                    stack, masks, frames, i, x, y, area, followup, invert
                )
            )
        ):
            continue
        if persistent:
            if static and static.basis:
                if reported[y, x]:
                    continue
                reported[max(0, y - 2) : y + 3, max(0, x - 2) : x + 3] = True
            kind = "Possible artefact"
        elif before and after:
            kind = "Supported small signal"
        else:
            kind = "Small signal"
        issues.append(
            {
                **spot,
                "index": i,
                "kind": kind,
                "action": "spot",
                "strong": False,
                "before": before,
                "after": after,
                "weak": weak,
                "visible": observed,
                "repeated": repeated,
            }
        )
    return issues


def gradual_contractions(masks, frames, window, exclude_edges):
    """Detect a cumulative halving across adjacent, unambiguous shrinking masks."""
    changes = []
    for i in range(2, len(masks)):
        for key, cell in frames[i].items():
            if exclude_edges and cell.edge:
                continue
            anchor = cell
            anchor_id = key
            for t in range(i - 1, max(-1, i - window - 1), -1):
                x, y, r, b = anchor.box
                roi = np.s_[y:b, x:r]
                region = masks[t + 1][roi] == anchor_id
                prior = masks[t][roi][region]
                ids, sizes = np.unique(prior[prior > 0], return_counts=True)
                if len(ids) != 1 or sizes[0] < 0.7 * anchor.area:
                    break
                prev = frames[t][ids[0]]
                if (exclude_edges and prev.edge) or prev.area <= anchor.area:
                    break
                x, y, r, b = prev.box
                roi = np.s_[y:b, x:r]
                subsequent = masks[t + 1][roi][masks[t][roi] == ids[0]]
                if np.any((subsequent > 0) & (subsequent != anchor_id)):
                    break
                if prev.area >= 2 * cell.area:
                    if t < i - 1 and not any(
                        e["index"] > t and e["box"] == prev.box for e in changes
                    ):
                        changes.append(
                            {
                                "index": i,
                                "reference": t,
                                "kind": "Contraction",
                                "box": prev.box,
                                "previous": 1,
                                "current": 1,
                                "change": round(100 * (cell.area / prev.area - 1), 1),
                                "points": [],
                                "strong": False,
                            }
                        )
                    break
                anchor, anchor_id = prev, ids[0]
    return changes


def follow_contractions(
    issues, masks, frames, spots, window, max_children=4, suggest=True
):
    """Describe local area recovery after a contraction, never diagnose its cause."""
    for item in issues:
        if item["kind"] not in ("Contraction", "Lost overlap", "Possible gap"):
            continue
        i = item["index"]
        ref = item.get("reference", i - 1)
        box = item["box"]
        x, y, r, b = box
        prior = next(
            ((key, cell) for key, cell in frames[ref].items() if cell.box == box),
            None,
        )
        if prior is None:
            continue
        key, cell = prior
        inside = masks[ref][y:b, x:r] == key
        if item["kind"] != "Contraction":
            # Pure loss of overlap is not evidence of shrinkage.
            def remnant(spot, i=i, x=x, y=y, r=r, b=b, inside=inside, cell=cell):
                if spot["index"] != i or spot["kind"] == "Possible artefact":
                    return False
                u, v, w, h = spot["box"]
                cx, cy = (u + w - 1) // 2, (v + h - 1) // 2
                return (
                    x <= cx < r
                    and y <= cy < b
                    and inside[cy - y, cx - x]
                    and len(spot["points"]) <= 0.5 * cell.area
                )

            if not any(remnant(spot) for spot in spots):
                continue
            item["evidence"] = "Unconfirmed small signal"
        else:
            item["evidence"] = "Mask contraction"
        end = min(i + window, len(masks) - 1)
        item.update(
            followed=end - i, until=end, reference_area=cell.area, reference=ref
        )
        recovered = None
        split = None
        children = 0
        previous = {}
        # One extra frame can confirm a group first seen at the window boundary.
        for t in range(i + 1, min(end + 2, len(masks))):
            ids, counts = np.unique(masks[t][y:b, x:r][inside], return_counts=True)
            local = {}
            for k, n in zip(ids, counts, strict=True):
                if not k:
                    continue
                obj = frames[t][k]
                if obj.edge or n < 0.4 * min(obj.area, cell.area):
                    continue
                # Discount a neighbor that was already present before shrinkage.
                u, v, right, bottom = obj.box
                region = masks[t][v:bottom, u:right] == k
                old = masks[ref][v:bottom, u:right][region]
                if np.count_nonzero((old > 0) & (old != key)) < n:
                    local[k] = obj
            if sum(c.area for c in local.values()) < 0.7 * cell.area:
                previous = {}
                continue
            if recovered is None and t <= end:
                recovered = t
            n = len(local)
            if (
                children < n <= max_children
                and n >= 2
                and len(previous) == n
                and stable_group(masks[t - 1], masks[t], previous, local)
            ):
                children, split = n, t - 1
                item.update(
                    parent_id=int(key),
                    child_ids=list(map(int, previous)),
                    confirmed_ids=list(map(int, local)),
                )
            previous = local
        if split is not None:
            item.update(
                kind="Possible division",
                return_frame=split,
                children=children,
                confirmed=split + 1,
            )
            if suggest:
                suggest_separation(issues, masks, frames, item, inside)
        elif recovered is not None:
            item.update(kind="Local re-spreading", return_frame=recovered)
        elif end - i < window:
            item.update(kind="Incomplete follow-up")
        else:
            item.update(kind="No re-spreading observed")


def stable_group(before, after, previous, current):
    """Each region needs its own spatially matching successor, regardless of ID."""
    matched = set()
    for key, obj in previous.items():
        x, y, r, b = obj.box
        values = after[y:b, x:r][before[y:b, x:r] == key]
        ids, counts = np.unique(values, return_counts=True)
        j = counts.argmax()
        k = ids[j]
        if (
            k not in current
            or k in matched
            or counts[j] < 0.4 * min(obj.area, current[k].area)
        ):
            return False
        matched.add(k)
    return True


def suggest_separation(issues, masks, frames, item, inside):
    """Use later masks within a spreading footprint for review-only seeds."""
    split = item["return_frame"]
    x, y, r, b = item["box"]
    for t in range(max(item["index"] + 1, split - 2), split):
        labels = masks[t]
        keys, counts = np.unique(labels[y:b, x:r][inside], return_counts=True)
        for k, n in zip(keys, counts, strict=True):
            if not k or n < 0.15 * item["reference_area"]:
                continue
            obj = frames[t][k]
            if obj.edge or obj.area < 0.4 * item["reference_area"]:
                continue
            if any(
                e["index"] == t and e["box"] == obj.box and e["points"] for e in issues
            ):
                continue
            u, v, right, bottom = obj.box
            roi = np.s_[v:bottom, u:right]
            region = labels[roi] == k
            if ndi.label(region)[1] != 1:
                continue
            for future in range(t + 1, split + 1):
                later = masks[future][roi]
                ids, sizes = np.unique(later[region], return_counts=True)
                parts = [
                    (j, size)
                    for j, size in zip(ids, sizes, strict=True)
                    if j
                    and not frames[future][j].edge
                    and size >= max(5, 0.15 * obj.area, 0.4 * frames[future][j].area)
                ]
                if (
                    not 2 <= len(parts) <= item["children"]
                    or sum(a for _, a in parts) < 0.65 * obj.area
                ):
                    continue
                points = []
                for j, _ in parts:
                    overlap = region & (later == j)
                    distance = ndi.distance_transform_edt(np.pad(overlap, 1))[
                        1:-1, 1:-1
                    ]
                    dy, dx = np.unravel_index(distance.argmax(), distance.shape)
                    points.append([int(u + dx), int(v + dy)])
                issues.append(
                    {
                        "index": t,
                        "kind": "Possible adhesion",
                        "box": obj.box,
                        "action": "temporal",
                        "points": points,
                        "strong": False,
                        "seed_frame": future,
                        "children": item["children"],
                        "previous": 1,
                        "current": len(parts),
                    }
                )
                break
