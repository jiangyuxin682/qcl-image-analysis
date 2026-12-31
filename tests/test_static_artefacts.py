"""Native-pixel artefacts are local to the segmentation snapshot."""

import io
import json
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest
import tifffile

from ui.segmentation import STAGES, Segmentation
from ui.static_artefacts import peaks


def load_stack(other=True):
    data = np.zeros((18, 64, 64), np.float32)
    data[:, 8:11, 8:11] = 1
    data[:, 40:43, 40:43] = -1
    data[6:10, 31:34, 31:34] = 1
    data[:, 52:55, 13:16] = 1
    second = -np.roll(data, 2, axis=1)
    second[:, :, 13:16] = 0
    images = {1555: data}
    if other:
        images[1658] = second
    rows = [
        {"pattern": str(i), "wavenumber": w, "frame": i, "created_timestamp": float(i)}
        for w in images
        for i in range(18)
    ]
    state = SimpleNamespace(
        qc=pd.DataFrame(rows),
        bands=list(images),
        crops=True,
        version=1,
        stage_arrays=lambda key: (
            dict.fromkeys(STAGES) | {"baseline": images[key[1]][int(key[0])]}
        ),
    )
    seg = Segmentation()
    loaded = seg.load(state, {"stage": "baseline", "version": 1, "band": 1555})
    json.dumps(loaded)
    return seg, loaded, data


def test_both_signs_different_polarities_shift_and_no_cross_band_copy():
    seg, loaded, data = load_stack()
    s = seg.editor
    assert loaded["static"]["regions"] == 2
    assert {p["bright"] for p in loaded["static"]["evidence"]} == {True, False}
    assert s.static.mask[9, 9] and s.static.mask[41, 41]
    assert (
        not s.static.mask[11, 9]
        and not s.static.mask[32, 32]
        and not s.static.mask[53, 14]
    )
    assert not peaks(data[:11])
    assert load_stack(False)[1]["static"]["regions"] == 3
    s.runner = Mock()
    s.runner.segment.return_value = np.zeros((64, 64), np.int32)
    s.segment(
        7,
        {
            "model": "cpsam_v2",
            "device": "auto",
            "invert": False,
            "diameter": 0,
            "flow_threshold": 0.4,
            "cellprob_threshold": 0,
            "min_size": 1,
        },
    )
    frame = s.runner.segment.call_args.args[0]
    assert frame[9, 9] == frame[41, 41] == 0
    assert frame[32, 32] == 1
    np.testing.assert_array_equal(s.stack, data)
    with pytest.raises(ValueError, match="Reload"):
        s.set_static("toggle", {})
    s.masks = dict(enumerate(np.zeros_like(data, dtype=np.int32)))
    events = s.temporal({"followup": 6}, spots={})["issues"]
    assert any(e["box"][:2] == [31, 31] for e in events)
    assert all(e["box"][:2] != [8, 8] for e in events)
    s.masks[0][7:12, 7:12] = 1
    assert tifffile.imread(io.BytesIO(s.export(0, False))).max() == 1
    assert not tifffile.imread(io.BytesIO(s.export(0, False, signal={}))).any()


def test_manual_map_and_tiff_round_trip():
    seg, loaded, _ = load_stack()
    s = seg.editor

    def request(path, **kw):
        return seg.request(
            None, path, json.dumps({"index": 0, "token": s.token, **kw}).encode(), None
        )[0]

    assert not request("/static", action="toggle")["static"]["enabled"]
    assert s.static.excluded is None
    assert request("/static", action="point", point=[9, 9])["static"]["regions"] == 1
    assert request("/static", action="point", point=[20, 20])["static"]["manual"]
    data = request("/static-export")
    assert tifffile.imread(io.BytesIO(data))[20, 20]
    request("/static", action="reset")
    assert not s.static.mask[20, 20]
    with pytest.raises(ValueError, match="replaced"):
        seg.request(None, "/static-import", data, loaded["token"])
    seg.request(None, "/static-import", data, s.token)
    assert s.static.mask[20, 20] and not s.static.mask[9, 9]
    f = io.BytesIO()
    tifffile.imwrite(f, np.zeros((10, 10), np.uint8))
    with pytest.raises(ValueError, match="dimensions"):
        seg.request(None, "/static-import", f.getvalue(), s.token)
    assert s.static.mask[20, 20]


def test_transient_on_a_fixed_spot_requires_temporal_support():
    seg, loaded, _ = load_stack()
    s = seg.editor
    s.stack[7, 8:11, 8:11] += 2
    s.masks = dict(enumerate(np.zeros_like(s.stack, dtype=np.int32)))
    assert s.static.corrected(s.stack[7])[9, 9] == 2
    req = json.dumps({"index": 0, "token": loaded["token"], "settings": {}}).encode()
    partial = seg.request(None, "/spots", req, None)[0]["issues"]
    assert not any(e["box"][:2] == [8, 8] for e in partial)
    events = s.temporal({"followup": 6}, spots={})["issues"]
    assert not any(list(e["box"][:2]) == [8, 8] for e in events)
    for t in (6, 8):
        s.masks[t][4:15, 4:15] = 1
    events = s.temporal({"followup": 6}, spots={})["issues"]
    assert any(
        e["kind"] == "Supported small signal" and e["box"][:2] == [8, 8] for e in events
    )


def test_passing_masks_do_not_override_a_fixed_spot():
    seg, _, _ = load_stack()
    s = seg.editor
    s.stack[7, 8:11, 8:11] += 2
    s.masks = dict(enumerate(np.zeros_like(s.stack, dtype=np.int32)))
    for t in (4, 10):
        s.masks[t][4:15, 4:15] = 1
    events = s.temporal({"followup": 6}, spots={})["issues"]
    assert not any(e.get("action") == "spot" and e["box"][:2] == [8, 8] for e in events)
    assert s.static.near({"points": [[11, 9]], "box": [11, 9, 12, 10]})
    assert not s.static.mask[9, 11]


def test_review_ambiguous_location_once_and_refine_only_clear_frames():
    from ui.static_artefacts import StaticMap, confirmed

    seg, _, _ = load_stack()
    s = seg.editor
    p = peaks(s.stack)[0]
    uncertain = []
    mask, evidence = confirmed(
        s.stack.shape[1:], [p], {1600: [p], 1700: []}, uncertain=uncertain
    )
    assert len(uncertain) == 1 and not mask.any()
    s.static = StaticMap(s.stack, mask, evidence, uncertain=uncertain * 2)
    assert len(s.static.info()["uncertain"]) == 1
    s.set_static("confirm", {"candidate": 0})
    assert s.static.mask[9, 9] and not s.static.info()["uncertain"]
    s.set_static("reset", {})
    s.set_static("keep", {"candidate": 0})
    labels = dict(enumerate(np.zeros_like(s.stack, dtype=np.int32)))
    assert not s.static.refine(s.stack, labels) and not s.static.mask.any()
    s.set_static("reset", {})
    for t in range(12):
        labels[t][4:15, 4:15] = 1
    assert not s.static.refine(s.stack, labels) and not s.static.mask.any()
    for t in range(12):
        labels[t].fill(0)
    labels[5][8:11, 8:11] = 2
    labels[7][4:15, 4:15] = 1
    s.masks = labels
    s.settings = {"source": "imported"}
    req = json.dumps({"index": 0, "token": s.token}).encode()
    with pytest.raises(ValueError, match="unedited"):
        seg.request(None, "/refine-static", req, None)
    s.settings = {"model": "cpsam_v2"}
    result = seg.request(None, "/refine-static", req, None)[0]
    assert result["rerun"] == [5] and result["static"]["refined"] == 1
    assert s.static.mask[9, 9] and not s.static.info()["uncertain"]


def test_stationary_unlabelled_location_reported_once_in_processing():
    seg, _, _ = load_stack()
    s = seg.editor
    s.masks = dict(enumerate(np.zeros_like(s.stack, dtype=np.int32)))
    items = s.temporal({"followup": 6}, spots={})["issues"]
    recurring = [
        e
        for e in items
        if e["kind"] == "Possible artefact" and e["box"][:2] == [13, 52]
    ]
    assert len(recurring) == 1
    assert recurring[0]["repeated"] == 18
