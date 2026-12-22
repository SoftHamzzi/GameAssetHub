"""GameAssetHub: browse and review local asset files with Python 3.11+."""

import argparse
import codecs
from contextlib import contextmanager
from datetime import datetime, timezone
import errno
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import mimetypes
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
from threading import Lock, RLock, Thread
from urllib.parse import parse_qs, quote, unquote, urlsplit
import zlib

from ai_bridge import AIBridge, ATTACHMENT_LABELS, STATUS_LABELS, build_prompt, choice_lines
from batch_tools import FileTools, Organization, checked_location, checked_path, open_record
from catalog import (AUDIO, BROWSER_MEDIA, FILES, IMAGES, INGEST, MODELS, VIDEO_TYPES,
                     LEGACY_LIBRARIES, Catalog, FolderBrowser, HubError, Paths, catalog_signature, directory_tree, is_text, read_json,
                     relative_parts, visible_ref)
from hub_config import cli_overrides, mcp_snippets
from hub_update import UPDATE_EXIT, UpdateError, UpdateState, UpdateWorker, supervise, version, write_object
from image_headers import PNG_COLORS, image_header
from review_rounds import (ANSWERED_STATUSES, DELIVERABLE, answer_time, answered_after_request, attachment_snapshots,
                           last_sent, public_review, public_sent, request_files, request_focus, round_state, sent_snapshot)
from thumbnails import (MAX_THUMB, ThumbnailCache, ThumbnailLocationError, extract_blend_preview,
                        glb_key, thumb_key)

HOME = Path(__file__).resolve().parent
STATUSES = STATUS_LABELS.keys()
PENDING_STATUSES = frozenset(('changes', 'hold'))
REVIEW_FILE = '.asset_hub_reviews.json'
TASTE_LOG = 'taste_log.jsonl'
CHOICE_FIELDS = ('picked', 'other', 'reason', 'option_notes', 'other_checked', 'used_precheck')
IMAGE_REF = re.compile(r'(?<![\w#])#([0-9]+)\b')
REQUEST_CHOICE_FIELDS = ('question', 'options', 'recommended')
REQUEST_FILE_FIELDS = ('file', 'files')
MAX_REQUEST_FILES = 32
MAX_CAPTION = 240
OPTION_KEY = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,15}')
ATTACHMENT_EXT = {'image/png': '.png', 'image/jpeg': '.jpg', 'image/webp': '.webp'}
OVERWRITE_TYPES = {**{ext: mime for mime, ext in ATTACHMENT_EXT.items()}, '.jpeg': 'image/jpeg'}
STATIC = {'/': 'index.html', '/style.css': 'style.css', '/app.js': 'app.js',
          '/viewer.js': 'viewer.js', '/viewer-controls.js': 'viewer-controls.js', '/model-assets.js': 'model-assets.js',
          '/fbx-animation.js': 'fbx-animation.js',
          '/review-media.js': 'review-media.js', '/image-studio.js': 'image-studio.js', '/image-inspect.js': 'image-inspect.js',
          '/media-text.js': 'media-text.js', '/actions-menu.js': 'actions-menu.js', '/catalog-query.js': 'catalog-query.js',
          '/batch-tools.js': 'batch-tools.js', '/download.js': 'download.js', '/studio-browser.js': 'studio-browser.js',
          '/review-round.js': 'review-round.js',
          '/studio-stage.js': 'studio-stage.js', '/studio-inspector.js': 'studio-inspector.js',
          '/thumb-renderer.js': 'thumb-renderer.js', '/image-crop.js': 'image-crop.js',
          '/review-attachments.js': 'review-attachments.js', '/ai-delivery.js': 'ai-delivery.js',
          '/review-inbox.js': 'review-inbox.js', '/updates.js': 'updates.js'}
TYPES = {'.js': 'text/javascript; charset=utf-8', '.wav': 'audio/wav', '.ogg': 'audio/ogg', '.mp3': 'audio/mpeg',
         '.flac': 'audio/flac', '.glb': 'model/gltf-binary', '.gltf': 'model/gltf+json',
         '.obj': 'text/plain', '.mtl': 'text/plain', '.fbx': 'application/octet-stream', '.tga': 'image/x-tga',
         '.hdr': 'application/octet-stream', **VIDEO_TYPES, **OVERWRITE_TYPES}
CSP = ("default-src 'self'; script-src 'self' https://esm.sh; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' blob: data:; media-src 'self' blob:; connect-src 'self' https://esm.sh data: blob:; "
       "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
CHUNK = 256 * 1024
MAX_UPLOAD = 2 * 1024**3
MAX_IMAGE = 40 * 1024**2
MAX_TEXT = 256 * 1024
RESERVED = re.compile(r'(?i)(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[0-9¹²³]|LPT[0-9¹²³])')
TARGETS = {'root': '', 'concept': 'Concept', 'work': 'Work', 'render': 'Renders', 'export': 'Export', 'audio': 'Import'}
TAILSCALE_NET = ipaddress.ip_network('100.64.0.0/10')
LOCAL_HOSTNAMES = frozenset(filter(None, ('127.0.0.1', 'localhost', socket.gethostname().lower())))


def _allowed_host(host_header, port):
    if not host_header:
        return False
    if ':' in host_header:
        host, _, port_str = host_header.rpartition(':')
        ts_https_proxy = host.lower().endswith('.ts.net') and port_str in ('443', '8443')
        if port_str != str(port) and not ts_https_proxy:
            return False
    else:
        host = host_header
        if host.lower() not in LOCAL_HOSTNAMES and not (host.lower().endswith('.ts.net') and len(host) > len('.ts.net')):
            return False
    host_lower = host.lower()
    if host_lower in LOCAL_HOSTNAMES:
        return True
    if host_lower.endswith('.ts.net') and len(host_lower) > len('.ts.net') and re.fullmatch(r'[a-z0-9.-]+', host_lower):
        return True
    try:
        addr = ipaddress.ip_address(host.strip('[]'))
    except ValueError:
        return False
    return addr.is_loopback or addr.is_private or addr in TAILSCALE_NET


def safe_name(name):
    if (not isinstance(name, str) or not name or '/' in name or '\\' in name or ':' in name or
            name in ('.', '..') or any(ord(c) < 32 for c in name)):
        raise HubError(403, '업로드 이름에 경로를 넣을 수 없습니다.')
    name = re.sub(r'[^\w .()\[\]-]', '_', name).strip(' .')
    stem, ext = os.path.splitext(name)
    stem = stem[:100].rstrip(' .')
    if not stem or len(ext) > 12:
        raise HubError(400, '파일 이름을 확인하세요.')
    if RESERVED.fullmatch(stem.split('.', 1)[0]):
        stem = '_' + stem
    return stem + ext


def blender_executable():
    if configured := os.environ.get('BLENDER_EXE'):
        candidate = Path(configured)
        if candidate.is_file():
            return candidate
    if os.name != 'nt':
        if file := shutil.which('blender'):
            return Path(file)
        raise HubError(404, 'Blender를 찾을 수 없습니다. BLENDER_EXE 또는 PATH를 확인하세요.')
    base = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Blender Foundation'
    candidates = []
    for folder in base.glob('Blender *'):
        match = re.fullmatch(r'Blender ([45](?:\.\d+)+)', folder.name)
        if match and (folder / 'blender.exe').is_file():
            candidates.append((tuple(map(int, match[1].split('.'))), folder / 'blender.exe'))
    if candidates:
        return max(candidates)[1]
    steam_roots = [
        Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'Steam',
        Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Steam',
    ]
    for steam_root in steam_roots:
        exe = steam_root / 'steamapps' / 'common' / 'Blender' / 'blender.exe'
        if exe.is_file():
            return exe
        vdf = steam_root / 'steamapps' / 'libraryfolders.vdf'
        if vdf.is_file():
            for raw in re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(encoding='utf-8', errors='ignore')):
                lib_exe = Path(raw.replace('\\\\', '\\')) / 'steamapps' / 'common' / 'Blender' / 'blender.exe'
                if lib_exe.is_file():
                    return lib_exe
    if file := shutil.which('blender.exe'):
        return Path(file)
    raise HubError(404, 'Blender를 찾을 수 없습니다. 공식/Steam 설치 폴더, BLENDER_EXE 또는 PATH를 확인하세요.')


def valid_png(data):
    if data[:8] != b'\x89PNG\r\n\x1a\n':
        return False
    view = memoryview(data)
    offset = 8
    decoded = 0
    expected = 0
    stream = zlib.decompressobj()
    while offset + 12 <= len(data):
        size, kind = struct.unpack_from('>I4s', data, offset)
        end = offset + 8 + size
        if end + 4 > len(data) or zlib.crc32(view[offset+4:end]) != struct.unpack_from('>I', data, end)[0]:
            return False
        if offset == 8:
            if kind != b'IHDR' or size != 13:
                return False
            w, h, depth, color, compression, filtering, interlace = struct.unpack_from('>IIBBBBB', data, offset + 8)
            if not (0 < w < 2**31 and 0 < h < 2**31 and depth in PNG_COLORS.get(color, ()) and
                    compression == filtering == 0 and interlace in (0, 1)):
                return False
            bits = depth * {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color]
            passes = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
                      (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)) if interlace else ((0, 0, 1, 1),)
            for x, y, dx, dy in passes:
                if x < w and y < h:
                    columns, rows = (w - x + dx - 1) // dx, (h - y + dy - 1) // dy
                    expected += rows * (1 + (columns * bits + 7) // 8)
            # Bound decoding work even for a highly compressed upload.
            if expected > 512 * 1024**2:
                return False
        elif kind == b'IDAT':
            # Limit input and output per call so unconsumed_tail never copies a large payload.
            for start in range(offset + 8, end, CHUNK):
                block = view[start:min(start + CHUNK, end)]
                try:
                    while block:
                        decoded += len(stream.decompress(block, min(CHUNK, expected - decoded + 1)))
                        if decoded > expected or stream.unused_data:
                            return False
                        block = stream.unconsumed_tail
                except zlib.error:
                    return False
        elif kind == b'IEND':
            return stream.eof and decoded == expected and size == 0 and end + 4 == len(data)
        offset = end + 4
    return False


def valid_jpeg(data):
    if not data.startswith(b'\xff\xd8\xff') or not data.endswith(b'\xff\xd9'):
        return False
    offset = 2
    frame = False
    while offset + 4 < len(data) and data[offset] == 0xff:
        while offset < len(data) and data[offset] == 0xff:
            offset += 1
        if offset + 3 >= len(data):
            return False
        marker = data[offset]
        size = struct.unpack_from('>H', data, offset + 1)[0]
        end = offset + 1 + size
        if size < 2 or end >= len(data) - 2:
            return False
        if marker in (0xc0, 0xc1, 0xc2):
            frame = size >= 11 and all(struct.unpack_from('>HH', data, offset + 4))
        if marker == 0xda:
            return frame and size >= 8
        offset = end
    return False


def valid_webp(data):
    if (len(data) < 20 or data[:4] != b'RIFF' or data[8:12] != b'WEBP' or
            struct.unpack_from('<I', data, 4)[0] != len(data) - 8):
        return False
    offset = 12
    image_data = False
    while offset + 8 <= len(data):
        kind, size = struct.unpack_from('<4sI', data, offset)
        start = offset + 8
        offset = start + size + (size & 1)
        if offset > len(data):
            return False
        if kind == b'VP8 ' and size > 10 and data[start+3:start+6] == b'\x9d\x01\x2a':
            image_data = True
        elif kind == b'VP8L' and size > 5 and data[start] == 0x2f:
            image_data = True
    return image_data and offset == len(data)


IMAGE_VALIDATORS = {'image/png': valid_png, 'image/jpeg': valid_jpeg, 'image/webp': valid_webp}


def image_upload(body, length, content_type):
    data = body.read(length)
    if len(data) != length or not IMAGE_VALIDATORS[content_type](data):
        raise HubError(400, '올바른 이미지 파일을 전송하세요.')
    return data


@contextmanager
def staged_image(folder, data):
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=folder, prefix='.image-', suffix='.tmp', delete=False) as output:
            temp = Path(output.name)
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        yield temp
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def numbered_file(temp, folder, names):
    for name in names:
        candidate = folder / name
        try:
            # Unlike POSIX rename, Windows rename is atomic and refuses an existing destination.
            if os.name == 'nt':
                temp.rename(candidate)
            else:
                os.link(temp, candidate)
        except FileExistsError:
            continue
        return candidate
    raise HubError(409, '같은 이름의 파일이 너무 많습니다.')


def text_preview(path):
    with path.open('rb') as handle:
        data = handle.read(MAX_TEXT + 1)
        size = os.fstat(handle.fileno()).st_size
    truncated = len(data) > MAX_TEXT
    bom, encoding, label = next(((bom, encoding, label) for bom, encoding, label in (
        (codecs.BOM_UTF8, 'utf-8', 'UTF-8 BOM'),
        (codecs.BOM_UTF16_LE, 'utf-16-le', 'UTF-16 LE BOM'),
        (codecs.BOM_UTF16_BE, 'utf-16-be', 'UTF-16 BE BOM'),
    ) if data.startswith(bom)), (b'', 'utf-8', 'UTF-8'))
    try:
        text = codecs.getincrementaldecoder(encoding)().decode(data[len(bom):MAX_TEXT], final=not truncated)
    except UnicodeDecodeError as exc:
        raise HubError(415, 'UTF-8 또는 BOM이 있는 UTF-16 문서만 볼 수 있습니다. 폴더에서 원본을 확인하세요.') from exc
    if '\0' in text:
        raise HubError(415, '바이너리 문서는 볼 수 없습니다. 폴더에서 원본을 확인하세요.')
    return dict(text=text, encoding=label, truncated=truncated, size=size, limit=MAX_TEXT)


def pcm_wave_header(path):
    # Skip payloads, inspect only ordinary PCM RIFF, and bound adversarial chunk walks.
    with path.open('rb') as handle:
        head = handle.read(12)
        if len(head) != 12:
            return None
        riff, size, wave = struct.unpack('<4sI4s', head)
        limit = size + 8
        if riff != b'RIFF' or wave != b'WAVE' or not 12 <= limit <= os.fstat(handle.fileno()).st_size:
            return None
        fmt = None
        for _ in range(256):
            if handle.tell() + 8 > limit:
                break
            header = handle.read(8)
            if len(header) != 8:
                break
            kind, length = struct.unpack('<4sI', header)
            start = handle.tell()
            end = start + length + (length & 1)
            # Some writers omit the final padding byte for odd-sized PCM data.
            if start + length > limit:
                break
            if kind == b'fmt ' and length >= 16 and fmt is None:
                payload = handle.read(16)
                if len(payload) != 16:
                    break
                code, channels, rate, byte_rate, align, bits = struct.unpack('<HHIIHH', payload)
                if (code != 1 or not channels or not rate or bits not in (8, 16, 24, 32) or
                        align != channels * bits // 8 or byte_rate != rate * align):
                    return None
                fmt = dict(sample_rate=rate, bit_depth=bits, channels=channels)
            elif kind == b'data':
                if fmt is not None and length % align == 0:
                    return fmt
                return None
            handle.seek(end)
    return None


def valid_tag(tag):
    return isinstance(tag, str) and 0 < len(tag) <= 32 and bool(tag.strip())


def review_fields(record):
    return dict(status=record.get('status', 'unreviewed'), notes=record.get('notes', ''),
                tags=record.get('tags', []), starred=record.get('starred') is True)


def validate_request_files(entry, asset, resolve_ref):
    file, files = entry.get('file'), entry.get('files')
    if file is not None:
        if files is not None:
            raise HubError(400, 'file과 files 중 하나만 입력하세요.')
        files = [{'path': file, 'caption': ''}]
    if files is None:
        return []
    if not isinstance(files, list) or len(files) > MAX_REQUEST_FILES:
        raise HubError(400, f'검토 파일은 {MAX_REQUEST_FILES}개까지 입력하세요.')
    registered = {os.path.normcase(f['path']): f['path'] for f in asset.files}
    frames, seen = [], set()
    for item in files:
        if not isinstance(item, dict) or item.keys() != {'path', 'caption'}:
            raise HubError(400, '검토 파일마다 경로와 설명을 입력하세요.')
        path, caption = item['path'], item['caption']
        if not isinstance(path, str) or not path.strip() or len(path) > 4096:
            raise HubError(400, '검토 파일 경로를 확인하세요.')
        if not isinstance(caption, str) or len(caption) > MAX_CAPTION or caption and caption.splitlines() != [caption]:
            raise HubError(400, f'검토 파일 설명은 한 줄, {MAX_CAPTION}자까지 입력하세요.')
        if resolve_ref:
            key = resolve_ref(path)
        else:
            relative_parts(path)
            key = os.path.normcase(path)
        if not (canonical := registered.get(key)):
            raise HubError(400, f'검토 파일이 애셋 안에 없습니다: {path}')
        if canonical in seen:
            raise HubError(400, f'같은 검토 파일이 두 번 들어갔습니다: {path}')
        seen.add(canonical)
        frames.append(dict(path=canonical, caption=caption.strip()))
    return frames


def request_choice(data):
    fields = {key: data[key] for key in REQUEST_CHOICE_FIELDS if key in data}
    question = fields.get('question', '')
    if not isinstance(question, str) or len(question) > 2000:
        raise HubError(400, '검토 질문은 2,000자까지 입력하세요.')
    keys = set()
    if 'options' in fields:
        options = fields['options']
        if not isinstance(options, list) or not 2 <= len(options) <= 8:
            raise HubError(400, '선택지는 2~8개까지 입력하세요.')
        for option in options:
            if not isinstance(option, dict) or option.keys() != {'key', 'label'}:
                raise HubError(400, '선택지에 키와 이름을 입력하세요.')
            key, label = option['key'], option['label']
            if (not isinstance(key, str) or not OPTION_KEY.fullmatch(key) or key in keys or key == 'other' or
                    not isinstance(label, str) or not label.strip() or len(label) > 500):
                raise HubError(400, '선택지 키(영문, 숫자, _, -, 최대 16자)와 이름(최대 500자)을 확인하세요. 키는 중복될 수 없습니다.')
            keys.add(key)
    if 'recommended' in fields:
        recommended = recommended_keys(fields['recommended'])
        if (not isinstance(recommended, list) or len(recommended) > len(keys) or
                any(not isinstance(key, str) or key not in keys for key in recommended) or
                len(set(recommended)) != len(recommended)):
            raise HubError(400, '추천에는 선택지 키만 중복 없이 넣어야 합니다.')
        fields['recommended'] = recommended
    return fields


def recommended_keys(value):
    if value is None:
        return []
    return [value] if isinstance(value, str) else value


def answer_request(record):
    req = record.get('review_request')
    if isinstance(req, dict) and (req.get('active') or answered_after_request(req) or
                                  req.get('requested_at') and req['requested_at'] == record.get('choice_requested_at')):
        return req
    return {}


def choice_for(record):
    req = answer_request(record)
    answer = record.get('choice', {})
    if not answer and not any(key in req for key in REQUEST_CHOICE_FIELDS):
        return None
    choice = dict(question=req.get('question'), options=req.get('options', []),
                  picked=answer.get('picked', []), other=answer.get('other', ''), reason=answer.get('reason', ''))
    for key in ('option_notes', 'other_checked', 'used_precheck'):
        if key in answer:
            choice[key] = answer[key]
    choice['recommended'] = req.get('recommended', [])
    return choice


def review_choice_answer(req, saved, data, completing):
    recommended = req.get('recommended', [])
    default_pick = completing and saved is None and bool(recommended) and 'picked' not in data
    if not default_pick and not any(key in data for key in CHOICE_FIELDS):
        return saved
    before = saved or {}
    picked = data.get('picked', recommended if default_pick else before.get('picked', []))
    other = data.get('other', before.get('other', ''))
    other_checked = data.get('other_checked', before.get('other_checked', False))
    reason = data.get('reason', before.get('reason', ''))
    option_notes = data.get('option_notes', before.get('option_notes', {}))
    untouched = data.get('used_precheck', not (other or other_checked) and
                         (default_pick or ('picked' not in data and before.get('used_precheck', False))))
    keys = [option['key'] for option in req.get('options', ())]
    if (not isinstance(picked, list) or len(picked) > len(keys) or
            any(not isinstance(key, str) or key not in keys for key in picked) or len(set(picked)) != len(picked)):
        raise HubError(400, '현재 검토 요청의 선택지를 확인하세요.')
    if type(untouched) is not bool or (untouched and (not recommended or set(picked) != set(recommended) or other or other_checked)):
        raise HubError(400, '추천 그대로인지 선택을 확인하세요.')
    # Old split fields could contain more than 500 characters combined; preserve that text on save.
    if not isinstance(other, str) or len(other) > max(500, len(before.get('other', ''))) or not isinstance(reason, str) or len(reason) > 2000:
        raise HubError(400, '기타(500자)와 이유(2,000자) 길이를 확인하세요.')
    if type(other_checked) is not bool or other_checked and not keys:
        raise HubError(400, '기타 선택 상태를 확인하세요.')
    if (not isinstance(option_notes, dict) or option_notes.keys() - set(keys) or
            any(not isinstance(text, str) or len(text) > 2000 for text in option_notes.values())):
        raise HubError(400, '현재 선택지의 메모를 확인하세요. 각 메모는 2,000자까지 입력할 수 있습니다.')
    answer = dict(picked=[key for key in keys if key in picked], other=other, reason=reason)
    if untouched:
        answer['used_precheck'] = True
    if other_checked and not other:
        answer['other_checked'] = True
    if kept_notes := {key: text for key, text in option_notes.items() if text}:
        answer['option_notes'] = kept_notes
    return answer if any(answer.values()) or (keys and ('picked' in data or saved is not None)) else None


def drop_image_ref(text, number):
    def replace(match):
        digits = match[1].lstrip('0')
        if len(digits) > 9:
            return match[0]
        index = int(digits or '0')
        if index < number:
            return match[0]
        return '' if index == number else f'#{index - 1}{match[2]}'
    return re.sub(IMAGE_REF.pattern + '( ?)', replace, text)


def referenced_images(text, attachments, paths):
    images = {}
    limit_digits = len(str(len(attachments)))
    for match in IMAGE_REF.finditer(text):
        digits = match[1].lstrip('0')
        if not digits or len(digits) > limit_digits:
            continue
        index = int(digits) - 1
        if index < len(attachments):
            path = attachments[index]['path']
            try:
                if paths.attachment_root(path):
                    images[path] = None
            except HubError:
                continue
    return list(images)


def iso_time(value=None):
    instant = datetime.now(timezone.utc) if value is None else datetime.fromtimestamp(value, timezone.utc)
    return instant.isoformat(timespec='microseconds').replace('+00:00', 'Z')


def review_request_state(record):
    req = record.get('review_request')
    if not isinstance(req, dict) or req.get('active') is not True:
        return None
    if answer_time(record):
        return 'reviewed'
    return 'waiting'


def start_review_round(previous, req):
    fields = review_fields(previous)
    history = previous.get('history', [])
    number = previous.get('round', 1)
    if previous.get('review_request') or fields['status'] in ANSWERED_STATUSES or fields['notes'] or previous.get('choice') or previous.get('markups'):
        closed = {key: value for key, value in previous.items() if key != 'history'}
        closed.update(kind='round', round=number, archived_at=req['requested_at'],
                      handled_at=previous.get('handled_at') or req['requested_at'])
        history = [*history, closed]
        number += 1
    return dict(status='unreviewed', notes='', tags=fields['tags'], starred=fields['starred'],
                round=number, answered_at=None, sent_at=None, history=history, review_request=req)


def review_event(previous, fields, *, answer_request_on_save=True, editing_answer=True):
    event = {**fields, 'updated_at': iso_time()}
    history = previous.get('history', [])
    recent = [entry for index, entry in enumerate(history) if entry.get('kind') == 'round' or index >= len(history) - 9]
    record = {**previous, **event, 'history': [*recent, event]}
    if not editing_answer:
        record['answered_at'] = answer_time(previous)
        return record
    if previous.get('sent_at') and not previous.get('sent_copy'):
        record['sent_copy'] = sent_snapshot(previous, previous['sent_at'])
    record['sent_at'] = None
    req = previous.get('review_request')
    if fields['status'] not in ANSWERED_STATUSES:
        record['answered_at'] = None
    elif not req or answer_request_on_save or answer_time(previous):
        record['answered_at'] = event['updated_at']
    else:
        record['answered_at'] = None
    if req and answer_request_on_save:
        record['review_request'] = {**req, 'reviewed_at': record['answered_at']}
    return record


def review_counts(reviews):
    pending = unsent = inbox = inbox_waiting = inbox_reviewed = inbox_sendable = inbox_delivered = badge = 0
    for review in reviews.values():
        active = review_request_state(review)
        lifecycle = round_state(review)
        state = lifecycle['state'] if lifecycle else None
        is_pending = state != 'waiting' and review.get('status') in PENDING_STATUSES
        deliverable = state in DELIVERABLE
        is_unsent = is_pending and deliverable
        visible = not review.get('review_request', {}).get('dismissed_at')
        inbox_sendable += deliverable and visible
        inbox_delivered += state in ('sent', 'acknowledged', 'handled') and visible
        if is_pending:
            pending += 1
            unsent += is_unsent
        if active is not None:
            inbox += 1
            if active == 'waiting':
                inbox_waiting += 1
            else:
                inbox_reviewed += 1
        if deliverable or active == 'waiting':
            badge += 1
    return dict(pending_count=pending, unsent_count=unsent,
                inbox_count=inbox, inbox_waiting_count=inbox_waiting, inbox_reviewed_count=inbox_reviewed,
                inbox_sendable_count=inbox_sendable, inbox_delivered_count=inbox_delivered, badge_count=badge)


class Hub:
    def __init__(self, paths, config_path=None, *, state_override=None, title_override=None):
        self.paths = paths
        self.snapshot = None
        self.lock = RLock()
        self.organization = Organization(paths)
        self.file_tools = FileTools(paths, self.organization)
        self.thumbs = ThumbnailCache(paths.state_dir / 'thumbs')
        self.blend_lock = RLock()
        self.dispatch_lock = Lock()
        self.bridge = AIBridge(paths.repo, paths.ai_dispatch)
        self.config_path = config_path
        self.mcp_configs = mcp_snippets(paths.repo, config_path, state_dir=state_override, title=title_override)

    def config(self):
        return dict(title=self.paths.title, ue_enabled=self.paths.ue_enabled, markup_prefix=self.paths.markup_prefix)


    def catalog(self, refresh=False, physical=False):
        with self.lock:
            if refresh or self.snapshot is None:
                catalog = Catalog(self.paths)
                # Sample first so a change during inventory is picked up by the next poll.
                catalog.signature = catalog_signature(self.paths)['signature']
                self.snapshot = catalog.scan()
            if physical and self.snapshot.browser is None:
                self.snapshot.browser = FolderBrowser(self.paths, self.snapshot.assets)
            return self.snapshot

    def browser(self):
        return self.catalog(physical=True).browser

    def tree(self):
        snapshot = self.snapshot
        browser = snapshot.browser if snapshot else None
        return browser.tree() if browser else directory_tree(self.paths)

    def thumb_source(self, ref, requested_version, write=False):
        if not visible_ref(ref):
            raise HubError(403, '숨겨진 파일은 미리 볼 수 없습니다.')
        try:
            path, info = checked_path(self.paths, ref, self.paths.edit_roots)
        except FileNotFoundError as exc:
            raise HubError(404, '원본 파일이 없습니다.') from exc
        allowed = MODELS if write else MODELS | {'.blend'}
        if path.suffix.lower() not in allowed or not path.is_file():
            raise HubError(403, '이 형식은 썸네일을 지원하지 않습니다.')
        if requested_version is not None and requested_version != str(info.st_mtime_ns):
            raise HubError(409, '원본이 변경되었습니다. 새로고침하세요.')
        return path, info, thumb_key(ref, info.st_size, info.st_mtime_ns)

    def thumbnail(self, ref, requested_version):
        path, info, key = self.thumb_source(ref, requested_version)
        data = self.thumbs.get_thumb(key)
        if data is None and path.suffix.lower() == '.blend':
            with open_record(self.paths, ref, info, self.paths.edit_roots) as source:
                data = extract_blend_preview(source)
            if data is not None:
                self.thumbs.put_thumb(key, data, valid_png)
        return data

    def blend_preview_glb(self, ref, requested_version):
        path, info, _ = self.thumb_source(ref, requested_version)
        if path.suffix.lower() != '.blend':
            raise HubError(403, '.blend 파일만 3D 미리보기 변환을 지원합니다.')
        key = glb_key(ref, info.st_size, info.st_mtime_ns)
        cached = self.thumbs.get_glb_path(key)
        if cached is not None:
            return cached
        exe = blender_executable()
        with self.blend_lock:
            cached = self.thumbs.get_glb_path(key)
            if cached is not None:
                return cached
            root = self.thumbs.directory()
            root.mkdir(parents=True, exist_ok=True)
            temp = None
            try:
                with tempfile.NamedTemporaryFile(dir=root, prefix='.blend-', suffix='.glb', delete=False) as handle:
                    temp = Path(handle.name)
                expr = f'import bpy; bpy.ops.export_scene.gltf(filepath={str(temp)!r}, export_format="GLB", export_apply=True)'
                flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
                result = subprocess.run(
                    [str(exe), '--background', '--factory-startup', str(path), '--python-expr', expr],
                    capture_output=True, text=True, timeout=30, creationflags=flags)
                if result.returncode != 0 or not temp.is_file():
                    raise HubError(502, 'Blender 3D 미리보기 변환에 실패했습니다.')
                committed = self.thumbs.commit_glb(key, temp)
                if committed is None:
                    raise HubError(502, '변환된 3D 미리보기 파일이 비어 있거나 너무 큽니다.')
                temp = None
                return committed
            except subprocess.TimeoutExpired as exc:
                raise HubError(504, 'Blender 3D 미리보기 변환 시간이 초과되었습니다.') from exc
            finally:
                if temp is not None:
                    temp.unlink(missing_ok=True)

    def review_path(self, *, read=False):
        state = self.paths.state_dir
        path, info = checked_location(state / REVIEW_FILE, state, allow_missing=True)
        if info is None and read:
            # Read old state in place until the first write to the canonical store.
            for folder, anchor in ((state, state), (self.paths.legacy_review_dir, self.paths.repo)):
                old_path, old_info = checked_location(folder / 'reviews.json', anchor, allow_missing=True)
                if old_info is not None:
                    path, info = old_path, old_info
                    break
        if info is not None and not stat.S_ISREG(info.st_mode):
            raise HubError(403, '리뷰 저장 위치는 일반 파일이어야 합니다.')
        return path

    def taste_log_path(self):
        state = self.paths.state_dir
        path, info = checked_location(state / TASTE_LOG, state, allow_missing=True)
        if info is not None and not stat.S_ISREG(info.st_mode):
            raise HubError(403, '취향 기록 위치는 일반 파일이어야 합니다.')
        return path

    @contextmanager
    def review_transaction(self, *, write=False):
        # HTTP and stdio may write from different processes. The lock file stays in place
        # while the JSON file is atomically replaced. Reads don't create state.
        with self.lock:
            state = self.paths.state_dir
            path, info = checked_location(state / '.reviews.lock', state, allow_missing=True)
            if info is None and not write:
                yield
                return
            if info is not None and not stat.S_ISREG(info.st_mode):
                raise HubError(403, '리뷰 잠금 위치는 일반 파일이어야 합니다.')
            if write:
                state.mkdir(parents=True, exist_ok=True)
            with path.open('a+b' if write else 'rb') as latch:
                if os.name == 'nt':
                    import msvcrt
                    latch.seek(0)
                    msvcrt.locking(latch.fileno(), msvcrt.LK_LOCK, 1)
                else:
                    import fcntl
                    fcntl.flock(latch.fileno(), fcntl.LOCK_EX)
                yield

    def reviews(self):
        with self.review_transaction():
            return self.read_reviews()

    def read_reviews(self):
        try:
            reviews = read_json(self.review_path(read=True))
        except FileNotFoundError:
            return {}
        except ValueError as exc:
            raise HubError(409, 'reviews.json 형식이 올바르지 않아 덮어쓰지 않았습니다.') from exc
        if not isinstance(reviews, dict) or not all(isinstance(value, dict) for value in reviews.values()):
            raise HubError(409, 'reviews.json 형식이 올바르지 않아 덮어쓰지 않았습니다.')
        for asset_id, record in reviews.items():
            req = record.get('review_request')
            if isinstance(req, dict):
                if 'recommended' in req:
                    req['recommended'] = recommended_keys(req['recommended'])
                updated = record.get('updated_at')
                if (req.get('active') and not answered_after_request(req) and isinstance(updated, str)
                        and isinstance(req.get('requested_at'), str) and updated < req['requested_at']):
                    # Older queues overwrote the request but left the previous answer's timestamp and attachments.
                    previous = {key: value for key, value in record.items() if key != 'review_request'}
                    reviews[asset_id] = start_review_round(previous, {**req, 'reviewed_at': None})
            if isinstance(choice := record.get('choice'), dict):
                option_notes = choice.get('option_notes')
                if isinstance(option_notes, dict) and 'other' in option_notes:
                    legacy = option_notes.pop('other')
                    if legacy:
                        choice['other'] = '\n'.join(filter(None, (choice.get('other'), legacy)))
                        choice.pop('other_checked', None)
                    if not option_notes:
                        choice.pop('option_notes')
            if 'markups' not in record:
                continue
            markups = record['markups']
            if not isinstance(markups, list):
                raise HubError(409, '기존 리뷰의 첨부 목록 형식을 확인하세요.')
            for index, item in enumerate(markups):
                if isinstance(item, str):
                    created_at = None
                    try:
                        if self.paths.attachment_root(item):
                            created_at = iso_time(self.paths.media(item).stat().st_mtime)
                    except (HubError, OSError):
                        pass
                    markups[index] = dict(path=item, kind='image_markup', created_at=created_at)
                elif (not isinstance(item, dict) or not isinstance(item.get('path'), str) or
                      not isinstance(item.get('kind'), str) or item['kind'] not in ATTACHMENT_LABELS or
                      any(item.get(key) is not None and not isinstance(item[key], str)
                          for key in ('note', 'source', 'created_at'))):
                    raise HubError(409, '기존 리뷰의 첨부 형식을 확인하세요.')
        return reviews

    def save_review(self, data):
        asset = self.catalog().asset(data.get('asset_id'))
        status, tags = data.get('status'), data.get('tags', [])
        notes_supplied = 'notes' in data
        notes = data.get('notes', '')
        if (not isinstance(status, str) or status not in STATUSES or not isinstance(notes, str) or len(notes) > 12000 or
                not isinstance(tags, list) or len(tags) > 16 or
                any(not valid_tag(tag) for tag in tags)):
            raise HubError(400, '리뷰 상태, 메모(12,000자) 또는 태그(16개, 각 32자)를 확인하세요.')
        with self.review_transaction(write=True):
            reviews = self.read_reviews()
            previous = reviews.get(asset.id, {})
            if data.get('base_updated_at') != previous.get('updated_at'):
                raise HubError(409, '다른 곳에서 리뷰를 저장했습니다. 메모를 복사한 뒤 새로고침하세요.')
            if not notes_supplied and any(key in data for key in CHOICE_FIELDS):
                notes = previous.get('notes', '')
            fields = dict(status=status, notes=notes.strip() if notes_supplied else notes,
                          tags=sorted({tag.strip() for tag in tags}), starred=previous.get('starred') is True)
            req = answer_request(previous)
            if 'base_requested_at' in data and data['base_requested_at'] != req.get('requested_at'):
                raise HubError(409, '검토 요청이 바뀌었습니다. 작성한 내용을 복사한 뒤 새로고침하세요.')
            focus = data.get('focused_file')
            if focus is not None and (not isinstance(focus, str) or not any(f['path'] == focus for f in asset.files)):
                raise HubError(400, '검토 중인 파일이 애셋 안에 없습니다.')
            record, taste = self.answer_review(asset.id, previous, fields, data, focus)
            if record is not previous:
                reviews[asset.id] = record
                self.write_review_answers(reviews, [taste] if taste else [])
            return record, review_counts(reviews)

    def answer_review(self, asset_id, previous, fields, data, focus=None, *, complete_request=True):
        req = answer_request(previous)
        status = fields['status']
        completing = complete_request and review_request_state(previous) == 'waiting' and status in ANSWERED_STATUSES
        old_choice = previous.get('choice')
        answer = review_choice_answer(req, old_choice, data, completing)
        before = review_fields(previous)
        changed = completing or answer != old_choice or any(fields[key] != before[key] for key in ('status', 'notes'))
        if previous and fields == before and not changed:
            return previous, None
        record = review_event(previous, fields, answer_request_on_save=complete_request, editing_answer=changed)
        if answer is None:
            record.pop('choice', None)
            record.pop('choice_requested_at', None)
        else:
            record['choice'] = answer
            if req.get('requested_at'):
                record['choice_requested_at'] = req['requested_at']
        if not changed or not answer_time(record) or answer is None:
            return record, None
        at = record['updated_at']
        focus = focus or request_focus(req)
        markups = record.get('markups', [])
        images = list(dict.fromkeys(referenced_images(answer['reason'], markups, self.paths)
                                    + referenced_images(answer['other'], markups, self.paths)))
        if focus and focus not in images:
            images.insert(0, focus)
        logged_answer = {key: value for key, value in answer.items() if key != 'other_checked'}
        taste = dict(schema=1, id=f'hub:{asset_id}:{at}', at=at, source='hub', project=self.paths.repo.name,
                     subject=req.get('question') or req.get('summary', ''), asset=asset_id,
                     images=images, question=req.get('question'), options=req.get('options', []),
                     **logged_answer, note=fields['notes'], status=status, recommended=req.get('recommended', []))
        option_images = {key: paths for key, text in answer.get('option_notes', {}).items()
                         if (paths := referenced_images(text, markups, self.paths))}
        if option_images:
            taste['option_images'] = option_images
        return record, taste

    def write_review_answers(self, reviews, tastes):
        if not tastes:
            self.write_reviews(reviews)
            return
        # Validate the log before publishing. HTTP and MCP writers share the review transaction lock.
        lines = ''.join(json.dumps(taste, ensure_ascii=False) + '\n' for taste in tastes).encode('utf-8')
        with self.taste_log_path().open('ab') as log:
            self.write_reviews(reviews)
            log.write(lines)
            log.flush()
            os.fsync(log.fileno())

    def update_review_status(self, asset_id, status, note=None, append_note=False):
        with self.review_transaction(write=True):
            reviews = self.read_reviews()
            previous = reviews.get(asset_id, {})
            fields = review_fields(previous)
            fields['status'] = status
            if note is not None:
                note = note.strip()
                if append_note:
                    note = '\n'.join(part for part in (fields['notes'], note) if part)
                if len(note) > 12000:
                    raise HubError(400, '리뷰 메모는 12,000자까지 저장할 수 있습니다.')
                fields['notes'] = note
            if previous and review_fields(previous) == fields:
                return previous
            record, taste = self.answer_review(asset_id, previous, fields, {}, complete_request=False)
            reviews[asset_id] = record
            self.write_review_answers(reviews, [taste] if taste else [])
            return record

    def review_asset_ids(self, data):
        ids = data.get('asset_ids')
        if not isinstance(ids, list) or not ids or any(not isinstance(item, str) for item in ids):
            raise HubError(400, '애셋을 하나 이상 선택하세요.')
        catalog = self.catalog()
        return [catalog.asset(item).id for item in dict.fromkeys(ids)]

    def batch_reviews(self, data):
        fields = data.keys() - {'asset_ids'}
        if (not fields or fields - {'status', 'starred', 'add_tag', 'remove_tag'} or
                ('status' in fields and (not isinstance(data['status'], str) or data['status'] not in STATUSES)) or
                ('starred' in fields and type(data['starred']) is not bool) or
                any(not valid_tag(data[key]) for key in fields & {'add_tag', 'remove_tag'})):
            raise HubError(400, '일괄 변경할 리뷰 상태, 별표 또는 태그를 확인하세요.')
        add_tag = data.get('add_tag', '').strip()
        remove_tag = data.get('remove_tag', '').strip()
        patch = {key: data[key] for key in fields & {'status', 'starred'}}
        ids = self.review_asset_ids(data)
        with self.review_transaction(write=True):
            reviews = self.read_reviews()
            result = {}
            updated = 0
            tastes = []
            for asset_id in ids:
                previous = reviews.get(asset_id, {})
                before = review_fields(previous)
                after = {**before, **patch}
                if add_tag or remove_tag:
                    if not isinstance(before['tags'], list) or any(not valid_tag(tag) for tag in before['tags']):
                        raise HubError(409, '기존 리뷰의 태그 형식을 확인하세요.')
                    original_tags = set(before['tags'])
                    tags = original_tags.copy()
                    if remove_tag:
                        tags.discard(remove_tag)
                    if add_tag:
                        tags.add(add_tag)
                    if len(tags) > 16:
                        raise HubError(400, f'{asset_id}: 태그는 16개까지 추가할 수 있습니다.')
                    if tags != original_tags:
                        after['tags'] = sorted(tags)
                record, taste = previous, None
                if 'status' in patch:
                    record, taste = self.answer_review(asset_id, previous, after, {})
                elif after != before:
                    record = review_event(previous, after, editing_answer=False)
                if record is not previous:
                    reviews[asset_id] = record
                    updated += 1
                if taste:
                    tastes.append(taste)
                result[asset_id] = {**record, **after}
            if updated:
                self.write_review_answers(reviews, tastes)
            return {'reviews': {key: public_review(value) for key, value in result.items()}, 'updated': updated, **review_counts(reviews)}

    def request_reviews(self, items, *, requester_id=None, resolve_ref=None):
        if not isinstance(items, list) or not 1 <= len(items) <= 200:
            raise HubError(400, '검토 요청 애셋은 1~200개까지 등록할 수 있습니다.')
        catalog = self.catalog()
        normalized = []
        seen = set()
        for entry in items:
            if not isinstance(entry, dict):
                raise HubError(400, '검토 요청 형식을 확인하세요.')
            asset = catalog.asset(entry.get('asset_id'))
            summary = entry.get('summary', '')
            if not isinstance(summary, str) or len(summary) > 1000:
                raise HubError(400, '검토 요청 메모는 1,000자까지 입력하세요.')
            files = validate_request_files(entry, asset, resolve_ref)
            choice = request_choice(entry)
            if asset.id in seen:
                continue
            seen.add(asset.id)
            normalized.append((asset, summary.strip(), files, choice))
        with self.review_transaction(write=True):
            reviews = self.read_reviews()
            now = iso_time()
            queued = []
            for asset, summary, files, choice in normalized:
                previous = reviews.get(asset.id, {})
                req = dict(active=True, summary=summary, files=files, requested_at=now, reviewed_at=None, **choice)
                if requester_id is not None:
                    req['requester_id'] = requester_id
                reviews[asset.id] = start_review_round(previous, req)
                queued.append(dict(asset_id=asset.id, path=asset.folder_ref, summary=summary, files=files,
                                   file=request_focus(req), requested_at=now,
                                   round_state=round_state(reviews[asset.id]), **choice))
            self.write_reviews(reviews)
            return dict(queued=queued, **review_counts(reviews))

    def dismiss_review_requests(self, data):
        ids = self.review_asset_ids(data)
        with self.review_transaction(write=True):
            reviews = self.read_reviews()
            dismissed = 0
            for asset_id in ids:
                entry = reviews.get(asset_id)
                req = entry.get('review_request') if isinstance(entry, dict) else None
                if req and not req.get('dismissed_at'):
                    entry['review_request'] = {**req, 'active': False, 'dismissed_at': iso_time()}
                    if not answer_time(entry):
                        entry['status'] = 'unreviewed'
                    dismissed += 1
            if dismissed:
                self.write_reviews(reviews)
            return dict(dismissed=dismissed, **review_counts(reviews))

    def review_inbox_rows(self, scope='all', *, catalog=None, reviews=None):
        if scope not in ('all', 'waiting', 'reviewed'):
            raise HubError(400, '검토 대기함 필터를 확인하세요.')
        catalog = self.catalog() if catalog is None else catalog
        reviews = self.reviews() if reviews is None else reviews
        rows = []
        for asset_id, record in reviews.items():
            lifecycle = round_state(record)
            if not lifecycle or record.get('review_request', {}).get('dismissed_at'):
                continue
            state = 'waiting' if lifecycle['state'] == 'waiting' else 'reviewed'
            if scope != 'all' and state != scope:
                continue
            req = record.get('review_request', {})
            fields = review_fields(record)
            asset = catalog.assets.get(asset_id)
            preview_file = request_focus(req)
            preview_kind = ''
            if asset is not None:
                chosen = next((f for f in asset.files if f['path'] == preview_file), None) if preview_file else None
                if chosen is None:
                    chosen = (next((f for f in asset.files if f['kind'] in ('model', 'image')), None)
                              or (asset.files[0] if asset.files else None))
                if chosen is not None:
                    preview_file = chosen['path']
                    preview_kind = chosen['kind']
            rows.append(dict(
                asset_id=asset_id,
                name=asset.name if asset else asset_id.rsplit('/', 1)[-1],
                path=asset.folder_ref if asset else asset_id,
                category=asset.category if asset else '',
                thumbnail=asset.summary(record)['thumbnail'] if asset else None,
                preview_file=preview_file,
                preview_kind=preview_kind,
                status=fields['status'],
                note=fields['notes'],
                tags=fields['tags'],
                updated_at=record.get('updated_at'),
                sent_at=record.get('sent_at'),
                inbox_state=state,
                request_summary=req.get('summary', ''),
                request_files=request_files(req),
                choice=choice_for(record),
                choice_saved='choice' in record or state == 'reviewed',
                requested_at=req.get('requested_at'),
                reviewed_at=lifecycle['answered_at'],
                request_active=bool(req) and not req.get('dismissed_at'),
                round_state=lifecycle,
                sent_copy=public_sent(last_sent(record)),
                attachments=self.review_attachments(record),
            ))
        return sorted(rows, key=lambda row: (row['inbox_state'] == 'waiting', row['round_state']['deliverable'],
                                             row['round_state']['at'] or ''), reverse=True)

    def export_reviews(self, data):
        ids = self.review_asset_ids(data)
        reviews = self.reviews()
        result = {}
        for asset_id in sorted(ids):
            record = reviews.get(asset_id, {})
            result[asset_id] = {**public_review(record), **review_fields(record)}
        return result

    def write_reviews(self, reviews):
        path = self.review_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = None
        try:
            with tempfile.NamedTemporaryFile('w', encoding='utf-8', newline='\n', dir=path.parent,
                                             prefix='.reviews-', suffix='.tmp', delete=False) as handle:
                temp = Path(handle.name)
                json.dump(reviews, handle, ensure_ascii=False, indent=2, sort_keys=True)
                handle.write('\n')
                handle.flush()
                os.fsync(handle.fileno())
            temp.replace(path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)

    @staticmethod
    def attachment_fields(data):
        kind, note = data.get('kind'), data.get('note', '')
        if not isinstance(kind, str) or kind not in ATTACHMENT_LABELS:
            raise HubError(400, '첨부 종류를 선택하세요.')
        if not isinstance(note, str) or len(note) > 240 or ''.join(note.splitlines()) != note or any(ord(c) < 32 for c in note):
            raise HubError(400, '첨부 메모는 줄바꿈 없이 240자까지 입력하세요.')
        return dict(kind=kind, note=note.strip())

    def save_attachment(self, query, body, length, content_type):
        asset = self.catalog().asset(query.get('asset_id'))
        fields = self.attachment_fields(query)
        source = query.get('source')
        if source is not None:
            relative_parts(source)
            fields['source'] = source
        if content_type not in ATTACHMENT_EXT:
            raise HubError(415, 'PNG, JPEG, WebP 이미지만 첨부할 수 있습니다.')
        data = image_upload(body, length, content_type)
        with self.review_transaction(write=True):
            folder, info = checked_location(self.paths.markup_dir, self.paths.state_dir, allow_missing=True)
            if info is not None and not stat.S_ISDIR(info.st_mode):
                raise HubError(403, '첨부 저장 위치는 실제 폴더여야 합니다.')
            reviews = self.read_reviews()
            previous = reviews.get(asset.id, {})
            review = review_fields(previous)
            if review['status'] == 'unreviewed':
                review['status'] = 'changes'
            folder.mkdir(parents=True, exist_ok=True)
            slug = safe_name(re.sub(r'[^\w-]+', '_', asset.id)[:80])
            stem = f'{slug}_{datetime.now():%Y%m%d_%H%M%S}'
            extension = ATTACHMENT_EXT[content_type]
            names = (f'{stem}{extension}' if i == 1 else f'{stem}_{i:02d}{extension}' for i in range(1, 10000))
            with staged_image(folder, data) as temp:
                path = numbered_file(temp, folder, names)
                entry = dict(path=self.paths.markup_prefix + path.name, **fields, created_at=iso_time())
                record = reviews[asset.id] = review_event(previous, review, answer_request_on_save=False)
                record['markups'] = [*previous.get('markups', []), entry]
                try:
                    self.write_reviews(reviews)
                except (OSError, HubError):
                    path.unlink()
                    raise
            return dict(attachment=entry, markups=record['markups'], status=record['status'], review=public_review(record),
                        previous_updated_at=previous.get('updated_at'), **review_counts(reviews))

    def change_attachment(self, data, delete=False):
        asset = self.catalog().asset(data.get('asset_id'))
        ref = data.get('path')
        root = self.paths.attachment_root(ref)
        if root is None:
            raise HubError(403, '리뷰 첨부 폴더의 파일만 변경할 수 있습니다.')
        detach = data.get('detach') is True and not delete
        if delete and root != self.paths.markup_dir or detach and root != self.paths.legacy_markup_dir:
            raise HubError(403, '이 위치에서는 첨부 파일을 삭제할 수 없습니다.')
        if not (delete or detach):
            fields = self.attachment_fields(data)
        with self.review_transaction(write=True):
            reviews = self.read_reviews()
            original = reviews.get(asset.id, {})
            previous = original.get('markups', [])
            entry = next((item for item in previous if item['path'] == ref), None)
            if entry is None:
                raise HubError(404, '이 애셋의 리뷰 첨부가 아닙니다.')
            record = original
            if not (delete or detach):
                if any(entry.get(key) != value for key, value in fields.items()):
                    record = reviews[asset.id] = review_event(original, review_fields(original), answer_request_on_save=False)
                    record['markups'] = [{**item, **fields} if item is entry else item for item in previous]
                    self.write_reviews(reviews)
            else:
                # Legacy attachments can be detached, but their source files are never unlinked.
                path = None
                if delete:
                    try:
                        path, info = checked_path(self.paths, ref, (root,))
                    except FileNotFoundError as exc:
                        raise HubError(404, '첨부 파일이 없습니다.') from exc
                    if not stat.S_ISREG(info.st_mode):
                        raise HubError(403, '실제 첨부 파일만 삭제할 수 있습니다.')
                    if any(item['path'] == ref
                           for other_id, current in reviews.items()
                           for other in attachment_snapshots(current, include_current=other_id != asset.id)
                           for item in other.get('markups', [])):
                        raise HubError(409, '다른 리뷰나 이전 검토에서 사용 중인 첨부 파일입니다.')
                record = reviews[asset.id] = review_event(original, review_fields(original), answer_request_on_save=False)
                record['markups'] = [item for item in previous if item['path'] != ref]
                if choice := original.get('choice'):
                    removed = previous.index(entry) + 1
                    renumbered = dict(choice, reason=drop_image_ref(choice.get('reason', ''), removed),
                                      other=drop_image_ref(choice.get('other', ''), removed))
                    if 'option_notes' in choice:
                        renumbered['option_notes'] = {key: cleaned for key, value in choice['option_notes'].items()
                                                      if (cleaned := drop_image_ref(value, removed))}
                        if not renumbered['option_notes']:
                            del renumbered['option_notes']
                    record['choice'] = renumbered
                self.write_reviews(reviews)
                if path is not None:
                    try:
                        path.unlink()
                    except OSError:
                        reviews[asset.id] = original
                        self.write_reviews(reviews)
                        raise
            return dict(markups=record['markups'], review=public_review(record), previous_updated_at=original.get('updated_at'),
                        **review_counts(reviews))

    def review_attachments(self, record):
        attachments = []
        for index, item in enumerate(record.get('markups', []), 1):
            try:
                if self.paths.attachment_root(item['path']):
                    attachments.append({**item, 'ref': f'#{index}',
                                        'absolute_path': str(self.paths.media(item['path']))})
            except HubError:
                continue
        return attachments

    def review_rows(self, status='pending', include_attachments=True, unsent_only=False, asset_ids=None,
                    *, catalog=None, reviews=None, include_choice=False):
        if status not in (*STATUSES, 'pending', 'all', 'inbox', 'inbox_reviewed', 'actionable'):
            raise HubError(400, '전달할 리뷰 상태를 확인하세요.')
        catalog = self.catalog() if catalog is None else catalog
        reviews = self.reviews() if reviews is None else reviews
        rows = []
        for asset_id, record in reviews.items():
            if asset_ids is not None and asset_id not in asset_ids:
                continue
            fields = review_fields(record)
            value = fields['status']
            lifecycle = round_state(record)
            inbox_state = None if lifecycle is None else 'waiting' if lifecycle['state'] == 'waiting' else 'reviewed'
            if record.get('review_request', {}).get('dismissed_at') and status in ('inbox', 'inbox_reviewed'):
                continue
            if inbox_state == 'waiting' and status != 'inbox':
                continue
            if status == 'inbox':
                if inbox_state is None:
                    continue
            elif status == 'inbox_reviewed':
                if inbox_state != 'reviewed' or unsent_only and not lifecycle['deliverable']:
                    continue
            elif status == 'actionable':
                if not lifecycle or not lifecycle['deliverable']:
                    continue
            else:
                if value not in STATUSES or (status == 'pending' and value not in PENDING_STATUSES
                                             or status not in ('all', 'pending') and status != value):
                    continue
                if unsent_only and (not lifecycle or not lifecycle['deliverable']):
                    continue
            if value not in STATUSES:
                continue
            asset = catalog.assets.get(asset_id)
            row = dict(asset_id=asset_id, path=asset.folder_ref if asset else asset_id, status=value,
                       note=fields['notes'], tags=fields['tags'], updated_at=record.get('updated_at'),
                       sent_at=record.get('sent_at'), inbox_state=inbox_state, round_state=lifecycle)
            if include_choice and (choice := choice_for(record)) is not None:
                row['choice'] = choice
            if include_attachments:
                row['attachments'] = self.review_attachments(record)
            rows.append(row)
        return sorted(rows, key=lambda row: (not row['sent_at'], row['updated_at'] or ''), reverse=True)

    def ai_targets(self, records):
        requesters = {answer_request(record).get('requester_id') for record in records
                      if (info := round_state(record)) and (info['deliverable'] or info['state'] == 'waiting')}
        requester = next(iter(requesters)) if len(requesters) == 1 else None
        return self.bridge.targets(requester)

    def ai_status(self):
        reviews = self.reviews()
        targets = self.ai_targets(reviews.values())
        return dict(targets=targets, recommended_id=next((target['id'] for target in targets if target['recommended']), None),
                    mcp_configs=self.mcp_configs, **review_counts(reviews))

    def confirm_copied_reviews(self, versions):
        if not self.dispatch_lock.acquire(blocking=False):
            raise HubError(409, 'AI 전달이 이미 진행 중입니다.')
        try:
            return self.mark_reviews_sent(versions)
        finally:
            self.dispatch_lock.release()

    def mark_reviews_sent(self, versions, snapshots=None):
        with self.review_transaction(write=True):
            reviews = self.read_reviews()
            stamp = iso_time()
            count = 0
            changed = False
            for asset_id, version in versions.items():
                entry = reviews.get(asset_id)
                source = snapshots.get(asset_id) if snapshots is not None else entry
                lifecycle = round_state(source or {})
                if not entry or not lifecycle or not lifecycle['deliverable']:
                    continue
                number = lifecycle['round']
                same = number == entry.get('round', 1)
                matched = same and entry.get('updated_at') == version and (round_state(entry) or {}).get('deliverable')
                if not matched and snapshots is None:
                    continue
                target = entry if same else next((row for row in entry.get('history', [])
                                                   if row.get('kind') == 'round' and row.get('round') == number), None)
                if target is None:
                    continue
                if old := target.get('sent_copy'):
                    delivery = {**old, **{key: target[key] for key in ('acknowledged_at', 'acknowledged_note',
                                                                       'handled_at', 'handled_note') if key in target}}
                    target['previous_deliveries'] = [*target.get('previous_deliveries', []), delivery]
                target['sent_copy'] = sent_snapshot(source, stamp, lifecycle['answered_at'])
                for field in ('acknowledged_at', 'acknowledged_note', 'handled_note'):
                    target.pop(field, None)
                if same:
                    target.pop('handled_at', None)
                changed = True
                if matched:
                    entry['sent_at'] = stamp
                    if req := entry.get('review_request'):
                        entry['review_request'] = {**req, 'active': False, 'sent_at': stamp}
                    count += 1
            if changed:
                self.write_reviews(reviews)
            return count, review_counts(reviews)

    def acknowledge_review(self, asset_id, number, answer_version, state, note):
        if not note.strip() or len(note) > 500 or note.splitlines() != [note] or state not in ('received', 'handled'):
            raise HubError(400, '진행 상황 또는 결과를 한 줄로 적어 주세요.')
        with self.review_transaction(write=True):
            reviews = self.read_reviews()
            entry = reviews.get(asset_id, {})
            info = round_state(entry)
            if (not info or info['round'] != number or info['state'] not in ('sent', 'acknowledged', 'handled')
                    or (last_sent(entry) or {}).get('answered_at') != answer_version):
                raise HubError(409, '현재 보낸 검토의 판 번호와 답변 버전을 확인해 주세요.')
            if info['state'] == 'handled' and state == 'received':
                raise HubError(409, '이미 처리가 끝난 검토입니다.')
            moment = iso_time()
            if state == 'received':
                entry['acknowledged_at'], entry['acknowledged_note'] = moment, note
            else:
                entry['handled_at'], entry['handled_note'] = moment, note
            self.write_reviews(reviews)
            return public_review(entry)

    def ai_send(self, data):
        args = {'target_id', 'status', 'unsent_only', 'asset_ids', 'dry_run', 'mark_sent', 'review_versions'}
        target_id, status = data.get('target_id'), data.get('status', 'pending')
        dry_run, mark_sent = data.get('dry_run', False), data.get('mark_sent', False)
        unsent_only = data.get('unsent_only', status in ('pending', 'actionable'))
        ids, expected = data.get('asset_ids'), data.get('review_versions')
        if (data.keys() - args or not isinstance(status, str) or status not in (*STATUSES, 'pending', 'all', 'inbox_reviewed', 'actionable')
                or any(type(flag) is not bool for flag in (dry_run, mark_sent, unsent_only))
                or ('target_id' in data and (not isinstance(target_id, str) or not 0 < len(target_id) <= 128))
                or ('asset_ids' in data and (not isinstance(ids, list) or not ids
                                            or any(not isinstance(item, str) for item in ids)))
                or ('review_versions' in data and not mark_sent)
                or (mark_sent and (dry_run or target_id is not None or not isinstance(expected, dict) or not expected
                                   or any(value is not None and not isinstance(value, str) for value in expected.values())))):
            raise HubError(400, 'AI 전달 요청을 확인하세요.')
        if mark_sent:
            stamped, counts = self.confirm_copied_reviews(expected)
            return dict(ok=True, sent_count=stamped, target_label=None, prompt='', mode='mark_sent', **counts)
        if not self.dispatch_lock.acquire(blocking=False):
            raise HubError(409, '앞선 AI 전달이 끝난 뒤 다시 시도하세요.')
        try:
            reviews = self.reviews()
            rows = [row for row in self.review_rows(status, unsent_only=unsent_only, asset_ids=set(ids) if ids else None,
                                                    reviews=reviews, include_choice=True)
                    if row['round_state'] and row['round_state']['deliverable']]
            versions = {row['asset_id']: row['updated_at'] for row in rows}
            counts_before = review_counts(reviews)
            remaining_inbox = counts_before['inbox_waiting_count'] if status in ('inbox_reviewed', 'actionable') else 0
            prompt = build_prompt(rows, remaining_inbox=remaining_inbox)
            result = dict(ok=True, sent_count=0, queued_count=len(rows), target_label=None, prompt=prompt,
                          review_versions=versions, **counts_before)
            if dry_run or not rows:
                return dict(result, mode='dry_run' if dry_run else 'empty')
            if target_id is None:
                targets = self.ai_targets(reviews[asset_id] for asset_id in versions)
                target_id = next((target['id'] for target in targets if target['recommended']), None)
            if target_id is None:
                return dict(result, mode='no_target')
            target = self.bridge.send(target_id, prompt)
            stamped, counts = self.mark_reviews_sent(versions, reviews)
            return {**result, **counts, 'sent_count': len(rows), 'stamped_count': stamped,
                    'target_label': target['label'], 'mode': target['provider']}
        finally:
            self.dispatch_lock.release()

    def review_handoff(self, status, asset_id=None):
        if status not in ('changes', 'hold', 'all'):
            raise HubError(400, '전달할 리뷰 상태를 확인하세요.')
        catalog = self.catalog()
        stored = self.reviews()
        if asset_id is not None:
            catalog.asset(asset_id)
            stored = {asset_id: stored.get(asset_id, {})}
        rows = []
        markdown = ['# 에셋 매니저 수정 요청']
        for key, record in sorted(stored.items()):
            lifecycle = round_state(record)
            if not lifecycle or not lifecycle['deliverable']:
                continue
            fields = review_fields(record)
            if asset_id is None and status != 'all' and fields['status'] != status:
                continue
            asset = catalog.assets.get(key)
            primary = {}
            if asset:
                for file in asset.files:
                    if file['kind'] in ('blend', 'model', 'image', 'audio', 'video', 'text', 'manifest'):
                        primary.setdefault(file['kind'], str(self.paths.repo / file['path']))
            sources = list(primary.values())
            attachments = self.review_attachments(record)
            rows.append(dict(asset_id=key, **fields, sources=sources, markups=attachments, round_state=lifecycle,
                             updated_at=record.get('updated_at'), history=record.get('history', [])))
            revision = ' (고친 답변, 같은 판)' if lifecycle['state'] == 'corrected' else ''
            markdown.extend(('', f'## {key}', f'- 상태: {STATUS_LABELS.get(fields["status"], fields["status"])}',
                             f'- 판 {lifecycle["round"]}{revision}', f'- 답변 버전: {lifecycle["answered_at"]}'))
            if choice := choice_for(record):
                rows[-1]['choice'] = choice
                markdown.extend(('', '### 리뷰 선택', *(f'- {line}' for line in choice_lines(choice))))
            markdown.extend(('', '### 리뷰 메모', fields['notes'] or '(없음)', '', '### 주요 원본 파일'))
            markdown.extend((f'- {source}' for source in sources) if sources else ('- (없음)',))
            markdown.extend(('', '### 리뷰 첨부'))
            markdown.extend((f'- [{item["ref"]} · {ATTACHMENT_LABELS[item["kind"]]}] {item["absolute_path"]}'
                             + (f' — {item["note"]}' if item.get('note') else '') for item in attachments)
                            if attachments else ('- (없음)',))
        return dict(reviews=rows, markdown='\n'.join(markdown) + '\n' if rows else '')

    def save_image(self, query, body, length, content_type):
        source = self.paths.resolve(query.get('path'), self.paths.edit_roots)
        if source.suffix.lower() not in IMAGES:
            raise HubError(400, '이미지 파일만 편집할 수 있습니다.')
        if not source.is_file():
            raise HubError(404, '원본 이미지 파일이 없습니다.')
        mode = query.get('mode')
        if mode == 'new_version':
            names = (f'{source.stem}_edit_{i:02d}.png' for i in range(1, 10000))
            expected_type = 'image/png'
        elif mode == 'overwrite':
            expected_type = OVERWRITE_TYPES.get(source.suffix.lower())
            if expected_type is None:
                raise HubError(400, 'PNG, JPEG, WebP 원본만 같은 형식으로 덮어쓸 수 있습니다.')
            if not query.get('version'):
                raise HubError(400, '덮어쓸 원본 버전을 지정해야 합니다.')
        else:
            raise HubError(400, '이미지 저장 방법을 선택하세요.')
        if content_type != expected_type:
            raise HubError(400, '저장 형식이 원본 또는 선택한 저장 방법과 일치하지 않습니다.')
        with staged_image(source.parent, image_upload(body, length, expected_type)) as temp, self.lock:
            if mode == 'overwrite':
                if not source.is_file():
                    raise HubError(404, '원본 이미지 파일이 없습니다.')
                if query['version'] != str(source.stat().st_mtime_ns):
                    raise HubError(409, '원본 이미지가 변경되었습니다. 새로고침한 뒤 다시 여세요.')
                temp.replace(source)
                path = source
            else:
                path = numbered_file(temp, source.parent, names)
            self.snapshot = None
            return {'path': self.paths.rel(path), 'version': str(path.stat().st_mtime_ns)}

    def upload(self, query, body, length):
        name = safe_name(query.get('filename'))
        ext = Path(name).suffix.lower()
        if ext not in INGEST:
            raise HubError(415, '이 파일 형식은 가져올 수 없습니다.')
        if query.get('target') == 'inbox':
            if query.get('asset_id'):
                raise HubError(400, '받은 파일함과 애셋을 동시에 선택할 수 없습니다.')
            batch = safe_name(query.get('batch') or Path(name).stem)
            folder = self.paths.inbox / f'{datetime.now():%Y%m%d}_{batch}'
            roots = self.paths.edit_roots
        elif query.get('target') == 'folder':
            ref = query.get('path')
            folder = self.paths.resolve(ref, self.paths.edit_roots)
            if not visible_ref(ref):
                raise HubError(403, '이 위치에는 파일을 넣을 수 없습니다.')
            if not folder.is_dir():
                raise HubError(404, '가져올 폴더가 없습니다.')
            roots = self.paths.edit_roots
            if self.paths.audio_root and folder.is_relative_to(self.paths.audio_root) and ext not in AUDIO | {'.zip', '.7z'}:
                raise HubError(415, '오디오 보관함에는 오디오 또는 압축 파일만 넣을 수 있습니다.')
        else:
            asset = self.catalog().asset(query.get('asset_id'))
            subfolder = TARGETS.get(query.get('target'))
            if subfolder is None or not asset.writable:
                raise HubError(403, '이 위치에는 파일을 넣을 수 없습니다.')
            if asset.category == 'SourceAudio' and (ext not in AUDIO | {'.zip', '.7z'} or subfolder not in ('', 'Import')):
                raise HubError(415, '오디오 애셋에는 오디오 또는 압축 파일만 넣을 수 있습니다.')
            folder = asset.folder / subfolder
            roots = self.paths.edit_roots
        folder = self.paths.resolve(self.paths.rel(folder), roots)
        folder.mkdir(parents=True, exist_ok=True)
        temp = None
        try:
            with tempfile.NamedTemporaryFile(dir=folder, prefix='.ingest-', suffix='.tmp', delete=False) as output:
                temp = Path(output.name)
                remaining = length
                while remaining:
                    block = body.read(min(remaining, CHUNK))
                    if not block:
                        raise HubError(400, '파일 전송이 중단되었습니다.')
                    output.write(block)
                    remaining -= len(block)
            stem, suffix = os.path.splitext(name)
            candidate = numbered_file(temp, folder, (name if i == 1 else f'{stem}_{i}{suffix}' for i in range(1, 10000)))
            with self.lock:
                self.snapshot = None
            return {'path': self.paths.rel(candidate), 'renamed': candidate.name != name}
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)

    def action(self, data):
        action = data.get('action')
        if action not in ('explorer', 'folder', 'open', 'blender'):
            raise HubError(400, '지원하지 않는 작업입니다.')
        ref = data.get('path')
        path = self.paths.resolve(ref) if action == 'blender' else self.paths.media(ref)
        is_dir = path.is_dir()
        ext = path.suffix.lower()
        passive = IMAGES | AUDIO | VIDEO_TYPES.keys()
        can_open = ext in passive or is_text(path)
        if (action == 'blender' and ext != '.blend' or
                action == 'open' and not can_open or not is_dir and ext not in FILES and not is_text(path)):
            raise HubError(403, '이 파일 형식으로 작업을 실행할 수 없습니다.')
        if not (path.is_file() or action in ('explorer', 'folder') and is_dir):
            raise HubError(404, '파일 또는 폴더가 없습니다.')
        if os.name != 'nt':
            raise HubError(501, '앱 열기는 Windows에서만 지원됩니다.')
        system = Path(os.environ.get('SystemRoot', r'C:\Windows'))
        if action == 'folder' or action == 'explorer' and is_dir:
            os.startfile(path if is_dir else self.paths.resolve(self.paths.rel(path.parent)))
            return {'opened': True}
        if action == 'open' and ext in passive:
            os.startfile(path, 'open')
            return {'opened': True}
        if action == 'explorer':
            args = f'"{system / "explorer.exe"}" /select,"{path}"'
        else:
            exe = system / 'System32' / 'notepad.exe' if action == 'open' else blender_executable()
            args = [str(exe), str(path)]
        subprocess.Popen(args, cwd=system, creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {'opened': True}

    def image_info(self, ref, requested_version):
        path = self.paths.media(ref)
        if path.suffix.lower() not in IMAGES:
            raise HubError(403, '이미지 파일만 검사할 수 있습니다.')
        attachment = self.paths.attachment_root(ref)
        roots = (attachment,) if attachment else self.paths.read_roots
        try:
            _, info = checked_path(self.paths, ref, roots)
            if requested_version is not None and requested_version != str(info.st_mtime_ns):
                raise HubError(409, '이미지가 변경되었습니다. 새로고침한 뒤 다시 확인하세요.')
            with open_record(self.paths, ref, info, roots) as handle:
                return {'header': image_header(handle, path.suffix.lower())}
        except FileNotFoundError as exc:
            raise HubError(404, '이미지 파일이 없습니다.') from exc

    def file_context(self, asset_id, ref=None):
        asset = self.catalog().asset(asset_id)
        file = next((item for item in asset.files if item['path'] == ref), None) if ref is not None else None
        if ref is not None and file is None:
            raise HubError(403, '선택한 애셋의 등록 파일이 아닙니다.')
        item = self.paths.media(ref) if file else self.paths.resolve(self.paths.rel(asset.folder))
        if not (item.is_file() if file else item.is_dir()):
            raise HubError(404, '파일 또는 폴더가 없습니다.')
        primary = None if file else next((candidate for candidate in asset.files if candidate['kind'] != 'support'), asset.files[0])
        return dict(absolute=str(item), relative=self.paths.rel(item), primary=primary,
                    unreal=sorted({link['path'] for link in asset.links}))


class Handler(BaseHTTPRequestHandler):
    server_version = 'GameAssetHub/1'

    def setup(self):
        self.request.settimeout(20)
        super().setup()

    def log_request(self, code='-', size='-'):
        if isinstance(code, int) and code >= 500:
            super().log_request(code, size)

    def send_common(self, status, content_type, length, **headers):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(length))
        self.send_header('Cache-Control', headers.pop('Cache_Control',
                         'no-cache' if status in (200, 206, 304) and 'ETag' in headers else 'no-store'))
        self.send_header('Content-Security-Policy', CSP)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('Referrer-Policy', 'no-referrer')
        for key, value in headers.items():
            self.send_header(key.replace('_', '-'), value)
        self.end_headers()

    def send_json(self, status, value, **headers):
        data = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        self.send_common(status, 'application/json; charset=utf-8', len(data), **headers)
        if self.command != 'HEAD':
            self.wfile.write(data)

    def check_client(self):
        req_host = self.headers.get('Host', '')
        origin = self.headers.get('Origin')
        fetch_site = self.headers.get('Sec-Fetch-Site')
        req_path = urlsplit(self.path).path
        top_nav = (self.command in ('GET', 'HEAD') and not req_path.startswith('/api/') and
                   self.headers.get('Sec-Fetch-Mode') == 'navigate' and
                   self.headers.get('Sec-Fetch-Dest') in ('document', None))
        if (self.client_address[0] not in ('127.0.0.1', '::1') or not _allowed_host(req_host, self.server.server_port) or
                origin not in (None, f'http://{req_host}', f'https://{req_host}') or
                (not top_nav and fetch_site in ('cross-site', 'same-site'))):
            raise HubError(403, '이 주소는 루프백에서만 사용할 수 있습니다.')
        if self.command in ('POST', 'DELETE') and self.headers.get('X-Asset-Hub') != '1':
            raise HubError(403, '허브에서 보낸 요청만 허용됩니다.')

    def length(self, maximum):
        lengths = self.headers.get_all('Content-Length', [])
        if self.headers.get('Transfer-Encoding') or len(lengths) != 1 or not re.fullmatch(r'[0-9]{1,12}', lengths[0]):
            raise HubError(411, '올바른 전송 길이가 필요합니다.')
        length = int(lengths[0])
        if length > maximum:
            raise HubError(413, '파일 또는 요청이 너무 큽니다.')
        if not length:
            raise HubError(400, '빈 요청은 처리할 수 없습니다.')
        return length

    def read_body(self):
        if self.headers.get_content_type() != 'application/json':
            raise HubError(415, 'JSON 요청이 필요합니다.')
        try:
            value = json.loads(self.rfile.read(self.length(256 * 1024)))
        except ValueError as exc:
            raise HubError(400, 'JSON 형식을 확인하세요.') from exc
        if not isinstance(value, dict):
            raise HubError(400, 'JSON 객체가 필요합니다.')
        return value

    def serve_file(self, path, attachment=False):
        try:
            file = path.open('rb')
        except (FileNotFoundError, IsADirectoryError, PermissionError) as exc:
            raise HubError(404, '파일이 없습니다.') from exc
        with file:
            info = os.fstat(file.fileno())
            size = info.st_size
            etag = f'"{info.st_mtime_ns:x}-{size:x}"'
            ext = path.suffix.lower()
            content_type = ('text/plain' if is_text(path) else TYPES.get(ext) or
                            mimetypes.guess_type(path.name)[0] or 'application/octet-stream')
            headers = {'ETag': etag, 'Accept_Ranges': 'bytes'}
            if attachment:
                headers['Content_Disposition'] = "attachment; filename*=UTF-8''" + quote(path.name)
            range_header = self.headers.get('Range')
            if self.headers.get('If-Range') not in (None, etag):
                range_header = None
            if self.headers.get('If-None-Match') == etag:
                self.send_common(304, content_type, 0, **headers)
                return
            start, end, status = 0, size - 1, 200
            if range_header:
                match = re.fullmatch(r'bytes=([0-9]{0,18})-([0-9]{0,18})', range_header)
                if match and match[1]:
                    start, end = int(match[1]), min(int(match[2]), end) if match[2] else end
                elif match and match[2]:
                    start = max(0, size - int(match[2]))
                else:
                    start = size
                if start > end:
                    self.send_common(416, content_type, 0, Content_Range=f'bytes */{size}', **headers)
                    return
                status = 206
                headers['Content_Range'] = f'bytes {start}-{end}/{size}'
            remaining = end - start + 1
            self.send_common(status, content_type, remaining, **headers)
            if self.command == 'HEAD':
                return
            if start:
                file.seek(start)
            while remaining and (block := file.read(min(remaining, CHUNK))):
                self.wfile.write(block)
                remaining -= len(block)

    def export_zip(self, hub, data):
        tools = hub.file_tools
        if not tools.zip_busy.acquire(blocking=False):
            raise HubError(409, '앞선 ZIP 내보내기가 진행 중입니다.')
        try:
            with tools.build_zip(hub.catalog(physical='file_paths' in data), data) as archive:
                length = archive.tell()
                archive.seek(0)
                self.send_common(200, 'application/zip', length,
                                 Content_Disposition='attachment; filename="AssetHub.zip"')
                shutil.copyfileobj(archive, self.wfile, CHUNK)
        finally:
            tools.zip_busy.release()

    def dispatch(self):
        try:
            self.check_client()
            updater = getattr(self.server, 'updater', None)
            path = urlsplit(self.path).path
            if path.startswith('/api/update'):
                if self.command in ('GET', 'HEAD') and path == '/api/update':
                    status = updater.status() if updater else dict(version=version(), auto=False, eligible=False,
                        error=getattr(self.server, 'update_disabled', ''), update=None)
                    self.send_json(200, status)
                    return
                if updater and self.command == 'POST':
                    body = self.read_body()
                    if path == '/api/update/heartbeat':
                        self.send_json(200, updater.heartbeat(body))
                        return
                    if path == '/api/update/auto':
                        self.send_json(200, updater.automatic(body.get('auto')))
                        return
                    if path == '/api/update/install':
                        self.send_json(202, updater.request())
                        return
                raise HubError(404, '주소를 찾을 수 없습니다.')
            if updater and self.command in ('POST', 'DELETE'):
                with updater.writing():
                    self.route()
            else:
                self.route()
        except HubError as exc:
            self.send_json(exc.status, {'error': str(exc)})
        except UpdateError as exc:
            self.send_json(409, {'error': str(exc)})
        except (ConnectionError, TimeoutError):
            return
        except ValueError:
            self.send_json(400, {'error': '요청 값 또는 데이터 형식이 올바르지 않습니다.'})
        except OSError as exc:
            self.log_error('Local file operation failed: %s', exc)
            self.send_json(500, {'error': '프로그램 설정을 읽거나 쓸 수 없습니다.'})

    def route(self):
        try:
            request = urlsplit(self.path)
            query = {k: v[0] for k, v in parse_qs(request.query, max_num_fields=16).items()}
            path = request.path
            hub = self.server.hub
            if self.command == 'DELETE':
                if path == '/api/thumb-cache':
                    self.send_json(200, {'removed': hub.thumbs.clear_thumbs()})
                elif path == '/api/review-attachment':
                    self.send_json(200, hub.change_attachment(query, delete=True))
                else:
                    raise HubError(404, '주소를 찾을 수 없습니다.')
            elif self.command == 'POST':
                if path == '/api/thumb':
                    if self.headers.get_content_type() != 'image/png':
                        raise HubError(415, 'PNG 요청이 필요합니다.')
                    ref, stamp = query.get('path'), query.get('v')
                    if not stamp:
                        raise HubError(400, '원본 버전을 지정하세요.')
                    _, _, key = hub.thumb_source(ref, stamp, write=True)
                    length = self.length(MAX_THUMB)
                    data = self.rfile.read(length)
                    with hub.thumbs.lock:
                        _, _, current = hub.thumb_source(ref, stamp, write=True)
                        if key != current:
                            raise HubError(409, '원본이 변경되었습니다. 새로고침하세요.')
                        if len(data) != length or not hub.thumbs.put_thumb(key, data, valid_png):
                            raise HubError(400, '올바른 썸네일 PNG를 전송하세요.')
                    self.send_json(201, {'cached': True})
                elif path == '/api/review':
                    record, counts = hub.save_review(self.read_body())
                    self.send_json(200, public_review(record), X_Asset_Hub_Unsent_Count=str(counts['unsent_count']),
                                   X_Asset_Hub_Pending_Count=str(counts['pending_count']),
                                   X_Asset_Hub_Inbox_Count=str(counts['inbox_count']),
                                   X_Asset_Hub_Inbox_Waiting_Count=str(counts['inbox_waiting_count']),
                                   X_Asset_Hub_Inbox_Reviewed_Count=str(counts['inbox_reviewed_count']),
                                   X_Asset_Hub_Inbox_Sendable_Count=str(counts['inbox_sendable_count']),
                                   X_Asset_Hub_Inbox_Delivered_Count=str(counts['inbox_delivered_count']),
                                   X_Asset_Hub_Badge_Count=str(counts['badge_count']))
                elif path == '/api/ai/send':
                    self.send_json(200, hub.ai_send(self.read_body()))
                elif path == '/api/review-inbox':
                    body = self.read_body()
                    items = body.get('items')
                    if items is None and 'asset_ids' in body:
                        ids = body.get('asset_ids')
                        if not isinstance(ids, list):
                            raise HubError(400, '애셋 목록 형식을 확인하세요.')
                        fields = {key: body[key] for key in (*REQUEST_FILE_FIELDS, *REQUEST_CHOICE_FIELDS) if key in body}
                        items = [dict(asset_id=item, summary=body.get('summary', ''), **fields) for item in ids]
                    self.send_json(200, hub.request_reviews(items))
                elif path == '/api/review-inbox/dismiss':
                    self.send_json(200, hub.dismiss_review_requests(self.read_body()))
                elif path == '/api/reviews/batch':
                    self.send_json(200, hub.batch_reviews(self.read_body()))
                elif path == '/api/reviews/export':
                    self.send_json(200, hub.export_reviews(self.read_body()))
                elif path in ('/api/collections', '/api/saved-filters'):
                    data = self.read_body()
                    kind = 'collections' if path == '/api/collections' else 'filters'
                    catalog = hub.catalog() if kind == 'collections' and data.get('op') == 'add' else None
                    self.send_json(200, hub.organization.change(kind, data, catalog))
                elif path == '/api/export-zip/preview':
                    data = self.read_body()
                    report, _ = hub.file_tools.zip_plan(hub.catalog(physical='file_paths' in data), data)
                    self.send_json(200, report)
                elif path == '/api/export-zip':
                    self.export_zip(hub, self.read_body())
                elif path == '/api/duplicates':
                    data = self.read_body()
                    busy = hub.file_tools.duplicate_busy
                    if not busy.acquire(blocking=False):
                        raise HubError(409, '앞선 중복 검사가 진행 중입니다.')
                    try:
                        self.send_json(200, hub.file_tools.duplicates(hub.catalog(physical='file_paths' in data), data))
                    finally:
                        busy.release()
                elif path == '/api/upload':
                    if self.headers.get_content_type() != 'application/octet-stream':
                        raise HubError(415, '바이너리 파일 요청이 필요합니다.')
                    self.send_json(201, hub.upload(query, self.rfile, self.length(MAX_UPLOAD)))
                elif path == '/api/save-markup':
                    self.send_json(201, hub.save_attachment(query, self.rfile, self.length(MAX_IMAGE),
                                                            self.headers.get_content_type()))
                elif path == '/api/save-image':
                    status = 200 if query.get('mode') == 'overwrite' else 201
                    self.send_json(status, hub.save_image(query, self.rfile, self.length(MAX_IMAGE),
                                                         self.headers.get_content_type()))
                elif path == '/api/review-attachment':
                    self.send_json(200, hub.change_attachment(self.read_body()))
                elif path == '/api/action':
                    self.send_json(200, hub.action(self.read_body()))
                else:
                    raise HubError(404, '주소를 찾을 수 없습니다.')
            elif path in STATIC:
                self.serve_file(HOME / 'static' / STATIC[path])
            elif path == '/api/file' or path.startswith('/api/file/'):
                ref = query.get('path') if path == '/api/file' else unquote(path.removeprefix('/api/file/'))
                file = hub.paths.media(ref)
                if file.suffix.lower() not in FILES and not is_text(file):
                    raise HubError(403, '이 파일 형식은 제공하지 않습니다.')
                self.serve_file(file, file.suffix.lower() not in BROWSER_MEDIA)
            elif path in ('/api/text', '/api/audio-info'):
                file = hub.paths.media(query.get('path'))
                if not (is_text(file) if path == '/api/text' else file.suffix.lower() in AUDIO):
                    raise HubError(403, '이 파일 형식은 제공하지 않습니다.')
                if not file.is_file():
                    raise HubError(404, '파일이 없습니다.')
                if path == '/api/text':
                    self.send_json(200, text_preview(file))
                else:
                    self.send_json(200, {'pcm': pcm_wave_header(file) if file.suffix.lower() == '.wav' else None})
            elif path in ('/api/image-info', '/api/image-meta'):
                self.send_json(200, hub.image_info(query.get('path'), query.get('version')))
            elif path == '/api/tree':
                self.send_json(200, hub.tree())
            elif path == '/api/review-picture':
                ref = query.get('path')
                relative_parts(ref)
                file = hub.browser().files.get(ref)
                if file is None:
                    raise HubError(404, '보관함에서 검토 파일을 찾지 못했습니다.')
                self.send_json(200, file)
            elif path == '/api/folder-filter-index':
                self.send_json(200, [dict(path=file['path'], folder=file['folder'], kind=file['kind'],
                                          asset_id=file['asset_id'], stages=file['stages'])
                                     for file in hub.browser().files.values()])
            elif path == '/api/folder':
                mode = query.get('recursive', '0')
                if mode not in ('0', '1'):
                    raise HubError(400, '하위 폴더 범위를 확인하세요.')
                self.send_json(200, hub.browser().folder(query.get('path', ''), mode == '1', hub.reviews(), hub.thumbs.keys()))
            elif path == '/api/recent':
                limit = query.get('limit', '80')
                if not re.fullmatch(r'[0-9]{1,3}', limit) or not 1 <= int(limit) <= 500:
                    raise HubError(400, '최근 수정 파일 수는 1~500으로 입력하세요.')
                self.send_json(200, hub.browser().recent(int(limit), query.get('kind'), query.get('root'),
                                                        hub.reviews(), hub.thumbs.keys()))
            elif path == '/api/thumb':
                data = hub.thumbnail(query.get('path'), query.get('v'))
                if data is None:
                    self.send_common(204, 'image/png', 0)
                else:
                    self.send_common(200, 'image/png', len(data), Cache_Control='public, max-age=3600')
                    if self.command != 'HEAD':
                        self.wfile.write(data)
            elif path == '/api/blend-preview':
                glb_path = hub.blend_preview_glb(query.get('path'), query.get('v'))
                self.serve_file(glb_path)
            elif path == '/api/organization':
                self.send_json(200, hub.organization.read())
            elif path == '/api/config':
                self.send_json(200, hub.config())
            elif path == '/api/file-context':
                self.send_json(200, hub.file_context(query.get('id'), query.get('path')))
            elif path == '/api/catalog/signature':
                with hub.review_transaction():
                    path = hub.review_path(read=True)
                    revision = path.stat().st_mtime_ns if path.exists() else None
                    counts = review_counts(hub.read_reviews())
                self.send_json(200, {**catalog_signature(hub.paths), **counts, 'review_revision': str(revision)})
            elif path == '/api/assets':
                catalog = hub.catalog(refresh=query.get('refresh') != '0')
                reviews = hub.reviews()
                self.send_json(200, dict(assets=[a.summary(reviews.get(a.id, {})) for a in catalog.assets.values()],
                                         counts=catalog.counts(), folder_tree=catalog.folder_tree, signature=catalog.signature,
                                         ue_sync=catalog.sync_status, warnings=catalog.warnings, **hub.config(),
                                         **review_counts(reviews)))
            elif path == '/api/asset':
                asset_id = query.get('id')
                self.send_json(200, hub.catalog().detail(asset_id, hub.reviews().get(asset_id, {})))
            elif path == '/api/ai/status':
                self.send_json(200, hub.ai_status())
            elif path == '/api/ai/mcp-config':
                self.send_json(200, hub.mcp_configs)
            elif path == '/api/reviews':
                reviews = hub.reviews()
                rows = hub.review_rows(query.get('status', 'pending'), reviews=reviews, include_choice=True)
                self.send_json(200, dict(reviews=rows, **review_counts(reviews)))
            elif path == '/api/review-inbox':
                reviews = hub.reviews()
                self.send_json(200, dict(items=hub.review_inbox_rows(query.get('scope', 'all'), reviews=reviews),
                                         **review_counts(reviews)))
            elif path == '/api/reviews/pending':
                self.send_json(200, {k: public_review(v) for k, v in sorted(hub.reviews().items())
                                     if v.get('status') == 'changes' and review_request_state(v) != 'waiting'})
            elif path == '/api/reviews/handoff':
                self.send_json(200, hub.review_handoff(query.get('status', 'changes'), query.get('id')))
            elif path == '/api/review':
                record = hub.reviews().get(query.get('id'))
                self.send_json(200, public_review(record) if record is not None else {})
            elif path == '/api/ue-sync':
                catalog = hub.catalog(refresh=True)
                self.send_json(200, dict(status=catalog.sync_status, content_paths_present=catalog.sync_status in ('ready', 'invalid'),
                                         assets={a.id: a.links for a in catalog.assets.values() if a.links}, warnings=catalog.warnings))
            else:
                raise HubError(404, '주소를 찾을 수 없습니다.')
        except HubError as exc:
            self.send_json(exc.status, {'error': str(exc)})
        except (ConnectionError, TimeoutError):
            return
        except ThumbnailLocationError:
            self.send_json(403, {'error': '썸네일 캐시는 실제 저장소 폴더여야 합니다.'})
        except ValueError:
            self.send_json(400, {'error': '요청 값 또는 데이터 형식이 올바르지 않습니다.'})
        except OSError as exc:
            self.log_error('Local file operation failed: %s', exc)
            self.send_json(500, {'error': '프로젝트 파일을 읽거나 쓸 수 없습니다. 실행 창을 확인하세요.'})

    do_GET = do_HEAD = do_POST = do_DELETE = dispatch


def create_server(repo, port=8765, config=None, *, config_path=None, state_override=None, title_override=None,
                  exact_port=False):
    hub = Hub(Paths(repo, config), config_path, state_override=state_override, title_override=title_override)
    stop = min(port + (1 if exact_port else 32), 65536) if port else 1
    for candidate in range(port, stop):
        try:
            server = ThreadingHTTPServer(('127.0.0.1', candidate), Handler)
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE and getattr(exc, 'winerror', None) != 10048:
                raise
        else:
            server.hub = hub
            return server
    raise OSError('사용 가능한 루프백 포트를 찾을 수 없습니다.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dir', type=Path, help='Browse one directory without loading a config file')
    parser.add_argument('--port', type=int, default=8765, help='Starting port (0: choose an ephemeral port)')
    parser.add_argument('--no-browser', action='store_true', help='Do not open the browser')
    parser.add_argument('--repo-root', type=Path, help='Override the project root for configured paths')
    parser.add_argument('--config', type=Path, help='Load this config file instead of discovering it')
    parser.add_argument('--state-dir', help='Override the state directory (absolute or project-relative)')
    parser.add_argument('--title', help='Override the display title')
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error('--port must be in 0–65535')
    if args.dir is not None and (args.config is not None or args.repo_root is not None):
        parser.error('--dir cannot be combined with --config or --repo-root')
    try:
        cwd = Path.cwd()
        config_path = args.config
        if args.dir is not None:
            repo, config = args.dir, {}
        else:
            if config_path is None:
                config_path = next((folder / 'hub_config.json' for folder in (args.repo_root or cwd, HOME)
                                    if (folder / 'hub_config.json').is_file()), None)
            config = read_json(config_path) if config_path is not None else {}
            if not isinstance(config, dict):
                raise ValueError('hub_config.json must contain a JSON object.')
            repo = args.repo_root or (config_path.resolve().parent if config_path is not None else cwd)
            if (args.repo_root is None and args.config is None and config_path == HOME / 'hub_config.json'
                    and LEGACY_LIBRARIES.keys() & config.keys() and not (HOME / '.git').exists()):
                repo = next((folder for folder in HOME.parents if (folder / '.git').exists()), HOME)
        if not repo.is_dir():
            raise ValueError(f'Asset directory does not exist: {repo}')
        config = cli_overrides(config, args.state_dir, args.title)
        config_path = config_path.resolve() if config_path else None
        ipc = os.environ.get('ASSETHUB_SUPERVISED')
        if ipc is None:
            paths = Paths(repo, config)
            protected = [paths.state_dir, paths.legacy_review_dir, *(root for root in paths.read_roots if root != HOME)]
            launch = ['--port', str(args.port), '--dir' if args.dir is not None else '--repo-root', str(paths.repo)]
            if config_path is not None:
                protected.append(config_path)
                launch += ['--config', str(config_path)]
            if args.state_dir is not None:
                launch += ['--state-dir', str(paths.state_dir)]
            if args.title is not None:
                launch += ['--title', args.title]
            if hasattr(signal, 'SIGBREAK'):
                signal.signal(signal.SIGBREAK, signal.default_int_handler)
            return supervise(launch, paths.state_dir, protected, not args.no_browser)
        server = create_server(repo, args.port, config, config_path=config_path, state_override=args.state_dir,
                               title_override=args.title, exact_port=os.environ.get('ASSETHUB_FIXED_PORT') == '1')
    except (HubError, OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f'GameAssetHub: {exc}\n')
    restart = False
    with server:
        if hasattr(signal, 'SIGBREAK'):
            signal.signal(signal.SIGBREAK, signal.default_int_handler)
        handoff = Path(ipc)

        def queue_restart(release):
            nonlocal restart
            write_object(handoff / 'install.json', release)
            restart = True
            server.shutdown()

        state = UpdateState(server.hub.paths.state_dir)
        if os.environ.get('ASSETHUB_UPDATES_DISABLED') == '1':
            server.update_disabled = state.data.get('error') or '이전 버전으로 실행 중입니다. 설치 상태를 확인해 주세요.'
        else:
            server.updater = UpdateWorker(state, queue_restart)
            Thread(target=server.updater.run, daemon=True).start()
        write_object(handoff / 'ready.json', dict(port=server.server_port, version=state.current, title=server.hub.paths.title))

        def watch_supervisor():
            os.read(sys.stdin.fileno(), 1)
            server.shutdown()

        Thread(target=watch_supervisor, daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return UPDATE_EXIT if restart else 0


if __name__ == '__main__':
    raise SystemExit(main())
