import {t as $t, attr as $attr, live as $live, numberFormat as $numberFormat,
  MessageError as $MessageError, errorText, joined} from './i18n.js';
import {three, moduleAt, readModel, analyze, loadedResourcePaths, modelResourcePath} from './model-assets.js';
import {cameraViews, hdrDefaults, mountViewerControls} from './viewer-controls.js';

const number = $numberFormat({maximumFractionDigits: 2});
const integer = $numberFormat();

export function release(root) {
  const geometries = new Set(), materials = new Set(), textures = new Set(), skeletons = new Set(), bitmaps = new Set();
  root.traverse(node => {
    if (node.geometry) geometries.add(node.geometry);
    if (node.isInstancedMesh) node.dispose();
    if (node.skeleton) skeletons.add(node.skeleton);
    if (node.material) for (const material of [node.material].flat()) materials.add(material);
  });
  for (const material of materials) {
    for (const value of Object.values(material)) if (value?.isTexture) textures.add(value);
    material.dispose();
  }
  for (const texture of textures) {
    if (typeof ImageBitmap !== 'undefined' && texture.source.data instanceof ImageBitmap) bitmaps.add(texture.source.data);
    texture.dispose();
  }
  for (const bitmap of bitmaps) bitmap.close();
  for (const geometry of geometries) geometry.dispose();
  for (const skeleton of skeletons) skeleton.dispose();
}

export async function createViewer(fileURL) {
  let T, OrbitControls;
  try { [T, {OrbitControls}] = await Promise.all([three(), moduleAt('controls/OrbitControls')]); }
  catch { throw new $MessageError($t('could_not_load_the_3d_module_check')); }
  const canvas = document.createElement('canvas'); canvas.tabIndex = 0;
  $attr(canvas, 'aria-label', $t('3d_preview_1_7_camera_views_w'));
  const context = canvas.getContext('webgl2', {antialias: false, alpha: true, preserveDrawingBuffer: false});
  if (!context) throw new $MessageError($t('webgl_2_is_unavailable_check_your_browsers'));
  const renderer = new T.WebGLRenderer({canvas, context});
  renderer.shadowMap.type = T.PCFShadowMap;
  const scene = new T.Scene(), camera = new T.PerspectiveCamera(37, 1, .01, 100);
  const flightKeys = new Set(), move = new T.Vector3();
  const lookOffset = new T.Vector3(), lookAngles = new T.Spherical();
  // Three r170 calls these rotation hooks for mouse and touch. Re-aim its existing target
  // rather than changing the gesture, so an ongoing drag can switch pivots without a jump.
  class FlightOrbitControls extends OrbitControls {
    lookInPlace(yaw, pitch) {
      const position = this.object.position;
      lookAngles.setFromVector3(lookOffset.copy(position).sub(this.target));
      lookAngles.theta -= yaw;
      const polar = lookAngles.phi, poleMargin = .01;
      // Axis views can start closer to a pole. Allow motion away from it without snapping.
      lookAngles.phi = T.MathUtils.clamp(polar - pitch, Math.min(polar, poleMargin), Math.max(polar, Math.PI - poleMargin));
      this.target.copy(position).sub(lookOffset.setFromSpherical(lookAngles));
    }
    _rotateLeft(angle) {
      if (flightKeys.size && this.object.isPerspectiveCamera && !this.autoRotate) this.lookInPlace(angle, 0);
      else super._rotateLeft(angle);
    }
    _rotateUp(angle) {
      if (flightKeys.size && this.object.isPerspectiveCamera) this.lookInPlace(0, angle);
      else super._rotateUp(angle);
    }
  }
  const orbit = new FlightOrbitControls(camera, canvas); orbit.autoRotateSpeed = .65;
  const key = new T.DirectionalLight(0xffefd9, 2.2), rim = new T.DirectionalLight(0xa8caff, .7);
  const hemi = new T.HemisphereLight(0xe4edff, 0x69627a, 1.5);
  key.position.set(4, 5, 3); rim.position.set(-3, 2, -4);
  key.shadow.mapSize.set(1024, 1024); key.shadow.normalBias = .014;
  scene.add(hemi, key, rim);
  const grid = new T.GridHelper(1, 36, 0x565b76, 0x343747);
  const floor = new T.Mesh(new T.PlaneGeometry(1, 1), new T.MeshStandardMaterial({color: 0x363942, roughness: 1}));
  floor.rotation.x = -Math.PI / 2; floor.receiveShadow = true;
  const model = new T.Group(), person = new T.Group(), modelBox = new T.Box3();
  const boxHelper = new T.Box3Helper(modelBox, 0xffc75a);
  grid.position.y = -.003; floor.position.y = -.006;
  scene.add(model, person, floor, grid, boxHelper);
  const helpers = {grid, floor, bounds: boxHelper, human: person};
  const figureMaterial = new T.MeshStandardMaterial({color: 0xabafff, roughness: .88});
  function figurePart(geometry, x, y) {
    const mesh = new T.Mesh(geometry, figureMaterial); mesh.position.set(x, y, 0); person.add(mesh);
  }
  figurePart(new T.SphereGeometry(.11, 12, 8), 0, 1.69);
  figurePart(new T.BoxGeometry(.36, .58, .21), 0, 1.17);
  for (const side of [-1, 1]) {
    figurePart(new T.BoxGeometry(.15, .88, .16), side * .105, .44);
    figurePart(new T.BoxGeometry(.10, .58, .13), side * .235, 1.08);
  }

  let frame = 0, lastFrame = 0, host, controls, file, loading, hdrRequest, hdrTarget, hdrSource, hdrOn, hdrHemispheres, pmrem;
  let stats, size, meterScale, extent, root, clips, mixer, clip, playing = false, seeking = false, onplaying;
  let flightFast = false, effect = null;
  let quality, light, background, view, unit, overlays, brightness, blur, intensity, rotation, sky;
  let checker, diagnostics = new Set();
  // The UV view beside the model: the set it shows, which the checker on the model follows.
  let uvPane = null, uvRequest = 0, uvChannel = 0, pick = 0, pickCost = 0, notifyUser;
  const raycaster = new T.Raycaster(), pointer = new T.Vector2(), hitUv = new T.Vector2();
  const uvAttribute = () => uvChannel ? `uv${uvChannel}` : 'uv';
  function checkerTexture() {
    const pixels = new Uint8Array(8 * 8 * 4);
    for (let i = 0; i < 64; i++) {
      pixels[i * 4] = pixels[i * 4 + 1] = pixels[i * 4 + 2] = (i % 8 + Math.floor(i / 8)) % 2 ? 232 : 52;
      pixels[i * 4 + 3] = 255;
    }
    const texture = new T.DataTexture(pixels, 8, 8); texture.magFilter = texture.minFilter = T.NearestFilter;
    texture.wrapS = texture.wrapT = T.RepeatWrapping; texture.needsUpdate = true;
    return texture;
  }
  const wireLines = [], wireGeometries = new Map(), deformingLines = [];
  let wireBase, wireEdges, wirePoseDirty, wireTris, xRay, rig, rigPoseDirty;
  const posedPoint = new T.Vector3();
  function createRig() {
    const nodes = stats.jointNodes, ids = new Map(nodes.map((node, i) => [node, i]));
    const edges = [];
    for (let i = 0; i < nodes.length; i++) {
      const parent = ids.get(nodes[i].parent);
      if (parent !== undefined) edges.push(parent, i);
    }
    const group = new T.Group(), geometry = new T.BufferGeometry();
    const position = new T.BufferAttribute(new Float32Array(nodes.length * 3), 3).setUsage(T.DynamicDrawUsage);
    geometry.setAttribute('position', position); geometry.setIndex(edges);
    const style = {transparent: true, depthTest: stats.skeletonOnly, depthWrite: false, toneMapped: false};
    const sticks = new T.LineSegments(geometry, new T.LineBasicMaterial({color: 0x6ee7ff, ...style}));
    const markers = new T.InstancedMesh(new T.SphereGeometry(Math.max(size.x, size.y, size.z) * .006, 8, 6),
      new T.MeshBasicMaterial({color: 0xffd166, ...style}), nodes.length);
    markers.instanceMatrix.setUsage(T.DynamicDrawUsage);
    sticks.frustumCulled = markers.frustumCulled = false;
    sticks.renderOrder = 3; markers.renderOrder = 4;
    group.add(sticks, markers); model.add(group);
    const inverse = new T.Matrix4(), matrix = new T.Matrix4();
    return {group, update() {
      inverse.copy(model.matrixWorld).invert();
      for (let i = 0; i < nodes.length; i++) {
        posedPoint.setFromMatrixPosition(nodes[i].matrixWorld).applyMatrix4(inverse);
        position.setXYZ(i, posedPoint.x, posedPoint.y, posedPoint.z);
        markers.setMatrixAt(i, matrix.setPosition(posedPoint));
      }
      position.needsUpdate = markers.instanceMatrix.needsUpdate = true;
    }};
  }
  function setSkeleton(on) {
    if (on) { rig ??= createRig(); rigPoseDirty = true; }
    if (rig) rig.group.visible = on;
    paint();
  }
  function render() {
    const updateRig = rigPoseDirty && rig?.group.visible;
    const updateWire = wirePoseDirty && deformingLines.length;
    if (updateRig || updateWire) model.updateMatrixWorld(true);
    if (updateRig) { rig.update(); rigPoseDirty = false; }
    if (updateWire) {
      for (const {mesh, position, indices} of deformingLines) {
        for (let i = 0; i < indices.length; i++) {
          mesh.getVertexPosition(indices[i], posedPoint);
          position.setXYZ(i, posedPoint.x, posedPoint.y, posedPoint.z);
        }
        position.needsUpdate = true;
      }
      wirePoseDirty = false;
    }
    if (effect) drawEffect(); else renderer.render(scene, camera);
  }
  // The stage first, then the particles on a layer of their own (effect-player.js).
  function drawEffect() {
    effect.object.visible = false;
    renderer.render(scene, camera);
    effect.object.visible = true;
    effect.prepare(clip.time, camera);
    effect.render(renderer, camera, quality === 'detail' ? 4 : 0, [floor, person].filter(node => node.visible));
    controls?.effectFrame(effect.frame + 1, effect.frames, effect.count);
  }
  async function setReference(on) {
    const shown = effect;
    if (!shown || shown.showReference === on) return;
    if (on) {
      await shown.loadReference();
      if (effect !== shown) return;
      turntable(false);
      model.updateWorldMatrix(true, false);
      orbit.target.fromArray(shown.camera.target).applyMatrix4(model.matrixWorld);
      camera.position.fromArray(shown.camera.position).applyMatrix4(model.matrixWorld);
      orbit.update();
    }
    shown.showReference = on; controls?.reference(on); paint();
  }
  function dpr() { return Math.min(devicePixelRatio, quality === 'detail' ? 1.75 : 1); }
  function fly(dt) {
    move.set(+flightKeys.has('KeyD') - flightKeys.has('KeyA'), 0,
      +flightKeys.has('KeyS') - flightKeys.has('KeyW')).applyQuaternion(camera.quaternion);
    move.addScaledVector(camera.up, +flightKeys.has('KeyE') - flightKeys.has('KeyQ'));
    move.clampLength(0, 1).multiplyScalar(dt * extent.radius * (flightFast ? 3.6 : 1.2));
    camera.position.add(move); orbit.target.add(move); orbit.update(dt);
  }
  function listenForFlight(signal) {
    const opts = {signal}, clear = () => { flightKeys.clear(); flightFast = false; };
    const keys = new Set(['KeyW', 'KeyA', 'KeyS', 'KeyD', 'KeyQ', 'KeyE']);
    function eligible(target) {
      if (target.closest?.('input,textarea,select,[contenteditable],[role=menu]')) return false;
      const modal = document.querySelector('dialog[open]');
      return (!modal || modal.contains(canvas)) &&
        (canvas === document.activeElement || canvas.matches(':hover'));
    }
    window.addEventListener('keydown', event => {
      if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing || !eligible(event.target)) { clear(); return; }
      flightFast = event.shiftKey;
      if (!keys.has(event.code)) return;
      event.preventDefault();
      if (!flightKeys.has(event.code) && event.repeat) return;
      flightKeys.add(event.code);
      turntable(false); paint();
    }, {signal, capture: true});
    window.addEventListener('keyup', event => { flightFast = event.shiftKey; flightKeys.delete(event.code); }, opts);
    document.addEventListener('focusin', event => { if (!eligible(event.target)) clear(); }, opts);
    window.addEventListener('blur', clear, opts);
    canvas.addEventListener('pointerleave', clear, opts);
    canvas.addEventListener('blur', clear, opts);
  }
  function paint() {
    if (!host || frame || document.hidden || !host.getClientRects().length || !host.clientWidth || !host.clientHeight) return;
    frame = requestAnimationFrame(now => {
      frame = 0;
      if (!host || document.hidden || !host.clientHeight) return;
      const dt = lastFrame ? Math.min(.05, (now - lastFrame) / 1000) : 0;
      lastFrame = now;
      if (flightKeys.size) fly(dt);
      else if (orbit.autoRotate) orbit.update(dt);
      if (playing) { mixer.update(dt); wirePoseDirty = rigPoseDirty = true; controls.clipTime(clip.time, clip.getClip().duration); }
      render();
      if (playing || orbit.autoRotate || flightKeys.size) paint(); else lastFrame = 0;
    });
  }
  function resize() {
    if (!host?.clientWidth || !host.clientHeight) return;
    renderer.setPixelRatio(dpr()); renderer.setSize(host.clientWidth, host.clientHeight, false);
    camera.aspect = host.clientWidth / host.clientHeight; camera.updateProjectionMatrix();
    // A resized canvas is blank until drawn; drawing now keeps it steady while the UV panel slides.
    render();
  }
  const observer = new ResizeObserver(resize);
  const intersection = new IntersectionObserver(entries => {
    if (!entries.at(-1).isIntersecting) { flightKeys.clear(); turntable(false); }
  });
  function visibility() {
    if (document.hidden) { flightKeys.clear(); turntable(false); lastFrame = 0; } else paint();
  }
  document.addEventListener('visibilitychange', visibility);
  orbit.addEventListener('change', () => {
    // The engine pictures exist for one camera only; moving goes back to the redraw.
    setReference(false);
    uvPane?.mark(null);
    controls?.bearing(camera.quaternion);
    paint();
  });
  orbit.addEventListener('start', () => turntable(false));
  canvas.addEventListener('pointerdown', () => canvas.focus({preventScroll: true}));

  function turntable(value) {
    const next = Boolean(value && stats);
    if (orbit.autoRotate === next) return;
    orbit.autoRotate = next; controls?.turntable(next); lastFrame = 0; paint();
  }
  function clearWire() {
    for (const line of wireLines) line.removeFromParent();
    for (const geometry of wireGeometries.values()) geometry.dispose();
    for (const {geometry} of deformingLines) geometry.dispose();
    wireLines.length = deformingLines.length = 0; wireGeometries.clear();
    wireBase?.dispose(); wireEdges?.dispose(); wireBase = wireEdges = null;
  }
  function tuneWire() {
    if (wireBase) wireBase.visible = !xRay;
    if (wireEdges) {
      wireEdges.depthTest = !xRay;
      wireEdges.opacity = xRay ? .64 : 1;
    }
  }
  function wireGeometry(source) {
    if (!wireGeometries.has(source)) wireGeometries.set(source,
      wireTris ? new T.WireframeGeometry(source) : new T.EdgesGeometry(source, 1));
    return wireGeometries.get(source);
  }
  function deformingWire(mesh, edges) {
    // Three's topology helpers emit positions only; keep one posed position per used source vertex.
    const source = mesh.geometry.attributes.position;
    const key = (attr, i) => `${Math.fround(attr.getX(i))}/${Math.fround(attr.getY(i))}/${Math.fround(attr.getZ(i))}`;
    const vertices = new Map(), used = new Map(), indices = [], edgeIndices = [];
    for (let i = 0; i < source.count; i++) vertices.set(key(source, i), i);
    for (let i = 0; i < edges.count; i++) {
      const vertex = vertices.get(key(edges, i));
      if (!used.has(vertex)) { used.set(vertex, indices.length); indices.push(vertex); }
      edgeIndices.push(used.get(vertex));
    }
    const geometry = new T.BufferGeometry();
    const position = new T.BufferAttribute(new Float32Array(3 * indices.length), 3).setUsage(T.DynamicDrawUsage);
    geometry.setIndex(edgeIndices); geometry.setAttribute('position', position);
    deformingLines.push({mesh, geometry, position, indices});
    return geometry;
  }
  function addWire(mesh) {
    const base = wireGeometry(mesh.geometry);
    const deforms = !mesh.isInstancedMesh && (mesh.isSkinnedMesh || mesh.morphTargetInfluences?.length);
    const geometry = deforms ? deformingWire(mesh, base.attributes.position) : base;
    const attach = () => {
      const line = new T.LineSegments(geometry, wireEdges);
      line.renderOrder = 2; line.frustumCulled = !deforms;
      mesh.add(line); wireLines.push(line); return line;
    };
    if (mesh.isInstancedMesh) {
      for (let i = 0; i < mesh.count; i++) {
        const line = attach(); line.matrixAutoUpdate = false; mesh.getMatrixAt(i, line.matrix);
      }
    } else attach();
  }
  function costume(next) {
    clearWire();
    for (const material of diagnostics) material.dispose();
    diagnostics.clear(); checker?.dispose(); checker = null;
    if (!stats?.meshes) { controls?.diagnostic(''); paint(); return; }
    const cache = new Map();
    if (next === 'Wireframe') {
      wireBase = new T.MeshBasicMaterial({colorWrite: false, side: T.DoubleSide,
        polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1});
      // The depth-only mesh hides occluded edges when X-Ray is off.
      wireEdges = new T.LineBasicMaterial({color: 0xb8c4ff, transparent: true, depthWrite: false, toneMapped: false});
      tuneWire(); wirePoseDirty = true;
    }
    if (next === 'UV Checker') { checker = checkerTexture(); checker.channel = uvChannel; }
    let missing = 0;
    for (const [mesh, original] of stats.original) {
      if (next === 'Lit') { mesh.material = original; continue; }
      if (next === 'Wireframe') {
        mesh.material = Array.isArray(original) ? original.map(material => material?.visible ? wireBase : null) : wireBase;
        addWire(mesh);
        continue;
      }
      const uv = Boolean(mesh.geometry.attributes[uvAttribute()]);
      if (!uv) missing++;
      const replacement = material => {
        const key = `${material.id}/${uv}`;
        if (cache.has(key)) return cache.get(key);
        const params = {side: material.side, visible: material.visible};
        const copy = next === 'Normals' ? new T.MeshNormalMaterial(params) : new T.MeshBasicMaterial({
          ...params, toneMapped: false,
          ...(next === 'Unlit' ? {
            map: material.map ?? null, color: material.color ?? 0xffffff, transparent: material.transparent,
            alphaMap: material.alphaMap ?? null, opacity: material.opacity, alphaTest: material.alphaTest,
            vertexColors: material.vertexColors, depthWrite: material.depthWrite,
          } : uv ? {map: checker} : {color: 0xd18340}),
        });
        cache.set(key, copy); diagnostics.add(copy); return copy;
      };
      mesh.material = Array.isArray(original) ? original.map(replacement) : replacement(original);
    }
    controls.diagnostic(next === 'UV Checker' && missing ? $t('missing_uvs_meshes_orange', {p1: missing}) :
      next === 'Normals' ? $t('surface_normal_direction_relative_to_the_view') : '');
    paint();
  }
  async function showUv(on) {
    const request = ++uvRequest;
    if (!on) {
      const pane = uvPane;
      if (pane && await pane.hide() && uvPane === pane) uvPane = null;
      return;
    }
    if (uvPane) { uvPane.show(); return; }
    // Loaded on first use: only this mode needs it.
    const {mountUvView} = await import('./uv-view.js');
    if (request !== uvRequest) return;
    uvPane = mountUvView(T, host.parentElement, {
      meshes: [...stats.original], vDown: ['.glb', '.gltf'].includes(file.preview_ext || file.ext), channel: uvChannel,
      setChannel(channel) { uvChannel = channel; costume(view); }, checker: checkerTexture,
    });
    uvPane.show();
  }
  function closeUv() {
    uvRequest++; clearTimeout(pick); pick = 0;
    uvPane?.dispose(); uvPane = null; uvChannel = 0;
  }
  // Marks the UV position under the pointer. One cast at a time, spaced by what the last one cost.
  function castUv() {
    pick = 0;
    if (!uvPane) return;
    const started = performance.now();
    raycaster.setFromCamera(pointer, camera);
    const hit = raycaster.intersectObjects([...stats.original.keys()], false)
      .find(({object, face}) => [object.material].flat()[face.materialIndex]?.visible);
    const uv = hit?.object.geometry.attributes[uvAttribute()];
    if (uv) {
      const {a, b, c, materialIndex} = hit.face;
      uvPane.mark(T.Triangle.getInterpolatedAttribute(uv, a, b, c, hit.barycoord, hitUv),
        [stats.original.get(hit.object)].flat()[materialIndex]);
    } else uvPane.mark(null);
    pickCost = performance.now() - started;
  }
  function stopCast() { clearTimeout(pick); pick = 0; uvPane?.mark(null); }
  canvas.addEventListener('pointermove', event => {
    if (!uvPane) return;
    if (event.buttons) { stopCast(); return; }
    pointer.set(event.offsetX / canvas.clientWidth * 2 - 1, 1 - event.offsetY / canvas.clientHeight * 2);
    pick ||= setTimeout(castUv, Math.max(16, pickCost * 3));
  });
  canvas.addEventListener('pointerleave', stopCast);
  function sampleHemispheres(pixels, width, height, type) {
    // Phong and Lambert do not sample scene.environment. Use the HDR's mean radiance above and below.
    const colors = [new T.Color(0), new T.Color(0)], weights = [0, 0];
    const linear = type === T.HalfFloatType ? T.DataUtils.fromHalfFloat : value => value;
    for (let y = 0; y < 16; y++) {
      const theta = Math.PI * (y + .5) / 16, h = y < 8 ? 0 : 1;
      const weight = Math.sin(theta) * Math.abs(Math.cos(theta));
      const row = width * Math.floor((y + .5) * height / 16);
      const color = colors[h];
      for (let x = 0; x < 32; x++) {
        const index = 4 * (row + Math.floor((x + .5) * width / 32));
        color.r += weight * linear(pixels[index]);
        color.g += weight * linear(pixels[index + 1]);
        color.b += weight * linear(pixels[index + 2]);
      }
      weights[h] += 32 * weight;
    }
    return colors.map((color, h) => color.multiplyScalar(1 / weights[h]));
  }
  function refreshLighting() {
    const env = hdrOn ? hdrTarget?.texture : null;
    const preset = env ? 'environment' : light;
    const powers = {studio: [1.5, 2.2, .7], bright: [2.65, 2.35, 1.05], silhouette: [.06, 0, 4.3], environment: [.14, 0, 0]};
    [hemi.intensity, key.intensity, rim.intensity] = powers[preset];
    const palette = {
      none: [0xe4edff, 0x69627a, 0xffefd9, 0xa8caff],
      day: [0xc3e4ff, 0xd2c5ac, 0xfff3da, 0xc9e5ff],
      sunset: [0xc2a5e7, 0x75435b, 0xffae64, 0xac87ff],
      night: [0x92acff, 0x465297, 0xa5baff, 0x95aaff],
    }[sky];
    hemi.color.setHex(palette[0]); hemi.groundColor.setHex(palette[1]); key.color.setHex(palette[2]); rim.color.setHex(palette[3]);
    if (env && hdrHemispheres) {
      hemi.color.copy(hdrHemispheres[0]); hemi.groundColor.copy(hdrHemispheres[1]);
      hemi.intensity = Math.PI * intensity;
    } else if (sky === 'night' && !env) {
      hemi.intensity *= .62; key.intensity *= .56;
    }
    const shadows = quality === 'detail' && key.intensity > 0;
    renderer.shadowMap.enabled = shadows; key.castShadow = shadows;
    if (!shadows && key.shadow.map) { key.shadow.map.dispose(); key.shadow.map = null; }
    renderer.toneMapping = env ? T.NeutralToneMapping : T.NoToneMapping;
    scene.environment = env ?? null;
    const checkerboard = !env && background === 'checker';
    if (env || checkerboard) scene.background = env ?? null;
    else {
      const color = ({bright: '#c8c9cc', dark: '#101116'})[background] ??
        ({day: '#29343d', sunset: '#332232', night: '#111729'})[sky] ??
        getComputedStyle(document.documentElement).getPropertyValue('--stage-bg').trim();
      scene.background = new T.Color(color);
    }
    host?.classList.toggle('checker', checkerboard);
    scene.environmentIntensity = intensity;
    scene.environmentRotation.y = scene.backgroundRotation.y = rotation;
    scene.backgroundIntensity = brightness; scene.backgroundBlurriness = blur;
    controls?.environment(Boolean(env));
    paint();
  }
  async function setHDR(on, item) {
    hdrOn = on;
    if (!on) { controls.hdrStatus(''); refreshLighting(); return; }
    const path = item ? fileURL(item.path, item.version) : '/daylight-interior.hdr';
    if (hdrSource === path && (hdrTarget || hdrRequest)) {
      if (hdrRequest) controls.hdrStatus($t('loading_hdr_environment'));
      refreshLighting(); return;
    }
    hdrRequest?.abort(); hdrRequest = new AbortController();
    const {signal} = hdrRequest;
    hdrSource = path;
    hdrTarget?.dispose(); hdrTarget = null; refreshLighting();
    const ui = controls;
    let source;
    try {
      if (item?.size > 24 * 1024 ** 2) throw new $MessageError($t('24_mib_limit'));
      ui.hdrStatus($t('loading_hdr_environment'));
      const [{RGBELoader}, response] = await Promise.all([
        moduleAt('loaders/RGBELoader'), fetch(path, {signal}),
      ]);
      if (!response.ok) throw new $MessageError($t('could_not_load_file', {p1: response.status}));
      if (Number(response.headers.get('Content-Length')) > 24 * 1024 ** 2) throw new $MessageError($t('24_mib_limit'));
      const bytes = await response.arrayBuffer();
      if (signal.aborted) return;
      const resolution = /(?:^|\n)[ \t]*-Y\s+(\d+)\s+\+X\s+(\d+)/.exec(new TextDecoder().decode(bytes.slice(0, 8192)));
      if (!resolution || +resolution[1] * +resolution[2] > 8_388_608 || Math.min(+resolution[1], +resolution[2]) < 4) {
        throw new $MessageError($t('unsupported_resolution_or_radiance_header'));
      }
      const image = new RGBELoader().parse(bytes);
      if (!image?.data) throw new $MessageError($t('could_not_decode_radiance_rgbe'));
      const width = Math.min(512, image.width), height = Math.min(256, image.height);
      let pixels = image.data;
      if (width !== image.width || height !== image.height) {
        pixels = new image.data.constructor(width * height * 4);
        for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) {
          const from = 4 * (Math.floor(y * image.height / height) * image.width + Math.floor(x * image.width / width));
          const to = 4 * (y * width + x);
          for (let c = 0; c < 4; c++) pixels[to + c] = image.data[from + c];
        }
      }
      source = new T.DataTexture(pixels, width, height, T.RGBAFormat, image.type);
      source.colorSpace = T.LinearSRGBColorSpace; source.mapping = T.EquirectangularReflectionMapping;
      source.flipY = true; source.magFilter = source.minFilter = T.LinearFilter; source.needsUpdate = true;
      pmrem ??= new T.PMREMGenerator(renderer);
      hdrTarget = pmrem.fromEquirectangular(source);
      if (['.fbx', '.obj'].includes(file.preview_ext || file.ext)) {
        hdrHemispheres = sampleHemispheres(pixels, width, height, image.type);
      }
      ui.hdrStatus(''); refreshLighting();
    } catch (error) {
      if (!signal.aborted && hdrOn) ui.hdrStatus($t('keeping_the_current_background_and_lighting', {p1: item?.name ?? $t('default_indoor_hdr'), p2: errorText(error)}));
    } finally {
      source?.dispose();
      if (!signal.aborted) hdrRequest = null;
    }
  }
  function knownScale() { return unit === 'cm' ? .01 : unit === 'm' ? 1 : meterScale; }
  function frameDistance(target = extent.center) {
    const v = T.MathUtils.degToRad(camera.fov / 2);
    const angle = Math.min(v, Math.atan(Math.tan(v) * camera.aspect));
    return Math.max(.03, (extent.radius + target.distanceTo(extent.center)) / Math.sin(angle) * 1.16);
  }
  const direction = new T.Vector3();
  function pointCamera(index, reset = false) {
    if (!extent) return;
    turntable(false);
    const distance = reset ? 0 : camera.position.distanceTo(orbit.target);
    if (reset) orbit.target.copy(extent.center);
    direction.fromArray(cameraViews[index][1]).normalize();
    camera.position.copy(orbit.target).addScaledVector(direction, Math.max(distance, frameDistance(orbit.target)));
    orbit.update(); paint();
    // The orbit reports nothing when the same model opens again on the same camera, and its axes are new.
    controls.bearing(camera.quaternion);
  }
  function fit() {
    if (!extent) return;
    turntable(false);
    direction.copy(camera.position).sub(orbit.target).normalize(); orbit.target.copy(extent.center);
    camera.position.copy(orbit.target).addScaledVector(direction, frameDistance()); orbit.update(); paint();
  }
  function layout(reframe = false) {
    if (!stats) return;
    const {bounds} = stats, center = bounds.getCenter(new T.Vector3());
    const scale = knownScale(), human = overlays.human && scale !== null;
    const factor = 1 / Math.max(size.x, size.y, size.z, human ? 1.8 / scale : 0, 1e-9);
    model.scale.setScalar(factor);
    model.position.set(-center.x * factor, -bounds.min.y * factor, -center.z * factor);
    model.updateMatrix(); modelBox.copy(bounds).applyMatrix4(model.matrix);
    const content = modelBox.clone();
    if (human) {
      const ratio = factor / scale;
      person.scale.setScalar(ratio); person.position.set(modelBox.max.x + .22 * ratio + .12, 0, 0);
      content.expandByObject(person);
    }
    extent = content.getBoundingSphere(new T.Sphere());
    const units = scale ? factor / scale : factor * Math.max(size.x, size.y, size.z, 1e-9);
    const wanted = Math.max(2.7, 6 * extent.radius) / (36 * units);
    const cell = 10 ** Math.round(Math.log10(wanted));
    grid.scale.setScalar(36 * cell * units); floor.scale.setScalar(grid.scale.x);
    controls.gridSize(scale ? $live(() => `${number.format(cell)} m`) : $t('file_units', {p1: cell}));
    const halfShadow = Math.max(1.5, extent.radius * 1.6);
    Object.assign(key.shadow.camera, {left: -halfShadow, right: halfShadow, bottom: -halfShadow, top: halfShadow, far: 16 + halfShadow});
    key.shadow.camera.updateProjectionMatrix();
    orbit.minDistance = Math.max(.015, extent.radius / 24); orbit.maxDistance = Math.max(20, frameDistance() * 10);
    camera.near = Math.max(.0001, frameDistance() / 500); camera.far = orbit.maxDistance * 3; camera.updateProjectionMatrix();
    for (const [name, helper] of Object.entries(helpers)) helper.visible = name === 'human' ? human : overlays[name];
    const values = v => joined(v.map(number.format), ' × ');
    const measured = scale === null ? '' : values(size.toArray().map(n => n * scale * 100));
    controls.measure($t('rest_pose_box3_xyz_file_units', {
      p1: file.dimensions ? $t('catalog_xyz_cm', {p1: values(file.dimensions.cm)}) : '',
      p2: values(size.toArray()),
      p3: scale === null ? $t('real_world_units_unknown') : $live(() => ` (${measured} cm)`),
    }),
      file.dimensions?.source ?? '', scale !== null);
    if (reframe) fit(); else paint();
  }
  function playback(next) {
    if (!clip) return;
    if (next && clip.time >= clip.getClip().duration) { clip.reset().play(); }
    playing = next; clip.paused = !next; lastFrame = 0;
    controls.playing(next); onplaying(next); paint();
  }
  // The clip these words name: the longest name that fits, with or without its armature's prefix.
  function clipNamed(words) {
    const text = words.toLocaleLowerCase();
    let found = -1, length = 0;
    for (const [index, {name}] of clips.entries()) for (const part of [name, name.split('|').at(-1)]) {
      if (part.length > length && text.includes(part.toLocaleLowerCase())) { found = index; length = part.length; }
    }
    return found;
  }
  function seek(time) {
    if (!clip) return;
    clip.enabled = true; clip.time = time; mixer.update(0); wirePoseDirty = rigPoseDirty = true;
    controls.clipTime(clip.time, clip.getClip().duration); paint();
  }
  function loop(on) {
    if (!clip) return;
    clip.setLoop(on ? T.LoopRepeat : T.LoopOnce, on ? Infinity : 0);
    clip.clampWhenFinished = !on;
  }
  function clipSelect(index, options) {
    if (clip) { const old = clip.getClip(); clip.stop(); mixer.uncacheAction(old, root); }
    clip = mixer.clipAction(clips[index], root).reset().play();
    clip.setEffectiveTimeScale(options.speed); loop(options.loop); playback(false); seek(0);
  }
  function png({scale, crop, includeBackground, includeHelpers}) {
    if (!stats || !host?.clientWidth || !host.clientHeight) throw new $MessageError($t('there_is_no_model_to_capture'));
    const fullW = Math.round(host.clientWidth * scale), fullH = Math.round(host.clientHeight * scale);
    if (fullW > 4096 || fullH > 4096 || fullW * fullH > 8_300_000) throw new $MessageError($t('capture_limit_4_096_px_per_side'));
    const ratio = crop === 'square' ? 1 : crop === 'wide' ? 16 / 9 : fullW / fullH;
    const w = Math.min(fullW, Math.round(fullH * ratio)), h = Math.min(fullH, Math.round(fullW / ratio));
    const output = document.createElement('canvas'); output.width = w; output.height = h;
    const current = scene.background, visibility = Object.values(helpers).map(node => node.visible);
    try {
      if (!includeBackground) scene.background = null;
      if (!includeHelpers) for (const node of Object.values(helpers)) node.visible = false;
      renderer.setPixelRatio(1); renderer.setSize(fullW, fullH, false); render();
      output.getContext('2d').drawImage(canvas, Math.floor((fullW - w) / 2), Math.floor((fullH - h) / 2), w, h, 0, 0, w, h);
    } finally {
      scene.background = current;
      Object.values(helpers).forEach((node, i) => { node.visible = visibility[i]; });
      resize();
    }
    return new Promise((resolve, reject) => output.toBlob(blob => {
      output.width = output.height = 0;
      if (blob) resolve(blob); else reject(new $MessageError($t('could_not_encode_png')));
    }, 'image/png'));
  }
  async function loadEffect(toolbar, asset, signal, options) {
    const player = await import('./effect-player.js');
    const loaded = await player.loadEffect(T, fileURL(file.path, file.version), signal);
    if (signal.aborted) { loaded.dispose(); return; }
    effect = loaded; root = loaded.object;
    size = loaded.bounds.getSize(new T.Vector3()); meterScale = 1;
    // Playback runs through the model transport, so an effect is one clip that moves no bones.
    clips = [new T.AnimationClip(loaded.recording.name, loaded.duration, [])];
    stats = {bounds: loaded.bounds, original: new Map(), materials: new Set(), meshes: 0, bones: 0, jointNodes: [], skeletonOnly: false};
    camera.fov = loaded.camera?.fov ?? 37;
    model.add(root); listenForFlight(signal);
    mixer = new T.AnimationMixer(root);
    mixer.addEventListener('finished', () => { playing = false; controls.playing(false); onplaying(false); });
    controls = mountViewerControls(toolbar, viewer, file, asset, {...options, clips, T, effect, canToggleSkeleton: false});
    clipSelect(0, {speed: 1, loop: true});
    layout(); pointCamera(6, true); playback(true);
  }
  function close() {
    camera.fov = 37;
    loading?.abort(); flightKeys.clear(); flightFast = false;
    hdrRequest?.abort(); hdrRequest = hdrSource = null; hdrOn = false;
    turntable(false); observer.disconnect(); intersection.disconnect();
    if (frame) cancelAnimationFrame(frame);
    frame = lastFrame = 0; playing = seeking = false;
    if (mixer) { mixer.stopAllAction(); mixer.uncacheRoot(root); }
    mixer = clip = root = clips = null;
    closeUv(); costume('Lit'); effect?.dispose(); effect = null; hdrTarget?.dispose(); hdrTarget = hdrHemispheres = null; scene.environment = scene.background = null;
    if (key.shadow.map) { key.shadow.map.dispose(); key.shadow.map = null; }
    if (model.children.length) { release(model); model.clear(); renderer.renderLists.dispose(); }
    rig = null; rigPoseDirty = false;
    for (const node of Object.values(helpers)) node.visible = false;
    host?.classList.remove('checker'); canvas.remove();
    host = controls = file = stats = size = extent = null;
  }
  const viewer = {
    close, fit, pointCamera, turntable, png, refreshLighting,
    reset: () => pointCamera(6, true),
    view(place) {
      if (place) { camera.position.fromArray(place.position); orbit.target.fromArray(place.target); orbit.update(); paint(); }
      return {position: camera.position.toArray(), target: orbit.target.toArray()};
    },
    toggleClip: () => playback(!playing), hasClip: () => Boolean(clip),
    // Plays from the start: the clip `words` name, else the one that is chosen.
    play(words = '') {
      if (!clip) return;
      const index = clipNamed(words);
      if (index >= 0) controls.pickClip(index);
      seek(0); playback(true);
    },
    pause() { if (playing) playback(false); },
    setQuality(value) { quality = value; refreshLighting(); resize(); },
    setLight(value) { light = value; refreshLighting(); }, setBackground(value) { background = value; refreshLighting(); },
    setSky(value) { sky = value; refreshLighting(); },
    setHDR, setHDRSettings(values) { ({brightness, blur, intensity, rotation} = values); refreshLighting(); },
    setMode(value) {
      view = value; costume(value);
      showUv(value === 'UV Checker').catch(() => notifyUser($t('operation_failed'), true));
    },
    setWireTopology(value) { if (wireTris !== value) { wireTris = value; if (wireEdges) costume(view); } },
    setWireXRay(value) { xRay = value; tuneWire(); paint(); },
    setSkeleton, setReference,
    setEmitter(index, on) { effect.setEmitter(index, on); paint(); },
    moment: () => effect && {frame: effect.frame + 1, seconds: clip.time},
    setOverlay(key, on) { overlays[key] = on; layout(key === 'human' && on); },
    setUnit(value) { unit = value; layout(overlays.human); },
    clipSelect, clipLoop: loop, clipSpeed: rate => clip?.setEffectiveTimeScale(rate), seek,
    beginSeek() { seeking = playing; if (playing) playback(false); },
    endSeek() { if (seeking) { seeking = false; if (clip.loop === T.LoopRepeat || clip.time < clip.getClip().duration) playback(true); } },
    async load(container, toolbar, selected, asset, {overlay, expand, notify, bind, warning, ready, onplaying: report}) {
      close(); onplaying = report; loading = new AbortController(); const {signal} = loading;
      host = container; file = selected; notifyUser = notify; host.replaceChildren(canvas);
      quality = 'light'; light = 'studio'; background = 'theme'; view = 'Lit'; unit = 'auto'; sky = 'none';
      ({brightness, blur, intensity} = hdrDefaults);
      rotation = T.MathUtils.degToRad(hdrDefaults.rotation);
      wireTris = xRay = false;
      overlays = {grid: true, floor: false, bounds: false, human: false};
      refreshLighting(); observer.observe(host); intersection.observe(host); resize();
      if (file.kind === 'effect') { await loadEffect(toolbar, asset, signal, {overlay, expand, notify, bind}); return; }
      const loaded = await readModel(T, fileURL, file, asset, signal, (value, info) => {
        if (!signal.aborted) warning(value, info);
      });
      if (signal.aborted) { release(loaded.object); return; }
      root = loaded.root; clips = loaded.clips; stats = analyze(T, root, clips);
      if (stats.bounds.isEmpty()) { release(loaded.object); stats = null; throw new $MessageError($t('could_not_find_model_geometry_to_display')); }
      size = stats.bounds.getSize(new T.Vector3());
      const span = Math.max(size.x, size.y, size.z);
      meterScale = loaded.metres ?? (file.dimensions && span ? Math.max(...file.dimensions.cm) / span / 100 : null);
      model.add(loaded.object);
      listenForFlight(signal);
      if (clips.length) {
        mixer = new T.AnimationMixer(root);
        mixer.addEventListener('finished', () => { playing = false; controls.playing(false); onplaying(false); });
      }
      controls = mountViewerControls(toolbar, viewer, selected, asset, {
        overlay, expand, notify, bind, clips, T, canToggleSkeleton: !stats.skeletonOnly && stats.bones > 0,
      });
      const bonesText = $t('bones_count', {p1: stats.bones});
      if (stats.skeletonOnly) {
        setSkeleton(true);
        controls.stats($t('skeleton_stats', {p1: $t('skeleton'), p2: stats.bones, p3: clips.length}),
          $t('shows_joints_and_animation_skeleton_without_any'));
      } else {
        const hudParts = [$t('tris_count', {p1: stats.rendered}), $t('verts_count', {p1: stats.slots}),
          $t('meshes_count', {p1: stats.meshes})];
        if (stats.bones) hudParts.push(bonesText);
        controls.stats(joined(hudParts, ' · '),
          $t('triangles_vertices_meshes_materials', {p1: integer.format(stats.rendered), p2: integer.format(stats.slots), p3: integer.format(stats.meshes), p4: integer.format(stats.materials.size)}));
      }
      if (clips.length) {
        clipSelect(0, {speed: 1, loop: true});
        if (stats.skeletonOnly) playback(true);
      }
      layout(); pointCamera(6, true); costume(view);
      ready({bounds: size.toArray(), meshes: stats.meshes, vertices: stats.slots, triangles: stats.rendered,
        bones: stats.bones, skeletonOnly: stats.skeletonOnly, clips: clips.length,
        materials: [...stats.materials].map((material, i) => ({
          name: material.name || $t('material_2', {p1: i + 1}), path: loadedResourcePaths.get(material),
          textures: Object.entries(material).filter(([, value]) => value?.isTexture).map(([slot, texture]) => {
            const src = texture.source?.data?.currentSrc || texture.source?.data?.src;
            const path = loadedResourcePaths.get(texture) ?? modelResourcePath(src) ?? loaded.texturePath?.(texture);
            return {slot, path, name: texture.name || path?.split('/').at(-1) || $t('embedded_unnamed')};
          }),
        }))});
    },
    dispose() {
      close(); document.removeEventListener('visibilitychange', visibility); pmrem?.dispose(); key.shadow.dispose();
      for (const node of Object.values(helpers)) release(node);
      orbit.dispose(); renderer.dispose(); renderer.forceContextLoss();
    },
  };
  return viewer;
}
