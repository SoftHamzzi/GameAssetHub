# GameAssetHub

[![MIT License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](https://www.python.org/downloads/)
**English** · [한국어](README.ko.md)

A local game-asset browser and review studio. Point it at an ordinary folder to inspect models, compare images, and collect feedback. Your files stay where they are; the server needs only the Python standard library.

![Split studio with a solid quad wireframe and asset folders](docs/screenshots/wireframe-studio.png)

| Asset hierarchy and geometry | Recent files and review attachments |
| --- | --- |
| ![Blender files, renders, and geometry inspector](docs/screenshots/asset-hierarchy.png) | ![Recent files with parent badges and review attachments](docs/screenshots/recent-and-review.png) |

The current UI is in Korean. The labels below match the screen.

## Quickstart

Download or clone the source, then open a terminal in its folder. With Python 3.11+:

```sh
python server.py --dir "/path/to/my-assets"
```

On Windows, use a path such as `D:\Art\MyAssets` or pass the same options to `launch_hub.bat`. No config file is needed; this mode ignores config files and uses `<asset-folder>/.assethub/` for state. Add `--title "Prop Review"` or `--state-dir "../review-state"` to override the title or storage location. A relative state path is resolved from the chosen asset folder, not the terminal.

The browser opens at `http://127.0.0.1:8765` by default. If occupied, the server chooses a nearby port and prints the actual URL. Use `--port 0` for an OS-assigned port, `--no-browser` to skip opening the tab, and `Ctrl+C` to stop. The server binds to loopback only and is not intended for sharing on a network. Run one instance per state directory.

```sh
git clone https://github.com/SoftHamzzi/GameAssetHub.git
```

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

`state_dir` may be project-relative or absolute. It stores `reviews.json`, `markups/`, `thumbs/`, `collections.json`, and `saved_filters.json`. Back up the state directory if you want to keep reviews, attachments, and organization; thumbnail caches can be rebuilt. State is kept out of the catalog. If an existing project uses `_AssetHub/reviews.json` or `organization.json`, the old files are read until their replacement state is first written; they are not modified.

**Optional Unreal Engine integration:** instead of `roots`, you can configure any of `source_art`, `source_audio`, and `art_docs` for the legacy layout. With either root format, add `qa` (manifest directory), `content` (the UE Content directory), or both to show **리뷰 · UE**. Only `qa` enables reading `ContentPaths.json`, `C3_ItemModels.json`, and `C4_DeviceModels.json`; `content` lets the hub check package presence on disk. With neither key, there is no Unreal section or sync indicator. Linking is read-only and does not import assets or validate them in the engine.

## Features

- **Browse and organize:** Physical folder tree, split studio or grid-only layout, grid/list views, recent files with parent badges, search and filters, stars, nine themes, bulk review, virtual collections, saved filters, and disk-change notifications. Collections do not move files.
- **Inspect and compare:** WebGL previews for GLB, glTF, FBX, and OBJ with geometry, bounds, textures, materials, animation clips, turntable, lighting, and local HDR. Animation-only FBX, GLB, and glTF show the skeleton and auto-play the first clip. On a skinned mesh, **뼈대** shows joints through the mesh. Wireframe mode distinguishes visible outlines and quad-style edges from every triangle; X-Ray reveals hidden edges. Uncompressed/gzip `.blend` files can show embedded thumbnails without opening Blender. Install Blender for interactive `.blend` conversion; use `BLENDER_EXE` to point at an executable if discovery fails. Three.js loads from `esm.sh` on first 3D use; 3D viewing requires an internet connection and WebGL 2. The Python server itself needs no packages.
- **Review media:** Image A/B comparison (split or slider), pixel/channel inspection, zoom and tiling, audio A/B and waveform, video playback and frame capture, and bounded, read-only text/Markdown previews. Media playback depends on browser codec support. File and folder opening from the UI is Windows-only.
- **Draw and attach:** Click **✎ 스케치** to draw on the full image. In Image Studio, select **✂ 영역 따기** and drag a rectangle to sketch on just that area. A 3D view can also be captured for sketching. Attach PNG, JPEG, or WebP by picking, pasting, or dropping. Label an attachment as a sketch, markup, reference, or photo. Save sketches as review attachments or save a new image version alongside the original. Overwriting a supported still image is a separate, confirmed action.
- **Deliver:** Preview and download selected files or collections as ZIP, print a contact sheet, check exact duplicates, or export review JSON. Upload to asset folders or the Tripo inbox without unpacking archives.

## AI Review Handoff

1. In **리뷰** (Review), select **수정요청** (Changes requested), describe the issue and expected result, and add sketches or reference images if useful.
2. Click **리뷰 저장** (Save review). Attachments do not change the review status on their own.
3. Open **AI 전달** (AI Handoff). Copy the Markdown instructions for your chat, or use the JSON output for tooling. You can also copy instructions for just the selected asset. `GET /api/reviews/pending` returns saved changes-requested reviews.
4. Share only what you intend. Handoff output includes saved notes and can list **absolute local paths** for source files and attachments. It does not send anything to an AI provider; a tool on another machine cannot resolve your local paths automatically.

## Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| `/`, `?` | Search; list available shortcuts |
| `Ctrl+K` / `Cmd+K`, `Shift+F10` | Command palette; selected file or folder actions |
| `C`, `F`, `Shift+F` | Compare images; expand preview; fit active view |
| `Home`, `1`–`7` | Reset view; choose an axis while the 3D viewer is focused |
| `Space`, `Esc` | Play/pause focused media; close the current menu or dialog |
| `Ctrl+Enter` | Save the active review |
| `B` / `A` / `R` / `O` / `T` / `I` / `E` / `V` | Brush / arrow / rectangle / ellipse / text / eyedropper / eraser / pan in the drawing studio |
| `Ctrl+Z` / `Ctrl+Y` | Undo / redo a drawing action |

## Tests and credits

Run `python -B test_asset_hub.py` from the source folder. Install Node.js to include the browser-module syntax checks. With Python Playwright, Microsoft Edge, and internet access, set `ASSETHUB_BROWSER_TESTS=1` to also test GLB/glTF playback and the image sketch-to-crop flow.

The studio layout was inspired by [Game Asset Manager](https://github.com/iam-aydin/Game-Asset-Manager). The 3D viewer uses [Three.js](https://threejs.org/), and the embedded thumbnail reader follows [Blender’s `.blend` file header and block format](https://github.com/blender/blender/blob/main/scripts/modules/_blendfile_header.py). The screenshots use procedural demo assets.

[MIT License](LICENSE) · © 2026 SoftHamzzi · [GitHub](https://github.com/SoftHamzzi/GameAssetHub)
