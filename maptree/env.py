"""Секреты и настройки установки — из файла .env (он в .gitignore) и переменных окружения.

Формат .env — строки «ИМЯ=значение», «#» — комментарий. Переменная окружения с тем же
именем важнее файла. Образец — .env.example, описание настроек — docs/admin-guide.md.

Если в .env нет SECRET_KEY, он создаётся случайным и дописывается в файл: так у каждой
установки свой ключ, а в репозиторий он не попадает.
"""
from __future__ import annotations

import os
from pathlib import Path

HEADER = ("# Секреты и настройки этой установки mapTree. Файл НЕ хранится в git.\n"
          "# Образец — .env.example, описание настроек — docs/admin-guide.md.\n")


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values


def load_env(path: Path) -> dict[str, str]:
    """Настройки из .env с переменными окружения поверх; при необходимости создаёт SECRET_KEY."""
    values = read_env_file(path)
    if not (os.environ.get("SECRET_KEY") or values.get("SECRET_KEY")):
        from django.core.management.utils import get_random_secret_key
        key = get_random_secret_key().replace("$", "-")   # без «$» и кавычек — проще копировать
        existing = path.read_text(encoding="utf-8") if path.exists() else HEADER
        if existing and not existing.endswith("\n"):
            existing += "\n"
        path.write_text(existing + f"SECRET_KEY={key}\n", encoding="utf-8")
        values["SECRET_KEY"] = key
    values.update({k: v for k, v in os.environ.items() if k in values or k in KNOWN})
    return values


def flag(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on", "да")


def items(value: str | None, default: list[str]) -> list[str]:
    if not value:
        return default
    return [part.strip() for part in value.split(",") if part.strip()]


KNOWN = ("SECRET_KEY", "DEBUG", "ALLOWED_HOSTS", "DATA_DIR", "HTTPS")
