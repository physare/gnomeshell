"""Splits a flat wall that is too big for the printer, with glued lap joints.

A wall a few millimeters thick has no room for pegs, and a plain cut leaves only
its own thickness to glue. Here the two parts overlap: at the joint one part
keeps the outer layer of the wall and the next one the inner layer, so the glue
holds over the whole overlap, the parts find their own place, and a leak has to
turn two corners.

The parts of a wall lie like a checkerboard. Every other one has its overlap in
the outer layer on all its joints and prints outside down; those between have it
in the inner layer and print inside down. So no overlap ever hangs in the air on
the printer, and the wall goes together with the outer ones laid down first."""
import math

import bmesh
import numpy as np
from mathutils import Matrix, Vector

import mold_shell as ms
import split as sp

# All judgment, until a box has been filled for real.
LAP, LAP_MIN = 4.0, 20.0  # how far the parts overlap: in wall thicknesses, and in mm at least
OUTER = 0.4     # the outer layer's share of the wall: the inner one has the grooves cut into it
ROOM = 0.1      # for the glue, between the two layers
EDGE = 2.0      # kept free on the printer's bed
AIR = 400.0     # mm² of level surface in the air that is worth a word about supports
AWAY = 3.0      # kept between a joint and a hole, where there is a choice


def overlap(wall):
    return max(LAP_MIN, LAP * wall)


def _grid(ex, ey, thick, vol, lap):
    """How many parts across and along, and the most each may measure: the
    fewest that fit, the squarest of those. None if no number of them would."""
    best = None
    for lx, ly in ((vol[0] - EDGE, vol[1] - EDGE), (vol[1] - EDGE, vol[0] - EDGE)):
        count = lambda e, m: 1 if e <= m else math.ceil((e - lap) / (m - lap)) if m > 2 * lap else 0  # noqa: E731
        nx, ny = count(ex, lx), count(ey, ly)
        if not nx or not ny or thick > vol[2]:
            continue
        a, b = ex / nx, ey / ny
        key = (nx * ny, max(a, b) / min(a, b))
        if best is None or key < best[0]:
            best = (key, nx, ny, lx, ly)
    return best and best[1:]


def _voids(co, tris, zs, lo, hi):
    """Where the wall has a hole, a groove or a notch, on a 1 mm grid of its
    outline, looked at in a few layers: the share of layers that are empty."""
    n = np.ceil(hi - lo).astype(int)
    out = np.zeros((n[1], n[0]))
    for z in zs:
        segs = sp._section_segs(co, tris, np.array((0.0, 0.0, z)), Vector((0, 0, 1)), Vector((1, 0, 0)), Vector((0, 1, 0)))
        if not len(segs):
            continue
        g, at = sp._raster(segs, 1.0)
        solid = np.zeros_like(out, bool)
        j, i = np.nonzero(g)
        x, y = np.round(at[0] + i + 0.5 - lo[0] - 0.5).astype(int), np.round(at[1] + j + 0.5 - lo[1] - 0.5).astype(int)
        ok = (x >= 0) & (y >= 0) & (x < n[0]) & (y < n[1])
        solid[y[ok], x[ok]] = True
        out += ~solid
    return out / len(zs)


def _lines(n, e, most, lap, empty):
    """Where n parts meet along a side e long: near even, moved off the holes
    where the parts still fit. empty: how much is missing at each mm."""
    if n < 2:
        return []
    half, out, prev = lap / 2, [], 0.0
    run = np.concatenate([[0.0], np.cumsum(empty)])
    for k in range(1, n):
        room = lambda parts: most - half if parts == 1 else (most - half) + (parts - 1) * (most - lap)  # noqa: E731  (an end part overlaps on one side only)
        hi = min(prev + (most - half if k == 1 else most - lap), e - (n - k) * (lap + 1))
        lo = max(prev + lap + 1, e - room(n - k))
        mid = min(max(e * k / n, lo), hi)
        best = None
        for x in np.append(np.arange(lo, hi + 1e-6, 1.0), mid):
            a, b = (int(np.clip(v, 0, len(empty))) for v in (x - half - AWAY, x + half + AWAY))
            cost = (run[b] - run[a]) + 0.02 * abs(x - mid)
            if best is None or cost < best[0]:
                best = (cost, float(x))
        out.append(best[1])
        prev = best[1]
    return out


def _slab(poly, z0, z1):
    """A convex outline (x, y) as a solid from z0 to z1."""
    bm = bmesh.new()
    lo, hi = [bm.verts.new((x, y, z0)) for x, y in poly], [bm.verts.new((x, y, z1)) for x, y in poly]
    bm.faces.new(lo[::-1])
    bm.faces.new(hi)
    for i in range(len(poly)):
        j = (i + 1) % len(poly)
        bm.faces.new((lo[i], lo[j], hi[j], hi[i]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return ms._new_obj("ms_tmp_lapslab", bm)


def _cell(x0, x1, y0, y1, out, corners, gap):
    """One part's outline with every joint moved by `out` (out: past the joint,
    minus: short of it). corners: which corners have a joint both ways. There the
    parts on the two sides of the corner reach for the same square, so each
    takes its half, cut across."""
    g = gap / 2
    a, b, c, d = (x0[0] - (out - g) * x0[1], x1[0] + (out - g) * x1[1], y0[0] - (out - g) * y0[1], y1[0] + (out - g) * y1[1])
    if out < 0 or not any(corners):
        return [(a, c), (b, c), (b, d), (a, d)]
    r = 2 * (out - g) + math.sqrt(2) * g  # the leg cut off: the edge then runs g short of the corner itself
    pts = []
    for (x, y), (sx, sy), cut in (((a, c), (1, 1), corners[0]), ((b, c), (-1, 1), corners[1]), ((b, d), (-1, -1), corners[2]), ((a, d), (1, -1), corners[3])):
        if not cut:
            pts.append((x, y))
            continue
        two = [(x + sx * r, y), (x, y + sy * r)]
        pts += two[::-1] if sx * sy > 0 else two  # anticlockwise
    return pts


def _hang(o, down):
    """The level surface that would print in the air with `down` on the plate, mm²."""
    co, tris = ms._world_tris(o)
    cen, nrm, area = ms._tri_data(co, tris)
    d = np.array(down, float)
    return float(area[(nrm @ d > 0.99) & (cen @ d < float((co @ d).max()) - 0.05)].sum())


def _cut(flat, xs, ys, lo, hi, wall, lap, clear, outer):
    """The parts, laid outside down, as [(object, does it print outside down)].
    outer: which color of the checkerboard has its overlap in the outer layer."""
    far = float(max(hi - lo)) + 100
    ex = [(float(lo[0]) - far, 0)] + [(v, 1) for v in xs] + [(float(hi[0]) + far, 0)]  # (where, is it a joint)
    ey = [(float(lo[1]) - far, 0)] + [(v, 1) for v in ys] + [(float(hi[1]) + far, 0)]
    mid, zlo, zhi = float(lo[2]) + OUTER * wall, float(lo[2]) - far, float(hi[2]) + far
    parts = []
    for j in range(len(ey) - 1):
        for i in range(len(ex) - 1):
            x0, x1, y0, y1 = ex[i], ex[i + 1], ey[j], ey[j + 1]
            corners = [x0[1] and y0[1], x1[1] and y0[1], x1[1] and y1[1], x0[1] and y1[1]]
            out = (i + j) % 2 == outer
            keep = _slab(_cell(x0, x1, y0, y1, -lap / 2, corners, clear), zlo, zhi)
            tab = _slab(_cell(x0, x1, y0, y1, lap / 2, corners, clear), *((zlo, mid - ROOM / 2) if out else (mid + ROOM / 2, zhi)))
            ms._fast_bool(keep, tab, "UNION")
            ms._remove(tab)
            ms._fast_bool(keep, flat, "INTERSECT")
            bits = ms._split_loose(keep)
            whole = max(bits, key=ms._volume)
            for b in bits:
                if b is not whole:
                    ms._remove(b)
            parts.append((whole, _hang(whole, (0, 0, -1)) <= _hang(whole, (0, 0, 1))))
    return parts


def split(obj, down, T, vol, clear, name="ms_part"):
    """Cut a flat wall into parts with lap joints. T: 3x3, lays it outside down
    (down is the way its outside looks). Returns ([(object, the way it lies on
    the printer, does it need supports there)], overlap in mm), in obj's own
    place, or None if this wall cannot be split like that. obj stays as it is."""
    A = Matrix(np.asarray(T).tolist()).to_4x4()
    me = obj.data.copy()
    me.transform(A @ obj.matrix_world)
    flat = ms._new_obj("ms_tmp_lapflat", me)
    try:
        co, tris = ms._world_tris(flat)
        co, tris = np.asarray(co, float), np.asarray(tris)
        lo, hi = co.min(0), co.max(0)
        # the wall itself, without a pour plug or anything else that stands on it: the highest level face that is wide
        cen, nrm, area = ms._tri_data(co, tris)
        up = nrm[:, 2] > 0.999
        z, w = np.round(cen[up, 2] - lo[2], 2), area[up]
        level = {float(v): float(w[z == v].sum()) for v in np.unique(z)}
        wall = max(level, key=level.get)
        lap = float(overlap(wall))
        got = _grid(hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2], vol, lap)
        if got is None or got[0] * got[1] < 2:
            return None
        nx, ny, lx, ly = got
        empty = _voids(co, tris, [lo[2] + wall * f for f in (0.2, OUTER + 0.05, 0.85)], lo[:2], hi[:2])
        if hi[2] - lo[2] > wall + 1.0:  # a joint through a pour plug is worse than one through a hole
            empty += 3 * (1 - _voids(co, tris, [lo[2] + wall + 0.6], lo[:2], hi[:2]))
        xs = [float(lo[0]) + v for v in _lines(nx, float(hi[0] - lo[0]), lx, lap, empty.sum(0))]
        ys = [float(lo[1]) + v for v in _lines(ny, float(hi[1] - lo[1]), ly, lap, empty.sum(1))]
        best = None
        for outer in (0, 1):  # the coloring that leaves the least to print in the air
            parts = _cut(flat, xs, ys, lo, hi, wall, lap, clear, outer)
            air = [_hang(b, (0, 0, -1) if flat_ else (0, 0, 1)) for b, flat_ in parts]
            if best is None or sum(air) < sum(best[1]) - 1.0:
                best, drop = (parts, air), best and best[0]
            else:
                drop = parts
            for b, _ in drop or []:
                ms._remove(b)
        out = []
        for (b, flat_), a in zip(*best):
            b.data.transform(A.inverted())
            b.data.update()
            b.name = b.data.name = name
            out.append((b, down if flat_ else tuple(-float(v) for v in down), a > AIR))
        return out, round(lap, 1)
    finally:
        ms._remove(flat)
