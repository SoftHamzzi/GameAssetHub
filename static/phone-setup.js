/* "Install as an app" and "Use on a phone" in settings. The hub asks Tailscale on this PC what is missing;
   the address is added or removed only by the buttons here, and only from this PC. */
import {t as $t, text as $text, message, errorText} from './i18n.js';
import {qrPicture} from './qr.js';

const $ = id => document.getElementById(id);
const apple = /iPhone|iPad|Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1;
const installed = matchMedia('(display-mode: standalone)');

export function makePhoneSetup({el, button, api, jsonPost, copy}) {
  const install = $('app-install'), hint = $('app-install-hint'), dialog = $('phone-setup'), body = $('phone-setup-body');
  let prompt = null, request = 0;
  function paintInstall() {
    install.hidden = installed.matches || !prompt;
    hint.hidden = !install.hidden;
    $text(hint, installed.matches || navigator.standalone ? $t('app_installed') : apple ? $t('app_install_apple') : $t('app_install_menu'));
  }
  window.addEventListener('beforeinstallprompt', event => { event.preventDefault(); prompt = event; paintInstall(); });
  window.addEventListener('appinstalled', () => { prompt = null; paintInstall(); });
  installed.addEventListener('change', paintInstall);
  install.onclick = () => { const asked = prompt; prompt = null; asked.prompt(); paintInstall(); };
  paintInstall();
  navigator.serviceWorker?.register('/sw.js').catch(() => { /* It only explains a missing connection. */ });

  const p = (value, className) => el('p', className, value);
  function link(value, href) {
    const node = el('a', 'settings-link', value);
    node.href = href; node.target = '_blank'; node.rel = 'noopener noreferrer';
    return node;
  }
  function actions(...nodes) { const row = el('div', 'actions'); row.append(...nodes); return row; }
  function list(tag, ...rows) {
    const node = el(tag);
    node.append(...rows.map(row => { const item = el('li'); item.append(...[row].flat()); return item; }));
    return node;
  }
  const say = value => typeof value === 'string' ? value : message(value);

  function steps(found) {
    const {state, address, approved, problem, allow} = found;
    const trouble = problem ? [p(allow ? $t('phone_allow_https') : $t('phone_tailscale_said'), 'phone-problem'),
      allow ? link(allow, allow) : el('pre', '', say(problem))] : [];
    const again = button($t('phone_check_again'), () => read(), 'primary');
    if (state === 'on') {
      const open = `${address}/assethub/`, code = el('div', 'phone-code'), beside = el('div');
      beside.append(el('code', '', open), actions(button($t('phone_copy_address'), () => copy(open, $t('phone_address_copied')))), p($t('phone_first_visit'), 'section-info'));
      code.append(qrPicture(open, $t('phone_qr')), beside);
      return [...trouble,
        el('h3', '', $t('phone_step_tailscale')), p($t('phone_step_tailscale_text')), link($t('phone_get_tailscale'), 'https://tailscale.com/download'),
        el('h3', '', $t('phone_step_open')), code,
        el('h3', '', $t('phone_step_home')), list('ul', $t('phone_home_android'), $t('phone_home_apple')),
        p($t('phone_when_it_opens'), 'section-info'),
        actions(button($t('phone_turn_off'), () => read(false))), p(found.added ? $t('phone_turn_off_text') : $t('phone_not_ours'), 'section-info')];
    }
    // The approval outlives its address, so it can be taken back while that cannot be reached.
    const still = approved ? [p($t('phone_still_allowed', {p1: approved})), actions(button($t('phone_turn_off'), () => read(false)))] : [];
    if (state === 'ready') {
      const change = [];
      if (found.command) {
        const command = el('details'); command.append(el('summary', '', $t('phone_show_command')), el('pre', '', found.command));
        change.push(command);
      }
      return [...trouble, el('h3', '', $t('phone_ready')),
        list('ul', [found.command ? $t('phone_will_add') : $t('phone_will_use'), el('br'), el('code', '', address)],
          $t('phone_will_reach'), $t('phone_will_not'), ...found.command ? [$t('phone_certificate')] : []),
        ...change, actions(button($t('phone_turn_on'), () => read(true), 'primary')), ...still];
    }
    const [title, ...lines] = {
      missing: () => [$t('phone_missing'), p($t('phone_missing_text')), list('ol', [$t('phone_missing_pc'), el('br'), link($t('phone_get_tailscale'), 'https://tailscale.com/download')],
        $t('phone_missing_phone'), $t('phone_missing_back'))],
      stopped: () => [$t('phone_stopped'), p($t('phone_stopped_text'))],
      signed_out: () => [$t('phone_signed_out'), p($t('phone_signed_out_text')), ...found.login ? [link($t('phone_open_sign_in'), found.login)] : []],
      approval: () => [$t('phone_approval'), p($t('phone_approval_text')), link('login.tailscale.com', 'https://login.tailscale.com/admin/machines')],
      starting: () => [$t('phone_starting'), p($t('phone_starting_text'))],
      no_name: () => [$t('phone_no_name'), p($t('phone_no_name_text')), link('login.tailscale.com', 'https://login.tailscale.com/admin/dns')],
      full: () => [$t('phone_full'), p($t('phone_full_text'))],
    }[state]();
    return [...trouble, el('h3', '', title), ...lines, actions(again), ...still];
  }

  async function read(on) {
    const mine = ++request, show = (...nodes) => { if (mine === request) body.replaceChildren(p($t('phone_intro'), 'section-info'), ...nodes); };
    const status = p(on === undefined ? $t('phone_checking') : on ? $t('phone_turning_on') : $t('phone_turning_off'));
    status.role = 'status';
    show(status);
    try {
      show(...steps(await api('/api/phone', on === undefined ? undefined : {...jsonPost({on}), signal: AbortSignal.timeout(120000)})));
    } catch (error) { show(p(errorText(error), 'phone-problem'), actions(button($t('phone_check_again'), () => read()))); }
  }
  $('phone-open').onclick = () => { $('settings-menu').hidePopover(); dialog.showModal(); read(); };
  $('phone-setup-close').onclick = () => dialog.close();
}
