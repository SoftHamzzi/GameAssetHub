import {attachmentKinds} from './review-attachments.js';

const $ = id => document.getElementById(id);
const reviewChoices = [['approved', '승인'], ['changes', '수정요청'], ['hold', '보류']];
const statusLabels = {unreviewed: '미검토', approved: '승인', changes: '수정요청', hold: '보류'};

export function makeInboxPanel({
  api, jsonPost, el, button, pressed, dot, fileURL, copy,
  beforeSend, jumpToAsset, openEditor, onReviewSaved,
  getTarget, isOpen, closeDialog, onCounts, feedback,
  showCopyPreview, hideCopyPreview, isWorking, setWorking, syncControls,
}) {
  const filters = $('inbox-filters'), cards = $('inbox-cards');
  const send = $('inbox-send'), copyPrompt = $('inbox-copy-prompt'), mark = $('inbox-mark-sent');

  let scope = 'all', waitingCount = 0, reviewedCount = 0;
  let listRequest = 0, rows = [], copied = null;
  const drafts = new Map();

  function updateCounts(data) {
    waitingCount = Number(data.inbox_waiting_count) || 0;
    reviewedCount = Number(data.inbox_reviewed_count) || 0;
    $('inbox-count').textContent = `미확인 ${waitingCount}건 · 검토 완료 ${reviewedCount}건`;
    send.textContent = reviewedCount ? `검토한 ${reviewedCount}건 AI 전달` : '검토한 항목 AI 전달';
  }

  function updateControls() {
    const busy = isWorking();
    const hasTarget = Boolean(getTarget());
    send.disabled = busy || !hasTarget || !reviewedCount;
    copyPrompt.disabled = busy || !reviewedCount;
    mark.hidden = !copied;
    mark.disabled = busy;
    for (const btn of cards.querySelectorAll('button')) {
      btn.disabled = busy || (btn.dataset.send !== undefined && !hasTarget);
    }
  }

  function clearCopy() { copied = null; hideCopyPreview(); }

  function draftFor(row) {
    const existing = drafts.get(row.asset_id);
    if (existing && existing.base === row.updated_at) return existing;
    const initial = {
      status: row.inbox_state === 'reviewed' ? row.status : (row.status !== 'unreviewed' ? row.status : 'approved'),
      notes: row.note ?? '',
      tags: [...(row.tags ?? [])],
      base: row.updated_at ?? null,
    };
    drafts.set(row.asset_id, initial);
    return initial;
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
        notes: draft.notes,
        tags: draft.tags,
        base_updated_at: draft.base,
      }), headers => {
        latestCounts = {
          unsent_count: Number(headers.get('X-Asset-Hub-Unsent-Count')),
          pending_count: Number(headers.get('X-Asset-Hub-Pending-Count')),
          inbox_count: Number(headers.get('X-Asset-Hub-Inbox-Count')),
          inbox_waiting_count: Number(headers.get('X-Asset-Hub-Inbox-Waiting-Count')),
          inbox_reviewed_count: Number(headers.get('X-Asset-Hub-Inbox-Reviewed-Count')),
          badge_count: Number(headers.get('X-Asset-Hub-Badge-Count')),
        };
      });
      drafts.delete(row.asset_id);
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
    card.dataset.state = row.inbox_state;

    const head = el('div', 'handoff-card-head inbox-card-head');
    const ident = el('div', 'inbox-ident');
    if (row.thumbnail) {
      const thumb = el('img', 'inbox-thumb');
      thumb.src = fileURL(row.thumbnail);
      thumb.loading = 'lazy';
      thumb.alt = row.name;
      ident.append(thumb);
    }
    const meta = el('div', 'inbox-meta');
    const name = el('strong', '', row.name);
    name.title = row.asset_id;
    const sub = el('span', 'inbox-path', row.path);
    meta.append(name, sub);
    ident.append(meta);

    const right = el('div', 'inbox-head-right');
    const state = el('span', 'handoff-status');
    const statusDot = dot(row.inbox_state === 'reviewed' ? row.status : 'unreviewed');
    const stateLabel = row.inbox_state === 'reviewed'
      ? `${statusLabels[row.status] ?? row.status} · 검토 완료`
      : '미확인';
    state.append(statusDot, document.createTextNode(stateLabel));
    const dismissBtn = button('×', () => dismissItem(row), 'quiet square inbox-dismiss');
    dismissBtn.title = '검토 대기함에서 제외';
    dismissBtn.setAttribute('aria-label', `${row.name} 제외`);
    right.append(state, dismissBtn);
    head.append(ident, right);
    card.append(head);

    if (row.request_summary) {
      card.append(el('p', 'inbox-request-note', `AI 요청: ${row.request_summary}`));
    }

    if (row.attachments?.length) {
      const list = el('div', 'handoff-thumbs');
      for (const item of row.attachments) {
        const image = el('img');
        image.src = fileURL(item.path);
        image.loading = 'lazy';
        image.alt = attachmentKinds[item.kind];
        image.title = `${attachmentKinds[item.kind]} · ${item.absolute_path}`;
        list.append(image);
      }
      card.append(list);
    }

    const navActions = el('div', 'actions inbox-nav-actions');
    navActions.append(button('찾아가기', async () => {
      closeDialog();
      await jumpToAsset(row.asset_id, row.preview_file);
    }, 'quiet'));
    if (row.preview_file && ['image', 'model', 'blend'].includes(row.preview_kind)) {
      navActions.append(button('수정 창 열기', async () => {
        closeDialog();
        await openEditor(row);
      }, 'quiet'));
    }
    card.append(navActions);

    const draft = draftFor(row);
    const editor = el('div', 'inbox-editor');
    const choices = el('div', 'review-buttons inbox-choices');
    choices.setAttribute('role', 'group');
    choices.setAttribute('aria-label', `${row.name} 검토 결과`);
    for (const [value, label] of reviewChoices) {
      const btn = button(label, () => {
        draft.status = value;
        for (const item of choices.children) pressed(item, item.dataset.status === draft.status);
      }, 'status-choice');
      btn.dataset.status = value;
      pressed(btn, draft.status === value);
      choices.append(btn);
    }

    const note = el('textarea', 'inbox-note-input');
    note.rows = 2;
    note.placeholder = '리뷰 메모를 입력하고 저장하세요 (승인 시 비워도 됩니다)';
    note.setAttribute('aria-label', `${row.name} 리뷰 메모`);
    note.value = draft.notes;
    note.oninput = () => { draft.notes = note.value; };
    note.onkeydown = event => {
      if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
        event.preventDefault();
        saveInline(row, draft, false);
      }
    };

    const saveRow = el('div', 'actions inbox-save-row');
    const saveBtn = button('리뷰 저장', () => saveInline(row, draft, false), 'primary');
    const saveSendBtn = button('저장 후 바로 전송', () => saveInline(row, draft, true), 'quiet');
    saveSendBtn.dataset.send = '';
    saveRow.append(saveBtn, saveSendBtn);

    editor.append(choices, note, saveRow);
    card.append(editor);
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
    if (isWorking() || !reviewedCount) return;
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
      clearCopy();
      feedback(result.sent_count
        ? `검토한 ${result.sent_count}건을 전달 완료로 처리했어요.`
        : '복사한 뒤 리뷰가 바뀌었어요. 최신 결과를 다시 복사하세요.');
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
    if (isWorking() || !reviewedCount) return;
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
    cancel() { listRequest++; clearCopy(); },
  };
}
