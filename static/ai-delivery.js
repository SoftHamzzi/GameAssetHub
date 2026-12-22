import {t as $t, text as $text, prop as $prop, attr as $attr, option as $option, live as $live,
  errorText, bound, labelNode, number, dateFormat} from './i18n.js';
import {attachmentKinds} from './review-attachments.js';
import {optionRecommendation} from './review-round.js';
import {setIconButton} from './actions-menu.js';
import {makeInboxPanel} from './review-inbox.js';

const $ = id => document.getElementById(id);
const clients = {
  omp: ['omp', '.omp/mcp.json'], claude: ['Claude Code', '.mcp.json'],
  codex: ['Codex', '~/.codex/config.toml'], cursor: ['Cursor', '.cursor/mcp.json'],
};
const targetPreference = 'asset-hub-ai-target';
const deliveryTime = dateFormat({dateStyle: 'medium', timeStyle: 'short'});

function targetIdentity(target) {
  const windowsPath = /^(?:[a-z]:|\\\\)/i.test(target.cwd);
  const cwd = windowsPath ? target.cwd.replaceAll('\\', '/').toLowerCase() : target.cwd;
  const executable = target.program.split(/[\\/]/).at(-1);
  const program = windowsPath ? executable.toLowerCase().replace(/\.exe$/, '') : executable;
  return JSON.stringify([target.provider, cwd, target.session, target.tab, program]);
}

function rememberedTarget(choices, remembered) {
  if (!remembered) return;
  let match;
  let ambiguous = false;
  for (const target of choices) {
    if (!target.can_send || targetIdentity(target) !== remembered.identity) continue;
    if (target.id === remembered.id) return target;
    if (match) ambiguous = true;
    match = target;
  }
  return ambiguous ? undefined : match;
}

export function makeAIDelivery({
  api, jsonPost, el, button, pressed, dot, fileURL, copy, notify, preference,
  beforeSend, countsChanged, jumpToAsset, openReviewPicture, currentPicture, revealInspector, openEditor, onReviewSaved, onDelivered,
  uploadAttachment, removeAttachment, openAttachments, dropZone,
}) {
  const dialog = $('pending-dialog'), select = $('ai-target');
  const main = $('pending');
  const cards = $('pending-cards'), preview = $('pending-preview');
  const deliveryCount = $('pending-count'), deliveryRetry = $('delivery-retry');
  const refresh = setIconButton($('ai-refresh'), 'refresh', $t('refresh_ai_connections'));
  const close = setIconButton($('pending-close'), 'close', $t('close_delivery_box'));
  const tabs = $('mcp-tabs'), panel = $('mcp-panel'), mcpCopy = $('mcp-copy'), snippet = $('mcp-snippet');
  const modeTabs = $('ai-mode-tabs'), inboxPanelEl = $('ai-panel-inbox'), deliveryPanelEl = $('ai-panel-delivery');
  const settings = $('settings-menu'), settingsJson = $('settings-json'), jsonText = $('settings-json-text');
  const jsonCopy = $('settings-json-copy'), markdownText = $('settings-markdown'), settingsFeedback = $('settings-feedback');

  let mode = null;
  let settingsRequest = 0;
  let revision = 0, deliveryRequest = 0, targetRequest = 0;
  let working = false, configs = {}, client = 'omp';
  let choices = [], remembered = null;
  try { remembered = JSON.parse(preference(targetPreference) ?? 'null'); }
  catch { /* Ignore an invalid saved preference. */ }

  function activeQueue() { return dialog.open; }

  function feedback(message, error = false, near = $('pending-feedback')) {
    if (activeQueue()) {
      $text(near, message);
      near.dataset.error = error;
    } else if (message) notify(message, error);
  }

  function showCopyPreview(text) {
    preview.value = text;
    preview.hidden = false;
    preview.focus();
    preview.select();
  }

  function hideCopyPreview() { preview.hidden = true; }

  const inbox = makeInboxPanel({
    api, jsonPost, el, button, pressed, fileURL, copy,
    beforeSend, jumpToAsset, openReviewPicture, currentPicture, dock, openEditor, onReviewSaved, onDelivered,
    uploadAttachment, removeAttachment, openAttachments, dropZone,
    getTarget: () => refresh.disabled ? '' : select.value,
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
    const count = Number(data.unsent_count) || 0;
    const badgeCount = Number(data.badge_count) || 0;

    const badge = $('pending-badge');
    badge.hidden = !badgeCount;
    $text(badge, number(badgeCount));

    $attr(main, 'aria-label', badgeCount ? $t('pending', {p1: $t('ai_review_and_delivery'), p2: badgeCount}) : $t('ai_review_and_delivery'));
    countsChanged(count);
  }

  function controls() {
    main.disabled = working;
    select.disabled = working || refresh.disabled || !choices.length;
    for (const item of cards.querySelectorAll('button')) item.disabled = select.disabled || !select.value;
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
    inbox.clearCopy();
    $text($('pending-feedback'), '');
    if (load && activeQueue()) {
      if (mode === 'inbox') inbox.loadList();
      else loadDeliveries();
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
    $text($('mcp-location'), clients[client][1]);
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
  function settingsStatus(message) {
    $text(settingsFeedback, message);
    settingsFeedback.hidden = !message;
  }

  async function copySetting(field, message) {
    const copied = await copy(field.value, message);
    settingsStatus(copied ? message : $t('copy_the_selected_text_manually'));
    if (!copied) { field.focus(); field.select(); }
  }
  mcpCopy.onclick = () => copySetting(snippet, $t('mcp_settings_copied'));
  jsonCopy.onclick = () => copySetting(jsonText, $t('review_json_copied'));

  settings.onbeforetoggle = event => {
    const request = ++settingsRequest;
    if (event.newState !== 'open') return;
    const current = () => request === settingsRequest;
    $('mcp-setup').open = settingsJson.open = false;
    $('settings-markdown-label').hidden = true;
    markdownText.value = jsonText.value = ''; jsonCopy.disabled = true;
    configs = {}; showClient(client);
    settingsStatus('');

    api('/api/ai/mcp-config').then(data => {
      if (current()) { configs = data; showClient(client); }
    }).catch(error => { if (current()) settingsStatus(errorText(error)); });
    api('/api/reviews?status=all').then(data => {
      if (!current() || jsonText.value) return;
      jsonText.value = JSON.stringify(data.reviews, null, 2);
      jsonCopy.disabled = false;
    }).catch(error => { if (current()) settingsStatus(errorText(error)); });
  };

  function renderTargets(data) {
    choices = data.targets.filter(target => target.can_send);
    const recommended = choices.find(target => target.id === data.recommended_id);
    select.replaceChildren($option('', $t('choose_an_ai_session')), ...choices.map(target => {
      const context = [target.session, target.tab].filter(Boolean).join(' / ');
      const option = $option(target.id, $live(() => `${target.label}${context ? ` · ${context}` : ''}${target === recommended ? $t('recommended') : ''}`));
      $prop(option, 'title', target.cwd); return option;
    }));
    select.value = (rememberedTarget(choices, remembered) ?? recommended)?.id ?? '';
    const message = $('ai-connection-message');
    message.hidden = Boolean(choices.length);
    $text(message, choices.length ? '' : $t('no_ai_connected_copy'));
    $('ai-connection-dot').dataset.status = select.value ? 'approved' : 'unreviewed';
    controls();
  }

  async function loadTargets() {
    const request = ++targetRequest, expected = revision;
    refresh.disabled = true;
    const message = $('ai-connection-message');
    message.hidden = false;
    message.dataset.error = false;
    $text(message, $t('checking_ai_connection'));
    controls();
    try {
      const data = await api('/api/ai/status', {signal: AbortSignal.timeout(10000)});
      if (request !== targetRequest || !activeQueue()) return;
      setCounts(data, expected); renderTargets(data);
    } catch {
      if (request !== targetRequest || !activeQueue()) return;
      choices = [];
      select.replaceChildren($option('', $t('choose_an_ai_session')));
      $('ai-connection-dot').dataset.status = 'unreviewed';
      message.dataset.error = true;
      $text(message, $t('ai_connection_check_failed'));
    } finally {
      if (request === targetRequest) { refresh.disabled = false; controls(); }
    }
  }

  function reviewCard(row) {
    const card = el('article', 'handoff-card'), head = el('div', 'handoff-card-head');
    const state = el('span', 'handoff-status');
    const statusDot = dot(row.status);
    const when = new Date(row.sent_at);
    const time = el('time', '', deliveryTime.format(when));
    time.dateTime = row.sent_at;
    state.append(statusDot, labelNode($live(() => `${bound(statusDot, 'title')} · `)), time);
    const name = el('strong', '', row.path); $prop(name, 'title', row.asset_id); head.append(name, state);
    card.append(head);
    const choice = row.choice;
    if (choice) {
      const answer = el('div', 'handoff-notes');
      if (choice.question) answer.append(el('p', '', choice.question));
      const notes = choice.option_notes ?? {};
      for (const {key, label} of choice.options) {
        const selected = choice.picked.includes(key), recommended = choice.recommended.includes(key);
        const note = Object.hasOwn(notes, key) ? notes[key] : '';
        const line = el('p', '', $live(() => `${label} (${selected ? $t('selected') : $t('not_selected')})`));
        if (recommended) line.append(optionRecommendation(el));
        if (note) line.append(`: ${note}`);
        answer.append(line);
      }
      if (choice.other || choice.other_checked) {
        answer.append(el('p', '', $t('other_selected', {p1: choice.other ? `: ${choice.other}` : ''})));
      }
      if (choice.reason) answer.append(el('p', '', $t('reason', {p1: choice.reason})));
      if (answer.childElementCount) card.append(answer);
    }
    if (row.note) card.append(el('p', 'handoff-notes', row.note));
    if (row.attachments.length) {
      const list = el('div', 'handoff-thumbs');
      for (const [index, item] of row.attachments.entries()) {
        const ref = item.ref || `#${index + 1}`;
        const chip = el('div', 'attachment-chip');
        const image = el('img'); image.src = fileURL(item.path); image.loading = 'lazy'; $prop(image, 'alt', attachmentKinds[item.kind]);
        $prop(image, 'title', $live(() => `${ref} ${attachmentKinds[item.kind]} · ${item.absolute_path}`));
        const badge = el('span', 'attachment-ref is-static', ref);
        chip.append(image, badge);
        list.append(chip);
      }
      card.append(list);
    }
    if (row.resend) {
      const actions = el('div', 'actions');
      const result = el('p', 'ai-action-result'); result.role = 'status';
      actions.append(setIconButton(button('', () => resend(row, result), 'quiet'), 'repeat', $t('send_again')), result);
      card.append(actions);
    }
    return card;
  }

  async function loadDeliveries() {
    const request = ++deliveryRequest, expected = revision;
    const current = () => request === deliveryRequest && activeQueue() && mode === 'delivery';
    deliveryRetry.hidden = true;
    deliveryCount.dataset.error = false;
    $text(deliveryCount, $t('loading_delivery_history'));
    cards.replaceChildren();
    try {
      const data = await api('/api/review-deliveries', {signal: AbortSignal.timeout(10000)});
      if (!current()) return;
      setCounts(data, expected);
      cards.replaceChildren(...data.reviews.map(reviewCard));
      $text(deliveryCount, data.reviews.length ? $t('delivered', {p1: data.reviews.length}) : $t('no_delivered_reviews'));
      controls();
    } catch {
      if (!current()) return;
      deliveryCount.dataset.error = true;
      $text(deliveryCount, $t('delivery_history_load_failed'));
      deliveryRetry.hidden = false;
    }
  }

  function open(preferredMode = null) {
    const initialMode = preferredMode || 'inbox';
    if (dialog.open) {
      setMode(initialMode, true);
      return;
    }
    choices = [];
    select.replaceChildren($option('', $t('choose_an_ai_session')));
    $('ai-connection-dot').dataset.status = 'unreviewed';
    $text($('pending-feedback'), '');
    inbox.reset();
    delete dialog.dataset.docked;
    dialog.showModal();
    setMode(initialMode, false);
    loadTargets();
    if (initialMode === 'inbox') inbox.loadList();
    else loadDeliveries();
  }

  function dock() {
    revealInspector();
    if (dialog.dataset.docked !== undefined) return;
    const focus = document.activeElement;
    dialog.close();
    $('inspector').append(dialog);
    dialog.dataset.docked = '';
    dialog.show();
    if (focus && dialog.contains(focus)) focus.focus({preventScroll: true});
  }

  function showPreview({markdown, machine}) {
    settings.showPopover();
    settingsJson.open = true;
    jsonText.value = machine; jsonCopy.disabled = false;
    markdownText.value = markdown ?? '';
    $('settings-markdown-label').hidden = !markdown;
    const field = markdown ? markdownText : jsonText;
    field.focus(); field.select();
  }

  async function resend(row, note) {
    if (working) return;
    working = true; controls();
    feedback($t('resending_review'), false, note);
    try {
      await beforeSend();
      const targetId = select.value;
      const result = await api('/api/ai/send', jsonPost({
        asset_ids: [row.asset_id], status: 'all', unsent_only: false, resend_at: row.sent_at, target_id: targetId,
      }));
      setCounts(result);
      if (result.sent_count) {
        await onDelivered();
        feedback($t('review_sent_again_to', {p1: result.target_label}));
      } else feedback($t('this_reviews_status_has_changed'));
      if (activeQueue()) await loadDeliveries();
    } catch (error) {
      feedback($t('resend_failed', {p1: errorText(error)}), true, note);
      if (activeQueue()) await loadTargets();
    } finally { working = false; controls(); }
  }

  main.onclick = () => open();
  close.onclick = () => dialog.close();
  dialog.onclose = () => {
    if (dialog.open) return;
    deliveryRequest++; targetRequest++; inbox.cancel();
    if (location.hash === '#inbox') history.replaceState(null, '', location.pathname + location.search);
  };
  modeTabs.onclick = event => {
    const choice = event.target.closest('button[data-mode]');
    if (!choice || choice.dataset.mode === mode || working) return;
    setMode(choice.dataset.mode, true);
  };
  modeTabs.onkeydown = event => {
    if (working || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const next = event.key === 'Home' ? 'inbox' : event.key === 'End' ? 'delivery'
      : mode === 'inbox' ? 'delivery' : 'inbox';
    if (next !== mode) setMode(next, true);
    $(`ai-tab-${next}`).focus();
  };
  refresh.onclick = loadTargets;
  deliveryRetry.onclick = loadDeliveries;
  select.onchange = () => {
    const target = choices.find(item => item.id === select.value);
    if (target) {
      remembered = {id: target.id, identity: targetIdentity(target)};
      preference(targetPreference, JSON.stringify(remembered));
    }
    $('ai-connection-dot').dataset.status = target ? 'approved' : 'unreviewed';
    controls();
  };
  controls();
  return {setCounts, open, revision: () => revision, showPreview, busy: () => working || inbox.hasDraft(),
    refreshInbox: () => activeQueue() && mode === 'inbox' && !working && !inbox.hasDraft() ? inbox.loadList() : null,
    // A sketch started from an inbox card was saved: reopen that card with the new #N in its note.
    returnSketch(assetId, ref) { inbox.queueRef(assetId, ref); open('inbox'); }};
}
