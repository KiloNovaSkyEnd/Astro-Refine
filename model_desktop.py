"""Windowed front end for the packaged AstroRestore model engine."""

import argparse
import json
from pathlib import Path
from queue import Empty, Queue
import math
import subprocess
import sys
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from compute_devices import CPU, automatic_device, dml_adapters


MODELS = {'DetailRestoration': 'detail', 'NoiseReduction': 'denoise', 'StarSeparation': 'stars'}
VERSIONS = {'detail': 'Latest (ML 5)', 'denoise': 'Latest (ML 3.1)', 'stars': 'ML 11'}
FORMATS = [('Astronomy images', '*.fit *.fits *.fts *.tif *.tiff *.xisf'), ('All files', '*.*')]


def engine_command():
    if getattr(sys, 'frozen', False):
        return [Path(sys.executable).with_name('AstroRestoreModels.exe')]
    return [sys.executable, Path(__file__).with_name('model_cli.py')]


class Desktop:
    def __init__(self, root, engine=None):
        self.root = root
        self.engine = engine_command() if engine is None else engine
        self.completed = Queue()
        self.running = False
        self.suggested = ''
        self.input = tk.StringVar()
        self.output = tk.StringVar()
        self.model = tk.StringVar(value=next(iter(MODELS)))
        self.depth = tk.StringVar(value='32F')
        self.compression = tk.StringVar(value='Same as input')
        self.status = tk.StringVar(value='Select an image to begin.')
        root.title('AstroRestore')
        root.minsize(406, 1)
        root.resizable(False, False)
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.columnconfigure(0, weight=1)

        style = ttk.Style(root)
        style.theme_use('clam')
        style.configure('Section.TLabel', font=('Segoe UI', 9, 'bold'))
        style.configure('Options.TCheckbutton', foreground='#165b93')
        self.scale_art = self.style_scale(style)
        self.check_art = self.style_checks(style)
        style.configure('TButton', padding=(7, 3))

        body = ttk.Frame(root, padding=(8, 8))
        body.grid(sticky='nsew')
        body.columnconfigure(0, weight=1)
        self.options = ttk.Frame(body)
        self.options.grid(row=0, column=0, sticky='ew')
        self.options.columnconfigure(0, weight=1)
        self.panels = {name: ttk.Frame(self.options) for name in MODELS.values()}
        self.advanced = {}
        self.benchmark_buttons = []
        try:
            self.adapters = dml_adapters()
        except (OSError, RuntimeError):
            self.adapters = []
        self.device_choices = {}
        self.refresh_devices()
        self.build_options()

        self.show_files = tk.BooleanVar()
        ttk.Checkbutton(body, text='Files and output', variable=self.show_files, style='Options.TCheckbutton',
                        command=self.toggle_files).grid(row=1, column=0, sticky='ew', pady=(6, 0))
        self.files = ttk.Frame(body, padding=(5, 4))
        self.files.grid(row=2, column=0, sticky='ew')
        self.files.columnconfigure(1, weight=1)
        self.path_row(self.files, 0, 'Input image', self.input, self.pick_input)
        self.path_row(self.files, 1, 'Output image', self.output, self.pick_output)
        self.stars = tk.StringVar()
        self.stars_file = ttk.Frame(self.files)
        self.stars_file.columnconfigure(1, weight=1)
        self.path_row(self.stars_file, 0, 'Stars output', self.stars, self.pick_stars)
        self.stars_file.grid(row=2, column=0, columnspan=3, sticky='ew')
        ttk.Label(self.files, text='Depth').grid(row=3, column=0, sticky='w')
        ttk.Combobox(self.files, state='readonly', width=7, values=('8U', '16U', '32F', '64F'),
                     textvariable=self.depth).grid(row=3, column=1, sticky='w')
        ttk.Label(self.files, text='XISF compression').grid(row=4, column=0, sticky='w', padx=(0, 8), pady=3)
        ttk.Combobox(self.files, state='readonly', textvariable=self.compression,
                     values=('Same as input', 'none', 'zlib', 'zlib+sh', 'lz4', 'lz4+sh', 'lz4hc', 'lz4hc+sh')).grid(
            row=4, column=1, sticky='ew', pady=3)
        self.toggle_files()
        ttk.Label(body, text='Process').grid(row=3, column=0, sticky='w')
        selector = ttk.Combobox(body, state='readonly', values=list(MODELS), textvariable=self.model, width=23)
        selector.grid(row=3, column=0, sticky='w', padx=(52, 0), pady=(5, 0))
        selector.bind('<<ComboboxSelected>>', self.switch_model)
        self.switch_model()

        footer = ttk.Frame(body, padding=(0, 12, 0, 0))
        footer.grid(row=4, column=0, sticky='ew')
        footer.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(footer, mode='indeterminate')
        self.progress.grid(row=0, column=0, sticky='ew', padx=(0, 10))
        self.run_button = ttk.Button(footer, text='Run', command=self.start)
        self.run_button.grid(row=0, column=1)
        ttk.Label(footer, textvariable=self.status, wraplength=418, justify='left').grid(
            row=1, column=0, columnspan=2, sticky='w', pady=(9, 0))

    def style_scale(self, style):
        track = tk.PhotoImage(master=self.root, width=3, height=5)
        track.put('#939393', to=(0, 0, 3, 1))
        track.put('#ededed', to=(0, 1, 3, 4))
        track.put('#a1a1a1', to=(0, 4, 3, 5))
        handle = tk.PhotoImage(master=self.root, width=11, height=11)
        for y in range(11):
            for x in range(11):
                distance = (x - 5) ** 2 + (y - 5) ** 2
                if distance <= 26:
                    gray = 147 if distance >= 18 else 240 - 6 * y
                    handle.put('#%02x%02x%02x' % (gray, gray, gray), (x, y))
        style.element_create('ProcessScale.trough', 'image', track, border=(1, 0, 1, 0), sticky='ew')
        style.element_create('ProcessScale.slider', 'image', handle)
        style.layout('Process.Horizontal.TScale', [
            ('ProcessScale.trough', {'sticky': 'ew', 'children': [
                ('ProcessScale.slider', {'side': 'left', 'sticky': ''})]})
        ])
        return track, handle

    def style_checks(self, style):
        def icon(checked, enabled):
            item = tk.PhotoImage(master=self.root, width=13, height=13)
            item.put('#898989', to=(0, 0, 13, 13))
            item.put('#ffffff' if enabled else '#dddddd', to=(1, 1, 12, 12))
            if checked:
                for x, y in ((3, 6), (4, 7), (5, 8), (6, 7), (7, 6), (8, 5), (9, 4)):
                    item.put('#282828' if enabled else '#919191', to=(x, y, x + 1, y + 2))
            return item

        empty, checked, disabled, both = icon(False, True), icon(True, True), icon(False, False), icon(True, False)
        style.element_create('ProcessCheck.indicator', 'image', empty, ('disabled', 'selected', both),
                             ('disabled', disabled), ('selected', checked), padding=(0, 0, 4, 0))
        style.layout('TCheckbutton', [('Checkbutton.padding', {'sticky': 'nswe', 'children': [
            ('ProcessCheck.indicator', {'side': 'left', 'sticky': ''}),
            ('Checkbutton.focus', {'side': 'left', 'sticky': 'w', 'children': [
                ('Checkbutton.label', {'sticky': 'nswe'})]})
        ]})])
        return empty, checked, disabled, both

    @staticmethod
    def field(panel, row, label, value):
        ttk.Label(panel, text=label).grid(row=row, column=0, sticky='w', padx=(0, 10), pady=3)
        ttk.Entry(panel, textvariable=value).grid(row=row, column=1, sticky='ew', pady=3)

    def path_row(self, panel, row, label, value, action):
        self.field(panel, row, label, value)
        ttk.Button(panel, text='Browse…', command=action).grid(row=row, column=2, padx=(8, 0), pady=3)

    @staticmethod
    def section(parent, title):
        ttk.Label(parent, text=title, style='Section.TLabel').pack(anchor='w', pady=(12, 3))
        section = ttk.Frame(parent)
        section.pack(fill='x')
        return section

    def slider(self, parent, label, default, minimum, maximum, precision=2, logarithmic=False):
        row = ttk.Frame(parent)
        row.pack(fill='x', pady=2)
        ttk.Label(row, text=label, width=19, anchor='e').pack(side='left', padx=(0, 6))
        value = tk.StringVar(value=f'{default:.{precision}f}')
        entry = ttk.Entry(row, textvariable=value, width=6)
        entry.pack(side='left', padx=(0, 4))
        position = math.log1p(default) if logarithmic else default
        limits = (math.log1p(minimum), math.log1p(maximum)) if logarithmic else (minimum, maximum)
        slider = ttk.Scale(row, from_=limits[0], to=limits[1], style='Process.Horizontal.TScale',
                           command=lambda x: value.set(f'{(math.expm1(float(x)) if logarithmic else float(x)):.{precision}f}'))
        slider.set(position)
        slider.pack(side='left', fill='x', expand=True)

        def commit(_event=None):
            try:
                number = float(value.get())
            except ValueError:
                number = default
            if not math.isfinite(number):
                number = default
            set_value(min(maximum, max(minimum, number)))

        def set_value(number):
            disabled = slider.instate(['disabled'])
            if disabled:
                slider.state(['!disabled'])
            slider.set(math.log1p(number) if logarithmic else number)
            if disabled:
                slider.state(['disabled'])
            value.set(f'{number:.{precision}f}')

        entry.bind('<FocusOut>', commit)
        entry.bind('<Return>', commit)
        return row, value, entry, slider, set_value

    @staticmethod
    def enable_number(number, enabled):
        state = '!disabled' if enabled else 'disabled'
        for widget in number[2:4]:
            widget.state([state])

    def build_options(self):
        for operation, panel in self.panels.items():
            model = ttk.Frame(panel)
            model.pack(fill='x', pady=(27, 6))
            version_label_width = {'detail': 19, 'denoise': 18, 'stars': 15}[operation]
            ttk.Label(model, text='ML Version:', width=version_label_width, anchor='e').pack(side='left', padx=(0, 5))
            version = ttk.Combobox(model, state='readonly', values=(VERSIONS[operation],), width=15)
            version.current(0)
            version.pack(side='left')

            if operation == 'detail':
                self.build_detail(panel)
            elif operation == 'denoise':
                self.build_noise(panel)
            else:
                self.build_stars(panel)

            extra = ttk.Frame(panel)
            bar = tk.Frame(panel, background='#c8c5bc', takefocus=True, cursor='hand2')
            bar.pack(fill='x', pady=(4, 0))
            style = {'background': '#c8c5bc', 'foreground': '#165b93', 'font': ('Segoe UI', 9, 'bold')}
            title = tk.Label(bar, text='Additional Options', padx=4, **style)
            title.pack(side='left')
            arrow = tk.Label(bar, text='▾', padx=5, **style)
            arrow.pack(side='right')

            def fold(_event, frame=extra, indicator=arrow):
                expanded = frame.winfo_manager() == 'pack'
                if expanded:
                    frame.pack_forget()
                else:
                    frame.pack(fill='x')
                indicator.configure(text='▾' if expanded else '▴')

            for widget in (bar, title, arrow):
                widget.bind('<Button-1>', fold)
            for event in ('<Return>', '<space>'):
                bar.bind(event, fold)
            overlap = self.slider(extra, 'Tile Overlap:', 0.2, 0, 0.5)
            device = tk.StringVar(value=self.automatic_label)
            choices = ttk.Frame(extra)
            choices.pack(fill='x', pady=2)
            ttk.Label(choices, text='Compute Device:', width=19, anchor='e').pack(side='left', padx=(0, 6))
            selector = ttk.Combobox(choices, state='readonly', values=list(self.device_choices),
                                    textvariable=device, width=17)
            selector.pack(side='left')
            fastest = ttk.Button(choices, text='Find Fastest', command=lambda name=operation: self.find_fastest(name))
            fastest.pack(side='left', padx=(5, 0))
            self.advanced[operation] = overlap[1], device, selector
            self.benchmark_buttons.append(fastest)

    def refresh_devices(self):
        prior = self.device_choices
        self.automatic_label = f"Automatic ({automatic_device(self.adapters)['name']})"
        self.device_choices = {self.automatic_label: 'auto'}
        ranked = sorted(self.adapters, key=lambda item: item['dedicated_memory'], reverse=True)
        for index, item in enumerate(ranked):
            self.device_choices[f"GPU {index} ({item['name']})"] = item['device']
        self.device_choices[CPU['name']] = CPU['device']
        for _, value, selector in self.advanced.values():
            current = prior.get(value.get(), 'auto')
            selector.configure(values=list(self.device_choices))
            value.set(self.device_label(current))

    def device_label(self, device):
        return next((name for name, key in self.device_choices.items() if key == device), self.automatic_label)

    def build_detail(self, panel):
        stellar = self.section(panel, 'Stellar Adjustments')
        star = self.slider(stellar, 'Sharpen Stars:', 0.50, 0, 0.7)
        halo = self.slider(stellar, 'Adjust Star Halos:', 0.26, -0.5, 0.5)
        nonstellar = self.section(panel, 'Nonstellar Adjustments')
        self.automatic = tk.BooleanVar(value=True)
        automatic = ttk.Checkbutton(nonstellar, text='Automatic PSF', variable=self.automatic, command=self.detail_state)
        automatic.pack(anchor='w')
        psf = self.slider(nonstellar, 'PSF Diameter (pixels):', 0, 0, 8, precision=1)
        sharp = self.slider(nonstellar, 'Sharpen Nonstellar:', 0.50, 0, 1)
        options = self.section(panel, 'Options')
        self.correct = tk.BooleanVar()
        self.lunar = tk.BooleanVar()
        correct = ttk.Checkbutton(options, text='Correct Only', variable=self.correct, command=self.detail_state)
        correct.pack(side='left', padx=(0, 9))
        lunar = ttk.Checkbutton(options, text='Lunar/Planetary Mode', variable=self.lunar, command=self.detail_state)
        lunar.pack(side='left')
        self.detail = dict(zip(('--sharpen-stars', '--adjust-halos', '--psf-diameter', '--sharpen-nonstellar'),
                            (star, halo, psf, sharp)))
        self.detail_boxes = automatic, correct, lunar
        self.detail_saved = None
        self.detail_state()

    def detail_state(self):
        correct, lunar = self.correct.get(), self.lunar.get()
        mode = 'correct' if correct else 'lunar' if lunar else None
        if mode and self.detail_saved is None:
            self.detail_saved = [float(number[1].get()) for number in self.detail.values()], self.automatic.get()
        if mode is None and self.detail_saved is not None:
            saved, auto = self.detail_saved
            for number, value in zip(self.detail.values(), saved):
                if self.detail_mode == 'correct' or number in tuple(self.detail.values())[:2]:
                    number[4](value)
            self.automatic.set(auto)
            self.detail_saved = None
        self.detail_mode = mode
        automatic, correct_box, lunar_box = self.detail_boxes
        automatic.state(['disabled' if mode else '!disabled'])
        correct_box.state(['disabled' if lunar else '!disabled'])
        lunar_box.state(['disabled' if correct else '!disabled'])
        if mode:
            self.automatic.set(correct)
        for index, number in enumerate(self.detail.values()):
            pinned = correct or lunar and index < 2 or self.automatic.get() and index == 2
            if pinned:
                number[4](0)
            self.enable_number(number, not pinned)

    def build_noise(self, panel):
        options = self.section(panel, 'Options')
        self.color_split = tk.BooleanVar()
        self.frequency_split = tk.BooleanVar()
        ttk.Checkbutton(options, text='Intensity/Color Separation', variable=self.color_split,
                        command=self.noise_state).pack(side='left', padx=(0, 9))
        ttk.Checkbutton(options, text='Frequency Separation', variable=self.frequency_split,
                        command=self.noise_state).pack(side='left')
        section = self.section(panel, 'Denoise')
        levels = (
            ('global', 'Denoise', 1), ('intensity', 'Denoise Intensity', 0.70), ('color', 'Denoise Color', 0.80),
            ('high', 'Denoise HF', 0.90), ('low', 'Denoise LF', 0.90),
            ('high_i', 'Denoise HF Intensity', 0.61), ('high_c', 'Denoise HF Color', 0.81),
            ('low_i', 'Denoise LF Intensity', 0.26), ('low_c', 'Denoise LF Color', 0.59),
        )
        self.noise = {key: self.slider(section, label + ':', default, 0, 1) for key, label, default in levels}
        self.noise['scale'] = self.slider(section, 'HF/LF Scale (pixels):', 5, 1, 100, precision=1, logarithmic=True)
        self.noise['iterations'] = self.slider(section, 'Iterations:', 2, 1, 5, precision=0)
        self.noise_state()

    def noise_state(self):
        for number in self.noise.values():
            number[0].pack_forget()
        color, frequency = self.color_split.get(), self.frequency_split.get()
        if color and frequency:
            keys = ('high_i', 'high_c', 'low_i', 'low_c')
        elif color:
            keys = ('intensity', 'color')
        elif frequency:
            keys = ('high', 'low')
        else:
            keys = ('global',)
        self.noise_keys = keys
        for key in (*keys, *(('scale',) if frequency else ()), 'iterations'):
            self.noise[key][0].pack(fill='x', pady=2)

    def build_stars(self, panel):
        options = self.section(panel, 'Options')
        self.generate_stars = tk.BooleanVar(value=True)
        self.unscreen = tk.BooleanVar()
        ttk.Checkbutton(options, text='Generate Star Image', variable=self.generate_stars,
                        command=self.stars_state).pack(side='left', padx=(0, 9))
        self.unscreen_box = ttk.Checkbutton(options, text='Unscreen Stars', variable=self.unscreen)
        self.unscreen_box.pack(side='left')

    def stars_state(self):
        self.unscreen_box.state(['!disabled' if self.generate_stars.get() else 'disabled'])
        if not self.generate_stars.get():
            self.unscreen.set(False)
        self.toggle_files()

    def toggle_files(self):
        if self.show_files.get():
            self.files.grid()
        else:
            self.files.grid_remove()
        if MODELS[self.model.get()] == 'stars' and self.generate_stars.get():
            self.stars_file.grid()
        else:
            self.stars_file.grid_remove()

    def switch_model(self, _event=None):
        for panel in self.panels.values():
            panel.grid_remove()
        self.panels[MODELS[self.model.get()]].grid(row=0, column=0, sticky='ew')
        self.root.title(f'AstroRestore {self.model.get()}')
        self.toggle_files()
        self.suggest_output()

    def suggest_output(self):
        if self.input.get() and self.output.get() in ('', self.suggested):
            path = Path(self.input.get())
            self.suggested = str(path.with_stem(f'{path.stem}_{MODELS[self.model.get()]}'))
            self.output.set(self.suggested)

    def pick_input(self):
        value = filedialog.askopenfilename(parent=self.root, filetypes=FORMATS)
        if value:
            self.input.set(value)
            self.suggest_output()

    def save_path(self, initial):
        current = Path(initial)
        return filedialog.asksaveasfilename(parent=self.root, filetypes=FORMATS, defaultextension=current.suffix or '.tif',
                                            initialdir=current.parent, initialfile=current.name)

    def pick_output(self):
        value = self.save_path(self.output.get() or 'restored.tif')
        if value:
            self.output.set(value)

    def pick_stars(self):
        output = Path(self.output.get() or 'restored.tif')
        value = self.save_path(self.stars.get() or str(output.with_stem(output.stem + '_stars')))
        if value:
            self.stars.set(value)

    def arguments(self):
        source, output = self.input.get().strip(), self.output.get().strip()
        if not source or not Path(source).is_file():
            raise ValueError('Select an existing input image.')
        if not output:
            raise ValueError('Select an output filename.')
        operation = MODELS[self.model.get()]
        overlap, device, _ = self.advanced[operation]
        args = [operation, source, output, '--depth', self.depth.get(), '--device', self.device_choices[device.get()],
                '--overlap', overlap.get()]
        if self.compression.get() != 'Same as input':
            args += ['--xisf-compression', self.compression.get()]
        if operation == 'detail':
            for flag, number in self.detail.items():
                if flag != '--psf-diameter' or not self.automatic.get():
                    args += [flag, number[1].get()]
            if self.correct.get():
                args.append('--correct-only')
            if self.lunar.get():
                args.append('--lunar-planetary')
        elif operation == 'denoise':
            keys = self.noise_keys
            value = lambda key: self.noise[key][1].get()
            args += ['--iterations', value('iterations')]
            if keys == ('global',):
                args += ['--strength', value('global')]
            else:
                order = {
                    ('intensity', 'color'): ('intensity', 'intensity', 'color', 'color'),
                    ('high', 'low'): ('high', 'low', 'high', 'low'),
                    ('high_i', 'high_c', 'low_i', 'low_c'): ('high_i', 'low_i', 'high_c', 'low_c'),
                }
                args += ['--frequency-scale', value('scale'), '--band-strengths', *map(value, order[keys])]
        elif self.generate_stars.get():
            target = Path(output)
            stars = self.stars.get().strip() or str(target.with_stem(target.stem + '_stars'))
            args += ['--stars-out', stars, '--stars-mode', 'screen' if self.unscreen.get() else 'add']
        return args

    def start(self):
        if self.running:
            return
        try:
            args = self.arguments()
        except ValueError as error:
            self.status.set(str(error))
            self.show_files.set(True)
            self.toggle_files()
            return
        self.start_job(args, f'Processing {Path(args[1]).name}…')

    def find_fastest(self, operation):
        if not self.running:
            self.start_job(['benchmark', operation], 'Finding the fastest compute device…')

    def start_job(self, args, status):
        self.running = True
        for button in [self.run_button, *self.benchmark_buttons]:
            button.state(['disabled'])
        self.progress.start(12)
        self.status.set(status)
        Thread(target=self.run_engine, args=(args,), daemon=True).start()
        self.root.after(100, self.check_engine)

    def run_engine(self, args):
        winner = None
        try:
            result = subprocess.run([*self.engine, *args], capture_output=True, text=True, encoding='utf-8',
                                    errors='replace', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            if result.returncode:
                message = result.stderr.strip() or f'Engine exited with code {result.returncode}.'
            elif args[0] == 'benchmark':
                report = json.loads(result.stdout)
                fastest = report['fastest']
                winner = args[1], fastest['device']
                message = f"Fastest: {fastest['name']} ({fastest['msPerTile']:.1f} ms/tile)"
                skipped = [item['name'] for item in report['devices'] if 'error' in item]
                if skipped:
                    message += '\nUnavailable: ' + ', '.join(skipped)
            else:
                message = f'Saved {args[2]}'
                if '--stars-out' in args:
                    message += f'\nSaved {args[args.index("--stars-out") + 1]}'
        except OSError as error:
            message = f'Unable to start the engine. {error}'
        except (ValueError, KeyError, TypeError) as error:
            message = f'Unable to read the benchmark result. {error}'
        self.completed.put((message, winner))

    def check_engine(self):
        try:
            message, winner = self.completed.get_nowait()
        except Empty:
            self.root.after(100, self.check_engine)
            return
        self.progress.stop()
        self.running = False
        for button in [self.run_button, *self.benchmark_buttons]:
            button.state(['!disabled'])
        if winner is not None:
            operation, device = winner
            self.refresh_devices()
            self.advanced[operation][1].set(self.device_label(device))
        self.status.set(message)

    def close(self):
        if self.running:
            messagebox.showinfo('AstroRestore', 'The current operation is still running.', parent=self.root)
        else:
            self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', nargs='?', type=Path)
    parser.add_argument('--process', choices=('detail', 'noise', 'stars'), default='detail')
    args = parser.parse_args()
    root = tk.Tk()
    desktop = Desktop(root)
    desktop.model.set(dict(zip(('detail', 'noise', 'stars'), MODELS))[args.process])
    desktop.switch_model()
    if args.image is not None and args.image.is_file():
        desktop.input.set(str(args.image.resolve()))
        desktop.suggest_output()
        desktop.show_files.set(True)
        desktop.toggle_files()
    root.mainloop()


if __name__ == '__main__':
    main()
