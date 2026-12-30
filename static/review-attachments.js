import {t as $t, text as $text, prop as $prop, attr as $attr, option as $option, live as $live, joined, errorText} from './i18n.js';
import {setIconButton} from './actions-menu.js';
import {afar} from './touch.js';

export const attachmentKinds = {reference: $t('reference'), photo: $t('photo'), image_markup: $t('image_markup'), '3d_sketch': $t('3d_sketch')};
const maxSize = 40 * 1024 ** 2;
const $ = id => document.getElementById(id);

// The hub stores PNG, JPEG and WebP and tells them apart by their first bytes; a name and a browser type can say anything.
function stored(head) {
  const at = (offset, mark) => [...mark].every((char, index) => head[offset + index] === char.charCodeAt(0));
  return at(0, '\x89PNG\r\n\x1a\n') || at(0, '\xff\xd8\xff') || at(0, 'RIFF') && at(8, 'WEBP');
}

// The file as the hub takes it: any other picture this browser can open goes as PNG. Throws for one it cannot open.
async function asStored(file) {
  if (stored(new Uint8Array(await file.slice(0, 12).arrayBuffer()))) return file;
  const picture = await createImageBitmap(file), canvas = document.createElement('canvas');
  canvas.width = picture.width; canvas.height = picture.height;
  canvas.getContext('2d').drawImage(picture, 0, 0);
  picture.close();
  const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
  if (!blob) throw new Error('The canvas cannot hold this picture.');
  return new File([blob], file.name, {type: blob.type});
}

// Picked, dropped or pasted files as pictures to upload: whether one was too large, and which would not open.
// The list is copied before the first await, as a drop or a file picker empties its own.
export async function readImageFiles(files) {
  const images = [], closed = [];
  let large = false;
  for (const file of [...(files ?? [])]) {
    if (file.size > maxSize) { large = true; continue; }
    try {
      const image = await asStored(file);
      if (image.size > maxSize) large = true; else images.push(image);
    } catch { closed.push(file.name || $t('clipboard_image')); }
  }
  const unopened = closed.length ? $t('this_browser_cannot_open_as_a_picture', {p1: joined(closed, ', ')}) : null;
  return {images, large, unopened};
}

// A refusal names the file it is about.
export function fileError(file, error) {
  const name = file.name || $t('clipboard_image'), reason = errorText(error);
  return $live(() => `${name}: ${reason}`);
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
  image.src = fileURL(item.path); $prop(image, 'alt', ''); image.loading = 'lazy';
  const thumb = button('', view, 'attachment-thumb'); thumb.append(image);
  const tag = button(ref, insert, 'attachment-ref');
  $prop(tag, 'title', $t('insert_at_the_note_cursor', {p1: ref})); $attr(tag, 'aria-label', $t('insert_into_note', {p1: ref}));
  const drop = setIconButton(button('', remove, 'attachment-remove'), 'trash', $t('remove_attachment', {p1: ref}));
  // Keep the caret in the note while clicking the chip controls.
  tag.onmousedown = drop.onmousedown = event => event.preventDefault();
  function name(kind, memo) {
    $prop(thumb, 'title', $live(() => `${ref} ${attachmentKinds[kind] ?? $t('attachment')}${memo ? ` · ${memo}` : ''}`));
    $attr(thumb, 'aria-label', $t('open_attached_image_2', {p1: thumb.title}));
  }
  name(item.kind, item.note);
  chip.append(thumb, tag, drop);
  return {chip, name};
}

// The pictures of a round that is over, each opening its file.
export function attachmentLinks({el, fileURL}, entries) {
  const files = el('div', 'attachment-chips');
  for (const [index, item] of entries.entries()) {
    const ref = `#${index + 1}`;
    const link = el('a', 'attachment-thumb'), image = el('img');
    link.href = fileURL(item.path); link.target = '_blank'; link.rel = 'noopener';
    $prop(link, 'title', $live(() => `${ref} ${item.note || $t('open_attached_image')}`));
    image.src = link.href; $prop(image, 'alt', link.title); image.loading = 'lazy';
    link.append(image); files.append(link);
  }
  return files;
}

function asImage(item) {
  return {path: item.path, name: item.path.split('/').at(-1), kind: 'image',
    attachment: {kind: item.kind, note: item.note, source: item.source ?? item.path}};
}
function attachmentBadge(el, kind) {
  const badge = el('span', 'attachment-badge', attachmentKinds[kind]); badge.dataset.kind = kind;
  return badge;
}

// `nobody` is what to say when a picture comes and `owner` names no one to take it.
export function makeReviewAttachments({el, button, fileURL, api, jsonPost, change, action, studio, notify, owner, nobody, dropZone,
  markupPrefix, note, onAttached, onRemoved}) {
  const dialog = $('reference-dialog'), picker = $('review-image-picker'), kind = $('reference-kind');
  const attach = $('reference-attach'), sketch = $('reference-sketch'), close = $('reference-close');
  const state = $('reference-status');
  // `typing` is the text the user was in when the dialog came up, and where in it.
  let incoming = [], assetId, pickerOwner, typing;
  function pick(id) { pickerOwner = id; picker.click(); }
  async function receive(files, id) {
    if (!files.length || dialog.open) return;
    if (!id) { notify(nobody, true); return; }
    const {images, large, unopened} = await readImageFiles(files);
    if (dialog.open) return;
    const tooLarge = large && (images.length ? $t('unsupported_files_and_files_above_40_mib') : $t('choose_png_jpeg_or_webp_images_up'));
    const skipped = joined([tooLarge, unopened].filter(Boolean), ' ');
    if (!images.length) { notify(skipped, true); return; }
    incoming = images;
    assetId = id;
    $('reference-files').replaceChildren(...incoming.map(file => el('li', '', file.name || $t('clipboard_image'))));
    $text(state, large || unopened ? skipped :
      incoming.length > 1 ? $t('you_can_attach_multiple_images_at_once') : '');
    attach.disabled = close.disabled = false; sketch.disabled = incoming.length !== 1;
    const field = document.activeElement;
    typing = field.matches('textarea') ? {field, ...caretOf(field)} : null;
    kind.value = 'reference'; dialog.showModal();
  }
  function upload(id, blob, {kind = 'photo', note, source} = {}) {
    const query = new URLSearchParams({asset_id: id, kind});
    if (note) query.set('note', note);
    if (source) query.set('source', source);
    return api(`/api/save-markup?${query}`, {method: 'POST', headers: {'X-Asset-Hub': '1', 'Content-Type': blob.type}, body: blob});
  }
  /* Pictures put straight into a text, without the question what they are: attached as photos one after the other, and
     `insert(refs)` writes their numbers there. It returns false when that text is no longer on show. */
  async function addPhotos(id, files, insert) {
    const {images, large, unopened} = await readImageFiles(files);
    const skipped = [large && $t('only_png_jpeg_or_webp_images_up'), unopened].filter(Boolean);
    if (!images.length) { notify(joined(skipped, ' '), true); return; }
    const refs = [];
    let file;
    try {
      for (file of images) {
        const result = await change(id, () => upload(id, file, {kind: 'photo'}));
        refs.push(`#${result.markups.length}`);
      }
      if (insert(refs)) notify(joined([$t('photos_attached', {p1: refs.join(', ')}), ...skipped], ' · '), skipped.length > 0);
    } catch (error) { notify(fileError(file, error), true); }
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
    let file;
    try {
      const target = assetId, attachment = {kind: kind.value};
      while (incoming.length) {
        file = incoming[0];
        const result = await change(target, () => upload(target, file, attachment));
        incoming.shift(); refs.push(`#${result.markups.length}`);
        $('reference-files').firstElementChild.remove();
      }
      dialog.close();
      // Closing gives the text its focus back with the caret at its start.
      typing?.field.setSelectionRange(typing.start, typing.end);
      onAttached(target, refs);
      notify($t('images_attached_to_review', {p1: refs.join(', ')}));
    } catch (error) { $text(state, fileError(file, error)); }
    finally { attach.disabled = close.disabled = kind.disabled = false; sketch.disabled = incoming.length !== 1; }
  };
  sketch.onclick = () => {
    const blob = incoming[0], attachment = {kind: kind.value};
    dialog.close();
    studio.open([{blob, name: blob.name || $t('clipboard_image'), attachment}], null, assetId, true, true);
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

  // strip: previews above the note. list: per-attachment kind/memo editing below it. `text` is that note.
  function render(list, data, strip, text = note) {
    const entries = data.review.markups ?? [];
    const wasOpen = list.querySelector('details')?.open;
    list.replaceChildren(); strip.replaceChildren();
    if (!entries.length) return;
    const files = entries.map(asImage), manage = el('details', 'attachment-manage');
    manage.append(el('summary', '', $t('manage_attachments', {p1: entries.length}))); manage.open = Boolean(wasOpen);
    for (const [index, item] of entries.entries()) {
      const ref = `#${index + 1}`;
      const file = files[index], row = el('article', 'attachment-card');
      const insert = () => insertImageRef(text(), ref);
      async function discard(ask) {
        if (ask && !window.confirm(String(legacy(item) ? $t('remove_the_attachment_from_the_review_the') :
          $t('remove_this_attachment_and_its_saved_copy')))) return;
        try {
          await remove(data.id, item);
          onRemoved(data.id, index + 1);
          notify($t('attachment_removed', {p1: ref}));
        } catch (error) { notify(errorText(error), true); }
      }
      const preview = attachmentChip({el, button, fileURL, item, ref, insert,
        view: () => studio.open(files, file, data.id), remove: () => discard(false)});
      strip.append(preview.chip);

      const body = el('div', 'attachment-body'), top = el('div', 'attachment-top'), lead = el('div', 'attachment-lead');
      const tag = button(ref, insert, 'attachment-ref-inline');
      $prop(tag, 'title', $t('insert_at_the_note_cursor', {p1: ref})); tag.onmousedown = event => event.preventDefault();
      const badge = attachmentBadge(el, item.kind);
      const actions = el('div', 'actions attachment-actions'), edit = el('div', 'attachment-edit');
      const type = el('select'); $attr(type, 'aria-label', $t('attachment_type'));
      type.append(...Object.entries(attachmentKinds).map(([key, label]) => $option(key, label))); type.value = item.kind;
      const memo = el('input'); memo.value = item.note ?? ''; memo.maxLength = 240;
      $prop(memo, 'placeholder', $t('one_line_note')); $attr(memo, 'aria-label', $t('one_line_attachment_note'));
      const update = button($t('save'), async () => {
        update.disabled = type.disabled = memo.disabled = true;
        try {
          const result = await change(data.id, () => api('/api/review-attachment', jsonPost({asset_id: data.id,
            path: item.path, kind: type.value, note: memo.value})), false);
          const saved = result.markups.find(entry => entry.path === item.path);
          badge.dataset.kind = saved.kind; $text(badge, attachmentKinds[saved.kind]);
          file.attachment.kind = saved.kind; file.attachment.note = memo.value = saved.note;
          preview.name(saved.kind, saved.note); notify($t('attachment_type_and_note_saved'));
        } catch (error) { notify(errorText(error), true); }
        finally { update.disabled = type.disabled = memo.disabled = false; }
      });
      memo.onkeydown = event => {
        if (event.key === 'Enter' && !event.isComposing && !event.ctrlKey) { event.preventDefault(); update.click(); }
      };
      lead.append(tag, badge); top.append(lead, type); edit.append(memo, update);
      actions.append(setIconButton(button('', () => studio.open(files, file, data.id, true), 'quiet'), 'pencil', $t('sketch_again')),
        ...(afar ? [] : [setIconButton(button('', () => action('explorer', item.path), 'quiet'), 'folderOpen', $t('file_location'))]),
        setIconButton(button('', () => discard(true), 'quiet studio-danger'), 'trash', $t('remove_attachment_2')));
      body.append(top, edit); row.append(body, actions); manage.append(row);
    }
    list.append(manage);
  }
  function zone(id, openSketch) {
    const node = el('details', 'attachment-drop');
    const toggle = setIconButton(el('summary'), 'clip', $t('attach_image'),
      $t('attach_image_drag_it_here_or_paste'));
    const choices = el('div', 'actions');
    choices.append(button($t('sketch'), () => {
      node.open = false;
      if (!openSketch()) pick(id);
    }, 'quiet'), button($t('photo_reference'), () => { node.open = false; pick(id); }, 'quiet'));
    node.append(toggle, choices);
    dropZone(node, files => receive(files, id));
    return node;
  }
  return {render, zone, upload, addPhotos, remove, openFiles};
}
