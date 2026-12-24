import {t as $t, text as $text, prop as $prop, option as $option, live as $live, numberFormat as $numberFormat,
  message, apiError, errorText} from './i18n.js';
import {downloadBlob} from './download.js';
import {setIconButton} from './actions-menu.js';
import {setText, syncChildren} from './dom-sync.js';

const $ = id => document.getElementById(id);
const number = $numberFormat();
const bytes = value => $live(() => `${number.format(value)} bytes`);
const titles = {zip: $t('export_zip'), duplicates: $t('find_exact_duplicates'), contact: $t('print_contact_sheet')};

export function makeBatchTools({el, button, pressed, api, reading, jsonPost, notify, assets, scope,
  selection, getFilter, applyFilter, onCollection, onMembers, jump, showFolder, quickActions}) {
  const palette = $('quick-palette'), search = $('quick-search'), results = $('quick-results');
  const dialog = $('batch-tools-dialog'), content = $('batch-tools-content'), title = $('batch-tools-title');
  const target = $('collection-target');
  let collections = [], presets = [], active = null, ready = false, writing = false, reads = 0, work;
  let indexedActions = [];
  // Rows outlive repaints: a change touches only the collection it is about.
  const collectionRows = new Map(), presetRows = new Map();
  const blank = $option('', $t('choose_a_collection_to_manage'));
  const all = button($t('clear_collection_filter'), () => selectCollection(null), 'quiet');
  const activeCollection = () => collections.find(row => row.id === active);

  function selectCollection(id) {
    active = id;
    if (id) target.value = id;
    paint(); onCollection(activeCollection());
  }
  function membership() {
    const row = collections.find(item => item.id === target.value);
    const ids = selection();
    const members = new Set(row?.asset_ids);
    $('collection-add').disabled = !ready || writing || !row || !ids.some(id => !members.has(id));
    $('collection-remove').disabled = !ready || writing || !row || !ids.some(id => members.has(id));
    $('collection-rename').disabled = $('collection-delete').disabled = !ready || writing || !row;
  }
  function collectionRow(id) {
    const option = $option(id, ''), name = el('span'), count = el('small');
    const control = button('', () => selectCollection(id), 'quiet');
    control.append(name, count);
    return {option, name, count, control};
  }
  // A saved filter is only ever made or deleted.
  function presetRow({id, name, filter}) {
    const item = el('div', 'preset-row');
    const remove = setIconButton(button('', () => {
      if (window.confirm(String($t('delete_saved_filter', {p1: name})))) change('saved-filters', {op: 'delete', id});
    }, 'quiet'), 'trash', $t('delete_saved_filter_2', {p1: name}));
    item.append(button(name, () => useFilter(filter), 'quiet'), remove);
    return {item, remove};
  }
  // The nodes of these entries in their order; those of entries that are gone go too.
  function rowsOf(nodes, entries, create) {
    const ids = new Set(entries.map(row => row.id));
    for (const id of nodes.keys()) if (!ids.has(id)) nodes.delete(id);
    return entries.map(row => {
      if (!nodes.has(row.id)) nodes.set(row.id, create(row));
      return nodes.get(row.id);
    });
  }
  function paint() {
    const old = target.value;
    const rows = rowsOf(collectionRows, collections, row => collectionRow(row.id));
    for (const [index, {option, name, count, control}] of rows.entries()) {
      const row = collections[index];
      setText(option, row.name); setText(name, row.name); setText(count, row.asset_ids.length);
      pressed(control, row.id === active);
    }
    pressed(all, !active);
    syncChildren(target, [blank, ...rows.map(row => row.option)]);
    syncChildren($('collection-list'), [all, ...rows.map(row => row.control)]);
    if (collectionRows.has(old)) target.value = old;
    else if (active) target.value = active;
    const saved = rowsOf(presetRows, presets, presetRow);
    for (const {remove} of saved) remove.disabled = !ready || writing;
    syncChildren($('filter-presets'), saved.map(row => row.item));
    $('collection-create').disabled = $('filter-save').disabled = !ready || writing;
    membership();
  }
  function accept(data) {
    const shown = active;
    reads++; reading.settle();
    ({collections, filters: presets} = data);
    if (!activeCollection()) active = null;
    ready = !data.warning;
    $text($('organization-warning'), message(data.warning));
    paint();
    if (active) onMembers(activeCollection());
    else if (shown) onCollection();
  }
  async function load() {
    const ticket = ++reads;
    try {
      const data = await api('/api/organization');
      if (ticket === reads) accept(data);
    } catch (error) {
      if (ticket !== reads) return;
      reading.missed(load).then(misses => { if (misses >= 3) $text($('organization-warning'), errorText(error)); });
    }
  }
  async function change(kind, data) {
    if (!ready || writing) return;
    writing = true; paint();
    try {
      const result = await api(`/api/${kind}`, jsonPost(data));
      accept(result);
      if (kind === 'collections' && data.op === 'create') target.value = result.collections.at(-1).id;
      notify($t('saved'));
    } catch (error) {
      notify(errorText(error), true);
      // The hub refused: another tab may have changed what this one still lists.
      if (error.status) await load();
    } finally { writing = false; paint(); }
  }
  function name(prompt, initial = '') { return window.prompt(prompt, initial)?.trim(); }
  function useFilter(filter) {
    active = null; paint(); applyFilter(filter);
  }
  $('collection-create').onclick = () => {
    const value = name($t('new_collection_name')); if (value) change('collections', {op: 'create', name: value});
  };
  target.onchange = membership;
  $('collection-rename').onclick = () => {
    const row = collections.find(item => item.id === target.value);
    const value = name($t('new_collection_name'), row.name);
    if (value && value !== row.name) change('collections', {op: 'rename', id: row.id, name: value});
  };
  $('collection-delete').onclick = () => {
    const row = collections.find(item => item.id === target.value);
    if (window.confirm(String($t('delete_collection_the_original_assets_wont_change', {p1: row.name})))) {
      change('collections', {op: 'delete', id: row.id});
    }
  };
  for (const op of ['add', 'remove']) $('collection-' + op).onclick = () =>
    change('collections', {op, id: target.value, asset_ids: selection()});
  $('filter-save').onclick = () => {
    const value = name($t('name_of_the_current_filter'));
    if (value) change('saved-filters', {op: 'create', name: value, filter: getFilter()});
  };

  function paintPalette() {
    const terms = search.value.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
    const hits = indexedActions.filter(action => {
      const label = `${action.label} ${action.hint ?? ''}`.toLocaleLowerCase();
      return terms.every(term => label.includes(term));
    });
    results.replaceChildren(...hits.slice(0, 60).map(item => {
      const node = button(item.label, async () => {
        palette.close();
        try { await item.run(); } catch (error) { notify(errorText(error), true); }
      }, 'quiet');
      if (item.hint) node.append(el('small', '', item.hint));
      return node;
    }));
    $text($('quick-count'), hits.length > 60 ? $t('showing_60_of_results_keep_typing_to', {p1: hits.length}) : $t('results', {p1: hits.length}));
  }
  function openPalette() {
    indexedActions = [...quickActions(), ...collections.map(row => ({label: $t('collection', {p1: row.name}), run: () => selectCollection(row.id)})),
      ...presets.map(row => ({label: $t('saved_filter', {p1: row.name}), run: () => useFilter(row.filter)})),
      ...assets().map(asset => ({label: $t('asset', {p1: asset.name}), hint: asset.id, run: () => jump(asset.id)}))];
    search.value = ''; paintPalette(); palette.showModal(); search.focus();
  }
  search.oninput = paintPalette;
  palette.querySelector('[data-close]').onclick = () => palette.close();
  palette.onclose = () => { if (!palette.open) { indexedActions = []; results.replaceChildren(); } };
  palette.onkeydown = event => {
    if (event.isComposing || event.keyCode === 229 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const focused = document.activeElement;
    if (event.key === 'Enter' && focused === search) {
      event.preventDefault(); results.firstElementChild?.click();
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      if (focused !== search && !results.contains(focused)) return;
      event.preventDefault();
      const next = event.key === 'ArrowDown' ? (focused === search ? results.firstElementChild : focused.nextElementSibling) : focused.previousElementSibling;
      (next instanceof HTMLButtonElement ? next : search).focus();
    }
  };

  function problems(report) {
    const fragment = document.createDocumentFragment();
    for (const [label, records] of [[$t('missing'), report.missing], [$t('skipped'), report.skipped]]) {
      if (!records.length) continue;
      const group = el('details'); group.append(el('summary', '', $t('display_count', {p1: label, p2: records.length})));
      const list = el('ul');
      for (const item of records) list.append(el('li', '', $live(() => `${item.path ?? item.asset_id} · ${message(item.reason)}`)));
      group.append(list); fragment.append(group);
    }
    return fragment;
  }
  function start(kind, label) {
    const request = new AbortController(); work = request;
    $text(title, titles[kind]); $text($('batch-tools-scope'), label);
    content.replaceChildren(el('p', '', kind === 'zip' ? $t('checking_which_files_to_include') : $t('checking_files')));
    dialog.showModal();
    return request;
  }
  const current = request => dialog.open && work === request && !request.signal.aborted;
  function errorInDialog(request, error) {
    if (current(request)) content.replaceChildren(el('p', 'banner', errorText(error)));
  }
  dialog.querySelector('[data-close]').onclick = () => dialog.close();
  dialog.onclose = () => { if (!dialog.open) { work?.abort(); content.replaceChildren(); } };

  async function zipExport(range) {
    const request = start('zip', range.label), post = data => ({...jsonPost(data), signal: request.signal});
    try {
      const report = await api('/api/export-zip/preview', post(range.data));
      if (!current(request)) return;
      const list = el('ul');
      for (const file of report.files) list.append(el('li', '', `${file.path} · ${bytes(file.size)}`));
      const summary = el('p', '', $t('files_limit', {p1: report.files.length, p2: bytes(report.total_bytes), p3: bytes(report.limit_bytes)}));
      const progress = el('p'); progress.role = 'status';
      const download = setIconButton(button('', async () => {
        download.disabled = true; $text(progress, $t('creating_zip_closing_this_dialog_cancels_the'));
        try {
          const response = await fetch('/api/export-zip', post({...range.data, preview: report.preview}));
          if (!response.ok) throw apiError(await response.json(), response.status);
          const archive = await response.blob();
          if (current(request)) { downloadBlob(archive, 'AssetHub.zip'); dialog.close(); notify($t('zip_download_started')); }
        } catch (error) {
          if (current(request)) { $text(progress, $t('if_the_list_changed_close_and_reopen', {p1: errorText(error)})); download.disabled = false; }
        }
      }, 'primary'), 'download', $t('download_zip'));
      download.disabled = !report.files.length || report.over_limit;
      if (report.over_limit) $text(progress, $t('size_limit_exceeded_select_fewer_files'));
      content.replaceChildren(summary, download, progress, problems(report), list);
    } catch (error) { errorInDialog(request, error); }
  }
  async function duplicates(range) {
    const request = start('duplicates', range.label);
    try {
      const report = await api('/api/duplicates', {...jsonPost(range.data), signal: request.signal});
      if (!current(request)) return;
      const groups = report.groups.map((group, index) => {
        const box = el('section', 'duplicate-group');
        box.append(el('h3', '', $t('group_files', {p1: index + 1, p2: group.files.length, p3: bytes(group.size)})), el('code', '', group.sha256));
        for (const file of group.files) {
          const row = el('div', 'duplicate-row'), actions = el('div', 'actions');
          for (const id of file.asset_ids) actions.append(button($t('go_to_asset', {p1: id}), () => { dialog.close(); jump(id, file.path); }));
          actions.append(setIconButton(button('', () => showFolder(file.path.slice(0, file.path.lastIndexOf('/')))), 'folderOpen', $t('open_folder_in_file_explorer')));
          row.append(el('code', '', file.path), actions); box.append(row);
        }
        return box;
      });
      content.replaceChildren(el('p', '', groups.length ? $t('matching_file_groups_the_original_files_will', {p1: groups.length}) : $t('no_files_have_matching_contents')),
        problems(report), ...groups);
    } catch (error) { errorInDialog(request, error); }
  }
  function contactSheet(range) {
    const popup = window.open('', '_blank');
    if (!popup) { notify($t('allow_pop_ups_for_this_site_to'), true); return; }
    popup.opener = null;
    const doc = popup.document;
    $prop(doc.documentElement, 'lang', $live(() => document.documentElement.lang));
    $prop(doc, 'title', $t('gameassethub_contact_sheet')); doc.body.className = 'contact-page';
    const style = doc.createElement('link'); style.rel = 'stylesheet'; style.href = new URL('/style.css', location.href).href;
    doc.head.append(style);
    const heading = doc.createElement('h1'); $text(heading, $t('asset_contact_sheet'));
    const actions = doc.createElement('div'); actions.className = 'contact-actions';
    const print = doc.createElement('button'); $text(print, $t('print_save_as_pdf')); print.disabled = true;
    const progress = doc.createElement('p'); progress.role = 'status'; $text(progress, $t('loading_thumbnails'));
    actions.append(print, progress); print.onclick = () => popup.print();
    const grid = doc.createElement('main'); grid.className = 'contact-grid';
    doc.body.append(heading, actions, grid);
    const jobs = [];
    for (const file of range.files) {
      const card = doc.createElement('article'), media = doc.createElement('div'), caption = doc.createElement('strong');
      const meta = doc.createElement('small'), dimensions = doc.createElement('small');
      $text(caption, file.name);
      $text(meta, $live(() => `${file.ext.toUpperCase() || $t('file')} · ${bytes(file.size)}`));
      $text(dimensions, file.folder);
      const preview = file.has_thumb || file.kind === 'blend' ? file.thumb_url : null;
      $text(media, preview ? $t('loading') : $t('no_image'));
      if (preview) jobs.push(async () => {
        const img = doc.createElement('img'); $prop(img, 'alt', '');
        img.src = new URL(preview, location.href).href;
        try {
          await img.decode(); media.replaceChildren(img);
          if (file.kind === 'image') $text(dimensions, `${img.naturalWidth} × ${img.naturalHeight} px · ${file.folder}`);
        } catch { $text(media, $t('could_not_load_the_image')); }
      });
      card.append(media, caption, meta, dimensions); grid.append(card);
    }
    let next = 0;
    async function decode() { while (!popup.closed && next < jobs.length) await jobs[next++](); }
    Promise.all(Array.from({length: Math.min(4, jobs.length)}, decode)).then(() => {
      if (!popup.closed) { $text(progress, $t('files_2', {p1: range.files.length})); print.disabled = false; }
    });
  }
  const handlers = {zip: zipExport, duplicates, contact: contactSheet};
  function run(kind) {
    const range = scope(kind);
    if (!range) { notify($t('no_assets_are_selected_or_visible'), true); return; }
    return handlers[kind](range);
  }
  paint(); load();
  // For a page that is about to list something else.
  function leaveCollection() { active = null; paint(); }
  return {membership, useFilter, openPalette, run, leaveCollection};
}
