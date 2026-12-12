"""Host operations verified using captured synthetic model I/O, without a model backend."""

import math

import numpy as np


def encode_asinh(image, gain, pedestal):
    return np.arcsinh(gain * (image - pedestal)) / np.arcsinh(gain * (1 - pedestal))


def decode_asinh(tile, gain, pedestal):
    return np.sinh(tile * np.arcsinh(gain * (1 - pedestal))) / gain + pedestal


def encode_midtone(image, numerator, intercept, denominator):
    return np.maximum(0, (numerator * image + intercept) / (1 + denominator * image))


def decode_midtone(tile, numerator, intercept, denominator):
    return (tile - intercept) / (numerator - denominator * tile)


def center_crop(tile, height, width):
    if height > tile.shape[0] or width > tile.shape[1]:
        raise ValueError('Requested crop exceeds the model tile.')
    y, x = (tile.shape[0] - height) // 2, (tile.shape[1] - width) // 2
    return tile[y:y + height, x:x + width]


def center_pad(image, height, width, mode):
    vertical, horizontal = height - image.shape[0], width - image.shape[1]
    if min(vertical, horizontal) < 0:
        raise ValueError('Requested padding is smaller than the image.')
    return np.pad(image, ((vertical // 2, (vertical + 1) // 2),
                          (horizontal // 2, (horizontal + 1) // 2), (0, 0)), mode=mode)


def blend_denoise(original, predicted, amount):
    return original + amount * (predicted - original)


def star_layer(original, starless, screen=False):
    layer = original - starless
    if screen:
        # The native Screen correction sums the first ten terms of the geometric series.
        correction = 1 + starless
        power = starless * starless
        for _ in range(2, 10):
            correction += power
            power = power * starless
        layer *= correction
    return np.clip(np.where(original == 0, 0, layer), 0, 1)


def stitch_four(tiles, height, width, overlap):
    """Blend four normalized tiles in row-major order for the measured two-by-two case."""
    if len(tiles) != 4 or any(tile.shape != (512, 512, 3) for tile in tiles):
        raise ValueError('Expected four 512×512 RGB output tiles.')
    feather = math.ceil(512 * overlap)
    if not 512 < min(height, width) <= max(height, width) <= 1024 - feather or feather < 1:
        raise ValueError('Image and overlap are outside the measured two-by-two regime.')

    def weights(length):
        position = (np.arange(length) - length / 2) / feather + 0.5
        return 0.5 * (1 - np.cos(np.pi * np.clip(position, 0, 1)))

    wy, wx = weights(height), weights(width)
    vertical, horizontal = (1 - wy, wy), (1 - wx, wx)
    output = np.zeros((height, width, 3), dtype=np.float64)
    for index, tile in enumerate(tiles):
        row, col = divmod(index, 2)
        y, x = row * (height - 512), col * (width - 512)
        weight = vertical[row][y:y + 512, None] * horizontal[col][None, x:x + 512]
        output[y:y + 512, x:x + 512] += tile * weight[:, :, None]
    return output
