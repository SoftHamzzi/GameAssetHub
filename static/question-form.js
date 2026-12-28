/* The answer screen of a question in words, and of several that were asked together. It takes the place of the stage and
   the answer column. The question comes first; what only some readers want is folded.

   Together means: one is open at a time, an answer opens the next one, and the last answer sends them all. */
import {t as $t, text as $text, prop as $prop, attr as $attr, dateFormat} from './i18n.js';
import {hubIcon} from './actions-menu.js';
import {optionRecommendation, requestFileLabel} from './review-round.js';
import {questionAnswer} from './review-result.js';
import {draftNote, draftNotes, draftWords} from './review-drafts.js';

const $ = id => document.getElementById(id);
const askedAt = dateFormat({dateStyle: 'medium', timeStyle: 'short'});
const longestAnswer = 4000;

// What an entry is about: its category, or those of the questions that were asked together.
export const categoriesOf = entry => [...new Set(entry.members.map(row => row.question.category).filter(Boolean))].join(', ');

// Only a plain https address becomes a link, whatever the record holds.
function source(address) {
  try {
    const url = new URL(address);
    return url.protocol === 'https:' ? url : null;
  } catch { return null; }
}

/* `delivery()` is the delivery side of the page, `write(work)` runs one save after the other, `openPicture(files, path)`
   shows a picture large. */
export function makeQuestions({el, button, api, fileURL, drafts, delivery, write, busy, openPicture}) {
  const host = $('inspector-review');
  // The entry on show with its items, and which question of each group stays open.
  let screen = null, request = 0, count = 0;
  const opened = new Map();

  function fold(title, ...content) {
    const node = el('details', 'question-fold');
    node.append(el('summary', '', title), ...content);
    return node;
  }
  function cases(list) {
    if (!list.length) return null;
    const body = el('div', 'question-cases');
    for (const {game, does, fails, url} of list) {
      const item = el('div', 'question-case'), link = source(url);
      item.append(el('strong', '', game), el('p', '', does));
      if (fails) item.append(mark('bad', $t('case_fails'), fails));
      if (link) {
        const from = el('p', 'question-source'), open = el('a', '', $t('case_source'));
        open.href = link.href; open.target = '_blank'; open.rel = 'noopener noreferrer';
        from.append(open, el('span', '', link.hostname));
        item.append(from);
      }
      body.append(item);
    }
    return fold($t('other_games', {p1: list.map(item => item.game).join(', ')}), body);
  }
  function mark(kind, title, words) {
    const line = el('p', `question-${kind}`);
    line.append(el('b', '', title), el('span', '', words));
    return line;
  }
  function pictures(files) {
    if (!files.length) return null;
    const box = el('div', 'question-pictures');
    for (const [index, {path, caption, description}] of files.entries()) {
      const name = requestFileLabel(path, index + 1), open = button('', () => openPicture(files, path), 'question-picture');
      const image = el('img'); image.src = fileURL(path); image.loading = 'lazy'; $prop(image, 'alt', caption || name);
      open.append(image, el('strong', '', caption || name));
      if (description) open.append(el('span', '', description));
      box.append(open);
    }
    return box;
  }

  function about(row, review) {
    const past = (review.history ?? []).filter(entry => entry.kind === 'round' && entry.review_request);
    const body = el('div', 'question-cases');
    body.append(el('p', '', $t('question_asked_by', {p1: row.question.asker || $t('an_unnamed_ai'), p2: askedAt.format(new Date(row.requested_at))})));
    for (const {review_request: asked, choice, notes} of past.reverse()) {
      const round = el('div', 'question-case'), answer = questionAnswer({...choice, options: asked.options}, notes);
      round.append(el('strong', '', asked.question), el('p', '', answer ? $t('answered_with', {p1: answer}) : $t('question_unanswered')));
      if (notes && notes !== answer) round.append(el('p', '', notes));
      body.append(round);
    }
    return fold(past.length ? $t('question_about_rounds', {p1: past.length}) : $t('question_about'), body);
  }

  function heading(row, grouped) {
    const parts = [];
    if (!grouped && row.question.category) parts.push(el('p', 'question-category', row.question.category));
    if (!grouped) parts.push(el('h3', 'question-title', row.name));
    if (row.request_summary) parts.push(el('p', 'question-body', row.request_summary));
    return parts;
  }
  // The AI took it back. What was written for it, in whatever round, stays readable until the user deletes both.
  function withdrawn(row, grouped) {
    const id = row.asset_id, node = el('div', 'question-item'), actions = el('div', 'actions'), left = drafts.all(id);
    const why = el('section', 'draft-note');
    why.append(el('strong', '', $t('question_withdrawn')));
    if (row.question.withdrawn_reason) why.append(el('p', '', row.question.withdrawn_reason));
    actions.append(button($t('delete_question'), async () => {
      if (await delivery().dismiss({...row, members: [row]})) drafts.remove(id, ...left);
    }));
    node.append(...heading(row, grouped), why, ...left.map(draft => draftNote({el}, $t('your_draft'), draft)), actions);
    return {row, id, node, waiting: false, unsent: false, dirty: () => false};
  }

  // The form of one question: its nodes, what it says now, and whether that is saved.
  function makeItem(row, review, grouped) {
    const id = row.asset_id, {question, choice} = row;
    if (row.inbox_state === 'withdrawn') return withdrawn(row, grouped);
    const options = choice.options.filter(option => !option.hub), order = keys => options.map(({key}) => key).filter(key => keys.includes(key));
    const answered = row.round_state.answered_at ?? null;
    let updated = row.updated_at ?? null;
    drafts.open(id, {requested_at: row.requested_at, answered_at: answered});
    const stored = answered ? {picked: order(choice.picked), other_checked: Boolean(choice.other_checked), notes: row.note, used_precheck: Boolean(choice.used_precheck)}
      : {picked: order(choice.recommended), other_checked: false, notes: '', used_precheck: choice.recommended.length > 0};
    const form = {};
    const item = {row, id, form, waiting: row.inbox_state === 'waiting', unsent: row.round_state.deliverable, saved: null, node: el('div', 'question-item')};
    const load = () => Object.assign(form, stored, drafts.now(id)?.answer);
    load();
    item.dirty = () => JSON.stringify([form.picked, form.other_checked, form.notes, form.used_precheck]) !==
      JSON.stringify([stored.picked, stored.other_checked, stored.notes, stored.used_precheck]);
    item.empty = () => !form.picked.length && !form.other_checked && !form.notes.trim();
    item.guard = () => (item.saved?.round_state ?? row.round_state).guard;
    item.remember = () => {
      if (item.dirty()) drafts.write(id, {...form}, {label: String(questionAnswer({...form, options}))});
      else drafts.clear(id);
    };
    item.persist = async () => {
      const sent = {picked: [...form.picked], other_checked: form.other_checked, notes: form.notes, used_precheck: form.used_precheck};
      item.saved = await drafts.send(id, names => delivery().postReview({asset_id: id, ...sent, base_requested_at: row.requested_at,
        base_updated_at: updated, drafts: names}));
      updated = item.saved.updated_at;
      Object.assign(stored, sent);
      // It may say something else by now.
      item.remember();
      return item.saved;
    };

    const {node} = item, parts = [];
    parts.push(...heading(row, grouped));
    const wordsBox = el('label', 'question-words'), input = el('textarea');
    input.rows = 2; input.maxLength = longestAnswer;
    wordsBox.append(el('span', 'question-label', $t('your_words')), input);
    const name = `question-${++count}`, choices = el('fieldset', 'question-options'), inputs = [];
    choices.append(el('legend', 'question-label', question.multiple ? $t('pick_several') : $t('pick_one')));
    function changed() {
      if (screen) screen.said = null;
      item.remember(); fill(); notes.paint(); paint();
    }
    function option(key, label, pick, chosen) {
      const line = el('label', 'question-option'), control = el('input'), title = el('strong', '', label);
      control.type = question.multiple ? 'checkbox' : 'radio'; control.name = name; control.value = key;
      control.onchange = () => { pick(control.checked); form.used_precheck = false; changed(); };
      inputs.push(() => { control.checked = chosen(); });
      line.append(control, title);
      choices.append(line);
      return {line, title};
    }
    for (const {key, label, good, bad} of options) {
      const {line, title} = option(key, label, on => {
        form.picked = question.multiple ? order(on ? [...form.picked, key] : form.picked.filter(item => item !== key)) : [key];
        form.other_checked = false;
      }, () => form.picked.includes(key));
      if (choice.recommended.includes(key)) title.append(' ', optionRecommendation(el));
      if (good) line.append(mark('good', $t('question_good'), good));
      if (bad) line.append(mark('bad', $t('question_bad'), bad));
    }
    option('', $t('none_fit'), on => { form.other_checked = on; if (on) form.picked = []; }, () => form.other_checked);
    function fill() {
      for (const show of inputs) show();
      if (input.value !== form.notes) input.value = form.notes;
    }
    input.oninput = () => { form.notes = input.value; changed(); };
    const notes = draftNotes({el, button}, drafts, id, {
      insert(draft) {
        // Never cut without a word: what does not fit stays above the box.
        const joined = [form.notes, draftWords(draft)].filter(Boolean).join('\n');
        if (joined.length > longestAnswer) { say($t('answer_too_long', {p1: longestAnswer}), true); return; }
        drafts.use(id, draft);
        form.notes = joined; changed(); input.focus();
      },
      chosen(taken) { if (taken) { load(); fill(); } paint(); }});
    item.notes = notes;
    fill();

    parts.push(cases(question.cases), pictures(row.request_files), notes.node, choices, wordsBox, about(row, review));
    node.append(...parts.filter(Boolean));
    item.focus = () => (options.length ? choices : wordsBox).querySelector('input, textarea').focus();
    if (grouped) {
      item.press = button('', () => answerOne(item), 'primary');
      const actions = el('div', 'actions'); actions.append(item.press); node.append(actions);
    }
    return item;
  }

  const others = item => screen.items.filter(other => other.waiting && other !== item);

  function say(text, error = false) {
    if (screen) { screen.said = {text, error}; paint(); }
  }

  // The bar at the end: what is sent, what became of the draft, and where it goes.
  function paint() {
    // Without a bar there is nothing left to answer.
    if (!screen?.send) return;
    const {items, send, save, status, entry} = screen, working = busy() || delivery().working();
    const current = entry.group ? items.find(item => item.id === opened.get(entry.key)) : items[0];
    if (entry.group) {
      const answered = items.filter(item => item.unsent), waiting = items.some(item => item.waiting);
      send.hidden = !answered.length;
      send.disabled = working;
      send.classList.toggle('primary', !waiting);
      $text(send.lastChild, waiting ? $t('send_so_far') : $t('send_answer'));
      for (const item of items) {
        if (!item.press) continue;
        item.press.hidden = !item.waiting && !item.dirty();
        item.press.disabled = working;
        item.press.id = item === current ? 'save-review' : '';
        $text(item.press, !item.waiting ? $t('save_edited_answer') : others(item).length ? $t('answer_and_next') : $t('send_answer'));
      }
    } else {
      send.disabled = working || !current.waiting && !current.unsent && !current.dirty();
      save.hidden = !current.waiting && !current.dirty();
      save.disabled = working || save.hidden;
    }
    const draft = current && drafts.now(current.id), said = screen.said;
    status.dataset.error = Boolean(said?.error);
    $text(status, said ? said.text : draft && !drafts.rest(current.id).some(({live}) => live) ? $t(drafts.state(current.id))
      : entry.group && items.some(item => item.waiting) ? $t('sent_together') : '');
  }

  // Saves the forms in `save`, then sends the answers in `send`. `next` opens after that.
  async function submit({save = [], send = [], next = null}) {
    if (busy() || delivery().working()) return;
    const on = screen, empty = save.find(item => item.empty());
    if (empty) { say($t('answer_the_question_first'), true); empty.focus(); return; }
    on.said = null;
    const {text, failed} = await delivery().submitReview({
      rows: on.items.map(item => item.row), andSend: send.length > 0, finished: !next, savedText: $t('answer_saved'),
      save: save.length ? () => write(async () => {
        let saved;
        for (const item of save) saved = await item.persist();
        if (next) { opened.set(on.entry.key, next.id); on.moved = true; }
        return saved;
      }) : null,
      guards: () => Object.fromEntries(send.map(item => [item.id, item.guard()])),
      sent: ({sent_count: sent, target_label: target}) => sent > 1 ? $t('answers_sent_to', {p1: target, p2: sent}) : $t('answer_sent_to', {p1: target}),
      line: () => $('review-save-status') ?? undefined}) ?? {};
    if (screen?.entry.key === on.entry.key && text && (failed || !send.length && !next)) say(text, failed);
  }
  function answerOne(item) {
    if (!item.waiting) { submit({save: [item]}); return; }
    const rest = others(item), at = screen.items.indexOf(item);
    if (rest.length) submit({save: [item], next: rest.find(other => screen.items.indexOf(other) > at) ?? rest[0]});
    else submit({save: [item, ...edited(item)], send: [item, ...screen.items.filter(other => other.unsent)]});
  }
  const edited = item => screen.items.filter(other => other !== item && other.unsent && other.dirty());

  function bar(entry, items) {
    const node = el('div', 'question-send'), actions = el('div', 'actions'), foot = el('div', 'question-foot');
    const send = button('', () => entry.group ? submit({save: edited(), send: items.filter(item => item.unsent)})
      : submit({save: items[0].waiting || items[0].dirty() ? items : [], send: items}), 'icon-label primary');
    const save = button($t('save_only'), () => submit({save: items}), 'quiet');
    const status = el('p', 'section-info');
    status.id = 'review-save-status'; status.role = 'status';
    send.append(hubIcon('send'), el('span', '', $t('send_answer')));
    actions.append(send);
    if (!entry.group) { save.id = 'save-review'; actions.append(save); }
    foot.append(status, delivery().destinationPicker(items.map(item => item.row)));
    node.append(actions, foot);
    return {node, send, save, status};
  }

  function build(entry, reviews) {
    const box = el('section', 'question-form');
    box.id = 'question-panel';
    const items = entry.members.map((row, index) => makeItem(row, reviews[index], Boolean(entry.group)));
    const open = items.filter(item => item.row.inbox_state !== 'withdrawn');
    screen = {entry, items, said: null, box};
    if (entry.group) {
      if (categoriesOf(entry)) box.append(el('p', 'question-category', categoriesOf(entry)));
      box.append(el('h3', 'question-title', entry.name), el('p', 'question-progress', $t('questions_answered', {p1: entry.group.answered, p2: entry.group.count})));
      if (!items.some(item => item.id === opened.get(entry.key))) opened.set(entry.key, (items.find(item => item.waiting) ?? items[0]).id);
      for (const item of items) {
        const row = el('details', 'question-row'), head = el('summary'), state = el('span', 'question-answered');
        row.name = 'questions-together';
        row.open = item.id === opened.get(entry.key);
        row.ontoggle = () => { if (row.open) { opened.set(entry.key, item.id); paint(); } };
        if (item.unsent) $text(state, $t('answered_with', {p1: questionAnswer(item.row.choice, item.row.note)}));
        else if (!item.waiting) $text(state, $t('question_withdrawn'));
        head.append(el('strong', '', item.row.name), state);
        row.append(head, item.node);
        box.append(row);
      }
    } else box.append(items[0].node);
    if (open.length) {
      const {node, ...controls} = bar(entry, open);
      Object.assign(screen, controls);
      box.append(node);
    }
    return box;
  }

  return {
    shows: key => Boolean(screen) && screen.entry.key === key,
    // `first` is the question of a group to open.
    async show(entry, first) {
      const ticket = ++request, before = screen?.entry.key === entry.key ? screen : null;
      if (first) opened.set(entry.key, first);
      // Asked before the form turns inert, which takes the focus away; a second refresh meanwhile keeps the first one's word.
      if (before) before.typing ||= before.box.contains(document.activeElement) && document.activeElement.matches('textarea');
      if (before) before.box.inert = true;
      else { screen = null; host.replaceChildren(); }
      const reviews = await Promise.all(entry.members.map(async row => {
        const since = performance.now();
        // The list has brought everything but the earlier rounds, and what somebody wrote since.
        try {
          const review = await api('/api/review?' + new URLSearchParams({id: row.asset_id}));
          drafts.learn(row.asset_id, review.drafts, since);
          return review;
        } catch { return {}; }
      }));
      if (ticket !== request) return;
      const top = host.scrollTop, box = build(entry, reviews);
      screen.said = before?.said ?? null;
      host.replaceChildren(box);
      paint();
      if (before?.moved) box.querySelector('.question-row[open]>summary')?.focus();
      else if (before) {
        host.scrollTop = top;
        if (before.typing) (box.querySelector('.question-row[open]') ?? box).querySelector('textarea')?.focus({preventScroll: true});
      } else host.scrollTop = 0;
    },
    leave() { request++; screen = null; },
    paint,
    // The store has other drafts of this question now.
    changed(id) { screen?.items.find(item => item.id === id)?.notes?.paint(); paint(); },
  };
}
