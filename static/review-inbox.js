import {attachmentChip, filterImageFiles, insertImageRef, spliceRefs} from './review-attachments.js';
import {hubIcon, setIconButton} from './actions-menu.js';
import {lockRound, requestPictures, roundBadge, roundPresentation, sentRound} from './review-round.js';
import {choiceDraft, choiceFields, choiceInput, choiceText, dropChoiceRef, previousReviewNote, reviewChoice, setChoiceText} from './studio-inspector.js';

const $ = id => document.getElementById(id);
const reviewChoices = [['approved', '승인'], ['changes', '수정요청'], ['hold', '보류']];
const statusLabels = {unreviewed: '미검토', approved: '승인', changes: '수정요청', hold: '보류'};

export function makeInboxPanel({
  api, jsonPost, el, button, pressed, fileURL, copy,
  beforeSend, jumpToAsset, openReviewPicture, currentPicture, dock, openEditor, onReviewSaved, onDelivered,
  uploadAttachment, removeAttachment, openAttachments, dropZone,
  getTarget, isOpen, closeDialog, onCounts, feedback,
  showCopyPreview, hideCopyPreview, isWorking, setWorking, syncControls,
}) {
  const filters = $('inbox-filters'), cards = $('inbox-cards');
  const send = $('inbox-send'), copyPrompt = $('inbox-copy-prompt'), mark = $('inbox-mark-sent');

  let scope = 'all', waitingCount = 0, reviewedCount = 0, sendableCount = 0;
  let listRequest = 0, rows = [], copied = null;
  const drafts = new Map();
  const edits = new Map();
  // Sketches saved outside this dialog: asset id -> refs to put into its note when the card is drawn again.
  const pendingRefs = new Map();
  let focusAsset = null;

  function updateCounts(data) {
    waitingCount = Number(data.inbox_waiting_count) || 0;
    reviewedCount = Number(data.inbox_reviewed_count) || 0;
    sendableCount = Number(data.inbox_sendable_count) || 0;
    const delivered = Number(data.inbox_delivered_count) || 0;
    $('inbox-count').textContent = `미확인 ${waitingCount}건 · 검토 완료 ${reviewedCount}건${delivered ? ` · 보냄 ${delivered}건` : ''}`;
    send.textContent = sendableCount ? `검토한 ${sendableCount}건 AI 전달` : '검토한 항목 AI 전달';
  }

  function updateControls() {
    const busy = isWorking();
    const hasTarget = Boolean(getTarget());
    send.disabled = busy || !hasTarget || !sendableCount;
    copyPrompt.disabled = busy || !sendableCount;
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

  async function saveInline(row, draft, andSend = false) {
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
          pending_count: Number(headers.get('X-Asset-Hub-Pending-Count')),
          inbox_count: Number(headers.get('X-Asset-Hub-Inbox-Count')),
          inbox_waiting_count: Number(headers.get('X-Asset-Hub-Inbox-Waiting-Count')),
          inbox_reviewed_count: Number(headers.get('X-Asset-Hub-Inbox-Reviewed-Count')),
          inbox_sendable_count: Number(headers.get('X-Asset-Hub-Inbox-Sendable-Count')),
          inbox_delivered_count: Number(headers.get('X-Asset-Hub-Inbox-Delivered-Count')),
          badge_count: Number(headers.get('X-Asset-Hub-Badge-Count')),
        };
      });
      drafts.delete(row.asset_id); edits.delete(row.asset_id);
      if (latestCounts) onCounts(latestCounts);
      await onReviewSaved(row.asset_id, saved, latestCounts);
      if (andSend) {
        const targetId = getTarget();
        const result = await api('/api/ai/send', jsonPost({
          status: 'inbox_reviewed',
          asset_ids: [row.asset_id],
          unsent_only: false,
          ...(targetId ? {target_id: targetId} : {}),
        }));
        onCounts(result);
        if (result.sent_count) await onDelivered();
        feedback(result.sent_count
          ? `"${result.target_label}"로 ${row.name} 검토 결과를 바로 전달했어요!`
          : '저장은 완료했지만 전달할 AI 세션이 없어요.', !result.sent_count);
      } else {
        feedback(`${row.name} · ${statusLabels[saved.status]} 저장 완료`);
      }
      if (isOpen()) await loadList();
    } catch (error) {
      feedback(error.message, true);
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
      feedback(`${row.name} 항목을 검토 대기함에서 제외했어요.`);
      if (isOpen()) await loadList();
    } catch (error) {
      feedback(error.message, true);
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
    thumb.title = `${row.name} 썸네일에서 애셋 열기`;
    thumb.setAttribute('aria-label', thumb.title);
    const picture = el(row.thumbnail ? 'img' : 'span', 'inbox-thumb-picture');
    if (row.thumbnail) {
      picture.src = fileURL(row.thumbnail);
      picture.loading = 'lazy';
      picture.alt = '';
    }
    thumb.append(picture, hubIcon('search'));
    const meta = button('', locate, 'inbox-meta');
    meta.title = `${row.name} 애셋 열기 · ${row.path}`;
    meta.setAttribute('aria-label', meta.title);
    const name = el('strong', '', row.name);
    name.title = row.asset_id;
    const sub = el('span', 'inbox-path', row.path);
    meta.append(name, sub);
    ident.append(thumb, meta);

    const right = el('div', 'inbox-head-right');
    const {locked, banner} = roundPresentation(row.round_state, edits.get(row.asset_id) === row.round_state.sent_at);
    right.append(roundBadge(el, banner));
    if (row.request_active && !locked) {
      right.append(setIconButton(button('', () => dismissItem(row), 'quiet inbox-dismiss'), 'close', `${row.name} 검토 대기함에서 제외`));
    }
    head.append(ident, right);
    card.append(head);

    const snapshot = locked ? row.sent_copy : null;
    const request = snapshot ? snapshot.review_request ?? {} : row.choice ?? {};
    const draft = locked ? {status: snapshot?.status ?? row.status, notes: snapshot?.notes ?? row.note,
      ...choiceDraft(snapshot?.choice ?? row.choice, request.recommended, true)} : draftFor(row);
    const editor = el('div', 'inbox-editor');
    const summary = snapshot ? request.summary : row.request_summary;
    const pictures = files => requestPictures({el, button, current: currentPicture, async open(path) {
      const file = await openReviewPicture(row.asset_id, row.preview_file, path, dock);
      if (!locked && file?.asset_id === row.asset_id) draft.focusedFile = file.path;
    }}, files);
    const view = pictures(snapshot ? request.files : row.request_files), strip = view.strip();
    if (strip) card.append(strip);
    if (summary) card.append(view.text('p', 'inbox-request-note', `AI 요청: ${summary}`));
    if (locked) card.append(...view.lockedLinks(request));
    const choices = el('div', 'review-buttons inbox-choices');
    choices.setAttribute('role', 'group');
    choices.setAttribute('aria-label', `${row.name} 검토 결과`);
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
      const list = snapshot ? snapshot.markups ?? [] : row.attachments ?? [];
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
        feedback(`${row.name}에서 첨부 #${number}을 삭제했어요.`);
      } catch (error) {
        feedback(error.message, true);
      } finally {
        setWorking(false); syncControls();
      }
    }
    paintStrip();

    async function attachImages(fileList, key, caret) {
      const images = filterImageFiles(fileList);
      if (!images.length) {
        feedback('PNG, JPEG, WebP 이미지(한 장당 40 MiB 이하)만 첨부할 수 있어요.', true);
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
        feedback(error.message, true);
        return;
      } finally {
        setWorking(false); syncControls();
      }
      if (refs.length) {
        insertImageRef(choiceInput(editor, key), refs, caret);
        feedback(`${row.name}에 사진 ${refs.join(', ')}을 첨부하고 메모에 끼워넣었어요.`);
      }
    }

    const saveRow = el('div', 'actions inbox-save-row');
    const save = () => saveInline(row, draft, false);
    const saveBtn = button('리뷰 저장', save, 'primary');
    const saveSendBtn = button('저장 후 바로 전송', () => saveInline(row, draft, true), 'quiet');
    saveSendBtn.dataset.send = '';
    saveRow.append(saveBtn, saveSendBtn);
    const sketch = row.preview_file && ['image', 'model', 'blend'].includes(row.preview_kind) ? async (key, caret) => {
      draft.carry = true; draft.sketch = {key, caret};
      closeDialog();
      await openEditor({...row, preview_file: draft.focusedFile ?? row.preview_file});
    } : null;
    const answer = reviewChoice({el, button, dropZone, upload: attachImages, sketch, save,
      requestText: locked ? el : view.text, remember() { draft.dirty = true; }},
      request, draft, {locked});
    editor.append(choices);
    if (draft.notes) editor.append(previousReviewNote(el, draft.notes));
    editor.append(chips, answer);
    if (locked) {
      card.append(lockRound(el, editor, button('답변 고치기', () => {
        edits.set(row.asset_id, row.round_state.sent_at);
        const reopened = inboxCard(row);
        card.replaceWith(reopened); syncControls(); choiceInput(reopened)?.focus();
      }, 'quiet round-edit')));
    } else {
      const delivered = sentRound({el, fileURL, pictures}, row.sent_copy);
      if (delivered) card.append(delivered);
      editor.append(saveRow);
      card.append(editor);
    }
    return card;
  }

  async function loadList() {
    const request = ++listRequest;
    try {
      const data = await api(`/api/review-inbox?${new URLSearchParams({scope})}`);
      if (request !== listRequest || !isOpen()) return;
      onCounts(data);
      rows = data.items;
      cards.replaceChildren(...rows.map(inboxCard));
      $('inbox-empty').hidden = Boolean(rows.length);
      syncControls();
      const card = focusAsset && [...cards.children].find(node => node.dataset.asset === focusAsset);
      focusAsset = null;
      if (card) { card.scrollIntoView({block: 'nearest'}); choiceInput(card)?.focus(); }
    } catch (error) {
      if (request === listRequest && isOpen()) feedback(error.message, true);
    }
  }

  function reset(nextScope = 'all') {
    scope = nextScope;
    rows = [];
    cards.replaceChildren();
    $('inbox-count').textContent = '검토 대기 목록 확인 중…';
    $('inbox-empty').hidden = true;
    for (const filter of filters.children) pressed(filter, filter.dataset.scope === scope);
    clearCopy();
  }

  async function sendReviewed() {
    if (isWorking() || !sendableCount) return;
    setWorking(true); syncControls();
    try {
      await beforeSend();
      const targetId = getTarget();
      const result = await api('/api/ai/send', jsonPost({
        status: 'inbox_reviewed',
        unsent_only: true,
        ...(targetId ? {target_id: targetId} : {}),
      }));
      onCounts(result);
      if (result.sent_count) {
        await onDelivered();
        clearCopy();
        const remain = result.inbox_waiting_count ? ` (미확인 ${result.inbox_waiting_count}건은 유지됨)` : '';
        feedback(`"${result.target_label}"로 검토한 ${result.sent_count}건만 전달했어요!${remain}`);
        if (isOpen()) await loadList();
      } else {
        feedback('전달할 검토 완료 항목이 없어요. 먼저 리뷰를 저장하세요.');
      }
    } catch (error) {
      feedback(error.message, true);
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
        ? `검토한 ${result.sent_count}건을 전달 완료로 처리했어요.`
        : '이미 보냈거나 복사한 뒤 리뷰가 바뀌었어요.');
      if (isOpen()) await loadList();
    } catch (error) {
      feedback(error.message, true);
    } finally {
      setWorking(false); syncControls();
    }
  }

  filters.onclick = event => {
    const choice = event.target.closest('button[data-scope]');
    if (!choice || choice.dataset.scope === scope) return;
    scope = choice.dataset.scope;
    for (const filter of filters.children) pressed(filter, filter === choice);
    clearCopy();
    loadList();
  };
  send.onclick = sendReviewed;
  copyPrompt.onclick = async () => {
    if (isWorking() || !sendableCount) return;
    setWorking(true); syncControls();
    try {
      await beforeSend();
      const result = await api('/api/ai/send', jsonPost({status: 'inbox_reviewed', unsent_only: true, dry_run: true}));
      onCounts(result);
      if (!result.prompt) { feedback('복사할 검토 완료 항목이 없어요.'); return; }
      copied = result.review_versions;
      if (await copy(result.prompt, `검토한 ${result.queued_count}건의 프롬프트를 복사했어요.`)) {
        hideCopyPreview();
        feedback(`검토한 ${result.queued_count}건의 프롬프트를 복사했어요. 붙여넣은 뒤 전달 완료를 누르세요.`);
      } else {
        showCopyPreview(result.prompt);
      }
    } catch (error) {
      feedback(error.message, true);
    } finally {
      setWorking(false); syncControls();
    }
  };
  mark.onclick = () => markCopiedSent(copied);

  return {
    reset,
    loadList,
    updateCounts,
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
