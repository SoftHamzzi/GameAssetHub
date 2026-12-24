/* "Notify this device" in settings. The switch belongs to this browser on this device: it registers with the browser
   maker's push service, and the hub keeps that registration until it is turned off here or removed from the list. */
import {t as $t, text as $text, attr as $attr, live as $live, message, MessageError, errorText} from './i18n.js';

const $ = id => document.getElementById(id);
const store = 'asset-hub-notifications';
const agent = navigator.userAgent;
const apple = /iPhone|iPad|Macintosh/.test(agent) && navigator.maxTouchPoints > 1;
const installed = matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;

// A short mark of a registration's address, to notice when the browser changes it.
async function addressOf({endpoint}) {
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(endpoint)));
  return Array.from(digest.subarray(0, 8), byte => byte.toString(16).padStart(2, '0')).join('');
}

// The hub's key a registration was made with, spelled as the hub spells it.
const keyOf = ({options}) => options?.applicationServerKey &&
  btoa(String.fromCharCode(...new Uint8Array(options.applicationServerKey))).replaceAll('+', '-').replaceAll('/', '_').replaceAll('=', '');

async function deviceName() {
  const {model} = await navigator.userAgentData?.getHighEntropyValues(['model']).catch(() => ({})) ?? {};
  const system = model || (apple ? /iPhone/.test(agent) ? 'iPhone' : 'iPad'
    : agent.match(/Windows|Android|Macintosh|CrOS|Linux/)?.[0].replace('Macintosh', 'Mac') ?? '');
  const [, browser] = [[/SamsungBrowser/, 'Samsung Internet'], [/Edg/, 'Edge'], [/OPR/, 'Opera'], [/Firefox|FxiOS/, 'Firefox'],
    [/Chrome|CriOS/, 'Chrome'], [/Safari|AppleWebKit/, 'Safari']].find(([mark]) => mark.test(agent)) ?? [];
  return [system, browser].filter(Boolean).join(' · ').slice(0, 60) || 'Browser';
}

export function makeNotifications({el, button, api, jsonPost, preference, openInbox, reading}) {
  const toggle = $('notify-on'), help = $('notify-help'), test = $('notify-test'), feedback = $('notify-feedback');
  const devices = $('notify-devices'), menu = $('settings-menu');
  let queue = Promise.resolve(), registered = null, known = {available: true, key: null, expired: {}, devices: []};

  // The worker writes notifications without a page, so it is told the language chosen here.
  function register() {
    const lang = preference('asset-hub-language');
    registered = navigator.serviceWorker?.register(`/sw.js${lang ? `?${new URLSearchParams({lang})}` : ''}`, {scope: '/assethub/'});
    registered?.catch(() => { /* The switch says so when it is used. */ });
  }
  register();
  window.addEventListener('hub-languagechange', register);
  navigator.serviceWorker?.addEventListener('message', ({data}) => { if (data?.open === 'inbox') openInbox(); });

  /* What this browser noted: {id, turn, key, address, on, pending}. It picks its own `id` once and gives each change to
     its registration the next `turn`. The change is noted before the hub is asked, and `pending` until the hub has
     answered, so the same request is repeated until then. The hub takes each number once and never an older one, so it
     does not matter how often, how late or in which order the requests arrive.
     1.4.1 noted {id, key}, and its id was the mark of the address. */
  function noted() {
    let found;
    try { found = JSON.parse(preference(store)); } catch { /* Nothing readable is nothing. */ }
    if (!found?.id) return null;
    return found.turn === undefined ? {id: found.id, turn: 0, key: found.key, address: found.id, on: true, pending: false} : found;
  }
  const note = value => preference(store, JSON.stringify(value));
  // Two windows open at once, as after an update, take turns.
  const locked = task => navigator.locks ? navigator.locks.request(store, task) : task();
  const ask = (path, options) => api(path, {...options, limit: 10_000});
  const remove = query => ask(`/api/notifications/device?${new URLSearchParams(query)}`, {method: 'DELETE', headers: {'X-Asset-Hub': '1'}});
  async function manager() {
    await registered;
    return (await navigator.serviceWorker.ready).pushManager;
  }
  const subscription = async () => (await manager()).getSubscription();
  // The registration for the whole address, as hubs before 1.4.2 made it. Its notifications carry the browser's icon.
  async function former() {
    const found = window.top === window && await navigator.serviceWorker?.getRegistration('/');
    return found && new URL(found.scope).pathname === '/' ? found : null;
  }
  function tell(text) { $text(feedback, text); feedback.hidden = !text; }

  // Why this browser cannot be notified, or null.
  function obstacle() {
    if (window.top !== window) return $t('notify_framed');
    if (apple && !installed) return $t('notify_apple');
    if (!('PushManager' in window && 'Notification' in window && navigator.serviceWorker)) return $t('notify_unsupported');
    return Notification.permission === 'denied' ? $t('notify_blocked') : null;
  }

  function paint(status = known) {
    known = status;
    const why = obstacle() ?? (status.available ? null : $t('notify_no_openssl')), mine = noted(), here = mine?.on ? mine.id : null;
    toggle.checked = Boolean(here);
    toggle.disabled = Boolean(why) && !here;
    test.disabled = !here || mine.pending;
    $text(help, why ?? $t(here && mine.pending ? 'notify_waiting' : 'notify_help'));
    $('notify-window').hidden = window.top === window;
    $text($('notify-count'), $t('notify_devices', {p1: status.devices.length}));
    devices.replaceChildren(...status.devices.map(({id, turn, name, paused, problem}) => {
      const row = el('li'), title = el('span', '', id === here ? $live(() => `${name} (${$t('notify_this_device')})`) : name);
      const state = paused ? $t('notify_paused') : problem && message(problem);
      if (state) title.append(el('small', '', state));
      const drop = button($t('notify_drop'), () => run(() => locked(async () => {
        paint(id === here ? await off() : await remove({id, turn}));
      })));
      $attr(drop, 'aria-label', $t('notify_remove', {p1: name}));
      row.append(title, drop);
      return row;
    }));
  }

  // What went wrong is said beside the switch, which returns to what is true. A request without an answer is no failure:
  // the switch keeps saying what was asked for, and the same is asked again until the hub answers.
  function failed(error, quiet) {
    paint();
    if (!error.localized && (noted()?.on || noted()?.pending)) reading.missed(quietly);
    if (!quiet && (error.localized || !noted()?.pending)) tell(errorText(error));
  }
  // One change at a time.
  function run(task) {
    queue = queue.then(async () => {
      tell('');
      try { await task(); if (!noted()?.pending) reading.settle(); } catch (error) { failed(error); }
    });
    return queue;
  }

  // Asks the hub for exactly what is noted.
  async function tellHub() {
    const {id, turn, on: wanted} = noted();
    let status;
    try {
      status = wanted ? await ask('/api/notifications/device',
        jsonPost({id, turn, endpoint: (await subscription()).endpoint, name: await deviceName()})) : await remove({id, turn, own: 1});
    } catch (error) {
      // The hub refused: this device is off, and says so to the hub as its next change.
      if (wanted && error.status < 500) await off().catch(() => {});
      throw error;
    }
    note({...noted(), pending: false});
    return status;
  }
  async function on(fresh = false) {
    const {key} = await ask('/api/notifications/key', jsonPost({}));
    const push = await manager(), found = await push.getSubscription(), keep = found && !fresh && keyOf(found) === key;
    if (found && !keep) await found.unsubscribe();
    const made = keep ? found : await push.subscribe({userVisibleOnly: true, applicationServerKey: key})
      .catch(() => { throw new MessageError($t('notify_not_registered')); });
    const last = noted();
    note({id: last?.id ?? crypto.randomUUID(), turn: (last?.turn ?? 0) + 1, key, address: await addressOf(made), on: true, pending: true});
    return tellHub();
  }
  async function off() {
    const last = noted();
    if (!last?.on) return ask('/api/notifications');
    note({...last, turn: last.turn + 1, on: false, pending: true});
    await (await subscription())?.unsubscribe();
    return tellHub();
  }

  /* Browsers change a registration by themselves, a hub can lose its key, and another device can remove this one from the
     list. Only the last one means that it should stay off. A device with the former registration moves to the new one,
     and the former one goes only after the hub has said that it has the new address. */
  async function check() {
    if (noted()?.pending && !noted().on) await tellHub();
    let status = await ask('/api/notifications');
    const last = noted();
    if (last?.on && window.top === window && navigator.serviceWorker && 'PushManager' in window) {
      const made = await subscription(), address = made && await addressOf(made);
      if (Notification.permission !== 'granted') status = await off();
      else if (status.key !== last.key || status.expired[last.id] === last.turn) status = await on(true);
      else if (last.pending && address === last.address) status = await tellHub();
      else if (!last.pending && !status.devices.some(({id}) => id === last.id)) status = await off();
      else if (address !== last.address) status = await on();
    }
    const old = await former();
    await (await old?.pushManager?.getSubscription())?.unsubscribe();
    await old?.unregister();
    paint(status);
  }

  toggle.onchange = () => {
    const wanted = toggle.checked;
    // The question comes at once, while the press still counts for the browser.
    const answer = wanted ? Notification.requestPermission() : null;
    run(async () => {
      const permission = await answer;
      if (!wanted) await locked(async () => paint(await off()));
      else if (permission === 'granted') await locked(async () => paint(await on()));
      else {
        paint(await ask('/api/notifications'));
        if (permission === 'default') tell($t('notify_closed'));
      }
    });
  };
  // The hub sends it in its own time and keeps how that went, so this page asks until it is known.
  test.onclick = () => run(async () => {
    test.disabled = true;
    try {
      let mine, status = await ask('/api/notifications/test', jsonPost({endpoint: (await subscription())?.endpoint}))
        .catch(async error => { await locked(check); throw error; });
      tell($t('notify_test_sending'));
      for (const end = Date.now() + 90_000; Date.now() < end;) {
        mine = status.devices.find(item => item.id === noted()?.id);
        if (!mine?.test?.waiting) break;
        await new Promise(resolve => { setTimeout(resolve, 500); });
        status = await ask('/api/notifications');
      }
      if (!mine) {
        await locked(check);
        throw new MessageError($t(noted()?.on ? 'notify_expired' : 'notify_device_unknown'));
      }
      paint(status);
      if (!mine.test || mine.test.waiting) throw new MessageError($t('notify_test_busy'));
      tell(mine.test.problem ? message(mine.test.problem) : $t('notify_test_sent'));
    } finally { paint(); }
  });
  menu.addEventListener('beforetoggle', event => { if (event.newState === 'open') run(() => locked(check)); });
  // Without a word about a hub that is away: the page says that already.
  function quietly() {
    if (document.hidden) return;
    queue = queue.then(async () => {
      if (!noted()?.on && !noted()?.pending && !await former()) return;
      await locked(check);
      reading.settle();
    }).catch(error => failed(error, true));
  }
  document.addEventListener('visibilitychange', quietly);
  quietly();
}
