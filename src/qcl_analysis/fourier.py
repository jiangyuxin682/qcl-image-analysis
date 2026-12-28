"""Filter image spatial frequencies with adaptive suppression, notches or low-pass filters.

The image is transformed with a 2D FFT, multiplied by a real, conjugate-
symmetric rejection mask, and inverse transformed. Frequencies are always
(fy, fx) in cycles/pixel, not infrared wavenumbers. A center and its negative
are handled together, including the periodic boundary at the Nyquist frequency.
No clipping or intensity normalization is applied to the filtered image.
"""

from dataclasses import dataclass
from numbers import Integral

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy.ndimage import gaussian_filter


@dataclass(frozen=True)
class FourierFilterResult:
    """Store the output and diagnostic arrays without changing the input.

    filtered and removed have the original image shape. mask and both spectra
    have the padded shape and use fftshift ordering (DC at the center).
    removed equals input minus filtered; it may contain real specimen detail.
    """

    filtered: NDArray[np.float64]
    removed: NDArray[np.float64]
    mask: NDArray[np.float64]
    spectrum_before: NDArray[np.complex128]
    spectrum_after: NDArray[np.complex128]
    fy: NDArray[np.float64]
    fx: NDArray[np.float64]
    adaptive_mask: NDArray[np.float64] | None = None


def _image_array(image: ArrayLike) -> NDArray[np.float64]:
    """Validate a finite, real 2D image and return a floating-point array."""
    if np.iscomplexobj(image):
        raise ValueError("image must be real-valued.")
    array = np.asarray(image, dtype=np.float64)
    if array.ndim != 2 or min(array.shape) < 2:
        raise ValueError("image must be 2D with at least two pixels per axis.")
    if not np.isfinite(array).all():
        raise ValueError("image must contain only finite values; handle NaNs first.")
    return array


def fourier_spectrum(
    image: ArrayLike, *, window: bool = False
) -> tuple[NDArray, NDArray, NDArray]:
    """Return a centered complex spectrum and (fy, fx) frequency axes.

    window=True subtracts the mean and applies a separable Hann window for
    peak inspection only. This reduces edge leakage but changes amplitudes.
    The filtering function never applies this inspection window to the data.
    Plot log1p(abs(spectrum)) to see weaker periodic peaks.
    """
    array = _image_array(image)
    if window:
        array = (array - array.mean()) * np.outer(
            np.hanning(array.shape[0]), np.hanning(array.shape[1])
        )
    spectrum = np.fft.fftshift(np.fft.fft2(array))
    fy = np.fft.fftshift(np.fft.fftfreq(array.shape[0]))
    fx = np.fft.fftshift(np.fft.fftfreq(array.shape[1]))
    return spectrum, fy, fx


def gaussian_notch_mask(
    shape: tuple[int, int],
    centers: ArrayLike,
    *,
    sigma: float = 0.01,
    sigma_x: float | None = None,
    sigma_y: float | None = None,
    strength: float = 0.9,
    protect_radius: float = 0.02,
) -> NDArray[np.float64]:
    """Build a centered mask for paired Gaussian notch rejection.

    Parameters
    ----------
    shape : (height, width)
        FFT array shape.
    centers : sequence of (fy, fx)
        Artifact frequencies in cycles/pixel, each in [-0.5, 0.5]. Supply only
        one member of each +/- pair. Empty centers return an identity mask.
        (0, 0.125) targets vertical stripes with an 8-pixel horizontal period;
        (0.125, 0) targets horizontal stripes. Add harmonics explicitly.
    sigma : float
        Gaussian standard deviation in cycles/pixel, strictly positive.
        FWHM is about 2.355*sigma. Larger values remove a broader band.
    sigma_x, sigma_y : float, optional
        Independent X/Y standard deviations in cycles/pixel. Each omitted
        axis uses sigma for compatibility with circular notches.
    strength : float
        Rejection depth from 0 (identity) to 1 (full rejection at the exact
        center). Overlapping notches use maximum rejection, not compounded
        rejection, so duplicate centers do not increase strength.
    protect_radius : float
        Frequencies at radial distance <= this value pass unchanged. DC is
        always protected. A center inside this disk is rejected as invalid.
        This disk has a hard boundary; keep notches well away from it.

    Notes
    -----
    Distances wrap at +/-0.5, preserving symmetry at Nyquist. Gaussian tails
    extend beyond the nominal width. The mask attenuates real sample content
    at the same frequencies as the artifact; it cannot distinguish the two.
    """
    if len(shape) != 2 or any(
        not isinstance(n, Integral) or isinstance(n, bool) or n < 2 for n in shape
    ):
        raise ValueError("shape must contain two integers >= 2.")
    if not np.isfinite(sigma) or sigma <= 0:
        raise ValueError("sigma must be finite and positive.")
    width_x = sigma if sigma_x is None else sigma_x
    width_y = sigma if sigma_y is None else sigma_y
    for name, width in (("sigma_x", width_x), ("sigma_y", width_y)):
        if not np.isfinite(width) or width <= 0:
            raise ValueError(f"{name} must be finite and positive.")
    if not np.isfinite(strength) or not 0 <= strength <= 1:
        raise ValueError("strength must be between 0 and 1.")
    if not np.isfinite(protect_radius) or not 0 <= protect_radius < 0.5:
        raise ValueError("protect_radius must be in [0, 0.5).")
    points = np.asarray(centers, dtype=float)
    if points.shape == (0,):
        points = points.reshape(0, 2)
    if points.ndim != 2 or points.shape[1] != 2:
        raise ValueError("centers must be a sequence of (fy, fx) pairs.")
    if not np.isfinite(points).all() or (np.abs(points) > 0.5).any():
        raise ValueError("center frequencies must be finite and within [-0.5, 0.5].")
    if np.any(np.linalg.norm(points, axis=1) <= protect_radius):
        raise ValueError("notch centers must lie outside the protected low-frequency disk.")

    fy = np.fft.fftshift(np.fft.fftfreq(shape[0]))[:, None]
    fx = np.fft.fftshift(np.fft.fftfreq(shape[1]))[None, :]
    rejection = np.zeros(shape, dtype=float)
    for cy, cx in points:
        for sign in (-1, 1):
            dy = (fy - sign * cy + 0.5) % 1.0 - 0.5
            dx = (fx - sign * cx + 0.5) % 1.0 - 0.5
            notch = np.exp(-0.5 * ((dy / width_y) ** 2 + (dx / width_x) ** 2))
            rejection = np.maximum(rejection, notch)
    mask = 1.0 - strength * rejection
    mask[np.hypot(fy, fx) <= protect_radius] = 1.0
    return mask


def apply_fourier_notch_filter(
    image: ArrayLike,
    centers: ArrayLike,
    *,
    sigma: float = 0.01,
    sigma_x: float | None = None,
    sigma_y: float | None = None,
    strength: float = 0.9,
    protect_radius: float = 0.02,
    pad_pixels: int = 0,
    preserve_mean: bool = True,
) -> FourierFilterResult:
    """Filter a reflectance image and return output plus Fourier diagnostics.

    centers, sigma, strength and protect_radius are described in
    gaussian_notch_mask. pad_pixels adds reflection padding on all sides to
    reduce periodic-boundary artifacts, then crops back to the original shape.
    Padding changes peak shapes: inspect the actual padded spectra as well.
    preserve_mean restores the original mean after cropping; this is useful
    with padding, but does not guarantee preservation of local ROI means.
    spectrum_after describes the padded masked transform before the optional
    final mean adjustment. Negative output values are retained, never clipped.
    """
    array = _image_array(image)
    if (
        not isinstance(pad_pixels, Integral)
        or isinstance(pad_pixels, bool)
        or pad_pixels < 0
    ):
        raise ValueError("pad_pixels must be a non-negative integer.")
    padded = np.pad(array, pad_pixels, mode="reflect") if pad_pixels else array
    spectrum, fy, fx = fourier_spectrum(padded)
    mask = gaussian_notch_mask(
        padded.shape, centers, sigma=sigma, sigma_x=sigma_x, sigma_y=sigma_y, strength=strength,
        protect_radius=protect_radius,
    )
    masked = spectrum * mask
    reconstructed = np.fft.ifft2(np.fft.ifftshift(masked)).real
    if pad_pixels:
        reconstructed = reconstructed[
            pad_pixels:-pad_pixels, pad_pixels:-pad_pixels
        ]
    filtered = reconstructed.copy()
    if preserve_mean:
        filtered += array.mean() - filtered.mean()
    return FourierFilterResult(
        filtered=filtered, removed=array - filtered, mask=mask,
        spectrum_before=spectrum, spectrum_after=masked, fy=fy, fx=fx,
    )


def gaussian_lowpass_mask(
    shape: tuple[int, int], *, cutoff: float = 0.1,
    cutoff_x: float | None = None, cutoff_y: float | None = None,
) -> NDArray[np.float64]:
    """Build an axis-aligned elliptical Gaussian low-pass in FFT order.

    cutoff_x and cutoff_y are independent HALF-AMPLITUDE frequency widths
    in cycles/pixel, each in (0, 0.5]. An omitted axis uses cutoff, preserving
    the original circular API. cutoff remains a valid positive fallback.
    H(fy, fx) = exp(-log(2) * ((fx/cutoff_x)**2 + (fy/cutoff_y)**2)).
    The H=0.5 contour is an ellipse with semi-axes cutoff_x and cutoff_y;
    full widths are twice these values. Equal axes recover a circular mask.
    A smaller x cutoff smooths variation along image columns more strongly
    (including vertical stripes); a smaller y cutoff smooths variation along
    rows more strongly (including horizontal stripes). H(0,0)=1.
    These are smooth half-amplitude widths, not hard cutoffs or -3 dB points.
    """
    if len(shape) != 2 or any(
        not isinstance(n, Integral) or isinstance(n, bool) or n < 2 for n in shape
    ):
        raise ValueError("shape must contain two integers >= 2.")
    if not np.isfinite(cutoff) or not 0 < cutoff <= 0.5:
        raise ValueError("cutoff must be finite and in (0, 0.5] cycles/pixel.")
    width_x = cutoff if cutoff_x is None else cutoff_x
    width_y = cutoff if cutoff_y is None else cutoff_y
    for name, width in (("cutoff_x", width_x), ("cutoff_y", width_y)):
        if not np.isfinite(width) or not 0 < width <= 0.5:
            raise ValueError(f"{name} must be finite and in (0, 0.5] cycles/pixel.")
    fy = np.fft.fftshift(np.fft.fftfreq(shape[0]))[:, None]
    fx = np.fft.fftshift(np.fft.fftfreq(shape[1]))[None, :]
    # Extremely small valid cutoffs underflow to a DC-only transmission mask.
    with np.errstate(over="ignore", under="ignore"):
        mask = np.exp(-np.log(2.0) * ((fx / width_x) ** 2 + (fy / width_y) ** 2))
    return mask


def apply_fourier_lowpass_filter(
    image: ArrayLike,
    *,
    cutoff: float = 0.1,
    cutoff_x: float | None = None,
    cutoff_y: float | None = None,
    pad_pixels: int = 0,
    preserve_mean: bool = True,
) -> FourierFilterResult:
    """Apply an elliptical 2D Gaussian low-pass to the supplied image.

    The unwindowed FFT is multiplied by gaussian_lowpass_mask and inverse
    transformed. Unlike a notch filter, this attenuates ALL directions of
    high-frequency content, including real cell edges and fine textures.
    cutoff_x and cutoff_y set the axis half-amplitude frequencies. Each
    defaults to cutoff when omitted; see gaussian_lowpass_mask.
    Reflection padding and mean restoration follow apply_fourier_notch_filter.
    The original array is unchanged; the result has the original shape and
    is not clipped. Diagnostics describe the padded transform before any
    final mean adjustment. No notch parameters are applied in this mode.
    """
    array = _image_array(image)
    if (
        not isinstance(pad_pixels, Integral)
        or isinstance(pad_pixels, bool)
        or pad_pixels < 0
    ):
        raise ValueError("pad_pixels must be a non-negative integer.")
    padded = np.pad(array, pad_pixels, mode="reflect") if pad_pixels else array
    spectrum, fy, fx = fourier_spectrum(padded)
    mask = gaussian_lowpass_mask(
        padded.shape, cutoff=cutoff, cutoff_x=cutoff_x, cutoff_y=cutoff_y,
    )
    masked = spectrum * mask
    reconstructed = np.fft.ifft2(np.fft.ifftshift(masked)).real
    if pad_pixels:
        reconstructed = reconstructed[
            pad_pixels:-pad_pixels, pad_pixels:-pad_pixels
        ]
    filtered = reconstructed.copy()
    if preserve_mean:
        filtered += array.mean() - filtered.mean()
    return FourierFilterResult(
        filtered=filtered, removed=array - filtered, mask=mask,
        spectrum_before=spectrum, spectrum_after=masked, fy=fy, fx=fx,
    )


def apply_fourier_combined_filter(image, centers=(), *, sigma=0.01,
                                  sigma_x=None, sigma_y=None,
                                  strength=0.9, protect_radius=0.02,
                                  cutoff_x=0.15, cutoff_y=0.15,
                                  pad_pixels=0, preserve_mean=True):
    """Multiply notch and low-pass masks on the same padded FFT, then crop once.

    Padding is applied once and mean restoration is performed only after the
    combined inverse transform. No intermediate filtered crop is repadded.
    """
    array = _image_array(image)
    notch = apply_fourier_notch_filter(
        array, centers, sigma=sigma, sigma_x=sigma_x, sigma_y=sigma_y, strength=strength,
        protect_radius=protect_radius, pad_pixels=pad_pixels, preserve_mean=False)
    mask = notch.mask * gaussian_lowpass_mask(
        notch.mask.shape, cutoff_x=cutoff_x, cutoff_y=cutoff_y)
    masked = notch.spectrum_before * mask
    filtered = np.fft.ifft2(np.fft.ifftshift(masked)).real
    if pad_pixels:
        filtered = filtered[pad_pixels:-pad_pixels, pad_pixels:-pad_pixels]
    if preserve_mean:
        filtered = filtered + array.mean() - filtered.mean()
    return FourierFilterResult(filtered, array-filtered, mask,
                               notch.spectrum_before, masked, notch.fy, notch.fx)


def apply_notch_bank(image, options):
    """One FFT and inverse. Take the strongest rejection at overlapping notches."""
    a = _image_array(image)
    pad = options.get("pad_pixels", 0)
    if not isinstance(pad, Integral) or pad < 0:
        raise ValueError("Fourier padding must be a nonnegative integer.")
    padded = np.pad(a, pad, mode="reflect") if pad else a
    spectrum, fy, fx = fourier_spectrum(padded)
    mask = np.ones_like(padded)
    for row in options["notches"]:
        if row.get("enabled", True):
            component = gaussian_notch_mask(
                padded.shape,
                [(row["fy"], row["fx"])],
                sigma_x=row["sigma_x"],
                sigma_y=row["sigma_y"],
                strength=row["strength"],
                protect_radius=options.get("protect_radius", 0.02),
            )
            np.minimum(mask, component, out=mask)
    if options.get("mode") == "combined":
        mask *= gaussian_lowpass_mask(
            padded.shape,
            cutoff_x=options.get("cutoff_x", 0.15),
            cutoff_y=options.get("cutoff_y", 0.15),
        )
    masked = mask * spectrum
    filtered = np.fft.ifft2(np.fft.ifftshift(masked)).real
    if pad:
        filtered = filtered[pad:-pad, pad:-pad]
    if options.get("preserve_mean", True):
        filtered += a.mean() - filtered.mean()
    return FourierFilterResult(filtered, a - filtered, mask, spectrum, masked, fy, fx)


# Biresonant profile fitted on pattern0, with frequencies in cycles per pixel.
# The search regions are fixed. Each image supplies its own transmission values.
ADAPTIVE_MODES = ("adaptive_butterworth", "adaptive")
GRID_FREQUENCIES = (0.116, 0.253, 0.369)
BUTTERWORTH_CUTOFF = 0.35
BUTTERWORTH_ORDER = 4
ADAPTIVE_PAD = 16


def _grid_windows(fy, fx):
    y, x = np.abs(fy[:, None]), np.abs(fx[None, :])

    def near(axis, center):
        return np.abs(axis - center) <= 0.028

    gx, gy = [
        np.logical_or.reduce([near(axis, f) for f in GRID_FREQUENCIES])
        for axis in (x, y)
    ]
    low, _, high = GRID_FREQUENCIES
    return (
        (gx & near(y, 0))
        | (gy & near(x, 0))
        | ((gx | near(x, 0)) & near(y, 0.5))
        | (near(x, high) & near(y, low))
        | (near(y, high) & near(x, low))
    )


def _peak_windows(fy, fx, peaks):
    """Local ellipses in physical frequency coordinates on the padded FFT."""
    selected = np.zeros((len(fy), len(fx)), dtype=bool)
    for p in peaks:
        if not p["active"]:
            continue
        for sign in (-1, 1):
            dy = ((fy - sign * p["fy"] + .5) % 1 - .5) / p["ry"]
            dx = ((fx - sign * p["fx"] + .5) % 1 - .5) / p["rx"]
            i, j = np.flatnonzero(abs(dy) <= 1), np.flatnonzero(abs(dx) <= 1)
            selected[np.ix_(i,j)] |= dy[i,None]**2 + dx[j]**2 <= 1
    return selected


def _adaptive_gain(spectrum, fy, fx, peaks=None, protection=0):
    """Limit outlying amplitudes against a wrapped 5–8 bin annulus."""
    amp = np.abs(spectrum)
    h, w = amp.shape
    gain = np.ones_like(amp)
    target = _grid_windows(fy, fx) if peaks is None else _peak_windows(fy, fx, peaks)
    if protection:
        protected = np.hypot(fy[:,None],fx[None,:]) <= protection
        target[protected] = False
    y, x = np.nonzero(target)
    dy, dx = np.mgrid[-8:9, -8:9]
    r2 = dx**2 + dy**2
    ring = (r2 >= 25) & (r2 <= 64)
    dy, dx = dy[ring], dx[ring]
    # Bound temporary storage independently of the size of the user's crop.
    for start in range(0, len(y), 2048):
        i, j = y[start : start + 2048], x[start : start + 2048]
        samples = amp[(i[:, None] + dy) % h, (j[:, None] + dx) % w]
        median = np.median(samples, axis=1)
        mad = np.median(np.abs(samples - median[:, None]), axis=1)
        cap = median + 3 * 1.4826 * mad
        gain[i, j] = np.minimum(1, cap / np.maximum(amp[i, j], 1e-20))
    gain = np.minimum(gain, gaussian_filter(gain, 0.75, mode="wrap"))
    # Pair conjugates explicitly, including self-paired Nyquist bins.
    iy = (2 * (h // 2) - np.arange(h)) % h
    ix = (2 * (w // 2) - np.arange(w)) % w
    gain = (gain + gain[np.ix_(iy, ix)]) / 2
    # An adjacent active window may overlap a manually disabled peak.
    # Preserve its nearest padded bin and the conjugate in the APS mask.
    for p in peaks or ():
        if p.get("edited") and not p["active"]:
            i = (round(p["fy"] * h) + h // 2) % h
            j = (round(p["fx"] * w) + w // 2) % w
            gain[i, j] = gain[iy[i], ix[j]] = 1
    if protection:
        gain[protected] = 1
    gain[h // 2, w // 2] = 1
    return gain


def apply_adaptive_filter(
    image: ArrayLike,
    *,
    cutoff: float | None = BUTTERWORTH_CUTOFF,
    peaks=None,
    protection: float = 0,
    strength: float = 1,
    order: int = BUTTERWORTH_ORDER,
    context=None,
    pad_pixels: int = ADAPTIVE_PAD,
    preserve_mean: bool = True,
) -> FourierFilterResult:
    """Adaptive suppression with an optional Butterworth low-pass.

    Cutoff is the radial half-amplitude frequency in cycles/pixel (method C).
    None skips the low-pass stage (method D). Both use one padded transform.
    peaks=None selects the historical biresonant windows. An empty list
    means no selected peaks, so the adaptive step is the identity.
    """
    a = _image_array(image)
    if (
        isinstance(pad_pixels, bool)
        or not isinstance(pad_pixels, Integral)
        or pad_pixels < 0
    ):
        raise ValueError("Fourier padding must be a nonnegative integer.")
    if cutoff is not None and not 0.001 <= cutoff <= 0.5:
        raise ValueError("Butterworth cutoff must be between 0.001 and 0.5 cycles/pixel.")
    if context is not None and pad_pixels:
        margins, neighbors = context
        padded = margins.pad(a, neighbors, pad_pixels)
    else:
        padded = np.pad(a, pad_pixels, mode="reflect") if pad_pixels else a
    spectrum, fy, fx = fourier_spectrum(padded)
    if not 0 <= strength <= 1 or not 0 <= protection < 0.5:
        raise ValueError("Check APS strength and low-frequency protection.")
    if not isinstance(order, Integral) or isinstance(order,bool) or not 1 <= order <= 8:
        raise ValueError("Butterworth order must be an integer from 1 to 8.")
    mask = _adaptive_gain(spectrum, fy, fx, peaks, protection)
    if strength != 1:
        mask = 1 - strength * (1 - mask)
    adaptive = mask
    if cutoff is not None:
        radius = np.hypot(fy[:, None], fx[None, :])
        mask = mask / (1 + (radius / cutoff) ** (2*order))
    masked = spectrum * mask
    filtered = np.fft.ifft2(np.fft.ifftshift(masked)).real
    if pad_pixels:
        filtered = filtered[pad_pixels:-pad_pixels, pad_pixels:-pad_pixels]
    if preserve_mean:
        filtered += a.mean() - filtered.mean()
    if peaks is not None and cutoff is None and np.all(mask == 1):
        filtered = a.copy()
    return FourierFilterResult(filtered, a - filtered, mask, spectrum, masked, fy, fx, adaptive)
