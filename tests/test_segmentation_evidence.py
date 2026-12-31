"""Regression tests for non-destructive QCL multi-input comparisons."""

import io
import json
import zipfile
from unittest.mock import Mock

import numpy as np
import pytest

from ui.app_tracking import Workspace, workspace_request
from ui.cell_quality import DEFAULTS, assess, quality_csv, start, step
from ui.segmentation import comparison_inputs
from ui.segmentation_evidence import (
    agreement_level,
    hollow_centers,
    missing_candidates,
    normalize,
)
from ui.segmentation_project import dump_session, restore_session


def workspace(n=5):
    w = Workspace()
    data = np.random.default_rng(5).normal(0, 0.01, (n, 62, 76)).astype("float32")
    data[:, 18:42, 22:48] += 1
    frames = [{"frame": i, "pattern": f"pattern{i}"} for i in range(n)]
    source = {
        "frames": frames,
        "wavenumber": 1555,
        "aux_band": 1658,
        "stage": "baseline",
    }
    w.load_array(data, source, secondary=data[:, :, ::-1].copy())
    w.evidence.absorbance = (data + 0.4, 0.2 * data)
    w.runner = Mock()
    w.runner.segment.side_effect = lambda f, s, r: (f > 0.5).astype(np.uint32)
    w.settings = {
        "model": "cpsam_v2",
        "device": "auto",
        "diameter": 0,
        "flow_threshold": 0.4,
        "cellprob_threshold": 0,
        "min_size": 15,
        "invert": False,
    }
    w.masks = {i: (f > 0.5).astype(np.uint32) * 4000000000 for i, f in enumerate(data)}
    return w


def call(w, path, i=0, **data):
    return workspace_request(
        w,
        "/" + path,
        json.dumps({"token": w.token, "index": i, **data}).encode(),
        None,
    )[0]


def detect(w):
    names = ["difference", "blend"]
    for i in w.masks:
        call(w, "agreement", i, inputs=names)
    return call(
        w, "temporal", settings={"followup": 6}, inputs=names, missing=True, auto=False
    )


def test_input_scale_static_filter_and_cache_are_independent_of_masks():
    w = workspace()
    w.static.mask[20, 25] = True
    w.static.update(w.stack, w.static.mask, True)
    a, b = w.evidence.absorbance
    original = [q.copy() for q in [a, b, w.stack, w.secondary]]
    detect(w)
    images = w.runner.segment.call_args_list
    assert len(images) == 10
    mask = ~w.static.mask
    np.testing.assert_allclose(images[0].args[0][mask], (a[0] - b[0])[mask])
    aux = w.evidence.maps["1658"].corrected(w.secondary[0])
    primary = w.static.corrected(w.stack[0])
    np.testing.assert_allclose(
        images[1].args[0], 0.9 * normalize(primary) + 0.1 * normalize(aux), atol=1e-7
    )
    for before, after in zip(original, [a, b, w.stack, w.secondary], strict=True):
        np.testing.assert_array_equal(before, after)
    detect(w)
    assert w.runner.segment.call_count == 10
    assert not w.audit and not w.history.original
    w.segment(0, {**w.settings, "min_size": 16})
    assert not w.evidence.active and not any(w.evidence.predictions.values())


def test_review_only_recovery_for_large_connected_cell_preserves_other_ids_and_undo():
    w = workspace()
    w.masks[2][:] = 0
    w.masks[2][1:4, 2:6] = 56
    old = w.masks[2].copy()
    result = detect(w)
    proposals = [e for e in result["issues"] if e.get("action") == "recover"]
    assert len(proposals) == 1
    e = proposals[0]
    assert e["support"] == [1, 1] and len(e["points"]) == 624
    np.testing.assert_array_equal(w.masks[2], old)
    for m in ["Confidence", "Disagreement", "Missing", "Hollows"]:
        assert call(w, "view", 2, mode=m).startswith(b"\x89PNG")
    args = {"action": "recover", "points": e["points"], "review": True}
    assert call(w, "edit", 2, preview=True, **args).startswith(b"\x89PNG")
    assert not w.audit
    call(w, "edit", 2, **args)
    assert w.masks[2][2, 4] == 56 and w.masks[2][20, 25] == 57
    assert w.evidence.frame(w, 2)[57]["confidence"] == "High"
    with pytest.raises(ValueError):
        call(w, "edit", 2, **args)
    call(w, "edit", 2, action="undo")
    np.testing.assert_array_equal(w.masks[2], old)
    assert 57 not in w.evidence.frame(w, 2)


@pytest.mark.parametrize(
    "reject",
    [
        "border",
        "tiny",
        "static",
        "one_side",
        "overlap",
        "disconnected",
        "first",
        "last",
    ],
)
def test_missing_cell_gate_rejects_unsafe_suggestions(reject):
    w = workspace()
    alt = w.masks[0].copy()
    i = 2
    w.masks[i][:] = 0
    if reject == "border":
        alt[:19, 24:32] = 1
    if reject == "border":
        alt[alt > 0] = 1
    if reject == "tiny":
        alt[:] = 0
        alt[21:29, 24:34] = 1
    if reject == "static":
        w.static.mask[20:30, 25:35] = True
    if reject == "one_side":
        w.masks[3][:] = w.masks[4][:] = 0
    if reject == "overlap":
        w.masks[i][20:29, 23:33] = 2
    if reject == "disconnected":
        w.masks[i][30, 22:48] = 3
    if reject == "first":
        i = 0
        w.masks[i][:] = 0
    if reject == "last":
        i = 4
        w.masks[i][:] = 0
    assert not list(missing_candidates(w, i, alt))


def test_pair_votes_disagreement_manual_protection_qc_and_round_trip():
    w = workspace()
    w.masks[2][18:42, 35:48] = 7
    result = detect(w)
    splits = [
        e
        for e in result["issues"]
        if e.get("enhanced") and e["kind"] == "Possible over-segmentation"
    ]
    assert len(splits) <= 1
    rows = assess(w, 2, {**DEFAULTS, "cross": False, "tta": False}, [])
    for row in rows:
        assert row["agreement"] == 0.5
        assert row["confidence"] == "Low"
        assert row["disagreement"] == "Possible over-segmentation"
        assert row["boundary_stability"] < 1
        assert row["seg"] != "Reliable"
    start(w, {"cross": False, "tta": False}, [])
    for i in w.masks:
        step(w, i)
    csv = quality_csv(w, [[]] * len(w.stack)).decode()
    assert (
        "boundary_stability" in csv and "difference_iou" in csv and "blend_iou" in csv
    )
    w2 = Workspace()
    info = restore_session(w2, dump_session(w, {"events": result["issues"]}))
    assert info["hasQC"] and info["evidence"]["active"] == ["difference", "blend"]
    assert w2.evidence.frame(w2, 2) == w.evidence.frame(w, 2)
    for a, b in zip(w.evidence.absorbance, w2.evidence.absorbance, strict=True):
        np.testing.assert_array_equal(a, b)
    w.edit(2, {"action": "merge", "points": [[24, 20], [38, 22]]})
    w.edit(2, {"action": "split", "points": [[34, 10], [34, 46]]})
    events = []
    w.evidence.review(w, events)
    assert not [e for e in events if e["index"] == 2]
    assert w.cell_qc is None


def test_agreement_thresholds_and_unavailable_input():
    assert [agreement_level(q) for q in [None, 0, 0.69, 0.70, 0.84, 0.85]] == [
        None,
        "Uncertain",
        "Low",
        "Medium",
        "Medium",
        "High",
    ]
    w = workspace()
    w.evidence.absorbance = None
    for i in w.masks:
        call(w, "agreement", i, inputs=["blend"])
    call(w, "temporal", settings={}, inputs=["blend"], missing=True)
    assert w.evidence.frame(w, 0)[4000000000]["difference_iou"] is None
    assert not w.evidence.missing
    with pytest.raises(ValueError):
        call(w, "agreement", inputs=["difference"])
    w.source["wavenumber"] = 1085
    assert not w.evidence.info(w)["eligible"]


def test_mismatched_source_never_uses_unaligned_images(monkeypatch):
    w = workspace()
    w.evidence.absorbance = None
    frames = w.source["frames"]

    def mock_read(state, project, stage, band):
        return (frames if band == 1555 else frames[::-1]), w.stack

    monkeypatch.setattr("ui.segmentation.read_band", mock_read)
    comparison_inputs(w, object(), None, {"absorbance": [1502, 1555]})
    assert not w.evidence.info(w)["difference"] and "mismatch" in w.evidence.note


def test_hollow_overlay_requires_both_bands_and_keeps_defects_out():
    w = workspace()
    a = w.stack[0].copy()
    a[27:32, 30:35] -= 0.75
    blank = np.zeros_like(a)
    assert hollow_centers(a, a, w.masks[0], w.static.mask)
    assert not hollow_centers(a, blank, w.masks[0], w.static.mask)
    w.static.mask[29, 32] = True
    assert not hollow_centers(a, a, w.masks[0], w.static.mask)


def test_old_sessions_without_comparison_metadata_open_normally():
    w = workspace()
    w.evidence.absorbance = None
    stream = io.BytesIO(dump_session(w, {"events": []}))
    legacy = io.BytesIO()
    with zipfile.ZipFile(stream) as src, zipfile.ZipFile(legacy, "w") as dest:
        for path in src.namelist():
            payload = src.read(path)
            if path == "project.json":
                meta = json.loads(payload)
                meta.pop("comparison")
                payload = json.dumps(meta)
            dest.writestr(path, payload)
    info = restore_session(Workspace(), legacy.getvalue())
    assert info["evidence"]["blend"] and not info["evidence"]["difference"]
