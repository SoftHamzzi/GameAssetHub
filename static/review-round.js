const dateFormat = new Intl.DateTimeFormat('ko-KR', {dateStyle: 'medium', timeStyle: 'short'});
const reviewLabels = {approved: '승인', changes: '수정요청', hold: '보류'};

function time(el, stamp, prefix) {
  const date = new Date(stamp);
  if (!stamp || !Number.isFinite(date.getTime())) return null;
  const node = el('time', '', `${prefix}${dateFormat.format(date)}`);
  node.dateTime = stamp;
  return node;
}

export function roundBadge(el, info, {compact = false} = {}) {
  if (!info) return null;
  const phrase = `판 ${info.round} · ${info.label}`;
  const node = el(compact ? 'small' : 'div', `round-badge${compact ? ' round-compact' : ''}`);
  node.dataset.roundState = info.state;
  if (compact && !info.editable) node.classList.add('round-locked');
  node.append(el(compact ? 'span' : 'strong', '', phrase));
  const details = [];
  if (info.requested_at) details.push(time(el, info.requested_at, '도착 '));
  if (info.sent_at) details.push(time(el, info.sent_at, '보낸 시각 '));
  if (info.at !== info.sent_at && info.at !== info.requested_at) details.push(time(el, info.at, ''));
  for (const detail of details.filter(Boolean)) if (!compact) node.append(detail);
  if (info.ai_note && !compact) node.append(el('p', '', info.ai_note));
  node.title = [phrase, ...details.filter(Boolean).map(item => item.textContent), info.ai_note].filter(Boolean).join(' · ');
  return node;
}

export function roundPresentation(info, reopened) {
  const wasSent = info && !info.editable;
  return {
    locked: Boolean(wasSent && !reopened),
    banner: wasSent && reopened ? {...info, state: 'corrected', label: '고침, 다시 보내야 함',
      ai_note: null} : info,
  };
}

export function lockRound(el, form, edit) {
  const region = el('div', 'locked-review');
  region.setAttribute('role', 'group');
  region.setAttribute('aria-label', '보낸 답변, 읽기 전용');
  form.classList.add('round-locked');
  form.inert = true;
  region.append(el('strong', 'round-stamp', '보냄'), form, edit);
  return region;
}

export function sentRound({el, fileURL}, snapshot) {
  if (!snapshot) return null;
  const details = el('details', 'sent-round');
  const header = el('summary');
  header.append(el('strong', 'round-stamp', '보냄'), document.createTextNode(' 보낸 답변'));
  details.append(header);
  const choice = snapshot.choice ?? {}, request = snapshot.review_request ?? {};
  const status = reviewLabels[snapshot.status];
  if (status) details.append(el('strong', '', status));
  if (request.question) details.append(el('p', 'round-question', request.question));
  const choices = el('ul', 'sent-options');
  for (const option of request.options ?? []) {
    const entry = el('li', '', `${(choice.picked ?? []).includes(option.key) ? '☑' : '☐'} ${option.key}  ${option.label}`);
    if (choice.option_notes?.[option.key]) entry.append(el('p', '', choice.option_notes[option.key]));
    choices.append(entry);
  }
  if (choice.other || choice.other_checked) choices.append(el('li', '', `☑ 기타${choice.other ? `: ${choice.other}` : ''}`));
  if (choices.children.length) details.append(choices);
  if (choice.reason) details.append(el('p', '', `이유: ${choice.reason}`));
  if (snapshot.notes) details.append(el('p', '', `메모: ${snapshot.notes}`));
  if (snapshot.markups?.length) {
    const pictures = el('div', 'attachment-chips');
    snapshot.markups.forEach((item, index) => {
      const ref = el('a', 'attachment-thumb'); ref.href = fileURL(item.path);
      ref.target = '_blank'; ref.rel = 'noopener'; ref.title = item.note || '보낸 첨부 이미지 열기';
      const image = el('img'); image.src = ref.href; image.alt = `#${index + 1} ${ref.title}`; image.loading = 'lazy';
      ref.append(image); pictures.append(ref);
    });
    details.append(pictures);
  }
  return details;
}
