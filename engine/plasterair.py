"""Air that stays under an overhang while a plaster piece is poured.

Wet plaster fills the space of a piece from below. Air goes up and sideways
ahead of it, out through the opening the piece is poured through; where the way
up ends under the original (or under a cut that leans over), it stays, and
leaves a hole in the mold's face. Each piece's space is cut into small cells
and followed layer by layer from the opening down.

What helps is the way a piece is poured. A piece that comes off freely can move
along its pull without meeting the original, and so can the air beside it: with
that side of the box up, or level, no air stays. So plaster.py tries the sides a
piece can be poured through and takes one where nothing stays; where only a
little of the way is missing, the box is tipped. A vent would help only a piece
that locks, which isn't built. The order of the pours changes nothing: a piece
fills the same space whatever stands next to it, a dam or plaster."""
import numpy as np
from mathutils import Vector

import pour
import split as sp

CELL_MM, CELLS = 2.5, 110  # the smallest cell, and how many go into the longest side of the box
NEAR = 2.0                 # how many cells above a pocket the original has to be to be what holds it


class Space:
    """The inside of the box as cells, in the box's own directions, and which are the original."""

    def __init__(self, P, tree):
        self.P, self.tree = P, tree
        self.F, self.o = np.array(P["frame"].to_3x3()), np.array(P["frame"].translation)
        c = self.c = np.array(P["cav"])
        self.cell = max(CELL_MM, float((c[3:] - c[:3]).max()) / CELLS)
        self.n = np.maximum(2, np.ceil((c[3:] - c[:3]) / self.cell).astype(int))
        self.step = (c[3:] - c[:3]) / self.n
        self.at = [c[i] + (np.arange(self.n[i]) + 0.5) * self.step[i] for i in range(3)]
        self.inside = np.zeros(self.n, bool)
        up, z = Vector(self.F[:, 2]), self.at[2]
        for i, x in enumerate(self.at[0]):
            for j, y in enumerate(self.at[1]):
                h, into = c[2] - 500.0, None
                for _ in range(100):
                    q = tree.ray_cast(Vector(self.F @ (x, y, h) + self.o), up)
                    if q[0] is None:
                        break
                    top = h + q[3]
                    if q[1].dot(up) < 0:
                        into = top if into is None else into
                    elif into is not None:
                        self.inside[i, j] |= (z > into) & (z < top)
                        into = None
                    h = top + 1e-3
        g = np.stack(np.meshgrid(*self.at, indexing="ij"), -1).reshape(-1, 3)
        self.world = g @ self.F.T + self.o

    def wet(self, cells):
        """The cells a piece fills. cells: its blocks (plaster._cells)."""
        got = np.zeros(len(self.world), bool)
        for c in cells:
            m = np.ones(len(self.world), bool)
            for p, n in c:
                m &= (self.world - p) @ n >= 0
            got |= m
        return got.reshape(self.n) & ~self.inside

    def stays(self, wet, way, edge):
        """What the air can't leave, poured with side `way` up ("top", or 0 to 3 as plaster._cav_sides has them)."""
        ax, end = (2, 1) if way == "top" else (way // 2, way % 2)
        W = np.moveaxis(wet, ax, 2)
        W = W[:, :, ::-1] if end else W  # the first layer is the highest
        door = W[:, :, 0].copy()
        if way != "top":  # a window: inside the rim that is left of the side
            pad = np.pad(door, 1)
            door &= sp._depth(pad, float(self.step.mean()))[1:-1, 1:-1] > edge
        out, prev = np.zeros_like(W), door
        for k in range(W.shape[2]):
            prev = pour._flood2d(W[:, :, k], prev)
            out[:, :, k] = W[:, :, k] & ~prev
        out = out[:, :, ::-1] if end else out
        return np.moveaxis(out, 2, ax)

    def point(self, ijk):
        return self.F @ np.array([self.at[a][int(ijk[a])] for a in range(3)]) + self.o

    def up(self, way):
        return self.F[:, 2] if way == "top" else self.F[:, way // 2] * (1 if way % 2 else -1)

    def pockets(self, wet, way, edge, least):
        """The places air stays, biggest first: [{"mm3", "at": its highest spot, "cells", "model": whether the original is over it}]."""
        got, each, up = [], float(np.prod(self.step)), self.up(way)
        for c in pour._pockets(self.stays(wet, way, edge)):
            if len(c) * each < least:
                continue
            h = np.array([self.at[a][c[:, a]] for a in range(3)]).T @ (self.F.T @ up)
            high = c[h > h.max() - 1e-6]
            top = high[int(np.argmin(((high - high.mean(0)) ** 2).sum(1)))]
            p = self.point(top)
            hit = self.tree.ray_cast(Vector(p), Vector(up), NEAR * self.cell)
            got.append({"mm3": len(c) * each, "at": [float(x) for x in (hit[0] if hit[0] is not None else p)], "model": hit[0] is not None, "cells": c})
        return sorted(got, key=lambda q: -q["mm3"])

    def triangles(self, pockets, way, co, tris):
        """The original's triangles right over these pockets, looking down on them as they are poured: their corners."""
        mark = np.zeros(self.n + 2, bool)
        for q in pockets:
            mark[tuple((q["cells"] + 1).T)] = True
        a, b, c = co[tris[:, 0]], co[tris[:, 1]], co[tris[:, 2]]
        nrm = np.cross(b - a, c - a)
        nrm /= np.maximum(np.linalg.norm(nrm, axis=1), 1e-12)[:, None]
        mid, hit = (a + b + c) / 3, np.zeros(len(tris), bool)
        for far in (0.5, 1.0, 1.5):
            q = np.floor((((mid + nrm * far * self.cell) - self.o) @ self.F - self.c[:3]) / self.step).astype(int) + 1
            ok = ((q >= 0) & (q < np.array(mark.shape))).all(1)
            hit[ok] |= mark[tuple(q[ok].T)]
        return co[tris[hit & (nrm @ self.up(way) < -0.1)]]
