import {t as $t, text as $text, attr as $attr, live as $live, number, joined} from './i18n.js';
import {boundedCanvas, downloadCanvasPNG} from './download.js';
import {setIconButton} from './actions-menu.js';

const channels = ['RGBA', 'R', 'G', 'B', 'A'];
const fileSizes = new WeakMap(), imageHeaders = new WeakMap();

export function imageHeaderLabel(file) {
  if (!file.path) return Promise.resolve('');
  if (!imageHeaders.has(file)) {
    const query = new URLSearchParams({path: file.path});
    if (file.version) query.set('version', file.version);
    imageHeaders.set(file, fetch('/api/image-info?' + query).then(response => response.ok ? response.json() : null)
      .then(data => {
        const header = data?.header;
        if (!header) return '';
        const colors = {0: $t('grayscale'), 2: 'RGB', 3: $t('indexed_color'), 4: $t('grayscale_alpha'), 6: 'RGBA'};
        const extra = header.format === 'PNG' ? $t('color_type', {p1: colors[header.color_type], p2: header.color_type}) :
          header.orientation ? $t('exif_orientation', {p1: header.orientation}) : '';
        return $t('original_header_px_bit', {p1: header.format, p2: header.width, p3: header.height, p4: header.bit_depth, p5: extra});
      }).catch(() => ''));
  }
  return imageHeaders.get(file);
}

export function imageTools(host, change, download) {
  const channel = document.createElement('select'); $attr(channel, 'aria-label', $t('image_channel'));
  channel.append(...channels.map(value => new Option(value)));
  const state = {channel: 'RGBA', tiles: false, solid: false};
  function toggle(label, key, icon) {
    const button = document.createElement('button'); button.type = 'button';
    if (icon) setIconButton(button, icon, label); else $text(button, label);
    button.setAttribute('aria-pressed', 'false');
    button.onclick = () => {
      state[key] = !state[key]; button.setAttribute('aria-pressed', String(state[key])); change(state);
    };
    return button;
  }
  channel.onchange = () => { state.channel = channel.value; change(state); };
  host.append(toggle($t('solid_background'), 'solid', 'solid'), channel, toggle($t('tile_3_3'), 'tiles', 'grid'));
  if (download) {
    Object.assign(state, {nearest: true, flip: false, bounds: false, brightness: 100, contrast: 100, padding: 0});
    function slider(key, label, min, max, unit) {
      const field = document.createElement('label'), input = document.createElement('input'), output = document.createElement('output');
      input.type = 'range'; input.min = min; input.max = max; input.value = state[key];
      function sync() { $text(output, `${state[key]}${unit}`); }
      input.oninput = () => { state[key] = Number(input.value); sync(); change(state); };
      sync(); field.append(`${label} `, input, output); return field;
    }
    const nearest = toggle($t('nearest_neighbor_zoom'), 'nearest'); nearest.setAttribute('aria-pressed', 'true');
    const save = setIconButton(document.createElement('button'), 'download', $t('download_adjusted_png'),
      $t('download_adjusted_png_only_green_channel_inversion')); save.type = 'button';
    save.onclick = async () => {
      save.disabled = true;
      try { await download(state); }
      finally { save.disabled = false; }
    };
    host.append(nearest, toggle($t('invert_green_channel_flip_g'), 'flip'), toggle($t('opaque_bounds'), 'bounds'),
      slider('brightness', $t('brightness'), 0, 200, '%'), slider('contrast', $t('contrast'), 0, 200, '%'),
      slider('padding', $t('padding'), 0, 128, ' px'), save);
  }
  return state;
}

function colorChanged(state) {
  return state.flip || state.brightness !== undefined && (state.brightness !== 100 || state.contrast !== 100);
}

function adjustPixels(pixels, state) {
  const brightness = state.brightness / 100, contrast = state.contrast / 100;
  for (let i = 0; i < pixels.length; i += 4) {
    if (!pixels[i + 3]) continue;
    pixels[i] = (pixels[i] * brightness - 128) * contrast + 128;
    pixels[i + 1] = ((state.flip ? 255 - pixels[i + 1] : pixels[i + 1]) * brightness - 128) * contrast + 128;
    pixels[i + 2] = (pixels[i + 2] * brightness - 128) * contrast + 128;
  }
}

function measureAlpha(pixels, width, firstRow, bounds) {
  for (let i = 0, y = firstRow; i < pixels.length; i += width * 4, y++) {
    let left = 0, right = width - 1;
    while (left < width && !pixels[i + left * 4 + 3]) left++;
    if (left === width) continue;
    while (!pixels[i + right * 4 + 3]) right--;
    bounds[0] = Math.min(bounds[0], left); bounds[1] = Math.min(bounds[1], y);
    bounds[2] = Math.max(bounds[2], right + 1); bounds[3] = y + 1;
  }
}

function bandHeight(width) { return Math.max(1, Math.floor(150_000 / width)); }

export async function downloadAdjusted(image, file, state, wanted) {
  const width = image.naturalWidth, height = image.naturalHeight, pad = state.padding;
  const canvas = boundedCanvas(width + 2 * pad, height + 2 * pad);
  try {
    const adjust = colorChanged(state);
    const ctx = canvas.getContext('2d', {willReadFrequently: Boolean(adjust)});
    ctx.drawImage(image, pad, pad);
    if (adjust) {
      const rows = bandHeight(width), settings = {...state};
      for (let y = 0; y < height; y += rows) {
        if (!wanted()) return;
        const strip = ctx.getImageData(pad, pad + y, width, Math.min(height - y, rows));
        adjustPixels(strip.data, settings); ctx.putImageData(strip, pad, pad + y);
        if (y + rows < height) await new Promise(requestAnimationFrame);
      }
    }
    if (wanted()) await downloadCanvasPNG(canvas, `${file.name.replace(/\.[^.]+$/, '')}_adjusted.png`);
  } finally { canvas.width = canvas.height = 0; }
}

function gcd(a, b) { while (b) [a, b] = [b, a % b]; return a; }
function imageMetadata(image, file, size) {
  const w = image.naturalWidth, h = image.naturalHeight, divisor = gcd(w, h);
  const ext = file.ext ?? /\.[^.]+$/.exec(file.name)?.[0] ?? '';
  return joined([
    $live(() => `${number(w)} × ${number(h)} px · ${number(w / divisor)}:${number(h / divisor)}`),
    ext.slice(1).toUpperCase(),
    Number.isFinite(size) ? $t('bytes', {p1: size}) : $t('file_size_unknown'),
  ].filter(Boolean), ' · ');
}

function describeImage(info, image, file, current) {
  let size = file.size ?? file.blob?.size, suffix = '', header = '';
  function describe(note = suffix) {
    suffix = note;
    $text(info, joined([imageMetadata(image, file, size), header, note].filter(Boolean), ' · '));
  }
  describe();
  imageHeaderLabel(file).then(label => { if (current()) { header = label; describe(); } });
  if (!Number.isFinite(size)) {
    if (!fileSizes.has(file)) fileSizes.set(file, fetch(image.currentSrc || image.src, {method: 'HEAD'}).then(response => {
      const length = response.headers.get('Content-Length');
      return response.ok && length !== null ? Number(length) : undefined;
    }).catch(() => undefined));
    fileSizes.get(file).then(value => { if (current()) { size = value; describe(); } });
  }
  return describe;
}

// All generated pixels live outside the editable canvas and never replace img.src.
export function imageInspection(sheet, image, {pixel, info, feedback}) {
  const output = info ?? feedback;
  const tiled = document.createElement('div'), grid = document.createElement('div');
  const boundsLine = document.createElement('div'), paddingLine = document.createElement('div');
  boundsLine.className = 'inspection-bounds'; paddingLine.className = 'inspection-padding';
  const preview = document.createElement('canvas');
  tiled.className = 'inspection-tiles'; grid.className = 'inspection-grid';
  tiled.setAttribute('aria-hidden', 'true'); grid.setAttribute('aria-hidden', 'true');
  tiled.append(preview); sheet.append(tiled, grid, boundsLine, paddingLine);
  let version = 0, idle = 0, job = 0, sampler, lastX = -1, lastY = -1, frame = 0, allocated;
  const defaultPixel = $t('inspect_pixels_at_1_1_or_higher');
  function leave() { lastX = lastY = -1; $text(pixel, ''); }
  function clear() {
    ++version; cancelAnimationFrame(job); cancelAnimationFrame(frame); clearTimeout(idle); frame = 0;
    delete image.dataset.inspectHidden; delete sheet.dataset.solid;
    grid.hidden = tiled.hidden = boundsLine.hidden = paddingLine.hidden = true;
    if (allocated && allocated !== preview) allocated.width = allocated.height = 0;
    preview.width = preview.height = 0; allocated = null;
    tiled.style.removeProperty('--tile-surface'); $text(output, ''); leave();
  }
  function update(state, file, enabled = true) {
    clear();
    if (!enabled || !image.naturalWidth || !file) return;
    sheet.dataset.solid = String(state.solid);
    const width = image.naturalWidth, height = image.naturalHeight;
    const ticket = version;
    const describe = info ? describeImage(info, image, file, () => ticket === version) : note => { $text(output, note); };
    if (state.padding) {
      paddingLine.style.inset = `-${state.padding}px`; paddingLine.hidden = false;
    }
    const factor = state.tiles ? 3 : 1;
    tiled.style.inset = factor === 3 ? '-100%' : '0';
    const channel = channels.indexOf(state.channel) - 1;
    const adjust = colorChanged(state), transformed = channel >= 0 || adjust;
    if (!transformed && state.tiles) {
      image.dataset.inspectHidden = '';
      tiled.style.setProperty('--tile-surface', `url(${JSON.stringify(image.currentSrc || image.src)})`);
      tiled.hidden = false;
    }
    if (!transformed && !state.bounds) return;
    const scale = Math.min(1, Math.sqrt(1_800_000 / (width * height * factor ** 2)), 4096 / (width * factor), 4096 / (height * factor));
    const w = Math.max(1, Math.floor(width * scale)), h = Math.max(1, Math.floor(height * scale));
    describe($t('calculating_preview'));
    job = requestAnimationFrame(() => { idle = setTimeout(() => {
      if (ticket !== version) return;
      try {
        const target = factor === 1 ? preview : document.createElement('canvas');
        target.width = w; target.height = h;
        const ctx = target.getContext('2d', {willReadFrequently: true});
        ctx.drawImage(image, 0, 0, w, h);
        // Process short bands so input and modal closing can interrupt a large preview.
        allocated = target;
        const bounds = state.bounds ? [w, h, -1, -1] : null;
        let y = 0;
        function band() {
          if (ticket !== version) return;
          try {
            const count = Math.min(h - y, bandHeight(w));
            const strip = ctx.getImageData(0, y, w, count);
            const bytes = strip.data;
            if (bounds) measureAlpha(bytes, w, y, bounds);
            if (adjust) adjustPixels(bytes, state);
            if (channel >= 0) for (let i = 0; i < bytes.length; i += 4) {
              bytes[i] = bytes[i + 1] = bytes[i + 2] = bytes[i + channel]; bytes[i + 3] = 255;
            }
            if (transformed) ctx.putImageData(strip, 0, y);
            y += count;
            if (y < h) { job = requestAnimationFrame(band); return; }
            if (transformed) {
              if (factor !== 1) {
                preview.width = w * factor; preview.height = h * factor;
                const output = preview.getContext('2d');
                output.fillStyle = output.createPattern(target, 'repeat'); output.fillRect(0, 0, preview.width, preview.height);
                target.width = target.height = 0;
              }
              tiled.hidden = false; image.dataset.inspectHidden = '';
            } else target.width = target.height = 0;
            allocated = null;
            let description = scale < 1 ? $t('scaled_down_inspect_pixels_at_original_size') : '';
            if (bounds && bounds[2] > 0) {
              const [left, top, right, bottom] = bounds;
              boundsLine.style.inset = `${top / h * 100}% ${(w - right) / w * 100}% ${(h - bottom) / h * 100}% ${left / w * 100}%`;
              boundsLine.hidden = false;
              const padding = [left * width / w, top * height / h, (w - right) * width / w, (h - bottom) * height / h];
              const note = $t('transparent_padding_left_top_right_bottom_px', {p1: padding.map(Math.round).join('/')});
              description = description ? $t('estimate', {p1: description, p2: note}) : note;
            } else if (bounds) description = scale < 1 ? $t('no_visible_pixels', {p1: description}) : $t('fully_transparent_image');
            describe(description);
          } catch { describe($t('could_not_display_the_preview')); }
        }
        band();
      } catch { describe($t('could_not_display_the_preview')); }
    }, 0); });
  }
  function captureLayers(state, ink = null) {
    return {display: !ink && !tiled.hidden && preview.width ? preview : image,
      tiles: !ink && !tiled.hidden && state.tiles, solid: !ink && state.solid, ink};
  }
  function zoom(scale, tiles, enabled = true, nearest = true) {
    grid.hidden = !enabled || scale < 8;
    grid.style.inset = tiles ? '-100%' : '0';
    grid.style.setProperty('--pixel-line', `${1 / scale}px`);
    sheet.dataset.pixelated = String(enabled && nearest && scale >= 1);
    if (!enabled || scale < 1) leave();
  }
  function hover(event, scale, tiles) {
    if (scale < 1 || !image.naturalWidth) { leave(); return; }
    const rect = sheet.getBoundingClientRect(), w = image.naturalWidth, h = image.naturalHeight;
    let x = Math.floor((event.clientX - rect.left) / scale), y = Math.floor((event.clientY - rect.top) / scale);
    const marginX = tiles ? w : 0, marginY = tiles ? h : 0;
    if (x < -marginX || y < -marginY || x >= w + marginX || y >= h + marginY) { leave(); return; }
    x = (x + w) % w; y = (y + h) % h;
    if (x === lastX && y === lastY) return;
    lastX = x; lastY = y;
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      if (lastX < 0) return;
      try {
        if (!sampler) {
          const sample = document.createElement('canvas'); sample.width = sample.height = 1;
          sampler = sample.getContext('2d', {willReadFrequently: true});
        }
        sampler.clearRect(0, 0, 1, 1);
        sampler.drawImage(image, lastX, lastY, 1, 1, 0, 0, 1, 1);
        $text(pixel, $t('x_y_rgba_browser_decoded_color', {p1: lastX, p2: lastY, p3: sampler.getImageData(0, 0, 1, 1).data.join(', ')}));
      } catch { $text(pixel, defaultPixel); }
    });
  }
  return {update, clear, zoom, hover, leave, captureLayers};
}
