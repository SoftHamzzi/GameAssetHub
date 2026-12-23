// Decoding, measuring and playing sounds. Nothing here draws.
export const sampleRate = 48000;
export const binSize = 256;
const maxBytes = 300 * 1024 ** 2, maxSeconds = 20 * 60, keepBytes = 256 * 1024 ** 2, quickBytes = 8 * 1024 ** 2;
const clamp = (value, min, max) => Math.max(min, Math.min(max, value));

const mp3Rates = [44100, 48000, 32000];
// The browser resamples while decoding, so the original format is read from the file itself.
export function soundFormat(bytes) {
  const view = new DataView(bytes), end = view.byteLength;
  const tag = at => at + 4 <= end ? String.fromCharCode(...new Uint8Array(bytes, at, 4)) : '';
  if (tag(0) === 'RIFF' && tag(8) === 'WAVE') {
    for (let at = 12; at + 24 <= end; at += 8 + view.getUint32(at + 4, true) + view.getUint32(at + 4, true) % 2) {
      if (tag(at) !== 'fmt ') continue;
      const bits = view.getUint16(at + 22, true), code = view.getUint16(at + 8, true);
      return {channels: view.getUint16(at + 10, true), rate: view.getUint32(at + 12, true),
        bits: [1, 3, 0xfffe].includes(code) ? bits : null};
    }
    return null;
  }
  if (tag(0) === 'fLaC' && end >= 22) {
    return {rate: view.getUint32(18) >>> 12, channels: (view.getUint8(20) >> 1 & 7) + 1,
      bits: ((view.getUint8(20) & 1) << 4 | view.getUint8(21) >> 4) + 1};
  }
  if (tag(0) === 'OggS' && end >= 48) {
    if (tag(28) === 'Opus') return {channels: view.getUint8(37), rate: view.getUint32(40, true), bits: null};
    if (tag(29) === 'vorb') return {channels: view.getUint8(39), rate: view.getUint32(40, true), bits: null};
    return null;
  }
  let at = 0;
  if (tag(0).startsWith('ID3') && end > 10) {
    at = 10 + [6, 7, 8, 9].reduce((size, i) => size << 7 | view.getUint8(i) & 127, 0);
  }
  for (const stop = Math.min(end - 4, at + 4096); at < stop; at++) {
    const head = view.getUint32(at), version = head >>> 19 & 3, rate = head >>> 10 & 3, kbps = head >>> 12 & 15;
    if (head >>> 21 !== 0x7ff || version === 1 || (head >>> 17 & 3) !== 1 || rate === 3 || !kbps || kbps === 15) continue;
    return {rate: mp3Rates[rate] >> (version === 3 ? 0 : version === 2 ? 1 : 2), channels: (head >>> 6 & 3) === 3 ? 1 : 2, bits: null};
  }
  return null;
}

// ITU-R BS.1770-4: two 48 kHz filters, 400 ms blocks every 100 ms, then an absolute and a relative gate.
const hop = 4800, chunk = binSize * 75 * 25;
function integrated(energies, tail, tailLength) {
  const level = energy => -.691 + 10 * Math.log10(energy);
  const mean = values => values.reduce((sum, value) => sum + value, 0) / values.length;
  let blocks = [];
  for (let i = 3; i < energies.length; i++) blocks.push((energies[i] + energies[i - 1] + energies[i - 2] + energies[i - 3]) / (4 * hop));
  if (!blocks.length) {
    // Too short to gate: most footsteps and clicks. Their one block is the whole sound.
    const length = energies.length * hop + tailLength;
    return level((energies.reduce((sum, value) => sum + value, 0) + tail) / Math.max(1, length));
  }
  blocks = blocks.filter(energy => level(energy) > -70);
  if (!blocks.length) return -Infinity;
  const gate = level(mean(blocks)) - 10;
  return level(mean(blocks.filter(energy => level(energy) > gate)));
}

export async function measureSound(buffer, signal) {
  const count = buffer.numberOfChannels, length = buffer.length;
  const data = Array.from({length: count}, (_, i) => buffer.getChannelData(i));
  const channels = data.map(() => ({min: new Float32Array(Math.ceil(length / binSize)), max: new Float32Array(Math.ceil(length / binSize))}));
  const weights = count === 6 ? [1, 1, 1, 0, 1.41, 1.41] : data.map(() => 1);
  const filters = data.map(() => new Float64Array(4));
  const energies = new Array(Math.floor(length / hop)).fill(0);
  let peak = 0, tail = 0;
  for (let start = 0; start < length; start += chunk) {
    if (start) await new Promise(resolve => setTimeout(resolve));
    signal?.throwIfAborted();
    const end = Math.min(length, start + chunk);
    for (const [c, samples] of data.entries()) {
      const {min, max} = channels[c], state = filters[c], weight = weights[c];
      for (let from = start; from < end; from += binSize) {
        let low = Infinity, high = -Infinity;
        for (let i = from, stop = Math.min(end, from + binSize); i < stop; i++) {
          const value = samples[i];
          if (value < low) low = value;
          if (value > high) high = value;
        }
        min[from / binSize] = low; max[from / binSize] = high;
        peak = Math.max(peak, high, -low);
      }
      let [s1, s2, r1, r2] = state;
      for (let from = start; from < end; from += hop) {
        let sum = 0;
        const stop = Math.min(end, from + hop);
        for (let i = from; i < stop; i++) {
          const x = samples[i], shelf = 1.53512485958697 * x + s1;
          s1 = -2.69169618940638 * x + 1.69065929318241 * shelf + s2;
          s2 = 1.19839281085285 * x - .73248077421585 * shelf;
          const y = shelf + r1;
          r1 = -2 * shelf + 1.99004745483398 * y + r2;
          r2 = shelf - .99007225036621 * y;
          sum += y * y;
        }
        if (stop - from === hop) energies[from / hop] += weight * sum; else tail += weight * sum;
      }
      state.set([s1, s2, r1, r2]);
    }
  }
  const loudness = peak ? integrated(energies, tail, length % hop) : -Infinity;
  // One channel plays on both speakers, which is 3 dB louder than its own reading.
  return {channels, peak, loudness, heard: count === 1 ? loudness + 10 * Math.log10(2) : loudness};
}

let decoder;
export async function readSound(url, signal) {
  // Audio decoding ignores the abort signal, so each step checks it.
  decoder ??= new OfflineAudioContext(1, 1, sampleRate);
  const response = await fetch(url, {signal});
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const bytes = await response.arrayBuffer(), format = soundFormat(bytes);
  signal.throwIfAborted();
  const buffer = await decoder.decodeAudioData(bytes);
  signal.throwIfAborted();
  return {buffer, format};
}

/* One opened file. `playable` settles once it can start; `ready` once its waveform is measured too.
   `problem` is 'media' (nothing plays), 'long' or 'decode' (it plays, without a waveform). */
export function openSound(file, url, onchange = () => {}) {
  const abort = new AbortController(), {signal} = abort, element = new Audio();
  element.preload = 'metadata';
  const track = {file, element, duration: NaN, buffer: null, format: null, wave: null, problem: null, gain: 1,
    pending: true, quick: file.size <= quickBytes,
    close() { abort.abort(); element.onloadedmetadata = element.onerror = null; element.pause(); element.removeAttribute('src'); element.load(); },
  };
  const step = changes => { if (!signal.aborted) { Object.assign(track, changes); onchange(track); } };
  let measured, playable;
  track.measured = new Promise(resolve => { measured = resolve; });
  track.playable = new Promise(resolve => { playable = resolve; });
  async function load() {
    try {
      await new Promise((resolve, reject) => {
        element.onloadedmetadata = resolve; element.onerror = reject;
        signal.addEventListener('abort', reject);
        element.src = url;
      });
    } catch { step({problem: 'media', pending: false}); return; }
    step({duration: element.duration}); measured();
    if (file.size > maxBytes || !(element.duration <= maxSeconds)) {
      step({problem: 'long', pending: false});
      const head = await fetch(url, {signal, headers: {Range: 'bytes=0-65535'}});
      if (head.status === 206) step({format: soundFormat(await head.arrayBuffer())});
      return;
    }
    let sound;
    try { sound = await readSound(url, signal); }
    catch { step({problem: 'decode', pending: false}); return; }
    const {buffer, format} = sound, keep = buffer.length * buffer.numberOfChannels * 4 <= keepBytes;
    step({buffer: keep ? buffer : null, format, channels: buffer.numberOfChannels, duration: buffer.duration, pending: false});
    playable();
    step({wave: await measureSound(buffer, signal)});
  }
  track.ready = load().catch(() => {}).finally(() => { measured(); playable(); });
  return track;
}

let speaker, idle, voices = 0;
const output = {volume: 1, muted: false}, players = new Set();
function rest() { idle = setTimeout(() => { if (!voices) speaker.suspend(); }, 5000); }

/* Plays one sound at a time with the parts of the HTMLMediaElement interface the transport needs.
   Decoded sounds go through Web Audio: loops have no gap and another sound can take over at the same
   position. Everything else, and speeds that keep the pitch, go through the media element. */
export class SoundPlayer {
  onchange = () => {}; onframe = () => {}; onvolumechange = null; onratechange = null;
  #track = null; #playing = false; #from = 0; #voice = null; #ticket = 0; #frame = 0;
  #rate = 1; #loop = false; #range = null; #keepPitch = true;
  constructor() { players.add(this); }

  get track() { return this.#track; }
  get paused() { return !this.#playing; }
  get duration() { return this.#track?.duration ?? NaN; }
  get currentTime() {
    const voice = this.#voice;
    if (!voice) return this.#from;
    if (voice.element) return voice.element.currentTime;
    const at = voice.from + Math.max(0, speaker.currentTime - voice.since) * voice.rate;
    if (!voice.loops || at < voice.end) return Math.min(at, this.duration);
    return voice.start + (at - voice.start) % (voice.end - voice.start);
  }
  set currentTime(value) {
    this.#from = clamp(value, 0, this.duration || 0);
    if (this.#voice?.element) this.#voice.element.currentTime = this.#from;
    else if (this.#playing) this.#restart();
    this.#changed();
  }
  get volume() { return output.volume; }
  set volume(value) { output.volume = value; for (const player of players) player.level(); }
  get muted() { return output.muted; }
  set muted(value) { output.muted = value; for (const player of players) player.level(); }
  get playbackRate() { return this.#rate; }
  set playbackRate(value) { this.#keep(); this.#rate = value; this.#restart(); this.onratechange?.(); this.#changed(); }
  get preservesPitch() { return this.#keepPitch; }
  set preservesPitch(value) { this.#keep(); this.#keepPitch = value; this.#restart(); this.#changed(); }
  get loop() { return this.#loop; }
  set loop(value) { this.#keep(); this.#loop = value; this.#enter(); this.#restart(); this.onratechange?.(); this.#changed(); }
  get range() { return this.#range; }
  set range(value) { this.#keep(); this.#range = value; this.#enter(); this.#restart(); this.#changed(); }

  level() {
    const voice = this.#voice, level = this.#level();
    if (voice?.element) voice.element.volume = level;
    else voice?.gain.gain.setTargetAtTime(level, speaker.currentTime, .008);
    this.onvolumechange?.();
  }
  set(track, at = 0) {
    this.#halt(); this.#track = track; this.#from = at;
    if (at >= this.duration) this.#from = this.#span().start;
    this.#restart(); this.#changed();
  }
  play() {
    if (!this.#track || this.#playing) return Promise.resolve();
    for (const player of players) if (player !== this) player.pause();
    this.#enter();
    if (this.#from >= this.duration - .001) this.#from = this.#span().start;
    this.#playing = true; this.#changed(); this.#tick();
    return this.#begin();
  }
  pause() {
    if (!this.#playing) return;
    this.#stop(); this.#changed();
  }

  #level() { return output.muted ? 0 : output.volume * (this.#track?.gain ?? 1); }
  #span() { return this.#loop && this.#range || {start: 0, end: this.duration}; }
  // A loop range that does not hold the playhead takes it to its start.
  #enter() {
    const {start, end} = this.#span();
    if (this.#loop && this.#range && !(this.#from >= start && this.#from < end)) this.#from = start;
  }
  #keep() { this.#from = this.currentTime; }
  #stop() { this.#keep(); this.#playing = false; this.#ticket++; this.#halt(); }
  #changed() { this.onchange(); this.onframe(); }
  #tick() {
    cancelAnimationFrame(this.#frame);
    const next = () => { if (this.#playing) { this.onframe(); this.#frame = requestAnimationFrame(next); } };
    this.#frame = requestAnimationFrame(next);
  }
  #halt() {
    const voice = this.#voice;
    if (!voice) return;
    this.#voice = null;
    if (voice.element) { clearInterval(voice.timer); voice.element.onended = null; voice.element.pause(); return; }
    const {node, gain: {gain}} = voice, now = speaker.currentTime;
    gain.cancelScheduledValues(now); gain.setValueAtTime(gain.value, now); gain.linearRampToValueAtTime(0, now + .005);
    node.onended = null; node.stop(now + .006);
    voices--; clearTimeout(idle); rest();
  }
  #finish() {
    const {start} = this.#span();
    if (this.#loop) { this.#from = start; this.#restart(); }
    else { this.#stop(); this.#from = start; }
    this.#changed();
  }
  #restart() { if (this.#playing) this.#begin().catch(() => {}); }
  async #begin() {
    const track = this.#track, ticket = ++this.#ticket, stale = () => ticket !== this.#ticket;
    this.#halt();
    try {
      // A short sound is decoded before the click is over, so it starts on the exact path.
      if (track.pending && track.quick) { await track.playable; if (stale()) return; }
      // Taking over at a position needs the length: a shorter sound starts from its beginning.
      if (this.#from) { await track.measured; if (stale()) return; }
      if (this.#from >= track.duration) this.#from = this.#span().start;
      if (track.buffer && (this.#rate === 1 || !this.#keepPitch)) {
        clearTimeout(idle);
        speaker ??= new AudioContext({sampleRate});
        if (speaker.state !== 'running') { await speaker.resume(); if (stale()) return; }
        this.#source(track);
      } else await this.#element(track);
    } catch (error) {
      if (stale()) return;
      if (error.name !== 'AbortError') { this.#stop(); this.#changed(); }
      throw error;
    }
  }
  #source(track) {
    const node = speaker.createBufferSource(), gain = speaker.createGain(), now = speaker.currentTime;
    const {start, end} = this.#span(), from = this.#from, loops = this.#loop && from < end;
    node.buffer = track.buffer; node.playbackRate.value = this.#rate;
    Object.assign(node, {loop: loops, loopStart: start, loopEnd: end});
    // Cutting in mid-wave clicks, but a fade at the very start would soften the attack.
    gain.gain.setValueAtTime(from ? 0 : this.#level(), now); gain.gain.linearRampToValueAtTime(this.#level(), now + .004);
    node.connect(gain).connect(speaker.destination);
    node.onended = () => this.#finish();
    node.start(now, from); voices++;
    this.#voice = {node, gain, loops, start, end, from, since: now, rate: this.#rate};
  }
  #element(track) {
    const {element} = track, {end} = this.#span(), voice = {element};
    element.volume = this.#level(); element.defaultPlaybackRate = element.playbackRate = this.#rate;
    element.preservesPitch = this.#keepPitch;
    element.currentTime = this.#from; element.onended = () => this.#finish();
    if (this.#loop && this.#range && this.#from < end) voice.timer = setInterval(() => { if (element.currentTime >= end) this.#finish(); }, 10);
    this.#voice = voice;
    return element.play();
  }
}
