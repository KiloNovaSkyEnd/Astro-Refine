"""Reconstructed image-to-image pipeline for the measured geometries and modes."""

import math

import numpy as np
from scipy.ndimage import gaussian_filter

from host_replay import blend_denoise, star_layer


def calibrate_detail(image, lunar_planetary=False):
    """Derive the observed ML5 stretch and sixth parameter for normalized imagery."""
    height, width = image.shape[:2]
    margin_y, margin_x = int(height * 0.05), int(width * 0.05)
    center = image[margin_y:height-margin_y, margin_x:width-margin_x]
    height, width = center.shape[:2]
    scale = max(height, width) / 128
    sample_height, sample_width = max(1, round(height / scale)), max(1, round(width / scale))
    y = np.floor(np.arange(sample_height) * (1 / (sample_height / height))).astype(np.intp)
    x = np.floor(np.arange(sample_width) * (1 / (sample_width / width))).astype(np.intp)
    samples = np.sort(center[y[:, None], x].astype(np.float64).ravel())
    samples = samples[samples > 0]
    pedestal = float(np.quantile(samples, 0.001)) if len(samples) else 0.0
    if abs(1 - pedestal) < 0.001:
        pedestal = 0.0
    median = (samples[len(samples) // 2] - pedestal) / (1 - pedestal) if len(samples) else 0.0
    gain = float(np.clip(0.2 / (median * (median + 0.1) + 1e-12), 1, 1e6)) if median > 1e-6 and not lunar_planetary else 1.0
    sixth = np.float32(np.log10(gain / np.arcsinh(gain)))
    return (gain, pedestal), sixth


def encode_detail(image, gain, pedestal):
    scaled = (image - pedestal) * (1 / (1 - pedestal))
    return np.arcsinh(scaled * gain) / np.arcsinh(gain)


def decode_detail(tile, gain, pedestal):
    return np.sinh(tile * np.arcsinh(gain)) / gain * (1 - pedestal) + pedestal


def midtone(midpoint, image):
    scaled = np.clip(image, 0, 1)
    return np.divide((midpoint - 1) * scaled, (2 * midpoint - 1) * scaled - midpoint,
                     out=scaled.copy(), where=(scaled > 0) & (scaled < 1))


def calibrate_midtone(image, model):
    """Derive the mono or RGB transfer used by Noise Reduction or Star Separation."""
    targets = {'Noise Reduction': 0.18, 'Star Separation': 0.2}
    height, width = image.shape[:2]
    y, x = height // 50, width // 50
    roi = image[y:height-y, x:width-x]
    area = roi.shape[0] * roi.shape[1]
    stride = math.ceil(math.sqrt(area / 4194304))
    samples = roi[::stride, ::stride].reshape(-1, image.shape[2]).astype(np.float64)
    middle = len(samples) // 2
    medians = np.partition(samples, middle, axis=0)[middle]
    mad = np.partition(np.abs(samples - medians), middle, axis=0)[middle]
    target_count = max(1, int(area * 1e-7))
    limit = min(area, max(1024, 64 * target_count))
    candidates = []
    for channel, step in enumerate(mad):
        pixels = roi[..., channel].ravel()
        values = np.sort(np.partition(pixels, limit - 1)[:limit]).astype(np.float64)
        threshold = values[0]
        for iteration in range(10):
            count = np.searchsorted(values, threshold, side='right')
            if count == limit:
                count = 0x7fffffff
            if count == target_count:
                break
            if count > target_count:
                threshold -= step
            elif iteration < 9:
                threshold += step
            step /= 1.9
        candidates.append(max(0, threshold))
    lowest = np.min(np.array(candidates) - medians)
    span = float(np.max(1 - medians) - lowest)
    if span <= 0:
        span = 1.0
    shadows = medians + lowest
    center = np.mean((samples.mean(axis=0) - shadows) / span)
    target = targets[model]
    midpoint = (target - 1) * center / ((2 * target - 1) * center - target)
    return shadows, span, midpoint


def encode_native_midtone(image, shadows, span, midpoint):
    return midtone(midpoint, (image - shadows) * (1 / span))


def decode_native_midtone(tile, shadows, span, midpoint):
    return midtone(1 - midpoint, tile) * span + shadows


def tile_axis(length, overlap):
    """Return the image origin, leading pad and blend weights for each tile."""
    if length <= 512:
        return [(0, (512 - length) // 2, np.ones(length))]
    overlap_pixels = 2 * int(256 * float(np.float32(overlap)))
    feather = overlap_pixels + 1
    count = math.ceil(length / (512 - overlap_pixels))
    step = length / count
    origin_step = np.float32(step)
    origin_margin = float(np.float32(512) - origin_step) / 2
    index = np.arange(length)

    def descending_ramp(boundary):
        start = math.floor(boundary - feather / 2)
        offset = np.clip(index - start, 0, feather)
        return 0.5 * (1 + np.cos(np.pi * offset / feather))

    tiles = []
    for tile_index in range(count):
        position = float(np.float32(tile_index) * origin_step) - origin_margin
        origin = min(max(math.floor(position + 0.5), 0), length - 512)
        weights = np.ones(length)
        if tile_index > 0:
            weights *= 1 - descending_ramp(tile_index * step)
        if tile_index < count - 1:
            weights *= descending_ramp((tile_index + 1) * step)
        tiles.append((origin, 0, weights[origin:origin + 512]))
    return tiles


def mix_noise(original, predicted, bands, scale):
    high_intensity, low_intensity, high_color, low_color = bands
    residual = original - predicted
    intensity = residual.mean(axis=2, keepdims=True)
    change = high_color * residual + (high_intensity - high_color) * intensity
    if high_intensity != low_intensity or high_color != low_color:
        low = gaussian_filter(residual, sigma=(scale, scale), axes=(0, 1), mode='reflect')
        low_intensity_delta = low_intensity - high_intensity
        low_color_delta = low_color - high_color
        change += low_color_delta * low + (low_intensity_delta - low_color_delta) * low.mean(axis=2, keepdims=True)
    return original - change


def restore_calibrated(image, runtime, transfer, *, parameters=None, overlap=0.2,
                       strength=1.0, iterations=1, stars_mode=None, bands=None, frequency_scale=5.0,
                       output_dtype=np.float32):
    """Process original pixels with model weights and supplied stretch coefficients."""
    if image.ndim != 3 or image.shape[2] not in (1, 3) or min(image.shape[:2]) < 1:
        raise ValueError('Expected a nonempty grayscale or RGB image.')
    model = runtime.model
    detail = model == 'Detail Restoration'
    noise = model == 'Noise Reduction'
    if noise and (iterations not in range(1, 6) or not 0 <= strength <= 1):
        raise ValueError('NOISE expects one to five iterations and strength between 0 and 1.')
    if bands is not None and (not noise or len(bands) != 4 or not all(0 <= value <= 1 for value in bands)
                              or not 1 <= frequency_scale <= 100):
        raise ValueError('NOISE expects four band strengths in [0, 1] and a frequency scale in [1, 100].')
    if stars_mode not in (None, 'add', 'screen') or (stars_mode and model != 'Star Separation'):
        raise ValueError('Star-layer modes apply to STARS.')
    if not 0 <= overlap <= 0.5:
        raise ValueError('Overlap must be between 0 and 0.5.')
    transform, inverse = (encode_detail, decode_detail) if detail else (encode_native_midtone, decode_native_midtone)
    normalized = transform(image.astype(np.float64), *transfer)

    def infer(tile):
        rgb = np.repeat(tile, 3, axis=2) if tile.shape[2] == 1 else tile
        return runtime.infer(rgb[None, ...], parameters)[0]

    height, width = image.shape[:2]
    halo = 256 if detail else 0
    pad_y, pad_x = max(0, 512 - height), max(0, 512 - width)
    padded = normalized
    if halo or pad_y or pad_x:
        padded = np.pad(normalized, ((halo + pad_y // 2, halo + (pad_y + 1) // 2),
                                     (halo + pad_x // 2, halo + (pad_x + 1) // 2), (0, 0)),
                        mode='reflect' if noise else 'constant')
    size = 512 + 2 * halo
    output = np.zeros_like(normalized, dtype=np.float64)
    rows, columns = tile_axis(height, overlap), tile_axis(width, overlap)
    for y, top, wy in rows:
        for x, left, wx in columns:
            incoming = padded[y:y + size, x:x + size]
            if noise:
                current = incoming
                for remaining in range(iterations, 1, -1):
                    current = blend_denoise(current, infer(current), 1 / remaining)
                predicted = infer(current)
                if bands is None:
                    predicted = blend_denoise(incoming, predicted, strength)
                else:
                    predicted = mix_noise(incoming, predicted, bands, frequency_scale)
            else:
                predicted = infer(incoming)
            core = predicted[top:top + len(wy), left:left + len(wx)]
            if image.shape[2] == 1:
                red, green, blue = np.moveaxis(core.astype(np.float64, copy=False), -1, 0)
                core = ((red + green) * (1 / 3) + blue * (1 / 3))[..., None]
            output[y:y + len(wy), x:x + len(wx)] += (core * wx[None, :, None]) * wy[:, None, None]
    restored = inverse(output, *transfer)
    np.clip(restored, 0, 1, out=restored)
    layer = star_layer(image, restored, screen=stars_mode == 'screen').astype(output_dtype, copy=False) if stars_mode else None
    return restored.astype(output_dtype, copy=False), layer
