import {t as $t, text as $text, prop as $prop, attr as $attr, option as $option, live as $live,
  errorText, message, joined, bound, labelNode, number, dateFormat} from './i18n.js';
import {attachmentKinds} from './review-attachments.js';
import {draftNote} from './review-drafts.js';
import {optionRecommendation, requestPictures} from './review-round.js';
import {answerOptions, decisionText, noteText, questionAnswer} from './review-result.js';
import {hubIcon, setIconButton} from './actions-menu.js';
import {afar} from './touch.js';
import {listTrouble, makeReviewQueue, queueRow} from './review-inbox.js';

const $ = id => document.getElementById(id);
const clients = {
  omp: ['omp', '.omp/mcp.json'], addon: [$t('omp_addon'), '.omp/extensions/game-asset-hub.js'], claude: ['Claude Code', '.mcp.json'],
  codex: ['Codex', '~/.codex/config.toml'], cursor: ['Cursor', '.cursor/mcp.json'],
};
const targetPreference = 'asset-hub-ai-target';
const isQuestion = id => id.startsWith('question:');
const deliveryTime = dateFormat({dateStyle: 'medium', timeStyle: 'short'});
// Seconds until the AI sessions are asked for again after a check that brought no full answer.
const retryWaits = [2, 5, 10, 20, 40, 60];
const receiptText = {sending: 'sending_now', unknown: 'delivery_unknown', sent: 'ai_has_not_confirmed',
  acknowledged: 'received_by_ai', handled: 'completed'};

function targetIdentity(target) {
  const windowsPath = /^(?:[a-z]:|\\\\)/i.test(target.cwd);
  const cwd = windowsPath ? target.cwd.replaceAll('\\', '/').toLowerCase() : target.cwd;
  const executable = target.program.split(/[\\/]/).at(-1);
  const program = windowsPath ? executable.toLowerCase().replace(/\.exe$/, '') : executable;
  return JSON.stringify([target.provider, cwd, target.session, target.tab, program]);
}

// While Tern has not said what runs in a session, now or when it was chosen, only its id is known. The same terminal may
// run another AI by now, so that is enough only while the choice stands on this page.
const byIdAlone = (target, remembered) => target.id === remembered.id && (target.unknown || !remembered.identity);

// A session proven to run the same AI comes before a terminal of which only the id is the same: Tern may have moved it.
function rememberedTarget(choices, remembered, standing) {
  const same = choices.filter(target => !target.unknown && targetIdentity(target) === remembered.identity);
  const proven = same.find(target => target.id === remembered.id) ?? (same.length === 1 ? same[0] : undefined);
  return proven ?? (standing ? choices.find(target => byIdAlone(target, remembered)) : undefined);
}

/* The review mode: while it is on, the screen shows the requests, one of them on the stage, and its answer.
   `review` is what the page does for it: enter, leave(restore), show(row), empty(message), selected.
   `questionsOnly` is the page of the questions in words: its lists hold only those, and it is never left. */
export function makeAIDelivery({
  questionsOnly, api, connection, jsonPost, el, button, pressed, dot, fileURL, copy, notify, preference, statuses, review,
  beforeSend, countsChanged, openReviewPicture, currentPicture, drafts, onDismissed, onDelivered, onControls, mayChoose,
}) {
  // Until the library has opened its first file, a review opened on top would be closed again by it.
  let ready = false;
  const part = questionsOnly ? '?of=questions' : '', word = (review, question) => questionsOnly ? question : review;
  if (questionsOnly) $text($('ai-tab-inbox'), $t('questions_to_answer'));
  const select = $('ai-target'), main = $('pending');
  const cards = $('pending-cards'), sentAnswer = $('review-sent'), preview = $('pending-preview');
  const deliveryCount = $('pending-count'), deliveryRetry = $('delivery-retry');
  const refresh = setIconButton($('ai-refresh'), 'refresh', $t('refresh_ai_connections'));
  // Both faces lie on top of each other, so the button is as wide as the longer one in either state.
  for (const [name, icon, label] of [['pending-open', 'inbox', $t('reviews_short')], ['pending-back', 'arrowLeft', $t('assets_short')]]) {
    const face = el('span', name);
    face.append(hubIcon(icon), el('span', '', label)); main.append(face);
  }
  // `late` holds the answers the user is told about, each with its guard: what the badge counts, Send all again sends.
  let badgeCount = 0, late = {};
  function paintMain() {
    const overdueCount = Object.keys(late).length;
    const badge = $('pending-badge'), back = Boolean(mode);
    main.toggleAttribute('data-back', back);
    badge.hidden = back || !badgeCount;
    $text(badge, number(badgeCount));
    const touchBadge = $('touch-badge');
    touchBadge.hidden = !badgeCount; $text(touchBadge, number(badgeCount));
    const withOverdue = words => overdueCount ? joined([words, $t('answers_ai_has_not_confirmed', {p1: overdueCount})], ' · ') : words;
    $prop(main, 'title', back ? $t('back_to_assets_esc') : withOverdue($t('open_review_requests')));
    $attr(main, 'aria-label', back ? $t('back_to_assets') : withOverdue(
      badgeCount ? $t('pending', {p1: $t('open_review_requests'), p2: badgeCount}) : $t('open_review_requests')));
  }
  const overdue = $('overdue'), overdueSend = $('overdue-send');
  overdueSend.prepend(hubIcon('repeat'));
  const leave = setIconButton($('pending-close'), 'close', $t('leave_review'), $t('leave_review_esc'));
  const tabs = $('mcp-tabs'), panel = $('mcp-panel'), mcpCopy = $('mcp-copy'), snippet = $('mcp-snippet');
  const modeTabs = $('ai-mode-tabs'), inboxPanelEl = $('ai-panel-inbox'), deliveryPanelEl = $('ai-panel-delivery');
  const settings = $('settings-menu'), settingsJson = $('settings-json'), jsonText = $('settings-json-text');
  const jsonCopy = $('settings-json-copy'), markdownText = $('settings-markdown'), settingsFeedback = $('settings-feedback');

  // 'inbox', 'delivery', or null outside the review mode.
  let mode = null, shownDelivery = null, shownDrafts = null, delivered = [], listedLate = '{}';
  let settingsRequest = 0;
  let revision = 0, deliveryRequest = 0, targetRequest = 0, targetsChecked = 0;
  let working = false, configs = {}, client = 'omp';
  let choices = [], recommendedId = null, shownTargets = null, remembered = null;
  // The destination on this page is the user's own choice. From then on nothing else takes its place by itself.
  let standing = false;
  // The page had to ask what runs in the remembered session. From then on only a proof or the user picks a destination.
  let asked = false;
  // Checks in a row in which Tern left something open, and the wait for the next one.
  let missedChecks = 0, retryTimer;
  // Whether Tern has named every open session, so that one it did not name is closed.
  let allNamed = false;
  // The sessions the user picked, each for one round of a question, as the next one may come from another session, or for
  // one answer that is sent again.
  const picked = new Map(), destinations = new Set();
  const reading = {deliveries: connection.reader(), targets: connection.reader()};
  try { remembered = JSON.parse(preference(targetPreference) ?? 'null'); }
  catch { /* Ignore an invalid saved preference. */ }

  function feedback(message, error = false, near = $('pending-feedback')) {
    $text(near, message);
    near.dataset.error = error;
    if (!mode && message) notify(message, error);
  }

  // The address keeps the mode and the request over a reload; what it had before stays behind it.
  function address() {
    const asset = mode === 'inbox' && queue.link();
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

  // The AI session a delivery goes to. The hub asks Tern about it again before it sends.
  const currentTarget = () => select.value;
  // The guard ends with the state: a confirmation changes nothing about where the answer goes, another delivery does.
  const placeOf = ({asset_id: id, round, round_state: state, resend: again, guard}) =>
    `${id} ${again ? guard.slice(0, guard.lastIndexOf('/')) : round ?? state.round}`;

  /* Where one answer goes. This is the only place that decides it: what the page shows about it and what it sends both
     come from here. `to` is '' when it has nowhere to go, and null when the hub looks it up: the page does not know who
     asked, or the answer goes again to the session that got it last. `home` is the session it goes to unless the user
     picks another one. `lost` says why the user has to choose. */
  function recipient(row) {
    const {resend: again} = row;
    if (!again && !isQuestion(row.asset_id)) return {to: currentTarget(), lost: null};
    const own = picked.get(placeOf(row)), home = (again ? row.target?.id : row.question?.requester_id) ?? null, to = own?.id ?? home;
    const target = choices.find(choice => choice.id === to), moved = Boolean(own) && to !== home;
    return {to: again && !moved ? null : to, own: moved, home, name: again ? row.target?.label : row.question?.asker, label: target?.label ?? own?.label,
      lost: !to ? again ? 'receiver_unknown' : 'asker_unknown' : target || !allNamed ? null
        : own ? 'chosen_ai_is_gone' : again ? 'receiver_closed' : 'asker_closed'};
  }
  // The answers by where they go, each way with the names of its `ids`.
  function route(rows) {
    const ways = new Map();
    for (const row of rows) {
      const goal = recipient(row);
      if (ways.has(goal.to)) ways.get(goal.to).ids.push(row.asset_id); else ways.set(goal.to, {...goal, ids: [row.asset_id]});
    }
    return [...ways.values()];
  }
  const sendable = rows => rows.some(row => recipient(row).to !== '');

  /* Where these answers go: one quiet line that opens the list of sessions. The list is open by itself when nobody is
     there to take them. `rows` are questions that were asked together, of which one that was asked again may still go its
     own way, or one answer that can be sent again. */
  function destinationPicker(rows) {
    const node = el('div', 'question-target');
    const list = el('select'), line = button('', () => { list.hidden = false; list.focus(); }, 'question-target-line');
    let shown;
    list.hidden = true;
    $attr(list, 'aria-label', $t('answer_destination'));
    list.onchange = () => {
      const target = choices.find(choice => choice.id === list.value), lost = rows.filter(row => recipient(row).lost);
      // While some have nowhere to go, the choice is for those: the others keep their way.
      for (const row of lost.length ? lost : rows) {
        if (target) picked.set(placeOf(row), {id: target.id, label: target.label}); else picked.delete(placeOf(row));
      }
      paint();
    };
    function paint() {
      const ways = route(rows), split = ways.length > 1, [{own, to}] = ways, {home: first, name} = recipient(rows[0]);
      const lost = ways.filter(way => way.lost), going = ways.filter(way => !way.lost);
      const home = first && (own || !lost.length);
      const next = JSON.stringify([choices.map(({id, label, session, tab}) => [id, label, session, tab]), home, split]);
      if (next !== shown) {
        shown = next;
        list.replaceChildren(
          $option('', !home ? $t('choose_an_ai_session') : rows[0].resend ? $t('the_last_receiver', {p1: name}) : name && !split ? $t('the_session_that_asked', {p1: name}) : $t('the_ai_that_asked')),
          ...choices.filter(target => split || target.id !== first).map(target =>
            $option(target.id, [target.label, target.session, target.tab].filter(Boolean).join(' · '))));
      }
      // With several of them none is the picked one, so each can be picked for all. One that is gone is not in the list.
      if (split || own && lost.length) list.selectedIndex = -1; else list.value = own ? to : '';
      if (lost.length) list.hidden = false;
      node.toggleAttribute('data-lost', lost.length > 0);
      const named = way => (split || way.own ? way.label : null) ?? way.name;
      const parts = [...new Set(lost.map(way => way.lost))].map(key => $t(key));
      if (going.length) {
        parts.push(!split && !named(going[0]) ? $t('goes_to_asker') : $t('goes_to', {p1: going.map(way => named(way) ?? $t('the_ai_that_asked')).join(', ')}));
      }
      $text(line, joined(parts, ' '));
    }
    node.append(line, list);
    paint();
    destinations.add({node, paint, shown: false});
    return node;
  }
  function paintDestinations() {
    for (const picker of destinations) {
      if (picker.node.isConnected) { picker.shown = true; picker.paint(); }
      else if (picker.shown) destinations.delete(picker);
    }
  }

  async function postReview(body) {
    let counts;
    const saved = await api('/api/review', jsonPost({...body, project: drafts.project()}), headers => { counts = {
      unsent_count: Number(headers.get('X-Asset-Hub-Unsent-Count')),
      badge_count: Number(headers.get('X-Asset-Hub-Badge-Count')),
    }; });
    // An answer that was just changed has not been sent, so nothing about it is late.
    const {[body.asset_id]: guard, ...others} = late;
    setCounts({...counts, overdue: guard === saved.round_state?.guard ? late : others});
    return saved;
  }

  /* The only way anything on this page is sent or marked. The guards name the answers as they are on the screen, so the hub
     leaves alone what is different by now. The hub's answer to this one request decides what is said about it, and nothing
     that is read later can change that. Resolves to {result} or, when there is none, {text}. */
  async function ask(guards, options) {
    try {
      const result = await api('/api/ai/send', jsonPost({review_versions: guards, ...options}));
      setCounts(result);
      return {result};
    } catch (error) {
      // Without the hub's own word, or when it failed on the way, it may have been done.
      return {text: error.id && error.status !== 500 ? errorText(error) : $t('delivery_unanswered')};
    }
  }

  // `sent` words a success. Resolves to {text, failed, result}.
  async function deliverTo(targetId, guards, sent) {
    const {result, text} = await ask(guards, targetId ? {target_id: targetId} : {});
    if (!result) return {text, failed: true};
    // Answers to questions may go to several sessions in one request. What did not arrive is said beside what did.
    const parts = result.deliveries ?? [], missed = parts.filter(part => part.sent_count < part.asset_ids.length);
    const label = result.target_label ?? [...new Set(parts.filter(part => part.sent_count).map(part => part.target_label))].join(', ');
    const words = result.sent_count ? [sent({...result, target_label: label})] : [];
    if (result.sent_count && missed.length) {
      words.push($t('answers_not_sent', {p1: missed.reduce((sum, part) => sum + part.asset_ids.length - part.sent_count, 0)}));
    }
    if (parts.length > 1) words.push(...missed.filter(part => part.problem).map(part => message(part.problem)));
    if (result.mode === 'unknown') words.push(message(result.problem));
    if (result.mode === 'unknown' || missed.some(part => part.mode === 'unknown')) words.push($t('look_then_send_again'));
    if (result.mode === 'no_target') words.push($t(parts.length ? 'pick_where_to_send' : 'saved_but_no_ai_session_is_available'));
    return {result, failed: !result.sent_count || missed.length > 0,
      text: words.length ? joined(words, ' ') : $t('this_reviews_status_has_changed')};
  }

  // `ways` is the route as it was at the click: a check that comes in on the way can change the list of sessions. Answers
  // without a session stay where they are.
  async function deliver(guards, ways, sent) {
    const done = [];
    for (const {to, ids} of ways) {
      const part = Object.fromEntries(ids.filter(id => Object.hasOwn(guards, id)).map(id => [id, guards[id]]));
      if (to !== '' && Object.keys(part).length) done.push(await deliverTo(to, part, sent));
    }
    const left = ways.filter(({to}) => to === '').flatMap(({ids}) => ids).filter(id => Object.hasOwn(guards, id)).length;
    if (left) done.push({failed: true, text: done.length ? $t('answers_not_sent', {p1: left}) : $t('saved_but_no_ai_session_is_available'), result: null});
    if (done.length === 1) return done[0];
    const results = done.map(item => item.result).filter(Boolean);
    return {failed: done.some(item => item.failed), text: joined(done.map(item => item.text), ' '),
      result: results.length ? {sent_count: results.reduce((sum, result) => sum + result.sent_count, 0),
        mode: results.some(result => result.mode === 'unknown') ? 'unknown' : 'split'} : null};
  }

  // Shows what the hub has on record now. When that fails, the page looks again by itself.
  const showRecord = result => onDelivered(Boolean(result?.sent_count || result?.mode === 'unknown')).catch(() => {});

  /* One path for Save and Save and deliver. `save` stores the form; it is null when nothing is unsaved. `guards` names
     what goes out, given what `save` stored, and `sent` words it. `line` is where the form reports. `finished` is false
     while the same screen has more to answer. Resolves to {text, failed}. */
  async function submitReview({rows, andSend, save, guards, sent, line, savedText, finished = true}) {
    if (working) return;
    const ids = rows.map(row => row.asset_id), ways = route(rows);
    working = true; controls();
    let saved = null, asked = false, ok = false, outcome = savedText, wrong = false;
    try {
      await beforeSend();
      if (save) saved = await save();
      if (andSend) {
        feedback($t(word('delivering_saved_review', 'delivering_answers')), false, line());
        asked = true;
        const {result, text, failed} = await deliver(guards(saved), ways, sent);
        outcome = saved?.warning ? joined([text, message(saved.warning)], '\n') : text;
        const error = wrong = failed || Boolean(saved?.warning);
        feedback(outcome, error, line());
        if (mode) { feedback(outcome, error); notify(outcome, error); }
        await showRecord(result);
        // The form was painted again, and the line in it with it.
        const near = line();
        if (near) { $text(near, outcome); near.dataset.error = error; }
        ok = Boolean(result) && !['unknown', 'changed'].includes(result.mode);
      } else ok = true;
    } catch (error) {
      wrong = true; outcome = errorText(error);
      feedback(errorText(error), true, line());
      // A stored answer paints its form again, and the line above goes with it.
      if (mode) { feedback(errorText(error), true); notify(errorText(error), true); }
    } finally {
      // Whatever became of a delivery, the list shows what the hub has on record.
      try { if (mode === 'inbox' && (ok || saved || asked || ids.some(isQuestion))) await advance(ids, ok && finished, outcome); }
      finally { working = false; controls(); }
    }
    return {text: outcome, failed: wrong};
  }

  // Once nothing waits any more, the message says so.
  async function advance(ids, ok, outcome) {
    const done = ok && queue.shows(ids[0]) && !ids.some(drafts.writing);
    if (!await queue.loadList({answered: done})) return;
    const text = joined([outcome, $t('all_requests_answered')], ' ');
    feedback(text); notify(text);
  }

  const queue = makeReviewQueue({
    part, word, api, reading: connection.reader(), jsonPost, el, button, pressed, fileURL, copy, beforeSend, onDismissed, drafts, statuses,
    ask, route, deliver, showRecord, sendable,
    isOpen: () => mode === 'inbox', mayChoose,
    onChoose(row, first) { showing(true); address(); review.show(row, first); },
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
    late = data.overdue ?? late;
    const overdueCount = Object.keys(late).length;
    // They are neither waiting nor unsent, so the badge counts each asset once.
    badgeCount = (Number(data.badge_count) || 0) + overdueCount;
    overdue.hidden = !overdueCount;
    $text($('overdue-text'), overdueCount ? $t('answers_not_confirmed_long', {p1: overdueCount}) : '');
    paintMain();
    countsChanged(count);
    // Only time makes an answer late, so no change of the reviews reloads the open list for it.
    if (mode === 'delivery' && !working && JSON.stringify(late) !== listedLate) loadDeliveries();
  }

  // An answer that is late is only known by its guard.
  const lateRows = () => Object.entries(late).map(([id, guard]) => ({asset_id: id, resend: true, guard}));

  function controls() {
    main.disabled = working || !ready;
    select.disabled = working || !choices.length;
    overdueSend.disabled = working || !sendable(lateRows());
    for (const item of cards.querySelectorAll('.queue-send')) {
      item.disabled = working || !sendable(delivered.filter(row => row.asset_id === item.closest('.queue-row').dataset.asset));
    }
    for (const item of [...modeTabs.children, ...cards.querySelectorAll('.queue-mark')]) item.disabled = working;
    queue.updateControls();
    paintDestinations();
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
    queue.cancel(); deliveryRequest++; reading.deliveries.settle(); shownDelivery = shownDrafts = null;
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
  mcpCopy.onclick = () => copySetting(snippet, client === 'addon' ? $t('omp_addon_copied') : $t('mcp_settings_copied'));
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

  function connectionMessage(text, kind = '') {
    const message = $('ai-connection-message');
    message.hidden = !text;
    message.dataset.kind = kind;
    $text(message, text);
  }

  function remember(target) {
    remembered = {id: target.id, identity: target.unknown ? null : targetIdentity(target)};
    preference(targetPreference, JSON.stringify(remembered));
  }

  function paintChoice(target) {
    $('ai-connection-dot').dataset.status = target && !target.unknown ? 'approved' : 'unreviewed';
  }

  const inQuestion = next => Boolean(remembered) && next.some(target => byIdAlone(target, remembered));

  // Where a review goes: the user's own choice, or the recommended session as long as there is none. Undefined while
  // that choice is gone, or while it is open whether the session that was once chosen is still the same AI.
  function destination(next, partial) {
    const own = remembered && rememberedTarget(next, remembered, standing);
    if (standing) return own;
    const shown = partial && next.find(target => target.id === select.value);
    if (shown) return shown;
    standing = Boolean(own);
    if (own) return own;
    asked ||= inQuestion(next);
    return asked ? undefined : next.find(target => target.id === recommendedId);
  }

  // What Tern did not say is no news: a session stays as it was last seen, and so does the choice. One it left out of its
  // answer is marked as still being checked, also when it was never seen: it may be the very session the user looks for.
  function renderTargets(data) {
    const closed = data.tern === 'closed', late = closed || data.tern === 'unanswered', known = new Map(choices.map(target => [target.id, target]));
    const partial = late || data.targets.some(target => target.unknown);
    const next = [
      ...(late ? choices.filter(target => target.provider === 'tern') : []),
      ...data.targets.map(target => target.unknown ? {...target, ...known.get(target.id), unknown: true} : target)
        .filter(target => target.can_send || target.unknown),
    ];
    if (!late) recommendedId = data.recommended_id;
    const selected = destination(next, partial), before = select.value;
    const gone = !selected && (standing || asked && !inQuestion(next));
    const shown = JSON.stringify([next, recommendedId]);
    // An open list of sessions would close if it were filled again.
    if (shown !== shownTargets) {
      select.replaceChildren($option('', $t('choose_an_ai_session')), ...next.map(target => {
        const context = [target.session, target.tab].filter(Boolean).join(' / ');
        const option = $option(target.id, $live(() => `${target.label}${context ? ` · ${context}` : ''}${
          target.unknown ? $t('session_being_checked') : target.id === recommendedId ? $t('recommended') : ''}`));
        $prop(option, 'title', target.cwd); return option;
      }));
      shownTargets = shown;
    }
    choices = next; allNamed = !partial && data.tern !== 'missing';
    select.value = selected?.id ?? '';
    // Tern has now told what the user chose, or moved it, so the choice can be found again under another id.
    if (standing && selected && !selected.unknown && (!remembered.identity || remembered.id !== selected.id)) remember(selected);
    if (gone && before && !mode) notify($t('chosen_ai_is_gone'), true);
    if (gone && next.length) connectionMessage($t('chosen_ai_is_gone'), 'gone');
    else if (partial) {
      connectionMessage(closed ? $t('tern_is_closed') : $t('ai_check_is_taking_long'), 'late');
    } else if (next.length) connectionMessage('');
    else connectionMessage(data.tern === 'missing' ? $t('tern_is_not_installed') : $t('no_ai_connected_copy'), 'none');
    paintChoice(selected);
    if (partial) checkAgain();
    else missedChecks = 0;
  }

  // The inspector offers delivery outside the review mode too, so keep the session list reasonably fresh for it.
  function ensureTargets() {
    if (!refresh.disabled && Date.now() - targetsChecked > 15000) loadTargets();
  }

  function checkAgain() {
    const wait = retryWaits[Math.min(missedChecks++, retryWaits.length - 1)];
    if (!document.hidden) retryTimer = setTimeout(loadTargets, wait * 1000);
  }
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) clearTimeout(retryTimer);
    else if (missedChecks && !refresh.disabled) loadTargets();
  });

  async function loadTargets() {
    const request = ++targetRequest, expected = revision;
    clearTimeout(retryTimer);
    targetsChecked = Date.now();
    refresh.disabled = true;
    // A repeated check leaves the reason for it on show.
    if (!missedChecks && !reading.targets.trying()) connectionMessage($t('checking_ai_connection'), 'checking');
    try {
      const data = await api('/api/ai/status' + part, {signal: AbortSignal.timeout(10000)});
      if (request !== targetRequest) return;
      reading.targets.settle();
      setCounts(data, expected); renderTargets(data);
    } catch {
      if (request !== targetRequest) return;
      const misses = await reading.targets.missed(loadTargets);
      if (request !== targetRequest) return;
      if (misses > 2) connectionMessage($t('hub_did_not_answer_ai_check'), 'error');
      else if (!misses || $('ai-connection-message').dataset.kind === 'checking') connectionMessage('');
    } finally {
      if (request === targetRequest) { refresh.disabled = false; controls(); }
    }
  }

  // Where an attempt went and what became of it.
  function receiptLine({target, receipt, sent_at: sent, overdue = false, resend: again = false}, other = false) {
    const line = el('p', 'delivery-receipt'), parts = [];
    line.dataset.receipt = receipt.state;
    line.toggleAttribute('data-overdue', overdue);
    line.toggleAttribute('data-other', other);
    if (other) parts.push(deliveryTime.format(new Date(sent)));
    if (target?.provider === 'copy') parts.push($t('delivered_by_hand'));
    else if (target) parts.push($t('delivered_to_target', {p1: [target.label, target.session].filter(Boolean).join(' · ')}));
    parts.push($t(receipt.marked ? 'marked_delivered_by_you' : receiptText[receipt.state]));
    if (['acknowledged', 'handled'].includes(receipt.state)) parts.push(deliveryTime.format(new Date(receipt.at)));
    line.append(labelNode(joined(parts, ' · ')));
    if (receipt.state === 'unknown' && again) line.append(labelNode($t('look_then_send_again')));
    if (receipt.note) line.append(el('span', '', receipt.note));
    return line;
  }
  // The attempt that says how the answer stands, then every other one the same answer went out with.
  function receipts(row) {
    const box = el('div', 'delivery-receipts');
    box.append(receiptLine(row), ...row.others.map(attempt => receiptLine(attempt, true)));
    return box;
  }

  function resendTarget(row) {
    const node = destinationPicker([row]);
    node.dataset.place = placeOf(row);
    return node;
  }

  // The pictures that went out with an answer.
  function sentPictures(row) {
    if (!row.attachments.length) return null;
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
    return list;
  }

  function reviewCard(row) {
    const card = el('article', 'sent-answer'), head = el('div', 'sent-answer-head');
    const state = el('span', 'handoff-status');
    const statusDot = dot(row.status);
    const when = new Date(row.sent_at);
    const time = el('time', '', deliveryTime.format(when));
    time.dateTime = row.sent_at;
    state.append(statusDot, labelNode($live(() => `${bound(statusDot, 'title')} · `)), time);
    const name = el('strong', '', row.question ? row.name : row.path); $prop(name, 'title', row.asset_id); head.append(name, state);
    card.append(head, receipts(row));
    const choice = row.choice, files = row.request_files;
    const notes = el('div', 'draft-notes');
    shownDrafts = {row, node: notes, painted: ''};
    paintShownDrafts();
    if (row.question) {
      state.replaceChildren(time);
      const answer = el('p', 'handoff-notes');
      answer.append(el('strong', '', questionAnswer(choice, row.note, row.attachments)));
      card.append(answer);
      if (row.note) card.append(el('p', 'handoff-notes', row.note));
      card.append(...[sentPictures(row), notes].filter(Boolean));
      if (row.request_summary) card.append(el('p', 'question-body', row.request_summary));
      if (row.resend) card.append(resendTarget(row));
      return card;
    }
    const view = requestPictures({el, button, fileURL, current: currentPicture,
      open: (path, words) => openReviewPicture(row.asset_id, files[0]?.path, path, words)}, files);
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
    card.append(...[sentPictures(row), notes].filter(Boolean));
    if (row.resend) card.append(resendTarget(row));
    return card;
  }

  // What was written for this answer or for a round before it, and did not go into the answer. Another device may have been
  // writing when it went out.
  const leftovers = row => drafts.all(row.asset_id).filter(draft => (draft.requested_at ?? '') <= (row.requested_at ?? ''));
  // They stand in the open delivery, and only they are drawn again when another device hands one in.
  function paintShownDrafts() {
    const {row, node, painted} = shownDrafts, left = leftovers(row), next = JSON.stringify(left);
    if (next === painted) return;
    shownDrafts.painted = next;
    const isOwn = draft => draft.requested_at === row.requested_at;
    const note = draft => draftNote({el}, $t(isOwn(draft) ? 'your_draft' : 'draft_last_time'), draft,
      setIconButton(button('', () => drafts.remove(row.asset_id, draft), 'quiet'), 'trash', $t('draft_delete')));
    const notes = left.filter(isOwn).map(note), before = left.filter(draft => !isOwn(draft)).map(note);
    if (before.length) {
      const fold = el('details', 'question-fold'), texts = el('div', 'question-cases');
      fold.open = Boolean(node.querySelector('details')?.open);
      texts.append(...before);
      fold.append(el('summary', '', $t('draft_last_time')), texts);
      notes.push(fold);
    }
    node.replaceChildren(...notes);
    node.hidden = !notes.length;
  }
  function paintDrafts() {
    queue.paintDrafts();
    if (shownDrafts) paintShownDrafts();
    for (const [index, node] of [...cards.children].entries()) node.querySelector('.queue-draft').hidden = !leftovers(delivered[index]).length;
  }
  const deliveryKey = row => JSON.stringify([row.asset_id, row.round, row.answer_version]);
  function showDelivery(row) {
    shownDelivery = deliveryKey(row);
    for (const node of cards.children) pressed(node.querySelector('.queue-open'), node.dataset.delivery === shownDelivery);
    sentAnswer.replaceChildren(reviewCard(row));
    sentAnswer.scrollTop = 0;
    showing(true);
    review.show({...row, members: [row]});
  }

  function deliveryRow(row) {
    const name = row.question ? row.name : row.path.split('/').at(-1), actions = [];
    if (row.resend) actions.push(setIconButton(button('', () => resend(row), 'quiet queue-send'), 'repeat', $t('send_again')));
    if (row.resend && row.receipt.state === 'unknown') {
      actions.push(setIconButton(button('', async () => {
        await queue.markDelivered({[row.asset_id]: row.guard});
        if (mode === 'delivery') await loadDeliveries();
      }, 'quiet queue-mark'), 'check', $t('mark_as_delivered')));
    }
    const node = queueRow({el, button, pressed, fileURL}, {id: row.asset_id, name, path: row.path,
      picture: row.request_files[0]?.path, question: row.question, line: row.question?.category ?? (row.choice?.question || row.request_summary),
      state: row.question ? questionAnswer(row.choice, row.note, row.attachments)
        : decisionText(row.status, row.choice?.options ?? [], row.choice?.picked ?? [], statuses), at: row.sent_at,
      receipt: $t(row.receipt.marked ? 'marked_delivered_by_you' : receiptText[row.receipt.state]), chosen: deliveryKey(row) === shownDelivery, choose: () => showDelivery(row), actions});
    node.dataset.delivery = deliveryKey(row);
    node.dataset.receipt = row.receipt.state;
    node.toggleAttribute('data-overdue', row.overdue);
    return node;
  }

  async function loadDeliveries() {
    const request = ++deliveryRequest, expected = revision;
    const current = () => request === deliveryRequest && mode === 'delivery';
    listedLate = JSON.stringify(late);
    if (!cards.children.length && !reading.deliveries.trying()) $text(deliveryCount, $t('loading_delivery_history'));
    try {
      const since = performance.now(), data = await api('/api/review-deliveries' + part, {signal: AbortSignal.timeout(10000)});
      if (!current()) return;
      reading.deliveries.settle();
      deliveryRetry.hidden = true;
      deliveryCount.dataset.error = false;
      listedLate = JSON.stringify(data.overdue);
      setCounts(data, expected);
      const rows = data.reviews;
      for (const row of rows) drafts.learn(row.asset_id, row.drafts, since);
      delivered = rows;
      cards.replaceChildren(...rows.map(deliveryRow));
      paintDrafts();
      $text(deliveryCount, rows.length ? $t('delivered', {p1: rows.length}) : '');
      controls();
      const shown = rows.find(row => deliveryKey(row) === shownDelivery);
      if (shown) {
        // Only what became of it can be new. The rest, and the file on the stage, stays as the user left it.
        sentAnswer.querySelector('.delivery-receipts').replaceWith(receipts(shown));
        const time = sentAnswer.querySelector('.sent-answer-head time');
        time.dateTime = shown.sent_at; $text(time, deliveryTime.format(new Date(shown.sent_at)));
        const target = sentAnswer.querySelector('.question-target');
        if (target?.dataset.place !== (shown.resend ? placeOf(shown) : undefined)) {
          target?.remove();
          if (shown.resend) sentAnswer.firstElementChild.append(resendTarget(shown));
        }
        return;
      }
      if (rows.length) { if (mayChoose()) showDelivery(rows[0]); }
      else { showing(false); review.empty($t(word('no_delivered_reviews', 'no_delivered_answers'))); }
    } catch {
      if (!current()) return;
      const misses = await reading.deliveries.missed(loadDeliveries);
      if (current()) listTrouble(misses, {list: cards, count: deliveryCount, retry: deliveryRetry}, $t('delivery_history_load_failed'));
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
    queue.cancel(); deliveryRequest++; reading.deliveries.settle();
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

  // One answer, or all that the badge counted when the user pressed the button.
  async function resend(row = null) {
    const guards = row ? {[row.asset_id]: row.guard} : late, ways = route(row ? [row] : lateRows());
    if (working || !Object.keys(guards).length) return;
    working = true; controls();
    feedback($t(word('resending_review', 'delivering_answers')));
    try {
      await beforeSend();
      const {result, text, failed} = await deliver(guards, ways, sent => row ? $t('review_sent_again_to', {p1: sent.target_label})
        : $t('unconfirmed_answers_sent_again', {p1: sent.target_label, p2: sent.sent_count}));
      feedback(text, failed);
      await showRecord(result);
      if (mode === 'delivery') await loadDeliveries();
      if (mode && !result) await loadTargets();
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
  refresh.onclick = () => { missedChecks = 0; reading.targets.settle(); loadTargets(); };
  overdueSend.onclick = () => resend();
  deliveryRetry.onclick = loadDeliveries;
  select.onchange = () => {
    const target = choices.find(item => item.id === select.value);
    if (target) remember(target);
    standing = Boolean(target);
    if ($('ai-connection-message').dataset.kind === 'gone') connectionMessage('');
    paintChoice(target);
    controls();
  };
  controls();
  return {setCounts, open, close, ready() { ready = true; controls(); }, revision: () => revision, showPreview, postReview, submitReview, ensureTargets,
    destinationPicker, dismiss: queue.dismiss,
    working: () => working, hasTarget: () => Boolean(currentTarget()), paintDrafts,
    delivered: () => mode === 'delivery',
    // Another window or the AI changed the reviews: the open list follows.
    refreshList: () => !mode || working ? null : mode === 'inbox' ? queue.loadList() : loadDeliveries()};
}
