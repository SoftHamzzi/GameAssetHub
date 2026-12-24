import {t as $t, text as $text, prop as $prop, attr as $attr, option as $option, live as $live,
  MessageError as $MessageError, errorText, number, numberFormat} from './i18n.js';
import {imageInspection, imageTools} from './image-inspect.js';
import {paintPictureNotes} from './review-round.js';
import {boundedCanvas, downloadCanvasPNG} from './download.js';
import {setIconButton} from './actions-menu.js';
import {fingers, newChoice, newName, showEnd} from './touch.js';

const $ = id => document.getElementById(id);
const clamp = (value, min, max) => Math.max(min, Math.min(max, value));

const hints = {
  image: [$t('compare_set_current_image_as_reference_a'), $t('compare_open_another_image_then_press_compare'), $t('compare_reference_a_and_current_image')],
  audio: [$t('compare_set_current_sound_as_reference_a'), $t('compare_open_another_sound_then_press_compare'), $t('compare_reference_a_and_current_sound')],
};

// One reference A for the whole hub. Images open here, sounds in the comparison given as `sounds`.
export function makeCompare(fileURL, notify, el, button, sounds) {
  const dialog = $('compare'), view = $('compare-view');
  const selects = [$('image-a'), $('image-b')], panes = [$('pane-a'), $('pane-b')];
  const images = panes.map(pane => pane.querySelector('img'));
  const sheets = images.map(image => {
    const sheet = document.createElement('div'); sheet.className = 'inspect-sheet';
    image.before(sheet); sheet.append(image); return sheet;
  });
  const inspectors = images.map((image, i) => imageInspection(sheets[i], image, {info: $(`compare-info-${i}`), pixel: $('compare-pixel')}));
  const choices = new Map(), controls = [];
  let held = null;
  function hold(file) {
    held = file;
    for (const sync of controls) sync();
  }
  function control(current, candidates) {
    const element = el('div', 'image-compare-control');
    const action = setIconButton(button('', () => {
      const file = current();
      if (!file) return;
      if (held?.kind !== file.kind) hold(file);
      else if (held.path !== file.path) open(held, file, candidates());
    }), 'compare', $t('compare'));
    const name = el('span', 'image-compare-name');
    name.setAttribute('aria-live', 'polite');
    const clear = setIconButton(button('', () => { hold(null); action.focus(); }, 'quiet'), 'close', $t('clear_comparison_reference_a'));
    element.append(action, name, clear);
    function sync() {
      const file = current(), [set, wait, both] = hints[file?.kind] ?? hints.image;
      // A held image says nothing about a sound: the other kind starts over.
      const reference = file && held?.kind !== file.kind ? null : held;
      action.disabled = !file;
      action.setAttribute('aria-disabled', String(!file || reference?.path === file.path));
      $prop(action, 'title', !reference ? set : reference.path === file?.path ? wait : both);
      element.toggleAttribute('data-held', Boolean(reference));
      name.hidden = clear.hidden = !reference;
      newName(name, reference ? `A · ${reference.name}` : '');
      $prop(name, 'title', reference?.name ?? '');
    }
    controls.push(sync);
    sync();
    return {element, sync};
  }
  let relative = 1, base = 'fit', x = 0, y = 0, pan = null, hovered = -1;
  const scales = [1, 1];
  const state = imageTools($('compare-inspect'), () => { refreshImages(); transform(); });
  const fitButton = setIconButton($('zoom-reset'), 'fit', $t('fit_to_view_2'));
  const actualButton = $('zoom-actual');
  function transform() {
    fitButton.setAttribute('aria-pressed', String(base === 'fit' && relative === 1 && x === 0 && y === 0));
    actualButton.setAttribute('aria-pressed', String(base === 'actual' && relative === 1));
    for (const [i, image] of images.entries()) {
      if (!image.naturalWidth) continue;
      const factor = state.tiles ? 3 : 1;
      const fit = Math.min(panes[i].clientWidth / image.naturalWidth, panes[i].clientHeight / image.naturalHeight) / factor;
      const scale = scales[i] = (base === 'actual' ? 1 : fit) * relative;
      const style = sheets[i].style;
      style.width = `${image.naturalWidth}px`; style.height = `${image.naturalHeight}px`;
      style.transform = `translate(-50%, -50%) translate(${x}px, ${y}px) scale(${scale})`;
      inspectors[i].zoom(scale, state.tiles);
    }
    $text($('compare-scale'), images.map((image, i) => image.naturalWidth ? `${Math.round(100 * scales[i])}%` : '…').join(' / '));
  }
  new ResizeObserver(transform).observe(view);
  function refreshImages() {
    for (const [i, inspect] of inspectors.entries()) inspect.update(state, choices.get(selects[i].value));
  }
  function paneAt(event) {
    if (view.dataset.mode !== 'overlay') return panes[1].contains(event.target) ? 1 : 0;
    const rect = view.getBoundingClientRect();
    return event.clientX - rect.left >= rect.width * Number($('overlay-range').value) / 100 ? 1 : 0;
  }
  function zoom(value, point) {
    const next = clamp(value, .25, 24), ratio = next / relative;
    const rect = point ? panes[paneAt(point)].getBoundingClientRect() : null;
    const px = rect ? point.clientX - rect.left - rect.width / 2 : 0, py = rect ? point.clientY - rect.top - rect.height / 2 : 0;
    x = px + (x - px) * ratio; y = py + (y - py) * ratio; relative = next; transform();
  }
  function reset(mode = 'fit') { base = mode; relative = 1; x = y = 0; transform(); }
  function split(value) {
    $('overlay-range').value = value;
    view.style.setProperty('--split', `${Number($('overlay-range').value)}%`);
  }
  function switchTo(index) {
    if (!dialog.open) return false;
    view.dataset.deck = index ? 'b' : 'a';
    if (view.dataset.mode === 'overlay') split(index ? 0 : 100);
    view.focus(); return true;
  }
  setIconButton($('compare-close'), 'close', $t('close_comparison')).onclick = () => dialog.close();
  setIconButton($('compare-swap'), 'swap', $t('swap_a_and_b')).onclick = () => {
    const [a, b] = selects;
    [a.value, b.value] = [b.value, a.value];
    a.onchange(); b.onchange();
  };
  setIconButton($('zoom-in'), 'zoomIn', $t('zoom_in')).onclick = () => zoom(relative * 1.25);
  setIconButton($('zoom-out'), 'zoomOut', $t('zoom_out')).onclick = () => zoom(relative / 1.25);
  fitButton.onclick = () => reset();
  actualButton.onclick = () => reset('actual');
  $('overlay-range').oninput = event => split(event.target.value);
  setIconButton($('compare-mode').querySelector('[data-mode=side]'), 'split', $t('compare_side_by_side'));
  setIconButton($('compare-mode').querySelector('[data-mode=overlay]'), 'slider', $t('compare_with_slider'));
  $('compare-mode').onclick = event => {
    const mode = event.target.closest('[data-mode]')?.dataset.mode;
    if (!mode) return;
    view.dataset.mode = mode; delete view.dataset.deck;
    $('overlay-control').hidden = mode !== 'overlay';
    for (const btn of $('compare-mode').children) btn.setAttribute('aria-pressed', btn.dataset.mode === mode);
    transform();
  };
  view.addEventListener('wheel', event => {
    event.preventDefault(); zoom(relative * Math.exp(-event.deltaY * (event.deltaMode ? .035 : .0017)), event);
  }, {passive: false});
  fingers(view, {start() { pan = null; }, zoom(factor, px, py, dx, dy) {
    const {left, top} = view.getBoundingClientRect(), point = {clientX: left + px, clientY: top + py};
    x += dx; y += dy; zoom(relative * factor, {...point, target: document.elementFromPoint(point.clientX, point.clientY)});
  }});
  view.onpointerdown = event => {
    if (event.button !== 0) return;
    const bounds = view.getBoundingClientRect();
    const nearSplit = view.dataset.mode === 'overlay' && Math.abs(event.clientX - bounds.left -
      bounds.width * Number($('overlay-range').value) / 100) < 23;
    pan = {id: event.pointerId, split: nearSplit, x: event.clientX - x, y: event.clientY - y};
    view.setPointerCapture(event.pointerId);
  };
  view.onpointermove = event => {
    if (pan?.id === event.pointerId) {
      if (pan.split) {
        const bounds = view.getBoundingClientRect(); split(100 * (event.clientX - bounds.left) / bounds.width);
      } else { x = event.clientX - pan.x; y = event.clientY - pan.y; transform(); }
    } else {
      const i = paneAt(event);
      if (hovered !== i && hovered !== -1) inspectors[hovered].leave();
      hovered = i; inspectors[i].hover(event, scales[i], state.tiles);
    }
  };
  view.onlostpointercapture = () => { pan = null; };
  view.onpointerleave = () => { if (hovered !== -1) inspectors[hovered].leave(); hovered = -1; };
  for (const [i, select] of selects.entries()) {
    select.onchange = () => {
      inspectors[i].clear(); sheets[i].hidden = true; showEnd(newChoice(select));
      const file = choices.get(select.value);
      images[i].src = fileURL(file.path, file.version);
      paintPictureNotes($(`compare-note-${i}`), file.path);
    };
    images[i].onload = () => {
      if (!dialog.open) return;
      sheets[i].hidden = false; inspectors[i].update(state, choices.get(select.value)); transform();
    };
    images[i].onerror = () => { if (dialog.open) notify($t('could_not_load_the_comparison_image'), true); };
  }
  dialog.onclose = () => {
    if (dialog.open) return;
    for (const image of images) image.removeAttribute('src');
    for (const inspect of inspectors) inspect.clear();
    choices.clear();
    hold(null);
  };
  sounds.dialog.addEventListener('close', () => hold(null));
  function open(a, b, candidates) {
    if (a.kind === 'audio') { sounds.open(a, b, candidates); return; }
    choices.clear();
    for (const file of candidates) if (file.kind === 'image') choices.set(file.path, file);
    choices.set(a.path, a); choices.set(b.path, b);
    dialog.showModal(); reset(); split(50); delete view.dataset.deck;
    const paths = [...choices.keys()];
    for (const [i, select] of selects.entries()) {
      select.replaceChildren(...paths.map(path => $option(path, path)));
      select.value = (i ? b : a).path; select.onchange();
    }
  }
  return {
    control, hold, open, switchTo, sounds,
    refresh(file) { if (held?.path === file.path) hold(file); },
  };
}

function clock(seconds) {
  if (!Number.isFinite(seconds)) return '0:00';
  return `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
}
export function syncPlayButton(control, paused) {
  const label = paused ? $t('play') : $t('pause');
  if (control.getAttribute('aria-label') !== label) setIconButton(control, paused ? 'play' : 'pause', label, `${label} (Space)`);
}
export function buttonsFor(media, host, notify) {
  const loop = setIconButton(document.createElement('button'), 'repeat', $t('loop_playback')); loop.type = 'button';
  const speed = document.createElement('select'); $attr(speed, 'aria-label', $t('playback_speed'));
  speed.append(...[.5, .75, 1, 1.25, 1.5, 2].map(rate => new Option(`${rate}×`, rate, rate === 1, rate === 1)));
  const volume = document.createElement('input'); volume.type = 'range'; volume.min = 0; volume.max = 1;
  volume.step = .01; volume.value = 1; $attr(volume, 'aria-label', $t('volume'));
  const mute = document.createElement('button'); mute.type = 'button';
  host.append(loop, speed, mute, volume);
  const muteToggle = () => { media.muted = !media.muted; };
  const sync = () => {
    const muted = String(media.muted);
    if (mute.getAttribute('aria-pressed') !== muted) {
      setIconButton(mute, media.muted ? 'mute' : 'volume', $t('mute'), $t('mute_m'));
      mute.setAttribute('aria-pressed', muted);
    }
    volume.value = media.volume; speed.value = media.playbackRate;
    loop.setAttribute('aria-pressed', String(media.loop));
  };
  loop.onclick = () => { media.loop = !media.loop; sync(); };
  speed.onchange = () => { media.playbackRate = Number(speed.value); };
  volume.oninput = () => { media.volume = Number(volume.value); };
  mute.onclick = muteToggle; media.onvolumechange = media.onratechange = sync; sync();
  function play() {
    media.play().catch(error => {
      if (error.name !== 'AbortError') notify(error.name === 'NotAllowedError' ? $t('press_play_to_start_playback_in_the') : $t('this_file_cannot_be_played'), true);
    });
  }
  return {play, toggle() { if (media.paused) play(); else media.pause(); }, mute: muteToggle, muteButton: mute, loop, speed};
}

function release(media) { media.pause(); media.removeAttribute('src'); media.load(); }

export function showVideo(surface, file, {fileURL, notify, stopAudio, bind, onplaying}) {
  const panel = document.createElement('section'); panel.className = 'video-preview';
  const video = document.createElement('video'); video.preload = 'metadata'; video.playsInline = true; video.tabIndex = 0;
  $attr(video, 'aria-label', file.name);
  const transport = document.createElement('div'); transport.className = 'actions video-transport';
  const tools = document.createElement('div'); tools.className = 'actions';
  const controls = buttonsFor(video, tools, notify);
  const play = document.createElement('button'); syncPlayButton(play, true); play.disabled = true;
  const capture = setIconButton(document.createElement('button'), 'camera', $t('download_current_frame_as_png')); capture.type = 'button';
  let capturing = false;
  const lifetime = new AbortController();
  function captureState() { capture.disabled = capturing || video.seeking || !video.videoWidth || Boolean(video.error); }
  capture.onclick = async () => {
    capturing = true; captureState();
    let canvas;
    try {
      if (video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA) {
        const preload = video.preload;
        try {
          await new Promise((resolve, reject) => {
            const waiting = new AbortController(), {signal} = waiting;
            const stop = () => { clearTimeout(timer); waiting.abort(); };
            const fail = () => { stop(); reject(new $MessageError($t('could_not_load_the_frame_at_the'))); };
            const ready = () => {
              if (video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA && !video.seeking) { stop(); resolve(); }
            };
            const timer = setTimeout(fail, 5000);
            for (const event of ['loadeddata', 'seeked', 'canplay']) video.addEventListener(event, ready, {signal});
            video.addEventListener('error', fail, {signal});
            lifetime.signal.addEventListener('abort', fail, {signal});
            video.preload = 'auto';
            video.currentTime = video.currentTime;
          });
        } finally { video.preload = preload; }
      }
      if (lifetime.signal.aborted) return;
      const time = Math.floor(video.currentTime * 1000);
      canvas = boundedCanvas(video.videoWidth, video.videoHeight);
      canvas.getContext('2d').drawImage(video, 0, 0);
      await downloadCanvasPNG(canvas, `${file.name.replace(/\.[^.]+$/, '')}_${time}ms.png`);
    } catch (error) { if (!lifetime.signal.aborted) notify(errorText(error), true); }
    finally { if (canvas) canvas.width = canvas.height = 0; capturing = false; captureState(); }
  };
  captureState();
  bind(play, 'play', {play: controls.toggle});
  bind(controls.muteButton, 'mute', {mute: controls.mute});
  const seek = document.createElement('input'); seek.type = 'range'; seek.min = 0; seek.max = 1; seek.step = .01;
  seek.value = 0; seek.disabled = true; $attr(seek, 'aria-label', $t('video_playback_position'));
  const stamp = document.createElement('span'); stamp.className = 'time';
  transport.append(play, seek, stamp);
  function sync() {
    const duration = video.duration;
    if (Number.isFinite(duration) && duration > 0) seek.value = video.currentTime;
    $text(stamp, `${clock(video.currentTime)} / ${clock(duration)}`);
    syncPlayButton(play, video.paused);
  }
  seek.oninput = () => { video.currentTime = Number(seek.value); sync(); };
  const message = document.createElement('small'); message.setAttribute('role', 'status');
  $text(message, $t('loading_video_information'));
  const open = setIconButton(document.createElement('button'), 'external', $t('open_in_default_app'));
  bind(open, 'open-file', {file});
  tools.append(capture, open);
  panel.append(video, transport, tools, message); surface.replaceChildren(panel);
  video.onloadedmetadata = () => {
    const {videoWidth: w, videoHeight: h, duration} = video;
    const ratio = numberFormat({minimumFractionDigits: 3, maximumFractionDigits: 3}).format(w / h);
    $text(message, $live(() => `${number(w)} × ${number(h)} px · ${ratio}:1 · ${clock(duration)} · ${$t('bytes', {p1: file.size})}`));
    if (Number.isFinite(duration) && duration > 0) { seek.disabled = false; seek.max = duration; }
    play.disabled = false; sync(); captureState();
  };
  video.onseeking = video.onseeked = captureState;
  video.onerror = () => {
    play.disabled = seek.disabled = true; captureState();
    const mime = {'.mp4': 'video/mp4', '.webm': 'video/webm', '.mov': 'video/quicktime'}[file.ext];
    $text(message, video.error?.code === 2 ? $t('transfer_error_check_the_file_in_the') :
      $t('check_the_file_in_the_default_app', {p1: video.error?.code === 3 ? $t('decoding_failed') : video.canPlayType(mime) ? $t('unsupported_file_or_codec') : $t('browser_does_not_support_this_format')}));
  };
  video.onkeydown = event => {
    if (event.isComposing || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || !Number.isFinite(video.duration)) return;
    const delta = event.key === 'ArrowLeft' ? -1 : event.key === 'ArrowRight' ? 1 : 0;
    if (delta && window.getSelection()?.isCollapsed !== false) {
      event.preventDefault(); video.currentTime = clamp(video.currentTime + delta, 0, video.duration);
    }
  };
  video.onplay = () => { stopAudio(); sync(); onplaying(true); };
  video.onpause = video.onended = () => { sync(); onplaying(false); };
  video.ontimeupdate = sync;
  video.src = fileURL(file.path, file.version);
  return {element: panel, toggle() { if (!play.disabled) controls.toggle(); }, mute: controls.mute, pause: () => video.pause(),
    play() { video.currentTime = 0; controls.play(); },
    close() { lifetime.abort(); video.onerror = video.onpause = null; release(video); }};
}
