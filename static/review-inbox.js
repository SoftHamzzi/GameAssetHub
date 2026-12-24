import {t as $t, text as $text, prop as $prop, errorText} from './i18n.js';
import {hubIcon, setIconButton} from './actions-menu.js';
import {compactTime, fileThumb, roundLabel, unfinishedAnswer} from './review-round.js';
import {decisionText} from './review-result.js';

const $ = id => document.getElementById(id);

// One row of the left column while reviewing: what it is, its state, and small actions beside it.
export function queueRow({el, button, pressed, fileURL}, {id, name, path, picture, line, state, receipt, at, chosen, choose, actions = []}) {
  const row = el('article', 'queue-row'), open = button('', choose, 'queue-open'), body = el('span', 'queue-text');
  row.dataset.asset = id;
  const status = el('small', 'queue-state'), draft = el('b', 'queue-draft', $t('unsaved_changes'));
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
  open.append(fileThumb({el, fileURL}, picture, false), body);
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

// The requests that wait for an answer or for delivery. Choosing one is what the rest of the screen shows.
export function makeReviewQueue({
  api, reading, jsonPost, el, button, pressed, fileURL, copy, beforeSend, onDismissed, hasDraft, onChoose, onEmpty, ask, deliver,
  showRecord, getTarget, isOpen, mayChoose, onCounts, feedback, showCopyPreview, hideCopyPreview, isWorking, setWorking, syncControls, statuses,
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
  // The saved request that stays on show while the next one is offered.
  let offeredAfter = null;

  function updateControls() {
    const busy = isWorking();
    send.disabled = busy || !getTarget() || !ready.length;
    copyPrompt.disabled = busy || !ready.length;
    mark.hidden = !copied;
    mark.disabled = busy;
    for (const node of list.querySelectorAll('button')) node.disabled = busy;
  }

  function clearCopy() { copied = null; hideCopyPreview(); }

  function paintDrafts() {
    for (const row of list.children) {
      const draft = hasDraft(row.dataset.asset) || 'unfinished' in row.dataset;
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

  function choose(row) {
    if (chosen !== row.asset_id) { offeredAfter = null; offer(null); }
    chosen = row.asset_id;
    for (const node of list.children) pressed(node.querySelector('.queue-open'), node.dataset.asset === chosen);
    // The list reloads often; what is on show stays as it is unless the request itself is another one.
    const stamp = JSON.stringify([chosen, row.requested_at, row.request_files]);
    if (stamp === shownStamp) return;
    shownStamp = stamp;
    onChoose(row);
  }

  async function dismissItem(row) {
    if (isWorking()) return;
    setWorking(true); syncControls();
    try {
      const result = await api('/api/review-inbox/dismiss', jsonPost({asset_ids: [row.asset_id]}));
      onDismissed(row.asset_id);
      onCounts(result);
      feedback($t('removed_from_the_review_queue', {p1: row.name}));
      if (isOpen()) await loadList();
    } catch (error) {
      feedback(errorText(error), true);
    } finally {
      setWorking(false); syncControls();
    }
  }

  function listRow(row) {
    const actions = [], saved = row.round_state.deliverable, choice = row.choice ?? {};
    if (saved) {
      actions.push(setIconButton(button('', () => markDelivered({[row.asset_id]: row.round_state.guard}), 'quiet'), 'check', $t('mark_as_delivered')));
    }
    if (row.request_active) {
      actions.push(setIconButton(button('', () => dismissItem(row), 'quiet'), 'close', $t('remove_from_the_review_queue', {p1: row.name})));
    }
    const node = queueRow({el, button, pressed, fileURL}, {id: row.asset_id, name: row.name, path: row.path,
      picture: row.request_files[0]?.path ?? row.thumbnail ?? row.preview_file, line: row.choice?.question || row.request_summary,
      state: saved ? $t('saved_as', {p1: decisionText(row.status, choice.options ?? [], choice.picked ?? [], statuses)}) : roundLabel(row.round_state),
      at: row.round_state.at, chosen: row.asset_id === chosen, choose: () => choose(row), actions});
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
    if (!list.children.length && !reading.trying()) $text(count, $t('loading_review_queue'));
    try {
      const data = await api('/api/review-queue', {signal: AbortSignal.timeout(10000)});
      if (!current()) return;
      reading.settle();
      retry.hidden = true;
      count.dataset.error = false;
      onCounts(data);
      const rows = data.items;
      ready = rows.filter(row => row.round_state.deliverable);
      $text(count, rows.length ? $t('unchecked_reviewed', {p1: rows.length - ready.length, p2: ready.length}) : '');
      // Keep rows where the user saw them: an answered request must not jump below the waiting ones.
      const place = new Map([...list.children].map((node, index) => [node.dataset.asset, index]));
      rows.sort((a, b) => (place.get(a.asset_id) ?? place.size) - (place.get(b.asset_id) ?? place.size));
      const top = list.scrollTop, focused = document.activeElement.closest?.('#inbox-cards .queue-row')?.dataset.asset;
      list.replaceChildren(...rows.map(listRow));
      list.scrollTop = top;
      paintDrafts(); syncControls();

      const find = id => rows.find(row => row.asset_id === id);
      const waiting = rows.filter(row => row.inbox_state === 'waiting' && row.asset_id !== chosen);
      const after = waiting.find(row => (place.get(row.asset_id) ?? place.size) > (place.get(chosen) ?? -1)) ?? waiting[0];
      const first = wanted.map(find).find(Boolean);
      wanted = [];
      const kept = find(chosen), next = first ?? kept ?? after ?? rows[0];
      if (next) { if (first || kept || mayChoose()) choose(next); }
      else if (!chosen || !hasDraft(chosen)) {
        chosen = shownStamp = offeredAfter = null; offer(null);
        onEmpty(answered ? $t('all_requests_answered') : $t('no_reviews_or_deliveries'));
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
      if (current()) listTrouble(misses, {list, count, retry}, $t('review_queue_load_failed'));
    }
  }

  async function sendReviewed() {
    const targetId = getTarget();
    if (isWorking() || !ready.length || !targetId) return;
    setWorking(true); syncControls();
    feedback($t('delivering_reviews'));
    const guards = Object.fromEntries(ready.map(row => [row.asset_id, row.round_state.guard]));
    try {
      await beforeSend();
      const {result, text, failed} = await deliver(guards, targetId, sent => $t('delivered_to_reviews', {p1: sent.target_label,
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
    chosen: () => chosen,
    // The requests to show first when the list comes in, the most wanted one first.
    want(...ids) { wanted = ids.filter(Boolean); },
    // Something else took the screen, so the next choice has to be shown again even if it is the same.
    forget() { shownStamp = null; },
    cancel() { listRequest++; reading.settle(); shownStamp = offeredAfter = null; offer(null); clearCopy(); },
  };
}
