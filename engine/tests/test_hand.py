"""Tests for mother molds laid up by hand, on made-up originals: closed solids,
pieces that don't go through each other or the skin and come off along their
pull, shims that follow the skin without cutting into it and come away before
the next piece is laid, keys and bolt holes on both sides of a seam, a piece
that catches named and never built, and the same counts everywhere.

    python engine/tests/test_hand.py [Simple|Quarters|Level|Leaning|Overhang|TwoPiece|Flap|Printer|Choices|Save|Sheets ...]
(the groups don't depend on each other, so they can run side by side)
"""
import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
import itertools
import json
import math
import os
import re
import shutil
import sys
import tempfile
import unittest

import numpy as np
from mathutils import Vector

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import advisor  # noqa: E402
import estimate  # noqa: E402
import handlaid as hl  # noqa: E402
import mold_shell as ms  # noqa: E402
import moldbox  # noqa: E402
import plaster as pl  # noqa: E402
import server  # noqa: E402
import shapes  # noqa: E402
import sheet  # noqa: E402
import skin  # noqa: E402
from test_moldbox import peg, shared, solid_of, tree, vase  # noqa: E402
from test_plaster import capped, halves, quarters  # noqa: E402

DATA = advisor.load_data()
SET = dict(server.DEFAULT_SETTINGS)
SKIN = {"model": "original", "material": "latex", "thickness_mm": 3.2, "clearance_mm": 0.5}


def wide():  # a post with room between its flanges
    return solid_of("wide", ("c", 0, 0, 0, 60, 45, 45))


def tidy_names():
    server.STATE.update(skin_made=None, two_outer=None, gaps_found=None, hand_seen={}, two_seen={})


class _Hand(unittest.TestCase):
    def make(self, make, pieces, mother="fiberglass", two=None, cards=(), choice=SKIN, settings=None):
        shapes.clear()
        tidy_names()
        o = make()
        o["skin"] = json.dumps(choice)
        was = ms._world_tris(o)[0].copy()
        s = dict(SET, **(settings or {}))
        R = server._hand_round(o, two, list(cards), s)
        self.plates = [q["obj"] if isinstance(q, dict) else q for q in (R["two"] or {}).get("plates", [])]
        self.skin = R["outer"]
        self.P = P = server._hand_plan(R, mother, pieces, s)
        shims, looks, rep = hl.build(self.skin, P, self.plates)
        self.assertTrue((ms._world_tris(o)[0] == was).all())  # the model itself is left alone
        self.rep, self.shims, self.shells = rep, shims, [q for q in looks if q["kind"] == "hand"]
        self.catch = [q for q in looks if q["kind"] == "catch"]
        self.assertEqual(rep["open_parts"], [])
        for q in shims + self.shells:
            self.assertEqual(ms._welded_open_edges(q["obj"].data), 0, q["name"])
            self.assertEqual(len(ms._split_loose(moldbox._copy(q["obj"], "t_bits"))), 1, (q["name"], "is in bits"))
        return P

    def clear(self, a, b, move=(0, 0, 0), most=2.0):
        v = shared(a, b, move)
        self.assertLess(v, most, (a.name, b.name, [round(float(x), 1) for x in move]))

    def standing(self, i):
        """The pieces laid when the shims of stage i stand, and those shims."""
        k = self.P["lay"][i]
        done = set(self.P["lay"][: i + 1])
        return [q["obj"] for q in self.shells if q["piece"] in done], [q for q in self.shims if q["earlier"] == k]

    def check(self, soft=6.0):
        """What every mother mold that is ready has to live up to. soft: how much of a piece may rub along the skin, mm³."""
        P, rep = self.P, self.rep
        self.assertTrue(hl.ready(P, rep), hl.faults(P, rep))
        self.assertFalse(self.catch)
        t, sk = P["t"], tree(self.skin)
        for a, b in itertools.combinations(self.shells, 2):
            self.clear(a["obj"], b["obj"])
        for q in self.shells:
            self.clear(q["obj"], self.skin)
        # as thick as said: from the skin straight out, away from the flanges and the base
        solids = [tree(q["obj"]) for q in self.shells]
        co, tris = ms._world_tris(self.skin)
        cen, nrm, _ = ms._tri_data(co, tris)
        rng, seen = np.random.default_rng(3), 0
        for i in rng.permutation(len(cen))[:900]:
            c, n = cen[i], nrm[i]
            o = c + n * (t + 1.2)
            if c[2] < P["z0"] + 1 or any(min(abs(float((x - np.array(f["M"].F.translation)) @ f["n"])) for x in (c, o)) < t + 1 for f in P["faces"]) or \
                    any(np.linalg.norm(o - np.array(k["at"])) < k["r"] + 2.5 * t + 6 for k in P["keys"]) or sk.find_nearest(Vector(o))[3] < t + 1.1 or sk.ray_cast(Vector(c + n * 0.1), Vector(n), 4 * t)[0] is not None:
                continue
            self.assertTrue(any(pl._inside(s, c + n * 0.5 * t) for s in solids), c)
            self.assertFalse(any(pl._inside(s, o) for s in solids), c)
            seen += 1
        self.assertGreater(seen, 20)
        # one after another off the skin, past the pieces still there
        leaves = {k: i for i, k in enumerate(P["off"])}
        for q in self.shells:
            for far in (0.5, 3, 12, 60):
                self.clear(q["obj"], self.skin, np.array(q["pull"]) * far, soft)
                for o in self.shells:
                    if o["piece"] != q["piece"] and leaves[o["piece"]] > leaves[q["piece"]]:
                        self.clear(q["obj"], o["obj"], np.array(q["pull"]) * far, 6.0)
        self.shims_right()

    def shims_right(self):
        P, sk = self.P, tree(self.skin)
        for i in range(len(P["lay"])):
            laid, stand = self.standing(i)
            for a, b in itertools.combinations(stand, 2):
                self.clear(a["obj"], b["obj"])
            for q in stand:
                for o in laid + [self.skin] + (self.plates if i == 0 else []):
                    self.clear(q["obj"], o)
                co = ms._world_tris(q["obj"])[0]
                self.assertGreaterEqual(min(sk.find_nearest(Vector(p))[3] for p in co), P["gap"] - 0.15, q["name"])  # it stands off the skin
                self.assertGreaterEqual(co[:, 2].min(), P["z0"] - 1e-3)
                a, d = np.array(q["way"][0]), pl._unit(q["way"][1])  # off the keys, then away
                for f in (0.25, 0.6, 1.0):
                    for o in laid + [self.skin]:
                        self.clear(q["obj"], o, a * f, 6.0)
                for f in (3, 12, 50):
                    for o in laid + [self.skin]:
                        self.clear(q["obj"], o, a + d * f, 6.0)
        # they follow the skin: every spot along the seam that is not left for clay has shim behind it
        trees = [(q, tree(q["obj"])) for q in self.shims]
        for f in P["faces"]:
            M = f["M"]
            who = (M.up == f["earlier"]) & (M.down == f["later"]) & ~f["drop"] & (M.d > P["gap"] + 0.6) & (M.skin < P["reach"] - 1.5) & (M.Y > M.y0 + 0.5)
            who = moldbox._spread(~moldbox._spread(~who, 2), 1)
            pts = M.pts[who] + f["n"] * P["shim"] / 2
            pts = pts[:: max(1, len(pts) // 400)]
            own = [t for q, t in trees if (q["earlier"], q["later"]) == (f["earlier"], f["later"])]
            got = np.mean([any(pl._inside(t, p) for t in own) for p in pts])
            self.assertGreater(got, 0.97, (f["earlier"], f["later"]))
        # keys and bolts, on both sides of the seam and on the shim between
        inside = lambda qs, p: any(pl._inside(tree(q["obj"]), p) for q in qs)  # noqa: E731
        side = lambda k: [q for q in self.shells if q["piece"] == k]  # noqa: E731
        for k in P["keys"]:
            n, h = np.array(k["n"]), pl.KEY_DEEP * k["r"]
            tip = np.array(k["at"]) - n * h * 0.7
            tip = tip - np.array(k["lean"]) * h * 0.7 if k["kind"] == "cone" else tip + np.array(k["along"]) * k["r"] * 1.5
            self.assertTrue(inside(side(k["male"]), tip))
            self.assertFalse(inside(side(k["female"]), tip))
            self.assertTrue(inside([q for q in self.shims if q["later"] == k["male"]], tip))
            if k["kind"] == "cone":  # the shell goes over the key at its full thickness
                self.assertTrue(inside(side(k["female"]), np.array(k["at"]) - (n + np.array(k["lean"])) * (h + 0.5) - n * 0.3))
        for b in P["bolts"]:
            at, n = np.array(b["at"]), np.array(b["n"])
            self.assertFalse(inside(self.shells, at + n * P["t"] / 2) or inside(self.shells, at - n * P["t"] / 2))
            for s in (1, -1):  # flange all round the hole, both sides
                u = pl._unit(np.cross(n, (0.3, 0.5, 0.8)))
                self.assertTrue(inside(self.shells, at + n * s * P["t"] / 2 + u * (P["L"]["hand_hole_mm"] / 2 + 1)))
            self.assertTrue(inside([q for q in self.shims if q["later"] == b["male"]], at - n * hl.POINT_H * 0.6))
        self.assertEqual(self.rep["held"], [])
        self.agree()

    def agree(self):
        """The numbers, the solids and the order of work all say the same."""
        P, rep, d = self.P, self.rep, hl.info(self.P, self.rep)
        self.assertEqual((d["pieces"], len(d["shims"])), (len(self.shells), len(self.shims)))
        self.assertEqual((d["keys"], d["bolts"]), (len(P["keys"]), len(P["bolts"])))
        self.assertEqual(sorted(n for q in d["stages"] for n in q["pieces"]), [q["number"] for q in self.shells])
        self.assertEqual(sorted(s for q in d["stages"] for s in q["shims"]), sorted(q["label"] for q in self.shims))
        self.assertEqual(sum(q["bolts"] for q in d["stages"]), d["bolts"])
        text = " ".join(d["steps"])
        self.assertNotRegex(text, "[—–{}]")
        if d["shims"]:
            named = set()
            for a, b in re.findall(r"Stand shims? (?:(\d+) to (\d+)|[\d, and]+)", text):
                named |= set(range(int(a), int(b) + 1)) if a else set()
            for m in re.findall(r"Stand shims? ([\d, and]+?) on", text):
                named |= {int(x) for x in re.findall(r"\d+", m)}
            self.assertEqual(named, {int(q["label"].split()[1]) for q in self.shims})
            if d["bolts"]:
                self.assertIn(moldbox._count(d["bolts"], "bolt"), text)


class Simple(_Hand):
    def test_two_halves_in_every_material(self):
        for mother in hl.MOTHERS:
            with self.subTest(mother=mother):
                self.make(wide, halves(), mother)
                self.check()
                self.assertEqual(len(self.shells), 2)
                self.assertGreaterEqual(len(self.P["keys"]), 2)
                self.assertGreaterEqual(len(self.P["bolts"]), 2)

    def test_one_piece_needs_no_shims(self):
        self.make(peg, [])
        self.assertTrue(hl.ready(self.P, self.rep))
        self.assertEqual((len(self.shells), len(self.shims)), (1, 0))
        self.agree()

    def test_round_a_finished_skin(self):
        self.make(wide, halves(), choice={"model": "finished"})
        self.check()
        self.assertAlmostEqual(self.P["gap"], DATA["limits"]["hand_gap_mm"]["value"])  # as scanned: nothing to come out thicker


class Quarters(_Hand):
    def test_quarters(self):
        self.make(wide, quarters(), "paste")
        self.check()
        self.assertEqual(len(self.shells), 4)


class Level(_Hand):
    def test_a_cap_over_two_halves(self):
        for first in (True, False):
            with self.subTest(cap_off_first=first):
                self.make(wide, capped(45, first), "paste")
                self.check()
                self.assertEqual(self.P["lay"][-1 if first else 0], 0)  # the last one off is laid first


class Leaning(_Hand):
    def test_a_leaning_cut(self):
        a = math.radians(20)
        self.make(peg, halves((math.cos(a), 0, math.sin(a)), (0, 0, 30)), "fiberglass")
        self.assertEqual(self.catch == [], hl.ready(self.P, self.rep))
        self.shims_right()


class Overhang(_Hand):
    def test_a_cut_through_an_overhang_frees_it(self):
        self.make(vase, halves(), "paste")
        self.check()

    def test_a_piece_that_catches_is_named(self):
        self.make(shapes.mushroom, capped(60, True), "fiberglass")  # the cap goes down past the brim: it has to come up through it
        self.assertFalse(hl.ready(self.P, self.rep))
        d = hl.info(self.P, self.rep)
        self.assertFalse(d["ready"])
        self.assertRegex(d["stop"][0], r"^Piece \d catches on the skin by \d+\.\d mm")
        self.assertTrue(self.catch)
        self.assertIn("rigid", d["stop"][-1])
        self.agree()

    def test_a_figure_with_arms(self):
        self.make(shapes.figure, halves((0, 1, 0)), "plaster")
        self.shims_right()
        self.assertEqual(bool(self.catch), any(q["catch"] for q in self.P["pieces"]))


class TwoPiece(_Hand):
    def test_shims_stand_round_the_printed_flange(self):
        rubber = {"model": "original", "material": "urethane_brush", "thickness_mm": 6.0, "clearance_mm": 0.5}
        for n in ((1, 0, 0), (-1, 0, 0)):
            with self.subTest(normal=n):
                self.make(wide, halves(), "paste", two={"point": [0, 0, 0], "normal": list(n)}, choice=rubber)
                self.assertTrue(self.plates)
                self.check()
                first = self.P["lay"][0]
                self.assertGreater(float(np.array(self.P["pieces"][first]["pull"]) @ np.array(self.P["two"]["normal"])), 0.9)  # the half brushed first
                text = hl.steps(self.P, self.rep)
                self.assertEqual(text.count(hl.SECOND), 1)
                self.assertLess(text.index(hl.SECOND), next(i for i, t in enumerate(text) if f"Lay up piece {self.P['lay'][1] + 1}" in t))


class Flap(_Hand):
    def test_a_flap_along_the_seam(self):
        card = {"point": [0, -20, 30], "out": [0, -1, 0], "top": 72.0}
        self.make(peg, halves(), "paste", cards=[card], settings={"seam_w_mm": 25.0})
        self.assertLess(ms._world_tris(self.skin)[0][:, 1].min(), -45)  # the flap is on the skin
        self.check()

    def test_a_flap_across_the_pull_is_caught(self):
        card = {"point": [14, -14, 30], "out": [1, -1, 0], "top": 72.0}
        self.make(peg, halves(), "paste", cards=[card], settings={"seam_w_mm": 25.0})
        self.check()  # one leaves the piece a way off, along the flap, and says so
        self.assertRegex(" ".join(self.rep["notes"]), r"comes off \d+° from its arrow")
        self.make(vase, halves(), "paste", cards=[card, {"point": [14, 14, 30], "out": [1, 1, 0], "top": 72.0}], settings={"seam_w_mm": 25.0})
        self.assertFalse(hl.ready(self.P, self.rep))  # two leave none, where the piece cannot be lifted off either


class Printer(_Hand):
    def test_shims_fit_a_small_printer(self):
        bed = {"bed_mm": 130, "bed_d_mm": 130, "bed_h_mm": 130}
        self.make(shapes.dome, halves(), "fiberglass", settings=bed)
        self.shims_right()
        self.assertGreater(len(self.shims), 2)
        for q in self.shims:
            flat = ms._world_tris(q["obj"])[0] @ moldbox.lay_down(q).T
            self.assertLessEqual(np.ptp(flat, axis=0).max(), 130)
            back = np.abs(flat[:, 2] - flat[:, 2].min()) < 0.02
            self.assertGreater(back.sum(), 10)  # it lies on its flat back, keys up
            self.assertAlmostEqual(np.ptp(flat[:, 2]), self.P["shim"] + max([pl.KEY_DEEP * k["r"] for k in self.P["keys"]] + [hl.POINT_H]), delta=max(pl.KEY_DEEP * k["r"] for k in self.P["keys"]))


class Choices(unittest.TestCase):
    def test_thickness_is_never_invented(self):
        t, why = hl.thickness("paste", DATA)
        self.assertEqual(t, 9.5)
        self.assertIn("data sheet", why)
        for k, lim in (("bandage", "bandage_shell_mm"), ("plaster", "plaster_shell_mm")):
            t, why = hl.thickness(k, DATA)
            self.assertEqual(t, DATA["limits"][lim]["value"])
            self.assertIn("judgment", why)
            self.assertIn("under Limits", why)
        t, why = hl.thickness("fiberglass", DATA)
        self.assertAlmostEqual(t, DATA["limits"]["fiberglass_layers"]["value"] * DATA["mothers"]["fiberglass"]["facts"]["layer_mm"]["value"])
        self.assertIn("under Limits", why)

    def test_the_person_sets_it(self):
        d = json.loads(json.dumps(DATA))
        d["limits"]["bandage_shell_mm"]["value"] = 9
        self.assertEqual(hl.thickness("bandage", d)[0], 9)

    def test_every_default_is_marked_as_judgment(self):
        own = [v for k, v in DATA["limits"].items() if k.startswith(("hand_", "bandage_shell"))]
        self.assertGreaterEqual(len(own), 8)
        for v in own:
            self.assertEqual(v["basis"], "judgment")
            self.assertTrue(v["min"] <= v["value"] <= v["max"])

    def test_a_flange_too_narrow_says_so(self):
        shapes.clear()
        d = json.loads(json.dumps(DATA))
        d["limits"]["hand_flange_mm"]["value"] = 22
        with self.assertRaisesRegex(hl.Trouble, "too narrow"):
            hl.plan(peg(), {"mother": "plaster", "pieces": halves()}, d)
        with self.assertRaises(hl.Trouble):
            hl.check({"mother": "printed"}, DATA)


class Save(unittest.TestCase):
    """Through the engine: shown, saved, sent to a sheet, and out of date when something changes."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.was = server.SETTINGS_FILE, server.OUT_ROOT
        server.OUT_ROOT = server.STATE["folder"] = self.dir
        server.SETTINGS_FILE = os.path.join(self.dir, "settings.json")
        shapes.clear()
        tidy_names()
        o = peg()
        o.name = "LATEX"
        o["skin"] = json.dumps(SKIN)
        server.STATE.update(latex=o.name, name="peg")
        self.hand = {"mother": "paste", "pieces": halves(), "two_piece": None, "seam_cards": []}

    def tearDown(self):
        server.SETTINGS_FILE, server.OUT_ROOT = self.was
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_shown_and_saved_are_the_same(self):
        before = set(bpy.data.objects.keys())
        a = server.job_hand_preview(self.hand)
        self.assertEqual(set(bpy.data.objects.keys()), before)  # nothing left behind
        self.assertEqual(len([p for p in a["previews"] if p["kind"] == "shim"]), len(a["shims"]))
        self.assertEqual(len([p for p in a["previews"] if p["kind"] == "hand"]), a["pieces"])
        with open(os.path.join(self.dir, "peg - flange.3mf"), "w") as f:
            f.write("the flange stays")
        r = server.job_hand_save(self.hand)
        self.assertEqual(r["info"]["shims"], a["shims"])
        self.assertEqual({k: r["info"][k] for k in ("pieces", "keys", "bolts", "stages")}, {k: a[k] for k in ("pieces", "keys", "bolts", "stages")})
        there = sorted(f for f in os.listdir(self.dir) if server.SHIM_FILES in f)
        self.assertEqual(there, sorted(r["files"]))
        self.assertEqual(len(r["files"]), 1 + len(a["shims"]))
        self.assertTrue(os.path.isfile(os.path.join(self.dir, "peg - flange.3mf")))
        self.assertFalse(any(server._shell_file(f) for f in there))  # a shell build leaves them
        self.assertEqual(len(server._print_parts(self.dir, server.SHIM_PARTS)), len(a["shims"]))
        b = server._built(self.dir)["hand"]
        self.assertEqual(b["parts"], a["shims"])
        now = lambda h: sheet.standing(b, server._hand_inputs(server._latex(), h, server.load_settings()))["state"]  # noqa: E731
        self.assertEqual(now(self.hand), "current")
        self.assertEqual(now(dict(self.hand, mother="plaster")), "old")
        self.assertEqual(now(dict(self.hand, pieces=halves((0, 1, 0)))), "old")

    def test_one_that_catches_is_never_saved(self):
        ms._remove("LATEX")
        o = shapes.mushroom()
        o.name = "LATEX"
        o["skin"] = json.dumps(SKIN)
        with self.assertRaisesRegex(RuntimeError, "Not ready"):
            server.job_hand_save(dict(self.hand, pieces=capped(60, True)))
        self.assertFalse([f for f in os.listdir(self.dir) if server.SHIM_FILES in f])

    def test_the_cost_goes_by_the_shell_and_its_shims(self):
        def latex():
            a = server.job_advise({"casting": "concrete", "casts": 10, "original": "unknown"})
            x = next(m for m in a["methods"] if m["id"] == "latex")
            return x, a, {k: v["used"] for k, v in x["estimate"]["mothers"].items()}
        before = latex()[2]
        i = server.job_hand_preview(self.hand)
        x, a, after = latex()
        self.assertEqual({k for k in after if after[k] != before[k]}, {"paste"})  # only the one that was worked out
        data, s = server._advisor_data(), server.load_settings()
        L, mo = {k: float(v["value"]) for k, v in data["limits"].items()}, next(m for m in x["mothers"] if m["id"] == "paste")
        size = dict(i["printed"], shell_mm3=i["shell_mm3"])
        lines = {q["what"]: q for q in estimate.cost(x, mo, a["measures"], a["inputs"], data, estimate.load_prices(), s, True, {"hand": {"paste": size}})["lines"]}
        waste = 1 + L["waste_pct"] / 100
        self.assertAlmostEqual(lines["Mother mold"]["kg"], i["shell_mm3"] / 1e6 * waste, places=6)  # Plasti-Paste II: 1.0 g/cc
        self.assertAlmostEqual(lines["Printed shims"]["kg"], estimate.filament_kg(size["mm3"], size["mm2"], float(s["shell_infill_pct"]), 1.24) * waste, places=6)
        self.assertNotIn("Printed shims", {q["what"] for q in estimate.cost(x, mo, a["measures"], a["inputs"], data, estimate.load_prices(), s, True)["lines"]})
        # back to the first guess when the skin changes
        server._latex()["skin"] = json.dumps(dict(SKIN, thickness_mm=4.0))
        self.assertEqual(latex()[2]["paste"], before["paste"])

    def test_the_sheet_counts_the_same(self):
        r = server.job_hand_save(self.hand)
        v = {"method": "latex", "scan": "peg", "inputs": None, "seam_cards": [], "shell": {"cuts": [{"point": [0, 0, 0], "normal": [1, 0, 0]}], "pieces": halves(), "frame": None, "insert": None, "two_piece": None}}
        d = server.SHEETS[server.job_sheet(v)["id"]]
        s = next(q for q in d["sheets"] if q["mother"]["id"] == "paste")
        n, k, b = len(r["info"]["shims"]), r["info"]["keys"], r["info"]["bolts"]
        facts = {q["k"]: q["v"] for q in s["facts"]}
        self.assertEqual(facts["Mother mold"], f"Troweled plastic, {r['info']['pieces']} pieces")
        self.assertEqual(facts["Shims"], f"{sheet._n(n, 'printed shim')}, {k} keys, {b} bolts")
        self.assertEqual(s["parts"]["list"], r["info"]["shims"])
        self.assertEqual(s["parts"]["standing"]["state"], "current")
        text = " ".join(q["text"] for q in s["steps"])
        self.assertIn(f"Print the {sheet._n(n, 'shim')}.", text)
        self.assertIn(f"{b} bolts", " ".join(a["v"] for q in s["materials"] if q["what"] == "Mother mold hardware" for a in q["amount"]))
        for t in r["info"]["steps"]:
            self.assertIn(t, text)
        other = next(q for q in d["sheets"] if q["mother"]["id"] == "plaster")  # not shown, so not counted
        self.assertIn("preview the pieces", {q["k"]: q["v"] for q in other["facts"]}["Mother mold"])
        self.assertIn("Not counted yet", other["parts"]["none"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
