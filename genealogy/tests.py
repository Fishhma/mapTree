"""Тесты Django-части.  Запуск: python manage.py test"""
import json
import os
import unittest
from pathlib import Path

from datetime import timedelta

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TestCase, TransactionTestCase
from django.utils import timezone

from .models import (Citation, Event, Family, FamilyTree, Invitation, LoginAttempt, Person, Place, Source,
                     SourceFile, UserProfile)

GED = Path(__file__).resolve().parent.parent / "tests" / "rootsmagic_tree.ged"


def family(p1=None, p2=None, children=()):
    tree = next(x.tree for x in (p1, p2, *children) if x)
    f = Family.objects.create(tree=tree, partner1=p1, partner2=p2)
    for c in children:
        c.parent_family = f
        c.save()
    return f


class SmallTreeMixin:
    """Владелец древа уже вошёл на сайт. make_tree():
    Дед → Radek (два брака: Vojtěch от первого, Lukáš от второго) + дядя."""

    def setUp(self):
        self.user = User.objects.create_user("owner", password="Древо-пароль-1")
        self.tree = FamilyTree.objects.create(owner=self.user)
        self.client.force_login(self.user)

    def person(self, **fields):
        return Person.objects.create(tree=self.tree, **fields)

    def make_tree(self):
        P = lambda name, sex="M": self.person(given_name=name, sex=sex)  # noqa: E731
        self.ded, self.radek, self.uncle = P("Дед"), P("Radek"), P("Дядя")
        self.wife1, self.darya = P("Жена 1", "F"), P("Дарья", "F")
        self.vojtech, self.lukas = P("Vojtěch"), P("Lukáš")
        family(self.ded, None, [self.radek, self.uncle])
        family(self.radek, self.wife1, [self.vojtech])
        family(self.radek, self.darya, [self.lukas])
        Event.objects.create(person=self.vojtech, kind="BIRT", date="1986")
        Event.objects.create(person=self.lukas, kind="BIRT", date="6.1.2007")
        self.tree.root_person = self.lukas
        self.tree.save()


class ModelTest(SmallTreeMixin, TestCase):
    def test_own_numbering(self):
        a, b = self.person(), self.person()
        self.assertRegex(a.code, r"^P\d{4}$")
        self.assertEqual(int(b.code[1:]), int(a.code[1:]) + 1)

    def test_person_without_any_data_is_allowed(self):
        p = self.person()
        self.assertEqual(p.given_name, "")
        self.assertIn("?", str(p))

    def test_dates_are_normalized_and_sorted(self):
        p = self.person()
        e = Event.objects.create(person=p, kind="BIRT", date="10.08.1962")
        self.assertEqual(e.date, "10 AUG 1962")
        self.assertEqual(e.date_display, "10 августа 1962")
        self.assertEqual(e.sort_key, 19620810)
        self.assertEqual(Event.objects.create(person=p, kind="DEAT", date="около 2030").date, "ABT 2030")

    def test_surname_change_does_not_break_anything(self):
        self.make_tree()
        self.lukas.birth_surname = "Seková"
        self.lukas.save()
        self.assertEqual(self.client.get("/api/tree/").status_code, 200)


class DeletionTest(SmallTreeMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.make_tree()
        self.admin = User.objects.create_superuser("admin", "a@a.cz", "pw")
        self.client.force_login(self.admin)

    def test_blockers(self):
        self.assertTrue(self.radek.deletion_blockers())              # есть дети
        self.assertEqual(self.uncle.deletion_blockers(), [])         # один из нескольких детей
        self.assertEqual(self.vojtech.deletion_blockers(), [])

    def test_admin_refuses_blocked_delete(self):
        r = self.client.get(f"/admin/genealogy/person/{self.radek.pk}/delete/")
        self.assertEqual(r.status_code, 403)

    def test_admin_deletes_after_confirmation(self):
        url = f"/admin/genealogy/person/{self.uncle.pk}/delete/"
        self.assertEqual(self.client.get(url).status_code, 200)       # 1-е подтверждение
        self.client.post(url, {"post": "yes"})                        # 2-е подтверждение
        self.assertFalse(Person.objects.filter(pk=self.uncle.pk).exists())

    def test_hollow_family_removed_after_deleting_childless_partner(self):
        # Типичный случай: удалили бездетную жену — от брака не должен остаться отросток.
        lone = self.person(given_name="Бездетная")
        fam = family(self.uncle, lone)
        lone.delete()
        self.assertFalse(Family.objects.filter(pk=fam.pk).exists())

    def test_family_with_children_survives_partner_deletion(self):
        ded_family = self.radek.parent_family
        self.ded.delete()                                            # родоначальник: выше никого
        ded_family.refresh_from_db()
        self.assertEqual(ded_family.children.count(), 2)            # Radek и дядя остались братьями

    def test_deleting_a_person_does_not_touch_other_families_or_trees(self):
        # Брак из GEDCOM, где супруг неизвестен, но есть дата: «пустой», но с данными.
        lone_marriage = family(self.uncle)
        Event.objects.create(family=lone_marriage, kind="MARR", date="1950")
        other_user = User.objects.create_user("cizi", password="x")
        other_tree = FamilyTree.of(other_user)
        foreign = Family.objects.create(tree=other_tree, partner1=Person.objects.create(tree=other_tree))
        self.vojtech.delete()
        self.assertTrue(Family.objects.filter(pk=lone_marriage.pk).exists())
        self.assertTrue(Family.objects.filter(pk=foreign.pk).exists())

    def test_migration_cleanup_function_removes_only_hollow_families(self):
        from .signals import drop_hollow_families
        hollow = family(self.uncle)                                 # один партнёр, без детей
        kept = family(self.uncle, None, [self.person()])  # один партнёр, но есть ребёнок
        self.assertEqual(drop_hollow_families(), 1)
        self.assertFalse(Family.objects.filter(pk=hollow.pk).exists())
        self.assertTrue(Family.objects.filter(pk=kept.pk).exists())

    def test_admin_pages_open(self):
        for url in ["/admin/", "/admin/genealogy/person/", f"/admin/genealogy/person/{self.radek.pk}/change/",
                    "/admin/genealogy/family/", f"/admin/genealogy/family/{self.radek.families.first().pk}/change/",
                    "/admin/genealogy/source/add/", "/admin/genealogy/place/", "/admin/genealogy/familytree/",
                    "/admin/genealogy/invitation/", "/admin/genealogy/invitation/add/"]:
            self.assertEqual(self.client.get(url).status_code, 200, url)


class ApiTest(SmallTreeMixin, TestCase):
    def test_empty_tree(self):
        data = self.client.get("/api/tree/").json()
        self.assertEqual(data["boxes"], [])

    def test_tree_layout(self):
        self.make_tree()
        data = self.client.get("/api/tree/").json()
        self.assertEqual(len(data["boxes"]), 7)
        gen = {b["id"]: b["gen"] for b in data["boxes"]}
        self.assertEqual(gen[str(self.vojtech.pk)], gen[str(self.lukas.pk)])   # одно поколение
        self.assertEqual(gen[str(self.lukas.pk)], 1)
        self.assertEqual(data["root"], str(self.lukas.pk))

    def test_person_card(self):
        self.make_tree()
        p = self.client.get(f"/api/people/{self.radek.pk}/").json()
        self.assertEqual(len(p["families"]), 2)
        self.assertEqual(p["parents"][0]["name"], "Дед")
        self.assertEqual(p["siblings"][0]["name"], "Дядя")
        self.assertEqual(p["details_url"], f"/people/{self.radek.code}/")
        m = self.client.get(f"/api/people/{self.lukas.pk}/").json()
        self.assertEqual(m["key"][0]["date"], "6 января 2007")

    def test_print_svg(self):
        self.make_tree()
        r = self.client.get("/tree.svg")
        self.assertEqual(r["Content-Type"], "image/svg+xml; charset=utf-8")
        self.assertIn(b"<svg", r.content)

    def test_page(self):
        self.assertContains(self.client.get("/"), "Найти человека")


class AddRelativeTest(SmallTreeMixin, TestCase):
    """«+» на карточке: POST /api/people/<pk>/add/."""

    def setUp(self):
        super().setUp()
        self.make_tree()

    def add(self, person, relation, **fields):
        return self.client.post(f"/api/people/{person.pk}/add/", {"relation": relation, **fields},
                                content_type="application/json")

    def new_person(self, response):
        self.assertEqual(response.status_code, 201, response.content)
        return Person.objects.get(pk=response.json()["id"])

    def test_child_into_chosen_marriage(self):
        second = Family.objects.get(partner1=self.radek, partner2=self.darya)
        kid = self.new_person(self.add(self.radek, "child", family=second.pk, given_name="Сводная",
                                       sex="F", birth_date="01.02.2010", birth_place="Brno"))
        self.assertEqual(kid.parent_family, second)
        self.assertRegex(kid.code, r"^P\d{4}$")
        birth = kid.events.get(kind="BIRT")
        self.assertEqual((birth.date, birth.place.name), ("1 FEB 2010", "Brno"))
        self.assertEqual(self.add(self.uncle, "child", birth_place="brno").status_code, 201)
        self.assertEqual(Place.objects.count(), 1)                 # место не задвоилось

    def test_child_without_family_gets_union_with_unknown_partner(self):
        kid = self.new_person(self.add(self.lukas, "child", is_living="on"))
        self.assertTrue(kid.is_living)
        fam = kid.parent_family
        self.assertEqual((fam.partner1, fam.partner2), (self.lukas, None))

    def test_child_of_foreign_family_is_refused(self):
        foreign = Family.objects.get(partner1=self.ded)
        count = Person.objects.count()
        r = self.add(self.lukas, "child", family=foreign.pk)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Person.objects.count(), count)            # ничего не создано

    def test_spouse_is_a_new_family(self):
        wife = self.new_person(self.add(self.radek, "spouse", given_name="Третья", sex="F"))
        self.assertEqual(self.radek.families.count(), 3)
        self.assertTrue(wife.families.filter(partner1=self.radek).exists())

    def test_spouse_becomes_other_parent_of_children(self):
        # Типичный случай: у Viktor дочь, мать неизвестна; добавляем жену как её мать.
        viktor, libuse = self.person(given_name="Viktor"), self.person(given_name="Libuše")
        fam = family(viktor, None, [libuse])
        hedvika = self.new_person(self.add(viktor, "spouse", family=fam.pk, given_name="Hedvika", sex="F"))
        fam.refresh_from_db()
        self.assertEqual((fam.partner1, fam.partner2), (viktor, hedvika))
        self.assertEqual(viktor.families.count(), 1)                # новой семьи не появилось
        tree = self.client.get("/api/tree/").json()
        self.assertEqual(sorted(tree["families"][str(fam.pk)]["partners"]), sorted([str(viktor.pk), str(hedvika.pk)]))
        self.assertEqual(tree["families"][str(fam.pk)]["children"], [str(libuse.pk)])

    def test_spouse_fills_first_slot_if_person_is_second(self):
        mother, kid = self.person(given_name="Мать"), self.person(given_name="Ребёнок")
        fam = family(None, mother, [kid])
        father = self.new_person(self.add(mother, "spouse", family=fam.pk))
        fam.refresh_from_db()
        self.assertEqual((fam.partner1, fam.partner2), (father, mother))

    def test_spouse_as_new_marriage_when_family_not_chosen(self):
        viktor, libuse = self.person(given_name="Viktor"), self.person(given_name="Libuše")
        fam = family(viktor, None, [libuse])
        self.new_person(self.add(viktor, "spouse", family=""))
        self.assertEqual(viktor.families.count(), 2)
        fam.refresh_from_db()
        self.assertIsNone(fam.partner2)                            # у дочери мать по-прежнему неизвестна

    def test_spouse_into_full_or_foreign_family_is_refused(self):
        count = Person.objects.count()
        full = Family.objects.get(partner1=self.radek, partner2=self.darya)
        self.assertEqual(self.add(self.radek, "spouse", family=full.pk).status_code, 400)
        foreign = Family.objects.get(partner1=self.ded)
        self.assertEqual(self.add(self.radek, "spouse", family=foreign.pk).status_code, 400)
        self.assertEqual(Person.objects.count(), count)            # ничего не создано

    def test_parent_fills_free_slot_then_refuses(self):
        babka = self.new_person(self.add(self.radek, "parent", given_name="Бабка", sex="F"))
        fam = Person.objects.get(pk=self.radek.pk).parent_family
        self.assertEqual({fam.partner1, fam.partner2}, {self.ded, babka})
        self.assertEqual(self.uncle.parent_family_id, fam.pk)      # общая мать у братьев
        self.assertEqual(self.add(self.radek, "parent").status_code, 400)

    def test_parent_of_person_without_parents(self):
        father = self.new_person(self.add(self.ded, "parent", sex="M"))
        self.assertEqual(Person.objects.get(pk=self.ded.pk).parent_family.partner1, father)

    def test_sibling(self):
        sister = self.new_person(self.add(self.lukas, "sibling", sex="F"))
        self.assertEqual(sister.parent_family_id, self.lukas.parent_family_id)
        lone = self.new_person(self.add(self.ded, "sibling"))      # родители деда неизвестны
        fam = Person.objects.get(pk=self.ded.pk).parent_family
        self.assertEqual((fam.partners, lone.parent_family), ([], fam))
        self.assertEqual(len(self.client.get("/api/tree/").json()["boxes"]), 9)

    def test_bad_requests(self):
        self.assertEqual(self.add(self.lukas, "cousin").status_code, 400)
        self.assertEqual(self.client.get(f"/api/people/{self.lukas.pk}/add/").status_code, 405)
        r = self.client.post(f"/api/people/{self.lukas.pk}/add/", "не json", content_type="application/json")
        self.assertEqual(r.status_code, 400)

    def test_csrf_is_required(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        r = client.post(f"/api/people/{self.lukas.pk}/add/", {"relation": "child"},
                                                 content_type="application/json")
        self.assertEqual(r.status_code, 403)


class PersonPageTest(SmallTreeMixin, TestCase):
    """Страница /people/P0001/: вкладки, правка и удаление только здесь."""

    def setUp(self):
        super().setUp()
        self.make_tree()

    def url(self, person):
        return f"/people/{person.code}/"

    def page_data(self, person, **changes):
        """Что браузер отправит, если ничего не трогать; changes правят поля (None — убрать поле)."""
        from .forms import person_forms
        data = {}
        for f in person_forms(Person.objects.get(pk=person.pk)).values():
            parts = [f.management_form, *f.forms] if hasattr(f, "management_form") else [f]
            for form in parts:
                for bound in form:
                    value = bound.value()
                    if value is not None and value is not False and value != "":
                        data[bound.html_name] = value
        for key, value in changes.items():
            if value is None:
                data.pop(key, None)
            else:
                data[key] = value
        return data

    def save(self, person, follow=False, fetch=False, **changes):
        headers = {"X-Requested-With": "fetch"} if fetch else {}
        return self.client.post(self.url(person), self.page_data(person, **changes), follow=follow,
                                headers=headers)

    def test_page_shows_person_and_family(self):
        r = self.client.get(self.url(self.radek))
        self.assertContains(r, "Radek")
        self.assertContains(r, self.url(self.lukas))              # ссылка на ребёнка
        self.assertContains(r, "Удалить нельзя")                    # у Radek есть и отец, и дети
        for tab in ("О человеке", 'Источники (<span data-count="sources">0</span>)',
                    'Воспоминания (<span data-count="memories">0</span>)'):
            self.assertContains(r, tab)
        self.assertEqual(self.client.get("/people/P9999/").status_code, 404)

    def test_birth_date_shown_in_user_format(self):
        self.assertContains(self.client.get(self.url(self.lukas)), 'value="06.01.2007"')

    def test_timeline_has_own_events_marriages_and_children(self):
        Event.objects.create(family=self.radek.families.get(partner2=self.darya), kind="MARR", date="2005")
        titles = [t["title"] for t in self.client.get(self.url(self.radek)).context["timeline"]]
        self.assertEqual(titles, ["Рождение сына", "Брак", "Рождение сына", "Брак"])   # 1986, 2005, 2007, без даты

    def test_save_fields_and_key_events(self):
        r = self.save(self.uncle, given_name="Дядя Ваня", patronymic="Петрович", sex="M",
                      BIRT_date="около 1950", BIRT_place="Brno", DEAT_date="2.3.2020", notes="Жил долго.")
        self.assertRedirects(r, self.url(self.uncle))
        uncle = Person.objects.get(pk=self.uncle.pk)
        self.assertEqual((uncle.given_name, uncle.patronymic, uncle.notes),
                         ("Дядя Ваня", "Петрович", "Жил долго."))
        self.assertEqual(uncle.events.get(kind="BIRT").date, "ABT 1950")
        self.assertEqual(uncle.events.get(kind="BIRT").place.name, "Brno")
        self.assertEqual(uncle.events.get(kind="DEAT").date, "2 MAR 2020")

    def test_clearing_key_event_removes_it(self):
        self.save(self.vojtech, BIRT_date=None)                     # дату рождения стёрли
        self.assertFalse(self.vojtech.events.filter(kind="BIRT").exists())

    def test_cleared_event_with_description_is_kept(self):
        Event.objects.filter(person=self.vojtech, kind="BIRT").update(description="в роддоме")
        self.save(self.vojtech, BIRT_date=None)
        self.assertEqual(self.vojtech.events.get(kind="BIRT").date, "")

    def test_save_without_changes_says_so(self):
        self.assertContains(self.save(self.lukas, follow=True), "Изменений нет")
        self.assertContains(self.save(self.lukas, given_name="Мариан", follow=True), "Изменения сохранены")

    def test_fetch_save_returns_fragments_without_redirect(self):
        r = self.save(self.lukas, fetch=True, given_name="Мариан")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["status"], "success")
        self.assertIn("Изменения сохранены", data["about"])
        self.assertIn("Мариан", data["header"])
        r = self.save(self.lukas, fetch=True)
        self.assertIn("Изменений нет", r.json()["about"])

    def test_other_events_and_names(self):
        r = self.save(self.lukas, **{
            "events-TOTAL_FORMS": "1", "events-0-kind": "RESI", "events-0-date": "2010-2015",
            "events-0-place_name": "Praha", "events-0-description": "с мамой",
            "names-TOTAL_FORMS": "1", "names-0-kind": "translit", "names-0-given_name": "Мариан"})
        self.assertRedirects(r, self.url(self.lukas))
        resi = self.lukas.events.get(kind="RESI")
        self.assertEqual((resi.date, resi.place.name, resi.description), ("BET 2010 AND 2015", "Praha", "с мамой"))
        self.assertEqual(self.lukas.names.get().given_name, "Мариан")
        page = self.client.get(self.url(self.lukas))
        self.assertContains(page, 'value="между 2010 и 2015"')
        self.assertContains(page, "Место жительства")             # и в хронологии
        self.save(self.lukas, **{"events-0-DELETE": "on", "names-0-DELETE": "on"})
        self.assertFalse(self.lukas.events.filter(kind="RESI").exists())
        self.assertFalse(self.lukas.names.exists())

    def test_invalid_row_is_reported(self):
        r = self.save(self.lukas, fetch=True, **{"events-TOTAL_FORMS": "1", "events-0-date": "1990"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("Проверьте выделенные поля", r.json()["about"])
        self.assertFalse(self.lukas.events.exclude(kind="BIRT").exists())

    def test_living_flag_changes_years(self):
        self.save(self.vojtech, is_living="on")
        self.assertEqual(self.client.get(f"/api/people/{self.vojtech.pk}/").json()["years"], "1986–")
        self.save(self.vojtech, is_living=None)
        self.assertEqual(self.client.get(f"/api/people/{self.vojtech.pk}/").json()["years"], "1986–?")

    def test_top_ancestor_can_be_deleted(self):
        r = self.client.get(self.url(self.ded))
        self.assertNotContains(r, "Удалить нельзя")
        self.client.post(self.url(self.ded), {"action": "delete", "confirm_code": self.ded.code})
        self.assertFalse(Person.objects.filter(pk=self.ded.pk).exists())
        radek = Person.objects.get(pk=self.radek.pk)
        self.assertEqual(radek.parent_family_id, self.uncle.parent_family_id)   # братья остались братьями

    def test_delete_needs_exact_code(self):
        r = self.client.post(self.url(self.uncle), {"action": "delete", "confirm_code": "P0000"})
        self.assertContains(r, "Номер не совпадает")
        self.assertTrue(Person.objects.filter(pk=self.uncle.pk).exists())
        r = self.client.post(self.url(self.uncle), {"action": "delete",
                                                    "confirm_code": self.uncle.code.lower()})
        self.assertRedirects(r, "/")
        self.assertFalse(Person.objects.filter(pk=self.uncle.pk).exists())

    def test_fetch_delete(self):
        url, fetch = self.url(self.uncle), {"X-Requested-With": "fetch"}
        r = self.client.post(url, {"action": "delete", "confirm_code": "x"}, headers=fetch)
        self.assertEqual((r.status_code, r.json()["status"]), (400, "error"))
        r = self.client.post(url, {"action": "delete", "confirm_code": self.uncle.code}, headers=fetch)
        self.assertEqual(r.json(), {"status": "deleted", "redirect": "/"})

    def test_blocked_person_cannot_be_deleted(self):
        r = self.client.post(self.url(self.radek), {"action": "delete", "confirm_code": self.radek.code})
        self.assertContains(r, "Удалить нельзя")
        self.assertTrue(Person.objects.filter(pk=self.radek.pk).exists())

    def test_tree_page_has_no_admin_button(self):
        self.assertNotContains(self.client.get("/"), "/admin/")

    def test_about_starts_as_read_view_and_edit_opens_form(self):
        from .models import PersonName
        Event.objects.filter(person=self.lukas, kind="BIRT").update(place=Place.objects.create(tree=self.tree, name="Brno"))
        PersonName.objects.create(person=self.lukas, kind="translit", given_name="Lukas")
        page = self.client.get(self.url(self.lukas))
        self.assertContains(page, 'data-mode="view"')
        self.assertContains(page, "6 января 2007")                  # дата словами в виде для чтения
        self.assertContains(page, '<span class="place">Brno</span>')
        self.assertContains(page, "Другое написание / транслитерация")
        self.assertContains(page, "?edit=1")                          # кнопка «Изменить» (без JS — ссылка)
        self.assertContains(page, 'value="06.01.2007"')               # форма тоже на странице, но скрыта
        self.assertContains(self.client.get(self.url(self.lukas) + "?edit=1"), 'data-mode="edit"')

    def test_empty_person_read_view_invites_to_edit(self):
        empty = self.person()
        page = self.client.get(self.url(empty))
        self.assertTrue(page.context["about_view"]["empty"])
        self.assertContains(page, "Сведений пока нет")

    def test_after_save_read_view_after_error_form(self):
        r = self.save(self.lukas, fetch=True, given_name="Мариан")
        self.assertIn('data-mode="view"', r.json()["about"])
        self.assertIn("<dd>Мариан</dd>", r.json()["about"])
        r = self.save(self.lukas, fetch=True, **{"events-TOTAL_FORMS": "1", "events-0-date": "1990"})
        self.assertIn('data-mode="edit"', r.json()["about"])
        self.assertIn("<dd>Мариан</dd>", r.json()["about"])            # в виде для чтения — сохранённое

    def test_material_dialog_offers_camera_on_touch_devices(self):
        page = self.client.get(self.url(self.lukas))
        self.assertContains(page, 'capture="environment"', count=2)   # источники и воспоминания
        self.assertContains(page, "Сфотографировать")


def image_bytes(fmt="JPEG", size=(1600, 1200), mode="RGB", color=(120, 90, 60)) -> bytes:
    """Настоящее маленькое изображение для тестов загрузки (вымышленное, однотонное)."""
    from io import BytesIO
    from PIL import Image
    out = BytesIO()
    Image.new(mode, size, color).save(out, fmt)
    return out.getvalue()


class MaterialsTest(SmallTreeMixin, TestCase):
    """«Добавить» в «Источниках» и «Воспоминаниях»: изображение + название + дата."""

    def setUp(self):
        import shutil
        import tempfile
        from django.test import override_settings
        super().setUp()
        self.make_tree()
        media = tempfile.mkdtemp()                     # файлы тестов — не в настоящий media/
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)

    def upload(self, person, category="memory", name="svadba.jpg", content=None, **fields):
        from django.core.files.uploadedfile import SimpleUploadedFile
        content = image_bytes() if content is None else content
        data = {"category": category, "file": SimpleUploadedFile(name, content), **fields}
        return self.client.post(f"/people/{person.code}/materials/", data, headers={"X-Requested-With": "fetch"})

    def test_add_memory_with_title_and_date(self):
        r = self.upload(self.lukas, title="Свадьба Игнаца", date="12.05.1890")
        self.assertEqual(r.status_code, 200, r.content)
        data = r.json()
        self.assertEqual((data["tab"], data["count"]), ("memories", 1))
        self.assertIn("Свадьба Игнаца", data["html"])
        self.assertIn("12 мая 1890", data["html"])
        source = Source.objects.get()
        self.assertEqual((source.category, source.date, source.kind), ("memory", "12 MAY 1890", "photo"))
        self.assertTrue(source.files.get().sha256)
        page = self.client.get(f"/people/{self.lukas.code}/")
        self.assertEqual(len(page.context["memories"]), 1)
        self.assertEqual(len(page.context["sources"]), 0)

    def test_title_defaults_to_file_name(self):
        self.upload(self.lukas, category="source", name="Narozeni Kamil 1890.png", content=image_bytes("PNG"))
        self.assertEqual(Source.objects.get().title, "Narozeni Kamil 1890")

    def test_same_file_is_stored_once_and_shared(self):
        self.upload(self.lukas, title="Семейное фото")
        r = self.upload(self.vojtech, name="kopie.jpg")                    # тот же файл, другое имя
        self.assertIn("уже есть", r.json()["html"])
        self.assertEqual(Source.objects.count(), 1)
        self.assertEqual(SourceFile.objects.count(), 1)
        self.assertEqual(Source.objects.get().citations.count(), 2)
        page = self.client.get(f"/people/{self.vojtech.code}/")
        self.assertContains(page, "Также у:")
        self.assertContains(page, self.lukas.full_name)

    def test_only_images_are_accepted(self):
        r = self.upload(self.lukas, name="dopis.pdf")
        self.assertEqual((r.status_code, r.json()["status"]), (400, "error"))
        r = self.client.post(f"/people/{self.lukas.code}/materials/", {"category": "memory"},
                             headers={"X-Requested-With": "fetch"})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Source.objects.exists())

    def test_page_has_add_buttons_and_delete_block_at_bottom(self):
        html = self.client.get(f"/people/{self.uncle.code}/").content.decode()
        self.assertEqual(html.count("data-add-material"), 2)
        self.assertEqual(html.count("data-dropzone"), 2)                  # зона «выберите или перетащите»
        self.assertIn('<dialog class="viewer"', html)
        self.assertGreater(html.index("danger-zone"), html.index("about-side"))

    def test_card_shows_small_sharp_preview_and_viewer_gets_original(self):
        from PIL import Image
        self.upload(self.lukas, category="source", name="matrika.jpg", content=image_bytes(size=(3000, 2000)))
        sf = SourceFile.objects.get()
        with Image.open(sf.thumbnail.path) as thumb:
            self.assertEqual((thumb.format, thumb.size), ("JPEG", (800, 533)))
        self.assertFalse(sf.view_copy)                                    # JPEG браузер покажет сам
        html = self.client.get(f"/people/{self.lukas.code}/").content.decode()
        self.assertIn(f'src="{sf.thumbnail.url}"', html)
        self.assertIn(f'data-view="{sf.file.url}"', html)

    def test_tiff_gets_jpeg_preview_and_viewing_copy(self):
        from PIL import Image
        self.upload(self.lukas, category="source", name="sken.tif",
                    content=image_bytes("TIFF", size=(4000, 3000), mode="I;16", color=40000))
        sf = SourceFile.objects.get()
        with Image.open(sf.view_copy.path) as view:
            self.assertEqual((view.format, view.size), ("JPEG", (3000, 2250)))
        html = self.client.get(f"/people/{self.lukas.code}/").content.decode()
        self.assertIn(f'src="{sf.thumbnail.url}"', html)
        self.assertIn(f'data-view="{sf.view_copy.url}"', html)

    def test_transparent_and_palette_images_get_white_background(self):
        from io import BytesIO
        from PIL import Image
        from .images import jpeg_copy
        for mode, color in (("RGBA", (0, 0, 0, 0)), ("P", 3), ("LA", (0, 0)), ("CMYK", (0, 0, 0, 0))):
            with Image.open(BytesIO(jpeg_copy(BytesIO(image_bytes("TIFF", (50, 40), mode, color)), 800).read())) as im:
                self.assertEqual((im.mode, im.size), ("RGB", (50, 40)), mode)

    def test_broken_image_is_rejected(self):
        r = self.upload(self.lukas, name="svadba.jpg", content=b"not really a jpeg")
        self.assertEqual(r.status_code, 400)
        self.assertIn("не читается", r.json()["message"])
        self.assertFalse(SourceFile.objects.exists())

    def test_old_files_get_preview_on_first_show(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        source = Source.objects.create(tree=self.tree, category="memory", title="Старое фото")
        Citation.objects.create(source=source, person=self.lukas)
        sf = SourceFile.objects.create(source=source, file=SimpleUploadedFile("stare.png", image_bytes("PNG")))
        self.assertFalse(sf.thumbnail)
        self.client.get(f"/people/{self.lukas.code}/")
        sf.refresh_from_db()
        self.assertTrue(sf.thumbnail)

    def test_copies_are_deleted_from_disk_with_the_file(self):
        import os
        self.upload(self.lukas, name="sken.tiff", content=image_bytes("TIFF"))
        sf = SourceFile.objects.get()
        paths = [sf.file.path, sf.thumbnail.path, sf.view_copy.path]
        self.assertTrue(all(os.path.exists(p) for p in paths))
        with self.captureOnCommitCallbacks(execute=True):
            sf.delete()
        self.assertFalse(any(os.path.exists(p) for p in paths))

    # ---------- удаление с карточки ----------

    def delete(self, person, source, scope="all"):
        return self.client.post(f"/people/{person.code}/materials/{source.pk}/delete/", {"scope": scope},
                                headers={"X-Requested-With": "fetch"})

    def test_material_of_one_person_is_deleted_with_files(self):
        import os
        self.upload(self.lukas, name="sken.tif", content=image_bytes("TIFF"), title="Křest")
        sf = SourceFile.objects.get()
        paths = [sf.file.path, sf.thumbnail.path, sf.view_copy.path]
        with self.captureOnCommitCallbacks(execute=True):
            r = self.delete(self.lukas, sf.source, scope="person")          # единственный — удаляется совсем
        data = r.json()
        self.assertEqual((r.status_code, data["tab"], data["count"]), (200, "memories", 0))
        self.assertIn("Удалено", data["html"])
        self.assertFalse(Source.objects.exists() or SourceFile.objects.exists())
        self.assertFalse(any(os.path.exists(p) for p in paths))

    def test_shared_material_can_be_removed_from_one_person_only(self):
        self.upload(self.lukas, title="Семейное фото")
        self.upload(self.vojtech)                                               # тот же файл — общий материал
        source = Source.objects.get()
        html = self.client.get(f"/people/{self.lukas.code}/").content.decode()
        self.assertIn(f'data-others="{self.vojtech.full_name}"', html)        # окно предложит выбор
        r = self.delete(self.lukas, source, scope="person")
        self.assertIn("У остальных материал остался", r.json()["html"])
        self.assertEqual(list(source.citations.values_list("person", flat=True)), [self.vojtech.pk])
        self.assertTrue(SourceFile.objects.exists())
        r = self.delete(self.lukas, source)                                   # у Мариана его уже нет
        self.assertEqual(r.status_code, 400)

    def test_shared_material_can_be_deleted_for_everyone(self):
        self.upload(self.lukas)
        self.upload(self.vojtech)
        self.delete(self.vojtech, Source.objects.get(), scope="all")
        self.assertFalse(Source.objects.exists())
        self.assertEqual(Citation.objects.count(), 0)

    def test_material_of_other_tree_cannot_be_deleted(self):
        self.upload(self.lukas)
        source = Source.objects.get()
        other = User.objects.create_user("cizi", password="x")
        Person.objects.create(tree=FamilyTree.of(other), code=self.lukas.code)
        self.client.force_login(other)
        r = self.delete(self.lukas, source)
        self.assertEqual(r.status_code, 400)
        self.assertTrue(Source.objects.exists())

    # ---------- имена и папки файлов (genealogy/storage.py) ----------

    def test_file_is_named_by_person_code_and_title(self):
        self.upload(self.lukas, title='Свадьба: «Игнац»?', name="IMG_0042.JPG")
        sf = SourceFile.objects.get()
        base = f"trees/{self.tree.pk}"
        name = f"{self.lukas.code} Свадьба «Игнац»"
        self.assertEqual(sf.file.name, f"{base}/memories/{name}.jpg")
        self.assertEqual(sf.thumbnail.name, f"{base}/thumbs/{name}.jpg")
        self.assertIn("%20", sf.file.url)                                   # пробелы в адресе — как положено

    def test_same_name_gets_a_number_and_sources_have_own_folder(self):
        for color in ((10, 20, 30), (40, 50, 60)):
            self.upload(self.lukas, category="source", title="Matrika", name="a.png",
                        content=image_bytes("PNG", color=color))
        names = sorted(SourceFile.objects.values_list("file", flat=True))
        folder = f"trees/{self.tree.pk}/sources/{self.lukas.code} Matrika"
        self.assertEqual(names, [f"{folder} (2).png", f"{folder}.png"])

    def test_long_title_is_shortened_in_file_name_only(self):
        title = "Очень длинное название " * 10
        self.upload(self.lukas, category="source", title=title, name="SKEN.TIF", content=image_bytes("TIFF"))
        sf = SourceFile.objects.get()
        stem = sf.file.name.rsplit("/", 1)[1].removesuffix(".tif")
        self.assertLessEqual(len(stem), len(self.lukas.code) + 1 + 80)     # название — не длиннее 80 знаков
        self.assertFalse(stem.endswith(" "))
        self.assertEqual(Source.objects.get().title, " ".join(title.split()))  # название на сайте — полностью

    def make_old_file(self, title="Старый скан", category="source", people=()):
        """Материал в прежней раскладке: media/sources/<год>/…, превью в thumbs/<год>/."""
        from django.core.files.base import ContentFile
        from django.core.files.storage import default_storage
        source = Source.objects.create(tree=self.tree, category=category, title=title)
        for person in people:
            Citation.objects.create(source=source, person=person)
        old = default_storage.save("sources/2025/scan_x7Kq.jpg", ContentFile(image_bytes()))
        thumb = default_storage.save("thumbs/2025/scan_x7Kq.jpg", ContentFile(image_bytes(size=(80, 60))))
        sf = SourceFile(source=source, file=old, thumbnail=thumb, view_copy="views/2025/gone.jpg")
        sf.save()
        return sf

    def test_old_files_move_into_tree_folder_with_readable_names(self):
        import os
        from django.core.files.storage import default_storage
        from .storage import relocate_files
        sf = self.make_old_file(people=(self.vojtech, self.lukas))          # первым добавлен Vojtěch
        old_paths = (sf.file.path, sf.thumbnail.path)
        self.assertEqual(relocate_files(SourceFile, Citation), 1)
        sf.refresh_from_db()
        base = f"trees/{self.tree.pk}"
        self.assertEqual(sf.file.name, f"{base}/sources/{self.vojtech.code} Старый скан.jpg")
        self.assertEqual(sf.thumbnail.name, f"{base}/thumbs/{self.vojtech.code} Старый скан.jpg")
        self.assertEqual(sf.view_copy.name, "")                             # пропавшая копия забыта
        self.assertTrue(os.path.exists(sf.file.path) and os.path.exists(sf.thumbnail.path))
        self.assertFalse(any(os.path.exists(p) for p in old_paths))
        self.assertFalse(default_storage.exists("sources") or default_storage.exists("thumbs"))  # пустые папки убраны
        self.assertEqual(relocate_files(SourceFile, Citation), 0)           # повторный запуск ничего не делает

    def test_failed_relocation_puts_files_back(self):
        import os
        from unittest import mock
        from .storage import relocate_files
        sf = self.make_old_file(people=(self.lukas,))
        old_paths = (sf.file.path, sf.thumbnail.path)
        with mock.patch.object(SourceFile, "save", side_effect=RuntimeError("сбой")):
            with self.assertRaises(RuntimeError):
                relocate_files(SourceFile, Citation)
        from django.core.files.storage import default_storage
        self.assertTrue(all(os.path.exists(p) for p in old_paths))
        self.assertFalse(default_storage.exists("trees"))                   # новых папок не осталось


@unittest.skipUnless(GED.exists(), "нет tests/rootsmagic_tree.ged")
class ImportTest(SmallTreeMixin, TestCase):
    def test_import_real_file(self):
        call_command("import_gedcom", str(GED), user="owner", root="@I1@", verbosity=0)
        self.assertEqual(Person.objects.filter(tree=self.tree).count(), 108)
        self.assertEqual(Family.objects.filter(tree=self.tree).count(), 47)
        self.tree.refresh_from_db()
        root = self.tree.root_person
        self.assertEqual(root.code, "P0001")                          # имён из настоящего файла не проверяем
        self.assertTrue(root.given_name)
        data = self.client.get("/api/tree/").json()
        self.assertEqual(len(data["boxes"]), 108)
        self.assertEqual(len(data["rows"]), 9)


class SeparateTreesTest(SmallTreeMixin, TestCase):
    """У каждого пользователя своё древо: чужих людей не видно даже по прямой ссылке."""

    def setUp(self):
        super().setUp()
        self.make_tree()
        self.other = User.objects.create_user("guest", password="Древо-пароль-2")
        self.other_tree = FamilyTree.objects.create(owner=self.other)
        self.stranger = Person.objects.create(tree=self.other_tree, given_name="Чужой")

    def test_login_required_everywhere(self):
        anon = Client()
        for url in ["/", f"/people/{self.radek.code}/", "/tree.svg"]:
            r = anon.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertTrue(r["Location"].startswith("/login/"), url)
        # Запросы из JavaScript — понятная ошибка JSON, а не страница входа.
        for url in ["/api/tree/", f"/api/people/{self.radek.pk}/"]:
            r = anon.get(url)
            self.assertEqual(r.status_code, 401, url)
            self.assertTrue(r.json()["login"], url)
            self.assertIn("войдите снова", r.json()["error"])
        r = anon.post(f"/people/{self.radek.code}/materials/", headers={"X-Requested-With": "fetch"})
        self.assertEqual((r.status_code, r.json()["status"]), (401, "error"))
        self.assertContains(anon.get("/login/"), "Вход")

    def test_numbering_is_per_tree_and_not_reused(self):
        self.assertEqual(self.radek.code[:1], "P")
        self.assertEqual(self.stranger.code, "P0001")                 # своя нумерация у второго древа
        codes = sorted(Person.objects.filter(tree=self.tree).values_list("code", flat=True))
        self.assertEqual(codes, [f"P{i:04d}" for i in range(1, 8)])
        self.vojtech.delete()                                          # P0006
        self.assertEqual(self.person().code, "P0008")                 # номер удалённого не занимается

    def test_other_users_people_are_invisible(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(f"/people/{self.radek.code}/").status_code, 404)
        self.assertEqual(self.client.get(f"/api/people/{self.radek.pk}/").status_code, 404)
        r = self.client.post(f"/api/people/{self.radek.pk}/add/", {"relation": "child"},
                             content_type="application/json")
        self.assertEqual(r.status_code, 404)
        data = self.client.get("/api/tree/").json()
        self.assertEqual([b["id"] for b in data["boxes"]], [str(self.stranger.pk)])
        self.assertContains(self.client.get(f"/people/{self.stranger.code}/"), "Чужой")

    def test_same_place_name_in_two_trees(self):
        from .editing import find_or_create_place
        a = find_or_create_place(self.tree, "Brno")
        b = find_or_create_place(self.other_tree, "brno")
        self.assertNotEqual(a.pk, b.pk)
        self.assertEqual(find_or_create_place(self.tree, "BRNO"), a)

    def test_logout(self):
        r = self.client.post("/logout/")
        self.assertRedirects(r, "/login/")
        self.assertEqual(self.client.get("/").status_code, 302)


class InvitationTest(TestCase):
    """Регистрация — только по одноразовой ссылке-приглашению."""

    def setUp(self):
        self.invitation = Invitation.objects.create(note="Для мамы")
        self.url = f"/invite/{self.invitation.code}/"

    def register(self, client=None, username="mama", language="ru"):
        return (client or self.client).post(self.url, {"username": username, "password1": "Velka-rodina-1890",
                                                       "password2": "Velka-rodina-1890", "language": language})

    def test_registration_creates_user_with_own_empty_tree(self):
        page = self.client.get(self.url)
        self.assertContains(page, "Регистрация")
        self.assertContains(page, "Логин")
        r = self.register()
        self.assertRedirects(r, "/")
        user = User.objects.get(username="mama")
        self.assertEqual(user.family_tree.people.count(), 0)
        self.invitation.refresh_from_db()
        self.assertEqual(self.invitation.used_by, user)
        self.assertEqual(self.client.get("/").status_code, 200)       # уже вошла

    def test_link_works_only_once(self):
        self.register()
        r = self.register(Client(), username="kdo-jiny")
        self.assertContains(r, "уже зарегистрировались", status_code=404)
        self.assertFalse(User.objects.filter(username="kdo-jiny").exists())

    def test_expired_and_unknown_links(self):
        Invitation.objects.filter(pk=self.invitation.pk).update(expires=timezone.now() - timedelta(days=1))
        self.assertContains(self.client.get(self.url), "Срок действия", status_code=404)
        self.assertContains(self.client.get("/invite/nesmysl/"), "Такой ссылки нет", status_code=404)

    def test_weak_password_is_refused(self):
        r = self.client.post(self.url, {"username": "mama", "password1": "12345678", "password2": "12345678"})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(User.objects.filter(username="mama").exists())

    def test_signed_in_user_cannot_use_invitation(self):
        self.client.force_login(User.objects.create_user("owner", password="x"))
        self.assertContains(self.client.get(self.url), "Вы уже вошли", status_code=400)

    def test_admin_shows_copyable_link(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.cz", "pw"))
        r = self.client.get(f"/admin/genealogy/invitation/{self.invitation.pk}/change/")
        self.assertContains(r, f"http://testserver/invite/{self.invitation.code}/")


class MigrationTest(TransactionTestCase):
    """Перенос прежних данных в древо первого администратора (0005_family_trees)."""

    before = [("genealogy", "0004_drop_hollow_families")]
    after = [("genealogy", "0005_family_trees")]

    def test_existing_data_becomes_tree_of_first_superuser(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        old = executor.loader.project_state(self.before).apps
        admin = User.objects.create(username="admin", is_superuser=True)
        Person = old.get_model("genealogy", "Person")
        lukas = Person.objects.create(code="P0001", given_name="Lukáš")
        Person.objects.create(code="P0007")
        old.get_model("genealogy", "Place").objects.create(name="Brno")
        old.get_model("genealogy", "TreeSettings").objects.create(pk=1, root_person=lukas)

        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(self.after)
        new = executor.loader.project_state(self.after).apps
        tree = new.get_model("genealogy", "FamilyTree").objects.get()
        self.assertEqual((tree.owner_id, tree.root_person_id, tree.next_number), (admin.pk, lukas.pk, 8))
        self.assertEqual(new.get_model("genealogy", "Person").objects.filter(tree=tree).count(), 2)
        self.assertEqual(new.get_model("genealogy", "Place").objects.get().tree_id, tree.pk)
        executor = MigrationExecutor(connection)                     # вернуть схему для других тестов
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())


SMALL_GED = """0 HEAD
1 CHAR UTF-8
0 @I1@ INDI
1 NAME Viktor /Novák/
1 SEX M
1 BIRT
2 DATE 1900
2 PLAC Brno
0 @I2@ INDI
1 NAME Hedvika /Nováková/
1 SEX F
0 @I3@ INDI
1 NAME Jan /Novák/
1 SEX M
1 FAMC @F1@
0 @F1@ FAM
1 HUSB @I1@
1 WIFE @I2@
1 CHIL @I3@
0 TRLR
"""


class StartTest(SmallTreeMixin, TestCase):
    """Первый вход: пустое древо — «Загрузить GEDCOM» или «Начать с нуля»."""

    def ged(self, text=SMALL_GED, name="drevo.ged", encoding="utf-8"):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return SimpleUploadedFile(name, text.encode(encoding))

    def test_window_only_for_empty_tree(self):
        self.assertContains(self.client.get("/"), 'id="start"')
        self.make_tree()
        self.assertNotContains(self.client.get("/"), 'id="start"')

    def test_start_with_own_card(self):
        r = self.client.post("/start/self/", {"given_name": "Lukáš", "birth_surname": "Kovář", "sex": "M",
                                              "birth_date": "6.1.2007", "birth_place": "Praha"})
        self.assertEqual(r.json(), {"redirect": "/#P0001"})
        self.tree.refresh_from_db()
        me = self.tree.root_person
        self.assertEqual((me.code, me.given_name, me.is_living), ("P0001", "Lukáš", True))
        self.assertEqual(me.events.get(kind="BIRT").date, "6 JAN 2007")
        self.assertEqual(self.client.post("/start/self/", {}).status_code, 409)     # второй раз — нельзя

    def test_card_without_any_data(self):
        self.assertEqual(self.client.post("/start/self/", {}).status_code, 200)
        self.assertEqual(self.tree.people.get().code, "P0001")

    def test_new_start_after_tree_was_emptied(self):
        self.person(given_name="Старый")
        self.person()
        Place.objects.create(tree=self.tree, name="Старое место")
        Person.objects.filter(tree=self.tree).delete()
        self.assertEqual(self.client.post("/start/self/", {"given_name": "Я"}).status_code, 200)
        self.assertEqual(self.tree.people.get().code, "P0001")                    # номера — заново
        self.assertFalse(Place.objects.filter(tree=self.tree, name="Старое место").exists())

    def test_gedcom_preview_saves_nothing(self):
        r = self.client.post("/start/gedcom/", {"action": "preview", "file": self.ged()})
        data = r.json()
        self.assertEqual([p["gid"] for p in data["people"]], ["@I1@", "@I2@", "@I3@"])
        self.assertEqual(data["people"][1]["name"], "Hedvika Nováková")
        self.assertEqual(data["families"], 1)
        self.assertFalse(self.tree.people.exists())

    def test_gedcom_import_chosen_person_becomes_p0001(self):
        r = self.client.post("/start/gedcom/", {"action": "import", "root": "@I3@", "file": self.ged()})
        self.assertEqual(r.json(), {"redirect": "/#P0001"})
        self.tree.refresh_from_db()
        me = self.tree.root_person
        self.assertEqual((me.code, me.given_name), ("P0001", "Jan"))
        self.assertEqual(self.tree.people.count(), 3)
        self.assertEqual({p.given_name for p in me.parent_family.partners}, {"Viktor", "Hedvika"})
        self.assertEqual(self.client.get("/api/tree/").json()["root"], str(me.pk))
        r = self.client.post("/start/gedcom/", {"action": "import", "file": self.ged()})
        self.assertEqual(r.status_code, 409)                                        # уже не пустое

    def test_bad_files(self):
        def error(data):
            r = self.client.post("/start/gedcom/", data)
            self.assertEqual(r.status_code, 400)
            return r.json()["error"]
        self.assertIn("Выберите файл", error({"action": "preview"}))
        self.assertIn("не похоже на GEDCOM", error({"action": "preview", "file": self.ged("просто текст")}))
        self.assertIn("не найден", error({"action": "import", "root": "@I9@", "file": self.ged()}))
        self.assertFalse(self.tree.people.exists())

    def test_not_utf8_file_is_read_with_warning(self):
        data = self.client.post("/start/gedcom/", {"action": "preview",
                                                   "file": self.ged(encoding="cp1250")}).json()
        self.assertEqual(len(data["people"]), 3)
        self.assertIn("UTF-8", data["notes"][0])


class AccountTest(SmallTreeMixin, TestCase):
    """Страница «Аккаунт»: логин, пароль, удаление древа и учётной записи."""
    PASSWORD = "Древо-пароль-1"

    def setUp(self):
        import shutil
        import tempfile
        from django.test import override_settings
        super().setUp()
        self.make_tree()
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)
        self.media = Path(media)

    def post(self, action, **data):
        return self.client.post("/account/", {"action": action, **data})

    def add_material(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        source = Source.objects.create(tree=self.tree, category="memory", title="Свадьба")
        sf = SourceFile.objects.create(source=source, file=SimpleUploadedFile("foto.jpg", b"jpeg"))
        path = self.media / sf.file.name
        self.assertTrue(path.exists())
        return path

    def test_page_and_header_links(self):
        r = self.client.get("/account/")
        ids = __import__("re").findall(r'id="([^"]+)"', r.content.decode())
        self.assertEqual(len(ids), len(set(ids)), ids)                        # id не повторяются
        self.assertContains(r, "Вы вошли как <strong>owner</strong>")
        self.assertContains(r, "В древе 7 человек.")
        self.assertContains(r, 'action="/logout/"')
        for page in ("/", f"/people/{self.lukas.code}/"):
            html = self.client.get(page)
            self.assertContains(html, 'class="avatar" href="/account/"')            # значок профиля
            self.assertNotContains(html, 'action="/logout/"')                      # «Выйти» — только в аккаунте

    def test_change_username_needs_password(self):
        page = self.client.get("/account/")                     # поле нового логина — пустое
        self.assertContains(page, '<input type="text" name="username" maxlength="150" autocomplete="off"')
        r = self.post("username", username="novy", password="не тот")
        self.assertContains(r, 'value="novy"', status_code=400)  # после ошибки введённое остаётся
        self.assertEqual(r.status_code, 400)
        self.assertContains(r, "Неверный пароль", status_code=400)
        self.assertContains(r, "Вы вошли как <strong>owner</strong>", status_code=400)
        r = self.post("username", username="owner", password=self.PASSWORD)
        self.assertContains(r, "нынешний логин", status_code=400)
        User.objects.create_user("zanyato")
        self.assertEqual(self.post("username", username="zanyato", password=self.PASSWORD).status_code, 400)

        r = self.post("username", username="novy", password=self.PASSWORD)
        self.assertRedirects(r, "/account/#login", fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertEqual(self.user.username, "novy")
        self.assertContains(self.client.get("/account/"), "Логин изменён")
        self.assertEqual(self.client.get("/api/tree/").status_code, 200)       # древо осталось своим

    def test_change_password_keeps_session(self):
        r = self.post("password", old_password="не тот", new_password1="Новый-пароль-77",
                      new_password2="Новый-пароль-77")
        self.assertEqual(r.status_code, 400)
        r = self.post("password", old_password=self.PASSWORD, new_password1="Новый-пароль-77",
                      new_password2="Новый-пароль-77")
        self.assertRedirects(r, "/account/#password", fetch_redirect_response=False)
        self.assertContains(self.client.get("/account/"), "Пароль изменён")
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Новый-пароль-77"))
        self.assertEqual(self.client.get("/account/").status_code, 200)        # не выкинуло

    def test_clear_tree_needs_password_and_phrase(self):
        file = self.add_material()
        for data in ({"password": self.PASSWORD, "confirm": "удалить"},
                     {"password": "не тот", "confirm": "удалить древо"},
                     {"password": self.PASSWORD}):
            r = self.post("clear", **data)
            self.assertEqual(r.status_code, 400)
            self.assertContains(r, "<details class=\"danger\" id=\"danger\" open>", status_code=400)
        self.assertEqual(self.tree.people.count(), 7)

        with self.captureOnCommitCallbacks(execute=True):
            r = self.post("clear", password=self.PASSWORD, confirm="  Удалить   ДРЕВО ")
        self.assertRedirects(r, "/", fetch_redirect_response=False)
        self.tree.refresh_from_db()
        self.assertFalse(self.tree.people.exists())
        self.assertFalse(Source.objects.filter(tree=self.tree).exists())
        self.assertFalse(file.exists())                                       # файл удалён с диска
        self.assertEqual((self.tree.root_person, self.tree.next_number), (None, 1))
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())        # учётка осталась
        self.assertContains(self.client.get("/"), 'id="start"')               # окно первого входа

    def test_delete_account_with_tree(self):
        file = self.add_material()
        other = User.objects.create_user("drugoy")
        other_tree = FamilyTree.objects.create(owner=other)
        Person.objects.create(tree=other_tree, given_name="Чужой")
        r = self.post("delete", password=self.PASSWORD, confirm="OWNER")     # логин — точно
        self.assertContains(r, "Нужно вписать «owner»", status_code=400)

        with self.captureOnCommitCallbacks(execute=True):
            r = self.post("delete", password=self.PASSWORD, confirm="owner")
        self.assertContains(r, "Учётная запись удалена")
        self.assertFalse(User.objects.filter(username="owner").exists())
        self.assertFalse(FamilyTree.objects.filter(pk=self.tree.pk).exists())
        self.assertFalse(Person.objects.filter(tree_id=self.tree.pk).exists())
        self.assertFalse(file.exists())
        self.assertEqual(other_tree.people.count(), 1)                        # чужое не тронуто
        self.assertRedirects(self.client.get("/"), "/login/?next=/")          # вышли

    def test_last_admin_cannot_delete_self(self):
        self.user.is_superuser = True
        self.user.save()
        self.assertContains(self.client.get("/account/"), "единственный администратор")
        r = self.post("delete", password=self.PASSWORD, confirm="owner")
        self.assertEqual(r.status_code, 400)
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())
        User.objects.create_superuser("admin2", "a@a.cz", "pw")
        r = self.post("delete", password=self.PASSWORD, confirm="owner")
        self.assertContains(r, "Учётная запись удалена")


class StaticVersionTest(SmallTreeMixin, TestCase):
    """К адресам CSS и JS добавляется версия: после правки файла браузер берёт новый."""

    def test_pages_link_versioned_files(self):
        import hashlib
        root = Path(__file__).resolve().parent.parent / "static" / "genealogy"
        html = self.client.get("/").content.decode()
        for name in ("tree.css", "tree.js"):
            version = hashlib.md5((root / name).read_bytes()).hexdigest()[:10]
            self.assertIn(f"/static/genealogy/{name}?v={version}", html)
        self.client.logout()
        self.assertContains(self.client.get("/login/"), "/static/genealogy/auth.css?v=")

    def test_version_changes_with_content(self):
        import os
        import tempfile
        from .static_version import file_version
        fd, path = tempfile.mkstemp(suffix=".css")
        os.close(fd)
        self.addCleanup(os.remove, path)
        Path(path).write_text("a { color: red; }")
        first = file_version(path)
        self.assertEqual(file_version(path), first)
        Path(path).write_text("a { color: blue; }")
        os.utime(path, (1, 1))                      # время изменения точно другое
        self.assertNotEqual(file_version(path), first)


class LanguageTest(SmallTreeMixin, TestCase):
    """Язык интерфейса: русский, английский, чешский."""

    def test_before_login_language_follows_browser(self):
        self.client.logout()
        cases = {"cs-CZ,cs;q=0.9": "Přihlášení", "en-US,en;q=0.8": "Sign in", "ru-RU": "Вход",
                 "de-DE,de;q=0.9": "Sign in"}                  # незнакомый язык браузера — английский
        for header, text in cases.items():
            r = Client(headers={"Accept-Language": header}).get("/login/")
            self.assertContains(r, f"<h1>{text}</h1>", msg_prefix=header)
        r = Client().get("/login/")                           # без заголовка — русский
        self.assertContains(r, "<h1>Вход</h1>")

    def test_switcher_before_login(self):
        self.client.logout()
        client = Client(headers={"Accept-Language": "ru"})
        r = client.get("/lang/cs/?next=/login/")
        self.assertRedirects(r, "/login/", fetch_redirect_response=False)
        self.assertContains(client.get("/login/"), "<h1>Přihlášení</h1>")
        self.assertContains(client.get("/login/"), 'href="/lang/en/?next=/login/"')
        self.assertContains(client.get("/login/"), 'hreflang="en">English</a>')   # названия — на самих себе
        r = client.get("/lang/en/?next=https://example.com/")      # чужой адрес — на вход
        self.assertRedirects(r, "/login/", fetch_redirect_response=False)
        client.get("/lang/xx/?next=/login/")                       # неизвестный язык — без изменений
        self.assertContains(client.get("/login/"), "<h1>Sign in</h1>")

    def test_registration_language_choice(self):
        self.client.logout()
        invitation = Invitation.objects.create()
        url = f"/invite/{invitation.code}/"
        page = Client(headers={"Accept-Language": "cs"}).get(url)
        self.assertContains(page, '<option value="cs" selected>')       # по браузеру
        self.assertContains(page, "Registrace")
        r = self.client.post(url, {"language": "en", "username": "jana", "password1": "Velka-rodina-1890",
                                   "password2": "Velka-rodina-1890"})
        self.assertRedirects(r, "/", fetch_redirect_response=False)
        self.assertEqual(User.objects.get(username="jana").profile.language, "en")
        self.assertContains(self.client.get("/account/"), "<h1>Account</h1>")
        self.assertEqual(self.client.cookies["django_language"].value, "en")

    def test_change_language_in_account(self):
        self.make_tree()
        self.assertContains(self.client.get("/account/"), "<h1>Аккаунт</h1>")   # по умолчанию — русский
        r = self.client.post("/account/", {"action": "language", "language": "cs"})
        self.assertRedirects(r, "/account/#language", fetch_redirect_response=False)
        page = self.client.get("/account/")
        self.assertContains(page, "<h1>Účet</h1>")
        self.assertContains(page, "Jazyk rozhraní byl změněn.")
        self.assertContains(page, 'lang="cs"')
        self.assertContains(page, "V rodokmenu je 7 osob.")                    # мн. число по-чешски
        self.assertEqual(self.client.cookies["django_language"].value, "cs")
        # фраза подтверждения — на языке интерфейса
        r = self.client.post("/account/", {"action": "clear", "password": "Древо-пароль-1",
                                           "confirm": "smazat rodokmen"})
        self.assertRedirects(r, "/", fetch_redirect_response=False)

    def test_russian_plural(self):
        from django.utils import translation
        from django.utils.translation import ngettext
        with translation.override("ru"):
            forms = [ngettext("В древе %(n)s человек.", "В древе %(n)s человек.", n) % {"n": n} for n in (1, 3, 5)]
        self.assertEqual(forms, ["В древе 1 человек.", "В древе 3 человека.", "В древе 5 человек."])

    def test_every_string_is_translated(self):
        """Строки для перевода из кода — все с переводом в en и cs (и мн. число в ru).

        Упал — запустите «python manage.py translations» и впишите переводы в locale/*/LC_MESSAGES/*.po.
        """
        from .i18n import LANGS, extract, needs_translation, po_path, read_po
        problems = []
        for domain, messages in extract().items():
            for lang in LANGS:
                _header, done = read_po(po_path(lang, domain))
                for key, msg in messages.items():
                    if not needs_translation(lang, msg):
                        continue
                    have = done.get(key)
                    if have is None or not have.msgstr or not all(have.msgstr):
                        problems.append(f"{lang}/{domain}: {msg.msgid!r} ({msg.refs[0]})")
        self.assertEqual(problems, [], "\n" + "\n".join(problems[:30]))

    def test_mo_compiler_matches_gettext(self):
        import gettext
        import tempfile
        from .i18n import compile_mo
        po = Path(tempfile.mkdtemp()) / "cs" / "LC_MESSAGES" / "django.po"
        po.parent.mkdir(parents=True)
        self.addCleanup(__import__("shutil").rmtree, po.parent.parent.parent, ignore_errors=True)
        po.write_text('''msgid ""
msgstr ""
"Content-Type: text/plain; charset=UTF-8\\n"
"Plural-Forms: nplurals=3; plural=(n==1) ? 0 : (n>=2 && n<=4) ? 1 : 2;\\n"

msgid "Дом"
msgstr "Dům"

msgid "Строка с \\"кавычками\\""
msgstr "Řádek s \\"uvozovkami\\""

msgid "%(n)s дом"
msgid_plural "%(n)s домов"
msgstr[0] "%(n)s dům"
msgstr[1] "%(n)s domy"
msgstr[2] "%(n)s domů"

msgid "Без перевода"
msgstr ""
''', encoding="utf-8")
        import io
        catalog = gettext.GNUTranslations(io.BytesIO(compile_mo(po)))
        self.assertEqual(catalog.gettext("Дом"), "Dům")
        self.assertEqual(catalog.gettext('Строка с "кавычками"'), 'Řádek s "uvozovkami"')
        self.assertEqual([catalog.ngettext("%(n)s дом", "%(n)s домов", n) for n in (1, 3, 7)],
                         ["%(n)s dům", "%(n)s domy", "%(n)s domů"])
        self.assertEqual(catalog.gettext("Без перевода"), "Без перевода")

    def test_main_page_and_js_catalog_follow_user_language(self):
        self.make_tree()
        UserProfile = __import__("genealogy.models", fromlist=["UserProfile"]).UserProfile
        UserProfile.objects.update_or_create(user=self.user, defaults={"language": "cs"})
        page = self.client.get("/")
        self.assertContains(page, '<html lang="cs">')
        self.assertContains(page, "Celý rodokmen")                         # «Всё древо»
        self.assertContains(page, '<script src="/jsi18n/?l=cs">')
        catalog = self.client.get("/jsi18n/?l=cs").content.decode()
        self.assertIn("Sourozenci", catalog)                               # «Братья и сёстры» из tree.js
        self.assertIn("generac", catalog)                                  # мн. число
        self.assertIn("no-cache", self.client.get("/jsi18n/")["Cache-Control"])
        panel = self.client.get(f"/api/people/{self.lukas.pk}/").json()
        self.assertEqual(panel["sex_label"], "Muž")
        self.assertEqual(panel["key"][0]["label"], "Narození")
        self.assertEqual(panel["key"][0]["date"], "6. ledna 2007")                # месяц словом — по-чешски
        self.assertIn("kolem 1850", catalog)                                      # подсказка формата дат в «+»
        self.client.post("/account/", {"action": "language", "language": "en"})
        self.assertContains(self.client.get("/"), "Whole tree")

    def test_person_page_in_czech(self):
        self.make_tree()
        from .models import UserProfile
        UserProfile.objects.update_or_create(user=self.user, defaults={"language": "cs"})
        page = self.client.get(f"/people/{self.radek.code}/")
        self.assertContains(page, '<html lang="cs">')
        self.assertContains(page, "O osobě")                                   # вкладка «О человеке»
        self.assertContains(page, "Rodné příjmení")                            # подпись поля из модели
        self.assertContains(page, "Narození syna")                             # хронология
        self.assertContains(page, "6. ledna 2007")                             # дата рождения сына
        # сообщение ядра (почему нельзя удалить) — тоже по-чешски
        self.assertContains(page, "osoba má rodiče i děti")
        r = self.client.post(f"/people/{self.lukas.code}/", {"action": "delete", "confirm_code": "P9999"},
                             headers={"X-Requested-With": "fetch"})
        self.assertIn("Číslo nesouhlasí", r.json()["message"])


class MediaAccessTest(SmallTreeMixin, TestCase):
    """Сканы и фото отдаются только владельцу древа."""

    def setUp(self):
        import shutil
        import tempfile
        from django.test import override_settings
        super().setUp()
        self.make_tree()
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)

    upload = MaterialsTest.upload

    def test_owner_sees_own_files(self):
        self.upload(self.lukas, title="Křest")
        sf = SourceFile.objects.get()
        for url in (sf.file.url, sf.thumbnail.url):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertEqual(r["Cache-Control"], "private, no-cache")
            r.close()

    def test_other_user_and_guest_cannot_open_files(self):
        self.upload(self.lukas, title="Křest")
        url = SourceFile.objects.get().file.url
        other = User.objects.create_user("cizi", password="x")
        FamilyTree.of(other)
        self.client.force_login(other)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.logout()
        r = self.client.get(url)
        self.assertEqual(r.status_code, 302)
        self.assertIn("/login/", r["Location"])

    def test_paths_outside_own_tree_folder_are_refused(self):
        from django.core.files.base import ContentFile
        from django.core.files.storage import default_storage
        other = User.objects.create_user("cizi", password="x")
        foreign = default_storage.save(f"trees/{FamilyTree.of(other).pk}/sources/cizi.jpg", ContentFile(b"x"))
        default_storage.save("sources/2025/stary.jpg", ContentFile(b"x"))
        own, other_id, bs = f"trees/{self.tree.pk}", foreign.split("/", 2)[1], "\\"
        for path in (foreign, f"{own}/../{other_id}/sources/cizi.jpg",
                     f"{own}/..{bs}{other_id}{bs}sources{bs}cizi.jpg",            # обход через «\» (Windows)
                     "sources/2025/stary.jpg", f"{own}//sources/x.jpg", f"{own}/nic.jpg"):
            self.assertEqual(self.client.get("/media/" + path).status_code, 404, path)


class LoginLimitTest(TestCase):
    """Не больше 5 неудачных попыток входа подряд; потом — только через администратора."""

    def setUp(self):
        self.user = User.objects.create_user("jana", password="Správné-heslo-1")
        FamilyTree.of(self.user)

    def login(self, password, username="jana", url="/login/"):
        return self.client.post(url, {"username": username, "password": password})

    def test_fifth_failure_blocks_even_the_right_password(self):
        for left in (4, 3, 2, 1):
            r = self.login("spatne")
            self.assertContains(r, "Неверный логин или пароль.")
            self.assertContains(r, f"{left} попыт")
        r = self.login("spatne")
        self.assertContains(r, "заблокирован")
        self.assertNotContains(r, "Осталось")
        r = self.login("Správné-heslo-1")                       # верный пароль — всё равно нельзя
        self.assertContains(r, "заблокирован")
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertFalse(self.client.login(username="jana", password="Správné-heslo-1"))

    def test_admin_reset_lets_the_user_try_again(self):
        from django.contrib.admin.sites import site
        from .admin import LoginAttemptAdmin
        for _attempt in range(5):
            self.login("spatne")
        admin_user = User.objects.create_superuser("spravce", password="Admin-heslo-1")
        self.client.force_login(admin_user)
        row = LoginAttempt.objects.get(username="jana")
        r = self.client.post("/admin/genealogy/loginattempt/",
                             {"action": "reset_failures", "_selected_action": [row.pk]}, follow=True)
        self.assertContains(r, "Обнулено: 1 логин.")
        self.assertIsInstance(site._registry[LoginAttempt], LoginAttemptAdmin)
        self.client.logout()
        for _attempt in range(4):                                # снова 5 попыток
            self.assertContains(self.login("spatne"), "Неверный логин")
        r = self.login("Správné-heslo-1")
        self.assertRedirects(r, "/", fetch_redirect_response=False)
        self.assertEqual(LoginAttempt.objects.get(username="jana").failures, 0)   # успех обнуляет

    def test_admin_panel_login_is_limited_too(self):
        User.objects.create_superuser("spravce", password="Admin-heslo-1")
        for _attempt in range(5):
            self.login("spatne", username="spravce", url="/admin/login/")
        r = self.login("Admin-heslo-1", username="spravce", url="/admin/login/")
        self.assertContains(r, "заблокирован")
        call_command("unlock_login", "spravce", stdout=open(os.devnull, "w"))
        r = self.login("Admin-heslo-1", username="spravce", url="/admin/login/")
        self.assertEqual(r.status_code, 302)

    def test_unknown_username_is_counted_the_same_way(self):
        for _attempt in range(5):
            r = self.login("x", username="nikdo")
        self.assertContains(r, "заблокирован")                   # не выдаёт, что такого логина нет

    def test_message_is_translated(self):
        self.client.cookies["django_language"] = "cs"
        for _attempt in range(3):
            r = self.login("spatne")
        self.assertContains(r, "Zbývají 2 pokusy.")


class EnvFileTest(TestCase):
    """Секреты — в .env (не в git); если ключа нет, он создаётся сам."""

    def test_missing_key_is_generated_and_kept(self):
        import tempfile
        from unittest import mock
        from maptree.env import load_env
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, clear=False) as env:
            env.pop("SECRET_KEY", None)
            path = Path(folder) / ".env"
            path.write_text("DEBUG=false\n", encoding="utf-8")
            first = load_env(path)
            self.assertGreaterEqual(len(first["SECRET_KEY"]), 40)
            self.assertEqual(load_env(path)["SECRET_KEY"], first["SECRET_KEY"])     # второй раз — тот же
            self.assertEqual(first["DEBUG"], "false")
            env["SECRET_KEY"] = "z-okruzeni"
            self.assertEqual(load_env(path)["SECRET_KEY"], "z-okruzeni")           # окружение важнее файла

    def test_docker_settings_come_from_environment(self):
        import tempfile
        from unittest import mock
        from maptree.env import load_env
        docker = {"SECRET_KEY": "klic", "DATA_DIR": "/data", "HTTPS": "true"}
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, docker):
            path = Path(folder) / ".env"
            values = load_env(path)
            self.assertEqual({k: values[k] for k in docker}, docker)
            self.assertFalse(path.exists())              # ключ задан — файл в контейнере не нужен

    def test_env_file_is_ignored_by_git_and_example_has_no_real_key(self):
        root = Path(__file__).resolve().parent.parent
        self.assertIn(".env", (root / ".gitignore").read_text(encoding="utf-8").split())
        self.assertIn("SECRET_KEY=впишите", (root / ".env.example").read_text(encoding="utf-8"))


class ErrorFixesTest(SmallTreeMixin, TestCase):
    """Исправления по итогам проверки сайта (2026-11-28)."""

    def setUp(self):
        import shutil
        import tempfile
        from django.test import override_settings
        super().setUp()
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)

    def ged(self, text, encoding="utf-8"):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return SimpleUploadedFile("drevo.ged", text.encode(encoding))

    def test_cycle_in_database_does_not_break_the_tree(self):
        self.make_tree()
        own = family(self.lukas)                                    # Lukáš — «родитель» своего деда
        self.ded.parent_family = own
        self.ded.save()
        data = self.client.get("/api/tree/").json()
        self.assertEqual(len(data["boxes"]), Person.objects.filter(tree=self.tree).count())
        self.assertEqual(len(data["problems"]), 1)
        self.assertIn("Цикл в предках", data["problems"][0])
        self.assertEqual(self.client.get("/tree.svg").status_code, 200)

    def test_gedcom_with_cycle_is_refused(self):
        cyclic = SMALL_GED.replace("0 @I1@ INDI\n", "0 @I1@ INDI\n1 FAMC @F1@\n")   # отец — сын себя самого
        r = self.client.post("/start/gedcom/", {"action": "import", "file": self.ged(cyclic), "root": "@I3@"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("цикл в предках", r.json()["error"])
        self.assertFalse(Person.objects.filter(tree=self.tree).exists())

    def test_utf16_gedcom_is_read(self):
        data = self.client.post("/start/gedcom/", {"action": "preview",
                                                   "file": self.ged(SMALL_GED, "utf-16")}).json()
        self.assertEqual(len(data["people"]), 3)
        self.assertIn("UTF-16", data["notes"][0])

    def test_panel_links_material_to_person_page_and_uses_preview(self):
        self.make_tree()
        self.client.post(f"/people/{self.lukas.code}/materials/",
                         {"category": "source", "file": self._image(), "title": "Křest", "date": "около 1850"},
                         headers={"X-Requested-With": "fetch"})
        PersonName = self.lukas.names.model
        PersonName.objects.create(person=self.lukas, kind="married", surname="Nová", date="10.08.1962")
        data = self.client.get(f"/api/people/{self.lukas.pk}/").json()
        source = data["sources"][0]
        self.assertEqual(source["url"], f"/people/{self.lukas.code}/#sources")
        self.assertNotIn("admin", json.dumps(data))
        self.assertIn("/thumbs/", source["files"][0]["thumb"])
        self.assertEqual(source["date"], "около 1850")
        self.assertEqual(data["names"][0]["date"], "10 августа 1962")

    def _image(self):
        from io import BytesIO
        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image
        out = BytesIO()
        Image.new("RGB", (900, 600), (100, 90, 80)).save(out, "JPEG")
        return SimpleUploadedFile("sken.jpg", out.getvalue())

    def test_bad_family_id_is_a_clear_error(self):
        self.make_tree()
        for family_id in ("abc", [1], {"x": 1}):
            r = self.client.post(f"/api/people/{self.radek.pk}/add/",
                                 json.dumps({"relation": "child", "family": family_id}),
                                 content_type="application/json")
            self.assertEqual(r.status_code, 400, family_id)

    def test_places_match_regardless_of_case_in_any_alphabet(self):
        from .editing import find_or_create_place
        a = find_or_create_place(self.tree, "Брно")
        self.assertEqual(find_or_create_place(self.tree, "брно"), a)
        self.assertEqual(find_or_create_place(self.tree, "  БРНО "), a)
        b = find_or_create_place(self.tree, "Čechy")
        self.assertEqual(find_or_create_place(self.tree, "čECHY"), b)

    def test_header_keeps_saved_name_when_form_has_errors(self):
        self.make_tree()
        r = self.client.post(f"/people/{self.lukas.code}/",
                             {"given_name": "Novejméno", "sex": "Z"}, headers={"X-Requested-With": "fetch"})
        self.assertEqual(r.status_code, 400)
        self.assertNotIn("Novejméno", r.json()["header"])
        self.assertIn("Lukáš", r.json()["header"])

    def test_admin_cannot_link_people_of_different_trees(self):
        from django.core.exceptions import ValidationError
        self.make_tree()
        other = FamilyTree.of(User.objects.create_user("cizi", password="x"))
        stranger = Person.objects.create(tree=other, given_name="Cizí")
        with self.assertRaises(ValidationError):
            Family(tree=self.tree, partner1=self.lukas, partner2=stranger).full_clean()
        stranger.parent_family = self.radek.parent_family
        with self.assertRaises(ValidationError):
            stranger.full_clean()
        # Если чужая связь уже есть в базе — древо всё равно строится.
        Family.objects.create(tree=self.tree, partner1=self.lukas, partner2=stranger)
        self.assertEqual(self.client.get("/api/tree/").status_code, 200)

    def test_citation_without_event_is_unique(self):
        from django.db import IntegrityError, transaction
        self.make_tree()
        source = Source.objects.create(tree=self.tree, title="Matrika")
        Citation.objects.create(source=source, person=self.lukas)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Citation.objects.create(source=source, person=self.lukas)

    def test_failed_upload_leaves_no_files_on_disk(self):
        import os
        from unittest import mock
        from django.conf import settings
        self.make_tree()
        with mock.patch("genealogy.editing.Citation.objects.get_or_create", side_effect=RuntimeError("сбой")):
            with self.assertRaises(RuntimeError):
                self.client.post(f"/people/{self.lukas.code}/materials/",
                                 {"category": "source", "file": self._image(), "title": "Křest"},
                                 headers={"X-Requested-With": "fetch"})
        files = [f for _root, _dirs, names in os.walk(settings.MEDIA_ROOT) for f in names]
        self.assertEqual(files, [])
        self.assertFalse(SourceFile.objects.exists())

    def test_start_twice_creates_one_card(self):
        for _attempt in range(2):
            self.client.post("/start/self/", {"given_name": "Já"})
        self.assertEqual(Person.objects.filter(tree=self.tree).count(), 1)


class LayoutCacheTest(SmallTreeMixin, TestCase):
    """Раскладка считается заново, только если изменилось то, от чего она зависит."""

    def setUp(self):
        from django.core.cache import cache
        super().setUp()
        cache.clear()
        self.make_tree()

    def computed(self, *urls):
        from unittest import mock
        from . import bridge
        with mock.patch.object(bridge, "compute_layout", wraps=bridge.compute_layout) as spy:
            for url in urls:
                self.assertEqual(self.client.get(url).status_code, 200, url)
        return spy.call_count

    def test_second_request_uses_cached_layout(self):
        self.assertEqual(self.computed("/api/tree/", "/api/tree/", "/tree.svg"), 1)

    def test_notes_and_places_keep_the_cache_names_and_people_do_not(self):
        self.computed("/api/tree/")
        self.radek.notes = "Жизнеописание"
        self.radek.save()
        Event.objects.create(person=self.radek, kind="RESI", date="1990", place=Place.objects.create(tree=self.tree, name="Brno"))
        self.assertEqual(self.computed("/api/tree/"), 0)                  # раскладка та же
        self.radek.given_name = "Radomír"
        self.radek.save()
        self.assertEqual(self.computed("/api/tree/"), 1)                  # имя — в предупреждениях
        self.person(given_name="Nový")
        self.assertEqual(self.computed("/api/tree/"), 1)                  # новый человек

    def test_language_is_part_of_the_key(self):
        self.computed("/api/tree/")
        self.client.cookies["django_language"] = "cs"
        from .models import UserProfile
        UserProfile.objects.update_or_create(user=self.user, defaults={"language": "cs"})
        self.assertEqual(self.computed("/api/tree/"), 1)

    def test_tree_page_has_loading_silhouette_search_icon_and_user_key(self):
        html = self.client.get("/").content.decode()
        self.assertIn(f'data-user="{self.user.pk}"', html)
        self.assertIn('id="loading"', html)
        self.assertIn('id="search-toggle"', html)


class TemplateCommentTest(SmallTreeMixin, TestCase):
    """{# … #} в шаблонах Django — только в одну строку; многострочный виден на странице."""

    def test_no_template_comment_leaks_into_pages(self):
        self.make_tree()
        pages = [self.client.get("/"), self.client.get(f"/people/{self.lukas.code}/"),
                 self.client.get("/account/"), Client().get("/login/")]
        for page in pages:
            self.assertNotIn("{#", page.content.decode(), page.request["PATH_INFO"])


class DownloadTreeTest(SmallTreeMixin, TestCase):
    """«Скачать древо»: PDF, PNG, SVG и размеры листов (genealogy/export.py)."""

    def get(self, **params):
        return self.client.get("/tree/download/", params)

    def test_pdf_is_default_with_fonts_inside(self):
        self.make_tree()
        r = self.get()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))
        self.assertRegex(r["Content-Disposition"], r'attachment; filename="drevo-\d{4}-\d{2}-\d{2}\.pdf"')
        self.assertIn(b"+PTSans-Regular", r.content)              # шрифт встроен — кириллица и чешские буквы

    def test_paper_sizes(self):
        from tree_engine.scene import Scene
        from .export import page_box, png_scale
        self.make_tree()
        for paper in ("a4", "a3", "a2", "a1", "a0"):
            r = self.get(paper=paper)
            self.assertEqual(r.status_code, 200, paper)
            self.assertIn(f"-{paper}.pdf", r["Content-Disposition"])
        wide = Scene(width=3000, height=1000, background="#fff", origin=(0, 0))
        w, h, k, ox, oy = page_box(wide, "a4")
        self.assertEqual((w, h), (297, 210))                 # широкое древо — альбомный лист
        self.assertAlmostEqual(ox, 12)                       # поле 12 мм по ширине, по высоте — больше
        self.assertGreater(oy, 12)
        self.assertEqual(page_box(Scene(500, 900, "#fff", (0, 0)), "a3")[:2], (297, 420))
        self.assertEqual(png_scale(wide, "a4")[:2], (3508, 2480))     # A4 при 300 dpi
        huge = png_scale(Scene(40000, 9000, "#fff", (0, 0)), "fit")     # огромное древо — масштаб меньше
        self.assertLessEqual(huge[0] * huge[1], 60_000_000)

    def test_png_and_svg(self):
        from io import BytesIO
        from PIL import Image
        self.make_tree()
        r = self.get(format="png", paper="a4")
        self.assertEqual(r["Content-Type"], "image/png")
        img = Image.open(BytesIO(r.content))
        self.assertEqual(img.size, (3508, 2480))
        self.assertEqual(round(img.info["dpi"][0]), 300)
        self.assertEqual(img.getpixel((5, 5)), (255, 255, 255))      # белый фон для печати
        r = self.get(format="svg", paper="a3")                       # размер листа для SVG не важен
        self.assertEqual(r["Content-Type"], "image/svg+xml; charset=utf-8")
        self.assertIn("Родословное древо", r.content.decode())
        self.assertIn('filename="drevo-', r["Content-Disposition"])

    def test_title_and_rulers_on_both_sides(self):
        self.make_tree()
        svg = self.client.get("/tree.svg").content.decode()          # прежний адрес — то же оформление
        self.assertIn("Родословное древо", svg)
        self.assertIn("7 человек · 3 поколения", svg)
        self.assertEqual(svg.count(">3</text>"), 2)                  # номер поколения слева и справа

    def test_bad_params_empty_tree_and_login(self):
        self.assertEqual(self.get().status_code, 404)                # древо пустое
        self.make_tree()
        self.assertEqual(self.get(format="doc").status_code, 400)
        self.assertEqual(self.get(paper="letter").status_code, 400)
        self.assertEqual(Client().get("/tree/download/").status_code, 302)

    def test_dialog_on_tree_and_form_in_account(self):
        self.make_tree()
        page = self.client.get("/").content.decode()
        self.assertIn('id="download"', page)
        self.assertIn('action="/tree/download/"', page)
        account = self.client.get("/account/").content.decode()
        self.assertIn('action="/tree/download/"', account)
        self.assertIn('value="a0"', account)

    def test_other_languages(self):
        self.make_tree()
        UserProfile.objects.update_or_create(user=self.user, defaults={"language": "cs"})
        svg = self.client.get("/tree/download/", {"format": "svg"}).content.decode()
        self.assertIn("Rodokmen", svg)
        self.assertIn("7 osob · 3 generace", svg)
