"""Rigid mother molds that really come off: what holds a piece, the room made
behind it, the flange across a closed gap, and the air that has no way out.
Run: python engine/tests/test_room.py (needs bpy)."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]
import bpy  # noqa: E402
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


def halves(n):
    p, back = [0.0, 0.0, 0.0], [-x for x in n]
    return [{"hs": [(p, n)], "pull": n}, {"hs": [(p, back)], "pull": back}]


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

    def test_said_when_there_is_no_room(self):
        self.assertIn("cannot pull straight off", room.words([{"piece": 2, "depth_mm": 9, "area_mm2": 100, "at": [0, 0, 0], "fill_mm3": None}])[0])

    def test_turned_off(self):
        o = shapes.POSED["player"]()
        got = server._with_room(o, halves([1.0, 0.0, 0.0]), dict(server.DEFAULT_SETTINGS, piece_room=False))
        self.assertEqual(got, (o, False, []))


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
