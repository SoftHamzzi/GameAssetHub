// Example plugin: a preview for a file type the hub does not know, and a file menu action that saves a file.
// Format: https://github.com/aseprite/aseprite/blob/main/docs/ase-file-specs.md
const words = {
  play: {en: 'Play', ko: '재생', ja: '再生', zh: '播放'},
  pause: {en: 'Pause', ko: '일시정지', ja: '一時停止', zh: '暂停'},
  frame: {en: 'Frame', ko: '프레임', ja: 'フレーム', zh: '帧'},
  fit: {en: 'Fit', ko: '맞춤', ja: '全体表示', zh: '适合'},
  closer: {en: 'Zoom in', ko: '확대', ja: '拡大', zh: '放大'},
  farther: {en: 'Zoom out', ko: '축소', ja: '縮小', zh: '缩小'},
  tilemap: {en: 'Tilemap layers are not shown.', ko: '타일맵 레이어는 표시되지 않습니다.', ja: 'タイルマップレイヤーは表示されません。', zh: '不显示瓦片地图图层。'},
};
const blends = ['source-over', 'multiply', 'screen', 'overlay', 'darken', 'lighten', 'color-dodge', 'color-burn', 'hard-light',
  'soft-light', 'difference', 'exclusion', 'hue', 'saturation', 'color', 'luminosity', 'lighter'];

const MAX_PIXELS = 2 ** 27; // All cels together, 512 MB as shown pixels.

// Unpack no more than the cel's own size, whatever the file holds.
async function inflate(bytes, size) {
  const out = new Uint8Array(size), stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate'));
  let at = 0;
  for await (const part of stream) {
    if (at + part.length > size) throw new Error('The file is damaged');
    out.set(part, at); at += part.length;
  }
  if (at !== size) throw new Error('The file is damaged');
  return out;
}

function canvas(width, height) {
  const node = document.createElement('canvas');
  node.width = width; node.height = height;
  return node;
}

async function parse(buffer) {
  const view = new DataView(buffer), u8 = at => view.getUint8(at), u16 = at => view.getUint16(at, true),
    i16 = at => view.getInt16(at, true), u32 = at => view.getUint32(at, true);
  if (u16(4) !== 0xa5e0) throw new Error('This is not an Aseprite file');
  const sprite = {width: u16(8), height: u16(10), frames: [], layers: [], tilemap: false};
  const depth = u16(12) / 8, layerOpacity = u32(14) & 1, clear = u8(28), palette = new Uint8Array(1024), visible = [];
  if (![1, 2, 4].includes(depth)) throw new Error('This color depth is not supported');
  let modern = false, pixels = 0;
  for (let frame = 0, at = 128; frame < u16(6); frame++) {
    const cels = new Map(), end = at + u32(at);
    if (u16(at + 4) !== 0xf1fa) throw new Error('The file is damaged');
    sprite.frames.push({duration: u16(at + 8) || 100, cels});
    for (let left = u32(at + 12) || u16(at + 6), chunk = at + 16; left > 0; left--) {
      const type = u16(chunk + 4), data = chunk + 6, next = chunk + u32(chunk);
      if (next < data || next > end) throw new Error('The file is damaged');
      if (type === 0x2004) {
        const flags = u16(data), level = u16(data + 4);
        visible[level] = Boolean(flags & 1) && (level === 0 || visible[level - 1]);
        const shown = visible[level] && !(flags & 64);
        if (shown && u16(data + 2) === 2) sprite.tilemap = true;
        sprite.layers.push({shown, background: Boolean(flags & 8), blend: blends[u16(data + 10)] ?? 'source-over',
          opacity: layerOpacity ? u8(data + 12) / 255 : 1});
      } else if (type === 0x2019) {
        modern = true;
        for (let index = u32(data + 4), color = data + 20; index <= u32(data + 8); index++) {
          palette.set(new Uint8Array(buffer, color + 2, 4), index * 4);
          color += 6 + (u16(color) & 1 ? 2 + u16(color + 6) : 0);
        }
      } else if (type === 0x0004 && !modern) {
        for (let packet = 0, index = 0, color = data + 2; packet < u16(data); packet++) {
          index += u8(color);
          const count = u8(color + 1) || 256;
          color += 2;
          for (let step = 0; step < count; step++, index++, color += 3) palette.set([u8(color), u8(color + 1), u8(color + 2), 255], index * 4);
        }
      } else if (type === 0x2005) {
        const layer = u16(data), kind = u16(data + 7);
        const cel = {layer, x: i16(data + 2), y: i16(data + 4), opacity: u8(data + 6) / 255, z: i16(data + 9)};
        if (kind === 1) cel.image = sprite.frames[u16(data + 16)].cels.get(layer)?.image;
        else if (kind !== 3) {
          const packed = new Uint8Array(buffer, data + 20, next - data - 20), width = u16(data + 16), height = u16(data + 18);
          pixels += width * height;
          if (pixels > MAX_PIXELS) throw new Error('The sprite is too large to show');
          Object.assign(cel, {width, height, pixels: kind === 2 ? await inflate(packed, width * height * depth) : packed});
          // Drawn at once: a palette can change in a later frame.
          cel.image = picture(cel, depth, palette, sprite.layers[layer].background ? -1 : clear);
        }
        if (cel.image) cels.set(layer, cel);
      }
      chunk = next;
    }
    at = end;
  }
  return sprite;
}

function picture({width, height, pixels}, depth, palette, clear) {
  const image = new ImageData(width, height), out = image.data;
  if (depth === 4) out.set(pixels.subarray(0, out.length));
  else for (let index = 0; index < width * height; index++) {
    const value = pixels[index * depth];
    if (depth === 2) out.set([value, value, value, pixels[index * 2 + 1]], index * 4);
    else if (value !== clear) out.set(palette.subarray(value * 4, value * 4 + 4), index * 4);
  }
  const node = canvas(width, height);
  node.getContext('2d').putImageData(image, 0, 0);
  return node;
}

function draw(target, sprite, index, left = 0) {
  const layer = cel => sprite.layers[cel.layer], order = cel => cel.layer + cel.z;
  const cels = [...sprite.frames[index].cels.values()].filter(cel => layer(cel).shown)
    .sort((a, b) => order(a) - order(b) || a.z - b.z);
  target.save();
  target.beginPath(); target.rect(left, 0, sprite.width, sprite.height); target.clip();
  target.clearRect(left, 0, sprite.width, sprite.height);
  for (const cel of cels) {
    target.globalAlpha = cel.opacity * layer(cel).opacity;
    target.globalCompositeOperation = layer(cel).blend;
    target.drawImage(cel.image, left + cel.x, cel.y);
  }
  target.restore();
}

const read = async (hub, context) => parse(await hub.readFile(context.file));

export default {
  async viewer(hub, context) {
    const sprite = await read(hub, context), {width, height, frames} = sprite;
    const style = document.createElement('style');
    style.textContent = `
      body {display:flex;flex-direction:column}
      main {flex:1;min-height:0;overflow:auto;display:flex}
      canvas {margin:auto;flex:none;image-rendering:pixelated}
      footer {padding:6px 10px;border-top:1px solid var(--border)}
      input {flex:1;min-width:60px;padding:0}
      .checker {background:repeating-conic-gradient(#7f7f8a 0 25%,#9a9aa5 0 50%) 0 0/16px 16px}
      .dark {background:#101014} .light {background:#f4f4f6}`;
    const area = document.createElement('main'), bar = document.createElement('footer'), image = canvas(width, height);
    const target = image.getContext('2d'), label = document.createElement('span'), slider = document.createElement('input');
    let index = 0, playing = hub.settings.autoplay && frames.length > 1, timer, zoom = 0;

    function control(text, click, title = text) {
      const node = document.createElement('button');
      node.textContent = text; node.title = title; node.setAttribute('aria-label', title); node.onclick = click;
      return node;
    }
    const fitting = () => {
      const fit = Math.min(area.clientWidth / width, area.clientHeight / height) * .94;
      return fit > 1 ? Math.floor(fit) : fit;
    };
    function size() {
      const scale = zoom || fitting();
      image.style.width = `${width * scale}px`; image.style.height = `${height * scale}px`;
    }
    function show(next) {
      index = next; slider.value = index;
      label.textContent = `${index + 1} / ${frames.length} · ${width} × ${height}`;
      draw(target, sprite, index);
      clearTimeout(timer);
      if (playing) timer = setTimeout(() => show((index + 1) % frames.length), frames[index].duration);
    }
    function play(value) {
      playing = value;
      toggle.textContent = hub.text(playing ? words.pause : words.play);
      toggle.setAttribute('aria-label', toggle.textContent);
      show(index);
    }
    const toggle = control('', () => play(!playing), '');
    image.className = hub.settings.background;
    slider.type = 'range'; slider.min = 0; slider.max = frames.length - 1;
    slider.setAttribute('aria-label', hub.text(words.frame));
    slider.oninput = () => { index = slider.valueAsNumber; play(false); };
    const change = factor => { zoom = Math.max(.1, Math.min(64, (zoom || fitting()) * factor)); size(); };
    bar.className = 'row';
    if (frames.length > 1) bar.append(toggle, slider);
    bar.append(label, control('−', () => change(1 / 2), hub.text(words.farther)), control('+', () => change(2), hub.text(words.closer)),
      control(hub.text(words.fit), () => { zoom = 0; size(); }));
    if (sprite.tilemap) { const note = document.createElement('span'); note.className = 'warn'; note.textContent = hub.text(words.tilemap); bar.append(note); }
    area.append(image); document.head.append(style); document.body.append(area, bar);
    new ResizeObserver(size).observe(area);
    play(playing);
  },
  actions: {
    async sheet(hub, context) {
      const sprite = await read(hub, context), {width, height, frames} = sprite;
      const sheet = canvas(width * frames.length, height), target = sheet.getContext('2d');
      frames.forEach((frame, index) => draw(target, sprite, index, width * index));
      const png = await new Promise(resolve => sheet.toBlob(resolve));
      if (!png) throw new Error('The sheet is too large for this browser');
      const file = context.files.find(item => item.path === context.file);
      await hub.download(file.name.replace(/\.[^.]+$/, '') + '-sheet.png', png);
    },
  },
};
