/* What somebody is writing and has not saved, for picture reviews and questions alike.

   There is one store of drafts. The hub keeps it, and what the hub does not have yet waits in this browser. A draft belongs
   to a review, to the round and the answer it was written for (`requested_at`, `answered_at`), and to the one page that writes
   it: `key` names it and `seq` counts its changes. So no tab and no device can write over the text of another. What waits
   here also names its project, because hubs of several projects can open at the same address one after the other.

   A draft leaves the store only when it is named with the `seq` the user saw, in `gone`: because its answer was sent, because
   he deleted it, or because he went on writing in it, and then its text is in a draft of this page. A new round, a withdrawn
   question or another device takes nothing out. What a form, a list or the delivery history shows is a view on this store. */
import {t as $t, attr as $attr} from './i18n.js';
import {setIconButton, setIconLabel} from './actions-menu.js';

const prefix = 'asset-hub-draft:', pause = 1000;
const newKey = () => Array.from(crypto.getRandomValues(new Uint8Array(12)), byte => byte.toString(16).padStart(2, '0')).join('');
const sameBase = (a, b) => a.requested_at === b.requested_at && a.answered_at === b.answered_at;
const named = (names, {key, seq}) => seq <= (names?.[key] ?? 0);
// The hub gives the fields back in another order.
const text = value => JSON.stringify(value, (_, part) => part && typeof part === 'object' && !Array.isArray(part)
  ? Object.fromEntries(Object.entries(part).sort(([a], [b]) => a < b ? -1 : 1)) : part);
const content = ({answer, label, used, attachments}) => text([answer, label, used, attachments]);

export const draftWords = ({answer: {notes, reason, other, option_notes: options}}) => [notes, reason, other, ...Object.values(options ?? {})]
  .map(words => words?.trim()).filter(Boolean).join('\n');
// All that a draft says, for somebody who reads it away from its form: `label` is what was picked.
export const draftText = draft => [draft.label, draftWords(draft)].filter(Boolean).join('\n') || $t('draft_without_words');

/* `changed(id)` runs when the store has other drafts of a review than before, or could not reach the hub. */
export function makeDrafts({api, jsonPost, reading, changed}) {
  // `kept` is what the hub has, by review, and `heard` since when that is known. `waiting` holds by key what goes to the hub
  // next: a draft, or without an answer only the names of those to take out.
  const kept = new Map(), heard = new Map(), waiting = new Map();
  /* What the form of each review goes on with: the round and answer it is for, its `draft` as it is on the screen, the earlier
     drafts whose words were put into it (`used`), and the page's own state of it (`form`). `own`: this page writes the draft. */
  const pens = new Map();
  // Drafts the hub refused, as they were then, and reviews with an answer on its way, whose drafts wait for it.
  const refused = new Map(), held = new Set();
  let away = false, running = null, timer, project = null;

  const read = key => { try { return JSON.parse(localStorage.getItem(prefix + key)); } catch { return null; } };
  function put(entry) {
    Object.assign(entry, {project, stored: true});
    waiting.set(entry.key, entry);
    try { localStorage.setItem(prefix + entry.key, JSON.stringify(entry)); } catch { entry.stored = false; /* The hub gets it all the same. */ }
    // What it takes the place of stays in the browser until it is safe itself.
    settled(entry.gone, entry.stored);
    wait();
    return entry;
  }
  // These need not go to the hub any more. What was written since stays, also when another tab wrote it.
  function settled(names, stored = true) {
    for (const [key, seq] of Object.entries(names)) {
      if (waiting.get(key)?.seq <= seq) waiting.delete(key);
      if (stored && read(key)?.seq <= seq) localStorage.removeItem(prefix + key);
    }
  }

  const unsent = id => [...waiting.values()].filter(entry => entry.id === id);
  // Every draft of a review, the newest first.
  function all(id) {
    const entries = unsent(id), drafts = new Map();
    for (const draft of [...kept.get(id) ?? [], ...entries.filter(entry => entry.answer)]) {
      if (!(drafts.get(draft.key)?.seq >= draft.seq)) drafts.set(draft.key, draft);
    }
    return [...drafts.values()].filter(draft => !entries.some(({gone}) => named(gone, draft))).sort((a, b) => b.at - a.at);
  }
  // `list` is what the hub said it has, `since` when it was asked. An answer that is older than the last one says nothing.
  function learn(id, list = [], since = performance.now()) {
    if (since < heard.get(id)) return;
    heard.set(id, since);
    const before = kept.get(id) ?? [];
    kept.set(id, list);
    if (text(before) !== text(list)) changed(id);
  }

  const due = () => [...waiting.values()].filter(({id, key, seq}) => !held.has(id) && refused.get(key) !== seq);
  async function post(entry, keepalive = false) {
    const {id, stored, ...draft} = entry, {key, seq} = entry, names = {...entry.gone, [key]: seq};
    // Another tab has handed it in already, and its answer may have been sent since: then only ask what the hub has now.
    const body = stored && !read(key) ? {project, gone: {}} : draft;
    try {
      const reply = await api('/api/review/draft', {...jsonPost({asset_id: id, ...body}), keepalive, limit: 15_000});
      reading.settle();
      away = false; refused.delete(key); settled(names);
      learn(id, reply.drafts);
    } catch (error) {
      if (!error.id || error.status >= 500) { away = true; reading.missed(flush); }
      // The hub does not know the round, or another project has the address now, so only this browser keeps the text. There is
      // nothing to take out there either.
      else if (entry.answer) refused.set(key, seq); else settled(names);
    }
    changed(id);
  }
  function flush() {
    clearTimeout(timer);
    return running ??= (async () => {
      for (const entry of due()) {
        if (held.has(entry.id) || waiting.get(entry.key) !== entry) continue;
        await post(entry);
        if (away) break;
      }
    })().finally(() => { running = null; if (!away && due().length) wait(); });
  }
  function wait() { clearTimeout(timer); timer = setTimeout(flush, pause); }
  function leaving() { for (const entry of due()) post(entry, true); }
  window.addEventListener('pagehide', leaving);
  document.addEventListener('visibilitychange', () => { if (document.hidden) leaving(); });

  // Nothing about this review goes to the hub while `work` changes it there.
  async function hold(id, work) {
    held.add(id);
    try { await running; return await work(); } finally { held.delete(id); wait(); }
  }
  // Takes drafts out as they are on the screen. What is only in this browser may replace others, and those go with it.
  function remove(id, ...drafts) {
    if (!drafts.length) return;
    const gone = {};
    for (const draft of drafts) Object.assign(gone, waiting.get(draft.key)?.gone, {[draft.key]: draft.seq});
    put({id, key: newKey(), seq: 1, gone});
    changed(id);
  }
  const base = ({requested_at, answered_at}) => ({requested_at, answered_at});
  function now(id) {
    const draft = pens.get(id)?.draft;
    return draft && all(id).some(({key}) => key === draft.key) ? draft : null;
  }

  return {
    all, learn, remove, hold, now,
    // The project this page was opened for. Its answers name it too.
    project: () => project,
    has: id => all(id).length > 0,
    // Whether a form of this page has something that is not saved.
    writing: id => !pens.get(id)?.left && Boolean(now(id)),
    // What the page says about the draft in the open form: which text of the language files.
    state(id) {
      const {key} = pens.get(id).draft, entry = waiting.get(key);
      return entry && !entry.stored ? 'not_saved_yet' : entry && (away || refused.has(key)) ? 'draft_only_here' : 'draft_saved';
    },
    // Whether something is not in the hub yet but can still get there.
    pending: () => Boolean(running || due().length),
    // Before this nothing is known to belong to the project that `name` stands for. What waits for another one stays.
    start(name) {
      project = name;
      try {
        for (const item of Object.keys(localStorage)) {
          const entry = item.startsWith(prefix) && read(item.slice(prefix.length));
          if (entry?.project === project) waiting.set(entry.key, entry);
        }
      } catch { /* Without a store in the browser the hub alone keeps them. */ }
      flush();
    },
    // Puts a text of an older hub into the store. Says whether it is safe there.
    add(id, round, answer, attachments) {
      if (all(id).some(draft => sameBase(draft, round) && text([draft.answer, draft.attachments]) === text([answer, attachments]))) return true;
      return put({id, key: newKey(), seq: 1, at: Date.now(), ...base(round), answer, label: '', used: {}, attachments, gone: {}}).stored;
    },

    /* A form for this round and answer opens: with the draft it had, or else the newest one. Resolves nothing by itself:
       every other draft stays in `rest`. */
    open(id, round) {
      const live = all(id).filter(draft => sameBase(draft, round)), before = pens.get(id);
      const same = before && sameBase(before, round) && before.draft &&
        live.some(({key, seq}) => key === before.draft.key && (before.own || seq === before.draft.seq));
      if (same) before.left = false;
      else pens.set(id, {...base(round), draft: live[0] ?? null, used: live[0]?.used ?? {}, own: false, form: null, left: false});
      return pens.get(id);
    },
    // What the open form does not show. `live` is for the same round and answer, the others were written for something earlier.
    rest(id) {
      const pen = pens.get(id);
      return all(id).filter(draft => !named(pen.used, draft) && !(pen.draft && named({[pen.draft.key]: pen.draft.seq}, draft)))
        .map(draft => ({...draft, live: sameBase(draft, pen)}));
    },
    // The open form says something that is not saved.
    write(id, answer, {label = '', attachments, form = null} = {}) {
      const pen = pens.get(id), {draft, own, used} = pen, next = {answer, label, used, attachments};
      Object.assign(pen, {form, left: false});
      if (draft && content(draft) === content(next)) return;
      const key = own ? draft.key : newKey();
      pen.draft = put({id, key, seq: own ? draft.seq + 1 : 1, at: Date.now(), ...base(pen), ...next,
        gone: own ? waiting.get(key)?.gone ?? {} : draft ? {...waiting.get(draft.key)?.gone, [draft.key]: draft.seq} : {}});
      pen.own = true;
    },
    // The open form says again what is saved, so there is nothing left to keep.
    clear(id) {
      const pen = pens.get(id), {draft} = pen;
      Object.assign(pen, {draft: null, used: {}, own: false, form: null});
      if (draft) remove(id, draft);
    },
    // The open form goes on with another draft instead of its own.
    adopt(id, other) {
      const pen = pens.get(id), {draft} = pen;
      Object.assign(pen, {draft: other, used: other.used, own: false, form: null});
      if (draft) remove(id, draft);
    },
    // The words of an earlier draft are in the open form now, and go out with it.
    use(id, {key, seq}) { const pen = pens.get(id); pen.used = {...pen.used, [key]: seq}; },
    // `work(names)` stores the answer the open form gives. The hub takes the drafts it was made from out in the same step.
    async send(id, work) {
      const pen = pens.get(id), {draft} = pen, took = {...pen.used, ...draft && {...waiting.get(draft.key)?.gone, [draft.key]: draft.seq}};
      const saved = await hold(id, () => work(took));
      settled(took);
      learn(id, saved.drafts);
      pen.answered_at = saved.round_state?.answered_at ?? null;
      pen.used = Object.fromEntries(Object.entries(pen.used).filter(([key, seq]) => !named(took, {key, seq})));
      if (pen.draft && named(took, pen.draft)) Object.assign(pen, {draft: null, own: false, form: null});
      // Typed while it was saved: that belongs to the answer as it is now.
      else if (pen.draft) pen.draft = put({...pen.draft, ...base(pen), used: pen.used, seq: pen.draft.seq + 1});
      return saved;
    },
    // An attachment made a new version of the same answer. The hub has moved the drafts for it, and this page follows.
    follow(id, from, to) {
      const pen = pens.get(id);
      if (!pen || !from || pen.answered_at !== from) return;
      pen.answered_at = to;
      if (pen.draft) pen.draft = pen.own ? put({...pen.draft, answered_at: to, seq: pen.draft.seq + 1}) : {...pen.draft, answered_at: to};
    },
    // The user took the review off his list. Its drafts stay in the store.
    leave(id) { const pen = pens.get(id); if (pen) pen.left = true; },
  };
}

/* What stands beside a form: the drafts of its review that are not in it. `insert(draft)` puts the words of an earlier one into
   the form, where it can be written in, and `chosen(taken)` runs after one of two drafts for the same answer was picked. */
export function draftNotes({el, button}, drafts, id, {insert, chosen} = {}) {
  const box = el('div', 'draft-notes');
  let shown;
  function paint() {
    const rest = drafts.rest(id), next = JSON.stringify(rest);
    // A button under the pointer stays while nothing is new.
    if (next === shown) return;
    shown = next;
    box.replaceChildren(...rest.map(draft => draft.live && chosen ? draftNote({el}, $t('draft_elsewhere'), draft,
      setIconLabel(button('', () => { drafts.remove(id, draft); paint(); chosen(false); }), 'check', $t('draft_keep_mine')),
      setIconLabel(button('', () => { drafts.adopt(id, draft); paint(); chosen(true); }), 'swap', $t('draft_take_other')))
      : draftNote({el}, $t('draft_last_time'), draft,
        ...insert && draftWords(draft) ? [setIconLabel(button('', () => { insert(draft); paint(); }), 'add', $t('draft_insert'))] : [],
        setIconButton(button('', () => { drafts.remove(id, draft); paint(); }, 'quiet'), 'trash', $t('draft_delete')))));
    box.hidden = !rest.length;
  }
  paint();
  return {node: box, paint};
}
export function draftNote({el}, title, draft, ...actions) {
  const node = el('section', 'draft-note'), row = el('div', 'actions');
  node.append(el('strong', '', title), el('p', '', draftText(draft)));
  if (actions.length) { row.append(...actions); node.append(row); }
  $attr(node, 'aria-label', title);
  return node;
}
