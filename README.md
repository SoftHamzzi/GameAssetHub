# GameAssetHub

[![AGPL-3.0 License](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](https://www.python.org/downloads/)
**English** · [한국어](README.ko.md)

A local game-asset browser and review studio. Point it at an ordinary folder to inspect models, compare images, and collect feedback. Your files stay where they are; the server needs only the Python standard library.

![Split studio with a solid quad wireframe and asset folders](docs/screenshots/wireframe-studio.png)

## Visual Tour

The current UI is in Korean. The labels in this guide match the screen.

| 3D models and wireframe | Asset hierarchy and `.blend` previews |
| --- | --- |
| ![Solid lantern with quad-style edges and geometry details](docs/screenshots/wireframe-studio.png) | ![Character library with a Blender thumbnail, concept art, and model details](docs/screenshots/asset-hierarchy.png) |
| **Animation and skeleton playback** | **Audio waveform deck** |
| ![Animated knight with bone overlay, clip picker, and timeline](docs/screenshots/animation-skeleton.png) | ![Sword sound in the waveform deck with playback and loop controls](docs/screenshots/audio-deck.png) |
| **Image sketch and crop studio** | **A/B image compare** |
| ![Concept art marked up with an arrow, ellipse, and text](docs/screenshots/image-sketch-editor.png) | ![Two versions of the character concept aligned on an overlay slider](docs/screenshots/image-compare.png) |
| **Review inspector** | **One-click AI delivery and MCP** |
| ![Changes-requested review whose note cites the #1 sketch and #2 reference previewed above it](docs/screenshots/review-inspector.png) | ![AI outbox with a recommended target and numbered attachments, next to MCP setup in Settings](docs/screenshots/ai-delivery-mcp.png) |

## Quick Start

### Option 1 (Recommended): Ask your AI agent

```text
Clone https://github.com/SoftHamzzi/GameAssetHub.git, create hub_config.json for this project's art and audio folders, register its game-asset-hub MCP server for my AI client, and start the local asset hub server.
```

### Option 2: Run it from the terminal

Download `GameAssetHub.zip` from [Releases](https://github.com/SoftHamzzi/GameAssetHub/releases/latest) and extract it, or clone the repository. Open a terminal in that folder. With Python 3.11+:

```sh
python server.py --dir "/path/to/my-assets"
```

On Windows, use a path such as `D:\Art\MyAssets` or pass the same options to `launch_hub.bat`. No config file is needed; this mode ignores config files and uses `<asset-folder>/.assethub/` for state. Add `--title "Prop Review"` or `--state-dir "../review-state"` to override the title or storage location. A relative state path is resolved from the chosen asset folder, not the terminal.

The browser opens at `http://127.0.0.1:8765` by default. If occupied, the server chooses a nearby port and prints the actual URL. Use `--port 0` for an OS-assigned port, `--no-browser` to skip opening the tab, and `Ctrl+C` to stop. The server binds to loopback only and is not intended for sharing on a network. Run one instance per state directory.

```sh
git clone https://github.com/SoftHamzzi/GameAssetHub.git
```

## Updates

When a newer published release is available, **업데이트** in the top bar opens its release notes. Choose **지금 업데이트** to install it, or use **설정 → 자동 업데이트** to change whether the hub installs automatically. Automatic updates are on by default for official ZIP installs and eligible Git clones. A cached update can install at startup; otherwise the hub checks in the background, caches results, and waits for open tabs to finish saving. If another hub process uses the same program folder, close it before installing. The hub restarts at the same URL. Reconnect an already running MCP client to use the new code.

The hub checks public GitHub release metadata without a token. An official ZIP install verifies the release's SHA-256 file before replacing program files and restores the previous files if the new server cannot start. An official Git clone must be clean and on a branch whose current commit is an ancestor of the published release tag. The hub fetches tags from the branch's configured remote (or `origin`) and fast-forwards only. Local changes, detached/diverged branches, nonofficial remotes, missing Git and copies bundled inside another repository disable updates; Settings shows what to do. Assets, hub configuration, and project state are not part of the update.

### Publishing a release

Change [`VERSION`](VERSION) and add a matching `## [x.y.z]` section to [`CHANGELOG.md`](CHANGELOG.md). Commit them with the release changes, then create and push the matching `v` tag, for example:

```sh
git tag -a v1.0.0 -m "GameAssetHub 1.0.0"
git push origin v1.0.0
```

The tag workflow runs tests on Windows and Linux and then publishes `GameAssetHub.zip`, its `.sha256` file, and the changelog section as the GitHub release notes. GitHub's generated source archives are not update packages.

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

**Optional Unreal Engine integration:** instead of `roots`, you can configure any of `source_art`, `source_audio`, and `art_docs` for the legacy layout. With either root format, add `qa` (manifest directory), `content` (the UE Content directory), or both to show **리뷰 · UE**. Only `qa` enables reading `ContentPaths.json`, `C3_ItemModels.json`, and `C4_DeviceModels.json`; `content` lets the hub check package presence on disk. With neither key, there is no Unreal section or sync indicator. Linking is read-only and does not import assets or validate them in the engine.

## Features

- **Browse and organize:** Physical folder tree, grid/list views, recent files with parent badges, search and filters, stars, nine themes, bulk review, virtual collections, saved filters, and disk-change notifications. Collections do not move files. The vertical **폴더** (Folders) and **상세** (Details) tabs sit just outside the panels near the top. Each arrow shows which way the panel will move when you press it. The middle tab has **↑ 파일 목록만** (files only) and **↓ 미리보기만** (preview only); **둘 다 보기** restores both. The hub remembers which panels are open. Drag a divider or focus it and press the matching arrow keys to resize.
- **Inspect and compare:** WebGL previews for GLB, glTF, FBX, and OBJ with geometry, bounds, textures, materials, animation clips, turntable, lighting, and local HDR. Animation-only FBX, GLB, and glTF show the skeleton and auto-play the first clip. On a skinned mesh, **뼈대** shows joints through the mesh. Wireframe mode distinguishes visible outlines and quad-style edges from every triangle; X-Ray reveals hidden edges. Uncompressed/gzip `.blend` files can show embedded thumbnails without opening Blender. Install Blender for interactive `.blend` conversion; use `BLENDER_EXE` to point at an executable if discovery fails. Three.js loads from `esm.sh` on first 3D use; 3D viewing requires an internet connection and WebGL 2. The Python server itself needs no packages.
- **Review media:** Click Compare in the image toolbar to hold the current image as A, open another image, then click Compare again to view them side by side or with a slider. The hub also offers pixel/channel inspection, zoom and tiling, audio A/B and waveform, video playback and frame capture, and bounded, read-only text/Markdown previews. Media playback depends on browser codec support. On Windows, use the folder icon to the right of the inspector tabs to find the original file.
- **Draw and attach:** Click **✎ 스케치** to draw on the full image. In Image Studio, select **✂ 영역 따기** and drag a rectangle to sketch on just that area. A 3D view can also be captured for sketching. Attach PNG, JPEG, or WebP by picking, pasting, or dropping. Each attachment appears as a numbered preview above the review note and is cited in the text as `#1`, `#2`. Label an attachment as a sketch, markup, reference, or photo. Save sketches as review attachments or save a new image version alongside the original. Overwriting a supported still image is a separate, confirmed action.
- **Deliver:** Preview and download selected files or collections as ZIP, print a contact sheet, check exact duplicates, or export review JSON. Upload to asset folders or the Tripo inbox without unpacking archives.

## AI Review Handoff

1. In **리뷰** (Review), write the issue and expected result. The first note or attachment switches an unreviewed asset to **수정요청** (Changes requested). Paste (`Ctrl+V`) or drop an image onto the note, or add a sketch, photo, or reference through **+ 첨부**. Attachments save immediately: a numbered preview appears above the note and `#1`, `#2` goes into the text at the caret. Click a preview's number to cite it again, or its **×** to delete it; the note drops that number and shifts the later ones down. Save the note and status with **리뷰 저장** or `Ctrl+Enter`.
2. The red badge counts each asset once: saved Changes requested and Hold reviews that haven't been sent, plus assets an AI has queued for your review. Open your AI CLI in [Tern](https://github.com/stencil-hq/tern) with the project as its working directory and make sure the native `tern` executable is on `PATH`.
3. Click **AI 전달** (Send to AI) to open the dialog and review the queue. Opening it sends nothing. Check the target and use a send button inside the dialog to send one review or a batch. The hub recommends the requesting AI when it can identify it in this project, then a live AI in the project folder or a subfolder. Your chosen target is remembered in this browser. To deliver manually, use **프롬프트 복사** (Copy prompt), paste it into your AI session, then click **복사한 리뷰 전달 완료** (Mark copied reviews sent). Editing a pending review queues it again.
4. The prompt contains saved notes, relative asset paths and **absolute local attachment paths**, not the attachment bytes. Attachments are listed as `[#1] kind: path`, so a `#1` in the note points at one file. Send to a trusted target. A “sent” result means Tern accepted paste and Enter, or a configured webhook returned success; it does not mean the AI read or completed the work.

No Tern connection is required for manual copy or MCP. Tern discovery uses the window selected by `tern ls` and doesn't automatically send to an unrelated project or a generic terminal. A configured `ai_dispatch` can instead offer an explicitly selected webhook target. Replace the example's `null` with `{"webhook_url":"https://example.com/review-inbox","label":"Team AI"}` to enable it. The hub posts JSON `{"text":"..."}` to the exact URL without following redirects. Use HTTPS (loopback HTTP is allowed for local services), without URL credentials, a query, or a fragment.

### Review inbox

![Review inbox with an unreviewed crate and a knight card whose note cites its #1 sketch](docs/screenshots/review-inbox.png)

An AI can ask you to look at its work instead of waiting for you to find it. It calls the MCP tool `request_asset_review` (or `POST /api/review-inbox`) with the asset and a short note, and the asset shows up under **AI 전달 → 검토 대기** with the red badge.

- Each card shows the AI's note and lets you choose **승인** (Approve), **수정요청** (Changes requested), or **보류** (Hold), write the review, and save without leaving the form. Click the thumbnail, asset name, or path to open the asset in the catalog. Click a **그림** number or picture link to change the center preview while you keep writing. The inbox moves beside the preview the first time you open a picture; the form stays open with your draft. Use **리뷰로 돌아가기** after following a link to another asset.
- Both editors show the AI's request. The AI's suggested picks start checked and marked **추천** (Recommended); after saving, your picks take precedence. Open **+ 메모 수정** on a lettered option, even when it is unchecked. **기타** (Other) has one text field and no separate note. Enter or Escape closes an option note to a short preview; Shift+Enter adds a line. **리뷰 저장** saves the whole review. **이유** (Reason) is available even without options. Previous review memos stay visible and read-only.
- Use the paperclip, paste, or drop to put numbered photo references in an option note or the reason. The pencil opens the image or 3D view for a sketch and puts its `#N` back in the same field.
- **검토한 N건 AI 전달** sends only the cards you have reviewed and tells the AI how many requests are still unreviewed. **저장 후 바로 전송** saves and sends one card. **×** on a card removes the request without reviewing it.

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
  "asset_id_or_path": "Environment/HotelKit",
  "files": [
    {"path": "SourceArt/Environment/HotelKit/Review/Tee.png", "caption": "옆길에서 본 모습"},
    {"path": "SourceArt/Environment/HotelKit/Review/Joints.png", "caption": "큰길 이음새"},
    {"path": "SourceArt/Environment/HotelKit/Review/Lamp.png", "caption": "아래에서 본 등 자리"}
  ],
  "summary": "Joints.png를 먼저 봐 주세요. [[image:SourceArt/Environment/Lobby/Review/Arch.png]]와도 비교해 주세요.",
  "question": "Lamp.png의 등 위치가 자연스러운가요?",
  "options": [{"key": "A", "label": "Tee.png 그대로"}, {"key": "B", "label": "등을 가운데로 옮기기"}]
}
```

The inspector, inbox, and asset badge show the same round number and state: waiting, saved but unsent, sent, received, handled, or corrected and ready to resend. Sending preserves a read-only copy. Use **답변 고치기** to reopen the editor; edits do not change what was already sent. A new request closes the previous round and keeps it in history.

The delivery prompt identifies each asset, its `round`, and its `answer_version`. Call `acknowledge_review` with those values (`asset_id_or_path`, `round`, `answer_version`), `state: "received"` and a one-line Korean progress `note`. When you finish, call it again with `state: "handled"` and a one-line result. Use the new answer version after a correction is sent; a stale acknowledgement cannot change the current round.

When a request or review has choice data, `list_pending_reviews` returns `choice` on its row, and `get_asset_review` returns it under `review.choice`: `question`, `options`, `picked`, `other`, `reason`, and `recommended` (always an array). `option_notes` maps lettered options to text. An older separate Other note is appended to `other` when the review is read. `other_checked` is true if Other was selected without text. The previous memo stays separate and can still be updated through MCP's `note` argument. AI delivery includes the picks, recommendations, notes, reason, and picture refs.

A new request for the same asset starts a new round and stays in the inbox until that round is saved. It does not reuse the old status, answer, or images when delivering to the AI. Past rounds remain available in the inspector's **이전 검토** and in `get_asset_review` under `review.history` (`kind: "round"`).

Saving a changed approval, change request, or hold with a pick, an explicit empty selection, or a text answer appends a UTF-8 JSON line to `taste_log.jsonl` in the hub state directory. Recommendations left pre-checked are saved in `picked` with `used_precheck: true` and sent as **선택 (추천 그대로)**. A deliberate selection does not carry that marker, even if it matches the recommendation. Clearing all selections saves `picked: []` and sends each option as unselected. The optional `option_images` maps option-note keys to project-relative attachment paths; images referenced in the reason or Other text follow the focused file in `images`. An unchanged save does not append. `get_hub_status` reports `config.taste_log`.

## Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| `/`, `?` | Search; list available shortcuts |
| `Ctrl+K` / `Cmd+K`, `Shift+F10` | Command palette; selected file or folder actions |
| `F`, `Shift+F` | Expand preview; fit active view |
| `Home`, `1`–`7` | Reset view; choose an axis while the 3D viewer is focused |
| `Space`, `Esc` | Play/pause focused media; close the current menu or dialog |
| `Ctrl+Enter` | Save the active review |
| `B` / `A` / `R` / `O` / `T` / `I` / `E` / `V` | Brush / arrow / rectangle / ellipse / text / eyedropper / eraser / pan in the drawing studio |
| `Ctrl+Z` / `Ctrl+Y` | Undo / redo a drawing action |

## Tests and credits

Run `python -B test_asset_hub.py` from the source folder. Install Node.js to include the browser-module syntax checks. With Python Playwright, Microsoft Edge, and internet access, set `ASSETHUB_BROWSER_TESTS=1` to also test GLB/glTF playback and the image sketch-to-crop flow.

The studio layout was inspired by [Game Asset Manager](https://github.com/iam-aydin/Game-Asset-Manager). The 3D viewer uses [Three.js](https://threejs.org/), and the embedded thumbnail reader follows [Blender’s `.blend` file header and block format](https://github.com/blender/blender/blob/main/scripts/modules/_blendfile_header.py). The screenshots use procedural demo assets.

[GameDevHub](https://github.com/SoftHamzzi/GameDevHub) integrates this studio with a game-development workflow and the ProjectMap dashboard.

[GNU AGPL v3.0](LICENSE) · © 2026 SoftHamzzi · [GitHub](https://github.com/SoftHamzzi/GameAssetHub)
