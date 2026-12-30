import {t as $t, text as $text, prop as $prop, errorText} from './i18n.js';
import {hubIcon, setIconButton} from './actions-menu.js';
import {compactTime, fileThumb, roundLabel, unfinishedAnswer} from './review-round.js';
import {decisionText, questionAnswer} from './review-result.js';

const $ = id => document.getElementById(id);

// One row of the left column while reviewing: what it is, its state, and small actions beside it.
export function queueRow({el, button, pressed, fileURL}, {id, name, path, picture, question, line, state, receipt, at, chosen, choose, actions = []}) {
  const row = el('article', 'queue-row'), open = button('', choose, 'queue-open'), body = el('span', 'queue-text');
  row.dataset.asset = id;
  row.toggleAttribute('data-question', Boolean(question));
  const status = el('small', 'queue-state'), draft = el('b', 'queue-draft', question ? $t('draft_kept') : $t('unsaved_changes'));
  draft.hidden = true;
  const time = el('time', '', compactTime.format(new Date(at)));
  time.dateTime = at;
  status.append(draft, el('span', '', state), time);
  if (receipt) status.append(el('b', 'queue-receipt', receipt));
  body.append(el('strong', '', name));
  // Picture links read as file names here; the answer form holds the working links.
  if (line) body.append(el('span', 'queue-line', line.replace(/\[\[image:(?:[^\]]*\/)?([^\]]*)\]\]/g, '$1')));
  body.append(status);
  // Opening a request plays nothing, so its picture carries no play mark.
  const thumb = fileThumb({el, fileURL}, picture, false);
  if (question && !picture) $text(thumb.firstChild, '?');
  open.append(thumb, body);
  $prop(open, 'title', path); pressed(open, chosen);
  row.append(open, ...actions);
  return row;
}

/* What a list says when it could not be read: `misses` is what its reader made of it. The last list stays on show.
   A lost connection is said once for the whole page, so the list itself is silent about it. */
export function listTrouble(misses, {list, count, retry}, words) {
  const failing = misses > 2;
  if (failing) $text(count, words);
  else if (!misses && (count.dataset.error === 'true' || !list.children.length)) $text(count, '');
  count.dataset.error = failing;
  retry.hidden = !failing;
}

/* What the list shows for the hub's rows: each has a `key` and its `members`. Questions that were asked together are one
   row and one screen. */
function listEntries(items) {
  const entries = new Map();
  for (const row of items) {
    const group = row.question?.group?.count > 1 ? row.question.group : null, key = group ? `group:${group.id}` : row.asset_id;
    if (entries.has(key)) entries.get(key).members.push(row);
    else entries.set(key, {...row, key, group, members: [row]});
  }
  for (const entry of entries.values()) {
    if (!entry.group) continue;
    entry.members.sort((a, b) => a.question.group.index - b.question.group.index);
    entry.name = entry.group.title || entry.members[0].name;
    entry.inbox_state = entry.members.some(row => row.inbox_state === 'waiting') ? 'waiting' : 'reviewed';
  }
  return [...entries.values()];
}

// The requests that wait for an answer or for delivery. Choosing one is what the rest of the screen shows.
export function makeReviewQueue({
  part, word, api, reading, jsonPost, el, button, pressed, fileURL, copy, beforeSend, onDismissed, drafts, onChoose, onEmpty, ask, route, deliver,
  showRecord, sendable, isOpen, mayChoose, onCounts, feedback, showCopyPreview, hideCopyPreview, isWorking, setWorking, syncControls, statuses,
}) {
  const list = $('inbox-cards'), count = $('inbox-count'), retry = $('inbox-retry');
  const send = $('inbox-send'), copyPrompt = $('inbox-copy-prompt'), mark = $('inbox-mark-sent'), onward = $('review-next');
  send.prepend(hubIcon('send'));
  copyPrompt.prepend(hubIcon('copy'));
  mark.prepend(hubIcon('check'));
  $prop(mark, 'title', $t('move_copied_to_delivery_history'));

  let ready = [], listRequest = 0, copied = null;
  // The request on show, what it asked when it was shown, and the ones to show first when the list comes in.
  let chosen = null, shownStamp = null, wanted = [];
  let entries = [];
  // The saved request that stays on show while the next one is offered.
  let offeredAfter = null;

  function updateControls() {
    const busy = isWorking();
    send.disabled = busy || !sendable(ready);
    copyPrompt.disabled = busy || !ready.length;
    mark.hidden = !copied;
    mark.disabled = busy;
    for (const node of list.querySelectorAll('button')) node.disabled = busy;
  }

  function clearCopy() { copied = null; hideCopyPreview(); }

  const find = id => entries.find(entry => entry.key === id || entry.members.some(row => row.asset_id === id));
  const drafted = entry => entry.members.some(row => drafts.has(row.asset_id));

  function paintDrafts() {
    for (const row of list.children) {
      const draft = drafted(find(row.dataset.asset)) || 'unfinished' in row.dataset;
      row.querySelector('.queue-draft').hidden = !draft;
      row.toggleAttribute('data-draft', draft);
    }
  }

  function offer(next) {
    onward.hidden = !next;
    if (!next) return;
    $text(onward, $t('next_request', {p1: next.name}));
    onward.onclick = () => choose(next);
  }

  // `first` is the question of a group to open.
  function choose(row, first) {
    if (chosen !== row.key) { offeredAfter = null; offer(null); }
    chosen = row.key;
    for (const node of list.children) pressed(node.querySelector('.queue-open'), node.dataset.asset === chosen);
    // The list reloads often; what is on show stays as it is unless the request itself is another one.
    // A question shows its whole state in its form, so there any change of it counts.
    const stamp = JSON.stringify([chosen, row.members.map(item => [item.asset_id, item.requested_at, item.request_files,
      item.question && [item.inbox_state, item.updated_at, item.round_state.guard]])]);
    if (stamp === shownStamp && !first) return;
    shownStamp = stamp;
    onChoose(row, first);
  }

  // Resolves to whether it is off the list. Its drafts are not touched by that.
  async function dismissItem(row) {
    if (isWorking()) return false;
    setWorking(true); syncControls();
    const ids = row.members.filter(item => item.request_active).map(item => item.asset_id);
    try {
      const result = await api('/api/review-inbox/dismiss', jsonPost({asset_ids: ids}));
      onDismissed(ids);
      onCounts(result);
      feedback($t(word('removed_from_the_review_queue', 'removed_question'), {p1: row.name}));
      if (isOpen()) await loadList();
      return true;
    } catch (error) {
      feedback(errorText(error), true);
      return false;
    } finally {
      setWorking(false); syncControls();
    }
  }

  function listRow(row) {
    const actions = [], choice = row.choice ?? {}, done = row.members.filter(item => item.round_state.deliverable);
    const saved = done.length === row.members.length;
    if (saved) {
      const guards = Object.fromEntries(done.map(item => [item.asset_id, item.round_state.guard]));
      actions.push(setIconButton(button('', () => markDelivered(guards), 'quiet'), 'check', $t('mark_as_delivered')));
    }
    if (row.members.some(item => item.request_active)) {
      actions.push(setIconButton(button('', () => dismissItem(row), 'quiet'), 'close', $t(word('remove_from_the_review_queue', 'remove_question'), {p1: row.name})));
    }
    const answer = row.question ? () => questionAnswer(choice, row.note, row.attachments)
      : () => decisionText(row.status, choice.options ?? [], choice.picked ?? [], statuses);
    const state = row.group ? $t('questions_answered', {p1: row.group.answered, p2: row.group.count})
      : saved ? $t('saved_as', {p1: answer()})
      : row.inbox_state === 'withdrawn' ? $t('question_withdrawn') : row.question ? '' : roundLabel(row.round_state);
    const node = queueRow({el, button, pressed, fileURL}, {id: row.key, name: row.name, path: row.question ? row.name : row.path,
      picture: row.request_files[0]?.path ?? row.thumbnail ?? row.preview_file, question: row.question,
      line: row.question?.category ?? (row.choice?.question || row.request_summary), state,
      at: row.requested_at && row.question ? row.requested_at : row.round_state.at, chosen: row.key === chosen, choose: () => choose(row), actions});
    node.dataset.state = saved ? 'saved' : 'waiting';
    node.toggleAttribute('data-unfinished', unfinishedAnswer(row));
    return node;
  }

  /* `answered`: the request on show was just answered. While it stays in the list it stays on show, marked as
     saved, and the next one is offered; once it is delivered the next one takes its place.
     Returns true when none waits any more. */
  async function loadList({answered = false} = {}) {
    const request = ++listRequest;
    const current = () => request === listRequest && isOpen();
    if (!list.children.length && !reading.trying()) $text(count, $t(word('loading_review_queue', 'loading_questions')));
    try {
      const since = performance.now(), data = await api('/api/review-queue' + part, {signal: AbortSignal.timeout(10000)});
      if (!current()) return;
      reading.settle();
      retry.hidden = true;
      count.dataset.error = false;
      onCounts(data);
      for (const row of data.items) drafts.learn(row.asset_id, row.drafts, since);
      const rows = entries = listEntries(data.items);
      ready = data.items.filter(row => row.round_state.deliverable);
      $text(count, rows.length ? $t('unchecked_reviewed', {p1: data.items.filter(row => row.inbox_state === 'waiting').length, p2: ready.length}) : '');
      // Keep rows where the user saw them: an answered request must not jump below the waiting ones.
      const place = new Map([...list.children].map((node, index) => [node.dataset.asset, index]));
      rows.sort((a, b) => (place.get(a.key) ?? place.size) - (place.get(b.key) ?? place.size));
      const top = list.scrollTop, focused = document.activeElement.closest?.('#inbox-cards .queue-row')?.dataset.asset;
      list.replaceChildren(...rows.map(listRow));
      list.scrollTop = top;
      paintDrafts(); syncControls();

      const waiting = rows.filter(row => row.inbox_state === 'waiting' && row.key !== chosen);
      const after = waiting.find(row => (place.get(row.key) ?? place.size) > (place.get(chosen) ?? -1)) ?? waiting[0];
      const wantedId = wanted.find(find), first = wantedId && find(wantedId);
      wanted = [];
      const kept = find(chosen), next = first ?? kept ?? after ?? rows[0];
      if (next) { if (first || kept || mayChoose()) choose(next, first?.group && wantedId); }
      else if (!chosen || !drafts.writing(chosen)) {
        chosen = shownStamp = offeredAfter = null; offer(null);
        onEmpty(answered ? $t('all_requests_answered') : $t(word('no_reviews_or_deliveries', 'no_questions_waiting')));
      }
      if (answered && kept) offeredAfter = chosen;
      if (offeredAfter) offer(after);
      const focus = answered ? chosen : focused;
      const node = focus && [...list.children].find(item => item.dataset.asset === focus);
      if (node) {
        node.scrollIntoView({block: 'nearest'});
        if (answered && kept) node.dataset.fresh = '';
        (answered && kept && after ? onward : node.querySelector('.queue-open')).focus({preventScroll: true});
      }
      return answered && !after;
    } catch {
      if (!current()) return;
      const misses = await reading.missed(() => loadList({answered}));
      if (current()) listTrouble(misses, {list, count, retry}, $t(word('review_queue_load_failed', 'questions_load_failed')));
    }
  }

  async function sendReviewed() {
    if (isWorking() || !ready.length) return;
    const ways = route(ready);
    setWorking(true); syncControls();
    feedback($t(word('delivering_reviews', 'delivering_answers')));
    const guards = Object.fromEntries(ready.map(row => [row.asset_id, row.round_state.guard]));
    try {
      await beforeSend();
      const {result, text, failed} = await deliver(guards, ways, sent => $t(word('delivered_to_reviews', 'answers_sent_to'), {p1: sent.target_label,
        p2: sent.sent_count, p3: sent.inbox_waiting_count ? $t('unchecked_items_kept', {p1: sent.inbox_waiting_count}) : ''}));
      if (result?.sent_count || result?.mode === 'unknown') clearCopy();
      feedback(text, failed);
      await showRecord(result);
      if (isOpen()) await loadList();
    } finally {
      setWorking(false); syncControls();
    }
  }

  async function markDelivered(guards) {
    if (isWorking() || !guards) return;
    setWorking(true); syncControls();
    try {
      const {result, text} = await ask(guards, {mark_sent: true});
      if (result) clearCopy();
      feedback(!result ? text : result.sent_count ? $t('reviews_marked_as_delivered', {p1: result.sent_count})
        : $t('the_reviews_have_already_been_sent_or'), !result);
      await showRecord(result);
      if (isOpen()) await loadList();
    } finally {
      setWorking(false); syncControls();
    }
  }

  retry.onclick = () => loadList();
  send.onclick = sendReviewed;
  copyPrompt.onclick = async () => {
    if (isWorking() || !ready.length) return;
    setWorking(true); syncControls();
    try {
      await beforeSend();
      const result = await api('/api/ai/send', jsonPost({status: 'actionable', asset_ids: ready.map(row => row.asset_id), unsent_only: true, dry_run: true}));
      onCounts(result);
      if (!result.prompt) { feedback($t('there_are_no_completed_reviews_to_copy')); return; }
      copied = result.review_versions;
      if (await copy(result.prompt, $t('prompt_copied_reviews', {p1: result.queued_count}))) {
        hideCopyPreview();
        feedback($t('prompt_copied_reviews_after_pasting_mark_them', {p1: result.queued_count}));
      } else {
        showCopyPreview(result.prompt);
      }
    } catch (error) {
      feedback(errorText(error), true);
    } finally {
      setWorking(false); syncControls();
    }
  };
  mark.onclick = () => markDelivered(copied);

  return {
    loadList, updateControls, clearCopy, paintDrafts, markDelivered,
    // Whether this asset or question is what the screen shows.
    shows: id => Boolean(chosen) && find(id)?.key === chosen,
    // What an address names: of a group the first question that still waits.
    link() {
      const entry = chosen && find(chosen);
      return entry ? (entry.members.find(row => row.inbox_state === 'waiting') ?? entry.members[0]).asset_id : chosen;
    },
    dismiss: dismissItem,
    // The requests to show first when the list comes in, the most wanted one first.
    want(...ids) { wanted = ids.filter(Boolean); },
    // Something else took the screen, so the next choice has to be shown again even if it is the same.
    forget() { shownStamp = null; },
    cancel() { listRequest++; reading.settle(); shownStamp = offeredAfter = null; offer(null); clearCopy(); },
  };
}
