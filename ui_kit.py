"""Look and feel of the DeskView laptop app, matching the phone app.

The colours are the phone app's "Midnight" (dark) and "Light" palettes
(DeskView-Flutter / lib/app_theme.dart) and the display font is the same
Bebas Neue. Everything the screens need lives here:

  palette(theme)        the colours for "dark" or "light"
  init_fonts(root)      loads Bebas Neue (falls back to Segoe UI Semibold)
  apply_theme(root)     window background plus the ttk styles (table, scrollbar, drop-downs)
  Panel                 a rounded card; put children in panel.body
  RoundButton           primary / secondary / danger / ghost / link buttons
  RoundEntry            a rounded text field (optionally with a Show/Hide toggle)
  Switch                an on/off switch bound to a tk.BooleanVar
  TabView               underlined text tabs with one page per tab
  Pulse                 the heartbeat line from the app icon
  load_logo(size)       the app icon as an image for a tk.Label
"""

import ctypes
import os
import re
import sys
import time
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

from PIL import Image, ImageTk

ICON_NAME = "deskview.ico"
FONT_FILE = os.path.join("assets", "BebasNeue-Regular.ttf")

BODY = "Segoe UI"
MONO = "Consolas"
DISPLAY = "Bebas Neue"


def resource_path(name):
    """A bundled file: next to app.py when running from source, or inside the
    packaged app (PyInstaller unpacks data files to sys._MEIPASS)."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, name)


# ---------- colours ----------

def blend(a, b, t):
    """Mixes two #rrggbb colours: t=0 gives a, t=1 gives b."""
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(ca, cb))


PALETTES = {
    # The phone app's themes (DeskView-Flutter / lib/app_theme.dart)
    "midnight": dict(background="#181D27", panel="#1F2633", line="#303949", text="#E9EDF4",
                     muted="#8C97AA", accent="#7AA7F7", good="#63D3A0", warn="#F2B544",
                     bad="#F26B66", series1="#F2B544", series2="#6FA8FF"),
    "ocean": dict(background="#0B2230", panel="#102D3F", line="#1D4358", text="#E4F4F8",
                  muted="#88AEBD", accent="#3CC8E0", good="#4FDBB5", warn="#FFC65C",
                  bad="#FF7B72", series1="#3CC8E0", series2="#A7B8FF"),
    "forest": dict(background="#131F19", panel="#1A2A21", line="#2B3F32", text="#E8F1E9",
                   muted="#93AB9A", accent="#86CF8E", good="#86CF8E", warn="#E3BC5B",
                   bad="#EE7B66", series1="#D9C76A", series2="#6CC5B0"),
    "plum": dict(background="#221A2C", panel="#2C2139", line="#42334F", text="#F2EAF6",
                 muted="#AC99BA", accent="#C795F2", good="#75D6B0", warn="#F4B862",
                 bad="#FF7A8E", series1="#F29BC4", series2="#A9A0FF"),
    "graphite": dict(background="#191A1C", panel="#222427", line="#35383C", text="#ECEDEE",
                     muted="#999DA3", accent="#C9CED6", good="#8CC7A1", warn="#DDB46A",
                     bad="#E5807A", series1="#D5D8DD", series2="#82A6C9"),
    "light": dict(background="#F3F5F8", panel="#FFFFFF", line="#DDE2EA", text="#17202E",
                  muted="#5A6678", accent="#2F62C9", good="#137A50", warn="#9A6200",
                  bad="#C2352F", series1="#B26A00", series2="#2F62C9"),
}
THEMES = ["auto", "midnight", "ocean", "forest", "plum", "graphite", "light"]
THEME_TITLES = {"auto": "Auto", "midnight": "Midnight", "ocean": "Ocean", "forest": "Forest",
                "plum": "Plum", "graphite": "Graphite", "light": "Light"}


def palette(name):
    """The colours of a theme ("auto" is resolved by the app before it gets here)."""
    name = {"dark": "midnight"}.get(name, name)
    p = dict(PALETTES[name])
    p["dark"] = name != "light"
    p["on_accent"] = p["background"] if p["dark"] else "#FFFFFF"
    # names the older code (and the forms) already use
    p.update(ok=p["good"], track=p["line"], box_bg=p["panel"], box_fg=p["text"])
    p["hover"] = blend(p["panel"], p["line"], 0.55)
    p["accent_hover"] = blend(p["accent"], "#ffffff", 0.14)
    p["selected"] = blend(p["panel"], p["accent"], 0.22)
    return p


# ---------- motion ----------

MOTION = True  # switched off by "Reduce motion" in Settings


def set_motion(on):
    global MOTION
    MOTION = bool(on)


def ease_out(t):
    return 1 - (1 - t) ** 3


def tween(widget, ms, step, done=None, easing=ease_out):
    """Calls step(v) with v going from 0 to 1 over ms milliseconds, eased.
    With Reduce motion on, it jumps straight to the end."""
    if not MOTION or ms <= 0:
        try:
            step(1.0)
            if done:
                done()
        except tk.TclError:
            pass
        return
    start = time.perf_counter()

    def frame():
        try:
            if not widget.winfo_exists():
                return
            t = min(1.0, (time.perf_counter() - start) * 1000 / ms)
            step(easing(t))
            if t < 1.0:
                widget.after(16, frame)
            elif done:
                done()
        except tk.TclError:
            pass  # the widget was destroyed mid-animation

    frame()


# ---------- fonts ----------

def init_fonts(root):
    """Loads Bebas Neue for this process only. Call once, after Tk() exists."""
    global DISPLAY
    path = resource_path(FONT_FILE)
    if sys.platform == "win32" and os.path.exists(path):
        try:
            ctypes.windll.gdi32.AddFontResourceExW(path, 0x10, 0)  # FR_PRIVATE
        except Exception:
            pass
    try:
        if "Bebas Neue" not in tkfont.families(root):
            DISPLAY = "Segoe UI Semibold"
    except Exception:
        DISPLAY = "Segoe UI Semibold"


def display(size):
    return (DISPLAY, size)


def body(size=10, weight="normal"):
    return (BODY, size, weight)


def load_logo(size):
    """The app icon, sized for a tk.Label(image=...). Keep a reference to it."""
    try:
        ico = Image.open(resource_path(ICON_NAME))
        img = ico.ico.getimage(max(ico.ico.sizes())).convert("RGBA")
        return ImageTk.PhotoImage(img.resize((size, size), Image.LANCZOS))
    except Exception:
        return ImageTk.PhotoImage(Image.new("RGBA", (size, size), (0, 0, 0, 0)))


# ---------- drawing helpers ----------

def _rounded(canvas, x1, y1, x2, y2, r, **kw):
    r = max(0, min(r, (x2 - x1) // 2, (y2 - y1) // 2))
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, **kw)


def _box(canvas, w, h, radius, fill, border=None, tag="bg"):
    """A rounded rectangle with an optional 1px border."""
    if border:
        _rounded(canvas, 0, 0, w - 1, h - 1, radius, fill=border, outline="", tags=tag)
        _rounded(canvas, 1, 1, w - 2, h - 2, radius - 1, fill=fill, outline="", tags=tag)
    else:
        _rounded(canvas, 0, 0, w - 1, h - 1, radius, fill=fill, outline="", tags=tag)


def label(parent, text="", size=10, weight="normal", fg=None, **kw):
    """A tk.Label that takes its background from the parent."""
    kw.setdefault("bg", parent.cget("bg"))
    return tk.Label(parent, text=text, font=(BODY, size, weight), fg=fg or "#000000", **kw)


# ---------- theme for the ttk widgets (table, scrollbar, drop-downs) ----------

def apply_theme(root, pal):
    style = ttk.Style(root)
    style.theme_use("clam")
    root.configure(bg=pal["background"])
    style.configure(".", background=pal["panel"], foreground=pal["text"],
                    font=(BODY, 10), borderwidth=0, focuscolor=pal["panel"])

    style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    style.configure("Treeview", background=pal["panel"], fieldbackground=pal["panel"],
                    foreground=pal["text"], rowheight=36, borderwidth=0, relief="flat",
                    font=(BODY, 10))
    style.configure("Treeview.Heading", background=pal["panel"], foreground=pal["muted"],
                    relief="flat", borderwidth=0, font=(BODY, 9), padding=(8, 8))
    style.map("Treeview", background=[("selected", pal["selected"])],
              foreground=[("selected", pal["text"])])
    style.map("Treeview.Heading", background=[("active", pal["panel"])],
              foreground=[("active", pal["text"])])

    style.layout("Slim.Vertical.TScrollbar", [
        ("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
            ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
    style.configure("Slim.Vertical.TScrollbar", background=pal["line"],
                    troughcolor=pal["panel"], bordercolor=pal["panel"],
                    lightcolor=pal["line"], darkcolor=pal["line"], width=8)
    style.map("Slim.Vertical.TScrollbar", background=[("active", pal["muted"])])

    style.configure("TCombobox", fieldbackground=pal["background"], background=pal["panel"],
                    foreground=pal["text"], arrowcolor=pal["muted"], bordercolor=pal["line"],
                    lightcolor=pal["line"], darkcolor=pal["line"], padding=6,
                    selectbackground=pal["background"], selectforeground=pal["text"])
    style.map("TCombobox",
              fieldbackground=[("readonly", pal["background"])],
              foreground=[("readonly", pal["text"])],
              selectbackground=[("readonly", pal["background"])],
              selectforeground=[("readonly", pal["text"])],
              bordercolor=[("focus", pal["accent"])],
              arrowcolor=[("hover", pal["text"])])
    root.option_add("*TCombobox*Listbox.background", pal["panel"])
    root.option_add("*TCombobox*Listbox.foreground", pal["text"])
    root.option_add("*TCombobox*Listbox.selectBackground", pal["accent"])
    root.option_add("*TCombobox*Listbox.selectForeground", pal["on_accent"])
    root.option_add("*TCombobox*Listbox.font", (BODY, 10))
    root.option_add("*TCombobox*Listbox.borderWidth", 0)


# ---------- Panel ----------

class Panel(tk.Frame):
    """A rounded card with a thin border. Put your widgets in panel.body.

    By default the card is as big as what it holds. With expand=True, pack it
    with fill="both", expand=True and it fills the space it is given.
    width= sets a minimum width in pixels."""

    def __init__(self, parent, pal, pad=18, radius=12, expand=False, width=None, fill=None):
        super().__init__(parent, bg=parent.cget("bg"))
        self.pal, self.radius = pal, radius
        self.fill = fill or pal["panel"]
        self._back = tk.Canvas(self, bg=parent.cget("bg"), highlightthickness=0, bd=0)
        self._back.place(x=0, y=0, relwidth=1, relheight=1)
        self.body = tk.Frame(self, bg=self.fill)
        self.body.pack(fill="both", expand=True, padx=pad, pady=pad)
        if width:  # a thin spacer makes the card at least this wide
            tk.Frame(self.body, width=width - 2 * pad, height=0, bg=self.fill).pack()
        self._back.bind("<Configure>", self._resized)

    def _resized(self, e):
        self._back.delete("bg")
        _box(self._back, e.width, e.height, self.radius, self.fill, self.pal["line"])
        self._back.tag_lower("bg")


# ---------- RoundButton ----------

class RoundButton(tk.Canvas):
    """kind: "primary" (filled), "secondary" (outlined), "danger" (outlined, red),
    "ghost" (text only, fills on hover) or "link" (accent text)."""

    def __init__(self, parent, pal, text, command=None, kind="secondary",
                 surface=None, height=38, padx=18, width=None, size=10, state="normal"):
        self.surface = surface or pal["panel"]
        super().__init__(parent, bg=self.surface, highlightthickness=0, bd=0,
                         height=height, takefocus=1)
        self.pal, self.kind, self.padx = pal, kind, padx
        self._text, self._command, self._state = text, command, state
        self._fixed_width = width
        self._font = tkfont.Font(family=BODY, size=size,
                                 weight="bold" if kind == "primary" else "normal")
        self._hover = self._focus = self._pressed = False
        self.bind("<Enter>", lambda e: self._set(hover=True))
        self.bind("<Leave>", lambda e: self._set(hover=False, pressed=False))
        self.bind("<ButtonPress-1>", lambda e: self._set(pressed=True))
        self.bind("<ButtonRelease-1>", self._released)
        self.bind("<FocusIn>", lambda e: self._set(focus=True))
        self.bind("<FocusOut>", lambda e: self._set(focus=False))
        self.bind("<Return>", lambda e: self._invoke())
        self.bind("<space>", lambda e: self._invoke())
        self.bind("<Configure>", lambda e: self._draw())
        self._fit()

    # configure(text=..., state=..., command=...) works like on a ttk.Button
    def configure(self, cnf=None, **kw):
        changed = False
        for key in ("text", "state", "command"):
            if key in kw:
                setattr(self, "_" + key, kw.pop(key))
                changed = True
        if changed:
            self._fit()
        if kw or cnf:
            return super().configure(cnf, **kw)
        return super().configure() if not changed else None

    config = configure

    def _fit(self):
        if self._fixed_width is None:
            super().configure(width=self._font.measure(self._text) + 2 * self.padx)
        super().configure(cursor="hand2" if self._state == "normal" else "arrow")
        self._draw()

    def _set(self, hover=None, pressed=None, focus=None):
        if hover is not None:
            self._hover = hover
        if pressed is not None:
            self._pressed = pressed
        if focus is not None:
            self._focus = focus
        self._draw()

    def _released(self, e):
        was_pressed = self._pressed
        self._set(pressed=False)
        if was_pressed and 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height():
            self._invoke()

    def _invoke(self):
        if self._state == "normal" and self._command:
            self._command()

    def _colours(self):
        p, s = self.pal, self.surface
        on = self._state == "normal"
        hot = on and (self._hover or self._pressed)
        quiet = blend(p["muted"], s, 0.45)
        if self.kind == "primary":
            if not on:
                return dict(fill=p["line"], border=None, text=quiet)
            return dict(fill=p["accent_hover"] if hot else p["accent"], border=None,
                        text=p["on_accent"])
        if self.kind == "danger":
            if not on:
                return dict(fill=s, border=p["line"], text=quiet)
            return dict(fill=blend(s, p["bad"], 0.14) if hot else s,
                        border=blend(p["line"], p["bad"], 0.7), text=p["bad"])
        if self.kind == "ghost":
            return dict(fill=blend(s, p["line"], 0.6) if hot else s, border=None,
                        text=quiet if not on else (p["text"] if hot else p["muted"]))
        if self.kind == "link":
            return dict(fill=s, border=None, text=quiet if not on else p["accent"],
                        underline=hot)
        return dict(fill=blend(s, p["line"], 0.5) if hot else s,
                    border=p["line"] if on else blend(p["line"], s, 0.4),
                    text=p["text"] if on else quiet)

    def _draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4:
            w = int(float(self.cget("width")))
        self.delete("all")
        c = self._colours()
        if self._focus and self._state == "normal":
            _box(self, w, h, 9, c["fill"], self.pal["accent"], tag="shape")
            _rounded(self, 2, 2, w - 3, h - 3, 7, fill=c["fill"], outline="", tags="shape")
        elif c["fill"] != self.surface or c["border"]:
            _box(self, w, h, 9, c["fill"], c["border"], tag="shape")
        item = self.create_text(w / 2, h / 2, text=self._text, font=self._font, fill=c["text"])
        if c.get("underline"):
            x1, y1, x2, y2 = self.bbox(item)
            self.create_line(x1, y2, x2, y2, fill=c["text"])


# ---------- RoundEntry ----------

class RoundEntry(tk.Canvas):
    """A rounded text field. The real tk.Entry is .entry (bind keys on that).
    reveal=True adds a Show/Hide toggle, for passwords."""

    def __init__(self, parent, pal, textvariable=None, surface=None, height=42,
                 reveal=False, hide_char="\u2022"):
        self.pal = pal
        self.surface = surface or pal["panel"]
        self.fill = pal["background"]
        super().__init__(parent, bg=self.surface, highlightthickness=0, bd=0, height=height)
        self._focus = False
        self._hide_char = hide_char
        self.entry = tk.Entry(
            self, textvariable=textvariable, bd=0, relief="flat", highlightthickness=0,
            bg=self.fill, fg=pal["text"], insertbackground=pal["text"],
            selectbackground=pal["accent"], selectforeground=pal["on_accent"],
            disabledbackground=self.fill, font=(BODY, 11), show=hide_char if reveal else "")
        self._entry_win = self.create_window(14, height // 2, anchor="w", window=self.entry)
        self._toggle = None
        if reveal:
            self._toggle = tk.Label(self, text="Show", fg=pal["muted"], bg=self.fill,
                                    font=(BODY, 9), cursor="hand2")
            self._toggle_win = self.create_window(0, height // 2, anchor="e",
                                                  window=self._toggle)
            self._toggle.bind("<Button-1>", lambda e: self._flip())
        self.entry.bind("<FocusIn>", lambda e: self._set_focus(True), add="+")
        self.entry.bind("<FocusOut>", lambda e: self._set_focus(False), add="+")
        self.bind("<Button-1>", lambda e: self.entry.focus_set())
        self.bind("<Configure>", self._resized)

    def focus_set(self):
        self.entry.focus_set()

    def _flip(self):
        revealed = self.entry.cget("show") == ""
        self.entry.configure(show=self._hide_char if revealed else "")
        self._toggle.configure(text="Show" if revealed else "Hide")

    def reset_reveal(self):
        if self._toggle is not None:
            self.entry.configure(show=self._hide_char)
            self._toggle.configure(text="Show")

    def _set_focus(self, value):
        self._focus = value
        self._resized()

    def _resized(self, _e=None):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4:
            return
        self.delete("bg")
        _box(self, w, h, 10, self.fill, self.pal["accent"] if self._focus else self.pal["line"])
        self.tag_lower("bg")
        right = 14
        if self._toggle is not None:
            self.coords(self._toggle_win, w - 12, h // 2)
            right = 14 + self._toggle.winfo_reqwidth() + 8
        self.coords(self._entry_win, 14, h // 2)
        self.itemconfigure(self._entry_win, width=max(10, w - 14 - right))


# ---------- Switch ----------

class Switch(tk.Canvas):
    """An on/off switch for a tk.BooleanVar. command() runs after the user flips it."""

    W, H = 44, 24

    def __init__(self, parent, pal, variable, command=None, enabled=True):
        super().__init__(parent, bg=parent.cget("bg"), highlightthickness=0, bd=0,
                         width=self.W, height=self.H, takefocus=1)
        self.pal, self.var, self.command, self.enabled = pal, variable, command, enabled
        self._focus = False
        self.bind("<Button-1>", lambda e: self.flip())
        self.bind("<space>", lambda e: self.flip())
        self.bind("<FocusIn>", lambda e: self._focus_changed(True))
        self.bind("<FocusOut>", lambda e: self._focus_changed(False))
        variable.trace_add("write", lambda *a: self._draw())
        self.set_enabled(enabled)

    def set_enabled(self, enabled):
        self.enabled = enabled
        self.configure(cursor="hand2" if enabled else "arrow")
        self._draw()

    def flip(self):
        if not self.enabled:
            return
        self.var.set(not self.var.get())
        if self.command:
            self.command()

    def _focus_changed(self, value):
        self._focus = value
        self._draw()

    def _draw(self):
        p, on = self.pal, bool(self.var.get())
        bg = self.cget("bg")
        self.delete("all")
        if on:
            track = p["accent"] if self.enabled else blend(p["accent"], bg, 0.6)
            knob = p["on_accent"]
        else:
            track = p["line"] if self.enabled else blend(p["line"], bg, 0.5)
            knob = p["muted"] if self.enabled else blend(p["muted"], bg, 0.5)
        if self._focus:
            _rounded(self, 0, 0, self.W - 1, self.H - 1, 12, fill=p["accent"], outline="")
            _rounded(self, 2, 2, self.W - 3, self.H - 3, 10, fill=track, outline="")
        else:
            _rounded(self, 0, 0, self.W - 1, self.H - 1, 12, fill=track, outline="")
        x = self.W - 13 if on else 13
        self.create_oval(x - 8, self.H / 2 - 8, x + 8, self.H / 2 + 8, fill=knob, outline="")


# ---------- TabView ----------

class TabView(tk.Frame):
    """Text tabs with an underline that slides to the selected tab.
    Fill tabview.pages[i] with the content of tab i."""

    def __init__(self, parent, pal, labels, on_change=None):
        bg = pal["background"]
        super().__init__(parent, bg=bg)
        self.pal, self.on_change = pal, on_change
        self.selected = -1
        self.count = len(labels)
        self._x = 0.0
        bar = tk.Frame(self, bg=bg)
        bar.pack(fill="x")
        self.track = tk.Frame(self, height=2, bg=pal["line"])
        self.track.pack(fill="x")
        self.marker = tk.Frame(self.track, bg=pal["accent"])
        self.marker.place(x=0, y=0, width=10, height=2)
        holder = tk.Frame(self, bg=bg)
        holder.pack(fill="both", expand=True, pady=(14, 0))
        self.pages, self._labels = [], []
        for i, text in enumerate(labels):
            bar.columnconfigure(i, weight=1, uniform="tab")
            name = tk.Label(bar, text=text, bg=bg, fg=pal["muted"], font=body(10),
                            pady=10, cursor="hand2")
            name.grid(row=0, column=i, sticky="ew")
            name.bind("<Button-1>", lambda e, n=i: self.select(n))
            name.bind("<Enter>", lambda e, n=i: self._hover(n, True))
            name.bind("<Leave>", lambda e, n=i: self._hover(n, False))
            self._labels.append(name)
            self.pages.append(tk.Frame(holder, bg=bg))
        self.track.bind("<Configure>", lambda e: self._place(self.selected * self._cell()))
        self.select(0)

    def _cell(self):
        width = self.track.winfo_width()
        return width / self.count if width > 1 else 0

    def _place(self, x):
        self._x = x
        self.marker.place_configure(x=round(x), width=max(1, round(self._cell())))

    def _hover(self, index, on):
        if index != self.selected:
            self._labels[index].configure(fg=self.pal["text"] if on else self.pal["muted"])

    def select(self, index):
        if index == self.selected:
            return
        first = self.selected == -1
        self.selected = index
        for i, page in enumerate(self.pages):
            on = i == index
            if on:
                page.pack(fill="both", expand=True)
            else:
                page.pack_forget()
            self._labels[i].configure(fg=self.pal["text"] if on else self.pal["muted"],
                                      font=body(10, "bold" if on else "normal"))
        start, end = self._x, index * self._cell()
        if first or self._cell() == 0:
            self._place(end)
        else:
            tween(self, 240, lambda t: self._place(start + (end - start) * t))
        if self.on_change:
            self.on_change(index)


# ---------- Pulse (the line from the app icon) ----------

class Pulse(tk.Canvas):
    """The heartbeat line from the icon. Flat and grey when off; it draws itself
    in green when switched on."""

    POINTS = [(318, 470), (414, 470), (458, 372), (522, 566), (580, 416), (618, 470), (706, 470)]

    def __init__(self, parent, pal, width=190, height=70):
        super().__init__(parent, bg=parent.cget("bg"), highlightthickness=0, bd=0,
                         width=width, height=height)
        self.pal = pal
        self.active = False
        self._token = 0
        xs = [x for x, _ in self.POINTS]
        ys = [y for _, y in self.POINTS]
        span_x, span_y = max(xs) - min(xs), max(ys) - min(ys)
        scale = min((width - 12) / span_x, (height - 12) / span_y)
        ox = (width - span_x * scale) / 2 - min(xs) * scale
        oy = (height - span_y * scale) / 2 - min(ys) * scale
        self.pts = [(x * scale + ox, y * scale + oy) for x, y in self.POINTS]
        self._draw(len(self.pts) - 1.0)

    def _partial(self, progress):
        whole = int(progress)
        pts = self.pts[:whole + 1]
        if whole < len(self.pts) - 1:
            (x1, y1), (x2, y2) = self.pts[whole], self.pts[whole + 1]
            t = progress - whole
            pts = pts + [(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t)]
        return pts

    def _draw(self, progress):
        self.delete("all")
        pts = self._partial(progress)
        if len(pts) < 2:
            return
        flat = [c for point in pts for c in point]
        bg = self.cget("bg")
        if self.active:
            self.create_line(*flat, fill=blend(bg, self.pal["good"], 0.2), width=10,
                             capstyle="round", joinstyle="round")
        colour = self.pal["good"] if self.active else blend(self.pal["muted"], bg, 0.45)
        self.create_line(*flat, fill=colour, width=4, capstyle="round", joinstyle="round")

    def set_active(self, active):
        if active == self.active:
            return
        self.active = active
        self._token += 1
        token, last = self._token, len(self.pts) - 1.0
        if not active:
            self._draw(last)
            return
        tween(self, 700, lambda v: token == self._token and self._draw(v * last))


# ---------- Avatar ----------

def initials(name):
    parts = [p for p in re.split(r"[\s@._-]+", (name or "").strip()) if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:1].upper()
    return (parts[0][0] + parts[-1][0]).upper()


class Avatar(tk.Canvas):
    """A round badge with the person's initials."""

    def __init__(self, parent, pal, name="", size=38, surface=None):
        super().__init__(parent, bg=surface or parent.cget("bg"), width=size, height=size,
                         highlightthickness=0, bd=0)
        self.pal, self.size, self.name = pal, size, name
        self._draw()

    def set_name(self, name):
        if name != self.name:
            self.name = name
            self._draw()

    def _draw(self):
        s, p = self.size, self.pal
        self.delete("all")
        self.create_oval(1, 1, s - 2, s - 2, fill=blend(p["panel"], p["accent"], 0.28),
                         outline=blend(p["panel"], p["accent"], 0.55))
        self.create_text(s / 2, s / 2 + 1, text=initials(self.name),
                         font=display(int(s * 0.46)), fill=p["accent"])


# ---------- Chip ----------

class Chip(tk.Canvas):
    """A small rounded label: kind is good, warn, bad, accent or muted."""

    def __init__(self, parent, pal, text, kind="muted", surface=None, size=9):
        self.pal, self.kind, self.text = pal, kind, text
        self.surface = surface or parent.cget("bg")
        self._font = tkfont.Font(family=BODY, size=size, weight="bold")
        super().__init__(parent, bg=self.surface, highlightthickness=0, bd=0, height=24)
        self.configure(width=self._font.measure(text) + 22)
        self._draw()

    def set_surface(self, colour):
        self.surface = colour
        super().configure(bg=colour)
        self._draw()

    def _draw(self):
        colour = self.pal[self.kind]
        w = int(float(self.cget("width")))
        self.delete("all")
        _rounded(self, 0, 0, w - 1, 23, 12, fill=blend(self.surface, colour, 0.18), outline="")
        self.create_text(w / 2, 12, text=self.text, font=self._font, fill=colour)


# ---------- Ring (a gauge that sweeps to its value) ----------

class Ring(tk.Canvas):
    def __init__(self, parent, pal, size=84, thickness=9, surface=None):
        super().__init__(parent, bg=surface or parent.cget("bg"), width=size, height=size,
                         highlightthickness=0, bd=0)
        self.pal, self.size, self.thickness = pal, size, thickness
        self.value = 0.0
        self._token = 0
        self._draw(0.0)

    def set_value(self, target):
        target = max(0.0, min(100.0, float(target)))
        start = self.value
        self._token += 1
        token = self._token

        def step(t):
            if token == self._token:
                self.value = start + (target - start) * t
                self._draw(self.value)

        tween(self, 650, step)

    def _draw(self, v):
        p, s, t = self.pal, self.size, self.thickness
        pad = t / 2 + 2
        self.delete("all")
        self.create_oval(pad, pad, s - pad, s - pad, outline=p["line"], width=t)
        if v > 0.3:
            colour = p["good"] if v < 60 else p["warn"] if v < 85 else p["bad"]
            self.create_arc(pad, pad, s - pad, s - pad, start=90,
                            extent=-min(359.9, 3.6 * v), style="arc", outline=colour, width=t)
        self.create_text(s / 2, s / 2 + 1, text=f"{round(v)}%", font=display(max(10, int(s * 0.23))),
                         fill=p["text"])


# ---------- Spark (a live line chart) ----------

class Spark(tk.Canvas):
    """A scrolling line chart with one or two series. colors are palette keys."""

    def __init__(self, parent, pal, colors, height=64, history=60, surface=None):
        super().__init__(parent, bg=surface or parent.cget("bg"), height=height,
                         highlightthickness=0, bd=0)
        self.pal, self.colors, self.history = pal, colors, history
        self.series = [[] for _ in colors]
        self.bind("<Configure>", lambda e: self._draw())

    def push(self, *values):
        for data, value in zip(self.series, values):
            data.append(max(0.0, float(value)))
            del data[:-self.history]
        self._draw()

    def _draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10:
            return
        bg = self.cget("bg")
        self.delete("all")
        top = max(1.0, *(max(data, default=0.0) for data in self.series))
        self.create_line(0, h - 1, w, h - 1, fill=self.pal["line"])
        for data, key in zip(self.series, self.colors):
            if len(data) < 2:
                continue
            colour = self.pal[key]
            pts = []
            for i, v in enumerate(data):
                x = w * (self.history - len(data) + i) / (self.history - 1)
                pts += [x, 4 + (h - 8) * (1 - v / top)]
            self.create_polygon(pts[0], h - 1, *pts, pts[-2], h - 1,
                                fill=blend(bg, colour, 0.14), outline="")
            self.create_line(*pts, fill=colour, width=2, joinstyle="round", capstyle="round")


# ---------- Skeleton (a shimmering placeholder while something loads) ----------

class Skeleton(tk.Canvas):
    def __init__(self, parent, pal, width, height, radius=6):
        super().__init__(parent, bg=parent.cget("bg"), width=width, height=height,
                         highlightthickness=0, bd=0)
        self.pal, self.w, self.h, self.radius = pal, width, height, radius
        self.phase = 0.0
        self._tick()

    def _draw(self):
        bg = self.cget("bg")
        base = blend(bg, self.pal["line"], 0.9)
        self.delete("all")
        _rounded(self, 0, 0, self.w - 1, self.h - 1, self.radius, fill=base, outline="")
        band = max(30, self.w // 3)
        x = self.phase * (self.w + band) - band
        x1, x2 = max(1, x), min(self.w - 2, x + band)
        if x2 > x1:
            self.create_rectangle(x1, 1, x2, self.h - 2, fill=blend(base, self.pal["muted"], 0.18),
                                  outline="")

    def _tick(self):
        try:
            if not self.winfo_exists():
                return
            if MOTION and self.winfo_ismapped():
                self.phase = (self.phase + 0.026) % 1.0
            self._draw()
            self.after(33 if MOTION else 400, self._tick)
        except tk.TclError:
            pass


# ---------- DeviceList (rows with status, chips and selection) ----------

def _descendants(widget):
    out = [widget]
    for child in widget.winfo_children():
        out += _descendants(child)
    return out


class _DeviceRow(tk.Frame):
    def __init__(self, owner, data):
        pal = owner.pal
        super().__init__(owner.inner, bg=pal["panel"], cursor="hand2")
        self.owner, self.id, self.data = owner, data["id"], data
        self.selected = self.hover = False
        self.columnconfigure(1, weight=1)
        panel = pal["panel"]

        self.dot = tk.Canvas(self, width=16, height=16, bg=panel, highlightthickness=0, bd=0)
        self.dot.grid(row=0, column=0, rowspan=2, padx=(12, 12), pady=12)

        title = tk.Frame(self, bg=panel)
        title.grid(row=0, column=1, sticky="sw", pady=(11, 0))
        tk.Label(title, text=data["name"], bg=panel, font=body(10, "bold"), anchor="w",
                 fg=pal["accent"] if data["mine"] else pal["text"]).pack(side="left")
        if data["mine"]:
            Chip(title, pal, "This laptop", "accent", surface=panel, size=8).pack(
                side="left", padx=(8, 0))
        tk.Label(self, text="Online" if data["online"] else "Offline", bg=panel,
                 font=body(9), anchor="w",
                 fg=pal["good"] if data["online"] else pal["muted"]
                 ).grid(row=1, column=1, sticky="nw", pady=(0, 11))
        Chip(self, pal, "Access on" if data["access"] else "Access off",
             "good" if data["access"] else "muted", surface=panel).grid(
            row=0, column=2, rowspan=2, padx=(8, 14))

        self.bar = tk.Frame(self, bg=panel)
        self.bar.place(x=0, rely=0.22, relheight=0.56, width=3)
        for w in _descendants(self):
            w.bind("<Button-1>", lambda e: owner.select(self.id), add="+")
            w.bind("<Enter>", lambda e: self._set_hover(True), add="+")
            w.bind("<Leave>", lambda e: self.after_idle(self._check_hover), add="+")
        self.paint()

    def _check_hover(self):
        try:
            under = self.winfo_containing(*self.winfo_pointerxy())
            self._set_hover(under is not None and str(under).startswith(str(self)))
        except (tk.TclError, KeyError):
            pass

    def _set_hover(self, value):
        if value != self.hover:
            self.hover = value
            self.paint()

    def paint(self):
        pal = self.owner.pal
        colour = (pal["selected"] if self.selected
                  else pal["hover"] if self.hover else pal["panel"])
        for w in _descendants(self):
            if w is self.bar:
                w.configure(bg=pal["accent"] if self.selected else colour)
            elif isinstance(w, Chip):
                w.set_surface(colour)
            else:
                w.configure(bg=colour)
        self.dot.delete("all")
        if self.data["online"]:
            self.dot.create_oval(0, 0, 15, 15, fill=blend(colour, pal["good"], 0.22), outline="")
            self.dot.create_oval(4, 4, 11, 11, fill=pal["good"], outline="")
        else:
            self.dot.create_oval(4, 4, 11, 11, fill=blend(pal["muted"], colour, 0.45), outline="")


class DeviceList(tk.Frame):
    """The account's devices as selectable rows. render(rows) takes dicts with
    id, name, mine, access and online. selection() returns the chosen ids."""

    def __init__(self, parent, pal):
        super().__init__(parent, bg=pal["panel"])
        self.pal = pal
        self.selected = None
        self.rows = {}
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, bg=pal["panel"], highlightthickness=0, bd=0,
                                yscrollincrement=24)
        self.scroll = ttk.Scrollbar(self, orient="vertical", style="Slim.Vertical.TScrollbar",
                                    command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._scrolled)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.inner = tk.Frame(self.canvas, bg=pal["panel"])
        self._win = self.canvas.create_window(0, 0, anchor="nw", window=self.inner)
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        self.inner.bind("<Configure>",
                        lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.bind_all("<MouseWheel>", self._wheel, add="+")

    def _scrolled(self, lo, hi):
        self.scroll.set(lo, hi)
        if float(lo) <= 0 and float(hi) >= 1:
            self.scroll.grid_remove()
        else:
            self.scroll.grid(row=0, column=1, sticky="ns")

    def _wheel(self, e):
        try:
            if not self.winfo_exists() or not self.winfo_ismapped():
                return
            under = self.winfo_containing(e.x_root, e.y_root)
            if under is not None and str(under).startswith(str(self)):
                if self.inner.winfo_reqheight() > self.canvas.winfo_height():
                    self.canvas.yview_scroll(-1 if e.delta > 0 else 1, "units")
        except (tk.TclError, KeyError):
            pass

    def _clear(self):
        for child in self.inner.winfo_children():
            child.destroy()
        self.rows = {}

    def show_loading(self):
        self._clear()
        pal = self.pal
        for i in range(3):
            row = tk.Frame(self.inner, bg=pal["panel"])
            row.pack(fill="x", padx=14, pady=12)
            row.columnconfigure(1, weight=1)
            Skeleton(row, pal, 14, 14, 7).grid(row=0, column=0, rowspan=2, padx=(0, 14))
            Skeleton(row, pal, 150 - i * 22, 12).grid(row=0, column=1, sticky="w")
            Skeleton(row, pal, 70, 9).grid(row=1, column=1, sticky="w", pady=(7, 0))
            Skeleton(row, pal, 78, 24, 12).grid(row=0, column=2, rowspan=2)

    def render(self, rows):
        self._clear()
        ids = {r["id"] for r in rows}
        if self.selected not in ids:
            self.selected = None
        if not rows:
            tk.Label(self.inner, text="No devices on this account yet.", bg=self.pal["panel"],
                     fg=self.pal["muted"], font=body(10)).pack(pady=36)
            return
        for i, data in enumerate(rows):
            row = _DeviceRow(self, data)
            row.pack(fill="x")
            self.rows[data["id"]] = row
            if i < len(rows) - 1:
                tk.Frame(self.inner, height=1, bg=self.pal["line"]).pack(fill="x", padx=12)
        if self.selected:
            self.rows[self.selected].selected = True
            self.rows[self.selected].paint()

    def select(self, device_id):
        if self.selected in self.rows:
            self.rows[self.selected].selected = False
            self.rows[self.selected].paint()
        self.selected = device_id
        if device_id in self.rows:
            self.rows[device_id].selected = True
            self.rows[device_id].paint()

    def selection(self):
        return [self.selected] if self.selected in self.rows else []


# ---------- Toaster (a short message that slides up from the bottom) ----------

class Toaster:
    def __init__(self, root, pal):
        self.root, self.pal = root, pal
        self.box = None
        self._job = None

    def _clear(self):
        if self._job:
            self.root.after_cancel(self._job)
            self._job = None
        if self.box is not None:
            self.box.destroy()
            self.box = None

    def show(self, text, kind="info", ms=2800):
        """kind: good, bad, warn or info."""
        self._clear()
        p = self.pal
        colour = {"good": p["good"], "bad": p["bad"], "warn": p["warn"]}.get(kind, p["accent"])
        box = tk.Frame(self.root, bg=p["panel"], highlightthickness=1,
                       highlightbackground=p["line"])
        tk.Frame(box, width=4, bg=colour).pack(side="left", fill="y")
        tk.Label(box, text=text, bg=p["panel"], fg=p["text"], font=body(10),
                 padx=16, pady=11).pack(side="left")
        box.place(relx=0.5, rely=1.0, anchor="s", y=70)
        box.lift()
        self.box = box
        tween(box, 280, lambda t: box.place_configure(y=70 - 78 * t))
        self._job = self.root.after(ms, self._hide)

    def _hide(self):
        self._job = None
        box = self.box
        if box is None:
            return
        tween(box, 220, lambda t: box.place_configure(y=-8 + 78 * t), done=self._clear)


# ---------- ThemeSwatch (a small preview of a theme, for the picker) ----------

class ThemeSwatch(tk.Canvas):
    W, H = 118, 98

    def __init__(self, parent, pal, name, title, selected, command):
        super().__init__(parent, bg=parent.cget("bg"), width=self.W, height=self.H,
                         highlightthickness=0, bd=0, takefocus=1, cursor="hand2")
        self.pal, self.name, self.title = pal, name, title
        self.selected, self.command = selected, command
        self.hover = self.focus = False
        self.bind("<Button-1>", lambda e: command(name))
        self.bind("<Return>", lambda e: command(name))
        self.bind("<space>", lambda e: command(name))
        self.bind("<Enter>", lambda e: self._set(hover=True))
        self.bind("<Leave>", lambda e: self._set(hover=False))
        self.bind("<FocusIn>", lambda e: self._set(focus=True))
        self.bind("<FocusOut>", lambda e: self._set(focus=False))
        self._draw()

    def _set(self, hover=None, focus=None):
        if hover is not None:
            self.hover = hover
        if focus is not None:
            self.focus = focus
        self._draw()

    def _mini(self, x1, y1, x2, y2, c):
        _rounded(self, x1, y1, x2, y2, 8, fill=c["background"], outline="")
        _rounded(self, x1 + 7, y1 + 7, x2 - 7, y2 - 7, 5, fill=c["panel"], outline="")
        _rounded(self, x1 + 12, y1 + 13, x1 + 30, y1 + 18, 2, fill=c["accent"], outline="")
        _rounded(self, x1 + 12, y1 + 23, x1 + 34, y1 + 27, 2, fill=c["muted"], outline="")

    def _draw(self):
        p = self.pal
        self.delete("all")
        if self.selected:
            ring = p["accent"]
        elif self.hover or self.focus:
            ring = p["muted"]
        else:
            ring = p["line"]
        _rounded(self, 0, 0, self.W - 1, self.H - 1, 12, fill=ring, outline="")
        _rounded(self, 2 if self.selected else 1, 2 if self.selected else 1,
                 self.W - (3 if self.selected else 2), self.H - (3 if self.selected else 2), 10,
                 fill=p["panel"], outline="")
        if self.name == "auto":
            self._mini(10, 10, 58, 64, PALETTES["midnight"])
            self._mini(60, 10, 108, 64, PALETTES["light"])
        else:
            self._mini(10, 10, 108, 64, PALETTES[self.name])
        self.create_text(self.W / 2, 82, text=self.title, fill=p["text"] if self.selected else p["muted"],
                         font=body(9, "bold" if self.selected else "normal"))
