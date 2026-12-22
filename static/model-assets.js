import {t as $t, MessageError as $MessageError, errorText, message, joined} from './i18n.js';
import {prepareFbx} from './fbx-animation.js';

const pin = 'https://esm.sh/three@0.170.0';
export const three = () => import(`${pin}?target=es2022`);
export const moduleAt = path => import(`${pin}/examples/jsm/${path}.js?target=es2022`);
const gltfSupport = new Set(`KHR_lights_punctual KHR_materials_clearcoat KHR_materials_dispersion KHR_materials_ior
 KHR_materials_sheen KHR_materials_specular KHR_materials_transmission KHR_materials_iridescence
 KHR_materials_anisotropy KHR_materials_unlit KHR_materials_volume KHR_texture_transform KHR_mesh_quantization
 KHR_materials_emissive_strength EXT_materials_bump EXT_texture_webp EXT_texture_avif EXT_mesh_gpu_instancing`.split(/\s+/));
const denied = '/api/file/';
export const loadedResourcePaths = new WeakMap();

function filename(url) {
  try { return decodeURIComponent(new URL(url, location.href).pathname.split('/').at(-1)) || $t('unnamed'); }
  catch { return $t('invalid_path'); }
}
function localURL(value, base) {
  try {
    const url = new URL(value, base);
    const ref = decodeURIComponent(url.pathname.slice(denied.length));
    if (url.origin === location.origin && url.pathname.startsWith(denied) && ref &&
        !/[\\:\x00-\x1f]/.test(ref) && !ref.split('/').some(part => part === '..' || part === '.')) return url.href;
  } catch { /* The file endpoint still enforces its own resolved-root and extension rules. */ }
  return null;
}
export function modelResourcePath(value) {
  const url = value && localURL(value, location.href);
  return url ? decodeURIComponent(new URL(url).pathname.slice(denied.length)) : null;
}

function localBlob(value) {
  return /^blob:/i.test(value) && new URL(value, location.href).origin === location.origin;
}

function sidecar(value, base) {
  if (/^(?:data|blob):/i.test(value)) return /^data:/i.test(value) ? value : null;
  if (/^(?:[a-z][\w+.-]*:|[\\/])/i.test(value)) return null;
  return localURL(value, base);
}
function glbJSON(bytes) {
  const header = new DataView(bytes);
  if (bytes.byteLength < 20 || header.getUint32(0, true) !== 0x46546c67 || header.getUint32(4, true) !== 2 ||
      header.getUint32(16, true) !== 0x4e4f534a || header.getUint32(12, true) > bytes.byteLength - 20) throw new $MessageError($t('invalid_glb_2_0_header'));
  return JSON.parse(new TextDecoder().decode(new Uint8Array(bytes, 20, header.getUint32(12, true))));
}
function wrapGLB(json, buffer) {
  const bytes = new TextEncoder().encode(JSON.stringify(json));
  const old = new DataView(buffer), offset = old.getUint32(12, true) + 20;
  const length = Math.ceil(bytes.length / 4) * 4;
  const result = new Uint8Array(20 + length + buffer.byteLength - offset);
  result.set(new Uint8Array(buffer, 0, 20));
  const header = new DataView(result.buffer); header.setUint32(8, result.length, true); header.setUint32(12, length, true);
  result.fill(32, 20, 20 + length); result.set(bytes, 20); result.set(new Uint8Array(buffer, offset), 20 + length);
  return result.buffer;
}

// A missing external buffer must not suppress meshes backed by other buffers.
function discardMissingBuffers(gltf, missing, missingImage) {
  const viewMissing = index => {
    const view = gltf.bufferViews?.[index];
    return view && (missing.has(view.buffer) || missing.has(view.extensions?.EXT_meshopt_compression?.buffer));
  };
  const accessorMissing = index => {
    const accessor = gltf.accessors?.[index];
    return accessor && (viewMissing(accessor.bufferView) ||
      viewMissing(accessor.sparse?.indices.bufferView) || viewMissing(accessor.sparse?.values.bufferView));
  };
  const attributesMissing = attrs => Object.values(attrs ?? {}).some(accessorMissing);
  for (const mesh of gltf.meshes ?? []) {
    mesh.primitives = mesh.primitives.filter(primitive => !accessorMissing(primitive.indices) &&
      !attributesMissing(primitive.attributes) && !(primitive.targets ?? []).some(attributesMissing) &&
      !viewMissing(primitive.extensions?.KHR_draco_mesh_compression?.bufferView));
  }
  const noWeights = new Set();
  for (const [i, node] of (gltf.nodes ?? []).entries()) {
    if (node.mesh === undefined) continue;
    const skin = gltf.skins?.[node.skin];
    if (!gltf.meshes[node.mesh].primitives.length || accessorMissing(skin?.inverseBindMatrices) ||
        attributesMissing(node.extensions?.EXT_mesh_gpu_instancing?.attributes)) {
      delete node.mesh; delete node.skin; noWeights.add(i);
    }
  }
  gltf.animations = (gltf.animations ?? []).filter(clip => !clip.samplers.some(sampler =>
    accessorMissing(sampler.input) || accessorMissing(sampler.output)) &&
    !clip.channels.some(channel => channel.target.path === 'weights' && noWeights.has(channel.target.node)));
  for (const [i, image] of (gltf.images ?? []).entries()) if (viewMissing(image.bufferView)) {
    delete image.bufferView; image.uri = missingImage(image.name || $t('embedded_texture', {p1: i + 1}));
  }
}

const imageExtension = /\.(?:png|jpe?g|webp|gif|bmp|tga|tiff?|exr|dds|hdr|ktx2?|avif|svg)$/i;

export function referencedTexture(files, name) {
  if (name === 'undefined') return {notice: $t('the_fbx_texture_has_no_linked_image')};
  const key = String(name).toLowerCase();
  let match;
  for (const item of files) {
    if (item.path.split('/').at(-1).toLowerCase() !== key) continue;
    if (match) return {notice: $t('the_model_references_but_the_asset_has', {p1: name})};
    match = item;
  }
  if (match) return {match};
  const unsaved = imageExtension.test(name) ? '' : $t('the_image_may_not_have_been_saved');
  return {notice: $t('the_model_references_but_the_asset_does', {p1: name, p2: unsaved})};
}

async function parseWithTextures(manager, signal, parse, onDone) {
  // FBX and OBJ return before their texture loaders finish; wait before rendering or caching a thumbnail.
  const batch = 'model-texture-batch';
  manager.itemStart(batch);
  let done;
  const settled = new Promise(resolve => { done = resolve; });
  manager.onLoad = () => { onDone?.(); done(); };
  signal.addEventListener('abort', done, {once: true});
  try {
    const object = parse();
    manager.itemEnd(batch);
    await settled;
    if (!signal.aborted) fixMissingMaps(object);
    return object;
  } finally {
    signal.removeEventListener('abort', done);
  }
}

function fixMissingMaps(object, expectsBaseMap) {
  const checked = new Set(), discarded = new Set();
  object.traverse(node => {
    if (!node.material) return;
    for (const material of Array.isArray(node.material) ? node.material : [node.material]) {
      if (!material || checked.has(material)) continue;
      checked.add(material);
      let missingBase = !material.map && expectsBaseMap?.(material);
      for (const slot in material) {
        const texture = material[slot];
        if (!texture?.isTexture) continue;
        const image = texture.source.data;
        if (image && (!texture.isDataTexture || image.data)) continue;
        material[slot] = null;
        discarded.add(texture);
        if (slot === 'map') missingBase = true;
      }
      if (missingBase) material.color?.setHex(0xff00ff);
    }
  });
  for (const texture of discarded) texture.dispose();
}

export async function readModel(T, fileURL, file, asset, signal, report) {
  const ext = file.preview_ext || file.ext;
  const url = new URL(file.preview_url || fileURL(file.path, file.version), location.href).href;
  const folder = new URL('.', url).href;
  const role = new Map(), notices = new Map();
  const noticeTexts = () => [...notices.values()].map(item => item.text);
  function tell(text, info = false) {
    const key = String(text);
    if (notices.has(key)) return;
    notices.set(key, {text, info});
    report(joined(noticeTexts(), '\n'), [...notices.values()].every(item => item.info));
  }
  function resourceNotice(path, kind, blocked = false) {
    const impact = kind === 'buffer' ? $t('could_not_load_referenced_geometry_or_animation') :
      kind === 'material' ? $t('showing_with_the_default_material') : $t('showing_without_this_texture');
    tell($t('model_resource_notice', {p1: filename(path), p2: $t(kind), p3: $t(blocked ? 'path_blocked' : 'missing_or_unreadable'), p4: impact}));
  }
  const manager = new T.LoadingManager();
  const bad = new Map();
  function reject(value, kind) {
    const proxy = `${location.origin}${denied}?blocked=${bad.size}`;
    bad.set(proxy, [value, kind]); resourceNotice(value, kind, true); return proxy;
  }
  manager.setURLModifier(candidate => {
    if (bad.has(candidate) || /^data:/i.test(candidate) || localBlob(candidate)) return candidate;
    return localURL(candidate, folder) ?? reject(candidate, "texture");
  });
  manager.onError = candidate => {
    if (bad.has(candidate) || signal.aborted) return;
    const key = candidate.split('?')[0];
    resourceNotice(candidate, role.get(key) ?? (/\.bin$/i.test(key) ? "buffer" : /\.mtl$/i.test(key) ? "material" : "texture"));
  };
  async function fetchFile(ref, text = false) {
    const response = await fetch(ref, {signal});
    if (!response.ok) {
      const failure = file.preview_url && ref === url ? await response.json().catch(() => null) : null;
      throw new $MessageError(message(failure?.error) || $t('could_not_load', {p1: filename(ref), p2: String(response.status)}));
    }
    return text ? response.text() : response.arrayBuffer();
  }
  if (ext === '.glb' || ext === '.gltf') {
    const binary = ext === '.glb';
    const [{GLTFLoader}, source] = await Promise.all([moduleAt('loaders/GLTFLoader'), fetchFile(url, !binary)]);
    const json = binary ? glbJSON(source) : JSON.parse(source);
    const required = json.extensionsRequired ?? [];
    const unavailable = [...new Set([...(json.extensionsUsed ?? []), ...required])].filter(name => !gltfSupport.has(name));
    if (unavailable.length) tell($t('unsupported_gltf_extensions_export_again_as_a', {p1: unavailable.join(', ')}));
    // Required extensions without a decoder cannot be presented as a successful preview.
    if (required.some(name => !gltfSupport.has(name))) throw new $MessageError($t('unsupported_required_gltf_extensions_export_again_as', {p1: required.filter(name => !gltfSupport.has(name)).join(', ')}));
    let changed = false;
    const missing = new Set(), probes = new Map();
    await Promise.all((json.buffers ?? []).map(async (buffer, index) => {
      if (typeof buffer.uri !== 'string' || /^data:/i.test(buffer.uri)) return;
      const resolved = sidecar(buffer.uri, folder);
      if (!resolved) { missing.add(index); resourceNotice(buffer.uri, "buffer", true); return; }
      role.set(resolved.split('?')[0], "buffer");
      if (!probes.has(resolved)) probes.set(resolved, fetch(resolved, {method: 'HEAD', signal}).catch(() => null));
      const response = await probes.get(resolved);
      if (signal.aborted) return;
      if (!response?.ok || Number(response.headers.get('Content-Length')) < buffer.byteLength) {
        missing.add(index); resourceNotice(resolved, "buffer");
      }
    }));
    signal.throwIfAborted();
    for (const image of json.images ?? []) if (typeof image.uri === 'string') {
      const resolved = sidecar(image.uri, folder);
      if (!resolved) {
        image.uri = reject(image.uri, "texture"); changed = true;
      } else role.set(resolved.split('?')[0], "texture");
    }
    if (missing.size) {
      discardMissingBuffers(json, missing, name => reject(name, "texture"));
      changed = true;
    }
    try {
      const result = await new GLTFLoader(manager).parseAsync(binary ? (changed ? wrapGLB(json, source) : source) : json, folder);
      // Alternate scenes can share resources with the displayed scene. Keep only the actual scene visible.
      const group = new T.Group(); group.add(result.scene);
      for (const other of result.scenes) if (other !== result.scene) { other.visible = false; group.add(other); }
      fixMissingMaps(group, material => {
        const index = result.parser.associations.get(material)?.materials;
        return json.materials?.[index]?.pbrMetallicRoughness?.baseColorTexture !== undefined;
      });
      function texturePath(texture) {
        // ImageBitmap-backed glTF textures have no .src. Follow the loader's texture association instead.
        const index = result.parser.associations.get(texture)?.textures;
        const entry = json.textures?.[index];
        if (!entry) return null;
        const extension = {'image/webp': 'EXT_texture_webp', 'image/avif': 'EXT_texture_avif'}[texture.userData.mimeType];
        const image = json.images?.[(extension && entry.extensions?.[extension]?.source) ?? entry.source];
        return image?.uri ? modelResourcePath(sidecar(image.uri, folder)) : null;
      }
      return {object: group, root: result.scene, clips: result.animations, metres: 1, texturePath};
    } catch (error) {
      if (notices.size) throw new $MessageError(joined([...noticeTexts(), errorText(error), $t('restore_the_supporting_files_or_export_again')], '\n'));
      throw error;
    }
  }
  if (ext === '.fbx') {
    const [{FBXLoader}, {TGALoader}, bytes] = await Promise.all([
      moduleAt('loaders/FBXLoader'), moduleAt('loaders/TGALoader'), fetchFile(url),
    ]);
    const companion = file.path.replace(/\.fbx$/i, '.fbm/');
    const files = new Map(asset.files.map(item => [item.path, item]));
    const nearby = new Map();
    const modelDir = file.path.slice(0, file.path.lastIndexOf('/') + 1);
    for (const item of asset.files) {
      const directory = item.path.slice(0, item.path.lastIndexOf('/') + 1);
      if (directory === companion || directory === modelDir) {
        const key = item.path.toLowerCase();
        nearby.set(key, nearby.has(key) ? null : item);
      }
    }
    const textureURL = item => new URL(fileURL(item.path, item.version), location.href).href;
    const fbxLoader = new FBXLoader(manager);
    const blobs = new Set();
    const releaseBlobs = () => { for (const url of blobs) URL.revokeObjectURL(url); blobs.clear(); };
    signal.addEventListener('abort', releaseBlobs, {once: true});
    // Resolve exact paths first, then accept only an unambiguous basename within this asset.
    function fbxTexture(candidate) {
      if (localBlob(candidate)) { blobs.add(candidate); return candidate; }
      if (/^data:/i.test(candidate)) return candidate;
      const safe = localURL(candidate, folder);
      if (!safe) { resourceNotice(candidate, "texture", true); return null; }
      const name = filename(safe);
      if (safe.startsWith(folder)) {
        const path = companion + name;
        const sidecar = files.get(path) ?? nearby.get(path.toLowerCase());
        if (sidecar) return textureURL(sidecar);
      }
      const localPath = decodeURIComponent(new URL(safe).pathname.slice(denied.length));
      const local = files.get(localPath) ?? nearby.get(localPath.toLowerCase());
      if (local) return textureURL(local);
      const {match, notice} = referencedTexture(asset.files, name);
      if (!match) { tell(notice); return null; }
      const relative = match.path.startsWith(`${asset.folder}/`) ? match.path.slice(asset.folder.length + 1) : match.path;
      tell($t('linked_texture_within_the_same_asset', {p1: name, p2: relative}), true);
      return textureURL(match);
    }
    // The native loader still needs a URL for a texture with no image.
    const emptyImage = 'data:,';
    const onError = manager.onError;
    manager.onError = candidate => { if (candidate !== emptyImage) onError(candidate); };
    manager.setURLModifier(candidate => fbxTexture(candidate) ?? emptyImage);
    const tga = new TGALoader(manager);
    manager.addHandler(/\.tga$/i, {
      path: '', setPath(value) { this.path = value; },
      load(value) {
        const resolved = fbxTexture(this.path ? new URL(String(value), this.path).href : value);
        const texture = resolved ? tga.load(resolved) : new T.Texture();
        if (resolved) loadedResourcePaths.set(texture, modelResourcePath(resolved));
        return texture;
      },
    });
    for (const ext of ['tif', 'tiff', 'exr', 'dds', 'hdr', 'ktx2']) manager.addHandler(new RegExp(`\\.${ext}$`, 'i'), {
      setPath() {}, load(value) {
        tell($t('fbx_texture_is_unsupported_and_wont_be', {p1: filename(value || ext), p2: ext}));
        return new T.Texture();
      },
    });
    const decoder = new TextDecoder();
    const text = decoder.decode(new Uint8Array(bytes, 0, Math.min(22, bytes.byteLength))).startsWith('Kaydara FBX Binary')
      ? null : decoder.decode(bytes);
    let root, upAxis, upSign;
    try {
      const prepared = prepareFbx(bytes, text);
      ({upAxis, upSign} = prepared);
      root = await parseWithTextures(manager, signal, () => fbxLoader.parse(prepared.buffer, folder), releaseBlobs);
    } catch (error) {
      releaseBlobs();
      throw new $MessageError($t('export_again_as_a_supported_fbx_or', {p1: errorText(error)}));
    } finally {
      signal.removeEventListener('abort', releaseBlobs);
    }
    if (text !== null) {
      const shading = new Set([...text.matchAll(/^\s*ShadingModel:\s*"([^"]+)"/gm)]
        .map(match => match[1]).filter(name => !/^(?:lambert|phong)$/i.test(name)));
      if (shading.size) tell($t('unsupported_fbx_shading_using_a_substitute_material', {p1: [...shading].join(', ')}));
    }
    // FBXLoader can unwrap a single Group, leaving the global settings on its parent.
    const cm = root.userData.unitScaleFactor ?? root.parent?.userData.unitScaleFactor;
    let object = root;
    if ([0, 1, 2].includes(upAxis) && Math.abs(upSign) === 1 && (upAxis !== 1 || upSign < 0)) {
      object = new T.Group();
      object.quaternion.setFromUnitVectors(new T.Vector3().setComponent(upAxis, upSign), new T.Vector3(0, 1, 0));
      object.updateMatrixWorld();
      object.add(root);
    }
    return {object, root, clips: root.animations, metres: Number.isFinite(cm) && cm > 0 ? cm / 100 : null};
  }
  const [{OBJLoader}, {MTLLoader}, source] = await Promise.all([
    moduleAt('loaders/OBJLoader'), moduleAt('loaders/MTLLoader'), fetchFile(url, true),
  ]);
  const loader = new OBJLoader(manager);
  const references = [...source.matchAll(/^\s*mtllib[ \t]+([^\r\n]+)$/gm)].map(match => match[1].trim().replaceAll('\\', '/'));
  if (!references.length) {
    const adjacent = file.path.replace(/\.obj$/i, '.mtl');
    if (asset.files.some(item => item.path === adjacent)) references.push(adjacent.split('/').at(-1));
  }
  const mtlLoader = new MTLLoader(manager);
  const materials = (await Promise.all(references.map(async reference => {
    const mtl = sidecar(reference, folder);
    if (!mtl || /^data:/i.test(mtl)) { resourceNotice(reference, "material", true); return null; }
    try { return {creator: mtlLoader.parse(await fetchFile(mtl, true), new URL('.', mtl).href), path: modelResourcePath(mtl)}; }
    catch { if (!signal.aborted) resourceNotice(mtl, "material"); return null; }
  }))).filter(Boolean);
  if (materials.length) loader.setMaterials({create(name) {
    const source = materials.find(({creator}) => Object.hasOwn(creator.materialsInfo, name));
    if (source) {
      const material = source.creator.create(name);
      loadedResourcePaths.set(material, source.path);
      return material;
    }
    if (name) tell($t('obj_material_slot_not_found_using_the', {p1: name}));
    return null;
  }});
  signal.throwIfAborted();
  const object = await parseWithTextures(manager, signal, () => loader.parse(source));
  return {object, root: object, clips: [], metres: null};
}

export function analyze(T, root, clips = []) {
  root.updateWorldMatrix(true, true);
  const bounds = new T.Box3(), moved = new T.Box3();
  const point = new T.Vector3();
  const materials = new Set(), joints = new Set(), original = new Map();
  const nodes = [];
  root.traverse(node => {
    nodes.push(node);
    if (node.isBone) joints.add(node);
    if (node.skeleton) for (const bone of node.skeleton.bones) joints.add(bone);
  });
  let meshes = 0, slots = 0, base = 0, rendered = 0, instances = 0, missingUV = 0;
  root.traverseVisible(node => {
    const geometry = node.geometry, position = geometry?.attributes.position;
    if (!position || node.isInstancedMesh && !node.count) return;
    if (node.isMesh) {
      const entries = Array.isArray(node.material) ? node.material : [node.material];
      const total = geometry.index?.count ?? position.count;
      const range = geometry.drawRange, end = Math.min(total, range.start + range.count);
      const groups = Array.isArray(node.material) ? geometry.groups : [{start: 0, count: total, materialIndex: 0}];
      let triangles = 0, draws = false;
      for (const group of groups) {
        const material = entries[group.materialIndex];
        const count = Math.min(end, group.start + group.count) - Math.max(0, range.start, group.start);
        if (count >= 3 && material?.visible) {
          materials.add(material); triangles += Math.floor(count / 3); draws = true;
        }
      }
      if (!draws) return;
      meshes++; slots += position.count; base += triangles;
      rendered += triangles * (node.isInstancedMesh ? node.count : 1);
      if (node.isInstancedMesh) instances += node.count;
      if (!geometry.attributes.uv) missingUV++;
      original.set(node, node.material);
      node.castShadow = node.receiveShadow = true;
    }
    if (node.isInstancedMesh) {
      node.computeBoundingBox(); bounds.union(moved.copy(node.boundingBox).applyMatrix4(node.matrixWorld));
    } else if (node.isMesh) {
      for (let i = 0; i < position.count; i++) bounds.expandByPoint(node.getVertexPosition(i, point).applyMatrix4(node.matrixWorld));
    } else {
      if (!geometry.boundingBox) geometry.computeBoundingBox();
      bounds.union(moved.copy(geometry.boundingBox).applyMatrix4(node.matrixWorld));
    }
  });
  if (!meshes) {
    const targets = new Set();
    const plain = node => node.type === 'Object3D' || node.isGroup;
    for (const clip of clips) for (const {name} of clip.tracks) {
      const {nodeName, objectName, propertyName} = T.PropertyBinding.parseTrackName(name);
      if (objectName || !['position', 'quaternion', 'scale', 'rotation'].includes(propertyName)) continue;
      const node = T.PropertyBinding.findNode(root, nodeName);
      if (node && plain(node)) targets.add(node);
    }
    for (const node of targets) joints.add(node);
    // Join tracked transforms through unkeyed joints, without including scene wrappers or unrelated props.
    for (const node of targets) {
      const chain = [];
      let parent = node.parent;
      for (; parent && !joints.has(parent) && parent !== root && plain(parent); parent = parent.parent) chain.push(parent);
      if (joints.has(parent)) for (const joint of chain) joints.add(joint);
    }
  }
  const jointNodes = nodes.filter(node => joints.delete(node));
  jointNodes.push(...joints);
  const skeletonOnly = meshes === 0 && jointNodes.length > 0;
  if (skeletonOnly) {
    // Sample with the same binding/interpolation as playback, then restore the import pose.
    const sample = clips.length ? new T.AnimationMixer(root) : null;
    if (sample) {
      sample.clipAction(clips[0]).play();
      sample.update(0);
      root.updateWorldMatrix(true, true);
    }
    bounds.makeEmpty();
    for (const joint of jointNodes) bounds.expandByPoint(point.setFromMatrixPosition(joint.matrixWorld));
    if (sample) {
      sample.stopAllAction();
      root.updateWorldMatrix(true, true);
    }
    bounds.getSize(point);
    const minimum = Math.max(1e-6, Math.max(point.x, point.y, point.z) * 1e-4);
    for (const axis of ['x', 'y', 'z']) {
      const padding = Math.max(0, (minimum - point[axis]) / 2);
      bounds.min[axis] -= padding; bounds.max[axis] += padding;
    }
  }
  return {bounds, materials, original, meshes, slots, base, rendered, instances, bones: jointNodes.length, jointNodes, skeletonOnly, missingUV};
}
