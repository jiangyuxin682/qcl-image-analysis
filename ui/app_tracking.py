"""Independent local Cellpose-SAM workbench for grayscale time series."""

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
    from .mask_editor import History, count_masks, propose
    from .temporal import Options, consistent_parts, scan
else:
    from mask_editor import History, count_masks, propose
    from temporal import Options, consistent_parts, scan

UI = Path(__file__).parent
FILES = {
    "/": (UI / "static_tracking/index.html", "text/html; charset=utf-8"),
    "/app.js": (UI / "static_tracking/app.js", "text/javascript"),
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


def preview(frame, labels, mode):
    low, high = np.percentile(frame, [1, 99])
    if high <= low:
        low, high = float(frame.min()), float(frame.max())
    gray = np.clip((frame.astype(float) - low) / (high - low or 1), 0, 1)
    rgb = np.repeat((gray * 255).astype("uint8")[..., None], 3, axis=2)
    if labels is not None and mode == "Outline":
        edges = maximum_filter(labels, 3) != minimum_filter(labels, 3)
        rgb[edges & (labels > 0)] = (42, 255, 198)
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

    def load(self, data, *, z_as_time=False):
        self.stack = read_stack(data, z_as_time=z_as_time)
        self.token = uuid.uuid4().hex
        self.masks = {}
        self.history = History()
        self.settings = None
        return {
            "token": self.token,
            "shape": self.stack.shape,
            "dtype": str(self.stack.dtype),
        }

    def import_masks(self, data, *, z_as_time=False):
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
        self.masks = dict(enumerate(labels))
        self.history = History()
        self.settings = {"source": "imported"}
        return {"counts": counts}

    def edit(self, i, req):
        if i not in self.masks:
            raise ValueError("Segment this frame or import masks first.")
        labels = self.masks[i]
        action = req["action"]
        candidate = None
        if action not in ("reset", "undo", "redo"):
            candidate = propose(labels, self.stack[i], action, req["points"])
            if req.get("preview"):
                return preview(self.stack[i], candidate, "Masks"), "image/png"
        result = self.history.change(i, labels, action, candidate)
        self.masks[i] = result
        return {
            "count": count_masks(result),
            "undo": bool(self.history.undo[i]),
            "redo": bool(self.history.redo[i]),
            "changed": result is not self.history.original[i],
        }, "application/json"

    def temporal(self, settings, auto=False):
        if len(self.stack) < 2 or len(self.masks) != len(self.stack):
            raise ValueError("Load masks for every frame of a time series first.")
        opt = Options(**settings)
        snapshot = [self.masks[i] for i in range(len(self.stack))]
        issues = scan(snapshot, opt)
        updates = {}
        planned = {}
        for issue in issues:
            if not issue["points"]:
                continue
            i = issue["index"]
            labels = planned.get(i, snapshot[i])
            if (
                i in self.history.original
                and self.history.original[i] is not snapshot[i]
            ):
                issue["strong"] = False
            try:
                candidate = propose(labels, self.stack[i], "temporal", issue["points"])
            except (ValueError, OverflowError):
                issue.update(points=[], strong=False)
                continue
            ids = [int(candidate[y, x]) for x, y in issue["points"]]
            areas = [int(np.count_nonzero(candidate == id_)) for id_ in ids]
            issue["areas"] = areas
            if min(areas) < max(5, sum(areas) * 0.15):
                issue["strong"] = False
            if issue["strong"]:
                issue["strong"] = consistent_parts(
                    candidate, ids, [snapshot[i - 1], snapshot[i + 1]]
                )
            if auto and issue["strong"]:
                planned[i] = candidate
                issue["applied"] = True
        # All proposals use a frozen reference stack. Commit once per changed frame.
        for i, candidate in planned.items():
            self.masks[i] = self.history.change(i, snapshot[i], "temporal", candidate)
            updates[i] = {
                "count": count_masks(candidate),
                "undo": True,
                "redo": False,
                "changed": True,
            }
        return {"issues": issues, "updates": updates}

    def segment(self, i, settings):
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
        if self.model_key != (name, device):
            from cellpose import models

            self.model = None
            self.model_key = None
            self.model = models.CellposeModel(
                gpu=device == "auto", pretrained_model=name
            )
            self.model_key = (name, device)
        frame = self.stack[i].astype(np.float32)
        if settings["invert"]:
            frame = -frame
        labels, *_ = self.model.eval(frame, normalize=True, do_3D=False, **params)
        if labels.shape != frame.shape:
            raise ValueError("Cellpose returned an unexpected mask size.")
        if self.settings != settings:
            self.masks.clear()
            self.history = History()
            self.settings = settings
        self.history.forget(i)
        self.masks[i] = labels
        return {
            "count": int(np.count_nonzero(np.unique(labels))),
            "device": str(self.model.device),
            "done": len(self.masks),
        }

    def export(self, i, full, original=False):
        indices = range(len(self.stack)) if full else [i]
        if any(k not in self.masks for k in indices):
            raise ValueError("Segment the requested frames first.")
        masks = self.masks.copy()
        if original:
            masks.update(self.history.original)
        dtype = "uint16" if max(masks[k].max() for k in indices) <= 65535 else "uint32"
        buf = io.BytesIO()
        tifffile.imwrite(
            buf,
            np.stack([masks[k] for k in indices]).astype(dtype),
            photometric="minisblack",
            metadata={
                "axes": "TYX",
                "settings": self.settings,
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
        if self.path in ("/masks", "/masks-z-as-time"):
            if not state.token or self.headers.get("X-Stack") != state.token:
                raise ValueError("Stack replaced. Reload your source TIFF first.")
            try:
                result = state.import_masks(
                    body, z_as_time=self.path == "/masks-z-as-time"
                )
            except ZAxisConfirmation as exc:
                result = {"confirmZ": str(exc)}
            return result, "application/json"
        req = json.loads(body)
        if not state.token or req["token"] != state.token:
            raise ValueError("Stack replaced in another tab. Reload the TIFF.")
        i = int(req["index"])
        if not 0 <= i < len(state.stack):
            raise ValueError("Invalid frame.")
        if self.path == "/temporal":
            return state.temporal(
                req["settings"], req.get("auto") is True
            ), "application/json"
        if self.path == "/edit":
            return state.edit(i, req)
        if self.path == "/view":
            return preview(state.stack[i], state.masks.get(i), req["mode"]), "image/png"
        if self.path == "/segment":
            return state.segment(i, req["settings"]), "application/json"
        if self.path == "/export":
            return state.export(
                i, req["full"], req.get("original", False)
            ), "image/tiff"
        raise ValueError("Unknown action.")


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
