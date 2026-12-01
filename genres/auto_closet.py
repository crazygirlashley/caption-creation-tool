"""Auto Closet: a smart wardrobe that scans, transforms and dresses whoever
is inside. Technology, not magic."""

from ._common import option_guide, ui_options

NAME = "Auto Closet"

SCENARIOS = {
    "Accidental activation": "someone unknowingly steps into an Auto Closet and triggers a "
                             "transformation",
    "Unauthorized user": "the closet identifies him as the wrong user and applies corrective "
                         "measures to make him match the registered profile",
    "Prank": "a sibling, friend, roommate or partner deliberately runs him through the closet",
    "Revenge": "someone uses the closet to get even with him",
    "Wish fulfillment": "he buys or uses an Auto Closet on purpose to become his ideal self",
    "Identity replacement": "the closet makes him into a copy of another specific woman's "
                            "appearance",
    "Wardrobe malfunction": "a clothing selection or profile error triggers an unexpected "
                            "transformation",
    "Customization": "he deliberately dials in a completely different gender, look and "
                     "wardrobe",
    "Series progression": "he's already been changed and is gradually getting used to his "
                          "new identity and lifestyle",
}
LOOKS = {
    "Girly girl": "pastels, pink, skirts, bows, cute and feminine",
    "Emo / Goth": "black, fishnets, chokers, dark makeup, band tees or lace",
    "E-girl": "pleated skirt, striped sleeves, chains, colored hair streaks, blush makeup",
    "Preppy": "polos, cardigans, pleated skirts, headbands, clean and polished",
    "Farm girl / Country girl": "denim cut-offs, flannel, boots, sundresses",
    "Athletic": "sports bra, leggings, running shorts, ponytail",
    "Bimbo": "tight, tiny and pink, heels, big hair, heavy makeup",
    "Office professional": "pencil skirt, blouse, blazer, heels",
    "Glam / Elegant": "cocktail dress, heels, jewelry, perfect hair and makeup",
    "Alt / Punk": "ripped tights, leather, piercings, bold hair",
    "Lingerie": "matching lingerie and stockings — the closet decides that's the outfit",
}
RESTORE = {
    "Temporary": "the transformation is temporary — the restore function works, but only "
                 "after a set time or condition",
    "Password-locked": "restoring needs the owner's authorization or password, which he "
                       "doesn't have",
    "Owner disabled it": "the owner has restricted or disabled restoration",
    "Permanent": "the closet reports RESTORE FUNCTION UNAVAILABLE — the change is permanent",
    "Saved profile": "restoring returns him to a previously saved profile — not necessarily "
                     "his own original body",
}

INTRO = (
    "This is an Auto Closet caption. In its world an Auto Closet is a smart, automated "
    "wardrobe: a dressing system, a physical transformation machine, an identity "
    "recognition and user-management system, and a clothing selection and fitting system in "
    "one. It's technology, not magic. It can change a person's whole body — sex, face, hair "
    "(length, style, color), body shape and proportions, height, skin — and then "
    "automatically picks and fits clothes to match the new identity. It recognizes "
    "registered users, spots unauthorized ones, keeps user-specific profiles and presets, "
    "can start manually or automatically, can change someone instantly or progressively, "
    "and dresses them when it's done. It talks in short all-caps status messages, for "
    "example USER IDENTIFIED, USER MISMATCH DETECTED, PROFILE SELECTED, TRANSFORMATION "
    "INITIALIZING, APPLYING CORRECTIVE MEASURES, TRANSFORMATION COMPLETE, OUTFIT SELECTION "
    "COMPLETE, RESTORE FUNCTION UNAVAILABLE — use a few of these (or similar ones) in the "
    "story, written in capitals. It may have a restore function, which can need "
    "authorization or a password, can be restricted or disabled by the owner, and can "
    "return someone to their original body or to a saved profile. Clothing matters as much "
    "as the body: describe the outfit the closet chooses in detail, suited to her new look, "
    "personality, job, the occasion and the profile. Everyone in the story is an adult. The "
    "story usually goes: who he is and how he ends up in the closet, the closet's messages "
    "as it scans him, the change of his body step by step, the outfit it dresses him in, "
    "then her reaction to her new body and clothes, building to what happens next. After "
    "the change, call her she/her. End on a punchy last line.")

OPTIONS = {
    "scenario": ("Setup", SCENARIOS, "This story's setup — {name}: {text}."),
    "look": ("Style", LOOKS, "The outfit and style the closet picks — {name}: {text}."),
    "restore": ("Restore", RESTORE, "The restore function in this story — {name}: {text}."),
}
UI_OPTIONS = ui_options(OPTIONS)


def guide(opts: dict, rng=None) -> str:
    return option_guide(INTRO, OPTIONS, opts, rng)


# The picture (File → AI Picture / GIF): for the AI writer's prompt, and
# short tags added to the image prompt.
IMAGE_HINT = ("Show her just after the Auto Closet has finished: standing in or stepping out "
              "of a sleek, futuristic walk-in wardrobe with glowing panels and a status "
              "display, wearing the outfit it picked for her, described in detail.")
IMAGE_TAGS = "futuristic walk-in closet, glowing control panel, high-tech wardrobe"


def image_hint(opts: dict) -> tuple:
    """(hint for the AI writer, tags for the image prompt, subject)."""
    look = opts.get("look") if opts.get("look") in LOOKS else ""
    hint = IMAGE_HINT + (f" Her outfit style: {look} — {LOOKS[look]}." if look else "")
    tags = IMAGE_TAGS + (f", {LOOKS[look]}" if look else "")
    return hint, tags, "woman"
