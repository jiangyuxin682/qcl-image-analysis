import io
from unittest.mock import Mock

import numpy as np
import pytest

tifffile = pytest.importorskip("tifffile")
pytest.importorskip("PIL")
from ui.app_tracking import Workspace, preview, read_stack


def encode(array, **kwargs):
    buf = io.BytesIO()
    tifffile.imwrite(buf, array, **kwargs)
    return buf.getvalue()


@pytest.mark.parametrize("dtype", ["uint8", "uint16", "float32"])
def test_time_pages(dtype):
    stack = np.arange(3 * 24 * 32).reshape(3, 24, 32).astype(dtype)
    np.testing.assert_array_equal(
        read_stack(encode(stack, photometric="minisblack")), stack
    )


def test_reject_rgb_and_z():
    with pytest.raises(ValueError, match="grayscale"):
        read_stack(encode(np.zeros((32, 32, 3), np.uint8), photometric="rgb"))
    with pytest.raises(ValueError, match="ZYX"):
        read_stack(encode(np.zeros((2, 32, 32)), metadata={"axes": "ZYX"}))


def test_z_as_time_requires_confirmation_and_preserves_order():
    s = Workspace()
    frames = np.arange(4 * 24 * 32, dtype=np.uint16).reshape(4, 24, 32)
    old = s.load(encode(frames[0]))
    raw = encode(frames, imagej=True, metadata={"axes": "ZYX"})
    with pytest.raises(ValueError, match="ZYX"):
        s.load(raw)
    assert s.token == old["token"]
    s.load(raw, z_as_time=True)
    np.testing.assert_array_equal(s.stack, frames)
    with pytest.raises(ValueError, match="TZYX"):
        s.load(
            encode(frames.reshape(2, 2, 24, 32), metadata={"axes": "TZYX"}),
            z_as_time=True,
        )


def test_independent_masks_and_settings():
    s = Workspace()
    frames = np.arange(2 * 24 * 32, dtype=np.uint16).reshape(2, 24, 32)
    s.load(encode(frames, photometric="minisblack"))
    s.model_key = ("cpsam_v2", "cpu")
    s.model = Mock(device="cpu")
    cfg = {
        "model": "cpsam_v2",
        "device": "cpu",
        "diameter": 0,
        "min_size": 15,
        "flow_threshold": 0.4,
        "cellprob_threshold": 0,
        "invert": True,
    }
    for i in (1, 0):
        mask = np.zeros_like(frames[i])
        mask[4:8, 4:8] = i + 1
        s.model.eval.return_value = (mask, None, None)
        assert s.segment(i, cfg)["count"] == 1
        np.testing.assert_array_equal(
            s.model.eval.call_args.args[0], -frames[i].astype(float)
        )
        assert preview(frames[i], mask, "Outline") != preview(
            frames[i], mask, "Original"
        )
    result = tifffile.imread(io.BytesIO(s.export(0, True)))
    assert result[:, 5, 5].tolist() == [1, 2]
    np.testing.assert_array_equal(s.stack, frames)
    s.segment(0, dict(cfg, diameter=20))
    with pytest.raises(ValueError, match="Segment"):
        s.export(0, True)
    assert set(s.masks) == {0}


@pytest.mark.parametrize("same_app", [True, False])
def test_busy_port(monkeypatch, same_app):
    import errno

    from ui import app_tracking

    bind = Mock(side_effect=OSError(errno.EADDRINUSE, "Port in use"))
    monkeypatch.setattr(app_tracking, "ThreadingHTTPServer", bind)
    monkeypatch.setattr(app_tracking, "workbench_running", lambda port: same_app)
    opened = Mock()
    monkeypatch.setattr(app_tracking.webbrowser, "open", opened)
    if same_app:
        app_tracking.launch(8768, no_browser=True)
        opened.assert_not_called()
        app_tracking.launch(8768, no_browser=False)
        opened.assert_called_once_with("http://127.0.0.1:8768/", new=2)
    else:
        with pytest.raises(SystemExit, match="--port 0"):
            app_tracking.launch(8768, no_browser=False)
        opened.assert_not_called()


def correction_workspace():
    y, x = np.mgrid[:48, :64]
    region = ((x - 20) ** 2 + (y - 24) ** 2 < 13**2) | (
        (x - 41) ** 2 + (y - 24) ** 2 < 13**2
    )
    masks = np.zeros((3, 48, 64), dtype=np.uint16)
    masks[:, region] = 11
    masks[:, 2:6, 2:6] = 5
    s = Workspace()
    s.load(encode(masks.astype("float32"), photometric="minisblack"))
    s.import_masks(encode(masks, photometric="minisblack"))
    return s, masks


@pytest.mark.parametrize(
    ("action", "points"),
    [
        ("split", [[31, 5], [31, 44]]),
        ("watershed", [[20, 24]]),
        ("seeds", [[20, 24], [41, 24]]),
    ],
)
def test_splits_are_local_and_reversible(action, points):
    s, original = correction_workspace()
    req = {"action": action, "points": points}
    data, mime = s.edit(1, {**req, "preview": True})
    assert mime == "image/png" and data.startswith(b"\x89PNG")
    np.testing.assert_array_equal(s.masks[1], original[1])
    assert s.edit(1, req)[0]["count"] == 3
    split = s.masks[1]
    assert split[24, 20] != split[24, 41]
    np.testing.assert_array_equal(split > 0, original[1] > 0)
    assert split[3, 3] == 5
    updated = tifffile.imread(io.BytesIO(s.export(1, True)))
    np.testing.assert_array_equal(updated[[0, 2]], original[[0, 2]])
    np.testing.assert_array_equal(updated[1], split)
    np.testing.assert_array_equal(
        tifffile.imread(io.BytesIO(s.export(1, True, True))), original
    )
    for op, expected in [
        ("undo", original[1]),
        ("redo", split),
        ("reset", original[1]),
        ("undo", split),
    ]:
        s.edit(1, {"action": op})
        np.testing.assert_array_equal(s.masks[1], expected)


def test_draw_delete_merge_and_invalid_edits():
    s, masks = correction_workspace()
    s.edit(0, {"action": "draw", "points": [[9, 2], [15, 2], [15, 6], [9, 6]]})
    assert s.masks[0][4, 12] == 12
    s.edit(0, {"action": "merge", "points": [[3, 3], [12, 4]]})
    assert s.masks[0][4, 12] == 5
    s.edit(0, {"action": "delete", "points": [[12, 4]]})
    assert s.masks[0][3, 3] == 0
    s.edit(0, {"action": "undo"})
    s.edit(0, {"action": "reset"})
    assert not s.history.redo[0]
    for op, points in [
        ("delete", [[0, 0]]),
        ("split", [[18, 24], [20, 24]]),
        ("draw", [[1, 1], [7, 1], [7, 7]]),
        ("seeds", [[3, 3], [20, 24]]),
    ]:
        with pytest.raises(ValueError):
            s.edit(0, {"action": op, "points": points})
    np.testing.assert_array_equal(s.masks[0], masks[0])


def test_mask_import_validation_and_roundtrip():
    s, masks = correction_workspace()
    for invalid in [masks[:2], masks.astype(float), -masks.astype(int)]:
        with pytest.raises(ValueError):
            s.import_masks(encode(invalid, photometric="minisblack"))
    np.testing.assert_array_equal(s.masks[1], masks[1])
    assert s.import_masks(s.export(0, True))["counts"] == [2, 2, 2]


def temporal_case(sequence):
    masks = np.zeros((len(sequence), 40, 64), dtype=np.uint16)
    for i, n in enumerate(sequence):
        for j in range(n):
            masks[i, 10:30, 8 + j * 48 // n : 8 + (j + 1) * 48 // n] = 3 + ((j + i) % n)
    s = Workspace()
    s.load(encode(masks.astype("float32"), photometric="minisblack"))
    s.import_masks(encode(masks, photometric="minisblack"))
    return s, masks


def test_temporal_review_and_auto():
    s, masks = temporal_case([2, 2, 1, 2, 2])
    result = s.temporal({})
    assert len(result["issues"]) == 1
    item = result["issues"][0]
    assert item["strong"] and item["change"] == 0 and len(item["points"]) == 2
    assert not result["updates"]
    assert item["index"] == 2 and item["kind"] == "Possible merge"
    np.testing.assert_array_equal(s.masks[2], masks[2])
    result = s.temporal({}, True)
    assert result["updates"][2]["count"] == 2
    assert s.masks[2][15, 12] != s.masks[2][15, 45]
    np.testing.assert_array_equal(s.masks[2] > 0, masks[2] > 0)
    assert not s.temporal({})["issues"]
    s.edit(2, {"action": "undo"})
    np.testing.assert_array_equal(s.masks[2], masks[2])


def test_temporal_persistent_drop_and_true_increase():
    s, _ = temporal_case([2, 2, 1, 1, 1])
    result = s.temporal({}, True)
    assert not result["updates"]
    assert result["issues"][0]["kind"] == "Count decrease"
    assert result["issues"][0]["points"]
    s, _ = temporal_case([1, 1, 2, 2, 2])
    result = s.temporal({}, True)
    assert [v["kind"] for v in result["issues"]] == ["Possible division"]
    assert not result["updates"]
    assert not s.temporal({"increases": False})["issues"]


def test_temporal_area_exemption_gap_and_edges():
    s, _ = temporal_case([2, 2, 1, 2, 2])
    s.masks[2][10:16] = 0
    result = s.temporal({}, True)
    assert result["issues"][0]["kind"] == "Area loss"
    assert not result["updates"] and not result["issues"][0]["points"]
    assert s.temporal({"decrease": 30})["issues"][0]["points"]
    s, _ = temporal_case([1, 1, 0, 1, 1])
    issue = s.temporal({})["issues"][0]
    assert issue["kind"] == "Possible gap" and not issue["points"]
    s, _ = temporal_case([2, 2, 1, 2, 2])
    for frame in s.masks.values():
        frame[:10] = frame[10]
    assert not s.temporal({})["issues"]
    assert s.temporal({"exclude_edges": False})["issues"]


def test_three_temporal_seeds_and_protect_manual_edits():
    s, _ = temporal_case([3, 3, 1, 3, 3])
    result = s.temporal({}, True)
    assert not result["updates"]
    item = result["issues"][0]
    assert len(item["points"]) == 3
    assert s.edit(2, {"action": "temporal", "points": item["points"]})[0]["count"] == 3
    s, _ = temporal_case([2, 2, 1, 2, 2])
    s.edit(2, {"action": "draw", "points": [[1, 1], [3, 1], [3, 3], [1, 3]]})
    assert not s.temporal({}, True)["updates"]
    with pytest.raises(ValueError, match="persistence"):
        s.temporal({"window": 1})
    del s.masks[0]
    with pytest.raises(ValueError, match="every frame"):
        s.temporal({})
