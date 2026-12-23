"""Древо для печати и просмотра: PDF (вектор, шрифты внутри), PNG (картинка), SVG.

Все три формата рисуют одну и ту же сцену (tree_engine.scene). Размер листа:
  fit — один лист ровно под древо (типография напечатает в любом масштабе);
  a4…a0 — древо вписано в лист с полями, ориентация — по форме древа.
Шрифты PT Sans / PT Serif лежат в static/genealogy/fonts (лицензия SIL OFL): без них
в PDF не будет кириллицы и чешских букв.
"""
from __future__ import annotations

import math
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from django.conf import settings

from tree_engine.render_svg import svg_from_scene
from tree_engine.scene import Circle, Path as ScenePath, Rect, Scene, Segment, Text, arc_points, path_commands

FONTS = Path(settings.BASE_DIR) / "static" / "genealogy" / "fonts"
FONT_FILES = {
    (False, False): "PT_Sans-Web-Regular.ttf",
    (False, True): "PT_Sans-Web-Bold.ttf",
    (True, False): "PT_Serif-Web-Regular.ttf",
    (True, True): "PT_Serif-Web-Bold.ttf",
}
PAPERS_MM = {"a4": (210, 297), "a3": (297, 420), "a2": (420, 594), "a1": (594, 841), "a0": (841, 1189)}
PAPERS = ("fit", *PAPERS_MM)
FORMATS = ("pdf", "png", "svg")
MARGIN_MM = 12
PX_TO_PT = 0.75                 # пиксель раскладки (1/96 дюйма) → пункт PDF (1/72 дюйма)
PNG_DPI = {"a4": 300, "a3": 300, "a2": 200, "a1": 150, "a0": 150}
PNG_MAX_PIXELS = 60_000_000     # больше — тяжело и сайту, и телефону: масштаб уменьшается


def page_box(scene: Scene, paper: str) -> tuple[float, float, float, float, float]:
    """Лист в миллиметрах и как на нём стоит сцена: (ширина, высота, масштаб мм/пиксель, отступ x, отступ y)."""
    if paper == "fit":
        mm_per_px = 25.4 / 96
        return scene.width * mm_per_px, scene.height * mm_per_px, mm_per_px, 0.0, 0.0
    a, b = PAPERS_MM[paper]
    w, h = (b, a) if scene.width >= scene.height else (a, b)          # альбомная — для широкого древа
    k = min((w - 2 * MARGIN_MM) / scene.width, (h - 2 * MARGIN_MM) / scene.height)
    return w, h, k, (w - scene.width * k) / 2, (h - scene.height * k) / 2


# ---------- PDF ----------
@lru_cache(maxsize=1)
def _pdf_fonts() -> dict:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    names = {}
    for key, file in FONT_FILES.items():
        name = file.removesuffix(".ttf").replace("-Web", "")
        pdfmetrics.registerFont(TTFont(name, str(FONTS / file)))
        names[key] = name
    return names


def _fit_width(text: str, max_width: float | None, measure) -> str:
    if not max_width or measure(text) <= max_width:
        return text
    while len(text) > 1 and measure(text + "…") > max_width:
        text = text[:-1]
    return text + "…"


def render_pdf(scene: Scene, paper: str, title: str = "") -> bytes:
    from reportlab.lib.colors import HexColor
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen import canvas

    fonts = _pdf_fonts()
    mm = 72 / 25.4
    w_mm, h_mm, k_mm, ox_mm, oy_mm = page_box(scene, paper)
    out = BytesIO()
    c = canvas.Canvas(out, pagesize=(w_mm * mm, h_mm * mm))
    c.setTitle(title or "mapTree")
    c.setCreator("mapTree")
    c.setFillColor(HexColor(scene.background))
    c.rect(0, 0, w_mm * mm, h_mm * mm, stroke=0, fill=1)
    # Дальше рисуем в координатах сцены: начало — левый верхний угол, ось y — вниз.
    c.translate(ox_mm * mm, (h_mm - oy_mm) * mm)
    c.scale(k_mm * mm, -k_mm * mm)

    def draw(item) -> None:
        if isinstance(item, Rect):
            c.setLineWidth(item.width)
            if item.fill:
                c.setFillColor(HexColor(item.fill))
            if item.stroke:
                c.setStrokeColor(HexColor(item.stroke))
            c.roundRect(item.x, item.y, item.w, item.h, item.r, stroke=1 if item.stroke else 0,
                        fill=1 if item.fill else 0)
        elif isinstance(item, Text):
            font = fonts[(item.serif, item.bold)]
            text = _fit_width(item.text, item.max_width, lambda s: stringWidth(s, font, item.size))
            width = stringWidth(text, font, item.size)
            x = item.x - (width / 2 if item.anchor == "middle" else width if item.anchor == "end" else 0)
            c.saveState()
            c.translate(x, item.y)
            c.scale(1, -1)                    # текст — не вверх ногами
            c.setFillColor(HexColor(item.color))
            c.setFont(font, item.size)
            c.drawString(0, 0, text)
            c.restoreState()
        elif isinstance(item, ScenePath):
            p = c.beginPath()
            x0 = y0 = 0.0
            for cmd in path_commands(item.d):
                if cmd[0] == "M":
                    p.moveTo(cmd[1], cmd[2]); x0, y0 = cmd[1], cmd[2]
                elif cmd[0] == "L":
                    p.lineTo(cmd[1], cmd[2]); x0, y0 = cmd[1], cmd[2]
                elif cmd[0] == "Q":           # квадратичная кривая → кубическая (так её понимает PDF)
                    _q, qx, qy, x, y = cmd
                    p.curveTo(x0 + 2 / 3 * (qx - x0), y0 + 2 / 3 * (qy - y0),
                              x + 2 / 3 * (qx - x), y + 2 / 3 * (qy - y), x, y)
                    x0, y0 = x, y
                elif cmd[0] == "A":           # «мостик» — полукруг; мелкий, ломаная неотличима
                    _a, r, _sweep, x, y = cmd
                    for px, py in arc_points(x0, y0, r, x, y, steps=12):
                        p.lineTo(px, py)
                    x0, y0 = x, y
            c.setStrokeColor(HexColor(item.color))
            c.setLineWidth(item.width)
            c.setLineJoin(1)
            c.drawPath(p, stroke=1, fill=0)
        elif isinstance(item, Circle):
            c.setFillColor(HexColor(item.fill))
            c.circle(item.x, item.y, item.r, stroke=0, fill=1)
        elif isinstance(item, Segment):
            c.setStrokeColor(HexColor(item.color))
            c.setLineWidth(item.width)
            c.line(item.x1, item.y1, item.x2, item.y2)

    for item in scene.frame:
        draw(item)
    c.translate(*scene.origin)
    for item in scene.items:
        draw(item)
    c.showPage()
    c.save()
    return out.getvalue()


# ---------- PNG ----------
def png_scale(scene: Scene, paper: str) -> tuple[int, int, float, float, float, int]:
    """Размер картинки в пикселях и масштаб: (ширина, высота, пикселей на пиксель сцены, отступ x, y, dpi)."""
    w_mm, h_mm, k_mm, ox_mm, oy_mm = page_box(scene, paper)
    dpi = 192 if paper == "fit" else PNG_DPI[paper]     # «по размеру древа»: вдвое крупнее экрана
    while True:
        px_per_mm = dpi / 25.4
        width, height = round(w_mm * px_per_mm), round(h_mm * px_per_mm)
        if width * height <= PNG_MAX_PIXELS or dpi <= 72:
            return width, height, k_mm * px_per_mm, ox_mm * px_per_mm, oy_mm * px_per_mm, dpi
        dpi = int(dpi * math.sqrt(PNG_MAX_PIXELS / (width * height)) * 0.98)


@lru_cache(maxsize=64)
def _png_font(serif: bool, bold: bool, size: int):
    from PIL import ImageFont
    return ImageFont.truetype(str(FONTS / FONT_FILES[(serif, bold)]), size)


def render_png(scene: Scene, paper: str) -> bytes:
    from PIL import Image, ImageDraw

    width, height, s, ox, oy, dpi = png_scale(scene, paper)
    img = Image.new("RGB", (width, height), scene.background)
    d = ImageDraw.Draw(img)

    def draw(item, dx: float, dy: float) -> None:
        X = lambda x: ox + (dx + x) * s          # noqa: E731
        Y = lambda y: oy + (dy + y) * s          # noqa: E731
        if isinstance(item, Rect):
            box = [X(item.x), Y(item.y), X(item.x + item.w), Y(item.y + item.h)]
            d.rounded_rectangle(box, radius=item.r * s, fill=item.fill,
                                outline=item.stroke, width=max(1, round(item.width * s)) if item.stroke else 0)
        elif isinstance(item, Text):
            font = _png_font(item.serif, item.bold, max(1, round(item.size * s)))
            text = _fit_width(item.text, item.max_width and item.max_width * s, font.getlength)
            anchor = {"start": "ls", "middle": "ms", "end": "rs"}[item.anchor]
            d.text((X(item.x), Y(item.y)), text, font=font, fill=item.color, anchor=anchor)
        elif isinstance(item, ScenePath):
            pts, x0, y0 = [], 0.0, 0.0

            def flush() -> None:
                if len(pts) > 1:
                    d.line([(X(x), Y(y)) for x, y in pts], fill=item.color, width=max(1, round(item.width * s)),
                           joint="curve")
            for cmd in path_commands(item.d):
                if cmd[0] == "M":
                    flush()
                    pts = [(cmd[1], cmd[2])]
                    x0, y0 = cmd[1], cmd[2]
                elif cmd[0] == "L":
                    pts.append((cmd[1], cmd[2])); x0, y0 = cmd[1], cmd[2]
                elif cmd[0] == "Q":
                    _q, qx, qy, x, y = cmd
                    for k in range(1, 9):
                        t = k / 8
                        pts.append(((1 - t) ** 2 * x0 + 2 * (1 - t) * t * qx + t * t * x,
                                    (1 - t) ** 2 * y0 + 2 * (1 - t) * t * qy + t * t * y))
                    x0, y0 = x, y
                elif cmd[0] == "A":
                    _a, r, _sweep, x, y = cmd
                    pts.extend(arc_points(x0, y0, r, x, y))
                    x0, y0 = x, y
            flush()
        elif isinstance(item, Circle):
            d.ellipse([X(item.x - item.r), Y(item.y - item.r), X(item.x + item.r), Y(item.y + item.r)], fill=item.fill)
        elif isinstance(item, Segment):
            d.line([(X(item.x1), Y(item.y1)), (X(item.x2), Y(item.y2))], fill=item.color,
                   width=max(1, round(item.width * s)))

    for item in scene.frame:
        draw(item, 0, 0)
    for item in scene.items:
        draw(item, *scene.origin)
    out = BytesIO()
    img.save(out, "PNG", dpi=(dpi, dpi), optimize=False)
    return out.getvalue()


def render_file(scene: Scene, fmt: str, paper: str, title: str = "") -> tuple[bytes, str]:
    """Файл и его тип для ответа сайта."""
    if fmt == "pdf":
        return render_pdf(scene, paper, title), "application/pdf"
    if fmt == "png":
        return render_png(scene, paper), "image/png"
    return svg_from_scene(scene).encode("utf-8"), "image/svg+xml; charset=utf-8"
