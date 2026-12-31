"""Bounded, preview-only SAM 3.1 proposals from a single user-selected seed."""

import base64
import io
import subprocess
import tempfile
import threading
import uuid
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage as ndi
from scipy.optimize import linear_sum_assignment

if __package__:
    from . import ground_truth
else:
    import ground_truth

_ROOT = Path.home() / "Library/Application Support/QCL-Image-Analysis/sam31-mlx"
_GPU = threading.Lock()


def predict(images, seed, start):
    python = _ROOT / "env/bin/python"
    if not python.is_file() or not (_ROOT / "model/model.safetensors").is_file():
        raise ValueError(
            f"SAM 3.1 needs the local MLX environment and weights in {_ROOT}."
        )
    if not _GPU.acquire(blocking=False):
        raise ValueError("Another SAM preview is running. Try again when it finishes.")
    try:
        with tempfile.TemporaryDirectory() as folder:
            src, dst = Path(folder) / "input.npz", Path(folder) / "output.npy"
            np.savez(src, images=images, seed=seed, start=start)
            worker = Path(__file__).with_name("sam31_worker.py")
            proc = subprocess.run(
                [python, "-I", "-B", worker, src, dst],
                capture_output=True,
                timeout=300,
                check=False,
            )
            if proc.returncode or not dst.exists():
                message = proc.stderr.decode(errors="replace").strip().splitlines()
                detail = message[-1][:220] if message else "Check Metal availability."
                raise ValueError("SAM 3.1 preview failed. " + detail)
            masks = np.load(dst, allow_pickle=False)
            expected = seed.shape if seed.ndim == 4 else images.shape
            if masks.shape != expected or masks.dtype != bool:
                raise ValueError("Unexpected SAM mask dimensions.")
            return masks
    except subprocess.TimeoutExpired as exc:
        raise ValueError("SAM timed out. Try a shorter range.") from exc
    finally:
        _GPU.release()


def normalize(image):
    x = np.nan_to_num(image.astype(np.float32))
    lo, hi = np.percentile(x, (1, 99))
    return np.clip((x - lo) / (hi - lo or 1), 0, 1)


def inputs(w, frames):
    source = w.source or {}
    band, aux = source.get("wavenumber"), source.get("aux_band")
    pair = w.secondary is not None and {band, aux} == {1555, 1658}
    if pair and w.aux_static is None:
        w.aux_static = type(w.static)(w.secondary, w.static.mask)
        w.aux_static.update(w.secondary, w.static.mask, w.static.enabled)
    images = []
    for i in frames:
        x = normalize(w.static.corrected(w.stack[i]))
        if pair:
            y = normalize(w.aux_static.corrected(w.secondary[i]))
            a, b = (x, y) if band == 1555 else (y, x)
            x = 0.75 * a + 0.25 * b
        images.append(np.rint(x * 255).astype(np.uint8))
    return np.stack(images), "75% 1555 + 25% 1658" if pair else "Source band"


def thumbnail(image, labels, focus, crop):
    rgb = np.repeat(image[..., None], 3, axis=-1)
    edge = (labels > 0) & (
        ndi.minimum_filter(labels, 3) != ndi.maximum_filter(labels, 3)
    )
    rgb[edge] = (38, 230, 184)
    rgb[focus & ~ndi.binary_erosion(focus)] = (255, 176, 47)
    out = io.BytesIO()
    Image.fromarray(rgb[crop]).save(out, format="PNG")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()


def region(mask):
    yy, xx = np.nonzero(mask)
    return np.s_[
        max(0, yy.min() - 12) : yy.max() + 13, max(0, xx.min() - 12) : xx.max() + 13
    ]


def check_locks(w, i, candidate):
    for frame, key in w.locks:
        if frame == i and not np.array_equal(candidate == key, w.masks[i] == key):
            raise ValueError(
                f"F{i + 1} mask {key} is locked. Unlock it with Propagate first."
            )


def propose_target(w, i, previous, pred, image):
    """Stop rather than extrapolate through a competing cell or a contraction."""
    labels = w.masks[i]
    size = int(pred.sum())
    if size < max(5, previous.sum() * 0.55):
        raise ValueError("Signal lost or contraction detected")
    if size > previous.sum() * 1.65 or (previous & pred).sum() < 0.45 * min(
        size, previous.sum()
    ):
        raise ValueError("Abrupt size or position change")
    ring = ndi.binary_dilation(pred, iterations=3) & ~pred & (labels == 0)
    if (
        ring.sum() >= 8
        and abs(float(np.median(image[pred])) - np.median(image[ring])) < 8
    ):
        raise ValueError("Weak local contrast")
    pieces, n = ndi.label(pred, np.ones((3, 3)))
    areas = sorted(np.bincount(pieces.ravel())[1:], reverse=True)
    if n > 1 and areas[1] >= 0.3 * areas[0]:
        raise ValueError("Possible division or competing fragments")
    ids, hits = np.unique(labels[pred & (labels > 0)], return_counts=True)
    if not len(ids):
        raise ValueError("No matching cell in this frame")
    order = np.argsort(-hits)
    key = int(ids[order[0]])
    target = labels == key
    main = hits[order[0]]
    if main < 0.55 * size or main < 0.55 * target.sum():
        raise ValueError("Ambiguous cell match or possible merge")
    out = labels.copy()
    mask = pred.copy()
    adopted = []
    for k in order[1:]:
        other = labels == ids[k]
        if hits[k] >= 0.3 * main:
            raise ValueError("Possible division or adjacent cells")
        if (
            hits[k] >= 0.8 * other.sum()
            and (previous & other).sum() >= 0.4 * other.sum()
        ):
            adopted.append(int(ids[k]))
            mask |= other
        elif hits[k] > max(2, 0.06 * size):
            raise ValueError("Conflict with a neighboring mask")
        else:
            mask[other] = False
    out[target] = 0
    out[mask] = key
    check_locks(w, i, out)
    original = w.history.original.get(i)
    if original is not None and np.any((original != labels) & (target | mask)):
        raise ValueError("Existing correction in this region")
    crop = region(target | mask)
    return (
        out,
        mask,
        {
            "index": i,
            "label": key,
            "changed": int((out != labels).sum()),
            "fragments": adopted,
            "parts": ndi.label(mask, np.ones((3, 3)))[1],
            "before": thumbnail(image, labels, target, crop),
            "after": thumbnail(image, out, mask, crop),
        },
    )


def preview(w, i, key, req):
    radius, direction = int(req["radius"]), req["direction"]
    if not 1 <= radius <= 5 or direction not in ("both", "earlier", "later"):
        raise ValueError("Choose one to five steps and a direction.")
    seed = w.masks[i] == key
    stops, paths = [], []
    for step, name in ((-1, "earlier"), (1, "later")):
        path = []
        if direction in ("both", name):
            for j in range(i + step, i + step * (radius + 1), step):
                if not 0 <= j < len(w.stack):
                    break
                if j not in w.masks:
                    stops.append(f"F{j + 1} has no segmentation")
                    break
                path.append(j)
        paths.append(path)
    frames = paths[0][::-1] + [i] + paths[1]
    if len(frames) == 1:
        raise ValueError(
            "No segmented frames in this direction. Use Segment all first."
        )
    snapshots = {j: w.masks[j] for j in frames}
    images, mode = inputs(w, frames)
    predictions = predict(images, seed, i - frames[0])
    changes, rows, conflicts = {}, [], []
    for path in paths:
        previous = seed
        for j in path:
            k = j - frames[0]
            try:
                out, previous, row = propose_target(
                    w, j, previous, predictions[k], images[k]
                )
            except ValueError as exc:
                stops.append(f"F{j + 1} · {exc}")
                crop = region(previous | predictions[k])
                conflicts.append(
                    {
                        "index": j,
                        "image": thumbnail(images[k], w.masks[j], predictions[k], crop),
                    }
                )
                break
            rows.append(row)
            if row["changed"]:
                changes[j] = out
    ticket = uuid.uuid4().hex
    w.propagation = (ticket, i, key, snapshots, changes, w.locks.copy())
    return {
        "id": ticket,
        "rows": sorted(rows, key=lambda row: row["index"]),
        "stops": stops,
        "conflicts": conflicts,
        "mode": mode,
    }


def handle(w, i, req):
    action = req["action"]
    if action == "discard":
        if w.propagation and w.propagation[0] == req.get("id"):
            w.propagation = None
        return {}
    if action == "apply":
        draft = w.propagation
        if not draft or draft[0] != req.get("id") or draft[1] != i:
            raise ValueError("Preview expired. Generate a new preview.")
        _, _, key, snapshots, changes, locks = draft
        if locks != w.locks or any(
            w.masks.get(j) is not old for j, old in snapshots.items()
        ):
            raise ValueError("Masks or locks changed. Generate a new preview.")
        frames = set(req["frames"])
        if not frames or not frames.issubset(changes):
            raise ValueError("Select changed frames from this preview.")
        for j in frames:
            check_locks(w, j, changes[j])
        warning = ground_truth.consent(w, req, {j: changes[j] for j in frames})
        if warning:
            return warning
        updates = {}
        for j in sorted(frames):
            updates[j] = w.commit_edit(
                j, "propagate", changes[j], {**req, "seed": [i, key]}
            )[0]
        w.locks.add((i, key))
        w.propagation = None
        return {"updates": updates, "locks": sorted(w.locks)}
    if i not in w.masks:
        raise ValueError("Segment this frame first.")
    labels = w.masks[i]
    x, y = req["point"]
    if not (0 <= x < labels.shape[1] and 0 <= y < labels.shape[0]) or not labels[y, x]:
        raise ValueError("Click inside the source cell.")
    key = int(labels[y, x])
    pair = (i, key)
    if action == "select":
        seed = labels == key
        image, mode = inputs(w, [i])
        return {
            "key": key,
            "locked": pair in w.locks,
            "mode": mode,
            "image": thumbnail(image[0], labels, seed, region(seed)),
            "parts": ndi.label(seed, np.ones((3, 3)))[1],
        }
    if req.get("key") != key:
        raise ValueError("Select the source cell again.")
    if action == "lock":
        (w.locks.add if req["locked"] else w.locks.discard)(pair)
        w.propagation = None
        return {"locks": sorted(w.locks)}
    if action == "preview":
        w.propagation = None
        return preview(w, i, key, req)
    raise ValueError("Unknown propagation action.")


COLORS = [(255, 187, 55), (110, 174, 255), (255, 114, 174), (213, 250, 115)]


def repair_image(image, masks, crop):
    rgb = np.repeat(image[..., None], 3, axis=-1)
    for color, mask in zip(COLORS, masks):
        rgb[mask & ~ndi.binary_erosion(mask)] = color
    out = io.BytesIO()
    Image.fromarray(rgb[crop]).save(out, format="PNG")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()


def reference(w, i, j, keys):
    # Prefer explicitly assigned identities. Match the rest jointly by overlap.
    current = w.masks[i]
    labels = w.masks[j]
    nearby = np.unique(labels[np.isin(current, keys)])
    available = list(map(int, nearby[nearby > 0]))
    fixed = {}
    for k in keys:
        c = ground_truth.by_mask(w.truth["frames"][i], k)["cell"]
        match = ground_truth.by_cell(w.truth["frames"][j], c)
        if match and match["id"]:
            fixed[k] = match["id"]
    missing = [k for k in keys if k not in fixed]
    free = [v for v in available if v not in fixed.values()]
    if missing:
        if len(free) < len(missing):
            raise ValueError(
                f"F{j + 1} lacks distinct reference cells. Check the IDs first."
            )
        counts = np.array(
            [[np.sum((current == k) & (labels == v)) for v in free] for k in missing]
        )
        for a, b in zip(*linear_sum_assignment(-counts), strict=True):
            if not counts[a, b]:
                raise ValueError(
                    "Insufficient reference overlap. Assign the IDs first."
                )
            fixed[missing[a]] = free[b]
    return [fixed[k] for k in keys]


def repair(w, i, req):
    if not w.truth or not w.truth["built"] or not 0 < i < len(w.stack) - 1:
        raise ValueError("Repair needs trajectories and two adjacent reference frames.")
    if req["action"] == "apply":
        draft = w.repair
        if (
            not draft
            or draft[0] != req["ticket"]
            or draft[1] != i
            or draft[2] != w.truth["version"]
            or draft[3] != w.locks
        ):
            raise ValueError("Preview expired. Select the masks again.")
        result = w.commit_edit(i, "repair", draft[4], {**req, "seed": draft[5]})[0]
        if not result.get("recheck"):
            w.repair = None
        return result
    w.repair = None
    keys = req["keys"]
    labels = w.masks[i]
    if not (
        2 <= len(keys) <= 4
        and len(set(keys)) == len(keys)
        and all(type(k) is int and k > 0 and np.any(labels == k) for k in keys)
    ):
        raise ValueError("Select two to four distinct masks.")
    refs = [reference(w, i, j, keys) for j in (i - 1, i + 1)]
    seeds = np.stack(
        [
            [w.masks[j] == k for k in side]
            for j, side in zip((i - 1, i + 1), refs, strict=True)
        ]
    )
    current = np.stack([labels == k for k in keys])
    support = current.any(axis=0)
    crop = region(support | seeds.any(axis=(0, 1)))
    images, mode = inputs(w, [i - 1, i, i + 1])
    pred = predict(images, seeds, 1)

    # Signed distance supplies a soft spatial prior where the SAM proposals
    # overlap or leave a gap. Conserve exactly the visible selected footprint.
    def signed(mask):
        if not mask.any():
            return np.zeros_like(mask, dtype=float)
        return np.clip(
            ndi.distance_transform_edt(mask) - ndi.distance_transform_edt(~mask), -8, 8
        )

    scores = []
    for k in range(len(keys)):
        votes = sum(signed(m) for m in pred[:, k])
        prior = sum(signed(m) for m in seeds[:, k])
        scores.append(ndi.gaussian_filter(votes + 0.65 * prior, 0.8))
    winner = np.argmax(scores, axis=0)
    candidate = labels.copy()
    candidate[support] = np.asarray(keys, dtype=labels.dtype)[winner[support]]
    after = np.stack([candidate == k for k in keys])
    changed = int(np.count_nonzero(candidate != labels))
    reason = ""
    if any(not np.any(mask & support) for mask in pred.reshape(-1, *support.shape)):
        reason = "A SAM prediction is missing or outside the selected cells."
    if any(
        np.sum(a) < max(4, 0.25 * min(s.sum() for s in seeds[:, k]))
        for k, a in enumerate(after)
    ):
        reason = "A proposed cell lost too much area."
    if not changed:
        reason = "No boundary changes."
    try:
        check_locks(w, i, candidate)
    except ValueError as exc:
        reason = str(exc)
    ticket = uuid.uuid4().hex
    if not reason:
        w.repair = (
            ticket,
            i,
            w.truth["version"],
            w.locks.copy(),
            candidate,
            {"targets": keys, "references": refs},
        )
    return {
        "ticket": ticket,
        "mode": mode,
        "reason": reason,
        "changed": changed,
        "refs": refs,
        "pictures": [
            repair_image(img, masks, crop)
            for img, masks in (
                (images[0], seeds[0]),
                (images[2], seeds[1]),
                (images[1], pred[0]),
                (images[1], pred[1]),
                (images[1], current),
                (images[1], after),
            )
        ],
    }
