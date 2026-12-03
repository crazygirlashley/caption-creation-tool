"""UI color themes — "basic" (native ttk look, no palette — the app's
original appearance) plus any number of custom color palettes loaded from
JSON files in the themes/ folder, mirroring how formats/ works: drop a new
theme JSON in and it shows up in the Theme menu next time it's opened, no
code changes needed. Only the built-in themes (see _CORE_THEME_NAMES) are
tracked in git by default — anything else you add stays personal.
themes/Basic.json is the one exception: it ships for reference only (see
the skip in _load_palettes_from_disk) and never appears as a selectable
option, since "Basic" means the native theme, not a fixed palette.

A palette can optionally set "font" to a font family name (e.g. Bimbo
uses "Aardvark Cafe") to also re-font the whole UI while that theme is
active — falls back to the app's normal font if the requested one isn't
installed.

Persisted choice goes to ui_settings.json; "Dark" is the default for a
fresh install.

Two mechanisms cover the whole UI:
- ttk.Style configuration re-themes every ttk widget instantly and stays
  live for the app's whole lifetime, including widgets not built yet.
- tk's option database (root.option_add) supplies default colors for
  classic (non-ttk) widgets, but only takes effect at widget *creation*
  time — a plain tk.Frame/tk.Text built before a theme switch keeps its
  old colors until something explicitly reconfigures it. CaptionApp
  handles that for the handful of classic-tk containers it holds direct
  references to (see CaptionApp._apply_theme); anything else (e.g. a
  dialog that isn't currently open) just picks up the new theme correctly
  the next time it's built.
"""

import filecmp
import json
import os
import shutil
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
from typing import Optional

from app_paths import BASE_DIR, RESOURCE_DIR

_SETTINGS_PATH = os.path.join(BASE_DIR, "ui_settings.json")
_THEMES_DIR = os.path.join(BASE_DIR, "themes")

DEFAULT_THEME = "Dark"

# Themes shipped with the app — overwriting one of these locally is fine,
# but only these are pushed/committed to the repo by default (see
# .gitignore). Any other themes/*.json you drop in is personal, same as
# formats/. "Basic" ships as a JSON too, but only for reference — see the
# name.lower() == "basic" skip in _load_palettes_from_disk.
_CORE_THEME_NAMES = {"Basic", "Dark", "Bimbo", "Sissy", "Hypno", "Pink Pill",
                     "Goth", "French Maid"}

# "Bimbo" was called "Bubblegum" before 0.1.8 — the old built-in file is
# replaced by Bimbo.json (unless it was customized) and a saved choice of
# "Bubblegum" now means "Bimbo".
_RENAMED_THEMES = {"Bubblegum": "Bimbo"}
_LEGACY_BUBBLEGUM = {
    "name": "Bubblegum", "bg": "#f29ad8", "panel": "#ffffff", "input_bg": "#ffffff",
    "hover": "#ffd1ea", "border": "#d6559e", "fg": "#7a1f56", "muted_fg": "#a8578b",
    "select_bg": "#ff6fb8", "font": "Aardvark Cafe",
}

# Every custom palette JSON must define all of these — a value picked for
# every color role used somewhere in the UI (see _apply_custom_ttk /
# _apply_options). A file missing one is skipped rather than crashing the
# app over a hand-edited typo.
_REQUIRED_KEYS = ("bg", "panel", "input_bg", "hover", "border", "fg", "muted_fg", "select_bg")
# Optional: the highlight color for primary actions and the selected view.
# A palette without them falls back to these.
_ACCENT_DEFAULTS = {"accent": "#c45ab3", "accent_fg": "#ffffff", "accent_hover": "#d877c6",
                    # Backdrop behind the Caption Builder's preview, and the
                    # text drawn on it when it's empty.
                    "canvas": "#2b2b2b", "canvas_fg": "#e8e8e8", "canvas_muted": "#b8b8b8"}

# Fonts for the whole UI (when installed): a clean sans at a comfortable
# size, plus a larger weight for section headings.
UI_FONT_FAMILY = "Segoe UI"
UI_FONT_SIZE = 10

# Classic (non-ttk) widget colors for "basic" — Windows symbolic system
# color names, so it matches whatever the user's own OS theme/contrast
# settings already are, same as this app's look before themes existed.
_BASIC_CLASSIC = {"bg": "SystemButtonFace", "input_bg": "SystemWindow", "fg": "SystemWindowText"}

# The ttk theme name in effect before this module ever touched it —
# captured on the first apply() call so "basic" can restore it exactly,
# whatever it happens to be on this system (typically "vista" on Windows).
_native_ttk_theme = None

_palettes_cache: Optional[dict] = None


def _read_json(path: str) -> Optional[dict]:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _ensure_themes_seeded() -> None:
    """Keep themes/ (under BASE_DIR) supplied with the built-in themes
    bundled alongside the frozen app (RESOURCE_DIR): copy any that are
    missing, and replace an older copy of a built-in when the bundled one
    has a higher "version" — that's how reworked built-in themes reach
    existing installs. Also retires the pre-0.1.8 "Bubblegum" file (now
    "Bimbo") when it's the unmodified original. No-op when running from
    source, where the two dirs are the same."""
    os.makedirs(_THEMES_DIR, exist_ok=True)
    seed_dir = os.path.join(RESOURCE_DIR, "themes")
    if os.path.isdir(seed_dir) and os.path.abspath(seed_dir) != os.path.abspath(_THEMES_DIR):
        for fname in os.listdir(seed_dir):
            src = os.path.join(seed_dir, fname)
            dest = os.path.join(_THEMES_DIR, fname)
            if not os.path.exists(dest):
                shutil.copy(src, dest)
                continue
            if not fname.lower().endswith(".json"):
                # A built-in theme's background image or GIF (or CREDITS):
                # replace it when the bundled copy differs, so a reworked
                # background reaches existing installs too.
                try:
                    if not filecmp.cmp(src, dest, shallow=False):
                        shutil.copy(src, dest)
                except OSError:
                    pass
                continue
            bundled, installed = _read_json(src) or {}, _read_json(dest) or {}
            if bundled.get("version", 1) > installed.get("version", 1):
                shutil.copy(src, dest)
    legacy = os.path.join(_THEMES_DIR, "Bubblegum.json")
    if os.path.exists(legacy) and os.path.exists(os.path.join(_THEMES_DIR, "Bimbo.json")):
        if _read_json(legacy) == _LEGACY_BUBBLEGUM:
            try:
                os.remove(legacy)
            except OSError:
                pass


def _load_palettes_from_disk() -> dict:
    """Scan themes/ dir and return {name: palette_dict} for every valid
    theme JSON. A palette's "font" field is optional — a UI font family to
    switch to while that theme is active (see _set_ui_font); omit it to
    leave the font alone."""
    _ensure_themes_seeded()
    result = {}
    if not os.path.isdir(_THEMES_DIR):
        return result
    for fname in sorted(os.listdir(_THEMES_DIR)):
        if not fname.lower().endswith(".json"):
            continue
        try:
            with open(os.path.join(_THEMES_DIR, fname), encoding="utf-8") as fh:
                data = json.load(fh)
            if not all(k in data for k in _REQUIRED_KEYS):
                continue
            name = data.get("name") or os.path.splitext(fname)[0]
            if name.lower() == "basic":
                # Reserved — "Basic" means "use the native ttk theme with no
                # overrides", which isn't expressible as a fixed palette.
                # themes/Basic.json exists only as a reference for what
                # that native look approximates in hex, not a loadable option.
                continue
            palette = {k: data[k] for k in _REQUIRED_KEYS}
            for key, default in _ACCENT_DEFAULTS.items():
                palette[key] = data.get(key, default)
            if data.get("font"):
                palette["font"] = data["font"]
            bg = _theme_background_from(data)
            if bg:
                palette["background"] = bg
            result[name] = palette
        except Exception:
            continue
    return result


def get_palettes(force_reload: bool = False) -> dict:
    """{name: palette_dict} for every theme currently in themes/. Cached
    after the first call — pass force_reload=True (done whenever the
    Settings menu opens) to pick up files added since."""
    global _palettes_cache
    if _palettes_cache is None or force_reload:
        _palettes_cache = _load_palettes_from_disk()
    return _palettes_cache


def load_theme() -> str:
    try:
        with open(_SETTINGS_PATH, encoding="utf-8") as f:
            name = json.load(f).get("theme")
    except (FileNotFoundError, json.JSONDecodeError):
        return DEFAULT_THEME
    if name not in get_palettes():
        name = _RENAMED_THEMES.get(name, name)
    if name == "basic" or name in get_palettes():
        return name
    return DEFAULT_THEME


def save_theme(name: str) -> None:
    with open(_SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump({"theme": name}, f)


def classic_colors(name: str) -> dict:
    """{"bg", "input_bg", "fg"} for the classic-tk widgets CaptionApp
    recolors by hand on a live theme switch."""
    palettes = get_palettes()
    if name in palettes:
        c = palettes[name]
        return {"bg": c["bg"], "input_bg": c["input_bg"], "fg": c["fg"]}
    return dict(_BASIC_CLASSIC)


def apply(root: tk.Tk, style: ttk.Style, name: str) -> None:
    """Apply name ("basic" or a theme name from themes/) to every ttk widget
    and set the tk option database so classic widgets created from this
    point on match."""
    global _native_ttk_theme
    if _native_ttk_theme is None:
        _native_ttk_theme = style.theme_use()

    palettes = get_palettes()
    if name in palettes:
        c = palettes[name]
        _apply_custom_ttk(style, c)
        _apply_options(root, c)
        _set_ui_font(root, c.get("font"))
    else:
        style.theme_use(_native_ttk_theme)
        _apply_options(root, None)
        _set_ui_font(root, None)
    _apply_layout_styles(style, palettes.get(name))


_BACKGROUND_MODES = ("fit", "tile")


def _theme_background_from(data: dict) -> Optional[dict]:
    """A theme's optional background image or GIF:
        "background": file name (next to the theme JSON) or full path
        "background_mode": "fit" (fill the area, cropping) or "tile" (repeat)
        "background_dim": 0-0.85, fades it toward the theme's bg color
        "background_animate": false to keep a GIF still
        "background_scale": resize the image first (e.g. 0.5 for a pattern)
        "background_gap": px of theme color between tiles
        "background_stagger": shift every other row of tiles half a tile
    Returns None when unset or the file is missing."""
    ref = data.get("background")
    if not ref or not isinstance(ref, str):
        return None
    path = ref if os.path.isabs(ref) else os.path.join(_THEMES_DIR, ref)
    if not os.path.isfile(path):
        return None
    mode = data.get("background_mode", "fit")
    try:
        dim = max(0.0, min(0.85, float(data.get("background_dim", 0.0))))
    except (TypeError, ValueError):
        dim = 0.0
    def _num(key: str, default: float, lo: float, hi: float) -> float:
        try:
            return max(lo, min(hi, float(data.get(key, default))))
        except (TypeError, ValueError):
            return default

    return {"path": path, "mode": mode if mode in _BACKGROUND_MODES else "fit",
            "dim": dim, "animate": bool(data.get("background_animate", True)),
            "scale": _num("background_scale", 1.0, 0.05, 4.0),
            "gap": int(_num("background_gap", 0, 0, 400)),
            "stagger": bool(data.get("background_stagger", False))}


def theme_background(name: str) -> Optional[dict]:
    """{"path", "mode", "dim", "animate"} for the theme's own background,
    or None if it has none."""
    return get_palettes().get(name, {}).get("background")


def accent(name: str) -> dict:
    """The optional colors (accent, accent_fg, accent_hover, canvas,
    canvas_fg, canvas_muted) for a theme, with defaults for Basic — for the
    few classic widgets the app colors itself."""
    return {k: get_palettes().get(name, {}).get(k, v) for k, v in _ACCENT_DEFAULTS.items()}


def _apply_layout_styles(style: ttk.Style, c: Optional[dict]) -> None:
    """Spacing, fonts and the named styles the app uses (Accent.TButton,
    Heading.TLabel, Muted.TLabel, Card.TFrame, the view toggle) — applied
    on every theme, including Basic, so all of them get the same roomier,
    clearer layout."""
    a = {**_ACCENT_DEFAULTS, **(c or {})}
    style.configure("TButton", padding=(12, 5))
    style.configure("TMenubutton", padding=(10, 5))
    style.configure("TNotebook.Tab", padding=(8, 5))  # five Builder tabs fit the 350px panel
    style.configure("TCombobox", padding=(4, 3))
    style.configure("TSpinbox", padding=(4, 3))
    style.configure("TEntry", padding=(4, 3))

    style.configure("Heading.TLabel", font=(_ui_family(), UI_FONT_SIZE + 2, "bold"))
    style.configure("Muted.TLabel", foreground=(c or {}).get("muted_fg", "#6b6b6b"))
    style.configure("Small.TButton", padding=(8, 3))
    style.configure("Small.TMenubutton", padding=(6, 3))

    # Primary action: filled with the accent color.
    style.configure("Accent.TButton", padding=(14, 6), font=(_ui_family(), UI_FONT_SIZE, "bold"))
    if c is not None:
        style.configure("Accent.TButton", background=a["accent"], foreground=a["accent_fg"],
                        bordercolor=a["accent"], lightcolor=a["accent"], darkcolor=a["accent"])
        style.map("Accent.TButton",
                  background=[("disabled", c["panel"]), ("pressed", a["accent"]),
                              ("active", a["accent_hover"])],
                  foreground=[("disabled", c["muted_fg"])])
        # Editor / Caption Builder toggle: the selected view lights up.
        style.configure("View.Toolbutton", padding=(14, 5), background=c["panel"],
                        foreground=c["fg"], bordercolor=c["border"], relief="flat",
                        font=(_ui_family(), UI_FONT_SIZE, "bold"))
        style.map("View.Toolbutton",
                  background=[("selected", a["accent"]), ("active", c["hover"])],
                  foreground=[("selected", a["accent_fg"])])
        # Sidebar menu (the Settings page): quiet until hovered or chosen.
        style.configure("Nav.Toolbutton", padding=(12, 7), anchor="w", relief="flat",
                        background=c["bg"], foreground=c["fg"], bordercolor=c["bg"],
                        font=(_ui_family(), UI_FONT_SIZE))
        style.map("Nav.Toolbutton",
                  background=[("selected", a["accent"]), ("active", c["hover"])],
                  foreground=[("selected", a["accent_fg"])],
                  bordercolor=[("selected", a["accent"])])
        style.configure("Card.TFrame", background=c["panel"])
        style.configure("Card.TLabel", background=c["panel"], foreground=c["fg"])
        style.configure("CardMuted.TLabel", background=c["panel"], foreground=c["muted_fg"])
        style.configure("Card.TLabelframe", background=c["panel"], bordercolor=c["border"])
        style.configure("Card.TLabelframe.Label", background=c["panel"], foreground=c["fg"],
                        font=(_ui_family(), UI_FONT_SIZE, "bold"))
        style.configure("Card.TCheckbutton", background=c["panel"], foreground=c["fg"])
        style.map("Card.TCheckbutton", background=[("active", c["panel"])])
        # clam draws an unticked box / unselected radio as a solid white
        # square/dot and a selected radio as a ring, which on a dark theme
        # reads backwards ("on" looks off). Off is an empty field-colored
        # box; on fills with the accent.
        for name in ("TCheckbutton", "Card.TCheckbutton", "TRadiobutton"):
            style.configure(name, indicatorbackground=c["input_bg"],
                            indicatorforeground=a["accent_fg"],
                            upperbordercolor=c["muted_fg"], lowerbordercolor=c["muted_fg"])
            style.map(name,
                      indicatorbackground=[("disabled", c["bg"]), ("selected", a["accent"]),
                                           ("pressed", c["hover"])],
                      upperbordercolor=[("selected", a["accent"])],
                      lowerbordercolor=[("selected", a["accent"])])
        style.configure("TButton", focuscolor=c["border"], focusthickness=1)
        style.configure("TProgressbar", background=a["accent"], troughcolor=c["input_bg"],
                        bordercolor=c["border"], lightcolor=a["accent"], darkcolor=a["accent"])
        style.map("TNotebook.Tab", foreground=[("selected", a["accent"]), ("active", c["fg"])],
                  background=[("selected", c["bg"]), ("active", c["hover"])])
        style.configure("TScrollbar", arrowsize=12, gripcount=0)
    else:
        style.configure("View.Toolbutton", padding=(14, 5), font=(_ui_family(), UI_FONT_SIZE, "bold"))
        style.configure("Nav.Toolbutton", padding=(12, 7), anchor="w",
                        font=(_ui_family(), UI_FONT_SIZE))
        for name in ("Card.TFrame", "Card.TLabel", "CardMuted.TLabel", "Card.TLabelframe",
                     "Card.TCheckbutton"):
            style.configure(name, background="SystemButtonFace")
        style.configure("Card.TLabelframe.Label", font=(_ui_family(), UI_FONT_SIZE, "bold"))
        style.configure("CardMuted.TLabel", foreground="#6b6b6b")


# ---------------------------------------------------------------------------
# Making your own themes (Settings → Theme → Theme editor). A custom theme is
# just another themes/*.json, so it behaves exactly like a built-in one.
# ---------------------------------------------------------------------------

# Every color role, with the name the theme editor shows for it.
COLOR_ROLES = (
    ("bg", "Window background"), ("panel", "Panels & buttons"), ("input_bg", "Text boxes"),
    ("hover", "Hover"), ("border", "Borders"), ("fg", "Text"), ("muted_fg", "Hints & labels"),
    ("select_bg", "Selected text"), ("accent", "Accent (main buttons)"),
    ("accent_fg", "Text on accent"), ("accent_hover", "Accent hover"),
    ("canvas", "Preview backdrop"), ("canvas_fg", "Preview text"),
    ("canvas_muted", "Preview hints"),
)


def _rgb(h: str) -> tuple:
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, round(c))) for c in rgb)


def mix(a: str, b: str, t: float) -> str:
    """The color t of the way from a to b."""
    ra, rb = _rgb(a), _rgb(b)
    return _hex(x + (y - x) * t for x, y in zip(ra, rb))


def luma(color: str) -> float:
    r, g, b = _rgb(color)
    return 0.299 * r + 0.587 * g + 0.114 * b


def derive_palette(bg: str, fg: str, accent: str) -> dict:
    """A whole palette from three colors: the window background, the text
    and the accent. Light or dark themes both come out readable."""
    dark = luma(bg) < 128
    lift = "#ffffff" if not dark else "#000000"   # toward the panels' side
    panel = mix(bg, "#ffffff", 0.55) if not dark else mix(bg, "#ffffff", 0.07)
    return {
        "bg": bg,
        "panel": panel,
        "input_bg": mix(bg, "#ffffff", 0.85) if not dark else mix(bg, "#000000", 0.25),
        "hover": mix(panel, accent, 0.15),
        "border": mix(bg, fg, 0.3),
        "fg": fg,
        "muted_fg": mix(fg, bg, 0.4),
        "select_bg": mix(accent, bg, 0.55),
        "accent": accent,
        "accent_fg": "#ffffff" if luma(accent) < 150 else "#1a1a1a",
        "accent_hover": mix(accent, lift if dark else "#ffffff", 0.18),
        "canvas": mix(bg, "#000000", 0.08) if not dark else mix(bg, "#000000", 0.3),
        "canvas_fg": fg,
        "canvas_muted": mix(fg, bg, 0.4),
    }


def is_builtin(name: str) -> bool:
    return name in _CORE_THEME_NAMES


def theme_data(name: str) -> dict:
    """A theme's JSON as stored (colors with defaults filled in, plus its
    background settings), for editing."""
    data = {}
    for fname in os.listdir(_THEMES_DIR) if os.path.isdir(_THEMES_DIR) else ():
        if fname.lower().endswith(".json"):
            d = _read_json(os.path.join(_THEMES_DIR, fname)) or {}
            if (d.get("name") or os.path.splitext(fname)[0]) == name:
                data = d
                break
    if not data and name in get_palettes():
        data = dict(get_palettes()[name])
        bg = data.pop("background", None)
        if isinstance(bg, dict):
            data.update(background=bg["path"], background_mode=bg["mode"],
                        background_dim=bg["dim"], background_animate=bg["animate"],
                        background_scale=bg["scale"])
    if not all(k in data for k in _REQUIRED_KEYS):
        data = {**(_read_json(os.path.join(_THEMES_DIR, "Basic.json")) or {}), **data}
    for key, default in _ACCENT_DEFAULTS.items():
        data.setdefault(key, default)
    data.pop("version", None)
    data.pop("_comment", None)
    return data


def _safe_file_name(name: str) -> str:
    keep = "".join(c for c in name if c.isalnum() or c in " -_()").strip()
    return keep or "My theme"


def save_custom_theme(data: dict) -> str:
    """Write a custom theme to themes/<name>.json; a background picture
    outside themes/ is copied in beside it. Returns the theme's name."""
    name = str(data.get("name") or "").strip()
    if not name or is_builtin(name) or name.lower() == "basic":
        raise ValueError("Pick a name that isn't one of the built-in themes.")
    os.makedirs(_THEMES_DIR, exist_ok=True)
    out = {"name": name}
    for key, _label in COLOR_ROLES:
        out[key] = data[key]
    if data.get("font"):
        out["font"] = data["font"]
    bg = data.get("background")
    if bg:
        src = bg if os.path.isabs(bg) else os.path.join(_THEMES_DIR, bg)
        if os.path.isfile(src):
            if os.path.abspath(os.path.dirname(src)) != os.path.abspath(_THEMES_DIR):
                ext = os.path.splitext(src)[1].lower()
                dest_name = f"{_safe_file_name(name)}_background{ext}"
                shutil.copyfile(src, os.path.join(_THEMES_DIR, dest_name))
                bg = dest_name
            else:
                bg = os.path.basename(src)
            out["background"] = bg
            for key in ("background_mode", "background_dim", "background_animate",
                        "background_scale", "background_gap", "background_stagger"):
                if key in data:
                    out[key] = data[key]
    with open(os.path.join(_THEMES_DIR, f"{_safe_file_name(name)}.json"), "w",
              encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    get_palettes(force_reload=True)
    return name


def delete_custom_theme(name: str) -> None:
    """Remove a custom theme's JSON (and a background it owns)."""
    if is_builtin(name):
        raise ValueError("Built-in themes can't be deleted.")
    for fname in os.listdir(_THEMES_DIR):
        path = os.path.join(_THEMES_DIR, fname)
        if fname.lower().endswith(".json"):
            d = _read_json(path) or {}
            if (d.get("name") or os.path.splitext(fname)[0]) == name:
                bg = d.get("background")
                os.remove(path)
                if bg and bg.startswith(f"{_safe_file_name(name)}_background"):
                    try:
                        os.remove(os.path.join(_THEMES_DIR, bg))
                    except OSError:
                        pass
    get_palettes(force_reload=True)


def preview_palette(name: str, data: dict) -> None:
    """Show unsaved edits: put `data` in the palette cache under `name`
    until the next reload (get_palettes(force_reload=True))."""
    palettes = get_palettes()
    palette = {key: data[key] for key, _label in COLOR_ROLES}
    if data.get("font"):
        palette["font"] = data["font"]
    bg = _theme_background_from(data)
    if bg:
        palette["background"] = bg
    palettes[name] = palette


def _ui_family() -> str:
    try:
        return tkfont.nametofont("TkDefaultFont").cget("family")
    except (tk.TclError, RuntimeError):
        return UI_FONT_FAMILY


# Every one of Tk's built-in named fonts — reconfiguring these re-fonts the
# whole UI in one shot, since every ttk widget and most classic tk widgets
# (Text included) point at one of these by default rather than a hardcoded
# family.
_NAMED_FONTS = ("TkDefaultFont", "TkTextFont", "TkHeadingFont", "TkMenuFont",
                "TkFixedFont", "TkCaptionFont", "TkSmallCaptionFont",
                "TkIconFont", "TkTooltipFont")

# Each named font's family before this module ever touched it — captured
# the first time _set_ui_font runs, so switching back to a theme with no
# "font" (or one whose requested font isn't installed) restores exactly
# what was there before, rather than guessing a fallback family.
_original_font_families: dict = {}


DATA_FONT = "AppDataFont"


def data_font(root: tk.Misc) -> str:
    """A named font that always uses the plain UI font, for labels showing
    data (file names, percentages, the status bar) — whatever the theme's
    font. Returns its name."""
    try:
        tkfont.nametofont(DATA_FONT, root=root)
    except tk.TclError:
        try:
            has_ui = UI_FONT_FAMILY in tkfont.families(root)
        except tk.TclError:
            has_ui = False
        tkfont.Font(root=root, name=DATA_FONT, size=UI_FONT_SIZE,
                    family=UI_FONT_FAMILY if has_ui else "TkDefaultFont")
    return DATA_FONT


def _set_ui_font(root: tk.Tk, family: Optional[str]) -> None:
    """Point every Tk named font at family if it's actually available to Tk
    (checked via tkinter.font.families(), not the Windows-fonts-folder
    filename scan caption_creator.py's _find_font_file() uses for PIL
    rendering — Tk needs the family registered with Tk itself, a separate
    concern from PIL being able to open a file by path). Falls back to each
    font's original family if family is None or isn't installed, so an
    uninstalled theme font degrades to the app's normal font rather than
    erroring or silently keeping a previous theme's font."""
    resolved = None
    if family:
        try:
            available = tkfont.families(root)
        except tk.TclError:
            available = ()
        if family in available:
            resolved = family
    try:
        has_ui_font = UI_FONT_FAMILY in tkfont.families(root)
    except tk.TclError:
        has_ui_font = False
    for fname in _NAMED_FONTS:
        try:
            f = tkfont.nametofont(fname, root=root)
        except tk.TclError:
            continue
        if fname not in _original_font_families:
            _original_font_families[fname] = f.cget("family")
        fallback = (UI_FONT_FAMILY if has_ui_font and fname != "TkFixedFont"
                    else _original_font_families[fname])
        # Typing fields keep the plain UI font: decorative theme fonts (Bimbo's
        # Aardvark Cafe) draw % _ @ # + = | \ as other shapes, which is fine
        # in a heading but not in a file name, a number or a story.
        if fname in ("TkTextFont", "TkFixedFont"):
            f.configure(family=fallback)
        else:
            f.configure(family=resolved or fallback)
        if fname in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
            f.configure(size=UI_FONT_SIZE)


def _apply_custom_ttk(style: ttk.Style, c: dict) -> None:
    # clam is a pure-Tk-drawn theme that fully respects style.configure
    # colors — Windows' native themes (vista/winnative, used for "basic")
    # draw most widgets natively and largely ignore custom colors, which is
    # exactly why a custom-colored theme needs a different base theme.
    style.theme_use("clam")
    style.configure(".", background=c["bg"], foreground=c["fg"],
                     fieldbackground=c["input_bg"], bordercolor=c["border"],
                     lightcolor=c["bg"], darkcolor=c["bg"])
    style.configure("TFrame", background=c["bg"])
    style.configure("TLabel", background=c["bg"], foreground=c["fg"])
    style.configure("TButton", background=c["panel"], foreground=c["fg"],
                     bordercolor=c["border"], lightcolor=c["panel"], darkcolor=c["panel"])
    style.map("TButton",
              background=[("active", c["hover"]), ("disabled", c["bg"])],
              foreground=[("disabled", c["muted_fg"])])
    style.configure("TCheckbutton", background=c["bg"], foreground=c["fg"])
    style.map("TCheckbutton", background=[("active", c["bg"])])
    style.configure("TRadiobutton", background=c["bg"], foreground=c["fg"])
    style.map("TRadiobutton", background=[("active", c["bg"])])
    style.configure("TEntry", fieldbackground=c["input_bg"], foreground=c["fg"],
                     insertcolor=c["fg"], bordercolor=c["border"])
    style.configure("TCombobox", fieldbackground=c["input_bg"], foreground=c["fg"],
                     background=c["panel"], arrowcolor=c["fg"], bordercolor=c["border"])
    style.map("TCombobox",
              fieldbackground=[("readonly", c["input_bg"])],
              foreground=[("readonly", c["fg"])],
              selectbackground=[("readonly", c["input_bg"])],
              selectforeground=[("readonly", c["fg"])])
    style.configure("TSpinbox", fieldbackground=c["input_bg"], foreground=c["fg"],
                     arrowcolor=c["fg"], bordercolor=c["border"])
    style.configure("TNotebook", background=c["bg"], bordercolor=c["border"])
    style.configure("TNotebook.Tab", background=c["panel"], foreground=c["fg"])
    style.map("TNotebook.Tab",
              background=[("selected", c["bg"])],
              foreground=[("selected", c["fg"])])
    style.configure("TLabelframe", background=c["bg"], foreground=c["fg"],
                     bordercolor=c["border"])
    style.configure("TLabelframe.Label", background=c["bg"], foreground=c["fg"])
    style.configure("TScale", background=c["bg"], troughcolor=c["input_bg"])
    style.configure("TScrollbar", background=c["panel"], troughcolor=c["bg"],
                     bordercolor=c["border"], arrowcolor=c["fg"])
    style.configure("TSeparator", background=c["border"])
    style.configure("TPanedwindow", background=c["bg"])
    # Lists (the posting queue, the title archive): rows on the input color.
    style.configure("Treeview", background=c["input_bg"], fieldbackground=c["input_bg"],
                    foreground=c["fg"], bordercolor=c["border"])
    style.map("Treeview", background=[("selected", c.get("accent", "#c45ab3"))],
              foreground=[("selected", c.get("accent_fg", "#ffffff"))])
    style.configure("Treeview.Heading", background=c["panel"], foreground=c["fg"],
                    bordercolor=c["border"])
    style.map("Treeview.Heading", background=[("active", c["panel"])])


def _apply_options(root: tk.Tk, c: Optional[dict]) -> None:
    """Set root's own background directly (option_add never affects an
    already-existing widget, and root always already exists) plus the
    option-database defaults classic tk widgets pick up when created."""
    if c is not None:
        root.configure(bg=c["bg"])
        patterns = {
            "*Background": c["bg"],
            "*Foreground": c["fg"],
            "*activeBackground": c["hover"],
            "*activeForeground": c["fg"],
            "*selectBackground": c["select_bg"],
            "*selectForeground": c["fg"],
            "*insertBackground": c["fg"],
            "*disabledForeground": c["muted_fg"],
            "*highlightBackground": c["bg"],
            "*highlightColor": c["border"],
            "*Text.Background": c["input_bg"],
            "*Text.Foreground": c["fg"],
            "*Menu.Background": c["panel"],
            "*Menu.Foreground": c["fg"],
            "*Menu.activeBackground": c["hover"],
            "*Menu.activeForeground": c["fg"],
        }
    else:
        root.configure(bg=_BASIC_CLASSIC["bg"])
        patterns = {
            "*Background": "SystemButtonFace",
            "*Foreground": "SystemButtonText",
            "*activeBackground": "SystemButtonFace",
            "*activeForeground": "SystemButtonText",
            "*selectBackground": "SystemHighlight",
            "*selectForeground": "SystemHighlightText",
            "*insertBackground": "SystemWindowText",
            "*disabledForeground": "SystemGrayText",
            "*highlightBackground": "SystemButtonFace",
            "*highlightColor": "SystemWindowFrame",
            "*Text.Background": "SystemWindow",
            "*Text.Foreground": "SystemWindowText",
            "*Menu.Background": "SystemMenu",
            "*Menu.Foreground": "SystemMenuText",
            "*Menu.activeBackground": "SystemHighlight",
            "*Menu.activeForeground": "SystemHighlightText",
        }
    for pattern, value in patterns.items():
        root.option_add(pattern, value)
