"""Regression tests for event review, protected edits and portable projects."""

import io
import json
import zipfile
from unittest.mock import Mock

import numpy as np
import pytest

from ui.app_tracking import Workspace, workspace_request
from ui.mask_editor import propose
from ui.review_events import group_findings
from ui.segmentation_project import dump_session
from ui.temporal import objects


def case():
    masks = np.zeros((5, 50, 70), np.int32)
    masks[:, 10:30, 15:35] = 1
    masks[:, 10:30, 35:55] = 2
    masks[2, 10:30, 15:55] = 1
    # Both remote frames have smaller areas. The original strict rule rejects this.
    masks[[0, 4], 10:13] = 0
    w = Workspace()
    source = {
        "frames": [{"pattern": str(i)} for i in range(5)],
        "aux_band": 1658,
        "wavenumber": 1555,
    }
    w.load_array((masks > 0).astype("f4"), source, secondary=(masks > 0).astype("f4"))
    w.masks = dict(enumerate(masks))
    w.runner = Mock()
    w.runner.segment.return_value = masks[1].copy()
    w.settings = {
        "model": "cpsam_v2",
        "device": "auto",
        "invert": False,
        "min_size": 15,
        "diameter": 0,
        "flow_threshold": 0.4,
        "cellprob_threshold": 0,
    }
    return w


def test_cross_band_strict_split_and_protection():
    w = case()
    options = {"followup": 6}
    assert not w.temporal(options, True, cross=False)["updates"]
    assert not w.temporal(options, False)["updates"]
    assert not w.temporal(options, True, protected=[(2, [15, 10, 55, 30])])["updates"]
    w.runner.segment.assert_not_called()
    result = w.temporal(options, True)
    assert result["updates"][2]["count"] == 2
    assert any(e.get("cross_band") and e.get("applied") for e in result["issues"])
    assert w.runner.segment.call_count == 1
    assert w.edit(2, {"action": "undo"})[0]["count"] == 1
    assert not w.temporal(options, True)["updates"]
    w = case()
    w.runner.segment.return_value = w.masks[2].copy()
    assert not w.temporal(options, True)["updates"]
    w = case()
    w.settings = {"source": "imported"}
    assert not w.temporal(options, True)["updates"]


def test_group_division_without_combining_nearby_divisions():
    w = case()
    first = {
        "index": 1,
        "box": (15, 13, 35, 30),
        "kind": "Possible division",
        "evidence": "Mask contraction",
        "reference": 0,
        "return_frame": 3,
        "children": 2,
        "points": [],
    }
    other = {**first, "box": (35, 13, 55, 30)}
    point = {
        "index": 1,
        "action": "spot",
        "kind": "Small signal",
        "box": (24, 18, 26, 20),
        "points": [[25, 19]],
    }
    adhesion = {
        "index": 2,
        "box": first["box"],
        "kind": "Possible adhesion",
        "children": 2,
        "seed_frame": 3,
        "points": [[21, 15], [32, 19]],
    }
    issues = [first, other, point, adhesion]
    group_findings(issues, w.masks, [objects(x) for x in w.masks.values()])
    assert first["group"] == adhesion["group"] == point["group"] != other["group"]
    assert first["queue"] == "edits"
    assert other["queue"] == "continuity"


def test_project_roundtrip_preserves_history_and_training_examples():
    w = case()
    data = w.temporal({"followup": 6}, True)
    w.edit(1, {"action": "delete", "points": [[20, 15]]})
    w.edit(1, {"action": "undo"})
    decision = {"division": "1 → 2", "index": 1}
    state = {"events": data["issues"], "decisions": [decision], "frame": 1}
    payload = dump_session(w, state)
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        assert not any("raw/" in p for p in z.namelist())
        assert json.loads(z.read("division_events/decisions.json")) == [decision]
        examples = json.loads(z.read("training_data/index.json"))["edits"]
        assert len(examples) == 1
        before, after = np.load(
            io.BytesIO(z.read(examples[0]["file"])), allow_pickle=False
        )
        assert np.all(before == 1) and not after.any()
    restored = Workspace()
    result, _ = workspace_request(restored, "/resume", payload, None)
    assert result["token"] != w.token and result["review"]["frame"] == 1
    assert result["histories"][1]["redo"] and not result["histories"][1]["changed"]
    np.testing.assert_array_equal(restored.secondary, w.secondary)
    assert restored.edit(1, {"action": "redo"})[0]["count"] == 1
    assert restored.edit(2, {"action": "undo"})[0]["count"] == 1
    assert restored.edit(2, {"action": "redo"})[0]["count"] == 2
    token = restored.token
    invalid = dump_session(w, {"events": [{"box": [0, 0, 1, 1], "index": 70}]})
    with pytest.raises(ValueError):
        workspace_request(restored, "/resume", invalid, None)
    assert restored.token == token


def test_click_and_three_seeds():
    w = case()
    w.masks[0][:] = 0
    w.stack[0][:] = 0
    w.stack[0][10:14, 18:22] = 1
    assert w.edit(0, {"action": "peak", "points": [[20, 12]]})[0]["count"] == 1
    w = case()
    labels = propose(w.masks[2], w.stack[2], "three", [[18, 18], [31, 18], [50, 19]])
    assert set(np.unique(labels)) == {0, 1, 2, 3}
    np.testing.assert_array_equal(labels > 0, w.masks[2] > 0)
