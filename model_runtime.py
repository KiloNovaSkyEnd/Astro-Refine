"""Standalone ONNX inference for private research copies of the three models."""

from pathlib import Path

import numpy as np
import onnxruntime as ort

from compute_devices import automatic_device, dml_adapters


MODELS = {
    'Detail Restoration': 'detail-restoration.onnx',
    'Noise Reduction': 'noise-reduction.onnx',
    'Star Separation': 'star-separation.onnx',
}


def preferred_dml_adapter():
    """Return the historical dedicated-memory choice for callers using GPU indices."""
    adapters = dml_adapters()
    if not adapters:
        raise RuntimeError('DXGI reported no hardware adapters for DirectML.')
    adapter = max(adapters, key=lambda item: item['dedicated_memory'])
    return int(adapter['device'][3:]), adapter['name']


class ModelRuntime:
    def __init__(self, directory: Path, model: str, device: str):
        model_path = directory / MODELS[model]
        if not model_path.is_file():
            raise FileNotFoundError(f'{model} requires a compatible ONNX model at: {model_path}')
        self.model = model
        self.device = device
        self.adapter_name = None
        if device == 'auto':
            adapter = automatic_device(dml_adapters())
            self.device = adapter['device']
            self.adapter_name = adapter['name']
        options = ort.SessionOptions()
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.enable_mem_pattern = False
        if self.device == 'cpu':
            providers = ['CPUExecutionProvider']
        elif self.device.startswith('dml') and self.device[3:].isdigit():
            providers = [('DmlExecutionProvider', {'device_id': self.device[3:]}), 'CPUExecutionProvider']
        else:
            raise ValueError(f'Unsupported device: {device}')
        self.session = ort.InferenceSession(str(model_path), sess_options=options, providers=providers)
        if self.device != 'cpu' and self.session.get_providers()[0] != 'DmlExecutionProvider':
            raise RuntimeError(f'DirectML could not initialize on {self.device}.')

    def infer(self, image: np.ndarray, parameters=None):
        feeds = {}
        for spec in self.session.get_inputs():
            value = image if spec.name in ('input', 'input:0') else parameters
            if value is None:
                raise ValueError(f'Missing {spec.name} for {self.model}')
            array = np.asarray(value, dtype=np.float32, order='C')
            if list(array.shape) != spec.shape:
                raise ValueError(f'{spec.name} expected {spec.shape}, got {array.shape}')
            feeds[spec.name] = array
        name = self.session.get_outputs()[0].name
        return self.session.run([name], feeds)[0]
