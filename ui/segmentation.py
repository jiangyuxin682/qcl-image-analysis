"""Build independent segmentation snapshots from committed arrays or project ZIPs."""

import io
import json
import tempfile
import uuid
from dataclasses import asdict
from types import SimpleNamespace

import numpy as np

from qcl_analysis.cropping import crop_image
from qcl_analysis.io import load_qcl_csv
from qcl_analysis.roi import ROI
from ui.app_tracking import Workspace, workspace_request
from ui.reference_cellpose import runner
from ui.reproduction import (
    STAGES,
    array_fingerprint,
    read_raw_array,
    reproduce,
    result_candidates,
    validated_archive,
)
from ui.static_artefacts import MIN_FRAMES, StaticMap, confirmed, peaks
from ui.uploads import copy_upload


def frame_info(row):
    return {
        "pattern": str(row["pattern"]),
        "frame": int(row["frame"]),
        "created_timestamp": float(row["created_timestamp"]),
    }


def current_sources(state):
    if not state.crops:
        return {}
    result = {}
    for band in state.bands:
        rows = state.qc[state.qc.wavenumber == band].sort_values("frame")
        if rows.empty:
            continue
        first = state.stage_arrays((rows.iloc[0].pattern, band))
        for stage in STAGES:
            if first[stage] is not None:
                result.setdefault(stage, []).append(int(band))
    return result


class Project:
    """Retain a single validated archive. Decode bands on demand for the selected stage."""

    def __init__(self, stream, size):
        self.file = tempfile.TemporaryFile()  # noqa: SIM115 - owned until project replacement
        self.id = uuid.uuid4().hex
        self.restored = None
        self.entries = {}
        self.sources = {}
        self.raw_checks = None
        self.external = None
        self.folder = None
        try:
            copy_upload(stream, self.file, size)
            self.archive = validated_archive(self.file)
            self.index()
        except Exception:
            self.close()
            raise

    def close(self):
        if hasattr(self, "archive"):
            self.archive.close()
        self.file.close()
        if self.restored is not None:
            self.restored._reproduction_inputs.cleanup()

    def index(self):
        recipe = json.loads(self.archive.read("recipe.json"))
        files = set(self.archive.namelist())
        grouped = self.inputs = {}
        self.rois = recipe["configuration"].get("on_ms_rois_by_pattern", {})
        patterns = set(recipe["configuration"]["patterns"])
        for row in recipe["inputs"]:
            grouped.setdefault(int(row["wavenumber"]), []).append(row)
        if not grouped or not patterns:
            raise ValueError("No image inputs in the project.")
        self.embedded = all(row.get("file") in files for row in recipe["inputs"])
        for band, rows in sorted(grouped.items()):
            rows.sort(key=lambda r: r["frame"])
            if (
                len(rows) != len(patterns)
                or {r["pattern"] for r in rows} != patterns
                or len({r["frame"] for r in rows}) != len(rows)
            ):
                raise ValueError("Inconsistent project pattern or frame order.")
            rows = [frame_info(row) for row in rows]
            for stage in STAGES:
                names = []
                for row in rows:
                    folder = f"{row['pattern']}/{band}cm-1"
                    name = next(
                        (
                            path
                            for path in result_candidates(folder, stage)
                            if path in files
                        ),
                        None,
                    )
                    if not name:
                        break
                    names.append(name)
                if len(names) == len(rows):
                    self.entries[stage, band] = rows, names
                    self.sources.setdefault(stage, []).append(band)
        if not self.sources and self.embedded:
            self.restore()

    def restore(self, external=None):
        restored, report = reproduce(self.file, external=external)
        if report["status"] == "mismatch":
            restored._reproduction_inputs.cleanup()
            raise ValueError("Reproduction mismatch. Inspect the project in Section 1.")
        if self.restored is not None:
            self.restored._reproduction_inputs.cleanup()
        self.restored = restored
        self.sources = current_sources(restored)

    def info(self):
        return {
            "id": self.id,
            "sources": self.sources,
            "recomputed": self.restored is not None,
            "hasRaw": self.embedded
            or bool(self.sources.get("raw"))
            or self.folder is not None,
            "folder": self.folder,
            "inputCount": sum(map(len, self.inputs.values())),
        }

    def check_raw(self, paths=None):
        """Validate the original numeric values before applying committed crops.

        Retain peak evidence only. The archive's source paths are never opened.
        """

        def cropped(row, wave):
            name = row["pattern"]
            key = (name, wave)
            if paths is not None:
                if key not in paths:
                    raise ValueError(
                        f"Missing {name}/lineScan_{wave}_0invcm.csv. Choose the matching experiment folder."
                    )
                array = load_qcl_csv(paths[key])
            else:
                array = read_raw_array(self.archive.read(row["file"]), row["shape"])
            fingerprint = row.get("fingerprint")
            if paths is not None and not fingerprint:
                raise ValueError(
                    "This ZIP lacks raw fingerprints. Choose processed images only."
                )
            if list(array.shape) != row["shape"] or (
                fingerprint and array_fingerprint(array) != fingerprint
            ):
                raise ValueError(
                    f"Raw image differs from the ZIP at {name}, {wave} cm⁻¹. Choose the original folder."
                )
            if name not in self.rois:
                raise ValueError(f"Missing saved crop for {name}.")
            return crop_image(array, ROI(**self.rois[name]))

        result = {}
        for wave, rows in self.inputs.items():
            data = stack_arrays(rows, (cropped(row, wave) for row in rows))
            result[wave] = (frame_keys(rows), data.shape, peaks(data))
            del data
        return result

    def attach(self, path):
        from ui.app_processing import discover_files

        if self.embedded or any(stage == "raw" for stage, _ in self.entries):
            raise ValueError("The project already includes raw images.")
        folder, dataset = discover_files(path)
        if not self.entries:
            self.restore(SimpleNamespace(dataset=dataset))
        else:
            paths = {
                (r.pattern, int(r.wavenumber)): r.path
                for r in dataset.itertuples(index=False)
            }
            self.raw_checks = self.check_raw(paths)
            self.external = SimpleNamespace(dataset=dataset)
        self.folder = str(folder)
        self.id = uuid.uuid4().hex
        return self.info()

    def read(self, stage, band):
        rows, names = self.entries[stage, band]
        return rows, (
            np.loadtxt(io.BytesIO(self.archive.read(name)), delimiter=",", ndmin=2)
            for name in names
        )


def frame_keys(rows):
    return [(r["pattern"], int(r["frame"])) for r in rows]


def read_band(state, project, stage, band):
    if state is None:
        rows, arrays = project.read(stage, band)
    else:
        table = state.qc[state.qc.wavenumber == band].sort_values("frame")
        rows = [frame_info(row) for row in table.to_dict("records")]
        arrays = (state.stage_arrays((row["pattern"], band))[stage] for row in rows)
    return rows, stack_arrays(rows, arrays)


def capture_reference(w, state, project, sources):
    """Keep aligned analysis channels separate from inference inputs."""
    src = w.source
    saved = {
        (src["stage"], band)
        for band in (src["wavenumber"], src.get("aux_band"), *w.measurement_bands)
    }
    if w.evidence.absorbance is not None:
        saved.update({("absorbance", 1555), ("absorbance", 1502)})
    used = sum(a.nbytes for a in w.reference_images.values())
    for stage in ("absorbance", "baseline", "rolling", "fourier", "reflectance", "raw"):
        for wave in (1502, 1799, 1555, 1658):
            key = f"{stage}_{wave}"
            if (
                (stage, wave) in saved
                or key in w.reference_images
                or wave not in sources.get(stage, ())
            ):
                continue
            if used + w.stack.nbytes > 700 * 1024**2:
                w.reference_notes.append(
                    "Reference image budget reached. Keep the original processing ZIP."
                )
                return
            try:
                rows, images = read_band(state, project, stage, wave)
                if (
                    frame_keys(rows) != frame_keys(src["frames"])
                    or images.shape != w.stack.shape
                ):
                    raise ValueError("Different frame order or crop.")
            except (ValueError, KeyError, OSError, EOFError):
                w.reference_notes.append(f"{key} unavailable or unaligned.")
                continue
            w.reference_images[key] = images
            used += images.nbytes


def comparison_inputs(w, state, project, sources):
    """Resolve the pre-baseline pair, never deriving it from baseline images."""
    evidence = w.evidence
    if not evidence.info(w)["eligible"] or evidence.absorbance is not None:
        return
    evidence.note = ""
    restored = None
    try:
        if not {1502, 1555}.issubset(sources.get("absorbance", ())):
            if not project or not {1502, 1555}.issubset(project.inputs):
                evidence.note = "No aligned 1502 and 1555 absorbance pair."
                return
            external = project.external or w.linked_inputs
            if not project.embedded and external is None:
                evidence.note = (
                    "Link the original raw folder to reconstruct absorbance."
                )
                return
            restored, report = reproduce(project.file, external=external)
            if report["status"] == "mismatch":
                raise ValueError("Processing replay did not match the saved project.")
            state = restored
            rows, check = read_band(state, project, "baseline", 1555)
            if frame_keys(rows) != frame_keys(w.source["frames"]) or not np.allclose(
                check, w.stack, atol=1e-7, rtol=1e-6
            ):
                raise ValueError("Reconstructed 1555 does not match this stack.")
        arrays = []
        for band in (1555, 1502):
            rows, data = read_band(state, project, "absorbance", band)
            if (
                frame_keys(rows) != frame_keys(w.source["frames"])
                or data.shape != w.stack.shape
            ):
                raise ValueError("Frame order or crop mismatch.")
            arrays.append(data)
        evidence.absorbance = tuple(arrays)
        if restored is not None:
            evidence.note = "Absorbance reconstructed from verified originals."
            capture_reference(w, restored, project, current_sources(restored))
    except (ValueError, RuntimeError, KeyError, OSError, EOFError) as exc:
        evidence.note = f"Difference input unavailable. {exc}"
    finally:
        if restored is not None:
            restored._reproduction_inputs.cleanup()


def measurement_bands(state, project, stage, rows, stack, source, sources):
    """Additional same-stage spectra never enter the model or agreement test."""
    out = {}
    if stage == "raw" or stack.nbytes > 256 * 1024**2:
        return out
    for wave in (1085, 1555, 1658, 1740):
        if wave in (
            source["wavenumber"],
            source.get("aux_band"),
        ) or wave not in sources.get(stage, ()):
            continue
        try:
            other_rows, images = read_band(state, project, stage, wave)
        except (KeyError, OSError, EOFError, ValueError):
            continue
        if frame_keys(rows) == frame_keys(other_rows) and stack.shape == images.shape:
            out[wave] = images
    return out


def stack_arrays(rows, arrays):
    if not rows:
        raise ValueError("Missing image frames.")
    for i, array in enumerate(arrays):
        if array is None:
            raise ValueError("Incomplete image stage.")
        if not i:
            if array.size * len(rows) * 4 > 2**31:
                raise ValueError("Segmentation stack exceeds 2 GiB.")
            stack = np.empty((len(rows), *array.shape), dtype=np.float32)
        if not array.size or array.shape != stack.shape[1:]:
            raise ValueError("Inconsistent frame dimensions.")
        stack[i] = array
        if not np.isfinite(stack[i]).all():
            raise ValueError(
                f"{rows[i]['pattern']} contains invalid pixels. Choose a finite stage."
            )
    return stack


class Segmentation:
    def __init__(self):
        self.editor = Workspace()
        self.editor.runner = runner
        self.project = None

    def upload(self, stream, size):
        project = Project(stream, size)
        if self.project:
            self.project.close()
        self.project = project
        return project.info()

    def load(self, state, req):
        stage, band = req["stage"], int(req["band"])
        project_id = req.get("project")
        if project_id:
            if not self.project or project_id != self.project.id:
                raise ValueError("Project replaced. Choose the ZIP again.")
            state = self.project.restored
            sources = self.project.sources
        else:
            if state.version != req["version"]:
                raise ValueError("Processing changed. Refresh the source list.")
            sources = current_sources(state)
        if band not in sources.get(stage, []):
            raise ValueError("Choose an available stage and wavenumber.")

        project = self.project if project_id else None
        rows, stack = read_band(state, project, stage, band)
        checks = {}
        basis = stage
        if project and state is None and (project.embedded or project.folder):
            if project.raw_checks is None:
                project.raw_checks = project.check_raw()
            checks = project.raw_checks
            basis = "raw"
        elif band in sources.get("raw", []):
            basis = "raw"
        primary = peaks(stack)
        auxiliary = {}
        skipped = []
        if len(rows) >= MIN_FRAMES:
            keys = frame_keys(rows)
            for wave in checks or sources[basis]:
                if wave == band and stage == basis:
                    continue
                try:
                    if checks:
                        other_keys, shape, detected = checks[wave]
                    else:
                        other_rows, other = read_band(state, project, basis, wave)
                        other_keys, shape = frame_keys(other_rows), other.shape
                        detected = peaks(other)
                        del other
                    if shape != stack.shape or keys != other_keys:
                        raise ValueError("Unmatched frames or crop dimensions.")
                    if wave == band:
                        # One vote per wavenumber. Retain the selected image's
                        # own footprint as well as any raw-only peaks.
                        primary = detected + primary
                    else:
                        auxiliary[wave] = detected
                except (ValueError, KeyError, OSError, EOFError):
                    if wave == band or checks:
                        raise
                    skipped.append(wave)
        uncertain = []
        mask, evidence = confirmed(
            stack.shape[1:], primary, auxiliary, uncertain=uncertain
        )
        static = StaticMap(
            stack,
            mask,
            evidence,
            [band, *auxiliary],
            skipped,
            uncertain=uncertain,
            basis=basis,
        )
        source = {
            "stage": stage,
            "defect_stage": basis,
            "external_raw": bool(project and project.folder),
            "wavenumber": band,
            "frames": rows,
            "origin": "zip" if project_id else "processing",
            "version": None if project_id else state.version,
        }
        # Keep one aligned processed band. Prefer the pair used in the HeLa audit.
        other_band = 1555 if band == 1658 else 1658
        secondary = None
        if (
            stage != "raw"
            and other_band in sources[stage]
            and stack.nbytes <= 512 * 1024**2
        ):
            try:
                other_rows, other = read_band(state, project, stage, other_band)
                if (
                    frame_keys(rows) == frame_keys(other_rows)
                    and other.shape == stack.shape
                ):
                    secondary = other
                    source["aux_band"] = other_band
                    source["aux_frames"] = other_rows
            except (ValueError, KeyError, OSError, EOFError):
                pass
        reference = None
        if stage != "raw":
            if project:
                reference = [
                    {
                        "fingerprint": row.get("fingerprint"),
                        "roi": project.rois.get(row["pattern"]),
                    }
                    for row in project.inputs[band]
                ]
            elif hasattr(state, "raw") and hasattr(state, "on_rois"):
                reference = [
                    {
                        "fingerprint": array_fingerprint(
                            state.raw[row["pattern"], band]
                        ),
                        "roi": asdict(state.on_rois[row["pattern"]]),
                    }
                    for row in rows
                ]
        result = self.editor.load_array(stack, source, static, secondary)
        if reference and all(r["fingerprint"] and r["roi"] for r in reference):
            self.editor.raw_reference = reference
            result["relink"] = True
        self.editor.measurement_bands = measurement_bands(
            state, project, stage, rows, stack, source, sources
        )
        result["measurementBands"] = sorted(self.editor.measurement_bands)
        comparison_inputs(self.editor, state, project, sources)
        capture_reference(self.editor, state, project, sources)
        result["evidence"] = self.editor.evidence.info(self.editor)
        return result

    def link_spectra(self, body, token):
        w = self.editor
        if not w.token or w.token != token or not w.source:
            raise ValueError("Open the saved segmentation project first.")
        project = Project(io.BytesIO(body), len(body))
        try:
            source = w.source
            wave, stage = source["wavenumber"], source["stage"]
            if wave not in project.sources.get(stage, []):
                raise ValueError(
                    "Choose a processing ZIP with the matching stage and band."
                )
            rows, images = read_band(project.restored, project, stage, wave)
            if frame_keys(rows) != frame_keys(source["frames"]) or not np.array_equal(
                images, w.stack
            ):
                raise ValueError(
                    "Frame order or primary pixels differ. Choose the original processing ZIP."
                )
            aux = None
            if (
                wave == 1555
                and stage == "baseline"
                and 1658 in project.sources.get(stage, [])
            ):
                aux_rows, aux = read_band(project.restored, project, stage, 1658)
                if (
                    frame_keys(aux_rows) != frame_keys(rows)
                    or aux.shape != images.shape
                    or (
                        w.secondary is not None and not np.array_equal(aux, w.secondary)
                    )
                ):
                    raise ValueError("Auxiliary images differ from this session.")
            elif w.secondary is not None and source["aux_band"] in project.sources.get(
                stage, []
            ):
                aux_rows, aux = read_band(
                    project.restored, project, stage, source["aux_band"]
                )
                if frame_keys(aux_rows) != frame_keys(rows) or not np.array_equal(
                    aux, w.secondary
                ):
                    raise ValueError("Auxiliary images differ from this session.")
            extra = measurement_bands(
                project.restored, project, stage, rows, images, source, project.sources
            )
            comparison_inputs(w, project.restored, project, project.sources)
            need_raw = (
                w.evidence.info(w)["eligible"]
                and w.evidence.absorbance is None
                and w.linked_inputs is None
                and not project.embedded
                and {1555, 1502}.issubset(project.inputs)
            )
            if need_raw and not w.raw_reference:
                refs = [
                    {
                        "fingerprint": row.get("fingerprint"),
                        "roi": project.rois.get(row["pattern"]),
                    }
                    for row in project.inputs[wave]
                ]
                if all(ref["fingerprint"] and ref["roi"] for ref in refs):
                    w.raw_reference = refs
                else:
                    need_raw = False
            if w.secondary is None and aux is not None:
                w.secondary = aux
                source.update(aux_band=1658, aux_frames=aux_rows)
                extra.pop(1658, None)
            if not extra and not w.evidence.info(w)["eligible"]:
                raise ValueError("No additional aligned processed bands found.")
            w.measurement_bands.update(extra)
            capture_reference(w, project.restored, project, project.sources)
            w.cell_qc = w.qc_job = None
            return {
                "measurementBands": sorted(w.measurement_bands),
                "needRaw": need_raw,
                "aux_band": source.get("aux_band"),
                "evidence": w.evidence.info(w),
            }
        finally:
            project.close()

    def request(self, state, path, body, stack_token):
        if path == "/spectra":
            return self.link_spectra(body, stack_token), "application/json"
        if path.startswith("/quality/"):
            from ui.cell_quality import quality_action, quality_csv

            req = json.loads(body)
            w = self.editor
            if not w.token or w.token != req.get("token"):
                raise ValueError("The open project has changed.")
            i = int(req["index"])
            if not 0 <= i < len(w.stack):
                raise ValueError("Invalid frame.")
            if path == "/quality/csv":
                return quality_csv(w, req.get("selected")), "text/csv"
            return quality_action(w, path.split("/")[-1], i, req), "application/json"
        if path == "/relink":
            from ui.app_processing import discover_files

            req = json.loads(body)
            w = self.editor
            if not w.raw_reference or req["token"] != w.token:
                raise ValueError("Load a project with raw references first.")
            _, dataset = discover_files(req["path"])
            paths = {
                (r.pattern, int(r.wavenumber)): r.path
                for r in dataset.itertuples(index=False)
            }
            wave = w.source["wavenumber"]
            raw = np.empty_like(w.stack)
            for i, (frame, ref) in enumerate(
                zip(w.source["frames"], w.raw_reference, strict=True)
            ):
                key = frame["pattern"], wave
                if key not in paths:
                    raise ValueError("Missing matching raw image.")
                image = load_qcl_csv(paths[key])
                if array_fingerprint(image) != ref["fingerprint"]:
                    raise ValueError("Raw image differs from the project.")
                crop = crop_image(image, ROI(**ref["roi"]))
                if crop.shape != raw.shape[1:]:
                    raise ValueError("Wrong raw crop size.")
                raw[i] = crop
            w.linked_raw = raw
            w.linked_inputs = SimpleNamespace(dataset=dataset)
            return {"band": wave}, "application/json"
        if path == "/sources":
            return {
                "sources": current_sources(state),
                "version": state.version,
            }, "application/json"
        if path == "/raw-folder":
            req = json.loads(body)
            if self.project is None or req.get("project") != self.project.id:
                raise ValueError("Project replaced. Choose the ZIP again.")
            return self.project.attach(req["path"]), "application/json"
        if path == "/load":
            return self.load(state, json.loads(body)), "application/json"
        return workspace_request(self.editor, path, body, stack_token)
