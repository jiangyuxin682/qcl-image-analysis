"""Exercise the editor contract without requiring Apple hardware or model weights."""

import json

import numpy as np
import pytest

from ui import propagation
from ui.app_tracking import Workspace, workspace_request
from ui.segmentation_project import dump_session, restore_session


@pytest.fixture
def workspace(monkeypatch):
    w = Workspace()
    labels = np.zeros((5, 40, 48), np.uint32)
    for i, mask in enumerate(labels):
        mask[12:24, 10:21] = i + 1
        mask[12:24, 25:33] = 12
    labels[2, 26:29, 14:18] = 13
    image = (labels > 0).astype("f4")
    image[:, 12:24, 21] = 1
    w.load_array(image)
    w.masks = dict(enumerate(labels))
    w.settings = {"source": "imported"}
    w.edit(2, {"action": "merge", "points": [[14, 15], [15, 27]]})

    def predict(images, seed, start):
        assert seed[27, 15] and not seed[25, 15]
        pred = np.zeros_like(images, dtype=bool)
        pred[:, 12:24, 10:22] = True
        return pred

    monkeypatch.setattr(propagation, "predict", predict)
    return w


def call(w, action, **opts):
    req = {
        "index": 2,
        "point": [14, 15],
        "key": 3,
        "token": w.token,
        "radius": 2,
        "direction": "both",
        "action": action,
        **opts,
    }
    data, _ = workspace_request(w, "/propagation", json.dumps(req), w.token)
    json.dumps(data)
    return data


def test_selective_confirmation_and_zip(workspace):
    w = workspace
    before = w.masks.copy()
    assert call(w, "select")["parts"] == 2
    draft = call(w, "preview")
    assert [r["index"] for r in draft["rows"]] == [0, 1, 3, 4]
    assert not w.locks and all(w.masks[i] is old for i, old in before.items())
    with pytest.raises(ValueError, match="Select changed"):
        call(w, "apply", id=draft["id"], frames=[2, 4])
    w.cell_qc = object()
    call(w, "apply", id=draft["id"], frames=[1, 4])
    assert w.cell_qc is None and w.locks == {(2, 3)}
    assert w.audit[-1]["seed"] == [2, 3]
    for i in [0, 2, 3]:
        assert w.masks[i] is before[i]
    assert w.masks[1][14, 21] == 2 and w.masks[4][14, 21] == 5
    with pytest.raises(ValueError, match="expired"):
        call(w, "apply", id=draft["id"], frames=[0])
    resumed = Workspace()
    restore_session(resumed, dump_session(w, {"events": []}))
    assert resumed.locks == w.locks
    with pytest.raises(ValueError, match="locked"):
        resumed.edit(2, {"action": "undo"})
    resumed.edit(1, {"action": "undo"})
    np.testing.assert_array_equal(resumed.masks[1], before[1])
    call(resumed, "lock", locked=False)
    resumed.edit(2, {"action": "undo"})
    assert resumed.masks[2][27, 15] == 13


def test_conflicts_stop_one_direction(workspace):
    w = workspace
    w.locks.add((3, 4))
    draft = call(w, "preview")
    assert [r["index"] for r in draft["rows"]] == [0, 1]
    assert "locked" in draft["stops"][0]
    call(w, "discard", id=draft["id"])
    assert w.propagation is None and w.locks == {(3, 4)}
    w.locks.clear()
    w.masks[3][12:24, 18:22] = 12
    draft = call(w, "preview")
    assert [r["index"] for r in draft["rows"]] == [0, 1]
    assert "F4" in draft["stops"][0]


def test_stale_preview_cannot_partially_apply(workspace):
    w = workspace
    draft = call(w, "preview")
    w.edit(3, {"action": "delete", "points": [[16, 16]]})
    with pytest.raises(ValueError, match="changed"):
        call(w, "apply", id=draft["id"], frames=[1, 3])
    assert not w.locks and w.masks[1][14, 21] == 0


def test_contraction_and_direction_limit(workspace, monkeypatch):
    w = workspace

    def shrink(images, seed, start):
        assert start == 1 and len(images) == 2
        return np.zeros_like(images, dtype=bool)

    monkeypatch.setattr(propagation, "predict", shrink)
    draft = call(w, "preview", radius=1, direction="earlier")
    assert not draft["rows"] and "contraction" in draft["stops"][0]
    with pytest.raises(ValueError):
        call(w, "preview", radius=6)


def test_lock_guards_manual_and_model_edits(workspace):
    w = workspace
    call(w, "lock", locked=True)
    for action in ["reset", "undo", "delete"]:
        with pytest.raises(ValueError, match="locked"):
            w.edit(2, {"action": action, "points": [[14, 15]]})
    with pytest.raises(ValueError, match="Unlock"):
        w.segment(2, {})
    w.edit(2, {"action": "delete", "points": [[26, 15]]})
    assert w.masks[2][15, 14] == 3
