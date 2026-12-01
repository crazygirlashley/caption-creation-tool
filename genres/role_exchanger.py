"""Role Exchanger: a supernatural entity that trades characteristics between
the people within its range."""

from ._common import option_guide, ui_options

NAME = "Role Exchanger"

SETTINGS = {
    "House": "a house", "Workplace": "a workplace", "University campus": "a university campus",
    "Shopping mall": "a shopping mall", "Farm": "a farm", "Town": "a whole town",
    "City": "an entire city",
}
EXCHANGES = {
    "One trait": "two people exchange one specific characteristic (hair, height, voice, "
                 "muscle...)",
    "Several traits": "two people exchange several characteristics at once",
    "Whole appearance": "people exchange their entire physical appearance",
    "Biological sex": "people exchange their biological sex characteristics",
    "Shuffle among many": "the entity redistributes characteristics among several people",
    "Impossible mix": "the entity creates combinations of traits that never occur naturally",
}
PACE = {
    "Instant": "the exchange happens immediately",
    "Gradual": "the exchange happens progressively, trait by trait",
}
MIND = {
    "Body only": "only physical characteristics move; everyone keeps their own mind",
    "Body and mind": "some mental or behavioral traits move too — say exactly which",
}

INTRO = (
    "This is a Role Exchanger caption. The Role Exchanger is a supernatural entity — not a "
    "machine, an app, a pill or an ordinary body-swap device — that takes characteristics "
    "from one person and gives them to another within its range of influence. It can "
    "exchange a single characteristic or many at once, whole appearances, biological sex, "
    "or redistribute traits among several people, and it can create combinations that "
    "would be impossible in nature (for example a man getting a nursing mother's breasts, "
    "lactation and all). Exchangeable: sex, face, hair, height, weight, body shape and "
    "proportions, muscle and strength, breast size and shape, voice, skin, reproductive "
    "anatomy, even pregnancy-related changes — and, only when the story calls for it, "
    "personality, confidence, intelligence, interests, habits, mannerisms, memories and "
    "skills. Changes are genuine, not cosmetic. Physical exchanges do NOT swap "
    "personalities or minds unless the story says so. The story should establish where the "
    "entity is, how far its range reaches, who's inside it, whether it picks people or acts "
    "at random, whether people can enter or leave the range, and whether exchanges are "
    "instant or gradual. Every participant is an adult. Describe what moves from whom to "
    "whom, after the change call each person by the pronouns that fit their new body, and "
    "end on a punchy last line.")

OPTIONS = {
    "setting": ("Range", SETTINGS, "Its range covers {text}."),
    "exchange": ("Exchange", EXCHANGES, "This exchange — {name}: {text}."),
    "pace": ("Pace", PACE, "Pace: {text}."),
    "mind": ("Minds", MIND, "{text}."),
}
UI_OPTIONS = ui_options(OPTIONS)


def guide(opts: dict, rng=None) -> str:
    return option_guide(INTRO, OPTIONS, opts, rng)


IMAGE_HINT = ("Show her right after the exchange, surprised by her new body, in the place the "
              "entity's range covers, with a faint, eerie shimmer in the air hinting at the "
              "unseen entity.")
IMAGE_TAGS = "surprised expression, faint eerie shimmer in the air"


def image_hint(opts: dict) -> tuple:
    where = opts.get("setting") if opts.get("setting") in SETTINGS else ""
    hint = IMAGE_HINT + (f" The setting: {SETTINGS[where]}." if where else "")
    tags = IMAGE_TAGS + (f", {SETTINGS[where]}" if where else "")
    return hint, tags, "woman"
