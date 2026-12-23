import {t as $t, text as $text, prop as $prop, attr as $attr, option as $option, message, joined, locale, errorText} from './i18n.js';
import {hubIcon, setIconButton} from './actions-menu.js';
import {pluginText} from './plugins.js';

const $ = id => document.getElementById(id);
const GUIDE = 'https://github.com/SoftHamzzi/GameAssetHub/blob/main/docs/plugins';
const abilities = {files: $t('plugin_permission_files'), tags: $t('plugin_permission_tags'),
  clipboard: $t('plugin_permission_clipboard'), download: $t('plugin_permission_download')};

export function makePluginSettings({el, button, plugins}) {
  const list = $('plugin-list'), feedback = $('plugin-feedback'), zip = $('plugin-zip'), form = $('plugin-create');
  const dialog = $('plugin-about'), dialogFeedback = $('plugin-about-feedback');
  let shown = null, dialogStamp, painted;

  function tell(text) {
    if (dialog.open) { $text(dialogFeedback, text); return; }
    $text(feedback, text); feedback.hidden = !text;
  }
  async function attempt(work, success) {
    tell('');
    try { const data = await work(); if (success) tell(success(data)); return data; }
    catch (error) { tell(errorText(error)); return null; }
  }

  // What the user agrees to. The hub's own words come first; the author's reason is quoted under them.
  function facts(row) {
    const box = el('div', 'plugin-facts'), {panel, viewer, actions, batch} = row.contributes;
    const lines = (title, items) => {
      const rows = el('ul'); rows.append(...items);
      box.append(el('strong', '', title), rows);
    };
    lines($t('plugin_adds'), [
      ...(panel ? [$t('plugin_adds_panel', {p1: pluginText(panel.title)})] : []),
      ...(viewer ? [$t('plugin_adds_viewer', {p1: viewer.extensions.join(' ')})] : []),
      ...actions.map(item => $t('plugin_adds_action', {p1: pluginText(item.label)})),
      ...batch.map(item => $t('plugin_adds_batch', {p1: pluginText(item.label)})),
    ].map(text => el('li', '', text)));
    lines($t('plugin_can'), [el('li', '', $t('plugin_always_sees')), ...Object.entries(row.permissions).map(([name, reason]) => {
      const item = el('li', '', abilities[name]);
      item.append(el('small', 'muted', $t('plugin_reason', {p1: pluginText(reason)})));
      return item;
    })]);
    box.append(el('p', 'section-info', $t('plugin_never')));
    return box;
  }

  function control(row, spec) {
    const id = `plugin-${row.id}-${spec.key}`, line = el('label', 'settings-row plugin-setting');
    line.htmlFor = id; line.append(el('span', '', pluginText(spec.label)));
    let input;
    if (spec.type === 'choice') {
      input = el('select');
      input.append(...spec.options.map(option => $option(option.value, pluginText(option.label))));
    } else {
      input = el('input'); input.type = {boolean: 'checkbox', number: 'number', text: 'text'}[spec.type];
      if (spec.type === 'number') for (const key of ['min', 'max', 'step']) input[key] = spec[key] ?? (key === 'step' ? 'any' : '');
      if (spec.type === 'text') input.maxLength = 200;
    }
    input.id = id;
    const show = value => { if (spec.type === 'boolean') input.checked = value; else input.value = value; };
    show(row.values[spec.key]);
    input.onchange = async () => {
      if (!input.reportValidity()) return;
      const value = spec.type === 'boolean' ? input.checked : spec.type === 'number' ? input.valueAsNumber : input.value;
      const data = await attempt(() => plugins.post('settings', {id: row.id, values: {[spec.key]: value}}));
      if (!data) show(plugins.state().rows.find(item => item.id === row.id)?.values?.[spec.key] ?? spec.default);
    };
    line.append(input);
    if (!spec.help) return [line];
    return [line, el('p', 'section-info settings-help', pluginText(spec.help))];
  }

  const canSwitch = (row, disabled) => row.state === 'on' || row.state !== 'blocked' && !disabled;
  const stateOf = (row, failure) => row.state === 'blocked' || failure ? $t('plugin_state_error') :
    row.state === 'changed' ? $t('plugin_state_changed') : row.state === 'off' ? $t('plugin_state_off') : '';

  async function turnOn(row) {
    const data = await attempt(() => plugins.post('enable', {id: row.id, fingerprint: row.fingerprint}));
    if (!data) plugins.refresh();
    return data;
  }

  // One row of fixed height. What does not fit is in its tooltip and in the dialog.
  function line(row, {disabled, failures}) {
    const box = el('article', 'plugin-row'), on = row.state === 'on', name = pluginText(row.name), failure = on && failures.get(row.id);
    box.dataset.plugin = row.id; box.dataset.state = row.state; box.toggleAttribute('data-failed', Boolean(failure));
    const head = el('div', 'plugin-name'), title = el('strong', '', name);
    title.id = `plugin-title-${row.id}`; $prop(title, 'title', name);
    head.append(title);
    if (row.version) head.append(el('small', 'muted', row.version));
    if (row.bundled) head.append(el('span', 'chip', $t('plugin_example')));
    const controls = el('div', 'plugin-controls'), toggle = el('input'), more = button($t('plugin_details'), () => open(row.id), 'plugin-more');
    $attr(more, 'aria-label', $t('plugin_details_of', {p1: name})); more.setAttribute('aria-haspopup', 'dialog');
    toggle.type = 'checkbox'; toggle.role = 'switch'; toggle.checked = on;
    toggle.disabled = !canSwitch(row, disabled);
    toggle.setAttribute('aria-labelledby', title.id);
    toggle.onchange = async () => {
      const wanted = toggle.checked;
      toggle.checked = on;
      if (wanted && !row.allowed) { open(row.id, true); return; }
      toggle.disabled = true;
      await (wanted ? turnOn(row) : attempt(() => plugins.post('disable', {id: row.id})));
      toggle.disabled = false;
    };
    controls.append(more, toggle);
    const text = row.state === 'blocked' ? message(row.error) : pluginText(row.description);
    const about = el('p', 'plugin-line section-info', text), state = el('span', 'plugin-state', stateOf(row, failure));
    $prop(about, 'title', text); $prop(state, 'title', failure || stateOf(row));
    box.append(head, controls, about, state);
    return box;
  }

  /* The dialog over the list: everything about one plugin, or the question before it is first turned on.
     It lies inside the settings popup, so closing it leaves the popup as it was. */
  function fill(row, failure) {
    const name = pluginText(row.name), body = $('plugin-about-body'), actions = $('plugin-about-actions');
    $text($('plugin-about-title'), shown.ask ? $t('plugin_turn_on_question', {p1: name}) : name);
    const problem = row.state === 'blocked' ? message(row.error) : row.state === 'changed' ? $t('plugin_changed_notice') : failure;
    body.replaceChildren(...(problem ? [el('p', 'banner', problem)] : []));
    actions.replaceChildren();
    if (row.state !== 'blocked') {
      body.append(el('p', '', pluginText(row.description)),
        el('small', 'muted', joined([row.version, $t('plugin_by', {p1: pluginText(row.author)})], ' · ')), facts(row));
      if (!shown.ask && row.settings.length) {
        const options = el('section', 'plugin-options');
        options.append(el('h3', '', $t('plugin_settings')), ...row.settings.flatMap(spec => control(row, spec)));
        body.append(options);
      }
    }
    if (shown.ask) {
      const allow = button($t('plugin_turn_on'), async () => {
        allow.disabled = true;
        if (await turnOn(row)) dialog.close(); else allow.disabled = false;
      }, 'primary');
      actions.append(allow, button($t('plugin_cancel'), () => dialog.close()));
    } else if (!row.bundled) {
      const remove = button('', async () => {
        if (!window.confirm(String($t('plugin_remove_confirm', {p1: name})))) return;
        if (!await attempt(() => plugins.post('remove', {id: row.id}))) return;
        dialog.close(); tell($t('plugin_removed', {p1: name}));
      }, 'icon-label');
      remove.append(hubIcon('trash'), el('span', '', $t('plugin_remove', {p1: name}))); actions.append(remove);
    }
  }
  function open(id, ask = false) {
    tell('');
    shown = {id, ask};
    paintDialog();
    dialog.showModal();
    $('plugin-about-body').scrollTop = 0;
    (ask ? $('plugin-about-actions').firstChild : $('plugin-about-close')).focus();
  }
  function paintDialog() {
    const {rows, failures} = plugins.state(), row = rows.find(item => item.id === shown.id);
    // Removed, or already allowed in another window.
    if (!row || shown.ask && row.state === 'on') { dialog.close(); return; }
    const stamp = JSON.stringify([shown, {...row, values: null}, String(failures.get(row.id) ?? '')]);
    if (dialog.open && stamp === dialogStamp) return;
    dialogStamp = stamp;
    const focused = dialog.open && $('plugin-about-actions').contains(document.activeElement);
    fill(row, row.state === 'on' && failures.get(row.id));
    if (focused) $('plugin-about-actions').firstChild?.focus();
  }
  $('plugin-about-close').onclick = () => dialog.close();
  dialog.onclose = () => {
    $text(dialogFeedback, '');
    if (shown) focusRow(shown.id, shown.ask);
    shown = null;
  };
  const focusRow = (id, onSwitch) =>
    list.querySelector(`[data-plugin="${CSS.escape(id)}"] ${onSwitch ? '[role=switch]' : '.plugin-more'}`)?.focus({preventScroll: true});

  function paint() {
    const state = plugins.state();
    // A changed setting is already in its own field; rebuilding the list would take the focus away.
    const stamp = JSON.stringify([state.disabled, state.rows.map(({values, ...row}) => row), [...state.failures].map(([id, text]) => [id, String(text)])]);
    if (stamp !== painted) {
      painted = stamp;
      $('plugins-disabled').hidden = !state.disabled;
      const held = document.activeElement.closest('#plugin-list .plugin-row')?.dataset.plugin;
      const onSwitch = document.activeElement.role === 'switch';
      list.replaceChildren(...state.rows.map(row => line(row, state)));
      if (held) focusRow(held, onSwitch);
    }
    if (shown) paintDialog();
  }

  setIconButton($('plugins-reload'), 'refresh', $t('plugins_reload'));
  $('plugins-reload').onclick = () => attempt(() => plugins.refresh({again: true}));
  $('plugin-install').prepend(hubIcon('upload'));
  $('plugins-open').prepend(hubIcon('folderOpen'));
  $('plugins-open').onclick = () => attempt(() => plugins.openFolder());
  $('plugin-install').onclick = () => zip.click();
  zip.onchange = async () => {
    const [file] = zip.files; zip.value = '';
    if (!file) return;
    await attempt(async () => {
      try { return await plugins.install(file, false); }
      catch (error) {
        if (error.id !== 'plugin_already_installed' || !window.confirm(String($t('plugin_replace_confirm')))) throw error;
        return plugins.install(file, true);
      }
    }, data => $t('plugin_installed', {p1: pluginText(data.plugins.find(row => row.id === data.id).name)}));
  };
  form.onsubmit = async event => {
    event.preventDefault();
    const data = await attempt(() => plugins.post('template', {id: $('plugin-new-id').value.trim(), name: $('plugin-new-name').value.trim()}),
      result => $t('plugin_created', {p1: result.path}));
    if (data) { form.reset(); $('plugin-new').open = false; }
  };
  const guide = $('plugin-guide');
  const link = () => { guide.href = GUIDE + (locale().startsWith('ko') ? '.ko.md' : '.md'); };
  link(); window.addEventListener('hub-languagechange', link);
  $('settings-menu').addEventListener('toggle', event => {
    if (event.newState === 'open') attempt(() => plugins.refresh());
    else { dialog.close(); tell(''); }
  });
  plugins.onChange(() => paint());
}
