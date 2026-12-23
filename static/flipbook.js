import {t as $t, text as $text, attr as $attr} from './i18n.js';
import {setIconButton} from './actions-menu.js';

const store = 'asset-hub-flipbooks', limits = {columns: 64, rows: 64, count: 4096, fps: 120};
const whole = (value, most, fallback) => Number.isInteger(value) && value > 0 && value <= most ? value : fallback;

// The grid a sprite sheet most likely has. `sure` means the name says so and the picture divides evenly.
export function guessFlipbook(name, width, height) {
  const stem = name.replace(/\.[^.]+$/, '');
  const fps = whole(Number(/(?:^|[^a-z0-9])(\d{1,3})fps/i.exec(stem)?.[1]), limits.fps, 30);
  for (const [, a, b] of stem.matchAll(/(?<!\d)(\d{1,2})x(\d{1,2})(?!\d)/gi)) {
    const columns = Number(a), rows = Number(b);
    if (!columns || !rows || columns * rows < 2 || columns > limits.columns || rows > limits.rows) continue;
    if (width % columns || height % rows || width / columns < 24 || height / rows < 24) continue;
    const said = Number(/(?:^|[^a-z0-9])(\d{1,4})(?:f|frames?)(?![a-z0-9])/i.exec(stem)?.[1]);
    return {columns, rows, count: whole(said, columns * rows, columns * rows), fps, sure: true};
  }
  const long = Math.max(width, height), short = Math.min(width, height), strip = long / short;
  if (Number.isInteger(strip) && strip > 1 && strip <= limits.columns) {
    return {columns: width > height ? strip : 1, rows: width > height ? 1 : strip, count: strip, fps, sure: false};
  }
  const side = [8, 6, 5, 4, 3, 2].find(n => width % n === 0 && height % n === 0 && short / n >= 64) ?? 1;
  return {columns: side, rows: side, count: side * side, fps, sure: false};
}

// Whether the file moves by itself, read from its first bytes: such a picture plays on its own and is no sheet.
// A PNG whose picture data starts later than these bytes may still hold an animation, so it counts as one.
export function isAnimated(bytes) {
  const text = (from, to) => String.fromCharCode(...bytes.subarray(from, to));
  if (text(0, 3) === 'GIF' || text(4, 12) === 'ftypavis') return true;
  if (text(0, 4) === 'RIFF' && text(8, 16) === 'WEBPVP8X') return Boolean(bytes[20] & 2);
  if (text(1, 4) !== 'PNG') return false;
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.length);
  for (let at = 8; at + 8 <= bytes.length; at += 12 + view.getUint32(at)) {
    const kind = text(at + 4, at + 8);
    if (kind === 'IDAT' || kind === 'acTL') return kind === 'acTL';
  }
  return true;
}
export async function canBeSheet(url, signal) {
  const response = await fetch(url, {signal, headers: {Range: 'bytes=0-65535'}});
  return response.ok && !isAnimated(new Uint8Array(await response.arrayBuffer()));
}

function remembered() {
  try {
    const value = JSON.parse(localStorage.getItem(store));
    return value && typeof value === 'object' && !Array.isArray(value) ? value : {};
  } catch { return {}; }
}
function remember(path, settings) {
  const {[path]: _, ...rest} = remembered();
  const rows = Object.entries({...rest, [path]: settings}).slice(-500);
  try { localStorage.setItem(store, JSON.stringify(Object.fromEntries(rows))); } catch { /* A full or blocked store only forgets. */ }
}

// Plays a sheet frame by frame in place of the picture. `changed` runs when the shown size changes.
export function mountFlipbook({el, button, sheet, img, file, overlay, changed}) {
  const saved = remembered()[file.path], guess = guessFlipbook(file.name, img.naturalWidth, img.naturalHeight);
  const settings = {
    columns: whole(saved?.columns, limits.columns, guess.columns), rows: whole(saved?.rows, limits.rows, guess.rows),
    count: whole(saved?.count, limits.count, guess.count), fps: whole(saved?.fps, limits.fps, guess.fps),
    on: saved?.on ?? guess.sure, loop: saved?.loop !== false, blend: saved?.blend === 'add' ? 'add' : 'normal',
    background: ['checker', 'dark', 'light'].includes(saved?.background) ? saved.background : 'checker',
  };
  const canvas = el('canvas', 'flipbook-frame'), ctx = canvas.getContext('2d');
  const bar = el('div', 'clip-group flipbook-bar'), row = el('div', 'actions viewer-row');
  let frame = 0, clock = 0, last = 0, tick = 0, playing = false;

  const save = () => remember(file.path, settings);
  function draw() {
    const {width, height} = canvas;
    ctx.clearRect(0, 0, width, height);
    ctx.drawImage(img, frame % settings.columns * width, Math.floor(frame / settings.columns) * height, width, height, 0, 0, width, height);
    scrub.value = frame; $text(readout, `${frame + 1} / ${settings.count}`);
  }
  function show(next) { frame = Math.min(settings.count - 1, Math.max(0, next)); draw(); }
  function step(now) {
    if (!playing) return;
    clock += Math.min(250, now - last); last = now;
    const due = Math.floor(clock * settings.fps / 1000);
    if (due) {
      clock -= due * 1000 / settings.fps;
      const next = frame + due;
      if (next < settings.count) show(next);
      else if (settings.loop) show(next % settings.count);
      else { show(settings.count - 1); play(false); return; }
    }
    tick = requestAnimationFrame(step);
  }
  function play(on) {
    cancelAnimationFrame(tick); playing = on;
    setIconButton(playButton, on ? 'pause' : 'play', on ? $t('pause') : $t('play'));
    if (!on) return;
    if (frame === settings.count - 1) show(0);
    clock = 0; last = performance.now(); tick = requestAnimationFrame(step);
  }
  function layout() {
    settings.count = Math.min(settings.count, settings.columns * settings.rows);
    canvas.width = Math.max(1, Math.floor(img.naturalWidth / settings.columns));
    canvas.height = Math.max(1, Math.floor(img.naturalHeight / settings.rows));
    fields.count.max = settings.columns * settings.rows; scrub.max = settings.count - 1;
    for (const [key, input] of Object.entries(fields)) input.value = settings[key];
    sheet.dataset.flipbook = settings.on ? settings.background : '';
    canvas.hidden = bar.hidden = !settings.on; img.hidden = settings.on;
    canvas.style.mixBlendMode = settings.blend === 'add' ? 'plus-lighter' : 'normal';
    if (settings.on) show(frame);
    changed();
  }

  const playButton = button('', () => play(!playing));
  const scrub = el('input'); scrub.type = 'range'; scrub.min = 0; scrub.step = 1; $attr(scrub, 'aria-label', $t('flipbook_frame'));
  scrub.oninput = () => { play(false); show(Number(scrub.value)); };
  const readout = el('output');
  const loop = setIconButton(button('', () => {
    settings.loop = !settings.loop; loop.setAttribute('aria-pressed', String(settings.loop)); save();
  }), 'refresh', $t('loop_playback'));
  loop.setAttribute('aria-pressed', String(settings.loop));
  const fields = {};
  const more = el('details', 'viewer-popover capture-menu'), summary = el('summary'), body = el('div', 'viewer-popover-body flipbook-settings');
  setIconButton(summary, 'settings', $t('flipbook_settings')); more.append(summary, body);
  for (const [key, label] of [['columns', $t('flipbook_columns')], ['rows', $t('flipbook_rows')], ['count', $t('flipbook_count')], ['fps', $t('flipbook_fps')]]) {
    const field = el('div', 'viewer-setting'), input = fields[key] = el('input'); $attr(input, 'aria-label', label);
    input.type = 'number'; input.min = 1; input.max = limits[key]; input.step = 1;
    input.onchange = () => {
      const full = settings.count === settings.columns * settings.rows;
      settings[key] = whole(Number(input.value), limits[key], settings[key]);
      // A sheet that was full stays full when its grid changes.
      if (full && (key === 'columns' || key === 'rows')) settings.count = settings.columns * settings.rows;
      layout(); save();
    };
    field.append(el('span', '', label), input); body.append(field);
  }
  for (const [key, label, choices] of [
    ['background', $t('background'), [['checker', $t('flipbook_checker')], ['dark', $t('flipbook_dark')], ['light', $t('flipbook_light')]]],
    ['blend', $t('flipbook_blend'), [['normal', $t('flipbook_blend_normal')], ['add', $t('flipbook_blend_add')]]],
  ]) {
    const field = el('div', 'viewer-setting'), group = el('div', 'segmented'); group.role = 'group'; $attr(group, 'aria-label', label);
    for (const [value, name] of choices) {
      const choice = button(name, () => {
        settings[key] = value;
        for (const item of group.children) item.setAttribute('aria-pressed', String(item === choice));
        layout(); save();
      });
      choice.setAttribute('aria-pressed', String(settings[key] === value)); group.append(choice);
    }
    field.append(el('span', '', label), group); body.append(field);
  }
  row.append(playButton, scrub, readout, loop, more); bar.append(row); bar.dataset.flipbook = '';
  sheet.append(canvas); overlay.append(bar);
  layout(); if (settings.on) play(true);

  return {
    get on() { return settings.on; }, get width() { return canvas.width; }, get height() { return canvas.height; },
    get frame() { return frame + 1; }, element: bar, toggle: () => play(!playing), pause: () => play(false),
    setOn(on) { settings.on = on; play(on); layout(); save(); },
    // The frame as it looks on the stage, for drawing on.
    async picture() {
      const copy = el('canvas'), at = copy.getContext('2d'); copy.width = canvas.width; copy.height = canvas.height;
      if (settings.background !== 'checker' || settings.blend === 'add') {
        at.fillStyle = settings.background === 'light' ? '#d9dce3' : settings.background === 'dark' ? '#0c0e12' : '#30343f';
        at.fillRect(0, 0, copy.width, copy.height);
      }
      if (settings.blend === 'add') at.globalCompositeOperation = 'lighter';
      at.drawImage(canvas, 0, 0);
      return new Promise(resolve => copy.toBlob(resolve, 'image/png'));
    },
    close() { cancelAnimationFrame(tick); playing = false; canvas.remove(); bar.remove(); },
  };
}
