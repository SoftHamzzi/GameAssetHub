<div align="center">

<img src="docs/icon.png" width="140" alt="GameAssetHub icon">

# GameAssetHub

**Browse and review game assets in the browser, right where the files are.**

Point it at an ordinary folder. Look at models, sounds, pictures and effects, say what to change, and hand the answers to your AI agent.<br>
It runs on your own computer. No account, no telemetry. Free under AGPL-3.0.

[![Latest release](https://img.shields.io/github/v/release/SoftHamzzi/GameAssetHub)](https://github.com/SoftHamzzi/GameAssetHub/releases/latest)
[![License AGPL-3.0](docs/badges/license.svg)](LICENSE)
[![Python 3.11+](docs/badges/python.svg)](https://www.python.org/downloads/)
[![Tested on Windows and Ubuntu](docs/badges/platforms.svg)](.github/workflows/tests.yml)
[![MCP server](docs/badges/mcp.svg)](#connect-over-mcp)

**English** · [한국어](README.ko.md)

[Quick start](#quick-start) · [Tour](#tour) · [Phone and tablet](#use-it-as-an-app) · [AI review](#ai-review-handoff) · [Plugins](#plugins) · [Changelog](CHANGELOG.md)

![A robot model on the 3D stage with the folder tree, the file grid and the details panel](docs/screenshots/studio.png)

</div>

## Quick Start

### Option 1 (Recommended): Ask your AI agent

```text
Clone https://github.com/SoftHamzzi/GameAssetHub.git, create hub_config.json for this project's art and audio folders, register its game-asset-hub MCP server for my AI client, and start the local asset hub server.
```

### Option 2: Run it from the terminal

Download `GameAssetHub.zip` from [Releases](https://github.com/SoftHamzzi/GameAssetHub/releases/latest) and extract it, or clone the repository. Open a terminal in that folder. The server requires Python 3.11 or later and no Python packages. CI covers Windows 3.11–3.14 and Ubuntu 3.12.

```sh
python server.py --dir "/path/to/my-assets"
```

On Windows, use a path such as `D:\Art\MyAssets` or pass the same options to `launch_hub.bat`. No config file is needed; this mode ignores config files and uses `<asset-folder>/.assethub/` for state. Add `--title "Prop Review"` or `--state-dir "../review-state"` to override the title or storage location. A relative state path is resolved from the chosen asset folder, not the terminal.

The browser opens at `http://127.0.0.1:8765` by default. If another hub or program already uses that port, the hub does not start and names the port. To run a second hub, give it its own number with `--port`. Use `--port 0` for an OS-assigned port, `--no-browser` to skip opening the tab, and `Ctrl+C` to stop. The server binds to loopback only; to open it on your phone, see [Use it as an app](#use-it-as-an-app). Run one instance per state directory.

```sh
git clone https://github.com/SoftHamzzi/GameAssetHub.git
```

## Tour

### 3D models

GLB, glTF, FBX and OBJ open with wireframe, UV layout, normals, lighting and texture views.

![Street lantern with quad-style edges and geometry details](docs/screenshots/wireframe-studio.png)

### Folders as they are

Your folder tree is the library. Nothing is imported or moved. `.blend` files show their embedded thumbnail without Blender.

![A prop folder with a Blender thumbnail and model details](docs/screenshots/asset-hierarchy.png)

### Animation and skeleton

Pick a clip, scrub it, and see the bones through the mesh.

![An animated signal beacon with its bones, the clip picker and the timeline, in the dark theme](docs/screenshots/animation-skeleton.png)

### Effects

An effect recorded from Unreal plays on the 3D stage: turn around it, scrub it, switch emitters off. [How to record](docs/fxrec.md).

![A recorded firework burst with its emitter list](docs/screenshots/effects.png)

### Sounds

Waveforms, looping, loudness and a card for every other sound in the folder.

![A sound as a full-width stereo waveform with playback controls and waveform cards](docs/screenshots/audio-deck.png)

### Compare two versions

Pictures side by side or under a slider. Sounds on one time scale, switched with A and B.

![Two colour versions of the robot under an overlay slider](docs/screenshots/image-compare.png)

![Two sounds compared on one time scale](docs/screenshots/audio-compare.png)

### Draw on a picture

Arrows, shapes and text on the picture or on a 3D view, saved as a review attachment or a new version.

![The robot concept marked up with a circle, an arrow and a note](docs/screenshots/image-sketch-editor.png)

### Answer what the AI asks

The AI asks over MCP with options to pick from, about a picture or [in words](#questions-in-words). You answer on one screen.

![Three requests on the left, the robot concept with both colour versions in the middle, the answer form on the right](docs/screenshots/review-inbox.png)

### Say what to change

A verdict, a sentence and numbered pictures that the sentence points at.

![A changes-requested review of the lantern with two numbered attachments](docs/screenshots/review-inspector.png)

### Send it to your AI

Saved answers go to the agent you pick. The delivery history keeps what was asked and what you answered.

![Delivery history with the request, the answer that was sent and the pictures](docs/screenshots/ai-delivery-mcp.png)

### Preference log

Off by default. Turn it on to keep why you chose, as JSON Lines and daily Markdown on your computer. [Details](#preference-log).

![An answer with a reason box, and the preference log setting](docs/screenshots/preference-log.png)

### Plugins

Add panels, actions and previews for new file types. Each plugin shows what it can do before you allow it. [Details](#plugins).

![The plugin list over a file that a plugin checks](docs/screenshots/plugins.png)

### Lists and filters

Grid and list group files by type.

![Files grouped by type in list view](docs/screenshots/grouped-list.png)

### Engine paths

Filter to what is in the engine and copy its path. Unreal, Unity, Godot or your own layout.

![Engine integration filter and copyable engine paths](docs/screenshots/engine-links.png)

## Use it as an app

**On this computer:** open the hub in Chrome or Edge and press **Install as an app** in **Settings → App and phone**. It then opens in its own window. Without the button, use the browser's menu.

**On a phone or tablet:**

![Review list, one review, a 3D model and a folder on a phone](docs/screenshots/phone.png)

![A review on a tablet, two panels side by side](docs/screenshots/tablet.png)

1. Install [Tailscale](https://tailscale.com/download) on this computer and on the phone, and sign in to both with the same account. It connects your own devices privately and is free for personal use.
2. On the computer, open **Settings → App and phone → Use on a phone** and press **Turn on phone access**. The hub shows what it will add before you press.
3. Point the phone's camera at the code and open the address.
4. Add it to the home screen. Android: the menu of Chrome or Samsung Internet, then "Install app". iPhone and iPad: Safari's share button, then "Add to Home Screen".

![Setting up the phone](docs/screenshots/phone-setup.png)

- The computer must be on with the hub running. Otherwise the app says that it cannot reach the computer.
- Only devices in your Tailscale network can open the address, and it is never opened to the internet. Everyone in that network can see your assets, save reviews and deliver them to AI. Everything else, such as uploads, settings and plugins, works only on the computer.
- An HTTPS address needs a certificate, and certificates are listed publicly, so your computer's Tailscale name becomes visible there. Its contents do not.
- If Tailscale asks you to allow HTTPS once for your network, the hub shows the link.
- Phone access is turned on for each project. If you already made an address for the hub with `tailscale serve`, turning it on uses that one.
- **Turn off phone access** keeps other devices out at once and removes the address if the hub added it.
- With [Pillow](https://pypi.org/project/pillow/) installed (`python -m pip install Pillow`), the phone gets smaller copies of pictures and loads the original when you zoom in. Without it everything works, only slower on a weak connection.

### Review notifications

A phone, tablet or browser can show a notification when an AI asks for a review, even while the hub's page is closed. It is off until you turn it on, on each device separately.

1. Open the hub on that device. On an iPhone or iPad (16.4 or later) open it from the home screen; Safari tabs cannot receive notifications.
2. In **Settings → App and phone**, turn on **Notify this device of review requests** and allow it when the browser asks.
3. Press **Send a test notification**.

- On Android, install the hub with the browser's **Install app** to get its notifications under its own name and icon. A plain home screen shortcut, which has a small Chrome mark on its icon, and browsers other than Chrome and Samsung Internet still show the browser's icon.
- One batch of requests makes one notification. Tapping it opens **Reviews**.
- The notification says how many requests are waiting when the device can reach the hub, and only that there is something to review when it cannot, for example with Tailscale off. It never contains an asset's name.
- Notifications travel through the browser maker's service (Google, Microsoft, Apple or Mozilla), so the computer and the device both need the internet. The hub sends that service an empty message. [What the service can see](SECURITY.md#notifications).
- The computer must be on with the hub running. A request made while it is off is announced when the hub starts again.
- **Devices with notifications** lists every device; **Remove** stops one of them. Devices added through the phone address are not notified while phone access is off.
- The empty messages carry a signature, made by Windows itself or by the `openssl` program on macOS and Linux. Without it, the setting says so and stays off.

## Interface language

![Display settings with the language selector and the Add a language form](docs/screenshots/language-settings.png)

Open **Settings → Display → Language** and choose **Follow system settings** (the default), **한국어**, **English**, **日本語**, or **简体中文**. The system option uses the first supported language in your browser's preferred-language list, or English if there is no match. Changes apply immediately and this browser remembers your choice.

File and folder names, user tags, review content, and AI delivery prompts are not translated.

### Add a language

In **Settings → Display**, choose **Add a language**, enter a code such as `pt-BR` and the language's own name, then create the translation file. It is saved in `state_dir/languages`, outside the program files. Use **Copy AI translation prompt** to pass the file to an AI of your choice, or edit it yourself:

> Translate the empty `text` fields using the adjacent English `source`. Check the language code and native name in the `language` header. Keep keys, placeholders, `source`, `source_fingerprint`, and finished translations unchanged. Save valid JSON in the same file.

Reopen Settings after saving. A complete, current file can be selected; a blocked file shows why. **Export entries to update** refreshes entries that need work without replacing finished translations. If your selected language becomes blocked, the hub uses your system language and returns to your selection when it is valid again. Right-to-left layouts are not supported yet.

## Updates

When a newer release is available, **Update** opens its release notes. Choose **Update now** or change **Settings → Automatic updates**. Automatic updates are on by default for official ZIP installs and eligible Git clones. The hub waits for open tabs to finish saving and restarts at the same URL. If a notice asks you to restart the hub or reload the page, follow the step it names. Reconnect any running MCP client after updating.

Versions 1.0.0 and 1.1.0 cannot install 1.2.0 or later themselves. Update those once by hand: for a ZIP install, close the hub and extract the latest `GameAssetHub.zip` over its folder, replacing files; for a Git clone, run `git pull --ff-only`. Assets, hub configuration and reviews stay.

The hub checks public GitHub release metadata without a token. An official ZIP install verifies the release's SHA-256 file before replacing program files and restores the previous files if the new server cannot start. An official Git clone must be clean and on a branch whose current commit is an ancestor of the published release tag. The hub fetches tags from the branch's configured remote (or `origin`) and fast-forwards only. Local changes, detached/diverged branches, nonofficial remotes, missing Git and copies bundled inside another repository disable updates; Settings shows what to do. Assets, hub configuration, and project state are not part of the update.

### Publishing a release

**Never create the release by hand** (not on the GitHub website, not with `gh release create`). Pushing the tag is the whole job; the tag workflow is the only publisher.

Change [`VERSION`](VERSION) and add a matching `## [x.y.z]` section to [`CHANGELOG.md`](CHANGELOG.md). Commit them with the release changes, then create and push the matching `v` tag, for example:

```sh
git tag -a v1.0.0 -m "GameAssetHub 1.0.0"
git push origin v1.0.0
```

The tag workflow runs tests on Windows and Linux and then publishes `GameAssetHub.zip`, its `.sha256` file, and the changelog section as the GitHub release notes. If a release for the tag already exists, the workflow hides it as a draft, uploads both files and the notes, then publishes it as the latest release. If the run fails, fix the cause and re-run it; do not finish the release by hand. Then check that both files are listed:

```sh
gh release view v1.0.0 --json isDraft,assets --jq ".isDraft, .assets[].name"
```

GitHub's generated source archives are not update packages.

Installed hubs check a package before installing it, and they are already on users' disks, so a later release cannot change that check. Versions 1.2.0 and later need every program file they shipped with to stay at the same path, and accept new files only under `static/` as `.js`, `.css`, `.html`, `.md`, `.txt`, `.json`, `.svg` or `.woff2`. A new Python module at the top level or a new binary file type would stop every installed hub from updating. The tests reject such a package.

## Multiple libraries

Copy [`hub_config.example.json`](hub_config.example.json) to `hub_config.json` and edit the paths:

```json
{
  "title": "GameAssetHub",
  "state_dir": ".assethub",
  "roots": {
    "Assets": "assets",
    "Audio": "audio"
  }
}
```

Run `python server.py` without `--dir`. It looks for `hub_config.json` in the working directory, then next to the script. Without config, it browses the working directory, excluding hidden folders, `node_modules`, and `__pycache__`. Library paths are relative to the project root and must not overlap. By default, the config folder is the project root; use `--config path/to/hub_config.json` to select a file or `--repo-root path/to/project` to set another base. An embedded legacy config beside the script can infer the enclosing Git checkout.

`state_dir` may be project-relative or absolute. It stores `.asset_hub_reviews.json`, `markups/`, `thumbs/`, `collections.json`, `saved_filters.json`, `plugins/`, `plugins.json` and `notifications/` (the signing key and the devices). Back up the state directory to keep reviews, attachments and organization; thumbnail caches can be rebuilt. State is kept out of the catalog. Older `reviews.json` in the state directory, `_AssetHub/reviews.json`, and `organization.json` are read until their replacement is first written and are not modified.

For older layouts, use any of `source_art`, `source_audio`, and `art_docs` instead of `roots`.

### Asset index cache

`index-cache.sqlite3` in `state_dir` (by default `.assethub/`) holds only rebuildable listing data, one row per asset, and embedded Blender thumbnail results. The hub checks files live. Saving an existing file does not rewrite its listing row; adding, moving, or removing files updates the affected rows. Keep the cache on a local disk, not in a cloud-synced or network folder.

**Settings → Tools → Clear thumbnail cache** clears both caches. You can also close the hub and delete `index-cache.sqlite3` safely; it rebuilds as needed. Reviews, tags, settings, and other user data live separately. If the cache is unavailable, browsing still works directly from the files.

### Game engine

Add these keys to `hub_config.json` alongside `roots`. Use project-relative paths; the engine content folder and source libraries must not overlap.

| Engine | Config keys | Example copied path |
| --- | --- | --- |
| Unreal Engine | `{"engine":"unreal","content":"Game/Content"}` | `/Game/Props/Lamp` |
| Unity | `{"engine":"unity","content":"Game/Assets"}` | `Assets/Props/Lamp.prefab` |
| Godot | `{"engine":"godot","content":"Game/assets"}` | `res://assets/Props/Lamp.tscn` |
| Custom | `{"engine":"custom","content":"Game/Data","engine_extensions":[".mesh",".scene"],"engine_prefix":"game://"}` | `game://Props/Lamp.mesh` |
| None | `{"engine":null}` | No engine filter or path section |

Point Unity at the project's `Assets` directory. For Godot, `content` can be the project directory or a folder under it; paths are relative to the directory containing `project.godot`. In a custom adapter, `engine_extensions` is required and `engine_prefix` is optional: without it, the copied path is relative to `content`. Use **Custom** for Cocos Creator as well, choosing the folder, extensions and optional prefix you need.

**Existing Unreal config:** when `engine` is omitted, `content`, `qa`, or both select Unreal. With `qa`, the hub reads the legacy link manifests; `content` checks whether registered packages exist. Without `qa`, the hub matches files by name like the other adapters. Omitting all three keys leaves linking off.

The hub matches supported engine files by exact source-file stem, ignoring case, then by a unique source asset name in the engine path. It does not import assets or open them in the engine. Use the **Engine integration** filter and copy paths from **Info → Engine paths**. Restart the hub and reconnect any running MCP client after changing the config.

### Show the hub inside another local page

By default no page may show the hub in a frame. To put it in a dashboard on the same computer, name the dashboard's address in `hub_config.json` as `"embed_origins": ["http://127.0.0.1:4174"]`, or start the hub with `--embed-origin http://127.0.0.1:4174` (repeat it for more pages; it replaces the config list). Only `http://127.0.0.1:<port>` and `http://localhost:<port>` are accepted. The dashboard can show the hub but cannot call it. With phone access on, the dashboard may show it on your other devices too, at the dashboard's own private address and no other. Add `allow="clipboard-write"` to its `<iframe>` so that the hub's copy buttons work there.

The address can set how that page starts: `lang` (`ko`, `en`, `ja`, `zh`), `theme` (`cyberpunk`, `dark`, `forest`, `gray`, `light`, `midnight`, `mint-gum`, `pastel`, `vampire`), and `folders=0` and `details=0` to close the side columns, as in `http://127.0.0.1:8765/?lang=en&theme=dark&folders=0&details=0`. This holds for one page load and does not change your saved settings.

## Plugins

Plugins add a panel, a menu action, an action for selected files, or a preview for a new file type. Install, allow, set and remove them in **Settings → Plugins**. A plugin stays off until you have seen what it can do and allowed it, and runs in a closed browser frame, never in the hub's server. Two examples come with the hub: a texture check and an Aseprite preview. Start with `--no-plugins` to load none. [Make your own plugin](docs/plugins.md).

## Features

**Settings** separates display, version and update controls, library tools, and AI connections. Hover a tool icon for its name. The file browser shows a project path notice only if a configured list is missing or unreadable.

- **Browse and organize:** Grid and List both group files by type; collapse any group to make space. Use the folder tree, search, filters, favorites, collections, and saved filters to navigate. Collections do not move files. The vertical Folder and Details tabs sit on the preview side of the dividers and toggle the panels. The middle tab can show just the preview or the file list. Drag a divider or focus it and use the arrow keys to resize.
- **File tile actions:** In grid view, the small **…** under the top-right file type badge opens the file's actions. Click it again to close it. Copy texture, material, or linked engine paths from their rows in the Info tab.
- **Inspect and compare:** WebGL previews for GLB, glTF, FBX, and OBJ show geometry, bounds, textures, materials, animation, and lighting. Animation-only FBX, GLB, and glTF show the skeleton and auto-play the first clip. On a skinned mesh, turn on the skeleton overlay to see joints through the mesh.
- **UV layout:** The toolbar's **UV** button puts the checkerboard on the model and slides in its UV layout beside the 3D view (above it when the preview is narrow). Each material slot has a colour; click a legend entry to show it alone. The base color texture appears behind the layout when the shown slots share one. Wheel zooms, drag pans, double-click fits, models with several UV sets get a picker, and pointing at the model marks the spot on the layout.
- **3D shading and HDR:** Use the toolbar icons for normals, UV checkerboard, and environment presets. The Wireframe chevron opens X-Ray and the outline/quad-style versus triangle modes. **Advanced 3D settings** groups related controls and shows slider values; choose the bundled daylight HDR or a local Radiance HDR there. Turning HDR off restores the previous background and lighting.
- **Visual effects:** An effect recorded from the engine (`.fxrec`) opens on the same 3D stage as a model. Turn, pan and zoom around it while it plays, stop it, scrub, loop, change the speed, and switch single emitters off. The number of particles is shown for every frame. The picture button shows the same frame as the engine drew it, from the same place. The pencil and note buttons put the current frame into the review. Record Unreal Niagara systems with [`exporters/unreal/record_niagara.py`](https://github.com/SoftHamzzi/GameAssetHub/blob/main/exporters/unreal/record_niagara.py) from the open editor; it changes nothing in your project. The redraw has limits: moving material graphs, scene lighting, distortion and bloom are missing or simplified. [How to record, the limits, and the file format for other engines](https://github.com/SoftHamzzi/GameAssetHub/blob/main/docs/fxrec.md).
- **Flipbooks:** An image whose name gives a grid, such as `Blast_8x8.png`, plays as a flipbook. For any other sheet press **Play as a flipbook**. Set columns, rows, frame count, speed, background and additive blending behind the gear; this browser remembers them for each file.
- **Missing textures:** An FBX can resolve a unique exact texture filename elsewhere in its own asset, ignoring case. Ambiguous matches aren't used. A missing color texture displays magenta in the preview and thumbnail; other missing maps are left out.
- Uncompressed/gzip `.blend` files can show embedded thumbnails without opening Blender. Install Blender for interactive `.blend` conversion; use `BLENDER_EXE` if discovery fails. Three.js loads from `esm.sh` on first 3D use; 3D viewing requires an internet connection and WebGL 2. The Python server needs no packages.
- **Review media:** Click Compare below an image or a sound to hold it as A, open another one, then click Compare again. Images show side by side or with a slider; sounds show both waveforms on one time scale, and A and B switch between them at the same position. The hub also offers pixel/channel inspection, zoom and tiling, sound looping and loudness, video playback and frame capture, and bounded, read-only text/Markdown previews. Media playback depends on browser codec support. On Windows, use the folder icon to the right of the inspector tabs to find the original file.
- **Draw and attach:** Press **Sketch** to draw on the full image. In Image Studio, press **Select area** and drag a rectangle to sketch on just that area. A 3D view can also be captured for sketching. Attach PNG, JPEG, or WebP by picking, pasting, or dropping; GIF, BMP, and AVIF are turned into PNG first. Each attachment appears as a numbered preview above the review note and is cited in the text as `#1`, `#2`. Label an attachment as a sketch, markup, reference, or photo. Save sketches as review attachments or save a new image version alongside the original. Overwriting a supported still image is a separate, confirmed action.
- **Deliver:** Preview and download selected files or collections as ZIP, print a contact sheet, check exact duplicates, or export review JSON. In Settings, choose **Upload AI-generated files** to add files to the AI-generated inbox without unpacking archives. The **AI Generation** filter includes files from supported tools such as Meshy.

## AI Review Handoff

1. Open **Review**. Press **Approved**, **Changes requested** or **On hold**, or tick an option when the AI offered some. Write what to change in **What to fix**; next to **Approved** the box is folded to **+ Note**. Its text never changes the verdict. While the [preference log](#preference-log) is on, the box is **Reason** instead. Paste or drop an image into a field or use its photo or sketch action. Attachments save immediately and insert a numbered reference such as `#1`. Select a number to cite it again, or remove the attachment to renumber later references. Save the answer with **Save review** or `Ctrl+Enter`.
2. The red badge counts each asset once: an unanswered AI request, a saved review that still needs to be sent, a sent answer the AI is late to confirm, or one that may not have arrived. Open your AI CLI in [Tern](https://github.com/stencil-hq/tern) with the project as its working directory and make sure the native `tern` executable is on `PATH`.
3. Press **Reviews** at the top right; the same button then reads **Assets** and takes you back. **Review queue** holds unanswered requests and unsent reviews; **Delivery history** shows the last delivered review per asset, newest first. It turns the main screen into a review and sends nothing by itself. Choose a target and send one review or a batch. To deliver manually, choose **Copy results**, paste into your AI session, then mark the copied results as delivered. Corrections return to the queue without changing the delivered copy.
4. The prompt contains saved notes, relative asset paths and **absolute local attachment paths**, not the attachment bytes. Attachments are listed as `[#1] kind: path`, so a `#1` in the note points at one file. Send to a trusted target. omp with [the hub's add-on](#answers-straight-into-omp) gets this text directly. Any other AI in a terminal gets one short line for each delivery, which names a file with the text. That line goes through the terminal's input, so anything you have half typed there is sent along with it. If Tern did not confirm the Enter after a line and the line still shows in that terminal, the hub types nothing more there, says so and keeps your next answer. A “sent” result means omp took the text, Tern accepted the line and Enter, or a configured webhook returned success; it does not mean the AI read or completed the work. If a delivery breaks off after it began and nobody can tell whether it arrived, the answer reads **May not have arrived**. The hub never repeats such a delivery by itself: look at your AI, then press **Send again** in **Delivery history**, or **Mark as delivered** if the answer is there. This is about your current answer: once you correct it or a new request closes its round, the badge stops counting the old delivery and it cannot be sent again.
5. **Delivery history** shows where each review went and whether the AI has not confirmed it yet, has received it, or has finished. An answer that may not have arrived, and one sent to a Tern session that stays unconfirmed for five minutes, is counted on the badge, and a notice above the lists offers **Send all again**. Webhooks, prompts you copied by hand and deliveries from before 1.4.2 are never counted as late, and neither is an answer in a project where no AI has ever asked for a review or confirmed one: nobody there is known to confirm.

No Tern connection is required for manual copy or MCP. Tern discovery uses the window selected by `tern ls` and doesn't automatically send to an unrelated project or a generic terminal. While Tern is slow to answer, the sessions already listed stay, a terminal it has not told about yet is listed as **still checking** and can be chosen, and the page repeats the check by itself; the hub still asks Tern about the chosen session again before it sends anything. A configured `ai_dispatch` can instead offer an explicitly selected webhook target. Replace the example's `null` with `{"webhook_url":"https://example.com/review-inbox","label":"Team AI"}` to enable it. The hub posts JSON `{"text":"..."}` to the exact URL without following redirects. Use HTTPS (loopback HTTP is allowed for local services), without URL credentials, a query, or a fragment. It goes by the status alone: 2xx means that the text was taken, 4xx that it was **not** taken, and with anything else, or no answer, the delivery reads **May not have arrived**. So answer 4xx only when the text was not taken.

### Review inbox

An AI can ask you to look at its work instead of waiting for you to find it. It calls the MCP tool `request_asset_review` (or `POST /api/review-inbox`) with the asset and a short note, and the asset shows up under **Reviews → Review queue**, with the number of waiting items in the red badge.

- **Three columns.** Requests are on the left, the request's file is large in the middle with its other files in a strip below, and your answer is on the right. Click a file, a numbered link, or press `1` to `9` to open it; sounds, videos, animations and effects play from the beginning. On a narrow window the columns stack in the same order.
- **Saved or not.** A saved request has a tinted background, a check and **Saved** with your answer, in the list and in the form. One you have started but not saved says **Not saved**. Unsaved answers stay when you switch requests, leave, or reload the page.
- **The next one.** After saving, **Next request** is ready under the form; press Enter to go on. A delivered request leaves the list and the next one opens.
- **Back to where you were.** Esc, **Assets** (the same button at the top right) or **×** returns you to the same folder, file, camera, scroll position and column widths.
- **Verdict:** press **Approved**, **Changes requested** or **On hold**. They are always there, and the one you press is what is saved. Text in **What to fix**, **Note** or **Reason** and pictures never change it.
- **Options:** choosing one lights a verdict as a suggestion until you press one yourself. An option lights **Approved**; an option with a note of its own, **None of these** and **Other** light **Changes requested**. The hub adds the last two to every request with options. **None of these** and the other options clear each other. A note on an option you did not choose is only a remark.
- The AI's suggested options have a thumbs-up mark labeled **AI recommendation**; they start checked, and after saving, your picks take precedence. Open **+ Edit note** on an option to add a note, even when it is unchecked. Enter or Escape closes it to a short preview; Shift+Enter adds a line.
- Use the paperclip, paste, or drop to put numbered photo references in an option note or the text box. The pencil opens the image or 3D view for a sketch and puts its `#N` back in the same field.
- **Send to AI** sends only saved reviews and tells the AI how many requests are still unanswered. **Save and send now** saves and sends the request on show. **×** on a request dismisses it without reviewing it. Hover an icon for its name.

For local automation, `GET /api/review-inbox?scope=all|waiting|reviewed` lists requests, `POST /api/review-inbox` queues `{"items":[{"asset_id":...,"summary":...,"file":...}]}`, and `POST /api/review-inbox/dismiss` takes `{"asset_ids":[...]}`. `POST /api/ai/send` accepts the statuses `inbox_reviewed` (reviewed requests) and `actionable` (those plus unsent reviews).

For local automation, `GET /api/ai/status` lists available targets and queue counts; `tern` is `answered`, `unanswered` (Tern was too slow or failed, so an empty list says nothing), `closed` (Tern says that it is not running) or `missing` (not installed), and a target with `unknown: true` is a shell Tern did not describe in time; `GET /api/reviews` lists queue entries. `POST /api/ai/send` accepts `target_id`, `status`, `unsent_only`, `asset_ids` and `dry_run`. A dry run returns the prompt and `review_versions` without sending anything; after manual delivery, post `{"mark_sent":true,"review_versions":...}` to mark only those versions. To send exactly the answers you have seen, also for the second time, post `{"target_id":...,"review_versions":...}` instead of a `status`. The value of an asset is the `guard` in its `round_state`. Every attempt to send changes it, so posting the same request twice sends nothing twice: `mode` is then `changed`, and nothing goes out either when only one of the answers has changed. When nobody can tell whether a delivery arrived, `mode` is `unknown` and `problem` says why. The answers **Send all again** takes are listed with their guards in `overdue`. `GET /api/ai/mcp-config` returns the same snippets as the dialog. Mutating requests need `X-Asset-Hub: 1`, like other hub API writes.

### Questions in words

An AI can also ask you to decide something that is not about one asset, such as a rule or a price. It calls the MCP tool `ask_questions`, and you answer it in [GameDevHub](https://github.com/SoftHamzzi/GameDevHub) 2.0 or later, on its first page and its **Questions** page. This hub keeps the questions and the answers, but does not show them among its reviews: its queue, its counts and its notifications are about assets only.

Without GameDevHub, open the page of the questions here: `http://127.0.0.1:8765/assethub/?of=questions`.

- **What you see.** The title, a few sentences, and options with one line for and one against each. The AI's recommendation is picked beforehand. How other games solved it, who asked and the earlier rounds are folded.
- **Your answer.** Pick an option, write your own answer, or both. **None of these fits** is always there. **Save answer** keeps it: you can change it, save more of them and send them all at once with **Send to AI**. **Save and send now** sends this one right away.
- **Pictures.** Each question takes pictures as an asset review does: pick a file, drop it, or paste it. `#1` in your text names the first one, and each has a kind and a one-line memo. A picture alone is an answer. A question that was taken back, or whose answer the AI has finished, takes no more.
- **Asked together.** Questions asked together are one entry with one question unfolded. Saving an answer opens the next one, and **Send saved answers** does not wait for the rest.
- **Where it goes.** Back to the AI session that asked, which the page names. If that session is closed or unknown, the answer stays saved and you choose.
- **What you have not sent.** Your text is kept while you type, in this browser and in the hub, for questions and picture reviews alike, and you can go on with it on another device. When the AI asks again, it is shown as **What you were writing last time**. No AI gets to read it.
- **Taken back.** A question the AI no longer needs leaves the list. If you had begun an answer, it stays, marked **Withdrawn by the AI**, until you delete it.

The AI needs the tools of version 1.6. After updating the hub, **start your AI sessions again**: a session that was open before has no `ask_questions`. If you use a language you added yourself, [fill in the new texts](#add-a-language).

### Connect over MCP

Open the **Settings** gear to the left of **Reviews**, expand **MCP connection settings**, and copy the snippet for your client. The same gear lets you view or copy machine-readable JSON. Merge the snippet into your client's MCP configuration and reload the client:

| Client | Configuration |
| --- | --- |
| omp | `.omp/mcp.json` |
| Claude Code | `.mcp.json` |
| Codex | `~/.codex/config.toml` (TOML) |
| Cursor | `.cursor/mcp.json` |

#### Answers straight into omp

With this add-on, answers reach a running omp session without passing through its input. The AI reads them at its next step, also while a long command runs, and a line you have half typed stays as it is. While you run a second omp inside the first one, in the same terminal, both get the short line instead: the hub cannot tell which of them asked.

1. In **MCP connection settings**, choose **omp add-on** and copy the line.
2. Save it as `.omp/extensions/game-asset-hub.js` in your project.
3. Start omp again in its Tern terminal.

omp then accepts answers from the hub on this computer only. The line loads the add-on from the hub's folder, so an update of the hub updates it too. If you move the hub, copy the line again.

To print a JSON config from the command line:

```bash
python -B mcp_server.py --config path/to/hub_config.json --print-config claude
```

Use `omp`, `claude`, `codex`, `cursor`, or `generic` (the default). For Codex, use the dialog's native TOML snippet if editing `config.toml` directly. The MCP process uses Python 3.11+ with no packages to install. It accepts standard newline-delimited JSON and `Content-Length`-framed stdio on MCP `2024-11-05` or `2025-03-26`. Config lookup is `--config`, then `GAMEASSETHUB_CONFIG`, then `hub_config.json` under `--root` or beside the script. Pass `--root` if the web server uses `--repo-root`; the generated snippets preserve the web server's active project and state settings.

The `game-asset-hub` tools are `list_pending_reviews`, `get_asset_review`, `update_review_status`, `request_asset_review`, `ask_questions`, `withdraw_question`, `acknowledge_review`, `list_assets`, and `get_hub_status`. The MCP process and web hub share the catalog and review store. Only grant access to a client you trust to read local asset metadata and update reviews.

Do not ask for a reason unless `get_hub_status` returns `config.taste_enabled` as `true`: otherwise the answer form has no place for one.

`request_asset_review` accepts optional `question`, `options` (2–8 `{key, label}` entries with unique short keys such as `A`, `B`, `C`; `other` is reserved), and `recommended` (an array of option keys; a single key is also accepted, and `null` means none). Choosing an option means it is approved. Give an option `"result": "changes"` when choosing it means "none of these, redo it"; the key `none` means that by itself. Supply them on the single-asset call or separately in each `items` entry.

Use `files` to add up to 32 ordered `{path, caption, description}` entries from the reviewed asset. Use the exact project-relative path. `caption` is the summary on the file's card: one line of up to 24 characters, or `""`. `description` is the full explanation, up to 600 characters, shown with the file's number (**Image 3 / 8**) wherever the file is previewed while the request is open; it may be left out. A longer caption is refused: put the rest in `description`. Opening the request shows the first listed file. `file` still works as the single-entry form without these texts; don't send both. Each round keeps its own list. Rounds stored before 1.4.1 had one long caption, which the preview shows as the description.

In `summary`, `question`, or an option `label`, write `[[image:PROJECT/RELATIVE/FILE.png]]` for a preview link to an existing catalog file, even in another asset or an earlier round. Use `/` between folders. A bare filename links when it uniquely matches one of the request's `files` entries. Links point to the file at that path, not a frozen copy of its pixels. These links are separate from the reviewer's `#1` attachment references.

```json
{
  "asset_id_or_path": "Props/Lantern",
  "files": [
    {"path": "Assets/Props/Lantern/LanternFront.png", "caption": "Front, amber glass",
     "description": "The front of the lantern. The amber glass is new; the frame is the same as last round."},
    {"path": "Assets/Props/Lantern/LanternSide.png", "caption": "Side, handle bracket",
     "description": "Seen from the side, to judge whether the handle bracket is thick enough."}
  ],
  "summary": "Review LanternFront.png next to [[image:Assets/Props/Crate/CrateSide.png]].",
  "question": "Does the handle read from the side?",
  "options": [{"key": "A", "label": "Keep the bracket"}, {"key": "B", "label": "Thicken the bracket"}]
}
```

`ask_questions` asks for a decision in words. It takes 1–8 `questions`, and an optional `group_title` and `asker` (the name of the session, so that the user knows who asks). All questions of one call are stored, or none. A text that is too long is refused, never cut.

```json
{
  "group_title": "Shop rules",
  "asker": "Shop session",
  "questions": [{
    "id": "repair-fee",
    "category": "Shop",
    "question": "What does a repair cost?",
    "summary": "A broken cart can be repaired at the shop. The price decides whether players repair or buy a new one.",
    "options": [
      {"key": "A", "label": "A fixed price", "good": "Easy to remember", "bad": "Cheap carts are never repaired"},
      {"key": "B", "label": "A share of the cart's price", "good": "Fair for every cart", "bad": "Has to be looked up"}
    ],
    "recommended": "B"
  }]
}
```

| Field | What it holds |
| --- | --- |
| `id` | Lasting name: lowercase letters, digits, `-` and `_`, up to 48 characters. The answer comes back as `question:ID` |
| `category`, `question`, `summary` | Subject (12 characters), title (40) and text (400) |
| `options` | 2–6 of `{key, label, good, bad}`, 60 characters each; `good` and `bad` are optional. Leave out "none of these" and "other": the form has them |
| `recommended` | The key you recommend. Required, and picked beforehand |
| `multiple` | `true` when several options can be picked; `recommended` can then be a list |
| `cases` | Up to 3 other games: `{game, does, fails, url}`, 100 characters each, `url` only with `https` |
| `files` | Up to 8 pictures of the project, in the same form as in `request_asset_review` |
| `replaces` | Only to ask again under an ID that was used before: the number of its current round |

The answer arrives like a review. Read it with `get_asset_review` and confirm it with `acknowledge_review`, both with `question:ID` as `asset_id_or_path`. In the delivered text, words the user wrote stand before the option that was picked. `used_precheck: true` means that the recommendation was sent as it stood, which says less than a choice of the user's own. `withdraw_question` takes `question_id` and a one-line `reason`; use it when a question needs no answer any more. A question the user has answered cannot be withdrawn, and it can be asked again only after the answer was sent. While it waits, only the session that asked can replace it. `update_review_status` cannot answer it.

The inspector, inbox, and asset badge show the same round number and state: waiting, saved but unsent, sent but not confirmed yet, received, handled, or corrected and ready to resend. Sending preserves a read-only copy. Until the AI has finished it, use **Edit answer** to reopen the editor; edits do not change what was already sent. **Leave a new review** starts the next round yourself, without a request: an empty form for your words, result, tags, pictures, and sketches. While that round is still empty and unsent, **Cancel new review** takes you back to the finished one. A picture or sketch attached to a finished round starts that new round by itself. A new request or a new review closes the previous round and keeps it in history; a round the AI had not finished by then reads **Closed by a new round**.

The delivery prompt identifies each asset, its `round`, and its `answer_version`. Call `acknowledge_review` with those values (`asset_id_or_path`, `round`, `answer_version`), `state: "received"` and a one-line Korean progress `note`. Pass the delivery number that stands beside each answer in the prompt as `delivery`, so that the history shows which session has the answer when it was sent more than once. When you finish, call it again with `state: "handled"` and a one-line result. Use the new answer version after a correction is sent. An acknowledgement of a round that a new request has closed is kept with that round and does not change the current one.

In a terminal, a line starting with `[GameAssetHub]` names a file with the delivery prompt. Read that file; each line has its own.

What is typed into a terminal can get lost, for example when the terminal was showing a question. Until you acknowledge an answer, `get_hub_status`, `list_pending_reviews` and `request_asset_review` list it under `unconfirmed_answers` with its `asset_id`, `round`, `answer_version`, `delivery`, `sent_at` and `target`. Once you are late, the next delivery prompt names it too. Read each one that belongs to your work with `get_asset_review`, acknowledge it, then act on it. A new request for the asset removes it from the list.

When a request or review has choice data, `list_pending_reviews` returns `choice` on its row, and `get_asset_review` returns it under `review.choice`: `question`, `options`, `picked`, `other`, `reason`, and `recommended` (always an array). `option_notes` maps lettered options to text. An older separate Other note is appended to `other` when the review is read. `other_checked` is true if Other was selected without text. `picked` is `["none"]` for the hub's own "none of these", and `options` then includes it. The review's `note` holds text from MCP and from the separate "What to fix" field of older hubs. AI delivery includes the picks, recommendations, notes, reason, and picture refs.

A new request for the same asset starts a new round and stays in the inbox until that round is saved. It does not reuse the old status, answer, or images when delivering to the AI. Past rounds remain available in the inspector under **Previous reviews** and in `get_asset_review` under `review.history` (`kind: "round"`).

Recommendations left pre-checked are saved in `picked` with `used_precheck: true` and sent as `선택 (추천 그대로)` (picked, as recommended). A deliberate selection does not carry that marker, even if it matches the recommendation. Clearing all selections saves `picked: []` and sends each option as unselected.

### Preference log

In **Settings → Preference log**, turn on **Log review answers** to add a **Reason** box to the answer form and keep a local history from the next new or changed answer. It is off by default: the form then asks only what to fix, and nothing is recorded. Open forms follow the switch and keep what is written. Leave the folder blank to use the hub's state folder, or enter a full path to use another folder, such as an Obsidian vault. If you keep a page that shows these records, put its address in `hub_config.json` as `"taste_url"` and Settings links to it here.

The hub writes JSON Lines to `taste_log.jsonl` and Markdown to `YYYY-MM-DD.md` (one file per local day). In the JSON, the file you reviewed is under `images`, or under `sounds` if it is a sound. Markdown includes the asset, verdict, choices, notes, and picture links. Links to pictures outside the export folder only work on this computer. Turning the log off keeps earlier entries; a write error never undoes the review. MCP's `get_hub_status` reports `config.taste_log` and `config.taste_enabled`.

## Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| `/`, `?` | Search; list available shortcuts |
| `Ctrl+K` / `Cmd+K`, `Shift+F10` | Command palette; selected file or folder actions |
| `F`, `Shift+F` | Expand preview; fit active view |
| `Home`, `1`–`7` | Reset view; choose an axis while the 3D viewer is focused |
| `W` / `A` / `S` / `D`, `Q` / `E`, `Shift` | Fly forward / left / back / right, down / up, or faster while the pointer is over the 3D canvas or the canvas has focus (including full screen). A rotation drag looks around in place while moving; releasing the movement keys returns to orbit. |
| `Space`, `Esc` | Play/pause focused media; close the current menu or dialog |
| `Ctrl+Enter` | Save the active review |
| `B` / `A` / `R` / `O` / `T` / `I` / `E` / `V` | Brush / arrow / rectangle / ellipse / text / eyedropper / eraser / pan in the drawing studio |
| `Ctrl+Z` / `Ctrl+Y` | Undo / redo a drawing action |

## Tests and credits

Run `python -B -m unittest test_asset_hub test_phone test_notifications` from the source folder. Node.js enables browser-module checks. With Python Playwright, Microsoft Edge, and internet access, set `ASSETHUB_BROWSER_TESTS=1` to also run browser scenarios. See the [contribution guide](CONTRIBUTING.md).

The studio layout was inspired by [Game Asset Manager](https://github.com/iam-aydin/Game-Asset-Manager). The 3D viewer uses [Three.js](https://threejs.org/), and the embedded thumbnail reader follows [Blender’s `.blend` file header and block format](https://github.com/blender/blender/blob/main/scripts/modules/_blendfile_header.py). The screenshots use procedural demo assets.

The bundled daylight HDR is Greg Zaal's [Lebombo](https://polyhaven.com/a/lebombo) from Poly Haven, redistributed under [CC0](https://polyhaven.com/license). The wireframe controls take inspiration from Blender's [Viewport Shading and X-Ray](https://docs.blender.org/manual/en/latest/editors/3dview/display/shading.html).

[GameDevHub](https://github.com/SoftHamzzi/GameDevHub) integrates this studio with a game-development workflow and the GameDevHub dashboard.

[GNU AGPL v3.0](LICENSE) · © 2026 SoftHamzzi · [GitHub](https://github.com/SoftHamzzi/GameAssetHub)
