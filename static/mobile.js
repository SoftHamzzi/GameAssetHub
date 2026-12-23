/* The phone and tablet side of the page. A phone shows one panel at a time; a tablet shows a list beside what is open.
   Every panel, folder and sheet that opens is an entry in the browser's history, so the back button and the back swipe
   undo the last step instead of leaving the app. On a PC nothing here acts. */
import {t as $t, text as $text} from './i18n.js';
import {setIconButton, hubIcon} from './actions-menu.js';
import {phone, touch} from './touch.js';

const $ = id => document.getElementById(id);
const root = document.documentElement, workspace = $('workspace');

export function makeMobile({browser, delivery, reviewing}) {
  const nav = $('touch-nav'), title = $('touch-title'), back = $('touch-back');
  if (touch.matches) {
    // Within reach of the thumb: where deliveries go stays with the requests, and the view switch with the search.
    document.querySelector('.review-list-foot').prepend(document.querySelector('.ai-connection'));
    $('catalog-sort').after($('view-modes'));
  }
  // A reload keeps the panel it was on.
  const before = touch.matches && history.state?.screen ? history.state : null;
  let screen = before?.screen ?? 'files', detail = Boolean(before?.detail && phone.matches), applying = false, caption = '';
  if (before?.sheet) history.replaceState({...before, sheet: undefined}, '', location.href);
  setIconButton(back, 'arrowLeft', $t('back'));
  for (const [node, icon] of [[nav.children[0], 'inbox'], [nav.children[1], 'grid'], [nav.children[2], 'folder']]) node.prepend(hubIcon(icon));

  const place = () => {
    const {path, recent, searchScope} = browser.current() ?? {};
    return {path, recent, searchScope};
  };
  const samePlace = (a, b) => a?.path === b?.path && a?.recent === b?.recent && a?.searchScope === b?.searchScope;
  const entry = sheet => ({screen, detail, place: place(), sheet});
  function record(push, sheet) {
    if (touch.matches && !applying) history[push ? 'pushState' : 'replaceState'](entry(sheet), '', location.href);
  }
  function paint() {
    root.dataset.screen = screen;
    root.toggleAttribute('data-detail', detail);
    for (const node of nav.children) node.setAttribute('aria-current', String(node.dataset.screen === screen));
    $text(title, detail ? caption : screen === 'review' ? $t('review_requests') : $t('folders'));
    showPlace();
  }
  // The open folder is at the end of its path, which can be longer than the screen.
  function showPlace() {
    const path = document.querySelector('.breadcrumb');
    if (touch.matches) path.scrollLeft = path.scrollWidth;
  }
  function go(nextScreen, nextDetail) {
    nextDetail &&= phone.matches;
    if (nextScreen === screen && nextDetail === detail) return;
    screen = nextScreen; detail = nextDetail;
    if (!detail) delete workspace.dataset.big;
    paint(); record(true);
  }

  back.onclick = () => history.back();
  for (const node of nav.children) node.onclick = () => {
    if (node.dataset.screen === screen || delivery.working()) return;
    if (node.dataset.screen === 'review') { $('pending').click(); return; }
    go(node.dataset.screen, false);
    if (reviewing()) delivery.close(false);
  };
  for (const list of [$('inbox-cards'), $('pending-cards')]) list.addEventListener('click', event => {
    if (event.target.closest('.queue-open')) go('review', true);
  });

  // The folder that is already open needs no reading, only its panel.
  $('categories').addEventListener('click', event => {
    if (event.target.closest('.tree-choice')?.dataset.path === browser.current()?.path) go('files', false);
  });

  /* Dialogs and menus. What is open decides, not the event that opened it, so closing by any way keeps the history right. */
  const popups = '#settings-menu, #filter-menu, #library-menu', silent = '#build-notice, #hub-update-progress';
  function sheets() {
    const open = [...document.querySelectorAll(`dialog[open]:not(${silent}), .asset-menu:not([hidden]), :is(${popups}):popover-open`)];
    return 'big' in workspace.dataset ? [workspace, ...open] : open;
  }
  function closeSheet(node) {
    if (node === workspace) delete workspace.dataset.big;
    else if (node.matches('.asset-menu')) document.body.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true}));
    else if (node.matches('dialog')) { if (node.dispatchEvent(new Event('cancel', {cancelable: true})) && node.open) node.close(); }
    else node.hidePopover();
  }
  function noteSheet() {
    if (!touch.matches) return;
    const top = sheets().at(-1), known = history.state?.sheet;
    if (top && known !== top.id) record(!known, top.id || 'menu');
    else if (!top && known) history.back();
  }
  const watcher = new MutationObserver(noteSheet);
  for (const dialog of document.querySelectorAll(`dialog:not(${silent})`)) watcher.observe(dialog, {attributes: true, attributeFilter: ['open']});
  const menu = document.querySelector('.asset-menu');
  menu.id ||= 'asset-menu';
  watcher.observe(menu, {attributes: true, attributeFilter: ['hidden']});
  watcher.observe(workspace, {attributes: true, attributeFilter: ['data-big']});
  for (const popup of document.querySelectorAll(popups)) popup.addEventListener('toggle', noteSheet);

  window.addEventListener('popstate', ({state}) => {
    if (!touch.matches || !state?.screen) return;
    applying = true;
    try {
      const open = sheets().at(-1);
      if (open && open.id !== state.sheet) closeSheet(open);
      screen = state.screen; detail = state.detail && phone.matches; paint();
      if (screen === 'review') {
        if (!reviewing()) delivery.open('inbox', decodeURIComponent(location.hash.match(/^#inbox=(.+)/)?.[1] ?? '') || null);
      } else {
        if (reviewing()) delivery.close(detail);
        if (state.place.path !== undefined && !samePlace(state.place, place())) browser.travel(state.place);
      }
    } finally { applying = false; }
    // A drawing with unsaved strokes asks first and can stay open.
    noteSheet();
  });

  /* The keyboard covers the page, so the page ends above it. A focused field alone is no keyboard: Android's Back closes it
     and leaves the focus. Neither is a covered page alone: coming back from another app the two heights change one by one. */
  function makeRoom() {
    const {height, scale, offsetTop} = visualViewport, field = document.activeElement;
    const covered = touch.matches && scale < 1.05 && field?.matches('textarea, input:not([type=checkbox], [type=radio], [type=range], [type=file])') ?
      Math.round(innerHeight - height - offsetTop) : 0;
    root.style.setProperty('--keyboard', `${covered > 120 ? covered : 0}px`);
    if (root.toggleAttribute('data-typing', covered > 120)) field.scrollIntoView({block: 'nearest'});
  }
  visualViewport.addEventListener('resize', makeRoom);
  for (const change of ['resize', 'pageshow', 'focusin', 'focusout']) window.addEventListener(change, () => requestAnimationFrame(makeRoom));
  document.addEventListener('visibilitychange', () => requestAnimationFrame(makeRoom));
  function settle() {
    if (!phone.matches && detail) { detail = false; delete workspace.dataset.big; record(false); }
    paint();
  }
  phone.addEventListener('change', settle);
  touch.addEventListener('change', settle);
  paint();

  return {
    /* The page has opened. A link to a place, file or request goes straight to it; otherwise a phone or tablet starts with
       the requests that wait, if there are any. */
    arrive({file, folder, request}) {
      if (before || !touch.matches) return;
      if (request) go('review', true);
      else if (file) go('files', true);
      else if (!folder && screen === 'files' && !$('touch-badge').hidden) $('pending').click();
    },
    // On a phone the open file is a panel of its own.
    openFile: () => go('files', true),
    // Whether something chosen by the page alone may load: on a phone only what is on screen does.
    shows: () => detail || !phone.matches,
    entered() { if (screen !== 'review') go('review', false); },
    left() { if (screen === 'review') go('files', false); },
    emptied() { if (detail && !applying) history.back(); },
    travelled() {
      showPlace();
      if (applying || samePlace(history.state?.place, place())) return;
      if (screen === 'folders') { screen = 'files'; paint(); }
      record(Boolean(history.state?.screen) && !detail);
    },
    caption(value) { caption = value; if (detail) $text(title, caption); },
    // The stage takes the whole screen of a phone, with the same picture, sound or model still open.
    enlarge() {
      if (!phone.matches) return false;
      if ('big' in workspace.dataset) history.back(); else workspace.dataset.big = '';
      return true;
    },
  };
}
