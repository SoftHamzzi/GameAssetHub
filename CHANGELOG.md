# Changelog

## [1.8.0] - 2026-12-30

- **Pictures in answers to questions.** Every open question takes pictures the way an asset review does: pick a file, drop it on the answer or paste it. Each picture has a number you can put into your text, a kind and a one-line memo, and opens large. A picture alone is an answer. Your AI gets the pictures with the answer.
- **A picture no longer zooms while one finger drags it.** In the large picture view on a tablet or a PC with a touch screen, a pinch whose first finger was lifted beside the picture was never counted as over. Every drag after it was read as a pinch until the page was opened again.

**When you update:**

- Restart the hub, then **start your AI sessions again**. A session that was open before runs the old tools and does not get the pictures when it reads an answer to a question with `get_asset_review`.
- If you added a language yourself, press **Export entries to update** in **Settings → Display** and fill in the new texts. Until then the hub uses your system language.

## [1.7.2] - 2026-12-29

### Answers reach your AI

- **Answers no longer pile up in your AI's input.** The hub used to paste the whole answer into the terminal. In omp a long one became an attachment (`#1`, `#2`, `#3`) that stayed in the input unsent, and the next answers landed on top of it.
- **omp gets your answers without its input.** With the hub's add-on for omp, an answer reaches the running session directly. The AI reads it at its next step, also in the middle of long work, and what you are typing there stays as it is. [How to turn it on](https://github.com/SoftHamzzi/GameAssetHub/blob/v1.7.2/README.md#answers-straight-into-omp).
- **Every other AI in a terminal gets one short line** for each delivery. The line names a file with the whole text, so the length of an answer no longer matters. The line still goes through the input there, so anything you have half typed in that terminal is sent along with it. If Tern types the line but does not confirm the Enter, and the line still shows in that terminal, the hub types nothing more there. The page tells you, and your answer stays saved.
- **What you wrote and picked comes first** in the text an AI gets, before the question and the options it already knows. Nothing in it is shortened.
- A delivery reminds the AI only of earlier answers it is late to confirm, no longer of one you sent a moment ago.

### Reviews and pictures

- **You can leave a new review whenever you like.** Once an answer was sent, the form stayed locked until the AI asked again. **Leave a new review** opens an empty form for the next round: your words, the result, tags, pictures and sketches. You save and send it like any answer, and the previous round stays in the review history as it was.
- **A new review you have not written in can be taken back.** **Cancel new review** returns you to the finished round, as it was. It is there while the new round is empty and unsent.
- **A picture no longer changes a finished answer.** A picture or 3D sketch attached after the AI had finished went into the old answer. It now opens a new, unsent round with that picture. **Edit answer** is offered only until the AI has finished.
- **A picture your browser can show can be attached.** A phone photo with the phone's own data after the picture, such as a Samsung one, was refused as not a valid image. So was a WebP saved as `.jpg`, as pictures from the web often are: it is now stored as `.webp`. Animated WebP, and a PNG or WebP with extra data at the end, are accepted too. GIF, BMP and AVIF are turned into PNG before upload. A file the browser cannot open, such as HEIC on Windows, and a refused one are now named with the reason.

**When you update:**

- If you use omp, [add the add-on once](https://github.com/SoftHamzzi/GameAssetHub/blob/v1.7.2/README.md#answers-straight-into-omp). Without it omp gets the short line, like any other AI.
- Restart the hub, then **start your omp sessions again** so that they load the add-on.
- If you added a language yourself, press **Export entries to update** in **Settings → Display** and fill in the new texts. Until then the hub uses your system language.

## [1.6.0] - 2026-12-28

- **An AI can ask you a question in words.** It no longer needs an asset: a question has a title, a few sentences, options with what speaks for and against each, and the AI's recommendation, which is picked beforehand. It can add how other games solved it, with a link to the source, and pictures of your project. You answer it in GameDevHub 2.0, or here at `/assethub/?of=questions`. You pick an option, write your own answer, or both. [How it works](https://github.com/SoftHamzzi/GameAssetHub/blob/v1.6.0/README.md#questions-in-words).
- **Questions have a page of their own.** The review queue, its counts and the notifications here are about assets only, so the two never mix. The hub still keeps the questions and the answers, and delivers them.
- **Save an answer, send it later.** **Save answer** keeps it. You can change it, save several and send them all at once, or press **Save and send now**. Questions asked together open as one list, one question at a time, and **Send saved answers** does not wait for the rest.
- **An answer goes back to the AI session that asked.** Answers for several sessions are sent to each one separately. When the session that asked is closed, the answer stays saved, nothing goes to another AI by itself, and you choose where to send it.
- **What you are writing is not lost.** Unsaved answers, to questions and to picture reviews, are kept while you type: in the browser at once, and in the hub when you pause. They are still there after you reload, close the tab or restart the hub, and you can go on with them on another device. When the AI asks again, your text is shown as **What you were writing last time**, and goes in only when you press **Insert here**. When you wrote in two places, the page asks which text to keep. AI sessions never get to read a draft.
- **The page says when another project's hub has its address.** A page that stayed open no longer saves an answer into the project that is open there now. It says so and keeps what you wrote.
- A dashboard on this computer that may show the hub can now also show it on your phone, at its own private address. Other pages of this computer cannot.
- **No AI session is missing from the list without a word.** When Tern was too busy to say what runs in one of your terminals, that session was left out while the others were listed, and nothing told you why. It is now in the list, marked **still checking**, and the page says that Tern has not answered yet. You can choose it and send: the hub asks Tern again first, waits longer for the answer, and sends nothing into a terminal without an AI. A session that was listed before gets the same mark while Tern is silent about it, and the one you chose stays chosen. After a reload, the AI you chose before comes back once Tern confirms that it is still the same one. Once Tern answers, the mark goes away by itself, and a terminal without an AI leaves the list.
- **Review queue** and **Delivery history** can no longer be pressed for nothing. A press while a delivery was still being finished was ignored, also right after the page had told you to look in the history. Both tabs are now dimmed for that moment.
- **A refused upload says why.** When the hub turned down a larger picture or file, for example because the original had changed or was gone, its answer often got lost on Windows, and the page could not tell you the reason. It now arrives. Only an upload of more than 64 MB, or one that takes more than five seconds, can still miss it. As before, nothing of a refused upload is saved.
- **An answer never goes to an AI you did not choose.** When the AI you had chosen was gone, the page switched to the recommended one by itself. It now leaves the choice open and says so. An AI that moved to another terminal stays chosen, and the terminal it left is not taken for it when another AI runs there.
- **Two hubs no longer share one port.** On Windows a second hub could start on a port that another hub was already serving, and you could end up in the wrong one. It now stops and names the port. It also no longer moves to a nearby port by itself: to run a second hub, give it its own number with `--port`.
- For AI clients: the new tools `ask_questions` and `withdraw_question`. `get_asset_review` and `acknowledge_review` take `question:ID`. `update_review_status` refuses a question, because only you can answer it. The existing tools keep their names.
- For your own scripts: `POST /api/review`, `POST /api/reviews/batch` and `POST /api/plugins/tags` now need `project`, the value that `GET /api/config` returns. Without it, or with that of another project, the change is refused with 409.

**When you update:**

- If you use GameDevHub, update it to 2.0 too. An older one does not show the questions.
- Restart the hub, then **start your AI sessions again**. A session that was open before runs the old tools and cannot ask questions.
- If you added a language yourself, press **Export entries to update** in **Settings → Display** and fill in the new texts. Until then the hub uses your system language.
- Saved reviews need no change. If you go back to 1.4 later, questions are listed there, but they cannot be answered.

## [1.4.2] - 2026-12-25

- **A slow Tern no longer looks like no AI.** While Tern is busy, your AI list and the session you picked stay, and you can still send. The page says that the check is taking long and repeats it by itself until Tern answers. It now tells apart a slow Tern, a closed Tern, a hub that does not answer, Tern not being installed, and no open AI session.
- **An answer the AI never confirmed is easy to see and send again.** **Delivery history** shows for each review where it went and whether the AI has not confirmed it yet, has received it, or has finished. When an answer pasted into a Tern session is not confirmed for five minutes, the **Reviews** badge counts it and a notice above the lists offers **Send all again**. Webhooks, answers you copied by hand and deliveries from before 1.4.2 are never counted as late, and neither is a project where no AI has ever asked for a review or confirmed one. It sends exactly the answers the badge counts; when one of them was confirmed or changed in the meantime, nothing goes out and the list shows what is new. When an answer was sent more than once, the history shows each delivery with its own destination and state.
- **When nobody can tell whether an answer arrived, the hub says so.** If Tern or a webhook breaks off in the middle of a delivery, or the hub stops there, the answer reads **May not have arrived** and counts on the badge. The hub never sends it again by itself. Look at your AI, then press **Send again** in **Delivery history**, or **Mark as delivered** if it is there. A webhook that answers with a 4xx status did not take the text, and the page says so with the status; when it fails in another way after the text went out, nobody can tell. [The rule for a webhook](README.md#ai-review-handoff).
- **One press is one delivery.** A page that is out of date, a second window, or a request that arrives twice or late never pastes an answer again. A refresh that fails after a delivery no longer makes the delivery look failed.
- **A short gap in the connection no longer empties your lists.** When the page misses an answer from the hub, the review list, the delivery history and the AI list stay on screen and load again by themselves, without a click. Only while the hub really cannot be reached does one line at the top of the page say so. When the hub stays away, that line says to check it or to close the page. A page whose first folder could not be read, or whose connection hangs, starts over by itself until the library is there.
- **Collections and long lists no longer freeze the page.** In a library of 15,000 files, deleting or clearing the collection on show stopped the page, for ten seconds or more on a busy or slow PC, because it drew a tile for every file. Tiles are now drawn as you scroll to them, never more than 600 of a kind at once, also after a jump to the end of a list. What you are looking at stays in its place when the list changes, and a change to a collection redraws only what it changed. Clearing a search and listing all files are as quick. When the hub refuses a change, for example because another tab deleted the collection, the page shows the collections as they are now.
- **Save and send now** sends only the answer you just saved. If another window or device changed it in between, nothing is sent and the page says so.
- A delivery waits longer for a busy Tern. If Tern does not answer, the message says that the answer is saved and was not sent, and the answer stays in the queue.
- An answer goes to the session that was chosen when you pressed the button, and never to a request or a corrected answer that came in after that.
- A round that a new request replaced reads **Closed by a new request** instead of completed, unless the AI had finished it.
- **Notifications on Android carry the hub's own icon** when the hub was installed with **Install app** in Chrome or Samsung Internet. Open the hub once on each phone after updating; notifications stay on, and one that was still waiting is not lost. [What to install](README.md#review-notifications).
- **Turning notifications on or off survives a lost connection.** While the hub has not answered, the switch keeps what you chose and says so, and the page settles it by itself. A device you removed or turned off is not brought back by an old request.
- The app's own page that says what to do when the PC is off now appears only for addresses under `/assethub/`. If you still open the hub by its old address without `/assethub/`, open it once while the PC is on and bookmark the new one.
- An answer that was sent but not confirmed now reads **Sent, not confirmed yet** instead of "Sent, AI is working".
- For AI clients: every delivery lists earlier answers that are still unconfirmed, and `get_hub_status`, `list_pending_reviews` and `request_asset_review` return them as `unconfirmed_answers`. Read each one that belongs to your work and call `acknowledge_review`. Each answer in a delivery has a number; pass it as `delivery`. Without it, a confirmation is refused when the answer went to more than one place; `get_asset_review` lists the deliveries.

**When you update:** restart the hub, then the sessions of your AI tools. Until such a session restarts, its MCP process runs the old version: nothing is lost, but its confirmation of an answer that you sent to two sessions can be shown at the other one. If you go back to 1.4.1 later, your answers and histories stay, and a delivery that failed or may not have arrived is shown there as sent.

## [1.4.1] - 2026-12-24

- **The text on a review picture card is never cut off.** A request now gives each file a short `caption` for its card (one line, up to 24 characters) and a full `description` (up to 600 characters). Cards grow to fit and no longer end in an ellipsis, and the card of the picture you switch to scrolls wholly into view.
- **The preview says which picture it is.** While a request is open, the preview of one of its files shows the number, such as **Image 3 / 8**, and the description. It follows every change of picture, also in the enlarged view, the image studio and a comparison, never covers the picture, and scrolls when the text is long.
- For AI clients: `request_asset_review` refuses a caption longer than 24 characters; put the rest in `description`. Reviews stored before this show their long caption as the description.

## [1.4.0] - 2026-12-24

- **Notifications for review requests.** Turn on **Settings → App and phone → Notify this device of review requests** on a phone, tablet or computer, and it tells you when an AI asks for a review, even while the hub's page is closed. Tapping it opens **Reviews**. Each device has its own switch, off at first, with a test button and a list where any device can be removed. [How to turn it on](README.md#review-notifications).
- The browser maker's notification service gets an empty message: no asset names, no text, no pictures. [What it can see](SECURITY.md#notifications).
- On an iPhone or iPad, notifications need iOS or iPadOS 16.4 and the hub added to the home screen.

## [1.3.1] - 2026-12-24

- A long name on a phone or tablet can be read to its end: drag it sideways. A soft edge shows that there is more. This works for file and clip names, folder paths, review requests and both sides of a comparison, and the drag never opens or changes what the name belongs to. A tap still does what it did.
- A model's triangles, vertices, meshes, bones and clips are listed under **Metadata** and no longer lie over the 3D stage, on a computer too.
- Buttons and lists on the stage stay inside their bar however long an animation or emitter name is, and no longer cover the grid size, the axes or each other.
- On a phone, the settings of a flipbook open whole instead of being cut off at the top of the stage, and a sound's name no longer runs under the enlarge button.
- A phone no longer loses its connection for a moment, or waits, when the PC is so busy that Tailscale answers slowly. The page keeps working while the address is checked again beside it.

## [1.3.0] - 2026-12-24

- **Works on phones and tablets.** The phone has its own layout with **Reviews**, **Files** and **Folders** at the bottom, one screen at a time. Swipe between a request's files, pinch into a picture or UV layout, turn a 3D model with a finger, play sounds, answer and deliver. The save buttons stay above the keyboard, and the back button closes what is open before it leaves a screen. A tablet shows two panels. The layout on a computer has not changed.
- **Installs as an app** on a computer, phone or tablet: **Settings → App and phone**. When the computer is off, the app says so instead of showing old contents.
- **Use on a phone** in the same place sets up a private address through Tailscale after showing what it will do, draws a code for the phone's camera, and can remove that address again. [Step by step](README.md#use-it-as-an-app).
- **Phone access is off until you turn it on for the project**, even if you already made a Tailscale address for the hub yourself. Press **Turn on phone access** once and that address works again. Only `https://` addresses made with `tailscale serve` work; plain `http://` ones and addresses opened with Funnel are refused.
- Another device can look at assets, save reviews, deliver them, and keep collections and searches. Uploads, settings, plugins, updates and opening files work only on the computer that runs the hub.
- An effect recording that takes more than 64 MB on a phone or 512 MB on a computer, packed or unpacked, is refused before it fills the memory.
- On a phone, text is sent compressed and pictures arrive in a smaller size until you zoom in (needs Pillow). An answer you have not saved survives the phone closing the app.
- An address that cannot be opened shows a readable page with a link to the hub.
- The hub's page is now at `/assethub/`. Links and bookmarks to the old address are passed on.
- Visual effects have their own place in the library. Record a Niagara effect from the open Unreal editor and the hub plays it on the 3D stage: turn around it, stop, scrub, loop, change the speed, switch emitters off, and compare with the engine's own picture. Notes and sketches work on the frame you see. [How to record, limits and file format](docs/fxrec.md).
- A sprite sheet such as `Blast_8x8.png` plays as a flipbook. Grid, frame count, speed, background and additive blending can be changed and are remembered for each file.
- **Settings → Plugins** installs plugins made by anyone, from a ZIP or a folder. A plugin starts off and shows what it can do before you turn it on. Two examples are included: a texture check and an Aseprite preview. [Make your own](docs/plugins.md) from the starter files Settings can create.
- Start with `--no-plugins` to open the hub without any plugin.
- A dashboard on the same computer can show the hub in a frame when you name it with `embed_origins` or `--embed-origin`.
- The address can choose how the page starts: `lang`, `theme`, `folders=0` and `details=0`. Your saved settings stay as they are.
- **Settings → Preference log** links to your own page for these records when you set `taste_url` in `hub_config.json`.
- The preference log lists a reviewed sound under `sounds` instead of `images`.
- On a busy Windows computer the page no longer stays blank because some of its files were refused.
- Sounds compare the same way pictures do: press **Compare** on one sound to hold it as A, open another and press it again, or select two sound cards and press **Compare**. Both waveforms share one time scale and one playhead; switch with **A** and **B** at the same position, swap them, or match their loudness. This replaces the Comparison deck A and B buttons.
- A sound's waveform now fills the preview, with each stereo channel, the original format, peak and loudness (LUFS). Click to seek, drag the ruler to loop a part, scroll to zoom.
- Audio cards show their waveform and have a play button. Once a sound is playing, moving to the next file with the arrow keys plays that one too.
- A button beside **Compare** adds the current time, or the looped part, to the review note.
- Files in a review request are named by what they are: sound, picture, video, 3D model, effect or file, in one count.
- In a review, pressing a file opens it and plays it at once: sounds, videos, model animations (the clip its caption names, or the first) and effects. Press it again to stop, or another to hear that one from its beginning. Keys **1** to **9** do the same.
- **Reviews** at the top right, formerly **AI delivery**, turns the whole screen into a review and then reads **Assets**: requests on the left, the files large in the middle with the request's other files below, your answer on the right. A saved request has a tinted background, a check and **Saved**, in the list and in the answer; an unsaved one says **Not saved**. The next request is one press away. **Esc**, the button or × returns you to the folder, file, camera and scroll position you left. It replaces the AI window.
- An answer you have not saved stays through a reload, and while you look at other requests.
- **Approve**, **Changes requested** and **Hold** are always in the answer form, with or without options, and start with none pressed. Choosing an option lights the matching one; the one you press always wins, and text or pictures never change it.
- Every request with options now offers **None of these** and **Other** after its own options. An option can carry `"result": "changes"` when choosing it asks for rework.
- The answer has one text box. It asks **What to fix**, and is folded to **+ Note** next to **Approve**. While the preference log is on it asks for the **Reason** instead; open forms follow the switch. Text already written in the other box still shows and is still delivered.
- Pressing a switch, a checkbox or a verdict no longer moves what is around it, in Settings and in the answer form. Each plugin is one row: its permissions, options and removal are in a dialog under **Details**, and a plugin you allowed before turns on without asking again.
- An answer can no longer be saved without a result, which left its request waiting and sent nothing.
- The preview's fold buttons no longer cover the controls above and below them.

## [1.2.2] - 2026-12-23

**On 1.0.0 or 1.1.0, the Update button cannot install this version.** Update once by hand: for a ZIP install, close the hub, download `GameAssetHub.zip` from this release and extract it over the hub's folder, replacing files; for a Git clone, run `git pull --ff-only`. Your assets, settings and reviews stay. Later updates work from the hub again.

**1.0.0·1.1.0 사용자:** **지금 업데이트**로는 설치되지 않습니다. 한 번만 직접 올려 주세요. ZIP으로 설치했다면 허브를 닫고 이 릴리스의 `GameAssetHub.zip`을 받아 허브 폴더에 덮어쓰고, Git 클론이라면 `git pull --ff-only`를 실행하세요. 에셋, 설정, 검토 기록은 그대로 남습니다.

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
