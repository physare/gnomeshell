"""An outside that follows the shape, for a plaster piece mold.

The box stays as it is: flat sides, a base, the same joints. Inside each side
goes a printed filler that takes up the room the plaster doesn't need. Seen
from its side a filler only gets deeper and shallower, with some draft, so it
comes straight off with the side and prints with its flat back down.

It never comes nearer to the original than the wall that is set. It leaves a
band all the way round at the bottom and at the top, as wide as a strap: the
mold stands on either end and is strapped there like the plain block. Between
the fillers of two sides that face each other stays twice the wall, so both
halves keep theirs where nothing of the original is in between. A side a piece
is poured through has no filler."""
import math

import bmesh
import numpy as np
from mathutils import Vector

import mold_shell as ms
import moldbox

# all judgment, until one was poured
FOOT = 34.0        # the band left at the bottom and at the top: a strap (moldbox.STRAP_W) and a little
STEEP = 4.0        # how fast a filler may get deeper: 4 mm for each mm along the side, 14 degrees of draft
LEAST = 18.0       # a side where a filler would be no deeper than this gets none: too little saved, and no hold for its screws
CORNER = 0.71      # how far a filler stays off the line where the next side's begins, in walls: the post between the two is a wall thick
SCREW_IN = 14.0    # how deep the holes for its screws go into it
PILOT = 3.4        # how wide they are


def _erode(D, cell, r):
    """How deep a filler may go so that nothing in it is nearer than r to the
    original. D: how far the original is, straight in from each spot of the side."""
    n, out = int(math.ceil(r / cell)), np.full(D.shape, np.inf)
    A = np.pad(D, n, constant_values=np.inf)
    for i in range(-n, n + 1):
        for j in range(-n, n + 1):
            q = (i * i + j * j) * cell * cell
            if q <= r * r:
                out = np.minimum(out, A[n + i:n + i + D.shape[0], n + j:n + j + D.shape[1]] - math.sqrt(r * r - q))
    return out


def _drafted(h, cell):
    """The same depths, none of them deeper than its neighbors allow."""
    near = [(i, j, STEEP * cell * math.hypot(i, j)) for i in (-1, 0, 1) for j in (-1, 0, 1) if i or j]
    for _ in range(200):
        A, new = np.pad(h, 1), h
        for i, j, d in near:
            new = np.minimum(new, A[1 + i:1 + i + h.shape[0], 1 + j:1 + j + h.shape[1]] + d)
        if (h - new).max() < 1e-6:
            break
        h = new
    return h


class Filler:
    """What takes up the room inside one side of the box: side is its number (plaster._cav_sides)."""

    def __init__(self, P, side, us, zs, depth):
        self.side, self.us, self.zs, self.depth = side, us, zs, depth
        F, c = np.array(P["frame"].to_3x3()), P["cav"]
        self.F, self.o = F, np.array(P["frame"].translation)
        self.ax, self.end = side // 2, side % 2
        self.face = c[self.ax + 3] if self.end else c[self.ax]
        self.inward = F[:, self.ax] * (-1 if self.end else 1)
        self.tree = moldbox._tree(*self.mesh())
        self.mm3 = float(np.clip(depth, 0, None).sum()) * (us[1] - us[0]) * (zs[1] - zs[0])
        self.screws = self._screws()

    def mesh(self, back=0.0, more=0.0):
        """Its points and triangles. back: how far it goes on into the side; more: that much deeper."""
        on = self.depth > 0.3
        v, t = moldbox._shadow(self.us, self.zs, np.where(on, -back, np.nan), np.where(on, self.depth + more, 0.0))
        w = self.o + np.outer(v[:, 0], self.F[:, 1 - self.ax]) + np.outer(v[:, 1], self.F[:, 2]) + self.F[:, self.ax] * self.face + np.outer(v[:, 2], self.inward)
        return w, t

    def solid(self, name="ms_tmp_filler", back=0.0, more=0.0):
        v, t = self.mesh(back, more)
        bm = bmesh.new()
        vs = [bm.verts.new(p) for p in v]
        for f in t:
            bm.faces.new([vs[i] for i in f])
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        return ms._new_obj(name, bm)

    def holds(self, pts):
        """How far each of these points (in the scan's coordinates) is inside it, straight in from its surface; below zero outside."""
        q = (np.asarray(pts) - self.o) @ self.F
        i = np.clip(np.round((q[:, 1 - self.ax] - self.us[0]) / (self.us[1] - self.us[0])).astype(int), 0, len(self.us) - 1)
        j = np.clip(np.round((q[:, 2] - self.zs[0]) / (self.zs[1] - self.zs[0])).astype(int), 0, len(self.zs) - 1)
        return self.depth[i, j] - np.abs(q[:, self.ax] - self.face)

    def _screws(self):
        """Where its two screws go: far apart, on the side's face, each with plastic all round it and over its end."""
        A = np.pad(self.depth, 2, constant_values=0.0)
        n, m = self.depth.shape
        ok = np.argwhere(np.min([A[2 + i:2 + i + n, 2 + j:2 + j + m] for i in range(-2, 3) for j in range(-2, 3)], axis=0) > SCREW_IN + 1.5)
        if not len(ok):
            return []
        p = np.stack([self.us[ok[:, 0]], self.zs[ok[:, 1]]], 1)
        a = p[int(np.argmin(p[:, 1] + 0.3 * np.abs(p[:, 0] - p[:, 0].mean())))]
        b = p[int(np.argmax(np.linalg.norm(p - a, axis=1)))]
        return [self.o + self.F[:, 1 - self.ax] * u + self.F[:, 2] * z + self.F[:, self.ax] * self.face for u, z in ([a, b] if np.linalg.norm(a - b) > 20 else [a])]


def plan(P, tree, wall, without=()):
    """The fillers of a box, for the sides where they save something. tree: the
    original (and its pour plug). without: sides a piece is poured through."""
    c, F, o = P["cav"], np.array(P["frame"].to_3x3()), np.array(P["frame"].translation)
    size, out = [c[i + 3] - c[i] for i in range(3)], []
    for side in range(4):
        if side in without:
            continue
        ax, end = side // 2, side % 2
        a = 1 - ax
        cell = max(2.5, max(size[a], size[2]) / 110)
        us, zs = (np.linspace(c[q], c[q + 3], int(math.ceil(size[q] / cell)) + 1) for q in (a, 2))
        face, d = c[ax + 3] if end else c[ax], Vector(F[:, ax] * (-1 if end else 1))
        D = np.full((len(us), len(zs)), np.inf)
        for i, u in enumerate(us):
            for j, z in enumerate(zs):
                h = tree.ray_cast(Vector(o + F[:, a] * u + F[:, 2] * z + F[:, ax] * face), d)
                if h[0] is not None:
                    D[i, j] = h[3]
        U, Z = np.meshgrid(us, zs, indexing="ij")
        h = _erode(D, cell, wall + 0.5 * cell)  # half a cell to spare, for what lies between the spots
        h = np.minimum(h, np.minimum(U - c[a], c[a + 3] - U) - CORNER * wall)
        h = np.minimum(h, size[ax] / 2 - wall)
        h = np.minimum(h, STEEP * (np.minimum(Z - c[2], c[5] - Z) - FOOT))
        h = _drafted(np.clip(h, 0, None), cell)
        if h.max() >= LEAST:
            f = Filler(P, side, us, zs, h)
            if f.screws:  # nothing else holds it
                out.append(f)
    return out
