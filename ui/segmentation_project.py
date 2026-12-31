"""Portable review sessions. Read numeric arrays and JSON only, never extract files."""

import io
import json
import math
import zipfile
from collections import deque

import numpy as np

if __package__:
    from . import ground_truth
    from .mask_editor import count_masks
    from .static_artefacts import StaticMap
else:
    import ground_truth
    from mask_editor import count_masks
    from static_artefacts import StaticMap

LIMIT = 1024**3
FORMAT = "qcl-segmentation-1"


def dump_session(state, review, *, recovery=False):
    if not state.masks:
        raise ValueError("Segment a frame before saving.")
    buf = io.BytesIO()
    include_qc = state.cell_qc is not None and review.get("cellSelection", {}).get(
        "valid", True
    )
    manifest = {
        "format": FORMAT,
        "measurement_bands": sorted(state.measurement_bands),
        "cell_qc": include_qc,
        "source": state.source,
        "settings": state.settings,
        "segmented": sorted(state.masks),
        "static": state.static.info(),
        "decisions": state.static.decisions,
        "candidates": state.static.candidates,
        "refined": state.static.refined,
        "history": {},
        "locks": sorted(state.locks),
        "ground_truth": state.truth is not None,
        "reference_images": sorted(state.reference_images),
        "reference_notes": state.reference_notes,
        "raw_reference": getattr(state, "raw_reference", None),
    }
    # The local recovery ZIP can be rewritten after each decision. Store large
    # immutable image stacks directly to avoid blocking frame navigation.
    cost = (
        sum(a.nbytes for a in state.reference_images.values()) + state.stack.nbytes * 8
    )
    fast = recovery and cost < LIMIT * 0.85
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:

        def put(name, array):
            if name.startswith(("masks/", "edit_history/")):
                if array.min() < 0 or array.max() > 2**32 - 1:
                    raise ValueError("Invalid mask IDs.")
                array = array.astype(np.uint32, copy=False)
            path = name + ".npy"
            if fast and name.startswith("images/"):
                path = zipfile.ZipInfo(path)
                path.compress_type = zipfile.ZIP_STORED
            with archive.open(path, "w") as f:
                np.lib.format.write_array(
                    f, np.asarray(array), version=(1, 0), allow_pickle=False
                )

        def meta(name, value):
            encoded = json.dumps(value, allow_nan=False, separators=(",", ":")).encode()
            if len(encoded) > (256 if name == "quality/control" else 32) * 1024**2:
                raise ValueError(
                    "Project metadata is too large. Export CSV and TIFF separately."
                )
            archive.writestr(name + ".json", encoded)

        put("images/primary", state.stack)
        if state.truth is not None:
            meta("annotation/reference", state.truth)
        for name, images in state.reference_images.items():
            put(f"images/stages/{name}", images)
        if state.secondary is not None:
            put("images/auxiliary", state.secondary)
        evidence = state.evidence
        manifest["comparison"] = evidence.info(state)
        if evidence.absorbance is not None:
            for wave, stack in zip((1555, 1502), evidence.absorbance, strict=True):
                put(f"images/absorbance_{wave}", stack)
        for name in evidence.active:
            for i in state.masks:
                put(f"comparison/{name}/{i}", evidence.predictions[name][i])
        for wave, images in state.measurement_bands.items():
            put(f"images/spectrum_{wave}", images)
        if include_qc:
            meta("quality/control", state.cell_qc)
        put("static_artefacts/map", state.static.mask)
        put("static_artefacts/detected", state.static.detected)
        history = state.history
        for i, frame in state.masks.items():
            put(f"masks/corrected/{i}", frame)
            original = history.original.get(i, frame)
            put(f"masks/original/{i}", original)
            if i not in history.original:
                continue
            item = {"original": frame is original}
            for key in ("undo", "redo"):
                item[key] = []
                for k, labels in enumerate(getattr(history, key).get(i, ())):
                    item[key].append(labels is original)
                    if labels is not original:
                        put(f"edit_history/{i}/{key}/{k}", labels)
            manifest["history"][i] = item
        # Derived model labels are used only by QC. Keep the optional cache
        # small so a later edit can be checked without repeating inference.
        used = sum(f.file_size for f in archive.infolist())
        if include_qc and used < 512 * 1024**2 and state.stack.nbytes <= 32 * 1024**2:
            for name, cache in (
                ("aux", state.quality_aux | state.aux_labels),
                ("tta", state.tta_cache),
            ):
                manifest["qc_" + name] = sorted(cache)
                for i, entry in cache.items():
                    put(f"quality/{name}/{i}", np.asarray(entry, dtype=np.uint32))
        meta("project", manifest)
        meta("review/events", review)
        events = review.get("events", [])
        meta(
            "division_events/decisions",
            review.get("decisions") or [e for e in events if e.get("division")],
        )
        meta("edit_history/actions", state.audit)
        examples = []
        for j, row in enumerate(state.audit):
            if "example" not in row:
                continue
            # A pair includes context. Only the changed pixels were edited.
            name = f"training_data/{j}"
            put(name, state.examples[row["example"]])
            examples.append(dict(row, file=name + ".npy"))
        meta(
            "training_data/index",
            {
                "edits": examples,
                "kept": [
                    e for e in events if e.get("dismissed") and not e.get("stale")
                ],
                "semantics": "Zero-based frames. Each edit stores before/after label crops (2,Y,X) at [x0,y0,x1,y1). Use images/primary.npy for intensity. Only changed pixels are edited. Check subsequent undo/reset and final masks before training. Kept observations are not full-frame ground truth.",
            },
        )
        if sum(f.file_size for f in archive.infolist()) > 2 * LIMIT:
            raise ValueError(
                "Project exceeds 2 GiB uncompressed. Export masks as TIFF."
            )
    if buf.tell() > LIMIT:
        raise ValueError("Project exceeds 1 GiB. Export masks as TIFF.")
    return buf.getvalue()


def restore_session(workspace, body):
    """Validate in a new workspace so a failed import leaves live masks intact."""
    if len(body) > LIMIT:
        raise ValueError("Project exceeds 1 GiB.")
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        if sum(f.file_size for f in archive.infolist()) > 2 * LIMIT or len(
            set(archive.namelist())
        ) != len(archive.namelist()):
            raise ValueError("Invalid or oversized segmentation ZIP.")

        def meta(name):
            name += ".json"
            if (
                archive.getinfo(name).file_size
                > (256 if name == "quality/control.json" else 32) * 1024**2
            ):
                raise ValueError("Oversized project metadata.")
            return json.loads(archive.read(name))

        def array(name, shape=None, kind="u"):
            name += ".npy"
            with archive.open(name) as f:
                if np.lib.format.read_magic(f) != (1, 0):
                    raise ValueError("Unsupported array format.")
                dims, order, dtype = np.lib.format.read_array_header_1_0(f)
                size = math.prod(dims) * dtype.itemsize
                if (
                    not dims
                    or min(dims) < 1
                    or (shape is not None and shape != dims)
                    or dtype.kind not in kind
                    or dtype.itemsize > (4 if kind == "u" else 8)
                    or size + f.tell() != archive.getinfo(name).file_size
                ):
                    raise ValueError("Invalid project array dimensions or type.")
                data = np.frombuffer(f.read(), dtype=dtype).reshape(
                    dims, order="F" if order else "C"
                )
                if not np.isfinite(data).all():
                    raise ValueError("Invalid image pixels.")
                return data

        info = meta("project")
        if info.get("format") != FORMAT:
            raise ValueError("Choose a QCL segmentation ZIP.")
        stack = array("images/primary", kind="uif")
        n, h, w = stack.shape
        shape = h, w
        source = info["source"]
        if source:
            if len(source["frames"]) != n:
                raise ValueError("Wrong number of acquisition frames.")
            source["origin"] = "session"
        aux = (
            array("images/auxiliary", stack.shape, "uif")
            if (source or {}).get("aux_band")
            else None
        )
        a = info["static"]
        static = StaticMap(
            stack,
            array("static_artefacts/detected", shape, "b"),
            a["evidence"],
            a["bands"],
            a["skipped"],
            basis=a["basis"],
        )
        static.update(stack, array("static_artefacts/map", shape, "b"), a["enabled"])
        static.refined = info["refined"]
        static.candidates = info["candidates"]
        static.decisions = {int(k): v for k, v in info["decisions"].items()}
        result = workspace.load_array(stack, source, static, aux)
        for name in info.get("reference_images", []):
            if (
                name
                not in {
                    f"{stage}_{wave}"
                    for stage in (
                        "raw",
                        "reflectance",
                        "fourier",
                        "rolling",
                        "absorbance",
                        "baseline",
                    )
                    for wave in (1502, 1555, 1658, 1799)
                }
                or name in workspace.reference_images
            ):
                raise ValueError("Unexpected reference image name.")
            workspace.reference_images[name] = array(
                f"images/stages/{name}", stack.shape, "uif"
            )
        workspace.reference_notes = info.get("reference_notes", [])
        workspace.raw_reference = info.get("raw_reference")
        workspace.settings = info["settings"]
        for wave in info.get("measurement_bands", []):
            if wave not in (1085, 1555, 1658, 1740) or wave in (
                source["wavenumber"],
                source.get("aux_band"),
            ):
                raise ValueError("Invalid spectral band.")
            workspace.measurement_bands[wave] = array(
                f"images/spectrum_{wave}", stack.shape, "uif"
            )
        result["measurementBands"] = sorted(workspace.measurement_bands)
        histories = {}
        for i in info["segmented"]:
            if type(i) != int or not 0 <= i < n or i in workspace.masks:
                raise ValueError("Invalid frame number.")
            workspace.masks[i] = array(f"masks/corrected/{i}", shape)
            item = info["history"].get(str(i))
            if not item:
                continue
            history = workspace.history
            original = history.original[i] = array(f"masks/original/{i}", shape)
            if item["original"]:
                if not np.array_equal(original, workspace.masks[i]):
                    raise ValueError("Inconsistent mask history.")
                workspace.masks[i] = original
            for key in ("undo", "redo"):
                if len(item[key]) > 30:
                    raise ValueError("Invalid edit history.")
                getattr(history, key)[i] = deque(
                    (
                        original
                        if same
                        else array(f"edit_history/{i}/{key}/{k}", shape)
                        for k, same in enumerate(item[key])
                    ),
                    maxlen=30,
                )
            histories[i] = {
                "undo": bool(item["undo"]),
                "redo": bool(item["redo"]),
                "changed": not item["original"],
            }
        comparison = info.get("comparison", {})
        evidence = workspace.evidence
        if comparison.get("difference"):
            if not evidence.info(workspace)["eligible"]:
                raise ValueError("Invalid absorbance comparison source.")
            evidence.absorbance = tuple(
                array(f"images/absorbance_{wave}", stack.shape, "f")
                for wave in (1555, 1502)
            )
        for name in comparison.get("active", []):
            if name not in evidence.predictions or not evidence.info(workspace)[name]:
                raise ValueError("Invalid comparison image.")
            evidence.predictions[name] = {
                i: array(f"comparison/{name}/{i}", shape) for i in workspace.masks
            }
        evidence.activate(
            workspace, comparison.get("active", []), comparison.get("missing", False)
        )
        result["evidence"] = evidence.info(workspace)
        workspace.audit = meta("edit_history/actions")
        for j, row in enumerate(workspace.audit):
            if "example" in row:
                x, y, r, b = row["box"]
                row["example"] = len(workspace.examples)
                workspace.examples.append(
                    array(f"training_data/{j}", (2, b - y, r - x))
                )
        if info.get("cell_qc"):
            quality = meta("quality/control")
            if len(quality["frames"]) != n or len(workspace.masks) != n:
                raise ValueError("QC frame count differs from the masks.")
            for i, records in enumerate(quality["frames"]):
                keys = set(map(int, np.unique(workspace.masks[i]))) - {0}
                if len(keys) != len(records) or keys != {r["id"] for r in records}:
                    raise ValueError("QC labels differ from the saved masks.")
            for name, store, dims in (
                ("aux", workspace.quality_aux, shape),
                ("tta", workspace.tta_cache, (5, *shape)),
            ):
                for i in info.get("qc_" + name, []):
                    if type(i) != int or not 0 <= i < n or i in store:
                        raise ValueError("Invalid QC prediction index.")
                    store[i] = array(f"quality/{name}/{i}", dims)
            workspace.cell_qc = quality
            result["hasQC"] = True
        for i, label in info.get("locks", []):
            if (
                type(i) is not int
                or type(label) is not int
                or label <= 0
                or i not in workspace.masks
                or not np.any(workspace.masks[i] == label)
            ):
                raise ValueError("Invalid locked mask.")
            workspace.locks.add((i, label))
        result["locks"] = sorted(workspace.locks)
        if info.get("ground_truth"):
            g = meta("annotation/reference")
            ground_truth.validate(workspace, g)
            workspace.truth = g
            result["hasTruth"] = True
        review = meta("review/events")
        for e in review["events"]:
            x, y, r, b = e["box"]
            if not (
                0 <= x < r <= w
                and 0 <= y < b <= h
                and e["index"] in workspace.masks
                and isinstance(e["points"], list)
                and isinstance(e["kind"], str)
            ):
                raise ValueError("Invalid review event.")
            for key in (
                "reference",
                "confirmed",
                "return_frame",
                "until",
                "seed_frame",
            ):
                if key in e and not 0 <= e[key] < n:
                    raise ValueError("Invalid event frame.")
        result.update(
            review=review,
            settings=workspace.settings,
            histories=histories,
            counts={i: count_masks(v) for i, v in workspace.masks.items()},
            relink=bool(workspace.raw_reference),
        )
        return result
