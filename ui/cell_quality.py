"""Per-instance quality evidence. No tracking, mask edits or missing-pixel imputation."""

import math
from collections import defaultdict

import numpy as np
from scipy import ndimage as ndi
from scipy.spatial import ConvexHull, QhullError

from .near_field import signal_mask
from .review_events import revised_labels
from .temporal import objects

PAIR = {1555, 1658}
DEFAULTS = {"margin": 3, "sigma": 3.0, "defects": 10.0, "cross": True, "tta": True}


def bands(w):
    source = w.source or {}
    arrays = {source.get("wavenumber", 0): w.stack, **w.measurement_bands}
    if w.secondary is not None and source.get("aux_band"):
        arrays[source["aux_band"]] = w.secondary
    return arrays


def matches(labels, other):
    """Best overlapping object, independent of label numbers. Zero IoU includes missed objects."""
    pairs, counts = np.unique(
        (labels.astype(np.uint64) << 32) | other.astype(np.uint32), return_counts=True
    )
    first, second = defaultdict(int), defaultdict(int)
    areas = []
    for packed, n in zip(pairs.tolist(), counts.tolist(), strict=True):
        a, b = packed >> 32, packed & 0xFFFFFFFF
        first[a] += n
        second[b] += n
        if a and b:
            areas.append((a, b, n))
    result = {k: (0.0, None) for k in first if k}
    for a, b, n in areas:
        score = n / (first[a] + second[b] - n)
        if score > result[a][0]:
            result[a] = (score, abs(first[a] / second[b] - 1))
    return result


def augmented(w, i):
    if i not in w.tta_cache:
        frame = w.static.corrected(w.stack[i])
        outputs = []
        for t in range(5):
            if t < 2:
                transformed = np.flip(frame, t)
            else:
                transformed = np.rot90(frame, t - 1)
            labels, _ = w.predict(np.ascontiguousarray(transformed), w.settings)
            outputs.append(np.flip(labels, t) if t < 2 else np.rot90(labels, 1 - t))
        while w.tta_cache and (len(w.tta_cache) + 1) * frame.size * 20 > 256 * 1024**2:
            w.tta_cache.pop(next(iter(w.tta_cache)))
        w.tta_cache[i] = outputs
    return [matches(w.masks[i], a) for a in w.tta_cache[i]]


def overlap_region(labels, box):
    x, y, r, b = box
    ids, counts = np.unique(labels[y:b, x:r], return_counts=True)
    return {int(k): int(n) for k, n in zip(ids, counts, strict=True) if k}


def context(events, i, labels, cells):
    states = {}
    problems = defaultdict(set)
    for e in events:
        f = e["index"]
        # Preserve recorded calls without treating stale lineage assignments as measured facts.
        if e.get("stale") and e.get("division") and f <= i <= e.get("confirmed", f):
            for k, n in overlap_region(labels, e["box"]).items():
                if n >= 0.5 * cells[k].area:
                    states[k] = "Division record pending recheck"
                    problems[k].add("Recheck division " + e["division"])
        if e.get("evidence") and not e.get("stale"):
            end = e.get("return_frame", e.get("until", f))
            if f <= i <= end + 1:
                for k, n in overlap_region(labels, e["box"]).items():
                    if n < 0.5 * cells[k].area:
                        continue
                    if e.get("return_frame") is not None and i >= end:
                        state = "Re-spreading"
                    elif i > end:
                        continue
                    elif e.get("children") and e.get("divisionValue") not in (
                        "no",
                        "unknown",
                    ):
                        state = "Dividing" if e.get("division") else "Possible division"
                    elif cells[k].area < 0.4 * e.get("reference_area", 0):
                        state = "Contracted" if i == f else "Persistent contraction"
                    else:
                        state = "Contracting" if i == f else "Unknown"
                    states[k] = state
        if f != i or e.get("dismissed") or e.get("applied") or e.get("stale"):
            continue
        if e["kind"] in {
            "Possible merge",
            "Possible adhesion",
            "Count decrease",
            "Uncertain decrease",
            "Count increase",
            "Area loss",
        }:
            for k, n in overlap_region(labels, e["box"]).items():
                if n >= 0.5 * cells[k].area:
                    problems[k].add(e["kind"])
    return states, problems


def shape_features(region):
    # Perimeter in pixel-edge lengths. Use pixel corners for the convex envelope.
    a = np.pad(region.astype(np.int8), 1)
    perimeter = int(np.abs(np.diff(a, axis=0)).sum() + np.abs(np.diff(a, axis=1)).sum())
    coords = np.argwhere(region)
    center = coords - coords.mean(axis=0)
    moments = np.linalg.eigvalsh(center.T @ center / len(coords) + np.eye(2) / 12)
    corners = np.argwhere(ndi.maximum_filter(a, 2))
    try:
        solidity = len(coords) / ConvexHull(corners).volume
    except QhullError:
        solidity = None
    return {
        "perimeter": perimeter,
        "circularity": 4 * math.pi * len(coords) / perimeter**2,
        "solidity": solidity,
        "aspect": math.sqrt(moments[1] / moments[0]),
        "eccentricity": math.sqrt(1 - moments[0] / moments[1]),
        "components": ndi.label(region, np.ones((3, 3)))[1],
    }


def classify(row):
    reasons = []
    severe = 0
    for key, limit, bad, name in [
        ("boundary", 0.7, 0.4, "Weak boundary"),
        ("temporal", 0.7, 0.4, "Low temporal IoU"),
        ("cross", 0.7, 0.4, "Low 1555/1658 IoU"),
        ("tta", 0.85, 0.60, "Unstable TTA"),
    ]:
        score = row.get(key)
        if (
            score is not None
            and score < limit
            and not (row["state"] != "Spread" and key in ("cross", "temporal"))
        ):
            reasons.append(name)
            severe += int(score < bad)
    if row["state"] == "Spread" and (row["area_delta"] or 0) > 0.30:
        reasons.append("Area change")
    disagreement = False
    if row["state"] == "Spread" and row.get("agreement") is not None:
        if row["confidence"] != "High":
            reasons.append(row["disagreement"] or "Low input agreement")
            disagreement = True
            severe += int(row["agreement"] < 0.7)
        if (
            row["boundary_stability"] is not None
            and row["boundary_stability"] < 0.7
            or (row["comparison_area_delta"] or 0) > 0.30
        ):
            reasons.append("Unstable boundary")
            disagreement = True
    if row["components"] > 1:
        reasons.append("Disconnected mask")
        severe += 1
    if row["solidity"] is not None and row["solidity"] < 0.55:
        reasons.append("Low solidity")
    reasons.extend(row["issues"])
    if row["manual"]:
        status = "Review" if severe >= 2 or row["components"] > 1 else "Edited"
    elif (
        severe >= 2
        and row["state"] == "Spread"
        and (
            row["components"] > 1
            or (row["tta"] is not None and row["tta"] < 0.60)
            or (disagreement and row["agreement"] < 0.7)
        )
    ):
        status = "Low"
    elif reasons or row["boundary"] is None:
        # Stable repeats can resolve isolated weak evidence, never an unresolved edit.
        stable = row["tta"] is not None and row["tta"] >= 0.85
        status = (
            "Reliable"
            if stable
            and not disagreement
            and len(reasons) == 1
            and not severe
            and not row["issues"]
            and row["boundary"] is not None
            else "Review"
        )
    else:
        status = "Reliable"
    row.update(seg=status, reasons=reasons)


def frame_rows(w, i, options, events):
    labels = w.masks[i]
    cells = objects(labels)
    manual = revised_labels(w, i, labels)
    states, problems = context(events, i, labels, cells)
    comparisons = w.evidence.frame(w, i)
    adjacent = [matches(labels, w.masks[j]) for j in (i - 1, i + 1) if j in w.masks]
    cross = {}
    source = w.source or {}
    eligible = bool(w.runner and (w.settings or {}).get("model"))
    if (
        options["cross"]
        and eligible
        and w.secondary is not None
        and {source.get("wavenumber"), source.get("aux_band")} == PAIR
    ):
        other = w.quality_aux.get(i)
        if other is None:
            other = w.auxiliary_labels(i)
        cross = matches(labels, other)
    grad = ndi.gaussian_gradient_magnitude(
        w.static.corrected(w.stack[i]).astype(float), 1
    )
    clear = (ndi.maximum_filter(labels, 3) == 0) & ~w.static.mask
    sample = grad[clear]
    if len(sample) >= 20:
        center = np.median(sample)
        threshold = center + 3 * 1.4826 * np.median(np.abs(sample - center))
    else:
        threshold = None
    edge = (
        ndi.minimum_filter(labels, 3) != ndi.maximum_filter(labels, 3)
    ) & ~w.static.mask
    h, width = labels.shape
    rows = []
    for k, obj in cells.items():
        x, y, r, b = obj.box
        gap = min(x, y, width - r, h - b)
        roi = np.s_[y:b, x:r]
        region = labels[roi] == k
        rim = grad[roi][region & edge[roi]]
        neighbors = [m[k] for m in adjacent]
        delta = [d for _, d in neighbors if d is not None]
        row = {
            "index": i,
            "id": k,
            "box": list(obj.box),
            "area": obj.area,
            "distance": gap,
            "fov": "Border"
            if not gap
            else "Near"
            if gap < options["margin"]
            else "Full",
            "state": states.get(k, "Spread"),
            "manual": k in manual,
            "issues": sorted(problems[k]),
            "temporal": max((v for v, _ in neighbors), default=None),
            "area_delta": min(delta, default=None),
            "previous_iou": neighbors[0][0] if i - 1 in w.masks else None,
            "next_iou": neighbors[-1][0] if i + 1 in w.masks else None,
            "boundary": float(np.mean(rim > threshold))
            if len(rim) and threshold is not None
            else None,
            "cross": cross[k][0] if cross else None,
            "agreement": None,
            "confidence": None,
            "boundary_stability": None,
            "difference_iou": None,
            "blend_iou": None,
            "comparison_area_delta": None,
            "disagreement": None,
            **comparisons.get(k, {}),
            "tta": None,
            **shape_features(region),
        }
        classify(row)
        rows.append(row)
    pending = [
        r
        for r in rows
        if r["seg"] == "Review"
        and r["fov"] != "Border"
        and not r["manual"]
        and r["state"] == "Spread"
    ]
    if eligible and options["tta"] and pending:
        tests = augmented(w, i)
        for row in pending:
            row["tta"] = float(np.median([m[row["id"]][0] for m in tests]))
            classify(row)
    return rows


def statistics(values):
    if not values.size:
        return {"mean": None, "median": None, "sum": None, "sd": None}
    return {
        "mean": float(values.mean()),
        "median": float(np.median(values)),
        "sum": float(values.sum()),
        "sd": float(values.std()),
    }


def measure(w, i, rows, opts):
    """Use the identical spatial sample for every band. Weak signals are data, not a veto."""
    labels = w.masks[i]
    data = {str(k): v[i].astype(float) for k, v in bands(w).items()}
    valid = ~w.static.mask
    bg = (ndi.maximum_filter(labels, 3) == 0) & valid
    signal = None
    limit = None
    if "1555" in data and bg.sum() >= 20:
        signal, limit = signal_mask(
            data["1555"], labels, sigma=opts["sigma"], excluded=~valid
        )
    h, width = labels.shape
    for row in rows:
        x, y, r, b = row["box"]
        sl = np.s_[max(0, y - 7) : min(h, b + 7), max(0, x - 7) : min(width, r + 7)]
        footprint = labels[sl] == row["id"]
        ok = footprint & valid[sl]
        local = ndi.maximum_filter(footprint, 15) & bg[sl]
        n = int(ok.sum())
        defect = 1 - n / row["area"]
        sig = (signal[sl] == row["id"]) if signal is not None else None
        area = int(sig.sum()) if sig is not None else None
        row.update(
            valid=n,
            defect_px=row["area"] - n,
            defect_fraction=defect,
            valid_fraction=n / row["area"],
            signal_area=area,
            signal_limit=limit,
            coverage=area / n if n and area is not None else None,
            bands={},
        )
        for wave, image in data.items():
            values = image[sl][ok]
            background = image[sl][local]
            stats = statistics(values)
            noise = base = cnr = None
            if len(background) >= 20:
                base = float(np.median(background))
                noise = float(1.4826 * np.median(np.abs(background - base)))
                if n and noise > 0:
                    cnr = (stats["mean"] - base) / noise
            reason = []
            if not n:
                reason.append("No valid pixels")
            elif defect * 100 > opts["defects"] + 1e-8:
                reason.append("Defect fraction")
            if n < 5:
                reason.append("Small sample")
            if noise is None or not noise:
                reason.append("Background unavailable")
            level = "Low" if not n else "Review" if reason else "Reliable"
            effective = (
                statistics(image[sl][sig])
                if sig is not None
                else statistics(np.array([]))
            )
            stats.update(
                {"effective_" + name: value for name, value in effective.items()}
            )
            stats.update(
                background=base,
                noise=noise,
                cnr=cnr,
                background_px=len(background),
                quality=level,
                reasons=reason,
            )
            row["bands"][wave] = stats
        row["spectral"] = row["bands"][str(w.source["wavenumber"])]["quality"]
        row["ratio_1555_1658"] = None
        if "1555" in data and "1658" in data:
            den = row["bands"]["1658"]
            if (
                den["quality"] == "Reliable"
                and row["bands"]["1555"]["quality"] == "Reliable"
                and abs(den["mean"]) > 3 * den["noise"]
                and abs(den["cnr"]) >= 3
            ):
                row["ratio_1555_1658"] = row["bands"]["1555"]["mean"] / den["mean"]


def assess(w, i, opts, events):
    rows = frame_rows(w, i, opts, events)
    measure(w, i, rows, opts)
    return rows


def report(w):
    if w.cell_qc is None:
        return {}
    result = w.cell_qc
    summary = []
    for rows in result["frames"]:
        summary.append(
            [
                {
                    k: row.get(k)
                    for k in (
                        "id",
                        "box",
                        "seg",
                        "fov",
                        "state",
                        "manual",
                        "reasons",
                        "tta",
                        "temporal",
                        "cross",
                        "area",
                        "signal_area",
                        "defect_fraction",
                        "boundary",
                        "confidence",
                        "agreement",
                        "boundary_stability",
                    )
                }
                | {"bands": {band: v["quality"] for band, v in row["bands"].items()}}
                for row in rows
            ]
        )
    return {
        "frames": summary,
        "settings": result["settings"],
        "bands": sorted(bands(w)),
        "notes": result.get("notes", []),
        "missing": result.get("missing", []),
    }


def start(w, settings, events):
    if not w.source or len(w.masks) != len(w.stack):
        raise ValueError("Segment all frames or import a complete mask stack first.")
    opts = {**DEFAULTS, **{k: v for k, v in settings.items() if k in DEFAULTS}}
    if not (
        0 <= opts["sigma"] <= 12
        and 1 <= opts["margin"] <= 50
        and 0 <= opts["defects"] <= 100
    ):
        raise ValueError("Invalid QC threshold.")
    notes = []
    if w.evidence.active:
        notes.append(
            "Agreement uses "
            + " and ".join(
                "1555 − 1502" if name == "difference" else "90/10 blend"
                for name in w.evidence.active
            )
            + ". Scores describe agreement with the current masks."
        )
    elif w.evidence.info(w)["eligible"]:
        notes.append(
            "No comparison pass. Use Check masks with Enhanced QCL to add agreement scores."
        )
    if 1555 not in bands(w):
        notes.append("No 1555 data. Effective area is unavailable.")
    if {w.source.get("wavenumber"), w.source.get("aux_band")} != PAIR:
        notes.append(
            "1555/1658 comparison requires the aligned pair and a primary mask from one of those bands."
        )
    if not w.runner or not (w.settings or {}).get("model"):
        notes.append(
            "No model settings. Cross-band mask checks and TTA are unavailable."
        )
    if any(e.get("division") and e.get("stale") for e in events):
        frames = sorted(
            {e["index"] + 1 for e in events if e.get("division") and e.get("stale")}
        )
        notes.append(
            "Recheck recorded divisions at "
            + ", ".join("F" + str(f) for f in frames)
            + "."
        )
    missing = []
    for e in events:
        if not e.get("evidence") or e.get("stale"):
            continue
        for i in range(
            e["index"],
            min(e.get("return_frame", e.get("until", e["index"]) + 1), len(w.stack)),
        ):
            if not overlap_region(w.masks[i], e["box"]):
                missing.append(
                    {
                        "index": i,
                        "box": e["box"],
                        "state": "Temporarily undetected",
                        "event": e["index"],
                    }
                )
    w.qc_job = {
        "settings": opts,
        "events": events,
        "frames": [],
        "notes": notes,
        "missing": missing,
    }
    return {"frames": len(w.stack)}


def step(w, i):
    job = w.qc_job
    if not job or len(job["frames"]) != i:
        raise ValueError("The stack or review changed. Run QC again.")
    rows = assess(w, i, job["settings"], job["events"])
    job["frames"].append(rows)
    if i + 1 == len(w.stack):
        job.pop("events")
        w.cell_qc = job
        w.qc_job = None
        return report(w)
    return {"done": i + 1}


def quality_action(w, action, i, req):
    if action == "start":
        return start(w, req["settings"], req["events"])
    if action == "step":
        return step(w, i)
    if action == "stop":
        w.qc_job = None
        return {}
    if action == "invalidate":
        w.cell_qc = w.qc_job = None
        return {}
    if action == "report":
        return report(w)
    if not w.cell_qc:
        raise ValueError("Run QC on the current masks.")
    if action == "cell":
        if "point" in req:
            x, y = req["point"]
            if not (0 <= x < w.stack.shape[2] and 0 <= y < w.stack.shape[1]):
                raise ValueError("Click inside a cell.")
            key = int(w.masks[i][y, x])
        else:
            key = req["id"]
        return {
            "cell": next((r for r in w.cell_qc["frames"][i] if r["id"] == key), None)
        }
    raise ValueError("Unknown quality operation.")


def quality_csv(w, selected=None):
    import csv
    import io

    if not w.cell_qc:
        raise ValueError("Run QC first.")
    out = io.StringIO()
    writer = None
    for i, rows in enumerate(w.cell_qc["frames"]):
        included = set(selected[i]) if selected is not None else None
        for r in rows:
            x, y, right, bottom = r["box"]
            row = {
                "frame": i + 1,
                "pattern": w.source["frames"][i]["pattern"],
                "mask_id": r["id"],
                **({"selected": r["id"] in included} if included is not None else {}),
                "x0": x,
                "y0": y,
                "x1_exclusive": right,
                "y1_exclusive": bottom,
            }
            for key, value in r.items():
                if key not in ("bands", "index", "box", "id"):
                    row[key] = (
                        " | ".join(map(str, value))
                        if isinstance(value, list)
                        else value
                    )
            for band, stats in r["bands"].items():
                for name, value in stats.items():
                    row[f"{band}_{name}"] = (
                        " | ".join(map(str, value))
                        if isinstance(value, list)
                        else value
                    )
            if writer is None:
                writer = csv.DictWriter(out, fieldnames=list(row))
                writer.writeheader()
            writer.writerow(row)
    return out.getvalue().encode("utf-8-sig")
