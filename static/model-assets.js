const pin = 'https://esm.sh/three@0.170.0';
export const three = () => import(`${pin}?target=es2022`);
export const moduleAt = path => import(`${pin}/examples/jsm/${path}.js?target=es2022`);
const gltfSupport = new Set(`KHR_lights_punctual KHR_materials_clearcoat KHR_materials_dispersion KHR_materials_ior
 KHR_materials_sheen KHR_materials_specular KHR_materials_transmission KHR_materials_iridescence
 KHR_materials_anisotropy KHR_materials_unlit KHR_materials_volume KHR_texture_transform KHR_mesh_quantization
 KHR_materials_emissive_strength EXT_materials_bump EXT_texture_webp EXT_texture_avif EXT_mesh_gpu_instancing`.split(/\s+/));
const denied = '/api/file/';

function filename(url) {
  try { return decodeURIComponent(new URL(url, location.href).pathname.split('/').at(-1)) || '(이름 없음)'; }
  catch { return '(잘못된 경로)'; }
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
      header.getUint32(16, true) !== 0x4e4f534a || header.getUint32(12, true) > bytes.byteLength - 20) throw new Error('GLB 2.0 헤더가 올바르지 않습니다.');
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
    delete image.bufferView; image.uri = missingImage(image.name || `내장 텍스처 ${i + 1}`);
  }
}

export async function readModel(T, fileURL, file, asset, signal, report) {
  const ext = file.preview_ext || file.ext;
  const url = new URL(file.preview_url || fileURL(file.path, file.version), location.href).href;
  const folder = new URL('.', url).href;
  const role = new Map(), notices = new Set();
  const tell = text => { if (!notices.has(text)) { notices.add(text); report([...notices].join('\n')); } };
  function resourceNotice(path, kind, blocked = false) {
    const impact = kind === '버퍼' ? '참조 형상 또는 애니메이션을 읽을 수 없음' : kind === '재질' ? '기본 재질로 표시' : '해당 텍스처 없이 표시';
    tell(`${filename(path)} · ${kind} ${blocked ? '경로 차단' : '누락 또는 읽기 실패'} · ${impact}`);
  }
  const manager = new T.LoadingManager();
  const bad = new Map();
  function reject(value, kind) {
    const proxy = `${location.origin}${denied}?blocked=${bad.size}`;
    bad.set(proxy, [value, kind]); resourceNotice(value, kind, true); return proxy;
  }
  manager.setURLModifier(candidate => {
    if (bad.has(candidate) || /^data:/i.test(candidate) || localBlob(candidate)) return candidate;
    return localURL(candidate, folder) ?? reject(candidate, '텍스처');
  });
  manager.onError = candidate => {
    if (bad.has(candidate) || signal.aborted) return;
    const key = candidate.split('?')[0];
    resourceNotice(candidate, role.get(key) ?? (/\.bin$/i.test(key) ? '버퍼' : /\.mtl$/i.test(key) ? '재질' : '텍스처'));
  };
  async function fetchFile(ref, text = false) {
    const response = await fetch(ref, {signal});
    if (!response.ok) throw new Error(`${filename(ref)} 읽기 실패 (${response.status})`);
    return text ? response.text() : response.arrayBuffer();
  }
  if (ext === '.glb' || ext === '.gltf') {
    const binary = ext === '.glb';
    const [{GLTFLoader}, source] = await Promise.all([moduleAt('loaders/GLTFLoader'), fetchFile(url, !binary)]);
    const json = binary ? glbJSON(source) : JSON.parse(source);
    const required = json.extensionsRequired ?? [];
    const unavailable = [...new Set([...(json.extensionsUsed ?? []), ...required])].filter(name => !gltfSupport.has(name));
    if (unavailable.length) tell(`미지원 glTF 확장: ${unavailable.join(', ')} · 호환 GLB로 다시 내보내세요.`);
    // Required extensions without a decoder cannot be presented as a successful preview.
    if (required.some(name => !gltfSupport.has(name))) throw new Error(`필수 glTF 확장 미지원: ${required.filter(name => !gltfSupport.has(name)).join(', ')}. 압축/구형 확장 없는 GLB로 다시 내보내세요.`);
    let changed = false;
    const missing = new Set(), probes = new Map();
    await Promise.all((json.buffers ?? []).map(async (buffer, index) => {
      if (typeof buffer.uri !== 'string' || /^data:/i.test(buffer.uri)) return;
      const resolved = sidecar(buffer.uri, folder);
      if (!resolved) { missing.add(index); resourceNotice(buffer.uri, '버퍼', true); return; }
      role.set(resolved.split('?')[0], '버퍼');
      if (!probes.has(resolved)) probes.set(resolved, fetch(resolved, {method: 'HEAD', signal}).catch(() => null));
      const response = await probes.get(resolved);
      if (signal.aborted) return;
      if (!response?.ok || Number(response.headers.get('Content-Length')) < buffer.byteLength) {
        missing.add(index); resourceNotice(resolved, '버퍼');
      }
    }));
    signal.throwIfAborted();
    for (const image of json.images ?? []) if (typeof image.uri === 'string') {
      const resolved = sidecar(image.uri, folder);
      if (!resolved) {
        image.uri = reject(image.uri, '텍스처'); changed = true;
      } else role.set(resolved.split('?')[0], '텍스처');
    }
    if (missing.size) {
      discardMissingBuffers(json, missing, name => reject(name, '텍스처'));
      changed = true;
    }
    try {
      const result = await new GLTFLoader(manager).parseAsync(binary ? (changed ? wrapGLB(json, source) : source) : json, folder);
      // Alternate scenes can share resources with the displayed scene. Keep only the actual scene visible.
      const group = new T.Group(); group.add(result.scene);
      for (const other of result.scenes) if (other !== result.scene) { other.visible = false; group.add(other); }
      return {object: group, root: result.scene, clips: result.animations, metres: 1};
    } catch (error) {
      if (notices.size) throw new Error([...notices, error.message, '부속 파일을 복구하거나 호환 GLB로 다시 내보내세요.'].join('\n'));
      throw error;
    }
  }
  if (ext === '.fbx') {
    const [{FBXLoader}, {TGALoader}, bytes] = await Promise.all([
      moduleAt('loaders/FBXLoader'), moduleAt('loaders/TGALoader'), fetchFile(url),
    ]);
    const companion = file.path.replace(/\.fbx$/i, '.fbm/');
    const files = new Set(asset.files.map(item => item.path));
    const companionURL = new URL(fileURL(companion), location.href).href;
    const fbxLoader = new FBXLoader(manager);
    const blobs = new Set();
    const releaseBlobs = () => { for (const url of blobs) URL.revokeObjectURL(url); blobs.clear(); };
    manager.onLoad = releaseBlobs;
    signal.addEventListener('abort', releaseBlobs, {once: true});
    // Resolve the loader's basename requests against .fbm per file, then the FBX directory.
    manager.setURLModifier(candidate => {
      if (localBlob(candidate)) { blobs.add(candidate); return candidate; }
      if (/^data:/i.test(candidate)) return candidate;
      const safe = localURL(candidate, folder);
      if (!safe) return reject(candidate, '텍스처');
      if (safe.startsWith(folder)) {
        const name = filename(safe);
        if (files.has(companion + name)) return new URL(encodeURIComponent(name), companionURL).href;
      }
      return safe;
    });
    manager.addHandler(/\.tga$/i, new TGALoader(manager));
    for (const ext of ['tif', 'tiff', 'exr', 'dds', 'hdr', 'ktx2']) manager.addHandler(new RegExp(`\\.${ext}$`, 'i'), {
      setPath() {}, load(value) {
        tell(`${filename(value || ext)} · FBX 텍스처 .${ext} 미지원 · 텍스처 없이 표시. PNG/JPEG 포함 GLB로 다시 내보내세요.`);
        return new T.Texture();
      },
    });
    let object;
    try { object = fbxLoader.parse(bytes, folder); }
    catch (error) { releaseBlobs(); throw new Error(`${error.message} · 지원되는 FBX 또는 GLB로 다시 내보내세요.`); }
    const prefix = new TextDecoder().decode(bytes.slice(0, 22));
    if (!prefix.startsWith('Kaydara FBX Binary')) {
      const shading = new Set([...new TextDecoder().decode(bytes).matchAll(/^\s*ShadingModel:\s*"([^"]+)"/gm)]
        .map(match => match[1]).filter(name => !/^(?:lambert|phong)$/i.test(name)));
      if (shading.size) tell(`FBX 셰이딩 미지원: ${[...shading].join(', ')} · 대체 재질로 표시됩니다. 정확한 미리보기가 필요하면 GLB로 다시 내보내세요.`);
    }
    const cm = object.userData.unitScaleFactor;
    return {object, root: object, clips: object.animations, metres: Number.isFinite(cm) && cm > 0 ? cm / 100 : null};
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
    if (!mtl || /^data:/i.test(mtl)) { resourceNotice(reference, '재질', true); return null; }
    try { return mtlLoader.parse(await fetchFile(mtl, true), new URL('.', mtl).href); }
    catch { if (!signal.aborted) resourceNotice(mtl, '재질'); return null; }
  }))).filter(Boolean);
  if (materials.length) loader.setMaterials({create(name) {
    const source = materials.find(creator => Object.hasOwn(creator.materialsInfo, name));
    if (source) return source.create(name);
    if (name) tell(`${name} · OBJ 재질 슬롯을 찾을 수 없음 · 기본 재질로 표시`);
    return null;
  }});
  const object = loader.parse(source); return {object, root: object, clips: [], metres: null};
}

export function analyze(T, root) {
  root.updateWorldMatrix(true, true);
  const bounds = new T.Box3(), moved = new T.Box3();
  const point = new T.Vector3();
  const materials = new Set(), bones = new Set(), original = new Map();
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
      if (node.skeleton) for (const bone of node.skeleton.bones) bones.add(bone);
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
  return {bounds, materials, original, meshes, slots, base, rendered, instances, bones: bones.size, missingUV};
}
