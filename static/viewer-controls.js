import {t as $t, text as $text, prop as $prop, attr as $attr, option as $option, live as $live,
  errorText, joined, number, numberFormat} from './i18n.js';
import {downloadBlob} from './download.js';
import {setIconButton} from './actions-menu.js';
import {newChoice} from './touch.js';

export const hdrDefaults = {intensity: 1, rotation: 145, blur: .1, brightness: 1};

export const cameraViews = [
  [$t('camera_front'), [0, 0, 1]], [$t('camera_back'), [0, 0, -1]], [$t('camera_left'), [-1, 0, 0]],
  [$t('camera_right'), [1, 0, 0]], [$t('camera_top'), [0, 1, 1e-6]], [$t('camera_bottom'), [0, -1, 1e-6]],
  [$t('camera_isometric'), [1, .7, 1]],
];
const multiplier = numberFormat({minimumFractionDigits: 2, maximumFractionDigits: 2});
const percent = numberFormat({style: 'percent'});
const clipSeconds = numberFormat({minimumFractionDigits: 1, maximumFractionDigits: 1, useGrouping: false});
function element(tag, text, cls) {
  const node = document.createElement(tag); if (text) $text(node, text); if (cls) node.className = cls; return node;
}
function button(text, fn) {
  const node = element('button', text); node.type = 'button'; node.onclick = fn; return node;
}
function row() { return element('div', '', 'actions viewer-row'); }
function field(text, control, host) {
  const label = element('label', text); label.append(control); host.append(label); return control;
}
function select(label, choices, host, change) {
  const node = element('select'); node.append(...choices.map(([name, value]) => $option(value, name)));
  if (change) node.onchange = () => change(node.value);
  return field(label, node, host);
}
function checkbox(label, value, host, change) {
  const node = element('input'); node.type = 'checkbox'; node.checked = value; node.onchange = () => change?.(node.checked);
  return field(label, node, host);
}
function slider(label, value, max, step, host, change) {
  const node = element('input'); node.type = 'range'; node.min = 0; node.max = max; node.step = step; node.value = value;
  node.oninput = () => change(Number(node.value)); return field(label, node, host);
}
function details(label, host, cls) {
  const node = element('details', '', cls); node.append(element('summary', label)); host.append(node); return node;
}
function paintSegment(strip, value) {
  for (const control of strip.children) control.setAttribute('aria-pressed', String(control.dataset.value === value));
}
function segmented(host, label, choices, selected, change) {
  const group = element('div', '', 'stage-group'), strip = element('div', '', 'segmented');
  strip.setAttribute('role', 'group'); $attr(strip, 'aria-label', label);
  group.append(strip); host.append(group);
  for (const [name, value, icon] of choices) {
    const control = setIconButton(button('', () => { paintSegment(strip, value); change(value); }), icon, name);
    control.dataset.value = value; strip.append(control);
  }
  paintSegment(strip, selected); return strip;
}

function settingSection(panel, title) {
  const group = element('section', '', 'viewer-setting-section');
  group.append(element('h3', title)); panel.append(group); return group;
}
function settingChoices(host, label, choices, selected, change) {
  const line = element('div', '', 'viewer-setting');
  const group = element('div', '', 'segmented');
  group.role = 'group'; $attr(group, 'aria-label', label);
  for (const [name, value] of choices) {
    const control = button(name, () => { paintSegment(group, String(value)); change(value); });
    control.dataset.value = value; group.append(control);
  }
  paintSegment(group, String(selected));
  line.append(element('span', label), group); host.append(line);
  return disabled => {
    group.setAttribute('aria-disabled', String(disabled));
    for (const control of group.children) control.disabled = disabled;
  };
}
function settingSwitch(host, label, value, change) {
  const control = checkbox(label, value, host, change);
  control.role = 'switch';
  control.parentElement.classList.add('viewer-setting'); return control;
}
function settingRange(host, label, value, max, step, format, change) {
  const reading = element('output'); reading.setAttribute('aria-hidden', 'true');
  function show(next) {
    const label = format(next);
    $prop(reading, 'value', label);
    $attr(control, 'aria-valuetext', label);
  }
  const control = slider(label, value, max, step, host, next => { show(next); change(next); });
  const line = control.parentElement, range = element('span', '', 'viewer-range');
  line.classList.add('viewer-setting');
  line.append(range); range.append(control, reading);
  show(value);
}

function orientation(T, viewport, bind) {
  const widget = element('div', '', 'axis-gizmo'); $attr(widget, 'aria-label', $t('xyz_axes'));
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); svg.setAttribute('viewBox', '0 0 78 78');
  svg.setAttribute('aria-hidden', 'true'); widget.append(svg);
  const arrows = [[3, 0, 1, 'X'], [2, 0, -1, 'x'], [4, 1, 1, 'Y'], [5, 1, -1, 'y'], [0, 2, 1, 'Z'], [1, 2, -1, 'z']];
  const tips = arrows.map(([index, axis, sign, label]) => {
    const line = document.createElementNS(svg.namespaceURI, 'line'); line.classList.add(`axis-${axis}`);
    line.setAttribute('x1', 39); line.setAttribute('y1', 39); svg.append(line);
    const tip = element('button', label, `axis-tip axis-${axis}${sign < 0 ? ' axis-minus' : ''}`);
    $prop(tip, 'title', $live(() => `${cameraViews[index][0]} (${number(index + 1)})`));
    $attr(tip, 'aria-label', cameraViews[index][0]);
    bind(tip, `view${index}`); widget.append(tip);
    return {axis, sign, line, tip};
  });
  viewport.append(widget);
  const q = new T.Quaternion(), p = new T.Vector3();
  return quaternion => {
    q.copy(quaternion).invert();
    for (const {axis, sign, line, tip} of tips) {
      p.set(0, 0, 0).setComponent(axis, sign).applyQuaternion(q);
      const x = 39 + 27 * p.x, y = 39 - 27 * p.y;
      line.setAttribute('x2', x); line.setAttribute('y2', y);
      tip.style.left = `${x}px`; tip.style.top = `${y}px`; tip.style.zIndex = String(2 + Math.round((p.z + 1) * 5));
      line.style.opacity = tip.style.opacity = p.z < -.15 ? '.51' : '1';
    }
  };
}

// What the redraw leaves out, as the exporter reported it.
const effectLimits = {
  lit: $t('effect_limit_lit'), time: $t('effect_limit_time'), dynamic_parameter: $t('effect_limit_parameters'),
  scene_color: $t('effect_limit_distortion'), scene_depth: $t('effect_limit_depth'), flipbook_texture: $t('effect_limit_graph'),
  blend_mode: $t('effect_limit_blend'), no_color: $t('effect_limit_graph'), empty_bake: $t('effect_limit_graph'),
  renderer_not_recorded: $t('effect_limit_renderer'), ribbon_shape: $t('effect_limit_ribbon'),
};
const rendererNames = {sprite: $t('effect_sprites'), mesh: $t('effect_meshes'), ribbon: $t('effect_ribbons')};

function effectControls(host, viewer, effect, notify, notes) {
  const menu = details('', host, 'viewer-popover emitter-detail');
  setIconButton(menu.firstChild, 'checkList', $t('emitters')).setAttribute('role', 'button');
  const list = element('div', '', 'viewer-popover-body'); menu.append(list);
  effect.emitters.forEach((emitter, index) => {
    const types = [...new Set(effect.recording.emitters[index].renderers.map(item => item.type))];
    const control = settingSwitch(list, emitter.name, true, on => viewer.setEmitter(index, on));
    $prop(control.parentElement, 'title', joined(types.map(type => rendererNames[type]), ', '));
  });
  const {materials, notes: remarks = [], emitters} = effect.recording;
  const limits = new Set([...[...materials, ...emitters.flatMap(item => item.renderers)].flatMap(item => item.notes ?? []), ...remarks.map(item => item.note)]
    .map(note => effectLimits[note]).filter(Boolean));
  if (limits.size) {
    list.append(element('p', $t('effect_redraw_differs'), 'dimension'));
    for (const limit of limits) list.append(element('p', limit, 'dimension'));
  }
  let reference;
  if (effect.hasReference) {
    reference = setIconButton(button('', () => viewer.setReference(reference.getAttribute('aria-pressed') !== 'true')
      .catch(error => notify(errorText(error), true))), 'image', $t('effect_engine_clip'), $t('effect_engine_clip_hint'));
    reference.setAttribute('aria-pressed', 'false'); host.append(reference);
  }
  const hud = element('span', '', 'effect-hud'); notes.prepend(hud);
  let last;
  return {
    showFrame(frame, frames, count) {
      const key = `${frame}/${count}`;
      if (key !== last) { last = key; $text(hud, $t('effect_frame_particles', {p1: frame, p2: frames, p3: count})); }
    },
    showReference: on => reference?.setAttribute('aria-pressed', String(on)),
  };
}

export function mountViewerControls(host, viewer, file, asset, {overlay, expand, notify, bind, clips, T, canToggleSkeleton, effect}) {
  const overlayActions = element('div', '', 'overlay-buttons');
  const grow = setIconButton(button(), 'expand', $t('enlarge'), $t('enlarge_f'));
  bind(grow, 'large', {expand: () => expand(grow)});
  const fit = setIconButton(button(), 'fit', $t('fit_to_view'), $t('fit_to_view_shift_f'));
  const reset = setIconButton(button(), 'reset', $t('reset_view'), $t('reset_view_home'));
  bind(fit, 'fit'); bind(reset, 'reset');
  overlayActions.append(grow, fit, reset); overlay.append(overlayActions);
  const notes = element('div', '', 'stage-notes'), hud = element('span', '', 'grid-hud'); notes.append(hud); overlay.append(notes);
  const bearing = orientation(T, overlay, bind);
  const wireSplit = element('div', '', 'segmented wire-split');
  wireSplit.setAttribute('role', 'group');
  $attr(wireSplit, 'aria-label', $t('show_wireframe'));
  const wireMode = setIconButton(button('', () => {
    paintSegment(view, 'Wireframe');
    wireMode.setAttribute('aria-pressed', 'true');
    viewer.setMode('Wireframe');
  }), 'wire', $t('wireframe'));
  wireMode.setAttribute('aria-pressed', 'false');
  wireSplit.append(wireMode);
  const surfaces = effect ? document.createDocumentFragment() : host;
  surfaces.append(wireSplit);
  const wireDetail = details('', wireSplit, 'viewer-popover wire-detail');
  const wireToggle = setIconButton(wireDetail.firstChild, 'chevron', $t('wireframe_settings'));
  wireToggle.setAttribute('role', 'button');
  const wireOptions = element('div', '', 'actions viewer-popover-body');
  wireDetail.append(wireOptions);
  const xRay = setIconButton(button('', () => {
    const on = xRay.getAttribute('aria-pressed') !== 'true';
    xRay.setAttribute('aria-pressed', String(on)); viewer.setWireXRay(on);
  }), 'xray', 'X-Ray', $t('x_ray_show_hidden_edges'));
  xRay.setAttribute('aria-pressed', 'false');
  wireOptions.append(xRay);
  const edges = segmented(wireOptions, $t('wireframe_edges'), [
    [$t('outlines_and_quads'), 'quad', 'square'], [$t('all_triangle_edges'), 'tris', 'solid'],
  ], 'quad', value => viewer.setWireTopology(value === 'tris'));
  $prop(edges.firstElementChild, 'title', $t('outlines_and_quads_show_outlines_and_edges'));
  $prop(edges.lastElementChild, 'title', $t('all_triangle_edges_show_every_edge_of'));
  const view = segmented(surfaces, $t('3d_display_mode'), [
    [$t('unlit'), 'Unlit', 'bulbOff'], [$t('lit'), 'Lit', 'bulb'],
    [$t('normals'), 'Normals', 'normal'], ['UV', 'UV Checker', 'checker'],
  ], 'Lit', value => {
    wireMode.setAttribute('aria-pressed', 'false');
    viewer.setMode(value);
  });
  // The UV button also toggles itself off, closing the UV view.
  const uvButton = view.lastElementChild, selectUv = uvButton.onclick;
  $prop(uvButton, 'title', $t('uv_layout_and_checker'));
  uvButton.onclick = () => {
    if (uvButton.getAttribute('aria-pressed') === 'true') view.querySelector('[data-value=Lit]').click();
    else selectUv();
  };
  let showFrame = () => {}, showReference = () => {};
  if (effect) ({showFrame, showReference} = effectControls(host, viewer, effect, notify, notes));
  if (canToggleSkeleton) {
    const skeleton = setIconButton(button('', () => {
      const on = skeleton.getAttribute('aria-pressed') !== 'true';
      skeleton.setAttribute('aria-pressed', String(on)); viewer.setSkeleton(on);
    }), 'bone', $t('show_skeleton'));
    skeleton.setAttribute('aria-pressed', 'false');
    host.append(skeleton);
  }
  segmented(host, $t('environment'), [[$t('none'), 'none', 'none'], [$t('day'), 'day', 'sun'], [$t('sunset'), 'sunset', 'sunset'], [$t('night'), 'night', 'moon']], 'none', viewer.setSky);
  const guides = element('div', '', 'segmented'); guides.setAttribute('role', 'group'); $attr(guides, 'aria-label', $t('guides'));
  const grid = setIconButton(button('', () => {
    const on = grid.getAttribute('aria-pressed') !== 'true';
    grid.setAttribute('aria-pressed', String(on));
    hud.hidden = !on;
    viewer.setOverlay('grid', on);
  }), 'grid', $t('floor_grid'));
  grid.setAttribute('aria-pressed', 'true');
  const human = setIconButton(button('', () => {
    const on = human.getAttribute('aria-pressed') !== 'true'; human.setAttribute('aria-pressed', String(on)); viewer.setOverlay('human', on);
  }), 'person', $t('180_cm_person_for_scale'));
  human.setAttribute('aria-pressed', 'false'); guides.append(grid, human); host.append(guides);

  const advanced = details('', overlayActions, 'viewer-popover viewer-settings');
  setIconButton(advanced.firstChild, 'settings', $t('advanced_3d_settings')).setAttribute('role', 'button');
  const panel = element('div', '', 'viewer-popover-body viewer-settings-panel'); advanced.append(panel);
  const screen = settingSection(panel, $t('preview'));
  settingChoices(screen, $t('quality'), [[$t('lightweight'), 'light'], [$t('detailed'), 'detail']], 'light', viewer.setQuality);
  const turn = settingSwitch(screen, $t('auto_rotate'), false, viewer.turntable);
  const diagnostic = element('p', '', 'dimension');
  screen.append(diagnostic);

  const lighting = settingSection(panel, $t('lighting_and_background'));
  const lightPreset = settingChoices(lighting, $t('lighting'),
    [[$t('standard_lighting'), 'studio'], [$t('bright_lighting'), 'bright'], [$t('silhouette'), 'silhouette']], 'studio', viewer.setLight);
  const backdrop = settingChoices(lighting, $t('background'),
    [[$t('theme'), 'theme'], [$t('light_backdrop'), 'bright'], [$t('dark_backdrop'), 'dark'], [$t('transparent'), 'checker']], 'theme', viewer.setBackground);
  const hdr = asset.files.filter(item => item.ext === '.hdr');
  const settings = {...hdrDefaults, rotation: T.MathUtils.degToRad(hdrDefaults.rotation)};
  function chooseHDR() { viewer.setHDR(hdrOn.checked, hdr.find(item => item.path === source.value)); }
  const hdrOn = settingSwitch(lighting, $t('use_hdr'), false, chooseHDR);
  lighting.append(element('p', $t('hdr_affects_light_and_background'), 'dimension'));
  const source = select($t('hdr_environment'), [[$t('default_indoor_hdr'), ''],
    ...hdr.map(item => [item.path.slice(asset.folder.length + 1), item.path])], lighting, () => {
    hdrOn.checked = true;
    chooseHDR();
  });
  source.parentElement.classList.add('viewer-setting');
  for (const [label, key, max, step, format] of [
    [$t('light_intensity'), 'intensity', 4, .05, value => $live(() => `${multiplier.format(value)}×`)],
    [$t('environment_rotation'), 'rotation', 360, 1, value => $live(() => `${number(value)}°`)],
    [$t('background_blur'), 'blur', 1, .05, percent.format],
    [$t('background_brightness'), 'brightness', 4, .05, value => $live(() => `${multiplier.format(value)}×`)],
  ]) settingRange(lighting, label, hdrDefaults[key], max, step, format, value => {
    settings[key] = key === 'rotation' ? T.MathUtils.degToRad(value) : value;
    viewer.setHDRSettings(settings);
  });
  const hdrNote = element('p', '', 'dimension'); hdrNote.role = 'status'; lighting.append(hdrNote);

  const measure = settingSection(panel, $t('floor_and_dimensions'));
  settingSwitch(measure, $t('show_floor'), false, on => viewer.setOverlay('floor', on));
  settingSwitch(measure, $t('show_bounding_box'), false, on => viewer.setOverlay('bounds', on));
  settingChoices(measure, $t('units'), [[$t('auto'), 'auto'], ['cm', 'cm'], ['m', 'm']], 'auto', viewer.setUnit);
  const measurements = element('p', '', 'dimension'); measure.append(measurements);

  let syncTime = () => {}, syncPlay = () => {}, pickClip;
  if (clips.length) {
    const bar = element('div', '', 'stage-group clip-group'); bar.dataset.clip = ''; bar.tabIndex = 0;
    const transport = row(), animation = settingSection(panel, $t('animation')); bar.append(transport);
    let looping = true, rate = 1;
    const play = setIconButton(button(), 'play', $t('play_clip'), $t('play_clip_space'));
    bind(play, 'play', {play: viewer.toggleClip}); transport.append(play);
    const names = select('', clips.map((clip, i) => [$live(() => `${clip.name || $t('unnamed_2')} (${numberFormat().format(i + 1)})`), i]), transport,
      index => { newChoice(names); viewer.clipSelect(Number(index), {loop: looping, speed: rate}); });
    const place = element('span'); names.before(place); place.append(names); place.parentElement.classList.add('long-choice');
    newChoice(names);
    $attr(names, 'aria-label', $t('animation_clip'));
    pickClip = index => { if (names.value !== String(index)) { names.value = index; names.onchange(); } };
    settingSwitch(animation, $t('loop_playback'), true, on => { looping = on; viewer.clipLoop(on); });
    settingChoices(animation, $t('speed'), [['0.5×', .5], ['1×', 1], ['2×', 2]], 1,
      value => { rate = value; viewer.clipSpeed(rate); });
    const scrub = slider('', 0, 1, .001, transport, time => viewer.seek(time)); $attr(scrub, 'aria-label', $t('seek_in_clip'));
    scrub.onpointerdown = viewer.beginSeek; scrub.onlostpointercapture = viewer.endSeek;
    scrub.onpointerup = scrub.onpointercancel = viewer.endSeek;
    const time = element('output'); transport.append(time); overlay.append(bar);
    syncTime = (now, total) => {
      scrub.max = total; scrub.value = now;
      $prop(time, 'value', $live(() => `${clipSeconds.format(now)}/${clipSeconds.format(total)}s`));
    };
    syncPlay = on => {
      const label = on ? $t('pause_clip') : $t('play_clip');
      setIconButton(play, on ? 'pause' : 'play', label, $t(on ? 'pause_clip_space' : 'play_clip_space'));
    };
  }
  const tail = element('div', '', 'stage-tail'); host.append(tail);
  const capture = details('', tail, 'viewer-popover capture-menu'); capture.dataset.capture = '';
  setIconButton(capture.firstChild, 'camera', $t('capture_png'));
  const captureBody = element('div', '', 'viewer-popover-body'), captureTools = row(); capture.append(captureBody); captureBody.append(captureTools);
  const scale = select($t('resolution'), [['1×', 1], ['2×', 2]], captureTools);
  const crop = select($t('crop'), [[$t('all'), 'all'], ['1:1', 'square'], ['16:9', 'wide']], captureTools);
  const bg = checkbox($t('include_background'), true, captureTools), helpers = checkbox($t('include_helpers'), false, captureTools);
  const create = () => viewer.png({scale: Number(scale.value), crop: crop.value, includeBackground: bg.checked, includeHelpers: helpers.checked});
  captureTools.append(setIconButton(button('', async () => {
    try { downloadBlob(await create(), `${file.name.replace(/\.[^.]+$/, '')}-preview.png`); notify($t('png_downloaded')); }
    catch (error) { notify(errorText(error), true); }
  }), 'download', $t('download_png')));
  if (window.ClipboardItem && navigator.clipboard?.write && ClipboardItem.supports?.('image/png') !== false) {
    captureTools.append(setIconButton(button('', async () => {
      try { await navigator.clipboard.write([new ClipboardItem({'image/png': create()})]); notify($t('png_copied')); }
      catch { notify($t('could_not_copy_the_png_download_it'), true); }
    }), 'copy', $t('copy_png')));
  }
  tail.append(element('span', file.ext.toUpperCase(), 'format-pill'));
  return {
    measure(text, source, known) { $text(measurements, text); $prop(measurements, 'title', source); human.disabled = !known; $prop(human, 'title', known ? $t('180_cm_person_for_scale') : $t('180_cm_person_for_scale_set_units')); },
    hdrStatus(text) { $text(hdrNote, text); },
    environment(on) { lightPreset(on); backdrop(on); },
    diagnostic(text) { $text(diagnostic, text); },
    gridSize(value) { $text(hud, $t('grid_cell_size', {p1: value})); },
    bearing, turntable(on) { turn.checked = on; }, clipTime: syncTime, playing: syncPlay, pickClip,
    effectFrame: showFrame, reference: showReference,
  };
}
