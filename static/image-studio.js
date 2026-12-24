import {t as $t, text as $text, prop as $prop, MessageError as $MessageError, errorText} from './i18n.js';
import {downloadAdjusted, imageInspection, imageTools} from './image-inspect.js';
import {imageCrop} from './image-crop.js';
import {paintPictureNotes} from './review-round.js';
import {setIconButton} from './actions-menu.js';
import {fingers, newName} from './touch.js';

const $ = id => document.getElementById(`studio-${id}`);
const clamp = (n, min, max) => Math.min(max, Math.max(min, n));
const overwriteTypes = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp'};
const isStroke = tool => tool === 'b' || tool === 'e';

function area(a, b, margin) {
  return [Math.floor(Math.min(a.x, b.x) - margin), Math.floor(Math.min(a.y, b.y) - margin),
    Math.ceil(Math.max(a.x, b.x) + margin), Math.ceil(Math.max(a.y, b.y) + margin)];
}
function union(a, b) {
  return [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])];
}
function intersects(a, b) {
  return a[0] < b[2] && a[2] > b[0] && a[1] < b[3] && a[3] > b[1];
}
function extendStroke(path, point, previous) {
  // One filled shape per stroke: overlapping segments don't accumulate opacity.
  const {x, y, r} = point;
  path.moveTo(x + r, y); path.arc(x, y, r, 0, Math.PI * 2); path.closePath();
  if (!previous) return;
  const dx = x - previous.x, dy = y - previous.y, length = Math.hypot(dx, dy);
  if (!length) return;
  const nx = dy / length, ny = -dx / length, p = previous;
  path.moveTo(p.x + nx * p.r, p.y + ny * p.r);
  path.lineTo(x + nx * r, y + ny * r); path.lineTo(x - nx * r, y - ny * r);
  path.lineTo(p.x - nx * p.r, p.y - ny * p.r); path.closePath();
}

function render(ctx, command) {
  const {tool, color, opacity, size, start, end} = command;
  ctx.globalAlpha = opacity;
  ctx.globalCompositeOperation = tool === 'e' ? 'destination-out' : 'source-over';
  ctx.fillStyle = ctx.strokeStyle = color;
  ctx.lineWidth = size;
  if (isStroke(tool)) { ctx.fill(command.path); return; }
  ctx.beginPath();
  if (tool === 't') {
    const {left, top, w, h, padding, font, text} = command.note;
    ctx.roundRect(left, top, w, h, h / 2);
    ctx.fillStyle = '#111318'; ctx.fill();
    ctx.lineWidth = Math.min(2, h / 5); ctx.stroke();
    ctx.font = font; ctx.textBaseline = 'middle'; ctx.fillStyle = '#ffffff';
    ctx.fillText(text, left + padding, top + h / 2, w - padding * 2);
    return;
  }
  if (tool === 'a') {
    ctx.moveTo(start.x, start.y); ctx.lineTo(end.x, end.y);
    if (!command.straight) {
      const angle = Math.atan2(end.y - start.y, end.x - start.x);
      const head = Math.min(Math.hypot(end.x - start.x, end.y - start.y) * .45, Math.max(12, size * 4));
      ctx.moveTo(end.x - head * Math.cos(angle - .52), end.y - head * Math.sin(angle - .52));
      ctx.lineTo(end.x, end.y);
      ctx.lineTo(end.x - head * Math.cos(angle + .52), end.y - head * Math.sin(angle + .52));
    }
  } else if (tool === 'r') {
    ctx.rect(start.x, start.y, end.x - start.x, end.y - start.y);
  } else {
    ctx.ellipse((start.x + end.x) / 2, (start.y + end.y) / 2,
      Math.max(.5, Math.abs(end.x - start.x) / 2), Math.max(.5, Math.abs(end.y - start.y) / 2), 0, 0, 2 * Math.PI);
  }
  ctx.lineJoin = ctx.lineCap = 'round';
  ctx.stroke();
}

export function makeImageStudio({fileURL, compare, save, saved}) {
  const dialog = document.getElementById('image-studio');
  const view = $('viewport'), sheet = $('sheet'), base = $('base'), paint = $('paint'), cursor = $('cursor');
  const color = $('color'), size = $('size'), opacity = $('opacity'), note = $('note');
  const toolButtons = [...$('pens').querySelectorAll('[data-tool]')];
  let files = [], index = 0, assetId, objectURL, loaded = false, saving = false;
  let zoom = 1, x = 0, y = 0, fitted = true, drawing = false, tool = 'b', space = false, gesture;
  let history = [], step = 0, savedCommand = null, visibleFrom = 0, ctx, sampler;
  const current = () => files[index];
  const comparison = compare(() => loaded && !saving && current()?.path ? current() : null, () => files);
  $('compare').append(comparison.element);
  const inspect = imageInspection(sheet, base, {pixel: $('pixel'), feedback: $('inspection-feedback')});
  const inspection = imageTools($('inspect'), () => {
    inspect.update(inspection, current(), loaded && !drawing);
    if (fitted) fit(); else transform();
  }, async state => {
    const file = current();
    const wanted = () => dialog.open && loaded && !drawing && current() === file;
    if (!wanted()) return;
    try { await downloadAdjusted(base, file, state, wanted); }
    catch (error) { if (wanted()) status(errorText(error), true); }
  });
  const crop = imageCrop({
    view, image: base, select: $('crop'),
    ready: () => Boolean(assetId && loaded && !saving && !gesture),
    layers: () => inspect.captureLayers(inspection, drawing ? paint : null),
    receive(blob) {
      const file = current();
      const attachment = file.attachment ?? {kind: 'image_markup', source: file.path};
      open([{name: $t('area_sketch', {p1: file.name}), blob, attachment}], null, assetId, true, true);
    },
    error: text => status(text, true),
  });
  const dirty = () => (history[step - 1] ?? null) !== savedCommand;
  const status = (text = '', error = false) => {
    $text($('status'), text);
    $('status').dataset.error = error;
  };
  function transform() {
    sheet.style.transform = `translate(-50%, -50%) translate(${x}px, ${y}px) scale(${zoom})`;
    $text($('zoom'), loaded ? `${Number((100 * zoom).toPrecision(3))}%` : '');
    $('fit').setAttribute('aria-pressed', String(loaded && fitted));
    $('actual').setAttribute('aria-pressed', String(loaded && !fitted && zoom === 1));
    inspect.zoom(zoom, inspection.tiles, !drawing, inspection.nearest);
    cursor.hidden = true;
  }
  function fit() {
    if (!loaded) return;
    const tiles = inspection.tiles && !drawing ? 3 : 1;
    const pad = drawing ? 0 : inspection.padding * 2;
    zoom = Math.min(8, Math.max(1, view.clientWidth - 30) / Math.max(paint.width * tiles, paint.width + pad),
      Math.max(1, view.clientHeight - 30) / Math.max(paint.height * tiles, paint.height + pad));
    x = y = 0; fitted = true; transform();
  }
  new ResizeObserver(() => { if (dialog.open && fitted) fit(); }).observe(view);
  function pointerMode() {
    view.dataset.pointer = gesture?.pan ? 'panning' : !drawing || tool === 'v' || space ? 'pan' : tool === 't' ? 'text' : 'paint';
    cursor.hidden = true;
  }
  function refresh() {
    $('draw').setAttribute('aria-pressed', drawing);
    $('draw').disabled = !loaded || saving;
    const local = Boolean(current()?.blob), attachmentOnly = Boolean(current()?.attachment);
    $('tools').hidden = !drawing;
    $('inspect').hidden = !loaded || drawing;
    $('save').hidden = !drawing;
    $('markup').hidden = !assetId;
    $('version').hidden = $('overwrite').hidden = attachmentOnly;
    $('compare').hidden = local;
    $('crop').hidden = !assetId;
    $('note-field').hidden = tool !== 't';
    $text($('guide'), drawing ? $t('scroll_to_zoom_hold_space_or_the') : $t('scroll_to_zoom_drag_to_pan_esc'));
    $('close').disabled = saving;
    $('prev').disabled = saving || index === 0;
    $('next').disabled = saving || index >= files.length - 1;
    $('fit').disabled = $('actual').disabled = !loaded;
    comparison.sync();
    for (const button of toolButtons) button.setAttribute('aria-pressed', button.dataset.tool === tool);
    const busy = saving || !loaded || Boolean(gesture);
    $('undo').disabled = busy || step === 0;
    $('redo').disabled = busy || step === history.length;
    $('clear').disabled = busy || step === visibleFrom;
    $('markup').disabled = $('version').disabled = busy;
    const supported = !attachmentOnly && Boolean(overwriteTypes[current()?.ext]);
    $('overwrite').disabled = busy || !supported;
    $prop($('overwrite'), 'title', supported ? $t('replace_the_original_file') : $t('only_png_jpeg_and_webp_originals_can'));
    crop.refresh(); pointerMode();
  }
  function palette() {
    $('size-value').value = `${size.value} px`;
    $('opacity-value').value = `${opacity.value}%`;
    for (const button of $('swatches').children) button.setAttribute('aria-pressed', button.dataset.color === color.value);
  }
  function redraw(box = [0, 0, paint.width, paint.height], draft) {
    // Replay only the damaged pixels. History stores geometry, not full-resolution copies.
    const left = Math.max(0, box[0]), top = Math.max(0, box[1]);
    const w = Math.min(paint.width, box[2]) - left, h = Math.min(paint.height, box[3]) - top;
    if (!ctx || w <= 0 || h <= 0) return;
    ctx.save(); ctx.beginPath(); ctx.rect(left, top, w, h); ctx.clip();
    ctx.clearRect(left, top, w, h);
    for (let i = visibleFrom; i < step; i++) if (intersects(box, history[i].box)) render(ctx, history[i]);
    if (draft) render(ctx, draft);
    ctx.restore();
  }
  function setStep(value, box) {
    step = value;
    visibleFrom = step;
    while (visibleFrom && history[visibleFrom - 1].tool !== 'clear') visibleFrom--;
    redraw(box); refresh();
  }
  function commit(command, box = command.box) {
    history.length = step;
    history.push(command);
    setStep(step + 1, box);
  }
  function cancelGesture() {
    if (!gesture) return;
    const {id, command} = gesture;
    gesture = null;
    if (view.hasPointerCapture(id)) view.releasePointerCapture(id);
    if (command) redraw(command.box);
    refresh();
  }
  function mayDiscard() {
    return !saving && (!dirty() || window.confirm(String($t('you_have_an_unsaved_drawing_discard_your'))));
  }
  function resetLayer() {
    crop.reset(); cancelGesture(); inspect.clear();
    if (objectURL) { URL.revokeObjectURL(objectURL); objectURL = null; }
    ctx = null; paint.width = paint.height = 0;
    history = []; step = visibleFrom = 0; savedCommand = null;
    loaded = false; sheet.hidden = true;
  }
  function load() {
    resetLayer(); status(); message($t('loading_image'));
    const file = current();
    newName($('title'), file.name); $text($('resolution'), '');
    paintPictureNotes($('picture-note'), file.path);
    $text($('count'), `${index + 1} / ${files.length}`);
    if (file.blob) objectURL = URL.createObjectURL(file.blob);
    $prop(base, 'alt', file.name); base.src = objectURL ?? fileURL(file.path, file.version);
    refresh(); transform();
  }
  function message(text) { $text($('message'), text); $('message').hidden = !text; }
  base.onload = () => {
    if (!dialog.open) return;
    paint.width = base.naturalWidth; paint.height = base.naturalHeight;
    sheet.style.width = `${paint.width}px`; sheet.style.height = `${paint.height}px`;
    $text($('resolution'), `${paint.width} × ${paint.height} px`);
    loaded = true;
    if (drawing) ctx = paint.getContext('2d');
    inspect.update(inspection, current(), !drawing);
    sheet.hidden = false; message(''); refresh(); fit();
  };
  base.onerror = () => { if (dialog.open) message($t('could_not_load_the_image')); };
  function navigate(offset) {
    const next = index + offset;
    if (next < 0 || next >= files.length || !mayDiscard()) return;
    index = next; load();
  }
  function selectTool(next) { cancelGesture(); tool = next; refresh(); }
  function toggleDraw() {
    if (!loaded || saving) return;
    cancelGesture(); drawing = !drawing;
    if (drawing) ctx ??= paint.getContext('2d');
    inspect.update(inspection, current(), !drawing);
    if (fitted) fit(); else transform();
    refresh();
  }
  function pixel(event, bounds, width = Number(size.value)) {
    const r = width / 2 * (event.pointerType === 'pen' ? Math.max(.15, event.pressure) : 1);
    return {x: (event.clientX - bounds.left) / zoom, y: (event.clientY - bounds.top) / zoom, r};
  }
  function inside({x: px, y: py}) { return px >= 0 && py >= 0 && px < paint.width && py < paint.height; }
  function placeText(command) {
    const text = note.value.trim();
    if (!text) { note.focus(); status($t('enter_a_note_then_select_its_position')); return; }
    const h = Math.min(paint.height, Math.max(24, command.size * 1.8));
    const font = `600 ${Math.max(1, Math.floor(h * .62))}px "Malgun Gothic", system-ui, sans-serif`;
    const padding = Math.min(h * .45, paint.width / 4);
    ctx.font = font;
    const w = Math.min(paint.width, ctx.measureText(text).width + padding * 2);
    const left = clamp(command.start.x, 0, paint.width - w), top = clamp(command.start.y, 0, paint.height - h);
    command.note = {left, top, w, h, padding, font, text};
    command.box = area({x: left, y: top}, {x: left + w, y: top + h}, 3);
    commit(command); status();
  }
  function sample(point) {
    if (!sampler) {
      const canvas = document.createElement('canvas'); canvas.width = canvas.height = 1;
      sampler = canvas.getContext('2d', {willReadFrequently: true});
    }
    const u = Math.floor(point.x), v = Math.floor(point.y);
    sampler.clearRect(0, 0, 1, 1);
    sampler.drawImage(base, u, v, 1, 1, 0, 0, 1, 1);
    sampler.drawImage(paint, u, v, 1, 1, 0, 0, 1, 1);
    const [r, g, b, a] = sampler.getImageData(0, 0, 1, 1).data;
    if (!a) { status($t('this_pixel_is_transparent')); return; }
    color.value = '#' + [r, g, b].map(n => n.toString(16).padStart(2, '0')).join('');
    palette(); selectTool('b'); status($t('selected_color', {p1: color.value}));
  }
  view.onpointerdown = event => {
    if (!loaded || saving || gesture || ![0, 1].includes(event.button)) return;
    event.preventDefault();
    const id = event.pointerId;
    if (event.button === 1 || space || !drawing || tool === 'v') {
      gesture = {id, pan: true, x: event.clientX - x, y: event.clientY - y};
    } else {
      const p = pixel(event, sheet.getBoundingClientRect());
      if (!inside(p)) return;
      if (tool === 'i') { sample(p); return; }
      const command = {tool, start: p, end: p, size: Number(size.value), color: color.value, opacity: Number(opacity.value) / 100};
      if (tool === 't') { placeText(command); return; }
      if (isStroke(tool)) { command.path = new Path2D(); extendStroke(command.path, p); }
      command.box = area(p, p, command.size / 2 + 2);
      gesture = {id, command};
      if (command.path) redraw(command.box, command);
    }
    view.setPointerCapture(id); refresh();
  };
  function extend(event) {
    const command = gesture.command;
    const bounds = sheet.getBoundingClientRect();
    if (command.path) {
      let box;
      const events = event.getCoalescedEvents?.();
      for (const item of events?.length ? events : [event]) {
        const p = pixel(item, bounds, command.size);
        if (p.x === command.end.x && p.y === command.end.y) continue;
        if (event.type === 'pointerup' && item.pointerType === 'pen' && !item.pressure) p.r = command.end.r;
        const segment = area(command.end, p, Math.max(command.end.r, p.r) + 2);
        box = box ? union(box, segment) : segment;
        extendStroke(command.path, p, command.end); command.end = p;
      }
      if (box) { command.box = union(command.box, box); redraw(box, command); }
    } else {
      command.end = pixel(event, bounds, command.size);
      command.straight = event.shiftKey;
      const head = command.tool === 'a' && !command.straight ? Math.max(12, command.size * 4) : 0;
      const box = area(command.start, command.end, command.size / 2 + 2 + head);
      redraw(union(command.box, box), command); command.box = box;
    }
  }
  view.onpointermove = event => {
    if (gesture?.id === event.pointerId) {
      if (gesture.pan) {
        x = event.clientX - gesture.x; y = event.clientY - gesture.y; fitted = false; transform();
      } else extend(event);
    }
    if (!drawing || !isStroke(tool) || space || gesture?.pan || !loaded) { cursor.hidden = true; return; }
    const bounds = sheet.getBoundingClientRect(), viewport = view.getBoundingClientRect();
    cursor.hidden = !inside(pixel(event, bounds));
    if (cursor.hidden) return;
    const diameter = Math.max(4, Number(size.value) * zoom);
    cursor.style.width = cursor.style.height = `${diameter}px`;
    cursor.style.left = `${event.clientX - viewport.left}px`; cursor.style.top = `${event.clientY - viewport.top}px`;
  };
  view.onpointerup = event => {
    if (gesture?.id !== event.pointerId) return;
    const {command} = gesture;
    if (command) extend(event);
    gesture = null;
    if (command && (command.path || Math.hypot(command.end.x - command.start.x, command.end.y - command.start.y) >= 1)) {
      // The final geometry is already painted by extend (or the first brush dab).
      history.length = step; history.push(command); step++;
    } else if (command) redraw(command.box);
    refresh();
  };
  view.onlostpointercapture = view.onpointercancel = event => { if (gesture?.id === event.pointerId) cancelGesture(); };
  view.onpointerleave = () => { cursor.hidden = true; inspect.leave(); };
  view.addEventListener('pointermove', event => { if (!drawing && !gesture && loaded) inspect.hover(event, zoom, inspection.tiles); });
  view.addEventListener('wheel', event => {
    if (!loaded) return;
    event.preventDefault();
    if (gesture) return;
    const proposed = zoom * Math.exp(-event.deltaY * (event.deltaMode === 1 ? .035 : event.deltaMode === 2 ? .5 : .0017));
    const bounds = view.getBoundingClientRect();
    zoomTo(proposed, event.clientX - bounds.left, event.clientY - bounds.top);
  }, {passive: false});
  function zoomTo(proposed, left, top) {
    const next = zoom < .25 && proposed <= zoom ? zoom : clamp(proposed, .25, 8), ratio = next / zoom;
    const px = left - view.clientWidth / 2, py = top - view.clientHeight / 2;
    x = px + (x - px) * ratio; y = py + (y - py) * ratio;
    zoom = next; fitted = false; transform();
  }
  // The second finger takes back the stroke the first one began.
  fingers(view, {start: cancelGesture, zoom(factor, px, py, dx, dy) {
    if (loaded) { x += dx; y += dy; zoomTo(zoom * factor, px, py); }
  }});

  async function saveImage(mode) {
    if (!loaded || !drawing || saving || gesture) return;
    const file = current();
    if (mode === 'markup' ? !assetId : file.attachment) return;
    const type = mode === 'overwrite' ? overwriteTypes[file.ext] : 'image/png';
    if (!type || mode === 'overwrite' && !window.confirm(String($t('overwrite_the_original_file_and_continue')))) return;
    saving = true; status($t('saving_at_original_size')); refresh();
    const output = document.createElement('canvas');
    try {
      output.width = paint.width; output.height = paint.height;
      const composite = output.getContext('2d', {alpha: type !== 'image/jpeg'});
      composite.drawImage(base, 0, 0); composite.drawImage(paint, 0, 0);
      const blob = await new Promise(resolve => output.toBlob(resolve, type, type === 'image/jpeg' ? .95 : 1));
      output.width = output.height = 0;
      if (!blob || blob.type !== type) throw new $MessageError($t('this_browser_cannot_save_in_the_selected'));
      if (blob.size > 40 * 1024 ** 2) throw new $MessageError($t('saved_file_exceeds_40_mib'));
      const result = await save(assetId, file, mode, blob);
      savedCommand = history[step - 1] ?? null;
      const owner = assetId;
      if (mode === 'markup') {
        status(result.status === 'changes' ? $t('attached_to_the_review') : $t('attached_to_the_review_to_send_it'));
      } else { dialog.close(); resetLayer(); }
      if (await saved(owner, file, mode, result, blob.size) === 'close' && dialog.open) dialog.close();
    } catch (error) { status(errorText(error), true); }
    finally { output.width = output.height = 0; saving = false; refresh(); }
  }
  function close() {
    if (!mayDiscard()) return;
    dialog.close();
  }
  dialog.oncancel = event => { event.preventDefault(); close(); };
  dialog.onclose = () => {
    if (dialog.open) return;
    resetLayer(); base.removeAttribute('src'); files = []; space = false;
  };
  setIconButton($('close'), 'close', $t('close_image')).onclick = close;
  $('draw').onclick = toggleDraw;
  $('prev').onclick = () => navigate(-1);
  $('next').onclick = () => navigate(1);
  setIconButton($('fit'), 'fit', $t('fit_to_view_2')).onclick = () => { cancelGesture(); fit(); };
  $('actual').onclick = () => { cancelGesture(); zoom = 1; x = y = 0; fitted = false; transform(); };
  $('undo').onclick = () => setStep(step - 1);
  $('redo').onclick = () => setStep(step + 1);
  $('clear').onclick = () => commit({tool: 'clear'});
  $('markup').onclick = () => saveImage('markup');
  $('version').onclick = () => saveImage('new_version');
  $('overwrite').onclick = () => saveImage('overwrite');
  $('swatches').onclick = event => {
    const swatch = event.target.closest('[data-color]');
    if (swatch) { color.value = swatch.dataset.color; palette(); }
  };
  for (const input of [color, size, opacity]) input.oninput = palette;
  for (const button of toolButtons) button.onclick = () => selectTool(button.dataset.tool);
  palette();
  const active = () => dialog.open && dialog.contains(document.activeElement);
  document.addEventListener('keydown', event => {
    if (!active() || saving || event.isComposing || !window.getSelection()?.isCollapsed ||
        event.target.closest('input, textarea, select, [contenteditable]')) return;
    const key = event.key.toLowerCase();
    if (drawing && (event.ctrlKey || event.metaKey) && !event.altKey && ['z', 'y'].includes(key)) {
      event.preventDefault(); $(key === 'y' || event.shiftKey ? 'redo' : 'undo').click(); return;
    }
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (key === 'arrowleft' || key === 'arrowright') { event.preventDefault(); navigate(key === 'arrowleft' ? -1 : 1); }
    else if (drawing && key === ' ') { event.preventDefault(); if (!space) { space = true; pointerMode(); } }
    else if (drawing && toolButtons.some(button => button.dataset.tool === key)) { event.preventDefault(); selectTool(key); }
  });
  function releaseSpace() { if (space) { space = false; pointerMode(); } }
  document.addEventListener('keyup', event => { if (event.key === ' ') releaseSpace(); });
  window.addEventListener('blur', releaseSpace);
  function open(list, file, owner, startDrawing = false, replace = false) {
    if (saving || dialog.open && (!replace || !mayDiscard())) return;
    files = list;
    index = file ? files.findIndex(item => item === file || item.path === file.path) : 0;
    if (index < 0) { index = 0; files = [file, ...list]; }
    assetId = owner; drawing = startDrawing; tool = 'b'; space = false;
    note.value = '';
    if (!dialog.open) dialog.showModal();
    load();
  }
  return {open, owner: () => dialog.open ? assetId : null};
}
