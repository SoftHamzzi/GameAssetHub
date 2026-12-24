import {t as $t, text as $text, prop as $prop, attr as $attr, catalogLabel, errorText} from './i18n.js';
import {showVideo} from './review-media.js';
import {showText} from './media-text.js';
import {imageInspection} from './image-inspect.js';
import {canBeSheet, mountFlipbook} from './flipbook.js';
import {paintPictureNotes} from './review-round.js';
import {hubIcon, setIconButton} from './actions-menu.js';
import {touch, smaller, fingers, newName, afar} from './touch.js';

const $ = id => document.getElementById(id);

export function makeStage({el, button, api, fileURL, notify, copy, bind, audio, openImage, openSketch, canAttach, compare, candidates, action, jump, modelContext, onGeometry, onImage, onEnlarge, onSwipe, onNote, onPlaying, plugins}) {
  const surface = $('stage-surface'), tools = $('stage-tools'), overlay = $('stage-overlay'), warning = $('stage-warning');
  const frame = $('stage-frame'), modal = $('model-dialog'), home = $('stage-home');
  let current, ticket = 0, viewer, pendingViewer, video, cleanup, request, toggle, resetImage, flip, next = null;
  // Reads and sets where the open picture is panned and zoomed to.
  let imageView;
  const comparison = compare(() => ['image', 'audio'].includes(current?.kind) ? current : null, candidates);
  function describe(message) { surface.replaceChildren(el('p', 'preview-message', message)); }
  function warn(message, info = false) {
    $text(warning, message);
    warning.classList.toggle('banner', !info);
    warning.classList.toggle('section-info', info);
    warning.hidden = !message;
  }
  function closeModal(focus = false) {
    if (!modal.open) return;
    home.append(frame); viewer?.turntable(false); modal.close();
    if (focus) toggle?.focus();
    toggle = null;
  }
  function expand(control) {
    if (!current || onEnlarge()) return;
    if (modal.open) { closeModal(true); return; }
    toggle = control; newName($('model-title'), current.name);
    const {kind} = current;
    $text($('model-kind'), kind === 'audio' ? $t('audio') : kind === 'video' ? $t('video') : kind === 'effect' ? $t('effects')
      : kind === 'text' ? $t('documents') : ['model', 'blend'].includes(kind) ? $t('3d_studio') : '');
    $('model-stage').append(frame); modal.showModal();
  }
  $('model-close').onclick = () => closeModal(true);
  modal.oncancel = event => { event.preventDefault(); closeModal(true); };
  function stop(keepAudio = false) {
    ticket++; request?.abort(); request = null;
    if (current && current.kind !== 'audio') onPlaying(current.path, false);
    closeModal(); viewer?.close(); video?.close(); video = null; cleanup?.(); cleanup = resetImage = imageView = flip = null;
    if (!keepAudio) audio.close();
    tools.replaceChildren(); overlay.replaceChildren(); warn(''); captureSketch = null;
    delete surface.dataset.viewer; delete tools.dataset.viewer; delete overlay.dataset.viewer;
    surface.className = 'preview'; frame.dataset.kind = '';
  }
  function grow() {
    if (!current || onEnlarge()) return;
    if (current.kind === 'image') openImage(current);
    else expand(overlay.querySelector('[data-action=large]'));
  }
  function common(file, withExpand = true) {
    if (withExpand) {
      const actions = el('div', 'overlay-buttons');
      const enlarge = setIconButton(button(''), 'expand', $t('enlarge'), $t('enlarge_f'));
      bind(enlarge, 'large', {expand: grow}); actions.append(enlarge); overlay.append(actions);
    }
    if (file.ext && file.kind !== 'image') tools.append(el('span', 'format-pill', file.ext.toUpperCase()));
  }
  function image(file) {
    common(file);
    const sketch = setIconButton(button('', async () => {
      if (!flip?.on || !canAttach(file)) { openImage(file, true); return; }
      flip.pause();
      const {frame} = flip, blob = await flip.picture();
      if (current === file) openSketch(blob, file, 'image_markup', $t('flipbook_frame_number', {p1: frame}));
    }, 'primary'), 'pencil', $t('sketch'));
    const channel = el('select'); $attr(channel, 'aria-label', $t('image_channel'));
    channel.append(...['RGB', 'R', 'G', 'B', 'A', 'Flip G'].map(value => new Option(value)));
    const fit = setIconButton(button('', () => resetImage?.()), 'fit', $t('fit_to_view_2'));
    comparison.sync();
    tools.append(sketch, channel, fit, comparison.element);
    surface.classList.add('image-surface'); surface.tabIndex = 0;
    const sheet = el('div', 'inspect-sheet'), img = el('img'); $prop(img, 'alt', file.name); img.draggable = false;
    const zoomReadout = el('small', 'image-stage-info'), feedback = el('small', 'image-stage-info'), pixel = el('small', 'image-stage-info');
    tools.append(zoomReadout, feedback); overlay.append(pixel);
    sheet.append(img); surface.replaceChildren(sheet);
    const inspect = imageInspection(sheet, img, {feedback, pixel});
    const state = {channel: 'RGBA', solid: false, tiles: false, brightness: 100, contrast: 100};
    let zoom = 1, x = 0, y = 0, scale = 1, pan;
    const source = file.media_url ?? fileURL(file.path, file.version);
    // A phone gets a smaller copy first. The file itself loads once someone looks closer.
    let whole = !touch.matches;
    function closer() {
      if (whole) return;
      whole = true; img.src = source;
    }
    function layout() {
      if (!img.naturalWidth || !surface.clientWidth || !surface.clientHeight) return;
      const width = flip?.on ? flip.width : img.naturalWidth, height = flip?.on ? flip.height : img.naturalHeight;
      const unit = Math.min((surface.clientWidth - 24) / width, (surface.clientHeight - 24) / height, flip?.on ? 2 : 1);
      scale = Math.max(.01, unit) * zoom;
      zoomReadout.hidden = !whole;
      Object.assign(sheet.style, {width: `${width}px`, height: `${height}px`,
        transform: `translate(calc(-50% + ${x}px),calc(-50% + ${y}px)) scale(${scale})`});
      inspect.zoom(scale, false);
      fit.setAttribute('aria-pressed', String(zoom === 1 && x === 0 && y === 0));
      $text(zoomReadout, `${Number((scale * 100).toPrecision(3))}%`);
    }
    resetImage = () => { zoom = 1; x = y = 0; layout(); };
    imageView = value => { if (value) { ({zoom, x, y} = value); layout(); } return {zoom, x, y}; };
    const resize = new ResizeObserver(layout); resize.observe(surface);
    const listeners = new AbortController(), opts = {signal: listeners.signal};
    function zoomAt(factor, left, top, least = .25) {
      const px = left - surface.clientWidth / 2, py = top - surface.clientHeight / 2;
      const next = Math.max(least, Math.min(24, zoom * factor));
      x = px - (px - x) * next / zoom; y = py - (py - y) * next / zoom; zoom = next; layout();
    }
    surface.addEventListener('wheel', event => {
      event.preventDefault();
      const bounds = surface.getBoundingClientRect();
      zoomAt(Math.exp(-event.deltaY * .0015), event.clientX - bounds.left, event.clientY - bounds.top);
    }, {...opts, passive: false});
    fingers(surface, {...opts, start() { pan = null; },
      zoom(factor, px, py, dx, dy) { x += dx; y += dy; zoomAt(factor, px, py, 1); if (zoom === 1) resetImage(); else closer(); },
      tap(px, py) { if (zoom > 1) resetImage(); else { zoomAt(2.5, px, py); closer(); } },
      swipe(direction) { if (zoom === 1) onSwipe(direction); },
    });
    surface.addEventListener('pointerdown', event => {
      if (event.button !== 0) return;
      if (event.pointerType !== 'mouse' && zoom <= 1) return;
      surface.setPointerCapture(event.pointerId); pan = [event.clientX - x, event.clientY - y];
    }, opts);
    surface.addEventListener('pointermove', event => {
      if (pan) { x = event.clientX - pan[0]; y = event.clientY - pan[1]; layout(); }
      else if (!flip?.on) inspect.hover(event, scale, false);
    }, opts);
    surface.addEventListener('lostpointercapture', () => { pan = null; }, opts);
    surface.addEventListener('pointerleave', inspect.leave, opts);
    channel.onchange = () => {
      closer();
      state.flip = channel.value === 'Flip G'; state.channel = state.flip || channel.value === 'RGB' ? 'RGBA' : channel.value;
      inspect.update(state, file); layout();
    };
    function flipbook() {
      const mode = setIconButton(button('', () => {
        const on = !flip.on;
        // Channels are read from the whole sheet, so the flipbook always shows the plain picture.
        if (on) { channel.value = 'RGB'; channel.onchange(); inspect.leave(); }
        zoom = 1; x = y = 0; flip.setOn(on);
      }), 'grid', $t('flipbook_play_sheet'));
      const note = setIconButton(button('', () => onNote(file, `[${flip.frame}f]`)), 'note', $t('effect_note_at_this_frame'));
      channel.after(mode); if (canAttach(file)) mode.after(note);
      const changed = () => {
        mode.setAttribute('aria-pressed', String(flip.on)); channel.disabled = flip.on; note.hidden = !flip.on; layout();
      };
      flip = mountFlipbook({el, button, sheet, img, file, overlay, changed: () => { if (flip) changed(); }});
      changed();
    }
    const sheetLike = canBeSheet(source, listeners.signal).catch(() => false);
    img.onload = async () => {
      layout(); inspect.update(state, file);
      if (whole) onImage(file, img.naturalWidth, img.naturalHeight);
      if (await sheetLike && !listeners.signal.aborted && !flip && img.naturalWidth) flipbook();
    };
    img.onerror = () => describe($t('could_not_load_the_image'));
    img.src = whole ? source : smaller(source, 1440);
    cleanup = () => { flip?.close(); img.onload = img.onerror = null; listeners.abort(); resize.disconnect(); inspect.clear(); surface.removeAttribute('tabindex'); };
  }
  function sound(file, start) {
    common(file);
    // Stepping from one sound to the next leaves the view, and so the keyboard, where it is.
    if (audio.element.parentNode !== surface) surface.replaceChildren(audio.element);
    audio.select(file, start); comparison.sync();
    tools.prepend(audio.transport, comparison.element);
    if (canAttach(file)) comparison.element.after(setIconButton(button('', () => onNote(file, audio.moment())), 'note', $t('sound_note_at_this_time')));
  }
  let captureSketch;
  function modelTools(file, blend, valid) {
    if (canAttach(file)) {
      captureSketch = async () => {
        if (sketch.disabled) return;
        sketch.disabled = true;
        try {
          const blob = await viewer.png({scale: 1, includeBackground: true, includeHelpers: true});
          if (valid()) openSketch(blob, file, '3d_sketch', $t('3d_sketch'));
        } catch (error) { if (valid()) notify(errorText(error), true); }
        finally { sketch.disabled = false; }
      };
      const sketch = setIconButton(button('', captureSketch, 'primary'), 'pencil', $t('sketch_from_this_angle'));
      tools.prepend(sketch);
    }
    if (blend && !afar) tools.prepend(blenderButton(blend));
  }
  function blenderButton(file) {
    const control = button('', () => action('blender', file.path), 'primary icon-label');
    control.append(hubIcon('external'), 'Blender');
    $prop(control, 'title', $t('open_in_blender'));
    return control;
  }
  async function show(file, folder, local, detail) {
    const control = file?.kind === 'audio' && tools.contains(document.activeElement) ? document.activeElement : null;
    stop(file?.kind === 'audio'); current = file;
    paintPictureNotes($('stage-picture-note'), file?.path);
    const id = ticket, valid = () => id === ticket, start = next?.path === file?.path ? next : null;
    if (!file) { describe(folder ? $t('files_3', {p1: catalogLabel(folder.name), p2: folder.file_count}) : $t('select_a_folder_or_file')); return; }
    frame.dataset.kind = file.kind;
    if (file.kind === 'image') { image(file); return; }
    if (file.kind === 'audio') { sound(file, Boolean(start)); if (control?.isConnected) control.focus({preventScroll: true}); return; }
    if (file.kind === 'video') {
      common(file); surface.classList.add('preview-content');
      video = showVideo(surface, file, {fileURL, notify, stopAudio: audio.close, bind, onplaying: on => onPlaying(file.path, on)});
      if (start) video.play();
      return;
    }
    if (file.kind === 'text') {
      common(file); surface.classList.add('preview-content'); cleanup = showText(surface, file, {api, copy}); return;
    }
    if (file.kind === 'blend') {
      tools.replaceChildren(blenderButton(file));
      const siblings = local?.path === file.folder ? local : await modelContext(file, local);
      if (!valid()) return;
      const sibling = siblings.files.find(item => item.path.slice(0, item.path.lastIndexOf('/')) === file.folder && /\.(fbx|glb)$/i.test(item.name));
      describe($t('preparing_blender_3d_preview_the_first_preview'));
      try {
        pendingViewer ??= import('./viewer.js').then(module => module.createViewer(fileURL)).catch(error => { pendingViewer = null; throw error; });
        const [engine, data] = await Promise.all([pendingViewer, detail.then(data => data ?? modelContext(file, local))]);
        if (!valid()) return;
        viewer = engine;
        tools.replaceChildren(); overlay.replaceChildren();
        surface.dataset.viewer = tools.dataset.viewer = overlay.dataset.viewer = '';
        const previewUrl = `/api/blend-preview?path=${encodeURIComponent(file.path)}&v=${encodeURIComponent(file.version)}`;
        await viewer.load(surface, tools, {...file, preview_url: previewUrl, preview_ext: '.glb'}, data, {
          overlay, expand, notify, bind, warning: warn, ready: stats => { if (valid()) onGeometry(file, stats); },
          onplaying: on => onPlaying(file.path, on),
        });
        if (valid()) {
          if (start) viewer.play(start.words);
          if (sibling) tools.prepend(button(sibling.name, () => jump(file.asset_id, sibling.path)));
          modelTools(file, file, valid);
        }
        return;
      } catch (error) {
        if (!valid()) return;
        viewer?.close(); tools.replaceChildren(); overlay.replaceChildren();
        delete surface.dataset.viewer; delete tools.dataset.viewer; delete overlay.dataset.viewer;
        common(file); warn(errorText(error));
        if (sibling) tools.prepend(button(sibling.name, () => jump(file.asset_id, sibling.path)));
        tools.prepend(blenderButton(file));
      }
      const {signal} = request = new AbortController();
      try {
        const response = await fetch(file.thumb_url, {signal});
        if (!valid()) return;
        if (response.status !== 200) { describe($t('could_not_create_a_3d_or_embedded')); return; }
        const img = el('img', 'blend-preview'); $prop(img, 'alt', file.name); img.src = file.thumb_url;
        surface.replaceChildren(img);
      } catch { if (valid()) describe($t('could_not_load_the_blender_preview')); }
      return;
    }
    if (file.kind === 'model' || file.kind === 'effect') {
      describe($t('opening_3d_preview'));
      try {
        pendingViewer ??= import('./viewer.js').then(module => module.createViewer(fileURL)).catch(error => { pendingViewer = null; throw error; });
        const [engine, data] = await Promise.all([pendingViewer, detail.then(data => data ?? modelContext(file, local))]);
        if (!valid()) return;
        viewer = engine;
        tools.replaceChildren(); overlay.replaceChildren();
        surface.dataset.viewer = tools.dataset.viewer = overlay.dataset.viewer = '';
        const source = data?.files.find(item => item.path === file.path);
        await viewer.load(surface, tools, {...file, dimensions: source?.dimensions}, data, {
          overlay, expand, notify, bind, warning: warn, ready: stats => { if (valid()) onGeometry(file, stats); },
          onplaying: on => onPlaying(file.path, on),
        });
        if (valid() && start) viewer.play(start.words);
        if (valid() && file.kind === 'effect') {
          modelTools(file, null, valid);
          if (canAttach(file)) tools.firstElementChild.after(setIconButton(button('', () => {
            const {frame, seconds} = viewer.moment();
            onNote(file, `[${seconds.toFixed(2)}s · ${frame}f]`);
          }), 'note', $t('effect_note_at_this_frame')));
        } else if (valid()) {
          const blend = data?.files?.find(item => item.kind === 'blend' && item.path.slice(0, item.path.lastIndexOf('/')) === file.folder)
            ?? data?.files?.find(item => item.kind === 'blend');
          modelTools(file, blend, valid);
        }
      } catch (error) {
        if (!valid()) return;
        viewer?.close(); tools.replaceChildren(); overlay.replaceChildren();
        describe($t('could_not_open_the_3d_preview')); warn(errorText(error));
      }
      return;
    }
    if (plugins.viewer(file)) {
      common(file); surface.replaceChildren();
      const data = await detail.catch(() => null);
      if (valid()) cleanup = plugins.view(surface, file, data, () => closeModal(true));
      return;
    }
    common(file, false);
    describe($t('this_file_does_not_support_previewing_in'));
  }
  window.addEventListener('pagehide', event => {
    if (!event.persisted) { stop(); pendingViewer?.then(engine => engine.dispose(), () => {}); }
  });
  const lens = () => imageView ?? (['model', 'blend', 'effect'].includes(current?.kind) ? viewer?.view : null);
  return {show, grow, closeModal, stop,
    // Where the open file is looked at from, to come back to it later.
    view: () => current && {path: current.path, value: lens()?.()},
    setView(place) { if (place?.value && place.path === current?.path) lens()?.(place.value); },
    // `show` plays this file once it is open. Returns the way to take that back.
    playNext(path, words) { const mine = next = {path, words}; return () => { if (next === mine) next = null; }; },
    // Plays the open file from its beginning; one of the `words` may name the model's clip.
    play(words) {
      if (current?.kind === 'audio') audio.select(current, true);
      else if (video) video.play();
      else viewer?.play(words);
    },
    pause() { audio.pause(); video?.pause(); viewer?.pause(); },
    video: () => video, viewer: () => viewer, flipbook: () => flip?.on ? flip : null, resetImage: () => resetImage?.(),
    sketch(path) {
      if (current?.path !== path || !captureSketch) return false;
      captureSketch(); return true;
    },
    modelActive: () => Boolean(overlay.querySelector('.axis-gizmo'))};
}
