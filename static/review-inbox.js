import {t as $t, text as $text, prop as $prop, errorText} from './i18n.js';
import {hubIcon, setIconButton} from './actions-menu.js';
import {compactTime, fileThumb, roundLabel, unfinishedAnswer} from './review-round.js';
import {decisionText} from './review-result.js';

const $ = id => document.getElementById(id);

// One row of the left column while reviewing: what it is, its state, and small actions beside it.
export function queueRow({el, button, pressed, fileURL}, {id, name, path, picture, line, state, at, chosen, choose, actions = []}) {
  const row = el('article', 'queue-row'), open = button('', choose, 'queue-open'), body = el('span', 'queue-text');
  row.dataset.asset = id;
  const status = el('small', 'queue-state'), draft = el('b', 'queue-draft', $t('unsaved_changes'));
  draft.hidden = true;
  const time = el('time', '', compactTime.format(new Date(at)));
  time.dateTime = at;
  status.append(draft, el('span', '', state), time);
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

// The requests that wait for an answer or for delivery. Choosing one is what the rest of the screen shows.
export function makeReviewQueue({
  api, jsonPost, el, button, pressed, fileURL, copy, beforeSend, onDelivered, onDismissed, hasDraft, onChoose, onEmpty,
  getTarget, isOpen, mayChoose, onCounts, feedback, showCopyPreview, hideCopyPreview, isWorking, setWorking, syncControls, statuses,
}) {
  const list = $('inbox-cards'), count = $('inbox-count'), retry = $('inbox-retry');
  const send = $('inbox-send'), copyPrompt = $('inbox-copy-prompt'), mark = $('inbox-mark-sent'), onward = $('review-next');
  send.prepend(hubIcon('send'));
  copyPrompt.prepend(hubIcon('copy'));
  mark.prepend(hubIcon('check'));
  $prop(mark, 'title', $t('move_copied_to_delivery_history'));

  let readyIds = [], listRequest = 0, copied = null;
  // The request on show, what it asked when it was shown, and the ones to show first when the list comes in.
  let chosen = null, shownStamp = null, wanted = [];
  // The saved request that stays on show while the next one is offered.
  let offeredAfter = null;

  function updateControls() {
    const busy = isWorking();
    send.disabled = busy || !getTarget() || !readyIds.length;
    copyPrompt.disabled = busy || !readyIds.length;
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
      actions.push(setIconButton(button('', () => markCopiedSent({[row.asset_id]: row.updated_at}), 'quiet'), 'check', $t('mark_as_delivered')));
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
    retry.hidden = true;
    count.dataset.error = false;
    if (!list.children.length) $text(count, $t('loading_review_queue'));
    try {
      const data = await api('/api/review-queue', {signal: AbortSignal.timeout(10000)});
      if (!current()) return;
      onCounts(data);
      const rows = data.items;
      readyIds = rows.filter(row => row.round_state.deliverable).map(row => row.asset_id);
      $text(count, rows.length ? $t('unchecked_reviewed', {p1: rows.length - readyIds.length, p2: readyIds.length}) : '');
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
      readyIds = [];
      list.replaceChildren(); syncControls();
      count.dataset.error = true;
      $text(count, $t('review_queue_load_failed'));
      retry.hidden = false;
    }
  }

  async function sendReviewed() {
    if (isWorking() || !readyIds.length || !getTarget()) return;
    setWorking(true); syncControls();
    feedback($t('delivering_reviews'));
    try {
      await beforeSend();
      const targetId = getTarget();
      const result = await api('/api/ai/send', jsonPost({
        status: 'actionable',
        asset_ids: readyIds,
        unsent_only: true,
        ...(targetId ? {target_id: targetId} : {}),
      }));
      onCounts(result);
      if (result.sent_count) {
        await onDelivered();
        clearCopy();
        const remain = result.inbox_waiting_count ? $t('unchecked_items_kept', {p1: result.inbox_waiting_count}) : '';
        feedback($t('delivered_to_reviews', {p1: result.target_label, p2: result.sent_count, p3: remain}));
        if (isOpen()) await loadList();
      } else {
        feedback($t('there_are_no_completed_reviews_to_send'));
      }
    } catch (error) {
      feedback(errorText(error), true);
    } finally {
      setWorking(false); syncControls();
    }
  }

  async function markCopiedSent(versions) {
    if (isWorking() || !versions) return;
    setWorking(true); syncControls();
    try {
      const result = await api('/api/ai/send', jsonPost({mark_sent: true, review_versions: versions}));
      onCounts(result);
      if (result.sent_count) await onDelivered();
      clearCopy();
      feedback(result.sent_count
        ? $t('reviews_marked_as_delivered', {p1: result.sent_count})
        : $t('the_reviews_have_already_been_sent_or'));
      if (isOpen()) await loadList();
    } catch (error) {
      feedback(errorText(error), true);
    } finally {
      setWorking(false); syncControls();
    }
  }

  retry.onclick = () => loadList();
  send.onclick = sendReviewed;
  copyPrompt.onclick = async () => {
    if (isWorking() || !readyIds.length) return;
    setWorking(true); syncControls();
    try {
      await beforeSend();
      const result = await api('/api/ai/send', jsonPost({status: 'actionable', asset_ids: readyIds, unsent_only: true, dry_run: true}));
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
  mark.onclick = () => markCopiedSent(copied);

  return {
    loadList, updateControls, clearCopy, paintDrafts,
    chosen: () => chosen,
    // The requests to show first when the list comes in, the most wanted one first.
    want(...ids) { wanted = ids.filter(Boolean); },
    // Something else took the screen, so the next choice has to be shown again even if it is the same.
    forget() { shownStamp = null; },
    cancel() { listRequest++; shownStamp = offeredAfter = null; offer(null); clearCopy(); },
  };
}
