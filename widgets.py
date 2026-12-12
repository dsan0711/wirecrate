from __future__ import annotations

import sys
import tkinter as tk
import tkinter.font as tkfont
from typing import Callable

IS_WIN = sys.platform == "win32"

PALETTES = {
    "dark": dict(
        bg="#121314", panel="#17181A", card="#1C1D20", card_hi="#232427", border="#2A2C30",
        border_hi="#55585E", text="#ECEDEF", muted="#9A9DA4", faint="#62656B",
        src="#7E98CF", dst="#6FB49C", wire="#7C7F86", accent="#C9CBD0", accent_hi="#E2E3E6", on_accent="#141517",
        btn="#3A3C41", btn_hi="#46484E", on_btn="#F2F3F4",
        card_sel="#2A2B2F", icon_bg="#26272B", icon_bg_sel="#3A3C41", icon_fg="#8E9198", icon_fg_sel="#E6E7E9",
        title_off="#9EA1A8", sub_off="#6E7178",
        chip_on="#2A2B2F", danger="#E0675F", danger_hi="#E8817A", warn="#D9A03E", ok="#9FC7A8",
        track="#1E1F22", entry="#151618", sel="#33353A",
    ),
    "light": dict(
        bg="#F1F1F2", panel="#F8F8F9", card="#FFFFFF", card_hi="#F6F6F7", border="#DCDDE0",
        border_hi="#9C9FA6", text="#18191B", muted="#5F6268", faint="#A2A5AB",
        src="#4F6FB5", dst="#3E8E72", wire="#8A8D94", accent="#3A3C41", accent_hi="#2A2B2E", on_accent="#FFFFFF",
        btn="#2F3034", btn_hi="#45474C", on_btn="#FFFFFF",
        card_sel="#ECECEE", icon_bg="#F0F0F1", icon_bg_sel="#3A3C41", icon_fg="#7A7D84", icon_fg_sel="#FFFFFF",
        title_off="#5F6268", sub_off="#8A8D94",
        chip_on="#ECECEE", danger="#C8453E", danger_hi="#D65E57", warn="#A87400", ok="#3E7D52",
        track="#E6E7E9", entry="#FFFFFF", sel="#E2E3E6",
    ),
}


def mix(c1: str, c2: str, t: float) -> str:
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


class Theme:
    def __init__(self, root: tk.Misc, mode: str):
        self.mode = mode if mode in PALETTES else "dark"
        self.C = PALETTES[self.mode]
        try:
            self.S = max(1.0, float(root.winfo_fpixels("1i")) / 96.0)
        except tk.TclError:
            self.S = 1.0
        fams = set(tkfont.families(root))
        base = next((f for f in ("Segoe UI", "Inter", "Helvetica Neue", "DejaVu Sans") if f in fams),
                    tkfont.nametofont("TkDefaultFont").actual("family"))
        semi = "Segoe UI Semibold" if "Segoe UI Semibold" in fams else base
        semi_w = "normal" if semi != base else "bold"

        def f(size: float, bold: bool = False) -> tkfont.Font:
            return tkfont.Font(root=root, family=semi if bold else base, size=round(size),
                               weight=semi_w if bold else "normal")

        self.F = dict(
            h1=f(17, True), h2=f(12, True), title=f(10, True), body=f(10), small=f(9),
            tiny=f(8), caps=f(8, True), btn=f(10, True), big=f(14, True), mono=f(9),
        )
        sym = next((x for x in ("Segoe UI Symbol", "Segoe Fluent Icons", "DejaVu Sans") if x in fams), base)
        self.F["sym"] = tkfont.Font(root=root, family=sym, size=11)

    def s(self, v: float) -> int:
        return int(round(v * self.S))


def round_rect(c: tk.Canvas, x1: float, y1: float, x2: float, y2: float, r: float, **kw) -> int:
    r = max(0.0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [x1 + r, y1, x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y1 + r,
           x2, y2 - r, x2, y2 - r, x2, y2, x2 - r, y2, x2 - r, y2, x1 + r, y2, x1 + r, y2,
           x1, y2, x1, y2 - r, x1, y2 - r, x1, y1 + r, x1, y1 + r, x1, y1]
    return c.create_polygon(pts, smooth=True, splinesteps=10, **kw)


def ellipsize(text: str, font: tkfont.Font, maxw: float, middle: bool = False) -> str:
    if maxw <= 0:
        return ""
    if font.measure(text) <= maxw:
        return text
    ell = "…"
    lo, hi = 0, len(text)
    best = ell
    while lo <= hi:
        mid = (lo + hi) // 2
        if middle:
            head = text[: (mid + 1) // 2]
            tail = text[len(text) - mid // 2:] if mid // 2 else ""
            cand = head + ell + tail
        else:
            cand = text[:mid] + ell
        if font.measure(cand) <= maxw:
            best = cand
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def dark_titlebar(win: tk.Misc, dark: bool) -> None:
    if not IS_WIN:
        return
    try:
        import ctypes
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        val = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)) == 0:
                break
    except Exception:
        pass


class RoundButton(tk.Canvas):

    def __init__(self, master: tk.Misc, th: Theme, text: str, command: Callable[[], None] | None = None,
                 kind: str = "secondary", font: tkfont.Font | None = None, padx: float = 14, pady: float = 7,
                 radius: float = 8, minwidth: float = 0, height: float | None = None, bg: str | None = None,
                 color: str | None = None):
        self.th = th
        self.bgc = bg or th.C["bg"]
        super().__init__(master, highlightthickness=0, bd=0, bg=self.bgc, cursor="hand2", takefocus=0)
        self.color = color
        self.text = text
        self.command = command
        self.kind = kind
        self.font = font or th.F["btn"]
        self.padx, self.pady, self.radius = th.s(padx), th.s(pady), th.s(radius)
        self.minwidth = th.s(minwidth)
        self.fixed_h = th.s(height) if height else None
        self.hover = self.pressed = False
        self.enabled = True
        self._size()
        self.bind("<Enter>", lambda e: self._set(hover=True))
        self.bind("<Leave>", lambda e: self._set(hover=False, pressed=False))
        self.bind("<ButtonPress-1>", lambda e: self._set(pressed=True))
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Configure>", lambda e: self.draw())

    def _size(self) -> None:
        w = max(self.minwidth, self.font.measure(self.text) + 2 * self.padx)
        h = self.fixed_h or (self.font.metrics("linespace") + 2 * self.pady)
        self.configure(width=w, height=h)

    def _set(self, **kw) -> None:
        for k, v in kw.items():
            setattr(self, k, v)
        self.draw()

    def _release(self, e: tk.Event) -> None:
        was = self.pressed
        self._set(pressed=False)
        if was and self.enabled and self.command and 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height():
            self.command()

    def set(self, text: str | None = None, kind: str | None = None, enabled: bool | None = None,
            color: str | None = None) -> None:
        if color is not None:
            self.color = color
        if text is not None:
            self.text = text
            self._size()
        if kind is not None:
            self.kind = kind
        if enabled is not None:
            self.enabled = enabled
            self.configure(cursor="hand2" if enabled else "arrow")
        self.draw()

    def draw(self) -> None:
        C = self.th.C
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4:
            w, h = int(self.cget("width")), int(self.cget("height"))
        k, hv = self.kind, self.hover and self.enabled
        if k == "custom" and self.color:
            fill, outline, fg = (mix(self.color, "#FFFFFF", 0.12) if hv else self.color), "", "#FFFFFF"
        elif k == "primary":
            fill, outline, fg = (C["btn_hi"] if hv else C["btn"]), "", C["on_btn"]
        elif k == "danger":
            fill, outline, fg = (C["danger_hi"] if hv else C["danger"]), "", "#FFFFFF"
        elif k == "ghost":
            fill, outline, fg = (C["card_hi"] if hv else self.bgc), "", (C["text"] if hv else C["muted"])
        elif k == "danger_ghost":
            fill, outline, fg = (mix(self.bgc, C["danger"], 0.12) if hv else self.bgc), "", C["danger"]
        else:
            fill, outline, fg = (C["card_hi"] if hv else C["card"]), (C["border_hi"] if hv else C["border"]), C["text"]
        if not self.enabled:
            fill = mix(fill, self.bgc, 0.55) if fill != self.bgc else fill
            fg = mix(fg, self.bgc, 0.55)
        off = 1 if self.pressed else 0
        round_rect(self, 1, 1 + off, w - 1, h - 1, self.radius, fill=fill, outline=outline or fill)
        self.create_text(w / 2, h / 2 + off, text=self.text, fill=fg, font=self.font)


class Chip(tk.Canvas):

    def __init__(self, master: tk.Misc, th: Theme, text: str, value: bool,
                 on_toggle: Callable[[bool], None], on_settings: Callable[[], None] | None = None,
                 bg: str | None = None):
        self.th = th
        self.bgc = bg or th.C["bg"]
        super().__init__(master, highlightthickness=0, bd=0, bg=self.bgc, cursor="hand2", takefocus=0)
        self.text, self.value = text, value
        self.on_toggle, self.on_settings = on_toggle, on_settings
        self.enabled = True
        self.zone: str | None = None
        self.h = th.s(34)
        self.gear_w = th.s(32) if on_settings else 0
        self._size()
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: self._zone(None))
        self.bind("<ButtonRelease-1>", self._click)

    def _size(self) -> None:
        s = self.th.s
        self.w = s(14) + s(16) + self.th.F["body"].measure(self.text) + s(14) + self.gear_w
        self.configure(width=self.w, height=self.h)
        self.draw()

    def set(self, text: str | None = None, value: bool | None = None, enabled: bool | None = None) -> None:
        if text is not None:
            self.text = text
            self._size()
        if value is not None:
            self.value = value
        if enabled is not None:
            self.enabled = enabled
        self.draw()

    def _zone(self, z: str | None) -> None:
        if z != self.zone:
            self.zone = z
            self.draw()

    def _motion(self, e: tk.Event) -> None:
        self._zone("gear" if self.on_settings and e.x > self.w - self.gear_w else "main")

    def _click(self, e: tk.Event) -> None:
        if not (0 <= e.x <= self.w and 0 <= e.y <= self.h):
            return
        if self.on_settings and e.x > self.w - self.gear_w:
            self.on_settings()
        elif self.enabled:
            self.value = not self.value
            self.draw()
            self.on_toggle(self.value)

    def draw(self) -> None:
        th, C, s = self.th, self.th.C, self.th.s
        self.delete("all")
        on = self.value and self.enabled
        fill = C["chip_on"] if on else C["card"]
        if self.zone == "main" and self.enabled:
            fill = mix(fill, C["text"], 0.05)
        outline = C["accent"] if on else C["border"]
        round_rect(self, 1, 1, self.w - 1, self.h - 1, self.h / 2, fill=fill, outline=outline)
        if self.zone == "gear":
            round_rect(self, self.w - self.gear_w, 3, self.w - 3, self.h - 3, (self.h - 6) / 2,
                       fill=mix(fill, C["text"], 0.08), outline="")
        cx, cy, r = s(14) + s(5), self.h / 2, s(5)
        if on:
            self.create_oval(cx - r, cy - r, cx + r, cy + r, fill=C["accent"], outline=C["accent"])
        else:
            self.create_oval(cx - r, cy - r, cx + r, cy + r, outline=C["faint"], width=max(1, s(1.5)))
        fg = C["text"] if self.enabled else C["faint"]
        self.create_text(s(14) + s(16), cy, text=self.text, anchor="w", fill=fg, font=th.F["body"])
        if self.on_settings:
            x = self.w - self.gear_w
            self.create_line(x, s(9), x, self.h - s(9), fill=outline if on else C["border"])
            self.create_text(x + self.gear_w / 2 - 1, cy, text="⚙", fill=C["muted"] if self.zone != "gear" else C["text"],
                             font=th.F["sym"])


class Segmented(tk.Canvas):

    def __init__(self, master: tk.Misc, th: Theme, labels: list[str], index: int,
                 on_change: Callable[[int], None], bg: str | None = None, font: tkfont.Font | None = None,
                 equal: bool = False):
        self.th = th
        self.bgc = bg or th.C["bg"]
        super().__init__(master, highlightthickness=0, bd=0, bg=self.bgc, cursor="hand2", takefocus=0)
        self.labels, self.current, self.on_change = labels, index, on_change
        self.equal = equal
        self.font = font or th.F["btn"]
        self.hover: int | None = None
        self.enabled = True
        self.row_h = th.s(38)
        self.bounds: list[tuple[float, float, float, float]] = []
        self.rows: list[tuple[float, float, float]] = []
        self._avail = -1
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: self._hover(None))
        self.bind("<ButtonRelease-1>", self._click)
        self.fit(100000)

    def fit(self, avail: int) -> None:
        if avail == self._avail or avail < 50:
            return
        self._avail = avail
        s = self.th.s
        edge = s(4)
        tw = [self.font.measure(lab) for lab in self.labels]
        if self.equal:
            tw = [max(tw)] * len(tw)
        pad = None
        for p in (s(18), s(13), s(9)):
            if sum(t + 2 * p for t in tw) + 2 * edge <= avail:
                pad = p
                break
        self.bounds, self.rows = [], []
        if pad is not None:
            x = edge
            for t in tw:
                self.bounds.append((x, 0, x + t + 2 * pad, self.row_h))
                x += t + 2 * pad
            self.rows.append((0, self.row_h, x + edge))
        else:
            pad, gap = s(12), s(6)
            x, y, row_start = edge, 0.0, 0
            for i, t in enumerate(tw):
                w = t + 2 * pad
                if x + w + edge > avail and i > row_start:
                    self.rows.append((y, y + self.row_h, x + edge))
                    x, y, row_start = edge, y + self.row_h + gap, i
                self.bounds.append((x, y, x + w, y + self.row_h))
                x += w
            self.rows.append((y, y + self.row_h, x + edge))
        self.w = max(r[2] for r in self.rows)
        self.h = self.rows[-1][1]
        self.configure(width=self.w, height=self.h)
        self.draw()

    def _at(self, x: float, y: float) -> int | None:
        for i, (x0, y0, x1, y1) in enumerate(self.bounds):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return i
        return None

    def _hover(self, i: int | None) -> None:
        if i != self.hover:
            self.hover = i
            self.draw()

    def _motion(self, e: tk.Event) -> None:
        self._hover(self._at(e.x, e.y))

    def _click(self, e: tk.Event) -> None:
        i = self._at(e.x, e.y)
        if i is not None and self.enabled and i != self.current:
            self.current = i
            self.draw()
            self.on_change(i)

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self.draw()

    def draw(self) -> None:
        C, s = self.th.C, self.th.s
        self.delete("all")
        for y0, y1, w in self.rows:
            round_rect(self, 0, y0, w, y1, s(10), fill=C["track"], outline=C["border"])
        for i, ((x0, y0, x1, y1), lab) in enumerate(zip(self.bounds, self.labels)):
            sel = i == self.current
            if sel:
                round_rect(self, x0, y0 + s(4), x1, y1 - s(4), s(7),
                           fill=C["card"] if self.th.mode == "light" else C["chip_on"], outline=C["accent"])
            elif i == self.hover and self.enabled:
                round_rect(self, x0, y0 + s(4), x1, y1 - s(4), s(7), fill=mix(C["track"], C["text"], 0.06), outline="")
            fg = (C["text"] if sel else C["muted"]) if self.enabled else C["faint"]
            if sel and self.enabled:
                fg = C["accent"] if self.th.mode == "light" else C["text"]
            self.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=lab, fill=fg, font=self.font)


class ProgressBar(tk.Canvas):
    def __init__(self, master: tk.Misc, th: Theme, bg: str):
        self.th = th
        super().__init__(master, highlightthickness=0, bd=0, bg=bg, height=th.s(8))
        self.value = 0.0
        self.color = th.C["accent"]
        self.gradient: tuple[str, str] | None = None
        self.indeterminate = False
        self._phase = 0.0
        self._job: str | None = None
        self.bind("<Configure>", lambda e: self.draw())

    def set(self, value: float, color: str | None = None, gradient: tuple[str, str] | None = None) -> None:
        self.stop()
        self.value = max(0.0, min(1.0, value))
        self.gradient = gradient
        if color:
            self.color = color
        self.draw()

    def busy(self) -> None:
        if not self.indeterminate:
            self.indeterminate = True
            self._animate()

    def stop(self) -> None:
        self.indeterminate = False
        if self._job:
            self.after_cancel(self._job)
            self._job = None

    def _animate(self) -> None:
        if not self.indeterminate:
            return
        self._phase = (self._phase + 0.018) % 1.4
        self.draw()
        self._job = self.after(16, self._animate)

    def draw(self) -> None:
        C = self.th.C
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4:
            return
        round_rect(self, 0, 0, w, h, h / 2, fill=C["track"], outline=C["track"])
        if self.indeterminate:
            a = (self._phase - 0.4) * w
            x1, x2 = max(0.0, a), min(float(w), a + 0.35 * w)
            if x2 - x1 > h:
                round_rect(self, x1, 0, x2, h, h / 2, fill=self.color, outline=self.color)
        elif self.value > 0:
            x2 = max(float(h), w * self.value)
            if not self.gradient:
                round_rect(self, 0, 0, x2, h, h / 2, fill=self.color, outline=self.color)
                return
            a, b = self.gradient
            r = h / 2
            x, step = r, 3.0
            while x < x2 - r:
                c = mix(a, b, min(1.0, x / w))
                self.create_rectangle(x, 0, min(x + step, x2 - r) + 1, h, fill=c, outline="")
                x += step
            self.create_oval(0, 0, h, h, fill=a, outline="")
            ce = mix(a, b, min(1.0, x2 / w))
            self.create_oval(x2 - h, 0, x2, h, fill=ce, outline="")


class Dialog(tk.Toplevel):

    def __init__(self, app, title: str, width: int = 520):
        super().__init__(app.root)
        self.app = app
        th = app.th
        self.th = th
        C = th.C
        self.withdraw()
        self.title(title)
        self.configure(bg=C["bg"])
        self.transient(app.root)
        self.resizable(False, False)
        self.minsize(th.s(width), 10)
        self.body = tk.Frame(self, bg=C["bg"], padx=th.s(24), pady=th.s(20))
        self.body.pack(fill="both", expand=True)
        self.footer = tk.Frame(self, bg=C["bg"], padx=th.s(24), pady=th.s(16))
        self.footer.pack(fill="x", side="bottom")
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda e: self.close())

    def heading(self, text: str, sub: str | None = None) -> None:
        C, F, s = self.th.C, self.th.F, self.th.s
        tk.Label(self.body, text=text, bg=C["bg"], fg=C["text"], font=F["h2"], anchor="w").pack(fill="x")
        if sub:
            tk.Label(self.body, text=sub, bg=C["bg"], fg=C["muted"], font=F["body"], anchor="w",
                     justify="left", wraplength=self.th.s(480)).pack(fill="x", pady=(s(4), 0))

    def label(self, parent: tk.Misc, text: str, kind: str = "body", fg: str | None = None, **pack) -> tk.Label:
        C = self.th.C
        lab = tk.Label(parent, text=text, bg=C["bg"], fg=fg or (C["muted"] if kind in ("small", "caps") else C["text"]),
                       font=self.th.F[kind], anchor="w", justify="left", wraplength=self.th.s(480))
        lab.pack(fill="x", **pack)
        return lab

    def show(self) -> None:
        self.update_idletasks()
        root = self.app.root
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        x = root.winfo_rootx() + (root.winfo_width() - w) // 2
        y = root.winfo_rooty() + max(0, (root.winfo_height() - h) // 3)
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.deiconify()
        dark_titlebar(self, self.th.mode == "dark")
        self.lift()
        self.focus_set()
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def close(self) -> None:
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()


class ModeTile(tk.Canvas):

    def __init__(self, master: tk.Misc, th: Theme, title: str, sub: str, icon: str, selected: bool,
                 command: Callable[[], None], bg: str | None = None):
        self.th = th
        self.bgc = bg or th.C["bg"]
        super().__init__(master, highlightthickness=0, bd=0, bg=self.bgc, cursor="hand2", takefocus=0)
        self.title, self.icon = title, icon
        self.selected, self.command = selected, command
        self.hover = False
        self.enabled = True
        self.h = th.s(78)
        self.sub = sub
        self._size()
        self.bind("<Enter>", lambda e: self._hov(True))
        self.bind("<Leave>", lambda e: self._hov(False))
        self.bind("<ButtonRelease-1>", self._click)

    def natural_width(self) -> int:
        s, F = self.th.s, self.th.F
        tw = max([F["h2"].measure(self.title)] + [F["small"].measure(x) for x in self.sub.split("\n")])
        return max(s(210), s(14) + s(36) + s(14) + tw + s(22))

    def _size(self, width: int | None = None) -> None:
        self.w = width or self.natural_width()
        self.configure(width=self.w, height=self.h)
        self.draw()

    def fix_width(self, width: int) -> None:
        self._size(width)

    def _hov(self, v: bool) -> None:
        self.hover = v
        self.draw()

    def _click(self, e: tk.Event) -> None:
        if self.enabled and 0 <= e.x <= self.w and 0 <= e.y <= self.h:
            self.command()

    def set(self, selected: bool | None = None, enabled: bool | None = None, sub: str | None = None) -> None:
        if selected is not None:
            self.selected = selected
        if enabled is not None:
            self.enabled = enabled
            self.configure(cursor="hand2" if enabled else "arrow")
        if sub is not None and sub != self.sub:
            self.sub = sub
            self._size()
            return
        self.draw()

    def draw(self) -> None:
        C, F, s = self.th.C, self.th.F, self.th.s
        self.delete("all")
        sel, hv = self.selected, self.hover and self.enabled
        fill = C["card_sel"] if sel else (C["card_hi"] if hv else C["card"])
        outline = C["border_hi"] if sel else (C["border_hi"] if hv else C["border"])
        round_rect(self, 1, 1, self.w - 1, self.h - 1, s(14), fill=fill, outline=outline)
        ix, isz = s(14), s(36)
        iy = (self.h - isz) / 2
        round_rect(self, ix, iy, ix + isz, iy + isz, s(10), fill=C["icon_bg_sel"] if sel else C["icon_bg"], outline="")
        self._icon(ix + isz / 2, iy + isz / 2, C["icon_fg_sel"] if sel else C["icon_fg"])
        tx = ix + isz + s(14)
        on = sel and self.enabled
        self.create_text(tx, s(23), text=self.title, anchor="w", fill=C["text"] if on else C["title_off"], font=F["h2"])
        self.create_text(tx, s(34), text=self.sub, anchor="nw", fill=C["muted"] if on else C["sub_off"],
                         font=F["small"])

    def _icon(self, cx: float, cy: float, col: str) -> None:
        s = self.th.s
        w = max(2, s(2.2))
        if self.icon == "archive":
            self.create_rectangle(cx - s(8), cy - s(7), cx + s(8), cy - s(3), outline=col, width=w)
            self.create_rectangle(cx - s(6), cy - s(3), cx + s(6), cy + s(8), outline=col, width=w)
            self.create_line(cx - s(2), cy + s(1), cx + s(2), cy + s(1), width=w, fill=col, capstyle="round")
        else:
            self.create_line(cx - s(8), cy, cx + s(8), cy, arrow="last", arrowshape=(s(7), s(8), s(3)), width=w, fill=col)


class Switch(tk.Canvas):

    def __init__(self, master: tk.Misc, th: Theme, text: str, value: bool, on_toggle: Callable[[bool], None],
                 bg: str | None = None):
        self.th = th
        self.bgc = bg or th.C["bg"]
        super().__init__(master, highlightthickness=0, bd=0, bg=self.bgc, cursor="hand2", takefocus=0)
        self.text, self.value, self.on_toggle = text, value, on_toggle
        self.enabled = True
        self.forced_off = False
        self.hover = False
        s = th.s
        self.h = s(26)
        self.w = s(4) + s(28) + s(9) + th.F["small"].measure(text) + s(6)
        self.configure(width=self.w, height=self.h)
        self.bind("<Enter>", lambda e: self._hov(True))
        self.bind("<Leave>", lambda e: self._hov(False))
        self.bind("<ButtonRelease-1>", self._click)
        self.draw()

    def _hov(self, v: bool) -> None:
        self.hover = v
        self.draw()

    def _click(self, e: tk.Event) -> None:
        if self.enabled and not self.forced_off and 0 <= e.x <= self.w and 0 <= e.y <= self.h:
            self.value = not self.value
            self.draw()
            self.on_toggle(self.value)

    def set_text(self, text: str) -> None:
        s = self.th.s
        self.text = text
        self.w = s(4) + s(28) + s(9) + self.th.F["small"].measure(text) + s(6)
        self.configure(width=self.w)
        self.draw()

    def set(self, value: bool | None = None, enabled: bool | None = None, forced_off: bool | None = None) -> None:
        if value is not None:
            self.value = value
        if enabled is not None:
            self.enabled = enabled
        if forced_off is not None:
            self.forced_off = forced_off
            self.configure(cursor="arrow" if forced_off else "hand2")
        self.draw()

    def draw(self) -> None:
        C, F, s = self.th.C, self.th.F, self.th.s
        self.delete("all")
        x0, tw, th_ = s(4), s(28), s(16)
        y0 = (self.h - th_) / 2
        on = self.value and not self.forced_off
        hv = self.hover and not self.forced_off
        round_rect(self, x0, y0, x0 + tw, y0 + th_, th_ / 2, fill=C["btn"] if on else C["track"],
                   outline=C["border_hi"] if (on or hv) else C["border"])
        r = s(5)
        kx = x0 + tw - s(8) if on else x0 + s(8)
        self.create_oval(kx - r, self.h / 2 - r, kx + r, self.h / 2 + r,
                         fill=C["icon_fg_sel"] if on else C["sub_off"], outline="")
        fg = (C["text"] if on else C["muted"]) if (self.enabled and not self.forced_off) else C["faint"]
        self.create_text(x0 + tw + s(9), self.h / 2, text=self.text, anchor="w", fill=fg, font=F["small"])
