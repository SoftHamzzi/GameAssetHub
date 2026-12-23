"""Record Niagara systems as .fxrec files for GameAssetHub. Run inside an open Unreal Editor (made and tested with 5.9).

    import sys; sys.path.insert(0, r'C:/GameAssetHub/exporters/unreal')
    import record_niagara
    record_niagara.record('/Game/VFX/NS_Spark', r'D:/Library/Fx')             # one system
    record_niagara.record('/Game/VFX', r'D:/Library/Fx', seconds=4)           # every system in a folder, same subfolders
    record_niagara.record({'/Game/VFX/NS_Spark': {'User.Color': [1, .6, .2, 1]}}, r'D:/Library/Fx')

Each system runs at a fixed time step on a temporary actor far above the level: once to find how large the picture has
to be, then once for the recording. That one run gives the particle data (UNiagaraSimCache) and the engine reference
pictures, so both show the same particles. Nothing in the project is saved, every temporary actor is removed and the
undo list gets no step of its own. The file format is described in docs/fxrec.md.
"""

from array import array
import contextlib
import json
import math
from pathlib import Path
import re
import struct
import tempfile
import time
import traceback
import zipfile
import zlib

import unreal

FORMAT = 'fxrec'
VERSION = 1
SHEET = 4096                          # largest side of a reference sheet
# What a reader accepts (docs/fxrec.md).
MOST_FRAMES, MOST_FPS, MOST_BYTES = 36000, 240, 512 * 1024 ** 2
MOST_RENDERERS, MOST_MATERIALS, MOST_PARTICLES, MOST_VERTICES, MOST_PIXELS = 256, 256, 1_000_000, 2_000_000, 128 * 1024 ** 2
ORIGIN = (0.0, 0.0, 50000.0)          # above the level, inside the first large-world tile
VIEW = (-0.6, -0.6, 0.45)             # from the effect towards the reference camera, engine axes
FOV = 40.0
CM = 0.01
# Show flags off for the reference: neutral exposure (scale 1.0), no colour grading of the open level, no lens effects, no sky.
FLAGS_OFF = ('EyeAdaptation', 'LocalExposure', 'ColorGrading', 'Bloom', 'Vignette', 'MotionBlur', 'AntiAliasing', 'TemporalAA', 'Fog', 'VolumetricFog',
             'Atmosphere', 'Cloud', 'Grain', 'LensFlares', 'DepthOfField', 'PostProcessMaterial')
BLENDS = {'BLEND_OPAQUE': 'opaque', 'BLEND_MASKED': 'masked', 'BLEND_TRANSLUCENT': 'translucent',
          'BLEND_ADDITIVE': 'additive', 'BLEND_MODULATE': 'modulate', 'BLEND_ALPHA_COMPOSITE': 'translucent'}


# ------------------------------------------------------------------------------------------------ axes and small maths
# Unreal is left-handed, Z up, centimetres; the file is glTF style: right-handed, Y up, metres.

def axes(v):
    return (v[0], v[2], v[1])


def quat_axes(q):
    return (-q[0], -q[2], -q[1], q[3])


def quat_mul(a, b):
    """Rotation b first, then a."""
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz)


def quat_rotate(q, v):
    x, y, z, w = q
    tx, ty, tz = 2 * (y * v[2] - z * v[1]), 2 * (z * v[0] - x * v[2]), 2 * (x * v[1] - y * v[0])
    return (v[0] + w * tx + y * tz - z * ty, v[1] + w * ty + z * tx - x * tz, v[2] + w * tz + x * ty - y * tx)


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def normal(v, fallback):
    size = math.sqrt(sum(c * c for c in v))
    return tuple(c / size for c in v) if size > 1e-6 else fallback


def quat_basis(x, y, z):
    """Quaternion of the rotation whose columns are x, y, z."""
    trace = x[0] + y[1] + z[2]
    if trace > 0:
        s = 2 * math.sqrt(1 + trace)
        q = ((y[2] - z[1]) / s, (z[0] - x[2]) / s, (x[1] - y[0]) / s, s / 4)
    elif x[0] >= y[1] and x[0] >= z[2]:
        s = 2 * math.sqrt(max(1e-12, 1 + x[0] - y[1] - z[2]))
        q = (s / 4, (y[0] + x[1]) / s, (z[0] + x[2]) / s, (y[2] - z[1]) / s)
    elif y[1] >= z[2]:
        s = 2 * math.sqrt(max(1e-12, 1 + y[1] - x[0] - z[2]))
        q = ((y[0] + x[1]) / s, s / 4, (z[1] + y[2]) / s, (z[0] - x[2]) / s)
    else:
        s = 2 * math.sqrt(max(1e-12, 1 + z[2] - x[0] - y[1]))
        q = ((z[0] + x[2]) / s, (z[1] + y[2]) / s, s / 4, (x[1] - y[0]) / s)
    return normal(q, (0, 0, 0, 1))


def quat_facing(direction):
    """The engine's mesh facing matrix: X along the direction, Z as near up as it goes (NiagaraMeshParticleUtils.ush)."""
    x = normal(direction, (1, 0, 0))
    y = normal(cross((0, 0, 1) if abs(x[2]) < .999 else (0, 1, 0), x), (0, 1, 0))
    return quat_basis(x, y, cross(x, y))


# ------------------------------------------------------------------------------------------------ files

def png(path, width, height, rgba):
    rows = b''.join(b'\0' + rgba[y * width * 4:(y + 1) * width * 4] for y in range(height))

    def chunk(kind, body):
        return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body))
    Path(path).write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0)) +
                           chunk(b'IDAT', zlib.compress(rows, 9)) + chunk(b'IEND', b''))


def png_pixels(path):
    """How many pixels a PNG on disk has. The engine reports nothing when it could not write one."""
    head = path.read_bytes()[:24] if path.exists() else b''
    if len(head) < 24 or head[:8] != b'\x89PNG\r\n\x1a\n':
        raise RuntimeError(f'The editor could not write {path.name}.')
    width, height = struct.unpack('>II', head[16:])
    return width * height


def srgb(value):
    value = min(1.0, max(0.0, value))
    return value * 12.92 if value <= .0031308 else 1.055 * value ** (1 / 2.4) - .055


def write_glb(path, primitives):
    """primitives: [(name, positions, normals, uvs, indices)], already in file axes."""
    body, views, accessors, parts, materials = bytearray(), [], [], [], []

    def add(values, kind, component, target, count, **limits):
        while len(body) % 4:
            body.append(0)
        views.append({'buffer': 0, 'byteOffset': len(body), 'byteLength': len(values) * values.itemsize, 'target': target})
        body.extend(values.tobytes())
        accessors.append({'bufferView': len(views) - 1, 'componentType': component, 'count': count, 'type': kind, **limits})
        return len(accessors) - 1

    for name, positions, normals, uvs, indices in primitives:
        flat = array('f', [c for p in positions for c in p])
        attributes = {'POSITION': add(flat, 'VEC3', 5126, 34962, len(positions),
                                      min=[min(flat[i::3]) for i in range(3)], max=[max(flat[i::3]) for i in range(3)]),
                      'NORMAL': add(array('f', [c for n in normals for c in n]), 'VEC3', 5126, 34962, len(normals)),
                      'TEXCOORD_0': add(array('f', [c for uv in uvs for c in uv]), 'VEC2', 5126, 34962, len(uvs))}
        parts.append({'attributes': attributes, 'indices': add(array('I', indices), 'SCALAR', 5125, 34963, len(indices)),
                      'material': len(materials)})
        materials.append({'name': name})
    while len(body) % 4:
        body.append(0)
    head = json.dumps({'asset': {'version': '2.0', 'generator': 'GameAssetHub record_niagara'}, 'scene': 0,
                       'scenes': [{'nodes': [0]}], 'nodes': [{'mesh': 0}], 'meshes': [{'primitives': parts}],
                       'materials': materials, 'accessors': accessors, 'bufferViews': views,
                       'buffers': [{'byteLength': len(body)}]}, separators=(',', ':')).encode()
    head += b' ' * (-len(head) % 4)
    Path(path).write_bytes(struct.pack('<4sII', b'glTF', 2, 28 + len(head) + len(body)) +
                           struct.pack('<I4s', len(head), b'JSON') + head + struct.pack('<I4s', len(body), b'BIN\0') + body)


# ------------------------------------------------------------------------------------------------ engine helpers

def prop(obj, name, default=None):
    try:
        return obj.get_editor_property(name)
    except Exception:  # not every version exposes every property
        return default


def enum(value):
    return getattr(value, 'name', str(value))


def world():
    return unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()


def actors():
    return unreal.get_editor_subsystem(unreal.EditorActorSubsystem)


@contextlib.contextmanager
def no_undo():
    """Temporary actors get no undo step of their own. Started from a tool that already has one open, as MCP servers do, the
    placing and removing become part of that step: the engine cannot cancel only a part (UTransBuffer::Cancel)."""
    index = unreal.SystemLibrary.begin_transaction('GameAssetHub', 'Record effect', None)
    try:
        yield
    finally:
        if index == 0:
            unreal.SystemLibrary.cancel_transaction(index)
        elif index > 0:
            unreal.SystemLibrary.end_transaction()


def spawn(keep, kind, at, turn):
    """A temporary actor; `keep` (contextlib.ExitStack) removes it however the recording ends."""
    with no_undo():
        actor = actors().spawn_actor_from_class(kind, at, turn, True)
        if actor is None:
            raise RuntimeError(f'The editor could not place a temporary {kind.__name__}.')
        keep.callback(remove, actor)
    return actor


def remove(actor):
    with no_undo():
        if not actors().destroy_actor(actor):
            raise RuntimeError(f'A temporary actor is still in the level: {actor.get_name()}')


def canvas(target, draw):
    """Draw on a render target without clearing it."""
    surface, _size, context = unreal.RenderingLibrary.begin_draw_canvas_to_render_target(world(), target)
    try:
        draw(surface)
    finally:
        unreal.RenderingLibrary.end_draw_canvas_to_render_target(world(), context)


def make_target(keep, width, height, form):
    target = unreal.RenderingLibrary.create_render_target2d(
        world(), width, height, getattr(unreal.TextureRenderTargetFormat, form), unreal.LinearColor(0, 0, 0, 1), False, False)
    if target is None:
        raise RuntimeError('The editor could not create a render target. Run this in an editor with rendering on.')
    keep.callback(unreal.RenderingLibrary.release_render_target2d, target)
    return target


def dirty():
    lib = unreal.EditorLoadingAndSavingUtils
    return sorted(p.get_name() for p in [*lib.get_dirty_map_packages(), *lib.get_dirty_content_packages()])


def set_user(component, values):
    for name, value in (values or {}).items():
        if isinstance(value, bool):
            component.set_variable_bool(name, value)
        elif isinstance(value, int):
            component.set_variable_int(name, value)
        elif isinstance(value, float):
            component.set_variable_float(name, value)
        elif len(value) == 2:
            component.set_variable_vec2(name, unreal.Vector2D(*value))
        elif len(value) == 3:
            component.set_variable_vec3(name, unreal.Vector(*value))
        else:
            component.set_variable_linear_color(name, unreal.LinearColor(*value))


# ------------------------------------------------------------------------------------------------ materials

class Materials:
    """Bakes each material once: what it draws on a quad with a white, opaque particle colour."""

    def __init__(self, folder):
        self.folder, self.rows, self.index = folder, [], {}

    def add(self, material, grid=(1, 1)):
        key = (material.get_path_name() if material else '', tuple(grid))
        if key not in self.index:
            self.index[key] = len(self.rows)
            self.rows.append(self.bake(material, grid, len(self.rows)))
        return self.index[key]

    def bake(self, material, grid, index):
        if material is None:
            return {'name': '', 'blend': 'opaque', 'shading': 'unlit', 'notes': ['no_material']}
        base = material.get_base_material()
        mode = enum(material.get_blend_mode())
        lib = unreal.MaterialEditingLibrary
        expressions = list(lib.get_material_expressions(base) or [])

        def has(*kinds):
            return any(isinstance(e, tuple(getattr(unreal, k) for k in kinds if hasattr(unreal, k))) for e in expressions)

        functions = has('MaterialExpressionMaterialFunctionCall')
        opacity = lib.get_material_property_input_node(base, unreal.MaterialProperty.MP_OPACITY)
        unlit = enum(prop(base, 'shading_model')) == 'MSM_UNLIT'
        colored = functions or has('MaterialExpressionParticleColor') or not expressions
        row = {'name': str(material.get_name()), 'blend': BLENDS.get(mode, 'translucent'),
               'shading': 'unlit' if unlit else 'lit', 'two_sided': bool(prop(base, 'two_sided', False)),
               'particle_color': colored, 'particle_alpha': colored and (opacity is not None or mode == 'BLEND_TRANSLUCENT'),
               'notes': []}
        if mode not in BLENDS:
            row['notes'].append('blend_mode')
        if has('MaterialExpressionTime', 'MaterialExpressionPanner'):
            row['notes'].append('time')
        if has('MaterialExpressionDynamicParameter'):
            row['notes'].append('dynamic_parameter')
        if has('MaterialExpressionSceneTexture', 'MaterialExpressionSceneColor'):
            row['notes'].append('scene_color')
        if has('MaterialExpressionDepthFade', 'MaterialExpressionSceneDepth'):
            row['notes'].append('scene_depth')
        if not unlit:
            row['notes'].append('lit')

        textures = [t for t in lib.get_used_textures(base) or [] if isinstance(t, unreal.Texture2D)]
        sheet = None
        if grid[0] * grid[1] > 1:
            node = next((e for e in expressions if isinstance(e, unreal.MaterialExpressionParticleSubUV)), None)
            sheet = prop(node, 'texture') if node else None
            sheet = sheet or max(textures, key=lambda t: t.blueprint_get_size_x(), default=None)
        size = 256
        if textures:
            size = min(1024 if sheet else 512, max(256, *(t.blueprint_get_size_x() for t in textures)))
        black = white = None
        if sheet is None:
            draw = lambda target: unreal.RenderingLibrary.draw_material_to_render_target(world(), target, material)
            black, white = self.shot(size, 0.0, draw), self.shot(size, 1.0, draw)
            if not unlit and not any(max(c.r, c.g, c.b) > .004 for c in black):
                color = next((t for t in textures if prop(t, 'srgb', False)), None)
                if color:
                    black = self.lay(color, size)
                else:
                    black = [unreal.LinearColor(.5, .5, .5, 1)] * (size * size)
                    row['notes'].append('no_color')
                opaque = row['blend'] in ('opaque', 'masked')
                cover = [1.0] * (size * size) if opaque else self.cover(self.shot(size, 0.0, draw), white)
                pixels = [(c.r * a, c.g * a, c.b * a, a) for c, a in zip(black, cover)]
            else:
                pixels = [(b.r, b.g, b.b, a) for b, a in zip(black, self.cover(black, white))]
                if row['blend'] == 'modulate':
                    pixels = [(w.r, w.g, w.b, 1.0) for w in white]
        else:
            # A flipbook cell cannot be chosen on a canvas, so the sheet itself is used; the graph around it is lost.
            row['notes'].append('flipbook_texture')
            colors = self.lay(sheet, size)
            flat = min(c.a for c in colors) > .996
            if row['blend'] == 'translucent':
                pixels = [((c.r, c.g, c.b, max(c.r, c.g, c.b)) if flat else (c.r * c.a, c.g * c.a, c.b * c.a, c.a)) for c in colors]
            else:
                pixels = [(c.r * c.a, c.g * c.a, c.b * c.a, 1.0) for c in colors]
        if row['blend'] in ('additive', 'modulate', 'opaque'):
            pixels = [(r, g, b, 1.0) for r, g, b, _a in pixels]
        peak = max(max(p[:3]) for p in pixels)
        if row['blend'] != 'opaque' and peak < .004 and max(p[3] for p in pixels) < .01:
            row['notes'].append('empty_bake')
        first = pixels[0]
        if all(max(abs(a - b) for a, b in zip(p, first)) < .004 for p in pixels):
            row['color'] = [round(max(0.0, c), 5) for c in first]
            return row
        scale = max(peak, .001) if peak > 1 or peak < .5 else 1.0
        row['intensity'] = round(scale, 5)
        row['texture'] = f'material_{index}.png'
        table = [round(255 * srgb(i / 4095)) for i in range(4096)]
        data = bytearray()
        for r, g, b, a in pixels:
            data += bytes((table[min(4095, max(0, int(r / scale * 4095 + .5)))], table[min(4095, max(0, int(g / scale * 4095 + .5)))],
                           table[min(4095, max(0, int(b / scale * 4095 + .5)))], min(255, max(0, int(a * 255 + .5)))))
        png(self.folder / row['texture'], size, size, bytes(data))
        return row

    @staticmethod
    def cover(black, white):
        """Opacity from the same picture over black and over white."""
        return [min(1.0, max(0.0, 1 - ((w.r - b.r) + (w.g - b.g) + (w.b - b.b)) / 3)) for b, w in zip(black, white)]

    @staticmethod
    def shot(size, level, draw):
        with contextlib.ExitStack() as keep:
            target = make_target(keep, size, size, 'RTF_RGBA16F')
            unreal.RenderingLibrary.clear_render_target2d(world(), target, unreal.LinearColor(level, level, level, 1))
            draw(target)
            pixels = unreal.RenderingLibrary.read_render_target_raw(world(), target, False)
        if not pixels:
            raise RuntimeError('The editor could not read a render target back.')
        return pixels

    def lay(self, texture, size):
        """A texture as linear colour and alpha."""
        full = lambda surface: surface.draw_texture(
            texture, unreal.Vector2D(0, 0), unreal.Vector2D(size, size), unreal.Vector2D(0, 0), unreal.Vector2D(1, 1),
            unreal.LinearColor(1, 1, 1, 1), unreal.BlendMode.BLEND_OPAQUE)
        return self.shot(size, 0.0, lambda target: canvas(target, full))


# ------------------------------------------------------------------------------------------------ renderers

def bound(renderer, name, default):
    """The particle attribute a renderer reads. The binding has no public fields, so its text form is read."""
    binding = prop(renderer, name)
    if binding is None:
        return default
    names = re.findall(r'Name="([^"]+)"', binding.export_text())
    found = next((n for n in names if n.startswith('Particles.')), None)
    return found.removeprefix('Particles.') if found else default


def recordable(renderer):
    """Whether its positions are known to come from the particles, not from an emitter or system value or an unknown place."""
    return enum(prop(renderer, 'source_mode', None)) != 'EMITTER' and bound(renderer, 'position_binding', None) is not None


def renderer_lists(system):
    """[(emitter name, [renderer, ...])] in draw order."""
    emitters, owners = [], {}
    for handle in prop(system, 'emitter_handles', []) or []:
        if not handle.is_enabled:
            continue
        rows = []
        emitters.append((str(handle.name), rows))
        if handle.stateless_emitter:
            owners[handle.stateless_emitter.get_path_name()] = rows
        for path in re.findall(r"'\"?([^'\"]+)\"?'", handle.export_text()):
            owners.setdefault(path, rows)
    for renderer in unreal.ObjectIterator(unreal.NiagaraRendererProperties):
        rows = owners.get(renderer.get_outer().get_path_name()) if renderer.get_outer() else None
        if rows is not None and prop(renderer, 'is_enabled', True):
            rows.append(renderer)
    for _name, rows in emitters:
        rows.sort(key=lambda r: (prop(r, 'sort_order_hint', 0) or 0, r.get_name()))
    return emitters


class Frame:
    """One captured frame of one emitter; every attribute is read at most once."""

    def __init__(self, cache, emitter):
        self.cache, self.emitter, self.read, self.places, self.count = cache, emitter, {}, {}, 0

    def place(self, name):
        """Where the particles are for a renderer that reads this attribute; none when the effect does not have it."""
        if name not in self.places:
            rows = self.places[name] = [(p.x - ORIGIN[0], p.y - ORIGIN[1], p.z - ORIGIN[2])
                                        for p in self.cache.read_position_attribute(name, self.emitter, True, 0) or []]
            if len(rows) > self.count:
                self.count = len(rows)
                self.read.clear()
        return self.places[name]

    def unreadable(self, name):
        """There are particles, but not at this attribute."""
        return not self.place(name) and bool(self.cache.read_color_attribute('Color', self.emitter, 0) or
                                             self.cache.read_float_attribute('Age', self.emitter, 0))

    def get(self, kind, name, fallback):
        key = (kind, name)
        if key not in self.read:
            cache, emitter = self.cache, self.emitter
            if kind == 'float':
                rows = [(v,) for v in cache.read_float_attribute(name, emitter, 0) or []]
            elif kind == 'int':
                rows = [(v,) for v in cache.read_int_attribute(name, emitter, 0) or []]
            elif kind == 'vec2':
                rows = [(v.x, v.y) for v in cache.read_vector2_attribute(name, emitter, 0) or []]
            elif kind == 'vec3':
                rows = [(v.x, v.y, v.z) for v in cache.read_vector_attribute(name, emitter, 0) or []]
            elif kind == 'color':
                rows = [(v.r, v.g, v.b, v.a) for v in cache.read_color_attribute(name, emitter, 0) or []]
            elif kind == 'quat':
                rows = [(v.x, v.y, v.z, v.w) for v in cache.read_quat_attribute(name, emitter, True, 0) or []]
            else:
                rows = [(v.index,) for v in cache.read_id_attribute(name, emitter, 0) or []]
            self.read[key] = rows if len(rows) == self.count else None
        rows = self.read[key]
        return rows if rows is not None else (None if fallback is None else [fallback] * self.count)


class Renderer:
    """One output renderer: settings for the manifest and one list of values per track."""

    def __init__(self, kind, material=None):
        self.head = {'type': kind}
        if material is not None:
            self.head['material'] = material
        self.counts, self.tracks = [], {}

    def add(self, count, **tracks):
        self.counts.append(count)
        for name, rows in tracks.items():
            if rows is not None:
                self.tracks.setdefault(name, []).extend(rows)

    def write(self, blob, frames):
        """A value that never changes goes to `constants`; the rest becomes a track in the binary."""
        everything, counts = sum(self.counts), self.counts[:frames]
        total = sum(counts)
        head = {**self.head, 'counts': counts, 'constants': {}, 'tracks': {}}
        for name, rows in self.tracks.items():
            if len(rows) != everything or not total:
                continue
            rows = rows[:total]
            if name != 'position' and all(row == rows[0] for row in rows):
                head['constants'][name] = [round(float(v), 6) for v in rows[0]]
                continue
            while len(blob) % 4:
                blob.append(0)
            offset, flat = len(blob), [float(v) for row in rows for v in row]
            if name == 'position':
                blob.extend(struct.pack(f'<{len(flat)}f', *flat))
            else:
                blob.extend(struct.pack(f'<{len(flat)}e', *(min(65504.0, max(-65504.0, v)) for v in flat)))
            head['tracks'][name] = {'type': 'f32' if name == 'position' else 'f16', 'size': len(rows[0]), 'offset': offset}
        return head


class Sprites:
    def __init__(self, props, materials):
        grid = prop(props, 'sub_image_size')
        grid = (max(1, round(grid.x)), max(1, round(grid.y))) if grid else (1, 1)
        self.props, self.grid = props, grid
        self.facing, self.alignment = enum(prop(props, 'facing_mode')), enum(prop(props, 'alignment'))
        self.names = {name: bound(props, f'{name}_binding', default) for name, default in (
            ('position', 'Position'), ('color', 'Color'), ('velocity', 'Velocity'), ('sprite_rotation', 'SpriteRotation'), ('sprite_size', 'SpriteSize'),
            ('sprite_facing', 'SpriteFacing'), ('sprite_alignment', 'SpriteAlignment'), ('sub_image_index', 'SubImageIndex'),
            ('camera_offset', 'CameraOffset'), ('uv_scale', 'UVScale'), ('pivot_offset', 'PivotOffset'),
            ('renderer_visibility_tag', 'VisibilityTag'))}
        self.visibility = prop(props, 'renderer_visibility', 0)
        pivot = prop(props, 'pivot_in_uv_space')
        self.pivot = (pivot.x, pivot.y) if pivot else (.5, .5)
        self.out = Renderer('sprite', materials.add(prop(props, 'material'), grid))
        self.out.head.update(sort=enum(prop(props, 'sort_mode')) != 'NONE')
        if grid[0] * grid[1] > 1:
            self.out.head.update(grid=list(grid), blend_frames=bool(prop(props, 'sub_image_blend', False)))
        self.parts = [self.out]

    def visible(self, f):
        """The particles this renderer draws."""
        place, tag = f.place(self.names['position']), f.get('int', self.names['renderer_visibility_tag'], None)
        return [i for i in range(len(place)) if tag is None or tag[i][0] == self.visibility]

    def reach(self, f):
        """How far each particle extends from its position, in centimetres."""
        return [math.hypot(*size) / 2 for size in f.get('vec2', self.names['sprite_size'], (50, 50))]

    def frame(self, f):
        n = self.names
        place = f.place(n['position'])
        facing, aligned = None, None
        custom = f.get('vec3', n['sprite_facing'], None)
        if self.facing == 'CUSTOM_FACING_VECTOR' or (self.facing == 'AUTOMATIC' and custom):
            facing = custom or [(1, 0, 0)] * f.count
        if self.alignment == 'VELOCITY_ALIGNED':
            aligned = f.get('vec3', n['velocity'], (0, 0, 1))
        elif self.alignment in ('CUSTOM_ALIGNMENT', 'AUTOMATIC'):
            aligned = f.get('vec3', n['sprite_alignment'], (0, 0, 1) if self.alignment == 'CUSTOM_ALIGNMENT' else None)
        self.out.head['facing'] = 'custom' if facing else {'FACE_CAMERA_POSITION': 'camera_position'}.get(self.facing, 'camera')
        self.out.head['alignment'] = 'custom' if aligned else 'none'
        keep = self.visible(f)
        size, color = f.get('vec2', n['sprite_size'], (50, 50)), f.get('color', n['color'], (1, 1, 1, 1))
        rotation, offset = f.get('float', n['sprite_rotation'], (0,)), f.get('float', n['camera_offset'], (0,))
        scale, pivot = f.get('vec2', n['uv_scale'], (1, 1)), f.get('vec2', n['pivot_offset'], self.pivot)
        image = f.get('float', n['sub_image_index'], (0,))
        unit = lambda v: axes(normal(v, (0, 0, 1)))
        self.out.add(len(keep), position=[tuple(c * CM for c in axes(place[i])) for i in keep], color=[color[i] for i in keep],
                     size=[(size[i][0] * CM, size[i][1] * CM) for i in keep],
                     rotation=[(math.radians(rotation[i][0]),) for i in keep], camera_offset=[(offset[i][0] * CM,) for i in keep],
                     uv_scale=[scale[i] for i in keep], pivot=[pivot[i] for i in keep],
                     frame=[image[i] for i in keep] if self.grid != (1, 1) else None,
                     facing=[unit(facing[i]) for i in keep] if facing else None,
                     alignment=[unit(aligned[i]) for i in keep] if aligned else None)


class Meshes:
    def __init__(self, props, materials):
        self.props = props
        self.names = {name: bound(props, f'{name}_binding', default) for name, default in (
            ('position', 'Position'), ('color', 'Color'), ('velocity', 'Velocity'), ('mesh_orientation', 'MeshOrientation'), ('scale', 'Scale'),
            ('mesh_index', 'MeshIndex'), ('renderer_visibility_tag', 'VisibilityTag'))}
        self.visibility, self.facing = prop(props, 'renderer_visibility', 0), enum(prop(props, 'facing_mode'))
        overrides = [prop(row, 'explicit_mat') for row in prop(props, 'override_materials', None) or []] \
            if not isinstance(prop(props, 'override_materials'), bool) else []
        self.slots, self.parts = [], []
        for slot in prop(props, 'meshes', []) or []:
            mesh = prop(slot, 'mesh')
            if mesh is None:
                self.slots.append(None)
                continue
            path, used, radius = materials.meshes.add(mesh)
            out = Renderer('mesh')
            out.head.update(mesh=path, facing={'CAMERA_POSITION': 'camera_position', 'CAMERA_PLANE': 'camera'}.get(self.facing, 'none'),
                            materials=[materials.add((overrides[i] if i < len(overrides) else None) or mesh.get_material(i)) for i in used])
            turn, size, pivot = prop(slot, 'rotation'), prop(slot, 'scale'), prop(slot, 'pivot_offset')
            turn = unreal.MathLibrary.conv_rotator_to_quaternion(turn)
            self.slots.append(((turn.x, turn.y, turn.z, turn.w), (size.x, size.y, size.z), (pivot.x, pivot.y, pivot.z),
                               enum(prop(slot, 'pivot_offset_space')) == 'MESH', radius, out))
            self.parts.append(out)
        self.radius = max([slot[4] / CM * max(map(abs, slot[1])) for slot in self.slots if slot], default=0)

    def slot(self, index):
        return min(max(index, 0), len(self.slots) - 1)

    def visible(self, f):
        place, tag = f.place(self.names['position']), f.get('int', self.names['renderer_visibility_tag'], None)
        index = f.get('int', self.names['mesh_index'], (0,))
        return [i for i in range(len(place)) if (tag is None or tag[i][0] == self.visibility) and self.slots and self.slots[self.slot(index[i][0])]]

    def reach(self, f):
        return [max(map(abs, scale)) * self.radius for scale in f.get('vec3', self.names['scale'], (1, 1, 1))]

    def frame(self, f):
        n = self.names
        place = f.place(n['position'])
        color, scale = f.get('color', n['color'], (1, 1, 1, 1)), f.get('vec3', n['scale'], (1, 1, 1))
        turn, index = f.get('quat', n['mesh_orientation'], (0, 0, 0, 1)), f.get('int', n['mesh_index'], (0,))
        velocity = f.get('vec3', n['velocity'], (1, 0, 0)) if self.facing == 'VELOCITY' else None
        seen = self.visible(f)
        for number, slot in enumerate(self.slots):
            if slot is None:
                continue
            base, size, pivot, local, _radius, out = slot
            rows = {'position': [], 'color': [], 'scale': [], 'orientation': []}
            for i in seen:
                if self.slot(index[i][0]) != number:
                    continue
                q = quat_mul(turn[i], base)
                if velocity:
                    q = quat_mul(quat_facing(velocity[i]), q)
                s = tuple(a * b for a, b in zip(scale[i], size))
                shift = quat_rotate(q, tuple(a * b for a, b in zip(pivot, s))) if local else pivot
                rows['position'].append(tuple(c * CM for c in axes(tuple(a + b for a, b in zip(place[i], shift)))))
                rows['orientation'].append(quat_axes(q))
                rows['scale'].append(axes(s))
                rows['color'].append(color[i])
            out.add(len(rows['position']), **rows)


class Ribbons:
    def __init__(self, props, materials):
        self.props = props
        self.names = {name: bound(props, f'{name}_binding', default) for name, default in (
            ('position', 'Position'), ('color', 'Color'), ('ribbon_width', 'RibbonWidth'), ('ribbon_twist', 'RibbonTwist'), ('ribbon_facing', 'RibbonFacing'),
            ('ribbon_id', 'RibbonID'), ('ribbon_link_order', 'RibbonLinkOrder'))}
        self.facing = enum(prop(props, 'facing_mode'))
        uv = prop(props, 'uv0_settings')
        tiled = uv is not None and enum(prop(uv, 'distribution_mode')).startswith('TILED')
        scale, offset = prop(uv, 'scale') if uv else None, prop(uv, 'offset') if uv else None
        self.out = Renderer('ribbon', materials.add(prop(props, 'material')))
        self.out.head.update(facing='custom' if self.facing != 'SCREEN' else 'camera',
                             uv={'tile': (prop(uv, 'tiling_length', 100) or 100) * CM if tiled else 0,
                                 'spread': 'even' if uv is None or enum(prop(uv, 'distribution_mode')) == 'SCALED_UNIFORMLY' else 'length',
                                 'scale': [scale.x, scale.y] if scale else [1, 1], 'offset': [offset.x, offset.y] if offset else [0, 0]})
        if enum(prop(props, 'shape')) != 'PLANE':
            self.out.head['notes'] = ['ribbon_shape']
        self.parts = [self.out]

    def visible(self, f):
        return range(len(f.place(self.names['position'])))

    def reach(self, f):
        return [width[0] / 2 for width in f.get('float', self.names['ribbon_width'], (10,))]

    def frame(self, f):
        n = self.names
        place = f.place(n['position'])
        ribbon = f.get('id', n['ribbon_id'], None) or f.get('int', n['ribbon_id'], (0,))
        order = f.get('float', n['ribbon_link_order'], None) or f.get('float', 'NormalizedAge', (0,))
        rank = {}
        for row in ribbon:
            rank.setdefault(row[0], len(rank))
        keep = sorted(self.visible(f), key=lambda i: (rank[ribbon[i][0]], order[i][0]))
        color, width = f.get('color', n['color'], (1, 1, 1, 1)), f.get('float', n['ribbon_width'], (10,))
        twist = f.get('float', n['ribbon_twist'], (0,))
        facing = f.get('vec3', n['ribbon_facing'], (0, 0, 1)) if self.facing != 'SCREEN' else None
        if self.facing == 'CUSTOM_SIDE_VECTOR':
            self.out.head['facing'] = 'side'
        self.out.add(len(keep), position=[tuple(c * CM for c in axes(place[i])) for i in keep], color=[color[i] for i in keep],
                     size=[(width[i][0] * CM,) for i in keep], rotation=[(math.radians(twist[i][0]),) for i in keep],
                     ribbon=[(rank[ribbon[i][0]],) for i in keep], facing=[axes(facing[i]) for i in keep] if facing else None)


class MeshFiles:
    def __init__(self, folder):
        self.folder, self.done, self.vertices = folder, {}, 0

    def add(self, mesh):
        """(file name, material slot of each primitive, bounding radius in metres)"""
        key = mesh.get_path_name()
        if key not in self.done:
            tools, primitives, slots, radius = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem), [], [], 0
            for section in range(mesh.get_num_sections(0)):
                points, triangles, normals, uvs, _tangents = \
                    unreal.ProceduralMeshLibrary.get_section_from_static_mesh(mesh, 0, section)
                if not points or not triangles:
                    continue
                p = [tuple(c * CM for c in axes((v.x, v.y, v.z))) for v in points]
                n = [normal(axes((v.x, v.y, v.z)), (0, 1, 0)) for v in normals]
                t = list(triangles)
                votes = 0
                for i in range(0, len(t), 3):
                    a, b, c = p[t[i]], p[t[i + 1]], p[t[i + 2]]
                    face = cross([y - x for x, y in zip(a, b)], [y - x for x, y in zip(a, c)])
                    votes += 1 if sum(x * y for x, y in zip(face, n[t[i]])) >= 0 else -1
                if votes < 0:
                    t = [v for i in range(0, len(t), 3) for v in (t[i], t[i + 2], t[i + 1])]
                radius = max([radius, *(math.sqrt(sum(c * c for c in v)) for v in p)])
                slots.append(tools.get_lod_material_slot(mesh, 0, section))
                primitives.append((f'slot_{slots[-1]}', p, n, [(uv.x, uv.y) for uv in uvs], t))
            if not primitives:
                raise RuntimeError(f'{key} gave no triangles')
            name = f'mesh_{len(self.done)}.glb'
            write_glb(self.folder / name, primitives)
            self.vertices += sum(len(part[1]) for part in primitives)
            self.done[key] = (name, slots, radius)
        return self.done[key]


# ------------------------------------------------------------------------------------------------ simulation

class Run:
    """The system on a temporary actor, stepped by hand at a fixed rate."""

    def __init__(self, keep, system, user, step):
        self.step, self.user, self.ended = step, user, False
        self.actor = spawn(keep, unreal.NiagaraActor, unreal.Vector(*ORIGIN), unreal.Rotator(0, 0, 0))
        self.component = self.actor.get_component_by_class(unreal.NiagaraComponent)
        self.component.set_editor_property('wait_for_compilation_on_activate', True)
        self.component.set_editor_property('allow_scalability', False)
        self.component.set_asset(system, True)
        self.cache = unreal.new_object(unreal.NiagaraSimCache)
        self.params = unreal.NiagaraSimCacheCreateParameters()
        self.params.allow_data_interface_caching = False

    def play(self, frames, outputs):
        """From the start: (index, [(frame of one emitter, its renderers)]) until the effect ends or the time is up."""
        set_user(self.component, self.user)
        self.component.reinitialize_system()
        if not self.component.is_active():
            raise RuntimeError('The effect did not start (is it still compiling?).')
        self.ended = False
        for index in range(frames):
            cache = self.component.is_active() and unreal.NiagaraSimCacheFunctionLibrary.capture_niagara_sim_cache_immediate(
                self.cache, self.params, self.component, True, self.step)
            if not cache:
                self.ended = True
                return
            yield index, [(Frame(cache, emitter), rows) for emitter, rows in outputs]


class Extent:
    """The space the drawn particles fill, and how many frames it takes until the last one is gone."""

    def __init__(self):
        self.low, self.high, self.last = [math.inf] * 3, [-math.inf] * 3, 0

    def join(self, other):
        self.low, self.high = list(map(min, self.low, other.low)), list(map(max, self.high, other.high))
        self.last = max(self.last, other.last)

    def add(self, index, frames):
        """Returns how full the frame is: the summed area of its particles, faded ones counting less."""
        weight = 0
        for f, rows in frames:
            for row in rows:
                place, tints = f.place(row.names['position']), f.get('color', row.names['color'], (1, 1, 1, 1))
                reaches = row.reach(f)
                for k in row.visible(f):
                    point, reach = place[k], reaches[k]
                    for i in range(3):
                        self.low[i], self.high[i] = min(self.low[i], point[i] - reach), max(self.high[i], point[i] + reach)
                    weight += reach * reach * max(0, tints[k][3])
        if weight:
            self.last = index + 1
        return weight

    def finish(self, frames, ended):
        """An effect that ends is as long as it can be seen; one that goes on is as long as it was recorded."""
        if not self.last:
            raise RuntimeError('The effect drew no sprite, mesh or ribbon particle in this time.')
        if not ended:
            self.last = frames


class Camera:
    """Engine pictures of the effect alone, laid out on two sheets: the final image and how much of the background it covers."""

    def __init__(self, keep, actor, low, high, frames, tile, picture):
        center = self.center = [(a + b) / 2 for a, b in zip(low, high)]
        radius = self.radius = max(1.0, math.dist(low, high) / 2) * 1.02
        eye = [c + d * radius / math.sin(math.radians(FOV / 2)) for c, d in zip(center, normal(VIEW, (1, 0, 0)))]
        at, look = (unreal.Vector(*(a + b for a, b in zip(p, ORIGIN))) for p in (eye, center))
        self.head = {'position': [round(c * CM, 5) for c in axes(eye)], 'target': [round(c * CM, 5) for c in axes(center)], 'fov': FOV}
        self.final, self.linear, self.poster = (make_target(keep, picture, picture, form) for form in ('RTF_RGBA8', 'RTF_RGBA16F', 'RTF_RGBA8'))
        # Without this the engine writes the picture for linear light and it comes out far too dark. The target
        # belongs to the open level, so a change notification would mark that level as edited.
        self.final.set_editor_property('target_gamma', 2.2, unreal.PropertyAccessChangeNotifyMode.NEVER)
        # Short effects get larger pictures; long ones skip frames instead of growing past one sheet.
        self.side = next((size for size in (tile * 2, tile * 3 // 2) if (SHEET // size) ** 2 >= frames), tile)
        self.columns = SHEET // self.side
        self.every = max(1, math.ceil(frames / self.columns ** 2))
        self.room, self.count, self.picture, self.poster_frame, self.best = math.ceil(frames / self.every), 0, picture, 0, -1
        width, height = min(self.room, self.columns) * self.side, math.ceil(self.room / self.columns) * self.side
        self.sheet, self.cover = (make_target(keep, width, height, 'RTF_RGBA8') for _ in range(2))
        eyes = spawn(keep, unreal.SceneCapture2D, at, unreal.MathLibrary.find_look_at_rotation(at, look))
        c = self.component = eyes.get_component_by_class(unreal.SceneCaptureComponent2D)
        for name, value in (('capture_every_frame', False), ('capture_on_movement', False), ('fov_angle', FOV),
                            ('primitive_render_mode', unreal.SceneCapturePrimitiveRenderMode.PRM_USE_SHOW_ONLY_LIST),
                            ('show_flag_settings', [unreal.EngineShowFlagsSetting(show_flag_name=name, enabled=False) for name in FLAGS_OFF])):
            c.set_editor_property(name, value)
        c.show_only_actor_components(actor)

    def holds(self, extent):
        """Whether a run stayed inside the picture and found room on the sheet."""
        far = math.hypot(*(max(abs(low - c), abs(high - c)) for low, high, c in zip(extent.low, extent.high, self.center)))
        return far <= self.radius and extent.last <= self.room * self.every

    def take(self, index, weight):
        """A picture of this frame if its turn has come; the fullest one becomes the poster."""
        if index % self.every or index // self.every >= self.room:
            return
        for source, target in (('SCS_FINAL_COLOR_LDR', self.final), ('SCS_SCENE_COLOR_HDR', self.linear)):
            self.component.set_editor_property('texture_target', target)
            self.component.set_editor_property('capture_source', getattr(unreal.SceneCaptureSource, source))
            self.component.capture_scene()
        lay_tile(self.sheet, self.final, self.side, self.count, self.columns, unreal.LinearColor(1, 1, 1, 1))
        lay_tile(self.cover, self.linear, self.side, self.count, self.columns, unreal.LinearColor(0, 0, 0, 1))
        self.count += 1
        if weight > self.best:
            self.best, self.poster_frame = weight, index
            lay_tile(self.poster, self.final, self.picture, 0, 1, unreal.LinearColor(1, 1, 1, 1))

    def save(self, folder, frames):
        """Writes the pictures and returns their part of the manifest."""
        for file, target in (('reference.png', self.sheet), ('reference_cover.png', self.cover), ('poster.png', self.poster)):
            unreal.RenderingLibrary.export_render_target(world(), target, str(folder), file)
            png_pixels(folder / file)
        return {'image': 'reference.png', 'cover': 'reference_cover.png', 'poster': 'poster.png', 'tile': self.side, 'columns': self.columns,
                'count': min(self.count, math.ceil(frames / self.every)), 'every': self.every, 'camera': self.head}


def lay_tile(sheet, source, tile, index, columns, tint):
    canvas(sheet, lambda surface: surface.draw_texture(
        source, unreal.Vector2D(index % columns * tile, index // columns * tile), unreal.Vector2D(tile, tile),
        unreal.Vector2D(0, 0), unreal.Vector2D(1, 1), tint, unreal.BlendMode.BLEND_OPAQUE))


def renderer_rows(system, materials):
    """([(emitter name, rows)], notes about renderers that are left out)"""
    outputs, notes = [], []
    for emitter, renderers in renderer_lists(system):
        rows = []
        for props in renderers:
            kind = {unreal.NiagaraSpriteRendererProperties: Sprites, unreal.NiagaraMeshRendererProperties: Meshes,
                    unreal.NiagaraRibbonRendererProperties: Ribbons}.get(type(props))
            if kind and recordable(props):
                rows.append(kind(props, materials))
            else:
                notes.append(left_out(emitter, props))
        outputs.append((emitter, rows))
    return outputs, notes


def left_out(emitter, props):
    return {'emitter': emitter, 'renderer': type(props).__name__, 'note': 'renderer_not_recorded'}


def check_limits(folder, emitters, materials):
    """A recording the reader would refuse must not replace one it opens."""
    rows = [row for emitter in emitters for row in emitter['renderers']]
    sizes = {file.name: file.stat().st_size for file in sorted(folder.iterdir())}
    for name, used, most in (('renderers', len(rows), MOST_RENDERERS), ('materials', len(materials.rows), MOST_MATERIALS),
                             ('particles at once', sum(max(row['counts']) for row in rows), MOST_PARTICLES),
                             ('mesh vertices', materials.meshes.vertices, MOST_VERTICES),
                             ('picture pixels', sum(map(png_pixels, folder.glob('*.png'))), MOST_PIXELS),
                             ('bytes', sum(sizes.values()), MOST_BYTES)):
        if used > most:
            raise RuntimeError(f'The recording has {used} {name}, over the limit of {most}. Record a shorter or smaller part.')
    return sizes


def record_one(path, target, frames, fps, user, reference, tile, picture):
    began = time.time()
    system = unreal.load_asset(path)
    if not isinstance(system, unreal.NiagaraSystem):
        raise RuntimeError(f'{path} is not a Niagara system.')
    name = str(system.get_name())
    with tempfile.TemporaryDirectory(prefix='fxrec_') as folder, contextlib.ExitStack() as keep:
        folder = Path(folder)
        materials = Materials(folder)
        materials.meshes = MeshFiles(folder)
        run, plan = Run(keep, system, user, 1 / fps), Extent()
        if reference:
            for index, shown in run.play(frames, renderer_rows(system, materials)[0]):
                plan.add(index, shown)
            plan.finish(frames, run.ended)
        # Everything in the file comes from one run. Runs of a random effect differ, so one that leaves the picture is
        # recorded again with room for both; after the third the picture is cut and the result says so.
        for left in (2, 1, 0):
            outputs, notes = renderer_rows(system, materials)
            views = keep.enter_context(contextlib.ExitStack())
            camera = Camera(views, run.actor, plan.low, plan.high, min(frames, math.ceil(plan.last * 1.25)), tile, picture) if reference else None
            extent, best, fullest, blind = Extent(), 0, 0, []
            for index, shown in run.play(frames, outputs):
                for f, rows in shown:
                    for row in rows:
                        row.frame(f)
                        if row not in blind and f.unreadable(row.names['position']):
                            blind.append(row)
                weight = extent.add(index, shown)
                if weight > best:
                    best, fullest = weight, index
                if camera:
                    camera.take(index, weight)
            extent.finish(frames, run.ended)
            whole = not camera or camera.holds(extent)
            if whole or not left:
                break
            plan.join(extent)
            views.close()
        done = extent.last
        blob, emitters = bytearray(), []
        for emitter, rows in outputs:
            notes += [left_out(emitter, row.props) for row in rows if row in blind]
            parts = [part.write(blob, done) for row in rows for part in row.parts if sum(part.counts[:done])]
            if parts:
                emitters.append({'name': emitter, 'renderers': parts})
        manifest = {
            'format': FORMAT, 'version': VERSION, 'name': name, 'fps': fps, 'frames': done, 'loop': not run.ended,
            'poster_frame': camera.poster_frame if camera else fullest,
            'bounds': [[round(c * CM, 5) for c in axes(corner)] for corner in (extent.low, extent.high)],
            'source': {'engine': 'Unreal Engine', 'version': unreal.SystemLibrary.get_engine_version(), 'asset': path,
                       'user': user or {}},
            'emitters': emitters, 'materials': materials.rows, 'notes': notes, 'data': 'particles.bin'}
        if camera:
            manifest['reference'] = camera.save(folder, done)
        (folder / 'particles.bin').write_bytes(blob)
        (folder / 'effect.json').write_text(json.dumps(manifest, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
        files = check_limits(folder, emitters, materials)
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(f'{target.name}.part')
        keep.callback(part.unlink, missing_ok=True)
        with zipfile.ZipFile(part, 'w', allowZip64=False) as package:
            for file in files:
                package.write(folder / file, file, zipfile.ZIP_STORED if file.endswith('.png') else zipfile.ZIP_DEFLATED)
        part.replace(target)
    return {'file': str(target), 'bytes': target.stat().st_size, 'frames': done, 'fps': fps, 'ended': run.ended, 'whole_picture': whole,
            'bounds': manifest['bounds'], 'took': round(time.time() - began, 1), 'parts': files, 'notes': notes,
            'materials': materials.rows,
            'emitters': [{'name': e['name'], 'renderers': [{**{k: v for k, v in r.items() if k != 'counts'},
                                                            'peak': max(r['counts']), 'particles': sum(r['counts'])}
                                                           for r in e['renderers']]} for e in emitters]}


def systems(source, out):
    """[(system path, user values, file to write)]. A folder keeps its subfolders, so equal names stay apart."""
    root = None
    if isinstance(source, dict):
        rows = list(source.items())
    elif not isinstance(source, str):
        rows = [(path, None) for path in source]
    elif unreal.EditorAssetLibrary.does_asset_exist(source):
        rows = [(source, None)]
    else:
        root = source.rstrip('/') + '/'
        found = [str(path).split('.')[0] for path in unreal.EditorAssetLibrary.list_assets(source, True, False)]
        rows = [(path, None) for path in found if isinstance(unreal.load_asset(path), unreal.NiagaraSystem)]
    result, taken = [], {}
    for path, user in rows:
        name = path.split('.')[0].removeprefix(root) if root else path.split('/')[-1].split('.')[0]
        if name.lower() in taken:
            raise ValueError(f'{path} and {taken[name.lower()]} would both be written to {name}.fxrec. Record them into different folders.')
        taken[name.lower()] = path
        result.append((path, user, out / f'{name}.fxrec'))
    return result


def record(source, out, seconds=3.0, fps=60, reference=True, tile=256, picture=768):
    """Record one system, a folder, a list, or {system path: {'User.Name': value}}. Returns and logs what was written."""
    frames = max(1, round(seconds * fps))
    if not (0 < seconds and 0 < fps <= MOST_FPS and frames <= MOST_FRAMES):
        raise ValueError(f'Use up to {MOST_FPS} frames a second and up to {MOST_FRAMES} frames in all.')
    if not (32 <= tile <= SHEET // 2 and 32 <= picture <= SHEET):
        raise ValueError(f'Use a tile of 32 to {SHEET // 2} and a picture of 32 to {SHEET} pixels.')
    before, results = dirty(), []
    rows = systems(source, Path(out))
    if not rows:
        raise RuntimeError(f'No Niagara system at {source}')
    for path, user, target in rows:
        try:
            result = record_one(path, target, frames, fps, user, reference, int(tile), int(picture))
        except Exception as error:  # one broken effect must not stop a folder
            result = {'asset': path, 'error': f'{type(error).__name__}: {error}', 'where': traceback.format_exc().splitlines()[-6:]}
        results.append(result)
        (unreal.log_error if 'error' in result else unreal.log)(f'FXREC {json.dumps(result, ensure_ascii=False)}')
    report = {'results': results, 'newly_dirty_packages': sorted(set(dirty()) - set(before))}
    changed = report['newly_dirty_packages']
    (unreal.log_error if changed else unreal.log)(f'FXREC newly dirty packages: {changed}')
    return report
