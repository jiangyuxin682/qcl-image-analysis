"""Estimate a rolling-ball field and correct multiplicative reflectance shading.

The rolling-ball surface is estimated from a Fourier-filtered on-MS image.
Spatial radius (pixels) and kernel height (reflectance units) are independent,
so normalized float images do not inherit an inappropriate intensity scale.
Flat-field correction divides by the estimated field and multiplies by a
reference level. This is a single-image shading estimate, not a measured
blank-field calibration, and specimen structure may enter the estimate.
"""

from dataclasses import dataclass, replace
from numbers import Integral

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy.ndimage import gaussian_filter
from skimage.restoration import rolling_ball


@dataclass(frozen=True)
class FlatFieldResult:
    """Correction arrays retain the input shape; invalid divisors yield NaNs.

    gain = reference_level/background on valid pixels, corrected = image*gain,
    and change = corrected-image. The background is not silently floored.
    """

    corrected: NDArray[np.float64]
    background: NDArray[np.float64]
    gain: NDArray[np.float64]
    valid_mask: NDArray[np.bool_]
    change: NDArray[np.float64]
    reference_level: float
    weights: NDArray[np.float64] | None = None
    iterations: int = 0
    converged: bool = True
    effective_height: float | None = None
    bright_outliers_replaced: int | None = None


def _image(image: ArrayLike) -> NDArray[np.float64]:
    """Accept only real, finite, nonempty 2D images with both axes >= 2."""
    if np.iscomplexobj(image):
        raise ValueError("image must be real-valued.")
    array = np.asarray(image, dtype=float)
    if array.ndim != 2 or min(array.shape) < 2:
        raise ValueError("image must be 2D with at least two pixels per axis.")
    if not np.isfinite(array).all():
        raise ValueError("image must contain only finite values.")
    return array


def estimate_rolling_ball_background(
    image: ArrayLike,
    *,
    radius: int = 30,
    kernel_height: float = 0.05,
    feature_polarity: str = "dark",
    smooth_sigma: float = 1.0,
    pad_pixels: int = 0,
) -> NDArray[np.float64]:
    """Estimate an illumination field with an intensity-scaled rolling ball.

    radius is the circular spatial support radius in pixels (integer >= 1).
    Choose it larger than the radius of features you want to retain. Larger
    radii bridge wider features but are slower and can miss shading changes.
    kernel_height is the cap height in the same units as reflectance. A lower
    cap is flatter and bridges more variation; a higher cap follows the image
    more locally. Radius and height must be tuned together.
    feature_polarity='bright' estimates a lower envelope. 'dark' transforms
    image to max(image)-image, estimates its lower envelope and inverts back,
    producing an upper-envelope estimate suitable for dark cells.
    smooth_sigma is Gaussian pre-smoothing in pixels, used ONLY for background
    estimation; zero disables it. pad_pixels optionally reflection-pads this
    smoothed image before rolling-ball estimation and crops the result back.
    The input is never normalized, clipped or modified.
    """
    array = _image(image)
    for name, value, minimum in (("radius", radius, 1), ("pad_pixels", pad_pixels, 0)):
        if not isinstance(value, Integral) or isinstance(value, bool) or value < minimum:
            raise ValueError(f"{name} must be an integer >= {minimum}.")
    if not np.isfinite(kernel_height) or kernel_height <= 0:
        raise ValueError("kernel_height must be finite and positive.")
    if not np.isfinite(smooth_sigma) or smooth_sigma < 0:
        raise ValueError("smooth_sigma must be finite and non-negative.")
    if feature_polarity not in {"dark", "bright"}:
        raise ValueError("feature_polarity must be 'dark' or 'bright'.")

    work = gaussian_filter(array, smooth_sigma, mode="reflect") if smooth_sigma else array
    if pad_pixels:
        work = np.pad(work, pad_pixels, mode="reflect")
    offset = float(work.max()) if feature_polarity == "dark" else 0.0
    surface = offset - work if feature_polarity == "dark" else work
    y, x = np.mgrid[-radius:radius + 1, -radius:radius + 1]
    squared_distance = (x / radius) ** 2 + (y / radius) ** 2
    support = squared_distance <= 1
    kernel = np.full(squared_distance.shape, np.inf)
    kernel[support] = kernel_height * np.sqrt(1 - squared_distance[support])
    background = rolling_ball(surface, kernel=kernel)
    if feature_polarity == "dark":
        background = offset - background
    if pad_pixels:
        background = background[pad_pixels:-pad_pixels, pad_pixels:-pad_pixels]
    return background.copy()


def correct_flat_field(
    image: ArrayLike,
    background: ArrayLike,
    *,
    min_background: float = 1e-6,
    reference_level: float | None = None,
) -> FlatFieldResult:
    """Correct multiplicative shading as image/background * reference_level.

    min_background is an absolute positive threshold in reflectance units.
    Nonfinite or <= threshold background pixels yield NaNs, not huge gains.
    reference_level defaults to the median of valid background pixels. This
    retains a representative reflectance scale, not the exact input mean.
    A supplied positive reference_level allows a common scale across images.
    Negative input values are retained; no clipping is performed.
    """
    array = _image(image)
    if np.iscomplexobj(background):
        raise ValueError("background must be real-valued.")
    field = np.asarray(background, dtype=float)
    if field.shape != array.shape:
        raise ValueError("background must have the same shape as image.")
    if not np.isfinite(min_background) or min_background <= 0:
        raise ValueError("min_background must be finite and positive.")
    valid = np.isfinite(field) & (field > min_background)
    if not valid.any():
        raise ValueError("No background pixels exceed min_background.")
    level = float(np.median(field[valid])) if reference_level is None else float(reference_level)
    if not np.isfinite(level) or level <= 0:
        raise ValueError("reference_level must be finite and positive.")
    gain = np.full(array.shape, np.nan)
    gain[valid] = level / field[valid]
    corrected = array * gain
    return FlatFieldResult(
        corrected=corrected, background=field.copy(), gain=gain,
        valid_mask=valid, change=corrected - array, reference_level=level,
    )


def _replace_bright_outliers(image: NDArray[np.float64]) -> tuple[NDArray[np.float64], int]:
    """Apply a one-sided local MAD test to the background fitting copy only."""
    size = 15
    windows = np.lib.stride_tricks.sliding_window_view(
        np.pad(image, size // 2, mode="symmetric"), (size, size)
    )
    work = image.copy()
    count = 0
    # Limit temporary storage. Each window uses its own median for both
    # deviations and replacement, always computed from the original samples.
    rows = max(1, 2048 // image.shape[1])
    for start in range(0, image.shape[0], rows):
        block = slice(start, start + rows)
        samples = windows[block].copy().reshape(*image[block].shape, size * size)
        center = np.median(samples, axis=-1, overwrite_input=True)
        samples -= center[..., None]
        np.abs(samples, out=samples)
        mad = np.median(samples, axis=-1, overwrite_input=True)
        # A collapsed MAD on a constant patch must still detect a hot pixel.
        scale = np.maximum(1.4826 * mad, np.finfo(float).eps * np.abs(center))
        mask = image[block] - center > 4 * scale
        np.copyto(work[block], center, where=mask)
        count += int(np.count_nonzero(mask))
    return work, count


def rolling_ball_flat_field(
    image: ArrayLike,
    *,
    radius: int = 30,
    kernel_height: float = 0.05,
    feature_polarity: str = "dark",
    smooth_sigma: float = 1.0,
    pad_pixels: int = 0,
    reject_bright_outliers: bool = False,
    min_background: float = 1e-6,
    reference_level: float | None = None,
) -> FlatFieldResult:
    """Estimate the field and apply correction to the original supplied image.

    For dark features, optional bright outlier replacement precedes smoothing.
    Both affect only the background estimate. The numerator and relative
    height calculation retain the original Fourier-filtered signal.
    """
    if not isinstance(reject_bright_outliers, bool):
        raise ValueError("reject_bright_outliers must be boolean.")
    fit_image, count = image, None
    if reject_bright_outliers and feature_polarity == "dark":
        fit_image, count = _replace_bright_outliers(_image(image))
    field = estimate_rolling_ball_background(
        fit_image, radius=radius, kernel_height=kernel_height,
        feature_polarity=feature_polarity, smooth_sigma=smooth_sigma,
        pad_pixels=pad_pixels,
    )
    result = correct_flat_field(
        image, field, min_background=min_background, reference_level=reference_level,
    )
    return replace(result, bright_outliers_replaced=count)


def polynomial_flat_field(
    image,
    *,
    order=1,
    fitting="huber",
    huber=1.345,
    iterations=20,
    tolerance=1e-6,
    min_background=1e-6,
    reference_level=None,
):
    """Fit a plane or quadratic with OLS or Huber IRLS on normalized coordinates."""
    a = _image(image)
    if order not in (1, 2) or min(a.shape) <= order or fitting not in ("huber", "ols"):
        raise ValueError(
            "Use order 1 or 2, with more pixels per axis than the order, and Huber or OLS."
        )
    if not (
        isinstance(iterations, int)
        and 1 <= iterations <= 200
        and np.isfinite([huber, tolerance]).all()
        and huber > 0
        and tolerance > 0
    ):
        raise ValueError(
            "Use positive Huber and tolerance values, and 1 to 200 iterations."
        )
    y, x = np.meshgrid(*(np.linspace(-1, 1, n) for n in a.shape), indexing="ij")
    basis = [np.ones_like(x), x, y]
    if order == 2:
        basis.extend([x * x, x * y, y * y])
    X = np.stack(basis, axis=0).reshape(len(basis), -1)
    z = a.ravel()
    weights = np.ones_like(z)
    prev = None
    converged = fitting == "ols"
    for step in range(1, iterations + 1):
        fitted_weights = weights
        weighted = X * fitted_weights
        try:
            coeff = np.linalg.solve(weighted @ X.T, weighted @ z)
        except np.linalg.LinAlgError as exc:
            raise ValueError(
                "Singular background fit. Check the crop and Huber threshold."
            ) from exc
        surface = coeff @ X
        if fitting == "ols":
            break
        residual = z - surface
        scale = max(
            1.4826 * np.median(abs(residual - np.median(residual))),
            np.finfo(float).eps * max(1.0, np.max(abs(z))),
        )
        weights = np.minimum(
            1.0, huber * scale / np.maximum(abs(residual), np.finfo(float).tiny)
        )
        if prev is not None and np.linalg.norm(coeff - prev) <= tolerance * max(
            np.linalg.norm(prev), 1e-15
        ):
            converged = True
            break
        prev = coeff
    result = correct_flat_field(
        a,
        surface.reshape(a.shape),
        min_background=min_background,
        reference_level=reference_level,
    )
    return replace(
        result,
        weights=fitted_weights.reshape(a.shape),
        iterations=step,
        converged=converged,
    )


def configured_flat_field(image, options):
    common = {
        "min_background": float(options.get("min_background", 1e-6)),
        "reference_level": options.get("reference_level"),
    }
    method = options.get("method", "rolling")
    if method == "polynomial":
        return polynomial_flat_field(
            image,
            **common,
            **{
                k: options[k]
                for k in ("order", "fitting", "huber", "iterations", "tolerance")
                if k in options
            },
        )
    mode = options.get("height_mode", "absolute")
    if method != "rolling" or mode not in ("absolute", "relative"):
        raise ValueError("Unknown flat-field method or kernel height mode.")
    height = float(options.get("kernel_height", 0.05))
    if mode == "relative":
        height = float(np.median(image)) * float(options.get("height_percent", 5)) / 100
        if height <= 0:
            raise ValueError(
                "Relative height requires a positive image median and percentage."
            )
    result = rolling_ball_flat_field(
        image,
        **common,
        kernel_height=height,
        **{
            k: options[k]
            for k in ("radius", "smooth_sigma", "feature_polarity", "pad_pixels",
                      "reject_bright_outliers")
            if k in options
        },
    )
    return replace(result, effective_height=height)
