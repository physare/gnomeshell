"""The skin that isn't made yet. When the loaded model is the original, the
shell has to clear the rubber that will be brushed over it, so everything
about the outside of the skin (the shell and its cuts, the overhang, the test
slices, the printer fit) works from the surface made here: the original grown
by the planned skin thickness and a little extra clearance. Everything about
the inside (the concrete, air traps, the insert, seam cards, stretch) stays on
the original.

Three things are not a plain offset:
  - the base opening stays open and level: the skin stops at the bottom of the
    original instead of closing underneath it;
  - a pour spout or vent keeps an open end: the skin goes round it, not over it;
  - a gap the skin fills comes out as one closed solid, and a hollow it closes
    over is filled. find_bridges says where."""
import math

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

import mold_shell as ms

FINISHED, ORIGINAL = "finished", "original"
CLEARANCE_MM = 0.5   # judgment: room for a hand-brushed skin that comes out a little thick
LIMITS = {"thickness_mm": ("Skin thickness", 0.5, 30.0), "clearance_mm": ("Extra clearance", 0.0, 10.0)}
NAME = "SKIN"
GRID_FINE, GRID_SPAN = 0.35, 800.0  # the finest grid (mm), and how many steps along the longest side
BRIDGE_RAYS = 60000
BRIDGE_MIN_MM2, BRIDGE_MIN_D2 = 20.0, 4.0  # judgment: spots smaller than this, or than 4 times the skin squared (a pore, the bottom of a crease), aren't listed
HOLLOW_MIN_MM3 = 100.0  # judgment: and so are smaller hollows


def check(v):
    """The choice as it is saved: what the model is, and for an original the
    material the thickness came from, the thickness and the clearance."""
    v = v or {}
    if v.get("model") != ORIGINAL:
        return {"model": FINISHED}
    out = {"model": ORIGINAL, "material": str(v.get("material") or "")}
    for k, (label, lo, hi) in LIMITS.items():
        x = v.get(k, CLEARANCE_MM if k == "clearance_mm" else None)
        try:
            x = float(x)
        except (TypeError, ValueError):
            raise RuntimeError(f"{label} needs a number.")
        if not math.isfinite(x) or not lo <= x <= hi:
            raise RuntimeError(f"{label} must be from {lo:g} to {hi:g} mm.")
        out[k] = round(x, 3)
    return out


def grown(choice):
    """How far the shell's surface sits from the original, mm."""
    return choice["thickness_mm"] + choice["clearance_mm"]


def grid_size(span, d):
    """The grid the skin is worked out on: fine enough to follow a thin skin
    over an edge, coarse enough for a big scan."""
    return max(GRID_FINE, min(span / GRID_SPAN, d / 2.0))


def _snap(obj, tree, d, most):
    """Put every point of the grown surface exactly d from the original. The
    grid alone is up to half a step out on sharp edges and in creases."""
    me = obj.data
    co = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    for i, p in enumerate(co):
        q, _, _, r = tree.find_nearest(p)
        if q is not None and r > 1e-6 and abs(d - r) <= most:
            q = np.array(q)
            co[i] = q + (p - q) * (d / r)
    me.vertices.foreach_set("co", co.ravel())
    me.update()


def grow_spouts(spouts, d):
    """The spouts as the shell has to clear them: with the skin round them."""
    return [dict(s, d=float(s["d"]) + 2 * d) for s in spouts]


def _signed_volume(faces):
    return sum(f.verts[0].co.dot(f.verts[1].co.cross(f.verts[2].co)) for f in faces) / 6.0


def _drop_hollows(obj):
    """Take out the surfaces inside the skin: a hollow it closed over, which
    would leave a loose lump in the shell. Returns [(middle, mm³)]."""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3])
    parts = [p for _, p in ms._pieces_by_area(bm)]
    out = []
    if len(parts) > 1:
        sign = 1.0 if _signed_volume(parts[0]) >= 0 else -1.0
        drop = []
        for p in parts[1:]:
            v = _signed_volume(p) * sign
            if v < 0:
                mid = sum((f.calc_center_median() for f in p), Vector()) / len(p)
                out.append((mid, -v))
                drop += p
            elif v < 1.0:
                drop += p  # a crumb
        if drop:
            bmesh.ops.delete(bm, geom=drop, context="FACES")
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return out


def make(original, d, spouts=(), name=NAME, grid=None):
    """The outside of the skin: the original grown by d mm, open and level at
    the base and at the end of every spout. Returns (object, info). grid: a
    coarser one than usual, for something only looked at."""
    co, tris = ms._world_tris(original)
    tree = BVHTree.FromPolygons(co.tolist(), tris.tolist())
    span, z0 = float(np.ptp(co, axis=0).max()), float(co[:, 2].min())
    grid = max(grid or 0.0, grid_size(span, d))
    obj = ms._offset_solid(original, d, grid, name, merge=0.02)
    hollows = _drop_hollows(obj)
    _snap(obj, tree, d, grid)
    big = span * 4 + 20 * d
    # open and level at the base: nothing below the bottom of the original
    floor = ms._halfspace(Vector((*co[:, :2].mean(0), z0)), Vector((0, 0, 1)), big)
    ms._fast_bool(obj, floor, "INTERSECT")
    ms._remove(floor)
    # and at the end of a spout
    if spouts:
        bm = bmesh.new()
        for s in spouts:
            n = Vector(s["dir"]).normalized()
            deep = d + 2 * grid
            ms._cylinder(bm, Vector(s["top"]) + n * deep / 2, n, s["d"] / 2 + d + 2 * grid, deep, segments=48)
        ends = ms._new_obj("ms_tmp_ends", bm)
        ms._fast_bool(obj, ends, "DIFFERENCE")
        ms._remove(ends)
    ms.mend_closed(obj)
    left = ms._open_edges(obj.data)
    if left or not len(obj.data.polygons):
        ms._remove(obj)
        raise RuntimeError("Could not work out the skin round this model. Try Repair mesh on the Scan tab.")
    obj.hide_render = True
    return obj, {"grid_mm": round(grid, 2), "hollows": hollows}


def find_bridges(original, skin_obj, d, hollows=()):
    """Where the skin closes a gap in the original: two faces that look at each
    other less than two skins apart, so the rubber fills what's between them.
    A plain inside corner isn't one. Returns (places, biggest first, and which
    of the skin's triangles lie over one)."""
    co, tris = ms._world_tris(original)
    a, b, c = co[tris[:, 0]], co[tris[:, 1]], co[tris[:, 2]]
    cr = np.cross(b - a, c - a)
    ar = np.linalg.norm(cr, axis=1)
    ok = ar > 1e-9
    a, b, c, cr, ar = a[ok], b[ok], c[ok], cr[ok], ar[ok]
    nrm = cr / ar[:, None]
    if np.einsum("ij,ij->i", a, cr).sum() < 0:
        nrm = -nrm
    total = float(ar.sum()) / 2
    rng = np.random.default_rng(0)
    pick = rng.choice(len(ar), BRIDGE_RAYS, p=ar / ar.sum())
    r1, r2 = np.sqrt(rng.random(BRIDGE_RAYS)), rng.random(BRIDGE_RAYS)
    pts = a[pick] * (1 - r1)[:, None] + b[pick] * (r1 * (1 - r2))[:, None] + c[pick] * (r1 * r2)[:, None]
    nn = nrm[pick]
    tree = BVHTree.FromPolygons(co.tolist(), tris.tolist())
    mids, gaps = [], []
    for p, n in zip(pts + nn * 1e-3, nn):
        q, m, _, h = tree.ray_cast(p, n, 2 * d)
        if q is not None and m.dot(Vector(n)) < -0.5:
            mids.append(p + n * (h / 2))
            gaps.append(h)
    each = total / BRIDGE_RAYS
    out = []
    kept = np.zeros((0, 3))
    if mids:
        mids, gaps = np.array(mids), np.array(gaps)
        cell = max(d, 2 * math.sqrt(each))
        keys = {}
        for i, k in enumerate(map(tuple, np.floor(mids / cell).astype(int))):
            keys.setdefault(k, []).append(i)
        near = [(x, y, z) for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (-1, 0, 1)]
        seen, groups = set(), []
        for k in keys:
            if k in seen:
                continue
            seen.add(k)
            stack, got = [k], []
            while stack:
                u = stack.pop()
                got += keys[u]
                for s in near:
                    w = (u[0] + s[0], u[1] + s[1], u[2] + s[2])
                    if w in keys and w not in seen:
                        seen.add(w)
                        stack.append(w)
            groups.append(got)
        for g in groups:
            area = len(g) * each / 2  # both sides of the gap were counted
            if len(g) < 4 or area < max(BRIDGE_MIN_MM2, BRIDGE_MIN_D2 * d * d):
                continue
            m = mids[g]
            mid = m[np.argmin(np.linalg.norm(m - np.median(m, axis=0), axis=1))]
            lo, hi = np.percentile(gaps[g], [5, 95])
            out.append({"at": [round(float(x), 1) for x in mid], "gap_mm": [round(float(lo), 1), round(float(hi), 1)], "area_mm2": round(area),
                        "size_mm": round(float(np.ptp(m, axis=0).max()), 1)})
            kept = np.vstack([kept, m])
    for mid, v in hollows:
        if v >= HOLLOW_MIN_MM3:
            out.append({"at": [round(float(x), 1) for x in mid], "hollow_mm3": round(v)})
    out.sort(key=lambda p: -(p.get("area_mm2") or p["hollow_mm3"] ** (2 / 3)))
    sco, stris = ms._world_tris(skin_obj)
    over = np.zeros(len(stris), bool)
    if len(kept):
        from mathutils.kdtree import KDTree
        kd = KDTree(len(kept))
        for i, p in enumerate(kept):
            kd.insert(p, i)
        kd.balance()
        over[:] = [kd.find(p)[2] <= d * 1.15 for p in sco[stris].mean(axis=1)]
    return out, over
