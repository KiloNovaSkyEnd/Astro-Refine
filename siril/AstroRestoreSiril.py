"""Process an active Siril image or FITS sequence with the AstroRestore engine."""

import argparse
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event


PRODUCTS = {'detail': 'Detail Restoration', 'denoise': 'Noise Reduction', 'stars': 'Star Separation'}
COMMON = [('overlap', 'Tile overlap', 0.2, 0, 0.5)]
NUMERIC = {
    'detail': [('sharpen_stars', 'Star sharpening', 0.5, 0, 0.7),
            ('adjust_halos', 'Halo adjustment', 0.0, -0.5, 0.5),
            ('sharpen_nonstellar', 'Nonstellar sharpening', 0.5, 0, 1),
            ('psf_diameter', 'Manual PSF diameter', 4.0, 0, 8)],
    'denoise': [('strength', 'Denoise strength', 0.9, 0, 1), ('iterations', 'Iterations', 2, 1, 5),
              ('frequency_scale', 'Frequency scale', 5.0, 1, 100)],
    'stars': [],
}
NAMES = {'detail': 'DetailRestoration', 'denoise': 'NoiseReduction', 'stars': 'StarSeparation'}


def locations():
    script = Path(__file__).resolve()
    config = script.with_suffix('.json')
    if config.is_file():
        data = json.loads(config.read_text(encoding='utf-8-sig'))
        return Path(data['exe']), Path(data['models'])
    root = script.parent.parent
    return root / 'dist/AstroRestoreModels/AstroRestoreModels.exe', root / 'models'


def compute_options():
    script = Path(__file__).resolve()
    source = script.parent / 'AstroRestoreSupport/compute_devices.py'
    if not source.is_file():
        source = script.parent.parent / 'compute_devices.py'
    choices = [('auto', 'auto')]
    if sys.platform == 'win32' and source.is_file():
        spec = spec_from_file_location('_astrorestore_compute_devices', source)
        inventory = module_from_spec(spec)
        spec.loader.exec_module(inventory)
        try:
            adapters = sorted(inventory.dml_adapters(), key=lambda item: item['dedicated_memory'], reverse=True)
        except (OSError, RuntimeError):
            adapters = []
        choices.extend((f'gpu{index}', adapter['device']) for index, adapter in enumerate(adapters))
    return [*choices, ('cpu', 'cpu')]


def flag(name):
    return '--' + name.replace('_', '-')


def parse_args(argv):
    exe, models = locations()
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='product', required=True)
    for product, label in PRODUCTS.items():
        command = commands.add_parser(product, help=label)
        command.add_argument('--exe', type=Path, default=exe)
        command.add_argument('--models', type=Path, default=models)
        command.add_argument('--device', default='auto')
        command.add_argument('--sequence', action='store_true', help='Process the loaded regular FITS sequence')
        command.add_argument('--preserve-orientation', action='store_true',
                             help='Keep the input row order. By default match the default FITS row convention.')
        for name, title, default, lower, upper in COMMON + NUMERIC[product]:
            def bounded(value, cast=type(default), lo=lower, hi=upper):
                number = cast(value)
                if not lo <= number <= hi:
                    raise argparse.ArgumentTypeError(f'Expected a value between {lo} and {hi}.')
                return number

            command.add_argument(flag(name), type=bounded, help=title,
                                 default=None if name == 'psf_diameter' else default)
        if product == 'detail':
            command.add_argument('--correct-only', action='store_true')
            command.add_argument('--lunar-planetary', action='store_true')
        if product == 'denoise':
            command.add_argument('--band-strengths', nargs=4, type=float)
        if product == 'stars':
            command.add_argument('--stars-out', nargs='?', const='auto', metavar='FITS')
            command.add_argument('--stars-mode', choices=('add', 'screen'), default='add')
    args = parser.parse_args(argv)
    if getattr(args, 'band_strengths', None) and not all(0 <= value <= 1 for value in args.band_strengths):
        parser.error('Band strengths must be between 0 and 1.')
    if args.sequence and getattr(args, 'stars_out', None) not in (None, 'auto'):
        parser.error('For a sequence, use --stars-out without a filename.')
    return args


def engine_args(args, source, target, stars):
    command = [args.exe.resolve(), args.product, source, target, '--models', args.models.resolve(),
               '--device', args.device, '--overlap', str(args.overlap)]
    if args.product == 'detail' and args.correct_only:
        command.append('--correct-only')
    elif args.product == 'detail':
        for name, *_ in NUMERIC['detail']:
            value = getattr(args, name)
            if value is not None:
                command += [flag(name), str(value)]
        if args.lunar_planetary:
            command.append('--lunar-planetary')
    if args.product == 'denoise':
        command += ['--iterations', str(args.iterations), '--frequency-scale', str(args.frequency_scale)]
        if args.band_strengths is None:
            command += ['--strength', str(args.strength)]
        else:
            command += ['--band-strengths', *map(str, args.band_strengths)]
    if stars is not None:
        command += ['--stars-out', stars, '--stars-mode', args.stars_mode]
    return command


def stars_path(siril, requested):
    directory = Path(siril.get_siril_wd())
    if requested != 'auto':
        path = directory / requested
        if path.suffix.lower() not in ('.fit', '.fits', '.fts'):
            raise ValueError('The stars image must use a FITS extension.')
        if path.exists():
            raise FileExistsError(f'Stars image already exists: {path}')
        return path
    name = Path(siril.get_image_filename() or 'image').stem
    extension = (siril.get_siril_config('core', 'extension') or 'fit').lstrip('.')
    index = 1
    while True:
        suffix = '' if index == 1 else f'-{index}'
        path = directory / f'stars_{name}{suffix}.{extension}'
        if not path.exists():
            return path
        index += 1


class ProcessingCancelled(Exception):
    pass


def check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise ProcessingCancelled


def process_array(args, samples, np, fits, with_stars, cancel=None):
    check_cancel(cancel)
    if samples is None or samples.dtype not in (np.float32, np.uint16):
        raise ValueError('Expected Float32 or UInt16 image data from Siril.')
    with TemporaryDirectory(prefix='AstroRestore-Siril-') as temporary:
        folder = Path(temporary)
        source, target = folder / 'input.fits', folder / 'result.fits'
        layer = folder / 'stars.fits' if with_stars else None
        fits.writeto(source, samples)
        command = engine_args(args, source, target, layer)
        if samples.dtype == np.uint16:
            command += ['--depth', '16U']
        with subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                              text=True, encoding='utf-8', errors='replace',
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as worker:
            while True:
                try:
                    _, errors = worker.communicate(timeout=.25 if cancel is not None else None)
                    break
                except subprocess.TimeoutExpired:
                    if cancel.is_set():
                        worker.terminate()
                        worker.communicate()
                        raise ProcessingCancelled
            if worker.returncode:
                raise RuntimeError(errors.strip() or f'Engine exited with code {worker.returncode}.')
        check_cancel(cancel)

        def read_output(path):
            output = fits.getdata(path)
            if output.shape != samples.shape or output.dtype.newbyteorder('=') != samples.dtype:
                raise ValueError('Unexpected image geometry or sample format from the AstroRestore engine.')
            if not args.preserve_orientation:
                output = np.flip(output, axis=-2)
            return np.ascontiguousarray(output, dtype=samples.dtype)

        return read_output(target), read_output(layer) if with_stars else None


def save_sidecar(path, stars, fits):
    with TemporaryDirectory(prefix='AstroRestore-Siril-stars-') as temporary:
        staged = Path(temporary) / 'sidecar.fits'
        fits.writeto(staged, stars)
        with path.open('xb') as stream:
            try:
                with staged.open('rb') as data:
                    shutil.copyfileobj(data, stream)
            except Exception:
                stream.close()
                path.unlink(missing_ok=True)
                raise


def process_image(siril, args, np, fits, cancel=None, progress=None):
    label = f'AstroRestore {PRODUCTS[args.product]}'
    siril.log(f'{label}: processing the active image.')
    with siril.image_lock():
        requested = getattr(args, 'stars_out', None)
        sidecar = stars_path(siril, requested) if requested else None
        restored, stars = process_array(args, siril.get_image_pixeldata(), np, fits, bool(sidecar), cancel)
        check_cancel(cancel)
        if sidecar is not None:
            save_sidecar(sidecar, stars, fits)
        try:
            if siril.undo_save_state(label) is False:
                raise RuntimeError('Siril could not save the undo state.')
            siril.set_image_pixeldata(restored)
        except Exception:
            if sidecar is not None:
                sidecar.unlink(missing_ok=True)
            raise
    if sidecar is not None:
        siril.log(f'{label}: stars image saved to {sidecar}.')
    siril.log(f'{label}: loaded image updated.')
    if progress is not None:
        progress(100)


def process_sequence(siril, args, np, fits, sequence_type, cancel=None, progress=None):
    sequence = siril.get_seq()
    if sequence is None or sequence.type != sequence_type.SEQ_REGULAR or sequence.number < 2:
        raise ValueError('Load a regular FITS sequence with at least two frames.')
    base = Path(sequence.seqname).name
    directory = Path(siril.get_siril_wd())
    wants_stars = bool(getattr(args, 'stars_out', None))
    names = [f'astro_{args.product}_'] + (['astro_stars_'] if wants_stars else [])
    occupied = [path.name.casefold() for path in directory.iterdir()]
    counter = 1
    while True:
        prefixes = names if counter == 1 else [f'{name}{counter}_' for name in names]
        roots = [prefix + base for prefix in prefixes]
        if not any(name.startswith(root.casefold()) for name in occupied for root in roots):
            break
        counter += 1

    for frame in range(sequence.number):
        siril.log(f'AstroRestore {PRODUCTS[args.product]}: frame {frame + 1}/{sequence.number}.')
        restored, stars = process_array(args, siril.get_seq_frame_pixeldata(frame), np, fits, wants_stars, cancel)
        check_cancel(cancel)
        siril.set_seq_frame_pixeldata(frame, restored, prefix=prefixes[0])
        if wants_stars:
            siril.set_seq_frame_pixeldata(frame, stars, prefix=prefixes[1])
        if progress is not None:
            progress(round(100 * (frame + 1) / sequence.number))
    for root in roots:
        if not siril.create_new_seq(root):
            raise RuntimeError(f'Siril did not register sequence {root}. The processed frames are in {directory}.')
    siril.log(f'AstroRestore: sequences created ({", ".join(roots)}).')


def process_window(qt, core, product, image_available, sequence_available):
    class ProcessDialog(qt.QDialog):
        busy = False

        def reject(self):
            if not self.busy:
                super().reject()

    dialog = ProcessDialog()
    dialog.setWindowTitle(f'AstroRestore {NAMES[product]}')
    outer = qt.QVBoxLayout(dialog)
    outer.setContentsMargins(0, 0, 0, 0)
    scroll = qt.QScrollArea()
    scroll.setFrameShape(qt.QFrame.Shape.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(core.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    outer.addWidget(scroll, 1)
    content = qt.QWidget()
    scroll.setWidget(content)
    layout = qt.QVBoxLayout(content)
    header = qt.QLabel(NAMES[product])
    header.setStyleSheet('font-size: 15px; font-weight: 600;')
    layout.addWidget(header)
    exe, models = locations()
    layout.addWidget(qt.QLabel(f'AstroRestore · {PRODUCTS[product]} · ' +
                              ('Engine ready' if exe.is_file() else 'Engine unavailable')))
    if product == 'detail':
        model = qt.QGroupBox('AI model')
        row = qt.QHBoxLayout(model)
        version = qt.QComboBox()
        version.addItem('Latest (v5)')
        row.addWidget(version)
        row.addStretch()
        layout.addWidget(model)

    groups = qt.QGridLayout()
    groups.setColumnStretch(0, 1)
    groups.setColumnStretch(1, 1)
    layout.addLayout(groups)
    boxes, controls = {}, {}

    def group(title, index):
        box = qt.QGroupBox(title)
        grid = qt.QGridLayout(box)
        groups.addWidget(box, index // 2, index % 2)
        boxes[title] = grid

    def toggle(group_name, key, label):
        grid = boxes[group_name]
        widget = qt.QCheckBox(label)
        grid.addWidget(widget, grid.rowCount(), 0, 1, 3)
        controls[key] = (widget,)
        return widget

    def number(group_name, key, label, default, minimum, maximum, precision=2, unit=''):
        grid = boxes[group_name]
        row = grid.rowCount()
        title = qt.QLabel(label)
        spin = qt.QDoubleSpinBox() if precision else qt.QSpinBox()
        spin.setRange(minimum, maximum)
        if precision:
            spin.setDecimals(precision)
            spin.setSingleStep(10 ** -precision)
        if unit:
            spin.setSuffix(' ' + unit)
        spin.setValue(default)
        slider = qt.QSlider(core.Qt.Orientation.Horizontal)
        slider.setMinimumWidth(90)
        factor = 10 ** precision
        slider.setRange(round(minimum * factor), round(maximum * factor))

        def update_slider(value):
            tick = round(value * factor)
            with core.QSignalBlocker(slider):
                slider.setValue(tick)

        def update_spin(tick):
            value = tick / factor
            if not precision:
                value = int(value)
            spin.setValue(value)

        update_slider(default)
        slider.valueChanged.connect(update_spin)
        spin.valueChanged.connect(update_slider)
        grid.addWidget(title, row, 0)
        grid.addWidget(spin, row, 1)
        grid.addWidget(slider, row, 2)
        grid.setColumnStretch(2, 1)
        controls[key] = (spin, slider, title)
        return spin

    def enabled(key, state):
        for widget in controls[key][:2]:
            widget.setEnabled(state)

    def visible(key, state):
        for widget in controls[key]:
            widget.setVisible(state)

    def value(key):
        widget = controls[key][0]
        return widget.isChecked() if isinstance(widget, qt.QCheckBox) else widget.value()

    if product == 'detail':
        group('Stellar Adjustments', 0)
        group('Nonstellar Adjustments', 1)
        group('Options', 2)
        group('Engine', 3)
        number('Stellar Adjustments', 'sharpen_stars', 'Sharpen Stars', .50, 0, .70)
        number('Stellar Adjustments', 'adjust_halos', 'Adjust Star Halos', 0, -.50, .50)
        auto = toggle('Nonstellar Adjustments', 'auto', 'Automatic PSF')
        auto.setChecked(True)
        psf = number('Nonstellar Adjustments', 'psf_diameter', 'PSF Diameter', 0, 0, 8, precision=1, unit='pixels')
        number('Nonstellar Adjustments', 'sharpen_nonstellar', 'Sharpen Nonstellar', .50, 0, 1)
        lunar = toggle('Options', 'lunar_planetary', 'Lunar/Planetary Mode')
        correct = toggle('Options', 'correct_only', 'Correct Only')
        pins = {'sharpen_stars': 0, 'adjust_halos': 0, 'auto': True, 'psf_diameter': 0,
                'sharpen_nonstellar': 0, 'lunar_planetary': False}
        saved = {}

        def put(key, new_value):
            widget = controls[key][0]
            with core.QSignalBlocker(widget):
                if isinstance(widget, qt.QCheckBox):
                    widget.setChecked(new_value)
                else:
                    widget.setValue(new_value)
            if not isinstance(widget, qt.QCheckBox):
                widget.valueChanged.emit(widget.value())

        def detail_state():
            is_correct = correct.isChecked()
            if is_correct and not saved:
                saved.update((key, value(key)) for key in pins)
            if not is_correct and saved:
                for key, previous in saved.items():
                    put(key, previous)
                saved.clear()
            if is_correct:
                for key, pinned in pins.items():
                    put(key, pinned)
            is_lunar = lunar.isChecked()
            if is_lunar:
                for key, pinned in (('sharpen_stars', 0), ('adjust_halos', 0), ('auto', False)):
                    put(key, pinned)
            use_auto = auto.isChecked() and not is_lunar
            if use_auto:
                psf.setValue(0)
            for key in pins:
                active = not is_correct
                if key == 'psf_diameter':
                    active = active and not use_auto
                if key in ('sharpen_stars', 'adjust_halos', 'auto'):
                    active = active and not is_lunar
                enabled(key, active)

        for widget in (auto, lunar, correct):
            widget.toggled.connect(detail_state)
        detail_state()

    if product == 'denoise':
        group('Options', 0)
        group('Denoise', 1)
        group('Engine', 2)
        color = toggle('Options', 'csep', 'Intensity/Color Separation')
        frequency = toggle('Options', 'fsep', 'Frequency Separation')
        modes = { (False, False): ('strength',), (True, False): ('di', 'dc'),
                  (False, True): ('dhf', 'dlf'), (True, True): ('dihf', 'dchf', 'dilf', 'dclf') }
        amounts = (
            ('strength', 'Denoise'), ('di', 'Denoise Intensity'), ('dc', 'Denoise Color'),
            ('dhf', 'Denoise HF'), ('dlf', 'Denoise LF'),
            ('dihf', 'Denoise HF Intensity'), ('dchf', 'Denoise HF Color'),
            ('dilf', 'Denoise LF Intensity'), ('dclf', 'Denoise LF Color'),
        )
        for key, label in amounts:
            number('Denoise', key, label, .90, 0, 1)
        number('Denoise', 'frequency_scale', 'HF/LF Scale', 5, 1, 100, precision=1, unit='pixels')
        number('Denoise', 'iterations', 'Iterations', 2, 1, 5, precision=0)

        def noise_state():
            mode = (color.isChecked(), frequency.isChecked())
            for key, _ in amounts:
                visible(key, key in modes[mode])
            visible('frequency_scale', mode[1])

        color.toggled.connect(noise_state)
        frequency.toggled.connect(noise_state)
        noise_state()

    if product == 'stars':
        group('Options', 0)
        group('Engine', 1)
        stars = toggle('Options', 'stars', 'Generate Star Image')
        unscreen = toggle('Options', 'unscreen', 'Unscreen Stars')

        def stars_state(checked):
            unscreen.setEnabled(checked)
            if not checked:
                unscreen.setChecked(False)

        stars.toggled.connect(stars_state)
        stars_state(False)

    number('Engine', 'overlap', 'Tile Overlap', .20, 0, .50)
    target = qt.QGroupBox('Apply to')
    row = qt.QHBoxLayout(target)
    image = qt.QRadioButton('Loaded image')
    sequence = qt.QRadioButton('Loaded sequence')
    image.setEnabled(image_available)
    sequence.setEnabled(sequence_available)
    (sequence if sequence_available and not image_available else image).setChecked(True)
    row.addWidget(image)
    row.addWidget(sequence)
    layout.addWidget(target)
    engine = qt.QGroupBox('Compute device')
    row = qt.QHBoxLayout(engine)
    device = qt.QComboBox()
    for name, key in compute_options():
        device.addItem(name, key)
    row.addWidget(device)
    row.addStretch()
    layout.addWidget(engine)
    layout.addStretch()

    footer = qt.QVBoxLayout()
    footer.setContentsMargins(9, 0, 9, 9)
    outer.addLayout(footer)
    progress = qt.QProgressBar()
    progress.setRange(0, 100)
    footer.addWidget(progress)
    log = qt.QPlainTextEdit()
    log.setReadOnly(True)
    log.setFixedHeight(80)
    footer.addWidget(log)
    actions = qt.QHBoxLayout()
    about = qt.QPushButton('About')
    about.clicked.connect(lambda: qt.QMessageBox.about(dialog, 'AstroRestore', f'{NAMES[product]} · {PRODUCTS[product]}'))
    actions.addWidget(about)
    actions.addStretch()
    run = qt.QPushButton(f'Run {NAMES[product]}')
    run.setEnabled(image_available or sequence_available)
    actions.addWidget(run)
    close = qt.QPushButton('Close')
    close.clicked.connect(dialog.reject)
    actions.addWidget(close)
    footer.addLayout(actions)

    def options():
        args = [product, '--device', device.currentData(), '--overlap', str(value('overlap'))]
        if sequence.isChecked():
            args.append('--sequence')
        if product == 'detail':
            for key, *_ in NUMERIC[product]:
                if key != 'psf_diameter' or not value('auto'):
                    args += [flag(key), str(value(key))]
            args.extend(flag(key) for key in ('correct_only', 'lunar_planetary') if value(key))
        if product == 'denoise':
            args += ['--iterations', str(value('iterations')), '--frequency-scale', str(value('frequency_scale'))]
            mode = value('csep'), value('fsep')
            bands = { (True, False): ('di', 'di', 'dc', 'dc'),
                      (False, True): ('dhf', 'dlf', 'dhf', 'dlf'),
                      (True, True): ('dihf', 'dilf', 'dchf', 'dclf') }
            if mode in bands:
                args += ['--band-strengths', *(str(value(key)) for key in bands[mode])]
            else:
                args += ['--strength', str(value('strength'))]
        if product == 'stars' and value('stars'):
            args += ['--stars-out', '--stars-mode', 'screen' if value('unscreen') else 'add']
        return parse_args(args)

    dialog.resize(650, {'detail': 490, 'denoise': 530, 'stars': 410}[product])
    return dialog, run, close, progress, log, options


def gui(process, product, image_available, sequence_available):
    from PyQt6 import QtCore, QtWidgets as qt

    app = qt.QApplication.instance() or qt.QApplication([])
    if product is None:
        name, accepted = qt.QInputDialog.getItem(None, 'AstroRestore', 'Process', list(NAMES.values()), editable=False)
        if not accepted:
            return 0
        product = next(key for key, title in NAMES.items() if title == name)
    dialog, run, close, progress, log, options = process_window(qt, QtCore, product, image_available, sequence_available)
    failed = False
    worker = None

    class Worker(QtCore.QThread):
        completion = QtCore.pyqtSignal(str, bool)
        progress = QtCore.pyqtSignal(int)

        def __init__(self, parameters):
            super().__init__(dialog)
            self.parameters = parameters
            self.cancelled = Event()

        def run(self):
            try:
                process(self.parameters, self.cancelled, self.progress.emit)
            except ProcessingCancelled:
                self.completion.emit('Processing cancelled.', False)
            except Exception as error:
                self.completion.emit(str(error), True)
            else:
                self.completion.emit('Processing complete.', False)

    def update_progress(value):
        progress.setRange(0, 100)
        progress.setValue(value)

    def finished(message, error):
        nonlocal failed
        failed = error
        log.appendPlainText(message)
        update_progress(100 if message == 'Processing complete.' else 0)

    def idle():
        dialog.busy = False
        close.setEnabled(True)
        run.setEnabled(True)
        run.setText(f'Run {NAMES[product]}')

    def execute():
        nonlocal worker
        if dialog.busy:
            worker.cancelled.set()
            run.setEnabled(False)
            return
        worker = Worker(options())
        worker.completion.connect(finished)
        worker.progress.connect(update_progress)
        worker.finished.connect(idle)
        dialog.busy = True
        close.setEnabled(False)
        run.setText('Cancel')
        progress.setRange(0, 0)
        log.appendPlainText(f'Running {NAMES[product]}…')
        worker.start()

    run.clicked.connect(execute)
    dialog.exec()
    return int(failed)


def main(argv, product=None):
    import sirilpy

    args = parse_args(([product] if product else []) + argv) if argv else None
    sirilpy.ensure_installed('numpy', 'astropy', *(() if argv else ('PyQt6',)))
    import numpy as np
    from astropy.io import fits

    siril = sirilpy.SirilInterface()
    siril.connect()

    def process(options, cancel=None, progress=None):
        if not options.exe.is_file() or not options.models.is_dir():
            raise FileNotFoundError('The AstroRestore engine or recovered model directory is missing.')
        if options.sequence:
            process_sequence(siril, options, np, fits, sirilpy.SequenceType, cancel, progress)
        else:
            process_image(siril, options, np, fits, cancel, progress)

    try:
        siril.cmd('requires', '1.4.4')
        if args is not None:
            process(args)
        else:
            return gui(process, product, siril.is_image_loaded(), siril.is_sequence_loaded())
    except Exception as exc:
        siril.log(f'AstroRestore: {exc}')
        return 1
    finally:
        siril.disconnect()
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
