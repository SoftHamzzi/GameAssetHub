// What an answer means, for the form. review_rounds.py holds the same rule for the store.
import {t as $t} from './i18n.js';

const rejectsAll = ({key, result = key === 'none' ? 'changes' : 'approved'}) => result === 'changes';

/* The options a reviewer chooses from: the request's own, then "none of these" unless the request brings one.
   With `picked`, only an answer that picked the hub's own shows it. */
export function answerOptions(options = [], picked) {
  const own = options.filter(option => !option.hub);
  if (!own.length || own.some(({key}) => key === 'none') || picked && !picked.includes('none')) return own;
  return [...own, {key: 'none', label: $t('none_of_these'), result: 'changes', hub: true}];
}

// What the free text next to a result is called. The AI's prompt uses the same names.
export const asksForFixes = status => status === 'changes' || status === 'hold';
export const noteLabel = status => asksForFixes(status) ? $t('what_to_fix') : $t('memo');
export const noteHint = status => asksForFixes(status) ? $t('what_to_fix_hint') : $t('memo_hint');
export const noteText = (status, note) => $t(asksForFixes(status) ? 'fix_note' : 'memo_text', {p1: note});

/* What the choice suggests: 'approved', 'changes', or null. The free texts, a note on an option that was not
   picked and a picture suggest nothing. */
export function reviewResult(options, {picked, optionNotes, otherChecked}) {
  if (otherChecked || options.some(option => picked.includes(option.key) && rejectsAll(option)) ||
      picked.some(key => optionNotes[key]?.trim())) return 'changes';
  return picked.length ? 'approved' : null;
}

// The one place a form's result changes by itself. A pressed result (`decided`) is never touched.
export function settleResult(draft) {
  if (!draft.decided) draft.status = reviewResult(answerOptions(draft.request.options), draft) ?? 'unreviewed';
}

function optionName({key, label}) {
  if (new RegExp(`^${key}(?![\\p{L}\\p{N}_-])`, 'u').test(label)) return key;
  const plain = label.replace(/\[\[image:(?:[^\]]*\/)?([^\]]*)\]\]/g, '$1');
  const short = [...plain.split(/[(\uff08:\uff1a,\uff0c\n]|\.\s|\u3002/)[0].trim()];
  return $t('quoted_name', {p1: short.length > 24 ? `${short.slice(0, 23).join('')}…` : short.join('') || key});
}

/* The answer to a question in a few words. It has no result: what was picked settles it, what was only written stands
   for itself, and so do pictures without a word. */
export function questionAnswer({options = [], picked = [], other_checked: noneFits}, words = '', pictures = []) {
  const labels = options.filter(option => picked.includes(option.key)).map(option => option.label);
  if (labels.length) return labels.join(', ');
  const line = [...words.trim().split('\n')[0]], short = line.length > 40 ? `${line.slice(0, 39).join('')}…` : line.join('');
  if (short) return short;
  if (noneFits) return $t('none_fit');
  return pictures.length ? $t('photos', {p1: pictures.length}) : '';
}

// An answer in a few words, or null before there is one. `names` holds the plain word for each result.
export function decisionText(status, options, picked,
  names = {approved: $t('result_approved'), changes: $t('result_changes'), hold: $t('result_on_hold')}) {
  const kept = options.filter(option => picked.includes(option.key) && !rejectsAll(option));
  if (kept.length && ['approved', 'changes'].includes(status)) {
    return $t(status === 'approved' ? 'result_settled' : 'result_settled_with_fixes', {p1: kept.map(optionName).join(', ')});
  }
  return names[status] ?? null;
}
