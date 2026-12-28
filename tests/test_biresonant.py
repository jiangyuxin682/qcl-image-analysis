"""Optional processing checks on the local biresonant acquisition.

Copy configs/biresonant.example.json to gitignored data/biresonant.json
and set the path to the local pattern0 folder.
The fixed crop and R0 below are numerical test inputs, not experimental labels.
"""

import json
from pathlib import Path

import numpy as np
import pytest

from ui.app_processing import ProcessingState

CONFIG = Path(__file__).resolve().parents[1] / "data" / "biresonant.json"


@pytest.fixture(scope="module")
def acquisition():
    if not CONFIG.is_file():
        pytest.skip("Local biresonant test data not configured")
    config = json.loads(CONFIG.read_text())
    if not Path(config["path"]).is_dir():
        pytest.skip("Biresonant acquisition is offline")
    state = ProcessingState()
    state.discover({"path": config["path"]})
    return state, config


def test_right_gold_across_measured_bands(acquisition):
    state, config = acquisition
    pattern = config["pattern"]
    bands = config["bands"]
    state.configure(
        {
            "patterns": [pattern],
            "mapping": {w: [] for w in bands},
            "baseline_enabled": {w: False for w in bands},
        }
    )
    side = config["gold_side"]
    for w in bands:
        assert state.raw[pattern, w].shape == (260, 320)
        result = state.gold_preview(
            {"pattern": pattern, "wavenumber": w, "detect": True, "position": side}
        )
        roi = result["rois"][side]
        assert 295 <= roi["x_min"] < roi["x_max"] <= 312
        assert roi["y_max"] - roi["y_min"] > 220

    state.normalize(
        {
            "has_gold": True,
            "gold_config": {
                "method": "manual",
                "position": side,
                "statistic": "median",
                "rois": {side: config["gold_roi"]},
            },
        }
    )
    for key, raw in state.raw.items():
        expected = np.median(raw[7:250, 298:308])
        np.testing.assert_allclose(state.ref[key], raw / expected)


def test_two_point_baselines(acquisition):
    state, config = acquisition
    pattern = config["pattern"]
    mapping = config["mapping"]
    assert mapping == {
        "1085": [1070, 1100],
        **{str(w): [1502, 1799] for w in config["bands"] if 1555 <= w <= 1760},
    }
    state.configure({"mapping": mapping, "patterns": [pattern]})
    state.normalize(
        {
            "has_gold": True,
            "gold_config": {
                "method": "manual",
                "position": config["gold_side"],
                "rois": {config["gold_side"]: config["gold_roi"]},
            },
        }
    )
    state.crop({"roi": {"x_min": 35, "x_max": 268, "y_min": 12, "y_max": 245}})
    state.process({"fourier": {"enabled": False}, "rolling": {"enabled": False}})
    state.calculate({"roi": {"x_min": 0, "x_max": 10, "y_min": 0, "y_max": 10}})
    state.correct_baseline({})
    assert set(state.baselines) == {(pattern, int(w)) for w in mapping}
    for band, (low, high) in mapping.items():
        center = int(band)
        weight = (center - low) / (high - low)
        baseline = (1 - weight) * state.absorbance[
            pattern, low
        ] + weight * state.absorbance[pattern, high]
        result = state.baselines[pattern, center].corrected
        assert np.isfinite(result).all()
        np.testing.assert_allclose(
            result, state.absorbance[pattern, center] - baseline, atol=1e-13
        )


def test_single_band_spatial_validation(acquisition):
    """Exercise the complete spatial path without labelling any peak as noise."""
    state, config = acquisition
    pattern = config["pattern"]
    state.configure({"mapping": config["mapping"], "patterns": [pattern]})
    state.normalize(
        {
            "has_gold": True,
            "gold_config": {
                "method": "manual",
                "position": "right",
                "statistic": "median",
                "rois": {"right": config["gold_roi"]},
            },
        }
    )
    state.crop({"roi": {"x_min": 35, "x_max": 268, "y_min": 12, "y_max": 245}})
    key = {"pattern": pattern, "wavenumber": 1658}
    spectrum = state.spatial_job(
        {**key, "inspection": {"source": "single"}}, inspection=True
    )
    peak = spectrum["peaks"][0]
    pair = {k: peak[k] for k in ("fy", "fx", "sigma_y", "sigma_x")}
    settings = {
        "fourier": {"notches": [{**pair, "strength": 0.9}]},
        "rolling": {"method": "polynomial", "order": 1},
    }
    preview = state.preview({**key, **settings})
    assert preview["metrics"]["peaks"][0]["attenuation_pct"] == pytest.approx(90)
    result = state.spatial_job(
        {**key, **settings, "validation": {"positions": 2, "widths": [2, 8, 60]}}
    )
    assert state.stage == "cropped"
    assert len(result["rows"]) == 24
    for row in result["summary"]:
        assert row["peak_pct_n"] == row["integral_pct_n"] == row["width_pct_n"] == 2
        if row["stage"] == "Original":
            assert row["peak_pct"] == pytest.approx(100)
