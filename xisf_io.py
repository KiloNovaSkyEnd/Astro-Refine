"""Single-image monolithic XISF input and output."""

import base64
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass
import hashlib
from pathlib import Path
import shutil
import struct
from tempfile import TemporaryFile
import xml.etree.ElementTree as ET
import zlib

import lz4.block
import numpy as np
import zstandard


NS = '{http://www.pixinsight.com/xisf}'
HEADER = struct.Struct('<8sII')
SIGNATURE = b'XISF0100'
SAMPLE_TYPES = {'UInt8': 'u1', 'UInt16': 'u2', 'UInt32': 'u4', 'Float32': 'f4', 'Float64': 'f8'}
PIXEL_COMPRESSION = ('none', 'zlib', 'zlib+sh', 'lz4', 'lz4+sh', 'lz4hc', 'lz4hc+sh')
COMPRESSION_BLOCK_BYTES = 16 * 1024 * 1024
ET.register_namespace('', NS[1:-1])


@dataclass
class XisfMetadata:
    source: Path
    root: ET.Element
    header_end: int


def _attachment(location, header_end, file_size):
    _, offset, length = location.split(':')
    offset, length = int(offset), int(length)
    if offset < header_end or length < 0 or offset + length > file_size:
        raise ValueError('XISF attachment is outside the data region.')
    return offset, length


def _uncompress(block, codec, expected):
    if codec == 'zlib':
        decoder = zlib.decompressobj()
        result = decoder.decompress(block, expected + 1)
        if not decoder.eof or decoder.unused_data:
            raise ValueError('Invalid XISF zlib block.')
    elif codec in ('lz4', 'lz4hc'):
        result = lz4.block.decompress(block, uncompressed_size=expected)
    elif codec == 'zstd':
        with zstandard.ZstdDecompressor().stream_reader(block) as decoder:
            result = decoder.read(expected + 1)
    else:
        raise ValueError(f'Unsupported XISF compression codec: {codec}.')
    if len(result) != expected:
        raise ValueError('Incorrect XISF decompressed size.')
    return result


def _pixel_bytes(stream, element, expected, header_end, file_size):
    location = element.get('location', '')
    if location.startswith('attachment:'):
        offset, length = _attachment(location, header_end, file_size)
        if 'compression' not in element.attrib and length != expected:
            raise ValueError('XISF attachment size disagrees with the image geometry.')
        stream.seek(offset)
        block = stream.read(length)
    else:
        data = element.find(NS + 'Data') if location == 'embedded' else element
        encoding = data.get('encoding', 'base64') if location == 'embedded' and data is not None else location.removeprefix('inline:')
        if data is None or encoding not in ('base64', 'hex'):
            raise ValueError(f'Unsupported XISF data location: {location}.')
        text = ''.join((data.text or '').split())
        block = base64.b64decode(text, validate=True) if encoding == 'base64' else bytes.fromhex(text)
        element = data
    if checksum := element.get('checksum'):
        algorithm, digest = checksum.split(':')
        if hashlib.new(algorithm.replace('sha3-', 'sha3_'), block).hexdigest() != digest.lower():
            raise ValueError('XISF pixel checksum mismatch.')
    if compression := element.get('compression'):
        codec, size, *shuffle = compression.split(':')
        if int(size) != expected:
            raise ValueError('XISF compression size disagrees with the image geometry.')
        subblocks = element.get('subblocks')
        if subblocks:
            sizes = [tuple(map(int, item.split(','))) for item in subblocks.split(':')]
            if (any(c <= 0 or u <= 0 for c, u in sizes)
                    or sum(c for c, _ in sizes) != len(block) or sum(u for _, u in sizes) != expected):
                raise ValueError('Invalid XISF compression subblock sizes.')
        else:
            sizes = [(len(block), expected)]
        codec, _, shuffled = codec.partition('+')
        offset = 0
        decoded = []
        for compressed, uncompressed in sizes:
            chunk = block[offset:offset + compressed]
            offset += compressed
            # PixInsight stores incompressible subblocks verbatim with c == u.
            decoded.append(chunk if subblocks and compressed == uncompressed else _uncompress(chunk, codec, uncompressed))
        block = b''.join(decoded)
        if shuffled == 'sh' and len(shuffle) == 1:
            item_size = int(shuffle[0])
            if not 1 <= item_size <= expected:
                raise ValueError('Invalid XISF byte shuffle item size.')
            aligned = (expected // item_size) * item_size
            block = (np.frombuffer(block, dtype='u1', count=aligned).reshape(item_size, -1)
                     .T.copy().tobytes() + block[aligned:])
        elif shuffled or shuffle:
            raise ValueError('Invalid XISF compression syntax.')
    if len(block) != expected:
        raise ValueError('XISF pixel data is incomplete.')
    return block


def _read_header(stream, size):
    signature, length, _ = HEADER.unpack(stream.read(HEADER.size))
    header_end = HEADER.size + length
    if signature != SIGNATURE or length > 64 * 1024 * 1024 or header_end > size:
        raise ValueError('Invalid monolithic XISF header.')
    root = ET.fromstring(stream.read(length))
    if root.tag != NS + 'xisf' or root.get('version') != '1.0' or len(root.findall(NS + 'Image')) != 1:
        raise ValueError('Expected one image in an XISF 1.0 unit.')
    return root, header_end


def read_xisf_metadata(path):
    with path.open('rb') as stream:
        root, header_end = _read_header(stream, path.stat().st_size)
    return XisfMetadata(path, root, header_end)


def read_xisf(path):
    with path.open('rb') as stream:
        size = path.stat().st_size
        root, header_end = _read_header(stream, size)
        element = root.find(NS + 'Image')
        width, height, channels = map(int, element.get('geometry', '').split(':'))
        color = element.get('colorSpace', 'Gray')
        if min(width, height) < 1 or (color, channels) not in (('Gray', 1), ('RGB', 3)):
            raise ValueError('Expected a grayscale or RGB XISF image.')
        sample = SAMPLE_TYPES.get(element.get('sampleFormat'))
        order = element.get('byteOrder', 'little')
        if element.get('location') == 'embedded':
            data = element.find(NS + 'Data')
            if data is not None:
                order = data.get('byteOrder', order)
        storage = element.get('pixelStorage', 'Planar')
        if sample is None or order not in ('little', 'big') or storage not in ('Planar', 'Normal'):
            raise ValueError('Unsupported XISF sample format, byte order, or pixel storage.')
        dtype = np.dtype(('<' if order == 'little' else '>') + sample)
        block = _pixel_bytes(stream, element, width * height * channels * dtype.itemsize, header_end, size)
    values = np.frombuffer(block, dtype=dtype)
    if storage == 'Planar':
        pixels = np.moveaxis(values.reshape(channels, height, width), 0, -1)
    else:
        pixels = values.reshape(height, width, channels)
    if dtype.kind == 'u':
        pixels = pixels.astype(np.float64) * (1 / np.iinfo(dtype).max)
    if not np.isfinite(pixels).all():
        raise ValueError('Input contains non-finite values.')
    return pixels, XisfMetadata(path, root, header_end)


def _input_compression(image):
    block = image.find(NS + 'Data') if image.get('location') == 'embedded' else image
    codec = block.get('compression', '').partition(':')[0] if block is not None else ''
    return codec if codec in PIXEL_COMPRESSION else 'none'


def _compression_chunks(data, shuffled):
    limit = COMPRESSION_BLOCK_BYTES
    raw = memoryview(data).cast('B')
    if not shuffled or data.itemsize == 1:
        for offset in range(0, len(raw), limit):
            yield raw[offset:offset + limit]
        return
    lanes = data.view('u1').reshape(-1, data.itemsize).T
    lane_size = lanes.shape[1]
    # Slice the globally shuffled stream without materializing it in full.
    for start in range(0, data.nbytes, limit):
        end = min(start + limit, data.nbytes)
        first, last = start // lane_size, (end - 1) // lane_size
        yield b''.join(lanes[i, max(0, start - i * lane_size):end - i * lane_size].tobytes()
                       for i in range(first, last + 1))


def _compress_pixels(stream, data, option):
    codec, _, shuffle = option.partition('+')
    sizes = []
    for chunk in _compression_chunks(data, bool(shuffle)):
        if codec == 'zlib':
            encoded = zlib.compress(chunk)
        else:
            mode = 'high_compression' if codec == 'lz4hc' else 'default'
            encoded = lz4.block.compress(chunk, mode=mode, store_size=False)
        # The compatible XISF reader does not accept raw subblocks inside a compressed image.
        if len(encoded) >= len(chunk):
            return {}, data.nbytes
        stream.write(encoded)
        sizes.append(f'{len(encoded)},{len(chunk)}')
    length = stream.tell()
    attributes = {'compression': f'{option}:{data.nbytes}' + (f':{data.itemsize}' if shuffle else '')}
    if len(sizes) > 1:
        attributes['subblocks'] = ':'.join(sizes)
    stream.seek(0)
    return attributes, length


def write_xisf(path, pixels, metadata=None, *, compression=None):
    height, width, channels = pixels.shape
    if isinstance(metadata, XisfMetadata):
        root = deepcopy(metadata.root)
        image = root.find(NS + 'Image')
        if compression is None:
            compression = _input_compression(image)
        for child in list(image):
            if child.tag in (NS + 'Data', NS + 'Thumbnail'):
                image.remove(child)
    else:
        root = ET.Element(NS + 'xisf', version='1.0')
        image = ET.SubElement(root, NS + 'Image')
    for child in list(root):
        if child.tag == '{http://www.w3.org/2000/09/xmldsig#}Signature':
            root.remove(child)
    for prop in root.findall(f'{NS}Metadata/{NS}Property'):
        if prop.get('id') == 'XISF:BlockAlignmentSize':
            prop.set('value', '4096')
    for attribute in ('compression', 'subblocks', 'checksum', 'byteOrder', 'pixelStorage'):
        image.attrib.pop(attribute, None)
    samples = {np.dtype(code): name for name, code in SAMPLE_TYPES.items()}
    dtype = pixels.dtype.newbyteorder('=')
    if dtype not in samples:
        raise ValueError(f'Unsupported XISF output sample type: {pixels.dtype}.')
    image.attrib.update(geometry=f'{width}:{height}:{channels}', colorSpace='Gray' if channels == 1 else 'RGB',
                        sampleFormat=samples[dtype], location='')
    if dtype.kind == 'u':
        image.attrib.pop('bounds', None)
    else:
        image.set('bounds', '0:1')
    attachments = []
    for element in root.iter():
        location = element.get('location', '')
        if location.startswith('attachment:'):
            offset, length = _attachment(location, metadata.header_end, metadata.source.stat().st_size)
            attachments.append((element, offset, length))
    data = np.ascontiguousarray(np.moveaxis(pixels, -1, 0), dtype=dtype.newbyteorder('<'))
    with ExitStack() as stack:
        payload, length = None, data.nbytes
        if compression not in (None, 'none'):
            if compression not in PIXEL_COMPRESSION:
                raise ValueError(f'Unsupported XISF output compression: {compression}.')
            candidate = stack.enter_context(TemporaryFile(dir=path.parent))
            attributes, length = _compress_pixels(candidate, data, compression)
            if attributes:
                image.attrib.update(attributes)
                payload = candidate
        _update_codec_metadata(root)
        _write_container(path, root, image, data, payload, length, metadata, attachments)


def _update_codec_metadata(root):
    metadata = root.find(NS + 'Metadata')
    if metadata is None:
        return
    codecs = sorted({element.get('compression').partition(':')[0]
                     for element in root.iter() if 'compression' in element.attrib})
    for prop in metadata.findall(NS + 'Property'):
        if prop.get('id') == 'XISF:CompressionCodecs' and 'location' not in prop.attrib:
            if codecs:
                prop.attrib.pop('value', None)
                prop.text = ','.join(codecs)
            else:
                metadata.remove(prop)


def _write_container(path, root, image, data, payload, length, metadata, attachments):
    data_offset = 4096
    while True:
        image.set('location', f'attachment:{data_offset}:{length}')
        position = ((data_offset + length + 4095) // 4096) * 4096
        for element, _, attachment_length in attachments:
            element.set('location', f'attachment:{position}:{attachment_length}')
            position = ((position + attachment_length + 4095) // 4096) * 4096
        header = ET.tostring(root, encoding='utf-8', xml_declaration=True)
        if HEADER.size + len(header) <= data_offset:
            break
        data_offset = ((HEADER.size + len(header) + 4095) // 4096) * 4096
    with path.open('wb') as stream:
        stream.write(HEADER.pack(SIGNATURE, len(header), 0))
        stream.write(header)
        stream.write(bytes(data_offset - stream.tell()))
        if payload is None:
            data.tofile(stream)
        else:
            shutil.copyfileobj(payload, stream, length=1024 * 1024)
        if attachments:
            with metadata.source.open('rb') as source:
                for _, offset, length in attachments:
                    stream.write(bytes(-stream.tell() % 4096))
                    source.seek(offset)
                    while length:
                        block = source.read(min(length, 1024 * 1024))
                        if not block:
                            raise ValueError('XISF metadata attachment is incomplete.')
                        stream.write(block)
                        length -= len(block)
