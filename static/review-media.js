import {t as $t, text as $text, prop as $prop, attr as $attr, option as $option, live as $live,
  MessageError as $MessageError, errorText, labelNode, joined, number, numberFormat} from './i18n.js';
import {imageInspection, imageTools} from './image-inspect.js';
import {boundedCanvas, downloadCanvasPNG} from './download.js';
import {setIconButton} from './actions-menu.js';

const $ = id => document.getElementById(id);
const clamp = (value, min, max) => Math.max(min, Math.min(max, value));

export function makeCompare(fileURL, notify, el, button) {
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
      if (!held) hold(file);
      else if (held.path !== file.path) open(held, file, candidates());
    }), 'compare', $t('compare'));
    const name = el('span', 'image-compare-name');
    name.setAttribute('aria-live', 'polite');
    const clear = setIconButton(button('', () => { hold(null); action.focus(); }, 'quiet'), 'close', $t('clear_comparison_reference_a'));
    element.append(action, name, clear);
    function sync() {
      const file = current();
      action.disabled = !file;
      action.setAttribute('aria-disabled', String(!file || held?.path === file.path));
      $prop(action, 'title', !held ? $t('compare_set_current_image_as_reference_a') :
        held.path === file?.path ? $t('compare_open_another_image_then_press_compare') : $t('compare_reference_a_and_current_image'));
      element.toggleAttribute('data-held', Boolean(held));
      name.hidden = clear.hidden = !held;
      $text(name, held ? `A · ${held.name}` : '');
      $prop(name, 'title', held?.name ?? '');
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
      inspectors[i].clear(); sheets[i].hidden = true;
      const file = choices.get(select.value);
      images[i].src = fileURL(file.path, file.version);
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
  function open(a, b, candidates) {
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
    control, hold, open, switchTo,
    refresh(file) { if (held?.path === file.path) hold(file); },
  };
}

function clock(seconds) {
  if (!Number.isFinite(seconds)) return '0:00';
  return `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
}
function syncPlayButton(control, paused) {
  const label = paused ? $t('play') : $t('pause');
  if (control.getAttribute('aria-label') !== label) setIconButton(control, paused ? 'play' : 'pause', label, `${label} (Space)`);
}
function buttonsFor(media, host, notify) {
  const loop = setIconButton(document.createElement('button'), 'repeat', $t('loop_playback')); loop.type = 'button';
  const speed = document.createElement('select'); $attr(speed, 'aria-label', $t('playback_speed'));
  speed.append(...[.5, .75, 1, 1.25, 1.5, 2].map(rate => new Option(`${rate}×`, rate, rate === 1, rate === 1)));
  const volume = document.createElement('input'); volume.type = 'range'; volume.min = 0; volume.max = 1;
  volume.step = .01; volume.value = 1; $attr(volume, 'aria-label', $t('volume'));
  const mute = document.createElement('button'); mute.type = 'button';
  host.append(loop, speed, volume, mute);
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
  return {play, toggle() { if (media.paused) play(); else media.pause(); }, mute: muteToggle, muteButton: mute};
}

function release(media) { media.pause(); media.removeAttribute('src'); media.load(); }

export function makeAudioDeck(fileURL, notify) {
  const deck = $('audio-deck'), audio = $('audio'), canvas = $('wave'), seek = $('seek');
  const info = $('audio-info'), note = $('wave-note'), slots = {a: null, b: null};
  const host = $('audio-controls');
  const controls = buttonsFor(audio, host, notify);
  if ('preservesPitch' in audio) {
    const label = document.createElement('label'), pitch = document.createElement('input'); pitch.type = 'checkbox';
    pitch.checked = !audio.preservesPitch;
    pitch.onchange = () => { audio.preservesPitch = !pitch.checked; };
    label.append(pitch, labelNode($t('change_pitch_with_speed'))); host.append(label);
  }
  const graphics = canvas.getContext('2d');
  let selected, active, request, peaks, context, drawing = 0, carry = 0, pcm, decodedRate, pointer;
  const bins = 256, maxBytes = 20 * 1024 ** 2, maxSeconds = 180;
  function metadata() {
    if (!selected) return;
    const labels = [];
    if (pcm) labels.push($t('pcm_wav_header_hz_bit_channels', {p1: pcm.sample_rate, p2: pcm.bit_depth, p3: pcm.channels}));
    if (decodedRate) labels.push($t('browser_decode_hz', {p1: decodedRate}));
    if (audio.duration > 0 && Number.isFinite(audio.duration) && selected.size) {
      labels.push($t('estimated_kb_s_by_file_size', {p1: Math.round(selected.size * 8 / audio.duration / 1000)}));
    }
    $text(info, joined(labels, ' · '));
  }
  function draw() {
    if (deck.hidden || !selected) return;
    const dpr = Math.min(devicePixelRatio, 1.5);
    const width = Math.max(1, Math.round(canvas.clientWidth * dpr)), height = Math.max(1, Math.round(canvas.clientHeight * dpr));
    if (canvas.width !== width || canvas.height !== height) { canvas.width = width; canvas.height = height; }
    const fraction = audio.duration > 0 && Number.isFinite(audio.duration) ? audio.currentTime / audio.duration : 0;
    seek.value = fraction; $text($('audio-time'), `${clock(audio.currentTime)} / ${clock(audio.duration)}`);
    if (!graphics || !peaks) return;
    graphics.clearRect(0, 0, width, height);
    const col = width / bins;
    for (let i = 0; i < bins; i++) {
      graphics.fillStyle = i / bins < fraction ? '#b6b8ff' : '#586489';
      const amplitude = Math.max(1, peaks[i] * height * .9);
      graphics.fillRect(i * col, (height - amplitude) / 2, Math.max(.8, col * .78), amplitude);
    }
    graphics.fillStyle = '#c8ccff'; graphics.fillRect(Math.min(width - 1, fraction * width), 0, 1, height);
  }
  function sync() { syncPlayButton($('audio-play'), audio.paused); draw(); }
  function unavailable(reason) { $text(note, $t('no_waveform_use_the_seek_bar', {p1: reason})); }
  async function waveform(file, signal) {
    if (file.size > maxBytes || !(audio.duration > 0 && audio.duration <= maxSeconds)) {
      unavailable($t('20_mib_3_min_limit_or_unknown')); return;
    }
    $text(note, $t('loading_waveform'));
    try {
      context ??= new OfflineAudioContext(1, 1, 24000);
      const response = await fetch(fileURL(file.path, file.version), {signal});
      if (!response.ok || Number(response.headers.get('Content-Length')) > maxBytes) throw new Error();
      const bytes = await response.arrayBuffer();
      if (signal.aborted) return;
      if (bytes.byteLength > maxBytes) throw new Error();
      const data = await context.decodeAudioData(bytes);
      if (signal.aborted) return;
      const next = new Float32Array(bins);
      for (let channel = 0; channel < data.numberOfChannels; channel++) {
        const samples = data.getChannelData(channel);
        for (let i = 0; i < bins; i++) {
          const start = Math.floor(i * samples.length / bins), end = Math.floor((i + 1) * samples.length / bins);
          const stride = Math.max(1, Math.floor((end - start) / 256));
          for (let j = start; j < end; j += stride) next[i] = Math.max(next[i], Math.abs(samples[j]));
        }
      }
      peaks = next; decodedRate = data.sampleRate; canvas.hidden = false; $text(note, '');
      metadata(); draw();
    } catch { if (!signal.aborted) unavailable($t('browser_decoding_failed')); }
  }
  function displaySlots() {
    for (const name of ['a', 'b']) {
      const btn = $(`play-${name}`);
      $text(btn.querySelector('span'), slots[name]?.name ?? $t('empty'));
      btn.setAttribute('aria-pressed', String(active === name)); btn.disabled = !slots[name];
    }
  }
  function select(file, name = null, autoplay = false) {
    deck.hidden = false;
    if (file.path !== selected?.path || file.version !== selected?.version) {
      carry = name && $('handoff').checked ? audio.currentTime : 0;
      request?.abort(); request = new AbortController();
      const {signal} = request;
      peaks = pcm = decodedRate = null; canvas.hidden = true; seek.disabled = true;
      selected = file; $text(note, $t('loading_audio_information')); metadata();
      const rate = audio.playbackRate;
      audio.src = fileURL(file.path, file.version);
      audio.defaultPlaybackRate = audio.playbackRate = rate;
      if (file.ext === '.wav') fetch('/api/audio-info?' + new URLSearchParams({path: file.path}), {signal})
        .then(response => response.ok ? response.json() : null).then(result => {
          if (!signal.aborted) { pcm = result?.pcm; metadata(); }
        }).catch(() => {});
    }
    active = name; $text($('audio-name'), file.name); $prop($('audio-name'), 'title', file.path);
    displaySlots(); if (autoplay) controls.play(); sync();
  }
  function switchTo(name) {
    if (!slots[name]) return false;
    select(slots[name], name, !audio.paused); return true;
  }
  function close() {
    request?.abort(); selected = active = peaks = null; canvas.hidden = true;
    deck.hidden = true; release(audio); $text(info, ''); $text(note, '');
    if (drawing) cancelAnimationFrame(drawing); drawing = 0;
  }
  audio.onloadedmetadata = () => {
    if (!selected) return;
    seek.disabled = !(audio.duration > 0 && Number.isFinite(audio.duration));
    if (carry && !seek.disabled) audio.currentTime = Math.min(carry, Math.max(0, audio.duration - .01));
    carry = 0; metadata(); sync(); waveform(selected, request.signal);
  };
  audio.onplay = audio.onpause = audio.onended = audio.onseeked = sync;
  audio.ontimeupdate = () => { if (!drawing) drawing = requestAnimationFrame(() => { drawing = 0; draw(); }); };
  audio.onerror = () => { if (selected) { unavailable($t('cannot_open_file_or_codec')); notify($t('could_not_open_the_audio_file'), true); } };
  seek.oninput = () => { if (!seek.disabled) audio.currentTime = Number(seek.value) * audio.duration; draw(); };
  function seekCanvas(event) {
    if (seek.disabled) return;
    const bounds = canvas.getBoundingClientRect();
    audio.currentTime = clamp((event.clientX - bounds.left) / bounds.width, 0, 1) * audio.duration; draw();
  }
  canvas.onpointerdown = event => {
    if (event.button !== 0) return;
    pointer = event.pointerId; canvas.setPointerCapture(pointer); seekCanvas(event);
  };
  canvas.onpointermove = event => { if (event.pointerId === pointer) seekCanvas(event); };
  canvas.onlostpointercapture = () => { pointer = null; };
  $('deck-hide').onclick = close;
  new ResizeObserver(draw).observe(canvas.parentNode);
  displaySlots();
  return {select, switchTo, close, element: deck, toggle() { if (selected) controls.toggle(); },
    mute: controls.mute, muteButton: controls.muteButton,
    canSwitch: name => Boolean(slots[name]), isOpen: () => !deck.hidden,
    assign(name, file) {
      slots[name] = file;
      if (!selected || name === active) select(file, name);
      else { displaySlots(); draw(); }
      notify($t('assigned_to_deck', {p1: name.toUpperCase(), p2: file.name}));
    },
  };
}

export function showVideo(surface, file, {fileURL, notify, stopAudio, bind}) {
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
  video.onplay = () => { stopAudio(); sync(); };
  video.ontimeupdate = video.onpause = video.onended = sync;
  video.src = fileURL(file.path, file.version);
  return {element: panel, toggle() { if (!play.disabled) controls.toggle(); }, mute: controls.mute, pause: () => video.pause(),
    close() { lifetime.abort(); video.onerror = null; release(video); }};
}
