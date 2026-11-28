"""Изменение данных: добавление родственников, правка и удаление человека, материалы.

«+» на карточке: ребёнок, супруг(а), родитель, родной брат или сестра — всегда НОВЫЙ человек
(связывание с уже существующим — отдельный шаг). Все поля необязательны.
Связи строятся только через семьи (союзы), как и везде в проекте.
"""
import hashlib
from pathlib import Path

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from .images import IMAGE_ERRORS, check_image, make_copies
from .models import Citation, Event, Family, Person, Place, Source, SourceFile
from .storage import material_filename

RELATIONS = ("child", "spouse", "parent", "sibling")


class EditError(ValueError):
    """Понятная пользователю причина, почему действие невозможно."""


def _text(data: dict, key: str) -> str:
    value = data.get(key) or ""
    return " ".join(str(value).split())


def find_or_create_place(tree, name: str) -> Place | None:
    """Место по названию (без учёта регистра, в том числе «Брно» = «брно», «Čechy» = «čechy»)
    в этом древе; если такого нет — новое.

    Сравнение — в Python (casefold): SQLite без учёта регистра сравнивает только латиницу.
    """
    name = " ".join((name or "").split())
    if not name:
        return None
    key = name.casefold()
    for place in Place.objects.filter(tree=tree).only("pk", "name"):
        if place.name.casefold() == key:
            return place
    return Place.objects.create(tree=tree, name=name)


def create_person(tree, data: dict) -> Person:
    sex = data.get("sex") if data.get("sex") in Person.Sex.values else Person.Sex.UNKNOWN
    person = Person(tree=tree, given_name=_text(data, "given_name"), patronymic=_text(data, "patronymic"),
                    birth_surname=_text(data, "birth_surname"), sex=sex,
                    is_living=bool(data.get("is_living")))
    person.full_clean(exclude=["tree", "code", "parent_family"])
    person.save()
    date, place = _text(data, "birth_date"), _text(data, "birth_place")
    if date or place:
        Event.objects.create(person=person, kind=Event.Kind.BIRTH, date=date,
                             place=find_or_create_place(tree, place))
    return person


@transaction.atomic
def add_relative(person: Person, relation: str, data: dict, family_id=None) -> Person:
    """Создать нового родственника для `person` и связать его через семью.

    child   — в семью `family_id` (союз этого человека) или в новую семью,
              где второй родитель неизвестен;
    spouse  — на пустое место в семье `family_id` (у детей этого человека второй
              родитель был неизвестен — новый супруг становится их родителем)
              или новая семья (повторный брак — просто ещё одна семья);
    parent  — на свободное место в семье родителей (создаётся, если её нет);
    sibling — в семью родителей (если родители неизвестны — семья без партнёров).
    """
    if relation not in RELATIONS:
        raise EditError(_("Неизвестный вид родства."))
    parents = person.parent_family
    if relation == "parent" and parents and parents.partner1_id and parents.partner2_id:
        raise EditError(_("У человека уже указаны оба родителя."))
    family = None
    if relation in ("child", "spouse") and family_id:
        try:
            family_id = int(family_id)
        except (TypeError, ValueError):
            raise EditError(_("Этот союз не относится к выбранному человеку.")) from None
        family = person.families.filter(pk=family_id).first()
        if family is None:
            raise EditError(_("Этот союз не относится к выбранному человеку."))
        if relation == "spouse" and family.partner1_id and family.partner2_id:
            raise EditError(_("У этой семьи уже указаны оба родителя."))

    tree = person.tree
    new = create_person(tree, data)

    if relation == "child":
        new.parent_family = family or Family.objects.create(tree=tree, partner1=person)
        new.save(update_fields=["parent_family"])
    elif relation == "spouse":
        if family is None:
            Family.objects.create(tree=tree, partner1=person, partner2=new)
        elif family.partner1_id:
            family.partner2 = new
            family.save(update_fields=["partner2"])
        else:
            family.partner1 = new
            family.save(update_fields=["partner1"])
    elif relation == "parent":
        if parents is None:
            person.parent_family = Family.objects.create(tree=tree, partner1=new)
            person.save(update_fields=["parent_family"])
        elif not parents.partner1_id:
            parents.partner1 = new
            parents.save(update_fields=["partner1"])
        else:
            parents.partner2 = new
            parents.save(update_fields=["partner2"])
    else:  # sibling
        if parents is None:
            parents = Family.objects.create(tree=tree)
            person.parent_family = parents
            person.save(update_fields=["parent_family"])
        new.parent_family = parents
        new.save(update_fields=["parent_family"])
    return new


def save_key_events(person: Person, events: dict[str, Event], data: dict) -> None:
    """Записать дату и место ключевых событий (рождение, крещение, смерть, погребение).

    `events` — уже существующие события по виду, `data` — cleaned_data формы.
    Если дату и место стёрли, событие удаляется, но только когда в нём больше
    ничего нет (описания, значения, ссылок на источники).
    """
    for kind in ("BIRT", "CHR", "DEAT", "BURI"):
        date, place = _text(data, f"{kind}_date"), _text(data, f"{kind}_place")
        event = events.get(kind)
        if event is None:
            if date or place:
                Event.objects.create(person=person, kind=kind, date=date,
                                     place=find_or_create_place(person.tree, place))
            continue
        if not date and not place and not event.value and not event.description \
                and not event.citations.exists():
            event.delete()
            continue
        event.date, event.place = date, find_or_create_place(person.tree, place)
        event.save()


def deletion_summary(person: Person) -> list[str]:
    """Что исчезнет вместе с человеком — показывается перед удалением."""
    items = []
    for count, text in ((person.events.count(), _("События и факты: %(n)s")),
                        (person.names.count(), _("Варианты имени: %(n)s")),
                        (person.citations.count(), _("Ссылки на источники: %(n)s (сами источники останутся)"))):
        if count:
            items.append(text % {"n": count})
    return items


@transaction.atomic
def delete_person(person: Person, typed_code: str) -> None:
    """Удаление — второе подтверждение: нужно ввести номер именно этого человека."""
    blockers = person.deletion_blockers()
    if blockers:
        raise EditError(_("Удалить нельзя: %(reasons)s.") % {"reasons": "; ".join(blockers)})
    if typed_code.strip().upper() != person.code:
        raise EditError(_("Номер не совпадает. Чтобы удалить, введите %(code)s.") % {"code": person.code})
    person.delete()


IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "gif", "webp", "tif", "tiff", "bmp"}


def file_sha256(upload) -> str:
    digest = hashlib.sha256()
    for chunk in upload.chunks():
        digest.update(chunk)
    upload.seek(0)
    return digest.hexdigest()


@transaction.atomic
def add_material(person: Person, category: str, upload, title: str = "", date: str = "") -> tuple[Source, bool]:
    """Источник или воспоминание: изображение + название + дата события.

    Один и тот же файл хранится один раз: если он уже загружен в этот раздел,
    существующий материал просто привязывается к человеку. Возвращает (материал, был_ли_уже).
    """
    if category not in Source.Category.values:
        raise EditError(_("Неизвестный раздел."))
    if upload is None:
        raise EditError(_("Выберите изображение."))
    if Path(upload.name).suffix.lower().lstrip(".") not in IMAGE_EXTENSIONS:
        raise EditError(_("Можно загрузить только изображение: JPG, PNG, GIF, WEBP, TIFF или BMP."))
    try:
        check_image(upload)
    except IMAGE_ERRORS:
        raise EditError(_("Файл не читается как изображение. Возможно, он повреждён.")) from None
    digest = file_sha256(upload)
    same = SourceFile.objects.select_related("source").filter(
        sha256=digest, source__category=category, source__tree=person.tree).first()
    if same:
        source, existed = same.source, True
    else:
        source = Source.objects.create(
            tree=person.tree, category=category, title=" ".join(title.split()) or Path(upload.name).stem,
            kind=Source.Kind.PHOTO if category == Source.Category.MEMORY else Source.Kind.OTHER,
            date=" ".join(date.split()))
        # Имя файла — номер человека и название с сайта: «P0042 Narození Petr 1904.jpg».
        upload.name = material_filename(person.code, source.title, Path(upload.name).suffix)
        stored = SourceFile(source=source, sha256=digest)
        try:
            stored.file.save(upload.name, upload, save=False)
            stored.save()
            make_copies(stored)
            Citation.objects.get_or_create(source=source, person=person, event=None)
        except BaseException:
            # Транзакция откатит записи в базе, а записанные файлы убираем сами — иначе на диске
            # остались бы файлы, о которых база не знает.
            for field in (stored.file, stored.thumbnail, stored.view_copy):
                if field:
                    field.storage.delete(field.name)
            raise
        return source, False
    Citation.objects.get_or_create(source=source, person=person, event=None)
    return source, existed


@transaction.atomic
def delete_material(person: Person, source_id: int, everywhere: bool = False) -> tuple[Source, bool]:
    """Убрать материал с карточки человека.

    Если материал есть только у этого человека или выбрано «у всех» — он удаляется совсем,
    вместе с файлом и копиями на диске (signals.delete_file_from_disk). Иначе отвязывается
    только от этого человека, у остальных остаётся. Возвращает (материал, удалён_совсем).
    """
    source = Source.objects.filter(tree=person.tree, pk=source_id, citations__person=person).first()
    if source is None:
        raise EditError(_("Такого материала у этого человека нет. Возможно, его уже удалили."))
    person.citations.filter(source=source).delete()
    if everywhere or not source.citations.exists():
        source.delete()
        return source, True
    return source, False


def error_text(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return " ".join(exc.messages)
    return str(exc)
