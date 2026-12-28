import {t as $t, text as $text, prop as $prop, attr as $attr, live as $live, numberFormat as $numberFormat,
  dateFormat as $dateFormat, errorText, joined, message, catalogLabel} from './i18n.js';
import {bytes} from './studio-browser.js';
import {optionRecommendation} from './review-round.js';
import {hubIcon, setIconButton} from './actions-menu.js';
import {afar} from './touch.js';
import {asksForFixes, noteHint, noteLabel} from './review-result.js';
import {caretOf, clipboardImages, dropImageRef} from './review-attachments.js';
const $ = id => document.getElementById(id);
const time = $dateFormat({dateStyle: 'medium', timeStyle: 'short'});
const number = $numberFormat({maximumFractionDigits: 3});
const colors = {0: $t('grayscale'), 2: 'RGB', 3: $t('indexed_color'), 4: $t('grayscale_alpha'), 6: 'RGBA'};
const sidecar = /^(?:licen[cs]e|readme|copying|notice)(?:\.|$)|(?:manifest|export[_. -]?report).*\.json$/i;
const closeOption = new WeakMap();
document.addEventListener('click', event => {
  // An open note keeps its place while the answer around it is pressed: only another note or an empty spot folds it.
  if (event.target.closest('.review-option>label, .review-buttons, .review-submit')) return;
  const control = event.target.closest('.review-choice-field, .review-note-link');
  for (const option of document.querySelectorAll('.review-option[data-note-open]')) {
    if (!option.contains(control)) closeOption.get(option)();
  }
});

/* Fields of the answer form that are not a note on one option. The hub asks for the reason only while it keeps a
   preference log, and otherwise for what to fix. Text already in the other one stays until it is emptied. */
const FIX = '', REASON = ':reason';

export function choiceDraft(choice, recommended, saved) {
  return {picked: saved ? choice?.picked ?? [] : recommended ?? [], other: choice?.other ?? '', reason: choice?.reason ?? '',
    otherChecked: Boolean(choice?.other || choice?.other_checked), optionNotes: choice?.option_notes ?? {},
    usedPrecheck: saved ? choice?.used_precheck === true : Boolean(recommended?.length), activeField: null, openNote: null, noteOpen: false};
}

export function choiceFields(draft) {
  return {notes: draft.notes, picked: draft.picked, other: draft.otherChecked ? draft.other : '', reason: draft.reason,
    option_notes: draft.optionNotes, other_checked: draft.otherChecked, used_precheck: draft.usedPrecheck};
}

// What the hub keeps of a form that is not saved, and back. Unlike a saved answer it holds what is only half done.
export function draftAnswer({status, tags, pendingTag, decided, notes, picked, other, otherChecked, reason, optionNotes, usedPrecheck}) {
  return {status, tags: [...tags], pending_tag: pendingTag, decided, notes, picked: [...picked], other, other_checked: otherChecked, reason,
    option_notes: {...optionNotes}, used_precheck: usedPrecheck};
}
export function draftFields({pending_tag: pendingTag, other_checked: otherChecked, option_notes: optionNotes, used_precheck: usedPrecheck, ...same}) {
  const fields = {...same, pendingTag, otherChecked, optionNotes, usedPrecheck};
  return Object.fromEntries(Object.entries(fields).filter(([, value]) => value !== undefined));
}

export function choiceInput(host, key = host?.querySelector('.review-choice')?.dataset.activeField) {
  return (key == null ? null : host?.querySelector(`textarea[data-choice-field="${CSS.escape(key)}"]`)) ??
    host?.querySelector('.review-text textarea');
}

function choiceText(draft, key) {
  return key === FIX ? draft.notes : key === REASON ? draft.reason : Object.hasOwn(draft.optionNotes, key) ? draft.optionNotes[key] : '';
}

function setChoiceText(draft, key, text) {
  if (key === FIX) draft.notes = text;
  else if (key === REASON) draft.reason = text;
  else draft.optionNotes = {...draft.optionNotes, [key]: text};
}

export function dropChoiceRef(host, number) {
  for (const field of host.querySelectorAll('textarea[data-choice-field], .review-other')) {
    const next = dropImageRef(field.value, number);
    if (next !== field.value) {
      field.value = next;
      field.dispatchEvent(new Event('input', {bubbles: true}));
    }
  }
}

export function reviewChoice({el, button, dropZone, upload, sketch, remember, requestText = el}, {options, recommended}, draft, {locked = false, reasons = false} = {}) {
  const box = el('div', 'review-choice'), picker = el('input');
  if (draft.activeField !== null) box.dataset.activeField = draft.activeField;
  picker.type = 'file'; picker.accept = 'image/png,image/jpeg,image/webp';
  picker.multiple = true; picker.hidden = true;
  picker.onclick = event => event.stopPropagation();
  let pickTarget;
  picker.onchange = () => {
    const files = [...picker.files];
    picker.value = '';
    if (files.length) upload(files, pickTarget.key, pickTarget.caret);
  };

  function nameTools(photo, pen, name) {
    setIconButton(photo, 'clip', $t('attach_a_photo_to', {p1: name}));
    setIconButton(pen, 'pencil', $t('sketch_for', {p1: name}));
  }
  function field(key, name, placeholder) {
    const wrap = el('div', 'review-choice-field'), text = el('textarea');
    text.rows = 2; text.maxLength = key === FIX ? 12000 : 2000; text.value = choiceText(draft, key);
    $prop(text, 'placeholder', placeholder); text.dataset.choiceField = key; text.dataset.pasteImages = '1';
    $attr(text, 'aria-label', name);
    text.onfocus = () => { box.dataset.activeField = draft.activeField = key; };
    text.oninput = () => { setChoiceText(draft, key, text.value); remember(); };
    text.onpaste = event => {
      const files = clipboardImages(event);
      if (files.length) { event.preventDefault(); upload(files, key, caretOf(text)); }
    };
    dropZone(text, files => upload(files, key, caretOf(text)));
    const tools = el('div', 'actions');
    const photo = button('', () => { pickTarget = {key, caret: caretOf(text)}; picker.click(); }, 'quiet');
    const pen = button('', () => sketch(key, caretOf(text)), 'quiet');
    for (const tool of [photo, pen]) tool.onmousedown = event => event.preventDefault();
    nameTools(photo, pen, name);
    tools.append(photo, pen);
    wrap.append(text, tools);
    return wrap;
  }

  if (options?.length) {
    const choices = el('fieldset', 'review-choice-options'), checks = new Map();
    choices.append(el('legend', '', $t('options')));
    for (const {key, label, hub} of options) {
      const group = el('div', 'review-option'), mark = el('label'), check = el('input');
      check.type = 'checkbox'; check.checked = draft.picked.includes(key); checks.set(key, check);
      check.onchange = () => {
        const selected = new Set(draft.picked);
        if (!check.checked) selected.delete(key);
        else {
          // "None of these" and any other pick rule each other out.
          if (key === 'none') selected.clear(); else selected.delete('none');
          selected.add(key);
        }
        draft.picked = [...checks.keys()].filter(option => selected.has(option));
        for (const [option, box] of checks) box.checked = selected.has(option);
        draft.usedPrecheck = false;
        remember();
      };
      const title = (hub ? el : requestText)('span', '', label);
      // Control names and tooltips read like the label on screen, not like its picture-link source.
      const name = title.textContent;
      mark.append(check, title);
      if (recommended?.includes(key)) mark.append(optionRecommendation(el));
      group.append(mark); choices.append(group);
      if (hub) continue;
      if (locked) {
        if (draft.optionNotes[key]) group.append(el('p', 'locked-option-note', draft.optionNotes[key]));
        continue;
      }
      const memo = field(key, $t('note_for', {p1: name}), $t('add_more_details_about_this_option_you'));
      const text = memo.querySelector('textarea');
      const preview = el('span', 'review-note-preview'), photos = el('small', 'review-note-photos');
      const toggle = button('', () => showNote(true, true), 'review-note-link');
      $attr(toggle, 'aria-label', $t('edit_note_for', {p1: name}));
      toggle.append(preview, photos);
      function paintPreview() {
        const refs = new Set();
        const line = text.value.replace(/(?<![\w#])#([0-9]+)\b/g, (match, digits) => {
          const index = digits.replace(/^0+/, '');
          if (!index) return match;
          refs.add(index);
          return '';
        }).trim().replace(/\s+/g, ' ');
        const chars = [...line];
        $text(preview, '+ ' + (chars.length > 38 ? `${chars.slice(0, 38).join('').trimEnd()}...` :
          line || (refs.size ? '' : $t('edit_note'))));
        photos.hidden = !refs.size;
        $text(photos, $t('photos', {p1: refs.size}));
      }
      function showNote(open, focus = false) {
        if (open) {
          const previous = choices.querySelector('.review-option[data-note-open]');
          if (previous && previous !== group) closeOption.get(previous)();
          draft.openNote = key;
        } else if (draft.openNote === key) draft.openNote = null;
        memo.hidden = !open; toggle.hidden = open;
        group.toggleAttribute('data-note-open', open);
        toggle.setAttribute('aria-expanded', String(open));
        if (focus) (open ? text : toggle).focus();
      }
      closeOption.set(group, () => showNote(false));
      text.addEventListener('input', paintPreview);
      text.onkeydown = event => {
        if (event.isComposing || event.key !== 'Escape' && event.key !== 'Enter') return;
        event.stopPropagation();
        if (event.key === 'Enter' && event.shiftKey) return;
        event.preventDefault();
        showNote(false, true);
      };
      showNote(draft.openNote === key);
      paintPreview();
      group.append(toggle, memo);
    }
    const group = el('div', 'review-option review-option-other'), mark = el('label'), check = el('input'), other = el('textarea', 'review-other');
    check.type = 'checkbox'; check.checked = draft.otherChecked;
    other.rows = 1; other.value = draft.other; other.maxLength = Math.max(500, draft.other.length);
    $prop(other, 'placeholder', $t('enter_another_option')); $attr(other, 'aria-label', $t('other_details'));
    // Its place is always there, so checking it moves nothing.
    other.disabled = !check.checked; other.hidden = locked && !draft.other;
    other.oninput = () => { draft.other = other.value; remember(); };
    check.onchange = () => {
      draft.otherChecked = check.checked; other.disabled = !check.checked;
      draft.usedPrecheck = false;
      if (check.checked) other.focus();
      remember();
    };
    mark.append(check, el('span', '', $t('other_3')));
    group.append(mark, other); choices.append(group);
    box.append(choices);
  }
  let paint = () => {};
  function textBox(key, name, placeholder) {
    const wrap = field(key, name, placeholder);
    wrap.classList.add('review-text'); wrap.prepend(el('span', 'review-label', name));
    return wrap;
  }
  function noteBox(main) {
    const wrap = textBox(FIX, '', ''), text = wrap.querySelector('textarea'), tools = wrap.querySelector('.actions');
    const slot = el('div', 'review-note-slot');
    const add = button($t('add_memo'), () => { draft.noteOpen = true; paint(); text.focus(); }, 'review-note-add');
    let named;
    if (!main) tools.remove();
    slot.append(wrap, ...(main ? [add] : []));
    paint = () => {
      const {status} = draft, fixes = asksForFixes(status);
      if (named !== fixes) {
        named = fixes;
        const name = noteLabel(status);
        $text(wrap.firstChild, name); $attr(text, 'aria-label', name); $prop(text, 'placeholder', noteHint(status));
        nameTools(...tools.children, name);
      }
      // The folded line stands in the box's own place, so pressing a result moves nothing below it.
      const folded = main && !fixes && !draft.notes && !draft.noteOpen && document.activeElement !== text;
      wrap.toggleAttribute('data-folded', folded); add.hidden = !folded;
    };
    paint();
    return slot;
  }
  const reason = () => textBox(REASON, $t('reason_label'), $t('reason_hint'));
  // A sent answer shows only what it says.
  if (reasons) {
    if (!locked || draft.reason) box.append(reason());
    if (draft.notes) box.append(noteBox(false));
  } else {
    if (!locked || draft.notes) box.append(noteBox(true));
    if (draft.reason) {
      const older = reason(); older.querySelector('.actions').remove();
      box.append(older);
    }
  }
  box.append(picker);
  return {node: box, paint: () => paint()};
}

export function reviewNote(el, note, status) {
  const review = el('div', 'previous-review-note');
  review.append(el('span', 'review-label', noteLabel(status)), el('p', '', note));
  return review;
}

function gcd(a, b) { while (b) [a, b] = [b, a % b]; return a; }

export function makeInspector({el, button, pressed, api, copy, section, statuses, reviewSection, reviewExtra, uploadSection,
  stageNames, mutate, action, star, getAsset, getEngine, plugins}) {
  const info = $('inspector-info'), review = $('inspector-review'), reviewDot = $('review-dot');
  const openFolder = setIconButton($('inspector-open-folder'), 'folderOpen', $t('open_folder_3'));
  let file, folder, local, detail, geometry, imageSize, request, textRequest, imageRequest;
  let geometryArea, imageArea, materialArea, tagArea, textureArea, engineSection;
  const folderAddress = () => folder?.path ?? file?.folder ?? local?.path;
  openFolder.onclick = () => action('folder', folderAddress());
  function tab(next) {
    info.hidden = next === 'review'; review.hidden = !info.hidden;
    pressed($('info-tab'), !info.hidden); pressed($('review-tab'), info.hidden);
  }
  $('info-tab').onclick = () => tab('info'); $('review-tab').onclick = () => tab('review');
  function field(host, name, value, code = false) {
    const group = el('div', 'meta-field'); group.append(el('dt', '', name), el('dd', code ? 'mono' : '', value)); host.append(group);
  }
  function putImage(header = null) {
    if (!imageArea) return;
    const fields = el('dl', 'meta-grid');
    const dimensions = imageSize ?? (header && [header.width, header.height]);
    if (dimensions) {
      const [width, height] = dimensions, ratio = gcd(width, height);
      field(fields, $t('dimensions'), $live(() => `${number.format(width)} × ${number.format(height)} px`));
      if (ratio) field(fields, $t('aspect_ratio'), $live(() => `${number.format(width / ratio)}:${number.format(height / ratio)}`));
    }
    if (header?.format) field(fields, $t('source_format'), header.format);
    if (header && imageSize && (header.width !== imageSize[0] || header.height !== imageSize[1])) {
      field(fields, $t('source_dimensions'), $live(() => `${number.format(header.width)} × ${number.format(header.height)} px`));
    }
    if (header?.bit_depth) field(fields, $t('bit_depth'), $live(() => `${number.format(header.bit_depth)} bit`));
    if (header?.color_type !== undefined) field(fields, $t('color_type_2'), colors[header.color_type] ?? number.format(header.color_type));
    else if (header?.components) field(fields, $t('components'), number.format(header.components));
    if (header?.orientation) field(fields, $t('exif_orientation_2'), number.format(header.orientation));
    imageArea.replaceChildren(fields.children.length ? fields : el('p', 'section-info', $t('loading_image_information')));
  }
  function pathButton(path, label, name) {
    return setIconButton(button('', () => copy(path, $t('path_copied')), 'quiet'), 'copy',
      name ? $live(() => `${label}: ${name}`) : label, $live(() => `${label}: ${path}`));
  }
  function resourceRow(name, path, kind, badge) {
    const row = el('div', 'resource-row');
    if (badge) row.append(el('b', 'tag-chip', badge));
    const label = el('code', 'resource-label', name);
    if (path) $prop(label, 'title', path);
    row.append(label);
    if (path) row.append(pathButton(path, $t('copy_path_for', {p1: kind}), name));
    return row;
  }
  function paintEnginePaths() {
    engineSection?.remove(); engineSection = null;
    const engine = getEngine();
    if (!engine || !detail?.links.length || !tagArea) return;
    const paths = [...new Set(detail.links.map(link => link.path))].sort();
    engineSection = section($t('engine_paths'));
    const rows = el('div', 'resource-rows');
    for (const path of paths) rows.append(resourceRow(path, path, $t('engine'), engine.name));
    engineSection.append(rows); tagArea.parentElement.before(engineSection);
  }
  function textures() {
    if (!textureArea) return;
    const items = [], seen = new Set();
    function add(slot, name, path) {
      const key = `${slot}/${path ?? name}`;
      if (!seen.has(key)) { seen.add(key); items.push({slot, name, path}); }
    }
    if (geometry) for (const material of geometry.materials) for (const {slot, name, path} of material.textures) add(slot, name, path);
    function isTexture(item) {
      return item.kind === 'image' && (item.path.slice(0, item.path.lastIndexOf('/')) === file.folder ||
        /(texture|material|\.fbm)\//i.test(item.path) || /^t_/i.test(item.name));
    }
    if (!items.length) for (const item of (detail?.files ?? local?.files ?? []).filter(isTexture)) {
      const detected = /(?:^|[_.-])(normal|nrm|roughness|rough|metallic|metalness|ao|albedo|basecolor|bc)(?:[_.-]|$)/i.exec(item.name)?.[1]?.toLowerCase();
      const slot = {normal: 'normalMap', nrm: 'normalMap', roughness: 'roughnessMap', rough: 'roughnessMap', metallic: 'metalnessMap', metalness: 'metalnessMap', ao: 'aoMap', albedo: 'map', basecolor: 'map', bc: 'map'}[detected];
      add(slot ? `${slot}*` : 'SIBLING', item.name, item.path);
    }
    const rows = items.map(({slot, name, path}) => resourceRow(name, path, $t('texture'),
      slot === 'SIBLING' ? $t('same_folder') : slot.toUpperCase()));
    textureArea.replaceChildren(...(rows.length ? rows : [el('p', 'section-info', $t('no_detected_textures'))]));
    if (items.some(item => item.slot.endsWith('*'))) textureArea.append(el('small', 'section-info', $t('slot_inferred_from_file_name')));
  }
  function paintModel() {
    if (!geometryArea) return;
    const fields = el('dl', 'meta-grid');
    if (geometry) {
      if (geometry.skeletonOnly) {
        field(fields, $t('format'), $t('skeleton_without_meshes'));
      } else {
        field(fields, $t('triangles_tris'), number.format(geometry.triangles));
        field(fields, $t('vertices_verts'), number.format(geometry.vertices));
        field(fields, $t('meshes'), number.format(geometry.meshes));
      }
      if (geometry.materials?.length) field(fields, $t('materials'), number.format(geometry.materials.length));
      if (geometry.bones) field(fields, $t('bones'), number.format(geometry.bones));
      if (geometry.clips || geometry.skeletonOnly) field(fields, $t('clips'), number.format(geometry.clips));
      field(fields, $t('bounding_box'), $t('file_units', {p1: joined(geometry.bounds.map(number.format), ' × ')}));
    }
    const dimensions = detail?.files.find(item => item.path === file.path)?.dimensions;
    if (dimensions) field(fields, $t('export_xyz'), $live(() => `${dimensions.cm.map(number.format).join(' × ')} cm`));
    if (detail?.assembly) field(fields, $t('assembly_xyz'), $live(() => `${detail.assembly.cm.map(number.format).join(' × ')} cm`));
    geometryArea.replaceChildren(...(fields.children.length ? [fields] : [el('p', 'section-info', $t('triangle_and_vertex_counts_appear_when_a'))]));
    const rows = (geometry?.materials ?? []).map(({name, path}) => resourceRow(name, path, $t('material')));
    materialArea.replaceChildren(...(rows.length ? rows : [el('p', 'section-info', $t('no_detected_materials'))]));
    textures();
  }
  function setGeometry(selected, stats) { if (selected === file) { geometry = stats; paintModel(); } }
  let sourceHeader;
  function setImage(selected, w, h) { if (selected === file) { imageSize = [w, h]; putImage(sourceHeader); } }
  function text() {
    const directory = folder?.path ?? file?.folder ?? local?.path;
    const direct = folder ? folder.sidecar : !file || local?.path === file.folder ? local?.sidecar : null;
    const candidate = !folder && file?.kind === 'text' ? file : direct ? {path: direct, name: direct.split('/').at(-1)} :
      [...(local?.files ?? []), ...(detail?.files ?? [])]
        .filter(item => ['text', 'manifest'].includes(item.kind) && sidecar.test(item.name) && (!folder || item.path.startsWith(directory + '/')))
        .sort((a, b) => Number(b.path.startsWith(directory + '/')) - Number(a.path.startsWith(directory + '/')))[0];
    const previous = info.querySelector('[data-text-path]');
    if (previous?.dataset.textPath === candidate?.path && candidate) return;
    textRequest?.abort(); previous?.remove();
    if (!candidate) return;
    const {signal} = textRequest = new AbortController();
    let raw = '';
    const copyText = setIconButton(button('', () => copy(raw, $t('text_copied')), 'quiet'), 'copy', $t('copy_text'));
    copyText.disabled = true;
    const block = section($t('text_license'), copyText); block.dataset.textPath = candidate.path;
    const card = el('div', 'license-box'), body = el('pre', '', $t('loading_2')); body.tabIndex = 0;
    card.append(el('div', 'license-title mono', candidate.name), body); block.append(card);
    tagArea.before(block);
    api('/api/text?' + new URLSearchParams({path: candidate.path}), {signal}).then(data => {
      raw = data.text; copyText.disabled = false; $text(body, raw || $t('empty_file'));
      if (data.truncated) card.append(el('small', 'section-info', $t('only_the_beginning_of_the_file_is')));
    }).catch(error => { if (!signal.aborted) $text(body, errorText(error)); });
  }
  function selectedOwner() { return getAsset(folder ? folder.asset_id : file?.asset_id ?? local?.asset_id); }
  function paintTags() {
    if (!tagArea) return;
    const owner = selectedOwner();
    tagArea.replaceChildren();
    if (!owner) { tagArea.append(el('p', 'section-info', $t('no_linked_asset'))); return; }
    const pills = el('div', 'pills');
    for (const tag of owner.tags) {
      const remove = button(tag, () => mutate([owner.id], {remove_tag: tag}), 'tag-chip icon-label');
      const label = $t('remove_tag', {p1: tag});
      $prop(remove, 'title', label); $attr(remove, 'aria-label', label); remove.append(hubIcon('close')); pills.append(remove);
    }
    if (!owner.tags.length) pills.append(el('p', 'section-info', $t('no_tags')));
    const form = el('form', 'tag-line'), input = el('input', 'tag-input'); input.maxLength = 32; $prop(input, 'placeholder', $t('add_tag')); $attr(input, 'aria-label', $t('add_tag_2'));
    const add = setIconButton(el('button'), 'add', $t('add_tag_2')); add.type = 'submit';
    form.onsubmit = event => { event.preventDefault(); const tag = input.value.trim(); if (tag) mutate([owner.id], {add_tag: tag}); };
    form.append(input, add); tagArea.append(pills, form);
  }
  // A disk refresh repaints textures and sizes without rebuilding the review panel.
  function updateFiles(data) { detail = data; paintModel(); text(); }

  function updateReview(data, error) {
    detail = data;
    const owner = selectedOwner();
    const status = data?.review.status ?? owner?.status ?? 'unreviewed';
    reviewDot.hidden = !owner; reviewDot.dataset.status = status; $prop(reviewDot, 'title', statuses[status]);
    const address = folderAddress();
    review.replaceChildren();
    if (data) {
      const stages = el('div', 'stages'); for (const stage of data.stages) stages.append(el('span', 'stage', stageNames[stage]));
      const {editor, extras} = reviewSection(data);
      review.append(editor);
      const library = el('div', 'library-extras');
      if (stages.childElementCount) library.append(reviewExtra($t('workflow_stage'), stages));
      if (!afar && (address || data.writable)) library.append(reviewExtra($t('import_files'), uploadSection(data, address)));
      if (library.children.length) extras.append(library);
      if (extras.children.length) review.append(extras);
      if (data.warnings.length) review.append(el('p', 'banner', joined(data.warnings.map(message), ' · ')));
    } else {
      review.append(el('p', 'section-info', error ?? $t('no_asset_review_is_linked_to_this')));
      if (address && !afar) review.append(reviewExtra($t('import_files'), uploadSection(null, address)));
    }
    paintTags(); paintModel(); paintEnginePaths(); text();
    const starButton = info.querySelector('[data-star-owner]');
    if (starButton && owner) pressed(starButton, owner.starred);
  }
  function show(selected, selectedFolder, location, pending) {
    request?.abort(); imageRequest?.abort(); textRequest?.abort();
    const {signal} = request = new AbortController();
    file = selected; folder = selectedFolder; local = location; detail = geometry = imageSize = sourceHeader = null;
    openFolder.hidden = !folderAddress();
    geometryArea = imageArea = materialArea = textureArea = engineSection = null; info.replaceChildren();
    const ref = folder?.path ?? file?.path ?? local?.path;
    const meta = section($t('metadata'));
    if (ref) {
      const owner = selectedOwner();
      const name = el('div', 'meta-name'); name.append(el('strong', '', catalogLabel(folder?.name ?? file?.name ?? local?.breadcrumbs.at(-1)?.name)));
      if (owner) {
        const control = setIconButton(button('', () => star(owner.id), 'quiet'), 'star', $t('favorite_asset'));
        control.dataset.starOwner = ''; pressed(control, owner.starred); name.append(control);
      }
      const path = el('div', 'meta-path');
      path.append(el('code', '', ref), pathButton(ref, $t('copy_path')));
      meta.append(name, path);
      const values = el('dl', 'meta-grid');
      if (folder) { field(values, $t('file_count'), number.format(folder.file_count)); field(values, $t('subfolders'), number.format(folder.folder_count)); }
      else if (file) {
        field(values, $t('size_3'), file.kind === 'image' && Number.isFinite(file.size) ? $t('bytes', {p1: file.size}) : bytes(file.size));
        field(values, $t('modified_3'), time.format(file.mtime * 1000));
        field(values, $t('type'), file.ext.toUpperCase() || $t('file'));
      }
      meta.append(values);
    } else meta.append(el('p', 'section-info', $t('select_a_folder_or_file')));
    info.append(meta);
    if ((file?.kind === 'model' || file?.kind === 'blend') && !folder) {
      const appendSection = (title, className = '') => {
        const box = section(title), body = el('div', className);
        box.append(body); info.append(box); return body;
      };
      geometryArea = appendSection($t('geometry'));
      textureArea = appendSection($t('textures'), 'resource-rows');
      materialArea = appendSection($t('materials'), 'resource-rows');
    }
    if (file?.kind === 'image' && !folder) {
      const box = section($t('images')), body = el('div'); box.append(body); info.append(box); imageArea = body; putImage();
      imageRequest = new AbortController();
      api('/api/image-meta?' + new URLSearchParams({path: file.path, version: file.version}), {signal: imageRequest.signal})
        .then(({header}) => { if (!signal.aborted) { sourceHeader = header; putImage(header); } }).catch(() => {});
    }
    const tagsSection = section($t('tags'));
    tagArea = el('div'); tagsSection.append(tagArea);
    info.append(tagsSection, plugins.panel(folder ? null : file, pending)); info.scrollTop = review.scrollTop = 0;
    updateReview(null);
    pending.then(data => { if (!signal.aborted && data) updateReview(data); }, error => { if (!signal.aborted) updateReview(null, errorText(error)); });
  }
  return {show, setGeometry, setImage, updateReview, updateFiles};
}
