"""Мост между базой данных и ядром: БД → tree_engine.Tree → раскладка."""
from __future__ import annotations

from tree_engine import model as engine
from tree_engine.layout import CARD_H, CARD_W, compute_layout
from tree_engine.render_svg import line_paths

from .models import Event, Family, FamilyTree, Person


def build_tree(family_tree: FamilyTree) -> engine.Tree:
    """Древо пользователя из базы — в структуру ядра."""
    tree = engine.Tree()
    for p in Person.objects.filter(tree=family_tree):
        tree.people[str(p.pk)] = engine.Person(
            id=str(p.pk), given=p.given_name, patronymic=p.patronymic,
            surname=p.birth_surname, sex=p.sex, living=p.is_living,
            parent_family=str(p.parent_family_id) if p.parent_family_id else None)
    for e in Event.objects.select_related("place").filter(person__tree=family_tree):
        tree.people[str(e.person_id)].events.append(engine.Event(
            kind=e.kind, date=engine.FuzzyDate(e.date) if e.date else None,
            place=e.place.name if e.place else ""))
    orders = {str(p.pk): p.child_order
              for p in Person.objects.filter(tree=family_tree).exclude(child_order=None)}
    for f in Family.objects.filter(tree=family_tree):
        fid = str(f.pk)
        partners = [str(x) for x in (f.partner1_id, f.partner2_id) if x and str(x) in tree.people]
        tree.families[fid] = engine.Family(id=fid, partners=partners)
        for pid in partners:
            tree.people[pid].families.append(fid)
    for pid, person in tree.people.items():
        if person.parent_family not in tree.families:      # семья из чужого древа — не показываем
            person.parent_family = None
        if person.parent_family:
            tree.families[person.parent_family].children.append(pid)
    for fam in tree.families.values():
        fam.children.sort(key=lambda c: (orders.get(c) or 999, tree.people[c].birth_key))
    return tree


def root_id(family_tree: FamilyTree, tree: engine.Tree) -> str | None:
    """Опорный человек (от него считаются поколения); если не задан — первый в древе."""
    root = family_tree.root_person_id
    if root and str(root) in tree.people:
        return str(root)
    return next(iter(tree.people), None)


def tree_payload(family_tree: FamilyTree) -> dict:
    """Всё, что нужно браузеру для отрисовки: люди, координаты, линии."""
    tree = build_tree(family_tree)
    root = root_id(family_tree, tree)
    if root is None:
        return {"people": {}, "families": {}, "boxes": [], "unions": [], "lines": [], "rows": [],
                "width": 800, "height": 400, "card": {"w": CARD_W, "h": CARD_H},
                "root": None, "warnings": [], "problems": []}
    problems = tree.break_cycles()       # ошибки в данных, которые пользователь должен увидеть
    layout = compute_layout(tree, root)
    codes = dict(Person.objects.filter(tree=family_tree).values_list("pk", "code"))
    people = {}
    for pid, p in tree.people.items():
        birth = p.birth
        people[pid] = {
            "code": codes.get(int(pid), ""),
            "given": p.given, "patronymic": p.patronymic, "surname": p.surname,
            "sex": p.sex, "years": p.years(),
            "parent_family": p.parent_family, "families": p.families,
            "birth_place": birth.place if birth else "",
        }
    return {
        "people": people,
        "families": {fid: {"partners": f.partners, "children": f.children}
                     for fid, f in tree.families.items()},
        "boxes": [{"id": b.pid, "x": round(b.x, 1), "y": round(b.y, 1), "gen": b.gen}
                  for b in layout.boxes.values()],
        "unions": [{"id": u.fid, "x": round(u.x, 1), "y": round(u.y, 1)}
                   for u in layout.unions.values()],
        "lines": [{"kind": kind, "family": fid, "d": d} for kind, fid, d in line_paths(layout.lines)],
        "rows": [{"gen": g, "y": y} for g, y in sorted(layout.rows.items())],
        "width": round(layout.width), "height": round(layout.height),
        "card": {"w": CARD_W, "h": CARD_H},
        "root": root, "warnings": layout.warnings, "problems": problems,
    }
