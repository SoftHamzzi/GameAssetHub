import {t as $t, text as $text, prop as $prop, attr as $attr, live as $live, dateFormat as $dateFormat,
  nameOrder as $nameOrder, MessageError as $MessageError, catalogLabel, joined, number, numberFormat, errorText} from './i18n.js';
import {setIconButton} from './actions-menu.js';
import {setText, syncChildren} from './dom-sync.js';
import {soundThumbnail} from './audio-view.js';
import {kindGlyphs, roundBadge} from './review-round.js';
import {touch, phone, smaller, afar} from './touch.js';

const $ = id => document.getElementById(id);
const order = $nameOrder({numeric: true, sensitivity: 'base'});
const statusOrder = ['changes', 'hold', 'unreviewed', 'approved'];
const fullTime = $dateFormat({dateStyle: 'long', timeStyle: 'medium'});
const monthDay = $dateFormat({month: 'short', day: 'numeric'});
const storageSize = numberFormat({minimumFractionDigits: 1, maximumFractionDigits: 1});
const fileGroups = new Map([
  ['model', $t('file_group_3d')], ['effect', $t('effects')], ['image', $t('renders_images')], ['text', $t('documents')],
  ['audio', $t('audio')], ['other', $t('file_group_other')],
]);
function fileGroup(file) {
  return file.kind === 'blend' ? 'model' : fileGroups.has(file.kind) ? file.kind : 'other';
}
const defaultSort = 'mtime-desc';
// A long list draws only a window of its tiles: this many to begin with and at each step, and never more than `mostTiles`.
const tileStep = 200, mostTiles = 600;
const tones = {model: 'model', effect: 'video', image: 'image', blend: 'blend', audio: 'audio', video: 'video', text: 'text'};
export const bytes = size => $live(() => size < 1024 ? `${number(size)} B` :
  size < 1024 ** 2 ? `${storageSize.format(size / 1024)} KB` : `${storageSize.format(size / 1024 ** 2)} MB`);

export function formatRelativeTime(mtime, now = Date.now() / 1000) {
  const elapsed = Math.floor(now - mtime);
  if (elapsed < 60) return $t('just_now');
  if (elapsed < 3600) return $t('min_ago', {p1: Math.floor(elapsed / 60)});
  if (elapsed < 86400) return $t('h_ago', {p1: Math.floor(elapsed / 3600)});
  if (elapsed < 172800) return $t('yesterday');
  if (elapsed < 604800) return $t('d_ago', {p1: Math.floor(elapsed / 86400)});
  return monthDay.format(mtime * 1000);
}

export function makeBrowser({el, button, pressed, api, notify, fileURL, owner, matches, narrowed, onSelect, onChange, onTravel, onParent, onOpen, onAudition, watch, modelContext, preference, statuses}) {
  const grid = $('grid'), scope = $('search-scope'), sort = $('catalog-sort');
  const validSort = value => [...sort.options].some(option => option.value === value);
  let activeSort = preference('asset-hub-file-sort');
  if (!validSort(activeSort)) activeSort = defaultSort;
  sort.value = activeSort;
  const first = new URLSearchParams(location.search), expanded = new Set(), checks = new Map(), index = new Map();
  const folders = new Map();
  const collapsedKey = 'asset-hub-collapsed-file-groups';
  const collapsed = new Set((preference(collapsedKey) ?? '').split(',').filter(Boolean));
  let tree = [], history = [], cursor = -1, current, shown = [], selected = null, selectedGroup, sourceFiles = [], anchor;
  let groups = new Map(), shownFolders = [];
  let listing, renderer, queueRun, cacheEpoch = '', queued = new Map();
  let filterFiles, filterRequest, matchingFolders;
  const failed = new Set();
  // Nodes outlive repaints: an unchanged entry keeps its tile, thumbnail and tree row.
  const cards = new Map(), sections = new Map(), branches = new Map();
  const treeList = el('ul'), emptyNote = el('p', 'empty', $t('no_files_or_folders_to_show'));
  let active = null, activeTile, crumbKey, libraryKey;
  const observer = new IntersectionObserver(entries => {
    for (const {target, isIntersecting} of entries) {
      const job = targets.get(target);
      if (!job) continue;
      if (isIntersecting && !target.closest('[hidden]')) queued.set(target, job); else queued.delete(target);
    }
    schedule();
  }, {root: grid});
  const targets = new WeakMap();
  // Bars before and after the window are as high as the tiles that are not drawn. `near` holds those close to the screen.
  let rowHeight = 0, following = 0, resting = 0;
  const near = new Set();
  const ahead = new IntersectionObserver(entries => {
    for (const {target, isIntersecting} of entries) if (isIntersecting) near.add(target); else near.delete(target);
    follow();
  }, {root: grid, rootMargin: '600px 0px'});
  function follow(rested = false) {
    clearTimeout(resting);
    for (const key of new Set([...near].map(bar => bar.parentNode.dataset.group))) sections.get(key).follow(rested);
  }
  grid.addEventListener('scroll', () => {
    if (near.size) following ||= requestAnimationFrame(() => { following = 0; follow(); });
  }, {passive: true});
  // The first tile on the screen and where it is. None at the very top of a list, where a new file is to show.
  function firstVisible() {
    if (!grid.scrollTop) return null;
    const {top, bottom} = grid.getBoundingClientRect();
    for (const body of grid.querySelectorAll('.file-group-items:not([hidden])')) {
      if (body.getBoundingClientRect().bottom <= top) continue;
      let low = 0, high = body.children.length;
      while (low < high) {
        const middle = (low + high) >> 1;
        if (body.children[middle].getBoundingClientRect().bottom > top) high = middle; else low = middle + 1;
      }
      const tile = body.children[low], at = tile?.getBoundingClientRect().top;
      return at < bottom ? {tile, at, group: body.parentNode.dataset.group, path: tile.dataset.entry} : null;
    }
    return null;
  }
  // Changes the tiles and puts the first visible one back where it was. `change` returns another tile to put there instead.
  function steadily(change) {
    const seen = firstVisible(), scrolled = grid.scrollTop;
    // The browser's own way of doing this must not add to it. It forgets the tile it holds on to only when the list scrolls.
    grid.style.overflowAnchor = 'none';
    const tile = change(seen) ?? seen?.tile;
    const place = tile?.isConnected && seen ? grid.scrollTop + tile.getBoundingClientRect().top - seen.at : scrolled;
    grid.scrollTop = place ? place - 1 : 1;
    grid.scrollTop = place;
    grid.style.overflowAnchor = '';
  }
  // Where the first visible tile is in the new lists. If it is gone: the next one in the old order that is still there,
  // or else the last one before it. `before` and `after` hold the shown entries of each group, in order.
  function survivor(seen, before, after) {
    const old = [];
    let start = 0;
    for (const [group, entries] of before) {
      if (group === seen.group) start = old.length + entries.findIndex(entry => entry.path === seen.path);
      entries.forEach(({path}, index) => old.push({group, path, index}));
    }
    const places = new Map([...after].map(([group, entries]) => [group, new Map(entries.map(({path}, index) => [path, index]))]));
    const found = item => places.get(item.group)?.has(item.path);
    const item = old.slice(start).find(found) ?? old.slice(0, start).findLast(found);
    if (!item) return null;
    const index = places.get(item.group).get(item.path);
    return {...item, index, by: index - item.index};
  }
  function thumbURL(url) { return cacheEpoch && url?.startsWith('/api/thumb?') ? `${url}&cache=${cacheEpoch}` : smaller(url, 320); }
  const dropThumbnail = host => { for (const img of host.querySelectorAll('img')) img.remove(); };
  // The new picture loads underneath the old one, which leaves only once it can be replaced.
  function thumbnail(host, url) {
    const src = thumbURL(url);
    if (host.querySelector('img')?.dataset.src === src) return;
    const img = el('img'); $prop(img, 'alt', ''); img.decoding = 'async'; img.loading = 'lazy';
    img.dataset.src = src;
    img.onload = () => { for (const old of host.querySelectorAll('img')) if (old !== img) old.remove(); };
    img.onerror = () => dropThumbnail(host); img.src = src; host.prepend(img);
  }
  function schedule() {
    if (!queueRun && !active && queued.size && !document.hidden) {
      queueRun = setTimeout(() => { queueRun = null; runThumb(); }, 30);
    }
  }
  async function runThumb() {
    const [target, {file, host}] = queued.entries().next().value ?? [null, {}];
    if (!target || document.hidden) return;
    queued.delete(target); observer.unobserve(target);
    const request = new AbortController(), {signal} = request;
    active = request; activeTile = target;
    try {
      if (file.kind === 'blend') {
        const result = await fetch(thumbURL(file.thumb_url), {signal});
        if (result.status === 200 && target.isConnected) thumbnail(host, file.thumb_url);
        else if (result.status === 204) { failed.add(file.thumb_url); dropThumbnail(host); }
        return;
      }
      let blob;
      if (file.kind === 'audio') blob = await soundThumbnail(file, fileURL(file.path, file.version), signal);
      else {
        renderer ??= import('./thumb-renderer.js').then(module => module.createThumbRenderer(fileURL));
        const engine = await renderer;
        const asset = await modelContext(file, current, signal);
        signal.throwIfAborted();
        blob = await engine.render(file, asset, signal);
      }
      signal.throwIfAborted();
      if (!blob) { failed.add(file.thumb_url); dropThumbnail(host); return; }
      const response = await fetch(file.thumb_url, {method: 'POST', signal,
        headers: {'X-Asset-Hub': '1', 'Content-Type': 'image/png'}, body: blob});
      if (!response.ok) throw new $MessageError($t('could_not_save_the_thumbnail'));
      file.has_thumb = true;
      if (target.isConnected) thumbnail(host, file.thumb_url);
    } catch {
      if (!signal.aborted) { failed.add(file.thumb_url); dropThumbnail(host); }
    } finally { active = activeTile = null; schedule(); }
  }
  function forgetThumb(tile) {
    observer.unobserve(tile); queued.delete(tile); targets.delete(tile);
    if (activeTile === tile) active.abort();
  }
  function haltThumbs() {
    observer.disconnect(); queued.clear(); clearTimeout(queueRun); queueRun = null; active?.abort();
  }
  document.addEventListener('visibilitychange', schedule);
  window.addEventListener('pagehide', event => {
    if (!event.persisted) { haltThumbs(); renderer?.then(engine => engine.dispose(), () => {}); }
  });

  function setTree(items) {
    tree = items; folders.clear();
    // The previous filter index keeps the tree steady until the next one arrives.
    filterRequest = undefined;
    function visit(nodes, legacy = '', parent = null) {
      for (const node of nodes) {
        const label = node.library === 'art_docs' && !legacy ? 'ArtDocs' : typeof node.name === 'string' ? node.name : node.path.split('/').at(-1);
        node.legacy = legacy ? `${legacy}/${label}` : label;
        node.parent = parent;
        folders.set(node.path, node); visit(node.children, node.legacy, node.path);
      }
    }
    visit(tree);
    for (const root of tree) if (cursor < 0) expanded.add(root.path);
    const key = JSON.stringify(tree.map(({name, path}) => [name, path]));
    if (key === libraryKey) return;
    libraryKey = key;
    const menu = $('library-menu');
    menu.replaceChildren(button($t('all'), () => { menu.hidePopover(); openFolder(''); }),
      ...tree.map(({name, path}) => button(catalogLabel(name), () => {
      menu.hidePopover(); openFolder(path);
    })));
  }
  function treeBranch(path) {
    let branch = branches.get(path);
    if (branch) return branch;
    const item = el('li'), row = el('div', 'tree-row'), list = el('ul'), indent = el('span', 'tree-indent');
    const toggle = button('', () => {
      if (!expanded.delete(path)) expanded.add(path);
      paintTree();
    }, 'tree-toggle');
    toggle.dataset.path = path;
    const go = button('', () => openFolder(path), 'tree-choice');
    go.dataset.path = path; $prop(go, 'title', path);
    const name = el('span', 'tree-name'), count = el('small', 'tree-count');
    go.append(el('span', 'folder-mini'), name, count);
    branch = {item, row, list, indent, toggle, go, name, count};
    branches.set(path, branch);
    return branch;
  }
  function paintTree(reveal = false) {
    let activeFolder;
    const kept = new Set();
    function group(list, nodes) {
      const items = [];
      for (const node of nodes) {
        if (matchingFolders && !matchingFolders.has(node.path)) continue;
        const branch = treeBranch(node.path), {toggle, go} = branch, open = expanded.has(node.path);
        const hasChildren = matchingFolders ? node.children.some(child => matchingFolders.has(child.path)) : node.children.length;
        if (hasChildren && toggle.dataset.open !== String(open)) {
          toggle.dataset.open = open;
          setIconButton(toggle, open ? 'chevron' : 'forward',
            $t('subfolders_of', {p1: catalogLabel(node.name), p2: open ? $t('collapse') : $t('expand')}));
          toggle.setAttribute('aria-expanded', String(open));
        }
        syncChildren(branch.row, [hasChildren ? toggle : branch.indent, go]);
        setText(branch.name, catalogLabel(node.name)); setText(branch.count, number(node.file_count));
        const active = node.path === current?.path && !current.recent;
        pressed(go, active);
        if (active) activeFolder = go;
        const nested = open && hasChildren;
        if (nested) group(branch.list, node.children);
        syncChildren(branch.item, nested ? [branch.row, branch.list] : [branch.row]);
        kept.add(node.path); items.push(branch.item);
      }
      syncChildren(list, items);
    }
    group(treeList, tree);
    for (const path of branches.keys()) if (!kept.has(path)) branches.delete(path);
    syncChildren($('categories'), [treeList]);
    if (reveal) activeFolder?.scrollIntoView({block: 'nearest'});
  }
  function paintNav() {
    const nav = $('breadcrumb'), label = current.recent ? $t('recently_modified') : $t('all');
    const crumbs = current.breadcrumbs.length ? current.breadcrumbs.map(crumb => ({...crumb, name: catalogLabel(crumb.name)})) :
      [{path: '', name: label}];
    const name = crumbs.at(-1).name;
    const key = JSON.stringify([current.recent, crumbs.map(crumb => [crumb.path, String(crumb.name)])]);
    if (key !== crumbKey) {
      crumbKey = key;
      nav.replaceChildren();
      for (const [i, crumb] of crumbs.entries()) {
        if (i) nav.append(el('span', '', '/'));
        const go = button(crumb.name, () => current.recent ? refresh() : openFolder(crumb.path));
        if (i === crumbs.length - 1) go.setAttribute('aria-current', 'location');
        nav.append(go);
      }
    }
    setText($('folder-pill'), joined(crumbs.map(crumb => crumb.name), ' / '));
    $('folder-pill').disabled = current.parent === null;
    setText($('asset-count'), $t('loaded_files', {p1: tree.reduce((n, item) => n + item.file_count, 0)}));
    $prop($('search'), 'placeholder', current.recent ? $t('search_recently_modified_files') : current.searchScope === 'all' ?
      $t('search_all_files') : $t('search_in', {p1: current.path ? name : $t('current_folder')}));
    setText(scope.options[0], current.path ? $t('current_folder_2', {p1: name}) : $t('current_folder'));
    scope.disabled = current.recent;
    sort.disabled = current.recent;
    sort.value = current.recent ? defaultSort : activeSort;
    pressed($('all-files'), current.searchScope === 'all' && !current.recent);
    pressed($('recent-files'), current.recent);
    for (const control of document.querySelectorAll('[data-nav]')) {
      control.disabled = {back: cursor < 1, forward: cursor >= history.length - 1, up: current.parent === null}[control.dataset.nav];
    }
  }
  function select(file, folder = null, scroll = false) {
    selected = folder?.path ?? file?.path ?? null;
    selectedGroup = folder ? 'folder' : file && fileGroup(file);
    address(file && !folder && file.path !== current.hero?.path ? file.path : null);
    if (scroll) sections.get(selectedGroup)?.reveal(selected);
    paintSelection();
    if (scroll) grid.querySelector(`[data-entry="${CSS.escape(selected)}"]`)?.scrollIntoView({block: 'nearest'});
    return onSelect(file, folder, current);
  }
  function address(file) {
    const query = new URLSearchParams();
    if (current.recent) query.set('view', 'recent');
    else if (current.path) query.set('folder', current.path);
    if (file) query.set('file', file);
    window.history.replaceState(window.history.state, '', location.pathname + (query.size ? `?${query}` : ''));
  }
  const folderURL = (path, recursive) => '/api/folder?' + new URLSearchParams({path, recursive: Number(recursive)});
  // Throws when it could not be read, and leaves what is on show.
  async function read(path, {move, preferred, preserve = false, choose = true, recent = false, searchScope = scope.value} = {}) {
    listing?.abort(); const request = listing = new AbortController(), {signal} = request;
    try {
      const props = {signal};
      const local = recent ? {
        path: '', parent: null, breadcrumbs: [], folders: [], ...await api('/api/recent', props),
      } : await api(folderURL(path, searchScope === 'recursive' || searchScope === 'all' && !path), props);
      const data = !recent && searchScope === 'all' && path ? await api(folderURL('', true), props) : local;
      if (signal.aborted) return;
      const same = row => row && row.path === local.path && row.recent === recent && row.searchScope === searchScope;
      if (move !== undefined) cursor = move;
      else if (!same(history[cursor])) {
        history = history.slice(0, cursor + 1); history.push({path: local.path, recent, searchScope}); cursor++;
      }
      const moved = !same(current);
      if (moved) { restart(); checks.clear(); anchor = null; }
      scope.value = searchScope;
      current = {...local, recent, searchScope}; sourceFiles = data.files;
      index.clear();
      for (const file of sourceFiles) {
        index.set(file.path, file);
        if (checks.has(file.path)) checks.set(file.path, file);
      }
      if (local.hero && !index.has(local.hero.path)) index.set(local.hero.path, local.hero);
      for (const crumb of local.breadcrumbs) expanded.add(crumb.path);
      paintNav(); paint(moved, choose);
      if (moved) onTravel();
      if (choose) await chooseEntry({moved, preferred, preserve});
    } catch (error) {
      if (signal.aborted) return;
      // The hub says that the folder is gone. Without an answer it may well be there.
      if (path && error.status < 500 && (!current || !folders.has(path))) return read('');
      throw error;
    } finally { if (listing === request) listing = null; }
  }
  const navigate = (path, options) => read(path, options).catch(error => notify(errorText(error), true));
  async function chooseEntry({moved = false, preferred, preserve = false} = {}) {
    // On a phone a file loads when it is opened, not with its folder.
    if (phone.matches && !preferred) { if (moved) address(); return; }
    // A selection that is still listed stays mounted; its own changes are the caller's to apply.
    const listed = entry => entry.path === selected;
    if (preserve && !preferred && selected &&
        (shownFolders.some(listed) || shown.some(listed) || current.hero?.path === selected)) return;
    const pathToSelect = preferred || (preserve ? selected : null);
    const folder = shownFolders.find(f => f.path === pathToSelect);
    const requested = index.get(pathToSelect);
    const hero = !current.recent && current.searchScope === 'current' && !narrowed() && !$('search').value.trim() &&
      current.hero && !collapsed.has(fileGroup(current.hero)) ? current.hero : null;
    const file = folder ? folder.hero : shown.includes(requested) ? requested : hero ?? shown[0];
    if (file || folder || selected || !preserve) await select(file, folder, Boolean(preferred));
  }
  // Another list starts at its top, with few tiles.
  function restart() {
    grid.scrollTop = 0;
    for (const group of sections.values()) group.restart();
  }
  function relist() { restart(); paint(); }
  // The whole library in one list. Once that is read, only what is taken from it changes.
  function showAll() {
    scope.value = 'all';
    if (listing || !current || current.path || current.recent || current.searchScope !== 'all') return navigate('');
    restart(); paint(false, true);
    return chooseEntry();
  }
  function markTile(tile) {
    const path = tile.dataset.entry, checked = checks.has(path);
    pressed(tile.querySelector('.tile-open'), path === selected || checked);
    const checkbox = tile.querySelector('.batch-checkbox'); if (checkbox) checkbox.checked = checked;
  }
  function paintSelection(root = grid) {
    for (const tile of root.querySelectorAll('[data-entry]')) markTile(tile);
    updateSelectionCount();
  }
  function updateSelectionCount() {
    const count = checks.size || Number(Boolean(selected));
    setText($('file-count'), $t('folders_files_selected', {p1: shownFolders.length, p2: shown.length, p3: count}));
    onChange();
  }
  function putCheck(file, event, explicit) {
    if (event.shiftKey && anchor) {
      const start = shown.findIndex(f => f.path === anchor), end = shown.indexOf(file);
      if (start !== -1) for (let i = Math.min(start, end); i <= Math.max(start, end); i++) checks.set(shown[i].path, shown[i]);
      else checks.set(file.path, file);
    } else {
      const on = explicit ?? !checks.has(file.path);
      if (on) checks.set(file.path, file); else checks.delete(file.path);
      anchor = file.path;
    }
    paintSelection();
  }
  // A name in two parts, so a narrow card shortens the middle: files of one set differ at the end.
  function nameLabel(name) {
    if (typeof name !== 'string') return el('strong', '', catalogLabel(name));
    const letters = [...name], stem = name.includes('.') ? letters.lastIndexOf('.') : letters.length - 1;
    let cut = letters.length, room = 12;
    while (cut && (room -= letters[cut - 1] > '\u2e80' ? 2 : 1) >= 0) cut--;
    if (cut) cut = letters.findIndex((letter, i) => i >= cut - 1 && i < stem && ' _-'.includes(letter)) + 1 || cut;
    const node = el('strong');
    node.append(el('span', '', letters.slice(0, cut).join('')), el('span', '', letters.slice(cut).join('')));
    return node;
  }
  // One tile per entry. Handlers read `file`, which every repaint moves forward.
  function createCard(file, folder) {
    const path = file.path, entry = el('article', 'file-tile'); entry.dataset.entry = path;
    if (folder) entry.dataset.folder = '';
    const open = button('', event => {
      if (folder) { if (touch.matches) openFolder(path); else select(file.hero, file); return; }
      if (touch.matches && checks.size) { putCheck(file, event); return; }
      if (event.ctrlKey || event.metaKey || event.shiftKey) putCheck(file, event);
      else if (checks.size) checks.clear();
      if (!event.shiftKey) anchor = path;
      if (event.ctrlKey || event.metaKey || event.shiftKey) select(file); else onOpen(file, () => select(file));
    }, 'tile-open');
    if (folder) {
      open.ondblclick = () => openFolder(path);
      open.onkeydown = event => { if (event.key === 'Enter') { event.preventDefault(); openFolder(path); } };
    }
    $prop(open, 'title', path);
    const media = el('span', 'tile-media'), glyph = el('i', folder ? 'folder-glyph' : 'type-glyph');
    const badge = folder ? null : el('span', 'file-badge');
    media.append(glyph); if (badge) media.append(badge);
    const info = el('span', 'tile-lines'), meta = el('span', 'tile-meta'), amount = el('small');
    meta.append(amount); info.append(nameLabel(file.name), meta);
    open.append(media, info); entry.append(open);
    if (folder) {
      entry.append(setIconButton(button('', () => openFolder(path), 'tile-enter'), 'folderOpen', $t('open_folder_2', {p1: catalogLabel(file.name)})));
    } else {
      const check = el('input', 'batch-checkbox'); check.type = 'checkbox'; $attr(check, 'aria-label', $t('select_for_batch_actions', {p1: file.name}));
      check.onclick = event => putCheck(file, event, check.checked); entry.append(check);
    }
    const listen = !folder && file.kind === 'audio' ? button('', () => onAudition(file), 'tile-play') : null;
    function sound(playing, fraction = 0) {
      if (entry.hasAttribute('data-sounding') !== playing || !listen.firstChild) {
        entry.toggleAttribute('data-sounding', playing);
        setIconButton(listen, playing ? 'pause' : 'play', playing ? $t('sound_pause_card', {p1: file.name}) : $t('sound_play_card', {p1: file.name}));
      }
      entry.style.setProperty('--sounding', String(fraction));
    }
    if (listen) { sound(false); entry.append(listen); }
    const menu = setIconButton(button('', null, 'tile-menu'), 'more', $t('actions_for', {p1: file.name}));
    entry.append(menu);
    const context = {};
    watch(open, context, menu);
    let newest, modified, review, reviewKey = '[null,null]', parent;
    function update(next, {latest, showParent, now}) {
      file = next;
      Object.assign(context, folder ? {folder: file} : {id: file.asset_id, file});
      media.dataset.kind = folder ? 'folder' : tones[file.kind] ?? 'other';
      if (!folder) {
        setText(glyph, kindGlyphs[file.kind] ?? '□');
        setText(badge, file.ext.slice(1).toUpperCase() || $t('file'));
      }
      if (latest === file && !newest) { newest = el('span', 'latest-badge', $t('newest')); media.append(newest); }
      else if (latest !== file && newest) { newest.remove(); newest = null; }
      const thumbFile = folder ? file.hero : file;
      const url = folder ? (file.hero?.has_thumb ? file.hero.thumb_url : file.preview_url) : file.has_thumb ? file.thumb_url : null;
      // Drawing one needs the whole model or sound, which is too much for a phone's line; the PC draws them.
      const drawable = thumbFile?.kind === 'blend' || !afar;
      const missing = thumbFile?.thumb_url && !thumbFile.has_thumb && drawable && !failed.has(thumbFile.thumb_url) ? thumbFile : null;
      if (url) thumbnail(media, url);
      // A changed model keeps its old picture until the new one is rendered.
      else if (!missing) dropThumbnail(media);
      if (missing) {
        const rendering = activeTile === entry && targets.get(entry).file.thumb_url === missing.thumb_url;
        if (activeTile === entry && !rendering) active.abort();
        targets.set(entry, {file: missing, host: media});
        // Observing afresh queues this version of the file, not the one queued before.
        if (!rendering) { observer.unobserve(entry); queued.delete(entry); observer.observe(entry); }
      } else if (targets.has(entry)) forgetThumb(entry);
      setText(amount, folder ? $t('display_count_2', {p1: file.file_count}) : bytes(file.size));
      if (folder || grid.dataset.view === 'list' || current.recent) {
        if (!modified) { modified = el('time'); meta.append(modified); }
        const date = new Date(file.mtime * 1000), stamp = date.toISOString();
        setText(modified, formatRelativeTime(file.mtime, now));
        if (modified.dateTime !== stamp) { modified.dateTime = stamp; $prop(modified, 'title', fullTime.format(date)); }
      } else if (modified) { modified.remove(); modified = null; }
      const status = folder && !file.round_state && file.review_status !== 'unreviewed' ? file.review_status : null;
      const nextReview = JSON.stringify([file.round_state ?? null, status]);
      if (nextReview !== reviewKey) {
        reviewKey = nextReview; review?.remove(); review = null;
        if (file.round_state) review = roundBadge(el, file.round_state, {compact: true});
        else if (status) {
          review = el('small', 'tile-review', statuses[status]);
          const dot = el('i', 'status-dot'); dot.dataset.status = status; review.prepend(dot);
        }
        if (review) info.append(review);
      }
      if (!folder && showParent) {
        if (!parent) { parent = button('', () => onParent(file.asset_folder), 'tile-parent'); entry.insertBefore(parent, menu); }
        const label = catalogLabel(file.parent_label);
        if (parent.textContent !== String(label)) {
          const action = $t('parent_asset_open_folder', {p1: label});
          setText(parent, label); $prop(parent, 'title', action); $attr(parent, 'aria-label', action);
        }
      } else if (parent) { parent.remove(); parent = null; }
    }
    return {entry, update, sound, pick: () => folder ? select(file.hero, file) : select(file)};
  }
  const cardKey = (file, folder) => `${folder ? 'd' : 'f'}:${file.path}`;
  function card(file, options) {
    const folder = Boolean(options.folder), key = cardKey(file, folder);
    let tile = cards.get(key);
    if (!tile) { cards.set(key, tile = createCard(file, folder)); markTile(tile.entry); }
    tile.update(file, options);
    return tile.entry;
  }
  // Tiles that left the window are not kept.
  function dropLoose() {
    for (const [key, {entry}] of cards) if (!entry.isConnected) { forgetThumb(entry); cards.delete(key); }
  }
  function updateShown() {
    shown = [];
    for (const [key, files] of groups) {
      if (!collapsed.has(key)) for (const file of files) shown.push(file);
    }
    if (checks.size || anchor) {
      const paths = new Set(shown.map(file => file.path));
      for (const path of checks.keys()) if (!paths.has(path)) checks.delete(path);
      if (!paths.has(anchor)) anchor = null;
    }
  }
  function createSection(key, name) {
    const section = el('section', 'file-section');
    section.dataset.group = key;
    const heading = el('h3', 'file-group'), body = el('div', 'file-group-items'), amount = el('small'), before = el('div'), after = el('div');
    body.id = `file-group-items-${key}`;
    // Drawn are the entries from `from` up to `to`, whole rows of them.
    let entries = [], options, from = 0, to = 0;
    function expose() {
      const open = !collapsed.has(key);
      control.setAttribute('aria-expanded', open);
      if (!open && body.contains(document.activeElement)) control.focus();
      body.hidden = !open;
    }
    const fill = () => syncChildren(body, entries.slice(from, to).map(file => card(file, options)));
    const columns = () => getComputedStyle(body).gridTemplateColumns.split(' ').length;
    const gap = () => parseFloat(getComputedStyle(body).rowGap) || 0;
    // The window with `count` tiles that begins at `start`, as near to that as whole rows and the ends of the list allow.
    function place(start, count) {
      const across = columns(), most = Math.floor(mostTiles / across) * across;
      count = Math.min(count, most);
      from = Math.max(0, Math.floor(Math.min(start, entries.length - count) / across) * across);
      to = Math.min(entries.length, from + count);
      // Starting on a whole row may leave out the last ones.
      if (to < entries.length && start >= entries.length - count) to = Math.min(entries.length, from + most);
    }
    function measure() {
      if (to > from && body.offsetHeight) rowHeight = (body.offsetHeight + gap()) / Math.ceil((to - from) / columns());
    }
    function bars() {
      const across = columns(), rows = count => Math.ceil(count / across);
      for (const [bar, count] of [[before, rows(from)], [after, rows(entries.length) - rows(to)]]) {
        ahead.unobserve(bar); near.delete(bar);
        bar.hidden = body.hidden || !count;
        if (bar.hidden) continue;
        bar.style.height = `${Math.max(1, count * rowHeight - gap())}px`;
        // Observing afresh reports again, also when the bar is still close.
        ahead.observe(bar);
      }
    }
    // A window somewhere else in the list. The bars keep the measure, so what the screen was aimed at comes to it.
    function jump(start) { steadily(() => { place(start, 2 * tileStep); fill(); bars(); dropLoose(); }); }
    const control = button('', () => {
      if (!collapsed.delete(key)) collapsed.add(key);
      preference(collapsedKey, [...collapsed].join(','));
      steadily(() => {
        expose();
        if (body.hidden) from = to = 0; else place(0, tileStep);
        fill(); measure(); bars(); dropLoose();
      });
      if (key === 'folder') shownFolders = body.hidden ? [] : entries;
      else updateShown();
      if (!body.hidden) paintSelection(body);
      else if (selectedGroup === key) select();
      else updateSelectionCount();
    }, 'file-group-toggle');
    control.setAttribute('aria-controls', body.id);
    const chevron = el('span', 'file-group-chevron');
    chevron.setAttribute('aria-hidden', 'true');
    control.append(chevron, el('span', '', name), amount);
    heading.append(control);
    section.append(heading, before, body, after);
    return {
      section,
      shown: () => body.hidden ? [] : entries,
      // Draws the window again, with at least `room` tiles, and returns how many there are. `held` is the tile that keeps
      // its place on the screen when it is one of these: its place in the list, and by how much that moved.
      render(next, nextOptions, room, held) {
        entries = next; options = nextOptions;
        setText(amount, $t('display_count_2', {p1: entries.length}));
        expose();
        const count = Math.max(to - from, room);
        if (body.hidden) from = to = 0;
        else {
          place(from + (held?.by ?? 0), count);
          if (held && (held.index < from || held.index >= to)) place(held.index - (count >> 1), Math.max(count, tileStep));
        }
        fill();
        return to - from;
      },
      restart() { entries = []; from = to = 0; },
      settle() { measure(); bars(); },
      // A bar is close: move the window towards the middle of the screen, a step at a time while they touch. A place far
      // from it gets a window of its own once the scrolling rests, so nothing in between is drawn.
      follow(rested) {
        const across = columns(), view = grid.getBoundingClientRect(), middle = view.top + view.height / 2;
        // Which entry the middle of the screen is at, drawn or not.
        let centre = entries.length;
        for (const [part, first, last] of [[before, 0, from], [body, from, to], [after, to, entries.length]]) {
          const {top, height} = part.getBoundingClientRect();
          if (!height || middle >= top + height) continue;
          centre = first + Math.floor(Math.max(0, middle - top) / height * (last - first));
          break;
        }
        if (centre < from - across || centre > to + across) {
          if (rested) jump(centre - tileStep); else resting = setTimeout(follow, 80, true);
          return;
        }
        const most = Math.floor(mostTiles / across) * across;
        const best = Math.max(0, Math.min(Math.ceil((entries.length - most) / across), Math.floor((centre - most / 2) / across)) * across);
        const step = Math.ceil(tileStep / across) * across;
        // A screen that shows more than the window holds has both bars close at once: the window rests in the middle.
        if (near.has(before) && near.has(after) && Math.abs(best - from) < step / 2 && to - from > most - across && best > 0 && best + most < entries.length) return;
        let start = from, end = to;
        if (near.has(after)) {
          end = Math.max(end, Math.min(entries.length, end + step, best + most));
          start = Math.max(start, Math.ceil((end - most) / across) * across);
        } else if (near.has(before)) {
          start = Math.min(start, Math.max(0, Math.floor((start - step) / across) * across, best));
          end = Math.min(end, start + most);
        }
        if (start === from && end === to) return;
        steadily(() => { from = start; to = end; fill(); measure(); bars(); dropLoose(); });
      },
      reveal(path) {
        const at = body.hidden ? -1 : entries.findIndex(entry => entry.path === path);
        if (at >= 0 && (at < from || at >= to)) jump(at - tileStep);
      },
    };
  }
  function paint(reveal = false, choosing = false) {
    if (!current) return;
    const terms = $('search').value.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
    const flatScope = current.recent || current.searchScope !== 'current';
    const showParent = flatScope || terms.length > 0;
    const filtering = narrowed() || terms.length > 0;
    const [key, dir] = (current.recent ? defaultSort : activeSort).split('-');
    const compare = (a, b) => order.compare(catalogLabel(a.name), catalogLabel(b.name)) || order.compare(a.path, b.path);
    const sortRows = (a, b) => {
      const result = key === 'size' || key === 'mtime' ? a[key] - b[key] : key === 'status' ?
        statusOrder.indexOf(a.review_status) - statusOrder.indexOf(b.review_status) : compare(a, b);
      return (dir === 'desc' ? -result : result) || compare(a, b);
    };
    groups = new Map([...fileGroups.keys()].map(key => [key, []]));
    let count = 0;
    for (const file of sourceFiles) {
      if (!matches(file, owner(file.asset_id), terms)) continue;
      groups.get(fileGroup(file)).push(file);
      count++;
    }
    let latest;
    if (count > 1 && current.path && !showParent && grid.dataset.view === 'grid') {
      const models = groups.get('model');
      for (const files of models.length ? [models] : groups.values()) {
        for (const file of files) {
          if (!latest || file.mtime > latest.mtime || file.mtime === latest.mtime && compare(file, latest) < 0) latest = file;
        }
      }
    }
    for (const files of groups.values()) files.sort(sortRows);
    updateShown();
    matchingFolders = undefined;
    if (filtering) {
      if (!filterRequest) {
        const request = filterRequest = api('/api/folder-filter-index');
        request.then(files => {
          if (filterRequest !== request) return;
          filterFiles = files; paint();
        }, error => {
          if (filterRequest !== request) return;
          filterRequest = undefined; notify(errorText(error), true);
        });
      }
      if (filterFiles) {
        matchingFolders = new Set();
        for (const file of filterFiles) {
          if (!matchingFolders.has(file.folder) && matches(file, owner(file.asset_id), terms)) {
            for (let path = file.folder; path != null && !matchingFolders.has(path); path = folders.get(path)?.parent) {
              matchingFolders.add(path);
            }
          }
        }
      }
    }
    paintTree(reveal === true);
    const matching = current.recent || flatScope && !matchingFolders ? [] :
      current.folders.filter(folder => !matchingFolders || matchingFolders.has(folder.path)).sort(sortRows);
    shownFolders = collapsed.has('folder') ? [] : matching;
    const now = Date.now() / 1000;
    let room = tileStep;
    steadily(seen => {
      const before = seen && [...grid.children].map(({dataset: {group}}) => [group, sections.get(group).shown()]);
      const held = seen && survivor(seen, before, new Map([['folder', shownFolders],
        ...[...groups].filter(([key]) => !collapsed.has(key))]));
      const blocks = [];
      function block(key, name, entries, options) {
        let group = sections.get(key);
        if (!entries.length) { group?.restart(); return; }
        if (!group) sections.set(key, group = createSection(key, name));
        room -= group.render(entries, options, room, held?.group === key ? held : null);
        blocks.push(group);
      }
      block('folder', $t('folder'), matching, {folder: true, now});
      for (const [key, files] of groups) block(key, fileGroups.get(key), files, {showParent, latest, now});
      // Touch cards are one height, so they all leave a line for reviews as soon as one of them needs it.
      grid.toggleAttribute('data-reviews', matching.some(folder => folder.round_state || folder.review_status !== 'unreviewed') ||
        [...groups.values()].flat().some(file => file.round_state));
      syncChildren(grid, blocks.length ? blocks.map(group => group.section) : [emptyNote]);
      dropLoose();
      for (const group of blocks) group.settle();
      return held && cards.get(cardKey(held, held.group === 'folder')).entry;
    });
    if (!choosing && selected && (collapsed.has(selectedGroup) || filtering &&
        !(selectedGroup === 'folder' ? shownFolders : shown).some(entry => entry.path === selected))) select();
    else paintSelection();
  }
  // Arrow keys move the selection across the tiles as they are laid out, group by group.
  grid.addEventListener('keydown', event => {
    if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || !event.target.matches('.tile-open')) return;
    const side = {ArrowLeft: -1, ArrowRight: 1}[event.key], row = {ArrowUp: -1, ArrowDown: 1}[event.key];
    if (!side && !row) return;
    event.preventDefault();
    const tiles = [...grid.querySelectorAll('.file-group-items:not([hidden]) .tile-open')], from = tiles.indexOf(event.target);
    let next = tiles[from + (side ?? row)];
    if (row && next) {
      const here = event.target.getBoundingClientRect(), centre = here.left + here.width / 2;
      let top = null, best = Infinity;
      for (let i = from + row; tiles[i]; i += row) {
        const rect = tiles[i].getBoundingClientRect();
        if (Math.abs(rect.top - here.top) < 2) continue;
        top ??= rect.top;
        if (Math.abs(rect.top - top) > 2) break;
        const distance = Math.abs(rect.left + rect.width / 2 - centre);
        if (distance < best) { best = distance; next = tiles[i]; }
      }
      if (top === null) return;
    }
    if (!next) return;
    const tile = next.parentNode, folder = Object.hasOwn(tile.dataset, 'folder');
    next.focus(); cards.get(cardKey({path: tile.dataset.entry}, folder)).pick();
  });
  function step(delta) {
    const files = groups.get(selectedGroup) ?? [], next = files[files.findIndex(file => file.path === selected) + delta];
    if (selected && next) select(next, null, true);
  }
  let soundingCard = null;
  function sounding(path, playing, fraction) {
    const tile = path && cards.get(cardKey({path}, false));
    if (soundingCard && (soundingCard === tile) !== playing) { soundingCard.sound(false); soundingCard = null; }
    if (playing && tile) { soundingCard = tile; tile.sound(true, fraction); }
  }
  const openFolder = path => navigate(path, {searchScope: 'current'});
  const again = (load, options) => current ? load(current.path, {recent: current.recent, searchScope: current.searchScope, ...options}) : Promise.resolve();
  const refresh = options => again(navigate, options);
  const travel = place => navigate(place.path, {...place, choose: false});
  function nav(which) {
    if (!current) return;
    if (which === 'up') { if (current.parent !== null) return openFolder(current.parent); return; }
    const move = cursor + (which === 'back' ? -1 : 1);
    if (history[move]) return navigate(history[move].path, {...history[move], move});
  }
  for (const control of document.querySelectorAll('[data-nav]')) control.onclick = () => nav(control.dataset.nav);
  $('folder-pill').onclick = () => nav('up');
  $('all-files').onclick = () => navigate('', {searchScope: current?.searchScope === 'all' && !current.recent ? 'current' : 'all'});
  $('recent-files').onclick = () => navigate('', {recent: true, searchScope: 'current'});
  scope.onchange = () => current && navigate(current.path, {preserve: true, choose: false});
  $('search').oninput = paint;
  function setSort(value) {
    activeSort = validSort(value) ? value : defaultSort;
    sort.value = current?.recent ? defaultSort : activeSort;
  }
  sort.onchange = () => { setSort(sort.value); preference('asset-hub-file-sort', activeSort); paint(); };
  const density = $('card-size'); density.value = preference('asset-hub-file-size') || 104;
  function size() {
    grid.style.setProperty('--tile', `${density.value}px`); $text($('card-size-value'), `${density.value}px`);
    preference('asset-hub-file-size', density.value);
  }
  density.oninput = size; size();
  $('size-down').onclick = () => { density.stepDown(); size(); };
  $('size-up').onclick = () => { density.stepUp(); size(); };
  function view(value) {
    grid.dataset.view = value; $('card-sizes').hidden = value === 'list';
    for (const control of $('view-modes').children) pressed(control, control.dataset.view === value);
    preference('asset-hub-file-view', value); paint();
  }
  view(preference('asset-hub-file-view') === 'list' ? 'list' : 'grid');
  $('view-modes').onclick = event => { if (event.target.dataset.view) view(event.target.dataset.view); };
  return {
    setTree, navigate, openFolder, paint, relist, showAll, select, step, sounding, nav, travel, setSort, sort: () => activeSort,
    // Both leave a failure to the caller.
    reread: options => again(read, options),
    openInitial: () => read(first.get('folder') ?? '', {recent: first.get('view') === 'recent', preferred: first.get('file')}),
    current: () => current, visible: () => shown, hasChecked: () => checks.size > 0,
    file: path => index.get(path), folder: path => current?.folders.find(folder => folder.path === path),
    checked: () => [...checks.values()],
    toggleView: () => view(grid.dataset.view === 'grid' ? 'list' : 'grid'),
    selectAll() { for (const file of shown) checks.set(file.path, file); paintSelection(); },
    clearSelection() { checks.clear(); anchor = null; paintSelection(); },
    legacyPath: value => {
      const artPath = value === 'Tripo' || value.startsWith('Tripo/') ? value.replace(/^Tripo/, 'SourceArt/_Tripo/Inbox') : `SourceArt/${value}`;
      const legacy = value.startsWith('Other/') ? `SourceArt/${value.slice(6)}` : artPath;
      return folders.has(value) ? value : [...folders.values()].find(folder => folder.legacy === value || folder.legacy === legacy)?.path ?? '';
    },
    async clearThumbs() {
      haltThumbs(); failed.clear(); cacheEpoch = Date.now().toString(36);
      const result = await api('/api/thumb-cache', {method: 'DELETE', headers: {'X-Asset-Hub': '1'}});
      await refresh({choose: false}); return result.removed;
    },
  };
}
