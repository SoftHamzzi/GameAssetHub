// Update a live page in place: nodes that stay keep their images, media, focus and scroll.
import {text as $text} from './i18n.js';

export function setText(node, value) {
  if (node.textContent !== String(value)) $text(node, value);
}

// Make `nodes` the parent's children in this order, moving as few of the mounted ones as possible.
export function syncChildren(parent, nodes) {
  const focus = document.activeElement;
  const wanted = new Set(nodes);
  for (const child of [...parent.childNodes]) if (!wanted.has(child)) child.remove();
  const at = new Map([...parent.childNodes].map((child, index) => [child, index]));
  // The longest run already in the right relative order stays put.
  const tails = [], before = new Map();
  for (const node of nodes) {
    const position = at.get(node);
    if (position === undefined) continue;
    let low = 0, high = tails.length;
    while (low < high) {
      const middle = (low + high) >> 1;
      if (at.get(tails[middle]) < position) low = middle + 1; else high = middle;
    }
    before.set(node, tails[low - 1]); tails[low] = node;
  }
  const stay = new Set();
  for (let node = tails.at(-1); node; node = before.get(node)) stay.add(node);
  for (let index = nodes.length - 1; index >= 0; index--) {
    if (!stay.has(nodes[index])) parent.insertBefore(nodes[index], nodes[index + 1] ?? null);
  }
  if (focus !== document.activeElement && parent.contains(focus)) focus.focus({preventScroll: true});
}
