"""Independent astronomical restoration baselines for linear mono and RGB arrays."""

import numpy as np
from scipy import ndimage as ndi


FWHM_PER_SIGMA = 2.354820045


def mad_sigma(image):
    median = np.median(image)
    return float(1.4826 * np.median(np.abs(image - median)))


def deblur(image, fwhm=3.0, iterations=8, strength=0.8):
    sigma = fwhm / FWHM_PER_SIGMA
    output = np.empty_like(image)
    for channel in range(image.shape[2]):
        observed = image[:, :, channel]
        pedestal = min(float(observed.min()), 0.0)
        target = observed - pedestal
        floor = max(float(target.max()) * 1e-7, np.finfo(np.float32).tiny)
        estimate = np.maximum(target, floor)
        for _ in range(iterations):
            blurred = ndi.gaussian_filter(estimate, sigma, mode="reflect")
            ratio = target / np.maximum(blurred, floor)
            estimate *= ndi.gaussian_filter(ratio, sigma, mode="reflect")
        output[:, :, channel] = observed + strength * (estimate - target)
    return output


def denoise(image, strength=0.8, scales=3):
    output = np.empty_like(image)
    for channel in range(image.shape[2]):
        original = image[:, :, channel]
        current = original
        result = original.copy()
        for scale in range(scales):
            smooth = ndi.gaussian_filter(original, 0.8 * 2**scale, mode="reflect")
            detail = current - smooth
            threshold = 2.5 * mad_sigma(detail)
            if threshold > 0:
                ratio = threshold / np.maximum(np.abs(detail), threshold)
                result -= strength * ratio**2 * detail
            current = smooth
        output[:, :, channel] = result
    return output


def subpixel_offset(before, peak, after):
    curvature = before - 2 * peak + after
    return float(np.clip(0.5 * (before - after) / curvature, -0.5, 0.5)) if curvature < 0 else 0.0


def separate_stars(image, fwhm=3.0, detection=5.0):
    sigma = fwhm / FWHM_PER_SIGMA
    luminance = image.mean(axis=2)
    core = ndi.gaussian_filter(luminance, sigma / 2, mode="reflect")
    response = core - ndi.gaussian_filter(luminance, 2 * sigma, mode="reflect")
    noise = mad_sigma(response)
    threshold = max(detection * noise, float(response.max()) * 1e-6, 0.0)
    footprint = 2 * max(1, int(np.ceil(sigma))) + 1
    peaks = np.argwhere((response > threshold) & (response == ndi.maximum_filter(response, size=footprint)))
    order = np.argsort(-response[peaks[:, 0], peaks[:, 1]], kind="stable")
    radius = max(3, int(np.ceil(4 * sigma)))
    stars = np.zeros_like(image)
    height, width = luminance.shape
    for y, x in peaks[order]:
        if min(y, x, height - 1 - y, width - 1 - x) < radius:
            continue
        dy = subpixel_offset(response[y - 1, x], response[y, x], response[y + 1, x])
        dx = subpixel_offset(response[y, x - 1], response[y, x], response[y, x + 1])
        yy, xx = np.mgrid[-radius:radius + 1, -radius:radius + 1]
        psf = np.exp(-((xx - dx)**2 + (yy - dy)**2) / (2 * sigma**2))
        design = np.column_stack([np.ones(psf.size), xx.ravel(), yy.ravel(), psf.ravel()])
        region = np.s_[y - radius:y + radius + 1, x - radius:x + radius + 1]
        residual = image[region] - stars[region]
        values = residual.reshape(psf.size, image.shape[2])
        fit, _, _, _ = np.linalg.lstsq(design, values, rcond=None)
        amplitude = np.maximum(fit[-1], 0)
        model = psf[:, :, None] * amplitude
        plane = design[:, :3] @ fit[:3]
        central = psf.ravel() > 0.2
        data_core = (values - plane)[central]
        model_core = model.reshape(values.shape)[central]
        error = np.linalg.norm(data_core - model_core)
        if error < 0.45 * np.linalg.norm(data_core):
            stars[region] += model
    np.minimum(stars, np.maximum(image, 0), out=stars)
    return image - stars, stars
