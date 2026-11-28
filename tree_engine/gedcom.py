"""Импорт GEDCOM 5.5 / 5.5.1 (RootsMagic, FamilySearch, MyHeritage …).

Берём то, что нужно древу: имена, пол, события с датами и местами,
семьи. Остальное (служебные записи RootsMagic и т.п.) пропускаем.
"""
from __future__ import annotations

import re
from pathlib import Path

from .model import Event, Family, FuzzyDate, Person, Tree

LINE = re.compile(r"^\s*(\d+)\s+(?:(@[^@]+@)\s+)?(\S+)(?:\s(.*))?$")
PERSON_EVENTS = {"BIRT", "CHR", "BAPM", "DEAT", "BURI", "CREM", "RESI", "OCCU", "EMIG", "IMMI"}
FAMILY_EVENTS = {"MARR", "DIV", "ENGA"}
PATRONYMIC = re.compile(r"(вич|вна|ична|чна|ич)$", re.IGNORECASE)


def _split_given(given: str) -> tuple[str, str]:
    """«Дарья Аркадьевна» → («Дарья», «Аркадьевна»): отчество — второе слово
    кириллицей с типичным окончанием."""
    parts = given.split()
    if len(parts) >= 2 and re.search("[а-яё]", parts[-1], re.I) and PATRONYMIC.search(parts[-1]):
        return " ".join(parts[:-1]), parts[-1]
    return given, ""


def parse(text: str) -> Tree:
    records: list[tuple[int, str | None, str, str]] = []
    for raw in text.lstrip("\ufeff").splitlines():
        m = LINE.match(raw)
        if not m:
            continue
        level, xref, tag, value = int(m[1]), m[2], m[3], m[4] or ""
        if tag in ("CONC", "CONT") and records:
            lv, x, t, v = records[-1]
            records[-1] = (lv, x, t, v + ("\n" if tag == "CONT" else "") + value)
            continue
        records.append((level, xref, tag, value))

    tree = Tree()
    cur_person: Person | None = None
    cur_family: Family | None = None
    cur_event: Event | None = None
    cur_famc: list | None = None
    in_name = False
    famc: dict[str, list[list[str]]] = {}      # человек → [[семья, PEDI], …] в порядке файла

    for level, xref, tag, value in records:
        if level == 0:
            cur_person = cur_family = cur_event = cur_famc = None
            if tag == "INDI":
                cur_person = tree.people.setdefault(xref, Person(id=xref))
            elif tag == "FAM":
                cur_family = tree.families.setdefault(xref, Family(id=xref))
            continue

        if level == 1:
            cur_event, cur_famc, in_name = None, None, False
            if cur_person:
                if tag == "NAME" and not (cur_person.given or cur_person.surname):
                    in_name = True
                    given = value.split("/")[0].strip()
                    surname = value.split("/")[1].strip() if value.count("/") >= 2 else ""
                    cur_person.given, cur_person.patronymic = _split_given(given)
                    cur_person.surname = surname
                elif tag == "SEX":
                    sex = value.strip()[:1].upper()
                    cur_person.sex = sex if sex in ("M", "F") else "U"
                elif tag == "FAMC":
                    cur_famc = [value.strip(), ""]
                    famc.setdefault(cur_person.id, []).append(cur_famc)
                elif tag == "FAMS":
                    cur_person.families.append(value.strip())
                elif tag in PERSON_EVENTS:
                    cur_event = Event(kind=tag)
                    cur_person.events.append(cur_event)
            elif cur_family:
                if tag in ("HUSB", "WIFE"):
                    cur_family.partners.append(value.strip())
                elif tag == "CHIL":
                    cur_family.children.append(value.strip())
                elif tag in FAMILY_EVENTS:
                    cur_event = Event(kind=tag)
                    cur_family.events.append(cur_event)
            continue

        if level == 2:
            if cur_famc is not None and tag == "PEDI":
                cur_famc[1] = value.strip().lower()
            elif cur_event and tag == "DATE" and value.strip():
                cur_event.date = FuzzyDate(value.strip())
            elif cur_event and tag == "PLAC":
                cur_event.place = value.strip()
            elif in_name and cur_person and tag == "_MARNM":
                pass  # фамилия в браке — позже, в таблицу вариантов имени

    # Семья родителей: из FAMC; если их несколько — родная (без PEDI adopted/foster), иначе первая.
    # Ссылки на семьи, которых нет в файле (обрезанный файл), отбрасываются.
    for pid, links in famc.items():
        links = [x for x in links if x[0] in tree.families]
        birth = [x for x in links if x[1] not in ("adopted", "foster")]
        tree.people[pid].parent_family = (birth or links or [[None]])[0][0]

    # Ссылки из семей главнее: дополняем то, чего нет у людей.
    for fam in tree.families.values():
        fam.partners = [p for p in fam.partners if p in tree.people]
        fam.children = list(dict.fromkeys(c for c in fam.children if c in tree.people))
        for p in fam.partners:
            if fam.id not in tree.people[p].families:
                tree.people[p].families.append(fam.id)
        for c in fam.children:
            if tree.people[c].parent_family is None:
                tree.people[c].parent_family = fam.id

    # У человека одна семья родителей: в «детях» остальных семей его быть не должно
    # (иначе, например, приёмная семья перетянет его при записи в базу).
    for person in tree.people.values():
        person.families = [f for f in dict.fromkeys(person.families) if f in tree.families]
    for fam in tree.families.values():
        fam.children = [c for c in fam.children if tree.people[c].parent_family == fam.id]
    for pid, person in tree.people.items():
        fam = tree.families.get(person.parent_family)
        if fam is not None and pid not in fam.children:
            fam.children.append(pid)
    for fam in tree.families.values():
        fam.children.sort(key=lambda c: tree.people[c].birth_key)
    return tree


# Кодировки, в которых программы под Windows выгружают GEDCOM «ANSI».
ANSI_GUESSES = ("cp1251", "cp1250", "cp1252")


def decode(raw: bytes) -> tuple[str, str | None]:
    """Байты файла GEDCOM → текст и, если кодировка не UTF-8, её название (для предупреждения).

    Понимает UTF-8 (с BOM и без), UTF-16 (по BOM или нулевым байтам) и однобайтовые
    кодировки Windows: из cp1251 (кириллица), cp1250 (чешский) и cp1252 выбирается та,
    в которой больше настоящих букв.
    """
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16"), "UTF-16"
    if len(raw) > 1 and raw[1] == 0 and raw[0] != 0:
        return raw.decode("utf-16-le", errors="replace"), "UTF-16"
    if len(raw) > 1 and raw[0] == 0 and raw[1] != 0:
        return raw.decode("utf-16-be", errors="replace"), "UTF-16"
    try:
        return raw.decode("utf-8-sig"), None
    except UnicodeDecodeError:
        pass

    best = max(ANSI_GUESSES, key=lambda enc: _plausibility(raw.decode(enc, errors="replace")))
    return raw.decode(best, errors="replace"), best


def _plausibility(text: str) -> int:
    """Насколько текст похож на настоящие слова: кириллическое слово — целиком из кириллицы,
    а латинское слово с диакритикой («Dvořák») всегда содержит и обычные латинские буквы.
    Неверная кодировка даёт смесь («Dvo°бk») или «латиницу» без единой ASCII-буквы («Ďĺňđîâ»)."""
    score = 0
    for word in re.findall(r"[^\W\d_]+", text):
        if word.isascii():
            continue
        cyrillic = sum("Ѐ" <= ch <= "ӿ" for ch in word)
        ascii_letters = sum(ch.isascii() for ch in word)
        if cyrillic == len(word) or (cyrillic == 0 and ascii_letters):
            score += 1
        else:
            score -= 1
    return score - 5 * text.count("�")


def load(path: str | Path) -> Tree:
    return parse(decode(Path(path).read_bytes())[0])
