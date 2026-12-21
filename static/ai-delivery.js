import {attachmentKinds} from './review-attachments.js';
import {makeInboxPanel} from './review-inbox.js';

const $ = id => document.getElementById(id);
const clients = {
  omp: ['omp', '.omp/mcp.json'], claude: ['Claude Code', '.mcp.json'],
  codex: ['Codex', '~/.codex/config.toml'], cursor: ['Cursor', '.cursor/mcp.json'],
};
const pendingStatuses = new Set(['changes', 'hold']);

export function makeAIDelivery({
  api, jsonPost, el, button, pressed, dot, fileURL, copy, notify,
  beforeSend, countsChanged, jumpToAsset, openEditor, onReviewSaved,
  uploadAttachment, removeAttachment, openAttachments, dropZone,
}) {
  const dialog = $('pending-dialog'), select = $('ai-target'), filters = $('pending-filters');
  const main = $('pending'), send = $('pending-send'), copyPrompt = $('pending-markdown-copy'), mark = $('pending-mark-sent');
  const cards = $('pending-cards'), preview = $('pending-preview'), refresh = $('ai-refresh');
  const tabs = $('mcp-tabs'), panel = $('mcp-panel'), mcpCopy = $('mcp-copy'), snippet = $('mcp-snippet');
  const modeTabs = $('ai-mode-tabs'), inboxPanelEl = $('ai-panel-inbox'), deliveryPanelEl = $('ai-panel-delivery');

  let mode = 'delivery', scope = 'pending', count = 0, inboxCount = 0, inboxWaiting = 0, inboxReviewed = 0, badgeCount = 0;
  let revision = 0, queueRequest = 0, targetRequest = 0;
  let rows = [], selected = '', copied = null, working = false, configs = {}, client = 'omp';

  function activeQueue() { return dialog.open && !$('pending-queue').hidden; }

  function feedback(message, error = false) {
    if (activeQueue()) {
      $('pending-feedback').textContent = message;
      $('pending-feedback').dataset.error = error;
    }
    if (message) notify(message, error);
  }

  function showCopyPreview(text) {
    preview.value = text;
    preview.hidden = false;
    preview.focus();
    preview.select();
  }

  function hideCopyPreview() { preview.hidden = true; }

  const inbox = makeInboxPanel({
    api, jsonPost, el, button, pressed, dot, fileURL, copy,
    beforeSend, jumpToAsset, openEditor, onReviewSaved,
    uploadAttachment, removeAttachment, openAttachments, dropZone,
    getTarget: () => select.value,
    isOpen: () => activeQueue() && mode === 'inbox',
    closeDialog: () => dialog.close(),
    onCounts: data => setCounts(data),
    feedback,
    showCopyPreview,
    hideCopyPreview,
    isWorking: () => working,
    setWorking: value => { working = value; },
    syncControls: () => controls(),
  });

  function setCounts(data, expected = revision) {
    if (expected !== revision) return;
    revision++;
    count = Number(data.unsent_count) || 0;
    inboxCount = Number(data.inbox_count) || 0;
    inboxWaiting = Number(data.inbox_waiting_count) || 0;
    inboxReviewed = Number(data.inbox_reviewed_count) || 0;
    badgeCount = data.badge_count !== undefined
      ? Number(data.badge_count) || 0
      : Math.max(count, inboxCount);

    const badge = $('pending-badge');
    badge.hidden = !badgeCount;
    badge.textContent = badgeCount;

    const inboxTabBadge = $('ai-tab-inbox-count');
    inboxTabBadge.hidden = !inboxCount;
    inboxTabBadge.textContent = inboxCount;

    const deliveryTabBadge = $('ai-tab-delivery-count');
    deliveryTabBadge.hidden = !count;
    deliveryTabBadge.textContent = count;

    const summary = inboxWaiting
      ? `AI 전달, 검토 대기 ${inboxWaiting}건 확인`
      : badgeCount ? `AI 전달, 전달 대기 ${badgeCount}건` : 'AI 전달';
    main.setAttribute('aria-label', summary);
    main.title = inboxWaiting
      ? `AI가 요청한 검토 대기 ${inboxWaiting}건 열기`
      : badgeCount ? `AI에 ${badgeCount}건 바로 전달` : 'AI 검토 대기 · 전달함 열기';

    $('pending-count').textContent = `전달 대기 ${count}건 · 수정요청·보류 ${data.pending_count}건`;
    inbox.updateCounts(data);
    countsChanged(count);
  }

  function controls() {
    main.disabled = working;
    send.disabled = working || !select.value || !rows.some(row => !row.sent_at && pendingStatuses.has(row.status));
    copyPrompt.disabled = working || !rows.length;
    select.disabled = working;
    mark.hidden = !copied;
    mark.disabled = working;
    for (const item of cards.querySelectorAll('button')) item.disabled = working || item.dataset.send !== undefined && !select.value;
    inbox.updateControls();
  }

  function setMode(nextMode, load = true) {
    mode = nextMode === 'inbox' ? 'inbox' : 'delivery';
    for (const tab of modeTabs.children) {
      const active = tab.dataset.mode === mode;
      tab.setAttribute('aria-selected', active);
      tab.tabIndex = active ? 0 : -1;
    }
    inboxPanelEl.hidden = mode !== 'inbox';
    deliveryPanelEl.hidden = mode !== 'delivery';
    $('pending-raw').hidden = mode !== 'delivery';
    clearCopy();
    inbox.clearCopy();
    $('pending-feedback').textContent = '';
    if (load && activeQueue()) {
      if (mode === 'inbox') inbox.loadList();
      else loadQueue();
    }
    controls();
  }

  function showClient(key) {
    client = key;
    for (const tab of tabs.children) {
      const active = tab.dataset.client === client;
      tab.setAttribute('aria-selected', active);
      tab.tabIndex = active ? 0 : -1;
    }
    panel.setAttribute('aria-labelledby', `mcp-tab-${client}`);
    $('mcp-location').textContent = clients[client][1];
    snippet.value = configs[client] ?? '';
    mcpCopy.disabled = !snippet.value;
  }

  for (const [key, [name]] of Object.entries(clients)) {
    const tab = button(name, () => showClient(key));
    tab.id = `mcp-tab-${key}`; tab.dataset.client = key; tab.role = 'tab'; tab.setAttribute('aria-controls', panel.id);
    tabs.append(tab);
  }
  showClient(client);
  tabs.onkeydown = event => {
    const keys = Object.keys(clients), index = keys.indexOf(client);
    const next = {ArrowLeft: keys.at(index - 1), ArrowRight: keys[(index + 1) % keys.length], Home: keys[0], End: keys.at(-1)}[event.key];
    if (next) { event.preventDefault(); showClient(next); $(`mcp-tab-${next}`).focus(); }
  };
  mcpCopy.onclick = async () => {
    if (await copy(snippet.value, 'MCP 설정을 복사했습니다.')) feedback('MCP 설정을 복사했습니다.');
    else { snippet.focus(); snippet.select(); }
  };

  function renderTargets(data) {
    const choices = data.targets.filter(target => target.can_send);
    if (!choices.some(target => target.id === selected)) selected = '';
    const targetId = selected || data.recommended_id || '';
    select.replaceChildren(new Option('전달할 AI 선택', ''), ...choices.map(target => {
      const context = [target.session, target.tab].filter(Boolean).join(' / ');
      const option = new Option(`${target.label}${context ? ` · ${context}` : ''}${target.recommended ? ' (추천)' : ''}`, target.id);
      option.title = target.cwd; return option;
    }));
    select.value = targetId;
    select.hidden = !choices.length;
    const message = $('ai-connection-message');
    message.hidden = Boolean(choices.length);
    message.textContent = choices.length ? '' : '연결된 AI 세션이 없어요. Tern에서 AI를 열거나 프롬프트를 복사하세요.';
    $('ai-connection-dot').dataset.status = select.value ? 'approved' : 'unreviewed';
    configs = data.mcp_configs; showClient(client); controls();
  }

  async function loadTargets() {
    const request = ++targetRequest, expected = revision;
    refresh.disabled = true;
    const message = $('ai-connection-message');
    if (select.hidden) { message.hidden = false; message.textContent = 'AI 연결을 찾고 있어요…'; }
    try {
      const data = await api('/api/ai/status');
      if (request !== targetRequest || !activeQueue()) return;
      setCounts(data, expected); renderTargets(data);
    } catch (error) {
      if (request !== targetRequest || !activeQueue()) return;
      select.value = ''; select.hidden = true; message.hidden = false;
      $('ai-connection-dot').dataset.status = 'unreviewed';
      message.textContent = `AI 연결을 확인하지 못했어요. ${error.message}`;
      controls();
    } finally { if (request === targetRequest) refresh.disabled = false; }
  }

  function reviewCard(row) {
    const card = el('article', 'handoff-card'), head = el('div', 'handoff-card-head');
    const state = el('span', 'handoff-status');
    const statusDot = dot(row.status);
    const delivery = row.sent_at ? '전달 완료' : pendingStatuses.has(row.status) ? '전달 대기' : '보관';
    state.append(statusDot, document.createTextNode(`${statusDot.title} · ${delivery}`));
    const name = el('strong', '', row.path); name.title = row.asset_id; head.append(name, state);
    card.append(head);
    if (row.note) card.append(el('p', 'handoff-notes', row.note));
    if (row.attachments.length) {
      const list = el('div', 'handoff-thumbs');
      for (const [index, item] of row.attachments.entries()) {
        const ref = item.ref || `#${index + 1}`;
        const chip = el('div', 'attachment-chip');
        const image = el('img'); image.src = fileURL(item.path); image.loading = 'lazy'; image.alt = attachmentKinds[item.kind];
        image.title = `${ref} ${attachmentKinds[item.kind]} · ${item.absolute_path}`;
        const badge = el('span', 'attachment-ref is-static', ref);
        chip.append(image, badge);
        list.append(chip);
      }
      card.append(list);
    }
    const actions = el('div', 'actions');
    const deliver = button(row.sent_at ? '다시 전달' : '이 리뷰 전달', () => runSend({asset_ids: [row.asset_id], status: row.status, unsent_only: false}), 'quiet');
    deliver.dataset.send = ''; actions.append(deliver);
    if (!row.sent_at && pendingStatuses.has(row.status)) {
      actions.append(button('전달 완료로 표시', () => markSent({[row.asset_id]: row.updated_at}), 'quiet'));
    }
    card.append(actions);
    return card;
  }

  async function loadQueue() {
    const request = ++queueRequest, expected = revision;
    try {
      const data = await api(`/api/reviews?${new URLSearchParams({status: scope})}`);
      if (request !== queueRequest || !activeQueue()) return;
      setCounts(data, expected);
      rows = data.reviews;
      cards.replaceChildren(...rows.map(reviewCard));
      $('pending-empty').hidden = Boolean(rows.length);
      $('pending-text').value = JSON.stringify(rows, null, 2);
      controls();
    } catch (error) { if (request === queueRequest && activeQueue()) feedback(error.message, true); }
  }

  function clearCopy() { copied = null; preview.hidden = true; }

  function open(preferredMode = null) {
    const initialMode = preferredMode || (inboxCount > 0 ? 'inbox' : 'delivery');
    if (dialog.open) {
      if (!$('pending-queue').hidden) setMode(initialMode, true);
      return;
    }
    scope = 'pending'; rows = []; cards.replaceChildren();
    $('pending-count').textContent = '리뷰 확인 중…';
    $('pending-empty').hidden = true;
    select.replaceChildren(); select.hidden = true; $('ai-connection-dot').dataset.status = 'unreviewed';
    for (const filter of filters.children) pressed(filter, filter.dataset.status === scope);
    $('pending-title').textContent = 'AI 검토 · 전달';
    $('pending-queue').hidden = false; $('pending-feedback').textContent = '';
    $('pending-raw').open = false; $('pending-text').value = '';
    inbox.reset('all');
    clearCopy();
    dialog.showModal();
    setMode(initialMode, false);
    loadTargets();
    if (initialMode === 'inbox') inbox.loadList();
    else loadQueue();
  }

  function showPreview(title, {markdown, machine}) {
    if (dialog.open) return;
    $('pending-title').textContent = title;
    $('pending-queue').hidden = true;
    $('pending-raw').hidden = !machine; $('pending-raw').open = Boolean(machine);
    $('pending-text').value = machine ?? '';
    preview.value = markdown ?? ''; preview.hidden = !markdown;
    dialog.showModal();
    const field = markdown ? preview : $('pending-text'); field.focus(); field.select();
  }

  async function runSend(options, direct = false) {
    if (working) return;
    working = true; controls();
    let openFallback = false, failure;
    try {
      await beforeSend();
      const targetId = direct ? selected : select.value;
      const result = await api('/api/ai/send', jsonPost({...options, ...(targetId ? {target_id: targetId} : {})}));
      setCounts(result);
      if (result.sent_count) {
        clearCopy();
        feedback(`"${result.target_label}"로 리뷰 ${result.sent_count}건을 바로 전달했어요!`);
        if (activeQueue()) {
          if (mode === 'inbox') await inbox.loadList();
          else await loadQueue();
        }
      } else if (direct) openFallback = true;
      else feedback('새로 전달할 리뷰가 없어요.');
    } catch (error) {
      if (direct) { openFallback = true; failure = error.message; }
      else {
        feedback(error.message, true);
        if (activeQueue()) await loadTargets();
      }
    } finally {
      working = false; controls();
      if (openFallback) { open(inboxCount > 0 ? 'inbox' : 'delivery'); if (failure) feedback(failure, true); }
    }
  }

  async function markSent(versions) {
    if (working || !versions) return;
    working = true; controls();
    try {
      const result = await api('/api/ai/send', jsonPost({mark_sent: true, review_versions: versions}));
      setCounts(result); clearCopy();
      feedback(result.sent_count ? `리뷰 ${result.sent_count}건을 전달 완료로 표시했어요.` : '복사한 뒤 리뷰가 바뀌었어요. 최신 프롬프트를 다시 복사하세요.');
      if (activeQueue()) await loadQueue();
    } catch (error) { feedback(error.message, true); }
    finally { working = false; controls(); }
  }

  main.onclick = () => {
    if (inboxWaiting > 0) return open('inbox');
    if (inboxReviewed > 0 || count > 0) return runSend({status: 'actionable', unsent_only: true}, true);
    return open('delivery');
  };
  $('pending-open').onclick = () => open();
  $('pending-close').onclick = () => dialog.close();
  dialog.onclose = () => {
    if (dialog.open) return;
    queueRequest++; targetRequest++; clearCopy(); inbox.cancel();
    if (location.hash === '#inbox') history.replaceState(null, '', location.pathname + location.search);
  };
  modeTabs.onclick = event => {
    const choice = event.target.closest('button[data-mode]');
    if (!choice || choice.dataset.mode === mode || working) return;
    setMode(choice.dataset.mode, true);
  };
  refresh.onclick = loadTargets;
  select.onchange = () => {
    selected = select.value;
    $('ai-connection-dot').dataset.status = selected ? 'approved' : 'unreviewed';
    controls();
  };
  filters.onclick = event => {
    const key = event.target.closest('button')?.dataset.status;
    if (!key || key === scope || working) return;
    scope = key; rows = []; cards.replaceChildren(); $('pending-empty').hidden = true;
    for (const filter of filters.children) pressed(filter, filter.dataset.status === scope);
    clearCopy(); controls(); loadQueue();
  };
  send.onclick = () => runSend({status: scope, unsent_only: true});
  copyPrompt.onclick = async () => {
    clearCopy(); working = true; controls();
    try {
      await beforeSend();
      const result = await api('/api/ai/send', jsonPost({status: scope, unsent_only: scope === 'pending' && rows.some(row => !row.sent_at), dry_run: true}));
      if (!activeQueue() || !result.prompt) return;
      copied = result.review_versions;
      if (await copy(result.prompt, '프롬프트를 복사했어요.')) feedback('프롬프트를 복사했어요. 붙여넣은 후 전달 완료로 표시하세요.');
      else showCopyPreview(result.prompt);
    } catch (error) { feedback(error.message, true); }
    finally { working = false; controls(); }
  };
  mark.onclick = () => markSent(copied);
  $('pending-copy').onclick = () => copy($('pending-text').value, '리뷰 JSON을 복사했어요.');
  controls();
  return {setCounts, open, revision: () => revision, showPreview,
    // A sketch started from an inbox card was saved: reopen that card with the new #N in its note.
    returnSketch(assetId, ref) { inbox.queueRef(assetId, ref); open('inbox'); }};
}
