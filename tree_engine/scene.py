"""Картинка древа как список простых фигур — общий источник для SVG, PDF и PNG.

Раскладка (layout.py) знает только координаты. Здесь из неё и данных людей собирается
«сцена»: прямоугольники карточек, тексты, линии, точки союзов, номера поколений, заголовок.
Каждый формат рисует одну и ту же сцену по-своему (render_svg.py — SVG, сайт — PDF и PNG),
поэтому файлы для печати и картинка на экране не расходятся.

Координаты сцены — в пикселях раскладки (карточка 150×84). Всё древо сдвинуто на `origin`,
чтобы слева (и справа) поместились номера поколений, а сверху — заголовок.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .layout import CARD_H, CARD_W, Layout
from .model import Tree

COLORS = {
    "paper": "#eef1ee",
    "white": "#ffffff",
    "card": "#ffffff",
    "card_line": "#cfd6d6",
    "ink": "#1d2a30",
    "muted": "#66757c",
    "line": "#7d8b90",
    "male": "#2f9cba",
    "female": "#c8406f",
    "unknown": "#9aa5a8",
    "root": "#e2b13c",
}
RULER_W = 70          # поле под номера поколений
HEADER_H = 96         # поле под заголовок (если он есть)


@dataclass
class Rect:
    x: float
    y: float
    w: float
    h: float
    r: float = 0
    fill: str | None = None
    stroke: str | None = None
    width: float = 1.0


@dataclass
class Text:
    x: float
    y: float                      # базовая линия
    text: str
    size: float
    color: str
    bold: bool = False
    serif: bool = False
    anchor: str = "start"         # start | middle | end
    max_width: float | None = None  # длиннее — обрезать с «…» (каждый формат мерит по-своему)


@dataclass
class Path:
    d: str                        # команды M, L, Q, A — как в SVG
    color: str
    width: float


@dataclass
class Circle:
    x: float
    y: float
    r: float
    fill: str


@dataclass
class Segment:
    x1: float
    y1: float
    x2: float
    y2: float
    color: str
    width: float


@dataclass
class Scene:
    width: float
    height: float
    background: str
    origin: tuple[float, float]               # где начинается древо (координаты раскладки → сцены)
    frame: list = field(default_factory=list)  # заголовок и пр. — в координатах сцены
    items: list = field(default_factory=list)  # древо — в координатах раскладки


def build_scene(tree: Tree, layout: Layout, root: str | None = None, *, title: str = "",
                subtitle: str = "", background: str = COLORS["paper"], both_rulers: bool = False) -> Scene:
    """Сцена всего древа. Для печати: белый фон, заголовок с подписью и номера поколений с обеих сторон."""
    from .render_svg import line_paths      # здесь, а не наверху: render_svg сам импортирует сцену

    header = HEADER_H if title else 0
    right = RULER_W if both_rulers else 0
    scene = Scene(width=layout.width + RULER_W + right, height=layout.height + header,
                  background=background, origin=(RULER_W, header))
    if title:
        scene.frame.append(Text(RULER_W, 50, title, 32, COLORS["ink"], bold=True, serif=True))
    if subtitle:
        scene.frame.append(Text(RULER_W, 78, subtitle, 15, COLORS["muted"]))

    # номера поколений слева (и справа)
    for gen, y in sorted(layout.rows.items()):
        mid = y + CARD_H / 2
        scene.items.append(Text(-58, mid + 4.5, str(gen), 13, COLORS["muted"], serif=True, bold=True))
        scene.items.append(Segment(-30, mid, -6, mid, COLORS["muted"], 1))
        if both_rulers:
            scene.items.append(Text(layout.width + 58, mid + 4.5, str(gen), 13, COLORS["muted"],
                                    serif=True, bold=True, anchor="end"))
            scene.items.append(Segment(layout.width + 6, mid, layout.width + 30, mid, COLORS["muted"], 1))

    for kind, _fid, d in line_paths(layout.lines):
        scene.items.append(Path(d, COLORS["line"], 1.6 if kind == "marriage" else 1.3))
    for u in layout.unions.values():
        scene.items.append(Circle(u.x, u.y, 3.2, COLORS["line"]))

    for pid, box in layout.boxes.items():
        p = tree.people[pid]
        left, top = box.x - CARD_W / 2, box.y
        accent = COLORS["male"] if p.sex == "M" else COLORS["female"] if p.sex == "F" else COLORS["unknown"]
        is_root = pid == root
        scene.items.append(Rect(left, top, CARD_W, CARD_H, 6, COLORS["card"],
                                COLORS["root"] if is_root else COLORS["card_line"], 2.5 if is_root else 1))
        scene.items.append(Rect(left, top, CARD_W, 5, 2, accent))
        rows = [(p.given or "?", 13, True)]
        if p.patronymic:
            rows.append((p.patronymic, 11, False))
        if p.surname:
            rows.append((p.surname, 13, True))
        ty = top + 24
        for text, size, bold in rows:
            scene.items.append(Text(box.x, ty, text, size, COLORS["ink"], bold=bold, anchor="middle",
                                    max_width=CARD_W - 14))
            ty += size + 4
        years = p.years()
        if years:
            scene.items.append(Text(box.x, top + CARD_H - 9, years, 11, COLORS["muted"], anchor="middle",
                                    max_width=CARD_W - 14))
    return scene


# ---------- пути линий для форматов без SVG ----------
_TOKEN = re.compile(r"[MLQA]|-?\d+(?:\.\d+)?")


def path_commands(d: str) -> list[tuple]:
    """SVG-путь линии → команды: ("M", x, y), ("L", x, y), ("Q", cx, cy, x, y), ("A", r, sweep, x, y).

    Наши пути строит только render_svg.rounded_path: прямые, скругления (Q) и полукруглые
    «мостики» (A) над чужими линиями — другого в них не бывает.
    """
    tokens = _TOKEN.findall(d)
    out, i = [], 0
    while i < len(tokens):
        cmd = tokens[i]
        nums = []
        i += 1
        while i < len(tokens) and tokens[i] not in "MLQA":
            nums.append(float(tokens[i]))
            i += 1
        if cmd in "ML":
            for j in range(0, len(nums), 2):
                out.append((cmd, nums[j], nums[j + 1]))
        elif cmd == "Q":
            for j in range(0, len(nums), 4):
                out.append(("Q", *nums[j:j + 4]))
        elif cmd == "A":            # rx ry поворот большая-дуга направление x y
            for j in range(0, len(nums), 7):
                rx, _ry, _rot, _large, sweep, x, y = nums[j:j + 7]
                out.append(("A", rx, int(sweep), x, y))
    return out


def arc_points(x0: float, y0: float, r: float, x1: float, y1: float, steps: int = 8) -> list[tuple[float, float]]:
    """Полукруг «мостика» от (x0, y0) до (x1, y1) на одной высоте — выпуклостью вверх (y меньше)."""
    import math
    cx = (x0 + x1) / 2
    start = math.pi if x1 > x0 else 0.0
    sign = -1 if x1 > x0 else 1
    pts = []
    for k in range(1, steps + 1):
        a = start + sign * math.pi * k / steps
        pts.append((cx + r * math.cos(a), y0 - r * abs(math.sin(a))))
    pts[-1] = (x1, y1)
    return pts
