"""Catppuccin 外观桌面界面：选择配色和强调色，预览效果，应用到选中的 IDE。"""

from __future__ import annotations

import argparse
import math
import queue
import subprocess
import sys
import threading
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import font as tkfont
    from tkinter import ttk
except ImportError:
    sys.exit("缺少 Tkinter，请安装系统 Python 的 Tk 支持（Debian/Ubuntu 上为 python3-tk）。")

from . import CLI_COMMAND, __version__, child_env
from .apply import CHOICES, SCHEME, pending_request, read_bytes, setting, worker_is_alive
from .builder import DEFAULT_ACCENT, DEFAULT_FLAVOR
from .discovery import Profile, discover
from .palette import ACCENT_NAMES, FLAVORS

ACTION_NAMES = {"apply": "应用主题", "select": "应用主题", "install-only": "安装插件", "restore": "恢复主题"}
# 界面本身固定使用 Mocha，强调色也取 Mocha 的色值，保证在深色背景上清晰。
MOCHA = FLAVORS["mocha"].colors
CRUST, MANTLE, BASE = MOCHA["crust"], MOCHA["mantle"], MOCHA["base"]
SURFACE0, SURFACE1, SURFACE2 = MOCHA["surface0"], MOCHA["surface1"], MOCHA["surface2"]
OVERLAY0, OVERLAY2 = MOCHA["overlay0"], MOCHA["overlay2"]
SUBTEXT0, TEXT = MOCHA["subtext0"], MOCHA["text"]
RED, GREEN, YELLOW = MOCHA["red"], MOCHA["green"], MOCHA["yellow"]


def mix(color: str, other: str, amount: float) -> str:
    """按比例混合两种颜色，amount 为 color 的占比。"""
    a = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(other[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x * amount + y * (1 - amount)):02x}" for x, y in zip(a, b))


def rounded(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float, r: float, **options) -> int:
    r = max(0.0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    points = (
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
        x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    )
    return canvas.create_polygon(points, smooth=True, splinesteps=16, **options)


@dataclass
class Ide:
    profile: Profile
    scheme: str | None = None
    flavor: str | None = None
    accent: str | None = None
    pending: str | None = None
    stale: bool = False
    error: str | None = None


def inspect(profile: Profile) -> Ide:
    """读取一个 IDE 的配色和预约操作。"""
    ide = Ide(profile)
    try:
        scheme = setting(read_bytes(profile.config / "options" / SCHEME.filename), SCHEME)
        ide.scheme = scheme.removeprefix("_@user_") if scheme else None
        ide.flavor, ide.accent = CHOICES.get(ide.scheme or "", (None, None))
    except (OSError, ValueError, ET.ParseError):
        ide.error = "无法读取配色"
    try:
        request = pending_request(profile)
    except (OSError, ValueError):
        request = {}
    if request:
        ide.pending = request.get("action")
        ide.stale = not worker_is_alive(request)
    return ide


class Button(tk.Canvas):
    """圆角按钮，kind 为 primary、secondary 或 ghost。"""

    def __init__(
        self, parent: tk.Misc, app: App, text: str, command: Callable[[], None], kind: str = "secondary",
    ) -> None:
        super().__init__(parent, bg=parent["bg"], highlightthickness=0, bd=0, takefocus=1, cursor="hand2")
        self.app, self.command, self.kind = app, command, kind
        self.enabled = True
        self.hover = self.focused = False
        self.set_text(text)
        self.bind("<Enter>", lambda _e: self._set("hover", True))
        self.bind("<Leave>", lambda _e: self._set("hover", False))
        self.bind("<FocusIn>", lambda _e: self._set("focused", True))
        self.bind("<FocusOut>", lambda _e: self._set("focused", False))
        self.bind("<ButtonRelease-1>", self._click)
        self.bind("<Return>", lambda _e: self.invoke())
        self.bind("<space>", lambda _e: self.invoke())

    def _set(self, name: str, value: bool) -> None:
        setattr(self, name, value)
        self.draw()

    def _click(self, event: tk.Event) -> None:
        if 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.invoke()

    def invoke(self) -> None:
        if self.enabled:
            self.command()

    def set_text(self, text: str) -> None:
        self.text = text
        self.configure(width=self.app.fonts["button"].measure(text) + self.app.px(30), height=self.app.px(34))
        self.draw()

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self.configure(cursor="hand2" if enabled else "arrow", takefocus=1 if enabled else 0)
        self.draw()

    def draw(self) -> None:
        self.delete("all")
        width, height = int(self["width"]), int(self["height"])
        accent = self.app.color
        background = self["bg"]
        active = self.enabled and self.hover
        if self.kind == "primary":
            fill = (mix(accent, "#ffffff", 0.86) if active else accent) if self.enabled else SURFACE0
            color = CRUST if self.enabled else OVERLAY0
        elif self.kind == "ghost":
            fill = SURFACE0 if active else background
            color = (TEXT if active else SUBTEXT0) if self.enabled else OVERLAY0
        else:
            fill = SURFACE1 if active else SURFACE0
            color = TEXT if self.enabled else OVERLAY0
        outline = TEXT if self.focused and self.enabled else fill
        line = self.app.px(1.5)
        rounded(self, line, line, width - line, height - line, self.app.px(8),
                fill=fill, outline=outline, width=line)
        self.create_text(width / 2, height / 2, text=self.text, fill=color, font=self.app.fonts["button"])


class FlavorPicker(tk.Canvas):
    """四种配色的分段选择器，支持方向键切换。"""

    def __init__(self, parent: tk.Misc, app: App) -> None:
        super().__init__(parent, bg=parent["bg"], highlightthickness=0, bd=0, takefocus=1, height=app.px(38))
        self.app = app
        self.names = list(FLAVORS)
        self.hovered: str | None = None
        self.enabled = True
        self.focused = False
        self.bounds: list[tuple[float, float, str]] = []
        self.bind("<Configure>", lambda _e: self.draw())
        self.bind("<Motion>", lambda e: self._hover(self._at(e.x) if self.enabled else None))
        self.bind("<Leave>", lambda _e: self._hover(None))
        self.bind("<ButtonRelease-1>", self._click)
        self.bind("<FocusIn>", lambda _e: self._focus(True))
        self.bind("<FocusOut>", lambda _e: self._focus(False))
        for key, step in (("<Left>", -1), ("<Right>", 1)):
            self.bind(key, lambda _e, step=step: self._step(step))
        self.bind("<Home>", lambda _e: self._select(self.names[0]))
        self.bind("<End>", lambda _e: self._select(self.names[-1]))

    def _focus(self, value: bool) -> None:
        self.focused = value
        self.draw()

    def _at(self, x: float) -> str | None:
        return next((name for left, right, name in self.bounds if left <= x < right), None)

    def _hover(self, name: str | None) -> None:
        if name != self.hovered:
            self.hovered = name
            self.configure(cursor="hand2" if name else "arrow")
            self.draw()

    def _click(self, event: tk.Event) -> None:
        name = self._at(event.x) if 0 <= event.y < self.winfo_height() else None
        if name:
            self.focus_set()
            self._select(name)

    def _step(self, step: int) -> None:
        index = self.names.index(self.app.flavor.get()) + step
        self._select(self.names[max(0, min(len(self.names) - 1, index))])

    def _select(self, name: str) -> None:
        if self.enabled:
            self.app.flavor.set(name)

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self.configure(takefocus=1 if enabled else 0)
        self.draw()

    def draw(self) -> None:
        self.delete("all")
        width, height = self.winfo_width(), int(self["height"])
        if width < 20:
            return
        app, px = self.app, self.app.px
        font = app.fonts["button"]
        rounded(self, 0, 0, width, height, px(10), fill=MANTLE, outline=MANTLE)
        selected = app.flavor.get()
        pad = px(3)
        segment = (width - 2 * pad) / len(self.names)
        self.bounds = []
        for index, name in enumerate(self.names):
            left = pad + index * segment
            right = left + segment
            self.bounds.append((left, right, name))
            if name == selected:
                outline = TEXT if self.focused else SURFACE0
                rounded(self, left, pad, right, height - pad, px(8), fill=SURFACE0, outline=outline, width=px(1.5))
            active = name == selected or (name == self.hovered and self.enabled)
            color = TEXT if active else (SUBTEXT0 if self.enabled else OVERLAY0)
            self.create_text((left + right) / 2, height / 2, text=FLAVORS[name].name, fill=color, font=font)


class AccentPicker(tk.Canvas):
    """所选配色下十四种强调色的色块选择器，支持方向键切换。"""

    def __init__(self, parent: tk.Misc, app: App) -> None:
        super().__init__(parent, bg=parent["bg"], highlightthickness=0, bd=0, takefocus=1)
        self.app = app
        self.names = list(ACCENT_NAMES)
        self.hovered: str | None = None
        self.enabled = True
        self.focused = False
        self.positions: dict[str, tuple[float, float]] = {}
        self.diameter = app.px(30)
        self.cell = app.px(44)
        self.configure(height=self.cell)
        self.bind("<Configure>", lambda _e: self.draw())
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda _e: self._hover(None))
        self.bind("<ButtonRelease-1>", self._click)
        self.bind("<FocusIn>", lambda _e: self._focus(True))
        self.bind("<FocusOut>", lambda _e: self._focus(False))
        for key, step in (("<Left>", -1), ("<Right>", 1), ("<Up>", -7), ("<Down>", 7)):
            self.bind(key, lambda _e, step=step: self._step(step))
        self.bind("<Home>", lambda _e: self._select(self.names[0]))
        self.bind("<End>", lambda _e: self._select(self.names[-1]))

    def _focus(self, value: bool) -> None:
        self.focused = value
        self.draw()

    def _at(self, x: float, y: float) -> str | None:
        for name, (cx, cy) in self.positions.items():
            if math.hypot(x - cx, y - cy) <= self.cell / 2:
                return name
        return None

    def _motion(self, event: tk.Event) -> None:
        self._hover(self._at(event.x, event.y) if self.enabled else None)

    def _hover(self, name: str | None) -> None:
        if name != self.hovered:
            self.hovered = name
            self.configure(cursor="hand2" if name else "arrow")
            self.draw()

    def _click(self, event: tk.Event) -> None:
        name = self._at(event.x, event.y)
        if name:
            self.focus_set()
            self._select(name)

    def _step(self, step: int) -> None:
        index = self.names.index(self.app.accent.get()) + step
        self._select(self.names[max(0, min(len(self.names) - 1, index))])

    def _select(self, name: str) -> None:
        if self.enabled:
            self.app.accent.set(name)

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self.configure(takefocus=1 if enabled else 0)
        self.draw()

    def draw(self) -> None:
        self.delete("all")
        width = max(self.winfo_width(), self.cell)
        columns = max(1, min(len(self.names), width // self.cell))
        if columns < len(self.names):
            columns = math.ceil(len(self.names) / math.ceil(len(self.names) / columns))
        rows = math.ceil(len(self.names) / columns)
        if int(self["height"]) != rows * self.cell:
            self.configure(height=rows * self.cell)
        selected = self.app.accent.get()
        radius = self.diameter / 2
        px = self.app.px
        palette = self.app.palette
        mark = palette["crust"] if FLAVORS[self.app.flavor.get()].dark else palette["base"]
        for index, name in enumerate(self.names):
            edge = radius + px(6)
            step = (width - 2 * edge) / max(1, columns - 1)
            cx = edge + (index % columns) * step
            cy = (index // columns + 0.5) * self.cell
            self.positions[name] = (cx, cy)
            color = palette[name] if self.enabled or name == selected else mix(palette[name], BASE, 0.35)
            if name == selected:
                ring = radius + px(5)
                outline = TEXT if self.focused else color
                self.create_oval(cx - ring, cy - ring, cx + ring, cy + ring, outline=outline, width=px(2))
            elif name == self.hovered:
                ring = radius + px(5)
                self.create_oval(cx - ring, cy - ring, cx + ring, cy + ring, outline=SURFACE2, width=px(2))
            self.create_oval(cx - radius, cy - radius, cx + radius, cy + radius, fill=color, outline=color)
            if name == selected:
                self.create_line(cx - px(6), cy, cx - px(1.5), cy + px(4.5), cx + px(6.5), cy - px(5),
                                 fill=mark, width=px(2.5), capstyle="round", joinstyle="round")


class Preview(tk.Canvas):
    """所选配色下 Islands 布局的 IDE 示意图，强调色用于项目标识、选中项、编辑器标签和进度条。"""

    def __init__(self, parent: tk.Misc, app: App) -> None:
        super().__init__(parent, bg=parent["bg"], highlightthickness=0, bd=0)
        self.app = app
        self.bind("<Configure>", lambda _e: self.draw())

    def _code(self, c: dict[str, str], flavor: str, name: str) -> list[list[tuple[str, str]]]:
        key, text, const, op, string = c["mauve"], c["text"], c["peach"], c["sky"], c["green"]
        punct, call, kind = c["overlay2"], c["blue"], c["yellow"]
        return [
            [("from", key), (" palette ", text), ("import", key), (" FLAVORS", const)],
            [("FLAVOR ", const), ("= ", op), (f'"{flavor}"', string)],
            [("ACCENT ", const), ("= ", op), (f'"{name}"', string)],
            [("COLORS ", const), ("= ", op), ("FLAVORS", const), ("[", punct), ("FLAVOR", const), ("]", punct)],
            [],
            [("def", key), (" ", text), ("preview", call), ("(", punct), ("accent", c["maroon"]),
             (": ", punct), ("str", kind), (") -> ", punct), ("str", kind), (":", punct)],
            [("    color ", text), ("= ", op), ("COLORS", const), ("[accent]", punct)],
            [("    ", text), ("return", key), (' f"', string), ("{accent}", text), (" ", string),
             ("{color}", text), ('"', string)],
            [],
            [("for", key), (" other ", text), ("in", key), (" COLORS", const), (":", punct)],
            [("    ", text), ("if", key), (" other ", text), ("!= ", op), ("ACCENT", const), (":", punct)],
            [("        ", text), ("print", call), ("(", punct), ("preview", call), ("(other))", punct)],
        ]

    def _text(self, x: float, y: float, text: str, color: str, font: tkfont.Font, limit: float) -> float:
        """从左向右绘制一段文字，超出 limit 时截断，返回结束位置。"""
        while text and x + font.measure(text) > limit:
            text = text[:-1]
        if text:
            self.create_text(x, y, text=text, anchor="w", fill=color, font=font)
        return x + font.measure(text)

    def draw(self) -> None:
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        if width < 50 or height < 50:
            return
        app, px = self.app, self.app.px
        c, flavor, name = app.palette, app.flavor.get(), app.accent.get()
        accent = c[name]
        on_accent = c["crust"] if FLAVORS[flavor].dark else c["base"]
        small, body, bold = app.fonts["small"], app.fonts["body"], app.fonts["bold"]
        mono = app.fonts["mono"]
        gap, radius = px(7), px(10)
        rounded(self, 0, 0, width, height, px(12), fill=c["crust"], outline=c["crust"])

        # 主工具栏
        bar = px(38)
        chip = px(20)
        x, y = px(16), bar / 2
        rounded(self, x, y - chip / 2, x + chip, y + chip / 2, px(5), fill=accent, outline=accent)
        self.create_text(x + chip / 2, y, text="CA", fill=on_accent, font=app.fonts["tiny"])
        x = self._text(x + chip + px(8), y, "catppuccin", c["text"], bold, width)
        self._text(x + px(14), y, "⎇ main", c["subtext0"], small, width)
        run_x = width - px(26)
        self.create_polygon(run_x, y - px(6), run_x, y + px(6), run_x + px(10), y,
                            fill=c["green"], outline=c["green"])
        self.create_text(run_x - px(8), y, text="main.py", anchor="e", fill=c["subtext0"], font=small)

        status = px(26)
        top, bottom = bar, height - status
        left = gap

        # 项目工具窗口
        if width > px(560):
            tree_right = left + min(px(210), width * 0.3)
            rounded(self, left, top, tree_right, bottom, radius, fill=c["base"], outline=c["base"])
            rows = [
                (0, "▾", "catppuccin", None), (1, "▸", "dist", None), (1, "▸", "upstream", None),
                (1, "", "apply.py", c["yellow"]), (1, "", "builder.py", c["yellow"]),
                (1, "", "main.py", c["yellow"]), (1, "", "palette.py", c["yellow"]),
                (1, "", "discovery.py", c["yellow"]), (1, "", "README.md", c["sky"]),
                (1, "", "build.sh", c["green"]),
            ]
            row_height = px(24)
            for index, (level, arrow, label, dot) in enumerate(rows):
                ry = top + px(22) + index * row_height
                if ry + row_height / 2 > bottom - px(8):
                    break
                if label == "main.py":
                    rounded(self, left + px(6), ry - row_height / 2 + px(1), tree_right - px(6),
                            ry + row_height / 2 - px(1), px(6),
                            fill=mix(accent, c["base"], 0.24), outline=mix(accent, c["base"], 0.24))
                rx = left + px(14) + level * px(16)
                if arrow:
                    self.create_text(rx, ry, text=arrow, anchor="w", fill=c["overlay2"], font=small)
                else:
                    self.create_oval(rx + px(2), ry - px(3), rx + px(8), ry + px(3), fill=dot, outline=dot)
                self._text(rx + px(16), ry, label, c["text"], body, tree_right - px(8))
            left = tree_right + gap

        # 编辑器
        right = width - gap
        rounded(self, left, top, right, bottom, radius, fill=c["base"], outline=c["base"])
        tabs = px(36)
        self.create_line(left, top + tabs, right, top + tabs, fill=c["surface0"])
        x = left + px(6)
        for index, label in enumerate(("main.py", "apply.py", "README.md")):
            label_width = body.measure(label) + px(28)
            if x + label_width > right - px(6):
                break
            color = accent if index == 0 else c["subtext0"]
            self.create_text(x + label_width / 2, top + tabs / 2, text=label, fill=color, font=body)
            if index == 0:
                self.create_rectangle(x + px(4), top + tabs - px(2), x + label_width - px(4), top + tabs,
                                      fill=accent, outline=accent)
            x += label_width

        lines = self._code(c, flavor, name)
        line_height = mono.metrics("linespace") * 1.2
        code_top = top + tabs + px(10)
        gutter = left + mono.measure("00") + px(18)
        current = 2
        for index, tokens in enumerate(lines):
            ly = code_top + (index + 0.5) * line_height
            if ly + line_height / 2 > bottom - px(6):
                break
            if index == current:
                self.create_rectangle(left, ly - line_height / 2, right, ly + line_height / 2,
                                      fill=mix(c["surface0"], c["base"], 0.55), outline="")
            number_color = c["text"] if index == current else c["surface2"]
            self.create_text(gutter - px(12), ly, text=str(index + 1), anchor="e", fill=number_color, font=mono)
            x = gutter + px(6)
            for text, color in tokens:
                x = self._text(x, ly, text, color, mono, right - px(12))
            if index == current:
                self.create_line(x + px(1), ly - line_height * 0.32, x + px(1), ly + line_height * 0.32,
                                 fill=c["rosewater"], width=px(2))

        # 状态栏
        y = height - status / 2
        crumbs = px(16) + small.measure("catppuccin › main.py") + px(12)
        x = width - px(16)
        for label in ("Python 3.12", "UTF-8", "8:23"):
            if x - small.measure(label) < crumbs + px(40):
                break
            self.create_text(x, y, text=label, anchor="e", fill=c["subtext0"], font=small)
            x -= small.measure(label) + px(14)
        limit = x + px(14) - px(12)
        x = self._text(px(16), y, "catppuccin", c["subtext0"], small, limit)
        x = self._text(x + px(6), y, "›", c["overlay0"], small, limit)
        crumbs = self._text(x + px(6), y, "main.py", c["subtext0"], small, limit)
        x = limit + px(12) - px(14)
        track = px(90)
        if x - track > crumbs + px(20):
            top, bottom, r = y - px(2.5), y + px(2.5), px(2.5)
            rounded(self, x - track, top, x, bottom, r, fill=c["surface0"], outline=c["surface0"])
            rounded(self, x - track, top, x - track * 0.38, bottom, r, fill=accent, outline=accent)


class IdeCard(tk.Canvas):
    """左侧的 IDE 卡片：名称、版本、当前配色和状态，点击切换选择。"""

    def __init__(self, parent: tk.Misc, app: App, ide: Ide, selected: bool) -> None:
        super().__init__(parent, bg=parent["bg"], highlightthickness=0, bd=0, takefocus=1,
                         height=app.px(62), cursor="hand2")
        self.app, self.ide = app, ide
        self.selected = selected
        self.enabled = True
        self.hover = self.focused = False
        self.bind("<Configure>", lambda _e: self.draw())
        self.bind("<Enter>", lambda _e: self._set("hover", True))
        self.bind("<Leave>", lambda _e: self._set("hover", False))
        self.bind("<FocusIn>", lambda _e: self._set("focused", True))
        self.bind("<FocusOut>", lambda _e: self._set("focused", False))
        self.bind("<ButtonRelease-1>", lambda _e: self.toggle())
        self.bind("<space>", lambda _e: self.toggle())

    def _set(self, name: str, value: bool) -> None:
        setattr(self, name, value)
        self.draw()

    def toggle(self) -> None:
        if self.enabled:
            self.selected = not self.selected
            self.draw()
            self.app.user_changed(self.app.selection_changed)

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self.configure(cursor="hand2" if enabled else "arrow", takefocus=1 if enabled else 0)
        self.draw()

    def _badge(self) -> tuple[str, str] | None:
        ide = self.ide
        if ide.error:
            return ide.error, RED
        if ide.pending and ide.stale:
            return "需重新应用", RED
        if ide.pending:
            return "退出后" + ACTION_NAMES.get(ide.pending, ide.pending), YELLOW
        return None

    def draw(self) -> None:
        self.delete("all")
        app, px = self.app, self.app.px
        width, height = self.winfo_width(), int(self["height"])
        if width < 20:
            return
        accent = app.color
        profile = self.ide.profile
        if self.selected:
            fill, outline = mix(accent, MANTLE, 0.13), accent
        elif self.hover and self.enabled:
            fill, outline = SURFACE0, SURFACE0
        else:
            fill, outline = BASE, BASE
        if self.focused and not self.selected:
            outline = SUBTEXT0
        line = px(1.5)
        rounded(self, line, line, width - line, height - px(6), px(10), fill=fill, outline=outline, width=line)
        middle = (height - px(6)) / 2

        box, bx = px(18), px(14)
        if self.selected:
            rounded(self, bx, middle - box / 2, bx + box, middle + box / 2, px(5), fill=accent, outline=accent)
            self.create_line(bx + px(4.5), middle, bx + px(8), middle + px(3.5), bx + px(13.5), middle - px(4),
                             fill=CRUST, width=px(2), capstyle="round", joinstyle="round")
        else:
            rounded(self, bx, middle - box / 2, bx + box, middle + box / 2, px(5),
                    fill="", outline=SURFACE2, width=px(1.5))

        text_x = bx + box + px(12)
        name_color = TEXT if self.enabled else SUBTEXT0
        self.create_text(text_x, middle - px(11), text=profile.product, anchor="w",
                         fill=name_color, font=app.fonts["bold"])
        version = profile.selector.removeprefix(profile.product) or profile.selector
        self.create_text(text_x, middle + px(11), text=version, anchor="w",
                         fill=OVERLAY2, font=app.fonts["small"])

        # 右上角是当前配色和强调色，空心圆表示未使用本地 Catppuccin 主题。
        right = width - px(16)
        badge = self._badge()
        cy = middle - px(11) if badge else middle
        r = px(6)
        if self.ide.flavor and self.ide.accent:
            flavor = FLAVORS[self.ide.flavor]
            dot = flavor.colors[self.ide.accent]
            self.create_oval(right - 2 * r, cy - r, right, cy + r, fill=dot, outline=dot)
            self.create_text(right - 2 * r - px(8), cy, text=flavor.name, anchor="e",
                             fill=OVERLAY2, font=app.fonts["small"])
        else:
            self.create_oval(right - 2 * r, cy - r, right, cy + r, outline=SURFACE2, width=px(1.5))
        if badge:
            text, color = badge
            self.create_text(right, middle + px(11), text=text, anchor="e", fill=color, font=app.fonts["small"])


class App:
    def __init__(self, root: tk.Tk, install_root: Path | None) -> None:
        self.root = root
        self.install_root = install_root
        self.scale = max(1.0, root.winfo_fpixels("1i") / 96)
        self.flavor = tk.StringVar(root, DEFAULT_FLAVOR)
        self.accent = tk.StringVar(root, DEFAULT_ACCENT)
        self.cards: list[IdeCard] = []
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.running = False
        self.last_action = ""
        self.log_visible = False
        self.spinner = 0
        self._setup_fonts()

        root.title("JetBrains 外观")
        root.configure(bg=CRUST)
        root.geometry(f"{self.px(960)}x{self.px(640)}")
        root.minsize(self.px(760), self.px(560))
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(
            "Mocha.Vertical.TScrollbar", background=SURFACE1, troughcolor=MANTLE, bordercolor=MANTLE,
            lightcolor=SURFACE1, darkcolor=SURFACE1, arrowcolor=SUBTEXT0, gripcount=0,
            arrowsize=self.px(10),
        )
        style.map("Mocha.Vertical.TScrollbar", background=[("active", SURFACE2)])

        self._build_sidebar()
        self._build_main()
        for variable in (self.flavor, self.accent):
            variable.trace_add("write", lambda *_a: self.user_changed(self.accent_changed))
        root.bind("<Control-Return>", lambda _e: self.apply())
        root.bind("<Control-a>", lambda e: None if e.widget is self.log else self.select_all())
        root.bind("<F5>", lambda _e: self.refresh())
        self.refresh(initial=True)

    def user_changed(self, update: Callable[[], None]) -> None:
        """用户修改选项后，状态栏回到操作提示。"""
        if not self.running:
            self.last_action = ""
        update()

    def px(self, value: float) -> int:
        return int(round(value * self.scale))

    @property
    def color(self) -> str:
        """界面控件使用的强调色。"""
        return MOCHA[self.accent.get()]

    @property
    def palette(self) -> dict[str, str]:
        """所选配色的色板，用于色块和预览。"""
        return FLAVORS[self.flavor.get()].colors

    def _setup_fonts(self) -> None:
        families = set(tkfont.families(self.root))
        default = tkfont.nametofont("TkDefaultFont", self.root).actual("family")
        body = next((f for f in ("Inter", "Noto Sans CJK SC", "Source Han Sans SC") if f in families), default)
        mono = next((f for f in ("JetBrains Mono", "IBM Plex Mono", "DejaVu Sans Mono") if f in families),
                    "TkFixedFont")
        self.fonts = {
            "title": tkfont.Font(self.root, family=body, size=15, weight="bold"),
            "heading": tkfont.Font(self.root, family=body, size=11, weight="bold"),
            "body": tkfont.Font(self.root, family=body, size=10),
            "bold": tkfont.Font(self.root, family=body, size=10, weight="bold"),
            "small": tkfont.Font(self.root, family=body, size=9),
            "tiny": tkfont.Font(self.root, family=body, size=7, weight="bold"),
            "button": tkfont.Font(self.root, family=body, size=10, weight="bold"),
            "mono": tkfont.Font(self.root, family=mono, size=10),
            "log": tkfont.Font(self.root, family=mono, size=9),
        }

    def _label(self, parent: tk.Misc, text: str = "", font: str = "body", color: str = TEXT, **options) -> tk.Label:
        return tk.Label(parent, text=text, bg=parent["bg"], fg=color, font=self.fonts[font],
                        anchor="w", padx=0, pady=0, bd=0, **options)

    # 布局

    def _build_sidebar(self) -> None:
        px = self.px
        side = tk.Frame(self.root, bg=MANTLE, width=px(280))
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        head = tk.Frame(side, bg=MANTLE, padx=px(20), pady=px(22))
        head.pack(fill="x")
        self._label(head, "JetBrains 外观", "title").pack(anchor="w")

        footer = tk.Frame(side, bg=MANTLE, padx=px(14), pady=px(16))
        footer.pack(side="bottom", fill="x")
        self.select_button = Button(footer, self, "全选", self.select_all, "ghost")
        self.select_button.pack(side="left")
        self.refresh_button = Button(footer, self, "刷新", self.refresh, "ghost")
        self.refresh_button.pack(side="right")

        area = tk.Frame(side, bg=MANTLE)
        area.pack(fill="both", expand=True, padx=(px(14), px(8)))
        self.list_canvas = tk.Canvas(area, bg=MANTLE, highlightthickness=0, bd=0)
        self.list_scroll = ttk.Scrollbar(area, style="Mocha.Vertical.TScrollbar", command=self.list_canvas.yview)
        self.list_canvas.pack(side="left", fill="both", expand=True)
        self.list_frame = tk.Frame(self.list_canvas, bg=MANTLE)
        window = self.list_canvas.create_window(0, 0, anchor="nw", window=self.list_frame)
        self.list_canvas.bind(
            "<Configure>", lambda e: self.list_canvas.itemconfigure(window, width=e.width - self.px(6)),
        )
        self.list_frame.bind(
            "<Configure>", lambda _e: self.list_canvas.configure(scrollregion=self.list_canvas.bbox("all")),
        )
        self.list_canvas.configure(yscrollcommand=self._update_list_scroll)
        self._wheel(self.list_canvas)

    def _update_list_scroll(self, first: str, last: str) -> None:
        self.list_scroll.set(first, last)
        needed = float(first) > 0 or float(last) < 1
        if needed and not self.list_scroll.winfo_manager():
            self.list_scroll.pack(side="right", fill="y")
        elif not needed and self.list_scroll.winfo_manager():
            self.list_scroll.pack_forget()

    def _wheel(self, widget: tk.Misc) -> None:
        def scroll(event: tk.Event) -> None:
            first, last = self.list_canvas.yview()
            if first > 0 or last < 1:
                up = event.num == 4 or getattr(event, "delta", 0) > 0
                self.list_canvas.yview_scroll(-1 if up else 1, "units")

        for sequence in ("<Button-4>", "<Button-5>", "<MouseWheel>"):
            widget.bind(sequence, scroll, add="+")

    def _build_main(self) -> None:
        px = self.px
        main = tk.Frame(self.root, bg=BASE, padx=px(28), pady=px(22))
        main.pack(side="left", fill="both", expand=True)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(2, weight=1)

        self.flavor_picker = FlavorPicker(main, self)
        self.flavor_picker.grid(row=0, column=0, sticky="ew", pady=(0, px(14)))
        self.picker = AccentPicker(main, self)
        self.picker.grid(row=1, column=0, sticky="ew", pady=(0, px(16)))
        self.preview = Preview(main, self)
        self.preview.grid(row=2, column=0, sticky="nsew")

        self.log_frame = tk.Frame(main, bg=MANTLE, highlightthickness=1, highlightbackground=SURFACE0)
        self.log = tk.Text(
            self.log_frame, height=5, bg=MANTLE, fg=SUBTEXT0, font=self.fonts["log"], wrap="word",
            bd=0, highlightthickness=0, padx=px(12), pady=px(10), insertbackground=TEXT,
            selectbackground=SURFACE1, selectforeground=TEXT, state="disabled",
        )
        log_scroll = ttk.Scrollbar(self.log_frame, style="Mocha.Vertical.TScrollbar", command=self.log.yview)
        self.log.configure(yscrollcommand=log_scroll.set)
        log_scroll.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        self.log.tag_configure("muted", foreground=OVERLAY0)
        self.log.tag_configure("error", foreground=RED)

        actions = tk.Frame(main, bg=BASE)
        actions.grid(row=4, column=0, sticky="ew", pady=(px(18), 0))
        self.apply_button = Button(actions, self, "应用", self.apply, "primary")
        self.apply_button.pack(side="right")
        self.restore_button = Button(actions, self, "恢复原主题", self.confirm_restore, "secondary")
        self.restore_button.pack(side="right", padx=(0, px(8)))
        self.cancel_button = Button(actions, self, "取消等待", self.cancel, "secondary")
        self.log_button = Button(actions, self, "输出", self.toggle_log, "ghost")
        self.status = self._label(actions, "", "body", SUBTEXT0)
        self.status.pack(side="left", fill="x", expand=True)

    # 状态

    def refresh(self, initial: bool = False) -> None:
        if self.running:
            return
        chosen = {card.ide.profile.config for card in self.cards if card.selected}
        for child in self.list_frame.winfo_children():
            child.destroy()
        self.cards = []
        try:
            profiles = sorted(discover(self.install_root), key=lambda p: (p.product, p.selector, str(p.config)))
        except (OSError, ValueError, KeyError) as error:
            self._empty("读取 IDE 配置失败", str(error), RED)
            self.selection_changed()
            return
        if not profiles:
            self._empty("没有找到 JetBrains IDE", "启动一次 IDE 后，点击刷新。", OVERLAY2)
            self.selection_changed()
            return
        ides = [inspect(profile) for profile in profiles]
        if initial:
            used = Counter((ide.flavor, ide.accent) for ide in ides if ide.flavor and ide.accent)
            if used:
                flavor, accent = used.most_common(1)[0][0]
                self.flavor.set(flavor)
                self.accent.set(accent)
        for ide in ides:
            card = IdeCard(self.list_frame, self, ide, ide.profile.config in chosen)
            card.pack(fill="x")
            self._wheel(card)
            self.cards.append(card)
        self.selection_changed()
        self.accent_changed()

    def _empty(self, title: str, detail: str, color: str) -> None:
        box = tk.Frame(self.list_frame, bg=BASE, padx=self.px(16), pady=self.px(14))
        box.pack(fill="x")
        self._label(box, title, "bold", color).pack(anchor="w")
        self._label(box, detail, "small", OVERLAY2, justify="left", wraplength=self.px(220)).pack(
            anchor="w", pady=(self.px(4), 0),
        )

    def selected(self) -> list[Ide]:
        return [card.ide for card in self.cards if card.selected]

    def select_all(self) -> None:
        if self.running or not self.cards:
            return
        value = not all(card.selected for card in self.cards)
        for card in self.cards:
            card.selected = value
            card.draw()
        self.user_changed(self.selection_changed)

    def accent_changed(self) -> None:
        self.flavor_picker.draw()
        self.picker.draw()
        self.preview.draw()
        for card in self.cards:
            card.draw()
        for widget in (self.apply_button, self.restore_button, self.cancel_button, self.log_button,
                       self.select_button, self.refresh_button):
            widget.draw()

    def selection_changed(self) -> None:
        chosen = self.selected()
        total = len(self.cards)
        self.select_button.set_text("清空" if total and len(chosen) == total else "全选")
        self.select_button.set_enabled(bool(total) and not self.running)
        idle = not self.running
        self.apply_button.set_enabled(bool(chosen) and idle)
        self.restore_button.set_enabled(bool(chosen) and idle)
        # 只有选中的 IDE 有预约时才出现，按钮顺序固定为 输出、取消等待、恢复原主题、应用。
        waiting = any(ide.pending for ide in chosen)
        if waiting != bool(self.cancel_button.winfo_manager()):
            shown = bool(self.log_button.winfo_manager())
            self.log_button.pack_forget()
            if waiting:
                self.cancel_button.pack(side="right", padx=(0, self.px(8)), after=self.restore_button)
            else:
                self.cancel_button.pack_forget()
            if shown:
                self._show_log_button()
        self.cancel_button.set_enabled(waiting and idle)
        self.refresh_button.set_enabled(idle)
        if not self.running and not self.last_action:
            self._status("", SUBTEXT0)

    def _show_log_button(self) -> None:
        last = self.cancel_button if self.cancel_button.winfo_manager() else self.restore_button
        self.log_button.pack(side="right", padx=(0, self.px(8)), after=last)

    def _status(self, text: str, color: str) -> None:
        self.status.configure(text=text, fg=color)

    def toggle_log(self, show: bool | None = None) -> None:
        self.log_visible = not self.log_visible if show is None else show
        if self.log_visible:
            self.log_frame.grid(row=3, column=0, sticky="ew", pady=(self.px(14), 0))
            self.log_button.set_text("隐藏输出")
        else:
            self.log_frame.grid_remove()
            self.log_button.set_text("输出")

    def _write_log(self, text: str, tag: str | None = None) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text, tag or ())
        self.log.see("end")
        self.log.configure(state="disabled")

    # 操作

    def apply(self) -> None:
        chosen = self.selected()
        if self.running or not chosen:
            return
        flavor, accent = self.flavor.get(), self.accent.get()
        self._run(f"应用 {FLAVORS[flavor].name} {accent.title()}", "apply",
                  ["--flavor", flavor, "--accent", accent], chosen)

    def confirm_restore(self) -> None:
        chosen = self.selected()
        if self.running or not chosen:
            return
        names = "、".join(ide.profile.product for ide in chosen)
        Dialog(self, f"恢复 {names} 的原主题？", "恢复",
               lambda: self._run("恢复原主题", "restore", ["--restore"], chosen))

    def cancel(self) -> None:
        chosen = [ide for ide in self.selected() if ide.pending]
        if self.running or not chosen:
            return
        self._run("取消等待", "cancel", ["--cancel"], chosen)

    def _run(self, title: str, kind: str, options: list[str], chosen: list[Ide]) -> None:
        args = [*CLI_COMMAND, *options]
        if self.install_root is not None:
            args.extend(("--install-root", str(self.install_root)))
        for ide in chosen:
            args.extend(("--config-dir", str(ide.profile.config)))
        self.running = True
        self.last_action = kind
        self._set_busy(True)
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self._write_log(f"{title} · {'、'.join(ide.profile.product for ide in chosen)}\n", "muted")
        if not self.log_button.winfo_manager():
            self._show_log_button()
        self.toggle_log(True)
        threading.Thread(target=self._worker, args=(args,), daemon=True).start()
        self._poll()

    def _worker(self, args: list[str]) -> None:
        env = {**child_env(), "PYTHONUNBUFFERED": "1"}
        try:
            process = subprocess.Popen(
                args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                encoding="utf-8", errors="replace", env=env,
            )
            assert process.stdout is not None
            for line in process.stdout:
                self.events.put(("line", line))
            self.events.put(("done", process.wait()))
        except OSError as error:
            self.events.put(("line", f"{error}\n"))
            self.events.put(("done", 1))

    def _poll(self) -> None:
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "line":
                self._write_log(str(value))
            else:
                self._finish(int(value))
                return
        self.spinner = (self.spinner + 1) % 4
        verb = {"restore": "正在恢复", "cancel": "正在取消"}.get(self.last_action, "正在应用")
        self._status(verb + "." * self.spinner, SUBTEXT0)
        self.root.after(120, self._poll)

    def _finish(self, code: int) -> None:
        output = self.log.get("1.0", "end")
        self.running = False
        kind = self.last_action
        self._set_busy(False)
        self.refresh()
        if code:
            self._write_log(f"\n退出码 {code}\n", "error")
            self._status("失败", RED)
            self.toggle_log(True)
        elif kind == "cancel":
            self._status("已取消", GREEN)
        elif "正常退出后执行" in output:
            self._status("退出 IDE 后生效", YELLOW)
        elif kind == "restore":
            self._status("已恢复，重启 IDE 后生效", GREEN)
        else:
            self._status("已应用，重启 IDE 后生效", GREEN)
        self.last_action = "done"

    def _set_busy(self, busy: bool) -> None:
        self.flavor_picker.set_enabled(not busy)
        self.picker.set_enabled(not busy)
        for card in self.cards:
            card.set_enabled(not busy)
        self.root.configure(cursor="watch" if busy else "")
        self.selection_changed()


class Dialog(tk.Toplevel):
    """确认对话框。"""

    def __init__(self, app: App, title: str, confirm: str, command: Callable[[], None]) -> None:
        super().__init__(app.root, bg=MANTLE)
        px = app.px
        self.command = command
        self.title(title)
        self.transient(app.root)
        self.resizable(False, False)
        body = tk.Frame(self, bg=MANTLE, padx=px(24), pady=px(20))
        body.pack(fill="both", expand=True)
        app._label(body, title, "heading", justify="left", wraplength=px(400)).pack(anchor="w", pady=(0, px(20)))
        buttons = tk.Frame(body, bg=MANTLE)
        buttons.pack(fill="x")
        ok = Button(buttons, app, confirm, self._confirm, "primary")
        ok.pack(side="right")
        Button(buttons, app, "取消", self.destroy, "secondary").pack(side="right", padx=(0, px(8)))
        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Return>", lambda _e: self._confirm())
        self.update_idletasks()
        x = app.root.winfo_rootx() + (app.root.winfo_width() - self.winfo_width()) // 2
        y = app.root.winfo_rooty() + (app.root.winfo_height() - self.winfo_height()) // 3
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.wait_visibility()
        self.grab_set()
        ok.focus_set()

    def _confirm(self) -> None:
        self.destroy()
        self.command()


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--cli"]:
        # 供界面和后台等待进程调用命令行，不在帮助中列出。
        from .apply import main as cli

        return cli(argv[1:])
    parser = argparse.ArgumentParser(prog="python main.py", description=__doc__)
    parser.add_argument("--version", action="version", version=f"jetbrains-catppuccin {__version__}")
    parser.add_argument("--install-root", type=Path, help="指定 IDE 安装目录或它们的父目录")
    options = parser.parse_args(argv)
    try:
        root = tk.Tk(className="jetbrains-catppuccin")
    except tk.TclError as error:
        print(f"无法打开桌面窗口  {error}", file=sys.stderr)
        return 1
    App(root, options.install_root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
