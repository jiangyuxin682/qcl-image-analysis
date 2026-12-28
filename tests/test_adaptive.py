"""Regression checks for General APS and non-mutating cutoff recommendations."""

from copy import deepcopy

import numpy as np
import pytest

from qcl_analysis.adaptive import (
    FREQUENCIES,
    BandAnalysis,
    detect,
    edited_peaks,
    estimate,
    feature_limit,
    recommend,
)
from qcl_analysis.fourier import apply_adaptive_filter
from ui.app_processing import ProcessingState


def frames(count=7, shape=(127, 141), freq=(0.185, 0.093)):
    rng = np.random.default_rng(315)
    y, x = np.indices(shape)
    images = {}
    for n in range(count):
        a = 1 + 0.01 * rng.normal(size=shape)
        if freq is not None:
            dx, dy = rng.uniform(-0.005, 0.005, 2)
            a += 0.12 * np.sin(
                2 * np.pi * ((freq[0] + dx) * x + (freq[1] + dy) * y) + n
            )
        images[f"pattern{n}"] = a
    return images


def test_general_discovery_uses_tolerance_and_both_conjugates():
    arrays = frames()
    d = detect(arrays, {})
    p = d.peaks[0]
    assert p["active"] and p["confidence"] == "High" and d.frames == 7
    assert (p["fx"], p["fy"]) == pytest.approx((0.185, 0.093), abs=0.01)
    assert not detect(arrays, {"peak_tolerance": 0}).peaks[0]["active"]
    edits = [{"fx": -p["fx"], "fy": -p["fy"], "active": False}]
    toggled = edited_peaks(d, edits, 0.025)
    assert not toggled[0]["active"] and d.peaks[0]["active"]
    manual = edited_peaks(d, [{"fx": 0.35, "fy": -0.19, "active": True}], 0.025)
    assert manual[-1]["confidence"] == "Manual"
    assert edited_peaks(d, [], 0.025)[0]["active"]
    out = apply_adaptive_filter(arrays["pattern0"], peaks=d.peaks, cutoff=None)
    assert np.std(out.filtered) < 0.5 * np.std(arrays["pattern0"])
    assert out.filtered.mean() == pytest.approx(arrays["pattern0"].mean())
    assert np.max(abs(np.fft.ifft2(np.fft.ifftshift(out.spectrum_after)).imag)) < 1e-12


def test_single_anchor_and_weak_spectrum():
    a = frames()
    d = detect(a, {"peak_source": "single", "source_pattern": "pattern3"})
    assert d.frames == 1 and d.anchor == "pattern3"
    single = detect({"pattern3": a["pattern3"]}, {})
    np.testing.assert_allclose(single.image, d.image)
    rng = np.random.default_rng(107)
    noise = rng.normal(1, 0.02, (124, 140))
    f = {"mode": "adaptive_butterworth", "profile": "general", "butterworth_order": 3}
    q = {"fourier": f, "rolling": {"enabled": False}}
    assert not any(p["active"] for p in detect({"a": noise}, {}).peaks)
    output, _ = ProcessingState.process_image(noise, q)
    np.testing.assert_allclose(
        output.mask,
        1 / (1 + (np.hypot(output.fy[:, None], output.fx[None, :]) / 0.35) ** 6),
    )
    f["mode"] = "adaptive"
    output, _ = ProcessingState.process_image(noise, q)
    np.testing.assert_array_equal(output.filtered, noise)


def test_floor_confidence_preferences_and_feature_constraint():
    power = 1 + 120 * np.exp(-((FREQUENCIES / 0.1) ** 2))
    changing = power.copy()
    changing[40:45] = 8
    assert estimate(changing, 2, "balanced")["confidence"] == "Low"
    assert estimate(power, 2, "balanced")["confidence"] == "High"
    assert (
        estimate(power, 2, "noise")["cutoff"] < estimate(power, 2, "detail")["cutoff"]
    )
    assert estimate(np.zeros(50), 2, "balanced")["cutoff"] is None
    result = recommend({1: power, 2: changing}, {1: 2, 2: 2}, {}, 1)
    assert result["used"] == 1 and result["cutoff"] == result["bands"][0]["cutoff"]
    assert feature_limit({"unit": "px", "width": 3}, 2) == feature_limit({}, 2) == 0.34
    protected = recommend({1: power}, {1: 2}, {"protect": True}, 1)
    assert protected["cutoff"] == 0.34 and protected["cutoff"] > result["cutoff"]
    impossible = recommend(
        {1: power}, {1: 2}, {"protect": True, "width": 2, "recovery": 99}, 1
    )
    assert impossible["cutoff"] is None and impossible["reason"]


def test_recommendation_uses_all_bands_without_changing_committed_data():
    s = ProcessingState()
    arrays = frames()
    s.patterns = list(arrays)
    s.bands = [1010, 1040]
    s.crops = {(p, w): a * (w / 1000) for p, a in arrays.items() for w in s.bands}
    s.stage = "cropped"
    payload = {
        "fourier": {
            "mode": "adaptive_butterworth",
            "profile": "general",
            "enabled": True,
        },
        "rolling": {"enabled": False},
        "pattern": "pattern0",
        "wavenumber": 1010,
    }
    original = deepcopy(payload)
    report = s.cutoff_recommendation(payload)
    assert report["completed"] == 1 and not report["done"]
    report = s.cutoff_recommendation(payload)
    assert report["done"] and report["count"] == 2
    assert (
        s.stage == "cropped" and not s.ff and not s.parameters and original == payload
    )
    p = s.preview(payload)["peak_info"]["peaks"][0]
    payload["peak_edits"] = {"1010": [{"fx": p["fx"], "fy": p["fy"], "active": False}]}
    for pat in ("pattern0", "pattern3"):
        result = s.preview(dict(payload, pattern=pat))
        assert not result["peak_info"]["peaks"][0]["active"]
        assert result["peak_info"]["anchors"] == len(arrays)
    s.process(payload)
    assert s.parameters["peak_edits"] == payload["peak_edits"]
    assert "_peaks" not in s.parameters
    assert np.std(s.ff["pattern0", 1040].filtered) < np.std(
        s.ff["pattern0", 1010].filtered
    )
    s.clear_processed()
    assert not s._band_analysis


def test_per_image_gain_and_protected_frequencies():
    a = frames()
    cache = BandAnalysis()
    _, peaks = cache.plan(a, {"profile": "general"}, [])
    first, second = [
        apply_adaptive_filter(x, peaks=peaks, protection=0.08)
        for x in list(a.values())[:2]
    ]
    assert not np.array_equal(first.mask, second.mask)
    protected = np.hypot(first.fx, first.fy[:, None]) <= 0.08
    assert np.all(first.adaptive_mask[protected] == 1)
    np.testing.assert_array_equal(
        apply_adaptive_filter(
            a["pattern0"], peaks=peaks, strength=0, cutoff=None
        ).filtered,
        a["pattern0"],
    )


@pytest.mark.parametrize(
    "settings",
    [
        {"min_frequency": -0.1},
        {"min_persistence": 101},
        {"peak_tolerance": 0.5},
        {"peak_source": "wrong"},
        {"sensitivity": "wrong"},
    ],
)
def test_detection_validation(settings):
    with pytest.raises(ValueError):
        detect(frames(1), settings)


def test_disabled_center_is_protected_inside_adjacent_peak_window():
    y, x = np.indices((64, 64))
    image = 1 + np.sin(2 * np.pi * (x / 4 + y / 8))
    peaks = [{"fx": 0.26, "fy": 0.125, "rx": 0.05, "ry": 0.05, "active": True}]
    before = apply_adaptive_filter(image, peaks=peaks, cutoff=None, pad_pixels=0)
    assert before.mask[40, 48] < 0.1
    peaks.append({"fx": 0.25, "fy": 0.125, "active": False, "edited": True})
    after = apply_adaptive_filter(image, peaks=peaks, cutoff=None, pad_pixels=0)
    assert after.mask[40, 48] == after.mask[24, 16] == 1


def test_joint_search_grid_recovery_and_invariance():
    power = 1 + 120 * np.exp(-((FREQUENCIES / 0.1) ** 2))
    options = {"joint": True, "protect": True}
    result = recommend({1: power}, {1: 2}, options, 1)
    assert 2 <= result["order"] <= 6 and 0.15 <= result["cutoff"] <= 0.45
    assert result["recovery"] >= 90 and result["ringing"] >= 0
    assert result["cutoff"] == result["bands"][0]["cutoff"]
    assert result["order"] == result["bands"][0]["order"]
    again = recommend({1: power}, {1: 6}, options, 1)
    assert again["bands"] == result["bands"]
    impossible = recommend(
        {1: power}, {1: 4}, {**options, "width": 1, "recovery": 99}, 1
    )
    assert impossible["cutoff"] is None and impossible["order"] is None
    grid = np.zeros_like(power)
    grid[19] = 1000
    basic = recommend({1: power}, {1: 4}, {"joint": True}, 1)
    suppressed = recommend({1: power}, {1: 4}, {"joint": True}, 1, {1: grid})
    assert suppressed["cutoff"] < basic["cutoff"]


def test_real_margins_block_gaps_gold_corners_and_image_limits():
    from qcl_analysis.boundary import Margins, safe_margins
    from qcl_analysis.roi import ROI

    a = np.full((60, 70), 0.8)
    b = a.copy()
    b[:, 52:54] = 0
    b[:, 54:] = 0.94
    b[7, 4] = np.nan
    roi = ROI(10, 44, 15, 54)
    # Even when only one band sees the gap, no other band crosses it.
    m = safe_margins([a, b], roi, 16)
    assert m == Margins(left=10, right=6, top=5, bottom=6)
    assert np.isfinite(m.extend(b, roi)).all()
    assert safe_margins([a], roi, 16, [ROI(47, 50, 10, 20)]).right == 1
    assert safe_margins([a], roi, 16, [ROI(40, 48, 10, 20)]) == Margins()
    assert safe_margins([a], roi, 0) == Margins()
    assert safe_margins([a], ROI(0, 70, 0, 60), 16) == Margins()


def test_real_padding_is_used_before_filtering_and_trimmed_before_flat_field():
    from qcl_analysis.boundary import safe_margins
    from qcl_analysis.roi import ROI

    roi = ROI(8, 88, 12, 80)
    a = frames(1, (95, 102), freq=None)["pattern0"]
    a[:, 93:] = 0.0
    original = a.copy()
    m = safe_margins([a], roi, 10)
    center = a[roi.as_slices()].copy()
    center[6, 9] -= 0.1
    context = m.extend(a, roi)
    data = {
        "fourier": {
            "mode": "adaptive_butterworth",
            "real_padding": True,
            "pad_pixels": 10,
        },
        "rolling": {"enabled": False},
        "_peaks": [],
        "_context": (m, context),
    }
    out, flat = ProcessingState.process_image(center, data)
    assert out.filtered.shape == center.shape == flat.corrected.shape
    assert out.mask.shape == (88, 100)
    extended = np.fft.ifft2(np.fft.ifftshift(out.spectrum_before)).real
    np.testing.assert_allclose(extended[10:-10, 10:-10], center)
    np.testing.assert_allclose(extended[10:-10, -10:-7], a[12:80, 88:91])
    assert extended.min() > 0.7
    assert out.filtered.mean() == pytest.approx(center.mean())
    np.testing.assert_array_equal(a, original)
    data["_context"] = None
    reflected, _ = ProcessingState.process_image(center, data)
    assert not np.allclose(out.filtered, reflected.filtered)


def test_joint_recommendation_uses_tracked_padding_and_cached_spectra():
    from qcl_analysis.roi import ROI

    s = ProcessingState()
    s.patterns = ["p0", "p1"]
    s.bands = [1085]
    s.on_rois = {"p0": ROI(6, 96, 8, 88), "p1": ROI(12, 102, 8, 88)}
    s.raw = {
        (p, 1085): a
        for p, a in zip(s.patterns, frames(2, (100, 110)).values(), strict=True)
    }
    for image in s.raw.values():
        image += 0.04 * np.sin(np.arange(110) * 0.13)
    s.crops = {k: a[s.on_rois[k[0]].as_slices()] for k, a in s.raw.items()}
    s.has_gold = False
    s.stage = "cropped"
    payload = {
        "fourier": {
            "enabled": True,
            "mode": "adaptive_butterworth",
            "profile": "general",
        },
        "rolling": {"enabled": False},
        "recommendation": {"joint": True},
        "pattern": "p0",
        "wavenumber": 1085,
    }
    s.cutoff_recommendation(payload)
    before = s._band_analysis[1085].radial
    payload["fourier"]["real_padding"] = True
    report = s.cutoff_recommendation(payload)
    assert report["done"] and 2 <= report["order"] <= 6
    assert s._band_analysis[1085].radial is not before
    assert s.preview(payload)["real_margins"]["left"] == 6
    assert s.preview(dict(payload, pattern="p1"))["real_margins"]["left"] == 12
    s.process(payload)
    assert "_context" not in s.parameters
    assert s.parameters["fourier"]["real_padding"]
    assert s.parameters["fourier"]["butterworth_order"] == 4
