import {three, moduleAt, readModel, analyze} from './model-assets.js';
import {cameraViews, mountViewerControls} from './viewer-controls.js';

const number = new Intl.NumberFormat('ko-KR', {maximumFractionDigits: 2});
const integer = new Intl.NumberFormat('ko-KR');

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
  catch { throw new Error('3D 모듈을 불러오지 못했습니다. 인터넷 연결을 확인하세요. 나머지 허브 기능은 오프라인에서도 쓸 수 있습니다.'); }
  const canvas = document.createElement('canvas'); canvas.tabIndex = 0;
  canvas.setAttribute('aria-label', '3D 미리보기 · 1–7 카메라 방향');
  const context = canvas.getContext('webgl2', {antialias: false, alpha: true, preserveDrawingBuffer: false});
  if (!context) throw new Error('WebGL 2를 사용할 수 없습니다. 브라우저의 하드웨어 가속 설정을 확인하세요.');
  const renderer = new T.WebGLRenderer({canvas, context});
  renderer.shadowMap.type = T.PCFShadowMap;
  const scene = new T.Scene(), camera = new T.PerspectiveCamera(37, 1, .01, 100);
  const orbit = new OrbitControls(camera, canvas); orbit.autoRotateSpeed = .65;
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

  let frame = 0, lastFrame = 0, host, controls, file, loading, hdrRequest, hdrTarget, pmrem;
  let stats, size, meterScale, extent, root, clips, mixer, clip, playing = false, seeking = false;
  let quality, light, background, view, unit, overlays, brightness, blur, intensity, rotation, sky;
  let checker, diagnostics = new Set();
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
    renderer.render(scene, camera);
  }
  function dpr() { return Math.min(devicePixelRatio, quality === 'detail' ? 1.75 : 1); }
  function paint() {
    if (!host || frame || document.hidden || !host.getClientRects().length || !host.clientWidth || !host.clientHeight) return;
    frame = requestAnimationFrame(now => {
      frame = 0;
      if (!host || document.hidden || !host.clientHeight) return;
      const dt = lastFrame ? Math.min(.05, (now - lastFrame) / 1000) : 0;
      lastFrame = now;
      if (orbit.autoRotate) orbit.update(dt);
      if (playing) { mixer.update(dt); wirePoseDirty = rigPoseDirty = true; controls.clipTime(clip.time, clip.getClip().duration); }
      render();
      if (playing || orbit.autoRotate) paint(); else lastFrame = 0;
    });
  }
  function resize() {
    if (!host?.clientWidth || !host.clientHeight) return;
    renderer.setPixelRatio(dpr()); renderer.setSize(host.clientWidth, host.clientHeight, false);
    camera.aspect = host.clientWidth / host.clientHeight; camera.updateProjectionMatrix(); paint();
  }
  const observer = new ResizeObserver(resize);
  const intersection = new IntersectionObserver(entries => {
    if (!entries.at(-1).isIntersecting) turntable(false);
  });
  function visibility() { if (document.hidden) { turntable(false); lastFrame = 0; } else paint(); }
  document.addEventListener('visibilitychange', visibility);
  orbit.addEventListener('change', () => {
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
    wireBase.transparent = xRay; wireBase.depthWrite = !xRay; wireBase.opacity = xRay ? .22 : 1;
    wireBase.needsUpdate = true; wireEdges.opacity = xRay ? .64 : 1;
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
      wireBase = new T.MeshStandardMaterial({color: 0x545565, roughness: .9, side: T.DoubleSide,
        forceSinglePass: true, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1});
      // The transparent pass runs after opaque depth, even when imported Groups set their own sort order.
      wireEdges = new T.LineBasicMaterial({color: 0xb8c4ff, transparent: true, depthTest: true, depthWrite: false, toneMapped: false});
      tuneWire(); wirePoseDirty = true;
    }
    if (next === 'UV Checker' && stats.missingUV < stats.meshes) {
      const pixels = new Uint8Array(8 * 8 * 4);
      for (let i = 0; i < 64; i++) {
        pixels[i * 4] = pixels[i * 4 + 1] = pixels[i * 4 + 2] = (i % 8 + Math.floor(i / 8)) % 2 ? 232 : 52;
        pixels[i * 4 + 3] = 255;
      }
      checker = new T.DataTexture(pixels, 8, 8); checker.magFilter = T.NearestFilter; checker.minFilter = T.NearestFilter;
      checker.wrapS = checker.wrapT = T.RepeatWrapping; checker.needsUpdate = true;
    }
    for (const [mesh, original] of stats.original) {
      if (next === 'Lit') { mesh.material = original; continue; }
      if (next === 'Wireframe') {
        mesh.material = Array.isArray(original) ? original.map(material => material?.visible ? wireBase : null) : wireBase;
        addWire(mesh);
        continue;
      }
      const uv = Boolean(mesh.geometry.attributes.uv);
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
    controls.diagnostic(next === 'UV Checker' && stats.missingUV ? `UV 없음 · ${stats.missingUV}개 메시 (주황)` :
      next === 'Normals' ? '화면 기준 표면 법선 방향' : '');
    paint();
  }
  function refreshLighting() {
    const preset = light === 'environment' && !hdrTarget ? 'studio' : light;
    const powers = {studio: [1.5, 2.2, .7], bright: [2.65, 2.35, 1.05], silhouette: [.06, 0, 4.3], environment: [.14, 0, 0]};
    [hemi.intensity, key.intensity, rim.intensity] = powers[preset];
    const palette = {
      none: [0xe4edff, 0x69627a, 0xffefd9, 0xa8caff],
      day: [0xc3e4ff, 0xd2c5ac, 0xfff3da, 0xc9e5ff],
      sunset: [0xc2a5e7, 0x75435b, 0xffae64, 0xac87ff],
      night: [0x92acff, 0x465297, 0xa5baff, 0x95aaff],
    }[sky];
    hemi.color.setHex(palette[0]); hemi.groundColor.setHex(palette[1]); key.color.setHex(palette[2]); rim.color.setHex(palette[3]);
    if (sky === 'night' && preset !== 'environment') { hemi.intensity *= .62; key.intensity *= .56; }
    const shadows = quality === 'detail' && key.intensity > 0;
    renderer.shadowMap.enabled = shadows; key.castShadow = shadows;
    if (!shadows && key.shadow.map) { key.shadow.map.dispose(); key.shadow.map = null; }
    scene.environment = light === 'environment' ? hdrTarget?.texture ?? null : null;
    const theme = getComputedStyle(document.documentElement).getPropertyValue('--stage-bg').trim();
    const color = ({bright: '#c8c9cc', dark: '#101116'})[background] ??
      ({day: '#29343d', sunset: '#332232', night: '#111729'})[sky] ?? theme;
    scene.background = background === 'checker' ? null : background === 'environment' && hdrTarget ? hdrTarget.texture : new T.Color(color);
    host?.classList.toggle('checker', background === 'checker');
    scene.environmentIntensity = intensity; scene.environmentRotation.y = rotation;
    scene.backgroundIntensity = brightness; scene.backgroundBlurriness = blur;
    controls?.environment((light === 'environment' || background === 'environment') && !hdrTarget);
    paint();
  }
  async function loadHDR(item) {
    hdrRequest?.abort(); hdrRequest = new AbortController();
    const {signal} = hdrRequest;
    hdrTarget?.dispose(); hdrTarget = null; refreshLighting();
    if (!item) { controls.hdrStatus(''); return; }
    const ui = controls;
    let source;
    try {
      if (item.size > 24 * 1024 ** 2) throw new Error('24 MiB 제한');
      ui.hdrStatus('환경 HDR을 읽는 중…');
      const [{RGBELoader}, response] = await Promise.all([
        moduleAt('loaders/RGBELoader'), fetch(fileURL(item.path, item.version), {signal}),
      ]);
      if (!response.ok) throw new Error(`파일 읽기 실패 (${response.status})`);
      if (Number(response.headers.get('Content-Length')) > 24 * 1024 ** 2) throw new Error('24 MiB 제한');
      const bytes = await response.arrayBuffer();
      if (signal.aborted) return;
      const resolution = /(?:^|\n)[ \t]*-Y\s+(\d+)\s+\+X\s+(\d+)/.exec(new TextDecoder().decode(bytes.slice(0, 8192)));
      if (!resolution || +resolution[1] * +resolution[2] > 8_388_608 || Math.min(+resolution[1], +resolution[2]) < 4) {
        throw new Error('지원하지 않는 해상도 또는 Radiance 헤더');
      }
      const image = new RGBELoader().parse(bytes);
      if (!image?.data) throw new Error('Radiance RGBE 디코드 실패');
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
      ui.hdrStatus(''); refreshLighting();
    } catch (error) {
      if (!signal.aborted) ui.hdrStatus(`${item.name} · ${error.message} · 중립 스튜디오 대체`);
    } finally { source?.dispose(); }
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
    controls.gridSize(`${number.format(cell)} ${scale ? 'm' : 'units'}`);
    const halfShadow = Math.max(1.5, extent.radius * 1.6);
    Object.assign(key.shadow.camera, {left: -halfShadow, right: halfShadow, bottom: -halfShadow, top: halfShadow, far: 16 + halfShadow});
    key.shadow.camera.updateProjectionMatrix();
    orbit.minDistance = Math.max(.015, extent.radius / 24); orbit.maxDistance = Math.max(20, frameDistance() * 10);
    camera.near = Math.max(.0001, frameDistance() / 500); camera.far = orbit.maxDistance * 3; camera.updateProjectionMatrix();
    for (const [name, helper] of Object.entries(helpers)) helper.visible = name === 'human' ? human : overlays[name];
    const values = v => v.map(n => number.format(n)).join(' × ');
    controls.measure(`${file.dimensions ? `명부 XYZ ${values(file.dimensions.cm)} cm · ` : ''}기본 자세 Box3 XYZ ${values(size.toArray())} 파일 단위${scale === null ? ' · 실제 단위 미확인' : ` (${values(size.toArray().map(n => n * scale * 100))} cm)`}`,
      file.dimensions?.source ?? '', scale !== null);
    if (reframe) fit(); else paint();
  }
  function playback(next) {
    if (!clip) return;
    if (next && clip.time >= clip.getClip().duration) { clip.reset().play(); }
    playing = next; clip.paused = !next; lastFrame = 0;
    controls.playing(next); paint();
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
    if (!stats || !host?.clientWidth || !host.clientHeight) throw new Error('캡처할 모델이 없습니다.');
    const fullW = Math.round(host.clientWidth * scale), fullH = Math.round(host.clientHeight * scale);
    if (fullW > 4096 || fullH > 4096 || fullW * fullH > 8_300_000) throw new Error('캡처 한도: 변 4,096 px / 830만 픽셀. 배율을 낮추세요.');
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
      resize(); render();
    }
    return new Promise((resolve, reject) => output.toBlob(blob => {
      output.width = output.height = 0;
      if (blob) resolve(blob); else reject(new Error('PNG를 인코딩할 수 없습니다.'));
    }, 'image/png'));
  }
  function close() {
    loading?.abort(); hdrRequest?.abort(); turntable(false); observer.disconnect(); intersection.disconnect();
    if (frame) cancelAnimationFrame(frame);
    frame = lastFrame = 0; playing = seeking = false;
    if (mixer) { mixer.stopAllAction(); mixer.uncacheRoot(root); }
    mixer = clip = root = clips = null;
    costume('Lit'); hdrTarget?.dispose(); hdrTarget = null; scene.environment = scene.background = null;
    if (key.shadow.map) { key.shadow.map.dispose(); key.shadow.map = null; }
    if (model.children.length) { release(model); model.clear(); renderer.renderLists.dispose(); }
    rig = null; rigPoseDirty = false;
    for (const node of Object.values(helpers)) node.visible = false;
    host?.classList.remove('checker'); canvas.remove();
    host = controls = file = stats = size = extent = null;
  }
  const viewer = {
    close, fit, pointCamera, turntable, png, refreshLighting,
    reset: () => pointCamera(6, true), toggleClip: () => playback(!playing), hasClip: () => Boolean(clip),
    setQuality(value) { quality = value; refreshLighting(); resize(); },
    setLight(value) { light = value; refreshLighting(); }, setBackground(value) { background = value; refreshLighting(); },
    setSky(value) { sky = value; refreshLighting(); },
    loadHDR, setHDRSettings(values) { ({brightness, blur, intensity, rotation} = values); refreshLighting(); },
    setMode(value) { view = value; costume(value); },
    setWireTopology(value) { if (wireTris !== value) { wireTris = value; costume(view); } },
    setWireXRay(value) { xRay = value; if (wireBase) tuneWire(); paint(); },
    setSkeleton,
    setOverlay(key, on) { overlays[key] = on; layout(key === 'human' && on); },
    setUnit(value) { unit = value; layout(overlays.human); },
    clipSelect, clipLoop: loop, clipSpeed: rate => clip?.setEffectiveTimeScale(rate), seek,
    beginSeek() { seeking = playing; if (playing) playback(false); },
    endSeek() { if (seeking) { seeking = false; if (clip.loop === T.LoopRepeat || clip.time < clip.getClip().duration) playback(true); } },
    async load(container, toolbar, selected, asset, {overlay, expand, notify, bind, warning, ready}) {
      close(); loading = new AbortController(); const {signal} = loading;
      host = container; file = selected; host.replaceChildren(canvas);
      quality = 'light'; light = 'studio'; background = 'theme'; view = 'Lit'; unit = 'auto'; sky = 'none';
      brightness = intensity = 1; rotation = blur = 0;
      wireTris = xRay = false;
      overlays = {grid: true, floor: false, bounds: false, human: false};
      refreshLighting(); observer.observe(host); intersection.observe(host); resize();
      const loaded = await readModel(T, fileURL, file, asset, signal, value => { if (!signal.aborted) warning(value); });
      if (signal.aborted) { release(loaded.object); return; }
      root = loaded.root; clips = loaded.clips; stats = analyze(T, root, clips);
      if (stats.bounds.isEmpty()) { release(loaded.object); stats = null; throw new Error('표시할 모델 형상을 찾을 수 없습니다.'); }
      size = stats.bounds.getSize(new T.Vector3());
      const span = Math.max(size.x, size.y, size.z);
      meterScale = loaded.metres ?? (file.dimensions && span ? Math.max(...file.dimensions.cm) / span / 100 : null);
      model.add(loaded.object);
      if (clips.length) {
        mixer = new T.AnimationMixer(root);
        mixer.addEventListener('finished', () => { playing = false; controls.playing(false); });
      }
      controls = mountViewerControls(toolbar, viewer, selected, asset, {
        overlay, expand, notify, bind, clips, T, canToggleSkeleton: !stats.skeletonOnly && stats.bones > 0,
      });
      const bonesText = `Bones ${integer.format(stats.bones)}`;
      if (stats.skeletonOnly) {
        setSkeleton(true);
        controls.stats(`Skeleton · ${bonesText} · Clips ${integer.format(clips.length)}`, '메시 없이 관절과 애니메이션 뼈대를 표시합니다.');
      } else {
        const hudParts = [`Tris ${integer.format(stats.rendered)}`, `Verts ${integer.format(stats.slots)}`, `Meshes ${integer.format(stats.meshes)}`];
        if (stats.bones) hudParts.push(bonesText);
        controls.stats(hudParts.join(' · '),
          `삼각형(Tris) ${integer.format(stats.rendered)} · 정점(Verts) ${integer.format(stats.slots)} · 메시 ${integer.format(stats.meshes)}개 · 재질 ${integer.format(stats.materials.size)}개`);
      }
      if (clips.length) {
        clipSelect(0, {speed: 1, loop: true});
        if (stats.skeletonOnly) playback(true);
      }
      layout(); pointCamera(6, true); costume(view);
      ready({bounds: size.toArray(), meshes: stats.meshes, vertices: stats.slots, triangles: stats.rendered,
        bones: stats.bones, skeletonOnly: stats.skeletonOnly, clips: clips.length,
        materials: [...stats.materials].map((material, i) => ({
          name: material.name || `재질 ${i + 1}`,
          textures: Object.entries(material).filter(([, value]) => value?.isTexture).map(([slot, texture]) => {
            const src = texture.source?.data?.currentSrc || texture.source?.data?.src;
            let name = texture.name;
            if (!name && src && /^https?:/.test(src)) {
              try { name = decodeURIComponent(new URL(src).pathname.split('/').at(-1)); } catch { /* omit malformed names */ }
            }
            return {slot, name: name || '내장 / 이름 없음'};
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
