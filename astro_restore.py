"""Command-line entry point shared by the Windows executable and PixInsight script."""

import argparse
import os
from pathlib import Path
import sys
import tempfile

from astropy.io import fits
import numpy as np
import tifffile

from restore import deblur, denoise, separate_stars


FITS_SUFFIXES = {'.fit', '.fits', '.fts'}
TIFF_SUFFIXES = {'.tif', '.tiff'}


def fits_storage_order(header):
    return 'TOP-DOWN' if str(header.get('ROWORDER', '')).strip().upper() == 'TOP-DOWN' else 'BOTTOM-UP'


def read_image(path, *, preserve_precision=False, fits_top_down=False):
    suffix = path.suffix.lower()
    header = None
    if suffix in FITS_SUFFIXES:
        with fits.open(path, memmap=False, uint=preserve_precision) as hdus:
            if len(hdus) != 1 or hdus[0].data is None:
                raise ValueError('FITS input must have one primary image HDU.')
            data = hdus[0].data
            header = hdus[0].header.copy()
            if data.ndim == 3:
                data = np.moveaxis(data, 0, -1)
        if fits_top_down and fits_storage_order(header) == 'BOTTOM-UP':
            data = data[::-1]
    elif suffix in TIFF_SUFFIXES:
        with tifffile.TiffFile(path) as file:
            if len(file.pages) != 1:
                raise ValueError('TIFF input must have a single page.')
            page = file.pages[0]
            if page.axes not in ('YX', 'YXS', 'SYX') or page.photometric.name not in ('MINISBLACK', 'RGB'):
                raise ValueError('TIFF must be grayscale (black is zero) or RGB.')
            data = page.asarray()
            if page.axes == 'SYX':
                data = np.moveaxis(data, 0, -1)
    else:
        raise ValueError('Supported formats are FITS and TIFF.')
    unsigned = data.dtype.kind == 'u'
    wide_float = data.dtype.kind == 'f' and data.dtype.itemsize == 8
    dtype = np.float64 if preserve_precision and (unsigned or wide_float) else np.float32
    image = data.astype(dtype)
    if unsigned:
        if preserve_precision:
            image *= 1 / np.iinfo(data.dtype).max
        elif suffix in TIFF_SUFFIXES:
            image /= np.iinfo(data.dtype).max
    if image.ndim == 2:
        image = image[:, :, None]
    if image.ndim != 3 or image.shape[-1] not in (1, 3) or min(image.shape) < 1:
        raise ValueError('Input must be a nonempty mono or RGB image.')
    if not np.isfinite(image).all():
        raise ValueError('Input contains non-finite values.')
    return image, header


def write_image(path, image, header, *, fits_top_down=False, fits_row_order=None, xisf_compression=None):
    suffix = path.suffix.lower()
    if not np.isfinite(image).all():
        raise ValueError('Processing produced non-finite values.')
    handle, name = tempfile.mkstemp(dir=path.parent, prefix='.astro-', suffix=suffix)
    os.close(handle)
    temporary = Path(name)
    try:
        mono = image.shape[2] == 1
        if suffix in FITS_SUFFIXES:
            clean = header.copy() if isinstance(header, fits.Header) else fits.Header()
            for keyword in ('BSCALE', 'BZERO', 'BLANK', 'CHECKSUM', 'DATASUM', 'DATAMIN', 'DATAMAX'):
                clean.remove(keyword, ignore_missing=True, remove_all=True)
            if fits_row_order is not None:
                clean['ROWORDER'] = fits_row_order
                fits_top_down = fits_row_order == 'BOTTOM-UP'
            samples = image[::-1] if fits_top_down else image
            data = samples[:, :, 0] if mono else np.moveaxis(samples, -1, 0)
            fits.writeto(temporary, data, clean, overwrite=True, checksum=True)
        elif suffix == '.xisf':
            from xisf_io import write_xisf

            write_xisf(temporary, image, header, compression=xisf_compression)
        else:
            data = image[:, :, 0] if mono else image
            tifffile.imwrite(temporary, data, photometric='minisblack' if mono else 'rgb')
        if os.name == 'nt':
            temporary.rename(path)
        else:
            os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def parse_args(argv):
    parser = argparse.ArgumentParser(description='Restore linear mono or RGB astronomical FITS and TIFF images.')
    commands = parser.add_subparsers(dest='operation', required=True)
    for operation in ('deblur', 'denoise', 'stars'):
        sub = commands.add_parser(operation)
        sub.add_argument('input', type=Path)
        sub.add_argument('output', type=Path)
        if operation != 'denoise':
            sub.add_argument('--fwhm', type=float, default=3.0, help='Gaussian PSF FWHM in pixels')
        if operation != 'stars':
            sub.add_argument('--strength', type=float, default=0.8)
        if operation == 'deblur':
            sub.add_argument('--iterations', type=int, default=8)
        elif operation == 'denoise':
            sub.add_argument('--scales', type=int, default=3)
        else:
            sub.add_argument('--detection', type=float, default=5.0, help='Detection threshold in robust sigma')
            sub.add_argument('--stars-out', type=Path)
            sub.add_argument('--stars-mode', choices=('add', 'screen'), default='add',
                             help='How the optional stars layer recombines with the starless output')
    args = parser.parse_args(argv)
    for key, low, high in (('fwhm', 0.7, 20), ('strength', 0, 1), ('iterations', 1, 100),
                           ('scales', 1, 6), ('detection', 2, 50)):
        if hasattr(args, key) and not low <= getattr(args, key) <= high:
            parser.error(f'--{key} must be in [{low}, {high}]')
    return args


def main(argv=None):
    args = parse_args(argv)
    paths = [args.output]
    if getattr(args, 'stars_out', None) is not None:
        paths.append(args.stars_out)
    written = []
    try:
        if len({os.path.normcase(str(path.resolve())) for path in paths}) != len(paths):
            raise ValueError('Output paths must be distinct.')
        for path in paths:
            if path.suffix.lower() not in FITS_SUFFIXES | TIFF_SUFFIXES:
                raise ValueError('Output format must be FITS or TIFF.')
            if path.exists():
                raise FileExistsError(f'Output already exists: {path}')
        image, header = read_image(args.input)
        if args.operation == 'deblur':
            outputs = [deblur(image, args.fwhm, args.iterations, args.strength)]
        elif args.operation == 'denoise':
            outputs = [denoise(image, args.strength, args.scales)]
        else:
            starless, stars = separate_stars(image, args.fwhm, args.detection)
            if args.stars_mode == 'screen':
                if args.stars_out is None or image.min() < 0 or image.max() > 1:
                    raise ValueError('Screen recomposition requires --stars-out and a normalized input in [0, 1].')
                inverse_base = 1 - starless
                stars = np.divide(stars, inverse_base, out=np.zeros_like(stars), where=inverse_base > 0)
            outputs = [starless, stars]
        for path, output in zip(paths, outputs):
            write_image(path, output, header)
            written.append(path)
    except (ValueError, OSError) as error:
        for path in written:
            path.unlink(missing_ok=True)
        print(f'AstroRestore: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
