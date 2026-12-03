"""Build the new theme design drafts: AI wallpaper bases (tools/gen_theme_art.py),
animated here into looping wallpapers.

Usage:  python tools/build_theme3.py [bimbo] [pink_pill] [sissy] [french_maid]
                                     [goth] [hypno]          (no names = all)

Each theme gets a new design from the broad idea of its name: an animated
wallpaper (themes/<Name>_2.0_wallpaper.gif — ripples, particles, light sweeps,
Hypno's spin; see MOTION) and its own palette and UI font. Each is written as a separate theme, "<Name> 2.0"
(gitignored until approved); the shipped themes are not touched.
Previews (the scene with sample cards on it) go to tools/theme_art_src/previews3/.

PICK chooses which seed's picture each theme uses.
"""
import json
import math
import os
import sys

import numpy as np

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
AI = os.path.join(HERE, "theme_art_src", "ai")
THEMES = os.path.join(ROOT, "themes")
PREV = os.path.join(HERE, "theme_art_src", "previews3")

# Which generated base (tools/gen_theme_art.py job and seed) each theme uses.
SRC = {"bimbo": "bimbo_wall", "pink_pill": "pill_wall", "sissy": "sissy_wall",
       "french_maid": "maid_wall", "goth": "goth_wall", "hypno": "hypno_wall"}
PICK = {"bimbo": 201, "pink_pill": 211, "sissy": 221, "french_maid": 231, "goth": 241,
        "hypno": 251}

# name -> (theme name, palette, UI font, background dim, scene tweak)
DESIGNS = {
    "bimbo": ("Bimbo", {
        "bg": "#ffcfe6", "panel": "#fff0f7", "input_bg": "#ffffff", "hover": "#ffe2f0",
        "border": "#e9a8c8", "fg": "#6e1043", "muted_fg": "#b0567f", "select_bg": "#ffa6d2",
        "accent": "#e8178a", "accent_fg": "#ffffff", "accent_hover": "#f4449f",
        "canvas": "#f6bcd9", "canvas_fg": "#6e1043", "canvas_muted": "#b0567f"},
        "Aardvark Cafe", 0.10, dict(saturation=1.1)),   # (kept from the old Bimbo)
    "pink_pill": ("Pink Pill", {
        "bg": "#f3f2f6", "panel": "#ffffff", "input_bg": "#ffffff", "hover": "#fbe6f2",
        "border": "#d9d3e0", "fg": "#2a2233", "muted_fg": "#857a92", "select_bg": "#ffc2e2",
        "accent": "#ff1f8e", "accent_fg": "#ffffff", "accent_hover": "#ff4ea6",
        "canvas": "#e8e5ee", "canvas_fg": "#2a2233", "canvas_muted": "#857a92"},
        "Righteous", 0.12, dict()),
    "sissy": ("Sissy", {
        "bg": "#ece1fb", "panel": "#faf6ff", "input_bg": "#ffffff", "hover": "#f1e6ff",
        "border": "#cdb6ee", "fg": "#4b2a73", "muted_fg": "#8c71b0", "select_bg": "#dcc4ff",
        "accent": "#a663e8", "accent_fg": "#ffffff", "accent_hover": "#b980f0",
        "canvas": "#e2d3f8", "canvas_fg": "#4b2a73", "canvas_muted": "#8c71b0"},
        None, 0.12, dict(saturation=1.05)),   # (Mali's tall lines broke the layout)
    "french_maid": ("French Maid", {
        "bg": "#14110f", "panel": "#1d1915", "input_bg": "#f7f1e6", "hover": "#2a241d",
        "border": "#5d4b2c", "fg": "#f4ecdc", "muted_fg": "#b5a585", "select_bg": "#6b5428",
        "accent": "#c9a24a", "accent_fg": "#14110f", "accent_hover": "#dbb766",
        "canvas": "#0f0d0b", "canvas_fg": "#f4ecdc", "canvas_muted": "#b5a585"},
        "IM FELL DW Pica", 0.25, dict()),
    "goth": ("Goth", {
        "bg": "#0b0609", "panel": "#160b12", "input_bg": "#1c0e17", "hover": "#261320",
        "border": "#4a1a2e", "fg": "#efdde6", "muted_fg": "#a07f90", "select_bg": "#5b1530",
        "accent": "#b0123f", "accent_fg": "#ffffff", "accent_hover": "#cc2253",
        "canvas": "#080407", "canvas_fg": "#efdde6", "canvas_muted": "#a07f90"},
        "Metamorphous", 0.30, dict()),
    "hypno": ("Hypno", {
        "bg": "#120522", "panel": "#1b0a31", "input_bg": "#220e3c", "hover": "#2c1450",
        "border": "#4b2585", "fg": "#f2e9ff", "muted_fg": "#a48dc9", "select_bg": "#5a1f8f",
        "accent": "#ff2bd6", "accent_fg": "#ffffff", "accent_hover": "#ff5ce1",
        "canvas": "#0d031a", "canvas_fg": "#f2e9ff", "canvas_muted": "#a48dc9"},
        "Righteous", 0.25, dict()),
}


def _base(name: str) -> Image.Image:
    im = Image.open(os.path.join(AI, f"{SRC[name]}_{PICK[name]}.png")).convert("RGB")
    tweak = DESIGNS[name][4]
    if tweak.get("saturation"):
        im = ImageEnhance.Color(im).enhance(tweak["saturation"])
    return im


# ---------------------------------------------------------------- animation
W, H = 800, 500          # the GIF size (the app fits it to the window)
N = 24                   # frames per loop
MS = 110                 # ms per frame


def _rng(name: str) -> np.random.Generator:
    return np.random.default_rng(sum(map(ord, name)))


def _ripple(base: np.ndarray, i: int, amp: float, wave: float, two_axis: bool = False
            ) -> np.ndarray:
    """A slow sideways ripple (satin, smoke) — one full cycle per loop."""
    h, w = base.shape[:2]
    t = 2 * math.pi * i / N
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    dx = amp * np.sin(2 * math.pi * ys / wave + t) + amp * 0.5 * np.sin(
        2 * math.pi * (xs + ys) / (wave * 1.7) - t)
    dy = (amp * 0.6 * np.sin(2 * math.pi * xs / (wave * 1.3) + t) if two_axis
          else np.zeros_like(dx))
    sx = np.clip(xs + dx, 0, w - 1).astype(np.int32)
    sy = np.clip(ys + dy, 0, h - 1).astype(np.int32)
    return base[sy, sx]


def _sweep(frame: Image.Image, i: int, color, strength: float) -> Image.Image:
    """A soft diagonal band of light crossing once per loop."""
    band = Image.new("L", (W * 3, H), 0)
    d = ImageDraw.Draw(band)
    cx = W * 1.5
    for k in range(60, 0, -1):
        v = int(255 * strength * (1 - k / 60) ** 2)
        d.polygon([(cx - k * 3 + H * 0.25, 0), (cx + k * 3 + H * 0.25, 0),
                   (cx + k * 3 - H * 0.25, H), (cx - k * 3 - H * 0.25, H)], fill=v)
    band = band.filter(ImageFilter.GaussianBlur(25))
    x_center = -0.4 * W + 1.8 * W * i / N          # off screen at both ends: loops
    mask = band.transform((W, H), Image.AFFINE, (1, 0, cx - x_center, 0, 1, 0))
    return Image.composite(Image.new("RGB", (W, H), color), frame, mask)


def _particles(name: str, kind: str, count: int, colors: list, size: tuple,
               speed: int) -> list:
    """Particles that move a whole number of screen heights per loop (so it
    loops). speed>0 rises, <0 falls; 0 stays and twinkles."""
    r = _rng(name + kind)
    return [dict(x=r.uniform(0, W), y=r.uniform(0, H), s=r.uniform(*size),
                 c=colors[r.integers(len(colors))], ph=r.uniform(0, 2 * math.pi),
                 sway=r.uniform(4, 18), rot=r.uniform(0, 360), spin=r.choice([-1, 1]),
                 v=speed * (1 + r.integers(0, 2))) for _ in range(count)]


def _heart(d: ImageDraw.ImageDraw, x, y, s, fill) -> None:
    pts = []
    for k in range(40):
        t = 2 * math.pi * k / 40
        pts.append((x + s * 16 * math.sin(t) ** 3 / 17,
                    y - s * (13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t)
                             - math.cos(4 * t)) / 17))
    d.polygon(pts, fill=fill)


def _draw_particles(frame: Image.Image, parts: list, kind: str, i: int) -> Image.Image:
    layer = Image.new("RGBA", (W * 2, H * 2), (0, 0, 0, 0))       # 2x, then down: smooth
    d = ImageDraw.Draw(layer)
    t = 2 * math.pi * i / N
    for p in parts:
        y = (p["y"] - p["v"] * H * i / N) % (H + 60) - 30
        x = p["x"] + p["sway"] * math.sin(t + p["ph"])
        tw = 0.5 + 0.5 * math.sin(t * (2 if kind == "sparkle" else 1) + p["ph"])
        s = p["s"]
        X, Y, S = x * 2, y * 2, s * 2
        r, g, b = p["c"]
        if kind == "sparkle":
            a = int(255 * tw ** 2)
            L = S * (0.6 + 0.8 * tw)
            d.polygon([(X, Y - L), (X + L * 0.18, Y), (X, Y + L), (X - L * 0.18, Y)],
                      fill=(r, g, b, a))
            d.polygon([(X - L, Y), (X, Y - L * 0.18), (X + L, Y), (X, Y + L * 0.18)],
                      fill=(r, g, b, a))
            d.ellipse((X - S * 0.25, Y - S * 0.25, X + S * 0.25, Y + S * 0.25),
                      fill=(255, 255, 255, a))
        elif kind == "glitter":
            a = int(110 + 145 * tw)
            d.ellipse((X - S / 2, Y - S / 2, X + S / 2, Y + S / 2), fill=(r, g, b, a))
        elif kind == "bubble":
            d.ellipse((X - S, Y - S, X + S, Y + S), outline=(r, g, b, 150), width=3)
            d.ellipse((X - S * 0.55, Y - S * 0.6, X - S * 0.15, Y - S * 0.2),
                      fill=(255, 255, 255, 170))
        elif kind == "heart":
            _heart(d, X, Y, S * 1.15, (255, 255, 255, int(120 + 60 * tw)))   # soft rim
            _heart(d, X, Y, S, (r, g, b, int(200 + 55 * tw)))
        elif kind == "petal":
            pet = Image.new("RGBA", (int(S * 2.4), int(S * 1.6)), (0, 0, 0, 0))
            pd = ImageDraw.Draw(pet)
            pd.ellipse((0, 0, pet.width - 1, pet.height - 1), fill=(r, g, b, 225))
            pd.ellipse((pet.width * 0.15, pet.height * 0.2, pet.width * 0.55,
                        pet.height * 0.5), fill=(min(255, r + 50), g, b, 120))
            pet = pet.rotate(p["rot"] + p["spin"] * 360 * i / N, expand=True,
                             resample=Image.BICUBIC)
            layer.alpha_composite(pet, (int(X - pet.width / 2), int(Y - pet.height / 2)))
        elif kind == "capsule":
            cap = Image.new("RGBA", (int(S * 4.4), int(S * 2) + 2), (0, 0, 0, 0))
            cd = ImageDraw.Draw(cap)
            hgt = int(S * 2)
            cd.rounded_rectangle((0, 0, cap.width - 1, hgt), radius=hgt // 2,
                                 fill=(r, g, b, 235))
            cd.rounded_rectangle((cap.width // 2, 0, cap.width - 1, hgt), radius=hgt // 2,
                                 fill=(255, 240, 248, 235))
            cd.rectangle((cap.width // 2, 0, cap.width // 2 + hgt // 2, hgt),
                         fill=(255, 240, 248, 235))
            cd.rounded_rectangle((hgt * 0.4, hgt * 0.18, cap.width - hgt * 0.4, hgt * 0.38),
                                 radius=hgt // 8, fill=(255, 255, 255, 150))
            cap = cap.rotate(p["rot"] + p["spin"] * 360 * i / N, expand=True,
                             resample=Image.BICUBIC)
            layer.alpha_composite(cap, (int(X - cap.width / 2), int(Y - cap.height / 2)))
    layer = layer.resize((W, H), Image.LANCZOS)
    out = frame.convert("RGBA")
    out.alpha_composite(layer)
    return out.convert("RGB")


def _spin(base: Image.Image, i: int) -> Image.Image:
    """Hypno: the spiral turns one full circle per loop, with a slow pulse."""
    side = min(base.size)
    sq = base.crop(((base.width - side) // 2, (base.height - side) // 2,
                    (base.width + side) // 2, (base.height + side) // 2))
    sq = sq.resize((1300, 1300), Image.LANCZOS)
    rot = sq.rotate(-360 * i / N, resample=Image.BICUBIC)
    zoom = 1 + 0.05 * (1 - math.cos(2 * math.pi * i / N)) / 2
    cw, ch = 1085 / zoom, 678 / zoom                  # inside the circle: no corners
    box = (650 - cw / 2, 650 - ch / 2, 650 + cw / 2, 650 + ch / 2)
    out = rot.crop(tuple(int(v) for v in box)).resize((W, H), Image.LANCZOS)
    return ImageEnhance.Brightness(out).enhance(0.95 + 0.12 * math.sin(2 * math.pi * i / N))


def animate(name: str, base: Image.Image) -> list:
    spec = MOTION[name]
    if spec.get("spin"):
        return [_spin(base, i) for i in range(N)]
    arr = np.asarray(base.resize((W, H), Image.LANCZOS))
    layers = [(kind, _particles(name, kind, *args)) for kind, args in spec.get("parts", [])]
    frames = []
    for i in range(N):
        a = (_ripple(arr, i, *spec["ripple"]) if spec.get("ripple") else arr)
        fr = Image.fromarray(a)
        if spec.get("flicker"):
            fr = ImageEnhance.Brightness(fr).enhance(
                1 + spec["flicker"] * math.sin(2 * math.pi * i / N * 3) *
                math.sin(2 * math.pi * i / N))
        if spec.get("sweep"):
            fr = _sweep(fr, i, *spec["sweep"])
        for kind, parts in layers:
            fr = _draw_particles(fr, parts, kind, i)
        frames.append(fr)
    return frames


# How each base moves: ripple (amplitude px, wavelength px[, two-axis]),
# particles (kind, (count, colors, size range, speed)), sweep (color, strength).
MOTION = {
    # (A ripple moves every pixel in every frame: 2-10x the file. Bimbo and
    # Sissy move with particles and a light sweep instead.)
    "bimbo": dict(sweep=((255, 235, 245), 0.35),
                  parts=[("glitter", (70, [(255, 215, 120), (255, 120, 190), (255, 255, 255)],
                                      (2, 4.5), 1)),
                         ("sparkle", (18, [(255, 240, 200), (255, 255, 255)], (6, 12), 0))]),
    "pink_pill": dict(ripple=(3, 320),
                      parts=[("bubble", (22, [(255, 255, 255), (255, 180, 220)], (5, 14), 1)),
                             ("capsule", (11, [(255, 46, 147), (232, 80, 200), (255, 120, 170)],
                                          (9, 15), 1))]),
    "sissy": dict(sweep=((255, 240, 255), 0.22),
                  parts=[("heart", (24, [(168, 96, 232), (236, 120, 196), (255, 255, 255)],
                                    (8, 15), -1)),
                         ("sparkle", (16, [(255, 255, 255), (230, 210, 255)], (5, 10), 0))]),
    "french_maid": dict(ripple=(5, 280), sweep=((255, 245, 225), 0.25),
                        parts=[("sparkle", (26, [(240, 205, 120), (255, 240, 200)], (5, 11),
                                            0))]),
    "goth": dict(ripple=(9, 220, True), flicker=0.06,
                 parts=[("petal", (14, [(150, 10, 40), (110, 6, 30), (180, 20, 55)], (6, 11),
                                   -1))]),
    "hypno": dict(spin=True),
}


def _preview(scene: Image.Image, pal: dict, font: str, theme: str, out: str) -> None:
    """The scene with a mock toolbar and two cards on it, roughly like the app."""
    im = scene.convert("RGB").resize((1360, 850), Image.LANCZOS)
    d = ImageDraw.Draw(im, "RGBA")
    path = next((os.path.join(ROOT, "fonts", f) for f in os.listdir(os.path.join(ROOT, "fonts"))
                 if f.lower().endswith(".ttf")
                 and ImageFont.truetype(os.path.join(ROOT, "fonts", f), 10).getname()[0] == font),
                None)
    f = ImageFont.truetype(path, 20) if path else ImageFont.load_default()
    fb = ImageFont.truetype(path, 30) if path else f
    d.rectangle((0, 0, 1360, 52), fill=pal["bg"])
    x = 14
    for i, label in enumerate(("Editor", "Caption Builder", "AI Art", "Find Online")):
        w = d.textlength(label, font=f) + 30
        d.rounded_rectangle((x, 8, x + w, 44), 6,
                            fill=pal["accent"] if i == 1 else pal["panel"],
                            outline=pal["border"])
        d.text((x + 15, 14), label, font=f, fill=pal["accent_fg"] if i == 1 else pal["fg"])
        x += w + 8
    for box in ((40, 90, 860, 800), (900, 90, 1320, 800)):
        d.rounded_rectangle(box, 14, fill=pal["panel"] + "e6", outline=pal["border"])
    d.text((70, 120), f"{theme}", font=fb, fill=pal["fg"])
    d.text((70, 170), "Your caption story goes here — the card floats on the scene.",
           font=f, fill=pal["muted_fg"])
    d.rounded_rectangle((930, 130, 1290, 170), 6, fill=pal["input_bg"], outline=pal["border"])
    d.text((942, 138), "cga", font=f, fill="#222222" if pal["input_bg"] > "#888" else pal["fg"])
    d.rounded_rectangle((930, 720, 1290, 768), 8, fill=pal["accent"])
    d.text((1060, 730), "Save…", font=f, fill=pal["accent_fg"])
    im.save(out)


def _save_gif(frames: list, path: str) -> None:
    # One shared palette for all frames: no color flicker between frames.
    strip = Image.new("RGB", (W, H * 4))
    for k in range(4):
        strip.paste(frames[k * N // 4], (0, H * k))
    # (No dithering: dither noise changes every frame and triples the file.)
    shared = strip.quantize(colors=128, method=Image.MEDIANCUT)
    q = [fr.quantize(palette=shared, dither=Image.NONE) for fr in frames]
    q[0].save(path, save_all=True, append_images=q[1:], duration=MS, loop=0)


def build(name: str) -> None:
    theme, pal, font, dim, _t = DESIGNS[name]
    frames = animate(name, _base(name))
    bg_file = theme.replace(" ", "_") + "_2.0_wallpaper.gif"
    _save_gif(frames, os.path.join(THEMES, bg_file))
    data = {"name": f"{theme} 2.0", "version": 1, **pal, **({"font": font} if font else {}),
            "background": bg_file, "background_mode": "fit", "background_dim": dim,
            "background_animate": True}
    with open(os.path.join(THEMES, f"{theme} 2.0.json"), "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.makedirs(PREV, exist_ok=True)
    _preview(frames[0], pal, font, f"{theme} 2.0", os.path.join(PREV, f"{name}.png"))
    print(f"  {bg_file}: {os.path.getsize(os.path.join(THEMES, bg_file)) / 1e6:.1f} MB")


# Approved designs replace the shipped theme (python tools/build_theme3.py --ship).
SHIP = {"bimbo": "Bimbo_glitter.gif", "sissy": "Sissy_ribbons.gif"}


def ship(name: str) -> None:
    """Write the approved design as the shipped theme: themes/<Theme>.json
    (version bumped, so installed copies update) and its background."""
    theme, pal, font, dim, _t = DESIGNS[name]
    path = os.path.join(THEMES, f"{theme}.json")
    with open(path, encoding="utf-8") as fh:
        old = json.load(fh)
    frames = animate(name, _base(name))
    _save_gif(frames, os.path.join(THEMES, SHIP[name]))
    data = {"name": theme, "version": int(old.get("version", 1)) + 1, **pal,
            **({"font": font} if font else {}), "background": SHIP[name], "background_mode": "fit", "background_dim": dim,
            "background_animate": True}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write(chr(10))
    for f in (f"{theme} 2.0.json", theme.replace(" ", "_") + "_2.0_wallpaper.gif"):
        if os.path.exists(os.path.join(THEMES, f)):
            os.remove(os.path.join(THEMES, f))
    print(f"  shipped {theme}: {SHIP[name]} "
          f"{os.path.getsize(os.path.join(THEMES, SHIP[name])) / 1e6:.1f} MB, "
          f"version {data['version']}")


if __name__ == "__main__" and "--ship" in sys.argv:
    for n in [a for a in sys.argv[1:] if a != "--ship"] or list(SHIP):
        ship(n)
    sys.exit()

if __name__ == "__main__":
    for n in sys.argv[1:] or list(DESIGNS):
        if os.path.exists(os.path.join(AI, f"{SRC[n]}_{PICK[n]}.png")):
            build(n)
            print("built", n)
        else:
            print("no picture yet for", n)
