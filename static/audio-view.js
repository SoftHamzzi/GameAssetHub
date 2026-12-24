import {t as $t, text as $text, prop as $prop, attr as $attr, option as $option, joined, number, numberFormat} from './i18n.js';
import {hubIcon, setIconButton} from './actions-menu.js';
import {binSize, openSound, readSound, sampleRate, SoundPlayer} from './audio-player.js';
import {buttonsFor, syncPlayButton} from './review-media.js';
import {paintPictureNotes} from './review-round.js';
import {fingers, newChoice, newName, showEnd} from './touch.js';

const $ = id => document.getElementById(id);
const clamp = (value, min, max) => Math.max(min, Math.min(max, value));
const rulerHeight = 20, tenth = numberFormat({minimumFractionDigits: 1, maximumFractionDigits: 1});
const decibels = gain => 20 * Math.log10(gain);

function stamp(seconds, digits = 2) {
  if (!Number.isFinite(seconds)) return '–:––';
  const unit = 10 ** digits, total = Math.floor(seconds * unit + 1e-6), minutes = Math.floor(total / unit / 60);
  return `${minutes}:${(total / unit - minutes * 60).toFixed(digits).padStart(digits ? digits + 3 : 2, '0')}`;
}
function layout(channels) {
  return channels === 1 ? $t('sound_mono') : channels === 2 ? $t('sound_stereo') : $t('sound_channels', {p1: channels});
}
function facts(track) {
  const {format, wave, file, duration} = track, items = [];
  if (format) items.push(`${number(format.rate)} Hz`);
  if (format?.bits) items.push(`${format.bits} bit`);
  else if (duration > 0) items.push(`${number(Math.round(file.size * 8 / duration / 1000))} kb/s`);
  if (track.channels ?? format?.channels) items.push(layout(track.channels ?? format.channels));
  if (wave && !wave.peak) items.push($t('sound_silent'));
  else if (wave) {
    items.push($t('sound_peak', {p1: tenth.format(decibels(wave.peak))}));
    if (Number.isFinite(wave.loudness)) items.push(`${tenth.format(wave.loudness)} LUFS`);
  }
  return items;
}
const problems = {media: $t('cannot_open_file_or_codec'), long: $t('sound_too_long_for_waveform'), decode: $t('sound_no_waveform')};

/* One time scale over one or two sounds. The canvas shows the visible part only and stays in place
   while the scroller moves; the playhead and the loop range are elements, so playback never redraws it. */
function makeWaveView({el, player, onlane = () => {}, onview = () => {}}) {
  const element = el('div', 'wave-view'), scroller = el('div', 'wave-scroll'), inner = el('div', 'wave-inner');
  const canvas = el('canvas'), ruler = el('div', 'wave-ruler'), region = el('div', 'wave-region'), head = el('div', 'wave-playhead');
  let tracks = [], notes = [], active = 0, zoom = 1, frame = 0, drag = null, seen = true;
  scroller.tabIndex = 0; scroller.setAttribute('role', 'slider'); scroller.setAttribute('aria-valuemin', '0');
  $attr(scroller, 'aria-label', $t('playback_position')); $prop(ruler, 'title', $t('sound_drag_to_loop'));
  region.hidden = true;
  inner.append(canvas, region, head, ruler); scroller.append(inner); element.append(scroller);
  const span = () => Math.max(0, ...tracks.map(track => track.duration || 0));
  const scale = () => span() ? scroller.clientWidth * zoom / span() : 0;
  const timeAt = clientX => scale() ? clamp((clientX - scroller.getBoundingClientRect().left + scroller.scrollLeft) / scale(), 0, span()) : 0;
  // Quiet sounds are drawn taller, by one factor for every lane so their relation stays true.
  function lift() {
    const peak = Math.max(0, ...tracks.map(track => (track.wave?.peak ?? 0) * track.gain));
    return !peak || peak >= .5 ? 1 : Math.min(64, .9 / peak);
  }
  function redraw() { frame ||= requestAnimationFrame(() => { frame = 0; draw(); }); }
  function draw() {
    const width = scroller.clientWidth, height = scroller.clientHeight, ratio = Math.min(devicePixelRatio, 2);
    if (!width || !height) return;
    canvas.width = Math.round(width * ratio); canvas.height = Math.round(height * ratio);
    canvas.style.width = `${width}px`;
    element.style.setProperty('--wave-bar', `${scroller.offsetHeight - height}px`);
    const graphics = canvas.getContext('2d'), css = getComputedStyle(element), color = name => css.getPropertyValue(name).trim();
    graphics.scale(ratio, ratio);
    const perSecond = scale(), left = scroller.scrollLeft, visible = left / (perSecond || 1);
    graphics.fillStyle = color('--panel'); graphics.fillRect(0, 0, width, rulerHeight);
    graphics.fillStyle = color('--border'); graphics.fillRect(0, rulerHeight - 1, width, 1);
    if (perSecond) {
      const step = [.001, .002, .005, .01, .02, .05, .1, .2, .5, 1, 2, 5, 10, 15, 30, 60, 120, 300].find(value => value * perSecond >= 68) ?? 600;
      const digits = step < .01 ? 3 : step < .1 ? 2 : step < 1 ? 1 : 0;
      graphics.font = `10px ${css.fontFamily}`; graphics.textBaseline = 'middle';
      for (let i = Math.floor(visible / step); i * step * perSecond - left < width; i++) {
        const x = Math.round(i * step * perSecond - left);
        graphics.fillStyle = color('--border'); graphics.fillRect(x, 0, 1, height);
        graphics.fillStyle = color('--muted'); graphics.fillText(stamp(i * step, digits), x + 4, rulerHeight / 2);
      }
    }
    const taller = lift(), lane = (height - rulerHeight) / tracks.length;
    for (const [i, track] of tracks.entries()) {
      const top = rulerHeight + i * lane;
      if (i) { graphics.fillStyle = color('--border'); graphics.fillRect(0, top, width, 1); }
      if (!track.wave || !perSecond) continue;
      const {channels} = track.wave, each = lane / channels.length;
      const last = Math.min(width, track.duration * perSecond - left);
      if (last < width) { graphics.fillStyle = color('--panel'); graphics.globalAlpha = .6; graphics.fillRect(Math.max(0, last), top + 1, width, lane - 1); graphics.globalAlpha = 1; }
      graphics.fillStyle = graphics.strokeStyle = color(i === active ? '--accent' : '--muted');
      for (const [c, bins] of channels.entries()) {
        const samples = track.buffer?.getChannelData(c), middle = top + (c + .5) * each, half = each * .46 * taller * track.gain;
        const perColumn = sampleRate / perSecond / ratio, limit = each * .48;
        const from = left / perSecond * sampleRate, count = Math.max(0, Math.ceil(last * ratio));
        const y = value => middle - clamp(value * half, -limit, limit);
        if (samples && perColumn < 1) {
          graphics.lineWidth = 1.3; graphics.beginPath();
          for (let s = Math.floor(from), stop = Math.min(samples.length, Math.ceil(from + count * perColumn) + 1); s < stop; s++) {
            graphics.lineTo((s / sampleRate) * perSecond - left, y(samples[s]));
          }
          graphics.stroke(); continue;
        }
        const raw = samples && perColumn < binSize, unit = raw ? 1 : binSize, size = raw ? samples.length : bins.min.length;
        for (let column = 0; column < count; column++) {
          let low = 0, high = 0;
          const start = Math.max(0, Math.floor((from + column * perColumn) / unit) - Number(raw));
          const stop = Math.min(size, Math.max(start + 1, Math.floor((from + (column + 1) * perColumn) / unit)));
          if (start < stop) { low = raw ? samples[start] : bins.min[start]; high = raw ? low : bins.max[start]; }
          for (let s = start + 1; s < stop; s++) {
            const a = raw ? samples[s] : bins.min[s], b = raw ? a : bins.max[s];
            if (a < low) low = a;
            if (b > high) high = b;
          }
          const yHigh = y(high);
          graphics.fillRect(column / ratio, yHigh, 1 / ratio, Math.max(1, y(low) - yHigh));
        }
      }
    }
  }
  function place() {
    const total = scroller.clientWidth * zoom, {range} = player;
    inner.style.width = zoom > 1 ? `${total}px` : '100%';
    region.hidden = !range;
    if (range) {
      region.style.left = `${range.start * scale()}px`; region.style.width = `${(range.end - range.start) * scale()}px`;
      region.toggleAttribute('data-off', !player.loop);
    }
    for (const [i, note] of notes.entries()) {
      const {problem, wave} = tracks[i];
      $text(note, problem ? problems[problem] : wave ? '' : $t('loading_waveform')); note.hidden = Boolean(wave);
    }
    redraw(); follow();
  }
  function look() {
    const x = player.currentTime * scale() - scroller.scrollLeft;
    seen = x >= 0 && x <= scroller.clientWidth;
  }
  function follow() {
    const at = player.currentTime, x = at * scale(), left = scroller.scrollLeft, width = scroller.clientWidth;
    head.style.transform = `translateX(${Math.min(x, width * zoom - 1)}px)`;
    // The view turns the page with the playhead, unless the user has scrolled away from it.
    if (!drag && zoom > 1 && seen && (x < left || x > left + width)) scroller.scrollLeft = x - width * .05;
    const value = at.toFixed(1);
    if (scroller.getAttribute('aria-valuenow') !== value) {
      scroller.setAttribute('aria-valuenow', value); scroller.setAttribute('aria-valuemax', span().toFixed(1));
      scroller.setAttribute('aria-valuetext', `${stamp(at)} / ${stamp(player.duration)}`);
    }
  }
  function zoomTo(value, clientX) {
    const bounds = scroller.getBoundingClientRect(), x = clientX === undefined ? seen ? player.currentTime * scale() - scroller.scrollLeft : bounds.width / 2 : clientX - bounds.left;
    // Closest view: 5 ms across, or one bin per pixel once the samples are gone.
    const closest = tracks.some(track => track.buffer) ? .005 : bounds.width * binSize / sampleRate;
    const next = clamp(value, 1, Math.max(1, Math.min(span() / closest, 1.6e7 / (bounds.width || 1))));
    if (next === zoom || !span()) return;
    const time = (scroller.scrollLeft + x) / scale();
    zoom = next; inner.style.width = `${scroller.clientWidth * zoom}px`;
    scroller.scrollLeft = time * scale() - x; look();
    place(); onview();
  }
  scroller.addEventListener('wheel', event => {
    if (event.shiftKey || Math.abs(event.deltaX) > Math.abs(event.deltaY)) return;
    event.preventDefault(); zoomTo(zoom * Math.exp(-event.deltaY * (event.deltaMode ? .05 : .002)), event.clientX);
  }, {passive: false});
  fingers(scroller, {start() { drag = null; }, zoom(factor, x, y, dx) {
    scroller.scrollLeft -= dx; zoomTo(zoom * factor, scroller.getBoundingClientRect().left + x);
  }});
  scroller.addEventListener('scroll', () => { look(); redraw(); });
  scroller.addEventListener('pointerdown', event => {
    const bounds = scroller.getBoundingClientRect(), y = event.clientY - bounds.top;
    if (event.button !== 0 || !span() || y >= scroller.clientHeight) return;
    const at = timeAt(event.clientX), {range} = player;
    if (event.target === ruler || event.shiftKey) {
      const near = value => range && Math.abs(value - at) * scale() < 7;
      drag = {id: event.pointerId, x: event.clientX, anchor: near(range?.start) ? range.end : near(range?.end) ? range.start : at};
    } else {
      onlane(clamp(Math.floor((y - rulerHeight) / (scroller.clientHeight - rulerHeight) * tracks.length), 0, tracks.length - 1));
      drag = {id: event.pointerId}; player.currentTime = at;
    }
    scroller.setPointerCapture(event.pointerId);
  });
  scroller.addEventListener('pointermove', event => {
    if (drag?.id !== event.pointerId) return;
    const at = timeAt(event.clientX);
    if (drag.anchor === undefined) { player.currentTime = at; return; }
    if (!drag.moved && Math.abs(event.clientX - drag.x) < 4) return;
    drag.moved = {start: Math.min(at, drag.anchor), end: Math.max(at, drag.anchor)};
    region.hidden = false; region.removeAttribute('data-off');
    region.style.left = `${drag.moved.start * scale()}px`; region.style.width = `${(drag.moved.end - drag.moved.start) * scale()}px`;
  });
  scroller.addEventListener('lostpointercapture', event => {
    const {moved, anchor} = drag ?? {}; drag = null;
    if (moved && moved.end - moved.start >= .005) { player.range = moved; player.loop = true; }
    else if (anchor !== undefined) { player.currentTime = timeAt(event.clientX); place(); }
  });
  scroller.addEventListener('keydown', event => {
    if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing || !span()) return;
    const step = Math.max(.01, span() / zoom / (event.shiftKey ? 10 : 50));
    const at = {ArrowLeft: player.currentTime - step, ArrowRight: player.currentTime + step, Home: 0, End: player.duration}[event.key];
    if (at !== undefined) { seen = true; player.currentTime = at; }
    else if (event.key === '+' || event.key === '=') zoomTo(zoom * 1.5);
    else if (event.key === '-') zoomTo(zoom / 1.5);
    else return;
    event.preventDefault();
  });
  new ResizeObserver(place).observe(scroller);
  new MutationObserver(redraw).observe(document.documentElement, {attributes: true, attributeFilter: ['data-theme']});
  return {element, scroller, place, follow, lift,
    get zoomed() { return zoom > 1; },
    zoomBy: factor => zoomTo(zoom * factor), fit: () => zoomTo(1),
    set(next, index = 0, keep = false) {
      tracks = next; active = index;
      if (!keep) { zoom = 1; seen = true; }
      while (notes.length > tracks.length) notes.pop().remove();
      while (notes.length < tracks.length) { const note = el('p', 'wave-note'); note.setAttribute('role', 'status'); notes.push(note); element.append(note); }
      for (const [i, note] of notes.entries()) note.style.setProperty('--lane', String((i + .5) / tracks.length));
      place(); onview();
    },
  };
}

function makeTransport({el, button, player, view, notify}) {
  const element = el('div', 'sound-transport');
  const play = button('', () => controls.toggle(), 'primary'), time = el('span', 'time');
  syncPlayButton(play, true); play.disabled = true;
  element.append(play, time);
  const controls = buttonsFor(player, element, notify);
  const clear = button('', () => { player.range = null; player.loop = false; view.scroller.focus({preventScroll: true}); }, 'sound-range');
  $prop(clear, 'title', $t('sound_clear_loop_range')); clear.hidden = true; controls.loop.after(clear);
  const pitch = button($t('sound_keep_pitch'), () => { player.preservesPitch = !player.preservesPitch; }, 'sound-pitch');
  $prop(pitch, 'title', $t('sound_keep_pitch_help')); controls.speed.after(pitch);
  const zoom = el('span', 'segmented joined-controls'), fit = setIconButton(button('', view.fit), 'fit', $t('sound_show_whole'));
  zoom.append(setIconButton(button('', () => view.zoomBy(1 / 1.6)), 'zoomOut', $t('zoom_out')), setIconButton(button('', () => view.zoomBy(1.6)), 'zoomIn', $t('zoom_in')), fit);
  element.append(zoom);
  function tick() { time.textContent = `${stamp(player.currentTime)} / ${stamp(player.duration)}`; }
  function sync() {
    const {range, track} = player;
    syncPlayButton(play, player.paused); play.disabled = !track || track.problem === 'media';
    clear.hidden = !range;
    if (range) {
      const text = `${stamp(range.start)}–${stamp(range.end)}`;
      if (clear.textContent !== text) clear.replaceChildren(text, hubIcon('close'));
    }
    pitch.hidden = player.playbackRate === 1; pitch.setAttribute('aria-pressed', String(player.preservesPitch));
    fit.setAttribute('aria-pressed', String(!view.zoomed)); tick();
  }
  sync();
  return {element, play, sync, tick, controls};
}

/* The open sound. It also plays sounds straight from their cards, and tells `onstate` which file is
   sounding and how far it is. */
export function makeAudioDeck({fileURL, notify, el, button, onstate}) {
  const player = new SoundPlayer(), card = new SoundPlayer();
  const element = el('section', 'audio-deck'), line = el('p', 'sound-facts'), name = el('strong'), details = el('span');
  line.append(name, details);
  $attr(element, 'aria-label', $t('audio'));
  const view = makeWaveView({el, player, onview: () => transport.sync()});
  const transport = makeTransport({el, button, player, view, notify});
  element.append(line, view.element);
  // Once the user has started one sound, the next one he steps to starts by itself until he pauses.
  let auditioning = false;
  const {controls} = transport;
  const report = source => onstate(source.track?.file.path ?? null, !source.paused, source.currentTime / source.duration || 0);
  function describe() {
    const {track} = player;
    if (!track) return;
    name.textContent = track.file.name; name.title = track.file.path;
    const items = facts(track), taller = view.lift();
    if (taller >= 1.05) items.push($t('sound_drawn_taller', {p1: taller < 10 ? tenth.format(taller) : number(Math.round(taller))}));
    $text(details, joined(items, ' · '));
  }
  player.onchange = () => { transport.sync(); view.place(); report(player); };
  player.onframe = () => { transport.tick(); view.follow(); if (!player.paused) report(player); };
  card.onchange = card.onframe = () => report(card);
  function drop(source) {
    const {track} = source;
    source.pause(); source.set(null); track?.close();
    if (track) onstate(track.file.path, false, 0);
  }
  function toggle() {
    if (!player.track) return;
    auditioning = player.paused; controls.toggle();
  }
  transport.play.onclick = toggle;
  // `start` plays the sound at once, always from its beginning. Only the A/B comparison below switches at one place.
  function select(file, start = false) {
    const {track} = player;
    if (track?.file.path === file.path && track.file.version === file.version) {
      if (start) { drop(card); player.currentTime = 0; controls.play(); }
      return;
    }
    if (!card.paused && card.track.file.path === file.path) auditioning = true;
    drop(card); player.pause();
    if (track) { track.close(); onstate(track.file.path, false, 0); }
    if (player.range) { player.range = null; player.loop = false; }
    const next = openSound(file, fileURL(file.path, file.version), opened => {
      if (opened.problem === 'media') notify($t('could_not_open_the_audio_file'), true);
      if (player.range?.end > opened.duration) { player.range = null; player.loop = false; }
      describe(); transport.sync(); view.place();
    });
    player.set(next); view.set([next]); describe(); name.scrollLeft = details.scrollLeft = 0;
    if (start || auditioning) controls.play();
  }
  return {element, transport: transport.element, playButton: transport.play, muteButton: controls.muteButton, select, toggle, mute: controls.mute,
    isOpen: () => Boolean(player.track),
    contains: target => element.contains(target) || transport.element.contains(target),
    // The place a note is about: the loop range when there is one, else the playhead.
    moment: () => player.range ? `${stamp(player.range.start)}–${stamp(player.range.end)}` : stamp(player.currentTime),
    audition(file) {
      if (player.track?.file.path === file.path) { toggle(); return; }
      const {track} = card;
      if (track?.file.path === file.path && track.file.version === file.version) {
        if (card.paused) start(); else card.pause();
        return;
      }
      drop(card);
      card.set(openSound(file, fileURL(file.path, file.version)));
      start();
      function start() {
        auditioning = false;
        card.play().catch(error => { if (error.name !== 'AbortError') notify($t('this_file_cannot_be_played'), true); });
      }
    },
    pause() { auditioning = false; card.pause(); player.pause(); },
    close() { auditioning = false; drop(card); drop(player); },
  };
}

/* Two sounds on one time scale. Only one is heard; the other takes over at the same position. */
export function makeSoundCompare({fileURL, notify, el, button}) {
  const dialog = $('sound-compare'), selects = [$('sound-a'), $('sound-b')], heads = $('sound-heads');
  const player = new SoundPlayer(), choices = new Map();
  const view = makeWaveView({el, player, onlane: index => listen(index), onview: () => transport.sync()});
  const transport = makeTransport({el, button, player, view, notify}), {controls} = transport;
  $('sound-lanes').append(view.element);
  const match = button($t('sound_match_loudness'), () => { matched = !matched; level(); }, 'icon-label');
  match.prepend(hubIcon('volume')); $prop(match, 'title', $t('sound_match_loudness_help'));
  transport.element.append(match); $('sound-transport').append(transport.element);
  const lanes = ['A', 'B'].map((letter, index) => {
    const lane = button('', () => { listen(index); view.scroller.focus({preventScroll: true}); }, 'sound-head');
    const name = el('strong'), info = el('small'), gain = el('small', 'sound-gain');
    $prop(lane, 'title', $t('sound_listen_to', {p1: letter})); lane.append(el('b', '', letter), name, info, gain); heads.append(lane);
    return {lane, name, info, gain};
  });
  let tracks = [], active = 0, matched = false;
  function level() {
    const heard = tracks.map(track => track.wave?.heard), possible = heard.length === 2 && heard.every(Number.isFinite);
    const quiet = Math.min(...heard);
    match.disabled = !possible; match.setAttribute('aria-pressed', String(matched && possible));
    for (const [i, track] of tracks.entries()) {
      track.gain = matched && possible ? 10 ** ((quiet - heard[i]) / 20) : 1;
      lanes[i].gain.textContent = track.gain < .995 ? `${tenth.format(decibels(track.gain))} dB` : '';
      lanes[i].info.replaceChildren(...facts(track).map(item => el('span', '', item)));
    }
    player.level(); view.place(); transport.sync();
  }
  function listen(index) {
    if (index !== active && tracks[index]) {
      active = index; player.set(tracks[index], player.currentTime); view.set(tracks, index, true);
    }
    for (const [i, {lane}] of lanes.entries()) lane.setAttribute('aria-pressed', String(i === active));
  }
  function label(index) {
    const {file} = tracks[index], {name} = lanes[index];
    newName(name, file.name); $prop(name, 'title', file.path); showEnd(newChoice(selects[index]));
    paintPictureNotes($(`sound-note-${index}`), file.path);
  }
  function load(index) {
    const file = choices.get(selects[index].value);
    tracks[index]?.close();
    tracks[index] = openSound(file, fileURL(file.path, file.version), opened => {
      if (opened.problem === 'media') notify($t('could_not_open_the_audio_file'), true);
      if (tracks.length === 2) level();
    });
    label(index);
    if (index === active) player.set(tracks[index], player.currentTime);
  }
  player.onchange = () => { transport.sync(); view.place(); };
  player.onframe = () => { transport.tick(); view.follow(); };
  for (const [i, select] of selects.entries()) select.onchange = () => { load(i); view.set(tracks, active); level(); };
  setIconButton($('sound-compare-close'), 'close', $t('close_comparison')).onclick = () => dialog.close();
  setIconButton($('sound-swap'), 'swap', $t('swap_a_and_b')).onclick = () => {
    const [a, b] = selects;
    [a.value, b.value] = [b.value, a.value]; tracks.reverse(); active = 1 - active;
    label(0); label(1);
    listen(active); view.set(tracks, active, true); level();
  };
  dialog.addEventListener('close', () => {
    player.pause(); player.set(null); player.range = null; player.loop = false;
    for (const track of tracks) track.close();
    tracks = []; choices.clear();
  });
  return {dialog, playButton: transport.play, muteButton: controls.muteButton, toggle: controls.toggle, mute: controls.mute,
    switchTo(index) { listen(index); view.scroller.focus({preventScroll: true}); },
    open(a, b, candidates) {
      choices.clear();
      for (const file of [...candidates, a, b]) if (file.kind === 'audio') choices.set(file.path, file);
      dialog.showModal(); active = 0;
      for (const [i, select] of selects.entries()) {
        select.replaceChildren(...[...choices.keys()].map(path => $option(path, path)));
        select.value = (i ? b : a).path; load(i);
      }
      player.set(tracks[0]); view.set(tracks); listen(0); level(); view.scroller.focus({preventScroll: true});
    },
  };
}

// Compressed sounds unpack to many times their size, so cards read them only while they are short.
const cardMiB = {'.wav': 96, '.flac': 40, '.mp3': 6, '.ogg': 6};
/* The card picture: bars in one mid tone on a transparent ground, readable in every theme. */
export async function soundThumbnail(file, url, signal) {
  if (file.size > cardMiB[file.ext] * 1024 ** 2) return null;
  const {buffer} = await readSound(url, signal);
  const canvas = document.createElement('canvas'), bars = 40, bar = 3;
  canvas.width = 224; canvas.height = 198;
  const levels = new Float32Array(bars), {length} = buffer;
  for (let c = 0; c < buffer.numberOfChannels; c++) {
    const samples = buffer.getChannelData(c);
    for (let i = 0; i < length; i++) {
      const value = Math.abs(samples[i]), slot = Math.floor(i * bars / length);
      if (value > levels[slot]) levels[slot] = value;
    }
  }
  const peak = Math.max(...levels), graphics = canvas.getContext('2d'), step = (canvas.width - 24) / bars;
  graphics.fillStyle = '#7f86ea';
  for (const [i, value] of levels.entries()) {
    const height = Math.max(bar, peak ? value / peak * canvas.height * .56 : 0);
    graphics.beginPath(); graphics.roundRect(12 + i * step, (canvas.height - height) / 2, bar, height, bar / 2); graphics.fill();
  }
  return new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
}
