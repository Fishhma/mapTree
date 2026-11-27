"""Где и под какими именами лежат файлы материалов.

    media/trees/<номер древа>/sources/P0022 Narození Ignác 1904.jpg     источники (оригиналы)
    media/trees/<номер древа>/memories/P0007 Svatba.jpg                 воспоминания (оригиналы)
    media/trees/<номер древа>/thumbs/P0022 Narození Ignác 1904.jpg      превью для карточек
    media/trees/<номер древа>/views/P0022 Sken.jpg                      копии TIFF для просмотра

Имя — номер человека, к которому файл загрузили, и название материала с сайта. Номера P0001…
считаются внутри древа, поэтому у каждого древа своя папка. Один материал может относиться
к нескольким людям — в имени номер того, к кому его добавили первым.
"""
from __future__ import annotations

import os
import posixpath
import re
import unicodedata
from pathlib import Path

from django.core.files.storage import FileSystemStorage

TITLE_LIMIT = 80                                   # длина названия в имени файла
NAME_LIMIT = 255                                   # max_length полей файлов
FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')   # нельзя в именах файлов Windows


def safe_title(text: str, limit: int = TITLE_LIMIT) -> str:
    """Название → часть имени файла: без запрещённых символов, лишних пробелов и точки в конце."""
    text = FORBIDDEN.sub(" ", unicodedata.normalize("NFC", text or ""))
    return " ".join(text.split())[:limit].rstrip(" .")


def material_filename(code: str, title: str, extension: str) -> str:
    """«P0022» + «Narození Ignác 1904» + «.JPG» → «P0022 Narození Ignác 1904.jpg»."""
    name = " ".join(part for part in (code, safe_title(title)) if part) or "file"
    return name + extension.lower()


def tree_folder(tree_id) -> str:
    return f"trees/{tree_id}"


def original_folder(tree_id, category: str) -> str:
    return f"{tree_folder(tree_id)}/{'memories' if category == 'memory' else 'sources'}"


# upload_to полей SourceFile (на них ссылаются миграции — не переименовывать).
def material_path(instance, filename: str) -> str:
    return f"{original_folder(instance.source.tree_id, instance.source.category)}/{filename}"


def thumbnail_path(instance, filename: str) -> str:
    return f"{tree_folder(instance.source.tree_id)}/thumbs/{filename}"


def view_copy_path(instance, filename: str) -> str:
    return f"{tree_folder(instance.source.tree_id)}/views/{filename}"


class ReadableNameStorage(FileSystemStorage):
    """Файлы с понятными именами: пробелы и диакритика остаются, повтор — «Имя (2).jpg».

    Стандартное хранилище Django меняет пробелы на «_», выбрасывает скобки и при совпадении
    дописывает случайный хвост («Имя_a8Kd02x.jpg»).
    """

    def get_valid_name(self, name: str) -> str:
        root, ext = os.path.splitext(name)
        return (safe_title(root, limit=NAME_LIMIT) or "file") + ext.lower()

    def get_available_name(self, name: str, max_length: int | None = None) -> str:
        name = str(name).replace("\\", "/")
        folder, file_name = posixpath.split(name)
        root, ext = posixpath.splitext(file_name)
        if max_length:                             # место под папку, « (99)» и расширение
            room = max_length - len(folder) - 1 - len(ext) - 5
            root = root[:max(room, 1)].rstrip(" .")
        candidate, number = posixpath.join(folder, root + ext), 1
        while self.exists(candidate):
            number += 1
            candidate = posixpath.join(folder, f"{root} ({number}){ext}")
        return candidate


def relocate_files(SourceFile, Citation, storage: FileSystemStorage | None = None) -> int:
    """Переложить файлы, загруженные до папок по древам, и дать им понятные имена.

    Работает и с историческими моделями миграции. Если что-то пошло не так, уже перенесённые
    файлы возвращаются на место (а изменения в базе откатывает транзакция миграции).
    Пропавшая копия (превью) просто забывается — она сделается заново при показе.
    Возвращает, сколько оригиналов перенесено.
    """
    storage = storage or ReadableNameStorage()
    moved: list[tuple[str, str]] = []

    def move(old: str, new: str) -> None:
        old_path, new_path = storage.path(old), storage.path(new)
        os.makedirs(os.path.dirname(new_path), exist_ok=True)
        os.replace(old_path, new_path)
        moved.append((new_path, old_path))

    count = 0
    try:
        for sf in SourceFile.objects.select_related("source").order_by("pk"):
            if not sf.file or sf.file.name.startswith("trees/") or not storage.exists(sf.file.name):
                continue
            source = sf.source
            first = Citation.objects.filter(source_id=source.pk).select_related("person").order_by("pk").first()
            filename = material_filename(first.person.code if first else "",
                                         source.title or Path(sf.file.name).stem, Path(sf.file.name).suffix)
            new = storage.get_available_name(f"{original_folder(source.tree_id, source.category)}/{filename}",
                                             max_length=NAME_LIMIT)
            move(sf.file.name, new)
            sf.file.name = new
            for field, folder in (("thumbnail", "thumbs"), ("view_copy", "views")):
                copy = getattr(sf, field)
                if not copy:
                    continue
                if storage.exists(copy.name):
                    target = storage.get_available_name(
                        f"{tree_folder(source.tree_id)}/{folder}/{Path(new).stem}.jpg", max_length=NAME_LIMIT)
                    move(copy.name, target)
                    copy.name = target
                else:
                    setattr(sf, field, "")
            sf.save(update_fields=["file", "thumbnail", "view_copy"])
            count += 1
    except Exception:
        for new_path, old_path in reversed(moved):
            os.replace(new_path, old_path)
        remove_empty_folders(storage, ("trees",))  # и созданные для них пустые папки
        raise
    remove_empty_folders(storage, ("sources", "memories", "thumbs", "views"))
    return count


def remove_empty_folders(storage: FileSystemStorage, top: tuple[str, ...]) -> None:
    """Убрать опустевшие папки прежней раскладки (media/sources/2026/ и т. п.). Файлы не трогаются."""
    for name in top:
        root = Path(storage.path(name))
        if not root.is_dir():
            continue
        for folder in sorted((p for p in root.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
            if not any(folder.iterdir()):
                folder.rmdir()
        if not any(root.iterdir()):
            root.rmdir()
