"""The app's pages and widgets, driven in a real (see-through, off-focus)
window: the Start page, Settings pages, notes (toasts), the Write with AI
panel, style undo, the busy bar and the Editor's scroll bar.

One app is built for the whole module (it takes a few seconds); its
settings files point at a temp folder so the tests never touch yours."""
import os
import sys
import tempfile
import time
import tkinter as tk
import unittest
from tkinter import ttk
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai_writer  # noqa: E402
import recent_store  # noqa: E402
import themes  # noqa: E402
import title_archive  # noqa: E402
import used_media  # noqa: E402

APP = ROOT = TMP = None
_PATCHES = []


def _pump(seconds: float = 0.3) -> None:
    """Run the real event loop for a while (worker threads hand results
    back with root.after, which Tk allows only while mainloop runs)."""
    ROOT.after(int(seconds * 1000), ROOT.quit)
    ROOT.mainloop()


def _wait_for(cond, timeout: float = 5.0) -> bool:
    """Run the event loop until cond() is true (or the time runs out)."""
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        _pump(0.1)
    return cond()


def _writer_idle() -> bool:
    st = getattr(APP, "_writer_state", None) or {}
    return st.get("cancel") is None and not st.get("takes_left")


def setUpModule():
    global APP, ROOT, TMP
    TMP = tempfile.TemporaryDirectory()
    for target, name in ((recent_store, "PATH"), (themes, "_SETTINGS_PATH"),
                         (ai_writer, "SETTINGS_PATH"), (ai_writer, "AUTHORS_PATH"),
                         (used_media, "PATH"), (title_archive, "PATH")):
        p = mock.patch.object(target, name,
                              os.path.join(TMP.name, f"{target.__name__}_{name.lower()}"))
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
            APP._ai_last_takes = 1
            APP._view_var.set("builder")
            APP._apply_view()
            APP._open_ai_writer()
            _pump()
            self.assertEqual(APP._view_var.get(), "editor")
            self.assertIs(APP._editor_side_current, APP._ai_win)
            prompt = [w for w in APP._ai_win.winfo_children()[1].winfo_children()
                      if isinstance(w, tk.Text)][0]
            prompt.insert("1.0", "a story")
            APP._writer_api["write"]()     # (a synthetic Ctrl+Enter needs window focus)
            _wait_for(lambda: "upon a pill" in APP._editor_box.get("1.0", "end-1c")
                      and _writer_idle())
            self.assertIn("upon a pill", APP._editor_box.get("1.0", "end-1c"))
            done = [b for b in APP._ai_win.winfo_children()[0].winfo_children()
                    if isinstance(b, ttk.Button)][0]
            done.invoke()
            _pump()
            self.assertIsNone(APP._ai_win)
            self.assertIs(APP._editor_side_current, APP._editor_side)


class TakesAndOneStepTests(unittest.TestCase):
    """Write with AI: several takes to pick from; Caption this picture."""

    def setUp(self):
        self.settings = {"model": "test", "vision_model": "vis",
                         "style": ai_writer.DEFAULT_STYLE}
        self.calls = []

        def fake_stream(prompt, words, settings, cancel, **k):
            self.calls.append((prompt, k.get("picture", "")))
            yield f"Story number {len(self.calls)}."
        s = self.settings
        self.patches = [
            mock.patch.object(type(APP), "_ensure_ai_ready", lambda self_: dict(s)),
            mock.patch.object(ai_writer, "load_settings", lambda: dict(s)),
            mock.patch.object(ai_writer, "stream_story", fake_stream),
            mock.patch.object(ai_writer, "describe_image",
                              lambda *a, **k: "An adult woman in a pink dress."),
        ]
        for p in self.patches:
            p.start()
        APP._load_source(APP._test_pic)
        _pump(0.3)

    def tearDown(self):
        st = getattr(APP, "_writer_state", None) or {}
        st["takes_left"] = 0
        if st.get("cancel") is not None:
            st["cancel"].set()
        _wait_for(_writer_idle)
        APP._ai_last_takes = 1
        if getattr(APP, "_ai_win", None) is not None:
            done = [b for b in APP._ai_win.winfo_children()[0].winfo_children()
                    if isinstance(b, ttk.Button)]
            if done:
                done[0].invoke()
        for p in self.patches:
            p.stop()

    def test_three_takes_then_switch_between_them(self):
        APP._open_ai_writer()
        _pump()
        api = APP._writer_api
        api["prompt_box"].delete("1.0", "end")
        api["prompt_box"].insert("1.0", "a story")
        api["look_var"].set(False)
        combo = [w for w in APP._ai_win.winfo_children()[1].winfo_children()
                 if isinstance(w, ttk.Frame)]
        APP._ai_last_takes = 3
        # the Takes box is on the button row; set its variable through it
        for frame in combo:
            for w in frame.winfo_children():
                if isinstance(w, ttk.Combobox) and w.cget("values") and \
                        tuple(w.cget("values")) == ("1", "2", "3"):
                    w.set("3")
        api["write"]()
        _wait_for(lambda: len(APP._writer_state["takes"]) == 3 and _writer_idle())
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(APP._writer_state["takes"],
                         ["Story number 1.", "Story number 2.", "Story number 3."])
        self.assertEqual(APP._editor_box.get("1.0", "end-1c"), "Story number 3.")

    def test_caption_this_picture_describes_then_writes(self):
        APP._ai_last_takes = 1
        APP._caption_this_picture()
        _wait_for(lambda: bool(self.calls) and _writer_idle())
        self.assertTrue(self.calls)
        prompt, picture = self.calls[-1]
        self.assertEqual(prompt, APP._ONE_STEP_PROMPT)
        self.assertIn("pink dress", picture)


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


class FormatGalleryTests(unittest.TestCase):
    def test_reading_every_format_leaves_the_look_alone(self):
        APP._view_var.set("builder")
        APP._apply_view()
        APP._load_source(APP._test_pic)
        APP._format_var.set("Standard")
        APP._stroke_width_var.set(3)
        APP._safe_refresh()
        _pump(1.0)
        raws = APP._format_raws()
        _pump(0.5)
        self.assertGreaterEqual(len(raws), 5)
        self.assertEqual(APP._format_var.get(), "Standard")
        self.assertEqual(int(APP._stroke_width_var.get()), 3)
        self.assertFalse(APP._vertical_var.get())     # not left on by a vertical format
        names = [n for n, _r in raws]
        layouts = {n: r.get("layout") for n, r in raws}
        for n in names:                    # each read with its own layout
            want = "vertical" if APP._formats[n].get("layout") == "vertical" else None
            if want:
                self.assertEqual(layouts[n], "vertical", n)
            elif APP._formats[n].get("layout") != "overlay":
                self.assertEqual(layouts[n], "horizontal", n)

    def test_gallery_tiles_pick_a_format(self):
        APP._load_source(APP._test_pic)
        APP._format_var.set("Standard")
        APP._show_format_gallery()
        _pump(0.5)
        win = APP._fmt_gallery

        def desc(w):
            return sum(([c] + desc(c) for c in w.winfo_children()), [])
        tiles = [w for w in desc(win) if isinstance(w, tk.Label) and w.cget("cursor") == "hand2"]
        self.assertEqual(len(tiles), len(APP._formats))
        tiles[0].event_generate("<Button-1>")
        _pump(0.3)
        self.assertFalse(win.winfo_exists())
        self.assertEqual(APP._format_var.get(), list(APP._formats)[0])


class BatchTests(unittest.TestCase):
    def test_a_folder_is_captioned_and_saved_as_series_parts(self):
        from PIL import Image
        folder = os.path.join(TMP.name, "batch")
        os.makedirs(folder, exist_ok=True)
        for i in range(3):        # distinct pictures (flat colors share a fingerprint)
            Image.effect_noise((300, 420), 40 + 30 * i).convert("RGB").rotate(
                90 * i).save(os.path.join(folder, f"p{i}.png"))
        out = os.path.join(TMP.name, "batch_out")
        settings = {"model": "m", "vision_model": "v", "style": ai_writer.DEFAULT_STYLE}
        n = {"i": 0}

        def fake_stream(prompt, words, s, cancel, **k):
            n["i"] += 1
            self.assertIn("adult woman", k.get("picture", ""))
            yield f"Caption number {n['i']}."
        with mock.patch.object(ai_writer, "describe_image", lambda *a, **k: "An adult woman."),                 mock.patch.object(ai_writer, "stream_story", fake_stream):
            APP._format_var.set("Standard")
            APP._batch_start({"folder": folder, "out": out, "series": "Test Run", "part": 4,
                              "mode": "ai", "prompt": "p", "length": "Short (~150 words)",
                              "skip_used": True},
                             sorted(os.path.join(folder, f) for f in os.listdir(folder)),
                             settings)
            _wait_for(lambda: APP._batch is None, 60)
        made = sorted(os.listdir(out))
        self.assertEqual(made, ["Test Run Part 4.png", "Test Run Part 4.txt",
                                "Test Run Part 5.png", "Test Run Part 5.txt",
                                "Test Run Part 6.png", "Test Run Part 6.txt"])
        with open(os.path.join(out, "Test Run Part 5.txt"), encoding="utf-8") as fh:
            self.assertEqual(fh.read().strip(), "Caption number 2.")
        # A second run skips the pictures now marked used.
        _wait_for(lambda: False, 1.5)          # used_media is written by a thread
        with mock.patch.object(ai_writer, "describe_image", lambda *a, **k: "An adult woman."),                 mock.patch.object(ai_writer, "stream_story", fake_stream):
            APP._batch_start({"folder": folder, "out": out + "2", "series": "", "part": 1,
                              "mode": "ai", "prompt": "p", "length": "Short (~150 words)",
                              "skip_used": True},
                             sorted(os.path.join(folder, f) for f in os.listdir(folder)),
                             settings)
            _wait_for(lambda: APP._batch is None, 30)
        self.assertEqual(os.listdir(out + "2"), [])
        APP._set_series(None)


class PostingQueueTests(unittest.TestCase):
    def test_time_parsing_and_due_order(self):
        import caption_creator as cc
        self.assertIsNone(cc._parse_post_time("tomorrow"))
        t = cc._parse_post_time("2026-12-24  20:00")
        self.assertEqual(time.strftime("%Y-%m-%d %H:%M", time.localtime(t)), "2026-12-24 20:00")
        q = [{"id": "a", "when": 50, "status": "waiting"},
             {"id": "b", "when": 10, "status": "posted"},
             {"id": "c", "when": 20, "status": "waiting"},
             {"id": "d", "when": 999, "status": "waiting"}]
        self.assertEqual(cc._da_queue_due(q, 100)["id"], "c")
        self.assertIsNone(cc._da_queue_due(q, 5))

    def test_a_due_post_is_uploaded_and_published(self):
        import caption_creator as cc
        import da_client
        qdir = os.path.join(TMP.name, "da_queue")
        f = os.path.join(TMP.name, "post.png")
        from PIL import Image
        Image.new("RGB", (40, 40), "pink").save(f)
        sent = []
        with mock.patch.object(cc, "_DA_QUEUE_DIR", qdir),                 mock.patch.object(da_client, "load_client_id", lambda: "cid"),                 mock.patch.object(da_client, "da_ensure_silent_token", lambda c: "tok"),                 mock.patch.object(da_client, "da_stash_submit",
                                  lambda tok, path, title, **k: sent.append((path, title, k))
                                  or "stack1"),                 mock.patch.object(da_client, "da_stash_publish",
                                  lambda tok, sid, opts: "https://example.invalid/art/1"):
            APP._da_pub_options = {"tags": ["tg", "caption"], "mature": True}
            APP._da_queue_add(f, "Queued one", "desc", time.time() - 5)
            q = APP._da_queue()
            self.assertEqual([x["status"] for x in q], ["waiting"])
            self.assertTrue(q[0]["file"].startswith(qdir))
            APP._da_queue_window()
            _pump(0.2)
            self.assertEqual(len(APP._da_queue_win.winfo_children()[0].winfo_children()[1]
                                 .get_children()), 1)
            APP._da_queue_post(q[0]["id"])
            _wait_for(lambda: APP._da_queue()[0]["status"] == "posted", 10)
        item = APP._da_queue()[0]
        self.assertEqual(item["url"], "https://example.invalid/art/1")
        self.assertEqual(sent[0][1], "Queued one")
        self.assertEqual(sent[0][2]["tags"], ["tg", "caption"])
        self.assertFalse(os.path.exists(item["file"]))
        APP._da_queue_win.destroy()
        recent_store.set_setting("da_queue", [])


class BusyBarAndScrollTests(unittest.TestCase):
    def test_busy_bar_follows_long_jobs(self):
        APP._export_in_progress = True
        _wait_for(lambda: APP._busy_bar.winfo_ismapped(), 3)
        self.assertTrue(APP._busy_bar.winfo_ismapped(), (APP._busy_on, APP._is_busy(), APP._busy_bar.place_info(), APP._toolbar.winfo_ismapped()))
        APP._export_in_progress = False
        _wait_for(lambda: not APP._busy_bar.winfo_ismapped(), 3)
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
