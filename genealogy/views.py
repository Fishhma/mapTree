import json
import posixpath

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.text import capfirst
from django.utils.translation import get_language
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_POST
from django.views.i18n import JavaScriptCatalog
from django.views.static import serve

from tree_engine.model import FuzzyDate, lifespan
from tree_engine.scene import COLORS as SCENE_COLORS
from tree_engine.scene import build_scene

from .bridge import build_tree, cached_layout, root_id, tree_payload
from .export import FORMATS, PAPERS, render_file
from .editing import (EditError, add_material, add_relative, delete_material, delete_person, deletion_summary,
                      error_text, save_key_events)
from .forms import DATE_HINT, KEY_KINDS, person_forms
from .models import Event, FamilyTree, Person, Place, Source
from .onboarding import needs_start
from .storage import tree_folder
from .timeline import timeline

# Все страницы — только после входа (LoginRequiredMiddleware в настройках) и только
# со своим древом: человека из чужого древа не найти даже по прямой ссылке.


def user_tree(request) -> FamilyTree:
    return FamilyTree.of(request.user)


@ensure_csrf_cookie          # браузеру нужен CSRF-токен для добавления людей
def tree_page(request):
    return render(request, "genealogy/tree.html",
                  {"needs_start": needs_start(user_tree(request)), "date_hint": DATE_HINT})


def media_file(request, path):
    """Файлы материалов — только владельцу древа: media/trees/<его древо>/….

    Чужой файл, файл вне папки древа и попытки выйти из неё («..», «\\») — 404,
    как будто файла нет. Браузер может держать файл в кэше, но каждый раз спрашивает сервер.
    """
    normalized = posixpath.normpath(path)
    prefix = tree_folder(user_tree(request).pk) + "/"
    if "\\" in path or normalized != path or not normalized.startswith(prefix):
        raise Http404
    response = serve(request, normalized, document_root=settings.MEDIA_ROOT)
    response["Cache-Control"] = "private, no-cache"
    return response


def tree_api(request):
    return JsonResponse(tree_payload(user_tree(request)))


def download_tree(request, fmt=None):
    """Всё древо файлом для печати и просмотра: PDF (по умолчанию), PNG или SVG.

    ?format=pdf|png|svg, ?paper=fit|a4|a3|a2|a1|a0. Белый фон, заголовок с датой и числом людей,
    номера поколений с обеих сторон (genealogy/export.py, tree_engine/scene.py).
    """
    fmt = fmt or request.GET.get("format", "pdf")
    paper = request.GET.get("paper", "fit")
    if fmt not in FORMATS or paper not in PAPERS:
        return HttpResponse(_("Неизвестный формат или размер листа."), status=400)
    family_tree = user_tree(request)
    tree = build_tree(family_tree)
    root = root_id(family_tree, tree)
    if root is None:
        return HttpResponse(_("Древо пустое"), status=404)
    tree.break_cycles()
    layout = cached_layout(family_tree, tree, root)
    today = timezone.localdate()
    title = _("Родословное древо")
    people, generations = len(layout.boxes), len(layout.rows)
    subtitle = " · ".join([
        date_format(today, "j E Y"),
        ngettext("%(n)s человек", "%(n)s человек", people) % {"n": people},
        ngettext("%(n)s поколение", "%(n)s поколений", generations) % {"n": generations},
    ])
    scene = build_scene(tree, layout, root, title=title, subtitle=subtitle,
                        background=SCENE_COLORS["white"], both_rulers=True)
    data, content_type = render_file(scene, fmt, paper, title)
    response = HttpResponse(data, content_type=content_type)
    name = f"drevo-{today:%Y-%m-%d}" + ("" if paper == "fit" or fmt == "svg" else f"-{paper}")
    response["Content-Disposition"] = f'attachment; filename="{name}.{fmt}"'
    return response


def tree_svg(request):
    """Прежний адрес /tree.svg — то же древо для печати в SVG."""
    return download_tree(request, "svg")


def _brief(p: Person | None):
    if p is None:
        return None
    events = list(p.events.all())
    pick = lambda *kinds: next((e for k in kinds for e in events if e.kind == k), None)  # noqa: E731
    birth, death = pick("BIRT", "CHR"), pick("DEAT", "BURI")
    years = lifespan(FuzzyDate(birth.date) if birth and birth.date else None, death is not None,
                     FuzzyDate(death.date) if death and death.date else None, p.is_living)
    name = " ".join(x for x in (p.given_name, p.patronymic, p.birth_surname) if x) or "?"
    return {"id": str(p.pk), "code": p.code, "name": name, "sex": p.sex, "years": years}


def _event(e: Event):
    return {"kind": e.kind, "label": e.label, "date": e.date_display,
            "place": e.place.name if e.place else "", "value": e.value,
            "description": e.description}


def person_api(request, pk):
    person = get_object_or_404(
        Person.objects.prefetch_related("events__place", "names", "citations__source__files",
                                        "citations__event"), pk=pk, tree=user_tree(request))
    own = list(person.events.all())
    key = []
    for kind in ("BIRT", "CHR", "DEAT", "BURI"):
        found = [e for e in own if e.kind == kind]
        key.append(_event(found[0]) if found else
                   {"kind": kind, "label": Event.Kind(kind).label, "date": "", "place": "",
                    "value": "", "description": ""})
    families = []
    for fam in person.families.prefetch_related("events__place", "children__events"):
        spouse = fam.partner2 if fam.partner1_id == person.pk else fam.partner1
        families.append({
            "id": str(fam.pk),
            "spouse": _brief(spouse),
            "events": [_event(e) for e in fam.events.all()],
            "children": [_brief(c) for c in fam.children.all()],
        })
    parents, siblings = [], []
    if person.parent_family:
        pf = person.parent_family
        parents = [_brief(p) for p in (pf.partner1, pf.partner2) if p]
        siblings = [_brief(c) for c in pf.children.exclude(pk=person.pk)]
    sources = []
    details_url = reverse("person-page", args=[person.code])
    for c in person.citations.all():
        s = c.source
        files = list(s.files.all())
        for f in files:
            f.ensure_copies()                  # в панели — лёгкое превью, а не многомегабайтный скан
        sources.append({
            "id": s.pk, "title": s.title, "kind": s.get_kind_display(), "date": s.date_display,
            "repository": s.repository, "reference": s.reference, "detail": c.detail,
            "event": c.event.label if c.event else "",
            "files": [{"url": f.view_url, "thumb": f.preview_url,
                       "caption": f.caption or f.file.name.rsplit("/", 1)[-1],
                       "is_image": f.is_image} for f in files],
            # Материал открывается на странице человека (вкладка), а не в админке:
            # приглашённые пользователи — не администраторы.
            "url": details_url + ("#memories" if s.category == Source.Category.MEMORY else "#sources"),
        })
    data = _brief(person)
    data.update({
        "given": person.given_name, "patronymic": person.patronymic,
        "surname": person.birth_surname, "sex_label": person.get_sex_display(),
        "notes": person.notes,
        "key": key,
        "events": [_event(e) for e in own if e.kind not in Event.KEY_KINDS | Event.FACT_KINDS],
        "facts": [_event(e) for e in own if e.kind in Event.FACT_KINDS],
        "names": [{"kind": n.get_kind_display(), "name": str(n), "note": n.note,
                   "date": FuzzyDate(n.date).display(get_language()) if n.date else ""}
                  for n in person.names.all()],
        "parents": parents, "siblings": siblings, "families": families, "sources": sources,
        "details_url": details_url,
    })
    return JsonResponse(data)


@require_POST
def add_relative_api(request, pk):
    """«+» на карточке: создать нового родственника. Тело — JSON с полями формы."""
    person = get_object_or_404(Person, pk=pk, tree=user_tree(request))
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        return JsonResponse({"error": _("Неверный запрос.")}, status=400)
    if not isinstance(body, dict):
        return JsonResponse({"error": _("Неверный запрос.")}, status=400)
    try:
        new = add_relative(person, body.get("relation"), body, body.get("family"))
    except (EditError, ValidationError) as exc:
        return JsonResponse({"error": error_text(exc)}, status=400)
    return JsonResponse({"id": str(new.pk), "code": new.code}, status=201)


def about_view(person: Person) -> dict:
    """Вкладка «О человеке» для чтения: только заполненное, даты словами на языке интерфейса.

    Берётся из базы, а не из формы: если в форме ошибки, здесь — то, что сохранено.
    """
    events = list(person.events.select_related("place"))
    label = lambda name: capfirst(Person._meta.get_field(name).verbose_name)   # noqa: E731
    main = [(label(name), getattr(person, name))
            for name in ("given_name", "patronymic", "birth_surname") if getattr(person, name)]
    if person.sex != Person.Sex.UNKNOWN:
        main.append((label("sex"), person.get_sex_display()))
    key = []
    for kind in KEY_KINDS:                    # как в форме: первое событие каждого вида
        e = next((e for e in events if e.kind == kind), None)
        if e and (e.date or e.place):
            key.append(_event(e))
    other = [_event(e) for e in events if e.kind not in (*KEY_KINDS, "MARR", "DIV")]
    names = [{"kind": n.get_kind_display(), "name": str(n), "note": n.note,
              "date": FuzzyDate(n.date).display(get_language()) if n.date else ""}
             for n in person.names.all()]
    return {"main": main, "is_living": person.is_living, "key": key, "other": other,
            "names": names, "notes": person.notes,
            "empty": not (main or person.is_living or key or other or names or person.notes)}


def _person_context(person, forms_, notice="", notice_kind="info", delete_error="", editing=False):
    pf = person.parent_family
    families = []
    for fam in person.families.select_related("partner1", "partner2"):
        spouse = fam.partner2 if fam.partner1_id == person.pk else fam.partner1
        families.append({"spouse": spouse, "children": list(fam.children.all())})
    return {
        "person": person, **forms_,
        # Сначала просмотр; форма — по кнопке «Изменить» (?edit=1 без JS) и после неудачного сохранения.
        "about_mode": "edit" if editing or notice_kind == "error" else "view",
        "about_view": about_view(person),
        "years": _brief(person)["years"],
        "timeline": timeline(person),
        "parents": pf.partners if pf else [],
        "siblings": list(pf.children.exclude(pk=person.pk)) if pf else [],
        "families": families,
        "sources": materials(person, Source.Category.SOURCE),
        "memories": materials(person, Source.Category.MEMORY),
        "places": Place.objects.filter(tree=person.tree).values_list("name", flat=True),
        "date_hint": DATE_HINT,
        "blockers": person.deletion_blockers(),
        "summary": deletion_summary(person),
        "notice": notice, "notice_kind": notice_kind, "delete_error": delete_error,
    }


def materials(person, category) -> list[dict]:
    """Источники или воспоминания человека по дате события; у каждого — кто ещё к нему привязан."""
    items, seen = [], set()
    citations = person.citations.filter(source__category=category).select_related("source") \
        .prefetch_related("source__files", "source__citations__person")
    for c in citations:
        source = c.source
        if source.pk in seen:
            continue
        seen.add(source.pk)
        files = list(source.files.all())
        for f in files:
            f.ensure_copies()
        others = {x.person_id: x.person for x in source.citations.all() if x.person_id != person.pk}
        items.append({"source": source, "image": next((f for f in files if f.is_image), None),
                      "files": files, "others": list(others.values())})
    items.sort(key=lambda i: (i["source"].sort_key, i["source"].title.lower()))
    return items


MATERIAL_TABS = {Source.Category.SOURCE: ("sources", "_person_sources.html"),
                 Source.Category.MEMORY: ("memories", "_person_memories.html")}


@require_POST
def add_material_view(request, code):
    """«Добавить» во вкладке «Источники» или «Воспоминания»: изображение, название, дата события."""
    person = get_object_or_404(Person, code=code, tree=user_tree(request))
    category = request.POST.get("category", "")
    is_fetch = request.headers.get("X-Requested-With") == "fetch"
    try:
        source, existed = add_material(person, category, request.FILES.get("file"),
                                       request.POST.get("title", ""), request.POST.get("date", ""))
    except EditError as exc:
        if is_fetch:
            return JsonResponse({"status": "error", "message": str(exc)}, status=400)
        messages.error(request, str(exc))
        return redirect(reverse("person-page", args=[code]) + "#" + MATERIAL_TABS.get(category, ("about",))[0])
    notice = (_("Такой файл уже есть: «%(title)s». Он привязан к этому человеку.") if existed
              else _("Добавлено: «%(title)s».")) % {"title": source.title}
    return _materials_answer(request, person, category, notice, is_fetch)


@require_POST
def delete_material_view(request, code, source_id):
    """Удаление с карточки материала: совсем или только у этого человека (scope=all / person)."""
    person = get_object_or_404(Person, code=code, tree=user_tree(request))
    is_fetch = request.headers.get("X-Requested-With") == "fetch"
    try:
        source, gone = delete_material(person, source_id, everywhere=request.POST.get("scope") == "all")
    except EditError as exc:
        if is_fetch:
            return JsonResponse({"status": "error", "message": str(exc)}, status=400)
        messages.error(request, str(exc))
        return redirect("person-page", code)
    notice = (_("Удалено: «%(title)s».") if gone
              else _("«%(title)s» больше не относится к этому человеку. У остальных материал остался.")) \
        % {"title": source.title}
    return _materials_answer(request, person, source.category, notice, is_fetch)


def _materials_answer(request, person, category, notice, is_fetch):
    """Ответ после добавления или удаления: обновлённая вкладка (fetch) или переход на неё."""
    tab, template = MATERIAL_TABS[category]
    if not is_fetch:
        messages.success(request, notice)
        return redirect(reverse("person-page", args=[person.code]) + "#" + tab)
    items = materials(person, category)
    html = render_to_string(f"genealogy/{template}",
                            {"person": person, tab: items, "notice": notice, "date_hint": DATE_HINT}, request)
    return JsonResponse({"status": "success", "tab": tab, "count": len(items), "html": html})


def _save_person(person, forms_) -> tuple[str, str]:
    """Сохранить все формы страницы. Возвращает (текст уведомления, вид: success / info)."""
    if not any(f.has_changed() for f in forms_.values()):
        return _("Изменений нет."), "info"
    with transaction.atomic():
        forms_["form"].save()
        save_key_events(person, forms_["events_form"].events, forms_["events_form"].cleaned_data)
        forms_["other_events"].save()
        forms_["names"].save()
    return _("Изменения сохранены."), "success"


def person_page(request, code):
    """Страница человека: вкладки «О человеке», «Источники», «Воспоминания».

    Правка и удаление — только здесь. Браузер отправляет формы через fetch
    (заголовок X-Requested-With: fetch) и получает обратно готовый HTML вкладки,
    поэтому в истории браузера не копятся одинаковые страницы. Без JS работает
    обычная отправка формы с переадресацией.
    """
    person = get_object_or_404(Person, code=code, tree=user_tree(request))
    is_fetch = request.headers.get("X-Requested-With") == "fetch"
    forms_ = person_forms(person)
    notice, notice_kind, delete_error = "", "info", ""

    if request.method == "POST" and request.POST.get("action") == "delete":
        try:
            delete_person(person, request.POST.get("confirm_code", ""))
        except EditError as exc:
            if is_fetch:
                return JsonResponse({"status": "error", "message": str(exc)}, status=400)
            delete_error = str(exc)
        else:
            messages.success(request, _("%(code)s удалён(а).") % {"code": person.code})
            if is_fetch:
                return JsonResponse({"status": "deleted", "redirect": reverse("tree")})
            return redirect("tree")
    elif request.method == "POST":
        bound = person_forms(person, request.POST)
        if all(f.is_valid() for f in bound.values()):
            notice, notice_kind = _save_person(person, bound)
            if not is_fetch:
                messages.add_message(request, messages.SUCCESS if notice_kind == "success" else messages.INFO,
                                     notice)
                return redirect("person-page", code=person.code)
            person.refresh_from_db()
            forms_ = person_forms(person)
        else:
            forms_, notice, notice_kind = bound, _("Проверьте выделенные поля."), "error"
            person.refresh_from_db()     # формы уже поменяли объект в памяти, но в базе — прежнее

    context = _person_context(person, forms_, notice, notice_kind, delete_error,
                              editing=request.method == "GET" and request.GET.get("edit") == "1")
    if is_fetch:
        return JsonResponse({
            "status": notice_kind,
            "header": render_to_string("genealogy/_person_header.html", context, request),
            "about": render_to_string("genealogy/_person_about.html", context, request),
        }, status=400 if notice_kind == "error" else 200)
    return render(request, "genealogy/person.html", context)


class JavaScriptTranslations(JavaScriptCatalog):
    """Переводы для JS (gettext, ngettext, interpolate) — из locale/*/LC_MESSAGES/djangojs.po.

    Стандартный каталог Django ищет переводы только в папках приложений, а наши лежат в LOCALE_PATHS.
    """
    def get_paths(self, packages):
        from django.conf import settings
        return [str(path) for path in settings.LOCALE_PATHS]


js_translations = never_cache(JavaScriptTranslations.as_view())
