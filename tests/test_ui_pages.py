"""The app's pages and widgets, driven in a real (see-through, off-focus)
window: the Start page, Settings pages, notes (toasts), the Write with AI
panel, style undo, the busy bar and the Editor's scroll bar.

One app is built for the whole module (it takes a few seconds); its
settings files point at a temp folder so the tests never touch yours."""
import os
import sys
import tempfile
import tkinter as tk
import unittest
from tkinter import ttk
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai_writer  # noqa: E402
import recent_store  # noqa: E402
import themes  # noqa: E402

APP = ROOT = TMP = None
_PATCHES = []


def _pump(seconds: float = 0.3) -> None:
    """Run the real event loop for a while (worker threads hand results
    back with root.after, which Tk allows only while mainloop runs)."""
    ROOT.after(int(seconds * 1000), ROOT.quit)
    ROOT.mainloop()


def setUpModule():
    global APP, ROOT, TMP
    TMP = tempfile.TemporaryDirectory()
    for target, name in ((recent_store, "PATH"), (themes, "_SETTINGS_PATH"),
                         (ai_writer, "SETTINGS_PATH"), (ai_writer, "AUTHORS_PATH")):
        p = mock.patch.object(target, name, os.path.join(TMP.name, name.lower() + ".json"))
        p.start()
        _PATCHES.append(p)
    import caption_creator as cc
    try:
        ROOT = tk.Tk()
    except tk.TclError as e:
        raise unittest.SkipTest(f"no display: {e}")
    ROOT.geometry("1320x820+40+0")
    ROOT.attributes("-alpha", 0.0)
    ROOT.lower()
    themes.apply(ROOT, ttk.Style(ROOT), themes.load_theme())
    APP = cc.CaptionApp(ROOT)
    APP._set_theme("Dark")
    _pump(1.0)
    # A picture to work on.
    from PIL import Image
    pic = os.path.join(TMP.name, "pic.png")
    Image.new("RGB", (400, 600), (90, 80, 160)).save(pic)
    APP._test_pic = pic


def tearDownModule():
    if APP is not None:
        try:
            APP._on_close()
        except Exception:
            pass
    for p in _PATCHES:
        p.stop()
    if TMP is not None:
        TMP.cleanup()


class StartPageTests(unittest.TestCase):
    def test_tiles_go_to_their_views(self):
        APP._show_home()
        _pump()
        self.assertTrue(APP._home_view.winfo_ismapped())
        APP._home_ai()
        _pump()
        self.assertEqual(APP._view_var.get(), "ai")
        APP._show_home()
        APP._home_find()
        self.assertEqual(APP._view_var.get(), "find")

    def test_opening_a_picture_leaves_for_the_builder(self):
        APP._show_home()
        APP._load_source(APP._test_pic)
        _pump()
        self.assertEqual(APP._view_var.get(), "builder")
        self.assertTrue(APP._frames)

    def test_start_page_is_not_remembered_as_the_view(self):
        APP._view_var.set("editor")
        APP._apply_view()
        APP._show_home()
        self.assertEqual(recent_store.get_setting("view", ""), "editor")


class SettingsPageTests(unittest.TestCase):
    def test_every_page_builds_and_back_returns(self):
        APP._view_var.set("builder")
        APP._apply_view()
        for key, _label in APP._SETTINGS_PAGES:
            APP._open_settings_page(key)
            _pump(0.1)
            self.assertEqual(APP._view_var.get(), "settings")
            self.assertTrue(APP._settings_scroll.inner.winfo_children(), key)
        APP._settings_back()
        self.assertEqual(APP._view_var.get(), "builder")

    def test_shortcuts_list_names_real_views(self):
        groups = dict(APP._SHORTCUTS)
        self.assertIn("Anywhere", groups)
        keys = [k for k, _w in groups["Anywhere"]]
        self.assertIn("Ctrl+/", keys)


class ToastTests(unittest.TestCase):
    def test_shows_replaces_and_fades(self):
        from ui_widgets import Toast
        APP._toast("First", "one", ms=200)
        first = Toast._current
        self.assertIsNotNone(first)
        APP._toast("Second", "two", ms=200)
        self.assertIsNot(Toast._current, first)
        self.assertFalse(first.frame.winfo_exists())
        _pump(1.6)
        self.assertIsNone(Toast._current)


class WriterPanelTests(unittest.TestCase):
    def test_writes_into_the_editor_and_done_restores_the_sidebar(self):
        settings = {"model": "test", "vision_model": "", "style": ai_writer.DEFAULT_STYLE}

        def fake_stream(*_a, **_k):
            yield from ("Once ", "upon ", "a ", "pill.")
        with mock.patch.object(type(APP), "_ensure_ai_ready", lambda self: dict(settings)), \
                mock.patch.object(ai_writer, "load_settings", lambda: dict(settings)), \
                mock.patch.object(ai_writer, "stream_story", fake_stream):
            APP._view_var.set("builder")
            APP._apply_view()
            APP._open_ai_writer()
            _pump()
            self.assertEqual(APP._view_var.get(), "editor")
            self.assertIs(APP._editor_side_current, APP._ai_win)
            prompt = [w for w in APP._ai_win.winfo_children()[1].winfo_children()
                      if isinstance(w, tk.Text)][0]
            prompt.insert("1.0", "a story")
            prompt.event_generate("<Control-Return>", x=5, y=5)
            _pump(1.0)
            self.assertIn("upon a pill", APP._editor_box.get("1.0", "end-1c"))
            done = [b for b in APP._ai_win.winfo_children()[0].winfo_children()
                    if isinstance(b, ttk.Button)][0]
            done.invoke()
            _pump()
            self.assertIsNone(APP._ai_win)
            self.assertIs(APP._editor_side_current, APP._editor_side)


class StyleUndoTests(unittest.TestCase):
    def test_undo_and_redo_a_style_change(self):
        APP._view_var.set("builder")
        APP._apply_view()
        APP._load_source(APP._test_pic)
        APP._text_box.delete("1.0", "end")
        APP._text_box.insert("1.0", "Kept text")
        APP._stroke_width_var.set(1)
        APP._safe_refresh()
        _pump(1.0)
        APP._stroke_width_var.set(4)
        APP._safe_refresh()
        _pump(1.0)

        class Ev:
            widget = APP._fmt_bar
        self.assertEqual(APP._on_style_undo_key(Ev, True), "break")
        _pump(0.2)
        self.assertEqual(int(APP._stroke_width_var.get()), 1)
        self.assertEqual(APP._text_box.get("1.0", "end-1c"), "Kept text")
        APP._on_style_undo_key(Ev, False)
        _pump(0.2)
        self.assertEqual(int(APP._stroke_width_var.get()), 4)

    def test_text_boxes_keep_their_own_undo(self):
        class Ev:
            widget = APP._text_box
        self.assertIsNone(APP._on_style_undo_key(Ev, True))


class BusyBarAndScrollTests(unittest.TestCase):
    def test_busy_bar_follows_long_jobs(self):
        APP._export_in_progress = True
        _pump(0.7)
        self.assertTrue(APP._busy_bar.winfo_ismapped())
        APP._export_in_progress = False
        _pump(0.7)
        self.assertFalse(APP._busy_bar.winfo_ismapped())

    def test_editor_scroll_bar_only_when_needed(self):
        APP._view_var.set("editor")
        APP._apply_view()
        sb = [w for w in APP._editor_box.master.winfo_children()
              if isinstance(w, ttk.Scrollbar)][0]
        APP._editor_box.delete("1.0", "end")
        _pump(0.2)
        self.assertFalse(sb.winfo_ismapped())
        APP._editor_box.insert("1.0", "line\n" * 300)
        _pump(0.2)
        self.assertTrue(sb.winfo_ismapped())
        APP._editor_box.delete("1.0", "end")


if __name__ == "__main__":
    unittest.main()
