"""Human-reviewed observations and provisional cell identities, separate from mask IDs."""

import copy
import csv
import io
import json
import zipfile
from collections import defaultdict
from math import hypot, sqrt

import numpy as np
import tifffile
from scipy.optimize import linear_sum_assignment

if __package__:
    from .segmentation_evidence import overlap_table
    from .temporal import objects
else:
    from segmentation_evidence import overlap_table
    from temporal import objects

STATUSES = ["Unreviewed", "Confirmed", "Uncertain", "Unresolvable", "Needs recheck"]
REASONS = ["", "Boundary", "Identity", "Detection", "Division", "Signal loss", "Other"]
STATES = [
    "Normal",
    "Contracting",
    "Temporarily invisible",
    "Division",
    "Re-spreading",
    "Persistent contraction",
    "Uncertain",
    "Entry",
    "Exit",
]
ERRORS = [
    "",
    "Boundary misassignment",
    "Over-segmentation",
    "Under-segmentation",
    "Missed detection",
    "False positive",
    "Boundary error",
    "Static artefact",
    "Partial detachment",
    "Division error",
    "Identity switch",
    "Other",
]
INFER = {
    "merge": 2,
    "split": 3,
    "three": 3,
    "seeds": 3,
    "watershed": 3,
    "temporal": 3,
    "draw": 4,
    "spot": 4,
    "recover": 4,
    "delete": 5,
    "paint": 6,
    "erase": 6,
    "repair": 1,
}


def features(w, i):
    labels = w.masks[i]
    source = w.source or {}
    bands = {source.get("wavenumber"): w.stack, source.get("aux_band"): w.secondary}
    scores = w.evidence.frame(w, i)
    rows = []
    for k, obj in objects(labels).items():
        x, y, r, b = obj.box
        roi = np.s_[y:b, x:r]
        region = labels[roi] == k
        if w.static.excluded is not None:
            region &= ~w.static.excluded[roi]
        row = {
            "id": k,
            "box": list(obj.box),
            "x": round(obj.center[0], 2),
            "y": round(obj.center[1], 2),
            "area": obj.area,
            "edge": obj.edge,
            "valid": int(region.sum()),
            "agreement": scores.get(k, {}).get("agreement"),
        }
        for wave in (1555, 1658):
            if bands.get(wave) is not None and row["valid"]:
                vals = bands[wave][i][roi][region]
                row[str(wave)] = float(vals.mean(dtype=float))
                row["sum" + str(wave)] = float(vals.sum(dtype=float))
        rows.append(row)
    return sorted(rows, key=lambda o: (o["y"], o["x"]))


def assign_id(g, row):
    row["cell"] = g["next"]
    g["next"] += 1


def distance(a, b):
    return hypot(a["x"] - b["x"], a["y"] - b["y"])


def pair_score(a, b, inter, step, scales):
    """Favor reciprocal overlap. Penalize ambiguity after gaps and contractions."""
    radius = sqrt(max(a["area"], b["area"]) / np.pi)
    d = distance(a, b) / max(4, radius)
    ratio = min(a["area"], b["area"]) / max(a["area"], b["area"])
    if d > 1.65 + 0.12 * step or (step > 1 and (ratio < 0.4 or d > 1.1)):
        return 0.0
    iou = inter / (a["area"] + b["area"] - inter)
    shape = min(
        (a["box"][2] - a["box"][0]) / (a["box"][3] - a["box"][1]),
        (b["box"][2] - b["box"][0]) / (b["box"][3] - b["box"][1]),
    )
    aspect = max(
        (o["box"][2] - o["box"][0]) / (o["box"][3] - o["box"][1]) for o in (a, b)
    )
    spectrum = [
        max(0, 1 - abs(a[k] - b[k]) / s) for k, s in scales.items() if k in a and k in b
    ]
    spectral = sum(spectrum) / len(spectrum) if spectrum else 0.5
    return (
        0.44 * iou
        + 0.29 * max(0, 1 - d / 1.8)
        + 0.12 * ratio
        + 0.06 * shape / aspect
        + 0.09 * spectral
    ) * (0.8 if step > 1 else 1)


def link(w, g):
    frames = g["frames"]
    last = {}
    for i, rows in enumerate(frames):
        if i and rows:
            prior = [(j, a) for j, a in last.values() if i - j <= 7]
            overlaps = {
                j: overlap_table(w.masks[j], w.masks[i]) for j in {j for j, _ in prior}
            }
            scales = {
                k: max(1e-8, float(np.ptp([r.get(k, 0) for r in rows])))
                for k in ("1555", "1658")
            }
            scores = np.zeros((len(prior), len(rows)))
            for u, (j, a) in enumerate(prior):
                for v, b in enumerate(rows):
                    overlap = overlaps[j].get(a["id"], {}).get(b["id"], 0)
                    val = pair_score(a, b, overlap, i - j, scales)
                    if val >= (0.42 if i - j > 1 else 0.32):
                        scores[u, v] = val
            for u, v in zip(*linear_sum_assignment(-scores), strict=True):
                score = float(scores[u, v])
                if not score:
                    continue
                j, a = prior[u]
                b = rows[v]
                b.update(cell=a["cell"], match=round(score, 3))
                if i - j > 1:
                    b["flag"] = "Gap · verify identity"
                elif score < max(scores[u].max(), scores[:, v].max()) or score < 0.47:
                    b["flag"] = "Ambiguous match"
                elif b["area"] < 0.55 * a["area"]:
                    b["flag"] = "Contraction or missed region"
                elif b["area"] > 1.75 * a["area"]:
                    b["flag"] = "Expansion or merge"
        for row in rows:
            if not row.get("cell"):
                assign_id(g, row)
                if i:
                    row["flag"] = "Entry" if row["edge"] else "New track · check origin"
            last[row["cell"]] = (i, row)
    g["built"] = True


def init(w):
    if len(w.masks) != len(w.stack):
        raise ValueError("Complete segmentation before starting annotation.")
    g = {
        "frames": [features(w, i) for i in range(len(w.stack))],
        "built": False,
        "next": 1,
        "divisions": [],
        "checks": [],
        "version": 1,
        "log": [],
        "channels": sorted(w.reference_images),
        "notes": w.reference_notes.copy(),
    }
    for row in g["frames"][0]:
        assign_id(g, row)
    for entry in w.audit:
        if not entry.get("box"):
            continue
        i = entry["index"]
        x, y, r, b = entry["box"]
        if "example" in entry:
            old, new = w.examples[entry["example"]]
            affected = set(np.unique(new[old != new]).tolist())
        else:
            affected = set(np.unique(w.masks[i][y:b, x:r]).tolist())
        for row in g["frames"][i]:
            if row["id"] in affected:
                row["origin"] = entry.get("origin", "manual")
                row["error"] = ERRORS[INFER.get(entry["action"], 0)]
    w.truth = g


def by_cell(rows, cell):
    return next((r for r in rows if r.get("cell") == cell), None)


def by_mask(rows, key):
    return next((r for r in rows if key and r["id"] == key), None)


def validate(w, g):
    if (
        not isinstance(g, dict)
        or len(g["frames"]) != len(w.stack)
        or len(w.masks) != len(w.stack)
        or type(g["built"]) is not bool
        or type(g["version"]) is not int
        or type(g["next"]) is not int
        or not 1 <= g["next"] <= 2**32
    ):
        raise ValueError("Annotation frames do not match this stack.")
    tracks = defaultdict(list)
    for i, rows in enumerate(g["frames"]):
        seen = set()
        for row in rows:
            c = row.get("cell")
            if (
                type(row["id"]) is not int
                or row["id"] < 0
                or not 0 <= row["x"] < w.stack.shape[2]
                or not 0 <= row["y"] < w.stack.shape[1]
                or (row["id"] and row.get("state") == "Temporarily invisible")
                or (
                    not row["id"]
                    and not row.get("removed")
                    and row.get("state") != "Temporarily invisible"
                )
            ):
                raise ValueError("Invalid footprint or invisible observation.")
            if (c is not None or g["built"] or not i) and (
                type(c) is not int or not 0 < c < g["next"] or c in seen
            ):
                raise ValueError("Duplicate or missing cell ID.")
            if c:
                seen.add(c)
                tracks[c].append(i)
            if (
                row.get("status", "Unreviewed") not in STATUSES
                or row.get("state", "Normal") not in STATES
                or row.get("reason", "") not in REASONS
                or row.get("error", "") not in ERRORS
            ):
                raise ValueError("Unknown annotation value.")
        if sorted(r["id"] for r in rows if r["id"]) != sorted(
            set(np.unique(w.masks[i]).tolist()) - {0}
        ):
            raise ValueError("Annotation labels do not match the masks.")
    parents = set()
    children = set()
    for event in g["divisions"]:
        p, cs, t = event["parent"], event["children"], event["index"]
        if (
            p in parents
            or len(cs) < 2
            or len(set(cs)) != len(cs)
            or not tracks[p]
            or max(tracks[p]) >= t
            or max(tracks[p]) != event["last"]
            or any(c in children or not tracks[c] or min(tracks[c]) != t for c in cs)
        ):
            raise ValueError(
                "Lineage conflict. Remove the division before changing these IDs."
            )
        parents.add(p)
        children.update(cs)
    if any(type(i) is not int or i < 0 or i >= len(w.stack) for i in g["checks"]):
        raise ValueError("Invalid field check.")


def affected(w, i, candidate):
    if w.truth is None or candidate is None:
        return []
    old = w.masks[i]
    diff = old != candidate
    keys = set(np.unique(old[diff]).tolist() + np.unique(candidate[diff]).tolist())
    return [
        r["cell"]
        for r in w.truth["frames"][i]
        if r["id"] and r["id"] in keys and r.get("status") == "Confirmed"
    ]


def consent(w, req, changes):
    if w.truth is None:
        return
    impacted = [(i, c) for i, m in changes.items() for c in affected(w, i, m)]
    if impacted and req.get("allowRecheck") != w.truth["version"]:
        return {"recheck": impacted, "version": w.truth["version"]}


def invalidate(g, i, row):
    if row.get("status") not in ("Uncertain", "Unresolvable"):
        row["status"] = "Needs recheck"
    row["recheck"] = True
    if i in g["checks"]:
        g["checks"].remove(i)


def on_edit(w, i, before, entry):
    g = w.truth
    if g is None:
        return
    rows = g["frames"][i]
    new = features(w, i)
    old = {r["id"]: r for r in rows if r["id"]}
    keys = {r["id"] for r in new}
    diff = before != w.masks[i]
    changed = set(
        np.unique(before[diff]).tolist() + np.unique(w.masks[i][diff]).tolist()
    ) - {0}
    error = ERRORS[INFER.get(entry["action"], 0)]
    origin = entry["origin"]
    if entry["action"] in ("split", "seeds", "watershed", "three") and any(
        old[k].get("error") == "Over-segmentation" for k in changed if k in old
    ):
        error = ERRORS[1]
    entry.update(error=error, labels=sorted(changed))
    gone = [r for k, r in old.items() if k not in keys and r.get("cell")]
    empty = [r for r in rows if not r["id"]]
    for row in new:
        k = row["id"]
        if k in old:
            prev = old[k]
            for name in (
                "cell",
                "status",
                "reason",
                "state",
                "origin",
                "error",
                "match",
                "flag",
                "recheck",
            ):
                if name in prev:
                    row[name] = prev[name]
        elif g["built"] or not i:
            restored = next((r for r in empty if r.get("removed") == k), None)
            if restored and entry["action"] in ("undo", "redo", "reset"):
                row["cell"] = restored["cell"]
                empty.remove(restored)
            else:
                assign_id(g, row)
        if k in changed:
            row.update(origin=origin, error=error, flag="Edited · check identity")
            row.pop("match", None)
            invalidate(g, i, row)
    for r in gone:
        # Remember the displaced identity, without inventing a footprint.
        obs = {
            "id": 0,
            "removed": r["id"],
            "cell": r["cell"],
            "x": r["x"],
            "y": r["y"],
            "state": "Uncertain",
            "flag": "Mask removed",
            "origin": origin,
            "error": error,
        }
        invalidate(g, i, obs)
        empty.append(obs)
    g["frames"][i] = new + empty
    if i in g["checks"]:
        g["checks"].remove(i)
    g["version"] += 1
    g["log"].append({"index": i, "action": "mask edit", "audit": len(w.audit) - 1})


def confirm(row):
    if row.get("removed") or row.get("recheck"):
        return
    if row.get("status") not in ("Uncertain", "Unresolvable"):
        row["status"] = "Confirmed"


def confirm_trajectory(frames, cell, req):
    """Explicit review after playback. Only accept existing visible observations."""
    first, last = req.get("first"), req.get("last")
    include = req.get("includeRechecks")
    if (
        type(first) is not int
        or type(last) is not int
        or not 0 <= first <= last < len(frames)
        or type(include) is not bool
    ):
        raise ValueError("Invalid trajectory range or recheck selection.")
    changed = []
    for j in range(first, last + 1):
        row = by_cell(frames[j], cell)
        if not row or not row["id"] or row.get("removed"):
            continue
        status = row.get("status", "Unreviewed")
        if status in ("Uncertain", "Unresolvable"):
            continue
        recheck = row.get("recheck") or status == "Needs recheck"
        if not (include if recheck else status == "Unreviewed"):
            continue
        changed.append([j, status, bool(row.get("recheck"))])
        row["status"] = "Confirmed"
        row.pop("recheck", None)
    if not changed:
        raise ValueError("No eligible observations in the selected range.")
    return changed


def update(g, i, req):
    action = req["action"]
    c = req.get("cell")
    frames = g["frames"]
    rows = frames[i]
    current = by_cell(rows, c) if c else None
    impacted = []

    def change(j, r):
        if r.get("status") == "Confirmed":
            impacted.append((j, r["cell"]))
        invalidate(g, j, r)

    if action == "field":
        if i not in g["checks"]:
            g["checks"].append(i)
    elif action == "confirmFrame":
        for row in rows:
            confirm(row)
        if i not in g["checks"]:
            g["checks"].append(i)
    elif action == "confirmCell":
        for obs in frames:
            row = by_cell(obs, c)
            if row:
                confirm(row)
    elif action == "annotate":
        if not current:
            raise ValueError(
                "No observation here. Assign a mask or record an invisible event first."
            )
        if current.get("removed"):
            raise ValueError("Resolve the missing mask first.")
        for k in ("status", "reason", "error", "state"):
            if k in req:
                current[k] = req[k]
        if current["id"] and current.get("state") == "Temporarily invisible":
            raise ValueError("Invisible events must be mask-free.")
        if "status" in req:
            if req["status"] == "Needs recheck":
                invalidate(g, i, current)
            else:
                current.pop("recheck", None)
    elif action == "invisible":
        if current and current["id"]:
            raise ValueError("This cell still has a mask. Reassign or delete it first.")
        if current and current.get("status") == "Confirmed":
            impacted.append((i, c))
        if not current:
            current = {"id": 0, "cell": c}
            rows.append(current)
        current.pop("removed", None)
        current.pop("recheck", None)
        current.update(
            x=req["point"][0],
            y=req["point"][1],
            state="Temporarily invisible",
            reason="Signal loss",
            status="Uncertain",
            origin="manual",
            flag="Invisible",
        )
    elif action == "removeEvent":
        if not current or current["id"]:
            raise ValueError("Choose a mask-free observation.")
        if current.get("status") == "Confirmed":
            impacted.append((i, c))
        rows.remove(current)
    elif action in ("assign", "swap", "reconnect", "break"):
        other = by_mask(rows, req.get("key"))
        if action == "break":
            if not current:
                raise ValueError("Choose the first frame of the new track.")
            new = g["next"]
            g["next"] += 1
            for j in range(i, len(frames)):
                a = by_cell(frames[j], c)
                if a:
                    change(j, a)
                    a["cell"] = new
        elif not other or other is current:
            raise ValueError("Click a mask belonging to another cell.")
        else:
            dest = other["cell"]
            if action == "swap" and (not current or not current["id"]):
                raise ValueError("Swap requires both cells at this frame.")
            if action == "reconnect":
                if any(by_cell(f, c) and by_cell(f, c)["id"] for f in frames[i:]):
                    raise ValueError(
                        "Overlapping tracks. Break the incorrect continuation first."
                    )
                if any(by_cell(f, dest) for f in frames[:i]):
                    raise ValueError(
                        "Reconnect at the start of a track or use Break first."
                    )
            for j in range(i, i + 1 if action == "assign" else len(frames)):
                a, b = by_cell(frames[j], c), by_cell(frames[j], dest)
                if a and not a["id"] and b and action != "swap":
                    change(j, a)
                    frames[j].remove(a)
                elif a and action != "reconnect":
                    change(j, a)
                    if action == "assign":
                        assign_id(g, a)
                    else:
                        a["cell"] = dest
                    a["error"] = "Identity switch"
                if b:
                    change(j, b)
                    b.update(cell=c, error="Identity switch")
    elif action == "division":
        children = [by_mask(rows, k) for k in req["keys"]]
        if (
            not i
            or not 2 <= len(children) <= 8
            or not all(children)
            or len(set(req["keys"])) != len(children)
        ):
            raise ValueError(
                "Select two or more distinct daughter masks on the first daughter frame."
            )
        if not any(by_cell(f, c) for f in frames[:i]):
            raise ValueError(
                "Select the parent and advance to the first daughter frame."
            )
        # A guessed track often runs across a real division. Cut the old suffix
        # and keep earlier assignments unchanged.
        for child in children:
            old = child["cell"]
            new = old
            if any(by_cell(f, old) for f in frames[:i]):
                new = g["next"]
                g["next"] += 1
            for j in range(i, len(frames)):
                r = by_cell(frames[j], old)
                if r and (j == i or new != old):
                    change(j, r)
                    r["cell"] = new
            child["state"] = "Re-spreading"
        j = max(j for j in range(i) if by_cell(frames[j], c))
        parent = by_cell(frames[j], c)
        change(j, parent)
        g["divisions"].append(
            {
                "parent": c,
                "children": [r["cell"] for r in children],
                "index": i,
                "last": j,
                "previous": parent.get("state", "Normal"),
            }
        )
        if parent["id"]:
            parent["state"] = "Division"
    elif action == "unlink":
        event = next((v for v in g["divisions"] if v["parent"] == c), None)
        if not event:
            raise ValueError("Select a parent with a recorded division.")
        j = event["last"]
        row = by_cell(frames[j], c)
        change(j, row)
        row["state"] = event["previous"]
        for child in event["children"]:
            change(event["index"], by_cell(frames[event["index"]], child))
        g["divisions"].remove(event)
    else:
        raise ValueError("Unknown annotation action.")
    return impacted


def mutate(w, i, req):
    action = req["action"]
    if action == "start" and w.truth is None:
        init(w)
    if w.truth is None:
        raise ValueError("Start annotation first.")
    if action in ("start", "read"):
        return w.truth
    if req.get("version") != w.truth["version"]:
        raise ValueError("Annotations changed. Reopen Ground Truth.")
    g = copy.deepcopy(w.truth)
    details = {}
    if action == "build":
        if g["built"]:
            raise ValueError("Trajectories already exist.")
        for r in g["frames"][0]:
            if r.get("removed"):
                continue
            r.pop("recheck", None)
            confirm(r)
        g["frames"][0] = [r for r in g["frames"][0] if not r.get("removed")]
        g["checks"] = [0]
        link(w, g)
    else:
        if not g["built"] and (i or action not in ("annotate", "removeEvent")):
            raise ValueError("Confirm F1 and build trajectories first.")
        if action not in ("field", "confirmFrame") and (
            type(req.get("cell")) is not int
            or not any(by_cell(f, req["cell"]) for f in g["frames"])
        ):
            raise ValueError("Select a cell first.")
        if action == "invisible":
            x, y = req["point"]
            if not (0 <= x < w.stack.shape[2] and 0 <= y < w.stack.shape[1]):
                raise ValueError("Record a location in the image.")
        if action == "confirmTrajectory":
            changed = confirm_trajectory(g["frames"], req["cell"], req)
            details = {k: req[k] for k in ("first", "last", "includeRechecks")}
            details["priorStatuses"] = changed
        else:
            impacted = update(g, i, req)
            if impacted and req.get("allowRecheck") != g["version"]:
                return {"recheck": impacted, "version": g["version"]}
    validate(w, g)
    g["version"] += 1
    g["log"].append(
        {
            "index": i,
            **details,
            **{
                k: req[k]
                for k in (
                    "action",
                    "cell",
                    "key",
                    "keys",
                    "point",
                    "status",
                    "state",
                    "reason",
                    "error",
                )
                if k in req
            },
        }
    )
    w.truth = g
    return g


def export(w, kind):
    """Two standalone, aligned exports. Every row states its review status."""
    g = w.truth
    if not g or not g["built"] or kind not in ("tracking", "segmentation"):
        raise ValueError("Build trajectories before exporting.")
    validate(w, g)
    tracks = defaultdict(list)
    for i, frame in enumerate(g["frames"]):
        for r in frame:
            tracks[r["cell"]].append((i, r))
    edge = {c for c, t in tracks.items() if any(r.get("edge") for _, r in t)}
    parents = {child: e["parent"] for e in g["divisions"] for child in e["children"]}
    masks = np.zeros(w.stack.shape, np.uint32)
    accepted = np.zeros(w.stack.shape, np.uint32)
    rows = []
    for i, frame in enumerate(g["frames"]):
        for r in frame:
            c, k = r["cell"], r["id"]
            ok = (
                r.get("status") == "Confirmed"
                and not r.get("recheck")
                and not r.get("removed")
            )
            if k:
                region = w.masks[i] == k
                val = c if kind == "tracking" else k
                masks[i][region] = val
                if ok:
                    accepted[i][region] = val
            rows.append(
                {
                    "frame": i + 1,
                    "mask": k or "",
                    "cell": c,
                    "parent": parents.get(c, ""),
                    "visible": int(bool(k)),
                    "status": r.get("status", "Unreviewed"),
                    "state": r.get("state", "Normal"),
                    "reason": r.get("reason", ""),
                    "error": r.get("error", ""),
                    "origin": r.get("origin", "initial"),
                    "recheck": int(bool(r.get("recheck"))),
                    "confirmed": int(bool(ok)),
                    "edge": int(r.get("edge", False)),
                    "ever_edge": int(c in edge),
                    "checked_field": int(i in g["checks"]),
                    "interior_reference": int(bool(k and ok and c not in edge)),
                    **{
                        s: r.get(s, "")
                        for s in (
                            "x",
                            "y",
                            "area",
                            "valid",
                            "1555",
                            "1658",
                            "sum1555",
                            "sum1658",
                            "agreement",
                            "match",
                            "flag",
                        )
                    },
                }
            )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:

        def image(name, matrix):
            buf = io.BytesIO()
            tifffile.imwrite(
                buf, matrix, photometric="minisblack", metadata={"axes": "TYX"}
            )
            z.writestr(name + ".tif", buf.getvalue())

        def table(name, data, fields=None):
            file = io.StringIO()
            writer = csv.DictWriter(file, fieldnames=fields or list(data[0]))
            writer.writeheader()
            writer.writerows(data)
            z.writestr(name + ".csv", file.getvalue())

        if not rows:
            raise ValueError("No observations to export.")
        image("cell_ids" if kind == "tracking" else "footprints", masks)
        image("confirmed_only", accepted)
        table("observations", rows)
        table(
            "fields",
            [
                {"frame": j + 1, "checked": int(j in g["checks"])}
                for j in range(len(g["frames"]))
            ],
        )
        if kind == "tracking":
            table(
                "lineage",
                [
                    {
                        "parent": e["parent"],
                        "child": c,
                        "last_parent": e["last"] + 1,
                        "first_child": e["index"] + 1,
                    }
                    for e in g["divisions"]
                    for c in e["children"]
                ],
                ["parent", "child", "last_parent", "first_child"],
            )
            table(
                "tracks",
                [
                    {
                        "cell": c,
                        "parent": parents.get(c, ""),
                        "start": t[0][0] + 1,
                        "end": t[-1][0] + 1,
                        "ever_edge": int(c in edge),
                        "gaps": t[-1][0] - t[0][0] + 1 - len(t),
                    }
                    for c, t in tracks.items()
                ],
            )
        else:
            source = w.source or {}
            image("primary", w.stack)
            if w.secondary is not None:
                image("auxiliary", w.secondary)
            image("static_map", w.static.mask.astype("uint8")[None])
            original = np.stack(
                [w.history.original.get(i, w.masks[i]) for i in range(len(masks))]
            )
            image("initial", original)
            image("changed_pixels", (original != masks).astype("uint8"))
            z.writestr("actions.json", json.dumps(w.audit))
            z.writestr("source.json", json.dumps(source))
        z.writestr(
            "README.txt",
            f"QCL {kind} reference. Frames start at 1. Original acquisition orientation. "
            "Mask IDs are frame-local. Cell IDs are provisional until reviewed. "
            "confirmed_only omits unresolved observations. Its zeros can include unreviewed pixels. "
            "Use observations.csv and fields.csv to filter. Edge cells are retained. "
            "Invisible events have no footprint. Unrecorded gaps are unknown. "
            "Intensities use native stage units, excluding enabled static defects. Match and agreement are heuristics. "
            "Check lineage, field coverage and missing detections before evaluation.",
        )
    return out.getvalue()
