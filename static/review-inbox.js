import {t as $t, text as $text, prop as $prop, attr as $attr, errorText, message, joined, bound} from './i18n.js';
import {attachmentChip, filterImageFiles, insertImageRef, spliceRefs} from './review-attachments.js';
import {hubIcon, setIconButton} from './actions-menu.js';
import {requestPictures, roundBadge, sentRound} from './review-round.js';
import {choiceDraft, choiceFields, choiceInput, choiceText, dropChoiceRef, previousReviewNote, reviewChoice, setChoiceText} from './studio-inspector.js';

const $ = id => document.getElementById(id);
const reviewChoices = [['approved', $t('approved')], ['changes', $t('changes_requested')], ['hold', $t('on_hold')]];
const statusLabels = {unreviewed: $t('unreviewed'), approved: $t('approved'), changes: $t('changes_requested'), hold: $t('on_hold')};

export function makeInboxPanel({
  api, jsonPost, el, button, pressed, fileURL, copy,
  beforeSend, jumpToAsset, openReviewPicture, currentPicture, dock, openEditor, onReviewSaved, onDelivered,
  uploadAttachment, removeAttachment, openAttachments, dropZone,
  getTarget, isOpen, closeDialog, onCounts, feedback,
  showCopyPreview, hideCopyPreview, isWorking, setWorking, syncControls,
}) {
  const cards = $('inbox-cards'), count = $('inbox-count'), retry = $('inbox-retry');
  const send = $('inbox-send'), copyPrompt = $('inbox-copy-prompt'), mark = $('inbox-mark-sent');
  send.prepend(hubIcon('send'));
  copyPrompt.prepend(hubIcon('copy'));
  mark.prepend(hubIcon('check'));
  $prop(mark, 'title', $t('move_copied_to_delivery_history'));

  let readyIds = [], listRequest = 0, copied = null;
  const drafts = new Map();
  // Sketches saved outside this dialog: asset id -> refs to put into its note when the card is drawn again.
  const pendingRefs = new Map();
  let focusAsset = null;


  function updateControls() {
    const busy = isWorking();
    const hasTarget = Boolean(getTarget());
    send.disabled = busy || !hasTarget || !readyIds.length;
    copyPrompt.disabled = busy || !readyIds.length;
    mark.hidden = !copied;
    mark.disabled = busy;
    for (const btn of cards.querySelectorAll('button')) {
      btn.disabled = busy || (btn.dataset.send !== undefined && !hasTarget);
    }
    for (const choice of cards.querySelectorAll('.review-choice')) choice.inert = busy;
  }

  function clearCopy() { copied = null; hideCopyPreview(); }

  function draftFor(row) {
    let draft = drafts.get(row.asset_id);
    // A draft carried through a sketch round trip keeps its text; the sketch only moved the review version.
    if (draft?.carry && draft.requestedAt === row.requested_at) draft.base = row.updated_at ?? null;
    else if (!draft || draft.base !== (row.updated_at ?? null) || draft.requestedAt !== row.requested_at) {
      draft = {
        status: row.inbox_state === 'reviewed' ? row.status : (row.status !== 'unreviewed' ? row.status : 'approved'),
        statusTouched: row.inbox_state === 'reviewed' || row.status !== 'unreviewed',
        notes: row.note ?? '',
        tags: [...(row.tags ?? [])],
        base: row.updated_at ?? null,
        requestedAt: row.requested_at,
        ...choiceDraft(row.choice, row.choice?.recommended, row.choice_saved),
      };
      drafts.set(row.asset_id, draft);
    }
    const refs = pendingRefs.get(row.asset_id);
    if (refs) {
      pendingRefs.delete(row.asset_id);
      const {key = '', caret} = draft.sketch ?? {};
      setChoiceText(draft, key, spliceRefs(choiceText(draft, key), refs, caret?.start, caret?.end).text);
      draft.activeField = key; draft.dirty = true;
      if (!draft.statusTouched) { draft.status = 'changes'; draft.statusTouched = true; }
    }
    draft.carry = false; draft.sketch = null;
    return draft;
  }

  async function saveInline(row, draft, andSend, status) {
    if (isWorking()) return;
    setWorking(true); syncControls();
    try {
      await beforeSend();
      let latestCounts = null;
      const saved = await api('/api/review', jsonPost({
        asset_id: row.asset_id,
        status: draft.status,
        tags: draft.tags,
        base_updated_at: draft.base,
        base_requested_at: draft.requestedAt,
        focused_file: draft.focusedFile ?? row.preview_file ?? null,
        ...choiceFields(draft),
      }), headers => {
        latestCounts = {
          unsent_count: Number(headers.get('X-Asset-Hub-Unsent-Count')),
          badge_count: Number(headers.get('X-Asset-Hub-Badge-Count')),
        };
      });
      drafts.delete(row.asset_id);
      if (latestCounts) onCounts(latestCounts);
      await onReviewSaved(row.asset_id, saved);
      if (andSend) {
        feedback($t('delivering_saved_review'), false, status);
        const targetId = getTarget();
        const result = await api('/api/ai/send', jsonPost({
          status: 'actionable',
          asset_ids: [row.asset_id],
          unsent_only: false,
          ...(targetId ? {target_id: targetId} : {}),
        }));
        onCounts(result);
        if (result.sent_count) await onDelivered();
        const outcome = result.sent_count
          ? $t('sent_the_review_for_to', {p1: result.target_label, p2: row.name})
          : $t('saved_but_no_ai_session_is_available');
        feedback(saved.warning ? joined([outcome, message(saved.warning)], '\n') : outcome,
          !result.sent_count || Boolean(saved.warning));
      } else {
        feedback(saved.warning ? message(saved.warning) : $t('saved_2', {p1: row.name, p2: statusLabels[saved.status]}), Boolean(saved.warning));
      }
      if (isOpen()) await loadList();
    } catch (error) {
      feedback(errorText(error), true, status);
    } finally {
      setWorking(false); syncControls();
    }
  }

  async function dismissItem(row) {
    if (isWorking()) return;
    setWorking(true); syncControls();
    try {
      const result = await api('/api/review-inbox/dismiss', jsonPost({asset_ids: [row.asset_id]}));
      drafts.delete(row.asset_id);
      onCounts(result);
      feedback($t('removed_from_the_review_queue', {p1: row.name}));
      if (isOpen()) await loadList();
    } catch (error) {
      feedback(errorText(error), true);
    } finally {
      setWorking(false); syncControls();
    }
  }

  function inboxCard(row) {
    const card = el('article', 'handoff-card inbox-card');
    card.dataset.state = row.inbox_state; card.dataset.asset = row.asset_id;

    const head = el('div', 'handoff-card-head inbox-card-head');
    const ident = el('div', 'inbox-ident');
    const locate = async () => {
      closeDialog();
      await jumpToAsset(row.asset_id, row.preview_file);
    };
    const thumb = button('', locate, 'inbox-thumb');
    $prop(thumb, 'title', $t('open_from_its_thumbnail', {p1: row.name}));
    $attr(thumb, 'aria-label', bound(thumb, 'title'));
    const picture = el(row.thumbnail ? 'img' : 'span', 'inbox-thumb-picture');
    if (row.thumbnail) {
      picture.src = fileURL(row.thumbnail);
      picture.loading = 'lazy';
      $prop(picture, 'alt', '');
    }
    thumb.append(picture, hubIcon('search'));
    const meta = button('', locate, 'inbox-meta');
    $prop(meta, 'title', $t('open_asset', {p1: row.name, p2: row.path}));
    $attr(meta, 'aria-label', bound(meta, 'title'));
    const name = el('strong', '', row.name);
    $prop(name, 'title', row.asset_id);
    const sub = el('span', 'inbox-path', row.path);
    meta.append(name, sub);
    ident.append(thumb, meta);

    const right = el('div', 'inbox-head-right');
    right.append(roundBadge(el, row.round_state));
    if (row.request_active) {
      right.append(setIconButton(button('', () => dismissItem(row), 'quiet inbox-dismiss'), 'close', $t('remove_from_the_review_queue', {p1: row.name})));
    }
    head.append(ident, right);
    card.append(head);

    const request = row.choice ?? {};
    const draft = draftFor(row);
    const editor = el('div', 'inbox-editor');
    const pictures = files => requestPictures({el, button, current: currentPicture, async open(path) {
      const file = await openReviewPicture(row.asset_id, row.preview_file, path, dock);
      if (file?.asset_id === row.asset_id) draft.focusedFile = file.path;
    }}, files);
    const view = pictures(row.request_files);
    const requestSection = view.request({...request, summary: row.request_summary});
    if (requestSection) card.append(requestSection);
    editor.classList.add('review-answer');
    editor.append(el('h3', 'review-heading', $t('my_answer')));
    const choices = el('div', 'review-buttons inbox-choices');
    choices.setAttribute('role', 'group');
    $attr(choices, 'aria-label', $t('review_result_for', {p1: row.name}));
    function paintChoices() {
      for (const item of choices.children) pressed(item, item.dataset.status === draft.status);
    }
    for (const [value, label] of reviewChoices) {
      const btn = button(label, () => {
        draft.status = value;
        draft.statusTouched = true;
        draft.dirty = true;
        paintChoices();
      }, 'status-choice');
      btn.dataset.status = value;
      choices.append(btn);
    }
    paintChoices();

    const chips = el('div', 'attachment-chips inbox-attachments');
    function paintStrip() {
      const list = row.attachments ?? [];
      chips.hidden = !list.length;
      chips.replaceChildren(...list.map((item, index) => {
        const ref = item.ref ?? `#${index + 1}`;
        return attachmentChip({el, button, fileURL, item, ref,
          view: () => openAttachments(list, index, row.asset_id),
          insert: () => insertImageRef(choiceInput(editor), ref),
          remove: () => removeImage(item, Number(ref.slice(1)))}).chip;
      }));
    }
    function applyAttachments(result) {
      row.attachments = result.markups;
      row.updated_at = draft.base = result.review.updated_at;
      onCounts(result);
      paintStrip();
    }
    async function removeImage(item, number) {
      if (isWorking()) return;
      setWorking(true); syncControls();
      try {
        await beforeSend();
        applyAttachments(await removeAttachment(row.asset_id, item));
        dropChoiceRef(editor, number);
        feedback($t('removed_attachment_from', {p1: row.name, p2: number}));
      } catch (error) {
        feedback(errorText(error), true);
      } finally {
        setWorking(false); syncControls();
      }
    }
    paintStrip();

    async function attachImages(fileList, key, caret) {
      const images = filterImageFiles(fileList);
      if (!images.length) {
        feedback($t('only_png_jpeg_or_webp_images_up'), true);
        return;
      }
      if (isWorking()) return;
      setWorking(true); syncControls();
      const refs = [];
      try {
        await beforeSend();
        let lastResult = null;
        for (const file of images) {
          lastResult = await uploadAttachment(row.asset_id, file, {kind: 'photo'});
          refs.push(`#${lastResult.markups.length}`);
        }
        if (lastResult) {
          if (!draft.statusTouched) {
            draft.status = lastResult.review.status === 'unreviewed' ? 'changes' : lastResult.review.status;
            draft.statusTouched = true;
            paintChoices();
          }
          applyAttachments(lastResult);
        }
      } catch (error) {
        feedback(errorText(error), true);
        return;
      } finally {
        setWorking(false); syncControls();
      }
      if (refs.length) {
        insertImageRef(choiceInput(editor, key), refs, caret);
        feedback($t('attached_photos_to_and_inserted_in_the', {p1: row.name, p2: refs.join(', ')}));
      }
    }

    const saveRow = el('div', 'actions inbox-save-row');
    const saveStatus = el('p', 'ai-action-result'); saveStatus.role = 'status';
    const save = () => saveInline(row, draft, false, saveStatus);
    const saveBtn = setIconButton(button('', save, 'primary'), 'save', $t('save_review'));
    const saveSendBtn = setIconButton(button('', () => saveInline(row, draft, true, saveStatus), 'quiet'), 'send', $t('save_and_send_now'));
    saveSendBtn.dataset.send = '';
    saveRow.append(saveBtn, saveSendBtn);
    if (row.round_state.deliverable) {
      const confirm = () => markCopiedSent({[row.asset_id]: row.updated_at});
      saveRow.append(setIconButton(button('', confirm, 'quiet'), 'check', $t('mark_as_delivered')));
    }
    const sketch = row.preview_file && ['image', 'model', 'blend'].includes(row.preview_kind) ? async (key, caret) => {
      draft.carry = true; draft.sketch = {key, caret};
      closeDialog();
      await openEditor({...row, preview_file: draft.focusedFile ?? row.preview_file});
    } : null;
    const answer = reviewChoice({el, button, dropZone, upload: attachImages, sketch, save,
      requestText: view.text, remember() { draft.dirty = true; }},
      request, draft);
    editor.append(choices);
    if (draft.notes) editor.append(previousReviewNote(el, draft.notes));
    editor.append(chips, answer);
    const delivered = sentRound({el, fileURL, pictures}, row.sent_copy);
    editor.append(saveRow, saveStatus);
    card.append(editor);
    if (delivered) card.append(delivered);
    return card;
  }

  async function loadList() {
    const request = ++listRequest;
    const current = () => request === listRequest && isOpen();
    retry.hidden = true;
    count.dataset.error = false;
    $text(count, $t('loading_review_queue'));
    readyIds = [];
    cards.replaceChildren();
    syncControls();
    try {
      const data = await api('/api/review-queue', {signal: AbortSignal.timeout(10000)});
      if (!current()) return;
      onCounts(data);
      const rows = data.items;
      readyIds = rows.filter(row => row.round_state.deliverable).map(row => row.asset_id);
      $text(count, rows.length ? $t('unchecked_reviewed', {p1: rows.length - readyIds.length, p2: readyIds.length})
        : $t('no_reviews_or_deliveries'));
      cards.replaceChildren(...rows.map(inboxCard));
      syncControls();
      const card = focusAsset && [...cards.children].find(node => node.dataset.asset === focusAsset);
      focusAsset = null;
      if (card) { card.scrollIntoView({block: 'nearest'}); choiceInput(card)?.focus(); }
    } catch {
      if (!current()) return;
      count.dataset.error = true;
      $text(count, $t('review_queue_load_failed'));
      retry.hidden = false;
    }
  }

  function reset() {
    readyIds = [];
    cards.replaceChildren();
    clearCopy();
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

  retry.onclick = loadList;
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
    reset,
    loadList,
    updateControls,
    clearCopy,
    hasDraft() {
      if (pendingRefs.size) return true;
      for (const draft of drafts.values()) if (draft.dirty) return true;
      return false;
    },
    queueRef(assetId, ref) { pendingRefs.set(assetId, [...(pendingRefs.get(assetId) ?? []), ref]); focusAsset = assetId; },
    cancel() { listRequest++; clearCopy(); },
  };
}
