// The hub runs this file in a closed frame. document.body is all yours.
// After you change a file: Settings > Plugins > Reload plugins, then turn the plugin on again.
export default {
  // Runs each time a file is opened, because plugin.json asks for a "panel".
  panel(hub, context) {
    const file = context.files.find(item => item.path === context.file);
    const divide = {KB: 1024, MB: 1024 ** 2}[hub.settings.unit];

    const size = document.createElement('p');
    size.textContent = `${file.name}: ${(file.size / divide).toFixed(1)} ${hub.settings.unit}`;

    const group = document.createElement('p');
    group.className = 'muted';
    group.textContent = `Files in this group: ${context.files.length}`;

    const copy = document.createElement('button');
    copy.textContent = 'Copy path';
    copy.onclick = () => hub.copy(file.path);

    document.body.append(size, group, copy);
  },
};
