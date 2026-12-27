"""Splits a flat wall that is too big for the printer, with glued lap joints.

A wall a few millimeters thick has no room for pegs, and a plain cut leaves only
its own thickness to glue. Here the two parts overlap: at the joint one part
keeps the outer layer of the wall and the next one the inner layer, so the glue
holds over the whole overlap, the parts find their own place, and a leak has to
turn two corners.

The parts of a wall lie like a checkerboard. Every other one has its overlap in
the outer layer on all its joints and prints outside down; those between have it
in the inner layer and print inside down. So no overlap ever hangs in the air on
the printer, and the wall goes together with the outer ones laid down first.

A base is thicker, and wider below than above, so an overlap would hang in the
air either way up. Its parts meet edge to edge instead, all in one plane on the
table, and a strip glued into a channel in their inner face reaches over each
joint (split_base). Every part and every strip prints flat."""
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
STRIP_MIN = 2.0  # the least that has to be left of a strip where the original sinks into the base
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


def _lines(n, e, most, lap, empty, reach=None, least=None):
    """Where n parts meet along a side e long: near even, moved off the holes
    where the parts still fit. empty: how much is missing at each mm. reach: how
    far from the middle the joint goes (half the overlap). least: the smallest part, at an end and between two joints."""
    if n < 2:
        return []
    half, out, prev = lap / 2, [], 0.0
    reach, (end, inner) = half if reach is None else reach, least or (lap + 1, lap + 1)
    run = np.concatenate([[0.0], np.cumsum(empty)])
    for k in range(1, n):
        room = lambda parts: most - half if parts == 1 else (most - half) + (parts - 1) * (most - lap)  # noqa: E731  (an end part overlaps on one side only)
        hi = min(prev + (most - half if k == 1 else most - lap), e - end - (n - k - 1) * inner)
        lo = max(prev + (end if k == 1 else inner), e - room(n - k))
        mid = min(max(e * k / n, lo), hi)
        best = None
        for x in np.append(np.arange(lo, hi + 1e-6, 1.0), mid):
            a, b = (int(np.clip(v, 0, len(empty))) for v in (x - reach - AWAY, x + reach + AWAY))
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


def _strip_ends(a, b, cross, most, reach, empty):
    """Where a strip from a to b is cut to fit the printer: never over a joint
    that crosses it (cross), and off the holes. empty: as in _lines, from a."""
    out, prev = [], a
    while b - prev > most:
        n = math.ceil((b - prev) / most)  # as even as it goes, with no scrap left at the end
        ok = [x for x in np.arange(max(prev + reach, b - (n - 1) * most), min(prev + most, b - reach) + 1e-6, 1.0) if all(abs(x - c) >= reach + 5.0 for c in cross)] or \
            [x for x in np.arange(prev + reach, min(prev + most, b - 10.0) + 1e-6, 1.0) if all(abs(x - c) >= reach + 5.0 for c in cross)]
        if not ok:
            return None
        want = prev + (b - prev) / n
        gone = lambda x: float(empty[int(max(0, x - a - 5)):int(x - a + 6)].sum())  # noqa: E731
        prev = float(min(ok, key=lambda x: gone(x) + 0.05 * abs(x - want)))
        out.append(prev)
    return out


def _made(solid, name, back):
    """The one body a cut leaves, put back where the base stands."""
    bits = ms._split_loose(solid)
    whole = max(bits, key=ms._volume)
    for b in bits:
        if b is not whole:
            ms._remove(b)
    whole.data.transform(back)
    whole.data.update()
    whole.name = whole.data.name = name
    return whole


def split_base(obj, T, plate, top, vol, clear):
    """Cut a base into parts that meet edge to edge, with a strip in a channel
    over each joint. T: 3x3, lays it outside down. plate: how thick the plate
    under the channel is; top: how high the inner face lies, without a pour plug.
    Returns (parts, strips, how far a strip reaches past the joint, in mm), or
    None if this base cannot be split like that. obj stays as it is."""
    A = Matrix(np.asarray(T).tolist()).to_4x4()
    me = obj.data.copy()
    me.transform(A @ obj.matrix_world)
    flat = ms._new_obj("ms_tmp_lapflat", me)
    made = []
    try:
        co, tris = ms._world_tris(flat)
        co, tris = np.asarray(co, float), np.asarray(tris)
        lo, hi = co.min(0), co.max(0)
        z0, size = float(lo[2]), hi - lo
        # the thinnest a strip would be: where the original sinks in
        cen, nrm, area = ms._tri_data(co, tris)
        floor = (nrm[:, 2] > 0.999) & (cen[:, 2] > z0 + 0.1) & (np.abs(cen[:, 2] - z0 - plate) > 0.02)
        z, w = cen[floor, 2] - z0, area[floor]
        if float(z[w > 0.01].min(initial=top)) < plate + STRIP_MIN:
            return None
        reach = float(overlap(plate))
        got = _grid(size[0], size[1], size[2], vol, 0.0)
        if got is None or got[0] * got[1] < 2:
            return None
        nx, ny, lx, ly = got
        least = (reach + 10.0, 2 * reach + 10.0)  # something left beside the strip, or between two
        if any(n > 1 and e < 2 * least[0] + (n - 2) * least[1] for n, e in ((nx, size[0]), (ny, size[1]))):
            return None
        empty = _voids(co, tris, [z0 + 0.5, z0 + 0.5 * plate, z0 + 0.5 * (plate + top)], lo[:2], hi[:2])
        stands = 1 - _voids(co, tris, [z0 + top + 0.6], lo[:2], hi[:2]) if size[2] > top + 1.0 else 0 * empty
        empty += 3 * stands  # a joint through a pour plug is worse than one through a hole
        xs = [float(lo[0]) + v for v in _lines(nx, float(size[0]), lx, 0.0, empty.sum(0), reach, least)]
        ys = [float(lo[1]) + v for v in _lines(ny, float(size[1]), ly, 0.0, empty.sum(1), reach, least)]
        far, g, most = float(size.max()) + 100, clear / 2, max(vol[0], vol[1]) - EDGE
        back, mid, zlo, zhi = A.inverted(), z0 + plate, z0 - far, float(hi[2]) + far
        band = lambda m, c, o: m[int(max(0, c - reach - o)):int(c + reach - o) + 1]  # noqa: E731
        box = lambda x0, x1, y0, y1, a, b: _slab([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], a, b)  # noqa: E731
        if any(band(stands.T, x, float(lo[0])).any() for x in xs) or any(band(stands, y, float(lo[1])).any() for y in ys):
            return None  # no way round the plug: a strip would take a slice of it
        # the strips: along x's joints from edge to edge, those along y's between them
        spans, w0, w1 = [], lo[:2] - 1.0, hi[:2] + 1.0
        for x in xs:
            cuts = _strip_ends(float(lo[1]), float(hi[1]), ys, most, reach, band(empty.T, x, float(lo[0])).sum(0))
            if cuts is None:
                return None
            at = [float(w0[1])] + cuts + [float(w1[1])]
            spans += [(x - reach + g, x + reach - g, a + (ROOM / 2 if k else 0), b - (ROOM / 2 if k < len(cuts) else 0)) for k, (a, b) in enumerate(zip(at, at[1:]))]
        for y in ys:
            at = [float(w0[0])] + xs + [float(w1[0])]
            for k, (a, b) in enumerate(zip(at, at[1:])):
                spans.append((a + (reach + g if k else 0), b - (reach + g if k < len(xs) else 0), y - reach + g, y + reach - g))
        ex, ey = [float(lo[0]) - far] + xs + [float(hi[0]) + far], [float(lo[1]) - far] + ys + [float(hi[1]) + far]
        channels = [box(x - reach - g, x + reach + g, float(lo[1]) - far, float(hi[1]) + far, mid - ROOM, zhi) for x in xs] + \
            [box(float(lo[0]) - far, float(hi[0]) + far, y - reach - g, y + reach + g, mid - ROOM, zhi) for y in ys]
        try:
            for j in range(ny):
                for i in range(nx):
                    o = box(ex[i] + ROOM / 2, ex[i + 1] - ROOM / 2, ey[j] + ROOM / 2, ey[j + 1] - ROOM / 2, zlo, zhi)
                    ms._fast_bool(o, flat, "INTERSECT")
                    for c in channels:
                        ms._fast_bool(o, c, "DIFFERENCE")
                    made.append(_made(o, "ms_part", back))
            for s in spans:
                o = box(*s, mid, zhi)
                ms._fast_bool(o, flat, "INTERSECT")
                made.append(_made(o, "ms_strip", back))
        finally:
            for c in channels:
                ms._remove(c)
        return made[:nx * ny], made[nx * ny:], round(reach, 1)
    finally:
        ms._remove(flat)
