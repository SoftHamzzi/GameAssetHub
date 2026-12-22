"""Rebuildable local thumbnails; no Blender process or Python dependencies."""

import gzip
from hashlib import blake2b
from pathlib import Path
import re
import stat
import struct
import tempfile
from threading import RLock
import zlib

MAX_THUMB = 512 * 1024
MAX_PREVIEW_GLB = 64 * 1024 * 1024
MAX_EDGE = 1024
PNG = b'\x89PNG\r\n\x1a\n'
GLB = b'glTF'
CACHE_NAME = re.compile(r'[0-9a-f]{40}\.png\Z')
CACHE_GLB_NAME = re.compile(r'[0-9a-f]{40}\.glb\Z')
BLEND_THUMB_RENDERER = 1


def thumb_key(ref, size, mtime_ns, ctime_ns=0):
    recipe = f'blend-{BLEND_THUMB_RENDERER}:{ctime_ns}\0' if ref.lower().endswith('.blend') else 'model-missing-texture-v2\0'
    return blake2b(f'{recipe}{ref}\0{size}\0{mtime_ns}'.encode('utf-8', 'surrogatepass'), digest_size=20).hexdigest() + '.png'


def glb_key(ref, size, mtime_ns):
    return blake2b(f'{ref}\0{size}\0{mtime_ns}'.encode('utf-8', 'surrogatepass'), digest_size=20).hexdigest() + '.glb'


def png_chunk(kind, data):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(data, zlib.crc32(kind)))


def preview_png(width, height, pixels):
    # Respect the disk cap even for noisy, unusually large embedded previews.
    step = 1
    view = memoryview(pixels)
    while True:
        w, h = (width + step - 1) // step, (height + step - 1) // step
        stride = width * 4
        compressor = zlib.compressobj(3)
        blocks = []
        for y in range(height - 1, -1, -step):
            row = view[y * stride:(y + 1) * stride]
            if step != 1:
                reduced = bytearray(w * 4)
                for channel in range(4):
                    reduced[channel::4] = row[channel::step * 4]
                row = reduced
            blocks.append(compressor.compress(b'\0' + row))
        blocks.append(compressor.flush())
        data = b''.join(blocks)
        if len(data) + 57 <= MAX_THUMB:
            return (PNG + png_chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0)) +
                    png_chunk(b'IDAT', data) + png_chunk(b'IEND', b''))
        step *= 2


def extract_blend_preview(source):
    """Read only the bounded prefix containing Blender's TEST block (pre-5 and 5.x)."""
    try:
        if source.read(2) == b'\x1f\x8b':
            source.seek(0)
            with gzip.GzipFile(fileobj=source) as stream:
                return read_preview(stream)
        source.seek(0)
        return read_preview(source)
    except (gzip.BadGzipFile, EOFError, ValueError, zlib.error):
        return None


def read_preview(stream):
    header = stream.read(12)
    if not header.startswith(b'BLENDER') or len(header) != 12:
        return None
    if header[7:] == b'17-01':
        tail = stream.read(5)
        if len(tail) != 5 or tail[:1] != b'v' or not tail[1:].isdigit():
            return None
        # LargeBHead8: code, SDNA index, old pointer, byte length, count.
        block = struct.Struct('<4s12xQ8x')
    elif header[7:8] in (b'_', b'-') and header[8:9] in (b'v', b'V') and header[9:].isdigit():
        endian = '<' if header[8:9] == b'v' else '>'
        block = struct.Struct(endian + ('4sI16x' if header[7:8] == b'-' else '4sI12x'))
    else:
        return None
    # TEST lives near the start. Don't decompress an entire preview-less scene to find out.
    remaining = 32 * 1024**2
    for _ in range(4096):
        raw = stream.read(block.size)
        if len(raw) != block.size:
            return None
        code, length = block.unpack(raw)
        remaining -= block.size + length
        if code == b'ENDB' or remaining < 0:
            return None
        if code == b'TEST':
            dimensions = stream.read(8) if length >= 8 else b''
            if len(dimensions) != 8:
                return None
            w, h = struct.unpack('<II', dimensions)
            if not (1 <= w <= MAX_EDGE and 1 <= h <= MAX_EDGE and length == 8 + 4 * w * h):
                return None
            pixels = stream.read(length - 8)
            return preview_png(w, h, pixels) if len(pixels) == length - 8 else None
        stream.seek(length, 1)
    return None


def regular(info):
    return (stat.S_ISREG(info.st_mode) and
            not getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


class ThumbnailLocationError(PermissionError):
    pass


class ThumbnailCache:
    def __init__(self, cache_dir):
        self.root = cache_dir
        self.lock = RLock()

    def directory(self):
        if self.root.resolve() != self.root:
            raise ThumbnailLocationError('Thumbnail cache may not use links or junctions')
        for folder in (self.root, *list(self.root.parents)[:3]):
            if folder.exists() and getattr(folder.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ThumbnailLocationError('Thumbnail cache may not use reparse points')
        return self.root

    def keys(self):
        with self.lock:
            try:
                return {p.name for p in self.directory().iterdir() if CACHE_NAME.fullmatch(p.name) and regular(p.lstat())}
            except FileNotFoundError:
                return set()

    def get_thumb(self, key):
        if not CACHE_NAME.fullmatch(key):
            raise ValueError('Invalid thumbnail key')
        with self.lock:
            path = self.directory() / key
            try:
                info = path.lstat()
                if not regular(info) or not 0 < info.st_size <= MAX_THUMB:
                    return None
                with path.open('rb') as source:
                    data = source.read(MAX_THUMB + 1)
                return data if data.startswith(PNG) and len(data) <= MAX_THUMB else None
            except FileNotFoundError:
                return None

    def put_thumb(self, key, data, valid_png):
        if not CACHE_NAME.fullmatch(key):
            raise ValueError('Invalid thumbnail key')
        if (not 33 <= len(data) <= MAX_THUMB or data[:8] != PNG or
                not all(1 <= n <= MAX_EDGE for n in struct.unpack_from('>II', data, 16)) or not valid_png(data)):
            return False
        with self.lock:
            root = self.directory()
            root.mkdir(parents=True, exist_ok=True)
            path = root / key
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(dir=root, prefix='.thumb-', delete=False) as handle:
                    temporary = Path(handle.name)
                    handle.write(data)
                temporary.replace(path)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
        return True

    def clear_thumbs(self):
        # Flat directory of tool-owned PNG/GLB previews only; no recursive deletes or cleanup outside it.
        with self.lock:
            root = self.directory()
            keys = self.keys()
            for key in keys:
                (root / key).unlink(missing_ok=True)
            glb_count = 0
            try:
                for entry in root.iterdir():
                    if CACHE_GLB_NAME.fullmatch(entry.name) and regular(entry.lstat()):
                        entry.unlink(missing_ok=True)
                        glb_count += 1
            except FileNotFoundError:
                pass
            return len(keys) + glb_count

    def get_glb_path(self, key):
        if not CACHE_GLB_NAME.fullmatch(key):
            raise ValueError('Invalid preview key')
        with self.lock:
            path = self.directory() / key
            try:
                info = path.lstat()
                if not regular(info) or not 12 <= info.st_size <= MAX_PREVIEW_GLB:
                    return None
                with path.open('rb') as source:
                    if source.read(4) != GLB:
                        return None
                return path
            except FileNotFoundError:
                return None

    def commit_glb(self, key, temp_path):
        if not CACHE_GLB_NAME.fullmatch(key):
            raise ValueError('Invalid preview key')
        info = temp_path.lstat()
        if not regular(info) or not 12 <= info.st_size <= MAX_PREVIEW_GLB:
            return None
        with temp_path.open('rb') as source:
            if source.read(4) != GLB:
                return None
        with self.lock:
            root = self.directory()
            root.mkdir(parents=True, exist_ok=True)
            target = root / key
            temp_path.replace(target)
            return target
