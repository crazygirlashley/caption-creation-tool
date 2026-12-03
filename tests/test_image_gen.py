import io
import os
import sys
import unittest
from unittest import mock

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import comfy_client  # noqa: E402
import image_gen  # noqa: E402


def _png(color=(200, 50, 50)):
    buf = io.BytesIO()
    Image.new("RGB", (64, 96), color).save(buf, "PNG")
    return buf.getvalue()


class SafetyTests(unittest.TestCase):
    def test_minors_refused(self):
        for p in ("a teen girl in a bikini", "schoolgirl outfit, sexy", "a 16 year old"):
            with self.assertRaises(image_gen.ImageGenError, msg=p):
                image_gen.check_prompt(p)

    def test_celebrity_names_refused_but_style_words_fine(self):
        with self.assertRaises(image_gen.ImageGenError):
            image_gen.check_prompt("taylor swift in lingerie")
        image_gen.check_prompt("hollywood glamour, red dress, adult woman")

    def test_adult_prompt_ok(self):
        image_gen.check_prompt("curvy blonde woman in red lingerie, bedroom, photo")

    def test_empty_refused(self):
        with self.assertRaises(image_gen.ImageGenError):
            image_gen.check_prompt("  ")

    def test_full_prompts(self):
        pos, neg = image_gen.full_prompts("red dress", "blurry", allow_explicit=False)
        self.assertTrue(pos.startswith(image_gen.ADULT_POSITIVE))
        self.assertIn("child", neg)
        self.assertIn("explicit", neg)
        self.assertTrue(neg.startswith("blurry"))
        _pos, neg2 = image_gen.full_prompts("red dress", "", allow_explicit=True)
        self.assertIn("child", neg2)
        self.assertNotIn("explicit", neg2)


class PresetTests(unittest.TestCase):
    def test_sizes(self):
        self.assertEqual(image_gen.size_for("light", "Portrait"), (512, 768))
        self.assertEqual(image_gen.size_for("light", "Landscape"), (768, 512))
        w, h = image_gen.size_for("standard", "Square")
        self.assertEqual(w, h)
        self.assertEqual(w % 64, 0)

    def test_detect_tier(self):
        gb = 1024 ** 3
        self.assertEqual(image_gen.detect_tier({"devices": [{"type": "cpu",
                                                             "vram_total": 16 * gb}]}), "light")
        self.assertEqual(image_gen.detect_tier({"devices": [{"type": "cuda",
                                                             "vram_total": 8 * gb}]}),
                         "standard")
        self.assertEqual(image_gen.detect_tier({"devices": [{"type": "cuda",
                                                             "vram_total": 24 * gb}]}), "high")
        self.assertEqual(image_gen.detect_tier({}), "light")


class WorkflowTests(unittest.TestCase):
    def test_comfy_txt2img_wiring(self):
        wf = image_gen.comfy_txt2img("m.safetensors", "pos", "neg", 512, 768, 20, 7.0,
                                     "euler", "normal", 5, batch=2)
        self.assertEqual(wf["1"]["inputs"]["ckpt_name"], "m.safetensors")
        self.assertEqual(wf["4"]["inputs"]["batch_size"], 2)
        self.assertEqual(wf["5"]["inputs"]["positive"], ["2", 0])
        self.assertEqual(wf["7"]["class_type"], "SaveImage")

    def test_a1111_payload(self):
        p = image_gen.a1111_payload("model.ckpt", "pos", "neg", 512, 768, 20, 7.0,
                                    "dpmpp_2m", "karras", 1)
        self.assertEqual(p["sampler_name"], "DPM++ 2M")
        self.assertEqual(p["scheduler"], "Karras")
        self.assertEqual(p["override_settings"]["sd_model_checkpoint"], "model.ckpt")

    def test_text_only_workflow_fills_without_a_picture(self):
        wf = {"1": {"class_type": "CLIPTextEncode", "inputs": {"text": "%prompt%"}},
              "2": {"class_type": "KSampler", "inputs": {"seed": 1}}}
        filled, _notes = comfy_client.fill_workflow(wf, [], "a woman dancing")
        self.assertEqual(filled["1"]["inputs"]["text"], "a woman dancing")


class GenerateTests(unittest.TestCase):
    def test_comfy_still(self):
        with mock.patch.object(comfy_client, "check", return_value={}), \
                mock.patch.object(image_gen, "_comfy_run",
                                  return_value=[("a.png", _png()), ("b.png", _png())]) as run:
            out = image_gen.generate(image_gen.COMFY, "http://x", "m", "woman in red dress",
                                     count=2)
        self.assertEqual(len(out), 2)
        frames, durs = out[0]
        self.assertEqual(len(frames), 1)
        wf = run.call_args[0][1]
        self.assertIn(image_gen.ADULT_POSITIVE, wf["2"]["inputs"]["text"])
        self.assertIn("child", wf["3"]["inputs"]["text"])

    def test_refused_prompt_never_reaches_server(self):
        with mock.patch.object(image_gen, "_comfy_run") as run:
            with self.assertRaises(image_gen.ImageGenError):
                image_gen.generate(image_gen.COMFY, "http://x", "m", "teen in lingerie")
        run.assert_not_called()

    def test_needs_a_model(self):
        with self.assertRaises(image_gen.ImageGenError):
            image_gen.generate(image_gen.A1111, "http://x", "", "woman")

    def test_clean_prompt(self):
        self.assertEqual(image_gen.clean_prompt('Prompt: "photo, woman,\nred dress, ,"'),
                         "photo, woman, red dress")


class GenreImageTests(unittest.TestCase):
    def test_tags_and_subject_in_the_prompt(self):
        pos, _neg = image_gen.full_prompts("red dress", "", False, subject="man",
                                           tags="pill box")
        self.assertTrue(pos.startswith("adult man"))
        self.assertTrue(pos.endswith("pill box"))
        pos2, _n = image_gen.full_prompts("pill box on table", "", False, tags="pill box")
        self.assertEqual(pos2.count("pill box"), 1)

    def test_story_prompt_request_carries_the_genre(self):
        msgs = image_gen.prompt_from_story_messages("story", hint="Show the closet.",
                                                    subject="man")
        self.assertIn("adult man", msgs[0]["content"])
        self.assertIn("Show the closet.", msgs[0]["content"])


class LoraAndDownloadTests(unittest.TestCase):
    def test_loras_chain_in_comfy(self):
        wf = image_gen.comfy_txt2img("m", "p", "n", 512, 768, 20, 7.0, "euler", "normal", 1,
                                     loras=[("a.safetensors", 0.8), ("b.safetensors", 0.5)])
        self.assertEqual(wf["l1"]["inputs"]["model"], ["1", 0])
        self.assertEqual(wf["l2"]["inputs"]["model"], ["l1", 0])
        self.assertEqual(wf["5"]["inputs"]["model"], ["l2", 0])
        self.assertEqual(wf["2"]["inputs"]["clip"], ["l2", 1])

    def test_loras_in_a1111_prompt(self):
        p = image_gen.a1111_payload("m", "pos", "n", 512, 768, 20, 7.0, "euler", "normal", 1,
                                    loras=[("detail.safetensors", 0.7)])
        self.assertTrue(p["prompt"].endswith("<lora:detail:0.7>"))

    def _resp(self, name="m.safetensors", status=200, body=b"abc"):
        r = mock.Mock(status_code=status)
        r.headers = {"content-disposition": f'attachment; filename="{name}"',
                     "content-length": str(len(body))}
        r.iter_content = lambda n: [body]
        return r

    def test_download_saves_safetensors(self):
        import tempfile
        d = tempfile.mkdtemp()
        with mock.patch.object(image_gen.requests, "get", return_value=self._resp()):
            path = image_gen.download_model("https://x/file", d)
        self.assertTrue(path.endswith("m.safetensors"))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"abc")

    def test_download_refuses_pickles_and_bad_links(self):
        import tempfile
        d = tempfile.mkdtemp()
        with mock.patch.object(image_gen.requests, "get",
                               return_value=self._resp("model.ckpt")):
            with self.assertRaises(image_gen.ImageGenError):
                image_gen.download_model("https://x/file", d)
        self.assertEqual(os.listdir(d), [])
        with self.assertRaises(image_gen.ImageGenError):
            image_gen.download_model("file:///c:/x", d)

    def test_download_login_message(self):
        import tempfile
        with mock.patch.object(image_gen.requests, "get", return_value=self._resp(status=401)):
            with self.assertRaisesRegex(image_gen.ImageGenError, "API key"):
                image_gen.download_model("https://civitai.com/api/download/1",
                                         tempfile.mkdtemp())

    def test_model_dirs(self):
        self.assertTrue(image_gen.model_dir("C:/M", image_gen.COMFY, "lora").endswith("loras"))
        self.assertTrue(image_gen.model_dir("C:/M", image_gen.A1111, "model").endswith(
            "Stable-diffusion"))


class NoPeopleTests(unittest.TestCase):
    def test_no_people(self):
        pos, neg = image_gen.full_prompts("pink lace pattern", "", False, subject="none")
        self.assertTrue(pos.startswith("no people"))
        self.assertIn("woman", neg)
        self.assertIn("child", neg)
        self.assertNotIn("25 years old", pos)


if __name__ == "__main__":
    unittest.main()


class GalleryFilterTests(unittest.TestCase):
    def test_search_words_and_kind(self):
        import json
        import tempfile
        import caption_creator as cc
        with tempfile.TemporaryDirectory() as d:
            paths = []
            for name, meta in (("a.png", {"prompt": "redhead in a red dress", "genre": "X-Change",
                                          "model": "juggernaut.safetensors"}),
                               ("b.gif", {"prompt": "blonde at the beach", "genre": "TG Virus",
                                          "loras": [["lcm_lora", 1.0]]}),
                               ("c.png", {})):
                path = os.path.join(d, name)
                Image.new("RGB", (8, 8)).save(path)
                with open(os.path.splitext(path)[0] + ".json", "w") as f:
                    json.dump(meta, f)
                paths.append(path)
            f = cc.CaptionApp._gallery_filter
            self.assertEqual(f(paths, ""), paths)
            self.assertEqual(f(paths, "", "GIFs"), [paths[1]])
            self.assertEqual(f(paths, "", "Pictures"), [paths[0], paths[2]])
            self.assertEqual(f(paths, "RED dress"), [paths[0]])
            self.assertEqual(f(paths, "x-change juggernaut"), [paths[0]])
            self.assertEqual(f(paths, "lcm"), [paths[1]])
            self.assertEqual(f(paths, "beach", "Pictures"), [])
            self.assertEqual(f(paths, "c.png"), [paths[2]])


class DraftPresetTests(unittest.TestCase):
    def test_draft_is_small_and_quick(self):
        import image_gen
        p = image_gen.PRESETS["draft"]
        self.assertLessEqual(p["steps"], 6)
        self.assertEqual(p["sampler"], "lcm")
        self.assertEqual(image_gen.size_for("draft", "Portrait"), (384, 512))
        w, h = image_gen.size_for("draft", "Square")
        self.assertEqual((w % 64, h % 64), (0, 0))
