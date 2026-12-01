"""TG Virus: an infectious biological agent that changes the infected
person's sex. The infection is the mechanism — not magic, not a pill, not a
body swap. (Fictional storytelling rules, not medical claims.)"""

from ._common import option_guide, ui_options

NAME = "TG Virus"

DIRECTION = {
    "Male to female": "it turns men into women",
    "Female to male": "it turns women into men",
    "Both ways": "it flips whatever sex you are",
}
STRAINS = {
    "Standard": "the standard TG strain — a straightforward change of sex",
    "Randomized": "a randomized strain — the resulting gender or appearance is unpredictable",
    "Delayed": "a delayed strain — it lies dormant before it activates",
    "Rapid": "a rapid strain — the change takes minutes or hours",
    "Highly contagious": "a highly contagious strain — it spreads fast through a population",
    "Selective": "a selective strain — it only affects certain people or certain "
                 "characteristics (the story says which)",
    "Permanent": "a permanent strain — the change can't be undone",
    "Reversible": "a reversible strain — a cure or special treatment can turn it back",
}
ORIGINS = {
    "Natural": "it occurs naturally", "Engineered": "it was engineered",
    "Lab leak": "it was made in a laboratory and released by accident",
    "Deliberate": "someone developed it on purpose",
    "Supernatural": "its origin is supernatural, but it spreads like any infection",
}
SPREAD = {
    "Airborne": "it's airborne", "Touch": "it spreads by direct physical contact",
    "Skin to skin": "it spreads skin to skin",
    "Saliva / fluids": "it spreads through saliva and other bodily fluids",
    "Bites / scratches": "it spreads through bites or scratches",
    "Objects / surfaces": "it spreads on contaminated objects and surfaces",
    "Food / drink": "it spreads through contaminated food or drink",
    "Medical exposure": "it's caught through medical exposure",
    "Deliberate infection": "he's deliberately infected",
}
INCUBATION = {
    "Seconds": "symptoms and change start within seconds",
    "Hours": "it incubates for hours", "Days": "it incubates for days",
    "Weeks": "it incubates for weeks or longer",
    "No warning": "this strain gives no warning signs at all",
}
PACE = {
    "Almost instant": "the change is almost instantaneous",
    "Rapid": "the change is rapid",
    "Gradual": "the change is gradual",
    "Over several days": "the change progresses over several days",
    "In stages": "the change completes in distinct stages",
    "Symptom-triggered": "each stage is triggered by a specific symptom",
}
SCALE = {
    "One person": "one person unknowingly catches it",
    "Small group": "a family, group of friends, workplace or university is infected",
    "Community": "a town or neighborhood is changing",
    "Pandemic": "it's a national or global pandemic changing society and everyday life",
    "Contained outbreak": "a lab, hospital, military base or research center is trying to "
                          "contain an outbreak",
    "Deliberate release": "someone released it on purpose — revenge, an experiment or part "
                          "of a bigger plan",
}
CURE = {
    "No known cure": "there is no known cure",
    "Experimental treatment": "there's only an experimental treatment",
    "Temporary suppression": "treatment can only suppress it for a while",
    "Complete reversal": "a cure can completely reverse it",
    "Partial reversal": "treatment only partly reverses it",
    "Natural immunity": "some people are naturally immune",
    "Immune afterwards": "once you've changed you're immune",
    "Reinfection": "you can be reinfected by a different strain",
}
AFTERMATH = {
    "Others infected too": "discovering friends or family have been infected too",
    "Hiding it": "trying to hide the infection",
    "Adjusting": "adjusting to the new body",
    "Relationships": "changed relationships",
    "Back to work or school": "going back to work or school",
    "New ID": "new legal identity and paperwork",
    "Expectations": "the social expectations that come with the new appearance",
    "Fear of spreading it": "fear of passing it on",
    "Hunting a cure": "searching for a cure",
    "Acceptance": "learning to accept a permanent change",
}
FORMATS = {
    "Caption": "a regular TG caption",
    "First person": "a first-person account",
    "News report": "a news report or fictional medical report",
    "Diary": "diary entries",
    "Comedy": "character-driven comedy",
    "Revenge": "a revenge story",
    "Suspense": "a dramatic, suspenseful story",
}

INTRO = (
    "This is a TG Virus caption. The TG Virus is a fictional infectious agent — a disease, "
    "pathogen or engineered bug — that changes the infected person's sex. The defining "
    "rule: the change happens BECAUSE of infection. Keep the infection central: it is not "
    "magic, a curse, a pill, glue, a machine or a body swap (even a supernatural strain "
    "spreads like a disease). The story sets up one way it spreads and sticks to it, how "
    "contagious it is, and whether it hits one person or many. It may incubate for seconds, "
    "days, weeks or longer, with early symptoms such as tiredness, headaches, fever, "
    "dizziness, odd sensations, hormonal shifts, appetite or voice changes and subtle "
    "physical changes — use them for suspense before the character realizes they're "
    "infected (some strains give no warning at all). The changes are real and biological. "
    "Male to female: a softer, feminized face, hair growth and texture, a higher voice, fat "
    "moving to hips, thighs and butt, breasts growing, less muscle, height and proportions "
    "shifting, and the reproductive anatomy changing. Female to male: a masculinized face, a "
    "deeper voice, more muscle, broader proportions and the rest. Describe the change "
    "happening — don't skip from infection to the finished body. A useful order (a guide, "
    "not a checklist): exposure, infection and incubation, first symptoms, first visible "
    "changes, the progressive change, completion, discovery and reaction, consequences. "
    "Explore what happens afterward, and give each character their own reaction — not "
    "everyone is happy, scared or accepting. Keep the rules of the cure or immunity "
    "consistent, and don't invent a cure unless the story sets one up. Fit the amount of "
    "science to the length. Everyone in the story is an adult. Use the new pronouns once "
    "the change is done, and end on a punchy last line.")

OPTIONS = {
    "direction": ("Change", DIRECTION, "This strain: {text}."),
    "strain": ("Strain", STRAINS, "Strain: {text}."),
    "origin": ("Origin", ORIGINS, "Origin: {text}."),
    "spread": ("Spread", SPREAD, "Transmission: {text}."),
    "incubation": ("Incubation", INCUBATION, "Incubation: {text}."),
    "pace": ("Pace", PACE, "Transformation: {text}."),
    "scale": ("Scale", SCALE, "Scale: {text}."),
    "cure": ("Cure", CURE, "Cure and immunity: {text}."),
    "aftermath": ("Aftermath", AFTERMATH, "After the change, the story explores {text}."),
    "format": ("Format", FORMATS, "Write it as {text}."),
}
UI_OPTIONS = ui_options(OPTIONS)


def guide(opts: dict, rng=None) -> str:
    return option_guide(INTRO, OPTIONS, opts, rng)


IMAGE_HINT = ("Show the newly changed person in a setting that fits the infection: a hospital "
              "or quarantine room (hospital gown, wristband, IV stand), a lab, or at home sick "
              "(tissues, thermometer, rumpled bed), looking at the new body in disbelief.")
IMAGE_TAGS = "flushed cheeks, looking down at her new body in disbelief"
_SCALE_TAGS = {
    "Contained outbreak": "quarantine room, hospital gown, biohazard signs",
    "Pandemic": "face masks, empty city street",
    "One person": "messy bed, tissues, thermometer on the nightstand",
}


def image_hint(opts: dict) -> tuple:
    man = opts.get("direction") == "Female to male"
    hint = IMAGE_HINT + (" He is now a man; describe him." if man else "")
    tags = IMAGE_TAGS.replace("her new body", "his new body") if man else IMAGE_TAGS
    scale = _SCALE_TAGS.get(opts.get("scale", ""))
    return hint, tags + (f", {scale}" if scale else ""), "man" if man else "woman"
