# GameAssetHub

[![AGPL-3.0 License](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](https://www.python.org/downloads/)
**English** · [한국어](README.ko.md)

A local game-asset browser and review studio. Point it at an ordinary folder to inspect models, compare images, and collect feedback. Your files stay where they are; the server needs only the Python standard library.

![Split studio with quad-style wireframe controls and asset folders](docs/screenshots/wireframe-studio.png)

## Visual Tour

The gallery shows the English interface. You can change the language in Settings.

| 3D models and wireframe | Asset hierarchy and `.blend` previews |
| --- | --- |
| ![Lantern with quad-style edges and geometry details](docs/screenshots/wireframe-studio.png) | ![Prop folder with an embedded Blender thumbnail and model details](docs/screenshots/asset-hierarchy.png) |
| **Animation and skeleton playback** | **Audio waveform deck** |
| ![Animated mechanical beacon with bone overlay, clip picker, and timeline](docs/screenshots/animation-skeleton.png) | ![Sword sound in the waveform deck with playback and loop controls](docs/screenshots/audio-deck.png) |
| **Image sketch and crop studio** | **A/B image compare** |
| ![Concept art marked up with an arrow, ellipse, and text](docs/screenshots/image-sketch-editor.png) | ![Two versions of the character concept aligned on an overlay slider](docs/screenshots/image-compare.png) |
| **Review inspector** | **AI delivery history** |
| ![Changes-requested review with numbered references](docs/screenshots/review-inspector.png) | ![Delivered reviews with a target and delivery actions](docs/screenshots/ai-delivery-mcp.png) |
| **Grouped list** | **Engine-linked assets** |
| ![Files grouped by type in List view](docs/screenshots/grouped-list.png) | ![Engine integration filter and copyable engine paths](docs/screenshots/engine-links.png) |
| **Language setting** | |
| ![Display settings with the language selector and the Add a language form](docs/screenshots/language-settings.png) | |

## Interface language

Open **Settings → Display → Language** and choose **Follow system settings** (the default), **한국어**, **English**, **日本語**, or **简体中文**. The system option uses the first supported language in your browser's preferred-language list, or English if there is no match. Changes apply immediately and this browser remembers your choice.

File and folder names, user tags, review content, and AI delivery prompts are not translated.

### Add a language

In **Settings → Display**, choose **Add a language**, enter a code such as `pt-BR` and the language's own name, then create the translation file. It is saved in `state_dir/languages`, outside the program files. Use **Copy AI translation prompt** to pass the file to an AI of your choice, or edit it yourself:

> Translate the empty `text` fields using the adjacent English `source`. Check the language code and native name in the `language` header. Keep keys, placeholders, `source`, `source_fingerprint`, and finished translations unchanged. Save valid JSON in the same file.

Reopen Settings after saving. A complete, current file can be selected; a blocked file shows why. **Export entries to update** refreshes entries that need work without replacing finished translations. If your selected language becomes blocked, the hub uses your system language and returns to your selection when it is valid again. Right-to-left layouts are not supported yet.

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

The browser opens at `http://127.0.0.1:8765` by default. If occupied, the server chooses a nearby port and prints the actual URL. Use `--port 0` for an OS-assigned port, `--no-browser` to skip opening the tab, and `Ctrl+C` to stop. The server binds to loopback only and is not intended for sharing on a network. Run one instance per state directory.

```sh
git clone https://github.com/SoftHamzzi/GameAssetHub.git
```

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

`state_dir` may be project-relative or absolute. It stores `.asset_hub_reviews.json`, `markups/`, `thumbs/`, `collections.json`, and `saved_filters.json`. Back up the state directory to keep reviews, attachments and organization; thumbnail caches can be rebuilt. State is kept out of the catalog. Older `reviews.json` in the state directory, `_AssetHub/reviews.json`, and `organization.json` are read until their replacement is first written and are not modified.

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

## Features

**Settings** separates display, version and update controls, library tools, and AI connections. Hover a tool icon for its name. The file browser shows a project path notice only if a configured list is missing or unreadable.

- **Browse and organize:** Grid and List both group files by type; collapse any group to make space. Use the folder tree, search, filters, favorites, collections, and saved filters to navigate. Collections do not move files. The vertical Folder and Details tabs sit on the preview side of the dividers and toggle the panels. The middle tab can show just the preview or the file list. Drag a divider or focus it and use the arrow keys to resize.
- **File tile actions:** In grid view, the small **…** under the top-right file type badge opens the file's actions. Click it again to close it. Copy texture, material, or linked engine paths from their rows in the Info tab.
- **Inspect and compare:** WebGL previews for GLB, glTF, FBX, and OBJ show geometry, bounds, textures, materials, animation, and lighting. Animation-only FBX, GLB, and glTF show the skeleton and auto-play the first clip. On a skinned mesh, turn on the skeleton overlay to see joints through the mesh.
- **UV layout:** The toolbar's **UV** button puts the checkerboard on the model and slides in its UV layout beside the 3D view (above it when the preview is narrow). Each material slot has a colour; click a legend entry to show it alone. The base color texture appears behind the layout when the shown slots share one. Wheel zooms, drag pans, double-click fits, models with several UV sets get a picker, and pointing at the model marks the spot on the layout.
- **3D shading and HDR:** Use the toolbar icons for normals, UV checkerboard, and environment presets. The Wireframe chevron opens X-Ray and the outline/quad-style versus triangle modes. **Advanced 3D settings** groups related controls and shows slider values; choose the bundled daylight HDR or a local Radiance HDR there. Turning HDR off restores the previous background and lighting.
- **Missing textures:** An FBX can resolve a unique exact texture filename elsewhere in its own asset, ignoring case. Ambiguous matches aren't used. A missing color texture displays magenta in the preview and thumbnail; other missing maps are left out.
- Uncompressed/gzip `.blend` files can show embedded thumbnails without opening Blender. Install Blender for interactive `.blend` conversion; use `BLENDER_EXE` if discovery fails. Three.js loads from `esm.sh` on first 3D use; 3D viewing requires an internet connection and WebGL 2. The Python server needs no packages.
- **Review media:** Click Compare in the image toolbar to hold the current image as A, open another image, then click Compare again to view them side by side or with a slider. The hub also offers pixel/channel inspection, zoom and tiling, audio A/B and waveform, video playback and frame capture, and bounded, read-only text/Markdown previews. Media playback depends on browser codec support. On Windows, use the folder icon to the right of the inspector tabs to find the original file.
- **Draw and attach:** Click **✎ 스케치** to draw on the full image. In Image Studio, select **✂ 영역 따기** and drag a rectangle to sketch on just that area. A 3D view can also be captured for sketching. Attach PNG, JPEG, or WebP by picking, pasting, or dropping. Each attachment appears as a numbered preview above the review note and is cited in the text as `#1`, `#2`. Label an attachment as a sketch, markup, reference, or photo. Save sketches as review attachments or save a new image version alongside the original. Overwriting a supported still image is a separate, confirmed action.
- **Deliver:** Preview and download selected files or collections as ZIP, print a contact sheet, check exact duplicates, or export review JSON. In Settings, choose **Upload AI-generated files** to add files to the AI-generated inbox without unpacking archives. The **AI Generation** filter includes files from supported tools such as Meshy.

## AI Review Handoff

1. Open **Review** and choose a verdict. Write the issue and expected result in **Reason**, or add a note to a requested option. Paste or drop an image into a field or use its photo or sketch action. Attachments save immediately and insert a numbered reference such as `#1`. Select a number to cite it again, or remove the attachment to renumber later references. Save the answer with **Save review** or `Ctrl+Enter`.
2. The red badge counts each asset once: an unanswered AI request or a saved review that still needs to be sent. Open your AI CLI in [Tern](https://github.com/stencil-hq/tern) with the project as its working directory and make sure the native `tern` executable is on `PATH`.
3. Open **AI delivery**. **Review queue** holds unanswered requests and unsent reviews; **Delivery history** shows the last delivered review per asset, newest first. Opening it sends nothing. Choose a target and send one review or a batch. To deliver manually, choose **Copy results**, paste into your AI session, then mark the copied results as delivered. Corrections return to the queue without changing the delivered copy.
4. The prompt contains saved notes, relative asset paths and **absolute local attachment paths**, not the attachment bytes. Attachments are listed as `[#1] kind: path`, so a `#1` in the note points at one file. Send to a trusted target. A “sent” result means Tern accepted paste and Enter, or a configured webhook returned success; it does not mean the AI read or completed the work.

No Tern connection is required for manual copy or MCP. Tern discovery uses the window selected by `tern ls` and doesn't automatically send to an unrelated project or a generic terminal. A configured `ai_dispatch` can instead offer an explicitly selected webhook target. Replace the example's `null` with `{"webhook_url":"https://example.com/review-inbox","label":"Team AI"}` to enable it. The hub posts JSON `{"text":"..."}` to the exact URL without following redirects. Use HTTPS (loopback HTTP is allowed for local services), without URL credentials, a query, or a fragment.

### Review inbox

![Review queue with two requests, numbered concept previews, and a recommended choice](docs/screenshots/review-inbox.png)

An AI can ask you to look at its work instead of waiting for you to find it. It calls the MCP tool `request_asset_review` (or `POST /api/review-inbox`) with the asset and a short note, and the asset shows up under **AI 전달 → 검토 대기** with the red badge.

- Each card shows the AI's note and lets you choose **승인** (Approve), **수정요청** (Changes requested), or **보류** (Hold), write the review, and save without leaving the form. Click the thumbnail, asset name, or path to open the asset in the catalog. Click a **그림** number or picture link to change the center preview while you keep writing. The inbox moves beside the preview the first time you open a picture; the form stays open with your draft. Use **리뷰로 돌아가기** after following a link to another asset.
- The review tab and inbox show the AI's request before your answer. Numbered links open the matching request pictures. The AI's suggested options have a thumbs-up mark labeled **AI 추천**; they start checked, and after saving, your picks take precedence. Open **+ 메모 수정** on an option, even when it is unchecked. **기타** (Other) has one text field and no separate note. Enter or Escape closes an option note to a short preview; Shift+Enter adds a line. **리뷰 저장** saves the whole review. **이유** (Reason) is available even without options. Previous review memos stay visible and read-only.
- Use the paperclip, paste, or drop to put numbered photo references in an option note or the reason. The pencil opens the image or 3D view for a sketch and puts its `#N` back in the same field.
- The send icon (**지금 바로 AI에 전달**) sends only saved reviews and tells the AI how many requests are still unanswered. **저장 후 바로 전송** saves and sends one card. **×** on a request dismisses it without reviewing it. Hover an icon for its name.

For local automation, `GET /api/review-inbox?scope=all|waiting|reviewed` lists requests, `POST /api/review-inbox` queues `{"items":[{"asset_id":...,"summary":...,"file":...}]}`, and `POST /api/review-inbox/dismiss` takes `{"asset_ids":[...]}`. `POST /api/ai/send` accepts the statuses `inbox_reviewed` (reviewed requests) and `actionable` (those plus unsent reviews).

For local automation, `GET /api/ai/status` lists available targets and queue counts; `GET /api/reviews` lists queue entries. `POST /api/ai/send` accepts `target_id`, `status`, `unsent_only`, `asset_ids` and `dry_run`. A dry run returns the prompt and `review_versions` without sending anything; after manual delivery, post `{"mark_sent":true,"review_versions":...}` to mark only those versions. `GET /api/ai/mcp-config` returns the same snippets as the dialog. Mutating requests need `X-Asset-Hub: 1`, like other hub API writes.

### Connect over MCP

Open the **설정** (Settings) gear to the left of **AI 전달**, expand **MCP 연결 설정** (MCP setup), and copy the snippet for your client. The same gear lets you view or copy machine-readable JSON. Merge the snippet into your client's MCP configuration and reload the client:

| Client | Configuration |
| --- | --- |
| omp | `.omp/mcp.json` |
| Claude Code | `.mcp.json` |
| Codex | `~/.codex/config.toml` (TOML) |
| Cursor | `.cursor/mcp.json` |

To print a JSON config from the command line:

```bash
python -B mcp_server.py --config path/to/hub_config.json --print-config claude
```

Use `omp`, `claude`, `codex`, `cursor`, or `generic` (the default). For Codex, use the dialog's native TOML snippet if editing `config.toml` directly. The MCP process uses Python 3.11+ with no packages to install. It accepts standard newline-delimited JSON and `Content-Length`-framed stdio on MCP `2024-11-05` or `2025-03-26`. Config lookup is `--config`, then `GAMEASSETHUB_CONFIG`, then `hub_config.json` under `--root` or beside the script. Pass `--root` if the web server uses `--repo-root`; the generated snippets preserve the web server's active project and state settings.

The `game-asset-hub` tools are `list_pending_reviews`, `get_asset_review`, `update_review_status`, `request_asset_review`, `acknowledge_review`, `list_assets`, and `get_hub_status`. The MCP process and web hub share the catalog and review store. Only grant access to a client you trust to read local asset metadata and update reviews.

`request_asset_review` accepts optional `question`, `options` (2–8 `{key, label}` entries with unique short keys such as `A`, `B`, `C`; `other` is reserved), and `recommended` (an array of option keys; a single key is also accepted, and `null` means none). Supply them on the single-asset call or separately in each `items` entry.

Use `files` to add up to 32 ordered `{path, caption}` entries from the reviewed asset. Use the exact project-relative path and a one-line caption (up to 240 characters, or `""`). The inbox opens the first listed file when you open the asset from the card. `file` still works as the single-entry form without a caption; don't send both. Each round keeps its own list.

In `summary`, `question`, or an option `label`, write `[[image:PROJECT/RELATIVE/FILE.png]]` for a preview link to an existing catalog file, even in another asset or an earlier round. Use `/` between folders. A bare filename links when it uniquely matches one of the request's `files` entries. Links point to the file at that path, not a frozen copy of its pixels. These links are separate from the reviewer's `#1` attachment references.

```json
{
  "asset_id_or_path": "Props/Lantern",
  "files": [
    {"path": "Assets/Props/Lantern/LanternFront.png", "caption": "Front with amber glass"},
    {"path": "Assets/Props/Lantern/LanternSide.png", "caption": "Side with handle bracket"}
  ],
  "summary": "Review LanternFront.png next to [[image:Assets/Props/Crate/CrateSide.png]].",
  "question": "Does the handle read from the side?",
  "options": [{"key": "A", "label": "Keep the bracket"}, {"key": "B", "label": "Thicken the bracket"}]
}
```

The inspector, inbox, and asset badge show the same round number and state: waiting, saved but unsent, sent, received, handled, or corrected and ready to resend. Sending preserves a read-only copy. Use **답변 고치기** to reopen the editor; edits do not change what was already sent. A new request closes the previous round and keeps it in history.

The delivery prompt identifies each asset, its `round`, and its `answer_version`. Call `acknowledge_review` with those values (`asset_id_or_path`, `round`, `answer_version`), `state: "received"` and a one-line Korean progress `note`. When you finish, call it again with `state: "handled"` and a one-line result. Use the new answer version after a correction is sent; a stale acknowledgement cannot change the current round.

When a request or review has choice data, `list_pending_reviews` returns `choice` on its row, and `get_asset_review` returns it under `review.choice`: `question`, `options`, `picked`, `other`, `reason`, and `recommended` (always an array). `option_notes` maps lettered options to text. An older separate Other note is appended to `other` when the review is read. `other_checked` is true if Other was selected without text. The previous memo stays separate and can still be updated through MCP's `note` argument. AI delivery includes the picks, recommendations, notes, reason, and picture refs.

A new request for the same asset starts a new round and stays in the inbox until that round is saved. It does not reuse the old status, answer, or images when delivering to the AI. Past rounds remain available in the inspector's **이전 검토** and in `get_asset_review` under `review.history` (`kind: "round"`).

Recommendations left pre-checked are saved in `picked` with `used_precheck: true` and sent as **선택 (추천 그대로)**. A deliberate selection does not carry that marker, even if it matches the recommendation. Clearing all selections saves `picked: []` and sends each option as unselected.

### Preference log

In **Settings → Preference log**, turn on **Log review answers** to keep a local history from the next new or changed answer. It is off by default. Leave the folder blank to use the hub's state folder, or enter a full path to use another folder, such as an Obsidian vault.

The hub writes JSON Lines to `taste_log.jsonl` and Markdown to `YYYY-MM-DD.md` (one file per local day). Markdown includes the asset, verdict, choices, notes, and picture links. Links to pictures outside the export folder only work on this computer. Turning the log off keeps earlier entries; a write error never undoes the review. MCP's `get_hub_status` reports `config.taste_log` and `config.taste_enabled`.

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

Run `python -B -m unittest test_asset_hub` from the source folder. Node.js enables browser-module checks. With Python Playwright, Microsoft Edge, and internet access, set `ASSETHUB_BROWSER_TESTS=1` to also run browser scenarios. See the [contribution guide](CONTRIBUTING.md).

The studio layout was inspired by [Game Asset Manager](https://github.com/iam-aydin/Game-Asset-Manager). The 3D viewer uses [Three.js](https://threejs.org/), and the embedded thumbnail reader follows [Blender’s `.blend` file header and block format](https://github.com/blender/blender/blob/main/scripts/modules/_blendfile_header.py). The screenshots use procedural demo assets.

The bundled daylight HDR is Greg Zaal's [Lebombo](https://polyhaven.com/a/lebombo) from Poly Haven, redistributed under [CC0](https://polyhaven.com/license). The wireframe controls take inspiration from Blender's [Viewport Shading and X-Ray](https://docs.blender.org/manual/en/latest/editors/3dview/display/shading.html).

[GameDevHub](https://github.com/SoftHamzzi/GameDevHub) integrates this studio with a game-development workflow and the ProjectMap dashboard.

[GNU AGPL v3.0](LICENSE) · © 2026 SoftHamzzi · [GitHub](https://github.com/SoftHamzzi/GameAssetHub)
