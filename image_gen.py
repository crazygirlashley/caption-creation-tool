"""AI pictures and GIFs for captions, made by a local Stable Diffusion server
— pure, no Tk.

Caption Creator doesn't run image models itself (they need gigabytes of
model files and, ideally, a graphics card). It talks to one of the two free
servers people already use for that, on this PC or another one:
- ComfyUI (default http://127.0.0.1:8188) — stills from a text-to-image
  workflow built here, GIFs from the user's own text-to-video (AnimateDiff)
  workflow exported in API format.
- AUTOMATIC1111 / Forge / SD.Next (default http://127.0.0.1:7860, started
  with --api) — stills.
Any model the user installs works, unrestricted adult models included;
which one is picked in the app.

PRESETS size the job to the PC: Light (no graphics card — slow, stills),
Standard (a 6-10 GB graphics card) and High (12 GB or more). detect_tier()
picks one from what ComfyUI reports about its hardware.

Safety (content_rules): prompts naming or hinting at anyone under 18 are
refused outright (every picture here may be sexual), so are big-name
celebrities; "adult" is added to every prompt and minors to every negative
prompt; explicit content is steered away from unless the user allows it;
and the caller checks every result with the picture model before showing it.
"""

import base64
import io
import json
import random
import re
import threading
import time
import uuid
from typing import Callable, Optional

import requests
from PIL import Image

import comfy_client
import content_rules

COMFY = "comfyui"
A1111 = "a1111"
BACKENDS = {COMFY: "ComfyUI", A1111: "AUTOMATIC1111 / Forge"}
DEFAULT_URLS = {COMFY: comfy_client.DEFAULT_URL, A1111: "http://127.0.0.1:7860"}

ProgressFn = Callable[[str], None]


class ImageGenError(Exception):
    pass


# Sizes are the long side x short side for a portrait picture; steps/CFG
# suit ordinary models (LCM / Turbo / Lightning models want ~4-8 steps and
# CFG 1-2 — the dialog lets you change them).
PRESETS = {
    "draft": dict(label="Fast draft — no graphics card, quick look", long=512, short=384,
                  steps=5, cfg=1.6, sampler="lcm", scheduler="sgm_uniform", frames=8,
                  note="Small pictures in 5 steps, for trying out a prompt on a CPU: about a "
                       "minute or two each. Needs an LCM model or the LCM LoRA ticked under "
                       "LoRAs (strength 1). Make the keeper again with Light."),
    "light": dict(label="Light — no graphics card (CPU)", long=768, short=512, steps=20, cfg=7.0,
                  sampler="euler_ancestral", scheduler="normal", frames=8,
                  note="SD 1.5-size models (2-4 GB; needs about 4 GB of free memory). "
                       "On a CPU, roughly 1-2 minutes per step: use an LCM model or the LCM "
                       "LoRA (6 steps) and make one picture at a time. GIFs are very slow. "
                       "Close other big programs first."),
    "standard": dict(label="Standard — 6-10 GB graphics card", long=1216, short=832, steps=25,
                     cfg=6.0, sampler="dpmpp_2m", scheduler="karras", frames=16,
                     note="SDXL / Pony-size models (6-7 GB). About 10-40 seconds a picture."),
    "high": dict(label="High — 12 GB+ graphics card", long=1536, short=1024, steps=30, cfg=6.0,
                 sampler="dpmpp_2m_sde", scheduler="karras", frames=24,
                 note="SDXL / Pony / Flux-size models. A few seconds a picture; GIFs work well."),
}
SHAPES = ("Portrait", "Square", "Landscape")
# ComfyUI sampler/scheduler -> AUTOMATIC1111 names.
_A1111_SAMPLER = {"euler_ancestral": "Euler a", "euler": "Euler", "dpmpp_2m": "DPM++ 2M",
                  "dpmpp_2m_sde": "DPM++ 2M SDE", "dpmpp_sde": "DPM++ SDE", "lcm": "LCM"}
# Sampler choices offered (ComfyUI names). "lcm" is for LCM models / the LCM LoRA.
SAMPLERS = ("euler_ancestral", "euler", "dpmpp_2m", "dpmpp_2m_sde", "dpmpp_sde", "lcm")
SCHEDULERS = ("normal", "karras", "exponential", "sgm_uniform")
_A1111_SCHEDULER = {"karras": "Karras", "normal": "Automatic", "exponential": "Exponential"}

ADULT_POSITIVE = "adult woman, 25 years old"


# "none": scenery, patterns, backgrounds — no one in the picture at all.
NO_PEOPLE_POSITIVE = "no people, no humans, empty scene"
NO_PEOPLE_NEGATIVE = "person, people, human, woman, man, girl, boy, child, face, body"


def adult_positive(subject: str = "woman") -> str:
    if subject == "none":
        return NO_PEOPLE_POSITIVE
    return "adult man, 25 years old" if subject == "man" else ADULT_POSITIVE


def size_for(preset: str, shape: str) -> tuple:
    """(width, height) for a preset and shape; multiples of 64."""
    p = PRESETS.get(preset, PRESETS["light"])
    if shape == "Square":
        side = int(round((p["long"] * p["short"]) ** 0.5 / 64) * 64)
        return side, side
    if shape == "Landscape":
        return p["long"], p["short"]
    return p["short"], p["long"]


def detect_tier(stats: dict) -> str:
    """Pick a preset from ComfyUI's /system_stats: no graphics card (or a
    small one) -> light, 6-11 GB -> standard, 12 GB+ -> high."""
    best = 0
    for dev in (stats or {}).get("devices") or []:
        if str(dev.get("type", "")).lower() in ("cpu", ""):
            continue
        best = max(best, int(dev.get("vram_total") or 0))
    gb = best / 1024 ** 3
    if gb >= 11.5:
        return "high"
    if gb >= 5.5:
        return "standard"
    return "light"


# ---------------------------------------------------------------- safety

def names_celebrity(prompt: str) -> bool:
    """True if the prompt names a big-name celebrity on the bundled list.
    (Only names: style words like "hollywood glamour" are fine in a prompt.)"""
    import web_lookup
    words = web_lookup._name_words(prompt)
    longest = min(web_lookup._CELEBRITY_MAX_WORDS, len(words))
    return any(" ".join(words[i:i + n]) in web_lookup._CELEBRITY_NAMES
               for n in range(1, longest + 1) for i in range(len(words) - n + 1))


def check_prompt(prompt: str) -> None:
    """Raise ImageGenError when a prompt can't be made: any mention of a
    minor (a picture made here may be sexual, so there's no innocent use)
    or a big-name celebrity (no fakes of real famous people)."""
    if not prompt.strip():
        raise ImageGenError("Describe the picture first (or write it from your story).")
    if content_rules.mentions_minor(prompt):
        raise ImageGenError(
            "This can't be made: the description mentions someone under 18 (or words used for "
            "them). Pictures are only ever made of adults.")
    why = content_rules.blocked_reason(prompt)
    if why:
        raise ImageGenError(content_rules.message(why))
    if names_celebrity(prompt):
        raise ImageGenError("This can't be made: the description names a real celebrity. "
                            "Describe an original person instead.")


def full_prompts(prompt: str, negative: str, allow_explicit: bool, subject: str = "woman",
                 tags: str = "") -> tuple:
    """(positive, negative) as sent: "adult" added up front, then the
    prompt, then the genre's tags (if any, and not already there); minors
    (and, unless allowed, explicit content) added to the negative prompt."""
    pos = f"{adult_positive(subject)}, {prompt.strip()}"
    if tags.strip() and tags.strip().lower() not in prompt.lower():
        pos += f", {tags.strip()}"
    safety = content_rules.video_negative(allow_explicit)
    if subject == "none":
        safety = f"{NO_PEOPLE_NEGATIVE}, {safety}"
    neg = ", ".join(t for t in (negative.strip().strip(","), safety) if t)
    return pos, neg


# ---------------------------------------------------------------- ComfyUI

def comfy_checkpoints(base: str) -> list:
    """Model (checkpoint) file names ComfyUI can load."""
    try:
        r = requests.get(comfy_client._url(base, "/object_info/CheckpointLoaderSimple"),
                         timeout=15)
        r.raise_for_status()
        info = r.json()["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"]
    except requests.RequestException:
        raise ImageGenError(comfy_client._unreachable(base)) from None
    except (KeyError, ValueError, TypeError):
        raise ImageGenError("ComfyUI didn't list its models.") from None
    names = info[0] if info and isinstance(info[0], list) else []
    return [str(n) for n in names]


def comfy_loras(base: str) -> list:
    """LoRA file names ComfyUI can load ([] if it lists none)."""
    try:
        r = requests.get(comfy_client._url(base, "/object_info/LoraLoader"), timeout=15)
        r.raise_for_status()
        info = r.json()["LoraLoader"]["input"]["required"]["lora_name"]
    except requests.RequestException:
        raise ImageGenError(comfy_client._unreachable(base)) from None
    except (KeyError, ValueError, TypeError):
        return []
    return [str(n) for n in (info[0] if info and isinstance(info[0], list) else [])]


def comfy_txt2img(ckpt: str, positive: str, negative: str, width: int, height: int,
                  steps: int, cfg: float, sampler: str, scheduler: str, seed: int,
                  batch: int = 1, loras: Optional[list] = None) -> dict:
    """A plain text-to-image workflow in ComfyUI's API format. loras:
    [(file name, strength)] chained between the model and the sampler."""
    wf = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        "4": {"class_type": "EmptyLatentImage",
              "inputs": {"width": width, "height": height, "batch_size": max(1, batch)}},
    }
    model, clip = ["1", 0], ["1", 1]
    for i, (name, strength) in enumerate(loras or []):
        node = f"l{i + 1}"
        wf[node] = {"class_type": "LoraLoader",
                    "inputs": {"model": model, "clip": clip, "lora_name": name,
                               "strength_model": float(strength),
                               "strength_clip": float(strength)}}
        model, clip = [node, 0], [node, 1]
    wf.update({
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": positive, "clip": clip}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": clip}},
        "5": {"class_type": "KSampler",
              "inputs": {"model": model, "positive": ["2", 0], "negative": ["3", 0],
                         "latent_image": ["4", 0], "seed": seed, "steps": steps, "cfg": cfg,
                         "sampler_name": sampler, "scheduler": scheduler, "denoise": 1.0}},
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {"class_type": "SaveImage",
              "inputs": {"images": ["6", 0], "filename_prefix": "caption_creator"}},
    })
    return wf


def _comfy_run(base: str, wf: dict, progress: ProgressFn,
               cancel: Optional[threading.Event]) -> list:
    prompt_id = comfy_client.queue(base, wf, uuid.uuid4().hex)
    progress("Queued in ComfyUI…")
    outputs = comfy_client.wait(base, prompt_id, progress, cancel)
    progress("Downloading…")
    return [(item["filename"], comfy_client.download(base, item))
            for item in comfy_client.output_files(outputs)]


# ---------------------------------------------------------------- AUTOMATIC1111

def a1111_models(base: str) -> list:
    try:
        r = requests.get(comfy_client._url(base, "/sdapi/v1/sd-models"), timeout=15)
        if r.status_code == 404:
            raise ImageGenError("That server has no API. Start AUTOMATIC1111 / Forge with "
                                "--api (add it to COMMANDLINE_ARGS in webui-user.bat).")
        r.raise_for_status()
        return [m.get("title") or m.get("model_name") for m in r.json()]
    except requests.RequestException:
        raise ImageGenError(f"Couldn't reach {base}. Is AUTOMATIC1111 / Forge running "
                            "(with --api)?") from None


def a1111_loras(base: str) -> list:
    try:
        r = requests.get(comfy_client._url(base, "/sdapi/v1/loras"), timeout=15)
        r.raise_for_status()
        return [m.get("name") for m in r.json() if m.get("name")]
    except (requests.RequestException, ValueError):
        return []


def a1111_payload(model: str, positive: str, negative: str, width: int, height: int,
                  steps: int, cfg: float, sampler: str, scheduler: str, seed: int,
                  batch: int = 1, loras: Optional[list] = None) -> dict:
    # AUTOMATIC1111 / Forge take LoRAs as <lora:name:strength> in the prompt.
    for name, strength in loras or []:
        stem = re.sub(r"\.(safetensors|ckpt|pt)$", "", str(name), flags=re.I)
        positive += f" <lora:{stem}:{float(strength):g}>"
    payload = {"prompt": positive, "negative_prompt": negative, "width": width,
               "height": height, "steps": steps, "cfg_scale": cfg, "seed": seed,
               "batch_size": max(1, batch), "n_iter": 1,
               "sampler_name": _A1111_SAMPLER.get(sampler, "Euler a"),
               "scheduler": _A1111_SCHEDULER.get(scheduler, "Automatic"),
               "send_images": True, "save_images": False}
    if model:
        payload["override_settings"] = {"sd_model_checkpoint": model}
        payload["override_settings_restore_afterwards"] = False
    return payload


def _a1111_run(base: str, payload: dict, progress: ProgressFn,
               cancel: Optional[threading.Event]) -> list:
    result: dict = {}

    def _post() -> None:
        try:
            r = requests.post(comfy_client._url(base, "/sdapi/v1/txt2img"), json=payload,
                              timeout=3600)
            result["r"] = r
        except requests.RequestException as e:
            result["e"] = e
    t = threading.Thread(target=_post, daemon=True)
    t.start()
    while t.is_alive():
        if cancel is not None and cancel.is_set():
            try:
                requests.post(comfy_client._url(base, "/sdapi/v1/interrupt"), timeout=5)
            except requests.RequestException:
                pass
            raise ImageGenError("cancelled")
        try:
            p = requests.get(comfy_client._url(base, "/sdapi/v1/progress"), timeout=5).json()
            if p.get("progress"):
                progress(f"Making it… {round(p['progress'] * 100)}%")
        except (requests.RequestException, ValueError):
            pass
        t.join(1.5)
    if "e" in result:
        raise ImageGenError(f"Couldn't reach {base}: {result['e']}")
    r = result["r"]
    if r.status_code >= 400:
        raise ImageGenError(f"The server said: HTTP {r.status_code} {r.text[:200]}")
    images = r.json().get("images") or []
    return [(f"image_{i + 1}.png", base64.b64decode(b.split(",", 1)[-1]))
            for i, b in enumerate(images)]


# ---------------------------------------------------------------- the job

def list_models(backend: str, base: str) -> list:
    return comfy_checkpoints(base) if backend == COMFY else a1111_models(base)


def list_loras(backend: str, base: str) -> list:
    return comfy_loras(base) if backend == COMFY else a1111_loras(base)


# ---------------------------------------------------------------- model files

# Where each server keeps them, under its models folder.
MODEL_SUBDIRS = {COMFY: {"model": "checkpoints", "lora": "loras"},
                 A1111: {"model": "Stable-diffusion", "lora": "Lora"}}
_SAFE_EXT = (".safetensors",)


def model_dir(models_root: str, backend: str, kind: str) -> str:
    import os
    return os.path.join(models_root, MODEL_SUBDIRS.get(backend, MODEL_SUBDIRS[COMFY])[kind])


def _download_name(url: str, resp) -> str:
    cd = resp.headers.get("content-disposition", "")
    m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd, re.I)
    name = m.group(1) if m else url.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1]
    name = re.sub(r'[<>:"/\\|?*]', "_", requests.utils.unquote(name)).strip() or "model"
    return name


def download_model(url: str, folder: str, progress: ProgressFn = lambda s: None,
                   cancel: Optional[threading.Event] = None, token: str = "") -> str:
    """Download a model or LoRA into folder; returns the saved path. Only
    .safetensors files are kept (.ckpt / .pt files can run code when a server
    loads them). Civitai links may need an API token."""
    import os
    if not url.startswith(("https://", "http://")):
        raise ImageGenError("Paste a download link (https://…).")
    headers = {"User-Agent": "CaptionCreator"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        resp = requests.get(url, stream=True, timeout=60, headers=headers,
                            allow_redirects=True)
    except requests.RequestException as e:
        raise ImageGenError(f"Couldn't download: {e}") from None
    if resp.status_code in (401, 403):
        raise ImageGenError("The site wants a login for this file. For Civitai, add your API "
                            "key (civitai.com → Account settings → API keys).")
    if resp.status_code >= 400:
        raise ImageGenError(f"Couldn't download: HTTP {resp.status_code}")
    name = _download_name(url, resp)
    if not name.lower().endswith(_SAFE_EXT):
        resp.close()
        raise ImageGenError(f"\"{name}\" isn't a .safetensors file. Only .safetensors models "
                            "are downloaded — other formats can run code on your PC.")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    part = path + ".part"
    total = int(resp.headers.get("content-length") or 0)
    done = 0
    try:
        with open(part, "wb") as f:
            for chunk in resp.iter_content(1 << 20):
                if cancel is not None and cancel.is_set():
                    raise ImageGenError("cancelled")
                f.write(chunk)
                done += len(chunk)
                progress(f"Downloading {name}… {done / 1e6:.0f}"
                         + (f" of {total / 1e6:.0f} MB" if total else " MB"))
        os.replace(part, path)
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise
    return path


def generate(backend: str, base: str, model: str, prompt: str, negative: str = "", *,
             preset: str = "light", shape: str = "Portrait", count: int = 1,
             steps: Optional[int] = None, cfg: Optional[float] = None,
             allow_explicit: bool = False, gif_workflow: str = "",
             subject: str = "woman", tags: str = "", loras: Optional[list] = None,
             sampler: str = "", scheduler: str = "",
             progress: ProgressFn = lambda s: None,
             cancel: Optional[threading.Event] = None, seed: Optional[int] = None) -> list:
    """Make the picture(s). Returns a list of results, each a list of PIL
    frames plus durations: [(frames, durations_ms)]. A still is one frame.
    gif_workflow (ComfyUI only) is a text-to-video workflow file to use
    instead of the built-in still workflow."""
    check_prompt(prompt)
    if not model and not gif_workflow:
        raise ImageGenError("Choose a model first.")
    p = dict(PRESETS.get(preset, PRESETS["light"]))
    if sampler in SAMPLERS:
        p["sampler"] = sampler
    if scheduler in SCHEDULERS:
        p["scheduler"] = scheduler
    width, height = size_for(preset, shape)
    steps = int(steps or p["steps"])
    cfg = float(cfg if cfg is not None else p["cfg"])
    count = max(1, min(4, int(count)))
    seed = random.randrange(2 ** 32) if seed is None else seed
    pos, neg = full_prompts(prompt, negative, allow_explicit, subject, tags)
    progress("Starting…")
    if gif_workflow:
        if backend != COMFY:
            raise ImageGenError("GIFs need ComfyUI (with an AnimateDiff text-to-video workflow).")
        wf = comfy_client.load_workflow(gif_workflow)
        filled, _notes = comfy_client.fill_workflow(wf, [], pos, negative=neg,
                                                    size=(width, height), seed=seed)
        files = _comfy_run(base, filled, progress, cancel)
        frames, durations = comfy_client.to_frames(files, comfy_client.workflow_fps(filled))
        return [(frames, durations)]
    if backend == COMFY:
        comfy_client.check(base)
        wf = comfy_txt2img(model, pos, neg, width, height, steps, cfg, p["sampler"],
                           p["scheduler"], seed, count, loras)
        files = _comfy_run(base, wf, progress, cancel)
    else:
        files = _a1111_run(base, a1111_payload(model, pos, neg, width, height, steps, cfg,
                                               p["sampler"], p["scheduler"], seed, count,
                                               loras),
                           progress, cancel)
    out = []
    for _name, data in files:
        try:
            img = Image.open(io.BytesIO(data))
            img.load()
        except Exception:
            continue
        out.append(([img.convert("RGB")], [0]))
    if not out:
        raise ImageGenError("The server finished but sent back no picture.")
    return out


# ---------------------------------------------------------------- prompt from a story

PROMPT_SYSTEM = (
    "You turn a TG caption story into a prompt for an image model (Stable Diffusion). "
    "Describe ONE adult {subject} as {pronoun} is at the end of the story (after the change): "
    "age 21 to 40, body, hair, face, expression, outfit (or lack of it), pose, and the "
    "setting and lighting. Comma-separated tags and short phrases, most important first, "
    "under 70 words. Photo style: \"photo, realistic\". Never mention anyone under 18, a "
    "real celebrity, or the story's plot, names or dialogue. Reply with only the prompt.")


def prompt_from_story_messages(story: str, hint: str = "", subject: str = "woman") -> list:
    """hint: the genre's picture guide (genres.image_hint)."""
    story = story.strip()
    if len(story) > 3500:
        story = story[:1200] + "\n…\n" + story[-2200:]
    system = PROMPT_SYSTEM.format(subject="man" if subject == "man" else "woman",
                                  pronoun="he" if subject == "man" else "she")
    if hint:
        system += " The story's genre shapes the picture: " + hint
    return [{"role": "system", "content": system},
            {"role": "user", "content": f"Story:\n{story}"}]


def clean_prompt(text: str) -> str:
    """The model's reply as a one-line prompt."""
    text = re.sub(r"^\s*(?:prompt|positive prompt)\s*:\s*", "", text.strip(), flags=re.I)
    text = text.strip().strip('"').replace("\n", ", ")
    return re.sub(r"\s*,\s*(,\s*)+", ", ", text).strip(" ,")
