// The whole program of a plugin frame. The server puts this file inline in /plugin-frame, whose
// policy gives it an origin of its own, no network and no way to other pages. Nothing here is a
// guard: a plugin can change it. The page on the other end of the port checks every call.
(() => {
  'use strict';
  const base = `
    :root {font:12px/1.45 "Segoe UI Variable","Segoe UI","Malgun Gothic",system-ui,sans-serif;color:var(--text)}
    *,*::before,*::after {box-sizing:border-box}
    body {margin:0;overflow-wrap:anywhere}
    p,h1,h2,h3 {margin:0 0 6px}
    button,input,select {font:inherit;color:var(--text);background:var(--surface);border:1px solid var(--border);border-radius:6px;padding:3px 8px;min-height:27px}
    button,select {cursor:pointer}
    button:disabled {opacity:.42;cursor:not-allowed}
    button:hover:not(:disabled) {background:var(--accent-soft)}
    button.primary {background:var(--accent);color:#101126;font-weight:700}
    :focus-visible {outline:2px solid var(--accent);outline-offset:-2px}
    table {width:100%;border-collapse:collapse}
    th,td {padding:4px 6px;text-align:left;vertical-align:top;border-bottom:1px solid var(--border)}
    .muted {color:var(--muted)} .ok {color:var(--ok)} .bad {color:var(--danger)} .warn {color:var(--hold)}
    .row {display:flex;flex-wrap:wrap;align-items:center;gap:6px}`;
  const waiting = new Map();
  let port, calls = 0;

  const describe = error => String(error?.message ?? error).slice(0, 500);
  const fail = error => port?.postMessage({type: 'error', text: describe(error)});
  addEventListener('error', event => fail(event.error ?? event.message));
  addEventListener('unhandledrejection', event => fail(event.reason));
  addEventListener('keydown', event => {
    if (event.key === 'Escape' && !event.defaultPrevented) port?.postMessage({type: 'escape'});
  });

  function call(op, ...args) {
    return new Promise((resolve, reject) => {
      const id = ++calls;
      waiting.set(id, {resolve, reject});
      port.postMessage({type: 'call', id, op, args});
    });
  }
  function receive({data}) {
    const {resolve, reject} = waiting.get(data.id);
    waiting.delete(data.id);
    if ('error' in data) reject(new Error(data.error));
    else resolve(data.value);
  }

  async function start({entry, files, point, item, context, settings, locale, theme}) {
    document.documentElement.lang = locale;
    for (const [key, value] of Object.entries(theme)) document.documentElement.style.setProperty(key, value);
    const style = document.createElement('style');
    style.textContent = base + (point === 'viewer' ? 'html,body {height:100%}' : '');
    document.head.append(style);
    const code = locale.toLowerCase();
    const hub = Object.freeze({
      api: 1, locale, settings: Object.freeze(settings),
      text: value => typeof value === 'string' ? value : value[code] ?? value[code.split('-')[0]] ?? value.en,
      pluginFile(path) {
        if (!Object.hasOwn(files, path)) throw new Error(`This plugin has no file ${path}`);
        return new Blob([files[path]]);
      },
      readFile: (path, range) => call('readFile', path, range),
      addTag: (assets, tag) => call('addTag', [assets].flat(), tag),
      removeTag: (assets, tag) => call('removeTag', [assets].flat(), tag),
      copy: text => call('copy', text),
      download: (name, data) => call('download', name, data instanceof Blob ? data : new Blob([data])),
      notify: text => call('notify', text),
      open: path => call('open', path),
    });
    if (point === 'panel') {
      new ResizeObserver(() => port.postMessage({type: 'height', value: Math.ceil(document.body.getBoundingClientRect().height)}))
        .observe(document.body);
    }
    const url = URL.createObjectURL(new Blob([files[entry]], {type: 'text/javascript'}));
    const plugin = (await import(url)).default;
    port.postMessage({type: 'ready'});
    const run = item ? plugin?.[point]?.[item] : plugin?.[point];
    if (typeof run !== 'function') throw new Error(`${entry} has no function for ${item ? `${point}.${item}` : point}`);
    await run(hub, context);
    port.postMessage({type: 'done'});
  }

  addEventListener('message', function begin(event) {
    if (event.source !== parent || !event.ports[0]) return;
    removeEventListener('message', begin);
    port = event.ports[0];
    port.onmessage = receive;
    start(event.data).catch(fail);
  });
})();
