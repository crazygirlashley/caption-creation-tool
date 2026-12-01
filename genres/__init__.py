"""Built-in TG story genres (besides X-Change, which lives in ai_writer).

Each genre is a module with NAME, guide(opts, rng=None) -> str (its world's
rules plus the chosen options, sent to the AI whenever the genre is picked)
and UI_OPTIONS ({key: (label, {choice: description})}, shown in Write with
AI). To add a genre, write a module like these and list it in _MODULES.

How they differ (keep them distinct):
  TG Virus       — an infectious biological agent
  TG Glue        — attached objects become real body parts once the glue cures
  Role Exchanger — a supernatural entity trades traits between people in range
  Auto Closet    — automated wardrobe and transformation technology
  X-Change       — the pill, with its own wiki rules (ai_writer)
"""

from typing import Optional

from . import auto_closet, role_exchanger, tg_glue, tg_virus
from ._common import RANDOM

_MODULES = (auto_closet, tg_glue, role_exchanger, tg_virus)

# name -> (guide function, {option: (label, table)})
GENRES = {m.NAME: (m.guide, m.UI_OPTIONS) for m in _MODULES}


# X-Change's picture (its story rules live in ai_writer).
_XCHANGE_HINT = ("Show the person just after taking an X-Change pill: an open pill box or blister "
                 "pack with a pink (or the pill's color) capsule nearby, freshly changed and "
                 "surprised, often still in clothes that no longer fit.")


def image_hint(genre: Optional[dict]) -> tuple:
    """(hint for the AI writer's picture prompt, tags for the image prompt,
    subject "woman" / "man") for {"name": ..., options...}; X-Change takes
    {"name": "X-Change", "color": ...}. ("", "", "woman") for none."""
    if not genre:
        return "", "", "woman"
    if genre.get("name") == "X-Change":
        blue = genre.get("color") == "Blue"
        color = (genre.get("color") or "Pink").lower()
        tags = f"{color} pill box, oversized clothes"
        return (_XCHANGE_HINT.replace("pink (or the pill's color)", color),
                tags, "man" if blue else "woman")
    for m in _MODULES:
        if m.NAME == genre.get("name"):
            return m.image_hint(genre)
    return "", "", "woman"


def genre_guide(genre: Optional[dict]) -> str:
    """The guide for {"name": ..., option: value...}, or "" for none."""
    if not genre or genre.get("name") not in GENRES:
        return ""
    return GENRES[genre["name"]][0](genre)


__all__ = ["GENRES", "RANDOM", "genre_guide", "auto_closet", "tg_glue", "role_exchanger",
           "tg_virus"]
