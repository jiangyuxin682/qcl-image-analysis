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
        "tracking": "auto",
        "rois": {"left": box(9, 20, 8, 72), "right": box(89, 96, 8, 72)},
        **kw,
    }
    return {"has_gold": True, "gold_config": config, "n_pixels": 10}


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
    s.normalize(settings(statistic="brightest", selection="shared"))
    np.testing.assert_array_equal(s.gold_pixels[key], s.gold_pixels["pattern1", 1600])
    assert s.gold_stats[key]["combined"]["signal"] == 20
    with pytest.raises(ValueError, match="ordered"):
        s.normalize(
            settings(rois={"left": box(50, 70), "right": box(60, 80)}, tracking="fixed")
        )
    assert s.gold_stats[key]["combined"]["signal"] == 20


@pytest.mark.parametrize("statistic", ["median", "brightest", "mad"])
def test_gold_project_roundtrip(acquisition, statistic, monkeypatch):
    s = acquisition
    s.normalize(settings(statistic=statistic, weighting="equal", selection="shared"))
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
    for key in s.raw:
        np.testing.assert_array_equal(restored.gold_pixels[key], s.gold_pixels[key])
        np.testing.assert_array_equal(restored.ref[key], s.ref[key])
    restored._reproduction_inputs.cleanup()
    applied, _ = reproduce(package, external=s, mode="apply")
    config = applied.applied_state()["gold_config"]
    assert "rois" not in config and "overrides" not in config
    assert config["statistic"] == statistic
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
