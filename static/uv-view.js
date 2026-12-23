import {t as $t, text as $text, prop as $prop, attr as $attr, option as $option, joined} from './i18n.js';
import {setIconButton} from './actions-menu.js';
import {fingers} from './touch.js';
import {uvChannels, uvLayout, slotKey} from './uv-layout.js';

const colors = ['#1d63d8', '#d1352b', '#0f8a45', '#9b34c4', '#c26100', '#007c91', '#c4186c', '#6d4c2f', '#4a4fd6', '#5f6f00'];
const color = slot => colors[slot % colors.length];

function element(tag, cls) {
  const node = document.createElement(tag); node.className = cls; return node;
}
function iconButton(icon, label, title, onclick) {
  const node = setIconButton(element('button', ''), icon, label, title);
  node.type = 'button'; node.onclick = onclick; return node;
}

// The panel beside (or, on a narrow stage, above) the model view. `stage` holds both; its data-uv
// attribute drives the slide in style.css.
export function mountUvView(T, stage, {meshes, vDown, channel, setChannel, checker}) {
  const panel = element('section', 'uv-view'); $attr(panel, 'aria-label', $t('uv_layout'));
  const head = element('div', 'uv-head'), sheet = element('div', 'uv-sheet'), canvas = element('canvas', '');
  const square = element('span', 'uv-square'), marker = element('span', 'uv-marker'), empty = element('p', 'uv-empty');
  const note = element('p', 'uv-note'), legend = element('div', 'uv-legend');
  square.hidden = marker.hidden = empty.hidden = note.hidden = true; $text(empty, $t('uv_empty'));
  sheet.append(canvas, square, marker, empty); panel.append(head, sheet, note, legend);

  const channels = uvChannels(meshes);
  if (channels.length && !channels.includes(channel)) setChannel(channel = channels[0]);
  if (channels.length > 1) {
    const select = element('select', ''); $attr(select, 'aria-label', $t('uv_set'));
    select.append(...channels.map(value => $option(value, $t('uv_set_n', {p1: value + 1}))));
    select.value = channel;
    select.onchange = () => { setChannel(channel = Number(select.value)); build(); };
    head.append(select);
  }
  const backgrounds = element('div', 'segmented'); backgrounds.role = 'group'; $attr(backgrounds, 'aria-label', $t('uv_background'));
  const textureButton = iconButton('image', $t('uv_background_texture'), $t('uv_background_texture_title'), () => { useTexture = true; paint(); });
  const checkerButton = iconButton('checker', $t('uv_background_checker'), $t('uv_background_checker'), () => { useTexture = false; paint(); });
  backgrounds.append(textureButton, checkerButton);
  head.append(backgrounds, iconButton('fit', $t('fit_to_view'), $t('fit_to_view'), () => fit()));

  const layouts = new Map(), listeners = new AbortController();
  let renderer, scene, camera, layout, parts, outer, inner, veil, checkerMap, textureMap, textureSource;
  let useTexture = true, shown = new Set(), mark = null, token = 0, frame = 0, built = false;
  let width = 0, height = 0, scale = 1, zoom = 1, centerU = .5, centerV = .5, pan = null;

  function flat(map, opacity = 1) {
    return new T.MeshBasicMaterial({map, side: T.DoubleSide, depthTest: false, depthWrite: false, toneMapped: false,
      transparent: opacity < 1, opacity});
  }
  function line(points, material, order) {
    const geometry = new T.BufferGeometry().setAttribute('position', new T.Float32BufferAttribute(points, 2));
    geometry.boundingSphere = new T.Sphere();
    const node = new T.LineSegments(geometry, material); node.renderOrder = order; node.frustumCulled = false;
    scene.add(node); return node;
  }
  function lineMaterial(tint, opacity = 1) {
    return new T.LineBasicMaterial({color: tint, transparent: true, opacity, depthTest: false, depthWrite: false, toneMapped: false});
  }
  // A quad whose texture coordinates are its own positions, so any texture lines up with the layout.
  function tile([u0, v0, u1, v1], material, order) {
    const corners = [u0, v0, u1, v0, u1, v1, u0, v1];
    const geometry = new T.BufferGeometry().setIndex([0, 1, 2, 0, 2, 3]);
    geometry.setAttribute('position', new T.Float32BufferAttribute(corners, 2));
    geometry.setAttribute('uv', new T.Float32BufferAttribute(corners, 2));
    geometry.boundingSphere = new T.Sphere();
    const node = new T.Mesh(geometry, material); node.renderOrder = order; node.frustumCulled = false;
    scene.add(node); return node;
  }
  function clearScene() {
    if (!scene) return;
    for (const node of scene.children) { node.geometry.dispose(); node.material.dispose(); }
    scene.clear();
  }
  function build() {
    if (!renderer) {
      renderer = new T.WebGLRenderer({canvas, antialias: true, alpha: true});
      renderer.setClearColor(0, 0);
      scene = new T.Scene(); camera = new T.OrthographicCamera(-1, 1, 1, -1, 0, 2); camera.position.z = 1;
      checkerMap = checker();
    }
    clearScene(); mark = null;
    layout = layouts.get(channel);
    if (!layout) layouts.set(channel, layout = uvLayout(meshes, channel));
    shown = new Set(layout.slots.keys());

    const [u0, v0, u1, v1] = layout.bounds;
    const around = [Math.floor(u0), Math.floor(v0), Math.ceil(u1), Math.ceil(v1)];
    outer = null;
    if (around.join() !== '0,0,1,1') {
      outer = tile(around, flat(checkerMap), 0);
      outer.material.color.setRGB(.4, .4, .4, T.SRGBColorSpace);
    }
    inner = tile([0, 0, 1, 1], flat(checkerMap), 1);
    veil = tile([0, 0, 1, 1], flat(null, .25), 2);
    veil.material.color.set('#d4d4d4');

    const cells = [];
    for (let i = 1; i < 8; i++) cells.push(i / 8, 0, i / 8, 1, 0, i / 8, 1, i / 8);
    line(cells, lineMaterial(0x000000, .18), 4);

    parts = layout.slots.map((slot, i) => {
      const position = new T.BufferAttribute(slot.points, 2);
      const faces = new T.BufferGeometry().setAttribute('position', position).setIndex(new T.BufferAttribute(slot.faces, 1));
      // Multiplied tint: every further layer darkens the pixel, so overlapping islands stand out.
      const tint = new T.Color(color(i)).getRGB(new T.Color(), T.SRGBColorSpace);
      const fill = new T.MeshBasicMaterial({side: T.DoubleSide, transparent: true, depthTest: false, depthWrite: false,
        toneMapped: false, blending: T.CustomBlending, blendSrc: T.ZeroFactor, blendDst: T.SrcColorFactor});
      fill.color.setRGB(.82 + .18 * tint.r, .82 + .18 * tint.g, .82 + .18 * tint.b, T.SRGBColorSpace);
      const edges = new T.BufferGeometry().setAttribute('position', position).setIndex(new T.BufferAttribute(slot.edges, 1));
      faces.boundingSphere = new T.Sphere(); edges.boundingSphere = new T.Sphere();
      const face = new T.Mesh(faces, fill), edge = new T.LineSegments(edges, lineMaterial(color(i)));
      face.renderOrder = 3; edge.renderOrder = 5; face.frustumCulled = edge.frustumCulled = false;
      scene.add(face, edge);
      return [face, edge];
    });

    legend.replaceChildren(...layout.slots.map(({material, triangles}, i) => {
      // A material with no UVs in this set has no islands to show.
      const entry = element('button', 'uv-slot'); entry.type = 'button'; entry.hidden = !triangles;
      entry.style.setProperty('--swatch', color(i));
      const name = element('span', ''); $text(name, material.name || $t('material_2', {p1: i + 1}));
      entry.append(element('i', ''), name); $prop(entry, 'title', $t('uv_isolate_material'));
      entry.onclick = () => {
        shown = new Set(shown.size === 1 && shown.has(i) ? layout.slots.keys() : [i]);
        paint();
      };
      return entry;
    }));
    built = true; panel.dataset.ready = ''; square.hidden = false;
    measure(); fit(); paint();
  }
  // The base colour texture shared by every shown slot, if there is one.
  function sharedMap() {
    let shared, key;
    for (const i of shown) {
      if (!layout.slots[i].triangles) continue;
      const map = layout.slots[i].material.map;
      if (!map?.image?.width) return null;
      const next = [map.source.uuid, map.offset.x, map.offset.y, map.repeat.x, map.repeat.y, map.rotation].join();
      if (shared && next !== key) return null;
      shared = map; key = next;
    }
    return shared ?? null;
  }
  // Applies the slot selection and background to the built scene; no geometry is touched.
  function paint() {
    const map = sharedMap();
    if (map !== textureSource) {
      textureMap?.dispose(); textureSource = map; textureMap = null;
      // A private copy sampled through the quad's own UVs, whichever set the material reads.
      if (map) { textureMap = map.clone(); textureMap.channel = 0; textureMap.needsUpdate = true; }
    }
    const textured = Boolean(useTexture && textureMap);
    for (const node of [outer, inner]) {
      if (!node) continue;
      node.material.map = textured ? textureMap : checkerMap;
      node.material.needsUpdate = true;
    }
    veil.visible = textured;
    textureButton.disabled = !textureMap;
    textureButton.setAttribute('aria-pressed', String(textured));
    checkerButton.setAttribute('aria-pressed', String(!textured));
    let triangles = 0, outside = 0;
    for (const [i, nodes] of parts.entries()) {
      const on = shown.has(i);
      for (const node of nodes) node.visible = on;
      legend.children[i].setAttribute('aria-pressed', String(on));
      if (on) { triangles += layout.slots[i].triangles; outside += layout.slots[i].outside; }
    }
    empty.hidden = triangles > 0;
    const notes = [];
    if (outside) notes.push($t('uv_outside', {p1: outside}));
    if (layout.missing) notes.push($t('missing_uvs_meshes_orange', {p1: layout.missing}));
    note.hidden = !notes.length; $text(note, joined(notes, ' · '));
    draw();
  }
  function measure() {
    width = sheet.clientWidth; height = sheet.clientHeight;
    if (!width || !height) return;
    renderer.setPixelRatio(Math.min(devicePixelRatio, 2)); renderer.setSize(width, height, false);
  }
  // Framing: 0..1 plus whatever spills into the neighbouring tiles.
  function frameBox() {
    const [u0, v0, u1, v1] = layout.bounds;
    return [Math.max(-1, u0), Math.max(-1, v0), Math.min(2, u1), Math.min(2, v1)];
  }
  function unitScale() {
    const [u0, v0, u1, v1] = frameBox();
    return .92 * Math.min(width / (u1 - u0), height / (v1 - v0)) || 1;
  }
  function fit() {
    if (!built) return;
    const [u0, v0, u1, v1] = frameBox();
    zoom = 1; centerU = (u0 + u1) / 2; centerV = (v0 + v1) / 2;
    draw();
  }
  const down = vDown ? 1 : -1;
  const screenX = u => width / 2 + (u - centerU) * scale;
  const screenY = v => height / 2 + down * (v - centerV) * scale;
  function place() {
    marker.hidden = !mark;
    if (!mark) return;
    marker.style.left = `${screenX(mark.u)}px`;
    marker.style.top = `${screenY(mark.v)}px`;
  }
  function render() {
    cancelAnimationFrame(frame); frame = 0;
    if (!width || !height) return;
    scale = unitScale() * zoom;
    camera.left = centerU - width / 2 / scale; camera.right = centerU + width / 2 / scale;
    camera.top = centerV - down * height / 2 / scale; camera.bottom = centerV + down * height / 2 / scale;
    camera.updateProjectionMatrix();
    renderer.render(scene, camera);
    Object.assign(square.style, {left: `${screenX(0)}px`, top: `${Math.min(screenY(0), screenY(1))}px`,
      width: `${scale}px`, height: `${scale}px`});
    place();
  }
  function draw() { frame ||= requestAnimationFrame(render); }

  const opts = {signal: listeners.signal};
  sheet.addEventListener('wheel', event => {
    event.preventDefault();
    if (!built) return;
    const box = sheet.getBoundingClientRect();
    zoomAt(Math.exp(-event.deltaY * .0015), event.clientX - box.left, event.clientY - box.top);
  }, {...opts, passive: false});
  function zoomAt(factor, left, top) {
    const x = left - width / 2, y = top - height / 2;
    const next = Math.max(.2, Math.min(200, zoom * factor));
    const before = unitScale() * zoom, after = unitScale() * next;
    centerU += x / before - x / after; centerV += down * (y / before - y / after);
    zoom = next; draw();
  }
  fingers(sheet, {...opts, start() { pan = null; }, zoom(factor, x, y, dx, dy) {
    if (!built) return;
    centerU -= dx / scale; centerV -= down * dy / scale; zoomAt(factor, x, y);
  }});
  sheet.addEventListener('pointerdown', event => {
    if (event.button !== 0 || !built) return;
    sheet.setPointerCapture(event.pointerId); pan = [event.clientX, event.clientY];
  }, opts);
  sheet.addEventListener('pointermove', event => {
    if (!pan) return;
    centerU -= (event.clientX - pan[0]) / scale; centerV -= down * (event.clientY - pan[1]) / scale;
    pan = [event.clientX, event.clientY]; draw();
  }, opts);
  sheet.addEventListener('lostpointercapture', () => { pan = null; }, opts);
  sheet.addEventListener('dblclick', fit, opts);
  // Draw at once: a resized canvas is blank until the next render.
  const observer = new ResizeObserver(() => { if (built) { measure(); render(); } });
  observer.observe(sheet);

  function settled() { return Promise.allSettled(panel.getAnimations().map(animation => animation.finished)); }
  function dispose() {
    token++; listeners.abort(); observer.disconnect(); cancelAnimationFrame(frame);
    clearScene(); checkerMap?.dispose(); textureMap?.dispose();
    renderer?.dispose(); renderer?.forceContextLoss();
    panel.remove(); delete stage.dataset.uv;
  }
  return {
    dispose,
    // Slides the panel in; the layout is built afterwards so that work never stalls the slide.
    async show() {
      const run = ++token;
      stage.dataset.uv ||= 'closed';
      if (!panel.isConnected) stage.prepend(panel);
      panel.getBoundingClientRect(); // Start the transition from the closed position.
      stage.dataset.uv = 'open';
      await settled();
      if (run === token && !built) build();
    },
    // Slides out, then releases everything. Resolves false when shown again before it finished.
    async hide() {
      const run = ++token;
      stage.dataset.uv = 'closed';
      await settled();
      if (run !== token) return false;
      dispose(); return true;
    },
    mark(point, material) {
      const slot = point ? layout?.slots.findIndex(entry => slotKey(entry.material) === slotKey(material)) ?? -1 : -1;
      mark = slot < 0 ? null : {u: point.x, v: point.y};
      if (mark) marker.style.setProperty('--swatch', color(slot));
      place();
    },
  };
}
