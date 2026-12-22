import {t as $t, prop as $prop, attr as $attr, live as $live, dateFormat as $dateFormat, joined, bound, labelNode} from './i18n.js';
import {hubIcon, setIconButton} from './actions-menu.js';

const dateFormat = $dateFormat({dateStyle: 'medium', timeStyle: 'short'});
const compactTime = $dateFormat({month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
const sentences = new Intl.Segmenter('ko', {granularity: 'sentence'});
const reviewLabels = {approved: $t('approved'), changes: $t('changes_requested'), hold: $t('on_hold')};

const basename = path => path.split('/').at(-1);
const fileLabel = path => {
  const name = basename(path).split('__').at(-1);
  return name.length > 36 ? `…${name.slice(-35)}` : name;
};
const escapePattern = text => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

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
  reason = '', optionNotes = {}, attachments = []}) {
  return JSON.stringify([status, [...tags].sort(), [...picked].sort(), otherChecked, otherChecked ? other : '', reason,
    Object.entries(optionNotes).filter(([, note]) => note).sort(),
    attachments.map(({path, kind, note = ''}) => [path, kind, note])]);
}

// Whether a review form differs from the stored review. `attachments` are those stored at the last save.
export function unsavedAnswer(record, form, attachments = []) {
  const {updated_at, status, tags, choice, round_state} = record;
  // An answer still has to close a waiting request, even when the stored values already match.
  if (!updated_at || round_state?.state === 'waiting' && form.status !== 'unreviewed') return true;
  return answerKey(form) !== answerKey({status, tags, picked: choice?.picked, other: choice?.other,
    otherChecked: Boolean(choice?.other || choice?.other_checked), reason: choice?.reason,
    optionNotes: choice?.option_notes, attachments});
}

// Save and save-and-deliver of one review form, shared by the inbox card and the inspector.
export function reviewSaveButtons({el, button, labelled = false, keys, unsaved, answered, deliverable, busy, hasTarget, submit}) {
  function face(node, icon, label, shortcut) {
    if (!labelled) return setIconButton(node, icon, label);
    node.replaceChildren(hubIcon(icon), el('span', '', label));
    $prop(node, 'title', shortcut ? $live(() => `${label} (${shortcut})`) : label);
  }
  const save = () => { if (!busy() && unsaved()) submit(false, true); };
  const kind = labelled ? 'review-submit icon-label' : 'review-submit';
  const saveButton = button('', save, kind);
  const sendButton = button('', () => submit(true, unsaved()), `${kind} quiet`);
  face(sendButton, 'send', $t('save_and_send_now'));
  function paint() {
    const dirty = unsaved(), working = busy();
    if (saveButton.dataset.unsaved !== String(dirty)) {
      saveButton.dataset.unsaved = dirty;
      face(saveButton, dirty ? 'save' : 'saved', dirty ? $t('save_review') : $t('review_is_saved'), dirty ? keys : '');
      saveButton.classList.toggle('primary', dirty);
    }
    saveButton.disabled = working || !dirty;
    sendButton.disabled = working || !hasTarget() || !(dirty ? answered() : deliverable());
  }
  paint();
  return {saveButton, sendButton, save, paint};
}

// Every representation of one picture in a review lights up while any of them is hovered or focused.
function lightPicture(node) {
  const scope = node.closest('[data-picture-scope]');
  if (!scope) return;
  const peers = [...scope.querySelectorAll('[data-picture-ref]')]
    .filter(peer => peer.dataset.pictureRef === node.dataset.pictureRef);
  const lit = peers.some(peer => peer.matches(':hover, :focus-visible'));
  for (const peer of peers) peer.toggleAttribute('data-lit', lit);
}

export function linkPicture(node, picture) {
  node.dataset.pictureRef = picture;
  const light = () => lightPicture(node);
  for (const type of ['pointerenter', 'pointerleave', 'focus', 'blur']) node.addEventListener(type, light);
}

// Fills `host` with a thumbnail that shows the magnifier while its picture is lit.
export function pictureThumb(el, src, host = el('span')) {
  host.classList.add('picture-thumb');
  const image = el(src ? 'img' : 'span', 'picture-thumb-image');
  if (src) { image.src = src; image.loading = 'lazy'; $prop(image, 'alt', ''); }
  host.append(image, hubIcon('search'));
  return host;
}

export function requestPictures({el, button, open, current, fileURL}, files = []) {
  const references = pictureReferences(files);
  const byPath = new Map(files.map(({path}, index) => [path, $t('image', {p1: index + 1})]));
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
      link.href = '/?' + new URLSearchParams({folder: part.path.split('/').slice(0, -1).join('/'), file: part.path});
      link.onclick = event => {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault(); open(part.path);
      };
      linkPicture(link, part.path);
      parent.append(link);
    }
    return node;
  }
  function strip() {
    if (!files.length) return null;
    const node = el('div', 'request-pictures');
    node.setAttribute('role', 'group'); $attr(node, 'aria-label', $t('review_images'));
    for (const [index, {path, caption}] of files.entries()) {
      const control = button('', () => open(path), 'request-picture');
      control.dataset.reviewPicture = path;
      control.setAttribute('aria-pressed', String(current() === path));
      $prop(control, 'title', path);
      // Models and other files have no picture to show; the empty tile still carries the magnifier.
      control.append(pictureThumb(el, /\.(?:png|jpe?g|webp|gif|bmp)$/i.test(path) ? fileURL(path) : null),
        el('b', '', $t('image', {p1: index + 1})), el('span', '', caption || basename(path)));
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
  return {text, request,
    // Keep links embedded in option labels navigable even when the answer form is inert.
    lockedLinks(options = []) {
      return options.map(({label}) => text('p', '', label, true)).filter(Boolean);
    }};
}

function time(el, stamp, prefix) {
  const date = new Date(stamp);
  if (!stamp || !Number.isFinite(date.getTime())) return null;
  const node = el('time', '', $live(() => `${prefix} ${compactTime.format(date)}`));
  node.dateTime = stamp;
  $prop(node, 'title', $live(() => `${prefix} ${dateFormat.format(date)}`));
  return node;
}

const roundLabels = {waiting: 'new_request_awaiting_an_answer', unsent: 'answered_not_sent', sent: 'sent_ai_is_working',
  acknowledged: 'received_by_ai', handled: 'completed', corrected: 'edited_resend_required'};
export const roundLabel = info => $t('round', {p1: info.round, p2: $t(roundLabels[info.state])});

export function roundBadge(el, info, {compact = false} = {}) {
  if (!info) return null;
  const phrase = roundLabel(info);
  const node = el(compact ? 'small' : 'div', `round-badge${compact ? ' round-compact' : ''}`);
  node.dataset.roundState = info.state;
  if (compact && !info.editable) node.classList.add('round-locked');
  node.append(el(compact ? 'span' : 'strong', '', phrase));
  const details = [];
  if (info.requested_at) details.push(time(el, info.requested_at, $t('received')));
  if (info.sent_at) details.push(time(el, info.sent_at, $t('sent')));
  if (info.at !== info.sent_at && info.at !== info.requested_at) details.push(time(el, info.at, $t('processed')));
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

export function lockRound(el, form, edit) {
  const region = el('div', 'locked-review');
  region.setAttribute('role', 'group');
  $attr(region, 'aria-label', $t('sent_answer_read_only'));
  form.classList.add('round-locked');
  form.inert = true;
  region.append(el('strong', 'round-stamp', $t('sent')), form, edit);
  return region;
}

export function sentRound({el, fileURL, pictures}, snapshot) {
  if (!snapshot) return null;
  const details = el('details', 'sent-round');
  const header = el('summary');
  header.append(el('strong', 'round-stamp', $t('sent')), labelNode($t('sent_answer')));
  details.append(header);
  const choice = snapshot.choice ?? {}, request = snapshot.review_request ?? {};
  const status = reviewLabels[snapshot.status];
  if (status) details.append(el('strong', '', status));
  const view = pictures(request.files);
  const req = view.request(request);
  if (req) details.append(req);
  const choices = el('ul', 'sent-options');
  for (const option of request.options ?? []) {
    const entry = view.text('li', '', `${(choice.picked ?? []).includes(option.key) ? '☑' : '☐'} ${option.label}`);
    if (request.recommended?.includes(option.key)) entry.append(optionRecommendation(el));
    if (choice.option_notes?.[option.key]) entry.append(el('p', '', choice.option_notes[option.key]));
    choices.append(entry);
  }
  if (choice.other || choice.other_checked) choices.append(el('li', '', $t('other_2', {p1: choice.other ? `: ${choice.other}` : ''})));
  if (choices.children.length) details.append(choices);
  if (choice.reason) details.append(el('p', '', $t('reason', {p1: choice.reason})));
  if (snapshot.notes) details.append(el('p', '', $t('note', {p1: snapshot.notes})));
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
