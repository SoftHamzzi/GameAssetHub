import {text as $text} from './i18n.js';

// What the page does differently where a finger is the main pointer. A window on a PC never matches.
export const touch = matchMedia('(pointer: coarse)');
export const phone = matchMedia('(pointer: coarse) and (max-width: 640px), (pointer: coarse) and (max-height: 500px)');

/* On a phone or tablet a name too long for its place is drawn sideways by a finger (mobile.css). A new name starts at its
   beginning; a path starts at its end, where the file is. */
export function newName(node, name) { $text(node, name); node.scrollLeft = 0; }
export function showEnd(node) { if (touch.matches) node.scrollLeft = node.scrollWidth; }
// After another name is chosen in a list of long names.
export function newChoice(select) {
  const place = select.parentElement;
  place.dataset.name = select.selectedOptions[0].text; place.scrollLeft = 0; return place;
}

// The page of another device: the hub says so, and refuses there whatever belongs to its own PC.
export const afar = document.documentElement.hasAttribute('data-afar');

// The address of a smaller copy of a picture. The hub answers with the file itself when it has none.
export function smaller(url, width) {
  return touch.matches && url?.startsWith('/api/file') ? `${url}${url.includes('?') ? '&' : '?'}width=${width}` : url;
}

/* Two fingers on a surface that already has a drag of its own. `start` runs when the second one lands and takes back
   what the first began; `zoom(factor, x, y, dx, dy)` gets the point between them and how far it moved, in the
   surface's own pixels. `tap(x, y)` is a double tap, `swipe(direction)` a quick sideways stroke of one finger. */
export function fingers(host, {start = () => {}, zoom, tap, swipe, signal}) {
  const held = new Map();
  let last, first = null, tapped = null;
  const on = (type, run) => host.addEventListener(type, run, {capture: true, signal});
  function place({clientX, clientY}) {
    const box = host.getBoundingClientRect();
    return {x: clientX - box.left, y: clientY - box.top};
  }
  function between() {
    const [a, b] = held.values();
    return {x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, apart: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y))};
  }
  on('pointerdown', event => {
    if (event.pointerType === 'mouse') return;
    // The first finger to land. One whose end was never told would make every later drag a pinch.
    if (event.isPrimary) held.clear();
    if (held.size > 1) return;
    held.set(event.pointerId, place(event));
    first = held.size === 1 ? {...place(event), at: event.timeStamp} : null;
    if (held.size < 2) return;
    event.stopImmediatePropagation();
    start(); last = between();
    // `start` may have let the first finger go. The surface keeps both, wherever they are lifted.
    for (const id of held.keys()) try { host.setPointerCapture(id); } catch { /* The finger has already left. */ }
  });
  on('pointermove', event => {
    if (!held.has(event.pointerId)) return;
    held.set(event.pointerId, place(event));
    if (held.size < 2) return;
    event.stopImmediatePropagation();
    const next = between();
    zoom(next.apart / last.apart, next.x, next.y, next.x - last.x, next.y - last.y);
    last = next;
  });
  function leave(event) {
    if (!held.delete(event.pointerId) || !first || event.type !== 'pointerup') return;
    const {x, y} = place(event), across = x - first.x, down = y - first.y, took = event.timeStamp - first.at;
    if (Math.hypot(across, down) < 10) {
      const twice = tapped && event.timeStamp - tapped.at < 320 && Math.hypot(x - tapped.x, y - tapped.y) < 30;
      tapped = twice ? null : {x, y, at: event.timeStamp};
      if (twice) tap?.(x, y);
    } else if (took < 600 && Math.abs(across) > 45 && Math.abs(across) > Math.abs(down) * 1.6) swipe?.(across < 0 ? 1 : -1);
  }
  on('pointerup', leave);
  on('pointercancel', leave);
}
