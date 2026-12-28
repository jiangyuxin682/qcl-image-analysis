"""Local, persistent Cellpose inference for Section 6. No tracking state or files."""
import atexit
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import numpy as np


def _worker():
    # Keep library logging out of the binary protocol.
    output = sys.stdout.buffer
    sys.stdout = sys.stderr
    source = sys.stdin.buffer
    model = key = None
    for line in source:
        try:
            request = json.loads(line)
            if "model" in request:
                requested = request["model"], request["device"]
                if key != requested:
                    from cellpose import models
                    model = key = None
                    model = models.CellposeModel(gpu=requested[1] == "auto",
                                                 pretrained_model=requested[0])
                    key = requested
                output.write(b'{}\n')
            else:
                shape = request["shape"]
                frame = np.frombuffer(source.read(4 * int(np.prod(shape))), dtype="<f4")
                labels, *_ = model.eval(frame.reshape(shape).copy(), normalize=True,
                                        do_3D=False, **request["params"])
                if list(labels.shape) != shape:
                    raise ValueError("Unexpected Cellpose mask dimensions.")
                output.write(b'{}\n' + labels.astype("<i4", copy=False).tobytes())
        except Exception as exc:  # noqa: BLE001 - relay model errors across the process boundary
            output.write((json.dumps({"error": str(exc)}) + "\n").encode())
        output.flush()


class CellposeRunner:
    """Serialize access to a single model across datasets, using the tracking venv."""
    def __init__(self):
        self.lock = threading.Lock()
        self.process = None

    def close(self):
        process, self.process = self.process, None
        if process is not None:
            try:
                process.stdin.close()
            except BrokenPipeError:
                pass
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait()
            process.stdout.close()

    def _request(self, header, data=b""):
        self.process.stdin.write(json.dumps(header).encode() + b"\n" + data)
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        if not line:
            raise EOFError
        response = json.loads(line)
        if "error" in response:
            raise ValueError(f"Cellpose-SAM: {response['error']}. Check the tracking environment "
                             "or choose Robust automatic or a manual ROI.")

    def segment(self, frame, settings, ready):
        with self.lock:
            if self.process is None or self.process.poll() is not None:
                root = Path(__file__).resolve().parents[1]
                venv = root / ".venv-tracking" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
                python = os.environ.get("QCL_CELLPOSE_PYTHON") or (venv if venv.exists() else sys.executable)
                if getattr(sys, "frozen", False) and python == sys.executable:
                    raise ValueError("Cellpose needs a tracking Python environment. Choose Robust automatic or a manual ROI.")
                self.process = subprocess.Popen([python, "-I", "-u", __file__],
                                                stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            try:
                self._request({k: settings[k] for k in ("model", "device")})
                ready()
                params = {k: settings[k] for k in ("diameter", "min_size", "flow_threshold",
                                                    "cellprob_threshold")}
                params["diameter"] = params["diameter"] or None
                self._request({"shape": frame.shape, "params": params}, frame.astype("<f4", copy=False).tobytes())
                data = self.process.stdout.read(frame.size * 4)
                if len(data) != frame.size * 4:
                    raise EOFError
                return np.frombuffer(data, dtype="<i4").reshape(frame.shape)
            except (EOFError, BrokenPipeError, json.JSONDecodeError) as exc:
                self.close()
                raise ValueError("Cellpose stopped unexpectedly. Check the tracking environment or try CPU.") from exc


if __name__ == "__main__":
    _worker()
else:
    runner = CellposeRunner()
    atexit.register(runner.close)
