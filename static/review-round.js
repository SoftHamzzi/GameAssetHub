const dateFormat = new Intl.DateTimeFormat('ko-KR', {dateStyle: 'medium', timeStyle: 'short'});
const reviewLabels = {approved: '승인', changes: '수정요청', hold: '보류'};

const basename = path => path.split('/').at(-1);
const escapePattern = text => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

export function pictureReferences(files = []) {
  const byName = new Map();
  for (const {path} of files) {
    const name = basename(path);
    byName.set(name, byName.has(name) ? null : path);
  }
  const bare = [...byName].filter(([, path]) => path).map(([name]) => name)
    .sort((a, b) => b.length - a.length).map(escapePattern);
  const explicit = String.raw`\[\[image:([^\]\r\n]*)\]\]`;
  // Korean particles may follow an extension without a space: "Front.png를".
  const names = bare.length ? String.raw`|(?<![\p{L}\p{N}_.\-/\\])(?:${bare.join('|')})(?![\w\-/\\]|\.[\p{L}\p{N}_])` : '';
  const pattern = new RegExp(explicit + names, 'gu');
  return function* references(text) {
    let cursor = 0;
    for (const match of text.matchAll(pattern)) {
      const path = match[1] ?? byName.get(match[0]);
      if (!path || /[:\\[\]\x00-\x1f\x7f]/.test(path) ||
          path.split('/').some(part => !part || part === '.' || part === '..')) continue;
      if (match.index > cursor) yield {text: text.slice(cursor, match.index)};
      yield {text: basename(path), path};
      cursor = match.index + match[0].length;
    }
    if (cursor < text.length) yield {text: text.slice(cursor)};
  };
}

export function requestPictures({el, button, open, current}, files = []) {
  const references = pictureReferences(files);
  function text(tag, className, value, linkedOnly = false) {
    const parts = [...references(value)];
    if (linkedOnly && !parts.some(part => part.path)) return null;
    const node = el(tag, className);
    for (const part of parts) {
      if (!part.path) { node.append(part.text); continue; }
      const link = el('a', 'review-picture-link', part.text);
      link.title = part.path;
      link.href = '/?' + new URLSearchParams({folder: part.path.split('/').slice(0, -1).join('/'), file: part.path});
      link.onclick = event => {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault(); open(part.path);
      };
      node.append(link);
    }
    return node;
  }
  function strip() {
    if (!files.length) return null;
    const node = el('div', 'request-pictures');
    node.setAttribute('role', 'group'); node.setAttribute('aria-label', '검토 그림');
    for (const [index, {path, caption}] of files.entries()) {
      const control = button('', () => open(path), 'request-picture');
      control.dataset.reviewPicture = path;
      control.setAttribute('aria-pressed', String(current() === path));
      control.title = path;
      control.append(el('b', '', `그림 ${index + 1}`), el('span', '', caption || basename(path)));
      node.append(control);
    }
    return node;
  }
  return {text, strip,
    // Keep sent answer controls inert; only request links remain navigable.
    lockedLinks({question, options}) {
      return [question && text('p', 'round-question', question, true),
        ...(options ?? []).map(({key, label}) => text('p', '', `${key}  ${label}`, true))].filter(Boolean);
    }};
}

function time(el, stamp, prefix) {
  const date = new Date(stamp);
  if (!stamp || !Number.isFinite(date.getTime())) return null;
  const node = el('time', '', `${prefix}${dateFormat.format(date)}`);
  node.dateTime = stamp;
  return node;
}

export function roundBadge(el, info, {compact = false} = {}) {
  if (!info) return null;
  const phrase = `판 ${info.round} · ${info.label}`;
  const node = el(compact ? 'small' : 'div', `round-badge${compact ? ' round-compact' : ''}`);
  node.dataset.roundState = info.state;
  if (compact && !info.editable) node.classList.add('round-locked');
  node.append(el(compact ? 'span' : 'strong', '', phrase));
  const details = [];
  if (info.requested_at) details.push(time(el, info.requested_at, '도착 '));
  if (info.sent_at) details.push(time(el, info.sent_at, '보낸 시각 '));
  if (info.at !== info.sent_at && info.at !== info.requested_at) details.push(time(el, info.at, ''));
  for (const detail of details.filter(Boolean)) if (!compact) node.append(detail);
  if (info.ai_note && !compact) node.append(el('p', '', info.ai_note));
  node.title = [phrase, ...details.filter(Boolean).map(item => item.textContent), info.ai_note].filter(Boolean).join(' · ');
  return node;
}

export function roundPresentation(info, reopened) {
  const wasSent = info && !info.editable;
  return {
    locked: Boolean(wasSent && !reopened),
    banner: wasSent && reopened ? {...info, state: 'corrected', label: '고침, 다시 보내야 함',
      ai_note: null} : info,
  };
}

export function lockRound(el, form, edit) {
  const region = el('div', 'locked-review');
  region.setAttribute('role', 'group');
  region.setAttribute('aria-label', '보낸 답변, 읽기 전용');
  form.classList.add('round-locked');
  form.inert = true;
  region.append(el('strong', 'round-stamp', '보냄'), form, edit);
  return region;
}

export function sentRound({el, fileURL, pictures}, snapshot) {
  if (!snapshot) return null;
  const details = el('details', 'sent-round');
  const header = el('summary');
  header.append(el('strong', 'round-stamp', '보냄'), document.createTextNode(' 보낸 답변'));
  details.append(header);
  const choice = snapshot.choice ?? {}, request = snapshot.review_request ?? {};
  const status = reviewLabels[snapshot.status];
  if (status) details.append(el('strong', '', status));
  const view = pictures(request.files);
  const strip = view.strip();
  if (strip) details.append(strip);
  if (request.question) details.append(view.text('p', 'round-question', request.question));
  const choices = el('ul', 'sent-options');
  for (const option of request.options ?? []) {
    const entry = view.text('li', '', `${(choice.picked ?? []).includes(option.key) ? '☑' : '☐'} ${option.key}  ${option.label}`);
    if (choice.option_notes?.[option.key]) entry.append(el('p', '', choice.option_notes[option.key]));
    choices.append(entry);
  }
  if (choice.other || choice.other_checked) choices.append(el('li', '', `☑ 기타${choice.other ? `: ${choice.other}` : ''}`));
  if (choices.children.length) details.append(choices);
  if (choice.reason) details.append(el('p', '', `이유: ${choice.reason}`));
  if (snapshot.notes) details.append(el('p', '', `메모: ${snapshot.notes}`));
  if (snapshot.markups?.length) {
    const pictures = el('div', 'attachment-chips');
    snapshot.markups.forEach((item, index) => {
      const ref = el('a', 'attachment-thumb'); ref.href = fileURL(item.path);
      ref.target = '_blank'; ref.rel = 'noopener'; ref.title = item.note || '보낸 첨부 이미지 열기';
      const image = el('img'); image.src = ref.href; image.alt = `#${index + 1} ${ref.title}`; image.loading = 'lazy';
      ref.append(image); pictures.append(ref);
    });
    details.append(pictures);
  }
  return details;
}
