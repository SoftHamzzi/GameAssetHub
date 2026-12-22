import {t as $t, text as $text, joined, errorText} from './i18n.js';
import {setIconButton} from './actions-menu.js';

function appendInline(parent, text) {
  const tokens = /`([^`]+)`|\*\*([^*]+)\*\*|\*([^*]+)\*|(!?)\[([^[\]]+)\]\(([^\s)]+)\)/g;
  let at = 0;
  for (const match of text.matchAll(tokens)) {
    parent.append(text.slice(at, match.index));
    const [whole, code, strong, em, image, label, href] = match;
    let node;
    if (code || strong || em) {
      node = document.createElement(code ? 'code' : strong ? 'strong' : 'em');
      $text(node, code ?? strong ?? em);
    } else if (!image) {
      try {
        const url = new URL(href);
        if (['http:', 'https:', 'mailto:'].includes(url.protocol)) {
          node = document.createElement('a'); node.href = url.href;
          node.target = '_blank'; node.rel = 'noopener noreferrer'; $text(node, label);
        }
      } catch { /* Unresolved and relative links stay text. */ }
    }
    parent.append(node ?? whole);
    at = match.index + whole.length;
  }
  parent.append(text.slice(at));
}

function markdown(lines) {
  const doc = document.createDocumentFragment();
  let code, list;
  for (const line of lines) {
    if (/^\s*```/.test(line)) {
      if (code) code = null;
      else {
        const pre = document.createElement('pre'); code = document.createElement('code');
        pre.append(code); doc.append(pre);
      }
      list = null;
    } else if (code) code.append(line + '\n');
    else {
      const item = /^\s*([-+*]|\d+\.)\s+(.*)$/.exec(line);
      if (item) {
        const tag = item[1].endsWith('.') ? 'OL' : 'UL';
        if (list?.tagName !== tag) { list = document.createElement(tag); doc.append(list); }
        const li = document.createElement('li'); appendInline(li, item[2]); list.append(li);
      } else {
        list = null;
        if (!line.trim()) continue;
        const heading = /^(#{1,6})\s+(.*)$/.exec(line);
        const node = document.createElement(heading ? `h${heading[1].length}` : 'p');
        appendInline(node, heading?.[2] ?? line); doc.append(node);
      }
    }
  }
  return doc;
}

function prettyJSON(raw) {
  JSON.parse(raw); // Validate, but format original tokens so exact numbers and repeated keys survive.
  const tokens = raw.match(/"(?:[^"\\]|\\.)*"|[^\s"{}\[\],:]+|[{}\[\],:]/g) ?? [];
  const output = [];
  let depth = 0, length = 0;
  function newline() {
    length += 1 + depth * 2;
    if (depth > 100 || length > 512 * 1024) throw new RangeError();
    return '\n' + '  '.repeat(depth);
  }
  for (let i = 0; i < tokens.length; i++) {
    let token = tokens[i];
    if (token === '{' || token === '[') {
      depth++;
      if (tokens[i + 1] !== (token === '{' ? '}' : ']')) token += newline();
    } else if (token === '}' || token === ']') {
      depth--;
      if (tokens[i - 1] !== (token === '}' ? '{' : '[')) token = newline() + token;
    } else if (token === ',') token += newline();
    else if (token === ':') token += ' ';
    output.push(token);
  }
  return output.join('');
}

export function showText(surface, file, {api, copy}) {
  const cancel = new AbortController();
  const panel = document.createElement('section'); panel.className = 'text-preview';
  const tools = document.createElement('div'); tools.className = 'actions';
  const message = document.createElement('p'); message.setAttribute('role', 'status');
  $text(message, $t('loading_document'));
  const body = document.createElement('div'); body.className = 'text-body'; body.tabIndex = 0;
  panel.append(tools, message, body); surface.replaceChildren(panel);
  api('/api/text?' + new URLSearchParams({path: file.path}), {signal: cancel.signal}).then(data => {
    if (cancel.signal.aborted) return;
    const raw = data.text;
    let pretty, detail = '', view = 'raw', wrapped = false;
    if (file.ext === '.json' && !data.truncated) {
      try { pretty = prettyJSON(raw); view = 'formatted'; }
      catch (error) { detail = error instanceof SyntaxError ? $t('invalid_json_showing_raw_text') : $t('json_formatting_limit_showing_raw_text'); }
    } else if (file.ext === '.md') view = 'formatted';
    $text(message, joined([`${data.encoding} · `, $t('bytes', {p1: data.size}),
      data.truncated ? $t('showing_the_beginning_only_256_kib_limit') : '', detail], ''));
    function addButton(label, fn) {
      const button = document.createElement('button'); button.type = 'button'; $text(button, label);
      button.onclick = fn; tools.append(button); return button;
    }
    const toggle = file.ext === '.md' || pretty !== undefined ? addButton('', () => {
      view = view === 'raw' ? 'formatted' : 'raw'; render();
    }) : null;
    const wrap = addButton($t('wrap_lines'), () => { wrapped = !wrapped; render(); });
    setIconButton(addButton('', () => copy(raw, $t('raw_text_copied'))), 'copy', data.truncated ? $t('copy_visible_raw_text') : $t('copy_raw_text'));
    function render() {
      const md = file.ext === '.md' && view === 'formatted';
      if (toggle) $text(toggle, view === 'formatted' ? 'Raw' : file.ext === '.md' ? 'Markdown' : 'Pretty');
      body.dataset.wrap = String(wrapped); wrap.hidden = md; wrap.setAttribute('aria-pressed', String(wrapped));
      const text = view === 'formatted' && pretty !== undefined ? pretty : raw;
      const lines = text.split(/\r\n|\n|\r/);
      const shown = lines.slice(0, 6000);
      if (md) body.replaceChildren(markdown(shown));
      else {
        const list = document.createElement('ol'); list.className = 'code-lines';
        const items = document.createDocumentFragment();
        for (const line of shown) {
          const item = document.createElement('li'); $text(item, line || '\u200b'); items.append(item);
        }
        list.append(items); body.replaceChildren(list);
      }
      if (shown.length < lines.length) {
        const notice = document.createTextNode('');
        $text(notice, $t('only_the_first_6_000_lines_are')); body.append(notice);
      }
    }
    render();
  }).catch(error => { if (!cancel.signal.aborted) $text(message, errorText(error)); });
  return () => cancel.abort();
}
