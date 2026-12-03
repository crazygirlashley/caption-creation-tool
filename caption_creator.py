#!/usr/bin/env python3
"""Caption Creator — add styled caption panels beside images and GIFs."""

import collections
import ctypes
import functools
import io
import json
import logging
import logging.handlers
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk
import tkinter.font as tkfont
import traceback
from typing import Optional
import webbrowser

import imageio.v2 as imageio
import numpy as np
from PIL import (Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps, ImageSequence,
                 ImageStat, ImageTk)

try:  # drag-and-drop support (optional: the app works without it)
    from tkinterdnd2 import DND_FILES, DND_TEXT, TkinterDnD
except ImportError:  # pragma: no cover
    TkinterDnD = None

import ai_writer
import animate
import comfy_client
import genres
import image_gen
import comic
import content_rules
import da_client
import recent_store
import title_archive
import used_media
import spellcheck
import wallpaper
from ui_widgets import (AnimatedPreview, BusyBar, Placeholder, ScrollFrame, Toast, ToggleSwitch,
                        hover_ring, tooltip)
import themes
import web_lookup
from app_paths import BASE_DIR, RESOURCE_DIR

# ---------------------------------------------------------------------------
# Crash / hang logging
# ---------------------------------------------------------------------------

_LOG_PATH = os.path.join(BASE_DIR, "caption_creator_crash.log")

_handler = logging.handlers.RotatingFileHandler(
    _LOG_PATH, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
)
_handler.setFormatter(logging.Formatter(
    "%(asctime)s  %(levelname)-8s  %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
))
log = logging.getLogger("caption_creator")
log.setLevel(logging.DEBUG)
log.addHandler(_handler)

# da_client logs the actual DeviantArt response body on API errors (e.g. why a
# submit got a 400), but that's only ever useful if it's captured somewhere
# persistent — attach the same rotating file handler here so it lands in
# caption_creator_crash.log regardless of whether the DA Log window is open.
_da_logger = logging.getLogger("da_client")
_da_logger.setLevel(logging.DEBUG)
_da_logger.addHandler(_handler)


def _excepthook(exc_type, exc_value, exc_tb):
    log.critical("CRASH — unhandled exception\n%s",
                 "".join(traceback.format_exception(exc_type, exc_value, exc_tb)).rstrip())
    sys.__excepthook__(exc_type, exc_value, exc_tb)

sys.excepthook = _excepthook


def _tk_excepthook(exc, val, tb):
    log.error("TKINTER CALLBACK ERROR\n%s",
              "".join(traceback.format_exception(exc, val, tb)).rstrip())


class _DALogHandler(logging.Handler):
    """Routes da_client log records to a Tkinter Text widget on the main thread."""

    _TAGS = {
        logging.ERROR:   "err",
        logging.WARNING: "warn",
        logging.INFO:    "info",
        logging.DEBUG:   "dbg",
    }

    def __init__(self, text_widget: "tk.Text") -> None:
        super().__init__()
        self._text = text_widget
        self.setFormatter(logging.Formatter(
            "%(asctime)s  [%(levelname)s]  %(message)s", datefmt="%H:%M:%S"
        ))

    def emit(self, record: logging.LogRecord) -> None:
        msg = self.format(record) + "\n"
        tag = self._TAGS.get(record.levelno, "dbg")
        def _append(m=msg, t=tag):
            try:
                self._text.config(state="normal")
                self._text.insert("end", m, t)
                self._text.see("end")
                self._text.config(state="disabled")
            except tk.TclError:
                pass
        self._text.after(0, _append)


class _Watchdog(threading.Thread):
    """Daemon thread: logs a warning if the Tk main thread stops processing for TIMEOUT seconds."""
    TIMEOUT = 8.0
    INTERVAL = 1.5

    def __init__(self):
        super().__init__(daemon=True, name="watchdog")
        self._last_pong = time.monotonic()
        self._stop_evt = threading.Event()
        self._hung = False

    def pong(self):
        self._last_pong = time.monotonic()
        if self._hung:
            gap = time.monotonic() - self._last_pong
            log.info("UI_RESPONSIVE — recovered after approx %.1fs", gap)
            self._hung = False

    def run(self):
        log.debug("Watchdog started (timeout=%.1fs)", self.TIMEOUT)
        while not self._stop_evt.wait(self.INTERVAL):
            gap = time.monotonic() - self._last_pong
            if gap >= self.TIMEOUT and not self._hung:
                log.warning("UI_HANG — main thread unresponsive for %.1fs", gap)
                self._hung = True

    def stop(self):
        self._stop_evt.set()

# ---------------------------------------------------------------------------
# Font helpers (Windows)
# ---------------------------------------------------------------------------

_FONT_DIRS = [
    # Free (OFL) fonts that come with the app, for the themed formats —
    # usable without installing them into Windows. See fonts/CREDITS.md.
    os.path.join(RESOURCE_DIR, "fonts"),
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
    os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Microsoft\Windows\Fonts"),
]

_PILL_PRESETS = {
    "Pink":   ("#ffc0cb", "#dd2bbc"),   # (bg, stroke)
    "Blue":   ("#acdeff", "#1d61d1"),
    "Purple": ("#ae63f4", "#810381"),
}

# "Text Message" chat-bubble format — colors match real iMessage/SMS bubbles;
# geometry is expressed as fractions of font_size (not fixed px) so bubbles
# stay proportionate whether Auto-fit lands on a 14px or 90px font. See
# _draw_chat_panel/_fit_chat_font_size.
_CHAT_THEM_BG = "#E5E5EA"        # Apple light-gray bubble
_CHAT_THEM_FG = "#000000"
_CHAT_ME_BG_BLUE = "#0B93F6"     # "iMessage" blue
_CHAT_ME_BG_GREEN = "#4CD964"    # "SMS" green
_CHAT_ME_FG = "#FFFFFF"

_CHAT_BUBBLE_MAX_W_FRAC = 0.78     # bubble max width, fraction of panel inner width
_CHAT_BUBBLE_PAD_X_FRAC = 0.38     # internal bubble padding, fraction of font_size
_CHAT_BUBBLE_PAD_Y_FRAC = 0.24
_CHAT_BUBBLE_SPACING_FRAC = 0.22   # gap between bubbles, fraction of font_size
_CHAT_BUBBLE_RADIUS_FRAC = 0.42    # corner radius, fraction of font_size

_AARDVARK_NAME = "Aardvark Cafe"
_AARDVARK_DAFONT = "https://www.dafont.com/aardvark-cafe.font"

_FORMATS_DIR = os.path.join(BASE_DIR, "formats")

# Formats shipped with the app — overwriting one of these locally is fine,
# but only these are pushed/committed to the repo by default.
_THEMED_FORMATS = ("Goth", "Bimbo", "Sissy", "Magic", "Hypno")
_CORE_FORMAT_NAMES = {"Standard", "X-Change", "Text Message", "Text Boxes", *_THEMED_FORMATS}
# Built-in formats added after the first release: copied into an existing
# install's formats/ once (so deleting one later sticks).
_LATER_CORE_FORMATS = ("Text Boxes", *_THEMED_FORMATS)

_INVALID_FILENAME_CHARS = '<>:"/\\|?*'


def _version_key(version: str) -> tuple:
    return tuple(int(p) if p.isdigit() else 0 for p in str(version).split("."))


@functools.lru_cache(maxsize=1)
def _app_version() -> str:
    """This build's version: VERSION (bundled with the app / in the repo),
    else the launcher's version.txt next to the exe."""
    for path in (os.path.join(RESOURCE_DIR, "VERSION"), os.path.join(BASE_DIR, "VERSION"),
                 os.path.join(BASE_DIR, "version.txt")):
        try:
            with open(path, encoding="utf-8") as f:
                v = f.read().strip()
            if v:
                return v
        except OSError:
            continue
    return "0"


def _da_description(source_url: str, story: str) -> str:
    """The DeviantArt description: where the picture came from (no link
    means it was AI generated — editable before sending), then the story."""
    return (f"Image Source: {(source_url or '').strip() or 'AI generated'}\n\n"
            f"Transcript:\n{(story or '').strip()}")


def _title_matches_text(matches: list, limit: int = 5) -> str:
    """Archive matches as lines: "• Twins (TG Caption) — 2021-01-14"."""
    lines = []
    for m in matches[:limit]:
        when = (m.get("date") or "")[:10]
        lines.append("• " + m["title"] + (f" — {when}" if when else "")
                     + ("" if m.get("exact", True) else " (close match)"))
    if len(matches) > limit:
        lines.append(f"…and {len(matches) - limit} more")
    return "\n".join(lines)


# Release notes for the "What's new" window: version -> [(section, [(name, text)])].
_WHATS_NEW = {
    "1.3.0": [
        ("Find Online", [
            ("A view of its own", "Find Online is now a view beside Editor, Caption Builder and "
             "AI Art (Ctrl+4) instead of a separate window, and your results stay there when "
             "you switch away and back"),
            ("Large preview", "click a result to see it large (GIFs play) with its post; Use "
             "this picture — or double-click a result — takes it to the Caption Builder"),
            ("Sites", "every post is tagged with its site, and Sites buttons (with counts) "
             "show one site's results at a time"),
            ("All images in place", "a post's other pictures open right in the results instead "
             "of a separate window, and results wrap to the window's width"),
        ]),
        ("Look and feel", [
            ("Start page", "the app opens on a start page — Write a story, Open a picture, "
             "Make one with AI or Find one online, and your recent pictures and projects "
             "(File → Start page; it can be turned off)"),
            ("Notes instead of pop-ups", "Saved (with Show in folder), \"open a picture first\" "
             "and similar news slide in at the bottom-right and fade away — no OK to click"),
            ("Hover", "pictures in the AI Art gallery and Find Online, and the themes in "
             "Settings, light up under the mouse"),
            ("Write with AI", "opens as a panel in the Editor, right beside the story it "
             "writes, instead of a separate window; its Settings button opens the Settings page"),
            ("Section headings", "every Caption Builder tab is grouped under small headings "
             "(Title, Style, Picture, Framing, Censor…)"),
            ("Line icons", "the toolbar, Settings and the Editor's AI tools use Windows' own "
             "line icons, tinted to the theme (and faded when a button is off), so they look "
             "the same size and weight in every theme"),
            ("Editor scroll bar", "only shows when the story is longer than the page"),
            ("Settings page", "⚙ Settings opens a page instead of a menu and windows: pick a "
             "theme from previews, set up the AI writer and DeviantArt, and read What's new for "
             "any version. Esc or Back to work returns to what you were doing"),
            ("Caption Builder panel", "every settings tab scrolls, so a short window no longer "
             "cuts off the last settings (Stroke Width and Color were out of reach at the usual "
             "size); the Caption tab is grouped under Look, Layout and Outline"),
            ("Text boxes", "caption, header, footer and AI boxes use the app's font instead of a "
             "typewriter font"),
            ("Tidier", "scroll bars show only when there's something to scroll; Single-Frame "
             "Preview shows only in the Caption Builder; a Find Online picture shows its site "
             "in the status bar instead of a temp file name"),
            ("Find Online start page", "before you search: your recent searches (and one from "
             "your story) to click"),
            ("Busy bar", "a slim bar under the toolbar moves while something long is running "
             "(exporting, writing, making a picture, searching, a batch), and views fade in "
             "when you switch"),
            ("Keyboard shortcuts", "Ctrl+/ (or Settings → Keyboard shortcuts) lists every "
             "shortcut"),
            ("Themed fonts stay readable", "with a decorative theme font, typing fields, numbers "
             "and file names stay in the plain UI font, so no missing-symbol boxes"),
        ]),
        ("Making captions faster", [
            ("Format gallery", "the button beside the format list shows every format drawn on "
             "your picture with your caption — click one to use it"),
            ("Style undo", "Ctrl+Z / Ctrl+Y in the Caption Builder (outside the text boxes) "
             "undo and redo changes to the look — fonts, colors, layout, framing, boxes"),
            ("Batch: caption a folder", "File → Batch opens each picture in a folder, writes a "
             "caption to fit it (or uses yours), and saves it in the current format, numbered "
             "as series parts if you like; pictures you've used are skipped"),
        ]),
        ("DeviantArt", [
            ("Post later", "Send to DA… → When: Post later at a date and time; it's posted to "
             "your gallery then (while the app is open, or as soon as it's next opened). File "
             "→ DeviantArt posting queue lists them — Post now, Change time, Remove"),
            ("Better tag suggestions", "Suggest tags reads the picture too, works without the "
             "AI or a DeviantArt login (tags found from the words), and shows suggestions as "
             "chips you click on and off instead of replacing what you typed"),
        ]),
        ("Themes", [
            ("New Bimbo and Sissy", "redesigned with animated wallpapers made with AI — Bimbo "
             "a hot pink glitter sky with rising sparkles, Sissy sheer lavender ribbons with "
             "drifting hearts — with new colors to match"),
            ("Backgrounds belong to themes", "Settings → Background is gone: each theme brings "
             "its own background, and you change it (picture, fill or repeat, size, fade, "
             "animation) in the Theme Editor. A background you'd picked before becomes your "
             "own theme, \"<Theme> (my background)\""),
        ]),
        ("AI writing", [
            ("Several takes", "Write with AI → Takes: 2 or 3 writes that many versions and "
             "lets you flip between Take 1 / 2 / 3 to keep the one you like"),
            ("Caption this picture", "one step in the Editor (and the Builder's AI Edit menu): "
             "the picture model looks at your picture and the AI writes a story to fit it"),
            ("Genres", "Write with AI has a Genre choice with each genre's rules built in, and "
             "options for the story: Auto Closet (the smart wardrobe that scans, transforms "
             "and dresses whoever's inside), TG Glue (anything glued on becomes real once it "
             "cures), Role Exchanger (an entity that trades traits between people in its "
             "range) and TG Virus (an infection that changes your sex)"),
        ]),
        ("AI pictures", [
            ("AI Art view", "a view beside Editor and Caption Builder (Ctrl+1 / 2 / 3 / 4 "
             "switch views) that makes the caption's picture with Stable Diffusion on your own PC "
             "(ComfyUI or AUTOMATIC1111 / Forge), with any model you install — presets for PCs "
             "without a graphics card up to big ones"),
            ("Gallery", "everything you make is kept with its prompt — fills the view, with a "
             "large preview and what it was made from; use it (straight to the Caption Builder), "
             "reuse the prompt or delete it. GIFs play in the preview; search by prompt, genre or "
             "model, show only pictures or GIFs, move with the arrow keys, and Hide settings to "
             "give the gallery the whole window — a Describe bar above the gallery still makes "
             "pictures then"),
            ("Compare", "Ctrl+click two to four pictures and Compare shows them side by side, "
             "each with its own Use button"),
            ("Models and LoRAs", "pick a model, add LoRAs with a strength, and download "
             ".safetensors models or LoRAs by link (Hugging Face, Civitai)"),
            ("From my story", "your AI writer turns the story into the picture prompt"),
            ("Fast draft", "a preset for PCs without a graphics card: small pictures in 5 steps "
             "(with an LCM model or LoRA) to try out a prompt in a minute or two"),
            ("Time estimate and queue", "after the first picture the progress shows \"1:23 of "
             "about 3:40\" for this model on your PC, and pressing Make while one is being "
             "made queues it (Stop clears the queue)"),
            ("GIFs", "from your own ComfyUI AnimateDiff workflow"),
            ("Genres", "pick the story's genre and the picture fits it — the Auto Closet's "
             "wardrobe and outfit, a TG Virus quarantine room, an X-Change pill box, TG Glue "
             "curing, the Role Exchanger's eerie shimmer"),
            ("Adults only", "prompts about anyone under 18 or naming a celebrity are refused, "
             "and every result is checked by the picture model before you see it"),
        ]),
    ],
    "1.2.0": [
        ("AI writing", [
            ("X-Change stories", "Write with AI has an X-Change pill choice — color (Pink, Blue, "
             "Purple), duration (Basic, X-Tra Strength, Plus) and flavor (Bimbo, Compliant, "
             "Continue, Leash, Breeder and more, from the X-Change wiki). It writes a proper "
             "X-Change story with that pill's rules, and in the X-Change format the title "
             "becomes the pill's name"),
            ("Write like an author", "Authors… (next to Style) learns a writer's style from "
             "stories you paste in — your own, for example — and the AI then writes like them "
             "when you pick \"Author: name\" under Style"),
            ("Longer stories", "lengths now go Very short (~60), Short (~150), Medium (~300), "
             "Long (~500) and Very long (1000+ words), and stories come out as one block of text"),
            ("No gibberish", "if a small model's writing breaks down into bits of letters, "
             "it's stopped and taken back instead of filling your caption"),
            ("Plain voice", "stories default to the plain, smutty voice of typical TG captions; "
             "pick Steamy romance or Literary under Style"),
        ]),
        ("DeviantArt", [
            ("Gallery folders", "publish to as many folders as you like, subfolders "
             "included; premium and watchers-only folders are marked"),
            ("More options", "Feature, free download, NoAI, display size and watermark, "
             "Creative Commons license, location, a Sta.sh stack, and the picture's source "
             "as the original link"),
            ("Suggest tags", "Send to DA can have your AI pick tags for the story from the "
             "ones TG caption posts on DeviantArt use most"),
            ("Description", "starts as \"Image Source: <link>\" (or \"AI generated\"), then "
             "\"Transcript:\" and the story"),
            ("No blank GIFs", "DeviantArt shows a GIF blank when it has too many pixels "
             "across all its frames, even under 80 MB — Fit under 80 MB now keeps it under "
             "that too, and Send to DA warns first"),
            ("Steadier uploads", "big files get more time, and an upload that stalls or "
             "drops is sent again"),
        ]),
        ("Titles", [
            ("Title Archive", "File → Title Archive keeps every story title you've used. "
             "Import your list (Excel, CSV or text) or pull it from your DeviantArt gallery, "
             "and check a title before you use it — Save and Send to DA warn when a title "
             "(or one very like it) has been used before"),
        ]),
        ("Find Online", [
            ("Hide used", "pictures and GIFs you've already used in a saved or exported "
             "caption are hidden — matched by link and by the picture itself, so a copy on "
             "another site is caught too. Turn it off to see them tagged USED"),
        ]),
        ("Captions", [
            ("Titles that fit", "the title, tagline and watermark scale with the picture, so "
             "they look the same on a small GIF and a full-size clip; a title that's too wide "
             "shrinks to fit"),
            ("Fit under 80 MB", "now works on big videos opened as a single-frame preview, and "
             "GIF size estimates for videos are accurate"),
        ]),
        ("Look", [
            ("Clearer switches", "checkboxes and radio buttons show on/off clearly on dark "
             "themes"),
        ]),
    ],
    "1.1.1": [
        ("Find Online", [
            ("No text", "a new filter (on by default) hides pictures that already have text "
             "on them — captions, meme text, promo overlays — so you get clean bases. A small "
             "corner watermark is allowed"),
            ("More sources", "Wikimedia Commons, and with Mature on, redgifs and pornpics"),
            ("Celebrities", "only big-name celebrities are filtered out now — models, "
             "performers and everyone else come through"),
        ]),
        ("AI writing", [
            ("Stays in the story", "AI-written stories no longer talk about \"the woman in "
             "the picture\" — they describe her directly"),
        ]),
    ],
    "1.1.0": [
        ("Animation", [
            ("Create Animation", "File → Create Animation brings a still picture to life (slow "
             "zoom, pan, pulse, shake) or turns one picture into another — crossfade, wipe, "
             "slide, dissolve, circle reveal, zoom, or a smoke bomb in the color you pick"),
            ("Describe it", "say what should happen and your AI writer plans it as a "
             "sequence — hold, zoom into her face, a jolt, purple smoke to the after picture"),
            ("AI video", "real AI-generated motion through ComfyUI on a PC with a strong "
             "graphics card"),
            ("Keep every 2nd frame", "beside Frames and Speed: a smaller GIF that plays just "
             "as long"),
            ("Smarter Fit under…", "when a GIF still won't fit, offers to drop frames or "
             "shorten it"),
        ]),
        ("Comics & layout", [
            ("Comic Strip", "File → Comic Strip turns several pictures into a comic: a strip, "
             "a grid or a comic-page layout (big panel + small ones, splash panels, manga "
             "page…), wide or tall with the Vertical switch. Crop each panel, and switch its "
             "caption and speech bubble on or off — bubbles point at faces. GIF panels keep "
             "playing"),
            ("Vertical switch", "one switch under the format turns any format vertical "
             "(caption below the picture) — no more separate (Vertical) formats"),
            ("Themed formats", "Goth, Bimbo, Sissy, Magic and Hypno — each with its own "
             "fonts (included with the app) and a patterned caption panel"),
            ("Panel patterns", "Caption tab → Pattern: gradient, spiral, hearts, stars or "
             "vignette behind any caption, in two colors you pick"),
        ]),
        ("Text Boxes", [
            ("Snapping guides", "boxes line up with the picture's center and edges and with "
             "each other as you drag (hold Alt not to); arrow keys nudge 1 pixel"),
            ("Saved styles", "save a box's look by name and give it to any box in one click"),
            ("More control", "copy & paste boxes (even onto another picture), bring to front / "
             "send to back, Ctrl+D duplicates, right-click for everything"),
        ]),
        ("Find Online", [
            ("Filters", "GIFs only, and Mature to include or skip explicit results"),
            ("More sources", "with Mature on: xgroovy.com and porngifs.com, alongside "
             "sex.com — all marked 🔞 MATURE"),
            ("Search ideas", "your AI reads the story and suggests searches for how the "
             "character looks"),
        ]),
        ("AI & themes", [
            ("AI looks at your picture", "a picture model describes it so the story fits who "
             "and what's in it (Settings → AI Writer → Picture model)"),
            ("Make it more erotic", "AI Edit → Make it more erotic turns up the heat: more "
             "desire, tension and sensual detail, same story and ending"),
            ("Match the picture", "AI Edit → Match the picture: the picture model looks at "
             "what she's wearing and how she looks, and the AI corrects the story's final "
             "description to match — a miniskirt and red blouse become the skin-tight jeans "
             "and pink crop top in the photo, red hair becomes blonde"),
            ("Theme Editor", "Settings → Theme → Theme Editor: make your own theme from three "
             "colors, with your own background picture and font"),
        ]),
    ],
    "1.0.0": [
        ("Captions", [
            ("Text Boxes format", "no caption panel: Photoshop-style text boxes on the picture. "
             "Drag to move, drag the edge or corner to resize, double-click to add. Each box "
             "has its own font, colors, outline, shadow, rotation, gradient text and a box "
             "behind the text with adjustable opacity"),
            ("Speech & thought bubbles", "turn a text box into a bubble and drag its tail to "
             "point at someone"),
            ("Inline styling", "*italic* and **bold** in captions, and \"dialogue\" in its "
             "own color"),
            ("Long story", "the full story goes in the DeviantArt description; the image shows "
             "the opening that fits (or your own short version)"),
            ("Before & after", "a second picture beside or above the first, with labels — "
             "a GIF before picture plays along"),
            ("Series", "File → Series numbers your parts, titles them, and opens the previous "
             "part in one click"),
        ]),
        ("Pictures", [
            ("Image framing", "zoom and move the picture inside its frame (drag it, "
             "Ctrl+scroll to zoom), or zoom straight to a face"),
            ("Face-aware text", "new text boxes keep clear of faces"),
            ("Censor boxes", "blur, pixelate or bar out parts of the picture"),
            ("Auto-contrast", "the title and tagline get an outline over busy pictures"),
            ("Watermarks", "any corner, adjustable opacity, or a text watermark"),
        ]),
        ("Posting & saving", [
            ("DeviantArt", "posts are marked mature (choose strict or moderate and the "
             "reasons), with tags, gallery folders and AI / comment settings"),
            ("Post to", "pick DeviantArt, Reddit or X and exports stay under that site's "
             "size limits; WebP stills"),
            ("Autosave", "if the app closes unexpectedly, your work is offered back next time"),
            ("Faster GIFs", "exports and size estimates are up to ~45% faster"),
        ]),
        ("Look & feel", [
            ("Editor view", "a roomy writing space with AI writing tools beside it"),
            ("Themes", "Bimbo, Sissy, Hypno, Pink Pill, Goth and French Maid, most with "
             "animated backgrounds (change them in the Theme Editor)"),
            ("Find Online", "sex.com added as a source"),
        ]),
    ],
}


def _ensure_formats_seeded() -> None:
    """On a fresh install, formats/ won't exist yet under BASE_DIR — seed it
    from the read-only copy of the built-in formats bundled alongside the
    frozen app (RESOURCE_DIR); later built-ins are added to an existing
    install once. No-op when running from source, where the two dirs are the
    same and formats/ is already tracked in git."""
    seed_dir = os.path.join(RESOURCE_DIR, "formats")
    if (not os.path.isdir(seed_dir)
            or os.path.abspath(seed_dir) == os.path.abspath(_FORMATS_DIR)):
        return
    os.makedirs(_FORMATS_DIR, exist_ok=True)
    if not os.listdir(_FORMATS_DIR):
        for fname in os.listdir(seed_dir):
            shutil.copy(os.path.join(seed_dir, fname), os.path.join(_FORMATS_DIR, fname))
    seeded = list(recent_store.get_setting("seeded_formats", []) or [])
    new = [n for n in _LATER_CORE_FORMATS
           if n not in seeded and os.path.isfile(os.path.join(seed_dir, f"{n}.json"))]
    for name in new:
        dst = os.path.join(_FORMATS_DIR, f"{name}.json")
        if not os.path.exists(dst):
            shutil.copy(os.path.join(seed_dir, f"{name}.json"), dst)
    if new:
        recent_store.set_setting("seeded_formats", seeded + new)


def _load_formats() -> dict:
    """Scan formats/ dir and return {name: dict} for every valid format JSON."""
    result = {}
    if not os.path.isdir(_FORMATS_DIR):
        return result
    for fname in sorted(os.listdir(_FORMATS_DIR)):
        if not fname.lower().endswith(".json"):
            continue
        try:
            with open(os.path.join(_FORMATS_DIR, fname), encoding="utf-8") as fh:
                data = json.load(fh)
            name = data.get("name") or os.path.splitext(fname)[0]
            result[name] = data
        except Exception:
            log.warning("FORMAT_LOAD_ERROR  %s", fname)
    return _merge_vertical_twins(result)


_VERTICAL_SUFFIX = " (Vertical)"


def _vertical_twin_base(name: str, formats: dict) -> Optional[str]:
    """"Standard (Vertical)" -> "Standard" when that format exists: older
    versions kept a separate vertical copy of each format, which is now the
    Vertical switch on the plain one."""
    if name.endswith(_VERTICAL_SUFFIX):
        base = name[:-len(_VERTICAL_SUFFIX)]
        if base in formats:
            return base
    return None


def _merge_vertical_twins(formats: dict) -> dict:
    """Hide "X (Vertical)" formats that are just X turned vertical (nothing
    else changed); ones with their own colors or text stay listed."""
    out = {}
    for name, data in formats.items():
        base = _vertical_twin_base(name, formats)
        if (base and data.get("layout") == "vertical"
                and not _format_differs(formats[base], dict(data, layout=formats[base].get("layout")))):
            continue
        out[name] = data
    return out


@functools.lru_cache(maxsize=None)
def _find_font_file(stem: str) -> Optional[str]:
    """Return path to a font file whose name contains `stem` (case-insensitive).
    Cached — this walks every file in the Windows Fonts dir, which is slow enough
    to cause visible preview lag if repeated on every render/keystroke."""
    needle = stem.lower().replace(" ", "").replace("_", "")
    for font_dir in _FONT_DIRS:
        if not os.path.isdir(font_dir):
            continue
        for fname in os.listdir(font_dir):
            if fname.lower().endswith((".ttf", ".otf")):
                candidate = fname.lower().replace(" ", "").replace("_", "").replace("-", "")
                if needle in candidate:
                    return os.path.join(font_dir, fname)
    return None


def _check_aardvark() -> Optional[str]:
    # Font file ships as AARDC___.TTF (truncated 8.3 name)
    return _find_font_file("aardc")


@functools.lru_cache(maxsize=1)
def _scan_all_fonts() -> dict:
    """Return {display_name: file_path} for every font file in the system/user font dirs.

    Display name is read from each file's own name table (family + style, e.g.
    "Arial", "Arial Bold") so entries match what the font is actually called,
    not a guess from its filename. Cached — opening every font file is slow
    enough to notice, and installed fonts don't change while the app is open.
    """
    fonts: dict = {}
    for font_dir in _FONT_DIRS:
        if not os.path.isdir(font_dir):
            continue
        for fname in os.listdir(font_dir):
            if not fname.lower().endswith((".ttf", ".otf")):
                continue
            path = os.path.join(font_dir, fname)
            try:
                family, style = ImageFont.truetype(path, 12).getname()
            except Exception:
                continue
            style = (style or "").strip()
            display = f"{family} {style}" if style and style.lower() != "regular" else family
            fonts.setdefault(display, path)
    return fonts


@functools.lru_cache(maxsize=256)
def _pil_font(family: str, size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    # Special case for Aardvark Cafe
    if family == _AARDVARK_NAME:
        path = _check_aardvark()
        if path:
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
        return ImageFont.load_default(size)

    all_fonts = _scan_all_fonts()
    path = all_fonts.get(f"{family} Bold") if bold else None
    if path is None:
        path = all_fonts.get(family)
    if path is None:
        # Fuzzy fallback for names the scan didn't match exactly
        path = _find_font_file(family)
    if path:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            pass
    # Scalable fallback (Pillow >= 10.1) — the size-less bitmap default is
    # a fixed ~10px, which also defeats Auto-fit.
    return ImageFont.load_default(size)


def _font_list() -> list:
    """All installed font display names, Aardvark Cafe pinned first if present."""
    fonts = sorted(_scan_all_fonts().keys(), key=str.casefold)
    if _AARDVARK_NAME in fonts:
        fonts.remove(_AARDVARK_NAME)
    if _check_aardvark():
        fonts.insert(0, _AARDVARK_NAME)
    return fonts


# ---------------------------------------------------------------------------
# Image compositing
# ---------------------------------------------------------------------------

_MIN_OUTPUT_W = 1280
_MIN_OUTPUT_H = 720

# Ceiling the Auto-fit binary search grows toward — the Font Size field just
# displays whatever size that search lands on, it's not itself a cap (see
# CaptionApp._collect_render_params).
_MAX_AUTO_FONT_SIZE = 200
_EDITOR_SIDEBAR_W = 340
# With a background image, the Editor's writing card stops at this width
# (comfortable line length) so the background shows around it.
_EDITOR_MAX_TEXT_W = 860
# The Editor's sidebar while Write with AI is open in it (it needs more room).
_EDITOR_WRITER_W = 470
# Image height the title/tagline sizes are meant for when "Scale title &
# tagline with image" is on.
_OVERLAY_REF_H = 300
# ...and _OVERLAY_REF_W px wide (a 4:3 frame). Scaling uses whichever side
# is relatively smaller, so a tall, narrow picture doesn't get a title
# sized for its height that runs off its sides.
_OVERLAY_REF_W = 400

# Auto watermark height (footer off, Auto checked): this fraction of the
# image's height, so the watermark keeps the same proportions on a 242px GIF
# as on a 2000px photo instead of a fixed pixel height. Deliberately the
# image alone, not the whole canvas — the watermark sits on the image, and a
# caption panel below it shouldn't make it bigger.
_WM_AUTO_FRAC = 1 / 6


def _auto_watermark_height(frame_size: tuple) -> int:
    return max(1, round(frame_size[1] * _WM_AUTO_FRAC))

# Raw RGBA frame-data threshold above which we warn before loading a GIF/video.
# The app holds source frames AND a separately-rendered cache simultaneously
# (plus temporary RGB copies during save/upload), so actual peak usage runs
# several times higher than this raw estimate — kept conservative accordingly.
_LARGE_MEDIA_WARN_BYTES = 400 * 1024 * 1024

# DeviantArt's hard cap on a single upload — the estimated-size label and the
# Save/Send-to-DA warnings below are both built around this figure.
_DA_MAX_UPLOAD_BYTES = 80 * 1024 * 1024
# DeviantArt also leaves an animated GIF blank (no preview, no file) when it
# is too much picture: width x height x frames. Not documented — GIFs up to
# ~470 million pixels went through and 600 million+ came up empty (2026), so
# keep under 450 million.
_DA_MAX_GIF_PIXELS = 450_000_000

# How many frames to decode+encode as a sample when estimating the output
# size of a still-deferred (large, not-yet-materialized) GIF/video — see
# CaptionApp._estimate_deferred_bytes. Bounded so the estimate stays cheap
# regardless of how huge the real source is.
_DEFERRED_SIZE_SAMPLE_FRAMES = 30

# Web lookup (Find Online…) — how many of a search page's matching posts to
# expand into their actual image galleries, and how many images to pull from
# each, so a single search stays a bounded number of network requests rather
# than fetching every image in every matching post's gallery (some run 40+).
_WL_MAX_POSTS_TO_EXPAND = 12
_WL_MAX_IMAGES_PER_POST = 6
# Images previewed per post for its inline strip — more than are shown, so
# the strip can still fill up after "Single person only" hides some.
_WL_STRIP_CANDIDATES = 12

# Shared, bounded worker pools for Find Online: gallery pages and preview
# thumbnails. Previously every thumbnail started its own thread and pulled
# the full-size image (multi-MB GIFs included) just to show 130px of it.
import concurrent.futures as _cf
_WL_GALLERY_POOL = _cf.ThreadPoolExecutor(max_workers=4, thread_name_prefix="wl-gallery")
_WL_PREVIEW_POOL = _cf.ThreadPoolExecutor(max_workers=6, thread_name_prefix="wl-preview")


# Values _on_format_change falls back to when a format file omits a key —
# so a project snapshot (which lists every key) compares equal to the
# format it came from when nothing was actually changed.
_FORMAT_DEFAULTS = {
    "font_color": "#111111", "page_bg_color": "#f5f5f5", "stroke_color": "#000000",
    "stroke_width": 0, "font_family": "Arial", "bold": False, "padding": 20,
    "auto_size": False, "align": "center", "caption_side": "right",
    "dynamic_width": False, "header_font": "Arial", "header_size": 28,
    "footer_font": "Arial", "footer_size": 16, "footer_enabled": False,
    "scale_overlays": False, "panel_style": "", "panel_color2": "#ffffff",
}
# Per-caption text, not part of what makes a format different.
_FORMAT_PER_CAPTION_KEYS = ("header_text", "footer_text", "name")


def _format_differs(stored: dict, snapshot: dict) -> bool:
    """Whether two format dicts differ in anything but per-caption text and
    orientation (the Vertical switch); cap_panel_size only counts when the
    panel isn't sized dynamically."""
    if (stored.get("layout") == "overlay") != (snapshot.get("layout") == "overlay"):
        return True
    ignore = set(_FORMAT_PER_CAPTION_KEYS) | {"layout"}
    if (stored.get("dynamic_width", _FORMAT_DEFAULTS["dynamic_width"])
            and snapshot.get("dynamic_width", _FORMAT_DEFAULTS["dynamic_width"])):
        ignore.add("cap_panel_size")
    keys = (set(stored) | set(snapshot)) - ignore
    return any(stored.get(k, _FORMAT_DEFAULTS.get(k)) != snapshot.get(k, _FORMAT_DEFAULTS.get(k))
               for k in keys)


def _short_path(path: str, max_len: int = 70) -> str:
    """A menu-friendly path: the tail end if it's too long to show whole."""
    return path if len(path) <= max_len else "…" + path[-(max_len - 1):]


def _wl_badge_gif(img: Image.Image) -> Image.Image:
    """Stamp a small "GIF" tag on a preview so animated results stand out."""
    img = img.copy()
    d = ImageDraw.Draw(img)
    font = _pil_font("Arial", 11, bold=True)
    w = d.textbbox((0, 0), "GIF", font=font)[2] + 8
    d.rectangle((2, 2, 2 + w, 17), fill=(20, 20, 20))
    d.text((6, 3), "GIF", font=font, fill=(255, 255, 255))
    return img


def _wl_badge_used(img: Image.Image) -> Image.Image:
    """Stamp a "USED" tag (bottom-left) on a preview of a picture already
    used in a saved caption — shown when "Hide used" is off."""
    img = img.copy()
    d = ImageDraw.Draw(img)
    font = _pil_font("Arial", 11, bold=True)
    w = d.textbbox((0, 0), "USED", font=font)[2] + 8
    y = img.height - 17
    d.rectangle((2, y, 2 + w, y + 15), fill=(192, 57, 43))
    d.text((6, y + 1), "USED", font=font, fill=(255, 255, 255))
    return img


def _human_size(num_bytes: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num_bytes < 1024 or unit == "GB":
            return f"{num_bytes:.1f} {unit}"
        num_bytes /= 1024
    return f"{num_bytes:.1f} GB"


def _over_da_limit_msg(num_bytes: int) -> Optional[str]:
    """None if num_bytes fits DeviantArt's upload cap, else a warning string."""
    if num_bytes <= _DA_MAX_UPLOAD_BYTES:
        return None
    return (f"This file is {_human_size(num_bytes)}, which exceeds DeviantArt's "
            f"{_human_size(_DA_MAX_UPLOAD_BYTES)} upload limit.")


def _gif_pixels(path: str) -> int:
    """Width x height x frames of a GIF file (0 if it isn't one)."""
    try:
        with Image.open(path) as im:
            if im.format != "GIF":
                return 0
            return im.width * im.height * getattr(im, "n_frames", 1)
    except Exception:
        return 0


def _over_da_gif_pixels_msg(path: str) -> Optional[str]:
    """None if the GIF is within what DeviantArt processes, else a warning."""
    px = _gif_pixels(path)
    if px <= _DA_MAX_GIF_PIXELS:
        return None
    return (f"This GIF is {px / 1e6:.0f} million pixels across all its frames "
            f"(width × height × frames). DeviantArt shows GIFs over about "
            f"{_DA_MAX_GIF_PIXELS / 1e6:.0f} million as blank. Use Fit under 80 MB "
            "first; it keeps the GIF under both limits.")


def _pad_to_macro_block(arr: np.ndarray, block: int = 16) -> np.ndarray:
    """Pad a HxWx3 array on the bottom/right (edge-replicated) so both
    dimensions are multiples of `block`. Caption widths/heights are
    arbitrary user-chosen integers, essentially never a multiple of 16, so
    without this imageio/ffmpeg silently stretches every MP4 frame to the
    nearest multiple — a real (if small) content distortion, not just a
    cosmetic warning."""
    h, w = arr.shape[:2]
    pad_h = (-h) % block
    pad_w = (-w) % block
    if pad_h == 0 and pad_w == 0:
        return arr
    return np.pad(arr, ((0, pad_h), (0, pad_w), (0, 0)), mode="edge")


# Watermark corners: (label, build_composite watermark_pos code).
_WM_POSITIONS = (("Bottom left", "bl"), ("Bottom right", "br"),
                 ("Top left", "tl"), ("Top right", "tr"))
_WM_POS_CODE = dict(_WM_POSITIONS)
_WM_POS_LABEL = {code: label for label, code in _WM_POSITIONS}


def _hex_to_rgb(color: str) -> tuple:
    h = color.strip().lstrip("#")
    if len(h) == 3:              # "#f0c" shorthand (hand-edited formats/projects)
        h = "".join(c * 2 for c in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


# ---------------------------------------------------------------------------
# Emoji
#
# Caption fonts have no emoji glyphs, so pasted text like "Megan ❤️ ... 💕"
# rendered as boxes. Emoji runs are drawn with Windows' color emoji font
# (Segoe UI Emoji) instead, mixed into the line with the caption font.
# Pillow here has no text-shaping library (raqm), so multi-part emoji —
# skin tones, ZWJ sequences like 👩🏼‍🦰 — can't be joined into one glyph;
# they're drawn as their base emoji (👩) rather than as loose pieces.
# ---------------------------------------------------------------------------

_EMOJI_FONT_PATH = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "seguiemj.ttf")
# Emoji drawn at this fraction of the text size sit at about cap height.
_EMOJI_SCALE = 0.8
_EMOJI_BASE = "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2300-\u23FF]"
_EMOJI_RE = re.compile(
    "(?:[\U0001F1E6-\U0001F1FF]{2})"  # flag pairs
    "|(?:" + _EMOJI_BASE
    + "(?:[\uFE0E\uFE0F]|[\U0001F3FB-\U0001F3FF]|\u200D" + _EMOJI_BASE + "?)*)")
_EMOJI_MODIFIERS = re.compile("[\uFE0E\uFE0F\U0001F3FB-\U0001F3FF]")


_ICON_FONT_PATH = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "segmdl2.ttf")
# Windows' own line icons (Segoe MDL2 Assets), by what they're for.
_GLYPHS = {"editor": 0xE70F, "builder": 0xEB9F, "ai": 0xE790, "find": 0xE721,
           "open": 0xED25, "save": 0xE74E, "settings": 0xE713, "back": 0xE72B,
           "look": 0xE790, "writer": 0xE70F, "da": 0xE724, "whatsnew": 0xE734,
           "smooth": 0xE7E6, "shorten": 0xE8C6, "expand": 0xE710, "grammar": 0xE73E,
           "spicy": 0xEB51, "match": 0xEB9F, "custom": 0xE8BD, "stop": 0xE711,
           "sparkle": 0xE945, "file": 0xE8A5, "keys": 0xE765,
           "formats": 0xF0E2}


@functools.lru_cache(maxsize=128)
def _glyph_image(key: str, color: str, px: int = 16) -> Optional[Image.Image]:
    """One of Windows' line icons (_GLYPHS) in `color`, px square — drawn
    large and scaled down so it stays smooth."""
    try:
        font = ImageFont.truetype(_ICON_FONT_PATH, 96)
    except OSError:
        return None
    big = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    ImageDraw.Draw(big).text((16, 16), chr(_GLYPHS[key]), font=font, fill=color)
    box = big.getbbox()
    if not box:
        return None
    big = big.crop(box)
    big.thumbnail((px, px), Image.LANCZOS)
    out = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    out.paste(big, ((px - big.width) // 2, (px - big.height) // 2))
    return out


@functools.lru_cache(maxsize=64)
def _emoji_font(size: float) -> Optional[ImageFont.FreeTypeFont]:
    try:
        return ImageFont.truetype(_EMOJI_FONT_PATH, max(1.0, size))
    except OSError:
        return None


def _emoji_display(seq: str) -> str:
    """What to draw for one matched emoji sequence: its base emoji (see the
    raqm note above); flag pairs are kept as-is."""
    if "\u200D" in seq:
        seq = seq.split("\u200D", 1)[0]
    return _EMOJI_MODIFIERS.sub("", seq) or seq


def _rich_segments(text: str) -> list:
    """[(text, is_emoji)] — consecutive runs; [] emoji runs hold the display
    form from _emoji_display."""
    segs, pos = [], 0
    for m in _EMOJI_RE.finditer(text):
        if m.start() > pos:
            segs.append((text[pos:m.start()], False))
        segs.append((_emoji_display(m.group()), True))
        pos = m.end()
    if pos < len(text):
        segs.append((text[pos:], False))
    return segs


def _has_emoji(text: str) -> bool:
    return _EMOJI_RE.search(text) is not None


def _emoji_font_for(font: ImageFont.FreeTypeFont) -> Optional[ImageFont.FreeTypeFont]:
    size = getattr(font, "size", None)
    return _emoji_font(round(size * _EMOJI_SCALE * 4) / 4) if size else None


def _text_w(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont) -> float:
    """Rendered width of text including any emoji. Text without emoji is
    measured exactly as before (bbox right edge)."""
    efont = _emoji_font_for(font) if _has_emoji(text) else None
    if efont is None:
        return draw.textbbox((0, 0), text, font=font)[2]
    return sum((efont if is_emoji else font).getlength(seg)
               for seg, is_emoji in _rich_segments(text))


@functools.lru_cache(maxsize=256)
def _emoji_dy(font: ImageFont.FreeTypeFont, efont: ImageFont.FreeTypeFont) -> float:
    """Vertical offset that centers emoji on the text's "Ag" band."""
    t = font.getbbox("Ag")
    e = efont.getbbox("\U0001F600")
    return (t[1] + t[3]) / 2 - (e[1] + e[3]) / 2


def _draw_rich(draw: ImageDraw.ImageDraw, xy: tuple, text: str,
               font: ImageFont.FreeTypeFont, fill, stroke_width: int = 0,
               stroke_fill=None, emoji_color: bool = True) -> None:
    """draw.text() that also renders emoji. emoji_color=False draws emoji as
    solid `fill` silhouettes (used for drop shadows)."""
    efont = _emoji_font_for(font) if _has_emoji(text) else None
    if efont is None:
        draw.text(xy, text, font=font, fill=fill, stroke_width=stroke_width,
                  stroke_fill=stroke_fill)
        return
    x, y = xy
    dy = _emoji_dy(font, efont)
    for seg, is_emoji in _rich_segments(text):
        if is_emoji:
            if emoji_color:
                draw.text((x, y + dy), seg, font=efont, embedded_color=True)
            else:
                draw.text((x, y + dy), seg, font=efont, fill=fill)
            x += efont.getlength(seg)
        else:
            draw.text((x, y), seg, font=font, fill=fill, stroke_width=stroke_width,
                      stroke_fill=stroke_fill)
            x += font.getlength(seg)


_WORD_W_CACHE: dict = {}   # (font, word) -> width: Auto-fit and Long story wrap the same words many times


def _word_w(draw: ImageDraw.ImageDraw, word: str, font: ImageFont.FreeTypeFont) -> float:
    w = _WORD_W_CACHE.get((font, word))
    if w is None:
        if len(_WORD_W_CACHE) > 50_000:
            _WORD_W_CACHE.clear()
        w = _WORD_W_CACHE[(font, word)] = _text_w(draw, word, font)
    return w


def _split_long_words(words: list, font: ImageFont.FreeTypeFont, max_px: int,
                      draw: ImageDraw.ImageDraw) -> list:
    """Break any word wider than max_px (a URL, "Aaaaaaah", ...) into
    pieces that fit. Word-level wrapping alone left such a word on one
    overlong line that ran off the side of the panel, and Auto-fit — which
    only counts lines against the panel height — never noticed."""
    out = []
    for word in words:
        if len(word) <= 1 or _word_w(draw, word, font) <= max_px:
            out.append(word)
            continue
        piece = ""
        for ch in word:
            if piece and _text_w(draw, piece + ch, font) > max_px:
                out.append(piece)
                piece = ch
            else:
                piece += ch
        out.append(piece)
    return out


def _wrap_lines(text: str, font: ImageFont.FreeTypeFont, max_px: int,
                draw: ImageDraw.ImageDraw) -> list:
    # Measures each word once and sums cached widths, rather than
    # re-measuring the whole accumulated line on every word (that earlier
    # approach was near-quadratic in words-per-line — negligible for a
    # short caption, but for a few hundred words wrapped into a narrow
    # panel at a small auto-fit font size, i.e. many words per line, it was
    # the actual multi-second cost behind the UI going "Not Responding" on
    # a large paste). This ignores inter-word kerning, which is visually
    # indistinguishable from the exact measurement in practice.
    space_w = draw.textbbox((0, 0), " ", font=font)[2]
    lines = []
    for paragraph in (text.splitlines() or [""]):
        words = paragraph.split()
        if not words:
            lines.append("")
            continue
        current_words: list = []
        current_w = 0
        for word in _split_long_words(words, font, max_px, draw):
            word_w = _word_w(draw, word, font)
            added_w = word_w if not current_words else space_w + word_w
            if current_words and current_w + added_w > max_px:
                lines.append(" ".join(current_words))
                current_words = [word]
                current_w = word_w
            else:
                current_words.append(word)
                current_w += added_w
        lines.append(" ".join(current_words))
    return lines


# ---------------------------------------------------------------------------
# Inline styling
#
# In the caption, *word* is drawn in italics and **word** in bold (the
# markers themselves aren't drawn), and "dialogue in quotes" can be drawn in
# its own color — what caption artists otherwise do by hand. Text without
# any markers goes through the plain _wrap_lines path exactly as before.
# ---------------------------------------------------------------------------

_STYLE_BOLD, _STYLE_ITALIC, _STYLE_QUOTE = 1, 2, 4
_MARKUP_RE = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*|\*(?=[^\s*])(.+?)(?<=[^\s*])\*", re.S)
_QUOTE_RE = re.compile('"[^"\n]+"|\u201c[^\u201d\n]+\u201d')
# Lean of a synthesized italic (for fonts without an italic file).
_ITALIC_SLANT = 0.2


def _has_markup(text: str) -> bool:
    return _MARKUP_RE.search(text) is not None


def _styled_chars(text: str, markup: bool = True, quotes: bool = False) -> tuple:
    """(plain, flags): text with the * / ** markers removed, and a style flag
    (_STYLE_*) for each remaining character. Markers can nest
    ("**bold with *italic* inside**")."""
    parts: list = []
    flags: list = []

    def walk(sub: str, base: int) -> None:
        pos = 0
        for m in (_MARKUP_RE.finditer(sub) if markup else ()):
            parts.append(sub[pos:m.start()])
            flags.extend([base] * (m.start() - pos))
            if m.group(1) is not None:
                walk(m.group(1), base | _STYLE_BOLD)
            else:
                walk(m.group(2), base | _STYLE_ITALIC)
            pos = m.end()
        parts.append(sub[pos:])
        flags.extend([base] * (len(sub) - pos))

    walk(text, 0)
    plain = "".join(parts)
    if quotes:
        for m in _QUOTE_RE.finditer(plain):
            for i in range(m.start(), m.end()):
                flags[i] |= _STYLE_QUOTE
    return plain, flags


@functools.lru_cache(maxsize=256)
def _style_font(family: str, size: float, bold: bool, italic: bool) -> tuple:
    """(font, synthetic_italic) for a styled run. Uses the family's own
    italic file when installed; otherwise the upright font, which the
    caller then slants (see _draw_slanted)."""
    if italic:
        fonts = _scan_all_fonts()
        names = ((f"{family} Bold Italic", f"{family} Bold Oblique") if bold
                 else (f"{family} Italic", f"{family} Oblique"))
        for name in names:
            path = fonts.get(name)
            if path:
                try:
                    return ImageFont.truetype(path, size), False
                except Exception:
                    pass
    return _pil_font(family, size, bold), italic


def _seg_len(seg: str, font: ImageFont.FreeTypeFont) -> float:
    """Advance width of a run — what the next run starts after."""
    key = (font, seg, "len")
    w = _WORD_W_CACHE.get(key)
    if w is not None:
        return w
    w = None
    if _has_emoji(seg):
        efont = _emoji_font_for(font)
        if efont is not None:
            w = sum((efont if e else font).getlength(t) for t, e in _rich_segments(seg))
    if w is None:
        w = font.getlength(seg)
    if len(_WORD_W_CACHE) > 50_000:
        _WORD_W_CACHE.clear()
    _WORD_W_CACHE[key] = w
    return w


def _needs_styling(text: str, markup: bool, quotes: bool) -> bool:
    return (markup and _has_markup(text)) or (quotes and _QUOTE_RE.search(text) is not None)


def _styled_lines(text: str, family: str, size: float, bold: bool, max_px: float,
                  markup: bool = True, quotes: bool = False) -> list:
    """Word-wrap styled text into lines of [(segment, flags)] runs — each
    word measured in its own (bold/italic) font, so styled text wraps the
    same way it's drawn."""
    plain, flags = _styled_chars(text, markup, quotes)

    def font_for(fl: int) -> ImageFont.FreeTypeFont:
        return _style_font(family, size, bold or bool(fl & _STYLE_BOLD),
                           bool(fl & _STYLE_ITALIC))[0]

    def runs_of(a: int, b: int) -> list:
        runs, i = [], a
        while i < b:
            j = i
            while j < b and flags[j] == flags[i]:
                j += 1
            runs.append((plain[i:j], flags[i]))
            i = j
        return runs

    def width(runs: list) -> float:
        return sum(_seg_len(seg, font_for(fl)) for seg, fl in runs)

    space_w = font_for(0).getlength(" ")
    lines: list = []
    offset = 0
    for para in plain.split("\n"):
        start = offset
        offset += len(para) + 1
        words = [(m.start() + start, m.end() + start) for m in re.finditer(r"\S+", para)]
        if not words:
            lines.append([])
            continue
        pieces = []
        for a, b in words:  # break words wider than the panel (see _split_long_words)
            if b - a > 1 and width(runs_of(a, b)) > max_px:
                c = a
                for k in range(a + 1, b + 1):
                    if k - c > 1 and width(runs_of(c, k)) > max_px:
                        pieces.append((c, k - 1))
                        c = k - 1
                pieces.append((c, b))
            else:
                pieces.append((a, b))
        cur: list = []
        cur_w = 0.0
        for a, b in pieces:
            runs = runs_of(a, b)
            w = width(runs)
            if cur and cur_w + space_w + w > max_px:
                lines.append(cur)
                cur, cur_w = list(runs), w
            else:
                if cur:
                    cur.append((" ", flags[a - 1] if plain[a - 1] == " " else 0))
                    cur_w += space_w
                cur.extend(runs)
                cur_w += w
        lines.append(cur)
    # Merge neighbouring runs of the same style (fewer draw calls).
    merged = []
    for line in lines:
        out: list = []
        for seg, fl in line:
            if out and out[-1][1] == fl:
                out[-1] = (out[-1][0] + seg, fl)
            else:
                out.append((seg, fl))
        merged.append(out)
    return merged


def _count_lines(text: str, family: str, size: float, bold: bool, max_px: float,
                 draw: ImageDraw.ImageDraw, markup: bool = False) -> int:
    """Wrapped line count, styled or plain — what Auto-fit measures."""
    if _needs_styling(text, markup, False):
        return len(_styled_lines(text, family, size, bold, max_px, markup))
    return len(_wrap_lines(text, _pil_font(family, size, bold), max_px, draw))


def _draw_slanted(draw: ImageDraw.ImageDraw, xy: tuple, seg: str,
                  font: ImageFont.FreeTypeFont, fill, stroke_width: int,
                  stroke_fill, emoji_color: bool) -> None:
    """Draw a run in faux italics: render it upright onto its own layer,
    shear that, and composite it onto the draw's image."""
    target = getattr(draw, "_image", None)
    if target is None:
        _draw_rich(draw, xy, seg, font, fill, stroke_width, stroke_fill, emoji_color)
        return
    asc, desc = font.getmetrics()
    pad = stroke_width + 2
    h = asc + desc + pad * 2
    lean = int(h * _ITALIC_SLANT) + 1
    w = int(_seg_len(seg, font)) + pad * 2 + lean
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    _draw_rich(ImageDraw.Draw(layer), (pad, pad), seg, font, fill, stroke_width, stroke_fill,
               emoji_color)
    layer = layer.transform(layer.size, Image.AFFINE,
                            (1, _ITALIC_SLANT, -_ITALIC_SLANT * h, 0, 1, 0), Image.BICUBIC)
    dx, dy = round(xy[0]) - pad, round(xy[1]) - pad
    sx, sy = max(0, -dx), max(0, -dy)
    if sx < layer.width and sy < layer.height:
        target.alpha_composite(layer, (max(0, dx), max(0, dy)), (sx, sy))


def _runs_w(runs: list, family: str, size: float, bold: bool) -> float:
    return sum(_seg_len(seg, _style_font(family, size, bold or bool(fl & _STYLE_BOLD),
                                         bool(fl & _STYLE_ITALIC))[0]) for seg, fl in runs)


def _draw_runs(draw: ImageDraw.ImageDraw, xy: tuple, runs: list, family: str, size: float,
               bold: bool, fill, quote_fill, stroke_width: int = 0, stroke_fill=None,
               emoji_color: bool = True) -> None:
    x, y = xy
    for seg, fl in runs:
        font, synth = _style_font(family, size, bold or bool(fl & _STYLE_BOLD),
                                  bool(fl & _STYLE_ITALIC))
        color = quote_fill if (fl & _STYLE_QUOTE and quote_fill is not None) else fill
        if synth and seg.strip():
            _draw_slanted(draw, (x, y), seg, font, color, stroke_width, stroke_fill, emoji_color)
        else:
            _draw_rich(draw, (x, y), seg, font, color, stroke_width, stroke_fill, emoji_color)
        x += _seg_len(seg, font)


def _fit_font_size(text: str, font_family: str, max_size: int,
                   area_w: int, area_h: int, padding: int,
                   stroke_width: int = 0, bold: bool = False, markup: bool = False) -> int:
    """Binary-search for the largest font size where wrapped text fits in area_w×area_h."""
    if not text.strip():
        return max_size
    tmp_draw = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    lo, hi, best = 6, max_size, 6
    while lo <= hi:
        mid = (lo + hi) // 2
        n_lines = _count_lines(text, font_family, mid, bold,
                               area_w - padding * 2 - stroke_width * 2, tmp_draw, markup)
        total_h = n_lines * int(mid * 1.3) + padding * 2
        if total_h <= area_h:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return best


# Smallest caption text, in pixels of the exported file, that counts as
# readable. Exports are viewed at full resolution, so this is an absolute
# size — not a share of the image height (a 1.5%-of-height, ~22px caption
# on a 1402px-tall export reads fine). Adjustable in the Editor.
_READABLE_MIN_PX = 20


def _words_that_fit(text: str, raw: dict, min_px: Optional[float] = None) -> int:
    """How many of text's words fit the caption panel with the text at
    least min_px (default _READABLE_MIN_PX) tall in the exported image — the
    Editor's "fits beside the image" check and the target for "Shorten to
    fit". Returns len(words) when it already fits."""
    words = text.split()
    if not words or raw.get("frame_size") is None or raw.get("layout") == "overlay":
        return len(words)
    fw, fh = raw["frame_size"]
    layout = raw["layout"]
    total_w, total_h = _panel_total_size(fw, fh, raw["width"], layout)
    scale, new_w, new_h = _output_scale(total_w, total_h, raw["output_override"],
                                        raw["output_size_pct"])
    if (new_w, new_h) == (total_w, total_h):
        scale = 1.0
    s_cap = max(1, round(raw["width"] * scale))
    area_w, area_h = (new_w, s_cap) if layout == "vertical" else (s_cap, new_h)
    pad = round(raw["pad"] * scale)
    stroke = round(raw["stroke_w"] * scale)
    size = float(min_px or _READABLE_MIN_PX)
    line_h = int(size * 1.3)
    draw = ImageDraw.Draw(Image.new("RGBA", (1, 1)))

    def fits(n: int) -> bool:
        n_lines = _count_lines(" ".join(words[:n]), raw["font_family"], size, raw["bold"],
                               area_w - pad * 2 - stroke * 2, draw, raw.get("markup", False))
        return n_lines * line_h + pad * 2 <= area_h

    if fits(len(words)):
        return len(words)
    lo, hi, best = 1, len(words), 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if fits(mid):
            best, lo = mid, mid + 1
        else:
            hi = mid - 1
    return best


# Long story mode: the caption box holds the whole story (it goes in the
# DeviantArt description) and the image shows its opening, cut at the end of
# a sentence where it stops fitting, followed by this line.
_STORY_ENDING = "(The story continues in the description ⬇)"
_SENTENCE_END_RE = re.compile(r"[.!?…][\"'”’)\]*]*$")
_EXCERPT_CACHE: "collections.OrderedDict" = collections.OrderedDict()


def _raw_output_scale(raw: dict) -> float:
    """The scale build_composite will draw raw's composite at."""
    fw, fh = raw["frame_size"]
    total_w, total_h = _panel_total_size(fw, fh, raw["width"], raw["layout"])
    scale, new_w, new_h = _output_scale(total_w, total_h, raw["output_override"],
                                        raw["output_size_pct"])
    return 1.0 if (new_w, new_h) == (total_w, total_h) else scale


def _fits_at(text: str, raw: dict, px: float, draw: Optional[ImageDraw.ImageDraw] = None) -> bool:
    """Whether text, line breaks and all, fits the caption panel at px
    (rounded up to the whole size Auto-fit works in) in the exported image."""
    fw, fh = raw["frame_size"]
    layout = raw["layout"]
    total_w, total_h = _panel_total_size(fw, fh, raw["width"], layout)
    scale = _raw_output_scale(raw)
    new_w, new_h = round(total_w * scale), round(total_h * scale)
    s_cap = max(1, round(raw["width"] * scale))
    area_w, area_h = (new_w, s_cap) if layout == "vertical" else (s_cap, new_h)
    pad = round(raw["pad"] * scale)
    stroke = round(raw["stroke_w"] * scale)
    size = math.ceil(px)
    n = _count_lines(text, raw["font_family"], size, raw["bold"], area_w - pad * 2 - stroke * 2,
                     draw or ImageDraw.Draw(Image.new("RGBA", (1, 1))), raw.get("markup", False))
    return n * int(size * 1.3) + pad * 2 <= area_h


def _story_excerpt(story: str, raw: dict, px: float, ending: str = _STORY_ENDING) -> str:
    """The longest opening of story that fits the caption panel with text
    px tall in the exported image, ending at a sentence end where one is
    near, then `ending` on its own line. The whole story if it all fits."""
    spans = list(re.finditer(r"\S+", story))
    n = len(spans)
    if not n:
        return story
    draw = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    tail = f"\n\n{ending.strip()}" if ending.strip() else ""

    def upto(k: int) -> str:
        return story[:spans[k - 1].end()].rstrip()

    def fits(k: int) -> bool:
        return _fits_at(upto(k) + tail, raw, px, draw)

    # Grow the opening (32, 64, 128… words) until it stops fitting, then
    # binary search inside the last step — only ever measuring about as much
    # text as fits, not a whole 2,000-word story on every pass.
    best, k = 0, 32
    while True:
        if k >= n:
            if _fits_at(story, raw, px, draw):
                return story
            hi = n - 1
            break
        if not fits(k):
            hi = k - 1
            break
        best, k = k, k * 2
    lo = best + 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if fits(mid):
            best, lo = mid, mid + 1
        else:
            hi = mid - 1
    if best == 0:
        return tail.strip() or upto(1)
    for k in range(best, max(0, int(best * 0.6)), -1):
        if _SENTENCE_END_RE.search(spans[k - 1].group()):
            return upto(k) + tail
    return upto(best).rstrip(",;:—–-") + "…" + tail


def _image_text(raw: dict) -> str:
    """The caption drawn on the image: the caption itself, or in Long story
    mode your own short version or else the opening that fits."""
    text = raw["text"]
    if (not raw.get("story_mode") or raw.get("chat_messages") is not None
            or raw.get("frame_size") is None or raw.get("layout") == "overlay"):
        return text
    if (raw.get("story_image_text") or "").strip():
        return raw["story_image_text"]
    if raw.get("auto_size"):
        px = float(raw.get("min_px") or _READABLE_MIN_PX)
    else:
        px = max(1.0, raw["field_size"] * _raw_output_scale(raw))
    ending = raw.get("story_ending", _STORY_ENDING)
    key = (text, ending, px, tuple(raw["frame_size"]), raw["width"], raw["layout"], raw["pad"],
           raw["stroke_w"], raw["font_family"], raw["bold"], raw.get("markup", False),
           raw["output_override"], raw["output_size_pct"])
    with _OVERLAY_CACHE_LOCK:
        hit = _EXCERPT_CACHE.get(key)
    if hit is None:
        hit = _story_excerpt(text, raw, px, ending)
        with _OVERLAY_CACHE_LOCK:
            _EXCERPT_CACHE[key] = hit
            while len(_EXCERPT_CACHE) > 8:
                _EXCERPT_CACHE.popitem(last=False)
    return hit


# Where the export is headed: each site's upload limits (bytes) as of 2026 —
# sites change these, so they all live here. max_side: longest edge the site
# keeps (larger stills are scaled down before saving).
_MB = 1_000_000
_SITE_LIMITS = {
    "DeviantArt": {"image": _DA_MAX_UPLOAD_BYTES, "gif": _DA_MAX_UPLOAD_BYTES,
                   "video": _DA_MAX_UPLOAD_BYTES},
    "Reddit": {"image": 20 * _MB, "gif": 100 * _MB, "video": 1000 * _MB},
    "X / Twitter": {"image": 5 * _MB, "gif": 15 * _MB, "video": 512 * _MB, "max_side": 4096},
    "No limit": {},
}
_KIND_WORD = {"image": "image", "gif": "GIF", "video": "video"}


def _limit_label(num_bytes: int) -> str:
    mb = num_bytes / (1024 * 1024 if num_bytes == _DA_MAX_UPLOAD_BYTES else _MB)
    return f"{mb:g} MB"


def _over_site_limit_msg(num_bytes: int, site: str, kind: str) -> Optional[str]:
    """Warning text if num_bytes is over site's limit for this kind of file."""
    limit = _SITE_LIMITS.get(site, {}).get(kind)
    if not limit or num_bytes <= limit:
        return None
    return (f"This file is {_human_size(num_bytes)}, over {site}'s "
            f"{_limit_label(limit)} {_KIND_WORD[kind]} limit.")


def _save_still(img: Image.Image, path: str, limit: Optional[int] = None,
                max_side: Optional[int] = None) -> list:
    """Save a still image to path in the format its extension names,
    shrinking it until it's under limit bytes: first the longest edge to
    max_side, then (JPEG/WebP) lower quality, then smaller dimensions.
    Returns notes on what was changed, for the "Saved" message."""
    ext = os.path.splitext(path)[1].lower()
    notes = []
    if ext in (".jpg", ".jpeg", ".bmp"):
        img = img.convert("RGB")
    if max_side and max(img.size) > max_side:
        k = max_side / max(img.size)
        img = img.resize((max(1, round(img.width * k)), max(1, round(img.height * k))),
                         Image.LANCZOS)
        notes.append(f"scaled to {img.width}×{img.height} (the site's largest size)")

    if ext in (".jpg", ".jpeg"):
        steps = [dict(format="JPEG", quality=q, subsampling=0 if q >= 90 else 2)
                 for q in (95, 90, 85, 80, 72)]
    elif ext == ".webp":
        steps = [dict(format="WEBP", lossless=True, method=4)] + [
            dict(format="WEBP", quality=q, method=4) for q in (92, 85, 78, 70)]
    elif ext == ".bmp":
        steps = [dict(format="BMP")]
    else:
        steps = [dict(format="PNG", optimize=True)]

    def encode(im: Image.Image, opts: dict) -> bytes:
        buf = io.BytesIO()
        im.save(buf, **opts)
        return buf.getvalue()

    best_opts = steps[0]
    data = b""
    shrunk = False
    for _attempt in range(14):
        for opts in steps:
            data = encode(img, opts)
            if not limit or len(data) <= limit:
                break
        if not limit or len(data) <= limit:
            break
        img = img.resize((max(1, round(img.width * 0.85)), max(1, round(img.height * 0.85))),
                         Image.LANCZOS)
        steps = steps[-1:]   # already at the lowest quality
        shrunk = True
    if opts is not best_opts and opts.get("quality"):
        notes.append(f"{opts['format'].replace('WEBP', 'WebP')} quality {opts['quality']}")
    if shrunk:
        notes.append(f"scaled to {img.width}×{img.height} to fit the size limit")
    with open(path, "wb") as fh:
        fh.write(data)
    return notes


def _resolve_composite_kwargs(raw: dict) -> tuple:
    """Turn a CaptionApp._gather_raw_params() dict into build_composite
    kwargs, running Auto-fit's font-size search if enabled. Pure — touches
    no Tk state — so it's safe to run on a background thread; that's the
    whole point of splitting it out from CaptionApp._collect_render_params,
    since Auto-fit's search is the expensive part that used to block the UI
    on a large caption. Returns (kwargs, resolved_font_size)."""
    text = _image_text(raw)
    width = raw["width"]
    pad = raw["pad"]
    stroke_w = raw["stroke_w"]
    bold = raw["bold"]
    layout = raw["layout"]

    if layout == "overlay":
        text = ""   # no caption panel: the text is in the text boxes
    if raw["auto_size"] and raw["frame_size"] is not None and layout != "overlay":
        fw, fh = raw["frame_size"]
        # Fit against the panel exactly as build_composite will draw it —
        # at output resolution, with padding/stroke scaled the same way —
        # rather than at the source's natural size. Text measured small and
        # then drawn ~3x larger doesn't wrap identically, so a caption that
        # "fit" could still spill past the panel.
        total_w, total_h = _panel_total_size(fw, fh, width, layout)
        scale, new_w, new_h = _output_scale(total_w, total_h, raw["output_override"],
                                            raw["output_size_pct"])
        if (new_w, new_h) == (total_w, total_h):
            scale, new_w, new_h = 1.0, total_w, total_h
        s_cap = max(1, round(width * scale))
        # Vertical: panel spans full image width; cap_width is the panel height.
        area_w, area_h = (new_w, s_cap) if layout == "vertical" else (s_cap, new_h)
        s_pad = round(pad * scale)
        s_stroke = round(stroke_w * scale)
        max_size = int(_MAX_AUTO_FONT_SIZE * scale)
        if raw.get("chat_messages") is not None:
            fitted = _fit_chat_font_size(raw["chat_messages"], raw["font_family"],
                                         max_size, area_w, area_h, s_pad, bold)
        else:
            fitted = _fit_font_size(text, raw["font_family"], max_size,
                                    area_w, area_h, s_pad, s_stroke, bold,
                                    raw.get("markup", False))
        # Back to the Font Size field's units, rounded down to a quarter
        # point so the drawn size (this x scale) never exceeds what fit.
        size = max(0.25, int(fitted / scale * 4) / 4)
    else:
        size = raw["field_size"]

    # "Scale title & tagline with image": sizes are for a 400x300 image and
    # grow/shrink with the real one (by its relatively smaller side), so they
    # keep the same proportion on any source. The footer-linked watermark
    # (2x footer size) follows along.
    overlay_k = 1.0
    if raw.get("scale_overlays") and raw.get("frame_size"):
        ofw, ofh = raw["frame_size"]
        overlay_k = min(ofw / _OVERLAY_REF_W, ofh / _OVERLAY_REF_H)
    footer_size = raw["footer_size"] * overlay_k
    watermark_height = raw["watermark_height"]
    if raw["footer_enabled"] and overlay_k != 1.0:
        watermark_height = max(1, round(watermark_height * overlay_k))

    kwargs: dict = dict(
        text=text,
        chat_messages=raw.get("chat_messages"),
        bubble_color=raw.get("bubble_color", "blue"),
        cap_width=width,
        page_bg=raw["page_bg"],
        panel_style=raw.get("panel_style", ""),
        font_family=raw["font_family"],
        font_size=size,
        font_color=raw["font_color"],
        padding=pad,
        stroke_width=stroke_w,
        stroke_color=raw["stroke_color"],
        bold=bold,
        shadow=raw["shadow"],
        align=raw["align"],
        fmt=raw["fmt"],
        layout=layout,
        caption_side=raw["caption_side"],
        footer_enabled=raw["footer_enabled"],
        footer_text=raw["footer_text"],
        footer_font=raw["footer_font"],
        footer_size=footer_size,
        watermark_path=raw["watermark_path"],
        watermark_height=watermark_height,
        output_override=raw["output_override"],
        output_size_pct=raw["output_size_pct"],
        # GIF sources are already low-res and dithered: LANCZOS only blurs
        # the dither into fresh colors, roughly tripling the exported GIF's
        # size for no visible gain. Nearest keeps the source's own pixels.
        upscale_filter="nearest" if raw.get("source_is_gif") else "lanczos",
        inline_markup=raw.get("markup", False),
        dialogue_color=raw.get("dialogue_color", ""),
        zoom=raw.get("zoom", 1.0),
        pan_x=raw.get("pan_x", 0.0),
        pan_y=raw.get("pan_y", 0.0),
        watermark_pos=raw.get("watermark_pos", "bl"),
        watermark_opacity=raw.get("watermark_opacity", 1.0),
    )
    if layout == "overlay":
        kwargs["text_boxes"] = raw.get("text_boxes") or []
    if raw.get("censors"):
        kwargs["censors"] = raw["censors"]
    if raw.get("watermark_text"):
        kwargs.update(watermark_text=raw["watermark_text"],
                      watermark_text_color=raw.get("watermark_text_color", "#ffffff"),
                      watermark_text_font=raw.get("watermark_text_font", "Arial"))
    if raw.get("before_path"):
        kwargs.update(before_path=raw["before_path"], ba_layout=raw.get("ba_layout", "side"),
                      ba_labels=tuple(raw.get("ba_labels") or ("", "")),
                      ba_label_size=raw.get("ba_label_size", 28) * overlay_k)

    if raw["header_enabled"]:
        kwargs.update(
            header_text=raw["header_text"],
            header_font=raw["header_font"],
            header_size=raw["header_size"] * overlay_k,
        )

    # Auto-contrast: outline the title/tagline when the picture behind them
    # is busy or close to the text color (only when there's no outline set).
    luma = raw.get("overlay_luma") if raw.get("auto_contrast") else None
    if luma and not stroke_w:
        if raw["header_enabled"]:
            kwargs["header_outline"] = _auto_outline(luma.get("header"), raw["font_color"],
                                                     kwargs["header_size"])
        if raw["footer_enabled"]:
            kwargs["footer_outline"] = _auto_outline(luma.get("footer"), raw["font_color"],
                                                     footer_size)

    return kwargs, size


# A title/tagline is outlined automatically when the image region behind it
# differs from the text by less than this much luminance (0-255)...
_CONTRAST_MIN_DIFF = 100
# ...or is busier (luminance standard deviation) than this.
_CONTRAST_MAX_BUSY = 45


def _overlay_luma(frame: Image.Image) -> dict:
    """Mean and spread of the image's brightness where the title (top-left)
    and the tagline (along the bottom) sit — see _auto_outline."""
    g = frame.convert("L")
    fw, fh = g.size

    def stat(box: tuple) -> list:
        st = ImageStat.Stat(g.crop(box).resize((96, 24)))
        return [round(st.mean[0], 1), round(st.stddev[0], 1)]

    return {"header": stat((0, 0, max(1, int(fw * 0.6)), max(1, int(fh * 0.14)))),
            "footer": stat((0, min(fh - 1, int(fh * 0.86)), fw, fh))}


def _auto_outline(luma: Optional[list], text_color: str, size: float) -> Optional[list]:
    """[width, color] of an outline that keeps overlaid text readable over
    this region, or None when it already stands out."""
    if not luma:
        return None
    mean, spread = luma
    r, g, b = _hex_to_rgb(text_color)
    lt = 0.299 * r + 0.587 * g + 0.114 * b
    if abs(lt - mean) >= _CONTRAST_MIN_DIFF and spread <= _CONTRAST_MAX_BUSY:
        return None
    return [max(1, round(size * 0.08)), "#000000" if lt >= 128 else "#ffffff"]


def _apply_zoom(frame: Image.Image, zoom: float, pan_x: float, pan_y: float,
                resample=Image.LANCZOS) -> Image.Image:
    """Zoom into the picture inside its own frame (same output size): crop a
    1/zoom-sized window, panned by pan_x/pan_y (-1..1, 0 = centered), and
    scale it back up."""
    if zoom <= 1.001:
        return frame
    fw, fh = frame.size
    cw, ch = fw / zoom, fh / zoom
    cx = fw / 2 + max(-1.0, min(1.0, pan_x)) * (fw - cw) / 2
    cy = fh / 2 + max(-1.0, min(1.0, pan_y)) * (fh - ch) / 2
    box = (cx - cw / 2, cy - ch / 2, cx + cw / 2, cy + ch / 2)
    return frame.resize((fw, fh), resample, box=box)


# Before/After: a second, "before" picture beside (or above) the main one,
# cropped to the same size, with a thin gap in the page color between them.
_BA_FOCUS = (0.5, 0.4)   # crop the before picture a little above center (faces)


# An animated before picture plays alongside the main one, frame for frame
# (looping if it's shorter); up to this many of its frames are kept.
_BEFORE_MAX_FRAMES = 300


@functools.lru_cache(maxsize=2)
def _load_before_frames(path: str, mtime: float) -> tuple:
    try:
        with Image.open(path) as img:
            frames = []
            for frm in ImageSequence.Iterator(img):
                frm = frm.convert("RGBA")
                if max(frm.size) > 1600:     # plenty for a half of the output
                    frm.thumbnail((1600, 1600), Image.LANCZOS)
                frames.append(frm)
                if len(frames) >= _BEFORE_MAX_FRAMES:
                    break
            return tuple(frames)
    except Exception:
        log.exception("BEFORE_IMAGE_ERROR  %s", path)
        return ()


def _load_before_image(path: str, mtime: float) -> Optional[Image.Image]:
    frames = _load_before_frames(path, mtime)
    return frames[0] if frames else None


@functools.lru_cache(maxsize=8)
def _fitted_before(path: str, mtime: float, size: tuple) -> Optional[Image.Image]:
    img = _load_before_image(path, mtime)
    if img is None:
        return None
    return ImageOps.fit(img, size, Image.LANCZOS, centering=_BA_FOCUS)


def _before_mtime(path: str) -> Optional[float]:
    try:
        return os.path.getmtime(path) if path else None
    except OSError:
        return None


def _ba_frame_size(fw: int, fh: int, ba_layout: str) -> tuple:
    """Size of the combined before + after picture for an after of fw x fh."""
    gap = max(2, round(min(fw, fh) * 0.012))
    return (fw, 2 * fh + gap) if ba_layout == "stacked" else (2 * fw + gap, fh)


def _ba_combine(before_path: str, mtime: float, after: Image.Image, size: tuple,
                ba_layout: str, gap_color: tuple, resample, frame_index: int = 0) -> tuple:
    """(combined RGBA picture of exactly `size`, [before box, after box]).
    The after keeps its own length along the split (squeezed to half if
    needed); the gap takes up any rounding left over."""
    W, H = size
    aw, ah = after.size
    if ba_layout == "stacked":
        slot = (W, max(1, min(ah, H // 2)))
        gap = H - 2 * slot[1]
        boxes = [(0, 0, W, slot[1]), (0, slot[1] + gap, W, H)]
    else:
        slot = (max(1, min(aw, W // 2)), H)
        gap = W - 2 * slot[0]
        boxes = [(0, 0, slot[0], H), (slot[0] + gap, 0, W, H)]
    if after.size != slot:
        after = after.resize(slot, resample)
    out = Image.new("RGBA", (W, H), gap_color + (255,))
    frames = _load_before_frames(before_path, mtime)
    if len(frames) > 1:   # animated: this frame's picture, fitted fresh
        before = ImageOps.fit(frames[frame_index % len(frames)], slot, Image.LANCZOS,
                              centering=_BA_FOCUS)
    else:
        before = _fitted_before(before_path, mtime, slot)
    if before is not None:
        out.paste(before, boxes[0][:2])
    out.paste(after.convert("RGBA"), boxes[1][:2])
    return out, boxes


# Series: {"name": str, "part": int, "template": str, "title_in_header": bool}
_SERIES_TEMPLATE = "{series} Part {n}"


def _series_title(series: dict) -> str:
    """The numbered title for a series part, e.g. "Pill Problems Part 7".
    {series} and {n} are filled in; a broken template falls back to the
    default one."""
    name, n = series.get("name", "").strip(), int(series.get("part", 1))
    try:
        title = (series.get("template") or _SERIES_TEMPLATE).format(series=name, n=n)
    except (KeyError, IndexError, ValueError):
        title = _SERIES_TEMPLATE.format(series=name, n=n)
    return " ".join(title.split())


_DA_QUEUE_DIR = os.path.join(BASE_DIR, "da_queue")
_POST_TIME_FMT = "%Y-%m-%d %H:%M"


def _da_default_post_time() -> str:
    """Tomorrow at 20:00 — a usual evening posting time."""
    t = time.localtime(time.time() + 86400)
    return time.strftime("%Y-%m-%d 20:00", t)


def _parse_post_time(text: str) -> Optional[float]:
    """'YYYY-MM-DD HH:MM' (local time) -> epoch seconds, or None."""
    try:
        return time.mktime(time.strptime(" ".join(text.split()), _POST_TIME_FMT))
    except (ValueError, OverflowError):
        return None


def _da_queue_due(queue: list, now: float) -> Optional[dict]:
    """The earliest waiting post whose time has come (None if none)."""
    due = [q for q in queue if q.get("status") == "waiting" and q.get("when", 0) <= now]
    return min(due, key=lambda q: q["when"]) if due else None


def _safe_filename(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip(" .")
    return name or "Untitled"


def _find_series_part(name: str, part: int, folders: list,
                      extra_paths: tuple = ()) -> Optional[str]:
    """Path of a saved project that is part `part` of the series `name`,
    looked for in folders (non-recursive) and among extra_paths (recent
    projects). Newest file wins if there are several."""
    want = name.strip().casefold()
    candidates = set(p for p in extra_paths if p.lower().endswith(".ccproj"))
    for folder in folders:
        try:
            candidates.update(os.path.join(folder, f) for f in os.listdir(folder)
                              if f.lower().endswith(".ccproj"))
        except OSError:
            continue
    found = []
    for path in candidates:
        try:
            with open(path, encoding="utf-8") as fh:
                s = json.load(fh).get("series") or {}
            if (str(s.get("name", "")).strip().casefold() == want
                    and int(s.get("part", 0)) == part):
                found.append((os.path.getmtime(path), path))
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return max(found)[1] if found else None


def _apply_censors(frame: Image.Image, censors: list) -> Image.Image:
    """Blur, pixelate or bar out regions of the picture. Each censor is
    {"x", "y", "w", "h"} (fractions of the picture) plus "style" and, for
    bars, "color". Strength scales with the region, so it looks the same at
    any output size."""
    if not censors:
        return frame
    frame = frame.copy()
    fw, fh = frame.size
    for c in censors:
        x0 = max(0, round(float(c.get("x", 0)) * fw))
        y0 = max(0, round(float(c.get("y", 0)) * fh))
        x1 = min(fw, round((float(c.get("x", 0)) + float(c.get("w", 0))) * fw))
        y1 = min(fh, round((float(c.get("y", 0)) + float(c.get("h", 0))) * fh))
        if x1 - x0 < 2 or y1 - y0 < 2:
            continue
        bw, bh = x1 - x0, y1 - y0
        style = c.get("style", "blur")
        if style == "bar":
            frame.paste(_hex_to_rgb(c.get("color") or "#000000") + (255,), (x0, y0, x1, y1))
            continue
        # Work on a margin around the region so blur doesn't pull in black edges.
        m = max(4, min(bw, bh) // 4)
        box = (max(0, x0 - m), max(0, y0 - m), min(fw, x1 + m), min(fh, y1 + m))
        region = frame.crop(box)
        if style == "pixelate":
            block = max(4, round(max(bw, bh) / 10))
            small = region.resize((max(1, region.width // block), max(1, region.height // block)),
                                  Image.BILINEAR)
            region = small.resize(region.size, Image.NEAREST)
        else:
            region = region.filter(ImageFilter.GaussianBlur(max(6.0, min(bw, bh) / 5)))
        inner = region.crop((x0 - box[0], y0 - box[1], x1 - box[0], y1 - box[1]))
        frame.paste(inner, (x0, y0))
    return frame


def _zoom_to_face(face: tuple, target: float = 0.38) -> tuple:
    """(zoom, pan_x, pan_y) that frames a face (x0, y0, x1, y1 fractions of
    the picture) so it fills about `target` of the height, sitting a little
    above center — see _apply_zoom for what pan means."""
    fx0, fy0, fx1, fy1 = face
    zoom = max(1.0, min(4.0, target / max(1e-3, fy1 - fy0)))
    if zoom <= 1.001:
        return 1.0, 0.0, 0.0
    win = 1.0 / zoom
    cx = (fx0 + fx1) / 2
    cy = (fy0 + fy1) / 2 + win * 0.1

    def pan(c: float) -> float:
        return round(max(-1.0, min(1.0, (c - 0.5) / ((1 - win) / 2))), 3)

    return round(zoom, 2), pan(cx), pan(cy)


def _place_off_faces(rect: tuple, faces: list, pad: float = 0.03) -> float:
    """A y (fraction) for a box rect=(x, y, w, h) — all fractions of the
    picture — where it doesn't cover any face: its own y if that's already
    clear, else the clear spot nearest to it. Unchanged if nowhere is clear."""
    x, y, w, h = rect

    def clear(ty: float) -> bool:
        for fx0, fy0, fx1, fy1 in faces:
            if (x < fx1 + pad and x + w > fx0 - pad and ty < fy1 + pad and ty + h > fy0 - pad):
                return False
        return True

    if not faces or clear(y):
        return y
    top = max(0.0, 1.0 - h)
    spots = sorted({round(i / 40 * top, 4) for i in range(41)}, key=lambda t: abs(t - y))
    for ty in spots:
        if clear(ty):
            return ty
    return y


def _text_x(draw: ImageDraw.ImageDraw, line: str, font: ImageFont.FreeTypeFont,
             x: int, w: int, padding: int, stroke_width: int, align: str) -> int:
    """Compute the left edge for a line of text based on alignment."""
    inner_w = w - padding * 2
    if _has_emoji(line):
        line_w = _text_w(draw, line, font) + stroke_width
    else:
        line_w = draw.textbbox((0, 0), line, font=font, stroke_width=stroke_width)[2]
    if align == "left":
        return x + padding
    if align == "right":
        return x + w - padding - line_w
    return x + padding + max(0, (inner_w - line_w) // 2)  # center


def _draw_text_block(draw: ImageDraw.ImageDraw,
                      x: int, y: int, w: int, h: int,
                      text: str, font_family: str, font_size: int,
                      font_color: str, padding: int,
                      stroke_width: int = 0, stroke_color: str = "#000000",
                      bold: bool = False,
                      shadow_draw: Optional[ImageDraw.ImageDraw] = None,
                      shadow_offset: tuple = (2, 3),
                      align: str = "center", markup: bool = False,
                      dialogue_color: str = "") -> None:
    font = _pil_font(font_family, font_size, bold)
    max_px = w - padding * 2 - stroke_width * 2
    if _needs_styling(text, markup, bool(dialogue_color)):
        _draw_styled_block(draw, x, y, w, h, text, font_family, font_size, font_color,
                           padding, stroke_width, stroke_color, bold, shadow_draw,
                           shadow_offset, align, markup, dialogue_color)
        return
    lines = _wrap_lines(text, font, max_px, draw)
    line_h = int(font_size * 1.3)
    block_h = len(lines) * line_h
    ty_start = y + max(padding, (h - block_h) // 2)
    fc = _hex_to_rgb(font_color)
    sc = _hex_to_rgb(stroke_color) if stroke_width > 0 else None
    ox, oy = shadow_offset
    if shadow_draw is not None:
        ty = ty_start
        for line in lines:
            tx = _text_x(draw, line, font, x, w, padding, stroke_width, align)
            _draw_rich(shadow_draw, (tx + ox, ty + oy), line, font,
                       (0, 0, 0, 180), stroke_width, (0, 0, 0, 180), emoji_color=False)
            ty += line_h
    ty = ty_start
    for line in lines:
        tx = _text_x(draw, line, font, x, w, padding, stroke_width, align)
        _draw_rich(draw, (tx, ty), line, font, fc, stroke_width, sc)
        ty += line_h


def _draw_styled_block(draw, x, y, w, h, text, font_family, font_size, font_color, padding,
                       stroke_width, stroke_color, bold, shadow_draw, shadow_offset, align,
                       markup, dialogue_color) -> None:
    """_draw_text_block for text with *italic* / **bold** / "dialogue"."""
    lines = _styled_lines(text, font_family, font_size, bold,
                          w - padding * 2 - stroke_width * 2, markup, bool(dialogue_color))
    line_h = int(font_size * 1.3)
    ty_start = y + max(padding, (h - len(lines) * line_h) // 2)
    fc = _hex_to_rgb(font_color)
    qc = _hex_to_rgb(dialogue_color) if dialogue_color else None
    sc = _hex_to_rgb(stroke_color) if stroke_width > 0 else None
    inner_w = w - padding * 2

    def left(runs: list) -> float:
        lw = _runs_w(runs, font_family, font_size, bold) + stroke_width
        if align == "left":
            return x + padding
        if align == "right":
            return x + w - padding - lw
        return x + padding + max(0, (inner_w - lw) // 2)

    if shadow_draw is not None:
        ox, oy = shadow_offset
        ty = ty_start
        for runs in lines:
            _draw_runs(shadow_draw, (left(runs) + ox, ty + oy), runs, font_family, font_size,
                       bold, (0, 0, 0, 180), None, stroke_width, (0, 0, 0, 180),
                       emoji_color=False)
            ty += line_h
    ty = ty_start
    for runs in lines:
        _draw_runs(draw, (left(runs), ty), runs, font_family, font_size, bold, fc, qc,
                   stroke_width, sc)
        ty += line_h


def _draw_text_overlay(draw: ImageDraw.ImageDraw,
                        pos: tuple, text: str, font: ImageFont.FreeTypeFont,
                        fill: str, stroke_width: int = 0, stroke_color: str = "#000000",
                        shadow_draw: Optional[ImageDraw.ImageDraw] = None,
                        shadow_offset: tuple = (2, 3)) -> None:
    """Draw a single text string at pos, optionally writing shadow to shadow_draw at offset."""
    fc = _hex_to_rgb(fill)
    sc = _hex_to_rgb(stroke_color) if stroke_width > 0 else None
    ox, oy = shadow_offset
    if shadow_draw is not None:
        _draw_rich(shadow_draw, (pos[0] + ox, pos[1] + oy), text, font,
                   (0, 0, 0, 180), stroke_width, (0, 0, 0, 180), emoji_color=False)
    _draw_rich(draw, pos, text, font, fc, stroke_width, sc)


def _chat_measure_message(text: str, font: ImageFont.FreeTypeFont,
                          draw: ImageDraw.ImageDraw, max_bubble_w: int,
                          pad_x: int, pad_y: int, line_h: int) -> tuple:
    """Wrap `text` and return (lines, bubble_w, bubble_h) for one chat
    bubble. Shared by _chat_layout_height (Auto-fit's search) and
    _draw_chat_panel (the actual draw) so the two can never disagree on how
    tall a message's bubble is."""
    lines = _wrap_lines(text, font, max_bubble_w - pad_x * 2, draw)
    text_w = max((_text_w(draw, ln, font) for ln in lines), default=0)
    bubble_w = text_w + pad_x * 2
    bubble_h = len(lines) * line_h + pad_y * 2
    return lines, bubble_w, bubble_h


def _chat_layout_height(messages: list, font_family: str, font_size: int, bold: bool,
                        panel_w: int, padding: int, draw: ImageDraw.ImageDraw) -> int:
    """Total stacked-bubble height for `messages` at `font_size`, inset by
    `padding` on both sides (mirrors how _fit_font_size/_draw_text_block
    treat `padding`). Used by _fit_chat_font_size's binary search."""
    font = _pil_font(font_family, font_size, bold)
    line_h = int(font_size * 1.3)
    pad_x = max(8, int(font_size * _CHAT_BUBBLE_PAD_X_FRAC))
    pad_y = max(5, int(font_size * _CHAT_BUBBLE_PAD_Y_FRAC))
    spacing = max(4, int(font_size * _CHAT_BUBBLE_SPACING_FRAC))
    max_bubble_w = int((panel_w - padding * 2) * _CHAT_BUBBLE_MAX_W_FRAC)
    total_h = 0
    drawn = 0
    for msg in messages:
        txt = (msg.get("text") or "").strip()
        if not txt:
            continue
        _, _, bubble_h = _chat_measure_message(txt, font, draw, max_bubble_w, pad_x, pad_y, line_h)
        if drawn:
            total_h += spacing
        total_h += bubble_h
        drawn += 1
    return total_h


def _fit_chat_font_size(messages: list, font_family: str, max_size: int,
                        panel_w: int, panel_h: int, padding: int,
                        bold: bool = False) -> int:
    """Binary-search for the largest font size where the stacked bubbles fit
    in panel_h — mirrors _fit_font_size's search exactly, but measuring
    bubble-stack height instead of wrapped-paragraph height."""
    if not any((m.get("text") or "").strip() for m in messages):
        return max_size
    tmp_draw = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    lo, hi, best = 6, max_size, 6
    while lo <= hi:
        mid = (lo + hi) // 2
        total_h = _chat_layout_height(messages, font_family, mid, bold, panel_w, padding, tmp_draw)
        if total_h + padding * 2 <= panel_h:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def _draw_chat_panel(draw: ImageDraw.ImageDraw, x: int, y: int, w: int, h: int,
                     messages: list, font_family: str, font_size: int, padding: int,
                     bold: bool, bubble_color: str,
                     shadow_draw: Optional[ImageDraw.ImageDraw] = None,
                     shadow_offset: tuple = (2, 3)) -> None:
    """Draw a stack of chat bubbles into the panel rect (x, y, w, h) — left-
    aligned gray for 'them', right-aligned blue/green for 'me'. Bubbles that
    would overflow past y+h are skipped entirely (graceful truncation
    rather than bleeding into the image)."""
    font = _pil_font(font_family, font_size, bold)
    line_h = int(font_size * 1.3)
    pad_x = max(8, int(font_size * _CHAT_BUBBLE_PAD_X_FRAC))
    pad_y = max(5, int(font_size * _CHAT_BUBBLE_PAD_Y_FRAC))
    spacing = max(4, int(font_size * _CHAT_BUBBLE_SPACING_FRAC))
    radius = max(6, int(font_size * _CHAT_BUBBLE_RADIUS_FRAC))
    inner_x = x + padding
    inner_w = w - padding * 2
    max_bubble_w = int(inner_w * _CHAT_BUBBLE_MAX_W_FRAC)
    me_fill = _hex_to_rgb(_CHAT_ME_BG_GREEN if bubble_color == "green" else _CHAT_ME_BG_BLUE)
    them_fill = _hex_to_rgb(_CHAT_THEM_BG)
    me_fg = _hex_to_rgb(_CHAT_ME_FG)
    them_fg = _hex_to_rgb(_CHAT_THEM_FG)

    ty = y + padding
    bottom_limit = y + h - padding
    for msg in messages:
        txt = (msg.get("text") or "").strip()
        if not txt:
            continue
        is_me = msg.get("sender") == "me"
        lines, bubble_w, bubble_h = _chat_measure_message(
            txt, font, draw, max_bubble_w, pad_x, pad_y, line_h)
        if ty + bubble_h > bottom_limit:
            break
        bx0 = inner_x + inner_w - bubble_w if is_me else inner_x
        bx1 = bx0 + bubble_w
        by0, by1 = ty, ty + bubble_h
        fill = me_fill if is_me else them_fill
        fg = me_fg if is_me else them_fg
        if shadow_draw is not None:
            shadow_draw.rounded_rectangle(
                (bx0 + shadow_offset[0], by0 + shadow_offset[1],
                 bx1 + shadow_offset[0], by1 + shadow_offset[1]), radius=radius, fill=(0, 0, 0, 120))
        draw.rounded_rectangle((bx0, by0, bx1, by1), radius=radius, fill=fill + (255,))
        ly = by0 + pad_y
        for line in lines:
            _draw_rich(draw, (bx0 + pad_x, ly), line, font, fg)
            ly += line_h
        ty += bubble_h + spacing


def _panel_total_size(fw: int, fh: int, cap_width: int, layout: str) -> tuple:
    """Composite dimensions before the minimum-output-size floor/override
    scaling — shared by build_composite and the Output Size Override
    slider's default-position calculation
    (CaptionApp._compute_default_output_pct_async)."""
    if layout == "overlay":
        return fw, fh            # text boxes sit on the picture; no panel
    if layout == "vertical":
        return fw, fh + cap_width
    return fw + cap_width, fh


# ---------------------------------------------------------------------------
# Text boxes ("Text Boxes" format, layout "overlay"): Photoshop-style boxes
# placed on top of the picture instead of a caption panel beside it. x, y
# and w are fractions of the picture (top-left corner and box width), so a
# box keeps its place at any output size; size, padding and outline are
# pixels at the picture's natural size, scaled with it like the caption.
# ---------------------------------------------------------------------------

_TB_DEFAULT = {
    "text": "Your text here", "x": 0.08, "y": 0.72, "w": 0.84,
    "font": "Arial", "size": 28.0, "bold": False, "color": "#ffffff", "align": "center",
    "outline": 2, "outline_color": "#000000",
    "bg": "", "bg_opacity": 0.85, "padding": 8, "radius": 8, "shadow": False,
    # Speech / thought bubbles: the tail points at (tail_x, tail_y), as
    # fractions of the picture like x/y; the bubble has its own border.
    "shape": "box", "tail_x": None, "tail_y": None, "border": 3, "border_color": "#111111",
    "angle": 0.0,       # degrees, counter-clockwise (plain boxes only)
    "color2": "",       # text fades from color (top) to this (bottom)
}
_TB_SHAPES = ("box", "speech", "thought")

# Saved box styles (Text tab → Style): the look of a box without its text,
# place or tail. The text size is kept relative to the picture's height
# ("size_frac") so a style reads the same on a small or a huge picture.
_TB_STYLE_KEYS = ("font", "bold", "color", "color2", "align", "outline", "outline_color",
                  "bg", "bg_opacity", "padding", "radius", "shadow", "shape", "border",
                  "border_color", "angle")


def _tb_style_of(box: dict, pic_h: Optional[int]) -> dict:
    b = _tb(box)
    style = {k: b[k] for k in _TB_STYLE_KEYS}
    style["size"] = float(b["size"])
    if pic_h:
        style["size_frac"] = round(float(b["size"]) / pic_h, 5)
    return style


def _tb_apply_style(box: dict, style: dict, pic_h: Optional[int]) -> dict:
    """Give `box` (in place) the saved look; its text and place are kept."""
    for k in _TB_STYLE_KEYS:
        if k in style:
            box[k] = style[k]
    if pic_h and style.get("size_frac"):
        box["size"] = round(max(4.0, min(400.0, float(style["size_frac"]) * pic_h)), 1)
    elif style.get("size"):
        box["size"] = float(style["size"])
    return box


# Dragging a box: its edges and center snap to these within this many screen
# pixels — the picture's edges, an inset margin, its center lines, and the
# other boxes' edges and centers.
_TB_SNAP_PX = 7
_TB_SNAP_MARGIN = 0.03


def _snap_targets(origin: float, length: float, others: list) -> list:
    """Snap lines along one axis: the picture spans origin..origin+length,
    `others` are the (start, end) spans of the other boxes."""
    m = _TB_SNAP_MARGIN
    lines = [origin, origin + length * m, origin + length / 2, origin + length * (1 - m),
             origin + length]
    for a, b in others:
        lines += [a, (a + b) / 2, b]
    return lines


def _snap_shift(span: tuple, targets: list, threshold: float) -> tuple:
    """(shift, guide lines) that line the span's start, center or end up
    with the nearest target within `threshold`; (0, []) if none is close."""
    a, b = span
    edges = (a, (a + b) / 2, b)
    best = None
    for t in targets:
        for e in edges:
            if abs(t - e) <= threshold and (best is None or abs(t - e) < abs(best)):
                best = t - e
    if best is None:
        return 0.0, []
    moved = [e + best for e in edges]
    guides = sorted({t for t in targets if any(abs(t - e) < 0.5 for e in moved)})
    return best, guides


def _tb(box: dict) -> dict:
    """A text box with every field filled in."""
    return {**_TB_DEFAULT, **box}


def _tb_layout(box: dict, fw: int, fh: int, k: float, markup: bool = False,
               draw: Optional[ImageDraw.ImageDraw] = None) -> dict:
    """Where a text box lands on a fw x fh picture drawn at k output px per
    natural px: x, y, w, h (the box, padding included), size, pad, stroke."""
    b = _tb(box)
    size = max(1.0, float(b["size"]) * k)
    pad = round(float(b["padding"]) * k)
    stroke = max(1, round(float(b["outline"]) * k)) if float(b["outline"] or 0) > 0 else 0
    w = max(round(size) + pad * 2 + stroke * 2, round(float(b["w"]) * fw))
    n = _count_lines(b["text"] or " ", b["font"], size, b["bold"], w - pad * 2 - stroke * 2,
                     draw or ImageDraw.Draw(Image.new("RGBA", (1, 1))), markup)
    h = n * int(size * 1.3) + pad * 2
    return {"x": round(float(b["x"]) * fw), "y": round(float(b["y"]) * fh), "w": w, "h": h,
            "size": size, "pad": pad, "stroke": stroke}


def _tb_tip(box: dict, g: dict, fw: int, fh: int) -> tuple:
    """Where a bubble's tail points, in picture pixels (default: below the
    box, toward its left third)."""
    b = _tb(box)
    if b["tail_x"] is not None and b["tail_y"] is not None:
        return float(b["tail_x"]) * fw, float(b["tail_y"]) * fh
    return g["x"] + g["w"] * 0.3, g["y"] + g["h"] + max(24.0, g["h"] * 1.5)


def _bubble_geometry(shape: str, g: dict) -> dict:
    """The bubble around a text box's area: speech = a rounded "stadium",
    thought = a cloud (an ellipse ringed with bumps)."""
    x, y, w, h = g["x"], g["y"], g["w"], g["h"]
    cx, cy = x + w / 2, y + h / 2
    if shape == "speech":
        ex, ey = h * 0.32, h * 0.12
        return {"cx": cx, "cy": cy, "rect": (x - ex, y - ey, x + w + ex, y + h + ey),
                "reach": 0.0}
    a, bb = w / 2 * 1.12 + h * 0.3, h * 0.82
    r = h * 0.3
    return {"cx": cx, "cy": cy, "a": a, "b": bb, "r": r, "reach": r,
            "rect": (cx - a, cy - bb, cx + a, cy + bb)}


def _bubble_masks(size: tuple, origin: tuple, shape: str, geo: dict, tip: tuple,
                  border: int) -> tuple:
    """(fill mask, border ring mask) of a bubble on a layer of `size` whose
    top-left is at `origin` (picture px). Drawn at 2x for smooth edges."""
    ss = 2
    W, H = size
    m = Image.new("L", (W * ss, H * ss), 0)
    d = ImageDraw.Draw(m)
    ox, oy = origin

    def p(px, py):
        return ((px - ox) * ss, (py - oy) * ss)

    cx, cy = p(geo["cx"], geo["cy"])
    tx, ty = p(*tip)
    x0, y0 = p(*geo["rect"][:2])
    x1, y1 = p(*geo["rect"][2:])
    if shape == "speech":
        d.rounded_rectangle((x0, y0, x1, y1), radius=(y1 - y0) / 2, fill=255)
        dx, dy = tx - cx, ty - cy
        dist = math.hypot(dx, dy) or 1.0
        half = min(x1 - x0, y1 - y0) * 0.2
        nx, ny = -dy / dist * half, dx / dist * half
        d.polygon([(cx + nx, cy + ny), (cx - nx, cy - ny), (tx, ty)], fill=255)
    else:
        a, bb, r = geo["a"] * ss, geo["b"] * ss, geo["r"] * ss
        d.ellipse((cx - a, cy - bb, cx + a, cy + bb), fill=255)
        n = max(8, int(2 * math.pi * math.sqrt((a * a + bb * bb) / 2) / (r * 1.35)))
        for i in range(n):
            t = 2 * math.pi * i / n
            px, py = cx + a * math.cos(t), cy + bb * math.sin(t)
            d.ellipse((px - r, py - r, px + r, py + r), fill=255)
        # The little trail of puffs from the cloud's edge to the thinker.
        h = (y1 - y0) / 1.64
        ex, ey = cx, cy
        for i in range(1, 101):                   # walk out to the cloud's edge
            px, py = cx + (tx - cx) * i / 100, cy + (ty - cy) * i / 100
            if not (0 <= px < m.width and 0 <= py < m.height) or not m.getpixel((int(px), int(py))):
                ex, ey = px, py
                break
        else:
            ex, ey = tx, ty                       # tail point is inside the cloud
        for t, rr in ((0.18, 0.3), (0.52, 0.2), (0.85, 0.12)):
            px, py = ex + (tx - ex) * t, ey + (ty - ey) * t
            rad = h * rr
            d.ellipse((px - rad, py - rad, px + rad, py + rad), fill=255)
    fill = m.resize(size, Image.LANCZOS)
    if border <= 0:
        return fill, None
    grown = m.filter(ImageFilter.BoxBlur(border * ss)).point(lambda v: 255 if v > 0 else 0)
    ring = ImageChops.subtract(grown.resize(size, Image.LANCZOS), fill)
    return fill, ring


def _draw_text_boxes(out: Image.Image, boxes: list, origin: tuple, fw: int, fh: int, k: float,
                     markup: bool = False, dialogue_color: str = "") -> None:
    """Draw text boxes (first = bottom) onto out, over the fw x fh picture
    whose top-left corner is at origin."""
    ox, oy = origin
    for box in boxes:
        b = _tb(box)
        shape = b["shape"] if b["shape"] in _TB_SHAPES else "box"
        bubble = shape != "box"
        if not str(b["text"]).strip() and not b["bg"] and not bubble:
            continue
        g = _tb_layout(b, fw, fh, k, markup)
        margin = g["stroke"] + round(8 * k) + 4    # room for the outline and shadow
        border = (max(1, round(float(b["border"]) * k))
                  if bubble and float(b["border"] or 0) > 0 else 0)
        if bubble:
            geo = _bubble_geometry(shape, g)
            tip = _tb_tip(b, g, fw, fh)
            rx0, ry0, rx1, ry1 = geo["rect"]
            reach = geo["reach"] + border + margin
            lx0 = int(min(rx0 - reach, tip[0] - margin))
            ly0 = int(min(ry0 - reach, tip[1] - margin))
            lx1 = int(math.ceil(max(rx1 + reach, tip[0] + margin)))
            ly1 = int(math.ceil(max(ry1 + reach, tip[1] + margin)))
        else:
            lx0, ly0 = g["x"] - margin, g["y"] - margin
            lx1, ly1 = g["x"] + g["w"] + margin, g["y"] + g["h"] + margin
        size = (max(1, lx1 - lx0), max(1, ly1 - ly0))
        tx, ty = g["x"] - lx0, g["y"] - ly0          # the text area, in the layer
        layer = Image.new("RGBA", size, (0, 0, 0, 0))
        alpha = max(0.0, min(1.0, float(b["bg_opacity"])))
        if bubble:
            fill, ring = _bubble_masks(size, (lx0, ly0), shape, geo, tip, border)
            if b["shadow"]:
                sh = ImageChops.lighter(fill, ring) if ring is not None else fill
                sh_layer = Image.new("RGBA", size, (0, 0, 0, 0))
                sh_layer.putalpha(sh.point(lambda v: v * 0.35))
                sh_layer = sh_layer.filter(ImageFilter.GaussianBlur(3 * k))
                layer.alpha_composite(sh_layer, (min(size[0] - 1, max(1, round(3 * k))),
                                                 min(size[1] - 1, max(1, round(4 * k)))))
            body = Image.new("RGBA", size, _hex_to_rgb(b["bg"] or "#ffffff") + (0,))
            body.putalpha(fill.point(lambda v: round(v * alpha)))
            layer.alpha_composite(body)
            if ring is not None:
                edge = Image.new("RGBA", size, _hex_to_rgb(b["border_color"]) + (0,))
                edge.putalpha(ring)
                layer.alpha_composite(edge)
        elif b["bg"]:
            ImageDraw.Draw(layer).rounded_rectangle(
                (tx, ty, tx + g["w"] - 1, ty + g["h"] - 1),
                radius=round(float(b["radius"]) * k),
                fill=_hex_to_rgb(b["bg"]) + (round(255 * alpha),))
        shadow_draw = None
        if b["shadow"] and not bubble:
            shadow = Image.new("RGBA", size, (0, 0, 0, 0))
            shadow_draw = ImageDraw.Draw(shadow)
        text_layer = Image.new("RGBA", size, (0, 0, 0, 0))
        text_args = (str(b["text"]), b["font"], g["size"])
        text_kw = dict(shadow_offset=(max(1, round(2 * k)), max(1, round(3 * k))),
                       align=b["align"], markup=markup, dialogue_color=dialogue_color)
        _draw_text_block(ImageDraw.Draw(text_layer), tx, ty, g["w"], g["h"], *text_args,
                         b["color"], g["pad"], g["stroke"], b["outline_color"], b["bold"],
                         shadow_draw, **text_kw)
        if b["color2"]:
            # Gradient text: tint just the letters (not their outline) from
            # color at the top of the box to color2 at the bottom.
            mask_layer = Image.new("RGBA", size, (0, 0, 0, 0))
            _draw_text_block(ImageDraw.Draw(mask_layer), tx, ty, g["w"], g["h"], *text_args,
                             "#ffffff", g["pad"], g["stroke"], "#000000", b["bold"], None,
                             **dict(text_kw, dialogue_color=""))
            letters = ImageChops.multiply(mask_layer.getchannel("R"), mask_layer.getchannel("A"))
            c1, c2 = np.array(_hex_to_rgb(b["color"]), float), np.array(_hex_to_rgb(b["color2"]), float)
            t = np.clip((np.arange(size[1]) - ty) / max(1, g["h"]), 0, 1)[:, None]
            ramp = (c1 + (c2 - c1) * t).astype(np.uint8)[:, None, :].repeat(size[0], axis=1)
            grad = Image.fromarray(ramp, "RGB").convert("RGBA")
            grad.putalpha(letters)
            text_layer.alpha_composite(grad)
        if shadow_draw is not None:
            layer.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(3 * k)))
        layer.alpha_composite(text_layer)
        angle = float(b["angle"] or 0)
        if not bubble and abs(angle) > 0.05:
            w0, h0 = layer.size
            layer = layer.rotate(angle, resample=Image.BICUBIC, expand=True)
            lx0 -= (layer.width - w0) // 2
            ly0 -= (layer.height - h0) // 2
        # Composite just the box's own area (clipped to the picture), rather
        # than a full-size layer per box — this runs on every drag step.
        lx, ly = ox + lx0, oy + ly0
        sx, sy = max(0, -lx), max(0, -ly)
        if sx < layer.width and sy < layer.height and lx < out.width and ly < out.height:
            out.alpha_composite(layer, (max(0, lx), max(0, ly)), (sx, sy))


def _picture_rect(fw: int, fh: int, cap_width: int, layout: str, side: str,
                  output_override: bool = False, output_size_pct: float = 0.0) -> tuple:
    """Where the picture sits in the exported image: (x0, y0, x1, y1) px —
    the same geometry build_composite lays out."""
    if layout == "overlay":
        cap_width = 0
    total_w, total_h = _panel_total_size(fw, fh, cap_width, layout)
    scale, new_w, new_h = _output_scale(total_w, total_h, output_override, output_size_pct)
    if (new_w, new_h) == (total_w, total_h):
        new_w, new_h, s_cap = total_w, total_h, cap_width
    else:
        s_cap = max(1, round(cap_width * scale)) if cap_width else 0
    if layout == "vertical":
        return 0, 0, new_w, new_h - s_cap
    if layout != "overlay" and side == "left":
        return s_cap, 0, new_w, new_h
    return 0, 0, new_w - s_cap, new_h


def _output_scale_bounds(total_w: int, total_h: int) -> tuple:
    """(floor_scale, default_scale, ceiling_scale) for a composite of size
    total_w x total_h:
    - floor_scale: the scale that makes the composite exactly touch the
      1280x720 floor (upscaling a smaller source, or downscaling a larger
      one) — the Output Size Override slider's 0% end.
    - default_scale: today's normal (non-overridden) output scale — natural
      size, or upscaled to the floor if natural is smaller.
    - ceiling_scale: the slider's 100% end, double default_scale, giving
      headroom to upscale beyond the normal default when wanted.
    """
    floor_scale = max(_MIN_OUTPUT_W / total_w, _MIN_OUTPUT_H / total_h)
    default_scale = max(1.0, floor_scale)
    ceiling_scale = default_scale * 2.0
    return floor_scale, default_scale, ceiling_scale


# Per-caption overlay cache for build_composite — a few entries is plenty,
# since only the current caption/frame size is ever hot. Each entry is one
# full-size RGBA canvas.
_OVERLAY_CACHE: "collections.OrderedDict" = collections.OrderedDict()
_OVERLAY_CACHE_LOCK = threading.Lock()
_OVERLAY_CACHE_SIZE = 4


def _output_scale(total_w: int, total_h: int, output_override: bool,
                  output_size_pct: float) -> tuple:
    """(scale, new_w, new_h) build_composite renders a total_w x total_h
    composite at. Without an override, that's default_scale; with the
    Output Size Override active, output_size_pct (0-100) slides between the
    1280x720-touching floor (0%) and double the default (100%). See
    _output_scale_bounds for the three reference scales."""
    floor_scale, default_scale, ceiling_scale = _output_scale_bounds(total_w, total_h)
    if output_override:
        pct = max(0.0, min(100.0, output_size_pct)) / 100.0
        scale = floor_scale + (ceiling_scale - floor_scale) * pct
    else:
        scale = default_scale
    new_w = max(_MIN_OUTPUT_W, round(total_w * scale))
    new_h = max(_MIN_OUTPUT_H, round(total_h * scale))
    return scale, new_w, new_h


# Caption panel patterns: display name -> format "panel_style" value. Each
# is drawn in the Page BG color and the format's "panel_color2".
_PANEL_STYLES = {"None": "", "Gradient": "gradient", "Spiral": "spiral", "Hearts": "hearts",
                 "Stars": "stars", "Vignette": "vignette"}


def _heart(draw: ImageDraw.ImageDraw, cx: float, cy: float, s: float, fill) -> None:
    r = s * 0.27
    draw.ellipse((cx - 2 * r, cy - r * 1.6, cx, cy + r * 0.4), fill=fill)
    draw.ellipse((cx, cy - r * 1.6, cx + 2 * r, cy + r * 0.4), fill=fill)
    draw.polygon([(cx - 1.95 * r, cy - r * 0.35), (cx + 1.95 * r, cy - r * 0.35),
                  (cx, cy + r * 2.1)], fill=fill)


def _star(draw: ImageDraw.ImageDraw, cx: float, cy: float, s: float, fill) -> None:
    """A four-point sparkle."""
    a, b = s / 2, s / 9
    draw.polygon([(cx, cy - a), (cx + b, cy - b), (cx + a, cy), (cx + b, cy + b),
                  (cx, cy + a), (cx - b, cy + b), (cx - a, cy), (cx - b, cy - b)], fill=fill)


@functools.lru_cache(maxsize=16)
def _panel_background(w: int, h: int, page_bg: str, panel_style: str = "") -> Image.Image:
    """The caption panel's background: page_bg, or a pattern from
    panel_style ("gradient:#hex", "spiral:#hex", ...). Patterns stay soft
    so the caption reads over them. Cached — the same panel is drawn for
    every frame and every preview."""
    c1 = _hex_to_rgb(page_bg)
    style, _, color2 = (panel_style or "").partition(":")
    if not style or w <= 0 or h <= 0:
        return Image.new("RGBA", (max(1, w), max(1, h)), c1 + (255,))
    try:
        c2 = _hex_to_rgb(color2 or "#ffffff")
    except (ValueError, TypeError):
        c2 = (255, 255, 255)
    a1, a2 = np.array(c1, np.float32), np.array(c2, np.float32)
    if style in ("gradient", "spiral", "vignette"):
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        if style == "gradient":
            t = yy / max(1, h - 1)
        elif style == "spiral":
            dx, dy = xx - w / 2, yy - h / 2
            r = np.sqrt(dx * dx + dy * dy) / max(w, h)
            ang = np.arctan2(dy, dx)
            # Soft-edged stripes winding out from the middle.
            t = (np.sin(ang * 2 + r * 38) * 0.5 + 0.5) * 0.55
        else:
            dx, dy = (xx - w / 2) / (w / 2), (yy - h / 2) / (h / 2)
            t = np.clip((np.sqrt(dx * dx + dy * dy) - 0.45) / 0.9, 0, 1) ** 1.4
        rgb = a1 + (a2 - a1) * t[..., None]
        img = Image.fromarray(rgb.clip(0, 255).astype(np.uint8), "RGB")
        return img.convert("RGBA")
    img = Image.new("RGBA", (w, h), c1 + (255,))
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    rng = random.Random(f"{w}x{h}{style}")
    unit = max(10.0, min(w, h) / 7)
    cols, rows = int(w / unit) + 2, int(h / unit) + 2
    for gy in range(rows):
        for gx in range(cols):
            cx = (gx + (0.5 if gy % 2 else 0) + rng.uniform(-0.25, 0.25)) * unit
            cy = (gy + rng.uniform(-0.25, 0.25)) * unit
            s = unit * rng.uniform(0.35, 0.65)
            alpha = int(255 * rng.uniform(0.22, 0.45))
            (_heart if style == "hearts" else _star)(d, cx, cy, s, c2 + (alpha,))
    img.alpha_composite(layer)
    return img


def build_composite(
    frame: Image.Image,
    text: str,
    cap_width: int,
    page_bg: str,
    font_family: str,
    font_size: int,
    font_color: str,
    padding: int,
    stroke_width: int = 0,
    stroke_color: str = "#000000",
    bold: bool = False,
    shadow: bool = False,
    align: str = "center",
    fmt: str = "Standard",
    layout: str = "horizontal",
    caption_side: str = "right",
    header_text: str = "",
    header_font: str = "Arial Bold",
    header_size: int = 28,
    footer_enabled: bool = False,
    footer_text: str = "Fast Acting, Gender Swapping Pill",
    footer_font: str = "Arial",
    footer_size: int = 16,
    watermark_path: str = "",
    watermark_height: int = 60,
    output_override: bool = False,
    output_size_pct: float = 0.0,
    chat_messages: Optional[list] = None,
    bubble_color: str = "blue",
    upscale_filter: str = "lanczos",
    inline_markup: bool = False,
    dialogue_color: str = "",
    zoom: float = 1.0,
    pan_x: float = 0.0,
    pan_y: float = 0.0,
    watermark_pos: str = "bl",
    watermark_opacity: float = 1.0,
    header_outline: Optional[list] = None,
    footer_outline: Optional[list] = None,
    before_path: str = "",
    ba_layout: str = "side",
    ba_labels: tuple = ("Before", "After"),
    ba_label_size: float = 28,
    _ba_size: Optional[tuple] = None,
    text_boxes: Optional[list] = None,
    censors: Optional[list] = None,
    watermark_text: str = "",
    watermark_text_color: str = "#ffffff",
    watermark_text_font: str = "Arial",
    frame_index: int = 0,
    _px_scale: float = 1.0,
    panel_style: str = "",
) -> Image.Image:
    if layout == "overlay":
        cap_width = 0
    frame = frame.convert("RGBA")
    if zoom > 1.001:
        frame = _apply_zoom(frame, zoom, pan_x, pan_y,
                            Image.NEAREST if upscale_filter == "nearest" else Image.LANCZOS)
    # Before/After: put the before picture beside/above this one first, so
    # the panel, title, tagline and watermark all lay out around the pair.
    after = frame
    ba_boxes = None
    before_mtime = _before_mtime(before_path)
    if before_mtime is not None and _load_before_image(before_path, before_mtime) is not None:
        frame, ba_boxes = _ba_combine(
            before_path, before_mtime, frame, _ba_size or _ba_frame_size(*frame.size, ba_layout),
            ba_layout, _hex_to_rgb(page_bg),
            Image.NEAREST if upscale_filter == "nearest" else Image.LANCZOS, frame_index)
    fw, fh = frame.size
    total_w, total_h = _panel_total_size(fw, fh, cap_width, layout)

    # Enforce a minimum final output size — upscale (never downscale by
    # default) preserving aspect ratio, so small sources don't distort when
    # stretched to fit both axes. See _output_scale.
    scale, new_w, new_h = _output_scale(total_w, total_h, output_override, output_size_pct)
    if (new_w, new_h) != (total_w, total_h):
        # Resize only the source frame, then lay the panel out again at the
        # target size with every pixel measurement scaled to match — text is
        # rasterized at full output resolution instead of being drawn small
        # and blown up (which left captions on small GIFs soft and blurry).
        # The scaled canvas already meets the floor, so the recursive call
        # lands at default_scale == 1 and doesn't resize again.
        def _s(v: float) -> int:
            return max(1, round(v * scale))
        s_cap = _s(cap_width) if cap_width else 0
        if layout == "vertical":
            s_frame = (new_w, max(1, new_h - s_cap))
        else:
            s_frame = (max(1, new_w - s_cap), new_h)
        resample = (Image.NEAREST if upscale_filter == "nearest" and scale > 1
                    else Image.LANCZOS)
        ba_kw: dict = {}
        if ba_boxes:
            # Rebuild the pair at output size (the before picture is cropped
            # from its full-resolution file, not blown up from the small one).
            aw, ah = after.size
            if ba_layout == "stacked":
                a_size = (s_frame[0], max(1, round(ah * scale)))
            else:
                a_size = (max(1, round(aw * scale)), s_frame[1])
            ba_kw = dict(before_path=before_path, ba_layout=ba_layout, ba_labels=ba_labels,
                         ba_label_size=_s(ba_label_size), _ba_size=s_frame)
            src, s_frame = after, a_size
        else:
            src = frame
        return build_composite(
            src.resize(s_frame, resample),
            text, s_cap, page_bg, font_family, font_size * scale,
            font_color, round(padding * scale),
            stroke_width=round(stroke_width * scale), stroke_color=stroke_color,
            bold=bold, shadow=shadow, align=align, fmt=fmt, layout=layout,
            caption_side=caption_side, header_text=header_text,
            header_font=header_font, header_size=_s(header_size),
            footer_enabled=footer_enabled, footer_text=footer_text,
            footer_font=footer_font, footer_size=_s(footer_size),
            watermark_path=watermark_path, watermark_height=_s(watermark_height),
            chat_messages=chat_messages, bubble_color=bubble_color,
            inline_markup=inline_markup, dialogue_color=dialogue_color,
            watermark_pos=watermark_pos, watermark_opacity=watermark_opacity,
            header_outline=header_outline and [_s(header_outline[0]), header_outline[1]],
            footer_outline=footer_outline and [_s(footer_outline[0]), footer_outline[1]],
            _px_scale=_px_scale * scale,
            text_boxes=text_boxes,
            censors=censors,
            upscale_filter=upscale_filter,
            watermark_text=watermark_text, watermark_text_color=watermark_text_color,
            watermark_text_font=watermark_text_font, frame_index=frame_index,
            panel_style=panel_style,
            **ba_kw,
        )

    # Censor boxes go on the picture at its final size (after any resize
    # above), so blur/pixel size looks the same whatever the output size.
    if censors:
        frame = _apply_censors(frame, censors)

    # Fixed pixel margins/offsets below were tuned at natural size; scale
    # them along with everything else when rendering at output resolution.
    def _px(v: float) -> int:
        return max(1, round(v * _px_scale))
    margin = _px(8)
    shadow_offset = (_px(2), _px(3))

    # Panel geometry — cap_width acts as height in vertical layout.
    # Horizontal layouts can put the caption panel on either side of the
    # image; image_x tracks where the image itself starts so the
    # watermark/footer/header overlays below (all anchored to the image,
    # not the canvas) shift along with it.
    image_x = 0
    if layout == "vertical":
        panel_x, panel_y, panel_w, panel_h = 0, fh, fw, cap_width
    elif caption_side == "left":
        panel_x, panel_y, panel_w, panel_h = 0, 0, cap_width, fh
        image_x = cap_width
    else:
        panel_x, panel_y, panel_w, panel_h = fw, 0, cap_width, fh

    def _render_overlay() -> Image.Image:
        out = Image.new("RGBA", (total_w, total_h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(out)
        has_panel = layout != "overlay" and panel_w > 0 and panel_h > 0

        if has_panel:
            out.paste(_panel_background(panel_w, panel_h, page_bg, panel_style),
                      (panel_x, panel_y))

        # When shadow is on, accumulate all text into two layers then composite once.
        # This cuts GaussianBlur calls from N-per-text-element down to one per frame.
        if shadow:
            txt_img = Image.new("RGBA", (total_w, total_h), (0, 0, 0, 0))
            txt_draw = ImageDraw.Draw(txt_img)
            shd_img = Image.new("RGBA", (total_w, total_h), (0, 0, 0, 0))
            shd_draw_ctx: Optional[ImageDraw.ImageDraw] = ImageDraw.Draw(shd_img)
        else:
            txt_img = None
            txt_draw = draw
            shd_draw_ctx = None

        if not has_panel:
            pass
        elif chat_messages is not None:
            _draw_chat_panel(txt_draw, panel_x, panel_y, panel_w, panel_h,
                             chat_messages, font_family, font_size, padding,
                             bold, bubble_color, shd_draw_ctx,
                             shadow_offset=shadow_offset)
        else:
            _draw_text_block(txt_draw, panel_x, panel_y, panel_w, panel_h,
                             text, font_family, font_size, font_color, padding,
                             stroke_width, stroke_color, bold, shd_draw_ctx,
                             shadow_offset=shadow_offset, align=align,
                             markup=inline_markup, dialogue_color=dialogue_color)

        # Watermark — in a corner of the image (bottom-left by default). The
        # footer runs beside it along the bottom, and the title beside it
        # along the top, rather than on top of it.
        wm_right = image_x + margin        # where the footer starts
        footer_end = image_x + fw - margin  # ...and ends
        header_x = image_x + margin
        parts = []
        if watermark_path and os.path.exists(watermark_path):
            try:
                img_wm = Image.open(watermark_path).convert("RGBA")
                wm_scale = watermark_height / img_wm.height
                parts.append(img_wm.resize((max(1, int(img_wm.width * wm_scale)),
                                            watermark_height), Image.LANCZOS))
            except Exception:
                pass
        if watermark_text.strip():
            # A text watermark ("@yourname"): about 3/10 of the watermark
            # height, outlined in whichever of black/white contrasts.
            t_font = _pil_font(watermark_text_font, max(6, round(watermark_height * 0.3)), True)
            t_sw = max(1, round(watermark_height * 0.025))
            tr, tg, tb = _hex_to_rgb(watermark_text_color)
            t_sc = "#000000" if 0.299 * tr + 0.587 * tg + 0.114 * tb >= 128 else "#ffffff"
            probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
            l, t, r_, b_ = probe.textbbox((0, 0), watermark_text.strip(), font=t_font,
                                          stroke_width=t_sw)
            t_img = Image.new("RGBA", (max(1, r_ - l), watermark_height), (0, 0, 0, 0))
            _draw_rich(ImageDraw.Draw(t_img), (-l, (watermark_height - (b_ - t)) / 2 - t),
                       watermark_text.strip(), t_font, _hex_to_rgb(watermark_text_color),
                       t_sw, _hex_to_rgb(t_sc))
            parts.append(t_img)
        if parts:
            try:
                gap = _px(6)
                wm = Image.new("RGBA", (sum(p.width for p in parts) + gap * (len(parts) - 1),
                                        watermark_height), (0, 0, 0, 0))
                px_ = 0
                for p in parts:
                    wm.alpha_composite(p, (px_, 0))
                    px_ += p.width + gap
                if watermark_opacity < 0.999:
                    k = max(0.0, watermark_opacity)
                    wm.putalpha(wm.getchannel("A").point(lambda v: round(v * k)))
                on_right = watermark_pos in ("br", "tr")
                on_top = watermark_pos in ("tl", "tr")
                wx = image_x + fw - margin - wm.width if on_right else image_x + margin
                wy = margin if on_top else fh - watermark_height - margin
                if wy >= 0 and wx >= image_x:
                    out.alpha_composite(wm, (wx, wy))
                    if watermark_pos == "bl":
                        wm_right = wx + wm.width + _px(6)
                    elif watermark_pos == "br":
                        footer_end = wx - _px(6)
                    elif watermark_pos == "tl":
                        header_x = wx + wm.width + _px(6)
            except Exception:
                pass

        # Footer text — overlaid along the bottom of the image, beside the watermark
        if footer_enabled and footer_text.strip():
            fnt = _pil_font(footer_font, footer_size)
            f_sw, f_sc = ((footer_outline[0], footer_outline[1]) if footer_outline
                          else (stroke_width, stroke_color))
            avail_w = footer_end - wm_right
            if avail_w > _px(20):
                # Too wide for one line: shrink (to 60% at most) before wrapping.
                widest = max(_text_w(txt_draw, ln, fnt)
                             for ln in footer_text.strip().splitlines() or [""])
                if widest > avail_w:
                    fnt = _pil_font(footer_font, max(1, int(footer_size *
                                                             max(0.6, avail_w / widest))))
                lines = _wrap_lines(footer_text.strip(), fnt, avail_w, txt_draw)
                line_h = txt_draw.textbbox((0, 0), "Ag", font=fnt)[3] + _px(2)
                block_h = len(lines) * line_h
                fx = wm_right
                fy = fh - block_h - margin
                if fy >= 0:
                    ty = fy
                    for line in lines:
                        _draw_text_overlay(txt_draw, (fx, ty), line, fnt, font_color,
                                           f_sw, f_sc, shd_draw_ctx, shadow_offset)
                        ty += line_h

        # Title text overlaid at top-left corner of image
        if header_text.strip():
            fnt = _pil_font(header_font, header_size)
            # A title wider than the picture shrinks to fit instead of
            # running off its edge.
            avail_h = image_x + fw - margin - header_x
            title_w = max(_text_w(txt_draw, ln, fnt) for ln in header_text.strip().splitlines())
            if avail_h > 0 and title_w > avail_h:
                fnt = _pil_font(header_font, max(1, int(header_size * avail_h / title_w)))
            h_sw, h_sc = ((header_outline[0], header_outline[1]) if header_outline
                          else (stroke_width, stroke_color))
            _draw_text_overlay(txt_draw, (header_x, margin), header_text.strip(), fnt,
                               font_color, h_sw, h_sc, shd_draw_ctx, shadow_offset)

        # Before/After labels — centered along the top of each picture,
        # below the title when there is one.
        if ba_boxes and ba_label_size > 0 and any(str(t).strip() for t in ba_labels):
            fnt = _pil_font(header_font, ba_label_size)
            top = margin
            if header_text.strip():
                top += txt_draw.textbbox((0, 0), header_text.strip(),
                                         font=_pil_font(header_font, header_size))[3] + _px(4)
            if stroke_width:
                l_sw, l_sc = stroke_width, stroke_color
            else:
                r, g, b = _hex_to_rgb(font_color)
                l_sw = max(1, round(ba_label_size * 0.08))
                l_sc = "#000000" if 0.299 * r + 0.587 * g + 0.114 * b >= 128 else "#ffffff"
            for (x0, y0, x1, _y1), label in zip(ba_boxes, ba_labels):
                label = str(label).strip()
                if label:
                    lx = image_x + x0 + (x1 - x0 - _text_w(txt_draw, label, fnt)) / 2
                    _draw_text_overlay(txt_draw, (round(lx), y0 + top), label, fnt,
                                       font_color, l_sw, l_sc, shd_draw_ctx, shadow_offset)

        # Composite shadow (single blur) then actual text on top
        if shadow and txt_img is not None and shd_img is not None:
            out.alpha_composite(shd_img.filter(ImageFilter.GaussianBlur(3 * _px_scale)))
            out.alpha_composite(txt_img)

        # Text boxes go on top of everything.
        if layout == "overlay" and text_boxes:
            _draw_text_boxes(out, text_boxes, (image_x, 0), fw, fh, _px_scale,
                             inline_markup, dialogue_color)

        return out

    # Everything except the frame itself — panel, caption, shadow,
    # watermark, header/footer — is identical for every frame of an
    # animation, so it's rendered once onto a transparent overlay and
    # reused. Redrawing and re-blurring it per frame made a full GIF
    # rebuild/export take ~0.25s a frame, and that background rebuild
    # starved the live preview of CPU.
    try:
        wm_mtime = os.path.getmtime(watermark_path) if watermark_path else None
    except OSError:
        wm_mtime = None
    key = (fw, fh, text, cap_width, page_bg, font_family, font_size, font_color,
           padding, stroke_width, stroke_color, bold, shadow, align, layout,
           caption_side, header_text, header_font, header_size, footer_enabled,
           footer_text, footer_font, footer_size, watermark_path, wm_mtime,
           watermark_height, json.dumps(chat_messages), bubble_color, _px_scale,
           inline_markup, dialogue_color, watermark_pos, watermark_opacity,
           json.dumps(header_outline), json.dumps(footer_outline),
           json.dumps(ba_boxes), json.dumps(list(ba_labels)), ba_label_size,
           json.dumps(text_boxes, sort_keys=True) if layout == "overlay" else None,
           watermark_text, watermark_text_color, watermark_text_font, panel_style)
    with _OVERLAY_CACHE_LOCK:
        overlay = _OVERLAY_CACHE.get(key)
        if overlay is not None:
            _OVERLAY_CACHE.move_to_end(key)

    if overlay is None:
        overlay = _render_overlay()
        with _OVERLAY_CACHE_LOCK:
            _OVERLAY_CACHE[key] = overlay
            while len(_OVERLAY_CACHE) > _OVERLAY_CACHE_SIZE:
                _OVERLAY_CACHE.popitem(last=False)

    out = Image.new("RGBA", (total_w, total_h), (0, 0, 0, 255))
    out.paste(frame, (image_x, 0), frame)
    out.alpha_composite(overlay)
    return out


def _resolve_gif_colors(raw: dict) -> Optional[int]:
    """None (no quantization) unless GIF compression is enabled and the
    color count is below 256 — 256 is a documented no-op since GIF already
    tops out at 256 colors/frame. Centralizes the "is this actually a
    no-op" check so the live estimate, the deferred-sample estimate, and
    the real export worker all derive an identical value from the same two
    raw fields."""
    if not raw.get("gif_compress"):
        return None
    colors = raw.get("gif_colors", 256)
    return colors if colors < 256 else None


# ---------------------------------------------------------------------------
# GIF/MP4 export worker
#
# Exporting runs in a separate `python caption_creator.py --export-worker
# <job.json>` process with its own detached console window (see
# CaptionApp._run_export_in_console), rather than on the GUI's Tk thread —
# a large export used to block the main loop long enough for Windows to mark
# the app "Not Responding". The worker always re-reads frames from the
# original source file on disk (never from the GUI's in-memory frame list,
# which isn't shared across processes) and exits — closing its console —
# as soon as the export finishes or fails.
# ---------------------------------------------------------------------------

def _iter_frames_from_path(path: str, kind: str):
    """Yield PIL RGBA frames decoded straight from a GIF/MP4 file on disk."""
    if kind == "mp4":
        reader = imageio.get_reader(path, "ffmpeg")
        try:
            for frame in reader:
                yield Image.fromarray(frame).convert("RGBA")
        finally:
            reader.close()
    else:
        # Closed even when the caller stops early (generator close), so the
        # source file isn't left locked.
        with Image.open(path) as img:
            for frm in ImageSequence.Iterator(img):
                yield frm.copy().convert("RGBA")


# Frames sampled across the animation to pick the shared GIF palette and to
# find which pixels never change (the caption panel, mostly).
_GIF_PALETTE_SAMPLES = 12
# Median cut over all 12 full-size samples (22M pixels for a 2560x720
# caption GIF) took over a second per export and per size estimate; an even
# subsample of this many pixels picks practically the same palette.
_GIF_PALETTE_PIXELS = 3_000_000

# Fastest frame rate a GIF plays at reliably (20ms delays).
_GIF_MAX_FPS = 50


def _gif_sample_indices(total: int) -> list:
    n = max(1, min(_GIF_PALETTE_SAMPLES, total))
    return sorted({round(i * (total - 1) / max(1, n - 1)) for i in range(n)})


def _gif_frame_delays(frame_ms: float):
    """Yield per-frame GIF delays (ms) for a constant frame interval.

    GIF stores delays in whole centiseconds, so a 30fps frame (33.3ms)
    written as-is truncates to 30ms and the whole animation runs ~10% fast.
    Rounding the running total instead (30, 30, 40, 30, ...) keeps the
    overall duration exact. Delays never go below 20ms: browsers treat
    0-10ms delays as 100ms, which would make a fast clip crawl instead.
    """
    elapsed_target = 0.0
    written = 0
    while True:
        elapsed_target += frame_ms
        delay = max(20, int(round((elapsed_target - written) / 10.0)) * 10)
        written += delay
        yield delay


def _retime_delays(durations: list, speed: float) -> list:
    """Per-frame delays (ms) played `speed` times faster, in the 10ms steps
    GIF stores, rounding the running total so the overall length stays
    exact. Delays of 0-10ms are left alone (browsers treat them as 100ms
    either way), and nothing goes below 20ms."""
    if speed == 1:
        return list(durations)
    out, target, written = [], 0.0, 0
    for d in durations:
        if d <= 10:
            out.append(d)
            continue
        target += d / speed
        delay = max(20, int(round((target - written) / 10.0)) * 10)
        written += delay
        out.append(delay)
    return out


def _frame_delay(frame: Image.Image) -> int:
    """A frame's delay in ms. The frame is loaded first: animated WebP
    only fills in its timing once a frame is decoded."""
    frame.load()
    delay = frame.info.get("duration")
    return 100 if delay is None else delay


def _file_delays(path: str) -> list:
    with Image.open(path) as img:
        return [_frame_delay(frm) for frm in ImageSequence.Iterator(img)]


def _merge_delays(durations: list, step: int) -> list:
    """Delays for keeping every `step`th frame: each kept frame is shown for
    the time of the frames dropped after it, so the length stays the same."""
    if step <= 1:
        return list(durations)
    return [sum(durations[i:i + step]) for i in range(0, len(durations), step)]


# "Keep" choices for an animation: every frame, or every 2nd/3rd/4th (a
# smaller GIF that plays choppier but just as long).
_FRAME_STEPS = {"All frames": 1, "Every 2nd": 2, "Every 3rd": 3, "Every 4th": 4}


def _write_gif(path: str, frames, samples: list, durations,
               gif_colors: Optional[int] = None, dither: bool = True) -> None:
    """Encode composited RGB(A) `frames` (any iterable) as a looping GIF.

    Composites are upscaled to the output floor, and the old encode gave
    every frame its own palette, so even the static caption panel was
    re-encoded every frame. Exports came out 10x+ the size of the source,
    too heavy for viewers to decode at the source's frame rate, so
    playback crawled. Instead:
    - one palette, built from `samples`, is shared by every frame;
    - pixels identical across all samples (the caption panel) are quantized
      without dithering, so they map to the same index every frame, while
      the moving image area keeps Floyd-Steinberg dithering — unless
      `dither` is False (GIF sources, which carry their own dither already;
      re-dithering them just adds noise and bloats the file);
    - pixels unchanged since the previous frame are set to a reserved
      transparent index, and Pillow crops each frame to its changed area.
    The transparency fill is done here in numpy rather than via Pillow's
    optimize=True, whose palette-image path round-trips every frame through
    a Python list (~0.1s a frame at 1280x720).

    `durations` is either the source's per-frame delays (a list, ms) or a
    single frame interval in ms (float) for fps-timed sources, which is
    spread across frames by _gif_frame_delays.
    """
    colors = min(255, gif_colors or 255)
    rgb_samples = [f.convert("RGB") for f in samples]
    w, h = rgb_samples[0].size
    # (Dithered output needs the full sample: a subsampled palette made
    # MP4 -> GIF exports ~6% bigger. GIF sources, and every size estimate,
    # lose nothing.)
    k = 1.0 if dither else min(1.0, math.sqrt(_GIF_PALETTE_PIXELS /
                                              (w * h * len(rgb_samples))))
    pw, ph = max(1, round(w * k)), max(1, round(h * k))
    mosaic = Image.new("RGB", (pw, ph * len(rgb_samples)))
    for i, f in enumerate(rgb_samples):
        # NEAREST keeps the real colors (no blends) in their real proportions.
        mosaic.paste(f if k == 1.0 else f.resize((pw, ph), Image.NEAREST), (0, ph * i))
    palette = mosaic.quantize(colors=colors, method=Image.Quantize.MEDIANCUT)
    # Reserve the first index past the palette for transparency, padding the
    # palette to the power-of-two size GIF stores it at anyway.
    transparent = colors
    slots = 2
    while slots < colors + 1:
        slots *= 2
    pal_bytes = (palette.getpalette() or [])[:colors * 3]
    pal_bytes += [0] * (slots * 3 - len(pal_bytes))

    # Without dithering, quantization is per-pixel, so static pixels already
    # map to the same index every frame and no mask is needed.
    static_mask = None
    if dither:
        static_mask = Image.new("L", (w, h), 255)
        for f in rgb_samples[1:]:
            diff = ImageChops.difference(rgb_samples[0], f).convert("L")
            static_mask = ImageChops.multiply(static_mask, diff.point(lambda v: 255 if v == 0 else 0))
        if static_mask.getbbox() is None:
            static_mask = None
    method = Image.Dither.FLOYDSTEINBERG if dither else Image.Dither.NONE

    # Dithered frames: the static pixels (caption panel, overlays) get one
    # undithered quantization, done once; each frame then only dithers the
    # box where something moves. Quantizing every whole frame twice (dithered,
    # then again undithered for the static pixels) made MP4 -> GIF exports
    # spend ~0.1s a frame here. A frame whose "static" pixels did change
    # after all (the samples missed it) takes the old full path.
    fast = None
    if static_mask is not None:
        static_np = np.asarray(static_mask) > 0
        moving = np.argwhere(~static_np)
        if moving.size:
            (y0, x0), (y1, x1) = moving.min(axis=0), moving.max(axis=0) + 1
            box = (int(x0), int(y0), int(x1), int(y1))
            ref_idx = np.asarray(rgb_samples[0].quantize(palette=palette,
                                                         dither=Image.Dither.NONE))
            fast = {"box": box, "ref": rgb_samples[0], "ref_idx": ref_idx,
                    "ref_box": np.asarray(rgb_samples[0].crop(box)),
                    "static_box": static_np[y0:y1, x0:x1]}

    def _dithered(rgb: Image.Image) -> np.ndarray:
        if fast is not None:
            x0, y0, x1, y1 = fast["box"]
            changed = ImageChops.difference(rgb, fast["ref"]).getbbox()
            if changed is None:
                return fast["ref_idx"]
            if (changed[0] >= x0 and changed[1] >= y0
                    and changed[2] <= x1 and changed[3] <= y1):
                crop = rgb.crop(fast["box"])
                part = np.array(crop.quantize(palette=palette, dither=method))
                keep = fast["static_box"] & (np.asarray(crop) == fast["ref_box"]).all(axis=2)
                part[keep] = fast["ref_idx"][y0:y1, x0:x1][keep]
                idx = fast["ref_idx"].copy()
                idx[y0:y1, x0:x1] = part
                return idx
        q = rgb.quantize(palette=palette, dither=method)
        if static_mask is not None:
            q.paste(rgb.quantize(palette=palette, dither=Image.Dither.NONE), (0, 0), static_mask)
        return np.asarray(q)

    if isinstance(durations, (list, tuple)):
        delays = iter(durations)
    else:
        delays = _gif_frame_delays(float(durations))
    last_delay = [100]

    def _quantized():
        prev = prev_out = None
        for f in frames:
            rgb = f.convert("RGB")
            if dither:
                idx = _dithered(rgb)
            else:
                idx = np.asarray(rgb.quantize(palette=palette, dither=method))
            if prev is None:
                out_idx = idx
            else:
                # Pillow crops each frame to where it differs from the
                # previously *written* frame, so unchanged pixels are only
                # made transparent inside this frame's changed bounding box.
                # Outside it they keep their real (unchanged) value; marking
                # them transparent everywhere made Pillow see the whole
                # canvas as changed on the second frame, panel included.
                changed = idx != prev
                ys = np.flatnonzero(changed.any(axis=1))
                if ys.size == 0:
                    # Identical frame: repeat the last written one exactly so
                    # Pillow merges it into the previous frame's duration.
                    out_idx = prev_out
                else:
                    xs = np.flatnonzero(changed.any(axis=0))
                    box = (slice(ys[0], ys[-1] + 1), slice(xs[0], xs[-1] + 1))
                    out_idx = idx.copy()
                    region = out_idx[box]
                    region[~changed[box]] = transparent
            prev = idx
            prev_out = out_idx
            out = Image.fromarray(out_idx, "P")
            out.putpalette(pal_bytes)
            # Per-frame delay rides on the frame itself (save() below gets
            # duration=None), so the frame count never has to be known up
            # front — a streamed MP4 can yield more frames than its metadata
            # promised.
            last_delay[0] = next(delays, last_delay[0])
            out.info["duration"] = last_delay[0]
            yield out

    it = _quantized()
    first = next(it)
    first.save(path, format="GIF", save_all=True, append_images=it,
               loop=0, optimize=False, disposal=1,
               transparency=transparent)


def _export_worker_main(job_path: str) -> None:
    with open(job_path, "r", encoding="utf-8") as f:
        job = json.load(f)

    source_path = job["source_path"]
    kind = job["kind"]
    output_path = job["output_path"]
    as_mp4 = job["as_mp4"]
    params = job["params"]
    fps = job["fps"]
    total = job["total_frames"]
    durations = job.get("durations")
    gif_colors = job.get("gif_colors")
    # Trim (0-based, inclusive) and playback speed from the Frames/Speed
    # controls; absent in older jobs = whole source at normal speed.
    start, end = job.get("trim") or (0, total - 1)
    speed = float(job.get("speed") or 1.0)
    # Keep every Nth frame (the "Keep" setting); 1 = all.
    keep = max(1, int(job.get("frame_step") or 1))
    count = end - start + 1
    out_fps = fps * speed

    try:
        ctypes.windll.kernel32.SetConsoleTitleW("Caption Creator — Exporting…")
    except Exception:
        pass

    print(f"Exporting {os.path.basename(output_path)}  ({count} frames, {out_fps:.2f} fps)")
    print("This window closes automatically when the export finishes.\n")

    def _progress(i: int) -> None:
        if i % 20 == 0 or i == count - 1:
            print(f"\rExporting frame {i + 1}/{count}…", end="", flush=True)

    def _trimmed():
        """(index within the trim, frame) for the kept source frames."""
        frames = _iter_frames_from_path(source_path, kind)
        try:
            for i, frame in enumerate(frames):
                if i < start:
                    continue
                if i > end:
                    break
                yield i - start, frame
        finally:
            frames.close()  # stopping early must still release the decoder

    if as_mp4:
        writer = imageio.get_writer(output_path, fps=out_fps / keep, codec="libx264", quality=8)
        try:
            for i, frame in _trimmed():
                if i % keep == 0:
                    composited = build_composite(frame, **params, frame_index=i)
                    writer.append_data(_pad_to_macro_block(np.array(composited.convert("RGB"))))
                _progress(i)
        finally:
            writer.close()
    else:
        # Two passes over the source: a sample of frames picks the shared
        # palette (see _write_gif), then every frame is encoded.
        print("Choosing colors…", flush=True)
        if durations is None and kind == "gif":
            # Deferred (single-frame preview) GIF sources reach here without
            # per-frame timing — the GUI only ever decoded frame 1. Read it
            # from the file instead of stretching frame 1's delay across the
            # whole animation, which played variable-timing GIFs at the
            # wrong speed.
            durations = _file_delays(source_path)
        if durations:
            durations = _merge_delays(_retime_delays(durations[start:end + 1], speed), keep)
        # GIF can't show frames faster than 20ms (50fps) — browsers slow
        # shorter delays to 100ms — so an fps-timed source above that keeps
        # every Nth frame, with each one held N frames' worth of time.
        step = keep if durations else keep * max(1, math.ceil(out_fps / keep / _GIF_MAX_FPS))
        wanted = {i * step for i in _gif_sample_indices(math.ceil(count / step))}
        samples = [build_composite(frame, **params, frame_index=i)
                   for i, frame in _trimmed() if i in wanted]

        def _composited():
            for i, frame in _trimmed():
                if i % step == 0:
                    yield build_composite(frame, **params, frame_index=i)
                _progress(i)

        duration = durations if durations else 1000.0 * step / out_fps
        _write_gif(output_path, _composited(), samples, duration, gif_colors,
                   dither=job.get("dither", kind != "gif"))
    print("\nDone.")


# ---------------------------------------------------------------------------
# Output-size estimation
#
# Both helpers below encode with the exact same settings the real Save/Send
# export paths use, rather than guessing from a formula, so the number shown
# in the UI matches what actually lands on disk.
# ---------------------------------------------------------------------------

def _estimate_static_bytes(img: Image.Image) -> int:
    """PNG-encoded size of a static output. PNG is Save's default extension
    and, being lossless, the largest of the choices offered there — so this
    is a conservative (worst-case) estimate for a static image."""
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.tell()


# Consecutive frames encoded for a sampled GIF size estimate — ~0.5% off a
# full encode on a real 120-frame caption GIF, at a fraction of the cost.
_GIF_SIZE_SAMPLE_FRAMES = 24


def _sampled_gif_bytes(source_frames: list, kwargs: dict, durations, fps: float,
                       gif_colors: Optional[int], total: int, dither: bool = False) -> int:
    """Approximate exported GIF size from the first few source frames.

    A GIF is one full frame followed by deltas, so bytes don't scale
    linearly from frame 0: estimate the first frame on its own, then
    extrapolate the average delta cost across the remaining frames."""
    sample = source_frames[:_GIF_SIZE_SAMPLE_FRAMES]
    comps = [build_composite(f, **kwargs, frame_index=i) for i, f in enumerate(sample)]
    sample_durations = durations[:len(comps)] if durations else None
    all_bytes = _estimate_anim_bytes(comps, False, fps, sample_durations, gif_colors,
                                     dither=dither)
    if total <= len(comps) or len(comps) < 2:
        return round(all_bytes / max(1, len(comps)) * total)
    first_bytes = _estimate_anim_bytes(comps[:1], False, fps,
                                       sample_durations[:1] if sample_durations else None,
                                       gif_colors, dither=dither)
    per_frame = (all_bytes - first_bytes) / (len(comps) - 1)
    return round(first_bytes + per_frame * (total - 1))


def _mp4_as_gif_bytes(source_frames: list, kwargs: dict, fps: float, total: int) -> int:
    """Approximate size if an fps-timed (MP4) source were saved as GIF,
    including the frame-dropping the GIF export applies above 50fps."""
    step = max(1, math.ceil(fps / _GIF_MAX_FPS))
    kept = source_frames[::step]
    return _sampled_gif_bytes(kept, kwargs, None, fps / step, None,
                              math.ceil(total / step), dither=True)


def _default_output_pct(fw: int, fh: int, cap_width: int, layout: str) -> int:
    """Output Size Override slider position that reproduces the normal
    (non-overridden) output size. See _output_scale_bounds."""
    total_w, total_h = _panel_total_size(fw, fh, cap_width, layout)
    floor_scale, default_scale, ceiling_scale = _output_scale_bounds(total_w, total_h)
    span = ceiling_scale - floor_scale
    if span <= 0:
        return 0
    return max(0, min(100, round(100 * (default_scale - floor_scale) / span)))


class _EstimateCancelled(Exception):
    """Raised inside _estimate_anim_bytes when its cancel event is set."""


def _estimate_anim_bytes(frames: list, as_mp4: bool, fps: float, durations,
                          gif_colors: Optional[int] = None,
                          cancel: Optional[threading.Event] = None,
                          dither: bool = False) -> int:
    """Encode already-composited frames with the same writer settings
    _export_worker_main uses, to a throwaway temp file, and return its size.
    Slow enough (a real GIF/MP4 encode) that callers must run this off the
    Tk thread."""
    def _checked():
        # A newer edit makes this estimate stale — stop encoding instead of
        # burning seconds of CPU the next rebuild/preview needs.
        for f in frames:
            if cancel is not None and cancel.is_set():
                raise _EstimateCancelled
            yield f

    tmp = tempfile.NamedTemporaryFile(suffix=".mp4" if as_mp4 else ".gif", delete=False)
    tmp_path = tmp.name
    tmp.close()  # release our handle before imageio opens the same path
    try:
        if as_mp4:
            writer = imageio.get_writer(tmp_path, fps=fps, codec="libx264", quality=8)
            try:
                for frame in _checked():
                    writer.append_data(_pad_to_macro_block(np.array(frame.convert("RGB"))))
            finally:
                writer.close()
        else:
            # Only affects the estimate number, not the in-memory frames or
            # the on-screen preview — see _redraw()/self._cache.
            duration = durations if durations else 1000.0 / fps
            # Match the export: GIF sources aren't re-dithered, video sources
            # (dither=True) are — dithering roughly doubles a video GIF's
            # size, so estimating without it fit videos at twice the cap.
            samples = [frames[i] for i in _gif_sample_indices(len(frames))]
            _write_gif(tmp_path, _checked(), samples, duration, gif_colors, dither=dither)
        return os.path.getsize(tmp_path)
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------

class CaptionApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Caption Creator")
        self.root.minsize(980, 620)

        # Theme — applied before _build_ui() so every widget is created with
        # the right colors from the start; _apply_theme() handles a live
        # switch later (see its docstring for what option_add can't cover).
        self._style = ttk.Style(self.root)
        self._theme_name = themes.load_theme()
        themes.apply(self.root, self._style, self._theme_name)
        self._theme_var = tk.StringVar(value=self._theme_name)

        log.info("APP_START  python=%s  platform=%s", sys.version.split()[0], sys.platform)
        root.report_callback_exception = _tk_excepthook
        self._watchdog = _Watchdog()
        self._watchdog.start()
        self._ping_watchdog()

        self._frames: list = []
        self._durations: list = []
        self._cache: list = []
        # Display-size copies of self._cache frames for the preview canvas,
        # keyed by index; cleared whenever self._cache or the canvas size
        # changes (see _redraw).
        self._disp_cache: dict = {}
        self._disp_size: tuple = (0, 0)
        self._is_anim: bool = False
        self._is_video: bool = False
        self._video_fps: Optional[float] = None
        # When set, self._frames holds only a single placeholder frame standing
        # in for a large GIF/video whose full decode was deferred until an
        # actual Save/Send-to-DA (see _materialize_deferred_source).
        self._deferred_path: Optional[str] = None
        self._deferred_kind: Optional[str] = None
        self._deferred_total_frames: Optional[int] = None
        self._source_path: Optional[str] = None
        # Path of the last Find Online download, if the current source came
        # from there — unlike a user's own file, nothing else references
        # this path once it's replaced, so it'd otherwise leak permanently
        # in the OS temp dir. Cleaned up in _load_source() (when replaced)
        # and _on_close() (on exit) rather than right after loading, since
        # animated sources keep reading frames from this path for Save/Send
        # to DA for as long as it's the active source.
        self._temp_source_path: Optional[str] = None
        # Post URL the current source image came from, if it was picked via
        # Find Online — prefilled into the Send to DA description as credit.
        # None for a locally opened file, and cleared whenever one replaces
        # an online source (see _load_source).
        self._image_source_url: Optional[str] = None
        self._image_file_url: Optional[str] = None
        self._single_frame_var = tk.BooleanVar(value=False)
        self._anim_id: Optional[str] = None
        self._anim_idx: int = 0
        self._tk_img = None
        self._preview_pil_img: Optional[Image.Image] = None
        self._color_pick_target: Optional[str] = None

        # Background and text (shared globally)
        self._page_bg_color = "#f5f5f5"
        self._panel_style_var = tk.StringVar(value="None")   # see _PANEL_STYLES
        self._panel_color2 = "#ffffff"
        self._fc_color = "#111111"
        self._stroke_color = "#000000"
        available_fonts = _font_list()
        self._font_var = tk.StringVar(value=available_fonts[0] if available_fonts else "Arial")
        self._size_var = tk.DoubleVar(value=72)
        # Set while _collect_render_params programmatically updates _size_var
        # to reflect Auto-fit's computed size, so that write doesn't loop
        # back into another refresh via the trace below.
        self._updating_size_display = False
        self._width_var = tk.IntVar(value=320)
        self._dynamic_width_var = tk.BooleanVar(value=True)
        # 100% = today's default output size (natural size, or the enforced
        # 1280x720 floor if natural is smaller); 0% shrinks it — aspect ratio
        # preserved, no stretching — down to that same 1280x720 floor, which
        # is only a real downscale when the natural size exceeds it. See
        # build_composite()'s output_size_pct handling.
        self._output_override_var = tk.BooleanVar(value=False)
        self._output_pct_var = tk.IntVar(value=100)
        self._gif_compress_var = tk.BooleanVar(value=False)
        # Frames/Speed controls for animated sources (1-based, inclusive).
        self._trim_start_var = tk.IntVar(value=1)
        self._trim_end_var = tk.IntVar(value=1)
        self._speed_var = tk.StringVar(value="1")
        self._frame_step_var = tk.StringVar(value="All frames")
        self._play_durations: list = []
        self._gif_colors_var = tk.IntVar(value=256)  # 256 = no-op (GIF already tops out at 256/frame)
        self._pad_var = tk.IntVar(value=20)
        self._stroke_width_var = tk.IntVar(value=0)
        self._auto_size_var = tk.BooleanVar(value=True)
        self._bold_var = tk.BooleanVar(value=False)
        self._align_var = tk.StringVar(value="center")
        self._side_var = tk.StringVar(value="right")

        # Text Message chat-mode state (see _build_caption_tab /
        # _update_chat_mode_visibility / _rebuild_chat_rows)
        self._chat_messages: list = [
            {"sender": "them", "text": "did you see this??"},
            {"sender": "me", "text": "omg yes, no way"},
        ]
        self._chat_bubble_var = tk.StringVar(value="blue")  # "blue" or "green"
        self._chat_row_widgets: list = []

        # Formats (loaded from formats/ dir)
        _ensure_formats_seeded()
        self._formats: dict = _load_formats()
        default_fmt = "Standard" if "Standard" in self._formats else (
            next(iter(self._formats), "Standard"))
        self._format_var = tk.StringVar(value=default_fmt)
        # Caption below the picture (tall) instead of beside it — a switch
        # on top of any panel format, remembered between sessions.
        self._vertical_var = tk.BooleanVar(
            value=bool(recent_store.get_setting("vertical", False)))

        # Header
        self._header_font_var = tk.StringVar(value="Arial")
        self._header_size_var = tk.DoubleVar(value=28)

        # Footer overlay
        self._footer_enabled = tk.BooleanVar(value=False)
        self._footer_font_var = tk.StringVar(value="Arial")
        self._footer_size_var = tk.DoubleVar(value=16)
        # Scale title/tagline (and the footer-linked watermark) with the
        # image's height instead of fixed pixel sizes — see _OVERLAY_REF_H.
        self._scale_overlays_var = tk.BooleanVar(value=False)
        # Outline the title/tagline automatically over busy or similar-colored
        # parts of the picture (see _auto_outline).
        self._auto_contrast_var = tk.BooleanVar(value=True)

        # Inline styling: *italic*, **bold**, and "dialogue" in its own color.
        self._markup_var = tk.BooleanVar(value=True)
        self._dialogue_on_var = tk.BooleanVar(value=False)
        self._dialogue_color = "#e0457b"

        # Long story mode (see _image_text): full story for the description,
        # a shortened version on the image.
        self._story_mode_var = tk.BooleanVar(value=False)
        self._story_ending = _STORY_ENDING
        self._story_image_text = ""     # your own image text; "" = the opening that fits

        # Where exports are headed (see _SITE_LIMITS).
        site = recent_store.get_setting("export_site", "DeviantArt")
        self._site_var = tk.StringVar(value=site if site in _SITE_LIMITS else "DeviantArt")

        # Framing: zoom/pan the picture inside its frame (see _apply_zoom).
        self._zoom_var = tk.DoubleVar(value=1.0)
        self._pan_x_var = tk.DoubleVar(value=0.0)
        self._pan_y_var = tk.DoubleVar(value=0.0)
        self._pan_drag: Optional[tuple] = None
        self._luma_cache: Optional[tuple] = None

        # Before/After: a second picture shown beside/above the main one.
        self._ba_on_var = tk.BooleanVar(value=False)
        self._before_path = ""
        self._ba_layout_var = tk.StringVar(value="Side by side")
        self._ba_before_label_var = tk.StringVar(value="Before")
        self._ba_after_label_var = tk.StringVar(value="After")
        self._ba_label_size_var = tk.IntVar(value=28)

        # Censor boxes on the picture (see _apply_censors).
        self._censors: list = []
        self._cz_sel: Optional[int] = None
        self._cz_drag: Optional[dict] = None

        # Text boxes on the picture ("Text Boxes" format; see _TB_DEFAULT).
        self._text_boxes: list = []
        self._tb_sel: Optional[int] = None
        self._tb_drag: Optional[dict] = None
        self._tb_guides: list = []          # alignment guides shown while dragging
        self._tb_clipboard: Optional[list] = None   # copied boxes (Ctrl+C / Ctrl+V)
        self._tb_loading = False

        # Series: name + part number; numbers the title and finds the
        # neighbouring parts' projects (see _series_*).
        self._series: Optional[dict] = None

        # Watermark
        self._watermark_path = ""
        # Only used when the footer is disabled — with the footer on,
        # watermark height stays tied to 2x footer size as before. While
        # _wm_auto_var is set the height follows the image (see
        # _auto_watermark_height) and the field just displays it; typing a
        # value turns Auto off and keeps the manual height.
        self._watermark_height_var = tk.IntVar(value=120)
        # Text watermark ("@yourname") — remembered between sessions.
        self._wm_text_var = tk.StringVar(value=recent_store.get_setting("wm_text", "") or "")
        self._wm_text_font_var = tk.StringVar(
            value=recent_store.get_setting("wm_text_font", "Arial") or "Arial")
        self._wm_text_color = recent_store.get_setting("wm_text_color", "#ffffff") or "#ffffff"
        self._wm_auto_var = tk.BooleanVar(value=True)
        self._updating_wm_display = False
        self._wm_pos_var = tk.StringVar(value=_WM_POSITIONS[0][0])
        self._wm_opacity_var = tk.IntVar(value=100)

        # Warn if Aardvark Cafe not installed (deferred to after window shows)
        self._warn_aardvark = not bool(_check_aardvark())

        # Async render state
        self._refresh_job: Optional[str] = None
        self._preview_debounce_job: Optional[str] = None
        self._build_cancel = threading.Event()
        self._preview_lock = threading.Lock()
        self._preview_running = False
        self._preview_pending: Optional[tuple] = None
        self._cache_complete: bool = True

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        # Text boxes use the UI font (TkTextFont follows the theme's font);
        # Tk's own default for Text is a typewriter font.
        self.root.option_add("*Text.font", "TkTextFont")
        self._build_ui()
        # Framing by hand: drag the picture, Ctrl+scroll to zoom. Bound to
        # the image item, so the eyedropper's own canvas binding is untouched.
        # Text boxes (Text Boxes format) are dragged the same way; their
        # selection outline/handles ("tbsel") pass clicks on to the same code.
        for tag in ("img", "tbsel", "czsel"):
            self._canvas.tag_bind(tag, "<ButtonPress-1>", self._on_pan_press)
            self._canvas.tag_bind(tag, "<B1-Motion>", self._on_pan_drag)
            self._canvas.tag_bind(tag, "<Double-Button-1>", self._tb_double_click)
            self._canvas.tag_bind(tag, "<Button-3>", self._tb_context_menu)
        self._canvas.bind("<ButtonRelease-1>", self._tb_release, add="+")
        self._canvas.bind("<Key>", self._tb_key)
        for seq, fn in (("<Control-z>", self._tb_undo), ("<Control-y>", self._tb_redo),
                        ("<Control-Z>", self._tb_redo)):
            self._canvas.bind(seq, fn)
        self._canvas.bind("<Control-MouseWheel>", self._on_zoom_wheel)
        self._build_editor_view()  # needs the builder's caption box to exist
        self._build_builder_view()
        self._build_ai_view()
        self._build_find_view()
        self._build_settings_view()
        self._build_home_view()
        self._migrate_custom_backgrounds()
        self._load_wallpaper()
        self._on_format_change()  # sync all fields to the initially-selected format
        self._apply_view()  # open in the last-used view (Editor by default)
        self._auto_detect_watermark()
        self.root.after(100, self._da_update_status)
        if self._warn_aardvark:
            self.root.after(500, self._prompt_aardvark)

    def _ping_watchdog(self) -> None:
        self._watchdog.pong()
        self.root.after(1000, self._ping_watchdog)

    def _on_close(self) -> None:
        log.info("APP_CLOSE")
        self._build_cancel.set()
        if self._refresh_job:
            self.root.after_cancel(self._refresh_job)
        if self._preview_debounce_job:
            self.root.after_cancel(self._preview_debounce_job)
        if self._temp_source_path:
            try:
                os.unlink(self._temp_source_path)
            except OSError:
                pass
        self._watchdog.stop()
        self._clear_autosave()   # closed normally: nothing to recover
        if getattr(self, "_wl_prev", None):
            self._wl_drop_preview_file()
        if getattr(self, "_ai_on_hide", None):
            try:
                self._ai_on_hide()  # keep the AI Art settings
            except (tk.TclError, OSError):
                pass
        self.root.destroy()

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _iconize(self, widget, key: str, text: str, accent: bool = False):
        """Give a button a line icon (_GLYPHS[key]) before its text, tinted
        to the theme — the button's text color, and the highlight text
        color when it's selected (a view button) or an accent button. Kept
        in step with theme switches (_retint_icons). Returns the widget."""
        self.__dict__.setdefault("_icon_widgets", []).append((widget, key, text, accent))
        self._tint_icon(widget, key, text, accent)
        return widget

    def _tint_icon(self, widget, key: str, text: str, accent: bool) -> None:
        a = themes.accent(self._theme_name)

        def _hex(color: str, default: str) -> str:
            # Tk knows system color names (Basic's "SystemWindowText");
            # Pillow needs #rrggbb.
            try:
                r, g, b = (v // 257 for v in self.root.winfo_rgb(color))
                return f"#{r:02x}{g:02x}{b:02x}"
            except (tk.TclError, TypeError):
                return default
        fg = _hex(themes.classic_colors(self._theme_name)["fg"], "#000000")
        hi = _hex(a.get("accent_fg") or "#ffffff", "#ffffff")
        if self._theme_name == "basic":
            hi = fg                 # Basic's buttons are native: no colored highlight
        normal = _glyph_image(key, hi if accent else fg)
        if normal is None:
            return                          # no icon font: the plain text stays
        selected = _glyph_image(key, hi)
        pal = themes.get_palettes().get(self._theme_name) or {}
        muted = _glyph_image(key, _hex(pal.get("muted_fg", "#9a9a9a"), "#9a9a9a"))
        cache = self.__dict__.setdefault("_icon_cache", {})
        imgs = []
        for img in (normal, selected, muted):
            k = id(img)
            if k not in cache:
                cache[k] = ImageTk.PhotoImage(img)
            imgs.append(cache[k])
        widget.configure(text="  " + text, compound="left",
                         image=(imgs[0], "disabled", imgs[2], "selected", imgs[1],
                                "pressed", imgs[1]))

    def _retint_icons(self) -> None:
        for widget, key, text, accent in getattr(self, "_icon_widgets", []):
            if widget.winfo_exists():
                self._tint_icon(widget, key, text, accent)

    def _build_ui(self) -> None:
        # ---- Toolbar (top) ----
        bar = ttk.Frame(self.root, padding=(6, 5))
        bar.pack(side="top", fill="x")
        self._toolbar = bar
        # A slim bar along the toolbar's bottom edge while something long runs
        # (export, AI writing / editing / pictures, a web search).
        self._busy_bar = BusyBar(self.root)
        self._busy_on = False
        self.root.after(1000, self._busy_poll)
        self.root.after(15000, self._da_queue_poll)
        # Anchored to the far right regardless of how many left-packed
        # buttons precede it — DA Settings and the theme picker live here
        # now instead of as standalone toolbar buttons.
        self._settings_btn = tooltip(
            self._iconize(ttk.Button(bar, text="⚙  Settings", command=self._open_settings_menu),
                          "settings", "Settings"),
            "Settings: theme, AI writer, DeviantArt and what's new")
        self._settings_btn.pack(side="right", padx=4)
        # Editor (write the caption) / Caption Builder (put it on the image).
        self._view_var = tk.StringVar(value=recent_store.get_setting("view", "editor"))
        self._view_btns: dict = {}
        self._view_before_overlay: Optional[str] = None
        for label, value, tip in (
                ("✍  Editor", "editor", "Write and polish the caption story  (Ctrl+1)"),
                ("🖼  Caption Builder", "builder", "Put the caption on your image, style it and export  (Ctrl+2)"),
                ("🎨  AI Art", "ai", "Make the caption's picture or GIF with AI on your own PC,\n"
                                    "and browse everything you've made  (Ctrl+3)"),
                ("🔎  Find Online", "find", "Search the web for a picture or GIF to caption\n"
                 "(gallery sites, Wikimedia Commons and, with Mature on, adult sites)  (Ctrl+4)")):
            btn = tooltip(self._iconize(
                ttk.Radiobutton(bar, text=label, value=value, variable=self._view_var,
                                style="View.Toolbutton", command=self._apply_view),
                value, label.split(None, 1)[1]),
                          tip)
            btn.pack(side="left", padx=(0, 2))
            self._view_btns[value] = btn
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=6, pady=4)
        tooltip(self._iconize(ttk.Button(bar, text="📂  Open…", command=self._open),
                              "open", "Open…"),
                "Open an image, GIF or MP4  (Ctrl+O)\nTip: you can also drag files onto the window"
                ).pack(side="left", padx=4)
        tooltip(self._iconize(ttk.Button(bar, text="💾  Save…", style="Accent.TButton",
                                         command=self._save), "save", "Save…", accent=True),
                "Export the captioned image, GIF or MP4  (Ctrl+S)").pack(side="left", padx=4)
        file_btn = self._iconize(ttk.Menubutton(bar, text="File"), "file", "File")
        tooltip(file_btn, "Recent files and projects (Ctrl+Shift+S / Ctrl+Shift+O)")
        self._file_menu = tk.Menu(file_btn, tearoff=False, postcommand=self._fill_file_menu)
        file_btn.config(menu=self._file_menu)
        file_btn.pack(side="left", padx=4)
        self._bind_shortcuts()
        # Only shown for animated sources (GIF/MP4) — hidden for static images.
        self._single_frame_check = ttk.Checkbutton(
            bar, text="Single-Frame Preview", variable=self._single_frame_var,
            command=self._on_single_frame_toggle)
        self._toolbar_sep = ttk.Separator(bar, orient="vertical")
        self._toolbar_sep.pack(side="left", fill="y", padx=6, pady=4)
        # DA Login is hidden once _da_update_status confirms a cached login token;
        # Send to DA and Log Out are only shown once that same check passes.
        self._da_login_btn = self._iconize(
            ttk.Button(bar, text="DA Login", command=self._da_login), "da", "DA Login")
        self._da_login_btn.pack(side="left", padx=2)
        self._da_send_btn = ttk.Button(bar, text="Send to DA…", command=self._da_send)
        self._da_logout_btn = ttk.Button(bar, text="Log Out", command=self._da_logout)

        # ---- Status bar (bottom) — DA login state and current file info ----
        status_bar = ttk.Frame(self.root, padding=(6, 3))
        status_bar.pack(side="bottom", fill="x")
        self._da_status_label = ttk.Label(status_bar, text="DA: not logged in", foreground="#999",
                                          font=themes.data_font(self.root))
        self._da_status_label.pack(side="left", padx=(0, 2))
        self._status = ttk.Label(status_bar, text="No file loaded", style="Muted.TLabel",
                                 font=themes.data_font(self.root))
        self._status.pack(side="left", padx=12)

        # ---- Right control panel (fixed width, packed before preview) ----
        right = tk.Frame(self.root, width=350, bg=self.root.cget("bg"))
        right.pack(side="right", fill="y", padx=(0, 4), pady=(0, 4))
        right.pack_propagate(False)
        self._right_frame = right  # classic tk widget — recolored by hand on theme switch

        # ---- Preview canvas fills remaining left space ----
        pf = ttk.LabelFrame(self.root, text="Preview", padding=4)
        pf.pack(side="left", fill="both", expand=True, padx=(4, 2), pady=(0, 4))
        self._preview_frame = pf

        ttk.Checkbutton(pf, text="Output Size Override", variable=self._output_override_var,
                        command=self._on_output_override_toggle).pack(side="top", anchor="w")
        self._output_pct_row = ttk.Frame(pf)
        self._output_pct_row.pack(side="top", fill="x", pady=(0, 4))
        ttk.Scale(self._output_pct_row, from_=0, to=100, orient="horizontal",
                  variable=self._output_pct_var).pack(side="left", fill="x", expand=True)
        self._output_pct_label = ttk.Label(self._output_pct_row, text="100%", width=5)
        self._output_pct_label.pack(side="left", padx=(6, 0))
        self._output_pct_row.pack_forget()  # hidden until the toggle above is checked

        self._gif_compress_frame = ttk.Frame(pf)
        ttk.Checkbutton(self._gif_compress_frame, text="Compress GIF Output",
                        variable=self._gif_compress_var,
                        command=self._on_gif_compress_toggle).pack(side="top", anchor="w")
        self._gif_colors_row = ttk.Frame(self._gif_compress_frame)
        self._gif_colors_row.pack(side="top", fill="x", pady=(0, 4))
        ttk.Scale(self._gif_colors_row, from_=2, to=256, orient="horizontal",
                  variable=self._gif_colors_var).pack(side="left", fill="x", expand=True)
        self._gif_colors_label = ttk.Label(self._gif_colors_row, text="256 colors", width=10)
        self._gif_colors_label.pack(side="left", padx=(6, 0))
        self._gif_colors_row.pack_forget()  # hidden until the toggle above is checked
        self._gif_compress_frame.pack_forget()  # hidden until an eligible GIF source loads

        # Trim + speed (animated sources only — see _update_trim_controls).
        self._trim_row = ttk.Frame(pf)
        ttk.Label(self._trim_row, text="Frames").pack(side="left")
        self._trim_start_spin = ttk.Spinbox(self._trim_row, from_=1, to=1, width=5,
                                            textvariable=self._trim_start_var)
        self._trim_start_spin.pack(side="left", padx=(4, 2))
        ttk.Label(self._trim_row, text="to").pack(side="left")
        self._trim_end_spin = ttk.Spinbox(self._trim_row, from_=1, to=1, width=5,
                                          textvariable=self._trim_end_var)
        self._trim_end_spin.pack(side="left", padx=(2, 12))
        ttk.Label(self._trim_row, text="Speed").pack(side="left")
        ttk.Combobox(self._trim_row, textvariable=self._speed_var, width=5,
                     values=["0.25", "0.5", "0.75", "1", "1.25", "1.5", "2", "3"]).pack(
            side="left", padx=(4, 2))
        ttk.Label(self._trim_row, text="×").pack(side="left")
        ttk.Label(self._trim_row, text="Keep").pack(side="left", padx=(12, 0))
        tooltip(ttk.Combobox(self._trim_row, textvariable=self._frame_step_var, width=10,
                             state="readonly", values=list(_FRAME_STEPS)),
                "Drop frames for a smaller file: the animation plays just as\n"
                "long, a little choppier.").pack(side="left", padx=(4, 0))
        self._trim_info = ttk.Label(self._trim_row, text="", foreground="#888")
        self._trim_info.pack(side="left", padx=(10, 0))

        self._size_est_row = ttk.Frame(pf)
        self._size_est_row.pack(side="top", fill="x", pady=(0, 4))
        self._size_est_label = ttk.Label(self._size_est_row, text="", foreground="#888")
        self._size_est_label.pack(side="left", anchor="w")
        # Shown only while a GIF estimate is over the chosen site's upload cap.
        self._fit_btn = ttk.Button(self._size_est_row, text="Fit under 80 MB",
                                   command=self._fit_to_da_limit)
        self._fit_running = False
        site_combo = ttk.Combobox(self._size_est_row, textvariable=self._site_var,
                                  state="readonly", width=12, values=list(_SITE_LIMITS))
        site_combo.pack(side="right")
        tooltip(ttk.Label(self._size_est_row, text="Post to:", style="Muted.TLabel"),
                "Where the export is going. Saving keeps the file under that site's\n"
                "upload limit (stills are shrunk automatically; for GIFs, Fit under…).\n"
                "DeviantArt 80 MB · Reddit 20 MB images, 100 MB GIFs ·\n"
                "X / Twitter 5 MB images, 15 MB GIFs").pack(side="right", padx=(0, 4))
        self._site_var.trace_add("write", lambda *_: self._on_site_change())
        self._last_estimate: Optional[tuple] = None

        self._canvas = tk.Canvas(pf, bg=themes.accent(self._theme_name)["canvas"],
                                 highlightthickness=0)
        self._canvas.pack(fill="both", expand=True)
        self._canvas.bind("<Configure>", lambda _: self._redraw())
        self._setup_drop_target()

        # Format selector + Reload + Apply
        fmt_bar = tk.Frame(right, bg=right.cget("bg"))
        fmt_bar.pack(fill="x", padx=8, pady=6)
        self._fmt_bar = fmt_bar  # classic tk widget — recolored by hand on theme switch
        self._fmt_combo = ttk.Combobox(fmt_bar, textvariable=self._format_var,
                                       values=list(self._formats.keys()),
                                       width=14, state="readonly")
        self._fmt_combo.pack(side="left", fill="x", expand=True, padx=(0, 4))
        tooltip(self._fmt_combo, "Caption format — layout, fonts and colors")
        tooltip(self._iconize(ttk.Button(fmt_bar, style="Small.TButton",
                                         command=self._show_format_gallery),
                              "formats", ""),
                "See every format on this picture and pick one").pack(side="left",
                                                                     padx=(0, 6))
        # Compact buttons — the side panel is narrow.
        tooltip(ttk.Button(fmt_bar, text="Apply", style="Small.TButton",
                           command=lambda: self._safe_refresh(debounce_ms=0)),
                "Re-render the preview now").pack(side="right")
        tooltip(ttk.Button(fmt_bar, text="↺", width=2, style="Small.TButton",
                           command=self._reload_formats),
                "Reload formats from the formats/ folder").pack(side="right", padx=(0, 2))
        fmt_save = ttk.Menubutton(fmt_bar, text="Save", style="Small.TMenubutton")
        fmt_save_menu = tk.Menu(fmt_save, tearoff=False)
        fmt_save_menu.add_command(label="Save into this format", command=self._save_format)
        fmt_save_menu.add_command(label="Save as a new format…", command=self._save_format_as)
        fmt_save.config(menu=fmt_save_menu)
        tooltip(fmt_save, "Save these settings into this format, or as a new one").pack(
            side="right", padx=(0, 2))

        # Vertical switch: any panel format with the caption below the
        # picture instead of beside it (hidden for Text Boxes — no panel).
        self._orient_row = tk.Frame(right, bg=right.cget("bg"))
        self._orient_row.pack(fill="x", padx=8, pady=(0, 4), after=fmt_bar)
        self._vertical_switch = ToggleSwitch(self._orient_row, "Vertical",
                                             self._vertical_var, bg=right.cget("bg"))
        self._vertical_switch.pack(side="left")
        tooltip(self._vertical_switch.canvas,
                "On: the caption goes below the picture (tall). "
                "Off: beside it (wide)")
        tooltip(self._vertical_switch.label,
                "On: the caption goes below the picture (tall). "
                "Off: beside it (wide)")

        # Pill preset bar — shown only for X-Change
        self._pill_frame = tk.Frame(right, bg=right.cget("bg"))
        ttk.Label(self._pill_frame, text="Pill:").pack(side="left", padx=(8, 4))
        for name, (bg, fc) in _PILL_PRESETS.items():
            tk.Button(self._pill_frame, text=name, bg=bg, fg=fc, relief="raised", width=7,
                      command=lambda b=bg, fc2=fc: self._apply_preset(b, fc2)).pack(
                side="left", padx=2)
        # hidden by default (Standard format); shown in _on_format_change

        # Notebook tabs
        self._nb = nb = ttk.Notebook(right)
        nb.pack(fill="both", expand=True, padx=4, pady=4)

        # Tab 1: Caption — or, in the Text Boxes format, Text (the two swap;
        # see _update_overlay_mode)
        # Each tab scrolls (a short window used to cut the Caption tab off
        # after a few settings): the tab is the outer frame, its settings go
        # in an inner frame on a ScrollFrame.
        def _tab(text: str, insert_first: bool = False):
            outer = ttk.Frame(nb)
            if insert_first:
                nb.insert(0, outer, text=text)
            else:
                nb.add(outer, text=text)
            sf = ScrollFrame(outer)
            sf.pack(fill="both", expand=True)
            inner = ttk.Frame(sf.inner, padding=10)
            inner.pack(fill="both", expand=True)
            self._tab_scrolls.append(sf)
            return outer, inner

        self._tab_scrolls: list = []
        # Tab 1: Caption — or, in the Text Boxes format, Text (the two swap;
        # see _update_overlay_mode)
        self._cap_tab, cap_inner = _tab("Caption")
        self._build_caption_tab(cap_inner)
        self._tb_tab, tb_inner = _tab("Text", insert_first=True)
        self._build_text_boxes_tab(tb_inner)
        nb.hide(self._tb_tab)

        # Tab 2: X-Change Header
        self._build_xchange_tab(_tab("Header")[1])
        # Tab 3: Footer
        self._build_footer_tab(_tab("Footer")[1])
        # Tab 4: Watermark
        self._build_watermark_tab(_tab("Watermark")[1])
        # Tab 5: Image framing
        self._build_image_tab(_tab("Image")[1])

        # (AI Art is its own view now, beside Editor and Caption Builder —
        # see _build_ai_view.)

        # Traces
        # Font StringVars (_font_var/_header_font_var/_footer_font_var) are
        # deliberately excluded here — they're also the font Comboboxes'
        # textvariable, so every keystroke while searching would otherwise
        # re-render with a partial, likely-invalid font name. Those are
        # refreshed explicitly on commit instead (see _setup_font_autocomplete).
        for v in (self._width_var, self._pad_var,
                  self._stroke_width_var, self._auto_size_var, self._bold_var,
                  self._align_var, self._side_var, self._header_size_var,
                  self._footer_size_var, self._wm_auto_var, self._scale_overlays_var,
                  self._output_pct_var, self._gif_colors_var, self._auto_contrast_var,
                  self._zoom_var, self._pan_x_var, self._pan_y_var, self._wm_pos_var,
                  self._wm_opacity_var, self._ba_on_var, self._ba_layout_var,
                  self._ba_before_label_var, self._ba_after_label_var,
                  self._ba_label_size_var, self._story_mode_var, self._wm_text_var,
                  self._panel_style_var):
            v.trace_add("write", lambda *_: self._safe_refresh())
        self._story_mode_var.trace_add("write", lambda *_: self._update_editor_stats())
        self._watermark_height_var.trace_add("write", lambda *_: self._on_wm_height_write())
        for v in (self._trim_start_var, self._trim_end_var, self._speed_var,
                  self._frame_step_var):
            v.trace_add("write", lambda *_: self._on_trim_change())
        # _size_var also gets programmatically overwritten by Auto-fit itself
        # (see _collect_render_params) — skip those writes so they don't
        # recurse back into another refresh.
        self._size_var.trace_add(
            "write",
            lambda *_: None if self._updating_size_display else self._safe_refresh())
        self._output_pct_var.trace_add(
            "write", lambda *_: self._output_pct_label.config(text=f"{self._output_pct_var.get()}%"))
        self._gif_colors_var.trace_add(
            "write", lambda *_: self._gif_colors_label.config(text=f"{self._gif_colors_var.get()} colors"))
        self._format_var.trace_add("write", lambda *_: self._on_format_change())
        self._vertical_var.trace_add("write", lambda *_: self._on_orientation_change())

    def _setup_font_autocomplete(self, combo: ttk.Combobox) -> None:
        """Let the user type into a font Combobox, narrowing the dropdown to
        matching installed font names as they type. The preview only
        re-renders once a font is actually chosen — clicked from the list or
        confirmed with Enter — not on every keystroke while still searching
        (the font's StringVar isn't in the auto-refresh trace list for this
        reason; see _build_ui)."""
        all_fonts = list(combo["values"])
        nav_keys = {"Up", "Down", "Left", "Right", "Return", "Escape", "Tab",
                    "Shift_L", "Shift_R", "Control_L", "Control_R"}

        def _on_keyrelease(event: tk.Event) -> None:
            if event.keysym in nav_keys:
                return
            typed = combo.get().lower()
            matches = [f for f in all_fonts if typed in f.lower()] if typed else all_fonts
            combo["values"] = matches
            if matches:
                # A synthetic <Down> here (ttk's own way of opening the
                # dropdown) can snap -values back to the unfiltered list when
                # fired from inside this same keyrelease handler. Calling
                # ttk's post proc directly sidesteps that re-entrancy, and
                # refocusing the entry afterward (Post can hand focus to the
                # popup listbox) keeps typing landing in the entry.
                combo.tk.call("ttk::combobox::Post", combo)
                combo.focus_set()
                combo.icursor("end")

        def _reset_values(*_) -> None:
            combo["values"] = all_fonts

        def _commit(*_) -> None:
            combo["values"] = all_fonts
            if combo.get() in all_fonts:
                self._safe_refresh()

        combo.bind("<KeyRelease>", _on_keyrelease)
        combo.bind("<<ComboboxSelected>>", _commit)
        combo.bind("<Return>", _commit)
        # Opening the dropdown (typing, or just clicking the arrow) causes a
        # transient focus shift to the popup listbox, which fires <FocusOut>
        # on the entry even though nothing was actually changed. Binding a
        # refresh here made every dropdown open re-render the full preview
        # unconditionally — for a real file that's a multi-second synchronous
        # render, which read as the app freezing/crashing. FocusOut only
        # restores the unfiltered list now; committing a typed-but-unselected
        # font happens on Enter instead (see _commit above).
        combo.bind("<FocusOut>", _reset_values)

    @staticmethod
    def _panel_section(f: ttk.Frame, r: int, title: str, first: bool = False) -> int:
        """A small section heading with a rule, across a settings grid;
        returns the next free row. `first`: at the top of a tab (no gap above)."""
        row = ttk.Frame(f)
        row.grid(row=r, column=0, columnspan=2, sticky="ew", pady=(0 if first else 12, 2))
        ttk.Label(row, text=title.upper(), style="Muted.TLabel",
                  font=("Segoe UI", 8, "bold")).pack(side="left")
        ttk.Separator(row, orient="horizontal").pack(side="left", fill="x", expand=True,
                                                     padx=(8, 0), pady=(2, 0))
        return r + 1

    def _build_caption_tab(self, f: ttk.Frame) -> None:
        f.columnconfigure(1, weight=1)
        r = 0
        ttk.Label(f, text="Caption Text:").grid(row=r, column=0, columnspan=2, sticky="w")
        r += 1
        # undo=True: Ctrl+Z / Ctrl+Y undo and redo typing, pastes and AI
        # writer runs (each run is one step — see _open_ai_writer).
        self._text_box = tk.Text(f, width=22, height=8, wrap="word",
                                 relief="solid", bd=1, padx=4, pady=4,
                                 undo=True, autoseparators=True, maxundo=-1)
        self._text_box.grid(row=r, column=0, columnspan=2, sticky="ew", pady=(2, 8))
        self._caption_placeholder = Placeholder(
            self._text_box, "Your caption…\n(or write it in ✍ Editor)")
        self._text_box.bind("<KeyRelease>", lambda _: self._on_text_keyrelease())
        # Row under the caption box: write a new story, or edit this one.
        # (self._ai_btn is the row — hidden with the caption box in chat mode.)
        self._ai_btn = ttk.Frame(f)
        self._ai_btn.grid(row=r + 1, column=0, columnspan=2, sticky="w", pady=(0, 8))
        tooltip(ttk.Button(self._ai_btn, text="✍ AI Write…", command=self._open_ai_writer),
                "Write a new caption story from a prompt with your local AI model").pack(side="left")
        self._ai_edit_btn = ttk.Menubutton(self._ai_btn, text="✨ AI Edit")
        self._ai_edit_menu = tk.Menu(self._ai_edit_btn, tearoff=False,
                                     postcommand=self._fill_ai_edit_menu)
        self._ai_edit_btn.config(menu=self._ai_edit_menu)
        self._ai_edit_btn.pack(side="left", padx=(6, 0))
        tooltip(self._ai_edit_btn, "Polish, shorten, expand or fix the caption you have "
                                   "(or just the selected part)")
        self._ai_edit_cancel: Optional[threading.Event] = None
        self._setup_spellcheck(self._text_box)
        self._chat_frame = ttk.Frame(f)
        self._chat_frame.grid(row=r, column=0, columnspan=2, sticky="nsew", pady=(2, 8))
        self._build_chat_frame(self._chat_frame)
        self._chat_frame.grid_remove()
        r += 2  # caption box + the Write with AI button below it

        r = self._panel_section(f, r, "Look")
        ttk.Label(f, text="Page BG Color:").grid(row=r, column=0, sticky="w", pady=4)
        bg_row = ttk.Frame(f)
        bg_row.grid(row=r, column=1, sticky="w", padx=6)
        self._bg_btn = tk.Button(bg_row, bg=self._page_bg_color, width=5, relief="groove",
                                 command=self._pick_bg)
        self._bg_btn.pack(side="left")
        ttk.Button(bg_row, text="Pick", width=5,
                   command=lambda: self._start_color_pick("bg")).pack(side="left", padx=(4, 0))
        r += 1

        ttk.Label(f, text="Pattern:").grid(row=r, column=0, sticky="w", pady=4)
        pat_row = ttk.Frame(f)
        pat_row.grid(row=r, column=1, sticky="w", padx=6)
        tooltip(ttk.Combobox(pat_row, textvariable=self._panel_style_var, width=10,
                             values=list(_PANEL_STYLES), state="readonly"),
                "A pattern behind the caption, in the Page BG color and this\n"
                "second color").pack(side="left")
        self._bg2_btn = tk.Button(pat_row, bg=self._panel_color2, width=3, relief="groove",
                                  command=self._pick_bg2)
        tooltip(self._bg2_btn, "The pattern's second color")
        self._bg2_btn.pack(side="left", padx=(4, 0))
        r += 1

        ttk.Label(f, text="Font:").grid(row=r, column=0, sticky="w", pady=4)
        font_combo = ttk.Combobox(f, textvariable=self._font_var, values=_font_list(), width=16)
        font_combo.grid(row=r, column=1, sticky="ew", padx=6)
        self._setup_font_autocomplete(font_combo)
        r += 1

        auto_row = ttk.Frame(f)
        auto_row.grid(row=r, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Checkbutton(auto_row, text="Auto-fit", variable=self._auto_size_var,
                        command=self._safe_refresh).pack(side="left")
        ttk.Checkbutton(auto_row, text="Bold", variable=self._bold_var,
                        command=self._safe_refresh).pack(side="left", padx=(12, 0))
        r += 1

        style_row = ttk.Frame(f)
        style_row.grid(row=r, column=0, columnspan=2, sticky="w", pady=2)
        tooltip(ttk.Checkbutton(style_row, text="*Italic* / **bold**",
                                variable=self._markup_var, command=self._safe_refresh),
                "Draw *words* in italics and **words** in bold\n"
                "(the asterisks aren't drawn)").pack(side="left")
        tooltip(ttk.Checkbutton(style_row, text="Dialogue color",
                                variable=self._dialogue_on_var, command=self._safe_refresh),
                'Draw "speech in quotes" in its own color').pack(side="left", padx=(12, 4))
        self._dialogue_btn = tk.Button(style_row, bg=self._dialogue_color, width=3,
                                       relief="groove", command=self._pick_dialogue_color)
        self._dialogue_btn.pack(side="left")
        r += 1

        story_row = ttk.Frame(f)
        story_row.grid(row=r, column=0, columnspan=2, sticky="w", pady=2)
        tooltip(ttk.Checkbutton(story_row, text="📖 Long story", variable=self._story_mode_var),
                "The full story goes in the DeviantArt description; the image shows\n"
                "the opening that fits (or your own short version)").pack(side="left")
        ttk.Button(story_row, text="Text on image…",
                   command=self._story_image_dialog).pack(side="left", padx=(8, 0))
        r += 1

        r = self._panel_section(f, r, "Layout")
        self._align_label = ttk.Label(f, text="Alignment:")
        self._align_label.grid(row=r, column=0, sticky="w", pady=4)
        self._align_row = ttk.Frame(f)
        self._align_row.grid(row=r, column=1, sticky="w", padx=6)
        for label, value in (("Left", "left"), ("Center", "center"), ("Right", "right")):
            ttk.Radiobutton(self._align_row, text=label, variable=self._align_var,
                            value=value).pack(side="left", padx=2)
        r += 1

        # Only meaningful for horizontal-layout formats — vertical formats
        # always put the caption below the image, so this row is hidden for
        # them (see _update_side_visibility, called from _on_format_change).
        self._side_label = ttk.Label(f, text="Caption Side:")
        self._side_label.grid(row=r, column=0, sticky="w", pady=4)
        self._side_row = ttk.Frame(f)
        self._side_row.grid(row=r, column=1, sticky="w", padx=6)
        for label, value in (("Left", "left"), ("Right", "right")):
            ttk.Radiobutton(self._side_row, text=label, variable=self._side_var,
                            value=value).pack(side="left", padx=2)
        r += 1

        ttk.Label(f, text="Font Size:").grid(row=r, column=0, sticky="w", pady=4)
        # Quarter-point steps; any value can be typed (e.g. 5.6).
        ttk.Spinbox(f, from_=1, to=_MAX_AUTO_FONT_SIZE, increment=0.25,
                    textvariable=self._size_var,
                    width=7).grid(row=r, column=1, sticky="w", padx=6)
        r += 1

        self._fc_label = ttk.Label(f, text="Text Color:")
        self._fc_label.grid(row=r, column=0, sticky="w", pady=4)
        self._fc_row = ttk.Frame(f)
        self._fc_row.grid(row=r, column=1, sticky="w", padx=6)
        self._fc_btn = tk.Button(self._fc_row, bg=self._fc_color, width=5, relief="groove",
                                 command=self._pick_fc)
        self._fc_btn.pack(side="left")
        ttk.Button(self._fc_row, text="Pick", width=5,
                   command=lambda: self._start_color_pick("fc")).pack(side="left", padx=(4, 0))
        r += 1

        self._cap_size_label = ttk.Label(f, text="Caption Width:")
        self._cap_size_label.grid(row=r, column=0, sticky="w", pady=4)
        self._width_spin = ttk.Spinbox(f, from_=80, to=1200, textvariable=self._width_var,
                                       width=7)
        self._width_spin.grid(row=r, column=1, sticky="w", padx=6)
        self._width_spin.config(state="disabled" if self._dynamic_width_var.get() else "normal")
        r += 1

        self._dynamic_width_check = ttk.Checkbutton(
            f, text="Dynamic Width (1.25× image width)",
            variable=self._dynamic_width_var,
            command=self._on_dynamic_width_toggle)
        self._dynamic_width_check.grid(row=r, column=0, columnspan=2, sticky="w", pady=(0, 4))
        r += 1

        ttk.Label(f, text="Padding:").grid(row=r, column=0, sticky="w", pady=4)
        ttk.Spinbox(f, from_=0, to=120, textvariable=self._pad_var,
                    width=7).grid(row=r, column=1, sticky="w", padx=6)
        r += 1

        r = self._panel_section(f, r, "Outline")
        self._stroke_width_label = ttk.Label(f, text="Stroke Width:")
        self._stroke_width_label.grid(row=r, column=0, sticky="w", pady=4)
        self._stroke_width_spin = ttk.Spinbox(f, from_=0, to=20, textvariable=self._stroke_width_var,
                                              width=7)
        self._stroke_width_spin.grid(row=r, column=1, sticky="w", padx=6)
        r += 1

        self._stroke_color_label = ttk.Label(f, text="Stroke Color:")
        self._stroke_color_label.grid(row=r, column=0, sticky="w", pady=4)
        self._stroke_color_row = ttk.Frame(f)
        self._stroke_color_row.grid(row=r, column=1, sticky="w", padx=6)
        self._stroke_btn = tk.Button(self._stroke_color_row, bg=self._stroke_color, width=5,
                                     relief="groove", command=self._pick_stroke)
        self._stroke_btn.pack(side="left")
        ttk.Button(self._stroke_color_row, text="Pick", width=5,
                   command=lambda: self._start_color_pick("stroke")).pack(side="left", padx=(4, 0))

    def _story_image_dialog(self) -> None:
        """Long story mode: choose what goes on the image — the opening that
        fits, or your own short version (typed, or written by the AI)."""
        self._flush_editor()
        story = self._text_box.get("1.0", "end-1c")
        if not story.strip():
            self._toast("Text on image", "Write or paste the story first.")
            return
        raw = self._gather_raw_params() if self._frames else None
        dlg = tk.Toplevel(self.root)
        dlg.title("Text on the image")
        dlg.transient(self.root)
        dlg.grab_set()
        body = ttk.Frame(dlg, padding=14)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(4, weight=1)

        own = self._story_image_text.strip()
        mode_var = tk.StringVar(value="own" if own else "opening")
        ending_var = tk.StringVar(value=self._story_ending)
        ttk.Label(body, text=f"The full story ({len(story.split()):,} words) goes in the "
                             "DeviantArt description. On the image:",
                  wraplength=520).grid(row=0, column=0, sticky="w", pady=(0, 8))
        ttk.Radiobutton(body, text="The opening, cut at a sentence where it stops fitting, "
                                   "then this line:",
                        variable=mode_var, value="opening").grid(row=1, column=0, sticky="w")
        ttk.Entry(body, textvariable=ending_var, width=60).grid(row=2, column=0, sticky="ew",
                                                               padx=(22, 0), pady=(2, 10))
        ttk.Radiobutton(body, text="My own short version:", variable=mode_var,
                        value="own").grid(row=3, column=0, sticky="w")
        box = tk.Text(body, wrap="word", width=64, height=12, relief="solid", bd=1,
                      padx=6, pady=6, undo=True)
        box.grid(row=4, column=0, sticky="nsew", padx=(22, 0), pady=(2, 4))

        def opening() -> str:
            if raw is None:
                return story
            return _image_text(dict(raw, text=story, story_mode=True, story_image_text="",
                                    story_ending=ending_var.get()))

        box.insert("1.0", own or opening())
        box.bind("<Key>", lambda _e: mode_var.set("own"), add="+")
        status = ttk.Label(body, text="", style="Muted.TLabel")
        tools = ttk.Frame(body)
        tools.grid(row=5, column=0, sticky="w", padx=(22, 0))
        cancel = threading.Event()
        running = {"on": False}

        def fill(text: str) -> None:
            box.delete("1.0", "end")
            box.insert("1.0", text)
            mode_var.set("own")

        def ai_shorten() -> None:
            if running["on"]:
                cancel.set()
                return
            settings = self._ensure_ai_ready()
            if not settings:
                return
            fit = _words_that_fit(story, raw, self._min_text_px()) if raw else 120
            words = max(20, int(fit * 0.9))
            instruction = ai_writer.edit_instruction("shorten", words, "")
            box.delete("1.0", "end")
            mode_var.set("own")
            running["on"] = True
            cancel.clear()
            ai_btn.config(text="■ Stop")
            status.config(text=f"AI is writing a ~{words}-word version…")

            def work() -> None:
                err = None
                try:
                    for chunk in ai_writer.stream_edit(story, instruction, words, settings, cancel):
                        self.root.after(0, lambda c=chunk: box.winfo_exists() and box.insert("end", c))
                except (ai_writer.ContentBlocked, ai_writer.Garbled) as e:
                    err = str(e)
                    # Don't leave any of a blocked or garbled reply behind.
                    self.root.after(0, lambda: box.winfo_exists() and box.delete("1.0", "end"))
                except ai_writer.AIWriterError as e:
                    err = str(e)
                except Exception as e:
                    log.exception("AI_STORY_SHORTEN_ERROR")
                    err = f"Unexpected error: {e}"
                self.root.after(0, lambda: done(err))

            def done(err: Optional[str]) -> None:
                running["on"] = False
                if not dlg.winfo_exists():
                    return
                ai_btn.config(text="✨ Shorten the story with AI")
                status.config(text="")
                if err:
                    messagebox.showerror("Shorten with AI", err, parent=dlg)

            threading.Thread(target=work, daemon=True).start()

        ai_btn = ttk.Button(tools, text="✨ Shorten the story with AI", command=ai_shorten)
        ai_btn.pack(side="left")
        ttk.Button(tools, text="Start from the opening",
                   command=lambda: fill(opening())).pack(side="left", padx=(6, 0))
        status.grid(row=6, column=0, sticky="w", padx=(22, 0), pady=(4, 0))

        def ok() -> None:
            cancel.set()
            self._story_ending = ending_var.get()
            text = box.get("1.0", "end-1c").strip()
            self._story_image_text = text if mode_var.get() == "own" else ""
            dlg.destroy()
            if self._story_mode_var.get():
                self._safe_refresh(debounce_ms=0)
                self._update_editor_stats()
            else:
                self._story_mode_var.set(True)   # its traces refresh

        def close() -> None:
            cancel.set()
            dlg.destroy()

        btns = ttk.Frame(body)
        btns.grid(row=7, column=0, sticky="e", pady=(12, 0))
        ttk.Button(btns, text="Cancel", command=close).pack(side="right")
        ttk.Button(btns, text="OK", style="Accent.TButton", command=ok).pack(side="right",
                                                                         padx=(0, 6))
        dlg.protocol("WM_DELETE_WINDOW", close)
        dlg.bind("<Escape>", lambda _e: close())

    def _pick_dialogue_color(self) -> None:
        r = colorchooser.askcolor(color=self._dialogue_color, title="Dialogue Color",
                                  parent=self.root)
        if r[1]:
            self._dialogue_color = r[1]
            self._dialogue_btn.config(bg=r[1])
            self._dialogue_on_var.set(True)
            self._safe_refresh()

    def _build_chat_frame(self, frame: ttk.Frame) -> None:
        """Builder UI for chat_mode formats ("Text Message") — occupies the
        same grid cell as self._text_box (see _build_caption_tab /
        _update_chat_mode_visibility), swapped in/out based on the selected
        format. A scrollable list of message rows, using the same
        canvas+scrollbar+inner-frame pattern as Find Online's results list
        (see _wl_run_search)."""
        color_row = ttk.Frame(frame)
        color_row.pack(side="top", fill="x", pady=(0, 4))
        ttk.Label(color_row, text="My Bubble Color:").pack(side="left")
        self._chat_color_btn = ttk.Button(
            color_row, text="iMessage Blue", command=self._toggle_chat_bubble_color)
        self._chat_color_btn.pack(side="left", padx=(6, 0))

        body = ttk.Frame(frame)
        body.pack(side="top", fill="both", expand=True)
        canvas = tk.Canvas(body, highlightthickness=0, height=180)
        vsb = ttk.Scrollbar(body, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        self._chat_canvas = canvas
        self._chat_rows_frame = ttk.Frame(canvas)
        canvas.create_window((0, 0), window=self._chat_rows_frame, anchor="nw")
        self._chat_rows_frame.bind(
            "<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))

        ttk.Button(frame, text="+ Add Message",
                  command=self._chat_add_message).pack(side="top", anchor="w", pady=(4, 0))

        self._rebuild_chat_rows()

    def _rebuild_chat_rows(self) -> None:
        """Destroy and recreate every message row from self._chat_messages —
        same destroy-all-children-then-rebuild approach _wl_run_search uses
        for Find Online's results list."""
        for w in self._chat_rows_frame.winfo_children():
            w.destroy()
        self._chat_row_widgets = []
        for i, msg in enumerate(self._chat_messages):
            row = ttk.Frame(self._chat_rows_frame, relief="groove", borderwidth=1, padding=4)
            row.pack(side="top", fill="x", pady=2, padx=2)

            top = ttk.Frame(row)
            top.pack(side="top", fill="x")
            sender_var = tk.StringVar(value=msg["sender"])
            ttk.Radiobutton(top, text="Them", variable=sender_var, value="them",
                            command=lambda i=i, v=sender_var: self._chat_set_sender(i, v.get())
                            ).pack(side="left")
            ttk.Radiobutton(top, text="Me", variable=sender_var, value="me",
                            command=lambda i=i, v=sender_var: self._chat_set_sender(i, v.get())
                            ).pack(side="left", padx=(8, 0))

            btns = ttk.Frame(top)
            btns.pack(side="right")
            ttk.Button(btns, text="▲", width=2,
                      command=lambda i=i: self._chat_move_message(i, -1)).pack(side="left")
            ttk.Button(btns, text="▼", width=2,
                      command=lambda i=i: self._chat_move_message(i, 1)).pack(side="left")
            ttk.Button(btns, text="✕", width=2,
                      command=lambda i=i: self._chat_remove_message(i)).pack(side="left")

            text_widget = tk.Text(row, width=20, height=2, wrap="word",
                                  relief="solid", bd=1, padx=3, pady=3)
            text_widget.pack(side="top", fill="x", pady=(3, 0))
            text_widget.insert("1.0", msg["text"])
            text_widget.bind(
                "<KeyRelease>",
                lambda _e, i=i, w=text_widget: self._chat_on_text_change(i, w))

            self._chat_row_widgets.append(
                {"frame": row, "text": text_widget, "sender_var": sender_var})

        self._chat_rows_frame.update_idletasks()
        self._chat_canvas.configure(scrollregion=self._chat_canvas.bbox("all"))

    def _chat_add_message(self) -> None:
        prev = self._chat_messages[-1]["sender"] if self._chat_messages else "them"
        self._chat_messages.append({"sender": "me" if prev == "them" else "them", "text": ""})
        self._rebuild_chat_rows()
        self._safe_refresh()
        if self._chat_row_widgets:
            self._chat_row_widgets[-1]["text"].focus_set()
            self._chat_canvas.yview_moveto(1.0)

    def _chat_remove_message(self, idx: int) -> None:
        if 0 <= idx < len(self._chat_messages):
            del self._chat_messages[idx]
            self._rebuild_chat_rows()
            self._safe_refresh()

    def _chat_move_message(self, idx: int, delta: int) -> None:
        new_idx = idx + delta
        if 0 <= new_idx < len(self._chat_messages):
            self._chat_messages[idx], self._chat_messages[new_idx] = (
                self._chat_messages[new_idx], self._chat_messages[idx])
            self._rebuild_chat_rows()
            self._safe_refresh()

    def _chat_set_sender(self, idx: int, sender: str) -> None:
        if 0 <= idx < len(self._chat_messages):
            self._chat_messages[idx]["sender"] = sender
            self._safe_refresh()

    def _chat_on_text_change(self, idx: int, widget: tk.Text) -> None:
        if 0 <= idx < len(self._chat_messages):
            self._chat_messages[idx]["text"] = widget.get("1.0", "end-1c")
        self._on_text_keyrelease()

    def _toggle_chat_bubble_color(self) -> None:
        new = "green" if self._chat_bubble_var.get() == "blue" else "blue"
        self._chat_bubble_var.set(new)
        self._chat_color_btn.config(text="SMS Green" if new == "green" else "iMessage Blue")
        self._safe_refresh()

    def _build_xchange_tab(self, f: ttk.Frame) -> None:
        f.columnconfigure(1, weight=1)
        r = self._panel_section(f, 0, "Title", first=True)
        ttk.Label(f, text="Title Text:").grid(row=r, column=0, sticky="nw", pady=4)
        self._header_text_box = tk.Text(f, width=18, height=3, wrap="word",
                                        relief="solid", bd=1, padx=3, pady=3,
                                        undo=True, autoseparators=True, maxundo=-1)
        self._header_text_box.grid(row=r, column=1, sticky="ew", padx=6, pady=(2, 8))
        self._header_text_box.insert("1.0", "")
        self._header_text_box.bind("<KeyRelease>", lambda _: self._on_text_keyrelease())
        r += 1

        r = self._panel_section(f, r, "Style")
        ttk.Label(f, text="Header Font:").grid(row=r, column=0, sticky="w", pady=4)
        header_font_combo = ttk.Combobox(f, textvariable=self._header_font_var,
                                         values=_font_list(), width=16)
        header_font_combo.grid(row=r, column=1, sticky="ew", padx=6)
        self._setup_font_autocomplete(header_font_combo)
        r += 1

        ttk.Label(f, text="Header Size:").grid(row=r, column=0, sticky="w", pady=4)
        ttk.Spinbox(f, from_=4, to=144, increment=0.5, textvariable=self._header_size_var,
                    width=7).grid(row=r, column=1, sticky="w", padx=6)
        r += 1
        ttk.Checkbutton(f, text="Scale title & tagline with image",
                        variable=self._scale_overlays_var).grid(
            row=r, column=0, columnspan=2, sticky="w", pady=(2, 4))
        r += 1
        self._auto_contrast_check(f, r)
        r += 1


    def _build_footer_tab(self, f: ttk.Frame) -> None:
        f.columnconfigure(1, weight=1)
        r = 0

        ttk.Checkbutton(f, text="Enable Footer", variable=self._footer_enabled,
                        command=self._on_footer_toggle).grid(
            row=r, column=0, columnspan=2, sticky="w", pady=(0, 8))
        r += 1

        r = self._panel_section(f, r, "Text", first=True)
        ttk.Label(f, text="Footer Text:").grid(row=r, column=0, sticky="nw", pady=4)
        self._footer_text_box = tk.Text(f, width=18, height=3, wrap="word",
                                        relief="solid", bd=1, padx=3, pady=3,
                                        undo=True, autoseparators=True, maxundo=-1)
        self._footer_text_box.grid(row=r, column=1, sticky="ew", padx=6, pady=(2, 8))
        self._footer_text_box.insert("1.0", "")
        self._footer_text_box.bind("<KeyRelease>", lambda _: self._on_text_keyrelease())
        r += 1

        r = self._panel_section(f, r, "Style")
        ttk.Label(f, text="Footer Font:").grid(row=r, column=0, sticky="w", pady=4)
        footer_font_combo = ttk.Combobox(f, textvariable=self._footer_font_var,
                                         values=_font_list(), width=16)
        footer_font_combo.grid(row=r, column=1, sticky="ew", padx=6)
        self._setup_font_autocomplete(footer_font_combo)
        r += 1

        ttk.Label(f, text="Footer Size:").grid(row=r, column=0, sticky="w", pady=4)
        ttk.Spinbox(f, from_=4, to=72, increment=0.5, textvariable=self._footer_size_var,
                    width=7).grid(row=r, column=1, sticky="w", padx=6)
        r += 1
        ttk.Checkbutton(f, text="Scale title & tagline with image",
                        variable=self._scale_overlays_var).grid(
            row=r, column=0, columnspan=2, sticky="w", pady=(2, 4))
        r += 1
        self._auto_contrast_check(f, r)
        r += 1

    def _auto_contrast_check(self, f: ttk.Frame, r: int) -> None:
        tooltip(ttk.Checkbutton(f, text="Auto-contrast over busy images",
                                variable=self._auto_contrast_var),
                "Outline the title and tagline automatically where the picture\n"
                "behind them is busy or close to the text color\n"
                "(only when Stroke Width is 0)").grid(
            row=r, column=0, columnspan=2, sticky="w", pady=(0, 4))


    def _build_watermark_tab(self, f: ttk.Frame) -> None:
        f.columnconfigure(1, weight=1)
        r = self._panel_section(f, 0, "Picture", first=True)
        ttk.Button(f, text="Load Watermark Image…",
                   command=self._load_watermark).grid(
            row=r, column=0, columnspan=2, sticky="w", pady=(0, 6))
        r += 1

        self._wm_label = ttk.Label(f, text="None", foreground="#888", wraplength=220)
        self._wm_label.grid(row=r, column=0, columnspan=2, sticky="w", pady=(0, 6))
        r += 1

        ttk.Button(f, text="Clear", command=self._clear_watermark).grid(
            row=r, column=0, sticky="w", pady=(0, 10))
        r += 1

        # Only relevant when the footer is off — with the footer on, watermark
        # height stays tied to 2x footer size. Visibility kept in sync by
        # _update_watermark_height_visibility() (called from _on_footer_toggle
        # and _on_format_change).
        self._wm_height_label = ttk.Label(f, text="Watermark Height (px):")
        self._wm_height_label.grid(row=r, column=0, sticky="w", pady=(6, 4))
        self._wm_height_spin = ttk.Frame(f)
        ttk.Spinbox(self._wm_height_spin, from_=1, to=2000,
                    textvariable=self._watermark_height_var, width=7).pack(side="left")
        ttk.Checkbutton(self._wm_height_spin, text="Auto",
                        variable=self._wm_auto_var).pack(side="left", padx=(6, 0))
        self._wm_height_spin.grid(row=r, column=1, sticky="w", padx=6, pady=(6, 4))
        r += 1

        ttk.Label(f, text="Position:").grid(row=r, column=0, sticky="w", pady=4)
        ttk.Combobox(f, textvariable=self._wm_pos_var, state="readonly", width=14,
                     values=[label for label, _code in _WM_POSITIONS]).grid(
            row=r, column=1, sticky="w", padx=6)
        r += 1
        ttk.Label(f, text="Opacity:").grid(row=r, column=0, sticky="w", pady=4)
        op_row = ttk.Frame(f)
        op_row.grid(row=r, column=1, sticky="ew", padx=6)
        op_lbl = ttk.Label(op_row, width=5, text=f"{self._wm_opacity_var.get()}%",
                           font=themes.data_font(self.root))
        ttk.Scale(op_row, from_=10, to=100, orient="horizontal",
                  variable=self._wm_opacity_var,
                  command=lambda v: self._wm_opacity_var.set(int(float(v)))).pack(
            side="left", fill="x", expand=True)
        op_lbl.pack(side="left", padx=(6, 0))
        self._wm_opacity_var.trace_add("write", lambda *_: op_lbl.config(
            text=f"{int(self._safe_float(self._wm_opacity_var))}%"))
        r += 1

        # Text watermark — a signature like "@yourname", with or without an image.
        r = self._panel_section(f, r, "Text")
        ttk.Label(f, text="Text:").grid(row=r, column=0, sticky="w", pady=4)
        tooltip(ttk.Entry(f, textvariable=self._wm_text_var, width=22),
                "A text watermark such as @yourname — shown beside the image\n"
                "watermark, or on its own").grid(row=r, column=1, sticky="ew", padx=6)
        r += 1
        ttk.Label(f, text="Text font:").grid(row=r, column=0, sticky="w", pady=4)
        row = ttk.Frame(f)
        row.grid(row=r, column=1, sticky="ew", padx=6)
        font_combo = ttk.Combobox(row, textvariable=self._wm_text_font_var, values=_font_list(),
                                  width=16)
        font_combo.pack(side="left", fill="x", expand=True)
        for ev in ("<<ComboboxSelected>>", "<Return>", "<FocusOut>"):
            font_combo.bind(ev, lambda _e: self._safe_refresh())
        self._wm_text_color_btn = tk.Button(row, width=3, relief="groove",
                                            bg=self._wm_text_color,
                                            command=self._pick_wm_text_color)
        self._wm_text_color_btn.pack(side="left", padx=(6, 0))
        r += 1

    def _pick_wm_text_color(self) -> None:
        picked = colorchooser.askcolor(color=self._wm_text_color, title="Watermark text color")[1]
        if picked:
            self._wm_text_color = picked
            self._wm_text_color_btn.config(bg=picked)
            self._safe_refresh(debounce_ms=0)

    # ------------------------------------------------------------------
    # Text boxes — Photoshop-style text placed on the picture
    # ------------------------------------------------------------------

    def _build_text_boxes_tab(self, f: ttk.Frame) -> None:
        f.columnconfigure(1, weight=1)
        top = ttk.Frame(f)
        top.grid(row=0, column=0, columnspan=2, sticky="ew")
        top.columnconfigure(0, weight=1)
        self._tb_list = tk.Listbox(top, height=4, exportselection=False, activestyle="none")
        self._tb_list.grid(row=0, column=0, rowspan=2, sticky="nsew")
        self._tb_list.bind("<<ListboxSelect>>", lambda _e: self._tb_on_list_select())
        btns = ttk.Frame(top)
        btns.grid(row=0, column=1, sticky="n", padx=(6, 0))
        for i, (label, cmd, tip) in enumerate((
                ("＋ Add", self._tb_add, "Add a text box (or double-click the picture)"),
                ("Duplicate", self._tb_duplicate, "Copy the selected box (Ctrl+D)"),
                ("Delete", self._tb_delete, "Delete the selected box (Delete key)"))):
            tooltip(ttk.Button(btns, text=label, width=10, command=cmd), tip).grid(
                row=i, column=0, sticky="ew", pady=1)
        order = ttk.Frame(btns)
        order.grid(row=3, column=0, sticky="ew", pady=1)
        for text, cmd, tip in (("⤒", self._tb_to_front, "Bring to front (Ctrl+Shift+])"),
                               ("▲", lambda: self._tb_reorder(1), "Bring forward (Ctrl+])"),
                               ("▼", lambda: self._tb_reorder(-1), "Send backward (Ctrl+[)"),
                               ("⤓", self._tb_to_back, "Send to back (Ctrl+Shift+[)")):
            tooltip(ttk.Button(order, text=text, width=2, style="Small.TButton", command=cmd),
                    tip).pack(side="left", expand=True, fill="x")
        history = ttk.Frame(btns)
        history.grid(row=4, column=0, sticky="ew", pady=1)
        tooltip(ttk.Button(history, text="↶", width=4, command=self._tb_undo),
                "Undo a box change (Ctrl+Z on the preview)").pack(side="left", expand=True,
                                                                 fill="x")
        tooltip(ttk.Button(history, text="↷", width=4, command=self._tb_redo),
                "Redo (Ctrl+Y on the preview)").pack(side="left", expand=True, fill="x")
        tooltip(ttk.Button(btns, text="Off faces", width=10, command=self._tb_move_off_faces),
                "Move the selected box up or down so it doesn't cover a face\n"
                "(new boxes do this by themselves)").grid(row=5, column=0, sticky="ew", pady=1)

        self._tb_text = tk.Text(f, height=4, width=22, wrap="word", relief="solid", bd=1,
                                padx=4, pady=4, undo=True)
        self._tb_text.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 6))
        self._tb_text.bind("<KeyRelease>", lambda _e: self._tb_set(
            "text", self._tb_text.get("1.0", "end-1c"), debounce_ms=250))
        self._tb_placeholder = Placeholder(self._tb_text, "Select or add a text box…")

        self._tb_vars: dict = {
            "font": tk.StringVar(value="Arial"), "size": tk.DoubleVar(value=28),
            "bold": tk.BooleanVar(value=False), "align": tk.StringVar(value="center"),
            "outline": tk.DoubleVar(value=2), "bg_on": tk.BooleanVar(value=False),
            "bg_opacity": tk.IntVar(value=85), "padding": tk.IntVar(value=8),
            "shadow": tk.BooleanVar(value=False), "w": tk.IntVar(value=84),
            "shape": tk.StringVar(value="Box"), "angle": tk.DoubleVar(value=0),
            "grad_on": tk.BooleanVar(value=False), "border": tk.DoubleVar(value=3),
        }
        v = self._tb_vars
        r = 2
        row = ttk.Frame(f)
        row.grid(row=r, column=0, columnspan=2, sticky="ew", pady=3)
        ttk.Label(row, text="Style:").pack(side="left")
        self._tb_style_var = tk.StringVar()
        self._tb_style_combo = tooltip(
            ttk.Combobox(row, textvariable=self._tb_style_var, state="readonly", width=16),
            "Pick a saved style to give the selected box that look\n"
            "(font, colors, outline, box or bubble). Its text and place stay.")
        self._tb_style_combo.pack(side="left", padx=(4, 4), fill="x", expand=True)
        self._tb_style_combo.bind("<<ComboboxSelected>>",
                                  lambda _e: self._tb_apply_saved_style(self._tb_style_var.get()))
        tooltip(ttk.Button(row, text="Save…", style="Small.TButton",
                           command=self._tb_save_style),
                "Save the selected box's look as a named style").pack(side="left")
        tooltip(ttk.Button(row, text="✕", width=2, style="Small.TButton",
                           command=self._tb_delete_style),
                "Delete the chosen style").pack(side="left", padx=(2, 0))
        self._tb_refresh_styles()
        r += 1
        row = ttk.Frame(f)
        row.grid(row=r, column=0, columnspan=2, sticky="w", pady=3)
        ttk.Label(row, text="Shape:").pack(side="left")
        ttk.Combobox(row, textvariable=v["shape"], state="readonly", width=13,
                     values=list(self._TB_SHAPE_LABELS.values())).pack(side="left", padx=(4, 10))
        ttk.Label(row, text="Rotate:").pack(side="left")
        self._tb_angle_spin = tooltip(ttk.Spinbox(row, from_=-180, to=180, increment=1, width=5,
                                                  textvariable=v["angle"]),
                                      "Degrees (plain boxes)")
        self._tb_angle_spin.pack(side="left", padx=(4, 0))
        ttk.Label(row, text="°").pack(side="left")
        r += 1
        ttk.Label(f, text="Font:").grid(row=r, column=0, sticky="w", pady=3)
        font_combo = ttk.Combobox(f, textvariable=v["font"], values=_font_list(), width=18)
        font_combo.grid(row=r, column=1, sticky="ew", padx=6)
        for ev in ("<<ComboboxSelected>>", "<Return>", "<FocusOut>"):
            font_combo.bind(ev, lambda _e: self._tb_set("font", v["font"].get()))
        r += 1
        row = ttk.Frame(f)
        row.grid(row=r, column=0, columnspan=2, sticky="w", pady=3)
        ttk.Label(row, text="Size:").pack(side="left")
        ttk.Spinbox(row, from_=4, to=400, increment=1, width=5,
                    textvariable=v["size"]).pack(side="left", padx=(4, 10))
        ttk.Checkbutton(row, text="Bold", variable=v["bold"]).pack(side="left")
        ttk.Label(row, text="Color:").pack(side="left", padx=(10, 4))
        self._tb_color_btn = tk.Button(row, width=3, relief="groove",
                                       command=lambda: self._tb_pick_color("color"))
        self._tb_color_btn.pack(side="left")
        tooltip(ttk.Checkbutton(row, text="→", variable=v["grad_on"]),
                "Gradient: the text fades to a second color, top to bottom").pack(
            side="left", padx=(6, 2))
        self._tb_color2_btn = tk.Button(row, width=3, relief="groove",
                                        command=lambda: self._tb_pick_color("color2"))
        self._tb_color2_btn.pack(side="left")
        r += 1
        row = ttk.Frame(f)
        row.grid(row=r, column=0, columnspan=2, sticky="w", pady=3)
        ttk.Label(row, text="Align:").pack(side="left")
        for label, value, tip in (("←", "left", "Align left"), ("↔", "center", "Center"),
                                  ("→", "right", "Align right")):
            tooltip(ttk.Radiobutton(row, text=label, variable=v["align"], value=value),
                    tip).pack(side="left", padx=2)
        r += 1
        row = ttk.Frame(f)
        row.grid(row=r, column=0, columnspan=2, sticky="w", pady=3)
        ttk.Label(row, text="Outline:").pack(side="left")
        ttk.Spinbox(row, from_=0, to=40, increment=1, width=4,
                    textvariable=v["outline"]).pack(side="left", padx=(4, 4))
        self._tb_outline_btn = tk.Button(row, width=3, relief="groove",
                                         command=lambda: self._tb_pick_color("outline_color"))
        self._tb_outline_btn.pack(side="left")
        ttk.Checkbutton(row, text="Shadow", variable=v["shadow"]).pack(side="left", padx=(10, 0))
        r += 1
        row = ttk.Frame(f)
        row.grid(row=r, column=0, columnspan=2, sticky="w", pady=3)
        self._tb_bg_check = ttk.Checkbutton(row, text="Box behind text", variable=v["bg_on"])
        self._tb_bg_check.pack(side="left")
        self._tb_bg_btn = tk.Button(row, width=3, relief="groove",
                                    command=lambda: self._tb_pick_color("bg"))
        self._tb_bg_btn.pack(side="left", padx=(4, 10))
        ttk.Label(row, text="Border:").pack(side="left")
        tooltip(ttk.Spinbox(row, from_=0, to=20, increment=1, width=3, textvariable=v["border"]),
                "Bubble border width").pack(side="left", padx=(4, 4))
        self._tb_border_btn = tk.Button(row, width=3, relief="groove",
                                        command=lambda: self._tb_pick_color("border_color"))
        self._tb_border_btn.pack(side="left")
        r += 1
        row = ttk.Frame(f)
        row.grid(row=r, column=0, columnspan=2, sticky="ew", pady=3)
        ttk.Label(row, text="Box opacity:").pack(side="left")
        tooltip(ttk.Scale(row, from_=5, to=100, orient="horizontal", variable=v["bg_opacity"],
                          command=lambda _v: v["bg_opacity"].set(round(float(_v)))),
                "How solid the box behind the text is — lower lets the picture show through"
                ).pack(side="left", fill="x", expand=True, padx=4)
        opacity_lbl = ttk.Label(row, width=5, text="85%")
        opacity_lbl.pack(side="left")
        v["bg_opacity"].trace_add("write", lambda *_a: opacity_lbl.config(
            text=f"{self._safe_float(v['bg_opacity']):.0f}%"))
        r += 1
        row = ttk.Frame(f)
        row.grid(row=r, column=0, columnspan=2, sticky="ew", pady=3)
        ttk.Label(row, text="Width:").pack(side="left")
        ttk.Scale(row, from_=5, to=100, orient="horizontal", variable=v["w"]).pack(
            side="left", fill="x", expand=True, padx=4)
        ttk.Label(row, text="Padding:").pack(side="left", padx=(6, 0))
        ttk.Spinbox(row, from_=0, to=100, width=4, textvariable=v["padding"]).pack(
            side="left", padx=(4, 0))
        r += 1
        ttk.Label(f, text="On the preview: drag to move (it snaps into line; hold Alt not "
                          "to) · arrow keys nudge 1 pixel (Shift = 10) · right edge = width · "
                          "corner = text size · round handle = bubble tail · double-click to "
                          "add · right-click for more", wraplength=320, justify="left",
                  style="Muted.TLabel").grid(row=r, column=0, columnspan=2, sticky="w",
                                             pady=(8, 0))
        self._tb_default_bg: Optional[str] = None   # the last box color picked
        self._tb_undo_stack: list = []
        self._tb_redo_stack: list = []
        self._tb_undo_mark: Optional[tuple] = None
        for key in ("size", "bold", "align", "outline", "bg_on", "bg_opacity", "padding",
                    "shadow", "w", "shape", "angle", "grad_on", "border"):
            v[key].trace_add("write", lambda *_a, k=key: self._tb_on_var(k))
        self._tb_refresh_panel()

    _TB_SHAPE_LABELS = {"box": "Box", "speech": "Speech bubble", "thought": "Thought bubble"}

    def _tb_on_var(self, key: str) -> None:
        if self._tb_loading or self._tb_sel is None:
            return
        try:
            value = self._tb_vars[key].get()
        except (tk.TclError, ValueError):
            return   # mid-typing
        box = self._text_boxes[self._tb_sel]
        if key == "shape":
            code = {lbl: c for c, lbl in self._TB_SHAPE_LABELS.items()}.get(value, "box")
            if code == _tb(box)["shape"]:
                return
            self._tb_push_undo()
            box["shape"] = code
            if code != "box":
                # A bubble reads as one: solid fill, dark text, no outline.
                b = _tb(box)
                box["bg"] = b["bg"] or "#ffffff"
                box["bg_opacity"] = 1.0
                r, g, bl = _hex_to_rgb(b["color"])
                fr, fg, fb = _hex_to_rgb(box["bg"])
                if abs((0.299 * r + 0.587 * g + 0.114 * bl) - (0.299 * fr + 0.587 * fg
                                                                + 0.114 * fb)) < 100:
                    box["color"] = "#111111"
                box["outline"] = 0
                box["angle"] = 0.0
            self._tb_refresh_panel()
            self._safe_refresh(debounce_ms=0)
            return
        if key == "grad_on":
            b = _tb(box)
            self._tb_set("color2", (b["color2"] or "#7a2cff") if value else "")
            self._tb_refresh_panel()
            return
        if key == "bg_on":
            if value:
                bg = box.get("bg") or self._tb_default_bg
                if bg is None:   # nothing picked yet: contrast with the text
                    r, g, b = _hex_to_rgb(_tb(box)["color"])
                    bg = "#000000" if 0.299 * r + 0.587 * g + 0.114 * b >= 128 else "#ffffff"
                self._tb_set("bg", bg)
            else:
                self._tb_set("bg", "")
            self._tb_refresh_panel()
            return
        if key == "bg_opacity":
            value = max(0.05, min(1.0, float(value) / 100))
        elif key == "w":
            value = max(0.05, min(1.0, float(value) / 100))
        self._tb_set(key, value)

    def _tb_set(self, key: str, value, debounce_ms: int = 0) -> None:
        """Change the selected box and redraw."""
        if self._tb_loading or self._tb_sel is None or self._tb_sel >= len(self._text_boxes):
            return
        box = self._text_boxes[self._tb_sel]
        if box.get(key) == value:
            return
        self._tb_push_undo(coalesce=(self._tb_sel, key))
        box[key] = value
        if key == "bg" and value:
            self._tb_default_bg = value
        if key == "text":
            self._tb_update_list()
        self._safe_refresh(debounce_ms=debounce_ms)

    def _tb_pick_color(self, key: str) -> None:
        if self._tb_sel is None:
            return
        box = _tb(self._text_boxes[self._tb_sel])
        current = box[key] or self._tb_default_bg or "#ffffff"
        if key == "color2" and not box["color2"]:
            current = "#7a2cff"
        picked = colorchooser.askcolor(color=current, title="Choose a color")[1]
        if not picked:
            return
        self._tb_set(key, picked)
        self._tb_refresh_panel()

    def _tb_update_list(self) -> None:
        lb = self._tb_list
        lb.delete(0, "end")
        for i, b in enumerate(self._text_boxes):
            first = (str(b.get("text", "")).strip().splitlines() or ["(empty)"])[0]
            lb.insert("end", f"{i + 1}.  {first[:40]}")
        if self._tb_sel is not None and self._tb_sel < len(self._text_boxes):
            lb.selection_set(self._tb_sel)
            lb.see(self._tb_sel)

    def _tb_refresh_panel(self) -> None:
        """Show the selected box's settings in the Text tab."""
        self._tb_update_list()
        sel = self._tb_sel
        has = sel is not None and sel < len(self._text_boxes)
        b = _tb(self._text_boxes[sel]) if has else _tb({})
        self._tb_loading = True
        try:
            if self._tb_text.get("1.0", "end-1c") != (b["text"] if has else ""):
                self._tb_text.delete("1.0", "end")
                if has:
                    self._tb_text.insert("1.0", b["text"])
                self._tb_text.edit_reset()
            v = self._tb_vars
            v["font"].set(b["font"])
            v["size"].set(round(float(b["size"]), 2))
            v["bold"].set(bool(b["bold"]))
            v["align"].set(b["align"])
            v["outline"].set(float(b["outline"]))
            v["bg_on"].set(bool(b["bg"]))
            v["bg_opacity"].set(round(float(b["bg_opacity"]) * 100))
            v["padding"].set(int(b["padding"]))
            v["shadow"].set(bool(b["shadow"]))
            v["w"].set(round(float(b["w"]) * 100))
            v["shape"].set(self._TB_SHAPE_LABELS.get(b["shape"], "Box"))
            v["angle"].set(round(float(b["angle"] or 0), 1))
            v["grad_on"].set(bool(b["color2"]))
            v["border"].set(float(b["border"]))
        finally:
            self._tb_loading = False
        bubble = b["shape"] != "box"
        self._tb_color_btn.config(bg=b["color"])
        self._tb_color2_btn.config(bg=b["color2"] or "#7a2cff")
        self._tb_outline_btn.config(bg=b["outline_color"])
        self._tb_bg_btn.config(bg=b["bg"] or self._tb_default_bg or "#000000")
        self._tb_border_btn.config(bg=b["border_color"])
        self._tb_bg_check.config(text="Bubble color" if bubble else "Box behind text")
        self._tb_angle_spin.config(state="disabled" if bubble else "normal")
        self._tb_placeholder.update()

    # Undo/redo for text boxes: snapshots of the whole list, taken before a
    # change. Quick repeats of the same change (typing, a slider, a drag)
    # are one step.
    def _tb_push_undo(self, coalesce: Optional[tuple] = None) -> None:
        now = time.monotonic()
        mark = self._tb_undo_mark
        if coalesce is not None and mark and mark[0] == coalesce and now - mark[1] < 1.2:
            self._tb_undo_mark = (coalesce, now)
            return
        self._tb_undo_mark = (coalesce, now)
        snap = json.dumps(self._text_boxes)
        if self._tb_undo_stack and self._tb_undo_stack[-1][0] == snap:
            return    # e.g. a click on a box that didn't move it
        self._tb_undo_stack.append((snap, self._tb_sel))
        del self._tb_undo_stack[:-100]
        self._tb_redo_stack.clear()

    def _tb_restore(self, src: list, dst: list) -> None:
        if not src:
            return
        dst.append((json.dumps(self._text_boxes), self._tb_sel))
        boxes, sel = src.pop()
        self._text_boxes = json.loads(boxes)
        self._tb_undo_mark = None
        self._tb_select(sel if sel is not None and sel < len(self._text_boxes) else
                        (0 if self._text_boxes else None))
        self._safe_refresh(debounce_ms=0)

    def _tb_undo(self, _event=None) -> Optional[str]:
        if not self._overlay_mode():
            return None             # not text boxes: the style undo (bind_all) has it
        self._tb_restore(self._tb_undo_stack, self._tb_redo_stack)
        return "break"

    def _tb_redo(self, _event=None) -> Optional[str]:
        if not self._overlay_mode():
            return None
        self._tb_restore(self._tb_redo_stack, self._tb_undo_stack)
        return "break"

    def _tb_select(self, idx: Optional[int]) -> None:
        self._tb_sel = idx if idx is not None and 0 <= idx < len(self._text_boxes) else None
        self._tb_refresh_panel()
        self._tb_draw_selection()

    def _tb_on_list_select(self) -> None:
        cur = self._tb_list.curselection()
        if cur:
            self._tb_select(cur[0])

    def _tb_new_box(self, x: Optional[float] = None, y: Optional[float] = None) -> dict:
        """A new box styled like the selected one (or the format's first)."""
        if self._tb_sel is not None:
            style = dict(self._text_boxes[self._tb_sel])
        else:
            style = dict((self._formats.get(self._format_var.get(), {}).get("text_boxes")
                          or [{}])[0])
        if self._frames and self._tb_sel is None:
            style["size"] = max(float(style.get("size", 28)), self._tb_start_size())
        style["text"] = "Your text here"
        w = float(style.get("w", _TB_DEFAULT["w"]))
        if x is not None:
            style["x"] = max(0.0, min(1.0 - w, x - w / 2)) if w < 1 else 0.0
        if y is not None:
            style["y"] = max(0.0, min(0.95, y))
        else:
            if self._tb_sel is not None:
                style["y"] = min(0.9, float(style.get("y", 0.5)) + 0.08)
            self._tb_off_faces(style)   # not placed by hand: keep clear of faces
        return style

    def _faces(self, framed: bool = True) -> Optional[list]:
        """Faces on the picture — as shown (zoomed, paired with a before
        picture) when framed, else in the opened image itself — as fraction
        boxes, largest first. None if there's no picture or no detector."""
        if not self._frames:
            return None
        frame = self._frames[0]
        zoom = max(1.0, self._safe_float(self._zoom_var))
        pan = (self._safe_float(self._pan_x_var), self._safe_float(self._pan_y_var))
        before = self._before_path if (framed and self._ba_on_var.get()) else ""
        ba_layout = "stacked" if self._ba_layout_var.get() == "Stacked" else "side"
        key = (id(frame), framed, zoom if framed else 1.0, pan if framed else (0, 0), before,
               ba_layout, _before_mtime(before))
        cache = getattr(self, "_face_cache", None)
        if cache and cache[0] == key:
            return cache[1]
        img = frame
        if framed:
            img = _apply_zoom(frame, zoom, pan[0], pan[1], Image.BILINEAR)
            if before and key[-1] is not None:
                img = _ba_combine(before, key[-1], img, _ba_frame_size(*img.size, ba_layout),
                                  ba_layout, (0, 0, 0), Image.BILINEAR)[0]
        try:
            faces = web_lookup.find_faces(img)
        except Exception:
            log.exception("FACE_DETECT_ERROR")
            faces = None
        self._face_cache = (key, faces, img.size)
        return faces

    def _ai_picture_key(self) -> Optional[tuple]:
        """Identifies the picture as framed, so a description is reused
        only while it still matches what's shown."""
        if not self._frames:
            return None
        return (getattr(self, "_source_path", None), id(self._frames[0]),
                round(self._safe_float(self._zoom_var), 3),
                round(self._safe_float(self._pan_x_var), 3),
                round(self._safe_float(self._pan_y_var), 3))

    def _ai_picture(self) -> Image.Image:
        """The picture as framed (zoom and pan applied) for the AI to look at."""
        zoom = max(1.0, self._safe_float(self._zoom_var))
        return _apply_zoom(self._frames[0], zoom, self._safe_float(self._pan_x_var),
                           self._safe_float(self._pan_y_var), Image.BILINEAR)

    def _tb_off_faces(self, box: dict) -> dict:
        """Move a box (in place) up or down so it doesn't cover a face."""
        faces = self._faces()
        if not faces:
            return box
        fw, fh = self._face_cache[2]
        b = _tb(box)
        g = _tb_layout(b, fw, fh, 1.0, self._markup_var.get())
        box["y"] = round(_place_off_faces((float(b["x"]), float(b["y"]), g["w"] / fw,
                                           g["h"] / fh), faces), 4)
        return box

    def _tb_move_off_faces(self) -> None:
        if self._tb_sel is None:
            return
        faces = self._faces()
        if faces is None:
            self._toast("Move off faces", "Face detection isn't available.")
            return
        if not faces:
            self._status.config(text="No faces found in the picture.")
            return
        self._tb_push_undo()
        self._tb_off_faces(self._text_boxes[self._tb_sel])
        self._tb_refresh_panel()
        self._safe_refresh(debounce_ms=0)

    def _zoom_to_face(self) -> None:
        faces = self._faces(framed=False)
        if faces is None:
            self._toast("Zoom to face", "Open a picture first." if not self._frames
                        else "Face detection isn't available.")
            return
        if not faces:
            self._toast("Zoom to face", "No face was found in this picture.")
            return
        zoom, px, py = _zoom_to_face(faces[0])
        self._zoom_var.set(zoom)
        self._pan_x_var.set(px)
        self._pan_y_var.set(py)

    def _tb_start_size(self) -> float:
        """A first text size that reads well on this picture: about 1/20 of
        its height."""
        return float(max(12, round(self._frames[0].size[1] * 0.05))) if self._frames else 28.0

    def _tb_add(self, x: Optional[float] = None, y: Optional[float] = None) -> None:
        self._tb_push_undo()
        self._text_boxes.append(self._tb_new_box(x, y))
        self._tb_select(len(self._text_boxes) - 1)
        self._tb_text.focus_set()
        self._tb_text.tag_add("sel", "1.0", "end-1c")
        self._safe_refresh(debounce_ms=0)

    def _tb_duplicate(self) -> None:
        if self._tb_sel is None:
            return
        self._tb_push_undo()
        box = dict(self._text_boxes[self._tb_sel])
        box["x"] = min(0.95, float(box.get("x", 0)) + 0.03)
        box["y"] = min(0.95, float(box.get("y", 0)) + 0.03)
        self._text_boxes.append(box)
        self._tb_select(len(self._text_boxes) - 1)
        self._safe_refresh(debounce_ms=0)

    def _tb_delete(self) -> None:
        if self._tb_sel is None:
            return
        self._tb_push_undo()
        del self._text_boxes[self._tb_sel]
        self._tb_select(min(self._tb_sel, len(self._text_boxes) - 1)
                        if self._text_boxes else None)
        self._safe_refresh(debounce_ms=0)

    def _tb_reorder(self, delta: int) -> None:
        i = self._tb_sel
        if i is None or not 0 <= i + delta < len(self._text_boxes):
            return
        self._tb_push_undo()
        boxes = self._text_boxes
        boxes[i], boxes[i + delta] = boxes[i + delta], boxes[i]
        self._tb_select(i + delta)
        self._safe_refresh(debounce_ms=0)

    # Saved box styles, kept in recent.json ("tb_styles": {name: style}).
    @staticmethod
    def _tb_styles() -> dict:
        styles = recent_store.get_setting("tb_styles", {}) or {}
        return styles if isinstance(styles, dict) else {}

    def _tb_refresh_styles(self) -> None:
        names = sorted(self._tb_styles(), key=str.lower)
        self._tb_style_combo.config(values=names)
        if self._tb_style_var.get() not in names:
            self._tb_style_var.set("")

    def _tb_pic_h(self) -> Optional[int]:
        return self._frames[0].size[1] if self._frames else None

    def _tb_apply_saved_style(self, name: str) -> None:
        style = self._tb_styles().get(name)
        if style is None:
            return
        if self._tb_sel is None:
            self._status.config(text="Select a text box first, then pick the style.")
            return
        self._tb_push_undo()
        _tb_apply_style(self._text_boxes[self._tb_sel], style, self._tb_pic_h())
        self._tb_style_var.set(name)
        self._tb_refresh_panel()
        self._safe_refresh(debounce_ms=0)
        self._status.config(text=f"Applied the \"{name}\" style.")

    def _tb_save_style(self) -> None:
        if self._tb_sel is None:
            self._toast("Save style", "Select the text box whose look you want to "
                                      "save first.")
            return
        name = simpledialog.askstring(
            "Save style", "Name this style (e.g. the character who speaks this way):",
            initialvalue=self._tb_style_var.get(), parent=self.root)
        name = (name or "").strip()[:40]
        if not name:
            return
        styles = dict(self._tb_styles())
        if name in styles and not messagebox.askyesno(
                "Save style", f"Replace the saved \"{name}\" style?"):
            return
        styles[name] = _tb_style_of(self._text_boxes[self._tb_sel], self._tb_pic_h())
        recent_store.set_setting("tb_styles", styles)
        self._tb_refresh_styles()
        self._tb_style_var.set(name)
        self._status.config(text=f"Saved the \"{name}\" style.")
        self._toast(f"Saved the \"{name}\" style")

    def _tb_delete_style(self) -> None:
        name = self._tb_style_var.get()
        styles = dict(self._tb_styles())
        if name not in styles:
            self._status.config(text="Choose a style to delete first.")
            return
        if not messagebox.askyesno("Delete style", f"Delete the saved \"{name}\" style?"):
            return
        del styles[name]
        recent_store.set_setting("tb_styles", styles)
        self._tb_refresh_styles()

    def _tb_add_style_menu(self, menu: tk.Menu) -> None:
        """Apply style ▸ / Save style… entries for the box right-click menu."""
        styles = sorted(self._tb_styles(), key=str.lower)
        sub = tk.Menu(menu, tearoff=0)
        for name in styles:
            sub.add_command(label=name, command=lambda n=name: self._tb_apply_saved_style(n))
        menu.add_cascade(label="Apply style", menu=sub,
                         state="normal" if styles else "disabled")
        menu.add_command(label="Save style…", command=self._tb_save_style)

    def _tb_move_to(self, dest: int) -> None:
        """Move the selected box to position `dest` in the drawing order
        (0 = at the back, drawn first)."""
        i = self._tb_sel
        if i is None or i == dest:
            return
        self._tb_push_undo()
        self._text_boxes.insert(dest, self._text_boxes.pop(i))
        self._tb_select(dest)
        self._safe_refresh(debounce_ms=0)

    def _tb_to_front(self) -> None:
        self._tb_move_to(len(self._text_boxes) - 1)

    def _tb_to_back(self) -> None:
        self._tb_move_to(0)

    def _tb_copy(self) -> None:
        if self._tb_sel is not None:
            self._tb_clipboard = [json.loads(json.dumps(self._text_boxes[self._tb_sel]))]
            self._status.config(text="Text box copied — Ctrl+V pastes it, here or on "
                                     "another picture.")

    def _tb_paste(self) -> None:
        if not self._tb_clipboard or not self._overlay_mode():
            return
        self._tb_push_undo()
        taken = {(round(float(b.get("x", 0)), 3), round(float(b.get("y", 0)), 3))
                 for b in self._text_boxes}
        for src in self._tb_clipboard:
            box = json.loads(json.dumps(src))
            # Pasted on top of an existing box (the same picture): step it
            # down and right so the copy is visible.
            while (round(float(box.get("x", 0)), 3), round(float(box.get("y", 0)), 3)) in taken:
                box["x"] = min(0.95, float(box.get("x", 0)) + 0.03)
                box["y"] = min(0.95, float(box.get("y", 0)) + 0.03)
                if box["x"] >= 0.95 and box["y"] >= 0.95:
                    break
            self._text_boxes.append(box)
        self._tb_select(len(self._text_boxes) - 1)
        self._safe_refresh(debounce_ms=0)

    def _tb_context_menu(self, event) -> None:
        """Right-click on the preview in the Text Boxes format."""
        if not self._overlay_mode() or not self._cache:
            return
        self._canvas.focus_set()
        idx, _mode = self._tb_hit(event.x, event.y)
        menu = tk.Menu(self.root, tearoff=0)
        if idx is not None:
            self._tb_select(idx)
            n = len(self._text_boxes)
            menu.add_command(label="Duplicate", accelerator="Ctrl+D", command=self._tb_duplicate)
            menu.add_command(label="Copy", accelerator="Ctrl+C", command=self._tb_copy)
            menu.add_command(label="Paste", accelerator="Ctrl+V", command=self._tb_paste,
                             state="normal" if self._tb_clipboard else "disabled")
            menu.add_separator()
            for label, accel, cmd, ok in (
                    ("Bring to front", "Ctrl+Shift+]", self._tb_to_front, idx < n - 1),
                    ("Bring forward", "Ctrl+]", lambda: self._tb_reorder(1), idx < n - 1),
                    ("Send backward", "Ctrl+[", lambda: self._tb_reorder(-1), idx > 0),
                    ("Send to back", "Ctrl+Shift+[", self._tb_to_back, idx > 0)):
                menu.add_command(label=label, accelerator=accel, command=cmd,
                                 state="normal" if ok else "disabled")
            menu.add_separator()
            self._tb_add_style_menu(menu)
            menu.add_separator()
            menu.add_command(label="Delete", accelerator="Del", command=self._tb_delete)
        else:
            bbox = self._canvas.bbox("img")
            disp = self._preview_pil_img
            if bbox and disp is not None:
                fx = (event.x - bbox[0]) / disp.width
                fy = (event.y - bbox[1]) / disp.height
                if 0 <= fx <= 1 and 0 <= fy <= 1:
                    menu.add_command(label="Add text box here",
                                     command=lambda: self._tb_add(fx, fy))
            menu.add_command(label="Paste", accelerator="Ctrl+V", command=self._tb_paste,
                             state="normal" if self._tb_clipboard else "disabled")
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _overlay_mode(self) -> bool:
        return self._formats.get(self._format_var.get(), {}).get("layout") == "overlay"

    def _layout(self) -> str:
        """The layout in use: "overlay" for Text Boxes, else the Vertical
        switch decides between "vertical" and "horizontal"."""
        if self._overlay_mode():
            return "overlay"
        return "vertical" if self._vertical_var.get() else "horizontal"

    def _update_orientation_ui(self) -> None:
        """Labels and controls that depend on the panel being beside or below
        the picture; the switch itself hides for Text Boxes (no panel)."""
        if self._overlay_mode():
            self._orient_row.pack_forget()
        elif not self._orient_row.winfo_ismapped():
            self._orient_row.pack(fill="x", padx=8, pady=(0, 4), after=self._fmt_bar)
        if self._layout() == "vertical":
            self._cap_size_label.config(text="Caption Height:")
            self._dynamic_width_check.config(text="Dynamic Height (1.25× image height)")
        else:
            self._cap_size_label.config(text="Caption Width:")
            self._dynamic_width_check.config(text="Dynamic Width (1.25× image width)")
        self._update_side_visibility()

    def _on_orientation_change(self) -> None:
        recent_store.set_setting("vertical", bool(self._vertical_var.get()))
        self._update_orientation_ui()
        self._apply_dynamic_width()
        self._safe_refresh()

    def _update_overlay_mode(self) -> None:
        """Text Boxes format: swap the Caption tab for the Text tab, and
        start with the format's boxes (the caption becomes the first one's
        text) if there aren't any yet."""
        nb = self._nb
        self._flush_editor()
        self._update_view_buttons()
        if self._overlay_mode():
            if not self._text_boxes:
                boxes = [dict(b) for b in self._formats.get(self._format_var.get(), {})
                         .get("text_boxes") or [dict(_TB_DEFAULT)]]
                caption = self._text_box.get("1.0", "end-1c").strip()
                if caption and boxes:
                    boxes[0]["text"] = caption
                if self._frames:
                    for b in boxes:   # readable on this picture, whatever its size
                        b["size"] = max(float(b.get("size", 28)), self._tb_start_size())
                        self._tb_off_faces(b)
                self._text_boxes = boxes
                self._tb_sel = 0 if boxes else None
            nb.add(self._tb_tab)          # re-shows it where it was
            if str(nb.select()) == str(self._cap_tab):
                nb.select(self._tb_tab)
            nb.hide(self._cap_tab)
        else:
            nb.add(self._cap_tab)
            if str(nb.select()) == str(self._tb_tab):
                nb.select(self._cap_tab)
            nb.hide(self._tb_tab)
        self._tb_refresh_panel()
        self._tb_draw_selection()

    def _update_view_buttons(self) -> None:
        """Hide the Editor view button in the Text Boxes format (switching to
        Caption Builder if the Editor was showing), and bring both back after."""
        btns = getattr(self, "_view_btns", None)
        if not btns:
            return
        editor_btn = btns["editor"]
        views_built = getattr(self, "_builder_view", None) is not None and \
            getattr(self, "_editor_view", None) is not None
        if self._overlay_mode():
            if editor_btn.winfo_manager():
                editor_btn.pack_forget()
            if self._view_var.get() == "editor":
                self._view_before_overlay = "editor"
                self._view_var.set("builder")
                if views_built:
                    self._apply_view()
        else:
            if not editor_btn.winfo_manager():
                editor_btn.pack(side="left", padx=(0, 2), before=btns["builder"])
            if self._view_before_overlay == "editor":
                self._view_before_overlay = None
                self._view_var.set("editor")
                if views_built:
                    self._apply_view()

    # Preview interaction: hit-testing uses the same layout the renderer does,
    # computed at the exported size and scaled down to what's on screen.
    def _tb_screen_rects(self) -> list:
        """[(x0, y0, x1, y1)] of each box on the canvas, or [] if unknown."""
        if (not self._overlay_mode() or not self._text_boxes or not self._cache
                or getattr(self, "_preview_pil_img", None) is None):
            return []
        bbox = self._canvas.bbox("img")
        if not bbox:
            return []
        out_w, out_h = self._cache[0].size
        nat_w = self._frames[0].size[0] if self._frames else out_w
        if self._ba_on_var.get() and self._before_path and self._frames:
            nat_w = _ba_frame_size(*self._frames[0].size, "stacked" if
                                   self._ba_layout_var.get() == "Stacked" else "side")[0]
        k = out_w / max(1, nat_w)
        d = self._preview_pil_img.width / out_w
        left, top = bbox[0], bbox[1]
        markup = self._markup_var.get()
        rects, tips = [], []
        for box in self._text_boxes:
            g = _tb_layout(box, out_w, out_h, k, markup)
            rects.append((left + g["x"] * d, top + g["y"] * d,
                          left + (g["x"] + g["w"]) * d, top + (g["y"] + g["h"]) * d))
            if _tb(box)["shape"] != "box":
                tx, ty = _tb_tip(box, g, out_w, out_h)
                tips.append((left + tx * d, top + ty * d))
            else:
                tips.append(None)
        self._tb_screen_tips = tips     # bubble tail points, for the tail handle
        return rects

    def _tb_draw_selection(self) -> None:
        c = self._canvas
        c.delete("tbsel")
        if getattr(self, "_view_var", None) is None or self._view_var.get() != "builder":
            return
        rects = self._tb_screen_rects()
        if not rects:
            return
        accent = themes.accent(self._theme_name).get("accent", "#ff4f9a")
        for i, (x0, y0, x1, y1) in enumerate(rects):
            if i == self._tb_sel:
                continue
            c.create_rectangle(x0, y0, x1, y1, outline="#9a9a9a", dash=(2, 4), tags=("tbsel",))
        if self._tb_sel is not None and self._tb_sel < len(rects):
            x0, y0, x1, y1 = rects[self._tb_sel]
            c.create_rectangle(x0, y0, x1, y1, outline=accent, width=2, dash=(6, 3),
                               tags=("tbsel",))
            ym = (y0 + y1) / 2
            c.create_rectangle(x1 - 4, ym - 6, x1 + 4, ym + 6, fill=accent, outline="white",
                               tags=("tbsel",))                    # width handle
            c.create_rectangle(x1 - 5, y1 - 5, x1 + 5, y1 + 5, fill="white", outline=accent,
                               width=2, tags=("tbsel",))           # text-size handle
            tip = self._tb_screen_tips[self._tb_sel]
            if tip is not None:                                     # bubble tail handle
                tx, ty = tip
                c.create_line((x0 + x1) / 2, (y0 + y1) / 2, tx, ty, fill=accent, dash=(2, 3),
                              tags=("tbsel",))
                c.create_oval(tx - 6, ty - 6, tx + 6, ty + 6, fill=accent, outline="white",
                              width=2, tags=("tbsel",))
        c.tag_raise("tbsel")

    def _tb_hit(self, x: float, y: float) -> tuple:
        """(box index, "move" | "width" | "size") under canvas point x, y;
        (None, None) if none. The selected box's handles come first."""
        rects = self._tb_screen_rects()
        sel = self._tb_sel
        if sel is not None and sel < len(rects):
            x0, y0, x1, y1 = rects[sel]
            tip = self._tb_screen_tips[sel]
            if tip is not None and math.hypot(x - tip[0], y - tip[1]) <= 9:
                return sel, "tail"
            if abs(x - x1) <= 8 and abs(y - y1) <= 8:
                return sel, "size"
            if abs(x - x1) <= 6 and y0 <= y <= y1:
                return sel, "width"
        for i in range(len(rects) - 1, -1, -1):
            x0, y0, x1, y1 = rects[i]
            if x0 <= x <= x1 and y0 <= y <= y1:
                return i, "move"
        return None, None

    def _tb_press(self, event) -> bool:
        """Start dragging a box. True if the click was on one (so the
        picture isn't panned)."""
        if not self._overlay_mode():
            return False
        self._canvas.focus_set()
        idx, mode = self._tb_hit(event.x, event.y)
        if idx is None:
            if self._tb_sel is not None:
                self._tb_select(None)
            return False
        if idx != self._tb_sel:
            self._tb_select(idx)
        if self._cz_sel is not None:
            self._cz_select(None)
        self._tb_push_undo()
        box = self._text_boxes[idx]
        disp = self._preview_pil_img
        rects = self._tb_screen_rects()
        bbox = self._canvas.bbox("img") or (0, 0, disp.width, disp.height)
        others = [r for i, r in enumerate(rects) if i != idx]
        self._tb_drag = {"mode": mode, "x": event.x, "y": event.y,
                         "box": dict(_tb(box)), "dw": disp.width, "dh": disp.height,
                         "rect": rects[idx],
                         "targets_x": _snap_targets(bbox[0], disp.width,
                                                    [(r[0], r[2]) for r in others]),
                         "targets_y": _snap_targets(bbox[1], disp.height,
                                                    [(r[1], r[3]) for r in others])}
        return True

    def _tb_draw_guides(self, guides: list) -> None:
        """Dashed lines across the picture where a dragged box lined up."""
        self._tb_guides = guides
        c = self._canvas
        c.delete("tbguide")
        bbox = c.bbox("img")
        if not guides or not bbox:
            return
        accent = themes.accent(self._theme_name).get("accent", "#ff4f9a")
        for axis, v in guides:
            coords = (v, bbox[1], v, bbox[3]) if axis == "x" else (bbox[0], v, bbox[2], v)
            c.create_line(*coords, fill=accent, dash=(4, 3), tags=("tbguide",))
        c.tag_raise("tbguide")

    def _tb_motion(self, event) -> bool:
        d = self._tb_drag
        if not d or self._tb_sel is None:
            return False
        box = self._text_boxes[self._tb_sel]
        start = d["box"]
        dx, dy = event.x - d["x"], event.y - d["y"]
        if d["mode"] == "move":
            x0, y0, x1, y1 = d["rect"]
            # Line the box up with the picture and the other boxes (hold Alt
            # to place it freely); the guides show what it snapped to.
            guides = []
            if not event.state & 0x20000:
                sdx, gx = _snap_shift((x0 + dx, x1 + dx), d["targets_x"], _TB_SNAP_PX)
                sdy, gy = _snap_shift((y0 + dy, y1 + dy), d["targets_y"], _TB_SNAP_PX)
                dx, dy = dx + sdx, dy + sdy
                guides = [("x", v) for v in gx] + [("y", v) for v in gy]
            self._tb_draw_guides(guides)
            w = float(start["w"])
            h_frac = (y1 - y0) / d["dh"]
            x = float(start["x"]) + dx / d["dw"]
            y = float(start["y"]) + dy / d["dh"]
            box["x"] = round(max(-w + 0.02, min(0.98, x)), 4)
            box["y"] = round(max(-h_frac + 0.02, min(0.98, y)), 4)
        elif d["mode"] == "tail":
            bbox = self._canvas.bbox("img")
            if bbox:
                box["tail_x"] = round(max(-0.2, min(1.2, (event.x - bbox[0]) / d["dw"])), 4)
                box["tail_y"] = round(max(-0.2, min(1.2, (event.y - bbox[1]) / d["dh"])), 4)
        elif d["mode"] == "width":
            x0, _y0, x1, _y1 = d["rect"]
            new_w = (x1 - x0 + dx) / d["dw"]
            box["w"] = round(max(0.05, min(1.5, new_w)), 4)
        else:   # "size": scale the text with the box, like a corner drag
            x0, y0, x1, y1 = d["rect"]
            k = max(0.1, (x1 - x0 + dx) / max(1.0, x1 - x0))
            box["size"] = round(max(4.0, min(400.0, float(start["size"]) * k)), 1)
            box["w"] = round(max(0.05, min(1.5, float(start["w"]) * k)), 4)
        self._tb_refresh_panel()
        self._safe_refresh(debounce_ms=0)
        return True

    def _tb_release(self, _event=None) -> None:
        self._tb_drag = None
        self._cz_drag = None
        self._tb_guides = []
        self._canvas.delete("tbguide")

    def _tb_double_click(self, event) -> None:
        if not self._overlay_mode() or not self._cache:
            return
        idx, _mode = self._tb_hit(event.x, event.y)
        if idx is not None:
            self._tb_select(idx)
            self._nb.select(self._tb_tab)
            self._tb_text.focus_set()
            self._tb_text.tag_add("sel", "1.0", "end-1c")
            return
        bbox = self._canvas.bbox("img")
        disp = self._preview_pil_img
        if not bbox or disp is None:
            return
        fx = (event.x - bbox[0]) / disp.width
        fy = (event.y - bbox[1]) / disp.height
        if 0 <= fx <= 1 and 0 <= fy <= 1:
            self._nb.select(self._tb_tab)
            self._tb_add(fx, fy)

    def _tb_key(self, event) -> Optional[str]:
        if self._cz_sel is not None and event.keysym in ("Delete", "BackSpace"):
            self._cz_delete()
            return "break"
        if not self._overlay_mode():
            return None
        ctrl, shift = event.state & 0x4, event.state & 0x1
        key = event.keysym.lower()
        if ctrl and key == "v":
            self._tb_paste()
            return "break"
        if self._tb_sel is None:
            return None
        if event.keysym in ("Delete", "BackSpace"):
            self._tb_delete()
            return "break"
        if ctrl:
            actions = {"d": self._tb_duplicate, "c": self._tb_copy,
                       "x": lambda: (self._tb_copy(), self._tb_delete()),
                       "bracketright": (self._tb_to_front if shift else
                                        lambda: self._tb_reorder(1)),
                       "bracketleft": (self._tb_to_back if shift else
                                       lambda: self._tb_reorder(-1)),
                       "braceright": self._tb_to_front, "braceleft": self._tb_to_back}
            if key in actions:
                actions[key]()
                return "break"
            return None
        # One pixel of the exported picture per press; Shift = 10 pixels.
        out_w, out_h = self._cache[0].size if self._cache else (500, 500)
        px = 10 if shift else 1
        moves = {"Left": ("x", -px / out_w), "Right": ("x", px / out_w),
                 "Up": ("y", -px / out_h), "Down": ("y", px / out_h)}
        if event.keysym in moves:
            key, delta = moves[event.keysym]
            self._tb_push_undo(coalesce=(self._tb_sel, "nudge"))
            box = self._text_boxes[self._tb_sel]
            box[key] = round(float(_tb(box)[key]) + delta, 5)
            self._safe_refresh(debounce_ms=0)
            return "break"
        return None

    def _build_image_tab(self, f: ttk.Frame) -> None:
        """Framing: zoom into the picture and choose which part shows."""
        f.columnconfigure(1, weight=1)
        r = self._panel_section(f, 0, "Framing", first=True)
        rows = (("Zoom:", self._zoom_var, 1.0, 4.0, lambda v: f"{v:.0%}"),
                ("Left / right:", self._pan_x_var, -1.0, 1.0, lambda v: f"{v:+.0%}"),
                ("Up / down:", self._pan_y_var, -1.0, 1.0, lambda v: f"{v:+.0%}"))
        for label, var, lo, hi, fmt in rows:
            ttk.Label(f, text=label).grid(row=r, column=0, sticky="w", pady=4)
            row = ttk.Frame(f)
            row.grid(row=r, column=1, sticky="ew", padx=6)
            lbl = ttk.Label(row, width=6, text=fmt(var.get()), font=themes.data_font(self.root))
            ttk.Scale(row, from_=lo, to=hi, orient="horizontal", variable=var).pack(
                side="left", fill="x", expand=True)
            lbl.pack(side="left", padx=(6, 0))
            var.trace_add("write", lambda *_a, v=var, l=lbl, fm=fmt: l.config(
                text=fm(self._safe_float(v))))
            r += 1
        framing_btns = ttk.Frame(f)
        framing_btns.grid(row=r, column=0, columnspan=2, sticky="w", pady=(8, 4))
        ttk.Button(framing_btns, text="Reset framing", command=self._reset_framing).pack(
            side="left")
        tooltip(ttk.Button(framing_btns, text="☺ Zoom to face", command=self._zoom_to_face),
                "Zoom in on the largest face and center it").pack(side="left", padx=(6, 0))
        r += 1
        ttk.Label(f, text="Tip: drag the picture in the preview to move it,\n"
                          "Ctrl + scroll over it to zoom.",
                  style="Muted.TLabel").grid(row=r, column=0, columnspan=2, sticky="w",
                                             pady=(4, 0))
        r += 1

        # Before / After
        r = self._panel_section(f, r, "Before & after")
        ttk.Checkbutton(f, text="Show before & after", variable=self._ba_on_var,
                        command=self._on_ba_toggle).grid(row=r, column=0, columnspan=2,
                                                         sticky="w")
        r += 1
        pick = ttk.Frame(f)
        pick.grid(row=r, column=0, columnspan=2, sticky="ew", pady=4)
        ttk.Button(pick, text="Before image…", command=self._pick_before_image).pack(side="left")
        self._before_name_lbl = ttk.Label(pick, text="(none)", style="Muted.TLabel")
        self._before_name_lbl.pack(side="left", padx=6)
        tooltip(pick, "The picture shown first. The image you opened is the \"after\".")
        r += 1
        ttk.Label(f, text="Arrange:").grid(row=r, column=0, sticky="w", pady=4)
        ttk.Combobox(f, textvariable=self._ba_layout_var, state="readonly", width=14,
                     values=("Side by side", "Stacked")).grid(row=r, column=1, sticky="w",
                                                             padx=6)
        r += 1
        ttk.Label(f, text="Labels:").grid(row=r, column=0, sticky="w", pady=4)
        lab = ttk.Frame(f)
        lab.grid(row=r, column=1, sticky="ew", padx=6)
        ttk.Entry(lab, textvariable=self._ba_before_label_var, width=10).pack(side="left")
        ttk.Entry(lab, textvariable=self._ba_after_label_var, width=10).pack(side="left",
                                                                            padx=(4, 0))
        tooltip(lab, "Leave a label empty to hide it.")
        r += 1
        ttk.Label(f, text="Label size:").grid(row=r, column=0, sticky="w", pady=4)
        ttk.Spinbox(f, from_=0, to=200, increment=1, width=6,
                    textvariable=self._ba_label_size_var).grid(row=r, column=1, sticky="w",
                                                               padx=6)
        r += 1
        r = self._build_censor_section(f, r)

    # ------------------------------------------------------------------
    # Censor boxes — blur / pixelate / bar regions of the picture
    # ------------------------------------------------------------------

    def _build_censor_section(self, f: ttk.Frame, r: int) -> int:
        r = self._panel_section(f, r, "Censor")
        add = ttk.Frame(f)
        add.grid(row=r, column=0, columnspan=2, sticky="w", pady=(2, 0))
        for label, style in (("＋ Blur", "blur"), ("＋ Pixelate", "pixelate"), ("＋ Bar", "bar")):
            ttk.Button(add, text=label, command=lambda s=style: self._cz_add(s)).pack(
                side="left", padx=(0, 4))
        r += 1
        sel = ttk.Frame(f)
        sel.grid(row=r, column=0, columnspan=2, sticky="w", pady=4)
        ttk.Label(sel, text="Selected:").pack(side="left")
        self._cz_style_var = tk.StringVar(value="")
        self._cz_style_combo = ttk.Combobox(sel, textvariable=self._cz_style_var, width=9,
                                            state="disabled", values=("Blur", "Pixelate", "Bar"))
        self._cz_style_combo.pack(side="left", padx=4)
        self._cz_style_combo.bind("<<ComboboxSelected>>", lambda _e: self._cz_set_style())
        self._cz_color_btn = tk.Button(sel, width=3, relief="groove", bg="#000000",
                                       command=self._cz_pick_color)
        self._cz_color_btn.pack(side="left", padx=4)
        ttk.Button(sel, text="Delete", command=self._cz_delete).pack(side="left", padx=4)
        r += 1
        ttk.Label(f, text="Drag a censor box on the preview to move it; drag its corner "
                          "to resize. Delete removes the selected one.",
                  style="Muted.TLabel", wraplength=320, justify="left").grid(
            row=r, column=0, columnspan=2, sticky="w")
        return r + 1

    def _cz_add(self, style: str) -> None:
        if not self._frames:
            self._toast("Censor", "Open a picture first.")
            return
        self._censors.append({"x": 0.35, "y": 0.4, "w": 0.3, "h": 0.2, "style": style,
                              "color": "#000000"})
        self._cz_select(len(self._censors) - 1)
        self._safe_refresh(debounce_ms=0)

    def _cz_select(self, idx: Optional[int]) -> None:
        self._cz_sel = idx if idx is not None and 0 <= idx < len(self._censors) else None
        if self._cz_sel is not None and self._tb_sel is not None:
            self._tb_select(None)
        c = self._censors[self._cz_sel] if self._cz_sel is not None else None
        self._cz_style_combo.config(state="readonly" if c else "disabled")
        self._cz_style_var.set(c["style"].capitalize() if c else "")
        self._cz_color_btn.config(bg=(c or {}).get("color", "#000000"))
        self._cz_draw()

    def _cz_set_style(self) -> None:
        if self._cz_sel is not None:
            self._censors[self._cz_sel]["style"] = self._cz_style_var.get().lower()
            self._safe_refresh(debounce_ms=0)

    def _cz_pick_color(self) -> None:
        if self._cz_sel is None:
            return
        c = self._censors[self._cz_sel]
        picked = colorchooser.askcolor(color=c.get("color", "#000000"), title="Bar color")[1]
        if picked:
            c["color"] = picked
            c["style"] = "bar"
            self._cz_select(self._cz_sel)
            self._safe_refresh(debounce_ms=0)

    def _cz_delete(self) -> None:
        if self._cz_sel is None:
            return
        del self._censors[self._cz_sel]
        self._cz_select(None)
        self._safe_refresh(debounce_ms=0)

    def _picture_screen_rect(self) -> Optional[tuple]:
        """Where the picture itself is on the preview canvas."""
        disp = getattr(self, "_preview_pil_img", None)
        bbox = self._canvas.bbox("img")
        if not (self._cache and self._frames and disp is not None and bbox):
            return None
        fw, fh = self._frames[0].size
        if self._ba_on_var.get() and self._before_path:
            fw, fh = _ba_frame_size(fw, fh, "stacked" if self._ba_layout_var.get() == "Stacked"
                                    else "side")
        layout = self._layout()
        try:
            cap = int(self._width_var.get())
            pct = float(self._output_pct_var.get())
        except (tk.TclError, ValueError):
            return None
        x0, y0, x1, y1 = _picture_rect(fw, fh, cap, layout, self._side_var.get(),
                                       self._output_override_var.get(), pct)
        d = disp.width / self._cache[0].size[0]
        return bbox[0] + x0 * d, bbox[1] + y0 * d, bbox[0] + x1 * d, bbox[1] + y1 * d

    def _cz_screen_rects(self) -> list:
        pic = self._picture_screen_rect() if self._censors else None
        if pic is None:
            return []
        px0, py0, px1, py1 = pic
        pw, ph = px1 - px0, py1 - py0
        return [(px0 + c["x"] * pw, py0 + c["y"] * ph, px0 + (c["x"] + c["w"]) * pw,
                 py0 + (c["y"] + c["h"]) * ph) for c in self._censors]

    def _cz_draw(self) -> None:
        c = self._canvas
        c.delete("czsel")
        if getattr(self, "_view_var", None) is None or self._view_var.get() != "builder":
            return
        for i, (x0, y0, x1, y1) in enumerate(self._cz_screen_rects()):
            sel = i == self._cz_sel
            c.create_rectangle(x0, y0, x1, y1, outline="#ff4040", width=2 if sel else 1,
                               dash=(6, 3) if sel else (2, 4), tags=("czsel",))
            if sel:
                c.create_rectangle(x1 - 5, y1 - 5, x1 + 5, y1 + 5, fill="white",
                                   outline="#ff4040", width=2, tags=("czsel",))
        c.tag_raise("czsel")

    def _cz_press(self, event) -> bool:
        rects = self._cz_screen_rects()
        if not rects:
            return False
        sel = self._cz_sel
        mode = idx = None
        if sel is not None and sel < len(rects):
            x0, y0, x1, y1 = rects[sel]
            if abs(event.x - x1) <= 8 and abs(event.y - y1) <= 8:
                idx, mode = sel, "size"
        if idx is None:
            for i in range(len(rects) - 1, -1, -1):
                x0, y0, x1, y1 = rects[i]
                if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                    idx, mode = i, "move"
                    break
        if idx is None:
            if self._cz_sel is not None:
                self._cz_select(None)
            return False
        self._canvas.focus_set()
        if idx != self._cz_sel:
            self._cz_select(idx)
        pic = self._picture_screen_rect()
        self._cz_drag = {"mode": mode, "x": event.x, "y": event.y,
                         "box": dict(self._censors[idx]),
                         "pw": pic[2] - pic[0], "ph": pic[3] - pic[1]}
        return True

    def _cz_motion(self, event) -> bool:
        d = self._cz_drag
        if not d or self._cz_sel is None:
            return False
        c = self._censors[self._cz_sel]
        s = d["box"]
        dx, dy = (event.x - d["x"]) / d["pw"], (event.y - d["y"]) / d["ph"]
        if d["mode"] == "move":
            c["x"] = round(max(-s["w"] + 0.02, min(0.98, s["x"] + dx)), 4)
            c["y"] = round(max(-s["h"] + 0.02, min(0.98, s["y"] + dy)), 4)
        else:
            c["w"] = round(max(0.02, min(1.5, s["w"] + dx)), 4)
            c["h"] = round(max(0.02, min(1.5, s["h"] + dy)), 4)
        self._cz_draw()
        self._safe_refresh(debounce_ms=0)
        return True

    def _pick_before_image(self) -> None:
        path = filedialog.askopenfilename(
            title="Choose the before image",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.webp *.gif *.bmp"), ("All files", "*.*")])
        if path:
            self._set_before_image(path)

    def _set_before_image(self, path: str) -> None:
        if path and _load_before_image(path, _before_mtime(path) or 0) is None:
            messagebox.showerror("Before image", f"Couldn't open that image:\n{path}")
            return
        self._before_path = path
        self._before_name_lbl.config(text=_short_path(os.path.basename(path), 28)
                                     if path else "(none)")
        if path and not self._ba_on_var.get():
            self._ba_on_var.set(True)   # its trace refreshes
        else:
            self._safe_refresh(debounce_ms=0)

    def _on_ba_toggle(self) -> None:
        if self._ba_on_var.get() and not self._before_path:
            self._pick_before_image()
            if not self._before_path:
                self._ba_on_var.set(False)

    @staticmethod
    def _safe_float(var: tk.Variable) -> float:
        try:
            return float(var.get())
        except (tk.TclError, ValueError):
            return 0.0

    def _reset_framing(self) -> None:
        self._zoom_var.set(1.0)
        self._pan_x_var.set(0.0)
        self._pan_y_var.set(0.0)

    def _on_pan_press(self, event) -> None:
        if getattr(self, "_color_pick_target", None) is None and (
                self._tb_press(event) or self._cz_press(event)):
            self._pan_drag = None   # grabbed a text box or censor box, not the picture
            return
        if (getattr(self, "_color_pick_target", None) is not None
                or self._safe_float(self._zoom_var) <= 1.001):
            self._pan_drag = None
            return
        self._pan_drag = (event.x, event.y, self._safe_float(self._pan_x_var),
                          self._safe_float(self._pan_y_var))

    def _on_pan_drag(self, event) -> None:
        """Drag the picture inside its frame. A drag of the shown picture's
        own width moves the zoomed-in window by its full travel."""
        if self._tb_motion(event) or self._cz_motion(event):
            return
        d = self._pan_drag
        disp = getattr(self, "_preview_pil_img", None)
        if not d or not self._frames or disp is None:
            return
        zoom = self._safe_float(self._zoom_var)
        fw, fh = self._frames[0].size
        cw, ch = fw, fh   # the whole picture area (both halves of a before & after)
        if self._ba_on_var.get() and self._before_path:
            cw, ch = _ba_frame_size(fw, fh, "stacked" if self._ba_layout_var.get() == "Stacked"
                                    else "side")
        layout = self._layout()
        k_disp = (disp.width if layout == "vertical" else disp.height * cw / ch) / cw
        shown_w, shown_h = fw * k_disp, fh * k_disp
        k = max(0.01, zoom - 1)
        px = d[2] - 2 * (event.x - d[0]) / (shown_w * k)
        py = d[3] - 2 * (event.y - d[1]) / (shown_h * k)
        self._pan_x_var.set(round(max(-1.0, min(1.0, px)), 3))
        self._pan_y_var.set(round(max(-1.0, min(1.0, py)), 3))

    def _on_zoom_wheel(self, event) -> str:
        z = self._safe_float(self._zoom_var) * (1.1 if event.delta > 0 else 1 / 1.1)
        self._zoom_var.set(round(max(1.0, min(4.0, z)), 2))
        return "break"


    # ------------------------------------------------------------------
    # Settings menu (top-right gear button) — DA Settings and theme choice
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Start page — what to do first, and recent work
    # ------------------------------------------------------------------
    _HOME_TILES = (
        ("writer", "Write a story", "Type it, paste it, or have your AI model write it.",
         "_home_write"),
        ("open", "Open a picture", "An image, GIF or video from your PC to caption.",
         "_home_open"),
        ("ai", "Make one with AI", "Describe it and make a picture or GIF on your own PC.",
         "_home_ai"),
        ("find", "Find one online", "Search gallery sites for a picture or GIF.",
         "_home_find"),
    )

    def _build_home_view(self) -> None:
        hv = tk.Canvas(self.root, highlightthickness=0, bd=0, bg=self.root.cget("bg"))
        self._home_view = hv
        self._home_wall_item = hv.create_image(0, 0, anchor="nw", tags=("wall",))
        self._home_card = None
        self._home_card_win = None
        hv.bind("<Configure>", lambda _e: self._layout_home())

    def _show_home(self) -> None:
        self._view_var.set("home")
        self._apply_view()

    def _home_colors(self) -> dict:
        pal = themes.get_palettes().get(self._theme_name) or {}
        bg = self.root.cget("bg")
        return {"panel": pal.get("panel", "#ffffff"), "fg": pal.get("fg", "#1a1a1a"),
                "muted": pal.get("muted_fg", "#6b6b6b"), "border": pal.get("border", "#d0d0d0"),
                "hover": pal.get("hover", "#eef4fb"), "bg": bg,
                "accent": themes.accent(self._theme_name)["accent"]}

    def _fill_home(self) -> None:
        """(Re)build the start page's card — on showing it, and after a
        theme switch, so its hand-colored tiles follow the theme."""
        hv = self._home_view
        if self._home_card is not None:
            self._home_card.destroy()
        c = self._home_colors()
        fam = themes._ui_family()
        card = ttk.Frame(hv, padding=(36, 30, 36, 24))
        self._home_card = card
        if self._home_card_win is None:
            self._home_card_win = hv.create_window(0, 0, window=card, anchor="n")
        else:
            hv.itemconfigure(self._home_card_win, window=card)

        ttk.Label(card, text="What would you like to make?",
                  font=(fam, 20, "bold")).pack(anchor="w")
        ttk.Label(card, text="Start with the story or with the picture — you can switch "
                             "between them any time with the buttons at the top.",
                  style="Muted.TLabel").pack(anchor="w", pady=(4, 22))

        tiles = ttk.Frame(card)
        tiles.pack(fill="x")
        cache = self.__dict__.setdefault("_icon_cache", {})
        for i, (icon, title, blurb, method) in enumerate(self._HOME_TILES):
            tiles.columnconfigure(i, weight=1, uniform="tile")
            tile = tk.Frame(tiles, bg=c["panel"], highlightthickness=1,
                            highlightbackground=c["border"], cursor="hand2", padx=18, pady=18)
            tile.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 12, 0))
            img = _glyph_image(icon, c["accent"], 34)
            parts = []
            if img is not None:
                photo = cache.setdefault(("home", icon, c["accent"]), ImageTk.PhotoImage(img))
                parts.append(tk.Label(tile, image=photo, bg=c["panel"]))
                parts[-1].pack(anchor="w", pady=(0, 14))
            parts.append(tk.Label(tile, text=title, bg=c["panel"], fg=c["fg"],
                                  font=(fam, 12, "bold"), anchor="w"))
            parts[-1].pack(anchor="w")
            parts.append(tk.Label(tile, text=blurb, bg=c["panel"], fg=c["muted"],
                                  font=(fam, 9), wraplength=170, justify="left", anchor="w"))
            parts[-1].pack(anchor="w", pady=(4, 0))

            def _hover(on: bool, t=tile, ps=tuple(parts)) -> None:
                bg = c["hover"] if on else c["panel"]
                t.configure(bg=bg, highlightbackground=c["accent"] if on else c["border"])
                for p in ps:
                    p.configure(bg=bg)
            for w in [tile] + parts:
                w.bind("<Enter>", lambda _e, h=_hover: h(True), add="+")
                w.bind("<Leave>", lambda _e, h=_hover: h(False), add="+")
                w.bind("<Button-1>", lambda _e, m=method: getattr(self, m)())

        files = [p for p in recent_store.get("files") if os.path.isfile(p)][:6]
        projects = [p for p in recent_store.get("projects") if os.path.isfile(p)][:4]
        if files or projects:
            ttk.Label(card, text="RECENT", style="Muted.TLabel",
                      font=(fam, 8, "bold")).pack(anchor="w", pady=(28, 8))
        if files:
            strip = ttk.Frame(card)
            strip.pack(anchor="w")
            slots = []
            for i, path in enumerate(files):
                cell = tk.Frame(strip, bg=c["bg"], cursor="hand2")
                cell.grid(row=0, column=i, padx=(0, 12), sticky="n")
                pic = tk.Label(cell, bg=c["panel"], width=17, height=6, bd=2, relief="flat",
                               text="…", fg=c["muted"], cursor="hand2")
                pic.pack()
                name = os.path.basename(path)
                lbl = tk.Label(cell, text=name if len(name) <= 20 else name[:18] + "…",
                               bg=c["bg"], fg=c["fg"], font=themes.data_font(self.root),
                               cursor="hand2")
                lbl.pack(anchor="w", pady=(4, 0))
                tooltip(pic, path)
                hover_ring(pic, self._hover_color, lambda col=c["panel"]: col)
                for w in (cell, pic, lbl):
                    w.bind("<Button-1>", lambda _e, p=path: self._home_open_recent(p))
                slots.append((path, pic))
            self._home_load_thumbs(slots)
        if projects:
            row = ttk.Frame(card)
            row.pack(anchor="w", pady=(12, 0))
            ttk.Label(row, text="Projects:", style="Muted.TLabel").pack(side="left")
            for path in projects:
                link = tk.Label(row, text=os.path.splitext(os.path.basename(path))[0],
                                bg=c["bg"], fg=c["accent"], cursor="hand2",
                                font=(fam, 9, "underline"))
                link.pack(side="left", padx=(10, 0))
                tooltip(link, path)
                link.bind("<Button-1>", lambda _e, p=path: (self._open_project(p),
                                                             self._home_leave()))

        foot = ttk.Frame(card)
        foot.pack(fill="x", pady=(28, 0))
        show_var = tk.BooleanVar(value=bool(recent_store.get_setting("show_home", True)))
        ttk.Checkbutton(foot, text="Show this page when the app starts", variable=show_var,
                        command=lambda: recent_store.set_setting("show_home",
                                                                 show_var.get())).pack(
            side="left")
        ttk.Button(foot, text="Skip to the Editor  →", style="Small.TButton",
                   command=lambda: (self._view_var.set("editor"), self._apply_view())).pack(
            side="right")
        self._layout_home()

    def _home_load_thumbs(self, slots: list) -> None:
        """Recent pictures' thumbnails, made off the Tk thread."""
        def _work() -> None:
            for path, pic in slots:
                img = None
                try:
                    if os.path.splitext(path)[1].lower() not in (".mp4", ".webm", ".mov"):
                        with Image.open(path) as im:
                            im.draft("RGB", (240, 180))
                            img = im.convert("RGB")
                            img.thumbnail((124, 92), Image.LANCZOS)
                except Exception:
                    img = None
                self.root.after(0, lambda p=pic, i=img, pa=path: _show(p, i, pa))

        def _show(pic, img, path) -> None:
            if not pic.winfo_exists():
                return
            if img is None:
                pic.config(text="▶ video" if path.lower().endswith(
                    (".mp4", ".webm", ".mov")) else "?")
                return
            photo = ImageTk.PhotoImage(img)
            pic._photo = photo
            pic.config(image=photo, text="", width=124, height=92)
        threading.Thread(target=_work, daemon=True).start()

    def _layout_home(self) -> None:
        hv = getattr(self, "_home_view", None)
        if hv is None or self._home_card_win is None:
            return
        w, h = hv.winfo_width(), hv.winfo_height()
        if w <= 1 or h <= 1:
            return
        card_w = min(980, w - 40)
        req_h = self._home_card.winfo_reqheight()
        top = max(20, (h - req_h) // 3)
        hv.coords(self._home_card_win, w // 2, top)
        hv.itemconfigure(self._home_card_win, width=card_w)
        self._update_wall_items()

    def _home_leave(self, view: str = "builder") -> None:
        if self._view_var.get() == "home":
            self._view_var.set(view)
            self._apply_view()

    def _home_write(self) -> None:
        self._view_var.set("editor")
        self._apply_view()

    def _home_open(self) -> None:
        self._open()

    def _home_open_recent(self, path: str) -> None:
        self._load_source(path)

    def _home_ai(self) -> None:
        self._view_var.set("ai")
        self._apply_view()

    def _home_find(self) -> None:
        self._view_var.set("find")
        self._apply_view()

    def _open_settings_menu(self) -> None:
        """The toolbar's ⚙ Settings: the Settings page (a view, like the
        others), or back to where you were if it's already showing."""
        if self._view_var.get() == "settings":
            self._settings_back()
            return
        self._open_settings_page(getattr(self, "_settings_page", "look"))

    _SETTINGS_PAGES = (("look", "🎨  Look & theme"), ("ai", "✍  AI writer"),
                       ("da", "🖼  DeviantArt"), ("keys", "⌨  Keyboard shortcuts"),
                       ("whatsnew", "✨  What's new"))

    # Keyboard shortcuts, by where they work (the Settings page lists these).
    _SHORTCUTS = (
        ("Anywhere", (
            ("Ctrl+1 / 2 / 3 / 4", "Editor / Caption Builder / AI Art / Find Online"),
            ("Ctrl+O", "Open a picture, GIF or video"),
            ("Ctrl+S", "Save the captioned picture"),
            ("Ctrl+Shift+O", "Open a project"),
            ("Ctrl+Shift+S", "Save the project"),
            ("Ctrl+Shift+N", "Next part of the series"),
            ("Ctrl+Z  (outside text)", "Undo a style change"),
            ("Ctrl+Y  (outside text)", "Redo a style change"),
            ("Ctrl+/", "This list"),
            ("Esc", "Leave Settings"),
        )),
        ("Writing", (
            ("Ctrl+Z / Ctrl+Y", "Undo / redo typing and AI changes"),
            ("Ctrl+Enter", "Write (in Write with AI) / Make it (AI Art)"),
            ("Select text first", "AI edits change only the selected part"),
        )),
        ("Caption Builder preview", (
            ("Drag", "Move the picture (or a text box / censor box)"),
            ("Ctrl + scroll", "Zoom the picture"),
            ("Del", "Delete the selected text box or censor box"),
            ("Ctrl+D / Ctrl+C / Ctrl+V", "Duplicate / copy / paste a text box"),
        )),
        ("AI Art gallery", (
            ("Arrow keys", "Move between pictures"),
            ("Enter / double-click", "Use the picture for this caption"),
            ("Ctrl+click", "Pick pictures to compare (up to 4)"),
            ("Del", "Delete the selected picture"),
            ("Right-click", "More options"),
        )),
    )

    def _open_settings_page(self, page: str) -> None:
        if self._view_var.get() != "settings":
            self._view_before_settings = self._view_var.get()
        self._settings_page = page
        self._settings_page_var.set(page)
        self._view_var.set("settings")
        self._apply_view()
        self._show_settings_page(page)

    def _settings_back(self) -> None:
        self._view_var.set(getattr(self, "_view_before_settings", None) or "builder")
        self._apply_view()

    def _build_settings_view(self) -> None:
        """Settings as a page: a menu of sections on the left, the chosen
        section on the right, on a card over the theme's background."""
        sv = tk.Canvas(self.root, highlightthickness=0, bd=0, bg=self.root.cget("bg"))
        self._settings_view = sv
        self._settings_wall_item = sv.create_image(0, 0, anchor="nw", tags=("wall",))
        card = ttk.Frame(sv, padding=(12, 10))
        self._settings_card_win = sv.create_window(0, 0, window=card, anchor="nw")
        sv.bind("<Configure>", lambda _e: self._layout_settings())
        nav = ttk.Frame(card, width=210)
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)
        ttk.Label(nav, text="⚙  Settings", style="Heading.TLabel").pack(anchor="w",
                                                                       pady=(0, 10))
        self._settings_page_var = tk.StringVar(value="look")
        icons = {"look": "look", "ai": "writer", "da": "da", "keys": "keys",
                 "whatsnew": "whatsnew"}
        for key, label in self._SETTINGS_PAGES:
            rb = ttk.Radiobutton(nav, text=label, value=key, variable=self._settings_page_var,
                                 style="Nav.Toolbutton",
                                 command=lambda k=key: self._open_settings_page(k))
            self._iconize(rb, icons[key], label.split(None, 1)[1])
            rb.pack(fill="x", pady=(0, 3))
        tooltip(self._iconize(ttk.Button(nav, text="←  Back to work",
                                         command=self._settings_back), "back", "Back to work"),
                "Back to the view you came from (Esc)").pack(side="bottom", fill="x")
        ttk.Label(nav, text=f"Caption Creator {_app_version()}", style="Muted.TLabel").pack(
            side="bottom", anchor="w", pady=(0, 8))
        ttk.Separator(card, orient="vertical").pack(side="left", fill="y", padx=14)
        self._settings_scroll = ScrollFrame(card)
        self._settings_scroll.pack(side="left", fill="both", expand=True)
        sv.bind_all("<Escape>", lambda _e: self._view_var.get() == "settings"
                    and self._settings_back(), add="+")

    def _layout_settings(self) -> None:
        sv = getattr(self, "_settings_view", None)
        if sv is None:
            return
        w, h = sv.winfo_width(), sv.winfo_height()
        if w <= 1 or h <= 1:
            return
        on = self._wall_active()
        margin = 22 if on else 4
        top = margin if on else 0
        sv.coords(self._settings_card_win, margin, top)
        sv.itemconfigure(self._settings_card_win, width=max(300, w - 2 * margin),
                         height=max(100, h - top - margin))
        self._update_wall_items()

    def _show_settings_page(self, page: str) -> None:
        body = self._settings_scroll.inner
        for w in body.winfo_children():
            w.destroy()
        self._settings_scroll.to_top()
        page_box = ttk.Frame(body, padding=(0, 0, 16, 16))
        page_box.pack(fill="both", expand=True, anchor="nw")
        {"look": self._settings_look_page, "ai": self._settings_ai_page,
         "da": self._settings_da_page, "keys": self._settings_keys_page,
         "whatsnew": self._settings_whats_new_page}.get(
            page, self._settings_look_page)(page_box)

    @staticmethod
    def _settings_heading(parent, title: str, intro: str = "") -> None:
        ttk.Label(parent, text=title, style="Heading.TLabel").pack(anchor="w")
        if intro:
            ttk.Label(parent, text=intro, style="Muted.TLabel", wraplength=720,
                      justify="left").pack(anchor="w", pady=(4, 12))

    def _settings_look_page(self, parent) -> None:
        self._settings_heading(parent, "Look & theme",
                               "Pick a theme — it changes the colors, the font and the "
                               "background picture behind the views. Make your own from "
                               "any of them in the Theme Editor.")
        names = ["basic"] + sorted(themes.get_palettes(force_reload=True).keys())
        grid = ttk.Frame(parent)
        grid.pack(anchor="w")
        cols = 4
        for i, key in enumerate(names):
            pal = themes.get_palettes().get(key) if key != "basic" else None
            acc = themes.accent(key)
            colors = ([pal.get("bg", "#f0f0f0"), pal.get("panel", "#ffffff"), acc["accent"],
                       pal.get("fg", "#000000")] if pal else
                      ["#f0f0f0", "#ffffff", "#3c78d8", "#000000"])
            on = key == self._theme_name
            cell = ttk.Frame(grid, padding=6, style="Card.TFrame" if on else "TFrame")
            cell.grid(row=i // cols, column=i % cols, padx=(0, 10), pady=(0, 10), sticky="n")
            sw = tk.Canvas(cell, width=150, height=58, highlightthickness=3 if on else 2,
                           highlightbackground=acc["accent"] if on else "#777777", bd=0,
                           cursor="hand2", bg=colors[0])
            sw.pack()
            sw.create_rectangle(10, 10, 140, 48, fill=colors[1], outline="")
            sw.create_rectangle(18, 18, 70, 40, fill=colors[2], outline="")
            sw.create_text(105, 29, text="Aa", fill=colors[3], font=("Segoe UI", 13, "bold"))
            lbl = ttk.Label(cell, text=("✓ " if on else "") + ("Basic" if key == "basic"
                                                                else key),
                            style="Card.TLabel" if on else "TLabel", cursor="hand2")
            lbl.pack(pady=(4, 0))
            if themes.theme_background(key):
                ttk.Label(cell, text="with background", style="Muted.TLabel").pack()
            if not on:
                for w in (sw, lbl):
                    w.bind("<Enter>", lambda _e, c=sw, a=acc["accent"]: c.configure(
                        highlightbackground=a, highlightthickness=2), add="+")
                    w.bind("<Leave>", lambda _e, c=sw: c.configure(
                        highlightbackground="#777777", highlightthickness=2), add="+")
            for w in (sw, lbl):
                w.bind("<Button-1>", lambda _e, k=key: (self._set_theme(k),
                                                         self._show_settings_page("look")))
        row = ttk.Frame(parent)
        row.pack(anchor="w", pady=(6, 0))
        ttk.Button(row, text="🖌  Theme Editor…", command=self._theme_editor).pack(side="left")
        ttk.Label(row, text="Change colors, the font and the background picture — saved "
                            "as your own theme.", style="Muted.TLabel").pack(side="left",
                                                                            padx=10)

    def _settings_ai_page(self, parent) -> None:
        self._settings_heading(parent, "AI writer",
                               "The local AI model that writes and edits caption stories, "
                               "and (optional) the picture model that looks at your "
                               "picture. Pictures themselves are made in the 🎨 AI Art view.")
        form = ttk.Frame(parent)
        form.pack(anchor="w", fill="x")
        self._ai_settings_dialog(parent=form)

    def _settings_da_page(self, parent) -> None:
        self._settings_heading(parent, "DeviantArt",
                               "Send captions to DeviantArt (Sta.sh, then publish) from the "
                               "app. It needs your own free DeviantArt app's Client ID.")
        logged = da_client.da_has_cached_token()
        row = ttk.Frame(parent)
        row.pack(anchor="w", pady=(0, 14))
        ttk.Label(row, text="● Logged in" if logged else "● Not logged in",
                  foreground="#2e9e5b" if logged else "#999999").pack(side="left")
        ttk.Button(row, text="Log out" if logged else "Log in…",
                   command=lambda: ((self._da_logout if logged else self._da_login)(),
                                    self.root.after(300, lambda: self._view_var.get() ==
                                                    "settings" and
                                                    self._show_settings_page("da")))).pack(
            side="left", padx=(12, 0))
        form = ttk.Frame(parent)
        form.pack(anchor="w")
        ttk.Label(form, text="Client ID:").grid(row=0, column=0, sticky="w")
        cid = tk.StringVar(value=da_client.load_client_id() or "")
        ttk.Entry(form, textvariable=cid, width=36).grid(row=0, column=1, padx=8)
        saved = ttk.Label(form, text="", style="Muted.TLabel")

        def _save() -> None:
            if cid.get().strip():
                da_client.save_client_id(cid.get().strip())
                saved.config(text="✓ Saved.")
        ttk.Button(form, text="Save", style="Accent.TButton", command=_save).grid(
            row=0, column=2)
        saved.grid(row=0, column=3, padx=8)
        ttk.Label(parent, style="Muted.TLabel", wraplength=720, justify="left", text=(
            "Register an app at deviantart.com/developers to get a Client ID. Set its OAuth2 "
            f"redirect URI to exactly http://127.0.0.1:{da_client.REDIRECT_PORT} (DeviantArt "
            "needs an exact match, port included).")).pack(anchor="w", pady=(10, 0))

    def _settings_keys_page(self, parent) -> None:
        self._settings_heading(parent, "Keyboard shortcuts",
                               "Press Ctrl+/ anywhere to come back to this list.")
        fam = themes._ui_family()
        cols = ttk.Frame(parent)
        cols.pack(anchor="w", fill="x")
        for i, (group, rows) in enumerate(self._SHORTCUTS):
            box = ttk.Frame(cols)
            box.grid(row=i // 2, column=i % 2, sticky="nw", padx=(0, 40), pady=(0, 20))
            ttk.Label(box, text=group.upper(), style="Muted.TLabel",
                      font=(fam, 8, "bold")).grid(row=0, column=0, columnspan=2, sticky="w",
                                                  pady=(0, 6))
            for r, (keys, what) in enumerate(rows, start=1):
                ttk.Label(box, text=keys, font=(fam, 9, "bold"), style="Card.TLabel",
                          padding=(8, 2)).grid(row=r, column=0, sticky="w", pady=2)
                ttk.Label(box, text=what).grid(row=r, column=1, sticky="w", padx=(12, 0))

    def _settings_whats_new_page(self, parent) -> None:
        versions = sorted(_WHATS_NEW, key=_version_key, reverse=True)
        current = _app_version()
        pick = tk.StringVar(value=current if current in _WHATS_NEW else versions[0])
        top = ttk.Frame(parent)
        top.pack(fill="x")
        ttk.Label(top, text="What's new", style="Heading.TLabel").pack(side="left")
        ttk.Label(top, text="in version", style="Muted.TLabel").pack(side="left", padx=(12, 4))
        box = tk.Text(parent, wrap="word", relief="flat", padx=4, pady=8, cursor="arrow",
                      spacing1=2, spacing3=4, height=30, highlightthickness=0,
                      bg=self.root.cget("bg"), fg=themes.classic_colors(self._theme_name)["fg"])

        def _fill(*_a) -> None:
            box.config(state="normal")
            box.delete("1.0", "end")
            self._fill_whats_new(box, _WHATS_NEW[pick.get()])
            box.config(state="disabled")
        ttk.Combobox(top, textvariable=pick, values=versions, state="readonly",
                     width=8).pack(side="left")
        pick.trace_add("write", _fill)
        box.pack(fill="both", expand=True, pady=(8, 0))
        _fill()

    @staticmethod
    def _fill_whats_new(box: tk.Text, notes: list) -> None:
        box.tag_configure("h", font=("Segoe UI", 11, "bold"), spacing1=10, spacing3=4)
        box.tag_configure("b", lmargin1=8, lmargin2=24)
        box.tag_configure("name", font=("Segoe UI", 10, "bold"))
        for section, items in notes:
            box.insert("end", section + "\n", "h")
            for name, text in items:
                box.insert("end", "•  ", "b")
                box.insert("end", name, ("b", "name"))
                box.insert("end", f" — {text}\n", "b")

    # ------------------------------------------------------------------
    # AI writer — caption stories from a prompt, via a local LLM
    # (see ai_writer.py)
    # ------------------------------------------------------------------

    def _ai_settings_dialog(self, parent: Optional[tk.Misc] = None) -> Optional[dict]:
        """Server address / model picker. Returns the saved settings, or
        None if cancelled. With `parent`, the same form is built into it
        (the Settings page) instead of a window, and returns at once."""
        settings = ai_writer.load_settings()
        embedded = parent is not None
        if embedded:
            dlg = parent
        else:
            dlg = tk.Toplevel(self.root)
            dlg.title("AI Writer Settings")
            dlg.transient(self.root)
            dlg.resizable(False, False)
        body = ttk.Frame(dlg, padding=0 if embedded else 12)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)

        ttk.Label(body, text="Runs on your own computer through any app with an "
                             "OpenAI-compatible server (Ollama, LM Studio, KoboldCpp, "
                             "llama.cpp, text-generation-webui). Start it and load a "
                             "model first.", wraplength=380, foreground="#888").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))

        ttk.Label(body, text="Server:").grid(row=1, column=0, sticky="w", pady=4)
        preset_var = tk.StringVar(value=next(
            (k for k, v in ai_writer.PRESETS.items() if v == settings["base_url"]), "Custom"))
        url_var = tk.StringVar(value=settings["base_url"])
        preset_box = ttk.Combobox(body, textvariable=preset_var, state="readonly", width=22,
                                  values=list(ai_writer.PRESETS) + ["Custom"])
        preset_box.grid(row=1, column=1, sticky="w", padx=6)

        def _on_preset(_e=None) -> None:
            if preset_var.get() in ai_writer.PRESETS:
                url_var.set(ai_writer.PRESETS[preset_var.get()])
        preset_box.bind("<<ComboboxSelected>>", _on_preset)

        ttk.Label(body, text="Address:").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Entry(body, textvariable=url_var, width=40).grid(
            row=2, column=1, columnspan=2, sticky="ew", padx=6)

        ttk.Label(body, text="API key:").grid(row=3, column=0, sticky="w", pady=4)
        key_var = tk.StringVar(value=settings["api_key"])
        ttk.Entry(body, textvariable=key_var, width=40, show="•").grid(
            row=3, column=1, columnspan=2, sticky="ew", padx=6)
        ttk.Label(body, text="(only if your server requires one)", foreground="#888").grid(
            row=4, column=1, columnspan=2, sticky="w", padx=6)

        ttk.Label(body, text="Model:").grid(row=5, column=0, sticky="w", pady=4)
        model_var = tk.StringVar(value=settings["model"])
        model_box = ttk.Combobox(body, textvariable=model_var, width=30)
        model_box.grid(row=5, column=1, sticky="ew", padx=6)
        status = ttk.Label(body, text="", foreground="#888", wraplength=380)
        status.grid(row=9, column=0, columnspan=3, sticky="w", pady=(6, 0))

        ttk.Label(body, text="Picture model:").grid(row=7, column=0, sticky="w", pady=4)
        vision_var = tk.StringVar(value=settings.get("vision_model") or self._NO_VISION)
        vision_box = tooltip(ttk.Combobox(body, textvariable=vision_var, width=30),
                             "A model that can see pictures (Moondream, LLaVA, MiniCPM-V…).\n"
                             "It describes the picture so the story can match it; the\n"
                             "writing model above still writes the story.")
        vision_box.grid(row=7, column=1, sticky="ew", padx=6)

        def _get_vision() -> None:
            if not embedded:
                dlg.grab_release()
            tag = self._ai_vision_setup_dialog()
            if dlg.winfo_exists():
                if not embedded:
                    dlg.grab_set()
                if tag:
                    vision_var.set(tag)
                    _refresh_models()
        ttk.Button(body, text="Get one…", command=_get_vision).grid(row=7, column=2, padx=(0, 6))
        ttk.Label(body, text="(optional — lets the AI look at your picture)",
                  foreground="#888").grid(row=8, column=1, columnspan=2, sticky="w", padx=6)

        def _refresh_models() -> None:
            status.config(text="Asking the server for its models…")
            url, key = url_var.get().strip(), key_var.get().strip()

            def _work() -> None:
                try:
                    models, err = ai_writer.list_models(url, key), None
                except ai_writer.AIWriterError as e:
                    models, err = [], str(e)
                self.root.after(0, lambda: _show(models, err))

            def _show(models: list, err: Optional[str]) -> None:
                if not dlg.winfo_exists():
                    return
                if err:
                    status.config(text=err)
                    return
                model_box.config(values=models)
                vision_box.config(values=[self._NO_VISION] + models)
                if models and model_var.get() not in models:
                    model_var.set(models[0])
                status.config(text=f"Connected — {len(models)} model(s) available."
                              if models else "Connected, but the server lists no models. "
                              "Load or download one in your LLM app.")
            threading.Thread(target=_work, daemon=True).start()

        ttk.Button(body, text="Refresh", command=_refresh_models).grid(row=5, column=2, padx=(0, 6))

        ttk.Label(body, text="Creativity:").grid(row=6, column=0, sticky="w", pady=4)
        temp_var = tk.DoubleVar(value=settings["temperature"])
        temp_row = ttk.Frame(body)
        temp_row.grid(row=6, column=1, columnspan=2, sticky="ew", padx=6)
        temp_label = ttk.Label(temp_row, width=4)
        ttk.Scale(temp_row, from_=0.2, to=1.5, variable=temp_var, orient="horizontal",
                  command=lambda _v: temp_label.config(text=f"{temp_var.get():.2f}")
                  ).pack(side="left", fill="x", expand=True)
        temp_label.config(text=f"{temp_var.get():.2f}")
        temp_label.pack(side="left", padx=(6, 0))

        result: list = [None]

        def _save() -> None:
            vision = vision_var.get().strip()
            new = dict(base_url=url_var.get().strip() or ai_writer.DEFAULTS["base_url"],
                       model=model_var.get().strip(), api_key=key_var.get().strip(),
                       temperature=round(float(temp_var.get()), 2),
                       vision_model="" if vision == self._NO_VISION else vision)
            try:
                ai_writer.save_settings(new)
            except OSError as e:
                messagebox.showerror("AI Writer Settings", f"Couldn't save settings: {e}",
                                     parent=dlg)
                return
            result[0] = new
            if embedded:
                status.config(text="✓ Saved.")
            else:
                dlg.destroy()

        def _auto_setup() -> None:
            if embedded:
                if self._ai_setup_dialog():
                    self._show_settings_page("ai")      # show what was installed
                return
            dlg.grab_release()
            new = self._ai_setup_dialog()
            if not dlg.winfo_exists():
                return
            if new:
                result[0] = new
                dlg.destroy()
            else:
                dlg.grab_set()

        btns = ttk.Frame(body)
        btns.grid(row=10, column=0, columnspan=3, sticky="ew", pady=(12, 0))
        ttk.Button(btns, text="Install a model for me…", command=_auto_setup).pack(side="left")
        if not embedded:
            ttk.Button(btns, text="Cancel", command=dlg.destroy).pack(side="right")
        ttk.Button(btns, text="Save", style="Accent.TButton" if embedded else "TButton",
                   command=_save).pack(side="right", padx=(0, 6))

        _refresh_models()
        if embedded:
            body.pack_configure(anchor="w", fill="none")
            return None
        dlg.grab_set()
        self.root.wait_window(dlg)
        return result[0]

    _NO_VISION = "(none)"

    def _ai_vision_setup_dialog(self) -> Optional[str]:
        """Download a picture (vision) model through Ollama. Returns its tag,
        or None if cancelled."""
        settings = ai_writer.load_settings()
        if settings["model"] and settings["base_url"] != ai_writer.PRESETS["Ollama"]:
            messagebox.showinfo(
                "Get a picture model",
                "The one-click download works with Ollama. In your own AI app, download a "
                "model that can see images (e.g. Moondream, LLaVA or MiniCPM-V), then "
                "choose it as the Picture model.", parent=self.root)
            return None
        new = self._ai_setup_dialog(role="vision_model")
        return new.get("vision_model") if new else None

    def _ai_setup_dialog(self, role: str = "model") -> Optional[dict]:
        """Offer to install Ollama and download a model — a writing model,
        or with role="vision_model" one that describes pictures. Nothing is
        downloaded until the user picks a model and presses Install.
        Returns the new settings on success, else None."""
        ram = ai_writer.total_ram_gb()
        home = os.path.expanduser("~")
        free = ai_writer.free_gb(home)
        needs_install = ai_writer.find_ollama_exe() is None and not ai_writer.ollama_running()
        vision = role == "vision_model"
        models = ai_writer.VISION_MODELS if vision else ai_writer.SETUP_MODELS

        dlg = tk.Toplevel(self.root)
        dlg.title("Get a picture model" if vision else "Set up the AI writer")
        dlg.transient(self.root)
        dlg.resizable(False, False)
        body = ttk.Frame(dlg, padding=14)
        body.pack(fill="both", expand=True)

        if vision:
            intro = ("A picture model looks at your picture and describes it, so the AI "
                     "writer can write a story that fits it. Caption Creator can set one up:"
                     "\n\n"
                     + ("  1. Download and install Ollama (free, open-source; ~1.7 GB download)\n"
                        "  2. Download the picture model you pick below\n\n"
                        if needs_install else
                        "  • Download the picture model you pick below\n\n")
                     + "It runs on this PC; your pictures never leave it.")
        else:
            intro = ("No local AI model was found. Caption Creator can set one up for you:\n\n"
                     + ("  1. Download and install Ollama (free, open-source; ~1.7 GB download)\n"
                        "  2. Download the writing model you pick below\n\n"
                        if needs_install else
                        "  • Ollama is already installed — just download the model you pick "
                        "below\n\n")
                     + "Everything runs on this PC; your prompts and stories never leave it. "
                       "These models are uncensored, so they will write explicit adult "
                       "content (never anything involving minors — the app blocks it).")
        ttk.Label(body, text=intro, wraplength=440, justify="left").pack(anchor="w")

        ttk.Label(body, text="Model:").pack(anchor="w", pady=(12, 2))
        labels = {f"{label}  ({gb:g} GB)": tag for tag, label, gb, _need in models}
        rec = ai_writer.recommended_model(ram, models)
        choice = tk.StringVar(value=next(k for k, v in labels.items() if v == rec))
        ttk.Combobox(body, textvariable=choice, state="readonly", width=62,
                     values=list(labels)).pack(anchor="w")
        fit_label = ttk.Label(body, text="", wraplength=440, justify="left")
        fit_label.pack(anchor="w", pady=(6, 0))

        def _check_fit(*_a) -> bool:
            tag = labels[choice.get()]
            _t, _l, gb, need = next(m for m in models if m[0] == tag)
            want = gb + (ai_writer.OLLAMA_INSTALL_GB if needs_install else 0) + 1
            notes, ok = [], True
            if free < want:
                ok = False
                notes.append(f"⚠ Needs about {want:.0f} GB free disk space; this PC has "
                             f"{free:.1f} GB. Free up space or pick a smaller model.")
            if ram and ram < need:
                notes.append(f"⚠ This PC has {ram:.0f} GB of RAM; this model wants {need} GB "
                             "and will be very slow or may not load.")
            if not notes:
                notes.append(f"✓ Fits this PC ({ram:.0f} GB RAM, {free:.0f} GB free disk). "
                             + ("Without a graphics card, describing a picture takes "
                                "under a minute." if vision else
                                "Without a graphics card, a story takes about a minute "
                                "to write."))
            fit_label.config(text="\n".join(notes), foreground="#888" if ok else "#c0392b")
            return ok
        choice.trace_add("write", _check_fit)
        _check_fit()

        bar = ttk.Progressbar(body, mode="determinate", maximum=1.0, length=440)
        status = ttk.Label(body, text="", foreground="#888", wraplength=440)
        btns = ttk.Frame(body)
        btns.pack(anchor="e", pady=(14, 0), side="bottom")
        cancel_btn = ttk.Button(btns, text="Cancel")
        install_btn = ttk.Button(btns, text="Install for me")
        cancel_btn.pack(side="right")
        install_btn.pack(side="right", padx=(0, 6))

        result: list = [None]
        state = {"cancel": None}

        def _progress(text: str, frac: Optional[float]) -> None:
            def _ui() -> None:
                if not dlg.winfo_exists():
                    return
                status.config(text=text)
                if frac is None:
                    if str(bar.cget("mode")) != "indeterminate":
                        bar.config(mode="indeterminate")
                        bar.start(15)
                else:
                    if str(bar.cget("mode")) != "determinate":
                        bar.stop()
                        bar.config(mode="determinate")
                    bar["value"] = frac
            self.root.after(0, _ui)

        def _install() -> None:
            if not _check_fit() and not messagebox.askyesno(
                    dlg.title(), "There may not be enough disk space. Try anyway?",
                    parent=dlg):
                return
            tag = labels[choice.get()]
            install_btn.config(state="disabled")
            bar.pack(anchor="w", pady=(12, 0))
            status.pack(anchor="w", pady=(4, 0))
            cancel = threading.Event()
            state["cancel"] = cancel
            log.info("AI_SETUP_START  model=%s role=%s install_ollama=%s", tag, role,
                     needs_install)

            def _work() -> None:
                err, settings = None, None
                try:
                    settings = ai_writer.setup_ollama(tag, _progress, cancel, role=role)
                except ai_writer.SetupCancelled:
                    err = "cancelled"
                except ai_writer.AIWriterError as e:
                    err = str(e)
                except Exception as e:
                    log.exception("AI_SETUP_ERROR")
                    err = f"Setup failed: {e}"
                self.root.after(0, lambda: _done(settings, err))

            threading.Thread(target=_work, daemon=True).start()

        def _done(settings: Optional[dict], err: Optional[str]) -> None:
            state["cancel"] = None
            log.info("AI_SETUP_DONE  ok=%s error=%s", bool(settings), err)
            if not dlg.winfo_exists():
                return
            bar.stop()
            if settings:
                result[0] = settings
                dlg.destroy()
                return
            install_btn.config(state="normal")
            if err == "cancelled":
                status.config(text="Cancelled. Press Install to resume — finished parts "
                                   "aren't downloaded again.")
            else:
                status.config(text="")
                messagebox.showerror(dlg.title(), err, parent=dlg)

        def _cancel() -> None:
            if state["cancel"] is not None:
                state["cancel"].set()
                status.config(text="Cancelling…")
            else:
                dlg.destroy()

        install_btn.config(command=_install)
        cancel_btn.config(command=_cancel)
        dlg.protocol("WM_DELETE_WINDOW", _cancel)
        dlg.grab_set()
        self.root.wait_window(dlg)
        return result[0]

    def _ensure_ai_ready(self) -> Optional[dict]:
        """Settings for a reachable model, offering the automatic setup
        (or the manual settings dialog) when there isn't one yet."""
        settings = ai_writer.load_settings()
        if settings["model"]:
            try:
                ai_writer.list_models(settings["base_url"], settings["api_key"], timeout=3)
                return settings
            except ai_writer.AIWriterError:
                # Ollama installed by us but not running (e.g. after a
                # reboot) — start it quietly instead of asking again.
                exe = ai_writer.find_ollama_exe()
                if exe and settings["base_url"] == ai_writer.PRESETS["Ollama"]:
                    try:
                        ai_writer.start_ollama(exe, wait=20)
                        return settings
                    except ai_writer.AIWriterError:
                        pass
        choice = self._ask_ai_setup_choice()
        if choice == "auto":
            return self._ai_setup_dialog()
        if choice == "manual":
            new = self._ai_settings_dialog()
            return new if new and new["model"] else None
        return None

    def _ask_ai_setup_choice(self) -> str:
        """'auto' | 'manual' | 'cancel'."""
        dlg = tk.Toplevel(self.root)
        dlg.title("Write with AI")
        dlg.transient(self.root)
        dlg.resizable(False, False)
        body = ttk.Frame(dlg, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(body, wraplength=400, justify="left",
                  text="The AI writer needs a local AI model, and none is running yet.\n\n"
                       "Install one for you now? (Already have Ollama, LM Studio or "
                       "KoboldCpp? Choose \"Use my own\" to connect to it.)").pack(anchor="w")
        result = ["cancel"]

        def _pick(v: str) -> None:
            result[0] = v
            dlg.destroy()
        btns = ttk.Frame(body)
        btns.pack(anchor="e", pady=(14, 0))
        ttk.Button(btns, text="Cancel", command=lambda: _pick("cancel")).pack(side="right")
        ttk.Button(btns, text="Use my own…", command=lambda: _pick("manual")).pack(
            side="right", padx=(0, 6))
        ttk.Button(btns, text="Install for me", command=lambda: _pick("auto")).pack(
            side="right", padx=(0, 6))
        dlg.grab_set()
        self.root.wait_window(dlg)
        return result[0]

    # ------------------------------------------------------------------
    # AI caption assistant — edit the existing caption (ai_writer.stream_edit)
    # ------------------------------------------------------------------

    def _ai_edit_target(self) -> tuple:
        """(start index, end index, text): the selection, or the whole caption."""
        box = self._text_target()
        try:
            start, end = box.index("sel.first"), box.index("sel.last")
        except tk.TclError:
            start, end = "1.0", box.index("end-1c")
        return start, end, box.get(start, end)

    def _ai_edit_targets(self) -> dict:
        """Word targets per action for the current caption/selection."""
        _s, _e, text = self._ai_edit_target()
        n = len(text.split())
        full = self._text_target().get("1.0", "end-1c")
        raw = self._gather_raw_params()
        shorten = n
        if raw is not None:
            fit = _words_that_fit(full, raw, self._min_text_px())
            overflow = len(full.split()) - fit
            shorten = max(10, int((n - overflow) * 0.9)) if overflow > 0 else max(10, int(n * 0.8))
        return {"smooth": max(1, n), "shorten": shorten,
                "expand": max(n + 40, int(n * 1.5)), "grammar": max(1, n),
                "spicy": max(n + 10, int(n * 1.2))}

    def _fill_ai_edit_menu(self) -> None:
        menu = self._ai_edit_menu
        menu.delete(0, "end")
        if self._ai_edit_cancel is not None:
            menu.add_command(label="■ Stop editing", command=self._ai_edit_cancel.set)
            return
        menu.add_command(label="🖼  Caption this picture (write a story to fit it)",
                         command=self._caption_this_picture,
                         state="normal" if self._frames else "disabled")
        menu.add_separator()
        _s, _e, text = self._ai_edit_target()
        scope = "selection" if self._text_target().tag_ranges("sel") else "caption"
        if not text.strip():
            menu.add_command(label="Type or write a caption first", state="disabled")
            return
        targets = self._ai_edit_targets()
        for key, (label, _instr) in ai_writer.EDIT_ACTIONS.items():
            if key == "shorten":
                label = f"{label} (~{targets['shorten']} words)"
            elif key == "expand":
                label = f"{label} (~{targets['expand']} words)"
            if key == "match":
                menu.add_separator()
                menu.add_command(label=label, command=lambda: self._run_ai_edit("match"),
                                 state="normal" if self._frames else "disabled")
                continue
            menu.add_command(label=label, command=lambda k=key: self._run_ai_edit(k))
        menu.add_command(label="Custom instruction…", command=lambda: self._run_ai_edit("custom"))
        menu.add_separator()
        menu.add_command(label=f"(edits the {scope}; Ctrl+Z undoes it)", state="disabled")

    def _run_ai_edit(self, action: str, custom: str = "") -> None:
        if self._ai_edit_cancel is not None:
            return
        if action == "custom" and not custom:
            custom = simpledialog.askstring(
                "Edit with AI", "How should the caption change?\n"
                "(e.g. \"make it more teasing\", \"switch to third person\")",
                parent=self.root) or ""
            if not custom.strip():
                return
        start, end, text = self._ai_edit_target()
        if not text.strip():
            return
        if action == "match" and not self._frames:
            self._toast("Match the picture", "Open the caption's picture first.")
            return
        words = self._ai_edit_targets().get(action, len(text.split()))
        settings = self._ensure_ai_ready()
        if not settings:
            return
        picture_img = picture_key = None
        appearance = ""
        if action == "match":
            # The picture model lists how the person looks; the writer then
            # corrects the story's final description to match.
            if not settings.get("vision_model"):
                tag = self._ai_vision_setup_dialog()
                if not tag:
                    return
                settings["vision_model"] = tag
            picture_img, picture_key = self._ai_picture(), self._ai_picture_key()
            cached = getattr(self, "_ai_appearance", None)
            if cached and cached[0] == picture_key:
                appearance = cached[1]
        instruction = (None if action == "match"
                       else ai_writer.edit_instruction(action, words, custom))
        # If the picture model has flagged this picture as maybe showing
        # someone under 18, nothing sexual is written about it.
        key_now = self._ai_picture_key()
        picture_minor = any(
            c and c[0] == key_now and ai_writer.picture_may_show_minor(c[1])
            for c in (getattr(self, "_ai_pic_desc", None),
                      getattr(self, "_ai_appearance", None)))
        box = self._text_target()
        # One undo step for the whole edit; streamed text goes in at a mark.
        # The old text stays until the first of the new arrives (Match the
        # picture looks at the picture first).
        box.edit_separator()
        box.config(autoseparators=False)
        box.mark_set("ai_old_start", start)
        box.mark_gravity("ai_old_start", "left")
        box.mark_set("ai_old_end", end)
        box.mark_gravity("ai_old_end", "right")
        cancel = threading.Event()
        self._ai_edit_cancel = cancel
        self._ai_edit_btn.config(text="■ AI editing…")
        self._update_editor_ai_buttons()
        label = ai_writer.EDIT_ACTIONS.get(action, ("Custom edit",))[0]
        self._status.config(text=f"AI: {label}…")
        state = {"wrote": False}

        def _append(chunk: str) -> None:
            if not state["wrote"]:
                box.delete("ai_old_start", "ai_old_end")
                box.mark_set("ai_edit", "ai_old_start")
                box.mark_gravity("ai_edit", "right")
                state["wrote"] = True
            box.insert("ai_edit", chunk)

        def _looked(desc: str) -> None:
            self._ai_appearance = (picture_key, desc)
            if self._ai_edit_cancel is cancel:
                self._status.config(text=f"AI: {label}…")

        def _work() -> None:
            err = None
            try:
                instr, minor = instruction, picture_minor
                if action == "match":
                    desc = appearance
                    if not desc:
                        self.root.after(0, lambda: self._status.config(
                            text=f"{settings['vision_model']} is looking at the picture… "
                                 "(the first run can take a while)"))
                        desc = ai_writer.describe_appearance(picture_img, settings, cancel)
                        self.root.after(0, lambda d=desc: _looked(d))
                    minor = picture_minor or ai_writer.picture_may_show_minor(desc)
                    instr = ai_writer.edit_instruction("match", words, picture=desc)
                if not cancel.is_set():
                    for chunk in ai_writer.stream_edit(text, instr, words, settings, cancel,
                                                       minor_context=minor):
                        self.root.after(0, lambda c=chunk: _append(c))
            except ai_writer.AIWriterError as e:
                err = str(e)
            except Exception as e:
                log.exception("AI_EDIT_ERROR")
                err = f"Unexpected error: {e}"
            log.info("AI_EDIT_DONE  action=%s cancelled=%s error=%s", action,
                     cancel.is_set(), bool(err))
            self.root.after(0, lambda: _finish(err))

        def _finish(err: Optional[str]) -> None:
            self._ai_edit_cancel = None
            self._ai_edit_btn.config(text="✨ AI Edit")
            self._update_editor_ai_buttons()
            if state["wrote"] and (err or cancel.is_set()):
                # Put the original back — a half-rewritten caption isn't useful.
                box.delete("ai_old_start", "ai_edit")
                box.insert("ai_old_start", text)
            for mark in ("ai_edit", "ai_old_start", "ai_old_end"):
                if mark in box.mark_names():
                    box.mark_unset(mark)
            box.edit_separator()
            box.config(autoseparators=True)
            self._status.config(text="AI edit stopped." if cancel.is_set() and not err
                                else ("" if err else f"AI: {label} done — Ctrl+Z to undo."))
            if err:
                messagebox.showerror("Edit with AI", err)
            self._schedule_spellcheck()
            self._sync_editor_to_caption()
            self._safe_refresh()

        threading.Thread(target=_work, daemon=True).start()

    # ------------------------------------------------------------------
    # Spell check & grammar hints (spellcheck.py) on the caption box
    # ------------------------------------------------------------------

    def _setup_spellcheck(self, box: tk.Text) -> None:
        if not hasattr(self, "_spell_var"):
            self._spell_var = tk.BooleanVar(value=True)
            self._spell_ignored: set = set()
            self._spell_job = None
        box.tag_configure("misspelled", underline=True, underlinefg="#e0393e")
        box.tag_configure("grammar", underline=True, underlinefg="#2f80ed")
        box.bind("<KeyRelease>", lambda _e: self._schedule_spellcheck(), add="+")
        box.bind("<Button-3>", lambda e: self._caption_context_menu(e))
        # Load the dictionary off the main thread so the first check is instant.
        if box is self._text_box:
            threading.Thread(target=spellcheck.available, daemon=True).start()

    def _schedule_spellcheck(self, delay_ms: int = 400) -> None:
        if getattr(self, "_spell_job", None):
            self.root.after_cancel(self._spell_job)
        self._spell_job = self.root.after(delay_ms, self._run_spellcheck)

    def _run_spellcheck(self) -> None:
        self._spell_job = None
        box = self._text_target()
        other = self._text_box if box is not self._text_box else getattr(self, "_editor_box", None)
        if other is not None:
            other.tag_remove("misspelled", "1.0", "end")
            other.tag_remove("grammar", "1.0", "end")
        box.tag_remove("misspelled", "1.0", "end")
        box.tag_remove("grammar", "1.0", "end")
        if not self._spell_var.get() or self._ai_edit_cancel is not None:
            return
        text = box.get("1.0", "end-1c")
        for start, end, word in spellcheck.misspellings(text):
            if word.lower() not in self._spell_ignored:
                box.tag_add("misspelled", f"1.0+{start}c", f"1.0+{end}c")
        self._grammar_issues = spellcheck.grammar_issues(text)
        for start, end, _fix, _msg in self._grammar_issues:
            box.tag_add("grammar", f"1.0+{start}c", f"1.0+{end}c")

    def _caption_context_menu(self, event) -> str:
        box = event.widget if isinstance(event.widget, tk.Text) else self._text_target()
        index = box.index(f"@{event.x},{event.y}")
        menu = tk.Menu(self.root, tearoff=False)
        tags = box.tag_names(index)
        if "misspelled" in tags:
            start, end = box.tag_prevrange("misspelled", f"{index}+1c")
            word = box.get(start, end)
            options = spellcheck.suggestions(word)
            for option in options:
                menu.add_command(label=option, font=("TkDefaultFont", 9, "bold"),
                                 command=lambda o=option, s=start, e=end: self._replace_text(s, e, o))
            if not options:
                menu.add_command(label="(no suggestions)", state="disabled")
            menu.add_command(label=f"Add “{word}” to dictionary",
                             command=lambda w=word: (spellcheck.add_to_dictionary(w),
                                                     self._run_spellcheck()))
            menu.add_command(label="Ignore", command=lambda w=word: (
                self._spell_ignored.add(w.lower()), self._run_spellcheck()))
            menu.add_separator()
        elif "grammar" in tags:
            offset = len(box.get("1.0", index))
            for start, end, fix, msg in getattr(self, "_grammar_issues", []):
                if start <= offset < end or (start == offset and end == offset):
                    shown = fix.strip() or "remove extra space"
                    menu.add_command(label=f"Change to “{shown}”", font=("TkDefaultFont", 9, "bold"),
                                     command=lambda s=start, e=end, f=fix: self._replace_text(
                                         f"1.0+{s}c", f"1.0+{e}c", f))
                    menu.add_command(label=msg, state="disabled")
                    menu.add_separator()
                    break
        menu.add_command(label="Undo", accelerator="Ctrl+Z",
                         command=lambda: self._text_edit("edit_undo"))
        menu.add_command(label="Redo", accelerator="Ctrl+Y",
                         command=lambda: self._text_edit("edit_redo"))
        menu.add_separator()
        for label, seq in (("Cut", "<<Cut>>"), ("Copy", "<<Copy>>"), ("Paste", "<<Paste>>")):
            menu.add_command(label=label, command=lambda q=seq: (box.event_generate(q),
                                                                 self._after_caption_edit()))
        menu.add_command(label="Select All", command=lambda: box.tag_add("sel", "1.0", "end-1c"))
        menu.add_separator()
        menu.add_command(label="Fix spelling & grammar with AI",
                         command=lambda: self._run_ai_edit("grammar"))
        menu.add_checkbutton(label="Check spelling & grammar", variable=self._spell_var,
                             command=self._run_spellcheck)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    def _replace_text(self, start: str, end: str, new: str) -> None:
        box = self._text_target()
        box.edit_separator()
        box.delete(start, end)
        box.insert(start, new)
        box.edit_separator()
        self._after_caption_edit()

    def _text_edit(self, op: str) -> None:
        try:
            getattr(self._text_target(), op)()
        except tk.TclError:
            pass  # nothing to undo/redo
        self._after_caption_edit()

    def _after_caption_edit(self) -> None:
        self._schedule_spellcheck(50)
        if self._view_var.get() == "editor":
            self._schedule_editor_sync()
        else:
            self._on_text_keyrelease()

    def _authors_dialog(self, parent: tk.Misc, settings: dict, on_change) -> None:
        """Author styles: stories by one author (usually the user) and the
        style profile the AI builds from them. on_change(name) refreshes
        the Style list (name = the author to select, or None)."""
        authors = ai_writer.load_authors()
        dlg = tk.Toplevel(parent)
        dlg.title("Author styles")
        dlg.transient(parent)
        dlg.minsize(760, 520)
        body = ttk.Frame(dlg, padding=12)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(2, weight=1)
        body.rowconfigure(5, weight=1)

        left = ttk.Frame(body)
        left.grid(row=0, column=0, rowspan=8, sticky="nsw", padx=(0, 12))
        ttk.Label(left, text="Authors").pack(anchor="w")
        names_box = tk.Listbox(left, width=20, height=16, exportselection=False)
        names_box.pack(fill="y", expand=True, pady=(4, 6))
        lbtns = ttk.Frame(left)
        lbtns.pack(fill="x")

        ttk.Label(body, text="Name:").grid(row=0, column=1, sticky="w")
        name_var = tk.StringVar()
        ttk.Entry(body, textvariable=name_var, width=30).grid(row=0, column=1, sticky="w",
                                                              padx=(50, 0))
        samples_head = ttk.Frame(body)
        samples_head.grid(row=1, column=1, sticky="ew", pady=(10, 2))
        ttk.Label(samples_head, text="Their stories — paste one or more; put a line with "
                                     "just --- between stories:").pack(side="left")
        samples_box = tk.Text(body, height=12, wrap="word", relief="solid", bd=1,
                              padx=4, pady=4, undo=True)
        samples_box.grid(row=2, column=1, sticky="nsew")
        count_lbl = ttk.Label(body, style="Muted.TLabel")
        count_lbl.grid(row=3, column=1, sticky="w", pady=(2, 0))

        prof_head = ttk.Frame(body)
        prof_head.grid(row=4, column=1, sticky="ew", pady=(10, 2))
        ttk.Label(prof_head, text="Style profile (the AI writes it; edit it freely):").pack(
            side="left")
        build_btn = ttk.Button(prof_head, text="✨ Build profile", style="Small.TButton")
        build_btn.pack(side="right")
        profile_box = tk.Text(body, height=9, wrap="word", relief="solid", bd=1,
                              padx=4, pady=4, undo=True)
        profile_box.grid(row=5, column=1, sticky="nsew")
        status = ttk.Label(body, style="Muted.TLabel", wraplength=520)
        status.grid(row=6, column=1, sticky="w", pady=(6, 0))
        btns = ttk.Frame(body)
        btns.grid(row=7, column=1, sticky="e", pady=(8, 0))
        state = {"current": None, "cancel": None}

        def _samples() -> list:
            raw = samples_box.get("1.0", "end-1c")
            parts = re.split(r"^\s*---\s*$", raw, flags=re.M)
            return [s.strip() for s in parts if s.strip()]

        def _update_count(*_a) -> None:
            s = _samples()
            count_lbl.config(text=f"{len(s)} stor{'y' if len(s) == 1 else 'ies'}, "
                                  f"{sum(len(x.split()) for x in s)} words"
                                  + ("  ·  more is better — 3 or more stories works best"
                                     if len(s) < 3 else ""))
        samples_box.bind("<KeyRelease>", _update_count)

        def _refill(select: Optional[str] = None) -> None:
            names_box.delete(0, "end")
            for n in sorted(authors, key=str.lower):
                names_box.insert("end", n)
            if select in authors:
                i = sorted(authors, key=str.lower).index(select)
                names_box.selection_clear(0, "end")
                names_box.selection_set(i)
                names_box.see(i)

        def _show(name: Optional[str]) -> None:
            state["current"] = name
            a = authors.get(name or "", {})
            name_var.set(name or "")
            samples_box.delete("1.0", "end")
            samples_box.insert("1.0", "\n---\n".join(a.get("samples") or []))
            profile_box.delete("1.0", "end")
            profile_box.insert("1.0", a.get("profile") or "")
            _update_count()
            status.config(text="")

        def _on_pick(_e=None) -> None:
            sel = names_box.curselection()
            if sel:
                _show(sorted(authors, key=str.lower)[sel[0]])
        names_box.bind("<<ListboxSelect>>", _on_pick)

        def _add_files() -> None:
            paths = filedialog.askopenfilenames(
                parent=dlg, title="Add stories",
                filetypes=[("Text files", "*.txt *.md"), ("All files", "*.*")])
            added = []
            for path in paths:
                try:
                    with open(path, encoding="utf-8", errors="replace") as f:
                        added.append(f.read().strip())
                except OSError as e:
                    messagebox.showerror("Add stories", f"Couldn't read {path}:\n{e}",
                                         parent=dlg)
            if added:
                existing = samples_box.get("1.0", "end-1c").strip()
                text = "\n---\n".join(([existing] if existing else []) + added)
                samples_box.delete("1.0", "end")
                samples_box.insert("1.0", text)
                _update_count()
        ttk.Button(samples_head, text="Add .txt files…", style="Small.TButton",
                   command=_add_files).pack(side="right")

        def _build() -> None:
            samples = _samples()
            if not samples:
                status.config(text="Paste or add at least one story first.")
                return
            build_btn.config(state="disabled")
            profile_box.delete("1.0", "end")
            status.config(text=f"{settings['model']} is reading the stories… (this can take a few "
                                   "minutes on a small model)")
            cancel = threading.Event()
            state["cancel"] = cancel

            def _work() -> None:
                err = None
                try:
                    for chunk in ai_writer.stream_profile(samples, settings, cancel):
                        self.root.after(0, lambda c=chunk: profile_box.winfo_exists()
                                        and profile_box.insert("end", c))
                except ai_writer.Garbled as e:
                    err = str(e)
                    self.root.after(0, lambda: profile_box.winfo_exists()
                                    and profile_box.delete("1.0", "end"))
                except ai_writer.AIWriterError as e:
                    err = str(e)
                except Exception as e:
                    log.exception("AUTHOR_PROFILE_ERROR")
                    err = f"Unexpected error: {e}"
                self.root.after(0, lambda: _built(err))

            def _built(err: Optional[str]) -> None:
                state["cancel"] = None
                if not dlg.winfo_exists():
                    return
                build_btn.config(state="normal")
                status.config(text=err or "Profile built — read it over, fix anything that's "
                                          "off, then Save.")
            threading.Thread(target=_work, daemon=True).start()
        build_btn.config(command=_build)

        def _save() -> None:
            name = name_var.get().strip()
            if not name:
                status.config(text="Give the author a name first (your name works).")
                return
            samples = _samples()
            profile = profile_box.get("1.0", "end-1c").strip()
            if not samples and not profile:
                status.config(text="Add some stories (and build a profile) first.")
                return
            old = state["current"]
            if old and old != name:
                authors.pop(old, None)
            authors[name] = {"samples": samples, "profile": profile}
            try:
                ai_writer.save_authors(authors)
            except OSError as e:
                messagebox.showerror("Author styles", f"Couldn't save:\n{e}", parent=dlg)
                return
            state["current"] = name
            _refill(name)
            on_change(name)
            status.config(text=f"Saved. \"{ai_writer.AUTHOR_PREFIX}{name}\" is selected under "
                               "Style.")

        def _new() -> None:
            names_box.selection_clear(0, "end")
            _show(None)

        def _delete() -> None:
            name = state["current"]
            if not name or name not in authors:
                return
            if not messagebox.askyesno("Author styles", f"Delete {name}'s style?", parent=dlg):
                return
            authors.pop(name, None)
            ai_writer.save_authors(authors)
            _refill()
            _show(None)
            on_change(None)

        def _close() -> None:
            if state["cancel"] is not None:
                state["cancel"].set()
            dlg.destroy()

        ttk.Button(lbtns, text="New", command=_new).pack(side="left")
        ttk.Button(lbtns, text="Delete", command=_delete).pack(side="left", padx=(6, 0))
        ttk.Button(btns, text="Close", command=_close).pack(side="right")
        ttk.Button(btns, text="Save", style="Accent.TButton", command=_save).pack(
            side="right", padx=(0, 6))
        dlg.protocol("WM_DELETE_WINDOW", _close)
        _refill()
        if authors:
            first = sorted(authors, key=str.lower)[0]
            _refill(first)
            _show(first)
        else:
            _update_count()

    def _open_ai_writer(self) -> None:
        """Prompt → story. Opens as a panel in the Editor view, in place of
        its sidebar, so the story streams into the Editor right beside it
        (replacing or appending); the preview refreshes once it's done. In
        the Text Boxes format (no Editor) it's a window instead."""
        if getattr(self, "_ai_win", None) is not None and self._ai_win.winfo_exists():
            if self._ai_win_embedded:
                self._view_var.set("editor")
                self._apply_view()
            else:
                self._ai_win.lift()
            return
        settings = self._ensure_ai_ready()
        if not settings:
            return

        embedded = not self._overlay_mode()
        self._ai_win_embedded = embedded
        if embedded:
            self._view_var.set("editor")
            self._apply_view()
            ed = self._editor_view
            win = ttk.Frame(ed, padding=(8, 0, 8, 8))
            head = ttk.Frame(win)
            head.pack(fill="x", pady=(0, 6))
            ttk.Label(head, text="✍  Write with AI", style="Heading.TLabel").pack(side="left")
            tooltip(ttk.Button(head, text="Done", style="Small.TButton",
                               command=lambda: _close()),
                    "Back to the AI writing tools (a story being written carries on)"
                    ).pack(side="right")
            ed.itemconfigure(self._editor_side_win, window=win)
            self._editor_side_current = win
            self._editor_side_w = _EDITOR_WRITER_W
            self._layout_editor()
        else:
            win = tk.Toplevel(self.root)
            win.title("Write with AI")
            win.transient(self.root)
            win.minsize(420, 320)
        self._ai_win = win
        wrap = 400 if embedded else 460
        body = ttk.Frame(win, padding=0 if embedded else 12)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)

        ttk.Label(body, text="Describe the story — POV, who does what, how it ends, "
                             "any lines to include:", wraplength=wrap).grid(
            row=0, column=0, columnspan=2, sticky="w")
        prompt_box = tk.Text(body, width=40 if embedded else 56, height=8, wrap="word",
                             relief="solid", bd=1, padx=4, pady=4)
        prompt_box.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(4, 8))
        prompt_box.insert("1.0", getattr(self, "_ai_last_prompt", ""))
        prompt_box.focus_set()

        # Length / Style (+ Authors) / Replace or add, one to a line.
        opts = ttk.Frame(body)
        opts.grid(row=2, column=0, columnspan=2, sticky="ew")
        ttk.Label(opts, text="Length:").grid(row=0, column=0, sticky="w", pady=2)
        length_var = tk.StringVar(value=getattr(self, "_ai_last_length", "Long (~500 words)"))
        ttk.Combobox(opts, textvariable=length_var, state="readonly", width=22,
                     values=list(ai_writer.LENGTHS)).grid(row=0, column=1, sticky="w",
                                                          padx=6, pady=2)
        ttk.Label(opts, text="Style:").grid(row=1, column=0, sticky="w", pady=2)
        style_line = ttk.Frame(opts)
        style_line.grid(row=1, column=1, sticky="w", padx=6, pady=2)
        style_var = tk.StringVar(value=settings.get("style") or ai_writer.DEFAULT_STYLE)
        style_combo = ttk.Combobox(style_line, textvariable=style_var, state="readonly",
                                   width=22,
                                   values=list(ai_writer.STYLES) + ai_writer.author_style_names())
        tooltip(style_combo,
                "Smutty & casual: plain everyday words, short punchy sentences — how\n"
                "most TG captions read. Steamy romance: warmer and more emotional.\n"
                "Literary: polished prose. Author: writes like a writer whose stories\n"
                "you've added under Authors… (for example, your own).").pack(side="left")

        def _authors_changed(selected: Optional[str] = None) -> None:
            names = ai_writer.author_style_names()
            style_combo.config(values=list(ai_writer.STYLES) + names)
            if selected:
                style_var.set(ai_writer.AUTHOR_PREFIX + selected)
            elif style_var.get() not in list(ai_writer.STYLES) + names:
                style_var.set(ai_writer.DEFAULT_STYLE)
        tooltip(ttk.Button(style_line, text="Authors…", style="Small.TButton",
                           command=lambda: self._authors_dialog(win.winfo_toplevel(), settings,
                                                                _authors_changed)),
                "Teach the AI to write like an author — paste in stories you've written\n"
                "and it builds a style profile to imitate").pack(side="left", padx=(6, 0))
        ttk.Label(opts, text="Story:").grid(row=2, column=0, sticky="w", pady=2)
        mode_line = ttk.Frame(opts)
        mode_line.grid(row=2, column=1, sticky="w", padx=6, pady=2)
        mode_var = tk.StringVar(value="replace")
        ttk.Radiobutton(mode_line, text="Replace the caption", value="replace",
                        variable=mode_var).pack(side="left")
        ttk.Radiobutton(mode_line, text="Add to the end", value="append",
                        variable=mode_var).pack(side="left", padx=(8, 0))

        # X-Change: write it as an X-Change pill story. A pill is Color +
        # Duration + Flavor, with the rules from the X-Change wiki.
        genre_wrap = ttk.Frame(body)        # X-Change row, then the Genre row
        genre_wrap.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        xc_row = ttk.Frame(genre_wrap)
        xc_row.pack(fill="x")
        last = getattr(self, "_ai_last_xchange", None) or {
            "color": "Pink", "duration": "Basic", "flavor": ""}
        in_xc = self._format_var.get() == "X-Change"
        ttk.Label(xc_row, text="X-Change pill:").pack(side="left")
        xc_color = tk.StringVar(value=last["color"] if in_xc else "None")
        xc_duration = tk.StringVar(value=last["duration"])
        xc_flavor = tk.StringVar(value=last["flavor"] or "None")
        color_box = ttk.Combobox(xc_row, textvariable=xc_color, state="readonly", width=7,
                                 values=["None"] + list(ai_writer.XCHANGE_COLORS))
        tooltip(color_box, "Write an X-Change pill story. Pink: man to woman.\n"
                           "Blue: woman to man. Purple: mix and match.").pack(
            side="left", padx=(6, 0))
        dur_box = ttk.Combobox(xc_row, textvariable=xc_duration, state="readonly", width=13,
                               values=list(ai_writer.XCHANGE_DURATIONS))
        tooltip(dur_box, "Basic: 24 hours or less, no pregnancy.\n"
                         "X-Tra Strength: about 30 days (pregnancy or 12 in a row = permanent).\n"
                         "Plus: permanent.").pack(side="left", padx=(4, 0))
        flavor_box = ttk.Combobox(xc_row, textvariable=xc_flavor, state="readonly", width=14,
                                  values=["None"] + list(ai_writer.XCHANGE_FLAVORS))
        tooltip(flavor_box, "An extra effect on top (Bimbo, Compliant, Continue, Leash,\n"
                            "Breeder...). The AI is told what each one does. In the\n"
                            "X-Change format the title becomes the pill's name, e.g.\n"
                            "\"X-Change Plus Bimbo\".").pack(side="left", padx=(4, 0))

        def _sync_xc(*_a) -> None:
            on = xc_color.get() in ai_writer.XCHANGE_COLORS
            for b in (dur_box, flavor_box):
                b.config(state="readonly" if on else "disabled")
        xc_color.trace_add("write", _sync_xc)
        _sync_xc()

        # Other built-in genres (ai_writer.GENRES): the genre's world rules
        # always go to the AI; its options shape this story.
        g_row = ttk.Frame(genre_wrap)
        g_row.pack(fill="x", pady=(6, 0))
        last_g = getattr(self, "_ai_last_genre", None) or {}
        ttk.Label(g_row, text="Genre:").pack(side="left")
        genre_var = tk.StringVar(value=last_g.get("name") or "None")
        genre_box = ttk.Combobox(g_row, textvariable=genre_var, state="readonly", width=12,
                                 values=["None"] + list(ai_writer.GENRES))
        tooltip(genre_box, "Write a story in a built-in TG genre. Auto Closet: a smart\n"
                           "wardrobe that scans, transforms and dresses whoever's inside.").pack(
            side="left", padx=(6, 0))
        # The genre's options: a grid under the Genre row, three to a line, so
        # a genre with many options (TG Virus has ten) doesn't stretch the window.
        g_opts = ttk.Frame(genre_wrap)
        g_opts.pack(fill="x", pady=(2, 0))
        g_vars: dict = {}

        def _sync_genre(*_a) -> None:
            for w in g_opts.winfo_children():
                w.destroy()
            g_vars.clear()
            name = genre_var.get()
            if name not in ai_writer.GENRES:
                return
            if xc_color.get() in ai_writer.XCHANGE_COLORS:
                xc_color.set("None")          # one genre at a time
            for i, (key, (label, table)) in enumerate(ai_writer.GENRES[name][1].items()):
                row, col = divmod(i, 2 if embedded else 3)
                ttk.Label(g_opts, text=label + ":").grid(row=row, column=col * 2, sticky="e",
                                                        padx=(8 if col else 0, 2), pady=1)
                var = tk.StringVar(value=last_g.get(key) if last_g.get("name") == name
                                   and last_g.get(key) else ai_writer.RANDOM)
                tooltip(ttk.Combobox(g_opts, textvariable=var, state="readonly", width=16,
                                     values=[ai_writer.RANDOM, "Any"] + list(table)),
                        "Random: picked for you each time.  Any: left to the AI.").grid(
                    row=row, column=col * 2 + 1, sticky="w", pady=1)
                g_vars[key] = var
        genre_var.trace_add("write", _sync_genre)

        def _xc_clears_genre(*_a) -> None:
            if xc_color.get() in ai_writer.XCHANGE_COLORS and genre_var.get() != "None":
                genre_var.set("None")
        xc_color.trace_add("write", _xc_clears_genre)
        _sync_genre()

        # The picture: a vision model describes it (editable) and the story
        # is written to fit.
        pic = ttk.Frame(body)
        pic.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        pic.columnconfigure(0, weight=1)
        look_var = tk.BooleanVar(value=bool(self._frames) and getattr(
            self, "_ai_look", bool(settings.get("vision_model"))))
        pic_head = ttk.Frame(pic)
        pic_head.grid(row=0, column=0, sticky="ew")
        tooltip(ttk.Checkbutton(pic_head, text="Write to fit the picture", variable=look_var),
                "A picture model looks at your picture and describes it, and the\n"
                "story is written to match. Edit the description if it's off.").pack(
            side="left")
        describe_btn = ttk.Button(pic_head, text="Describe picture", style="Small.TButton")
        describe_btn.pack(side="right")
        pic_box = tk.Text(pic, width=40 if embedded else 56, height=3, wrap="word",
                          relief="solid", bd=1,
                          padx=4, pady=4)
        pic_box.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        pic_hint = Placeholder(pic_box, "What's in the picture — filled in by Describe "
                                        "picture, or type it yourself")
        cached = getattr(self, "_ai_pic_desc", None)
        if cached and cached[0] == self._ai_picture_key():
            pic_box.insert("1.0", cached[1])
            pic_hint.update()

        def _sync_pic_row(*_a) -> None:
            on = look_var.get() and bool(self._frames)
            pic_box.config(state="normal" if on else "disabled")
            describe_btn.config(state="normal" if self._frames else "disabled")
        look_var.trace_add("write", _sync_pic_row)

        model_label = ttk.Label(body, foreground="#888")
        model_label.grid(row=5, column=0, sticky="w", pady=(8, 0))

        def _show_models() -> None:
            text = f"Model: {settings['model']}"
            if settings.get("vision_model"):
                text += f"  ·  Picture: {settings['vision_model']}"
            model_label.config(text=text)
        _show_models()

        def _change_settings() -> None:
            if embedded:
                # The Settings page; Write picks up what's saved there.
                self._open_settings_page("ai")
                return
            new = self._ai_settings_dialog()
            if new:
                settings.update(new)
                _show_models()
        ttk.Button(body, text="Settings…", command=_change_settings).grid(
            row=5, column=1, sticky="e", pady=(8, 0))

        status = ttk.Label(body, text="", foreground="#888", wraplength=wrap)
        status.grid(row=6, column=0, columnspan=2, sticky="w", pady=(6, 0))
        btns = ttk.Frame(body)
        btns.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        ttk.Label(btns, text="Takes:").pack(side="left")
        takes_var = tk.StringVar(value=str(getattr(self, "_ai_last_takes", 1)))
        tooltip(ttk.Combobox(btns, textvariable=takes_var, values=("1", "2", "3"),
                             state="readonly", width=3),
                "Write 2 or 3 versions one after another, then pick the one you like\n"
                "(more takes replace the caption)").pack(side="left", padx=(6, 0))
        takes_row = ttk.Frame(body)        # shown once there's more than one take
        gen_btn = ttk.Button(btns, text="✍  Write", style="Accent.TButton")
        tooltip(gen_btn, "Write the story  (Ctrl+Enter)")
        stop_btn = ttk.Button(btns, text="Stop", state="disabled")
        if not embedded:
            ttk.Button(btns, text="Close", command=lambda: _close()).pack(side="right")
        stop_btn.pack(side="right", padx=(0, 6))
        gen_btn.pack(side="right", padx=(0, 6))

        state = self._writer_state = {"cancel": None, "words": 0, "takes": [],
                                      "takes_left": 0}
        take_var = tk.IntVar(value=0)

        def _show_take() -> None:
            """Put the chosen take into the caption (one undo step)."""
            i = take_var.get()
            target = state.get("target") or self._text_target()
            if not (0 <= i < len(state["takes"])) or not target.winfo_exists():
                return
            target.edit_separator()
            target.delete("1.0", "end")
            target.insert("1.0", state["takes"][i])
            target.edit_separator()
            self._sync_editor_to_caption()
            self._safe_refresh()

        def _show_takes_row() -> None:
            for w in takes_row.winfo_children():
                w.destroy()
            if len(state["takes"]) < 2:
                takes_row.grid_remove()
                return
            ttk.Label(takes_row, text="Pick a take:").pack(side="left")
            for i in range(len(state["takes"])):
                ttk.Radiobutton(takes_row, text=f"Take {i + 1}", value=i, variable=take_var,
                                style="View.Toolbutton", command=_show_take).pack(
                    side="left", padx=(6, 0))
            take_var.set(len(state["takes"]) - 1)
            takes_row.grid(row=8, column=0, columnspan=2, sticky="w", pady=(8, 0))

        def _append(chunk: str) -> None:
            state["target"].insert("end-1c", chunk)
            state["target"].see("end")
            state["words"] += chunk.count(" ")
            status.config(text=f"Writing… ~{state['words']} words")

        def _finish(err: Optional[str], cancelled: bool, blocked: bool = False) -> None:
            state["cancel"] = None
            target = state.get("target") or self._text_box
            if (not err and not blocked and state.get("xchange")
                    and self._format_var.get() == "X-Change"):
                # The X-Change title names the pill ("X-Change Plus Bimbo"),
                # and the panel takes that pill color's preset.
                pill = state["xchange"]
                self._header_text_box.delete("1.0", "end")
                self._header_text_box.insert("1.0", ai_writer.xchange_title(pill))
                if pill["color"] in _PILL_PRESETS:
                    self._apply_preset(*_PILL_PRESETS[pill["color"]])
                self._safe_refresh()
            if target.winfo_exists():
                if blocked:
                    # Take back whatever of the blocked reply was written
                    # (the run is one undo step), restoring the caption.
                    try:
                        target.edit_undo()
                    except tk.TclError:
                        pass
                target.edit_separator()
                target.config(autoseparators=True)
                self._schedule_spellcheck()
                self._sync_editor_to_caption()
            ok = not err and not blocked and not cancelled
            if ok and target.winfo_exists():
                state["takes"].append(target.get("1.0", "end-1c"))
            if ok and state["takes_left"] > 0 and win.winfo_exists():
                state["takes_left"] -= 1
                status.config(text=f"Take {len(state['takes'])} done — writing take "
                                   f"{len(state['takes']) + 1}…")
                self.root.after(200, _generate)
                return
            state["takes_left"] = 0
            if win.winfo_exists():
                _busy(False)
                _show_takes_row()
                if err:
                    status.config(text="")
                    messagebox.showerror("Write with AI", err, parent=win)
                elif len(state["takes"]) > 1 and not cancelled:
                    status.config(text=f"{len(state['takes'])} takes — pick one below; "
                                       "you can switch back and forth.")
                else:
                    status.config(text="Stopped." if cancelled else
                                  "Done — edit the caption freely, or Write again for "
                                  "another take.")
            self._safe_refresh()

        def _busy(on: bool) -> None:
            gen_btn.config(state="disabled" if on else "normal")
            stop_btn.config(state="normal" if on else "disabled")
            describe_btn.config(state="disabled" if on or not self._frames else "normal")

        def _describe(then=None) -> None:
            """Ask the picture model for a description, put it in the box,
            then call `then` (the story run) if given."""
            if not self._frames:
                return
            if not settings.get("vision_model"):
                tag = self._ai_vision_setup_dialog()
                if not tag or not win.winfo_exists():
                    return
                settings["vision_model"] = tag
                _show_models()
            img, key = self._ai_picture(), self._ai_picture_key()
            _busy(True)
            status.config(text=f"{settings['vision_model']} is looking at the picture… "
                               "(the first run can take a while as the model loads)")
            cancel = threading.Event()
            state["cancel"] = cancel

            def _work() -> None:
                err, text = None, ""
                try:
                    text = ai_writer.describe_image(img, settings, cancel)
                except ai_writer.AIWriterError as e:
                    err = str(e)
                except Exception as e:
                    log.exception("AI_DESCRIBE_ERROR")
                    err = f"Unexpected error: {e}"
                log.info("AI_DESCRIBE_DONE  model=%s error=%s", settings["vision_model"],
                         bool(err))
                self.root.after(0, lambda: _described(text, err, cancel.is_set(), key))

            def _described(text: str, err: Optional[str], cancelled: bool, key) -> None:
                state["cancel"] = None
                if not win.winfo_exists():
                    return
                _busy(False)
                if err:
                    status.config(text="")
                    messagebox.showerror("Describe picture", err, parent=win)
                    return
                if cancelled:
                    status.config(text="Stopped.")
                    return
                pic_box.config(state="normal")
                pic_box.delete("1.0", "end")
                pic_box.insert("1.0", text)
                pic_hint.update()
                self._ai_pic_desc = (key, text)
                status.config(text=(
                    "The picture model thinks this person may be under 18, so the story "
                    "will be kept non-sexual." if ai_writer.picture_may_show_minor(text)
                    else "Described — edit it if anything's wrong."))
                if then is not None:
                    then()
            threading.Thread(target=_work, daemon=True).start()

        describe_btn.config(command=_describe)
        _sync_pic_row()

        def _generate() -> None:
            prompt = prompt_box.get("1.0", "end-1c").strip()
            if not prompt:
                status.config(text="Type a prompt first.")
                return
            self._ai_last_prompt = prompt
            self._ai_last_length = length_var.get()
            if embedded:                     # anything changed on the Settings page
                settings.update({k: v for k, v in ai_writer.load_settings().items()
                                 if k != "style"})
                _show_models()
            if settings.get("style") != style_var.get():
                settings["style"] = style_var.get()
                stored = ai_writer.load_settings()
                stored["style"] = style_var.get()
                ai_writer.save_settings(stored)
            self._ai_look = look_var.get()
            picture = ""
            if look_var.get() and self._frames:
                picture = pic_box.get("1.0", "end-1c").strip()
                if not picture:
                    _describe(then=_generate)
                    return
                self._ai_pic_desc = (self._ai_picture_key(), picture)
            words = ai_writer.LENGTHS.get(length_var.get(), 500)
            xchange = None
            if xc_color.get() in ai_writer.XCHANGE_COLORS:
                flavor = xc_flavor.get()
                xchange = {"color": xc_color.get(), "duration": xc_duration.get(),
                           "flavor": flavor if flavor in ai_writer.XCHANGE_FLAVORS else ""}
                self._ai_last_xchange = xchange
            state["xchange"] = xchange
            genre = None
            if not xchange and genre_var.get() in ai_writer.GENRES:
                genre = {"name": genre_var.get()}
                genre.update({k: ("" if v.get() == "Any" else v.get())
                              for k, v in g_vars.items()})
                self._ai_last_genre = genre
            # The whole run (clear + every streamed chunk) is one undo step,
            # written into whichever caption editor is showing.
            target = self._text_target()
            state["target"] = target
            target.edit_separator()
            target.config(autoseparators=False)
            if mode_var.get() == "replace":
                target.delete("1.0", "end")
            elif target.get("1.0", "end-1c").strip():
                target.insert("end-1c", "\n\n")
            _busy(True)
            state["words"] = 0
            status.config(text=f"Waiting for {settings['model']}… (the first run can "
                               "take a while as the model loads)")
            cancel = threading.Event()
            state["cancel"] = cancel

            def _work() -> None:
                err, blocked = None, False
                try:
                    for chunk in ai_writer.stream_story(prompt, words, settings, cancel,
                                                        picture=picture, xchange=xchange,
                                                        genre=genre):
                        self.root.after(0, lambda c=chunk: _append(c))
                except (ai_writer.ContentBlocked, ai_writer.Garbled) as e:
                    # Either way, what was written is taken back.
                    err, blocked = str(e), True
                except ai_writer.AIWriterError as e:
                    err = str(e)
                except Exception as e:
                    log.exception("AI_WRITER_ERROR")
                    err = f"Unexpected error: {e}"
                log.info("AI_WRITER_DONE  model=%s cancelled=%s error=%s blocked=%s",
                         settings["model"], cancel.is_set(), bool(err), blocked)
                self.root.after(0, lambda: _finish(err, cancel.is_set(), blocked))

            threading.Thread(target=_work, daemon=True).start()

        def _stop() -> None:
            if state["cancel"] is not None:
                state["cancel"].set()
                status.config(text="Stopping…")

        def _close() -> None:
            if not embedded:
                _stop()
            self._ai_win = None
            self._writer_api = None
            if embedded:
                # Back to the sidebar. A story still being written carries
                # on into the Editor (its callbacks check win exists).
                ed = self._editor_view
                ed.itemconfigure(self._editor_side_win, window=self._editor_side)
                self._editor_side_current = self._editor_side
                self._editor_side_w = _EDITOR_SIDEBAR_W
                self._layout_editor()
            win.destroy()

        def _write() -> None:
            n = int(takes_var.get() or 1)
            self._ai_last_takes = n
            state["takes"], state["takes_left"] = [], n - 1
            if n > 1:
                mode_var.set("replace")      # takes are whole stories to choose from
            _show_takes_row()
            _generate()

        gen_btn.config(command=_write)
        stop_btn.config(command=_stop)
        if not embedded:
            win.protocol("WM_DELETE_WINDOW", _close)
        prompt_box.bind("<Control-Return>", lambda _e: (_write(), "break")[1])
        # For "Caption this picture" (_caption_this_picture).
        self._writer_api = {"write": _write, "prompt_box": prompt_box, "look_var": look_var}

    _ONE_STEP_PROMPT = ("A transformation caption story that fits the picture: who she is "
                        "now, how she got this way, and a teasing last line.")

    def _caption_this_picture(self) -> None:
        """One step: the picture model describes the picture and the AI
        writes a caption story to fit it (in the Write with AI panel, with
        the usual style, length and takes)."""
        if not self._frames:
            self._toast("Caption this picture", "Open a picture first.")
            return
        self._open_ai_writer()
        api = getattr(self, "_writer_api", None)
        if not api or getattr(self, "_ai_win", None) is None:
            return                              # not set up (or cancelled)
        box = api["prompt_box"]
        if not box.get("1.0", "end-1c").strip():
            box.insert("1.0", self._ONE_STEP_PROMPT)
        api["look_var"].set(True)
        api["write"]()

    def _set_theme(self, name: str) -> None:
        if name == self._theme_name:
            return
        self._theme_name = name
        themes.save_theme(name)
        self._apply_theme(name)

    def _apply_theme(self, name: str) -> None:
        """Re-theme every ttk widget (instant, since Style is global) and
        recolor the handful of classic (non-ttk) widgets this app holds
        direct references to — option_add() set inside themes.apply() only
        affects widgets created after this call, so anything already built
        needs to be touched by hand. Any dialog not currently open (DA
        Settings, Find Online, etc.) simply gets built with the new colors
        correctly the next time it's opened."""
        themes.apply(self.root, self._style, name)
        colors = themes.classic_colors(name)
        self._right_frame.configure(bg=colors["bg"])
        self._fmt_bar.configure(bg=colors["bg"])
        self._orient_row.configure(bg=colors["bg"])
        self._vertical_switch.set_bg(colors["bg"])
        self._pill_frame.configure(bg=colors["bg"])
        for box in (self._text_box, self._header_text_box, self._footer_text_box,
                    self._editor_box):
            box.configure(bg=colors["input_bg"], fg=colors["fg"], insertbackground=colors["fg"])
        for rw in getattr(self, "_chat_row_widgets", []):
            rw["text"].configure(bg=colors["input_bg"], fg=colors["fg"], insertbackground=colors["fg"])
        if getattr(self, "_editor_preview", None) is not None:
            self._editor_preview.configure(bg=self._card_bg())
        for ph in (getattr(self, "_editor_placeholder", None),
                   getattr(self, "_caption_placeholder", None)):
            if ph is not None:
                ph.update()
        self._canvas.configure(bg=themes.accent(name)["canvas"])
        self._retint_icons()
        if getattr(self, "_ai_recolor", None):
            self._ai_recolor()
        for sf in getattr(self, "_tab_scrolls", []) + [getattr(self, "_settings_scroll", None)]:
            if sf is not None:
                sf._match_bg()
        if getattr(self, "_wl_big", None) is not None:
            self._wl_big.configure(bg=colors["bg"])
            self._wl_results_scroll._match_bg()
            for btn in self._wl_image_buttons:
                if btn.winfo_exists() and btn is not self._wl_sel_btn:
                    btn.configure(bg=colors["bg"])
        if getattr(self, "_editor_view", None) is not None:
            self._load_wallpaper()  # re-dim toward the new theme's background

    # ------------------------------------------------------------------
    # Create Animation — bring a still picture to life, or change one
    # picture into another (see animate.py). The result is saved as a
    # lossless animated WebP in animations/ and opened like any GIF.
    # ------------------------------------------------------------------

    _ANIM_DIR = os.path.join(BASE_DIR, "animations")
    _SMOKE_PRESETS = ("#ff5fb0", "#b05cc9", "#4f7dff", "#ffffff", "#202024")

    def _create_animation_dialog(self) -> None:
        if getattr(self, "_anim_win", None) is not None and self._anim_win.winfo_exists():
            self._anim_win.lift()
            return
        # Sensible starting pictures: a before & after pair turns into a
        # before → after transition; otherwise the open (still) picture.
        current = self._source_path if self._frames and getattr(self, "_source_path", None) \
            else None
        pics = {"a": current, "b": None}
        mode0 = "still"
        if current and self._ba_on_var.get() and self._before_path:
            pics.update(a=self._before_path, b=current)
            mode0 = "transition"

        win = tk.Toplevel(self.root)
        self._anim_win = win
        win.title("Create Animation")
        win.transient(self.root)
        win.resizable(False, False)
        body = ttk.Frame(win, padding=14)
        body.pack(fill="both", expand=True)
        left = ttk.Frame(body)
        left.grid(row=0, column=0, sticky="nw")
        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky="n", padx=(16, 0))

        mode_var = tk.StringVar(value=mode0)
        modes = ttk.Frame(left)
        modes.pack(anchor="w")
        ttk.Radiobutton(modes, text="Bring one picture to life", value="still",
                        variable=mode_var).pack(anchor="w")
        ttk.Radiobutton(modes, text="Change one picture into another", value="transition",
                        variable=mode_var).pack(anchor="w")
        tooltip(ttk.Radiobutton(modes, text="Describe it — the AI plans it", value="describe",
                                variable=mode_var),
                "Say what should happen; your AI writer turns it into zooms, pans,\n"
                "shakes, flashes and transitions, one after another.").pack(anchor="w")
        tooltip(ttk.Radiobutton(modes, text="AI video (ComfyUI)", value="comfy",
                                variable=mode_var),
                "Real AI-generated motion from a ComfyUI server with a strong\n"
                "graphics card (on this PC, another PC, or a rented one).").pack(anchor="w")

        picf = ttk.LabelFrame(left, text="Pictures", padding=8)
        picf.pack(fill="x", pady=(10, 0))
        names = {}

        def _name(key: str) -> str:
            p = pics[key]
            return os.path.basename(p) if p else "(choose one)"

        def _choose(key: str) -> None:
            path = filedialog.askopenfilename(
                parent=win, title="Choose a picture",
                filetypes=[("Pictures", "*.png *.jpg *.jpeg *.webp *.bmp *.gif"),
                           ("All files", "*.*")])
            if path:
                pics[key] = path
                names[key].config(text=_name(key))
                _schedule()

        def _swap() -> None:
            pics["a"], pics["b"] = pics["b"], pics["a"]
            for k in ("a", "b"):
                names[k].config(text=_name(k))
            _schedule()

        def _clear_b() -> None:
            pics["b"] = None
            names["b"].config(text=_name("b"))
            _schedule()

        rows = {}
        b_label = None
        for r, (key, label) in enumerate((("a", "First:"), ("b", "Then:"))):
            lbl = ttk.Label(picf, text=label)
            lbl.grid(row=r, column=0, sticky="w", pady=2)
            if key == "b":
                b_label = lbl
            names[key] = ttk.Label(picf, text=_name(key), width=26, style="Muted.TLabel")
            names[key].grid(row=r, column=1, sticky="w", padx=6)
            ttk.Button(picf, text="Choose…", style="Small.TButton",
                       command=lambda k=key: _choose(k)).grid(row=r, column=2)
            rows[key] = [w for w in picf.grid_slaves(row=r)]
        clear_b = tooltip(ttk.Button(picf, text="✕", width=2, style="Small.TButton",
                                     command=_clear_b), "Don't use a second picture")
        clear_b.grid(row=1, column=4, padx=(2, 0))
        rows["b"].append(clear_b)
        swap_btn = tooltip(ttk.Button(picf, text="⇅", width=3, style="Small.TButton",
                                      command=_swap), "Swap the two pictures")
        swap_btn.grid(row=0, column=3, rowspan=2, padx=(4, 0))

        # Effect choice — a separate list for each mode.
        eff = ttk.Frame(left)
        eff.pack(fill="x", pady=(10, 0))
        ttk.Label(eff, text="Effect:").pack(side="left")
        still_var = tk.StringVar(value="Slow zoom in")
        trans_var = tk.StringVar(value="Crossfade")
        effect_box = ttk.Combobox(eff, state="readonly", width=22)
        effect_box.pack(side="left", padx=(6, 0))

        smoke_color = [recent_store.get_setting("anim_smoke_color", animate.DEFAULT_SMOKE)
                       or animate.DEFAULT_SMOKE]
        smoke_row = ttk.Frame(left)
        ttk.Label(smoke_row, text="Smoke color:").pack(side="left")
        smoke_btn = tk.Button(smoke_row, width=4, relief="groove", bg=smoke_color[0])
        smoke_btn.pack(side="left", padx=(6, 8))

        def _set_smoke(color: str) -> None:
            smoke_color[0] = color
            smoke_btn.config(bg=color, activebackground=color)
            recent_store.set_setting("anim_smoke_color", color)
            _schedule()

        def _pick_smoke() -> None:
            picked = colorchooser.askcolor(color=smoke_color[0], title="Smoke color",
                                           parent=win)[1]
            if picked:
                _set_smoke(picked)
        smoke_btn.config(command=_pick_smoke)
        for c in self._SMOKE_PRESETS:
            # A thin outline so the black and white presets show on any theme.
            tk.Button(smoke_row, width=2, relief="flat", bg=c, activebackground=c,
                      highlightthickness=1, highlightbackground="#8a8a8a",
                      command=lambda col=c: _set_smoke(col)).pack(side="left", padx=1)

        # Options for each mode.
        still_opts = ttk.Frame(left)
        length_var = tk.DoubleVar(value=3.0)
        strength_var = tk.DoubleVar(value=0.5)
        bounce_var = tk.BooleanVar(value=True)
        face_var = tk.BooleanVar(value=True)
        r = ttk.Frame(still_opts)
        r.pack(anchor="w", pady=2)
        ttk.Label(r, text="Length:").pack(side="left")
        ttk.Spinbox(r, from_=1, to=6, increment=0.5, width=5, textvariable=length_var).pack(
            side="left", padx=(6, 2))
        ttk.Label(r, text="s").pack(side="left")
        ttk.Label(r, text="Strength:").pack(side="left", padx=(14, 4))
        ttk.Scale(r, from_=0.0, to=1.0, variable=strength_var, length=110).pack(side="left")
        bounce_check = tooltip(
            ttk.Checkbutton(still_opts, text="Play forwards, then back (loops smoothly)",
                            variable=bounce_var),
            "Otherwise the GIF jumps back to the start when it loops.")
        bounce_check.pack(anchor="w", pady=2)
        ttk.Checkbutton(still_opts, text="Zoom toward the face", variable=face_var).pack(
            anchor="w", pady=2)

        trans_opts = ttk.Frame(left)
        hold_a_var = tk.DoubleVar(value=1.0)
        change_var = tk.DoubleVar(value=1.5)
        hold_b_var = tk.DoubleVar(value=1.5)
        loop_var = tk.BooleanVar(value=True)
        r = ttk.Frame(trans_opts)
        r.pack(anchor="w", pady=2)
        for label, var, lo, hi in (("Show first", hold_a_var, 0.2, 10),
                                   ("Change", change_var, 0.3, 4),
                                   ("Show second", hold_b_var, 0.2, 10)):
            ttk.Label(r, text=label + ":").pack(side="left")
            ttk.Spinbox(r, from_=lo, to=hi, increment=0.25, width=5, textvariable=var).pack(
                side="left", padx=(4, 2))
            ttk.Label(r, text="s").pack(side="left", padx=(0, 10))
        ttk.Checkbutton(trans_opts, text="Change back afterwards (loops smoothly)",
                        variable=loop_var).pack(anchor="w", pady=2)

        # Describe it: the AI writer plans a storyboard (animate.PLAN_GUIDE).
        desc_opts = ttk.Frame(left)
        ttk.Label(desc_opts, text="What should happen?").pack(anchor="w")
        desc_box = tk.Text(desc_opts, width=46, height=4, wrap="word", relief="solid", bd=1,
                           padx=4, pady=4)
        desc_box.pack(anchor="w", fill="x", pady=(2, 4))
        desc_box.insert("1.0", getattr(self, "_anim_last_desc", ""))
        Placeholder(desc_box, "e.g. hold on her for a second, slowly zoom into her face, "
                              "then a purple smoke bomb reveals the after picture")
        plan_row = ttk.Frame(desc_opts)
        plan_row.pack(anchor="w", fill="x")
        plan_btn = ttk.Button(plan_row, text="Plan it", style="Small.TButton")
        plan_btn.pack(side="left")
        plan_model = ttk.Label(plan_row, style="Muted.TLabel", text="")
        plan_model.pack(side="left", padx=(8, 0))
        plan_label = ttk.Label(desc_opts, text="", justify="left", wraplength=470)
        plan_label.pack(anchor="w", pady=(6, 2))
        desc_loop_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(desc_opts, text="End where it starts (loops smoothly)",
                        variable=desc_loop_var).pack(anchor="w", pady=2)
        plan = {"steps": None}

        # AI video: a ComfyUI server makes real motion (comfy_client).
        comfy_opts = ttk.Frame(left)
        ttk.Label(comfy_opts, text="Describe the motion:").pack(anchor="w")
        comfy_box = tk.Text(comfy_opts, width=46, height=4, wrap="word", relief="solid", bd=1,
                            padx=4, pady=4)
        comfy_box.pack(anchor="w", fill="x", pady=(2, 4))
        comfy_box.insert("1.0", getattr(self, "_anim_last_comfy", ""))
        Placeholder(comfy_box, "e.g. she turns to the camera and smiles, her hair blowing "
                               "in the wind, slow and dreamy")
        comfy_row = ttk.Frame(comfy_opts)
        comfy_row.pack(anchor="w", fill="x")
        comfy_status = ttk.Label(comfy_row, style="Muted.TLabel", wraplength=400,
                                 justify="left")
        comfy_status.pack(side="left")
        match_var = tk.BooleanVar(value=True)
        tooltip(ttk.Checkbutton(comfy_opts, text="Use my picture's shape",
                                variable=match_var),
                "Sets the workflow's width and height to your picture's shape\n"
                "(same number of pixels as the workflow asks for).").pack(anchor="w", pady=2)

        def _show_comfy() -> None:
            cfg = self._comfy_settings()
            wf = os.path.basename(cfg["workflow"]) if cfg["workflow"] else "no workflow yet"
            mode = "explicit allowed" if cfg["allow_explicit"] else "suggestive only"
            comfy_status.config(text=f"ComfyUI at {cfg['url']} · {wf} · {mode}")

        def _comfy_setup() -> None:
            self._comfy_settings_dialog(parent=win)
            if win.winfo_exists():
                _show_comfy()
                _schedule()
        ttk.Button(comfy_row, text="Set up…", style="Small.TButton",
                   command=_comfy_setup).pack(side="right")
        _show_comfy()

        fps_row = ttk.Frame(left)
        fps_row.pack(fill="x", pady=(6, 0), side="bottom")
        ttk.Label(fps_row, text="Smoothness:").pack(side="left")
        fps_var = tk.StringVar(value="12 frames/s")
        tooltip(ttk.Combobox(fps_row, textvariable=fps_var, state="readonly", width=12,
                             values=["8 frames/s", "10 frames/s", "12 frames/s",
                                     "15 frames/s", "20 frames/s"]),
                "More frames per second plays smoother but makes a bigger GIF.").pack(
            side="left", padx=(6, 0))

        # Preview (small, plays in a loop) on the right.
        canvas_bg = themes.accent(self._theme_name)
        holder = tk.Frame(right, width=330, height=250, bg=canvas_bg["canvas"])
        holder.pack_propagate(False)
        holder.pack()
        preview = tk.Label(holder, bg=canvas_bg["canvas"], fg=canvas_bg["canvas_fg"])
        preview.pack(expand=True, fill="both")
        info = ttk.Label(right, style="Muted.TLabel", text="")
        info.pack(anchor="w", pady=(6, 0))
        state = {"gen": 0, "job": None, "play": None, "frames": [], "durs": [], "i": 0,
                 "imgs": [], "busy": False}

        def _fps() -> float:
            return float(fps_var.get().split()[0])

        def _num(var: tk.Variable, default: float, lo: float, hi: float) -> float:
            try:
                return max(lo, min(hi, float(var.get())))
            except (tk.TclError, ValueError):
                return default

        def _settings() -> Optional[dict]:
            """Everything needed to make the animation, or None if a picture
            is missing."""
            mode = mode_var.get()
            if not pics["a"] or (mode == "transition" and not pics["b"]):
                return None
            if mode == "describe":
                if not plan["steps"]:
                    return None
                return dict(mode=mode, a=pics["a"], b=pics["b"], steps=plan["steps"],
                            loop=desc_loop_var.get(), fps=_fps(), label="AI animation")
            if mode == "comfy":
                return dict(mode=mode, a=pics["a"], b=pics["b"], label="AI video",
                            prompt=comfy_box.get("1.0", "end-1c").strip(),
                            match=match_var.get())
            if mode == "still":
                return dict(mode=mode, a=pics["a"],
                            effect=animate.STILL_EFFECTS[still_var.get()],
                            label=still_var.get(), seconds=_num(length_var, 3, 1, 6),
                            strength=_num(strength_var, 0.5, 0, 1), bounce=bounce_var.get(),
                            face=face_var.get(), fps=_fps())
            return dict(mode=mode, a=pics["a"], b=pics["b"],
                        effect=animate.TRANSITIONS[trans_var.get()], label=trans_var.get(),
                        hold_a=_num(hold_a_var, 1, 0.2, 10), seconds=_num(change_var, 1.5, 0.3, 4),
                        hold_b=_num(hold_b_var, 1.5, 0.2, 10), loop_back=loop_var.get(),
                        color=smoke_color[0], fps=_fps())

        def _layout(*_a) -> None:
            mode = mode_var.get()
            transition = mode == "transition"
            two = mode != "still"
            for w in rows["b"]:
                w.grid() if two else w.grid_remove()
            if two and not transition:
                b_label.config(text="Then (optional):")
            else:
                b_label.config(text="Then:")
                clear_b.grid_remove()
            swap_btn.grid() if two else swap_btn.grid_remove()
            ai = mode in ("describe", "comfy")
            for f in (eff, still_opts, trans_opts, smoke_row, desc_opts, comfy_opts):
                f.pack_forget()
            if mode == "comfy":
                fps_row.pack_forget()
            elif not fps_row.winfo_manager():
                fps_row.pack(fill="x", pady=(6, 0), side="bottom")
            if ai:
                (desc_opts if mode == "describe" else comfy_opts).pack(
                    anchor="w", fill="x", pady=(10, 0), after=picf)
                _schedule()
                return
            eff.pack(fill="x", pady=(10, 0), after=picf)
            if transition:
                effect_box.config(textvariable=trans_var, values=list(animate.TRANSITIONS))
                still_opts.pack_forget()
                trans_opts.pack(anchor="w", pady=(8, 0), after=eff)
                if animate.TRANSITIONS[trans_var.get()] in animate.COLORED:
                    smoke_row.pack(anchor="w", pady=(8, 0), after=eff)
                else:
                    smoke_row.pack_forget()
            else:
                effect_box.config(textvariable=still_var, values=list(animate.STILL_EFFECTS))
                trans_opts.pack_forget()
                smoke_row.pack_forget()
                still_opts.pack(anchor="w", pady=(8, 0), after=eff)
                looping = animate.STILL_EFFECTS[still_var.get()] in ("pulse", "shake")
                bounce_check.config(state="disabled" if looping else "normal")
            _schedule()

        def _schedule(*_a) -> None:
            if state["job"]:
                win.after_cancel(state["job"])
            state["job"] = win.after(350, _make_preview)

        def _play() -> None:
            state["play"] = None
            if not win.winfo_exists() or not state["imgs"]:
                return
            i = state["i"] % len(state["imgs"])
            preview.config(image=state["imgs"][i])
            state["i"] = i + 1
            state["play"] = win.after(max(20, state["durs"][i]), _play)

        def _stop_preview(text: str) -> None:
            if state["play"]:
                win.after_cancel(state["play"])
                state["play"] = None
            preview.config(image="", text=text)
            state["imgs"] = []
            info.config(text="")

        def _make_preview() -> None:
            state["job"] = None
            if state["busy"]:
                return
            s = _settings()
            mode = mode_var.get()
            if s is None:
                if mode == "describe" and pics["a"]:
                    _stop_preview("Describe what should happen,\nthen press Plan it")
                else:
                    _stop_preview("Choose the picture(s)\nto see a preview")
                create_btn.config(state="disabled")
                return
            create_btn.config(state="normal")
            if mode == "comfy":
                # Too slow to preview; show the starting picture.
                _stop_preview("")
                state["gen"] += 1
                try:
                    with Image.open(s["a"]) as im:
                        thumb = animate.prepare(im, 320)
                    state["imgs"] = [ImageTk.PhotoImage(thumb)]
                    preview.config(image=state["imgs"][0])
                except OSError:
                    pass
                info.config(text="Made on the ComfyUI PC when you press Create —\n"
                                 "usually a few minutes.")
                return
            state["gen"] += 1
            gen = state["gen"]
            info.config(text="Making a preview…")

            def _work() -> None:
                try:
                    frames, durs = _render(s, max_side=320)
                    err = None
                except Exception as e:
                    log.exception("ANIM_PREVIEW_ERROR")
                    frames, durs, err = [], [], str(e)
                self.root.after(0, lambda: _show(gen, frames, durs, err))
            threading.Thread(target=_work, daemon=True).start()

        def _show(gen: int, frames: list, durs: list, err: Optional[str]) -> None:
            if gen != state["gen"] or not win.winfo_exists():
                return
            if err:
                info.config(text=f"Couldn't make it: {err}")
                return
            # Show a new image before dropping the old ones: the label must
            # never point at a PhotoImage that's been freed.
            imgs = [ImageTk.PhotoImage(f) for f in frames]
            preview.config(image=imgs[0], text="")
            state["imgs"] = imgs
            state["durs"] = durs
            state["i"] = 0
            info.config(text=f"{len(frames)} frames · {sum(durs) / 1000:.1f}s per loop")
            if state["play"] is None:
                _play()

        def _face_center(img: Image.Image) -> Optional[tuple]:
            try:
                faces = web_lookup.find_faces(img)
            except Exception:
                faces = None
            if faces:
                x0, y0, x1, y1 = faces[0]
                return (x0 + x1) / 2, (y0 + y1) / 2
            return None

        def _render(s: dict, max_side: int = animate.MAX_SIDE) -> tuple:
            """Runs off the Tk thread."""
            with Image.open(s["a"]) as im:
                a = animate.prepare(im, max_side)
            if s["mode"] == "describe":
                b = None
                if s["b"]:
                    with Image.open(s["b"]) as im:
                        b = animate.prepare(im, max_side * 2)
                faces = {}
                if any(st["type"] == "zoom" and st["focus"] == "face" for st in s["steps"]):
                    faces = {k: c for k, c in (("first", _face_center(a)),
                                               ("second", _face_center(b) if b else None))
                             if c}
                return animate.render_storyboard(a, b, s["steps"], s["fps"], faces,
                                                 s["loop"], max_side)
            if s["mode"] == "still":
                focus = (0.5, 0.5)
                if s["face"] and s["effect"] in ("zoom_in", "zoom_out", "pulse"):
                    focus = _face_center(a) or focus
                return animate.still_frames(a, s["effect"], s["seconds"], s["fps"],
                                            s["strength"], focus, s["bounce"], max_side)
            with Image.open(s["b"]) as im:
                b = animate.prepare(im, max_side * 2)
            return animate.transition_frames(a, b, s["effect"], s["hold_a"], s["seconds"],
                                             s["hold_b"], s["fps"], s["loop_back"],
                                             s["color"], max_side)

        def _progress(text: str) -> None:
            self.root.after(0, lambda: info.config(text=text) if win.winfo_exists() else None)

        def _create() -> None:
            s = _settings()
            if s is None or state["busy"]:
                return
            if s["mode"] == "comfy":
                cfg = self._comfy_settings()
                if not cfg["workflow"]:
                    _comfy_setup()
                    cfg = self._comfy_settings()
                    if not cfg["workflow"]:
                        return
                if not s["prompt"]:
                    info.config(text="Describe the motion first.")
                    return
                self._anim_last_comfy = s["prompt"]
                s.update(url=cfg["url"], workflow=cfg["workflow"],
                         explicit=cfg["allow_explicit"])
            state["busy"] = True
            cancel = threading.Event()
            state["cancel"] = cancel
            create_btn.config(state="disabled")
            stop_btn.pack(side="right", padx=(0, 6), before=create_btn)
            info.config(text="Making the animation…")

            def _work() -> None:
                path, err = None, None
                try:
                    if s["mode"] == "comfy":
                        pictures = []
                        for key in ("a", "b"):
                            if s[key]:
                                with Image.open(s[key]) as im:
                                    pictures.append(animate.prepare(im, 1536))
                        minor = self._comfy_age_check(pictures, s["prompt"], _progress, cancel)
                        frames, durs, notes = comfy_client.generate(
                            s["url"], s["workflow"], pictures, s["prompt"], _progress, cancel,
                            match_shape=s["match"], allow_explicit=s["explicit"],
                            minor_subject=minor)
                        log.info("COMFY_DONE  frames=%d  %s", len(frames), "; ".join(notes))
                        # Keep it a sensible size for captioning.
                        frames = [animate.prepare(f) for f in frames]
                    else:
                        frames, durs = _render(s)
                    stem = os.path.splitext(os.path.basename(s["a"]))[0]
                    if s["mode"] == "transition" or (s["mode"] == "describe" and s["b"]):
                        stem += " to " + os.path.splitext(os.path.basename(s["b"]))[0]
                    base = _safe_filename(f"{stem} - {s['label']}")[:120] or "animation"
                    path = os.path.join(self._ANIM_DIR, base + ".webp")
                    n = 2
                    while os.path.exists(path):
                        path = os.path.join(self._ANIM_DIR, f"{base} ({n}).webp")
                        n += 1
                    animate.save_webp(path, frames, durs)
                    log.info("ANIMATION_CREATED  %s  frames=%d", os.path.basename(path),
                             len(frames))
                except comfy_client.ComfyError as e:
                    err = str(e)
                except Exception as e:
                    log.exception("ANIMATION_ERROR")
                    err = f"Couldn't make the animation: {e}"
                self.root.after(0, lambda: _done(path, err))
            threading.Thread(target=_work, daemon=True).start()

        def _stop() -> None:
            if state.get("cancel") is not None:
                state["cancel"].set()
                info.config(text="Stopping…")

        def _done(path: Optional[str], err: Optional[str]) -> None:
            state["busy"] = False
            state["cancel"] = None
            if win.winfo_exists():
                stop_btn.pack_forget()
            if err:
                if win.winfo_exists():
                    create_btn.config(state="normal")
                    info.config(text="Stopped." if err == "cancelled" else "")
                if err != "cancelled":
                    messagebox.showerror("Create Animation", err,
                                         parent=win if win.winfo_exists() else self.root)
                return
            _close()
            self._load_source(path, generated=True)
            self._status.config(text=self._status.cget("text") + "  •  made with Create "
                                                                  "Animation")

        def _close() -> None:
            _stop()
            plan_cancel = state.get("plan_cancel")
            if plan_cancel is not None:
                plan_cancel.set()
            state["gen"] += 1
            for key in ("job", "play"):
                if state[key]:
                    win.after_cancel(state[key])
            self._anim_last_desc = desc_box.get("1.0", "end-1c")
            self._anim_last_comfy = comfy_box.get("1.0", "end-1c")
            self._anim_win = None
            win.destroy()

        # Plan it: the AI writer turns the description into a storyboard.
        def _plan() -> None:
            text = desc_box.get("1.0", "end-1c").strip()
            if not text:
                plan_label.config(text="Describe what should happen first.")
                return
            settings = self._ensure_ai_ready()
            if not settings or not win.winfo_exists():
                return
            self._anim_last_desc = text
            has_second = bool(pics["b"])
            plan_btn.config(state="disabled")
            plan_model.config(text=f"{settings['model']} is planning it… (the first run "
                                   "can take a while)")
            cancel = threading.Event()
            state["plan_cancel"] = cancel

            paths = [p for p in (pics["a"], pics["b"]) if p]

            def _work() -> None:
                steps, err = None, None
                try:
                    if content_rules.is_sexual(text) and settings.get("vision_model"):
                        # Sexual animation only of adults: the picture model
                        # looks first (non-sexual moves are fine for anyone).
                        for path in paths:
                            with Image.open(path) as im:
                                pic = animate.prepare(im, 768)
                            try:
                                minor = ai_writer.looks_underage(pic, settings, cancel)
                            except ai_writer.ContentBlocked:
                                raise
                            except ai_writer.AIWriterError:
                                minor = False      # couldn't check; camera moves only
                            if minor:
                                raise ai_writer.ContentBlocked(content_rules.message(
                                    "it's sexual, and the picture may show someone under 18"))
                    raw = ai_writer.plan_animation(text, animate.PLAN_GUIDE, has_second,
                                                   settings, cancel)
                    steps = animate.normalize_plan(raw, has_second)
                except ai_writer.AIWriterError as e:
                    err = str(e)
                except Exception as e:
                    log.exception("ANIM_PLAN_ERROR")
                    err = f"Unexpected error: {e}"
                log.info("ANIM_PLAN_DONE  steps=%s error=%s", len(steps or []), bool(err))
                self.root.after(0, lambda: _planned(steps, err))
            threading.Thread(target=_work, daemon=True).start()

        def _planned(steps: Optional[list], err: Optional[str]) -> None:
            state["plan_cancel"] = None
            if not win.winfo_exists():
                return
            plan_btn.config(state="normal")
            plan_model.config(text="")
            if err:
                messagebox.showerror("Plan it", err, parent=win)
                return
            plan["steps"] = steps
            plan_label.config(text="\n".join(f"{i}. {animate.describe_step(st)}"
                                             for i, st in enumerate(steps, 1)))
            plan_btn.config(text="Plan again")
            _schedule()
        plan_btn.config(command=_plan)

        btns = ttk.Frame(body)
        btns.grid(row=1, column=0, columnspan=2, sticky="e", pady=(14, 0))
        create_btn = ttk.Button(btns, text="Create", style="Accent.TButton", command=_create)
        stop_btn = ttk.Button(btns, text="Stop", command=_stop)
        ttk.Button(btns, text="Close", command=_close).pack(side="right")
        create_btn.pack(side="right", padx=(0, 6))
        ttk.Label(body, style="Muted.TLabel", wraplength=560, justify="left",
                  text="The animation opens as your picture, ready for a caption — save it "
                       "as a GIF as usual.").grid(row=2, column=0, columnspan=2, sticky="w",
                                                  pady=(10, 0))

        for var in (still_var, trans_var, mode_var):
            var.trace_add("write", _layout)
        for var in (length_var, strength_var, bounce_var, face_var, hold_a_var, change_var,
                    hold_b_var, loop_var, fps_var, desc_loop_var):
            var.trace_add("write", _schedule)
        win.protocol("WM_DELETE_WINDOW", _close)
        _layout()

    # Comic strip builder (comic.py): pictures as panels with narration
    # captions and speech bubbles. Results go in comics/ (gitignored) and
    # open as the current picture, like Create Animation's.
    _COMIC_DIR = os.path.join(BASE_DIR, "comics")
    _COMIC_OPT_KEYS = ("layout", "vertical", "columns", "shape", "panel_width", "gutter",
                       "border", "border_color", "page_bg", "caption_bg", "caption_place",
                       "text_scale", "font", "faces")

    def _comic_dialog(self) -> None:
        if getattr(self, "_comic_win", None) is not None and self._comic_win.winfo_exists():
            self._comic_win.lift()
            return
        saved = dict(recent_store.get_setting("comic", {}) or {})
        opts = {k: saved.get(k, comic.DEFAULTS.get(k)) for k in self._COMIC_OPT_KEYS}
        opts["font"] = opts.get("font") or "Arial"
        opts["faces"] = True if opts.get("faces") is None else bool(opts["faces"])
        if opts["layout"] in ("Row", "Column"):     # before page layouts existed
            opts["vertical"] = opts["layout"] == "Column"
            opts["layout"] = "Strip"
        opts["vertical"] = bool(opts.get("vertical"))
        opts["caption_place"] = comic._place(opts["caption_place"] or "")
        # Panels survive closing the window for the rest of the session.
        panels = getattr(self, "_comic_panels", None)
        if panels is None:
            panels = []
            if self._frames and getattr(self, "_source_path", None) and not self._is_video:
                panels.append(self._comic_new_panel(self._source_path))
        self._comic_panels = panels
        title_text = getattr(self, "_comic_title", "")

        win = tk.Toplevel(self.root)
        self._comic_win = win
        win.title("Comic Strip")
        win.transient(self.root)
        win.minsize(980, 620)
        body = ttk.Frame(win, padding=12)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        left = ttk.Frame(body)
        left.grid(row=0, column=0, sticky="nsw")
        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky="nsew", padx=(14, 0))

        # Panels: a scrolling list, one row per picture.
        top = ttk.Frame(left)
        top.pack(fill="x")
        ttk.Label(top, text="Panels", style="Heading.TLabel").pack(side="left")
        pan_box = ttk.Frame(left, relief="solid", borderwidth=1)
        pan_box.pack(fill="both", expand=True, pady=(4, 0))
        canvas = tk.Canvas(pan_box, width=470, height=330, highlightthickness=0,
                           bg=themes.classic_colors(self._theme_name)["bg"])
        vsb = ttk.Scrollbar(pan_box, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        rows_frame = ttk.Frame(canvas, padding=4)
        canvas.create_window((0, 0), window=rows_frame, anchor="nw")
        rows_frame.bind("<Configure>",
                        lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<MouseWheel>", lambda e: canvas.yview_scroll(-e.delta // 120, "units"))
        thumbs: dict = {}
        sw_bg = (ttk.Style(win).lookup("TFrame", "background")
                 or themes.classic_colors(self._theme_name)["bg"])
        state = {"gen": 0, "job": None, "play": None, "imgs": [], "durs": [], "i": 0,
                 "busy": False}

        def _thumb(path: str):
            if path not in thumbs:
                try:
                    with Image.open(path) as im:
                        im.seek(0)
                        t = im.convert("RGB")
                    t.thumbnail((64, 64), Image.LANCZOS)
                    thumbs[path] = ImageTk.PhotoImage(t)
                except OSError:
                    thumbs[path] = None
            return thumbs[path]

        def _move(i: int, d: int) -> None:
            j = i + d
            if 0 <= j < len(panels):
                _pull_text()
                panels[i], panels[j] = panels[j], panels[i]
                _rebuild_rows()
                _schedule()

        def _remove(i: int) -> None:
            _pull_text()
            del panels[i]
            _rebuild_rows()
            _schedule()

        row_widgets: list = []

        def _pull_text() -> None:
            """Copy the row editors back into the panels."""
            for p, (cap, says, place) in zip(panels, row_widgets):
                p["caption"] = cap.get("1.0", "end-1c")
                p["bubble"] = says.get()
                p["bubble_place"] = place.get()

        def _rebuild_rows() -> None:
            for w in rows_frame.winfo_children():
                w.destroy()
            row_widgets.clear()
            if not panels:
                ttk.Label(rows_frame, style="Muted.TLabel", justify="left",
                          text="Add pictures to make panels (choose several at once) —\n"
                               "they fill the layout in this order.").pack(anchor="w", pady=20,
                                                                          padx=8)
            for i, p in enumerate(panels):
                row = ttk.Frame(rows_frame, padding=(0, 4))
                row.pack(fill="x")
                img = _thumb(p["path"])
                tk.Label(row, image=img, text="" if img else "?", width=64, height=64,
                         bg="#777777").grid(row=0, column=0, rowspan=4, sticky="n")
                ttk.Label(row, text=f"{i + 1}. {os.path.basename(p['path'])[:34]}",
                          style="Muted.TLabel").grid(row=0, column=1, columnspan=3,
                                                     sticky="w", padx=6)
                # Caption / Bubble switches and Crop.
                tools = ttk.Frame(row)
                tools.grid(row=1, column=1, columnspan=3, sticky="w", padx=6, pady=(2, 0))
                cap_on = tk.BooleanVar(value=p.get("caption_on", True))
                bub_on = tk.BooleanVar(value=p.get("bubble_on", True))
                tooltip(ToggleSwitch(tools, "Caption", cap_on, bg=sw_bg),
                        "Show a narration caption on this panel").pack(side="left")
                tooltip(ToggleSwitch(tools, "Bubble", bub_on, bg=sw_bg),
                        "Show a speech bubble on this panel").pack(side="left", padx=(12, 0))
                tooltip(ttk.Button(tools, text="✂ Crop…", style="Small.TButton",
                                   command=lambda i=i: _crop(i)),
                        "Choose the part of the picture this panel shows").pack(
                    side="left", padx=(14, 0))
                if p.get("crop"):
                    ttk.Label(tools, text="cropped", style="Muted.TLabel").pack(
                        side="left", padx=(6, 0))
                cap = tk.Text(row, width=34, height=2, wrap="word", relief="solid", bd=1,
                              padx=3, pady=2, undo=True)
                cap.insert("1.0", p.get("caption", ""))
                Placeholder(cap, "Caption (narration box)")
                says = ttk.Entry(row, width=24)
                says.insert(0, p.get("bubble", ""))
                tooltip(says, "What they say — a speech bubble. Leave empty for none.")
                place = ttk.Combobox(row, values=list(comic.BUBBLE_PLACES), width=11,
                                     state="readonly")
                place.set(p.get("bubble_place") or "Auto")
                tooltip(place, "Where the speech bubble goes. Auto keeps it off the face.")

                def _show_fields(*_a, p=p, cap=cap, says=says, place=place,
                                 cap_on=cap_on, bub_on=bub_on) -> None:
                    p["caption_on"], p["bubble_on"] = cap_on.get(), bub_on.get()
                    if cap_on.get():
                        cap.grid(row=2, column=1, columnspan=3, sticky="we", padx=6,
                                 pady=(2, 2))
                    else:
                        cap.grid_remove()
                    if bub_on.get():
                        says.grid(row=3, column=1, sticky="we", padx=(6, 2))
                        place.grid(row=3, column=2, sticky="w")
                    else:
                        says.grid_remove()
                        place.grid_remove()
                _show_fields()
                for var in (cap_on, bub_on):
                    var.trace_add("write", _show_fields)
                    var.trace_add("write", _schedule)
                row._vars = (cap_on, bub_on)      # keep them alive with the row
                btns = ttk.Frame(row)
                btns.grid(row=0, column=4, rowspan=4, sticky="ne", padx=(4, 0))
                for txt, tip, cmd in (("▲", "Move earlier", lambda i=i: _move(i, -1)),
                                      ("▼", "Move later", lambda i=i: _move(i, 1)),
                                      ("✕", "Remove this panel", lambda i=i: _remove(i))):
                    tooltip(ttk.Button(btns, text=txt, width=2, style="Small.TButton",
                                       command=cmd), tip).pack(pady=1)
                for w in (cap, says):
                    w.bind("<KeyRelease>", lambda _e: _schedule(), add="+")
                place.bind("<<ComboboxSelected>>", lambda _e: _schedule())
                row_widgets.append((cap, says, place))
            count.config(text=f"{len(panels)} panel{'s' if len(panels) != 1 else ''}")
            # Page layouts that fit this many panels.
            fits = comic.layouts_for(len(panels))
            layout_box.config(values=fits)
            if v["layout"].get() not in fits:
                v["layout"].set("Strip")

        def _add_files() -> None:
            paths = filedialog.askopenfilenames(
                parent=win, title="Choose pictures for the panels",
                filetypes=[("Pictures", "*.png *.jpg *.jpeg *.webp *.bmp *.gif"),
                           ("All files", "*.*")])
            if paths:
                _pull_text()
                panels.extend(self._comic_new_panel(p) for p in paths)
                _rebuild_rows()
                _schedule()

        def _add_current() -> None:
            path = getattr(self, "_source_path", None)
            if not (self._frames and path) or self._is_video:
                messagebox.showinfo("Comic Strip", "Open a picture or GIF first (videos "
                                    "can't be panels).", parent=win)
                return
            _pull_text()
            panels.append(self._comic_new_panel(path))
            _rebuild_rows()
            _schedule()

        add_row = ttk.Frame(left)
        add_row.pack(fill="x", pady=(6, 0))
        ttk.Button(add_row, text="＋ Add pictures…", command=_add_files).pack(side="left")
        tooltip(ttk.Button(add_row, text="Add the open picture", style="Small.TButton",
                           command=_add_current),
                "The picture that's open in Caption Creator").pack(side="left", padx=(6, 0))
        count = ttk.Label(add_row, style="Muted.TLabel")
        count.pack(side="right")

        # Look of the strip.
        look = ttk.LabelFrame(left, text="Layout & style", padding=8)
        look.pack(fill="x", pady=(10, 0))
        v = {
            "layout": tk.StringVar(value=opts["layout"] if opts["layout"] in comic.LAYOUTS
                                   else "Strip"),
            "vertical": tk.BooleanVar(value=opts["vertical"]),
            "columns": tk.IntVar(value=int(opts["columns"] or 2)),
            "shape": tk.StringVar(value=opts["shape"] if opts["shape"] in comic.SHAPES
                                  else "Portrait 3:4"),
            "panel_width": tk.IntVar(value=int(opts["panel_width"] or 480)),
            "gutter": tk.IntVar(value=int(opts["gutter"])),
            "border": tk.IntVar(value=int(opts["border"])),
            "caption_place": tk.StringVar(value=opts["caption_place"]
                                          if opts["caption_place"] in comic.CAPTION_PLACES
                                          else "Inside, top"),
            "text_scale": tk.DoubleVar(value=float(opts["text_scale"] or 1.0)),
            "font": tk.StringVar(value=opts["font"]),
            "faces": tk.BooleanVar(value=opts["faces"]),
        }
        colors = {k: opts[k] for k in ("page_bg", "border_color", "caption_bg")}
        title_var = tk.StringVar(value=title_text)

        r0 = ttk.Frame(look)
        r0.pack(fill="x", pady=2)
        ttk.Label(r0, text="Title:").pack(side="left")
        tooltip(ttk.Entry(r0, textvariable=title_var, width=40),
                "Across the top of the strip — leave empty for none").pack(
            side="left", padx=(6, 0), fill="x", expand=True)
        r1 = ttk.Frame(look)
        r1.pack(fill="x", pady=2)
        ttk.Label(r1, text="Layout:").pack(side="left")
        layout_box = ttk.Combobox(r1, textvariable=v["layout"], values=list(comic.LAYOUTS),
                                  width=12, state="readonly")
        tooltip(layout_box, "Strip and Grid fit any number of panels; the page layouts\n"
                            "(big panel + small ones, splash panels…) appear when you\n"
                            "have the right number of pictures.")
        layout_box.pack(side="left", padx=(6, 4))
        cols_lbl = ttk.Label(r1, text="columns:")
        cols_spin = ttk.Spinbox(r1, from_=1, to=6, width=3, textvariable=v["columns"])
        vert_sw = ToggleSwitch(r1, "Vertical", v["vertical"], bg=sw_bg)
        tooltip(vert_sw.label, "Off: a wide page read left to right.\n"
                               "On: a tall page read top to bottom.")
        vert_sw.pack(side="left", padx=(12, 0))
        r1b = ttk.Frame(look)
        r1b.pack(fill="x", pady=2)
        ttk.Label(r1b, text="Panel shape:").pack(side="left")
        ttk.Combobox(r1b, textvariable=v["shape"], values=list(comic.SHAPES), width=19,
                     state="readonly").pack(side="left", padx=(6, 0))
        r2 = ttk.Frame(look)
        r2.pack(fill="x", pady=2)
        ttk.Label(r2, text="Panel width:").pack(side="left")
        ttk.Spinbox(r2, from_=160, to=1600, increment=20, width=5,
                    textvariable=v["panel_width"]).pack(side="left", padx=(6, 2))
        ttk.Label(r2, text="px   Gap:").pack(side="left")
        ttk.Spinbox(r2, from_=0, to=80, width=3, textvariable=v["gutter"]).pack(
            side="left", padx=(6, 2))
        ttk.Label(r2, text="Border:").pack(side="left", padx=(8, 0))
        ttk.Spinbox(r2, from_=0, to=20, width=3, textvariable=v["border"]).pack(
            side="left", padx=(6, 2))
        r3 = ttk.Frame(look)
        r3.pack(fill="x", pady=2)
        ttk.Label(r3, text="Captions:").pack(side="left")
        ttk.Combobox(r3, textvariable=v["caption_place"], values=list(comic.CAPTION_PLACES),
                     width=15, state="readonly").pack(side="left", padx=(6, 0))
        ttk.Label(r3, text="Font:").pack(side="left", padx=(10, 0))
        font_box = ttk.Combobox(r3, textvariable=v["font"], values=_font_list(), width=16)
        font_box.pack(side="left", padx=(6, 0))
        font_box.bind("<<ComboboxSelected>>", lambda _e: _schedule())
        font_box.bind("<Return>", lambda _e: _schedule())
        r4 = ttk.Frame(look)
        r4.pack(fill="x", pady=2)
        ttk.Label(r4, text="Text size:").pack(side="left")
        ttk.Scale(r4, from_=0.5, to=2.0, variable=v["text_scale"], length=110).pack(
            side="left", padx=(6, 10))
        color_btns = {}

        def _pick(key: str, title: str) -> None:
            picked = colorchooser.askcolor(color=colors[key], title=title, parent=win)[1]
            if picked:
                colors[key] = picked
                color_btns[key].config(bg=picked, activebackground=picked)
                _schedule()
        for key, label in (("page_bg", "Page"), ("border_color", "Lines"),
                           ("caption_bg", "Caption box")):
            ttk.Label(r4, text=label + ":").pack(side="left", padx=(4, 2))
            color_btns[key] = tk.Button(r4, width=2, relief="groove", bg=colors[key],
                                        activebackground=colors[key],
                                        command=lambda k=key, t=label: _pick(k, t + " color"))
            color_btns[key].pack(side="left")
        tooltip(ttk.Checkbutton(look, text="Find faces: keep them in frame and point "
                                           "bubbles at them", variable=v["faces"]),
                "Crops each panel around the face and aims the speech bubble's\n"
                "tail at it.").pack(anchor="w", pady=(4, 0))

        # Preview on the right.
        accent = themes.accent(self._theme_name)
        holder = tk.Frame(right, width=520, height=520, bg=accent["canvas"])
        holder.pack_propagate(False)   # a big preview mustn't grow the window
        holder.pack(fill="both", expand=True)
        preview = tk.Label(holder, bg=accent["canvas"], fg=accent["canvas_fg"])
        preview.pack(fill="both", expand=True)
        info = ttk.Label(right, style="Muted.TLabel", text="")
        info.pack(anchor="w", pady=(6, 0))

        def _options() -> dict:
            o = {}
            for k, var in v.items():
                try:
                    o[k] = var.get()
                except (tk.TclError, ValueError):
                    o[k] = opts[k]
            o.update(colors)
            o["columns"] = max(1, min(6, int(o["columns"])))
            o["panel_width"] = max(160, min(1600, int(o["panel_width"])))
            o["gutter"] = max(0, min(80, int(o["gutter"])))
            o["border"] = max(0, min(20, int(o["border"])))
            return o

        def _layout_ui(*_a) -> None:
            if v["layout"].get() == "Grid":
                cols_lbl.config(text="rows:" if v["vertical"].get() else "columns:")
                cols_lbl.pack(side="left", after=layout_box)
                cols_spin.pack(side="left", padx=(4, 0), after=cols_lbl)
            else:
                cols_lbl.pack_forget()
                cols_spin.pack_forget()

        def _schedule(*_a) -> None:
            if state["job"]:
                win.after_cancel(state["job"])
            state["job"] = win.after(400, _make_preview)

        def _stop_play() -> None:
            if state["play"]:
                win.after_cancel(state["play"])
                state["play"] = None

        def _play() -> None:
            state["play"] = None
            if not win.winfo_exists() or not state["imgs"]:
                return
            i = state["i"] % len(state["imgs"])
            preview.config(image=state["imgs"][i])
            state["i"] = i + 1
            if len(state["imgs"]) > 1:
                state["play"] = win.after(max(20, state["durs"][i]), _play)

        def _job(o: dict, preview_w: Optional[int] = None) -> tuple:
            """(panels, sequences, options, font loader) for comic.render."""
            _pull_text()
            snap = [dict(p) for p in panels]
            ro = dict(o, title=title_var.get().strip())
            family = ro.pop("font")
            faces_on = ro.pop("faces")
            if preview_w:
                # Same layout at preview scale: shrink the panels and gaps.
                cols, _rows = comic.grid_shape(len(snap), ro["layout"], ro["columns"],
                                               ro["vertical"])
                full_w = cols * (ro["panel_width"] + 2 * ro["border"]) + (cols + 1) * ro["gutter"]
                k = min(1.0, preview_w / max(1, full_w))
                ro["panel_width"] = max(60, int(ro["panel_width"] * k))
                ro["gutter"] = int(round(ro["gutter"] * k))
                ro["border"] = max(1 if ro["border"] else 0, int(round(ro["border"] * k)))

            def fonts(size: int, bold: bool = False):
                return _pil_font(family, max(6, int(size)), bold)
            return snap, faces_on, ro, fonts

        def _sequences(snap: list, faces_on: bool, max_side: int) -> list:
            seqs = []
            for p in snap:
                seq = comic.load_panel_frames(p["path"], max_side)
                seqs.append(seq)
                p.pop("face", None)
                p.pop("focus", None)
                if faces_on:
                    found = self._comic_face(p["path"])
                    if found:
                        iw, ih = seq[0][0].size
                        x0, y0, x1, y1 = found
                        p["face"] = (x0 * iw, y0 * ih, x1 * iw, y1 * ih)
                        p["focus"] = ((x0 + x1) / 2, (y0 + y1) / 2)
            return seqs

        def _crop(i: int) -> None:
            """Pick the part of panel i's picture to show, in the panel's own
            shape (as the current layout draws it)."""
            _pull_text()
            snap, _faces_on, ro, fonts = _job(_options())
            try:
                with Image.open(snap[0]["path"]) as im:
                    first = im.size
                geo = comic.layout_geometry(snap, dict(comic.DEFAULTS, **ro), fonts, first)
                _x, _y, w, h = geo["boxes"][i]
                b = ro["border"]
                aspect = max(1, w - 2 * b) / max(1, h - 2 * b)
            except (OSError, IndexError):
                aspect = 1.0
            result = self._comic_crop_dialog(win, panels[i]["path"], aspect,
                                             panels[i].get("crop"))
            if result is None:
                return
            if result == "reset":
                panels[i].pop("crop", None)
            else:
                panels[i]["crop"] = result
            _rebuild_rows()
            _schedule()

        def _make_preview() -> None:
            state["job"] = None
            if not win.winfo_exists():
                return
            if not panels:
                _stop_play()
                state["imgs"] = []
                preview.config(image="", text="Add pictures to see\nyour comic strip here")
                info.config(text="")
                save_btn.config(state="disabled")
                open_btn.config(state="disabled")
                return
            save_btn.config(state="normal")
            open_btn.config(state="normal")
            o = _options()
            pw = max(300, holder.winfo_width() - 10)
            ph = max(240, holder.winfo_height() - 10)
            snap, faces_on, ro, fonts = _job(o, preview_w=pw)
            full = _job(o)[2]
            state["gen"] += 1
            gen = state["gen"]
            info.config(text="Drawing…")

            def _work() -> None:
                try:
                    seqs = _sequences(snap, faces_on, 700)
                    frames, durs = comic.render(snap, seqs, ro, fonts)
                    geo = comic.layout_geometry(snap, dict(comic.DEFAULTS, **full), fonts,
                                                seqs[0][0][0].size)
                    for f in frames:
                        f.thumbnail((pw, ph), Image.LANCZOS)
                    err = None
                except Exception as e:
                    log.exception("COMIC_PREVIEW_ERROR")
                    frames, durs, geo, err = [], [], None, str(e)
                self.root.after(0, lambda: _show(gen, frames, durs, geo, err))
            threading.Thread(target=_work, daemon=True).start()

        def _show(gen: int, frames: list, durs: list, geo, err) -> None:
            if gen != state["gen"] or not win.winfo_exists():
                return
            if err:
                info.config(text=f"Couldn't draw it: {err}")
                return
            imgs = [ImageTk.PhotoImage(f) for f in frames]
            preview.config(image=imgs[0], text="")
            state.update(imgs=imgs, durs=durs, i=0)
            w, h = geo["size"]
            kind = (f"animated, {len(frames)} frames, {sum(durs) / 1000:.1f}s"
                    if len(frames) > 1 else "still")
            info.config(text=f"{w}×{h} px · {kind}")
            _stop_play()
            _play()

        def _render_full(progress) -> tuple:
            snap, faces_on, ro, fonts = _job(_options())
            seqs = _sequences(snap, faces_on, 1600)
            return comic.render(snap, seqs, ro, fonts, progress)

        def _remember() -> None:
            o = _options()
            recent_store.set_setting("comic", {k: o[k] for k in self._COMIC_OPT_KEYS})
            self._comic_title = title_var.get()

        def _run(to_path: Optional[str]) -> None:
            """Make the full-size strip off the Tk thread; save it to to_path,
            or into comics/ and open it as the picture."""
            if state["busy"] or not panels:
                return
            state["busy"] = True
            _remember()
            for b in (save_btn, open_btn):
                b.config(state="disabled")

            def _progress(text: str) -> None:
                self.root.after(0, lambda: info.config(text=text)
                                if win.winfo_exists() else None)

            def _work() -> None:
                path, err = to_path, None
                try:
                    frames, durs = _render_full(_progress)
                    _progress("Saving…")
                    if path is None:
                        stem = _safe_filename(title_var.get().strip() or "Comic strip")[:100]
                        ext = ".webp" if len(frames) > 1 else ".png"
                        os.makedirs(self._COMIC_DIR, exist_ok=True)
                        path = os.path.join(self._COMIC_DIR, stem + ext)
                        n = 2
                        while os.path.exists(path):
                            path = os.path.join(self._COMIC_DIR, f"{stem} ({n}){ext}")
                            n += 1
                    self._comic_save(path, frames, durs)
                    log.info("COMIC_SAVED  %s  panels=%d frames=%d", os.path.basename(path),
                             len(panels), len(frames))
                except Exception as e:
                    log.exception("COMIC_ERROR")
                    err = f"Couldn't make the comic strip: {e}"
                self.root.after(0, lambda: _done(path, err, to_path is None))
            threading.Thread(target=_work, daemon=True).start()

        def _done(path: Optional[str], err: Optional[str], open_it: bool) -> None:
            state["busy"] = False
            if win.winfo_exists():
                for b in (save_btn, open_btn):
                    b.config(state="normal")
            if err:
                messagebox.showerror("Comic Strip", err,
                                     parent=win if win.winfo_exists() else self.root)
                return
            if open_it:
                _close()
                self._load_source(path, generated=True)
                self._status.config(text=self._status.cget("text") + "  •  comic strip")
            elif win.winfo_exists():
                info.config(text=f"Saved {os.path.basename(path)}")

        def _save_as() -> None:
            _pull_text()
            animated = any(self._comic_is_animated(p["path"]) for p in panels)
            types = ([("GIF", "*.gif"), ("Animated WebP", "*.webp")] if animated else
                     [("PNG", "*.png"), ("JPEG", "*.jpg"), ("WebP", "*.webp")])
            path = filedialog.asksaveasfilename(
                parent=win, title="Save the comic strip", filetypes=types,
                defaultextension=types[0][1][1:],
                initialfile=_safe_filename(title_var.get().strip() or "Comic strip"))
            if path:
                _run(path)

        def _close() -> None:
            _pull_text()
            _remember()
            state["gen"] += 1
            _stop_play()
            if state["job"]:
                win.after_cancel(state["job"])
            self._comic_win = None
            win.destroy()

        btns = ttk.Frame(body)
        btns.grid(row=1, column=0, columnspan=2, sticky="we", pady=(12, 0))
        ttk.Label(btns, style="Muted.TLabel", wraplength=520, justify="left",
                  text="Open in Caption Creator to add a title, watermark or more text, "
                       "and to save or post it as usual.").pack(side="left")
        ttk.Button(btns, text="Close", command=_close).pack(side="right")
        save_btn = ttk.Button(btns, text="Save as…", command=_save_as)
        save_btn.pack(side="right", padx=(0, 6))
        open_btn = ttk.Button(btns, text="Open in Caption Creator", style="Accent.TButton",
                              command=lambda: _run(None))
        open_btn.pack(side="right", padx=(0, 6))

        for var in v.values():
            var.trace_add("write", _schedule)
        title_var.trace_add("write", _schedule)
        v["layout"].trace_add("write", _layout_ui)
        v["vertical"].trace_add("write", _layout_ui)
        holder.bind("<Configure>", lambda _e: _schedule())
        win.protocol("WM_DELETE_WINDOW", _close)
        _layout_ui()
        _rebuild_rows()
        _schedule()

    @staticmethod
    def _comic_new_panel(path: str) -> dict:
        return {"path": path, "caption": "", "bubble": "", "bubble_place": "Auto",
                "caption_on": True, "bubble_on": True}

    def _comic_crop_dialog(self, parent: tk.Misc, path: str, aspect: float,
                           crop: Optional[tuple]):
        """A crop box locked to the panel's shape (aspect = width / height)
        over the picture: drag it to move, drag a corner to resize, scroll
        to zoom. Returns (x0, y0, x1, y1) as fractions, "reset" for the
        whole picture, or None if cancelled."""
        try:
            with Image.open(path) as im:
                im.seek(0)
                src = im.convert("RGB")
        except OSError as e:
            messagebox.showerror("Crop", f"Couldn't open the picture: {e}", parent=parent)
            return None
        iw, ih = src.size
        view = src.copy()
        view.thumbnail((760, 540), Image.LANCZOS)
        k = view.width / iw                        # picture px -> screen px
        photo = ImageTk.PhotoImage(view)

        def _full_box() -> list:
            """The largest box of this shape, centered (picture pixels)."""
            w = min(iw, ih * aspect)
            h = w / aspect
            return [(iw - w) / 2, (ih - h) / 2, (iw + w) / 2, (ih + h) / 2]

        if crop:
            x0, y0, x1, y1 = crop
            cx, cy = (x0 + x1) / 2 * iw, (y0 + y1) / 2 * ih
            w = max(16.0, (x1 - x0) * iw)
            h = w / aspect
            box = [cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2]
        else:
            box = _full_box()

        dlg = tk.Toplevel(parent)
        dlg.title("Crop panel")
        dlg.transient(parent)
        dlg.resizable(False, False)
        frm = ttk.Frame(dlg, padding=10)
        frm.pack()
        ttk.Label(frm, style="Muted.TLabel",
                  text="Drag the box to move it, drag a corner to resize, scroll to zoom. "
                       "The box has the panel's shape.").pack(anchor="w", pady=(0, 6))
        cv = tk.Canvas(frm, width=view.width, height=view.height, highlightthickness=0,
                       cursor="fleur")
        cv.pack()
        cv.create_image(0, 0, image=photo, anchor="nw")
        cv._photo = photo
        result = {"value": None}
        drag = {"mode": None}

        def _clamp() -> None:
            w, h = box[2] - box[0], box[3] - box[1]
            if w > iw or h > ih:
                s = min(iw / w, ih / h)
                cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
                w, h = w * s, h * s
                box[:] = [cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2]
            dx = -box[0] if box[0] < 0 else (iw - box[2] if box[2] > iw else 0)
            dy = -box[1] if box[1] < 0 else (ih - box[3] if box[3] > ih else 0)
            box[:] = [box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy]

        def _draw() -> None:
            cv.delete("ui")
            x0, y0, x1, y1 = (v * k for v in box)
            W, H = view.width, view.height
            for r in ((0, 0, W, y0), (0, y1, W, H), (0, y0, x0, y1), (x1, y0, W, y1)):
                cv.create_rectangle(*r, fill="#000000", stipple="gray50", width=0,
                                    tags="ui")
            cv.create_rectangle(x0, y0, x1, y1, outline="#ffffff", width=2, tags="ui")
            for hx, hy in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
                cv.create_rectangle(hx - 5, hy - 5, hx + 5, hy + 5, fill="#ffffff",
                                    outline="#000000", tags="ui")

        def _press(e) -> None:
            x0, y0, x1, y1 = (v * k for v in box)
            corners = {(0, 0): (x1, y1), (1, 0): (x0, y1), (0, 1): (x1, y0), (1, 1): (x0, y0)}
            for (cxi, cyi), anchor in corners.items():
                hx, hy = (x1 if cxi else x0), (y1 if cyi else y0)
                if abs(e.x - hx) <= 9 and abs(e.y - hy) <= 9:
                    drag.update(mode="resize", anchor=(anchor[0] / k, anchor[1] / k))
                    return
            if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                drag.update(mode="move", last=(e.x, e.y))
            else:
                drag["mode"] = None

        def _motion(e) -> None:
            if drag["mode"] == "move":
                dx, dy = (e.x - drag["last"][0]) / k, (e.y - drag["last"][1]) / k
                drag["last"] = (e.x, e.y)
                box[:] = [box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy]
            elif drag["mode"] == "resize":
                ax, ay = drag["anchor"]
                px, py = e.x / k, e.y / k
                w = max(abs(px - ax), abs(py - ay) * aspect, 16)
                # Keep inside the picture on the side being dragged.
                w = min(w, (iw - ax) if px >= ax else ax, ((ih - ay) if py >= ay else ay) * aspect)
                h = w / aspect
                x0 = ax if px >= ax else ax - w
                y0 = ay if py >= ay else ay - h
                box[:] = [x0, y0, x0 + w, y0 + h]
            else:
                return
            _clamp()
            _draw()

        def _wheel(e) -> None:
            s = 0.9 if e.delta > 0 else 1 / 0.9
            cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            w = max(16.0, (box[2] - box[0]) * s)
            h = w / aspect
            box[:] = [cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2]
            _clamp()
            _draw()

        def _finish(value) -> None:
            result["value"] = value
            dlg.destroy()

        cv.bind("<ButtonPress-1>", _press)
        cv.bind("<B1-Motion>", _motion)
        cv.bind("<MouseWheel>", _wheel)
        btns = ttk.Frame(frm)
        btns.pack(fill="x", pady=(8, 0))
        tooltip(ttk.Button(btns, text="Whole picture", command=lambda: _finish("reset")),
                "No crop: the panel shows as much of the picture as fits").pack(side="left")
        ttk.Button(btns, text="Cancel", command=lambda: _finish(None)).pack(side="right")
        ttk.Button(btns, text="Done", style="Accent.TButton",
                   command=lambda: _finish((box[0] / iw, box[1] / ih,
                                            box[2] / iw, box[3] / ih))).pack(
            side="right", padx=(0, 6))
        dlg.bind("<Escape>", lambda _e: _finish(None))
        dlg.bind("<Return>", lambda _e: _finish((box[0] / iw, box[1] / ih,
                                                 box[2] / iw, box[3] / ih)))
        _clamp()
        _draw()
        dlg._crop_api = (_press, _motion, _wheel)   # lets a test drive it
        self._comic_crop_win = dlg
        dlg.grab_set()
        dlg.wait_window()
        self._comic_crop_win = None
        return result["value"]

    def _comic_face(self, path: str) -> Optional[tuple]:
        """The largest face in a picture's first frame, as fractions
        (remembered per file for the session)."""
        cache = self.__dict__.setdefault("_comic_faces", {})
        if path not in cache:
            cache[path] = self._comic_find_face(path)
        return cache[path]

    @staticmethod
    def _comic_find_face(path: str) -> Optional[tuple]:
        try:
            with Image.open(path) as im:
                im.seek(0)
                img = im.convert("RGB")
            faces = web_lookup.find_faces(img)
        except Exception:
            return None
        return tuple(faces[0]) if faces else None

    @staticmethod
    def _comic_is_animated(path: str) -> bool:
        try:
            with Image.open(path) as im:
                return getattr(im, "n_frames", 1) > 1
        except OSError:
            return False

    @staticmethod
    def _comic_save(path: str, frames: list, durs: list) -> None:
        ext = os.path.splitext(path)[1].lower()
        if len(frames) == 1:
            img = frames[0]
            if ext in (".jpg", ".jpeg"):
                img.save(path, quality=92)
            elif ext == ".webp":
                img.save(path, lossless=True)
            else:
                img.save(path)
        elif ext == ".gif":
            first = frames[0].quantize(colors=256, method=Image.Quantize.MEDIANCUT)
            rest = [f.quantize(palette=first, dither=Image.Dither.NONE) for f in frames[1:]]
            first.save(path, save_all=True, append_images=rest, duration=durs, loop=0,
                       optimize=False, disposal=1)
        else:
            animate.save_webp(path, frames, durs)

    # ComfyUI connection (AI video): server address and the user's own
    # API-format workflow, kept in recent.json ("comfy"); the workflow file
    # is copied into comfyui/ so it keeps working if the original moves.
    _COMFY_DIR = os.path.join(BASE_DIR, "comfyui")

    # ------------------------------------------------------------ AI Art tab
    _GEN_DIR = os.path.join(BASE_DIR, "generated")
    _GEN_NEGATIVE = ("blurry, lowres, deformed, bad anatomy, extra fingers, extra limbs, "
                     "watermark, text, logo")

    def _imagegen_settings(self) -> dict:
        cfg = recent_store.get_setting("imagegen", {}) or {}
        backend = cfg.get("backend") if cfg.get("backend") in image_gen.BACKENDS \
            else image_gen.COMFY
        urls = dict(image_gen.DEFAULT_URLS)
        urls.update({k: v for k, v in (cfg.get("urls") or {}).items() if v})
        wf = cfg.get("gif_workflow") or ""
        return {"backend": backend, "urls": urls, "model": cfg.get("model", ""),
                "loras": [tuple(x) for x in cfg.get("loras") or []],
                "models_root": cfg.get("models_root", ""),
                "civitai_key": cfg.get("civitai_key", ""),
                "preset": cfg.get("preset") if cfg.get("preset") in image_gen.PRESETS
                else "light",
                "shape": cfg.get("shape") if cfg.get("shape") in image_gen.SHAPES
                else "Portrait",
                "count": int(cfg.get("count") or 1), "steps": cfg.get("steps"),
                "cfg": cfg.get("cfg"), "negative": cfg.get("negative", self._GEN_NEGATIVE),
                "allow_explicit": bool(cfg.get("allow_explicit", False)),
                "gif_workflow": wf if wf and os.path.isfile(wf) else "",
                "prompt": cfg.get("prompt", ""),
                "sampler": cfg.get("sampler") if cfg.get("sampler") in image_gen.SAMPLERS
                else "",
                "scheduler": cfg.get("scheduler") if cfg.get("scheduler")
                in image_gen.SCHEDULERS else "",
                "launch": cfg.get("launch", ""),
                "server_open": bool(cfg.get("server_open", True)),
                "settings_hidden": bool(cfg.get("settings_hidden", False))}

    def _image_gen_dialog(self) -> None:
        """File → AI Picture / GIF…: switch to the AI Art view."""
        self._view_var.set("ai")
        self._apply_view()

    _AI_LEFT_W = 430

    def _build_ai_view(self) -> None:
        """The AI Art view: the Make / Model & server settings card on the
        left, the gallery card filling the rest. Cards float on a canvas
        like the other views, so a theme background shows around them."""
        av = tk.Canvas(self.root, highlightthickness=0, bd=0, bg=self.root.cget("bg"))
        self._ai_view = av
        self._ai_wall_item = av.create_image(0, 0, anchor="nw", tags=("wall",))
        left = ttk.Frame(av, padding=(8, 8, 2, 8))
        right = ttk.Frame(av, padding=(8, 8, 8, 8))
        self._ai_left_win = av.create_window(0, 0, window=left, anchor="nw")
        self._ai_right_win = av.create_window(0, 0, window=right, anchor="nw")
        av.bind("<Configure>", lambda _e: self._layout_ai())
        self._ai_on_show = self._ai_on_hide = None
        self._build_ai_art_tab(left, right)

    def _layout_ai(self) -> None:
        av = getattr(self, "_ai_view", None)
        if av is None:
            return
        w, h = av.winfo_width(), av.winfo_height()
        if w <= 1 or h <= 1:
            return
        on = self._wall_active()
        margin, gap = (22, 22) if on else (4, 6)
        top = margin if on else 0
        hidden = getattr(self, "_ai_settings_hidden", False)
        left_w = min(self._AI_LEFT_W, max(300, w // 2))
        card_h = max(100, h - top - margin)
        av.coords(self._ai_left_win, margin, top)
        av.itemconfigure(self._ai_left_win, width=left_w, height=card_h,
                         state="hidden" if hidden else "normal")
        right_x = margin if hidden else margin + left_w + gap
        av.coords(self._ai_right_win, right_x, top)
        av.itemconfigure(self._ai_right_win, width=max(200, w - right_x - margin),
                         height=card_h)
        self._update_wall_items()

    @staticmethod
    def _gallery_files(folder: str) -> list:
        """Pictures and GIFs made here, newest first."""
        if not os.path.isdir(folder):
            return []
        files = [os.path.join(folder, f) for f in os.listdir(folder)
                 if f.lower().endswith((".png", ".gif", ".webp", ".jpg"))]
        return sorted(files, key=os.path.getmtime, reverse=True)

    @classmethod
    def _gallery_filter(cls, files: list, query: str, kind: str = "All") -> list:
        """Gallery files whose prompt / genre / model / LoRAs / file name hold
        every word of `query`, and of the kind asked for (All, Pictures, GIFs)."""
        words = query.lower().split()
        out = []
        for path in files:
            is_gif = path.lower().endswith(".gif")
            if (kind == "GIFs" and not is_gif) or (kind == "Pictures" and is_gif):
                continue
            if words:
                meta = cls._gallery_meta(path)
                hay = " ".join([os.path.basename(path), str(meta.get("prompt", "")),
                                str(meta.get("genre", "")), str(meta.get("model", "")),
                                " ".join(str(x[0]) for x in meta.get("loras") or [])
                                ]).lower()
                if not all(w in hay for w in words):
                    continue
            out.append(path)
        return out

    @staticmethod
    def _gallery_meta(path: str) -> dict:
        try:
            with open(os.path.splitext(path)[0] + ".json", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _build_ai_art_tab(self, tab: ttk.Frame, gal_parent: ttk.Frame) -> None:
        """Make pictures/GIFs with a local Stable Diffusion server
        (image_gen), keep them in a gallery, use or delete them. The
        settings go in `tab` (scrolling), the gallery in `gal_parent`."""
        cfg = self._imagegen_settings()
        scroll = ScrollFrame(tab)
        scroll.pack(fill="both", expand=True)
        body = scroll.inner
        body.columnconfigure(0, weight=1)
        state = self._ai_art_state = {"cancel": None, "thumbs": {}, "selected": None,
                                      "busy": False,     # (cancel is set while making)
                 "show": 48, "cols": 4, "big": None}

        def _ui(fn) -> None:
            self.root.after(0, lambda: fn() if tab.winfo_exists() else None)

        # ---------------- Make
        make = ttk.LabelFrame(body, text="Make a picture", padding=(8, 6))
        make.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        make.columnconfigure(1, weight=1)
        ttk.Label(make, text="Genre:").grid(row=0, column=0, sticky="w")
        genre_var = tk.StringVar(value="None")
        tooltip(ttk.Combobox(make, textvariable=genre_var, state="readonly", width=14,
                             values=["None", "X-Change"] + list(ai_writer.GENRES)),
                "The picture fits the story's genre: an Auto Closet's high-tech\n"
                "wardrobe and outfit, a TG Virus quarantine room, an X-Change pill\n"
                "box… (and a man for a Blue pill or a female-to-male virus).\n"
                "Follows Write with AI's genre unless you change it here.").grid(
            row=0, column=1, sticky="w")
        people_var = tk.StringVar(value="Yes")
        ttk.Label(make, text="People:").grid(row=0, column=1, sticky="e", padx=(0, 60))
        tooltip(ttk.Combobox(make, textvariable=people_var, state="readonly", width=5,
                             values=["Yes", "No"]),
                "No: scenery, patterns, backgrounds — nobody in the picture\n(people are "
                "added to everything left out).").grid(row=0, column=1, sticky="e")
        state["genre_touched"] = False
        genre_var.trace_add("write", lambda *_a: state.update(genre_touched=True))

        def _sync_genre_from_writer() -> None:
            if state["genre_touched"]:
                return
            pill = getattr(self, "_ai_last_xchange", None)
            last = getattr(self, "_ai_last_genre", None)
            name = (last or {}).get("name") or ("X-Change" if pill else "None")
            genre_var.set(name)
            state["genre_touched"] = False

        def _genre() -> Optional[dict]:
            name = genre_var.get()
            pill = getattr(self, "_ai_last_xchange", None)
            last = getattr(self, "_ai_last_genre", None) or {}
            if name == "X-Change":
                return dict(pill or {"color": "Pink"}, name="X-Change")
            if name in ai_writer.GENRES:
                return dict(last, name=name) if last.get("name") == name else {"name": name}
            return None

        prompt_box = tk.Text(make, width=40, height=7, wrap="word", relief="solid", bd=1,
                             padx=4, pady=4)
        prompt_box.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 2))
        prompt_box.insert("1.0", cfg["prompt"])
        prompt_hint = Placeholder(prompt_box, "Describe the picture — e.g. photo, curvy "
                                              "redhead woman in a black cocktail dress, city "
                                              "bar at night, soft light")
        prompt_hint.label.config(wraplength=360)
        prow = ttk.Frame(make)
        prow.grid(row=2, column=0, columnspan=2, sticky="ew")
        story_btn = ttk.Button(prow, text="✨ From my story", style="Small.TButton")
        story_btn.pack(side="left")
        tooltip(story_btn, "Your AI writer describes the story's main character (after the "
                           "change)\nas a picture prompt, fitted to the genre.")
        ttk.Label(make, text="Leave out:").grid(row=3, column=0, sticky="w", pady=(6, 0))
        neg_var = tk.StringVar(value=cfg["negative"])
        ttk.Entry(make, textvariable=neg_var).grid(row=3, column=1, sticky="ew", pady=(6, 0))
        orow = ttk.Frame(make)
        orow.grid(row=4, column=0, columnspan=2, sticky="w", pady=(6, 0))
        shape_var = tk.StringVar(value=cfg["shape"])
        ttk.Combobox(orow, textvariable=shape_var, values=list(image_gen.SHAPES),
                     state="readonly", width=9).pack(side="left")
        ttk.Label(orow, text="×").pack(side="left", padx=(6, 2))
        count_var = tk.IntVar(value=max(1, min(4, cfg["count"])))
        tooltip(ttk.Spinbox(orow, from_=1, to=4, textvariable=count_var, width=3),
                "How many pictures to make at once (1-4).").pack(side="left")
        kind_var = tk.StringVar(value="still")
        ttk.Radiobutton(orow, text="Picture", variable=kind_var, value="still").pack(
            side="left", padx=(12, 0))
        gif_rb = ttk.Radiobutton(orow, text="GIF", variable=kind_var, value="gif")
        gif_rb.pack(side="left", padx=(6, 0))
        tooltip(gif_rb, "GIFs come from your own ComfyUI text-to-video workflow (e.g.\n"
                        "AnimateDiff) — choose it under Model & server. Slow without a\n"
                        "graphics card.")
        brow = ttk.Frame(make)
        brow.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        gen_btn = ttk.Button(brow, text="Make it", style="Accent.TButton")
        gen_btn.pack(side="left")
        stop_btn = ttk.Button(brow, text="Stop", state="disabled")
        stop_btn.pack(side="left", padx=(6, 0))
        status_main = ttk.Label(make, text="", wraplength=380, justify="left")
        status_main.grid(row=6, column=0, columnspan=2, sticky="w", pady=(6, 0))
        status_labels = [status_main]

        class _Status:
            """The making/progress line — in the Make card, and repeated in
            the gallery while the settings are hidden."""
            @staticmethod
            def config(**kw) -> None:
                for lbl in status_labels:
                    lbl.config(**kw)
        status = _Status()

        # ---------------- Gallery (its own card on the right of the view)
        gal = ttk.LabelFrame(gal_parent, text="Gallery", padding=(8, 6))
        gal.pack(fill="both", expand=True)
        gtool = ttk.Frame(gal)
        gtool.pack(fill="x")
        use_btn = ttk.Button(gtool, text="Use for this caption  →", style="Accent.TButton",
                             state="disabled")
        use_btn.pack(side="left")
        tooltip(use_btn, "Use the selected picture for this caption and go to the Caption "
                         "Builder\n(or double-click it, or press Enter).")
        reuse_btn = ttk.Button(gtool, text="Reuse prompt", style="Small.TButton",
                               state="disabled")
        reuse_btn.pack(side="left", padx=(6, 0))
        tooltip(reuse_btn, "Put this picture's description back in the Make box.")
        del_btn = ttk.Button(gtool, text="Delete", style="Small.TButton", state="disabled")
        del_btn.pack(side="left", padx=(6, 0))
        tooltip(del_btn, "Delete the selected picture (or press Delete).")
        cmp_btn = ttk.Button(gtool, text="⇆ Compare", style="Small.TButton", state="disabled")
        cmp_btn.pack(side="left", padx=(6, 0))
        tooltip(cmp_btn, "Ctrl+click two to four pictures, then compare them side by side.")
        state["compare"] = []
        tooltip(ttk.Button(gtool, text="📂 Folder", style="Small.TButton",
                           command=lambda: (os.makedirs(self._GEN_DIR, exist_ok=True),
                                            os.startfile(self._GEN_DIR))),
                "Open the folder the pictures are kept in.").pack(side="right")
        self._ai_settings_hidden = bool(cfg.get("settings_hidden"))
        side_btn = ttk.Button(gtool, style="Small.TButton")
        side_btn.pack(side="right", padx=(0, 6))
        tooltip(side_btn, "Hide the settings to give the gallery the whole window\n"
                          "(or show them again).")

        def _show_side_btn() -> None:
            side_btn.config(text="▶ Show settings" if self._ai_settings_hidden
                            else "◀ Hide settings")

        def _toggle_side() -> None:
            self._ai_settings_hidden = not self._ai_settings_hidden
            _show_side_btn()
            _show_gal_status()
            self._layout_ai()
            _save_settings()
        side_btn.config(command=_toggle_side)
        _show_side_btn()
        find_row = ttk.Frame(gal)
        find_row.pack(fill="x", pady=(6, 0))
        ttk.Label(find_row, text="🔍 Search:").pack(side="left")
        find_var = tk.StringVar()
        find_entry = ttk.Entry(find_row, textvariable=find_var, width=28)
        find_entry.pack(side="left", padx=(4, 0))
        tooltip(find_entry, "Show only pictures whose prompt, genre, model or file name\n"
                            "has all of these words.")
        kind_filter = tk.StringVar(value="All")
        for k in ("All", "Pictures", "GIFs"):
            ttk.Radiobutton(find_row, text=k, value=k, variable=kind_filter,
                            style="View.Toolbutton", command=lambda: _refresh_gallery()
                            ).pack(side="left", padx=(8 if k == "All" else 2, 0))
        state["find_job"] = None

        def _on_find(*_a) -> None:
            if state["find_job"]:
                self.root.after_cancel(state["find_job"])
            state["find_job"] = self.root.after(250, lambda: (state.update(find_job=None),
                                                               _refresh_gallery()))
        find_var.trace_add("write", _on_find)
        gal_status = ttk.Label(gal, text="", wraplength=700, justify="left")
        status_labels.append(gal_status)

        quick_row = ttk.Frame(gal)
        ttk.Label(quick_row, text="✏ Describe:").pack(side="left")
        quick_var = tk.StringVar()
        q_entry = ttk.Entry(quick_row, textvariable=quick_var)
        q_entry.pack(side="left", fill="x", expand=True, padx=(4, 6))
        tooltip(q_entry, "The picture's description — the same one as in the settings.\n"
                         "Enter makes it; genre, shape, count and the rest come from the\n"
                         "settings.")
        q_gen = ttk.Button(quick_row, text="Make it", style="Accent.TButton",
                           command=lambda: _generate())
        q_gen.pack(side="left")
        q_stop = ttk.Button(quick_row, text="Stop", state="disabled",
                            command=lambda: state["cancel"] and state["cancel"].set())
        q_stop.pack(side="left", padx=(6, 0))
        q_entry.bind("<Return>", lambda _e: q_gen.instate(["!disabled"]) and _generate())
        state["quick_sync"] = False

        def _quick_to_prompt(*_a) -> None:
            if state["quick_sync"]:
                return
            prompt_box.delete("1.0", "end")
            prompt_box.insert("1.0", quick_var.get())
            prompt_hint.update()
        quick_var.trace_add("write", _quick_to_prompt)

        def _prompt_to_quick() -> None:
            state["quick_sync"] = True
            quick_var.set(" ".join(prompt_box.get("1.0", "end-1c").split()))
            state["quick_sync"] = False

        def _show_gal_status() -> None:
            if self._ai_settings_hidden:
                _prompt_to_quick()
                quick_row.pack(fill="x", pady=(6, 0), after=find_row)
                gal_status.pack(fill="x", pady=(4, 0), after=quick_row)
            else:
                quick_row.pack_forget()
                gal_status.pack_forget()
        _show_gal_status()
        split = ttk.Frame(gal)
        split.pack(fill="both", expand=True, pady=(6, 0))
        cmp_frame = ttk.Frame(gal)

        def _mark_compare() -> None:
            accent = themes.accent(self._theme_name)["accent"]
            picked = state["compare"]
            for w in grid.winfo_children():
                if getattr(w, "_path", None) is None:
                    continue
                on = w._path in picked
                w.configure(highlightthickness=4 if on else 0, highlightbackground=accent,
                            highlightcolor=accent)
            cmp_btn.config(text=f"⇆ Compare ({len(picked)})" if picked else "⇆ Compare",
                           state="normal" if len(picked) >= 2 else "disabled")

        def _toggle_compare(path: str) -> str:
            picked = state["compare"]
            if path in picked:
                picked.remove(path)
            else:
                picked.append(path)
                del picked[:-4]                  # four at most: the oldest drops off
            _mark_compare()
            return "break"

        def _close_compare() -> None:
            for w in cmp_frame.winfo_children():
                w.destroy()
            cmp_frame.pack_forget()
            split.pack(fill="both", expand=True, pady=(6, 0))

        def _compare() -> None:
            picked = [p for p in state["compare"] if os.path.exists(p)]
            if len(picked) < 2:
                return
            w_all, h_all = split.winfo_width(), split.winfo_height()
            split.pack_forget()
            cmp_frame.pack(fill="both", expand=True, pady=(6, 0))
            top = ttk.Frame(cmp_frame)
            top.pack(fill="x")
            ttk.Button(top, text="← Back to the gallery", style="Small.TButton",
                       command=_close_compare).pack(side="left")
            ttk.Label(top, text=f"Comparing {len(picked)} pictures", style="Muted.TLabel"
                      ).pack(side="left", padx=(10, 0))
            row = ttk.Frame(cmp_frame)
            row.pack(fill="both", expand=True, pady=(8, 0))
            col_w = max(120, (w_all - 12 * len(picked)) // len(picked))
            box = (col_w - 8, max(160, h_all - 140))
            for i, path in enumerate(picked):
                col = ttk.Frame(row)
                col.grid(row=0, column=i, sticky="n", padx=6)
                row.columnconfigure(i, weight=1, uniform="cmp")
                prev = AnimatedPreview(col, bg=self.root.cget("bg"), cursor="hand2")
                prev.pack()
                prev.show(path, box)
                prev.bind("<Double-Button-1>", lambda _e, p=path: _use(p))
                meta = self._gallery_meta(path)
                ttk.Label(col, text=os.path.basename(path) + (
                    "\n" + meta["model"] if meta.get("model") else ""),
                    style="Muted.TLabel", wraplength=col_w - 8, justify="center").pack(
                    pady=(4, 0))
                ttk.Button(col, text="Use this one  →", style="Accent.TButton",
                           command=lambda p=path: _use(p)).pack(pady=(6, 0))
        cmp_btn.config(command=_compare)
        # The selected picture, large, with what it was made from.
        detail = ttk.Frame(split, width=290)
        detail.pack(side="right", fill="y", padx=(10, 0))
        detail.pack_propagate(False)
        big = AnimatedPreview(detail, bg=self.root.cget("bg"), cursor="hand2",
                              foreground="#888")
        big.pack(fill="x")
        big.bind("<Double-Button-1>", lambda _e: _use())
        sel_lbl = ttk.Label(detail, text="", style="Muted.TLabel", wraplength=284,
                            justify="left")
        sel_lbl.pack(fill="x", pady=(6, 0))
        thumbs = ScrollFrame(split)
        thumbs.pack(side="left", fill="both", expand=True)
        grid = thumbs.inner
        more_btn = ttk.Button(grid, text="Show more", style="Small.TButton")
        thumb_w, thumb_h = 136, 176

        def _thumb(path: str):
            key = (path, os.path.getmtime(path))
            if key not in state["thumbs"]:
                try:
                    with Image.open(path) as im:
                        n = getattr(im, "n_frames", 1)
                        im.seek(n // 2 if n > 1 else 0)
                        t = im.convert("RGB")
                    t.thumbnail((thumb_w, thumb_h))
                    if n > 1:
                        t = _wl_badge_gif(t)
                    state["thumbs"][key] = ImageTk.PhotoImage(t)
                except Exception:
                    return None
            return state["thumbs"][key]

        def _stop_anim() -> None:
            big.stop()

        def _show_big(path: Optional[str]) -> None:
            big.config(bg=self.root.cget("bg"))
            big.show(path, (284, max(160, detail.winfo_height() - 150)),
                     empty_text="Nothing selected")

        def _select(path: Optional[str]) -> None:
            state["selected"] = path
            for w in grid.winfo_children():
                if getattr(w, "_path", None) is None:
                    continue                    # the "Nothing yet" note / Show more
                on = w._path == path
                w.configure(relief="solid" if on else "flat", bd=3 if on else 2)
            on = "normal" if path else "disabled"
            for b in (use_btn, del_btn):
                b.config(state=on)
            meta = self._gallery_meta(path) if path else {}
            reuse_btn.config(state="normal" if meta.get("prompt") else "disabled")
            _show_big(path)
            if path:
                lines = [os.path.basename(path)]
                made = " · ".join(x for x in (meta.get("made", ""), meta.get("genre", ""))
                                  if x)
                if made:
                    lines.append(made)
                if meta.get("model"):
                    lines.append("Model: " + meta["model"])
                if meta.get("loras"):
                    lines.append("LoRAs: " + ", ".join(f"{n} ({s:g})" for n, s in
                                                      meta["loras"]))
                if meta.get("prompt"):
                    p = meta["prompt"]
                    lines.append("“" + p[:600] + ("…" if len(p) > 600 else "") + "”")
                sel_lbl.config(text="\n".join(lines))
            else:
                sel_lbl.config(text="Click a picture to see it here; double-click to use it "
                                    "(right-click for more).")

        def _place_cells() -> None:
            """Lay the thumbnails out in as many columns as fit."""
            cells = [w for w in grid.winfo_children() if getattr(w, "_path", None)]
            cols = state["cols"]
            for c in range(max(cols, 12)):
                grid.columnconfigure(c, minsize=thumb_w + 6 if c < cols else 0,
                                     uniform="cell" if c < cols else "")
            for i, cell in enumerate(cells):
                cell.grid(row=i // cols, column=i % cols, padx=3, pady=3)
            if more_btn.winfo_manager():
                more_btn.grid(row=len(cells) // cols + 1, column=0, columnspan=cols,
                              pady=(6, 0))

        def _reflow(_e=None) -> None:
            cols = max(1, (thumbs.canvas.winfo_width() - 4) // (thumb_w + 8))
            if cols != state["cols"]:
                state["cols"] = cols
                _place_cells()
        thumbs.canvas.bind("<Configure>", _reflow, add="+")

        def _refresh_gallery(select: Optional[str] = None) -> None:
            for w in grid.winfo_children():
                if w is not more_btn:
                    w.destroy()
            more_btn.grid_forget()
            every = self._gallery_files(self._GEN_DIR)
            files = self._gallery_filter(every, find_var.get(), kind_filter.get())
            if len(files) != len(every):
                gal.config(text=f"Gallery ({len(files)} of {len(every)})")
            else:
                gal.config(text=f"Gallery ({len(every)})" if every else "Gallery")
            if not files:
                ttk.Label(grid, style="Muted.TLabel", wraplength=340, justify="left",
                          text="Nothing matches — clear the search or pick All."
                          if every else "Nothing yet — pictures you make show up here.").grid(
                    row=0, column=0, sticky="w")
            for path in files[:state["show"]]:
                img = _thumb(path)
                if img is None:
                    continue
                # The 2px flat border takes the background color: the hover ring.
                cell = tk.Label(grid, image=img, cursor="hand2", relief="flat", bd=2,
                                bg=self.root.cget("bg"), takefocus=True)
                cell._path = path
                hover_ring(cell, self._hover_color, lambda: self.root.cget("bg"),
                           skip=lambda c=cell: str(c.cget("relief")) == "solid")
                cell.bind("<Button-1>", lambda _e, p=path, c=cell: (_select(p), c.focus_set()))
                cell.bind("<Control-Button-1>", lambda _e, p=path: _toggle_compare(p))
                cell.bind("<Double-Button-1>", lambda _e, p=path: _use(p))
                cell.bind("<Button-3>", lambda e, p=path: _gallery_menu(e, p))
                cell.bind("<Delete>", lambda _e: _delete())
                cell.bind("<Return>", lambda _e: _use())
                for key, step in (("Left", -1), ("Right", 1), ("Up", "-row"),
                                  ("Down", "row")):
                    cell.bind(f"<{key}>", lambda _e, c=cell, s=step: _move(c, s))
            if len(files) > state["show"]:
                more_btn.grid(row=0, column=0)      # marks it shown; _place_cells moves it
            _place_cells()
            state["compare"] = [p for p in state["compare"] if p in files]
            _mark_compare()
            keep = select or state["selected"]
            _select(keep if keep in files else None)
        more_btn.config(command=lambda: (state.update(show=state["show"] + 48),
                                         _refresh_gallery()))

        def _move(cell, step) -> str:
            """Arrow keys: select the neighbouring picture and keep it in view."""
            cells = [w for w in grid.winfo_children() if getattr(w, "_path", None)]
            if cell not in cells:
                return "break"
            cols = state["cols"]
            delta = {"row": cols, "-row": -cols}.get(step, step)
            i = cells.index(cell) + delta
            if not 0 <= i < len(cells):
                return "break"
            target = cells[i]
            _select(target._path)
            target.focus_set()
            self.root.update_idletasks()
            total = max(1, grid.winfo_height())
            top, bottom = thumbs.canvas.yview()
            y0 = target.winfo_y() / total
            y1 = (target.winfo_y() + target.winfo_height()) / total
            if y0 < top:
                thumbs.canvas.yview_moveto(y0)
            elif y1 > bottom:
                thumbs.canvas.yview_moveto(max(0.0, y1 - (bottom - top)))
            return "break"

        def _gallery_menu(e, path: str) -> None:
            _select(path)
            m = tk.Menu(tab, tearoff=0)
            m.add_command(label="Use for this caption", command=_use)
            if self._gallery_meta(path).get("prompt"):
                m.add_command(label="Reuse its prompt", command=_reuse)
            m.add_command(label="Show in folder", command=lambda: subprocess.Popen(
                ["explorer", "/select,", os.path.normpath(path)]))
            m.add_separator()
            m.add_command(label="Delete…", command=_delete)
            try:
                m.tk_popup(e.x_root, e.y_root)
            finally:
                m.grab_release()

        def _use(path: Optional[str] = None) -> None:
            path = path or state["selected"]
            if not path or not os.path.exists(path):
                return
            _save_settings()
            self._load_source(path, generated=True)
            self._source_ai = True
            log.info("IMAGEGEN_USED  %s", path)
            status.config(text="✓ Using " + os.path.basename(path) + " for this caption.",
                          foreground="")
            self._view_var.set("builder")
            self._apply_view()

        def _delete() -> None:
            path = state["selected"]
            if not path or not messagebox.askyesno(
                    "Delete picture", f"Delete {os.path.basename(path)}?", parent=tab):
                return
            for p in (path, os.path.splitext(path)[0] + ".json"):
                try:
                    os.remove(p)
                except OSError:
                    pass
            state["selected"] = None
            _refresh_gallery()

        def _reuse() -> None:
            meta = self._gallery_meta(state["selected"] or "")
            if meta.get("prompt"):
                prompt_box.delete("1.0", "end")
                prompt_box.insert("1.0", meta["prompt"])
                if meta.get("negative") is not None:
                    neg_var.set(meta["negative"])
                scroll.to_top()
        use_btn.config(command=_use)
        del_btn.config(command=_delete)
        reuse_btn.config(command=_reuse)

        # ---------------- Model & server
        srv_open = tk.BooleanVar(value=cfg["server_open"])
        srv_btn = ttk.Button(body, style="Small.TButton")
        srv_btn.grid(row=1, column=0, sticky="w")
        srv = ttk.LabelFrame(body, text="", padding=(8, 6))
        srv.columnconfigure(1, weight=1)

        def _toggle_srv(flip: bool = True) -> None:
            if flip:
                srv_open.set(not srv_open.get())
            if srv_open.get():
                srv.grid(row=2, column=0, sticky="ew", pady=(4, 8))
                srv_btn.config(text="▾ Model & server")
            else:
                srv.grid_forget()
                srv_btn.config(text="▸ Model & server")
        srv_btn.config(command=_toggle_srv)

        r = 0
        ttk.Label(srv, text="Engine:").grid(row=r, column=0, sticky="w")
        backend_var = tk.StringVar(value=image_gen.BACKENDS[cfg["backend"]])
        ttk.Combobox(srv, textvariable=backend_var, values=list(image_gen.BACKENDS.values()),
                     state="readonly", width=22).grid(row=r, column=1, sticky="w")
        r += 1
        ttk.Label(srv, text="Address:").grid(row=r, column=0, sticky="w", pady=(4, 0))
        arow = ttk.Frame(srv)
        arow.grid(row=r, column=1, sticky="ew", pady=(4, 0))
        url_var = tk.StringVar(value=cfg["urls"][cfg["backend"]])
        ttk.Entry(arow, textvariable=url_var, width=24).pack(side="left", fill="x",
                                                             expand=True)
        connect_btn = ttk.Button(arow, text="Connect", style="Small.TButton")
        connect_btn.pack(side="left", padx=(6, 0))
        r += 1
        ttk.Label(srv, text="Start with:").grid(row=r, column=0, sticky="w", pady=(4, 0))
        launch_row = ttk.Frame(srv)
        launch_row.grid(row=r, column=1, sticky="ew", pady=(4, 0))
        launch = {"path": cfg["launch"]}
        launch_lbl = ttk.Label(launch_row, style="Muted.TLabel")
        launch_lbl.pack(side="left")
        start_btn = ttk.Button(launch_row, text="▶ Start", style="Small.TButton")
        start_btn.pack(side="right")
        tooltip(start_btn, "Start your server, then connect once it's up.")

        def _show_launch() -> None:
            launch_lbl.config(text=os.path.basename(launch["path"]) if launch["path"]
                              else "(choose how to start your server →)")
            start_btn.config(text="▶ Start" if launch["path"] else "Choose…")

        def _start_server() -> None:
            if not launch["path"] or not os.path.isfile(launch["path"]):
                path = filedialog.askopenfilename(
                    parent=tab, title="How your server starts (e.g. ComfyUI's run_cpu.bat, "
                                      "run_nvidia_gpu.bat, or webui-user.bat)",
                    filetypes=[("Start file", "*.bat *.cmd *.exe *.py"), ("All files", "*.*")])
                if not path:
                    return
                launch["path"] = path
                _show_launch()
                _save_settings()
            path = launch["path"]
            try:
                if path.lower().endswith(".py"):
                    cmd = [sys.executable, path]
                elif path.lower().endswith((".bat", ".cmd")):
                    cmd = ["cmd", "/c", path]
                else:
                    cmd = [path]
                subprocess.Popen(cmd, cwd=os.path.dirname(path),
                                 creationflags=subprocess.CREATE_NEW_CONSOLE)
            except OSError as e:
                srv_status.config(text=f"⚠ Couldn't start it: {e}", foreground="#c0392b")
                return
            srv_status.config(text="Starting the server… (its own window opens; this can take "
                                   "a minute)", foreground="")
            started = time.time()

            def _poll() -> None:
                if not tab.winfo_exists():
                    return
                if state.get("connected"):
                    return
                if time.time() - started > 240:
                    srv_status.config(text="⚠ The server didn't answer in 4 minutes — check "
                                           "its window for errors.", foreground="#c0392b")
                    return
                _connect(quiet=True)
                self.root.after(5000, _poll)
            self.root.after(5000, _poll)
        start_btn.config(command=_start_server)
        launch_lbl.bind("<Double-Button-1>", lambda _e: (launch.update(path=""),
                                                          _start_server()))
        tooltip(launch_lbl, "Double-click to choose a different start file.")
        _show_launch()
        r += 1
        srv_status = ttk.Label(srv, style="Muted.TLabel", wraplength=370, justify="left",
                               text="Start ComfyUI (or AUTOMATIC1111 / Forge with --api), "
                                    "then Connect.")
        srv_status.grid(row=r, column=0, columnspan=2, sticky="w", pady=(2, 0))
        r += 1
        ttk.Label(srv, text="Model:").grid(row=r, column=0, sticky="w", pady=(6, 0))
        model_var = tk.StringVar(value=cfg["model"])
        model_combo = ttk.Combobox(srv, textvariable=model_var, width=30,
                                   values=[cfg["model"]] if cfg["model"] else [])
        model_combo.grid(row=r, column=1, sticky="ew", pady=(6, 0))
        r += 1
        ttk.Label(srv, text="LoRAs:").grid(row=r, column=0, sticky="nw", pady=(6, 0))
        lrow = ttk.Frame(srv)
        lrow.grid(row=r, column=1, sticky="ew", pady=(6, 0))
        lora_list = tk.Listbox(lrow, selectmode="multiple", height=4, exportselection=False,
                               activestyle="none", relief="solid", bd=1)
        lora_list.pack(side="left", fill="x", expand=True)
        lora_side = ttk.Frame(lrow)
        lora_side.pack(side="left", padx=(6, 0), anchor="n")
        ttk.Label(lora_side, text="Strength").pack()
        strength_var = tk.DoubleVar(value=0.8)
        ttk.Spinbox(lora_side, from_=-2.0, to=2.0, increment=0.1, textvariable=strength_var,
                    width=5).pack()
        lora_strength: dict = dict(cfg["loras"])
        lora_names: list = []

        def _show_loras(names: list) -> None:
            lora_names[:] = names
            lora_list.delete(0, "end")
            for n in names:
                tag = f"  ({lora_strength[n]:g})" if n in lora_strength else ""
                lora_list.insert("end", n + tag)
                if n in lora_strength:
                    lora_list.selection_set("end")

        def _lora_pick(_e=None) -> None:
            picked = {lora_names[i] for i in lora_list.curselection()}
            try:
                s = float(strength_var.get())
            except (tk.TclError, ValueError):
                s = 0.8
            for n in list(lora_strength):
                if n not in picked:
                    del lora_strength[n]
            for n in picked:
                lora_strength.setdefault(n, s)
            _show_loras(lora_names)
        lora_list.bind("<<ListboxSelect>>", _lora_pick)

        def _set_strength(*_a) -> None:
            try:
                s = float(strength_var.get())
            except (tk.TclError, ValueError):
                return
            for i in lora_list.curselection():
                lora_strength[lora_names[i]] = s
            _show_loras(lora_names)
        strength_var.trace_add("write", _set_strength)
        tooltip(lora_list, "Click LoRAs to add them (click again to drop). The strength box "
                           "sets the\nstrength of the ones picked. LCM / Turbo LoRAs need 4-8 "
                           "steps and CFG 1-2.")
        _show_loras([n for n, _s in cfg["loras"]])
        r += 1
        ttk.Label(srv, text="Models folder:").grid(row=r, column=0, sticky="w", pady=(6, 0))
        frow = ttk.Frame(srv)
        frow.grid(row=r, column=1, sticky="ew", pady=(6, 0))
        root_var = tk.StringVar(value=cfg["models_root"])
        ttk.Entry(frow, textvariable=root_var, width=20).pack(side="left", fill="x",
                                                              expand=True)

        def _browse_root() -> None:
            d = filedialog.askdirectory(parent=tab, title="The server's models folder (the one "
                                                          "with checkpoints and loras in it)")
            if d:
                root_var.set(d)
                _save_settings()
        ttk.Button(frow, text="…", width=3, style="Small.TButton",
                   command=_browse_root).pack(side="left", padx=(4, 0))
        ttk.Button(frow, text="📂", width=3, style="Small.TButton",
                   command=lambda: os.path.isdir(root_var.get()) and os.startfile(
                       root_var.get())).pack(side="left", padx=(4, 0))
        r += 1
        ttk.Label(srv, style="Muted.TLabel", wraplength=370, justify="left",
                  text="Where your server keeps models (e.g. ComfyUI\\models). Downloads go "
                       "into its checkpoints / loras folders; Connect again to see them."
                  ).grid(row=r, column=0, columnspan=2, sticky="w")
        r += 1
        ttk.Label(srv, text="Download:").grid(row=r, column=0, sticky="w", pady=(6, 0))
        drow = ttk.Frame(srv)
        drow.grid(row=r, column=1, sticky="ew", pady=(6, 0))
        dl_url = tk.StringVar()
        dl_entry = ttk.Entry(drow, textvariable=dl_url, width=18)
        dl_entry.pack(side="left", fill="x", expand=True)
        tooltip(dl_entry, "Paste a download link to a .safetensors model or LoRA\n"
                          "(Hugging Face, Civitai…). Only .safetensors files are kept.")
        dl_kind = tk.StringVar(value="Model")
        ttk.Combobox(drow, textvariable=dl_kind, values=["Model", "LoRA"], state="readonly",
                     width=6).pack(side="left", padx=(4, 0))
        dl_btn = ttk.Button(drow, text="Get", style="Small.TButton")
        dl_btn.pack(side="left", padx=(4, 0))
        r += 1
        krow = ttk.Frame(srv)
        krow.grid(row=r, column=1, sticky="ew")
        ttk.Label(krow, text="Civitai key:", style="Muted.TLabel").pack(side="left")
        key_var = tk.StringVar(value=cfg["civitai_key"])
        ttk.Entry(krow, textvariable=key_var, width=14, show="•").pack(side="left", padx=4)
        r += 1
        ttk.Label(srv, text="This PC:").grid(row=r, column=0, sticky="w", pady=(8, 0))
        preset_labels = {k: v["label"] for k, v in image_gen.PRESETS.items()}
        preset_var = tk.StringVar(value=preset_labels[cfg["preset"]])
        ttk.Combobox(srv, textvariable=preset_var, values=list(preset_labels.values()),
                     state="readonly", width=30).grid(row=r, column=1, sticky="w", pady=(8, 0))
        r += 1
        preset_note = ttk.Label(srv, style="Muted.TLabel", wraplength=370, justify="left")
        preset_note.grid(row=r, column=0, columnspan=2, sticky="w")
        r += 1
        qrow = ttk.Frame(srv)
        qrow.grid(row=r, column=1, sticky="w", pady=(4, 0))
        ttk.Label(srv, text="Quality:").grid(row=r, column=0, sticky="w", pady=(4, 0))
        ttk.Label(qrow, text="Steps").pack(side="left")
        steps_var = tk.IntVar()
        ttk.Spinbox(qrow, from_=1, to=80, textvariable=steps_var, width=4).pack(
            side="left", padx=(4, 10))
        ttk.Label(qrow, text="CFG").pack(side="left")
        cfg_var = tk.DoubleVar()
        ttk.Spinbox(qrow, from_=1.0, to=20.0, increment=0.5, textvariable=cfg_var,
                    width=5).pack(side="left", padx=4)
        r += 1
        srow = ttk.Frame(srv)
        srow.grid(row=r, column=1, sticky="w", pady=(4, 0))
        ttk.Label(srv, text="Sampler:").grid(row=r, column=0, sticky="w", pady=(4, 0))
        sampler_var = tk.StringVar(value=cfg["sampler"] or "Auto")
        sampler_box = ttk.Combobox(srow, textvariable=sampler_var, state="readonly", width=15,
                                   values=["Auto"] + list(image_gen.SAMPLERS))
        sampler_box.pack(side="left")
        scheduler_var = tk.StringVar(value=cfg["scheduler"] or "Auto")
        ttk.Combobox(srow, textvariable=scheduler_var, state="readonly", width=11,
                     values=["Auto"] + list(image_gen.SCHEDULERS)).pack(side="left", padx=4)
        tooltip(sampler_box, "Auto uses the PC preset's sampler. Pick \"lcm\" for LCM models "
                             "or the\nLCM LoRA (it sets 6 steps and CFG 1.5 for you).")

        def _on_sampler(*_a) -> None:
            if sampler_var.get() == "lcm":
                steps_var.set(6)
                cfg_var.set(1.5)
        sampler_var.trace_add("write", _on_sampler)
        r += 1
        ttk.Label(srv, text="GIF workflow:").grid(row=r, column=0, sticky="w", pady=(6, 0))
        grow = ttk.Frame(srv)
        grow.grid(row=r, column=1, sticky="ew", pady=(6, 0))
        gif_wf = {"path": cfg["gif_workflow"]}
        gif_lbl = ttk.Label(grow, style="Muted.TLabel")
        gif_lbl.pack(side="left")

        def _show_gif_wf() -> None:
            gif_lbl.config(text=os.path.basename(gif_wf["path"]) if gif_wf["path"]
                           else "(none — needed for GIFs)")

        def _choose_gif_wf() -> None:
            path = filedialog.askopenfilename(
                parent=tab, title="ComfyUI text-to-GIF workflow (API format)",
                filetypes=[("Workflow", "*.json"), ("All files", "*.*")])
            if not path:
                return
            try:
                comfy_client.fill_workflow(comfy_client.load_workflow(path), [], "test")
            except comfy_client.ComfyError as e:
                messagebox.showerror("AI GIF", str(e), parent=tab)
                return
            gif_wf["path"] = path
            _show_gif_wf()
            _save_settings()
        ttk.Button(grow, text="Choose…", style="Small.TButton",
                   command=_choose_gif_wf).pack(side="right")
        _show_gif_wf()
        r += 1
        explicit_var = tk.BooleanVar(value=cfg["allow_explicit"])
        ttk.Checkbutton(srv, text="Allow explicit content (porn)", variable=explicit_var).grid(
            row=r, column=0, columnspan=2, sticky="w", pady=(8, 0))
        r += 1
        ttk.Label(srv, style="Muted.TLabel", wraplength=370, justify="left", text=(
            "Adults only: \"adult\" is added to every prompt and minors to everything left "
            "out; prompts that mention anyone under 18 or name a celebrity are refused; and "
            "every result is checked by the picture model before it's kept. Off: explicit "
            "sex is left out too.")).grid(row=r, column=0, columnspan=2, sticky="w")

        def _backend() -> str:
            return next(k for k, v in image_gen.BACKENDS.items() if v == backend_var.get())

        def _on_backend(*_a) -> None:
            url_var.set(cfg["urls"][_backend()])
            gif_rb.config(state="normal" if _backend() == image_gen.COMFY else "disabled")
            if _backend() != image_gen.COMFY:
                kind_var.set("still")
        backend_var.trace_add("write", _on_backend)

        def _preset() -> str:
            return next(k for k, v in preset_labels.items() if v == preset_var.get())

        def _on_preset(*_a, first=False) -> None:
            p = image_gen.PRESETS[_preset()]
            preset_note.config(text=p["note"])
            if first and cfg["steps"]:
                steps_var.set(int(cfg["steps"]))
                cfg_var.set(float(cfg["cfg"] or p["cfg"]))
            else:
                steps_var.set(p["steps"])
                cfg_var.set(p["cfg"])
        preset_var.trace_add("write", _on_preset)
        _on_preset(first=True)

        def _save_settings() -> None:
            urls = dict(cfg["urls"])
            urls[_backend()] = url_var.get().strip() or image_gen.DEFAULT_URLS[_backend()]
            cfg["urls"] = urls
            try:
                steps, cfgv = int(steps_var.get()), float(cfg_var.get())
            except (tk.TclError, ValueError):
                steps, cfgv = None, None
            recent_store.set_setting("imagegen", {
                "backend": _backend(), "urls": urls, "model": model_var.get(),
                "loras": [[n, s] for n, s in lora_strength.items()],
                "models_root": root_var.get().strip(), "civitai_key": key_var.get().strip(),
                "preset": _preset(), "shape": shape_var.get(), "count": count_var.get(),
                "steps": steps, "cfg": cfgv, "negative": neg_var.get(),
                "allow_explicit": explicit_var.get(), "gif_workflow": gif_wf["path"],
                "prompt": prompt_box.get("1.0", "end-1c"), "server_open": srv_open.get(),
                "launch": launch["path"],
                "sampler": "" if sampler_var.get() == "Auto" else sampler_var.get(),
                "scheduler": "" if scheduler_var.get() == "Auto" else scheduler_var.get(),
                "settings_hidden": self._ai_settings_hidden})

        def _connect(quiet: bool = False) -> None:
            backend, url = _backend(), url_var.get().strip()
            if not quiet:
                srv_status.config(text="Connecting…", foreground="")

            def _work() -> None:
                try:
                    models = image_gen.list_models(backend, url)
                    loras = image_gen.list_loras(backend, url)
                    hw, tier = "", None
                    if backend == image_gen.COMFY:
                        stats = comfy_client.check(url)
                        hw = comfy_client.describe_server(stats) or ""
                        tier = image_gen.detect_tier(stats)
                    text = (f"✓ Connected — {len(models)} model(s), {len(loras)} LoRA(s)"
                            + (f" · {hw}" if hw else ""))
                    err = None
                except (image_gen.ImageGenError, comfy_client.ComfyError) as e:
                    models, loras, tier, text, err = [], [], None, f"⚠ {e}", True

                def _done() -> None:
                    if quiet and err:
                        return
                    srv_status.config(text=text, foreground="#c0392b" if err else "")
                    if models:
                        model_combo.config(values=models)
                        if model_var.get() not in models:
                            model_var.set(models[0])
                    if not err:
                        _show_loras(loras)
                    if tier and not cfg.get("preset_set"):
                        preset_var.set(preset_labels[tier])
                    state["connected"] = not err
                _ui(_done)
            threading.Thread(target=_work, daemon=True).start()
        connect_btn.config(command=_connect)

        def _download() -> None:
            url = dl_url.get().strip()
            folder_root = root_var.get().strip()
            if not folder_root or not os.path.isdir(folder_root):
                srv_status.config(text="⚠ Choose the server's models folder first (… button).",
                                  foreground="#c0392b")
                return
            folder = image_gen.model_dir(folder_root, _backend(),
                                         "lora" if dl_kind.get() == "LoRA" else "model")
            dl_btn.config(state="disabled")
            _save_settings()

            def _progress(t: str) -> None:
                _ui(lambda: srv_status.config(text=t, foreground=""))

            def _work() -> None:
                try:
                    path, err = image_gen.download_model(url, folder, _progress,
                                                         token=key_var.get().strip()), None
                except image_gen.ImageGenError as e:
                    path, err = None, str(e)

                def _done() -> None:
                    dl_btn.config(state="normal")
                    if err:
                        srv_status.config(text=f"⚠ {err}", foreground="#c0392b")
                        return
                    dl_url.set("")
                    srv_status.config(text=f"✓ Saved {os.path.basename(path)}.", foreground="")
                    _connect(quiet=True)
                _ui(_done)
            threading.Thread(target=_work, daemon=True).start()
        dl_btn.config(command=_download)

        def _from_story() -> None:
            story = self._get_caption_text().strip()
            if not story:
                status.config(text="⚠ Write or paste the caption story first.",
                              foreground="#c0392b")
                return
            story_btn.config(state="disabled")
            genre = _genre()
            status.config(text="Your AI writer is describing the picture…", foreground="")

            def _work() -> None:
                try:
                    text, err = ai_writer.image_prompt(story, ai_writer.load_settings(),
                                                       genre=genre), None
                except ai_writer.AIWriterError as e:
                    text, err = None, str(e)

                def _done() -> None:
                    story_btn.config(state="normal")
                    if text:
                        prompt_box.delete("1.0", "end")
                        prompt_box.insert("1.0", text)
                        status.config(text="✓ Prompt written — edit it if you like.",
                                      foreground="")
                    else:
                        status.config(text=f"⚠ {err}", foreground="#c0392b")
                _ui(_done)
            threading.Thread(target=_work, daemon=True).start()
        story_btn.config(command=_from_story)

        def _save_result(frames: list, durations: list, meta: dict) -> str:
            os.makedirs(self._GEN_DIR, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            ext = ".gif" if len(frames) > 1 else ".png"
            path = os.path.join(self._GEN_DIR, f"ai_{stamp}{ext}")
            n = 2
            while os.path.exists(path):
                path = os.path.join(self._GEN_DIR, f"ai_{stamp}_{n}{ext}")
                n += 1
            if len(frames) > 1:
                frames[0].save(path, save_all=True, append_images=frames[1:],
                               duration=[max(20, int(d or 100)) for d in durations], loop=0,
                               disposal=2)
            else:
                frames[0].save(path)
            with open(os.path.splitext(path)[0] + ".json", "w", encoding="utf-8") as f:
                json.dump(meta, f, indent=1)
            return path

        state.setdefault("queue", [])

        def _mmss(secs: float) -> str:
            secs = int(secs)
            return f"{secs // 60}:{secs % 60:02d}"

        def _work_units(job: dict) -> float:
            """Pixels x steps x pictures — what a picture's time scales with."""
            w, h = image_gen.size_for(job["preset"], job["shape"])
            steps = int(job["steps"] or image_gen.PRESETS[job["preset"]]["steps"])
            return w * h / 1e6 * steps * max(1, int(job["count"]))

        def _eta(job: dict) -> Optional[float]:
            """Seconds this job should take, from how fast this model went
            before on this PC (None until it has made one)."""
            if job.get("gif_workflow"):
                return None
            rate = (recent_store.get_setting("imagegen_speed", {}) or {}).get(job["model"])
            return rate * _work_units(job) + 3 if rate else None

        def _learn_speed(job: dict, secs: float) -> None:
            if job.get("gif_workflow") or secs <= 0:
                return
            speeds = dict(recent_store.get_setting("imagegen_speed", {}) or {})
            rate = max(0.0, secs - 3) / max(0.01, _work_units(job))
            old = speeds.get(job["model"])
            speeds[job["model"]] = rate if not old else old * 0.5 + rate * 0.5
            recent_store.set_setting("imagegen_speed", speeds)

        def _generate() -> None:
            prompt = prompt_box.get("1.0", "end-1c").strip()
            try:
                image_gen.check_prompt(prompt)
            except image_gen.ImageGenError as e:
                status.config(text=f"⚠ {e}", foreground="#c0392b")
                return
            sexual = explicit_var.get() or content_rules.is_sexual(prompt)
            if sexual and not ai_writer.load_settings().get("vision_model"):
                status.config(foreground="#c0392b", text=(
                    "⚠ Sexual pictures need the picture model to check every result (that "
                    "everyone looks 18 or older). Choose one under ⚙ Settings → AI Writer "
                    "Settings → Picture model."))
                return
            if kind_var.get() == "gif" and not gif_wf["path"]:
                status.config(text="⚠ Choose your ComfyUI text-to-GIF workflow under Model & "
                                   "server first.", foreground="#c0392b")
                srv_open.set(True)
                _toggle_srv(flip=False)
                if self._ai_settings_hidden:
                    _toggle_side()
                return
            if not model_var.get() and kind_var.get() != "gif":
                status.config(text="⚠ Connect to your server and pick a model (Model & "
                                   "server).", foreground="#c0392b")
                srv_open.set(True)
                _toggle_srv(flip=False)
                if self._ai_settings_hidden:
                    _toggle_side()
                return
            _save_settings()
            _hint, tags, subject = genres.image_hint(_genre())
            if people_var.get() == "No":
                tags, subject = "", "none"
            job = dict(backend=_backend(), base=url_var.get().strip(), model=model_var.get(),
                       prompt=prompt, negative=neg_var.get(), preset=_preset(),
                       shape=shape_var.get(), count=count_var.get(), steps=steps_var.get(),
                       cfg=cfg_var.get(), allow_explicit=explicit_var.get(),
                       gif_workflow=gif_wf["path"] if kind_var.get() == "gif" else "",
                       tags=tags, subject=subject, loras=list(lora_strength.items()),
                       sampler="" if sampler_var.get() == "Auto" else sampler_var.get(),
                       scheduler="" if scheduler_var.get() == "Auto" else scheduler_var.get())
            est = _eta(job)

            def _run() -> None:
                cancel = threading.Event()
                state["cancel"] = cancel
                for b in (stop_btn, q_stop):
                    b.config(state="normal")
                started = time.time()

                def _progress(text: str) -> None:
                    secs = int(time.time() - started)
                    of = f" of about {_mmss(est)}" if est else ""
                    _ui(lambda: status.config(
                        text=f"{text}  ({secs // 60}:{secs % 60:02d}{of})"
                             + (f" · {len(state['queue'])} queued" if state["queue"] else ""),
                        foreground=""))

                def _work() -> None:
                    saved, dropped, err = [], 0, None
                    try:
                        out = image_gen.generate(
                            job["backend"], job["base"], job["model"], job["prompt"],
                            job["negative"], preset=job["preset"], shape=job["shape"],
                            count=job["count"], steps=job["steps"], cfg=job["cfg"],
                            allow_explicit=job["allow_explicit"],
                            gif_workflow=job["gif_workflow"], subject=job["subject"],
                            tags=job["tags"], loras=job["loras"], sampler=job["sampler"],
                            scheduler=job["scheduler"], progress=_progress, cancel=cancel)
                        settings = ai_writer.load_settings()
                        for frames, durations in out:
                            if settings.get("vision_model"):
                                _progress("Checking the picture…")
                                try:
                                    young = ai_writer.looks_underage(
                                        frames[len(frames) // 2], settings, cancel)
                                except ai_writer.AIWriterError:
                                    young = sexual      # can't check: keep only if not sexual
                                if young:
                                    dropped += 1
                                    log.info("IMAGEGEN_DROPPED  picture model: may be under 18")
                                    continue
                            saved.append(_save_result(frames, durations, {
                                "prompt": job["prompt"], "negative": job["negative"],
                                "model": job["model"], "loras": job["loras"],
                                "genre": (_genre() or {}).get("name", ""),
                                "made": time.strftime("%Y-%m-%d %H:%M")}))
                    except (image_gen.ImageGenError, comfy_client.ComfyError) as e:
                        err = str(e)
                    except OSError as e:
                        err = f"Couldn't save the picture: {e}"

                    def _done() -> None:
                        state["cancel"] = None
                        if cancel.is_set():
                            state["queue"].clear()       # Stop stops the queue too
                        if not err and not cancel.is_set():
                            _learn_speed(job, time.time() - started)
                        if state["queue"]:
                            self.root.after(300, state["queue"].pop(0))
                        else:
                            for b in (stop_btn, q_stop):
                                b.config(state="disabled")
                        if err:
                            status.config(text=f"⚠ {err}", foreground="#c0392b")
                            return
                        note = (f" ({dropped} not kept: the picture model wasn't sure everyone "
                                "looks 18 or older)") if dropped else ""
                        secs = int(time.time() - started)
                        if saved:
                            status.config(text=f"✓ Made {len(saved)} in {secs // 60}:{secs % 60:02d}"
                                               f" — in the gallery{note}.", foreground="")
                            _refresh_gallery(select=saved[0])
                        else:
                            status.config(text="⚠ Nothing kept" + note + ". Try again.",
                                          foreground="#c0392b")
                    _ui(_done)
                threading.Thread(target=_work, daemon=True).start()

            if state["cancel"] is not None:
                state["queue"].append(_run)
                status.config(text=f"Added to the queue — {len(state['queue'])} waiting. "
                                   "(Stop clears the queue.)", foreground="")
                return
            _run()
        gen_btn.config(command=_generate)
        stop_btn.config(command=lambda: state["cancel"] and state["cancel"].set())
        prompt_box.bind("<Control-Return>",
                        lambda _e: (gen_btn.instate(["!disabled"]) and _generate(), "break")[1])
        tooltip(gen_btn, "Make the picture(s) — or press Ctrl+Enter in the description.\n"
                         "While one is being made, this adds to the queue.")

        # Keep the settings when the view is left (and when the app closes);
        # coming back picks up Write with AI's genre and any new pictures.
        self._ai_on_hide = lambda: (_stop_anim(), _save_settings())

        def _recolor() -> None:
            """A theme switch: classic tk widgets don't follow ttk styles."""
            c = themes.classic_colors(self._theme_name)
            prompt_box.configure(bg=c["input_bg"], fg=c["fg"], insertbackground=c["fg"])
            prompt_hint.update()
            lora_list.configure(bg=c["input_bg"], fg=c["fg"])
            for sf in (scroll, thumbs):
                sf._match_bg()
            for w in [big] + list(grid.winfo_children()):
                if isinstance(w, tk.Label):
                    w.configure(bg=c["bg"])
        self._ai_recolor = _recolor
        self._ai_on_show = lambda: (_sync_genre_from_writer(), _refresh_gallery())
        _on_backend()
        _toggle_srv(flip=False)
        _refresh_gallery()
        self._ai_tab_connect = lambda: _connect(quiet=True)
        if cfg["model"]:
            self.root.after(1500, lambda: _connect(quiet=True))

    def _comfy_settings(self) -> dict:
        cfg = recent_store.get_setting("comfy", {}) or {}
        wf = cfg.get("workflow") or ""
        return {"url": cfg.get("url") or comfy_client.DEFAULT_URL,
                "workflow": wf if wf and os.path.isfile(wf) else "",
                "allow_explicit": bool(cfg.get("allow_explicit", False))}

    @staticmethod
    def _comfy_age_check(pictures: list, prompt: str, progress,
                         cancel: Optional[threading.Event]) -> Optional[bool]:
        """The picture model's look at who's in the picture(s) before AI
        video is made: True if someone may be under 18, False if they all
        look adult, None if it couldn't check. Non-sexual motion is made for
        anyone; a sexual description needs the check, and is refused (by
        raising comfy_client.ComfyError) when someone may be under 18.
        Explicit content is only let through for checked adults (see
        comfy_client.generate). Runs off the Tk thread."""
        sexual = content_rules.is_sexual(prompt)
        settings = ai_writer.load_settings()
        if not settings.get("vision_model"):
            if sexual:
                raise comfy_client.ComfyError(
                    "A sexual description needs the picture model to check the picture first "
                    "(that everyone in it looks 18 or older). Choose one under ⚙ Settings → AI "
                    "Writer Settings → Picture model. Non-sexual motion works without it.")
            return None
        progress("Checking the picture…")
        minor = False
        for pic in pictures:
            try:
                minor = minor or ai_writer.looks_underage(pic, settings, cancel)
            except ai_writer.AIWriterError as e:
                if cancel is not None and cancel.is_set():
                    raise comfy_client.ComfyError("cancelled") from None
                if sexual:
                    raise comfy_client.ComfyError(
                        "The picture model couldn't check the picture, and sexual AI video "
                        f"isn't made without that check.\n\n{e}") from None
                return None
        if minor and sexual:
            log.info("COMFY_REFUSED  sexual description, picture may show a minor")
            raise comfy_client.ComfyError(
                "This can't be made: the picture model thinks someone in this picture may be "
                "under 18, and the description is sexual. Non-sexual motion (walking, turning, "
                "smiling…) is fine.")
        return minor

    def _comfy_settings_dialog(self, parent=None) -> None:
        parent = parent or self.root
        cfg = self._comfy_settings()
        dlg = tk.Toplevel(parent)
        dlg.title("AI Video — ComfyUI")
        dlg.transient(parent)
        dlg.resizable(False, False)
        body = ttk.Frame(dlg, padding=14)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        ttk.Label(body, wraplength=470, justify="left", text=(
            "AI video needs a strong NVIDIA graphics card (roughly 8–24 GB of video "
            "memory), so it runs in ComfyUI — free, on this PC, another PC at home, or a "
            "rented cloud GPU — and Caption Creator sends it your picture and description."
            "\n\n1. In ComfyUI, open an image-to-video workflow (e.g. Workflow → Browse "
            "Templates → Video, then a Wan or LTX image-to-video one), download the models "
            "it asks for, and check it runs.\n2. Use Workflow → Export (API) and choose that "
            "file below.\n\nYour picture goes into its Load Image node and your description "
            "into its prompt (or wherever you type %prompt% and %image%).")).grid(
            row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(body, text="Address:").grid(row=1, column=0, sticky="w", pady=(12, 4))
        url_var = tk.StringVar(value=cfg["url"])
        ttk.Entry(body, textvariable=url_var, width=36).grid(row=1, column=1, sticky="ew",
                                                             padx=6, pady=(12, 4))
        ttk.Label(body, text="Workflow:").grid(row=2, column=0, sticky="w", pady=4)
        wf_var = tk.StringVar(value=cfg["workflow"])
        wf_label = ttk.Label(body, style="Muted.TLabel", width=36,
                             text=os.path.basename(cfg["workflow"]) or "(none chosen)")
        wf_label.grid(row=2, column=1, sticky="w", padx=6)
        status = ttk.Label(body, wraplength=470, justify="left", text="")
        status.grid(row=4, column=0, columnspan=3, sticky="w", pady=(8, 0))
        explicit_var = tk.BooleanVar(value=cfg["allow_explicit"])
        content = ttk.Frame(body)
        content.grid(row=3, column=0, columnspan=3, sticky="w", pady=(10, 0))
        ttk.Checkbutton(content, text="Allow explicit content (porn)",
                        variable=explicit_var).pack(anchor="w")
        ttk.Label(content, style="Muted.TLabel", wraplength=470, justify="left", text=(
            "Off: videos are kept erotic and suggestive — explicit sex and genitals are "
            "added to the workflow's negative prompt. On: your model may make explicit "
            "videos, once the picture model has checked everyone in the picture looks 18 "
            "or older. Sexual videos of anyone who may be under 18 are never made; "
            "non-sexual motion is fine for anyone.")).pack(
            anchor="w", pady=(2, 0))

        def _choose_wf() -> None:
            path = filedialog.askopenfilename(parent=dlg, title="ComfyUI workflow (API format)",
                                              filetypes=[("Workflow", "*.json"),
                                                         ("All files", "*.*")])
            if not path:
                return
            try:
                wf = comfy_client.load_workflow(path)
                _filled, notes = comfy_client.fill_workflow(wf, ["test.png"], "test")
            except comfy_client.ComfyError as e:
                status.config(text=f"⚠ {e}", foreground="#c0392b")
                return
            wf_var.set(path)
            wf_label.config(text=os.path.basename(path))
            status.config(text="✓ Ready: " + "; ".join(notes), foreground="")

        def _test() -> None:
            status.config(text="Connecting…", foreground="")
            url = url_var.get().strip()

            def _work() -> None:
                try:
                    text, ok = "✓ " + (comfy_client.describe_server(
                        comfy_client.check(url)) or "Connected"), True
                except comfy_client.ComfyError as e:
                    text, ok = f"⚠ {e}", False
                self.root.after(0, lambda: status.config(
                    text=text, foreground="" if ok else "#c0392b")
                    if dlg.winfo_exists() else None)
            threading.Thread(target=_work, daemon=True).start()

        ttk.Button(body, text="Test", style="Small.TButton", command=_test).grid(
            row=1, column=2, pady=(12, 4))
        ttk.Button(body, text="Choose…", style="Small.TButton", command=_choose_wf).grid(
            row=2, column=2)

        def _save() -> None:
            wf = wf_var.get()
            if wf and os.path.abspath(os.path.dirname(wf)) != os.path.abspath(self._COMFY_DIR):
                try:
                    os.makedirs(self._COMFY_DIR, exist_ok=True)
                    dest = os.path.join(self._COMFY_DIR, os.path.basename(wf))
                    shutil.copyfile(wf, dest)
                    wf = dest
                except OSError as e:
                    messagebox.showerror("AI Video", f"Couldn't keep a copy of the workflow: {e}",
                                         parent=dlg)
                    return
            recent_store.set_setting("comfy", {"url": url_var.get().strip()
                                               or comfy_client.DEFAULT_URL, "workflow": wf,
                                               "allow_explicit": explicit_var.get()})
            dlg.destroy()

        btns = ttk.Frame(body)
        btns.grid(row=5, column=0, columnspan=3, sticky="e", pady=(14, 0))
        ttk.Button(btns, text="Cancel", command=dlg.destroy).pack(side="right")
        ttk.Button(btns, text="Save", style="Accent.TButton", command=_save).pack(
            side="right", padx=(0, 6))
        dlg.grab_set()
        self.root.wait_window(dlg)

    # ------------------------------------------------------------------
    # Theme editor — make or change a personal theme (themes/<name>.json),
    # previewed live on the whole app while editing
    # ------------------------------------------------------------------

    _THEME_PREVIEW = "​Editing theme"   # never a real theme's name

    def _theme_editor(self) -> None:
        if getattr(self, "_theme_win", None) is not None and self._theme_win.winfo_exists():
            self._theme_win.lift()
            return
        prev = self._theme_name
        base = "Basic" if prev == "basic" else prev
        data = themes.theme_data(base)
        editing_own = not themes.is_builtin(base) and base != "Basic"
        original_name = base if editing_own else None
        data["name"] = base if editing_own else f"My {base}"

        win = tk.Toplevel(self.root)
        self._theme_win = win
        win.title("Theme Editor")
        win.transient(self.root)
        win.resizable(False, False)
        body = ttk.Frame(win, padding=14)
        body.pack(fill="both", expand=True)

        top = ttk.Frame(body)
        top.pack(fill="x")
        ttk.Label(top, text="Name:").pack(side="left")
        name_var = tk.StringVar(value=data["name"])
        ttk.Entry(top, textvariable=name_var, width=28).pack(side="left", padx=(6, 0))
        ttk.Label(body, style="Muted.TLabel", wraplength=440, justify="left",
                  text=f"Starting from {base}. Changes show on the whole app as you "
                       "make them; Save keeps them as your own theme.").pack(
            anchor="w", pady=(6, 8))

        swatches: dict = {}     # color key -> its swatch buttons (quick and full)
        pending = {"job": None}

        def _preview() -> None:
            pending["job"] = None
            if not win.winfo_exists():
                return
            themes.preview_palette(self._THEME_PREVIEW, data)
            self._theme_name = self._THEME_PREVIEW
            self._apply_theme(self._THEME_PREVIEW)

        def _changed() -> None:
            for key, btns in swatches.items():
                for btn in btns:
                    btn.config(bg=data[key], activebackground=data[key])
            if pending["job"]:
                self.root.after_cancel(pending["job"])
            pending["job"] = self.root.after(120, _preview)

        def _pick(key: str, label: str) -> None:
            picked = colorchooser.askcolor(color=data[key], title=label, parent=win)[1]
            if picked:
                data[key] = picked
                _changed()

        def _swatch(parent, key: str, label: str) -> tk.Button:
            btn = tk.Button(parent, width=4, relief="groove", bg=data[key],
                            activebackground=data[key], command=lambda: _pick(key, label))
            swatches.setdefault(key, []).append(btn)
            return btn

        quick = ttk.LabelFrame(body, text="Quick colors", padding=8)
        quick.pack(fill="x")
        for key, label in (("bg", "Background"), ("fg", "Text"), ("accent", "Accent")):
            ttk.Label(quick, text=label + ":").pack(side="left")
            _swatch(quick, key, label).pack(side="left", padx=(4, 12))

        def _derive() -> None:
            data.update(themes.derive_palette(data["bg"], data["fg"], data["accent"]))
            _changed()
        tooltip(ttk.Button(quick, text="Make the rest from these", command=_derive,
                           style="Small.TButton"),
                "Pick the other colors to match these three\n"
                "(panels, borders, hover, hints, the preview area…)").pack(side="right")

        allc = ttk.LabelFrame(body, text="All colors", padding=8)
        allc.pack(fill="x", pady=(8, 0))
        for i, (key, label) in enumerate(themes.COLOR_ROLES):
            r, c = divmod(i, 2)
            ttk.Label(allc, text=label).grid(row=r, column=c * 2, sticky="w", padx=(0, 6),
                                             pady=2)
            _swatch(allc, key, label).grid(row=r, column=c * 2 + 1, sticky="w",
                                           padx=(0, 18), pady=2)

        picf = ttk.LabelFrame(body, text="Background picture", padding=8)
        picf.pack(fill="x", pady=(8, 0))
        bg_label = ttk.Label(picf, style="Muted.TLabel", width=30)

        def _show_bg() -> None:
            ref = data.get("background")
            bg_label.config(text=os.path.basename(ref) if ref else "(none)")

        def _choose_bg() -> None:
            path = filedialog.askopenfilename(
                parent=win, title="Background picture",
                filetypes=[("Images", "*.png *.jpg *.jpeg *.gif *.webp"), ("All files", "*.*")])
            if path:
                data["background"] = path
                data.setdefault("background_mode", "tile")
                mode_var.set(data["background_mode"])
                _show_bg()
                _changed()

        def _clear_bg() -> None:
            data.pop("background", None)
            _show_bg()
            _changed()
        ttk.Button(picf, text="Choose…", style="Small.TButton", command=_choose_bg).grid(
            row=0, column=0, sticky="w")
        ttk.Button(picf, text="None", style="Small.TButton", command=_clear_bg).grid(
            row=0, column=1, sticky="w", padx=(4, 8))
        bg_label.grid(row=0, column=2, sticky="w")
        mode_var = tk.StringVar(value=data.get("background_mode", "fit"))
        modes = ttk.Frame(picf)
        modes.grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))
        for text, value in (("Fill", "fit"), ("Repeat", "tile")):
            ttk.Radiobutton(modes, text=text, value=value, variable=mode_var).pack(
                side="left", padx=(0, 8))
        ttk.Label(modes, text="Fade:").pack(side="left", padx=(8, 4))
        dim_var = tk.DoubleVar(value=float(data.get("background_dim", 0.0)))
        ttk.Scale(modes, from_=0.0, to=0.85, variable=dim_var, length=140).pack(side="left")

        size_row = ttk.Frame(picf)
        size_row.grid(row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Label(size_row, text="Size:").pack(side="left", padx=(0, 4))
        scale_var = tk.DoubleVar(value=float(data.get("background_scale", 1.0)))
        tooltip(ttk.Scale(size_row, from_=0.2, to=2.0, variable=scale_var, length=140),
                "How big the picture is drawn (mostly for Repeat).").pack(side="left")
        animate_var = tk.BooleanVar(value=bool(data.get("background_animate", True)))
        ttk.Checkbutton(size_row, text="Animate GIFs", variable=animate_var).pack(
            side="left", padx=(12, 0))

        def _on_bg_opts(*_a) -> None:
            data["background_mode"] = mode_var.get()
            data["background_dim"] = round(self._safe_float(dim_var), 2)
            data["background_scale"] = round(self._safe_float(scale_var) or 1.0, 2)
            data["background_animate"] = bool(animate_var.get())
            if data.get("background"):
                _changed()
        mode_var.trace_add("write", _on_bg_opts)
        dim_var.trace_add("write", _on_bg_opts)
        scale_var.trace_add("write", _on_bg_opts)
        animate_var.trace_add("write", _on_bg_opts)
        _show_bg()

        fontf = ttk.Frame(body)
        fontf.pack(fill="x", pady=(8, 0))
        ttk.Label(fontf, text="App font:").pack(side="left")
        default_font = "(app default)"
        font_var = tk.StringVar(value=data.get("font") or default_font)
        font_box = ttk.Combobox(fontf, textvariable=font_var, width=28, state="readonly",
                                values=[default_font] + sorted(set(tkfont.families(self.root)),
                                                               key=str.lower))
        font_box.pack(side="left", padx=(6, 0))

        def _on_font(_e=None) -> None:
            f = font_var.get()
            if f == default_font:
                data.pop("font", None)
            else:
                data["font"] = f
            _changed()
        font_box.bind("<<ComboboxSelected>>", _on_font)

        def _finish(apply_name: Optional[str]) -> None:
            if pending["job"]:
                self.root.after_cancel(pending["job"])
            themes.get_palettes(force_reload=True)
            self._theme_win = None
            win.destroy()
            name = apply_name or prev
            self._theme_name = name
            self._theme_var.set(name)
            themes.save_theme(name)
            self._apply_theme(name)

        def _save() -> None:
            name = name_var.get().strip()
            if not name:
                messagebox.showinfo("Theme Editor", "Give your theme a name.", parent=win)
                return
            if themes.is_builtin(name) or name.lower() == "basic":
                messagebox.showinfo("Theme Editor",
                                    f"\"{name}\" is a built-in theme. Pick another name, so "
                                    "updates to the app can't overwrite yours.", parent=win)
                return
            exists = name in themes.get_palettes(force_reload=False) and name != original_name
            if exists and not messagebox.askyesno(
                    "Theme Editor", f"Replace your theme \"{name}\"?", parent=win):
                return
            try:
                saved = themes.save_custom_theme(dict(data, name=name))
            except (OSError, ValueError) as e:
                messagebox.showerror("Theme Editor", f"Couldn't save the theme: {e}",
                                     parent=win)
                return
            log.info("THEME_SAVED  name=%s", saved)
            _finish(saved)

        def _delete() -> None:
            if not messagebox.askyesno("Theme Editor",
                                       f"Delete your theme \"{original_name}\"?", parent=win):
                return
            try:
                themes.delete_custom_theme(original_name)
            except (OSError, ValueError) as e:
                messagebox.showerror("Theme Editor", f"Couldn't delete it: {e}", parent=win)
                return
            _finish(themes.DEFAULT_THEME)

        btns = ttk.Frame(body)
        btns.pack(fill="x", pady=(14, 0))
        if original_name:
            ttk.Button(btns, text="Delete theme", command=_delete).pack(side="left")
        ttk.Button(btns, text="Cancel", command=lambda: _finish(None)).pack(side="right")
        ttk.Button(btns, text="Save", style="Accent.TButton", command=_save).pack(
            side="right", padx=(0, 6))
        win.protocol("WM_DELETE_WINDOW", lambda: _finish(None))

    # ------------------------------------------------------------------
    # Aardvark Cafe prompt
    # ------------------------------------------------------------------

    def _prompt_aardvark(self) -> None:
        answer = messagebox.askyesno(
            "Font Recommended",
            "The 'Aardvark Cafe' font is recommended for the X-Change header "
            "but is not installed.\n\nWould you like to open its download page on DaFont?",
        )
        if answer:
            webbrowser.open(_AARDVARK_DAFONT)

    # ------------------------------------------------------------------
    # Color pickers
    # ------------------------------------------------------------------

    def _panel_style_spec(self) -> str:
        """The caption panel's pattern for build_composite: "style:#color2",
        or "" for a plain color."""
        style = _PANEL_STYLES.get(self._panel_style_var.get(), "")
        return f"{style}:{self._panel_color2}" if style else ""

    def _pick_bg2(self) -> None:
        r = colorchooser.askcolor(color=self._panel_color2, title="Pattern Color")
        if r[1]:
            self._panel_color2 = r[1]
            self._bg2_btn.config(bg=r[1])
            self._safe_refresh()

    def _pick_bg(self) -> None:
        r = colorchooser.askcolor(color=self._page_bg_color, title="Page Background Color")
        if r[1]:
            self._page_bg_color = r[1]; self._bg_btn.config(bg=r[1]); self._safe_refresh()

    def _pick_fc(self) -> None:
        r = colorchooser.askcolor(color=self._fc_color, title="Caption Text Color")
        if r[1]:
            self._fc_color = r[1]; self._fc_btn.config(bg=r[1]); self._safe_refresh()

    def _pick_stroke(self) -> None:
        r = colorchooser.askcolor(color=self._stroke_color, title="Stroke Color")
        if r[1]:
            self._stroke_color = r[1]; self._stroke_btn.config(bg=r[1]); self._safe_refresh()

    # ------------------------------------------------------------------
    # Eyedropper — sample a color directly from the preview image
    # ------------------------------------------------------------------

    def _start_color_pick(self, target: str) -> None:
        """Enter eyedropper mode: the next click on the preview samples a
        pixel color and applies it to `target` ('bg', 'fc', or 'stroke')."""
        if not self._cache:
            self._toast("Nothing to Sample", "Open an image, GIF, or video first.")
            return
        self._color_pick_target = target
        self._canvas.config(cursor="crosshair")
        self._canvas.bind("<Button-1>", self._on_color_pick_click)
        self.root.bind("<Escape>", self._cancel_color_pick)

    def _cancel_color_pick(self, event=None) -> None:
        self._color_pick_target = None
        self._canvas.config(cursor="")
        self._canvas.unbind("<Button-1>")
        self.root.unbind("<Escape>")

    def _on_color_pick_click(self, event) -> None:
        target = self._color_pick_target
        img = self._preview_pil_img
        self._cancel_color_pick()
        if target is None or img is None:
            return
        cw = max(self._canvas.winfo_width(), 10)
        ch = max(self._canvas.winfo_height(), 10)
        left = (cw - img.width) // 2
        top = (ch - img.height) // 2
        px, py = event.x - left, event.y - top
        if not (0 <= px < img.width and 0 <= py < img.height):
            return  # clicked outside the image itself (canvas letterboxing)
        r, g, b = img.convert("RGB").getpixel((px, py))
        hex_color = f"#{r:02x}{g:02x}{b:02x}"
        if target == "bg":
            self._page_bg_color = hex_color
            self._bg_btn.config(bg=hex_color)
        elif target == "fc":
            self._fc_color = hex_color
            self._fc_btn.config(bg=hex_color)
        elif target == "stroke":
            self._stroke_color = hex_color
            self._stroke_btn.config(bg=hex_color)
        else:
            return
        self._safe_refresh()

    # ------------------------------------------------------------------
    # Editor view — a focused writing space for the caption story; the
    # Caption Builder (image, formats, export) is the other view. Both edit
    # the same caption: the editor's text is copied into the builder's
    # caption box as you type (see _sync_editor_to_caption).
    # ------------------------------------------------------------------

    def _text_target(self) -> tk.Text:
        """The caption text box that's currently showing."""
        if getattr(self, "_view_var", None) is not None and self._view_var.get() == "editor" \
                and getattr(self, "_editor_box", None) is not None:
            return self._editor_box
        return self._text_box

    def _build_editor_view(self) -> None:
        # A canvas holding two cards — the writing area and the sidebar — so
        # an app background image can show around them (see _layout_editor).
        ed = tk.Canvas(self.root, highlightthickness=0, bd=0, bg=self.root.cget("bg"))
        self._editor_view = ed
        card = ttk.Frame(ed, padding=(0, 0, 0, 4))
        card.columnconfigure(0, weight=1)
        card.rowconfigure(0, weight=1)
        self._editor_card = card
        self._editor_card_win = ed.create_window(0, 0, window=card, anchor="nw")

        # Writing area
        text_frame = ttk.Frame(card)
        text_frame.grid(row=0, column=0, sticky="nsew")
        text_frame.columnconfigure(0, weight=1)
        text_frame.rowconfigure(0, weight=1)
        self._editor_box = tk.Text(
            text_frame, wrap="word", undo=True, autoseparators=True, maxundo=-1,
            font=("Georgia", 13), padx=28, pady=20, relief="flat", bd=0,
            spacing1=2, spacing2=3, spacing3=10, insertwidth=2, highlightthickness=1)
        self._editor_box.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(text_frame, orient="vertical", command=self._editor_box.yview)
        scroll.grid(row=0, column=1, sticky="ns")

        def _yscroll(first, last) -> None:
            # Only shown when the story is longer than the box.
            scroll.set(first, last)
            if float(first) <= 0.0 and float(last) >= 1.0:
                scroll.grid_remove()
            else:
                scroll.grid()
        self._editor_box.configure(yscrollcommand=_yscroll)
        self._editor_box.bind("<KeyRelease>", lambda _e: self._schedule_editor_sync())
        self._editor_box.bind("<<Paste>>", lambda _e: self.root.after(10, self._schedule_editor_sync),
                              add="+")
        self._setup_spellcheck(self._editor_box)
        self._editor_stats = ttk.Label(card, text="", foreground="#888", padding=(6, 0),
                                       font=themes.data_font(self.root))
        self._editor_stats.grid(row=1, column=0, sticky="w", pady=(6, 0))

        # Sidebar
        side = ttk.Frame(ed, width=_EDITOR_SIDEBAR_W, padding=(8, 0, 8, 8))
        side.grid_propagate(False)
        side.columnconfigure(0, weight=1)
        self._editor_side = side
        self._editor_side_win = ed.create_window(0, 0, window=side, anchor="nw")
        self._editor_wall_item = ed.create_image(0, 0, anchor="nw", tags=("wall",))
        ed.tag_lower("wall")
        ed.bind("<Configure>", lambda _e: self._layout_editor())

        self._iconize(ttk.Label(side, text="✨ AI writing", style="Heading.TLabel"),
                      "sparkle", "AI writing").grid(row=0, column=0, sticky="w", pady=(0, 6))
        ai = ttk.Frame(side, style="Card.TFrame", padding=10)
        ai.grid(row=1, column=0, sticky="ew")
        ai.columnconfigure(0, weight=1)
        tooltip(self._iconize(ttk.Button(ai, text="✍  Write a story from a prompt…",
                                         style="Accent.TButton", command=self._open_ai_writer),
                              "writer", "Write a story from a prompt…", accent=True),
                "Describe the story and your local AI model writes it here"
                ).grid(row=0, column=0, sticky="ew", pady=(0, 4))
        tooltip(self._iconize(ttk.Button(ai, text="🖼  Caption this picture",
                                         command=self._caption_this_picture),
                              "match", "Caption this picture"),
                "One step: the picture model looks at your picture and the AI writes\n"
                "a story to fit it (needs a picture model — see Settings → AI writer)"
                ).grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self._editor_ai_buttons = []
        icons = {"smooth": "✨", "shorten": "✂", "expand": "➕", "grammar": "✔", "spicy": "🔥",
                 "match": "🖼"}
        tips = {"smooth": "Improve flow and word choice, same length",
                "shorten": "Cut it down to what fits beside the image at a readable size",
                "expand": "Add sensory, physical and emotional detail",
                "grammar": "Fix spelling, grammar and punctuation only",
                "spicy": "Turn up the heat: more desire, tension and sensual detail,\n"
                         "steamier language — same story, same ending",
                "match": "Make the ending's description match the picture — clothes and\n"
                         "their colors, hair, eyes, body, makeup (needs a picture model)",
                "custom": "Tell the AI how to change it, e.g. \"more teasing\""}
        actions = [(key, f"{icons.get(key, '')}  {label}")
                   for key, (label, _i) in ai_writer.EDIT_ACTIONS.items()]
        actions.append(("custom", "💬  Custom instruction…"))
        for i, (key, label) in enumerate(actions, start=2):
            btn = tooltip(self._iconize(
                ttk.Button(ai, text=label, command=lambda k=key: self._run_ai_edit(k)),
                key, label.split(None, 1)[1]), tips.get(key, ""))
            btn.grid(row=i, column=0, sticky="ew", pady=2)
            self._editor_ai_buttons.append(btn)
        self._editor_stop_btn = self._iconize(
            ttk.Button(ai, text="■  Stop", state="disabled",
                       command=lambda: self._ai_edit_cancel and self._ai_edit_cancel.set()),
            "stop", "Stop")
        self._editor_stop_btn.grid(row=len(actions) + 2, column=0, sticky="ew", pady=(8, 0))
        ttk.Label(ai, text="Tip: select text first to change only that part. Ctrl+Z undoes "
                           "any AI change.", style="CardMuted.TLabel", wraplength=290).grid(
            row=len(actions) + 3, column=0, sticky="w", pady=(8, 0))
        ttk.Checkbutton(ai, text="Check spelling & grammar", variable=self._spell_var,
                        style="Card.TCheckbutton", command=self._run_spellcheck).grid(
            row=len(actions) + 4, column=0, sticky="w", pady=(6, 0))

        self._iconize(ttk.Label(side, text="🖼 On the image", style="Heading.TLabel"),
                      "match", "On the image").grid(row=2, column=0, sticky="w", pady=(14, 6))
        pv = ttk.Frame(side, style="Card.TFrame", padding=10)
        pv.grid(row=3, column=0, sticky="ew")
        pv.columnconfigure(0, weight=1)
        self._editor_preview = tk.Label(pv, text="No image yet — open one or find one online",
                                        foreground="#888", bg=self.root.cget("bg"), pady=14)
        self._editor_preview.grid(row=0, column=0, sticky="ew")
        row = ttk.Frame(pv, style="Card.TFrame")
        row.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        row.columnconfigure((0, 1), weight=1)
        self._iconize(ttk.Button(row, text="📂 Open…", command=self._open),
                      "open", "Open…").grid(row=0, column=0, sticky="ew")
        self._iconize(ttk.Button(row, text="🔎 Find online…", command=self._web_lookup),
                      "find", "Find online…").grid(row=0, column=1, sticky="ew", padx=(6, 0))
        ttk.Button(pv, text="Continue in Caption Builder  →", style="Accent.TButton",
                   command=lambda: (self._view_var.set("builder"), self._apply_view())).grid(
            row=2, column=0, sticky="ew", pady=(8, 0))
        # Smallest caption text (px in the exported file) that still counts
        # as readable — drives "fits beside the image" and Shorten to fit.
        size_row = ttk.Frame(pv, style="Card.TFrame")
        size_row.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        ttk.Label(size_row, text="Readable text size:", style="Card.TLabel").pack(side="left")
        self._min_text_var = tk.IntVar(
            value=int(recent_store.get_setting("min_text_px", _READABLE_MIN_PX)))
        tooltip(ttk.Spinbox(size_row, from_=10, to=80, width=4, textvariable=self._min_text_var),
                "Smallest caption text, in pixels of the exported image, you consider readable. "
                "The word-count check and Shorten to fit use it.").pack(side="left", padx=6)
        ttk.Label(size_row, text="px", style="CardMuted.TLabel").pack(side="left")
        self._min_text_var.trace_add("write", lambda *_: self._on_min_text_change())
        story_row = ttk.Frame(pv, style="Card.TFrame")
        story_row.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        tooltip(ttk.Checkbutton(story_row, text="📖 Long story", variable=self._story_mode_var,
                                style="Card.TCheckbutton"),
                "Keep the whole story: it goes in the DeviantArt description, and the\n"
                "image shows the opening that fits (or your own short version)").pack(side="left")
        ttk.Button(story_row, text="Text on image…", command=self._story_image_dialog).pack(
            side="left", padx=(8, 0))
        self._editor_placeholder = Placeholder(
            self._editor_box,
            "Start writing your caption story here…\n\n"
            "Or let the AI write one: ✍ Write a story from a prompt (right).\n"
            "Paste a story in, then use ✂ Shorten to fit to make it fit beside the image.")
        self._editor_preview_photo = None
        self._editor_sync_job = None
        self._editor_preview.configure(bg=self._card_bg())

    def _build_builder_view(self) -> None:
        """Host the Caption Builder's two panels (preview, settings) as
        windows on a canvas, like the Editor's cards, so an app background
        can show around and between them instead of only inside the
        preview. They're children of root, which a canvas window allows
        for any descendant of the canvas's parent."""
        bv = tk.Canvas(self.root, highlightthickness=0, bd=0, bg=self.root.cget("bg"))
        self._builder_view = bv
        self._right_frame.pack_forget()
        self._preview_frame.pack_forget()
        self._builder_wall_item = bv.create_image(0, 0, anchor="nw", tags=("wall",))
        self._builder_preview_win = bv.create_window(0, 0, window=self._preview_frame, anchor="nw")
        self._builder_right_win = bv.create_window(0, 0, window=self._right_frame, anchor="nw")
        # Created before the canvas, so raise them above it in stacking order.
        self._preview_frame.lift(bv)
        self._right_frame.lift(bv)
        bv.bind("<Configure>", lambda _e: self._layout_builder())

    def _layout_builder(self) -> None:
        bv = self._builder_view
        w, h = bv.winfo_width(), bv.winfo_height()
        if w <= 1 or h <= 1:
            return
        on = self._wall_active()
        margin, gap = (22, 22) if on else (4, 6)
        right_w = 350
        bv.coords(self._builder_preview_win, margin, 0 if not on else margin)
        bv.itemconfigure(self._builder_preview_win,
                         width=max(200, w - right_w - 2 * margin - gap),
                         height=max(100, h - (2 * margin if on else margin)))
        bv.coords(self._builder_right_win, w - margin - right_w, 0 if not on else margin)
        bv.itemconfigure(self._builder_right_win, width=right_w,
                         height=max(100, h - (2 * margin if on else margin)))
        self._update_wall_items()

    def _layout_editor(self) -> None:
        """Place the writing card and sidebar card; with a background
        image they float on it with margins, otherwise they fill the view."""
        ed = self._editor_view
        w, h = ed.winfo_width(), ed.winfo_height()
        if w <= 1 or h <= 1:
            return
        on = self._wall_active()
        side_w = getattr(self, "_editor_side_w", _EDITOR_SIDEBAR_W)
        side = getattr(self, "_editor_side_current", None) or self._editor_side
        if on:
            # Leave plenty of the background showing: wide margins, the
            # writing card capped at a comfortable reading width and centered
            # in its space, and the sidebar only as tall as its contents.
            margin, gap = 36, 28
            room = w - side_w - 2 * margin - gap
            card_w = max(320, min(room, _EDITOR_MAX_TEXT_W))
            card_x = margin + max(0, (room - card_w) // 2)
            card_h = max(160, h - 2 * margin)
            # The sidebar doesn't propagate its size, so measure its grid
            # contents (+ bottom padding) for its natural height.
            content_h = (self._editor_side.grid_bbox()[3] + 16 if side is self._editor_side
                         else h)              # the writer: full height (it grows)
            side_h = min(max(100, h - 2 * margin), max(100, content_h))
        else:
            margin, gap = 10, 12
            card_w = max(200, w - side_w - 2 * margin - gap)
            card_x, card_h, side_h = margin, max(100, h - 2 * margin), max(100, h - margin)
        ed.coords(self._editor_card_win, card_x, margin)
        ed.itemconfigure(self._editor_card_win, width=card_w, height=card_h)
        ed.coords(self._editor_side_win, w - margin - side_w if on else card_x + card_w + gap,
                  margin)
        ed.itemconfigure(self._editor_side_win, width=side_w, height=side_h)
        self._update_wall_items()

    # ------------------------------------------------------------------
    # App background image / GIF (wallpaper.py)
    # ------------------------------------------------------------------

    _WALL_DEFAULTS = {"source": "theme", "path": "", "mode": "fit", "dim": 0.35,
                      "animate": True, "scale": 1.0, "gap": 0, "stagger": False}

    def _wall_settings(self) -> Optional[dict]:
        """The background shown right now: the theme's own, or None. (A
        background belongs to its theme — change it in the Theme Editor.)"""
        theme_bg = themes.theme_background(self._theme_name)
        return {**self._WALL_DEFAULTS, **theme_bg} if theme_bg else None

    def _migrate_custom_backgrounds(self) -> None:
        """Older versions let each theme have its own picked background
        (Settings → Background). Backgrounds now belong to themes, so an
        active one becomes the user's own theme — "<Theme> (my background)"
        — and is switched to if it was showing."""
        per_theme = recent_store.get_setting("backgrounds", None)
        if per_theme is None:
            return
        for theme, saved in (per_theme or {}).items():
            path = (saved or {}).get("path") or ""
            if (saved or {}).get("source") != "custom" or not os.path.isfile(path):
                continue
            try:
                data = themes.theme_data(theme)
                data.update(name=f"{theme} (my background)", background=path,
                            background_mode=saved.get("mode", "fit"),
                            background_dim=float(saved.get("dim", 0.0)),
                            background_animate=bool(saved.get("animate", True)),
                            background_scale=float(saved.get("scale", 1.0)))
                name = themes.save_custom_theme(data)
                log.info("BACKGROUND_MIGRATED  %s -> theme %s", theme, name)
                if theme == self._theme_name:
                    themes.save_theme(name)
            except (OSError, ValueError, KeyError) as e:
                log.info("BACKGROUND_MIGRATE_FAILED  %s: %s", theme, e)
        recent_store.set_setting("backgrounds", None)

    def _load_wallpaper(self) -> None:
        self._wall_cfg = self._wall_settings() or dict(self._WALL_DEFAULTS, mode="off")
        self._wall = (wallpaper.load(self._wall_cfg["path"], float(self._wall_cfg["scale"] or 1.0))
                      if self._wall_cfg["mode"] != "off" else None)
        self._wall_idx = 0
        self._wall_cache = {}
        if getattr(self, "_wall_job", None):
            self.root.after_cancel(self._wall_job)
        self._wall_job = None
        self._editor_view.configure(bg=self.root.cget("bg"))
        self._layout_editor()
        if getattr(self, "_builder_view", None) is not None:
            self._builder_view.configure(bg=self.root.cget("bg"))
            self._layout_builder()
        if getattr(self, "_ai_view", None) is not None:
            self._ai_view.configure(bg=self.root.cget("bg"))
            self._layout_ai()
        if getattr(self, "_find_view", None) is not None:
            self._find_view.configure(bg=self.root.cget("bg"))
            self._layout_find()
        if getattr(self, "_settings_view", None) is not None:
            self._settings_view.configure(bg=self.root.cget("bg"))
            self._layout_settings()
        if getattr(self, "_home_view", None) is not None:
            self._home_view.configure(bg=self.root.cget("bg"))
            if self._view_var.get() == "home":
                self._fill_home()
        self._redraw_preview_bg()
        if self._wall is not None and self._wall.animated and self._wall_cfg["animate"]:
            self._wall_job = self.root.after(self._wall.durations[0], self._wall_tick)

    def _wall_active(self) -> bool:
        return getattr(self, "_wall", None) is not None

    def _wall_dim_color(self) -> tuple:
        r, g, b = self.root.winfo_rgb(self.root.cget("bg"))
        return r // 257, g // 257, b // 257

    def _wall_photo(self, size: tuple) -> Optional[ImageTk.PhotoImage]:
        """The current background frame rendered for an area of `size`
        (cached per size and frame — sizes change only on resize)."""
        if not self._wall_active() or size[0] <= 1 or size[1] <= 1:
            return None
        cfg = self._wall_cfg
        key = (size, self._wall_idx, cfg["mode"], cfg["dim"], cfg["gap"], cfg["stagger"],
               self.root.cget("bg"))
        photo = self._wall_cache.get(key)
        if photo is None:
            if len(self._wall_cache) > 2 * wallpaper.MAX_FRAMES + 4:
                self._wall_cache.clear()
            img = self._wall.render(self._wall_idx, size, cfg["mode"], float(cfg["dim"]),
                                    self._wall_dim_color(), gap=int(cfg["gap"]),
                                    stagger=bool(cfg["stagger"]))
            photo = ImageTk.PhotoImage(img)
            self._wall_cache[key] = photo
        return photo

    def _update_wall_items(self) -> None:
        """Point the Editor's / Caption Builder's background items at the
        current frame. The preview window itself stays plain (its theme
        backdrop color) so the image being captioned isn't competing with
        a pattern — the background shows around the panels instead."""
        ed = self._editor_view
        av = getattr(self, "_ai_view", None)
        if self._view_var.get() == "editor":
            photo = self._wall_photo((ed.winfo_width(), ed.winfo_height()))
            ed.itemconfigure(self._editor_wall_item, image=photo or "")
        elif self._view_var.get() == "home" and getattr(self, "_home_view", None):
            hv = self._home_view
            hv.itemconfigure(self._home_wall_item, image=self._wall_photo(
                (hv.winfo_width(), hv.winfo_height())) or "")
        elif self._view_var.get() == "settings" and getattr(self, "_settings_view", None):
            sv = self._settings_view
            sv.itemconfigure(self._settings_wall_item, image=self._wall_photo(
                (sv.winfo_width(), sv.winfo_height())) or "")
        elif self._view_var.get() == "find" and getattr(self, "_find_view", None):
            fv = self._find_view
            fv.itemconfigure(self._find_wall_item, image=self._wall_photo(
                (fv.winfo_width(), fv.winfo_height())) or "")
        elif self._view_var.get() == "ai" and av is not None:
            av.itemconfigure(self._ai_wall_item, image=self._wall_photo(
                (av.winfo_width(), av.winfo_height())) or "")
        else:
            bv = getattr(self, "_builder_view", None)
            if bv is not None:
                bv.itemconfigure(self._builder_wall_item, image=self._wall_photo(
                    (bv.winfo_width(), bv.winfo_height())) or "")
            self._canvas.delete("wall")

    def _redraw_preview_bg(self) -> None:
        if self._cache:
            self._redraw()
        else:
            self._canvas.delete("wall")
            self._update_wall_items()

    def _wall_tick(self) -> None:
        self._wall_job = None
        if not self._wall_active() or not self._wall.animated:
            return
        # Redrawing a full-window background costs ~a quarter of a CPU core;
        # don't spend it while the window is minimized or another app is in
        # front — just check back twice a second.
        try:
            hidden = self.root.state() == "iconic" or self.root.focus_displayof() is None
        except (tk.TclError, KeyError):
            hidden = False
        if hidden:
            self._wall_job = self.root.after(500, self._wall_tick)
            return
        self._wall_idx = (self._wall_idx + 1) % len(self._wall.frames)
        self._update_wall_items()
        # Background animation is capped at ~16fps to keep CPU use low.
        delay = max(60, self._wall.durations[self._wall_idx])
        self._wall_job = self.root.after(delay, self._wall_tick)

    def _apply_view(self) -> None:
        view = self._view_var.get()
        if self._overlay_mode():
            # Text Boxes format: all text is placed on the picture, so the
            # Editor (which writes the caption panel's story) isn't offered.
            # The saved choice is left alone for the other formats.
            if view == "editor":
                self._view_var.set("builder")
                view = "builder"
        elif view not in ("settings", "home"):   # the app reopens in a work view
            recent_store.set_setting("view", view)
        leaving = getattr(self, "_shown_view", None)
        if leaving == view:
            return
        if leaving == "editor" and getattr(self, "_editor_sync_job", None):
            # Typing still waiting for its sync (it waits for a pause): copy
            # it into the caption now. (Only then — text put in the caption
            # another way mustn't be overwritten by the Editor's old copy.)
            self.root.after_cancel(self._editor_sync_job)
            self._editor_sync_job = None
            text = self._editor_box.get("1.0", "end-1c")
            if text != self._text_box.get("1.0", "end-1c"):
                self._text_box.delete("1.0", "end")
                self._text_box.insert("1.0", text)
                self._on_text_keyrelease()
        elif leaving == "ai" and self._ai_on_hide:
            self._ai_on_hide()
        self._shown_view = view
        if leaving is not None:
            self._fade_in_view()
        self._update_single_frame_visibility()
        for name, frame in (("editor", self._editor_view), ("builder", self._builder_view),
                            ("ai", self._ai_view), ("find", self._find_view),
                            ("settings", self._settings_view), ("home", self._home_view)):
            if name != view:
                frame.pack_forget()
        if view == "editor":
            self._sync_caption_to_editor()
            self._editor_view.pack(side="top", fill="both", expand=True)
            self._editor_box.focus_set()
            self._update_editor_preview()
            self.root.after_idle(self._layout_editor)
        elif view == "settings":
            self._settings_view.pack(side="top", fill="both", expand=True)
            self.root.after_idle(self._layout_settings)
        elif view == "home":
            self._home_view.pack(side="top", fill="both", expand=True)
            self._fill_home()
            self.root.after_idle(self._layout_home)
        elif view == "find":
            self._find_view.pack(side="top", fill="both", expand=True)
            self.root.after_idle(self._layout_find)
            self._wl_on_show()
        elif view == "ai":
            self._ai_view.pack(side="top", fill="both", expand=True)
            self.root.after_idle(self._layout_ai)
            if self._ai_on_show:
                self._ai_on_show()
        else:
            self._builder_view.pack(side="top", fill="both", expand=True)
            self.root.after_idle(self._layout_builder)
            self.root.after(50, self._redraw_preview_bg)  # once it's laid out
        self._schedule_spellcheck(50)

    def _sync_caption_to_editor(self) -> None:
        text = self._text_box.get("1.0", "end-1c")
        if text != self._editor_box.get("1.0", "end-1c"):
            self._editor_box.delete("1.0", "end")
            self._editor_box.insert("1.0", text)
            self._editor_box.edit_reset()
        self._update_editor_stats()

    def _sync_editor_to_caption(self) -> None:
        """Copy the editor's text into the builder's caption box (the one
        rendering reads), refreshing the preview if it changed."""
        if getattr(self, "_editor_sync_job", None):
            self.root.after_cancel(self._editor_sync_job)
            self._editor_sync_job = None
        if self._text_target() is not self._editor_box:
            return
        if self._flush_editor():
            self._on_text_keyrelease()
        self._update_editor_stats()

    def _flush_editor(self) -> bool:
        """Copy the editor's text into the caption box right now (no
        refresh). True if it changed. Called before anything reads the
        caption, so a save made a split second after typing is current."""
        if getattr(self, "_editor_box", None) is None or self._text_target() is not self._editor_box:
            return False
        text = self._editor_box.get("1.0", "end-1c")
        if text == self._text_box.get("1.0", "end-1c"):
            return False
        self._text_box.delete("1.0", "end")
        self._text_box.insert("1.0", text)
        return True

    def _schedule_editor_sync(self, delay_ms: int = 350) -> None:
        if self._editor_sync_job:
            self.root.after_cancel(self._editor_sync_job)
        self._editor_sync_job = self.root.after(delay_ms, self._sync_editor_to_caption)

    def _min_text_px(self) -> int:
        try:
            return max(10, min(80, int(self._min_text_var.get())))
        except (tk.TclError, ValueError, AttributeError):
            return _READABLE_MIN_PX

    def _on_min_text_change(self) -> None:
        try:
            value = int(self._min_text_var.get())
        except (tk.TclError, ValueError):
            return  # mid-typing
        recent_store.set_setting("min_text_px", max(10, min(80, value)))
        self._update_editor_stats()
        if self._story_mode_var.get():
            self._safe_refresh()   # the opening shown on the image depends on it

    def _update_editor_stats(self) -> None:
        for ph in (getattr(self, "_editor_placeholder", None),
                   getattr(self, "_caption_placeholder", None)):
            if ph is not None:
                ph.update()
        text = self._editor_box.get("1.0", "end-1c")
        words = len(text.split())
        parts = [f"{words} words", f"{len(text)} characters",
                 f"~{max(1, round(words / 230))} min read" if words else "empty"]
        raw = self._gather_raw_params() if self._frames else None
        fmt_data = self._formats.get(self._format_var.get(), {})
        if fmt_data.get("chat_mode"):
            parts.append("Text Message format uses chat bubbles — edit them in Caption Builder")
            color = "#888"
        elif fmt_data.get("layout") == "overlay":
            parts.append("Text Boxes format: place text on the picture in Caption Builder — "
                         "this text goes in the DA description")
            color = "#888"
        elif raw is not None and words and self._story_mode_var.get():
            shown = len(_image_text(dict(raw, text=text)).split())
            if self._story_image_text.strip():
                parts.append(f"📖 Long story: your own {shown}-word version is on the image; "
                             "the full story goes in the DA description")
            else:
                parts.append(f"📖 Long story: the image shows the opening (~{shown} words); "
                             "the full story goes in the DA description")
            color = "#2e8b57"
        elif raw is not None and words:
            fit = _words_that_fit(text, raw, self._min_text_px())
            if fit >= words:
                parts.append("✓ fits beside the image at a readable size")
                color = "#2e8b57"
            else:
                parts.append(f"⚠ about {fit} words fit beside the image at a readable size "
                             "— try Shorten to fit, or 📖 Long story")
                color = "#b8860b"
        else:
            color = "#888"
        self._editor_stats.config(text="   ·   ".join(parts), foreground=color)

    def _update_editor_preview(self) -> None:
        """Small still of the caption on the image, in the editor sidebar."""
        if getattr(self, "_view_var", None) is None or self._view_var.get() != "editor":
            return
        if not self._cache:
            self._editor_preview.config(image="", text="No image yet")
            self._editor_preview_photo = None
            return
        img = self._cache[0].convert("RGB")
        img.thumbnail((310, 260), Image.LANCZOS)
        self._editor_preview_photo = ImageTk.PhotoImage(img)
        self._editor_preview.config(image=self._editor_preview_photo, text="")

    def _update_editor_ai_buttons(self) -> None:
        running = self._ai_edit_cancel is not None
        for btn in getattr(self, "_editor_ai_buttons", []):
            btn.config(state="disabled" if running else "normal")
        if hasattr(self, "_editor_stop_btn"):
            self._editor_stop_btn.config(state="normal" if running else "disabled")

    _OPENABLE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".mp4")

    def _setup_drop_target(self) -> None:
        """Accept files (and image links dragged from a browser) dropped
        anywhere on the main window. Needs the root to be a TkinterDnD.Tk
        (see main()); silently does nothing otherwise."""
        if not hasattr(self.root, "drop_target_register"):
            return
        try:
            self.root.drop_target_register(DND_FILES, DND_TEXT)
        except tk.TclError:
            return
        canvas_bg = self._canvas.cget("bg")

        def _enter(event):
            self._canvas.config(bg="#3a4a5a")
            return event.action

        def _leave(event):
            self._canvas.config(bg=canvas_bg)
            return event.action

        def _drop(event):
            self._canvas.config(bg=canvas_bg)
            self.root.after(0, lambda d=event.data, t=event.type: self._on_drop(d, t))
            return event.action

        self.root.dnd_bind("<<DropEnter>>", _enter)
        self.root.dnd_bind("<<DropLeave>>", _leave)
        self.root.dnd_bind("<<Drop>>", _drop)

    def _on_drop(self, data: str, kind: str) -> None:
        items = [i for i in self.root.tk.splitlist(data) if i.strip()]
        if not items:
            return
        files = [i for i in items if os.path.isfile(i)]
        if not files:
            url = items[0].strip()
            if url.lower().startswith(("http://", "https://")):
                self._open_dropped_url(url)
            return
        projects = [f for f in files if f.lower().endswith(".ccproj")]
        if projects:
            self._open_project(projects[0])
            return
        openable = [f for f in files if f.lower().endswith(self._OPENABLE_EXTS)]
        if not openable:
            self._toast("Open", "Drop an image, GIF, MP4 or .ccproj project.")
            return
        self._load_source(openable[0])

    def _open_dropped_url(self, url: str) -> None:
        """An image dragged from a web browser arrives as its URL —
        download it like a Find Online pick and open it."""
        self._status.config(text="Downloading dropped image…")

        def _work() -> None:
            try:
                path = web_lookup.download_to_tempfile(url)
                err = None
            except Exception as e:
                path, err = None, e
            self.root.after(0, lambda: _done(path, err))

        def _done(path: Optional[str], err) -> None:
            if err is not None or not path:
                self._status.config(text="")
                messagebox.showerror("Open", f"Couldn't download the dropped image:\n{err}")
                return
            self._load_source(path, is_temp_download=True, source_url=url)

        threading.Thread(target=_work, daemon=True).start()

    def _bind_shortcuts(self) -> None:
        """Ctrl+O opens a file and Ctrl+S saves the output, from anywhere in
        the window. Tk's Text widget has its own Ctrl+O (insert a newline),
        so the shortcut is also bound on the Text class and stops there —
        otherwise pressing it in the caption box would add a stray line
        break before opening the file dialog."""
        # With Shift held, Tk reports the capital letter: Ctrl+Shift+O/S open
        # and save a project.
        bindings = (("<Control-o>", self._open), ("<Control-O>", self._open_project),
                    ("<Control-s>", self._save), ("<Control-S>", self._save_project),
                    ("<Control-N>", self._series_next_part))
        for key, action in bindings:
            self.root.bind_all(key, lambda _e, a=action: a())
            self.root.bind_class("Text", key, lambda _e, a=action: (a(), "break")[1])
        self.root.bind_all("<Control-slash>", lambda _e: self._open_settings_page("keys"))
        self.root.bind_all("<Control-z>", lambda e: self._on_style_undo_key(e, True))
        self.root.bind_all("<Control-y>", lambda e: self._on_style_undo_key(e, False))
        # Ctrl+1 / 2 / 3 / 4: Editor, Caption Builder, AI Art, Find Online.
        for n, view in (("1", "editor"), ("2", "builder"), ("3", "ai"), ("4", "find")):
            self.root.bind_all(f"<Control-Key-{n}>",
                               lambda _e, v=view: self._switch_view(v))

    def _switch_view(self, view: str) -> None:
        btn = getattr(self, "_view_btns", {}).get(view)
        if btn is None or not btn.winfo_ismapped():
            return                      # e.g. the Editor in the Text Boxes format
        self._view_var.set(view)
        self._apply_view()

    def _on_dynamic_width_toggle(self) -> None:
        self._width_spin.config(state="disabled" if self._dynamic_width_var.get() else "normal")
        self._apply_dynamic_width()

    def _on_output_override_toggle(self) -> None:
        if self._output_override_var.get():
            self._output_pct_row.pack(side="top", fill="x", pady=(0, 4), before=self._canvas)
            # Start the slider wherever reproduces today's normal output
            # size for the current file — checking the box shouldn't itself
            # change anything until you actually move the slider. Computed
            # off the main thread (see _compute_default_output_pct_async);
            # setting _output_pct_var once it's ready triggers a refresh
            # itself via its write-trace in _build_ui, so no explicit
            # _safe_refresh() call is needed on this branch.
            self._compute_default_output_pct_async()
        else:
            self._output_pct_row.pack_forget()
            self._safe_refresh()

    def _on_gif_compress_toggle(self) -> None:
        if self._gif_compress_var.get():
            # 256 = no-op — checking the box shouldn't itself change
            # anything until you actually drag the slider down.
            self._gif_colors_var.set(256)
            self._gif_colors_row.pack(side="top", fill="x", pady=(0, 4))
        else:
            self._gif_colors_row.pack_forget()
        self._safe_refresh()

    def _compute_default_output_pct_async(self) -> None:
        """Background version of the Output Size Override slider's
        default-position calculation. Auto-fit's font-size search (via
        _resolve_composite_kwargs) can take long enough on a large caption
        to freeze the UI if run synchronously on the main thread — the same
        problem _refresh_preview/_rebuild_all_async were split up to avoid,
        just reached from a different caller (the override checkbox) that
        was missed at the time. See _output_scale_bounds for the scales."""
        if not self._frames:
            self._output_pct_var.set(0)
            return
        raw = self._gather_raw_params()
        if raw is None:
            return
        fw, fh = raw["frame_size"]

        def _build() -> None:
            try:
                kwargs, _size = _resolve_composite_kwargs(raw)
            except Exception:
                log.exception("OUTPUT_PCT_ERROR")
                return
            pct = _default_output_pct(fw, fh, kwargs["cap_width"], kwargs["layout"])
            self.root.after(0, lambda p=pct: self._output_pct_var.set(p))

        threading.Thread(target=_build, daemon=True).start()

    def _apply_dynamic_width(self) -> None:
        """When Dynamic Width/Height is enabled, override the caption panel
        size with 1.25x the source image's width (horizontal layout) or
        height (vertical layout, where cap_width acts as the panel height)."""
        if not self._dynamic_width_var.get() or not self._frames:
            return
        layout = self._layout()
        fw, fh = self._frames[0].size
        src = fh if layout == "vertical" else fw
        self._width_var.set(int(round(src * 1.25)))

    def _on_footer_toggle(self) -> None:
        self._update_watermark_height_visibility()
        self._safe_refresh()

    def _on_wm_height_write(self) -> None:
        """A user edit of Watermark Height switches Auto off (its trace
        refreshes); Auto's own display updates are skipped."""
        if self._updating_wm_display:
            return
        if self._wm_auto_var.get():
            self._wm_auto_var.set(False)
        else:
            self._safe_refresh()

    def _update_watermark_height_visibility(self) -> None:
        """The manual watermark height control only matters when the footer
        is disabled — with the footer on, height stays tied to 2x footer size."""
        if self._footer_enabled.get():
            self._wm_height_label.grid_remove()
            self._wm_height_spin.grid_remove()
        else:
            self._wm_height_label.grid()
            self._wm_height_spin.grid()

    def _update_side_visibility(self) -> None:
        """Caption Side only applies to horizontal-layout formats — vertical
        formats always place the caption below the image."""
        if self._layout() == "vertical":
            self._side_label.grid_remove()
            self._side_row.grid_remove()
        else:
            self._side_label.grid()
            self._side_row.grid()

    def _update_chat_mode_visibility(self) -> None:
        """Swap the plain caption text box for the chat-bubble row editor
        when a chat_mode format (e.g. "Text Message") is selected, and hide
        the fields that don't apply to fixed-color bubbles — Text Color,
        Alignment, Stroke Width/Color — same grid-remove pattern as
        _update_side_visibility."""
        chat_mode = self._formats.get(self._format_var.get(), {}).get("chat_mode", False)
        rows = ((self._fc_label, self._fc_row),
                (self._align_label, self._align_row),
                (self._stroke_width_label, self._stroke_width_spin),
                (self._stroke_color_label, self._stroke_color_row))
        if chat_mode:
            self._text_box.grid_remove()
            self._ai_btn.grid_remove()
            self._chat_frame.grid()
            for a, b in rows:
                a.grid_remove()
                b.grid_remove()
        else:
            self._chat_frame.grid_remove()
            self._text_box.grid()
            self._ai_btn.grid()
            for a, b in rows:
                a.grid()
                b.grid()

    def _apply_preset(self, bg: str, stroke: str) -> None:
        self._page_bg_color = bg
        self._stroke_color = stroke
        self._bg_btn.config(bg=bg)
        self._stroke_btn.config(bg=stroke)
        self._safe_refresh(debounce_ms=0)

    # ------------------------------------------------------------------
    # Watermark
    # ------------------------------------------------------------------

    _WM_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"}
    _WM_DIR = os.path.join(BASE_DIR, "watermark")

    def _auto_detect_watermark(self) -> None:
        """Load the watermark folder's sole image automatically; disable if 0 or 2+."""
        if not os.path.isdir(self._WM_DIR):
            return
        images = [f for f in os.listdir(self._WM_DIR)
                  if os.path.splitext(f)[1].lower() in self._WM_EXTS]
        if len(images) == 1:
            path = os.path.join(self._WM_DIR, images[0])
            self._watermark_path = path
            self._wm_label.config(text=images[0], foreground="#000")
            log.info("WATERMARK_AUTO  %s", images[0])
        else:
            log.info("WATERMARK_AUTO_SKIP  count=%d", len(images))

    def _load_watermark(self) -> None:
        path = filedialog.askopenfilename(
            title="Select Watermark Image",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp"), ("All files", "*.*")],
        )
        if path:
            self._watermark_path = path
            self._wm_label.config(text=os.path.basename(path), foreground="#000")
            self._safe_refresh(debounce_ms=0)

    def _clear_watermark(self) -> None:
        self._watermark_path = ""
        self._wm_label.config(text="None", foreground="#888")
        self._safe_refresh(debounce_ms=0)

    # ------------------------------------------------------------------
    # File I/O
    # ------------------------------------------------------------------

    def _large_media_choice(self, frame_count: int, width: int, height: int) -> str:
        """For media whose raw frame data would use a lot of memory, ask how to
        proceed. Returns "full" (load every frame now), "placeholder" (load
        just one frame now, defer the rest to Save/Send-to-DA time), or
        "cancel". Returns "full" immediately, with no dialog, if the estimated
        size is below the warning threshold or can't be estimated."""
        if frame_count <= 0 or width <= 0 or height <= 0:
            return "full"
        raw_bytes = frame_count * width * height * 4
        if raw_bytes <= _LARGE_MEDIA_WARN_BYTES:
            return "full"

        dlg = tk.Toplevel(self.root)
        dlg.title("Large File")
        dlg.resizable(False, False)
        dlg.grab_set()

        msg = (
            f"This file has {frame_count} frames at {width}×{height}px — raw frame "
            f"data alone is about {_human_size(raw_bytes)}, and loading every frame "
            "now needs several times that to hold both the source and the "
            "captioned output in memory at once. On a machine with limited RAM "
            "this can hang or crash the app."
        )
        ttk.Label(dlg, text=msg, wraplength=360, justify="left",
                 padding=(16, 16, 16, 8)).pack()

        result: list = ["cancel"]

        def _choose(choice):
            result[0] = choice
            dlg.destroy()

        btn_row = ttk.Frame(dlg)
        btn_row.pack(fill="x", padx=16, pady=(0, 16))
        ttk.Button(btn_row, text="Use Single-Frame Preview",
                   command=lambda: _choose("placeholder")).pack(fill="x", pady=(0, 4))
        ttk.Label(btn_row, text="(shows one frame now; processes all frames when you "
                               "Save or Send to DA)",
                 foreground="#666", wraplength=340, justify="left",
                 font=("TkDefaultFont", 8)).pack(fill="x", pady=(0, 8))
        ttk.Button(btn_row, text="Load Full File Now",
                   command=lambda: _choose("full")).pack(fill="x", pady=(0, 4))
        ttk.Button(btn_row, text="Cancel",
                   command=lambda: _choose("cancel")).pack(fill="x")

        dlg.protocol("WM_DELETE_WINDOW", lambda: _choose("cancel"))
        self.root.wait_window(dlg)
        return result[0]

    def _load_gif_frames(self, path: str, force_full: bool = False) -> bool:
        """Decode a GIF/animated image into self._frames/_durations.
        Returns False (leaving self._frames empty) on cancellation. Sets
        self._deferred_path/_deferred_kind if the user picks the placeholder
        option instead of a full load."""
        img = Image.open(path)
        n_frames = getattr(img, "n_frames", 1)
        w, h = img.size

        choice = "full" if force_full else self._large_media_choice(n_frames, w, h)
        if choice == "cancel":
            return False

        if choice == "placeholder":
            first = next(iter(ImageSequence.Iterator(img)))
            self._durations.append(_frame_delay(first))
            self._frames.append(first.copy().convert("RGBA"))
            self._deferred_path = path
            self._deferred_kind = "gif"
            self._deferred_total_frames = n_frames
            return True

        for frm in ImageSequence.Iterator(img):
            self._durations.append(_frame_delay(frm))
            self._frames.append(frm.copy().convert("RGBA"))
        return True

    def _load_video_frames(self, path: str, force_full: bool = False) -> bool:
        """Decode an MP4 into self._frames/_durations via the imageio/ffmpeg backend.
        Returns False (leaving self._frames empty) on failure or user cancellation.
        Sets self._deferred_path/_deferred_kind if the user picks the
        placeholder option instead of a full load."""
        try:
            reader = imageio.get_reader(path, "ffmpeg")
            meta = reader.get_meta_data()
        except Exception:
            log.exception("VIDEO_OPEN_ERROR")
            messagebox.showerror("Open Error",
                                  "Failed to open video file — is the codec supported?")
            return False

        fps = meta.get("fps") or 24.0
        self._video_fps = fps
        duration_s = meta.get("duration")
        vid_w, vid_h = meta.get("size", (0, 0))
        choice = "full"
        if not force_full and duration_s:
            est_frames = int(duration_s * fps)
            choice = self._large_media_choice(est_frames, vid_w, vid_h)
            if choice == "cancel":
                reader.close()
                return False

        duration_ms = max(1, round(1000 / fps))
        try:
            if choice == "placeholder":
                first = reader.get_data(0)
                self._frames.append(Image.fromarray(first).convert("RGBA"))
                self._durations.append(duration_ms)
                self._deferred_path = path
                self._deferred_kind = "mp4"
                self._deferred_total_frames = est_frames
            else:
                for frame in reader:
                    self._frames.append(Image.fromarray(frame).convert("RGBA"))
                    self._durations.append(duration_ms)
        except Exception:
            log.exception("VIDEO_DECODE_ERROR")
            messagebox.showerror("Open Error", "Failed to decode video frames.")
            reader.close()
            return False
        reader.close()

        if not self._frames:
            messagebox.showerror("Open Error", "Video contained no readable frames.")
            return False
        return True

    def _materialize_deferred_source(self) -> bool:
        """If the current file is a single-frame placeholder standing in for a
        deferred large GIF/video, fully decode all its frames now. Returns
        True immediately if there's nothing deferred. Never re-prompts —
        the user already chose to defer this cost to save/send time."""
        if not self._deferred_path:
            return True
        path, kind = self._deferred_path, self._deferred_kind
        self._frames.clear()
        self._durations.clear()
        old_txt = self._status.cget("text")
        self._status.config(text=old_txt + " [Loading all frames…]")
        self.root.update_idletasks()
        try:
            if kind == "mp4":
                ok = self._load_video_frames(path, force_full=True)
            else:
                ok = self._load_gif_frames(path, force_full=True)
        except Exception:
            log.exception("MATERIALIZE_DEFERRED_ERROR")
            ok = False
        finally:
            self._status.config(
                text=self._status.cget("text").replace(" [Loading all frames…]", ""))
        if ok:
            self._deferred_path = None
            self._deferred_kind = None
            self._deferred_total_frames = None
            # Frames are all in memory now regardless of how we got here (an
            # explicit toggle-off or an automatic Save/Send-to-DA materialize)
            # — keep the checkbox in sync either way.
            self._single_frame_var.set(False)
        else:
            messagebox.showerror("Load Error", "Failed to load the full file for export.")
        return ok

    def _source_display_name(self, path: str) -> str:
        """The status bar's name for the picture: its file name, or for a
        Find Online download (a temp file) the site it came from."""
        if path and path == getattr(self, "_temp_source_path", None):
            from urllib.parse import urlparse
            site = urlparse(getattr(self, "_image_source_url", None) or "").netloc
            site = site[4:] if site.startswith("www.") else site
            return "Picture from Find Online" + (f" ({site})" if site else "")
        return os.path.basename(path)

    def _update_single_frame_visibility(self) -> None:
        """The Single-Frame Preview toggle only makes sense for animated sources.
        Uses winfo_manager() rather than winfo_ismapped() — the latter reflects
        actual on-screen mapping, which can read False even when packed (e.g.
        before the window is first drawn), causing a spurious re-pack/no-op."""
        packed = self._single_frame_check.winfo_manager() == "pack"
        # Only in the Caption Builder: the other views don't show the preview.
        if self._is_anim and self._view_var.get() == "builder":
            if not packed:
                self._single_frame_check.pack(side="left", padx=4, before=self._toolbar_sep)
        else:
            if packed:
                self._single_frame_check.pack_forget()

    def _total_source_frames(self) -> int:
        return self._deferred_total_frames if self._deferred_path else len(self._frames)

    def _trim_range(self) -> tuple:
        """(first, last) 0-based inclusive frame indices to use, clamped."""
        total = max(1, self._total_source_frames())
        try:
            first = int(self._trim_start_var.get())
            last = int(self._trim_end_var.get())
        except (tk.TclError, ValueError):
            first, last = 1, total
        first = max(1, min(first, total))
        last = max(first, min(last, total))
        return first - 1, last - 1

    def _speed(self) -> float:
        try:
            value = float(str(self._speed_var.get()).strip().rstrip("×xX").strip())
        except ValueError:
            return 1.0
        return max(0.1, min(10.0, value)) if value > 0 else 1.0

    def _frame_step(self) -> int:
        """Keep every Nth frame (the Keep setting); 1 = all of them."""
        return _FRAME_STEPS.get(self._frame_step_var.get(), 1) if self._is_anim else 1

    def _set_frame_step(self, step: int) -> None:
        self._frame_step_var.set(next((k for k, v in _FRAME_STEPS.items() if v == step),
                                      "All frames"))

    def _effective_durations(self) -> list:
        """Per-frame delays (ms) of the trimmed, retimed animation, after
        dropping frames per the Keep setting — only meaningful when every
        frame is loaded (not deferred)."""
        first, last = self._trim_range()
        return _merge_delays(_retime_delays(self._durations[first:last + 1], self._speed()),
                             self._frame_step())

    def _update_trim_controls(self, reset: bool = False) -> None:
        """Show Frames/Speed for animated sources; on a new file, reset to
        the whole animation at normal speed."""
        if not self._is_anim:
            self._trim_row.pack_forget()
            return
        total = max(1, self._total_source_frames())
        self._trim_start_spin.config(to=total)
        self._trim_end_spin.config(to=total)
        if reset:
            self._trim_updating = True
            try:
                self._trim_start_var.set(1)
                self._trim_end_var.set(total)
                self._speed_var.set("1")
                self._frame_step_var.set("All frames")
            finally:
                self._trim_updating = False
        if not self._trim_row.winfo_manager():
            self._trim_row.pack(side="top", fill="x", pady=(0, 4), before=self._size_est_row)
        self._update_trim_info()

    def _update_trim_info(self) -> None:
        first, last = self._trim_range()
        count = last - first + 1
        speed = self._speed()
        if self._deferred_path or not self._durations:
            fps = self._export_fps() * speed
            seconds = count / fps if fps else 0
        else:
            seconds = sum(self._effective_durations()) / 1000
        kept = math.ceil(count / self._frame_step())
        self._trim_info.config(text=f"{kept} frames · {seconds:.1f}s")

    def _on_trim_change(self) -> None:
        if getattr(self, "_trim_updating", False) or not self._is_anim:
            return
        self._update_trim_info()
        self._safe_refresh()

    def _update_gif_compress_visibility(self) -> None:
        """The GIF compression toggle only makes sense for native GIF sources
        — an MP4 source's live estimate/label is always computed as MP4
        regardless of what format the user eventually picks in the Save
        dialog, so the slider would visibly do nothing on screen today."""
        relevant = self._is_anim and not self._is_video
        packed = self._gif_compress_frame.winfo_manager() == "pack"
        if relevant:
            if not packed:
                self._gif_compress_frame.pack(side="top", fill="x", before=self._size_est_row)
        else:
            if packed:
                self._gif_compress_frame.pack_forget()
            # Don't let a compressed setting from a prior GIF silently carry
            # into an unrelated file with no visible control to see/undo it.
            if self._gif_compress_var.get():
                self._gif_compress_var.set(False)
                self._gif_colors_var.set(256)
                self._gif_colors_row.pack_forget()

    def _on_single_frame_toggle(self) -> None:
        """Manually collapse the loaded animation down to one preview frame
        (freeing memory while editing), or restore the full frame set."""
        if self._single_frame_var.get():
            if self._deferred_path or not self._source_path or len(self._frames) <= 1:
                return
            total = len(self._frames)
            first, first_duration = self._frames[0], self._durations[0]
            self._frames[:] = [first]
            self._durations[:] = [first_duration]
            self._deferred_path = self._source_path
            self._deferred_kind = "mp4" if self._is_video else "gif"
            self._deferred_total_frames = total
            self._cache_complete = False
            self._stop_anim()
            self._anim_idx = 0
            self._update_preview_label()
            log.info("SINGLE_FRAME_MODE_ON  total_frames=%d", total)
            self._safe_refresh(debounce_ms=0)
        else:
            if not self._deferred_path:
                return
            if self._materialize_deferred_source():
                log.info("SINGLE_FRAME_MODE_OFF  frames=%d", len(self._frames))
                self._anim_idx = 0
                self._safe_refresh(debounce_ms=0)
            else:
                self._single_frame_var.set(True)  # materialize failed — stay collapsed

    def _open(self) -> None:
        path = filedialog.askopenfilename(
            title="Open Image, GIF, or Video",
            filetypes=[
                ("Images, GIFs & Video", "*.png *.jpg *.jpeg *.gif *.bmp *.webp *.mp4"),
                ("All files", "*.*"),
            ],
        )
        if not path:
            return
        self._load_source(path)

    def _load_source(self, path: str, *, is_temp_download: bool = False,
                      source_url: Optional[str] = None, generated: bool = False,
                      image_url: Optional[str] = None) -> None:
        """Load path (any file on disk — a local pick from _open(), or a
        temp file downloaded by _web_lookup()) as the current source image/
        GIF/video, replacing whatever was previously loaded. source_url is
        the Find Online post the image came from, if any — carried through
        to _da_send() as a credit line in the default description."""
        self._home_leave("builder")      # opened from the start page (or dropped on it)
        # A previous Find Online download is about to stop being the active
        # source (or the app never loads it again) — unlike a user's own
        # file it's not reachable from anywhere else, so clean it up now
        # instead of leaking it in the OS temp dir. Safe even if loading
        # this new path fails partway below: either way it's being replaced.
        if self._temp_source_path and self._temp_source_path != path:
            try:
                os.unlink(self._temp_source_path)
            except OSError:
                pass
        self._temp_source_path = path if is_temp_download else None
        self._source_ai = False
        self._image_source_url = source_url if is_temp_download else None
        # The picture file's own URL (Find Online), for the used-media log.
        self._image_file_url = image_url if is_temp_download else None

        self._stop_anim()
        self._build_cancel.set()
        if self._refresh_job:
            self.root.after_cancel(self._refresh_job)
            self._refresh_job = None
        if self._preview_debounce_job:
            self.root.after_cancel(self._preview_debounce_job)
            self._preview_debounce_job = None
        self._build_cancel = threading.Event()
        self._frames.clear()
        self._durations.clear()
        self._cache.clear()
        self._disp_cache = {}
        self._update_preview_label()
        self._video_fps = None
        self._deferred_path = None
        self._deferred_kind = None
        self._deferred_total_frames = None

        ext = os.path.splitext(path)[1].lower()
        self._is_video = ext == ".mp4"
        # Made here by Create Animation: smooth, full-color frames (not a
        # dithered GIF), so they're scaled and dithered like a video's.
        self._source_generated = generated

        if self._is_video:
            if not self._load_video_frames(path):
                self._is_video = False
                self._status.config(text="No file loaded")
                return
            # In placeholder mode self._frames has only 1 entry regardless of the
            # real total, so use the deferred total (if any) to decide animation.
            total_frames = self._deferred_total_frames if self._deferred_path else len(self._frames)
            self._is_anim = total_frames > 1
        else:
            img = Image.open(path)
            is_anim = getattr(img, "is_animated", False)
            self._is_anim = is_anim or ext == ".gif"

            if self._is_anim:
                if not self._load_gif_frames(path, force_full=generated):
                    self._status.config(text="No file loaded")
                    return
            else:
                self._frames.append(img.convert("RGBA"))
                self._durations.append(0)

        name = self._source_display_name(path)
        if self._deferred_path:
            total = self._deferred_total_frames or len(self._frames)
            kind_word = "MP4" if self._deferred_kind == "mp4" else "GIF"
            extra = f", {self._video_fps:.1f} fps" if self._video_fps else ""
            kind = f"{kind_word} (1 of {total} frames shown{extra} — preview only)"
        elif self._is_video:
            kind = f"MP4 ({len(self._frames)} frames, {self._video_fps:.1f} fps)"
        elif self._is_anim:
            kind = f"GIF ({len(self._frames)} frames)"
        else:
            kind = "Image"
        w, h = self._frames[0].size
        self._status.config(text=f"{name}  •  {kind}  •  {w}×{h}px")
        log.info("FILE_OPEN  %s  %s  %dx%d", name, kind, w, h)

        self._source_path = path
        self._project_path = None
        self._update_title()
        if not is_temp_download:
            recent_store.add("files", path)
        self._single_frame_var.set(bool(self._deferred_path))
        self._update_single_frame_visibility()
        self._update_gif_compress_visibility()
        self._update_trim_controls(reset=True)

        self._anim_idx = 0
        self._apply_dynamic_width()
        self._safe_refresh(debounce_ms=0)

    # ------------------------------------------------------------------
    # Online lookup (Barnorama + AcidCow) — search using keywords pulled
    # from the caption text, and list the matching posts' actual
    # images/GIFs directly (no separate "open this post" step) — clicking
    # one downloads and loads it as the source file. Non-modal (like the DA
    # log window) since search/download are asynchronous; only one lookup
    # window at a time.
    # ------------------------------------------------------------------

    def _web_lookup(self) -> None:
        """Toolbar / Editor "Find online": switch to the Find Online view."""
        self._view_var.set("find")
        self._apply_view()

    def _build_find_view(self) -> None:
        """Find Online as a view: one card on a canvas (a theme background
        shows around it) with the search controls on top, results on the
        left and a large preview of the picked result on the right."""
        fv = tk.Canvas(self.root, highlightthickness=0, bd=0, bg=self.root.cget("bg"))
        self._find_view = fv
        self._find_wall_item = fv.create_image(0, 0, anchor="nw", tags=("wall",))
        card = ttk.Frame(fv, padding=(8, 4, 8, 4))
        self._find_card_win = fv.create_window(0, 0, window=card, anchor="nw")
        fv.bind("<Configure>", lambda _e: self._layout_find())
        self._wl_build(card)

    def _layout_find(self) -> None:
        fv = getattr(self, "_find_view", None)
        if fv is None:
            return
        w, h = fv.winfo_width(), fv.winfo_height()
        if w <= 1 or h <= 1:
            return
        on = self._wall_active()
        margin = 22 if on else 4
        top = margin if on else 0
        fv.coords(self._find_card_win, margin, top)
        fv.itemconfigure(self._find_card_win, width=max(300, w - 2 * margin),
                         height=max(100, h - top - margin))
        self._update_wall_items()

    def _wl_on_show(self) -> None:
        """Coming to the view: start from the story's keywords the first
        time (or while nothing has been searched); keep earlier results."""
        self._wl_big.restart()
        if not self._wl_query_var.get().strip():
            q = web_lookup.extract_keywords(self._get_caption_text())
            if q:
                self._wl_query_var.set(q)
        if not getattr(self, "_wl_blocks", None) and self._wl_search_token is None:
            if self._wl_query_var.get().strip():
                self._wl_run_search(1)
            else:
                self._wl_show_empty_state()

    def _wl_build(self, win: ttk.Frame) -> None:
        self._wl_single_var = tk.BooleanVar(value=True)
        self._wl_notext_var = tk.BooleanVar(
            value=bool(recent_store.get_setting("wl_no_text", True)))
        self._wl_hide_used_var = tk.BooleanVar(
            value=bool(recent_store.get_setting("wl_hide_used", True)))
        self._wl_gif_var = tk.BooleanVar(
            value=bool(recent_store.get_setting("wl_gifs_only", False)))
        self._wl_mature_var = tk.BooleanVar(
            value=bool(recent_store.get_setting("wl_mature", True)))
        # Load the face and text detectors in the background (~1s) rather
        # than on the first preview.
        _WL_PREVIEW_POOL.submit(web_lookup.count_faces, Image.new("RGB", (64, 64)))
        _WL_PREVIEW_POOL.submit(web_lookup.has_text, Image.new("RGB", (64, 64)))
        self._wl_win = win
        self._wl_page = 1
        self._wl_thumbs: list = []  # keeps PhotoImage refs alive
        self._wl_image_buttons: list = []
        self._wl_search_token: object = None
        self._wl_blocks: list = []
        self._wl_prev: Optional[dict] = None
        self._wl_sel_btn = None
        self._wl_width = 0

        search_row = ttk.Frame(win, padding=(0, 4))
        search_row.pack(side="top", fill="x")
        ttk.Label(search_row, text="🔎", style="Heading.TLabel").pack(side="left", padx=(0, 6))
        query_var = tk.StringVar()
        # Editable dropdown of recent searches (newest first).
        entry = ttk.Combobox(search_row, textvariable=query_var,
                             values=recent_store.get("searches"),
                             postcommand=lambda: entry.config(
                                 values=recent_store.get("searches")))
        entry.bind("<<ComboboxSelected>>", lambda _e: self._wl_run_search(1))
        entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        search_btn = ttk.Button(search_row, text="Search", style="Accent.TButton")
        search_btn.pack(side="left")
        self._wl_query_var = query_var

        opts_row = ttk.Frame(win, padding=(0, 2))
        opts_row.pack(side="top", fill="x")
        ttk.Checkbutton(opts_row, text="Single person only", variable=self._wl_single_var,
                        command=self._wl_apply_filter_all).pack(side="left")

        def _notext_changed() -> None:
            recent_store.set_setting("wl_no_text", self._wl_notext_var.get())
            self._wl_apply_filter_all()
        tooltip(ttk.Checkbutton(opts_row, text="No text", variable=self._wl_notext_var,
                                command=_notext_changed),
                "Hide pictures that already have text on them — captions, meme text,\n"
                "big watermarks — so you get a clean base for your own caption.\n"
                "A small corner watermark is allowed.").pack(side="left", padx=(12, 0))

        def _hide_used_changed() -> None:
            recent_store.set_setting("wl_hide_used", self._wl_hide_used_var.get())
            self._wl_apply_filter_all()
        tooltip(ttk.Checkbutton(opts_row, text="Hide used", variable=self._wl_hide_used_var,
                                command=_hide_used_changed),
                "Hide pictures and GIFs you've already used in a saved or exported\n"
                "caption — matched by link, and by the picture itself, so a copy on\n"
                "another site is caught too. Off: they show with a red USED tag.").pack(
            side="left", padx=(12, 0))

        def _filters_changed() -> None:
            recent_store.set_setting("wl_gifs_only", self._wl_gif_var.get())
            recent_store.set_setting("wl_mature", self._wl_mature_var.get())
            _show_notice()
            if self._wl_query_var.get().strip():
                self._wl_run_search(1)
        tooltip(ttk.Checkbutton(opts_row, text="GIFs only", variable=self._wl_gif_var,
                                command=_filters_changed),
                "Show only animated GIFs").pack(side="left", padx=(12, 0))
        tooltip(ttk.Checkbutton(opts_row, text="Mature", variable=self._wl_mature_var,
                                command=_filters_changed),
                "On: also search the explicit (porn) sites — sex.com, redgifs.com,\n"
                "pornpics.com, xgroovy.com and porngifs.com — and show explicit posts;\n"
                "their results are marked 🔞 MATURE.\n"
                "Off: skip them — sexy, not explicit.").pack(side="left", padx=(12, 0))
        notice = ttk.Label(opts_row, style="Muted.TLabel")
        notice.pack(side="right")

        def _show_notice() -> None:
            notice.config(text=(
                "🔞 Results come from adult websites and may be explicit."
                if self._wl_mature_var.get() else
                "🔞 Mature off: explicit sites and posts are skipped (judged by titles)."))
        _show_notice()

        # AI search ideas from the story (ai_writer.suggest_searches).
        ideas_row = ttk.Frame(win, padding=(0, 2, 0, 2))
        ideas_row.pack(side="top", fill="x")
        ideas_btn = tooltip(ttk.Button(ideas_row, text="✨ Search ideas from the story",
                                       style="Small.TButton"),
                            "Your AI writer reads the story and suggests searches for how\n"
                            "the main character looks by the end.")
        ideas_btn.pack(side="left")
        ideas_box = ttk.Frame(ideas_row)
        ideas_box.pack(side="left", fill="x", expand=True, padx=(8, 0))
        ideas_btn.config(command=lambda: self._wl_suggest(ideas_btn, ideas_box))

        status_lbl = ttk.Label(win, text="",
                               style="Muted.TLabel", padding=(0, 2), wraplength=900,
                               justify="left")
        status_lbl.pack(side="top", anchor="w")
        self._wl_status_lbl = status_lbl
        self._wl_site_var = tk.StringVar(value="All")
        self._wl_sites_row = ttk.Frame(win)
        self._wl_sites_row.pack(side="top", fill="x")

        nav_row = ttk.Frame(win, padding=(0, 6, 0, 0))
        nav_row.pack(side="bottom", fill="x")
        prev_btn = ttk.Button(nav_row, text="← Prev", state="disabled")
        prev_btn.pack(side="left")
        page_lbl = ttk.Label(nav_row, text="Page 1")
        page_lbl.pack(side="left", padx=8)
        next_btn = ttk.Button(nav_row, text="Next →", state="disabled")
        next_btn.pack(side="left")
        self._wl_prev_btn = prev_btn
        self._wl_next_btn = next_btn
        self._wl_page_lbl = page_lbl
        self._wl_search_btn = search_btn

        main = ttk.Frame(win)
        main.pack(side="top", fill="both", expand=True, pady=(4, 0))
        # The picked result, large, with Use and its post.
        side = ttk.Frame(main, width=360)
        side.pack(side="right", fill="y", padx=(10, 0))
        side.pack_propagate(False)
        self._wl_side = side
        self._wl_big = AnimatedPreview(side, bg=self.root.cget("bg"), foreground="#888",
                                       wraplength=320, justify="center", pady=30,
                                       cursor="hand2")
        self._wl_big.pack(fill="x")
        self._wl_big.clear(self._WL_PICK_HINT)
        self._wl_big.bind("<Double-Button-1>", lambda _e: self._wl_use_previewed())
        self._wl_big_title = ttk.Label(side, text="", style="Muted.TLabel", wraplength=350,
                                       justify="left")
        self._wl_big_title.pack(fill="x", pady=(6, 0))
        self._wl_use_btn = ttk.Button(side, text="Use this picture  →",
                                      style="Accent.TButton", state="disabled",
                                      command=self._wl_use_previewed)
        tooltip(self._wl_use_btn, "Use it for this caption and go to the Caption Builder\n"
                                  "(or double-click a result).")
        self._wl_post_btn = ttk.Button(
            side, text="Open its post in the browser", style="Small.TButton",
            state="disabled", command=lambda: self._wl_prev and webbrowser.open(
                self._wl_prev["post_url"]))
        results = ScrollFrame(main)
        results.pack(side="left", fill="both", expand=True)
        self._wl_results_scroll = results
        self._wl_results_frame = results.inner
        self._wl_results_canvas = results.canvas

        def _reflow(e=None) -> None:
            # Re-wrap the results when the width changes (debounced: a
            # window drag sends many of these).
            if e is not None and e.width == self._wl_width:
                return
            self._wl_width = e.width if e is not None else 0
            if getattr(self, "_wl_reflow_job", None):
                self.root.after_cancel(self._wl_reflow_job)
            self._wl_reflow_job = self.root.after(
                120, lambda: self._wl_apply_filter_all() if self._wl_blocks
                else self._wl_search_token is None and self._wl_show_empty_state())
        results.canvas.bind("<Configure>", _reflow, add="+")

        self._wl_show_empty_state()
        search_btn.config(command=lambda: self._wl_run_search(1))
        entry.bind("<Return>", lambda _e: self._wl_run_search(1))
        prev_btn.config(command=lambda: self._wl_run_search(max(1, self._wl_page - 1)))
        next_btn.config(command=lambda: self._wl_run_search(self._wl_page + 1))

    _WL_SITE_COLORS = {"Barnorama": "#2e86c1", "AcidCow": "#16a085",
                       "Wikimedia Commons": "#7f8c8d", "sex.com": "#c0392b",
                       "redgifs": "#e74c3c", "pornpics": "#d35400", "xgroovy": "#8e44ad",
                       "porngifs": "#b03a2e"}

    def _wl_update_sites_row(self) -> None:
        """Site buttons with how many posts each has, to show one site's
        results only (All shows everything)."""
        row = self._wl_sites_row
        for w in row.winfo_children():
            w.destroy()
        counts = collections.Counter(b["site"] for b in self._wl_blocks)
        if len(counts) < 2:
            if self._wl_site_var.get() != "All" and not counts:
                self._wl_site_var.set("All")
            return
        ttk.Label(row, text="Sites:", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        for name, n in [("All", len(self._wl_blocks))] + sorted(counts.items()):
            ttk.Radiobutton(row, text=f"{name} ({n})", value=name, variable=self._wl_site_var,
                            style="View.Toolbutton", command=self._wl_apply_filter_all
                            ).pack(side="left", padx=(0, 2))

    def _wl_show_empty_state(self) -> None:
        """Before any search: what to do, and recent searches to click."""
        f = self._wl_results_frame
        for w in f.winfo_children():
            w.destroy()
        box = ttk.Frame(f, padding=(6, 24, 6, 6))
        box.pack(anchor="w", fill="x")
        ttk.Label(box, text="Find a picture or GIF to caption", style="Heading.TLabel").pack(
            anchor="w")
        ttk.Label(box, style="Muted.TLabel", wraplength=640, justify="left",
                  text="Type what you're after above — hair, body, clothes, setting — and "
                       "press Enter. Or start from one of these:").pack(anchor="w",
                                                                       pady=(4, 10))
        story_q = web_lookup.extract_keywords(self._get_caption_text())
        recent = [q for q in recent_store.get("searches") if q != story_q][:12]
        picks = (([("📖 From your story: " + story_q, story_q)] if story_q else [])
                 + [(q, q) for q in recent])
        if not picks:
            ttk.Label(box, text="(Your recent searches will show up here.)",
                      style="Muted.TLabel").pack(anchor="w")
            return
        row, used = None, 0
        avail = max(300, self._wl_results_canvas.winfo_width() - 30)
        for label, q in picks:
            b = ttk.Button(box, text=label, style="Small.TButton",
                           command=lambda q=q: self._wl_search_for(q))
            need = b.winfo_reqwidth() + 8
            if row is None or used + need > avail:
                row = ttk.Frame(box)
                row.pack(anchor="w", pady=(0, 6))
                used = 0
            b.pack(in_=row, side="left", padx=(0, 8))
            b.lift()
            used += need

    _WL_PICK_HINT = ("Click a result to see it large here.\n"
                     "Double-click one to use it straight away.")

    def _wl_preview(self, url: str, post_url: str, title: str, btn=None,
                    use: bool = False) -> None:
        """Show a result large in the side panel (downloading it once — Use
        then takes that same file); use=True takes it as soon as it's in."""
        if btn is not None and btn.winfo_exists():
            old = self._wl_sel_btn
            if old is not None and old.winfo_exists():
                old.config(relief="flat", bd=2, bg=self._wl_cell_bg())
            btn.config(relief="solid", bd=3, bg=themes.accent(self._theme_name)["accent"])
            self._wl_sel_btn = btn
        cur = self._wl_prev
        if cur and cur["url"] == url:
            if use:
                if cur.get("path"):
                    self._wl_use_previewed()
                else:
                    cur["use"] = True
            return
        self._wl_drop_preview_file()
        cur = self._wl_prev = {"url": url, "post_url": post_url, "title": title,
                               "path": None, "use": use}
        self._wl_big.config(bg=self.root.cget("bg"))
        self._wl_big.clear("Loading…")
        self._wl_use_btn.config(state="disabled")
        self._wl_post_btn.config(state="normal" if (post_url or "").startswith("http")
                                 else "disabled")
        self._wl_big_title.config(text=title)
        if not self._wl_use_btn.winfo_manager():
            self._wl_use_btn.pack(fill="x", pady=(8, 0))
            self._wl_post_btn.pack(fill="x", pady=(6, 0))

        def _work() -> None:
            try:
                path, err = web_lookup.download_to_tempfile(url), None
            except Exception as exc:
                log.exception("WEB_LOOKUP_DOWNLOAD_ERROR")
                path, err = None, exc
            self.root.after(0, lambda: self._wl_preview_ready(cur, path, err))
        threading.Thread(target=_work, daemon=True).start()

    def _wl_cell_bg(self) -> str:
        return self.root.cget("bg")

    def _wl_preview_ready(self, cur: dict, path: Optional[str], err) -> None:
        if cur is not self._wl_prev:
            if path:
                try:
                    os.unlink(path)
                except OSError:
                    pass
            return
        if err is not None:
            self._wl_big.clear(f"Couldn't download it:\n{err}")
            return
        cur["path"] = path
        self._wl_use_btn.config(state="normal")
        box = (340, max(200, self._wl_side.winfo_height() - 150))
        self._wl_big.show(path, box, fallback="🎬 A video — use it to see it\n"
                                              "in the Caption Builder.")
        if cur["use"]:
            self._wl_use_previewed()

    def _wl_use_previewed(self) -> None:
        cur = self._wl_prev
        if not cur or not cur.get("path"):
            return
        self._wl_prev = None                # the file now belongs to the caption
        old = self._wl_sel_btn
        if old is not None and old.winfo_exists():
            old.config(relief="flat", bd=2, bg=self._wl_cell_bg())
        self._wl_sel_btn = None
        self._wl_big.clear(self._WL_PICK_HINT)
        self._wl_big_title.config(text="")
        self._wl_use_btn.pack_forget()
        self._wl_post_btn.pack_forget()
        self._view_var.set("builder")
        self._apply_view()
        self._load_source(cur["path"], is_temp_download=True, source_url=cur["post_url"],
                          image_url=cur["url"])

    def _wl_drop_preview_file(self) -> None:
        """Delete the downloaded file of a previewed result nobody used."""
        cur = getattr(self, "_wl_prev", None)
        if cur and cur.get("path"):
            try:
                os.unlink(cur["path"])
            except OSError:
                pass

    def _wl_suggest(self, button: ttk.Button, box: ttk.Frame) -> None:
        """Ask the AI writer for search ideas from the story; show them as
        buttons that each run that search."""
        story = self._get_caption_text().strip()
        if not story:
            self._wl_status_lbl.config(text="Write (or paste) the story first — the search "
                                            "ideas come from it.", foreground="#888")
            return
        settings = self._ensure_ai_ready()
        if not settings or not self._wl_win:
            return
        button.config(state="disabled")
        self._wl_status_lbl.config(text=f"{settings['model']} is reading the story…",
                                   foreground="#888")

        def _work() -> None:
            ideas, err = [], None
            try:
                ideas = ai_writer.suggest_searches(story, settings)
            except ai_writer.AIWriterError as e:
                err = str(e)
            except Exception as e:
                log.exception("WL_SUGGEST_ERROR")
                err = f"Unexpected error: {e}"
            self.root.after(0, lambda: _done(ideas, err))

        def _done(ideas: list, err: Optional[str]) -> None:
            if not self._wl_win or not box.winfo_exists():
                return
            button.config(state="normal")
            for w in box.winfo_children():
                w.destroy()
            if err or not ideas:
                self._wl_status_lbl.config(text=err or "The AI didn't suggest anything usable "
                                                       "— try again.", foreground="#c0392b")
                return
            for q in ideas:
                ttk.Button(box, text=q, style="Small.TButton",
                           command=lambda s=q: self._wl_search_for(s)).pack(side="left",
                                                                             padx=(0, 4))
            self._wl_status_lbl.config(text="Click an idea to search for it.",
                                       foreground="#888")
            self._wl_search_for(ideas[0])

        threading.Thread(target=_work, daemon=True).start()

    def _wl_run_search(self, page: int) -> None:
        query = self._wl_query_var.get().strip()
        if not query:
            return
        if web_lookup.is_blocked_query(query):
            self._wl_status_lbl.config(
                text="This search can't be run: Find Online searches adult websites, so it "
                     "never searches for minors or anything school-age.", foreground="#c0392b")
            return
        self._wl_filters = {"gifs": self._wl_gif_var.get(),
                            "mature": self._wl_mature_var.get()}
        filters = self._wl_filters
        recent_store.add("searches", query)
        self._wl_page = page
        for w in self._wl_results_frame.winfo_children():
            w.destroy()
        # Every new search and every page starts at the top of the results.
        self._wl_results_canvas.yview_moveto(0.0)
        self._wl_thumbs = []
        self._wl_image_buttons = []
        self._wl_blocks: list = []
        self._wl_site_var.set("All")
        self._wl_update_sites_row()
        # A fresh token per search — the Entry is never disabled while a
        # search is in flight (only the buttons are), so pressing Enter
        # again before the first request returns can start a second one.
        # Every callback below checks this before touching the UI, so a
        # superseded search's results/images are dropped instead of landing
        # alongside the newer search's.
        token = object()
        self._wl_search_token = token
        self._wl_search_btn.config(state="disabled")
        self._wl_prev_btn.config(state="disabled")
        self._wl_next_btn.config(state="disabled")
        self._wl_status_lbl.config(text=f"Searching '{query}'…", foreground="#888")
        self._wl_page_lbl.config(text=f"Page {page}")

        def _work() -> None:
            # Results stream in per source (Barnorama answers in ~1s,
            # AcidCow's search takes ~5s), and each post's gallery page is
            # fetched on the shared pool as soon as the post is known — so
            # the first images show up long before the slowest source is done.
            posts_seen = 0
            pending = []
            try:
                for batch in web_lookup.search_stream(query, page, gifs_only=filters["gifs"],
                                                      mature=filters["mature"]):
                    if token is not self._wl_search_token:
                        return
                    for post in batch:
                        if posts_seen >= _WL_MAX_POSTS_TO_EXPAND:
                            break
                        posts_seen += 1
                        pending.append(_WL_GALLERY_POOL.submit(
                            self._wl_fetch_post, post, token))
                    self.root.after(0, lambda n=posts_seen: self._wl_on_posts_found(n, token))
            except Exception as exc:
                log.exception("WEB_LOOKUP_SEARCH_ERROR")
                self.root.after(0, lambda e=exc: self._wl_on_search_error(e, token))
                return
            if not posts_seen:
                self.root.after(0, lambda: self._wl_on_search_empty(token))
                return
            image_count = 0
            for fut in pending:
                try:
                    image_count += fut.result() or 0
                except Exception:
                    pass
            self.root.after(0, lambda n=image_count: self._wl_on_search_complete(n, token))

        threading.Thread(target=_work, daemon=True).start()

    def _wl_search_for(self, query: str) -> None:
        """Run a new search for query (the "More like this" buttons)."""
        self._wl_query_var.set(query)
        self._wl_run_search(1)

    def _wl_fetch_post(self, post: dict, token: object) -> int:
        """Pool job: fetch one post's gallery and hand it to the UI.
        Returns how many images it has."""
        if token is not self._wl_search_token:
            return 0
        try:
            items = web_lookup.fetch_gallery(post["url"])
        except Exception:
            log.exception("WEB_LOOKUP_GALLERY_ERROR  %s", post["url"])
            return 0
        if getattr(self, "_wl_filters", {}).get("gifs"):
            items = [i for i in items if i["gif"]]
        if items and token is self._wl_search_token:
            self.root.after(0, lambda t=post["title"], it=items, pu=post["url"],
                            m=post.get("mature", False):
                            self._wl_add_post_block(t, it, pu, token, mature=m))
        return len(items)

    def _wl_search_alive(self, token: object) -> bool:
        return (token is self._wl_search_token
                and bool(self._wl_win) and self._wl_win.winfo_exists())

    def _wl_on_posts_found(self, n: int, token: object) -> None:
        if not self._wl_search_alive(token):
            return
        self._wl_search_btn.config(state="normal")
        self._wl_prev_btn.config(state="normal" if self._wl_page > 1 else "disabled")
        self._wl_status_lbl.config(text=f"{n} matching post(s) — loading images…")

    def _wl_on_search_empty(self, token: object) -> None:
        if not self._wl_search_alive(token):
            return
        self._wl_search_btn.config(state="normal")
        self._wl_prev_btn.config(state="normal" if self._wl_page > 1 else "disabled")
        self._wl_status_lbl.config(
            text="No results." if self._wl_page == 1 else "No more results.")

    def _wl_on_search_error(self, exc: Exception, token: object) -> None:
        if not self._wl_search_alive(token):
            return
        self._wl_search_btn.config(state="normal")
        self._wl_prev_btn.config(state="normal" if self._wl_page > 1 else "disabled")
        self._wl_status_lbl.config(text=f"Search failed: {exc}", foreground="#c0392b")

    def _wl_on_search_complete(self, image_count: int, token: object) -> None:
        if not self._wl_search_alive(token):
            return
        self._wl_next_btn.config(state="normal")
        if image_count:
            self._wl_status_lbl.config(text="Click a picture to see it large on the "
                                            "right; double-click to use it.")
        elif getattr(self, "_wl_filters", {}).get("gifs"):
            self._wl_status_lbl.config(text="No GIFs found in the matching posts — try Next, "
                                            "or turn off GIFs only.")
        else:
            self._wl_status_lbl.config(text="No images found in the matching posts.")

    def _wl_add_post_block(self, post_title: str, items: list, post_url: str,
                            token: object, mature: bool = False) -> None:
        """Render one matching post as a title header followed by its
        thumbnails, wrapped to the width. Grouping by post makes it obvious
        which pictures come from the same article. Up to
        _WL_STRIP_CANDIDATES images are previewed and the first
        _WL_MAX_IMAGES_PER_POST that pass the filters are shown (see
        _wl_layout_block); "All N images" shows the rest of the post's
        already-fetched gallery right there, with no extra page request."""
        if not self._wl_search_alive(token):
            return
        header = ttk.Frame(self._wl_results_frame)
        site = web_lookup.site_name(post_url)
        tk.Label(header, text=site, bg=self._WL_SITE_COLORS.get(site, "#555555"), fg="white",
                 padx=5, font=("TkDefaultFont", 8, "bold")).pack(side="left", padx=(0, 6))
        if mature:
            # Explicit (porn) sources are labelled as such.
            tk.Label(header, text="🔞 MATURE", bg="#c0392b", fg="white", padx=4,
                     font=("TkDefaultFont", 8, "bold")).pack(side="left", padx=(0, 6))
        header_label = ttk.Label(header, text=post_title, wraplength=760, justify="left",
                                 font=("TkDefaultFont", 9, "bold"))
        header_label.pack(side="left")
        similar = web_lookup.similar_query(post_title)
        if similar:
            ttk.Button(header, text="More like this", style="Small.TButton",
                       command=lambda q=similar: self._wl_search_for(q)).pack(
                side="left", padx=(8, 0))
        strip = ttk.Frame(self._wl_results_frame)
        block = {"title": post_title, "header": header, "header_label": header_label,
                 "strip": strip, "cells": [], "items": items, "post_url": post_url,
                 "more": None, "expanded": False, "token": token, "site": site}
        self._wl_blocks.append(block)
        self._wl_update_sites_row()
        for item in items[:_WL_STRIP_CANDIDATES]:
            self._wl_add_cell(block, item)
        if len(items) > _WL_MAX_IMAGES_PER_POST:
            block["more"] = ttk.Button(strip, text=f"All {len(items)} images…",
                                       style="Small.TButton",
                                       command=lambda b=block: self._wl_toggle_block(b))
        self._wl_layout_block(block)

    def _wl_add_cell(self, block: dict, item: dict) -> None:
        post_url, title, token = block["post_url"], block["title"], block["token"]
        btn = tk.Button(block["strip"], text="…", width=12, height=6, relief="flat", bd=2,
                        bg=self._wl_cell_bg(), cursor="hand2")
        hover_ring(btn, self._hover_color, self._wl_cell_bg,
                   skip=lambda b=btn: str(b.cget("relief")) == "solid")
        btn.config(command=lambda u=item["url"], b=btn: self._wl_preview(u, post_url, title, b))
        btn.bind("<Double-Button-1>", lambda _e, u=item["url"], b=btn:
                 self._wl_preview(u, post_url, title, b, use=True))
        cell = {"btn": btn, "faces": None, "text": None, "loaded": False}
        block["cells"].append(cell)
        self._wl_image_buttons.append(btn)
        fut = _WL_PREVIEW_POOL.submit(self._wl_make_preview, item)
        fut.add_done_callback(
            lambda f, c=cell, b=block: self.root.after(
                0, lambda: self._wl_on_preview(f, c, b, token)))

    def _wl_toggle_block(self, block: dict) -> None:
        """All N images / Fewer: show the post's whole gallery in place."""
        block["expanded"] = not block["expanded"]
        if block["expanded"] and len(block["cells"]) < len(block["items"]):
            for item in block["items"][len(block["cells"]):]:
                self._wl_add_cell(block, item)
        block["more"].config(text="Fewer" if block["expanded"]
                             else f"All {len(block['items'])} images…")
        self._wl_layout_block(block)

    @staticmethod
    def _wl_make_preview(item: dict) -> tuple:
        """Pool job: (PIL thumbnail, face count or None, has text or None,
        already used in a saved caption)."""
        img, faces, text = web_lookup.load_preview(item)
        try:
            used = used_media.is_used(item["url"], img)
        except Exception:
            used = False
        if item["gif"]:
            img = _wl_badge_gif(img)
        if used:
            img = _wl_badge_used(img)
        return img, faces, text, used

    def _wl_on_preview(self, fut, cell: dict, block: dict, token: object) -> None:
        if not self._wl_search_alive(token) or not cell["btn"].winfo_exists():
            return
        try:
            img, faces, text, used = fut.result()
        except Exception:
            cell["loaded"] = True
            cell["faces"] = -1  # failed to load: never shown
            self._wl_layout_block(block)
            return
        photo = ImageTk.PhotoImage(img)
        self._wl_apply_thumb(photo, cell["btn"])
        cell["loaded"] = True
        cell["faces"] = faces
        cell["text"] = text
        cell["used"] = used
        self._wl_layout_block(block)

    def _wl_cell_visible(self, cell: dict) -> bool:
        if cell["faces"] == -1:
            return False
        if not cell["loaded"]:
            return True
        if self._wl_hide_used_var.get() and cell.get("used"):
            return False
        if self._wl_notext_var.get() and cell.get("text"):
            return False
        if self._wl_single_var.get() and cell["faces"] is not None:
            return cell["faces"] == 1
        return True

    def _wl_hidden_note(self, cells: list) -> str:
        """Why some loaded pictures are hidden, e.g. "3 with text, 2 not a
        single person, 1 already used" ("" if none are)."""
        texted = single = used = 0
        for c in cells:
            if not c["loaded"] or c["faces"] == -1 or self._wl_cell_visible(c):
                continue
            if self._wl_hide_used_var.get() and c.get("used"):
                used += 1
            elif self._wl_notext_var.get() and c.get("text"):
                texted += 1
            else:
                single += 1
        parts = ([f"{texted} with text"] if texted else []) + (
            [f"{single} not a single person"] if single else []) + (
            [f"{used} already used"] if used else [])
        total = texted + single + used
        return f"{total} hidden ({', '.join(parts)})" if parts else ""

    def _wl_layout_block(self, block: dict) -> None:
        """(Re)lay out a post's pictures: the first _WL_MAX_IMAGES_PER_POST
        that pass the filters (all of them once expanded), in gallery order,
        wrapped to the results' width; hide the whole post once every
        candidate has loaded and none pass."""
        if not block["strip"].winfo_exists():
            return
        site_pick = self._wl_site_var.get()
        if site_pick != "All" and block.get("site") != site_pick:
            block["header"].pack_forget()
            block["strip"].pack_forget()
            return
        visible = [c for c in block["cells"] if self._wl_cell_visible(c)]
        shown = visible if block.get("expanded") else visible[:_WL_MAX_IMAGES_PER_POST]
        for c in block["cells"]:
            c["btn"].pack_forget()
        if block["more"] is not None:
            block["more"].pack_forget()
        for row in block.get("rows", []):
            row.destroy()
        block["rows"] = []
        widgets = [c["btn"] for c in shown]
        if block["more"] is not None and (block.get("expanded")
                                          or len(block["items"]) > len(shown)):
            widgets.append(block["more"])
        avail = max(150, self._wl_results_canvas.winfo_width() - 12)
        row, used = None, 0
        for w in widgets:
            need = w.winfo_reqwidth() + 6
            if row is None or (used + need > avail and used):
                row = ttk.Frame(block["strip"])
                row.pack(side="top", anchor="w", pady=(0, 4))
                block["rows"].append(row)
                used = 0
            w.pack(in_=row, side="left", padx=(0, 6), anchor="center")
            w.lift()                     # above the row frame made after it
            used += need

        note = self._wl_hidden_note(block["cells"])
        title = block["title"]
        if note:
            title += f"   ·  {note}"
        block["header_label"].config(text=title)
        all_loaded = all(c["loaded"] for c in block["cells"])
        if all_loaded and not visible:
            block["header"].pack_forget()
            block["strip"].pack_forget()
        elif not block["header"].winfo_manager():
            block["header"].pack(side="top", anchor="w", pady=(10, 4))
            block["strip"].pack(side="top", anchor="w", pady=(0, 4))

    def _wl_apply_filter_all(self) -> None:
        blocks = getattr(self, "_wl_blocks", [])
        # Unpack every post first so they're packed back in their order.
        for block in blocks:
            if block["header"].winfo_exists():
                block["header"].pack_forget()
                block["strip"].pack_forget()
        for block in blocks:
            self._wl_layout_block(block)

    def _wl_apply_thumb(self, photo: ImageTk.PhotoImage, button: tk.Button) -> None:
        if not button.winfo_exists():
            return
        # width/height were set in character units for the "…" text
        # placeholder — once an image replaces the text, Tk reinterprets
        # those same numbers as pixels, clipping the button to ~18x12px
        # regardless of the image's real size. Resetting both to 0 lets it
        # auto-size to the actual (now much larger) thumbnail instead.
        button.config(image=photo, text="", width=0, height=0)
        self._wl_thumbs.append(photo)  # keep alive — Button only holds a weak ref

    def _export_fps(self) -> float:
        """FPS to use when encoding an MP4 — the source video's fps if known,
        otherwise derived from the average GIF frame duration."""
        if self._video_fps:
            return self._video_fps
        if self._durations and any(self._durations):
            avg_ms = sum(self._durations) / len(self._durations)
            if avg_ms > 0:
                return 1000.0 / avg_ms
        return 10.0

    def _run_export_in_console(self, output_path: str, as_mp4: bool, params: dict,
                                gif_colors: Optional[int], on_success, on_error) -> None:
        """Spawn a detached `--export-worker` subprocess (its own console
        window) to stream the GIF/MP4 export, instead of doing it on the Tk
        main thread — a large export used to block the main loop long enough
        for Windows to mark the window "Not Responding". The console closes
        on its own when the export finishes; on_success()/on_error() (no
        args) are invoked on the main thread once the subprocess exits."""
        total = self._deferred_total_frames if self._deferred_path else len(self._frames)
        fps = self._export_fps()
        # Per-frame GIF durations are passed when already loaded in memory.
        # Deferred (never-fully-loaded) GIF sources send None and the worker
        # reads the timing from the file itself; MP4 sources are timed by fps.
        durations = (list(self._durations)
                     if (not self._deferred_path and not as_mp4) else None)

        job = {
            "source_path": self._source_path,
            "kind": "mp4" if self._is_video else "gif",
            "output_path": output_path,
            "as_mp4": as_mp4,
            "params": params,
            "fps": fps,
            "total_frames": total,
            "durations": durations,
            "gif_colors": gif_colors,
            "trim": list(self._trim_range()),
            "speed": self._speed(),
            "frame_step": self._frame_step(),
            # Generated animations have smooth gradients (crossfades), which
            # need dithering in the GIF; real GIF sources are dithered already.
            "dither": self._is_video or getattr(self, "_source_generated", False),
        }
        job_file = tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False, encoding="utf-8")
        json.dump(job, job_file)
        job_file.close()

        if getattr(sys, "frozen", False):
            # Frozen: sys.executable is CaptionCreator.exe itself, not
            # python.exe — there's no separate .py script to pass. Re-invoke
            # the exe with --export-worker; the __main__ dispatch below
            # handles this the same way whether frozen or not.
            argv = [sys.executable, "--export-worker", job_file.name]
        else:
            argv = [sys.executable, os.path.abspath(__file__), "--export-worker", job_file.name]

        proc = subprocess.Popen(argv, creationflags=subprocess.CREATE_NEW_CONSOLE)

        def _wait() -> None:
            rc = proc.wait()
            try:
                os.unlink(job_file.name)
            except OSError:
                pass
            self.root.after(0, on_success if rc == 0 else on_error)

        threading.Thread(target=_wait, daemon=True).start()

    def _save(self) -> None:
        if not self._cache:
            messagebox.showwarning("Nothing to save", "Open an image, GIF, or video first.")
            return
        if getattr(self, "_export_in_progress", False):
            messagebox.showinfo("Export Running",
                                 "An export is already in progress — check its console window.")
            return

        site = self._site_var.get()
        if self._is_anim:
            est = self._last_estimate
            gif_limit = self._site_limit("gif")
            if (not self._is_video and est and est[0] and gif_limit and est[0] > gif_limit
                    and self._estimate_kind(est[1]) == "gif"):
                choice = messagebox.askyesnocancel(
                    "Over the size limit",
                    f"This GIF will be about {_human_size(est[0])}, over {site}'s "
                    f"{_limit_label(gif_limit)} GIF limit.\n\nFind settings that fit first? "
                    "(Yes = fit it, then press Save again · No = save it as it is)")
                if choice is None:
                    return
                if choice:
                    self._fit_to_da_limit()
                    return
            if self._is_video:
                default_ext = ".mp4"
                filetypes = [("MP4 Video", "*.mp4"), ("Animated GIF", "*.gif")]
            else:
                default_ext = ".gif"
                filetypes = [("Animated GIF", "*.gif"), ("MP4 Video", "*.mp4")]
            path = filedialog.asksaveasfilename(
                defaultextension=default_ext, filetypes=filetypes,
                initialfile=self._default_save_name())
            if not path or not self._title_repeat_ok(path):
                return

            params = self._collect_render_params()
            if params is None:
                return
            gif_colors = _resolve_gif_colors(self._gather_raw_params() or {})

            # Exported by a detached console subprocess (see
            # _run_export_in_console) instead of building the full source and
            # composited frame lists first on the Tk thread.
            self._build_cancel.set()
            if self._refresh_job:
                self.root.after_cancel(self._refresh_job)
                self._refresh_job = None
            base_status = self._status.cget("text").replace(" [Rendering…]", "")
            self._status.config(text=base_status + " [Exporting in console window…]")
            self._export_in_progress = True

            def _on_success() -> None:
                self._export_in_progress = False
                self._status.config(text=base_status)
                log.info("FILE_SAVE  %s", os.path.basename(path))
                self._record_used(path)
                self._archive_saved_title(path)
                msg = path + self._write_story_file(path)
                kind = "video" if path.lower().endswith(".mp4") else "gif"
                over_msg = _over_site_limit_msg(os.path.getsize(path), site, kind)
                if over_msg:
                    msg += f"\n\n⚠ {over_msg}"
                self._toast_saved(path, msg, warn=bool(over_msg))

            def _on_error() -> None:
                self._export_in_progress = False
                self._status.config(text=base_status)
                log.error("SAVE_RENDER_ERROR — see console window / crash log")
                # A failed streaming export leaves a truncated file at the
                # destination path rather than a separate temp file — remove it
                # so a partial/corrupt file isn't left where a good one was expected.
                try:
                    os.unlink(path)
                except OSError:
                    pass
                messagebox.showerror(
                    "Render Error",
                    "The export didn't finish — either it failed or its console "
                    "window was closed before it was done.\n\nIf it failed, the "
                    "details are in caption_creator_crash.log.")

            self._run_export_in_console(path, path.lower().endswith(".mp4"),
                                         params, gif_colors, _on_success, _on_error)
            return

        path = filedialog.asksaveasfilename(
            defaultextension=".png", initialfile=self._default_save_name(),
            filetypes=[("PNG", "*.png"), ("JPEG", "*.jpg"), ("WebP", "*.webp"), ("BMP", "*.bmp")],
        )
        if not path or not self._title_repeat_ok(path):
            return
        limits = _SITE_LIMITS.get(site, {})
        try:
            notes = _save_still(self._cache[0], path, limits.get("image"), limits.get("max_side"))
        except (OSError, ValueError) as e:
            messagebox.showerror("Save", f"Couldn't save the image:\n{e}")
            return

        log.info("FILE_SAVE  %s", os.path.basename(path))
        self._record_used(path)
        self._archive_saved_title(path)
        msg = path
        if notes:
            msg += f"\n\nTo fit {site}'s limits: " + ", ".join(notes) + "."
        msg += self._write_story_file(path)
        over_msg = _over_site_limit_msg(os.path.getsize(path), site, "image")
        if over_msg:
            msg += f"\n\n⚠ {over_msg}"
        self._toast_saved(path, msg, warn=bool(over_msg))

    # ------------------------------------------------------------------
    # Batch — a folder of pictures, each captioned and saved in turn, in
    # the current format; with a series name, numbered parts.
    # ------------------------------------------------------------------
    _BATCH_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")

    def _batch_dialog(self) -> None:
        if getattr(self, "_batch", None):
            self._toast("Batch", "A batch is already running.")
            return
        last = recent_store.get_setting("batch", {}) or {}
        dlg = tk.Toplevel(self.root)
        dlg.title("Batch: caption a folder")
        dlg.transient(self.root)
        dlg.resizable(False, False)
        body = ttk.Frame(dlg, padding=14)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        ttk.Label(body, text="Each picture in the folder is opened, captioned and saved in the\n"
                             f"current format ({self._format_var.get()}), one after another.",
                  ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))
        src_var = tk.StringVar(value=last.get("folder", ""))
        out_var = tk.StringVar(value=last.get("out", ""))

        def _browse(var: tk.StringVar, title: str) -> None:
            d = filedialog.askdirectory(parent=dlg, title=title,
                                        initialdir=var.get() or src_var.get() or None)
            if d:
                var.set(d)
                if var is src_var and not out_var.get():
                    out_var.set(os.path.join(d, "captioned"))
        for r, (label, var, title) in enumerate((
                ("Pictures folder:", src_var, "Folder of pictures to caption"),
                ("Save into:", out_var, "Folder for the captioned pictures")), start=1):
            ttk.Label(body, text=label).grid(row=r, column=0, sticky="w", pady=3)
            ttk.Entry(body, textvariable=var, width=46).grid(row=r, column=1, sticky="ew",
                                                             padx=6, pady=3)
            ttk.Button(body, text="Browse…", style="Small.TButton",
                       command=lambda v=var, t=title: _browse(v, t)).grid(row=r, column=2)
        series_var = tk.StringVar(value=last.get("series", ""))
        part_var = tk.IntVar(value=int(last.get("part", 1)))
        ttk.Label(body, text="Series name:").grid(row=3, column=0, sticky="w", pady=3)
        srow = ttk.Frame(body)
        srow.grid(row=3, column=1, columnspan=2, sticky="ew", padx=6)
        tooltip(ttk.Entry(srow, textvariable=series_var, width=30),
                "Optional: files (and the header title) become \"Name Part 1\", \"Part 2\"…"
                ).pack(side="left", fill="x", expand=True)
        ttk.Label(srow, text="  first part:").pack(side="left")
        ttk.Spinbox(srow, from_=1, to=999, textvariable=part_var, width=5).pack(side="left")

        mode_var = tk.StringVar(value=last.get("mode", "ai"))
        ttk.Label(body, text="Captions:").grid(row=4, column=0, sticky="nw", pady=(8, 3))
        modes = ttk.Frame(body)
        modes.grid(row=4, column=1, columnspan=2, sticky="w", padx=6, pady=(8, 3))
        ttk.Radiobutton(modes, text="Write each with AI to fit its picture",
                        value="ai", variable=mode_var).pack(anchor="w")
        ttk.Radiobutton(modes, text="Use the current caption for all of them",
                        value="same", variable=mode_var).pack(anchor="w")
        prompt_var = tk.StringVar(value=last.get("prompt") or self._ONE_STEP_PROMPT)
        length_var = tk.StringVar(value=last.get("length") or "Short (~150 words)")
        arow = ttk.Frame(body)
        arow.grid(row=5, column=1, columnspan=2, sticky="ew", padx=6)
        ttk.Label(arow, text="Prompt:").grid(row=0, column=0, sticky="w")
        ttk.Entry(arow, textvariable=prompt_var, width=44).grid(row=0, column=1, sticky="ew",
                                                                padx=(6, 0))
        ttk.Label(arow, text="Length:").grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Combobox(arow, textvariable=length_var, values=list(ai_writer.LENGTHS),
                     state="readonly", width=24).grid(row=1, column=1, sticky="w",
                                                      padx=(6, 0), pady=(4, 0))
        skip_var = tk.BooleanVar(value=last.get("skip_used", True))
        ttk.Checkbutton(body, text="Skip pictures already used in a saved caption",
                        variable=skip_var).grid(row=6, column=0, columnspan=3, sticky="w",
                                                pady=(8, 0))
        status = ttk.Label(body, text="", foreground="#c0392b", wraplength=480)
        status.grid(row=7, column=0, columnspan=3, sticky="w", pady=(6, 0))
        btns = ttk.Frame(body)
        btns.grid(row=8, column=0, columnspan=3, sticky="e", pady=(10, 0))

        def _start() -> None:
            folder, out = src_var.get().strip(), out_var.get().strip()
            if not os.path.isdir(folder):
                status.config(text="Choose the folder of pictures.")
                return
            files = sorted(f for f in os.listdir(folder)
                           if f.lower().endswith(self._BATCH_EXTS))
            if not files:
                status.config(text="No pictures (PNG, JPG, WebP, BMP) in that folder.")
                return
            out = out or os.path.join(folder, "captioned")
            settings = None
            if mode_var.get() == "ai":
                settings = ai_writer.load_settings()
                if not settings.get("model") or not settings.get("vision_model"):
                    status.config(text="Writing to fit each picture needs the AI writer and a "
                                       "picture model — choose them under Settings → AI "
                                       "writer, or use the current caption for all.")
                    return
            elif not self._get_caption_text().strip() and not self._frames:
                status.config(text="Write the caption to use first.")
                return
            opts = {"folder": folder, "out": out, "series": series_var.get().strip(),
                    "part": max(1, int(part_var.get() or 1)), "mode": mode_var.get(),
                    "prompt": prompt_var.get().strip() or self._ONE_STEP_PROMPT,
                    "length": length_var.get(), "skip_used": skip_var.get()}
            recent_store.set_setting("batch", opts)
            dlg.destroy()
            self._batch_start(opts, [os.path.join(folder, f) for f in files], settings)
        ttk.Button(btns, text="Cancel", command=dlg.destroy).pack(side="right")
        ttk.Button(btns, text="Start", style="Accent.TButton", command=_start).pack(
            side="right", padx=(0, 6))
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        dlg.update_idletasks()
        dlg.geometry(f"+{self.root.winfo_rootx() + 80}+{self.root.winfo_rooty() + 60}")

    def _batch_start(self, opts: dict, files: list, settings: Optional[dict]) -> None:
        os.makedirs(opts["out"], exist_ok=True)
        caption = self._get_caption_text() if opts["mode"] == "same" else ""
        b = self._batch = {"opts": opts, "files": list(files), "i": -1, "saved": [],
                           "skipped": 0, "failed": [], "cancel": threading.Event(),
                           "settings": settings, "caption": caption,
                           "part": opts["part"]}
        # A small progress window with Stop.
        win = b["win"] = tk.Toplevel(self.root)
        win.title("Batch")
        win.transient(self.root)
        win.resizable(False, False)
        f = ttk.Frame(win, padding=14)
        f.pack(fill="both", expand=True)
        b["label"] = ttk.Label(f, text="Starting…", width=56)
        b["label"].pack(anchor="w")
        b["bar"] = ttk.Progressbar(f, maximum=len(files), length=420, mode="determinate")
        b["bar"].pack(fill="x", pady=(8, 8))
        ttk.Button(f, text="Stop", command=b["cancel"].set).pack(anchor="e")
        win.protocol("WM_DELETE_WINDOW", b["cancel"].set)
        win.update_idletasks()
        win.geometry(f"+{self.root.winfo_rootx() + self.root.winfo_width() - 500}"
                     f"+{self.root.winfo_rooty() + 70}")
        self._view_var.set("builder")
        self._apply_view()
        self._batch_next()

    def _batch_say(self, text: str) -> None:
        b = self._batch
        if b and b["win"].winfo_exists():
            b["label"].config(text=text)

    def _batch_next(self) -> None:
        b = self._batch
        if not b:
            return
        b["i"] += 1
        if b["cancel"].is_set() or b["i"] >= len(b["files"]):
            self._batch_finish()
            return
        b["bar"].config(value=b["i"])
        path = b["files"][b["i"]]
        name = os.path.basename(path)
        n, total = b["i"] + 1, len(b["files"])
        try:
            if b["opts"]["skip_used"]:
                with Image.open(path) as im:
                    if used_media.is_used(img=im.convert("RGB")):
                        b["skipped"] += 1
                        self.root.after(10, self._batch_next)
                        return
            self._load_source(path)
        except Exception as e:
            log.info("BATCH_OPEN_ERROR  %s  %s", name, e)
            b["failed"].append(f"{name} (couldn't open)")
            self.root.after(10, self._batch_next)
            return
        if not self._frames:
            b["failed"].append(f"{name} (couldn't open)")
            self.root.after(10, self._batch_next)
            return
        if b["opts"]["series"]:
            self._set_series({"name": b["opts"]["series"], "part": b["part"],
                              "template": _SERIES_TEMPLATE, "title_in_header": True})
        if b["opts"]["mode"] == "same":
            self._batch_set_caption(b["caption"])
            return
        self._batch_say(f"{n} of {total}: {name} — the picture model is looking at it…")
        frame = self._frames[0]
        settings, cancel = b["settings"], b["cancel"]
        prompt = b["opts"]["prompt"]
        words = ai_writer.LENGTHS.get(b["opts"]["length"], 150)

        def _work() -> None:
            story, err = "", None
            try:
                picture = ai_writer.describe_image(frame, settings, cancel)
                self.root.after(0, lambda: self._batch_say(
                    f"{n} of {total}: {name} — writing the caption…"))
                story = "".join(ai_writer.stream_story(prompt, words, settings, cancel,
                                                       picture=picture)).strip()
            except Exception as e:     # refused, garbled, server down…
                err = str(e) or type(e).__name__
                log.info("BATCH_WRITE_ERROR  %s  %s", name, err)

            def _done() -> None:
                if not self._batch:
                    return
                if cancel.is_set():
                    self._batch_finish()
                elif err or not story:
                    b["failed"].append(f"{name} ({(err or 'no story')[:80]})")
                    self.root.after(10, self._batch_next)
                else:
                    self._batch_set_caption(story)
            self.root.after(0, _done)
        threading.Thread(target=_work, daemon=True).start()

    def _batch_set_caption(self, text: str) -> None:
        b = self._batch
        box = self._text_box
        box.delete("1.0", "end")
        box.insert("1.0", text)
        if self._view_var.get() == "editor":
            self._sync_caption_to_editor()
        self._cache = []
        self._safe_refresh(debounce_ms=0)
        b["waited"] = 0
        self.root.after(200, self._batch_save_when_ready)

    def _batch_save_when_ready(self) -> None:
        """Save once the preview (the full-size still) has been rendered."""
        b = self._batch
        if not b:
            return
        busy = self._preview_running or not self._cache
        if busy and b["waited"] < 600:            # up to a minute
            b["waited"] += 1
            self.root.after(100, self._batch_save_when_ready)
            return
        path = b["files"][b["i"]]
        name = os.path.basename(path)
        if not self._cache:
            b["failed"].append(f"{name} (didn't render)")
            self.root.after(10, self._batch_next)
            return
        if b["opts"]["series"]:
            base = _safe_filename(_series_title(self._series))
            b["part"] += 1
        else:
            base = os.path.splitext(name)[0] + " (caption)"
        out = os.path.join(b["opts"]["out"], base + ".png")
        k = 2
        while os.path.exists(out):
            out = os.path.join(b["opts"]["out"], f"{base} ({k}).png")
            k += 1
        site = self._site_var.get()
        limits = _SITE_LIMITS.get(site, {})
        try:
            _save_still(self._cache[0], out, limits.get("image"), limits.get("max_side"))
            with open(os.path.splitext(out)[0] + ".txt", "w", encoding="utf-8") as fh:
                fh.write(self._get_caption_text().strip() + "\n")
        except (OSError, ValueError) as e:
            b["failed"].append(f"{name} (couldn't save: {e})")
        else:
            b["saved"].append(out)
            log.info("BATCH_SAVE  %s", os.path.basename(out))
            self._record_used(out)
            self._archive_saved_title(out)
        self.root.after(10, self._batch_next)

    def _batch_finish(self) -> None:
        b, self._batch = self._batch, None
        if not b:
            return
        if b["win"].winfo_exists():
            b["win"].destroy()
        if b["opts"]["series"] and b["saved"]:
            last = dict(self._series or {})
            last["part"] = b["part"]
            recent_store.set_setting("last_series", last)
        stopped = b["cancel"].is_set()
        parts = [f"{len(b['saved'])} saved"]
        if b["skipped"]:
            parts.append(f"{b['skipped']} skipped (already used)")
        if b["failed"]:
            parts.append(f"{len(b['failed'])} not done")
        msg = ", ".join(parts) + "."
        if b["failed"]:
            msg += "\n" + "\n".join("• " + f for f in b["failed"][:6])
        if b["saved"]:
            self._toast_saved(b["saved"][-1], ("Stopped — " if stopped else "") + msg,
                              warn=bool(b["failed"]))
        else:
            self._toast("Batch " + ("stopped" if stopped else "done"), msg, ms=6000)

    def _hover_color(self) -> str:
        """The ring color for a picture under the mouse: the theme's
        accent, softened toward the background."""
        acc = themes.accent(self._theme_name)["accent"]
        bg = self.root.cget("bg")
        try:
            a = [v / 257 for v in self.root.winfo_rgb(acc)]
            b = [v / 257 for v in self.root.winfo_rgb(bg)]
        except tk.TclError:
            return acc
        return "#%02x%02x%02x" % tuple(int(x + (y - x) * 0.45) for x, y in zip(a, b))

    def _is_busy(self) -> bool:
        if getattr(self, "_export_in_progress", False) or self._ai_edit_cancel is not None:
            return True
        if getattr(self, "_batch", None):
            return True
        if (getattr(self, "_writer_state", None) or {}).get("cancel") is not None:
            return True
        if (getattr(self, "_ai_art_state", None) or {}).get("cancel") is not None:
            return True
        lbl = getattr(self, "_wl_status_lbl", None)
        return bool(lbl is not None and lbl.winfo_exists() and "…" in lbl.cget("text")
                    and not lbl.cget("text").startswith(("Click", "Write")))

    def _busy_poll(self) -> None:
        try:
            self._busy_update()
        except Exception:
            log.exception("BUSY_BAR_ERROR")
        finally:
            self.root.after(300, self._busy_poll)

    def _busy_update(self) -> None:
        try:
            on = self._is_busy()
        except tk.TclError:
            on = False
        if on != self._busy_on:
            self._busy_on = on
            if on:
                self._busy_bar.set_colors(self.root.cget("bg"),
                                          themes.accent(self._theme_name)["accent"])
                self._busy_bar.place(in_=self._toolbar, relx=0, rely=1.0, relwidth=1.0,
                                     height=3, anchor="sw")
                tk.Misc.lift(self._busy_bar)     # (Canvas.lift raises canvas items)
                self._busy_bar.start()
            else:
                self._busy_bar.stop()
                self._busy_bar.place_forget()

    def _fade_in_view(self) -> None:
        """Switching views: a quick fade back from slightly see-through, so
        the change doesn't snap. (Skipped if the window is already see-
        through for another reason.)"""
        try:
            if float(self.root.attributes("-alpha")) < 0.99:
                return
        except (tk.TclError, ValueError):
            return
        steps = (0.86, 0.92, 0.97, 1.0)

        def _step(i: int = 0) -> None:
            try:
                self.root.attributes("-alpha", steps[i])
            except tk.TclError:
                return
            if i + 1 < len(steps):
                self.root.after(22, lambda: _step(i + 1))
        _step()

    def _toast(self, title: str, text: str = "", kind: str = "info", ms: Optional[int] = None,
               action=None) -> None:
        """A note that slides in at the bottom-right and fades away (see
        ui_widgets.Toast) — for news that doesn't need a click: saved,
        or "open a picture first"."""
        pal = themes.get_palettes().get(self._theme_name) or {}
        colors = {"panel": pal.get("panel", "#ffffff"), "fg": pal.get("fg", "#1a1a1a"),
                  "muted": pal.get("muted_fg", "#6b6b6b"),
                  "border": pal.get("border", "#c8c8c8"),
                  "accent": themes.accent(self._theme_name)["accent"]}
        if ms is None:
            ms = 3500 + 25 * len(text) if kind == "info" else 9000
        Toast(self.root, title, text, colors=colors, kind=kind, ms=min(ms, 12000),
              action=action)

    def _toast_saved(self, path: str, text: str, warn: bool = False,
                     title: str = "Saved") -> None:
        def _show() -> None:
            try:
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            except OSError:
                pass
        self._toast(("⚠ " if warn else "✓ ") + title, text, kind="warn" if warn else "info",
                    action=("Show in folder", _show))

    def _default_save_name(self) -> str:
        """The file name Save suggests: the series part, else the title this
        caption was last saved or sent under."""
        title = getattr(self, "_story_title", "")
        return self._series_filename("") or (_safe_filename(title) if title else "")

    def _title_repeat_ok(self, title_or_path: str, parent: Optional[tk.Misc] = None) -> bool:
        """Check a story title (or a file path, whose name is the title)
        against the title archive. True when it's new, or when the user
        chooses to use it anyway. This caption's own earlier save of the
        same file doesn't count."""
        is_path = os.sep in title_or_path or "/" in title_or_path
        title = (os.path.splitext(os.path.basename(title_or_path))[0] if is_path
                 else title_or_path).strip()
        own = os.path.normcase(os.path.abspath(title_or_path)) if is_path else None
        matches = [m for m in title_archive.find(title)
                   if not (own and m.get("url") and
                           os.path.normcase(os.path.abspath(m["url"])) == own)]
        if not matches:
            return True
        return messagebox.askyesno(
            "Title already used",
            f"\u201c{title}\u201d repeats a story title you've used:\n\n"
            + _title_matches_text(matches)
            + "\n\nUse it anyway? (No = go back and pick another title)",
            icon="warning", parent=parent or self.root)

    def _archive_saved_title(self, path: str) -> None:
        """Add a saved caption's title (its file name) to the title archive,
        unless turned off in File → Title Archive."""
        title = os.path.splitext(os.path.basename(path))[0].strip()
        self._story_title = title
        if title and recent_store.get_setting("title_archive_on_save", True):
            title_archive.add(title, url=os.path.abspath(path), source="Saved")

    def _record_used(self, output: str) -> None:
        """Log the current picture as used (Find Online's "Hide used"):
        its source URL when it came from Find Online, and its fingerprint
        either way, so a picture opened from disk counts too."""
        frame = self._frames[0] if self._frames else None
        url = self._image_file_url or self._image_source_url
        if frame is None and not url:
            return
        found_on = self._image_source_url or self._source_path or ""
        title = os.path.splitext(os.path.basename(output))[0]

        def _work() -> None:
            try:
                used_media.record(url, frame, found_on=found_on, title=title,
                                  output_file=output)
            except Exception:
                log.exception("USED_MEDIA_RECORD_ERROR")
        threading.Thread(target=_work, daemon=True).start()

    def _write_story_file(self, path: str) -> str:
        """Long story mode: save the full story beside the export (for the
        description when posting by hand). Returns a line for the Saved
        message."""
        if not self._story_mode_var.get():
            return ""
        story = self._get_caption_text().strip()
        if not story:
            return ""
        txt = os.path.splitext(path)[0] + " - story.txt"
        try:
            with open(txt, "w", encoding="utf-8") as fh:
                fh.write(story + "\n")
        except OSError as e:
            return f"\n\nCouldn't save the story text: {e}"
        return f"\n\nFull story saved for the description:\n{txt}"

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------

    def _reload_formats(self) -> None:
        """Re-scan formats/ dir and refresh the dropdown."""
        self._formats = _load_formats()
        self._fmt_combo.config(values=list(self._formats.keys()))
        if self._format_var.get() not in self._formats and self._formats:
            self._format_var.set(next(iter(self._formats)))
        self._on_format_change()

    def _collect_format_dict(self, name: str, quiet: bool = False) -> Optional[dict]:
        """Build a format JSON dict from current UI state.

        Fields with no UI control (shadow, header_enabled, show_pill_presets,
        layout) are carried over unchanged from the format currently loaded,
        since editing never touches them.
        """
        base = dict(self._formats.get(self._format_var.get(), {}))
        try:
            base["name"] = name
            base["dynamic_width"] = self._dynamic_width_var.get()
            if self._dynamic_width_var.get():
                base.pop("cap_panel_size", None)
            else:
                base["cap_panel_size"] = self._width_var.get()
            base["page_bg_color"] = self._page_bg_color
            style = _PANEL_STYLES.get(self._panel_style_var.get(), "")
            if style:
                base["panel_style"] = style
                base["panel_color2"] = self._panel_color2
            else:
                base.pop("panel_style", None)
                base.pop("panel_color2", None)
            base["font_color"] = self._fc_color
            base["stroke_width"] = self._stroke_width_var.get()
            base["stroke_color"] = self._stroke_color
            base["font_family"] = self._font_var.get()
            base["bold"] = self._bold_var.get()
            base["padding"] = self._pad_var.get()
            base["auto_size"] = self._auto_size_var.get()
            base["align"] = self._align_var.get()
            base["caption_side"] = self._side_var.get()
            base["header_font"] = self._header_font_var.get()
            base["header_size"] = self._header_size_var.get()
            base["header_text"] = self._header_text_box.get("1.0", "end-1c")
            base["footer_enabled"] = self._footer_enabled.get()
            base["footer_font"] = self._footer_font_var.get()
            base["footer_size"] = self._footer_size_var.get()
            base["scale_overlays"] = self._scale_overlays_var.get()
            base["footer_text"] = self._footer_text_box.get("1.0", "end-1c")
            if base.get("layout") == "overlay":
                # The boxes' places and styles are the format's template.
                base["text_boxes"] = [dict(b) for b in self._text_boxes]
            elif self._vertical_var.get():
                base["layout"] = "vertical"
            else:
                base.pop("layout", None)
        except tk.TclError:
            if not quiet:
                messagebox.showerror("Invalid Settings",
                                      "Fix the highlighted fields before saving — "
                                      "one or more values isn't a valid number.")
            return None
        return base

    def _write_format_file(self, name: str, data: dict) -> None:
        fname = "".join("_" if c in _INVALID_FILENAME_CHARS else c for c in name).strip()
        path = os.path.join(_FORMATS_DIR, f"{fname}.json")
        os.makedirs(_FORMATS_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        log.info("FORMAT_SAVE  %s", fname)

        self._formats[name] = data
        self._fmt_combo.config(values=list(self._formats.keys()))
        self._format_var.set(name)

    def _save_format(self) -> None:
        """Overwrite the currently selected format with the current UI settings."""
        name = self._format_var.get()
        if not name:
            return
        if name in _CORE_FORMAT_NAMES:
            if not messagebox.askyesno(
                    "Overwrite Built-in Format",
                    f"'{name}' is one of the app's built-in formats.\n\n"
                    "Overwriting it only changes your local copy — it won't be "
                    "pushed or committed unless you say so. Continue?"):
                return
        data = self._collect_format_dict(name)
        if data is None:
            return
        self._write_format_file(name, data)

    def _save_format_as(self) -> None:
        """Save the current UI settings as a brand-new (personal) format."""
        name = simpledialog.askstring("Save Format As", "New format name:",
                                       parent=self.root)
        if not name:
            return
        name = name.strip()
        if not name:
            return
        if name in self._formats and not messagebox.askyesno(
                "Overwrite Format", f"A format named '{name}' already exists. Overwrite it?"):
            return
        data = self._collect_format_dict(name)
        if data is None:
            return
        self._write_format_file(name, data)

    # ------------------------------------------------------------------
    # Format gallery — every format drawn on the current picture.
    # ------------------------------------------------------------------
    _FMT_THUMB = 170

    def _format_raws(self) -> list:
        """[(format name, raw render params)] for every format, read by
        switching to each in turn; the look is then put back exactly as it
        was (the style-undo snapshot)."""
        snap = self._style_snapshot()
        orig = self._format_var.get()
        out = []
        self._style_restoring = True
        self._fmt_capture = True
        try:
            for name in list(self._formats):
                try:
                    # Each format as saved: a vertical one (cga vert) would
                    # otherwise leave the Vertical switch on for the next.
                    self._vertical_var.set(self._formats[name].get("layout") == "vertical")
                    self._format_var.set(name)
                    raw = self._gather_raw_params()
                except Exception:
                    log.exception("FORMAT_THUMB_READ  %s", name)
                    raw = None
                if raw is not None:
                    out.append((name, raw))
        finally:
            self._fmt_capture = False
            try:
                if snap is not None:
                    self._apply_project(snap, style_only=True)
                else:
                    self._format_var.set(orig)
            finally:
                self.root.after(800, lambda: setattr(self, "_style_restoring", False))
        return out

    def _show_format_gallery(self) -> None:
        if not self._frames:
            self._toast("Formats", "Open a picture first — the formats are shown on it.")
            return
        old = getattr(self, "_fmt_gallery", None)
        if old is not None and old.winfo_exists():
            old.destroy()
        c = themes.classic_colors(self._theme_name)
        acc = themes.accent(self._theme_name)
        win = self._fmt_gallery = tk.Toplevel(self.root)
        win.title("Formats")
        win.transient(self.root)
        win.configure(bg=c["bg"])
        win.bind("<Escape>", lambda _e: win.destroy())
        ttk.Label(win, text="Click a format to use it on this picture.",
                  padding=(14, 10, 14, 4)).pack(anchor="w")
        grid = tk.Frame(win, bg=c["bg"])
        grid.pack(padx=10, pady=(0, 12))
        current = self._format_var.get()
        raws = self._format_raws()
        cols = 4 if len(raws) > 6 else 3
        tiles = {}
        size = self._FMT_THUMB
        blank = ImageTk.PhotoImage(Image.new("RGB", (size, size), c["input_bg"]
                                             if str(c["input_bg"]).startswith("#") else "#333"))
        win._imgs = [blank]
        for i, (name, _raw) in enumerate(raws):
            cell = tk.Frame(grid, bg=c["bg"])
            cell.grid(row=i // cols, column=i % cols, padx=6, pady=6)
            sel = name == current
            lbl = tk.Label(cell, image=blank, bg=c["bg"], bd=2, relief="flat",
                           highlightthickness=3 if sel else 0,
                           highlightbackground=acc["accent"], highlightcolor=acc["accent"],
                           cursor="hand2", width=size, height=size, text="Drawing…",
                           compound="center", fg="#8a8a8a", font=themes.data_font(self.root))
            lbl.pack()
            ttk.Label(cell, text=name, font=themes.data_font(self.root)).pack(pady=(3, 0))

            def _pick(_e=None, name=name) -> None:
                win.destroy()
                if self._format_var.get() != name:
                    self._format_var.set(name)
                    self._toast("Format", f"Now using {name}.", ms=1800)
            lbl.bind("<Button-1>", _pick)
            if not sel:
                hover_ring(lbl, lambda: self._hover_color(), lambda: c["bg"])
            tiles[name] = lbl
        # Center over the app.
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_reqwidth()) // 2
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height()
                                              - win.winfo_reqheight()) // 2)
        win.geometry(f"+{max(0, x)}+{max(0, y)}")
        first, _last = self._trim_range()
        frame = self._frames[first] if first < len(self._frames) else self._frames[0]

        def _work() -> None:
            for name, raw in raws:
                if not win.winfo_exists():
                    return
                try:
                    kwargs, _size = _resolve_composite_kwargs(raw)
                    im = build_composite(frame, **kwargs).convert("RGB")
                    im.thumbnail((size, size), Image.LANCZOS)
                except Exception:
                    log.exception("FORMAT_THUMB  %s", name)
                    continue

                def _show(name=name, im=im) -> None:
                    if win.winfo_exists() and tiles[name].winfo_exists():
                        ph = ImageTk.PhotoImage(im)
                        win._imgs.append(ph)
                        tiles[name].config(image=ph, text="")
                self.root.after(0, _show)
        threading.Thread(target=_work, daemon=True).start()

    def _on_format_change(self) -> None:
        fmt = self._format_var.get()
        data = self._formats.get(fmt, {})

        # Colors
        fc = data.get("font_color", "#111111")
        bg = data.get("page_bg_color", "#f5f5f5")
        sc = data.get("stroke_color", "#000000")
        self._fc_color = fc
        self._fc_btn.config(bg=fc)
        self._page_bg_color = bg
        self._bg_btn.config(bg=bg)
        style = data.get("panel_style") or ""
        self._panel_style_var.set(next((k for k, v in _PANEL_STYLES.items() if v == style),
                                       "None"))
        self._panel_color2 = data.get("panel_color2", "#ffffff")
        self._bg2_btn.config(bg=self._panel_color2)
        self._stroke_color = sc
        self._stroke_btn.config(bg=sc)

        # Caption settings
        self._stroke_width_var.set(data.get("stroke_width", 0))
        self._font_var.set(data.get("font_family", "Arial"))
        self._bold_var.set(data.get("bold", False))
        self._pad_var.set(data.get("padding", 20))
        self._auto_size_var.set(data.get("auto_size", False))
        self._align_var.set(data.get("align", "center"))
        self._side_var.set(data.get("caption_side", "right"))
        # A format saved vertical turns the switch on; others keep it as is.
        if data.get("layout") == "vertical" and not self._vertical_var.get():
            self._vertical_var.set(True)   # its trace refreshes too
        self._update_chat_mode_visibility()
        self._update_overlay_mode()

        # Panel size and label
        self._dynamic_width_var.set(data.get("dynamic_width", False))
        self._width_spin.config(state="disabled" if self._dynamic_width_var.get() else "normal")
        if "cap_panel_size" in data and not self._dynamic_width_var.get():
            self._width_var.set(data["cap_panel_size"])
        self._update_orientation_ui()

        # Header
        hfont = data.get("header_font", "Arial")
        if hfont == _AARDVARK_NAME and not _check_aardvark():
            hfont = "Arial Bold"
        self._header_font_var.set(hfont)
        self._header_size_var.set(data.get("header_size", 28))
        if not self._header_text_box.get("1.0", "end-1c").strip():
            self._header_text_box.delete("1.0", "end")
            self._header_text_box.insert("1.0", data.get("header_text", ""))

        # Footer
        ffont = data.get("footer_font", "Arial")
        if ffont == _AARDVARK_NAME and not _check_aardvark():
            ffont = "Arial Bold"
        self._footer_font_var.set(ffont)
        self._footer_size_var.set(data.get("footer_size", 16))
        self._scale_overlays_var.set(data.get("scale_overlays", False))
        self._footer_enabled.set(data.get("footer_enabled", False))
        self._update_watermark_height_visibility()
        if not self._footer_text_box.get("1.0", "end-1c").strip():
            self._footer_text_box.delete("1.0", "end")
            self._footer_text_box.insert("1.0", data.get("footer_text", ""))

        # Pill presets
        if data.get("show_pill_presets", False):
            self._pill_frame.pack(fill="x", padx=8, pady=(0, 4), before=self._nb)
        else:
            self._pill_frame.pack_forget()

        self._apply_dynamic_width()
        self._safe_refresh()

    def _on_text_keyrelease(self, debounce_ms: int = 300) -> None:
        """Wait for a pause in typing before updating the preview — re-rendering
        on every keystroke (especially with Auto-fit's font-size search) is
        visibly janky for fast typists."""
        if self._preview_debounce_job:
            self.root.after_cancel(self._preview_debounce_job)
        self._preview_debounce_job = self.root.after(debounce_ms, self._safe_refresh)

    def _safe_refresh(self, debounce_ms: int = 400) -> None:
        """Validate vars, show 1-frame preview immediately, schedule full GIF rebuild."""
        self._schedule_style_snapshot()
        try:
            self._size_var.get()
            self._width_var.get()
            self._pad_var.get()
            self._stroke_width_var.get()
            self._header_size_var.get()
            self._footer_size_var.get()
        except tk.TclError:
            return

        if not self._frames:
            return

        # Cancel any pending scheduled rebuild
        if self._refresh_job:
            self.root.after_cancel(self._refresh_job)
            self._refresh_job = None

        # Immediate 1-frame preview on the main thread (fast — no GIF loop)
        self._refresh_preview()

        # For GIFs, schedule the full rebuild after the debounce window
        if self._is_anim:
            self._refresh_job = self.root.after(debounce_ms, self._rebuild_all_async)

    def _get_caption_text(self) -> str:
        """Plain-text equivalent of the caption for consumers that don't
        need chat-bubble structure (Find Online's default search query, the
        Send-to-DA description prefill)."""
        self._flush_editor()
        fmt_data = self._formats.get(self._format_var.get(), {})
        if fmt_data.get("chat_mode", False):
            return "\n".join(
                m["text"] for m in self._chat_messages if m.get("text", "").strip())
        return self._text_box.get("1.0", "end-1c")

    def _gather_raw_params(self) -> Optional[dict]:
        """Read every piece of Tk widget/variable state build_composite needs,
        as plain Python values, or None if invalid. Must run on the main
        thread — Tk widgets aren't thread-safe — but does no rendering work
        itself, so it's fast. The returned dict holds no Tk objects, so it's
        safe to hand off to a background thread for the expensive part (see
        _resolve_composite_kwargs)."""
        self._flush_editor()
        fmt = self._format_var.get()
        fmt_data = self._formats.get(fmt, {})
        header_enabled = fmt_data.get("header_enabled", False)
        chat_mode = fmt_data.get("chat_mode", False)

        if chat_mode:
            text = self._get_caption_text()
            chat_messages = [dict(m) for m in self._chat_messages if m.get("text", "").strip()]
            bubble_color = self._chat_bubble_var.get()
        else:
            text = self._text_box.get("1.0", "end-1c")
            chat_messages = None
            bubble_color = "blue"

        try:
            field_size = self._size_var.get()
            width = self._width_var.get()
            pad = self._pad_var.get()
            stroke_w = self._stroke_width_var.get()
            footer_sz = self._footer_size_var.get()
            footer_enabled = self._footer_enabled.get()
            if footer_enabled:
                wm_h = int(footer_sz * 2.0)
            elif self._wm_auto_var.get() and self._frames:
                wm_h = _auto_watermark_height(self._frames[0].size)
                if self._watermark_height_var.get() != wm_h:
                    self._updating_wm_display = True
                    try:
                        self._watermark_height_var.set(wm_h)
                    finally:
                        self._updating_wm_display = False
            else:
                wm_h = self._watermark_height_var.get()
        except tk.TclError:
            return None

        bold = self._bold_var.get()

        raw: dict = dict(
            text=text,
            chat_messages=chat_messages,
            bubble_color=bubble_color,
            field_size=field_size,
            width=width,
            pad=pad,
            stroke_w=stroke_w,
            stroke_color=self._stroke_color,
            bold=bold,
            shadow=fmt_data.get("shadow", False),
            align=self._align_var.get(),
            fmt=fmt,
            layout=self._layout(),
            caption_side=self._side_var.get(),
            auto_size=self._auto_size_var.get(),
            frame_size=self._frames[0].size if self._frames else None,
            source_is_gif=(self._is_anim and not self._is_video
                           and not getattr(self, "_source_generated", False)),
            scale_overlays=self._scale_overlays_var.get(),
            font_family=self._font_var.get(),
            page_bg=self._page_bg_color,
            panel_style=self._panel_style_spec(),
            font_color=self._fc_color,
            header_enabled=header_enabled,
        )
        if raw["layout"] == "overlay":
            raw["width"] = 0
            raw["text_boxes"] = [dict(b) for b in self._text_boxes]
        if self._censors:
            raw["censors"] = [dict(c) for c in self._censors]
        wm_text = self._wm_text_var.get().strip()
        if wm_text:
            raw.update(watermark_text=wm_text, watermark_text_color=self._wm_text_color,
                       watermark_text_font=self._wm_text_font_var.get() or "Arial")
        wm_state = (self._wm_text_var.get(), self._wm_text_font_var.get(), self._wm_text_color)
        if wm_state != getattr(self, "_wm_text_saved", None):
            self._wm_text_saved = wm_state      # remembered for next time
            for key, value in zip(("wm_text", "wm_text_font", "wm_text_color"), wm_state):
                recent_store.set_setting(key, value)

        if header_enabled:
            try:
                raw.update(
                    header_text=self._header_text_box.get("1.0", "end-1c"),
                    header_font=self._header_font_var.get(),
                    header_size=self._header_size_var.get(),
                )
            except tk.TclError:
                return None

        try:
            raw.update(
                footer_enabled=footer_enabled,
                footer_text=self._footer_text_box.get("1.0", "end-1c"),
                footer_font=self._footer_font_var.get(),
                footer_size=footer_sz,
                watermark_path=self._watermark_path,
                watermark_height=wm_h,
                output_override=self._output_override_var.get(),
                output_size_pct=self._output_pct_var.get(),
                gif_compress=self._gif_compress_var.get(),
                gif_colors=self._gif_colors_var.get(),
                markup=self._markup_var.get(),
                dialogue_color=self._dialogue_color if self._dialogue_on_var.get() else "",
                zoom=max(1.0, float(self._zoom_var.get())),
                pan_x=float(self._pan_x_var.get()),
                pan_y=float(self._pan_y_var.get()),
                watermark_pos=_WM_POS_CODE.get(self._wm_pos_var.get(), "bl"),
                watermark_opacity=max(10, min(100, int(self._wm_opacity_var.get()))) / 100,
                auto_contrast=self._auto_contrast_var.get(),
                story_mode=self._story_mode_var.get(),
                story_ending=self._story_ending,
                story_image_text=self._story_image_text,
                min_px=self._min_text_px(),
            )
        except (tk.TclError, ValueError):
            return None
        if self._ba_on_var.get() and self._before_path:
            try:
                label_size = max(0.0, float(self._ba_label_size_var.get()))
            except (tk.TclError, ValueError):
                return None
            raw.update(
                before_path=self._before_path,
                ba_layout="stacked" if self._ba_layout_var.get() == "Stacked" else "side",
                ba_labels=[self._ba_before_label_var.get(), self._ba_after_label_var.get()],
                ba_label_size=label_size,
            )
            if raw["frame_size"]:
                # Everything sized from the picture (Auto-fit, output size)
                # sees the pair as one picture.
                raw["frame_size"] = _ba_frame_size(*raw["frame_size"], raw["ba_layout"])
        if raw["auto_contrast"] and self._frames and (
                raw.get("header_enabled") or raw.get("footer_enabled")):
            raw["overlay_luma"] = self._overlay_luma(raw)

        return raw

    def _overlay_luma(self, raw: dict) -> dict:
        """_overlay_luma of the first frame as framed — measured once per
        source/framing so every frame of a GIF gets the same outline choice
        (no flicker)."""
        frame = self._frames[0]
        before = raw.get("before_path", "")
        key = (id(frame), raw["zoom"], raw["pan_x"], raw["pan_y"], before,
               raw.get("ba_layout"), _before_mtime(before))
        if self._luma_cache is None or self._luma_cache[0] != key:
            framed = _apply_zoom(frame, raw["zoom"], raw["pan_x"], raw["pan_y"], Image.BILINEAR)
            if before and key[-1] is not None:
                framed = _ba_combine(before, key[-1], framed,
                                     _ba_frame_size(*framed.size, raw["ba_layout"]),
                                     raw["ba_layout"], (0, 0, 0), Image.BILINEAR)[0]
            self._luma_cache = (key, _overlay_luma(framed))
        return self._luma_cache[1]

    def _collect_render_params(self) -> Optional[dict]:
        """Read UI state and resolve it into build_composite kwargs, all on
        the calling thread — for callers that don't need Auto-fit's search
        backgrounded (one-off actions like Save/Send-to-DA, where blocking
        briefly is fine). See _refresh_preview/_rebuild_all_async for the
        version that splits this across a background thread instead."""
        raw = self._gather_raw_params()
        if raw is None:
            return None
        kwargs, size = _resolve_composite_kwargs(raw)
        self._apply_resolved_font_size(size, raw["field_size"])
        return kwargs

    def _apply_resolved_font_size(self, size: int, field_size: int) -> None:
        """Reflect the size Auto-fit actually landed on in the Font Size
        field. Guarded so this programmatic update doesn't re-trigger the
        field's own write-trace and recurse back into a refresh. Must run
        on the main thread."""
        if size == field_size:
            return
        self._updating_size_display = True
        try:
            self._size_var.set(size)
        finally:
            self._updating_size_display = False

    def _refresh_preview(self) -> None:
        """Resolve params and build the first frame in a background thread,
        posting the result back when done, instead of blocking the main
        thread — Auto-fit's font-size search does many text-measurement
        passes, which for a large caption (a few hundred words) can take
        long enough to trip Windows' "Not Responding" state if run inline.
        Only the Tk-reading step (_gather_raw_params) runs on the main
        thread, since that part isn't thread-safe but is cheap; the actual
        search and render happen off it. A newer call supersedes any build
        still in flight.

        At most one preview worker runs at a time: requests that arrive
        while it's busy (e.g. every tick of a slider drag) collapse into a
        single pending slot that the worker picks up next, keeping only the
        latest. Spawning a thread per request instead let a dozen renders
        run at once, all fighting over the GIL, so each took several
        seconds and the preview lagged far behind the controls."""
        if not self._frames or getattr(self, "_fmt_capture", False):
            return
        self._stop_anim()

        raw = self._gather_raw_params()
        if raw is None:
            return

        self._build_cancel.set()
        self._build_cancel = threading.Event()
        first, _last = self._trim_range()
        preview_frame = self._frames[first] if first < len(self._frames) else self._frames[0]
        job = (raw, preview_frame, self._build_cancel, self._is_anim)

        txt = self._status.cget("text")
        if "[Rendering" not in txt:
            self._status.config(text=txt + " [Rendering…]")

        with self._preview_lock:
            if self._preview_running:
                self._preview_pending = job
                return
            self._preview_running = True
        threading.Thread(target=self._preview_worker, args=(job,), daemon=True).start()

    def _preview_worker(self, job: tuple) -> None:
        """Background loop for _refresh_preview — renders job, then whatever
        request queued up meanwhile, until none is pending."""
        while job is not None:
            raw, frame, cancel, is_anim = job
            if not cancel.is_set():
                self._build_preview(raw, frame, cancel, is_anim)
            with self._preview_lock:
                job, self._preview_pending = self._preview_pending, None
                if job is None:
                    self._preview_running = False

    def _build_preview(self, raw: dict, frame: Image.Image,
                       cancel: threading.Event, is_anim: bool) -> None:
        t0 = time.perf_counter()
        try:
            kwargs, size = _resolve_composite_kwargs(raw)
            first = build_composite(frame, **kwargs)
        except Exception:
            log.exception("PREVIEW_ERROR")
            return
        elapsed = time.perf_counter() - t0
        if elapsed > 0.5:
            log.warning("SLOW_PREVIEW  elapsed=%.3fs", elapsed)
        # Only worth estimating here for static images — for GIF/MP4
        # sources this is just the first frame, not the real output;
        # _rebuild_all_async supplies the real estimate for those once
        # every frame has been built.
        size_bytes = None if is_anim else _estimate_static_bytes(first)
        if not cancel.is_set():
            self.root.after(
                0, lambda r=first, s=size, sb=size_bytes:
                    self._on_preview_built(r, s, raw["field_size"], sb))

    def _on_preview_built(self, first: Image.Image, size: int, field_size: int,
                           size_bytes: Optional[int]) -> None:
        """Called on the main thread when the background single-frame
        preview build finishes."""
        self._apply_resolved_font_size(size, field_size)
        self._cache = [first]
        self._disp_cache = {}
        self._cache_complete = not self._is_anim
        self._anim_idx = 0
        txt = self._status.cget("text")
        self._status.config(text=txt.replace(" [Rendering…]", ""))
        self._update_preview_label()
        if not self._is_anim:
            self._set_size_estimate(size_bytes, "PNG")
        self._redraw()

    def _estimate_deferred_bytes(self) -> None:
        """For a still-deferred (large) source, estimate final output size
        from a small decoded-and-encoded sample rather than materializing
        every frame — full materialization is exactly what deferral exists
        to avoid. Decodes/composites only the first _SAMPLE_FRAMES frames
        straight from disk, encodes that sample with the real writer
        settings, then scales bytes-per-frame up to the true frame count.
        Runs entirely off the Tk thread; updates the label when done."""
        raw = self._gather_raw_params()
        if raw is None:
            return
        path, kind = self._deferred_path, self._deferred_kind
        first, last = self._trim_range()
        step = self._frame_step()
        total = math.ceil((last - first + 1) / step)
        as_mp4 = self._is_video
        fps = self._export_fps() * self._speed() / step
        gif_colors = _resolve_gif_colors(raw)
        sample_n = min(_DEFERRED_SIZE_SAMPLE_FRAMES, total)

        def _build() -> None:
            try:
                kwargs, _size = _resolve_composite_kwargs(raw)
                src = []
                for i, frame in enumerate(_iter_frames_from_path(path, kind)):
                    if i < first or (i - first) % step:
                        continue
                    if len(src) >= sample_n:
                        break
                    src.append(frame)
                if not src:
                    return
                sample = [build_composite(frame, **kwargs, frame_index=i * step)
                          for i, frame in enumerate(src)]
                sample_bytes = _estimate_anim_bytes(sample, as_mp4, fps, None, gif_colors)
                size_bytes = round(sample_bytes / len(sample) * total)
                gif_alt = _mp4_as_gif_bytes(src, kwargs, fps, total) if as_mp4 else None
            except Exception:
                log.exception("SIZE_ESTIMATE_ERROR  (deferred sample)")
                size_bytes = gif_alt = None
            label = ("MP4" if as_mp4 else "GIF") + ", approx"
            if gif_colors is not None:
                label += ", compressed"
            self.root.after(0, lambda sb=size_bytes, ga=gif_alt:
                            self._set_size_estimate(sb, label, ga))

        threading.Thread(target=_build, daemon=True).start()

    def _rebuild_all_async(self) -> None:
        """Build all GIF frames in a background thread; post results back to
        main thread. Auto-fit's search (via _resolve_composite_kwargs) runs
        once inside that same thread rather than on the main thread first,
        for the same reason as _refresh_preview — it can be slow for a large
        caption."""
        self._refresh_job = None
        if not self._frames or not self._is_anim:
            return
        if self._deferred_path:
            # Only a single placeholder frame is loaded — nothing meaningful to
            # rebuild yet. Rebuilding it would trivially "complete" and mark
            # _cache_complete True, which would wrongly skip materializing the
            # full source at save/send time. Full processing happens there instead.
            # The size estimate still needs to come from somewhere, though —
            # see _estimate_deferred_bytes.
            self._estimate_deferred_bytes()
            return

        raw = self._gather_raw_params()
        if raw is None:
            return

        # Signal any running build to stop and create a fresh cancellation token
        self._build_cancel.set()
        self._build_cancel = threading.Event()
        cancel = self._build_cancel
        first, last = self._trim_range()
        speed = self._speed()
        step = self._frame_step()
        # Snapshot (trimmed, and thinned per Keep) so the thread doesn't see
        # file reloads.
        frames = self._frames[first:last + 1][::step]
        play_durations = self._effective_durations()
        # Snapshot the other pieces the size-estimate encode below needs, for
        # the same reason — Tk state isn't safe to read from the background
        # thread once it starts.
        as_mp4 = self._is_video
        fps = self._export_fps() * speed / step
        durations = play_durations if (play_durations and not as_mp4) else None
        gif_colors = _resolve_gif_colors(raw)

        txt = self._status.cget("text")
        if "[Rendering" not in txt:
            self._status.config(text=txt + " [Rendering…]")

        def _build() -> None:
            try:
                kwargs, size = _resolve_composite_kwargs(raw)
            except Exception:
                log.exception("FRAME_BUILD_ERROR  resolving params")
                return
            results = []
            for i, f in enumerate(frames):
                if cancel.is_set():
                    log.debug("GIF_BUILD_CANCELLED  frame=%d", i)
                    return
                try:
                    results.append(build_composite(f, **kwargs, frame_index=i * step))
                except Exception:
                    log.exception("FRAME_BUILD_ERROR  frame=%d", i)
                    return
            if cancel.is_set():
                return
            # Start the animation now; the size estimate is a full encode
            # (several seconds) and used to hold the preview back until it
            # finished.
            self.root.after(
                0, lambda r=results, s=size: self._on_rebuild_done(r, s, raw["field_size"],
                                                                    play_durations))
            # MP4 bytes scale close to linearly with frame count, and a full
            # x264 encode of a 1080p clip takes ~1 minute — so MP4 estimates
            # come from a sample, like _estimate_deferred_bytes. GIFs keep the
            # exact full encode (cheaper, and their size depends on how
            # consecutive frames differ).
            sampled = as_mp4 and len(results) > _DEFERRED_SIZE_SAMPLE_FRAMES
            to_encode = results[:_DEFERRED_SIZE_SAMPLE_FRAMES] if sampled else results
            try:
                size_bytes = _estimate_anim_bytes(to_encode, as_mp4, fps, durations,
                                                  gif_colors, cancel=cancel)
                if sampled:
                    size_bytes = round(size_bytes / len(to_encode) * len(results))
            except _EstimateCancelled:
                return
            except Exception:
                log.exception("SIZE_ESTIMATE_ERROR")
                size_bytes = None
            gif_alt = None
            if as_mp4 and not cancel.is_set():
                try:
                    gif_alt = _mp4_as_gif_bytes(frames, kwargs, fps, len(frames))
                except Exception:
                    log.exception("SIZE_ESTIMATE_ERROR  (MP4 as GIF)")
            if not cancel.is_set():
                label = "MP4" if as_mp4 else "GIF"
                if sampled:
                    label += ", approx"
                if gif_colors is not None:
                    label += ", compressed"
                self.root.after(
                    0, lambda sb=size_bytes, lb=label, ga=gif_alt:
                        self._set_size_estimate(sb, lb, ga))

        threading.Thread(target=_build, daemon=True).start()

    def _on_rebuild_done(self, results: list, size: int, field_size: int,
                         play_durations: Optional[list] = None) -> None:
        """Called on the main thread when the background GIF build finishes
        (the size estimate follows separately via _set_size_estimate)."""
        self._apply_resolved_font_size(size, field_size)
        self._cache = results
        self._play_durations = list(play_durations or [])
        self._disp_cache = {}
        self._cache_complete = True
        txt = self._status.cget("text")
        self._status.config(text=txt.replace(" [Rendering…]", ""))
        log.info("GIF_REBUILD_DONE  frames=%d", len(results))
        self._anim_idx = 0
        self._update_preview_label()
        self._size_est_label.config(text="Est. size: calculating…", foreground="#888")
        self._prewarm_display_cache()
        self._start_anim()

    def _prewarm_display_cache(self) -> None:
        """Downscale every cached frame to the preview canvas size in the
        background, so the animation's first loop plays at full speed too
        instead of resizing as it goes (see _redraw)."""
        frames = self._cache
        cw = max(self._canvas.winfo_width(), 10)
        ch = max(self._canvas.winfo_height(), 10)
        self._disp_size = (cw, ch)
        disp_cache = self._disp_cache

        def _work() -> None:
            for i, img in enumerate(frames):
                # Stop if the frames or canvas size changed underneath us.
                if self._disp_cache is not disp_cache or self._cache is not frames:
                    return
                if i in disp_cache:
                    continue
                scale = min(cw / img.width, ch / img.height, 1.0)
                disp_cache[i] = img.resize((max(1, int(img.width * scale)),
                                            max(1, int(img.height * scale))), Image.LANCZOS)

        threading.Thread(target=_work, daemon=True).start()

    # ------------------------------------------------------------------
    # DeviantArt integration
    # ------------------------------------------------------------------

    def _da_show_log(self) -> None:
        """Open (or bring to front) the DeviantArt log window."""
        if hasattr(self, "_da_log_win") and self._da_log_win and self._da_log_win.winfo_exists():
            self._da_log_win.lift()
            return

        win = tk.Toplevel(self.root)
        win.title("DeviantArt Log")
        win.geometry("620x300")
        win.resizable(True, True)
        self._da_log_win = win

        frame = ttk.Frame(win)
        frame.pack(fill="both", expand=True, padx=6, pady=(6, 0))

        txt = tk.Text(frame, state="disabled", wrap="word", font=("Consolas", 9),
                      bg="#1e1e1e", fg="#d4d4d4", relief="flat")
        sb = ttk.Scrollbar(frame, command=txt.yview)
        txt.config(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        txt.pack(side="left", fill="both", expand=True)
        txt.tag_config("err",  foreground="#f44747")
        txt.tag_config("warn", foreground="#ffcc00")
        txt.tag_config("info", foreground="#9cdcfe")
        txt.tag_config("dbg",  foreground="#888888")
        self._da_log_text = txt

        btn_row = ttk.Frame(win)
        btn_row.pack(fill="x", padx=6, pady=4)

        def _clear():
            txt.config(state="normal")
            txt.delete("1.0", "end")
            txt.config(state="disabled")
        ttk.Button(btn_row, text="Clear Log", command=_clear).pack(side="right")

        # Attach a logging handler that routes da_client records to this window
        da_logger = logging.getLogger("da_client")
        da_logger.setLevel(logging.DEBUG)
        handler = _DALogHandler(txt)
        handler.setLevel(logging.DEBUG)
        self._da_log_handler = handler
        da_logger.addHandler(handler)

        def _on_close():
            da_logger.removeHandler(handler)
            self._da_log_handler = None
            self._da_log_win = None
            win.destroy()
        win.protocol("WM_DELETE_WINDOW", _on_close)

    def _da_update_status(self) -> None:
        """Refresh the DA login status label, and show/hide DA Login vs.
        Send-to-DA/Log-Out based on cached token state. Uses winfo_manager()
        rather than winfo_ismapped() — the latter reflects actual on-screen
        mapping, which can read False even when packed (e.g. before the
        window is first drawn), causing a spurious re-pack/no-op."""
        send_packed = self._da_send_btn.winfo_manager() == "pack"
        logout_packed = self._da_logout_btn.winfo_manager() == "pack"
        login_packed = self._da_login_btn.winfo_manager() == "pack"
        if da_client.da_has_cached_token():
            self._da_status_label.config(text="DA: logged in", foreground="#4a4")
            if not send_packed:
                self._da_send_btn.pack(side="left", padx=2)
            if not logout_packed:
                self._da_logout_btn.pack(side="left", padx=2)
            if login_packed:
                self._da_login_btn.pack_forget()
        else:
            self._da_status_label.config(text="DA: not logged in", foreground="#999")
            if not login_packed:
                self._da_login_btn.pack(side="left", padx=2)
            if send_packed:
                self._da_send_btn.pack_forget()
            if logout_packed:
                self._da_logout_btn.pack_forget()

    def _da_logout(self) -> None:
        """Log out of DeviantArt — deletes the cached token so the next
        upload requires re-authorization."""
        if not messagebox.askyesno(
            "Log Out",
            "Log out of DeviantArt?\n\nYou'll need to click DA Login and "
            "re-authorize before sending anything again."
        ):
            return
        da_client.da_logout()
        log.info("DA_LOGOUT")
        self._da_update_status()

    def _da_login(self) -> None:
        """Authenticate with DeviantArt (opens browser, shows log window)."""
        client_id = da_client.load_client_id()
        if not client_id:
            client_id = self._da_settings()
            if not client_id:
                return

        if getattr(self, "_da_login_in_progress", False):
            self._da_show_log()
            return

        # If a valid token already exists, ask before re-opening the browser
        if da_client.da_has_cached_token():
            if not messagebox.askyesno(
                "Already Logged In",
                "You are already logged in to DeviantArt.\nOpen the browser to re-authorize?"
            ):
                return

        self._da_login_in_progress = True
        self._da_show_log()

        def _open_browser(url):
            self.root.after(0, lambda u=url: webbrowser.open(u))

        def _do_login():
            try:
                da_client.da_authorize(client_id, open_browser=_open_browser)
                self.root.after(0, self._da_update_status)
            except Exception as exc:
                log.exception("DA_LOGIN_ERROR: %s", exc)
                self.root.after(0, self._da_update_status)
            finally:
                self._da_login_in_progress = False

        threading.Thread(target=_do_login, daemon=True).start()

    def _da_settings(self, *, focus_entry: bool = True) -> Optional[str]:
        """Open the DA settings dialog. Returns entered client_id or None."""
        dlg = tk.Toplevel(self.root)
        dlg.title("DeviantArt Settings")
        dlg.resizable(False, False)
        dlg.grab_set()

        ttk.Label(dlg, text="DeviantArt Client ID:", padding=(12, 12, 12, 4)).pack(anchor="w")
        entry = ttk.Entry(dlg, width=32)
        entry.pack(padx=12, pady=(0, 4))
        existing = da_client.load_client_id()
        if existing:
            entry.insert(0, existing)
        if focus_entry:
            entry.focus_set()

        ttk.Label(
            dlg,
            text="Register at deviantart.com/developers to get a Client ID.\n"
                 'Set the OAuth2 redirect URI to EXACTLY '
                 f'"http://127.0.0.1:{da_client.REDIRECT_PORT}" when registering '
                 '(DeviantArt requires an exact match, port included).',
            foreground="#555", padding=(12, 0, 12, 8), wraplength=280,
        ).pack(anchor="w")

        result: list = [None]

        def _save():
            cid = entry.get().strip()
            if cid:
                da_client.save_client_id(cid)
                result[0] = cid
            dlg.destroy()

        btn_row = ttk.Frame(dlg)
        btn_row.pack(fill="x", padx=12, pady=(0, 12))
        ttk.Button(btn_row, text="Save", command=_save).pack(side="right", padx=(4, 0))
        ttk.Button(btn_row, text="Cancel", command=dlg.destroy).pack(side="right")

        dlg.bind("<Return>", lambda _: _save())
        self.root.wait_window(dlg)
        return result[0]

    def _da_send_prompt(self, default_title: str, default_description: str,
                        offer_mp4: bool = False) -> Optional[tuple]:
        """Ask for a title (required), description, tags, how it's published
        (mature rating, gallery folders, AI, comments) and — if offer_mp4 — an
        upload format before uploading to DA.
        Returns (title, description, upload_format, publish_options) where
        upload_format is "mp4" or "gif", or None if the user cancelled.
        publish_options is what da_client.da_stash_publish takes."""
        saved = recent_store.get_setting("da_publish", {}) or {}
        dlg = tk.Toplevel(self.root)
        dlg.title("Send to DeviantArt")
        dlg.resizable(False, False)
        dlg.grab_set()

        ttk.Label(dlg, text="Title:", padding=(12, 12, 12, 2)).pack(anchor="w")
        title_entry = ttk.Entry(dlg, width=52)
        title_entry.insert(0, default_title)
        title_entry.pack(padx=12, pady=(0, 8), fill="x")
        title_entry.focus_set()
        title_entry.icursor("end")
        # Title archive: say as you type when the title has been used before.
        repeat_lbl = ttk.Label(dlg, text="", foreground="#c0392b", padding=(12, 0, 12, 4),
                               wraplength=420, justify="left")
        repeat_lbl.pack(anchor="w")

        def _check_title(_e=None) -> None:
            matches = title_archive.find(title_entry.get())
            repeat_lbl.config(text="⚠ Already used: " + _title_matches_text(matches, 2)
                              if matches else "")
        title_entry.bind("<KeyRelease>", _check_title, add="+")
        title_entry.bind("<<Paste>>", lambda _e: dlg.after(1, _check_title), add="+")
        _check_title()

        ttk.Label(dlg, text="Description:", padding=(12, 0, 12, 2)).pack(anchor="w")
        desc_box = tk.Text(dlg, width=52, height=8, wrap="word", relief="solid", bd=1,
                           padx=4, pady=4)
        desc_box.insert("1.0", default_description)
        desc_box.pack(padx=12, pady=(0, 8), fill="both", expand=True)

        ttk.Label(dlg, text="Tags (separate with commas or spaces):",
                  padding=(12, 0, 12, 2)).pack(anchor="w")
        tags_var = tk.StringVar(value=getattr(self, "_da_last_tags", ""))
        tags_row = ttk.Frame(dlg)
        tags_row.pack(padx=12, pady=(0, 8), fill="x")
        ttk.Entry(tags_row, textvariable=tags_var, width=40).pack(side="left", fill="x",
                                                                 expand=True)
        suggest_btn = ttk.Button(tags_row, text="✨ Suggest tags", style="Small.TButton")
        suggest_btn.pack(side="left", padx=(6, 0))
        tooltip(suggest_btn, "Suggests tags from the story, the title and the picture: your AI "
                             "picks from the tags TG caption posts on DeviantArt use most\n"
                             "(with the picture model, it looks at the picture too). Without "
                             "the AI or a DeviantArt login, tags are found from the words.\n"
                             "Click a suggestion to add or remove it.")
        chips = ttk.Frame(dlg)          # suggestions, clicked on and off
        chips.pack(padx=12, pady=(0, 6), fill="x", after=tags_row)

        def _tag_list() -> list:
            return [t for t in re.split(r"[,\s]+", tags_var.get().strip()) if t]

        def _show_chips(tags: list) -> None:
            for w in chips.winfo_children():
                w.destroy()
            if not tags:
                return
            ttk.Label(chips, text="Suggested (click to add or remove):",
                      foreground="#888").pack(anchor="w")
            desc_box.config(height=4)           # room for the chips on small screens
            flow = ttk.Frame(chips)
            flow.pack(fill="x")
            have = set(_tag_list())
            boxes = []
            for t in tags:
                var = tk.BooleanVar(value=t in have)

                def _toggle(t=t, var=var) -> None:
                    cur = _tag_list()
                    if var.get() and t not in cur:
                        cur.append(t)
                    elif not var.get() and t in cur:
                        cur.remove(t)
                    tags_var.set(" ".join(cur))
                boxes.append(ttk.Checkbutton(flow, text=t, variable=var, command=_toggle,
                                             style="View.Toolbutton"))
            # Wrap them into rows as wide as the tags box.
            flow.update_idletasks()
            width = max(300, tags_row.winfo_width() or 520)
            row, x = 0, 0
            for b in boxes:
                w = b.winfo_reqwidth() + 4
                if x and x + w > width:
                    row, x = row + 1, 0
                b.grid(row=row, column=0, sticky="w", padx=(x, 0), pady=2)
                x += w

        def _suggest_tags() -> None:
            story = desc_box.get("1.0", "end-1c")
            story = story.split("Transcript:", 1)[-1]
            title = title_entry.get().strip()
            frame = self._frames[0] if getattr(self, "_frames", None) else None
            suggest_btn.config(state="disabled", text="Suggesting…")

            def _work() -> None:
                settings = ai_writer.load_settings()
                picture = ""
                if frame is not None and settings.get("vision_model"):
                    try:
                        picture = ai_writer.describe_image(frame, settings)
                    except Exception as e:       # no picture model running: words only
                        log.info("DA_SUGGEST_TAGS_PICTURE  %s", e)
                text = story + (f"\n\nThe picture: {picture}" if picture else "")
                common, result, note = None, None, ""
                try:
                    client_id = da_client.load_client_id()
                    token = da_client.da_ensure_silent_token(client_id)
                    common = da_client.da_common_tags(token)
                    result = ai_writer.suggest_tags(text, common, settings, title=title)
                except Exception as e:      # DA login, AI server or reply problems
                    log.info("DA_SUGGEST_TAGS_ERROR  %s", e)
                    note = str(e)
                if not result:
                    result = ai_writer.keyword_tags(f"{title}\n{text}", vocab=common)

                def _done() -> None:
                    if not dlg.winfo_exists():
                        return
                    suggest_btn.config(state="normal", text="✨ Suggest tags")
                    if not _tag_list():
                        tags_var.set(" ".join(result))
                    _show_chips(result)
                    if note:
                        self._toast("Tags found from the words",
                                    "The AI / DeviantArt list wasn't available: " + note[:120],
                                    ms=4500)
                self.root.after(0, _done)
            threading.Thread(target=_work, daemon=True).start()
        suggest_btn.config(command=_suggest_tags)

        # Mature content — on by default: everything this app makes is for
        # adults, and DeviantArt requires adult work to be marked mature.
        mature = ttk.LabelFrame(dlg, text="Mature content", padding=(10, 6))
        mature.pack(fill="x", padx=12, pady=(0, 8))
        mature_var = tk.BooleanVar(value=saved.get("mature", True))
        level_var = tk.StringVar(value=saved.get("mature_level", "strict"))
        class_vars = {c: tk.BooleanVar(value=c in saved.get("mature_classes", ["sexual"]))
                      for c in da_client.MATURE_CLASSES}
        row = ttk.Frame(mature)
        row.pack(fill="x")
        ttk.Checkbutton(row, text="Mark as mature", variable=mature_var).pack(side="left")
        ttk.Radiobutton(row, text="Strict", variable=level_var, value="strict").pack(
            side="left", padx=(14, 4))
        ttk.Radiobutton(row, text="Moderate", variable=level_var, value="moderate").pack(
            side="left")
        row = ttk.Frame(mature)
        row.pack(fill="x", pady=(4, 0))
        labels = {"nudity": "Nudity", "sexual": "Sexual themes", "gore": "Violence / gore",
                  "language": "Strong language", "ideology": "Ideology"}
        for c, var in class_vars.items():
            ttk.Checkbutton(row, text=labels[c], variable=var).pack(side="left", padx=(0, 8))

        # Gallery folders: any number, like DeviantArt's own submit page.
        # None picked = DeviantArt's default (Featured).
        more = ttk.Frame(dlg)
        more.pack(fill="x", padx=12, pady=(0, 8))
        head = ttk.Frame(more)
        head.pack(fill="x")
        ttk.Label(head, text="Gallery folders (click to pick one or more):").pack(side="left")
        folder_note = ttk.Label(head, text="loading…", style="Muted.TLabel")
        folder_note.pack(side="left", padx=6)
        list_row = ttk.Frame(more)
        list_row.pack(fill="x", pady=(2, 0))
        folder_list = tk.Listbox(list_row, selectmode="multiple", height=6, exportselection=False,
                                 activestyle="none", relief="solid", bd=1)
        folder_scroll = ttk.Scrollbar(list_row, orient="vertical", command=folder_list.yview)
        folder_list.config(yscrollcommand=folder_scroll.set)
        folder_list.pack(side="left", fill="x", expand=True)
        folder_scroll.pack(side="left", fill="y")
        folder_picked = ttk.Label(more, text="", style="Muted.TLabel", wraplength=420,
                                  justify="left")
        folder_picked.pack(anchor="w")
        folder_rows: list = []      # folder ids, one per listbox row

        def _show_picked(_e=None) -> None:
            names = [folder_list.get(i).strip() for i in folder_list.curselection()]
            folder_picked.config(text=("In: " + ", ".join(names)) if names
                                 else "None picked — DeviantArt puts it in Featured.")
        folder_list.bind("<<ListboxSelect>>", _show_picked)
        for _ev in ("<ButtonRelease-1>", "<KeyRelease>"):
            folder_list.bind(_ev, lambda _e: dlg.after(1, _show_picked), add="+")
        flags = ttk.Frame(dlg)
        flags.pack(fill="x", padx=12, pady=(0, 8))
        ai_var = tk.BooleanVar(value=saved.get("ai_generated", False)
                               or getattr(self, "_source_ai", False))
        comments_var = tk.BooleanVar(value=saved.get("allow_comments", True))
        ttk.Checkbutton(flags, text="Image is AI-generated", variable=ai_var).pack(side="left")
        ttk.Checkbutton(flags, text="Allow comments", variable=comments_var).pack(
            side="left", padx=(14, 0))

        # Everything else DeviantArt's submit page offers that its API takes.
        extra_open = tk.BooleanVar(value=bool(saved.get("more_open", False)))
        extra_btn = ttk.Button(dlg, style="Small.TButton")
        extra_btn.pack(anchor="w", padx=12)
        extra = ttk.LabelFrame(dlg, text="More DeviantArt options", padding=(10, 6))
        feature_var = tk.BooleanVar(value=saved.get("feature", True))
        download_var = tk.BooleanVar(value=saved.get("allow_free_download", False))
        noai_var = tk.BooleanVar(value=saved.get("noai", False))
        r = ttk.Frame(extra)
        r.pack(fill="x")
        ttk.Checkbutton(r, text="Feature it", variable=feature_var).pack(side="left")
        ttk.Checkbutton(r, text="Free download of the file", variable=download_var).pack(
            side="left", padx=(14, 0))
        ttk.Checkbutton(r, text="Keep out of AI datasets (NoAI)", variable=noai_var).pack(
            side="left", padx=(14, 0))
        r = ttk.Frame(extra)
        r.pack(fill="x", pady=(4, 0))
        ttk.Label(r, text="Display size:").pack(side="left")
        size_names = list(da_client.DISPLAY_SIZES.values())
        size_var = tk.StringVar(value=da_client.DISPLAY_SIZES.get(
            int(saved.get("display_resolution") or 0), "Original"))
        ttk.Combobox(r, textvariable=size_var, values=size_names, state="readonly",
                     width=9).pack(side="left", padx=6)
        watermark_var = tk.BooleanVar(value=saved.get("add_watermark", False))
        watermark_chk = ttk.Checkbutton(r, text="Add watermark", variable=watermark_var)
        watermark_chk.pack(side="left", padx=(8, 0))
        ttk.Label(r, text="(watermark needs a display size)", style="Muted.TLabel").pack(
            side="left", padx=(4, 0))
        lic_saved = saved.get("license") or {}
        cc_var = tk.BooleanVar(value=lic_saved.get("creative_commons", False))
        commercial_var = tk.BooleanVar(value=lic_saved.get("commercial", False))
        modify_names = {"yes": "Yes", "share": "Share alike", "no": "No"}
        modify_var = tk.StringVar(value=modify_names.get(lic_saved.get("modify"), "No"))
        r = ttk.Frame(extra)
        r.pack(fill="x", pady=(4, 0))
        ttk.Checkbutton(r, text="Creative Commons license", variable=cc_var).pack(side="left")
        ttk.Checkbutton(r, text="Commercial use", variable=commercial_var).pack(
            side="left", padx=(10, 0))
        ttk.Label(r, text="Changes:").pack(side="left", padx=(10, 0))
        ttk.Combobox(r, textvariable=modify_var, values=list(modify_names.values()),
                     state="readonly", width=10).pack(side="left", padx=4)
        r = ttk.Frame(extra)
        r.pack(fill="x", pady=(4, 0))
        ttk.Label(r, text="Location:").pack(side="left")
        location_var = tk.StringVar(value=saved.get("location_tag", ""))
        ttk.Entry(r, textvariable=location_var, width=16).pack(side="left", padx=(4, 10))
        ttk.Label(r, text="Sta.sh stack:").pack(side="left")
        stack_var = tk.StringVar(value=saved.get("stash_stack", ""))
        ttk.Entry(r, textvariable=stack_var, width=16).pack(side="left", padx=4)
        source_url = (getattr(self, "_image_source_url", None) or "").strip()
        link_var = tk.BooleanVar(value=bool(source_url) and saved.get("link_original", True))
        if source_url:
            ttk.Checkbutton(extra, variable=link_var,
                            text="Link the picture's source as the original "
                                 f"({_short_path(source_url, 50)})").pack(anchor="w",
                                                                          pady=(4, 0))
        ttk.Label(extra, style="Muted.TLabel", wraplength=440, justify="left",
                  text="Subscription tiers, groups and subject tags aren't in DeviantArt's "
                       "API — set those on DeviantArt.").pack(anchor="w", pady=(4, 0))

        def _toggle_extra(flip: bool = True) -> None:
            if flip:
                extra_open.set(not extra_open.get())
            if extra_open.get():
                extra.pack(fill="x", padx=12, pady=(2, 8), after=extra_btn)
                extra_btn.config(text="▾ More options")
                # Make room: a shorter description box and folder list.
                desc_box.config(height=4)
                folder_list.config(height=4)
            else:
                extra.pack_forget()
                extra_btn.config(text="▸ More options")
                desc_box.config(height=8)
                folder_list.config(height=6)
        extra_btn.config(command=_toggle_extra)
        _toggle_extra(flip=False)

        def load_folders() -> None:
            try:
                client_id = da_client.load_client_id()
                token = da_client.da_ensure_silent_token(client_id) if client_id else None
                folders = da_client.da_gallery_folder_list(token) if token else None
                note = "" if folders is not None else "(log in to DA to choose)"
            except Exception as e:
                log.info("DA_FOLDERS_UNAVAILABLE  %s", e)
                folders, note = None, "(log in to DA again to choose)"
            self.root.after(0, lambda: show_folders(folders or [], note))

        def show_folders(folders: list, note: str) -> None:
            if not dlg.winfo_exists():
                return
            folder_list.delete(0, "end")
            folder_rows.clear()
            # Last time's picks (older versions saved one folder's name).
            keep = set(saved.get("folders") or [])
            for f in folders:
                badge = {"paid": "  💲 premium", "watchers": "  👁 watchers only"}.get(
                    f["premium"], "")
                folder_list.insert("end", ("      " if f["parent"] else "") + f["name"] + badge)
                folder_rows.append(f["id"])
                if f["id"] in keep or (not keep and f["name"] == saved.get("folder")):
                    folder_list.selection_set("end")
            folder_note.config(text=note)
            _show_picked()

        threading.Thread(target=load_folders, daemon=True).start()

        fmt_var = tk.StringVar(value="mp4" if offer_mp4 else "gif")
        if offer_mp4:
            fmt_row = ttk.Frame(dlg)
            fmt_row.pack(fill="x", padx=12, pady=(0, 8))
            ttk.Label(fmt_row, text="Upload as:").pack(side="left")
            ttk.Radiobutton(fmt_row, text="MP4", variable=fmt_var,
                            value="mp4").pack(side="left", padx=(8, 4))
            ttk.Radiobutton(fmt_row, text="GIF", variable=fmt_var,
                            value="gif").pack(side="left")

        when_row = ttk.Frame(dlg)
        when_row.pack(fill="x", padx=12, pady=(0, 8))
        when_var = tk.StringVar(value="now")
        later_var = tk.StringVar(value=_da_default_post_time())
        ttk.Label(when_row, text="When:").pack(side="left")
        ttk.Radiobutton(when_row, text="Now", value="now", variable=when_var).pack(
            side="left", padx=(8, 4))
        ttk.Radiobutton(when_row, text="Post later at", value="later",
                        variable=when_var).pack(side="left")
        later_entry = tooltip(ttk.Entry(when_row, textvariable=later_var, width=17),
                              "YYYY-MM-DD HH:MM, your time. It's posted to your gallery\n"
                              "then if Caption Creator is open — or as soon as it's next\n"
                              "opened. See File → DeviantArt posting queue.")
        later_entry.pack(side="left", padx=(6, 0))
        later_entry.bind("<FocusIn>", lambda _e: when_var.set("later"))

        result: list = [None]

        def _ok():
            post_at = None
            if when_var.get() == "later":
                post_at = _parse_post_time(later_var.get())
                if post_at is None:
                    messagebox.showwarning("Post later", "Write the time as YYYY-MM-DD HH:MM "
                                           "(for example 2026-12-24 20:00).", parent=dlg)
                    later_entry.focus_set()
                    return
            title = title_entry.get().strip()
            if not title:
                messagebox.showwarning("Title Required", "Please enter a title.", parent=dlg)
                return
            if not self._title_repeat_ok(title, parent=dlg):
                title_entry.focus_set()
                return
            description = desc_box.get("1.0", "end-1c").strip()
            picked = [folder_rows[i] for i in folder_list.curselection() if i < len(folder_rows)]
            options = {
                "mature": mature_var.get(),
                "mature_level": level_var.get(),
                "mature_classes": [c for c, v in class_vars.items() if v.get()],
                "tags": da_client.clean_tags(tags_var.get()),
                "galleryids": picked,
                "ai_generated": ai_var.get(),
                "allow_comments": comments_var.get(),
                "feature": feature_var.get(),
                "allow_free_download": download_var.get(),
                "noai": noai_var.get(),
                "display_resolution": next((k for k, v in da_client.DISPLAY_SIZES.items()
                                            if v == size_var.get()), 0),
                "add_watermark": watermark_var.get(),
                "license": {"creative_commons": cc_var.get(),
                            "commercial": commercial_var.get(),
                            "modify": next((k for k, v in modify_names.items()
                                            if v == modify_var.get()), "no")},
                "location_tag": location_var.get().strip(),
                "stash_stack": stack_var.get().strip(),
                "link_original": link_var.get(),
                "original_url": source_url if link_var.get() else "",
            }
            self._da_last_tags = tags_var.get()
            recent_store.set_setting("da_publish", {
                k: options[k] for k in ("mature", "mature_level", "mature_classes",
                                        "ai_generated", "allow_comments", "feature",
                                        "allow_free_download", "noai", "display_resolution",
                                        "add_watermark", "license", "location_tag",
                                        "stash_stack", "link_original")}
                | {"folders": picked, "more_open": extra_open.get()})
            if post_at is not None:
                options["_post_at"] = post_at
            result[0] = (title, description, fmt_var.get(), options)
            dlg.destroy()

        btn_row = ttk.Frame(dlg)
        # Packed ahead of everything else (at the bottom) so Send stays on
        # screen however tall the dialog gets.
        btn_row.pack(fill="x", padx=12, pady=(0, 12), side="bottom",
                     before=dlg.pack_slaves()[0])
        ttk.Button(btn_row, text="Send", command=_ok).pack(side="right", padx=(4, 0))
        ttk.Button(btn_row, text="Cancel", command=dlg.destroy).pack(side="right")

        # Bind Enter only on the single-line title field — binding it on the whole
        # dialog would hijack Enter inside the multi-line description box too.
        title_entry.bind("<Return>", lambda _: _ok())
        self.root.wait_window(dlg)
        return result[0]

    def _confirm_oversized_upload(self, tmp_path: str) -> bool:
        """Warn before uploading a file over DeviantArt's 80MB cap. Returns
        True if it's fine to proceed (under the cap, or the user chose to
        upload anyway); on a "no", cleans up tmp_path and _da_in_progress
        itself so callers can just return."""
        over_msg = _over_da_limit_msg(os.path.getsize(tmp_path))
        if over_msg:
            over_msg += "\nDeviantArt will likely reject this upload."
        else:
            over_msg = _over_da_gif_pixels_msg(tmp_path)
        if not over_msg:
            return True
        proceed = messagebox.askyesno("File Too Large", f"{over_msg}\n\nUpload anyway?")
        if proceed:
            return True
        self._da_in_progress = False
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        return False

    def _da_send(self) -> None:
        """Export the current output and upload it to Sta.sh as a private submission."""
        if not self._cache:
            messagebox.showwarning("Nothing to send", "Open an image, GIF, or video first.")
            return
        if getattr(self, "_da_in_progress", False):
            return

        raw_text = _da_description(self._image_source_url, self._get_caption_text())
        prompt = self._da_send_prompt(_series_title(self._series) if self._series
                                      else getattr(self, "_story_title", "") or "",
                                      raw_text, offer_mp4=self._is_video)
        if prompt is None:
            return
        title, description, upload_format, self._da_pub_options = prompt
        self._story_title = title
        post_at = self._da_pub_options.pop("_post_at", None)

        self._da_in_progress = True

        # Ensure client_id is configured before doing the potentially long export below
        client_id = da_client.load_client_id()
        if not client_id:
            client_id = self._da_settings()
            if not client_id:
                self._da_in_progress = False
                return

        # Write temp file. Animated content is exported by a detached console
        # subprocess (see _run_export_in_console), same as Save, regardless of
        # whether the source is still deferred (a large-file placeholder) or
        # fully loaded.
        suffix = (".mp4" if upload_format == "mp4" else ".gif") if self._is_anim else ".png"
        self._build_cancel.set()
        if self._refresh_job:
            self.root.after_cancel(self._refresh_job)
            self._refresh_job = None
        base_status = self._status.cget("text").replace(" [Rendering…]", "")
        tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
        tmp_path = tmp.name
        tmp.close()

        if self._is_anim:
            params = self._collect_render_params()
            if params is None:
                self._da_in_progress = False
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                return
            gif_colors = _resolve_gif_colors(self._gather_raw_params() or {})

            self._status.config(text=base_status + " [Exporting in console window…]")

            def _on_export_success() -> None:
                self._status.config(text=base_status)
                self._record_used(f"DeviantArt: {title}")
                if self._confirm_oversized_upload(tmp_path):
                    if post_at is not None:
                        self._da_queue_add(tmp_path, title, description, post_at)
                    else:
                        self._start_da_upload(client_id, tmp_path, title, description)

            def _on_export_error() -> None:
                self._status.config(text=base_status)
                self._da_in_progress = False
                log.error("DA_SEND_EXPORT_ERROR — see console window / crash log")
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                messagebox.showerror(
                    "Export Error",
                    "The export didn't finish, so nothing was uploaded — either it "
                    "failed or its console window was closed before it was done.\n\n"
                    "If it failed, the details are in caption_creator_crash.log.")

            self._run_export_in_console(tmp_path, upload_format == "mp4",
                                         params, gif_colors, _on_export_success, _on_export_error)
            return

        try:
            self._cache[0].save(tmp_path)
        except Exception:
            log.exception("DA_SEND_EXPORT_ERROR")
            self._da_in_progress = False
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            messagebox.showerror("Export Error", "Failed to render/export the file for upload.")
            return
        self._status.config(text=base_status)
        if self._confirm_oversized_upload(tmp_path):
            if post_at is not None:
                self._record_used(f"DeviantArt: {title}")
                self._da_queue_add(tmp_path, title, description, post_at)
            else:
                self._start_da_upload(client_id, tmp_path, title, description)

    def _start_da_upload(self, client_id: str, tmp_path: str, title: str, description: str) -> None:
        """Upload the already-rendered tmp_path to Sta.sh as a private
        submission, in a background thread; token must already be cached
        (use DA Login first)."""
        self._status.config(text=self._status.cget("text") + " [Uploading to Sta.sh…]")

        def _upload():
            try:
                token = da_client.da_ensure_silent_token(client_id)
            except Exception as exc:
                def _on_no_token(e=exc):
                    self._da_in_progress = False
                    self._status.config(
                        text=self._status.cget("text").replace(" [Uploading to Sta.sh…]", ""))
                    messagebox.showerror(
                        "Not Logged In",
                        f"{e}\n\nClick 'DA Login' to authenticate first."
                    )
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
                self.root.after(0, _on_no_token)
                return

            try:
                opts = getattr(self, "_da_pub_options", None) or {}
                stackid = da_client.da_stash_submit(
                    token, tmp_path, title, artist_comments=description,
                    tags=opts.get("tags"), options=opts)
                self.root.after(0, lambda: self._da_upload_done(stackid, token, tmp_path))
            except Exception as exc:
                log.exception("DA_UPLOAD_ERROR")
                self.root.after(0, lambda e=exc: self._da_upload_failed(str(e), tmp_path))

        threading.Thread(target=_upload, daemon=True).start()

    def _da_upload_done(self, stackid: str, token: str, tmp_path: str) -> None:
        self._da_in_progress = False
        self._status.config(text=self._status.cget("text").replace(" [Uploading to Sta.sh…]", ""))
        log.info("DA_UPLOAD_DONE  stackid=%s", stackid)
        title = getattr(self, "_story_title", "")
        if title:
            title_archive.add(title, source="DeviantArt (Sta.sh)")
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

        dlg = tk.Toplevel(self.root)
        dlg.title("Saved to Sta.sh")
        dlg.resizable(False, False)
        dlg.grab_set()
        ttk.Label(dlg, text="Saved to Sta.sh — your DeviantArt account's private storage area.",
                  padding=(16, 16, 16, 8)).pack()
        options = dict(getattr(self, "_da_pub_options", None) or {"mature": True})
        if options.get("mature", True):
            classes = ", ".join(options.get("mature_classes") or []) or "no classification"
            rating = f"Mature ({options.get('mature_level', 'strict')}: {classes})"
        else:
            rating = "NOT marked mature"
        details = [rating]
        if options.get("galleryids"):
            n = len(options["galleryids"])
            details.append("in your chosen gallery folder" + ("s" if n > 1 else "")
                           + (f" ({n})" if n > 1 else ""))
        if options.get("tags"):
            details.append(f"{len(options['tags'])} tags")
        if options.get("ai_generated"):
            details.append("AI-generated")
        if options.get("noai"):
            details.append("NoAI")
        if options.get("display_resolution"):
            details.append("shown at " + da_client.DISPLAY_SIZES.get(
                int(options["display_resolution"]), "?")
                + (" with watermark" if options.get("add_watermark") else ""))
        if options.get("allow_free_download"):
            details.append("free download")
        if (options.get("license") or {}).get("creative_commons"):
            details.append("Creative Commons")
        if "feature" in options and not options["feature"]:
            details.append("not featured")
        rating_lbl = ttk.Label(dlg, text="Publishing will post it as: " + " · ".join(details),
                               padding=(16, 0, 16, 6))
        if not options.get("mature", True):
            rating_lbl.config(foreground="#c0392b")
        rating_lbl.pack()

        pub_status = ttk.Label(dlg, text="", foreground="#555", padding=(16, 0, 16, 4))
        pub_status.pack()

        def _publish():
            pub_btn.config(state="disabled")
            pub_status.config(text="Publishing…")
            dlg.update_idletasks()

            def _do():
                try:
                    url = da_client.da_stash_publish(token, stackid, options)
                    self.root.after(0, lambda u=url: _publish_done(u))
                except Exception as exc:
                    self.root.after(0, lambda e=exc: _publish_fail(str(e)))

            threading.Thread(target=_do, daemon=True).start()

        def _publish_done(url: str):
            log.info("DA_PUBLISH_DONE  url=%s", url)
            if title:
                title_archive.add(title, url=url, source="DeviantArt")
            pub_status.config(text=f"Published: {url}")
            pub_btn.pack_forget()
            webbrowser.open(url)

        def _publish_fail(msg: str):
            pub_status.config(text=f"Publish failed: {msg}", foreground="red")
            pub_btn.config(state="normal")

        btn_row = ttk.Frame(dlg)
        btn_row.pack(pady=(4, 16), padx=16)
        pub_btn = ttk.Button(btn_row, text="Publish to Gallery", command=_publish)
        pub_btn.pack(side="left", padx=(0, 8))
        ttk.Button(btn_row, text="Close", command=dlg.destroy).pack(side="left")

    # ------------------------------------------------------------------
    # Posting queue — "Post later" in Send to DeviantArt. The rendered file
    # waits in da_queue/; when its time comes (and the app is open) it's
    # uploaded to Sta.sh and published to the gallery with its options.
    # ------------------------------------------------------------------
    def _da_queue(self) -> list:
        return [dict(q) for q in (recent_store.get_setting("da_queue", []) or [])]

    def _da_queue_save(self, queue: list) -> None:
        recent_store.set_setting("da_queue", queue)
        win = getattr(self, "_da_queue_win", None)
        if win is not None and win.winfo_exists():
            win._fill()

    def _da_queue_add(self, tmp_path: str, title: str, description: str,
                      when: float) -> None:
        self._da_in_progress = False
        os.makedirs(_DA_QUEUE_DIR, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dest = os.path.join(_DA_QUEUE_DIR, f"{stamp}_{_safe_filename(title)[:60]}"
                                           f"{os.path.splitext(tmp_path)[1]}")
        try:
            shutil.move(tmp_path, dest)
        except OSError as e:
            messagebox.showerror("Post later", f"Couldn't keep the file for later:\n{e}")
            return
        queue = self._da_queue()
        queue.append({"id": stamp + f"-{len(queue)}", "file": dest, "title": title,
                      "description": description, "when": when, "status": "waiting",
                      "options": dict(getattr(self, "_da_pub_options", None) or {})})
        self._da_queue_save(queue)
        log.info("DA_QUEUE_ADD  %s at %s", title, time.strftime(_POST_TIME_FMT,
                                                              time.localtime(when)))
        self._toast("Queued for DeviantArt",
                    f"“{title}” posts {time.strftime('%a %d %b, %H:%M', time.localtime(when))}"
                    " (while Caption Creator is open). File → DeviantArt posting queue.",
                    ms=5000)

    def _da_queue_poll(self) -> None:
        try:
            if not getattr(self, "_da_queue_posting", False):
                item = _da_queue_due(self._da_queue(), time.time())
                if item:
                    self._da_queue_post(item["id"])
        except Exception:
            log.exception("DA_QUEUE_POLL_ERROR")
        finally:
            self.root.after(60000, self._da_queue_poll)

    def _da_queue_set(self, qid: str, **changes) -> None:
        queue = self._da_queue()
        for q in queue:
            if q["id"] == qid:
                q.update(changes)
        self._da_queue_save(queue)

    def _da_queue_post(self, qid: str) -> None:
        """Upload and publish one queued post now (in a thread)."""
        item = next((q for q in self._da_queue() if q["id"] == qid), None)
        if not item or getattr(self, "_da_queue_posting", False):
            return
        self._da_queue_posting = True
        self._da_queue_set(qid, status="posting")

        def _work() -> None:
            url, err = None, None
            try:
                if not os.path.exists(item["file"]):
                    raise OSError("the saved file is missing")
                client_id = da_client.load_client_id()
                if not client_id:
                    raise RuntimeError("DeviantArt isn't set up (Settings → DeviantArt)")
                token = da_client.da_ensure_silent_token(client_id)
                opts = item.get("options") or {}
                stackid = da_client.da_stash_submit(
                    token, item["file"], item["title"], artist_comments=item["description"],
                    tags=opts.get("tags"), options=opts)
                url = da_client.da_stash_publish(token, stackid, opts)
            except Exception as e:      # not logged in, network, DA refused…
                log.info("DA_QUEUE_POST_ERROR  %s  %s", item["title"], e)
                err = str(e) or type(e).__name__

            def _done() -> None:
                self._da_queue_posting = False
                if err:
                    self._da_queue_set(qid, status="failed", error=err[:300])
                    self._toast("Scheduled post didn't go", f"“{item['title']}”: {err[:140]}",
                                kind="warn", ms=8000)
                    return
                log.info("DA_QUEUE_POSTED  %s  %s", item["title"], url)
                title_archive.add(item["title"], url=url, source="DeviantArt")
                self._da_queue_set(qid, status="posted", url=url, posted=time.time())
                try:
                    os.unlink(item["file"])
                except OSError:
                    pass
                self._toast("Posted to DeviantArt", f"“{item['title']}” is in your gallery.",
                            ms=6000)
            self.root.after(0, _done)
        threading.Thread(target=_work, daemon=True).start()

    def _da_queue_window(self) -> None:
        old = getattr(self, "_da_queue_win", None)
        if old is not None and old.winfo_exists():
            old.lift()
            return
        win = self._da_queue_win = tk.Toplevel(self.root)
        win.title("DeviantArt posting queue")
        win.transient(self.root)
        f = ttk.Frame(win, padding=12)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="Posts wait here until their time, then go to your gallery — while "
                          "Caption Creator is open\n(a post whose time passed while it was "
                          "closed goes when it's next opened). Add one with Send to DA… → "
                          "Post later.", foreground="#888").pack(anchor="w", pady=(0, 8))
        cols = ("when", "title", "status")
        tree = ttk.Treeview(f, columns=cols, show="headings", height=10, selectmode="browse")
        for c, label, w in (("when", "When", 140), ("title", "Title", 300),
                            ("status", "Status", 260)):
            tree.heading(c, text=label)
            tree.column(c, width=w, anchor="w")
        tree.pack(fill="both", expand=True)
        btns = ttk.Frame(f)
        btns.pack(fill="x", pady=(10, 0))
        time_var = tk.StringVar()

        def _fill() -> None:
            sel = tree.selection()
            tree.delete(*tree.get_children())
            for q in sorted(self._da_queue(), key=lambda q: q.get("when", 0)):
                st = {"waiting": "Waiting", "posting": "Posting…",
                      "posted": "Posted ✓", "failed": "Didn't post: " + q.get("error", "")
                      }.get(q.get("status"), q.get("status", ""))
                tree.insert("", "end", iid=q["id"], values=(
                    time.strftime(_POST_TIME_FMT, time.localtime(q.get("when", 0))),
                    q.get("title", ""), st))
            if sel and tree.exists(sel[0]):
                tree.selection_set(sel[0])
        win._fill = _fill

        def _selected() -> Optional[dict]:
            sel = tree.selection()
            return next((q for q in self._da_queue() if sel and q["id"] == sel[0]), None)

        def _post_now() -> None:
            q = _selected()
            if q and q.get("status") in ("waiting", "failed"):
                self._da_queue_post(q["id"])

        def _retime() -> None:
            q = _selected()
            if not q or q.get("status") == "posting":
                return
            when = _parse_post_time(time_var.get())
            if when is None:
                messagebox.showwarning("Change time", "Write the time as YYYY-MM-DD HH:MM.",
                                       parent=win)
                return
            self._da_queue_set(q["id"], when=when, status="waiting", error="")

        def _remove() -> None:
            q = _selected()
            if not q or q.get("status") == "posting":
                return
            if q.get("status") != "posted" and not messagebox.askyesno(
                    "Remove", f"Remove “{q['title']}” from the queue? It won't be posted.",
                    parent=win):
                return
            if q.get("status") != "posted":
                try:
                    os.unlink(q["file"])
                except OSError:
                    pass
            self._da_queue_save([x for x in self._da_queue() if x["id"] != q["id"]])

        def _on_select(_e=None) -> None:
            q = _selected()
            if q:
                time_var.set(time.strftime(_POST_TIME_FMT, time.localtime(q.get("when", 0))))
        tree.bind("<<TreeviewSelect>>", _on_select)
        ttk.Button(btns, text="Post now", command=_post_now).pack(side="left")
        ttk.Entry(btns, textvariable=time_var, width=17).pack(side="left", padx=(12, 4))
        ttk.Button(btns, text="Change time", command=_retime).pack(side="left")
        ttk.Button(btns, text="Remove", command=_remove).pack(side="left", padx=(12, 0))
        ttk.Button(btns, text="Close", command=win.destroy).pack(side="right")
        _fill()
        win.update_idletasks()
        win.geometry(f"+{self.root.winfo_rootx() + 80}+{self.root.winfo_rooty() + 80}")

    def _da_upload_failed(self, msg: str, tmp_path: str) -> None:
        self._da_in_progress = False
        self._status.config(text=self._status.cget("text").replace(" [Uploading to Sta.sh…]", ""))
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        messagebox.showerror("Upload Failed", f"DeviantArt upload failed:\n{msg}")

    def _update_preview_label(self) -> None:
        """Show the actual final output size (post minimum-size upscale) next to
        the Preview panel label — the on-screen preview itself is fit-scaled
        smaller by _redraw(), so this is the only place the real size is visible."""
        if self._cache:
            w, h = self._cache[0].size
            self._preview_frame.config(text=f"Preview  (Output: {w}×{h}px)")
        else:
            self._preview_frame.config(text="Preview")

    def _set_size_estimate(self, num_bytes: Optional[int], label: str,
                           gif_alt_bytes: Optional[int] = None) -> None:
        """Update the estimated-output-size label next to the Preview panel,
        flagging anything that would exceed DeviantArt's 80MB upload cap.
        num_bytes is None either because nothing has been built yet or
        because the encode itself failed (see _rebuild_all_async)."""
        self._fit_btn.pack_forget()
        self._last_estimate = (num_bytes, label, gif_alt_bytes) if self._cache else None
        if not self._cache:
            self._size_est_label.config(text="", foreground="#888")
            return
        if num_bytes is None:
            self._size_est_label.config(text="Est. size: unavailable", foreground="#888")
            return
        site = self._site_var.get()
        kind = self._estimate_kind(label)
        limit = _SITE_LIMITS.get(site, {}).get(kind)
        text = f"Est. size ({label}): {_human_size(num_bytes)}"
        over = bool(limit) and num_bytes > limit
        if over:
            if kind == "image":
                text += f"  · will be shrunk to fit {site}'s {_limit_label(limit)}"
                color = "#b8860b"
            else:
                text += f"  ⚠ over {site}'s {_limit_label(limit)} {_KIND_WORD[kind]} limit"
                color = "#c0392b"
        elif limit and num_bytes > limit * 0.9:
            color = "#b8860b"
        else:
            color = "#888"
        # MP4 sources can also be saved as GIF, which is usually far bigger
        # — show that too so the site's GIF limit doesn't come as a surprise.
        if gif_alt_bytes is not None:
            text += f"  ·  as GIF ≈ {_human_size(gif_alt_bytes)}"
            if _over_site_limit_msg(gif_alt_bytes, site, "gif"):
                text += " ⚠"
        self._size_est_label.config(text=text, foreground=color)
        if over and kind == "gif" and not self._is_video:
            self._fit_btn.config(text=f"Fit under {_limit_label(limit)}",
                                 state="disabled" if self._fit_running else "normal")
            self._fit_btn.pack(side="left", padx=(8, 0))

    @staticmethod
    def _estimate_kind(label: str) -> str:
        if label.upper().startswith("GIF"):
            return "gif"
        return "video" if label.upper().startswith("MP4") else "image"

    def _site_limit(self, kind: str) -> Optional[int]:
        return _SITE_LIMITS.get(self._site_var.get(), {}).get(kind)

    def _on_site_change(self) -> None:
        recent_store.set_setting("export_site", self._site_var.get())
        if self._last_estimate is not None:
            self._set_size_estimate(*self._last_estimate)

    def _set_output_override(self, pct: Optional[int]) -> None:
        """Turn Output Size Override on at pct (or off with None) without
        the checkbox's own "start at today's size" recalculation."""
        if pct is None:
            self._output_override_var.set(False)
            self._output_pct_row.pack_forget()
            return
        self._output_override_var.set(True)
        self._output_pct_row.pack(side="top", fill="x", pady=(0, 4),
                                  before=self._gif_compress_frame
                                  if self._gif_compress_frame.winfo_manager()
                                  else self._size_est_row)
        self._output_pct_var.set(int(pct))

    def _set_gif_compress(self, colors: Optional[int]) -> None:
        if colors is None or colors >= 256:
            self._gif_compress_var.set(False)
            self._gif_colors_var.set(256)
            self._gif_colors_row.pack_forget()
            return
        self._gif_compress_var.set(True)
        self._gif_colors_row.pack(side="top", fill="x", pady=(0, 4))
        self._gif_colors_var.set(int(colors))

    # ------------------------------------------------------------------
    # File menu: recent files and projects (.ccproj)
    # ------------------------------------------------------------------

    def _title_archive_dialog(self) -> None:
        """File → Title Archive: every story title already used (imported
        lists, the DA gallery, saves and uploads), with a checker so a new
        caption doesn't repeat one."""
        dlg = tk.Toplevel(self.root)
        dlg.title("Title Archive")
        dlg.geometry("720x560")
        dlg.minsize(560, 400)
        dlg.transient(self.root)

        top = ttk.Frame(dlg, padding=(12, 12, 12, 4))
        top.pack(fill="x")
        ttk.Label(top, text="Check a title:").pack(side="left")
        query_var = tk.StringVar()
        query = ttk.Entry(top, textvariable=query_var, width=44)
        query.pack(side="left", fill="x", expand=True, padx=(8, 0))
        query.focus_set()
        tooltip(query, "Type a title to see whether you've used it (or one very like it).\n"
                       "The list below shows the matches.")
        verdict = ttk.Label(dlg, text="", padding=(12, 0, 12, 6))
        verdict.pack(anchor="w")

        mid = ttk.Frame(dlg, padding=(12, 0, 12, 0))
        mid.pack(fill="both", expand=True)
        tree = ttk.Treeview(mid, columns=("title", "date", "source"), show="headings",
                            selectmode="extended")
        for col, label, width in (("title", "Title", 330), ("date", "Date", 140),
                                  ("source", "Where from", 180)):
            tree.heading(col, text=label)
            tree.column(col, width=width, stretch=col == "title")
        sb = ttk.Scrollbar(mid, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        rows: dict = {}

        status = ttk.Label(dlg, text="", padding=(12, 4, 12, 0), foreground="#555")
        status.pack(anchor="w")

        def _refresh(_e=None) -> None:
            tree.delete(*tree.get_children())
            rows.clear()
            q = query_var.get().strip()
            everything = title_archive.entries()
            if q:
                matches = title_archive.find(q)
                key = title_archive.normalize(q)
                seen = {(m["title"], m.get("url")) for m in matches}
                # Then titles that merely contain the words typed.
                shown = matches + [e for e in everything if key and key in
                                   title_archive.normalize(e["title"])
                                   and (e["title"], e.get("url")) not in seen]
                if matches:
                    exact = any(m["exact"] for m in matches)
                    verdict.config(text=("⚠ Already used" if exact else "⚠ Very close to a "
                                         "title you've used") + " — pick another title.",
                                   foreground="#c0392b")
                else:
                    verdict.config(text="✓ Not used yet.", foreground="#1e8449")
            else:
                shown = everything
                verdict.config(text="")
            for e in shown:
                iid = tree.insert("", "end", values=(e["title"], (e.get("date") or "")[:16],
                                                     e.get("source") or ""))
                rows[iid] = e
            n = len(everything)
            status.config(text=f"{n} title{'s' if n != 1 else ''} in the archive"
                               + (f" · {len(shown)} shown" if q else "")
                               + " · double-click one to open its link")
        query_var.trace_add("write", lambda *_: _refresh())

        def _open_link(_e=None) -> None:
            sel = tree.selection()
            url = rows.get(sel[0], {}).get("url") if sel else ""
            if url and url.startswith("http"):
                webbrowser.open(url)
            elif url and os.path.exists(url) and hasattr(os, "startfile"):
                os.startfile(os.path.dirname(url))
        tree.bind("<Double-1>", _open_link)

        def _import() -> None:
            path = filedialog.askopenfilename(
                parent=dlg, title="Import a list of titles",
                filetypes=[("Title lists", "*.xlsx *.csv *.txt"), ("Excel", "*.xlsx"),
                           ("CSV", "*.csv"), ("Text, one title per line", "*.txt")])
            if not path:
                return
            try:
                items = title_archive.read_file(path)
            except (OSError, ValueError) as e:
                messagebox.showerror("Title Archive", f"Couldn't read that file:\n{e}",
                                     parent=dlg)
                return
            added = title_archive.add_many(items)
            _refresh()
            status.config(text=f"Imported {added} new title{'s' if added != 1 else ''} "
                               f"from {os.path.basename(path)} ({len(items) - added} "
                               "already in the archive).")

        def _from_da() -> None:
            client_id = da_client.load_client_id()
            if not client_id or not da_client.da_has_cached_token():
                messagebox.showinfo("Title Archive", "Log in to DeviantArt first (DA Login), "
                                    "then try again.", parent=dlg)
                return
            da_btn.config(state="disabled")
            status.config(text="Reading your DeviantArt gallery…")

            def _work() -> None:
                try:
                    token = da_client.da_ensure_silent_token(client_id)
                    items = da_client.da_gallery_titles(
                        token, progress=lambda n: self.root.after(
                            0, lambda: dlg.winfo_exists() and status.config(
                                text=f"Reading your DeviantArt gallery… {n} so far")))
                    for it in items:
                        it["source"] = "DeviantArt"
                    added = title_archive.add_many(items)
                    msg = (f"Added {added} new title{'s' if added != 1 else ''} from your "
                           f"gallery ({len(items)} deviations).")
                except Exception as e:
                    log.info("TITLE_ARCHIVE_DA_ERROR  %s", e)
                    msg = f"Couldn't read your gallery: {e} (try DA Login again)"

                def _done() -> None:
                    if dlg.winfo_exists():
                        da_btn.config(state="normal")
                        _refresh()
                        status.config(text=msg)
                self.root.after(0, _done)
            threading.Thread(target=_work, daemon=True).start()

        def _add() -> None:
            title = simpledialog.askstring("Title Archive", "Title to add:", parent=dlg,
                                           initialvalue=query_var.get().strip())
            if title and title.strip():
                title_archive.add(title.strip(), source="Added by hand")
                _refresh()

        def _remove() -> None:
            picked = [rows[i] for i in tree.selection() if i in rows]
            if not picked:
                status.config(text="Select the titles to remove first.")
                return
            if not messagebox.askyesno("Title Archive", f"Remove {len(picked)} title"
                                       f"{'s' if len(picked) != 1 else ''} from the archive?",
                                       parent=dlg):
                return
            for e in picked:
                title_archive.remove(e["title"], e.get("url") or "")
            _refresh()

        on_save = tk.BooleanVar(value=recent_store.get_setting("title_archive_on_save", True))
        opts = ttk.Frame(dlg, padding=(12, 6, 12, 0))
        opts.pack(fill="x")
        ttk.Checkbutton(opts, text="Add a caption's title (its file name) when I save it",
                        variable=on_save, command=lambda: recent_store.set_setting(
                            "title_archive_on_save", on_save.get())).pack(anchor="w")

        btns = ttk.Frame(dlg, padding=12)
        btns.pack(fill="x")
        ttk.Button(btns, text="Import list…", command=_import).pack(side="left")
        da_btn = ttk.Button(btns, text="Update from DeviantArt", command=_from_da)
        da_btn.pack(side="left", padx=6)
        tooltip(da_btn, "Adds the title of every deviation in your gallery.")
        ttk.Button(btns, text="Add…", command=_add).pack(side="left")
        ttk.Button(btns, text="Remove", command=_remove).pack(side="left", padx=6)
        ttk.Button(btns, text="Close", command=dlg.destroy).pack(side="right")
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        _refresh()

    def _fill_file_menu(self) -> None:
        menu = self._file_menu
        menu.delete(0, "end")
        menu.add_command(label="Start page", command=self._show_home)
        menu.add_command(label="Batch: caption a folder…", command=self._batch_dialog)
        menu.add_separator()
        menu.add_command(label="Open Image / GIF / MP4…", accelerator="Ctrl+O",
                         command=self._open)
        recent = tk.Menu(menu, tearoff=False)
        files = recent_store.get("files")
        for path in files:
            recent.add_command(label=_short_path(path),
                               command=lambda p=path: self._load_source(p))
        if files:
            recent.add_separator()
            recent.add_command(label="Clear list",
                               command=lambda: recent_store.clear("files"))
        else:
            recent.add_command(label="(none yet)", state="disabled")
        menu.add_cascade(label="Recent Files", menu=recent)
        menu.add_command(label="Create Animation…", command=self._create_animation_dialog)
        menu.add_command(label="AI Picture / GIF…", command=self._image_gen_dialog)
        menu.add_command(label="Comic Strip…", command=self._comic_dialog)
        menu.add_command(label="Title Archive…", command=self._title_archive_dialog)
        menu.add_command(label="DeviantArt posting queue…", command=self._da_queue_window)
        menu.add_separator()
        menu.add_command(label="Open Project…", accelerator="Ctrl+Shift+O",
                         command=self._open_project)
        recent_proj = tk.Menu(menu, tearoff=False)
        projects = recent_store.get("projects")
        for path in projects:
            recent_proj.add_command(label=_short_path(path),
                                    command=lambda p=path: self._open_project(p))
        if not projects:
            recent_proj.add_command(label="(none yet)", state="disabled")
        menu.add_cascade(label="Recent Projects", menu=recent_proj)
        menu.add_command(label="Save Project…", accelerator="Ctrl+Shift+S",
                         command=self._save_project)
        menu.add_separator()
        series = tk.Menu(menu, tearoff=False)
        s = self._series
        if s:
            series.add_command(label=f"{s['name']} — Part {s['part']}", state="disabled")
            series.add_separator()
        series.add_command(label="Series Settings…" if s else "Start a Series…",
                           command=self._series_dialog)
        state = "normal" if s else "disabled"
        series.add_command(label="Next Part…", accelerator="Ctrl+Shift+N",
                           command=self._series_next_part, state=state)
        series.add_command(label="Open Previous Part", state=state,
                           command=lambda: self._series_open_part(-1))
        series.add_command(label="Open Next Part", state=state,
                           command=lambda: self._series_open_part(1))
        series.add_command(label="Read Previous Part's Caption…", state=state,
                           command=self._series_show_previous)
        series.add_separator()
        series.add_command(label="Leave Series", state=state,
                           command=lambda: self._set_series(None))
        menu.add_cascade(label="Series", menu=series)

    # ------------------------------------------------------------------
    # Series — numbered parts that share a look
    # ------------------------------------------------------------------

    def _set_series(self, series: Optional[dict], retitle: bool = True) -> None:
        """Make `series` the current one (None leaves it). With retitle,
        the numbered title goes in the Header text when that's switched on."""
        if series and not str(series.get("name", "")).strip():
            series = None
        self._series = dict(series) if series else None
        if self._series:
            self._series["part"] = max(1, int(self._series.get("part", 1)))
            recent_store.set_setting("last_series", self._series)
            if retitle and self._series.get("title_in_header", True):
                box = self._header_text_box
                box.delete("1.0", "end")
                box.insert("1.0", _series_title(self._series))
                self._safe_refresh(debounce_ms=0)
        self._update_title()

    def _series_dialog(self) -> None:
        cur = self._series or recent_store.get_setting("last_series") or {}
        dlg = tk.Toplevel(self.root)
        dlg.title("Series")
        dlg.resizable(False, False)
        dlg.transient(self.root)
        dlg.grab_set()
        body = ttk.Frame(dlg, padding=14)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        name_var = tk.StringVar(value=cur.get("name", ""))
        part_var = tk.IntVar(value=int(cur.get("part", 1)) if self._series else
                             int(cur.get("part", 0)) + 1 if cur else 1)
        tmpl_var = tk.StringVar(value=cur.get("template") or _SERIES_TEMPLATE)
        header_var = tk.BooleanVar(value=cur.get("title_in_header", True))
        ttk.Label(body, text="Series name:").grid(row=0, column=0, sticky="w", pady=4)
        name_entry = ttk.Entry(body, textvariable=name_var, width=30)
        name_entry.grid(row=0, column=1, sticky="ew", padx=(8, 0))
        ttk.Label(body, text="This is part:").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Spinbox(body, from_=1, to=999, width=6, textvariable=part_var).grid(
            row=1, column=1, sticky="w", padx=(8, 0))
        ttk.Label(body, text="Title:").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Entry(body, textvariable=tmpl_var, width=30).grid(row=2, column=1, sticky="ew",
                                                              padx=(8, 0))
        preview = ttk.Label(body, style="Muted.TLabel")
        preview.grid(row=3, column=1, sticky="w", padx=(8, 0))
        ttk.Label(body, text="{series} = the name, {n} = the part number",
                  style="Muted.TLabel").grid(row=4, column=1, sticky="w", padx=(8, 0))
        ttk.Checkbutton(body, text="Put the title in the Header (title text)",
                        variable=header_var).grid(row=5, column=0, columnspan=2, sticky="w",
                                                  pady=(8, 0))
        ttk.Label(body, text="The title is also suggested as the file name when you save,\n"
                             "and as the DeviantArt title.",
                  style="Muted.TLabel").grid(row=6, column=0, columnspan=2, sticky="w",
                                             pady=(4, 0))

        def values() -> Optional[dict]:
            try:
                part = int(part_var.get())
            except (tk.TclError, ValueError):
                return None
            return {"name": name_var.get().strip(), "part": max(1, part),
                    "template": tmpl_var.get().strip() or _SERIES_TEMPLATE,
                    "title_in_header": header_var.get()}

        def update_preview(*_a) -> None:
            v = values()
            preview.config(text=f"→ {_series_title(v)}" if v and v["name"] else "")

        for var in (name_var, part_var, tmpl_var):
            var.trace_add("write", update_preview)
        update_preview()

        def ok() -> None:
            v = values()
            if not v or not v["name"]:
                messagebox.showwarning("Series", "Give the series a name.", parent=dlg)
                return
            dlg.destroy()
            self._set_series(v)

        btns = ttk.Frame(body)
        btns.grid(row=7, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(btns, text="Cancel", command=dlg.destroy).pack(side="right")
        ttk.Button(btns, text="OK", style="Accent.TButton", command=ok).pack(
            side="right", padx=(0, 6))
        dlg.bind("<Return>", lambda _e: ok())
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        name_entry.focus_set()
        dlg.wait_window()

    def _series_part_path(self, part: int) -> Optional[str]:
        s = self._series
        if not s:
            return None
        folders = []
        if getattr(self, "_project_path", None):
            folders.append(os.path.dirname(os.path.abspath(self._project_path)))
        if self._source_path and self._source_path != self._temp_source_path:
            folders.append(os.path.dirname(os.path.abspath(self._source_path)))
        return _find_series_part(s["name"], part, folders,
                                 tuple(recent_store.get("projects")))

    def _series_open_part(self, delta: int) -> None:
        part = self._series["part"] + delta
        path = self._series_part_path(part) if part >= 1 else None
        if path:
            self._open_project(path)
            return
        if messagebox.askyesno(
                "Series", f"Couldn't find a saved project for {self._series['name']} "
                          f"Part {part}.\n\nLook for it yourself?"):
            self._open_project()

    def _series_show_previous(self) -> None:
        """Read-only view of the previous part's caption, to keep the story
        straight while writing this one."""
        part = self._series["part"] - 1
        path = self._series_part_path(part) if part >= 1 else None
        if not path:
            messagebox.showinfo("Series", f"Couldn't find a saved project for "
                                          f"{self._series['name']} Part {max(part, 1)}.")
            return
        try:
            with open(path, encoding="utf-8") as fh:
                caption = json.load(fh).get("caption", "")
        except (OSError, ValueError) as e:
            messagebox.showerror("Series", f"Couldn't read that project:\n{e}")
            return
        win = tk.Toplevel(self.root)
        win.title(f"{self._series['name']} — Part {part}")
        win.geometry("560x520")
        box = tk.Text(win, wrap="word", padx=12, pady=10, font=("Segoe UI", 12))
        sb = ttk.Scrollbar(win, command=box.yview)
        box.config(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        box.pack(fill="both", expand=True)
        box.insert("1.0", caption or "(This part has no caption.)")
        box.config(state="disabled")

    def _series_next_part(self) -> None:
        """Save this part, then start the next one with the same format and
        settings: part number + 1, new title, empty caption, new picture."""
        if not self._series:
            self._series_dialog()
            if not self._series:
                return
        s = self._series
        if self._source_path:
            choice = messagebox.askyesnocancel(
                "Next Part", f"Save Part {s['part']} as a project before starting "
                             f"Part {s['part'] + 1}?")
            if choice is None:
                return
            if choice and not self._series_save_current():
                return
        self._set_series(dict(s, part=s["part"] + 1))
        self._text_box.delete("1.0", "end")
        self._text_box.edit_reset()
        if self._view_var.get() == "editor":
            self._sync_caption_to_editor()
        self._chat_messages = []
        self._rebuild_chat_rows()
        self._reset_framing()
        self._ba_on_var.set(False)
        self._story_image_text = ""
        self._censors = []
        self._cz_sel = None
        self._before_path = ""
        self._before_name_lbl.config(text="(none)")
        self._project_path = None
        self._update_title()
        self._status.config(text=f"Started {_series_title(self._series)} — open its picture")
        self._open()

    def _series_filename(self, ext: str) -> str:
        """The series part's title as a file name ("" outside a series)."""
        return _safe_filename(_series_title(self._series)) + ext if self._series else ""

    def _series_save_current(self) -> bool:
        """Save the current part to its project file (asking where, the
        first time). True if it was saved."""
        path = getattr(self, "_project_path", None)
        if not path:
            folder = (os.path.dirname(os.path.abspath(self._source_path))
                      if self._source_path and self._source_path != self._temp_source_path
                      else None)
            path = filedialog.asksaveasfilename(
                title="Save Project", defaultextension=".ccproj", initialdir=folder,
                initialfile=_safe_filename(_series_title(self._series)) + ".ccproj",
                filetypes=[("Caption Creator project", "*.ccproj")])
            if not path:
                return False
        try:
            data = self._project_dict(path)
            if data is None:
                return False
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except OSError as e:
            messagebox.showerror("Save Project", f"Couldn't save the project:\n{e}")
            return False
        self._project_path = path
        recent_store.add("projects", path)
        log.info("PROJECT_SAVE  %s", os.path.basename(path))
        return True


    def _project_dict(self, project_path: str, quiet: bool = False) -> Optional[dict]:
        fmt = self._format_var.get()
        if quiet:
            settings = self._collect_format_dict(fmt, quiet=True)
        else:
            settings = self._collect_format_dict(fmt)
        if settings is None:
            return None
        project_dir = os.path.dirname(os.path.abspath(project_path))
        source = self._source_path or ""
        if source and self._temp_source_path == source:
            # A Find Online download lives in a temp folder that's cleaned
            # up later — keep a copy beside the project instead.
            base = os.path.splitext(os.path.basename(project_path))[0]
            ext = os.path.splitext(source)[1] or ".jpg"
            kept = os.path.join(project_dir, f"{base}_source{ext}")
            if not (os.path.isfile(kept) and os.path.getsize(kept) == os.path.getsize(source)):
                shutil.copyfile(source, kept)
            source = kept
        try:
            rel = os.path.relpath(source, project_dir) if source else ""
        except ValueError:  # different drive
            rel = ""
        first, last = self._trim_range() if self._is_anim else (0, 0)
        before = self._before_path
        try:
            before_rel = os.path.relpath(before, project_dir) if before else ""
        except ValueError:
            before_rel = ""
        try:
            return {
                "before_after": {
                    "on": self._ba_on_var.get(),
                    "path": os.path.abspath(before) if before else "",
                    "path_rel": before_rel,
                    "layout": self._ba_layout_var.get(),
                    "labels": [self._ba_before_label_var.get(), self._ba_after_label_var.get()],
                    "label_size": self._ba_label_size_var.get(),
                },
                "series": dict(self._series) if self._series else None,
                "text_boxes": [dict(b) for b in self._text_boxes],
                "censors": [dict(c) for c in self._censors],
                "long_story": {"on": self._story_mode_var.get(),
                               "ending": self._story_ending,
                               "image_text": self._story_image_text},
                "app": "Caption Creator project",
                "version": 1,
                "source": os.path.abspath(source) if source else "",
                "source_rel": rel,
                "source_url": getattr(self, "_image_source_url", None),
                "image_url": getattr(self, "_image_file_url", None),
                "format": fmt,
                "format_settings": settings,
                "caption": self._text_box.get("1.0", "end-1c"),
                "chat_messages": [dict(m) for m in self._chat_messages],
                "bubble_color": self._chat_bubble_var.get(),
                "font_size": self._size_var.get(),
                "caption_width": self._width_var.get(),
                "output_size_pct": (self._output_pct_var.get()
                                    if self._output_override_var.get() else None),
                "gif_colors": (self._gif_colors_var.get()
                               if self._gif_compress_var.get() else None),
                "watermark_auto": self._wm_auto_var.get(),
                "watermark_height": self._watermark_height_var.get(),
                "trim": [first + 1, last + 1] if self._is_anim else None,
                "speed": self._speed() if self._is_anim else 1.0,
                "frame_step": self._frame_step(),
                "inline_styling": self._markup_var.get(),
                "dialogue_color": self._dialogue_color if self._dialogue_on_var.get() else None,
                "auto_contrast": self._auto_contrast_var.get(),
                "zoom": self._zoom_var.get(),
                "pan": [self._pan_x_var.get(), self._pan_y_var.get()],
                "watermark_pos": _WM_POS_CODE.get(self._wm_pos_var.get(), "bl"),
                "watermark_opacity": self._wm_opacity_var.get(),
            }
        except tk.TclError:
            if not quiet:
                messagebox.showerror("Save Project", "Fix the invalid number fields first.")
            return None

    def _save_project(self) -> None:
        if not self._source_path:
            self._toast("Save Project", "Open an image, GIF or video first.")
            return
        path = filedialog.asksaveasfilename(
            title="Save Project", defaultextension=".ccproj",
            initialfile=getattr(self, "_project_path", None) and
            os.path.basename(self._project_path) or self._series_filename(".ccproj"),
            filetypes=[("Caption Creator project", "*.ccproj")])
        if not path:
            return
        try:
            data = self._project_dict(path)
            if data is None:
                return
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except OSError as e:
            messagebox.showerror("Save Project", f"Couldn't save the project:\n{e}")
            return
        self._project_path = path
        self._update_title()
        recent_store.add("projects", path)
        log.info("PROJECT_SAVE  %s", os.path.basename(path))
        self._status.config(text=f"Saved project {os.path.basename(path)}")
        self._toast_saved(path, path, title="Project saved")

    def _open_project(self, path: Optional[str] = None, remember: bool = True) -> None:
        if path is None:
            path = filedialog.askopenfilename(
                title="Open Project", filetypes=[("Caption Creator project", "*.ccproj"),
                                                 ("All files", "*.*")])
            if not path:
                return
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("app") != "Caption Creator project":
                raise ValueError("not a Caption Creator project file")
        except (OSError, ValueError) as e:
            messagebox.showerror("Open Project", f"Couldn't open the project:\n{e}")
            return
        project_dir = os.path.dirname(os.path.abspath(path))
        source = data.get("source") or ""
        if source and not os.path.isfile(source):
            rel = os.path.join(project_dir, data.get("source_rel") or "")
            source = rel if data.get("source_rel") and os.path.isfile(rel) else ""
            if not source:
                if messagebox.askyesno(
                        "Open Project",
                        f"The project's image wasn't found:\n{data.get('source')}\n\n"
                        "Locate it?"):
                    source = filedialog.askopenfilename(title="Locate the project's image")
                if not source:
                    return
        self._load_source(source)
        if self._source_path != source:
            return  # load failed or was cancelled; it already said why
        self._image_source_url = data.get("source_url")
        self._image_file_url = data.get("image_url")
        ba = data.get("before_after") or {}
        before = ba.get("path") or ""
        if before and not os.path.isfile(before):
            rel = os.path.join(project_dir, ba.get("path_rel") or "")
            before = rel if ba.get("path_rel") and os.path.isfile(rel) else ""
        self._project_before = before
        self._apply_project(data)
        self._project_before = ""
        self._project_path = path
        self._update_title()
        if remember:
            recent_store.add("projects", path)
        log.info("PROJECT_OPEN  %s", os.path.basename(path))

    # ------------------------------------------------------------------
    # Style undo / redo — Ctrl+Z / Ctrl+Y outside the text boxes undo the
    # last changes to the look (fonts, colors, layout, framing, boxes…).
    # A snapshot (the project, minus its text) is taken a moment after each
    # change; the caption text keeps its own undo in its box.
    # ------------------------------------------------------------------
    _STYLE_UNDO_MAX = 60
    _TEXT_KEYS = ("caption", "chat_messages", "series", "long_story", "source", "source_rel",
                  "source_url", "image_url")

    def _style_snapshot(self) -> Optional[dict]:
        if not self._frames:
            return None
        # (A Find Online download is copied beside a saved project; not here.)
        temp, self._temp_source_path = self._temp_source_path, None
        try:
            data = self._project_dict(os.path.join(tempfile.gettempdir(), "undo.ccproj"),
                                      quiet=True)
        finally:
            self._temp_source_path = temp
        if data is None:
            return None
        for k in self._TEXT_KEYS:
            data.pop(k, None)
        fs = dict(data.get("format_settings") or {})
        fs.pop("header_text", None)
        fs.pop("footer_text", None)
        data["format_settings"] = fs
        return data

    def _schedule_style_snapshot(self) -> None:
        if getattr(self, "_style_restoring", False):
            return
        job = getattr(self, "_style_snap_job", None)
        if job:
            self.root.after_cancel(job)
        self._style_snap_job = self.root.after(700, self._record_style_snapshot)

    def _record_style_snapshot(self) -> None:
        self._style_snap_job = None
        try:
            snap = self._style_snapshot()
        except Exception:
            log.exception("STYLE_SNAPSHOT_ERROR")
            return
        if snap is None:
            return
        key = json.dumps(snap, sort_keys=True, default=str)
        last = getattr(self, "_style_last", None)
        if last is not None and last[0] == key:
            return
        if last is not None and last[2] == self._source_path:
            undo = self.__dict__.setdefault("_style_undo", [])
            undo.append(last)
            del undo[:-self._STYLE_UNDO_MAX]
            self._style_redo = []
        elif last is not None:
            self._style_undo, self._style_redo = [], []   # a new picture: start over
        self._style_last = (key, snap, self._source_path)

    def _style_step(self, back: bool) -> None:
        src = self.__dict__.setdefault("_style_undo" if back else "_style_redo", [])
        dst = self.__dict__.setdefault("_style_redo" if back else "_style_undo", [])
        if not src:
            self._toast("Nothing to undo" if back else "Nothing to redo", ms=1500)
            return
        target = src.pop()
        if getattr(self, "_style_last", None) is not None:
            dst.append(self._style_last)
        self._style_restoring = True
        try:
            self._apply_project(target[1], style_only=True)
        except Exception:
            log.exception("STYLE_UNDO_ERROR")
        finally:
            self.root.after(800, lambda: setattr(self, "_style_restoring", False))
        self._style_last = target
        self._status.config(text=("Undid" if back else "Redid") + " a style change "
                                 f"({len(self._style_undo)} more to undo)")

    def _on_style_undo_key(self, event, back: bool):
        w = event.widget
        cls = w.winfo_class() if hasattr(w, "winfo_class") else ""
        if cls in ("Text", "Entry", "TEntry", "Spinbox", "TSpinbox", "TCombobox"):
            return None                       # their own undo (or none)
        if self._view_var.get() != "builder":
            return None
        self._style_step(back)
        return "break"

    def _apply_project(self, data: dict, style_only: bool = False) -> None:
        """Apply a project. style_only (style undo / redo): the look only —
        the caption, title and footer text, series, long story and before
        picture stay as they are, and the snapshot replaces the format's
        working settings instead of being added as "<format> (project)"."""
        # Before the format is applied, so a Text Boxes project keeps its own.
        self._text_boxes = [dict(b) for b in data.get("text_boxes") or []]
        self._censors = [dict(c) for c in data.get("censors") or []]
        self._cz_sel = None
        self._tb_sel = 0 if self._text_boxes else None
        fmt = data.get("format") or self._format_var.get()
        settings = dict(data.get("format_settings") or {})
        twin = fmt not in self._formats and _vertical_twin_base(fmt, self._formats)
        if twin:   # an older project's "Standard (Vertical)" is Standard + Vertical
            fmt = twin
            if settings:
                settings.update(name=fmt, layout="vertical")
        if twin or (settings and settings.get("layout") != "overlay"):
            self._vertical_var.set(bool(twin) or settings.get("layout") == "vertical")
        if style_only:
            settings["header_text"] = self._header_text_box.get("1.0", "end-1c")
            settings["footer_text"] = self._footer_text_box.get("1.0", "end-1c")
            saved = self._formats.get(fmt)
            self._formats[fmt] = settings          # read by _on_format_change
            try:
                if self._format_var.get() == fmt:
                    self._on_format_change()
                else:
                    self._format_var.set(fmt)
            finally:
                if saved is not None:
                    self._formats[fmt] = saved
            self._apply_project_rest(data, style_only=True)
            return
        if settings:
            # Use the project's own snapshot of the format; if a format by
            # that name exists with different settings, keep both.
            if fmt in self._formats and _format_differs(self._formats[fmt], settings):
                fmt = f"{fmt} (project)"
                settings["name"] = fmt
            elif fmt in self._formats:
                # Same format: the switch carries the orientation, so the
                # format itself keeps its own.
                settings = dict(settings, layout=self._formats[fmt].get("layout"))
                if settings["layout"] is None:
                    del settings["layout"]
            self._formats[fmt] = settings
            self._fmt_combo.config(values=list(self._formats.keys()))
        for box in (self._header_text_box, self._footer_text_box):
            box.delete("1.0", "end")
        if self._format_var.get() == fmt:
            self._on_format_change()
        else:
            self._format_var.set(fmt)  # its trace applies the format
        for box, key in ((self._header_text_box, "header_text"),
                         (self._footer_text_box, "footer_text")):
            box.delete("1.0", "end")
            box.insert("1.0", settings.get(key, ""))
            box.edit_reset()
        self._text_box.delete("1.0", "end")
        self._text_box.insert("1.0", data.get("caption", ""))
        self._text_box.edit_reset()
        if self._view_var.get() == "editor":
            self._sync_caption_to_editor()
        self._schedule_spellcheck()
        if data.get("chat_messages"):
            self._chat_messages = [dict(m) for m in data["chat_messages"]]
            self._rebuild_chat_rows()
        self._apply_project_rest(data)

    def _apply_project_rest(self, data: dict, style_only: bool = False) -> None:
        """The part of _apply_project after the format and the text."""
        self._chat_bubble_var.set(data.get("bubble_color", "blue"))
        if data.get("font_size") is not None:
            self._size_var.set(data["font_size"])
        if data.get("caption_width") and not self._dynamic_width_var.get():
            self._width_var.set(data["caption_width"])
        self._set_output_override(data.get("output_size_pct"))
        self._set_gif_compress(data.get("gif_colors"))
        self._wm_auto_var.set(bool(data.get("watermark_auto", True)))
        self._markup_var.set(bool(data.get("inline_styling", True)))
        if data.get("dialogue_color"):
            self._dialogue_color = data["dialogue_color"]
            self._dialogue_btn.config(bg=self._dialogue_color)
        self._dialogue_on_var.set(bool(data.get("dialogue_color")))
        self._auto_contrast_var.set(bool(data.get("auto_contrast", True)))
        pan = data.get("pan") or [0.0, 0.0]
        self._zoom_var.set(float(data.get("zoom", 1.0)))
        self._pan_x_var.set(float(pan[0]))
        self._pan_y_var.set(float(pan[1]))
        self._wm_pos_var.set(_WM_POS_LABEL.get(data.get("watermark_pos", "bl"), "Bottom left"))
        self._wm_opacity_var.set(int(data.get("watermark_opacity", 100)))
        ba = data.get("before_after") or {}
        if style_only:
            self._ba_layout_var.set(ba.get("layout") or "Side by side")
            self._ba_label_size_var.set(round(float(ba.get("label_size", 28))))
            self._safe_refresh(debounce_ms=0)
            return
        before = getattr(self, "_project_before", "") or ""
        self._before_path = before
        self._before_name_lbl.config(text=_short_path(os.path.basename(before), 28)
                                     if before else "(none)")
        self._ba_layout_var.set(ba.get("layout") or "Side by side")
        labels = ba.get("labels") or ["Before", "After"]
        self._ba_before_label_var.set(labels[0])
        self._ba_after_label_var.set(labels[1] if len(labels) > 1 else "")
        self._ba_label_size_var.set(round(float(ba.get("label_size", 28))))
        self._ba_on_var.set(bool(ba.get("on")) and bool(before))
        self._set_series(data.get("series"), retitle=False)
        story = data.get("long_story") or {}
        self._story_ending = story.get("ending", _STORY_ENDING)
        self._story_image_text = story.get("image_text", "")
        self._story_mode_var.set(bool(story.get("on")))
        if not self._wm_auto_var.get() and data.get("watermark_height"):
            self._updating_wm_display = True
            try:
                self._watermark_height_var.set(data["watermark_height"])
            finally:
                self._updating_wm_display = False
        if self._is_anim:
            self._trim_updating = True
            try:
                if data.get("trim"):
                    self._trim_start_var.set(int(data["trim"][0]))
                    self._trim_end_var.set(int(data["trim"][1]))
                self._speed_var.set(f"{float(data.get('speed', 1.0)):g}")
                self._set_frame_step(int(data.get("frame_step") or 1))
            finally:
                self._trim_updating = False
            self._update_trim_info()
        self._safe_refresh(debounce_ms=0)

    # ------------------------------------------------------------------
    # Autosave & crash recovery — the session is saved as a project every
    # 30 seconds while it changes, and offered back if the app didn't close
    # normally. A clean close deletes it.
    # ------------------------------------------------------------------

    _AUTOSAVE_SECONDS = 30

    def _autosave_path(self) -> str:
        return os.path.join(BASE_DIR, "autosave", "session.ccproj")

    def _autosave_tick(self) -> None:
        self._autosave_job = self.root.after(self._AUTOSAVE_SECONDS * 1000, self._autosave_tick)
        try:
            self._autosave_now()
        except Exception:
            log.exception("AUTOSAVE_ERROR")

    def _autosave_now(self) -> None:
        self._flush_editor()
        caption = self._text_box.get("1.0", "end-1c")
        if not self._source_path and not caption.strip():
            return   # nothing worth keeping yet
        path = self._autosave_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        data = self._project_dict(path, quiet=True)
        if data is None:
            return
        data["autosave_of"] = getattr(self, "_project_path", None)
        text = json.dumps(data, indent=1, sort_keys=True)
        if text == getattr(self, "_autosave_last", None):
            return
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
        self._autosave_last = text

    def _clear_autosave(self) -> None:
        folder = os.path.dirname(self._autosave_path())
        try:
            shutil.rmtree(folder)
        except OSError:
            pass

    def _offer_autosave_restore(self) -> None:
        path = self._autosave_path()
        if not os.path.isfile(path):
            return
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            when = time.strftime("%b %d at %I:%M %p", time.localtime(os.path.getmtime(path)))
        except (OSError, ValueError):
            self._clear_autosave()
            return
        caption = (data.get("caption") or "").strip()
        what = []
        if data.get("source"):
            what.append(os.path.basename(data["source"]))
        if caption:
            what.append(f"a {len(caption.split()):,}-word caption")
        if not messagebox.askyesno(
                "Restore your work?",
                "Caption Creator didn't close normally last time.\n\n"
                f"Restore your work from {when}"
                + (f" ({' and '.join(what)})" if what else "") + "?"):
            self._clear_autosave()
            return
        log.info("AUTOSAVE_RESTORE")
        source = data.get("source") or ""
        if source and os.path.isfile(source):
            self._open_project(path, remember=False)
        else:
            self._apply_project(data)
            if source:
                messagebox.showinfo("Restore", f"The image wasn't found:\n{source}\n\n"
                                               "Your caption and settings were restored.")
        # It's a recovered session, not the autosave file itself.
        self._project_path = data.get("autosave_of")
        self._update_title()

    def _show_whats_new(self, force: bool = False) -> None:
        """The release notes for this version, shown once after an update
        (not on a fresh install), and from Settings any time."""
        version = _app_version()
        seen = recent_store.get_setting("last_seen_version")
        if not force:
            if seen == version:
                return
            recent_store.set_setting("last_seen_version", version)
            existing_user = seen is not None or any(
                recent_store.get(k) for k in ("files", "projects", "searches"))
            if not existing_user or version not in _WHATS_NEW:
                return
        self._open_settings_page("whatsnew")

    def _startup_checks(self) -> None:
        """After the window is up: offer an autosaved session, then show
        what's new after an update, then start autosaving."""
        try:
            self._offer_autosave_restore()
        except Exception:
            log.exception("AUTOSAVE_RESTORE_ERROR")
        # Nothing restored: the start page (unless turned off).
        if (recent_store.get_setting("show_home", True) and not self._frames
                and not self._text_box.get("1.0", "end-1c").strip()):
            self._show_home()
        try:
            self._show_whats_new()
        except Exception:
            log.exception("WHATS_NEW_ERROR")
        self._autosave_job = self.root.after(self._AUTOSAVE_SECONDS * 1000, self._autosave_tick)

    def _fit_to_da_limit(self) -> None:
        """Find the highest-quality output settings whose GIF fits under
        the chosen site's GIF upload cap, then apply them. Quality is given up in
        order of how little it shows: first output size (down to the
        1280x720 floor), then palette colors. Each candidate is sized from a
        short sample (see _sampled_gif_bytes); the normal full estimate
        confirms the result once the settings are applied."""
        if self._fit_running or not self._frames:
            return
        raw = self._gather_raw_params()
        if raw is None:
            return
        self._fit_running = True
        self._fit_btn.config(state="disabled")
        base_text = self._size_est_label.cget("text")
        limit = self._site_limit("gif") or _DA_MAX_UPLOAD_BYTES
        cap = _limit_label(limit)
        self._size_est_label.config(text=f"Finding settings that fit under {cap}…")

        deferred_path, deferred_kind = self._deferred_path, self._deferred_kind
        is_video = bool(self._is_video)   # the export dithers video sources
        first, last = self._trim_range()
        speed = self._speed()
        step0 = self._frame_step()
        count = last - first + 1
        # Enough frames to sample from after thinning to every 4th.
        n_src = _GIF_SIZE_SAMPLE_FRAMES * 4
        frames = None if deferred_path else self._frames[first:last + 1][:n_src]
        base_durations = (None if deferred_path else
                          _retime_delays(self._durations[first:last + 1], speed))
        fps = self._export_fps() * speed
        fw, fh = raw["frame_size"]
        current_pct = raw["output_size_pct"] if raw["output_override"] else None
        target = limit * 0.95  # headroom for sampling error
        px_cap = _DA_MAX_GIF_PIXELS if self._site_var.get() == "DeviantArt" else None

        def _search() -> dict:
            """{"fit": (pct, colors, step)} when quality settings alone get
            under the cap; else {"drop": (pct, colors, step) or None,
            "shorten": frames to keep} — the two ways left, for the user."""
            src, src_durations = frames, base_durations
            if src is None:
                src = []
                for i, f in enumerate(_iter_frames_from_path(deferred_path, deferred_kind)):
                    if i < first:
                        continue
                    if len(src) >= n_src:
                        break
                    src.append(f)
                # A video has no per-frame delays (PIL can't open it); it's
                # timed by its fps, as the export does.
                src_durations = (None if deferred_kind == "mp4" else
                                 _retime_delays(_file_delays(deferred_path)[first:last + 1],
                                                speed))

            def real_step(step: int) -> int:
                if src_durations:
                    return step
                # fps-timed: the export also drops frames above GIF's 50fps.
                return step * max(1, math.ceil(fps / step / _GIF_MAX_FPS))

            def size_at(pct: int, colors: int, step: int = step0, frames_n: int = count) -> int:
                kwargs, _ = _resolve_composite_kwargs(
                    dict(raw, output_override=True, output_size_pct=pct))
                durs = _merge_delays(src_durations, step) if src_durations else None
                step = real_step(step)
                return _sampled_gif_bytes(src[::step], kwargs, durs, fps / step,
                                          colors if colors < 256 else None,
                                          math.ceil(frames_n / step), dither=is_video)

            def pixels_at(pct: int, step: int = step0, frames_n: int = count) -> int:
                kwargs, _ = _resolve_composite_kwargs(
                    dict(raw, output_override=True, output_size_pct=pct))
                tw, th = _panel_total_size(fw, fh, kwargs["cap_width"], kwargs["layout"])
                _s, w, h = _output_scale(tw, th, True, pct)
                return w * h * math.ceil(frames_n / real_step(step))

            def fits(pct: int, colors: int, step: int = step0, frames_n: int = count) -> bool:
                if px_cap and pixels_at(pct, step, frames_n) > px_cap:
                    return False
                return size_at(pct, colors, step, frames_n) <= target

            hi = current_pct
            if hi is None:
                kwargs, _ = _resolve_composite_kwargs(raw)
                hi = _default_output_pct(fw, fh, kwargs["cap_width"], kwargs["layout"])
            if fits(0, 256):
                lo, best = 0, 0  # binary search the largest size that fits
                while lo <= hi:
                    mid = (lo + hi) // 2
                    if fits(mid, 256):
                        best, lo = mid, mid + 1
                    else:
                        hi = mid - 1
                return {"fit": (best, 256, step0)}
            for colors in (128, 96, 64, 48, 32):
                if fits(0, colors):
                    return {"fit": (0, colors, step0)}
            # Still too big: drop frames (whole clip, choppier) or shorten it
            # (smooth, less of it). Work out both so the user can choose.
            drop = None
            for step in range(step0 + 1, 5):
                for colors in (256, 128, 64, 32):
                    if fits(0, colors, step):
                        drop = (0, colors, step)
                        break
                if drop:
                    break
            full = size_at(0, 32)
            keep = max(2, int(count * target / max(1, full) * 0.97))
            if px_cap:
                keep = min(keep, max(2, int(count * px_cap / max(1, pixels_at(0)))))
            while keep > 2 and not fits(0, 32, step0, keep):
                keep = int(keep * 0.9)
            return {"drop": drop, "shorten": min(keep, count - 1)}

        def _run() -> None:
            try:
                result = _search()
            except Exception:
                log.exception("FIT_DA_LIMIT_ERROR")
                result = "error"
            self.root.after(0, lambda r=result: _done(r))

        def _done(result) -> None:
            self._fit_running = False
            self._fit_btn.config(state="normal")
            if result == "error":
                self._size_est_label.config(text=base_text)
                messagebox.showerror(f"Fit under {cap}", "Couldn't work out smaller settings — "
                                     "see caption_creator_crash.log.")
                return
            if "fit" not in result:
                self._size_est_label.config(text=base_text)
                choice = self._fit_fallback_choice(cap, result["drop"], result["shorten"],
                                                   first, count)
                if choice == "drop":
                    pct, colors, step = result["drop"]
                elif choice == "shorten":
                    pct, colors, step = 0, 32, step0
                    self._trim_end_var.set(first + result["shorten"])
                else:
                    return
            else:
                pct, colors, step = result["fit"]
            log.info("FIT_DA_LIMIT  pct=%d colors=%d step=%d", pct, colors, step)
            self._set_output_override(pct)
            if colors < 256:
                self._set_gif_compress(colors)
            if step != step0:
                self._set_frame_step(step)
            self._size_est_label.config(text="Est. size: recalculating…", foreground="#888")

        threading.Thread(target=_run, daemon=True).start()

    def _fit_fallback_choice(self, cap: str, drop: Optional[tuple], keep: int,
                             first: int, count: int) -> str:
        """Even the smallest size at 32 colors is over the cap (or, on
        DeviantArt, still too many pixels x frames): ask whether
        to drop frames or shorten the clip. Returns "drop", "shorten" or
        "cancel"."""
        durs = (None if self._deferred_path else
                _retime_delays(self._durations[first:first + count], self._speed()))
        fps = self._export_fps() * self._speed()

        def secs(n: int) -> float:
            return sum(durs[:n]) / 1000 if durs else n / fps

        dlg = tk.Toplevel(self.root)
        dlg.title(f"Fit under {cap}")
        dlg.transient(self.root)
        dlg.resizable(False, False)
        body = ttk.Frame(dlg, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(body, wraplength=420, justify="left",
                  text=f"Even at the smallest size (1280×720) with 32 colors, this GIF is "
                       f"still over {cap}"
                       + (" or has too many frames for DeviantArt to show"
                          if self._site_var.get() == "DeviantArt" else "")
                       + ". Two ways to get it under:").pack(anchor="w")
        result = ["cancel"]

        def _pick(v: str) -> None:
            result[0] = v
            dlg.destroy()

        options = ttk.Frame(body)
        options.pack(anchor="w", fill="x", pady=(10, 0))
        if drop:
            _pct, colors, step = drop
            nth = {2: "2nd", 3: "3rd", 4: "4th"}[step]
            ttk.Button(options, text="Drop frames", style="Accent.TButton",
                       command=lambda: _pick("drop")).grid(row=0, column=0, sticky="ew",
                                                           pady=3)
            ttk.Label(options, wraplength=300, justify="left",
                      text=f"Keep every {nth} frame ({colors} colors). Plays all "
                           f"{secs(count):.1f}s, a little choppier.").grid(
                row=0, column=1, sticky="w", padx=(10, 0))
        ttk.Button(options, text="Shorten it", command=lambda: _pick("shorten")).grid(
            row=1, column=0, sticky="ew", pady=3)
        ttk.Label(options, wraplength=300, justify="left",
                  text=f"Keep the first {keep} frames ({secs(keep):.1f}s of "
                       f"{secs(count):.1f}s), smooth. You can move the Frames range "
                       "afterwards to keep a different part.").grid(
            row=1, column=1, sticky="w", padx=(10, 0))
        ttk.Button(body, text="Cancel", command=lambda: _pick("cancel")).pack(
            anchor="e", pady=(12, 0))
        dlg.protocol("WM_DELETE_WINDOW", lambda: _pick("cancel"))
        dlg.grab_set()
        self.root.wait_window(dlg)
        return result[0]

    def _card_bg(self) -> str:
        bg = self._style.lookup("Card.TFrame", "background")
        return bg or self.root.cget("bg")

    def _draw_empty_preview(self) -> None:
        """Friendly prompt in the empty Caption Builder preview."""
        c = self._canvas
        c.delete("empty")
        cw, ch = c.winfo_width(), c.winfo_height()
        if cw <= 1 or self._cache:
            return
        colors = themes.accent(self._theme_name)
        accent = colors["accent"]
        c.create_text(cw // 2, ch // 2 - 40, text="🖼", font=(themes.UI_FONT_FAMILY, 40),
                      fill=accent, tags=("empty",))
        c.create_text(cw // 2, ch // 2 + 14, text="Drop an image, GIF or MP4 here",
                      font=(themes.UI_FONT_FAMILY, 15, "bold"), fill=colors["canvas_fg"], tags=("empty",))
        c.create_text(cw // 2, ch // 2 + 44,
                      text="or use 📂 Open…  /  🔎 Find Online… in the toolbar",
                      font=(themes.UI_FONT_FAMILY, 11), fill=colors["canvas_muted"], tags=("empty",))

    def _update_title(self) -> None:
        name = None
        if getattr(self, "_project_path", None):
            name = os.path.basename(self._project_path)
        elif self._source_path and self._source_path != self._temp_source_path:
            name = os.path.basename(self._source_path)
        elif self._source_path:
            name = "image from Find Online"
        if self._series:
            name = f"{_series_title(self._series)}" + (f" ({name})" if name else "")
        self.root.title(f"Caption Creator — {name}" if name else "Caption Creator")

    def _redraw(self) -> None:
        if not self._cache:
            if self._view_var.get() == "builder":
                self._update_wall_items()  # background still fills an empty preview
                self._draw_empty_preview()
            return
        if self._view_var.get() == "editor":
            if self._anim_idx == 0:
                self._update_editor_preview()
            return  # the builder canvas isn't showing
        img = self._cache[self._anim_idx]
        cw = max(self._canvas.winfo_width(), 10)
        ch = max(self._canvas.winfo_height(), 10)
        if (cw, ch) != self._disp_size:
            self._disp_cache = {}
            self._disp_size = (cw, ch)
        # Downscaling a full-size frame takes ~30ms — most of a GIF frame's
        # duration — so each frame is resized once per canvas size and
        # reused on every later loop of the animation.
        disp = self._disp_cache.get(self._anim_idx)
        if disp is None:
            scale = min(cw / img.width, ch / img.height, 1.0)
            disp = img.resize((max(1, int(img.width * scale)),
                               max(1, int(img.height * scale))), Image.LANCZOS)
            self._disp_cache[self._anim_idx] = disp
        self._preview_pil_img = disp  # kept for the color-eyedropper to sample from
        self._tk_img = ImageTk.PhotoImage(disp)
        self._canvas.delete("all")
        self._update_wall_items()  # app background (if any) underneath
        self._canvas.create_image(cw // 2, ch // 2, anchor="center", image=self._tk_img,
                                  tags=("img",))
        if self._text_boxes and self._overlay_mode():
            self._tb_draw_selection()
            if self._tb_drag:
                self._tb_draw_guides(self._tb_guides)
        if self._censors:
            self._cz_draw()

    def _start_anim(self) -> None:
        self._anim_step()

    def _anim_step(self) -> None:
        if not self._cache or not self._is_anim:
            return
        t0 = time.perf_counter()
        self._redraw()
        # Wait out the rest of the frame's duration, not all of it on top of
        # the time spent drawing — otherwise the preview plays slower than
        # the real GIF.
        spent_ms = int((time.perf_counter() - t0) * 1000)
        durs = (self._play_durations if len(self._play_durations) == len(self._cache)
                else self._durations)
        frame_ms = durs[self._anim_idx] if self._anim_idx < len(durs) else 100
        delay = max(1, max(20, frame_ms) - spent_ms)
        self._anim_idx = (self._anim_idx + 1) % len(self._cache)
        self._anim_id = self.root.after(delay, self._anim_step)

    def _stop_anim(self) -> None:
        if self._anim_id:
            self.root.after_cancel(self._anim_id)
            self._anim_id = None


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def _confirm_adult(root: tk.Tk) -> bool:
    """One-time adults-only (18+) notice, shown before the main window is
    built so nothing else pops up over it. Returns True to continue."""
    if recent_store.get_setting("adult_confirmed", False):
        return True
    dlg = tk.Toplevel(root)
    dlg.title("Caption Creator — Adults only")
    dlg.resizable(False, False)
    body = ttk.Frame(dlg, padding=22)
    body.pack(fill="both", expand=True)
    # Plain UI font regardless of theme (Bimbo's display font makes "18+"
    # read like "18k") — this notice has to be unmistakable.
    plain = themes.UI_FONT_FAMILY
    ttk.Label(body, text="🔞  Adults only (18+)", font=(plain, 14, "bold")).pack(anchor="w")
    ttk.Label(body, wraplength=440, justify="left", font=(plain, 10), text=(
        "Caption Creator is made for adult (NSFW) caption art and is intended for a "
        "mature audience.\n\n"
        "• Find Online searches adult websites and can show explicit images.\n"
        "• The AI writer and assistant can write sexually explicit stories, and AI "
        "video can be set to allow explicit content.\n"
        "• Nothing involving minors or childlike characters is ever made — the AI "
        "features refuse it.\n\n"
        "Please continue only if you are 18 or older (or the age of majority where you "
        "live) and viewing adult content is legal for you."
    )).pack(anchor="w", pady=(10, 16))
    result = [False]

    def _answer(ok: bool) -> None:
        result[0] = ok
        dlg.destroy()

    btns = ttk.Frame(body)
    btns.pack(anchor="e")
    ttk.Button(btns, text="Exit", command=lambda: _answer(False)).pack(side="right")
    ok_btn = ttk.Button(btns, text="I'm 18 or older — continue", style="Accent.TButton",
                        command=lambda: _answer(True))
    ok_btn.pack(side="right", padx=(0, 8))
    dlg.protocol("WM_DELETE_WINDOW", lambda: _answer(False))
    dlg.update_idletasks()
    sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
    dlg.geometry(f"+{(sw - dlg.winfo_width()) // 2}+{(sh - dlg.winfo_height()) // 3}")
    dlg.lift()
    dlg.focus_force()
    ok_btn.focus_set()
    dlg.grab_set()
    root.wait_window(dlg)
    if result[0]:
        recent_store.set_setting("adult_confirmed", True)
        log.info("ADULT_CONFIRMED")
    return result[0]


def main() -> None:
    # TkinterDnD.Tk is a tk.Tk with the tkdnd extension loaded — needed for
    # dropping files onto the window (see CaptionApp._setup_drop_target).
    root = TkinterDnD.Tk() if TkinterDnD is not None else tk.Tk()
    # Comfortable default size, centered (smaller screens get most of it).
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    w, h = min(1320, sw - 60), min(820, sh - 100)
    root.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 2 - 20)}")

    # logo.png is the window/taskbar icon shown top-left next to the title —
    # separate from assets/icon.png, which is only used for the .exe/shortcut
    # icon (baked in at build time, see packaging/build.spec).
    logo_path = os.path.join(RESOURCE_DIR, "assets", "logo.png")
    if os.path.isfile(logo_path):
        try:
            logo_img = Image.open(logo_path).convert("RGBA")
            logo_img.thumbnail((256, 256), Image.LANCZOS)
            # Kept as a local var, not GC'd — this frame stays on the stack
            # for the app's whole lifetime, since mainloop() blocks below.
            logo_photo = ImageTk.PhotoImage(logo_img)
            root.iconphoto(True, logo_photo)
        except Exception:
            log.warning("LOGO_LOAD_ERROR", exc_info=True)

    # Adults only: ask once, before the main window is built or shown.
    root.withdraw()
    themes.apply(root, ttk.Style(root), themes.load_theme())
    if not _confirm_adult(root):
        root.destroy()
        return
    app = CaptionApp(root)
    root.deiconify()
    root.after(700, app._startup_checks)
    root.mainloop()


def _run_export_worker(job_path: str) -> None:
    """Run _export_worker_main, recording the outcome in the crash log. The
    worker's console closes as soon as the process exits, so on failure the
    traceback is logged and the window held open until Enter is pressed —
    otherwise the GUI could only report that *something* went wrong."""
    t0 = time.perf_counter()
    try:
        _export_worker_main(job_path)
    except KeyboardInterrupt:
        log.info("EXPORT_CANCELLED  (console interrupted)")
        sys.exit(1)
    except Exception:
        log.exception("EXPORT_WORKER_ERROR")
        traceback.print_exc()
        try:
            input("\nExport failed — details were saved to caption_creator_crash.log."
                  "\nPress Enter to close this window.")
        except (EOFError, OSError):
            pass
        sys.exit(1)
    log.info("EXPORT_DONE  elapsed=%.1fs", time.perf_counter() - t0)


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--export-worker":
        _run_export_worker(sys.argv[2])
    else:
        main()
