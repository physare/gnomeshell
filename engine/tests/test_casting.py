"""Tests for the finished cast's volume and weight.

    python engine/tests/test_casting.py   (or with Blender, like the others)
"""
import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
import json
import math
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import advisor  # noqa: E402
import casting  # noqa: E402
import mold_shell as ms  # noqa: E402
import shapes  # noqa: E402


def tris(name):
    shapes.clear()
    return ms._world_tris(shapes.ALL[name]())


class Volume(unittest.TestCase):
    def test_the_rubber_comes_off_but_not_underneath(self):
        co, t = tris("dome")  # half an egg, 90 mm round and 99 mm high, standing on its opening
        whole = ms._tri_volume(co, t)
        for mm in (1.6, 3.2, 9.5):
            true = (90 - mm) ** 2 * (99 - mm) / (90 * 90 * 99)  # near enough an egg again
            self.assertAlmostEqual(casting.volume_mm3(co, t, (), mm) / whole, true, delta=0.006)
        self.assertEqual(casting.volume_mm3(co, t), whole)

    def test_parts_thinner_than_the_rubber_hold_nothing(self):
        co, t = tris("figure")
        whole = ms._tri_volume(co, t)
        got = [casting.volume_mm3(co, t, (), mm) / whole for mm in (0, 1.6, 3.2, 9.5, 30)]
        self.assertEqual(got, sorted(got, reverse=True))
        self.assertGreater(got[3], 0)
        self.assertGreater(got[2] - got[3], 0.2)

    def test_spouts_are_cut_off(self):
        co, t = tris("dome")
        s = [{"d": 20, "h": 30}, {"d": 6, "h": 20}]
        self.assertAlmostEqual(casting.volume_mm3(co, t) - casting.volume_mm3(co, t, s), math.pi / 4 * (400 * 30 + 36 * 20), delta=1)

    def test_thickness_typed_in(self):
        self.assertIsNone(casting.check_rubber(None))
        self.assertEqual(casting.check_rubber("2.5"), 2.5)
        for bad in ("x", -1, 31, float("nan")):
            with self.assertRaises(RuntimeError):
                casting.check_rubber(bad)

    def test_plaster_weighs_less_once_dry(self):
        d = advisor.load_data()
        self.assertLess(advisor.cast_kg(1e6, "plaster", d), advisor.cast_kg(1e6, "plaster", d, wet=True))
        self.assertEqual(advisor.cast_kg(1e6, "concrete", d), advisor.cast_kg(1e6, "concrete", d, wet=True))


class Engine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.home, "Documents"))
        os.environ["HOME"] = os.environ["USERPROFILE"] = cls.home
        import server
        cls.sv = server
        path = os.path.join(cls.home, "dome.stl")
        ms._write_stl(path, *tris("dome"))
        with open(path, "rb") as f:
            cls.stl = f.read()

    def kg(self, c, k):
        return next(m for m in c["materials"] if m["id"] == k)["kg"]

    def test_what_two_bodies_share_is_poured_once(self):
        from test_overhang import made, slab
        # the narrower block stands 9.3 mm deep in the other, and no corner of the one lies on a corner of the other
        o = made(lambda bm: (slab(bm, (-20, -20, 0), (20, 20, 40)), slab(bm, (-9.3, -9.3, 30.7), (10.3, 10.3, 70.9))))
        real, twice = 40 ** 3 + 19.6 ** 2 * 30.9, 19.6 ** 2 * 9.3
        self.assertAlmostEqual(ms._tri_volume(*ms._world_tris(o)), real + twice, delta=1)  # each body for itself
        self.assertAlmostEqual(ms._tri_volume(*ms.solid(o)), real, delta=1)
        path = os.path.join(self.home, "two.stl")
        ms._write_stl(path, *ms._world_tris(o))
        with open(path, "rb") as f:
            self.sv.job_load(f.read(), "Two.stl")
        c = self.sv.job_prep("skin", {"model": "original", "material": "latex", "thickness_mm": 3.2})["cast"]
        self.assertAlmostEqual(c["cast_mm3"], real, delta=5)
        self.assertAlmostEqual(self.sv._scan_info(self.sv._latex())["volume_mm3"], real, delta=5)
        self.assertAlmostEqual(self.sv.job_advise()["cast_kg"], self.kg(c, "concrete"), delta=0.01)
        # bodies that can't be joined are counted as they are: what outside() gives then is not closed
        was, ms._join_bodies = ms._join_bodies, lambda *a: None
        ms._OUTSIDE.clear()
        try:
            self.assertAlmostEqual(ms._tri_volume(*ms.solid(self.sv._latex())), real + twice, delta=1)
        finally:
            ms._join_bodies = was
            ms._OUTSIDE.clear()

    def test_choices_are_kept_and_reach_the_advice(self):
        sv = self.sv
        c = sv.job_load(self.stl, "Egg.stl")["cast"]
        self.assertEqual((c["casting"], c["finished"], c["rubber_mm"]), ("concrete", True, 3.2))
        self.assertIsNone(self.kg(c, "slip"))  # hollow
        self.assertGreater(self.kg(c, "concrete"), self.kg(c, "plaster"))
        self.assertGreater(self.kg(c, "plaster"), self.kg(c, "resin"))
        thin = sv.job_cast({"rubber_mm": 1})
        self.assertGreater(thin["cast_mm3"], c["cast_mm3"])
        sv.job_cast({"casting": "resin"})
        a = sv.job_advise()
        self.assertEqual(a["inputs"]["casting"], "resin")
        self.assertAlmostEqual(a["cast_kg"], self.kg(thin, "resin"), delta=0.01)
        sv.job_advise({"casting": "wax"})
        again = sv.job_load(self.stl, "Egg.stl")["cast"]
        self.assertEqual((again["casting"], again["rubber_mm"]), ("wax", 1.0))
        # an original has no rubber on it, whatever was typed for a finished skin
        whole = sv.job_prep("skin", {"model": "original", "material": "latex", "thickness_mm": 3.2})["cast"]
        self.assertAlmostEqual(whole["cast_mm3"], sv._scan_info(sv._latex())["volume_mm3"], delta=1)
        self.assertEqual(json.loads(json.dumps(whole))["rubber_mm"], 0)
        # a spout is not part of the piece, and does fill
        sv._set_spouts(sv._latex(), [{"top": [0, 0, 129], "dir": [0, 0, 1], "d": 20, "h": 30}])
        s = sv.job_cast()
        self.assertAlmostEqual(whole["cast_mm3"] - s["cast_mm3"], math.pi * 100 * 30, delta=2)
        self.assertAlmostEqual(s["fill_mm3"], whole["cast_mm3"], delta=2)
        with self.assertRaises(RuntimeError):
            sv.job_cast({"casting": "gold"})


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + (sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:] if "bpy" not in sys.argv[0] else []))
