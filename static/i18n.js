const languages = ['ko', 'en', 'ja', 'zh'];
const localeTags = {ko: 'ko-KR', en: 'en', ja: 'ja-JP', zh: 'zh-CN'};
const customTag = /^[a-z]{2,3}(?:-[a-z]{4})?(?:-(?:[a-z]{2}|[0-9]{3}))?$/;
const tables = new Map();
const bindings = new WeakMap();
const boundNodes = new Set();
const formatters = new Map();
let language = 'en';
let choice = '';
let changeId = 0;
let packRequest = 0;
let packs = [];
let selector;

export function detectLanguage(preferences) {
  for (const tag of preferences) {
    const primary = tag.toLowerCase().split('-')[0];
    if (languages.includes(primary)) return primary;
  }
  return 'en';
}

export function locale() { return localeTags[language] ?? language; }

function formatter(Type, options) {
  const key = JSON.stringify([Type.name, locale(), options]);
  if (!formatters.has(key)) formatters.set(key, new Type(locale(), options));
  return formatters.get(key);
}

class Localized {
  constructor(render) { this.render = render; }
  toString() { return this.render(); }
}
export const live = render => new Localized(render);
export const joined = (values, separator) => live(() => values.join(separator));
export const number = value => live(() => formatter(Intl.NumberFormat).format(value));
export const numberFormat = options => ({format: value => live(() => formatter(Intl.NumberFormat, options).format(value))});
export const dateFormat = options => ({format: value => live(() => formatter(Intl.DateTimeFormat, options).format(value))});
export const nameOrder = options => ({compare: (a, b) => formatter(Intl.Collator, options).compare(a, b)});

export function t(id, params = {}) {
  return live(() => {
    const table = tables.get(language);
    if (!Object.hasOwn(table, id)) throw new Error(`Missing ${language} translation: ${id}`);
    return table[id].replace(/\{([a-zA-Z0-9_]+)\}/g, (_, key) => {
      if (!Object.hasOwn(params, key)) throw new Error(`Missing parameter ${key}: ${id}`);
      const value = params[key];
      return typeof value === 'number' ? String(number(value)) : String(value ?? '');
    }).replace(particle, resolveParticle);
  });
}

export function message(value) {
  if (!value) return '';
  return t(value.id, Object.fromEntries(Object.entries(value.params).map(([key, item]) =>
    [key, item && typeof item === 'object' ? message(item) : item])));
}

// "(\uc73c)\ub85c" in a message becomes the Korean particle the word before it takes: after a batchim
// other than \u3139, or a letter or digit read with one. A closing quote does not count.
const particle = /([\p{L}\p{N}])([^\p{L}\p{N}]?)\(\uc73c\)\ub85c/gu;
function resolveParticle(_, last, quote) {
  const code = last.charCodeAt(0) - 0xac00, tail = code % 28;
  const closed = code >= 0 && code < 11172 ? tail && tail !== 8 : /[mn036]/i.test(last);
  return `${last}${quote}${closed ? '\uc73c\ub85c' : '\ub85c'}`;
}

// Names and labels from the catalog are usually file data. Only synthetic names
// carry message envelopes; a user file with the same spelling remains literal.
export function catalogLabel(value) {
  if (Array.isArray(value)) return joined(value.map(catalogLabel), ' / ');
  return value && typeof value === 'object' ? message(value) : value;
}

export class MessageError extends Error {
  constructor(value) { super(String(value)); this.localized = value; }
}
export function apiError(data, status) {
  return Object.assign(new MessageError(message(data.error) || t('request_failed', {p1: String(status)})), {id: data.error?.id, status});
}
export function errorText(error) { return error.localized ?? t('operation_failed'); }

// Keep the original parameter values, not guesses based on rendered text. Updating
// a binding never remounts its element, so focus, edits, media and dialogs stay put.
function bind(node, property, value, attribute) {
  const key = attribute ? `@${property}` : property;
  const current = bindings.get(node);
  if (value instanceof Localized) {
    const entries = current ?? new Map();
    if (!current) {
      bindings.set(node, entries);
      boundNodes.add(new WeakRef(node));
    }
    const previous = entries.get(key);
    if (previous) previous.value = value;
    else entries.set(key, {property, value, attribute});
  } else if (current) {
    current.delete(key);
  }
  if (attribute) node.setAttribute(property, value);
  else node[property] = value;
  if (property === 'textContent' && value instanceof Localized) {
    bindings.get(node).get(key).child = node.firstChild;
  }
}
export const text = (node, value) => bind(node, 'textContent', value, false);
export const prop = (node, key, value) => bind(node, key, value, false);
export const attr = (node, key, value) => bind(node, key, value, true);
export const bound = (node, key = 'textContent') => bindings.get(node)?.get(key)?.value;
export function option(value, label) {
  const node = new Option('', value);
  text(node, label);
  return node;
}
export function labelNode(value) {
  const node = document.createTextNode('');
  text(node, value);
  return node;
}

const isCustom = code => Boolean(code) && !languages.includes(code);

async function apply(next) {
  const id = ++changeId;
  const active = next && (!isCustom(next) || tables.has(next)) ? next : detectLanguage(navigator.languages);
  if (!tables.has(active)) {
    const response = await fetch(`/locales/${active}.json`);
    if (!response.ok) throw new Error(`Could not load locale: ${active}`);
    tables.set(active, await response.json());
  }
  if (id !== changeId) return;
  if (isCustom(language) && language !== active) tables.delete(language);
  language = active;
  document.documentElement.lang = active === 'zh' ? 'zh-Hans' : active;
  for (const ref of boundNodes) {
    const node = ref.deref();
    if (!node) { boundNodes.delete(ref); continue; }
    const entries = bindings.get(node);
    for (const [key, entry] of entries) {
      const {property, value, attribute, child} = entry;
      if (property === 'textContent' && node.nodeType === 1) {
        if (child?.parentNode === node) child.nodeValue = String(value);
        else entries.delete(key);
      } else if (attribute) node.setAttribute(property, value);
      else node[property] = value;
    }
  }
  window.dispatchEvent(new Event('hub-languagechange'));
}

export const languagePacks = () => packs;
export function blockedLanguage() {
  if (!isCustom(choice) || language === choice) return null;
  return packs.find(item => item.code === choice) ?? {code: choice, name: choice};
}

function populateSelector() {
  selector.replaceChildren(option('', t('follow_system')), ...languages.map(code => {
    const node = option(code, t(`language_${code}`));
    node.lang = code === 'zh' ? 'zh-Hans' : code;
    return node;
  }), ...packs.map(pack => {
    const node = option(pack.code, pack.blocked ? t('language_blocked_option', {p1: pack.name}) : pack.name);
    node.lang = pack.code;
    node.disabled = pack.blocked;
    if (pack.blocked) prop(node, 'title', joined(pack.reasons.map(message), ' '));
    return node;
  }));
  selector.value = blockedLanguage() ? '' : choice;
}

export async function refreshLanguagePacks() {
  const request = ++packRequest, selected = choice;
  const query = isCustom(selected) ? '?' + new URLSearchParams({selected}) : '';
  const response = await fetch('/api/settings/languages' + query, {cache: 'no-store'});
  if (!response.ok) throw apiError(await response.json(), response.status);
  const data = await response.json();
  if (request !== packRequest || selected !== choice) return;
  packs = data.languages;
  if (isCustom(selected)) {
    if (data.catalog) tables.set(selected, data.catalog);
    await apply(data.catalog ? selected : '');
  }
  populateSelector();
}

export async function initLanguage(preference, start) {
  selector = document.getElementById('language-select');
  const saved = languages.includes(start) ? start : preference('asset-hub-language');
  choice = customTag.test(saved ?? '') ? saved : '';
  await apply(choice);
  if (isCustom(choice)) {
    try { await refreshLanguagePacks(); }
    catch { /* Keep the saved choice and use the system language while its file is unavailable. */ }
  }
  for (const node of document.querySelectorAll('[data-msg]')) {
    text(node, t(node.dataset.msg));
  }
  for (const key of ['title', 'aria-label', 'placeholder', 'alt']) {
    const dataKey = `data-msg-${key}`;
    for (const node of document.querySelectorAll(`[${dataKey}]`)) attr(node, key, t(node.getAttribute(dataKey)));
  }
  populateSelector();
  selector.onchange = async () => {
    const requested = choice = selector.value;
    preference('asset-hub-language', choice);
    if (isCustom(choice)) {
      try { await refreshLanguagePacks(); }
      catch {
        if (requested !== choice) return;
        await apply('');
        populateSelector();
      }
    } else await apply(choice);
  };
  window.addEventListener('languagechange', () => {
    if (!choice || blockedLanguage()) apply(choice);
  });
}
