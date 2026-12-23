import {MessageError as $MessageError, t as $t} from './i18n.js';
import {moduleAt} from './model-assets.js';
import {broken, download, readRecording, trackDefault} from './fxrec.js';
import {touch} from './touch.js';

// Redraws a recorded effect (docs/fxrec.md). Particles are drawn in linear light on a layer of their own, which then
// goes through a film curve and over the stage, so the background keeps its colour and glow adds up as it does in an engine.

const surface = `
uniform sampler2D map; uniform bool textured, usesColor, usesAlpha, additive, modulate, cutout, solid, lit; uniform vec4 tint; uniform float intensity;
varying vec4 vColor; varying vec3 vNormal;
void paint(vec4 texel) {
  vec4 c = (textured ? vec4(texel.rgb * intensity, texel.a) : tint);
  float a = usesAlpha ? clamp(vColor.a, 0., 1.) : 1.;
  if (cutout) { if (c.a * a < .333) discard; c.rgb /= max(c.a, .001); c.a = 1.; a = 1.; }
  if (usesColor) c.rgb *= max(vColor.rgb, 0.);
  if (lit) c.rgb *= .45 + .55 * max(0., dot(normalize(vNormal), normalize(vec3(.6, .75, .45))));
  // A multiplied colour: the particles behind it are multiplied as they are, the stage behind the layer by the average.
  if (modulate) { c.rgb = c.rgb * a + 1. - c.a * a; gl_FragColor = vec4(c.rgb, 1. - min(dot(c.rgb, vec3(1. / 3.)), 1.)); return; }
  gl_FragColor = solid ? vec4(c.rgb, 1.) : vec4(c.rgb * a, additive ? 0. : c.a * a);
}`;

const spriteVertex = `
attribute vec3 iPosition, iFacing, iAlignment; attribute vec4 iColor; attribute vec2 iSize, iScale, iPivot; attribute float iRotation, iFrame, iOffset;
uniform vec2 grid; uniform int facing; uniform bool aligned;
varying vec4 vColor; varying vec3 vNormal; varying vec4 vUv; varying float vMix;
vec3 across(vec3 a, vec3 b, vec3 other) { vec3 c = cross(a, b); float l = length(c); return l > 1e-5 ? c / l : other; }
void main() {
  vec3 center = (modelMatrix * vec4(iPosition, 1.)).xyz, toCamera = normalize(cameraPosition - center);
  float unit = length(modelMatrix[0].xyz);
  vec3 viewRight = vec3(viewMatrix[0][0], viewMatrix[1][0], viewMatrix[2][0]), viewUp = vec3(viewMatrix[0][1], viewMatrix[1][1], viewMatrix[2][1]);
  vec3 right = viewRight, down = -viewUp, front = facing == 1 ? normalize(iFacing) : toCamera;
  if (aligned) {
    right = across(iAlignment, front, viewRight);
    down = facing == 1 ? cross(right, front) : -normalize(iAlignment);
  } else if (facing > 0) { right = across(facing == 1 ? viewUp : vec3(0., 1., 0.), front, viewRight); down = cross(right, front); }
  float s = sin(iRotation), c = cos(iRotation);
  vec2 corner = (position.xy - iPivot) * iSize * unit;
  vec3 at = center + toCamera * iOffset * unit + (right * c + down * s) * corner.x + (down * c - right * s) * corner.y;
  vColor = iColor; vNormal = front;
  vec2 uv = position.xy * iScale;
  float cells = grid.x * grid.y, first = mod(floor(iFrame), cells), second = min(first + 1., cells - 1.);
  vUv = vec4((vec2(mod(first, grid.x), floor(first / grid.x)) + uv) / grid, (vec2(mod(second, grid.x), floor(second / grid.x)) + uv) / grid);
  vMix = fract(iFrame);
  gl_Position = projectionMatrix * viewMatrix * vec4(at, 1.);
}`;
const spriteFragment = `${surface}
uniform bool blendFrames; varying vec4 vUv; varying float vMix;
void main() { vec4 t = texture2D(map, vUv.xy); if (blendFrames) t = mix(t, texture2D(map, vUv.zw), vMix); paint(t); }`;

const meshVertex = `
attribute vec3 iPosition, iScale; attribute vec4 iColor, iOrientation; uniform int facing;
varying vec4 vColor; varying vec3 vNormal; varying vec2 vUv;
vec3 turn(vec4 q, vec3 v) { vec3 t = 2. * cross(q.xyz, v); return v + q.w * t + cross(q.xyz, t); }
void main() {
  vec3 center = (modelMatrix * vec4(iPosition, 1.)).xyz;
  vec4 q = normalize(iOrientation);
  vec3 p = turn(q, position * iScale), n = turn(q, normal / max(abs(iScale), 1e-5) * sign(iScale));
  if (facing > 0) {
    vec3 x = facing == 2 ? normalize(cameraPosition - center) : vec3(viewMatrix[0][2], viewMatrix[1][2], viewMatrix[2][2]);
    vec3 z = normalize(cross(x, abs(x.y) < .999 ? vec3(0., 1., 0.) : vec3(0., 0., 1.)));
    mat3 m = mat3(x, cross(z, x), z); p = m * p; n = m * n;
  }
  vColor = iColor; vNormal = n; vUv = uv;
  gl_Position = projectionMatrix * viewMatrix * vec4(center + p * length(modelMatrix[0].xyz), 1.);
}`;
const plainFragment = `${surface}
varying vec2 vUv; void main() { paint(texture2D(map, vUv)); }`;

const ribbonVertex = `
attribute vec3 along, iFacing; attribute vec4 iColor; attribute vec3 side; uniform int facing;
varying vec4 vColor; varying vec3 vNormal; varying vec2 vUv;
void main() {
  vec3 center = (modelMatrix * vec4(position, 1.)).xyz, toCamera = normalize(cameraPosition - center);
  vec3 front = facing == 1 ? normalize(iFacing) : toCamera, out_ = facing == 3 ? normalize(iFacing) : cross(front, along);
  out_ = length(out_) > 1e-5 ? normalize(out_) : vec3(0., 1., 0.);
  if (side.z != 0.) { vec3 k = normalize(along); out_ = out_ * cos(side.z) + cross(k, out_) * sin(side.z); }
  vColor = iColor; vNormal = front; vUv = uv;
  gl_Position = projectionMatrix * viewMatrix * vec4(center + out_ * side.x * side.y * .5 * length(modelMatrix[0].xyz), 1.);
}`;

const screenVertex = 'uniform vec2 extent; varying vec2 vUv; void main() { vUv = uv; gl_Position = vec4(position.xy * extent, 0., 1.); }';
// A film curve per channel, fitted to pictures an engine's default tone mapper made of known colours.
const layerFragment = `uniform sampler2D map; uniform bool film; varying vec2 vUv;
void main() {
  vec4 c = max(texture2D(map, vUv), 0.);
  vec3 curved = pow(max(c.rgb - .0025, 0.), vec3(1.1));
  vec3 shown = film ? min(curved / (curved + .178) * 1.0214, 1.)
    : mix(1.055 * pow(min(c.rgb, 1.), vec3(1. / 2.4)) - .055, c.rgb * 12.92, vec3(lessThan(c.rgb, vec3(.0031308))));
  gl_FragColor = vec4(shown, 1. - pow(1. - min(c.a, 1.), 1. / 2.2));
}`;
const clipFragment = `uniform sampler2D map, cover; uniform vec4 tile; uniform bool covered; varying vec2 vUv;
void main() {
  vec2 at = tile.xy + vec2(vUv.x, 1. - vUv.y) * tile.zw;
  gl_FragColor = vec4(texture2D(map, at).rgb, covered ? 1. - pow(clamp(texture2D(cover, at).a, 0., 1.), 1. / 2.2) : 1.);
}`;

const facings = {none: 0, camera: 0, custom: 1, camera_position: 2, side: 3};

// A phone has far less memory for one page than a PC.
export async function loadEffect(T, url, signal) {
  const response = await fetch(url, {signal});
  if (!response.ok) throw new $MessageError($t('could_not_load_file', {p1: response.status}));
  const most = touch.matches ? 64 * 1024 ** 2 : undefined;
  const recording = await readRecording(await download(response, most), most);
  signal?.throwIfAborted();
  return createEffect(T, recording, signal);
}

async function picture(T, recording, own, name, linear) {
  const file = new Blob([await recording.picture(name)], {type: 'image/png'});
  const bitmap = await createImageBitmap(file, {premultiplyAlpha: 'none', colorSpaceConversion: 'none'}).catch(() => { throw broken(); });
  const texture = own(new T.Texture(bitmap));
  texture.flipY = false; texture.generateMipmaps = !linear; texture.minFilter = linear ? T.LinearFilter : T.LinearMipmapLinearFilter;
  texture.colorSpace = linear ? T.NoColorSpace : T.SRGBColorSpace; texture.needsUpdate = true;
  return texture;
}

// Holds everything that has to be released. What arrives afterwards, from a load still under way, is released at once.
function keeper() {
  const items = [];
  let closed = false;
  const free = item => { if (item.isTexture) item.image.close?.(); item.dispose(); };
  return {
    own(item) { if (closed) free(item); else items.push(item); return item; },
    dispose() { closed = true; items.splice(0).forEach(free); },
  };
}

export async function createEffect(T, recording, signal) {
  const kept = keeper();
  try { return await build(T, recording, signal, kept); } catch (error) { kept.dispose(); throw error; }
}

async function build(T, recording, signal, {own, dispose}) {
  const {frames, fps, emitters: rows} = recording;
  const object = new T.Group(), blank = own(new T.DataTexture(new Uint8Array(4), 1, 1));
  const looks = recording.materials, maps = new Map();
  await Promise.all([...new Set(looks.map(look => look.texture).filter(Boolean))]
    .map(async name => maps.set(name, await picture(T, recording, own, name))));
  const models = new Map();
  const wanted = new Set(rows.flatMap(row => row.renderers.filter(item => item.type === 'mesh').map(item => item.mesh)));
  if (wanted.size) {
    const {GLTFLoader} = await moduleAt('loaders/GLTFLoader'), manager = new T.LoadingManager();
    manager.setURLModifier(() => { throw broken(); });  // A mesh of a recording loads nothing.
    await Promise.all([...wanted].map(async name => {
      const bytes = await recording.mesh(name);
      const gltf = await new GLTFLoader(manager).parseAsync(bytes.slice().buffer, '').catch(() => { throw broken(); });
      gltf.scene.updateMatrixWorld(true);
      const pieces = [];
      gltf.scene.traverse(node => {
        if (!node.isMesh) return;
        // Two nodes may share one mesh, so each gets its own copy to place.
        const geometry = own(node.geometry.clone()).applyMatrix4(node.matrixWorld);
        if (!geometry.attributes.normal) geometry.computeVertexNormals();
        pieces.push({geometry, slot: gltf.parser.associations.get(node.material)?.materials ?? 0});
        node.geometry.dispose(); node.material.dispose();
      });
      models.set(name, pieces);
    }));
  }
  signal?.throwIfAborted();

  // One picture may be used both as a sheet and repeated; the copies share its pixels.
  const samplers = new Map();
  function sampler(name, wrap) {
    const key = `${wrap}/${name}`;
    if (!samplers.has(key)) {
      const map = own(maps.get(name).clone());
      map.wrapS = map.wrapT = wrap; map.needsUpdate = true; samplers.set(key, map);
    }
    return samplers.get(key);
  }

  function material(index, vertexShader, fragmentShader, uniforms = {}) {
    const look = looks[index] ?? {blend: 'translucent', color: [1, 1, 1, 1]};
    const solid = look.blend === 'opaque' || look.blend === 'masked';
    // Cells of a sheet must not bleed into each other over its edge; everything else repeats.
    const grid = uniforms.grid?.value, wrap = grid && grid.x * grid.y > 1 ? T.ClampToEdgeWrapping : T.RepeatWrapping;
    const map = look.texture ? sampler(look.texture, wrap) : null;
    const made = new T.ShaderMaterial({vertexShader, fragmentShader, side: solid && !look.two_sided && !grid ? T.FrontSide : T.DoubleSide,
      transparent: !solid, depthWrite: solid, depthTest: true, toneMapped: false,
      ...(solid ? {} : {blending: T.CustomBlending, blendSrc: T.OneFactor, blendDst: T.OneMinusSrcAlphaFactor}),
      ...(look.blend === 'modulate' ? {blendSrc: T.ZeroFactor, blendDst: T.SrcColorFactor, blendSrcAlpha: T.OneFactor, blendDstAlpha: T.OneMinusSrcAlphaFactor} : {}),
      uniforms: {map: {value: map ?? blank}, textured: {value: Boolean(map)}, modulate: {value: look.blend === 'modulate'}, tint: {value: new T.Vector4(...(look.color ?? [1, 1, 1, 1]))},
        intensity: {value: look.intensity ?? 1}, usesColor: {value: look.particle_color !== false}, usesAlpha: {value: look.particle_alpha !== false},
        additive: {value: look.blend === 'additive'}, cutout: {value: look.blend === 'masked'}, solid: {value: solid},
        lit: {value: look.shading === 'lit'}, ...uniforms}});
    return own(made);
  }

  function attribute(row, geometry, target, name, width) {
    const track = row.values[name], Kind = track?.half ? Uint16Array : Float32Array;
    const made = new T.InstancedBufferAttribute(new Kind(Math.max(1, row.most) * width), width);
    if (track?.half) made.isFloat16BufferAttribute = true;
    geometry.setAttribute(target, made);
    if (track) { made.setUsage(T.DynamicDrawUsage); return {made, track, width}; }
    const value = row.constants[name] ?? trackDefault(name);
    for (let i = 0; i < made.array.length; i++) made.array[i] = value[i % width];
    return null;
  }

  // One set of instance buffers per renderer; a frame is copied in when it is first shown or its order changes.
  function instanced(row, pieces, names) {
    const first = new T.InstancedBufferGeometry(), live = [];
    for (const [target, name, width] of names) { const item = attribute(row, first, target, name, width); if (item) live.push(item); }
    const geometries = pieces.map(({geometry}) => {
      const made = own(new T.InstancedBufferGeometry());
      made.index = geometry.index;
      for (const name of ['position', 'normal', 'uv']) if (geometry.attributes[name]) made.setAttribute(name, geometry.attributes[name]);
      for (const [target] of names) made.setAttribute(target, first.attributes[target]);
      return made;
    });
    const sorted = row.sort && looks[row.material]?.blend !== 'additive';
    const order = new Uint32Array(row.most), depth = new Float32Array(row.most);
    return {geometries, update(frame, view, moved) {
      const count = row.counts[frame], start = row.starts[frame];
      if (this.frame === frame && !(sorted && moved)) return count;
      this.frame = frame;
      for (const geometry of geometries) geometry.instanceCount = count;
      if (sorted) {
        const {array} = row.values.position;
        for (let i = 0; i < count; i++) {
          order[i] = i; const at = (start + i) * 3;
          depth[i] = array[at] * view.x + array[at + 1] * view.y + array[at + 2] * view.z;
        }
        order.subarray(0, count).sort((a, b) => depth[b] - depth[a]);
      }
      for (const {made, track, width} of live) {
        if (!sorted) made.array.set(track.array.subarray(start * width, (start + count) * width));
        else for (let i = 0; i < count; i++) {
          const from = (start + order[i]) * width, to = i * width;
          for (let c = 0; c < width; c++) made.array[to + c] = track.array[from + c];
        }
        made.clearUpdateRanges(); made.addUpdateRange(0, count * width); made.needsUpdate = count > 0;
      }
      return count;
    }};
  }

  function ribbon(row) {
    const wide = Math.max(2, row.most), geometry = own(new T.BufferGeometry()), buffers = {};
    for (const [name, width] of [['position', 3], ['along', 3], ['iFacing', 3], ['side', 3], ['uv', 2], ['iColor', 4]]) {
      buffers[name] = new T.BufferAttribute(new Float32Array(wide * 2 * width), width).setUsage(T.DynamicDrawUsage);
      geometry.setAttribute(name, buffers[name]);
    }
    const index = new T.BufferAttribute(new Uint32Array(wide * 6), 1).setUsage(T.DynamicDrawUsage); geometry.setIndex(index);
    const value = (name, i, c) => {
      const track = row.values[name];
      if (!track) return (row.constants[name] ?? trackDefault(name))[c];
      const raw = track.array[i * track.width + c];
      return track.half ? T.DataUtils.fromHalfFloat(raw) : raw;
    };
    const {tile = 0, scale = [1, 1], offset = [0, 0], spread = 'length'} = row.uv ?? {};
    const p = i => [value('position', i, 0), value('position', i, 1), value('position', i, 2)];
    return {geometries: [geometry], update(frame) {
      const count = row.counts[frame], start = row.starts[frame];
      if (this.frame === frame) return count;
      this.frame = frame;
      let used = 0;
      for (let from = 0; from < count;) {
        let to = from + 1;
        while (to < count && value('ribbon', start + to, 0) === value('ribbon', start + from, 0)) to++;
        const points = [], lengths = [0];
        for (let i = from; i < to; i++) {
          points.push(p(start + i));
          if (i > from) lengths.push(lengths.at(-1) + Math.hypot(...points.at(-1).map((v, c) => v - points.at(-2)[c])));
        }
        const total = lengths.at(-1) || 1;
        for (let i = from; i < to; i++) {
          const k = i - from, a = points[Math.max(0, k - 1)], b = points[Math.min(points.length - 1, k + 1)];
          const u = (tile ? lengths[k] / tile : spread === 'even' ? k / Math.max(1, points.length - 1) : lengths[k] / total) * scale[0] + offset[0];
          for (let edge = 0; edge < 2; edge++) {
            const at = i * 2 + edge;
            buffers.position.setXYZ(at, ...points[k]); buffers.along.setXYZ(at, b[0] - a[0], b[1] - a[1], b[2] - a[2]);
            buffers.iFacing.setXYZ(at, value('facing', start + i, 0), value('facing', start + i, 1), value('facing', start + i, 2));
            buffers.side.setXYZ(at, edge * 2 - 1, value('size', start + i, 0), value('rotation', start + i, 0));
            buffers.uv.setXY(at, u, edge * scale[1] + offset[1]);
            buffers.iColor.setXYZW(at, ...[0, 1, 2, 3].map(c => value('color', start + i, c)));
          }
          if (i > from) { const q = i * 2; index.array.set([q - 2, q - 1, q, q, q - 1, q + 1], used); used += 6; }
        }
        from = to;
      }
      for (const buffer of [...Object.values(buffers), index]) buffer.needsUpdate = true;
      geometry.setDrawRange(0, used);
      return count;
    }};
  }

  const quad = own(new T.PlaneGeometry(1, 1));
  quad.setAttribute('position', new T.Float32BufferAttribute([0, 0, 0, 1, 0, 0, 0, 1, 0, 1, 1, 0], 3));
  const full = own(new T.PlaneGeometry(2, 2));
  const emitters = rows.map(row => ({name: row.name, visible: true, parts: []}));
  let drawOrder = 0;
  rows.forEach((row, i) => {
    for (const item of row.renderers) {
      let part, looksOf;
      const face = {value: facings[item.facing] ?? 0};
      if (item.type === 'sprite') {
        part = instanced(item, [{geometry: quad}], [['iPosition', 'position', 3], ['iColor', 'color', 4], ['iSize', 'size', 2],
          ['iRotation', 'rotation', 1], ['iFrame', 'frame', 1], ['iOffset', 'camera_offset', 1], ['iScale', 'uv_scale', 2],
          ['iPivot', 'pivot', 2], ['iFacing', 'facing', 3], ['iAlignment', 'alignment', 3]]);
        looksOf = [material(item.material, spriteVertex, spriteFragment, {grid: {value: new T.Vector2(...(item.grid ?? [1, 1]))}, facing: face,
          aligned: {value: item.alignment === 'custom'}, blendFrames: {value: Boolean(item.blend_frames)}})];
      } else if (item.type === 'mesh') {
        const pieces = models.get(item.mesh);
        part = instanced(item, pieces, [['iPosition', 'position', 3], ['iColor', 'color', 4], ['iScale', 'scale', 3], ['iOrientation', 'orientation', 4]]);
        // 'camera' looks along the view, unlike a sprite, where it is the default.
        const turn = {value: {camera: 1, camera_position: 2}[item.facing] ?? 0};
        looksOf = pieces.map(piece => material(item.materials[piece.slot], meshVertex, plainFragment, {facing: turn}));
      } else {
        part = ribbon(item);
        looksOf = [material(item.material, ribbonVertex, plainFragment, {facing: face})];
      }
      part.meshes = part.geometries.map((geometry, k) => {
        const mesh = new T.Mesh(geometry, looksOf[k]);
        mesh.frustumCulled = false; mesh.renderOrder = drawOrder; object.add(mesh);
        return mesh;
      });
      drawOrder++; emitters[i].parts.push(part);
    }
  });

  const reference = recording.reference;
  let strip, stripLoad, layer;
  const screenScene = new T.Scene(), screenCamera = new T.OrthographicCamera(-1, 1, 1, -1, 0, 1);
  const over = {vertexShader: screenVertex, depthTest: false, depthWrite: false, toneMapped: false, transparent: true,
    blending: T.CustomBlending, blendSrc: T.OneFactor, blendDst: T.OneMinusSrcAlphaFactor};
  const compose = own(new T.ShaderMaterial({...over, fragmentShader: layerFragment,
    uniforms: {map: {value: null}, film: {value: recording.tone !== 'none'}, extent: {value: new T.Vector2(1, 1)}}}));
  const clip = own(new T.ShaderMaterial({...over, fragmentShader: clipFragment,
    uniforms: {map: {value: null}, cover: {value: null}, covered: {value: false}, tile: {value: new T.Vector4()}, extent: {value: new T.Vector2(1, 1)}}}));
  const hide = own(new T.MeshBasicMaterial({colorWrite: false}));
  const screen = new T.Mesh(full, compose); screen.frustumCulled = false; screenScene.add(screen);
  const view = new T.Vector3(), lastView = new T.Vector3(Infinity), size = new T.Vector2(), inverse = new T.Matrix4();
  const clearColor = new T.Color();

  // Both pictures or neither: a failed attempt releases what it loaded and can be tried again.
  async function readStrip() {
    const kept = own(keeper()), {image, cover, columns, count, tile} = reference;
    try {
      const pictures = await Promise.all([image, cover].map(name => name ? picture(T, recording, kept.own, name, true) : null));
      for (const {width, height} of pictures.filter(Boolean).map(item => item.image)) {
        if (Math.min(columns, count) * tile > width || Math.ceil(count / columns) * tile > height) throw broken();
      }
      return pictures;
    } catch (error) { kept.dispose(); throw error; }
  }

  const effect = {
    object, emitters, recording, frames, fps, count: 0, frame: 0, showReference: false,
    duration: frames / fps,
    bounds: new T.Box3(new T.Vector3(...recording.bounds[0]), new T.Vector3(...recording.bounds[1])),
    camera: reference?.camera ?? null, hasReference: Boolean(reference),
    setEmitter(index, on) { emitters[index].visible = on; },
    async loadReference() {
      stripLoad ??= readStrip().catch(error => { stripLoad = null; throw error; });
      strip = await stripLoad;
      clip.uniforms.map.value = strip[0]; clip.uniforms.cover.value = strip[1]; clip.uniforms.covered.value = Boolean(strip[1]);
    },
    // The space the visible particles of one frame fill.
    frameBounds(frame, box) {
      box.makeEmpty();
      const at = (item, name, i, c) => {
        const track = item.values[name];
        if (!track) return (item.constants[name] ?? trackDefault(name))[c];
        const raw = track.array[i * track.width + c];
        return track.half ? T.DataUtils.fromHalfFloat(raw) : raw;
      };
      const point = new T.Vector3(), room = new T.Vector3();
      for (const row of rows) for (const item of row.renderers) {
        const mesh = item.type === 'mesh' && models.get(item.mesh)[0]?.geometry;
        if (mesh && !mesh.boundingSphere) mesh.computeBoundingSphere();
        for (let i = item.starts[frame], end = i + item.counts[frame]; i < end; i++) {
          if (at(item, 'color', i, 3) < .05) continue;
          const reach = mesh ? mesh.boundingSphere.radius * at(item, 'scale', i, 0) : at(item, 'size', i, 0) / 2;
          point.set(at(item, 'position', i, 0), at(item, 'position', i, 1), at(item, 'position', i, 2)); room.setScalar(Math.abs(reach));
          box.expandByPoint(point.clone().sub(room)).expandByPoint(point.add(room));
        }
      }
      if (box.isEmpty()) box.copy(this.bounds);
      return box;
    },
    // Picks the particles for a moment and a camera. Returns how many are drawn.
    prepare(time, camera) {
      const frame = this.frame = Math.min(frames - 1, Math.max(0, Math.floor(time * fps + 1e-4)));
      object.updateWorldMatrix(true, false);
      camera.updateMatrixWorld();
      camera.getWorldDirection(view).transformDirection(inverse.copy(object.matrixWorld).invert());
      const moved = view.distanceToSquared(lastView) > 1e-6;
      if (moved) lastView.copy(view);
      this.count = 0;
      for (const emitter of emitters) for (const part of emitter.parts) {
        const count = emitter.visible ? part.update(frame, view, moved) : 0;
        for (const mesh of part.meshes) mesh.visible = count > 0;
        this.count += count;
      }
    },
    // Draws the prepared frame over what the renderer already shows. `blockers` hide particles behind them.
    render(renderer, camera, samples = 0, blockers = []) {
      const auto = renderer.autoClear, mapping = renderer.toneMapping;
      renderer.autoClear = false; renderer.toneMapping = T.NoToneMapping;
      const alpha = renderer.getClearAlpha(); renderer.getClearColor(clearColor);
      try {
        if (this.showReference && strip) {
          const {columns, count, every, tile} = reference, {width, height} = strip[0].image;
          const shot = Math.floor(this.frame / every);
          if (shot >= count) return;
          clip.uniforms.tile.value.set(shot % columns * tile / width, Math.floor(shot / columns) * tile / height, tile / width, tile / height);
          const half = Math.tan(T.MathUtils.degToRad(reference.camera.fov / 2)) / Math.tan(T.MathUtils.degToRad(camera.fov / 2));
          clip.uniforms.extent.value.set(half / camera.aspect, half);
          screen.material = clip;
        } else {
          renderer.getDrawingBufferSize(size);
          if (!layer || layer.width !== size.x || layer.height !== size.y || layer.samples !== samples) {
            layer?.dispose();
            layer = new T.WebGLRenderTarget(size.x, size.y, {type: T.HalfFloatType, samples, colorSpace: T.LinearSRGBColorSpace});
          }
          renderer.setRenderTarget(layer); renderer.setClearColor(0x000000, 0); renderer.clear();
          for (const node of blockers) {
            const swapped = [];
            node.traverse(item => { if (item.isMesh) { swapped.push([item, item.material]); item.material = hide; } });
            renderer.render(node, camera);
            for (const [item, own] of swapped) item.material = own;
          }
          renderer.render(object, camera);
          compose.uniforms.map.value = layer.texture;
          screen.material = compose;
        }
        renderer.setRenderTarget(null); renderer.render(screenScene, screenCamera);
      } finally {
        renderer.setRenderTarget(null); renderer.setClearColor(clearColor, alpha);
        renderer.autoClear = auto; renderer.toneMapping = mapping;
      }
    },
    dispose() {
      layer?.dispose(); dispose();
    },
  };
  return effect;
}
