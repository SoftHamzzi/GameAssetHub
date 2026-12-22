# Changelog

## Unreleased

## [1.2.0] - 2026-12-23

### Languages and libraries

- Use Korean, English, Japanese, or Simplified Chinese, or follow the browser's preferred language. Add languages with a translation file; incomplete or outdated packs are blocked with a reason and can export just the entries that need work.
- Link to Unreal Engine, Unity, Godot, or a custom engine, or leave linking off. Filter linked assets and copy engine-formatted paths from Info, alongside dedicated copy actions for texture and material metadata.
- Find generated files in the AI-generated inbox and filter assets from supported tools such as Meshy.
- Grid and List group files into collapsible sections, including 3D, Documents, Audio, and Other.
- Larger libraries reopen and refresh faster with a disposable SQLite cache for asset listings and embedded Blender thumbnails. The hub updates listing rows for affected assets when files are added, moved, or removed, not when an existing file is saved. Keep the cache on a local disk.
- On Windows with Python 3.12 or later, unchanged files are no longer rejected during duplicate scans, ZIP exports, image inspection, or Blender thumbnail generation.

### Review and delivery

- The Send to AI dialog separates the Review queue from Delivered and labels its send and copy actions. Review requests show numbered pictures and make AI-recommended choices easier to spot.
- Enable the optional preference log to save future review answers locally as JSON Lines and daily Markdown. It is off by default.
- After an update, one notice tells you whether to restart the hub or reload the page.

### Viewer and workspace

- Fly with W/A/S/D and Q/E, hold Shift to move faster, and drag to look around in first person while moving. Release the movement keys to orbit again.
- Related 3D settings are grouped, with visible slider values. The toolbar exposes normals, UV, and environment presets, and the Wireframe menu offers X-Ray, outline/quad-style edges, and all triangles.
- Light a model with the bundled CC0 daylight interior or a local Radiance HDR. Turning HDR off restores the previous background and lighting.
- Blender previews load again, with an embedded thumbnail fallback when conversion times out. FBX can find a uniquely named texture within the same asset; missing color textures appear magenta.
- Rotated folder and detail tabs sit on the preview side of thinner dividers. Dragging the file-list scrollbar no longer grabs the divider.

## [1.1.0]

- Attach several pictures with captions to one review request. Clicking a picture number changes the center preview and keeps the review you are writing. Earlier rounds show the pictures they were sent with.
- Open picture links that the AI writes in a request's note, question, or options. **리뷰로 돌아가기** (Back to review) returns to the original picture and your draft after you look at another asset.
- Dividers stay visible and are easier to grab. Vertical tabs just outside the folder and detail panels fold and unfold them, the middle tab shows only the preview or only the file list, and the hub keeps the layout the next time you open it.
- Saving a review without touching the pre-checked recommendation now sends those options, marked **선택 (추천 그대로)**. Clearing every check sends an answer with nothing selected.

## [1.0.0]

- Browse and filter nested asset folders, inspect media, and review requests from an AI.
- Collect selected options, notes, and reasons from reviews for later reference.
- See whether a review is waiting, sent, acknowledged, or handled. Corrections keep the sent copy, and new requests start a separate round.
- Check for new releases, read their notes, and update from a release ZIP or a clean Git clone.
