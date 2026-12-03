"""Build the 2.0 theme drafts from the AI source art (tools/gen_theme_art.py).

Usage:  python tools/build_theme2.py [bimbo] [pink_pill] [sissy] [french_maid]
                                     [goth] [hypno]          (no names = all)

Each draft is a separate theme, "<Name> 2.0", next to the shipped one: its
background is themes/<Name>_2.0_<what>.<ext> and its palette is the shipped
theme's. The shipped themes and their art are not touched — a draft only
replaces one once it's approved. Previews go to tools/theme_art_src/previews2/.

PICK chooses which seed's picture each motif uses.
"""
import json
import math
import os
import random
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_assets as ba  # noqa: E402  (reuses the shipped themes' tiling/animation code)

HERE = os.path.dirname(os.path.abspath(__file__))
AI = os.path.join(HERE, "theme_art_src", "ai")
THEMES = os.path.join(os.path.dirname(HERE), "themes")
PREV = os.path.join(HERE, "theme_art_src", "previews2")

PICK = {"kiss": 15, "pill": 24, "heart": (31, 32), "bow": 43,
        "goth": 51, "hypno": 61}


def _src(name: str, seed: int) -> Image.Image:
    return Image.open(os.path.join(AI, f"{name}_{seed}.png")).convert("RGB")


def cutout(im: Image.Image, white: int = 150) -> Image.Image:
    """Lift an object off its plain white background: flood-fill the
    near-white area from the edges (white highlights inside the object
    stay), then soften the edge."""
    # Background = pale and colorless (white or the light gray studio
    # gradient, and the soft gray shadow on it), connected to the edge.
    hsv = np.asarray(im.convert("HSV")).astype(np.int16)
    sat, val = hsv[..., 1], hsv[..., 2]
    near = ((sat < 40) & (val > white)) | ((sat < 75) & (val > 90) & (val < 150))  # + shadow
    m = Image.fromarray((near * 255).astype(np.uint8)).copy()   # (fromarray shares memory: fills would not stick)
    w, h = m.size
    for x in range(0, w, 8):
        for y in (0, h - 1):
            if m.getpixel((x, y)) == 255:
                ImageDraw.floodfill(m, (x, y), 128)
    for y in range(0, h, 8):
        for x in (0, w - 1):
            if m.getpixel((x, y)) == 255:
                ImageDraw.floodfill(m, (x, y), 128)
    alpha = m.point(lambda v: 0 if v == 128 else 255)
    alpha = alpha.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(1.0))
    out = im.convert("RGBA")
    out.putalpha(alpha)
    box = alpha.point(lambda v: 255 if v > 40 else 0).getbbox()
    return out.crop(box) if box else out


def _motifs(name: str, max_side: int = 260) -> list:
    seeds = PICK[name] if isinstance(PICK[name], tuple) else (PICK[name],)
    out = []
    for s in seeds:
        m = cutout(_src(name, s))
        m.thumbnail((max_side, max_side), Image.LANCZOS)
        out.append(m)
    return out


def _draft_theme(shipped: str, bg_file: str, mode: str) -> None:
    with open(os.path.join(THEMES, f"{shipped}.json"), encoding="utf-8") as fh:
        data = json.load(fh)
    data["name"] = f"{shipped} 2.0"
    data["version"] = 1
    data["background"] = bg_file
    data["background_mode"] = mode
    with open(os.path.join(THEMES, f"{shipped} 2.0.json"), "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)


def bimbo():
    kisses = _motifs("kiss")
    variants = []
    for k in kisses:
        variants += [k, ba._hue_shift(k, -18, 1.1), ba._hue_shift(k, 10, 0.6)]   # hot, red, soft
    motifs = [(ba._sticker(v, 3), s) for v, s in zip(variants, (84, 70, 62, 78, 66, 56))]
    W = H = 440
    base = Image.new("RGBA", (W, H), ba.hexrgb("#ffd3ea") + (255,))
    frames = ba._scatter_anim(motifs, W, H, 16, 5, base, (190, 40, 110), frames_n=14, wobble=6)
    ba._save_anim(frames, f"{THEMES}/Bimbo_2.0_kisses.gif", colors=128, duration=120)
    frames[0].save(f"{PREV}/bimbo.png")
    _draft_theme("Bimbo", "Bimbo_2.0_kisses.gif", "tile")


def pink_pill():
    pills = _motifs("pill", 220)
    variants = []
    for p in pills:
        variants += [p, ba._hue_shift(p, -25, 1.2), ba._hue_shift(p, 160, 0.7)]   # pink, magenta, teal
    motifs = [(v, s) for v, s in zip(variants, (72, 64, 58, 70, 60, 54))]
    W = H = 440
    base = Image.new("RGBA", (W, H), ba.hexrgb("#ffd6ea") + (255,))
    frames = ba._scatter_anim(motifs, W, H, 20, 7, base, (190, 60, 120), frames_n=14, wobble=9)
    ba._save_anim(frames, f"{THEMES}/Pink_Pill_2.0_pills.gif", colors=160, duration=120)
    frames[0].save(f"{PREV}/pink_pill.png")
    _draft_theme("Pink Pill", "Pink_Pill_2.0_pills.gif", "tile")


def sissy():
    hearts = _motifs("heart", 220)
    # The AI hearts are less saturated than the shipped glitter ones: boost.
    tones = [(282, 1.9, 1.25), (300, 1.7, 1.3), (268, 1.2, 1.35)]   # violet, orchid, lilac
    variants = [ba._tone(h, *t) for h in hearts for t in tones]
    motifs = [(v, s) for v, s in zip(variants, (92, 74, 58, 84, 66, 50))]
    W = H = 440
    base = ba._dots(W, H, "#ead6f1", "#f4e8f8", step=40, r=3)
    frames = ba._scatter_anim(motifs, W, H, 13, 8, base, (90, 40, 120), frames_n=12, wobble=4)
    # Twinkling stars between the hearts, as in the shipped theme.
    rnd = random.Random(9)
    stars = [(rnd.uniform(0, W), rnd.uniform(0, H), rnd.choice((14, 18, 24)),
              rnd.uniform(0, 2 * math.pi)) for _ in range(14)]
    out = []
    for i, fr in enumerate(frames):
        fr = fr.convert("RGBA")
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        for x, y, size, ph in stars:
            a = max(0.0, math.sin(2 * math.pi * i / len(frames) + ph)) ** 1.5
            if a > 0.05:
                ba._paste_wrapped(layer, ba._twinkle(size, a), x, y, W, H)
        fr.alpha_composite(layer)
        out.append(fr.convert("RGB"))
    ba._save_anim(out, f"{THEMES}/Sissy_2.0_hearts.gif", colors=128, duration=120)
    out[0].save(f"{PREV}/sissy.png")
    _draft_theme("Sissy", "Sissy_2.0_hearts.gif", "tile")


def french_maid():
    bows = _motifs("bow", 240)
    heart = _motifs("heart", 200)[0]
    black = [(0, (6, 6, 8)), (90, (28, 28, 30)), (190, (85, 85, 90)), (255, (165, 165, 170))]
    white = [(0, (10, 10, 12)), (40, (30, 30, 34)), (85, (228, 228, 232)), (255, (255, 255, 255))]
    ink = (18, 18, 20)
    b1, b2 = bows[0], bows[-1]
    black_heart = ba._recolor(heart, [(0, (8, 8, 10)), (160, (40, 40, 44)), (255, (95, 95, 100))])
    motifs = [(ba._sticker(ba._recolor(b1, black), 5), 92),
              (ba._sticker(ba._recolor(b2, white), 3, ink), 86),
              (ba._sticker(black_heart, 4), 44),
              (ba._sticker(ba._recolor(b2, black), 5), 70),
              (ba._sticker(ba._recolor(b1, white), 3, ink), 66),
              (ba._sticker(black_heart, 4), 38)]
    W = H = 460
    base = ba._dots(W, H, "#ffffff", "#141416", r=4)
    frames = ba._scatter_anim(motifs, W, H, 15, 33, base, (0, 0, 0))
    ba._save_anim(frames, f"{THEMES}/French_Maid_2.0_bows.gif", colors=64)
    frames[0].save(f"{PREV}/french_maid.png")
    _draft_theme("French Maid", "French_Maid_2.0_bows.gif", "tile")


def goth():
    im = _src("goth", PICK["goth"])
    im = im.resize((704, 1100), Image.LANCZOS)
    # Keep it dark enough for the light text on top.
    a = np.asarray(im).astype(np.float32)
    lum = 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]
    # Stretch the contrast first: the picture's dark ground sits near 20-60.
    lo, hi = np.percentile(lum, 5), np.percentile(lum, 97)
    lum = np.clip((lum - lo) / max(1.0, hi - lo) * 255, 0, 255)
    rgb = ba.gradient_map(lum, [(0, (10, 4, 9)), (90, (30, 10, 20)), (150, (72, 18, 38)),
                                (210, (120, 30, 58)), (255, (160, 48, 76))])
    out = Image.fromarray(rgb).filter(ImageFilter.GaussianBlur(0.4))
    out.save(f"{THEMES}/Goth_2.0_damask.jpg", quality=88)
    out.save(f"{PREV}/goth.png")
    _draft_theme("Goth", "Goth_2.0_damask.jpg", "fit")


def hypno():
    im = _src("hypno", PICK["hypno"]).resize((800, 800), Image.LANCZOS)
    size = 560
    yy, xx = np.mgrid[0:size, 0:size]
    r = np.hypot(xx - size / 2, yy - size / 2) / (size / 2)
    vign = np.clip(1.15 - r * 0.55, 0.35, 1.0)[..., None]
    frames = []
    N = 24
    for i in range(N):
        f = im.rotate(-360 * i / N, resample=Image.BICUBIC)
        c = (800 - size) // 2
        f = f.crop((c, c, c + size, c + size))
        rgb = (np.asarray(f).astype(np.float32) * vign).clip(0, 255).astype(np.uint8)
        frames.append(Image.fromarray(rgb))
    ba._save_anim(frames, f"{THEMES}/Hypno_2.0_spiral.gif", colors=96, duration=90)
    frames[0].save(f"{PREV}/hypno.png")
    _draft_theme("Hypno", "Hypno_2.0_spiral.gif", "fit")


BUILDERS = {"bimbo": bimbo, "pink_pill": pink_pill, "sissy": sissy,
            "french_maid": french_maid, "goth": goth, "hypno": hypno}

if __name__ == "__main__":
    names = sys.argv[1:] or list(BUILDERS)
    os.makedirs(PREV, exist_ok=True)
    for n in names:
        BUILDERS[n]()
        print("built", n)
