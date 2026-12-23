import {t as $t, text as $text, prop as $prop, message, errorText} from './i18n.js';
const $ = id => document.getElementById(id);

export function makeUpdates({api, jsonPost, dirty, notify}) {
  const button = $('hub-update'), auto = $('hub-update-auto'), notes = $('hub-update-notes');
  const progress = $('hub-update-progress'), feedback = $('hub-update-feedback');
  const tab = Array.from(crypto.getRandomValues(new Uint8Array(18)), byte => byte.toString(16).padStart(2, '0')).join('');
  let version, status, running = false, paused = false, ack = null, recheck = false, setting = false;

  function freeze(active) {
    if (active && !progress.open) progress.showModal();
    if (!active && progress.open) progress.close();
  }

  function render(next) {
    status = next;
    version ??= next.version;
    if (next.version !== version && !dirty()) {
      try { sessionStorage.setItem('assethub-updated', next.version); } catch { /* Optional notification. */ }
      location.reload();
      return;
    }
    $text($('hub-version'), `v${next.version}`);
    // One line that is always there, so an error moves nothing. The rest of a long one is in the tooltip.
    $text($('hub-update-state'), message(next.error)); $prop($('hub-update-state'), 'title', message(next.error));
    auto.checked = next.auto;
    auto.disabled = !next.eligible || setting || next.installing;
    button.hidden = !next.update;
    if (next.update) $text(button, $t('update', {p1: next.update.tag}));
    if (notes.open) paintNotes();
    if (next.prepare && !dirty()) {
      freeze(true);
      if (ack !== next.prepare) {
        ack = next.prepare;
        recheck = true;
      }
    } else if (!next.installing) {
      ack = null;
      freeze(false);
    }
  }

  async function poll() {
    if (paused) return;
    if (running) { recheck = true; return; }
    running = true;
    try {
      // A fresh page must register before it can acknowledge a request to restart.
      if (!status?.managed) {
        render(await api('/api/update'));
      }
      if (status.managed) {
        const busy = dirty();
        const response = await fetch('/api/update/heartbeat', jsonPost({tab, dirty: busy, ack: busy ? null : ack}));
        if (response.ok) render(await response.json());
        else if (response.status === 404) render(await api('/api/update'));
      }
    } catch { /* Restart and temporary loss of connection are handled by the next poll. */ }
    finally {
      running = false;
      if (recheck) { recheck = false; queueMicrotask(poll); }
    }
  }

  function paintNotes() {
    const release = status?.update;
    $text($('hub-update-title'), release ? $t('update_to', {p1: release.tag}) : $t('update_2'));
    $text($('hub-update-changes'), release?.notes || $t('no_changes_were_listed_for_this_release'));
    $('hub-update-install').disabled = !release || !status.eligible || Boolean(status.prepare) || status.installing;
    $text(feedback, message(status?.error) || (status?.prepare && !status.installing ? $t('the_update_will_start_after_you_finish') : ''));
  }

  button.onclick = () => { paintNotes(); notes.showModal(); };
  $('hub-update-close').onclick = () => notes.close();
  $('hub-update-install').onclick = async () => {
    const install = $('hub-update-install');
    install.disabled = true;
    try {
      render(await api('/api/update/install', jsonPost({})));
      notes.close();
      if (dirty()) notify($t('you_have_unsaved_edits_the_update_will'));
      poll();
    } catch (error) {
      $text(feedback, errorText(error));
      install.disabled = false;
    }
  };
  auto.onchange = async () => {
    setting = true;
    auto.disabled = true;
    try { render(await api('/api/update/auto', jsonPost({auto: auto.checked}))); }
    catch (error) { notify(errorText(error), true); }
    finally { setting = false; if (status) render(status); }
  };
  progress.addEventListener('cancel', event => event.preventDefault());
  window.addEventListener('pagehide', () => {
    paused = true;
    if (status?.managed) fetch('/api/update/heartbeat', {...jsonPost({tab, dirty: false, close: true}), keepalive: true}).catch(() => {});
  });
  window.addEventListener('pageshow', () => { paused = false; poll(); });
  document.addEventListener('visibilitychange', poll);
  document.addEventListener('input', () => queueMicrotask(poll));
  document.addEventListener('click', () => queueMicrotask(() => { if (dirty()) poll(); }));
  try {
    const installed = sessionStorage.getItem('assethub-updated');
    if (installed) { sessionStorage.removeItem('assethub-updated'); notify($t('updated_to_v', {p1: installed})); }
  } catch { /* Optional notification. */ }
  setInterval(poll, 2500);
  poll();
}
