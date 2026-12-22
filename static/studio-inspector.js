import {bytes} from './studio-browser.js';
import {hubIcon, setIconButton} from './actions-menu.js';
import {caretOf, clipboardImages, dropImageRef} from './review-attachments.js';
const $ = id => document.getElementById(id);
const time = new Intl.DateTimeFormat('ko-KR', {dateStyle: 'medium', timeStyle: 'short'});
const number = new Intl.NumberFormat('ko-KR', {maximumFractionDigits: 3});
const colors = {0: 'Grayscale', 2: 'RGB', 3: 'Indexed', 4: 'Grayscale + Alpha', 6: 'RGBA'};
const sidecar = /^(?:licen[cs]e|readme|copying|notice)(?:\.|$)|(?:manifest|export[_. -]?report).*\.json$/i;
const closeOption = new WeakMap();
document.addEventListener('click', event => {
  const control = event.target.closest('.review-choice-field, .review-note-link');
  for (const option of document.querySelectorAll('.review-option[data-note-open]')) {
    if (!option.contains(control)) closeOption.get(option)();
  }
});

export function choiceDraft(choice, recommended, saved) {
  return {picked: saved ? choice?.picked ?? [] : recommended ?? [], other: choice?.other ?? '', reason: choice?.reason ?? '',
    otherChecked: Boolean(choice?.other || choice?.other_checked), optionNotes: choice?.option_notes ?? {},
    usedPrecheck: saved ? choice?.used_precheck === true : Boolean(recommended?.length), activeField: '', openNote: null};
}

export function choiceFields(draft) {
  return {picked: draft.picked, other: draft.otherChecked ? draft.other : '', reason: draft.reason,
    option_notes: draft.optionNotes, other_checked: draft.otherChecked, used_precheck: draft.usedPrecheck};
}

export function choiceInput(host, key = host?.querySelector('.review-choice')?.dataset.activeField ?? '') {
  return host?.querySelector(`textarea[data-choice-field="${CSS.escape(key)}"]`);
}

export function choiceText(draft, key) {
  return key ? (Object.hasOwn(draft.optionNotes, key) ? draft.optionNotes[key] : '') : draft.reason;
}

export function setChoiceText(draft, key, text) {
  if (key) draft.optionNotes = {...draft.optionNotes, [key]: text};
  else draft.reason = text;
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

export function reviewChoice({el, button, dropZone, upload, sketch, remember, save, requestText = el}, {question, options, recommended}, draft, {locked = false} = {}) {
  const box = el('div', 'review-choice'), picker = el('input');
  box.dataset.activeField = draft.activeField;
  picker.type = 'file'; picker.accept = 'image/png,image/jpeg,image/webp';
  picker.multiple = true; picker.hidden = true;
  picker.onclick = event => event.stopPropagation();
  let pickTarget;
  picker.onchange = () => {
    const files = [...picker.files];
    picker.value = '';
    if (files.length) upload(files, pickTarget.key, pickTarget.caret);
  };

  function field(key, name, placeholder) {
    const wrap = el('div', 'review-choice-field'), text = el('textarea');
    text.rows = 2; text.maxLength = 2000; text.value = choiceText(draft, key);
    text.placeholder = placeholder; text.dataset.choiceField = key; text.dataset.pasteImages = '1';
    text.setAttribute('aria-label', name);
    text.onfocus = () => { box.dataset.activeField = draft.activeField = key; };
    text.oninput = () => { setChoiceText(draft, key, text.value); remember(); };
    if (save) text.onkeydown = event => {
      if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') { event.preventDefault(); save(); }
    };
    text.onpaste = event => {
      const files = clipboardImages(event);
      if (files.length) { event.preventDefault(); upload(files, key, caretOf(text)); }
    };
    dropZone(text, files => upload(files, key, caretOf(text)));
    const tools = el('div', 'actions'), photo = setIconButton(button('', () => {
      pickTarget = {key, caret: caretOf(text)}; picker.click();
    }, 'quiet'), 'clip', `${name} 사진 첨부`);
    photo.onmousedown = event => event.preventDefault();
    tools.append(photo);
    if (sketch) {
      const pen = setIconButton(button('', () => sketch(key, caretOf(text)), 'quiet'), 'pencil', `${name} 스케치`);
      pen.onmousedown = event => event.preventDefault();
      tools.append(pen);
    }
    wrap.append(text, tools);
    return wrap;
  }

  if (options?.length) {
    const choices = el('fieldset', 'review-choice-options');
    choices.append(requestText('legend', '', question || '선택지'));
    for (const {key, label} of options) {
      const group = el('div', 'review-option'), mark = el('label'), check = el('input');
      const title = `${key}  ${label}`;
      check.type = 'checkbox'; check.checked = draft.picked.includes(key);
      mark.append(check, requestText('span', '', title));
      if (recommended?.includes(key)) mark.append(el('small', 'choice-recommended', '추천'));
      group.append(mark); choices.append(group);
      if (locked) {
        if (draft.optionNotes[key]) group.append(el('p', 'locked-option-note', draft.optionNotes[key]));
        continue;
      }
      const memo = field(key, `${title} 메모`, '이 선택지에 대해 더 적으세요. 사진도 붙여넣을 수 있어요.');
      const text = memo.querySelector('textarea');
      const preview = el('span', 'review-note-preview'), photos = el('small', 'review-note-photos');
      const toggle = button('', () => showNote(true, true), 'review-note-link');
      toggle.setAttribute('aria-label', `${title} 메모 수정`);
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
        preview.textContent = '+ ' + (chars.length > 38 ? `${chars.slice(0, 38).join('').trimEnd()}...` :
          line || (refs.size ? '' : '메모 수정'));
        photos.hidden = !refs.size;
        photos.textContent = `사진 ${refs.size}장`;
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
      check.onchange = () => {
        const selected = new Set(draft.picked);
        if (check.checked) selected.add(key);
        else selected.delete(key);
        draft.picked = options.map(option => option.key).filter(option => selected.has(option));
        draft.usedPrecheck = false;
        remember();
      };
      showNote(draft.openNote === key);
      paintPreview();
      group.append(toggle, memo);
    }
    const group = el('div', 'review-option'), mark = el('label'), check = el('input'), other = el('textarea', 'review-other');
    check.type = 'checkbox'; check.checked = draft.otherChecked;
    other.rows = 1; other.value = draft.other; other.maxLength = Math.max(500, draft.other.length);
    other.placeholder = '다른 선택을 적으세요'; other.setAttribute('aria-label', '기타 내용');
    other.hidden = !check.checked;
    other.oninput = () => { draft.other = other.value; remember(); };
    check.onchange = () => {
      draft.otherChecked = check.checked; other.hidden = !check.checked;
      draft.usedPrecheck = false;
      if (check.checked) other.focus();
      remember();
    };
    mark.append(check, el('span', '', '기타'));
    group.append(mark, other); choices.append(group);
    box.append(choices);
  } else if (question) {
    box.append(requestText('p', 'inbox-request-note', question));
  }
  const reason = '이유 (한 줄이면 충분해요)';
  box.append(el('span', 'review-label', reason),
    field('', reason, '왜 이걸 골랐는지, 왜 다른 걸 버렸는지 한 줄'), picker);
  return box;
}

export function previousReviewNote(el, note) {
  const review = el('div', 'previous-review-note');
  review.append(el('span', 'review-label', '이전 리뷰 메모'), el('p', '', note));
  return review;
}

function gcd(a, b) { while (b) [a, b] = [b, a % b]; return a; }

export function makeInspector({el, button, pressed, api, copy, section, statuses, reviewSection, reviewExtra, linksSection, uploadSection,
  stageNames, mutate, action, star, getAsset}) {
  const info = $('inspector-info'), review = $('inspector-review'), reviewDot = $('review-dot');
  const openFolder = setIconButton($('inspector-open-folder'), 'folderOpen', '폴더 열기');
  let file, folder, local, detail, geometry, imageSize, request, textRequest, imageRequest;
  let geometryArea, imageArea, extraArea, tagArea, textureArea;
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
      field(fields, 'DIMENSIONS', `${width} × ${height} px`);
      if (ratio) field(fields, 'ASPECT RATIO', `${width / ratio}:${height / ratio}`);
    }
    if (header?.format) field(fields, 'SOURCE FORMAT', header.format);
    if (header && imageSize && (header.width !== imageSize[0] || header.height !== imageSize[1])) {
      field(fields, 'SOURCE DIMENSIONS', `${header.width} × ${header.height} px`);
    }
    if (header?.bit_depth) field(fields, 'BIT DEPTH', `${header.bit_depth} bit`);
    if (header?.color_type !== undefined) field(fields, 'COLOR TYPE', colors[header.color_type] ?? String(header.color_type));
    else if (header?.components) field(fields, 'COMPONENTS', header.components);
    if (header?.orientation) field(fields, 'EXIF ORIENTATION', header.orientation);
    imageArea.replaceChildren(fields.children.length ? fields : el('p', 'section-info', '이미지 정보를 읽는 중…'));
  }
  function textures() {
    if (!textureArea) return;
    const items = [], seen = new Set();
    function add(slot, name) {
      const key = `${slot}/${name}`;
      if (!seen.has(key)) { seen.add(key); items.push({slot, name}); }
    }
    if (geometry) for (const material of geometry.materials) for (const {slot, name} of material.textures) add(slot, name);
    function isTexture(item) {
      return item.kind === 'image' && (item.path.slice(0, item.path.lastIndexOf('/')) === file.folder ||
        /(texture|material|\.fbm)\//i.test(item.path) || /^t_/i.test(item.name));
    }
    if (!items.length) for (const item of (detail?.files ?? local?.files ?? []).filter(isTexture)) {
      const detected = /(?:^|[_.-])(normal|nrm|roughness|rough|metallic|metalness|ao|albedo|basecolor|bc)(?:[_.-]|$)/i.exec(item.name)?.[1]?.toLowerCase();
      const slot = {normal: 'normalMap', nrm: 'normalMap', roughness: 'roughnessMap', rough: 'roughnessMap', metallic: 'metalnessMap', metalness: 'metalnessMap', ao: 'aoMap', albedo: 'map', basecolor: 'map', bc: 'map'}[detected];
      add(slot ? `${slot}*` : 'SIBLING', item.name);
    }
    const rows = items.map(({slot, name}) => {
      const row = el('div', 'texture-row'); row.append(el('b', 'tag-chip', slot.toUpperCase()), el('code', '', name)); return row;
    });
    textureArea.replaceChildren(...(rows.length ? rows : [el('p', 'section-info', '확인된 텍스처 없음')]));
    if (items.some(item => item.slot.endsWith('*'))) textureArea.append(el('small', 'section-info', '* 파일 이름으로 추정한 슬롯'));
  }
  function paintModel() {
    if (!geometryArea) return;
    const fields = el('dl', 'meta-grid');
    if (geometry) {
      if (geometry.skeletonOnly) {
        field(fields, '형식', '메시 없는 뼈대');
        field(fields, 'CLIPS (클립)', number.format(geometry.clips));
      } else {
        field(fields, 'TRIS (삼각형)', number.format(geometry.triangles));
        field(fields, 'VERTS (정점)', number.format(geometry.vertices));
        field(fields, 'MESHES (메시)', number.format(geometry.meshes));
      }
      if (geometry.materials?.length) field(fields, 'MATERIALS', number.format(geometry.materials.length));
      if (geometry.bones) field(fields, 'BONES (본)', number.format(geometry.bones));
      field(fields, 'BOUNDING BOX', geometry.bounds.map(n => number.format(n)).join(' × ') + ' units');
    }
    const dimensions = detail?.files.find(item => item.path === file.path)?.dimensions;
    if (dimensions) field(fields, 'EXPORT XYZ', dimensions.cm.join(' × ') + ' cm');
    if (detail?.assembly) field(fields, 'ASSEMBLY XYZ', detail.assembly.cm.join(' × ') + ' cm');
    geometryArea.replaceChildren(...(fields.children.length ? [fields] : [el('p', 'section-info', '3D 모델을 불러오면 Tris·정점 수가 표시됩니다.')]));
    const pills = (geometry?.materials ?? []).map(item => el('span', 'tag-chip', item.name.toUpperCase()));
    extraArea.replaceChildren(...(pills.length ? pills : [el('p', 'section-info', '확인된 재질 없음')]));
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
    const copyText = setIconButton(button('', () => copy(raw, '텍스트를 복사했습니다.'), 'quiet'), 'copy', '텍스트 복사');
    copyText.disabled = true;
    const block = section('TEXT / LICENSE', copyText); block.dataset.textPath = candidate.path;
    const card = el('div', 'license-box'), body = el('pre', '', '읽는 중…'); body.tabIndex = 0;
    card.append(el('div', 'license-title mono', candidate.name), body); block.append(card);
    tagArea.before(block);
    api('/api/text?' + new URLSearchParams({path: candidate.path}), {signal}).then(data => {
      raw = data.text; copyText.disabled = false; body.textContent = raw || '(빈 파일)';
      if (data.truncated) card.append(el('small', 'section-info', '파일의 앞부분만 표시합니다.'));
    }).catch(error => { if (!signal.aborted) body.textContent = error.message; });
  }
  function selectedOwner() { return getAsset(folder ? folder.asset_id : file?.asset_id ?? local?.asset_id); }
  function paintTags() {
    if (!tagArea) return;
    const owner = selectedOwner();
    tagArea.replaceChildren(el('h3', '', 'TAGS'));
    if (!owner) { tagArea.append(el('p', 'section-info', '연결된 애셋 없음')); return; }
    const pills = el('div', 'pills');
    for (const tag of owner.tags) {
      const remove = button(tag, () => mutate([owner.id], {remove_tag: tag}), 'tag-chip icon-label');
      remove.title = `${tag} 태그 삭제`; remove.setAttribute('aria-label', remove.title); remove.append(hubIcon('close')); pills.append(remove);
    }
    if (!owner.tags.length) pills.append(el('p', 'section-info', '태그 없음'));
    const form = el('form', 'tag-line'), input = el('input', 'tag-input'); input.maxLength = 32; input.placeholder = '태그 추가…'; input.setAttribute('aria-label', '태그 추가');
    const add = setIconButton(el('button'), 'add', '태그 추가'); add.type = 'submit';
    form.onsubmit = event => { event.preventDefault(); const tag = input.value.trim(); if (tag) mutate([owner.id], {add_tag: tag}); };
    form.append(input, add); tagArea.append(pills, form);
  }
  function updateReview(data, error) {
    detail = data;
    const owner = selectedOwner();
    const status = data?.review.status ?? owner?.status ?? 'unreviewed';
    reviewDot.hidden = !owner; reviewDot.dataset.status = status; reviewDot.title = statuses[status];
    const address = folderAddress();
    review.replaceChildren();
    if (data) {
      const stages = el('div', 'stages'); for (const stage of data.stages) stages.append(el('span', 'stage', stageNames[stage]));
      review.append(reviewSection(data));
      if (stages.childElementCount) review.append(reviewExtra('작업 단계', stages));
      const links = linksSection(data);
      if (links) review.append(reviewExtra('외부 연결', links));
      if (data.warnings.length) review.append(el('p', 'banner', data.warnings.join(' · ')));
    } else review.append(el('p', 'section-info', error ?? '이 위치에는 연결된 애셋 리뷰가 없습니다.'));
    if (address || data?.writable) review.append(reviewExtra('파일 가져오기', uploadSection(data, address)));
    paintTags(); paintModel(); text();
    const starButton = info.querySelector('[data-star-owner]');
    if (starButton && owner) pressed(starButton, owner.starred);
  }
  function show(selected, selectedFolder, location, pending) {
    request?.abort(); imageRequest?.abort(); textRequest?.abort();
    const {signal} = request = new AbortController();
    file = selected; folder = selectedFolder; local = location; detail = geometry = imageSize = sourceHeader = null;
    openFolder.hidden = !folderAddress();
    geometryArea = imageArea = extraArea = textureArea = null; info.replaceChildren();
    const ref = folder?.path ?? file?.path ?? local?.path;
    const meta = section('METADATA');
    if (ref) {
      const owner = selectedOwner();
      const name = el('div', 'meta-name'); name.append(el('strong', '', folder?.name ?? file?.name ?? local?.breadcrumbs.at(-1)?.name));
      if (owner) {
        const control = setIconButton(button('', () => star(owner.id), 'quiet'), 'star', '애셋 즐겨찾기');
        control.dataset.starOwner = ''; pressed(control, owner.starred); name.append(control);
      }
      const path = el('div', 'meta-path');
      path.append(el('code', '', ref), setIconButton(button('', () => copy(ref, '경로를 복사했습니다.'), 'quiet'), 'copy', '경로 복사'));
      meta.append(name, path);
      const values = el('dl', 'meta-grid');
      if (folder) { field(values, 'FILES', folder.file_count); field(values, 'SUBFOLDERS', folder.folder_count); }
      else if (file) {
        field(values, 'SIZE', file.kind === 'image' && Number.isFinite(file.size) ? `${number.format(file.size)} bytes` : bytes(file.size));
        field(values, 'MODIFIED', time.format(file.mtime * 1000));
        field(values, 'TYPE', file.ext.toUpperCase() || file.kind.toUpperCase());
      }
      meta.append(values);
    } else meta.append(el('p', 'section-info', '폴더나 파일을 선택하세요.'));
    info.append(meta);
    if ((file?.kind === 'model' || file?.kind === 'blend') && !folder) {
      for (const [title, assign] of [['GEOMETRY', node => { geometryArea = node; }], ['TEXTURES', node => { textureArea = node; }], ['MATERIALS', node => { extraArea = node; }]]) {
        const box = section(title), body = el('div', title === 'MATERIALS' ? 'pills' : ''); box.append(body); info.append(box); assign(body);
      }
    }
    if (file?.kind === 'image' && !folder) {
      const box = section('IMAGE'), body = el('div'); box.append(body); info.append(box); imageArea = body; putImage();
      imageRequest = new AbortController();
      api('/api/image-meta?' + new URLSearchParams({path: file.path, version: file.version}), {signal: imageRequest.signal})
        .then(({header}) => { if (!signal.aborted) { sourceHeader = header; putImage(header); } }).catch(() => {});
    }
    tagArea = section('TAGS'); info.append(tagArea); info.scrollTop = review.scrollTop = 0;
    updateReview(null);
    pending.then(data => { if (!signal.aborted && data) updateReview(data); }, error => { if (!signal.aborted) updateReview(null, error.message); });
  }
  return {show, setGeometry, setImage, updateReview};
}
