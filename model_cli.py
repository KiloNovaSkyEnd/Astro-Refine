"""Windows CLI for the measured ML5, Noise Reduction and Star Separation processing paths."""

import argparse
from contextlib import redirect_stderr
import io
import json
import os
from pathlib import Path
import sys

import numpy as np

from astro_restore import FITS_SUFFIXES, TIFF_SUFFIXES, fits_storage_order, read_image, write_image
from calibrated_pipeline import calibrate_midtone, calibrate_detail, restore_calibrated
from model_runtime import ModelRuntime
from xisf_io import NS, PIXEL_COMPRESSION, read_xisf, read_xisf_metadata


PRODUCTS = {'detail': 'Detail Restoration', 'denoise': 'Noise Reduction', 'stars': 'Star Separation'}
DEPTHS = {'8U': np.uint8, '16U': np.uint16, '32F': np.float32, '64F': np.float64}
MODEL_DIR = (Path(sys._MEIPASS) / 'models' if getattr(sys, 'frozen', False)
             else Path(__file__).resolve().parent / 'models')


def parse_args(argv):
    parser = argparse.ArgumentParser(description='Run the AstroRestore model research build on a grayscale or RGB image.')
    commands = parser.add_subparsers(dest='product', required=True)
    commands.add_parser('serve', help='Keep the image engine available for the desktop workbench')
    preview = commands.add_parser('preview', help='Read original samples for a display-only preview')
    preview.add_argument('input', type=Path)
    preview.add_argument('output', type=Path)
    convert = commands.add_parser('convert', help='Save an image in another astronomical format')
    convert.add_argument('input', type=Path)
    convert.add_argument('output', type=Path)
    convert.add_argument('--depth', choices=DEPTHS, default='32F')
    convert.add_argument('--xisf-compression', choices=PIXEL_COMPRESSION)
    convert.add_argument('--xisf-metadata-from', type=Path, help='Preserve metadata from a same-sized XISF image')
    device_test = commands.add_parser('benchmark', help='Measure and select the fastest compute device')
    device_test.add_argument('model_product', choices=PRODUCTS)
    device_test.add_argument('--models', type=Path, default=MODEL_DIR)
    device_test.add_argument('--iterations', type=int, default=30, metavar='1..100')
    device_test.add_argument('--device', metavar='auto|cpu|dmlN', help='Measure a single device without saving a preference')
    device_test.add_argument('--device-id-only', action='store_true', help=argparse.SUPPRESS)
    device_test.add_argument('--no-save', action='store_true', help='Compare devices without saving a preference')
    for product, model in PRODUCTS.items():
        command = commands.add_parser(product, help=model)
        command.add_argument('input', type=Path)
        command.add_argument('output', type=Path)
        command.add_argument('--models', type=Path, default=MODEL_DIR, help='Directory containing standard ONNX models')
        command.add_argument('--device', default='auto', metavar='auto|cpu|dmlN',
                             help='Automatically select a graphics adapter, or use CPU or a DXGI adapter index')
        command.add_argument('--depth', choices=DEPTHS, default='32F', help='Output sample format')
        command.add_argument('--xisf-compression', choices=PIXEL_COMPRESSION,
                             help='XISF output compression (default: inherit the supported input codec)')
        command.add_argument('--overlap', type=float, default=0.2)
        if product == 'detail':
            command.add_argument('--sharpen-stars', type=float, default=0.5)
            command.add_argument('--adjust-halos', type=float, default=0)
            command.add_argument('--sharpen-nonstellar', type=float, default=0.5)
            command.add_argument('--psf-diameter', type=float, help='Manual PSF diameter in pixels')
            command.add_argument('--correct-only', action='store_true')
            command.add_argument('--lunar-planetary', action='store_true')
        elif product == 'denoise':
            amount = command.add_mutually_exclusive_group()
            amount.add_argument('--strength', type=float, default=0.9)
            amount.add_argument('--band-strengths', type=float, nargs=4, metavar=('HF_I', 'LF_I', 'HF_C', 'LF_C'))
            command.add_argument('--frequency-scale', type=float, default=5)
            command.add_argument('--iterations', type=int, choices=range(1, 6), default=2)
        else:
            command.add_argument('--stars-out', type=Path)
            command.add_argument('--stars-mode', choices=('add', 'screen'), default='add')
    args = parser.parse_args(argv)
    if args.product == 'benchmark' and not 1 <= args.iterations <= 100:
        parser.error('--iterations must be between 1 and 100')
    for name, lower, upper in (
        ('sharpen_stars', 0, 0.7), ('adjust_halos', -0.5, 0.5),
        ('sharpen_nonstellar', 0, 1), ('psf_diameter', 0, 8), ('strength', 0, 1),
    ):
        value = getattr(args, name, None)
        if value is not None and not lower <= value <= upper:
            parser.error(f'--{name.replace("_", "-")} must be in [{lower}, {upper}]')
    return args


def normalize_file_range(pixels):
    """Match the native floating-point file reader before the model stretch."""
    minimum, maximum = float(pixels.min()), float(pixels.max())
    if minimum >= 0 and maximum <= 1:
        return pixels
    lower = min(minimum, 0.0)
    span = maximum - lower
    if span <= 0:
        return pixels
    dtype = pixels.dtype.type
    return pixels * dtype(1 / span) + dtype(-lower / span)


def load_input(path):
    suffix = path.suffix.lower()
    if suffix == '.xisf':
        return read_xisf(path)
    return read_image(path, preserve_precision=True, fits_top_down=True)


def display_bayer(path, pixels, metadata):
    if pixels.shape[2] != 1:
        return ''
    suffix = path.suffix.lower()
    x, y = 0, 0
    if suffix in FITS_SUFFIXES:
        pattern = str(metadata.get('BAYERPAT', '')).strip().upper()
        try:
            x, y = int(metadata.get('XBAYROFF', 0)), int(metadata.get('YBAYROFF', 0))
        except (TypeError, ValueError):
            pass
        if fits_storage_order(metadata) == 'BOTTOM-UP':
            y += pixels.shape[0] - 1
    elif suffix == '.xisf':
        node = metadata.root.find(f'{NS}Image/{NS}ColorFilterArray')
        pattern = node.get('pattern', '').strip().upper() if node is not None else ''
    else:
        pattern = ''
    if pattern in ('RGGB', 'BGGR', 'GBRG', 'GRBG'):
        return ''.join(pattern[((row + y) % 2) * 2 + (col + x) % 2] for row in range(2) for col in range(2))
    return ''


def preview_or_convert(args):
    pixels, metadata = load_input(args.input)
    if args.product == 'preview':
        height, width, channels = pixels.shape
        bayer = display_bayer(args.input, pixels, metadata)
        with args.output.open('xb') as stream:
            stream.write(f'ARV1 {width} {height} {channels} {bayer or "-"}\n'.encode('ascii'))
            np.ascontiguousarray(pixels, dtype='<f4').tofile(stream)
        return
    if args.output.suffix.lower() not in FITS_SUFFIXES | TIFF_SUFFIXES | {'.xisf'}:
        raise ValueError(f'Unsupported output format: {args.output.suffix}')
    if args.output.exists():
        raise FileExistsError(f'Output already exists: {args.output}')
    dtype = DEPTHS[args.depth]
    if np.issubdtype(dtype, np.unsignedinteger):
        pixels = np.rint(np.clip(pixels, 0, 1) * np.iinfo(dtype).max)
    order = fits_storage_order(metadata) if args.input.suffix.lower() in FITS_SUFFIXES else 'TOP-DOWN'
    if args.xisf_metadata_from is not None:
        if args.output.suffix.lower() != '.xisf':
            raise ValueError('An XISF metadata source requires an XISF output.')
        metadata = read_xisf_metadata(args.xisf_metadata_from)
        height, width, channels = pixels.shape
        image = metadata.root.find(NS + 'Image')
        if image.get('geometry') != f'{width}:{height}:{channels}':
            raise ValueError('XISF metadata source geometry does not match the processed image.')
    write_image(args.output, pixels.astype(dtype, copy=False), metadata, fits_row_order=order,
                xisf_compression=args.xisf_compression)


def serve():
    # Keep one model resident to bound GPU memory when switching products.
    sessions = {}
    for line in sys.stdin:
        errors = io.StringIO()
        try:
            request = json.loads(line)
            if not isinstance(request, list) or not request or request[0] not in (
                    *PRODUCTS, 'preview', 'convert'):
                raise ValueError('Unsupported workbench request.')
            with redirect_stderr(errors):
                code = main(request, sessions)
            result = {'ok': code == 0, 'error': errors.getvalue().strip()}
        except (Exception, SystemExit) as error:
            result = {'ok': False, 'error': errors.getvalue().strip() or str(error)}
        print(json.dumps(result), flush=True)
    return 0


def main(argv=None, sessions=None):
    args = parse_args(argv)
    if args.product == 'serve':
        return serve()
    if args.product in ('preview', 'convert'):
        try:
            preview_or_convert(args)
        except Exception as error:
            print(str(error), file=sys.stderr)
            return 1
        return 0
    if args.product == 'benchmark':
        from model_benchmark import benchmark
        try:
            result = benchmark(args.model_product, PRODUCTS[args.model_product], args.models,
                               args.iterations, args.device, save=not args.no_save)
            if args.device_id_only:
                print(result.get('fastest', result)['device'])
            else:
                print(json.dumps(result))
        except Exception as error:
            print(f'AstroRestore benchmark: {error}', file=sys.stderr)
            return 1
        return 0
    stars_path = getattr(args, 'stars_out', None)
    paths = [args.output] + ([stars_path] if stars_path is not None else [])
    written = []
    try:
        if len({os.path.normcase(str(path.resolve())) for path in paths}) != len(paths):
            raise ValueError('Output paths must be distinct.')
        for path in paths:
            if path.suffix.lower() not in FITS_SUFFIXES | TIFF_SUFFIXES | {'.xisf'}:
                raise ValueError(f'Unsupported output format: {path.suffix}')
            if path.exists():
                raise FileExistsError(f'Output already exists: {path}')
        source_format = args.input.suffix.lower()
        pixels, header = load_input(args.input)
        fits_row_order = fits_storage_order(header) if source_format in FITS_SUFFIXES else 'TOP-DOWN'
        pixels = normalize_file_range(pixels)
        model = PRODUCTS[args.product]
        parameters = None
        if args.product == 'detail':
            transfer, sixth = calibrate_detail(pixels, args.lunar_planetary)
            auto = args.psf_diameter is None and not args.lunar_planetary
            parameters = [[
                0 if args.correct_only or args.lunar_planetary else args.sharpen_stars,
                0 if args.lunar_planetary else args.adjust_halos,
                0 if args.psf_diameter is None else args.psf_diameter / 2,
                int(auto),
                0 if args.correct_only else args.sharpen_nonstellar,
                sixth,
            ]]
        else:
            transfer = calibrate_midtone(pixels, model)
        key = (args.models.resolve(), model, args.device)
        runtime = sessions.get(key) if sessions is not None else None
        if runtime is None:
            if sessions is not None:
                sessions.clear()
            runtime = ModelRuntime(args.models, model, args.device)
            if sessions is not None:
                sessions[key] = runtime
        file_dtype = DEPTHS[args.depth]
        output_dtype = np.float32 if args.depth == '32F' else np.float64
        restored, stars = restore_calibrated(
            pixels, runtime, transfer, parameters=parameters, overlap=args.overlap,
            strength=getattr(args, 'strength', 1), iterations=getattr(args, 'iterations', 1),
            stars_mode=args.stars_mode if stars_path is not None else None,
            bands=getattr(args, 'band_strengths', None), frequency_scale=getattr(args, 'frequency_scale', 5),
            output_dtype=output_dtype)
        for path, output in zip(paths, (restored, stars)):
            if np.issubdtype(file_dtype, np.unsignedinteger):
                if not np.isfinite(output).all():
                    raise ValueError('Processing produced non-finite values.')
                output = np.rint(output * np.iinfo(file_dtype).max).astype(file_dtype)
            write_image(path, output, header, fits_row_order=fits_row_order, xisf_compression=args.xisf_compression)
            written.append(path)
    except Exception as error:
        for path in written:
            path.unlink(missing_ok=True)
        print(f'AstroRestore Model Research: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
