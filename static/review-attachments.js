import {setIconButton} from './actions-menu.js';

export const attachmentKinds = {reference: '레퍼런스', photo: '사진', image_markup: '그림 마크업', '3d_sketch': '3D 스케치'};
const types = {'image/png': '.png', 'image/jpeg': '.jpg', 'image/webp': '.webp'};
const maxSize = 40 * 1024 ** 2;
const $ = id => document.getElementById(id);

export function filterImageFiles(files) {
  return [...(files ?? [])].filter(file => file && file.size > 0 && file.size <= maxSize && Object.hasOwn(types, file.type));
}

export function clipboardImages(event) {
  return [...(event.clipboardData?.items ?? [])]
    .filter(item => item.kind === 'file' && item.type.startsWith('image/'))
    .map(item => item.getAsFile())
    .filter(Boolean);
}

// Puts "#1 #2" into text at [start, end), padding with spaces only where the neighbours need them.
export function spliceRefs(text, refs, start = text.length, end = start) {
  const token = [refs].flat().filter(Boolean).join(' ');
  if (!token) return {text, cursor: end};
  const before = text.slice(0, Math.min(start, text.length)), after = text.slice(Math.min(end, text.length));
  const lead = before && !/\s$/.test(before) ? ' ' : '', trail = /^\s/.test(after) ? '' : ' ';
  return {text: `${before}${lead}${token}${trail}${after}`, cursor: before.length + lead.length + token.length + trail.length};
}

export function insertImageRef(textarea, refs, caret = null) {
  if (!textarea) return;
  const focused = document.activeElement === textarea, size = textarea.value.length;
  const start = caret?.start ?? (focused ? textarea.selectionStart : size);
  const end = caret?.end ?? (focused ? textarea.selectionEnd : size);
  const next = spliceRefs(textarea.value, refs, start, end);
  if (next.text === textarea.value) return;
  textarea.value = next.text;
  textarea.focus();
  textarea.setSelectionRange(next.cursor, next.cursor);
  textarea.dispatchEvent(new Event('input', {bubbles: true}));
}

// Attachment numbers are positions: after #number is removed, its tokens go and later ones shift down.
export function dropImageRef(text, number) {
  return text.replace(/(?<![\w#])#(\d+)\b( ?)/g, (match, digits, gap) => {
    const n = Number(digits);
    return n < number ? match : n === number ? '' : `#${n - 1}${gap}`;
  });
}

export function caretOf(textarea) {
  return document.activeElement === textarea ? {start: textarea.selectionStart, end: textarea.selectionEnd} : null;
}

// Preview shown above a review note: thumbnail, #N (click inserts it at the caret), × (removes the attachment).
export function attachmentChip({el, button, fileURL, item, ref, view, insert, remove}) {
  const chip = el('div', 'attachment-chip'), image = el('img');
  image.src = fileURL(item.path); image.alt = ''; image.loading = 'lazy';
  const thumb = button('', view, 'attachment-thumb'); thumb.append(image);
  const tag = button(ref, insert, 'attachment-ref');
  tag.title = `메모 커서 위치에 ${ref} 끼워넣기`; tag.setAttribute('aria-label', `메모에 ${ref} 끼워넣기`);
  const drop = setIconButton(button('', remove, 'attachment-remove'), 'trash', `${ref} 첨부 삭제`);
  // Keep the caret in the note while clicking the chip controls.
  tag.onmousedown = drop.onmousedown = event => event.preventDefault();
  function name(kind, memo) {
    thumb.title = `${ref} ${attachmentKinds[kind] ?? '첨부'}${memo ? ` · ${memo}` : ''}`;
    thumb.setAttribute('aria-label', `${thumb.title} 첨부 이미지 열기`);
  }
  name(item.kind, item.note);
  chip.append(thumb, tag, drop);
  return {chip, name};
}

function asImage(item) {
  return {path: item.path, name: item.path.split('/').at(-1), kind: 'image',
    attachment: {kind: item.kind, note: item.note, source: item.source ?? item.path}};
}
function attachmentBadge(el, kind) {
  const badge = el('span', 'attachment-badge', attachmentKinds[kind]); badge.dataset.kind = kind;
  return badge;
}

export function makeReviewAttachments({el, button, fileURL, api, jsonPost, change, action, studio, notify, owner, dropZone, markupPrefix,
  note, onAttached, onRemoved}) {
  const dialog = $('reference-dialog'), picker = $('review-image-picker'), kind = $('reference-kind');
  const attach = $('reference-attach'), sketch = $('reference-sketch'), close = $('reference-close');
  const state = $('reference-status');
  let incoming = [], assetId, pickerOwner;
  function pick(id) { pickerOwner = id; picker.click(); }
  function receive(files, id) {
    if (!files.length || dialog.open) return;
    if (!id) { notify('사진을 첨부할 애셋을 먼저 선택하세요.', true); return; }
    incoming = filterImageFiles(files);
    if (!incoming.length) { notify('PNG, JPEG, WebP 이미지(한 장당 40 MiB 이하)를 선택하세요.', true); return; }
    assetId = id;
    $('reference-files').replaceChildren(...incoming.map(file => el('li', '', file.name || '클립보드 이미지')));
    state.textContent = incoming.length < files.length ? '지원하지 않거나 40 MiB를 초과한 파일은 제외했습니다.' :
      incoming.length > 1 ? '여러 장은 바로 첨부할 수 있습니다. 스케치는 이미지 한 장을 선택하세요.' : '';
    attach.disabled = close.disabled = false; sketch.disabled = incoming.length !== 1;
    kind.value = 'reference'; dialog.showModal();
  }
  function upload(id, blob, {kind = 'photo', note, source} = {}) {
    const query = new URLSearchParams({asset_id: id, kind});
    if (note) query.set('note', note);
    if (source) query.set('source', source);
    return api(`/api/save-markup?${query}`, {method: 'POST', headers: {'X-Asset-Hub': '1', 'Content-Type': blob.type}, body: blob});
  }
  // Files outside the hub's own markup folder are only detached; the hub never unlinks them.
  function legacy(item) {
    const prefix = markupPrefix();
    return !prefix || !item.path.startsWith(prefix) || item.path.slice(prefix.length).includes('/');
  }
  function remove(id, item) {
    const target = {asset_id: id, path: item.path};
    return change(id, () => legacy(item) ? api('/api/review-attachment', jsonPost({...target, detach: true})) :
      api('/api/review-attachment?' + new URLSearchParams(target), {method: 'DELETE', headers: {'X-Asset-Hub': '1'}}));
  }
  close.onclick = () => dialog.close();
  dialog.oncancel = event => { if (close.disabled) event.preventDefault(); };
  dialog.onclose = () => { if (!dialog.open) incoming = []; };
  attach.onclick = async () => {
    attach.disabled = close.disabled = sketch.disabled = kind.disabled = true;
    const refs = [];
    try {
      const target = assetId, attachment = {kind: kind.value};
      while (incoming.length) {
        const result = await change(target, () => upload(target, incoming[0], attachment));
        incoming.shift(); refs.push(`#${result.markups.length}`);
        $('reference-files').firstElementChild.remove();
      }
      dialog.close();
      onAttached(target, refs);
      notify(`리뷰에 이미지 ${refs.join(', ')}을 첨부했습니다.`);
    } catch (error) { state.textContent = error.message; }
    finally { attach.disabled = close.disabled = kind.disabled = false; sketch.disabled = incoming.length !== 1; }
  };
  sketch.onclick = () => {
    const blob = incoming[0], attachment = {kind: kind.value};
    dialog.close();
    studio.open([{blob, name: blob.name || '클립보드 이미지', attachment}], null, assetId, true, true);
  };
  picker.onchange = () => { receive(picker.files, pickerOwner); picker.value = ''; };
  document.addEventListener('paste', event => {
    if (dialog.open || event.target?.closest?.('[data-paste-images]')) return;
    const images = clipboardImages(event);
    if (!images.length) return;
    event.preventDefault(); receive(images, owner());
  });
  dropZone($('stage-frame'), files => receive(files, owner()));
  dropZone($('studio-viewport'), files => receive(files, studio.owner()));

  function openFiles(entries, index, id) {
    const files = entries.map(asImage);
    if (files[index]) studio.open(files, files[index], id);
  }

  // strip: previews above the note. list: per-attachment kind/memo editing below it.
  function render(list, data, strip) {
    const entries = data.review.markups ?? [];
    const wasOpen = list.querySelector('details')?.open;
    list.replaceChildren(); strip.replaceChildren();
    if (!entries.length) return;
    const files = entries.map(asImage), manage = el('details', 'attachment-manage');
    manage.append(el('summary', '', `첨부 관리 · ${entries.length}개`)); manage.open = Boolean(wasOpen);
    for (const [index, item] of entries.entries()) {
      const ref = `#${index + 1}`;
      const file = files[index], row = el('article', 'attachment-card');
      const insert = () => insertImageRef(note(), ref);
      async function discard(ask) {
        if (ask && !window.confirm(legacy(item) ? '리뷰에서 첨부를 뺄까요? 이전 보관함의 파일은 그대로 둡니다.' :
          '리뷰에서 이 첨부와 저장된 사본을 삭제할까요?')) return;
        try {
          await remove(data.id, item);
          onRemoved(data.id, index + 1);
          notify(`첨부 ${ref}을 삭제했습니다.`);
        } catch (error) { notify(error.message, true); }
      }
      const preview = attachmentChip({el, button, fileURL, item, ref, insert,
        view: () => studio.open(files, file, data.id), remove: () => discard(false)});
      strip.append(preview.chip);

      const body = el('div', 'attachment-body'), top = el('div', 'attachment-top'), lead = el('div', 'attachment-lead');
      const tag = button(ref, insert, 'attachment-ref-inline');
      tag.title = `메모 커서 위치에 ${ref} 끼워넣기`; tag.onmousedown = event => event.preventDefault();
      const badge = attachmentBadge(el, item.kind);
      const actions = el('div', 'actions attachment-actions'), edit = el('div', 'attachment-edit');
      const type = el('select'); type.setAttribute('aria-label', '첨부 종류');
      type.append(...Object.entries(attachmentKinds).map(([key, label]) => new Option(label, key))); type.value = item.kind;
      const memo = el('input'); memo.value = item.note ?? ''; memo.maxLength = 240;
      memo.placeholder = '한 줄 메모'; memo.setAttribute('aria-label', '첨부 한 줄 메모');
      const update = button('저장', async () => {
        update.disabled = type.disabled = memo.disabled = true;
        try {
          const result = await change(data.id, () => api('/api/review-attachment', jsonPost({asset_id: data.id,
            path: item.path, kind: type.value, note: memo.value})), false);
          const saved = result.markups.find(entry => entry.path === item.path);
          badge.dataset.kind = saved.kind; badge.textContent = attachmentKinds[saved.kind];
          file.attachment.kind = saved.kind; file.attachment.note = memo.value = saved.note;
          preview.name(saved.kind, saved.note); notify('첨부 종류와 메모를 저장했습니다.');
        } catch (error) { notify(error.message, true); }
        finally { update.disabled = type.disabled = memo.disabled = false; }
      });
      memo.onkeydown = event => {
        if (event.key === 'Enter' && !event.isComposing && !event.ctrlKey) { event.preventDefault(); update.click(); }
      };
      lead.append(tag, badge); top.append(lead, type); edit.append(memo, update);
      actions.append(setIconButton(button('', () => studio.open(files, file, data.id, true), 'quiet'), 'pencil', '다시 스케치'),
        setIconButton(button('', () => action('explorer', item.path), 'quiet'), 'folderOpen', '파일 위치'),
        setIconButton(button('', () => discard(true), 'quiet studio-danger'), 'trash', '첨부 삭제'));
      body.append(top, edit); row.append(body, actions); manage.append(row);
    }
    list.append(manage);
  }
  function zone(id, openSketch) {
    const node = el('details', 'attachment-drop');
    const toggle = setIconButton(el('summary'), 'clip', '이미지 첨부',
      '이미지 첨부 · 끌어오거나 메모에 Ctrl+V로 붙여넣을 수 있습니다.');
    const choices = el('div', 'actions');
    choices.append(button('스케치', () => {
      node.open = false;
      if (!openSketch()) pick(id);
    }, 'quiet'), button('사진 · 레퍼런스', () => { node.open = false; pick(id); }, 'quiet'));
    node.append(toggle, choices);
    dropZone(node, files => receive(files, id));
    return node;
  }
  return {render, zone, upload, remove, openFiles};
}
