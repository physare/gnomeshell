"""The mother mold in the advice: judged on what it lies against, and by the
pieces that truly hook behind the model.

    blender -b --factory-startup --python engine/tests/test_hooks.py
or, with the bpy package installed:  python engine/tests/test_hooks.py [Measured|SameNumber|Rated ...]
(the groups don't depend on each other, so they can run side by side)
"""
import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
import copy
import functools
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import advisor  # noqa: E402
import bend  # noqa: E402
import flange  # noqa: E402
import measure  # noqa: E402
import mold_shell as ms  # noqa: E402
import room  # noqa: E402
import shapes  # noqa: E402
import skin  # noqa: E402
import test_room  # noqa: E402

DONE = {}


def measured(name, d=0.0):
    """(what measure says, the model or the outside of its planned skin)"""
    shapes.clear()
    o = {**shapes.ALL, **shapes.POSED}[name]()
    outer = skin.make(o, d)[0] if d else None
    if (name, d) not in DONE:
        DONE[name, d] = json.loads(json.dumps(measure.measure(o, outer=outer)))  # proof it can be saved
    return copy.deepcopy(DONE[name, d]), outer or o


def ranks(m, **inputs):
    return {x["id"]: x for x in advisor.advise(m, inputs)["methods"]}


class Measured(unittest.TestCase):
    def test_a_finished_skin_is_its_own_surface(self):
        m, _ = measured("figure")
        self.assertEqual(m["mother"]["cuts"], m["cuts"])
        self.assertEqual(m["mother"]["hooks"], m["hooks"])
        self.assertFalse(m["mother"]["on_skin"])

    def test_the_rubber_goes_by_the_original_and_the_shell_by_the_skin(self):
        bare, _ = measured("figure")
        m, outer = measured("figure", 4.5)
        same = {k: v for k, v in m.items() if k not in ("mother", "places", "hooks")}
        self.assertEqual(same, {k: v for k, v in bare.items() if k in same})  # a planned skin changes nothing about the original
        self.assertTrue(m["mother"]["on_skin"])
        C = ms.Catching(*ms._world_tris(outer))
        for k, left in m["mother"]["cuts"]:
            self.assertAlmostEqual(measure._left(C, [q["hs"] for q in m["places"]["mother"]["overhang"][str(k)]])[0], left, delta=0.011)

    def test_what_hooks_is_what_the_cuts_tab_would_say(self):
        m, o = measured("player")
        for k, hooks in m["mother"]["hooks"].items():
            held = ms.held_pieces(o, m["places"]["mother"]["overhang"][k])
            self.assertEqual({i + 1: h["depth_mm"] for i, h in enumerate(held) if h}, {h["piece"]: h["depth_mm"] for h in hooks})
            self.assertTrue(hooks)

    def test_the_cuts_of_the_original_are_tried_when_the_skins_own_hook(self):
        m, outer = measured("relief", 2.5)
        n, left, hooks, at = advisor._shell(m, {k: v["value"] for k, v in advisor.load_data()["limits"].items()})
        self.assertEqual(hooks, [])
        self.assertEqual(ms.held_pieces(outer, m["places"]["mother"]["overhang"][str(n)]), [None] * n)
        self.assertIsNone(m["mother"]["two"])  # it lifts straight off, so no skin of it comes in halves

    def test_the_cut_that_is_said_to_free_a_piece_does(self):
        m, o = measured("figure")
        k = str(m["mother"]["cuts"][-1][0])
        hooks, cuts = m["mother"]["hooks"][k], m["places"]["mother"]["freed"][k]
        self.assertTrue(hooks and all(h["freed"] for h in hooks))
        self.assertEqual(len(cuts), int(k) - 1 + len(hooks))
        parts = measure._left(ms.Catching(*ms._world_tris(o)), [measure._sides(p, cuts) for p in measure._names(cuts)])[1]
        self.assertEqual(ms.held_pieces(o, parts), [None] * len(parts))

    def test_the_filling_is_the_builds_own(self):
        m, o = measured("player")
        k, *rest = [k for k, hooks in m["mother"]["hooks"].items() if hooks and "fill_mm3" in hooks[0]]
        self.assertEqual(rest, [])  # only worked out for the split that is used
        parts = m["places"]["mother"]["overhang"][k]
        made, info = room.clear(o, parts)
        self.assertEqual([(h["piece"], h["fill_mm3"], h["left_mm"]) for h in m["mother"]["hooks"][k]],
                         [(q["piece"], q["fill_mm3"], q["left"]["depth_mm"] if q["left"] else 0) for q in info])
        self.assertEqual([bool(h) for h in ms.held_pieces(made, parts)], [any(q["piece"] == i and q["left"] for q in info) for i in range(1, len(parts) + 1)])

    def test_an_arrow_is_turned_before_anything_else(self):
        o = test_room.hook()
        s = {"draft_deg": 2.0}
        C, kept = ms.Catching(*ms._world_tris(o)), {}
        spec = {"hs": [([15.0, 0.0, 0.0], [1.0, 0.0, 0.0])], "pull": [1.0, 0.0, 0.0]}
        held, parts, _ = measure._held(o, C, [spec], 5.0, s, kept)
        self.assertEqual(held, [None])
        self.assertTrue(parts[0]["turned"])
        self.assertEqual(ms.held_pieces(o, parts), [None])


class SameNumber(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_cuts_tab_on_the_planned_skin(self):
        """The same percentage, and the same number on each piece, as the Cuts tab shows for the suggested cuts."""
        for name in ("figure", "player"):
            m, outer = measured(name, 2.5)
            co, tris = ms._world_tris(outer)
            P = m["places"]["mother"]
            with tempfile.TemporaryDirectory() as d:
                np.asarray(co)[tris].astype("<f4").tofile(os.path.join(d, "model.f32"))
                with open(os.path.join(d, "places.json"), "w") as f:
                    json.dump({"cuts": P["cuts"], "overhang": P["overhang"], "draft_deg": 2.0}, f)
                r = subprocess.run(["node", os.path.join(HERE, "overhang_on_screen.mjs"), d], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            got, C = json.loads(r.stdout), ms.Catching(co, tris)
            for k, left in m["mother"]["cuts"]:
                self.assertAlmostEqual(left, got["out"][str(k)][0], delta=0.05, msg=(name, k))
                mine = [float(C.area[ms.cells_mask(C.cen, [q["hs"]])].sum()) for q in P["overhang"][str(k)]]
                np.testing.assert_allclose(mine, got["sizes"][str(k)], rtol=0.01, atol=5, err_msg=name)


BENT = {}


@functools.lru_cache(None)
def edges_on(name, d=3.2, clear=0.5):
    """(measure.mother for a skin in two halves, its places, the skin, the skin with its rubber edges)"""
    o = {**shapes.ALL, **shapes.POSED}[name]()
    data = advisor.load_data()
    lim = {k: v["value"] for k, v in data["limits"].items()}
    outer, up, rim = skin.make(o, d + clear)[0], measure._upright(o), []

    def edged(cut):
        B = bend.find(*ms._world_tris(o), cut["point"], cut["normal"], [], lim, 30.0, (12.0, 80.0))
        B = B if B.report["worth"] else None
        P = flange.plan(o, cut, d, clear, data, {"flange_w_mm": 30.0, "flange_t_mm": 3.0, "flange_gap_mm": 0.2, "draft_deg": 2.0}, bend=B)
        rim.extend(flange.join(outer, P, f"t_edged_{k}") for k in range(2))
        BENT[name] = B
        return rim[0], B
    m, places = measure.mother(outer, {}, lim, up, 99.0, edged=edged)
    return m, places, outer, *rim


class Edges(unittest.TestCase):
    """The rubber edges of a two-piece skin count, the same for the advisor, the Cuts tab and the build."""

    def test_the_cuts_tab_gives_the_advisors_answer(self):
        for name in ("mushroom", "figure"):
            m, places, outer, rim, _ = edges_on(name)
            n, left = m["two"]["cuts"]
            self.assertTrue(m["two"]["edges"])
            co, tris = ms._world_tris(rim)
            self.assertEqual(len(places["two"]), n - 1)
            with tempfile.TemporaryDirectory() as d:
                for f, x in (("model.f32", (co, tris)), ("bare.f32", ms._world_tris(outer))):
                    np.asarray(x[0])[x[1]].astype("<f4").tofile(os.path.join(d, f))
                with open(os.path.join(d, "places.json"), "w") as f:
                    json.dump({"cuts": {str(n): places["two"]}, "overhang": {str(n): places["two_overhang"]}, "draft_deg": 2.0, "bend": BENT[name] and BENT[name].as_dict()}, f)
                r = subprocess.run(["node", os.path.join(HERE, "overhang_on_screen.mjs"), d], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            got = json.loads(r.stdout)["out"][str(n)]
            self.assertAlmostEqual(got[0], left, delta=0.05, msg=name)
            self.assertAlmostEqual(got[1], left, delta=0.05, msg=name)
            with ms.bending(BENT[name]):
                held = ms.held_pieces(rim, places["two_overhang"], None, outer)
            self.assertEqual(BENT[name] is not None, name == "figure")  # one of them with a parting line that follows the shape
            self.assertEqual("line" in m["two"], name == "figure")
            self.assertEqual([(h["piece"], h["depth_mm"], h["behind"]) for h in m["two"]["hooks"]], [(k, h["depth_mm"], h["behind"]) for k, h in enumerate(held, 1) if h])

    def test_a_pull_back_over_the_edge_is_told_from_one_behind_the_model(self):
        m, places, outer, rim, _ = edges_on("mushroom")
        p, n = places["two"][0]["point"], np.array(places["two"][0]["normal"])
        side = np.cross(n, (0, 0, 1))
        cells = [{"hs": [(p, n.tolist())], "pull": d.tolist()} for d in (n, side - 0.3 * n)]
        held = ms.held_pieces(rim, cells, None, outer)
        self.assertIsNone(held[0])
        self.assertIn(held[1]["behind"], ("edge", "both"))
        C = ms.Catching(*ms._world_tris(rim), 2.0, ms._world_tris(outer))
        self.assertLess(C.whole, C.total)
        self.assertIn("rubber edge", advisor._hook_words([dict(held[1], piece=1, fill_mm3=1000, freed=False)], 2, True))

    def test_the_same_surface_every_time(self):
        for x, y in zip(*map(ms._world_tris, edges_on("mushroom")[3:])):
            np.testing.assert_array_equal(x, y)

    def test_without_a_flange_it_says_so_and_goes_by_the_skin(self):
        o = shapes.mushroom()
        outer = skin.make(o, 3.7)[0]

        def no(cut):
            raise RuntimeError("Too narrow.")
        m, _ = measure.mother(outer, {}, {k: v["value"] for k, v in advisor.load_data()["limits"].items()}, measure._upright(o), 99.0, edged=no)
        self.assertEqual(m["no_flange"], "Too narrow.")
        self.assertFalse(m["two"].get("edges"))


def shape(left=0.3, hooks=(), **kw):
    """Measurements of an easy medium piece, with a mother mold in 4 pieces."""
    m = {"dims": [250.0, 220.0, 350.0], "size": 350.0, "closed": True, "volume_mm3": 6e6, "area_mm2": 2.4e5, "skin_mm2": 2.2e5, "base_mm2": 2e4, "lift_pct": 20.0,
         "cuts": [[2, left + 5], [4, left]], "stretch": 1.4, "body_stretch": 1.4, "card": False, "limbs": [], "limbs_seen": True, "gaps_cm2": [], "thin_pct": 0.0,
         "thinnest": 30.0, "detail_pct": 1.0, "detail_seen": True, "air_pockets": 0, "back": None}
    rows = [dict({"piece": 1, "depth_mm": 12, "area_mm2": 900, "at": [0, 0, 0], "fill_mm3": 30000, "freed": False}, **h) for h in hooks]
    m["mother"] = {"cuts": m["cuts"], "hooks": {"2": rows, "4": rows}, "ease_mm": 2.0, "two": {"cuts": [4, left], "hooks": rows}, "on_skin": False}
    m["hooks"] = m["mother"]["hooks"]
    return dict(m, **kw)


class Rated(unittest.TestCase):
    def test_a_piece_that_hooks_is_never_suited(self):
        for left in (0.1, 1.0, 4.0, 24.0):
            for x in ranks(shape(left, [{"piece": 3}])).values():
                if x["mothers"] or x["id"] == "plaster_piece":
                    self.assertNotEqual(x["verdict"], "suited", (x["id"], left))
                self.assertFalse([q["id"] for q in x["mothers"] if q["verdict"] == "suited"])

    def test_no_hook_and_much_overhang_reads_as_with_none(self):
        low, high = ranks(shape(0.3), casting="plaster"), ranks(shape(24.0), casting="plaster")
        self.assertEqual((low["latex"]["verdict"], low["latex"]["score"]), (high["latex"]["verdict"], high["latex"]["score"]))
        for k in advisor.BRUSHED:
            self.assertGreaterEqual(high[k]["score"], low[k]["score"], k)
            self.assertEqual([(q["id"], q["points"]) for q in low[k]["mothers"]], [(q["id"], q["points"]) for q in high[k]["mothers"]])
        self.assertTrue(any("no piece of the mother mold hooks" in r["text"] for r in high["latex"]["reasons"]))
        self.assertEqual(high["plaster_piece"]["verdict"], "unsuitable")  # plaster on the original itself has nothing that gives

    def test_it_says_which_piece_how_deep_and_what_frees_it(self):
        first = lambda *h: ranks(shape(4.0, h))["latex"]["reasons"][0]["text"]  # noqa: E731
        t = first({"piece": 3})
        for part in ("With the suggested cuts, piece 3 of the mother mold", "12 mm", "No single further cut that was tried frees it", "about 30 cm³ of soft clay"):
            self.assertIn(part, t)
        self.assertIn("One more cut through it frees it, and so does filling the hollow", first({"piece": 2, "freed": True}))
        t = first({"piece": 1, "freed": True}, {"piece": 4, "depth_mm": 20, "fill_mm3": 200})
        for part in ("pieces 1 and 4", "up to 20 mm", "frees piece 1.", "frees both"):
            self.assertIn(part, t)
        self.assertIn("all 4 pieces", first(*[{"piece": k + 1} for k in range(4)]))
        t = first({"piece": 3, "left_mm": 4})  # never said to free a piece it does not free
        self.assertIn("is not enough: with about 30 cm³ of soft clay, piece 3 still hooks 4 mm", t)
        self.assertNotIn("does:", t)
        self.assertNotIn("so does filling", first({"piece": 3, "freed": True, "left_mm": 4}))
        self.assertIn("thickened rubber", ranks(shape(4.0, [{}]))["urethane_brush"]["reasons"][0]["text"])

    def test_pieces_that_come_off_win_over_a_little_less_overhang(self):
        m = shape(4.0, [{}])
        m["mother"]["hooks"]["2"] = []
        x = ranks(m)["latex"]
        self.assertEqual({q["pieces"] for q in x["mothers"]}, {2})
        self.assertFalse(any("would hook" in r["text"] for r in x["reasons"]))

    def test_a_two_piece_skin_goes_by_its_own_shell(self):
        m = shape(4.0, stretch=9.0, body_stretch=9.0)
        m["mother"]["two"]["hooks"] = [{"piece": 2, "depth_mm": 6, "area_mm2": 90, "at": [0, 0, 0], "fill_mm3": 900, "freed": False}]
        x = ranks(m)["latex"]
        self.assertEqual(x["seam"]["id"], "two_piece")
        self.assertIn("piece 2 of the mother mold", x["reasons"][0]["text"])
        self.assertTrue(x["reasons"][0]["show"]["two"])

    def test_measurements_without_the_check_are_rated_as_before(self):
        m = shape(8.0)
        del m["mother"], m["hooks"]
        x = ranks(m)["latex"]
        self.assertTrue(any("8% of the surface still catches" in r["text"] and r["points"] < 0 for r in x["reasons"]))
        self.assertIn("may hang up", next(q for q in x["mothers"] if q["id"] == "printed")["why"])


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [] if bpy.app.binary_path else sys.argv[1:]
    done = unittest.main(argv=["test_hooks"] + args, exit=False)
    sys.stdout.flush()
    os._exit(0 if done.result.wasSuccessful() else 1)
