"""Rigid mother molds that really come off: what holds a piece, the room made
behind it, the flange across a closed gap, and the air that has no way out.
Run: python engine/tests/test_room.py (needs bpy)."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]
import bpy  # noqa: E402
import bmesh  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Matrix, Vector  # noqa: E402

import advisor  # noqa: E402
import flange  # noqa: E402
import mold_shell as ms  # noqa: E402
import moldbox  # noqa: E402
import pieces  # noqa: E402
import room  # noqa: E402
import server  # noqa: E402
import shapes  # noqa: E402
import skin  # noqa: E402
import web as gapweb  # noqa: E402
from test_overhang import slab  # noqa: E402


def halves(n):
    p, back = [0.0, 0.0, 0.0], [-x for x in n]
    return [{"hs": [(p, n)], "pull": n}, {"hs": [(p, back)], "pull": back}]


def hook():
    """A block with an arm out to +x whose end stands up: 25 mm of room between the two, 20 wide, 30 high."""
    bm = bmesh.new()
    for lo, hi in (((-15, -20, 0), (15, 20, 80)), ((14, -10, 30), (50, 10, 40)), ((40, -10, 39), (50, 10, 70))):
        slab(bm, lo, hi)
    return shapes._finish("known", bm, 0)


def hold(o):
    co, tris = ms._world_tris(o)
    return ms.Hold(co, tris, *ms._tri_data(co, tris))


def behind(o, spec):
    """How much of the model a piece has to pass through on its way off, mm3:
    what of the model's outline, seen along the pull, lies over a hollow."""
    block = ms._region(spec["hs"], np.array((-300.0, -300, -10)), np.array((300.0, 300, 500)), "ms_tmp_side")
    ms._fast_bool(block, o, "DIFFERENCE")  # a solid piece round the model
    most = 0.0
    for far in (8, 20, 40):
        a = moldbox._copy(block, "ms_tmp_pulled")
        a.data.transform(Matrix.Translation(Vector(spec["pull"]) * far))
        ms._fast_bool(a, o, "INTERSECT")
        most = max(most, ms._volume(a) if len(a.data.polygons) else 0.0)
        ms._remove(a)
    ms._remove(block)
    return most


class Case(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)


class Held(Case):
    def test_a_round_shape_holds_nothing(self):
        self.assertEqual(ms.held_pieces(shapes.dome(), halves([1.0, 0.0, 0.0])), [None, None])

    def test_a_bent_arm_holds_a_piece(self):
        for h in ms.held_pieces(shapes.POSED["player"](), halves([1.0, 0.0, 0.0])):
            self.assertGreater(h["depth_mm"], 5)
            self.assertGreater(h["area_mm2"], ms.HOLD_MM2)

    def test_asking_again_gives_the_same(self):
        o, kept = shapes.POSED["player"](), {}
        first = ms.held_pieces(o, halves([1.0, 0.0, 0.0]), kept)
        self.assertEqual(len(kept), 1)
        self.assertEqual(ms.held_pieces(o, halves([1.0, 0.0, 0.0]), kept), first)


class Room(Case):
    def test_nothing_to_do_leaves_the_skin_alone(self):
        o = shapes.dome()
        self.assertEqual(room.join(o, halves([1.0, 0.0, 0.0])), (o, []))

    def test_the_pieces_come_off(self):
        outer, _ = skin.make(shapes.POSED["player"](), 4.5, [], "SKIN", grid=1.5)
        specs = halves([1.0, 0.0, 0.0])
        o, info = room.join(outer, specs, finest=1.5)
        self.assertEqual([q["piece"] for q in info], [1, 2])
        self.assertEqual(ms._open_edges(o.data), 0)
        self.assertGreater(ms._volume(o), ms._volume(outer))
        self.assertTrue((np.abs(np.array(o.dimensions) - np.array(outer.dimensions)) < 1).all())  # the shell gets no bigger
        for s in specs:  # what is left is what the rubber gives round the outline
            self.assertLess(behind(o, s), 0.5 * behind(outer, s))
        for was, h in zip(info, ms.held_pieces(o, specs)):
            self.assertTrue(h is None or h["area_mm2"] < 0.1 * was["area_mm2"], (was, h))
        said = " ".join(room.words(info))
        self.assertIn("Mother mold 1 and 2", said)
        self.assertIn("cm³", said)

    def test_filled_until_every_piece_comes_off(self):
        o, specs = shapes.POSED["player"](), halves([1.0, 0.0, 0.0])
        once, _ = room.join(o, specs)
        self.assertTrue(any(ms.held_pieces(once, specs)))  # one filling leaves nooks narrower than its grid
        done, info = room.clear(o, specs)
        self.assertEqual(ms.held_pieces(done, specs), [None, None])
        self.assertEqual([q["left"] for q in info], [None, None])
        self.assertEqual(ms._open_edges(done.data), 0)
        self.assertAlmostEqual(sum(q["fill_mm3"] for q in info), ms._volume(done) - ms._volume(o), delta=0.02 * ms._volume(done) - 0.02 * ms._volume(o) + 5)
        self.assertLess(ms._volume(done), 1.1 * ms._volume(once))  # and it does not go on piling up rubber
        self.assertIn("pull straight off", " ".join(room.words(info)))

    def test_the_hollow_behind_a_hook_is_as_large_as_it_is(self):
        o, specs = hook(), [{"hs": [([15.0, 0, 0], [1.0, 0, 0])], "pull": [1.0, 0.0, 0.0]}]
        self.assertGreater(ms.held_pieces(o, specs)[0]["depth_mm"], 20)
        done, info = room.clear(o, specs)
        self.assertEqual(ms.held_pieces(done, specs), [None])
        self.assertAlmostEqual(info[0]["fill_mm3"] / (25 * 20 * 30), 1, delta=0.15)  # 25 long, 20 wide and 30 high, over the arm and behind the finger

    def test_never_said_to_come_off_when_it_does_not(self):
        o, specs, turns = shapes.POSED["player"](), halves([1.0, 0.0, 0.0]), room.TURNS
        room.TURNS = 1
        try:
            done, info = room.clear(o, specs)
        finally:
            room.TURNS = turns
        still = ms.held_pieces(done, specs)
        self.assertTrue(any(still))
        self.assertEqual([q["left"] for q in info], still)
        said = " ".join(room.words(info))
        for q in info:
            if q["left"]:
                self.assertIn(f"{q['left']['depth_mm']} mm", said)
        self.assertRegex(said, r"(does|do) not pull straight off, even with about \d+ cm³")
        if all(still):
            self.assertNotIn("leaves a hollow", said)
            self.assertNotIn("leave a hollow", said)

    def test_a_stopped_filling_leaves_nothing_behind(self):
        o, specs = shapes.POSED["player"](), halves([1.0, 0.0, 0.0])
        before = set(bpy.data.objects.keys())

        def stop(_):
            raise KeyError
        with self.assertRaises(KeyError):
            room.clear(o, specs, progress=stop)
        self.assertEqual(set(bpy.data.objects.keys()), before)

    def test_said_when_there_is_no_room(self):
        self.assertIn("cannot pull straight off", room.words([{"piece": 2, "depth_mm": 9, "area_mm2": 100, "at": [0, 0, 0], "fill_mm3": None}])[0])

    def test_turned_off(self):
        o = shapes.POSED["player"]()
        got = server._with_room(o, halves([1.0, 0.0, 0.0]), dict(server.DEFAULT_SETTINGS, piece_room=False))
        self.assertEqual(got, (o, False, []))


class Turned(Case):
    """A hook like a J: it holds a piece pulled sideways, and lets it go upward or along the arm's width."""

    def look(self, *seams):
        o, spec = hook(), {"hs": [([15.0, 0, 0], [1.0, 0, 0])], "pull": [1.0, 0.0, 0.0]}
        H, C = hold(o), ms.Catching(*ms._world_tris(o))
        return o, spec, H, ms.turned(C, H, spec, seams)

    def test_the_arrow_that_frees_it_is_found(self):
        o, spec, _, d = self.look([-1.0, 0, 0])
        self.assertIsNotNone(ms.held_pieces(o, [spec])[0])
        self.assertEqual(ms.held_pieces(o, [dict(spec, pull=d.tolist())]), [None])
        self.assertGreaterEqual(d[0], -0.05)  # not into its neighbor

    def test_only_up_with_neighbors_beside_it(self):
        o, spec, _, d = self.look([-1.0, 0, 0], [0, 1.0, 0], [0, -1.0, 0])
        self.assertGreater(d[2], 0.7)
        self.assertEqual(ms.held_pieces(o, [dict(spec, pull=d.tolist())]), [None])

    def test_none_where_none_is_free(self):
        self.assertIsNone(self.look([-1.0, 0, 0], [0, 1.0, 0], [0, -1.0, 0], [0, 0, 1.0])[3])

    def test_the_quick_answer_is_the_full_one(self):
        o = shapes.POSED["player"]()
        H = hold(o)
        mine = H.cen[:, 0] > 0
        ways = np.random.default_rng(1).normal(size=(40, 3))
        got = [(H.holds(mine, d), H.check(mine, d) is not None) for d in ways / np.linalg.norm(ways, axis=1)[:, None]]
        self.assertEqual([a for a, _ in got], [b for _, b in got])
        self.assertIn(True, [b for _, b in got])
        D = hold(shapes.dome())
        self.assertFalse(D.holds(D.cen[:, 0] > 0, [1.0, 0.0, 0.0]))


class Gap(Case):
    def plan(self, name, n):
        o = shapes.POSED[name]()
        return o, flange.plan(o, {"point": [0.0, 0.0, 100.0], "normal": n}, 4, 0.5, advisor.load_data(), server.DEFAULT_SETTINGS, (), (256, 256, 256), gapweb.find(o))

    def test_filled_right_across(self):
        _, P = self.plan("striding", [1.0, 0.0, 0.0])
        self.assertTrue(all(g["free"] for g in P["gaps"]))
        M = P["M"]
        x, y = M.X[M.hole], M.Y[M.hole]
        self.assertGreater(len(x), 0)
        inside = M.hole & (M.d > P["gap"] + 1) & (M.Y > M.y0 + 1)
        self.assertGreater(float(P["region"][inside].mean()), 0.98)
        self.assertLess(float(np.abs(x).max()), float(np.abs(M.X).max()))
        self.assertLess(float(y.max()), float(M.Y.max()))


class Air(Case):
    def test_counted_until_there_is_a_vent(self):
        o = shapes.POSED["player"]()
        J = {"settings": dict(server.DEFAULT_SETTINGS)}
        air = pieces._air(o, J, [])
        self.assertEqual(air["count"], 2)  # the two forearms hang down, so they stand up in the pour
        self.assertGreater(len(air["at"]), 0)
        self.assertEqual(len(air["at"]) % 9, 0)
        self.assertIsNone(pieces._air(shapes.dome(), J, []))


if __name__ == "__main__":
    unittest.main()
