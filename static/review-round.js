import {t as $t, text as $text, prop as $prop, attr as $attr, live as $live, dateFormat as $dateFormat, joined, bound, labelNode} from './i18n.js';
import {hubIcon, setIconLabel} from './actions-menu.js';
import {answerOptions, decisionText, noteText} from './review-result.js';

const dateFormat = $dateFormat({dateStyle: 'medium', timeStyle: 'short'});
export const compactTime = $dateFormat({month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
const sentences = new Intl.Segmenter('ko', {granularity: 'sentence'});

const basename = path => path.split('/').at(-1);
const fileLabel = path => {
  const name = basename(path).split('__').at(-1);
  return name.length > 36 ? `…${name.slice(-35)}` : name;
};
const escapePattern = text => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

const kinds = new Map(Object.entries({
  image: 'png jpg jpeg webp gif bmp avif tif tiff exr', audio: 'wav ogg mp3 flac', video: 'mp4 webm mov',
  model: 'glb gltf fbx obj', blend: 'blend', effect: 'fxrec',
}).flatMap(([kind, extensions]) => extensions.split(' ').map(extension => [extension, kind])));
const fileKind = path => kinds.get(basename(path).split('.').at(-1).toLowerCase()) ?? 'other';
export const kindGlyphs = {model: '◇', blend: '◈', image: '▧', audio: '♫', video: '▷', text: '≡'};
// The name a request's file goes by. One count runs over the whole request, whatever the kinds.
export function requestFileLabel(path, number) {
  switch (fileKind(path)) {
    case 'image': return $t('image', {p1: number});
    case 'audio': return $t('request_sound', {p1: number});
    case 'video': return $t('request_video', {p1: number});
    case 'model': case 'blend': return $t('request_model', {p1: number});
    case 'effect': return $t('request_effect', {p1: number});
    default: return $t('request_file', {p1: number});
  }
}

export function pictureReferences(files = []) {
  const byName = new Map();
  for (const {path} of files) {
    const name = basename(path);
    byName.set(name, byName.has(name) ? null : path);
  }
  const bare = [...byName].filter(([, path]) => path).map(([name]) => name)
    .sort((a, b) => b.length - a.length).map(escapePattern);
  const explicit = String.raw`\[\[image:([^\]\r\n]*)\]\]`;
  // Korean particles may follow an extension without a space: "Front.png를".
  const names = bare.length ? String.raw`|(?<![\p{L}\p{N}_.\-/\\])(?:${bare.join('|')})(?![\w\-/\\]|\.[\p{L}\p{N}_])` : '';
  const pattern = new RegExp(explicit + names, 'gu');
  return function* references(text) {
    let cursor = 0;
    for (const match of text.matchAll(pattern)) {
      const path = match[1] ?? byName.get(match[0]);
      if (!path || /[:\\[\]\x00-\x1f\x7f]/.test(path) ||
          path.split('/').some(part => !part || part === '.' || part === '..')) continue;
      if (match.index > cursor) yield {text: text.slice(cursor, match.index)};
      yield {text: basename(path), path};
      cursor = match.index + match[0].length;
    }
    if (cursor < text.length) yield {text: text.slice(cursor)};
  };
}

export function optionRecommendation(el) {
  const icon = el('span', 'choice-recommended');
  icon.role = 'img';
  $prop(icon, 'title', $t('ai_recommendation'));
  $attr(icon, 'aria-label', bound(icon, 'title'));
  icon.append(hubIcon('thumbsUp'));
  return icon;
}

// What a save would persist. Option order, tag order and the text of an unchecked "other" do not count.
function answerKey({status = 'unreviewed', tags = [], picked = [], other = '', otherChecked = false,
  reason = '', notes = '', optionNotes = {}, attachments = []}) {
  return JSON.stringify([status, [...tags].sort(), [...picked].sort(), otherChecked, otherChecked ? other : '', reason, notes,
    Object.entries(optionNotes).filter(([, note]) => note).sort(),
    attachments.map(({path, kind, note = ''}) => [path, kind, note])]);
}

// Whether a review form differs from the stored review. `attachments` are those stored at the last save.
export function unsavedAnswer(record, form, attachments = []) {
  const {updated_at, status, tags, notes, choice, round_state} = record;
  // An answer still has to close a waiting request, even when the stored values already match.
  if (!updated_at || round_state?.state === 'waiting' && form.status !== 'unreviewed') return true;
  return answerKey(form) !== answerKey({status, tags, notes, picked: choice?.picked, other: choice?.other,
    otherChecked: Boolean(choice?.other || choice?.other_checked), reason: choice?.reason,
    optionNotes: choice?.option_notes, attachments});
}

// Older hubs could store an answer without a result. The request still waits, so it counts as not saved.
export function unfinishedAnswer({round_state, choice}) {
  return round_state?.state === 'waiting' && Boolean(choice &&
    (choice.picked.length || choice.other || choice.other_checked || choice.reason || choice.option_notes));
}

// Save and save-and-deliver of an answer, to a picture review and to a question alike. `saveWords` names what is saved.
export function reviewSaveButtons({button, keys, saveWords = $t('save_review'), unsaved, deliverable, busy, hasTarget, submit}) {
  function face(node, icon, label, shortcut) {
    $prop(setIconLabel(node, icon, label), 'title', shortcut ? $live(() => `${label} (${shortcut})`) : label);
  }
  const save = () => { if (!busy() && unsaved()) submit(false, true); };
  const saveButton = button('', save, 'icon-label');
  const sendButton = button('', () => submit(true, unsaved()), 'icon-label quiet');
  face(sendButton, 'send', $t('save_and_send_now'));
  function paint() {
    const dirty = unsaved(), working = busy();
    if (saveButton.dataset.unsaved !== String(dirty)) {
      saveButton.dataset.unsaved = dirty;
      face(saveButton, dirty ? 'save' : 'saved', dirty ? saveWords : $t('review_is_saved'), dirty ? keys : '');
      saveButton.classList.toggle('primary', dirty);
    }
    saveButton.disabled = working || !dirty;
    sendButton.disabled = working || !hasTarget() || !dirty && !deliverable();
  }
  paint();
  return {saveButton, sendButton, save, paint};
}

// Every representation of one picture in a review lights up while any of them is hovered or focused.
// While reviewing, the whole page is about one request.
function lightPicture(node) {
  const scope = node.closest('[data-mode=review]') ?? node.closest('[data-picture-scope]');
  if (!scope) return;
  const peers = [...scope.querySelectorAll('[data-picture-ref]')]
    .filter(peer => peer.dataset.pictureRef === node.dataset.pictureRef);
  const lit = peers.some(peer => peer.matches(':hover, :focus-visible'));
  for (const peer of peers) peer.toggleAttribute('data-lit', lit);
}

function linkPicture(node, picture) {
  node.dataset.pictureRef = picture;
  const light = () => lightPicture(node);
  for (const type of ['pointerenter', 'pointerleave', 'focus', 'blur']) node.addEventListener(type, light);
}

// The files that play right now. A row's mark says what pressing it does: play it, or stop it.
const playing = new Set();
export const isPlaying = path => playing.has(path);
function paintMark(thumb) {
  const path = thumb.dataset.playMark, on = playing.has(path);
  const plays = on || ['audio', 'video', 'effect'].includes(fileKind(path));
  const icon = hubIcon(on ? 'stop' : plays ? 'play' : 'search');
  if (plays) { icon.removeAttribute('aria-hidden'); icon.setAttribute('role', 'img'); $attr(icon, 'aria-label', on ? $t('stop_playing') : $t('play')); }
  thumb.toggleAttribute('data-plays', plays); thumb.toggleAttribute('data-playing', on);
  thumb.querySelector('svg')?.remove(); thumb.append(icon);
}
// Sounds report on every frame, so this touches the page only on a change.
export function markPlaying(path, on) {
  if (!path || playing.has(path) === on) return;
  if (on) playing.add(path); else playing.delete(path);
  for (const thumb of document.querySelectorAll('[data-play-mark]')) if (thumb.dataset.playMark === path) paintMark(thumb);
}

/* The file's picture, or the one its card has drawn, or its glyph. On top sits the play mark, or a
   magnifier while the picture is lit. */
export function fileThumb({el, fileURL}, path, marked = true) {
  const host = el('span', 'picture-thumb'), kind = fileKind(path ?? '');
  const plays = marked && ['audio', 'video', 'effect'].includes(kind);
  const src = /\.(?:png|jpe?g|webp|gif|bmp|avif)$/i.test(path) ? fileURL(path, null, 320)
    : ['audio', 'model', 'blend', 'effect'].includes(kind) ? '/api/thumb?' + new URLSearchParams({path}) : null;
  function glyph() {
    const node = el('span', 'picture-thumb-image', plays ? '' : kindGlyphs[kind] ?? '□');
    node.setAttribute('aria-hidden', 'true');
    return node;
  }
  if (src) {
    const image = el('img', 'picture-thumb-image'); image.loading = 'lazy'; $prop(image, 'alt', '');
    image.onerror = () => image.replaceWith(glyph()); image.src = src; host.append(image);
  } else host.append(glyph());
  if (marked) { host.dataset.playMark = path; paintMark(host); }
  else host.append(hubIcon('search'));
  return host;
}

// The requests on screen.
function requestLists() {
  return [...document.querySelectorAll('.request-pictures')].filter(node => node.checkVisibility())
    .map(node => ({node, rows: [...node.querySelectorAll('[data-review-picture]')]}));
}
// Row `number` of the request being worked in, or of the one whose file is open, or of the first.
export function requestRow(number, target, current) {
  const lists = requestLists();
  const list = lists.find(({node}) => node.closest('[data-picture-scope]')?.contains(target))
    ?? lists.find(({rows}) => rows.some(row => row.dataset.reviewPicture === current)) ?? lists[0];
  return list?.rows[number - 1];
}
// A card's texts, the summary first: a model's clip is named in one of them.
const cardWords = ({caption, description}) => [caption, description];
// What a request on screen says about this file, or nothing when none lists it.
export function requestWords(path) {
  const row = requestLists().flatMap(({rows}) => rows).find(row => row.dataset.reviewPicture === path);
  return row && cardWords(row.dataset);
}

/* What a preview says about its file while the request being answered lists it: the number among the request's files and
   the full explanation. That request is the strip of the review mode, otherwise the one in the answer form. Each such
   place is a `.picture-note`. With a `node`, `path` is the file it shows from now on; without one, all are painted again
   because the request changed. */
export function paintPictureNotes(node, path) {
  if (node) node.dataset.notePath = path ?? '';
  const rows = [...document.querySelectorAll(document.getElementById('workspace').dataset.mode === 'review'
    ? '#review-strip [data-review-picture]' : '#review-panel>.review-request [data-review-picture]')];
  for (const note of node ? [node] : document.querySelectorAll('.picture-note')) {
    const at = rows.findIndex(row => row.dataset.reviewPicture === note.dataset.notePath);
    note.hidden = at < 0;
    if (at < 0) continue;
    const [place, words] = note.children, file = note.dataset.notePath, total = rows.length;
    const {description} = rows[at].dataset, key = `${at}/${total} ${file}`;
    // Painting what is already there would scroll a long explanation back to its start.
    if (note.dataset.noteKey === key && words.textContent === description) continue;
    note.dataset.noteKey = key;
    $text(place, $live(() => `${requestFileLabel(file, at + 1)} / ${total}`));
    words.textContent = description;
    note.scrollTop = 0;
  }
}

export function requestPictures({el, button, open, current, fileURL}, files = []) {
  const references = pictureReferences(files);
  const byPath = new Map(files.map(({path}, index) => [path, requestFileLabel(path, index + 1)]));
  const words = new Map(files.map(file => [file.path, cardWords(file)]));
  function text(tag, className, value, linkedOnly = false) {
    const parts = [...references(value)];
    if (linkedOnly && !parts.some(part => part.path)) return null;
    const node = el(tag, className);
    let parent = node;
    for (const part of parts) {
      if (!part.path) {
        for (const chunk of part.text.split(/([「」])/)) {
          if (chunk === '「' && parent === node) {
            parent = el('span', 'review-quote'); node.append(parent);
          }
          parent.append(chunk);
          if (chunk === '」') parent = node;
        }
        continue;
      }
      const label = byPath.get(part.path);
      const link = el('a', label ? 'review-picture-link picture-chip' : 'review-picture-link', label || fileLabel(part.path));
      $prop(link, 'title', part.path);
      link.href = location.pathname + '?' + new URLSearchParams({folder: part.path.split('/').slice(0, -1).join('/'), file: part.path});
      link.onclick = event => {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault(); open(part.path, words.get(part.path));
      };
      linkPicture(link, part.path);
      parent.append(link);
    }
    return node;
  }
  function strip() {
    if (!files.length) return null;
    const node = el('div', 'request-pictures');
    node.setAttribute('role', 'group'); $attr(node, 'aria-label', $t('review_files'));
    for (const {path, caption, description} of files) {
      const control = button('', () => open(path, words.get(path)), 'request-picture');
      Object.assign(control.dataset, {reviewPicture: path, caption, description});
      control.setAttribute('aria-pressed', String(current() === path));
      $prop(control, 'title', path);
      control.append(fileThumb({el, fileURL}, path), el('b', '', byPath.get(path)), el('span', '', caption || basename(path)));
      linkPicture(control, path);
      node.append(control);
    }
    return node;
  }
  function prose(value) {
    const body = el('div', 'review-prose');
    for (const paragraph of value.split(/\r?\n[ \t]*\r?\n/)) {
      if (!paragraph.trim()) continue;
      if (paragraph.length <= 180 || paragraph.includes('\n')) {
        body.append(text('p', '', paragraph)); continue;
      }
      let group = '', quoted = false, count = 0;
      for (const {segment} of sentences.segment(paragraph)) {
        group += segment;
        for (const bracket of segment.matchAll(/[「」]/g)) quoted = bracket[0] === '「';
        if (++count >= 2 && !quoted) {
          body.append(text('p', '', group.trim())); group = ''; count = 0;
        }
      }
      if (group.trim()) body.append(text('p', '', group.trim()));
    }
    return body;
  }
  function request({summary, question}) {
    if (!summary && !question && !files.length) return null;
    const section = el('section', 'review-request');
    section.append(el('h3', 'review-heading', $t('ai_request')));
    if (summary) section.append(prose(summary));
    if (question) section.append(text('p', 'round-question', question));
    const pictures = strip();
    if (pictures) section.append(pictures);
    return section;
  }
  return {text, request, strip,
    // Keep links embedded in option labels navigable even when the answer form is inert.
    lockedLinks(options = []) {
      return options.map(({label}) => text('p', '', label, true)).filter(Boolean);
    }};
}

function time(el, stamp, prefix) {
  const date = new Date(stamp);
  if (!stamp || !Number.isFinite(date.getTime())) return null;
  const node = el('time', '', $live(() => `${prefix} ${compactTime.format(date)}`.trim()));
  node.dateTime = stamp;
  $prop(node, 'title', $live(() => `${prefix} ${dateFormat.format(date)}`.trim()));
  return node;
}

const roundLabels = {waiting: 'new_request_awaiting_an_answer', unsent: 'answered_not_sent', sending: 'sending_now',
  unknown: 'delivery_unknown', sent: 'sent_not_confirmed',
  acknowledged: 'received_by_ai', handled: 'completed', closed: 'closed_by_a_new_round', corrected: 'edited_resend_required',
  open: 'new_review_not_sent_yet'};
export const roundLabel = info => $t('round', {p1: info.round, p2: $t(roundLabels[info.state])});
// Nobody has said yet, or ever, that such an answer arrived, so nothing on the page calls it sent.
const inDoubt = state => state === 'sending' || state === 'unknown';

export function roundBadge(el, info, {compact = false} = {}) {
  if (!info) return null;
  const phrase = roundLabel(info);
  const node = el(compact ? 'small' : 'div', `round-badge${compact ? ' round-compact' : ''}`);
  node.dataset.roundState = info.state;
  if (compact && !info.editable) node.classList.add('round-locked');
  node.append(el(compact ? 'span' : 'strong', '', phrase));
  const details = [];
  if (info.requested_at) details.push(time(el, info.requested_at, $t('received')));
  if (info.sent_at) details.push(time(el, info.sent_at, inDoubt(info.sent_state) ? '' : $t('sent')));
  if (info.state !== 'open' && info.at !== info.sent_at && info.at !== info.requested_at) details.push(time(el, info.at, $t('processed')));
  const stamps = details.filter(Boolean);
  if (stamps.length && !compact) {
    const line = el('div', 'round-times');
    stamps.forEach((stamp, index) => { if (index) line.append(' · '); line.append(stamp); });
    node.append(line);
  }
  if (info.ai_note && !compact) node.append(el('p', '', info.ai_note));
  $prop(node, 'title', joined([phrase, ...stamps.map(item => bound(item, 'title')), info.ai_note].filter(Boolean), ' · '));
  return node;
}

export function roundPresentation(info, reopened) {
  const wasSent = info && !info.editable;
  return {
    locked: Boolean(wasSent && !reopened),
    banner: wasSent && reopened ? {...info, state: 'corrected', ai_note: null} : info,
  };
}

export function lockRound(el, form, actions, state) {
  const region = el('div', 'locked-review');
  region.setAttribute('role', 'group');
  $attr(region, 'aria-label', $t('sent_answer_read_only'));
  form.classList.add('round-locked');
  form.inert = true;
  const row = el('div', 'actions round-actions');
  row.append(...actions);
  region.append(el('strong', 'round-stamp', $t(inDoubt(state) ? roundLabels[state] : 'sent')), form, row);
  return region;
}

export function sentRound({el, fileURL, pictures}, snapshot) {
  if (!snapshot) return null;
  const details = el('details', 'sent-round');
  const header = el('summary');
  header.append(el('strong', 'round-stamp', $t(inDoubt(snapshot.state) ? roundLabels[snapshot.state] : 'sent')), labelNode($t('sent_answer')));
  details.append(header);
  const choice = snapshot.choice ?? {}, request = snapshot.review_request ?? {};
  const verdict = decisionText(snapshot.status, request.options ?? [], choice.picked ?? []);
  if (verdict) details.append(el('strong', '', verdict));
  const view = pictures(request.files);
  const req = view.request(request);
  if (req) details.append(req);
  const choices = el('ul', 'sent-options');
  for (const option of answerOptions(request.options, choice.picked ?? [])) {
    const entry = view.text('li', '', `${(choice.picked ?? []).includes(option.key) ? '☑' : '☐'} ${option.label}`);
    if (request.recommended?.includes(option.key)) entry.append(optionRecommendation(el));
    if (choice.option_notes?.[option.key]) entry.append(el('p', '', choice.option_notes[option.key]));
    choices.append(entry);
  }
  if (choice.other || choice.other_checked) choices.append(el('li', '', $t('other_2', {p1: choice.other ? `: ${choice.other}` : ''})));
  if (choices.children.length) details.append(choices);
  if (choice.reason) details.append(el('p', '', $t('reason', {p1: choice.reason})));
  if (snapshot.notes) details.append(el('p', '', noteText(snapshot.status, snapshot.notes)));
  if (snapshot.markups?.length) {
    const pictures = el('div', 'attachment-chips');
    snapshot.markups.forEach((item, index) => {
      const ref = el('a', 'attachment-thumb'); ref.href = fileURL(item.path);
      ref.target = '_blank'; ref.rel = 'noopener'; $prop(ref, 'title', item.note || $t('open_sent_attachment'));
      const image = el('img'); image.src = ref.href; $prop(image, 'alt', `#${index + 1} ${ref.title}`); image.loading = 'lazy';
      ref.append(image); pictures.append(ref);
    });
    details.append(pictures);
  }
  return details;
}
