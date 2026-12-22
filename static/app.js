import {t as $t, text as $text, prop as $prop, attr as $attr, option as $option, live as $live,
  locale as $locale, initLanguage, apiError, bound, joined, message, MessageError as $MessageError, errorText,
  refreshLanguagePacks, languagePacks, blockedLanguage} from './i18n.js';
import {makeAudioDeck, makeCompare} from './review-media.js';
import {makeImageStudio} from './image-studio.js';
import {hubIcon, makeActions, setIconButton} from './actions-menu.js';
import {makeBatchTools} from './batch-tools.js';
import {makeBrowser} from './studio-browser.js';
import {makeStage} from './studio-stage.js';
import {choiceDraft, choiceFields, choiceInput, dropChoiceRef, makeInspector, previousReviewNote, reviewChoice} from './studio-inspector.js';
import {filterImageFiles, insertImageRef, makeReviewAttachments} from './review-attachments.js';
import {makeAIDelivery} from './ai-delivery.js';
import {lockRound, optionRecommendation, requestPictures, reviewSaveButtons, roundBadge, roundLabel, roundPresentation, sentRound, unsavedAnswer} from './review-round.js';
import {makeUpdates} from './updates.js';
import {setText} from './dom-sync.js';

const $ = id => document.getElementById(id);
await initLanguage(preference);
const stageNames = {concept: $t('concept'), tripo: $t('ai_generation'), blender: 'Blender', render: $t('render'), audio: $t('audio'), engine: $t('engine_integration')};
const statuses = {unreviewed: $t('unreviewed'), approved: $t('approved'), changes: $t('changes_requested'), hold: $t('on_hold')};
const categoryNames = {Props: $t('props'), Monsters: $t('monsters'), Character: $t('characters'), Environment: $t('environment'), UI: 'UI',
  Concept: $t('concept'), Fx: $t('effects'), SourceAudio: $t('audio'), ArtDocs: $t('art_documents'), Tripo: $t('ai_generation_inbox'), Other: $t('other_sources')};
const reviewOrder = ['changes', 'approved', 'hold', 'unreviewed'];
const kinds = {'': $t('all'), model: '3D', image: $t('images'), audio: $t('audio'), video: $t('video'), text: $t('documents')};
const filters = {stages: new Set(), reviews: new Set(), kind: '', category: '', starred: false, members: null};
const defaultFilter = {query: '', category: '', status: '', type: '', sort: 'mtime-desc', starred: false, folder: '', stages: [], scope: 'current'};
const delivery = {zip: 'export-zip', duplicates: 'find-duplicates', contact: 'contact-sheet'};
const drafts = new Map(), modelDetails = new Map();
const roundEdits = new Map();
// Attachments as they were at the last save, for assets whose attachments changed since.
const attachmentsAtSave = new Map();
// The answer form the inspector shows: its draft and how to repaint it.
let reviewForm = null;
let assets = [], assetById = new Map(), collection;
let selectedId = null, detail = null, selectedFile = null, selectedFolder = null, detailSeq = 0, detailRead;
let catalogSeq = 0, catalogReading = false, signature, polling = false, uploadActive = false, reviewWrite;
let batchWriting = new Set(), toastTimer, currentRead;
let engine, markupPrefix;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) $text(node, text);
  return node;
}
function button(text, click, className) {
  const node = el('button', className, text);
  node.type = 'button'; node.onclick = click;
  return node;
}
function opt(value, text) { return $option(value, text); }
function pressed(node, value) { node.setAttribute('aria-pressed', String(value)); }
function dot(status) {
  const node = el('i', 'status-dot');
  node.dataset.status = status;
  $prop(node, 'title', statuses[status] ?? status);
  return node;
}
function fileURL(path, stamp) {
  return '/api/file/' + path.split('/').map(encodeURIComponent).join('/') + (stamp ? `?v=${stamp}` : '');
}
let pageBuild, buildCheck;
const buildNotice = $('build-notice');
buildNotice.oncancel = event => event.preventDefault();
$('build-reload').onclick = () => location.reload();

function showBuildNotice(restart) {
  $text($('build-notice-title'), $t(restart ? 'restart_the_hub' : 'reload_this_page'));
  $text($('build-notice-message'), $t(restart ? 'hub_files_changed_restart' : 'hub_restarted_reload'));
  if (!buildNotice.open) buildNotice.showModal();
}

function checkBuild() {
  return buildCheck ??= (async () => {
    const response = await fetch('/api/build', {cache: 'no-store', signal: AbortSignal.timeout(4000)});
    if (response.status === 404) { showBuildNotice(true); return; }
    if (!response.ok) return;
    const {started, current} = await response.json();
    if (started !== current) showBuildNotice(true);
    else if (pageBuild && pageBuild !== started) showBuildNotice(false);
    pageBuild ??= started;
  })().catch(() => { /* Offline is not evidence of a version mismatch. */ }).finally(() => { buildCheck = null; });
}

const initialBuild = checkBuild();
window.addEventListener('focus', checkBuild);
setInterval(() => { if (!document.hidden) checkBuild(); }, 30000);

async function api(path, options, onResponse) {
  await initialBuild;
  if (buildNotice.open) throw new DOMException('', 'AbortError');
  const response = await fetch(path, options);
  const started = response.headers.get('X-Asset-Hub-Build');
  if (response.status === 404 || (pageBuild && started && started !== pageBuild)) await checkBuild();
  if (buildNotice.open) throw new DOMException('', 'AbortError');
  const data = await response.json();
  if (!response.ok) throw apiError(data, response.status);
  onResponse?.(response.headers);
  return data;
}
const jsonPost = data => ({method: 'POST', headers: {'X-Asset-Hub': '1', 'Content-Type': 'application/json'}, body: JSON.stringify(data)});
function notify(text, error = false) {
  const toast = $('toast');
  clearTimeout(toastTimer);
  $text(toast, text); toast.dataset.error = error; toast.hidden = false;
  $text($('announcement'), text);
  toastTimer = setTimeout(() => { toast.hidden = true; }, error ? 6500 : 3500);
}
async function copy(text, message) {
  try { await navigator.clipboard.writeText(text); notify(message); return true; }
  catch { notify($t('clipboard_access_is_unavailable_copy_the_text'), true); return false; }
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
    await readCatalog();
    if (selectedId === assetId) {
      const owner = assets.find(asset => asset.thumbnail === next.path)?.id ?? assetId;
      await jumpToAsset(owner, next.path, false);
    }
    if (mode === 'new_version') {
      compare.hold(file);
      notify($t('new_version_saved_choose_compare_on_the'));
    } else notify($t('original_image_replaced'));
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
  if (id) studio.open([{name: $live(() => `${file.name} · ${label}`), blob, attachment: {kind, source: file.path}}], null, id, true);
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
  {id: 'find', label: $t('go_to_search'), key: '/', run: () => $('search').focus()},
  {id: 'palette', label: $t('find_actions'), key: 'Ctrl+K / ⌘K', match: ['Ctrl+K', 'Meta+K'], aria: 'Control+K Meta+K',
    run: () => batchTools.openPalette()},
  {id: 'view-toggle', label: $t('switch_grid_list'), run: () => browser.toggleView()},
  {id: 'navigate-folder', label: $t('open_folder'), icon: 'folder', run: ({path}) => browser.openFolder(path)},
  {id: 'lightbox', label: $t('enlarge_image'), when: () => Boolean(previewImage()), run: () => openImage()},
  {id: 'draw', label: $t('open_drawing_editing_studio'), when: () => Boolean(previewImage()), run: () => openImage(previewImage(), true)},
  {id: 'model-expand', label: $t('enlarge_3d_preview'), when: modelActive, run: largePreview},
  {id: 'zip', label: $t('export_zip'), when: () => deliveryAvailable('zip'), run: () => batchTools.run('zip')},
  {id: 'contact', label: $t('print_contact_sheet'), when: () => deliveryAvailable('contact'), run: () => batchTools.run('contact')},
  {id: 'duplicates', label: $t('find_exact_duplicates_sha_256'), when: () => deliveryAvailable('duplicates'), run: () => batchTools.run('duplicates')},
  {id: 'large', label: $t('enlarge'), key: 'F', modal: true, when: ({modal, expand}) => Boolean(expand || (!modal || modal === modelDialog) && selectedFile?.previewable),
    run: ({expand}) => expand ? expand() : largePreview()},
  {id: 'fit', label: $t('fit_to_view'), key: 'Shift+F', modal: true, when: ({modal}) => (!modal || modal === modelDialog) && (modelActive() || selectedFile?.kind === 'image'),
    run: () => modelActive() ? stage.viewer().fit() : stage.resetImage()},
  {id: 'reset', label: $t('reset_view'), key: 'Home', modal: true, when: ({modal}) => (!modal || modal === modelDialog) && (modelActive() || selectedFile?.kind === 'image'),
    run: () => modelActive() ? stage.viewer().reset() : stage.resetImage()},
  ...['Front +Z', 'Back −Z', 'Left −X', 'Right +X', 'Top +Y', 'Bottom −Y', 'Iso'].map((label, index) => ({
    id: `view${index}`, label, key: String(index + 1), scope: $t('focus_3d_view'), modal: true,
    when: ({target}) => modelActive() && viewerFocus(target), run: () => stage.viewer().pointCamera(index),
  })),
  ...['a', 'b'].map((slot, index) => ({id: `deck-${slot}`, label: $t('switch_to', {p1: slot.toUpperCase()}), key: slot.toUpperCase(), modal: true,
    scope: $t('compare_images_audio_decks'), when: ({modal}) => modal?.id === 'compare' || !modal && audio.canSwitch(slot),
    run: ({modal}) => modal?.id === 'compare' ? compare.switchTo(index) : (stage.video()?.pause(), audio.switchTo(slot)),
  })),
  {id: 'play', label: $t('play_pause'), key: 'Space', match: ' ', modal: true, scope: $t('focus_media_3d_clip'),
    when: ({target, play}) => Boolean(play || mediaFocus(target)), run: ({target, play}) => (play ?? mediaFocus(target).toggle)()},
  {id: 'mute', label: $t('mute_media'), key: 'M', scope: $t('open_audio_video'),
    when: ({target, mute}) => Boolean(mute || activeMute(target)), run: ({target, mute}) => (mute ?? activeMute(target))()},
  {id: 'save-review', label: $t('save_review'), key: 'Ctrl+Enter',
    when: ({save}) => Boolean(save || document.querySelector('#save-review:enabled')),
    run: ({save}) => save ? save() : $('save-review').click()},
  {id: 'help', label: $t('keyboard_shortcut_help'), key: '?', aria: 'Shift+/', modal: true,
    when: ({modal}) => modal?.id !== 'shortcut-help', run: ({help}) => (help ?? actionRegistry.showHelp)()},
  {id: 'open-file', label: $t('open_file'), icon: 'external', run: ({id, file}) => openContextFile(id, file)},
  {id: 'open-folder', label: $t('open_folder_in_file_explorer'), icon: 'folderOpen', run: ({path}) => action('folder', path)},
  {id: 'reveal', label: $t('file_location'), run: ({path}) => action('explorer', path)},
  {id: 'copy-path', label: $t('copy_path'), icon: 'copy', run: ({path}) => copy(path, $t('path_copied'))},
  {id: 'capture', label: $t('capture_png'), icon: 'camera', run: async ({id, file}) => {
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
    return {data: {collection_id: collection.id}, label: $t('collection_assets', {p1: collection.name, p2: collection.asset_ids.length})};
  }
  const list = checked.length ? checked : kind === 'zip' && selectedFile ? [selectedFile] : browser.visible();
  if (!list.length) return null;
  return {files: list, data: {file_paths: list.map(file => file.path)}, label: $t('files', {p1: checked.length ? $t('selected') : $t('current'), p2: list.length})};
}
function snapshotFilter() {
  return {query: $('search').value, category: filters.category, status: [...filters.reviews][0] ?? '',
    type: filters.kind, sort: browser.sort(), starred: filters.starred, folder: browser.current()?.path ?? '',
    scope: $('search-scope').value, stages: [...filters.stages]};
}
function setFilter(filter) {
  filters.category = filter.category; filters.kind = filter.type; filters.starred = filter.starred;
  filters.reviews = new Set(filter.status ? [filter.status] : []); filters.stages = new Set(filter.stages);
  if (!engine) filters.stages.delete('engine');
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
  if (!path && !asset?.folder) { notify($t('the_file_or_asset_isnt_in_the'), true); return; }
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
      selectedFile = file; selectedFolder = null;
      paintReviewPictures();
      currentRead = stage.show(file, null, browser.current(), Promise.resolve(detail));
      await currentRead;
    }
    return file;
  } catch (error) {
    if (!signal.aborted) notify(errorText(error), true);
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
  return files => requestPictures({el, button, fileURL, current: currentPicture,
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
    ...(result ? [{id: 'copy-path', label: $t('copy_absolute_path'), context: {path: result.absolute}}] : []),
    {id: 'copy-path', label: $t('copy_repository_relative_path'), context: {path}},
  ];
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
      [...filters.stages].some(stage => !(stage === 'engine' ? asset?.stages : file.stages)?.includes(stage))) return false;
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
    const group = $(id), offered = Object.entries(entries).filter(([value]) => value !== 'engine' || engine);
    if (group.children.length !== offered.length) group.replaceChildren(...offered.map(([value, name]) => {
      const choice = button(name, () => { change(value); renderFilters(); browser.paint(); });
      choice.dataset.value = value; return choice;
    }));
    for (const choice of group.children) {
      pressed(choice, current instanceof Set ? current.has(choice.dataset.value) : current === choice.dataset.value);
    }
  }
  pressed($('star-filter'), filters.starred);
  setText($('filter-button'), narrowed() && !collection ? $t('filters') : $t('filters_2'));
}
function syncSelection() {
  const files = browser.checked(), ids = batchIds(), bar = $('batch-bar');
  bar.hidden = !files.length;
  $('batch-compare').hidden = !isComparePair(files);
  setText($('batch-count'), $t('files_assets', {p1: files.length, p2: ids.length}));
  for (const id of ['batch-status', 'batch-tag', 'batch-add-tag', 'batch-remove-tag', 'batch-star', 'batch-unstar', 'batch-copy']) $(id).disabled = !ids.length;
  $('select-filtered').disabled = !browser.visible().length;
  updateDelivery();
}
function parseRecents() {
  try { const rows = JSON.parse(preference('asset-hub-recents')); return Array.isArray(rows) ? rows : []; }
  catch { return []; }
}
let recents = parseRecents(), railKey;
function renderRail() {
  const favorite = assets.filter(asset => asset.starred);
  const key = JSON.stringify([favorite.map(asset => [asset.id, asset.name]),
    recents.map(item => [item.asset_id, item.path, item.name])]);
  if (key === railKey) return;
  railKey = key;
  $('favorites-list').replaceChildren(...favorite.map(asset => button(asset.name, () => jumpToAsset(asset.id), 'quiet')));
  if (!favorite.length) $('favorites-list').append(el('p', 'section-info', $t('no_favorites')));
  $('recent-list').replaceChildren(...recents.map(item => button(item.name, () => jumpToAsset(item.asset_id, item.path), 'quiet')));
  if (!recents.length) $('recent-list').append(el('p', 'section-info', $t('no_recent_selections')));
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
  selectedFile = file; selectedFolder = folder; detail = null;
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
    if (seq === detailSeq) notify(errorText(error), true);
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
const fileStamp = file => file && `${file.path}\0${file.version}\0${file.size}`;
const folderStamp = folder => folder && JSON.stringify([folder.file_count, folder.folder_count, folder.sidecar]);
// What the inspector draws from an asset, as the part around the review and the part from its
// files. Other fields and files can change without a repaint.
function inspectorStamps(data) {
  const textured = ['model', 'blend'].includes(selectedFile?.kind);
  const drawn = data.files.filter(file => file.dimensions || ['text', 'manifest'].includes(file.kind) || textured && file.kind === 'image');
  return [[data.review, data.stages, data.writable, data.category, data.warnings, data.links],
    [data.assembly, drawn.map(file => [file.path, file.dimensions])]].map(part => JSON.stringify(part));
}
// Rebuild inspector content without losing the reader's place.
async function repaintInspector(paint = inspector.updateReview) {
  const views = [$('inspector-info'), $('inspector-review')].map(root => ({root, top: root.scrollTop,
    open: [...root.querySelectorAll('details')].map(node => node.open)}));
  const active = document.activeElement, root = views.find(view => view.root.contains(active))?.root;
  // A rebuilt control is the same one if it reads the same; rows added above it must not shift focus.
  const alike = node => [...root.querySelectorAll(node.tagName)].filter(other => other.className === node.className &&
    other.textContent === node.textContent && other.getAttribute('aria-label') === node.getAttribute('aria-label'));
  const place = root && alike(active).indexOf(active);
  const typed = $('inspector-info').querySelector('.tag-input')?.value;
  await paint(detail);
  const input = $('inspector-info').querySelector('.tag-input');
  if (typed && input) input.value = typed;
  for (const {root: panel, top, open} of views) {
    panel.querySelectorAll('details').forEach((node, index) => { node.open = open[index] ?? node.open; });
    panel.scrollTop = top;
  }
  if (root && !active.isConnected) alike(active)[place]?.focus({preventScroll: true});
}
// Apply a catalog refresh to what the preview and inspector already show. The preview reloads
// only when its own file changed, the inspector only when what it draws did.
async function refreshSelection() {
  if (protectsInspector() || detailRead) return;
  const seq = detailSeq, id = selectedId;
  const folder = selectedFolder && browser.folder(selectedFolder.path);
  if (selectedFolder && !folder) return;
  let file = folder ? folder.hero : selectedFile && browser.file(selectedFile.path);
  // A review picture can be on show from outside the current listing.
  if (!folder && selectedFile) file ??= await api('/api/review-picture?' + new URLSearchParams({path: selectedFile.path})).catch(() => null);
  const data = assetById.has(id) ? await api('/api/asset?' + new URLSearchParams({id})).catch(() => null) : null;
  if (seq !== detailSeq || !folder && selectedFile && !file) return;
  // A folder shows its newest file, so its preview follows that file too.
  const reload = fileStamp(file) !== fileStamp(selectedFile);
  const described = reload || folderStamp(folder) !== folderStamp(selectedFolder);
  selectedFile = file; selectedFolder = folder;
  if (data) modelDetails.set(id, Promise.resolve(data));
  const drawn = data && detail ? inspectorStamps(detail) : [];
  const [review, files] = data ? inspectorStamps(data).map((stamp, part) => stamp !== drawn[part]) : [];
  // Keep the object: the mounted review form saves against it.
  if (data) detail = detail ? Object.assign(detail, data) : data;
  const location = browser.current();
  if (reload) {
    paintReviewPictures();
    currentRead = stage.show(file, folder, location, Promise.resolve(detail)).catch(error => {
      if (seq === detailSeq) notify(errorText(error), true);
    });
  }
  // The file's own size and date changed: redraw the whole inspector around the reader.
  if (described) await repaintInspector(data => {
    const ready = Promise.resolve(data);
    inspector.show(file, folder, location, ready);
    return ready;
  });
  else if (review) await repaintInspector();
  else if (files) await repaintInspector(inspector.updateFiles);
  if (review || files) for (const image of images()) compare.refresh(image);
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
const inspector = makeInspector({el, button, pressed, api, copy, section, statuses, reviewSection, reviewExtra, uploadSection,
  stageNames, mutate: mutateReviews, action, getEngine: () => engine,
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
  onDelivered() { attachmentsAtSave.clear(); return refreshReviewStates(); },
  onControls: () => reviewForm?.paint(),
  countsChanged(count) {
    unsentReviews = count;
    const stamp = $('review-save-status');
    if (stamp?.dataset.saved === 'true') $text(stamp, savedReviewMessage());
  },
  jumpToAsset: (id, path) => jumpToAsset(id, path),
  openReviewPicture, currentPicture, revealInspector: () => setSide('right', true),
  async openEditor(row) {
    await jumpToAsset(row.asset_id, row.preview_file);
    inspectorSketch = null;
    inboxSketch = row.asset_id;
    if (selectedFile?.kind === 'image') openImage(selectedFile, true);
    else notify($t('set_the_angle_sketch_with_the_pencil'));
  },
  async onReviewSaved(id, saved) {
    drafts.delete(id); roundEdits.delete(id); attachmentsAtSave.delete(id);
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
function savedReviewMessage() { return $t('saved_pending_delivery_to_ai', {p1: unsentReviews}); }
async function refreshReviewStates() {
  const id = detail?.id, seq = detailSeq;
  if (id && !drafts.has(id) && !reviewWrite) {
    const review = await api(`/api/review?${new URLSearchParams({id})}`);
    if (seq === detailSeq && detail?.id === id && !drafts.has(id) && JSON.stringify(review) !== JSON.stringify(detail.review)) {
      detail.review = review;
      applyReview(id, review);
      repaintInspector();
    }
  }
  await browser.refresh({choose: false});
}

function protectsInspector() {
  return activeModal() || drafts.has(selectedId) || reviewWrite;
}
async function readCatalog(manual = false) {
  const ticket = ++catalogSeq;
  catalogReading = true;
  // A background pass leaves the buttons alone: dimming them each time reads as flicker.
  if (manual) $('refresh').disabled = $('disk-change').disabled = true;
  try {
    if (reviewWrite) await reviewWrite;
    if (ticket !== catalogSeq) return;
    const reviewRevision = aiDelivery.revision();
    const [data, tree] = await Promise.all([api('/api/assets'), api('/api/tree')]);
    if (ticket !== catalogSeq) return;
    aiDelivery.setCounts(data, reviewRevision);
    assets = data.assets; assetById = new Map(assets.map(asset => [asset.id, asset]));
    for (const asset of assets) updateSearch(asset);
    signature = data.signature; modelDetails.clear();
    $('disk-change').hidden = true;
    $prop(document, 'title', data.title || 'GameAssetHub');
    setText($('hub-title'), document.title);
    $prop($('hub-title'), 'title', document.title);
    markupPrefix = data.markup_prefix;
    engine = data.engine;
    renderFilters();
    const banner = $('catalog-banner'); setText(banner, joined(data.warnings.map(message), ' · ')); banner.hidden = !data.warnings.length;
    browser.setTree(tree);
    renderRail();
    const location = browser.current();
    if (!location) {
      await browser.openInitial();
      applyDeepLink();
    } else {
      await browser.refresh({preserve: true, choose: !protectsInspector()});
      await refreshSelection();
    }
  } catch (error) {
    if (ticket !== catalogSeq) return;
    if (!assets.length) $('grid').replaceChildren(el('div', 'empty', $t('could_not_open_library', {p1: errorText(error)})));
    notify(errorText(error), true);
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
    const apply = changed && $('auto-refresh').checked && !protectsInspector() && !uploadActive;
    // The notice is for a change that waits for the user; an automatic refresh never flashes it.
    const notice = changed && !apply;
    if (notice && $('disk-change').hidden) $text($('announcement'), $('disk-change').textContent);
    $('disk-change').hidden = !notice;
    if (apply) await readCatalog();
  } catch { /* The next visible poll retries; keep any pending disk notice. */ }
  finally { polling = false; }
}
function updateSearch(asset) {
  asset.search = [asset.id, asset.name, asset.folder, categoryNames[asset.category], ...asset.tags, ...asset.types,
    ...asset.stages.map(stage => stageNames[stage]), statuses[asset.status]].join(' ').toLocaleLowerCase();
}
window.addEventListener('hub-languagechange', () => assets.forEach(updateSearch));

function applyReview(id, review) {
  const asset = assetById.get(id);
  if (!asset) return;
  if (!review.status) return;
  Object.assign(asset, {status: review.status, tags: review.tags, starred: review.starred,
    round_state: review.round_state}); updateSearch(asset);
}
function reviewBusy() {
  if (!reviewWrite && !catalogReading) return false;
  notify($t('wait_for_the_current_load_or_save'));
  return true;
}
function queueReviewWrite(work) {
  // Finish an already-started detail read first. New reads wait for this write.
  const write = Promise.resolve(detailRead).then(work).finally(() => { reviewWrite = null; });
  reviewWrite = write.catch(() => {});
  return write;
}
function writeReview(work) {
  return queueReviewWrite(work).catch(error => notify(errorText(error), true));
}
async function changeAttachments(id, work, redraw = true) {
  if (reviewWrite || catalogReading) throw new $MessageError($t('wait_for_the_current_load_or_save'));
  return queueReviewWrite(async () => {
    if (detail?.id === id && !attachmentsAtSave.has(id)) attachmentsAtSave.set(id, detail.review.markups ?? []);
    const result = await work();
    const statusChanged = assetById.get(id)?.status !== result.review.status;
    aiDelivery.setCounts(result); applyReview(id, result.review);
    const draft = drafts.get(id);
    // A form without edits has no stored draft but saves from the same base.
    for (const form of [draft, reviewForm?.id === id ? reviewForm.draft : null]) {
      if (form && form.base_updated_at === result.previous_updated_at) form.base_updated_at = result.review.updated_at;
    }
    const promoteDraft = result.attachment && draft?.status === 'unreviewed';
    if (promoteDraft) draft.status = 'changes';
    if (detail?.id === id) {
      detail.review = result.review;
      if (statusChanged || promoteDraft) inspector.updateReview(detail);
      else {
        const list = $('review-markups');
        if (redraw && list) attachments.render(list, detail, $('review-attachment-strip'));
        if (reviewForm?.id === id) reviewForm.refresh();
      }
    }
    if (statusChanged) await browser.refresh({choose: false});
    return result;
  });
}
function mutateReviews(ids, fields) {
  if (!ids.length || reviewBusy()) return;
  if (ids.some(id => drafts.has(id))) { notify($t('save_the_selected_assets_review_draft_first'), true); return; }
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
      notify(message(result.warning) || (updated ? $t('reviews_updated', {p1: updated}) : $t('nothing_to_change')), Boolean(result.warning));
      return true;
    } finally {
      batchWriting.clear();
      if ($('review-panel')) $('review-panel').inert = false;
    }
  });
}
async function action(name, path) {
  try { await api('/api/action', jsonPost({action: name, path})); }
  catch (error) { notify(errorText(error), true); }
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
  const past = reviewExtra($t('previous_reviews', {p1: rounds.length}));
  past.classList.add('review-round-history');
  for (const entry of rounds.reverse()) {
    const request = entry.review_request, choice = entry.choice;
    const stamp = entry.updated_at || request?.requested_at || entry.archived_at;
    const round = reviewExtra(entry.round_state ? roundLabel(entry.round_state) :
      $live(() => `${statuses[entry.status]} · ${new Date(stamp).toLocaleString($locale())}`));
    if (entry.round_state) round.append(roundBadge(el, entry.round_state));
    const view = pictures(request?.files);
    const requestSection = request && view.request(request);
    if (requestSection) round.append(requestSection);
    const delivered = sentRound({el, fileURL, pictures}, entry.sent_copy);
    if (delivered) round.append(delivered);
    const notes = choice?.option_notes ?? {};
    for (const {key, label} of request?.options ?? []) {
      const note = Object.hasOwn(notes, key) ? notes[key] : '';
      const selected = choice?.picked?.includes(key), recommended = request.recommended?.includes(key);
      const option = view.text('p', '', `${label} (${selected ? $t('selected') : $t('not_selected')})`);
      if (recommended) option.append(optionRecommendation(el));
      if (note) option.append(`: ${note}`);
      round.append(option);
    }
    if (choice?.other || choice?.other_checked) round.append(el('p', '', $t('other', {p1: choice.other ? `: ${choice.other}` : $t('selected_2')})));
    if (choice?.reason) round.append(el('p', '', $t('reason', {p1: choice.reason})));
    if (entry.notes) round.append(previousReviewNote(el, entry.notes));
    if (entry.markups?.length) {
      const files = el('div', 'attachment-chips');
      for (const [index, item] of entry.markups.entries()) {
        const ref = `#${index + 1}`;
        const link = el('a', 'attachment-thumb'), image = el('img');
        link.href = fileURL(item.path); link.target = '_blank'; link.rel = 'noopener';
        $prop(link, 'title', $live(() => `${ref} ${item.note || $t('open_attached_image')}`));
        image.src = link.href; $prop(image, 'alt', link.title); image.loading = 'lazy';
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
  const box = el('section', 'review-editor'), extras = el('div', 'review-extras');
  if (past) extras.append(past);
  box.id = 'review-panel'; box.inert = batchWriting.has(data.id);
  box.dataset.pictureScope = extras.dataset.pictureScope = '';
  const {locked, banner} = roundPresentation(info, info && roundEdits.get(data.id) === info.sent_at);
  if (banner) box.append(roundBadge(el, banner));
  const form = el('div', 'round-form');
  const shown = locked ? data.review.sent_copy ?? data.review : data.review;
  const req = shown.review_request;
  const answered = Boolean(info?.answered_at);
  const request = req && (info || req.requested_at && req.requested_at === shown.choice_requested_at) ? req : {};
  const view = pictures(request.files), requestSection = view.request(request);
  if (requestSection) box.append(requestSection);
  const reply = el('section', 'review-answer');
  reply.append(el('h3', 'review-heading', $t('my_answer')));
  if (locked) {
    reply.append(...view.lockedLinks(request.options));
    reply.append(lockRound(el, form, button($t('edit_answer'), () => {
      roundEdits.set(data.id, info.sent_at);
      inspector.updateReview(data);
      choiceInput($('review-panel'))?.focus();
    }, 'quiet round-edit')));
  } else {
    const delivered = sentRound({el, fileURL, pictures}, data.review.sent_copy);
    if (delivered) extras.append(delivered);
    reply.append(form);
  }
  box.append(reply);
  const draft = (!locked && drafts.get(data.id)) || {status: shown.status ?? 'unreviewed', notes: shown.notes ?? '',
    tags: [...(data.review.tags ?? [])], pendingTag: '', base_updated_at: data.review.updated_at ?? null,
    request, ...choiceDraft(shown.choice, request.recommended, shown.choice || answered)};
  const unsaved = () => {
    const pending = draft.pendingTag.trim();
    const tags = pending && !draft.tags.includes(pending) ? [...draft.tags, pending] : draft.tags;
    return unsavedAnswer(data.review, {...draft, tags, attachments: data.review.markups},
      attachmentsAtSave.get(data.id) ?? data.review.markups);
  };
  function paintStamp() {
    const stored = Boolean(draft.base_updated_at);
    const dirty = drafts.has(data.id) || stored && unsaved();
    stamp.dataset.saved = String(!dirty && stored); stamp.dataset.error = false;
    $text(stamp, dirty ? $t('unsaved_changes') : stored ? savedReviewMessage() : $t('not_saved_yet'));
  }
  // Only a form that differs from the stored answer is a draft: reverting an edit drops it.
  function remember() {
    if (unsaved()) drafts.set(data.id, draft);
    else drafts.delete(data.id);
    paintStamp(); submits?.paint();
  }
  const list = el('div', 'review-buttons');
  list.role = 'group'; $attr(list, 'aria-label', $t('review_status'));
  const tags = el('div', 'pills'), tagLine = el('div', 'tag-line'), tagInput = el('input', 'tag-input');
  const stamp = el('p', 'section-info ai-action-result');
  stamp.id = 'review-save-status'; stamp.role = 'status';
  let submits;
  paintStamp();
  const statusButtons = reviewOrder.map(key => {
    const node = button('', () => { draft.status = key; renderStatus(); remember(); });
    const indicator = dot(key); indicator.setAttribute('aria-hidden', 'true');
    node.append(indicator, el('span', '', statuses[key])); node.dataset.status = key;
    return node;
  });
  function renderStatus() { for (const node of statusButtons) pressed(node, draft.status === node.dataset.status); }
  list.append(...statusButtons); renderStatus();
  const strip = el('div', 'attachment-chips'); strip.id = 'review-attachment-strip';
  async function attachIntoChoice(files, key, caret) {
    const images = filterImageFiles(files);
    if (!images.length) { notify($t('only_png_jpeg_or_webp_images_up'), true); return; }
    const refs = [];
    remember();
    try {
      for (const file of images) {
        const result = await changeAttachments(data.id, () => attachments.upload(data.id, file, {kind: 'photo'}));
        refs.push(`#${result.markups.length}`);
      }
      if (detail?.id === data.id && refs.length) {
        insertImageRef(choiceInput($('review-panel'), key), refs, caret);
        notify($t('photos_attached', {p1: refs.join(', ')}));
      }
    } catch (error) { notify(errorText(error), true); }
  }
  $prop(tagInput, 'placeholder', $t('add_tag_e_g_material')); tagInput.maxLength = 32; $attr(tagInput, 'aria-label', $t('review_tags'));
  tagInput.value = draft.pendingTag;
  tagInput.oninput = () => { draft.pendingTag = tagInput.value; remember(); };
  function renderTags() {
    tags.replaceChildren(...draft.tags.map(tag => {
      const remove = button(tag, () => {
        draft.tags = draft.tags.filter(t => t !== tag); renderTags(); remember();
      }, 'tag-remove icon-label');
      const label = $t('remove_tag', {p1: tag});
      $prop(remove, 'title', label); $attr(remove, 'aria-label', label); remove.append(hubIcon('close'));
      return remove;
    }));
  }
  function addTag() {
    const tag = tagInput.value.trim();
    if (tag && !draft.tags.includes(tag)) {
      if (draft.tags.length >= 16) { notify($t('you_can_add_up_to_16_tags')); return false; }
      draft.tags.push(tag); renderTags(); remember();
    }
    draft.pendingTag = tagInput.value = '';
    return true;
  }
  tagInput.onkeydown = event => { if (event.key === 'Enter' && !event.ctrlKey && !event.isComposing) { event.preventDefault(); addTag(); } };
  renderTags(); tagLine.append(tagInput, setIconButton(button('', addTag), 'add', $t('add_review_tag')));
  function persist(andSend) {
    const focused = data.files.find(file => file.path === selectedFile?.path);
    const sent = {status: draft.status, tags: [...draft.tags], base_updated_at: draft.base_updated_at,
      base_requested_at: draft.request.requested_at ?? null, focused_file: focused?.path ?? null, ...choiceFields(draft)};
    return queueReviewWrite(async () => {
      const saved = await aiDelivery.postReview({asset_id: data.id, ...sent});
      const currentChoice = choiceFields(draft);
      const changedInFlight = draft.status !== sent.status ||
        draft.tags.join('\0') !== sent.tags.join('\0') || Boolean(draft.pendingTag.trim()) ||
        currentChoice.picked !== sent.picked || currentChoice.other !== sent.other || currentChoice.reason !== sent.reason ||
        currentChoice.option_notes !== sent.option_notes || currentChoice.other_checked !== sent.other_checked ||
        currentChoice.used_precheck !== sent.used_precheck;
      draft.base_updated_at = saved.updated_at; data.review = saved;
      attachmentsAtSave.delete(data.id);
      if (!changedInFlight) { drafts.delete(data.id); roundEdits.delete(data.id); paintStamp(); }
      applyReview(data.id, saved);
      if (!changedInFlight && data === detail) inspector.updateReview(data);
      await browser.refresh({choose: false}); renderRail();
      if (!andSend) notify(message(saved.warning) || $t('review_saved'), Boolean(saved.warning));
      return saved;
    });
  }
  submits = reviewSaveButtons({el, button, labelled: true, keys: 'Ctrl+Enter', unsaved,
    answered: () => draft.status !== 'unreviewed',
    deliverable: () => Boolean(data.review.round_state?.deliverable),
    busy: () => aiDelivery.working(),
    hasTarget: () => aiDelivery.hasTarget(),
    submit(andSend, dirty) {
      if (reviewBusy() || dirty && !addTag()) return;
      const status = () => $('review-save-status') ?? undefined;
      aiDelivery.submitReview({assetId: data.id, name: assetById.get(data.id).name, andSend,
        save: dirty ? () => persist(andSend) : null, saveLine: status, deliveryLine: status});
    },
  });
  bind(submits.saveButton, 'save-review', {save: submits.save});
  submits.saveButton.id = 'save-review';
  const markups = el('div', 'review-markups'); markups.id = 'review-markups';
  attachments.render(markups, locked ? {...data, review: shown} : data, strip);
  const handoff = setIconButton(button('', () => copyAssetHandoff(data.id), 'quiet'), 'copy', $t('copy_this_assets_revision_instructions'));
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
  const answer = reviewChoice({el, button, dropZone, upload: attachIntoChoice, requestText: view.text,
    sketch(key, caret) { if (!startSketch(key, caret)) notify($t('select_a_photo_or_model_to_sketch'), true); },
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
  if (!locked) {
    const actions = el('div', 'actions review-save-row');
    actions.append(submits.saveButton, submits.sendButton);
    form.append(actions, stamp, reviewExtra($t('tags_and_review_tools'), tags, tagLine, attach, handoff));
    reviewForm = {id: data.id, draft, paint: submits.paint, refresh() { paintStamp(); submits.paint(); }};
    aiDelivery.ensureTargets();
  } else reviewForm = null;
  return {editor: box, extras};
}
function dropZone(node, receive) {
  const accept = e => e.dataTransfer?.types.includes('Files');
  node.ondragover = event => { if (accept(event)) { event.preventDefault(); event.dataTransfer.dropEffect = 'copy'; node.classList.add('is-over'); } };
  node.ondragleave = event => { if (!node.contains(event.relatedTarget)) node.classList.remove('is-over'); };
  node.ondrop = event => { if (accept(event)) { event.preventDefault(); node.classList.remove('is-over'); receive(event.dataTransfer.files); } };
}
function uploadSection(data, path) {
  const form = el('div', 'upload-target'), choose = el('select');
  $attr(choose, 'aria-label', $t('import_destination'));
  const targets = path ? [['folder', $t('current_folder')]] : [];
  if (data?.writable) targets.push(...(data.category === 'SourceAudio' ? [['root', $t('asset_folder')], ['audio', $t('imported_clips_import')]] :
    [['work', $t('work_work')], ['concept', $t('concept_concept')], ['render', $t('renders_renders')], ['export', $t('exports_export')], ['root', $t('asset_folder')]]));
  for (const [key, name] of targets) choose.append(opt(key, name));
  const fileInput = el('input'); fileInput.type = 'file'; fileInput.hidden = fileInput.multiple = true;
  const receive = files => ingest(files, choose.value === 'folder' ? {target: 'folder', path} : {target: choose.value, asset_id: data.id});
  const select = setIconButton(button('', () => fileInput.click()), 'upload', $t('select_files_to_import'));
  const drop = button($t('drop_files_in_the_selected_subfolder'), () => fileInput.click(), 'dropzone');
  fileInput.onchange = () => { receive([...fileInput.files]); fileInput.value = ''; };
  dropZone(drop, receive); form.append(choose, select, drop, fileInput);
  return form;
}
async function ingest(input, target) {
  const files = [...input];
  if (!files.length) return;
  if (uploadActive) { notify($t('an_import_is_already_in_progress')); return; }
  uploadActive = true;
  const batch = target.target === 'inbox' ? {batch: files[0].name.replace(/\.[^.]+$/, '')} : {};
  let done = 0, renamed = 0, failures = [];
  try {
    for (const file of files) {
      notify($t('importing', {p1: done + failures.length + 1, p2: files.length, p3: file.name}));
      try {
        const result = await api('/api/upload?' + new URLSearchParams({...target, ...batch, filename: file.name}),
          {method: 'POST', body: file, headers: {'X-Asset-Hub': '1', 'Content-Type': 'application/octet-stream'}});
        done++; if (result.renamed) renamed++;
      } catch (error) { failures.push(`${file.name}: ${errorText(error)}`); }
    }
    if (done) await readCatalog();
    notify($t('imported', {p1: done, p2: renamed ? $t('renamed_to_avoid_conflicts', {p1: renamed}) : '', p3: failures.length ? ` · ${failures.join(' / ')}` : ''}), Boolean(failures.length));
  } finally { uploadActive = false; }
}

$('category-filter').append(opt('', $t('all_categories')), ...Object.entries(categoryNames).map(([id, label]) => opt(id, label)));
$('category-filter').onchange = event => { filters.category = event.target.value; renderFilters(); browser.paint(); };
$('clear-filters').onclick = clearFilters;
function bindSettings(id, actionId) {
  const control = bind($(id), actionId), invoke = control.onclick;
  control.onclick = () => { $('settings-menu').hidePopover(); invoke(); };
}
const languageForm = $('language-create'), languageList = $('language-issues'), languageFeedback = $('language-feedback');
let translationPath, languageBusy = false, announcedBlock;

function announceLanguageBlock() {
  const blocked = blockedLanguage();
  const key = 'asset-hub-language-block-notice';
  if (!blocked) {
    announcedBlock = null;
    try { sessionStorage.removeItem(key); } catch { /* Optional tab storage. */ }
    return;
  }
  if (announcedBlock === blocked.code) return;
  announcedBlock = blocked.code;
  try {
    if (sessionStorage.getItem(key) === blocked.code) return;
    sessionStorage.setItem(key, blocked.code);
  } catch { /* A single notice per page still works without storage. */ }
  notify($t('language_blocked_notice', {p1: blocked.name}), true);
}

function paintLanguageIssues() {
  const rows = languagePacks().filter(pack => pack.blocked).map(pack => {
    const row = el('article');
    row.append(el('strong', '', $t('language_blocked_option', {p1: pack.name})),
      el('p', 'section-info', joined(pack.reasons.map(message), ' ')));
    if (pack.can_export) row.append(button($t('language_export_updates'), event => languageAction(event.currentTarget, async () => {
      showTranslationFile(await api('/api/settings/languages/export', jsonPost({code: pack.code})));
      await loadLanguagePacks();
    })));
    return row;
  });
  languageList.replaceChildren(...rows);
  languageList.hidden = !rows.length;
}

async function loadLanguagePacks() {
  await refreshLanguagePacks();
  paintLanguageIssues();
}

async function languageAction(control, action) {
  if (languageBusy) return;
  languageBusy = true; control.disabled = true; languageFeedback.hidden = true;
  try { await action(); }
  catch (error) { $text(languageFeedback, errorText(error)); languageFeedback.hidden = false; }
  finally { languageBusy = false; control.disabled = false; }
}

function showTranslationFile({path}) {
  translationPath = path;
  $text($('language-path'), path);
  $('language-output').hidden = false;
  $('language-prompt').hidden = true;
}

languageForm.onsubmit = event => {
  event.preventDefault();
  languageAction(event.submitter, async () => {
    showTranslationFile(await api('/api/settings/languages', jsonPost({
      code: $('language-code').value, name: $('language-name').value,
    })));
    languageForm.reset();
    $('language-add').open = false;
    await loadLanguagePacks();
  });
};
$('language-open').onclick = event => languageAction(event.currentTarget,
  () => api('/api/settings/languages/open', jsonPost({})));
$('language-copy').onclick = async () => {
  const prompt = $t('language_ai_prompt', {p1: translationPath}), field = $('language-prompt');
  if (await copy(String(prompt), $t('language_prompt_copied'))) { field.hidden = true; return; }
  $prop(field, 'value', prompt);
  field.hidden = false; field.focus(); field.select();
};
$('settings-menu').addEventListener('toggle', event => {
  if (event.newState === 'open') {
    languageFeedback.hidden = true;
    loadLanguagePacks().catch(error => {
      $text(languageFeedback, errorText(error)); languageFeedback.hidden = false;
    });
  }
});
window.addEventListener('hub-languagechange', announceLanguageBlock);
announceLanguageBlock();

const tasteEnabled = $('taste-enabled'), tasteFolder = $('taste-folder'), tasteFeedback = $('taste-feedback');
const tasteControls = [tasteEnabled, tasteFolder, $('taste-folder-save'), $('taste-folder-open')];
let tastePreferences, tasteBusy = false;
async function tasteAction(run, success) {
  if (tasteBusy) return;
  tasteBusy = true;
  for (const control of tasteControls) control.disabled = true;
  tasteFeedback.hidden = true;
  let updated = false;
  try {
    await run();
    updated = true;
    if (success) { $text(tasteFeedback, success); tasteFeedback.hidden = false; }
  } catch (error) {
    $text(tasteFeedback, errorText(error));
    tasteFeedback.hidden = false;
  } finally {
    if (tastePreferences) {
      tasteEnabled.checked = tastePreferences.enabled;
      $prop(tasteFolder, 'placeholder', tastePreferences.default_folder);
      if (updated) tasteFolder.value = tastePreferences.folder;
      for (const control of tasteControls) control.disabled = false;
    }
    tasteBusy = false;
  }
}
$('settings-menu').addEventListener('toggle', event => {
  if (event.newState === 'open') tasteAction(async () => {
    tastePreferences = await api('/api/settings/taste');
  });
});
tasteFolder.oninput = () => { tasteFeedback.hidden = true; };
tasteEnabled.onchange = () => tasteAction(async () => {
  tastePreferences = await api('/api/settings/taste', jsonPost({enabled: tasteEnabled.checked}));
});
$('taste-folder-form').onsubmit = event => {
  event.preventDefault();
  tasteAction(async () => {
    tastePreferences = await api('/api/settings/taste', jsonPost({folder: tasteFolder.value}));
  }, $t('save_folder_updated'));
};
$('taste-folder-open').onclick = () => tasteAction(() => api('/api/settings/taste/open', jsonPost({})));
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
setIconButton($('batch-compare'), 'compare', $t('compare'), $t('compare_two_selected_images'));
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
    if (!await copy(text, $t('ai_json_copied_for_the_selected_reviews', {p1: ids.length})) && !activeModal()) {
      aiDelivery.showPreview({machine: text});
    }
  } catch (error) { notify(errorText(error), true); }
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
    if (!result.markdown) { notify($t('there_is_no_new_answer_to_send')); return; }
    if (!await copy(result.markdown, $t('saved_revision_instructions_for_this_asset_copied')) && !activeModal()) {
      aiDelivery.showPreview({markdown: result.markdown, machine: JSON.stringify(result.reviews, null, 2)});
    }
  } catch (error) { notify(errorText(error), true); }
}
$('inbox').onclick = () => { $('settings-menu').hidePopover(); $('inbox-files').click(); };
$('inbox-files').onchange = event => { ingest(event.target.files, {target: 'inbox'}); event.target.value = ''; };
dropZone($('inbox'), files => ingest(files, {target: 'inbox'}));
window.addEventListener('dragover', event => { if (event.dataTransfer?.types.includes('Files')) event.preventDefault(); });
window.addEventListener('drop', event => { if (event.dataTransfer?.types.includes('Files')) event.preventDefault(); });
const workspace = $('workspace');
const themes = ['cyberpunk', 'dark', 'forest', 'gray', 'light', 'midnight', 'mint-gum', 'pastel', 'vampire'];
function theme(value) {
  const next = themes.includes(value) ? value : 'dark';
  document.documentElement.dataset.theme = next; preference('asset-hub-theme', next);
  $('theme-select').value = next;
  if (modelActive()) stage.viewer().refreshLighting();
}
$('theme-select').append(...themes.map(id => opt(id, $t(`theme_${id.replaceAll('-', '_')}`))));
$('theme-select').onchange = event => theme(event.target.value);
theme(preference('asset-hub-theme'));
const sides = {left: ['library-panel', 'left-split'], right: ['inspector', 'resizer']};
function setSide(side, show) {
  const [panel, handle] = sides[side], tab = $(`${side}-tab`);
  const [arrow, label] = tab.children;
  $(panel).hidden = $(handle).hidden = !show;
  workspace.dataset[side] = show ? 'open' : 'closed';
  $text(arrow, (side === 'left') === show ? '←' : '→');
  const description = $t('panel', {p1: bound(label), p2: show ? $t('collapse') : $t('expand')});
  $prop(tab, 'title', description);
  $attr(tab, 'aria-label', description); tab.setAttribute('aria-expanded', String(show));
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
  $text($('center-up'), previewOnly ? $t('show_both') : $t('files_only'));
  $text($('center-down'), filesOnly ? $t('show_both_2') : $t('preview_only'));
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
  try { notify($t('thumbnail_cache_cleared_entries', {p1: await browser.clearThumbs()})); }
  catch (error) { notify(errorText(error), true); }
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
  download: '#export-zip',
  print: '#contact-sheet',
  trash: '#clear-thumbs, #collection-delete',
  pencil: '#collection-rename, #studio-draw',
  crop: '#studio-crop',
  play: '#audio-play',
  reset: '#clear-filters',
  checkList: '#select-filtered, #find-duplicates',
  tagOff: '#batch-remove-tag',
  tag: '#batch-add-tag',
  starOff: '#batch-unstar',
  zoomOut: '#collection-remove',
  copy: '#batch-copy, #mcp-copy, #settings-json-copy, #pending-markdown-copy',
  add: '#collection-add, #collection-create',
  close: '#pending-close, #reference-close, #model-close, #deck-hide, #clear-selection, #shortcut-help header button, #quick-palette [data-close], #batch-tools-dialog [data-close]',
  grid: '#view-modes [data-view=grid]',
  list: '#view-modes [data-view=list]',
  back: 'button[data-nav=back], #studio-prev',
  forward: 'button[data-nav=forward], #studio-next',
  up: 'button[data-nav=up]',
})) {
  for (const node of document.querySelectorAll(selectors)) {
    const label = bound(node, '@aria-label') ?? bound(node) ?? (node.getAttribute('aria-label') || node.textContent.trim());
    setIconButton(node, icon, label, bound(node, '@title') ?? bound(node, 'title') ?? (node.title || label));
  }
}
document.querySelector('.search>span').replaceChildren(hubIcon('search'));
$('inbox').prepend(hubIcon('upload'));
makeUpdates({api, jsonPost, notify, dirty: () => Boolean(
  drafts.size || reviewWrite || batchWriting.size || uploadActive || aiDelivery.busy() ||
  $('image-studio').open || $('batch-tag').value.trim()
)});
renderFilters(); readCatalog();
