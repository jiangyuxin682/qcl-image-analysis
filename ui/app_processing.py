"""Local QCL processing interface combining the existing app and notebook 06.

Run ``python ui/app_processing.py`` from the repository (default port 8766).
Filename discovery precedes explicit center/reference-band assignment. The
union of selected bands is processed independently for each selected pattern:
optional gold normalization -> shared on-MS crop -> Fourier -> rolling-ball field
-> per-image analyte-free reference -> absorbance -> pixelwise baseline -> CNR.

All operations run locally. Mutations commit complete results under a lock and
invalidate dependent stages. Raw files are never changed. This module reuses
the scientific functions exercised by notebooks 04-06 and the original image
renderer, while serving an independent frontend from static_processing.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import math
import os
import re
import sys
import tempfile
import threading
import time
import uuid
import webbrowser
import zipfile
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault(
    "MPLCONFIGDIR", str(Path(tempfile.gettempdir()) / "qcl-processing-mpl")
)

import numpy as np
import pandas as pd
from scipy.ndimage import maximum_filter
from scipy.signal import savgol_filter

from qcl_analysis.absorbance import calculate_absorbance
from qcl_analysis.adaptive import (
    ADAPTIVE_KEYS,
    BandAnalysis,
    filter_options,
    recommend,
)
from qcl_analysis.baseline import correct_absorbance_baselines
from qcl_analysis.boundary import safe_margins
from qcl_analysis.cnr import compare_stage_cnr
from qcl_analysis.cropping import crop_image
from qcl_analysis.drift import gold_drift_rois
from qcl_analysis.flat_field import FlatFieldResult, configured_flat_field
from qcl_analysis.fourier import (
    ADAPTIVE_MODES,
    ADAPTIVE_PAD,
    BUTTERWORTH_CUTOFF,
    BUTTERWORTH_ORDER,
    FourierFilterResult,
    apply_adaptive_filter,
    apply_fourier_combined_filter,
    apply_fourier_lowpass_filter,
    apply_fourier_notch_filter,
    apply_notch_bank,
    fourier_spectrum,
)
from qcl_analysis.gold import (
    DEFAULT_GOLD_INSET,
    GoldROI,
    detect_gold,
    gold_plan,
    gold_reference,
    sides,
    summarize_gold,
)
from qcl_analysis.injection import validate_injection
from qcl_analysis.io import load_qcl_csv
from qcl_analysis.qc import add_frame_quality_flags, add_reference_quality_flags
from qcl_analysis.reference import (
    cell_geometry,
    cell_overlay,
    cellpose_geometry,
    cellpose_input,
    instance_coverage,
    reference_statistic,
    robust_reference,
    temporal_qc,
)
from qcl_analysis.reflectance import get_brightest_pixel_indices
from qcl_analysis.roi import ROI
from qcl_analysis.spatial import band_settings, inspect_spectra
from qcl_analysis.spatial import diagnostics as spatial_diagnostics
from ui.app import render_data_png
from ui.colormaps import display_colormap
from ui.reference_cellpose import runner as cellpose_runner
from ui.reproduction import (
    AUXILIARY,
    MAX_UPLOAD,
    coordinates,
    export_options,
    reproduce,
    resolved_parameters,
    result_arrays,
    result_filename,
    write_project,
)
from ui.uploads import (
    choose_local_folder,
    copy_upload,
    raw_upload,
    streamed_raw_upload,
    zip_filename,
)
from ui.video_export import encode_video
from ui.segmentation import Segmentation


def display_limits(limits, payload):
    """Zero anchoring changes only the renderer, never analytical clipping."""
    if payload.get("colorbar_zero") in (True, "true", "1"):
        return (0.0, max(float(limits[1]), 1e-12))
    return limits


def render_processing_png(array, payload, *, limits=None, low=0, high=100):
    if "display_min" in payload or "display_max" in payload:
        if "display_min" not in payload or "display_max" not in payload:
            raise ValueError("Provide both colorbar minimum and maximum.")
        limits = (float(payload["display_min"]), float(payload["display_max"]))
        if not all(np.isfinite(limits)) or limits[0] >= limits[1]:
            raise ValueError("Colorbar limits must be finite and minimum must be less than maximum.")
        # Explicit shared limits take precedence over per-image zero anchoring.
        png, _, _ = render_data_png(array, limits=limits,
                                    cmap=display_colormap(payload.get("cmap", "inferno")))
        return png, *limits
    if limits is None:
        finite = array[np.isfinite(array)]
        limits = tuple(np.percentile(finite, [low, high])) if finite.size else (0.0, 1.0)
    return render_data_png(array, limits=display_limits(limits, payload),
                           cmap=display_colormap(payload.get("cmap", "inferno")))

STATIC = Path(__file__).with_name("static_processing")
FILE_RE = re.compile(r"^lineScan_(\d+)_0invcm\.csv$", re.IGNORECASE)
STAGES = ("raw", "reflectance", "fourier", "rolling", "absorbance", "baseline")


def clean_json(value):
    """Convert NumPy/path values and undefined statistics to strict JSON."""
    if isinstance(value, dict):
        return {str(k): clean_json(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [clean_json(v) for v in value]
    if isinstance(value, np.ndarray):
        return clean_json(value.tolist())
    if isinstance(value, np.generic):
        return clean_json(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, Path):
        return str(value)
    return value


def integer(value, name):
    """Reject fractional coordinates/bands rather than truncating silently."""
    if isinstance(value, bool):
        raise TypeError(f"{name} must be an integer.")
    number = float(value)
    if not np.isfinite(number) or not number.is_integer():
        raise ValueError(f"{name} must be an integer.")
    return int(number)


def roi_from(payload):
    return ROI(
        **{k: integer(payload[k], k) for k in ("x_min", "x_max", "y_min", "y_max")}
    )


def select_cell_free_pixels(image, method, count, search_roi=None):
    """Return stable (y, x) coordinates for extreme positive finite pixels."""
    if method not in {"brightest", "darkest"}:
        raise ValueError("Analyte-free pixel method must be brightest or darkest.")
    count = integer(count, "Analyte-free pixel count")
    if count < 1:
        raise ValueError("Analyte-free pixel count must be at least 1.")
    image = np.asarray(image, dtype=float)
    eligible = np.isfinite(image) & (image > 0)
    if search_roi is not None:
        crop_image(image, search_roi, copy=False)
        inside = np.zeros(image.shape, dtype=bool)
        inside[search_roi.as_slices()] = True
        eligible &= inside
    valid_flat = np.flatnonzero(eligible.ravel())
    if count > valid_flat.size:
        raise ValueError(
            f"Analyte-free pixel count ({count}) exceeds the number of positive finite pixels ({valid_flat.size})."
        )
    values = image.ravel()[valid_flat]
    order = np.argsort(-values if method == "brightest" else values, kind="stable")
    selected = valid_flat[order[:count]]
    return np.column_stack(np.unravel_index(selected, image.shape)).astype(int)


def discover_files(path):
    """Discover spectral filenames in a pattern folder or a stacks directory.

    A CSV path selects its sibling spectral files. A directory containing a
    stacks child is also accepted. Only the documented lineScan name is parsed;
    metadata CSVs are ignored. Duplicate (pattern, band) pairs are errors.
    """
    path = str(path).strip()
    while len(path) >= 2 and path[0] == path[-1] and path[0] in "\"'":
        path = path[1:-1].strip()
    if not path:
        raise ValueError("Choose a data path.")
    source = Path(path).expanduser().resolve()
    if source.is_file():
        if not FILE_RE.fullmatch(source.name):
            raise ValueError(
                "Choose a lineScan_<wavenumber>_0invcm.csv file or its folder."
            )
        source = source.parent
    if not source.is_dir():
        raise ValueError(f"Directory not found: {source}")
    if (source / "stacks").is_dir():
        source = source / "stacks"
    folders = (
        [source]
        if any(FILE_RE.fullmatch(p.name) for p in source.iterdir() if p.is_file())
        else [
            p
            for p in source.iterdir()
            if p.is_dir() and re.fullmatch(r"pattern\d+", p.name)
        ]
    )
    records = []
    for folder in folders:
        match = re.fullmatch(r"pattern(\d+)", folder.name)
        frame = int(match[1]) if match else 0
        for file in folder.iterdir():
            name = FILE_RE.fullmatch(file.name)
            if file.is_file() and name:
                wn = int(name[1])
                if wn <= 0:
                    raise ValueError("Filename wavenumbers must be positive.")
                stat = file.stat()
                timestamp = getattr(
                    stat,
                    "st_birthtime",
                    stat.st_ctime if os.name == "nt" else stat.st_mtime,
                )
                records.append(
                    {
                        "pattern": folder.name,
                        "frame": frame,
                        "wavenumber": wn,
                        "path": file,
                        "created_timestamp": timestamp,
                        "timestamp_source": "creation_time"
                        if hasattr(stat, "st_birthtime") or os.name == "nt"
                        else "modified_time_fallback",
                    }
                )
    if not records:
        raise ValueError("No lineScan_<wavenumber>_0invcm.csv images were found.")
    dataset = (
        pd.DataFrame(records)
        .sort_values(["frame", "wavenumber"])
        .reset_index(drop=True)
    )
    if dataset.duplicated(["pattern", "wavenumber"]).any():
        raise ValueError("Duplicate pattern/wavenumber files found.")
    return source, dataset


class ProcessingState:
    """Own one local session with shared spatial ROIs across patterns and bands."""

    def __init__(self):
        self.lock = threading.RLock()
        self.progress_lock = threading.Lock()
        self.cancel_event = threading.Event()
        self.progress = {"status": "idle", "completed": 0, "total": 0}
        self.last_video = None
        self.segmentation = Segmentation()
        self._uploaded_inputs = None
        self._reproduction_inputs = None
        self.import_name = None
        self.spectrum_project = None
        self.dataset = None
        self.path = None
        self.version = 0
        self.stage = "empty"
        self.reset_analysis()

    def reset_analysis(self):
        self._applied_configuration = None
        self.mapping = {}
        self.baseline_enabled = {}
        self.patterns = []
        self.bands = []
        self.raw = {}
        self.ref = {}
        self.has_gold = None
        self.gold_pixels = {}
        self.gold_config = {}
        self.gold_positions = {}
        self.gold_stats = {}
        self.n_pixels = 0
        self.qc_settings = {}
        self.cnr_scale_policy = "per_image"
        self.qc = pd.DataFrame()
        self.on_roi = None
        self.on_rois = {}
        self.drift = {}
        self.crops = {}
        self.clear_processed()

    def clear_processed(self):
        self._band_analysis = {}
        self._real_margins = {}
        self.ff = {}
        self.flat = {}
        self.parameters = {}
        self.clear_absorbance()

    def clear_absorbance(self):
        self._cellpose_cache = {}
        self._cellpose_config = None
        self.reproduction_report = None
        self.r0_roi = None
        self.r0_selection = {"method": "roi"}
        self.r0_pixels = {}
        self.r0_masks = {}
        self.absorbance = {}
        self.baselines = {}
        self.r0_records = []
        self.cnr_records = []
        self.cnr_rois = None

    def require(self, stage):
        order = [
            "empty",
            "discovered",
            "configured",
            "referenced",
            "cropped",
            "processed",
            "absorbed",
            "complete",
        ]
        if order.index(self.stage) < order.index(stage):
            raise ValueError(f"Complete the {stage} step first.")

    def status(self):
        return {
            "stage": self.stage,
            "version": self.version,
            "patterns": self.patterns,
            "bands": self.bands,
            "mapping": self.mapping,
            "baseline_enabled": self.baseline_enabled,
            "has_gold": self.has_gold,
            "processing_basis": "reflectance" if self.has_gold else "raw_intensity",
            "on_roi": asdict(self.on_roi) if self.on_roi else None,
            "r0_roi": asdict(self.r0_roi) if self.r0_roi else None,
            "r0_selection": self.r0_selection,
        }

    def discover(self, payload):
        path, dataset = discover_files(payload["path"])
        self.spectrum_project = None
        self.reset_analysis()
        self.path, self.dataset = path, dataset
        self.stage = "discovered"
        self.version += 1
        return self.discovery_state()

    def discovery_state(self):
        dataset = self.dataset
        return {**self.status(), "path": str(self.path), "name": self.import_name,
                "files": len(dataset),
                "wavenumbers": sorted(int(v) for v in dataset.wavenumber.unique()),
                "availability": [{"pattern": p, "wavenumbers": sorted(int(x) for x in g.wavenumber)}
                                 for p, g in dataset.groupby("pattern", sort=False)]}

    def raw_inspection(self, payload):
        """Read full-image raw spectra before selecting processing bands or ROIs."""
        self.require("discovered")
        pattern = payload["pattern"]
        rows = self.dataset[self.dataset.pattern == pattern].sort_values("wavenumber")
        if rows.empty:
            raise ValueError("Choose a discovered pattern.")
        wn = integer(payload["wavenumber"], "Preview wavenumber")
        selected = rows[rows.wavenumber == wn]
        if selected.empty:
            raise ValueError("Choose a wavenumber available in this pattern.")
        image = load_qcl_csv(selected.iloc[0].path)
        height, width = image.shape
        common = {"pattern": pattern, "wavenumber": wn, "width": width,
                  "height": height, "version": self.version}
        if payload.get("mode") == "image":
            png, lo, hi = render_processing_png(image, payload)
            return {**common, "png": base64.b64encode(png).decode(), "vmin": lo, "vmax": hi}
        x, y = integer(payload["x"], "Pixel x"), integer(payload["y"], "Pixel y")
        if not (0 <= x < width and 0 <= y < height):
            raise ValueError("Pixel coordinates must be inside the full image.")
        points = []
        for row in rows.itertuples(index=False):
            array = image if row.wavenumber == wn else load_qcl_csv(row.path)
            if array.shape != image.shape:
                raise ValueError(f"Image shape differs at {row.wavenumber} cm^-1; a shared pixel spectrum requires matching image shapes.")
            points.append({"wavenumber": int(row.wavenumber), "raw_signal": float(array[y, x])})
        return {**common, "x": x, "y": y, "points": points,
                "missing_wavenumbers": sorted(set(int(v) for v in self.dataset.wavenumber) - set(int(v) for v in rows.wavenumber))}

    def save_spectrum(self, payload):
        from ui.spectrum_project import save_spectrum
        return save_spectrum(self, payload)

    def raw_roi_spectrum(self, payload):
        """Average two full-image ROIs across all measured bands of a pattern."""
        self.require("discovered")
        pattern = payload["pattern"]
        rows = self.dataset[self.dataset.pattern == pattern].sort_values("wavenumber")
        if rows.empty:
            raise ValueError("Choose a discovered pattern.")
        wn = integer(payload["wavenumber"], "Preview wavenumber")
        if wn not in set(rows.wavenumber):
            raise ValueError("Choose a wavenumber available in this pattern.")
        rois = {name: roi_from(payload[name]) for name in ("analyte_roi", "background_roi")}
        points, shape = [], None
        for row in rows.itertuples(index=False):
            image = load_qcl_csv(row.path)
            if shape is not None and image.shape != shape:
                raise ValueError(f"Image shape differs at {row.wavenumber} cm^-1; shared ROIs require matching image shapes.")
            shape = image.shape
            means = []
            for roi in rois.values():
                values = crop_image(image, roi, copy=False)
                means.append(float(np.mean(values)) if np.isfinite(values).all() else None)
            signal, background = means
            valid = all(v is not None and np.isfinite(v) and v > 0 for v in means)
            ratio = signal / background if valid else None
            valid = valid and np.isfinite(ratio) and ratio > 0
            points.append({"wavenumber": int(row.wavenumber), "I": signal,
                           "I_bg": background, "ratio": ratio if valid else None,
                           "absorbance": float(-np.log10(ratio)) if valid else None,
                           "status": "valid" if valid else "Non-finite or non-positive ROI mean / ratio"})
        return {"pattern": pattern, "wavenumber": wn,
                **{name: asdict(roi) for name, roi in rois.items()},
                "analyte_pixels": (rois["analyte_roi"].x_max-rois["analyte_roi"].x_min)*(rois["analyte_roi"].y_max-rois["analyte_roi"].y_min),
                "background_pixels": (rois["background_roi"].x_max-rois["background_roi"].x_min)*(rois["background_roi"].y_max-rois["background_roi"].y_min),
                "points": points,
                "missing_wavenumbers": sorted(set(int(v) for v in self.dataset.wavenumber)-set(int(v) for v in rows.wavenumber))}

    def smooth_roi_spectrum(self, payload):
        """Smooth a uniformly sampled absorbance spectrum without altering raw data."""
        window = integer(payload["window"], "SG window")
        order = integer(payload["order"], "SG polynomial order")
        x = np.asarray(payload["wavenumbers"], dtype=float)
        y = np.asarray(payload["absorbance"], dtype=float)
        if x.ndim != 1 or y.ndim != 1 or x.size != y.size:
            raise ValueError("SG requires matching one-dimensional wavenumbers and absorbance.")
        if window < 3 or window % 2 != 1 or window > y.size:
            raise ValueError("SG window must be odd, at least 3, and no larger than the measured band count.")
        if order < 0 or order >= window:
            raise ValueError("SG polynomial order must be non-negative and smaller than the window.")
        if not np.isfinite(x).all() or not np.isfinite(y).all():
            raise ValueError("SG requires finite absorbance at every band; invalid bands cannot be smoothed.")
        spacing = np.diff(x)
        if not (spacing > 0).all() or not np.allclose(spacing, spacing[0], rtol=1e-7, atol=1e-9):
            raise ValueError("SG requires evenly spaced measured wavenumbers; missing or uneven bands are not interpolated.")
        return {"window": window, "order": order,
                "absorbance_sg": savgol_filter(y, window, order, mode="interp").tolist()}

    def filter_roi_spectrum(self, payload):
        """Apply optional reflected-padding Fourier filtering, followed by optional SG."""
        x = np.asarray(payload["wavenumbers"], dtype=float)
        y = np.asarray(payload["absorbance"], dtype=float)
        fourier = bool(payload.get("fourier_enabled", False))
        sg = bool(payload.get("sg_enabled", False))
        if x.ndim != 1 or y.ndim != 1 or x.size != y.size or y.size < 3:
            raise ValueError("Filtering requires at least three matching spectral samples.")
        if not np.isfinite(x).all() or not np.isfinite(y).all():
            raise ValueError("Filtering requires finite absorbance at every band.")
        spacing = np.diff(x)
        if not (spacing > 0).all() or not np.allclose(spacing, spacing[0], rtol=1e-7, atol=1e-9):
            raise ValueError("Filtering requires evenly spaced measured wavenumbers; missing bands are not interpolated.")
        output = y.copy()
        result = {"fourier_enabled": fourier, "sg_enabled": sg}
        if fourier:
            mode = payload.get("fourier_mode", "lowpass")
            if mode not in {"lowpass", "notch", "combined"}:
                raise ValueError("Choose lowpass, notch, or combined Fourier filtering.")
            cutoff, centers, width, rejected = None, [], None, []
            if mode in {"lowpass", "combined"}:
                cutoff = float(payload.get("cutoff", 0.1))
                if not np.isfinite(cutoff) or not 0 < cutoff <= 0.5:
                    raise ValueError("Fourier cutoff must be greater than 0 and at most 0.5 cycles/band.")
                rejected.append([cutoff, 0.5])
            if mode in {"notch", "combined"}:
                centers = np.asarray(payload.get("notch_centers", []), dtype=float)
                width = float(payload.get("notch_width", 0.02))
                if centers.ndim != 1 or not centers.size or not np.isfinite(centers).all() or not ((centers > 0) & (centers <= 0.5)).all():
                    raise ValueError("Enter at least one notch frequency greater than 0 and at most 0.5 cycles/band.")
                if not np.isfinite(width) or not 0 < width <= 1:
                    raise ValueError("Notch full width must be greater than 0 and at most 1 cycle/band.")
                centers = sorted(set(centers.tolist()))
                rejected.extend([[max(0., c-width/2), min(0.5, c+width/2)] for c in centers])
            pad = y.size - 1
            padded = np.pad(y, pad, mode="reflect")
            coefficients = np.fft.rfft(padded)
            frequency = np.fft.rfftfreq(padded.size)
            mask = np.ones(frequency.shape, dtype=bool)
            if cutoff is not None:
                mask &= frequency <= cutoff
            for center in centers:
                mask &= ~((np.abs(frequency-center) <= width/2) & (frequency > 0))
            filtered = coefficients * mask
            output = np.fft.irfft(filtered, n=padded.size)[pad:pad+y.size]
            amplitude = np.abs(coefficients) / padded.size
            result.update({"cutoff": cutoff, "padding": pad, "fourier_mode": mode,
                           "notch_centers": centers, "notch_width": width,
                           "rejected_ranges": rejected,
                           "removed_bins": int(np.count_nonzero(~mask)),
                           "absorbance_fourier": output.tolist(),
                           "fourier_removed": (y-output).tolist(),
                           "frequency": frequency.tolist(),
                           "fft_before": amplitude.tolist(),
                           "fft_after": (amplitude*mask).tolist(),
                           "fft_removed": (amplitude*(~mask)).tolist(),
                           "mask": mask.astype(int).tolist()})
        if sg:
            smoothed = self.smooth_roi_spectrum({**payload, "absorbance": output.tolist()})
            result.update(smoothed)
            output = np.asarray(smoothed["absorbance_sg"])
        result["absorbance_filtered"] = output.tolist()
        return result

    def configure(self, payload):
        self.require("discovered")
        mapping = {}
        baseline_enabled = {}
        flags = payload.get("baseline_enabled", {})
        if not isinstance(flags, dict):
            raise ValueError("baseline_enabled must map centers to booleans.")
        available = set(self.dataset.wavenumber)
        for center, refs in payload.get("mapping", {}).items():
            center = integer(center, "Center")
            enabled = flags.get(str(center), flags.get(center, True))
            if not isinstance(enabled, bool):
                raise ValueError("Baseline correction choices must be booleans.")
            baseline_enabled[center] = enabled
            refs = [integer(v, "Reference") for v in refs] if enabled else []
            if center not in available or not set(refs) <= available:
                raise ValueError(
                    "Every center and reference must be an identified filename wavenumber."
                )
            if enabled and (len(refs) < 2 or len(refs) != len(set(refs)) or center in refs):
                raise ValueError(
                    f"Center {center} needs at least two distinct references, excluding itself."
                )
            if enabled and not min(refs) < center < max(refs):
                raise ValueError(
                    f"References must bracket center {center}; extrapolation is disabled."
                )
            mapping[center] = sorted(refs)
        if not mapping:
            raise ValueError(
                "Select at least one center wavenumber."
            )
        patterns = list(dict.fromkeys(payload.get("patterns", [])))
        if not patterns or not set(patterns) <= set(self.dataset.pattern):
            raise ValueError("Select one or more discovered patterns.")
        bands = sorted(set(mapping) | {v for refs in mapping.values() for v in refs})
        selected = self.dataset[
            self.dataset.pattern.isin(patterns) & self.dataset.wavenumber.isin(bands)
        ].copy()
        for pattern in patterns:
            missing = set(bands) - set(selected[selected.pattern == pattern].wavenumber)
            if missing:
                raise ValueError(
                    f"{pattern} is missing required bands: {sorted(missing)}"
                )
        raw = {}
        for row in selected.itertuples(index=False):
            image = load_qcl_csv(row.path)
            key = (row.pattern, int(row.wavenumber))
            raw[key] = image
        if len({a.shape for a in raw.values()}) != 1:
            raise ValueError(
                "All selected images must have the same spatial shape. Registration is not performed."
            )
        self.reset_analysis()
        self.mapping, self.patterns, self.bands = mapping, patterns, bands
        self.baseline_enabled = baseline_enabled
        self.raw, self.qc = raw, selected
        self.stage = "configured"
        self.version += 1
        return {
            **self.status(),
            "shape": list(next(iter(raw.values())).shape),
            "qc": selected.drop(columns="path").to_dict(orient="records"),
        }

    def _gold_config(self, payload, *, replay=False):
        options = payload.get("gold_config") or {}
        method = options.get("method", "global")
        if method == "global":
            return {
                "method": method,
                "count": integer(payload.get("n_pixels", 100), "Brightest pixels"),
            }
        if method not in ("manual", "automatic"):
            raise ValueError("Unknown gold selection method.")
        position = options.get("position", "right")
        # Only an exact replay carries the original selection and tracking metadata.
        mode = options.get("selection", "independent") if replay else "independent"
        if mode not in ("independent", "shared"):
            raise ValueError("Unknown saved gold pixel selection.")
        # Detection and X tracking use the first selected pattern and the
        # lowest involved wavenumber, including baseline bands.
        reference_pattern, band = self.patterns[0], self.bands[0]
        if replay:
            reference_pattern = options.get("reference_pattern", reference_pattern)
            band = integer(options.get("reference_band", band), "Gold reference band")
            if band not in self.bands:
                raise ValueError("Saved gold reference band is not configured.")

        def rectangles(values):
            result = {}
            for side in sides(position):
                if not values.get(side):
                    raise ValueError(f"Draw or detect the {side} gold ROI first.")
                region = values[side]
                result[side] = GoldROI(
                    **asdict(roi_from(region)), slope=float(region.get("slope", 0))
                ).record()
            return result

        overrides = options.get("overrides", {})
        if not set(overrides) <= set(self.patterns):
            raise ValueError("Unknown gold override pattern.")
        config = {
            "method": method,
            "position": position,
            "selection": mode,
            "weighting": options.get("weighting", "pooled")
            if position == "both"
            else "pooled",
            "statistic": options.get("statistic", "median"),
            "reference_band": band,
            "reference_pattern": reference_pattern,
            "tracking": options.get("tracking", "fixed") if replay else "auto",
            "max_shift": integer(options.get("max_shift", 20), "Maximum shift"),
            "margin": integer(options.get("margin", DEFAULT_GOLD_INSET), "Detection margin"),
            "rois": rectangles(options.get("rois", {})),
            "overrides": {k: rectangles(v) for k, v in overrides.items()},
        }
        if "manual_sides" in options:
            config["manual_sides"] = [
                side for side in sides(position) if side in options["manual_sides"]
            ]
        if config["statistic"] not in {
            "mean",
            "median",
            "trimmed",
            "brightest",
            "percentile",
            "mad",
        }:
            raise ValueError("Unknown gold statistic.")
        if config["margin"] < 0:
            raise ValueError("Gold detection margin must be nonnegative.")
        if config["statistic"] == "brightest":
            config["count"] = integer(payload.get("n_pixels", 100), "Brightest pixels")
        for key, default in {"trim": 10, "low": 10, "high": 90, "z": 3.5}.items():
            config[key] = float(options.get(key, default))
            if not np.isfinite(config[key]):
                raise ValueError("Gold statistics parameters must be finite.")
        return config

    def _gold_sample(self, key, config, plan, saved=None):
        image = self.raw[key]
        if config["method"] == "global":
            count = config["count"]
            if saved is None:
                yy, xx, values = get_brightest_pixel_indices(image, count)
                pixels = np.column_stack((yy, xx))
            else:
                pixels = coordinates(saved, image.shape, count)
                values = image[tuple(pixels.T)]
            return pixels, {"combined": summarize_gold(values, image.size, "mean")}
        return gold_reference(
            image,
            plan[key[0]]["rois"],
            config,
            saved=coordinates(saved, image.shape) if saved is not None else None,
        )

    def gold_preview(self, payload):
        """Non-committing detection, position checks and raw-pixel statistics."""
        self.require("configured")
        pattern = payload["pattern"]
        key = (pattern, integer(payload["wavenumber"], "Wavenumber"))
        if key not in self.raw:
            raise ValueError("Choose a configured gold preview image.")
        if payload.get("detect"):
            return {
                "rois": detect_gold(
                    self.raw[key],
                    payload["position"],
                    integer(payload.get("margin", DEFAULT_GOLD_INSET), "Detection margin"),
                )
            }
        if payload.get("committed"):
            return {
                "positions": self.gold_positions,
                "pixels": self.gold_pixels[key],
                "stats": self.gold_stats[key],
            }
        config = self._gold_config(payload)
        targets = self.patterns if payload.get("check_all") else [pattern]
        plan = (
            {} if config["method"] == "global" else gold_plan(self.raw, targets, config)
        )
        if plan.get(pattern, {}).get("error"):
            return {"positions": plan, "error": plan[pattern]["error"]}
        try:
            pixels, stats = self._gold_sample(key, config, plan)
        except ValueError as exc:
            return {"positions": plan, "error": str(exc)}
        return {"positions": plan, "pixels": pixels, "stats": stats}

    def normalize(self, payload, *, saved_pixels=None, saved_positions=None):
        """Commit only after every selected image has a valid reference."""
        self.require("configured")
        has_gold = payload.get("has_gold")
        if not isinstance(has_gold, bool):
            raise ValueError("Specify whether a gold patch reference is available.")
        selected = self.dataset[
            self.dataset.pattern.isin(self.patterns)
            & self.dataset.wavenumber.isin(self.bands)
        ].copy()
        ref, pixels, signals, stats = {}, {}, [], {}
        config = self._gold_config(payload, replay=saved_pixels is not None) if has_gold else {}
        n_pixels = config.get("count", 0)
        qc_settings, plan = {}, {}
        if has_gold:
            if config["method"] != "global":
                plan = gold_plan(
                    self.raw, self.patterns, config, committed=saved_positions
                )
                errors = [
                    f"{p}: {item['error']}"
                    for p, item in plan.items()
                    if "error" in item
                ]
                if errors:
                    raise ValueError(
                        "Review gold positions and correct manually. "
                        + " / ".join(errors)
                    )
            counts = []
            for row in selected.itertuples(index=False):
                key = (row.pattern, int(row.wavenumber))
                pixels[key], stats[key] = self._gold_sample(
                    key,
                    config,
                    plan,
                    saved_pixels[key] if saved_pixels is not None else None,
                )
                gold = stats[key]["combined"]["signal"]
                if not np.isfinite(gold) or gold <= 0:
                    raise ValueError(
                        "Gold-reference signal must be finite and positive."
                    )
                ref[key] = self.raw[key] / gold
                signals.append(gold)
                counts.append(len(pixels[key]))
            if (
                saved_pixels is not None
                and config.get("selection") == "shared"
                and any(
                    not np.array_equal(xy, pixels[p, config["reference_band"]])
                    for (p, _), xy in pixels.items()
                )
            ):
                raise ValueError("Saved shared gold pixels differ across bands.")
            selected["i_goldref"] = signals
            selected["gold_reference_n_pixels"] = counts
            if plan:
                for side in sides(config["position"]):
                    selected[f"gold_{side}"] = [
                        item[side]["signal"] for item in stats.values()
                    ]
            qc_settings = {
                "robust_z_threshold": float(payload.get("robust_z_threshold", 5)),
                "min_relative_deviation": float(payload.get("relative_threshold", 0.1)),
            }
            selected = add_reference_quality_flags(selected, **qc_settings)
            selected = add_frame_quality_flags(
                selected, expected_wavenumbers=set(self.bands)
            )
        else:
            selected["i_goldref"] = np.nan
            selected["gold_reference_n_pixels"] = 0
            selected["reference_valid"] = None
            selected["frame_valid"] = selected.pattern.map(
                {
                    p: all(
                        np.isfinite(a).all()
                        for (pattern, _), a in self.raw.items()
                        if pattern == p
                    )
                    for p in self.patterns
                }
            )
        selected["reflectance_calculated"] = has_gold
        self.gold_config, self.gold_positions, self.gold_stats = config, plan, stats
        self.ref, self.gold_pixels, self.has_gold = ref, pixels, has_gold
        self.n_pixels, self.qc, self.qc_settings = n_pixels, selected, qc_settings
        self.on_roi, self.on_rois, self.drift, self.crops = None, {}, {}, {}
        self.clear_processed()
        self.last_video = None
        self.stage = "referenced"
        self.version += 1
        return {
            **self.status(),
            "qc": selected.drop(columns="path").to_dict(orient="records"),
        }

    def signal_trends(self, payload):
        """Read actual reference levels and finite-pixel medians, without display clipping."""
        self.require("referenced")
        wn = integer(payload["wavenumber"], "Wavenumber")
        if wn not in self.bands:
            raise ValueError("Choose an involved wavenumber for signal trends.")
        r0 = {(r["pattern"], r["wavenumber"]): r for r in self.r0_records}

        def median(array):
            if array is None:
                return None
            values = array[np.isfinite(array)]
            return float(np.median(values)) if values.size else None

        rows = []
        for row in self.qc[self.qc.wavenumber == wn].sort_values("frame").itertuples(index=False):
            key = (row.pattern, wn)
            rows.append({
                "pattern": row.pattern, "frame": int(row.frame),
                "i_goldref": float(row.i_goldref) if self.has_gold else None,
                **{field: r0.get(key, {}).get(field) for field in (
                    "r0", "statistic", "pixel_count", "mask_jaccard", "baseline_reference_offset",
                    "reference_warning",
                )},
                "median_full": median((self.ref if self.has_gold else self.raw).get(key)),
                "median_crop": median(self.crops.get(key)),
                "median_corrected": median(self.flat[key].corrected) if key in self.flat else None,
            })
        return {"wavenumber": wn, "has_gold": self.has_gold, "records": rows}

    def processing_images(self):
        self.require("referenced")
        return self.ref if self.has_gold else self.raw

    def crop_plan(self, payload):
        """Preview exactly the crop coordinates later used by every stage."""
        self.require("referenced")
        images = self.processing_images()
        roi = roi_from(payload["roi"])
        if roi.x_max - roi.x_min < 2 or roi.y_max - roi.y_min < 2:
            raise ValueError("Draw an on-MS rectangle at least 2 × 2 pixels.")
        # New interactive crops inherit the measured gold shifts. Keep explicit
        # drift configurations readable for scripts and older projects.
        drift = payload.get("drift")
        if drift is None:
            reference = payload.get("reference_pattern", self.patterns[0])
            if reference not in self.patterns:
                raise ValueError("Draw the on-MS rectangle on a selected pattern.")
            drift = {
                "reference_pattern": reference,
                "wavenumber": payload.get("wavenumber", self.bands[0]),
                "reuse_gold": bool(
                    self.has_gold
                    and self.gold_positions
                    and self.gold_config.get("tracking") != "fixed"
                ),
            }
        rois = {pattern: roi for pattern in self.patterns}
        records = []
        edits = drift.get("overrides", {})
        if not set(edits) <= set(self.patterns):
            raise ValueError("Unknown MS override pattern.")
        if drift.get("reuse_gold"):
            if not self.gold_positions or self.gold_config.get("tracking") == "fixed":
                raise ValueError(
                    "Calculate tracked or per-pattern gold positions first."
                )
            origin = self.gold_positions[drift["reference_pattern"]]["dx"]
            records = [
                {"pattern": p, "dx": self.gold_positions[p]["dx"] - origin, "dy": 0}
                for p in self.patterns
            ]
        elif drift.get("enabled", False):
            if not self.has_gold:
                raise ValueError("Gold drift tracking requires a gold patch reference.")
            pattern = drift["reference_pattern"]
            wn = integer(drift["wavenumber"], "Drift reference wavenumber")
            if pattern not in self.patterns or wn not in self.bands:
                raise ValueError(
                    "Choose a configured drift reference pattern and band."
                )
            rois, records = gold_drift_rois(
                {p: images[(p, wn)] for p in self.patterns},
                pattern,
                roi,
                drift.get("side", "both"),
                integer(drift.get("max_shift", 20), "Maximum drift"),
                manual_fallbacks=edits,
            )
        if edits or records:
            if not records:
                records = [{"pattern": p, "dx": 0, "dy": 0} for p in self.patterns]
            for record in records:
                p = record["pattern"]
                suggested = record["dx"]
                override = edits.get(p, {})
                dx = integer(override.get("dx", suggested), "MS X displacement")
                dy = integer(override.get("dy", 0), "MS Y displacement")
                record.update(suggested_dx=suggested, dx=dx, dy=dy, manual=p in edits)
                try:
                    rois[p] = ROI(
                        roi.x_min + dx, roi.x_max + dx, roi.y_min + dy, roi.y_max + dy
                    )
                    crop_image(images[p, self.bands[0]], rois[p], copy=False)
                except ValueError as exc:
                    if drift.get("reuse_gold") and not edits:
                        raise ValueError(
                            f"The crop falls outside {p} after a {dx:+d} px X shift. "
                            "Redraw the rectangle farther from the image edge."
                        ) from exc
                    raise ValueError(f"{p}: adjust the MS displacement. {exc}") from exc
        for key, image in images.items():
            crop_image(image, rois[key[0]], copy=False)
        return {
            "rois": {p: asdict(r) for p, r in rois.items()},
            "records": records,
            "settings": drift,
        }

    def crop(self, payload):
        plan = self.crop_plan(payload)
        roi = roi_from(payload["roi"])
        rois = {p: roi_from(r) for p, r in plan["rois"].items()}
        crops = {
            key: crop_image(a, rois[key[0]])
            for key, a in self.processing_images().items()
        }
        self.on_roi, self.on_rois, self.crops = roi, rois, crops
        self.drift = {"settings": plan["settings"], "records": plan["records"]}
        self.clear_processed()
        self.stage = "cropped"
        self.version += 1
        return {
            **self.status(),
            **plan,
            "shape": list(next(iter(crops.values())).shape),
        }

    def _band_images(self, wn):
        return {p: self.crops[p, wn] for p in self.patterns}

    def _padding_context(self, key, f):
        if not f.get("real_padding"):
            return None
        pattern, _ = key
        width = integer(f.get("pad_pixels", ADAPTIVE_PAD), "Fourier padding")
        images = self.processing_images()
        roi = self.on_rois[pattern]
        cache_key = (pattern, width)
        if cache_key not in self._real_margins:
            gold = self.gold_positions.get(pattern, {}).get("rois", {})
            self._real_margins[cache_key] = safe_margins(
                [images[pattern, w] for w in self.bands], roi, width,
                [GoldROI(**r).bounds() for r in gold.values()],
            )
        margins = self._real_margins[cache_key]
        return margins, margins.extend(images[key], roi)

    def _frame_settings(self, settings, key):
        f = settings["fourier"]
        if f.get("enabled", True) and f.get("mode") in ADAPTIVE_MODES and f.get("real_padding"):
            return {**settings, "_context": self._padding_context(key, f)}
        return settings

    def _prepare_band(self, settings, payload, wn, *, batch=False):
        """Bind one shared set of frequencies before processing any frames."""
        f = settings["fourier"]
        if not f.get("enabled", True) or f.get("mode") not in ADAPTIVE_MODES:
            return None
        analysis = self._band_analysis.setdefault(wn, BandAnalysis())

        def check():
            if batch and self.cancel_event.is_set():
                raise InterruptedError("Cancelled while finding spatial peaks.")

        detection, peaks = analysis.plan(
            self._band_images(wn), f, payload.get("peak_edits", {}).get(str(wn), []), check
        )
        settings["_peaks"] = peaks
        return detection

    def cutoff_recommendation(self, payload):
        """Analyze at most one uncached band per request to yield the session lock."""
        self.require("cropped")
        wn = integer(payload["wavenumber"], "Wavenumber")
        params = resolved_parameters(payload)
        options = params.get("recommendation", {})
        settings = band_settings(params, self.bands)
        bands = [wn] if options.get("scope") == "current" else self.bands
        spectra, orders, grids = {}, {}, {}
        computed = False
        for w in bands:
            f = settings[w]["fourier"]
            analysis = self._band_analysis.setdefault(w, BandAnalysis())
            edits = params.get("peak_edits", {}).get(str(w), [])
            images = self._band_images(w)
            power = analysis.spectrum(images, f, edits, compute=False)
            if power is None:
                if computed:
                    return {"done": False, "completed": len(spectra), "total": len(bands)}
                power = analysis.spectrum(
                    images, f, edits, compute=True,
                    context=lambda p, w=w, f=f: self._padding_context((p, w), f),
                )
                computed = True
            grids[w] = analysis.grid
            spectra[w] = power
            orders[w] = f.get("butterworth_order", BUTTERWORTH_ORDER)
        return {"done": True, **recommend(spectra, orders, options, wn, grids)}

    @staticmethod
    def process_image(image, payload):
        """Run enabled stages identically for preview and committed batch results."""
        f = payload["fourier"]
        r = payload["rolling"]
        mode = f.get("mode", "notch") if f.get("enabled", True) else "none"
        allowed_f = {
            *ADAPTIVE_KEYS,
            "enabled",
            "mode",
            "centers",
            "notches",
            "axis",
            "sigma",
            "sigma_x",
            "sigma_y",
            "strength",
            "protect_radius",
            "butterworth_cutoff",
            "cutoff_x",
            "cutoff_y",
            "pad_pixels",
            "preserve_mean",
        }
        allowed_r = {
            "enabled",
            "radius",
            "method",
            "height_mode",
            "height_percent",
            "order",
            "fitting",
            "huber",
            "iterations",
            "tolerance",
            "kernel_height",
            "feature_polarity",
            "reject_bright_outliers",
            "smooth_sigma",
            "pad_pixels",
            "min_background",
            "reference_level",
        }
        if set(f) - allowed_f or set(r) - allowed_r:
            raise ValueError("Unknown processing parameter.")
        if mode not in {*ADAPTIVE_MODES, "notch", "lowpass", "combined", "none"}:
            raise ValueError("Choose a supported spatial Fourier filter.")
        default_pad = ADAPTIVE_PAD if mode in ADAPTIVE_MODES else 0
        shared = {
            "pad_pixels": integer(f.get("pad_pixels", default_pad), "Fourier padding"),
            "preserve_mean": bool(f.get("preserve_mean", True)),
        }
        if mode == "none":
            spectrum, fy, fx = fourier_spectrum(image)
            output = FourierFilterResult(
                image.copy(),
                np.zeros_like(image),
                np.ones_like(image),
                spectrum,
                spectrum.copy(),
                fy,
                fx,
            )
        elif mode in ADAPTIVE_MODES:
            cutoff = (
                float(f.get("butterworth_cutoff", BUTTERWORTH_CUTOFF))
                if mode == "adaptive_butterworth"
                else None
            )
            peaks = payload.get("_peaks")
            if "_peaks" not in payload and f.get("profile") == "general":
                _, peaks = BandAnalysis().plan({"current": image}, f, [])
            opts = {**filter_options(f), **shared}
            output = apply_adaptive_filter(image, cutoff=cutoff, peaks=peaks, context=payload.get("_context"), **opts)
        elif mode in ("notch", "combined") and "notches" in f:
            output = apply_notch_bank(image, f)
        elif mode == "combined":
            output = apply_fourier_combined_filter(
                image,
                f.get("centers", []),
                sigma=float(f.get("sigma", 0.01)),
                sigma_x=float(f.get("sigma_x", f.get("sigma", 0.01))),
                sigma_y=float(f.get("sigma_y", f.get("sigma", 0.01))),
                strength=float(f.get("strength", 0.9)),
                protect_radius=float(f.get("protect_radius", 0.02)),
                cutoff_x=float(f.get("cutoff_x", 0.15)),
                cutoff_y=float(f.get("cutoff_y", 0.15)),
                **shared,
            )
        elif mode == "lowpass":
            output = apply_fourier_lowpass_filter(
                image,
                cutoff_x=float(f.get("cutoff_x", 0.15)),
                cutoff_y=float(f.get("cutoff_y", 0.15)),
                **shared,
            )
        else:
            output = apply_fourier_notch_filter(
                image,
                f.get("centers", []) if mode == "notch" else [],
                sigma=float(f.get("sigma", 0.01)),
                sigma_x=float(f.get("sigma_x", f.get("sigma", 0.01))),
                sigma_y=float(f.get("sigma_y", f.get("sigma", 0.01))),
                strength=float(f.get("strength", 0.9)),
                protect_radius=float(f.get("protect_radius", 0.02)),
                **shared,
            )
        if not r.get("enabled", True):
            # Identity field: disabling rolling ball preserves every input value.
            ones = np.ones_like(output.filtered)
            flat_output = FlatFieldResult(
                output.filtered.copy(),
                ones,
                ones.copy(),
                np.isfinite(output.filtered),
                np.zeros_like(output.filtered),
                1.0,
            )
            return output, flat_output
        if r.get("method") == "polynomial":
            return output, configured_flat_field(output.filtered, r)
        return output, configured_flat_field(
            output.filtered,
            {
                **r,
                "radius": integer(r.get("radius", 30), "Rolling-ball radius"),
                "pad_pixels": integer(r.get("pad_pixels", 0), "Rolling padding"),
            },
        )

    def _progress_step(self, n, total):
        if self.cancel_event.is_set():
            raise InterruptedError(
                "Cancelled. Committed processing results were not replaced."
            )
        self.set_progress(completed=n, total=total)

    def spatial_job(self, payload, *, inspection=False):
        self.require("cropped")
        pat = payload["pattern"]
        wn = integer(payload["wavenumber"], "Wavenumber")
        image = self.crops[pat, wn]
        self.cancel_event.clear()
        self.set_progress(
            status="Inspecting FFT" if inspection else "Validating",
            unit="frames" if inspection else "trials",
            started=time.monotonic(),
            ended=None,
            pattern=pat,
            wavenumber=wn,
            completed=0,
            total=0,
        )
        try:
            if inspection:
                opts = payload["inspection"]
                rows = self.qc[self.qc.wavenumber == wn].sort_values("frame")
                if opts.get("source", "single") == "single":
                    rows = rows[rows.pattern == pat]
                else:
                    start = integer(opts["start"], "Start")
                    end = integer(opts["end"], "End")
                    step = integer(opts["step"], "Step")
                    if step < 1 or start > end:
                        raise ValueError(
                            "Choose an increasing frame range and positive step."
                        )
                    rows = rows[
                        (rows.frame >= start)
                        & (rows.frame <= end)
                        & ((rows.frame - start) % step == 0)
                    ]
                if opts.get("exclude"):
                    rows = rows[rows.frame_valid]
                arrays = [self.crops[p, wn] for p in rows.pattern]
                array, info = inspect_spectra(
                    arrays, opts, lambda n: self._progress_step(n, len(arrays))
                )
                limits = (
                    (0, 100)
                    if opts["source"] == "persistence"
                    else self.limits(
                        [array],
                        float(payload.get("low", 0)),
                        float(payload.get("high", 100)),
                    )
                )
                png, lo, hi = render_processing_png(array, payload, limits=limits)
                result = {
                    **info,
                    "width": array.shape[1],
                    "height": array.shape[0],
                    "available": True,
                    "png": base64.b64encode(png).decode(),
                    "vmin": lo,
                    "vmax": hi,
                }
            else:
                settings = band_settings(resolved_parameters(payload), self.bands)[wn]
                self._prepare_band(settings, payload, wn)
                result = validate_injection(
                    image,
                    self._frame_settings(settings, (pat, wn)),
                    payload["validation"],
                    self.process_image,
                    self._progress_step,
                )
            if self.cancel_event.is_set():
                raise InterruptedError("Operation cancelled.")
            self.set_progress(status="complete", ended=time.monotonic())
            return result
        except Exception:
            self.set_progress(
                status="cancelled" if self.cancel_event.is_set() else "failed",
                ended=time.monotonic(),
            )
            raise

    def preview(self, payload):
        """Preview only the selected crop without changing committed processing state."""
        self.require("cropped")
        key = (payload["pattern"], integer(payload["wavenumber"], "Wavenumber"))
        image = self.crops[key]
        settings = band_settings(resolved_parameters(payload), self.bands)[key[1]]
        detection = self._prepare_band(settings, payload, key[1])
        settings = self._frame_settings(settings, key)
        output, flat = self.process_image(image, settings)
        arrays = [image, output.filtered, flat.corrected]
        low, high = float(payload.get("low", 0)), float(payload.get("high", 100))
        if not 0 <= low < high <= 100:
            raise ValueError("Display percentiles must satisfy 0 <= low < high <= 100.")
        # Only the active before/after pair shares a display scale. Legacy
        # callers without a preview stage keep per-image percentile limits.
        pair = {"fourier": (0, 1), "flat": (1, 2)}.get(payload.get("preview_stage"), ())
        shared = self.limits([arrays[i] for i in pair], low, high) if pair else None
        cards = []
        titles = ("Before processing", "After Fourier", "After flat-field")
        for i, (title, array) in enumerate(zip(titles, arrays)):
            card_payload = (
                {**payload, "colorbar_zero": title in payload["colorbar_zero_titles"]}
                if "colorbar_zero_titles" in payload
                else payload
            )
            if i in pair and payload.get("zero_pair"):
                card_payload = {**card_payload, "colorbar_zero": True}
            png, lo, hi = render_processing_png(
                array, card_payload, limits=shared if i in pair else self.limits([array], low, high)
            )
            cards.append(
                {
                    "title": title,
                    "png": base64.b64encode(png).decode(),
                    "width": array.shape[1],
                    "height": array.shape[0],
                    "vmin": lo,
                    "vmax": hi,
                }
            )
        # Use the actual padded filtering spectra, not the Hann inspection FFT.
        before = np.log1p(np.abs(output.spectrum_before))
        after = np.log1p(np.abs(output.spectrum_after))
        axes = (
            f"fx: {output.fx[0]:.4f} to {output.fx[-1]:.4f}; "
            f"fy: {output.fy[0]:.4f} (top) to {output.fy[-1]:.4f} (bottom), cycles/pixel"
        )
        diagnostics = []

        def diagnostic(title, array, scale, caption, available=True, role=None):
            info = {"title": title, "available": available}
            if role:
                info["role"] = role
            if not available:
                diagnostics.append(
                    {
                        **info,
                        "caption": "Flat-field correction is bypassed; no background was estimated.",
                    }
                )
                return
            card_payload = (
                {**payload, "colorbar_zero": title in payload["colorbar_zero_titles"]}
                if "colorbar_zero_titles" in payload
                else payload
            )
            png, lo, hi = render_processing_png(array, card_payload, limits=scale)
            diagnostics.append(
                {
                    **info,
                    "png": base64.b64encode(png).decode(),
                    "width": array.shape[1],
                    "height": array.shape[0],
                    "vmin": lo,
                    "vmax": hi,
                    "caption": caption,
                }
            )

        diagnostic(
            "FFT before filtering",
            before,
            self.limits([before], low, high),
            "log(1 + FFT amplitude). Actual filtering FFT; no Hann window. " + axes,
            role="fft-before",
        )
        diagnostic(
            "Fourier transmission mask",
            output.mask,
            (0.0, 1.0),
            "Transmission: 0 = rejected, 1 = retained. " + axes,
            role="transmission",
        )
        diagnostic(
            "FFT after filtering",
            after,
            self.limits([after], low, high),
            "log(1 + FFT amplitude). Independent image scale. " + axes,
        )
        removed_bound = max(float(np.max(np.abs(output.removed))), 1e-12)
        diagnostic(
            "Signal removed by Fourier: input − filtered",
            output.removed,
            (-removed_bound, removed_bound),
            "Input minus filtered image. Check for lost specimen detail.",
            role="removed",
        )
        enabled = bool(settings["rolling"].get("enabled", True))
        polynomial = settings["rolling"].get("method") == "polynomial"
        diagnostic(
            "Polynomial background"
            if polynomial
            else "Estimated rolling-ball background",
            flat.background,
            self.limits([flat.background], low, high),
            "Estimated illumination field (input signal units). Correction divides by this field and rescales; it is not subtracted.",
            enabled,
            role="background",
        )
        diagnostic(
            "Flat-field gain" if polynomial else "Rolling-ball correction gain",
            flat.gain,
            self.limits([flat.gain], low, high),
            "Gain = reference level / background. Corrected signal = input signal × gain.",
            enabled,
        )
        removed = output.filtered - flat.corrected
        finite = removed[np.isfinite(removed)]
        bound = max(float(np.max(np.abs(finite))) if finite.size else 0.0, 1e-12)
        diagnostic(
            "Flat-field difference: input − corrected"
            if polynomial
            else "Rolling-ball difference: input − corrected",
            removed,
            (-bound, bound),
            "Signed change in signal, distinct from the estimated illumination background.",
        )
        if flat.weights is not None:
            residual = output.filtered - flat.background
            limit = max(float(np.max(abs(residual))), 1e-12)
            diagnostic(
                "Fit residual",
                residual,
                (-limit, limit),
                "Post-Fourier signal minus fitted surface.",
            )
            diagnostic(
                "Fit weights",
                flat.weights,
                (0.0, 1.0),
                "Small weights reduce influence. OLS uses all pixels equally.",
            )
        peak_info = None
        if output.adaptive_mask is not None:
            diagnostic(
                "Adaptive transmission", output.adaptive_mask, (0., 1.),
                "Peak suppression alone. " + axes, role="aps-mask",
            )
        if detection is not None:
            diagnostic(
                "Detection spectrum", detection.image, self.limits([detection.image], low, high),
                "Normalized Hann-windowed magnitude, log scale.", role="peak-map",
            )
            peak_info = {
                "anchors": detection.frames, "pattern": detection.anchor,
                "fy": detection.fy, "fx": detection.fx, "peaks": settings["_peaks"],
            }
        metrics = spatial_diagnostics(image, output, flat, settings)
        return {
            "metrics": metrics,
            "peak_info": peak_info,
            "real_margins": asdict(settings["_context"][0]) if settings.get("_context") else None,
            "images": cards,
            "diagnostics": diagnostics,
            "version": self.version,
            "invalid_pixels": int((~flat.valid_mask).sum()),
        }

    def processing_progress(self):
        """Read progress without acquiring the long-running analysis lock."""
        with self.progress_lock:
            result = dict(self.progress)
        started = result.pop("started", None)
        ended = result.pop("ended", None)
        result["elapsed_seconds"] = (ended or time.monotonic()) - started if started else 0
        timing = result.pop("inference_started", None)
        if timing and result.get("phase") == "segment":
            done = result["completed"] - result["cached"]
            if done > 0:
                elapsed = (ended or time.monotonic()) - timing
                result["remaining_seconds"] = elapsed * (result["total"] - result["completed"]) / done
        return result

    def set_progress(self, **values):
        with self.progress_lock:
            if "started" in values:
                self.progress = {}
            self.progress.update(values)

    def process(self, payload):
        self.cancel_event.clear()
        self.set_progress(
            status="running",
            unit="files",
            completed=0,
            total=len(self.crops),
            pattern=None,
            wavenumber=None,
            started=time.monotonic(),
            ended=None,
        )
        try:
            result = self._process_batch(payload)
        except Exception:
            self.set_progress(
                status="cancelled" if self.cancel_event.is_set() else "failed",
                ended=time.monotonic(),
            )
            raise
        self.set_progress(status="complete", ended=time.monotonic())
        return result

    def _process_batch(self, payload):
        self.require("cropped")
        payload = resolved_parameters(payload)
        settings = band_settings(payload, self.bands)
        ff, flat = {}, {}
        for wn in self.bands:
            self._prepare_band(settings[wn], payload, wn, batch=True)
        for index, (key, image) in enumerate(self.crops.items()):
            self.set_progress(pattern=key[0], wavenumber=key[1])
            frame = self._frame_settings(settings[key[1]], key)
            result, flat[key] = self.process_image(image, frame)
            # The separate APS mask is only needed during preview.
            ff[key] = replace(result, adaptive_mask=None)
            self._progress_step(index + 1, len(self.crops))
        self.ff, self.flat = ff, flat
        self.parameters = json.loads(json.dumps(payload))
        self.clear_absorbance()
        self.stage = "processed"
        self.version += 1
        return {
            **self.status(),
            "summary": [
                {
                    "pattern": k[0],
                    "wavenumber": k[1],
                    "invalid_pixels": int((~v.valid_mask).sum()),
                    "flat_reference": v.reference_level,
                }
                for k, v in flat.items()
            ],
        }

    def robust_options(self, payload):
        default = [wn for wn in (1555, 1658) if wn in self.bands] or [next(iter(self.mapping))]
        requested = payload.get("selection_bands", default)
        if not isinstance(requested, list) or len(requested) not in (1, 2):
            raise ValueError("Choose one reference band or the 1555 + 1658 pair.")
        bands = [integer(w, "Reference band") for w in requested]
        if not set(bands) <= set(self.bands) or (len(bands) == 2 and sorted(bands) != [1555, 1658]):
            raise ValueError("Choose an available reference band or the 1555 + 1658 pair.")
        minimum = integer(payload.get("minimum_pixels", 25), "Minimum reference pixels")
        polarity = payload.get("polarity", "bright")
        if minimum < 1 or polarity not in ("bright", "dark"):
            raise ValueError("Check reference polarity and minimum pixel count.")
        exclude = payload.get("exclude_interiors", True)
        closing = integer(payload.get("closing_radius", 2), "Closing radius")
        margin = integer(payload.get("boundary_margin", 2), "Cell boundary margin")
        if not isinstance(exclude, bool):
            raise ValueError("Exclude cell interiors must be boolean.")
        if not 0 <= closing <= 64 or not 0 <= margin <= 64:
            raise ValueError("Closing radius and boundary margin must be between 0 and 64 pixels.")
        return {"selection_bands": bands, "polarity": polarity, "minimum_pixels": minimum,
                "exclude_interiors": exclude, "closing_radius": closing, "boundary_margin": margin}

    def cellpose_options(self, payload):
        options = self.robust_options(payload)
        options.pop("closing_radius")
        options.pop("exclude_interiors")
        options.update(model=payload.get("model", "cpsam_v2"), device=payload.get("device", "auto"),
                       diameter=float(payload.get("diameter", 0)),
                       flow_threshold=float(payload.get("flow_threshold", 0.4)),
                       cellprob_threshold=float(payload.get("cellprob_threshold", 0)),
                       min_size=integer(payload.get("min_size", 15), "Minimum cell area"))
        if options["model"] not in ("cpsam_v2", "cpsam") or options["device"] not in ("auto", "cpu"):
            raise ValueError("Invalid Cellpose model or device.")
        if (not all(math.isfinite(options[k]) for k in ("diameter", "flow_threshold", "cellprob_threshold"))
                or (options["diameter"] != 0 and options["diameter"] < 1)
                or options["min_size"] < 1 or options["flow_threshold"] < 0):
            raise ValueError("Check Cellpose diameter, thresholds and minimum area.")
        return options

    @contextmanager
    def _segment_references(self, patterns, options):
        # Invalidate predictions on inference changes, but reuse them for a
        # different reference statistic, search rectangle or boundary margin.
        config = tuple(options[k] for k in ("model", "device", "diameter", "min_size",
                                           "flow_threshold", "cellprob_threshold", "polarity"))
        if config != self._cellpose_config:
            self._cellpose_cache.clear()
            self._cellpose_config = config
        keys = [(p, w) for p in patterns for w in options["selection_bands"]]
        missing = [key for key in keys if key not in self._cellpose_cache]
        cached = len(keys) - len(missing)
        self.cancel_event.clear()
        self.set_progress(status="Loading Cellpose-SAM", phase="load", unit="images",
                          completed=cached, cached=cached, total=len(keys),
                          started=time.monotonic(), ended=None)
        try:
            for index, key in enumerate(missing, cached):
                pattern, wn = key
                self.set_progress(pattern=pattern, wavenumber=wn)
                self._progress_step(index, len(keys))

                def ready(position=index):
                    self._progress_step(position, len(keys))
                    if position == cached:
                        self.set_progress(status="Segmenting cells", phase="segment",
                                          inference_started=time.monotonic())

                try:
                    frame = cellpose_input(self.flat[key].corrected, options["polarity"])
                    labels = cellpose_runner.segment(frame, options, ready)
                except (ValueError, FileNotFoundError) as exc:
                    raise ValueError(f"{pattern} · {wn} cm⁻¹: {exc}") from exc
                if not np.any(labels):
                    raise ValueError(f"{pattern} · {wn} cm⁻¹: No cells detected. Check the image, "
                                     "adjust Cellpose settings, choose another band or use a manual ROI.")
                self._cellpose_cache[key] = instance_coverage(labels)
                self._progress_step(index + 1, len(keys))
            self.set_progress(status="Selecting reference pixels", phase="reference",
                              completed=0, total=len(patterns), unit="patterns", pattern=None)
            yield
        except Exception:
            self.set_progress(status="cancelled" if self.cancel_event.is_set() else "failed",
                              phase="done", ended=time.monotonic())
            raise
        else:
            self.set_progress(status="complete", phase="done", ended=time.monotonic())

    def _coverage(self, pattern, options):
        return cellpose_geometry([self._cellpose_cache[pattern, wn] for wn in options["selection_bands"]],
                                 options["boundary_margin"])

    def robust_pixels(self, pattern, options, search_roi, masks):
        images = {wn: self.flat[pattern, wn].corrected for wn in self.bands}
        try:
            if "model" in options:
                masks.update(self._coverage(pattern, options))
                return robust_reference(images, options["selection_bands"], search_roi,
                                        options["polarity"], options["minimum_pixels"], coverage=masks)
            return robust_reference(images, options["selection_bands"], search_roi,
                                    options["polarity"], options["minimum_pixels"],
                                    exclude_interiors=options["exclude_interiors"],
                                    closing_radius=options["closing_radius"],
                                    boundary_margin=options["boundary_margin"], masks=masks)
        except ValueError as exc:
            raise ValueError(f"{pattern}: {exc}") from exc

    def calculate(self, payload, *, saved_pixels=None, saved_masks=None):
        self.require("processed")
        if payload.get("method") != "cellpose" or saved_pixels is not None:
            return self._calculate(payload, saved_pixels, saved_masks)
        with self._segment_references(self.patterns, self.cellpose_options(payload)):
            return self._calculate(payload, None, None)

    def _calculate(self, payload, saved_pixels, saved_masks):
        method = payload.get("method", "roi")
        if method not in {"roi", "brightest", "darkest", "robust", "cellpose"}:
            raise ValueError("Unknown analyte-free reference method.")
        roi = roi_from(payload["roi"]) if method == "roi" else None
        count = integer(payload.get("count", 1), "Analyte-free pixel count") if method in {"brightest", "darkest"} else None
        statistic = payload.get("statistic", "median" if method in ("robust", "cellpose") else "mean")
        selection = {"method": method}
        if "statistic" in payload or method in ("robust", "cellpose"):
            selection["statistic"] = statistic
        warnings = {}
        absorbance, baselines, records = {}, {}, []
        selections = {}
        reference_bands = {}
        pattern_pixels = {}
        pattern_masks = {}
        search_roi = roi_from(payload["search_roi"]) if payload.get("search_roi") else None
        if method in ("robust", "cellpose"):
            if method == "robust" and saved_pixels is not None and "exclude_interiors" not in payload:
                payload = {**payload, "exclude_interiors": False}
            selection.update(self.cellpose_options(payload) if method == "cellpose" else self.robust_options(payload))
            bands = selection["selection_bands"]
            for index, pattern in enumerate(self.patterns):
                if method == "cellpose" and saved_pixels is None:
                    self._progress_step(index, len(self.patterns))
                    self.set_progress(pattern=pattern, wavenumber=None)
                reference_bands[pattern] = bands[0] if len(bands) == 1 else "1555 + 1658"
                masks = {}
                if saved_pixels is None:
                    pixels, warning = self.robust_pixels(pattern, selection, search_roi, masks)
                    if warning:
                        warnings[pattern] = warning
                else:
                    key = (pattern, bands[0])
                    pixels = coordinates(saved_pixels[key], self.flat[key].corrected.shape)
                    if len(pixels) < selection["minimum_pixels"]:
                        raise ValueError("Saved mask has fewer than the minimum reference pixels.")
                    if pattern in payload.get("warnings", {}):
                        warnings[pattern] = payload["warnings"][pattern]
                    if selection.get("exclude_interiors"):
                        if not saved_masks or pattern not in saved_masks:
                            raise ValueError(f"Missing saved cell masks for {pattern}.")
                        masks = cell_geometry(saved_masks[pattern], selection["closing_radius"],
                                              selection["boundary_margin"])
                        if masks["cell_exclusion_mask"][tuple(pixels.T)].any():
                            raise ValueError(f"Saved reference overlaps excluded cells for {pattern}.")
                if masks:
                    pattern_masks[pattern] = masks
                pattern_pixels[pattern] = pixels
            selection["warnings"] = warnings
        elif method != "roi":
            requested = payload.get("reference_bands", {})
            selection.update(count=count, reference_bands=reference_bands)
            for pattern in self.patterns:
                wn = integer(requested.get(pattern, self.bands[0]), "Reference wavenumber")
                if (pattern, wn) not in self.flat:
                    raise ValueError(f"Choose a processed reference wavenumber for {pattern}.")
                reference_bands[pattern] = wn
                if saved_pixels is None:
                    pattern_pixels[pattern] = select_cell_free_pixels(
                        self.flat[(pattern, wn)].corrected, method, count, search_roi
                    )
                else:
                    pattern_pixels[pattern] = coordinates(saved_pixels[(pattern, wn)],
                                                          self.flat[(pattern, wn)].corrected.shape, count)
        if method == "cellpose" and saved_pixels is None:
            self.set_progress(status="Calculating absorbance", phase="absorbance", completed=0,
                              total=len(self.flat), unit="images")
        for index, (key, flat) in enumerate(self.flat.items()):
            if method == "cellpose" and saved_pixels is None:
                self._progress_step(index, len(self.flat))
                self.set_progress(pattern=key[0], wavenumber=key[1])
            if method == "roi":
                reference = crop_image(flat.corrected, roi)
                yy, xx = np.mgrid[roi.y_min : roi.y_max, roi.x_min : roi.x_max]
                pixels = np.column_stack((yy.ravel(), xx.ravel()))
            else:
                pixels = pattern_pixels[key[0]]
                reference = flat.corrected[pixels[:, 0], pixels[:, 1]]
            if saved_pixels is not None:
                restored = coordinates(saved_pixels[key], flat.corrected.shape, len(pixels))
                if not np.array_equal(restored, pixels):
                    raise ValueError("Saved analyte-free coordinates disagree across bands or with the ROI.")
                pixels = restored
                if search_roi is not None:
                    crop_image(flat.corrected, search_roi)
                    if not ((pixels[:, 0] >= search_roi.y_min) & (pixels[:, 0] < search_roi.y_max)
                            & (pixels[:, 1] >= search_roi.x_min) & (pixels[:, 1] < search_roi.x_max)).all():
                        raise ValueError("Saved analyte-free pixels fall outside the search ROI.")
                reference = flat.corrected[pixels[:, 0], pixels[:, 1]]
            if not np.isfinite(reference).all() or (reference <= 0).any():
                raise ValueError(
                    f"Analyte-free selection contains invalid signal at {key}. Select another reference."
                )
            pattern_pixels[key[0]] = pixels
            r0 = reference_statistic(reference, statistic)
            a = calculate_absorbance(flat.corrected, r0)
            absorbance[key] = a
            selections[key] = pixels
            records.append(
                {
                    "pattern": key[0],
                    "wavenumber": key[1],
                    "method": method,
                    "reference_wavenumber": reference_bands.get(key[0]),
                    "statistic": statistic,
                    "reference_warning": warnings.get(key[0], ""),
                    "pixel_count": int(pixels.shape[0]),
                    "r0": r0,
                    "reference_mean_absorbance": float(
                        np.mean(a[pixels[:, 0], pixels[:, 1]])
                    ),
                }
            )
        ordered = self.qc.sort_values("frame").pattern.drop_duplicates().tolist()
        enabled = {w: refs for w, refs in self.mapping.items() if self.baseline_enabled[w]}
        temporal_qc(records, pattern_pixels, ordered, next(iter(absorbance.values())).shape, enabled)
        if method == "cellpose" and saved_pixels is None:
            self._progress_step(len(self.flat), len(self.flat))
        self.r0_roi, self.r0_selection, self.r0_pixels = roi, selection, selections
        self.r0_masks = pattern_masks
        if search_roi is not None and method != "roi":
            self.r0_selection["search_roi"] = asdict(search_roi)
        self.absorbance, self.baselines, self.r0_records = (
            absorbance,
            baselines,
            records,
        )
        self.cnr_records, self.cnr_rois = [], None
        self.stage = "absorbed" if any(self.baseline_enabled.values()) else "complete"
        self.version += 1
        return {**self.status(), "r0": records}

    def correct_baseline(self, payload):
        """Commit baseline correction separately from absorbance calculation."""
        self.require("absorbed")
        baselines = {}
        mapping = {center: refs for center, refs in self.mapping.items() if self.baseline_enabled[center]}
        for pattern in self.patterns if mapping else []:
            results = correct_absorbance_baselines(
                {wn: self.absorbance[(pattern, wn)] for wn in self.bands}, mapping
            )
            baselines.update(
                {(pattern, int(wn)): result for wn, result in results.items()}
            )
        self.baselines = baselines
        self.reproduction_report = None
        self.cnr_records, self.cnr_rois = [], None
        self.stage = "complete"
        self.version += 1
        return self.status()

    def baseline_pixel(self, payload):
        """Inspect the committed baseline fit at a crop-local pixel."""
        self.require("complete")
        pattern = payload["pattern"]
        center = integer(payload["wavenumber"], "Center wavenumber")
        key = (pattern, center)
        if key not in self.baselines:
            raise ValueError("Choose a processed pattern and configured center wavenumber.")
        x, y = integer(payload["x"], "Pixel x"), integer(payload["y"], "Pixel y")
        result = self.baselines[key]
        height, width = result.corrected.shape
        if not (0 <= x < width and 0 <= y < height):
            raise ValueError("Pixel coordinates must be inside the on-MS crop.")
        refs = self.mapping[center]
        slope = float(result.slope[y, x])
        baseline = float(result.baseline[y, x])
        points = [
            {"wavenumber": wn, "absorbance": float(self.absorbance[(pattern, wn)][y, x]),
             "fitted": baseline + slope * (wn - center)}
            for wn in refs
        ]
        valid = bool(result.valid_mask[y, x])
        return {
            "pattern": pattern, "wavenumber": center, "x": x, "y": y,
            "version": self.version, "references": points,
            "slope": slope, "baseline": baseline,
            "before": float(self.absorbance[key][y, x]),
            "after": float(result.corrected[y, x]), "valid": valid,
            "method": "Two-reference linear interpolation" if len(refs) == 2
                      else "Unweighted linear least-squares fit",
            "status": "Valid" if valid else "Invalid center or reference absorbance; no corrected value is available.",
        }

    def stage_arrays(self, key):
        self.require("cropped")
        return {
            "raw": crop_image(self.raw[key], self.on_rois[key[0]]),
            "reflectance": self.crops[key] if self.has_gold else None,
            "fourier": self.ff[key].filtered if key in self.ff else None,
            "rolling": self.flat[key].corrected if key in self.flat else None,
            "absorbance": self.absorbance.get(key),
            "baseline": self.baselines[key].corrected
            if key in self.baselines
            else None,
        }

    def line_profile(self, payload):
        """Sample committed stage arrays along one crop-local line, without clipping."""
        self.require("complete")
        key = (payload["pattern"], integer(payload["wavenumber"], "Wavenumber"))
        if key not in self.crops:
            raise ValueError("Choose a processed pattern and wavenumber.")
        height, width = self.crops[key].shape
        points = []
        for name in ("start", "end"):
            point = payload[name]
            x, y = float(point["x"]), float(point["y"])
            if not (np.isfinite(x) and np.isfinite(y) and 0 <= x <= width - 1 and 0 <= y <= height - 1):
                raise ValueError("Line endpoints must lie inside the cropped image.")
            points.append((x, y))
        start, end = np.asarray(points)
        length = float(np.linalg.norm(end - start))
        if length == 0:
            raise ValueError("Choose two different line endpoints.")
        distance = np.linspace(0, length, int(np.ceil(length)) + 1)
        xy = start + (end - start) * (distance / length)[:, None]
        x, y = xy.T
        x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
        x1, y1 = np.minimum(x0 + 1, width - 1), np.minimum(y0 + 1, height - 1)
        dx, dy = x - x0, y - y0
        profiles = {}
        for name, array in self.stage_arrays(key).items():
            if array is None:
                profiles[name] = None
                continue
            values = np.zeros(distance.shape)
            valid = np.ones(distance.shape, dtype=bool)
            for yy, xx, weight in ((y0, x0, (1-dx)*(1-dy)), (y0, x1, dx*(1-dy)),
                                   (y1, x0, (1-dx)*dy), (y1, x1, dx*dy)):
                contributing = weight > 0
                samples = array[yy, xx]
                valid &= ~contributing | np.isfinite(samples)
                values += np.where(contributing & np.isfinite(samples), samples, 0) * weight
            values[~valid] = np.nan
            profiles[name] = values.tolist()
        return {"pattern": key[0], "wavenumber": key[1], "start": payload["start"],
                "end": payload["end"], "distance": distance.tolist(),
                "x": x.tolist(), "y": y.tolist(), "profiles": profiles,
                "sampling": "bilinear", "position_unit": "pixels"}

    def background_stats(self, payload):
        """Preview background statistics with the same clipping and validity as CNR."""
        self.require("complete")
        key = (payload["pattern"], integer(payload["wavenumber"], "Wavenumber"))
        arrays = {k: a for k, a in self.stage_arrays(key).items() if a is not None}
        common = np.logical_and.reduce([np.isfinite(a) for a in arrays.values()])
        selected = np.zeros(common.shape, dtype=bool)
        source = payload.get("background_source", "manual")
        if source == "analyte_free":
            pixels = self.r0_pixels[key]
            selected[pixels[:, 0], pixels[:, 1]] = True
        elif source == "manual":
            roi = roi_from(payload["background"])
            crop_image(common, roi)  # Validate bounds before slicing.
            selected[roi.as_slices()] = True
        else:
            raise ValueError("Unknown background source.")
        low, high = float(payload.get("low", 0)), float(payload.get("high", 100))
        if not 0 <= low < high <= 100:
            raise ValueError("CNR percentiles must satisfy 0 <= low < high <= 100.")
        rows = []
        for stage, array in arrays.items():
            bounds = self.stage_display_limits(arrays, stage, low, high)
            values = np.clip(array[selected & common], *bounds)
            rows.append({"stage": stage, "background_mean": float(values.mean()) if values.size else None,
                         "background_std": float(values.std(ddof=1)) if values.size >= 2 else None,
                         "background_pixels": int(values.size),
                         "excluded_background_pixels": int(selected.sum()-values.size),
                         "contrast_low_percentile": low, "contrast_high_percentile": high,
                         "status": "background_only" if values.size >= 2 else "insufficient_background_pixels"})
        return {"records": rows}

    def cnr(self, payload, *, scale_policy="per_image"):
        if scale_policy not in {"per_image", "legacy_grouped"}:
            raise ValueError("Unknown CNR scale policy.")
        self.require("complete")
        source = payload.get("background_source", "manual")
        if source not in {"manual", "analyte_free"}:
            raise ValueError("Unknown CNR background source.")
        reuse = source == "analyte_free"
        bg = self.r0_roi if reuse else roi_from(payload["background"])
        target = roi_from(payload["target"])
        low, high = float(payload.get("low", 0)), float(payload.get("high", 100))
        if not 0 <= low < high <= 100:
            raise ValueError("CNR percentiles must satisfy 0 <= low < high <= 100.")
        rows = []
        for key in self.crops:
            arrays = self.stage_arrays(key)
            background_mask = None
            if reuse:
                pixels = self.r0_pixels.get(key)
                if pixels is None:
                    raise ValueError("Calculate absorbance to save the analyte-free selection first.")
                background_mask = np.zeros(self.crops[key].shape, dtype=bool)
                background_mask[pixels[:, 0], pixels[:, 1]] = True
            bounds = {name: (self.legacy_stage_limits if scale_policy == "legacy_grouped" else self.stage_display_limits)(arrays, name, low, high)
                      for name, array in arrays.items() if array is not None}
            # Preserve NaN/Inf so clipping cannot make an invalid pixel valid.
            adjusted = {name: None if array is None else
                        np.where(np.isfinite(array), np.clip(array, *bounds[name]), array)
                        for name, array in arrays.items()}
            original = {r["stage"]: r for r in compare_stage_cnr(arrays, bg, target, background_mask=background_mask)}
            for r in compare_stage_cnr(adjusted, bg, target, background_mask=background_mask):
                limits = bounds.get(r["stage"], (None, None))
                rows.append({"pattern": key[0], "wavenumber": key[1], **r, "background_source": source,
                             "cnr_unadjusted": original[r["stage"]]["cnr"],
                             "unadjusted_status": original[r["stage"]]["status"],
                             "contrast_adjusted": low != 0 or high != 100,
                             "contrast_low_percentile": low, "contrast_high_percentile": high,
                             "contrast_vmin": limits[0], "contrast_vmax": limits[1],
                             "contrast_method": "clip_to_display_limits"})
        self.cnr_scale_policy = scale_policy
        self.cnr_records, self.cnr_rois = (
            rows,
            {"background": asdict(bg) if bg else None, "target": asdict(target),
             "background_source": source},
        )
        self.reproduction_report = None
        return {"records": rows, "rois": self.cnr_rois}

    def stage_display_limits(self, arrays, kind, low, high):
        return self.limits([arrays[kind]], low, high)

    def legacy_stage_limits(self, arrays, kind, low, high):
        """Only used to verify historical ZIP CNR records, never for rendering."""
        signal = ("reflectance", "fourier", "rolling") if self.has_gold else ("raw", "fourier", "rolling")
        group = signal if kind in signal else ("absorbance", "baseline") if kind in {"absorbance", "baseline"} else (kind,)
        return self.limits([arrays[name] for name in group], low, high)

    @staticmethod
    def limits(arrays, low=0, high=100):
        values = np.concatenate([a[np.isfinite(a)] for a in arrays if a is not None])
        if not values.size:
            return (0.0, 1.0)
        lo, hi = np.percentile(values, [low, high])
        return (float(lo), float(max(hi, lo + 1e-12)))

    def image(self, payload):
        self.require("configured")
        key = (payload["pattern"], integer(payload["wavenumber"], "Wavenumber"))
        if key not in self.raw:
            raise ValueError("Choose a configured pattern and wavenumber.")
        kind = payload.get("kind", "full_reflectance" if self.has_gold else "full_raw")
        low, high = float(payload.get("low", 0)), float(payload.get("high", 100))
        if not 0 <= low < high <= 100:
            raise ValueError("Display percentiles must satisfy 0 <= low < high <= 100.")
        extra = {}
        limits = None
        if kind == "full_reflectance":
            if key not in self.ref:
                return {"available": False, "reason": "Reflectance was not calculated. The processing input is raw intensity."}
            array = self.ref[key]
        elif kind == "full_raw":
            array = self.raw[key]
            if self.has_gold and key in self.gold_pixels and payload.get("gold_overlay") != "false":
                extra["gold_pixels"] = self.gold_pixels[key].tolist()
                extra["i_goldref"] = self.gold_stats[key]["combined"]["signal"]
        elif kind == "spectrum":
            self.require("cropped")
            spectrum, fy, fx = fourier_spectrum(
                self.crops[key], window=payload.get("window", "true") == "true"
            )
            array = np.log1p(np.abs(spectrum))
            extra = {"fy": fy.tolist(), "fx": fx.tolist()}
            minimum = float(payload.get("min_frequency", 0.025))
            if not 0 <= minimum < 0.5:
                raise ValueError("Candidate minimum frequency must be in [0, 0.5).")
            amplitude = np.abs(spectrum)
            FY, FX = np.meshgrid(fy, fx, indexing="ij")
            # Match notebook 06: local maxima, one half-plane, exclude the center.
            candidates = (
                (amplitude == maximum_filter(amplitude, size=5, mode="wrap"))
                & (amplitude > 0)
                & (np.hypot(FY, FX) > minimum)
                & ((FY > 0) | ((FY == 0) & (FX > 0)))
            )
            positions = np.argwhere(candidates)
            order = np.argsort(-amplitude[candidates], kind="stable")[:10]
            extra["peaks"] = [
                {
                    "rank": rank,
                    "iy": int(iy),
                    "ix": int(ix),
                    "fy": float(fy[iy]),
                    "fx": float(fx[ix]),
                    "period_pixels": float(1 / np.hypot(fy[iy], fx[ix])),
                    "amplitude": float(amplitude[iy, ix]),
                }
                for rank, (iy, ix) in enumerate(positions[order], 1)
            ]
        elif kind in {"mask", "background", "gain"}:
            self.require("processed")
            array = {
                "mask": self.ff[key].mask,
                "background": self.flat[key].background,
                "gain": self.flat[key].gain,
            }[kind]
        elif kind == "linear_baseline":
            self.require("complete")
            if key not in self.baselines:
                return {"available": False}
            array = self.baselines[key].baseline
        else:
            arrays = self.stage_arrays(key)
            if kind not in arrays:
                raise ValueError("Unknown image stage.")
            array = arrays[kind]
            if array is None:
                return {"available": False}
            limits = self.stage_display_limits(arrays, kind, low, high)
        if payload.get("stats_only") in (True, "true", "1"):
            finite = array[np.isfinite(array)]
            return {"available": True,
                    "data_min": float(finite.min()) if finite.size else None,
                    "data_max": float(finite.max()) if finite.size else None}
        if payload.get("cnr_background_source") == "analyte_free":
            self.require("absorbed")
            if self.r0_roi is not None:
                extra["analyte_free_roi"] = asdict(self.r0_roi)
            else:
                extra["cell_free_pixels"] = self.r0_pixels[key].tolist()
        method = payload.get("r0_method")
        if kind == "rolling" and method in ("cellpose", "robust", "saved", "brightest", "darkest", "rectangle"):
            search = roi_from(json.loads(payload["r0_search_roi"])) if payload.get("r0_search_roi") else None
            statistic = payload.get("r0_statistic", "median" if method in ("robust", "cellpose") else "mean")
            masks = {}
            try:
                if method == "saved":
                    masks = self.r0_masks.get(key[0], {})
                    self.require("absorbed")
                    pixels = self.r0_pixels[key]
                    row = next(r for r in self.r0_records if (r["pattern"], r["wavenumber"]) == key)
                    statistic = row["statistic"]
                    extra.update(reference_wavenumber=row["reference_wavenumber"],
                                 reference_warning=row["reference_warning"])
                elif method in ("robust", "cellpose"):
                    settings = json.loads(payload.get("r0_options", "{}"))
                    if method == "cellpose":
                        opts = self.cellpose_options(settings)
                        with self._segment_references([key[0]], opts):
                            pixels, warning = self.robust_pixels(key[0], opts, search, masks)
                            self._progress_step(1, 1)
                    else:
                        opts = self.robust_options(settings)
                        pixels, warning = self.robust_pixels(key[0], opts, search, masks)
                    extra.update(reference_wavenumber=" + ".join(map(str, opts["selection_bands"])),
                                 reference_warning=warning)
                elif method == "rectangle":
                    if search is None:
                        raise ValueError("Draw a reference rectangle.")
                    crop_image(array, search, copy=False)
                    yy, xx = np.mgrid[search.y_min:search.y_max, search.x_min:search.x_max]
                    pixels = np.column_stack((yy.ravel(), xx.ravel()))
                else:
                    wn = integer(payload.get("r0_reference_band", self.bands[0]), "Reference wavenumber")
                    if (key[0], wn) not in self.flat:
                        raise ValueError("Choose a processed reference wavenumber.")
                    pixels = select_cell_free_pixels(self.flat[key[0], wn].corrected, method,
                                                     payload.get("r0_count", 1), search)
                    extra["reference_wavenumber"] = wn
                reference = array[tuple(pixels.T)]
                extra.update(cell_free_r0=reference_statistic(reference, statistic),
                             reference_statistic=statistic, reference_count=len(pixels))
                if method != "rectangle" and not (method == "saved" and self.r0_roi is not None):
                    extra["cell_free_pixels"] = pixels.tolist()
            except ValueError as exc:
                if method not in ("robust", "cellpose", "rectangle"):
                    raise
                # Keep the image available for drawing a new search rectangle.
                extra["reference_warning"] = str(exc)
            extra.update(cell_overlay(masks))
        png, lo, hi = render_processing_png(
            array, payload,
            low=low,
            high=high,
            limits=limits,
        )
        return {
            "available": True,
            "png": base64.b64encode(png).decode(),
            "width": array.shape[1],
            "height": array.shape[0],
            "vmin": lo,
            "vmax": hi,
            "kind": kind,
            **extra,
        }

    def timelapse(self, payload):
        self.require("complete")
        wn = integer(payload["wavenumber"], "Wavenumber")
        kind = payload.get("kind", "baseline")
        if kind not in STAGES:
            raise ValueError("Unknown timelapse stage.")
        if kind == "reflectance" and not self.has_gold:
            raise ValueError("Reflectance was skipped; choose a raw-intensity stage.")
        start, end = int(payload.get("start", 0)), int(payload.get("end", 10**12))
        stride = integer(payload.get("stride", 1), "Pattern stride")
        if stride < 1:
            raise ValueError("Pattern stride must be positive.")
        if start > end:
            raise ValueError("Start pattern must not exceed end pattern.")
        rows = self.qc[
            (self.qc.wavenumber == wn)
            & (self.qc.frame >= start)
            & (self.qc.frame <= end)
            & ((self.qc.frame - start) % stride == 0)
        ]
        if payload.get("skip_invalid"):
            rows = rows[rows.frame_valid]
        rows = rows.sort_values("frame")
        # Use all discovered bands/patterns, before playback range or QC filtering.
        # The earliest file timestamp represents the start of each acquisition.
        starts = {}
        for frame, group in self.dataset.groupby("frame"):
            finite = group[np.isfinite(group.created_timestamp)]
            if not finite.empty:
                first = finite.loc[finite.created_timestamp.idxmin()]
                starts[int(frame)] = (float(first.created_timestamp), first.timestamp_source)
        frames = []
        arrays = []
        for row in rows.itertuples(index=False):
            a = self.stage_arrays((row.pattern, wn))[kind]
            if a is not None:
                arrays.append(a)
                timestamp, source = starts.get(int(row.frame), (None, None))
                previous = frames[-1]["timestamp"] if frames else None
                dt = timestamp - previous if timestamp is not None and previous is not None else None
                if frames:
                    frames[-1]["hold_slots"] = (int(row.frame) - frames[-1]["frame"]) // stride
                frames.append(
                    {
                        "pattern": row.pattern,
                        "timestamp": timestamp,
                        "timestamp_source": source,
                        "dt_seconds": dt,
                        "frame": int(row.frame),
                        "hold_slots": 1,
                        "valid": bool(row.frame_valid),
                    }
                )
        if not frames:
            raise ValueError("No processed frames are available for this selection.")
        low, high = float(payload.get("low", 0)), float(payload.get("high", 100))
        if not 0 <= low < high <= 100:
            raise ValueError("Contrast percentiles must satisfy 0 <= low < high <= 100.")
        # Pool only frames actually included, at this one band and stage.
        limits = display_limits(self.limits(arrays, low, high), payload)
        for f, a in zip(frames, arrays):
            f["vmin"], f["vmax"] = limits
            png, _, _ = render_data_png(a, limits=limits,
                                        cmap=display_colormap(payload.get("cmap", "inferno")))
            f["png"] = base64.b64encode(png).decode()
            f["width"], f["height"] = a.shape[1], a.shape[0]
            f["elapsed_seconds"] = (
                f["timestamp"] - frames[0]["timestamp"]
                if f["timestamp"] is not None and frames[0]["timestamp"] is not None
                else None
            )
        extrema = []
        for frame, array in zip(frames, arrays):
            finite = array[np.isfinite(array)]
            if finite.size:
                extrema.append((frame['pattern'], float(finite.min()), float(finite.max())))
        if extrema:
            minimum = min(row[1] for row in extrema)
            maximum = max(row[2] for row in extrema)
            min_patterns = ', '.join(row[0] for row in extrema if row[1] == minimum)
            max_patterns = ', '.join(row[0] for row in extrema if row[2] == maximum)
            extrema_label = f"Data extrema · Max value {maximum:.4f}: {max_patterns} · Min value {minimum:.4f}: {min_patterns}"
        else:
            extrema_label = "Data extrema: no finite values"
        self.last_video = {
            "stride": stride,
            "cmap": payload.get("cmap", "inferno"),
            "colorbar_zero": payload.get("colorbar_zero") in (True, "true", "1"),
            "processing_basis": "reflectance" if self.has_gold else "raw_intensity",
            "extrema_label": extrema_label,
            "baseline_applied": self.baseline_enabled.get(wn, False),
            "video_id": uuid.uuid4().hex,
            "version": self.version,
            "frames": frames,
            "wavenumber": wn,
            "kind": kind,
            "low": low,
            "high": high,
            "vmin": frames[0]["vmin"],
            "vmax": frames[0]["vmax"],
            "scale_policy": "same_stage_video_frames",
        }
        return self.last_video

    def restore_project(self, data, *, external=None, mode="reproduce"):
        """Recompute in isolation, then atomically replace the current session."""
        self.set_progress(status="Starting reproduction", unit="steps", completed=0, total=7,
                          started=time.monotonic(), ended=None)
        try:
            restored, _report = reproduce(data, self.set_progress, external=external, mode=mode)
        except Exception:
            self.set_progress(status="Reproduction failed", ended=time.monotonic())
            raise
        self.adopt(restored)
        self.set_progress(status="Settings loaded; processing not yet run" if mode == "apply" else "Reproduction complete", completed=7, total=7, ended=time.monotonic())
        return self.applied_state() if mode == "apply" else self.restored_state()

    def adopt(self, other):
        old_inputs = [getattr(self, key, None) for key in ("_reproduction_inputs", "_uploaded_inputs")]
        version = self.version + 1
        for key, value in other.__dict__.items():
            if key not in {"lock", "progress_lock", "progress", "version", "segmentation"}:
                setattr(self, key, value)
        self.version = version
        for work in old_inputs:
            if work is not None:
                work.cleanup()

    def applied_state(self):
        saved = self._applied_configuration
        meta = saved['configuration']
        gold = {k:v for k,v in meta.get("gold_config",{}).items()
                if k not in ("rois","overrides","reference_pattern","manual_sides")}
        if gold.get("method") in ("manual", "automatic"):
            gold.update(tracking="auto", selection="independent",
                        reference_pattern=self.patterns[0], reference_band=self.bands[0])
        return {**self.restored_state(), 'applied_settings': True,
                'has_gold': meta['has_gold_patch_reference'], 'n_pixels': meta['n_reference_pixels'] or 0,
                'gold_config': gold,
                'qc_settings': meta['qc_settings'], 'parameters': saved['processing'],
                'r0_selection': {k: v for k, v in meta['cell_free_selection'].items() if k in ('method', 'count', 'statistic', 'polarity', 'minimum_pixels', 'selection_bands', 'exclude_interiors', 'closing_radius', 'boundary_margin', 'model', 'device', 'diameter', 'min_size', 'flow_threshold', 'cellprob_threshold')},
                'discovery': self.discovery_state()}

    def restored_state(self):
        return {**self.status(), "path": str(self.path), "qc": self.qc.drop(columns="path").to_dict(orient="records"),
                "r0": self.r0_records, "cnr": self.cnr_records, "cnr_rois": self.cnr_rois,
                "parameters": self.parameters, "n_pixels": self.n_pixels, "qc_settings": self.qc_settings,
                "gold_config": self.gold_config, "gold_positions": self.gold_positions,
                "drift": self.drift, "on_rois": {p: asdict(r) for p, r in self.on_rois.items()},
                "report": self.reproduction_report, "spectrum": self.spectrum_project,
                "discovery": self.discovery_state()}

    def export(self, options=None):
        self.require("complete")
        options = export_options(options)
        buffer = io.BytesIO()
        metadata = {
            "source": str(self.path),
            "has_gold_patch_reference": self.has_gold,
            "processing_basis": "reflectance" if self.has_gold else "raw_intensity",
            "normalization_formula": ("R = I_raw / I_gold; see gold_config and gold_statistics"
                                      if self.gold_positions else "R = I_raw / mean(brightest N raw pixels per image)" if self.has_gold else None),
            "gold_config": self.gold_config,
            "gold_positions": self.gold_positions,
            "gold_statistics": [{"pattern":p,"wavenumber":w,**stats} for (p,w),stats in self.gold_stats.items()],
            "absorbance_formula": f"-log10(corrected signal / {self.r0_selection.get('statistic', 'mean')}(analyte-free corrected signal))",
            "centers_and_references": self.mapping,
            "baseline_enabled": self.baseline_enabled,
            "patterns": self.patterns,
            "processed_wavenumbers": self.bands,
            "n_reference_pixels": self.n_pixels if not self.gold_positions or self.n_pixels else None,
            "gold_pixel_count_policy": "See gold_statistics per image for actual selected counts. N applies only to brightest-N selection." if self.has_gold else None,
            "on_ms_roi": asdict(self.on_roi),
            "on_ms_rois_by_pattern": {p: asdict(r) for p, r in self.on_rois.items()},
            "drift_correction": self.drift,
            "cell_free_roi_local": asdict(self.r0_roi) if self.r0_roi else None,
            "cell_free_selection": self.r0_selection,
            "roi_coordinates": "half-open pixel coordinates; analyte-free and CNR ROIs local to on-MS crop",
            "processing": self.parameters,
            "qc_settings": self.qc_settings,
            "r0": self.r0_records,
            "baseline_method": "pixelwise unweighted linear least squares; two references give interpolation",
            "cnr_rois": self.cnr_rois,
            "cnr_formula": "abs(mean(target)-mean(background))/std(background,ddof=1)",
            "cnr_contrast": {
                "method": "clip_to_display_limits; no RGB conversion or quantization",
                "scope": "Percentiles are calculated independently for each image.",
                "scale_policy": self.cnr_scale_policy,
                "default": "0–100: no clipping of finite values",
                "interpretation": "Display-adjusted CNR; clipping can reduce background noise and inflate CNR.",
                "records": self.cnr_records,
            },
            "timestamp": datetime.now().astimezone().isoformat(),
            "flat_reference_levels": [
                {"pattern": k[0], "wavenumber": k[1], "level": f.reference_level}
                for k, f in self.flat.items()
            ],
        }
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr(
                "metadata.json",
                json.dumps(clean_json(metadata), indent=2, allow_nan=False),
            )
            if options["tables"] and self.gold_stats:
                rows = [{"pattern":p,"wavenumber":w,"region":side,**values}
                        for (p,w),stats in self.gold_stats.items() for side,values in stats.items()]
                z.writestr(
                    "gold_statistics.csv", pd.DataFrame(rows).to_csv(index=False)
                )
            if options["tables"]:
                z.writestr("quality_control.csv", self.qc.to_csv(index=False))
                rows = [
                    {
                        "pattern": p,
                        "wavenumber": w,
                        "iterations": v.iterations,
                        "converged": v.converged,
                        "effective_height": v.effective_height,
                        "bright_outliers_replaced": v.bright_outliers_replaced,
                        "gain_min": np.nanmin(v.gain),
                        "gain_max": np.nanmax(v.gain),
                        "invalid_pixels": int((~v.valid_mask).sum()),
                    }
                    for (p, w), v in self.flat.items()
                ]
                z.writestr(
                    "flat_field_diagnostics.csv", pd.DataFrame(rows).to_csv(index=False)
                )
            if options["tables"]:
                z.writestr(
                    "r0_summary.csv", pd.DataFrame(self.r0_records).to_csv(index=False)
                )
            if options["tables"] and self.cnr_records:
                z.writestr(
                    "cnr_summary.csv",
                    pd.DataFrame(self.cnr_records).to_csv(index=False),
                )
            for key in self.crops:
                folder = f"{key[0]}/{key[1]}cm-1"
                arrays = result_arrays(self, key)
                if self.has_gold:
                    gold_coordinates = io.StringIO()
                    np.savetxt(gold_coordinates, self.gold_pixels[key], fmt="%d", delimiter=",", header="y_full_raw,x_full_raw", comments="")
                    z.writestr(f"{folder}/{result_filename('gold_reference_pixels')}", gold_coordinates.getvalue())
                pixels = self.r0_pixels[key]
                coordinates = io.StringIO()
                np.savetxt(
                    coordinates,
                    pixels,
                    fmt="%d",
                    delimiter=",",
                    header="y,x",
                    comments="",
                )
                z.writestr(f"{folder}/{result_filename('cell_free_pixels')}", coordinates.getvalue())
                for name, array in arrays.items():
                    if array is not None and (name in options["stages"] or (options["auxiliary"] and name in AUXILIARY)):
                        output = io.StringIO()
                        np.savetxt(output, array, delimiter=",", fmt="%d" if name.endswith("mask") and name != "fourier_mask" else "%.18e")
                        z.writestr(f"{folder}/{result_filename(name)}", output.getvalue())
            write_project(z, self, metadata, clean_json, options)
        return buffer.getvalue()


STATE = ProcessingState()


class ComparisonSession:
    """Independent datasets, addressed explicitly; the original session is retained."""

    def __init__(self):
        self.lock = threading.RLock()
        self.datasets = {"default": STATE}
        self.names = {"default": "Single dataset"}

    def get(self, dataset_id="default"):
        with self.lock:
            if dataset_id not in self.datasets:
                raise ValueError("Unknown dataset. Import this folder again.")
            return self.datasets[dataset_id]

    def add(self, payload):
        dataset = ProcessingState()
        discovered = dataset.discover({"path": payload["path"]})
        dataset_id = uuid.uuid4().hex
        name = str(payload.get("name", "")).strip() or dataset.path.parent.name + "/" + dataset.path.name
        with self.lock:
            self.datasets[dataset_id] = dataset
            self.names[dataset_id] = name
        return {"id": dataset_id, "name": name, "path": str(dataset.path), "discovery": discovered}

    def register(self, dataset, name):
        dataset_id = uuid.uuid4().hex
        with self.lock:
            self.datasets[dataset_id] = dataset
            self.names[dataset_id] = name or "Imported dataset"
        return {"id": dataset_id, "name": self.names[dataset_id], "path": str(dataset.path),
                "reproduced": dataset.stage == "complete"}

    def rename(self, payload):
        dataset_id, name = payload.get("id"), payload.get("name")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 160:
            raise ValueError("Enter a dataset name between 1 and 160 characters.")
        with self.lock:
            self.get(dataset_id)
            self.names[dataset_id] = name.strip()
            return {"id": dataset_id, "name": self.names[dataset_id]}

    def remove(self, payload):
        dataset_id = payload.get("id")
        if dataset_id == "default":
            raise ValueError("The single-dataset session cannot be removed from comparison.")
        with self.lock:
            dataset = self.get(dataset_id)
            if not dataset.lock.acquire(blocking=False):
                raise ValueError("This dataset is busy. Wait for processing to finish before removing it.")
            try:
                for key in ("_uploaded_inputs", "_reproduction_inputs"):
                    work = getattr(dataset, key, None)
                    if work is not None:
                        work.cleanup()
                        setattr(dataset, key, None)
                if dataset.segmentation.project:
                    dataset.segmentation.project.close()
                del self.datasets[dataset_id]
                del self.names[dataset_id]
            finally:
                dataset.lock.release()
        return {"id": dataset_id, "removed": True}

    def import_projects(self, data, name="", *, external=None, mode="reproduce"):
        from ui.reproduction import project_members
        ready = []
        try:
            for label, package in project_members(data, name):
                dataset, _report = reproduce(package, external=external, mode=mode)
                ready.append((dataset, label))
        except Exception:
            for dataset, _ in ready:
                dataset._reproduction_inputs.cleanup()
            raise
        # Register only after every dataset in the bundle has reproduced successfully.
        with self.lock:
            return {"datasets": [self.register(dataset, label) for dataset, label in ready]}

    def info(self, ids):
        result = []
        for dataset_id in ids:
            dataset = self.get(dataset_id)
            with dataset.lock:
                result.append({"id": dataset_id, "name": self.names[dataset_id],
                    **dataset.status(), "parameters": dataset.parameters,
                    "n_pixels": getattr(dataset, "n_pixels", None),
                    "gold_config": {k:v for k,v in dataset.gold_config.items()
                                    if k not in ("rois","overrides","reference_pattern","reference_band","manual_sides")},
                    "qc_settings": getattr(dataset, "qc_settings", {}),
                    "cnr": dataset.cnr_records, "cnr_rois": dataset.cnr_rois})
        return result

    def export(self, ids, options=None):
        if len(set(ids)) < 2:
            raise ValueError("Choose at least two datasets.")
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for index, dataset_id in enumerate(dict.fromkeys(ids), 1):
                dataset = self.get(dataset_id)
                with dataset.lock:
                    archive.writestr(f"dataset_{index}/results.zip", dataset.export(options))
            archive.writestr("datasets.json", json.dumps(clean_json(self.info(ids)), indent=2, allow_nan=False))
        return output.getvalue()


COMPARISON = ComparisonSession()


class Handler(BaseHTTPRequestHandler):
    """Serve only explicit frontend assets and local processing API routes."""

    def log_message(self, *_):
        pass

    def send(self, data, content_type="application/json", status=200):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def json(self, data, status=200):
        self.send(json.dumps(clean_json(data), allow_nan=False).encode(), status=status)

    def do_GET(self):
        url = urlparse(self.path)
        assets = {
            "/": ("index.html", "text/html; charset=utf-8"),
            "/lifecycle.js": ("lifecycle.js", "text/javascript; charset=utf-8"),
            "/spatial.js": ("spatial.js", "text/javascript; charset=utf-8"),
            "/adaptive.js": ("adaptive.js", "text/javascript; charset=utf-8"),
            "/gold.js": ("gold.js", "text/javascript; charset=utf-8"),
            "/app.js": ("app.js", "text/javascript; charset=utf-8"),
            "/styles.css": ("styles.css", "text/css; charset=utf-8"),
            "/segmentation": ("../static_tracking/index.html", "text/html; charset=utf-8"),
            "/truth.js": ("../static_tracking/truth.js", "text/javascript; charset=utf-8"),
            "/truth.css": ("../static_tracking/truth.css", "text/css; charset=utf-8"),
            "/cell-quality.js": ("../static_tracking/quality.js", "text/javascript; charset=utf-8"),
            "/segmentation.js": ("../static_tracking/app.js", "text/javascript; charset=utf-8"),
            "/compare": ("compare.html", "text/html; charset=utf-8"),
            "/compare.js": ("compare.js", "text/javascript; charset=utf-8"),
            "/line_profile.js": ("line_profile.js", "text/javascript; charset=utf-8"),
            "/pixel_axes.js": ("pixel_axes.js", "text/javascript; charset=utf-8"),
            "/image_tools.js": ("image_tools.js", "text/javascript; charset=utf-8"),
            "/project_options.js": ("project_options.js", "text/javascript; charset=utf-8"),
            "/incubator.js": ("incubator.js", "text/javascript; charset=utf-8"),
            "/ftir.js": ("ftir.js", "text/javascript; charset=utf-8"),
            "/uploads.js": ("uploads.js", "text/javascript; charset=utf-8"),
        }
        try:
            if url.path in assets:
                name, mime = assets[url.path]
                return self.send((STATIC / name).read_bytes(), mime)
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path == "/api/comparison-info":
                return self.json(COMPARISON.info(query.get("ids", "").split(",")))
            if url.path == "/api/comparison-export":
                return self.send(COMPARISON.export(query.get("ids", "").split(","), json.loads(query["options"]) if "options" in query else None), "application/zip")
            session = COMPARISON.get(query.get("dataset", "default"))
            if url.path == "/api/process-progress":
                return self.json(session.processing_progress())
            with session.lock:
                if url.path == "/api/status":
                    return self.json(session.status())
                if url.path == "/api/bootstrap":
                    if session.stage == "configured" and session._applied_configuration:
                        return self.json({"kind": "reproduced", "state": session.applied_state()})
                    if session.stage == "complete":
                        return self.json({"kind": "reproduced", "state": session.restored_state()})
                    session.require("discovered")
                    return self.json({"kind": "raw", "state": session.discovery_state()})
                if url.path == "/api/signal-trends":
                    return self.json(session.signal_trends(query))
                if url.path == "/api/image":
                    return self.json(
                        session.image({k: v[0] for k, v in parse_qs(url.query).items()})
                    )
                if url.path == "/api/export":
                    data = session.export(json.loads(query["options"]) if "options" in query else None)
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header(
                        "Content-Disposition",
                        'attachment; filename="qcl-processing.zip"; filename*=UTF-8\'\'' + quote(zip_filename(query.get('filename')), safe=''),
                    )
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
            self.json({"error": "Not found"}, 404)
        except (ValueError, KeyError, RuntimeError, OSError) as exc:
            self.json({"error": str(exc)}, 400)

    def do_POST(self):
        # Browser cross-origin writes are rejected; normal same-origin calls work.
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).netloc != self.headers.get("Host"):
            return self.json({"error": "Cross-origin request rejected."}, 403)
        try:
            length = int(self.headers.get("Content-Length", 0))
            url = urlparse(self.path)
            if url.path.startswith("/api/segmentation/"):
                if self.headers.get("X-QCL") != "tracking":
                    return self.json({"error": "Invalid segmentation request."}, 403)
                session = COMPARISON.get(parse_qs(url.query).get("dataset", ["default"])[0])
                path = url.path.removeprefix("/api/segmentation")
                limit = MAX_UPLOAD if path in ("/project", "/resume", "/spectra") else 32 * 1024**2 if path in ("/save-session", "/quality/start", "/quality/csv", "/movie") else 2**31 if path in ("/masks", "/masks-z-as-time", "/static-import") else 1_000_000
                if not 0 < length <= limit:
                    raise ValueError("Invalid upload size. Project ZIPs must be at most 1 GiB.")
                with session.lock:
                    if path == "/project":
                        return self.json(session.segmentation.upload(self.rfile, length))
                    data, mime = session.segmentation.request(
                        session, path, self.rfile.read(length), self.headers.get("X-Stack")
                    )
                return self.json(data) if mime == "application/json" else self.send(data, mime)
            if url.path in {"/api/upload-csv", "/api/datasets/upload-csv"}:
                imported = streamed_raw_upload(self.rfile, length)
                if url.path == "/api/datasets/upload-csv":
                    return self.json(COMPARISON.register(imported, imported.import_name))
                session = COMPARISON.get(parse_qs(url.query).get("dataset", ["default"])[0])
                with session.lock:
                    session.adopt(imported)
                    return self.json(session.discovery_state())
            if url.path in {"/api/reproduce", "/api/datasets/reproduce"}:
                import tempfile
                if not 0 < length <= MAX_UPLOAD:
                    raise ValueError("Selected ZIP must be no larger than 1 GiB.")
                with tempfile.TemporaryFile() as upload:
                    copy_upload(self.rfile, upload, length)
                    upload.seek(0)
                    query = {k: v[0] for k, v in parse_qs(url.query).items()}
                    external = COMPARISON.get(query['raw_dataset']) if query.get('raw_dataset') else None
                    mode = query.get('mode', 'reproduce')
                    if url.path == "/api/datasets/reproduce":
                        name = parse_qs(url.query).get("name", [""])[0]
                        return self.json(COMPARISON.import_projects(upload, name, external=external, mode=mode))
                    session = COMPARISON.get(parse_qs(url.query).get("dataset", ["default"])[0])
                    with session.lock:
                        return self.json(session.restore_project(upload, external=external, mode=mode))
            if url.path in {"/api/upload-data", "/api/datasets/upload"}:
                if not 0 < length <= MAX_UPLOAD:
                    raise ValueError("Selected upload must be no larger than 1 GiB.")
                data = self.rfile.read(length)
                if len(data) != length:
                    raise ValueError("Incomplete file upload.")
                if url.path in {"/api/upload-data", "/api/datasets/upload"}:
                    imported, _discovered = raw_upload(data, self.headers.get("Content-Type", ""))
                    if url.path == "/api/datasets/upload":
                        return self.json(COMPARISON.register(imported, imported.import_name))
                    session = COMPARISON.get(parse_qs(url.query).get("dataset", ["default"])[0])
                    with session.lock:
                        session.adopt(imported)
                        return self.json(session.discovery_state())
            if not 0 < length <= 1_000_000:
                raise ValueError("Invalid request size.")
            payload = json.loads(self.rfile.read(length))
            if url.path == "/api/browser-session":
                lifecycle = getattr(self.server, 'browser_lifecycle', None)
                if lifecycle:
                    lifecycle.update(payload.get('client'), payload.get('leaving') is True)
                return self.json({'enabled': lifecycle is not None,
                                  'stopping': bool(lifecycle and lifecycle.stopping)})
            url = urlparse(self.path)
            if url.path == "/api/choose-folder":
                return self.json({"path": choose_local_folder()})
            if url.path == "/api/import-local":
                imported = ProcessingState()
                imported.discover(payload)
                session = COMPARISON.get(parse_qs(url.query).get("dataset", ["default"])[0])
                with session.lock:
                    session.adopt(imported)
                    return self.json(session.discovery_state())
            if url.path == "/api/datasets":
                return self.json(COMPARISON.add(payload))
            if url.path == "/api/datasets/rename":
                return self.json(COMPARISON.rename(payload))
            if url.path == "/api/datasets/remove":
                return self.json(COMPARISON.remove(payload))
            session = COMPARISON.get(parse_qs(url.query).get("dataset", ["default"])[0])
            if url.path in ("/api/cancel-spatial", "/api/cancel-reference"):
                session.cancel_event.set()
                return self.json({"requested": True})
            if url.path == "/api/export-video":
                with session.lock:
                    video = session.last_video
                    if not video or video['video_id'] != payload.get('video_id') or video['version'] != session.version:
                        raise ValueError("Rebuild the current video before exporting.")
                data = encode_video(
                    video, float(payload['fps']), payload['labels'],
                    flip_horizontal=payload.get('flip_horizontal', False),
                    flip_vertical=payload.get('flip_vertical', False),
                )
                return self.send(data, "video/mp4")
            routes = {
                "/api/discover": session.discover,
                "/api/raw-inspection": session.raw_inspection,
                "/api/raw-roi-spectrum": session.raw_roi_spectrum,
                "/api/save-spectrum": session.save_spectrum,
                "/api/roi-spectrum-sg": session.smooth_roi_spectrum,
                "/api/roi-spectrum-filter": session.filter_roi_spectrum,
                "/api/configure": session.configure,
                "/api/gold-preview": session.gold_preview,
                "/api/normalize": session.normalize,
                "/api/crop": session.crop,
                "/api/crop-preview": session.crop_plan,
                "/api/process": session.process,
                "/api/inspect-fft": lambda p: session.spatial_job(p, inspection=True),
                "/api/validate-spatial": session.spatial_job,
                "/api/preview": session.preview,
                "/api/recommend-cutoff": session.cutoff_recommendation,
                "/api/calculate": session.calculate,
                "/api/baseline": session.correct_baseline,
                "/api/cnr": session.cnr,
                "/api/background-stats": session.background_stats,
                "/api/line-profile": session.line_profile,
                "/api/baseline-pixel": session.baseline_pixel,
                "/api/timelapse": session.timelapse,
            }
            if url.path not in routes:
                return self.json({"error": "Not found"}, 404)
            with session.lock:
                self.json(routes[url.path](payload))
        except (ValueError, KeyError, RuntimeError, OSError, TypeError, zipfile.BadZipFile, EOFError, IndexError, AttributeError, OverflowError) as exc:
            self.json({"error": str(exc)}, 400)


def main():
    parser = argparse.ArgumentParser(description="QCL processing workbench")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    from ui.browser_lifecycle import BrowserLifecycle
    server.browser_lifecycle = BrowserLifecycle(server.shutdown)
    url = f"http://127.0.0.1:{args.port}"
    print(f"QCL processing workbench: {url}", flush=True)
    print("Export before closing. Closing the last UI tab stops the server after 10 seconds.", flush=True)
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.browser_lifecycle.close()
        server.server_close()


if __name__ == "__main__":
    main()
