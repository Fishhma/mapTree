"""Отрисовка раскладки в SVG — для предпросмотра и печати всего древа.

SVG векторный: можно печатать на плоттере любого размера без потери качества.
"""
from __future__ import annotations

from html import escape

from .layout import CARD_H, CARD_W, Layout, Line
from .model import Tree

CORNER_R = 12   # радиус скругления углов линий
JUMP_R = 5      # радиус «мостика», которым горизонтальная линия перепрыгивает вертикальную

COLORS = {
    "paper": "#eef1ee",
    "card": "#ffffff",
    "ink": "#1d2a30",
    "muted": "#66757c",
    "line": "#7d8b90",
    "male": "#2f9cba",
    "female": "#c8406f",
    "unknown": "#9aa5a8",
    "root": "#e2b13c",
}


def _fit(text: str, size: float, width: float) -> str:
    max_chars = int(width / (size * 0.56))
    return text if len(text) <= max_chars else text[: max_chars - 1] + "…"


def line_jumps(lines: list[Line]) -> list[list[tuple[float, float]]]:
    """Где горизонтальный участок линии пересекает вертикальный участок линии другой семьи.

    Для каждой линии — точки (x, y) на её горизонталях; там рисуется «мостик».
    Горизонталь не должна быть у самого своего угла (мостик не поместится). У чужой
    вертикали угол может быть рядом: уже через 6 px скругление почти отвесное
    (отклонение меньше 1 px), и мостик над ним выглядит так же.
    """
    margin, v_margin = CORNER_R + JUMP_R, 6
    hs, vs = [], []
    for i, ln in enumerate(lines):
        for (ax, ay), (bx, by) in zip(ln.points, ln.points[1:]):
            if ay == by and ax != bx:
                hs.append((i, ln.fid, ay, min(ax, bx), max(ax, bx)))
            elif ax == bx and ay != by:
                vs.append((ln.fid, ax, min(ay, by), max(ay, by)))
    out: list[list[tuple[float, float]]] = [[] for _ in lines]
    for i, fid, y, x1, x2 in hs:
        for vfid, x, y1, y2 in vs:
            if vfid != fid and x1 + margin < x < x2 - margin and y1 + v_margin <= y <= y2 - v_margin:
                if (x, y) not in out[i]:
                    out[i].append((x, y))
    return out


def line_paths(lines: list[Line]) -> list[tuple[str, str, str]]:
    """Линии → SVG-пути (kind, fid, d): углы скруглены, через чужие вертикали — мостики.

    Ветки к детям одной семьи начинаются общим стволом и склеиваются в один путь:
    так общий ствол прорисовывается один раз и не выглядит толще остальных линий.
    """
    merged: dict[tuple[str, str], list[str]] = {}
    for line, jumps in zip(lines, line_jumps(lines)):
        merged.setdefault((line.kind, line.fid), []).append(rounded_path(line.points, jumps=jumps))
    return [(kind, fid, " ".join(parts)) for (kind, fid), parts in merged.items()]


def rounded_path(points: list[tuple[float, float]], radius: float = CORNER_R,
                 jumps: list[tuple[float, float]] = ()) -> str:
    """Ломаная → SVG-путь со скруглёнными углами (дуга-кривая вместо прямого угла).

    Радиус уменьшается на коротких отрезках, чтобы скругление не «съело» отрезок.
    jumps — точки на горизонталях, где линия перепрыгивает чужую вертикаль полукругом.
    """
    pts = [p for i, p in enumerate(points) if i == 0 or p != points[i - 1]]
    pts = [p for i, p in enumerate(pts)                      # точки посреди прямого отрезка не нужны
           if i in (0, len(pts) - 1)
           or not (pts[i - 1][0] == p[0] == pts[i + 1][0] or pts[i - 1][1] == p[1] == pts[i + 1][1])]
    d = [f"M {pts[0][0]:.1f} {pts[0][1]:.1f}"]

    def straight(a: tuple[float, float], b: tuple[float, float]) -> None:
        (ax, ay), (bx, by) = a, b
        if ay == by and ax != bx:
            step = 1 if bx > ax else -1
            xs = sorted((x for x, y in jumps if y == ay and min(ax, bx) + JUMP_R < x < max(ax, bx) - JUMP_R),
                        key=lambda x: x * step)
            for x in xs:      # полукруг над чужой линией (выпуклостью вверх)
                d.append(f"L {x - step * JUMP_R:.1f} {ay:.1f} "
                         f"A {JUMP_R} {JUMP_R} 0 0 {1 if step > 0 else 0} {x + step * JUMP_R:.1f} {ay:.1f}")
        d.append(f"L {bx:.1f} {by:.1f}")

    cur = pts[0]
    for (ax, ay), (bx, by), (cx, cy) in zip(pts, pts[1:], pts[2:]):
        len_in = abs(bx - ax) + abs(by - ay)
        len_out = abs(cx - bx) + abs(cy - by)
        r = min(radius, len_in / 2, len_out / 2)
        sx = bx - r * ((bx > ax) - (bx < ax))
        sy = by - r * ((by > ay) - (by < ay))
        ex = bx + r * ((cx > bx) - (cx < bx))
        ey = by + r * ((cy > by) - (cy < by))
        straight(cur, (sx, sy))
        d.append(f"Q {bx:.1f} {by:.1f} {ex:.1f} {ey:.1f}")
        cur = (ex, ey)
    if len(pts) > 1:
        straight(cur, pts[-1])
    return " ".join(d)


def render(tree: Tree, layout: Layout, root: str | None = None, title: str = "", subtitle: str = "",
           background: str | None = None, both_rulers: bool = False) -> str:
    """Всё древо в SVG. Для печати — с заголовком, белым фоном и номерами поколений с обеих сторон."""
    from .scene import build_scene
    scene = build_scene(tree, layout, root, title=title, subtitle=subtitle,
                        background=background or COLORS["paper"], both_rulers=both_rulers)
    return svg_from_scene(scene)


def _svg_text(t) -> str:
    text = _fit(t.text, t.size, t.max_width) if t.max_width else t.text
    family = "PT Serif, Georgia, serif" if t.serif else "PT Sans, Segoe UI, DejaVu Sans, sans-serif"
    anchor = f' text-anchor="{t.anchor}"' if t.anchor != "start" else ""
    weight = ' font-weight="700"' if t.bold else ""
    return (f'<text x="{t.x:.1f}" y="{t.y:.1f}"{anchor} font-family="{family}" font-size="{t.size}"{weight} '
            f'fill="{t.color}">{escape(text)}</text>')


def svg_from_scene(scene) -> str:
    """Сцена (tree_engine.scene) → документ SVG."""
    from .scene import Circle, Path, Rect, Segment, Text

    def shape(item) -> str:
        if isinstance(item, Rect):
            stroke = f' stroke="{item.stroke}" stroke-width="{item.width}"' if item.stroke else ""
            return (f'<rect x="{item.x:.1f}" y="{item.y:.1f}" width="{item.w:.1f}" height="{item.h:.1f}" '
                    f'rx="{item.r}" fill="{item.fill or "none"}"{stroke}/>')
        if isinstance(item, Text):
            return _svg_text(item)
        if isinstance(item, Path):
            return (f'<path d="{item.d}" fill="none" stroke="{item.color}" stroke-width="{item.width}" '
                    f'stroke-linejoin="round"/>')
        if isinstance(item, Circle):
            return f'<circle cx="{item.x:.1f}" cy="{item.y:.1f}" r="{item.r}" fill="{item.fill}"/>'
        if isinstance(item, Segment):
            return (f'<line x1="{item.x1:.1f}" y1="{item.y1:.1f}" x2="{item.x2:.1f}" y2="{item.y2:.1f}" '
                    f'stroke="{item.color}" stroke-width="{item.width}"/>')
        raise TypeError(item)

    w, h = scene.width, scene.height
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.0f}" height="{h:.0f}" viewBox="0 0 {w:.0f} {h:.0f}" '
           f'font-family="PT Sans, Segoe UI, DejaVu Sans, sans-serif">',
           f'<rect width="100%" height="100%" fill="{scene.background}"/>']
    out += [shape(i) for i in scene.frame]
    out.append(f'<g transform="translate({scene.origin[0]:.0f},{scene.origin[1]:.0f})">')
    out += [shape(i) for i in scene.items]
    out.append("</g></svg>")
    return "\n".join(out)
