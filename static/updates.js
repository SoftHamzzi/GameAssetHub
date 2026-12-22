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
    $('hub-version').textContent = `v${next.version}`;
    $('hub-update-state').textContent = next.error ?? '';
    $('hub-update-state').hidden = !next.error;
    auto.checked = next.auto;
    auto.disabled = !next.eligible || setting || next.installing;
    button.hidden = !next.update;
    if (next.update) button.textContent = `업데이트 ${next.update.tag}`;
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
    $('hub-update-title').textContent = release ? `${release.tag} 업데이트` : '업데이트';
    $('hub-update-changes').textContent = release?.notes || '릴리스에 변경 내용이 적혀 있지 않습니다.';
    $('hub-update-install').disabled = !release || !status.eligible || Boolean(status.prepare) || status.installing;
    feedback.textContent = status?.error || (status?.prepare && !status.installing ? '열려 있는 탭에서 저장을 마치면 업데이트합니다.' : '');
  }

  button.onclick = () => { paintNotes(); notes.showModal(); };
  $('hub-update-close').onclick = () => notes.close();
  $('hub-update-install').onclick = async () => {
    const install = $('hub-update-install');
    install.disabled = true;
    try {
      render(await api('/api/update/install', jsonPost({})));
      notes.close();
      if (dirty()) notify('저장하지 않은 편집이 있습니다. 저장을 마치면 업데이트합니다.');
      poll();
    } catch (error) {
      feedback.textContent = error.message;
      install.disabled = false;
    }
  };
  auto.onchange = async () => {
    setting = true;
    auto.disabled = true;
    try { render(await api('/api/update/auto', jsonPost({auto: auto.checked}))); }
    catch (error) { notify(error.message, true); }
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
    if (installed) { sessionStorage.removeItem('assethub-updated'); notify(`v${installed} 업데이트 완료`); }
  } catch { /* Optional notification. */ }
  setInterval(poll, 2500);
  poll();
}
