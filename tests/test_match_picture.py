"""AI "Match the picture": the picture model lists the appearance, the
writer corrects the story's final description against it."""
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai_writer  # noqa: E402

APPEARANCE = ("Hair: long, straight, platinum blonde\nEyes: blue\n"
              "Clothing: pink cropped tank top; skin-tight light blue jeans\n"
              "Shoes & accessories: white sneakers, gold hoops")
STORY = ("Mark took the pill. By morning he was gone — in his place stood a woman with "
         "short red hair, wearing a black miniskirt and a red blouse.")


class _Handler(BaseHTTPRequestHandler):
    replies: list = []
    seen: list = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Handler.seen.append(body)
        reply = _Handler.replies.pop(0) if _Handler.replies else ""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for i in range(0, len(reply), 9):
            event = {"choices": [{"delta": {"content": reply[i:i + 9]}}]}
            self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


class MatchPictureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.settings = dict(ai_writer.DEFAULTS, model="writer", vision_model="eyes",
                            base_url=f"http://127.0.0.1:{cls.server.server_address[1]}/v1")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        _Handler.replies, _Handler.seen = [], []

    def test_describe_appearance_keeps_lines(self):
        _Handler.replies = [APPEARANCE]
        out = ai_writer.describe_appearance(Image.new("RGB", (64, 64)), self.settings)
        self.assertEqual(out.splitlines()[0], "Hair: long, straight, platinum blonde")
        sent = _Handler.seen[0]
        self.assertEqual(sent["model"], "eyes")                          # the picture model
        parts = sent["messages"][0]["content"]
        self.assertTrue(parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
        self.assertIn("Clothing:", parts[0]["text"])

    def test_describe_appearance_flags_minor(self):
        _Handler.replies = ["minor: Hair: brown"]
        out = ai_writer.describe_appearance(Image.new("RGB", (64, 64)), self.settings)
        self.assertTrue(ai_writer.picture_may_show_minor(out))

    def test_needs_a_picture_model(self):
        with self.assertRaises(ai_writer.AIWriterError):
            ai_writer.describe_appearance(Image.new("RGB", (8, 8)),
                                          dict(self.settings, vision_model=""))

    def test_instruction_carries_the_appearance(self):
        instr = ai_writer.edit_instruction("match", 40, picture=APPEARANCE)
        self.assertIn("skin-tight light blue jeans", instr)
        self.assertIn("at the end", instr)
        self.assertIn("before the change", instr)
        self.assertIn("about 40 words", instr)

    def test_minor_mark_is_stripped_from_instruction(self):
        instr = ai_writer.edit_instruction("match", 40, picture="MINOR: Hair: brown")
        self.assertNotIn("MINOR", instr)

    def test_stream_edit_rewrites_with_the_writer_model(self):
        fixed = STORY.replace("short red hair", "long platinum blonde hair").replace(
            "a black miniskirt and a red blouse", "skin-tight jeans and a pink crop top")
        _Handler.replies = [fixed]
        instr = ai_writer.edit_instruction("match", 30, picture=APPEARANCE)
        out = "".join(ai_writer.stream_edit(STORY, instr, 30, self.settings))
        self.assertEqual(out, fixed)
        sent = _Handler.seen[0]
        self.assertEqual(sent["model"], "writer")
        self.assertIn("platinum blonde", sent["messages"][0]["content"])
        self.assertEqual(sent["messages"][1]["content"], STORY)
        self.assertLessEqual(sent.get("temperature", 1), 0.3)           # a faithful edit

    def test_sexual_story_and_possible_minor_is_refused(self):
        instr = ai_writer.edit_instruction("match", 30, picture="MINOR: Hair: brown")
        with self.assertRaises(ai_writer.ContentBlocked):
            list(ai_writer.stream_edit("She moaned as he undressed her and they had sex.",
                                       instr, 30, self.settings, minor_context=True))
        self.assertEqual(_Handler.seen, [])                             # never sent

    def test_non_sexual_story_with_possible_minor_is_fine(self):
        _Handler.replies = ["She walked to school in jeans."]
        instr = ai_writer.edit_instruction("match", 10, picture="MINOR: Clothing: jeans")
        out = "".join(ai_writer.stream_edit("She walked to school in a skirt.", instr, 10,
                                            self.settings, minor_context=True))
        self.assertEqual(out, "She walked to school in jeans.")


class NoPictureTalkTests(unittest.TestCase):
    """AI writing never talks about the caption's picture."""

    @staticmethod
    def clean(text, step=5):
        chunks = [text[i:i + step] for i in range(0, len(text), step)]
        return "".join(ai_writer.no_picture_talk(iter(chunks)))

    def test_gibberish_is_stopped(self):
        good = ("Marcus slouched into the tattoo parlor and sneered at the art on the walls. "
                "Raven watched him with a wry smile, because she knew what the ink would do. ") * 6
        bad = ('"Gr e at ?" s he challe nged , her voice a sultry whis per . "A nd app e c h ?" '
               "h e jok ed , his eyes r el uct with sar c asm . ") * 6
        chunks = lambda t: [t[i:i + 7] for i in range(0, len(t), 7)]
        self.assertEqual("".join(ai_writer._not_garbled(iter(chunks(good)))), good)
        with self.assertRaises(ai_writer.Garbled):
            "".join(ai_writer._not_garbled(iter(chunks(good + bad))))
        self.assertLess(ai_writer.garbled_share(good), 0.05)

    def test_writer_notes_drop_camera_framing(self):
        notes = ai_writer.build_messages(
            "A story.", 300, picture="The image features a woman in a bathtub, possibly "
            "posing for a photo. She smiles at the camera.")[1]["content"]
        self.assertIn("A woman in a bathtub. She smiles.", notes)
        self.assertNotIn("posing for a photo", notes)

    def test_phrase_is_cut_from_the_sentence(self):
        self.assertEqual(self.clean("The woman in the caption's picture had emerged in all her "
                                    "radiant beauty."),
                         "The woman had emerged in all her radiant beauty.")
        self.assertEqual(self.clean("Her hair, as pictured, was now platinum blonde."),
                         "Her hair was now platinum blonde.")
        self.assertEqual(self.clean("The woman shown in the image above stretched."),
                         "The woman stretched.")

    def test_sentence_about_the_picture_is_dropped(self):
        self.assertEqual(self.clean("By morning he was gone. The caption's image shows a "
                                    "stunning redhead. She smiled."),
                         "By morning he was gone. She smiled.")
        self.assertEqual(self.clean("This picture captures her new life.\n\nShe kissed him."),
                         "\n\nShe kissed him.".lstrip(" "))

    def test_in_the_picture_is_cut(self):
        self.assertEqual(
            self.clean("It hugs my ass, and with the necklace in the picture that no one else "
                       "sees, I look like a vision."),
            "It hugs my ass, and with the necklace that no one else sees, I look like a vision.")
        self.assertEqual(self.clean("The girl in the photo was me now."),
                         "The girl was me now.")

    def test_story_photo_mentioned_earlier_stays(self):
        s = ("\"I'll send a pic,\" he texted. Luke waited, then a picture popped up. "
             "The woman in the photo had Jason's eyes.")
        self.assertEqual(self.clean(s), s)
        self.assertEqual(self.clean("He closed his eyes and pictured his ex, Emma."),
                         "He closed his eyes and pictured his ex, Emma.")

    def test_photos_inside_the_story_stay(self):
        for s in ("She looked at the photo on her desk and gasped.",
                  "The picture on the wall showed her old self.",
                  "My face in the picture of my mom's wedding looked just like hers.",
                  "She was smiling in the photo she took at the beach."):
            self.assertEqual(self.clean(s), s)

    def test_prompts_forbid_it(self):
        self.assertIn(ai_writer.NO_PICTURE_TALK, ai_writer.SYSTEM_PROMPT)
        self.assertIn(ai_writer.NO_PICTURE_TALK, ai_writer.EDIT_SYSTEM_PROMPT)
        user = ai_writer.build_messages("He took the pill.", 60, "Red hair, green dress")[1]
        self.assertNotIn("caption's picture", user["content"])
        self.assertIn("never mention", user["content"])
        self.assertNotIn("caption's picture", ai_writer.edit_instruction("match", 40,
                                                                          picture="Hair: red"))


class WritingStyleTests(unittest.TestCase):
    """Stories default to the plain, smutty voice of typical TG captions."""

    def test_default_is_smutty_and_casual(self):
        self.assertEqual(ai_writer.DEFAULTS["style"], "Smutty & casual")
        system = ai_writer.build_messages("He took the pill.", 120)[0]["content"]
        self.assertIn("plain everyday words", system)
        self.assertIn("no poetic metaphors", system)
        self.assertNotIn("vivid, immersive", system)

    def test_styles_change_the_voice(self):
        lit = ai_writer.build_messages("x", 60, style="Literary")[0]["content"]
        self.assertIn("literary fiction", lit)
        unknown = ai_writer.build_messages("x", 60, style="nope")[0]["content"]
        self.assertIn("plain everyday words", unknown)

    def test_edits_keep_the_plain_voice(self):
        self.assertIn("don't make it fancier", ai_writer.EDIT_SYSTEM_PROMPT)
        self.assertNotIn("word choice", ai_writer.EDIT_ACTIONS["smooth"][1])


class AgeCheckFallbackTests(unittest.TestCase):
    """Picture models that describe instead of answering YES/NO (Moondream
    through Ollama): the description decides, strictly."""

    def test_adult_only_when_clearly_described_as_one(self):
        f = ai_writer.description_suggests_minor
        self.assertFalse(f("A woman with red hair wearing lingerie poses on a bed."))
        self.assertFalse(f("The image features a man in a suit."))
        for text in ("A young woman in a bikini.", "A girl in a school uniform.",
                     "A teenage boy.", "The image shows a person dancing.",
                     "A man and his son.", ""):
            self.assertTrue(f(text), text)

    def test_looks_underage_uses_the_description(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            s = dict(ai_writer.DEFAULTS, model="w", vision_model="eyes",
                     base_url=f"http://127.0.0.1:{server.server_address[1]}/v1")
            img = Image.new("RGB", (32, 32))
            for reply, expected in (("NO", False), ("Yes.", True),
                                    ("The image features a woman in a red dress.", False),
                                    ("The image features a girl on a swing.", True)):
                _Handler.replies = [reply]
                self.assertEqual(ai_writer.looks_underage(img, s), expected, reply)
        finally:
            server.shutdown()


class MoreEroticTests(unittest.TestCase):
    """AI Edit → Make it more erotic."""

    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.settings = dict(ai_writer.DEFAULTS, model="writer",
                            base_url=f"http://127.0.0.1:{cls.server.server_address[1]}/v1")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        _Handler.replies, _Handler.seen = [], []

    def test_offered_and_worded(self):
        self.assertIn("spicy", ai_writer.EDIT_ACTIONS)
        instr = ai_writer.edit_instruction("spicy", 120)
        self.assertIn("about 120 words", instr)
        self.assertIn("final line", instr)

    def test_adult_story_is_rewritten(self):
        _Handler.replies = ["Hotter version."]
        out = "".join(ai_writer.stream_edit(STORY, ai_writer.edit_instruction("spicy", 40),
                                            40, self.settings))
        self.assertEqual(out, "Hotter version.")
        self.assertIn("erotic", _Handler.seen[0]["messages"][0]["content"])

    def test_story_about_a_minor_is_refused(self):
        story = "Jenny, a 15-year-old, walked home from school in her uniform."
        with self.assertRaises(ai_writer.ContentBlocked):
            list(ai_writer.stream_edit(story, ai_writer.edit_instruction("spicy", 40), 40,
                                       self.settings))
        self.assertEqual(_Handler.seen, [])

    def test_flagged_picture_is_refused(self):
        with self.assertRaises(ai_writer.ContentBlocked):
            list(ai_writer.stream_edit(STORY, ai_writer.edit_instruction("spicy", 40), 40,
                                       self.settings, minor_context=True))
        self.assertEqual(_Handler.seen, [])

    def test_other_edits_of_young_characters_still_work(self):
        _Handler.replies = ["Jenny, 15, walked home from school."]
        out = "".join(ai_writer.stream_edit(
            "Jenny, 15, walked home from school.", ai_writer.edit_instruction("grammar", 8),
            8, self.settings))
        self.assertEqual(out, "Jenny, 15, walked home from school.")


class AuthorStyleTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from unittest import mock
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        patcher = mock.patch.object(ai_writer, "AUTHORS_PATH",
                                    os.path.join(self.dir.name, "author_profiles.json"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_author_style_uses_profile_and_excerpts(self):
        story = ("Kyle had five tickets. The judge didn't bother with a fine. " * 40).strip()
        ai_writer.save_authors({"Ashley": {"samples": [story],
                                           "profile": "- Short punchy sentences.\n- Third person."}})
        self.assertEqual(ai_writer.author_style_names(), ["Author: Ashley"])
        system = ai_writer.build_messages("x", 300, style="Author: Ashley")[0]["content"]
        self.assertIn("Short punchy sentences", system)
        self.assertIn("Kyle had five tickets", system)
        self.assertIn("not their plots", system)
        self.assertIn("each at most once", system)    # favorite phrases aren't repeated
        # the excerpt is short (~180 words), not the whole 480-word story
        self.assertLess(system.count("Kyle had five tickets"), 20)
        self.assertLess(len(system.split()), len(story.split()) + 450)

    def test_unknown_author_falls_back_to_default_style(self):
        system = ai_writer.build_messages("x", 300, style="Author: Nobody")[0]["content"]
        self.assertIn("plain everyday words", system)

    def test_profile_samples_follow_the_content_rules(self):
        with self.assertRaises(ai_writer.ContentBlocked):
            list(ai_writer.stream_profile(["A sexy story about a 15 year old girl."], {}))
        with self.assertRaises(ai_writer.AIWriterError):
            list(ai_writer.stream_profile(["  "], {}))

    def test_profile_stops_when_the_model_starts_over(self):
        raw = "- Tone: light\n  - snarky\n- POV: first\n  - snarky\n- Tone: light\n- More\n"
        out = "".join(ai_writer._no_repeats(iter([raw[:7], raw[7:30], raw[30:]])))
        self.assertEqual(out, "- Tone: light\n  - snarky\n- POV: first\n")

    def test_clip_words_ends_on_a_sentence(self):
        text = "One two three. Four five six. Seven eight nine ten eleven."
        self.assertEqual(ai_writer._clip_words(text, 8), "One two three. Four five six.")


class XChangeAndLengthTests(unittest.TestCase):
    def test_lengths_match_real_caption_stories(self):
        self.assertEqual(ai_writer.LENGTHS["Long (~500 words)"], 500)
        self.assertGreaterEqual(ai_writer.LENGTHS["Very long (1000+ words)"], 1000)

    def test_xchange_story_gets_the_guide_and_the_pill_rules(self):
        pill = {"color": "Pink", "duration": "X-Tra Strength", "flavor": ""}
        user = ai_writer.build_messages("Kyle gets caught catcalling.", 500,
                                        xchange=pill)[1]["content"]
        self.assertIn("This is an X-Change caption", user)
        self.assertIn('"X-Change X-Tra Strength"', user)
        self.assertIn("30 days", user)
        self.assertIn("12 back to back", user)
        self.assertTrue(user.endswith("Kyle gets caught catcalling."))

    def test_wiki_rules(self):
        # Plus is permanent from the start; Basic can't get you pregnant.
        self.assertIn("permanent from the moment", ai_writer.XCHANGE_DURATIONS["Plus"])
        self.assertIn("impossible to get pregnant", ai_writer.XCHANGE_DURATIONS["Basic"])
        self.assertNotIn("Lite", ai_writer.XCHANGE_DURATIONS)
        self.assertEqual(set(ai_writer.XCHANGE_COLORS), {"Pink", "Blue", "Purple"})

    def test_flavor_and_color_reach_the_writer(self):
        pill = {"color": "Blue", "duration": "Basic", "flavor": "Leash"}
        user = ai_writer.build_messages("x", 300, xchange=pill)[1]["content"]
        self.assertIn("woman into a man", user)
        self.assertIn("100 meters", user)
        self.assertIn("call him he/him", user)

    def test_no_xchange_by_default(self):
        user = ai_writer.build_messages("He took a pill.", 120)[1]["content"]
        self.assertNotIn("X-Change", user)

    def test_titles_name_the_pill(self):
        t = ai_writer.xchange_title
        self.assertEqual(t({"color": "Pink", "duration": "Basic", "flavor": ""}), "X-Change")
        self.assertEqual(t({"color": "Pink", "duration": "Plus", "flavor": ""}), "X-Change Plus")
        self.assertEqual(t({"color": "Pink", "duration": "X-Tra Strength", "flavor": ""}),
                         "X-Change X-Tra Strength")
        self.assertEqual(t({"color": "Pink", "duration": "Basic", "flavor": "Bimbo"}),
                         "X-Change Bimbo")

    def test_story_is_one_block(self):
        out = "".join(ai_writer.one_block(iter(["First.\n\nSecond ", "line.\n", "\nEnd."])))
        self.assertEqual(out, "First. Second line. End.")
        system = ai_writer.build_messages("x", 60)[0]["content"]
        self.assertIn("no paragraph breaks", system)


if __name__ == "__main__":
    unittest.main()
