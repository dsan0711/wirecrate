from __future__ import annotations

import json
import logging
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from dataclasses import dataclass
from tkinter import filedialog, ttk
from typing import Literal

import engine
import i18n
from engine import Job, Options
from i18n import T
from icon_data import ICON_PNG
from widgets import (Chip, Dialog, ModeTile, ProgressBar, RoundButton, Segmented, Switch, Theme,
                     dark_titlebar, ellipsize, mix, round_rect)

APP_NAME = "Wirecrate"
APP_VERSION = "1.0.0"
IS_WIN = sys.platform == "win32"
APP_DIR = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))


def _writable(folder: str) -> bool:
    try:
        probe = os.path.join(folder, ".wirecrate-write-test")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("x")
        os.remove(probe)
        return True
    except OSError:
        return False


def data_dir() -> str:
    if _writable(APP_DIR):
        return APP_DIR
    alt = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), APP_NAME)
    os.makedirs(alt, exist_ok=True)
    return alt


DATA_DIR = data_dir()
CONFIG_PATH = os.path.join(DATA_DIR, "wirecrate.json")
LOG_PATH = os.path.join(DATA_DIR, "wirecrate.log")

MODES = ["update", "archive"]


def fmt_bytes(n: float) -> str:
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    i = 0
    n = float(n)
    while n >= 1024 and i < len(units) - 1:
        n /= 1024
        i += 1
    if i == 0:
        return f"{int(n)} B"
    return f"{n:.1f} {units[i]}" if n < 100 else f"{n:.0f} {units[i]}"


def fmt_time(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return "–"
    s = int(seconds + 0.5)
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_n(n: int) -> str:
    return f"{n:,}".replace(",", i18n.thousands())


def drive_badge(path: str) -> str:
    p = path.replace("/", "\\")
    if p.startswith("\\\\"):
        return "NAS"
    if len(p) >= 2 and p[1] == ":":
        return p[0].upper() + ":"
    return "/"


def open_in_explorer(path: str) -> None:
    try:
        if IS_WIN:
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except OSError:
        logging.exception("Could not open %s", path)


def system_theme() -> str:
    if IS_WIN:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
                return "light" if winreg.QueryValueEx(k, "AppsUseLightTheme")[0] else "dark"
        except OSError:
            pass
    return "dark"


@dataclass
class Folder:
    id: str
    path: str


@dataclass
class Link:
    s: str
    t: str
    subfolder: bool = False
    enabled: bool = True


DEFAULT_SETTINGS = {"language": "", "theme": "system", "notify": True}
AFTER_ACTIONS = ["none", "close", "shutdown"]


class PathWatcher:

    def __init__(self) -> None:
        self.info: dict[str, tuple[bool, int | None]] = {}
        self.pending: set[str] = set()
        self.results: queue.Queue = queue.Queue()

    def check(self, paths: list[str]) -> None:
        for p in paths:
            k = engine.norm(p)
            if k in self.pending:
                continue
            self.pending.add(k)
            threading.Thread(target=self._probe, args=(p, k), daemon=True).start()

    def _probe(self, path: str, k: str) -> None:
        ok = os.path.isdir(path)
        free = None
        if ok:
            try:
                free = engine.shutil.disk_usage(path).free
            except OSError:
                pass
        self.results.put((k, ok, free))

    def drain(self) -> bool:
        changed = False
        while True:
            try:
                k, ok, free = self.results.get_nowait()
            except queue.Empty:
                return changed
            self.pending.discard(k)
            if self.info.get(k) != (ok, free):
                self.info[k] = (ok, free)
                changed = True

    def get(self, path: str) -> tuple[bool, int | None] | None:
        return self.info.get(engine.norm(path))


def bezier(p0: tuple[float, float], p3: tuple[float, float], n: int = 28) -> list[tuple[float, float]]:
    dx = max(40.0, abs(p3[0] - p0[0]) * 0.5)
    p1 = (p0[0] + dx, p0[1])
    p2 = (p3[0] - dx, p3[1])
    pts = []
    for i in range(n + 1):
        t = i / n
        u = 1 - t
        x = u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0]
        y = u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1]
        pts.append((x, y))
    return pts


def seg_dist(px: float, py: float, a: tuple[float, float], b: tuple[float, float]) -> float:
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    if dx == dy == 0:
        return ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    cx, cy = ax + t * dx, ay + t * dy
    return ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5


class Board(tk.Canvas):

    def __init__(self, master: tk.Misc, app: "App"):
        self.app = app
        th = app.th
        super().__init__(master, highlightthickness=0, bd=0, bg=th.C["bg"])
        self.hover: tuple | None = None
        self.selected: tuple[str, str] | None = None
        self.press: tuple | None = None
        self.drag: dict | None = None
        self.drop: tuple[str, str] | None = None
        self.ignore_release = False
        self.yoff = 0.0
        self.content_h = 0.0
        self.cards: list[tuple[str, str, tuple[float, float, float, float]]] = []
        self.adds: list[tuple[str, tuple[float, float, float, float]]] = []
        self.ports: dict[tuple[str, str], tuple[float, float]] = {}
        self.wires: list[tuple[Link, list[tuple[float, float]]]] = []
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", self._leave)
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._b1motion)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Double-Button-1>", self._double)
        self.bind("<Button-3>", self._context)
        self.bind("<MouseWheel>", self._wheel)
        self.bind("<Button-4>", lambda e: self._scroll(-1))
        self.bind("<Button-5>", lambda e: self._scroll(1))

    def _layout(self) -> dict:
        s = self.app.th.s
        W, H = max(self.winfo_width(), 200), max(self.winfo_height(), 100)
        pad = s(22)
        colw = min(s(430), max(s(220), (W - 2 * pad) * 0.37))
        return dict(W=W, H=H, pad=pad, colw=colw, lx0=pad, lx1=pad + colw, rx0=W - pad - colw, rx1=W - pad,
                    top=pad + s(36), card_h=s(64), gap=s(10))

    def _col_rects(self, L: dict, side: str, n: int) -> list[tuple[float, float, float, float]]:
        x0, x1 = (L["lx0"], L["lx1"]) if side == "src" else (L["rx0"], L["rx1"])
        return [(x0, L["top"] + i * (L["card_h"] + L["gap"]), x1, L["top"] + i * (L["card_h"] + L["gap"]) + L["card_h"])
                for i in range(n + 1)]

    def redraw(self) -> None:
        app, th = self.app, self.app.th
        C, F, s = th.C, th.F, th.s
        self.delete("all")
        L = self._layout()
        W, H = L["W"], L["H"]
        self.content_h = L["top"] + (max(len(app.sources), len(app.targets)) + 1) * (L["card_h"] + L["gap"]) + L["pad"]
        self.yoff = max(0.0, min(self.yoff, self.content_h - H))
        yo = self.yoff
        round_rect(self, 0, 0, W, H, s(14), fill=C["panel"], outline=C["border"])

        self.cards, self.adds, self.ports = [], [], {}
        rects = {}
        for side, items in (("src", app.sources), ("dst", app.targets)):
            rs = self._col_rects(L, side, len(items))
            for item, r in zip(items, rs):
                rects[(side, item.id)] = r
                cy = (r[1] + r[3]) / 2
                self.ports[(side, item.id)] = (r[2], cy) if side == "src" else (r[0], cy)
                self.cards.append((side, item.id, r))
            self.adds.append((side, rs[len(items)]))

        focus = None
        if self.drag:
            focus = (self.drag["side"], self.drag["id"])
        elif self.selected:
            focus = self.selected
        elif self.hover and self.hover[0] in ("card", "x"):
            focus = (self.hover[1], self.hover[2])
        self.wires = []
        for link in app.links:
            a, b = self.ports.get(("src", link.s)), self.ports.get(("dst", link.t))
            if not a or not b:
                continue
            pts = bezier(a, b)
            self.wires.append((link, pts))
            hov = self.hover in (("wire", link.s, link.t), ("wirex", link.s, link.t))
            related = focus is None or (focus == ("src", link.s)) or (focus == ("dst", link.t))
            width = s(4) if hov else max(2, s(2.5))
            n = len(pts) - 1
            for i in range(n):
                (x1, y1), (x2, y2) = pts[i], pts[i + 1]
                if link.enabled:
                    col = mix(C["src"], C["dst"], i / n)
                    if not related:
                        col = mix(col, C["panel"], 0.7)
                    self.create_line(x1, y1 - yo, x2, y2 - yo, fill=col, width=width, capstyle="round")
                elif i % 2 == 0:
                    self.create_line(x1, y1 - yo, x2, y2 - yo, fill=C["faint"], width=max(1, s(1.5)), capstyle="round")
            mx, my = pts[len(pts) // 2]
            if hov or self.hover == ("wirex", link.s, link.t):
                xh = self.hover == ("wirex", link.s, link.t)
                r_ = s(12)
                self.create_oval(mx - r_, my - yo - r_, mx + r_, my - yo + r_,
                                 fill=mix(C["card"], C["danger"], 0.25) if xh else C["card"],
                                 outline=C["danger"] if xh else C["border_hi"], width=max(1, s(1.5)))
                self.create_text(mx, my - yo, text="✕", fill=C["danger"] if xh else C["text"], font=F["small"])
            elif link.subfolder or not link.enabled:
                if not link.enabled:
                    txt = T("wire_off")
                else:
                    src = app.folder("src", link.s)
                    txt = "↳ " + engine.folder_name(src.path) if src else ""
                txt = ellipsize(txt, F["tiny"], (L["rx0"] - L["lx1"]) * 0.8)
                tw = F["tiny"].measure(txt) / 2 + s(9)
                round_rect(self, mx - tw, my - yo - s(10), mx + tw, my - yo + s(10), s(10),
                           fill=C["card"], outline=C["border"])
                self.create_text(mx, my - yo, text=txt, fill=C["muted"] if link.enabled else C["faint"], font=F["tiny"])

        if self.drag and self.drag.get("active"):
            a = self.ports[(self.drag["side"], self.drag["id"])]
            b = (self.drag["x"], self.drag["y"])
            if self.drop:
                b = self.ports[self.drop]
            p0, p3 = (a, b) if self.drag["side"] == "src" else (b, a)
            pts = bezier(p0, p3)
            col = C["src"] if self.drag["side"] == "src" else C["dst"]
            extra = {} if self.drop else {"dash": (6, 4)}
            self.create_line(*[v for x, y in pts for v in (x, y - yo)], fill=col, width=s(2.5), capstyle="round",
                             **extra)

        for side, items in (("src", app.sources), ("dst", app.targets)):
            for item in items:
                self._card(side, item, rects[(side, item.id)], yo)
        for side, r in self.adds:
            self._add_card(side, r, yo, empty=not (app.sources if side == "src" else app.targets))

        round_rect(self, 1, 1, W - 1, L["top"] - s(6), s(13), fill=C["panel"], outline="")
        self.create_line(s(14), L["top"] - s(6), W - s(14), L["top"] - s(6), fill=C["panel"])
        for side, x0, x1, items in (("src", L["lx0"], L["lx1"], app.sources), ("dst", L["rx0"], L["rx1"], app.targets)):
            col = C["src"] if side == "src" else C["dst"]
            y = L["pad"] + s(8)
            self.create_oval(x0 + s(2), y - s(4), x0 + s(10), y + s(4), fill=col, outline="")
            label = T("sources") if side == "src" else T("targets")
            self.create_text(x0 + s(18), y, text=label.upper(), anchor="w", fill=C["muted"], font=F["caps"])
            if items:
                self.create_text(x1, y, text=str(len(items)), anchor="e", fill=C["faint"], font=F["caps"])

        mid = (L["lx1"] + L["rx0"]) / 2
        hint = None
        if self.selected:
            hint = T("hint_selected_src") if self.selected[0] == "src" else T("hint_selected_dst")
        elif app.sources and app.targets and not app.links:
            hint = T("hint_drag")
        if hint:
            self.create_text(mid, H - s(22), text=hint, fill=C["faint"], font=F["small"], width=(L["rx0"] - L["lx1"]) * 2.2,
                             justify="center")

        if self.content_h > H + 1:
            frac = H / self.content_h
            top = self.yoff / self.content_h * H
            round_rect(self, W - s(7), top + s(4), W - s(3), top + frac * H - s(4), s(2), fill=C["border_hi"], outline="")

    def _card(self, side: str, item: Folder, r: tuple[float, float, float, float], yo: float) -> None:
        app, th = self.app, self.app.th
        C, F, s = th.C, th.F, th.s
        x0, y0, x1, y1 = r[0], r[1] - yo, r[2], r[3] - yo
        col = C["src"] if side == "src" else C["dst"]
        hov = self.hover is not None and self.hover[0] in ("card", "x") and self.hover[1:] == (side, item.id)
        sel = self.selected == (side, item.id)
        drop = self.drop == (side, item.id)
        dragging = self.drag is not None and self.drag.get("active") and (self.drag["side"], self.drag["id"]) == (side, item.id)
        fill = C["card_hi"] if (hov or drop or sel) else C["card"]
        outline = col if (sel or drop or dragging) else (C["border_hi"] if hov else C["border"])
        round_rect(self, x0, y0, x1, y1, s(12), fill=fill, outline=outline, width=s(2) if (sel or drop) else 1)

        bx, by, bs = x0 + s(12), y0 + (y1 - y0 - s(38)) / 2, s(38)
        round_rect(self, bx, by, bx + bs, by + bs, s(9), fill=mix(fill, col, 0.16), outline="")
        badge = drive_badge(item.path)
        self.create_text(bx + bs / 2, by + bs / 2, text=badge, fill=col,
                         font=F["tiny"] if len(badge) > 2 else F["title"])

        status = app.watch.get(item.path)
        reachable = status is None or status[0]
        tx = bx + bs + s(12)
        right = x1 - s(30)
        free_txt = ""
        if side == "dst" and status and status[0] and status[1] is not None:
            free_txt = T("free", size=fmt_bytes(status[1]))
        fw = F["tiny"].measure(free_txt) + s(8) if free_txt else 0
        name = engine.folder_name(item.path)
        self.create_text(tx, y0 + s(23), text=ellipsize(name, F["title"], right - tx - fw), anchor="w",
                         fill=C["text"], font=F["title"])
        if free_txt:
            self.create_text(right, y0 + s(23), text=free_txt, anchor="e", fill=C["faint"], font=F["tiny"])
        if reachable:
            sub, subc = item.path, C["muted"]
        else:
            sub, subc = T("unreachable") + " · " + item.path, C["danger"]
        self.create_text(tx, y0 + s(43), text=ellipsize(sub, F["small"], x1 - s(18) - tx, middle=True), anchor="w",
                         fill=subc, font=F["small"])
        if hov and not app.busy:
            xh = self.hover is not None and self.hover[0] == "x"
            cx, cy = x1 - s(16), y0 + s(16)
            if xh:
                self.create_oval(cx - s(10), cy - s(10), cx + s(10), cy + s(10), fill=mix(fill, C["danger"], 0.2), outline="")
            self.create_text(cx, cy, text="✕", fill=C["danger"] if xh else C["faint"], font=F["small"])
        px, py = (x1, (y0 + y1) / 2) if side == "src" else (x0, (y0 + y1) / 2)
        connected = any((l.s if side == "src" else l.t) == item.id and l.enabled for l in app.links)
        r_ = s(6) if (hov or drop) else s(5)
        pc = col
        self.create_oval(px - r_, py - r_, px + r_, py + r_, fill=pc if connected or hov or drop else C["panel"],
                         outline=pc, width=s(2))

    def _add_card(self, side: str, r: tuple[float, float, float, float], yo: float, empty: bool) -> None:
        th = self.app.th
        C, F, s = th.C, th.F, th.s
        x0, y0, x1, y1 = r[0], r[1] - yo, r[2], r[3] - yo
        hov = self.hover == ("add", side)
        col = C["src"] if side == "src" else C["dst"]
        round_rect(self, x0, y0, x1, y1, s(12), fill=mix(C["panel"], col, 0.06) if hov else C["panel"],
                   outline=col if hov else C["border_hi"], dash=(4, 3))
        label = ("+  " + (T("add_source") if side == "src" else T("add_target")))
        if empty:
            self.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=label, fill=col if hov else C["text"], font=F["title"])
        else:
            self.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=label, fill=col if hov else C["muted"], font=F["body"])

    def _hit(self, x: float, y: float) -> tuple | None:
        s = self.app.th.s
        cy = y + self.yoff
        L = self._layout()
        if y < L["top"] - s(6):
            return None
        for side, iid, (x0, y0, x1, y1) in self.cards:
            px, py = self.ports[(side, iid)]
            if (px - x) ** 2 + (py - cy) ** 2 <= s(11) ** 2:
                return ("card", side, iid)
            if x0 <= x <= x1 and y0 <= cy <= y1:
                if x1 - s(30) <= x <= x1 and y0 <= cy <= y0 + s(30):
                    return ("x", side, iid)
                return ("card", side, iid)
        for side, (x0, y0, x1, y1) in self.adds:
            if x0 <= x <= x1 and y0 <= cy <= y1:
                return ("add", side)
        for link, pts in self.wires:
            mx, my = pts[len(pts) // 2]
            if (mx - x) ** 2 + (my - cy) ** 2 <= s(13) ** 2:
                return ("wirex", link.s, link.t)
        best, bestd = None, float(s(7))
        for link, pts in self.wires:
            for a, b in zip(pts, pts[1:]):
                d = seg_dist(x, cy, a, b)
                if d < bestd:
                    best, bestd = ("wire", link.s, link.t), d
        return best

    def _set_hover(self, h: tuple | None) -> None:
        if h != self.hover:
            self.hover = h
            self.configure(cursor="hand2" if h else "")
            self.redraw()

    def _motion(self, e: tk.Event) -> None:
        if self.app.busy:
            self._set_hover(None)
            return
        self._set_hover(self._hit(e.x, e.y))

    def _leave(self, e: tk.Event) -> None:
        if not self.drag:
            self._set_hover(None)

    def _press(self, e: tk.Event) -> None:
        self.focus_set()
        if self.app.busy:
            return
        h = self._hit(e.x, e.y)
        self.press = (h, e.x, e.y)
        if h and h[0] == "card":
            self.drag = {"side": h[1], "id": h[2], "x": e.x, "y": e.y + self.yoff, "active": False}

    def _b1motion(self, e: tk.Event) -> None:
        if not self.drag or self.app.busy:
            return
        s = self.app.th.s
        if not self.drag["active"] and self.press and abs(e.x - self.press[1]) + abs(e.y - self.press[2]) > s(6):
            self.drag["active"] = True
            self.selected = None
        if self.drag["active"]:
            self.drag["x"], self.drag["y"] = e.x, e.y + self.yoff
            h = self._hit(e.x, e.y)
            other = "dst" if self.drag["side"] == "src" else "src"
            self.drop = (h[1], h[2]) if h and h[0] in ("card", "x") and h[1] == other else None
            self.configure(cursor="crosshair")
            self.redraw()

    def _release(self, e: tk.Event) -> None:
        if self.ignore_release:
            self.ignore_release = False
            self.drag = self.press = None
            return
        if self.app.busy:
            return
        drag, press = self.drag, self.press
        self.drag = self.press = None
        if drag and drag["active"]:
            drop = self.drop
            self.drop = None
            if drop:
                s_id, t_id = (drag["id"], drop[1]) if drag["side"] == "src" else (drop[1], drag["id"])
                self.app.connect(s_id, t_id)
            self.configure(cursor="")
            self.redraw()
            return
        h = press[0] if press else None
        if h is None:
            if self.selected:
                self.selected = None
                self.redraw()
            return
        kind = h[0]
        if kind == "add":
            self.app.add_folder(h[1])
        elif kind == "x":
            self.app.remove_folder(h[1], h[2])
        elif kind == "card":
            side, iid = h[1], h[2]
            if self.selected and self.selected[0] != side:
                s_id, t_id = (self.selected[1], iid) if side == "dst" else (iid, self.selected[1])
                self.app.toggle_link(s_id, t_id)
            else:
                self.selected = None if self.selected == (side, iid) else (side, iid)
            self.redraw()
        elif kind == "wirex":
            self.hover = None
            self.app.toggle_link(h[1], h[2])
        elif kind == "wire":
            self._wire_menu(h[1], h[2], e)

    def _double(self, e: tk.Event) -> None:
        if self.app.busy:
            return
        h = self._hit(e.x, e.y)
        if h and h[0] == "card":
            self.ignore_release = True
            self.selected = None
            self.app.change_folder(h[1], h[2])

    def _context(self, e: tk.Event) -> None:
        if self.app.busy:
            return
        h = self._hit(e.x, e.y)
        if not h:
            return
        if h[0] in ("card", "x"):
            self._card_menu(h[1], h[2], e)
        elif h[0] in ("wire", "wirex"):
            self._wire_menu(h[1], h[2], e)

    def _wheel(self, e: tk.Event) -> None:
        self._scroll(-1 if e.delta > 0 else 1)

    def _scroll(self, direction: int) -> None:
        H = self.winfo_height()
        if self.content_h <= H:
            return
        self.yoff = max(0.0, min(self.content_h - H, self.yoff + direction * self.app.th.s(48)))
        self.redraw()

    def _menu(self) -> tk.Menu:
        C, F = self.app.th.C, self.app.th.F
        return tk.Menu(self, tearoff=0, bg=C["card"], fg=C["text"], activebackground=C["accent"],
                       activeforeground=C["on_accent"], bd=0, relief="flat", font=F["body"],
                       selectcolor=C["accent"])

    def _card_menu(self, side: str, iid: str, e: tk.Event) -> None:
        app = self.app
        folder = app.folder(side, iid)
        if not folder:
            return
        m = self._menu()
        m.add_command(label=T("menu_change"), command=lambda: app.change_folder(side, iid))
        m.add_command(label=T("menu_open"), command=lambda: open_in_explorer(folder.path))
        m.add_separator()
        m.add_command(label=T("menu_connect_all_dst") if side == "src" else T("menu_connect_all_src"),
                      command=lambda: app.connect_all(side, iid))
        m.add_command(label=T("menu_disconnect_all"), command=lambda: app.disconnect_all(side, iid))
        m.add_separator()
        m.add_command(label=T("menu_remove"), command=lambda: app.remove_folder(side, iid))
        m.tk_popup(e.x_root, e.y_root)

    def _wire_menu(self, s_id: str, t_id: str, e: tk.Event) -> None:
        app = self.app
        link = app.link(s_id, t_id)
        src = app.folder("src", s_id)
        if not link or not src:
            return
        m = self._menu()
        var = tk.IntVar(m, value=1 if link.subfolder else 0)
        on = tk.BooleanVar(m, value=link.enabled)
        m.add_radiobutton(label=T("wire_mode_contents"), variable=var, value=0,
                          command=lambda: app.set_link(link, subfolder=False))
        m.add_radiobutton(label=T("wire_mode_subfolder", name=engine.folder_name(src.path)), variable=var, value=1,
                          command=lambda: app.set_link(link, subfolder=True))
        m.add_separator()
        m.add_checkbutton(label=T("wire_enabled"), variable=on, command=lambda: app.set_link(link, enabled=on.get()))
        m.add_command(label=T("wire_remove"), command=lambda: app.toggle_link(s_id, t_id))
        setattr(m, "_vars", (var, on))
        m.tk_popup(e.x_root, e.y_root)


class App:
    def __init__(self, root: tk.Tk, start_folder: str | None = None):
        self.root = root
        self.sources: list[Folder] = []
        self.targets: list[Folder] = []
        self.links: list[Link] = []
        self.opts = Options()
        self.settings = dict(DEFAULT_SETTINGS)
        self.geometry = ""
        self._next_id = 1
        self.busy = False
        self.events: queue.Queue = queue.Queue()
        self.cancel_ev = threading.Event()
        self.pause_ev = threading.Event()
        self.decision_ev = threading.Event()
        self.decision = False
        self.worker: threading.Thread | None = None
        self.closing = False
        self.watch = PathWatcher()
        self._save_job: str | None = None
        self.last_report: engine.Report | None = None
        self.nothing_to_do = False
        self.after_action = "none"

        self.load()
        i18n.set_language(self.settings.get("language") or i18n.detect_language())
        if start_folder:
            self._add_path("src", start_folder)
        self.th = self._theme()
        self.root.title(APP_NAME)
        try:
            self._icon = tk.PhotoImage(master=root, data=ICON_PNG)
            root.iconphoto(True, self._icon)
        except tk.TclError:
            pass
        self._apply_geometry()
        self.build()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.bind_all("<Escape>", self._escape)
        self.watch.check([f.path for f in self.sources + self.targets])
        root.after(60, self._poll)
        root.after(20000, self._recheck)

    def _new_id(self, prefix: str) -> str:
        self._next_id += 1
        return f"{prefix}{self._next_id}"

    def load(self) -> None:
        data: dict = {}
        try:
            if os.path.exists(CONFIG_PATH):
                with open(CONFIG_PATH, encoding="utf-8") as f:
                    data = json.load(f)
            else:
                legacy = os.path.join(APP_DIR, "config.json")
                if os.path.exists(legacy):
                    with open(legacy, encoding="utf-8") as f:
                        old = json.load(f)
                    data = {"targets": [{"path": p} for p in old.get("destinations", []) if isinstance(p, str)],
                            "options": {"mode": "update",
                                        "open_when_done": bool(old.get("open_on_success", False))}}
        except (OSError, ValueError, TypeError, AttributeError):
            logging.exception("Could not read settings")
            data = {}
        if not isinstance(data, dict):
            data = {}
        st = data.get("settings", {})
        if isinstance(st, dict):
            for k, v in DEFAULT_SETTINGS.items():
                if isinstance(st.get(k), type(v)):
                    self.settings[k] = st[k]
        self.opts = Options.from_dict(data.get("options"))
        self.geometry = data.get("window", "") if isinstance(data.get("window"), str) else ""
        ids: dict[str, str] = {}
        for side, lst in (("sources", self.sources), ("targets", self.targets)):
            for f in data.get(side, []) or []:
                if isinstance(f, dict) and isinstance(f.get("path"), str) and f["path"].strip():
                    nid = self._new_id("s" if side == "sources" else "t")
                    if isinstance(f.get("id"), str):
                        ids[f["id"]] = nid
                    lst.append(Folder(nid, f["path"]))
        for l in data.get("links", []) or []:
            if isinstance(l, dict) and l.get("s") in ids and l.get("t") in ids:
                self.links.append(Link(ids[l["s"]], ids[l["t"]], bool(l.get("subfolder", False)),
                                       bool(l.get("enabled", True))))
        if len(self.sources) == 1:
            for t in self.targets:
                if not self.link(self.sources[0].id, t.id) and not data.get("links"):
                    self.links.append(Link(self.sources[0].id, t.id))

    def save(self) -> None:
        self._save_job = None
        data = {
            "app": APP_NAME, "version": APP_VERSION,
            "settings": self.settings,
            "options": self.opts.to_dict(),
            "sources": [{"id": f.id, "path": f.path} for f in self.sources],
            "targets": [{"id": f.id, "path": f.path} for f in self.targets],
            "links": [{"s": l.s, "t": l.t, "subfolder": l.subfolder, "enabled": l.enabled} for l in self.links],
            "window": self.root.geometry() if self.root.state() == "normal" else self.geometry,
        }
        try:
            tmp = CONFIG_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            os.replace(tmp, CONFIG_PATH)
        except OSError:
            logging.exception("Could not save settings")

    def save_later(self) -> None:
        if self._save_job:
            self.root.after_cancel(self._save_job)
        self._save_job = self.root.after(600, self.save)

    def _apply_geometry(self) -> None:
        th = self.th
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.minsize(min(th.s(940), sw - 40), min(th.s(680), sh - 80))
        if self.geometry:
            try:
                self.root.geometry(self.geometry)
                return
            except tk.TclError:
                pass
        w, h = min(th.s(1160), int(sw * 0.9)), min(th.s(820), int(sh * 0.88))
        self.root.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(0, (sh - h) // 3)}")

    def _theme(self) -> Theme:
        mode = self.settings.get("theme", "system")
        return Theme(self.root, system_theme() if mode == "system" else mode)

    def folder(self, side: str, iid: str) -> Folder | None:
        for f in (self.sources if side == "src" else self.targets):
            if f.id == iid:
                return f
        return None

    def link(self, s_id: str, t_id: str) -> Link | None:
        return next((l for l in self.links if l.s == s_id and l.t == t_id), None)

    def changed(self) -> None:
        self.board.redraw()
        self._idle_status()
        self.save_later()

    def _add_path(self, side: str, path: str) -> Folder | None:
        path = os.path.normpath(path)
        lst = self.sources if side == "src" else self.targets
        for f in lst:
            if engine.norm(f.path) == engine.norm(path):
                return f
        f = Folder(self._new_id("s" if side == "src" else "t"), path)
        lst.append(f)
        other = self.targets if side == "src" else self.sources
        if len(other) == 1:
            s_id, t_id = (f.id, other[0].id) if side == "src" else (other[0].id, f.id)
            self.links.append(Link(s_id, t_id))
        return f

    def add_folder(self, side: str) -> None:
        path = filedialog.askdirectory(parent=self.root, mustexist=True,
                                       title=T("pick_source") if side == "src" else T("pick_target"))
        if path:
            self._add_path(side, path)
            self.watch.check([path])
            self.changed()

    def change_folder(self, side: str, iid: str) -> None:
        f = self.folder(side, iid)
        if not f:
            return
        init = f.path if os.path.isdir(f.path) else None
        path = filedialog.askdirectory(parent=self.root, mustexist=True, initialdir=init,
                                       title=T("pick_source") if side == "src" else T("pick_target"))
        if path:
            f.path = os.path.normpath(path)
            self.watch.check([f.path])
            self.changed()

    def remove_folder(self, side: str, iid: str) -> None:
        if side == "src":
            self.sources = [f for f in self.sources if f.id != iid]
            self.links = [l for l in self.links if l.s != iid]
        else:
            self.targets = [f for f in self.targets if f.id != iid]
            self.links = [l for l in self.links if l.t != iid]
        if self.board.selected == (side, iid):
            self.board.selected = None
        self.board.hover = None
        self.changed()

    def connect(self, s_id: str, t_id: str) -> None:
        if not self.link(s_id, t_id):
            self.links.append(Link(s_id, t_id))
            self.changed()

    def toggle_link(self, s_id: str, t_id: str) -> None:
        l = self.link(s_id, t_id)
        if l:
            self.links.remove(l)
        else:
            self.links.append(Link(s_id, t_id))
        self.changed()

    def set_link(self, link: Link, **kw) -> None:
        for k, v in kw.items():
            setattr(link, k, v)
        self.changed()

    def connect_all(self, side: str, iid: str) -> None:
        for other in (self.targets if side == "src" else self.sources):
            s_id, t_id = (iid, other.id) if side == "src" else (other.id, iid)
            if not self.link(s_id, t_id):
                self.links.append(Link(s_id, t_id))
        self.changed()

    def disconnect_all(self, side: str, iid: str) -> None:
        self.links = [l for l in self.links if (l.s if side == "src" else l.t) != iid]
        self.changed()

    def jobs(self) -> list[Job]:
        out = []
        for l in self.links:
            s, t = self.folder("src", l.s), self.folder("dst", l.t)
            if s and t and l.enabled:
                out.append(Job(s.path, t.path, l.subfolder))
        return out

    def build(self) -> None:
        th = self.th
        C, F, s = th.C, th.F, th.s
        root = self.root
        for w in root.winfo_children():
            w.destroy()
        root.configure(bg=C["bg"])
        dark_titlebar(root, th.mode == "dark")
        self._style_ttk()

        outer = tk.Frame(root, bg=C["bg"], padx=s(22), pady=s(16))
        outer.pack(fill="both", expand=True)

        head = tk.Frame(outer, bg=C["bg"])
        head.pack(fill="x", pady=(0, s(14)))
        try:
            img = tk.PhotoImage(master=root, data=ICON_PNG)
            factor = max(1, round(img.width() / s(34)))
            self._logo = img.subsample(factor, factor)
            tk.Label(head, image=self._logo, bg=C["bg"]).pack(side="left", padx=(0, s(12)))
        except tk.TclError:
            pass
        titles = tk.Frame(head, bg=C["bg"])
        titles.pack(side="left")
        tk.Label(titles, text=APP_NAME, bg=C["bg"], fg=C["text"], font=F["h1"]).pack(anchor="w")
        tk.Label(titles, text=T("tagline"), bg=C["bg"], fg=C["muted"], font=F["small"]).pack(anchor="w")
        RoundButton(head, th, "⚙  " + T("settings"), self.open_settings, kind="ghost", font=F["body"]).pack(side="right")

        self.status_box = tk.Frame(outer, bg=C["panel"], highlightthickness=1, highlightbackground=C["border"],
                                   padx=s(18), pady=s(12))
        row = tk.Frame(self.status_box, bg=C["panel"])
        row.pack(fill="x")
        self.lbl_status = tk.Label(row, text="", bg=C["panel"], fg=C["text"], font=F["title"], anchor="w")
        self.lbl_status.pack(side="left")
        self.lbl_right = tk.Label(row, text="", bg=C["panel"], fg=C["muted"], font=F["small"], anchor="e")
        self.lbl_right.pack(side="right")
        self.bar = ProgressBar(self.status_box, th, C["panel"])
        self.bar.pack(fill="x", pady=(s(8), s(6)))
        self.lbl_detail = tk.Label(self.status_box, text="", bg=C["panel"], fg=C["muted"], font=F["small"], anchor="w")
        self.lbl_detail.pack(fill="x")

        self.controls = tk.Frame(outer, bg=C["bg"])
        self.controls.pack(side="bottom", fill="x", pady=(s(14), 0))
        right = tk.Frame(self.controls, bg=C["bg"])
        right.pack(side="right", fill="y")
        self.btn_pause = RoundButton(right, th, T("pause"), self.toggle_pause, kind="secondary",
                                     minwidth=130, height=78, radius=14)
        self.btn_copy = RoundButton(right, th, T("copy").upper(), self.on_copy, kind="primary",
                                    font=F["big"], minwidth=220, height=78, radius=14)
        self.btn_copy.pack(side="right")
        self.tiles: dict[str, ModeTile] = {
            "update": ModeTile(self.controls, th, T("mode_update"), T("mode_update_sub"), "update",
                               self.opts.mode == "update", lambda: self.set_mode("update")),
            "archive": ModeTile(self.controls, th, T("mode_archive"), T("mode_archive_sub"), "archive",
                                self.opts.mode == "archive", lambda: self.set_mode("archive")),
        }
        tile_w = max(t.natural_width() for t in self.tiles.values())
        for t in self.tiles.values():
            t.fix_width(tile_w)
            t.pack(side="left", padx=(0, s(10)))

        self.board = Board(outer, self)
        self.board.pack(fill="both", expand=True)

        self.bar.set(0)
        self._idle_status()

    def _style_ttk(self) -> None:
        C, F, s = self.th.C, self.th.F, self.th.s
        st = ttk.Style(self.root)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure("W.Treeview", background=C["card"], fieldbackground=C["card"], foreground=C["text"],
                     bordercolor=C["border"], lightcolor=C["card"], darkcolor=C["card"], borderwidth=0,
                     rowheight=s(26), font=F["small"])
        st.map("W.Treeview", background=[("selected", C["sel"])], foreground=[("selected", C["text"])])
        st.configure("W.Treeview.Heading", background=C["panel"], foreground=C["muted"], relief="flat",
                     font=F["caps"], borderwidth=0, lightcolor=C["panel"], darkcolor=C["panel"], bordercolor=C["border"])
        st.map("W.Treeview.Heading", background=[("active", C["card_hi"])])
        st.configure("W.Vertical.TScrollbar", background=C["card_hi"], troughcolor=C["panel"], bordercolor=C["panel"],
                     arrowcolor=C["muted"], lightcolor=C["card_hi"], darkcolor=C["card_hi"], relief="flat",
                     gripcount=0)
        st.map("W.Vertical.TScrollbar", background=[("active", C["border_hi"])])

    def rebuild(self) -> None:
        self.th = self._theme()
        self.build()

    def mode_color(self) -> str:
        return self.th.C["dst"]

    def bar_gradient(self) -> tuple[str, str]:
        return self.th.C["src"], self.th.C["dst"]

    def set_mode(self, mode: str) -> None:
        self.opts.mode = mode
        for m, tile in self.tiles.items():
            tile.set(selected=m == mode)
        self.save_later()

    def _filters_label(self) -> str:
        n = len([p for p in self.opts.excludes if p.strip() and not p.strip().startswith("#")])
        return f"{T('opt_filters')} ({n})"

    def _show_status(self, show: bool) -> None:
        if show:
            if not self.status_box.winfo_ismapped():
                self.status_box.pack(side="bottom", fill="x", pady=(self.th.s(12), 0), before=self.board)
        else:
            self.status_box.pack_forget()

    def _idle_status(self) -> None:
        if self.busy:
            return
        self.btn_copy.set(enabled=bool(self.jobs()))
        if self.last_report is None:
            self._show_status(False)

    def on_copy(self) -> None:
        if self.busy:
            self.cancel()
        elif self.jobs():
            self.start("copy")

    def toggle_pause(self) -> None:
        if not self.busy:
            return
        if self.pause_ev.is_set():
            self.pause_ev.clear()
            self.btn_pause.set(text=T("pause"))
            self.bar.color = self.mode_color()
        else:
            self.pause_ev.set()
            self.btn_pause.set(text=T("resume"))
            self.bar.color = self.th.C["warn"]
            self.lbl_status.configure(text=T("paused"))
        self.bar.draw()

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.btn_copy.set(text=(T("cancel") if busy else T("copy")).upper(), kind="secondary" if busy else "primary",
                          enabled=True)
        if busy:
            self.btn_pause.set(text=T("pause"))
            self.btn_pause.pack(side="right", padx=(0, self.th.s(10)))
        else:
            self.btn_pause.pack_forget()
        for t in self.tiles.values():
            t.set(enabled=not busy)
        self.board.hover = None
        self.board.redraw()

    def start(self, mode: str) -> None:
        if self.worker and self.worker.is_alive():
            return
        jobs = self.jobs()
        if not jobs:
            self.message(T("nothing_title"), T("err_no_links"))
            return
        self.after_action = "none"
        self.cancel_ev.clear()
        self.pause_ev.clear()
        self.decision_ev.clear()
        self.decision = False
        self.last_report = None
        self.set_busy(True)
        self._show_status(True)
        self.lbl_status.configure(text=T("checking"), fg=self.th.C["text"])
        self.lbl_detail.configure(text="")
        self.lbl_right.configure(text="")
        self.bar.color = self.mode_color()
        self.bar.busy()
        opts = Options.from_dict(self.opts.to_dict()).apply_mode()
        ask = True
        self.worker = threading.Thread(target=self._work, args=(mode, jobs, opts, ask), daemon=True)
        self.worker.start()

    def cancel(self) -> None:
        self.cancel_ev.set()
        self.pause_ev.clear()
        self.decision = False
        self.decision_ev.set()
        self.lbl_status.configure(text=T("cancelling"))

    def emit(self, kind: str, **data) -> None:
        self.events.put((kind, data))

    def _work(self, mode: str, jobs: list[Job], opts: Options, ask: bool) -> None:
        awake(True)
        runner = None
        try:
            errors, warnings = engine.validate(jobs, opts)
            if errors:
                self.emit("invalid", errors=errors)
                return
            plans = engine.plan_all(jobs, opts, self.cancel_ev, self.emit)
            warnings += engine.space_warnings(plans)
            summary = engine.total_summary(plans)
            if (mode != "preview" and summary["work"] == 0 and summary["errors"] == 0 and not warnings
                    and summary["target_newer"] == 0):
                self.emit("uptodate", summary=summary)
                return
            if mode == "preview" or ask or summary["delete"] or warnings:
                self.emit("review", plans=plans, warnings=warnings, summary=summary, mode=mode)
                while not self.decision_ev.wait(0.2):
                    if self.cancel_ev.is_set():
                        raise engine.Cancelled
                if not self.decision:
                    self.emit("aborted")
                    return
            self.emit("phase", phase="copy")
            runner = engine.Runner(plans, opts, self.cancel_ev, self.pause_ev, self.emit)
            report = runner.run()
            self.emit("done", report=report, open=opts.open_when_done)
        except engine.Cancelled:
            self.emit("cancelled", report=runner.report if runner else None)
        except Exception as exc:
            logging.exception("Fatal error")
            self.emit("fatal", message=str(exc))
        finally:
            awake(False)

    def _poll(self) -> None:
        try:
            if self.watch.drain() and hasattr(self, "board"):
                self.board.redraw()
            last_progress = None
            for _ in range(300):
                try:
                    kind, data = self.events.get_nowait()
                except queue.Empty:
                    break
                if kind == "progress":
                    last_progress = data
                    continue
                self._handle(kind, data)
            if last_progress and self.busy:
                self._progress(last_progress)
        except Exception:
            logging.exception("UI event error")
        finally:
            if self.closing and not (self.worker and self.worker.is_alive()):
                self.save()
                self.root.destroy()
            else:
                self.root.after(60, self._poll)

    def _recheck(self) -> None:
        if not self.busy and not self.closing:
            self.watch.check([f.path for f in self.sources + self.targets])
        self.root.after(20000, self._recheck)

    def _handle(self, kind: str, d: dict) -> None:
        C = self.th.C
        if kind == "phase":
            ph = d.get("phase")
            if ph == "scan_src":
                self.lbl_status.configure(text=T("scanning_src", n=fmt_n(d.get("count", 0))))
                self.lbl_detail.configure(text=ellipsize(d.get("path", ""), self.th.F["small"],
                                                         self.lbl_detail.winfo_width() - 10, middle=True))
            elif ph == "scan_dst":
                self.lbl_status.configure(text=T("scanning_dst", n=fmt_n(d.get("count", 0))))
                self.lbl_detail.configure(text=ellipsize(d.get("path", ""), self.th.F["small"],
                                                         self.lbl_detail.winfo_width() - 10, middle=True))
            elif ph == "plan":
                self.lbl_right.configure(text=T("comparing", i=d["index"], n=d["total"]))
            elif ph == "copy":
                self.lbl_status.configure(text=T("copying"))
                self.bar.set(0, self.mode_color())
        elif kind == "file":
            name = f"{d['rel']}  →  {engine.folder_name(d['target'])}"
            self.lbl_detail.configure(text=ellipsize(name, self.th.F["small"], self.lbl_detail.winfo_width() - 10,
                                                     middle=True))
        elif kind == "invalid":
            self._finish()
            self._show_status(True)
            self.lbl_status.configure(text=T("not_started"), fg=C["danger"])
            self.message(T("check_setup"), "\n\n".join("• " + T(k, **p) for k, p in d["errors"]), danger=True)
        elif kind == "review":
            self.bar.stop()
            self.bar.set(0)
            self.lbl_status.configure(text=T("review_waiting"))
            ReviewDialog(self, d["plans"], d["warnings"], d["summary"], d["mode"])
        elif kind == "aborted":
            self._finish()
            if self.nothing_to_do:
                self.last_report = engine.Report()
                self._show_status(True)
                self.bar.set(1, C["ok"])
                self.lbl_status.configure(text=T("uptodate"), fg=C["ok"])
                self.lbl_detail.configure(text="")
                self.lbl_right.configure(text="")
        elif kind == "uptodate":
            self._finish()
            self._show_status(True)
            self.bar.set(1, C["ok"])
            self.lbl_status.configure(text=T("uptodate"), fg=C["ok"])
            self.lbl_detail.configure(text=T("uptodate_detail", n=fmt_n(d["summary"]["unchanged"])))
            self.last_report = engine.Report()
        elif kind == "done":
            r: engine.Report = d["report"]
            self.last_report = r
            self._finish()
            self._show_status(True)
            ok = r.failed == 0
            self.bar.set(1, C["ok"] if ok else C["warn"])
            self.lbl_status.configure(text=T("done") if ok else T("done_errors", n=fmt_n(r.failed)),
                                      fg=C["ok"] if ok else C["warn"])
            self.lbl_detail.configure(text=self._report_line(r))
            self.lbl_right.configure(text=T("took", t=fmt_time(r.seconds)))
            logging.info("Run finished: %s", self._report_line(r))
            self.notify(ok)
            if r.failed:
                self.report_dialog(r)
                return
            action = self.after_action
            if d.get("open") and action == "none":
                for p in r.dest_roots:
                    open_in_explorer(p)
            if action == "close":
                self.root.after(800, self.on_close)
            elif action == "shutdown":
                ShutdownDialog(self)
        elif kind == "cancelled":
            partial: engine.Report | None = d.get("report")
            self._finish()
            self._show_status(True)
            self.bar.set(self.bar.value, C["faint"])
            self.lbl_status.configure(text=T("cancelled"), fg=C["muted"])
            self.lbl_detail.configure(text=self._report_line(partial) if partial else "")
        elif kind == "fatal":
            self.notify(False)
            self._finish()
            self._show_status(True)
            self.bar.set(0)
            self.lbl_status.configure(text=T("failed"), fg=C["danger"])
            self.message(T("failed"), d["message"] + "\n\n" + T("see_log", path=LOG_PATH), danger=True)

    def _progress(self, d: dict) -> None:
        tb, db = d["total_bytes"], d["done_bytes"]
        frac = db / tb if tb else (d["done_items"] / d["total_items"] if d["total_items"] else 1)
        if not self.pause_ev.is_set():
            self.bar.set(frac, gradient=self.bar_gradient())
            self.lbl_status.configure(text=T("copying_pct", p=f"{frac * 100:.0f}"))
        parts = [T("of", a=fmt_bytes(db), b=fmt_bytes(tb))]
        if d["speed"]:
            parts.append(f"{fmt_bytes(d['speed'])}/s")
        if d["eta"] is not None:
            parts.append(T("left", t=fmt_time(d["eta"])))
        self.lbl_right.configure(text="  ·  ".join(parts) + f"  ·  {fmt_n(d['done_items'])} / {fmt_n(d['total_items'])}")

    def _report_line(self, r: engine.Report) -> str:
        bits = [T("r_new", n=fmt_n(r.new)), T("r_updated", n=fmt_n(r.updated))]
        if r.deleted:
            bits.append(T("r_removed", n=fmt_n(r.deleted)))
        bits.append(T("r_unchanged", n=fmt_n(r.unchanged)))
        if r.target_newer:
            bits.append(T("r_target_newer", n=fmt_n(r.target_newer)))
        if r.failed:
            bits.append(T("r_errors", n=fmt_n(r.failed)))
        bits.append(fmt_bytes(r.bytes))
        return "  ·  ".join(bits)

    def _finish(self) -> None:
        self.bar.stop()
        self.set_busy(False)
        self.lbl_status.configure(fg=self.th.C["text"])
        self._idle_status()

    def notify(self, ok: bool) -> None:
        if not self.settings.get("notify", True):
            return
        if IS_WIN:
            try:
                import ctypes
                import winsound
                winsound.MessageBeep(0x00000040 if ok else 0x00000030)

                class FLASHWINFO(ctypes.Structure):
                    _fields_ = [("cbSize", ctypes.c_uint), ("hwnd", ctypes.c_void_p), ("dwFlags", ctypes.c_uint),
                                ("uCount", ctypes.c_uint), ("dwTimeout", ctypes.c_uint)]

                hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
                info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 0x03 | 0x0C, 0, 0)
                ctypes.windll.user32.FlashWindowEx(ctypes.byref(info))
            except Exception:
                logging.exception("Notification failed")
        else:
            self.root.bell()

    def decide(self, go: bool, nothing: bool = False) -> None:
        self.nothing_to_do = nothing
        self.decision = go
        self.decision_ev.set()
        if go:
            self.lbl_status.configure(text=T("copying"))
            self.bar.busy()

    def _escape(self, e: tk.Event) -> None:
        if hasattr(self, "board") and self.board.selected:
            self.board.selected = None
            self.board.redraw()

    def on_close(self) -> None:
        if self.worker and self.worker.is_alive():
            if not self.confirm(T("quit_title"), T("quit_running"), T("quit_cancel"), danger=True):
                return
            self.closing = True
            self.cancel()
        else:
            self.save()
            self.root.destroy()

    def message(self, title: str, text: str, danger: bool = False) -> None:
        d = Dialog(self, title)
        d.heading(title)
        d.label(d.body, text, fg=self.th.C["danger"] if danger else None, pady=(self.th.s(10), 0))
        RoundButton(d.footer, self.th, T("ok"), d.close, kind="primary", minwidth=90).pack(side="right")
        d.show()
        d.wait_window()

    def confirm(self, title: str, text: str, ok: str, danger: bool = False, checkbox: str | None = None) -> bool:
        result = {"ok": False, "check": False}
        d = Dialog(self, title)
        d.heading(title)
        d.label(d.body, text, pady=(self.th.s(10), 0))
        chk = None
        if checkbox:
            chk = Chip(d.body, self.th, checkbox, False, lambda v: None)
            chk.pack(anchor="w", pady=(self.th.s(14), 0))

        def go() -> None:
            result["ok"] = True
            result["check"] = bool(chk and chk.value)
            d.close()

        RoundButton(d.footer, self.th, ok, go, kind="danger" if danger else "primary", minwidth=90).pack(side="right")
        RoundButton(d.footer, self.th, T("cancel"), d.close, kind="ghost").pack(side="right", padx=(0, self.th.s(8)))
        d.show()
        d.wait_window()
        self._confirm_check = result["check"]
        return result["ok"]

    def report_dialog(self, r: engine.Report) -> None:
        th = self.th
        d = Dialog(self, T("done_errors", n=fmt_n(r.failed)), width=640)
        d.heading(T("done_errors", n=fmt_n(r.failed)), self._report_line(r))
        box = tk.Text(d.body, height=12, width=80, bg=th.C["entry"], fg=th.C["text"], font=th.F["mono"],
                      relief="flat", highlightthickness=1, highlightbackground=th.C["border"], wrap="none",
                      padx=th.s(10), pady=th.s(8))
        box.insert("1.0", "\n".join(r.errors[:2000]))
        box.configure(state="disabled")
        box.pack(fill="both", expand=True, pady=(th.s(14), 0))
        RoundButton(d.footer, th, T("ok"), d.close, kind="primary", minwidth=90).pack(side="right")
        RoundButton(d.footer, th, T("open_log"), lambda: open_in_explorer(LOG_PATH), kind="ghost").pack(side="left")
        d.show()

    def dlg_filters(self) -> None:
        th = self.th
        C = th.C
        d = Dialog(self, T("opt_filters"), width=560)
        d.heading(T("filters_title"), T("filters_desc"))
        box = tk.Text(d.body, height=12, width=60, bg=C["entry"], fg=C["text"], insertbackground=C["text"],
                      font=th.F["mono"], relief="flat", highlightthickness=1, highlightbackground=C["border"],
                      highlightcolor=C["accent"], padx=th.s(10), pady=th.s(8), undo=True)
        box.insert("1.0", "\n".join(self.opts.excludes))
        box.pack(fill="both", expand=True, pady=(th.s(14), th.s(10)))
        row = tk.Frame(d.body, bg=C["bg"])
        row.pack(fill="x")

        def lines() -> list[str]:
            return [x.strip() for x in box.get("1.0", "end").splitlines() if x.strip()]

        def add_editor() -> None:
            cur = lines()
            box.delete("1.0", "end")
            box.insert("1.0", "\n".join(cur + [p for p in engine.EDITOR_CACHE_EXCLUDES if p not in cur]))

        def defaults() -> None:
            box.delete("1.0", "end")
            box.insert("1.0", "\n".join(engine.DEFAULT_EXCLUDES))

        def save() -> None:
            self.opts.excludes = lines()
            self.save_later()
            d.close()

        RoundButton(row, th, "+ " + T("filters_editor"), add_editor, kind="secondary", font=th.F["body"]).pack(side="left")
        RoundButton(row, th, T("filters_defaults"), defaults, kind="ghost", font=th.F["body"]).pack(side="left",
                                                                                                   padx=(th.s(8), 0))
        RoundButton(d.footer, th, T("save"), save, kind="primary", minwidth=90).pack(side="right")
        RoundButton(d.footer, th, T("cancel"), d.close, kind="ghost").pack(side="right", padx=(0, th.s(8)))
        d.show()
        box.focus_set()
        d.wait_window()

    def open_settings(self) -> None:
        if self.busy:
            return
        SettingsDialog(self)


class SettingsDialog(Dialog):
    def __init__(self, app: App):
        super().__init__(app, T("settings"), width=820)
        th = self.th
        C, F, s = th.C, th.F, th.s
        o = app.opts
        self.heading(T("settings"))
        cols = tk.Frame(self.body, bg=C["bg"])
        cols.pack(fill="both", expand=True, pady=(s(16), 0))
        left = tk.Frame(cols, bg=C["bg"])
        left.pack(side="left", fill="both", padx=(0, s(14)), anchor="n")
        right = tk.Frame(cols, bg=C["bg"])
        right.pack(side="left", fill="both", expand=True, anchor="n")

        g = self._group(left, T("language"))
        self.langs = i18n.available()
        lb_frame = tk.Frame(g, bg=C["border"], padx=1, pady=1)
        lb_frame.pack(fill="x")
        self.lb = tk.Listbox(lb_frame, height=9, bg=C["entry"], fg=C["text"], selectbackground=C["sel"],
                             selectforeground=C["text"], font=F["body"], activestyle="none", relief="flat",
                             highlightthickness=0, bd=0, exportselection=False, width=26)
        sb = ttk.Scrollbar(lb_frame, orient="vertical", command=self.lb.yview, style="W.Vertical.TScrollbar")
        self.lb.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.lb.pack(side="left", fill="both", expand=True)
        for i, (code, native, english) in enumerate(self.langs):
            self.lb.insert("end", f"  {native}" + (f"   ·  {english}" if english != native else ""))
            if code == i18n.current():
                self.lb.selection_set(i)
                self.lb.see(i)
        self.lb.bind("<<ListboxSelect>>", lambda e: self._language())

        g = self._group(left, T("appearance"))
        self.themes = ["system", "dark", "light"]
        Segmented(g, th, [T("theme_system"), T("theme_dark"), T("theme_light")],
                  self.themes.index(app.settings.get("theme", "system")), self._theme, bg=C["panel"],
                  font=F["body"], equal=True).pack(anchor="w")
        tk.Label(left, text=f"{APP_NAME} {APP_VERSION}", bg=C["bg"], fg=C["faint"], font=F["small"],
                 anchor="w").pack(fill="x", pady=(s(4), 0))

        g = self._group(right, T("sec_verify"))
        self.sw_verify = Switch(g, th, T("opt_verify"), o.verify, self._verify_on, bg=C["panel"])
        self.sw_verify.pack(anchor="w")
        self.verify_modes = ["size", "hash"]
        self.seg_verify = Segmented(g, th, [T("verify_quick"), T("verify_thorough")],
                                    self.verify_modes.index(o.verify_mode), self._verify_mode, bg=C["panel"],
                                    font=F["body"], equal=True)
        self.seg_verify.pack(anchor="w", pady=(s(8), 0))
        self.lbl_verify = tk.Label(g, text="", bg=C["panel"], fg=C["muted"], font=F["small"], justify="left",
                                   anchor="nw", wraplength=s(380), height=3)
        self.lbl_verify.pack(fill="x", pady=(s(6), 0))

        g = self._group(right, T("sec_files"))
        frow = tk.Frame(g, bg=C["panel"])
        frow.pack(fill="x")
        self.sw_filters = Switch(frow, th, app._filters_label(), o.filters_on,
                                 lambda v: self._set("filters_on", v), bg=C["panel"])
        self.sw_filters.pack(side="left")
        RoundButton(frow, th, T("filters_edit"), self._edit_filters, kind="ghost", font=F["small"], padx=10, pady=4,
                    bg=C["panel"]).pack(side="right")
        Switch(g, th, T("opt_empty"), o.empty_dirs, lambda v: self._set("empty_dirs", v),
               bg=C["panel"]).pack(anchor="w", pady=(s(6), 0))
        Switch(g, th, T("opt_open"), o.open_when_done, lambda v: self._set("open_when_done", v),
               bg=C["panel"]).pack(anchor="w", pady=(s(6), 0))
        Switch(g, th, T("opt_notify"), bool(app.settings.get("notify", True)), self._notify,
               bg=C["panel"]).pack(anchor="w", pady=(s(6), 0))
        row = tk.Frame(g, bg=C["panel"])
        row.pack(fill="x", pady=(s(10), 0))
        tk.Label(row, text=T("tolerance"), bg=C["panel"], fg=C["muted"], font=F["small"]).pack(side="left")
        tk.Label(row, text=T("seconds"), bg=C["panel"], fg=C["muted"], font=F["small"]).pack(side="right")
        self.tol = tk.Spinbox(row, from_=0, to=10, increment=1, width=4, bg=C["entry"], fg=C["text"],
                              buttonbackground=C["card"], insertbackground=C["text"], relief="flat",
                              highlightthickness=1, highlightbackground=C["border"], font=F["body"],
                              justify="center", command=self._tolerance)
        self.tol.delete(0, "end")
        self.tol.insert(0, str(int(round(o.tolerance_s))))
        self.tol.bind("<KeyRelease>", lambda e: self._tolerance())
        self.tol.pack(side="right", padx=s(8))

        g = self._group(right, T("mode_archive"))
        tk.Label(g, text=T("deleted_files"), bg=C["panel"], fg=C["muted"], font=F["small"],
                 anchor="w").pack(fill="x", pady=(0, s(6)))
        Segmented(g, th, [T("trash_short"), T("perm_short")], 1 if o.mirror_permanent else 0,
                  lambda i: self._set("mirror_permanent", i == 1), bg=C["panel"], font=F["body"],
                  equal=True).pack(anchor="w")

        self._sync_verify()
        RoundButton(self.footer, th, T("close"), self.close, kind="primary", minwidth=100).pack(side="right")
        RoundButton(self.footer, th, T("reset"), self.reset, kind="danger_ghost").pack(side="left")
        self.show()

    def _group(self, parent: tk.Misc, title: str) -> tk.Frame:
        C, F, s = self.th.C, self.th.F, self.th.s
        box = tk.Frame(parent, bg=C["panel"], highlightthickness=1, highlightbackground=C["border"],
                       padx=s(16), pady=s(12))
        box.pack(fill="x", pady=(0, s(12)))
        tk.Label(box, text=title.upper(), bg=C["panel"], fg=C["muted"], font=F["caps"],
                 anchor="w").pack(fill="x", pady=(0, s(8)))
        return box

    def _set(self, name: str, value) -> None:
        setattr(self.app.opts, name, value)
        self.app.save_later()

    def _notify(self, value: bool) -> None:
        self.app.settings["notify"] = value
        self.app.save_later()

    def _verify_on(self, value: bool) -> None:
        self._set("verify", value)
        self._sync_verify()

    def _verify_mode(self, index: int) -> None:
        self._set("verify_mode", self.verify_modes[index])
        self._sync_verify()

    def _sync_verify(self) -> None:
        on = self.app.opts.verify
        self.seg_verify.set_enabled(on)
        text = T("verify_quick_desc") if self.app.opts.verify_mode == "size" else T("verify_thorough_desc")
        self.lbl_verify.configure(text=text, fg=self.th.C["muted"] if on else self.th.C["faint"])

    def _tolerance(self) -> None:
        try:
            value = float(max(0, min(10, int(float(self.tol.get())))))
        except ValueError:
            return
        self._set("tolerance_s", value)

    def _edit_filters(self) -> None:
        app = self.app
        app.dlg_filters()
        self.sw_filters.set_text(app._filters_label())
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def _reopen(self) -> None:
        app = self.app
        self.close()
        app.rebuild()
        app.save()
        SettingsDialog(app)

    def _language(self) -> None:
        sel = self.lb.curselection()
        if not sel or self.langs[sel[0]][0] == i18n.current():
            return
        self.app.settings["language"] = self.langs[sel[0]][0]
        i18n.set_language(self.app.settings["language"])
        self.after_idle(self._reopen)

    def _theme(self, index: int) -> None:
        self.app.settings["theme"] = self.themes[index]
        self.after_idle(self._reopen)

    def reset(self) -> None:
        app = self.app
        if not app.confirm(T("reset_title"), T("reset_text"), T("reset"), danger=True, checkbox=T("reset_folders")):
            return
        clear = getattr(app, "_confirm_check", False)
        app.settings = dict(DEFAULT_SETTINGS)
        app.opts = Options()
        if clear:
            app.sources, app.targets, app.links = [], [], []
        i18n.set_language(i18n.detect_language())
        app.last_report = None
        self._reopen()


class ReviewDialog(Dialog):
    KIND_COLOR = {"new": "ok", "update": "accent", "delete": "danger", "mkdir": "muted", "keep": "faint"}

    def __init__(self, app: App, plans: list[engine.Plan], warnings: list, summary: dict, mode: str):
        super().__init__(app, T("preview_title"), width=860)
        self.resizable(True, True)
        th = self.th
        C, F, s = th.C, th.F, th.s
        self.decided = False
        self.plans = plans
        self.replace_anyway = False
        self.newer_rows: list[str] = []
        self.tree: ttk.Treeview | None = None
        work = summary["work"]
        newer = summary["target_newer"]
        self.work = work
        sub = (T("preview_sub", n=fmt_n(work), size=fmt_bytes(summary["bytes"])) if work
               else (None if newer else T("uptodate")))
        self.heading(T("preview_title") if mode == "preview" else T("confirm_title"), sub)

        tiles = tk.Frame(self.body, bg=C["bg"])
        tiles.pack(fill="x", pady=(s(16), 0))
        for key_, label, col in (("new", T("t_new"), C["ok"]), ("update", T("t_update"), C["accent"]),
                                 ("delete", T("t_delete"), C["danger"]),
                                 ("unchanged", T("t_unchanged"), C["muted"]),
                                 ("target_newer", T("t_target_newer"), C["muted"])):
            if key_ in ("delete", "target_newer") and not summary[key_]:
                continue
            t = tk.Frame(tiles, bg=C["card"], highlightthickness=1, highlightbackground=C["border"],
                         padx=s(14), pady=s(10))
            t.pack(side="left", padx=(0, s(8)), fill="y")
            tk.Label(t, text=fmt_n(summary[key_]), bg=C["card"], fg=col, font=F["h2"]).pack(anchor="w")
            tk.Label(t, text=label, bg=C["card"], fg=C["muted"], font=F["tiny"]).pack(anchor="w")

        for k, p in warnings:
            p = dict(p)
            if "need" in p:
                p["need"], p["free"] = fmt_bytes(p["need"]), fmt_bytes(p["free"])
            self.label(self.body, "⚠  " + T(k, **p), fg=C["warn"], pady=(s(10), 0))
        if summary["delete"]:
            n_del = fmt_n(summary["delete"])
            msg = (T("delete_warn_perm", n=n_del) if app.opts.mirror_permanent
                   else T("delete_warn_trash", n=n_del, dir=engine.TRASH_DIR))
            self.label(self.body, "⚠  " + msg, fg=C["danger"] if app.opts.mirror_permanent else C["warn"],
                       pady=(s(10), 0))
        if summary["errors"]:
            self.label(self.body, "⚠  " + T("scan_errors", n=fmt_n(summary["errors"])), fg=C["warn"], pady=(s(10), 0))
        if newer:
            row = tk.Frame(self.body, bg=C["bg"])
            row.pack(fill="x", pady=(s(12), 0))
            tk.Label(row, text=T("newer_kept", n=fmt_n(newer)), bg=C["bg"], fg=C["muted"],
                     font=F["small"]).pack(side="left")
            Switch(row, th, T("replace_anyway"), False, self._toggle_newer).pack(side="left", padx=(s(14), 0))

        if work or newer:
            frame = tk.Frame(self.body, bg=C["border"], padx=1, pady=1)
            frame.pack(fill="both", expand=True, pady=(s(14), 0))
            cols = ("action", "file", "size", "target")
            tree = ttk.Treeview(frame, columns=cols, show="headings", style="W.Treeview", height=14)
            self.tree = tree
            for c, w in (("action", 110), ("file", 420), ("size", 90), ("target", 200)):
                anchor: Literal["w", "e"] = "e" if c == "size" else "w"
                tree.heading(c, text=T(f"col_{c}").upper(), anchor=anchor)
                tree.column(c, width=s(w), anchor=anchor, stretch=c in ("file", "target"))
            sb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview, style="W.Vertical.TScrollbar")
            tree.configure(yscrollcommand=sb.set)
            sb.pack(side="right", fill="y")
            tree.pack(side="left", fill="both", expand=True)
            for kind, colkey in self.KIND_COLOR.items():
                tree.tag_configure(kind, foreground=C[colkey])
            shown, limit = 0, 4000
            order = {"delete": 0, "update": 1, "new": 2, "mkdir": 3}
            rows = [(p, a) for p in plans for a in p.actions if a.kind != "rmdir"]
            rows.sort(key=lambda pa: order.get(pa[1].kind, 9))
            for p, a in rows[:limit]:
                tree.insert("", "end", values=(T(f"a_{a.kind}"), a.rel, fmt_bytes(a.size) if a.kind != "mkdir" else "",
                                               engine.folder_name(p.job.dest_root)), tags=(a.kind,))
                shown += 1
            for p in plans:
                for a in p.newer[:limit]:
                    self.newer_rows.append(tree.insert("", "end", values=(T("a_keep"), a.rel, fmt_bytes(a.size),
                                                                         engine.folder_name(p.job.dest_root)),
                                                       tags=("keep",)))
            if len(rows) > limit:
                self.label(self.body, T("more_rows", n=fmt_n(len(rows) - limit)), "small", pady=(s(6), 0))

        if work or newer:
            deleting = summary["delete"] > 0
            RoundButton(self.footer, th, T("copy_delete_now") if deleting else T("copy_now"), lambda: self.finish(True),
                        kind="danger" if deleting else "primary", minwidth=130).pack(side="right")
            if not deleting:
                self.bind("<Return>", lambda e: self.finish(True))
                self.bind("<KP_Enter>", lambda e: self.finish(True))
            RoundButton(self.footer, th, T("cancel"), lambda: self.finish(False), kind="ghost").pack(side="right",
                                                                                                    padx=(0, s(8)))
            tk.Label(self.footer, text=T("after_label"), bg=C["bg"], fg=C["muted"],
                     font=F["small"]).pack(side="left", padx=(0, s(8)))
            self.after_seg = Segmented(self.footer, th, [T(f"after_{a}") for a in AFTER_ACTIONS], 0,
                                       lambda i: None, font=F["small"], equal=True)
            self.after_seg.pack(side="left")
        else:
            RoundButton(self.footer, th, T("close"), lambda: self.finish(False), kind="primary", minwidth=100).pack(side="right")
        self.protocol("WM_DELETE_WINDOW", lambda: self.finish(False))
        self.bind("<Escape>", lambda e: self.finish(False))
        self.show()

    def _toggle_newer(self, value: bool) -> None:
        self.replace_anyway = value
        if self.tree is not None:
            label, tag = (T("a_update"), "update") if value else (T("a_keep"), "keep")
            for iid in self.newer_rows:
                self.tree.set(iid, "action", label)
                self.tree.item(iid, tags=(tag,))

    def finish(self, go: bool) -> None:
        if self.decided:
            return
        self.decided = True
        nothing = False
        if go and self.replace_anyway:
            engine.include_newer(self.plans)
        elif go and not self.work:
            go, nothing = False, True
        if go and hasattr(self, "after_seg"):
            self.app.after_action = AFTER_ACTIONS[self.after_seg.current]
        self.close()
        self.app.decide(go, nothing)


class ShutdownDialog(Dialog):
    SECONDS = 60

    def __init__(self, app: App):
        super().__init__(app, T("after_shutdown"), width=420)
        th = self.th
        self.left = self.SECONDS
        self.heading(T("shutdown_title"))
        self.lbl = self.label(self.body, "", pady=(th.s(10), 0))
        RoundButton(self.footer, th, T("cancel"), self.close, kind="primary", minwidth=100).pack(side="right")
        RoundButton(self.footer, th, T("shutdown_now"), self.shutdown, kind="danger_ghost").pack(side="left")
        self.show()
        self.tick()

    def tick(self) -> None:
        if not self.winfo_exists():
            return
        if self.left <= 0:
            self.shutdown()
            return
        self.lbl.configure(text=T("shutdown_text", n=self.left))
        self.left -= 1
        self.after(1000, self.tick)

    def shutdown(self) -> None:
        app = self.app
        self.close()
        app.save()
        if IS_WIN:
            subprocess.Popen(["shutdown", "/s", "/t", "0"], creationflags=0x08000000)
        app.root.destroy()


def awake(on: bool) -> None:
    if not IS_WIN:
        return
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
    except Exception:
        pass


def prepare_windows() -> None:
    if not IS_WIN:
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Wirecrate.App")
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main() -> None:
    try:
        logging.basicConfig(filename=LOG_PATH, level=logging.INFO, encoding="utf-8",
                            format="%(asctime)s %(levelname)s %(message)s")
    except OSError:
        logging.basicConfig(level=logging.ERROR)
    prepare_windows()
    root = tk.Tk(className=APP_NAME)
    root.withdraw()
    start = None
    if len(sys.argv) > 1:
        arg = sys.argv[1].strip('"')
        if os.path.isdir(arg):
            start = os.path.abspath(arg)
    app = App(root, start)
    root.deiconify()
    dark_titlebar(root, app.th.mode == "dark")
    root.mainloop()
