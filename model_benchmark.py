"""Measure each inference provider in isolation on the selected model's tile."""

import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter

import numpy as np

from calibrated_pipeline import calibrate_detail
from compute_devices import CPU, automatic_device, dml_adapters, save_device
from model_runtime import ModelRuntime


def measure(model, models, device, iterations):
    size = 1024 if model == 'Detail Restoration' else 512
    tile = np.random.default_rng(2026).random((1, size, size, 3), dtype=np.float32)
    parameters = None
    if model == 'Detail Restoration':
        _, sixth = calibrate_detail(tile[0])
        parameters = [[.5, 0, 0, 1, .5, sixth]]
    runtime = ModelRuntime(models, model, device)
    result = runtime.infer(tile, parameters)
    if result.shape != tile.shape or not np.isfinite(result).all():
        raise RuntimeError('The warmup produced invalid samples.')
    seconds = []
    for _ in range(iterations):
        start = perf_counter()
        runtime.infer(tile, parameters)
        seconds.append(perf_counter() - start)
    return {
        'device': runtime.device, 'tiles': iterations, 'tileSize': size,
        'msPerTile': 1000 * sum(seconds) / len(seconds),
        'minMs': 1000 * min(seconds), 'maxMs': 1000 * max(seconds),
    }


def _worker_command():
    if getattr(sys, 'frozen', False):
        return [sys.executable]
    # The Windows venv launcher spawns a second process that can keep pipes
    # open after a timeout. Start the actual interpreter with this import path.
    script = (
        'import runpy, sys; '
        f'sys.path[:] = {sys.path!r}; '
        'sys.argv = sys.argv[1:]; '
        'runpy.run_path(sys.argv[0], run_name="__main__")'
    )
    return [sys._base_executable, '-c', script, Path(__file__).with_name('model_cli.py')]


def benchmark(product, model, models, iterations, device=None, save=True):
    adapters = dml_adapters()
    devices = [*adapters, CPU]
    if device is not None:
        selected = automatic_device(adapters) if device == 'auto' else next(
            (item for item in devices if item['device'] == device), None)
        if selected is None:
            raise ValueError(f'Compute device is unavailable: {device}')
        return dict(measure(model, models, selected['device'], iterations), name=selected['name'])

    results = []
    for item in devices:
        print(f"Benchmarking {item['name']}...", file=sys.stderr, flush=True)
        command = [*_worker_command(), 'benchmark', product, '--models', str(models),
                   '--iterations', str(iterations), '--device', item['device']]
        try:
            process = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace',
                                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                                     timeout=max(60, 30 + 5 * iterations))
            if process.returncode:
                raise RuntimeError(process.stderr.strip() or f'Engine exited with code {process.returncode}.')
            result = json.loads(process.stdout)
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
            result = {'device': item['device'], 'name': item['name'], 'error': str(error)[-400:]}
        results.append(result)
        summary = result['error'] if 'error' in result else f"{result['msPerTile']:.1f} ms/tile"
        print(f"{item['name']}: {summary}", file=sys.stderr, flush=True)
    completed = [item for item in results if 'msPerTile' in item]
    if not completed:
        details = '\n'.join(f"{item['name']}: {item['error']}" for item in results)
        raise RuntimeError(f'No compute device could be benchmarked.\n{details}')
    fastest = min(completed, key=lambda item: item['msPerTile'])
    if save:
        save_device(adapters, fastest['device'])
    return {'fastest': fastest, 'devices': results, 'saved': save}
