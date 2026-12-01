"""TG Glue: anything glued onto a body with it becomes a real, working part of
that body once the glue cures."""

from ._common import option_guide, ui_options

NAME = "TG Glue"

SETUPS = {
    "Accident": "he uses TG Glue by mistake instead of an ordinary adhesive",
    "Prank on himself": "he glues on breast forms as a joke, then finds they're becoming real",
    "On purpose": "he deliberately uses TG Glue to feminize himself",
    "Secret application": "someone secretly puts TG Glue on his clothes or accessories",
    "Accessories turning permanent": "he finds his wig, makeup or feminine accessories are "
                                     "becoming permanent",
    "Race against the cure": "he tries to get an attachment off before the glue finishes "
                             "curing",
    "Already cured": "he discovers the glue has already completely cured",
    "One piece at a time": "repeated applications gradually turn him into an entirely "
                           "different person",
}
ATTACHMENTS = {
    "Breast forms": "breast forms, which become real breasts",
    "Wig / extensions": "a wig or hair extensions, which become real growing hair",
    "Lashes and nails": "false lashes and nails, which become natural ones",
    "Hip and butt pads": "hip and butt padding, which becomes real curves",
    "Full kit": "a whole feminizing kit — breast forms, padding, wig, lashes, nails and "
                "more — adding up to a complete transformation",
}
CURE = {
    "Instant": "it cures instantly",
    "A few minutes": "it cures in a few minutes",
    "Several hours": "it cures over several hours",
    "24 hours (standard)": "it takes the standard 24 hours to cure",
    "Several days": "it takes several days to cure",
    "Special formula": "a special formulation with unusual curing properties the story "
                       "explains",
}

INTRO = (
    "This is a TG Glue caption. TG Glue is a special transformation adhesive: anything glued "
    "onto a person's body with it becomes a genuine, integrated part of that body once the "
    "glue has fully dried and cured. It doesn't just attach things — it physically "
    "incorporates them, turning artificial or external additions into real, working "
    "anatomy, and the original item stops existing as a separate object. Breast forms "
    "become real breasts, padding becomes real curves, a wig or extensions become real "
    "growing hair, false lashes and nails become natural ones, and other cosmetic or "
    "feminine attachments become the matching real features; several attachments together "
    "add up to a fuller transformation. The change happens progressively while the glue "
    "cures: the adhesive hardens, the attachments integrate step by step, and before it's "
    "fully cured an attachment may still come off — once cured, it's normally permanent "
    "unless the story sets up a specific way to reverse it. The standard curing time is 24 "
    "hours, but a story can change it, and curing time is central: it drives the tension. "
    "It is NOT magic glue, a virus or an ordinary adhesive, and it doesn't change someone "
    "because they touch it — only what has been attached with it becomes part of the body. "
    "Everyone in the story is an adult. Describe each attachment turning real, call her "
    "she/her once the change has taken, and end on a punchy last line.")

OPTIONS = {
    "setup": ("Setup", SETUPS, "This story's setup — {name}: {text}."),
    "attachment": ("Glued on", ATTACHMENTS, "What gets glued on: {text}."),
    "cure": ("Cure time", CURE, "Curing time in this story: {text}."),
}
UI_OPTIONS = ui_options(OPTIONS)


def guide(opts: dict, rng=None) -> str:
    return option_guide(INTRO, OPTIONS, opts, rng)


IMAGE_HINT = ("Show her as the TG Glue is curing or just cured: the glued-on additions now "
              "real parts of her body (faint glossy traces of glue at the edges are fine), "
              "maybe a small tube of glue or empty packaging nearby, often in a bathroom or "
              "bedroom mirror.")
IMAGE_TAGS = "faint glossy sheen on skin, tube of glue on the counter, bathroom mirror"


def image_hint(opts: dict) -> tuple:
    what = opts.get("attachment") if opts.get("attachment") in ATTACHMENTS else ""
    hint = IMAGE_HINT + (f" What was glued on: {ATTACHMENTS[what]}." if what else "")
    return hint, IMAGE_TAGS, "woman"
