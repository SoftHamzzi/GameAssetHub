# Changelog

## [1.2.2] - 2026-12-23

**On 1.0.0 or 1.1.0, the Update button cannot install this version.** Update once by hand: for a ZIP install, close the hub, download `GameAssetHub.zip` from this release and extract it over the hub's folder, replacing files; for a Git clone, run `git pull --ff-only`. Your assets, settings and reviews stay. Later updates work from the hub again.

**1.0.0·1.1.0 사용자:** **지금 업데이트**로는 설치되지 않습니다. 한 번만 직접 올려 주세요. ZIP으로 설치했다면 허브를 닫고 이 릴리스의 `GameAssetHub.zip`을 받아 허브 폴더에 덮어쓰고, Git 클론이라면 `git pull --ff-only`를 실행하세요. 애셋, 설정, 검토 기록은 그대로 남습니다.

- 1.2.1 was published without its download files, so no install could update to it. It looked as if there was nothing newer.
- When a newer release has no download files, **Settings → Version and updates** now says so instead of staying silent.
- When an automatic update cannot use a release's files, Settings now shows why.
- Includes everything listed under 1.2.1.

## [1.2.1] - 2026-12-23

- Auto refresh no longer makes the page flicker: the hub reacts only to real changes, and a refresh (automatic or manual) updates just the files that changed while keeping the preview, scroll position, selection and anything you are typing.
- The Send to AI dialog scrolls in one place; the send buttons stay pinned at the bottom.
- A picture's thumbnail, caption row and **Image N** links now act as one: pointing at any of them highlights all of them and shows the magnifier on the thumbnail. The delivered tab shows the request and these links too, instead of raw picture paths.
- **Save review** turns into a grey **Saved** until the answer changes, and the asset's review tab has **Save and send now** too.
- Press **UV** in the 3D preview to slide in the model's UV layout beside it (above it in a narrow preview): one colour per material, the base color texture or checker behind it, a UV set picker, zoom and pan, and a marker for the point under the pointer on the model. Press **UV** again to close it.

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
