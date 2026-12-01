"""Shared by the genre modules: turning a genre's rules plus the options
picked in Write with AI into the guide the AI gets."""

import random
from typing import Optional

RANDOM = "Random"


def option_guide(intro: str, options: dict, opts: dict,
                 rng: Optional[random.Random] = None) -> str:
    """intro + one sentence per chosen option. options: {key: (label,
    table, sentence)}, where sentence has {name} and {text}; opts[key] is a
    table key, RANDOM (picked here) or "" / missing (left to the writer)."""
    rng = rng or random.Random()
    parts = [intro]
    for key, (_label, table, sentence) in options.items():
        value = opts.get(key, "")
        if value == RANDOM:
            value = rng.choice(list(table))
        if value in table:
            parts.append(sentence.format(name=value, text=table[value]))
    return " ".join(parts)


def ui_options(options: dict) -> dict:
    """{key: (label, table)} — what Write with AI shows for a genre."""
    return {k: (label, table) for k, (label, table, _s) in options.items()}
