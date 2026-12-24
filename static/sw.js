/* Keeps no copy of anything, so an installed app can never show an old page or an old review.
   It says what to do when the hub does not answer, and shows the notifications this device asked for.
   The server fills in the words. */
const words = __WORDS__;
const wait = 12000;

const page = running => `<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"><title>GameAssetHub</title><style>
:root {color-scheme:light dark;background:light-dark(#f0f2f7,#12151b);color:light-dark(#24283a,#ededf3);font:16px/1.6 "Segoe UI",system-ui,sans-serif}
:root[data-look=dark] {color-scheme:dark} :root[data-look=light] {color-scheme:light}
body {min-height:100dvh;margin:0;display:grid;place-items:center;padding:24px;box-sizing:border-box}
main {max-width:420px} main:lang(ko) {word-break:keep-all} h1 {font-size:21px;margin:18px 0 8px} ol {padding-left:22px} li {margin:6px 0}
button {min-height:48px;padding:0 22px;border:0;border-radius:10px;background:#5059d5;color:#fff;font:inherit;font-weight:700} p {margin:0 0 14px}
</style></head><body><main><h1></h1><p></p><ol></ol><button type="button" onclick="location.reload()"></button></main><script>
const words = ${JSON.stringify(words).replaceAll('<', '\\u003c')};
let saved = null, theme = null;
try { saved = localStorage.getItem('asset-hub-language'); theme = localStorage.getItem('asset-hub-theme') || 'dark'; } catch {}
const known = [saved, ...navigator.languages.map(item => item.slice(0, 2).toLowerCase())].find(item => item in words) || 'en';
const say = words[known], here = ['127.0.0.1', 'localhost'].includes(location.hostname);
document.documentElement.lang = known;
document.documentElement.dataset.look = ['light', 'mint-gum', 'pastel'].includes(theme) ? 'light' : 'dark';
document.querySelector('h1').textContent = here ? say.off_title : ${running} ? say.running_title : say.title;
document.querySelector('p').textContent = here ? say.off_text : ${running} ? say.running_text : say.text;
if (!here && !${running}) for (const step of [say.step_pc, say.step_hub, say.step_tailscale]) {
  document.querySelector('ol').append(Object.assign(document.createElement('li'), {textContent: step}));
}
document.querySelector('button').textContent = say.again;
const again = async () => { try { if (!document.hidden && (await fetch('/api/build', {cache: 'no-store'})).ok) location.reload(); } catch {} };
setInterval(again, 5000);
addEventListener('online', again);
document.addEventListener('visibilitychange', again);
</script></body></html>`;
const answer = running => new Response(page(running), {status: 503, headers: {'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store'}});

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));
self.addEventListener('fetch', event => {
  if (event.request.mode !== 'navigate') return;
  const late = new Promise((_, reject) => { setTimeout(reject, wait); });
  // Tailscale itself answers 502 when the PC is on and the hub is not.
  event.respondWith(Promise.race([fetch(event.request), late]).then(
    response => [502, 504].includes(response.status) ? answer(true) : response, () => answer(false)));
});

/* A push is an empty wake-up call. What it is about, this device asks the hub itself, and shows a plain line when the
   hub does not answer in time: browsers take the permission away from an app that stays silent. */
async function news() {
  const {endpoint} = await self.registration.pushManager.getSubscription();
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(endpoint)));
  const device = Array.from(digest.subarray(0, 8), byte => byte.toString(16).padStart(2, '0')).join('');
  const response = await fetch(`/api/notifications/waiting?device=${device}`, {cache: 'no-store'});
  return response.ok ? response.json() : {};
}
self.addEventListener('push', event => event.waitUntil((async () => {
  const late = new Promise(resolve => { setTimeout(resolve, 3000, {}); });
  const {waiting, test} = await Promise.race([news().catch(() => ({})), late]);
  const languages = [new URL(self.location.href).searchParams.get('lang'), ...navigator.languages.map(item => item.slice(0, 2).toLowerCase())];
  const lang = languages.find(item => item in words) || 'en', say = words[lang];
  await self.registration.showNotification(test ? say.push_test_title : say.push_title, {
    body: test ? say.push_test_text : waiting ? say.push_waiting.replace('{p1}', waiting) : say.push_open,
    icon: '/icon-192.png', lang, tag: test ? 'test' : 'reviews', renotify: true});
})()));
self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil((async () => {
    const pages = await self.clients.matchAll({type: 'window', includeUncontrolled: true});
    const page = pages.find(item => item.frameType !== 'nested' && new URL(item.url).pathname === '/assethub/');
    if (!page) return self.clients.openWindow('/assethub/#inbox');
    page.postMessage({open: 'inbox'});
    return page.focus();
  })());
});
