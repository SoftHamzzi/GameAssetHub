import {t as $t, text as $text, prop as $prop, attr as $attr, option as $option, live as $live,
  errorText, message, joined, bound, labelNode, number, dateFormat} from './i18n.js';
import {attachmentKinds} from './review-attachments.js';
import {optionRecommendation, requestPictures} from './review-round.js';
import {answerOptions, decisionText, noteText} from './review-result.js';
import {hubIcon, setIconButton} from './actions-menu.js';
import {afar} from './touch.js';
import {makeReviewQueue, queueRow} from './review-inbox.js';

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

/* The review mode: while it is on, the screen shows the requests, one of them on the stage, and its answer.
   `review` is what the page does for it: enter, leave(restore), show(row), empty(message), selected. */
export function makeAIDelivery({
  api, jsonPost, el, button, pressed, dot, fileURL, copy, notify, preference, statuses, review,
  beforeSend, countsChanged, openReviewPicture, currentPicture, hasDraft, onDismissed, onDelivered, onControls, mayChoose,
}) {
  // Until the library has opened its first file, a review opened on top would be closed again by it.
  let ready = false;
  const select = $('ai-target'), main = $('pending');
  const cards = $('pending-cards'), sentAnswer = $('review-sent'), preview = $('pending-preview');
  const deliveryCount = $('pending-count'), deliveryRetry = $('delivery-retry');
  const refresh = setIconButton($('ai-refresh'), 'refresh', $t('refresh_ai_connections'));
  // Both faces lie on top of each other, so the button is as wide as the longer one in either state.
  for (const [name, icon, label] of [['pending-open', 'inbox', $t('reviews_short')], ['pending-back', 'arrowLeft', $t('assets_short')]]) {
    const face = el('span', name);
    face.append(hubIcon(icon), el('span', '', label)); main.append(face);
  }
  let badgeCount = 0;
  function paintMain() {
    const badge = $('pending-badge'), back = Boolean(mode);
    main.toggleAttribute('data-back', back);
    badge.hidden = back || !badgeCount;
    $text(badge, number(badgeCount));
    const touchBadge = $('touch-badge');
    touchBadge.hidden = !badgeCount; $text(touchBadge, number(badgeCount));
    $prop(main, 'title', back ? $t('back_to_assets_esc') : $t('open_review_requests'));
    $attr(main, 'aria-label', back ? $t('back_to_assets') :
      badgeCount ? $t('pending', {p1: $t('open_review_requests'), p2: badgeCount}) : $t('open_review_requests'));
  }
  const leave = setIconButton($('pending-close'), 'close', $t('leave_review'), $t('leave_review_esc'));
  const tabs = $('mcp-tabs'), panel = $('mcp-panel'), mcpCopy = $('mcp-copy'), snippet = $('mcp-snippet');
  const modeTabs = $('ai-mode-tabs'), inboxPanelEl = $('ai-panel-inbox'), deliveryPanelEl = $('ai-panel-delivery');
  const settings = $('settings-menu'), settingsJson = $('settings-json'), jsonText = $('settings-json-text');
  const jsonCopy = $('settings-json-copy'), markdownText = $('settings-markdown'), settingsFeedback = $('settings-feedback');

  // 'inbox', 'delivery', or null outside the review mode.
  let mode = null, shownDelivery = null;
  let settingsRequest = 0;
  let revision = 0, deliveryRequest = 0, targetRequest = 0, targetsChecked = 0;
  let working = false, configs = {}, client = 'omp';
  let choices = [], remembered = null;
  try { remembered = JSON.parse(preference(targetPreference) ?? 'null'); }
  catch { /* Ignore an invalid saved preference. */ }

  function feedback(message, error = false, near = $('pending-feedback')) {
    $text(near, message);
    near.dataset.error = error;
    if (!mode && message) notify(message, error);
  }

  // The address keeps the mode and the request over a reload; what it had before stays behind it.
  function address() {
    const asset = mode === 'inbox' && queue.chosen();
    const hash = !mode ? '' : mode === 'delivery' ? '#delivered' : asset ? `#inbox=${encodeURIComponent(asset)}` : '#inbox';
    history.replaceState(history.state, '', location.pathname + location.search + hash);
  }

  function showCopyPreview(text) {
    preview.value = text;
    preview.hidden = false;
    preview.focus();
    preview.select();
  }

  function hideCopyPreview() { preview.hidden = true; }

  // The AI session a delivery goes to; none while the sessions are being checked.
  const currentTarget = () => refresh.disabled ? '' : select.value;

  function postReview(body) {
    return api('/api/review', jsonPost(body), headers => setCounts({
      unsent_count: Number(headers.get('X-Asset-Hub-Unsent-Count')),
      badge_count: Number(headers.get('X-Asset-Hub-Badge-Count')),
    }));
  }

  // One path for Save and Save and deliver. `save` stores the form; it is null when nothing is unsaved
  // and the stored answer only needs delivering. `line` is where the form reports.
  async function submitReview({assetId, name, andSend, save, line}) {
    if (working) return;
    working = true; controls();
    let saved = null, ok = false, outcome;
    try {
      await beforeSend();
      if (save) saved = await save();
      if (andSend) {
        feedback($t('delivering_saved_review'), false, line());
        const targetId = currentTarget();
        const result = await api('/api/ai/send', jsonPost({
          status: 'actionable',
          asset_ids: [assetId],
          unsent_only: false,
          ...(targetId ? {target_id: targetId} : {}),
        }));
        setCounts(result);
        if (result.sent_count) await onDelivered();
        outcome = result.sent_count ? $t('sent_the_review_for_to', {p1: result.target_label, p2: name})
          : result.mode === 'no_target' ? $t('saved_but_no_ai_session_is_available')
          : $t('there_are_no_completed_reviews_to_send');
        if (saved?.warning) outcome = joined([outcome, message(saved.warning)], '\n');
        const failed = !result.sent_count || Boolean(saved?.warning);
        feedback(outcome, failed, line());
        if (mode) { feedback(outcome, failed); notify(outcome, failed); }
      }
      ok = true;
    } catch (error) {
      feedback(errorText(error), true, line());
    } finally {
      try { if (mode === 'inbox' && (ok || saved)) await advance(assetId, ok, outcome); }
      finally { working = false; controls(); }
    }
  }

  // Once nothing waits any more, the message says so.
  async function advance(assetId, ok, outcome) {
    const done = ok && queue.chosen() === assetId && !hasDraft(assetId);
    if (!await queue.loadList({answered: done})) return;
    const text = joined([outcome ?? $t('review_saved'), $t('all_requests_answered')], ' ');
    feedback(text); notify(text);
  }

  const queue = makeReviewQueue({
    api, jsonPost, el, button, pressed, fileURL, copy, beforeSend, onDelivered, onDismissed, hasDraft, statuses,
    getTarget: currentTarget,
    isOpen: () => mode === 'inbox', mayChoose,
    onChoose(row) { showing(true); address(); review.show(row); },
    onEmpty(text) { showing(false); address(); review.empty(text); },
    onCounts: data => setCounts(data),
    feedback, showCopyPreview,
    hideCopyPreview,
    isWorking: () => working,
    setWorking: value => { working = value; },
    syncControls: () => controls(),
  });

  function setCounts(data, expected = revision) {
    if (expected !== revision) return;
    revision++;
    const count = Number(data.unsent_count) || 0;
    badgeCount = Number(data.badge_count) || 0;
    paintMain();
    countsChanged(count);
  }

  function controls() {
    main.disabled = working || !ready;
    select.disabled = working || refresh.disabled || !choices.length;
    for (const item of cards.querySelectorAll('.queue-send')) item.disabled = select.disabled || !select.value;
    queue.updateControls();
    onControls();
  }

  // Whether the stage and the answer column have something of this list to show.
  function showing(something) { $('workspace').dataset.review = something ? mode : 'empty'; }

  function setMode(nextMode) {
    mode = nextMode;
    for (const tab of modeTabs.children) {
      const active = tab.dataset.mode === mode;
      tab.setAttribute('aria-selected', active);
      tab.tabIndex = active ? 0 : -1;
    }
    inboxPanelEl.hidden = mode !== 'inbox';
    deliveryPanelEl.hidden = mode !== 'delivery';
    $('inbox-actions').hidden = mode !== 'inbox';
    queue.cancel(); deliveryRequest++; shownDelivery = null;
    $text($('pending-feedback'), '');
    address();
    if (mode === 'inbox') queue.loadList();
    else loadDeliveries();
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

    if (!afar) api('/api/ai/mcp-config').then(data => {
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

  // The inspector offers delivery outside the review mode too, so keep the session list reasonably fresh for it.
  function ensureTargets() {
    if (!refresh.disabled && Date.now() - targetsChecked > 15000) loadTargets();
  }

  async function loadTargets() {
    const request = ++targetRequest, expected = revision;
    targetsChecked = Date.now();
    refresh.disabled = true;
    const message = $('ai-connection-message');
    message.hidden = false;
    message.dataset.error = false;
    $text(message, $t('checking_ai_connection'));
    controls();
    try {
      const data = await api('/api/ai/status', {signal: AbortSignal.timeout(10000)});
      if (request !== targetRequest) return;
      setCounts(data, expected); renderTargets(data);
    } catch {
      if (request !== targetRequest) return;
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
    const card = el('article', 'sent-answer'), head = el('div', 'sent-answer-head');
    const state = el('span', 'handoff-status');
    const statusDot = dot(row.status);
    const when = new Date(row.sent_at);
    const time = el('time', '', deliveryTime.format(when));
    time.dateTime = row.sent_at;
    state.append(statusDot, labelNode($live(() => `${bound(statusDot, 'title')} · `)), time);
    const name = el('strong', '', row.path); $prop(name, 'title', row.asset_id); head.append(name, state);
    card.append(head);
    const choice = row.choice, files = row.request_files;
    const view = requestPictures({el, button, fileURL, current: currentPicture,
      open: (path, caption) => openReviewPicture(row.asset_id, files[0]?.path, path, caption)}, files);
    const request = view.request({summary: row.request_summary, question: choice?.question});
    if (request) card.append(request);
    if (choice) {
      const answer = el('div', 'handoff-notes');
      const notes = choice.option_notes ?? {};
      if (choice.options.length) answer.append(el('strong', '', decisionText(row.status, choice.options, choice.picked)));
      for (const {key, label, hub} of answerOptions(choice.options, choice.picked)) {
        const selected = choice.picked.includes(key), recommended = choice.recommended.includes(key);
        const note = Object.hasOwn(notes, key) ? notes[key] : '';
        const line = (hub ? el : view.text)('p', '', label);
        line.append(labelNode($live(() => ` (${selected ? $t('selected') : $t('not_selected')})`)));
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
    if (row.note) card.append(el('p', 'handoff-notes', noteText(row.status, row.note)));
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
    return card;
  }

  const deliveryKey = row => `${row.asset_id}\0${row.sent_at}`;
  function showDelivery(row) {
    shownDelivery = deliveryKey(row);
    for (const node of cards.children) pressed(node.querySelector('.queue-open'), node.dataset.delivery === shownDelivery);
    sentAnswer.replaceChildren(reviewCard(row));
    sentAnswer.scrollTop = 0;
    showing(true);
    review.show(row);
  }

  function deliveryRow(row) {
    const name = row.path.split('/').at(-1), actions = [];
    if (row.resend) actions.push(setIconButton(button('', () => resend(row), 'quiet queue-send'), 'repeat', $t('send_again')));
    const node = queueRow({el, button, pressed, fileURL}, {id: row.asset_id, name, path: row.path,
      picture: row.request_files[0]?.path, line: row.choice?.question || row.request_summary,
      state: decisionText(row.status, row.choice?.options ?? [], row.choice?.picked ?? [], statuses), at: row.sent_at,
      chosen: deliveryKey(row) === shownDelivery, choose: () => showDelivery(row), actions});
    node.dataset.delivery = deliveryKey(row);
    return node;
  }

  async function loadDeliveries() {
    const request = ++deliveryRequest, expected = revision;
    const current = () => request === deliveryRequest && mode === 'delivery';
    deliveryRetry.hidden = true;
    deliveryCount.dataset.error = false;
    if (!cards.children.length) $text(deliveryCount, $t('loading_delivery_history'));
    try {
      const data = await api('/api/review-deliveries', {signal: AbortSignal.timeout(10000)});
      if (!current()) return;
      setCounts(data, expected);
      const rows = data.reviews;
      cards.replaceChildren(...rows.map(deliveryRow));
      $text(deliveryCount, rows.length ? $t('delivered', {p1: rows.length}) : '');
      controls();
      if (rows.some(row => deliveryKey(row) === shownDelivery)) return;
      if (rows.length) { if (mayChoose()) showDelivery(rows[0]); }
      else { showing(false); review.empty($t('no_delivered_reviews')); }
    } catch {
      if (!current()) return;
      cards.replaceChildren();
      deliveryCount.dataset.error = true;
      $text(deliveryCount, $t('delivery_history_load_failed'));
      deliveryRetry.hidden = false;
    }
  }

  // `id` is the request to show; without one, the asset already on screen if it has one.
  function open(nextMode = 'inbox', id = null) {
    queue.want(id, mode ? null : review.selected());
    if (!mode) {
      showing(false);
      review.enter();
      loadTargets();
    }
    setMode(nextMode);
    paintMain();
  }

  // `restore` returns to the place he came from; without it something else already goes on the screen.
  function close(restore = true) {
    if (!mode) return;
    mode = null;
    queue.cancel(); deliveryRequest++;
    paintMain();
    address();
    review.leave(restore);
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

  async function resend(row) {
    if (working) return;
    working = true; controls();
    feedback($t('resending_review'));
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
      if (mode === 'delivery') await loadDeliveries();
    } catch (error) {
      feedback($t('resend_failed', {p1: errorText(error)}), true);
      if (mode) await loadTargets();
    } finally { working = false; controls(); }
  }

  main.onclick = () => mode ? close() : open();
  leave.onclick = () => close();
  modeTabs.onclick = event => {
    const choice = event.target.closest('button[data-mode]');
    if (!choice || choice.dataset.mode === mode || working) return;
    setMode(choice.dataset.mode);
  };
  modeTabs.onkeydown = event => {
    if (working || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const next = event.key === 'Home' ? 'inbox' : event.key === 'End' ? 'delivery'
      : mode === 'inbox' ? 'delivery' : 'inbox';
    if (next !== mode) setMode(next);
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
  return {setCounts, open, close, ready() { ready = true; controls(); }, revision: () => revision, showPreview, postReview, submitReview, ensureTargets,
    working: () => working, hasTarget: () => Boolean(currentTarget()), paintDrafts: queue.paintDrafts,
    delivered: () => mode === 'delivery',
    // Another window or the AI changed the reviews: the open list follows.
    refreshList: () => !mode || working ? null : mode === 'inbox' ? queue.loadList() : loadDeliveries()};
}
