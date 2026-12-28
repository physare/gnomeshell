"""Room for a rigid mother mold to come off.

A flat cut can't free everything: an arm held close to the body keeps hold of
whatever goes in behind it, however the cuts are placed. A rigid piece that
follows the skin in there never comes out. So the skin is made bigger there,
for the shell to go round: everything a piece would have to pass through on
its way off is taken up (mold_shell.Hold says which pieces that is about).
What is left between the skin and the shell is a hollow. It is filled over the
skin with thickened rubber or soft clay before casting, which the report says.

A piece leaves along its pull, so seen from that side it may only reach as far
as the first thing there is: the model is looked at along the pull on a grid,
and what lies behind the first surface belongs to the hollow. The outline is
taken in by what the rubber gives (mold_shell.FLEX_MM), so a piece keeps its
fit everywhere it does come off."""
import math

import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

import mold_shell as ms

NAME = "ROOMY"
CELL, CELLS = 1.0, 240.0  # the finest grid, mm, and how many steps along the model at most
PAST = 0.07               # how far a hollow reaches past the cut, mm
SMALL_MM3 = 50.0          # a hollow smaller than this isn't worth a word


def _first(tree, F, nu, nv, lo, c, top):
    """How far out the model reaches along the pull, over each spot of the grid (-inf: nothing there)."""
    H = np.full((nu, nv), -np.inf)
    d, ray = -F.col[2], tree.ray_cast
    a, b, o = F.col[0] * c, F.col[1] * c, F @ Vector((lo[0], lo[1], top))
    for i in range(nu):
        p = o + a * i
        for j in range(nv):
            hit = ray(p + b * j, d)
            if hit[0] is not None:
                H[i, j] = top - hit[3]
    return H


def _taken_in(H, r):
    """The lowest within r steps all round: the outline moves in by that much."""
    out, k = H.copy(), int(math.ceil(r))
    P = np.pad(H, k, constant_values=-np.inf)
    for i in range(-k, k + 1):
        for j in range(-k, k + 1):
            if (i or j) and i * i + j * j <= r * r + 1e-9:
                np.minimum(out, P[k + i:k + i + H.shape[0], k + j:k + j + H.shape[1]], out=out)
    return out


def _blocks(on, at, step, name):
    """The marked cells of a grid as one solid (at: the middle of the first one)."""
    P = np.pad(on, 1)
    n = np.array(P.shape) + 1
    vid = lambda q: (q[:, 0] * n[1] + q[:, 1]) * n[2] + q[:, 2]  # noqa: E731
    quads = []
    for ax in range(3):
        u, v = [(1, 2), (2, 0), (0, 1)][ax]
        d = np.diff(P.astype(np.int8), axis=ax)
        for s in (-1, 1):
            q = np.argwhere(d == s)  # s > 0: going in, so the face looks back
            q[:, ax] += 1
            e = np.zeros((4, 3), int)
            e[1, u] = e[2, u] = e[2, v] = e[3, v] = 1
            c = [vid(q + e[k]) for k in range(4)]
            quads.append(np.stack(c if s < 0 else c[::-1], 1))
    quads = np.vstack(quads)
    ids, back = np.unique(quads, return_inverse=True)
    co = np.stack([ids // (n[1] * n[2]), ids // n[2] % n[1], ids % n[2]], 1).astype(float)
    me = bpy.data.meshes.new(name)
    me.from_pydata(((co - 1.5) * step + np.array(at)).tolist(), [], back.reshape(-1, 4).tolist())
    return ms._new_obj(name, me)


def _smooth(o, c):
    """One closed surface out of the blocks, with the steps taken off."""
    m = o.modifiers.new("ms_vox", "REMESH")
    m.mode, m.voxel_size = "VOXEL", c * 0.8
    m = o.modifiers.new("ms_soft", "SMOOTH")
    m.factor, m.iterations = 0.5, 3
    bpy.context.view_layer.update()
    me = bpy.data.meshes.new_from_object(o.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    o.modifiers.clear()
    old, o.data = o.data, me
    bpy.data.meshes.remove(old)


def _along(pull):
    """Axes with the pull as the third one."""
    z = Vector([float(x) for x in pull]).normalized()
    x = (Vector((0, 0, 1)).cross(z) if abs(z.z) < 0.99 else Vector((1, 0, 0))).normalized()
    return Matrix((x, z.cross(x), z)).transposed()


def volume(tree, spec, pts, steps=70):
    """About how much join would fill for one piece, mm³, without making it:
    what is empty behind the first surface seen along the pull, up to the cuts.
    pts: points all over the model. steps: along its longest side."""
    F, z0, ray = _along(spec["pull"]), float(pts[:, 2].min()), tree.ray_cast
    q = pts @ np.array(F)
    lo, hi = q.min(0), q.max(0)
    c = max(CELL, float((hi - lo).max()) / steps)
    lo, hi = lo + 0.5 * c, hi + c
    H = _first(tree, F, *(max(1, int(math.ceil((hi[k] - lo[k]) / c))) for k in (0, 1)), lo, c, float(hi[2]))
    # join takes the outline in by a step of its own finer grid, and stays that far under the surface
    step = max(CELL, 0.4 * ms.FLEX_MM, float(np.ptp(pts, axis=0).max()) / CELLS)
    less, share = _taken_in(H, 1.0), min(1.0, step / c)
    d, runs = -F.col[2], []
    for i, j in np.argwhere(np.isfinite(H)):
        o, h, deep = F @ Vector((lo[0] + i * c, lo[1] + j * c, 0.0)), float(hi[2]), 0  # deep: how many bodies of the model it is inside
        while h > lo[2]:
            hit = ray(o + F.col[2] * h, d)
            to = float(lo[2]) if hit[0] is None else h - hit[3]
            if not deep and min(h, H[i, j]) > to and h < hi[2]:
                runs.append((i, j, to, min(h, float(H[i, j]))))
            if hit[0] is None:
                break
            deep, h = max(0, deep + (1 if hit[1].dot(d) < 0 else -1)), to - 1e-3 * c
    if not runs:
        return 0.0
    r = np.array(runs)
    n = np.maximum(1, np.ceil((r[:, 3] - r[:, 2]) / c)).astype(int)
    k = np.repeat(np.arange(len(r)), n)
    each = (r[:, 3] - r[:, 2]) / n
    at = r[k, 2] + (np.arange(len(k)) - np.repeat(np.cumsum(n) - n, n) + 0.5) * each[k]
    P = np.stack([lo[0] + r[k, 0] * c, lo[1] + r[k, 1] * c, at], 1) @ np.array(F).T
    inside = ms.cells_mask(P, spec.get("cells") or [spec.get("hs") or []]) & (P[:, 2] > z0)
    i, j = r[k, 0].astype(int), r[k, 1].astype(int)
    part = np.where(at < less[i, j] - step, 1.0, np.where(at < H[i, j] - step, 1.0 - share, 0.0))
    return float((each[k] * part)[inside].sum()) * c * c


def _hollow(co, tree, pull, hs, c, flex, wide=False):
    """What one block of a piece would have to pass through, as a solid, or None."""
    F = _along(pull)
    q = co @ np.array(F)
    lo, hi = q.min(0) - 2 * c, q.max(0) + 2 * c
    nu, nv, nh = (int(math.ceil((hi[k] - lo[k]) / c)) + 1 for k in range(3))
    H = _taken_in(_first(tree, F, nu, nv, lo, c, float(hi[2])), max(1.0, 0.4 * flex / c) if flex else 0)
    if wide:  # nothing may be left to catch: past an edge the hollow goes a step further out
        P = np.pad(H, 1, constant_values=-np.inf)
        most = np.max([P[1 + i:P.shape[0] - 1 + i, 1 + j:P.shape[1] - 1 + j] for i in (-1, 0, 1) for j in (-1, 0, 1)], axis=0)
        H = np.where(most - np.where(np.isfinite(H), H, -1e9) > 3 * c, most, H)
    h = lo[2] + np.arange(nh) * c
    on = h[None, None, :] < H[:, :, None] - c
    # a little over the cuts, to be trimmed exactly there
    U, V, W = np.meshgrid(lo[0] + np.arange(nu) * c, lo[1] + np.arange(nv) * c, h, indexing="ij", sparse=True)
    R = np.array(F)
    for pt, n in hs:
        if ms.bent(pt, n):  # only where it matters: the places are worked out one by one
            i = np.argwhere(on)
            at = np.stack([U.ravel()[i[:, 0]], V.ravel()[i[:, 1]], W.ravel()[i[:, 2]]], 1) @ R.T
            on[tuple(i.T)] = ms.past_cut(at, pt, n) > -2 * c
            continue
        m = np.array(n, float) / np.linalg.norm(n)
        a = R.T @ m
        on &= U * a[0] + V * a[1] + W * a[2] - float(np.array(pt, float) @ m) > -2 * c
    if not on.any():
        return None
    o = _blocks(on, lo, c, "ms_tmp_hollow")
    _smooth(o, c)
    o.data.transform(F.to_4x4())
    o.data.update()
    if not len(o.data.polygons):
        ms._remove(o)
        return None
    pad = 10 * c + 5
    # a hair past the cuts: a wall lying exactly in the plane the shell is cut along leaves the cutting unsure
    past = [((np.array(pt, float) - PAST * np.array(n, float) / np.linalg.norm(n)).tolist(), n) for pt, n in hs]
    block = ms._region(past, co.min(0) - pad * np.array((1, 1, 0)), co.max(0) + pad, "ms_tmp_block")
    ms._fast_bool(o, block, "INTERSECT")
    ms._remove(block)
    return o


def join(outer, specs, flex=ms.FLEX_MM, progress=None, name=NAME, finest=CELL, held=None, wide=False, bare=None):
    """The outside of the skin with room behind whatever holds a piece:
    (object, what was done), or (outer, []) when every piece comes off as it
    is. What was done, a piece each: its number from 1, how deep it hooked,
    where, and the volume to fill (None: no room could be made). finest: a
    coarser grid, for something only looked at. held: what holds each piece,
    where that is known already. wide: a step further out past every edge.
    bare: the skin without its rubber edges, when outer has them on."""
    held = ms.held_pieces(outer, specs, None, bare) if held is None else held
    if not any(held):
        return outer, []
    me = outer.data.copy()
    me.transform(outer.matrix_world)
    o, out = ms._new_obj(name, me), []
    co, tris = ms._world_tris(outer)
    co = np.asarray(co, float)
    c = max(finest, float(np.ptp(co, axis=0).max()) / CELLS)
    tree = BVHTree.FromPolygons(co.tolist(), np.asarray(tris).tolist())
    for k, (spec, why) in enumerate(zip(specs, held), 1):
        if why is None:
            continue
        if progress:
            progress(f"Making room for mother mold {k} to come off")
        was = ms._volume(o)
        for hs in spec.get("cells") or [spec.get("hs") or []]:
            part = _hollow(co, tree, spec["pull"], hs, c, flex, wide)
            if part is not None:
                if len(part.data.polygons):
                    ms._fast_bool(o, part, "UNION")
                ms._remove(part)
        # where parts of the model run into one another, the union takes more volume away than the hollow adds
        added = volume(tree, spec, co) if ms.buried(co, np.asarray(tris)).any() else ms._volume(o) - was
        out.append(dict(why, piece=k, fill_mm3=round(max(0.0, added))))
    ms.mend_closed(o)
    if ms._open_edges(o.data) or not len(o.data.polygons):  # better the shell as it was than one that isn't closed
        ms._remove(o)
        return outer, [dict(q, fill_mm3=None) for q in out]
    o.hide_render = True
    return o, out


def words(info):
    """What to say about it, a sentence for each kind."""
    out, made = [], [q for q in info if q["fill_mm3"] is not None and q["fill_mm3"] >= SMALL_MM3]
    left = [q for q in info if q["fill_mm3"] is None]
    if made:
        n, one = [str(q["piece"]) for q in made], len(made) == 1
        out.append(f"Mother mold {' and '.join([', '.join(n[:-1])] * (len(n) > 1) + n[-1:])} would hook up to {max(q['depth_mm'] for q in made)} mm behind {ms.behind(made)}, so "
                   f"{'it leaves' if one else 'they leave'} a hollow there and {'pulls' if one else 'pull'} straight off. Fill about {max(1, round(sum(q['fill_mm3'] for q in made) / 1000))} cm³ "
                   "over the skin with thickened rubber or soft clay. A cut nearer the hook makes it smaller.")
    if left:
        n = [str(q["piece"]) for q in left]
        out.append(f"Mother mold {', '.join(n)} cannot pull straight off: it hooks up to {max(q['depth_mm'] for q in left)} mm behind {ms.behind(left)}. Split that piece or change its arrow.")
    return out
