import {t as $t, MessageError as $MessageError} from './i18n.js';

// Reads .fxrec files (docs/fxrec.md): a zip holding effect.json, one binary of particle tracks, textures and meshes.
// Everything the viewer allocates or draws by is checked here first.
const limits = {bytes: 512 * 1024 ** 2, manifest: 64 * 1024 ** 2, frames: 36000, fps: 240, side: 8192, pixels: 128 * 1024 ** 2,
  renderers: 256, materials: 256, particles: 1_000_000, vertices: 2_000_000};
const none = list => list === undefined || Array.isArray(list) && !list.length;
export const broken = () => new $MessageError($t('effect_file_is_damaged'));
const need = good => { if (!good) throw broken(); };
const sizes = {position: 3, color: 4, size: 2, rotation: 1, frame: 1, camera_offset: 1, uv_scale: 2, pivot: 2,
  facing: 3, alignment: 3, orientation: 4, scale: 3, ribbon: 1};
const defaults = {color: [1, 1, 1, 1], size: [1, 1], rotation: [0], frame: [0], camera_offset: [0], uv_scale: [1, 1],
  pivot: [.5, .5], facing: [0, 0, 1], alignment: [0, 1, 0], orientation: [0, 0, 0, 1], scale: [1, 1, 1], ribbon: [0]};
export const trackDefault = name => defaults[name];

const table = Uint32Array.from({length: 256}, (_, n) => {
  for (let i = 0; i < 8; i++) n = n & 1 ? 0xedb88320 ^ n >>> 1 : n >>> 1;
  return n;
});
function crc32(bytes) {
  let sum = -1;
  for (let i = 0; i < bytes.length; i++) sum = table[(sum ^ bytes[i]) & 255] ^ sum >>> 8;
  return ~sum >>> 0;
}

const tooLarge = most => new $MessageError($t('effect_file_is_too_large', {p1: most / 1024 ** 2}));

// Reads an answer of at most `most` bytes. It stops arriving at the limit, whatever length it announced.
export async function download(response, most = limits.bytes) {
  if (Number(response.headers.get('Content-Length')) > most) { response.body.cancel(); throw tooLarge(most); }
  let left = most;
  const counted = response.body.pipeThrough(new TransformStream({transform(chunk, out) {
    left -= chunk.byteLength;
    if (left < 0) out.error(tooLarge(most)); else out.enqueue(chunk);
  }}));
  try { return await new Response(counted).arrayBuffer(); }
  catch (error) { throw left < 0 ? tooLarge(most) : error; }
}

// Nothing is unpacked before all entries together are known to fit in `most` bytes.
export function readZip(buffer, most = limits.bytes) {
  const bytes = new Uint8Array(buffer), view = new DataView(buffer);
  let end = bytes.length - 22;
  while (end >= 0 && end > bytes.length - 65558 && view.getUint32(end, true) !== 0x06054b50) end--;
  need(end >= 0 && view.getUint32(end, true) === 0x06054b50);
  const files = new Map(), decoder = new TextDecoder();
  let at = view.getUint32(end + 16, true), total = 0;
  for (let i = view.getUint16(end + 10, true); i > 0; i--) {
    need(at + 46 <= bytes.length && view.getUint32(at, true) === 0x02014b50);
    const nameSize = view.getUint16(at + 28, true), offset = view.getUint32(at + 42, true), method = view.getUint16(at + 10, true);
    const packed = view.getUint32(at + 20, true), size = view.getUint32(at + 24, true);
    need(at + 46 + nameSize <= bytes.length && offset + 30 + nameSize <= bytes.length && view.getUint32(offset, true) === 0x04034b50);
    const name = decoder.decode(bytes.subarray(at + 46, at + 46 + nameSize));
    const flags = view.getUint16(at + 8, true);
    // Both headers of an entry must agree. Bit 3 leaves the sizes to a record behind the data, so only the directory has them.
    need(!files.has(name) && !(flags & 1) && view.getUint16(offset + 6, true) === flags && view.getUint16(offset + 8, true) === method &&
      view.getUint16(offset + 26, true) === nameSize && decoder.decode(bytes.subarray(offset + 30, offset + 30 + nameSize)) === name);
    need(flags & 8 || [[14, 16], [18, 20], [22, 24]].every(([local, central]) => view.getUint32(offset + local, true) === view.getUint32(at + central, true)));
    const start = offset + 30 + nameSize + view.getUint16(offset + 28, true);
    total += size;
    if (total > most) throw tooLarge(most);
    need(start + packed <= bytes.length && (method === 8 || method === 0 && packed === size));
    files.set(name, {method, size, sum: view.getUint32(at + 16, true), body: bytes.subarray(start, start + packed)});
    at += 46 + nameSize + view.getUint16(at + 30, true) + view.getUint16(at + 32, true);
  }
  async function unpack({method, size, body}) {
    if (!method) return body;
    const output = new Uint8Array(size);
    let filled = 0;
    const reader = new Blob([body]).stream().pipeThrough(new DecompressionStream('deflate-raw')).getReader();
    try {
      for (let step = await reader.read(); !step.done; step = await reader.read()) {
        if (filled + step.value.length > size) { reader.cancel(); throw broken(); }
        output.set(step.value, filled); filled += step.value.length;
      }
    } catch { throw broken(); }
    need(filled === size);
    return output;
  }
  return {
    has: name => files.has(name), size: name => files.get(name)?.size ?? 0,
    async read(name) {
      const entry = files.get(name);
      need(entry);
      const output = await unpack(entry);
      need(crc32(output) === entry.sum);
      return output;
    },
  };
}

const whole = (value, low, high) => Number.isInteger(value) && value >= low && value <= high;
const numbers = (value, count) => Array.isArray(value) && value.length === count && value.every(Number.isFinite);

function readRenderer(renderer, {frames, materials}, zip, data) {
  const {type, counts, tracks = {}, constants = {}, grid, uv = {}} = renderer;
  const look = index => whole(index, 0, materials.length - 1);
  need(Array.isArray(counts) && counts.length === frames && counts.every(n => whole(n, 0, limits.particles)));
  need(type === 'mesh' ? zip.has(renderer.mesh) && Array.isArray(renderer.materials) && renderer.materials.every(look) : look(renderer.material));
  need(grid === undefined || numbers(grid, 2) && grid.every(n => whole(n, 1, 4096)));
  need((uv.tile ?? 0) >= 0 && numbers(uv.scale ?? [1, 1], 2) && numbers(uv.offset ?? [0, 0], 2));
  const width = name => type === 'ribbon' && name === 'size' ? 1 : sizes[name];
  const starts = new Array(frames);
  let total = 0, most = 0;
  counts.forEach((count, i) => { starts[i] = total; total += count; most = Math.max(most, count); });
  // A newer exporter may add values this viewer does not know.
  for (const name of Object.keys(constants)) need(!Object.hasOwn(sizes, name) || numbers(constants[name], width(name)));
  const values = {};
  for (const [name, track] of Object.entries(tracks)) {
    if (!Object.hasOwn(sizes, name)) continue;
    const Kind = track.type === 'f32' ? Float32Array : track.type === 'f16' ? Uint16Array : null;
    need(Kind && track.size === width(name) && whole(track.offset, 0, data.length) && track.offset % 4 === 0);
    need(track.offset + total * track.size * Kind.BYTES_PER_ELEMENT <= data.length);
    values[name] = {width: track.size, half: Kind === Uint16Array, array: new Kind(data.buffer, data.byteOffset + track.offset, total * track.size)};
  }
  need(!total || values.position && !values.position.half);
  return {...renderer, counts, starts, total, most, constants, values};
}

function checkManifest({bounds, materials, emitters, reference, poster_frame: poster = 0, frames, fps}, zip) {
  need(whole(frames, 1, limits.frames) && fps > 0 && fps <= limits.fps && whole(poster, 0, frames - 1));
  need(Array.isArray(bounds) && bounds.length === 2 && bounds.every(corner => numbers(corner, 3)) && bounds[0].every((low, i) => low <= bounds[1][i]));
  need(Array.isArray(materials) && materials.length <= limits.materials);
  for (const {texture, color, intensity = 1} of materials) {
    need((texture === undefined || zip.has(texture)) && (color === undefined || numbers(color, 4)) && intensity >= 0 && Number.isFinite(intensity));
  }
  need(Array.isArray(emitters) && emitters.reduce((sum, {renderers}) => sum + renderers.length, 0) <= limits.renderers);
  if (!reference) return;
  const {image, cover, tile, columns, count, every, camera} = reference;
  need(zip.has(image) && (!cover || zip.has(cover)) && whole(tile, 1, limits.side) && whole(columns, 1, limits.side) &&
    whole(count, 1, frames) && whole(every, 1, frames) && numbers(camera.position, 3) && numbers(camera.target, 3) && camera.fov >= 1 && camera.fov <= 170);
}

export async function readRecording(buffer, most) {
  const zip = readZip(buffer, most);
  need(zip.size('effect.json') <= limits.manifest);
  const source = await zip.read('effect.json');
  try {
    const manifest = JSON.parse(new TextDecoder().decode(source));
    need(manifest.format === 'fxrec');
    if (manifest.version !== 1) throw new $MessageError($t('effect_file_needs_a_newer_hub', {p1: String(manifest.version)}));
    checkManifest(manifest, zip);
    let data = await zip.read(manifest.data ?? 'particles.bin');
    if (data.byteOffset % 4) data = data.slice();
    const emitters = manifest.emitters.map(emitter => ({name: String(emitter.name),
      renderers: emitter.renderers.filter(item => ['sprite', 'mesh', 'ribbon'].includes(item.type)).map(item => readRenderer(item, manifest, zip, data))}));
    need(emitters.reduce((sum, row) => row.renderers.reduce((all, item) => all + item.most, sum), 0) <= limits.particles);
    const pixels = new Map(), vertices = new Map(), sum = map => [...map.values()].reduce((all, value) => all + value, 0);
    return {...manifest, emitters,
      // A picture as PNG bytes, refused before it is decoded when it or all of them together are too large.
      async picture(name) {
        const bytes = await zip.read(name), head = new DataView(bytes.buffer, bytes.byteOffset, bytes.length);
        need(bytes.length > 33 && head.getUint32(0) === 0x89504e47 && head.getUint32(12) === 0x49484452);
        const width = head.getUint32(16), height = head.getUint32(20);
        pixels.set(name, width * height);
        need(width && height && width <= limits.side && height <= limits.side && sum(pixels) <= limits.pixels);
        return bytes;
      },
      async mesh(name) {
        const bytes = await zip.read(name);
        try { vertices.set(name, checkMesh(bytes)); } catch { throw broken(); }
        need(sum(vertices) <= limits.vertices);
        return bytes;
      },
    };
  } catch (error) { throw error instanceof $MessageError ? error : broken(); }
}

// Meshes are plain geometry in one GLB: nothing in them may point outside the file or ask for more memory than it holds.
// Returns how many vertices are drawn, a mesh used by two nodes counting twice.
function checkMesh(bytes) {
  const head = new DataView(bytes.buffer, bytes.byteOffset, bytes.length);
  need(bytes.length >= 20 && head.getUint32(0, true) === 0x46546c67 && head.getUint32(16, true) === 0x4e4f534a && head.getUint32(12, true) <= bytes.length - 20);
  const jsonSize = head.getUint32(12, true), gltf = JSON.parse(new TextDecoder().decode(bytes.subarray(20, 20 + jsonSize)));
  const {buffers, bufferViews, accessors, nodes, meshes} = gltf;
  need([gltf.images, gltf.textures, gltf.extensionsUsed, gltf.extensionsRequired, gltf.skins, gltf.animations].every(none));
  need(buffers.length === 1 && buffers[0].uri === undefined && buffers[0].byteLength <= bytes.length - 28 - jsonSize);
  need(bufferViews.every(({buffer, byteOffset = 0, byteLength}) => buffer === 0 && whole(byteOffset, 0, buffers[0].byteLength) && whole(byteLength, 1, buffers[0].byteLength - byteOffset)));
  need(accessors.every(({bufferView, byteOffset = 0, componentType, count, type, sparse}) => {
    const view = bufferViews[bufferView], size = {5121: 1, 5123: 2, 5125: 4, 5126: 4}[componentType] * {SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4}[type];
    const stride = view.byteStride ?? size;
    return !sparse && whole(count, 1, 6 * limits.vertices) && whole(byteOffset, 0, view.byteLength) && whole(stride, size, 252) &&
      byteOffset + (count - 1) * stride + size <= view.byteLength;
  }));
  const corners = meshes.map(mesh => mesh.primitives.reduce((sum, item) => sum + accessors[item.attributes.POSITION].count, 0));
  const drawn = nodes.reduce((sum, node) => sum + (corners[node.mesh] ?? 0), 0);
  need(drawn <= limits.vertices);
  return drawn;
}
