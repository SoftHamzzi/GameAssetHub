import {t as $t, text as $text, prop as $prop, attr as $attr, errorText, live, labelNode} from './i18n.js';
const iconPaths = {
  grid: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  list: 'M4 6h16M4 12h16M4 18h16',
  fit: 'M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5',
  expand: 'M4 10V4h6m4 0h6v6m0 4v6h-6m-4 0H4v-6m0-10 5 5m11-5-5 5m5 11-5-5M4 20l5-5',
  copy: 'M9 9h11v11H9zM15 9V4H4v11h5',
  add: 'M5 12h14M12 5v14',
  refresh: 'M20 10a8 8 0 0 0-14-4l-2 3m0-5v5h5m-5 5a8 8 0 0 0 14 4l2-3m0 5v-5h-5',
  close: 'm6 6 12 12M18 6 6 18',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0Zm-2 5 6 6',
  settings: 'M10 3h4l.5 2.4 2 .9 2.1-1.2 2.8 2.8-1.2 2.1.9 2 2.4.5v4l-2.4.5-.9 2 1.2 2.1-2.8 2.8-2.1-1.2-2 .9-.5 2.4h-4l-.5-2.4-2-.9-2.1 1.2-2.8-2.8 1.2-2.1-.9-2L.5 16.5v-4l2.4-.5.9-2-1.2-2.1 2.8-2.8 2.1 1.2 2-.9L10 3Zm5.5 11.5a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0Z',
  star: 'm12 3 2.8 5.7 6.2.9-4.5 4.4 1 6.2-5.5-3-5.5 3 1-6.2L3 9.6l6.2-.9L12 3Z',
  panel: 'M3 4h18v16H3zM14 4v16',
  split: 'M3 4h18v16H3zM12 4v16',
  compare: 'M3 5h7v14H3zM14 5h7v14h-7zM10 12h4',
  pencil: 'm4 17 12-12 3 3L7 20H4zM14 7l3 3',
  eyedropper: 'm14 6 4-4 4 4-4 4m-6-6 8 8M15 8 5 18v2h2L17 10',
  chevron: 'm6 9 6 6 6-6',
  zoomIn: 'M5 12h14M12 5v14',
  zoomOut: 'M5 12h14',
  swap: 'M3 7h17m-4-4 4 4-4 4M21 17H4m4-4-4 4 4 4',
  slider: 'M4 5h16v14H4zM12 5v14m-3-7-2 2m2-2-2-2m8 2 2 2m-2-2 2-2',
  back: 'm14 5-7 7 7 7',
  arrowLeft: 'M20 12H4m7-7-7 7 7 7',
  inbox: 'M3 13 6 4h12l3 9v7H3zM3 13h5l2 3h4l2-3h5',
  forward: 'm10 5 7 7-7 7',
  up: 'm5 14 7-7 7 7',
  folder: 'M3 19V5h7l2 3h9v11z',
  folderOpen: 'M3 19V5h7l2 3h8v3M3 19l4-8h15l-4 8z',
  download: 'M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5',
  upload: 'M12 15V3m-5 5 5-5 5 5M4 16v5h16v-5',
  clip: 'M8 13l6-6a2 2 0 0 1 3 3l-8 8a4 4 0 0 1-6-6l9-9a5 5 0 0 1 7 7l-8 8',
  bulb: 'M9 18v-2c0-3-4-3-4-8a7 7 0 0 1 14 0c0 5-4 5-4 8v2zM10 22h4',
  bulbOff: 'M8 3a7 7 0 0 1 11 5c0 2-1 3-2 4M5 7c-1 5 4 6 4 9v2h6v-2M10 22h4M3 3l18 18',
  external: 'M13 4h7v7m0-7-9 9m-1-8H4v15h15v-6',
  trash: 'M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7',
  tag: 'M3 4h8l10 10-7 7L3 10zM7 8h.1',
  tagOff: 'M3 4h8l10 10-3 3M14 21 3 10V8m0-5 18 18',
  starOff: 'm8 7 4-4 2.8 5.7 6.2.9-4.5 4.4m.6 3 .4 3.2-5.5-3-5.5 3 1-6.2L3 9.6l3-.5M3 3l18 18',
  play: 'M7 4v16l13-8z',
  pause: 'M7 4h3v16H7zM14 4h3v16h-3z',
  stop: 'M6 6h12v12H6z',
  volume: 'M3 9h4l5-4v14l-5-4H3zM16 8a6 6 0 0 1 0 8m3-11a10 10 0 0 1 0 14',
  mute: 'M3 9h4l5-4v14l-5-4H3zM16 9l6 6m0-6-6 6',
  repeat: 'M4 10V6h15m-3-3 3 3-3 3m4 5v4H5m3-3-3 3 3 3',
  reset: 'M4 11a8 8 0 1 1 2 7m-2-7V5m0 6h6',
  camera: 'M3 8h4l2-3h6l2 3h4v11H3zM15 13a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z',
  wire: 'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM9 3c-3 4-3 14 0 18M3 8h18M3 16h18',
  square: 'M4 4h16v16H4z',
  image: 'M3 4h18v16H3zM3 17l5-5 4 4 3-3 6 6M15 9h.1',
  checker: 'M2 2h12v12H2zM8 3h5v5H8zM3 8h5v5H3z',
  xray: 'M3 3h12v12H3zM9 9h12v12H9z',
  thumbsUp: 'M7 10H3v10h4zm0 9 3 1h8a2 2 0 0 0 2-1.6l1-6A2 2 0 0 0 19 10h-5l.6-3.2C15 5 14 4 12.7 4L7 11',
  normal: 'm3 17 9 4 9-4-9-4zM12 17V3m-4 4 4-4 4 4',
  none: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM6 18 18 6',
  send: 'M22 2 2 10l8 4 4 8 8-20ZM10 14 22 2',
  save: 'M4 3h13l3 3v15H4zM8 3v6h8V3M8 21v-8h8v8',
  saved: 'M4 3h13l3 3v15H4zM8 3v6h8V3m-8 13 3 3 5-6',
  check: 'm4 12 5 5L20 6',
  person: 'M14 4a2 2 0 1 1-4 0 2 2 0 0 1 4 0ZM5 9h14m-7 0v6m0 0-4 6m4-6 4 6',
  sun: 'M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM12 2v2m0 16v2M2 12h2m16 0h2M5 5l2 2m10 10 2 2M5 19l2-2M17 7l2-2',
  moon: 'M19 15a8 8 0 0 1-10-10 8 8 0 1 0 10 10z',
  sunset: 'M3 17h18M6 21h12M7 15a5 5 0 0 1 10 0M12 4v3M5 7l2 2m12-2-2 2',
  checkList: 'm3 6 1 1 2-2m-3 7 1 1 2-2m-3 7 1 1 2-2M9 6h12m-12 6h12m-12 6h12',
  help: 'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM9 8a3 3 0 0 1 6 0c0 2-3 2-3 4m0 4h.1',
  print: 'M6 9V3h12v6M6 17H3V9h18v8h-3M6 14h12v7H6zM17 12h1',
  crop: 'M6 2v16h16M2 6h16v16',
  more: 'M5 12h.1m7 0h.1m7 0h.1',
  note: 'M4 4h16v12h-9l-5 5v-5H4zM8 8h8m-8 4h5',
  solid: 'M4 4h16v16H4zM4 20 20 4',
  plugin: 'M9 3v5m6-5v5M6 8h12v4a6 6 0 0 1-12 0zM12 18v4',
  bone: 'M7 7l10 10m-9-9c3-3 0-6-2-4-2-2-5 1-3 3-1 3 3 4 5 1Zm8 8c-3 3 0 6 2 4 2 2 5-1 3-3 1-3-3-4-5-1Z',
};

export function hubIcon(name) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', name === 'checker' ? '0 0 16 16' : name === 'settings' ? '-1 1 26 27' : '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('class', 'hub-icon');
  const path = document.createElementNS(ns, 'path');
  path.setAttribute('d', iconPaths[name]);
  if (name === 'checker') {
    path.setAttribute('fill', 'currentColor');
    path.setAttribute('fill-rule', 'evenodd');
    path.setAttribute('stroke', 'none');
    path.setAttribute('shape-rendering', 'crispEdges');
  }
  svg.append(path);
  return svg;
}

export function setIconButton(button, name, label, title = label) {
  button.classList.add('icon-button');
  $attr(button, 'aria-label', label);
  $prop(button, 'title', title);
  button.replaceChildren(hubIcon(name));
  return button;
}

export function setIconLabel(button, name, label) {
  const words = document.createElement('span');
  $text(words, label);
  button.classList.add('icon-label');
  button.replaceChildren(hubIcon(name), words);
  return button;
}

export function makeActions(definitions, {getContext, getModal, closeModal, items, notify}) {
  const actions = new Map(definitions.map(def => [def.id, def]));
  const dialog = document.getElementById('shortcut-help');
  const helpList = dialog.querySelector('dl');
  const menu = document.createElement('div'); menu.className = 'asset-menu'; menu.role = 'menu';
  $attr(menu, 'aria-label', $t('asset_actions')); menu.tabIndex = -1; menu.hidden = true;
  document.body.append(menu);
  const targets = new WeakMap();
  let opener, contextRequest, menuTicket = 0;
  function invoke(id, context) {
    const definition = actions.get(id);
    const ctx = {...getContext(), ...context};
    if (!definition || definition.when && !definition.when(ctx)) return false;
    try { Promise.resolve(definition.run(ctx)).catch(error => notify(errorText(error), true)); }
    catch (error) { notify(errorText(error), true); }
    return true;
  }
  function bind(button, id, context) {
    const def = actions.get(id);
    button.type = 'button'; button.dataset.action = id;
    if (!button.textContent && !button.classList.contains('icon-button')) $text(button, def.label);
    if (def.key) {
      if (!button.title) $prop(button, 'title', live(() => `${def.label} (${def.key})`));
      button.setAttribute('aria-keyshortcuts', def.aria ?? def.key);
    }
    button.onclick = () => invoke(id, context);
    return button;
  }
  function hideMenu(restore = true) {
    if (menu.hidden) return;
    menu.hidden = true; menu.replaceChildren(); contextRequest?.abort(); menuTicket++;
    const button = opener; opener = null;
    if (button?.hasAttribute('aria-expanded')) button.setAttribute('aria-expanded', 'false');
    if (restore && button?.isConnected) button.focus({preventScroll: true});
  }
  function place(x, y) {
    const rect = menu.getBoundingClientRect();
    menu.style.left = `${Math.max(6, Math.min(x, innerWidth - rect.width - 6))}px`;
    menu.style.top = `${Math.max(6, Math.min(y, innerHeight - rect.height - 6))}px`;
  }
  async function openMenu(target, x, y) {
    hideMenu(false); opener = target; menu.hidden = false; $text(menu, $t('loading_actions'));
    if (target.hasAttribute('aria-expanded')) target.setAttribute('aria-expanded', 'true');
    const ticket = ++menuTicket;
    contextRequest = new AbortController();
    place(x, y); menu.focus({preventScroll: true});
    try {
      const result = await items(targets.get(target), contextRequest.signal);
      if (ticket !== menuTicket) return;
      const rows = result.map(({id, label, context}) => {
        const node = document.createElement('button'); node.type = 'button'; node.role = 'menuitem'; node.tabIndex = -1;
        const definition = actions.get(id);
        if (definition.icon) node.append(hubIcon(definition.icon));
        node.append(labelNode(label ?? definition.label));
        node.onclick = () => { hideMenu(); invoke(id, context); }; return node;
      });
      menu.replaceChildren(...rows); place(x, y); (rows[0] ?? menu).focus({preventScroll: true});
    } catch (error) {
      if (ticket === menuTicket) { hideMenu(); notify(errorText(error), true); }
    }
  }
  function watch(target, context, trigger) {
    targets.set(target, context);
    if (trigger) {
      targets.set(trigger, context);
      trigger.setAttribute('aria-haspopup', 'menu');
      trigger.setAttribute('aria-expanded', 'false');
      trigger.onclick = () => {
        if (opener === trigger) { hideMenu(); return; }
        const {left, bottom} = trigger.getBoundingClientRect();
        openMenu(trigger, left, bottom);
      };
    }
    target.addEventListener('contextmenu', event => {
      event.preventDefault();
      const bounds = target.getBoundingClientRect();
      openMenu(target, event.clientX || bounds.left, event.clientY || bounds.bottom);
    });
  }
  function showHelp() {
    const content = document.createDocumentFragment();
    for (const {key, label, scope} of actions.values()) if (key) {
      const term = document.createElement('dt'), description = document.createElement('dd');
      $text(term, key); $text(description, scope ? live(() => `${label} · ${scope}`) : label);
      content.append(term, description);
    }
    helpList.replaceChildren(content); dialog.showModal();
  }
  dialog.querySelector('button').onclick = () => dialog.close();
  document.addEventListener('pointerdown', event => {
    if (!menu.contains(event.target) && !opener?.contains(event.target)) hideMenu();
  });
  window.addEventListener('resize', () => hideMenu());
  document.addEventListener('keydown', event => {
    if (event.defaultPrevented || event.isComposing || event.keyCode === 229) return;
    if (!menu.hidden) {
      if (event.key === 'Escape') { event.preventDefault(); hideMenu(); return; }
      const nodes = [...menu.querySelectorAll('[role=menuitem]')];
      if (event.key === 'Tab' || ['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
        event.preventDefault(); if (!nodes.length) return;
        const current = nodes.indexOf(document.activeElement);
        const delta = event.key === 'ArrowUp' || event.key === 'Tab' && event.shiftKey ? -1 : 1;
        const next = event.key === 'Home' ? 0 : event.key === 'End' ? nodes.length - 1 :
          current < 0 ? (delta < 0 ? nodes.length - 1 : 0) : (current + delta + nodes.length) % nodes.length;
        nodes[next].focus(); return;
      }
      return;
    }
    const target = event.target;
    const reviewSave = event.ctrlKey && event.key === 'Enter' && target.closest?.('#review-panel');
    if (!reviewSave && (target.closest?.('input, textarea, select, [contenteditable]') || window.getSelection()?.isCollapsed === false)) return;
    if (((event.shiftKey && event.key === 'F10') || event.key === 'ContextMenu') && targets.has(target)) {
      event.preventDefault(); const rect = target.getBoundingClientRect(); openMenu(target, rect.left, rect.bottom); return;
    }
    const modal = getModal();
    if (event.key === 'Escape' && modal) {
      event.preventDefault(); closeModal(modal); return;
    }
    if (event.altKey) return;
    const key = event.key === '?' && !event.ctrlKey && !event.metaKey ? '?' :
      `${event.ctrlKey ? 'Ctrl+' : ''}${event.metaKey ? 'Meta+' : ''}${event.shiftKey ? 'Shift+' : ''}${event.key.length === 1 ? event.key.toUpperCase() : event.key}`;
    const ctx = {target, modal, key, help: showHelp};
    for (const def of actions.values()) {
      const match = def.match ?? def.key;
      if ((Array.isArray(match) ? !match.includes(key) : match !== key) || event.repeat && !def.repeat || modal && !def.modal) continue;
      if (invoke(def.id, ctx)) { event.preventDefault(); break; }
    }
  });
  function available(ids) {
    const ctx = getContext();
    return ids.flatMap(id => {
      const def = actions.get(id);
      return !def.when || def.when(ctx) ? [{label: def.label, run: () => invoke(id)}] : [];
    });
  }
  return {bind, watch, showHelp, available};
}
