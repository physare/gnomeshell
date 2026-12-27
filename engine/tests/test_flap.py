"""Tests for the room the mother mold keeps for a seam card's flap.

    python engine/tests/test_flap.py [Room|Box|Collar|Contour|Same|Slices ...]
(the groups don't depend on each other, so they can run side by side)
"""
import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
import json
import os
import sys
import tempfile
import unittest

import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]
os.environ["HOME"] = tempfile.mkdtemp()

import flap  # noqa: E402
import mold_shell as ms  # noqa: E402
import seam  # noqa: E402
import server  # noqa: E402
import shapes  # noqa: E402
import sheet  # noqa: E402

server.OUT_ROOT = tempfile.mkdtemp()
server.SETTINGS_FILE = os.path.join(server.OUT_ROOT, "settings.json")
SKIN, CLEAR = 3.2, 0.5


def load(name, planned=True):
    shapes.clear()
    o = {**shapes.ALL, **shapes.POSED}[name]()
    path = os.path.join(server.OUT_ROOT, "in.stl")
    ms._write_stl(path, *ms._world_tris(o))
    kept = os.path.join(server.OUT_ROOT, name, server.SKIN_FILE)  # what a test before this one said the same shape is
    if os.path.isfile(kept):
        os.remove(kept)
    with open(path, "rb") as f:
        server.job_load(f.read(), name + ".stl")
    # said either way: the same file loaded again keeps what it was before
    server.job_prep("skin", {"model": "original", "material": "latex", "thickness_mm": SKIN, "clearance_mm": CLEAR} if planned else {"model": "finished"})
    return server._latex()


def cards_of(latex):
    s = seam.suggest(latex)
    return ([{"point": s["point"], "out": s["out"], "top": s["top"]}] if s["needed"] else []) + [q["card"] for q in s["openings"]]


def cut_for(latex):
    c = server.job_suggest(0)
    n = Vector(c["normal"])
    return [{"point": c["point"], "normal": c["normal"]}], [
        {"hs": [(c["point"], list(n * s))], "cells": [[(c["point"], list(n * s))]], "pull": list(n * s), "order": 1, "id": f"0.1{'p' if s > 0 else 'n'}"} for s in (1, -1)]


def common(a, b):
    """How much of two solids is in both, mm³."""
    q = flap._copy(a, "KEEP_both")
    ms._fast_bool(q, b, "INTERSECT")
    v = ms._volume(q) if len(q.data.polygons) else 0.0
    ms._remove(q)
    return v


def real_flaps(latex, cards, skin_mm=SKIN):
    """The rubber on each card as it is planned, without the clearance."""
    out = []
    for k, c in enumerate(cards):
        card, _ = seam.solid(latex, c)
        out.append(flap.room(latex, card, skin_mm)[0])
        out[-1].name = f"KEEP_{k}"
        ms._remove(card)
    return out


class Case(unittest.TestCase):
    style = "BOX"

    def built(self, name, planned=True, cards=None, **more):
        latex = load(name, planned)
        cards = cards_of(latex) if cards is None else cards
        cuts, pieces = cut_for(latex)
        s = dict(server.load_settings(), shell_style=self.style, split_big_pieces=False, **more)
        r = server.job_build(cuts, s, seam_cards=cards, pieces=[dict(p) for p in pieces])
        return latex, cards, r

    def check(self, name, cards=None, **more):
        latex, cards, r = self.built(name, cards=cards, **more)
        self.assertGreaterEqual(len(cards), 1)
        self.assertFalse(r.get("open_pieces"))
        self.assertEqual(r["flap_room"]["cards"], len(cards))
        flaps = real_flaps(latex, cards)
        for q in ms._pieces():
            self.assertFalse(ms._open_edges(q.data))
            for f in flaps:
                self.assertLess(common(q, f), 1.0, (name, q.name))
        return latex, cards, r


class Room(Case):
    def test_without_the_room_the_shell_is_solid_where_the_flap_is(self):
        """What the fault was: the shell carved to the skin alone."""
        latex = load("mushroom")
        cards = cards_of(latex)
        flaps = real_flaps(latex, cards)
        outer, _ = server._outer(latex)
        c = server.job_suggest(0)
        pieces, _ = ms.build_shell(outer, auto_cut=False, units="MM", explode_mm=0, cuts=[(c["point"], c["normal"], [])], test_slices=False)
        self.assertGreater(sum(common(q, flaps[0]) for q in pieces), 10000)

    def test_the_room_is_the_skin_on_both_sides_of_the_card(self):
        latex = load("raised_arm")
        outer, _ = server._outer(latex)
        cards = cards_of(latex)
        o, _ = server._with_flaps(latex, outer, cards, dict(server.load_settings(), pour_extend_mm=0))
        self.assertFalse(ms._open_edges(o.data))
        self.assertGreater(ms._volume(o), ms._volume(outer))
        tree = BVHTree.FromPolygons([tuple(v) for v in ms._world_tris(o)[0]], [tuple(t) for t in ms._world_tris(o)[1]])
        for c in cards:
            card, info = seam.solid(latex, c)
            info = info if info.get("normal") else dict(info, **seam.faces(latex, card, info))
            n, d = Vector(info["normal"]), SKIN + CLEAR + info["thick"] / 2
            far = [tree.ray_cast(Vector(p), n * s)[3] for p in info["face"][::5] for s in (1, -1)]
            self.assertAlmostEqual(float(np.median(far)), d, delta=0.15)
            self.assertGreater(min(far), d - 0.35)
        z = ms._world_tris(o)[0][:, 2].min()
        self.assertAlmostEqual(z, ms._world_tris(outer)[0][:, 2].min(), delta=0.01)  # still open and level at the bench
        self.assertIs(server._with_flaps(latex, outer, cards, dict(server.load_settings(), pour_extend_mm=0))[0], o)  # kept

    def test_the_way_the_model_was_moved_comes_with_a_clean_up(self):
        """Standing a scan up turns it, and what was placed on it goes along."""
        import cleanup
        import bmesh
        shapes.clear()
        bm = bmesh.new()
        shapes.rod(bm, (0, 0, -4), (0, 0, 80), 20)
        bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((300, 300, 4, 1)))
        o = shapes._finish("floor", bm, 2.0)
        o.data.transform(Matrix.Rotation(0.2, 4, "X"))
        was = Matrix.Rotation(0.2, 4, "X") @ Vector((0, 0, 80))
        r = cleanup.clean_scan(o)
        self.assertTrue(r["floor"])
        co = np.array(ms._world_tris(o)[0])
        self.assertLess(np.linalg.norm(co - np.array(r["turn"] @ was), axis=1).min(), 3.0)


class Box(Case):
    def test_upright_and_leaning_cards_on_an_arm(self):
        latex = load("raised_arm")
        top = seam.suggest(latex)["top"]
        lean = [c for c in cards_of(latex) if c.get("along")]
        _, cards, r = self.check("raised_arm", cards=[{"point": [-75, 0, 60], "out": [-1, 0, 0], "top": top}] + lean)
        self.assertTrue(any(c.get("along") for c in cards) and any(not c.get("along") for c in cards))
        self.assertEqual(r["flap_room"]["caught"], [])  # both lie along the parting cut, so the pieces come off
        self.assertGreater(max(r["flap_room"]["bigger_mm"]), 5)


class Collar(Case):
    def test_two_feet_with_a_pour_collar(self):
        latex, cards, r = self.check("two_feet", pour_extend_mm=8.0)
        self.assertTrue(r["flap_room"]["caught"])  # the second leg's card stands across the pull: it's said, not hidden


class Contour(Case):
    style = "CONTOUR"

    def test_a_contour_shell_goes_round_the_flap(self):
        self.check("mushroom")


class Same(Case):
    def test_a_finished_skin_is_left_alone_with_a_card_or_without(self):
        """The shell is made round the very same thing, so it comes out the same."""
        latex = load("mushroom", False)
        outer, _ = server._outer(latex)
        self.assertIs(outer, latex)
        for cards in ([], cards_of(latex)):
            self.assertEqual(server._with_flaps(latex, outer, cards, server.load_settings()), (outer, False))
            self.assertNotIn("flap_room", server._shell_inputs(latex, {"seam_cards": cards}, server.load_settings()))

    def test_a_planned_skin_with_no_card_is_left_alone(self):
        latex = load("mushroom")
        outer, _ = server._outer(latex)
        self.assertEqual(server._with_flaps(latex, outer, [], server.load_settings()), (outer, False))
        self.assertNotIn("flap_room", server._shell_inputs(latex, {}, server.load_settings()))

    def test_the_build_sheet_knows_a_shell_from_before(self):
        latex = load("mushroom")
        cards = cards_of(latex)
        now = server._shell_inputs(latex, {"seam_cards": cards}, server.load_settings())
        before = {k: v for k, v in json.loads(json.dumps(now)).items() if k != "flap_room"}
        self.assertEqual(sheet.changes(before, now), ["flap_room"])
        self.assertIn("flap_room", sheet.CHANGED)


class Slices(Case):
    def test_test_slices_clear_the_flap_too(self):
        latex = load("mushroom")
        cards = cards_of(latex)
        cuts, pieces = cut_for(latex)
        c = cards[0]
        out = Vector(c["out"])
        n = Vector((0, 0, 1))
        for p in pieces:
            p["slice"] = {"point": [0, 0, 60], "normal": list(n)}
        r = server.job_build(cuts, dict(server.load_settings(), test_slice_style="HORIZONTAL"), pieces=pieces, slices_only=True, seam_cards=cards)
        self.assertEqual(r["seam_cards"], 0)  # no card files with the slices
        flaps = real_flaps(latex, cards)
        got = ms._pieces(tests=True)
        self.assertTrue(got)
        for q in got:
            self.assertLess(common(q, flaps[0]), 1.0)
        self.assertGreater(max(float((ms._world_tris(q)[0] @ np.array(out)).max()) for q in got), 60)  # it goes round it

    def test_the_card_goes_with_a_second_size(self):
        latex = load("raised_arm")
        cards = cards_of(latex)
        old = latex.matrix_world.copy()
        latex.matrix_world = Matrix.Translation((3, 0, 0)) @ Matrix.Scale(1.05, 4)
        bpy.context.view_layer.update()
        try:
            for c in server._cards_now(latex, cards):
                card, _ = seam.solid(latex, c)
                self.assertFalse(ms._open_edges(card.data))
                ms._remove(card)
        finally:
            latex.matrix_world = old


if __name__ == "__main__":
    ok = unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a in ("Room", "Box", "Collar", "Contour", "Same", "Slices")], exit=False, verbosity=1).result.wasSuccessful()
    sys.stdout.flush()
    os._exit(0 if ok else 1)
