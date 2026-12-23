import {t as $t, text as $text, prop as $prop, live as $live, locale, errorText, apiError, MessageError as $MessageError} from './i18n.js';
import {makeBridge} from './plugin-bridge.js';
import {downloadBlob} from './download.js';

const $ = id => document.getElementById(id);
// How long a plugin may take to load, and then to finish its function or call the hub again.
const START_LIMIT = 10_000, WORK_LIMIT = 60_000, PANEL_DELAY = 150;
const THEME = ['--bg', '--panel', '--panel-elevated', '--surface', '--border', '--text', '--muted', '--accent',
  '--accent-soft', '--accent-text', '--ok', '--danger', '--hold'];

// Text from a manifest: one string, or an object of language codes with English.
export function pluginText(value) {
  if (typeof value === 'string') return value;
  return $live(() => {
    const code = locale().toLowerCase();
    return value[code] ?? value[code.split('-')[0]] ?? value.en;
  });
}

function theme() {
  const style = getComputedStyle(document.documentElement);
  // An iframe is only see-through while its color scheme equals the page's.
  return {'color-scheme': style.colorScheme, ...Object.fromEntries(THEME.map(name => [name, style.getPropertyValue(name)]))};
}

function matches({kinds, extensions}, file) {
  if (!kinds && !extensions) return true;
  return Boolean(kinds?.includes(file.kind) || extensions?.includes(file.ext.toLowerCase()));
}

// The author's own title, with the plugin's name when the two differ.
const namedText = (title, plugin, join) => $live(() => {
  const own = String(pluginText(title)), name = String(pluginText(plugin.name));
  return own === name ? join(own, '') : join(own, name);
});

export function makePlugins({el, button, section, api, jsonPost, notify, copy, getAsset, mutate, open}) {
  const dialog = $('plugin-dialog'), listeners = new Set(), bundles = new Map(), failures = new Map(), mounted = new Set();
  let rows = [], disabled = false, panels = null, ticket = 0;
  const running = () => disabled ? [] : rows.filter(row => row.state === 'on');
  const allowed = ({id, fingerprint}) => running().some(row => row.id === id && row.fingerprint === fingerprint);

  function failed(plugin, text) {
    failures.set(plugin.id, text);
    changed(false);
  }
  function changed(repaint = true) {
    for (const listener of listeners) listener(repaint);
  }
  // Every write answers with the whole list, so the page never guesses what a change did.
  function accept(data) {
    ticket++;
    const before = JSON.stringify(running());
    rows = data.plugins; disabled = data.disabled;
    for (const [id, {fingerprint}] of bundles) {
      if (!allowed({id, fingerprint})) { bundles.delete(id); failures.delete(id); }
    }
    // A frame that is still at work loses what it was given, wherever it runs.
    for (const {plugin, stop} of [...mounted]) if (!allowed(plugin)) stop($t('plugin_is_off'));
    const repaint = before !== JSON.stringify(running());
    if (repaint) { paintPanels(); paintBatch(); }
    changed(repaint);
    return data;
  }
  const follow = () => refresh().catch(() => {}); // The hub is gone or restarting, and the page shows that itself.
  // Other windows of this hub follow at once, so a plugin turned off here also stops there.
  const windows = new BroadcastChannel('assethub-plugins');
  windows.onmessage = follow;
  async function write(answer) {
    const data = accept(await answer);
    windows.postMessage(null);
    return data;
  }
  async function refresh({again = false} = {}) {
    if (again) { bundles.clear(); failures.clear(); }
    const current = ++ticket, data = await api('/api/plugins');
    if (current !== ticket) return;
    accept(data);
    if (again) { paintPanels(); changed(true); }
  }

  function context(files, file = null) {
    const ids = [...new Set(files.map(item => item.asset_id))].filter(id => getAsset(id));
    return {
      file: file?.path ?? null,
      files: files.map(item => ({path: item.path, name: item.name, ext: item.ext, kind: item.kind, size: item.size,
        asset: item.asset_id ?? null})),
      assets: ids.map(id => { const {name, status, tags} = getAsset(id); return {id, name, status, tags: [...tags]}; }),
    };
  }
  function load(plugin) {
    const {id, fingerprint} = plugin;
    if (!bundles.has(id)) {
      const files = api('/api/plugins/bundle?' + new URLSearchParams({id, fingerprint})).then(data =>
        Object.fromEntries(Object.entries(data).map(([name, text]) =>
          [name, Uint8Array.from(atob(text), char => char.charCodeAt(0)).buffer])));
      bundles.set(id, {fingerprint, files});
      files.catch(() => bundles.delete(id));
    }
    return bundles.get(id).files;
  }
  function hostFor(plugin, leave) {
    const {id, fingerprint} = plugin;
    // What happens only in this page is checked with the server too: the plugin may be off by now.
    async function check(permission) {
      try { await api('/api/plugins/allowed?' + new URLSearchParams({id, fingerprint, permission})); }
      catch (error) { follow(); throw error; }
    }
    return {
      async read(path, range) {
        const headers = range ? {Range: `bytes=${range.start}-${range.end - 1}`} : {};
        const response = await fetch('/api/plugins/file?' + new URLSearchParams({id, fingerprint, path}), {headers});
        if (!response.ok) throw apiError(await response.json().catch(() => ({})), response.status);
        return response.arrayBuffer();
      },
      async tag(ids, fields) {
        if (!await mutate(ids, fields, {path: '/api/plugins/tags', id, fingerprint})) throw new $MessageError($t('plugin_tags_not_saved'));
      },
      async copy(text) {
        await check('clipboard');
        if (!await copy(text, $t('plugin_copied', {p1: pluginText(plugin.name)}))) throw new $MessageError($t('clipboard_access_is_unavailable_copy_the_text'));
      },
      async download(blob, name) {
        await check('download');
        downloadBlob(blob, name);
      },
      notify: text => notify($live(() => `${pluginText(plugin.name)}: ${text}`)),
      open(path) { leave?.(); return open(path); },
    };
  }

  // One frame runs one contribution on one set of files, then goes away with it.
  function mount(box, plugin, {point, item, context, done, leave}) {
    const frame = el('iframe', 'plugin-frame');
    const bridge = makeBridge({permissions: Object.keys(plugin.permissions), context, host: hostFor(plugin, leave)});
    const entry = {plugin, stop};
    let port, page, timer, finished = false, closed = false;
    function close() {
      closed = true; clearTimeout(timer); port?.close(); frame.remove(); mounted.delete(entry);
    }
    function stop(text) {
      close();
      const message = $t('plugin_stopped', {p1: pluginText(plugin.name), p2: text});
      box.append(el('p', 'banner plugin-error', message));
      done?.(message);
      return message;
    }
    function fail(text) {
      if (!closed) failed(plugin, stop(text));
    }
    function wait(limit) {
      clearTimeout(timer);
      if (!finished) timer = setTimeout(() => fail($t('plugin_did_not_answer')), limit);
    }
    function receive({data}) {
      if (closed || !data || typeof data !== 'object') return;
      if (data.type === 'call') {
        wait(WORK_LIMIT);
        bridge(data).then(answer => { if (!closed) { wait(WORK_LIMIT); port.postMessage(answer); } });
      }
      else if (data.type === 'ready') wait(WORK_LIMIT);
      else if (data.type === 'done') {
        finished = true; clearTimeout(timer);
        // It ran to the end now, so an older failure no longer describes it.
        if (failures.delete(plugin.id)) changed(false);
        done?.();
      }
      else if (data.type === 'error') fail(String(data.text).slice(0, 500));
      else if (data.type === 'escape') leave?.();
      else if (data.type === 'height' && point === 'panel' && Number.isFinite(data.value)) {
        frame.style.height = `${Math.max(24, Math.min(600, data.value))}px`;
      }
    }
    frame.setAttribute('sandbox', 'allow-scripts');
    $prop(frame, 'title', pluginText(plugin.name));
    frame.onload = async () => {
      if (closed) return;
      // Moving the frame in the page gives it a new window. A second load in the same one means the plugin left its page.
      if (page === frame.contentWindow) { fail($t('plugin_left_its_page')); return; }
      const target = page = frame.contentWindow;
      port?.close();
      let files;
      try { files = await load(plugin); }
      catch (error) { fail(errorText(error)); return; }
      if (closed || target !== frame.contentWindow) return;
      const channel = new MessageChannel(); port = channel.port1;
      port.onmessage = receive;
      finished = false; wait(START_LIMIT);
      // The frame's origin is opaque, so no narrower target than '*' exists; the check above keeps the page ours.
      target.postMessage({entry: plugin.entry, files, point, item, context, settings: plugin.values, locale: locale(),
        theme: theme()}, '*', [channel.port2]);
    };
    frame.src = '/plugin-frame';
    mounted.add(entry);
    box.append(frame);
    return close;
  }

  // Panels of the inspector.
  function paintPanels() {
    if (!panels) return;
    const {host, file, ready} = panels;
    panels.close();
    const closers = [];
    let closed = false;
    panels.close = () => { closed = true; closers.forEach(close => close()); };
    host.replaceChildren();
    if (!file) return;
    for (const plugin of running()) {
      const {panel} = plugin.contributes;
      if (!panel || !matches(panel, file)) continue;
      const box = section(pluginText(panel.title), el('small', 'muted', namedText(panel.title, plugin, (own, name) => name)));
      const body = el('div', 'plugin-panel');
      box.append(body); host.append(box);
      // Wait for a moment, so stepping through files does not start a frame for each one.
      Promise.all([ready, new Promise(resolve => setTimeout(resolve, PANEL_DELAY))]).then(([detail]) => {
        if (closed || !host.isConnected) return;
        closers.push(mount(body, plugin, {point: 'panel', context: context(withAsset(file, detail), file)}));
      });
    }
  }
  function withAsset(file, detail) {
    const others = detail?.files.filter(item => item.path !== file.path) ?? [];
    return [file, ...others.map(item => ({...item, asset_id: item.asset_id ?? detail.id}))];
  }
  function panel(file, ready) {
    panels?.close();
    panels = {host: el('div', 'plugin-panels'), file, ready: ready.catch(() => null), close() {}};
    paintPanels();
    return panels.host;
  }

  // Previews for files the hub has none for.
  const viewer = file => running().find(plugin => plugin.contributes.viewer && matches(plugin.contributes.viewer, file));
  function view(surface, file, detail, leave) {
    return mount(surface, viewer(file), {point: 'viewer', context: context(withAsset(file, detail), file), leave});
  }

  // Menu and batch actions: hidden, or in a dialog when the manifest asks for one.
  function run(plugin, point, item, files, file) {
    const options = {point, item: item.id, context: context(files, file)};
    if (item.dialog) {
      const body = $('plugin-dialog-body');
      $text($('plugin-dialog-title'), namedText(item.label, plugin, (own, name) => name ? `${own} · ${name}` : own));
      body.replaceChildren();
      const close = mount(body, plugin, {...options, leave: () => dialog.close()});
      dialog.onclose = () => { close(); body.replaceChildren(); };
      dialog.showModal();
      return;
    }
    const box = el('div'); box.hidden = true; document.body.append(box);
    const finish = message => {
      close(); box.remove();
      if (message) notify(message, true);
    };
    const close = mount(box, plugin, {...options, done: finish});
  }
  $('plugin-dialog-close').onclick = () => dialog.close();
  function menu(file) {
    return running().flatMap(plugin => plugin.contributes.actions.filter(item => matches(item, file)).map(item => ({
      id: 'plugin', label: pluginText(item.label), context: {plugin: () => run(plugin, 'actions', item, [file], file)}})));
  }
  let selection = () => [];
  function paintBatch() {
    $('batch-plugins').replaceChildren(...running().flatMap(plugin => plugin.contributes.batch.map(item => {
      const control = button(pluginText(item.label), () => { const files = selection(); if (files.length) run(plugin, 'batch', item, files); });
      $prop(control, 'title', pluginText(plugin.name));
      return control;
    })));
  }

  return {
    refresh, panel, viewer, view, menu,
    batch(files) { selection = files; paintBatch(); },
    // The theme and language are read when a frame starts.
    repaint() { paintPanels(); changed(true); },
    onChange(listener) { listeners.add(listener); },
    state: () => ({rows, disabled, failures}),
    openFolder: () => api('/api/plugins/open', jsonPost({})),
    post: (name, data) => write(api('/api/plugins/' + name, jsonPost(data))),
    install: (file, replace) => write(api('/api/plugins/install' + (replace ? '?replace=1' : ''),
      {method: 'POST', headers: {'X-Asset-Hub': '1', 'Content-Type': 'application/zip'}, body: file})),
  };
}
