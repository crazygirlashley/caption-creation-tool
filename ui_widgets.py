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


def hover_ring(widget: tk.Widget, hover_color, normal_color, skip=None) -> tk.Widget:
    """Show a soft colored ring (the widget's background around its padding)
    while the mouse is over it. hover_color / normal_color are functions,
    so a theme switch is followed; skip() true leaves the widget alone
    (e.g. while it's the selected one, which has its own look)."""
    def _enter(_e) -> None:
        if not (skip and skip()):
            try:
                widget.configure(bg=hover_color())
            except tk.TclError:
                pass

    def _leave(_e) -> None:
        if not (skip and skip()):
            try:
                widget.configure(bg=normal_color())
            except tk.TclError:
                pass
    widget.bind("<Enter>", _enter, add="+")
    widget.bind("<Leave>", _leave, add="+")
    return widget


def _blend(c1: str, c2: str, t: float, widget: tk.Widget) -> str:
    """Color t of the way from c1 to c2 (any Tk color names)."""
    a = [v / 257 for v in widget.winfo_rgb(c1)]
    b = [v / 257 for v in widget.winfo_rgb(c2)]
    return "#%02x%02x%02x" % tuple(int(x + (y - x) * t) for x, y in zip(a, b))


class Toast:
    """A small note card at the bottom-right of the window ("Saved",
    "Open a picture first") that slides in, stays a few seconds and fades
    out — instead of a message box you have to click away. One at a time:
    a new one replaces the last. Hovering keeps it up."""

    _current = None

    def __init__(self, root: tk.Misc, title: str, text: str = "", *, colors: dict,
                 kind: str = "info", ms: int = 3500, action=None, bottom: int = 34):
        if Toast._current is not None:
            Toast._current.close(fade=False)
        Toast._current = self
        self.root, self.colors, self._job = root, colors, None
        self.bg, self.fg, self.muted = colors["panel"], colors["fg"], colors["muted"]
        stripe = {"warn": colors.get("warn", "#e0a030"), "error": colors.get("error", "#d9534f")
                  }.get(kind, colors["accent"])
        self.frame = tk.Frame(root, bg=colors["border"], bd=0)       # 1px border
        inner = tk.Frame(self.frame, bg=self.bg)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        self._stripe = tk.Frame(inner, bg=stripe, width=4)
        self._stripe.pack(side="left", fill="y")
        body = tk.Frame(inner, bg=self.bg, padx=14, pady=10)
        body.pack(side="left", fill="both", expand=True)
        self._labels = []
        t = tk.Label(body, text=title, bg=self.bg, fg=self.fg, anchor="w", justify="left",
                     font=("Segoe UI", 10, "bold"), wraplength=340)
        t.pack(anchor="w")
        self._labels.append((t, self.fg))
        if text:
            m = tk.Label(body, text=text, bg=self.bg, fg=self.muted, anchor="w",
                         justify="left", font=("Segoe UI", 9), wraplength=340)
            m.pack(anchor="w", pady=(2, 0))
            self._labels.append((m, self.muted))
        if action:
            label, fn = action
            a = tk.Label(body, text=label, bg=self.bg, fg=colors["accent"], cursor="hand2",
                         font=("Segoe UI", 9, "bold"))
            a.pack(anchor="w", pady=(6, 0))
            a.bind("<Button-1>", lambda _e: (fn(), self.close()))
            self._labels.append((a, colors["accent"]))
        close = tk.Label(inner, text="✕", bg=self.bg, fg=self.muted, cursor="hand2",
                         font=("Segoe UI", 9), padx=8)
        close.pack(side="right", anchor="n", pady=6)
        close.bind("<Button-1>", lambda _e: self.close())
        self._labels.append((close, self.muted))
        self._frames = [inner, body]
        self._hover = False
        for w in [self.frame, inner, body] + [l for l, _c in self._labels]:
            w.bind("<Enter>", lambda _e: self._set_hover(True), add="+")
            w.bind("<Leave>", lambda _e: self._set_hover(False), add="+")
        self._bottom, self._ms = bottom, ms
        self._slide(0)

    def _set_hover(self, on: bool) -> None:
        self._hover = on
        if not on and self._job is None and self.frame.winfo_exists():
            self._job = self.root.after(1500, self._start_fade)

    def _slide(self, step: int, steps: int = 7) -> None:
        if not self.frame.winfo_exists():
            return
        t = (step / steps)
        ease = 1 - (1 - t) ** 3
        self.frame.place(in_=self.root, relx=1.0, rely=1.0, anchor="se", x=-16,
                         y=-self._bottom + int(18 * (1 - ease)))
        self.frame.lift()
        if step < steps:
            self.root.after(16, lambda: self._slide(step + 1, steps))
        else:
            self._job = self.root.after(self._ms, self._start_fade)

    def _start_fade(self, step: int = 0, steps: int = 10) -> None:
        self._job = None
        if not self.frame.winfo_exists():
            return
        if self._hover and step == 0:
            return                       # _set_hover restarts the timer on leave
        target = self.root.cget("bg")
        t = step / steps
        try:
            for w in self._frames:
                w.configure(bg=_blend(self.bg, target, t, w))
            for lbl, fg in self._labels:
                lbl.configure(bg=_blend(self.bg, target, t, lbl), fg=_blend(fg, target, t, lbl))
            self.frame.configure(bg=_blend(self.colors["border"], target, t, self.frame))
            self._stripe.configure(bg=_blend(self._stripe.cget("bg"), target, t / 2, self.frame))
        except tk.TclError:
            pass
        if step < steps:
            self._job = self.root.after(30, lambda: self._start_fade(step + 1, steps))
        else:
            self.close(fade=False)

    def close(self, fade: bool = False) -> None:
        if self._job is not None:
            try:
                self.root.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        if Toast._current is self:
            Toast._current = None
        if self.frame.winfo_exists():
            self.frame.destroy()


class BusyBar(tk.Canvas):
    """A slim line with an accent segment gliding along it — "working on
    it" for long jobs. start() / stop(); colors via set_colors()."""

    def __init__(self, master, height: int = 3, **kw):
        super().__init__(master, height=height, highlightthickness=0, bd=0, **kw)
        self._seg = self.create_rectangle(0, 0, 0, height, width=0)
        self._job = None
        self._t = 0.0

    def set_colors(self, track: str, accent: str) -> None:
        self.configure(bg=track)
        self.itemconfigure(self._seg, fill=accent)

    def start(self) -> None:
        if self._job is None:
            self._tick()

    def stop(self) -> None:
        if self._job is not None:
            self.after_cancel(self._job)
            self._job = None

    def _tick(self) -> None:
        w = max(1, self.winfo_width())
        seg = max(60, w // 4)
        self._t = (self._t + 0.012) % 1.0
        # ease in-out across, so it glides rather than ticks
        t = 0.5 - 0.5 * __import__("math").cos(self._t * 2 * __import__("math").pi)
        x = -seg + t * (w + seg)
        self.coords(self._seg, x, 0, x + seg, int(self.cget("height")))
        self._job = self.after(16, self._tick)
