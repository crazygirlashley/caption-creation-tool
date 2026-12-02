"""Small reusable UI helpers: hover tooltips and placeholder text.

Kept separate from caption_creator.py so the main module stays about the
app itself. Both helpers pick up the current theme's colors when shown, so
they match whichever theme is active.
"""

import tkinter as tk
from tkinter import ttk
from typing import Optional


class Tooltip:
    """Show `text` in a small popup after hovering `widget` for `delay` ms."""

    def __init__(self, widget: tk.Widget, text: str, delay: int = 450) -> None:
        self.widget = widget
        self.text = text
        self.delay = delay
        self._job: Optional[str] = None
        self._tip: Optional[tk.Toplevel] = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _event=None) -> None:
        self._cancel()
        self._job = self.widget.after(self.delay, self._show)

    def _cancel(self) -> None:
        if self._job:
            self.widget.after_cancel(self._job)
            self._job = None

    def _show(self) -> None:
        self._job = None
        if self._tip is not None or not self.text or not self.widget.winfo_viewable():
            return
        x = self.widget.winfo_rootx() + 8
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        tip = tk.Toplevel(self.widget)
        tip.wm_overrideredirect(True)
        tip.wm_geometry(f"+{x}+{y}")
        try:
            tip.attributes("-topmost", True)
        except tk.TclError:
            pass
        style = ttk.Style(self.widget)
        bg = style.lookup("TButton", "background") or "#333333"
        fg = style.lookup("TLabel", "foreground") or "#ffffff"
        border = style.lookup("TButton", "bordercolor") or "#555555"
        frame = tk.Frame(tip, bg=border, padx=1, pady=1)
        frame.pack()
        tk.Label(frame, text=self.text, bg=bg, fg=fg, justify="left", wraplength=320,
                 padx=8, pady=5).pack()
        self._tip = tip

    def _hide(self, _event=None) -> None:
        self._cancel()
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None


def tooltip(widget: tk.Widget, text: str) -> tk.Widget:
    """Attach a tooltip and return the widget (handy inline)."""
    widget._tooltip = Tooltip(widget, text)  # keep a reference
    return widget


class ToggleSwitch(tk.Frame):
    """An on/off switch (pill and knob) with a label, bound to a BooleanVar.
    Click it, or focus it and press Space. Colors come from the ttk theme
    each time it's drawn, so it follows theme switches."""

    W, H = 34, 18

    def __init__(self, master: tk.Widget, text: str, variable: tk.BooleanVar,
                 bg: Optional[str] = None) -> None:
        bg = bg or master.cget("bg")
        super().__init__(master, bg=bg)
        self.var = variable
        self.canvas = tk.Canvas(self, width=self.W, height=self.H, bg=bg,
                                highlightthickness=0, cursor="hand2", takefocus=True)
        self.canvas.pack(side="left")
        self.label = ttk.Label(self, text=text, cursor="hand2")
        self.label.pack(side="left", padx=(5, 0))
        for w in (self.canvas, self.label):
            w.bind("<Button-1>", self._toggle)
        self.canvas.bind("<space>", self._toggle)
        self._trace = variable.trace_add("write", lambda *_: self.draw())
        self.bind("<Destroy>", self._untrace, add="+")
        self.draw()

    def _untrace(self, event) -> None:
        if event.widget is self:
            try:
                self.var.trace_remove("write", self._trace)
            except tk.TclError:
                pass

    def _toggle(self, _event=None) -> str:
        self.var.set(not self.var.get())
        return "break"

    def set_bg(self, bg: str) -> None:
        self.configure(bg=bg)
        self.canvas.configure(bg=bg)
        self.draw()

    def draw(self) -> None:
        c = self.canvas
        try:
            on = bool(self.var.get())
        except tk.TclError:
            on = False
        style = ttk.Style(self)
        on_fill = style.lookup("Accent.TButton", "background") or "#d0459a"
        off_fill = style.lookup("TButton", "bordercolor") or "#888888"
        knob = "#ffffff"
        c.delete("all")
        w, h, r = self.W, self.H, self.H // 2
        fill = on_fill if on else off_fill
        c.create_oval(0, 0, h, h, fill=fill, outline=fill)
        c.create_oval(w - h, 0, w, h, fill=fill, outline=fill)
        c.create_rectangle(r, 0, w - r, h, fill=fill, outline=fill)
        x = w - r if on else r
        c.create_oval(x - r + 3, 3, x + r - 3, h - 3, fill=knob, outline=knob)


class Placeholder:
    """Grey hint text shown over an empty tk.Text (e.g. "Start writing…")."""

    def __init__(self, text_widget: tk.Text, hint: str) -> None:
        self.box = text_widget
        self.label = tk.Label(text_widget, text=hint, justify="left", anchor="nw",
                              cursor="xterm", wraplength=520)
        self.label.bind("<Button-1>", lambda _e: text_widget.focus_set())
        for seq in ("<KeyRelease>", "<FocusIn>", "<FocusOut>", "<<Modified>>"):
            text_widget.bind(seq, lambda _e: self.update(), add="+")
        self.update()

    def update(self) -> None:
        empty = not self.box.get("1.0", "end-1c").strip()
        if empty:
            try:
                bg = self.box.cget("bg")
                fg = ttk.Style(self.box).lookup("Muted.TLabel", "foreground") or "#888888"
            except tk.TclError:
                bg, fg = "#ffffff", "#888888"
            font = self.box.cget("font")
            self.label.configure(bg=bg, fg=fg, font=font)
            padx = int(str(self.box.cget("padx"))) + 2
            pady = int(str(self.box.cget("pady")))
            self.label.place(x=padx, y=pady)
        else:
            self.label.place_forget()


class ScrollFrame(ttk.Frame):
    """A frame whose contents scroll vertically: put widgets in .inner. The
    mouse wheel scrolls it while the pointer is over it (and it isn't over
    a widget that scrolls itself, like a Text or Listbox)."""

    def __init__(self, master, **kw):
        super().__init__(master, **kw)
        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0)
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = ttk.Frame(self.canvas)
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self._on_scroll)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.bar.pack(side="right", fill="y")
        self._bar_shown = True
        self.inner.bind("<Configure>", lambda _e: self.canvas.configure(
            scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(
            self._win, width=e.width))
        self.bind("<Enter>", lambda _e: self.bind_all("<MouseWheel>", self._wheel))
        self.bind("<Leave>", lambda _e: self.unbind_all("<MouseWheel>"))
        self.after_idle(self._match_bg)

    def _on_scroll(self, first, last) -> None:
        """Show the scrollbar only when there's something to scroll."""
        self.bar.set(first, last)
        need = float(first) > 0.0 or float(last) < 1.0
        if need != self._bar_shown:
            self._bar_shown = need
            if need:
                self.bar.pack(side="right", fill="y", before=self.canvas)
            else:
                self.bar.pack_forget()

    def _match_bg(self) -> None:
        try:
            bg = ttk.Style().lookup("TFrame", "background") or self.cget("background")
            self.canvas.configure(bg=bg)
        except tk.TclError:
            pass

    def _wheel(self, e) -> None:
        w = self.winfo_containing(e.x_root, e.y_root)
        if isinstance(w, (tk.Text, tk.Listbox)):
            return
        if self.canvas.yview() != (0.0, 1.0):
            self.canvas.yview_scroll(int(-e.delta / 120), "units")

    def to_top(self) -> None:
        self.canvas.yview_moveto(0)


class AnimatedPreview(tk.Label):
    """A large preview of a picture file that plays GIFs (and animated
    WebP). show(path) decodes off the main thread, at most ~150 frames,
    scaled to fit `box`; playback pauses while the label is hidden, the
    window is minimized or another app is in front. Files PIL can't open
    (an MP4) show `fallback` text instead."""

    MAX_FRAMES = 150

    def __init__(self, master, **kw) -> None:
        kw.setdefault("bd", 0)
        super().__init__(master, **kw)
        self._frames: list = []
        self._i = 0
        self._job: Optional[str] = None
        self._token: object = None

    def stop(self) -> None:
        if self._job:
            self.after_cancel(self._job)
        self._job = None

    def clear(self, text: str = "") -> None:
        self.stop()
        self._token = None
        self._frames = []
        self.config(image="", text=text)

    def show(self, path: Optional[str], box: tuple, empty_text: str = "",
             fallback: str = "No preview for this file", on_ready=None) -> None:
        self.clear("" if path else empty_text)
        if not path:
            return
        token = self._token = object()

        def _decode() -> None:
            from PIL import Image
            frames = []
            try:
                with Image.open(path) as im:
                    n = getattr(im, "n_frames", 1)
                    step = max(1, -(-n // self.MAX_FRAMES))
                    for i in range(0, n, step):
                        im.seek(i)
                        f = im.convert("RGB")
                        f.thumbnail(box)
                        dur = int(im.info.get("duration", 100) or 100)
                        frames.append((f, max(20, dur) * step))
            except Exception:
                frames = frames[:1]
            try:
                self.after(0, lambda: self._ready(token, frames, fallback, on_ready))
            except (RuntimeError, tk.TclError):
                pass                    # window closed meanwhile
        import threading
        threading.Thread(target=_decode, daemon=True).start()

    def _ready(self, token, frames, fallback, on_ready) -> None:
        if token is not self._token or not self.winfo_exists():
            return
        from PIL import ImageTk
        if not frames:
            self.config(image="", text=fallback)
        else:
            self._frames = [(ImageTk.PhotoImage(f), d) for f, d in frames]
            self._i = 0
            self.config(image=self._frames[0][0], text="")
            if len(self._frames) > 1:
                self._job = self.after(self._frames[0][1], self._tick)
        if on_ready:
            on_ready(bool(frames))

    def restart(self) -> None:
        """Resume playing (after the view was hidden)."""
        if len(self._frames) > 1 and not self._job:
            self._job = self.after(self._frames[self._i][1], self._tick)

    def _tick(self) -> None:
        self._job = None
        if len(self._frames) < 2 or not self.winfo_exists() or not self.winfo_ismapped():
            return
        try:
            top = self.winfo_toplevel()
            hidden = top.state() == "iconic" or self.focus_displayof() is None
        except (tk.TclError, KeyError):
            hidden = False
        if hidden:
            self._job = self.after(500, self._tick)
            return
        self._i = (self._i + 1) % len(self._frames)
        photo, dur = self._frames[self._i]
        self.config(image=photo)
        self._job = self.after(dur, self._tick)
