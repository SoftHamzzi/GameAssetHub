import {imageInspection, imageTools} from './image-inspect.js';
import {boundedCanvas, downloadCanvasPNG} from './download.js';

const $ = id => document.getElementById(id);
const clamp = (value, min, max) => Math.max(min, Math.min(max, value));

export function makeCompare(fileURL, notify) {
  const dialog = $('compare'), view = $('compare-view');
  const selects = [$('image-a'), $('image-b')], panes = [$('pane-a'), $('pane-b')];
  const images = panes.map(pane => pane.querySelector('img'));
  const sheets = images.map(image => {
    const sheet = document.createElement('div'); sheet.className = 'inspect-sheet';
    image.before(sheet); sheet.append(image); return sheet;
  });
  const inspectors = images.map((image, i) => imageInspection(sheets[i], image, $(`compare-info-${i}`), $('compare-pixel')));
  const pins = [null, null], choices = new Map();
  let relative = 1, base = 'fit', x = 0, y = 0, pan = null, hovered = -1;
  const scales = [1, 1];
  const state = imageTools($('compare-inspect'), () => { refreshImages(); transform(); });
  function transform() {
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
    $('compare-scale').textContent = images.map((image, i) => image.naturalWidth ? `${Math.round(100 * scales[i])}%` : '…').join(' / ');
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
  $('compare-close').onclick = () => dialog.close();
  $('zoom-in').onclick = () => zoom(relative * 1.25);
  $('zoom-out').onclick = () => zoom(relative / 1.25);
  $('zoom-reset').onclick = () => reset();
  $('zoom-actual').onclick = () => reset('actual');
  $('overlay-range').oninput = event => split(event.target.value);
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
    images[i].onerror = () => { if (dialog.open) notify('비교 이미지 파일을 읽을 수 없습니다.', true); };
  }
  dialog.onclose = () => {
    if (dialog.open) return;
    for (const image of images) image.removeAttribute('src');
    for (const inspect of inspectors) inspect.clear();
    choices.clear();
  };
  return {
    pins, switchTo,
    pin(index, file, announce = true) {
      pins[index] = file;
      if (announce) notify(`${index ? 'B' : 'A'} 이미지 지정: ${file.name}`);
    },
    refresh(file) {
      for (let i = 0; i < pins.length; i++) if (pins[i]?.path === file.path) pins[i] = file;
    },
    open(files = [], selected = null) {
      if (dialog.open) return true;
      choices.clear();
      for (const file of [...pins.filter(Boolean), ...files]) choices.set(file.path, file);
      const first = pins[0] ?? selected ?? choices.values().next().value;
      let second = pins[1];
      if (!second || second.path === first?.path) second = [...choices.values()].find(file => file.path !== first?.path);
      if (!first || !second) { notify('서로 다른 이미지 두 장을 선택하거나 A/B에 각각 지정하세요.'); return false; }
      dialog.showModal(); reset(); split(50);
      const paths = [...choices.keys()];
      for (const [i, select] of selects.entries()) {
        select.replaceChildren(...paths.map(path => new Option(path, path)));
        select.value = (i ? second : first).path; select.onchange();
      }
      return true;
    },
  };
}

function clock(seconds) {
  if (!Number.isFinite(seconds)) return '0:00';
  return `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
}
function buttonsFor(media, host, notify) {
  const loop = document.createElement('input'); loop.type = 'checkbox';
  const speed = document.createElement('select'); speed.setAttribute('aria-label', '재생 속도');
  speed.append(...[.5, .75, 1, 1.25, 1.5, 2].map(rate => new Option(`${rate}×`, rate, rate === 1, rate === 1)));
  const volume = document.createElement('input'); volume.type = 'range'; volume.min = 0; volume.max = 1;
  volume.step = .01; volume.value = 1; volume.setAttribute('aria-label', '볼륨');
  const mute = document.createElement('button'); mute.type = 'button'; mute.textContent = '음소거';
  const label = document.createElement('label'); label.append(loop, ' 반복');
  host.append(label, speed, volume, mute);
  const muteToggle = () => { media.muted = !media.muted; };
  const sync = () => {
    volume.value = media.volume; mute.setAttribute('aria-pressed', String(media.muted));
    speed.value = media.playbackRate; loop.checked = media.loop;
  };
  loop.onchange = () => { media.loop = loop.checked; };
  speed.onchange = () => { media.playbackRate = Number(speed.value); };
  volume.oninput = () => { media.volume = Number(volume.value); };
  mute.onclick = muteToggle; media.onvolumechange = media.onratechange = sync; sync();
  function play() {
    media.play().catch(error => {
      if (error.name !== 'AbortError') notify(error.name === 'NotAllowedError' ? '재생 버튼을 눌러 브라우저 재생을 시작하세요.' : '이 파일을 재생할 수 없습니다.', true);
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
    label.append(pitch, ' 속도와 함께 피치 변경'); host.append(label);
  }
  const graphics = canvas.getContext('2d');
  let selected, active, request, peaks, context, drawing = 0, carry = 0, pcm, decodedRate, pointer;
  const bins = 256, maxBytes = 20 * 1024 ** 2, maxSeconds = 180;
  function metadata() {
    if (!selected) return;
    const labels = [];
    if (pcm) labels.push(`PCM WAV 헤더: ${pcm.sample_rate.toLocaleString()} Hz · ${pcm.bit_depth} bit · ${pcm.channels} 채널`);
    if (decodedRate) labels.push(`브라우저 디코드: ${decodedRate.toLocaleString()} Hz`);
    if (audio.duration > 0 && Number.isFinite(audio.duration) && selected.size) {
      labels.push(`추정 ${Math.round(selected.size * 8 / audio.duration / 1000)} kb/s (파일 크기 기준)`);
    }
    info.textContent = labels.join(' · ');
  }
  function draw() {
    if (deck.hidden || !selected) return;
    const dpr = Math.min(devicePixelRatio, 1.5);
    const width = Math.max(1, Math.round(canvas.clientWidth * dpr)), height = Math.max(1, Math.round(canvas.clientHeight * dpr));
    if (canvas.width !== width || canvas.height !== height) { canvas.width = width; canvas.height = height; }
    const fraction = audio.duration > 0 && Number.isFinite(audio.duration) ? audio.currentTime / audio.duration : 0;
    seek.value = fraction; $('audio-time').textContent = `${clock(audio.currentTime)} / ${clock(audio.duration)}`;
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
  function sync() { $('audio-play').textContent = audio.paused ? '▶' : 'Ⅱ'; draw(); }
  function unavailable(reason) { note.textContent = `파형 없음: ${reason}. 탐색 막대를 사용하세요.`; }
  async function waveform(file, signal) {
    if (file.size > maxBytes || !(audio.duration > 0 && audio.duration <= maxSeconds)) {
      unavailable('20 MiB / 3분 제한 또는 길이 미확인'); return;
    }
    note.textContent = '파형을 읽고 있습니다…';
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
      peaks = next; decodedRate = data.sampleRate; canvas.hidden = false; note.textContent = '';
      metadata(); draw();
    } catch { if (!signal.aborted) unavailable('브라우저 디코드 실패'); }
  }
  function displaySlots() {
    for (const name of ['a', 'b']) {
      const btn = $(`play-${name}`);
      btn.querySelector('span').textContent = slots[name]?.name ?? '비어 있음';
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
      selected = file; note.textContent = '오디오 정보를 읽고 있습니다…'; metadata();
      const rate = audio.playbackRate;
      audio.src = fileURL(file.path, file.version);
      audio.defaultPlaybackRate = audio.playbackRate = rate;
      if (file.ext === '.wav') fetch('/api/audio-info?' + new URLSearchParams({path: file.path}), {signal})
        .then(response => response.ok ? response.json() : null).then(result => {
          if (!signal.aborted) { pcm = result?.pcm; metadata(); }
        }).catch(() => {});
    }
    active = name; $('audio-name').textContent = file.name; $('audio-name').title = file.path;
    displaySlots(); if (autoplay) controls.play(); sync();
  }
  function switchTo(name) {
    if (!slots[name]) return false;
    select(slots[name], name, !audio.paused); return true;
  }
  function close() {
    request?.abort(); selected = active = peaks = null; canvas.hidden = true;
    deck.hidden = true; release(audio); info.textContent = ''; note.textContent = '';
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
  audio.onerror = () => { if (selected) { unavailable('파일 또는 코덱을 열 수 없음'); notify('오디오 파일을 열 수 없습니다.', true); } };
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
      notify(`데크 ${name.toUpperCase()}에 지정했습니다: ${file.name}`);
    },
  };
}

export function showVideo(surface, file, {fileURL, notify, stopAudio, bind}) {
  const panel = document.createElement('section'); panel.className = 'video-preview';
  const video = document.createElement('video'); video.preload = 'metadata'; video.playsInline = true; video.tabIndex = 0;
  video.setAttribute('aria-label', file.name);
  const transport = document.createElement('div'); transport.className = 'actions video-transport';
  const tools = document.createElement('div'); tools.className = 'actions';
  const controls = buttonsFor(video, tools, notify);
  const play = document.createElement('button'); play.textContent = '재생'; play.disabled = true;
  const capture = document.createElement('button'); capture.type = 'button'; capture.textContent = '현재 프레임 PNG';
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
            const fail = () => { stop(); reject(new Error('현재 위치의 프레임을 불러오지 못했습니다.')); };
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
    } catch (error) { if (!lifetime.signal.aborted) notify(error.message, true); }
    finally { if (canvas) canvas.width = canvas.height = 0; capturing = false; captureState(); }
  };
  captureState();
  bind(play, 'play', {play: controls.toggle});
  bind(controls.muteButton, 'mute', {mute: controls.mute});
  const seek = document.createElement('input'); seek.type = 'range'; seek.min = 0; seek.max = 1; seek.step = .01;
  seek.value = 0; seek.disabled = true; seek.setAttribute('aria-label', '비디오 재생 위치');
  const stamp = document.createElement('span'); stamp.className = 'time';
  transport.append(play, seek, stamp);
  function sync() {
    const duration = video.duration;
    if (Number.isFinite(duration) && duration > 0) seek.value = video.currentTime;
    stamp.textContent = `${clock(video.currentTime)} / ${clock(duration)}`;
    play.textContent = video.paused ? '재생' : '일시 정지';
  }
  seek.oninput = () => { video.currentTime = Number(seek.value); sync(); };
  const message = document.createElement('small'); message.setAttribute('role', 'status');
  message.textContent = '비디오 정보를 읽고 있습니다…';
  const download = document.createElement('a'); download.href = fileURL(file.path) + '?download=1';
  download.className = 'button quiet'; download.textContent = '다운로드';
  const open = document.createElement('button'); open.type = 'button'; open.textContent = '기본 앱으로 열기';
  bind(open, 'open-file', {file});
  tools.append(capture, download, open);
  panel.append(video, transport, tools, message); surface.replaceChildren(panel);
  video.onloadedmetadata = () => {
    const {videoWidth: w, videoHeight: h, duration} = video;
    message.textContent = `${w} × ${h} px · ${(w / h).toFixed(3)}:1 · ${clock(duration)} · ${file.size.toLocaleString()} bytes`;
    if (Number.isFinite(duration) && duration > 0) { seek.disabled = false; seek.max = duration; }
    play.disabled = false; sync(); captureState();
  };
  video.onseeking = video.onseeked = captureState;
  video.onerror = () => {
    play.disabled = seek.disabled = true; captureState();
    const mime = {'.mp4': 'video/mp4', '.webm': 'video/webm', '.mov': 'video/quicktime'}[file.ext];
    message.textContent = video.error?.code === 2 ? '전송 중 오류. 다운로드 또는 기본 앱에서 확인하세요.' :
      `${video.error?.code === 3 ? '디코드 실패' : video.canPlayType(mime) ? '파일 또는 코덱 미지원' : '브라우저에서 이 형식을 지원하지 않음'}. 다운로드 또는 기본 앱에서 확인하세요.`;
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
