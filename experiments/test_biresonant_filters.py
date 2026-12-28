"""Numerical checks for the standalone biresonant comparison."""

import numpy as np
from biresonant_filters import METHODS, Filters, parity_component
from scipy import fft

SHAPE = (233, 233)


def test_no_dc_change_or_spurious_signal():
    filt = Filters(SHAPE)
    constant = np.full(SHAPE, 0.7)
    results, alt, frequencies = filt.run(constant)
    assert tuple(results) == METHODS
    assert not frequencies.size
    np.testing.assert_allclose(alt, 0, atol=1e-12)
    for z in results.values():
        np.testing.assert_allclose(z, constant, atol=1e-12)


def test_parity_and_common_mode():
    y, x = np.indices(SHAPE)
    carrier = np.cos(2 * np.pi * 86 * x / 233)
    common = 0.7 + 0.005 * carrier
    alt = (-1.0) ** y * 0.01 * carrier
    assert np.max(abs(parity_component(common, 12)[0])) < 1e-12
    recovered, bins = parity_component(common + alt, 12)
    assert np.min(abs(bins - 86 / 233)) < 1e-10
    assert np.std(recovered - alt) < 0.1 * np.std(alt)
    np.testing.assert_allclose(
        parity_component(common + alt, 13)[0], recovered, atol=1e-12
    )
    np.testing.assert_allclose(recovered.mean(axis=1), 0, atol=1e-12)


def test_symmetry_and_preservation():
    filt = Filters(SHAPE)
    a = np.random.default_rng(15).normal(0.7, 0.01, SHAPE)
    z = fft.fft2(np.pad(a, 16, mode="reflect"))
    suppressed = filt.suppress(z)
    assert np.max(abs(fft.ifft2(suppressed).imag)) < 1e-11
    assert np.all(abs(suppressed) <= abs(z) + 1e-11)
    for array in filt.run(a)[0].values():
        np.testing.assert_allclose(array.mean(), a.mean(), atol=1e-12)


def test_section_five_matches_study():
    """Keep the UI pipeline numerically aligned with the offline comparison."""
    from ui.app_processing import ProcessingState

    y, x = np.indices(SHAPE)
    image = np.random.default_rng(414).normal(0.8, 0.001, SHAPE)
    image += 0.012 * np.cos(2 * np.pi * 0.369 * x) * (1 + (-1.0) ** y)
    image += 0.007 * np.sin(2 * np.pi * 0.116 * y)
    study = Filters(SHAPE)
    for mode, method, cutoff in [
        ("adaptive_butterworth", "C", 0.35),
        ("adaptive_butterworth", "C", 0.25),
        ("adaptive", "D", 0.25),
    ]:
        # Reproduce the historical study's fixed second-order response.
        options = {"mode": mode, "enabled": True, "butterworth_order": 2}
        if cutoff != 0.35:
            options["butterworth_cutoff"] = cutoff
        out, _ = ProcessingState.process_image(
            image, {"fourier": options, "rolling": {"enabled": False}}
        )
        expected = study.run(image, fc=cutoff)[0][method]
        np.testing.assert_allclose(out.filtered, expected, rtol=0, atol=1e-12)
