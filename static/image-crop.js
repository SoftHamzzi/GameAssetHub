import {t as $t, prop as $prop, MessageError as $MessageError, errorText} from './i18n.js';
import {boundedCanvas} from './download.js';

export function imageCrop({view, image, select, layers, ready, receive, error}) {
  const box = document.createElement('span');
  box.className = 'crop-frame'; box.hidden = true; box.setAttribute('aria-hidden', 'true'); view.append(box);
  let active = false, drag, encoding = false, generation = 0;
  function finish() {
    const id = drag?.id;
    drag = null; active = false; box.hidden = true;
    delete view.dataset.cropping; select.setAttribute('aria-pressed', 'false');
    if (id !== undefined && view.hasPointerCapture(id)) view.releasePointerCapture(id);
  }
  function refresh() {
    select.disabled = encoding || !ready();
    if (select.disabled && active) finish();
  }
  function reset() { generation++; encoding = false; finish(); }
  function intersect(a, b) {
    return {left: Math.max(a.left, b.left), top: Math.max(a.top, b.top),
      right: Math.min(a.right, b.right), bottom: Math.min(a.bottom, b.bottom)};
  }
  function selection(x, y) {
    return {left: Math.min(drag.x, x), top: Math.min(drag.y, y), right: Math.max(drag.x, x), bottom: Math.max(drag.y, y)};
  }
  async function take(bounds) {
    if (encoding || !ready()) return;
    const base = image.getBoundingClientRect(), {display, tiles, ink, solid} = layers();
    const w = image.naturalWidth, h = image.naturalHeight, sx = w / base.width, sy = h / base.height;
    const visible = tiles ? {left: base.left - base.width, top: base.top - base.height,
      right: base.right + base.width, bottom: base.bottom + base.height} : base;
    const clip = intersect(intersect(bounds, view.getBoundingClientRect()), visible);
    if (clip.right <= clip.left || clip.bottom <= clip.top) {
      error($t('select_an_area_inside_the_visible_image')); return;
    }
    const x = Math.floor((clip.left - base.left) * sx), y = Math.floor((clip.top - base.top) * sy);
    const width = Math.ceil((clip.right - base.left) * sx) - x, height = Math.ceil((clip.bottom - base.top) * sy) - y;
    const ticket = generation;
    let canvas;
    try {
      encoding = true; refresh();
      canvas = boundedCanvas(width, height);
      const ctx = canvas.getContext('2d');
      if (solid) { ctx.fillStyle = '#272b35'; ctx.fillRect(0, 0, width, height); }
      // The processed preview, when available, already contains all nine displayed tiles.
      if (display !== image && tiles) ctx.drawImage(display, -w - x, -h - y, w * 3, h * 3);
      else if (tiles) {
        for (let row = -1; row <= 1; row++) for (let col = -1; col <= 1; col++)
          ctx.drawImage(display, col * w - x, row * h - y, w, h);
      } else ctx.drawImage(display, -x, -y, w, h);
      if (ink) ctx.drawImage(ink, -x, -y);
      const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
      if (!blob) throw new $MessageError($t('could_not_create_a_png_from_the'));
      if (ticket === generation) receive(blob);
    } catch (err) { if (ticket === generation) error(errorText(err)); }
    finally {
      if (canvas) canvas.width = canvas.height = 0;
      if (ticket === generation) { encoding = false; refresh(); }
    }
  }
  select.onclick = () => {
    if (active) { finish(); return; }
    active = true; view.dataset.cropping = ''; select.setAttribute('aria-pressed', 'true'); view.focus({preventScroll: true});
  };
  select.setAttribute('aria-pressed', 'false');
  $prop(select, 'title', $t('drag_to_select_an_area_on_the'));
  const options = {capture: true};
  view.addEventListener('pointerdown', event => {
    if (!active || event.button !== 0 || drag) return;
    event.preventDefault(); event.stopImmediatePropagation();
    view.setPointerCapture(event.pointerId);
    drag = {id: event.pointerId, x: event.clientX, y: event.clientY};
  }, options);
  view.addEventListener('pointermove', event => {
    if (!active) return;
    event.stopImmediatePropagation();
    if (drag?.id !== event.pointerId) return;
    const viewport = view.getBoundingClientRect(), rect = intersect(selection(event.clientX, event.clientY), viewport);
    Object.assign(box.style, {left: `${rect.left - viewport.left}px`, top: `${rect.top - viewport.top}px`,
      width: `${rect.right - rect.left}px`, height: `${rect.bottom - rect.top}px`});
    box.hidden = false;
  }, options);
  view.addEventListener('pointerup', event => {
    if (drag?.id !== event.pointerId) return;
    event.stopImmediatePropagation();
    const rect = selection(event.clientX, event.clientY);
    finish();
    if (rect.right - rect.left < 3 || rect.bottom - rect.top < 3) { error($t('drag_to_select_the_area_to_sketch')); return; }
    take(rect);
  }, options);
  for (const type of ['lostpointercapture', 'pointercancel']) view.addEventListener(type, event => {
    if (drag?.id === event.pointerId) finish();
  }, options);
  view.addEventListener('wheel', event => {
    if (drag) { event.preventDefault(); event.stopImmediatePropagation(); }
  }, {...options, passive: false});
  document.addEventListener('keydown', event => {
    if (active && event.key === 'Escape' && document.activeElement?.closest('dialog') === view.closest('dialog')) {
      event.preventDefault(); event.stopImmediatePropagation(); finish(); select.focus();
    }
  }, options);
  return {refresh, reset};
}
