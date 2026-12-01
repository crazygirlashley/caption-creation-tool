import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import da_client  # noqa: E402


def _d(fields):
    out = {}
    for k, v in fields:
        out.setdefault(k, []).append(v)
    return out


class PublishOptionTests(unittest.TestCase):
    def test_extras(self):
        f = _d(da_client.publish_fields("1", {
            "feature": False, "allow_free_download": True, "noai": True,
            "display_resolution": 6, "add_watermark": True, "location_tag": " Paris ",
            "license": {"creative_commons": True, "commercial": False, "modify": "share"},
            "mature_classes": ["sexual", "ideology"]}))
        self.assertEqual(f["feature"], ["false"])
        self.assertEqual(f["allow_free_download"], ["true"])
        self.assertEqual(f["noai"], ["true"])
        self.assertEqual(f["display_resolution"], ["6"])
        self.assertEqual(f["add_watermark"], ["true"])
        self.assertEqual(f["location_tag"], ["Paris"])
        self.assertEqual(f["license_options[modify]"], ["share"])
        self.assertEqual(f["license_options[commercial]"], ["false"])
        self.assertEqual(f["mature_classification[]"], ["sexual", "ideology"])

    def test_watermark_needs_a_size_and_no_license_by_default(self):
        f = _d(da_client.publish_fields("1", {"add_watermark": True, "display_resolution": 0,
                                              "license": {"creative_commons": False}}))
        self.assertNotIn("add_watermark", f)
        self.assertNotIn("display_resolution", f)
        self.assertFalse(any(k.startswith("license_options") for k in f))

    def test_old_options_unchanged(self):
        f = _d(da_client.publish_fields("1", {}))
        for k in ("feature", "noai", "display_resolution", "location_tag"):
            self.assertNotIn(k, f)


class SubmitOptionTests(unittest.TestCase):
    def test_submit_extras(self):
        f = _d(da_client.submit_fields("T", "D", ["a"], {
            "original_url": "https://x/y.gif", "noai": True, "ai_generated": False,
            "stash_stack": "Winter 2026"}))
        self.assertEqual(f["original_url"], ["https://x/y.gif"])
        self.assertEqual(f["noai"], ["true"])
        self.assertEqual(f["is_ai_generated"], ["false"])
        self.assertEqual(f["stack"], ["Winter 2026"])

    def test_no_link_unless_a_web_address(self):
        f = _d(da_client.submit_fields("T", options={"original_url": "C:/pic.gif"}))
        self.assertNotIn("original_url", f)
        self.assertEqual(f["title"], ["T"])


if __name__ == "__main__":
    unittest.main()
