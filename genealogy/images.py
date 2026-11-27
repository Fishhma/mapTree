"""Уменьшенные копии изображений материалов (Pillow).

Сканы метрик — большие JPEG и TIFF по несколько мегабайт. Показывать их в карточках как есть
медленно и мутно (браузер грубо ужимает огромную картинку), а TIFF браузер не показывает вовсе.
Поэтому к каждому файлу делаются копии в JPEG:
  • превью для карточки — до THUMB_SIZE пикселей по длинной стороне;
  • копия для просмотрщика — только если браузер не умеет показывать сам формат (TIFF).
Оригинал хранится без изменений.
"""
from io import BytesIO
from pathlib import Path

from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

# Сканы бывают огромными; защита Pillow от «бомб» по умолчанию срабатывает на 89 Мп.
# Загружают файлы только участники древа, поэтому порог выше.
Image.MAX_IMAGE_PIXELS = 400_000_000

THUMB_SIZE = 800          # превью: карточка ~250 px шириной, ×2 для чётких экранов, с запасом под обрезку
VIEW_SIZE = 3000          # копия для просмотрщика (только для форматов, которых браузер не знает)
BROWSER_FORMATS = {"jpg", "jpeg", "png", "gif", "webp", "bmp"}

IMAGE_ERRORS = (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError)


def extension(name: str) -> str:
    return Path(name).suffix.lower().lstrip(".")


def check_image(fileobj) -> None:
    """Проверить, что файл — читаемое изображение. Иначе — одно из IMAGE_ERRORS."""
    with Image.open(fileobj) as img:
        img.verify()
    fileobj.seek(0)


def _to_rgb(img: Image.Image) -> Image.Image:
    """Любой режим (прозрачность, палитра, 16 бит, CMYK) → RGB или оттенки серого для JPEG."""
    if img.mode in ("RGB", "L"):
        return img
    if img.mode.startswith("I"):                       # 16/32-битные сканы
        return img.point(lambda v: v / 256).convert("L")
    if img.mode in ("RGBA", "LA", "P", "PA") or "transparency" in img.info:
        rgba = img.convert("RGBA")
        white = Image.new("RGB", rgba.size, "white")
        white.paste(rgba, mask=rgba.getchannel("A"))
        return white
    return img.convert("RGB")


def jpeg_copy(fileobj, size: int) -> ContentFile:
    """Уменьшенная JPEG-копия (не больше size по длинной стороне, пропорции сохраняются)."""
    with Image.open(fileobj) as img:
        img.draft("RGB", (size, size))                 # JPEG сразу читается в уменьшенном виде — быстро
        img = ImageOps.exif_transpose(img)             # фото с телефона: поворот по EXIF
        img = _to_rgb(img)
        img.thumbnail((size, size), Image.Resampling.LANCZOS)
        out = BytesIO()
        img.save(out, "JPEG", quality=85, optimize=True, progressive=True)
    return ContentFile(out.getvalue())


def make_copies(source_file, save: bool = True) -> bool:
    """Сделать превью (и, если нужно, копию для просмотра) для SourceFile. False — если файл не читается."""
    stem = Path(source_file.file.name).stem
    try:
        with source_file.file.open("rb") as f:
            thumb = jpeg_copy(f, THUMB_SIZE)
            view = None
            if extension(source_file.file.name) not in BROWSER_FORMATS:
                f.seek(0)
                view = jpeg_copy(f, VIEW_SIZE)
    except IMAGE_ERRORS:
        return False
    source_file.thumbnail.save(f"{stem}.jpg", thumb, save=False)
    if view is not None:
        source_file.view_copy.save(f"{stem}.jpg", view, save=False)
    if save:
        source_file.save(update_fields=["thumbnail", "view_copy"])
    return True
