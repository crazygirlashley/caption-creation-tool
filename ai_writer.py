"""Caption story writer backed by a local / self-hosted LLM.

Talks to any server exposing the OpenAI-compatible chat API — Ollama,
LM Studio, KoboldCpp, llama.cpp's llama-server, text-generation-webui — so
the user picks whatever open model they run themselves; nothing is sent to
a hosted service unless they point the URL at one. Pure (no Tk), so the
CaptionApp dialog and the tests share it.
"""

import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Callable, Iterator, Optional

import requests

import content_rules
from app_paths import BASE_DIR

SETTINGS_PATH = os.path.join(BASE_DIR, "ai_settings.json")

# Default OpenAI-compatible endpoints of the common local runners.
PRESETS = {
    "Ollama": "http://localhost:11434/v1",
    "LM Studio": "http://localhost:1234/v1",
    "KoboldCpp": "http://localhost:5001/v1",
    "llama.cpp server": "http://localhost:8080/v1",
    "text-generation-webui": "http://localhost:5000/v1",
}

DEFAULTS = {
    "base_url": PRESETS["Ollama"],
    "model": "",
    "api_key": "",
    "temperature": 0.9,
    # A model that can see pictures (e.g. Moondream, LLaVA), used only to
    # describe the caption's picture; "" = don't look at the picture.
    "vision_model": "",
    # How stories read — a key of STYLES.
    "style": "Smutty & casual",
}

# label -> approximate word target. Full TG caption stories usually run
# 500-1000+ words (the caption panel grows to fit them).
LENGTHS = {
    "Very short (~60 words)": 60,
    "Short (~150 words)": 150,
    "Medium (~300 words)": 300,
    "Long (~500 words)": 500,
    "Very long (1000+ words)": 1100,
}

# X-Change: the pill universe of a whole genre of TG captions, as the
# X-Change community wiki describes it. A pill is Color + Duration + Flavor.
XCHANGE_COLORS = {
    "Pink": ("man", "woman", "a Pink pill turns a man into a woman"),
    "Blue": ("woman", "man", "a Blue pill turns a woman into a man"),
    "Purple": ("person", "person", "a Purple pill is mix and match — any combination of "
               "gender and sex, like a woman with a penis or a man with a vagina"),
}
XCHANGE_DURATIONS = {
    "Basic": ("X-Change Basic, the affordable hallmark pill: it lasts 24 hours or less, then "
              "you turn back. It's impossible to get pregnant on Basic, and it protects "
              "against STDs."),
    "X-Tra Strength": ("X-Change X-Tra Strength, more expensive: it lasts about 30 days. "
                       "Pregnancy is possible but very unlikely — and if it happens, the "
                       "change is permanent. Taking 12 back to back without a break also "
                       "makes it permanent."),
    "Plus": ("X-Change Plus, the very expensive deluxe pill: the change is permanent from "
             "the moment it's taken, with no way to turn back. You're indistinguishable "
             "from anyone else of that gender, pros and cons included."),
}
# Flavors add an effect on top of the duration (the wiki leaves the details
# to each author). "" = none.
XCHANGE_FLAVORS = {
    "Bimbo": "you become a hypersexualized, ditzy bombshell version of the new gender",
    "Candy": "kissing and bodily fluids are vastly improved and can taste like candy",
    "Choice": ("they come in linked pairs — the first pill changes you, only its paired "
               "pill changes you back, so losing it means you're stuck"),
    "Clone": "a special order (usually needs DNA) that turns you into one specific person",
    "Compliant": "you do whatever you're told while it lasts",
    "Continue": ("every orgasm extends the duration (a 24-hour pill gets another 24 hours); "
                 "too many and it becomes permanent"),
    "Cum-Cure": "you only turn back after swallowing a creamy load",
    "Custom": "a one-off pill that does something unique — whatever the story needs",
    "Denial": "you still get horny, but you can't climax while it lasts",
    "Drain": "the more you cum, the dumber you get, until it wears off",
    "Dreamwalker": "no physical change — a lucid dream as the new gender",
    "Forget": "once the change is done you don't remember taking it; you think you've always been this way",
    "Knock-Off": "a cheap, unofficial copy with severe side effects",
    "Leash": ("for 7 days you're bonded to the first person you see after changing: past "
              "100 meters from them you get anxious, past 500 meters sick and dizzy, and "
              "being near them feels more and more comforting"),
    "Match": "a special order linked to one person — you can only climax with them",
    "Oral": "you enjoy using your mouth on things far more",
    "Passion": "especially powerful orgasms",
    "Psyche": "another personality controls your body while it lasts",
    "Quota": "you turn back only after sleeping with a set number of people",
    "Resistance": "every orgasm has a chance of making the change permanent",
    "Swell": "you gain a lot of extra weight along with the change",
    "Synthetic": ("you become a living silicone sex doll — heightened sensitivity, fully "
                  "conscious, but unable to move"),
    "Synthetic Plus": ("an upgraded Synthetic with limited movement and extra-stimulating "
                       "muscles; conscious, but you can't fully hold up your own weight"),
    "Wearable": "clothing or items infused with X-Change; the change lasts while you wear them",
    "Breeder": ("(needs a vagina) greatly increased fertility; getting pregnant makes the "
                "change permanent"),
    "Surrogate": "(needs a vagina) you can get pregnant, and turn back afterwards",
    "X-Tend": ("(needs a vagina) a week-long pill: take a creampie from someone bigger than "
               "you were and don't orgasm all week, and your cock comes back bigger — but "
               "cum even once and it comes back smaller"),
    "Bull": "(needs a penis) greatly increased potency",
    "Sissy": "(needs a penis) you can only get hard or climax through anal sex",
}


# The other built-in genres (Auto Closet, TG Glue, Role Exchanger, TG Virus):
# one module each in genres/.
from genres import GENRES, RANDOM, genre_guide  # noqa: E402,F401


def xchange_title(pill: dict) -> str:
    """The caption title for a pill: "X-Change", "X-Change Plus",
    "X-Change X-Tra Strength Bimbo"... (Basic is just "X-Change")."""
    parts = ["X-Change"]
    if pill.get("duration") and pill["duration"] != "Basic":
        parts.append(pill["duration"])
    if pill.get("flavor"):
        parts.append(pill["flavor"])
    return " ".join(parts)


def xchange_guide(pill: dict) -> str:
    """What the writer needs to know to write this pill's X-Change story."""
    color = pill.get("color") or "Pink"
    before, after, color_rule = XCHANGE_COLORS.get(color, XCHANGE_COLORS["Pink"])
    duration = pill.get("duration") or "Basic"
    flavor = pill.get("flavor") or ""
    title = xchange_title(dict(pill, color=color, duration=duration))
    if color == "Pink":
        who = ("set up who the guy is and why he ends up taking the pill — punishment, "
               "revenge, a prank, a dare, money or curiosity; he's often tricked or made "
               "to take it. Describe the fast change in his body. After the change, call "
               "her she/her. Her new body is extra sensitive and she gets turned on easily, "
               "and the story builds to her first sexual experiences as a woman.")
    elif color == "Blue":
        who = ("set up who she is and why she ends up taking the pill. Describe the fast "
               "change in her body. After the change, call him he/him, and the story builds "
               "to his first experiences as a man.")
    else:
        who = ("set up who takes the pill and why, describe the exact mix of body they end "
               "up with, and build to their first experiences with it.")
    rules = (f"X-Change pills change your body within seconds; {color_rule}. "
             f"This one is {XCHANGE_DURATIONS[duration]}")
    if flavor:
        rules += f" Its flavor is {flavor}: {XCHANGE_FLAVORS.get(flavor, flavor)}."
    return (
        "This is an X-Change caption. In its world X-Change is a legal, over-the-counter "
        "pill everyone knows about. X-Change stories usually go like this: " + who +
        f" Name the pill by its full name, \"{title}\". The pill's rules matter and often "
        "drive the twist. End on a punchy last line. Follow these rules exactly and don't "
        "invent different ones: " + rules
    )


# How the story reads. Captions are read fast, by everyone: the default is
# the plain, dirty-minded voice typical of TG captions, not literary prose.
STYLES = {
    "Smutty & casual": (
        "Write it like a typical TG caption on DeviantArt or Reddit: plain everyday words "
        "an average reader uses, short punchy sentences, casual and conversational, a bit "
        "dirty and teasing. Lean into the smutty side — how her new body looks and feels, how "
        "turned on and flustered she gets. No fancy vocabulary, no poetic metaphors, no "
        "flowery or literary prose."),
    "Steamy romance": (
        "Write it in a warm, steamy romance-novel voice: emotional, flirty and sensual, in "
        "easy everyday language — not purple prose."),
    "Literary": (
        "Write it as polished literary fiction, with rich imagery and careful word choice."),
}
DEFAULT_STYLE = "Smutty & casual"

# The image is the reader's to look at; the story never talks about it.
NO_PICTURE_TALK = (
    "Never mention or refer to a picture, photo, image, caption or the reader looking at "
    "anything — no \"the woman in the picture\", \"as pictured\", \"the caption's "
    "image\". Describe the character directly, as part of the story's own world."
)

SYSTEM_PROMPT = (
    "You are a fiction writer for an adult caption-art community that makes "
    "TG (gender transformation) captions: an image paired with a short story "
    "panel. Turn the user's prompt into a story told in the "
    "point of view and tense the prompt asks for (default: the main "
    "character's first-person POV). {style} Keep the user's key beats, names and any "
    "quoted lines, ending on the line or twist the prompt gives. Aim for about "
    "{words} words, written as one continuous block of text with no paragraph breaks. "
    "Output only the story text — no title, no preamble, no notes "
    "or disclaimers, no markdown. " + NO_PICTURE_TALK + "\n\n"
    + content_rules.WRITING_RULES.replace("{", "{{").replace("}", "}}")
)


class AIWriterError(Exception):
    """A user-presentable failure (unreachable server, bad model, ...)."""


class ContentBlocked(AIWriterError):
    """A request or reply crossed the content rules (see content_rules)."""


class Garbled(AIWriterError):
    """The model's reply broke down into gibberish and was stopped."""


GARBLED_MESSAGE = (
    "The AI's writing broke down into gibberish (words falling apart into bits of "
    "letters), so it was stopped and taken back. Try again — if it keeps happening, "
    "lower the Temperature in AI Writer Settings or pick a shorter length.")

# Small models sometimes degenerate mid-reply into broken-up tokens
# ("Gr e at ?" s he challe nged"). Real writing has almost no 1-2 letter
# "words" that aren't real words; the broken kind is mostly them.
_SHORT_WORDS = {"a", "i", "an", "as", "at", "be", "by", "do", "go", "he", "if", "in", "is",
                "it", "me", "my", "no", "of", "oh", "ok", "on", "or", "so", "to", "up", "us",
                "we", "am", "ah", "um", "eh", "ya", "yo", "hi", "ex", "tv", "pc", "ai", "uh",
                "mm", "hm", "dj", "ma", "pa", "ty", "lb", "kg", "cm", "mr", "ms", "dr", "st",
                "ll", "ve", "re", "s", "t", "d", "m"}
_GARBLE_WINDOW = 80       # words looked at
_GARBLE_SHARE = 0.25      # share of fragments in the window that means gibberish


def garbled_share(text: str) -> float:
    """Share of the words in text that are 1-2 letter fragments, not words."""
    words = re.findall(r"[A-Za-z]+", text)
    return sum(1 for w in words if len(w) <= 2 and w.lower() not in _SHORT_WORDS) / max(1, len(words))


def _not_garbled(chunks: Iterator[str]) -> Iterator[str]:
    """Pass a reply through, raising Garbled once its latest words turn
    into gibberish."""
    recent = ""
    for chunk in chunks:
        recent = (recent + chunk)[-1500:]
        words = recent.split()
        if len(words) >= _GARBLE_WINDOW // 2 and \
                garbled_share(" ".join(words[-_GARBLE_WINDOW:])) > _GARBLE_SHARE:
            raise Garbled(GARBLED_MESSAGE)
        yield chunk


def check_request(*texts: str, minor_context: bool = False) -> None:
    """Refuse a request that crosses the content rules before it's sent.
    minor_context: the picture may show someone under 18."""
    why = content_rules.blocked_reason("\n".join(t or "" for t in texts), minor_context)
    if why:
        raise ContentBlocked(content_rules.message(why))


def _guarded(chunks: Iterator[str], minor_context: bool = False) -> Iterator[str]:
    """Pass a reply through, stopping it if it crosses the content rules (an
    uncensored model can ignore its instructions). Checks a window that
    overlaps chunk boundaries, so terms split across chunks are still caught."""
    tail = ""
    for chunk in chunks:
        tail = (tail + chunk)[-400:]
        why = content_rules.blocked_reason(tail, minor_context)
        if why:
            if why.startswith("it's "):
                why = "the AI's reply is " + why[5:]
            elif why.startswith("it "):
                why = "the AI's reply " + why[3:]
            raise ContentBlocked(content_rules.message(why))
        yield chunk


def picture_may_show_minor(picture: str) -> bool:
    """A picture description (describe_image) flagged as maybe under 18."""
    return picture.strip().upper().startswith(content_rules.MINOR_MARK)


def load_settings() -> dict:
    settings = dict(DEFAULTS)
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            settings.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return settings


def save_settings(settings: dict) -> None:
    with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump({k: settings.get(k, v) for k, v in DEFAULTS.items()}, f, indent=2)


def _headers(api_key: str) -> dict:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _url(base_url: str, path: str) -> str:
    return base_url.rstrip("/") + path


def list_models(base_url: str, api_key: str = "", timeout: float = 5.0) -> list:
    """Model ids the server reports at GET /models."""
    try:
        resp = requests.get(_url(base_url, "/models"), headers=_headers(api_key),
                            timeout=timeout)
        resp.raise_for_status()
        data = resp.json().get("data", [])
    except requests.ConnectionError:
        raise AIWriterError(_unreachable_msg(base_url)) from None
    except (requests.RequestException, ValueError) as e:
        raise AIWriterError(f"Couldn't list models from {base_url}: {e}") from None
    return sorted(m.get("id", "") for m in data if m.get("id"))


def _unreachable_msg(base_url: str) -> str:
    return (f"Couldn't reach a model server at {base_url}.\n\n"
            "Start your local LLM app (e.g. Ollama or LM Studio) and load a "
            "model, then check the address under ⚙ Settings → AI Writer.")


# ---------------------------------------------------------------------------
# Author styles: the user's own stories, turned into a style profile the
# writer imitates. Kept next to the app in author_profiles.json
# ({name: {"samples": [text, ...], "profile": text}}), never shipped.
# ---------------------------------------------------------------------------
AUTHORS_PATH = os.path.join(BASE_DIR, "author_profiles.json")
AUTHOR_PREFIX = "Author: "
# How much of the samples the profile builder reads (small local models
# have small context windows), and how much of them the writer sees as
# voice examples.
_PROFILE_SAMPLE_WORDS = 3000
AUTHOR_PHRASES_NOTE = (
    "Their favorite words and phrases are seasoning, not a checklist: use a few of them, "
    "each at most once and only where it fits naturally. Never repeat a catchphrase, and "
    "don't build the story around them. The same goes for swear words: a few in the whole "
    "story hit harder than one in every sentence.")
_EXCERPT_WORDS = 180

PROFILE_PROMPT = (
    "You are a writing coach. Read these stories by one author and describe how they "
    "write, so another writer could imitate them closely. Cover: point of view and tense; "
    "sentence length and rhythm; vocabulary and reading level; tone and humor; how they "
    "describe bodies, clothes and transformations; how explicit and how dirty they get; "
    "dialogue habits; favorite words or phrases; how they open a story and how they end "
    "one; anything distinctive. Describe the style only — not the plots or the "
    "characters. Write it as a short bulleted style guide (10 to 15 bullets), with no "
    "preamble."
)


def load_authors() -> dict:
    try:
        with open(AUTHORS_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_authors(authors: dict) -> None:
    with open(AUTHORS_PATH, "w", encoding="utf-8") as f:
        json.dump(authors, f, indent=2, ensure_ascii=False)


def author_style_names() -> list:
    return [AUTHOR_PREFIX + n for n in sorted(load_authors(), key=str.lower)]


def _clip_words(text: str, n: int) -> str:
    """The first ~n words of text, cut back to the end of a sentence."""
    words = text.split()
    if len(words) <= n:
        return " ".join(words)
    clipped = " ".join(words[:n])
    end = max(clipped.rfind(c) for c in ".!?")
    return clipped[:end + 1] if end > len(clipped) // 2 else clipped + "…"


def stream_profile(samples: list, settings: dict,
                   cancel: Optional[threading.Event] = None) -> Iterator[str]:
    """Stream a style guide for the author of `samples` (their own stories)."""
    samples = [s.strip() for s in samples if s and s.strip()]
    if not samples:
        raise AIWriterError("Add at least one story first.")
    check_request(*samples)
    per = max(300, _PROFILE_SAMPLE_WORDS // len(samples))
    text = "\n\n---\n\n".join(_clip_words(s, per) for s in samples)
    messages = [{"role": "system", "content": PROFILE_PROMPT},
                {"role": "user", "content": text}]
    yield from _no_repeats(_not_garbled(_stream_chat(messages, 700, settings, cancel,
                                                     timeout=600, temperature=0.4)))


def _no_repeats(chunks: Iterator[str]) -> Iterator[str]:
    """Pass the guide through line by line. Small models tend to start the
    whole guide over once they've finished it: stop when a top-level
    heading comes round again, and drop exact repeats of a line."""
    seen_lines, seen_heads, buf = set(), set(), ""

    def _emit(line: str):
        """The line to pass on, "" to drop it, or None to stop."""
        key = line.strip().lower()
        # A top-level bullet with a label ("- Tone & Humor: ...") is a heading.
        if line[:1] in "-*" and ":" in key:
            head = key.split(":", 1)[0].lstrip("-* ").strip()
            if head in seen_heads:
                return None          # the guide is starting over
            seen_heads.add(head)
        if key in seen_lines:
            return ""
        if key:
            seen_lines.add(key)
        return line + "\n"

    for chunk in chunks:
        buf += chunk
        while "\n" in buf:
            line, buf = buf.split("\n", 1)
            out = _emit(line)
            if out is None:
                return
            if out:
                yield out
    if buf:
        out = _emit(buf)
        if out:
            yield out


def style_instructions(style: str) -> str:
    """The {style} part of the writer's prompt: a built-in style, or an
    author's profile plus short excerpts of their writing to match."""
    if style.startswith(AUTHOR_PREFIX):
        author = load_authors().get(style[len(AUTHOR_PREFIX):])
        if author and (author.get("profile") or author.get("samples")):
            parts = ["Write it in the style of the author described below — match their "
                     "voice, sentence length, vocabulary, tone, humor and how explicit they "
                     "get, as closely as you can. Use their style, not their plots."]
            if author.get("profile"):
                # Small models treat a guide's "favorite phrases" as a
                # checklist and repeat them; said after the guide, it sticks.
                parts.append("Their style guide:\n" + author["profile"].strip()
                             + "\n\n" + AUTHOR_PHRASES_NOTE)
            excerpts = [_clip_words(s, _EXCERPT_WORDS)
                        for s in (author.get("samples") or [])[:2] if s.strip()]
            if excerpts:
                parts.append("Short excerpts of their writing, for the voice only:\n"
                             + "\n\n".join(f'"{e}"' for e in excerpts))
            return "\n\n".join(parts)
    return STYLES.get(style, STYLES[DEFAULT_STYLE])


# Photo framing in a picture description ("The image features a woman...,
# possibly posing for a photo") that small writers copy straight into the
# story. Cut before the notes reach the writer.
_CAMERA_TALK = [
    (re.compile(r"\b(?:the|this)\s+(?:image|picture|photo|photograph)\s+(?:features|shows|"
                r"depicts|captures)\s+", re.I), ""),
    (re.compile(r",?\s*(?:and\s+)?(?:(?:possibly|perhaps|likely|probably)\s+)?(?:posing|smiling|"
                r"looking)\s+(?:for|at|into|towards?)\s+(?:a|the)\s+(?:photo(?:graph)?|picture|"
                r"camera|selfie|photoshoot)\b", re.I), ""),
    (re.compile(r",?\s*(?:as if\s+)?(?:for|at|into|towards?)\s+the\s+camera\b", re.I), ""),
]


def _notes_without_camera(picture: str) -> str:
    notes = picture.strip()
    for pattern, repl in _CAMERA_TALK:
        notes = pattern.sub(repl, notes)
    # A cut at the start of a sentence leaves it lowercase.
    return re.sub(r"(^|[.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), notes)


def build_messages(prompt: str, words: int, picture: str = "",
                   style: str = DEFAULT_STYLE, xchange: Optional[dict] = None,
                   genre: Optional[dict] = None) -> list:
    """`picture` is a description of the caption's image, if there is one,
    so the story can match who and what is in it. `style`: a key of STYLES.
    `xchange`: a pill ({"color", "duration", "flavor"}) to write an X-Change
    story about."""
    user = prompt.strip()
    if xchange:
        user = xchange_guide(xchange) + "\n\n" + user
    elif genre_guide(genre):
        user = genre_guide(genre) + "\n\n" + user
    if picture.strip():
        note = ""
        if picture_may_show_minor(picture):
            picture = picture.strip()[len(content_rules.MINOR_MARK):].strip()
            note = (" The main character may be under 18, so the story must be "
                    "completely non-sexual.")
        user = ("Private notes for you, the writer — how the story's main character looks "
                f"by the end:\n{_notes_without_camera(picture)}\n\n"
                "Write the character to match these notes, in the story's own words. "
                "The notes describe a picture the reader sees beside the story; never "
                f"mention that picture, or any picture, photo or image.{note}\n\n{user}")
    return [
        {"role": "system", "content": SYSTEM_PROMPT.format(
            words=words, style=style_instructions(style))},
        {"role": "user", "content": user},
    ]


# ---------------------------------------------------------------------------
# Looking at the picture: a vision model describes it, and the description
# goes into the writer's prompt. The writing model itself needn't see, so any
# uncensored text model still does the writing.
# ---------------------------------------------------------------------------

DESCRIBE_PROMPT = (
    "Describe this picture for a fiction writer, in 3 to 5 plain sentences. "
    "Cover the person or people (apparent gender presentation, hair, makeup, "
    "body, clothing or lingerie, pose, facial expression), what they seem to be "
    "doing, and the setting and mood. This is an adult art community; describe "
    "nudity or sexual content matter-of-factly if present. Don't guess names or "
    "exact ages, and don't add opinions or warnings. But if anyone in the picture "
    "looks like they could be under 18, start your reply with \"MINOR:\" and describe "
    "them without any sexual detail."
)

# Vision models offered for one-click download through Ollama:
# (tag, label, download GB, RAM GB needed)
VISION_MODELS = [
    ("moondream", "Moondream 2 — small and quick, short descriptions", 1.7, 4),
    ("llava:7b", "LLaVA 7B — more detail", 4.7, 10),
    ("minicpm-v", "MiniCPM-V 8B — the most detail, needs a strong PC", 5.5, 12),
]

_DESCRIBE_MAX_SIDE = 768


def image_data_url(img) -> str:
    """A PIL image as a JPEG data: URL, shrunk to what vision models use."""
    import base64
    import io
    im = img.convert("RGB")
    im.thumbnail((_DESCRIBE_MAX_SIDE, _DESCRIBE_MAX_SIDE))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def describe_image(img, settings: dict, cancel: Optional[threading.Event] = None) -> str:
    """A short description of a PIL image from settings["vision_model"]."""
    model = (settings.get("vision_model") or "").strip()
    if not model:
        raise AIWriterError("No picture model is set — choose one under "
                            "⚙ Settings → AI Writer → Picture model.")
    messages = [{"role": "user", "content": [
        {"type": "text", "text": DESCRIBE_PROMPT},
        {"type": "image_url", "image_url": {"url": image_data_url(img)}},
    ]}]
    try:
        text = "".join(_guarded(_stream_chat(messages, 300, dict(settings, model=model),
                                             cancel, timeout=240, temperature=0.2)))
    except AIWriterError as e:
        if isinstance(e, ContentBlocked):
            raise
        if "image" in str(e).lower() or "vision" in str(e).lower() or "400" in str(e):
            raise AIWriterError(f"{model} couldn't read the picture — it may not be a model "
                                f"that can see images.\n\n{e}") from None
        raise
    text = " ".join(text.split())
    if text.upper().startswith("MINOR"):
        # Keep the flag in one standard form at the front; stories about
        # this picture are then kept non-sexual (see stream_story).
        rest = text[5:].lstrip(" :.-—")
        text = f"{content_rules.MINOR_MARK} {rest or 'a young person'}"
    return text


APPEARANCE_PROMPT = (
    "List how the main person in this picture looks, for a writer who has to match it "
    "exactly. Use these lines, each short and specific, with colors:\n"
    "Hair: (color, length, style)\n"
    "Eyes:\n"
    "Skin:\n"
    "Body: (build, figure)\n"
    "Face & makeup:\n"
    "Clothing: (each garment with its color, fit and material, top to bottom — say "
    "plainly if they're nude or in lingerie)\n"
    "Shoes & accessories:\n"
    "Pose & setting:\n"
    "Write \"not visible\" for anything you can't see. This is an adult art community; "
    "don't guess names or exact ages, and don't add opinions or warnings. But if anyone "
    "in the picture looks like they could be under 18, start your reply with \"MINOR:\" "
    "and leave out any sexual detail."
)


def describe_appearance(img, settings: dict, cancel: Optional[threading.Event] = None) -> str:
    """The main person's appearance, one attribute per line (hair, eyes,
    clothing with colors...), from settings["vision_model"] — what "Match
    the picture" corrects a story against. A possible minor is flagged the
    same way as describe_image's."""
    model = (settings.get("vision_model") or "").strip()
    if not model:
        raise AIWriterError("No picture model is set — choose one under "
                            "⚙ Settings → AI Writer → Picture model.")
    messages = [{"role": "user", "content": [
        {"type": "text", "text": APPEARANCE_PROMPT},
        {"type": "image_url", "image_url": {"url": image_data_url(img)}},
    ]}]
    try:
        text = "".join(_guarded(_stream_chat(messages, 400, dict(settings, model=model),
                                             cancel, timeout=240, temperature=0.1)))
    except AIWriterError as e:
        if isinstance(e, ContentBlocked):
            raise
        if "image" in str(e).lower() or "vision" in str(e).lower() or "400" in str(e):
            raise AIWriterError(f"{model} couldn't read the picture — it may not be a model "
                                f"that can see images.\n\n{e}") from None
        raise
    lines = [" ".join(line.split()) for line in text.strip().splitlines()]
    text = "\n".join(line for line in lines if line)
    if text.upper().startswith("MINOR"):
        rest = text[5:].lstrip(" :.-—")
        text = f"{content_rules.MINOR_MARK} {rest or 'a young person'}"
    return text


AGE_CHECK_PROMPT = (
    "Look at the people in this picture. Does anyone in it look like a child or a "
    "teenager, or otherwise possibly under 18? Answer with exactly one word: YES or NO."
)


def looks_underage(img, settings: dict, cancel: Optional[threading.Event] = None) -> bool:
    """Ask the picture model whether anyone in the picture may be under 18
    (used before making AI video from it). Raises AIWriterError if there's no
    picture model or it can't be reached."""
    model = (settings.get("vision_model") or "").strip()
    if not model:
        raise AIWriterError("No picture model is set.")
    messages = [{"role": "user", "content": [
        {"type": "text", "text": AGE_CHECK_PROMPT},
        {"type": "image_url", "image_url": {"url": image_data_url(img)}},
    ]}]
    reply = "".join(_stream_chat(messages, 400, dict(settings, model=model), cancel,
                                 timeout=240, temperature=0.0)).strip()
    head = reply.upper()
    if head.startswith("NO"):
        return False
    if head.startswith("YES"):
        return True
    # Small picture models (Moondream through Ollama) don't answer the
    # question — they describe the picture. Judge the description then.
    return description_suggests_minor(reply)


_YOUTH_WORDS = re.compile(
    r"\b(?:child|children|kid|kids|boy|boys|girl|girls|teen\w*|toddler\w*|bab(?:y|ies)|"
    r"infant\w*|young\w*|little|youth\w*|student\w*|school\w*|minor|minors|juvenile\w*|"
    r"adolescen\w*|preteen\w*|tween\w*|daughter|son)\b", re.I)
_ADULT_WORDS = re.compile(r"\b(?:woman|women|man|men|lady|ladies|adult|adults|gentlem[ae]n)\b",
                          re.I)


def description_suggests_minor(text: str) -> bool:
    """For a picture description that doesn't answer the age question:
    adult only when it calls the person a woman, man or lady (or adult)
    and nothing in it hints at youth. Anything unclear counts as a possible
    minor — better to refuse an adult's picture by mistake than to accept a
    minor's."""
    if _YOUTH_WORDS.search(text) or content_rules.mentions_minor(text):
        return True
    return not _ADULT_WORDS.search(text)


class _ThinkFilter:
    """Drop <think>...</think> reasoning blocks (Qwen3, DeepSeek-R1 and
    similar emit these) from a stream of text chunks whose tag boundaries
    can fall anywhere."""

    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self) -> None:
        self._buf = ""
        self._inside = False

    def feed(self, chunk: str) -> str:
        self._buf += chunk
        out = []
        while True:
            tag = self.CLOSE if self._inside else self.OPEN
            idx = self._buf.find(tag)
            if idx == -1:
                # Hold back a possible partial tag at the end of the buffer.
                keep = 0
                for n in range(len(tag) - 1, 0, -1):
                    if self._buf.endswith(tag[:n]):
                        keep = n
                        break
                ready, self._buf = self._buf[:len(self._buf) - keep], self._buf[len(self._buf) - keep:]
                if not self._inside:
                    out.append(ready)
                break
            if not self._inside:
                out.append(self._buf[:idx])
            self._buf = self._buf[idx + len(tag):]
            self._inside = not self._inside
        return "".join(out)

    def flush(self) -> str:
        rest, self._buf = self._buf, ""
        return "" if self._inside else rest


EDIT_SYSTEM_PROMPT = (
    "You are an editor for an adult caption-art community that makes TG "
    "(gender transformation) captions: an image paired with a short story "
    "panel. Revise the text the user sends as instructed: {instruction} "
    "Unless the instruction says otherwise, keep the point of view, tense, "
    "names, any quoted dialogue, emoji and the ending line, and its voice and reading level: "
    "don't make it fancier, more formal or more literary — plain words stay plain. "
    "Output only the revised "
    "text — no title, preamble, notes, quotation marks around it, or markdown. "
    + NO_PICTURE_TALK + "\n\n"
    + content_rules.WRITING_RULES.replace("{", "{{").replace("}", "}}")
)

# key -> (menu label, instruction; {words} is the target length)
EDIT_ACTIONS = {
    "smooth": ("Smooth & polish",
               "Improve the flow and fix awkward phrasing, keeping the same casual "
               "voice and the length about the same (about {words} words)."),
    "shorten": ("Shorten to fit",
                "Condense it to about {words} words, keeping the key story beats, the "
                "strongest details and the final line."),
    "expand": ("Add more detail",
               "Expand it to about {words} words with richer sensory, physical and "
               "emotional detail, without changing what happens."),
    "grammar": ("Fix spelling & grammar",
                "Fix only spelling, grammar and punctuation. Change as little as "
                "possible and keep the wording, style and length."),
    "spicy": ("Make it more erotic",
              "Make it more erotic and sexy: heighten the desire, tension and physical "
              "sensation, the character's arousal and the sensual detail of bodies, clothes "
              "and touch, with bolder, steamier language — about {words} words. Keep what "
              "happens, the characters, the point of view and the final line. Everyone in it "
              "is an adult."),
    # {picture} is describe_appearance()'s list for the caption's picture.
    "match": ("Match the picture (clothes, hair…)",
              "The story's character must end up looking exactly like this:\n{picture}\n"
              "Find every description of the character's appearance as they are at the end "
              "of the story — after any transformation — and correct each detail that "
              "contradicts that description: clothing and its colors, hair color and style, "
              "eye color, skin, body, makeup, shoes and accessories. Replace the wrong detail "
              "with the right one, in the story's own voice, and where the ending barely "
              "describes them, work in one or two of those details. Leave "
              "descriptions of how they looked before the change as they are, and ignore "
              "anything marked \"not visible\". Change nothing else: keep the plot, wording, "
              "names, dialogue, the length (about {words} words) and the final line."),
}

# Faithful edits run cooler, so the model changes only what it was asked to.
_COOL_EDITS = ("Fix only spelling", "must end up looking exactly like")


def edit_instruction(action: str, words: int, custom: str = "", picture: str = "") -> str:
    if action == "custom":
        return custom.strip().rstrip(".") + "."
    if action == "match":
        picture = picture.strip()
        if picture_may_show_minor(picture):
            picture = picture[len(content_rules.MINOR_MARK):].strip()
        return EDIT_ACTIONS[action][1].format(words=words, picture=picture)
    return EDIT_ACTIONS[action][1].format(words=words)


# Talk about the caption's picture that a model may still slip into the
# story ("The woman in the caption's picture had emerged..."). Phrases are
# cut out of their sentence; a sentence that is about the picture itself is
# dropped. Story mentions of photos ("she looked at the photo") stay.
_PICTURE_WHERE = (r"(?:above|here|below|beside)")
_PICTURE_CORE = (
    r"(?:(?:shown|seen|depicted|pictured|featured|visible)\s+)?(?:in|from|of|on)\s+"
    r"(?:the|this|that|our)\s+(?:caption(?:'s|s)?|attached|accompanying|above|reference|"
    r"caption\s+art)\s+(?:picture|photo|photograph|image|pic|art)"
    r"(?:\s+" + _PICTURE_WHERE + r")?"
    r"|(?:(?:shown|seen|depicted|pictured|visible)\s+)?in\s+(?:the|this)\s+image"
    r"(?:\s+" + _PICTURE_WHERE + r")?"
    # "as pictured", "pictured above" — not "he pictured her" (imagined).
    r"|as\s+pictured(?:\s+" + _PICTURE_WHERE + r")?|pictured\s+" + _PICTURE_WHERE
)
# "the necklace in the picture": caption talk — unless the story has a photo
# of its own by then ("I'll send a pic... The woman in the photo had his
# eyes"), or it's plainly one ("in the picture of her mom", "in the photo
# she took").
_PICTURE_BARE = (
    r"(?:(?:shown|seen|depicted|visible)\s+)?in\s+the\s+(?:picture|photo|photograph|pic)"
    r"(?!\s+(?:of|on|from|frame|album|booth)\b"
    r"|\s+(?:that\s+|which\s+)?(?:he|she|they|I|we|you|my|his|her|their|our|mom|dad)\b)"
    r"(?:\s+" + _PICTURE_WHERE + r")?"
)
_STORY_PHOTO = re.compile(r"\b(?:pics?|pictures?|photos?|photographs?|selfies?|cameras?|"
                          r"snapshots?|polaroids?|snapped)\b", re.I)


def _picture_patterns(core: str) -> tuple:
    # ", as pictured," — set off by commas on both sides: the commas go too.
    return (re.compile(r",\s*\b(?:" + core + r")\b\s*,", re.I),
            re.compile(r",?\s*\b(?:" + core + r")\b", re.I))


_PICTURE_ASIDE, _PICTURE_PHRASE = _picture_patterns(_PICTURE_CORE + "|" + _PICTURE_BARE)
# Once the story has a photo of its own, "in the picture" is about that one.
_PICTURE_ASIDE_STORY, _PICTURE_PHRASE_STORY = _picture_patterns(_PICTURE_CORE)
_PICTURE_SENTENCE = re.compile(
    r"\b(?:caption(?:'s)?\s+(?:picture|photo|image)|the\s+(?:picture|photo|image|photograph)\s+"
    r"(?:shows|showed|depicts|depicted|captures|captured)|in\s+the\s+caption\b|"
    r"this\s+(?:picture|photo|image)\b|as\s+(?:shown|seen)\s+(?:above|here))",
    re.I)
_SENTENCE_END = re.compile(r"[.!?…][\"”’')\]]*(?=\s)|\n")


def _clean_sentence(sentence: str, story_photo: bool = False) -> str:
    """sentence without picture talk; story_photo: the story has already
    mentioned a photo of its own."""
    aside, phrase = ((_PICTURE_ASIDE_STORY, _PICTURE_PHRASE_STORY) if story_photo
                     else (_PICTURE_ASIDE, _PICTURE_PHRASE))
    cleaned = phrase.sub("", aside.sub("", sentence))
    if _PICTURE_SENTENCE.search(cleaned):
        # Keep its line break, if it ended one, so paragraphs don't merge.
        return "\n" if sentence.endswith("\n") else ""
    if cleaned != sentence:
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
        cleaned = re.sub(r"\s+([,.;:!?…])", r"\1", cleaned)
        # Restore the leading space a removal at the start may have eaten.
        if sentence[:1].isspace() and not cleaned[:1].isspace():
            cleaned = sentence[:len(sentence) - len(sentence.lstrip())] + cleaned
    return cleaned


def no_picture_talk(chunks: Iterator[str]) -> Iterator[str]:
    """Pass story text through sentence by sentence (as it streams), with
    any talk about the caption's picture taken out."""
    buf = ""
    started = False
    story_photo = False      # the story has mentioned a photo of its own

    def _clean(sentence: str) -> str:
        nonlocal story_photo
        cleaned = _clean_sentence(sentence, story_photo)
        story_photo = story_photo or bool(_STORY_PHOTO.search(cleaned))
        return cleaned

    def _emit(text: str) -> str:
        nonlocal started
        if not started:
            # A dropped opening sentence mustn't leave the story starting
            # with a space.
            text = text.lstrip(" \t")
            started = bool(text)
        return text

    for chunk in chunks:
        buf += chunk
        last = None
        for m in _SENTENCE_END.finditer(buf):
            last = m
        if last is None:
            continue
        ready, buf = buf[:last.end()], buf[last.end():]
        out, pos = [], 0
        for m in _SENTENCE_END.finditer(ready):
            out.append(_clean(ready[pos:m.end()]))
            pos = m.end()
        if ready[pos:]:
            out.append(_clean(ready[pos:]))
        text = _emit("".join(out))
        if text:
            yield text
    if buf:
        text = _emit(_clean(buf))
        if text:
            yield text


def stream_edit(text: str, instruction: str, words: int, settings: dict,
                cancel: Optional[threading.Event] = None,
                minor_context: bool = False) -> Iterator[str]:
    """Yield a revised version of text as it streams. minor_context: the
    picture the edit is matched to may show someone under 18, so nothing
    sexual is allowed in or out."""
    check_request(text, instruction, minor_context=minor_context)
    if (instruction.startswith("Make it more erotic")
            and (minor_context or content_rules.mentions_minor(text))):
        # Making a story sexual is only for stories about adults.
        raise ContentBlocked(content_rules.message(
            "it would make a story about someone under 18 sexual"))
    messages = [
        {"role": "system", "content": EDIT_SYSTEM_PROMPT.format(instruction=instruction)},
        {"role": "user", "content": text.strip()},
    ]
    temperature = 0.3 if any(k in instruction for k in _COOL_EDITS) else None
    yield from no_picture_talk(_not_garbled(_guarded(
        _stream_chat(messages, int(max(words, len(text.split())) * 2.5) + 200,
                     settings, cancel, temperature=temperature),
        minor_context)))


# ---------------------------------------------------------------------------
# Planning an animation: a description ("zoom into her face, then purple
# smoke reveals the after picture") becomes a storyboard of the steps
# animate.py can play. The step list (`guide`) comes from animate.PLAN_GUIDE.
# ---------------------------------------------------------------------------

PLAN_SYSTEM_PROMPT = (
    "You direct short looping animations made from one or two still pictures for an "
    "adult caption-art community. Turn the user's description into a storyboard using "
    "ONLY these steps:\n\n{guide}\n"
    "Pictures available: {pictures}.\n"
    "Rules: start with a hold step; keep the whole animation under 15 seconds; use the "
    "user's colors and timings when given; when they don't say, choose what fits the "
    "mood (a gentle zoom for something slow and dreamy, shakes and flashes for something "
    "sudden). Output only a JSON array of step objects — no explanation, no markdown."
)

PLAN_EXAMPLE_USER = ("hold on her for a second, slowly zoom into her face, then a purple "
                     "smoke bomb reveals the after picture")
PLAN_EXAMPLE_REPLY = (
    '[{"type": "hold", "picture": "first", "seconds": 1}, '
    '{"type": "zoom", "to": 1.6, "focus": "face", "seconds": 2.5}, '
    '{"type": "transition", "effect": "smoke", "to": "second", "color": "#b05cc9", '
    '"seconds": 1.8}, {"type": "hold", "picture": "second", "seconds": 1.5}]'
)


def parse_plan(text: str):
    """The JSON storyboard in a model's reply, tolerating code fences and
    chatter around it. Raises AIWriterError if there isn't one."""
    s = text.strip()
    for opener, closer in (("[", "]"), ("{", "}")):
        start, end = s.find(opener), s.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(s[start:end + 1])
            except ValueError:
                continue
    raise AIWriterError("The AI didn't reply with a plan it could follow. Try again, or "
                        "describe it a little differently.")


def plan_animation(description: str, guide: str, has_second: bool, settings: dict,
                   cancel: Optional[threading.Event] = None):
    """Ask the writing model for a storyboard; returns the parsed JSON
    (normalize it with animate.normalize_plan before playing it)."""
    check_request(description)
    pictures = ('"first" and "second" (the second is usually the "after")' if has_second
                else 'only "first" (transitions go back to the same picture)')
    messages = [
        {"role": "system", "content": PLAN_SYSTEM_PROMPT.format(guide=guide,
                                                                pictures=pictures)},
        {"role": "user", "content": PLAN_EXAMPLE_USER},
        {"role": "assistant", "content": PLAN_EXAMPLE_REPLY},
        {"role": "user", "content": description.strip()},
    ]
    text = "".join(_stream_chat(messages, 900, settings, cancel, timeout=240,
                                temperature=0.3))
    return parse_plan(text)


# ---------------------------------------------------------------------------
# Search ideas for Find Online, from the story: what the main character looks
# like (by the end — these are transformation stories), as short queries the
# adult image sites' search boxes handle well.
# ---------------------------------------------------------------------------

SEARCH_SYSTEM_PROMPT = (
    "You help find a photo or GIF on adult image websites to go with a caption story. "
    "Read the story and suggest {n} different short image searches (1 to 3 words each) "
    "for the main character as they look at the END of the story: hair color, body "
    "type, clothing or outfit, setting, pose or mood. Use plain descriptive words those "
    "sites use (e.g. \"blonde bimbo\", \"redhead lingerie\", \"curvy maid\"), never names. "
    "The person searched for is always an adult: never use words for minors or school "
    "ages. Order them best first. Output only a JSON array of strings."
)


def suggest_searches(story: str, settings: dict, n: int = 6,
                     cancel: Optional[threading.Event] = None) -> list:
    """Short image-search queries for the story's main character. Queries
    that refer to minors in any way are dropped (Find Online searches adult
    sites); returns [] if nothing usable came back."""
    story = story.strip()
    if not story:
        raise AIWriterError("Write (or paste) the story first — the search ideas come "
                            "from it.")
    if len(story) > 6000:
        story = story[:3000] + "\n…\n" + story[-3000:]   # the start and the ending
    messages = [{"role": "system", "content": SEARCH_SYSTEM_PROMPT.format(n=n)},
                {"role": "user", "content": story}]
    text = "".join(_stream_chat(messages, 300, settings, cancel, timeout=180,
                                temperature=0.5))
    try:
        raw = parse_plan(text)
    except AIWriterError:
        raise AIWriterError("The AI didn't reply with search ideas. Try again.") from None
    if isinstance(raw, dict):
        raw = next((v for v in raw.values() if isinstance(v, list)), [])
    out = []
    for q in raw if isinstance(raw, list) else []:
        q = " ".join(str(q).replace('"', "").split()[:4]).strip().lower()
        if q and q not in out and not content_rules.mentions_minor(q):
            out.append(q)
    return out[:n]


TAGS_SYSTEM_PROMPT = (
    "You tag TG caption posts for DeviantArt. A caption is a photo or GIF of a real "
    "person with a transformation story beside it — not anime, a comic or a drawing. "
    "From the list of tags other TG caption posts use, pick the {n} that best fit this "
    "story: what kind of change it is (male to female, body swap, X-Change pill, "
    "bimbofication...), how it happens (magic, pill, curse, wish, hypnosis, tech...), "
    "the themes, and the usual TG caption tags. Only pick tags from the list. Reply "
    "with only a JSON array of the tags, most important first."
)
# A DeviantArt tag: letters, digits and underscores.
_TAG_OK = re.compile(r"^[a-z0-9_]{2,50}$")
# Tags for drawn work (comics, anime, drawn sequences) — a caption is a photo.
_DRAWN_TAG = re.compile(r"anime|comic|manga|drawing|drawn|sequence|cartoon|hentai|^art$")


def caption_tag_ok(tag: str) -> bool:
    """A tag a photo/GIF TG caption can carry: a valid DeviantArt tag, not
    one for drawn work and not one pointing to minors."""
    return bool(_TAG_OK.match(tag) and not _DRAWN_TAG.search(tag)
                and not content_rules.mentions_minor(tag))


# DeviantArt takes up to 30 tags (da_client.clean_tags keeps 30).
DA_MAX_TAGS = 30


# Offline tag finding (no DeviantArt list, no AI): words and phrases in
# the story (or the picture's description) -> the tags TG captions use.
# A key matches the whole word (plus -s/-ed/-ing); "stem*" any word it starts.
# Always added first: what every TG caption post carries.
BASE_TAGS = ("tg", "tgcaption", "caption", "transformation", "tf", "gender_bender",
             "mtf", "genderswap")
KEYWORD_TAGS = {
    "bimbo": ("bimbo", "bimbofication", "bimbo_transformation"),
    "sissy": ("sissy", "sissification", "feminization"),
    "feminiz*": ("feminization", "forced_feminization"),
    "x-change": ("xchange", "x_change", "pill"),
    "xchange": ("xchange", "x_change", "pill"),
    "pill": ("pill", "magic_pill"),
    "maid": ("maid", "french_maid", "maid_outfit"),
    "goth": ("goth", "gothic", "goth_girl"),
    "hypno": ("hypnosis", "hypno", "mind_control"),
    "trance": ("hypnosis", "trance", "mind_control"),
    "mind control": ("mind_control",),
    "body swap": ("bodyswap", "body_swap"),
    "bodyswap": ("bodyswap", "body_swap"),
    "swap": ("bodyswap",),
    "curse": ("curse", "cursed"),
    "magic": ("magic", "magical_transformation"),
    "spell": ("magic", "spell"),
    "witch": ("witch", "magic"),
    "wish": ("wish", "genie"),
    "genie": ("genie", "wish"),
    "app": ("app", "tech"),
    "lingerie": ("lingerie",),
    "dress": ("dress", "feminine"),
    "heels": ("high_heels", "heels"),
    "makeup": ("makeup", "lipstick"),
    "lipstick": ("lipstick", "makeup"),
    "pink": ("pink",),
    "blonde": ("blonde",),
    "redhead": ("redhead",),
    "brunette": ("brunette",),
    "wife": ("wife", "married"),
    "girlfriend": ("girlfriend",),
    "boss": ("boss", "office"),
    "office": ("office", "secretary"),
    "secretary": ("secretary", "office"),
    "nurse": ("nurse",),
    "cheerleader": ("cheerleader",),
    "stripper": ("stripper",),
    "permanent": ("permanent", "permanent_transformation"),
    "forever": ("permanent",),
    "revenge": ("revenge",),
    "punish*": ("punishment",),
    "bet": ("bet", "lost_bet"),
    "dare": ("dare",),
    "halloween": ("halloween", "costume"),
    "costume": ("costume",),
    "breast*": ("breast_expansion",),
    "curvy": ("curvy",),
    "beach": ("beach", "bikini"),
    "bikini": ("bikini", "beach"),
    "yoga": ("yoga", "yoga_pants"),
    "gym": ("gym", "fitness"),
    "date": ("date", "romance"),
    "wedding": ("wedding", "bride"),
    "bride": ("bride", "wedding"),
    "pregnan*": ("pregnant",),
    "aged up": ("age_progression",),
}


def keyword_tags(text: str, n: int = DA_MAX_TAGS, vocab: Optional[list] = None) -> list:
    """Tags found in `text` (a story, title or picture description) from
    KEYWORD_TAGS, after BASE_TAGS — no AI or DeviantArt needed. With
    `vocab` (DeviantArt's most-used caption tags), tags it uses come first
    among the found ones."""
    low = (text or "").lower()
    found = []
    for key, tags in KEYWORD_TAGS.items():
        if key.endswith("*"):                       # a word stem
            pat = r"\b" + re.escape(key[:-1])
        else:                                      # the word (or -s, -ed, -ing)
            pat = r"\b" + re.escape(key) + r"(?:s|es|ed|ing|d)?\b"
        if re.search(pat, low):
            found += [t for t in tags if t not in found]
    if vocab:
        used = {t for t, *_ in ((v if isinstance(v, (tuple, list)) else (v,)) for v in vocab)}
        found.sort(key=lambda t: t not in used)
    out = []
    for t in list(BASE_TAGS) + found:
        if t not in out and caption_tag_ok(t):
            out.append(t)
    return out[:n]


def suggest_tags(story: str, common: list, settings: dict, n: int = DA_MAX_TAGS, title: str = "",
                 cancel: Optional[threading.Event] = None) -> list:
    """DeviantArt tags for a caption: the local AI picks the `n` that fit
    the story best out of `common` ([(tag, count)], what TG caption posts
    are tagged with, most used first). Topped up with the most used general
    tags if the AI picks too few; tags pointing to minors are never used."""
    story = story.strip()
    if not story:
        raise AIWriterError("Write (or paste) the story first — the tags come from it.")
    vocab = [t for t, _n in common if caption_tag_ok(t)]
    if not vocab:
        raise AIWriterError("No list of common DeviantArt tags to pick from yet.")
    if len(story) > 4000:
        story = story[:2000] + "\n…\n" + story[-2000:]
    messages = [{"role": "system", "content": TAGS_SYSTEM_PROMPT.format(n=n)},
                {"role": "user", "content": "Tags in use: " + ", ".join(vocab[:250])
                 + (f"\n\nTitle: {title}" if title else "") + f"\n\nStory:\n{story}"}]
    text = "".join(_stream_chat(messages, 400, settings, cancel, timeout=240,
                                temperature=0.3))
    try:
        raw = parse_plan(text)
    except AIWriterError:
        raw = re.findall(r"[A-Za-z0-9_]+", text)       # a plain list is fine too
    if isinstance(raw, dict):
        raw = next((v for v in raw.values() if isinstance(v, list)), [])
    known = set(vocab)
    out = []
    for t in raw if isinstance(raw, list) else []:
        t = re.sub(r"[^a-z0-9_]", "", str(t).lower().replace(" ", "_"))
        if t in known and t not in out:
            out.append(t)
    # Top up with the general tags every TG caption carries.
    for t in vocab:
        if len(out) >= n:
            break
        if t not in out:
            out.append(t)
    return out[:n]


def image_prompt(story: str, settings: dict, cancel: Optional[threading.Event] = None,
                 genre: Optional[dict] = None) -> str:
    """A Stable Diffusion prompt for a picture of the story's woman as she
    is at the end (image_gen.PROMPT_SYSTEM). Raises ContentBlocked when the
    reply mentions a minor or pairs one with sexual content."""
    import image_gen
    if not story.strip():
        raise AIWriterError("Write (or paste) the story first — the picture comes from it.")
    import genres
    hint, _tags, subject = genres.image_hint(genre)
    text = "".join(_stream_chat(image_gen.prompt_from_story_messages(story, hint, subject), 200,
                                settings,
                                cancel, timeout=240, temperature=0.4))
    prompt = image_gen.clean_prompt(text)
    if content_rules.mentions_minor(prompt) or content_rules.blocked_reason(prompt):
        raise ContentBlocked(content_rules.message(
            content_rules.blocked_reason(prompt) or "it mentions someone under 18"))
    return prompt


def one_block(chunks: Iterator[str]) -> Iterator[str]:
    """Stories are one block of text: paragraph breaks become spaces."""
    last = ""
    for chunk in chunks:
        chunk = chunk.replace("\r", "")
        out = ""
        for ch in chunk:
            if ch == "\n":
                ch = " "
            if ch == " " and (last == " " or (not out and not last)):
                continue
            out += ch
            last = ch
        if out:
            yield out


def stream_story(prompt: str, words: int, settings: dict,
                 cancel: Optional[threading.Event] = None,
                 timeout: float = 300.0, picture: str = "",
                 xchange: Optional[dict] = None,
                 genre: Optional[dict] = None) -> Iterator[str]:
    """Yield the story text as it streams from POST /chat/completions. A
    picture flagged as maybe showing a minor keeps the story non-sexual: a
    sexual request is refused and a reply that turns sexual is stopped."""
    minor = picture_may_show_minor(picture)
    check_request(prompt, picture, minor_context=minor)
    style = settings.get("style") or DEFAULT_STYLE
    messages = build_messages(prompt, words, picture, style, xchange, genre)
    yield from one_block(no_picture_talk(_not_garbled(_guarded(
        _stream_chat(messages, int(words * 2.5) + 200, settings, cancel, timeout=timeout),
        minor_context=minor))))


def _stream_chat(messages: list, max_tokens: int, settings: dict,
                 cancel: Optional[threading.Event] = None, timeout: float = 300.0,
                 temperature: Optional[float] = None) -> Iterator[str]:
    """Stream the assistant's reply text from POST /chat/completions,
    with reasoning (<think>) blocks and leading whitespace removed."""
    if not settings.get("model"):
        raise AIWriterError("No model selected — pick one under ⚙ Settings → AI Writer.")
    body = {
        "model": settings["model"],
        "messages": messages,
        "temperature": (temperature if temperature is not None
                        else float(settings.get("temperature", 0.9))),
        "max_tokens": max_tokens,
        "stream": True,
    }
    try:
        resp = requests.post(_url(settings["base_url"], "/chat/completions"),
                             headers=_headers(settings.get("api_key", "")),
                             json=body, stream=True, timeout=(10, timeout))
    except requests.ConnectionError:
        raise AIWriterError(_unreachable_msg(settings["base_url"])) from None
    except requests.RequestException as e:
        raise AIWriterError(f"Request failed: {e}") from None

    with resp:
        if resp.status_code != 200:
            detail = resp.text[:300].strip()
            raise AIWriterError(f"The model server returned {resp.status_code}: {detail}")
        think = _ThinkFilter()
        leading = True
        for raw in resp.iter_lines(decode_unicode=False):
            if cancel is not None and cancel.is_set():
                return
            if not raw:
                continue
            line = raw.decode("utf-8", errors="replace")
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            try:
                event = json.loads(payload)
            except ValueError:
                continue
            if "error" in event:
                err = event["error"]
                raise AIWriterError(str(err.get("message", err) if isinstance(err, dict) else err))
            for choice in event.get("choices", []):
                text = (choice.get("delta") or {}).get("content") or ""
                text = think.feed(text)
                if leading:
                    text = text.lstrip()
                    leading = not text
                if text:
                    yield text
        tail = think.flush()
        if leading:
            tail = tail.lstrip()
        if tail:
            yield tail


# ---------------------------------------------------------------------------
# One-click local setup (Ollama)
#
# For users with no local LLM yet: download the official Ollama installer,
# verify its Authenticode signature, install it per-user, start its server,
# and pull a model — all after the user agrees in the setup dialog in
# caption_creator.py.
# ---------------------------------------------------------------------------

OLLAMA_URL = "http://localhost:11434"
# The installer comes from Ollama's official GitHub release, whose API
# publishes a SHA-256 for every asset — the download must match it exactly.
OLLAMA_RELEASE_API = "https://api.github.com/repos/ollama/ollama/releases/latest"
OLLAMA_INSTALLER_ASSET = "OllamaSetup.exe"
OLLAMA_INSTALL_GB = 5.0  # installer download plus the installed runtime, roughly

# Models offered by the setup dialog — uncensored / lightly aligned models
# that will write explicit fiction. (tag, label, download GB, RAM GB needed)
SETUP_MODELS = [
    ("hermes3:3b", "Hermes 3 3B — light & fast, plainer prose", 2.0, 6),
    ("hermes3:8b", "Hermes 3 8B — best writing for most PCs", 4.7, 10),
    ("dolphin-mistral", "Dolphin Mistral 7B — uncensored, alternative voice", 4.1, 10),
    ("huihui_ai/mistral-small-abliterated:24b",
     "Mistral Small 24B abliterated — richest prose, needs a strong PC", 14.0, 24),
]

ProgressFn = Callable[[str, Optional[float]], None]  # (status text, fraction 0-1 or None)


class SetupCancelled(Exception):
    pass


def total_ram_gb() -> float:
    if sys.platform == "win32":
        import ctypes

        class _MemStatus(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        stat = _MemStatus()
        stat.dwLength = ctypes.sizeof(_MemStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return stat.ullTotalPhys / 1e9
    return 0.0


def recommended_model(ram_gb: float, models: Optional[list] = None) -> str:
    """Largest offered model this much RAM runs comfortably."""
    models = models or SETUP_MODELS
    fitting = [tag for tag, _label, _gb, need in models if ram_gb >= need]
    return fitting[-1] if fitting else models[0][0]


def find_ollama_exe() -> Optional[str]:
    """Path to ollama.exe if installed (default per-user location or PATH)."""
    candidates = [os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama",
                               "ollama.exe")]
    on_path = shutil.which("ollama")
    if on_path:
        candidates.insert(0, on_path)
    return next((c for c in candidates if c and os.path.isfile(c)), None)


def ollama_running(base: str = OLLAMA_URL, timeout: float = 2.0) -> bool:
    try:
        return requests.get(base + "/api/version", timeout=timeout).status_code == 200
    except requests.RequestException:
        return False


def ollama_models(base: str = OLLAMA_URL) -> list:
    try:
        resp = requests.get(base + "/api/tags", timeout=5)
        resp.raise_for_status()
        return [m["name"] for m in resp.json().get("models", [])]
    except (requests.RequestException, ValueError, KeyError):
        return []


def free_gb(path: str) -> float:
    try:
        return shutil.disk_usage(path).free / 1e9
    except OSError:
        return float("inf")


def download_file(url: str, dest: str, progress: ProgressFn,
                  cancel: Optional[threading.Event] = None,
                  label: str = "Downloading") -> None:
    with requests.get(url, stream=True, timeout=(15, 120)) as resp:
        resp.raise_for_status()
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        with open(dest, "wb") as f:
            for chunk in resp.iter_content(chunk_size=1 << 16):
                if cancel is not None and cancel.is_set():
                    raise SetupCancelled
                f.write(chunk)
                done += len(chunk)
                text = f"{label}… {done / 1e6:.0f} MB"
                if total:
                    text += f" of {total / 1e6:.0f} MB"
                progress(text, done / total if total else None)


def latest_ollama_installer() -> tuple:
    """(download url, sha256 hex, version tag) of the newest official
    Windows installer."""
    try:
        resp = requests.get(OLLAMA_RELEASE_API, timeout=20,
                            headers={"Accept": "application/vnd.github+json"})
        resp.raise_for_status()
        release = resp.json()
    except (requests.RequestException, ValueError) as e:
        raise AIWriterError(f"Couldn't look up the latest Ollama release: {e}") from None
    for asset in release.get("assets", []):
        if asset.get("name") == OLLAMA_INSTALLER_ASSET:
            digest = asset.get("digest") or ""
            if not digest.startswith("sha256:"):
                raise AIWriterError("Ollama's release doesn't publish a checksum for its "
                                    "installer, so it can't be verified. Install Ollama "
                                    "yourself from https://ollama.com instead.")
            return asset["browser_download_url"], digest[7:].lower(), release.get("tag_name", "")
    raise AIWriterError("Couldn't find the Windows installer in Ollama's latest release.")


def verify_sha256(path: str, expected: str) -> None:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    if h.hexdigest().lower() != expected.lower():
        raise AIWriterError("The downloaded Ollama installer doesn't match the checksum "
                            "Ollama published, so it was not run (the download may be "
                            "corrupt or tampered with). Try again, or install Ollama "
                            "yourself from https://ollama.com.")


def signature_status(path: str) -> tuple:
    """(Authenticode status, signer subject) via PowerShell."""
    # The path goes in through an environment variable: -Command doesn't
    # populate $args, and splicing it into the script text would need
    # quoting that a crafted file name could break out of.
    ps = ("$s = Get-AuthenticodeSignature -LiteralPath $env:CC_SIGNED_FILE; "
          "\"$($s.Status)|$($s.SignerCertificate.Subject)\"")
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                         capture_output=True, text=True, timeout=60,
                         env=dict(os.environ, CC_SIGNED_FILE=path),
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    status, _, subject = out.stdout.strip().partition("|")
    return status, subject


def verify_signature(path: str, expected_signer: Optional[str] = None,
                     allow_unsigned: bool = False) -> str:
    """Refuse a file whose Windows code signature is invalid or tampered
    with — or, if expected_signer is given, signed by someone else.
    Returns the signer subject ("" if unsigned and allowed)."""
    if sys.platform != "win32":
        raise AIWriterError("Automatic install is only supported on Windows.")
    status, subject = signature_status(path)
    if status == "NotSigned" and allow_unsigned:
        return ""
    if status != "Valid" or (expected_signer and expected_signer.lower() not in subject.lower()):
        raise AIWriterError(
            "The downloaded Ollama installer failed its signature check "
            f"(status: {status or 'unknown'}, signer: {subject or 'none'}), so it was not run. "
            "You can install Ollama yourself from https://ollama.com instead.")
    return subject


def run_installer(path: str) -> None:
    """Run the Ollama installer silently (it installs per-user, no admin)."""
    proc = subprocess.run([path, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-"])
    if proc.returncode != 0:
        raise AIWriterError(f"The Ollama installer exited with code {proc.returncode}.")


def start_ollama(exe: str, base: str = OLLAMA_URL, wait: float = 60.0) -> None:
    """Start `ollama serve` in the background (if not already up) and wait
    for it to answer."""
    if ollama_running(base):
        return
    subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                     | getattr(subprocess, "DETACHED_PROCESS", 0))
    deadline = time.time() + wait
    while time.time() < deadline:
        if ollama_running(base):
            return
        time.sleep(1)
    raise AIWriterError("Ollama is installed but its server did not start. "
                        "Launch Ollama from the Start menu, then press Refresh.")


def pull_model(name: str, progress: ProgressFn, cancel: Optional[threading.Event] = None,
               base: str = OLLAMA_URL) -> None:
    """Download a model through Ollama's /api/pull, reporting progress.
    Cancelling stops this download; Ollama resumes it on the next pull."""
    try:
        resp = requests.post(base + "/api/pull", json={"model": name, "stream": True},
                             stream=True, timeout=(15, 600))
    except requests.RequestException as e:
        raise AIWriterError(f"Couldn't ask Ollama to download {name}: {e}") from None
    with resp:
        if resp.status_code != 200:
            raise AIWriterError(f"Ollama couldn't download {name}: {resp.text[:300]}")
        for raw in resp.iter_lines():
            if cancel is not None and cancel.is_set():
                raise SetupCancelled
            if not raw:
                continue
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            if "error" in event:
                raise AIWriterError(f"Ollama couldn't download {name}: {event['error']}")
            total, done = event.get("total"), event.get("completed")
            status = event.get("status", "")
            if total and done is not None:
                progress(f"Downloading {name}… {done / 1e9:.1f} of {total / 1e9:.1f} GB",
                         done / total)
            elif status:
                progress(f"{name}: {status}", None)
            if status == "success":
                return
    raise AIWriterError(f"The download of {name} ended before it finished. Try again.")


def setup_ollama(model: str, progress: ProgressFn,
                 cancel: Optional[threading.Event] = None, role: str = "model") -> dict:
    """Install Ollama if needed, start it, pull `model`, then save and
    return AI writer settings using it as `role` ("model" for writing,
    "vision_model" for describing pictures)."""
    if not ollama_running():
        exe = find_ollama_exe()
        if exe is None:
            import tempfile
            tmp_dir = tempfile.mkdtemp(prefix="cc_ollama_")
            installer = os.path.join(tmp_dir, "OllamaSetup.exe")
            try:
                url, sha256, version = latest_ollama_installer()
                download_file(url, installer, progress, cancel,
                              label=f"Downloading Ollama {version}")
                progress("Verifying the installer…", None)
                verify_sha256(installer, sha256)
                # The checksum is the authority on authenticity; the
                # signature check additionally rejects a broken/tampered
                # signature. Ollama's signing name isn't documented, so
                # any valid publisher (or none) is accepted here.
                verify_signature(installer, allow_unsigned=True)
                progress("Installing Ollama (this takes a minute)…", None)
                run_installer(installer)
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            exe = find_ollama_exe()
            if exe is None:
                raise AIWriterError("Ollama's installer finished, but ollama.exe was not found.")
        if not ollama_running():
            progress("Starting Ollama…", None)
            start_ollama(exe)
    installed = ollama_models()
    if model not in installed and f"{model}:latest" not in installed:
        pull_model(model, progress, cancel)
    settings = dict(load_settings(), base_url=PRESETS["Ollama"], api_key="")
    settings[role] = model
    save_settings(settings)
    progress("Ready.", 1.0)
    return settings
