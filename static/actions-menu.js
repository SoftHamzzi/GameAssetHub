export function makeActions(definitions, {getContext, getModal, closeModal, items, notify}) {
  const actions = new Map(definitions.map(def => [def.id, def]));
  const dialog = document.getElementById('shortcut-help');
  const helpList = dialog.querySelector('dl');
  const menu = document.createElement('div'); menu.className = 'asset-menu'; menu.role = 'menu';
  menu.setAttribute('aria-label', '애셋 동작'); menu.tabIndex = -1; menu.hidden = true;
  document.body.append(menu);
  const targets = new WeakMap();
  let opener, contextRequest, menuTicket = 0;
  function invoke(id, context) {
    const definition = actions.get(id);
    const ctx = {...getContext(), ...context};
    if (!definition || definition.when && !definition.when(ctx)) return false;
    try { Promise.resolve(definition.run(ctx)).catch(error => notify(error.message, true)); }
    catch (error) { notify(error.message, true); }
    return true;
  }
  function bind(button, id, context) {
    const def = actions.get(id);
    button.type = 'button'; button.dataset.action = id;
    if (!button.textContent) button.textContent = def.label;
    if (def.key) { button.title ||= `${def.label} (${def.key})`; button.setAttribute('aria-keyshortcuts', def.aria ?? def.key); }
    button.onclick = () => invoke(id, context);
    return button;
  }
  function hideMenu(restore = true) {
    if (menu.hidden) return;
    menu.hidden = true; menu.replaceChildren(); contextRequest?.abort(); menuTicket++;
    const button = opener; opener = null;
    if (restore && button?.isConnected) button.focus({preventScroll: true});
  }
  function place(x, y) {
    const rect = menu.getBoundingClientRect();
    menu.style.left = `${Math.max(6, Math.min(x, innerWidth - rect.width - 6))}px`;
    menu.style.top = `${Math.max(6, Math.min(y, innerHeight - rect.height - 6))}px`;
  }
  async function openMenu(target, x, y) {
    hideMenu(false); opener = target; menu.hidden = false; menu.textContent = '동작을 읽는 중…';
    const ticket = ++menuTicket;
    contextRequest = new AbortController();
    place(x, y); menu.focus({preventScroll: true});
    try {
      const result = await items(targets.get(target), contextRequest.signal);
      if (ticket !== menuTicket) return;
      const rows = result.map(({id, label, context}) => {
        const node = document.createElement('button'); node.type = 'button'; node.role = 'menuitem'; node.tabIndex = -1;
        node.textContent = label ?? actions.get(id).label;
        node.onclick = () => { hideMenu(); invoke(id, context); }; return node;
      });
      menu.replaceChildren(...rows); place(x, y); (rows[0] ?? menu).focus({preventScroll: true});
    } catch (error) {
      if (ticket === menuTicket) { hideMenu(); notify(error.message, true); }
    }
  }
  function watch(target, context) {
    targets.set(target, context); target.setAttribute('aria-haspopup', 'menu');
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
      term.textContent = key; description.textContent = label + (scope ? ` · ${scope}` : '');
      content.append(term, description);
    }
    helpList.replaceChildren(content); dialog.showModal();
  }
  dialog.querySelector('button').onclick = () => dialog.close();
  document.addEventListener('pointerdown', event => { if (!menu.contains(event.target)) hideMenu(); });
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
    const ctx = {target, modal, help: showHelp};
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
