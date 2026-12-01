import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai_writer  # noqa: E402
import genres  # noqa: E402
from genres import auto_closet, role_exchanger, tg_glue, tg_virus  # noqa: E402


def _user(genre, xchange=None):
    return ai_writer.build_messages("x", 300, xchange=xchange, genre=genre)[1]["content"]


class RegistryTests(unittest.TestCase):
    def test_all_selectable(self):
        self.assertEqual(list(ai_writer.GENRES),
                         ["Auto Closet", "TG Glue", "Role Exchanger", "TG Virus"])

    def test_every_genre_builds_with_every_option(self):
        for name, (fn, options) in ai_writer.GENRES.items():
            for key, (_label, table) in options.items():
                for value in table:
                    g = fn({key: value})
                    self.assertIn(f"{name} caption", g, (name, key, value))
                    self.assertIn("adult", g)

    def test_random_picks_real_options(self):
        g = tg_virus.guide({k: genres.RANDOM for k in tg_virus.UI_OPTIONS},
                           rng=random.Random(3))
        self.assertTrue(any(v in g for v in tg_virus.SPREAD.values()))
        self.assertTrue(any(v in g for v in tg_virus.CURE.values()))

    def test_any_leaves_it_to_the_writer(self):
        self.assertEqual(auto_closet.guide({"scenario": "", "look": ""}), auto_closet.INTRO)

    def test_unknown_or_no_genre(self):
        self.assertEqual(ai_writer.genre_guide(None), "")
        self.assertEqual(ai_writer.genre_guide({"name": "Nope"}), "")

    def test_xchange_wins_over_a_genre(self):
        user = _user({"name": "TG Virus"}, {"color": "Pink", "duration": "Basic", "flavor": ""})
        self.assertIn("X-Change", user)
        self.assertNotIn("TG Virus", user)


class AutoClosetTests(unittest.TestCase):
    def test_mechanics_and_options(self):
        g = auto_closet.guide({"scenario": "Prank", "look": "E-girl",
                               "restore": "Password-locked"})
        for bit in ("USER MISMATCH DETECTED", "outfit", "Prank", "pleated skirt", "password"):
            self.assertIn(bit, g)


class GlueAndExchangerTests(unittest.TestCase):
    def test_glue_rules(self):
        g = tg_glue.guide({"cure": "24 hours (standard)", "attachment": "Breast forms"})
        self.assertIn("standard 24 hours", g)
        self.assertIn("NOT magic glue", g)
        self.assertIn("real breasts", g)

    def test_exchanger_keeps_minds_unless_asked(self):
        g = role_exchanger.guide({"setting": "Shopping mall"})
        self.assertIn("do NOT swap personalities", g)
        self.assertIn("a shopping mall", g)


class TGVirusScenarioTests(unittest.TestCase):
    """The six cases asked for: each reaches the AI with the infection rules."""

    def _check(self, opts, *must):
        user = _user(dict(opts, name="TG Virus"))
        self.assertIn("This is a TG Virus caption", user)
        self.assertIn("BECAUSE of infection", user)
        self.assertIn("don't skip from infection to the finished body", user)
        for bit in must:
            self.assertIn(bit, user)

    def test_individual_mtf_infection(self):
        self._check({"direction": "Male to female", "scale": "One person"},
                    "it turns men into women", "one person unknowingly catches it",
                    "breasts growing")

    def test_gradual_transformation(self):
        self._check({"pace": "Gradual", "incubation": "Days"},
                    "the change is gradual", "it incubates for days")

    def test_accidental_outbreak(self):
        self._check({"origin": "Lab leak", "scale": "Contained outbreak"},
                    "released by accident", "trying to contain an outbreak")

    def test_highly_contagious_strain(self):
        self._check({"strain": "Highly contagious", "spread": "Airborne"},
                    "spreads fast through a population", "it's airborne")

    def test_multi_person_transformation(self):
        self._check({"scale": "Small group", "aftermath": "Others infected too"},
                    "workplace or university is infected",
                    "friends or family have been infected too",
                    "give each character their own reaction")

    def test_permanent_no_cure(self):
        self._check({"strain": "Permanent", "cure": "No known cure"},
                    "can't be undone", "there is no known cure",
                    "don't invent a cure unless the story sets one up")


class GenrePictureTests(unittest.TestCase):
    def test_every_genre_has_a_picture(self):
        for name in ["X-Change"] + list(ai_writer.GENRES):
            hint, tags, subject = genres.image_hint({"name": name})
            self.assertTrue(hint and tags, name)
            self.assertEqual(subject, "woman", name)

    def test_direction_sets_the_subject(self):
        self.assertEqual(genres.image_hint({"name": "X-Change", "color": "Blue"})[2], "man")
        self.assertEqual(genres.image_hint({"name": "TG Virus",
                                            "direction": "Female to male"})[2], "man")

    def test_options_reach_the_picture(self):
        hint, tags, _s = genres.image_hint({"name": "Auto Closet", "look": "E-girl"})
        self.assertIn("pleated skirt", tags)
        self.assertIn("walk-in", hint)
        _h, tags, _s = genres.image_hint({"name": "TG Virus", "scale": "Contained outbreak"})
        self.assertIn("quarantine", tags)

    def test_none(self):
        self.assertEqual(genres.image_hint(None), ("", "", "woman"))


if __name__ == "__main__":
    unittest.main()
