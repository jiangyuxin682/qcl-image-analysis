"""Gold selection, drift, crop overrides and reproducible normalization."""

import io
import json
import zipfile

import numpy as np
import pytest

from qcl_analysis.gold import detect_gold, gold_reference
from ui.app_processing import ProcessingState
from ui.reproduction import reproduce


def box(x1, x2, y1=0, y2=1):
    return {"x_min": x1, "x_max": x2, "y_min": y1, "y_max": y2}


@pytest.mark.parametrize(
    "statistic,signal,count",
    [
        ("mean", 23, 5),
        ("median", 3, 5),
        ("trimmed", 3, 3),
        ("percentile", 3, 3),
        ("brightest", 54.5, 2),
        ("mad", 2.5, 4),
    ],
)
def test_statistics(statistic, signal, count):
    image = np.array([[1.0, 2.0, 3.0, 4.0, 105.0]])
    config = {
        "statistic": statistic,
        "weighting": "pooled",
        "position": "right",
        "trim": 20,
        "low": 25,
        "high": 75,
        "count": 2,
        "z": 3.5,
    }
    pixels, stats = gold_reference(image, {"right": box(0, 5)}, config)
    assert len(pixels) == count
    assert stats["combined"]["signal"] == signal
    assert stats["right"]["selected"] == count
    assert stats["right"]["sd"] == pytest.approx(image[tuple(pixels.T)].std(ddof=1))


def test_zero_mad_shared_coordinates_and_weighting():
    first = np.array([[1.0, 1.0, 1.0, 20.0, 1.0]])
    second = np.array([[1.0, 2.0, 3.0, 200.0, 4.0]])
    config = {"statistic": "mad", "z": 3.5, "weighting": "pooled", "position": "right"}
    pixels, stats = gold_reference(
        second, {"right": box(0, 5)}, config, selection_image=first
    )
    assert list(pixels[:, 1]) == [0, 1, 2, 4]
    assert stats["combined"]["signal"] == 2.5
    rois = {"left": box(0, 3), "right": box(3, 5)}
    config.update(statistic="median", position="both")
    assert gold_reference(second, rois, config)[1]["combined"]["signal"] == 3
    config.update(weighting="equal")
    assert gold_reference(second, rois, config)[1]["combined"]["signal"] == 52
    with pytest.raises(ValueError, match="within"):
        gold_reference(
            second, {"left": box(0, 1), "right": box(3, 5)}, config, saved=pixels
        )


def strips(shift=0):
    a = np.ones((80, 110)) * 10
    a[6:74, 7:22] = 20
    a[6:74, 87:102] = 25
    return np.roll(a, shift, axis=1)


@pytest.mark.parametrize("side", ["left", "right", "both"])
def test_detect_partial_height_unequal_brightness_and_gradient(side):
    a = strips() * np.linspace(0.85, 1.15, 80)[:, None]
    if side == "left":
        a[:, 65:] = 9
    if side == "right":
        a[:, :30] = 9
    rois = detect_gold(a, side)
    assert rois == detect_gold(a, side, margin=3)
    assert set(rois) == ({"left", "right"} if side == "both" else {side})
    for name, r in rois.items():
        x = 7 if name == "left" else 87
        assert x < r["x_min"] < r["x_max"] < x + 15
        assert 6 < r["y_min"] < 15 and 65 < r["y_max"] < 74
    with pytest.raises(ValueError, match="No clear"):
        detect_gold(np.ones((80, 110)), side)


@pytest.fixture
def acquisition(tmp_path):
    for i in range(2):
        folder = tmp_path / f"pattern{i}"
        folder.mkdir()
        for w in [1600, 1650]:
            a = strips(i * 4)
            a[8:40, 11 + 4 * i if w == 1600 else 14 + 4 * i] = 42.0
            np.savetxt(folder / f"lineScan_{w}_0invcm.csv", a, delimiter=",")
    state = ProcessingState()
    state.discover({"path": str(tmp_path)})
    state.configure(
        {
            "patterns": ["pattern0", "pattern1"],
            "mapping": {"1600": [], "1650": []},
            "baseline_enabled": {"1600": False, "1650": False},
        }
    )
    return state


def test_detection_inset_default_and_explicit_override(acquisition):
    request = {
        "detect": True,
        "pattern": "pattern0",
        "wavenumber": 1650,
        "position": "right",
    }
    default = acquisition.gold_preview(request)["rois"]["right"]
    previous = acquisition.gold_preview({**request, "margin": 2})["rois"]["right"]
    for axis in ("x", "y"):
        assert default[f"{axis}_min"] == previous[f"{axis}_min"] + 1
        assert default[f"{axis}_max"] == previous[f"{axis}_max"] - 1


def settings(**kw):
    config = {
        "method": "automatic",
        "position": "both",
        "statistic": "median",
        "rois": {"left": box(9, 20, 8, 72), "right": box(89, 96, 8, 72)},
        **kw,
    }
    return {"has_gold": True, "gold_config": config, "n_pixels": 10}


def test_gold_reference_follows_configured_order_and_preserves_replay(acquisition):
    state = acquisition
    state.configure({
        "patterns": ["pattern1", "pattern0"],
        "mapping": {"1650": [], "1600": []},
        "baseline_enabled": {"1600": False, "1650": False},
    })
    stale = settings(reference_pattern="pattern0", reference_band=1650)
    config = state._gold_config(stale)
    assert (config["reference_pattern"], config["reference_band"]) == ("pattern1", 1600)
    saved = state._gold_config(stale, replay=True)
    assert (saved["reference_pattern"], saved["reference_band"]) == ("pattern0", 1650)


def test_tracking_failure_individual_correction_and_ms_overrides(acquisition):
    state = acquisition
    payload = settings(max_shift=2)
    check = state.gold_preview(
        {**payload, "check_all": True, "pattern": "pattern0", "wavenumber": 1600}
    )
    assert "error" in check["positions"]["pattern1"]
    with pytest.raises(ValueError, match="pattern1"):
        state.normalize(payload)
    assert state.stage == "configured" and not state.ref
    payload["gold_config"]["overrides"] = {
        "pattern1": {"left": box(13, 24, 8, 72), "right": box(93, 100, 8, 72)}
    }
    state.normalize(payload)
    assert state.gold_positions["pattern1"]["manual"]
    crop = {
        "roi": box(34, 70, 10, 60),
        "drift": {"reference_pattern": "pattern1", "reuse_gold": True},
    }
    assert state.crop_plan(crop)["rois"]["pattern0"] == box(30, 66, 10, 60)
    crop["drift"]["overrides"] = {"pattern0": {"dx": -3, "dy": 2}}
    result = state.crop(crop)
    assert result["records"][0]["suggested_dx"] == -4
    assert result["rois"]["pattern0"] == box(31, 67, 12, 62)
    for w in state.bands:
        np.testing.assert_array_equal(
            state.crops["pattern0", w], state.ref["pattern0", w][12:62, 31:67]
        )


def test_preview_commit_and_reuse(acquisition):
    s = acquisition
    payload = settings()
    result = s.gold_preview({**payload, "pattern": "pattern1", "wavenumber": 1650})
    assert result["positions"]["pattern1"]["dx"] == 4
    assert s.stage == "configured" and not s.gold_positions
    s.normalize(payload)
    key = ("pattern1", 1650)
    assert (
        s.image({"pattern": key[0], "wavenumber": key[1], "kind": "full_raw"})[
            "i_goldref"
        ]
        == 20
    )
    np.testing.assert_array_equal(s.gold_pixels[key], result["pixels"])
    np.testing.assert_allclose(s.ref[key], s.raw[key] / 20)
    s.normalize(settings(statistic="brightest"))
    assert not np.array_equal(s.gold_pixels[key], s.gold_pixels["pattern1", 1600])
    # Even stale client settings cannot restore the old modes for new processing.
    stale = settings(statistic="brightest", selection="shared", tracking="fixed")
    preview = s.gold_preview({**stale, "pattern": key[0], "wavenumber": key[1]})
    s.normalize(stale)
    assert s.gold_config["selection"] == "independent"
    assert s.gold_config["tracking"] == "auto"
    assert s.gold_positions[key[0]]["dx"] == 4
    np.testing.assert_array_equal(s.gold_pixels[key], preview["pixels"])
    assert not np.array_equal(s.gold_pixels[key], s.gold_pixels["pattern1", 1600])
    assert s.gold_stats[key]["combined"]["signal"] == 42
    with pytest.raises(ValueError, match="ordered"):
        s.normalize(
            settings(rois={"left": box(50, 70), "right": box(60, 80)}, tracking="fixed")
        )
    assert s.gold_stats[key]["combined"]["signal"] == 42


@pytest.mark.parametrize("statistic", ["median", "brightest", "mad"])
def test_gold_project_roundtrip(acquisition, statistic, monkeypatch):
    s = acquisition
    # Build a historical shared-pixel project with saved reference-band coordinates.
    old = settings(
        statistic=statistic, weighting="equal", selection="shared", tracking="auto"
    )
    s.normalize(old)
    saved = {key: s.gold_pixels[key[0], 1600] for key in s.raw}
    s.normalize(old, saved_pixels=saved, saved_positions=s.gold_positions)
    assert s.gold_config["selection"] == "shared"
    if statistic == "brightest":
        # Shared 1600 coordinates miss the displaced bright line at 1650.
        assert s.gold_stats["pattern1", 1650]["left"]["mean"] == 20
    for pattern in s.patterns:
        np.testing.assert_array_equal(
            s.gold_pixels[pattern, 1650], s.gold_pixels[pattern, 1600]
        )
    s.crop(
        {
            "roi": box(30, 73, 9, 63),
            "drift": {
                "reuse_gold": True,
                "reference_pattern": "pattern0",
                "overrides": {"pattern1": {"dx": 3, "dy": -2}},
            },
        }
    )
    s.process({"fourier": {"enabled": False}, "rolling": {"enabled": False}})
    s.calculate({"roi": box(0, 4, 0, 4)})
    package = s.export()
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        meta = json.loads(archive.read("metadata.json"))
        assert "gold_statistics.csv" in archive.namelist()
        assert meta["gold_positions"]["pattern1"]["dx"] == 4
        assert meta["gold_config"]["statistic"] == statistic

    def fail(*args, **kwargs):
        pytest.fail("reproduction must use saved coordinates")

    monkeypatch.setattr("qcl_analysis.gold._select", fail)
    monkeypatch.setattr("qcl_analysis.gold._shift", fail)
    restored, report = reproduce(package)
    assert report["status"] in ("exact", "within_tolerance")
    assert restored.gold_positions == s.gold_positions and restored.on_rois == s.on_rois
    assert restored.gold_config["selection"] == "shared"
    for key in s.raw:
        np.testing.assert_array_equal(restored.gold_pixels[key], s.gold_pixels[key])
        np.testing.assert_array_equal(restored.ref[key], s.ref[key])
    restored._reproduction_inputs.cleanup()
    applied, _ = reproduce(package, external=s, mode="apply")
    config = applied.applied_state()["gold_config"]
    assert "rois" not in config and "overrides" not in config
    assert config["statistic"] == statistic
    assert config["tracking"] == "auto" and config["selection"] == "independent"
    applied._reproduction_inputs.cleanup()


def test_manual_crop_can_override_failed_independent_match(acquisition):
    state = acquisition
    state.normalize(settings(tracking="fixed"))
    state.ref["pattern1", 1600][:] = 1
    drift = {
        "enabled": True,
        "reference_pattern": "pattern0",
        "wavenumber": 1600,
        "side": "right",
    }
    request = {"roi": box(33, 75, 10, 60), "drift": drift}
    with pytest.raises(ValueError, match="pattern1"):
        state.crop_plan(request)
    drift["overrides"] = {"pattern1": {"dx": 3, "dy": 2}}
    plan = state.crop_plan(request)
    assert plan["rois"]["pattern1"] == box(36, 78, 12, 62)
    assert plan["records"][1]["suggested_dx"] is None
    assert plan["records"][1]["error"]


def test_legacy_gold_without_config_or_positions(acquisition):
    state = acquisition
    state.normalize({"has_gold": True, "n_pixels": 10})
    state.crop({"roi": box(35, 70, 4, 60)})
    state.process({"fourier": {"enabled": False}, "rolling": {"enabled": False}})
    state.calculate({"roi": box(0, 3, 0, 3)})
    # Simulate an old recipe that predates per-ROI gold references.
    from test_reproduction import rewrite

    package = state.export()
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        recipe = json.loads(archive.read("recipe.json"))
        meta = recipe["configuration"]
        for field in ("gold_positions", "gold_config", "gold_statistics"):
            del meta[field]
    legacy = rewrite(package, {"recipe.json": json.dumps(recipe).encode()}, rehash=True)
    restored, report = reproduce(legacy)
    assert report["summary"]["mismatch"] == 0
    assert restored.gold_config == {"method": "global", "count": 10}
    restored._reproduction_inputs.cleanup()


@pytest.mark.parametrize("anchor", ["pattern0", "pattern1"])
def test_default_crop_follows_gold_relative_to_drawing_pattern(acquisition, anchor):
    state = acquisition
    state.normalize(settings())
    roi = box(30, 75, 12, 60)
    request = {"roi": roi, "reference_pattern": anchor, "wavenumber": 1650}
    preview = state.crop_plan(request)
    assert preview["rois"][anchor] == roi
    assert preview["settings"]["reuse_gold"]
    assert state.stage == "referenced"
    saved = state.crop(request)
    assert saved["rois"] == preview["rois"]
    assert state.drift["settings"]["reference_pattern"] == anchor
    for i, p in enumerate(state.patterns):
        x = 30 + 4 * (i - state.patterns.index(anchor))
        assert saved["rois"][p] == box(x, x + 45, 12, 60)
        for w in state.bands:
            np.testing.assert_array_equal(
                state.crops[p, w], state.ref[p, w][12:60, x : x + 45]
            )


def test_default_crop_is_fixed_without_gold_and_rejects_out_of_bounds(acquisition):
    state = acquisition
    request = {"roi": box(35, 108, 3, 70)}
    state.normalize(settings())
    for operation in (state.crop_plan, state.crop):
        with pytest.raises(ValueError, match=r"pattern1.*\+4 px"):
            operation(request)
    assert state.stage == "referenced" and not state.crops
    state.normalize({"has_gold": False})
    result = state.crop(request)
    assert not result["settings"]["reuse_gold"]
    assert result["rois"]["pattern0"] == result["rois"]["pattern1"] == request["roi"]
    assert state.crops["pattern1", 1650].shape == (67, 73)


def tilted_image(shift=0):
    y, x = np.indices((140, 210))
    a = np.ones_like(x, dtype=float)
    a[23:34, 76:84] = 3.5  # compact bright feature on the MS
    for start, slope, intensity in [(16, 0.09, 2), (172, -0.07, 2.2)]:
        left = start + np.rint(slope * y).astype(int) + shift
        a[(y >= 12) & (y < 128) & (x >= left) & (x < left + 15)] = intensity
    return a * np.linspace(0.94, 1.06, len(a))[:, None]


@pytest.mark.parametrize("position", ["left", "right", "both"])
def test_gold_tilt_tracks_real_pixels_and_keeps_inset(position):
    from qcl_analysis.gold import gold_plan

    raw = {("p0", 1500): tilted_image(), ("p1", 1500): tilted_image(-4)}
    rois = detect_gold(raw["p0", 1500], position)
    for side, r in rois.items():
        slope = 0.09 if side == "left" else -0.07
        assert r["slope"] == pytest.approx(slope, abs=0.01)
        assert r["y_max"] - r["y_min"] > 90
    opts = {
        "position": position,
        "reference_pattern": "p0",
        "reference_band": 1500,
        "tracking": "auto",
        "max_shift": 20,
        "rois": rois,
        "weighting": "equal",
        "statistic": "median",
    }
    plan = gold_plan(raw, ["p0", "p1"], opts)
    for p, dx in [("p0", 0), ("p1", -4)]:
        assert plan[p]["dx"] == dx and plan[p]["dy"] == 0
        im = raw[p, 1500]
        pixels, stats = gold_reference(im, plan[p]["rois"], opts)
        assert im[tuple(pixels.T)].min() > 1.8
        assert len(pixels) == sum(
            (r["x_max"] - r["x_min"]) * (r["y_max"] - r["y_min"]) for r in rois.values()
        )
        assert stats["combined"]["selected"] == len(pixels)
        for side, r in rois.items():
            assert plan[p]["rois"][side]["slope"] == r["slope"]
            assert plan[p]["rois"][side]["y_min"] == r["y_min"]
        outside = pixels.copy()
        outside[0] = [30, 90]
        with pytest.raises(ValueError, match="within the committed"):
            gold_reference(im, plan[p]["rois"], opts, saved=outside)


def test_gold_rejects_compact_ms_spot_and_ambiguous_strips():
    image = np.ones((260, 350))
    image[71:82, 125:133] = 2
    with pytest.raises(ValueError, match="No clear left"):
        detect_gold(image, "left")
    image[20:240, 25:40] = 3
    image[20:240, 65:80] = 3
    with pytest.raises(ValueError, match="Ambiguous left"):
        detect_gold(image, "left")


def test_tilted_roi_manual_override_compares_x_at_matching_height():
    from qcl_analysis.gold import gold_plan

    raw = {("a", 1500): tilted_image(), ("b", 1500): tilted_image()}
    opts = {
        "position": "left",
        "reference_pattern": "a",
        "reference_band": 1500,
        "tracking": "auto",
        "max_shift": 20,
        "rois": {"left": dict(**box(26, 34, 10, 130), slope=0.1)},
        "overrides": {"b": {"left": box(23, 31, 30, 50)}},
    }
    plan = gold_plan(raw, ["a", "b"], opts)
    assert plan["b"]["manual"] and plan["b"]["dx"] == 0
    assert "slope" not in plan["b"]["rois"]["left"]


def test_tilted_gold_project_round_trip(tmp_path):
    for i in range(2):
        folder = tmp_path / f"pattern{i}"
        folder.mkdir()
        np.savetxt(
            folder / "lineScan_1500_0invcm.csv", tilted_image(i * 3), delimiter=","
        )
    s = ProcessingState()
    s.discover({"path": str(tmp_path)})
    s.configure(
        {
            "patterns": ["pattern0", "pattern1"],
            "mapping": {"1500": []},
            "baseline_enabled": {"1500": False},
        }
    )
    req = {"pattern": "pattern0", "wavenumber": 1500, "position": "both"}
    rois = s.gold_preview(dict(req, detect=True))["rois"]
    params = settings(rois=rois)
    preview = s.gold_preview(dict(req, **params, check_all=True))
    s.normalize(params)
    np.testing.assert_array_equal(preview["pixels"], s.gold_pixels["pattern0", 1500])
    s.crop({"roi": box(50, 150, 40, 100)})
    assert s.on_rois["pattern1"].x_min == 53
    s.process(
        {
            "fourier": {
                "mode": "adaptive_butterworth",
                "profile": "general",
                "real_padding": True,
            },
            "rolling": {"enabled": False},
        }
    )
    s.calculate({"roi": box(0, 5, 0, 5)})
    restored, report = reproduce(s.export())
    try:
        assert report["summary"]["mismatch"] == 0
        assert restored.gold_positions == s.gold_positions
        for key in s.raw:
            np.testing.assert_array_equal(restored.gold_pixels[key], s.gold_pixels[key])
            np.testing.assert_array_equal(restored.ref[key], s.ref[key])
    finally:
        restored._reproduction_inputs.cleanup()
