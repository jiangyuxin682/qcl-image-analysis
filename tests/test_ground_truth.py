import io
import json
import zipfile

import numpy as np
import pytest
import tifffile

from ui import ground_truth as gt
from ui import propagation
from ui.app_tracking import Workspace, workspace_request
from ui.segmentation_project import dump_session, restore_session


def cmd(w, action, i=0, cell=1, **kwargs):
    req = {
        "action": action,
        "token": w.token,
        "cell": cell,
        "index": i,
        "version": w.truth["version"] if w.truth else 0,
        **kwargs,
    }
    data = workspace_request(w, "/truth", json.dumps(req), w.token)[0]
    json.dumps(data, allow_nan=False)
    return data


def case(build=True):
    masks = np.zeros((5, 46, 56), np.uint32)
    for i, frame in enumerate(masks):
        frame[5:15, 5:15] = 55 - i
        frame[7:17, 15:25] = 1000 + i
        frame[24:35, :10] = 6
    masks[3, 32:41, 35:44] = 500
    masks[4, 32:41, 35:44] = 300
    w = Workspace()
    stack = (masks > 0).astype("f4")
    w.load_array(
        stack,
        {
            "wavenumber": 1555,
            "aux_band": 1658,
            "frames": [{"pattern": str(i)} for i in range(5)],
        },
        secondary=stack * 2,
    )
    w.masks = dict(enumerate(masks))
    w.settings = {"source": "imported"}
    w.reference_images["rolling_1799"] = stack * 3
    cmd(w, "start")
    if build:
        cmd(w, "build")
    return w


def test_first_frame_band_values_ids_and_entry():
    w = case(False)
    assert "cell" not in w.truth["frames"][1][0]
    cmd(w, "annotate", status="Uncertain", reason="Boundary")
    g = cmd(w, "build")
    assert g["frames"][0][0]["status"] == "Uncertain"
    assert g["frames"][0][1]["status"] == "Confirmed"
    assert all(gt.by_cell(f, 1)["id"] == 55 - i for i, f in enumerate(g["frames"]))
    assert gt.by_cell(g["frames"][3], 4)["id"] == 500
    assert gt.by_cell(g["frames"][4], 4)["sum1658"] == 162
    assert g["frames"][0][2]["edge"]
    with pytest.raises(ValueError):
        cmd(w, "build")


def test_protected_edit_only_invalidates_affected_observations_and_field():
    w = case()
    cmd(w, "confirmCell")
    cmd(w, "confirmCell", cell=2)
    cmd(w, "field", 1)
    before = w.masks[1]
    req = {"action": "merge", "points": [[8, 9], [20, 9]]}
    warning = w.edit(1, req)[0]
    assert set(warning["recheck"]) == {(1, 1), (1, 2)}
    assert w.masks[1] is before and not w.audit
    w.edit(1, {**req, "allowRecheck": warning["version"]})
    assert gt.by_cell(w.truth["frames"][1], 2)["id"] == 0
    assert gt.by_cell(w.truth["frames"][1], 1)["error"] == "Over-segmentation"
    assert w.truth["frames"][2][0]["status"] == "Confirmed"
    assert 1 not in w.truth["checks"]
    w.edit(1, {"action": "undo"})
    assert gt.by_cell(w.truth["frames"][1], 2)["id"] == 1001
    assert gt.by_cell(w.truth["frames"][1], 2)["recheck"]
    cmd(w, "confirmCell", cell=2)
    assert gt.by_cell(w.truth["frames"][1], 2)["recheck"]
    cmd(w, "annotate", 1, 2, status="Confirmed")
    assert not gt.by_cell(w.truth["frames"][1], 2).get("recheck")


def test_swap_assign_break_reconnect_and_stale():
    w = case()
    cmd(w, "swap", 2, key=1002)
    assert gt.by_cell(w.truth["frames"][3], 1)["id"] == 1003
    assert gt.by_cell(w.truth["frames"][1], 1)["id"] == 54
    cmd(w, "break", 3)
    assert gt.by_cell(w.truth["frames"][4], 1) is None
    cmd(w, "reconnect", 3, key=1003)
    assert gt.by_cell(w.truth["frames"][4], 1)["id"] == 1004
    cmd(w, "assign", 3, key=52)
    assert gt.by_cell(w.truth["frames"][3], 1)["id"] == 52
    with pytest.raises(ValueError, match="changed"):
        cmd(w, "assign", 3, key=52, version=1)
    gt.validate(w, w.truth)


def test_bulk_review_scopes_and_protected_observations():
    w = case()
    cmd(w, "annotate", 1, status="Needs recheck")
    cmd(w, "annotate", 3, status="Uncertain")
    cmd(w, "annotate", 4, status="Unresolvable")
    original = w.truth
    args = {"first": 1, "last": 2, "includeRechecks": False}
    g = cmd(w, "confirmTrajectory", **args)
    assert g["log"][-1]["priorStatuses"] == [[2, "Unreviewed", False]]
    assert gt.by_cell(g["frames"][1], 1)["recheck"]
    g = cmd(w, "confirmTrajectory", first=0, last=4, includeRechecks=True)
    assert g["log"][-1]["priorStatuses"] == [[1, "Needs recheck", True]]
    assert not gt.by_cell(g["frames"][1], 1).get("recheck")
    assert g["frames"][3:] == original["frames"][3:]
    assert gt.by_cell(g["frames"][2], 2).get("status") is None
    assert g["checks"] == original["checks"]
    with pytest.raises(ValueError, match="No eligible"):
        cmd(w, "confirmTrajectory", **args)
    for patch in (
        {"first": -1},
        {"last": 5},
        {"first": 3},
        {"includeRechecks": "false"},
    ):
        with pytest.raises(ValueError, match="Invalid trajectory"):
            cmd(w, "confirmTrajectory", **(args | patch))
    assert w.truth is g


def test_bulk_skips_removed_missing_and_invisible():
    w = case()
    w.edit(1, {"action": "delete", "points": [[8, 9]]})
    w.edit(2, {"action": "delete", "points": [[8, 9]]})
    cmd(w, "invisible", 2, point=[8, 9])
    cmd(w, "annotate", 2, status="Needs recheck")
    original = w.truth
    g = cmd(w, "confirmTrajectory", first=0, last=3, includeRechecks=True)
    assert g["log"][-1]["priorStatuses"] == [[3, "Unreviewed", False]]
    assert g["frames"][:3] == original["frames"][:3]
    assert g["frames"][4] == original["frames"][4]
    g = cmd(w, "confirmTrajectory", cell=4, first=0, last=4, includeRechecks=True)
    assert all(gt.by_cell(rows, 4) is None for rows in g["frames"][:3])


def test_manual_recheck_survives_bulk_acceptance_and_invisible_replacement_warns():
    w = case()
    cmd(w, "field", 1)
    cmd(w, "annotate", 1, status="Needs recheck")
    cmd(w, "confirmFrame", 1)
    cmd(w, "confirmCell")
    assert gt.by_cell(w.truth["frames"][1], 1)["recheck"]
    cmd(w, "invisible", 2, 4, point=[36, 33])
    cmd(w, "annotate", 2, 4, status="Confirmed")
    warning = cmd(w, "assign", 2, 4, key=1002)
    assert warning["recheck"] == [(2, 4)]
    assert not gt.by_cell(w.truth["frames"][2], 4)["id"]


def test_invisible_no_invented_pixels_and_exports():
    w = case()
    w.edit(1, {"action": "delete", "points": [[8, 9]]})
    old = w.masks[1]
    cmd(w, "invisible", 1, point=[8, 9])
    assert w.masks[1] is old
    assert gt.by_cell(w.truth["frames"][1], 1)["state"] == "Temporarily invisible"
    cmd(w, "annotate", 2, status="Unresolvable")
    cmd(w, "confirmCell")
    for kind in ("tracking", "segmentation"):
        file = gt.export(w, kind)
        with zipfile.ZipFile(io.BytesIO(file)) as z:
            accepted = tifffile.imread(io.BytesIO(z.read("confirmed_only.tif")))
            assert not accepted[1, 9, 8] and not accepted[2, 9, 8]
            assert accepted[3, 9, 8] == (1 if kind == "tracking" else 52)
            assert b"Temporarily invisible" in z.read("observations.csv")
            assert ("lineage.csv" in z.namelist()) == (kind == "tracking")


def test_division_and_project_roundtrip():
    w = case()
    cmd(w, "division", 3, keys=[52, 1003, 500])
    division = w.truth["divisions"][0]
    assert len(division["children"]) == 3
    assert gt.by_cell(w.truth["frames"][3], 1) is None
    assert gt.by_cell(w.truth["frames"][2], 1)["state"] == "Division"
    other = Workspace()
    result = restore_session(
        other,
        dump_session(w, {"events": [], "annotation": {"active": True, "cell": 1}}),
    )
    assert result["hasTruth"] and other.truth == w.truth
    np.testing.assert_array_equal(
        w.reference_images["rolling_1799"], other.reference_images["rolling_1799"]
    )
    cmd(other, "unlink")
    assert not other.truth["divisions"]
    with pytest.raises(ValueError):
        other.segment(1, {})


def test_joint_repair_reversible_and_conservative(monkeypatch):
    w = case()
    old = w.masks[2].copy()

    def fake(images, seed, start):
        result = seed.copy()
        result[:, 0, 7:15, 15:18] = True
        result[:, 1, 7:15, 15:18] = False
        return result

    monkeypatch.setattr(propagation, "predict", fake)
    cmd(w, "confirmCell")
    preview = propagation.repair(w, 2, {"action": "preview", "keys": [53, 1002]})
    assert (
        preview["changed"] and not preview["reason"] and len(preview["pictures"]) == 6
    )
    np.testing.assert_array_equal(w.masks[2], old)
    req = {"action": "apply", "ticket": preview["ticket"]}
    warning = propagation.repair(w, 2, req)
    assert warning["recheck"] == [(2, 1)]
    propagation.repair(w, 2, {**req, "allowRecheck": warning["version"]})
    assert w.audit[-1]["origin"] == "SAM 3.1"
    np.testing.assert_array_equal(w.masks[2] > 0, old > 0)
    np.testing.assert_array_equal(w.masks[2] == 6, old == 6)
    assert gt.by_cell(w.truth["frames"][2], 1)["recheck"]
    w.edit(2, {"action": "undo"})
    np.testing.assert_array_equal(w.masks[2], old)
    with pytest.raises(ValueError, match="expired"):
        propagation.repair(w, 2, req)
