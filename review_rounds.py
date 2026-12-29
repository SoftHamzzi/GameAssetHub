"""The state and the result of a review round are shared by the catalog, editors, and delivery.

Every attempt to deliver an answer is an entry of its round, numbered 1, 2, 3. Entries are only ever appended. The transport
adds its `outcome` ('started', then 'sent', 'unknown' or 'refused'), the AI what it says, and the user `marked_at`. What the
page shows is worked out from the entries on every read, so nothing ever has to be put back.

`round_state` gives a `guard`: it names the answer, the newest attempt and the state somebody was looking at. A request to
send or to mark brings it back, and does nothing once any of that is different. A new attempt always changes it for good.

The store keeps the form older hubs read and write: `sent_copy`, with its receipt beside it in the record, is the newest entry
that counts, and `previous_deliveries` holds the others. `deliveries` and `keep_deliveries` alone know that.

A text question is a review whose name is `question:` and its id instead of an asset, and whose request has the kind 'question'.

`drafts` of a review is what somebody is writing and has not saved, each for the round and the answer it names. Rounds come and
go without touching it: `change_drafts` alone puts a draft in or takes one out, and takes out only what it is told by name.
Only the page gets them, through `page_drafts`; `public_review` leaves them out, because AI clients read that.
"""

from datetime import datetime, timedelta, timezone
import re

# ASCII word edges, as in the page: a Korean particle may follow the number without a space.
IMAGE_REF = re.compile(r'(?a:(?<![\w#])#([0-9]+)\b)')
ANSWERED_STATUSES = ('approved', 'changes', 'hold')
QUESTION = 'question:'
LABELS = {
    'waiting': '새 요청, 답 기다림',
    'unsent': '답함, 아직 안 보냄',
    'sending': '보내는 중',
    'unknown': '전해졌는지 알 수 없음',
    'sent': '보냄, AI 확인 전',
    'acknowledged': 'AI가 받음',
    'handled': '처리 끝',
    'closed': '새 판이 열려 닫힘',
    'open': '새 의견, 아직 안 보냄',
    'corrected': '고침, 다시 보내야 함',
    'withdrawn': 'AI가 거둠',
}
DELIVERABLE = frozenset(('unsent', 'corrected'))
FOLDED = frozenset(('sending', 'unknown', 'sent', 'acknowledged', 'handled', 'closed', 'withdrawn'))
SENDABLE = DELIVERABLE | FOLDED - {'sending', 'closed', 'withdrawn'}
RECEIPT_FIELDS = ('acknowledged_at', 'acknowledged_note', 'handled_at', 'handled_note')
# Longer than the paste and Enter may take together (`ai_bridge.SEND_LIMIT` each).
SENDING_LIMIT = timedelta(minutes=1)
# How long an AI may take to confirm an answer before the user is told.
RECEIPT_LIMIT = timedelta(minutes=5)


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


def before(limit):
    """The time this long ago, as the store writes it."""
    return (datetime.now(timezone.utc) - limit).isoformat(timespec='microseconds')


def answer_copy(record, stamp):
    copy = {key: record[key] for key in ('status', 'notes', 'choice', 'markups', 'review_request') if key in record}
    return {**copy, 'answered_at': answer_time(record), 'sent_at': stamp}


def deliveries(record):
    """Every attempt to deliver an answer of this round, oldest first, each with its number and its own receipt."""
    # The oldest hubs stored only the time.
    newest = record.get('sent_copy') or record.get('sent_at') and answer_copy(record, record['sent_at'])
    stored = [*record.get('previous_deliveries', ()), *([{**newest, **receipt_fields(record)}] if newest else ())]
    entries, last = [], 0
    for entry in stored:
        # Older hubs gave no numbers.
        number = entry.get('number') or last + 1
        last = max(last, number)
        entries.append({'answered_at': None, **entry, 'number': number})
    return sorted(entries, key=lambda entry: entry['number'])


def keep_deliveries(record, entries):
    """Store all entries of the round, as `deliveries` gave them and with what was added."""
    for field in ('sent_copy', 'previous_deliveries', *RECEIPT_FIELDS):
        record.pop(field, None)
    newest = next((entry for entry in reversed(entries) if delivery_state(entry)[0] != 'refused'), None)
    if newest:
        record['sent_copy'] = {key: value for key, value in newest.items() if key not in RECEIPT_FIELDS}
        record.update(receipt_fields(newest))
    if others := [entry for entry in entries if entry is not newest]:
        record['previous_deliveries'] = others
    answered = answer_time(record)
    record['sent_at'] = newest['sent_at'] if newest and answered and not edited_since(answered, newest) else None
    if req := record.get('review_request'):
        req = {key: value for key, value in req.items() if key != 'sent_at'}
        record['review_request'] = {**req, 'active': False, 'sent_at': newest['sent_at']} if newest else {
            **req, 'active': not req.get('dismissed_at')}


def edited_since(answered, entry):
    return after(answered, entry['answered_at'] or entry['sent_at'])


def next_delivery(record):
    """The number of the next attempt."""
    entries = deliveries(record)
    return entries[-1]['number'] + 1 if entries else 1


def add_delivery(record, stamp, target, **more):
    """The current answer goes to `target` now. Returns the number of this attempt."""
    number = next_delivery(record)
    keep_deliveries(record, [*deliveries(record), {**answer_copy(record, stamp), 'target': target, 'number': number, **more}])
    return number


def add_to_delivery(record, number, **more):
    keep_deliveries(record, [{**entry, **more} if entry['number'] == number else entry for entry in deliveries(record)])


def delivery_state(entry):
    """One attempt, as (state, at, note), whatever became of the answer since.

    `acknowledge_review` always leaves a note. Hubs before 1.4.2 also wrote `handled_at` when a new request closed a round,
    and that is no word from the AI.
    """
    sent, outcome = entry['sent_at'], entry.get('outcome', 'sent')
    for state in ('handled', 'acknowledged'):
        at, note = entry.get(f'{state}_at'), entry.get(f'{state}_note')
        if note and after(at, sent):
            return state, at, note
    if marked := entry.get('marked_at'):
        return 'sent', marked, None
    if outcome == 'started':
        # A hub that stopped in the middle never says more.
        outcome = 'sending' if sent > before(SENDING_LIMIT) else 'unknown'
    return outcome, sent, None


def last_answer(entries):
    """The attempts that count for the answer version that was sent last, oldest first."""
    counting = [entry for entry in entries if delivery_state(entry)[0] != 'refused']
    return [entry for entry in counting if entry['answered_at'] == counting[-1]['answered_at']]


def shown_delivery(entries):
    """The attempt that says how the answer sent last stands, or None.

    That is the one with the latest word: an AI that confirms has the answer, wherever it was sent again since. One that is
    under way is never covered by that.
    """
    sent = last_answer(entries)
    if sent and delivery_state(sent[-1])[0] == 'sending':
        return sent[-1]
    return max(sent, key=lambda entry: (delivery_state(entry)[1], entry['number']), default=None)


def last_sent(record):
    return shown_delivery(deliveries(record))


def round_state(record):
    req = record.get('review_request', {})
    requested = req.get('requested_at')
    answered = answer_time(record)
    entries = deliveries(record)
    shown = shown_delivery(entries) or {}
    sent = shown.get('sent_at')
    corrected = sent and edited_since(answered, shown)
    delivery = delivery_state(shown) if sent else (None, None, None)
    note = None
    if archived := record.get('archived_at'):
        # A new request closed it. Only an answer the AI finished is more than that.
        state, when, note = delivery if delivery[0] == 'handled' else ('closed', archived, None)
    elif requested and not answered:
        if req.get('withdrawn_at') and not req.get('dismissed_at'):
            state, when, note = 'withdrawn', req['withdrawn_at'], req['withdrawn_reason']
        elif not req.get('active'):
            return None
        else:
            state, when = 'waiting', requested
    elif not answered and record.get('status') not in ANSWERED_STATUSES:
        # A round the reviewer opened himself has no request that waits, so it says so itself.
        if 'opened_at' not in record:
            return None
        state, when = 'open', record['opened_at']
    elif not sent:
        state, when = 'unsent', answered
    elif corrected:
        state, when = 'corrected', answered
    else:
        state, when, note = delivery
    number = record.get('round', 1)
    guard = '/'.join(map(str, (number, answered or '', entries[-1]['number'] if entries else 0, shown.get('number', 0), state)))
    return dict(state=state, label=LABELS[state], round=number, at=when,
                requested_at=requested, answered_at=answered, sent_at=sent, sent_state=delivery[0],
                acknowledged_at=shown.get('acknowledged_at'), handled_at=shown.get('handled_at') if shown.get('handled_note') else None,
                ai_note=note, guard=guard,
                editable=state not in FOLDED, deliverable=state in DELIVERABLE)


def inbox_state(info):
    """Where the review with this `round_state` belongs in the lists, or None."""
    # A round the reviewer opened waits for his words like a request does.
    return info and {'waiting': 'waiting', 'open': 'waiting', 'withdrawn': 'withdrawn'}.get(info['state'], 'reviewed')


def receipt(entry):
    state, at, note = delivery_state(entry)
    return dict(state=state, at=at, note=note, marked=state == 'sent' and 'marked_at' in entry)


def other_attempts(record):
    """The attempts for the answer sent last, except the one that says how it stands, newest first."""
    entries = deliveries(record)
    shown = shown_delivery(entries)
    return [entry for entry in reversed(last_answer(entries)) if entry is not shown]


def unconfirmed_answers(reviews):
    """The answers sent to an AI's terminal that it has not confirmed, oldest first.

    A paste that Tern accepted can still be lost, for example in a question the terminal was showing. Only the current
    round's answer counts. A webhook, a prompt copied by hand and an answer the user marked as delivered have nobody who
    confirms, and a delivery stored without its target is unknown.
    """
    rows = []
    for asset_id, record in reviews.items():
        if (info := round_state(record)) and info['state'] in ('sent', 'unknown'):
            entry = last_sent(record)
            target = entry.get('target') or {}
            if target.get('provider') == 'tern' and not entry.get('marked_at'):
                rows.append(dict(asset_id=asset_id, round=info['round'], answer_version=info['answered_at'],
                                 delivery=entry['number'], sent_at=info['sent_at'], target=target))
    return sorted(rows, key=lambda row: (row['sent_at'], row['asset_id']))


def lines_left(reviews, block_id):
    """The files named by lines that were typed into this Tern block without their Enter, as far as nobody has said since that
    the answer is there. `line_left` of a delivery holds that name."""
    rounds = (item for record in reviews.values() for item in (record, *record.get('history', ())))
    return {entry['line_left'] for item in rounds for entry in deliveries(item)
            if entry.get('line_left') and entry['target']['id'] == block_id and delivery_state(entry)[0] == 'unknown'}


def overdue_answers(reviews):
    """The answers the user is told about, each with its guard: nobody knows whether they arrived, or the AI is late to
    confirm them.

    An AI that has never asked this project for a review or confirmed an answer may not be connected to the hub at all,
    so it is not expected to confirm.
    """
    states = {asset_id: info for asset_id, record in reviews.items() if (info := round_state(record))}
    late = {asset_id for asset_id, info in states.items() if info['state'] == 'unknown'}
    if any('review_request' in record or any(receipt_fields(entry) for entry in deliveries(record)) for record in reviews.values()):
        limit = before(RECEIPT_LIMIT)
        late.update(row['asset_id'] for row in unconfirmed_answers(reviews) if row['sent_at'] < limit)
    return {asset_id: states[asset_id]['guard'] for asset_id in sorted(late)}


def rejects_all(option):
    return option.get('result', 'changes' if option['key'] == 'none' else 'approved') == 'changes'


def answer_options(options, picked=None):
    """The options a reviewer chooses from: the request's own, then "none of these" unless the request brings one.

    With `picked`, only an answer that picked the hub's own shows it.
    """
    if not options or any(option['key'] == 'none' for option in options) or picked is not None and 'none' not in picked:
        return options
    return [*options, dict(key='none', label='다 별로예요', result='changes', hub=True)]


def note_label(status):
    """What the form calls the free text next to this result."""
    return '고칠 점' if status in ('changes', 'hold') else '메모'


def review_result(options, choice):
    """The result a choice suggests when no result was pressed, or None.

    The free texts, a note on an option that was not picked and a picture suggest nothing.
    static/review-result.js holds the same rule for the form.
    """
    picked, option_notes = choice['picked'], choice.get('option_notes', {})
    if (choice['other'] or choice.get('other_checked') or
            any(option['key'] in picked and rejects_all(option) for option in options) or
            any(option_notes.get(key, '').strip() for key in picked)):
        return 'changes'
    return 'approved' if picked else None


def decision(status, choice):
    """The answer to a request with options in a few Korean words."""
    kept = ', '.join(option['key'] for option in choice['options']
                     if option['key'] in choice['picked'] and not rejects_all(option))
    if status == 'hold':
        return '보류'
    if not kept:
        return '승인' if status == 'approved' else '수정 요청'
    kept += '으로' if kept[-1] in 'mnMN036' else '로'
    return f'{kept} 정함' if status == 'approved' else f'{kept} 정하고 고치기'


def is_question(record):
    return record.get('review_request', {}).get('kind') == 'question'


def question_fields(asset_id, request):
    """What a list needs to know about a question besides its title, text and options. None for a picture review."""
    if request.get('kind') != 'question':
        return None
    return dict(id=asset_id.removeprefix(QUESTION), **{key: request.get(key) for key in (
        'category', 'multiple', 'cases', 'group', 'asker', 'requester_id', 'withdrawn_at', 'withdrawn_reason')})


def answer_kind(choice, notes):
    """How much an answer to a question says: the recommendation was left alone, left alone with words of his own, or
    he chose himself. A press on the recommended option is a choice too."""
    if not choice.get('used_precheck'):
        return 'chosen'
    return 'kept_with_note' if notes else 'kept'


def request_files(request):
    """Read old rounds without rewriting the review store: a round may name a single file, and one stored before cards and
    preview had their own texts has one long caption, which is its description too."""
    if 'files' in request:
        return [{'description': item['caption'], **item} for item in request['files']]
    return [{'path': path, 'caption': '', 'description': ''}] if (path := request.get('file')) else []


def request_focus(request):
    files = request_files(request)
    return files[0]['path'] if files else None


def public_request(request):
    return {**request, 'files': request_files(request), 'file': request_focus(request)}


def public_sent(entry):
    """An attempt as the page and AI clients get it. `state` is what is known about it now."""
    if not entry:
        return entry
    result = {key: value for key, value in entry.items() if key != 'outcome'}
    result['state'] = delivery_state(entry)[0]
    if 'review_request' in entry:
        result['review_request'] = public_request(entry['review_request'])
    return result


def receipt_fields(record):
    return {key: record[key] for key in RECEIPT_FIELDS if key in record}


def confirm_delivery(record, version, number, state, stamp, note):
    """Store what the AI says about this answer version, for the attempt with this number.

    Without a number its word is about the session, not about one paste: it goes to the newest attempt whose end is known.
    Returns None, or why not: 'unknown' (no such delivery), 'ambiguous' (sent to several places) or 'finished'.
    """
    sent = last_answer(deliveries(record))
    if not sent or sent[0]['answered_at'] != version:
        return 'unknown'
    if number is None:
        if len({((entry.get('target') or {}).get('provider'), (entry.get('target') or {}).get('id')) for entry in sent}) > 1:
            return 'ambiguous'
        found = next((entry for entry in reversed(sent) if entry.get('outcome') != 'started'), sent[0])
    else:
        found = next((entry for entry in sent if entry['number'] == number), None)
        if found is None:
            return 'unknown'
    if state == 'received' and delivery_state(found)[0] == 'handled':
        return 'finished'
    prefix = 'acknowledged' if state == 'received' else 'handled'
    add_to_delivery(record, found['number'], **{f'{prefix}_at': stamp, f'{prefix}_note': note})
    return None


def attachment_snapshots(record, *, include_current=True):
    if include_current:
        yield record
    yield from (entry for entry in deliveries(record) if delivery_state(entry)[0] != 'refused')
    for old in record.get('history', []):
        if old.get('kind') == 'round':
            yield from attachment_snapshots(old)


def without_drafts(record):
    return {key: value for key, value in record.items() if key != 'drafts'}


def drafts_of(record):
    """Every draft of a review, whatever round it was written for."""
    # An AI client that still runs the code of an older hub closes a round with everything that is in it.
    return [draft for item in (record, *record.get('history', ())) for draft in item.get('drafts', ())]


def change_drafts(record, gone, draft=None):
    """The one place where a draft comes or goes. `gone` names the ones to take out, each with the `seq` the user saw: one
    that was written on since stays. `draft` takes the place of an older one with its key. Returns whether anything changed.
    """
    before = drafts_of(record)
    after = [item for item in before if item['seq'] > gone.get(item['key'], 0)]
    if draft and not any(item['key'] == draft['key'] and item['seq'] >= draft['seq'] for item in after):
        after = [*(item for item in after if item['key'] != draft['key']), draft]
    if after == before:
        return False
    for item in (record, *record.get('history', ())):
        item.pop('drafts', None)
    if after:
        record['drafts'] = after
    return True


def drafts_follow(record, answered):
    """An attachment made a new version of the answer from `answered`. The drafts that change this answer go with it."""
    if answered and 'drafts' in record:
        record['drafts'] = [{**draft, 'answered_at': answer_time(record)} if draft['answered_at'] == answered else draft
                            for draft in record['drafts']]


def page_drafts(record):
    """What the page adds to `public_review`, where there is any."""
    return {'drafts': drafts} if (drafts := drafts_of(record)) else {}


def page_review(record):
    return {**public_review(record), **page_drafts(record)}


def public_review(record):
    record = without_drafts(record)
    if not record:
        return record
    result = {**record, 'round_state': round_state(record)}
    if history := record.get('history'):
        result['history'] = [public_review(entry) if entry.get('kind') == 'round' else entry for entry in history]
    if 'review_request' in record:
        result['review_request'] = public_request(record['review_request'])
    result.pop('previous_deliveries', None)
    entries = deliveries(record)
    if shown := shown_delivery(entries):
        for field in RECEIPT_FIELDS:
            result.pop(field, None)
        result.update(receipt_fields(shown))
        result['sent_copy'] = {key: value for key, value in public_sent(shown).items() if key not in RECEIPT_FIELDS}
    if others := [public_sent(entry) for entry in entries if entry is not shown]:
        result['previous_deliveries'] = others
    return result
