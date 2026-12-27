"""Tests for the smaller tools: spouts, the split, the insert, the paint mask,
GnomeWork's answers, and that a release has one version.

    python engine/tests/test_tools.py   (needs Blender or the bpy package)
"""
import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
import io
import json
import os
import re
import sys
import unittest
import urllib.error
from unittest import mock

import numpy as np
from mathutils import Matrix

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import gnomework  # noqa: E402
import insert as ins  # noqa: E402
import mold_shell as ms  # noqa: E402
import paint_mask  # noqa: E402
import shapes  # noqa: E402
import split as sp  # noqa: E402


class Model(unittest.TestCase):
    def test_a_spout_off_the_model_is_refused(self):
        shapes.clear()
        o = shapes.dome()
        top = float(ms._world_tris(o)[0][:, 2].max())
        with self.assertRaises(RuntimeError):
            ms.add_spout(o, (0, 0, top + 100), (0, 0, 1), 10, 10)
        ms.add_spout(o, (0, 0, top), (0, 0, 1), 10, 10)

    def test_suggested_parts_fit_with_their_pegs_on(self):
        shapes.clear()
        o, vol = shapes.figure(), (256.0, 256.0, 256.0)
        cuts = sp.suggest(o, vol, 8.0, peg_out=10.0)
        self.assertTrue(cuts)
        r = {}
        for q in sp.split_model(o, cuts, vol, 8.0, 10.0, 0.2, report=r):
            co, _ = ms._world_tris(q)
            self.assertTrue(sp.fits((*sp._footprint(co, vol=vol), float(np.ptp(co[:, 2]))), vol)[0])
        self.assertGreater(r["pegs"], 0)

    def test_the_insert_in_a_tall_model_is_inside_it(self):
        shapes.clear()
        o = shapes.bust()
        co, _ = ms._world_tris(o)
        lo, hi = co.min(0) - 10, co.max(0) + 10
        s = ins.spec_from({"w": 90, "h": 120})
        got = ins.clearances(s, (lo[0], lo[1], 0.0, *hi), Matrix.Identity(3), o)
        self.assertGreater(got["thinnest_mm"], 40)  # the socle is 260 mm across
        wide = ins.clearances(ins.spec_from({"w": 400, "h": 120}), (lo[0], lo[1], 0.0, *hi), Matrix.Identity(3), o)
        self.assertLess(wide["thinnest_mm"], 0)

    def test_insert_sizes_that_are_no_sizes(self):
        for v in (float("inf"), float("nan")):
            with self.assertRaises(RuntimeError):
                ins.check(ins.spec_from({"w": v, "h": 60}))


class Mask(unittest.TestCase):
    def test_smoothing_keeps_a_plain_box_its_size(self):
        co = np.array([[x, y, z] for x in (0, 1) for y in (0, 1) for z in (0, 1)], float) * 60
        tris = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1], [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])
        V, F, _ = paint_mask.build(co, tris, np.full(8, -5.0), thickness=1.2, gap=0.1)
        self.assertGreater(np.ptp(V, axis=0).min(), 59)


class GnomeWork(unittest.TestCase):
    def ask(self, answer):
        def opened(*a, **kw):
            if isinstance(answer, Exception):
                raise answer
            return mock.MagicMock(__enter__=lambda s: io.BytesIO(answer), __exit__=lambda *a: None)
        with mock.patch("urllib.request.urlopen", opened):
            with self.assertRaises(gnomework.GnomeWorkError) as e:
                gnomework._call("http://127.0.0.1:1", "t", "GET", "/x")
        return str(e.exception)

    def test_every_kind_of_answer_becomes_words(self):
        no = lambda body: urllib.error.HTTPError("http://x", 422, "no", {}, io.BytesIO(body))  # noqa: E731
        self.assertEqual(self.ask(no(b'{"error": "Printer is off"}')), "Printer is off")
        self.assertEqual(self.ask(no(b'{"message": "Not valid"}')), "Not valid")
        self.assertEqual(self.ask(no(b'{"error": {"message": "Deep"}}')), "Deep")
        self.assertIn("422", self.ask(no(b"<html>")))
        self.assertIn("not as GnomeWork", self.ask(b"<html>"))


class Release(unittest.TestCase):
    def test_one_version_everywhere(self):
        def read(*p):
            with open(os.path.join(REPO, *p), encoding="utf-8") as f:
                return f.read()
        v = json.loads(read("version.json"))["version"]
        self.assertEqual(re.search(r'^APP_VERSION = "([^"]+)"', read("engine", "server.py"), re.M).group(1), v)
        self.assertEqual(re.search(r'APP_VERSION = "([^"]+)"', read("web", "app.js")).group(1), v)
        self.assertEqual(".".join(re.search(r'"version": \((\d+), (\d+), (\d+)\)', read("engine", "mold_shell.py")).groups()), v)


if __name__ == "__main__":
    unittest.main()
