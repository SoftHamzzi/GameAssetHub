# Plugins

[한국어](plugins.ko.md)

A plugin is a small folder with a `plugin.json` and a JavaScript file. It can add a panel to the Info tab, an action to a file's menu, an action for selected files, or a preview for a file type the hub cannot show. No build step, no packages, no server code.

## Use a plugin

Everything is in **Settings → Plugins**.

1. Press **Install from ZIP**, or put the plugin's folder into the folder that **Open plugins folder** shows (`plugins/` in the state directory) and press **Reload plugins**.
2. Press the switch. A dialog shows what the plugin adds and what it can do. Press **Allow and turn on**.
3. **Details** shows the same facts later, with the plugin's own options and **Remove**.

A plugin is off until you allow it. The hub remembers the exact files you allowed: if one of them changes, the plugin is off again until you look at it once more. A plugin you turned off yourself turns on again without the question while its files are the same. **Remove** moves the folder to `plugins/.removed/`; delete that folder yourself when you no longer need it.

Two examples come with the hub, turned off:

- **Texture Check** shows whether a texture is too large, not a power of two, or named without your prefix. It has a panel, a menu action and an action for selected files that can tag the problems.
- **Aseprite Preview** shows and plays `.aseprite` and `.ase` files and saves a PNG sprite sheet.

If a plugin freezes the page, start the hub with `--no-plugins`. Nothing is loaded, and you can turn the plugin off or remove it in Settings.

## Make one in five minutes

1. Open **Settings → Plugins → Make your own plugin**. Enter an ID such as `my-plugin` and a name, then press **Create starter files**. The hub shows the new folder's path.
2. Turn the plugin on in the list, then open any file. The Info tab now has a panel with the file's size and a **Copy path** button.
3. Open `main.js` in the new folder and replace the first paragraph:

   ```js
   size.textContent = file.size > 10 * 1024 ** 2 ? 'This file is large.' : 'This file is fine.';
   ```

4. Press **Reload plugins**. The plugin changed, so the hub asks again. Turn it on and look at the panel.
5. To share it, compress the folder to a ZIP. Others install it with **Install from ZIP**.

If something goes wrong, the message appears where the plugin would be and on its row in Settings. The browser's developer tools show `console.log` output too.

## plugin.json

```json
{
  "id": "my-plugin",
  "name": {"en": "My plugin", "ko": "내 플러그인"},
  "version": "1.0.0",
  "api_version": 1,
  "min_hub_version": "1.2.2",
  "author": "You",
  "description": "What it does, in one sentence.",
  "entry": "main.js",
  "permissions": {"files": "Reads the image size."},
  "contributes": {"panel": {"title": "My plugin", "extensions": [".png"]}},
  "settings": []
}
```

Every field is required except `permissions` and `settings`. A field the hub does not know is an error, so a typing mistake is named instead of ignored.

| Field | Value |
| --- | --- |
| `id` | 2 to 48 lowercase letters, numbers and hyphens. The folder has the same name. |
| `name`, `author`, `description` | Text. Up to 64, 64 and 300 characters. |
| `version`, `min_hub_version` | Like `1.0.0`. An older hub than `min_hub_version` shows the plugin as unavailable. |
| `api_version` | `1` |
| `entry` | The `.js` or `.mjs` file to start. |

Text is one string, or an object of language codes that includes `en`: `{"en": "Size", "ko": "크기"}`.

### contributes

At least one of these. Each needs the matching function in the entry file.

| Key | Fields | Where it appears |
| --- | --- | --- |
| `panel` | `title`, optional `kinds`, `extensions` | Info tab of the open file |
| `viewer` | `extensions` | The preview area, only for file types the hub has no preview for |
| `actions` | up to 8 of `id`, `label`, optional `dialog`, `kinds`, `extensions` | The file's right-click and **…** menu |
| `batch` | up to 8 of `id`, `label`, optional `dialog` | The bar for selected files |

`extensions` are lowercase with a dot. `kinds` are the hub's file kinds, such as `image`, `model`, `audio`, `video` and `blend`. A file that matches either list is included; without both, every file is. With `"dialog": true` the action opens in a dialog and can show something there. Without it the action runs unseen and has one minute.

### permissions

Name only what you need, with the reason the user will read. A call without its permission fails.

| Permission | Allows |
| --- | --- |
| `files` | `hub.readFile` |
| `tags` | `hub.addTag`, `hub.removeTag` |
| `clipboard` | `hub.copy` |
| `download` | `hub.download` |

A plugin always receives the name, path, size, status and tags of the assets it is used on. The permission view says so.

### settings

Up to 32. The hub draws the fields and checks the values.

```json
[
  {"key": "grid", "type": "boolean", "label": "Show grid", "default": true},
  {"key": "limit", "type": "number", "label": "Limit", "default": 4, "min": 1, "max": 16, "step": 1},
  {"key": "prefix", "type": "text", "label": "Prefix", "help": "For example T_.", "default": ""},
  {"key": "mode", "type": "choice", "label": "Mode", "default": "a",
   "options": [{"value": "a", "label": "First"}, {"value": "b", "label": "Second"}]}
]
```

## The entry file

```js
export default {
  panel(hub, context) {},
  viewer(hub, context) {},
  actions: {myAction(hub, context) {}},
  batch: {myReport(hub, context) {}},
};
```

A function runs in a new frame each time, and may be `async`. Draw into `document.body`. The hub's colors are there as CSS variables: `--bg`, `--panel`, `--surface`, `--border`, `--text`, `--muted`, `--accent`, `--accent-soft`, `--ok`, `--danger`, `--hold`. Buttons, inputs and tables already look like the hub, and the classes `primary`, `muted`, `ok`, `bad`, `warn` and `row` are ready to use. A panel is as tall as its content, up to 600 pixels.

Return when the screen is ready and do the rest from events such as a button press. The hub stops a plugin whose file takes over 10 seconds to load, or whose function goes 60 seconds without finishing or calling the hub.

### context

```js
{
  file: 'Assets/Lamp/T_Lamp.png',   // the open file, or null for a batch action
  files: [{path, name, ext, kind, size, asset}],
  assets: [{id, name, status, tags}],
}
```

For a panel, viewer or menu action, `files` has the open file first. A panel and a viewer also get the other files of the same asset. A batch action gets the selected files. `asset` is the ID of the asset a file belongs to, or `null`.

### hub

| Member | Does |
| --- | --- |
| `api` | `1` |
| `locale` | The interface language, such as `ko-KR` |
| `settings` | The values of the plugin's settings |
| `text(value)` | Picks the interface language from `{en, ko, …}` |
| `pluginFile(path)` | A file of the plugin itself, as a `Blob` |
| `await readFile(path, {start, end}?)` | A file from `context.files` as an `ArrayBuffer`, whole or from `start` up to `end` |
| `await addTag(assetIds, tag)`, `await removeTag(assetIds, tag)` | Changes a tag on assets from `context.assets`; one ID or a list |
| `await copy(text)` | Copies text |
| `await download(name, data)` | Saves a `Blob`, bytes or text of up to 64 MB as a browser download |
| `await notify(text)` | Shows a short message |
| `await open(path)` | Opens a file from `context.files` in the hub |

A failed call throws an `Error` whose message is in the user's language. An error you do not catch stops the plugin and is shown.

The plugin's other files are not on a web address. Use `URL.createObjectURL(hub.pluginFile('icon.png'))`, or `import()` such an address for a second script. A normal `import './other.js'` does not work.

## Files and limits

- The hub uses `.js`, `.mjs`, `.json`, `.css`, `.html`, `.txt`, `.md`, `.svg`, `.png`, `.jpg`, `.webp`, `.gif` and `.woff2` files. Other files, hidden files and `node_modules` are left out.
- Up to 200 files and 16 MB, and 8 MB as a ZIP. The ZIP holds the files directly or in one folder.
- A ZIP with an unsafe name, such as `../file` or a link, is refused as a whole.

## How far to trust a plugin

The hub's server never runs plugin code. A plugin runs in a sandboxed browser frame with no access to the hub's page, its address, cookies or stored data. Its page policy blocks loading and sending over the network. It talks to the hub only through the `hub` object, and the hub checks the permission, the values and that the file or asset is one you used the plugin on. A plugin cannot change or delete your asset files.

Some limits remain, so turn on only plugins you trust:

- Browsers have no working switch to block WebRTC in such a frame. A plugin made to do harm could use it to send out what it can read.
- A plugin that never stops calculating can freeze the page. Close the tab and start with `--no-plugins`.
- With the `clipboard` and `download` permissions a plugin does not need a click from you. The hub shows a message when a plugin copies.
