"""Make the AI source art for the 2.0 theme drafts with a local ComfyUI.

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

# name: (prompt, seeds, size or img2img source, denoise)
JOBS = {
    # (A first try at kiss / pill drew faces and round balls — seeds 11-12, 21-22.)
    # (Text-only tries drew faces or a blank circle — seeds 11-14; it's
    # guided by one kiss from the shipped Bimbo art instead.)
    "kiss": ("a glossy hot pink lipstick kiss print on white paper, lip mark stamp, realistic "
             "lipstick texture with fine lip lines, shiny" + STICKER, (15, 16), "kiss_src.png",
             0.55, "(face:1.5), (portrait:1.5), hair, eyes, nose, skin, head"),
    "pill": ("a single oblong medicine capsule lying horizontally, elongated two-part gel "
             "capsule, one half hot pink one half pastel pink, glossy" + STICKER, (23, 24),
             (512, 512), 1.0, "sphere, ball, round, egg, circle"),
    "heart": ("a single puffy heart shape covered in sparkly pink glitter, sequins, shiny" +
              STICKER, (31, 32), (512, 512), 1.0),
    # (Seeds 41-42 asked for a "french maid apron bow" and drew people: deleted.)
    "bow": ("a single black satin gift ribbon bow, glossy black silk ribbon tied in a bow, "
            "two loops and two tails, still life object" + STICKER, (43, 44), (512, 512), 1.0,
            "(person:1.6), (girl:1.6), woman, face, hair, dress, apron, clothing, model"),
    "goth": ("ornate gothic damask wallpaper, black velvet and deep crimson brocade, baroque "
             "flourishes, rich texture, symmetrical, dark moody, high detail", (51, 52),
             "goth_src.png", 0.62),
    "hypno": ("hypnotic glowing spiral, neon hot pink and electric cyan swirl on black, "
              "psychedelic vortex, smooth gradients, centered, symmetrical", (61, 62),
             "hypno_src.png", 0.55),
}


def _inputs() -> None:
    """img2img sources from the current theme art, into ComfyUI/input."""
    dst = os.path.join(COMFY_DIR, "input")
    os.makedirs(dst, exist_ok=True)
    g = Image.open(os.path.join(ROOT, "themes", "Goth_damask.jpg")).convert("RGB")
    g.resize((512, 800), Image.LANCZOS).save(os.path.join(dst, "goth_src.png"))
    # One kiss from the shipped Bimbo pattern, on white, as the kiss guide.
    b = Image.open(os.path.join(ROOT, "themes", "Bimbo_kisses.gif"))
    b.seek(0)
    kiss = b.convert("RGB").crop((212, 80, 293, 136))
    import numpy as np
    a = np.asarray(kiss).astype(np.int16)
    bg = np.array([255, 211, 234])
    near = np.abs(a - bg).sum(axis=2) < 60
    a[near] = 255
    kiss = Image.fromarray(a.astype(np.uint8)).resize((400, 277), Image.LANCZOS)
    canvas = Image.new("RGB", (512, 512), "white")
    canvas.paste(kiss, (56, 117))
    canvas.save(os.path.join(dst, "kiss_src.png"))
    h = Image.open(os.path.join(ROOT, "themes", "Hypno_spiral.gif"))
    h.seek(0)
    h.convert("RGB").resize((512, 512), Image.LANCZOS).save(os.path.join(dst, "hypno_src.png"))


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
    _inputs()
    for name in names:
        prompt, seeds, size, denoise, *extra = JOBS[name]
        for seed in seeds:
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
