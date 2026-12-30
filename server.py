"""GameAssetHub: browse and review local asset files with Python 3.11+."""

import argparse
from base64 import b64decode, b64encode
import codecs
from concurrent.futures import Future
from contextlib import ExitStack, contextmanager, suppress
from datetime import datetime, timezone
from hashlib import blake2b, sha256
import gzip
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import ipaddress
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
from threading import BoundedSemaphore, Lock, RLock, Thread
import time
from urllib.parse import parse_qs, quote, unquote, urlsplit
import zlib

from ai_bridge import (AIBridge, ATTACHMENT_LABELS, LineLeft, OutcomeUnknown, STATUS_LABELS, build_line, build_prompt,
                       choice_lines, question_lines)
from batch_tools import FileTools, Organization, checked_location, checked_path, open_record, version as file_version
from catalog import (AUDIO, BROWSER_MEDIA, EFFECTS, FILES, IMAGES, IMAGE_SOURCES, INGEST, MODELS, VIDEO_TYPES,
                     LEGACY_LIBRARIES, Catalog, DiskInventory, FolderBrowser, HubError, Paths, is_text, read_json,
                     relative_parts, visible_ref)
from hub_config import (DashboardDoor, Notifier, PhoneDoor, PhoneError, cli_overrides, forwarded, from_own_device, mcp_snippets, phone_off,
                        phone_on, phone_state, project_identity)
from hub_i18n import LOCALES, msg, said
from hub_update import (CORE, UPDATE_EXIT, UpdateError, UpdateState, UpdateWorker, program_file, show_on_screen, supervise, take_alone, update_issue,
                        version, write_object)
from image_headers import PNG_COLORS, image_header
from index_cache import IndexCache, MISS
from language_packs import MAX_PLUGIN_ZIP, LanguagePacks, PluginStore
from review_rounds import (ANSWERED_STATUSES, DELIVERABLE, FOLDED, IMAGE_REF, QUESTION, SENDABLE, add_delivery, add_to_delivery,
                           answer_kind, answer_time, answered_after_request, answer_options, attachment_snapshots, confirm_delivery,
                           change_drafts, decision, deliveries, delivery_state, drafts_follow, drafts_of, inbox_state, is_question,
                           keep_deliveries, last_sent, lines_left, next_delivery, note_label, other_attempts, overdue_answers, page_drafts,
                           page_review, public_review, public_sent, question_fields, receipt, request_files, request_focus,
                           review_result, round_state, unconfirmed_answers, without_drafts)
from thumbnails import (BLEND_THUMB_RENDERER, MAX_THUMB, ThumbnailCache, ThumbnailLocationError,
                        extract_blend_preview, glb_key, thumb_key)

HOME = Path(__file__).resolve().parent
STATUSES = STATUS_LABELS.keys()
PENDING_STATUSES = frozenset(('changes', 'hold'))
REVIEW_FILE = '.asset_hub_reviews.json'
SETTINGS_FILE = 'settings.json'
TASTE_LOG = 'taste_log.jsonl'
TASTE_WRITE_WARNING = msg('the_review_was_saved_but_the_preference')
TASTE_PICTURE_REF = re.compile(r'\[\[image:([^\]\r\n]+)\]\]')
CHOICE_FIELDS = ('picked', 'other', 'reason', 'option_notes', 'other_checked', 'used_precheck')
REQUEST_CHOICE_FIELDS = ('question', 'options', 'recommended')
REQUEST_FILE_FIELDS = ('file', 'files')
MAX_REQUEST_FILES = 32
MAX_CAPTION = 24
MAX_DESCRIPTION = 600
OPTION_KEY = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,15}')
QUESTION_ID = re.compile(r'[a-z0-9][a-z0-9_-]{0,47}')
MAX_QUESTIONS = 8
MAX_QUESTION_OPTIONS = 6
MAX_QUESTION_CASES = 3
MAX_QUESTION_FILES = 8
MAX_QUESTION_NOTES = 4000
# The longest text of each part of a question. Only the summary may have several lines.
QUESTION_LIMITS = {'category': 12, 'question': 40, 'summary': 400, 'label': 60, 'good': 60, 'bad': 60, 'game': 100, 'does': 100, 'fails': 100,
                   'url': 100, 'group_title': 40, 'asker': 30, 'reason': 200}
QUESTION_ANSWER_FIELDS = {'project', 'asset_id', 'picked', 'other_checked', 'notes', 'used_precheck', 'base_updated_at', 'base_requested_at', 'drafts'}
QUESTION_DRAFT_FIELDS = {'picked': list, 'other_checked': bool, 'notes': str, 'used_precheck': bool}
DRAFT_FIELDS = {**QUESTION_DRAFT_FIELDS, 'status': str, 'decided': bool, 'other': str, 'reason': str, 'option_notes': dict,
                'tags': list, 'pending_tag': str}
# A draft in the store: what is in the form, and the round and the answer it was written for. `static/review-drafts.js` writes it.
DRAFT_KEYS = {'key', 'seq', 'at', 'requested_at', 'answered_at', 'answer', 'label', 'used', 'attachments'}
MAX_DRAFT = 64 * 1024
MAX_DRAFTS = 50
ATTACHMENT_EXT = {'image/png': '.png', 'image/jpeg': '.jpg', 'image/webp': '.webp'}
OVERWRITE_TYPES = {**{ext: mime for mime, ext in ATTACHMENT_EXT.items()}, '.jpeg': 'image/jpeg'}
# The page has a path of its own: Android tells installed web apps on one computer apart by path, not by port.
APP_PATH = '/assethub/'
STATIC = {APP_PATH: 'index.html', '/style.css': 'style.css', '/app.js': 'app.js',
          '/theme-christmas.css': 'theme-christmas.css', '/christmas.js': 'christmas.js',
          '/i18n.js': 'i18n.js', '/connection.js': 'connection.js',
          '/viewer.js': 'viewer.js', '/viewer-controls.js': 'viewer-controls.js', '/model-assets.js': 'model-assets.js',
          '/fbx-animation.js': 'fbx-animation.js', '/uv-view.js': 'uv-view.js', '/uv-layout.js': 'uv-layout.js',
          '/review-media.js': 'review-media.js', '/image-studio.js': 'image-studio.js', '/image-inspect.js': 'image-inspect.js',
          '/media-text.js': 'media-text.js', '/actions-menu.js': 'actions-menu.js', '/catalog-query.js': 'catalog-query.js',
          '/batch-tools.js': 'batch-tools.js', '/download.js': 'download.js', '/studio-browser.js': 'studio-browser.js',
          '/review-round.js': 'review-round.js', '/review-drafts.js': 'review-drafts.js', '/question-form.js': 'question-form.js', '/review-result.js': 'review-result.js', '/dom-sync.js': 'dom-sync.js',
          '/studio-stage.js': 'studio-stage.js', '/studio-inspector.js': 'studio-inspector.js',
          '/thumb-renderer.js': 'thumb-renderer.js', '/image-crop.js': 'image-crop.js',
          '/fxrec.js': 'fxrec.js', '/effect-player.js': 'effect-player.js', '/flipbook.js': 'flipbook.js',
          '/audio-player.js': 'audio-player.js', '/audio-view.js': 'audio-view.js',
          '/review-attachments.js': 'review-attachments.js', '/ai-delivery.js': 'ai-delivery.js',
          '/review-inbox.js': 'review-inbox.js', '/updates.js': 'updates.js',
          '/mobile.css': 'mobile.css', '/mobile.js': 'mobile.js', '/touch.js': 'touch.js',
          '/manifest.webmanifest': 'app-manifest.json', '/sw.js': 'sw.js',
          '/phone-setup.js': 'phone-setup.js', '/qr.js': 'qr.js', '/notifications.js': 'notifications.js',
          '/plugins.js': 'plugins.js', '/plugin-bridge.js': 'plugin-bridge.js',
          '/plugin-settings.js': 'plugin-settings.js', '/plugin-frame.js': 'plugin-frame.js',
          '/daylight-interior.hdr': 'daylight-interior.hdr',
          **{f'/locales/{lang}.json': f'locales/{lang}.json' for lang in LOCALES}}
TYPES = {'.js': 'text/javascript; charset=utf-8', '.wav': 'audio/wav', '.ogg': 'audio/ogg', '.mp3': 'audio/mpeg',
         '.flac': 'audio/flac', '.glb': 'model/gltf-binary', '.gltf': 'model/gltf+json',
         '.obj': 'text/plain', '.mtl': 'text/plain', '.fbx': 'application/octet-stream', '.tga': 'image/x-tga',
         '.hdr': 'application/octet-stream', '.json': 'application/json; charset=utf-8',
         **VIDEO_TYPES, **OVERWRITE_TYPES}
CSP = ("default-src 'self'; script-src 'self' https://esm.sh; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' blob: data:; media-src 'self' blob:; connect-src 'self' https://esm.sh data: blob:; "
       "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors ")
# What a person sees who opens an address that has no page or is not open to them.
REFUSAL = '''<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>GameAssetHub</title><style>:root {{color-scheme:light dark;font:16px/1.6 "Segoe UI",system-ui,sans-serif}}
body {{min-height:90dvh;margin:0;padding:24px;display:grid;place-content:center;justify-items:center;gap:20px;text-align:center;word-break:keep-all}}
p {{max-width:420px;margin:0}} a {{padding:11px 22px;border-radius:10px;background:#5059d5;color:#fff;font-weight:700;text-decoration:none}}</style></head>
<body><p>{text}</p><a href="{home}">{link}</a></body></html>'''
# A plugin frame has an origin of its own and no network at all; its files arrive by message.
PLUGIN_CSP = ("sandbox allow-scripts; default-src 'none'; script-src 'sha256-{}' blob:; worker-src blob:; "
              "style-src 'unsafe-inline'; img-src blob: data:; media-src blob: data:; font-src blob: data:; "
              "base-uri 'none'; form-action 'none'; frame-ancestors ")
# What another device may do: look, answer and deliver reviews, and keep its own collections and searches.
# Whatever is not listed works only on the PC that runs the hub.
FROM_AFAR = {
    'GET': {'/api/build', '/api/update', '/api/plugins', '/api/plugins/bundle', '/api/plugins/allowed', '/api/plugins/file', '/api/file',
            '/api/text', '/api/audio-info', '/api/image-info', '/api/image-meta', '/api/tree', '/api/review-picture',
            '/api/folder-filter-index', '/api/folder', '/api/recent', '/api/thumb', '/api/blend-preview', '/api/organization',
            '/api/config', '/api/settings/languages', '/api/catalog/signature', '/api/assets', '/api/asset', '/api/ai/status',
            '/api/reviews', '/api/review-inbox', '/api/review-queue', '/api/review-deliveries', '/api/reviews/pending',
            '/api/reviews/handoff', '/api/review', '/api/engine-sync', '/api/notifications', '/api/notifications/waiting'},
    'POST': {'/api/update/heartbeat', '/api/review', '/api/review/draft', '/api/review/round', '/api/reviews/batch', '/api/reviews/export', '/api/review-inbox/dismiss',
             '/api/ai/send', '/api/save-markup', '/api/review-attachment', '/api/plugins/tags', '/api/collections', '/api/saved-filters',
             '/api/notifications/key', '/api/notifications/device', '/api/notifications/test'},
    'DELETE': {'/api/review-attachment', '/api/notifications/device'}}
APP_ICONS = ('/icon-192.png', '/icon-512.png', '/icon-maskable.png', '/apple-touch-icon.png', '/badge-96.png')
SMALL_WIDTHS = {'320', '1440'}
MAX_SMALL_PICTURES = 48 * 1024**2
MAX_REQUESTS = 64
CHUNK = 256 * 1024
MAX_UPLOAD = 2 * 1024**3
MAX_IMAGE = 40 * 1024**2
MAX_TEXT = 256 * 1024
# How much of a refused request is still taken in, and for how many seconds. More than the largest picture.
DISCARD_BYTES = 64 * 1024**2
DISCARD_SECONDS = 5
BLEND_PREVIEW_TIMEOUT = 30
RESERVED = re.compile(r'(?i)(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[0-9¹²³]|LPT[0-9¹²³])')
TARGETS = {'root': '', 'concept': 'Concept', 'work': 'Work', 'render': 'Renders', 'export': 'Export', 'audio': 'Import'}
LOCAL_HOSTNAMES = frozenset(filter(None, ('127.0.0.1', 'localhost', socket.gethostname().lower())))


def plugin_frame():
    # HTML parsing turns CRLF into LF before the browser hashes an inline script.
    script = (HOME / 'static/plugin-frame.js').read_bytes().replace(b'\r\n', b'\n')
    page = b'<!doctype html><html><head><meta charset="utf-8"></head><body><script>' + script + b'</script></body></html>'
    return page, PLUGIN_CSP.format(b64encode(sha256(script).digest()).decode('ascii'))


def build_token():
    # Source checkouts can change without a VERSION bump. Exclude docs and project data.
    names = {name for name in CORE if name.endswith('.py') or name == 'VERSION'}
    names.update(file.relative_to(HOME).as_posix() for file in (HOME / 'static').rglob('*')
                 if file.is_file() and program_file(file.relative_to(HOME).as_posix()))
    digest = blake2b(digest_size=16)
    for name in sorted(names):
        try:
            content = (HOME / name).read_bytes()
        except FileNotFoundError:
            continue
        digest.update(f'{name}\0{len(content)}\0'.encode())
        digest.update(content)
    return digest.hexdigest()


STARTED_BUILD = build_token()


def names_this_pc(host, port):
    try:
        place = urlsplit(f'//{host}')
        return place.port in (None, port) and (place.hostname in LOCAL_HOSTNAMES or ipaddress.ip_address(place.hostname or '').is_loopback)
    except ValueError:
        return False


def safe_name(name):
    if (not isinstance(name, str) or not name or '/' in name or '\\' in name or ':' in name or
            name in ('.', '..') or any(ord(c) < 32 for c in name)):
        raise HubError(403, msg('an_upload_name_cannot_include_a_path'))
    name = re.sub(r'[^\w .()\[\]-]', '_', name).strip(' .')
    stem, ext = os.path.splitext(name)
    stem = stem[:100].rstrip(' .')
    if not stem or len(ext) > 12:
        raise HubError(400, msg('check_the_file_name'))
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
        raise HubError(404, msg('blender_was_not_found_check_blender_exe'))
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
    raise HubError(404, msg('blender_was_not_found_check_the_official'))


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
                raise HubError(400, msg('the_picture_has_too_many_pixels'))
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
            # What stands after the end is not part of the picture, and a browser leaves it alone too.
            return stream.eof and decoded == expected and size == 0
        offset = end + 4
    return False


def valid_jpeg(data):
    # Phones append their own data after the picture (Samsung ends a photo with 'SEFT'), so the end marker need not be last.
    last = data.rfind(b'\xff\xd9')
    if not data.startswith(b'\xff\xd8\xff') or last < 0:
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
        if size < 2 or end >= last:
            return False
        if marker in (0xc0, 0xc1, 0xc2):
            frame = size >= 11 and all(struct.unpack_from('>HH', data, offset + 4))
        if marker == 0xda:
            return frame and size >= 8
        offset = end
    return False


def webp_picture(data, offset, end, frames=True):
    """Whether whole chunks fill data[offset:end] and hold a picture. An animation holds it in its frames."""
    picture = False
    while offset + 8 <= end:
        kind, size = struct.unpack_from('<4sI', data, offset)
        start = offset + 8
        offset = start + size + (size & 1)
        if offset > end:
            return False
        if kind == b'VP8 ' and size > 10 and data[start+3:start+6] == b'\x9d\x01\x2a':
            picture = True
        elif kind == b'VP8L' and size > 5 and data[start] == 0x2f:
            picture = True
        elif kind == b'ANMF' and frames:
            # 16 bytes place and time the frame. A frame holds no frames.
            if not webp_picture(data, start + 16, start + size, frames=False):
                return False
            picture = True
    return picture and offset == end


def valid_webp(data):
    if len(data) < 20 or data[:4] != b'RIFF' or data[8:12] != b'WEBP':
        return False
    # The RIFF size says where the picture ends. A file may go on after that, but never stop before it.
    end = 8 + struct.unpack_from('<I', data, 4)[0]
    return end <= len(data) and webp_picture(data, 12, end)


IMAGE_VALIDATORS = {'image/png': valid_png, 'image/jpeg': valid_jpeg, 'image/webp': valid_webp}


def image_type(data):
    """The stored type the first bytes claim, or None. That type's validator decides whether the rest holds up."""
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    return None


def image_upload(body, length, content_type=None):
    """The uploaded picture, checked as content_type or else as what its own bytes say it is."""
    data = body.read(length)
    if len(data) != length:
        raise HubError(400, msg('the_picture_is_damaged_or_cut_off'))
    content_type = content_type or image_type(data)
    if content_type is None:
        raise HubError(415, msg('only_png_jpeg_and_webp_images_can'))
    if not IMAGE_VALIDATORS[content_type](data):
        raise HubError(400, msg('the_picture_is_damaged_or_cut_off'))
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
    raise HubError(409, msg('there_are_too_many_files_with_the'))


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
        raise HubError(415, msg('only_utf_8_or_utf_16_documents')) from exc
    if '\0' in text:
        raise HubError(415, msg('binary_documents_cannot_be_previewed_open_the'))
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


def names_question(asset_id):
    return isinstance(asset_id, str) and asset_id.startswith(QUESTION)


def validate_request_files(entry, available, resolve_ref, limit=MAX_REQUEST_FILES):
    file, files = entry.get('file'), entry.get('files')
    if file is not None:
        if files is not None:
            raise HubError(400, msg('specify_either_file_or_files_not_both'))
        files = [{'path': file, 'caption': ''}]
    if files is None:
        return []
    # `caption` is the line on the file's card, `description` what the preview says about it.
    if not isinstance(files, list) or len(files) > limit:
        raise HubError(400, msg('specify_no_more_than_review_files', p1=limit))
    registered = {os.path.normcase(f['path']): f['path'] for f in available} if files else {}
    frames, seen = [], set()
    for item in files:
        if not isinstance(item, dict) or not {'path', 'caption'} <= item.keys() <= {'path', 'caption', 'description'}:
            raise HubError(400, msg('enter_a_path_and_caption_for_each'))
        path, caption, description = item['path'], item['caption'], item.get('description', '')
        if not isinstance(path, str) or not path.strip() or len(path) > 4096:
            raise HubError(400, msg('check_the_review_file_path'))
        if not isinstance(caption, str) or len(caption) > MAX_CAPTION or caption and caption.splitlines() != [caption]:
            raise HubError(400, msg('keep_the_caption_to_one_short_line', p1=MAX_CAPTION))
        if not isinstance(description, str) or len(description) > MAX_DESCRIPTION:
            raise HubError(400, msg('use_up_to_characters_for_the_description', p1=MAX_DESCRIPTION))
        if resolve_ref:
            key = resolve_ref(path)
        else:
            relative_parts(path)
            key = os.path.normcase(path)
        if not (canonical := registered.get(key)):
            raise HubError(400, msg('the_review_file_is_not_in_the', p1=path))
        if canonical in seen:
            raise HubError(400, msg('review_file_listed_twice', p1=path))
        seen.add(canonical)
        frames.append(dict(path=canonical, caption=caption.strip(), description=description.strip()))
    return frames


def request_choice(data):
    fields = {key: data[key] for key in REQUEST_CHOICE_FIELDS if key in data}
    question = fields.get('question', '')
    if not isinstance(question, str) or len(question) > 2000:
        raise HubError(400, msg('review_questions_can_be_up_to_2'))
    keys = set()
    if 'options' in fields:
        options = fields['options']
        if not isinstance(options, list) or not 2 <= len(options) <= 8:
            raise HubError(400, msg('enter_2_to_8_options'))
        for option in options:
            if not isinstance(option, dict) or option.keys() - {'result'} != {'key', 'label'}:
                raise HubError(400, msg('enter_a_key_and_name_for_each'))
            if option.get('result', 'approved') not in ('approved', 'changes'):
                raise HubError(400, msg('an_option_result_is_approved_or_changes'))
            key, label = option['key'], option['label']
            if (not isinstance(key, str) or not OPTION_KEY.fullmatch(key) or key in keys or key == 'other' or
                    not isinstance(label, str) or not label.strip() or len(label) > 500):
                raise HubError(400, msg('check_option_keys_letters_digits_or_up'))
            keys.add(key)
    if 'recommended' in fields:
        recommended = recommended_keys(fields['recommended'])
        if (not isinstance(recommended, list) or len(recommended) > len(keys) or
                any(not isinstance(key, str) or key not in keys for key in recommended) or
                len(set(recommended)) != len(recommended)):
            raise HubError(400, msg('recommendations_must_contain_option_keys_only_without'))
        fields['recommended'] = recommended
    return fields


def question_text(entry, name, where, *, optional=False, several_lines=False):
    """This text of a question as it is stored. One that does not fit is refused, never cut."""
    value, limit = entry.get(name, '' if optional else None), QUESTION_LIMITS[name]
    if (not isinstance(value, str) or not optional and not value.strip() or len(value) > limit or
            not several_lines and len(value.strip().splitlines()) > 1):
        raise HubError(400, msg('question_text_does_not_fit' if several_lines else 'question_line_does_not_fit',
                                p1=f'{where}.{name}' if where else name, p2=limit))
    return value.strip()


def web_link(value):
    """Whether this address opens a web page over HTTPS, and shows where it leads."""
    if any(char.isspace() or not char.isprintable() or char == '\\' for char in value):
        return False
    try:
        parts = urlsplit(value)
        return parts.scheme == 'https' and bool(parts.hostname) and parts.username is None and (parts.port or 443) > 0
    except ValueError:
        return False


def question_request(entry):
    """The stored form of one question, without its files and its group. Whatever does not fit refuses it."""
    fields = {'id', 'category', 'question', 'summary', 'options', 'recommended', 'multiple', 'cases', 'files', 'replaces'}
    if not isinstance(entry, dict) or entry.keys() - fields:
        raise HubError(400, msg('check_the_question_format'))
    name, multiple = entry.get('id'), entry.get('multiple', False)
    if not isinstance(name, str) or not QUESTION_ID.fullmatch(name):
        raise HubError(400, msg('check_the_question_id'))
    if type(multiple) is not bool or 'replaces' in entry and type(entry['replaces']) is not int:
        raise HubError(400, msg('check_the_question_format'))
    request = dict(kind='question', multiple=multiple, category=question_text(entry, 'category', name),
                   question=question_text(entry, 'question', name),
                   summary=question_text(entry, 'summary', name, several_lines=True), options=[], cases=[])

    options = entry.get('options')
    if not isinstance(options, list) or not 2 <= len(options) <= MAX_QUESTION_OPTIONS:
        raise HubError(400, msg('a_question_has_2_to_options', p1=name, p2=MAX_QUESTION_OPTIONS))
    keys = []
    for option in options:
        if not isinstance(option, dict) or option.keys() - {'key', 'label', 'good', 'bad'}:
            raise HubError(400, msg('check_the_question_options', p1=name))
        key = option.get('key')
        # The form itself offers "none of these".
        if not isinstance(key, str) or not OPTION_KEY.fullmatch(key) or key in keys or key.lower() in ('other', 'none'):
            raise HubError(400, msg('check_the_question_options', p1=name))
        keys.append(key)
        request['options'].append(dict(key=key, label=question_text(option, 'label', name),
                                       good=question_text(option, 'good', name, optional=True),
                                       bad=question_text(option, 'bad', name, optional=True)))
    recommended = recommended_keys(entry.get('recommended'))
    if (not isinstance(recommended, list) or not recommended or any(key not in keys for key in recommended) or
            len(set(recommended)) != len(recommended) or not multiple and len(recommended) > 1):
        raise HubError(400, msg('a_question_needs_a_recommendation', p1=name))
    request['recommended'] = recommended

    cases = entry.get('cases', [])
    if not isinstance(cases, list) or len(cases) > MAX_QUESTION_CASES:
        raise HubError(400, msg('check_the_question_cases', p1=name, p2=MAX_QUESTION_CASES))
    for case in cases:
        if not isinstance(case, dict) or case.keys() - {'game', 'does', 'fails', 'url'}:
            raise HubError(400, msg('check_the_question_cases', p1=name, p2=MAX_QUESTION_CASES))
        url = question_text(case, 'url', name, optional=True)
        if url and not web_link(url):
            raise HubError(400, msg('a_question_link_starts_with_https', p1=name))
        request['cases'].append(dict(url=url, **{key: question_text(case, key, name) for key in ('game', 'does', 'fails')}))
    return request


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
    picked = answer.get('picked', [])
    choice = dict(question=req.get('question'), options=answer_options(req.get('options', []), picked),
                  picked=picked, other=answer.get('other', ''), reason=answer.get('reason', ''))
    for key in ('option_notes', 'other_checked', 'used_precheck'):
        if key in answer:
            choice[key] = answer[key]
    choice['recommended'] = req.get('recommended', [])
    if answer and is_question(record):
        choice['answer_kind'] = answer_kind(answer, record.get('notes', ''))
    return choice


def question_answer(req, data, attachments):
    """The options picked in a form that answers a question. The text beside them is the note of the review, and a
    picture alone is an answer too."""
    keys = [option['key'] for option in req['options']]
    picked, none_fits = data.get('picked', []), data.get('other_checked', False)
    if (not isinstance(picked, list) or any(key not in keys for key in picked) or len(set(picked)) != len(picked) or
            len(picked) > 1 and not req['multiple'] or type(none_fits) is not bool or none_fits and picked):
        raise HubError(400, msg('check_the_options_in_the_current_review'))
    untouched = data.get('used_precheck', False)
    if type(untouched) is not bool or untouched and set(picked) != set(req['recommended']):
        raise HubError(400, msg('check_whether_the_recommendation_was_accepted_as'))
    if not (picked or none_fits or data['notes'].strip() or attachments):
        raise HubError(400, msg('answer_the_question_first'))
    answer = dict(picked=[key for key in keys if key in picked])
    if untouched:
        answer['used_precheck'] = True
    if none_fits:
        answer['other_checked'] = True
    return answer


def draft_names(value):
    """Whether this names drafts: for each key the `seq` somebody saw."""
    return isinstance(value, dict) and len(value) <= 200 and all(0 < len(key) <= 64 and type(seq) is int for key, seq in value.items())


def valid_draft(draft, fields):
    def texts(values):
        return all(isinstance(value, str) for value in values)

    answer, attachments = draft['answer'], draft.get('attachments', [])
    return (not DRAFT_KEYS - {'attachments'} - draft.keys() and type(draft['seq']) is int and draft['seq'] > 0 and type(draft['at']) is int and
            isinstance(draft['key'], str) and draft_names({draft['key']: draft['seq']}) and draft_names(draft['used']) and
            isinstance(draft['label'], str) and
            all(draft[key] is None or isinstance(draft[key], str) for key in ('requested_at', 'answered_at')) and
            isinstance(attachments, list) and all(isinstance(item, dict) and texts(item.values()) for item in attachments) and
            isinstance(answer, dict) and not answer.keys() - fields.keys() and
            all(type(value) is fields[key] for key, value in answer.items()) and
            all(texts(value.values() if isinstance(value, dict) else value) for value in answer.values() if isinstance(value, (list, dict))) and
            len(json.dumps(draft)) <= MAX_DRAFT)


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
    own_keys = [option['key'] for option in req.get('options', ())]
    keys = [option['key'] for option in answer_options(req.get('options', []))]
    if (not isinstance(picked, list) or len(picked) > len(keys) or
            any(not isinstance(key, str) or key not in keys for key in picked) or len(set(picked)) != len(picked)):
        raise HubError(400, msg('check_the_options_in_the_current_review'))
    if type(untouched) is not bool or (untouched and (not recommended or set(picked) != set(recommended) or other or other_checked)):
        raise HubError(400, msg('check_whether_the_recommendation_was_accepted_as'))
    # Old split fields could contain more than 500 characters combined; preserve that text on save.
    if not isinstance(other, str) or len(other) > max(500, len(before.get('other', ''))) or not isinstance(reason, str) or len(reason) > 2000:
        raise HubError(400, msg('check_the_length_of_other_500_characters'))
    if type(other_checked) is not bool or other_checked and not keys:
        raise HubError(400, msg('check_whether_other_is_selected'))
    if (not isinstance(option_notes, dict) or option_notes.keys() - set(own_keys) or
            any(not isinstance(text, str) or len(text) > 2000 for text in option_notes.values())):
        raise HubError(400, msg('check_the_notes_for_the_current_options'))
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


def taste_output_path(folder, name):
    path, info = checked_location(folder / name, folder, allow_missing=True)
    if info is not None and not stat.S_ISREG(info.st_mode):
        raise HubError(403, msg('the_preference_log_and_settings_must_be'))
    return path


def taste_folder(value, default):
    if not isinstance(value, str) or any(ord(char) < 32 for char in value):
        raise HubError(400, msg('check_the_preference_log_folder_path'))
    if not value.strip():
        return default
    try:
        folder = Path(value.strip()).expanduser()
        if folder.is_absolute():
            return folder.resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise HubError(400, msg('check_the_preference_log_folder_path')) from exc
    raise HubError(400, msg('enter_the_full_path_to_the_preference'))


def taste_markdown(taste, local_time, asset, pictures, folder, paths):
    def plain(text):
        # Keep ordinary punctuation and intra-word underscores readable in the raw note.
        return re.sub(r'\\(?=[!-/:-@\[-`{-~]|$)|[`[]|<(?=[\w!/?])|\*(?=\S)|(?<=\S)\*|'
                      r'(?<![\w_])_+(?!_)(?=\S)|(?<=\S)(?<!_)_+(?![\w_])|~~+',
                      lambda match: ''.join('\\' + char for char in match[0]), text)

    lines = [f'## {local_time:%H:%M} · {plain(asset.name)}', '',
             f'- 에셋 경로: {plain(asset.folder_ref)}',
             f'- 판정: {decision(taste["status"], taste) if taste["options"] else STATUS_LABELS[taste["status"]]}', '']

    def text_section(label, value):
        if not value:
            return
        lines.extend((f'**{label}**', ''))
        paragraphs = value.splitlines()
        for index, line in enumerate(paragraphs):
            if not line.strip():
                lines.append('>')
                continue
            content = plain(line)
            content = re.sub(r'^([ \t]*)(?=>|#{1,6}(?:\s|$)|[-*+](?:\s|$)|[-=]+\s*$)', r'\1\\', content)
            content = re.sub(r'^([ \t]*[0-9]{1,9})([.)])(?=\s|$)', r'\1\\\2', content)
            hard_break = index + 1 < len(paragraphs) and paragraphs[index + 1].strip()
            lines.append(f'> {content}' + ('  ' if hard_break else ''))
        lines.append('')

    text_section('AI 질문', taste['subject'])
    if taste['options']:
        lines.extend(('**선택지**', ''))
        for option in taste['options']:
            key = option['key']
            picked = 'x' if key in taste['picked'] else ' '
            recommended = ' **(추천)**' if key in taste['recommended'] else ''
            lines.append(f'- [{picked}] {plain(key)}. {plain(option["label"])}{recommended}')
        lines.append('')
    text_section('기타 답변', taste['other'])
    text_section('이유', taste['reason'])
    text_section(note_label(taste['status']), taste['note'])
    for key, note in taste.get('option_notes', {}).items():
        text_section(f'선택지 {plain(key)} 메모', note)
    links = []
    for ref in dict.fromkeys(pictures):
        suffix = Path(ref).suffix.lower()
        if suffix not in IMAGES and suffix not in IMAGE_SOURCES:
            continue
        try:
            path = paths.media(ref)
        except HubError:
            continue
        if not path.is_file():
            continue
        target = quote(path.relative_to(folder).as_posix()) if path.is_relative_to(folder) else path.as_uri()
        ticks = '`' * (1 + max((len(run) for run in re.findall(r'`+', path.name)), default=0))
        label = f' {path.name} ' if len(ticks) > 1 else path.name
        links.append(f'- [{ticks}{label}{ticks}]({target})')
    if links:
        lines.extend(('**사진**', '', *links, ''))
    return '\n\n' + '\n'.join(lines) + '\n'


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


def start_review_round(previous, req=None):
    """The next round: for an AI's request, or without one the reviewer's own, after a round he can no longer change."""
    fields = review_fields(previous)
    history = previous.get('history', [])
    number = previous.get('round', 1)
    started = req['requested_at'] if req else iso_time()
    if (previous.get('review_request') or fields['status'] in ANSWERED_STATUSES or fields['notes'] or previous.get('choice') or
            previous.get('markups') or deliveries(previous)):
        closed = {key: value for key, value in previous.items() if key not in ('history', 'drafts')}
        closed.update(kind='round', round=number, archived_at=started)
        history = [*history, closed]
        number += 1
    return dict(status='unreviewed', notes='', tags=fields['tags'], starred=fields['starred'],
                round=number, answered_at=None, sent_at=None, history=history,
                **({'review_request': req} if req else {'opened_at': started}),
                **({'drafts': previous['drafts']} if 'drafts' in previous else {}))


def cancel_review_round(record):
    """The round before this one, as it was, if nothing at all has been put into this one. Otherwise None."""
    if (record.get('status') in ANSWERED_STATUSES or record.get('notes') or record.get('choice') or record.get('markups') or
            deliveries(record)):
        return None
    history = record.get('history', [])
    index = next((index for index in reversed(range(len(history))) if history[index].get('kind') == 'round'), None)
    if index is None:
        return None
    finished = {key: value for key, value in history[index].items() if key not in ('kind', 'archived_at')}
    fields = review_fields(record)
    # Tags and the star are the asset's own, so they stay as they are now.
    return {**finished, 'tags': fields['tags'], 'starred': fields['starred'], 'history': history[:index],
            **({'drafts': record['drafts']} if 'drafts' in record else {})}


def review_event(previous, fields, *, answer_request_on_save=True, editing_answer=True):
    event = {**fields, 'updated_at': iso_time()}
    history = previous.get('history', [])
    recent = [entry for index, entry in enumerate(history) if entry.get('kind') == 'round' or index >= len(history) - 9]
    record = {**previous, **event, 'history': [*recent, event]}
    if not editing_answer:
        record['answered_at'] = answer_time(previous)
        return record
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
    if sent := deliveries(previous):
        keep_deliveries(record, sent)
    return record


def review_revision(reviews):
    """Changes with review content, and when time alone makes an answer one the user is told about. Not with a rewrite
    of the same answers, nor with every word of a draft: the lists show only that there is one."""
    shown = {asset_id: {**record, 'drafts': True} if 'drafts' in record else record for asset_id, record in reviews.items()}
    return blake2b(json.dumps([shown, overdue_answers(reviews)], sort_keys=True).encode('ascii'),
                   digest_size=16).hexdigest()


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
        inbox_delivered += state in FOLDED and state != 'withdrawn' and visible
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
    # The page adds the overdue answers to the badge. They are neither waiting nor unsent, so each asset still counts once.
    return dict(pending_count=pending, unsent_count=unsent,
                inbox_count=inbox, inbox_waiting_count=inbox_waiting, inbox_reviewed_count=inbox_reviewed,
                inbox_sendable_count=inbox_sendable, inbox_delivered_count=inbox_delivered,
                badge_count=badge, overdue=overdue_answers(reviews))


def part_of(reviews, part):
    """The reviews one page deals with: those of assets, or the questions in words, which GameDevHub shows. AI clients get 'all'."""
    if part not in ('assets', 'questions', 'all'):
        raise HubError(400, msg('check_the_review_queue_filter'))
    return reviews if part == 'all' else {key: record for key, record in reviews.items() if names_question(key) == (part == 'questions')}


def page_counts(reviews, ids):
    """The counts for the page that these reviews are on. No page shows both kinds."""
    return review_counts(part_of(reviews, 'questions' if any(map(names_question, ids)) else 'assets'))


# How long the texts for lines typed into terminals are kept, in seconds. An AI can come to its line days later.
KEEP_COPIES = 30 * 86400


def keep_copy(path, prompt):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(prompt + '\n', encoding='utf-8', newline='\n')
    # One that somebody has open can go another time.
    with suppress(OSError):
        for old in path.parent.glob('*.md'):
            if old.stat().st_mtime < time.time() - KEEP_COPIES:
                old.unlink()


class AnswersChanged(Exception):
    """An answer is no longer the one somebody was looking at. Nothing was sent."""


class Hub:
    def __init__(self, paths, config_path=None, *, state_override=None, title_override=None, plugins=True):
        self.paths = paths
        self.snapshot = None
        self.browser_inventory = None
        self.lock = RLock()
        self.inventory_lock = Lock()
        self.phone_lock = Lock()
        self.phone_door = PhoneDoor()
        self.dashboard_doors = {urlsplit(origin).port: DashboardDoor() for origin in self.paths.embed_origins}
        self.notifier = Notifier(paths.state_dir / 'notifications', paths.state_dir / REVIEW_FILE, self.request_times, self.phone_approval)
        self.identity = project_identity(paths.repo, config_path, paths.state_dir if state_override is not None else None)
        self.inventory_pending = None
        self.cache = IndexCache(paths.state_dir, paths.repo)
        self.organization = Organization(paths)
        self.file_tools = FileTools(paths, self.organization)
        self.thumbs = ThumbnailCache(paths.state_dir / 'thumbs')
        self.languages = LanguagePacks(paths.state_dir)
        self.plugins = PluginStore(paths.state_dir, disabled=not plugins)
        self.blend_lock = Lock()
        self.blend_pending = {}
        self.dispatch_lock = Lock()
        self.bridge = AIBridge(paths.repo, paths.ai_dispatch)
        self.config_path = config_path
        self.mcp_configs = mcp_snippets(paths.repo, config_path, state_dir=state_override, title=title_override)

    def config(self):
        engine = dict(id=self.paths.engine, name=self.paths.adapter.name) if self.paths.adapter else None
        return dict(title=self.paths.title, engine=engine, markup_prefix=self.paths.markup_prefix, project=self.identity)

    def inventory(self):
        with self.inventory_lock:
            pending = self.inventory_pending
            owner = pending is None
            if owner:
                pending = self.inventory_pending = Future()
        if owner:
            try:
                inventory = DiskInventory(self.paths)
            except BaseException as exc:
                with self.inventory_lock:
                    self.inventory_pending = None
                    pending.set_exception(exc)
            else:
                with self.inventory_lock:
                    self.inventory_pending = None
                    pending.set_result(inventory)
        return pending.result()

    def catalog(self, physical=False, *, fresh=False):
        if not fresh:
            with self.lock:
                if self.snapshot is not None:
                    return self.with_browser(self.snapshot) if physical else self.snapshot
        inventory = self.inventory()
        signature = inventory.report['signature']
        layout = inventory.layout
        with self.lock:
            if self.snapshot is None or self.snapshot.layout != layout:
                cached = self.cache.load_catalog(layout)
                if cached is not MISS:
                    try:
                        catalog = Catalog(self.paths).load_layout(inventory, cached)
                    except (TypeError, ValueError, KeyError):
                        catalog = None
                else:
                    catalog = None
                if catalog is None:
                    catalog = Catalog(self.paths).scan(inventory)
                    self.store_catalog(catalog, repair=cached is not MISS)
                self.snapshot = catalog
                self.browser_inventory = inventory
            else:
                if self.snapshot.signature != signature:
                    self.snapshot = self.snapshot.update_file_versions(inventory)
                    self.browser_inventory = inventory
                if not self.cache.unavailable and ((stamp := self.cache.stamp()) is None or stamp != self.cache.file_stamp):
                    if self.cache.has_layout(layout) is False:
                        self.store_catalog(self.snapshot)
            return self.with_browser(self.snapshot) if physical else self.snapshot

    def store_catalog(self, catalog, *, repair=False):
        header = catalog.engine_sync, catalog.warnings, len(catalog.assets)
        self.cache.store_catalog(catalog.layout, header, catalog.layout_rows, repair=repair)

    def with_browser(self, catalog):
        if catalog.browser is None:
            catalog.browser = FolderBrowser(self.paths, catalog.assets, self.browser_inventory)
            self.browser_inventory = None
        return catalog

    def browser(self, *, fresh=False):
        return self.catalog(physical=True, fresh=fresh).browser

    def asset_detail(self, asset_id):
        catalog = self.catalog()
        if asset_id and asset_id not in catalog.assets:
            # A deep link can name an asset created since the last global refresh.
            catalog = self.catalog(fresh=True)
        record = self.reviews().get(asset_id, {})
        detail = catalog.detail(asset_id, record, local=True)
        detail['review'].update(page_drafts(record))
        return detail

    def catalog_warnings(self, catalog):
        warning = [msg('catalog_cache_unavailable')] if self.cache.unavailable else []
        return [*catalog.warnings, *warning]

    def clear_cache(self):
        with self.lock:
            removed = self.thumbs.clear_thumbs()
            self.cache.clear()
            self.snapshot = self.browser_inventory = None
        return removed

    def thumb_source(self, ref, requested_version, write=False):
        if not visible_ref(ref):
            raise HubError(403, msg('hidden_files_cannot_be_previewed'))
        try:
            path, info = checked_path(self.paths, ref, self.paths.edit_roots)
        except FileNotFoundError as exc:
            raise HubError(404, msg('original_file_not_found')) from exc
        allowed = MODELS | EFFECTS | AUDIO if write else MODELS | EFFECTS | AUDIO | {'.blend'}
        if path.suffix.lower() not in allowed or not path.is_file():
            raise HubError(403, msg('this_format_does_not_support_thumbnails'))
        if requested_version is not None and requested_version != str(info.st_mtime_ns):
            raise HubError(409, msg('the_original_changed_refresh_and_try_again'))
        return path, info, thumb_key(ref, info.st_size, info.st_mtime_ns, info.st_ctime_ns)

    def thumbnail(self, ref, requested_version):
        path, info, key = self.thumb_source(ref, requested_version)
        embedded = path.suffix.lower() == '.blend'
        if not embedded:
            with open_record(self.paths, ref, info, self.paths.edit_roots):
                data = self.thumbs.get_thumb(key)
            return data
        name = os.fsencode(ref)
        with open_record(self.paths, ref, info, self.paths.edit_roots) as source:
            stamp = str((BLEND_THUMB_RENDERER, file_version(info), file_version(os.fstat(source.fileno()))))
            cached = self.cache.get('blend-thumb', name, stamp)
            data = self.thumbs.get_thumb(key) if cached == key else None
            if data is not None or cached is None:
                return data
            try:
                data = extract_blend_preview(source)
            except OSError:
                return None  # Transient I/O is not evidence that the source has no preview.
        if data is not None:
            if self.thumbs.put_thumb(key, data, valid_png):
                self.cache.put('blend-thumb', name, stamp, key)
        else:
            self.cache.put('blend-thumb', name, stamp, None)
        return data

    def blend_preview_glb(self, ref, requested_version):
        path, info, _ = self.thumb_source(ref, requested_version)
        if path.suffix.lower() != '.blend':
            raise HubError(403, msg('only_blend_files_can_be_converted_to'))
        key = glb_key(ref, info.st_size, info.st_mtime_ns)
        with self.blend_lock:
            cached = self.thumbs.get_glb_path(key)
            if cached is not None:
                return cached
            pending = self.blend_pending.get(key)
            owner = pending is None
            if owner:
                pending = self.blend_pending[key] = Future()
        # Only requests for the same file version share a conversion.
        if not owner:
            return pending.result()
        try:
            committed = self._convert_blend_preview(path, key)
        except BaseException as exc:
            pending.set_exception(exc)
            raise
        else:
            pending.set_result(committed)
            return committed
        finally:
            with self.blend_lock:
                del self.blend_pending[key]

    def _convert_blend_preview(self, path, key):
        exe = blender_executable()
        root = self.thumbs.directory()
        root.mkdir(parents=True, exist_ok=True)
        temp = None
        try:
            with tempfile.NamedTemporaryFile(dir=root, prefix='.blend-', suffix='.glb', delete=False) as handle:
                temp = Path(handle.name)
            expr = f'import bpy; bpy.ops.export_scene.gltf(filepath={str(temp)!r}, export_format="GLB", export_apply=True)'
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
            # Stdin is the supervisor's control pipe. No pipes to drain after killing Blender, either.
            result = subprocess.run(
                [str(exe), '--background', '--factory-startup', str(path), '--python-expr', expr],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=BLEND_PREVIEW_TIMEOUT, creationflags=flags)
            if result.returncode != 0 or not temp.is_file():
                raise HubError(502, msg('could_not_convert_the_blender_3d_preview'))
            committed = self.thumbs.commit_glb(key, temp)
            if committed is None:
                raise HubError(502, msg('the_converted_3d_preview_is_empty_or'))
            temp = None
            return committed
        except subprocess.TimeoutExpired as exc:
            raise HubError(504, msg('blender_3d_preview_conversion_timed_out')) from exc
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
            raise HubError(403, msg('reviews_must_be_saved_to_a_regular'))
        return path

    def taste_settings(self):
        state = self.paths.state_dir
        data = self.read_settings().get('taste', {})
        if (not isinstance(data, dict) or type(data.get('enabled', False)) is not bool or
                not isinstance(data.get('folder', ''), str)):
            raise HubError(409, msg('check_the_preference_log_setting_in_the'))
        return dict(enabled=data.get('enabled', False), folder=data.get('folder', ''), default_folder=str(state),
                    url=self.paths.taste_url)

    def asks_reason(self):
        """Whether the answer form has a box for the reason: only while the log that keeps it is on."""
        try:
            return self.taste_settings()['enabled']
        except (HubError, OSError):
            return False

    def save_taste_settings(self, data):
        if data.keys() - {'enabled', 'folder'} or not data:
            raise HubError(400, msg('check_the_preference_log_settings'))
        state = self.paths.state_dir
        with self.review_transaction(write=True):
            before = self.taste_settings()
            enabled = data.get('enabled', before['enabled'])
            value = data.get('folder', before['folder'])
            if type(enabled) is not bool:
                raise HubError(400, msg('choose_whether_to_turn_the_preference_log'))
            if 'folder' in data or enabled:
                folder = taste_folder(value, state)
                try:
                    folder.mkdir(parents=True, exist_ok=True)
                    with tempfile.TemporaryFile(dir=folder, prefix='.taste-write-'):
                        pass
                except OSError as exc:
                    raise HubError(400, msg('could_not_create_or_write_to_the')) from exc
                value = str(folder) if value.strip() else ''
            preferences = dict(enabled=enabled, folder=value)
            self.write_settings(taste=preferences)
            return self.taste_settings()

    def read_settings(self):
        try:
            settings = read_json(taste_output_path(self.paths.state_dir, SETTINGS_FILE))
        except FileNotFoundError:
            return {}
        except (ValueError, RecursionError) as exc:
            raise HubError(409, msg('check_the_server_settings_file_format_settings')) from exc
        if not isinstance(settings, dict):
            raise HubError(409, msg('check_the_server_settings_file_format_settings'))
        return settings

    def write_settings(self, **changes):
        write_object(taste_output_path(self.paths.state_dir, SETTINGS_FILE), {**self.read_settings(), **changes})

    def phone(self, port, on=None):
        """The private address of this hub. `on` lets other devices in through it, or keeps them out again."""
        with self.phone_lock:
            (accepted, made), problem = self.phone_approval(), {}
            try:
                if on:
                    accepted, added = phone_on(port)
                    made = accepted if added else made
                    self.keep_phone(accepted, made)
                elif on is False and (accepted or made):
                    # Other devices are kept out first, whatever Tailscale says about its part.
                    accepted = None
                    self.keep_phone(accepted, made)
                    if made:
                        phone_off(port, made)
                        made = None
                        self.keep_phone(accepted, made)
            except PhoneError as exc:
                problem = {'problem': exc.args[0], 'allow': exc.link}
            # The approval counts whether or not its address can be reached now, so it can always be taken back.
            return {**phone_state(port, accepted, made), 'approved': accepted, **problem}

    def phone_approval(self):
        """The address this project let other devices in through, and the one it added. Projects can share a settings file."""
        settings = self.read_settings()
        return (settings.get('phone_address'), settings.get('phone_made')) if settings.get('phone_project') == self.identity else (None, None)

    def keep_phone(self, accepted, made):
        with self.review_transaction(write=True):
            self.write_settings(phone_project=self.identity, phone_address=accepted, phone_made=made)

    def lets_in(self, headers, port):
        """Whether a request that came through Tailscale is from the owner's own device, by the address this project turned on."""
        address = f'https://{headers.get("Host", "").lower()}'
        return from_own_device(headers) and address == self.phone_approval()[0] and self.phone_door.private(address, port)

    def open_taste_folder(self):
        settings = self.taste_settings()
        folder = taste_folder(settings['folder'], self.paths.state_dir)
        if not folder.is_dir():
            raise HubError(404, msg('the_preference_log_folder_was_not_found'))
        return self.open_settings_folder(folder, 'could_not_open_the_preference_log_folder')

    def open_language_folder(self):
        folder, info = self.languages.checked(self.languages.root, missing=True)
        if info is None or not stat.S_ISDIR(info.st_mode):
            raise HubError(404, msg('language_folder_invalid'))
        return self.open_settings_folder(folder, 'language_folder_invalid')

    def open_plugin_folder(self):
        folder, _ = checked_location(self.plugins.root, self.paths.state_dir, allow_missing=True)
        folder.mkdir(parents=True, exist_ok=True)
        return self.open_settings_folder(folder, 'plugin_folder_not_opened')

    def plugin_file(self, query):
        entry = self.plugins.allowed(query, 'files')
        file = self.paths.media(query.get('path'))
        if file.suffix.lower() not in FILES and file.suffix.lower() not in entry['extensions'] and not is_text(file):
            raise HubError(403, msg('this_file_type_cannot_be_served'))
        return file

    def plugin_tags(self, data):
        self.plugins.allowed(data, 'tags')
        return self.batch_reviews({key: data[key] for key in ('project', 'asset_ids', 'add_tag', 'remove_tag') if key in data})

    @staticmethod
    def open_settings_folder(folder, error_id):
        try:
            if os.name == 'nt':
                show_on_screen(os.startfile, folder, 'explore')
            else:
                show_on_screen(subprocess.Popen, ['open' if sys.platform == 'darwin' else 'xdg-open', str(folder)],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            raise HubError(400, msg(error_id)) from exc
        return {'opened': True}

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
                raise HubError(403, msg('the_review_lock_must_be_a_regular'))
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
            raise HubError(409, msg('reviews_json_was_not_overwritten_because_its')) from exc
        if not isinstance(reviews, dict) or not all(isinstance(value, dict) for value in reviews.values()):
            raise HubError(409, msg('reviews_json_was_not_overwritten_because_its'))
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
                raise HubError(409, msg('check_the_attachment_list_format_in_the'))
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
                    raise HubError(409, msg('check_the_attachment_format_in_the_existing'))
        return reviews

    def save_review(self, data):
        # A page that stayed open must not answer in the next hub at its address, where a review of the same name can be another one.
        if data.get('project') != self.identity:
            raise HubError(409, msg('this_page_belongs_to_another_project'))
        asset_id = data.get('asset_id')
        question = names_question(asset_id)
        if question:
            if data.keys() - QUESTION_ANSWER_FIELDS:
                raise HubError(400, msg('check_the_answer_to_the_question'))
            # Every answer to a question settles it. There is no result to press.
            data = {'notes': '', **data, 'status': 'approved'}
        else:
            asset = self.catalog().asset(asset_id)
        status, tags = data.get('status'), data.get('tags', [])
        notes_supplied = 'notes' in data
        notes = data.get('notes', '')
        if (not isinstance(status, str) or status not in STATUSES or not isinstance(notes, str) or len(notes) > 12000 or
                not isinstance(tags, list) or len(tags) > 16 or
                any(not valid_tag(tag) for tag in tags)):
            raise HubError(400, msg('check_the_review_status_note_12_000'))
        if question and len(notes.strip()) > MAX_QUESTION_NOTES:
            raise HubError(400, msg('an_answer_in_words_can_be_up_to', p1=MAX_QUESTION_NOTES))
        # The drafts this answer was made from go with it. Any other stays.
        made_from = data.get('drafts', {})
        if not draft_names(made_from):
            raise HubError(400, msg('check_the_draft'))
        with self.review_transaction(write=True):
            reviews = self.read_reviews()
            stored = reviews.get(asset_id, {})
            if question and not stored:
                raise HubError(404, msg('question_not_found'))
            previous = without_drafts(stored)
            if data.get('base_updated_at') != previous.get('updated_at'):
                raise HubError(409, msg('the_review_was_saved_elsewhere_copy_your'))
            if not notes_supplied and any(key in data for key in CHOICE_FIELDS):
                notes = previous.get('notes', '')
            fields = dict(status=status, notes=notes.strip() if notes_supplied else notes,
                          tags=sorted({tag.strip() for tag in tags}), starred=previous.get('starred') is True)
            req = answer_request(previous)
            if (question and (not req or 'base_requested_at' not in data) or
                    'base_requested_at' in data and data['base_requested_at'] != req.get('requested_at')):
                raise HubError(409, msg('the_review_request_changed_copy_your_draft'))
            focus = data.get('focused_file')
            if focus is not None and (not isinstance(focus, str) or not any(f['path'] == focus for f in asset.files)):
                raise HubError(400, msg('the_file_being_reviewed_is_not_in'))
            answered, taste = self.answer_review(asset_id, previous, fields, data, focus)
            record = {**answered, 'drafts': stored['drafts']} if 'drafts' in stored else answered
            changed = change_drafts(record, made_from)
            warning = None
            if answered is not previous or changed:
                reviews[asset_id] = record
                warning = self.write_review_answers(reviews, (taste,) if taste else ())
            return record, page_counts(reviews, (asset_id,)), warning

    def open_review_round(self, data):
        """The reviewer starts a new round on an asset whose answer is on its way or with an AI, or with `cancel` takes back
        one of his own that is still empty. `round` is the one he was looking at, so that a second press does not open or
        take back another one."""
        if data.get('project') != self.identity:
            raise HubError(409, msg('this_page_belongs_to_another_project'))
        asset = self.catalog().asset(data.get('asset_id'))
        with self.review_transaction(write=True):
            reviews = self.read_reviews()
            previous = reviews.get(asset.id, {})
            info = round_state(previous)
            record = None
            if info and data.get('round') == info['round']:
                if data.get('cancel'):
                    record = cancel_review_round(previous) if info['state'] == 'open' else None
                elif info['state'] in FOLDED:
                    record = start_review_round(previous)
            if record is None:
                raise HubError(409, msg('the_review_was_saved_elsewhere_copy_your'))
            reviews[asset.id] = record
            self.write_reviews(reviews)
        return dict(review=page_review(record), **page_counts(reviews, (asset.id,)))

    def save_draft(self, data):
        """Keep what somebody is writing, so that another device can go on with it. It is no answer, and no AI gets it.

        `gone` names drafts to take out (see `change_drafts`), and the other fields are a draft to keep, if there is an
        `answer` among them. Each page writes drafts of its own, so nothing here ever takes the place of what somebody else
        wrote. `project` is the one the page belongs to: one that stayed open must not write into the next hub at its address.
        The reply holds all drafts of the review.
        """
        asset_id, gone = data.get('asset_id'), data.get('gone', {})
        draft = {key: data[key] for key in DRAFT_KEYS & data.keys()} if data.get('answer') is not None else None
        question = names_question(asset_id)
        if (data.keys() - DRAFT_KEYS - {'asset_id', 'gone', 'project'} or not draft_names(gone) or
                draft and not valid_draft(draft, QUESTION_DRAFT_FIELDS if question else DRAFT_FIELDS)):
            raise HubError(400, msg('check_the_draft'))
        if data.get('project') != self.identity:
            raise HubError(409, msg('check_the_draft'))
        if not question:
            self.catalog().asset(asset_id)
        with self.review_transaction(write=True):
            reviews = self.read_reviews()
            record = reviews.get(asset_id, {})
            if question and not record:
                raise HubError(404, msg('question_not_found'))
            # A picture can be reviewed without a request, a question cannot.
            asked = {item.get('review_request', {}).get('requested_at') for item in (record, *record.get('history', ()))}
            if draft and draft['requested_at'] not in (asked - {None} if question else asked | {None}):
                raise HubError(409, msg('the_review_request_changed_copy_your_draft'))
            if change_drafts(record, gone, draft):
                if len(drafts_of(record)) > MAX_DRAFTS:
                    raise HubError(409, msg('check_the_draft'))
                if record:
                    reviews[asset_id] = record
                else:
                    del reviews[asset_id]
                self.write_reviews(reviews)
            return dict(drafts=drafts_of(record))

    def answer_review(self, asset_id, previous, fields, data, focus=None, *, complete_request=True):
        req = answer_request(previous)
        status = fields['status']
        # Without a pressed result, the choice decides.
        follows_choice = status == 'unreviewed' and req.get('options') and any(key in data for key in CHOICE_FIELDS)
        completing = (complete_request and review_request_state(previous) == 'waiting' and
                      (follows_choice or status in ANSWERED_STATUSES))
        old_choice = previous.get('choice')
        # Only an approval without a choice of its own accepts the recommendation.
        answer = (question_answer(req, data, previous.get('markups')) if is_question(previous) else
                  review_choice_answer(req, old_choice, data, completing and status == 'approved'))
        if follows_choice:
            status = review_result(answer_options(req['options']), answer or dict(picked=[], other=''))
            if status is None:
                raise HubError(400, msg('pick_a_result'))
            fields = {**fields, 'status': status}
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
        # The preference log is about the looks of assets.
        if not changed or not answer_time(record) or is_question(record):
            return record, None
        return record, (asset_id, record, req, focus or request_focus(req))

    def taste_entry(self, asset_id, record, req, focus):
        at = record['updated_at']
        answer = record.get('choice') or dict(picked=[], other='', reason='')
        markups = record.get('markups', [])
        images = list(dict.fromkeys(path for text in (answer['reason'], answer['other'], record['notes'])
                                    for path in referenced_images(text, markups, self.paths)))
        sounds = [focus] if focus and Path(focus).suffix.lower() in AUDIO else []
        if focus and not sounds and focus not in images:
            images.insert(0, focus)
        logged_answer = {key: value for key, value in answer.items() if key != 'other_checked'}
        taste = dict(schema=1, id=f'hub:{asset_id}:{at}', at=at, source='hub', project=self.paths.repo.name,
                     subject=req.get('question') or req.get('summary', ''), asset=asset_id,
                     images=images, question=req.get('question'), options=answer_options(req.get('options', []), answer['picked']),
                     **logged_answer, note=record['notes'], status=record['status'], recommended=req.get('recommended', []))
        option_images = {key: paths for key, text in answer.get('option_notes', {}).items()
                         if (paths := referenced_images(text, markups, self.paths))}
        if option_images:
            taste['option_images'] = option_images
        if sounds:
            taste['sounds'] = sounds
        pictures = [*images, *(item['path'] for item in markups), *(item['path'] for item in request_files(req))]
        for text in (req.get('summary', ''), req.get('question', ''), *(option['label'] for option in taste['options'])):
            pictures.extend(match[1] for match in TASTE_PICTURE_REF.finditer(text))
        return taste, self.catalog().asset(asset_id), pictures

    def write_review_answers(self, reviews, tastes):
        self.write_reviews(reviews)
        if not tastes:
            return None
        try:
            settings = self.taste_settings()
            if not settings['enabled']:
                return None
            folder = taste_folder(settings['folder'], self.paths.state_dir)
            if not folder.is_dir():
                return TASTE_WRITE_WARNING
            # Both HTTP and MCP writers hold the review transaction lock here.
            with ExitStack() as stack:
                log = stack.enter_context(taste_output_path(folder, TASTE_LOG).open('ab'))
                notes = {}
                for answer in tastes:
                    taste, asset, pictures = self.taste_entry(*answer)
                    local_time = datetime.fromisoformat(taste['at']).astimezone()
                    day = local_time.date().isoformat()
                    if day not in notes:
                        notes[day] = stack.enter_context(taste_output_path(folder, day + '.md').open('ab'))
                    entry = taste_markdown(taste, local_time, asset, pictures, folder, self.paths).encode('utf-8')
                    log.write((json.dumps(taste, ensure_ascii=False) + '\n').encode('utf-8'))
                    notes[day].write(entry)
                for handle in (log, *notes.values()):
                    handle.flush()
                    os.fsync(handle.fileno())
        except (HubError, OSError, ValueError, RuntimeError):
            return TASTE_WRITE_WARNING
        return None

    def update_review_status(self, asset_id, status, note=None, append_note=False):
        if names_question(asset_id):
            raise HubError(403, msg('only_the_user_answers_a_question'))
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
                    raise HubError(400, msg('review_notes_can_contain_up_to_12'))
                fields['notes'] = note
            if previous and review_fields(previous) == fields:
                return previous, None
            record, taste = self.answer_review(asset_id, previous, fields, {}, complete_request=False)
            reviews[asset_id] = record
            warning = self.write_review_answers(reviews, (taste,) if taste else ())
            return record, warning

    def review_asset_ids(self, data, *, questions=False):
        ids = data.get('asset_ids')
        if not isinstance(ids, list) or not ids or any(not isinstance(item, str) for item in ids):
            raise HubError(400, msg('select_at_least_one_asset'))
        catalog = self.catalog()
        return [item if questions and names_question(item) else catalog.asset(item).id for item in dict.fromkeys(ids)]

    def batch_reviews(self, data):
        if data.get('project') != self.identity:
            raise HubError(409, msg('this_page_belongs_to_another_project'))
        fields = data.keys() - {'asset_ids', 'project'}
        if (not fields or fields - {'status', 'starred', 'add_tag', 'remove_tag'} or
                ('status' in fields and (not isinstance(data['status'], str) or data['status'] not in STATUSES)) or
                ('starred' in fields and type(data['starred']) is not bool) or
                any(not valid_tag(data[key]) for key in fields & {'add_tag', 'remove_tag'})):
            raise HubError(400, msg('check_the_review_status_favorites_or_tags'))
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
                        raise HubError(409, msg('check_the_tag_format_in_the_existing'))
                    original_tags = set(before['tags'])
                    tags = original_tags.copy()
                    if remove_tag:
                        tags.discard(remove_tag)
                    if add_tag:
                        tags.add(add_tag)
                    if len(tags) > 16:
                        raise HubError(400, msg('you_can_add_up_to_16_tags_2', p1=asset_id))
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
            warning = self.write_review_answers(reviews, tastes) if updated else None
            response = {'reviews': {key: public_review(value) for key, value in result.items()},
                        'updated': updated, **page_counts(reviews, result)}
            if warning:
                response['warning'] = warning
            return response

    def request_reviews(self, items, *, requester_id=None, resolve_ref=None):
        if not isinstance(items, list) or not 1 <= len(items) <= 200:
            raise HubError(400, msg('a_review_request_can_include_1_to'))
        catalog = self.catalog()
        normalized = []
        seen = set()
        for entry in items:
            if not isinstance(entry, dict):
                raise HubError(400, msg('check_the_review_request_format'))
            asset = catalog.asset(entry.get('asset_id'))
            summary = entry.get('summary', '')
            if not isinstance(summary, str) or len(summary) > 1000:
                raise HubError(400, msg('review_request_notes_can_contain_up_to'))
            files = validate_request_files(entry, asset.files, resolve_ref)
            choice = request_choice(entry)
            if asset.id in seen:
                continue
            seen.add(asset.id)
            normalized.append((asset, summary.strip(), files, choice))
        with self.review_transaction(write=True):
            reviews = self.read_reviews()
            self.open_rounds(reviews, {asset.id: dict(summary=summary, files=files, **choice)
                                       for asset, summary, files, choice in normalized}, requester_id)
            queued = []
            for asset, summary, files, choice in normalized:
                record = reviews[asset.id]
                req = record['review_request']
                queued.append(dict(asset_id=asset.id, path=asset.folder_ref, summary=summary, files=files,
                                   file=request_focus(req), requested_at=req['requested_at'],
                                   round_state=round_state(record), **choice))
            return dict(queued=queued, **review_counts(reviews))

    def open_rounds(self, reviews, requests, requester_id):
        """Store these requests, {asset or question: its fields}, each as a new round that waits for an answer."""
        now = iso_time()
        for asset_id, fields in requests.items():
            req = dict(active=True, **fields, requested_at=now, reviewed_at=None)
            if requester_id is not None:
                req['requester_id'] = requester_id
            reviews[asset_id] = start_review_round(reviews.get(asset_id, {}), req)
        self.write_reviews(reviews)

    def ask_questions(self, questions, *, group_title='', asker='', requester_id=None, resolve_ref=None):
        """Store questions in words, all of them or none. An id that was used before needs `replaces` with its round, and
        while it waits for its answer only the session that is known to have asked can ask again. Any other one has to
        withdraw it first."""
        if not isinstance(questions, list) or not 1 <= len(questions) <= MAX_QUESTIONS:
            raise HubError(400, msg('ask_1_to_questions_at_once', p1=MAX_QUESTIONS))
        group_title = question_text(dict(group_title=group_title), 'group_title', '', optional=True)
        asker = question_text(dict(asker=asker), 'asker', '', optional=True)
        requests, replaces, pictures = {}, {}, None
        for entry in questions:
            request = question_request(entry)
            asset_id = QUESTION + entry['id']
            if asset_id in requests:
                raise HubError(400, msg('question_listed_twice', p1=entry['id']))
            if entry.get('files') and pictures is None:
                # Any picture of the project will do. One an AI has just made has to be found too.
                pictures = [file for asset in self.catalog(fresh=True).assets.values() for file in asset.files
                            if Path(file['path']).suffix.lower() in IMAGES]
            request['files'] = validate_request_files(dict(files=entry.get('files')), pictures or (), resolve_ref, MAX_QUESTION_FILES)
            requests[asset_id], replaces[asset_id] = {**request, 'asker': asker}, entry.get('replaces')
        group = secrets.token_hex(6) if len(requests) > 1 or group_title else None
        with self.review_transaction(write=True):
            reviews = self.read_reviews()
            for index, (asset_id, request) in enumerate(requests.items(), 1):
                previous, name = reviews.get(asset_id), asset_id.removeprefix(QUESTION)
                request['group'] = group and dict(id=group, title=group_title, index=index, count=len(requests))
                if previous:
                    info, number = round_state(previous), previous.get('round', 1)
                    if info and info['state'] in ('unsent', 'corrected', 'sending', 'unknown'):
                        raise HubError(409, msg('the_question_has_an_answer', p1=name))
                    if info and info['state'] == 'waiting' and (
                            requester_id is None or previous['review_request'].get('requester_id') != requester_id):
                        raise HubError(409, msg('the_question_may_belong_to_another_session', p1=name))
                    if replaces[asset_id] != number:
                        raise HubError(409, msg('the_question_id_is_in_use', p1=name, p2=number))
                    # Asked again alone, it stays with the questions it was asked with.
                    request['group'] = request['group'] or previous['review_request'].get('group')
                elif replaces[asset_id] is not None:
                    raise HubError(409, msg('there_is_no_question_to_replace', p1=name))
            self.open_rounds(reviews, requests, requester_id)
            return dict(queued=[dict(asset_id=asset_id, question=request['question'], group=request['group'],
                                     requested_at=reviews[asset_id]['review_request']['requested_at'],
                                     round_state=round_state(reviews[asset_id])) for asset_id, request in requests.items()],
                        **review_counts(reviews))

    def withdraw_question(self, question_id, reason):
        """An AI takes back a question nobody has answered. The user keeps it in the list if he had begun to write."""
        reason = question_text(dict(reason=reason), 'reason', '')
        name = question_id.removeprefix(QUESTION)
        with self.review_transaction(write=True):
            reviews = self.read_reviews()
            record = reviews.get(QUESTION + name)
            if not record:
                raise HubError(404, msg('question_not_found'))
            state = (round_state(record) or {}).get('state')
            if state != 'waiting':
                raise HubError(409, msg('the_question_is_not_waiting' if state in (None, 'withdrawn') else 'the_question_has_an_answer', p1=name))
            record['review_request'] = {**record['review_request'], 'active': False, 'withdrawn_at': iso_time(), 'withdrawn_reason': reason}
            self.write_reviews(reviews)
            return dict(asset_id=QUESTION + name, round_state=round_state(record), **review_counts(reviews))

    def request_times(self):
        """When each review request came: all of them, and those that still wait for an answer. This hub announces no
        questions in words: they belong to GameDevHub."""
        known, waiting = set(), set()
        for record in part_of(self.reviews(), 'assets').values():
            at = (record.get('review_request') or {}).get('requested_at')
            if isinstance(at, str):
                known.add(at)
                if review_request_state(record) == 'waiting':
                    waiting.add(at)
        return known, waiting

    def dismiss_review_requests(self, data):
        ids = self.review_asset_ids(data, questions=True)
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
            return dict(dismissed=dismissed, **page_counts(reviews, ids))

    def review_inbox_rows(self, scope='all', *, catalog=None, reviews=None, queue=False):
        if scope not in ('all', 'waiting', 'reviewed'):
            raise HubError(400, msg('check_the_review_queue_filter'))
        catalog = self.catalog() if catalog is None else catalog
        reviews = self.reviews() if reviews is None else reviews
        rows = []
        # Of the questions asked together, also those that left the list. One that was taken back has no answer.
        answered = {}
        for asset_id, record in reviews.items():
            lifecycle = round_state(record)
            if not lifecycle:
                continue
            group = record.get('review_request', {}).get('group')
            if group and lifecycle['answered_at']:
                answered[group['id']] = answered.get(group['id'], 0) + 1
            dismissed = record.get('review_request', {}).get('dismissed_at')
            if dismissed and not (queue and lifecycle['deliverable']):
                continue
            state = inbox_state(lifecycle)
            drafts = drafts_of(record)
            if state == 'withdrawn' and not drafts or queue and state == 'reviewed' and not lifecycle['deliverable']:
                continue
            if scope != 'all' and state != scope:
                continue
            req = record.get('review_request', {})
            fields = review_fields(record)
            asset = catalog.assets.get(asset_id)
            question = question_fields(asset_id, req)
            preview_file = request_focus(req)
            preview_kind = 'image' if question and preview_file else ''
            if asset is not None:
                chosen = next((f for f in asset.files if f['path'] == preview_file), None) if preview_file else None
                if chosen is None:
                    chosen = (next((f for f in asset.files if f['kind'] in ('model', 'effect', 'image')), None)
                              or (asset.files[0] if asset.files else None))
                if chosen is not None:
                    preview_file = chosen['path']
                    preview_kind = chosen['kind']
            rows.append(dict(
                asset_id=asset_id,
                name=asset.name if asset else req['question'] if question else asset_id.rsplit('/', 1)[-1],
                path=asset.folder_ref if asset else asset_id,
                category=asset.category if asset else question['category'] if question else '',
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
                question=question,
                has_draft=bool(drafts),
                **({'drafts': drafts} if queue else {}),
            ))
        for row in rows:
            if row['question'] and (group := row['question']['group']):
                row['question']['group'] = {**group, 'answered': answered.get(group['id'], 0)}
        return sorted(rows, key=lambda row: (row['inbox_state'] == 'waiting', row['round_state']['deliverable'],
                                             row['round_state']['at'] or ''), reverse=True)

    def delivered_reviews(self, reviews):
        catalog = self.catalog()
        overdue = overdue_answers(reviews)
        rows = []
        for asset_id, record in reviews.items():
            rounds = (record, *(item for item in record.get('history', []) if item.get('kind') == 'round'))
            source = max(filter(last_sent, rounds), key=lambda item: last_sent(item)['sent_at'], default=None)
            if source is None:
                continue
            snapshot = last_sent(source)
            asset = catalog.assets.get(asset_id)
            info = round_state(record)
            resend = bool(source is record and info and info['state'] in SENDABLE - DELIVERABLE)
            request = answer_request(snapshot)
            rows.append(dict(asset_id=asset_id, path=asset.folder_ref if asset else asset_id,
                             name=asset.name if asset else request.get('question') or asset_id.rsplit('/', 1)[-1],
                             requested_at=request.get('requested_at'),
                             drafts=drafts_of(record),
                             status=snapshot['status'], note=snapshot.get('notes', ''), choice=choice_for(snapshot),
                             request_summary=request.get('summary', ''), request_files=request_files(request),
                             question=question_fields(asset_id, request), sent_at=snapshot['sent_at'], attachments=self.review_attachments(snapshot),
                             round=source.get('round', 1), answer_version=snapshot['answered_at'],
                             resend=resend, guard=info['guard'] if resend else None,
                             target=snapshot.get('target'), receipt=receipt(snapshot),
                             others=[dict(target=entry.get('target'), sent_at=entry['sent_at'], receipt=receipt(entry))
                                     for entry in other_attempts(source)],
                             overdue=source is record and asset_id in overdue))
        return sorted(rows, key=lambda row: (row['sent_at'], row['asset_id']), reverse=True)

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
            raise HubError(400, msg('choose_an_attachment_type'))
        if not isinstance(note, str) or len(note) > 240 or ''.join(note.splitlines()) != note or any(ord(c) < 32 for c in note):
            raise HubError(400, msg('enter_an_attachment_note_of_up_to'))
        return dict(kind=kind, note=note.strip())

    def attachment_owner(self, asset_id):
        """The name pictures are kept under: a question's own, or the asset's. Whether there is such a question, and
        whether it takes one, only its record says (see `check_takes_pictures`)."""
        return asset_id if names_question(asset_id) else self.catalog().asset(asset_id).id

    @staticmethod
    def check_takes_pictures(asset_id, record):
        """A picture review takes one at any time. A question has to exist, and one that was taken back or whose answer
        the AI has finished stays as it is."""
        if not names_question(asset_id):
            return
        if not record:
            raise HubError(404, msg('question_not_found'))
        if record['review_request'].get('withdrawn_at') or (round_state(record) or {}).get('state') == 'handled':
            raise HubError(409, msg('the_question_takes_no_pictures'))

    def save_attachment(self, query, body, length):
        owner = self.attachment_owner(query.get('asset_id'))
        fields = self.attachment_fields(query)
        source = query.get('source')
        if source is not None:
            relative_parts(source)
            fields['source'] = source
        # The bytes name the type: a picture saved from the web often carries another type's extension.
        data = image_upload(body, length)
        with self.review_transaction(write=True):
            folder, info = checked_location(self.paths.markup_dir, self.paths.state_dir, allow_missing=True)
            if info is not None and not stat.S_ISDIR(info.st_mode):
                raise HubError(403, msg('attachments_must_be_saved_in_a_real'))
            reviews = self.read_reviews()
            previous = reviews.get(owner, {})
            self.check_takes_pictures(owner, previous)
            # A finished answer stays as it is: what is attached after it belongs to a new round.
            if (round_state(previous) or {}).get('state') == 'handled':
                previous = start_review_round(previous)
            folder.mkdir(parents=True, exist_ok=True)
            slug = safe_name(re.sub(r'[^\w-]+', '_', owner)[:80])
            stem = f'{slug}_{datetime.now():%Y%m%d_%H%M%S}'
            extension = ATTACHMENT_EXT[image_type(data)]
            names = (f'{stem}{extension}' if i == 1 else f'{stem}_{i:02d}{extension}' for i in range(1, 10000))
            with staged_image(folder, data) as temp:
                path = numbered_file(temp, folder, names)
                entry = dict(path=self.paths.markup_prefix + path.name, **fields, created_at=iso_time())
                record = reviews[owner] = review_event(previous, review_fields(previous), answer_request_on_save=False)
                record['markups'] = [*previous.get('markups', []), entry]
                drafts_follow(record, answer_time(previous))
                try:
                    self.write_reviews(reviews)
                except (OSError, HubError):
                    path.unlink()
                    raise
            return dict(attachment=entry, markups=record['markups'], status=record['status'], review=page_review(record),
                        previous_updated_at=previous.get('updated_at'), previous_answered_at=answer_time(previous),
                        **page_counts(reviews, (owner,)))

    def change_attachment(self, data, delete=False):
        owner = self.attachment_owner(data.get('asset_id'))
        ref = data.get('path')
        root = self.paths.attachment_root(ref)
        if root is None:
            raise HubError(403, msg('only_files_in_the_review_attachment_folder'))
        detach = data.get('detach') is True and not delete
        if delete and root != self.paths.markup_dir or detach and root != self.paths.legacy_markup_dir:
            raise HubError(403, msg('attachments_cannot_be_deleted_from_this_location'))
        if not (delete or detach):
            fields = self.attachment_fields(data)
        with self.review_transaction(write=True):
            reviews = self.read_reviews()
            original = reviews.get(owner, {})
            self.check_takes_pictures(owner, original)
            previous = original.get('markups', [])
            entry = next((item for item in previous if item['path'] == ref), None)
            if entry is None:
                raise HubError(404, msg('this_is_not_a_review_attachment_for'))
            record = original
            if not (delete or detach):
                if any(entry.get(key) != value for key, value in fields.items()):
                    record = reviews[owner] = review_event(original, review_fields(original), answer_request_on_save=False)
                    record['markups'] = [{**item, **fields} if item is entry else item for item in previous]
                    drafts_follow(record, answer_time(original))
                    self.write_reviews(reviews)
            else:
                # Legacy attachments can be detached, but their source files are never unlinked.
                path = None
                if delete:
                    try:
                        path, info = checked_path(self.paths, ref, (root,))
                    except FileNotFoundError as exc:
                        raise HubError(404, msg('attachment_file_not_found')) from exc
                    if not stat.S_ISREG(info.st_mode):
                        raise HubError(403, msg('only_actual_attachment_files_can_be_deleted'))
                    if any(item['path'] == ref
                           for other_id, current in reviews.items()
                           for other in attachment_snapshots(current, include_current=other_id != owner)
                           for item in other.get('markups', [])):
                        raise HubError(409, msg('this_attachment_is_used_by_another_or'))
                removed = previous.index(entry) + 1
                fields = review_fields(original)
                fields['notes'] = drop_image_ref(fields['notes'], removed)
                remaining = [item for item in previous if item['path'] != ref]
                # An answer to a question has no result beside what it holds, so a saved one never becomes empty.
                if names_question(owner) and answer_time(original) and not (
                        remaining or fields['notes'].strip() or original['choice']['picked'] or original['choice'].get('other_checked')):
                    raise HubError(409, msg('a_saved_answer_cannot_be_left_empty'))
                record = reviews[owner] = review_event(original, fields, answer_request_on_save=False)
                record['markups'] = remaining
                drafts_follow(record, answer_time(original))
                # Only the choice of a picture review has texts of its own.
                if not names_question(owner) and (choice := original.get('choice')):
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
                        reviews[owner] = original
                        self.write_reviews(reviews)
                        raise
            return dict(markups=record['markups'], review=page_review(record), previous_updated_at=original.get('updated_at'),
                        previous_answered_at=answer_time(original), **page_counts(reviews, (owner,)))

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
            raise HubError(400, msg('check_the_status_of_the_review_to'))
        catalog = self.catalog() if catalog is None else catalog
        reviews = self.reviews() if reviews is None else reviews
        rows = []
        for asset_id, record in reviews.items():
            if asset_ids is not None and asset_id not in asset_ids or not without_drafts(record):
                continue
            fields = review_fields(record)
            value = fields['status']
            lifecycle = round_state(record)
            state = inbox_state(lifecycle)
            if record.get('review_request', {}).get('dismissed_at') and status in ('inbox', 'inbox_reviewed'):
                continue
            if state == 'waiting' and status != 'inbox':
                continue
            if status == 'inbox':
                # A round the reviewer opened asks nothing of him.
                if state in (None, 'withdrawn') or lifecycle['state'] == 'open':
                    continue
            elif status == 'inbox_reviewed':
                if state != 'reviewed' or unsent_only and not lifecycle['deliverable']:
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
                       sent_at=record.get('sent_at'), inbox_state=state, round_state=lifecycle)
            if is_question(record):
                req = record['review_request']
                row.update(question=question_fields(asset_id, req), request_summary=req['summary'])
            if include_choice and (choice := choice_for(record)) is not None:
                row['choice'] = choice
            if include_attachments:
                row['attachments'] = self.review_attachments(record)
            rows.append(row)
        return sorted(rows, key=lambda row: (not row['sent_at'], row['updated_at'] or ''), reverse=True)

    @staticmethod
    def requester(records):
        """The one Tern session that asked for all of these reviews, if there is one."""
        requesters = {answer_request(record).get('requester_id') for record in records}
        return next(iter(requesters)) if len(requesters) == 1 else None

    def ai_status(self, part='assets'):
        reviews = self.reviews()
        # Each question names the session that asked it, so questions have no part in the one recommendation for all.
        state, targets = self.bridge.targets(self.requester(
            record for record in reviews.values()
            if not is_question(record) and (info := round_state(record)) and (info['deliverable'] or info['state'] == 'waiting')))
        return dict(tern=state, targets=targets, recommended_id=next((target['id'] for target in targets if target['recommended']), None),
                    mcp_configs=self.mcp_configs, **review_counts(part_of(reviews, part)))

    def mark_delivered(self, guards):
        """The user has delivered these answers by hand, or found one that nobody knew about."""
        with self.review_transaction(write=True):
            reviews = self.read_reviews()
            stamp, count = iso_time(), 0
            for asset_id, guard in guards.items():
                entry = reviews.get(asset_id)
                info = round_state(entry) if entry else None
                if not info or info['guard'] != guard:
                    continue
                if info['deliverable']:
                    add_delivery(entry, stamp, {'provider': 'copy'})
                elif info['state'] == 'unknown':
                    add_to_delivery(entry, last_sent(entry)['number'], marked_at=stamp)
                else:
                    continue
                count += 1
            if count:
                self.write_reviews(reviews)
            return count, page_counts(reviews, guards)

    def settle(self, numbers, outcome, **more):
        """Store what became of these attempts, {asset_id: (round, number)}, and `more` with it. Returns whether one is in
        doubt, and the counts."""
        doubt = False
        with self.review_transaction(write=True):
            reviews = self.read_reviews()
            for asset_id, (number, attempt) in numbers.items():
                # The user may have cleared the answer in the meantime, or a new request may have closed its round.
                item = self.round_of(reviews[asset_id], number)
                add_to_delivery(item, attempt, outcome=outcome, **more)
                doubt |= next(delivery_state(entry)[0] == 'unknown' for entry in deliveries(item) if entry['number'] == attempt)
            self.write_reviews(reviews)
            return doubt, page_counts(reviews, numbers)

    @staticmethod
    def round_of(record, number):
        return next((item for item in (record, *(old for old in record.get('history', []) if old.get('kind') == 'round'))
                     if item.get('round', 1) == number), None)

    def deliver(self, rows, reviews, target, *, waiting):
        """Send these answers as long as they are what they were: the reply with the outcome in `mode`."""
        draft = self.delivery_draft(rows, reviews, waiting=waiting)
        guards = draft['review_versions']
        place = {key: target[key] for key in ('provider', 'id', 'label', 'session', 'tab')}
        numbers, outcome, problem, more, copy = {}, 'sent', None, {}, None

        @contextmanager
        def commit():
            # Confirmations and edits, also from the MCP process, take the same lock. It is held from the last look at the
            # answers until the delivery is on its way, so none of them can come in between.
            with ExitStack() as store:
                try:
                    store.enter_context(self.review_transaction(write=True))
                    reviews = self.read_reviews()
                    states = {asset_id: round_state(reviews.get(asset_id, {})) for asset_id in guards}
                    if any(not info or info['guard'] != guards[asset_id] for asset_id, info in states.items()):
                        raise AnswersChanged
                    if copy:
                        keep_copy(copy, draft['prompt'])
                    stamp = iso_time()
                    begun = {asset_id: (info['round'], add_delivery(reviews[asset_id], stamp, place, outcome='started'))
                             for asset_id, info in states.items()}
                    self.write_reviews(reviews)
                except OSError as exc:
                    raise HubError(503, msg('could_not_read_or_write_the_program')) from exc
                numbers.update(begun)
                yield

        try:
            if session := self.bridge.omp_session(target):
                self.bridge.send(target, draft['prompt'], commit, session=session)
            elif target['provider'] == 'tern':
                if (left := lines_left(self.reviews(), target['id'])) and self.bridge.on_screen(target, left):
                    raise HubError(409, msg('an_earlier_line_waits_in_that_terminal'))
                # A file of its own for every line: nothing in it was announced by another one.
                copy = self.paths.state_dir / 'terminal-answers' / f'{secrets.token_hex(8)}.md'
                self.bridge.send(target, build_line(rows, copy), commit)
            else:
                self.bridge.send(target, draft['prompt'], commit)
        except AnswersChanged:
            return self.nothing_sent('changed', guards)
        except OutcomeUnknown as exc:
            outcome, problem = 'unknown', exc.message
            if isinstance(exc, LineLeft):
                more['line_left'] = copy.name
        except HubError:
            if numbers:
                self.settle(numbers, 'refused')
            raise
        doubt, counts = self.settle(numbers, outcome, **more)
        result = {**draft, **counts, 'target_label': target['label']}
        # An AI that confirms while its terminal keeps silent has the answers.
        return {**result, 'mode': 'unknown', 'problem': problem} if doubt else {
            **result, 'mode': target['provider'], 'sent_count': result['queued_count']}

    def acknowledge_review(self, asset_id, number, answer_version, state, note, delivery=None):
        if not note.strip() or len(note) > 500 or note.splitlines() != [note] or state not in ('received', 'handled'):
            raise HubError(400, msg('enter_the_progress_or_result_on_one'))
        with self.review_transaction(write=True):
            reviews = self.read_reviews()
            # The user may have edited or cleared the answer since, or a new request may have closed its round.
            item = self.round_of(reviews.get(asset_id, {}), number) or {}
            if refused := confirm_delivery(item, answer_version, delivery, state, iso_time(), note):
                raise HubError(409, msg({'unknown': 'check_the_round_number_and_answer_version', 'ambiguous': 'give_the_delivery_number',
                                         'finished': 'this_review_has_already_been_processed'}[refused]))
            self.write_reviews(reviews)
            return public_review(item)

    @staticmethod
    def delivery_text(rows, reviews, *, waiting, copied=False):
        """The text names the attempt each answer goes out with, which holds as long as its guard does. One that is copied
        gets no number before the user says that he delivered it."""
        if not copied:
            rows = [{**row, 'delivery': next_delivery(reviews[row['asset_id']])} for row in rows]
        groups = {row['question']['group']['id'] for row in rows if row.get('question') and row['question']['group']}
        open_questions = [record['review_request'] for record in reviews.values()
                          if is_question(record) and review_request_state(record) == 'waiting']
        # An answer that was sent a moment ago may simply not have been read yet. Naming it here would tell it twice.
        late = overdue_answers(reviews).keys() - {row['asset_id'] for row in rows}
        return build_prompt(rows, remaining_inbox=page_counts(reviews, ())['inbox_waiting_count'] if waiting else 0,
                            remaining_questions=sum(bool(req['group']) and req['group']['id'] in groups for req in open_questions),
                            unconfirmed=[answer for answer in unconfirmed_answers(reviews) if answer['asset_id'] in late])

    def delivery_draft(self, rows, reviews, **how):
        """The reply for these rows before anything is sent."""
        guards = {row['asset_id']: row['round_state']['guard'] for row in rows}
        return dict(ok=True, sent_count=0, queued_count=len(rows), target_label=None, prompt=self.delivery_text(rows, reviews, **how),
                    review_versions=guards, **page_counts(reviews, guards))

    def nothing_sent(self, mode, ids):
        return dict(ok=True, sent_count=0, queued_count=0, target_label=None, prompt='', review_versions={}, mode=mode,
                    **page_counts(self.reviews(), ids))

    def ai_send(self, data, part='assets'):
        """`review_versions` holds the guard of each answer (see `round_state`): the page names what the user was looking at,
        so a request that comes late, or twice, does nothing. Without it the hub picks the unsent answers itself.
        Then `part` says of which page they are.
        Without `target_id` the answer to a question goes to the session that asked it, and one that was sent before to the
        session that got it (see `send_apart`)."""
        args = {'target_id', 'status', 'unsent_only', 'asset_ids', 'dry_run', 'mark_sent', 'review_versions'}
        target_id, status = data.get('target_id'), data.get('status', 'pending')
        dry_run, mark_sent = data.get('dry_run', False), data.get('mark_sent', False)
        unsent_only = data.get('unsent_only', status in ('pending', 'actionable'))
        ids, guards = data.get('asset_ids'), data.get('review_versions')
        if (data.keys() - args or not isinstance(status, str) or status not in (*STATUSES, 'pending', 'all', 'inbox_reviewed', 'actionable')
                or any(type(flag) is not bool for flag in (dry_run, mark_sent, unsent_only))
                or ('target_id' in data and (not isinstance(target_id, str) or not 0 < len(target_id) <= 128))
                or ('asset_ids' in data and (not isinstance(ids, list) or not ids
                                            or any(not isinstance(item, str) for item in ids)))
                or ('review_versions' in data and (data.keys() & {'status', 'asset_ids', 'unsent_only', 'dry_run'}
                                                   or not isinstance(guards, dict) or not guards
                                                   or any(not isinstance(guard, str) for guard in guards.values())))
                or (mark_sent and (guards is None or target_id is not None))):
            raise HubError(400, msg('check_the_ai_delivery_request'))
        if mark_sent:
            marked, counts = self.mark_delivered(guards)
            return dict(ok=True, sent_count=marked, target_label=None, prompt='', mode='mark_sent', **counts)
        if not self.dispatch_lock.acquire(blocking=False):
            raise HubError(409, msg('wait_for_the_current_ai_delivery_to'))
        try:
            reviews = self.reviews()
            if guards:
                rows = [row for row in self.review_rows('all', asset_ids=guards, reviews=reviews, include_choice=True)
                        if (info := row['round_state']) and info['guard'] == guards[row['asset_id']] and info['state'] in SENDABLE]
                if len(rows) < len(guards):
                    return self.nothing_sent('changed', guards)
            else:
                chosen = reviews if ids else part_of(reviews, part)
                rows = [row for row in self.review_rows(status, unsent_only=unsent_only, asset_ids=ids, reviews=chosen, include_choice=True)
                        if row['round_state'] and row['round_state']['deliverable']]
            waiting = bool(guards) or status in ('inbox_reviewed', 'actionable')
            if dry_run or not rows:
                return dict(self.delivery_draft(rows, reviews, waiting=waiting, copied=dry_run), mode='dry_run' if dry_run else 'empty')
            if any(row.get('question') for row in rows) or target_id is None and any(not row['round_state']['deliverable'] for row in rows):
                return self.send_apart(rows, reviews, target_id, waiting=waiting)
            return self.send_to(rows, reviews, waiting=waiting, target_id=target_id)
        finally:
            self.dispatch_lock.release()

    def send_to(self, rows, reviews, *, waiting, target_id=None, **gone):
        """These answers and no others go to the session that is confirmed for them, if there is one."""
        target = self.bridge.confirm(target_id, self.requester(reviews[row['asset_id']] for row in rows), **gone)
        return self.deliver(rows, reviews, target, waiting=waiting) if target else dict(
            self.delivery_draft(rows, reviews, waiting=waiting), mode='no_target')

    def send_apart(self, rows, reviews, target_id, *, waiting):
        """Send answers that need not have the same way. All go to `target_id` when the page names one. Without it, one that
        was sent before goes to the receiver of its last delivery, one to a question to the session that asked, each in one
        delivery for each session, and picture reviews go to theirs as always. An answer whose session is closed, or was
        never known, stays where it is: the user chooses another one.

        `deliveries` in the reply says what became of each. A single one that is refused is an error, as in `ai_send`.
        """
        def way(row):
            if target_id is not None:
                return 'chosen', target_id
            if not row['round_state']['deliverable']:
                return 'receiver', (last_sent(reviews[row['asset_id']]).get('target') or {}).get('id')
            return ('asker', row['question']['requester_id']) if row.get('question') else ('reviews', None)

        groups = {}
        gone = dict(asker='the_ai_that_asked_is_gone', receiver='the_last_receiver_is_gone')
        if target_id and all(row.get('question') and row['question']['requester_id'] == target_id for row in rows):
            gone['chosen'] = gone['asker']
        for row in rows:
            groups.setdefault(way(row), []).append(row)
        replies = []
        for (kind, session), answers in groups.items():
            try:
                if kind == 'reviews':
                    reply = self.send_to(answers, reviews, waiting=waiting)
                elif session:
                    reply = self.send_to(answers, reviews, waiting=waiting, target_id=session, **({'gone': gone[kind]} if kind in gone else {}))
                elif kind == 'receiver':
                    raise HubError(409, msg('the_last_receiver_is_unknown'))
                else:
                    reply = dict(self.delivery_draft(answers, reviews, waiting=waiting), mode='no_target')
            except HubError as exc:
                if len(groups) == 1:
                    raise
                reply = dict(self.delivery_draft(answers, reviews, waiting=waiting), mode='refused', problem=exc.message)
            replies.append(dict(reply, asset_ids=[row['asset_id'] for row in answers], requester_id=session if kind == 'asker' else None))
        deliveries = [{key: reply.get(key) for key in ('asset_ids', 'requester_id', 'mode', 'sent_count', 'target_label', 'problem')}
                      for reply in replies]
        if len(replies) == 1:
            reply, = replies
            return {**{key: value for key, value in reply.items() if key not in ('asset_ids', 'requester_id')}, 'deliveries': deliveries}
        return dict(ok=True, mode='split', target_label=None, prompt='', deliveries=deliveries,
                    sent_count=sum(reply['sent_count'] for reply in replies), queued_count=len(rows),
                    review_versions={key: guard for reply in replies for key, guard in reply['review_versions'].items()},
                    **page_counts(self.reviews(), (row['asset_id'] for row in rows)))

    def review_handoff(self, status, asset_id=None, part='assets'):
        if status not in ('changes', 'hold', 'all'):
            raise HubError(400, msg('check_the_status_of_the_review_to'))
        catalog = self.catalog()
        stored = part_of(self.reviews(), part)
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
                    if file['kind'] in ('blend', 'model', 'effect', 'image', 'audio', 'video', 'text', 'manifest'):
                        primary.setdefault(file['kind'], str(self.paths.repo / file['path']))
            sources = list(primary.values())
            attachments = self.review_attachments(record)
            rows.append(dict(asset_id=key, **fields, sources=sources, markups=attachments, round_state=lifecycle,
                             updated_at=record.get('updated_at'), history=[without_drafts(entry) for entry in record.get('history', [])]))
            revision = ' (고친 답변, 같은 판)' if lifecycle['state'] == 'corrected' else ''
            markdown.extend(('', f'## {key}', f'- 상태: {STATUS_LABELS.get(fields["status"], fields["status"])}',
                             f'- 판 {lifecycle["round"]}{revision}', f'- 답변 버전: {lifecycle["answered_at"]}'))
            listed = [f'- [{item["ref"]} · {ATTACHMENT_LABELS[item["kind"]]}] {item["absolute_path"]}'
                      + (f' — {item["note"]}' if item.get('note') else '') for item in attachments]
            if is_question(record):
                req, choice = record['review_request'], choice_for(record)
                rows[-1].update(choice=choice, question=question_fields(key, req), request_summary=req['summary'])
                markdown.extend(f'- {line}' for line in question_lines(rows[-1]['question'], req['summary'], choice, fields['notes'],
                                                                       attachments))
                if listed:
                    markdown.extend(('', '### 리뷰 첨부', *listed))
                continue
            if choice := choice_for(record):
                rows[-1]['choice'] = choice
                markdown.extend(('', '### 리뷰 선택', *(f'- {line}' for line in choice_lines(choice, fields['status']))))
            markdown.extend(('', f'### {note_label(fields["status"])}', fields['notes'] or '(없음)', '', '### 주요 원본 파일'))
            markdown.extend((f'- {source}' for source in sources) if sources else ('- (없음)',))
            markdown.extend(('', '### 리뷰 첨부', *(listed or ['- (없음)'])))
        return dict(reviews=rows, markdown='\n'.join(markdown) + '\n' if rows else '')

    def save_image(self, query, body, length, content_type):
        source = self.paths.resolve(query.get('path'), self.paths.edit_roots)
        if source.suffix.lower() not in IMAGES:
            raise HubError(400, msg('only_image_files_can_be_edited'))
        if not source.is_file():
            raise HubError(404, msg('original_image_file_not_found'))
        mode = query.get('mode')
        if mode == 'new_version':
            names = (f'{source.stem}_edit_{i:02d}.png' for i in range(1, 10000))
            expected_type = 'image/png'
        elif mode == 'overwrite':
            expected_type = OVERWRITE_TYPES.get(source.suffix.lower())
            if expected_type is None:
                raise HubError(400, msg('only_png_jpeg_and_webp_originals_can_2'))
            if not query.get('version'):
                raise HubError(400, msg('specify_the_original_version_to_overwrite'))
        else:
            raise HubError(400, msg('choose_how_to_save_the_image'))
        if content_type != expected_type:
            raise HubError(400, msg('the_output_format_does_not_match_the'))
        with staged_image(source.parent, image_upload(body, length, expected_type)) as temp, self.lock:
            if mode == 'overwrite':
                if not source.is_file():
                    raise HubError(404, msg('original_image_file_not_found'))
                if query['version'] != str(source.stat().st_mtime_ns):
                    raise HubError(409, msg('the_original_image_changed_refresh_and_reopen'))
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
            raise HubError(415, msg('this_file_type_cannot_be_imported'))
        if query.get('target') == 'inbox':
            if query.get('asset_id'):
                raise HubError(400, msg('you_cannot_select_an_inbox_and_an'))
            batch = safe_name(query.get('batch') or Path(name).stem)
            folder = self.paths.inbox / f'{datetime.now():%Y%m%d}_{batch}'
            roots = self.paths.edit_roots
        elif query.get('target') == 'folder':
            ref = query.get('path')
            folder = self.paths.resolve(ref, self.paths.edit_roots)
            if not visible_ref(ref):
                raise HubError(403, msg('files_cannot_be_placed_at_this_location'))
            if not folder.is_dir():
                raise HubError(404, msg('import_folder_not_found'))
            roots = self.paths.edit_roots
            if self.paths.audio_root and folder.is_relative_to(self.paths.audio_root) and ext not in AUDIO | {'.zip', '.7z'}:
                raise HubError(415, msg('the_audio_library_accepts_only_audio_files'))
        else:
            asset = self.catalog().asset(query.get('asset_id'))
            subfolder = TARGETS.get(query.get('target'))
            if subfolder is None or not asset.writable:
                raise HubError(403, msg('files_cannot_be_placed_at_this_location'))
            if asset.category == 'SourceAudio' and (ext not in AUDIO | {'.zip', '.7z'} or subfolder not in ('', 'Import')):
                raise HubError(415, msg('audio_assets_accept_only_audio_files_and'))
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
                        raise HubError(400, msg('the_file_transfer_was_interrupted'))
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
            raise HubError(400, msg('this_action_is_not_supported'))
        ref = data.get('path')
        path = self.paths.resolve(ref) if action == 'blender' else self.paths.media(ref)
        is_dir = path.is_dir()
        ext = path.suffix.lower()
        passive = IMAGES | AUDIO | VIDEO_TYPES.keys()
        can_open = ext in passive or is_text(path)
        if (action == 'blender' and ext != '.blend' or
                action == 'open' and not can_open or not is_dir and ext not in FILES and not is_text(path)):
            raise HubError(403, msg('this_action_cannot_be_performed_on_this'))
        if not (path.is_file() or action in ('explorer', 'folder') and is_dir):
            raise HubError(404, msg('file_or_folder_not_found'))
        if os.name != 'nt':
            raise HubError(501, msg('opening_apps_is_supported_only_on_windows'))
        system = Path(os.environ.get('SystemRoot', r'C:\Windows'))
        if action == 'folder' or action == 'explorer' and is_dir:
            show_on_screen(os.startfile, path if is_dir else self.paths.resolve(self.paths.rel(path.parent)))
            return {'opened': True}
        if action == 'open' and ext in passive:
            show_on_screen(os.startfile, path, 'open')
            return {'opened': True}
        if action == 'explorer':
            args = f'"{system / "explorer.exe"}" /select,"{path}"'
        else:
            exe = system / 'System32' / 'notepad.exe' if action == 'open' else blender_executable()
            args = [str(exe), str(path)]
        show_on_screen(subprocess.Popen, args, cwd=system, creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {'opened': True}

    def image_info(self, ref, requested_version):
        path = self.paths.media(ref)
        if path.suffix.lower() not in IMAGES:
            raise HubError(403, msg('only_image_files_can_be_inspected'))
        attachment = self.paths.attachment_root(ref)
        roots = (attachment,) if attachment else self.paths.read_roots
        try:
            _, info = checked_path(self.paths, ref, roots)
            if requested_version is not None and requested_version != str(info.st_mtime_ns):
                raise HubError(409, msg('the_image_changed_refresh_and_check_it'))
            with open_record(self.paths, ref, info, roots) as handle:
                return {'header': image_header(handle, path.suffix.lower())}
        except FileNotFoundError as exc:
            raise HubError(404, msg('image_file_not_found')) from exc

    def file_context(self, asset_id, ref=None):
        asset = self.catalog().asset(asset_id)
        file = next((item for item in asset.files if item['path'] == ref), None) if ref is not None else None
        if ref is not None and file is None:
            raise HubError(403, msg('this_file_is_not_registered_to_the'))
        item = self.paths.media(ref) if file else self.paths.resolve(self.paths.rel(asset.folder))
        if not (item.is_file() if file else item.is_dir()):
            raise HubError(404, msg('file_or_folder_not_found'))
        primary = None if file else next((candidate for candidate in asset.files if candidate['kind'] != 'support'), asset.files[0])
        return dict(absolute=str(item), relative=self.paths.rel(item), primary=primary,
                    engine_paths=sorted({link['path'] for link in asset.links}))


class Handler(BaseHTTPRequestHandler):
    server_version = 'GameAssetHub/1'
    refused = False

    def setup(self):
        self.request.settimeout(20)
        super().setup()

    def send_response(self, code, message=None):
        self.refused = code >= 400
        super().send_response(code, message)

    def finish(self):
        # Every connection ends here, after its reply and outside every lock.
        super().finish()
        headers = getattr(self, 'headers', None)  # Missing when the request could not even be read.
        if self.refused and headers and (headers.get('Content-Length', '0') != '0' or 'Transfer-Encoding' in headers):
            self.discard_body()

    def discard_body(self):
        """Take in what is still coming of a refused request, and keep none of it.

        A connection closed with something unread is reset, and then the sender may never see why it was refused. That can
        still happen to a body larger than DISCARD_BYTES or slower than DISCARD_SECONDS.
        """
        until, left, scrap = time.monotonic() + DISCARD_SECONDS, DISCARD_BYTES, bytearray(CHUNK)
        try:
            self.connection.shutdown(socket.SHUT_WR)
            while left > 0 and (wait := until - time.monotonic()) > 0:
                self.connection.settimeout(wait)
                taken = self.connection.recv_into(scrap)
                if not taken:
                    return
                left -= taken
        except OSError:  # The sender is gone, or the time is up.
            pass

    def log_request(self, code='-', size='-'):
        if isinstance(code, int) and code >= 500:
            super().log_request(code, size)

    def send_common(self, status, content_type, length, **headers):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(length))
        self.send_header('Cache-Control', headers.pop('Cache_Control',
                         'no-cache' if status in (200, 206, 304) and 'ETag' in headers else 'no-store'))
        ancestors = self.server.hub.paths.embed_origins
        if ancestors and self.from_afar and content_type.startswith('text/html'):
            # Another device has the dashboards that may show the hub under their private addresses.
            ancestors = (*ancestors, *(address for port, door in self.server.hub.dashboard_doors.items() for address in door.private(None, port) or ()))
        if policy := headers.pop('Plugin_Policy', None):
            # Every ancestor is checked, so a hub embedded elsewhere has to name that page here too.
            self.send_header('Content-Security-Policy', policy + ' '.join(("'self'", *ancestors)))
            self.send_header('X-DNS-Prefetch-Control', 'off')
        else:
            self.send_header('Content-Security-Policy', CSP + (' '.join(ancestors) or "'none'"))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('Referrer-Policy', 'no-referrer')
        for key, value in headers.items():
            self.send_header(key.replace('_', '-'), value)
        self.end_headers()

    @property
    def on_this_pc(self):
        return names_this_pc(self.headers.get('Host', ''), self.server.server_port) and not forwarded(self.headers)

    @property
    def from_afar(self):
        return bool(getattr(self, 'headers', None)) and forwarded(self.headers)

    def packed(self, data, headers):
        """Text for another device, which may be on a slow line."""
        if self.on_this_pc or len(data) < 1400 or 'gzip' not in self.headers.get('Accept-Encoding', ''):
            return data
        headers['Content_Encoding'] = 'gzip'
        return gzip.compress(data, 5)

    def send_json(self, status, value, **headers):
        data = self.packed(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8'), headers)
        self.send_common(status, 'application/json; charset=utf-8', len(data), X_Asset_Hub_Build=STARTED_BUILD, **headers)
        if self.command != 'HEAD':
            self.wfile.write(data)

    @property
    def page_visit(self):
        """Someone opened this address, instead of a page asking for data."""
        return self.command in ('GET', 'HEAD') and (self.headers.get('Sec-Fetch-Mode') == 'navigate' or urlsplit(self.path).path == APP_PATH)

    def refuse(self, status, problem):
        if not self.page_visit:
            return self.send_json(status, {'error': problem})
        wanted = [name.strip()[:2].lower() for name in self.headers.get('Accept-Language', '').split(',')]
        lang = next((name for name in wanted if name in LOCALES), 'en')
        data = REFUSAL.format(lang=lang, home=APP_PATH, text=escape(said(problem, lang)), link=escape(said(msg('open_the_hub'), lang))).encode('utf-8')
        self.send_common(status, 'text/html; charset=utf-8', len(data))
        if self.command != 'HEAD':
            self.wfile.write(data)

    def check_client(self):
        req_host = self.headers.get('Host', '')
        origin = self.headers.get('Origin')
        fetch_site = self.headers.get('Sec-Fetch-Site')
        req_path = urlsplit(self.path).path
        # A page allowed to embed the hub opens it from another origin; frame-ancestors decides which pages may.
        embedded = req_path in ('/', APP_PATH) and self.server.hub.paths.embed_origins and self.headers.get('Sec-Fetch-Dest') == 'iframe'
        # The installed app's own service worker passes a visit on, and then the destination is 'empty'.
        top_nav = (self.command in ('GET', 'HEAD') and not req_path.startswith('/api/') and
                   self.headers.get('Sec-Fetch-Mode') == 'navigate' and
                   (embedded or self.headers.get('Sec-Fetch-Dest') in ('document', 'empty', None)))
        if (self.client_address[0] not in ('127.0.0.1', '::1') or
                origin not in (None, f'http://{req_host}', f'https://{req_host}') or
                (not top_nav and fetch_site in ('cross-site', 'same-site'))):
            raise HubError(403, msg('this_address_can_only_be_used_from'))
        if not self.on_this_pc:
            if not self.server.hub.lets_in(self.headers, self.server.server_port):
                raise HubError(403, msg('phone_access_off' if from_own_device(self.headers) else 'this_address_can_only_be_used_from'))
            if req_path.startswith('/api/') and not req_path.startswith('/api/file/') and req_path not in FROM_AFAR['GET' if self.command == 'HEAD' else self.command]:
                raise HubError(403, msg('only_on_the_hub_pc'))
        if self.command in ('POST', 'DELETE') and self.headers.get('X-Asset-Hub') != '1':
            raise HubError(403, msg('only_requests_from_the_hub_are_allowed'))

    def length(self, maximum):
        lengths = self.headers.get_all('Content-Length', [])
        if self.headers.get('Transfer-Encoding') or len(lengths) != 1 or not re.fullmatch(r'[0-9]{1,12}', lengths[0]):
            raise HubError(411, msg('a_valid_transfer_length_is_required'))
        length = int(lengths[0])
        if length > maximum:
            raise HubError(413, msg('the_file_or_request_is_too_large'))
        if not length:
            raise HubError(400, msg('empty_requests_cannot_be_processed'))
        return length

    def read_body(self):
        if self.headers.get_content_type() != 'application/json':
            raise HubError(415, msg('a_json_request_is_required'))
        try:
            value = json.loads(self.rfile.read(self.length(256 * 1024)))
        except ValueError as exc:
            raise HubError(400, msg('check_the_json_format')) from exc
        if not isinstance(value, dict):
            raise HubError(400, msg('a_json_object_is_required'))
        return value

    def send_data(self, data, content_type, etag, **headers):
        if self.headers.get('If-None-Match') == etag:
            self.send_common(304, content_type, 0, ETag=etag, **headers)
            return
        data = self.packed(data, headers) if content_type.startswith(('text/', 'application/')) else data
        self.send_common(200, content_type, len(data), ETag=etag, **headers)
        if self.command != 'HEAD':
            self.wfile.write(data)

    def serve_static(self, path):
        data = path.read_bytes()
        content_type = ('application/manifest+json' if path.name == 'app-manifest.json' else
                        'text/html; charset=utf-8' if path.suffix == '.html' else TYPES.get(path.suffix) or mimetypes.guess_type(path.name)[0])
        if path.name == 'sw.js':
            # The words shown while the hub is unreachable, and in a notification, travel inside the worker,
            # because nothing can be fetched then.
            words = {lang: {key.removeprefix('offline_'): text for key, text in read_json(HOME / f'static/locales/{lang}.json').items()
                            if key.startswith(('offline_', 'push_'))} for lang in LOCALES}
            data = data.replace(b'__WORDS__', json.dumps(words, ensure_ascii=False).encode('utf-8'))
        if path.name == 'index.html' and not self.on_this_pc:
            data = data.replace(b'<html ', b'<html data-afar ', 1)  # Hides what another device may not do.
        self.send_data(data, content_type, f'"{blake2b(data, digest_size=12).hexdigest()}"')

    def serve_picture(self, path, width, stamped):
        """A small copy when it helps, or the file itself."""
        try:
            info = path.stat()
        except OSError as exc:
            raise HubError(404, msg('file_not_found_2')) from exc
        small = self.server.small_picture(path, info, int(width))
        if small is None:
            self.serve_file(path)
        else:
            # Without a version the address stays the same when the original changes.
            self.send_data(*small, f'"{info.st_mtime_ns:x}-{info.st_size:x}-{width}"',
                           Cache_Control='private, max-age=86400' if stamped else 'no-cache')

    def serve_file(self, path, attachment=False):
        try:
            file = path.open('rb')
        except (FileNotFoundError, IsADirectoryError, PermissionError) as exc:
            raise HubError(404, msg('file_not_found_2')) from exc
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
            raise HubError(409, msg('a_zip_export_is_already_in_progress'))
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
            if path == '/api/build' and self.command in ('GET', 'HEAD'):
                self.send_json(200, {'started': STARTED_BUILD, 'current': build_token()})
                return
            if path.startswith('/api/update'):
                if self.command in ('GET', 'HEAD') and path == '/api/update':
                    status = updater.status() if updater else dict(version=version(), auto=False, eligible=False,
                        error=update_issue(getattr(self.server, 'update_disabled', None)), update=None)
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
                raise HubError(404, msg('address_not_found'))
            if updater and self.command in ('POST', 'DELETE'):
                with updater.writing():
                    self.route()
            else:
                self.route()
        except HubError as exc:
            self.refuse(exc.status, exc.message)
        except UpdateError as exc:
            self.refuse(409, exc.message)
        except (ConnectionError, TimeoutError):
            return
        except ValueError:
            self.refuse(400, msg('the_request_value_or_data_format_is'))
        except OSError as exc:
            self.log_error('Local file operation failed: %s', exc)
            self.refuse(500, msg('could_not_read_or_write_the_program'))

    def route(self):
        try:
            request = urlsplit(self.path)
            query = {k: v[0] for k, v in parse_qs(request.query, max_num_fields=16).items()}
            path, part = request.path, query.get('of', 'assets')
            hub = self.server.hub
            if self.command == 'DELETE':
                if path == '/api/thumb-cache':
                    self.send_json(200, {'removed': hub.clear_cache()})
                elif path == '/api/review-attachment':
                    self.send_json(200, hub.change_attachment(query, delete=True))
                elif path == '/api/notifications/device':
                    self.send_json(200, hub.notifier.remove(query.get('id'), query.get('turn'), query.get('own') == '1'))
                else:
                    raise HubError(404, msg('address_not_found'))
            elif self.command == 'POST':
                if path == '/api/thumb':
                    if self.headers.get_content_type() != 'image/png':
                        raise HubError(415, msg('a_png_request_is_required'))
                    ref, stamp = query.get('path'), query.get('v')
                    if not stamp:
                        raise HubError(400, msg('specify_the_original_version'))
                    _, _, key = hub.thumb_source(ref, stamp, write=True)
                    length = self.length(MAX_THUMB)
                    data = self.rfile.read(length)
                    with hub.thumbs.lock:
                        _, _, current = hub.thumb_source(ref, stamp, write=True)
                        if key != current:
                            raise HubError(409, msg('the_original_changed_refresh_and_try_again'))
                        if len(data) != length or not hub.thumbs.put_thumb(key, data, valid_png):
                            raise HubError(400, msg('send_a_valid_png_thumbnail'))
                    self.send_json(201, {'cached': True})
                elif path == '/api/phone':
                    self.send_json(200, hub.phone(self.server.server_port, self.read_body().get('on') is True))
                elif path == '/api/notifications/key':
                    self.read_body()
                    self.send_json(200, hub.notifier.make_key())
                elif path == '/api/notifications/device':
                    address = None if self.on_this_pc else f'https://{self.headers["Host"].lower()}'
                    self.send_json(200, hub.notifier.add(self.read_body(), address))
                elif path == '/api/notifications/test':
                    self.send_json(200, hub.notifier.test(self.read_body().get('endpoint')))
                elif path == '/api/settings/taste':
                    self.send_json(200, hub.save_taste_settings(self.read_body()))
                elif path == '/api/settings/taste/open':
                    self.read_body()
                    self.send_json(200, hub.open_taste_folder())
                elif path == '/api/settings/languages':
                    self.send_json(201, hub.languages.create(self.read_body()))
                elif path == '/api/settings/languages/export':
                    self.send_json(200, hub.languages.export(self.read_body()))
                elif path == '/api/settings/languages/open':
                    self.read_body()
                    self.send_json(200, hub.open_language_folder())
                elif path == '/api/plugins/enable':
                    self.send_json(200, hub.plugins.enable(self.read_body()))
                elif path == '/api/plugins/disable':
                    self.send_json(200, hub.plugins.disable(self.read_body()))
                elif path == '/api/plugins/settings':
                    self.send_json(200, hub.plugins.configure(self.read_body()))
                elif path == '/api/plugins/install':
                    if self.headers.get_content_type() != 'application/zip':
                        raise HubError(415, msg('plugin_zip_invalid'))
                    raw = self.rfile.read(self.length(MAX_PLUGIN_ZIP))
                    self.send_json(201, hub.plugins.install(raw, replace=query.get('replace') == '1'))
                elif path == '/api/plugins/template':
                    self.send_json(201, hub.plugins.template(self.read_body()))
                elif path == '/api/plugins/remove':
                    self.send_json(200, hub.plugins.remove(self.read_body()))
                elif path == '/api/plugins/open':
                    self.read_body()
                    self.send_json(200, hub.open_plugin_folder())
                elif path == '/api/plugins/tags':
                    self.send_json(200, hub.plugin_tags(self.read_body()))
                elif path == '/api/review/draft':
                    self.send_json(200, hub.save_draft(self.read_body()))
                elif path == '/api/review/round':
                    self.send_json(200, hub.open_review_round(self.read_body()))
                elif path == '/api/review':
                    record, counts, warning = hub.save_review(self.read_body())
                    response = page_review(record)
                    if warning:
                        response['warning'] = warning
                    self.send_json(200, response, X_Asset_Hub_Unsent_Count=str(counts['unsent_count']),
                                   X_Asset_Hub_Pending_Count=str(counts['pending_count']),
                                   X_Asset_Hub_Inbox_Count=str(counts['inbox_count']),
                                   X_Asset_Hub_Inbox_Waiting_Count=str(counts['inbox_waiting_count']),
                                   X_Asset_Hub_Inbox_Reviewed_Count=str(counts['inbox_reviewed_count']),
                                   X_Asset_Hub_Inbox_Sendable_Count=str(counts['inbox_sendable_count']),
                                   X_Asset_Hub_Inbox_Delivered_Count=str(counts['inbox_delivered_count']),
                                   X_Asset_Hub_Badge_Count=str(counts['badge_count']))
                elif path == '/api/ai/send':
                    self.send_json(200, hub.ai_send(self.read_body(), part))
                elif path == '/api/review-inbox':
                    body = self.read_body()
                    items = body.get('items')
                    if items is None and 'asset_ids' in body:
                        ids = body.get('asset_ids')
                        if not isinstance(ids, list):
                            raise HubError(400, msg('check_the_asset_list_format'))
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
                        raise HubError(409, msg('a_duplicate_check_is_already_in_progress'))
                    try:
                        report = hub.file_tools.duplicates(hub.catalog(physical='file_paths' in data), data)
                    finally:
                        busy.release()
                    self.send_json(200, report)
                elif path == '/api/upload':
                    if self.headers.get_content_type() != 'application/octet-stream':
                        raise HubError(415, msg('a_binary_file_request_is_required'))
                    self.send_json(201, hub.upload(query, self.rfile, self.length(MAX_UPLOAD)))
                elif path == '/api/save-markup':
                    self.send_json(201, hub.save_attachment(query, self.rfile, self.length(MAX_IMAGE)))
                elif path == '/api/save-image':
                    status = 200 if query.get('mode') == 'overwrite' else 201
                    self.send_json(status, hub.save_image(query, self.rfile, self.length(MAX_IMAGE),
                                                         self.headers.get_content_type()))
                elif path == '/api/review-attachment':
                    self.send_json(200, hub.change_attachment(self.read_body()))
                elif path == '/api/action':
                    self.send_json(200, hub.action(self.read_body()))
                else:
                    raise HubError(404, msg('address_not_found'))
            elif path == '/':
                self.send_common(302, 'text/plain', 0, Location=APP_PATH + (f'?{request.query}' if request.query else ''))
            elif path in STATIC:
                self.serve_static(HOME / 'static' / STATIC[path])
            elif path in APP_ICONS:
                icon = b64decode(read_json(HOME / 'static/app-icons.json')[path[1:]])
                self.send_data(icon, 'image/png', f'"{blake2b(icon, digest_size=12).hexdigest()}"')
            elif path == '/api/phone':
                self.send_json(200, hub.phone(self.server.server_port))
            elif path == '/api/notifications':
                self.send_json(200, hub.notifier.status())
            elif path == '/api/notifications/waiting':
                self.send_json(200, {'waiting': page_counts(hub.reviews(), ())['inbox_waiting_count']})
            elif path == '/plugin-frame':
                page, policy = plugin_frame()
                self.send_common(200, 'text/html; charset=utf-8', len(page), Plugin_Policy=policy)
                if self.command != 'HEAD':
                    self.wfile.write(page)
            elif path == '/api/plugins':
                self.send_json(200, hub.plugins.listing())
            elif path == '/api/plugins/bundle':
                self.send_json(200, hub.plugins.bundle(query))
            elif path == '/api/plugins/allowed':
                hub.plugins.allowed(query, query.get('permission'))
                self.send_json(200, {})
            elif path == '/api/plugins/file':
                self.serve_file(hub.plugin_file(query), True)
            elif path == '/api/file' or path.startswith('/api/file/'):
                ref = query.get('path') if path == '/api/file' else unquote(path.removeprefix('/api/file/'))
                file = hub.paths.media(ref)
                if file.suffix.lower() not in FILES and not is_text(file):
                    raise HubError(403, msg('this_file_type_cannot_be_served'))
                if query.get('width') in SMALL_WIDTHS and file.suffix.lower() in IMAGES:
                    self.serve_picture(file, query['width'], 'v' in query)
                else:
                    self.serve_file(file, file.suffix.lower() not in BROWSER_MEDIA)
            elif path in ('/api/text', '/api/audio-info'):
                file = hub.paths.media(query.get('path'))
                if not (is_text(file) if path == '/api/text' else file.suffix.lower() in AUDIO):
                    raise HubError(403, msg('this_file_type_cannot_be_served'))
                if not file.is_file():
                    raise HubError(404, msg('file_not_found_2'))
                if path == '/api/text':
                    self.send_json(200, text_preview(file))
                else:
                    self.send_json(200, {'pcm': pcm_wave_header(file) if file.suffix.lower() == '.wav' else None})
            elif path in ('/api/image-info', '/api/image-meta'):
                self.send_json(200, hub.image_info(query.get('path'), query.get('version')))
            elif path == '/api/tree':
                self.send_json(200, hub.inventory().tree())
            elif path == '/api/review-picture':
                ref = query.get('path')
                relative_parts(ref)
                node = hub.browser().live_folder(ref.rpartition('/')[0] or '.', False)
                file = next((row for row in node.files if row['path'] == ref), None)
                if file is None:
                    raise HubError(404, msg('could_not_find_the_review_file_in'))
                self.send_json(200, file)
            elif path == '/api/folder-filter-index':
                self.send_json(200, [dict(path=file['path'], folder=file['folder'], kind=file['kind'],
                                          asset_id=file['asset_id'], stages=file['stages'])
                                     for file in hub.browser(fresh=True).files.values()])
            elif path == '/api/folder':
                mode = query.get('recursive', '0')
                if mode not in ('0', '1'):
                    raise HubError(400, msg('check_the_subfolder_scope'))
                ref, recursive = query.get('path', ''), mode == '1'
                browser = hub.browser(fresh=recursive and ref in ('', 'all'))
                self.send_json(200, browser.folder(ref, recursive, hub.reviews(), hub.thumbs.keys()))
            elif path == '/api/recent':
                limit = query.get('limit', '80')
                if not re.fullmatch(r'[0-9]{1,3}', limit) or not 1 <= int(limit) <= 500:
                    raise HubError(400, msg('enter_a_recently_modified_file_count_between'))
                self.send_json(200, hub.browser(fresh=True).recent(int(limit), query.get('kind'), query.get('root'),
                                                        hub.reviews(), hub.thumbs.keys()))
            elif path == '/api/thumb':
                data = hub.thumbnail(query.get('path'), query.get('v'))
                if data is None:
                    self.send_common(204, 'image/png', 0)
                else:
                    # Without a version the address stays the same when the original changes.
                    self.send_common(200, 'image/png', len(data),
                                     Cache_Control='public, max-age=3600' if query.get('v') else 'no-cache')
                    if self.command != 'HEAD':
                        self.wfile.write(data)
            elif path == '/api/blend-preview':
                glb_path = hub.blend_preview_glb(query.get('path'), query.get('v'))
                self.serve_file(glb_path)
            elif path == '/api/organization':
                self.send_json(200, hub.organization.read())
            elif path == '/api/config':
                self.send_json(200, hub.config())
            elif path == '/api/settings/taste':
                self.send_json(200, hub.taste_settings())
            elif path == '/api/settings/languages':
                self.send_json(200, hub.languages.listing(query.get('selected')))
            elif path == '/api/file-context':
                self.send_json(200, hub.file_context(query.get('id'), query.get('path')))
            elif path == '/api/catalog/signature':
                reviews = part_of(hub.reviews(), part)
                # The page of the questions shows no library, so nobody has to look through the folders for it.
                self.send_json(200, {**(hub.inventory().report if part != 'questions' else {}), **review_counts(reviews),
                                     'review_revision': review_revision(reviews), 'taste_enabled': hub.asks_reason()})
            elif path == '/api/assets':
                catalog = hub.catalog(fresh=True)
                reviews = hub.reviews()
                self.send_json(200, dict(assets=[a.summary(reviews.get(a.id, {})) for a in catalog.assets.values()],
                                         counts=catalog.counts(), folder_tree=catalog.folder_tree, signature=catalog.signature,
                                         taste_enabled=hub.asks_reason(), warnings=hub.catalog_warnings(catalog), **hub.config(), **page_counts(reviews, ()),
                                         **({'engine_sync': catalog.engine_sync} if catalog.engine_sync is not None else {})))
            elif path == '/api/asset':
                asset_id = query.get('id')
                self.send_json(200, hub.asset_detail(asset_id))
            elif path == '/api/ai/status':
                self.send_json(200, hub.ai_status(part))
            elif path == '/api/ai/mcp-config':
                self.send_json(200, hub.mcp_configs)
            elif path == '/api/reviews':
                reviews = part_of(hub.reviews(), part)
                rows = hub.review_rows(query.get('status', 'pending'), reviews=reviews, include_choice=True)
                self.send_json(200, dict(reviews=rows, **review_counts(reviews)))
            elif path == '/api/review-inbox':
                reviews = part_of(hub.reviews(), part)
                self.send_json(200, dict(items=hub.review_inbox_rows(query.get('scope', 'all'), reviews=reviews),
                                         **review_counts(reviews)))
            elif path == '/api/review-queue':
                reviews = part_of(hub.reviews(), part)
                self.send_json(200, dict(items=hub.review_inbox_rows(reviews=reviews, queue=True),
                                         **review_counts(reviews)))
            elif path == '/api/review-deliveries':
                reviews = part_of(hub.reviews(), part)
                self.send_json(200, dict(reviews=hub.delivered_reviews(reviews), **review_counts(reviews)))
            elif path == '/api/reviews/pending':
                self.send_json(200, {k: public_review(v) for k, v in sorted(hub.reviews().items())
                                     if v.get('status') == 'changes' and review_request_state(v) != 'waiting'})
            elif path == '/api/reviews/handoff':
                self.send_json(200, hub.review_handoff(query.get('status', 'changes'), query.get('id'), part))
            elif path == '/api/review':
                record = hub.reviews().get(query.get('id'))
                self.send_json(200, page_review(record) if record is not None else {})
            elif path == '/api/engine-sync' and hub.paths.adapter:
                catalog = hub.catalog(fresh=True)
                registry = {'registry_present': catalog.engine_sync in ('ready', 'invalid')} if hub.paths.qa_root else {}
                self.send_json(200, dict(status=catalog.engine_sync, **registry,
                                         assets={a.id: catalog.links(a) for a in catalog.assets.values() if a.links},
                                         warnings=hub.catalog_warnings(catalog)))
            else:
                raise HubError(404, msg('address_not_found'))
        except HubError as exc:
            self.refuse(exc.status, exc.message)
        except (ConnectionError, TimeoutError):
            return
        except ThumbnailLocationError:
            self.refuse(403, msg('the_thumbnail_cache_must_be_a_real'))
        except ValueError:
            self.refuse(400, msg('the_request_value_or_data_format_is'))
        except OSError as exc:
            self.log_error('Local file operation failed: %s', exc)
            self.refuse(500, msg('could_not_read_or_write_project_files'))

    do_GET = do_HEAD = do_POST = do_DELETE = dispatch


def small_picture(path, info, width):
    """The picture no wider than asked, as (data, type), or None when the original is the better answer."""
    if info.st_size < 60_000:
        return None
    try:  # Optional, and slow to load, so the hub does not wait for it at the start.
        from PIL import Image, ImageOps
    except ImportError:
        return None
    try:
        with Image.open(path) as picture:
            if getattr(picture, 'is_animated', False):
                return None
            picture.draft('RGB', (width, width * 4))
            picture = ImageOps.exif_transpose(picture)
            clear = (picture.mode in ('LA', 'PA') or 'transparency' in picture.info or
                     picture.mode == 'RGBA' and picture.getextrema()[3][0] < 255)
            picture = picture.convert('RGBA' if clear else 'RGB')
            picture.thumbnail((width, width * 4))
            kind, output = 'webp' if clear else 'jpeg', io.BytesIO()
            picture.save(output, kind, quality=82)
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    return (output.getvalue(), f'image/{kind}') if output.tell() < info.st_size else None


class HubServer(ThreadingHTTPServer):
    # A page load opens many connections at once; past the default of 5 waiting ones Windows refuses the rest.
    request_queue_size = 64
    # On Windows this would let a second hub take a port that is being served.
    allow_reuse_address = False

    def server_bind(self):
        take_alone(self.socket)
        super().server_bind()

    def __init__(self, *args):
        self.small_lock = Lock()
        self.small = {}
        self.decoding = BoundedSemaphore(2)
        self.room = BoundedSemaphore(MAX_REQUESTS)
        super().__init__(*args)

    def process_request(self, request, client_address):
        if not self.room.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.room.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.room.release()

    def small_picture(self, path, info, width):
        """A small copy for a slow line. The most recent ones stay in memory; whoever asks for one being made waits for it."""
        key = path, info.st_mtime_ns, info.st_size, width
        with self.small_lock:
            made = self.small.pop(key, None)
            mine = made is None
            if mine:
                made = Future()
            self.small[key] = made
        if mine:
            try:
                with self.decoding:
                    made.set_result(small_picture(path, info, width))
            except BaseException as exc:
                made.set_exception(exc)
            with self.small_lock:
                room = MAX_SMALL_PICTURES
                for old, copy in reversed(list(self.small.items())):
                    if not copy.done():
                        continue
                    failed = copy.exception() is not None
                    room -= 0 if failed else len(copy.result()[0]) if copy.result() else 1024
                    if failed or room < 0:
                        del self.small[old]
        return made.result()


def create_server(repo, port=8765, config=None, *, config_path=None, state_override=None, title_override=None,
                  plugins=True):
    hub = Hub(Paths(repo, config), config_path, state_override=state_override, title_override=title_override,
              plugins=plugins)
    try:
        server = HubServer(('127.0.0.1', port), Handler)
    except OSError as exc:
        raise OSError(f'Port {port} cannot be used. Another hub or program may already be using it. '
                      f'Stop that one, or start this hub with --port and another number. ({exc})') from exc
    server.hub = hub
    return server


def supervisor_pipe():
    """The pipe that closes when the launcher ends.

    A blocking read of the standard input stops every later library load on Windows (Pillow, NumPy),
    so the pipe moves to its own descriptor and the standard input becomes empty.
    """
    try:
        lifeline = os.dup(sys.stdin.fileno())
        if not stat.S_ISFIFO(os.fstat(lifeline).st_mode):
            raise ValueError
    except (AttributeError, OSError, ValueError) as exc:
        raise RuntimeError('A supervised hub needs the pipe of its launcher. Start server.py without ASSETHUB_SUPERVISED.') from exc
    with open(os.devnull, 'rb') as empty:
        os.dup2(empty.fileno(), sys.stdin.fileno())
    return lifeline


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dir', type=Path, help='Browse one directory without loading a config file')
    parser.add_argument('--port', type=int, default=8765, help='Port to use (0: choose an ephemeral port)')
    parser.add_argument('--no-browser', action='store_true', help='Do not open the browser')
    parser.add_argument('--repo-root', type=Path, help='Override the project root for configured paths')
    parser.add_argument('--config', type=Path, help='Load this config file instead of discovering it')
    parser.add_argument('--state-dir', help='Override the state directory (absolute or project-relative)')
    parser.add_argument('--title', help='Override the display title')
    parser.add_argument('--embed-origin', action='append', metavar='ORIGIN',
                        help='Let a local page show the hub in a frame, such as http://127.0.0.1:4174 (repeatable)')
    parser.add_argument('--no-plugins', action='store_true', help='Start without loading any plugin')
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
        config = cli_overrides(config, args.state_dir, args.title, args.embed_origin)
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
            for origin in args.embed_origin or ():
                launch += ['--embed-origin', origin]
            if args.no_plugins:
                launch.append('--no-plugins')
            if hasattr(signal, 'SIGBREAK'):
                signal.signal(signal.SIGBREAK, signal.default_int_handler)
            return supervise(launch, paths.state_dir, protected, not args.no_browser)
        lifeline = supervisor_pipe()
        server = create_server(repo, args.port, config, config_path=config_path, state_override=args.state_dir,
                               title_override=args.title, plugins=not args.no_plugins)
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

        Thread(target=server.hub.notifier.run, daemon=True).start()
        state = UpdateState(server.hub.paths.state_dir)
        if os.environ.get('ASSETHUB_UPDATES_DISABLED') == '1':
            server.update_disabled = state.data.get('error') or msg('running_the_previous_version_check_the_installation')
        else:
            server.updater = UpdateWorker(state, queue_restart)
            Thread(target=server.updater.run, daemon=True).start()
        write_object(handoff / 'ready.json', dict(port=server.server_port, version=state.current, title=server.hub.paths.title))

        def watch_supervisor():
            os.read(lifeline, 1)
            server.shutdown()

        Thread(target=watch_supervisor, daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return UPDATE_EXIT if restart else 0


if __name__ == '__main__':
    raise SystemExit(main())
