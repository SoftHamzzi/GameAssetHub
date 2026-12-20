import {downloadBlob} from './download.js';

export const cameraViews = [
  ['Front +Z', [0, 0, 1]], ['Back −Z', [0, 0, -1]], ['Left −X', [-1, 0, 0]],
  ['Right +X', [1, 0, 0]], ['Top +Y', [0, 1, 1e-6]], ['Bottom −Y', [0, -1, 1e-6]], ['Iso', [1, .7, 1]],
];
function element(tag, text, cls) {
  const node = document.createElement(tag); if (text) node.textContent = text; if (cls) node.className = cls; return node;
}
function button(text, fn) {
  const node = element('button', text); node.type = 'button'; node.onclick = fn; return node;
}
function row() { return element('div', '', 'actions viewer-row'); }
function field(text, control, host) {
  const label = element('label', text); label.append(control); host.append(label); return control;
}
function select(label, choices, host, change) {
  const node = element('select'); node.append(...choices.map(([name, value]) => new Option(name, value)));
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
function segmented(host, label, choices, selected, change) {
  const group = element('div', '', 'stage-group'), top = element('small', label), strip = element('div', '', 'segmented');
  group.append(top, strip); host.append(group);
  function paint(value) {
    for (const control of strip.querySelectorAll('button[data-value]')) control.setAttribute('aria-pressed', String(control.dataset.value === value));
  }
  for (const [name, value] of choices) {
    const control = button(name, () => { paint(value); change(value); }); control.dataset.value = value; strip.append(control);
  }
  paint(selected); return strip;
}

function orientation(T, viewport, bind) {
  const widget = element('div', '', 'axis-gizmo'); widget.setAttribute('aria-label', 'XYZ 방향');
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); svg.setAttribute('viewBox', '0 0 78 78');
  svg.setAttribute('aria-hidden', 'true'); widget.append(svg);
  const arrows = [[3, 0, 1, 'X'], [2, 0, -1, 'x'], [4, 1, 1, 'Y'], [5, 1, -1, 'y'], [0, 2, 1, 'Z'], [1, 2, -1, 'z']];
  const tips = arrows.map(([index, axis, sign, label]) => {
    const line = document.createElementNS(svg.namespaceURI, 'line'); line.classList.add(`axis-${axis}`);
    line.setAttribute('x1', 39); line.setAttribute('y1', 39); svg.append(line);
    const tip = element('button', label, `axis-tip axis-${axis}${sign < 0 ? ' axis-minus' : ''}`);
    tip.title = `${cameraViews[index][0]} (${index + 1})`; tip.setAttribute('aria-label', cameraViews[index][0]);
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

export function mountViewerControls(host, viewer, file, asset, {overlay, expand, notify, bind, clips, T, canToggleSkeleton}) {
  const overlayActions = element('div', '', 'overlay-buttons');
  const grow = button('⛶'); grow.title = '크게 보기 (F)'; grow.setAttribute('aria-label', '크게 보기');
  bind(grow, 'large', {expand: () => expand(grow)}); grow.dataset.expandModel = '';
  const fit = button('⌖'), reset = button('↺');
  fit.title = '화면 맞춤 (Shift+F)'; reset.title = '초기화 (Home)';
  fit.setAttribute('aria-label', '화면 맞춤'); reset.setAttribute('aria-label', '초기화'); bind(fit, 'fit'); bind(reset, 'reset');
  overlayActions.append(grow, fit, reset); overlay.append(overlayActions);
  const statsHud = element('div', '', 'stats-hud'); statsHud.hidden = true; overlay.append(statsHud);
  const hud = element('span', '', 'grid-hud'); overlay.append(hud);
  const bearing = orientation(T, overlay, bind);
  const view = segmented(host, 'VIEW', ['Unlit', 'Wireframe', 'Lit', 'Normals', 'UV'].map(name => [name, name === 'UV' ? 'UV Checker' : name]), 'Lit', mode => {
    wire.parentElement.hidden = mode !== 'Wireframe'; viewer.setMode(mode);
  });
  const wire = segmented(host, '와이어프레임', [['윤곽/사각', 'quad'], ['Tris 전체', 'tris']], 'quad',
    value => viewer.setWireTopology(value === 'tris'));
  wire.parentElement.hidden = true;
  wire.setAttribute('role', 'group'); wire.setAttribute('aria-label', '와이어프레임 설정');
  wire.firstElementChild.title = '윤곽과 1° 이상 꺾인 모서리 표시';
  wire.lastElementChild.title = '삼각형의 모든 모서리 표시';
  const xRay = button('X-Ray', () => {
    const on = xRay.getAttribute('aria-pressed') !== 'true';
    xRay.setAttribute('aria-pressed', String(on)); viewer.setWireXRay(on);
  });
  xRay.setAttribute('aria-pressed', 'false'); xRay.title = '가려진 모서리도 표시';
  wire.parentElement.classList.add('wireframe-controls'); wire.append(xRay);
  view.setAttribute('role', 'group'); view.setAttribute('aria-label', '3D 표시 모드');
  if (canToggleSkeleton) {
    const skeleton = button('뼈대', () => {
      const on = skeleton.getAttribute('aria-pressed') !== 'true';
      skeleton.setAttribute('aria-pressed', String(on)); viewer.setSkeleton(on);
    });
    skeleton.setAttribute('aria-pressed', 'false');
    skeleton.title = '메시에 가려진 뼈대도 표시';
    view.append(skeleton);
  }
  segmented(host, 'ENVIRONMENT', ['None', 'Day', 'Sunset', 'Night'].map(name => [name, name.toLowerCase()]), 'none', viewer.setSky);
  const grid = segmented(host, 'GRID', [['Off', 'off'], ['On', 'on']], 'on', value => {
    hud.hidden = value === 'off'; viewer.setOverlay('grid', value === 'on');
  });
  const human = button('180cm', () => {
    const on = human.getAttribute('aria-pressed') !== 'true'; human.setAttribute('aria-pressed', String(on)); viewer.setOverlay('human', on);
  }); human.setAttribute('aria-pressed', 'false'); grid.append(human);

  const advanced = details('⋯', overlayActions, 'viewer-popover');
  advanced.firstChild.title = '상세 3D 설정'; advanced.firstChild.setAttribute('aria-label', '상세 3D 설정');
  const panel = element('div', '', 'viewer-popover-body'); advanced.append(panel);
  const options = row(), diagnostics = row(), env = row(); panel.append(options, diagnostics, env);
  const turn = checkbox('턴테이블', false, options, viewer.turntable);
  select('품질', [['가볍게', 'light'], ['정밀', 'detail']], options, viewer.setQuality);
  select('조명', [['기본 스튜디오', 'studio'], ['밝은 재질검사', 'bright'], ['실루엣', 'silhouette'], ['환경광', 'environment']], options, viewer.setLight);
  select('배경', [['테마색', 'theme'], ['밝은색', 'bright'], ['어두운색', 'dark'], ['투명(격자)', 'checker'], ['환경 이미지', 'environment']], options, viewer.setBackground);
  checkbox('바닥', false, diagnostics, on => viewer.setOverlay('floor', on));
  checkbox('Bounds', false, diagnostics, on => viewer.setOverlay('bounds', on));
  select('단위', [['자동', 'auto'], ['cm', 'cm'], ['m', 'm']], diagnostics, viewer.setUnit);
  const measurements = element('p', '', 'dimension'), diagnostic = element('p', '', 'dimension');
  const hdrNote = element('p', '', 'dimension'), fallback = element('p', '', 'dimension');
  hdrNote.setAttribute('role', 'status'); panel.append(measurements, diagnostic, hdrNote, fallback);
  const hdr = asset.files.filter(item => item.ext === '.hdr');
  const settings = {intensity: 1, rotation: 0, blur: 0, brightness: 1};
  select('로컬 HDR', [[hdr.length ? '선택 안 함' : '이 애셋에 HDR 없음', ''],
    ...hdr.map(item => [item.path.slice(asset.folder.length + 1), item.path])], env,
  value => viewer.loadHDR(hdr.find(item => item.path === value)));
  for (const [label, key, max, step] of [
    ['환경광 세기', 'intensity', 4, .05], ['환경광 회전', 'rotation', 360, 1],
    ['배경 흐림', 'blur', 1, .05], ['배경 밝기', 'brightness', 4, .05],
  ]) slider(label, settings[key], max, step, env, value => {
    settings[key] = key === 'rotation' ? value * Math.PI / 180 : value; viewer.setHDRSettings(settings);
  });

  let syncTime = () => {}, syncPlay = () => {};
  if (clips.length) {
    const bar = element('div', '', 'stage-group clip-group'); bar.dataset.clip = ''; bar.tabIndex = 0;
    const transport = row(), settingsRow = row(); bar.append(element('small', 'ANIMATION'), transport); panel.append(settingsRow);
    let looping = true, rate = 1;
    const play = element('button', '▶'); play.setAttribute('aria-label', '클립 재생 / 정지'); bind(play, 'play', {play: viewer.toggleClip}); transport.append(play);
    select('', clips.map((clip, i) => [`${clip.name || '이름 없음'} (${i + 1})`, i]), transport,
      index => viewer.clipSelect(Number(index), {loop: looping, speed: rate})).setAttribute('aria-label', '애니메이션 클립');
    checkbox('반복', looping, settingsRow, value => { looping = value; viewer.clipLoop(value); });
    select('속도', [['0.5×', .5], ['1×', 1], ['2×', 2]], settingsRow, value => { rate = Number(value); viewer.clipSpeed(rate); }).value = 1;
    const scrub = slider('', 0, 1, .001, transport, time => viewer.seek(time)); scrub.setAttribute('aria-label', '클립 탐색');
    scrub.onpointerdown = viewer.beginSeek; scrub.onlostpointercapture = viewer.endSeek;
    scrub.onpointerup = scrub.onpointercancel = viewer.endSeek;
    const time = element('output'); transport.append(time); host.append(bar);
    syncTime = (now, total) => { scrub.max = total; scrub.value = now; time.value = `${now.toFixed(1)}/${total.toFixed(1)}s`; };
    syncPlay = on => { play.textContent = on ? 'Ⅱ' : '▶'; play.setAttribute('aria-pressed', String(on)); };
  }
  const tail = element('div', '', 'stage-tail'); host.append(tail);
  const capture = details('', tail, 'viewer-popover capture-menu'); capture.dataset.capture = '';
  capture.firstChild.innerHTML = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M3 8h4l2-3h6l2 3h4v11H3z"/><circle cx="12" cy="13" r="3"/></svg>';
  capture.firstChild.title = 'PNG 캡처'; capture.firstChild.setAttribute('aria-label', 'PNG 캡처');
  const captureBody = element('div', '', 'viewer-popover-body'), captureTools = row(); capture.append(captureBody); captureBody.append(captureTools);
  const scale = select('해상도', [['1×', 1], ['2×', 2]], captureTools);
  const crop = select('크롭', [['전체', 'all'], ['1:1', 'square'], ['16:9', 'wide']], captureTools);
  const bg = checkbox('배경 포함', true, captureTools), helpers = checkbox('도우미 포함', false, captureTools);
  const create = () => viewer.png({scale: Number(scale.value), crop: crop.value, includeBackground: bg.checked, includeHelpers: helpers.checked});
  captureTools.append(button('PNG 다운로드', async () => {
    try { downloadBlob(await create(), `${file.name.replace(/\.[^.]+$/, '')}-preview.png`); notify('PNG를 다운로드했습니다.'); }
    catch (error) { notify(error.message, true); }
  }));
  if (window.ClipboardItem && navigator.clipboard?.write && ClipboardItem.supports?.('image/png') !== false) {
    captureTools.append(button('PNG 복사', async () => {
      try { await navigator.clipboard.write([new ClipboardItem({'image/png': create()})]); notify('PNG를 복사했습니다.'); }
      catch { notify('PNG를 복사하지 못했습니다. 다운로드를 사용하세요.', true); }
    }));
  }
  tail.append(element('span', file.ext.toUpperCase(), 'format-pill'));
  return {
    measure(text, source, known) { measurements.textContent = text; measurements.title = source; human.disabled = !known; human.title = known ? '180cm 사람 기준' : '단위를 지정하면 사람 기준을 표시합니다.'; },
    hdrStatus(text) { hdrNote.textContent = text; },
    environment(on) { fallback.textContent = on ? '로컬 HDR 선택 없음 · 중립 조명 적용' : ''; },
    diagnostic(text) { diagnostic.textContent = text; },
    stats(text, title = '') { statsHud.textContent = text; statsHud.title = title; statsHud.hidden = !text; },
    gridSize(value) { hud.textContent = `Grid: 1 cell = ${value}`; },
    bearing, turntable(on) { turn.checked = on; }, clipTime: syncTime, playing: syncPlay,
  };
}
