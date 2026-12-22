import {t as $t, text as $text, prop as $prop, attr as $attr, live as $live, dateFormat as $dateFormat,
  nameOrder as $nameOrder, MessageError as $MessageError, catalogLabel, joined, number, numberFormat, errorText} from './i18n.js';
import {setIconButton} from './actions-menu.js';
import {roundBadge} from './review-round.js';

const $ = id => document.getElementById(id);
const order = $nameOrder({numeric: true, sensitivity: 'base'});
const statusOrder = ['changes', 'hold', 'unreviewed', 'approved'];
const fullTime = $dateFormat({dateStyle: 'long', timeStyle: 'medium'});
const monthDay = $dateFormat({month: 'short', day: 'numeric'});
const storageSize = numberFormat({minimumFractionDigits: 1, maximumFractionDigits: 1});
const fileGroups = new Map([
  ['model', $t('file_group_3d')], ['image', $t('renders_images')], ['text', $t('documents')],
  ['audio', $t('audio')], ['other', $t('file_group_other')],
]);
function fileGroup(file) {
  return file.kind === 'blend' ? 'model' : fileGroups.has(file.kind) ? file.kind : 'other';
}
const defaultSort = 'mtime-desc';
const tones = {model: 'model', image: 'image', blend: 'blend', audio: 'audio', video: 'video', text: 'text'};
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

export function makeBrowser({el, button, pressed, api, notify, fileURL, owner, matches, narrowed, onSelect, onChange, onParent, watch, modelContext, preference, statuses}) {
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
  let active = null;
  const observer = new IntersectionObserver(entries => {
    for (const {target, isIntersecting} of entries) {
      const job = targets.get(target);
      if (!job) continue;
      if (isIntersecting && !target.closest('[hidden]')) queued.set(target, job); else queued.delete(target);
    }
    schedule();
  }, {root: grid});
  const targets = new WeakMap();
  function thumbURL(url) { return cacheEpoch && url?.startsWith('/api/thumb?') ? `${url}&cache=${cacheEpoch}` : url; }
  function thumbnail(host, url) {
    const img = el('img'); $prop(img, 'alt', ''); img.decoding = 'async'; img.loading = 'lazy';
    const old = host.querySelector('img');
    img.onload = () => old?.remove();
    img.onerror = () => img.remove(); img.src = thumbURL(url); host.prepend(img);
  }
  function schedule() {
    if (!queueRun && !active && queued.size && !document.hidden) {
      queueRun = setTimeout(() => { queueRun = null; runThumb(); }, 30);
    }
  }
  async function runThumb() {
    const [target, {file, host}] = queued.entries().next().value ?? [];
    if (!target || document.hidden) return;
    queued.delete(target); observer.unobserve(target);
    const request = new AbortController(), {signal} = request;
    active = request;
    try {
      if (file.kind === 'blend') {
        const result = await fetch(thumbURL(file.thumb_url), {signal});
        if (result.status === 200 && target.isConnected) thumbnail(host, file.thumb_url);
        else if (result.status === 204) failed.add(file.thumb_url);
        return;
      }
      renderer ??= import('./thumb-renderer.js').then(module => module.createThumbRenderer(fileURL));
      const engine = await renderer;
      const asset = await modelContext(file, current, signal);
      signal.throwIfAborted();
      const blob = await engine.render(file, asset, signal);
      signal.throwIfAborted();
      if (!blob) { failed.add(file.thumb_url); return; }
      const response = await fetch(file.thumb_url, {method: 'POST', signal,
        headers: {'X-Asset-Hub': '1', 'Content-Type': 'image/png'}, body: blob});
      if (!response.ok) throw new $MessageError($t('could_not_save_the_thumbnail'));
      file.has_thumb = true;
      if (target.isConnected) thumbnail(host, file.thumb_url);
    } catch {
      if (!signal.aborted) failed.add(file.thumb_url);
    } finally { active = null; schedule(); }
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
    filterFiles = filterRequest = matchingFolders = undefined;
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
    const menu = $('library-menu');
    menu.replaceChildren(button($t('all'), () => { menu.hidePopover(); openFolder(''); }),
      ...tree.map(({name, path}) => button(catalogLabel(name), () => {
      menu.hidePopover(); openFolder(path);
    })));
  }
  function paintTree(reveal = false) {
    const frame = $('categories'), focus = frame.contains(document.activeElement) ? document.activeElement : null;
    let restore, activeFolder;
    function group(nodes) {
      const list = el('ul');
      for (const node of nodes) {
        if (matchingFolders && !matchingFolders.has(node.path)) continue;
        const item = el('li'), row = el('div', 'tree-row'), open = expanded.has(node.path);
        const hasChildren = matchingFolders ? node.children.some(child => matchingFolders.has(child.path)) : node.children.length;
        if (hasChildren) {
          const toggle = setIconButton(button('', () => {
            if (open) expanded.delete(node.path); else expanded.add(node.path);
            paintTree();
          }, 'tree-toggle'), open ? 'chevron' : 'forward', $t('subfolders_of', {p1: catalogLabel(node.name), p2: open ? $t('collapse') : $t('expand')}));
          toggle.setAttribute('aria-expanded', String(open));
          toggle.dataset.path = node.path;
          if (focus?.dataset.path === node.path && focus.className === toggle.className) restore = toggle;
          row.append(toggle);
        } else row.append(el('span', 'tree-indent'));
        const go = button('', () => openFolder(node.path), 'tree-choice');
        go.dataset.path = node.path;
        if (focus?.dataset.path === node.path && focus.className === go.className) restore = go;
        go.append(el('span', 'folder-mini'), el('span', 'tree-name', catalogLabel(node.name)), el('small', 'tree-count', number(node.file_count)));
        const active = node.path === current?.path && !current.recent;
        $prop(go, 'title', node.path); pressed(go, active);
        if (active) activeFolder = go;
        row.append(go); item.append(row);
        if (open && hasChildren) item.append(group(node.children));
        list.append(item);
      }
      return list;
    }
    frame.replaceChildren(group(tree)); restore?.focus({preventScroll: true});
    if (reveal) activeFolder?.scrollIntoView({block: 'nearest'});
  }
  function paintNav() {
    const nav = $('breadcrumb'), label = current.recent ? $t('recently_modified') : $t('all');
    const crumbs = current.breadcrumbs.length ? current.breadcrumbs.map(crumb => ({...crumb, name: catalogLabel(crumb.name)})) :
      [{path: '', name: label}];
    const name = crumbs.at(-1).name;
    nav.replaceChildren();
    for (const [i, crumb] of crumbs.entries()) {
      if (i) nav.append(el('span', '', '/'));
      const go = button(crumb.name, () => current.recent ? refresh() : openFolder(crumb.path));
      if (i === crumbs.length - 1) go.setAttribute('aria-current', 'location');
      nav.append(go);
    }
    $text($('folder-pill'), joined(crumbs.map(crumb => crumb.name), ' / '));
    $('folder-pill').disabled = current.parent === null;
    $text($('asset-count'), $t('loaded_files', {p1: tree.reduce((n, item) => n + item.file_count, 0)}));
    $prop($('search'), 'placeholder', current.recent ? $t('search_recently_modified_files') : current.searchScope === 'all' ?
      $t('search_all_files') : $t('search_in', {p1: current.path ? name : $t('current_folder')}));
    $text(scope.options[0], current.path ? $t('current_folder_2', {p1: name}) : $t('current_folder'));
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
    const query = new URLSearchParams();
    if (current.recent) query.set('view', 'recent');
    else if (current.path) query.set('folder', current.path);
    if (file && !folder && file.path !== current.hero?.path) query.set('file', file.path);
    window.history.replaceState(null, '', location.pathname + (query.size ? `?${query}` : ''));
    paintSelection();
    if (scroll) grid.querySelector(`[data-entry="${CSS.escape(selected)}"]`)?.scrollIntoView({block: 'nearest'});
    return onSelect(file, folder, current);
  }
  const folderURL = (path, recursive) => '/api/folder?' + new URLSearchParams({path, recursive: Number(recursive)});
  async function navigate(path, {move, preferred, preserve = false, choose = true, recent = false, searchScope = scope.value} = {}) {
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
      if (moved) { grid.scrollTop = 0; checks.clear(); anchor = null; }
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
      if (!choose) return;
      const pathToSelect = preferred || (preserve ? selected : null);
      const folder = shownFolders.find(f => f.path === pathToSelect);
      const requested = index.get(pathToSelect);
      const hero = !recent && searchScope === 'current' && !narrowed() && !$('search').value.trim() &&
        local.hero && !collapsed.has(fileGroup(local.hero)) ? local.hero : null;
      const file = folder ? folder.hero : shown.includes(requested) ? requested : hero ?? shown[0];
      if (file || folder || selected || !preserve) await select(file, folder, Boolean(preferred));
    } catch (error) {
      if (signal.aborted) return;
      if (path && (!current || !folders.has(path))) return navigate('');
      notify(errorText(error), true);
      if (!current) grid.replaceChildren(el('p', 'empty', errorText(error)));
    }
  }
  function paintSelection(root = grid) {
    for (const tile of root.querySelectorAll('[data-entry]')) {
      const path = tile.dataset.entry, checked = checks.has(path);
      pressed(tile.querySelector('.tile-open'), path === selected || checked);
      const checkbox = tile.querySelector('.batch-checkbox'); if (checkbox) checkbox.checked = checked;
    }
    updateSelectionCount();
  }
  function updateSelectionCount() {
    const count = checks.size || Number(Boolean(selected));
    $text($('file-count'), $t('folders_files_selected', {p1: shownFolders.length, p2: shown.length, p3: count}));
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
  function card(file, {folder = false, latest = false, showParent = false, now} = {}) {
    const entry = el('article', 'file-tile'); entry.dataset.entry = file.path;
    if (folder) entry.dataset.folder = '';
    const open = button('', event => {
      if (folder) { select(file.hero, file); return; }
      if (event.ctrlKey || event.metaKey || event.shiftKey) putCheck(file, event);
      else if (checks.size) checks.clear();
      if (!event.shiftKey) anchor = file.path;
      select(file);
    }, 'tile-open');
    if (folder) {
      open.ondblclick = () => openFolder(file.path);
      open.onkeydown = event => { if (event.key === 'Enter') { event.preventDefault(); openFolder(file.path); } };
    }
    $prop(open, 'title', file.path);
    const media = el('span', 'tile-media'); media.dataset.kind = folder ? 'folder' : tones[file.kind] ?? 'other';
    media.append(el('i', folder ? 'folder-glyph' : 'type-glyph', folder ? undefined : ({model: '◇', blend: '◈', image: '▧', audio: '♫', video: '▷', text: '≡'})[file.kind] ?? '□'));
    if (!folder) media.append(el('span', 'file-badge', file.ext.slice(1).toUpperCase() || $t('file')));
    if (latest) media.append(el('span', 'latest-badge', $t('newest')));
    const thumbFile = folder ? file.hero : file;
    const url = folder ? file.preview_url : file.has_thumb ? file.thumb_url : null;
    if (url) thumbnail(media, url);
    if (thumbFile?.thumb_url && !thumbFile.has_thumb && !failed.has(thumbFile.thumb_url)) {
      targets.set(entry, {file: thumbFile, host: media}); observer.observe(entry);
    }
    const info = el('span', 'tile-lines'), meta = el('span', 'tile-meta');
    meta.append(el('small', '', folder ? $t('display_count_2', {p1: file.file_count}) : bytes(file.size)));
    if (folder || grid.dataset.view === 'list' || current.recent) {
      const modified = el('time', '', formatRelativeTime(file.mtime, now)), date = new Date(file.mtime * 1000);
      modified.dateTime = date.toISOString(); $prop(modified, 'title', fullTime.format(date)); meta.append(modified);
    }
    info.append(el('strong', '', catalogLabel(file.name)), meta);
    if (file.round_state) info.append(roundBadge(el, file.round_state, {compact: true}));
    else if (folder && file.review_status !== 'unreviewed') {
      const review = el('small', 'tile-review', statuses[file.review_status]);
      const dot = el('i', 'status-dot'); dot.dataset.status = file.review_status;
      review.prepend(dot); info.append(review);
    }
    open.append(media, info); entry.append(open);
    if (folder) {
      const enter = setIconButton(button('', () => openFolder(file.path), 'tile-enter'), 'folderOpen', $t('open_folder_2', {p1: catalogLabel(file.name)}));
      entry.append(enter);
    } else {
      const check = el('input', 'batch-checkbox'); check.type = 'checkbox'; $attr(check, 'aria-label', $t('select_for_batch_actions', {p1: file.name}));
      check.onclick = event => putCheck(file, event, check.checked); entry.append(check);
      if (showParent) {
        const label = catalogLabel(file.parent_label);
        const parent = button(label, () => onParent(file.asset_folder), 'tile-parent');
        const action = $t('parent_asset_open_folder', {p1: label});
        $prop(parent, 'title', action);
        $attr(parent, 'aria-label', action); entry.append(parent);
      }
    }
    const menu = setIconButton(button('', null, 'tile-menu'), 'more', $t('actions_for', {p1: file.name}));
    entry.append(menu); watch(open, folder ? {folder: file} : {id: file.asset_id, file}, menu);
    return entry;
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
  function groupSection(key, name, entries, options) {
    const section = el('section', 'file-section');
    section.dataset.group = key;
    const heading = el('h3', 'file-group'), body = el('div', 'file-group-items');
    body.id = `file-group-items-${key}`;
    function update() {
      const open = !collapsed.has(key);
      control.setAttribute('aria-expanded', open);
      if (!open && body.contains(document.activeElement)) control.focus();
      body.hidden = !open;
      if (open && !body.firstChild) {
        const cards = document.createDocumentFragment();
        for (const file of entries) cards.append(card(file, {...options, latest: file === options.latest}));
        body.append(cards);
      } else if (!open) {
        for (const tile of queued.keys()) if (body.contains(tile)) queued.delete(tile);
      }
    }
    const control = button('', () => {
      if (!collapsed.delete(key)) collapsed.add(key);
      preference(collapsedKey, [...collapsed].join(','));
      update();
      if (key === 'folder') shownFolders = body.hidden ? [] : entries;
      else updateShown();
      if (!body.hidden) paintSelection(body);
      else if (selectedGroup === key) select();
      else updateSelectionCount();
    }, 'file-group-toggle');
    control.setAttribute('aria-controls', body.id);
    const chevron = el('span', 'file-group-chevron');
    chevron.setAttribute('aria-hidden', 'true');
    control.append(chevron, el('span', '', name), el('small', '', $t('display_count_2', {p1: entries.length})));
    heading.append(control);
    section.append(heading, body);
    update();
    return section;
  }
  function paint(reveal = false, choosing = false) {
    if (!current) return;
    const focus = grid.contains(document.activeElement) ? document.activeElement : null;
    const focusedPath = focus?.closest('[data-entry]')?.dataset.entry;
    const focusedGroup = focus?.matches('.file-group-toggle') ? focus.closest('[data-group]').dataset.group : null;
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
      if (filterFiles) {
        matchingFolders = new Set();
        for (const file of filterFiles) {
          if (!matchingFolders.has(file.folder) && matches(file, owner(file.asset_id), terms)) {
            for (let path = file.folder; path != null && !matchingFolders.has(path); path = folders.get(path)?.parent) {
              matchingFolders.add(path);
            }
          }
        }
      } else if (!filterRequest) {
        const request = filterRequest = api('/api/folder-filter-index');
        request.then(files => {
          if (filterRequest !== request) return;
          filterFiles = files; paint();
        }, error => {
          if (filterRequest !== request) return;
          filterRequest = undefined; notify(errorText(error), true);
        });
      }
    }
    paintTree(reveal === true);
    const matching = current.recent || flatScope && !matchingFolders ? [] :
      current.folders.filter(folder => !matchingFolders || matchingFolders.has(folder.path)).sort(sortRows);
    shownFolders = collapsed.has('folder') ? [] : matching;
    const fragment = document.createDocumentFragment(), now = Date.now() / 1000;
    haltThumbs();
    if (matching.length) fragment.append(groupSection('folder', $t('folder'), matching, {folder: true, now}));
    for (const [key, files] of groups) {
      if (files.length) fragment.append(groupSection(key, fileGroups.get(key), files, {showParent, latest, now}));
    }
    if (!fragment.firstChild) fragment.append(el('p', 'empty', $t('no_files_or_folders_to_show')));
    grid.replaceChildren(fragment);
    if (!choosing && selected && (collapsed.has(selectedGroup) || filtering &&
        !(selectedGroup === 'folder' ? shownFolders : shown).some(entry => entry.path === selected))) select();
    else paintSelection();
    if (focusedPath) grid.querySelector(`[data-entry="${CSS.escape(focusedPath)}"] .${focus.classList[0]}`)?.focus({preventScroll: true});
    if (focusedGroup) grid.querySelector(`[data-group="${CSS.escape(focusedGroup)}"] .file-group-toggle`)?.focus({preventScroll: true});
  }
  const openFolder = path => navigate(path, {searchScope: 'current'});
  const refresh = options => navigate(current.path, {recent: current.recent, searchScope: current.searchScope, ...options});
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
    setTree, navigate, openFolder, refresh, paint, select, nav, setSort, sort: () => activeSort,
    openInitial: () => navigate(first.get('folder') ?? '', {recent: first.get('view') === 'recent', preferred: first.get('file')}),
    current: () => current, visible: () => shown, hasChecked: () => checks.size > 0,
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
