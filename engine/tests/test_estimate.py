"""Tests for the estimated cost and time of a mold. Every price and time here is made up.

    python engine/tests/test_estimate.py [Prices|Cost|Time]         (plain Python is enough)
    python engine/tests/test_estimate.py Engine                     (needs Blender or the bpy package)
"""
try:
    import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
except ImportError:
    bpy = None
import copy
import datetime
import json
import math
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import advisor  # noqa: E402
import estimate as E  # noqa: E402
import sheet  # noqa: E402
from test_results import shape  # noqa: E402

DATA = advisor.load_data()
S = {"shell_style": "BOX", "wall_mm": 6.35, "contour_mm": 4, "strip_w_mm": 12, "strip_t_mm": 4, "shell_infill_pct": 7, "flange_w_mm": 30, "flange_t_mm": 3}


def can(kg=None, price=10.0, product="Made up", l=None, **kw):  # noqa: E741
    return dict({"product": product, "size": "made up", "net_kg": kg, "net_l": l, "price": price, "seller": "Nobody", "url": "https://example.com", "read": "2026-01-02"}, **kw)


ALL = {k: [can(1.0, 10.0)] for k in E.names(DATA)}


def made(m=None, prices=ALL, data=DATA, inputs=None, **kw):
    a = advisor.advise(m or shape(), inputs, data)
    return {x["id"]: x for x in E.add_to(a, data, prices, S, **kw)["methods"]}


def data_with(**facts):
    """The data with facts by "material__fact"."""
    d = copy.deepcopy(DATA)
    for k, v in facts.items():
        mat, f = k.split("__")
        (d["materials"].get(mat) or d["mothers"][mat])["facts"][f] = {"value": v, "source": None}
    return d


class Prices(unittest.TestCase):
    def file(self, d):
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        self.addCleanup(os.remove, f.name)
        f.write(d if isinstance(d, str) else json.dumps(d))
        f.close()
        return f.name

    def test_whole_containers(self):
        for need, n in ((0.2, 1), (1.0, 1), (1.01, 2), (3.0, 3), (3.0000000001, 3), (250.5, 251)):
            b = E.buy(need, None, [can(1.0, 10.0)])
            self.assertEqual((b["containers"][0]["count"], b["buy"]), (n, 10.0 * n), need)
            self.assertAlmostEqual(b["used"], 10 * need, places=4)

    def test_the_cheapest_mix_that_is_enough(self):
        b = E.buy(4.4, None, [can(0.9, 20, size="small"), can(3.6, 60, size="big")])
        self.assertEqual(({r["size"]: r["count"] for r in b["containers"]}, b["buy"]), ({"small": 1, "big": 1}, 80))
        b = E.buy(2.5, None, [can(0.9, 20, size="small"), can(3.6, 45, size="big")])
        self.assertEqual([r["size"] for r in b["containers"]], ["big"])
        b = E.buy(1000.3, None, [can(0.9, 20, size="small"), can(3.6, 60, size="big"), can(18, 250, size="pail")])
        self.assertEqual({r["size"]: r["count"] for r in b["containers"]}, {"big": 3, "pail": 55})
        b = E.buy(4.4, None, [can(3.6, 60, "A"), can(0.9, 20, "B")])  # two products are never mixed
        self.assertEqual(len(b["containers"]), 1)
        self.assertEqual(b["buy"], 100)

    def test_sold_by_volume(self):
        b = E.buy(2.0, 1.6, [can(None, 30, l=1.0)])
        self.assertEqual((b["containers"][0]["count"], b["buy"]), (2, 60))
        self.assertAlmostEqual(b["used"], 48)
        b = E.buy(2.0, 1.6, [can(None, 30, l=1.0), can(1.0, 20)])  # one product, one size by weight and one by volume
        self.assertEqual(b["buy"], 40)
        self.assertIsNone(E.buy(2.0, None, [can(None, 30, l=1.0)]))

    def test_the_file(self):
        self.assertEqual(E.load_prices(path="nowhere.json"), {})
        for bad in ("", "[]", "{", {"prices": {}}, {"currency": "EUR", "prices": {"latex": [can(1)]}}, {"currency": "USD", "prices": None}):
            self.assertEqual(E.load_prices(path=self.file(bad)), {})
        rows = {"latex": [can(1.0, 0.0), can(None, 5.0), can(1.0, None), can(3.6, 60)], "filament": []}
        got = E.load_prices(path=self.file({"currency": "USD", "prices": rows}))
        self.assertEqual([r["price"] for r in got["latex"]], [60])  # a price of 0 is a blank, not a gift
        self.assertNotIn("filament", got)

    def test_the_built_in_list(self):
        if not os.path.exists(E.PRICE_FILE):
            self.skipTest("no built-in price list yet")
        with open(E.PRICE_FILE, encoding="utf-8") as f:
            d = json.load(f)
        self.assertEqual(d["currency"], "USD")
        self.assertLessEqual(set(d["prices"]), set(E.names(DATA)))
        for key, rows in d["prices"].items():
            for r in rows:
                with self.subTest(key=key, product=r.get("product"), size=r.get("size")):
                    for field in ("product", "size", "seller"):
                        self.assertTrue(r[field].strip())
                    self.assertTrue(r["url"].startswith("https://"))
                    datetime.date.fromisoformat(r["read"])
                    self.assertGreater(r["price"], 0)
                    self.assertTrue((r.get("net_kg") or 0) > 0 or (r.get("net_l") or 0) > 0)
        # nothing is dropped on the way in
        self.assertEqual({k: len(v) for k, v in E.load_prices().items()}, {k: len(v) for k, v in d["prices"].items() if v})

    def test_own_price_wins(self):
        f = self.file({"currency": "USD", "prices": {"latex": [can(3.6, 60)], "filament": [can(1, 20)]}})
        got = E.load_prices({"latex": {"product": "Mine", "amount": 2, "unit": "lb", "price": 9, "read": "2026-02-03"}, "sealer": {"amount": -1, "unit": "lb", "price": 1}, "x": 3}, f)
        self.assertEqual((got["latex"][0]["product"], got["latex"][0]["own"], len(got["latex"])), ("Mine", True, 1))
        self.assertAlmostEqual(got["latex"][0]["net_kg"], 0.90718474)
        self.assertFalse(got["filament"][0]["own"])
        self.assertNotIn("sealer", got)
        for bad in ({"amount": 0}, {"amount": "x"}, {"price": 0}, {"price": float("nan")}, {"unit": "cup"}, {"price": None}):
            with self.assertRaises(RuntimeError):
                E.own_container(dict({"amount": 1, "unit": "lb", "price": 1}, **bad))


class Cost(unittest.TestCase):
    def test_amounts_are_the_advisors(self):
        for k, x in made().items():
            q = x["estimate"]["cost"]["lines"][0]
            self.assertEqual((q["key"], q["kg"]), (k, x["amount"]["kg"]))
            self.assertAlmostEqual(q["used"], 10 * x["amount"]["kg"], delta=0.01)

    def test_totals_add_up(self):
        for x in made(shape(stretch=9)).values():
            c = x["estimate"]["cost"]
            if c["complete"]:
                self.assertAlmostEqual(sum(q["used"] for q in c["lines"]), c["used"], delta=0.02)
            self.assertAlmostEqual(sum(b["buy"] for b in c["buys"]), c["buy"], places=2)
            self.assertGreaterEqual(c["buy"], c["used"])

    def test_filament_for_two_parts_is_bought_once(self):
        x = made(shape(stretch=9))["latex"]
        self.assertEqual((x["seam"]["id"], x["mothers"][0]["id"]), ("two_piece", "printed"))
        c = x["estimate"]["cost"]
        self.assertEqual([q["what"] for q in c["lines"]], ["Mold material", "Mother mold", "Flange"])
        self.assertEqual([b["key"] for b in c["buys"]], ["latex", "filament"])
        b = {"latex": {"shell": {"mm3": 1e6, "mm2": 1e5, "flange": True}}}
        self.assertEqual([q["what"] for q in made(shape(stretch=9), built=b)["latex"]["estimate"]["cost"]["lines"]], ["Mold material", "Mother mold and flange"])

    def test_missing_never_reads_as_a_smaller_total(self):
        c = made(prices={k: v for k, v in ALL.items() if k != "filament"})["latex"]["estimate"]["cost"]
        self.assertFalse(c["complete"])
        self.assertIsNone(c["lines"][1]["used"])
        self.assertEqual(c["lines"][1]["missing"], "price")
        c = made(prices={})["latex"]["estimate"]["cost"]
        self.assertEqual((c["used"], c["buy"], c["per_cast"], c["complete"]), (None, None, None, False))
        x = made(shape(1000), prices={k: v for k, v in ALL.items() if k != "fiberglass_resin"})["latex"]
        self.assertEqual(x["mothers"][0]["id"], "fiberglass")
        self.assertEqual((x["estimate"]["cost"]["lines"][2]["missing"], x["estimate"]["cost"]["complete"]), ("price", False))

    def test_a_fiberglass_shell_is_mat_and_resin(self):
        m = shape(1000)
        x = made(m)["latex"]
        c, F = x["estimate"]["cost"], DATA["mothers"]["fiberglass"]["facts"]
        mat, resin = c["lines"][1:3]
        self.assertEqual((mat["key"], resin["key"], c["complete"]), ("fiberglass_mat", "fiberglass_resin", True))
        kg = advisor.over_rubber(m, x["amount"]["thickness_mm"])["skin_mm2"] * DATA["limits"]["fiberglass_layers"]["value"] * F["layer_mm"]["value"] / 1e6 * F["density_g_cc"]["value"] * 1.15
        self.assertAlmostEqual(mat["kg"] + resin["kg"], kg, places=6)
        self.assertTrue(0.3 <= mat["kg"] / kg <= 0.36)
        self.assertEqual([r["key"] for r in c["extras"]], ["release_agent", "sealer"])  # the hardener comes with the resin
        self.assertTrue(all("hardener" in r["size"] for r in E.load_prices()["fiberglass_resin"]))

    def test_the_mother_mold_lies_on_the_rubber(self):
        # By hand: a half ball of radius 100 mm under 10 mm of rubber is a half ball of 110 mm.
        ball = {"dims": [200, 200, 100], "skin_mm2": 2 * math.pi * 100 ** 2}
        self.assertAlmostEqual(advisor.over_rubber(ball, 10)["skin_mm2"], 2 * math.pi * 110 ** 2)
        # A block 100 x 60 x 40 mm: 18800 mm2 of top and sides. 5 mm out, 110 x 70 x 45 has 23900.
        block = {"dims": [100, 60, 40], "skin_mm2": 18800}
        self.assertAlmostEqual(advisor.over_rubber(block, 5)["skin_mm2"], 23900)
        self.assertIs(advisor.over_rubber(block, 0), block)
        self.assertEqual(advisor.rubber_over(None, "latex", 3), (3.0, 0.5))
        planned = {"model": "original", "material": "latex", "thickness_mm": 4.5, "clearance_mm": 1}
        self.assertEqual(advisor.rubber_over(planned, "latex", 3), (4.5, 1.0))  # the planned skin
        self.assertEqual(advisor.rubber_over(planned, "urethane_brush", 9.5), (9.5, 1.0))  # planned for another rubber
        self.assertEqual(advisor.rubber_over({"model": "finished"}, "latex", 3), (0.0, 0.0))  # the scan has it already

    def test_every_mother_mold_over_a_skin_counts_the_rubber(self):
        m, S2 = shape(), dict(S)
        def all_costs(planned):
            a = advisor.advise(m, None, DATA, planned=planned)
            return a, {x["id"]: x for x in E.add_to(a, DATA, ALL, S2)["methods"]}
        a, over = all_costs(None)
        _, bare = all_costs({"model": "finished"})
        x = over["latex"]
        for mo in x["mothers"]:
            old = next(q for q in bare["latex"]["mothers"] if q["id"] == mo["id"])
            self.assertEqual((mo["points"], mo["verdict"]), (old["points"], old["verdict"]))  # how they rank stays
            new_c = E.cost(x, mo, m, a["inputs"], DATA, ALL, S2)
            old_c = E.cost(bare["latex"], old, m, a["inputs"], DATA, ALL, S2)
            more = [n["kg"] > o["kg"] for n, o in zip(new_c["lines"][1:], old_c["lines"][1:]) if n["kg"] is not None]
            self.assertTrue(all(more), mo["id"])
            self.assertEqual(new_c["lines"][0], old_c["lines"][0])  # the rubber itself is as before
        self.assertEqual(over["urethane_pour"]["estimate"]["cost"], bare["urethane_pour"]["estimate"]["cost"])

    def test_each_product_has_its_own_price(self):
        real, got = E.load_prices(), advisor.advise(shape(), None, DATA)
        for x in E.add_to(got, DATA, real, S)["methods"]:
            for p in x["products"]:
                again = advisor.advise(shape(), {"products": {x["id"]: p["id"]}}, DATA)
                y = next(q for q in E.add_to(again, DATA, real, S)["methods"] if q["id"] == x["id"])
                self.assertEqual((y["product"], y["estimate"]["cost"]["buy"]), (p["id"], p["cost"]["buy"]))
                bought = [c["product"] for b in y["estimate"]["cost"]["buys"] if b["key"] == x["id"] for c in b["containers"]]
                self.assertEqual(bool(bought), p["cost"]["rubber"])
                self.assertTrue(all(r.get("for") == p["id"] for r in real[x["id"]] if r["product"] in bought))

    def test_a_price_of_ones_own_stands_for_every_product(self):
        x = made(prices=E.load_prices({"latex": {"product": "Mine", "amount": 5, "unit": "gal", "price": 90}}))["latex"]
        self.assertTrue(all(p["cost"]["rubber"] for p in x["products"]))
        c = made(shape(closed=False))["urethane_pour"]["estimate"]["cost"]  # a mesh with holes has no volume to go by
        self.assertFalse(c["complete"])

    def test_glass_fiber_is_listed_and_the_total_incomplete(self):
        got = made()
        x = got["urethane_brush"]
        mo = next(m for m in x["mothers"] if m["id"] == "plaster")
        c = E.cost(x, mo, shape(), advisor.DEFAULTS, DATA, ALL, S)
        q = next(q for q in c["lines"] if q["key"] == "fiber")
        self.assertEqual((q["name"], q["kg"], q["used"], q["missing"]), ("Glass fiber", None, None, "amount"))
        self.assertFalse(c["complete"])
        self.assertIn("fiber", [r["key"] for r in c["extras"]])  # the person's price shows beside the total
        self.assertFalse(x["estimate"]["mothers"]["plaster"]["complete"])
        self.assertAlmostEqual(sum(q["used"] for q in c["lines"] if q["key"] != "fiber"), c["used"], delta=0.02)
        unpriced = E.cost(x, mo, shape(), advisor.DEFAULTS, DATA, {k: v for k, v in ALL.items() if k != "fiber"}, S)
        self.assertEqual((unpriced["used"], unpriced["buy"]), (c["used"], c["buy"]))
        self.assertNotIn("fiber", [r["key"] for r in unpriced["extras"]])

    def test_a_complete_total_stays_complete(self):
        c = made()["urethane_pour"]["estimate"]["cost"]
        self.assertTrue(c["complete"])
        self.assertEqual([q["key"] for q in c["lines"]], ["urethane_pour", "filament"])
        self.assertEqual([r["key"] for r in c["extras"]], ["release_agent", "sealer"])

    def test_the_insert_silicone_is_listed_and_the_total_incomplete(self):
        plain, with_it = made()["latex"]["estimate"]["cost"], made(insert_l=0.4)["latex"]["estimate"]["cost"]
        q = next(q for q in with_it["lines"] if q["key"] == "insert_silicone")
        self.assertEqual((q["l"], q["used"], q["missing"]), (0.4, None, "price"))
        self.assertEqual((plain["complete"], with_it["complete"]), (True, False))
        self.assertEqual((plain["used"], plain["buy"]), (with_it["used"], with_it["buy"]))
        x = made(insert_l=0.4)["latex"]["estimate"]["mothers"]
        self.assertEqual(x["paste"], made()["latex"]["estimate"]["mothers"]["paste"])  # it goes in the printed shell only

    def test_per_cast_and_mold_life(self):
        c = made(inputs={"casts": 4})["latex"]["estimate"]["cost"]
        self.assertIsNone(c["life"])
        self.assertAlmostEqual(c["per_cast"]["used"][0], c["used"] / 4, delta=0.01)
        c = made(inputs={"casts": 600})["urethane_brush"]["estimate"]["cost"]
        self.assertEqual((c["life"]["casts"], c["molds"]), ([250, 1000], [1, 3]))
        rubber, rest = c["lines"][0]["used"], c["used"] - c["lines"][0]["used"]
        self.assertAlmostEqual(c["per_cast"]["used"][1], (3 * rubber + rest) / 600, delta=0.01)  # the mother mold is used again
        c = made(inputs={"casts": 600, "casting": "plaster"})["urethane_brush"]["estimate"]["cost"]
        self.assertIsNone(c["life"])  # published for concrete only
        c = made(inputs={"casts": 10}, data=data_with(latex__mold_life=[4, 5]))["latex"]["estimate"]["cost"]
        self.assertEqual(c["molds"], [2, 3])

    def test_as_built_counts(self):
        rho = DATA["mothers"]["printed"]["facts"]["density_g_cc"]["value"]
        c = made(built={"latex": {"shell": {"mm3": 1e6, "mm2": 1e5}}})["latex"]["estimate"]["cost"]
        self.assertAlmostEqual(c["lines"][1]["kg"], (0.09 + 0.91 * 0.07) * rho * 1.15, places=6)
        self.assertEqual(E.filament_kg(1000, 1e6, 7, 1.0), 0.001)  # a thin part is solid, never more than solid

    def test_ranking_is_untouched(self):
        for m in (shape(), shape(1000), shape(relief=True), shape(gaps=[4.0], stretch=2.0), shape(80, detail=40)):
            a = advisor.advise(m)
            before = json.dumps([[x[k] for k in ("id", "score", "verdict", "amount", "reasons")] for x in a["methods"]])
            for p in ({}, ALL, {"latex": [can(1, 99999)]}):
                self.assertEqual(json.dumps([[x[k] for k in ("id", "score", "verdict", "amount", "reasons")] for x in E.add_to(copy.deepcopy(a), DATA, p, S)["methods"]]), before)


class Time(unittest.TestCase):
    def test_reading_a_published_time(self):
        for v, want in (("16 hours", (16, 16, False)), ("7 days for a full cure", (168, 168, False)), ("30 to 60 minutes", (0.5, 1, False)), ("4-6 hrs", (4, 6, False)),
                        ("4 hours to 7 days", (4, 168, False)), ("at least 2 hours", (2, 2, True)), ("minimum 1 day", (24, 24, True)), ("up to 4 hours", (0, 4, False)),
                        ("1 week", (168, 168, False)), ("overnight", None), (None, None), ("until tacky", None), (16, None)):
            self.assertEqual(E.hours({"value": v}), want, v)
        self.assertEqual(E.hours({"value": [1, 2], "unit": "hours"}), (1, 2, False))

    def test_coats_then_cure(self):
        d = data_with(latex__recoat="1 to 4 hours", latex__cure="7 days")
        r = made(data=d)["latex"]["estimate"]["ready"]  # 10 to 20 coats: 9 to 19 waits, then the cure
        self.assertEqual((r["lo"], r["hi"], r["complete"], r["text"]), (9 + 168, 76 + 168, True, "7.4 to 10 days"))
        r = made(shape(stretch=9), data=d)["latex"]["estimate"]["ready"]  # both halves are brushed and cured
        self.assertEqual((r["lo"], r["hi"]), (2 * (9 + 168), 2 * (76 + 168)))

    def test_missing_and_mother(self):
        r = made(data=data_with(latex__recoat=None))["latex"]["estimate"]["ready"]
        self.assertEqual((r["complete"], r["text"]), (False, "at least 7 days"))
        self.assertIsNone(made()["plaster_piece"]["estimate"]["ready"]["text"])
        d = data_with(urethane_brush__recoat="1 hour", paste__cure="2 hours")
        self.assertEqual(made(data=d)["urethane_brush"]["estimate"]["mothers"]["paste"]["ready"], "21 to 23 hours")  # 3 to 5 waits, 16 h, 2 h
        self.assertEqual(made()["urethane_pour"]["estimate"]["ready"]["text"], "16 to 24 hours")

    def test_the_built_in_times(self):
        for group in ("materials", "mothers"):
            for k, mat in DATA[group].items():
                for f in ("recoat", "cure"):
                    if f in mat["facts"]:
                        # drying a plaster piece mold has no maker's time: its set time must not stand in for it
                        self.assertEqual(E.hours(mat["facts"][f]) is None, k == "plaster_piece", (k, f))
        ready = {k: x["estimate"]["ready"] for k, x in made().items()}
        self.assertEqual({k for k, r in ready.items() if not r["complete"]}, {"plaster_piece"})
        self.assertEqual(made()["latex"]["estimate"]["mothers"]["bandage"]["ready_complete"], True)
        self.assertEqual(made(inputs={"casting": "resin", "casts": 100})["silicone_pour"]["estimate"]["cost"]["life"]["casts"], [50, 300])

    def test_wording(self):
        for a, want in (((0.5, 0.75), "30 to 45 minutes"), ((1, 1), "60 minutes"), ((16, 16), "16 hours"), ((40, 47), "40 to 47 hours"), ((24, 168), "1 to 7 days"), ((9, 76), "9 hours to 3.2 days"), ((0.5, 4), "30 minutes to 4 hours"), ((168, 168, True), "at least 7 days")):
            self.assertEqual(E.span_text(*a), want)

    def test_glass_fiber_on_the_build_sheet(self):
        a = advisor.advise(shape())
        ctx = {"name": "Gnome", "plain_kind": "block", "plain_steps": []}
        x = next(x for x in a["methods"] if x["id"] == "urethane_brush")
        sheets = sheet.make(a, "urethane_brush", DATA, ctx)["sheets"]
        self.assertEqual(len(sheets), len(x["mothers"]))
        for s in sheets:
            rows = [q for q in s["materials"] if q["what"] == "Glass fiber"]
            self.assertEqual(len(rows), 1 if s["mother"]["id"] == "plaster" else 0, s["mother"]["id"])

    def test_on_the_build_sheet(self):
        d = data_with(latex__recoat="1 to 4 hours")
        a = advisor.advise(shape(), None, d)
        ctx = {"name": "Gnome", "plain_kind": "block", "plain_steps": ["Pour the rubber."]}
        row = lambda s: next(q for q in s["times"] if q["k"] == "Mold ready to use")  # noqa: E731
        self.assertEqual(row(sheet.make(a, "latex", d, ctx)["sheets"][0])["v"], "7.4 to 10 days")
        self.assertEqual(row(sheet.make(a, "latex", data_with(latex__recoat=None), ctx)["sheets"][0])["v"], "At least 7 days, incomplete")
        piece = sheet.make(a, "plaster_piece", d, ctx)["sheets"][0]
        self.assertIsNone(row(piece)["v"])
        self.assertEqual(next(q for q in piece["times"] if q["k"] == "Set and dry")["v"], "Sets in 14 to 24 minutes, then dry to a constant weight (the maker gives no time)")


class Engine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.home, "Documents"))
        os.environ["HOME"] = os.environ["USERPROFILE"] = cls.home
        import mold_shell as ms
        import server
        import shapes
        cls.sv = server
        shapes.clear()
        path = os.path.join(cls.home, "m.stl")
        ms._write_stl(path, *ms._world_tris(shapes.mushroom(0.6)))
        with open(path, "rb") as f:
            cls.stl = f.read()

    def test_own_prices_survive_an_update(self):
        sv = self.sv
        sv.mold_prices({"set": {"key": "latex", "product": "Mine", "amount": "1", "unit": "gal", "price": "55"}})
        self.assertFalse(sv._prices_file().startswith(os.path.dirname(HERE)))  # outside the app's folder
        old = E.PRICE_FILE
        self.addCleanup(setattr, E, "PRICE_FILE", old)
        E.PRICE_FILE = os.path.join(self.home, "new.json")  # an update brings its own prices
        with open(E.PRICE_FILE, "w") as f:
            json.dump({"currency": "USD", "prices": {"latex": [can(3.6, 999)], "filament": [can(1, 20)]}}, f)
        row = lambda k: next(p for p in sv.mold_prices()["prices"] if p["key"] == k)  # noqa: E731
        self.assertEqual((row("latex")["own"]["price"], row("latex")["built_in"][0]["price"], row("filament")["own"]), (55, 999, None))
        self.assertEqual(E.load_prices(sv._own_prices())["latex"][0]["price"], 55)
        sv.mold_prices({"reset": "latex"})
        self.assertEqual(E.load_prices(sv._own_prices())["latex"][0]["price"], 999)
        for bad in ({"key": "gold"}, {"key": "latex", "amount": 0, "unit": "lb", "price": 3}):
            with self.assertRaises(RuntimeError):
                sv.mold_prices({"set": bad})

    def test_a_built_box_is_used_until_the_model_changes(self):
        sv, spec = self.sv, {"method": "urethane_pour", "kind": "halves"}
        sv.job_load(self.stl, "Box.stl")
        note = lambda: next(m for m in sv.job_advise({})["methods"] if m["id"] == "urethane_pour")["estimate"]["cost"]["lines"][1]["note"]  # noqa: E731
        self.assertIn("before it is built", note())
        sv.job_box_build(spec, sv.load_settings())
        self.assertEqual(note(), "As built")
        sv.job_prep("scale", 1.1)
        self.assertIn("before it is built", note())

    def test_a_built_shell_is_used_until_its_settings_change(self):
        from test_sheet import specs
        sv, a = self.sv, specs()
        sv.job_load(self.stl, "Shell.stl")
        def line():
            x = next(m for m in sv.job_advise({})["methods"] if m["id"] == "latex")
            c = estimate_for(sv, x)
            return c["lines"][1]
        guess = line()
        sv.job_build(a["cuts"], sv.load_settings(), a["pieces"], a["frame"])
        got = line()
        self.assertEqual(got["note"], "As built")
        self.assertAlmostEqual(guess["kg"] / got["kg"], 1, delta=0.35)
        sv.save_settings(dict(sv.load_settings(), wall_mm=9))
        self.assertIn("before it is built", line()["note"])
        sv.save_settings(dict(sv.load_settings(), wall_mm=sv.DEFAULT_SETTINGS["wall_mm"]))


def estimate_for(sv, x):
    """The cost with the printed mother mold, whichever is recommended."""
    mo = next(m for m in x["mothers"] if m["id"] == "printed")
    latex, s, data = sv._latex(), sv.load_settings(), sv._advisor_data()
    return E.cost(x, mo, sv._measured(latex), advisor.DEFAULTS, data, {}, s, sv._printed_now(latex, s, data).get(x["id"]))


if __name__ == "__main__":
    names = [n for n in sys.argv[1:] if n in ("Prices", "Cost", "Time", "Engine")] or (["Prices", "Cost", "Time", "Engine"] if bpy else ["Prices", "Cost", "Time"])
    ok = unittest.main(argv=[sys.argv[0]] + names, exit=False, verbosity=1).result.wasSuccessful()
    sys.stdout.flush()
    os._exit(0 if ok else 1)
