import {t as $t, text as $text, prop as $prop, attr as $attr, catalogLabel, errorText} from './i18n.js';
import {showVideo} from './review-media.js';
import {showText} from './media-text.js';
import {imageInspection} from './image-inspect.js';
import {hubIcon, setIconButton} from './actions-menu.js';

const $ = id => document.getElementById(id);

export function makeStage({el, button, api, fileURL, notify, copy, bind, audio, openImage, openSketch, canAttach, compare, candidates, action, jump, modelContext, onGeometry, onImage}) {
  const surface = $('stage-surface'), tools = $('stage-tools'), overlay = $('stage-overlay'), warning = $('stage-warning');
  const frame = $('stage-frame'), modal = $('model-dialog'), home = $('stage-home');
  const audioAnchor = document.createComment('comparison-deck'); audio.element.before(audioAnchor);
  let current, ticket = 0, viewer, pendingViewer, video, cleanup, request, toggle, resetImage;
  const comparison = compare(() => current?.kind === 'image' ? current : null, candidates);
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
    if (!current) return;
    if (modal.open) { closeModal(true); return; }
    toggle = control; $text($('model-title'), current.name); $('model-stage').append(frame); modal.showModal();
  }
  $('model-close').onclick = () => closeModal(true);
  modal.oncancel = event => { event.preventDefault(); closeModal(true); };
  function stop(keepAudio = false) {
    ticket++; request?.abort(); request = null;
    closeModal(); viewer?.close(); video?.close(); video = null; cleanup?.(); cleanup = resetImage = null;
    if (!keepAudio) audio.close();
    audioAnchor.after(audio.element);
    tools.replaceChildren(); overlay.replaceChildren(); warn(''); captureSketch = null;
    delete surface.dataset.viewer; delete tools.dataset.viewer; delete overlay.dataset.viewer;
    surface.className = 'preview'; frame.dataset.kind = '';
  }
  function grow() {
    if (!current) return;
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
    const sketch = setIconButton(button('', () => openImage(file, true), 'primary'), 'pencil', $t('sketch'));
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
    function layout() {
      if (!img.naturalWidth || !surface.clientWidth || !surface.clientHeight) return;
      const unit = Math.min((surface.clientWidth - 24) / img.naturalWidth, (surface.clientHeight - 24) / img.naturalHeight, 1);
      scale = Math.max(.01, unit) * zoom;
      Object.assign(sheet.style, {width: `${img.naturalWidth}px`, height: `${img.naturalHeight}px`,
        transform: `translate(calc(-50% + ${x}px),calc(-50% + ${y}px)) scale(${scale})`});
      inspect.zoom(scale, false);
      fit.setAttribute('aria-pressed', String(zoom === 1 && x === 0 && y === 0));
      $text(zoomReadout, `${Number((scale * 100).toPrecision(3))}%`);
    }
    resetImage = () => { zoom = 1; x = y = 0; layout(); };
    const resize = new ResizeObserver(layout); resize.observe(surface);
    const listeners = new AbortController(), opts = {signal: listeners.signal};
    surface.addEventListener('wheel', event => {
      event.preventDefault();
      const bounds = surface.getBoundingClientRect(), px = event.clientX - bounds.left - bounds.width / 2, py = event.clientY - bounds.top - bounds.height / 2;
      const next = Math.max(.25, Math.min(24, zoom * Math.exp(-event.deltaY * .0015)));
      x = px - (px - x) * next / zoom; y = py - (py - y) * next / zoom; zoom = next; layout();
    }, {...opts, passive: false});
    surface.addEventListener('pointerdown', event => {
      if (event.button !== 0) return;
      surface.setPointerCapture(event.pointerId); pan = [event.clientX - x, event.clientY - y];
    }, opts);
    surface.addEventListener('pointermove', event => {
      if (pan) { x = event.clientX - pan[0]; y = event.clientY - pan[1]; layout(); }
      else inspect.hover(event, scale, false);
    }, opts);
    surface.addEventListener('lostpointercapture', () => { pan = null; }, opts);
    surface.addEventListener('pointerleave', inspect.leave, opts);
    channel.onchange = () => {
      state.flip = channel.value === 'Flip G'; state.channel = state.flip || channel.value === 'RGB' ? 'RGBA' : channel.value;
      inspect.update(state, file); layout();
    };
    img.onload = () => { layout(); inspect.update(state, file); onImage(file, img.naturalWidth, img.naturalHeight); };
    img.onerror = () => describe($t('could_not_load_the_image'));
    img.src = file.media_url ?? fileURL(file.path, file.version);
    cleanup = () => { img.onload = img.onerror = null; listeners.abort(); resize.disconnect(); inspect.clear(); surface.removeAttribute('tabindex'); };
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
    if (blend) tools.prepend(blenderButton(blend));
  }
  function blenderButton(file) {
    const control = button('', () => action('blender', file.path), 'primary icon-label');
    control.append(hubIcon('external'), 'Blender');
    $prop(control, 'title', $t('open_in_blender'));
    return control;
  }
  async function show(file, folder, local, detail) {
    stop(file?.kind === 'audio'); current = file;
    const id = ticket, valid = () => id === ticket;
    if (!file) { describe(folder ? $t('files_3', {p1: catalogLabel(folder.name), p2: folder.file_count}) : $t('select_a_folder_or_file')); return; }
    frame.dataset.kind = file.kind;
    if (file.kind === 'image') { image(file); return; }
    if (file.kind === 'audio') {
      common(file); surface.replaceChildren(audio.element); audio.select(file);
      tools.prepend(button($t('comparison_deck_a'), () => audio.assign('a', file)), button($t('comparison_deck_b'), () => audio.assign('b', file))); return;
    }
    if (file.kind === 'video') {
      common(file); surface.classList.add('preview-content');
      video = showVideo(surface, file, {fileURL, notify, stopAudio: audio.close, bind}); return;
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
        });
        if (valid()) {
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
    if (file.kind === 'model') {
      describe($t('opening_3d_preview'));
      try {
        pendingViewer ??= import('./viewer.js').then(module => module.createViewer(fileURL)).catch(error => { pendingViewer = null; throw error; });
        const [engine, data] = await Promise.all([pendingViewer, detail.then(data => data ?? modelContext(file, local))]);
        if (!valid()) return;
        viewer = engine;
        tools.replaceChildren(); overlay.replaceChildren();
        surface.dataset.viewer = tools.dataset.viewer = overlay.dataset.viewer = '';
        const source = data.files.find(item => item.path === file.path);
        await viewer.load(surface, tools, {...file, dimensions: source?.dimensions}, data, {
          overlay, expand, notify, bind, warning: warn, ready: stats => { if (valid()) onGeometry(file, stats); },
        });
        if (valid()) {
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
    common(file, false);
    describe($t('this_file_does_not_support_previewing_in'));
  }
  window.addEventListener('pagehide', event => {
    if (!event.persisted) { stop(); pendingViewer?.then(engine => engine.dispose(), () => {}); }
  });
  return {show, grow, closeModal, stop, video: () => video, viewer: () => viewer, resetImage: () => resetImage?.(),
    sketch(path) {
      if (current?.path !== path || !captureSketch) return false;
      captureSketch(); return true;
    },
    modelActive: () => Boolean(overlay.querySelector('.axis-gizmo'))};
}
