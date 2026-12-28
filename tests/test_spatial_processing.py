"""Checks for the Section 5 FFT, illumination and validation controls."""

import numpy as np
import pytest

from qcl_analysis.flat_field import configured_flat_field, polynomial_flat_field
from qcl_analysis.fourier import apply_notch_bank
from qcl_analysis.injection import validate_injection
from qcl_analysis.spatial import band_settings, inspect_spectra
from ui.app_processing import ProcessingState


def stripes():
    y, x = np.indices((80, 96))
    return 1 + 0.1 * np.cos(2 * np.pi * y / 8) + 0.08 * np.sin(2 * np.pi * x / 6)


@pytest.mark.parametrize("source", ["single", "mean", "median", "persistence"])
def test_peak_directions_persistence_and_scale(source):
    a = stripes()
    y, x = np.indices(a.shape)
    extra = 0.2 * np.cos(2 * np.pi * (y / 5 + x / 8))
    images = [a] if source == "single" else [a, 2 * a, a + extra]
    options = {"source": source, "window": False, "persistence": 70}
    display, info = inspect_spectra(images, options)
    assert info["frames"] == len(images)
    assert len(info["peaks"]) == 2
    top, second = info["peaks"]
    assert (top["fy"], top["fx"]) == pytest.approx((0.125, 0))
    assert (second["fy"], second["fx"]) == pytest.approx((0, 1 / 6))
    assert top["amplitude"] == pytest.approx(0.05)
    if source == "persistence":
        assert display[top["iy"], top["ix"]] == 100
    for direction, peak in [("horizontal", top), ("vertical", second)]:
        _, d = inspect_spectra(images, dict(options, direction=direction))
        assert len(d["peaks"]) == 1
        assert d["peaks"][0]["period_pixels"] == peak["period_pixels"]
    _, d = inspect_spectra([a + extra], dict(options, direction="grid"))
    assert len(d["peaks"]) == 1


def test_notch_bank_rejects_only_active_pair_and_preserves_mean():
    image = stripes()
    row = {"fy": 0.125, "fx": 0, "sigma_y": 0.003, "sigma_x": 0.006, "strength": 0.75}
    opts = {
        "notches": [
            row,
            dict(row, fy=-0.125, strength=0.5),
            dict(row, enabled=False, fx=1 / 6, fy=0),
        ]
    }
    out = apply_notch_bank(image, opts)
    expected = image - 0.075 * np.cos(2 * np.pi * np.indices(image.shape)[0] / 8)
    np.testing.assert_allclose(out.filtered, expected, atol=1e-12)
    assert out.filtered.mean() == pytest.approx(image.mean())
    with pytest.raises(ValueError, match="protected"):
        apply_notch_bank(image, {"notches": [dict(row, fy=0)]})


@pytest.mark.parametrize("order", [1, 2])
def test_huber_recovers_tilt_despite_dark_patch(order):
    y, x = np.mgrid[-1:1:81j, -1:1:97j]
    field = 1 + 0.1 * x - 0.06 * y
    if order == 2:
        field += 0.04 * x * x - 0.05 * x * y + 0.03 * y * y
    a = field.copy()
    a[10:20, 10:24] -= 0.2
    robust = polynomial_flat_field(a, order=order)
    ols = polynomial_flat_field(a, order=order, fitting="ols")
    assert robust.converged and robust.weights[15, 15] < 0.001
    assert np.max(abs(robust.background - field)) < 1e-5
    assert np.max(abs(ols.background - field)) > 0.001
    assert robust.corrected[15, 15] < np.median(robust.corrected) - 0.15


def test_relative_height_matches_absolute():
    a = stripes() * 15
    relative = configured_flat_field(
        a, {"radius": 4, "height_mode": "relative", "height_percent": 5}
    )
    absolute = configured_flat_field(
        a, {"radius": 4, "kernel_height": 0.05 * np.median(a)}
    )
    assert relative.effective_height == pytest.approx(0.75)
    np.testing.assert_allclose(relative.corrected, absolute.corrected)


@pytest.mark.parametrize("mode", ["lowpass", "adaptive_butterworth"])
def test_sweep_reuses_positions_and_measures_blur_without_mutating_settings(mode):
    settings = {"fourier": {"mode": mode}, "rolling": {"enabled": False}}
    opts = {
        "positions": 3,
        "seed": 42,
        "widths": [2, 5],
        "sweep": {"cutoff": [0.05, 0.3]},
    }
    report = validate_injection(
        stripes(), settings, opts, ProcessingState.process_image, lambda n, t: None
    )
    assert len(report["rows"]) == 2 * 3 * 2 * 4
    assert len({(r["x"], r["y"]) for r in report["rows"]}) == 3
    for r in report["summary"]:
        if r["stage"] in ("Original", "Flat-field"):
            for key in ("width_pct", "peak_pct", "integral_pct"):
                assert r[key] == pytest.approx(100)
    strong, weak = [
        r for r in report["summary"] if r["width_px"] == 2 and r["stage"] == "Combined"
    ]
    assert strong["peak_pct"] < weak["peak_pct"] < 100
    assert strong["noise_reduction_pct"] > weak["noise_reduction_pct"]
    assert settings["fourier"] == {"mode": mode}
    with pytest.raises(ValueError, match="Reduce widths"):
        validate_injection(stripes(), settings, {}, None, None)


@pytest.mark.parametrize("bands", [[[1], [1, 2]], [[1]], [[1], [3]], [[], [1, 2]]])
def test_reject_incomplete_group_assignment(bands):
    groups = [{"bands": ws, "settings": {}} for ws in bands]
    with pytest.raises(ValueError):
        band_settings(
            {
                "fourier": {},
                "rolling": {},
                "assignments": {"fourier": {"mode": "grouped", "groups": groups}},
            },
            [1, 2],
        )


@pytest.mark.parametrize("shape", [(120, 128), (121, 129), (120, 129)])
def test_automatic_grid_mask_and_butterworth_response(shape):
    y, x = np.indices(shape)
    # A Fourier-bin-centered stripe in the 0.253 family and a slower feature.
    grid = 0.08 * np.cos(2 * np.pi * 32 * x / shape[1])
    feature = 0.1 * np.cos(2 * np.pi * 6 * y / shape[0])
    image = 0.8 + grid + feature

    def process(mode):
        return ProcessingState.process_image(
            image,
            {
                "fourier": {
                    "mode": mode,
                    "pad_pixels": 0,
                    "notches": [{"fx": 0, "fy": 0.05}],
                },
                "rolling": {"enabled": False},
            },
        )[0]

    d = process("adaptive")
    c = process("adaptive_butterworth")
    np.testing.assert_allclose(d.filtered, 0.8 + feature, atol=1e-12)
    radius = np.hypot(d.fy[:, None], d.fx[None, :])
    np.testing.assert_allclose(c.mask, d.mask / (1 + (radius / 0.35) ** 8))
    for out in [d, c]:
        assert out.mask[shape[0] // 2, shape[1] // 2] == 1
        assert np.all((out.mask >= 0) & (out.mask <= 1))
        np.testing.assert_allclose(out.filtered + out.removed, image, atol=1e-14)
        assert out.filtered.mean() == pytest.approx(image.mean())
        assert (
            np.max(abs(np.fft.ifft2(np.fft.ifftshift(out.spectrum_after)).imag)) < 1e-12
        )


@pytest.mark.parametrize("cutoff", [0, -0.1, 0.51, np.nan, np.inf])
def test_adaptive_cutoff_validation_and_bypass(cutoff):
    settings = {
        "fourier": {"mode": "adaptive_butterworth", "butterworth_cutoff": cutoff},
        "rolling": {"enabled": False},
    }
    with pytest.raises(ValueError, match="Butterworth cutoff"):
        ProcessingState.process_image(stripes(), settings)
    settings["fourier"]["enabled"] = False
    out, _ = ProcessingState.process_image(stripes(), settings)
    np.testing.assert_array_equal(out.filtered, stripes())
