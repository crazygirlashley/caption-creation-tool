import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai_writer  # noqa: E402
import caption_creator as cc  # noqa: E402

COMMON = [("tg", 228), ("genderbender", 223), ("tgcaption", 162), ("xchange", 73),
          ("anime", 36), ("bimbofication", 31), ("magic", 28), ("tgcomic", 27),
          ("schoolgirl", 5), ("bad tag!", 4), ("tg_sequence", 3)]


def _reply(text):
    return mock.patch.object(ai_writer, "_stream_chat", lambda *a, **k: iter([text]))


class SuggestTagsTests(unittest.TestCase):
    def test_picks_known_tags_in_order(self):
        with _reply('["xchange", "bimbofication", "notatag", "XChange"]'):
            tags = ai_writer.suggest_tags("He took the pill.", COMMON, {}, n=4)
        self.assertEqual(tags[:2], ["xchange", "bimbofication"])
        self.assertNotIn("notatag", tags)
        self.assertEqual(len(tags), 4)          # topped up from the common tags

    def test_top_up_skips_drawn_and_minor_tags(self):
        with _reply("[]"):
            tags = ai_writer.suggest_tags("A story.", COMMON, {}, n=10)
        for bad in ("anime", "tgcomic", "schoolgirl", "bad tag!"):
            self.assertNotIn(bad, tags)
        self.assertEqual(tags[:3], ["tg", "genderbender", "tgcaption"])

    def test_ai_cannot_pick_drawn_tags(self):
        with _reply('["tgcomic", "tg_sequence", "anime", "magic"]'):
            tags = ai_writer.suggest_tags("x", COMMON, {}, n=3)
        self.assertEqual(tags[0], "magic")
        for bad in ("tgcomic", "tg_sequence", "anime"):
            self.assertNotIn(bad, tags)

    def test_plain_list_reply_is_fine(self):
        with _reply("magic, tgcaption"):
            self.assertEqual(ai_writer.suggest_tags("x", COMMON, {}, n=2),
                             ["magic", "tgcaption"])

    def test_needs_a_story(self):
        with self.assertRaises(ai_writer.AIWriterError):
            ai_writer.suggest_tags("  ", COMMON, {})


class DescriptionTests(unittest.TestCase):
    def test_source_then_transcript(self):
        self.assertEqual(cc._da_description("https://x/y.gif", " The story. \n"),
                         "Image Source: https://x/y.gif\n\nTranscript:\nThe story.")

    def test_no_link_means_ai_generated(self):
        self.assertTrue(cc._da_description("", "S").startswith("Image Source: AI generated\n\n"))


if __name__ == "__main__":
    unittest.main()


class KeywordTagsTests(unittest.TestCase):
    """Offline tags (no AI, no DeviantArt): found from the words."""

    def test_finds_tags_from_the_story(self):
        import ai_writer
        tags = ai_writer.keyword_tags("She took the X-Change pill and became a blonde bimbo "
                                      "maid. Feminized for good.")
        for t in ("tg", "bimbo", "xchange", "maid", "feminization", "blonde"):
            self.assertIn(t, tags)

    def test_whole_words_only(self):
        import ai_writer
        tags = ai_writer.keyword_tags("The agent appeared at the apple store.")
        self.assertEqual(tags, list(ai_writer.BASE_TAGS))

    def test_at_most_n_and_valid(self):
        import ai_writer
        tags = ai_writer.keyword_tags(" ".join(ai_writer.KEYWORD_TAGS), n=12)
        self.assertEqual(len(tags), 12)
        self.assertTrue(all(ai_writer.caption_tag_ok(t) for t in tags))
