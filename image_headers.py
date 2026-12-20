"""Bounded source metadata from PNG IHDR and JPEG SOF / EXIF IFD0."""

import os
import struct
import zlib

PNG_COLORS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
JPEG_FRAMES = frozenset(range(0xc0, 0xd0)) - {0xc4, 0xc8, 0xcc}


def exif_orientation(tiff):
    if len(tiff) < 8 or tiff[:2] not in (b'II', b'MM'):
        return None
    order = '<' if tiff[:2] == b'II' else '>'
    magic, offset = struct.unpack_from(order + 'HI', tiff, 2)
    if magic != 42 or not 8 <= offset <= len(tiff) - 2:
        return None
    count = struct.unpack_from(order + 'H', tiff, offset)[0]
    start = offset + 2
    if start + count * 12 + 4 > len(tiff):
        return None
    for entry in range(start, start + count * 12, 12):
        if struct.unpack_from(order + 'HHI', tiff, entry) == (0x0112, 3, 1):
            value = struct.unpack_from(order + 'H', tiff, entry + 8)[0]
            return value if 1 <= value <= 8 else None
    return None


def image_header(handle, suffix):
    if suffix == '.png':
        header = handle.read(33)
        if len(header) != 33 or header[:16] != b'\x89PNG\r\n\x1a\n\0\0\0\rIHDR':
            return None
        width, height, depth, color, compression, filtering, interlace, crc = struct.unpack_from('>IIBBBBBI', header, 16)
        if (0 < width < 2**31 and 0 < height < 2**31 and depth in PNG_COLORS.get(color, ()) and
                compression == filtering == 0 and interlace in (0, 1) and crc == zlib.crc32(header[12:29])):
            return dict(format='PNG', width=width, height=height, bit_depth=depth, color_type=color)
    elif suffix in ('.jpg', '.jpeg') and handle.read(2) == b'\xff\xd8':
        frame = orientation = None
        size = os.fstat(handle.fileno()).st_size
        # JPEG metadata resides before the first compressed scan. Never read image data.
        for _ in range(512):
            if handle.read(1) != b'\xff':
                break
            marker = handle.read(1)
            for _ in range(32):
                if marker != b'\xff':
                    break
                marker = handle.read(1)
            if not marker or marker[0] in (0x00, 0xd8, 0xd9, 0xda, 0xff):
                break
            if marker[0] == 0x01 or 0xd0 <= marker[0] <= 0xd7:
                continue
            raw = handle.read(2)
            if len(raw) != 2:
                break
            length = int.from_bytes(raw, 'big') - 2
            end = handle.tell() + length
            if length < 0 or end > size:
                break
            if marker[0] in JPEG_FRAMES and length >= 6 and frame is None:
                head = handle.read(6)
                if len(head) != 6:
                    break
                bits, height, width, components = struct.unpack('>BHHB', head)
                if bits and width and height and components and length == 6 + 3 * components:
                    frame = dict(format='JPEG', width=width, height=height, bit_depth=bits, components=components)
            elif marker[0] == 0xe1 and orientation is None and length >= 14 and handle.read(6) == b'Exif\0\0':
                orientation = exif_orientation(handle.read(length - 6))
            if frame and orientation is not None:
                break
            handle.seek(end)
        if frame and orientation is not None:
            frame['orientation'] = orientation
        return frame
    return None
