import {showVideo} from './review-media.js';
import {showText} from './media-text.js';
import {imageInspection} from './image-inspect.js';
import {imageCrop} from './image-crop.js';

const $ = id => document.getElementById(id);

export function makeStage({el, button, api, fileURL, notify, copy, bind, audio, openImage, openSketch, canAttach, pinImage, action, jump, modelContext, onGeometry, onImage}) {
  const surface = $('stage-surface'), tools = $('stage-tools'), overlay = $('stage-overlay'), warning = $('stage-warning');
  const frame = $('stage-frame'), modal = $('model-dialog'), home = $('stage-home');
  const audioAnchor = document.createComment('comparison-deck'); audio.element.before(audioAnchor);
  let current, ticket = 0, viewer, pendingViewer, video, cleanup, request, toggle, resetImage;
  function describe(message) { surface.replaceChildren(el('p', 'preview-message', message)); }
  function warn(message) { warning.textContent = message; warning.hidden = !message; }
  function closeModal(focus = false) {
    if (!modal.open) return;
    home.append(frame); viewer?.turntable(false); modal.close();
    if (focus) toggle?.focus();
    toggle = null;
  }
  function expand(control) {
    if (!current) return;
    if (modal.open) { closeModal(true); return; }
    toggle = control; $('model-title').textContent = current.name; $('model-stage').append(frame); modal.showModal();
  }
  $('model-close').onclick = () => closeModal(true);
  modal.oncancel = event => { event.preventDefault(); closeModal(true); };
  function stop(keepAudio = false) {
    ticket++; request?.abort(); request = null;
    closeModal(); viewer?.close(); video?.close(); video = null; cleanup?.(); cleanup = resetImage = null;
    if (!keepAudio) audio.close();
    audioAnchor.after(audio.element);
    tools.replaceChildren(); overlay.replaceChildren(); warn('');
    delete surface.dataset.viewer; delete tools.dataset.viewer; delete overlay.dataset.viewer;
    surface.className = 'preview'; frame.dataset.kind = '';
  }
  function grow() {
    if (!current) return;
    if (current.kind === 'image') openImage(current);
    else expand(overlay.querySelector('[data-expand-model], [data-action=large]'));
  }
  function common(file, withExpand = true) {
    const actions = el('div', 'overlay-buttons'); overlay.append(actions);
    if (withExpand) {
      const enlarge = button('⛶'); enlarge.title = '크게 보기 (F)'; enlarge.setAttribute('aria-label', '크게 보기');
      bind(enlarge, 'large', {expand: grow}); actions.append(enlarge);
    }
    if (file.ext) tools.append(el('span', 'format-pill', file.ext.toUpperCase()));
    return actions;
  }
  function image(file) {
    common(file);
    const draw = button('✎ 그리기', () => openImage(file, true), 'primary');
    const channel = el('select'); channel.setAttribute('aria-label', '이미지 채널');
    channel.append(...['RGB', 'R', 'G', 'B', 'A', 'Flip G'].map(value => new Option(value)));
    const compare = el('select'); compare.setAttribute('aria-label', '비교 핀');
    compare.append(new Option('비교 핀', ''), new Option('A 이미지 지정', '0'), new Option('B 이미지 지정', '1'));
    compare.onchange = () => { if (compare.value) pinImage(Number(compare.value), file); compare.value = ''; };
    const fit = button('맞춤', () => resetImage?.());
    tools.prepend(draw, channel, fit, compare);
    surface.classList.add('image-surface'); surface.tabIndex = 0;
    const sheet = el('div', 'inspect-sheet'), img = el('img'); img.alt = file.name; img.draggable = false;
    const info = el('small', 'image-stage-info'), pixel = el('small', 'image-stage-info');
    tools.insertBefore(info, tools.lastChild); overlay.append(pixel);
    sheet.append(img); surface.replaceChildren(sheet);
    const inspect = imageInspection(sheet, img, info, pixel);
    const state = {channel: 'RGBA', solid: false, tiles: false, brightness: 100, contrast: 100};
    let zoom = 1, x = 0, y = 0, scale = 1, pan;
    function layout() {
      if (!img.naturalWidth || !surface.clientWidth || !surface.clientHeight) return;
      const unit = Math.min((surface.clientWidth - 24) / img.naturalWidth, (surface.clientHeight - 24) / img.naturalHeight, 1);
      scale = Math.max(.01, unit) * zoom;
      Object.assign(sheet.style, {width: `${img.naturalWidth}px`, height: `${img.naturalHeight}px`,
        transform: `translate(calc(-50% + ${x}px),calc(-50% + ${y}px)) scale(${scale})`});
      inspect.zoom(scale, false);
    }
    resetImage = () => { zoom = 1; x = y = 0; layout(); };
    const resize = new ResizeObserver(layout); resize.observe(surface);
    const listeners = new AbortController(), opts = {signal: listeners.signal};
    const select = button('✂ 영역 따서 스케치'), capture = button('현재 화면 따기');
    if (canAttach(file)) draw.after(select, capture);
    const crop = imageCrop({view: surface, image: img, select, capture, signal: listeners.signal,
      layers: () => inspect.captureLayers(state), ready: () => Boolean(img.naturalWidth && !pan),
      receive: (blob, cropped) => openSketch(blob, file, 'image_markup', cropped ? '영역 스케치' : '현재 화면 스케치'),
      error: text => notify(text, true)});
    crop.refresh();
    surface.addEventListener('wheel', event => {
      event.preventDefault();
      const bounds = surface.getBoundingClientRect(), px = event.clientX - bounds.left - bounds.width / 2, py = event.clientY - bounds.top - bounds.height / 2;
      const next = Math.max(.25, Math.min(24, zoom * Math.exp(-event.deltaY * .0015)));
      x = px - (px - x) * next / zoom; y = py - (py - y) * next / zoom; zoom = next; layout();
    }, {...opts, passive: false});
    surface.addEventListener('pointerdown', event => {
      if (event.button !== 0) return;
      surface.setPointerCapture(event.pointerId); pan = [event.clientX - x, event.clientY - y]; crop.refresh();
    }, opts);
    surface.addEventListener('pointermove', event => {
      if (pan) { x = event.clientX - pan[0]; y = event.clientY - pan[1]; layout(); }
      else inspect.hover(event, scale, false);
    }, opts);
    surface.addEventListener('lostpointercapture', () => { pan = null; crop.refresh(); }, opts);
    surface.addEventListener('pointerleave', inspect.leave, opts);
    channel.onchange = () => {
      state.flip = channel.value === 'Flip G'; state.channel = state.flip || channel.value === 'RGB' ? 'RGBA' : channel.value;
      inspect.update(state, file); layout();
    };
    img.onload = () => { layout(); inspect.update(state, file); crop.refresh(); onImage(file, img.naturalWidth, img.naturalHeight); };
    img.onerror = () => describe('이미지를 읽을 수 없습니다.');
    img.src = file.media_url ?? fileURL(file.path, file.version);
    cleanup = () => { img.onload = img.onerror = null; crop.reset(); listeners.abort(); resize.disconnect(); inspect.clear(); surface.removeAttribute('tabindex'); };
  }
  function modelTools(file, blend, valid) {
    if (canAttach(file)) {
      const sketch = button('✎ 이 각도 스케치', async () => {
        sketch.disabled = true;
        try {
          const blob = await viewer.png({scale: 1, includeBackground: true, includeHelpers: true});
          if (valid()) openSketch(blob, file, '3d_sketch', '3D 스케치');
        } catch (error) { if (valid()) notify(error.message, true); }
        finally { sketch.disabled = false; }
      }, 'primary');
      tools.prepend(sketch);
    }
    if (blend) tools.prepend(button('Blender에서 열기', () => action('blender', blend.path), 'primary'));
  }
  async function show(file, folder, local, detail) {
    stop(file?.kind === 'audio'); current = file;
    const id = ticket, valid = () => id === ticket;
    if (!file) { describe(folder ? `${folder.name} · ${folder.file_count} 파일` : '폴더나 파일을 선택하세요.'); return; }
    frame.dataset.kind = file.kind;
    if (file.kind === 'image') { image(file); return; }
    if (file.kind === 'audio') {
      common(file); surface.replaceChildren(audio.element); audio.select(file);
      tools.prepend(button('비교 데크 A', () => audio.assign('a', file)), button('비교 데크 B', () => audio.assign('b', file))); return;
    }
    if (file.kind === 'video') {
      common(file); surface.classList.add('preview-content');
      video = showVideo(surface, file, {fileURL, notify, stopAudio: audio.close, bind}); return;
    }
    if (file.kind === 'text') {
      common(file); surface.classList.add('preview-content'); cleanup = showText(surface, file, {api, fileURL, copy}); return;
    }
    if (file.kind === 'blend') {
      tools.replaceChildren(button('Blender에서 열기', () => action('blender', file.path), 'primary'));
      const siblings = local?.path === file.folder ? local : await modelContext(file, local);
      if (!valid()) return;
      const sibling = siblings.files.find(item => item.path.slice(0, item.path.lastIndexOf('/')) === file.folder && /\.(fbx|glb)$/i.test(item.name));
      describe('Blender 3D 미리보기를 준비하고 있습니다… (첫 열기는 약 2초 걸립니다)');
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
      } catch {
        if (!valid()) return;
        viewer?.close(); tools.replaceChildren(); overlay.replaceChildren();
        delete surface.dataset.viewer; delete tools.dataset.viewer; delete overlay.dataset.viewer;
        common(file);
        if (sibling) tools.prepend(button(sibling.name, () => jump(file.asset_id, sibling.path)));
        tools.prepend(button('Blender에서 열기', () => action('blender', file.path), 'primary'));
      }
      const {signal} = request = new AbortController();
      try {
        const response = await fetch(file.thumb_url, {signal});
        if (!valid()) return;
        if (response.status !== 200) { describe('3D/내장 미리보기를 만들지 못했습니다. Blender에서 원본을 확인하세요.'); return; }
        const img = el('img', 'blend-preview'); img.alt = file.name; img.src = file.thumb_url;
        surface.replaceChildren(img);
      } catch { if (valid()) describe('Blender 미리보기를 읽을 수 없습니다.'); }
      return;
    }
    if (file.kind === 'model') {
      describe('3D 미리보기를 여는 중…');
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
        describe('3D 미리보기를 열 수 없습니다.'); warn(error.message);
      }
      return;
    }
    common(file, false);
    describe('이 파일은 브라우저 미리보기를 지원하지 않습니다.');
    if (file.media_url) {
      const download = el('a', 'button quiet', '다운로드'); download.href = fileURL(file.path) + '?download=1'; tools.prepend(download);
    }
  }
  window.addEventListener('pagehide', event => {
    if (!event.persisted) { stop(); pendingViewer?.then(engine => engine.dispose(), () => {}); }
  });
  return {show, grow, modal, closeModal, stop, video: () => video, viewer: () => viewer, resetImage: () => resetImage?.(),
    modelActive: () => Boolean(overlay.querySelector('[data-expand-model]'))};
}
