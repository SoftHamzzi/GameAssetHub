/* "Notify this device" in settings. The switch belongs to this browser on this device: it registers with the browser
   maker's push service, and the hub keeps that registration until it is turned off here or removed from the list. */
import {t as $t, text as $text, attr as $attr, live as $live, message, MessageError, errorText} from './i18n.js';

const $ = id => document.getElementById(id);
const store = 'asset-hub-notifications';
const agent = navigator.userAgent;
const apple = /iPhone|iPad|Macintosh/.test(agent) && navigator.maxTouchPoints > 1;
const installed = matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;

// The name the hub gives a registration, so the address itself never has to come back from it.
async function idOf({endpoint}) {
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(endpoint)));
  return Array.from(digest.subarray(0, 8), byte => byte.toString(16).padStart(2, '0')).join('');
}

async function deviceName() {
  const {model} = await navigator.userAgentData?.getHighEntropyValues(['model']).catch(() => ({})) ?? {};
  const system = model || (apple ? /iPhone/.test(agent) ? 'iPhone' : 'iPad'
    : agent.match(/Windows|Android|Macintosh|CrOS|Linux/)?.[0].replace('Macintosh', 'Mac') ?? '');
  const [, browser] = [[/SamsungBrowser/, 'Samsung Internet'], [/Edg/, 'Edge'], [/OPR/, 'Opera'], [/Firefox|FxiOS/, 'Firefox'],
    [/Chrome|CriOS/, 'Chrome'], [/Safari|AppleWebKit/, 'Safari']].find(([mark]) => mark.test(agent)) ?? [];
  return [system, browser].filter(Boolean).join(' · ').slice(0, 60) || 'Browser';
}

export function makeNotifications({el, button, api, jsonPost, preference, openInbox}) {
  const toggle = $('notify-on'), help = $('notify-help'), test = $('notify-test'), feedback = $('notify-feedback');
  const devices = $('notify-devices'), menu = $('settings-menu');
  let turn = Promise.resolve(), registered = null, here = null;

  // The worker writes notifications without a page, so it is told the language chosen here.
  function register() {
    const lang = preference('asset-hub-language');
    registered = navigator.serviceWorker?.register(`/sw.js${lang ? `?${new URLSearchParams({lang})}` : ''}`);
    registered?.catch(() => { /* The switch says so when it is used. */ });
  }
  register();
  window.addEventListener('hub-languagechange', register);
  navigator.serviceWorker?.addEventListener('message', ({data}) => { if (data?.open === 'inbox') openInbox(); });

  const remembered = () => { try { return JSON.parse(preference(store)) || null; } catch { return null; } };
  const remember = value => preference(store, JSON.stringify(value));
  const remove = id => api(`/api/notifications/device?${new URLSearchParams({id})}`, {method: 'DELETE', headers: {'X-Asset-Hub': '1'}});
  async function manager() {
    await registered;
    return (await navigator.serviceWorker.ready).pushManager;
  }
  function tell(text) { $text(feedback, text); feedback.hidden = !text; }

  // Why this browser cannot be notified, or null.
  function obstacle() {
    if (window.top !== window) return $t('notify_framed');
    if (apple && !installed) return $t('notify_apple');
    if (!('PushManager' in window && 'Notification' in window && navigator.serviceWorker)) return $t('notify_unsupported');
    return Notification.permission === 'denied' ? $t('notify_blocked') : null;
  }

  function paint(status) {
    const why = obstacle() ?? (status.available ? null : $t('notify_no_openssl'));
    toggle.checked = Boolean(here);
    toggle.disabled = Boolean(why) && !here;
    test.disabled = !here;
    $text(help, why ?? $t('notify_help'));
    $('notify-window').hidden = window.top === window;
    $text($('notify-count'), $t('notify_devices', {p1: status.devices.length}));
    devices.replaceChildren(...status.devices.map(({id, name, paused, problem}) => {
      const row = el('li'), title = el('span', '', id === here ? $live(() => `${name} (${$t('notify_this_device')})`) : name);
      const state = paused ? $t('notify_paused') : problem && message(problem);
      if (state) title.append(el('small', '', state));
      const drop = button($t('notify_drop'), () => run(async () => {
        const next = await remove(id);
        if (id === here) await leave();
        paint(next);
      }));
      $attr(drop, 'aria-label', $t('notify_remove', {p1: name}));
      row.append(title, drop);
      return row;
    }));
  }

  // One change at a time. What went wrong is said beside the switch, which returns to what is true.
  function run(task) {
    turn = turn.then(async () => {
      tell('');
      try { await task(); } catch (error) {
        toggle.checked = Boolean(here);
        tell(errorText(error));
      }
    });
    return turn;
  }

  async function join(replaces) {
    const {key} = await api('/api/notifications/key', jsonPost({}));
    const push = await manager();
    await (await push.getSubscription())?.unsubscribe();
    const made = await push.subscribe({userVisibleOnly: true, applicationServerKey: key})
      .catch(() => { throw new MessageError($t('notify_not_registered')); });
    try {
      const status = await api('/api/notifications/device', jsonPost({endpoint: made.endpoint, name: await deviceName(), replaces}));
      here = await idOf(made);
      remember({id: here, key});
      return status;
    } catch (error) { await made.unsubscribe(); throw error; }
  }
  async function leave() {
    here = null;
    remember(null);
    await (await (await manager()).getSubscription())?.unsubscribe();
  }

  /* Browsers change a registration by themselves, a hub can lose its key, and another device can remove this one from the
     list. Only the last one means that it should stay off. */
  async function settle() {
    let status = await api('/api/notifications');
    const mine = remembered();
    here = null;
    if (mine && window.top === window && navigator.serviceWorker && 'PushManager' in window) {
      const made = await (await manager()).getSubscription(), id = made && await idOf(made);
      if (Notification.permission !== 'granted') { status = await remove(mine.id); await leave(); }
      else if (id !== mine.id || status.key !== mine.key || status.expired.includes(id)) status = await join(mine.id);
      else if (status.devices.some(item => item.id === id)) here = id;
      else await leave();
    }
    paint(status);
  }

  toggle.onchange = () => {
    const on = toggle.checked;
    // The question comes at once, while the press still counts for the browser.
    const answer = on ? Notification.requestPermission() : null;
    run(async () => {
      if (on) {
        const permission = await answer;
        if (permission === 'granted') paint(await join(remembered()?.id));
        else {
          paint(await api('/api/notifications'));
          if (permission === 'default') tell($t('notify_closed'));
        }
      } else {
        const status = await remove(here);
        await leave();
        paint(status);
      }
    });
  };
  // The hub sends it in its own time and keeps how that went, so this page asks until it is known.
  test.onclick = () => run(async () => {
    test.disabled = true;
    try {
      const made = await (await manager()).getSubscription();
      let mine, status = await api('/api/notifications/test', jsonPost({endpoint: made?.endpoint}))
        .catch(async error => { await settle(); throw error; });
      tell($t('notify_test_sending'));
      for (const end = Date.now() + 90_000; Date.now() < end;) {
        mine = status.devices.find(item => item.id === here);
        if (!mine?.test?.waiting) break;
        await new Promise(resolve => { setTimeout(resolve, 500); });
        status = await api('/api/notifications');
      }
      if (!mine) {
        await settle();
        throw new MessageError($t(here ? 'notify_expired' : 'notify_device_unknown'));
      }
      paint(status);
      if (!mine.test || mine.test.waiting) throw new MessageError($t('notify_test_busy'));
      tell(mine.test.problem ? message(mine.test.problem) : $t('notify_test_sent'));
    } finally { test.disabled = !here; }
  });
  menu.addEventListener('beforetoggle', event => { if (event.newState === 'open') run(settle); });
  // Without a word about a hub that is away: the page says that already.
  const quietly = () => { if (remembered() && !document.hidden) turn = turn.then(settle).catch(() => {}); };
  document.addEventListener('visibilitychange', quietly);
  quietly();
}
