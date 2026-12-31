"""Shared Cellpose-SAM mask editor and standalone TIFF workbench."""

import argparse
import errno
import io
import json
import math
import threading
import uuid
import webbrowser
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import tifffile
from PIL import Image
from scipy.ndimage import maximum_filter, minimum_filter

if __package__:
    from . import ground_truth, propagation
    from .mask_editor import History, count_masks, propose
    from .near_field import (
        follow_contractions,
        gradual_contractions,
        signal_mask,
        spot_review,
        supports_merge,
    )
    from .review_events import edit_bounds, group_findings
    from .segmentation_evidence import Evidence
    from .segmentation_project import dump_session, restore_session
    from .small_signals import candidates
    from .static_artefacts import StaticMap
    from .temporal import Options, consistent_parts, objects, scan
else:
    import ground_truth
    import propagation
    from mask_editor import History, count_masks, propose
    from near_field import (
        follow_contractions,
        gradual_contractions,
        signal_mask,
        spot_review,
        supports_merge,
    )
    from review_events import edit_bounds, group_findings
    from segmentation_evidence import Evidence
    from segmentation_project import dump_session, restore_session
    from small_signals import candidates
    from static_artefacts import StaticMap
    from temporal import Options, consistent_parts, objects, scan

UI = Path(__file__).parent
FILES = {
    "/truth.js": (UI / "static_tracking/truth.js", "text/javascript"),
    "/truth.css": (UI / "static_tracking/truth.css", "text/css"),
    "/": (UI / "static_tracking/index.html", "text/html; charset=utf-8"),
    "/app.js": (UI / "static_tracking/app.js", "text/javascript"),
    "/cell-quality.js": (UI / "static_tracking/quality.js", "text/javascript"),
    "/segmentation.js": (UI / "static_tracking/app.js", "text/javascript"),
    "/styles.css": (UI / "static_processing/styles.css", "text/css"),
}


class ZAxisConfirmation(ValueError):
    """The file may contain a physical depth series."""


def read_stack(data, *, z_as_time=False):
    with tifffile.TiffFile(io.BytesIO(data)) as tif:
        if len(tif.series) != 1:
            raise ValueError("Choose one grayscale series with matching frame sizes.")
        series = tif.series[0]
        if series.axes not in ("YX", "TYX", "QYX", "IYX", "ZYX") or (
            series.keyframe.photometric not in (0, 1)
        ):
            raise ValueError(
                f"Expected grayscale time pages (TYX), found {series.axes}."
            )
        if series.dtype.kind not in "uif" or series.nbytes > 2**31:
            raise ValueError("Use a numeric stack up to 2 GiB uncompressed.")
        if series.axes == "ZYX" and not z_as_time:
            raise ZAxisConfirmation(
                f"This TIFF labels {series.shape[0]} pages as depth (ZYX). "
                "Read them in order as time frames (TYX)? "
                "Choose Cancel for a physical Z-stack."
            )
        stack = series.asarray().reshape((-1, *series.shape[-2:]))
        if not all(np.isfinite(frame).all() for frame in stack):
            raise ValueError("Stack contains NaN or infinite values.")
        return stack


def preview(frame, labels, mode, previous=None):
    low, high = np.percentile(frame, [1, 99])
    if high <= low:
        low, high = float(frame.min()), float(frame.max())
    gray = np.clip((frame.astype(float) - low) / (high - low or 1), 0, 1)
    rgb = np.repeat((gray * 255).astype("uint8")[..., None], 3, axis=2)
    if mode == "Annotation" and labels is not None:
        edge = (maximum_filter(labels, 3) != minimum_filter(labels, 3)) & (labels > 0)
        palette = {
            "current": (255, 202, 66),
            "confirmed": (67, 232, 145),
            "issue": (255, 92, 103),
            "unknown": (255, 153, 66),
            "edge": (168, 178, 188),
        }
        for k in np.unique(labels):
            if k:
                color = previous.get(str(int(k)))
                region = labels == k
                if color == "current":
                    rgb[region] = 0.82 * rgb[region] + 0.18 * np.array(palette[color])
                rgb[region & edge] = palette.get(color, (60, 222, 238))
    elif mode == "Quality" and labels is not None:
        edges = maximum_filter(labels, 3) != minimum_filter(labels, 3)
        palette = {
            "good": (51, 244, 184),
            "review": (255, 190, 69),
            "low": (255, 89, 89),
            "edited": (94, 174, 255),
            "unknown": (185, 138, 245),
        }
        ids, inverse = np.unique(labels, return_inverse=True)
        colors = np.array(
            [palette.get(previous.get(str(int(k))), (0, 0, 0)) for k in ids],
            dtype=np.uint8,
        )
        overlay = colors[inverse.reshape(labels.shape)]
        active = overlay.any(axis=2) & (labels > 0)
        rgb[active] = 0.75 * rgb[active] + 0.25 * overlay[active]
        rgb[active & edges] = overlay[active & edges]
        rgb[(labels > 0) & ~active] //= 4
        # Mark actual contact pixels without recoloring the rest of an outline.
        contact = np.zeros_like(active)
        contact[[0, -1], :] = True
        contact[:, [0, -1]] = True
        rgb[active & contact] = (191, 85, 255)
    elif mode == "Suggested":
        edges = maximum_filter(labels, 3) != minimum_filter(labels, 3)
        rgb[edges & (labels > 0)] = (255, 181, 68)
        rgb[(previous > 0) & (labels == 0)] = (255, 93, 87)
        rgb[(previous == 0) & (labels > 0)] = (74, 167, 255)
    elif mode == "Static":
        rgb[labels] = (255, 147, 40)
    elif labels is not None and mode in ("Outline", "Hollows"):
        edges = maximum_filter(labels, 3) != minimum_filter(labels, 3)
        rgb[edges & (labels > 0)] = (42, 255, 198)
        if mode == "Hollows":
            for x, y in previous:
                rgb[y - 2 : y + 3, x] = (255, 186, 52)
                rgb[y, x - 2 : x + 3] = (255, 186, 52)
    elif labels is not None and mode == "Masks":
        ids = labels[labels > 0].astype("uint32")
        colors = 55 + ids[:, None] * np.array([73, 139, 191]) % 201
        rgb[labels > 0] = rgb[labels > 0] * 0.35 + colors * 0.65
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, format="PNG")
    return buf.getvalue()


class Workspace:
    model = None
    model_key = None
    token = None
    runner = None
    source = None

    def load(self, data, *, z_as_time=False):
        return self.load_array(read_stack(data, z_as_time=z_as_time))

    def load_array(self, stack, source=None, static=None, secondary=None):
        self.truth = self.repair = None
        self.reference_images = {}
        self.reference_notes = []
        self.evidence = Evidence()
        self.linked_inputs = None
        self.measurement_bands = {}
        self.cell_qc = None
        self.qc_job = None
        self.tta_cache = {}
        self.quality_aux = {}
        self.secondary = secondary
        self.aux_labels = {}
        self.audit = []
        self.examples = []
        self.raw_reference = self.linked_raw = None
        self.aux_static = None
        self.static = static or StaticMap(stack)
        self.stack = stack
        self.source = source
        self.token = uuid.uuid4().hex
        self.masks = {}
        self.locks = set()
        self.propagation = None
        self.history = History()
        self.settings = None
        return {
            "token": self.token,
            "source": self.source,
            "static": self.static.info(),
            "shape": self.stack.shape,
            "dtype": str(self.stack.dtype),
        }

    def set_static(self, action, data):
        if self.masks:
            raise ValueError(
                "Reload the images before changing the static map. Save any edited masks first."
            )
        static = self.static
        mask, enabled = static.mask, static.enabled
        decisions = static.decisions.copy()
        if action == "import":
            pages = read_stack(data)
            if len(pages) != 1 or not np.isin(pages, [0, 1, 255]).all():
                raise ValueError("Choose a single binary static map TIFF.")
            mask = pages[0].astype(bool)
            decisions = dict.fromkeys(range(len(static.candidates)), "import")
            enabled = True
        elif action == "reset":
            mask, enabled = static.detected, True
            decisions.clear()
        elif action in ("keep", "confirm"):
            key = int(data["candidate"])
            if key in decisions or not 0 <= key < len(static.candidates):
                raise ValueError("Choose an unresolved region.")
            decisions[key] = action
            if action == "confirm":
                xx, yy = zip(*static.candidates[key]["points"], strict=True)
                mask = mask.copy()
                mask[yy, xx] = True
                enabled = True
        elif action == "toggle":
            enabled = not enabled
        elif action == "point":
            from scipy.ndimage import label

            x, y = map(int, data["point"])
            if not (0 <= x < mask.shape[1] and 0 <= y < mask.shape[0]):
                raise ValueError("Click inside the image.")
            mask = mask.copy()
            if mask[y, x]:
                groups, _ = label(mask, np.ones((3, 3)))
                mask[groups == groups[y, x]] = False
            else:
                mask[max(0, y - 1) : y + 2, max(0, x - 1) : x + 2] = True
            enabled = True
        else:
            raise ValueError("Unknown static map operation.")
        static.update(self.stack, mask, enabled)
        self.reset_checks()
        static.decisions = decisions
        self.token = uuid.uuid4().hex
        return {"token": self.token, "static": static.info()}

    def import_masks(self, data, *, z_as_time=False):
        if self.truth:
            raise ValueError(
                "Save your annotations and load a fresh source before replacing masks."
            )
        if self.locks:
            raise ValueError("Unlock protected masks before replacing the stack.")
        self.propagation = None
        labels = read_stack(data, z_as_time=z_as_time)
        if labels.shape != self.stack.shape:
            raise ValueError(
                f"Mask shape {labels.shape} must match image stack {self.stack.shape} (T,Y,X)."
            )
        if (
            labels.dtype.kind not in "iu"
            or labels.min() < 0
            or int(labels.max()) > 2**32 - 1
        ):
            raise ValueError(
                "Use integer mask IDs from 0 to 4294967295. Background is 0."
            )
        counts = [count_masks(frame) for frame in labels]
        self.reset_checks()
        self.masks = dict(enumerate(labels))
        self.history = History()
        self.audit.clear()
        self.examples.clear()
        self.settings = {"source": "imported"}
        return {"counts": counts}

    def edit(self, i, req):
        if i not in self.masks:
            raise ValueError("Segment this frame or import masks first.")
        labels = self.masks[i]
        action = req["action"]
        if action == "peak":
            x, y = req["points"][0]
            matches = [
                s
                for s in candidates(
                    self.static.corrected(self.stack[i]), labels, **req.get("spots", {})
                )
                if any((u - x) ** 2 + (v - y) ** 2 <= 4 for u, v in s["points"])
                and not self.static.near(s)
            ]
            if len(matches) != 1:
                raise ValueError(
                    "No isolated peak here. Use Draw to outline the signal."
                )
            req = {**req, "points": matches[0]["points"]}
            action = "spot"
        candidate = None
        if action not in ("reset", "undo", "redo"):
            candidate = propose(
                labels, self.static.corrected(self.stack[i]), action, req["points"]
            )
            if req.get("preview"):
                return preview(
                    self.stack[i], candidate, "Suggested", labels
                ), "image/png"
        return self.commit_edit(i, action, candidate, req)

    def commit_edit(self, i, action, candidate, req):
        labels = self.masks[i]
        future = candidate
        if action in ("undo", "redo"):
            stack = getattr(self.history, action).get(i)
            future = stack[-1] if stack else None
        elif action == "reset":
            future = self.history.original.get(i)
        if future is not None:
            propagation.check_locks(self, i, future)
            warning = ground_truth.consent(self, req, {i: future})
            if warning:
                return warning, "application/json"
        result = self.history.change(i, labels, action, candidate)
        box = edit_bounds(labels, result)
        self.audit.append(
            {
                "index": i,
                "box": box,
                "action": action,
                **({"seed": req["seed"]} if action in ("propagate", "repair") else {}),
                "points": req.get("points", []),
                "origin": "SAM 3.1"
                if action in ("propagate", "repair")
                else "accepted"
                if req.get("review")
                else "manual",
            }
        )
        if box and action not in ("reset", "undo", "redo"):
            x, y, r, b = box
            self.audit[-1]["example"] = len(self.examples)
            self.examples.append(
                np.stack([labels[y:b, x:r], result[y:b, x:r]]).astype("uint32")
            )
        self.cell_qc = self.qc_job = None
        self.masks[i] = result
        self.evidence.scores.pop(i, None)
        ground_truth.on_edit(self, i, labels, self.audit[-1])
        return {
            "count": count_masks(result),
            "box": box,
            "undo": bool(self.history.undo[i]),
            "redo": bool(self.history.redo[i]),
            "changed": result is not self.history.original[i],
        }, "application/json"

    def auxiliary_labels(self, i):
        if i not in self.aux_labels:
            if self.aux_static is None:
                self.aux_static = StaticMap(self.secondary, self.static.mask)
                self.aux_static.update(
                    self.secondary, self.static.mask, self.static.enabled
                )
            check = Workspace()
            check.runner = self.runner
            check.load_array(self.secondary, static=self.aux_static)
            check.segment(i, self.settings)
            self.aux_labels[i] = check.masks[i]
        return self.aux_labels[i]

    def cross_check(self, i, candidate, ids):
        if {
            (self.source or {}).get("wavenumber"),
            (self.source or {}).get("aux_band"),
        } != {1555, 1658}:
            return False
        return consistent_parts(
            candidate, ids, [self.auxiliary_labels(i)], minimum=0.80
        )

    def temporal(self, settings, auto=False, spots=None, protected=(), cross=True):
        auto = auto and self.truth is None
        if len(self.stack) < 2 or len(self.masks) != len(self.stack):
            raise ValueError("Load masks for every frame of a time series first.")
        opt = Options(**settings)
        snapshot = [self.masks[i] for i in range(len(self.stack))]
        frames = [objects(m) for m in snapshot]
        issues = scan(snapshot, opt, frames)
        invert = (spots or {}).get("invert", (self.settings or {}).get("invert", False))
        signals = []
        if opt.followup:
            if spots is not None:
                signals = spot_review(
                    self.stack,
                    snapshot,
                    frames,
                    opt.followup,
                    static=self.static,
                    **spots,
                )
            if opt.area_changes:
                issues.extend(
                    gradual_contractions(
                        snapshot, frames, opt.followup, opt.exclude_edges
                    )
                )
            follow_contractions(
                issues,
                snapshot,
                frames,
                signals,
                opt.followup,
                opt.max_children,
                opt.suggest,
            )
        updates = {}
        planned = {}
        locked = {(int(i), tuple(box)) for i, box in protected}
        warning = None
        for issue in issues:
            if not issue["points"]:
                continue
            i = issue["index"]
            labels = planned.get(i, snapshot[i])
            action = issue.setdefault("action", "temporal")
            protected_frame = (
                i in self.history.original
                or (opt.followup and (self.settings or {}).get("source") == "imported")
                or (i, tuple(issue["box"])) in locked
            )
            if protected_frame:
                issue["strong"] = False
            try:
                candidate = propose(
                    labels,
                    self.static.corrected(self.stack[i]),
                    action,
                    issue["points"],
                )
            except (ValueError, OverflowError):
                issue.update(points=[], strong=False)
                continue
            if action == "merge":
                issue["strong"] = issue["strong"] and supports_merge(
                    self.static.corrected(self.stack[i]),
                    labels,
                    issue["points"],
                    invert,
                )
            else:
                ids = [int(candidate[y, x]) for x, y in issue["points"]]
                areas = [int(np.count_nonzero(candidate == id_)) for id_ in ids]
                issue["areas"] = areas
                if min(areas) < max(5, sum(areas) * 0.15):
                    issue["strong"] = False
                if issue["strong"]:
                    issue["strong"] = consistent_parts(
                        candidate,
                        ids,
                        [snapshot[i - 1], snapshot[i + 1]],
                        minimum=0.75 if opt.followup else 0.5,
                    )
                if (
                    cross
                    and auto
                    and opt.suggest
                    and opt.followup
                    and not issue["strong"]
                    and not protected_frame
                    and self.secondary is not None
                    and self.runner is not None
                    and (self.settings or {}).get("model")
                    and not warning
                    and issue["kind"] == "Possible merge"
                    and len(ids) == 2
                    and len(set(ids)) == 2
                    and abs(issue["change"]) <= 10
                    and min(areas) >= max(5, sum(areas) * 0.15)
                    and 2 <= i < len(snapshot) - 2
                    and opt.persistence <= 2
                    and consistent_parts(
                        candidate, ids, [snapshot[i - 1], snapshot[i + 1]], minimum=0.65
                    )
                    and consistent_parts(
                        candidate, ids, [snapshot[i - 2], snapshot[i + 2]], minimum=0.50
                    )
                ):
                    try:
                        issue["strong"] = self.cross_check(i, candidate, ids)
                        issue["cross_band"] = issue["strong"]
                    except (ValueError, RuntimeError, OSError, EOFError) as exc:
                        warning = f"Auxiliary check unavailable. Review remaining proposals. {exc}"
            if auto and issue["strong"]:
                try:
                    propagation.check_locks(self, i, candidate)
                except ValueError:
                    issue["strong"] = False
                    continue
                planned[i] = candidate
                issue["applied"] = True
        group_findings(issues + signals, snapshot, frames)
        for e in issues:
            if e.get("applied"):
                self.audit.append(
                    {
                        "index": e["index"],
                        "box": e["box"],
                        "action": e["action"],
                        "points": e["points"],
                        "origin": "automatic",
                        "cross_band": e.get("cross_band", False),
                    }
                )
        # All proposals use a frozen reference stack. Commit once per changed frame.
        for i, candidate in planned.items():
            self.masks[i] = self.history.change(i, snapshot[i], "temporal", candidate)
            self.evidence.scores.pop(i, None)
            updates[i] = {
                "count": count_masks(candidate),
                "undo": True,
                "redo": False,
                "changed": True,
            }
        self.cell_qc = self.qc_job = None
        if updates and opt.followup:
            # Never leave a proposal based on a replaced boundary in the active queue.
            refreshed = self.temporal(settings, False, spots, protected, False)[
                "issues"
            ]
            for j, e in enumerate(issues):
                if e.get("applied"):
                    e["group"] = f"auto-{j}"
                    refreshed.append(e)
            return {
                "issues": refreshed,
                "updates": updates,
                "warning": warning,
                "refreshed": True,
            }
        return {"issues": issues + signals, "updates": updates, "warning": warning}

    def predict(self, frame, settings):
        """Run inference without committing any change to the editor."""
        name, device = settings["model"], settings["device"]
        if name not in ("cpsam_v2", "cpsam") or device not in ("auto", "cpu"):
            raise ValueError("Invalid model or device.")
        params = {
            key: float(settings[key])
            for key in ("diameter", "flow_threshold", "cellprob_threshold")
        }
        if not all(map(math.isfinite, params.values())) or params["flow_threshold"] < 0:
            raise ValueError("Invalid threshold.")
        if params["diameter"] == 0:
            params["diameter"] = None
        elif params["diameter"] < 1:
            raise ValueError("Use 0 or a diameter of at least 1 px.")
        params["min_size"] = int(settings["min_size"])
        if params["min_size"] < 1:
            raise ValueError("Minimum size must be positive.")
        frame = np.asarray(frame, dtype=np.float32)
        if settings["invert"]:
            frame = -frame
        if self.runner is not None:
            labels = self.runner.segment(frame, {**settings, **params}, lambda: None)
            device_used = device
        else:
            if self.model_key != (name, device):
                from cellpose import models

                self.model = None
                self.model_key = None
                self.model = models.CellposeModel(
                    gpu=device == "auto", pretrained_model=name
                )
                self.model_key = (name, device)
            labels, *_ = self.model.eval(frame, normalize=True, do_3D=False, **params)
            device_used = str(self.model.device)
        if labels.shape != frame.shape:
            raise ValueError("Cellpose returned an unexpected mask size.")
        return labels, device_used

    def reset_checks(self):
        self.cell_qc = self.qc_job = self.aux_static = None
        self.evidence.reset()
        self.tta_cache.clear()
        self.quality_aux.clear()
        self.aux_labels.clear()

    def segment(self, i, settings):
        if self.truth:
            raise ValueError(
                "Save your annotations and load a fresh source before re-segmenting."
            )
        if self.locks and (
            self.settings != settings or any(j == i for j, _ in self.locks)
        ):
            raise ValueError(
                "Unlock protected masks before re-segmenting these frames."
            )
        self.propagation = None
        labels, device_used = self.predict(
            self.static.corrected(self.stack[i]), settings
        )
        self.cell_qc = self.qc_job = None
        if self.settings != settings:
            self.reset_checks()
            self.audit.clear()
            self.examples.clear()
            self.masks.clear()
            self.history = History()
            self.settings = settings
        if i in self.masks:
            self.audit = [e for e in self.audit if e["index"] != i]
        self.history.forget(i)
        self.masks[i] = labels
        self.evidence.active = ()
        self.evidence.missing = False
        self.evidence.scores.clear()
        return {
            "count": int(np.count_nonzero(np.unique(labels))),
            "device": device_used,
            "done": len(self.masks),
        }

    def export(self, i, full, original=False, signal=None, flip_h=False, flip_v=False):
        indices = range(len(self.stack)) if full else [i]
        if any(k not in self.masks for k in indices):
            raise ValueError("Segment the requested frames first.")
        masks = self.masks.copy()
        if original:
            masks.update(self.history.original)
        metadata = {"mask_type": "original" if original else "estimated_footprint"}
        if signal is not None:
            if original:
                raise ValueError("Choose original masks or the near-field signal.")
            limits = []
            for k in indices:
                masks[k], limit = signal_mask(
                    self.stack[k], masks[k], excluded=self.static.excluded, **signal
                )
                limits.append(limit)
            metadata.update(
                mask_type="near_field_signal", thresholds=limits, signal=signal
            )
        dtype = "uint16" if max(masks[k].max() for k in indices) <= 65535 else "uint32"
        stack = np.stack([masks[k] for k in indices]).astype(dtype)
        if flip_h or flip_v:
            metadata.update(flip_horizontal=flip_h, flip_vertical=flip_v)
            if flip_h:
                stack = stack[:, :, ::-1]
            if flip_v:
                stack = stack[:, ::-1, :]
        buf = io.BytesIO()
        tifffile.imwrite(
            buf,
            stack,
            photometric="minisblack",
            metadata={
                "axes": "TYX",
                **metadata,
                **(
                    {
                        "qcl_source": {
                            **self.source,
                            "frames": [self.source["frames"][k] for k in indices],
                        }
                    }
                    if self.source
                    else {}
                ),
                "settings": self.settings,
                "static_artefacts": self.static.info(),
                "edited_frames": []
                if original
                else [
                    k + 1
                    for k in indices
                    if k in self.history.original
                    and masks[k] is not self.history.original[k]
                ],
                "first_frame": indices[0] + 1,
            },
        )
        return buf.getvalue()


class Handler(BaseHTTPRequestHandler):
    state = Workspace()
    lock = threading.Lock()

    def respond(self, data, mime="application/json"):
        if isinstance(data, dict):
            data = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/editor-version":
            return self.respond({"version": 2})
        if self.path not in FILES:
            return self.send_error(404)
        path, mime = FILES[self.path]
        self.respond(path.read_bytes(), mime)

    def do_POST(self):
        if self.headers.get("X-QCL") != "tracking":
            return self.send_error(403)
        try:
            size = int(self.headers["Content-Length"])
            if not 0 < size <= 2**31:
                raise ValueError("File must be nonempty and at most 2 GiB.")
            body = self.rfile.read(size)
            with self.lock:
                result, mime = self.process(body)
        except Exception as exc:  # noqa: BLE001 - surface third-party model and decoder failures
            self.send_response(400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write((str(exc) or type(exc).__name__).encode())
            return
        self.respond(result, mime)

    def process(self, body):
        state = self.state
        if self.path in ("/load", "/load-z-as-time"):
            try:
                result = state.load(body, z_as_time=self.path == "/load-z-as-time")
            except ZAxisConfirmation as exc:
                result = {"confirmZ": str(exc)}
            return result, "application/json"
        return workspace_request(state, self.path, body, self.headers.get("X-Stack"))


def workspace_request(state, path, body, stack_token):
    """Shared editor operations for standalone and processing sessions."""
    if path == "/resume":
        restored = Workspace()
        restored.runner = state.runner
        result = restore_session(restored, body)
        state.__dict__.clear()
        state.__dict__.update(restored.__dict__)
        return result, "application/json"
    if path in ("/masks", "/masks-z-as-time", "/static-import"):
        if not state.token or stack_token != state.token:
            raise ValueError("Stack replaced. Reload the source stack first.")
        if path == "/static-import":
            return state.set_static("import", body), "application/json"
        try:
            result = state.import_masks(body, z_as_time=path == "/masks-z-as-time")
        except ZAxisConfirmation as exc:
            result = {"confirmZ": str(exc)}
        return result, "application/json"
    req = json.loads(body)
    if not state.token or req["token"] != state.token:
        raise ValueError("Stack replaced in another tab. Reload the source stack.")
    i = int(req["index"])
    if not 0 <= i < len(state.stack):
        raise ValueError("Invalid frame.")
    if path == "/truth":
        return ground_truth.mutate(state, i, req), "application/json"
    if path == "/truth-export":
        return ground_truth.export(state, req["kind"]), "application/zip"
    if path == "/repair":
        return propagation.repair(state, i, req), "application/json"
    if path == "/save-session":
        return dump_session(
            state, req["review"], recovery=req.get("recovery") is True
        ), "application/zip"
    if path == "/static":
        return state.set_static(req["action"], req), "application/json"
    if path == "/refine-static":
        if (
            len(state.masks) != len(state.stack)
            or state.truth is not None
            or state.locks
            or state.history.original
            or not (state.settings or {}).get("model")
        ):
            raise ValueError("Static refinement needs a complete, unedited model run.")
        prior = state.static.mask
        rerun = state.static.refine(state.stack, state.masks)
        if state.static.mask is not prior:
            state.reset_checks()
        return {"static": state.static.info(), "rerun": rerun}, "application/json"
    if path == "/static-export":
        buf = io.BytesIO()
        tifffile.imwrite(
            buf,
            state.static.mask.astype("uint8"),
            metadata={
                "axes": "YX",
                "mask_type": "static_artefacts",
                "static": state.static.info(),
            },
        )
        return buf.getvalue(), "image/tiff"
    if path == "/agreement":
        return state.evidence.step(state, i, req["inputs"]), "application/json"
    if path == "/spots":
        issues = []
        for k, labels in sorted(state.masks.items()):
            if req.get("skipSpots"):
                break
            for item in candidates(
                state.static.corrected(state.stack[k]), labels, **req["settings"]
            ):
                if state.static.near(item):
                    continue
                issues.append({**item, "index": k, "kind": "Small signal"})
        result = {"issues": issues}
    elif path == "/temporal":
        result = state.temporal(
            req["settings"],
            req.get("auto") is True,
            req.get("spots"),
            req.get("protected", ()),
            req.get("cross", True),
        )
    if path in ("/spots", "/temporal"):
        if "inputs" in req:
            state.evidence.activate(state, req["inputs"], req.get("missing", False))
            if state.evidence.active:
                state.evidence.review(state, result["issues"])
            result["evidence"] = state.evidence.info(state)
        return result, "application/json"
    if path == "/propagation":
        return propagation.handle(state, i, req), "application/json"
    if path == "/edit":
        return state.edit(i, req)
    if path == "/mask-info":
        x, y = req["point"]
        labels = state.masks.get(i)
        if labels is None or not (
            0 <= x < labels.shape[1] and 0 <= y < labels.shape[0]
        ):
            raise ValueError("Choose a segmented frame and click inside the image.")
        key = int(labels[y, x])
        cell = objects(labels).get(key)
        return {"id": key, "box": cell.box if cell else None}, "application/json"
    if path == "/view":
        return render_view(state, i, req)
    if path == "/movie":
        return render_movie(state, req), "video/mp4"
    if path == "/segment":
        return state.segment(i, req["settings"]), "application/json"
    if path == "/export":
        return state.export(
            i,
            req["full"],
            req.get("original", False),
            req.get("signal"),
            req.get("flipH") is True,
            req.get("flipV") is True,
        ), "image/tiff"
    raise ValueError("Unknown action.")


def render_view(state, i, req):
    labels = state.masks.get(i)
    if req["mode"] == "Annotation":
        stack = (
            state.secondary
            if req.get("aux") and state.secondary is not None
            else state.stack
        )
        return preview(
            stack[i], labels, "Annotation", req.get("colors", {})
        ), "image/png"
    if req["mode"] in ("Confidence", "Disagreement", "Missing", "Hollows"):
        return state.evidence.overlay(state, i, req["mode"], preview), "image/png"
    if req.get("comparison") in ("difference", "blend"):
        name = req["comparison"]
        image = state.evidence.image(state, i, name)
        predicted = state.evidence.predictions[name].get(i)
        return preview(
            image,
            predicted,
            req["mode"] if req["mode"] in ("Masks", "Outline") else "Original",
        ), "image/png"
    if req.get("mode") == "Quality":
        stack = state.stack
        if req.get("raw") and state.linked_raw is not None:
            stack = state.linked_raw
        elif req.get("aux") and state.secondary is not None:
            stack = state.secondary
        return preview(stack[i], labels, "Quality", req.get("colors", {})), "image/png"
    if req.get("raw") and state.linked_raw is not None:
        return preview(state.linked_raw[i], labels, req["mode"]), "image/png"
    if req.get("aux") and state.secondary is not None:
        return preview(
            state.secondary[i],
            labels,
            "Outline" if req["mode"] == "Outline" else "Original",
        ), "image/png"
    if req["mode"] == "Static":
        return preview(state.stack[i], state.static.mask, "Static"), "image/png"
    if req["mode"] == "Corrected":
        return preview(
            state.static.corrected(state.stack[i]), None, "Original"
        ), "image/png"
    if req["mode"] == "Signal" and labels is not None:
        labels, _ = signal_mask(
            state.stack[i], labels, excluded=state.static.excluded, **req["signal"]
        )
        return preview(state.stack[i], labels, "Masks"), "image/png"
    if req["mode"] == "Before edits":
        labels = state.history.original.get(i, labels)
        return preview(state.stack[i], labels, "Outline"), "image/png"
    return preview(state.stack[i], labels, req["mode"]), "image/png"


def render_movie(state, req):
    """Use the same full-resolution view as the editor, in acquisition order."""
    import subprocess
    import sys
    import tempfile

    if __package__:
        from .video_export import find_ffmpeg
    else:
        from video_export import find_ffmpeg

    encoder = find_ffmpeg()
    if not encoder:
        raise ValueError("FFmpeg is required for MP4 export.")
    fps = req["fps"]
    if fps not in (1, 2, 4, 8):
        raise ValueError("Choose a playback rate of 1, 2, 4 or 8 fps.")
    filters = []
    if req.get("flipH"):
        filters.append("hflip")
    if req.get("flipV"):
        filters.append("vflip")
    filters.append("pad=ceil(iw/2)*2:ceil(ih/2)*2")
    with tempfile.TemporaryDirectory(prefix="qcl-masks-") as folder:
        target = Path(folder) / "stack.mp4"
        for i in range(len(state.stack)):
            view = req
            if req["mode"] == "Quality":
                view = {**req, "colors": req["frameColors"][i]}
            png, _ = render_view(state, i, view)
            (Path(folder) / f"{i:06d}.png").write_bytes(png)
        result = subprocess.run(
            [
                encoder,
                "-loglevel",
                "error",
                "-framerate",
                str(fps),
                "-i",
                str(Path(folder) / "%06d.png"),
                "-vf",
                ",".join(filters),
                "-c:v",
                "libx264",
                "-crf",
                "14",
                "-pix_fmt",
                "yuv420p",
                str(target),
            ],
            capture_output=True,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        if result.returncode:
            raise ValueError(
                "Video encoding failed. "
                + result.stderr.decode(errors="replace")[-500:]
            )
        return target.read_bytes()


def workbench_running(port):
    connection = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("GET", "/editor-version")
        response = connection.getresponse()
        return response.status == 200 and response.read(1024) == b'{"version": 2}'
    except (HTTPException, OSError):
        return False
    finally:
        connection.close()


def launch(port, no_browser):
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE:
            raise
        if not workbench_running(port):
            raise SystemExit(
                f"Port {port} is busy. Run again with --port 0 to use a free port."
            ) from None
        url = f"http://127.0.0.1:{port}/"
        print(f"Segmentation Workbench is already running at {url}")
        print("Keep using the original tab for unsaved masks.")
        if not no_browser:
            webbrowser.open(url, new=2)
        return

    with server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(url, flush=True)
        if not no_browser:
            webbrowser.open(url)
        server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8771)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    launch(args.port, args.no_browser)
