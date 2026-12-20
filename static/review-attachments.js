export const attachmentKinds = {reference: '레퍼런스', photo: '사진', image_markup: '그림 마크업', '3d_sketch': '3D 스케치'};
const types = {'image/png': '.png', 'image/jpeg': '.jpg', 'image/webp': '.webp'};
const maxSize = 40 * 1024 ** 2;
const $ = id => document.getElementById(id);

function asImage(item) {
  return {path: item.path, name: item.path.split('/').at(-1), kind: 'image',
    attachment: {kind: item.kind, note: item.note, source: item.source ?? item.path}};
}
function attachmentBadge(el, kind) {
  const badge = el('span', 'attachment-badge', attachmentKinds[kind]); badge.dataset.kind = kind;
  return badge;
}

export function makeReviewAttachments({el, button, fileURL, api, jsonPost, change, action, studio, notify, owner, dropZone, markupPrefix}) {
  const dialog = $('reference-dialog'), picker = $('review-image-picker'), kind = $('reference-kind');
  const attach = $('reference-attach'), sketch = $('reference-sketch'), close = $('reference-close');
  const state = $('reference-status');
  let incoming = [], assetId, pickerOwner;
  function pick(id) { pickerOwner = id; picker.click(); }
  function receive(files, id) {
    if (!files.length || dialog.open) return;
    if (!id) { notify('사진을 첨부할 애셋을 먼저 선택하세요.', true); return; }
    incoming = [...files].filter(file => file.size && file.size <= maxSize && Object.hasOwn(types, file.type));
    if (!incoming.length) { notify('PNG, JPEG, WebP 이미지(한 장당 40 MiB 이하)를 선택하세요.', true); return; }
    assetId = id;
    $('reference-files').replaceChildren(...incoming.map(file => el('li', '', file.name || '클립보드 이미지')));
    state.textContent = incoming.length < files.length ? '지원하지 않거나 40 MiB를 초과한 파일은 제외했습니다.' :
      incoming.length > 1 ? '여러 장은 바로 첨부할 수 있습니다. 스케치는 이미지 한 장을 선택하세요.' : '';
    attach.disabled = close.disabled = false; sketch.disabled = incoming.length !== 1;
    kind.value = 'reference'; dialog.showModal();
  }
  function upload(id, blob, {kind, note, source}) {
    const query = new URLSearchParams({asset_id: id, kind});
    if (note) query.set('note', note);
    if (source) query.set('source', source);
    return api(`/api/save-markup?${query}`, {method: 'POST', headers: {'X-Asset-Hub': '1', 'Content-Type': blob.type}, body: blob});
  }
  close.onclick = () => dialog.close();
  dialog.oncancel = event => { if (close.disabled) event.preventDefault(); };
  dialog.onclose = () => { if (!dialog.open) incoming = []; };
  attach.onclick = async () => {
    attach.disabled = close.disabled = sketch.disabled = kind.disabled = true;
    let added = 0;
    try {
      const target = assetId, attachment = {kind: kind.value};
      while (incoming.length) {
        await change(target, () => upload(target, incoming[0], attachment));
        incoming.shift(); added++;
        $('reference-files').firstElementChild.remove();
      }
      dialog.close(); notify(`리뷰에 이미지 ${added}장을 첨부했습니다.`);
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
    if (dialog.open) return;
    const images = [...(event.clipboardData?.items ?? [])].filter(item => item.kind === 'file' && item.type.startsWith('image/'))
      .map(item => item.getAsFile()).filter(Boolean);
    if (!images.length) return;
    event.preventDefault(); receive(images, owner());
  });
  dropZone($('stage-frame'), files => receive(files, owner()));
  dropZone($('studio-viewport'), files => receive(files, studio.owner()));

  function render(list, data) {
    const entries = data.review.markups ?? [];
    const wasOpen = list.querySelector('details')?.open;
    list.replaceChildren();
    if (!entries.length) return;
    const files = entries.map(asImage), chips = el('div', 'attachment-chips'), manage = el('details', 'attachment-manage');
    manage.append(el('summary', '', `첨부 관리 · ${entries.length}개`)); manage.open = Boolean(wasOpen);
    const prefix = markupPrefix();
    for (const [index, item] of entries.entries()) {
      const file = files[index], row = el('article', 'attachment-card');
      const view = () => studio.open(files, file, data.id);
      const image = el('img'); image.src = fileURL(item.path); image.alt = ''; image.loading = 'lazy';
      const thumb = button('', view, 'attachment-thumb'); thumb.append(image);
      function nameChip(kind, memo) {
        thumb.title = `${attachmentKinds[kind]} · ${memo || file.name}`;
        thumb.setAttribute('aria-label', `${thumb.title} 크게 보기`);
      }
      nameChip(item.kind, item.note); chips.append(thumb);
      const body = el('div', 'attachment-body'), top = el('div', 'attachment-top');
      const badge = attachmentBadge(el, item.kind);
      const actions = el('div', 'actions attachment-actions'), edit = el('div', 'attachment-edit');
      const type = el('select'); type.setAttribute('aria-label', '첨부 종류');
      type.append(...Object.entries(attachmentKinds).map(([key, label]) => new Option(label, key))); type.value = item.kind;
      const note = el('input'); note.value = item.note ?? ''; note.maxLength = 240;
      note.placeholder = '한 줄 메모'; note.setAttribute('aria-label', '첨부 한 줄 메모');
      const update = button('저장', async () => {
        update.disabled = type.disabled = note.disabled = true;
        try {
          const result = await change(data.id, () => api('/api/review-attachment', jsonPost({asset_id: data.id,
            path: item.path, kind: type.value, note: note.value})), false);
          const saved = result.markups.find(entry => entry.path === item.path);
          badge.dataset.kind = saved.kind; badge.textContent = attachmentKinds[saved.kind];
          file.attachment.kind = saved.kind; file.attachment.note = note.value = saved.note;
          nameChip(saved.kind, saved.note); notify('첨부 종류와 메모를 저장했습니다.');
        } catch (error) { notify(error.message, true); }
        finally { update.disabled = type.disabled = note.disabled = false; }
      });
      note.onkeydown = event => {
        if (event.key === 'Enter' && !event.isComposing && !event.ctrlKey) { event.preventDefault(); update.click(); }
      };
      const legacy = !prefix || !item.path.startsWith(prefix) || item.path.slice(prefix.length).includes('/');
      const remove = button('삭제', async () => {
        if (!window.confirm(legacy ? '리뷰에서 첨부를 뺄까요? 이전 보관함의 파일은 그대로 둡니다.' : '리뷰에서 이 첨부와 저장된 사본을 삭제할까요?')) return;
        remove.disabled = true;
        const target = {asset_id: data.id, path: item.path};
        try {
          await change(data.id, () => legacy ? api('/api/review-attachment', jsonPost({...target, detach: true})) :
            api('/api/review-attachment?' + new URLSearchParams(target), {method: 'DELETE', headers: {'X-Asset-Hub': '1'}}));
          notify('리뷰에서 첨부를 삭제했습니다.');
        } catch (error) { notify(error.message, true); }
        finally { remove.disabled = false; }
      }, 'quiet studio-danger');
      top.append(badge, type);
      edit.append(note, update);
      actions.append(button('다시 스케치', () => studio.open(files, file, data.id, true), 'quiet'),
        button('파일 위치', () => action('explorer', item.path), 'quiet'), remove);
      body.append(top, edit); row.append(body, actions); manage.append(row);
    }
    list.append(chips, manage);
  }
  function zone(id, openSketch) {
    const node = el('details', 'attachment-drop');
    const toggle = el('summary', '', '+ 첨부');
    toggle.title = '이미지를 끌어오거나 Ctrl+V로 붙여넣을 수 있어요.';
    const choices = el('div', 'actions');
    choices.append(button('스케치', () => {
      node.open = false;
      if (!openSketch()) pick(id);
    }, 'quiet'), button('사진 · 레퍼런스', () => { node.open = false; pick(id); }, 'quiet'));
    node.append(toggle, choices);
    dropZone(node, files => receive(files, id));
    return node;
  }
  return {render, zone, upload};
}
