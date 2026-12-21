import {downloadBlob} from './download.js';
import {setIconButton} from './actions-menu.js';

const $ = id => document.getElementById(id);
const number = new Intl.NumberFormat('ko-KR');
const bytes = value => `${number.format(value)} bytes`;
const titles = {zip: 'ZIP 내보내기', duplicates: '정확한 중복 검사', contact: '연락 시트 인쇄'};

export function makeBatchTools({el, button, pressed, api, jsonPost, notify, assets, scope,
  selection, getFilter, applyFilter, onCollection, jump, showFolder, quickActions}) {
  const palette = $('quick-palette'), search = $('quick-search'), results = $('quick-results');
  const dialog = $('batch-tools-dialog'), content = $('batch-tools-content'), title = $('batch-tools-title');
  const target = $('collection-target');
  let collections = [], presets = [], active = null, ready = false, writing = false, work;
  let indexedActions = [];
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
  function paint() {
    const old = target.value;
    target.replaceChildren(new Option('모음 관리 대상', ''), ...collections.map(row => new Option(row.name, row.id)));
    if (collections.some(row => row.id === old)) target.value = old;
    else if (activeCollection()) target.value = active;
    const all = button('모음 필터 해제', () => selectCollection(null), 'quiet'); pressed(all, !active);
    const rows = collections.map(row => {
      const control = button('', () => selectCollection(row.id), 'quiet');
      control.append(el('span', '', row.name), el('small', '', row.asset_ids.length)); pressed(control, row.id === active);
      return control;
    });
    $('collection-list').replaceChildren(all, ...rows);
    $('filter-presets').replaceChildren(...presets.map(row => {
      const item = el('div', 'preset-row');
      const remove = setIconButton(button('', () => {
        if (window.confirm(`저장 필터 “${row.name}”을(를) 삭제할까요?`)) change('saved-filters', {op: 'delete', id: row.id});
      }, 'quiet'), 'trash', `${row.name} 저장 필터 삭제`);
      remove.disabled = !ready || writing;
      item.append(button(row.name, () => useFilter(row.filter), 'quiet'), remove);
      return item;
    }));
    $('collection-create').disabled = $('filter-save').disabled = !ready || writing;
    membership();
  }
  function accept(data) {
    const previous = activeCollection();
    ({collections, filters: presets} = data);
    if (active && !activeCollection()) active = null;
    ready = !data.warning;
    $('organization-warning').textContent = data.warning ?? '';
    paint();
    if (previous || active) onCollection(activeCollection());
  }
  async function load() {
    try { accept(await api('/api/organization')); }
    catch (error) { $('organization-warning').textContent = error.message; }
  }
  async function change(kind, data) {
    if (!ready || writing) return;
    writing = true; paint();
    try {
      const result = await api(`/api/${kind}`, jsonPost(data));
      accept(result);
      if (kind === 'collections' && data.op === 'create') target.value = result.collections.at(-1).id;
      notify('저장했습니다.');
    } catch (error) { notify(error.message, true); }
    finally { writing = false; paint(); }
  }
  function name(prompt, initial = '') { return window.prompt(prompt, initial)?.trim(); }
  function useFilter(filter) {
    active = null; paint(); applyFilter(filter);
  }
  $('collection-create').onclick = () => {
    const value = name('새 모음 이름'); if (value) change('collections', {op: 'create', name: value});
  };
  target.onchange = membership;
  $('collection-rename').onclick = () => {
    const row = collections.find(item => item.id === target.value);
    const value = name('새 모음 이름', row.name);
    if (value && value !== row.name) change('collections', {op: 'rename', id: row.id, name: value});
  };
  $('collection-delete').onclick = () => {
    const row = collections.find(item => item.id === target.value);
    if (window.confirm(`“${row.name}” 모음을 삭제할까요? 원본 애셋은 그대로 둡니다.`)) {
      change('collections', {op: 'delete', id: row.id});
    }
  };
  for (const op of ['add', 'remove']) $('collection-' + op).onclick = () =>
    change('collections', {op, id: target.value, asset_ids: selection()});
  $('filter-save').onclick = () => {
    const value = name('현재 필터의 이름');
    if (value) change('saved-filters', {op: 'create', name: value, filter: getFilter()});
  };

  function paintPalette() {
    const terms = search.value.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
    const hits = indexedActions.filter(action => terms.every(term => action.search.includes(term)));
    results.replaceChildren(...hits.slice(0, 60).map(item => {
      const node = button(item.label, async () => {
        palette.close();
        try { await item.run(); } catch (error) { notify(error.message, true); }
      }, 'quiet');
      if (item.hint) node.append(el('small', '', item.hint));
      return node;
    }));
    $('quick-count').textContent = hits.length > 60 ? `60개 표시 / ${hits.length}개 결과 · 더 입력해 범위를 좁히세요.` : `${hits.length}개 결과`;
  }
  function openPalette() {
    indexedActions = [...quickActions(), ...collections.map(row => ({label: `모음: ${row.name}`, run: () => selectCollection(row.id)})),
      ...presets.map(row => ({label: `저장 필터: ${row.name}`, run: () => useFilter(row.filter)})),
      ...assets().map(asset => ({label: `애셋: ${asset.name}`, hint: asset.id, run: () => jump(asset.id)}))];
    for (const item of indexedActions) item.search = `${item.label} ${item.hint ?? ''}`.toLocaleLowerCase();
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
    for (const [label, records] of [['누락', report.missing], ['건너뜀', report.skipped]]) {
      if (!records.length) continue;
      const group = el('details'); group.append(el('summary', '', `${label} ${records.length}개`));
      const list = el('ul');
      for (const item of records) list.append(el('li', '', `${item.path ?? item.asset_id} · ${item.reason}`));
      group.append(list); fragment.append(group);
    }
    return fragment;
  }
  function start(kind, label) {
    const request = new AbortController(); work = request;
    title.textContent = titles[kind]; $('batch-tools-scope').textContent = label;
    content.replaceChildren(el('p', '', kind === 'zip' ? '포함할 파일을 확인하는 중…' : '파일을 검사하는 중…'));
    dialog.showModal();
    return request;
  }
  const current = request => dialog.open && work === request && !request.signal.aborted;
  function errorInDialog(request, error) {
    if (current(request)) content.replaceChildren(el('p', 'banner', error.message));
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
      const summary = el('p', '', `${report.files.length}개 파일 · ${bytes(report.total_bytes)} (한도 ${bytes(report.limit_bytes)})`);
      const progress = el('p'); progress.role = 'status';
      const download = setIconButton(button('', async () => {
        download.disabled = true; progress.textContent = 'ZIP을 만드는 중입니다. 닫으면 다운로드 요청을 취소합니다.';
        try {
          const response = await fetch('/api/export-zip', post({...range.data, preview: report.preview}));
          if (!response.ok) throw new Error((await response.json()).error);
          const archive = await response.blob();
          if (current(request)) { downloadBlob(archive, 'AssetHub.zip'); dialog.close(); notify('ZIP 다운로드를 시작했습니다.'); }
        } catch (error) {
          if (current(request)) { progress.textContent = `${error.message} 목록이 바뀌었다면 닫고 다시 여세요.`; download.disabled = false; }
        }
      }, 'primary'), 'download', 'ZIP 다운로드');
      download.disabled = !report.files.length || report.over_limit;
      if (report.over_limit) progress.textContent = '용량 제한을 넘었습니다. 선택 범위를 줄이세요.';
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
        box.append(el('h3', '', `그룹 ${index + 1} · ${group.files.length}개 · ${bytes(group.size)}`), el('code', '', group.sha256));
        for (const file of group.files) {
          const row = el('div', 'duplicate-row'), actions = el('div', 'actions');
          for (const id of file.asset_ids) actions.append(button(`애셋으로 이동: ${id}`, () => { dialog.close(); jump(id, file.path); }));
          actions.append(setIconButton(button('', () => showFolder(file.path.slice(0, file.path.lastIndexOf('/')))), 'folderOpen', '탐색기에서 폴더 열기'));
          row.append(el('code', '', file.path), actions); box.append(row);
        }
        return box;
      });
      content.replaceChildren(el('p', '', groups.length ? `내용이 같은 파일 그룹 ${groups.length}개 · 원본은 변경하지 않습니다.` : '내용이 같은 파일이 없습니다.'),
        problems(report), ...groups);
    } catch (error) { errorInDialog(request, error); }
  }
  function contactSheet(range) {
    const popup = window.open('', '_blank');
    if (!popup) { notify('인쇄 시트를 열려면 이 사이트의 팝업을 허용하세요.', true); return; }
    popup.opener = null;
    const doc = popup.document;
    doc.documentElement.lang = 'ko'; doc.title = 'Asset Hub · 연락 시트'; doc.body.className = 'contact-page';
    const style = doc.createElement('link'); style.rel = 'stylesheet'; style.href = new URL('/style.css', location.href).href;
    doc.head.append(style);
    const heading = doc.createElement('h1'); heading.textContent = '애셋 연락 시트';
    const actions = doc.createElement('div'); actions.className = 'contact-actions';
    const print = doc.createElement('button'); print.textContent = '인쇄 / PDF로 저장'; print.disabled = true;
    const progress = doc.createElement('p'); progress.role = 'status'; progress.textContent = '썸네일을 읽고 있습니다…';
    actions.append(print, progress); print.onclick = () => popup.print();
    const grid = doc.createElement('main'); grid.className = 'contact-grid';
    doc.body.append(heading, actions, grid);
    const jobs = [];
    for (const file of range.files) {
      const card = doc.createElement('article'), media = doc.createElement('div'), caption = doc.createElement('strong');
      const meta = doc.createElement('small'), dimensions = doc.createElement('small');
      caption.textContent = file.name;
      meta.textContent = `${file.ext.toUpperCase() || 'FILE'} · ${bytes(file.size)}`;
      dimensions.textContent = file.folder;
      const preview = file.has_thumb || file.kind === 'blend' ? file.thumb_url : null;
      media.textContent = preview ? '불러오는 중…' : '이미지 없음';
      if (preview) jobs.push(async () => {
        const img = doc.createElement('img'); img.alt = '';
        img.src = new URL(preview, location.href).href;
        try {
          await img.decode(); media.replaceChildren(img);
          if (file.kind === 'image') dimensions.textContent = `${img.naturalWidth} × ${img.naturalHeight} px · ${file.folder}`;
        } catch { media.textContent = '이미지를 읽을 수 없습니다.'; }
      });
      card.append(media, caption, meta, dimensions); grid.append(card);
    }
    let next = 0;
    async function decode() { while (!popup.closed && next < jobs.length) await jobs[next++](); }
    Promise.all(Array.from({length: Math.min(4, jobs.length)}, decode)).then(() => {
      if (!popup.closed) { progress.textContent = `${range.files.length}개 파일`; print.disabled = false; }
    });
  }
  const handlers = {zip: zipExport, duplicates, contact: contactSheet};
  function run(kind) {
    const range = scope(kind);
    if (!range) { notify('선택하거나 표시되는 애셋이 없습니다.', true); return; }
    return handlers[kind](range);
  }
  paint(); load();
  return {membership, useFilter, openPalette, run, clearCollection: () => selectCollection(null)};
}
