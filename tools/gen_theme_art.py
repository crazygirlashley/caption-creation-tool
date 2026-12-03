"""Make the AI source art for the theme design drafts with a local ComfyUI.

Usage:  python tools/gen_theme_art.py [job ...]     (no names = all jobs)

Needs ComfyUI running on 127.0.0.1:8188 with DreamShaper_8_pruned and the
LCM LoRA (runs on the CPU: about 6-8 minutes a picture). Writes PNGs to
tools/theme_art_src/ai/<job>_<seed>.png (gitignored, like the other source
art); tools/build_theme2.py turns them into theme backgrounds.
"""
import json
import os
import shutil
import sys
import time
import urllib.request

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(HERE, "theme_art_src", "ai")
COMFY = "http://127.0.0.1:8188"
COMFY_DIR = os.path.join(os.path.expanduser("~"), "ComfyUI")

NEG = ("text, watermark, logo, letters, signature, frame, border, blurry, lowres, jpeg artifacts, "
       "person, people, human, face, body, hands, woman, man, child, nsfw")
STICKER = ", single object, centered, isolated on a plain pure white background, studio product " \
          "photo, soft even light, high detail"

WALL = (", abstract desktop wallpaper, background texture, no objects, smooth, elegant, "
        "soft glow, high detail, 4k")
WIDE = (768, 480)
NOTHING = ("(person:1.6), (woman:1.6), (girl:1.6), figure, face, room, furniture, interior, "
           "window, building, text")

# name: (prompt, seeds, size or img2img source, denoise[, extra negative])
# Animated wallpaper bases: tools/build_theme3.py animates them.
# (A first try at full room scenes was turned down: wallpapers wanted.)
JOBS = {
    "bimbo_wall": ("glossy hot pink liquid satin waves, flowing pink silk folds with gold "
                   "shimmer, scattered glitter sparkles and pink bokeh" + WALL,
                   (201, 202), WIDE, 1.0, NOTHING),
    "pill_wall": ("soft pink and magenta gradient glow, dreamy blurred bokeh circles, "
                  "translucent bubbles, clean modern" + WALL, (211, 212), WIDE, 1.0,
                  NOTHING + ", pills"),
    "sissy_wall": ("flowing pastel lavender and lilac satin fabric waves, delicate white lace "
                   "edges, tiny sparkles, dreamy romantic" + WALL, (221, 222), WIDE, 1.0,
                   NOTHING),
    "maid_wall": ("flowing black silk satin waves with delicate ivory white lace trim and tiny "
                  "gold glints, elegant black and ivory luxury" + WALL, (231, 232), WIDE, 1.0,
                  NOTHING),
    "goth_wall": ("dark swirling smoke and mist, deep crimson and black, faint glow of a full "
                  "moon, scattered red rose petals, gothic moody" + WALL, (241, 242), WIDE, 1.0,
                  NOTHING),
    "hypno_wall": ("hypnotic neon spiral, concentric swirling rings, deep violet, hot magenta "
                   "and electric cyan glowing lines, psychedelic, perfectly centered, "
                   "symmetrical", (251, 252), (640, 640), 1.0, NOTHING),
}


def _workflow(prompt: str, seed: int, size, denoise: float, prefix: str,
              extra_neg: str = "") -> dict:
    wf = {
        "1": {"class_type": "CheckpointLoaderSimple",
              "inputs": {"ckpt_name": "DreamShaper_8_pruned.safetensors"}},
        "2": {"class_type": "LoraLoader",
              "inputs": {"model": ["1", 0], "clip": ["1", 1],
                         "lora_name": "lcm-lora-sdv15.safetensors",
                         "strength_model": 1.0, "strength_clip": 1.0}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 1], "text": prompt}},
        "4": {"class_type": "CLIPTextEncode",
              "inputs": {"clip": ["2", 1], "text": NEG + (", " + extra_neg if extra_neg else "")}},
        "6": {"class_type": "KSampler",
              "inputs": {"model": ["2", 0], "positive": ["3", 0], "negative": ["4", 0],
                         "latent_image": ["5", 0], "seed": seed, "steps": 7, "cfg": 1.8,
                         "sampler_name": "lcm", "scheduler": "sgm_uniform",
                         "denoise": denoise}},
        "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}},
        "8": {"class_type": "SaveImage", "inputs": {"images": ["7", 0], "filename_prefix": prefix}},
    }
    if isinstance(size, str):
        wf["9"] = {"class_type": "LoadImage", "inputs": {"image": size}}
        wf["5"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["9", 0], "vae": ["1", 2]}}
    else:
        wf["5"] = {"class_type": "EmptyLatentImage",
                   "inputs": {"width": size[0], "height": size[1], "batch_size": 1}}
    return wf


def _post(path: str, data: dict) -> dict:
    req = urllib.request.Request(COMFY + path, json.dumps(data).encode(),
                                 {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=30))


def _get(path: str) -> dict:
    return json.load(urllib.request.urlopen(COMFY + path, timeout=30))


def main(names) -> None:
    os.makedirs(OUT, exist_ok=True)
    for _ in range(120):                 # wait (up to 10 min) for ComfyUI to start
        try:
            _get("/system_stats")
            break
        except OSError:
            time.sleep(5)
    # One picture of every theme first, then the second variations.
    order = [(n, sd) for k in range(max(len(JOBS[n][1]) for n in names))
             for n in names if k < len(JOBS[n][1]) for sd in (JOBS[n][1][k],)]
    for name, seed in order:
        prompt, _seeds, size, denoise, *extra = JOBS[name]
        if True:
            dest = os.path.join(OUT, f"{name}_{seed}.png")
            if os.path.exists(dest):
                print("have", dest, flush=True)
                continue
            t0 = time.time()
            pid = _post("/prompt", {"prompt": _workflow(prompt, seed, size, denoise,
                                                        f"theme2src_{name}_{seed}",
                                                        ", ".join(extra))})["prompt_id"]
            while True:
                time.sleep(5)
                hist = _get(f"/history/{pid}").get(pid)
                if hist and hist.get("status", {}).get("completed"):
                    break
                if hist and hist.get("status", {}).get("status_str") == "error":
                    raise SystemExit(f"{name} {seed} failed: {hist['status']}")
            img = hist["outputs"]["8"]["images"][0]
            src = os.path.join(COMFY_DIR, "output", img.get("subfolder", ""), img["filename"])
            shutil.copy(src, dest)
            print(f"done {name} {seed} in {time.time() - t0:.0f}s -> {dest}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:] or list(JOBS))
