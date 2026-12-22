"""The state of a review round is shared by the catalog, editors, and delivery."""

ANSWERED_STATUSES = ('approved', 'changes', 'hold')
LABELS = {
    'waiting': '새 요청, 답 기다림',
    'unsent': '답함, 아직 안 보냄',
    'sent': '보냄, AI 처리 중',
    'acknowledged': 'AI가 받음',
    'handled': '처리 끝',
    'corrected': '고침, 다시 보내야 함',
}
DELIVERABLE = frozenset(('unsent', 'corrected'))
FOLDED = frozenset(('sent', 'acknowledged', 'handled'))


def after(later, earlier):
    return isinstance(later, str) and (earlier is None or isinstance(earlier, str) and later > earlier)


def answered_after_request(req):
    return req.get('requested_at') is not None and after(req.get('reviewed_at'), req['requested_at'])


def answer_time(record):
    if record.get('status') not in ANSWERED_STATUSES:
        return None
    req = record.get('review_request', {})
    if 'answered_at' in record:
        answered = record['answered_at']
        return answered if after(answered, req.get('requested_at')) else None
    if req.get('requested_at'):
        return req.get('reviewed_at') if answered_after_request(req) else None
    return record.get('updated_at') or record.get('sent_at')


def round_state(record):
    req = record.get('review_request', {})
    requested = req.get('requested_at')
    answered = answer_time(record)
    copy = record.get('sent_copy', {})
    sent = copy.get('sent_at') or record.get('sent_at')
    corrected = sent and after(answered, copy.get('answered_at') or sent)
    acknowledged = record.get('acknowledged_at')
    handled = record.get('handled_at')
    if handled and record.get('archived_at'):
        state, when = 'handled', handled
    elif requested and not answered:
        if not req.get('active') and not record.get('archived_at'):
            return None
        state, when = 'waiting', requested
    elif not answered and record.get('status') not in ANSWERED_STATUSES:
        return None
    elif not sent:
        state, when = 'unsent', answered
    elif corrected:
        state, when = 'corrected', answered
    elif after(handled, sent):
        state, when = 'handled', handled
    elif after(acknowledged, sent):
        state, when = 'acknowledged', acknowledged
    else:
        state, when = 'sent', sent
    return dict(state=state, label=LABELS[state], round=record.get('round', 1), at=when,
                requested_at=requested, answered_at=answered, sent_at=sent,
                acknowledged_at=acknowledged, handled_at=handled,
                ai_note=record.get('handled_note') if state == 'handled' else record.get('acknowledged_note') if state == 'acknowledged' else None,
                editable=state not in FOLDED, deliverable=state in DELIVERABLE)


def request_files(request):
    """Read old single-file rounds without rewriting the review store."""
    if 'files' in request:
        return request['files']
    return [{'path': path, 'caption': ''}] if (path := request.get('file')) else []


def request_focus(request):
    files = request_files(request)
    return files[0]['path'] if files else None


def public_request(request):
    return {**request, 'files': request_files(request), 'file': request_focus(request)}


def public_sent(snapshot):
    if snapshot and 'review_request' in snapshot:
        return {**snapshot, 'review_request': public_request(snapshot['review_request'])}
    return snapshot


def sent_snapshot(record, stamp, answered=None):
    snapshot = {key: record[key] for key in ('status', 'notes', 'choice', 'markups', 'review_request') if key in record}
    snapshot['answered_at'] = answer_time(record) if answered is None else answered
    snapshot['sent_at'] = stamp
    return snapshot


def last_sent(record):
    if 'sent_copy' in record:
        return record['sent_copy']
    if record.get('sent_at'):
        return sent_snapshot(record, record['sent_at'])
    return None


def attachment_snapshots(record, *, include_current=True):
    if include_current:
        yield record
    if snapshot := last_sent(record):
        yield snapshot
    yield from record.get('previous_deliveries', [])
    for old in record.get('history', []):
        if old.get('kind') == 'round':
            yield from attachment_snapshots(old)


def public_review(record):
    if not record:
        return record
    result = {**record, 'round_state': round_state(record)}
    if history := record.get('history'):
        result['history'] = [public_review(entry) if entry.get('kind') == 'round' else entry for entry in history]
    if 'review_request' in record:
        result['review_request'] = public_request(record['review_request'])
    if snapshot := last_sent(record):
        result['sent_copy'] = public_sent(snapshot)
    if deliveries := record.get('previous_deliveries'):
        result['previous_deliveries'] = [public_sent(snapshot) for snapshot in deliveries]
    return result
