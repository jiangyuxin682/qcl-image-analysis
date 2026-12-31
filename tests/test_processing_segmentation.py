"""Independent segmentation snapshots, archive sources, and near-field review."""

import io
import json
from unittest.mock import Mock

import numpy as np
import pytest
import tifffile
from test_app_processing import acquisition as acquisition_fixture
from test_app_processing import complete

from ui.app_processing import ProcessingState
from ui.segmentation import current_sources
from ui.small_signals import candidates
from ui.temporal import Options, scan


@pytest.fixture
def state(tmp_path):
    return complete(acquisition_fixture.__wrapped__(tmp_path))


def test_source_snapshot_and_tiff(state):
    seg = state.segmentation
    assert current_sources(state)["baseline"] == [1658]
    assert current_sources(state)["absorbance"] == [1601, 1658, 1702]
    req = {"version": state.version, "stage": "baseline", "band": 1658}
    result = seg.load(state, req)
    assert result["shape"] == (2, 14, 16)
    workspace = seg.editor
    np.testing.assert_allclose(
        workspace.stack[0], state.baselines["pattern0", 1658].corrected
    )
    workspace.runner = Mock()
    workspace.runner.segment.return_value = np.zeros((14, 16), dtype=np.int32)
    settings = {
        "model": "cpsam_v2",
        "device": "cpu",
        "diameter": 0,
        "invert": True,
        "flow_threshold": 0.4,
        "cellprob_threshold": 0,
        "min_size": 3,
    }
    assert workspace.segment(0, settings)["count"] == 0
    np.testing.assert_array_equal(
        workspace.runner.segment.call_args.args[0], -workspace.stack[0]
    )
    with tifffile.TiffFile(io.BytesIO(workspace.export(0, False))) as tif:
        source = json.loads(tif.pages[0].description)["qcl_source"]
        assert source["frames"][0]["pattern"] == "pattern0"
        assert len(source["frames"]) == 1 and source["wavenumber"] == 1658
    state.adopt(ProcessingState())
    assert state.segmentation.editor.token == result["token"]
    with pytest.raises(ValueError, match="Processing changed"):
        seg.load(state, req)
    assert 0 in workspace.masks


@pytest.mark.parametrize("embedded", [True, False])
def test_zip_does_not_replace_processing(state, embedded):
    data = state.export(
        {"stages": [] if embedded else ["baseline"], "raw_inputs": embedded}
    )
    other = ProcessingState()
    seg = other.segmentation
    info = seg.upload(io.BytesIO(data), len(data))
    assert info["recomputed"] == embedded
    assert info["hasRaw"] == embedded
    assert info["sources"]["baseline"] == [1658]
    loaded = seg.load(other, {"project": info["id"], "band": 1658, "stage": "baseline"})
    assert [row["frame"] for row in loaded["source"]["frames"]] == [0, 1]
    np.testing.assert_allclose(
        seg.editor.stack[1], state.baselines["pattern1", 1658].corrected
    )
    assert other.stage == "empty"
    with pytest.raises(ValueError):
        seg.upload(io.BytesIO(b"bad"), 3)
    assert seg.editor.token == loaded["token"] and seg.project.id == info["id"]
    seg.project.close()


@pytest.mark.parametrize("saved", [True, False])
def test_attach_original_folder_to_zip(state, tmp_path, saved):
    data = state.export({"stages": ["baseline"] if saved else []})
    other = ProcessingState()
    seg = other.segmentation
    info = seg.upload(io.BytesIO(data), len(data))
    assert not info["hasRaw"] and bool(info["sources"]) == saved

    def attach(path, project):
        body = json.dumps({"path": str(path), "project": project}).encode()
        return seg.request(other, "/raw-folder", body, None)[0]

    with pytest.raises(ValueError, match="missing|Missing"):
        attach(tmp_path / "stacks" / "pattern0", info["id"])
    linked = attach(tmp_path if saved else tmp_path / "stacks", info["id"])
    assert linked["hasRaw"] and linked["inputCount"] == 6
    assert linked["recomputed"] != saved
    assert linked["id"] != info["id"]
    with pytest.raises(ValueError, match="replaced"):
        attach(tmp_path, info["id"])
    result = seg.load(
        other, {"stage": "baseline", "band": 1658, "project": linked["id"]}
    )
    assert result["static"]["basis"] == "raw"
    assert result["source"]["external_raw"]
    np.testing.assert_allclose(
        seg.editor.stack[0], state.baselines["pattern0", 1658].corrected
    )
    assert other.stage == "empty"
    path = tmp_path / "stacks" / "pattern1" / "lineScan_1658_0invcm.csv"
    np.savetxt(path, np.ones_like(state.raw["pattern1", 1658]), delimiter=",")
    with pytest.raises(ValueError, match="differs"):
        attach(tmp_path, linked["id"])
    assert seg.project.id == linked["id"] and seg.editor.token == result["token"]
    seg.project.close()


@pytest.mark.parametrize("embedded", [True, False])
def test_raw_in_archive_needs_no_folder(state, embedded):
    data = state.export(
        {
            "stages": ["baseline"] if embedded else ["raw", "baseline"],
            "raw_inputs": embedded,
        }
    )
    seg = ProcessingState().segmentation
    info = seg.upload(io.BytesIO(data), len(data))
    assert info["hasRaw"] and not info["folder"] and not info["recomputed"]
    loaded = seg.load(None, {"project": info["id"], "stage": "baseline", "band": 1658})
    assert loaded["source"]["defect_stage"] == "raw"
    assert not loaded["source"]["external_raw"]
    seg.project.close()


def test_spot_review_and_undo():
    state = ProcessingState()
    seg = state.segmentation
    frame = np.zeros((40, 48))
    frame[18:22, 18:22] = 1
    labels = np.zeros_like(frame, dtype=np.uint16)
    assert not candidates(np.zeros_like(frame), labels)
    assert candidates(-frame, labels, invert=True) == candidates(frame, labels)
    loaded = seg.editor.load_array(frame[None])
    seg.editor.masks[0] = labels
    req = json.dumps({"token": loaded["token"], "index": 0, "settings": {}}).encode()
    data, _ = seg.request(state, "/spots", req, None)
    assert len(data["issues"]) == 1
    edit = {"action": "spot", "points": data["issues"][0]["points"]}
    assert seg.editor.edit(0, {**edit, "preview": True})[1] == "image/png"
    assert not seg.editor.masks[0].any()
    assert seg.editor.edit(0, edit)[0]["count"] == 1
    assert not candidates(frame, seg.editor.masks[0])
    with pytest.raises(ValueError, match="overlaps"):
        seg.editor.edit(0, edit)
    seg.editor.edit(0, {"action": "undo"})
    assert not seg.editor.masks[0].any()


def test_contraction_gap_and_expansion_are_review_only():
    masks = np.zeros((5, 40, 40), dtype=np.uint16)
    masks[[0, 4], 10:30, 10:30] = 1
    masks[[1, 3], 19:21, 19:21] = 3
    issues = scan(masks, Options(area_changes=True))
    assert [e["kind"] for e in issues] == ["Contraction", "Possible gap", "Expansion"]
    assert not any(e["points"] for e in issues)
    assert not masks[2].any()


def test_merge_is_not_expansion():
    masks = np.zeros((3, 40, 40), dtype=np.uint16)
    masks[:, 10:30, 10:30] = 1
    masks[:2, 10:30, 10:20] = 2
    issues = scan(masks, Options(area_changes=True))
    assert [item["kind"] for item in issues] == ["Count decrease"]


def test_relink_raw_after_session_restore(state, tmp_path):
    from ui.segmentation import Segmentation
    from ui.segmentation_project import dump_session

    seg = state.segmentation
    seg.load(state, {"version": state.version, "stage": "baseline", "band": 1658})
    seg.editor.masks[0] = np.zeros(seg.editor.stack.shape[1:], dtype=np.uint16)
    data = dump_session(seg.editor, {"events": []})
    restored = Segmentation()
    result, _ = restored.request(None, "/resume", data, None)
    assert result["relink"]
    token = result["token"]
    req = json.dumps({"token": token, "path": str(tmp_path)}).encode()
    restored.request(None, "/relink", req, token)
    np.testing.assert_array_equal(
        restored.editor.linked_raw[0],
        state.stage_arrays(("pattern0", 1658))["raw"].astype("float32"),
    )
    path = tmp_path / "stacks" / "pattern1" / "lineScan_1658_0invcm.csv"
    np.savetxt(path, np.ones_like(state.raw["pattern1", 1658]), delimiter=",")
    with pytest.raises(ValueError, match="differs"):
        restored.request(None, "/relink", req, token)
