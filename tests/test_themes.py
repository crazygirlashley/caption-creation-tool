"""Theme loading and upgrades (themes.py).

Run from the repo root with:  python -m unittest discover tests
"""

import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import themes  # noqa: E402

REPO_THEMES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "themes")


class ThemeUpgradeTests(unittest.TestCase):
    """An installed copy (BASE_DIR) being updated from the bundled themes
    (RESOURCE_DIR) — the frozen-app situation."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bundle = os.path.join(self.tmp.name, "bundle")
        self.user = os.path.join(self.tmp.name, "user", "themes")
        # Only the shipped themes: a theme the user made in their repo copy
        # (gitignored) isn't part of the bundle.
        mine = {os.path.splitext(f)[0] for f in os.listdir(REPO_THEMES)
                if f.endswith(".json") and os.path.splitext(f)[0] not in
                themes._CORE_THEME_NAMES and f != "Basic.json"}
        shutil.copytree(REPO_THEMES, os.path.join(self.bundle, "themes"),
                        ignore=lambda _d, names: [n for n in names
                                                  if any(n.startswith(m) for m in mine)])
        os.makedirs(self.user)
        self.saved = (themes.RESOURCE_DIR, themes._THEMES_DIR, themes._SETTINGS_PATH,
                      themes._palettes_cache)
        themes.RESOURCE_DIR = self.bundle
        themes._THEMES_DIR = self.user
        themes._SETTINGS_PATH = os.path.join(self.tmp.name, "user", "ui_settings.json")
        themes._palettes_cache = None

    def tearDown(self):
        (themes.RESOURCE_DIR, themes._THEMES_DIR, themes._SETTINGS_PATH,
         themes._palettes_cache) = self.saved
        self.tmp.cleanup()

    def _write(self, name, data):
        with open(os.path.join(self.user, name), "w", encoding="utf-8") as f:
            json.dump(data, f)

    def test_old_install_gets_new_themes_and_loses_stock_bubblegum(self):
        self._write("Dark.json", {"name": "Dark", "bg": "#2e2e2e", "panel": "#383838",
                                  "input_bg": "#3f3f3f", "hover": "#4a4a4a", "border": "#4f4f4f",
                                  "fg": "#e0e0e0", "muted_fg": "#a3a3a3", "select_bg": "#565656"})
        self._write("Bubblegum.json", themes._LEGACY_BUBBLEGUM)
        palettes = themes.get_palettes(force_reload=True)
        self.assertEqual(sorted(palettes), ["Bimbo", "Dark", "French Maid", "Goth", "Hypno",
                                            "Pink Pill", "Sissy"])
        self.assertEqual(palettes["Dark"]["bg"], "#1f1c24")  # upgraded to version 2
        self.assertIn("accent", palettes["Bimbo"])
        # Theme background images arrive with their themes.
        for name in ("Bimbo", "Hypno", "Pink Pill", "Goth", "French Maid", "Sissy"):
            bg = themes.theme_background(name)
            self.assertIsNotNone(bg, name)
            self.assertTrue(bg["path"].startswith(self.user))
            self.assertTrue(os.path.isfile(bg["path"]))

    def test_reworked_background_image_replaces_the_installed_one(self):
        old = os.path.join(self.user, "French_Maid_bows.gif")
        with open(old, "wb") as f:
            f.write(b"GIF89a old pink version")
        themes.get_palettes(force_reload=True)
        with open(old, "rb") as a, open(os.path.join(REPO_THEMES, "French_Maid_bows.gif"), "rb") as b:
            self.assertEqual(a.read(), b.read())

    def test_customized_bubblegum_is_kept(self):
        custom = dict(themes._LEGACY_BUBBLEGUM, bg="#123456")
        self._write("Bubblegum.json", custom)
        self.assertIn("Bubblegum", themes.get_palettes(force_reload=True))

    def test_saved_bubblegum_choice_means_bimbo(self):
        with open(themes._SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump({"theme": "Bubblegum"}, f)
        themes._palettes_cache = None
        self.assertEqual(themes.load_theme(), "Bimbo")

    def test_newer_user_copy_is_not_downgraded(self):
        self._write("Dark.json", dict(json.load(open(os.path.join(REPO_THEMES, "Dark.json"))),
                                      version=99, bg="#000000"))
        self.assertEqual(themes.get_palettes(force_reload=True)["Dark"]["bg"], "#000000")


if __name__ == "__main__":
    unittest.main()


class BuildBundlesThemesTests(unittest.TestCase):
    """The release build (packaging/build.spec) lists the built-in themes'
    files by name: each built-in theme and its background must be listed."""

    def test_every_built_in_background_is_bundled(self):
        import json
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "packaging", "build.spec"), encoding="utf-8") as fh:
            spec = fh.read()
        for name in ("Dark", "Bimbo", "Sissy", "Hypno", "Pink Pill", "Goth", "French Maid"):
            self.assertIn(f'"{name}.json"', spec, name)
            with open(os.path.join(root, "themes", f"{name}.json"), encoding="utf-8") as fh:
                bg = json.load(fh).get("background")
            if bg:
                self.assertIn(f'"{bg}"', spec, f"{name}: {bg}")
                self.assertTrue(os.path.exists(os.path.join(root, "themes", bg)), bg)
