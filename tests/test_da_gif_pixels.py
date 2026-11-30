import os
import sys
import tempfile
import unittest

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import caption_creator as cc  # noqa: E402


def _gif(path, size, frames):
    imgs = [Image.new("RGB", size, (i * 40, 0, 0)) for i in range(frames)]
    imgs[0].save(path, save_all=True, append_images=imgs[1:], duration=50)


class DaGifPixelsTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "a.gif")

    def tearDown(self):
        os.remove(self.path)
        os.rmdir(self.dir)

    def test_counts_every_frame(self):
        _gif(self.path, (40, 30), 5)
        self.assertEqual(cc._gif_pixels(self.path), 40 * 30 * 5)

    def test_warns_only_over_the_cap(self):
        _gif(self.path, (40, 30), 5)
        self.assertIsNone(cc._over_da_gif_pixels_msg(self.path))
        old = cc._DA_MAX_GIF_PIXELS
        cc._DA_MAX_GIF_PIXELS = 40 * 30 * 4
        try:
            self.assertIn("blank", cc._over_da_gif_pixels_msg(self.path))
        finally:
            cc._DA_MAX_GIF_PIXELS = old

    def test_not_a_gif(self):
        Image.new("RGB", (10, 10)).save(self.path, format="PNG")
        self.assertEqual(cc._gif_pixels(self.path), 0)


if __name__ == "__main__":
    unittest.main()
