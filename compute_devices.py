"""DXGI hardware inventory and the shared AstroRestore device preference."""

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID


CPU = {'device': 'cpu', 'name': 'CPU'}


class _DxgiAdapterDescription(ctypes.Structure):
    _fields_ = [
        ('name', wintypes.WCHAR * 128),
        ('vendor_id', wintypes.UINT),
        ('device_id', wintypes.UINT),
        ('subsystem_id', wintypes.UINT),
        ('revision', wintypes.UINT),
        ('dedicated_video_memory', ctypes.c_size_t),
        ('dedicated_system_memory', ctypes.c_size_t),
        ('shared_system_memory', ctypes.c_size_t),
        ('luid_low', wintypes.DWORD),
        ('luid_high', wintypes.LONG),
        ('flags', wintypes.UINT),
    ]


def _com_method(instance, slot, result, *arguments):
    table = ctypes.cast(instance, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    return ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *arguments)(table[slot])


def dml_adapters():
    """List physical DXGI adapters in DirectML index order."""
    factory = ctypes.c_void_p()
    iid = (ctypes.c_byte * 16).from_buffer_copy(UUID('770aae78-f26f-4dba-a829-253c83d1b387').bytes_le)
    create = ctypes.WinDLL('dxgi').CreateDXGIFactory1
    create.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    create.restype = ctypes.c_long
    if create(iid, ctypes.byref(factory)) != 0:
        raise RuntimeError('Cannot initialize DXGI to select a DirectML device.')

    adapters = []
    try:
        enum = _com_method(factory, 12, ctypes.c_long, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))
        index = 0
        while True:
            adapter = ctypes.c_void_p()
            status = enum(factory, index, ctypes.byref(adapter))
            if status & 0xFFFFFFFF == 0x887A0002:  # DXGI_ERROR_NOT_FOUND
                break
            if status != 0:
                raise RuntimeError(f'DXGI adapter enumeration failed: 0x{status & 0xFFFFFFFF:08x}.')
            try:
                description = _DxgiAdapterDescription()
                describe = _com_method(adapter, 10, ctypes.c_long, ctypes.POINTER(_DxgiAdapterDescription))
                if describe(adapter, ctypes.byref(description)) == 0 and not description.flags & 2:
                    adapters.append({
                        'device': f'dml{index}', 'name': description.name,
                        'dedicated_memory': description.dedicated_video_memory,
                        'vendor_id': description.vendor_id, 'device_id': description.device_id,
                        'subsystem_id': description.subsystem_id, 'revision': description.revision,
                    })
            finally:
                _com_method(adapter, 2, ctypes.c_ulong)(adapter)
            index += 1
    finally:
        _com_method(factory, 2, ctypes.c_ulong)(factory)
    return adapters


def settings_path():
    override = os.environ.get('ASTRORESTORE_DEVICE_SETTINGS')
    if override:
        return Path(override)
    directory = Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData/Local'))
    return directory / 'AstroRestore' / 'compute-device.json'


def saved_device(adapters):
    try:
        settings = json.loads(settings_path().read_text(encoding='utf-8'))
        if settings['adapters'] == adapters:
            for item in [*adapters, CPU]:
                if item['device'] == settings['device']:
                    return item
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def automatic_device(adapters):
    preferred = saved_device(adapters)
    if preferred is not None:
        return preferred
    return max(adapters, key=lambda adapter: adapter['dedicated_memory'], default=CPU)


def save_device(adapters, device):
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump({'adapters': adapters, 'device': device}, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
