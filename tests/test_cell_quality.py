"""Per-frame QC must remain independent of tracking and preserve prior human work."""

import csv
import io
import json
from unittest.mock import Mock

import numpy as np

from ui.app_tracking import Workspace, workspace_request
from ui.cell_quality import DEFAULTS, assess, quality_csv, report, start, step
from ui.segmentation_project import dump_session


def stack(wave=1555, auxiliary=1658):
    w = Workspace()
    rng = np.random.default_rng(3)
    labels = np.zeros((3, 56, 64), np.int32)
    labels[:, 15:30, 28:42] = 8
    labels[:, 10:19, 0:8] = 10
    labels[:, 35:45, 2:12] = 21
    images = rng.normal(scale=0.001, size=labels.shape).astype("f4")
    images[labels > 0] += 0.1
    frames = [{"pattern": f"pattern{i}", "frame": i} for i in range(3)]
    source = {"frames": frames, "wavenumber": wave, "stage": "baseline"}
    if auxiliary:
        source.update(aux_band=auxiliary, aux_frames=frames)
    w.load_array(images, source, secondary=images.copy() if auxiliary else None)
    w.masks = dict(enumerate(labels))
    w.settings = {
        "model": "cpsam_v2",
        "device": "cpu",
        "diameter": 0,
        "min_size": 5,
        "invert": False,
        "cellprob_threshold": 0,
        "flow_threshold": 0.4,
    }
    return w


def test_effective_area_and_spectra_are_independent():
    w = stack(1658, 1555)
    w.measurement_bands = {1085: w.stack.copy(), 1740: w.stack.copy()}
    w.secondary[:, 15:22, 28:42] = 0
    w.static.mask[25, 34] = True
    rows = assess(w, 1, DEFAULTS, [])
    assert [r["fov"] for r in rows] == ["Full", "Border", "Near"]
    r = rows[0]
    assert r["area"] == 210 and r["valid"] == 209 and r["signal_area"] == 111
    assert r["bands"]["1555"]["effective_mean"] > r["bands"]["1555"]["mean"]
    assert r["bands"]["1658"]["sum"] > r["bands"]["1555"]["sum"]
    assert r["ratio_1555_1658"] is not None
    w.measurement_bands[1085][:] = 0
    w.measurement_bands[1740][:] = 0
    result = assess(w, 1, DEFAULTS, [])[0]
    assert (result["seg"], result["signal_area"]) == (r["seg"], r["signal_area"])
    assert result["bands"]["1085"]["quality"] == "Review"


def test_no_other_pair_or_fallback_for_missing_1555():
    w = stack(1085, 1658)
    w.runner = Mock()
    rows = assess(w, 0, {**DEFAULTS, "tta": False}, [])
    assert all(r["cross"] is None and r["signal_area"] is None for r in rows)
    w.runner.segment.assert_not_called()


def test_tta_runs_only_for_pending_objects_and_caches_full_frames():
    w = stack()
    w.runner = Mock()
    w.runner.segment.side_effect = lambda image, settings, ready: (image > 0.05).astype(
        np.int32
    )
    w.aux_labels[1] = w.masks[1].copy()
    original = w.masks[1].copy()
    issue = {"index": 1, "box": [28, 15, 42, 30], "kind": "Possible merge"}
    rows = assess(w, 1, DEFAULTS, [issue])
    assert w.runner.segment.call_count == 5
    assert rows[0]["tta"] is not None and rows[1]["tta"] is None
    assert assess(w, 1, DEFAULTS, [issue]) == rows
    assert w.runner.segment.call_count == 5
    np.testing.assert_array_equal(original, w.masks[1])


def test_project_roundtrip_and_edits_invalidate_quality():
    w = stack()
    w.measurement_bands[1085] = w.stack.copy()
    w.edit(1, {"action": "split", "points": [[35, 10], [35, 34]]})
    events = [
        {
            "index": 1,
            "box": [28, 15, 42, 30],
            "points": [],
            "kind": "Possible division",
            "evidence": "Mask contraction",
            "stale": True,
            "division": "1 → 2",
            "confirmed": 2,
        }
    ]
    start(w, {}, events)
    for i in range(3):
        step(w, i)
    assert "F2" in report(w)["notes"][-1]
    assert sum(r["manual"] for r in report(w)["frames"][1]) == 2
    bundle = dump_session(w, {"events": events})
    loaded = Workspace()
    info, _ = workspace_request(loaded, "/resume", bundle, None)
    assert info["hasQC"] and info["review"]["events"] == events
    assert report(w) == report(loaded)
    assert json.dumps(report(w), allow_nan=False)
    csv_data = quality_csv(loaded, [[8], [], []])
    rows = list(csv.DictReader(io.StringIO(csv_data.decode("utf-8-sig"))))
    assert len(rows) == 10 and sum(r["selected"] == "True" for r in rows) == 1
    assert "1085_mean" in rows[0]
    loaded.edit(1, {"action": "undo"})
    assert not report(loaded)
    np.testing.assert_array_equal(loaded.masks[1], w.history.original[1])


def test_contact_pixels_preserve_outline_quality_and_all_export_rows():
    from PIL import Image

    w = stack()
    start(w, {"tta": False, "cross": False}, [])
    for i in range(3):
        step(w, i)

    def request(action, **options):
        body = json.dumps({"index": 0, "token": w.token, **options}).encode()
        return workspace_request(w, "/" + action, body, w.token)[0]

    assert request("mask-info", point=[4, 13]) == {"id": 10, "box": (0, 10, 8, 19)}
    assert request("mask-info", point=[16, 13]) == {"id": 0, "box": None}
    png = request("view", mode="Quality", colors={"10": "good"})
    image = np.asarray(Image.open(io.BytesIO(png)))
    assert tuple(image[13, 0]) == (191, 85, 255)
    assert tuple(image[13, 7]) == (51, 244, 184)
    rows = list(csv.DictReader(io.StringIO(quality_csv(w).decode("utf-8-sig"))))
    assert len(rows) == 9 and "selected" not in rows[0]
    assert sum(r["fov"] == "Border" for r in rows) == 3


def test_flip_export_never_reorients_source_or_recovery_masks():
    import tifffile

    w = stack()
    original = np.stack(list(w.masks.values()))
    for horizontal, vertical in [(True, False), (False, True), (True, True)]:
        data = w.export(0, True, flip_h=horizontal, flip_v=vertical)
        result = tifffile.imread(io.BytesIO(data))
        expected = original[:, :: -1 if vertical else 1, :: -1 if horizontal else 1]
        np.testing.assert_array_equal(result, expected)
    np.testing.assert_array_equal(
        tifffile.imread(io.BytesIO(w.export(0, True))), original
    )
    state = {
        "flipH": True,
        "flipV": True,
        "activeEvent": 0,
        "events": [
            {
                "index": 1,
                "kind": "Manual flag",
                "flagged": True,
                "box": [0, 10, 8, 19],
                "points": [],
            }
        ],
    }
    w2 = Workspace()
    info, _ = workspace_request(w2, "/resume", dump_session(w, state), None)
    assert info["review"] == state
    np.testing.assert_array_equal(np.stack(list(w2.masks.values())), original)
