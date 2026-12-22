import {makeAudioDeck, makeCompare} from './review-media.js';
import {makeImageStudio} from './image-studio.js';
import {hubIcon, makeActions, setIconButton} from './actions-menu.js';
import {makeBatchTools} from './batch-tools.js';
import {makeBrowser} from './studio-browser.js';
import {makeStage} from './studio-stage.js';
import {choiceDraft, choiceFields, choiceInput, dropChoiceRef, makeInspector, previousReviewNote, reviewChoice} from './studio-inspector.js';
import {filterImageFiles, insertImageRef, makeReviewAttachments} from './review-attachments.js';
import {makeAIDelivery} from './ai-delivery.js';
import {lockRound, requestPictures, roundBadge, roundPresentation, sentRound} from './review-round.js';
import {makeUpdates} from './updates.js';

const $ = id => document.getElementById(id);
const stageNames = {concept: '콘셉트', tripo: 'Tripo', blender: 'Blender', render: '렌더', audio: '오디오', ue: 'UE연동'};
const statuses = {unreviewed: '미검토', approved: '승인', changes: '수정요청', hold: '보류'};
const categoryNames = {Props: '소품', Monsters: '몬스터', Character: '캐릭터', Environment: '환경', UI: 'UI',
  Concept: '콘셉트', Fx: '이펙트', SourceAudio: '오디오', ArtDocs: '아트 문서', Tripo: 'Tripo 받은 파일함', Other: '기타 소스'};
const reviewOrder = ['changes', 'approved', 'hold', 'unreviewed'];
const kinds = {'': '전체', model: '3D', image: '이미지', audio: '오디오', video: '비디오', text: '문서'};
const filters = {stages: new Set(), reviews: new Set(), kind: '', category: '', starred: false, members: null};
const defaultFilter = {query: '', category: '', status: '', type: '', sort: 'mtime-desc', starred: false, folder: '', stages: [], scope: 'current'};
const delivery = {zip: 'export-zip', duplicates: 'find-duplicates', contact: 'contact-sheet'};
const drafts = new Map(), modelDetails = new Map();
const roundEdits = new Map();
let assets = [], assetById = new Map(), collection;
let selectedId = null, detail = null, selectedFile = null, detailSeq = 0, detailRead;
let catalogSeq = 0, catalogReading = false, signature, polling = false, uploadActive = false, reviewWrite;
let batchWriting = new Set(), toastTimer, currentRead;
let ueEnabled = false, markupPrefix;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
function button(text, click, className) {
  const node = el('button', className, text);
  node.type = 'button'; node.onclick = click;
  return node;
}
function opt(value, text) { return new Option(text, value); }
function pressed(node, value) { node.setAttribute('aria-pressed', String(value)); }
function dot(status) {
  const node = el('i', 'status-dot');
  node.dataset.status = status;
  node.title = statuses[status] ?? status;
  return node;
}
function fileURL(path, stamp) {
  return '/api/file/' + path.split('/').map(encodeURIComponent).join('/') + (stamp ? `?v=${stamp}` : '');
}
async function api(path, options, onResponse) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error ?? `요청 실패 (${response.status})`);
  onResponse?.(response.headers);
  return data;
}
const jsonPost = data => ({method: 'POST', headers: {'X-Asset-Hub': '1', 'Content-Type': 'application/json'}, body: JSON.stringify(data)});
function notify(text, error = false) {
  const toast = $('toast');
  clearTimeout(toastTimer);
  toast.textContent = text; toast.dataset.error = error; toast.hidden = false;
  $('announcement').textContent = text;
  toastTimer = setTimeout(() => { toast.hidden = true; }, error ? 6500 : 3500);
}
async function copy(text, message) {
  try { await navigator.clipboard.writeText(text); notify(message); return true; }
  catch { notify('클립보드 권한이 없습니다. 텍스트를 직접 복사하세요.', true); return false; }
}
const compare = makeCompare(fileURL, notify, el, button);
const audio = makeAudioDeck(fileURL, notify);
function images() {
  const rows = detail?.files.filter(f => f.kind === 'image') ?? browser.current()?.files.filter(f => f.kind === 'image') ?? [];
  return selectedFile?.kind === 'image' && !rows.some(f => f.path === selectedFile.path) ? [selectedFile, ...rows] : rows;
}
function* comparisonCandidates() {
  yield* browser.current()?.files ?? [];
  yield* detail?.files ?? [];
}
function isComparePair(files) { return files.length === 2 && files.every(file => file.kind === 'image'); }
const studio = makeImageStudio({
  fileURL,
  compare: compare.control,
  save(assetId, file, mode, blob) {
    if (mode === 'markup') {
      return changeAttachments(assetId, () => attachments.upload(assetId, blob,
        file.attachment ?? {kind: 'image_markup', source: file.path}));
    }
    const query = new URLSearchParams({path: file.path, mode, version: file.version});
    return api(`/api/save-image?${query}`, {
      method: 'POST', headers: {'X-Asset-Hub': '1', 'Content-Type': blob.type}, body: blob,
    });
  },
  async saved(assetId, file, mode, result, size) {
    if (mode === 'markup') {
      const ref = `#${result.markups.length}`;
      if (inboxSketch === assetId) {
        inboxSketch = null;
        aiDelivery.returnSketch(assetId, ref);
        return 'close';
      }
      const target = inspectorSketch;
      inspectorSketch = null;
      if (detail?.id === assetId) {
        insertImageRef(choiceInput($('review-panel'), target?.id === assetId ? target.key : undefined),
          ref, target?.id === assetId ? target.caret : null);
      }
      return;
    }
    const next = {...file, ...result, size, name: result.path.split('/').at(-1),
      ext: mode === 'new_version' ? '.png' : file.ext};
    if (mode === 'overwrite') compare.refresh(next);
    await readCatalog(false);
    if (selectedId === assetId) {
      const owner = assets.find(asset => asset.thumbnail === next.path)?.id ?? assetId;
      await jumpToAsset(owner, next.path, false);
    }
    if (mode === 'new_version') {
      compare.hold(file);
      notify('새 버전을 저장했습니다. 새 버전에서 비교를 누르면 원본과 비교할 수 있습니다.');
    } else notify('원본 이미지를 교체했습니다.');
  },
});
function previewImage() { return selectedFile?.kind === 'image' ? selectedFile : images()[0]; }
function attachmentOwner(file) {
  const id = file?.asset_id ?? detail?.id;
  return assetById.has(id) ? id : null;
}
function openImage(file = previewImage(), drawing = false) {
  if (file) studio.open(images(), file, attachmentOwner(file), drawing);
}
// Asset whose sketch was started from a review inbox card; saving it returns to that card.
let inboxSketch = null, inspectorSketch = null;
function openSketch(blob, file, kind, label) {
  const id = attachmentOwner(file);
  if (id) studio.open([{name: `${file.name} · ${label}`, blob, attachment: {kind, source: file.path}}], null, id, true);
}

const modelDialog = $('model-dialog');
const activeModal = () => document.activeElement?.closest('dialog[open]') ?? [...document.querySelectorAll('dialog[open]')].at(-1);
const attachments = makeReviewAttachments({el, button, fileURL, api, jsonPost, notify, studio, action, dropZone,
  markupPrefix: () => markupPrefix,
  note: () => choiceInput($('review-panel')),
  onAttached(id, refs) {
    if (detail?.id === id) insertImageRef(choiceInput($('review-panel')), refs);
  },
  onRemoved(id, number) {
    if (detail?.id !== id) return;
    if (drafts.has(id)) dropChoiceRef($('review-panel'), number);
    else inspector.updateReview(detail);
  },
  change: changeAttachments, owner: () => {
    const modal = activeModal();
    if (modal?.id === 'image-studio') return studio.owner();
    return !modal || modal === modelDialog ? attachmentOwner(selectedFile) : null;
  }});
const modelActive = () => stage.modelActive();
const viewerFocus = target => Boolean(target?.closest('[data-viewer]'));
function mediaFocus(target) {
  if (!target || target.tagName === 'BUTTON' && target.dataset.action !== 'play') return null;
  if (audio.isOpen() && audio.element.contains(target)) return audio;
  const video = stage.video(), viewer = stage.viewer();
  if (video?.element.contains(target)) return video;
  if (target.closest('[data-clip]') && viewer?.hasClip()) return {toggle: viewer.toggleClip};
  return null;
}
function activeMute(target) {
  return mediaFocus(target)?.mute ?? (audio.isOpen() ? audio.mute : stage.video()?.mute);
}
function largePreview() { stage.grow(); }
function closeTop(modal) {
  if (modal === modelDialog) stage.closeModal(true);
  else if (modal.id === 'image-studio') $('studio-close').click();
  else modal.close();
}
const actionRegistry = makeActions([
  {id: 'find', label: '검색으로 이동', key: '/', run: () => $('search').focus()},
  {id: 'palette', label: '동작 찾기', key: 'Ctrl+K / ⌘K', match: ['Ctrl+K', 'Meta+K'], aria: 'Control+K Meta+K',
    run: () => batchTools.openPalette()},
  {id: 'view-toggle', label: '그리드 / 목록 전환', run: () => browser.toggleView()},
  {id: 'navigate-folder', label: '폴더 들어가기', icon: 'folder', run: ({path}) => browser.openFolder(path)},
  {id: 'lightbox', label: '이미지 크게 보기', when: () => Boolean(previewImage()), run: () => openImage()},
  {id: 'draw', label: '그리기 / 수정 스튜디오 열기', when: () => Boolean(previewImage()), run: () => openImage(previewImage(), true)},
  {id: 'model-expand', label: '3D 크게 보기', when: modelActive, run: largePreview},
  {id: 'zip', label: 'ZIP 내보내기', when: () => deliveryAvailable('zip'), run: () => batchTools.run('zip')},
  {id: 'contact', label: '연락 시트 인쇄', when: () => deliveryAvailable('contact'), run: () => batchTools.run('contact')},
  {id: 'duplicates', label: '정확한 중복 검사 (SHA-256)', when: () => deliveryAvailable('duplicates'), run: () => batchTools.run('duplicates')},
  {id: 'large', label: '크게 보기', key: 'F', modal: true, when: ({modal, expand}) => Boolean(expand || (!modal || modal === modelDialog) && selectedFile?.previewable),
    run: ({expand}) => expand ? expand() : largePreview()},
  {id: 'fit', label: '화면 맞춤', key: 'Shift+F', modal: true, when: ({modal}) => (!modal || modal === modelDialog) && (modelActive() || selectedFile?.kind === 'image'),
    run: () => modelActive() ? stage.viewer().fit() : stage.resetImage()},
  {id: 'reset', label: '시점 초기화', key: 'Home', modal: true, when: ({modal}) => (!modal || modal === modelDialog) && (modelActive() || selectedFile?.kind === 'image'),
    run: () => modelActive() ? stage.viewer().reset() : stage.resetImage()},
  ...['Front +Z', 'Back −Z', 'Left −X', 'Right +X', 'Top +Y', 'Bottom −Y', 'Iso'].map((label, index) => ({
    id: `view${index}`, label, key: String(index + 1), scope: '3D 초점', modal: true,
    when: ({target}) => modelActive() && viewerFocus(target), run: () => stage.viewer().pointCamera(index),
  })),
  ...['a', 'b'].map((slot, index) => ({id: `deck-${slot}`, label: `${slot.toUpperCase()}로 전환`, key: slot.toUpperCase(), modal: true,
    scope: '이미지 비교 / 오디오 데크', when: ({modal}) => modal?.id === 'compare' || !modal && audio.canSwitch(slot),
    run: ({modal}) => modal?.id === 'compare' ? compare.switchTo(index) : (stage.video()?.pause(), audio.switchTo(slot)),
  })),
  {id: 'play', label: '재생 / 일시 정지', key: 'Space', match: ' ', modal: true, scope: '미디어 / 3D 클립 초점',
    when: ({target, play}) => Boolean(play || mediaFocus(target)), run: ({target, play}) => (play ?? mediaFocus(target).toggle)()},
  {id: 'mute', label: '미디어 음소거', key: 'M', scope: '열린 오디오 / 비디오',
    when: ({target, mute}) => Boolean(mute || activeMute(target)), run: ({target, mute}) => (mute ?? activeMute(target))()},
  {id: 'save-review', label: '리뷰 저장', key: 'Ctrl+Enter',
    when: ({save}) => Boolean(save || document.querySelector('#save-review:enabled')),
    run: ({save}) => save ? save() : $('save-review').click()},
  {id: 'help', label: '단축키 도움말', key: '?', aria: 'Shift+/', modal: true,
    when: ({modal}) => modal?.id !== 'shortcut-help', run: ({help}) => (help ?? actionRegistry.showHelp)()},
  {id: 'open-file', label: '파일 열기', icon: 'external', run: ({id, file}) => openContextFile(id, file)},
  {id: 'open-folder', label: '탐색기에서 폴더 열기', icon: 'folderOpen', run: ({path}) => action('folder', path)},
  {id: 'reveal', label: '파일 위치', run: ({path}) => action('explorer', path)},
  {id: 'copy-path', label: '경로 복사', icon: 'copy', run: ({path}) => copy(path, '경로를 복사했습니다.')},
  ...['a', 'b'].map(slot => ({id: `pin-audio-${slot}`, label: `데크 ${slot.toUpperCase()}에 지정`, run: ({file}) => {
    stage.video()?.pause(); audio.assign(slot, file);
  }})),
  {id: 'capture', label: 'PNG 캡처', icon: 'camera', run: async ({id, file}) => {
    if (selectedFile?.path !== file.path) await jumpToAsset(id, file.path);
    await currentRead;
    if (selectedFile?.path !== file.path || !modelActive()) return;
    if ($('stage-home').hidden) setCenter('split');
    const capture = document.querySelector('[data-capture]');
    if (capture) { capture.open = true; capture.querySelector('summary').focus(); }
  }},
], {
  getContext: () => ({target: document.activeElement, modal: activeModal()}),
  getModal: activeModal, closeModal: closeTop, items: contextItems, notify,
});
function bind(node, id, context) { return actionRegistry.bind(node, id, context); }
function actionButton(text, id, context, className) { return bind(el('button', className, text), id, context); }

function batchIds() { return [...new Set(browser.checked().map(file => file.asset_id).filter(id => assetById.has(id)))]; }
function selectedIds() {
  return browser.hasChecked() ? batchIds() : assetById.has(selectedId) ? [selectedId] : [];
}
function deliveryAvailable(kind) {
  return Boolean(browser.hasChecked() || browser.visible().length || kind === 'zip' && (collection || selectedFile));
}
function deliveryScope(kind) {
  const checked = browser.checked();
  if (kind === 'zip' && collection && !checked.length) {
    return {data: {collection_id: collection.id}, label: `모음: ${collection.name} · ${collection.asset_ids.length}개 애셋`};
  }
  const list = checked.length ? checked : kind === 'zip' && selectedFile ? [selectedFile] : browser.visible();
  if (!list.length) return null;
  return {files: list, data: {file_paths: list.map(file => file.path)}, label: `${checked.length ? '선택' : '현재'} 파일 ${list.length}개`};
}
function snapshotFilter() {
  return {query: $('search').value, category: filters.category, status: [...filters.reviews][0] ?? '',
    type: filters.kind, sort: browser.sort(), starred: filters.starred, folder: browser.current()?.path ?? '',
    scope: $('search-scope').value, stages: [...filters.stages]};
}
function setFilter(filter) {
  filters.category = filter.category; filters.kind = filter.type; filters.starred = filter.starred;
  filters.reviews = new Set(filter.status ? [filter.status] : []); filters.stages = new Set(filter.stages);
  $('search').value = filter.query; browser.setSort(filter.sort); $('category-filter').value = filter.category;
  renderFilters();
}
function applyFilter(filter) {
  collection = undefined; filters.members = null; setFilter(filter);
  $('search-scope').value = filter.scope ?? (filter.folder ? 'recursive' : 'all');
  return browser.navigate(browser.legacyPath(filter.folder));
}
function clearFilters() {
  const current = browser.current();
  if (current?.recent) {
    if (collection) batchTools.clearCollection();
    setFilter({...defaultFilter, sort: browser.sort()});
    browser.paint();
  } else {
    batchTools.useFilter({...defaultFilter, folder: current?.path ?? '', scope: $('search-scope').value, sort: browser.sort()});
  }
}
async function jumpToAsset(id, path, reset = true) {
  const asset = assetById.get(id);
  if (!path && !asset?.folder) { notify('파일이나 애셋이 보관함에 없습니다. 새로고침하세요.', true); return; }
  if (reset && (narrowed() || $('search').value)) setFilter({...defaultFilter, sort: browser.sort()});
  if (reset && collection && !filters.members.has(id)) { collection = undefined; filters.members = null; batchTools.clearCollection(); }
  if ($('search-scope').value === 'all') $('search-scope').value = 'current';
  if (!path && asset && !asset.writable) path = asset.thumbnail ?? (await api('/api/asset?' + new URLSearchParams({id}))).files[0].path;
  const place = path ? path.slice(0, Math.max(0, path.lastIndexOf('/'))) : asset.folder;
  return browser.navigate(place, {preferred: path});
}
let pictureRead, reviewOrigin;
const currentPicture = () => selectedFile?.path;
function paintReviewPictures() {
  for (const control of document.querySelectorAll('[data-review-picture]')) {
    pressed(control, control.dataset.reviewPicture === currentPicture());
  }
}

async function openReviewPicture(id, fallback, path, dock) {
  pictureRead?.abort();
  const {signal} = pictureRead = new AbortController();
  try {
    const file = await api('/api/review-picture?' + new URLSearchParams({path}), {signal});
    if (signal.aborted) return;
    pictureRead = null;
    dock?.();
    if ($('stage-home').hidden) setCenter('split');
    if (file.asset_id !== id && reviewOrigin?.id !== id) {
      reviewOrigin = {id, path: selectedId === id ? currentPicture() ?? fallback : fallback, inbox: Boolean(dock)};
      $('review-return').hidden = false;
    }
    if (selectedId !== id || file.asset_id !== id) {
      await jumpToAsset(file.asset_id, path);
    } else if (currentPicture() !== path) {
      selectedFile = file;
      paintReviewPictures();
      currentRead = stage.show(file, null, browser.current(), Promise.resolve(detail));
      await currentRead;
    }
    return file;
  } catch (error) {
    if (!signal.aborted) notify(error.message, true);
  }
}
$('review-return').onclick = async () => {
  const origin = reviewOrigin;
  if (!origin) return;
  reviewOrigin = null;
  $('review-return').hidden = true;
  await jumpToAsset(origin.id, origin.path);
  setSide('right', true);
  if (!origin.inbox || !$('pending-dialog').open) {
    $('review-tab').click();
    $('review-tab').focus();
  } else $('pending-close').focus();
};

function inspectorPictures(data) {
  return files => requestPictures({el, button, current: currentPicture,
    open: path => openReviewPicture(data.id, files?.[0]?.path, path)}, files);
}

function updateDelivery() {
  for (const [kind, id] of Object.entries(delivery)) $(id).disabled = !deliveryAvailable(kind);
  batchTools.membership();
}

async function contextItems({id, file, folder}, signal) {
  if (folder) return [
    {id: 'navigate-folder', context: {path: folder.path}}, {id: 'open-folder', context: {path: folder.path}},
    {id: 'copy-path', context: {path: folder.path}},
  ];
  const path = file.path;
  let result;
  if (id && file.media_url) {
    try { result = await api('/api/file-context?' + new URLSearchParams({id, path}), {signal}); }
    catch (error) { if (signal.aborted) throw error; }
  }
  const choices = [
    {id: 'open-file', context: {id, file}},
    {id: 'open-folder', context: {path: file.folder}},
    ...(result ? [{id: 'copy-path', label: '절대 경로 복사', context: {path: result.absolute}}] : []),
    {id: 'copy-path', label: '저장소 상대 경로 복사', context: {path}},
    ...(result?.unreal ?? []).map(path => ({id: 'copy-path', label: `복사: ${path}`, context: {path}})),
  ];
  if (file?.kind === 'audio') for (const slot of ['a', 'b']) choices.push({id: `pin-audio-${slot}`, context: {file}});
  if (file?.kind === 'model') choices.push({id: 'capture', context: {id, file}});
  return choices;
}
async function openContextFile(id, file) {
  if (file.kind === 'blend') return action('blender', file.path);
  if (['image', 'text', 'manifest', 'audio', 'video'].includes(file.kind)) return action('open', file.path);
  if (file.kind !== 'model') return action('explorer', file.path);
  return jumpToAsset(id, file.path);
}

function narrowed() { return Boolean(filters.members || filters.category || filters.kind || filters.starred || filters.stages.size || filters.reviews.size); }
function fileMatches(file, asset, terms) {
  if (filters.members && !filters.members.has(file.asset_id) ||
      filters.category && asset?.category !== filters.category ||
      filters.kind && (file.kind === 'blend' ? 'model' : file.kind) !== filters.kind ||
      filters.starred && !asset?.starred ||
      filters.reviews.size && !filters.reviews.has(asset?.status ?? 'unreviewed') ||
      [...filters.stages].some(stage => !(stage === 'ue' ? asset?.stages : file.stages)?.includes(stage))) return false;
  if (!terms.length) return true;
  const label = `${file.path} ${asset?.search ?? ''}`.toLocaleLowerCase();
  return terms.every(term => label.includes(term));
}
function renderFilters() {
  for (const [id, entries, current, change] of [
    ['kind-filters', kinds, filters.kind, value => { filters.kind = value; }],
    ['stage-filters', stageNames, filters.stages, value => { if (!filters.stages.delete(value)) filters.stages.add(value); }],
    ['review-filters', statuses, filters.reviews, value => { filters.reviews = filters.reviews.has(value) ? new Set() : new Set([value]); }],
  ]) {
    const group = $(id), focus = group.contains(document.activeElement) ? document.activeElement.dataset.value : null;
    group.replaceChildren(...Object.entries(entries).filter(([value]) => value !== 'ue' || ueEnabled).map(([value, name]) => {
      const choice = button(name, () => { change(value); renderFilters(); browser.paint(); });
      choice.dataset.value = value; pressed(choice, current instanceof Set ? current.has(value) : current === value); return choice;
    }));
    if (focus !== null) group.querySelector(`[data-value="${CSS.escape(focus)}"]`)?.focus();
  }
  pressed($('star-filter'), filters.starred);
  $('filter-button').textContent = narrowed() && !collection ? '필터 ● ▾' : '필터 ▾';
}
function syncSelection() {
  const files = browser.checked(), ids = batchIds(), bar = $('batch-bar');
  bar.hidden = !files.length;
  $('batch-compare').hidden = !isComparePair(files);
  $('batch-count').textContent = `${files.length} 파일 · ${ids.length} 애셋`;
  for (const id of ['batch-status', 'batch-tag', 'batch-add-tag', 'batch-remove-tag', 'batch-star', 'batch-unstar', 'batch-copy']) $(id).disabled = !ids.length;
  $('select-filtered').disabled = !browser.visible().length;
  updateDelivery();
}
function parseRecents() {
  try { const rows = JSON.parse(preference('asset-hub-recents')); return Array.isArray(rows) ? rows : []; }
  catch { return []; }
}
let recents = parseRecents();
function renderRail() {
  const favorite = assets.filter(asset => asset.starred);
  $('favorites-list').replaceChildren(...favorite.map(asset => button(asset.name, () => jumpToAsset(asset.id), 'quiet')));
  if (!favorite.length) $('favorites-list').append(el('p', 'section-info', '즐겨찾기 없음'));
  $('recent-list').replaceChildren(...recents.map(item => button(item.name, () => jumpToAsset(item.asset_id, item.path), 'quiet')));
  if (!recents.length) $('recent-list').append(el('p', 'section-info', '최근 선택 없음'));
}
function modelContext(file, local, signal) {
  if (assetById.has(file.asset_id)) {
    if (!modelDetails.has(file.asset_id)) {
      const pending = api('/api/asset?' + new URLSearchParams({id: file.asset_id}));
      modelDetails.set(file.asset_id, pending);
      pending.catch(() => { if (modelDetails.get(file.asset_id) === pending) modelDetails.delete(file.asset_id); });
    }
    return modelDetails.get(file.asset_id);
  }
  if (local?.path === file.folder) return {...local, folder: local.path};
  return api('/api/folder?' + new URLSearchParams({path: file.folder}), {signal}).then(data => ({...data, folder: data.path}));
}
async function selectEntry(file, folder, local) {
  const seq = ++detailSeq;
  pictureRead?.abort(); pictureRead = null;
  selectedFile = file; detail = null;
  paintReviewPictures();
  selectedId = folder ? folder.asset_id : file?.asset_id ?? local.asset_id;
  let pending = Promise.resolve(null);
  if (assetById.has(selectedId)) {
    const id = selectedId, writing = reviewWrite;
    pending = (async () => {
      if (writing) await writing;
      return api('/api/asset?' + new URLSearchParams({id}));
    })();
    if (file?.asset_id === id) {
      modelDetails.set(id, pending);
      pending.catch(() => { if (modelDetails.get(id) === pending) modelDetails.delete(id); });
    }
  }
  if (file && !folder) {
    recents = [{name: file.name, path: file.path, asset_id: file.asset_id}, ...recents.filter(entry => entry.path !== file.path)].slice(0, 12);
    preference('asset-hub-recents', JSON.stringify(recents)); renderRail();
  }
  updateDelivery();
  inspector.show(file, folder, local, pending);
  currentRead = stage.show(file, folder, local, pending.catch(() => null)).catch(error => {
    if (seq === detailSeq) notify(error.message, true);
  });
  detailRead = pending.then(data => {
    if (seq === detailSeq) {
      detail = data;
      for (const image of images()) compare.refresh(image);
    }
  }, () => {});
  await detailRead;
  if (seq === detailSeq) detailRead = null;
}
const browser = makeBrowser({el, button, pressed, api, notify, fileURL,
  owner: id => assetById.get(id), matches: fileMatches, narrowed, onSelect: selectEntry, onChange: syncSelection,
  onParent(path) {
    if (collection) { collection = undefined; filters.members = null; batchTools.clearCollection(); }
    setFilter({...defaultFilter, sort: browser.sort()});
    return browser.openFolder(path);
  },
  watch: actionRegistry.watch, modelContext, preference, statuses});
const stage = makeStage({el, button, api, fileURL, notify, copy, bind, audio, openImage, openSketch, canAttach: attachmentOwner,
  compare: compare.control, candidates: comparisonCandidates, action, jump: jumpToAsset,
  modelContext, onGeometry: (...args) => inspector.setGeometry(...args), onImage: (...args) => inspector.setImage(...args)});
const inspector = makeInspector({el, button, pressed, api, copy, section, statuses, reviewSection, reviewExtra, linksSection, uploadSection,
  stageNames, mutate: mutateReviews, action,
  star: id => mutateReviews([id], {starred: !assetById.get(id)?.starred}), getAsset: id => assetById.get(id)});
const batchTools = makeBatchTools({
  el, button, pressed, api, jsonPost, notify, assets: () => assets, scope: deliveryScope,
  selection: selectedIds, getFilter: snapshotFilter, applyFilter, jump: jumpToAsset, showFolder: path => action('folder', path),
  onCollection(row) {
    collection = row; filters.members = row ? new Set(row.asset_ids) : null;
    if (row) { $('search-scope').value = 'all'; browser.navigate(''); } else browser.paint();
  },
  quickActions: () => actionRegistry.available(['view-toggle', 'lightbox', 'model-expand', 'draw', 'duplicates', 'zip', 'contact']),
});

let unsentReviews = 0;
const aiDelivery = makeAIDelivery({api, jsonPost, el, button, pressed, dot, fileURL, copy, notify, preference,
  beforeSend: () => reviewWrite,
  onDelivered: refreshReviewStates,
  countsChanged(count) {
    unsentReviews = count;
    const stamp = $('review-save-status');
    if (stamp?.dataset.saved === 'true') stamp.textContent = savedReviewMessage();
  },
  jumpToAsset: (id, path) => jumpToAsset(id, path),
  openReviewPicture, currentPicture, revealInspector: () => setSide('right', true),
  async openEditor(row) {
    await jumpToAsset(row.asset_id, row.preview_file);
    inspectorSketch = null;
    inboxSketch = row.asset_id;
    if (selectedFile?.kind === 'image') openImage(selectedFile, true);
    else notify('각도를 잡고 연필 버튼으로 스케치한 뒤 저장하면 검토 카드로 돌아갑니다.');
  },
  async onReviewSaved(id, saved) {
    drafts.delete(id); roundEdits.delete(id);
    applyReview(id, saved);
    if (detail?.id === id) { detail.review = saved; inspector.updateReview(detail); }
    await browser.refresh({choose: false});
    renderRail();
  },
  uploadAttachment: (id, blob, options) => changeAttachments(id, () => attachments.upload(id, blob, options)),
  removeAttachment: (id, item) => attachments.remove(id, item),
  openAttachments: (entries, index, id) => attachments.openFiles(entries, index, id),
  dropZone,
});
function savedReviewMessage() { return `저장됨 · AI 전달 대기 ${unsentReviews}건`; }
async function refreshReviewStates() {
  const id = detail?.id, seq = detailSeq;
  if (id && !drafts.has(id) && !reviewWrite) {
    const review = await api(`/api/review?${new URLSearchParams({id})}`);
    if (seq === detailSeq && detail?.id === id && !drafts.has(id)) {
      detail.review = review;
      applyReview(id, review);
      inspector.updateReview(detail);
    }
  }
  await browser.refresh({choose: false});
}

function protectsInspector() {
  return activeModal() || drafts.has(selectedId) || reviewWrite;
}
async function readCatalog(reopen = false) {
  const ticket = ++catalogSeq;
  catalogReading = $('refresh').disabled = $('disk-change').disabled = true;
  try {
    if (reviewWrite) await reviewWrite;
    if (ticket !== catalogSeq) return;
    const reviewRevision = aiDelivery.revision();
    const data = await api('/api/assets');
    if (ticket !== catalogSeq) return;
    aiDelivery.setCounts(data, reviewRevision);
    assets = data.assets; assetById = new Map(assets.map(asset => [asset.id, asset]));
    for (const asset of assets) updateSearch(asset);
    signature = data.signature; modelDetails.clear();
    $('disk-change').hidden = true;
    document.title = data.title || 'GameAssetHub';
    $('hub-title').textContent = document.title;
    $('hub-title').title = document.title;
    markupPrefix = data.markup_prefix;
    ueEnabled = data.ue_enabled;
    const sync = $('sync-status');
    sync.hidden = !ueEnabled;
    sync.dataset.state = data.ue_sync;
    sync.textContent = ({ready: 'R3 경로 명부 연결됨', invalid: 'ContentPaths.json 읽기 실패',
      missing: 'R3 U0b 대기 중 (ContentPaths.json 미생성)', unconfigured: 'UE 경로 명부가 설정되지 않음'})[data.ue_sync] ?? '';
    renderFilters();
    const banner = $('catalog-banner'); banner.textContent = data.warnings.join(' · '); banner.hidden = !data.warnings.length;
    const tree = await api('/api/tree');
    if (ticket !== catalogSeq) return;
    browser.setTree(tree);
    renderRail();
    const location = browser.current();
    if (!location) await browser.openInitial();
    else await browser.refresh({preserve: true, choose: reopen && !protectsInspector()});
    if (!location) applyDeepLink();
  } catch (error) {
    if (ticket !== catalogSeq) return;
    if (!assets.length) $('grid').replaceChildren(el('div', 'empty', `보관함을 열지 못했습니다: ${error.message}`));
    notify(error.message, true);
  } finally {
    if (ticket === catalogSeq) catalogReading = $('refresh').disabled = $('disk-change').disabled = false;
  }
}
let reviewDiskRevision;
async function pollDisk() {
  if (document.hidden || polling || catalogReading || !signature) return;
  const ticket = catalogSeq, reviewRevision = aiDelivery.revision();
  polling = true;
  try {
    const result = await api('/api/catalog/signature');
    if (ticket !== catalogSeq || document.hidden) return;
    aiDelivery.setCounts(result, reviewRevision);
    if (result.review_revision !== reviewDiskRevision && !reviewWrite) {
      await refreshReviewStates();
      await aiDelivery.refreshInbox();
      reviewDiskRevision = result.review_revision;
    }
    const changed = result.signature !== signature;
    if (changed && $('disk-change').hidden) $('announcement').textContent = $('disk-change').textContent;
    $('disk-change').hidden = !changed;
    if (changed && $('auto-refresh').checked && !protectsInspector() && !uploadActive) await readCatalog(true);
  } catch { /* The next visible poll retries; keep any pending disk notice. */ }
  finally { polling = false; }
}
function updateSearch(asset) {
  asset.search = [asset.id, asset.name, asset.folder, categoryNames[asset.category], ...asset.tags, ...asset.types,
    ...asset.stages.map(stage => stageNames[stage]), statuses[asset.status]].join(' ').toLocaleLowerCase();
}
function applyReview(id, review) {
  const asset = assetById.get(id);
  if (!asset) return;
  if (!review.status) return;
  Object.assign(asset, {status: review.status, tags: review.tags, starred: review.starred,
    round_state: review.round_state}); updateSearch(asset);
}
function reviewBusy() {
  if (!reviewWrite && !catalogReading) return false;
  notify('앞선 읽기 또는 저장이 끝난 뒤 다시 시도하세요.');
  return true;
}
function queueReviewWrite(work) {
  // Finish an already-started detail read first. New reads wait for this write.
  const write = Promise.resolve(detailRead).then(work).finally(() => { reviewWrite = null; });
  reviewWrite = write.catch(() => {});
  return write;
}
function writeReview(work) {
  return queueReviewWrite(work).catch(error => notify(error.message, true));
}
async function changeAttachments(id, work, redraw = true) {
  if (reviewWrite || catalogReading) throw new Error('앞선 읽기 또는 저장이 끝난 뒤 다시 시도하세요.');
  return queueReviewWrite(async () => {
    const result = await work();
    const statusChanged = assetById.get(id)?.status !== result.review.status;
    aiDelivery.setCounts(result); applyReview(id, result.review);
    const draft = drafts.get(id);
    if (draft && draft.base_updated_at === result.previous_updated_at) draft.base_updated_at = result.review.updated_at;
    const promoteDraft = result.attachment && draft?.status === 'unreviewed';
    if (promoteDraft) draft.status = 'changes';
    if (detail?.id === id) {
      detail.review = result.review;
      if (statusChanged || promoteDraft) inspector.updateReview(detail);
      else {
        const list = $('review-markups'), stamp = $('review-save-status');
        if (redraw && list) attachments.render(list, detail, $('review-attachment-strip'));
        if (stamp && !draft) { stamp.dataset.saved = 'true'; stamp.textContent = savedReviewMessage(); }
      }
    }
    if (statusChanged) await browser.refresh({choose: false});
    return result;
  });
}
function mutateReviews(ids, fields) {
  if (!ids.length || reviewBusy()) return;
  if (ids.some(id => drafts.has(id))) { notify('선택한 애셋의 리뷰 초안을 먼저 저장하세요.', true); return; }
  batchWriting = new Set(ids);
  if (batchWriting.has(selectedId) && $('review-panel')) $('review-panel').inert = true;
  return writeReview(async () => {
    try {
      const result = await api('/api/reviews/batch', jsonPost({asset_ids: ids, ...fields}));
      const {reviews, updated} = result; aiDelivery.setCounts(result);
      for (const [id, review] of Object.entries(reviews)) applyReview(id, review);
      if (detail && Object.hasOwn(reviews, detail.id)) {
        detail.review = reviews[detail.id]; inspector.updateReview(detail);
      }
      await browser.refresh({choose: false}); renderRail();
      notify(updated ? `리뷰 ${updated}개를 변경했습니다.` : '변경할 항목이 없습니다.');
      return true;
    } finally {
      batchWriting.clear();
      if ($('review-panel')) $('review-panel').inert = false;
    }
  });
}
async function action(name, path) {
  try { await api('/api/action', jsonPost({action: name, path})); }
  catch (error) { notify(error.message, true); }
}
function section(title, corner) {
  const box = el('section', 'inspector-section'), head = el('div', 'section-head');
  head.append(el('h3', '', title)); if (corner) head.append(corner); box.append(head);
  return box;
}

function reviewExtra(title, ...content) {
  const extra = el('details', 'review-extra');
  extra.append(el('summary', '', title), ...content);
  return extra;
}

function pastReviewRounds(history, pictures) {
  const rounds = (history ?? []).filter(entry => entry.kind === 'round');
  if (!rounds.length) return null;
  const past = reviewExtra(`이전 검토 · ${rounds.length}건`);
  past.classList.add('review-round-history');
  for (const entry of rounds.reverse()) {
    const request = entry.review_request, choice = entry.choice;
    const stamp = entry.updated_at || request?.requested_at || entry.archived_at;
    const day = new Date(stamp).toLocaleString('ko-KR');
    const round = reviewExtra(entry.round_state ? `판 ${entry.round_state.round} · ${entry.round_state.label}` : `${statuses[entry.status]} · ${day}`);
    if (entry.round_state) round.append(roundBadge(el, entry.round_state));
    const view = pictures(request?.files), strip = view.strip();
    if (strip) round.append(strip);
    const delivered = sentRound({el, fileURL, pictures}, entry.sent_copy);
    if (delivered) round.append(delivered);
    if (request?.summary) round.append(view.text('p', '', `AI 요청: ${request.summary}`));
    if (request?.question) round.append(view.text('p', '', request.question));
    const notes = choice?.option_notes ?? {};
    for (const {key, label} of request?.options ?? []) {
      const note = Object.hasOwn(notes, key) ? notes[key] : '';
      const selected = choice?.picked?.includes(key), recommended = request.recommended?.includes(key);
      const option = view.text('p', '', `${key} ${label} (${selected ? '선택' : '미선택'}${recommended ? ', 추천' : ''})`);
      if (note) option.append(`: ${note}`);
      round.append(option);
    }
    if (choice?.other || choice?.other_checked) round.append(el('p', '', `기타${choice.other ? `: ${choice.other}` : ' (선택)'}`));
    if (choice?.reason) round.append(el('p', '', `이유: ${choice.reason}`));
    if (entry.notes) round.append(previousReviewNote(el, entry.notes));
    if (entry.markups?.length) {
      const files = el('div', 'attachment-chips');
      for (const [index, item] of entry.markups.entries()) {
        const ref = `#${index + 1}`;
        const link = el('a', 'attachment-thumb'), image = el('img');
        link.href = fileURL(item.path); link.target = '_blank'; link.rel = 'noopener';
        link.title = `${ref} ${item.note || '첨부 이미지 열기'}`;
        image.src = link.href; image.alt = link.title; image.loading = 'lazy';
        link.append(image); files.append(link);
      }
      round.append(files);
    }
    past.append(round);
  }
  return past;
}

function reviewSection(data) {
  const info = data.review.round_state, pictures = inspectorPictures(data);
  const past = pastReviewRounds(data.review.history, pictures);
  const box = el('section', 'review-editor');
  box.id = 'review-panel'; box.inert = batchWriting.has(data.id);
  const {locked, banner} = roundPresentation(info, info && roundEdits.get(data.id) === info.sent_at);
  if (banner) box.append(roundBadge(el, banner));
  const form = el('div', 'round-form');
  const shown = locked ? data.review.sent_copy ?? data.review : data.review;
  const req = shown.review_request;
  const answered = Boolean(info?.answered_at);
  const request = req && (info || req.requested_at && req.requested_at === shown.choice_requested_at) ? req : {};
  const view = pictures(request.files), requestStrip = view.strip();
  if (requestStrip) box.append(requestStrip);
  if (request.summary) box.append(view.text('p', 'inbox-request-note', `AI 요청: ${request.summary}`));
  if (locked) {
    box.append(...view.lockedLinks(request));
    box.append(lockRound(el, form, button('답변 고치기', () => {
      roundEdits.set(data.id, info.sent_at);
      inspector.updateReview(data);
      choiceInput($('review-panel'))?.focus();
    }, 'quiet round-edit')));
  } else {
    const delivered = sentRound({el, fileURL, pictures}, data.review.sent_copy);
    if (delivered) box.append(delivered);
    box.append(form);
  }
  const draft = (!locked && drafts.get(data.id)) || {status: shown.status ?? 'unreviewed', notes: shown.notes ?? '',
    tags: [...(data.review.tags ?? [])], pendingTag: '', base_updated_at: data.review.updated_at ?? null,
    request, ...choiceDraft(shown.choice, request.recommended, shown.choice || answered)};
  function remember() {
    drafts.set(data.id, draft); stamp.dataset.saved = 'false'; stamp.textContent = '저장되지 않은 변경';
  }
  const list = el('div', 'review-buttons');
  list.role = 'group'; list.setAttribute('aria-label', '리뷰 상태');
  const tags = el('div', 'pills'), tagLine = el('div', 'tag-line'), tagInput = el('input', 'tag-input');
  const stamp = el('p', 'section-info');
  stamp.id = 'review-save-status'; stamp.role = 'status';
  stamp.dataset.saved = String(!drafts.has(data.id) && Boolean(draft.base_updated_at));
  stamp.textContent = drafts.has(data.id) ? '저장되지 않은 변경' :
    draft.base_updated_at ? savedReviewMessage() : '아직 저장하지 않음';
  const statusButtons = reviewOrder.map(key => {
    const node = button('', () => { draft.status = key; renderStatus(); remember(); });
    node.append(dot(key), el('span', '', statuses[key])); node.dataset.status = key;
    return node;
  });
  function renderStatus() { for (const node of statusButtons) pressed(node, draft.status === node.dataset.status); }
  list.append(...statusButtons); renderStatus();
  const strip = el('div', 'attachment-chips'); strip.id = 'review-attachment-strip';
  async function attachIntoChoice(files, key, caret) {
    const images = filterImageFiles(files);
    if (!images.length) { notify('PNG, JPEG, WebP 이미지(한 장당 40 MiB 이하)만 첨부할 수 있어요.', true); return; }
    const refs = [];
    remember();
    try {
      for (const file of images) {
        const result = await changeAttachments(data.id, () => attachments.upload(data.id, file, {kind: 'photo'}));
        refs.push(`#${result.markups.length}`);
      }
      if (detail?.id === data.id && refs.length) {
        insertImageRef(choiceInput($('review-panel'), key), refs, caret);
        notify(`사진 ${refs.join(', ')}을 첨부했어요.`);
      }
    } catch (error) { notify(error.message, true); }
  }
  tagInput.placeholder = '태그 추가 (예: 재질)'; tagInput.maxLength = 32; tagInput.setAttribute('aria-label', '리뷰 태그');
  tagInput.value = draft.pendingTag;
  tagInput.oninput = () => { draft.pendingTag = tagInput.value; remember(); };
  function renderTags() {
    tags.replaceChildren(...draft.tags.map(tag => {
      const remove = button(tag, () => {
        draft.tags = draft.tags.filter(t => t !== tag); renderTags(); remember();
      }, 'tag-remove icon-label');
      remove.title = `${tag} 태그 삭제`; remove.setAttribute('aria-label', remove.title); remove.append(hubIcon('close'));
      return remove;
    }));
  }
  function addTag() {
    const tag = tagInput.value.trim();
    if (tag && !draft.tags.includes(tag)) {
      if (draft.tags.length >= 16) { notify('태그는 16개까지 추가할 수 있습니다.'); return false; }
      draft.tags.push(tag); renderTags(); remember();
    }
    draft.pendingTag = tagInput.value = '';
    return true;
  }
  tagInput.onkeydown = event => { if (event.key === 'Enter' && !event.ctrlKey && !event.isComposing) { event.preventDefault(); addTag(); } };
  renderTags(); tagLine.append(tagInput, setIconButton(button('', addTag), 'add', '리뷰 태그 추가'));
  const save = actionButton('리뷰 저장', 'save-review', {save: () => {
    if (reviewBusy() || !addTag()) return;
    save.disabled = true;
    const focused = data.files.find(file => file.path === selectedFile?.path);
    const sent = {status: draft.status, tags: [...draft.tags], base_updated_at: draft.base_updated_at,
      base_requested_at: draft.request.requested_at ?? null, focused_file: focused?.path ?? null, ...choiceFields(draft)};
    return writeReview(async () => {
      try {
        const saved = await api('/api/review', jsonPost({asset_id: data.id, ...sent}), headers => aiDelivery.setCounts({
          unsent_count: Number(headers.get('X-Asset-Hub-Unsent-Count')),
          pending_count: Number(headers.get('X-Asset-Hub-Pending-Count')),
          inbox_count: Number(headers.get('X-Asset-Hub-Inbox-Count')),
          inbox_waiting_count: Number(headers.get('X-Asset-Hub-Inbox-Waiting-Count')),
          inbox_reviewed_count: Number(headers.get('X-Asset-Hub-Inbox-Reviewed-Count')),
          inbox_sendable_count: Number(headers.get('X-Asset-Hub-Inbox-Sendable-Count')),
          inbox_delivered_count: Number(headers.get('X-Asset-Hub-Inbox-Delivered-Count')),
          badge_count: Number(headers.get('X-Asset-Hub-Badge-Count')),
        }));
        const currentChoice = choiceFields(draft);
        const changedInFlight = draft.status !== sent.status ||
          draft.tags.join('\0') !== sent.tags.join('\0') || Boolean(draft.pendingTag.trim()) ||
          currentChoice.picked !== sent.picked || currentChoice.other !== sent.other || currentChoice.reason !== sent.reason ||
          currentChoice.option_notes !== sent.option_notes || currentChoice.other_checked !== sent.other_checked ||
          currentChoice.used_precheck !== sent.used_precheck;
        draft.base_updated_at = saved.updated_at; data.review = saved;
        if (!changedInFlight) {
          drafts.delete(data.id); roundEdits.delete(data.id); stamp.dataset.saved = 'true'; stamp.textContent = savedReviewMessage();
        }
        applyReview(data.id, saved);
        if (!changedInFlight && data === detail) inspector.updateReview(data);
        await browser.refresh({choose: false}); renderRail();
        notify('리뷰를 저장했습니다.');
      } finally { save.disabled = false; }
    });
  }}, 'primary');
  save.id = 'save-review';
  const markups = el('div', 'review-markups'); markups.id = 'review-markups';
  attachments.render(markups, locked ? {...data, review: shown} : data, strip);
  const handoff = setIconButton(button('', () => copyAssetHandoff(data.id), 'quiet'), 'copy', '이 에셋 수정 지시 복사');
  function startSketch(key, caret) {
    inboxSketch = null;
    remember();
    inspectorSketch = {id: data.id, key, caret};
    if (selectedFile?.asset_id === data.id && stage.sketch(selectedFile.path)) return true;
    const image = previewImage();
    if (image && attachmentOwner(image) === data.id) { openImage(image, true); return true; }
    inspectorSketch = null;
    return false;
  }
  const attach = attachments.zone(data.id, () => startSketch(draft.activeField, null));
  const answer = reviewChoice({el, button, dropZone, upload: attachIntoChoice, requestText: locked ? el : view.text,
    sketch(key, caret) { if (!startSketch(key, caret)) notify('스케치할 사진이나 모델을 먼저 선택하세요.', true); },
    remember() {
      if (draft.status === 'unreviewed' && (draft.reason.trim() || draft.otherChecked ||
          draft.picked.length || Object.values(draft.optionNotes).some(text => text.trim()))) {
        draft.status = 'changes'; renderStatus();
      }
      remember();
    }}, draft.request, draft, {locked});
  form.append(list);
  if (draft.notes) form.append(previousReviewNote(el, draft.notes));
  form.append(strip, answer, markups);
  if (!locked) form.append(save, stamp, reviewExtra('태그와 리뷰 도구', tags, tagLine, attach, handoff));
  if (past) box.append(past);
  return box;
}
function linksSection(data) {
  if (!ueEnabled) return null;
  const box = section('Unreal 연동', el('small', '', `${data.links.length}개 경로`));
  if (!data.links.length) {
    box.append(el('p', 'section-info', '현재 명부에서 이 애셋의 /Game 경로를 찾지 못했습니다.'));
    return box;
  }
  const list = el('div', 'link-list');
  for (const link of data.links) {
    const row = el('div', 'link-row'), labels = el('div');
    labels.append(el('code', '', link.path), el('small', '', `${link.source} · ${link.kind === 'directory' ? '폴더' : '패키지'} ${link.exists ? '있음' : '없음'}`));
    row.append(dot(link.exists ? 'approved' : 'unreviewed'), labels); list.append(row);
  }
  box.append(list); return box;
}
function dropZone(node, receive) {
  const accept = e => e.dataTransfer?.types.includes('Files');
  node.ondragover = event => { if (accept(event)) { event.preventDefault(); event.dataTransfer.dropEffect = 'copy'; node.classList.add('is-over'); } };
  node.ondragleave = event => { if (!node.contains(event.relatedTarget)) node.classList.remove('is-over'); };
  node.ondrop = event => { if (accept(event)) { event.preventDefault(); node.classList.remove('is-over'); receive(event.dataTransfer.files); } };
}
function uploadSection(data, path) {
  const form = el('div', 'upload-target'), choose = el('select');
  choose.setAttribute('aria-label', '가져올 폴더');
  const targets = path ? [['folder', '현재 폴더']] : [];
  if (data?.writable) targets.push(...(data.category === 'SourceAudio' ? [['root', '애셋 폴더'], ['audio', '가져온 클립 / Import']] :
    [['work', '작업 / Work'], ['concept', '콘셉트 / Concept'], ['render', '렌더 / Renders'], ['export', '내보내기 / Export'], ['root', '애셋 폴더']]));
  for (const [key, name] of targets) choose.append(opt(key, name));
  const fileInput = el('input'); fileInput.type = 'file'; fileInput.hidden = fileInput.multiple = true;
  const receive = files => ingest(files, choose.value === 'folder' ? {target: 'folder', path} : {target: choose.value, asset_id: data.id});
  const select = setIconButton(button('', () => fileInput.click()), 'upload', '가져올 파일 선택');
  const drop = button('선택한 하위 폴더로 파일 놓기', () => fileInput.click(), 'dropzone');
  fileInput.onchange = () => { receive([...fileInput.files]); fileInput.value = ''; };
  dropZone(drop, receive); form.append(choose, select, drop, fileInput);
  return form;
}
async function ingest(input, target) {
  const files = [...input];
  if (!files.length) return;
  if (uploadActive) { notify('앞선 파일을 가져오는 중입니다.'); return; }
  uploadActive = true;
  const batch = target.target === 'inbox' ? {batch: files[0].name.replace(/\.[^.]+$/, '')} : {};
  let done = 0, renamed = 0, failures = [];
  try {
    for (const file of files) {
      notify(`가져오는 중 ${done + failures.length + 1}/${files.length} · ${file.name}`);
      try {
        const result = await api('/api/upload?' + new URLSearchParams({...target, ...batch, filename: file.name}),
          {method: 'POST', body: file, headers: {'X-Asset-Hub': '1', 'Content-Type': 'application/octet-stream'}});
        done++; if (result.renamed) renamed++;
      } catch (error) { failures.push(`${file.name}: ${error.message}`); }
    }
    if (done) await readCatalog(true);
    notify(`${done}개 가져옴${renamed ? ` · 이름 충돌 ${renamed}개에 번호 추가` : ''}${failures.length ? ` · ${failures.join(' / ')}` : ''}`, Boolean(failures.length));
  } finally { uploadActive = false; }
}

$('category-filter').append(opt('', '모든 카테고리'), ...Object.entries(categoryNames).map(([id, label]) => opt(id, label)));
$('category-filter').onchange = event => { filters.category = event.target.value; renderFilters(); browser.paint(); };
$('clear-filters').onclick = clearFilters;
function bindSettings(id, actionId) {
  const control = bind($(id), actionId), invoke = control.onclick;
  control.onclick = () => { $('settings-menu').hidePopover(); invoke(); };
}
bindSettings('quick-open', 'palette');
for (const [kind, id] of Object.entries(delivery)) bindSettings(id, kind);
let beforeFavorites;
$('star-filter').onclick = () => {
  const scope = $('search-scope'), current = browser.current();
  filters.starred = !filters.starred;
  renderFilters();
  if (current?.recent) { browser.paint(); return; }
  if (filters.starred) { beforeFavorites = scope.value; scope.value = 'all'; }
  else if (beforeFavorites) scope.value = beforeFavorites;
  if (current) browser.navigate(current.path, {preserve: true});
};
$('select-filtered').onclick = () => { $('filter-menu').hidePopover(); browser.selectAll(); };
$('clear-selection').onclick = () => browser.clearSelection();
setIconButton($('batch-compare'), 'compare', '비교', '비교 · 선택한 이미지 두 장');
$('batch-compare').onclick = () => {
  const files = browser.checked();
  if (isComparePair(files)) compare.open(files[0], files[1], comparisonCandidates());
};
$('batch-status').onchange = event => {
  const select = event.target, status = select.value; select.value = '';
  mutateReviews(batchIds(), {status});
};
async function batchTag(key) {
  const input = $('batch-tag'), tag = input.value.trim();
  if (!tag) { input.focus(); return; }
  if (await mutateReviews(batchIds(), {[key]: tag}) && input.value.trim() === tag) input.value = '';
}
$('batch-add-tag').onclick = () => batchTag('add_tag');
$('batch-remove-tag').onclick = () => batchTag('remove_tag');
$('batch-star').onclick = () => mutateReviews(batchIds(), {starred: true});
$('batch-unstar').onclick = () => mutateReviews(batchIds(), {starred: false});
$('batch-copy').onclick = async () => {
  const ids = batchIds();
  const control = $('batch-copy'); control.disabled = true;
  try {
    const reviews = await api('/api/reviews/export', jsonPost({asset_ids: ids}));
    const text = JSON.stringify(reviews, null, 2);
    if (!await copy(text, `선택한 리뷰 ${ids.length}개의 AI용 JSON을 복사했습니다.`) && !activeModal()) {
      aiDelivery.showPreview({machine: text});
    }
  } catch (error) { notify(error.message, true); }
  finally { control.disabled = false; }
};
$('refresh').onclick = $('disk-change').onclick = () => readCatalog(true);
function preference(key, value) {
  try {
    if (value === undefined) return localStorage.getItem(key);
    localStorage.setItem(key, value);
  } catch { /* Preferences are optional if storage is unavailable. */ }
}
$('auto-refresh').checked = preference('asset-hub-auto-refresh') === 'true';
$('auto-refresh').onchange = event => {
  preference('asset-hub-auto-refresh', event.target.checked);
  if (event.target.checked) pollDisk();
};
document.addEventListener('visibilitychange', pollDisk);
setInterval(pollDisk, 5000);
bindSettings('help-shortcuts', 'help');
bind($('audio-play'), 'play', {play: audio.toggle});
bind(audio.muteButton, 'mute', {mute: audio.mute});
for (const slot of ['a', 'b']) bind($(`play-${slot}`), `deck-${slot}`);
async function copyAssetHandoff(id) {
  try {
    if (reviewWrite) await reviewWrite;
    const result = await api('/api/reviews/handoff?' + new URLSearchParams({id}));
    if (!result.markdown) { notify('보낼 새 답변이 없습니다. 이미 보냈다면 먼저 답변을 고쳐 주세요.'); return; }
    if (!await copy(result.markdown, '이 애셋의 저장된 수정 지시를 복사했습니다.') && !activeModal()) {
      aiDelivery.showPreview({markdown: result.markdown, machine: JSON.stringify(result.reviews, null, 2)});
    }
  } catch (error) { notify(error.message, true); }
}
$('inbox').onclick = () => { $('settings-menu').hidePopover(); $('inbox-files').click(); };
$('inbox-files').onchange = event => { ingest(event.target.files, {target: 'inbox'}); event.target.value = ''; };
dropZone($('inbox'), files => ingest(files, {target: 'inbox'}));
window.addEventListener('dragover', event => { if (event.dataTransfer?.types.includes('Files')) event.preventDefault(); });
window.addEventListener('drop', event => { if (event.dataTransfer?.types.includes('Files')) event.preventDefault(); });
const workspace = $('workspace');
const themes = {'cyberpunk': 'Cyberpunk', dark: 'Dark', forest: 'Forest', gray: 'Gray', light: 'Light',
  midnight: 'Midnight', 'mint-gum': 'Mint Gum', pastel: 'Pastel', vampire: 'Vampire'};
function theme(value) {
  const next = Object.hasOwn(themes, value) ? value : 'dark';
  document.documentElement.dataset.theme = next; preference('asset-hub-theme', next);
  $('theme-select').value = next;
  if (modelActive()) stage.viewer().refreshLighting();
}
$('theme-select').append(...Object.entries(themes).map(([id, name]) => opt(id, name)));
$('theme-select').onchange = event => theme(event.target.value);
theme(preference('asset-hub-theme'));
const sides = {left: ['library-panel', 'left-split'], right: ['inspector', 'resizer']};
function setSide(side, show) {
  const [panel, handle] = sides[side], tab = $(`${side}-tab`);
  const [arrow, label] = tab.children;
  $(panel).hidden = $(handle).hidden = !show;
  workspace.dataset[side] = show ? 'open' : 'closed';
  arrow.textContent = (side === 'left') === show ? '←' : '→';
  tab.title = `${label.textContent} 패널 ${show ? '접기' : '펼치기'}`;
  tab.setAttribute('aria-label', tab.title); tab.setAttribute('aria-expanded', String(show));
  preference(`asset-hub-panel-${side}`, show);
}
for (const side of Object.keys(sides)) {
  $(`${side}-tab`).onclick = () => setSide(side, workspace.dataset[side] === 'closed');
  setSide(side, preference(`asset-hub-panel-${side}`) !== 'false');
}

function setCenter(state) {
  const filesOnly = state === 'files', previewOnly = state === 'preview';
  workspace.dataset.center = state;
  $('stage-home').hidden = filesOnly; $('file-browser').hidden = previewOnly;
  $('stage-split').hidden = filesOnly || previewOnly;
  $('center-up').hidden = filesOnly; $('center-down').hidden = previewOnly;
  $('center-up').textContent = previewOnly ? '↑ 둘 다 보기' : '↑ 파일 목록만';
  $('center-down').textContent = filesOnly ? '↓ 둘 다 보기' : '↓ 미리보기만';
  if (filesOnly) { stage.viewer()?.turntable(false); stage.video()?.pause(); }
  preference('asset-hub-panel-center', state);
}
for (const [dir, state] of [['up', 'files'], ['down', 'preview']]) {
  $(`center-${dir}`).onclick = () => {
    const split = workspace.dataset.center === 'split';
    setCenter(split ? state : 'split');
    $(`center-${split ? dir === 'up' ? 'down' : 'up' : dir}`).focus();
  };
}
const centerPreference = preference('asset-hub-panel-center');
setCenter(['files', 'preview'].includes(centerPreference) ? centerPreference : 'split');
function splitter(id, prop, fallback, min, max, position, axis, reverse = false) {
  const node = $(id);
  let preferred = Number(preference(`asset-hub-split-${id}`)) || fallback;
  let value;
  function set(next, save = true) {
    const ceiling = max(), floor = Math.min(min, ceiling);
    value = Math.max(floor, Math.min(ceiling, Math.round(next)));
    workspace.style.setProperty(prop, `${value}${axis === 'y' ? '%' : 'px'}`);
    node.setAttribute('aria-valuenow', value); node.setAttribute('aria-valuemin', floor); node.setAttribute('aria-valuemax', ceiling);
    if (save) { preferred = value; preference(`asset-hub-split-${id}`, preferred); }
  }
  let offset;
  node.onpointerdown = event => {
    if (event.button !== 0) return;
    offset = position(event) - value;
    node.setPointerCapture(event.pointerId);
  };
  node.onpointermove = event => { if (node.hasPointerCapture(event.pointerId)) set(position(event) - offset); };
  node.onkeydown = event => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const key = (axis === 'y' ? ['ArrowUp', 'ArrowDown'] : ['ArrowLeft', 'ArrowRight']).indexOf(event.key);
    if (key !== -1) { event.preventDefault(); set(value + (key ? 1 : -1) * (reverse ? -1 : 1) * (axis === 'y' ? 4 : 16)); }
  };
  set(preferred, false); window.addEventListener('resize', () => set(preferred, false));
}
function sideLimit(side, limit) {
  const layout = getComputedStyle(workspace);
  return Math.min(limit, Math.floor(workspace.clientWidth * Number(layout.getPropertyValue(`--${side}-share`))));
}
splitter('left-split', '--left', 250, 120, () => sideLimit('left', 430), event => event.clientX, 'x');
splitter('resizer', '--right', 340, 182, () => sideLimit('right', 620), event => innerWidth - event.clientX, 'x', true);
splitter('stage-split', '--stage', 63, 32, () => 79, event => {
  const rect = $('catalog').getBoundingClientRect(); return 100 * (event.clientY - rect.top) / rect.height;
}, 'y');
$('clear-thumbs').onclick = async () => {
  $('settings-menu').hidePopover();
  try { notify(`썸네일 캐시 ${await browser.clearThumbs()}개를 비웠습니다.`); }
  catch (error) { notify(error.message, true); }
};
document.addEventListener('keydown', event => {
  if (!event.altKey || event.ctrlKey || event.metaKey || activeModal() || event.target.matches('input, textarea, select')) return;
  const direction = {ArrowLeft: 'back', ArrowRight: 'forward', ArrowUp: 'up'}[event.key];
  if (direction) { event.preventDefault(); browser.nav(direction); }
});
function applyDeepLink() {
  const hash = location.hash || '';
  const queryAsset = new URLSearchParams(location.search).get('asset');
  if (hash === '#inbox') {
    aiDelivery.open('inbox');
  } else if (hash.startsWith('#asset=')) {
    const id = decodeURIComponent(hash.slice('#asset='.length));
    if (id && assetById.has(id)) jumpToAsset(id);
  } else if (queryAsset && assetById.has(queryAsset)) {
    jumpToAsset(queryAsset);
  }
}
window.addEventListener('hashchange', applyDeepLink);
for (const [icon, selectors] of Object.entries({
  settings: '#hub-settings',
  refresh: '#refresh, #disk-change, #ai-refresh',
  star: '#star-filter, #batch-star',
  search: '#quick-open',
  help: '#help-shortcuts',
  upload: '#inbox',
  download: '#export-zip',
  print: '#contact-sheet',
  trash: '#clear-thumbs, #collection-delete',
  pencil: '#collection-rename, #studio-draw',
  crop: '#studio-crop',
  play: '#audio-play',
  reset: '#clear-filters',
  checkList: '#select-filtered',
  tagOff: '#batch-remove-tag',
  tag: '#batch-add-tag',
  starOff: '#batch-unstar',
  zoomOut: '#size-down, #collection-remove',
  copy: '#batch-copy, #mcp-copy, #settings-json-copy, #inbox-copy-prompt, #pending-markdown-copy',
  add: '#collection-add, #collection-create',
  close: '#pending-close, #reference-close, #model-close, #deck-hide, #clear-selection, #shortcut-help header button, #quick-palette [data-close], #batch-tools-dialog [data-close]',
  grid: '#view-modes [data-view=grid]',
  list: '#view-modes [data-view=list]',
  zoomIn: '#size-up',
  back: 'button[data-nav=back], #studio-prev',
  forward: 'button[data-nav=forward], #studio-next',
  up: 'button[data-nav=up]',
})) {
  for (const node of document.querySelectorAll(selectors)) {
    const label = node.getAttribute('aria-label') || node.textContent.trim();
    setIconButton(node, icon, label, node.title || label);
  }
}
document.querySelector('.search>span').replaceChildren(hubIcon('search'));
$('find-duplicates').classList.add('icon-label');
$('find-duplicates').prepend(hubIcon('search'));
makeUpdates({api, jsonPost, notify, dirty: () => Boolean(
  drafts.size || reviewWrite || batchWriting.size || uploadActive || aiDelivery.busy() ||
  $('image-studio').open || $('batch-tag').value.trim()
)});
renderFilters(); readCatalog();
