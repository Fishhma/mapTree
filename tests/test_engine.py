"""Тесты ядра. Запуск из корня проекта:  python -m unittest -v"""
import unittest
from pathlib import Path

from tree_engine.gedcom import load, parse
from tree_engine.generations import assign_generations
from tree_engine.layout import (CARD_W, SNAP_DX, Line, _Engine, _inversions, _isotonic_l1, compute_layout,
                                count_crossings)
from tree_engine.model import Family, FuzzyDate, Person, Tree, deletion_blockers, lifespan
from tree_engine.render_svg import line_jumps, rounded_path

GED = Path(__file__).parent / "rootsmagic_tree.ged"   # личные данные — не в git!
needs_ged = unittest.skipUnless(GED.exists(), "нет tests/rootsmagic_tree.ged")


def build(people: dict, families: list) -> Tree:
    """Маленькое древо для тестов.
    people: {id: (имя, пол, год)}; families: [(id, [партнёры], [дети])]"""
    t = Tree()
    for pid, (name, sex, year) in people.items():
        p = Person(pid, given=name, sex=sex)
        if year:
            from tree_engine.model import Event
            p.events.append(Event("BIRT", FuzzyDate(str(year))))
        t.people[pid] = p
    for fid, partners, children in families:
        t.families[fid] = Family(fid, list(partners), list(children))
        for p in partners:
            t.people[p].families.append(fid)
        for c in children:
            t.people[c].parent_family = fid
    return t


# Отец Radek: 1-й брак (сын Vojtěch, 1986), 2-й брак с Юлией (сын Lukáš, 2007).
# У Дарьи записан только отец Аркадий, без его предков.
SAMPLE = build(
    {"praded": ("Прадед", "M", 1900), "ded": ("Дед", "M", 1932), "radek": ("Radek", "M", 1962),
     "wife1": ("1-я жена", "F", 1964), "darya": ("Дарья", "F", 1970), "ark": ("Аркадий", "M", 1947),
     "vojtech": ("Vojtěch", "M", 1986), "lukas": ("Lukáš", "M", 2007), "uncle": ("Дядя", "M", 1959)},
    [("f_old", ["praded"], ["ded"]), ("f_ded", ["ded"], ["uncle", "radek"]),
     ("f1", ["radek", "wife1"], ["vojtech"]), ("f2", ["radek", "darya"], ["lukas"]),
     ("f_evg", ["ark"], ["darya"])],
)


class FuzzyDateTest(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(FuzzyDate("6 JAN 2007").sort_key, (2007, 1, 6))
        self.assertEqual(FuzzyDate("1745").year, 1745)
        self.assertEqual(FuzzyDate("ABT 1850").short(), "~1850")
        self.assertEqual(FuzzyDate("BEF 1790").short(), "<1790")
        self.assertEqual(FuzzyDate("BET 1850 AND 1860").year, 1850)

    def test_short_inexact_years(self):
        cases = {"BET 1850 AND 1852": "1850-52", "BET 1799 AND 1801": "1799-1801",
                 "BET 1 JAN 1850 AND 1852": "1850-52", "BEF 1850": "<1850", "AFT 1850": ">1850",
                 "1850/51": "1850/51", "6 JAN 2007": "2007"}
        for raw, expected in cases.items():
            self.assertEqual(FuzzyDate(raw).short(), expected, raw)

    def test_lifespan(self):
        F = FuzzyDate
        self.assertEqual(lifespan(F("1849"), False, None, False), "1849–?")
        self.assertEqual(lifespan(F("2007"), False, None, True), "2007–")
        self.assertEqual(lifespan(F("1804/05"), True, F("1878"), False), "1804/05–1878")
        self.assertEqual(lifespan(F("AFT 1800"), True, F("1878"), False), ">1800–1878")
        self.assertEqual(lifespan(F("BEF 1810"), True, F("1878"), False), "<1810–1878")
        self.assertEqual(lifespan(F("1804"), True, F("BEF 1880"), False), "1804–<1880")
        self.assertEqual(lifespan(F("1804"), True, F("AFT 1870"), False), "1804–>1870")
        self.assertEqual(lifespan(None, True, None, False), "?–?")       # умер, даты нет
        self.assertEqual(lifespan(None, False, None, False), "")         # ничего не известно


@needs_ged
class GedcomTest(unittest.TestCase):
    def setUp(self):
        self.tree = load(GED)

    def test_counts_and_integrity(self):
        self.assertEqual(len(self.tree.people), 108)
        self.assertEqual(len(self.tree.families), 47)
        self.assertEqual(self.tree.validate(), [])

    def test_patronymic_and_multiple_marriages(self):
        # Имён из настоящего файла в тестах нет: проверяем только, что отчество выделено.
        person = self.tree.people["@I3@"]
        self.assertTrue(person.given and person.patronymic and person.surname)
        self.assertTrue(person.patronymic.endswith(("вна", "вич")))
        self.assertEqual(len(self.tree.people["@I2@"].families), 2)   # два брака

    def test_person_without_any_data(self):
        t = parse("0 @I1@ INDI\n0 @F1@ FAM\n1 CHIL @I1@\n0 TRLR")
        self.assertEqual(t.people["@I1@"].years(), "")
        self.assertEqual(t.people["@I1@"].display_given, "?")


class GenerationsTest(unittest.TestCase):
    def test_half_brother_same_generation_regardless_of_age(self):
        gen, warnings = assign_generations(SAMPLE, "lukas")
        self.assertEqual(gen["lukas"], 1)
        self.assertEqual(gen["vojtech"], 1)          # родился в 1986, но поколение то же
        self.assertEqual(gen["radek"], 2)
        self.assertEqual(gen["praded"], 4)
        self.assertEqual(warnings, [])

    def test_married_in_spouse_parent_is_one_level_above_her(self):
        # Именно здесь ломался старый код: Аркадий улетал на уровень прадеда.
        gen, _ = assign_generations(SAMPLE, "lukas")
        self.assertEqual(gen["darya"], 2)
        self.assertEqual(gen["ark"], 3)

    def test_youngest_row_is_generation_one(self):
        # У опорного человека появился племянник: нумерация начинается с племянника, без 0.
        t = build({"me": ("Я", "M", None), "bro": ("Брат", "M", None), "dad": ("Отец", "M", None),
                   "kid": ("Племянница", "F", None)},
                  [("fd", ["dad"], ["me", "bro"]), ("fb", ["bro"], ["kid"])])
        gen, _ = assign_generations(t, "me")
        self.assertEqual((gen["kid"], gen["me"], gen["bro"], gen["dad"]), (1, 2, 2, 3))
        self.assertEqual(min(gen.values()), 1)

    @needs_ged
    def test_parents_always_above_children_on_real_tree(self):
        tree = load(GED)
        gen, _ = assign_generations(tree, "@I1@")
        for fam in tree.families.values():
            for c in fam.children:
                for p in fam.partners:
                    self.assertGreater(gen[p], gen[c])


class DeletionTest(unittest.TestCase):
    def test_person_in_middle_of_line_cannot_be_deleted(self):
        self.assertTrue(deletion_blockers(SAMPLE, "radek"))     # есть и отец, и дети

    def test_top_ancestor_with_children_can_be_deleted(self):
        t = build({"x": ("Дед", "M", None), "a": ("Сын", "M", None), "b": ("Дочь", "F", None)},
                  [("f", ["x"], ["a", "b"])])
        self.assertEqual(deletion_blockers(t, "x"), [])        # выше него никого нет

    def test_childless_one_of_several_children_can_be_deleted(self):
        self.assertEqual(deletion_blockers(SAMPLE, "uncle"), [])

    def test_deletion_that_creates_island_is_blocked(self):
        # Бездетная Дарья: её отец Аркадий остался бы оторванным островком.
        t = build({"a": ("A", "M", None), "b": ("B", "F", None), "bf": ("Отец B", "M", None)},
                  [("f", ["a", "b"], []), ("fb", ["bf"], ["b"])])
        self.assertIn("островок", " ".join(deletion_blockers(t, "b")))

    def test_only_child_whose_parents_have_no_other_link(self):
        t = build({"p": ("Отец", "M", None), "m": ("Мать", "F", None), "c": ("Сын", "M", None),
                   "x": ("Дед", "M", None)},
                  [("fx", ["x"], ["p"]), ("f", ["p", "m"], ["c"])])
        self.assertEqual(deletion_blockers(t, "c"), [])   # родители связаны браком — ок
        self.assertTrue(deletion_blockers(t, "p"))         # есть и отец, и ребёнок


class LayoutTest(unittest.TestCase):
    def check_no_overlap(self, tree, layout):
        rows = {}
        for b in layout.boxes.values():
            rows.setdefault(b.y, []).append(b.x)
        for xs in rows.values():
            xs.sort()
            for a, b in zip(xs, xs[1:]):
                self.assertGreaterEqual(b - a, CARD_W)

    def test_lines_start_from_union_point(self):
        # К каждому ребёнку — ломаная от самой точки брака: ствол общий, развилка — поворот ветки.
        t = build({"f": ("Отец", "M", None), "m": ("Мать", "F", None),
                   "a": ("A", "M", None), "b": ("B", "F", None), "c": ("C", "M", None)},
                  [("fam", ["f", "m"], ["a", "b", "c"])])
        lay = compute_layout(t, "a")
        u = lay.unions["fam"]
        descents = [ln.points for ln in lay.lines if ln.kind == "descent"]
        self.assertEqual(len(descents), 3)
        self.assertTrue(all(p[0] == (u.x, u.y) for p in descents))
        self.assertEqual(len({p[1] for p in descents}), 1)                  # одна шина на всех
        self.assertEqual({p[-1] for p in descents},
                         {(lay.boxes[c].x, lay.boxes[c].y) for c in "abc"})

    def test_fork_is_rounded_and_drawn_as_one_path(self):
        """Развилка без «Т»: ветка вбок отходит от ствола дугой; ветки семьи — один путь."""
        from tree_engine.render_svg import line_paths
        t = build({"f": ("Отец", "M", None), "m": ("Мать", "F", None),
                   "a": ("A", "M", None), "b": ("B", "F", None), "c": ("C", "M", None)},
                  [("fam", ["f", "m"], ["a", "b", "c"])])
        lay = compute_layout(t, "a")
        u = lay.unions["fam"]
        paths = [d for kind, fid, d in line_paths(lay.lines) if kind == "descent"]
        self.assertEqual(len(paths), 1)                                      # один путь на семью
        for branch in paths[0].split("M ")[1:]:
            end_x = float(branch.split()[-2])
            if abs(end_x - u.x) > 1:                                        # ребёнок не под точкой
                first_turn = branch.split("Q ")[1].split()[:2]
                self.assertEqual(float(first_turn[0]), round(u.x, 1))       # дуга — прямо на стволе

    def test_only_child_almost_under_union_gets_straight_line(self):
        t = build({"p": ("Отец", "M", None), "c": ("Сын", "M", None)}, [("fam", ["p"], ["c"])])
        lay = compute_layout(t, "c")
        (path,) = [ln.points for ln in lay.lines if ln.kind == "descent"]
        self.assertTrue(abs(lay.boxes["c"].x - lay.unions["fam"].x) <= 24)
        self.assertEqual({x for x, _ in path}, {lay.unions["fam"].x})   # вертикаль без ступеньки

    def test_lonely_partner_without_children_draws_nothing(self):
        t = build({"j": ("Viktor", "M", None), "r": ("Libuše", "F", None), "t": ("Hedvika", "F", None)},
                  [("old", ["j"], []), ("fam", ["j", "t"], ["r"])])
        lay = compute_layout(t, "r")
        self.assertNotIn("old", lay.unions)
        self.assertFalse([ln for ln in lay.lines if ln.fid == "old"])

    def test_husband_left_of_wife(self):
        # Жена «тянется» к своим родителям, но правило «муж слева» важнее.
        t = build({"wf": ("Её отец", "M", None), "wm": ("Её мать", "F", None),
                   "h": ("Муж", "M", None), "w": ("Жена", "F", None), "k": ("Сын", "M", None)},
                  [("wp", ["wf", "wm"], ["w"]), ("fam", ["h", "w"], ["k"])])
        lay = compute_layout(t, "k")
        self.assertLess(lay.boxes["h"].x, lay.boxes["w"].x)

    def test_husband_with_two_wives_is_in_the_middle(self):
        # Исключение: у мужа с двумя жёнами одна неизбежно слева.
        t = build({"h": ("Муж", "M", None), "w1": ("Жена 1", "F", None), "w2": ("Жена 2", "F", None),
                   "a": ("A", "M", None), "b": ("B", "F", None)},
                  [("f1", ["h", "w1"], ["a"]), ("f2", ["h", "w2"], ["b"])])
        lay = compute_layout(t, "a")
        xs = sorted(["h", "w1", "w2"], key=lambda p: lay.boxes[p].x)
        self.assertEqual(xs[1], "h")

    def test_only_children_stand_exactly_under_parents(self):
        # Цепочка единственных детей с «пришлыми» супругами: все линии вниз — прямые.
        t = build({"a": ("Дед", "M", None), "b": ("Бабушка", "F", None), "c": ("Отец", "M", None),
                   "d": ("Мать", "F", None), "e": ("Сын", "M", None), "f": ("Невестка", "F", None),
                   "g": ("Внук", "M", None), "x": ("Дядя", "M", None), "y": ("Тётя", "F", None)},
                  [("f1", ["a", "b"], ["c"]), ("f2", ["c", "d"], ["e"]), ("f3", ["e", "f"], ["g"]),
                   ("fx", ["x", "y"], [])])
        lay = compute_layout(t, "g")
        for fid, child in (("f1", "c"), ("f2", "e"), ("f3", "g")):
            self.assertAlmostEqual(lay.boxes[child].x, lay.unions[fid].x, delta=0.5)

    def test_parents_centered_over_their_children(self):
        t = build({"p": ("Отец", "M", None), "m": ("Мать", "F", None), "a": ("A", "M", None),
                   "b": ("B", "F", None), "c": ("C", "M", None)},
                  [("fam", ["p", "m"], ["a", "b", "c"])])
        lay = compute_layout(t, "a")
        self.assertAlmostEqual(lay.boxes["b"].x, lay.unions["fam"].x, delta=0.5)

    def test_isotonic_l1_takes_median_not_mean(self):
        # Модули не усредняют: из пожеланий 0, 0, 90 блок выбирает 0 (среднее дало бы 30).
        self.assertEqual(_isotonic_l1([[(0, 1), (0, 1), (90, 1)]]), [0])
        # Нарушение порядка: второй хочет левее первого — оба встают в медиану общих пожеланий.
        self.assertEqual(_isotonic_l1([[(10, 1), (20, 1)], [(5, 1)]]), [10, 10])

    def test_inversions_match_pairwise_count(self):
        # Быстрый подсчёт пересечений (сортировка + инверсии) обязан давать ровно то же,
        # что перебор пар, в том числе при равных координатах: общая точка союза
        # (равные a) и дети на одной вертикали (равные b) — не пересечение.
        import random
        rnd = random.Random(5)
        for _ in range(300):
            edges = [(rnd.choice([0, 0.5, 1, 2, 3, -1.25]), rnd.randint(-3, 3) / 2)
                     for _ in range(rnd.randint(0, 25))]
            slow = sum((a1 - a2) * (b1 - b2) < 0
                       for i, (a1, b1) in enumerate(edges) for a2, b2 in edges[i + 1:])
            self.assertEqual(_inversions(list(edges)), slow)

    def test_branch_order_without_crossings(self):
        # Случаи, на которых обход «по веткам» ошибался; во всех можно обойтись без пересечений.
        def sex(pid):
            return "F" if pid in female else "M"
        cases = {
            # у брата жена со своими родителями — её ветвь с его стороны
            "жена брата": ("r", [("f0", ["fa", "mo"], ["r", "br"]), ("f1", ["br", "w"], []),
                                 ("f2", ["wf", "wm"], ["w"])]),
            # сестра жены замужем за человеком со своими родителями — пару надо развернуть
            "развернуть пару": ("r", [("f0", ["fa", "mo"], ["r"]), ("f1", ["r", "w"], []),
                                      ("f2", ["wf", "wm"], ["w", "ws"]), ("f3", ["ws", "h"], []),
                                      ("f4", ["hf", "hm"], ["h"])]),
            # у матери два брака; ветвь жены брата — с того края, где нет детей второго брака
            "два брака": ("r", [("f0", ["fa", "mo"], ["r", "br"]), ("f1", ["mo", "st"], ["hb"]),
                                ("f2", ["sf", "sm"], ["st", "su"]), ("f3", ["br", "bw"], []),
                                ("f4", ["bwf", "bwm"], ["bw"])]),
            # предки супруга тёти — снаружи ветви деда
            "снаружи": ("r", [("f0", ["fa", "mo"], ["r"]), ("f1", ["gf", "gm"], ["fa", "au"]),
                              ("f2", ["au", "h"], []), ("f3", ["hf", "hm"], ["h"]),
                              ("f4", ["ggf", "ggm"], ["gf"]), ("f5", ["hgf", "hgm"], ["hf"])]),
        }
        female = {"mo", "w", "wm", "ws", "hm", "sm", "su", "bw", "bwm", "gm", "au", "ggm", "hgm"}
        for name, (root, families) in cases.items():
            with self.subTest(name):
                ids = {p for _, partners, kids in families for p in partners + kids}
                tree = build({p: (p, sex(p), None) for p in ids}, families)
                e = _Engine(tree, root)
                e._apply_order(e._branch_order(root))
                self.assertEqual(e._crossings(), 0)
                self.assertEqual(count_crossings(tree, compute_layout(tree, root)), 0)

    def test_rounded_path_drops_points_on_straight_line(self):
        self.assertEqual(rounded_path([(5, 0), (5, 10), (5, 10), (5, 40)]), "M 5.0 0.0 L 5.0 40.0")

    def test_second_marriage_layout(self):
        layout = compute_layout(SAMPLE, "lukas")
        self.check_no_overlap(SAMPLE, layout)
        b = layout.boxes
        self.assertLess(b["wife1"].x, b["radek"].x)    # Radek между двумя жёнами
        self.assertLess(b["radek"].x, b["darya"].x)
        self.assertLess(b["vojtech"].x, b["lukas"].x)  # дети под своими союзами
        self.assertEqual(b["vojtech"].y, b["lukas"].y)
        self.assertEqual(count_crossings(SAMPLE, layout), 0)

    @needs_ged
    def test_real_tree(self):
        tree = load(GED)
        layout = compute_layout(tree, "@I1@")
        self.assertEqual(len(layout.boxes), 108)
        self.assertEqual(len(layout.rows), 9)
        self.check_no_overlap(tree, layout)
        self.assertEqual(count_crossings(tree, layout), 0)   # было 5; защита от регрессии
        # и шины на разной высоте не задевают чужие вертикали: ни одного мостика (было 2)
        self.assertEqual(sum(map(len, line_jumps(layout.lines))), 0)
        female_left = 0
        for fam in tree.families.values():
            if len(fam.partners) == 2:
                left, right = sorted(fam.partners, key=lambda p: layout.boxes[p].x)
                female_left += tree.people[left].sex == "F" and tree.people[right].sex == "M"
        self.assertLessEqual(female_left, 7)   # «муж слева»; исключения — цепочки браков (было 15)
        only_children = straight = 0
        span = 0.0
        for fid, fam in tree.families.items():
            u = layout.unions.get(fid)
            for c in fam.children if u else ():
                span += abs(layout.boxes[c].x - u.x)
            if u and len(fam.children) == 1:
                only_children += 1
                straight += abs(layout.boxes[fam.children[0]].x - u.x) <= SNAP_DX
        # прямые линии к единственным детям (было 0 из 11; 9 до этапа 5 — часть уступили
        # ради нуля пересечений)
        self.assertGreaterEqual(straight, 6)
        # сумма горизонталей «союз → ребёнок» (было 17648; чуть длиннее ради нуля пересечений)
        self.assertLessEqual(span, 17500)


if __name__ == "__main__":
    unittest.main()


class RoundedPathTest(unittest.TestCase):
    def test_corner_is_rounded_and_short_segments_shrink_radius(self):
        d = rounded_path([(0, 0), (0, 10), (100, 10)], radius=12)
        self.assertIn("Q 0.0 10.0", d)                 # скругление вокруг угла
        self.assertIn("L 0.0 5.0", d)                  # радиус урезан до половины отрезка
        self.assertEqual(rounded_path([(0, 0), (0, 50)]), "M 0.0 0.0 L 0.0 50.0")

    def test_horizontal_jumps_over_other_family_vertical(self):
        bus = Line("descent", [(0, 50), (200, 50)], "a")
        drop = Line("descent", [(100, 0), (100, 100)], "b")
        own = Line("descent", [(150, 0), (150, 100)], "a")        # своя семья — без мостика
        near_corner = Line("descent", [(10, 0), (10, 100)], "c")   # у самого угла — без мостика
        jumps = line_jumps([bus, drop, own, near_corner])
        self.assertEqual(jumps, [[(100, 50)], [], [], []])
        d = rounded_path(bus.points, jumps=jumps[0])
        self.assertIn("L 95.0 50.0 A 5 5 0 0 1 105.0 50.0", d)    # полукруг выпуклостью вверх
        back = rounded_path(list(reversed(bus.points)), jumps=jumps[0])
        self.assertIn("L 105.0 50.0 A 5 5 0 0 0 95.0 50.0", back)  # справа налево — тоже вверх


class UserDateInputTest(unittest.TestCase):
    def test_normalize(self):
        from tree_engine.model import normalize_date
        cases = {"10.08.1962": "10 AUG 1962", "8.1962": "AUG 1962", "1962": "1962",
                 "около 1850": "ABT 1850", "до 1790": "BEF 1790", "после 1900": "AFT 1900",
                 "1850-1860": "BET 1850 AND 1860", "6 jan 2007": "6 JAN 2007", "весна 1945": "весна 1945",
                 "1850-52": "BET 1850 AND 1852", "1850/51": "1850/51", "1850/1851": "1850/51"}
        for given, expected in cases.items():
            self.assertEqual(normalize_date(given), expected, given)

    def test_display(self):
        self.assertEqual(FuzzyDate("10 AUG 1962").display_ru(), "10 августа 1962")
        self.assertEqual(FuzzyDate("BET 1850 AND 1860").display_ru(), "между 1850 и 1860")

    def test_round_trip_to_user_format(self):
        from tree_engine.model import normalize_date, to_user_date
        for text in ["10.08.1962", "08.1962", "1962", "около 1850", "до 1790", "между 1850 и 1860", "весна 1945",
                     "1850/51"]:
            self.assertEqual(to_user_date(normalize_date(text)), text)
        for lang, texts in {"en": ["about 1850", "before 03.05.1790", "between 1850 and 1860", "after 1900"],
                            "cs": ["kolem 1850", "před 03.05.1790", "mezi 1850 a 1860", "po 1900"]}.items():
            for text in texts:
                self.assertEqual(to_user_date(normalize_date(text), lang), text, (lang, text))

    def test_display_in_three_languages(self):
        cases = {
            "10 AUG 1962": ("10 августа 1962", "10 August 1962", "10. srpna 1962"),
            "AUG 1962": ("август 1962", "August 1962", "srpen 1962"),
            "ABT 1850": ("около 1850", "about 1850", "kolem 1850"),
            "EST 1850": ("около 1850", "about 1850", "kolem 1850"),
            "BEF 3 MAY 1790": ("до 3 мая 1790", "before 3 May 1790", "před 3. května 1790"),
            "AFT 1900": ("после 1900", "after 1900", "po 1900"),
            "BET 1850 AND 1860": ("между 1850 и 1860", "between 1850 and 1860", "mezi 1850 a 1860"),
            "1850/51": ("1850/51", "1850/51", "1850/51"),
            "весна 1945": ("весна 1945", "весна 1945", "весна 1945"),        # своё — как есть
        }
        for raw, expected in cases.items():
            self.assertEqual(tuple(FuzzyDate(raw).display(lang) for lang in ("ru", "en", "cs")), expected, raw)
        self.assertEqual(FuzzyDate("10 AUG 1962").display("de"), "10 августа 1962")   # незнакомый язык

    def test_input_words_in_any_language(self):
        """Месяц словом и «около/до/после/между» понимаются на всех трёх языках, что бы ни стояло в интерфейсе."""
        from tree_engine.model import normalize_date
        cases = {"10 августа 1962": "10 AUG 1962", "10. srpna 1962": "10 AUG 1962", "10 August 1962": "10 AUG 1962",
                 "10 Aug. 1962": "10 AUG 1962", "1 мая 1900": "1 MAY 1900", "май 1900": "MAY 1900",
                 "srpen 1962": "AUG 1962", "červen 1900": "JUN 1900", "červenec 1900": "JUL 1900",
                 "10. září 1962": "10 SEP 1962", "Sept 1900": "SEP 1900",
                 "about 1850": "ABT 1850", "kolem 1850": "ABT 1850", "before 1790": "BEF 1790",
                 "před 1790": "BEF 1790", "after 1900": "AFT 1900", "po 1900": "AFT 1900",
                 "between 1850 and 1860": "BET 1850 AND 1860", "mezi 1850 a 1860": "BET 1850 AND 1860",
                 "около 10 августа 1962": "ABT 10 AUG 1962", "32 августа 1962": "32 августа 1962"}
        for given, expected in cases.items():
            self.assertEqual(normalize_date(given), expected, given)


class CycleTest(unittest.TestCase):
    """Человек оказался собственным предком (ошибка в данных): древо всё равно строится."""

    def cyclic(self):
        # a — родитель b, b — родитель c, а c записан родителем a.
        return build({"a": ("Алла", "F", 1900), "b": ("Борис", "M", 1925), "c": ("Вера", "F", 1950)},
                     [("f1", ["a"], ["b"]), ("f2", ["b"], ["c"]), ("f3", ["c"], ["a"])])

    def test_validate_reports_the_cycle(self):
        problems = self.cyclic().validate()
        self.assertTrue(any("Цикл в предках" in p for p in problems), problems)
        self.assertEqual(SAMPLE.ancestor_cycles(), [])

    def test_layout_drops_the_closing_link_and_warns(self):
        tree = self.cyclic()
        layout = compute_layout(tree, "a")
        self.assertEqual(len(layout.boxes), 3)
        self.assertTrue(any("Цикл в предках" in w for w in layout.warnings))
        self.assertEqual(tree.ancestor_cycles(), [])                 # связь убрана только в памяти

    def test_marriage_between_relatives_is_not_a_cycle(self):
        tree = build({"p": ("Отец", "M", 1900), "x": ("Сын", "M", 1925), "y": ("Дочь", "F", 1927),
                      "z": ("Внук", "M", 1950)},
                     [("f1", ["p"], ["x", "y"]), ("f2", ["x", "y"], ["z"])])
        self.assertEqual(tree.ancestor_cycles(), [])


class GedcomRobustnessTest(unittest.TestCase):
    """Обрезанные файлы, приёмные семьи, кодировки — вымышленные мини-файлы."""

    def test_links_to_missing_families_are_dropped(self):
        tree = parse("0 HEAD\n0 @I1@ INDI\n1 NAME Jan /Novák/\n1 FAMC @F9@\n1 FAMS @F8@\n0 TRLR\n")
        person = tree.people["@I1@"]
        self.assertIsNone(person.parent_family)
        self.assertEqual(person.families, [])
        tree.validate()                                              # не падает

    def test_birth_family_wins_over_adoptive(self):
        tree = parse("0 HEAD\n"
                     "0 @I1@ INDI\n1 NAME Petr /Dítě/\n1 FAMC @F2@\n2 PEDI adopted\n1 FAMC @F1@\n2 PEDI birth\n"
                     "0 @I2@ INDI\n1 NAME Otec /Rodný/\n1 SEX m\n0 @I3@ INDI\n1 NAME Otec /Adoptivní/\n"
                     "0 @F1@ FAM\n1 HUSB @I2@\n1 CHIL @I1@\n0 @F2@ FAM\n1 HUSB @I3@\n1 CHIL @I1@\n0 TRLR\n")
        self.assertEqual(tree.people["@I1@"].parent_family, "@F1@")
        self.assertEqual(tree.families["@F1@"].children, ["@I1@"])
        self.assertEqual(tree.families["@F2@"].children, [])         # одна семья родителей
        self.assertEqual(tree.people["@I2@"].sex, "M")              # «SEX m» в нижнем регистре

    def test_encodings(self):
        from tree_engine.gedcom import decode
        ru = "0 HEAD\n1 CHAR ANSI\n0 @I1@ INDI\n1 NAME Иван Петрович /Сидоров/\n"
        cs = "0 HEAD\n1 CHAR ANSI\n0 @I1@ INDI\n1 NAME Jiří /Dvořák/\n2 PLAC Žďár, Čechy\n"
        self.assertEqual(decode(ru.encode("cp1251")), (ru, "cp1251"))
        self.assertEqual(decode(cs.encode("cp1250")), (cs, "cp1250"))
        self.assertEqual(decode(ru.encode("utf-16")), (ru, "UTF-16"))
        self.assertEqual(decode(cs.encode("utf-8")), (cs, None))
