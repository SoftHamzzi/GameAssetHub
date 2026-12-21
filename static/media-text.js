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
      node.textContent = code ?? strong ?? em;
    } else if (!image) {
      try {
        const url = new URL(href);
        if (['http:', 'https:', 'mailto:'].includes(url.protocol)) {
          node = document.createElement('a'); node.href = url.href;
          node.target = '_blank'; node.rel = 'noopener noreferrer'; node.textContent = label;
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

export function showText(surface, file, {api, fileURL, copy}) {
  const cancel = new AbortController();
  const panel = document.createElement('section'); panel.className = 'text-preview';
  const tools = document.createElement('div'); tools.className = 'actions';
  const message = document.createElement('p'); message.setAttribute('role', 'status');
  message.textContent = '문서를 읽고 있습니다…';
  const body = document.createElement('div'); body.className = 'text-body'; body.tabIndex = 0;
  const download = document.createElement('a'); download.href = fileURL(file.path) + '?download=1';
  download.className = 'button quiet'; setIconButton(download, 'download', '원본 다운로드'); tools.append(download);
  panel.append(tools, message, body); surface.replaceChildren(panel);
  api('/api/text?' + new URLSearchParams({path: file.path}), {signal: cancel.signal}).then(data => {
    if (cancel.signal.aborted) return;
    const raw = data.text;
    let pretty, detail = '', view = 'raw', wrapped = false;
    if (file.ext === '.json' && !data.truncated) {
      try { pretty = prettyJSON(raw); view = 'formatted'; }
      catch (error) { detail = error instanceof SyntaxError ? ' · JSON 구문 오류: 원문 표시' : ' · JSON 서식 한도: 원문 표시'; }
    } else if (file.ext === '.md') view = 'formatted';
    message.textContent = `${data.encoding} · ${data.size.toLocaleString()} bytes${data.truncated ? ' · 앞부분만 표시 (256 KiB 제한)' : ''}${detail}`;
    function addButton(label, fn) {
      const button = document.createElement('button'); button.type = 'button'; button.textContent = label;
      button.onclick = fn; tools.append(button); return button;
    }
    const toggle = file.ext === '.md' || pretty !== undefined ? addButton('', () => {
      view = view === 'raw' ? 'formatted' : 'raw'; render();
    }) : null;
    const wrap = addButton('줄바꿈', () => { wrapped = !wrapped; render(); });
    setIconButton(addButton('', () => copy(raw, '원문을 복사했습니다.')), 'copy', data.truncated ? '표시 원문 복사' : '원문 복사');
    function render() {
      const md = file.ext === '.md' && view === 'formatted';
      if (toggle) toggle.textContent = view === 'formatted' ? 'Raw' : file.ext === '.md' ? 'Markdown' : 'Pretty';
      body.dataset.wrap = String(wrapped); wrap.hidden = md; wrap.setAttribute('aria-pressed', String(wrapped));
      const text = view === 'formatted' && pretty !== undefined ? pretty : raw;
      const lines = text.split(/\r\n|\n|\r/);
      const shown = lines.slice(0, 6000);
      if (md) body.replaceChildren(markdown(shown));
      else {
        const list = document.createElement('ol'); list.className = 'code-lines';
        const items = document.createDocumentFragment();
        for (const line of shown) {
          const item = document.createElement('li'); item.textContent = line || '\u200b'; items.append(item);
        }
        list.append(items); body.replaceChildren(list);
      }
      if (shown.length < lines.length) body.append('화면에는 처음 6,000줄만 표시합니다.');
    }
    render();
  }).catch(error => { if (!cancel.signal.aborted) message.textContent = error.message; });
  return () => cancel.abort();
}
