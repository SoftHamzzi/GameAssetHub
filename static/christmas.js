// Christmas theme: the falling snow and its switch. The look itself is in theme-christmas.css.
const root = document.documentElement, toggle = document.getElementById('snow-falling');
const key = 'asset-hub-snow';
const layer = document.createElement('div');
layer.className = 'snow';
layer.setAttribute('aria-hidden', 'true');
for (let index = 0; index < 22; index++) {
  const flake = layer.appendChild(document.createElement('i'));
  const seconds = 16 + (index * 7) % 15;
  for (const [name, value] of Object.entries({'--x': `${(index * 37 + 3) % 100}%`, '--size': `${2 + index % 3}px`,
    '--time': `${seconds}s`, '--delay': `-${(index * 13) % seconds}s`, '--drift': `${(index * 29) % 81 - 40}px`})) {
    flake.style.setProperty(name, value);
  }
}
function sync() {
  toggle.disabled = root.dataset.theme !== 'christmas';
  const falling = root.dataset.theme === 'christmas' && toggle.checked;
  if (falling !== layer.isConnected) falling ? document.body.append(layer) : layer.remove();
}
try { toggle.checked = localStorage.getItem(key) !== 'off'; } catch { toggle.checked = true; }
toggle.onchange = () => {
  try { localStorage.setItem(key, toggle.checked ? 'on' : 'off'); } catch { /* The switch still works for this page. */ }
  sync();
};
new MutationObserver(sync).observe(root, {attributes: true, attributeFilter: ['data-theme']});
document.addEventListener('visibilitychange', () => root.toggleAttribute('data-away', document.hidden));
sync();
