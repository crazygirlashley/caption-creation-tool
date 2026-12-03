# Caption Creator

[![Latest release](https://img.shields.io/github/v/release/crazygirlashley/caption-creation-tool)](https://github.com/crazygirlashley/caption-creation-tool/releases/latest)

A Windows desktop app for creating X-Change-style captioned images, animated GIFs, and MP4 videos. Place a styled text panel beside any image, overlay title and tagline text, apply pill color presets, and send the finished output directly to DeviantArt.

> **🔞 Adults only (18+).** Caption Creator is made for adult (NSFW) caption art and is intended for a mature audience: **Find Online** searches adult websites and can show explicit images, and the **AI writer** can produce sexually explicit text. The app asks you to confirm you're 18 or older the first time it starts. Only use it where viewing adult content is legal for you.

---


**Start page:** the app opens on a start page with four ways in — Write a story,
Open a picture, Make one with AI, Find one online — and your recent pictures and
projects. Turn it off with the checkbox at its foot; **File → Start page** shows it
any time. Saved files and other news appear as a note at the bottom-right that
fades away (Saved notes have **Show in folder**).

## Screenshots

**Start page** — four ways in, and your recent pictures and projects:

![Start page](docs/screenshots/28-start-page.png)

**Caption Builder** — a picture with its caption panel (a *cga*-style format, panel color picked from the picture):

![Caption Builder with a cga-style caption](docs/screenshots/01-caption-builder-cga.png)

**Format gallery** — the button beside the format list draws every format on your picture with your caption; click one to use it:

![Format gallery](docs/screenshots/29-format-gallery.png)

**X-Change format** — title and tagline on the picture, pill presets, and a wide picture captioned below (Vertical):

![X-Change caption in the Caption Builder](docs/screenshots/02-caption-builder-xchange.png)

**Editor** — a full-width writing view; **Write with AI** opens as a panel beside the story it writes (here with three takes to choose from):

![Editor with the AI writing panel](docs/screenshots/03-editor-ai-writing.png)

**Write with AI** — story length (from ~60 to 1000+ words), writing style, an **X-Change pill** choice that writes a proper X-Change story for that pill, **Write to fit the picture**, and **Takes** — write 2 or 3 versions and flip between them:

![Write with AI dialog](docs/screenshots/04-write-with-ai.png)

**Find Online** — search for a picture or GIF to caption, with Single person only, No text and Hide used filters (Mature off here):

![Find Online search results](docs/screenshots/05-find-online.png)

**Standard format** — picture on the left, styled text panel on the right:

![Standard format](docs/screenshots/07-standard-format.png)

**Themed formats** — Goth, Bimbo, Sissy, Magic and Hypno, each with its own fonts, colors, panel pattern, title and tagline:

![The five themed formats](docs/screenshots/26-themed-formats.png)

**Text Message format** — the caption as a phone chat, with emoji:

![Text Message format](docs/screenshots/08-text-message-format.png)

**Text Boxes format** — Photoshop-style text boxes placed right on the picture, with box styles, outlines, backgrounds and layout tools:

![Text Boxes format](docs/screenshots/09-text-boxes-format.png)

**Inline styling** — `*italic*`, `**bold**` and "dialogue in its own color":

![Inline styling and dialogue color](docs/screenshots/13-inline-styling.png)

**Before & after** — a "before" picture beside (or above) the "after" one (Image tab):

![Before and after](docs/screenshots/10-before-and-after.png)

**Image framing and censor boxes** — zoom and pan the picture, and blur, pixelate or bar out parts of it (Image tab):

![Censor box and framing](docs/screenshots/11-censor-and-framing.png)

**Watermark** — an image and/or text watermark ("@yourname"), any corner, with opacity:

![Watermark tab](docs/screenshots/12-watermark-and-text-watermark.png)

**Animated GIFs and videos** — trim frames, change speed, keep every Nth frame, Output Size Override, GIF compression and a live size estimate:

![GIF controls](docs/screenshots/14-gif-trim-speed-size.png)

**Fit under 80 MB** — finds settings that fit DeviantArt's limit, and offers to drop frames or shorten when nothing else will:

![Fit under 80 MB choice](docs/screenshots/24-fit-under-80mb.png)

**Long story** — the full story goes in the DeviantArt description; choose what goes on the picture:

![Long story: text on the image](docs/screenshots/16-long-story-text-on-image.png)

**Comic Strip** — several pictures as a strip or page, with captions and speech bubbles placed by face:

![Comic Strip](docs/screenshots/17-comic-strip.png)

**Create Animation** — bring a still picture to life, change one picture into another, or describe it and let the AI plan it:

![Create Animation](docs/screenshots/18-create-animation.png)

**Spell check & grammar hints** — as you type, in the Editor and caption boxes:

![Spell check](docs/screenshots/25-spell-check.png)

**Author styles** — paste in stories you've written (or any author's), let the AI build a style profile, and pick "Author: …" under Style to have it write like them:

![Author styles](docs/screenshots/27-author-styles.png)

**AI writer settings** — runs on your own computer (Ollama, LM Studio, KoboldCpp, …), with an optional picture model:

![AI writer settings](docs/screenshots/23-ai-writer-settings.png)

**Send to DeviantArt** — title, description, suggested tags you click on and off, mature rating, gallery folders, AI flag, and **Post later**:

![Send to DeviantArt](docs/screenshots/21-send-to-deviantart.png)

**Posting queue** — posts scheduled with Post later, posted to your gallery when their time comes (File → DeviantArt posting queue):

![DeviantArt posting queue](docs/screenshots/31-posting-queue.png)

**Batch** — caption a whole folder: each picture gets a caption written to fit it and is saved in the current format, numbered as series parts (File → Batch: caption a folder):

![Batch: caption a folder](docs/screenshots/30-batch.png)

**Series** — number your parts and title them automatically:

![Series](docs/screenshots/22-series.png)

**Theme editor** — make your own theme, with its own colors and background picture:

![Theme editor](docs/screenshots/19-theme-editor.png)

**Keyboard shortcuts** — Ctrl+/ anywhere:

![Keyboard shortcuts](docs/screenshots/32-keyboard-shortcuts.png)

**What's new** — shown once after each update:

![What's new window](docs/screenshots/20-whats-new.png)

**Themes** — the eight themes that ship with the app (⚙ Settings → Look & theme), or make your own:

![The app in each built-in theme](docs/screenshots/06-themes.png)

<sub>Example photos: [*Curly hair and freckles man*](https://commons.wikimedia.org/wiki/File:Curly_hair_and_freckles_man_(Unsplash).jpg) (Unsplash, CC0); [*Summer dress*](https://commons.wikimedia.org/wiki/File:Summer_dress_(5634765615).jpg) by USAID Africa Bureau (public domain); [*Woman in a red yukata in Gion, Kyoto*](https://commons.wikimedia.org/wiki/File:Portrait_photograph_of_a_walking_woman_wearing_a_red_yukata_with_an_oil-paper_umbrella,_in_Gion,_Kyoto,_Japan.jpg) by Basile Morin ([CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)). The captions are made-up examples.</sub>

---

## Features

- **App background** — an image or animated GIF behind the Editor and the Caption Builder, whose panels float on it as cards (the preview window itself stays plain so it doesn't compete with your image), **fit to the window** or **tiled** as a repeating pattern. Backgrounds belong to themes (Bimbo: an animated pink glitter sky): change one — picture or GIF, fill or repeat, **size**, **fade** and animation — by making your own theme in the **Theme Editor**
- **Editor, Caption Builder, AI Art and Find Online views** — the toolbar's **✍ Editor / 🖼 Caption Builder / 🎨 AI Art / 🔎 Find Online** buttons (Ctrl+1 to Ctrl+4) switch between a focused writing view, the image builder, the AI picture maker and the web search. The Editor is a full-width writing space for the caption story with the AI tools as one-click buttons (write from a prompt, Smooth & polish, Shorten to fit, Add more detail, Fix spelling & grammar, custom instruction), spell check, a live word count that says whether the text fits beside the image at a readable size (text at least **20 px** tall in the exported image — exports are viewed at full size, so it's an absolute size; change it with **Readable text size** in the Editor's sidebar), and a small live preview of the caption on the image. Both views edit the same caption; the app reopens in whichever you used last
- **Standard format** — image on the left, styled text panel on the right
- **X-Change format** — adds title (top-left overlay), tagline (bottom-left overlay), and pill color presets matching real X-Change Maker styling; the title names the pill ("X-Change", "X-Change Plus", "X-Change X-Tra Strength"…), and it, the tagline and the watermark scale with the picture so they look the same on a small GIF and a full-size 1080p clip
- **Text Message format** — renders the caption as a phone-style chat: build a list of messages, mark each as sent by you or the other person, reorder them, and toggle your bubbles between iMessage Blue and SMS Green
- **Pill presets** — Pink, Blue, and Purple with matching background and stroke colors
- **Caption panel** — auto-fit text sizing (measured at the final output resolution, so fitted text never spills past the panel; words too long for the panel, like URLs, wrap mid-word), fractional font sizes in 0.25 steps (any value can be typed), left/center/right alignment, bold, stroke; choose from every font installed on your system. Caption text is drawn at full output resolution rather than upscaled with the image, so it stays sharp on small sources
- **Caption side** — for horizontal-layout formats, place the caption panel to the left or right of the image (defaults to right); hidden for vertical-layout formats, which always caption below the image
- **Format gallery** — the button beside the format list shows every format drawn on your picture with your caption (filled in as each is drawn); click one to use it. Your own tweaks are put back exactly as they were
- **Style undo** — in the Caption Builder, **Ctrl+Z / Ctrl+Y** outside the text boxes undo and redo changes to the look (fonts, colors, layout, framing, text boxes…); the caption text keeps its own undo in its box
- **Batch: caption a folder** — **File → Batch** opens each picture in a folder in turn, has the AI write a caption to fit it (needs the AI writer and a picture model — or uses your current caption for all), renders it in the current format and saves a PNG plus the story as a `.txt`. Give a series name to number them as parts ("Runway Week Part 1", "Part 2"…, also used as the header title). Pictures already used in a saved caption are skipped (on by default), and every save is logged as used. A small window shows progress, with **Stop**
- **Keyboard shortcuts** — **Ctrl+/** anywhere (or ⚙ Settings → Keyboard shortcuts) lists them all
- **Save/Save As formats** — tweak any format's settings and save them under the same name or as a brand-new format; new formats you create are personal and stay out of version control by default
- **Title & tagline sizes** — accept fractional sizes (0.5 steps, any value can be typed). **Scale title & tagline with image** (Header or Footer tab, saved with the format; off by default) treats the sizes as meant for a 400×300 image and scales them to the real one (by its relatively smaller side, so a tall, narrow clip doesn't get a giant title), so they keep the same proportion on a small GIF and a large photo; a title that would still be wider than the picture shrinks to fit, and a tagline shrinks before it wraps — the footer-linked watermark follows
- **X-Change text effects** — drop shadow and stroke on all overlaid text; defaults to Tahoma Bold for the caption body and Aardvark Cafe for the title and tagline (optional install)
- **Watermark** — auto-loads a single image from the `watermark/` folder; scales to 2× the footer font size when the footer is enabled, or, while the footer is off, to 1/6 of the image's height (**Auto**, the default — the watermark keeps the same proportions on any size source). Typing a height into the Watermark Height field switches Auto off and keeps that manual size; re-check Auto to go back to scaling with the image
- **Watermark position & opacity** — put the watermark in any corner of the image (Watermark tab → Position) and fade it (Opacity, 10–100%); the title and tagline move aside so they never sit on top of it
- **Text watermark** — Watermark tab → **Text** adds a signature such as `@yourname` (its own font and color, remembered between sessions), beside the image watermark or on its own, in the same corner and opacity
- **Inline styling** — in the caption, `*word*` is drawn in *italics* and `**word**` in **bold** (the asterisks aren't drawn; fonts without an italic style get a slanted version). Tick **Dialogue color** to draw "speech in quotes" in its own color. Auto-fit and "Shorten to fit" measure the styled text, so it still fits
- **Auto-contrast title & tagline** — when the part of the picture behind the title or tagline is busy or close to the text color, they get an outline automatically (Header/Footer tab, on by default; only when Stroke Width is 0). It's decided once per image, so GIF frames don't flicker
- **Image framing** — the **Image** tab zooms into the picture (up to 400%) and moves it inside its frame; you can also drag the picture in the preview and Ctrl+scroll over it to zoom. **☺ Zoom to face** frames the largest face for you. Saved with projects
- **Censor boxes** — Image tab → **Censor**: add blur, pixelate or solid-bar boxes, then drag and resize them on the preview (any format). They're applied to every GIF frame at the final output size, so they look the same on every export
- **Face-aware text** — new text boxes in the Text Boxes format keep clear of faces, and **Off faces** moves the selected box up or down until it doesn't cover one (uses the bundled YuNet face detector)
- **Text Boxes format** — no caption panel: Photoshop-style text boxes sit on top of the picture. Drag a box in the preview to move it (it snaps to the center lines), drag its right edge to change the width, drag the corner to resize the text; double-click the picture to add a box, Delete removes it, arrow keys nudge it. The **Text** tab (in place of Caption) sets each box's text, font, size, color, alignment, outline, shadow, and an optional box behind the text with its own color and opacity. `*italic*`/`**bold**` work in boxes. Boxes can be **speech** or **thought bubbles** — drag the round handle to point the tail — and plain boxes can be **rotated**; text can fade to a second color (**gradient**). ↶ / ↷ (Ctrl+Z / Ctrl+Y on the preview) undo and redo box changes. The Editor view is hidden in this format; saving the format keeps the boxes as a template
- **Text box layout tools** — while you drag a box it snaps to the picture's center lines, its edges (with a small margin) and the other boxes' edges and centers, with dashed guides showing what it lined up with (hold **Alt** to place it freely). Arrow keys nudge the selected box by one pixel of the exported picture (Shift = 10). **Ctrl+D** duplicates, **Ctrl+C / Ctrl+V** copy and paste boxes (also onto another picture), **Ctrl+] / Ctrl+[** bring forward / send backward, with Shift for all the way to the front / back; right-click a box for all of these
- **Saved box styles** — Text tab → **Style**: **Save…** keeps the selected box's look (font, colors, outline, shadow, box or bubble, rotation) under a name, and picking a name gives that look to the selected box, keeping its text and place. The text size is stored relative to the picture's height, so a style looks the same on small and large pictures. Also in the box's right-click menu
- **Create Animation** — **File → Create Animation…** makes an animation from still pictures, which then opens as your picture, ready for a caption. **Bring one picture to life**: slow zoom in or out (toward the face, if there is one), pan, pulse or shake, optionally playing forwards then back so it loops smoothly. **Change one picture into another**: crossfade, fade through white or black, wipe, slide, pixel dissolve, circle reveal, zoom through, or a **smoke bomb** — colored smoke bursts out, covers the first picture and drifts away to reveal the second (pick any smoke color). Set how long each picture shows, how long the change takes, and whether it changes back so the GIF loops. A live preview plays as you choose; with Before & after on, it starts as a before → after transition. Animations are kept in `animations/` as lossless WebP. Two AI modes:
  - **Describe it — the AI plans it**: write what should happen (*"hold on her, slowly zoom into her face, a jolt, then purple smoke reveals the after picture"*) and **Plan it** — your local AI writer turns it into a numbered list of steps (holds, zooms toward the face or a body part, pans, shakes, pulses, color flashes and any of the transitions, with colors and timings), previewed before you create it. A second picture is optional. Runs on the same local model as the AI writer, so it works on modest PCs
  - **AI video (ComfyUI)**: real AI-generated motion (*"she turns to the camera and smiles"*) from an image-to-video model such as Wan or LTX-Video running in [ComfyUI](https://www.comfy.org). These need an NVIDIA graphics card with roughly 8–24 GB of video memory, so ComfyUI can run on this PC, another PC on your network (start it with `--listen`), or a rented cloud GPU. **Set up…** takes ComfyUI's address and your own workflow exported with **Workflow → Export (API)**; your picture goes into its Load Image node and the description into its prompt (or wherever you put `%image%` / `%prompt%`), seeds are randomized, and width/height can follow your picture's shape. ComfyUI's own error messages (a missing model, an uninstalled node) are shown if it can't run. The finished clip — video, animated WebP/GIF, or frames — opens as your picture. **Allow explicit content** in the AI Video settings (off by default) decides whether videos may be explicit; off, explicit terms go into the workflow's negative prompt so videos stay suggestive. Before a sexual video is made, the picture model checks that everyone in the picture looks 18 or older — it's refused if anyone may be younger, and explicit content is only let through after that check; non-sexual motion is made for anyone
- **Make it more erotic** — **✨ AI Edit → Make it more erotic** (also a 🔥 button in the Editor's AI panel) rewrites the caption or selection hotter: more desire, tension, arousal and sensual detail, with steamier language, keeping what happens, the point of view and the final line. Only for stories about adults — it's refused when the story mentions someone under 18 or the picture model has flagged the picture.
- **Match the picture** — **✨ AI Edit → Match the picture** (also in the Editor's AI panel) fixes the story so the character ends up looking like the caption's picture. The picture model lists what it sees — hair, eyes, skin, body, makeup, each piece of clothing with its color, shoes and accessories — and the writer corrects only the final description where it disagrees (a miniskirt and red blouse become the photo's skin-tight jeans and pink crop top; red hair becomes blonde), leaving how they looked *before* the change, the plot, dialogue and length alone. Works on a selection too; Ctrl+Z undoes it. The picture's description is reused until the picture or its framing changes. Needs a picture model (⚙ Settings → AI writer → Picture model); the usual content rules apply.
- **Comic Strip** — **File → Comic Strip…** lays out several pictures (pick many at once) as comic panels. **Layouts:** a strip, a grid (choose the columns), or a comic-page template that fits your number of pictures — Big + 2, 2 over 1, 1 over 2, Big + 3, Splash + 3, 3 + splash, Big + 4, 2 over 3, Wide middle, Splash + 4, Manga page. The **Vertical** switch flips any layout between a wide page read left to right and a tall page read top to bottom. **Crop** each panel: a box in the panel's own shape over the picture — drag it, drag a corner, scroll to zoom (or *Whole picture*). Each panel has **Caption** and **Bubble** switches: a narration caption (a yellow box inside the top or bottom, or a band below the picture) and a speech bubble whose tail points at the face it finds (Auto keeps it off the face, or pick a corner). Add a title; change panel shape and size, gaps, borders, colors, font and text size. GIF and animated WebP panels keep playing. **Open in Caption Creator** makes it your picture (kept in `comics/`) for a watermark, more text, saving or posting; **Save as…** saves it straight to PNG/JPEG/WebP, or GIF/WebP when animated.
- **Themed formats** — **Goth** (blackletter title, old-style serif, dark vignette), **Bimbo** (Pacifico title, bubbly caption on pink hearts), **Sissy** (script title, lavender hearts), **Magic** (Cinzel Decorative title, gold stars on midnight blue) and **Hypno** (Monoton title on a magenta spiral). Their fonts come with the app in `fonts/` (all SIL Open Font License, see `fonts/CREDITS.md`) and appear in every font list without installing anything. Any format can use the patterns: Caption tab → **Pattern** (gradient, spiral, hearts, stars, vignette) with a second color.
- **Vertical switch** — one switch under the Format dropdown turns any panel format vertical (caption below the picture instead of beside it); it's remembered between sessions and saved with projects.
- **Before & after** — in the **Image** tab, pick a second "before" picture to show beside (or above) the one you opened, cropped to the same size, with optional "Before"/"After" labels. The caption, title, tagline and watermark lay out around the pair. A GIF before picture plays frame for frame with the main one (looping if it's shorter)
- **📖 Long story** — for stories too long to fit beside the image: the caption box keeps the whole story, which goes in the DeviantArt description (and is saved as a `- story.txt` file next to exports), while the image shows the opening, cut at a sentence where it stops fitting at a readable size, ending with "(The story continues in the description ⬇)". **Text on image…** changes that line, or lets you write your own short version — or have the AI write one
- **Post to** — pick DeviantArt, Reddit or X / Twitter next to the size estimate and exports stay under that site's upload limits (DeviantArt 80 MB; Reddit 20 MB images, 100 MB GIFs; X 5 MB images, 15 MB GIFs, 4096 px). Stills are shrunk automatically when needed (JPEG/WebP quality first, then size); for GIFs, **Fit under…** finds the best settings that fit. Stills can also be saved as **WebP**
- **Series** — **File → Series** names a series and numbers its parts: the title ("Pill Problems Part 7") goes in the header and is suggested as the file name and DeviantArt title. **Next Part** (Ctrl+Shift+N) saves this part and starts the next with the same look; you can also open the previous/next part's project or read the previous part's caption while you write
- **Color eyedropper** — a **Pick** button next to Page BG, Text, and Stroke color swatches lets you click anywhere on the preview image to sample that pixel's color instead of using the color chooser
- **Animated GIF support** — all frames are processed; background rendering keeps the UI responsive, and the in-app preview plays at the source's real frame rate
- **MP4 video support** — open an MP4, caption every frame the same way as a GIF, and export as either an MP4 or a GIF, regardless of which one you started with. MP4→GIF keeps the video's exact length (GIF delays are whole hundredths of a second, so per-frame delays are spread to match, and videos above 50fps keep every other frame since GIFs can't play faster)
- **Minimum output size** — final output is upscaled (never downscaled, aspect ratio preserved) to at least 1280×720 if the source is smaller; the Preview panel label shows the actual output size next to the on-screen preview, which can still display smaller to fit the window
- **Output Size Override** — a checkbox above the Preview panel that reveals a 0–100% slider once checked. 0% is the 1280×720 floor (shrinks a source that's already bigger than it, aspect ratio preserved, no stretching — small sources have no room to shrink below it). 100% is *double* today's normal default size (the composite's natural size, or upscaled to the floor if it's smaller), giving headroom to upscale beyond the usual default when you want a bigger export. Checking the box doesn't change anything by itself — the slider starts wherever reproduces today's normal output size for the file you have open (that position depends on the file, since it's wherever the default sits between the 0% floor and the 100% ceiling), so you only get a different size once you actually move it
- **Estimated output size** — a live label under the Preview panel shows the estimated final file size as you edit: an exact in-memory encode for static images, and a real GIF/MP4 encode (sampled from a bounded number of frames for large, not-yet-fully-loaded sources) for animations. It turns amber, then red with a warning, once the estimate crosses DeviantArt's 80MB upload cap. Save and Send to DA also check the real output size afterward and warn if it's still too big. When a GIF's estimate is over the cap, a **Fit under 80 MB** button finds the largest output size (then fewest colors lost) that fits and applies it; MP4 sources also show what the file would weigh if saved as GIF
- **GIF compression** — a "Compress GIF Output" checkbox, shown only once a GIF is loaded, reveals a color-count slider (256 down to 2) that reduces the palette to shrink the file. Unchecked, or left at 256, it's a no-op; dragging it down updates the live size estimate immediately so you can see the size/quality trade-off before saving, and the same setting is applied to the real Save and Send to DA exports
- **Large-file safety** — opening a GIF/video whose frames would use a lot of memory prompts you to load it in full, or use a single-frame preview instead (editing stays fast and light on RAM); either way, **Save** and **Send to DA** composite and write one frame at a time straight to the output file instead of building the whole thing in memory first, so exporting doesn't need to hold the full file in RAM regardless of length
- **Compact GIF encoding** — animated GIF exports share one palette across frames and store only the pixels that changed from the previous frame, so the static caption panel is written once; GIF sources are upscaled nearest-neighbor (they're already dithered, so smoothing only adds colors and size). Keeps the file small enough for viewers to play at the source's real frame rate
- **Emoji** — emoji in pasted captions, titles, taglines and Text Message bubbles (e.g. `Megan ❤️: ... 💕`) render in full color using Windows' Segoe UI Emoji font, sized and aligned to the text. Multi-part emoji (skin tones, combined ones like 👩🏼‍🦰) show as their base emoji (👩), since joining them needs a text-shaping library Pillow isn't built with here
- **Trim, speed & keep** — for GIF/MP4 sources, **Frames … to …** keeps just part of the animation, **Speed** (0.25×–3×, or type any value) plays it faster or slower, and **Keep** (all frames, or every 2nd/3rd/4th) drops frames for a smaller file that plays just as long; the preview, size estimate, Fit under… and export all use the result, and the row shows the resulting frame count and length. When even the smallest size with 32 colors is too big, **Fit under…** offers to drop frames or to shorten the clip, with how each would look
- **Projects & recent files** — **File → Save Project…** (Ctrl+Shift+S) saves everything about the current caption to a `.ccproj` file — source file, format settings, caption/chat text, title and tagline, sizes, compression, watermark, trim and speed — and **Open Project…** (Ctrl+Shift+O) puts it all back, ideal for multi-part series. Images picked from Find Online are copied next to the project (their temp download is cleaned up otherwise). If a project's settings differ from the saved format it used, they load as "<format> (project)" so your real format is untouched. **Recent Files** / **Recent Projects** are in the same menu, and Find Online's search box remembers recent searches
- **Drag and drop** — drop an image, GIF, MP4 or `.ccproj` project onto the window to open it; drag an image straight from a web browser and it's downloaded and opened
- **Spell check & grammar hints** — the caption box underlines misspellings in red (a 370k-word dictionary plus common names; contractions, curly apostrophes and emoji are understood) and likely grammar slips in blue (repeated words, lowercase "i", sentence capitals, a/an, "could of", "alot", spacing around punctuation). Right-click a word for suggestions, **Add to dictionary** (`user_dictionary.txt`) or **Ignore**, or a grammar fix; the same menu has Undo/Redo, Cut/Copy/Paste, **Fix spelling & grammar with AI**, and a toggle to turn checking off
- **Keyboard shortcuts** — Ctrl+O opens a file, Ctrl+S saves the output, Ctrl+Shift+O / Ctrl+Shift+S open / save a project, Ctrl+Z / Ctrl+Y undo / redo caption edits (including a whole AI writer run)
- **Detached export console** — GIF/MP4 exports (Save and Send to DA) run in a separate console window showing live per-frame progress, instead of on the app's main thread; the main window stays fully responsive during long exports, and the console closes on its own once the export finishes
- **Single-Frame Preview toggle** — a toolbar checkbox, shown only for GIF/MP4 sources, to manually switch between a live full-animation preview and a lightweight single-frame preview at any time — useful on lower-end machines even for files too small to trigger the automatic large-file prompt
- **🔎 Find Online** (a view beside Editor, Caption Builder and AI Art — Ctrl+4; your results stay put while you switch views; each post is tagged with its site, and **Sites** buttons show one site's results) — search [Barnorama](https://www.barnorama.com), [AcidCow](https://acidcow.com), [Wikimedia Commons](https://commons.wikimedia.org) (freely licensed photos) and, with Mature on, [sex.com](https://www.sex.com) (pictures and GIFs, grouped into one result each; male search terms search its male section), [redgifs](https://www.redgifs.com) and [pornpics](https://www.pornpics.com) from inside the app for source images/GIFs. The query defaults to physical-description keywords (hair color, gender, body type, age, clothing) pulled from your current caption text, and results are ranked by how well their titles match it (hair color first). Posts about big-name celebrities are filtered out (a ~2,800-name list built from Wikidata — actors, singers, models, presenters, YouTubers, star athletes, major politicians and the biggest adult stars — plus titles that are about celebrities); ordinary people, models and performers are fine. Results group the actual images from each matching post under its title, wrapped to the window's width — click one to see it large on the right (GIFs play) with a link to its post, and **Use this picture** (or double-click a result) loads it as the source and goes to the Caption Builder; **All N images** opens the rest of a post's pictures right there. Built for finding photos of one attractive person: both sites are searched at once and results appear as each answers, multi-word queries also search their most distinctive word ("brunette woman" no longer collapses to a handful of off-topic posts), person galleries rank above memes and listicles, anything framed around children or teens is never shown, a **Single person only** filter (on by default) uses on-device face detection (OpenCV YuNet) to hide group shots, memes and screenshots, and a **No text** filter (on by default) uses on-device text detection (PP-OCRv3) to hide pictures that already have a caption, meme text or a big watermark/promo overlay — a small corner watermark is allowed; a **Hide used** filter (on by default) hides pictures and GIFs you've already used in a saved or exported caption — every Save and DeviantArt export logs the picture in `used_media.csv` by its link and a small fingerprint of the picture itself, so the same GIF re-hosted on another site, or one you opened from disk, is caught too (turn it off to see them tagged **USED**); each post says how many it hid and why — previews are small, cached, and tagged **GIF** when animated. Each result group has a **More like this** button that searches for similar galleries using that post's descriptive words. Filters next to the search box: **GIFs only** shows only animated results, and **Mature** decides whether explicit (porn) results are included — on, it also searches **sex.com**, **redgifs.com** (clips, which open as short videos; drawn, teen-tagged and celebrity-tagged clips skipped), **pornpics.com** (photo galleries), **xgroovy.com** (GIFs, which open as short videos, and photo albums) and **porngifs.com** (matched to its tags), and every result from those sites is marked **🔞 MATURE**; off, those sites are skipped and posts with explicit titles are hidden (judged from titles, so a revealing picture can still slip through). **✨ Search ideas from the story** has your local AI writer read the caption and suggest searches for how the main character looks by the end — click one to search it. Searches never ask for minors (they're refused), and big-name celebrity tags aren't used
- **Title Archive** — File → Title Archive keeps every story title you've used so a new caption doesn't repeat one. Import your list (an Excel .xlsx — every sheet's **Title** column, with Date and URL columns if it has them — a .csv, or a .txt with one title per line), pull every title from your DeviantArt gallery with **Update from DeviantArt**, or add titles by hand. Type a title in **Check a title** to see whether it's been used; matching ignores case, punctuation and tags like "(TG Caption)", catches near misses ("Sister's Wardrobe" vs "Sisters Wardrobe"), and treats a new part of a series ("Part 3") as a new title. Save suggests the caption's title as the file name and warns before saving under a used one; Send to DA warns as you type the title. Saved captions (optional) and every Sta.sh upload and publish are added automatically. Kept in `title_archive.json` next to the app (never committed)
- **DeviantArt integration** — save finished output to Sta.sh (DeviantArt's private storage area) with one click; publish to gallery when ready. The Send dialog takes **tags**, **gallery folders** (any number, subfolders included, premium and watchers-only folders marked — like DeviantArt's own submit page), **More options** (Feature, free download, NoAI, display size and watermark, Creative Commons license, location, a Sta.sh stack to group drafts in, and the picture's source link as the original), **Image is AI-generated** and **Allow comments**, and marks the post **mature** by default (strict or moderate, with the reasons: nudity, sexual themes, violence, language) as DeviantArt requires for adult work; the publish window says exactly how it will be posted. **Post later** schedules it instead: pick a date and time and it's uploaded and published to your gallery then — see below
- **Autosave & recovery** — your session is autosaved every 30 seconds while it changes; if the app doesn't close normally, it offers your work back the next time it starts
- **⚙ Settings page** — Settings opens a page (like the views) with **Look & theme** (every theme shown as a preview — click one), **AI writer**, **DeviantArt** (log in or out, Client ID) and **What's new**; **Esc**, **← Back to work** or the Settings button again returns to what you were doing
- **What's new** — after an update the app shows what changed, once; ⚙ Settings → What's new shows it again (any version)
- **UI themes** — Dark (default), Bimbo (hot pink, an animated glitter sky with rising sparkles), Sissy (lilac, sheer lavender ribbons with drifting hearts), Hypno (hot pink and cyan over an animated spiral), Pink Pill (pink, white and medical teal with tumbling capsules), Goth (black and oxblood damask), French Maid (anime-style black and pink bows, hearts and polka dots, lightly animated), or Basic (native Windows look) on the **⚙ Settings** page (**Look & theme**, with a preview of each); add your own as JSON files. The UI uses a clean Segoe UI font, roomy buttons, an accent color for the main actions (Save, the selected view, "Write a story"), hover tooltips on toolbar and AI buttons (with keyboard shortcuts), helpful placeholder text in empty caption boxes, and a "drop an image here" prompt in the empty Caption Builder. **⚙ Settings → Look & theme → Theme Editor…** makes your own theme starting from the current one: pick a background, text and accent color and **Make the rest from these** fills in a matching palette (or set all 14 colors yourself), add a background picture (fill or repeat, with fade) and a UI font, and see every change on the whole app as you go. Your themes are saved in `themes/` under a name of your own, so app updates never overwrite them
- **Crash logging** — rotating log at `caption_creator_crash.log` with watchdog thread for hang detection

---

## Requirements

- **Windows 10 or later**
- For the **Quick install** below: nothing else — the download is a standalone build with Python, Tk, and ffmpeg all bundled in.
- For the **Manual install** (running from source): **Python 3.12+** — [python.org/downloads](https://www.python.org/downloads/), plus the packages in `requirements.txt` via pip (`pip install -r requirements.txt`): Pillow, requests, imageio, imageio-ffmpeg, beautifulsoup4, opencv-python-headless (Find Online's single-person filter) and tkinterdnd2 (drag and drop) — the last two are optional; the app runs without them. `imageio-ffmpeg` bundles its own ffmpeg binary, so no separate system-wide ffmpeg install is needed either way.

> Tkinter is included with the standard Python installer on Windows. If `import tkinter` fails when running from source, re-run the Python installer and ensure the **tcl/tk and IDLE** optional feature is checked.

---

## Installation

### Quick install (Windows)

Download [`install.bat`](install.bat) and run it — no Python or Git required on
your machine, it downloads a self-contained build from the
[latest release](https://github.com/crazygirlashley/caption-creation-tool/releases/latest).
It asks where to install
(defaults to `%LOCALAPPDATA%\Programs\CaptionCreator`, a standard per-user
location — no admin rights needed, but you can type any path you'd rather use
instead), and offers to add a Desktop shortcut.

The shortcut launches `CaptionCreatorLauncher.exe`, which checks for a newer
release on every launch and updates in place before starting the app if one's
available — `formats/`, `watermark/`, your DeviantArt login, and the crash log
are never touched by an update, so custom formats and settings always survive.
Re-running `install.bat` later re-installs into the same location the same way.

#### Which .exe do I run?

Every release contains two executables — always launch the first one, not the second:

| File | What it is |
|---|---|
| **`CaptionCreatorLauncher.exe`** | **Start here.** Checks GitHub for a newer release, updates in place if one's found, then opens the app. This is what `install.bat`'s Desktop shortcut points to. |
| `CaptionCreator.exe` | The app itself. `CaptionCreatorLauncher.exe` starts this automatically — you only need to run it directly if you specifically want to skip the update check. |

If you extracted the release zip by hand instead of using `install.bat`, run `CaptionCreatorLauncher.exe`, not `CaptionCreator.exe`, for the same reason.

### Manual install (running from source)

For development, or if you'd rather run it straight from Python:

#### 1. Clone the repository

```
git clone https://github.com/crazygirlashley/caption-creation-tool.git
cd caption-creation-tool
```

#### 2. Install Python dependencies

```
pip install -r requirements.txt
```

#### 3. (Optional) Install the Aardvark Cafe font

The X-Change title and tagline use **Aardvark Cafe**, a free font available on DaFont.

1. Download from [dafont.com/aardvark-cafe.font](https://www.dafont.com/aardvark-cafe.font)
2. Right-click the `.ttf` file → **Install for all users** (or **Install** for current user)

The app detects the font automatically on startup. If it isn't installed, a fallback font is used and you'll be prompted with a download link.

#### 4. (Optional) Add a watermark

Place a single image (PNG, JPG, BMP, GIF, or WebP) in the `watermark/` folder:

```
watermark/
  your_watermark.png
```

If exactly one image is present, it loads automatically at startup and appears in the bottom-left of every output. If the folder is empty or contains more than one image, the watermark is disabled.

---

## Running the App

**If you used the Quick install:** use the Desktop shortcut, or run
`CaptionCreatorLauncher.exe` directly from the install folder.

**If you're running from source (Manual install):**

Option A — Python directly:
```
python caption_creator.py
```

Option B — Batch launcher (Windows):

Double-click `run.bat`. It uses `python` from your system PATH, so no editing needed as long as Python is installed and on PATH. If this is a git checkout, it also checks for updates first: `git fetch`, compares against `origin`, and pulls with `--ff-only` if you're behind. It never overwrites local changes or force-pulls — if a fast-forward isn't possible (e.g. you have local edits), it just prints a note and launches the current version as-is. If git isn't installed or this isn't a git checkout, the update check is skipped silently. The console window closes on its own once the app exits normally; it only stays open (with `pause`) if `caption_creator.py` exits with an error, so you can read what happened.

---

## AI Writer (Optional)

**✍ AI Write…** (Caption Builder, under the caption box) / **Write a story from a prompt…** (Editor) turns a prompt into a caption
story. It opens as a panel in the Editor (in place of its sidebar; **Done** puts the
sidebar back) and streams the story straight into the text beside it — e.g. *"TG story, first
person POV of a man waking up from hypnosis to find his sister feminized him,
ending on her line: …"*. Pick a length — Very short (~60), Short (~150), Medium (~300),
Long (~500, the default) or Very long (1000+ words) — and whether it
replaces the caption or is added to the end (stories come out as one block of
text); pick an **X-Change pill** — color (Pink, Blue, Purple), duration
(Basic, X-Tra Strength, Plus) and an optional flavor (Bimbo, Compliant,
Continue, Leash, Breeder and the rest of the X-Change wiki's list) — to have
it write a proper X-Change story that follows that pill's rules; in the
X-Change format the title then becomes the pill's name ("X-Change Plus
Bimbo") and the pill color's preset is applied; or pick a **Genre** with its
rules built in — **Auto Closet** (a smart wardrobe that scans, transforms and
dresses whoever's inside: setup, outfit style, restore rule), **TG Glue**
(anything glued on becomes real once it cures: setup, what's glued on, cure
time), **Role Exchanger** (a supernatural entity that trades traits between
people in its range: range, exchange, pace, minds) or **TG Virus** (an
infection that changes your sex: direction, strain, origin, spread,
incubation, pace, scale, cure, aftermath, format) — each option can be
Random or left to the AI (Any); the same genre shapes AI pictures; pick **Author: <name>** under Style to
write in a specific author's voice — **Authors…** lets you paste in their
stories (or add .txt files), has your AI build a style profile from them
(editable; kept on your computer in `author_profiles.json`), and then writes
from that profile plus short excerpts of their writing; edit the result freely, or
**Write** again for another take (Ctrl+Enter in the prompt box also writes).
Small models sometimes break down mid-story into gibberish (words falling apart
into bits of letters); when that happens the writing is stopped and taken back,
with a note to try again.

**Takes:** set **Takes** to 2 or 3 and **Write** writes that many versions one
after another (each replaces the caption), then shows **Take 1 / 2 / 3** buttons
to flip between them — keep the one you like, or edit it. Each switch is one
undo step.

**🖼 Caption this picture** (in the Editor, and at the top of the Caption
Builder's **✨ AI Edit** menu) does it in one step: the picture model looks at
your picture and the AI writes a caption story to fit it, with the panel's
usual length, style and takes. It needs a picture model (Settings → AI writer).

It runs on **your own computer** with an open-source model, so it will write
explicit adult content and nothing is sent to a hosted AI service.

**✨ AI Edit** (next to ✍ AI Write in the Caption Builder, and as buttons in the Editor) works on the caption you already have — or just the selected part of it — instead of writing a new one: **Smooth & polish**, **Shorten to fit** (to the word count that fits beside the image with text at least the **Readable text size**, 20 px by default), **Add more detail**, **Fix spelling & grammar** (minimal edits), or a **Custom instruction** ("make it more teasing", "switch to third person"). The rewrite streams into place as one undo step (Ctrl+Z), and if you stop it or it fails the original text is put back.

**Automatic setup:** the first time you press **Write with AI…** with no local
model running, it offers to **Install for me**: it downloads the official
[Ollama](https://ollama.com) installer from Ollama's GitHub release, verifies
it against the SHA-256 checksum published there (and rejects an invalid
signature) before running it, installs it per-user (no admin), starts it,
and downloads the uncensored writing model you pick — sized to your PC:

| Model | Download | RAM | Notes |
|---|---|---|---|
| Hermes 3 3B (`hermes3:3b`) | ~2 GB | 6 GB+ | Fast; plainer prose. Default on 8 GB PCs |
| Hermes 3 8B (`hermes3:8b`) | ~4.7 GB | 10 GB+ | Best writing for most PCs |
| Dolphin Mistral 7B (`dolphin-mistral`) | ~4.1 GB | 10 GB+ | Uncensored, different voice |
| Mistral Small 24B abliterated | ~14 GB | 24 GB+ | Richest prose; needs a strong PC |

The dialog checks free disk space and RAM first and warns if a model won't
fit. Without a dedicated graphics card, expect about a minute per story.

**Use your own instead:** already running Ollama, LM Studio, KoboldCpp,
llama.cpp's `llama-server`, or text-generation-webui? Choose **Use my own…**
(or **⚙ Settings → AI writer**), pick your app from the **Server**
list (or type a custom address), press **Refresh**, pick the model, **Save**.

**Writing to fit the picture:** with **Write to fit the picture** ticked, a
*picture model* (a small model that can see images) first describes your
picture — the person's look, clothes, pose, expression and the setting — and
the story is written to match. The description shows in the window so you can
correct it before writing, and is reused until the picture or its framing
changes. Choose the picture model under **⚙ Settings → AI writer →
Picture model**, or press **Get one…** to download one through Ollama:
Moondream 2 (~1.7 GB, quick), LLaVA 7B (~4.7 GB, more detail) or MiniCPM-V 8B
(~5.5 GB, most detail). Your writing model still writes the story, so it
stays uncensored; the picture never leaves your PC.

Settings live in `ai_settings.json` (gitignored, never part of an update).
Reasoning models' `<think>` sections are stripped automatically.

**Content rules** (all AI features, in `content_rules.py`): writing may be
fully explicit adult content between consenting adults. Characters of any
age are fine in anything non-sexual, but sexual or erotic content involving
a minor is never made: requests using terms that only exist for sexualized
minors (loli, shota, jailbait…) are refused outright; a minor mentioned close
to sexual content, or an age under 18, is refused; and when the picture model
thinks someone in the picture may be under 18, the story is kept non-sexual
(a sexual request is refused). The rules go into every request, and the app
also checks the request and the AI's reply itself — a reply that crosses the
line is stopped and removed — because an uncensored model can ignore its
instructions. Real, identifiable people, non-consent, bestiality and incest
are also off-limits.

---

## AI Pictures and GIFs (Optional)

The **🎨 AI Art** view (the toolbar's third view button, Ctrl+3, or File → AI
Picture / GIF…) makes the caption's
picture with Stable Diffusion running on your own PC (or another one you
control), using any model you install — including unrestricted adult
models. The settings are on the left; everything you make lands in the
**Gallery** that fills the rest of the view (kept in `generated/` with its
prompt): click a picture to see it large with its model, LoRAs and prompt,
double-click it, press Enter or **Use for this caption** to make it the caption
picture and go to the Caption Builder (GIFs play in the large preview; the arrow
keys move through the gallery; **Search** finds pictures by prompt, genre, model
or LoRA, and **All / Pictures / GIFs** narrows it; **◀ Hide settings** gives the
gallery the whole window, with a **Describe** bar and **Make it** above it so you can
keep making pictures, and progress shows there too; **Ctrl+click** two to four
pictures and **⇆ Compare** shows them side by side, each with its own **Use**), **Reuse prompt** to
start from it again, **Delete** to throw it away. A used picture gets
**Image is AI-generated** ticked when you send it to DeviantArt and
`Image Source: AI generated` in the description.

Under **Model & server**: pick the model, add **LoRAs** (click to add, with a
strength), set the server's **Models folder**, and **Download** a model or
LoRA by pasting its link (Hugging Face, Civitai — add your Civitai API key
for files that need a login). Only `.safetensors` files are downloaded:
`.ckpt` / `.pt` files can run code on your PC.

Caption Creator talks to one of two free servers (start it before you
connect):

| Server | Address | Makes |
|---|---|---|
| [ComfyUI](https://github.com/comfyanonymous/ComfyUI) | `http://127.0.0.1:8188` | pictures; GIFs with your own AnimateDiff workflow |
| AUTOMATIC1111 / Forge / SD.Next (started with `--api`) | `http://127.0.0.1:7860` | pictures |

Put model files (`.safetensors`) in the server's models folder
(`ComfyUI/models/checkpoints` and `ComfyUI/models/loras`, or
`models/Stable-diffusion` and `models/Lora` for AUTOMATIC1111 / Forge) — or
download them from the tab — then **Connect**. The model list fills in and, with
ComfyUI, **This PC** is set from your hardware:

| Preset | For | Size | Notes |
|---|---|---|---|
| Fast draft | no graphics card, trying a prompt | 384×512 | 5 LCM steps — needs an LCM model or the LCM LoRA ticked; a minute or two a picture. Make the keeper again with Light |
| Light | no graphics card (CPU) | 512×768 | SD 1.5-size models; ~1–2 min per step on a CPU with 8 GB RAM — use an LCM model or the LCM LoRA (6 steps), one picture at a time, other big programs closed |
| Standard | 6–10 GB graphics card | 832×1216 | SDXL / Pony-size models; 10–40 s a picture |
| High | 12 GB+ graphics card | 1024×1536 | SDXL / Pony / Flux-size models; GIFs work well |

On a PC without a graphics card, use the ComfyUI Windows portable build's
**run_cpu.bat** (or AUTOMATIC1111 / Forge with `--use-cpu all --no-half
--api`), an SD 1.5-size model, and Light. Fast "LCM", "Turbo" or "Lightning"
models need far fewer steps — set **Steps** to 4–8 and **CFG** to 1–2.

After the first picture with a model, the progress shows how long it should
take on your PC ("1:23 of about 3:40"), learned from how fast that model went
before. Pressing **Make it** while a picture is being made adds it to a
**queue** that runs in order — line up a few and leave it; **Stop** stops the
current one and clears the queue.

**✨ From my story** has your AI writer describe the story's woman (after her
change) as a picture prompt. **GIF** uses your own ComfyUI text-to-video
workflow (e.g. AnimateDiff): build it in ComfyUI with `%prompt%` in the
positive prompt and export it with Workflow → Export (API).

Adults only, always: "adult" is added to every prompt and minors to
everything left out; prompts that mention anyone under 18 or name a
celebrity are refused before anything is made; and every result is checked
by the picture model (⚙ Settings → AI writer → Picture model) before you see it
— sexual pictures aren't made without that check. **Allow explicit content**
is off by default (explicit sex is left out). Made pictures are kept in
`generated/` (not uploaded anywhere, gitignored).

---

## DeviantArt Upload (Optional)

Caption Creator can save finished images, GIFs, and videos directly to Sta.sh — DeviantArt's private storage area — and optionally publish them to your gallery.

### One-time setup

1. Log into DeviantArt and go to [deviantart.com/studio/apps](https://www.deviantart.com/studio/apps)
2. Register a new application — choose **Public** client type
3. Set the OAuth2 redirect URI to **exactly** `http://127.0.0.1:24858` (DeviantArt matches redirect URIs exactly, including the port — no other value will work)
4. Copy your **Client ID**
5. In Caption Creator, click **DA Settings** in the toolbar and paste your Client ID

### Usage

1. Click **DA Login** in the toolbar — your browser opens the DeviantArt authorization page; log in and authorize the app
2. Once logged in, **DA Login** is replaced by **Send to DA…** and **Log Out** (both hidden again if you log out)
3. Open an image, GIF, or video and apply your caption styling
4. Click **Send to DA…** — a dialog prompts for a **Title** (required; starts with the title you last saved this caption under, and warns if the Title Archive has it already) and a **Description** (pre-filled as `Image Source: <link>` — or `AI generated` when the picture didn't come from a link — a blank line, `Transcript:` and your caption text; sent as DeviantArt's artist comments) and **Tags** — **✨ Suggest tags** has your AI pick them for the story from the tags TG caption posts on DeviantArt use most (read from DeviantArt and cached for a week in `da_common_tags.json`); if you started from a video, you'll also choose to upload as **MP4** or **GIF** (defaults to MP4); all are editable before sending
5. The file uploads to Sta.sh, DeviantArt's private storage area
6. Click **Publish to Gallery** in the confirmation dialog to make it public

**Tag suggestions:** **✨ Suggest tags** reads the title, the story and — with a picture model — the picture itself. Without the AI writer or a DeviantArt login it still works, finding tags from the words (bimbo, X-Change, maid, hypnosis…). Suggestions appear as chips under the box: click one to add or remove it; what you typed is never replaced (an empty box is filled with them).

**Post later:** in the Send dialog choose **When: Post later at** and a time (`YYYY-MM-DD HH:MM`, your time; tomorrow 20:00 is filled in). The picture is rendered right away and kept in `da_queue/`; at that time it's uploaded and published to your gallery with everything you chose (tags, folders, mature rating…). Caption Creator has to be open for that — a post whose time passed while it was closed goes within a minute of opening it. **File → DeviantArt posting queue** lists the waiting, posted and failed ones, with **Post now**, **Change time** and **Remove** (a failed post says why, e.g. not logged in, and can be retried).

Click **Log Out** to clear the cached token (with a confirmation prompt) if you need to re-authorize or switch accounts. Tokens are saved to `da_tokens.json` and refreshed automatically (valid for 3 months). Your Client ID is saved to `da_settings.json`. Both files are excluded from version control.

---

## Custom Formats

Caption styles are defined as JSON files in the `formats/` folder. Easiest way to make one: pick a format, adjust the settings in the Caption/Header/Footer/Watermark tabs, then click **Save As…** to save it under a new name (or **Save** to overwrite the currently selected format). New formats you create this way are personal — only the built-in formats (`Standard`, `X-Change`, `Text Message`, `Text Boxes`, and the themed `Goth`, `Bimbo`, `Sissy`, `Magic` and `Hypno`) are tracked in version control by default, so your own formats won't accidentally get pushed/committed.

You can also hand-edit or drop in a `.json` file directly — it'll appear in the Format dropdown automatically (click the **↺** button next to the dropdown to reload without restarting).

Each format file supports the following fields:

| Field | Type | Description |
|---|---|---|
| `name` | string | Display name shown in the dropdown |
| `page_bg_color` | hex string | Caption panel background color |
| `panel_style` | `""` / `"gradient"` / `"spiral"` / `"hearts"` / `"stars"` / `"vignette"` | Pattern behind the caption, drawn in `page_bg_color` and `panel_color2` (Caption tab → Pattern) |
| `panel_color2` | hex string | The pattern's second color |
| `font_color` | hex string | Caption text color |
| `stroke_width` | int | Text stroke thickness in px |
| `stroke_color` | hex string | Stroke color |
| `font_family` | string | Caption font name |
| `bold` | bool | Bold caption text |
| `padding` | int | Caption text padding in px |
| `auto_size` | bool | Auto-fit font size to panel height |
| `layout` | `"horizontal"` / `"vertical"` / `"overlay"` | Caption panel beside the image (default) or below it; `"overlay"` is Text Boxes. The **Vertical** switch under the Format dropdown overrides horizontal/vertical for any panel format; a format saved with the switch on is stored as `"vertical"` and turns it on when chosen |
| `cap_panel_size` | int | Caption panel width (horizontal layout) or height (vertical layout) in px. Ignored if `dynamic_width` is true |
| `dynamic_width` | bool | Auto-set the caption panel size to 1.25× the source image/GIF/video width, overriding `cap_panel_size`. Locks the Caption Width/Height spinbox in the UI while active |
| `shadow` | bool | Drop shadow on all overlaid text |
| `align` | `"left"` / `"center"` / `"right"` | Caption text alignment |
| `caption_side` | `"left"` / `"right"` | Which side of the image the caption panel sits on (horizontal layout only; ignored for `"vertical"`) |
| `show_pill_presets` | bool | Show pill color preset buttons |
| `chat_mode` | bool | Replace the caption text box with the Text Message chat builder and render the caption as chat bubbles |
| `header_enabled` | bool | Show title overlay on image |
| `header_text` | string | Default title text |
| `header_font` | string | Title font (use `"Aardvark Cafe"` for the X-Change font) |
| `header_size` | int | Title font size |
| `footer_enabled` | bool | Show tagline overlay on image |
| `footer_text` | string | Default tagline text |
| `footer_font` | string | Tagline font |
| `footer_size` | int | Tagline font size |

See `formats/Standard.json`, `formats/X-Change.json` and `formats/Text Message.json` for examples. Older installs had separate `(Vertical)` copies of these; they're hidden automatically when they only differ by orientation (use the Vertical switch instead), and kept if you customised them.

---

## Custom Themes

UI color themes work the same way as formats: JSON files in a `themes/` folder, picked up automatically. **Basic** (this app's original look) is always available — it's just the system's native theme with no color overrides. `themes/Basic.json` ships for reference only (typical Windows default colors, handy as a starting point for your own theme); the app never loads it. **Dark** and **Bimbo** are the two built-in themes tracked in version control by default; drop your own `.json` file into `themes/` and it appears under **⚙ Settings → Look & theme** the next time you open it, no restart needed.

Each theme file requires every one of these keys (all hex color strings):

| Field | Description |
|---|---|
| `name` | Display name shown in the Theme menu |
| `bg` | Main window/panel background |
| `panel` | Buttons, tabs, and other raised surfaces |
| `input_bg` | Text boxes, entries, and spinboxes |
| `hover` | Button/control color on mouse-over |
| `border` | Widget borders and separators |
| `fg` | Primary text color |
| `muted_fg` | Secondary/disabled text color |
| `select_bg` | Selection highlight color |

A theme can also set an optional `font` key to a font family name (Bimbo uses `"Aardvark Cafe"`) to re-font the whole UI while it's active; if that font isn't installed, the normal UI font is used.

Your theme choice is saved to `ui_settings.json` (gitignored).

Optional keys: `accent`, `accent_fg` and `accent_hover` color the highlighted buttons (Save, the selected view, the main AI action) and selected tabs; `version` lets an updated built-in theme replace an older installed copy.

A theme can also have its own **background image or GIF**: `background` (a file name next to the theme JSON, or a full path), `background_mode` (`"fit"` to fill the window or `"tile"` to repeat it), `background_dim` (0–0.85, fades it toward the theme color), `background_animate` (`false` keeps a GIF still), and for patterns `background_scale`, `background_gap` (px between tiles) and `background_stagger` (offset every other row). Transparent areas show the theme's own color. See `themes/Dark.json`, `themes/Bimbo.json` and `themes/Sissy.json` for examples; artwork credits for the built-in backgrounds are in `themes/CREDITS.md`. A file missing any of these keys is skipped rather than crashing the app.

---

## Building a Release (maintainers)

The Quick install downloads a prebuilt release rather than running from source,
so publishing one requires a local build first:

1. Run the tests: `python -m unittest discover tests` (standard library only,
   no extra installs; uses synthetic images, so no source files needed).
2. Bump the `VERSION` file (e.g. `0.2.0`) and commit it.
3. `pip install pyinstaller`
4. `pyinstaller packaging/build.spec` — produces `dist/CaptionCreator/`
   containing `CaptionCreator.exe`, `CaptionCreatorLauncher.exe`, a shared
   `_internal/` dependency folder, and `version.txt`.
5. Zip the *contents* of `dist/CaptionCreator/` (not the folder itself) as
   `CaptionCreator-win64.zip`.
6. Create a GitHub Release tagged `v<VERSION>` (e.g. `v0.2.0` — the launcher
   strips a leading `v` when comparing) and attach that zip as a release
   asset. `install.bat` and `CaptionCreatorLauncher.exe` both fetch it from
   `.../releases/latest/download/CaptionCreator-win64.zip`, a stable URL
   that always resolves to whatever the newest published release is.

`app_paths.py` is what makes the two builds coexist correctly: it resolves a
writable `BASE_DIR` (next to the exe when frozen, next to `caption_creator.py`
when run from source) for `formats/`, `watermark/`, DA credentials, and the
crash log, separately from a read-only `RESOURCE_DIR` (PyInstaller's bundled
`_internal/` when frozen) for `assets/` and the seed copies of the built-in
formats and themes. The launcher only ever replaces `CaptionCreator.exe` and `_internal/`
on update — nothing in `BASE_DIR` is part of the release zip, so it's never
touched.

---

## Project Structure

```
caption-creation-tool/
├── app_paths.py              # Frozen-aware BASE_DIR/RESOURCE_DIR resolution
├── caption_creator.py        # Main application
├── ai_writer.py              # Local-LLM caption story writer (OpenAI-compatible API)
├── animate.py                # Create Animation: still effects, transitions, AI-planned storyboards
├── comic.py                  # Comic Strip: panel layout, narration boxes, speech bubbles
├── comfy_client.py           # AI video through a ComfyUI server (image-to-video workflows)
├── image_gen.py              # AI pictures/GIFs via ComfyUI or AUTOMATIC1111/Forge (PC presets, adult-only checks)
├── genres/                   # Built-in story genres: Auto Closet, TG Glue, Role Exchanger, TG Virus (one module each)
├── content_rules.py          # What the AI features may make (explicit adults yes, minors never)
├── da_client.py              # DeviantArt API client (OAuth2 PKCE, Sta.sh upload)
├── wallpaper.py              # App background image/GIF rendering (fit / tile / dim)
├── ui_widgets.py             # Tooltips and placeholder text helpers
├── web_lookup.py             # Barnorama/AcidCow search client (Find Online…)
├── used_media.py             # Log of pictures already used in saved captions (Find Online's Hide used)
├── title_archive.py          # Story titles already used (File → Title Archive)
├── themes.py                 # UI theme loader/applier (⚙ Settings → Look & theme)
├── assets/
│   ├── logo.png              # Window/taskbar icon
│   ├── icon.png              # .exe / Desktop shortcut icon (built releases only)
│   ├── celebrities.txt       # Big-name celebrities Find Online filters out (Wikidata, CC0; tools/build_celebrities.py)
│   ├── english_words.txt     # Wordlist for spellcheck
│   ├── face_detection_yunet_2023mar.onnx  # Face detector for Find Online (MIT, opencv_zoo)
│   ├── text_detection_en_ppocrv3_2023may.onnx  # Text detector for Find Online's No text filter (Apache-2.0, opencv_zoo; LICENSE-text-detection-ppocr.txt)
│   └── given_names.txt
├── fonts/                    # Bundled OFL fonts for the themed formats (+ licenses/, CREDITS.md)
├── formats/                  # Format definitions (JSON) — add your own here
│   ├── Standard.json
│   ├── Text Message.json
│   ├── X-Change.json
│   └── Text Boxes.json
├── themes/                   # UI theme definitions (JSON) — add your own here
│   ├── Basic.json            # Reference only, never loaded
│   ├── Bimbo.json / Bimbo_glitter.gif
│   ├── Sissy.json
│   ├── Hypno.json, Pink Pill.json, Goth.json, French Maid.json
│   ├── CREDITS.md            # Sources/licenses of the built-in theme backgrounds
│   └── Dark.json
├── packaging/                # PyInstaller build (see "Building a Release")
│   ├── build.spec            # Builds CaptionCreator.exe + CaptionCreatorLauncher.exe
│   └── launcher.py           # Update checker + launcher source
├── VERSION                   # Plain-text version string, source of truth for releases
├── install.bat               # Windows installer — downloads the latest built release
├── requirements.txt          # Python dependencies (source/dev use)
├── run.bat                   # Windows launcher (source/dev use)
├── tests/                    # Rendering/export regression tests (unittest)
├── watermark/                # Drop a single watermark image here (gitignored)
└── .gitignore
```

---

## License

Personal use. Font licenses apply separately — see the Aardvark Cafe font page for terms.
