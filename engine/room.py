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
NOOK, NOOK_CELL = 8.0, 0.4  # how far round a held spot a nook is filled, and the finest grid for it, mm
NOOK_DEEP = 40.0          # judgment: how far the filling of a place that still catches goes down, against the pull: ending short of the surface it would be a ledge itself
NOOK_SPOTS = 6000         # spots of a piece looked at to find its nooks
TURNS = 6                 # how often the hollows are filled at most
HELPS = 0.9               # judgment: another filling that leaves more than this share of what was held is not worth its rubber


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


def _where(on):
    """np.argwhere, in half the time on a grid of millions."""
    return np.stack(np.unravel_index(np.flatnonzero(on), on.shape), 1)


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
            q = _where(d == s)  # s > 0: going in, so the face looks back
            q[:, ax] += 1
            e = np.zeros((4, 3), int)
            e[1, u] = e[2, u] = e[2, v] = e[3, v] = 1
            c = [vid(q + e[k]) for k in range(4)]
            quads.append(np.stack(c if s < 0 else c[::-1], 1))
    quads = np.vstack(quads)
    ids, back = np.unique(quads, return_inverse=True)
    co = np.stack([ids // (n[1] * n[2]), ids // n[2] % n[1], ids % n[2]], 1).astype(float)
    me, k = bpy.data.meshes.new(name), len(quads)
    me.vertices.add(len(co))
    me.vertices.foreach_set("co", ((co - 1.5) * step + np.array(at)).astype(np.float32).ravel())
    me.loops.add(4 * k)
    me.loops.foreach_set("vertex_index", back.ravel().astype(np.int32))
    me.polygons.add(k)
    me.polygons.foreach_set("loop_start", np.arange(0, 4 * k, 4, dtype=np.int32))
    me.update(calc_edges=True)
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


def _hollow(co, tree, pull, hs, c, flex, wide=False, only=None):
    """What one block of a piece would have to pass through: (a solid, or None,
    and about how much of it is empty now, mm3).
    only: (least, most) seen along the pull, for a nook instead of all of it."""
    F = _along(pull)
    q = co @ np.array(F)
    lo, hi = q.min(0) - 2 * c, q.max(0) + 2 * c
    if only is not None:
        lo, hi[:2] = np.maximum(lo, only[0]), np.minimum(hi[:2], only[1][:2])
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
            i = _where(on)
            at = np.stack([U.ravel()[i[:, 0]], V.ravel()[i[:, 1]], W.ravel()[i[:, 2]]], 1) @ R.T
            on[tuple(i.T)] = ms.past_cut(at, pt, n) > -2 * c
            continue
        m = np.array(n, float) / np.linalg.norm(n)
        a = R.T @ m
        on &= U * a[0] + V * a[1] + W * a[2] - float(np.array(pt, float) @ m) > -2 * c
    if not on.any():
        return None, 0.0
    cells = _where(on)
    P = (lo + cells * c) @ R.T
    # nothing to trim where no cut, nor the bench, comes near
    near = P[:, 2].min() < co[:, 2].min() + 2 * c or any((ms.past_cut(P, pt, n) / np.linalg.norm(n)).min() < 2 * c for pt, n in hs)
    o = _blocks(on, lo, c, "ms_tmp_hollow")
    _smooth(o, c)
    o.data.transform(F.to_4x4())
    o.data.update()
    if not len(o.data.polygons):
        ms._remove(o)
        return None, 0.0
    if not near:
        return o, _empty(tree, F, cells, lo, c, hs)
    pad = 10 * c + 5
    # a hair past the cuts: a wall lying exactly in the plane the shell is cut along leaves the cutting unsure
    past = [((np.array(pt, float) - PAST * np.array(n, float) / np.linalg.norm(n)).tolist(), n) for pt, n in hs]
    block = ms._region(past, co.min(0) - pad * np.array((1, 1, 0)), co.max(0) + pad, "ms_tmp_block")
    ms._fast_bool(o, block, "INTERSECT")
    ms._remove(block)
    if not len(o.data.polygons):
        ms._remove(o)
        return None, 0.0
    return o, _empty(tree, F, cells, lo, c, hs)


def _empty(tree, F, cells, lo, c, hs, most=3000):
    """About how much of these grid cells is outside the model, up to the cuts, mm3."""
    each = max(1, len(cells) // most)
    P = (np.array(lo) + cells[::each] * c) @ np.array(F).T
    P, d, out = P[ms.cells_mask(P, [hs])], F.col[2], 0
    for p in P.tolist():
        inside, p = False, Vector(p)
        for _ in range(64):
            hit = tree.ray_cast(p, d)
            if hit[0] is None:
                break
            inside, p = not inside, hit[0] + d * 2e-3
        out += not inside
    return out * each * c ** 3


def _nooks(H, spec):
    """Where a piece is still held, seen along its pull: boxes [(least, most)], none in front of another."""
    cells = spec.get("cells") or [spec.get("hs") or []]
    pick, on, _ = H.spots(ms.cells_mask(H.cen + H.nrm * 0.1, cells), spec["pull"], NOOK_SPOTS)
    return _round(H.cen[pick[on]], spec["pull"])


def _round(at, pull, deep=NOOK):
    """The boxes round these places, seen along a pull: [(least, most)], none in front of another. deep: how far down they go."""
    out = [(p - (NOOK, NOOK, deep), p + NOOK) for p in np.asarray(at, float).reshape(-1, 3) @ np.array(_along(pull))]
    k = 0
    while k < len(out):  # boxes that meet become one
        j = next((j for j in range(k + 1, len(out)) if (out[k][0] <= out[j][1])[:2].all() and (out[j][0] <= out[k][1])[:2].all()), None)
        if j is None:
            k += 1
        else:
            b = out.pop(j)
            out[k], k = (np.minimum(out[k][0], b[0]), np.maximum(out[k][1], b[1])), 0
    return out


def join(outer, specs, flex=ms.FLEX_MM, progress=None, name=NAME, finest=CELL, held=None, wide=False, bare=None, nooks=None, spots=None):
    """The outside of the skin with room behind whatever holds a piece:
    (object, what was done), or (outer, []) when every piece comes off as it
    is. What was done, a piece each: its number from 1, how deep it hooked,
    where, and the volume to fill (None: no room could be made). finest: a
    coarser grid, for something only looked at. held: what holds each piece,
    where that is known already. wide: a step further out past every edge.
    nooks: outer's Hold, to fill only round the spots that are held, on a finer grid.
    spots: or those places themselves, a list for each piece. bare: the skin without its rubber edges, when outer has them on."""
    held = ms.held_pieces(outer, specs, None, bare, flex) if held is None else held
    if not any(held):
        return outer, []
    co, tris = ms.outside(outer)  # as one body, so what a hollow adds is what the union adds
    if ms.buried(*ms._world_tris(outer)).any():
        me = bpy.data.meshes.new(name)
        me.from_pydata(co.tolist(), [], np.asarray(tris).tolist())
    else:
        me = outer.data.copy()
        me.transform(outer.matrix_world)
    o, out, hollows = ms._new_obj(name, me), [], []
    try:
        return _filled(o, out, hollows, outer, co, tris, specs, held, flex, progress, finest, wide, nooks, spots)
    except BaseException:  # stopped on the way (server.job_held_filled gives way to other work): nothing stays behind
        for q in hollows + [o]:
            ms._remove(q)
        raise


def _filled(o, out, hollows, outer, co, tris, specs, held, flex, progress, finest, wide, nooks, spots):
    co = np.asarray(co, float)
    c = max(finest, float(np.ptp(co, axis=0).max()) / CELLS)
    tree = BVHTree.FromPolygons(co.tolist(), np.asarray(tris).tolist())
    for k, (spec, why) in enumerate(zip(specs, held), 1):
        if why is None:
            continue
        if progress:
            progress(f"Making room for mother mold {k} to come off")
        empty = 0.0
        for hs in spec.get("cells") or [spec.get("hs") or []]:
            for only in _round(spots[k - 1], spec["pull"], NOOK_DEEP) if spots is not None else [None] if nooks is None else _nooks(nooks, spec):
                part, more = _hollow(co, tree, spec["pull"], hs, c, flex, wide) if only is None else _hollow(co, tree, spec["pull"], hs, max(NOOK_CELL, c / 3), 0.0, wide, only)
                if part is not None:
                    hollows.append(part)
                    empty += more
        out.append(dict(why, piece=k, fill_mm3=empty))
    was = ms._facts(o.data)[0]
    now, _, closed = ms._join_all(o, hollows)
    if not closed and ms.mend_closed(o) or not len(o.data.polygons):  # better the shell as it was than one that isn't closed
        ms._remove(o)
        return outer, [dict(q, fill_mm3=None) for q in out]
    # what it takes is exact for all of them together; each piece has its share of that
    whole = sum(q["fill_mm3"] for q in out)
    for q in out:
        q["fill_mm3"] = round(max(0.0, now - was) * (q["fill_mm3"] / whole if whole else 1 / len(out)))  # none seen: hollows narrower than the grid
    o.hide_render = True
    return o, out


def clear(outer, specs, flex=ms.FLEX_MM, progress=None, name=NAME, finest=CELL, bare=None):
    """join as often as it takes: once the hollows are filled, the nooks that
    still hold a piece are, too narrow for the first grid, and what a filling
    itself holds back, until every piece comes off or another filling no longer
    helps. Returns (object, what was done), a piece each as in join, with the
    filling of every turn added up, and "left": what still holds it after that,
    or None. The advice, the preview, the build and the Cuts tab all go by this."""
    kept, o, done = {}, outer, {}
    held = ms.held_pieces(outer, specs, kept, bare, flex)
    for turn in range(TURNS):
        if not any(held):
            break
        try:
            q, info = join(o, specs, flex, progress, name, finest, held, nooks=next(iter(kept.values())) if turn else None)
        except BaseException:
            if o is not outer:
                ms._remove(o)
            raise
        still = held if q is o else ms.held_pieces(q, specs, kept, bare, flex)
        if turn and (q is o or _much(still) > HELPS * _much(held)):  # it only takes up more rubber
            if q is not o:
                ms._remove(q)
            break
        for r in info:
            had = done.get(r["piece"])
            done[r["piece"]] = dict(had or r, fill_mm3=None if r["fill_mm3"] is None else r["fill_mm3"] + (had["fill_mm3"] if had else 0))
        if q is o:
            break
        if o is not outer:
            ms._remove(o)
        o, held = q, still
    if o is not outer:
        o.name = name
    return o, [dict(done[k], left=held[k - 1]) for k in sorted(done)]


def _much(held):
    """How much holds these pieces: the surface that is held, mm2."""
    return sum(h["area_mm2"] for h in held if h)


def words(info):
    """What to say about it, a sentence for each kind."""
    stay = [q for q in info if q.get("left") and q["fill_mm3"] is not None]
    left = [q for q in info if q["fill_mm3"] is None]
    out, made = [], [q for q in info if q["fill_mm3"] is not None and q["fill_mm3"] >= SMALL_MM3 and not q.get("left")]
    if made:
        n, one = [str(q["piece"]) for q in made], len(made) == 1
        out.append(f"Mother mold {' and '.join([', '.join(n[:-1])] * (len(n) > 1) + n[-1:])} would hook up to {max(q['depth_mm'] for q in made)} mm behind {ms.behind(made)}, so "
                   f"{'it leaves' if one else 'they leave'} a hollow there and {'pulls' if one else 'pull'} straight off. Fill about {max(1, round(sum(q['fill_mm3'] for q in made) / 1000))} cm³ "
                   "over the skin with thickened rubber or soft clay. A cut nearer the hook makes it smaller.")
    if stay:  # filled, and still not free
        n, one = [str(q["piece"]) for q in stay], len(stay) == 1
        out.append(f"Mother mold {' and '.join([', '.join(n[:-1])] * (len(n) > 1) + n[-1:])} {'does' if one else 'do'} not pull straight off, even with about {max(1, round(sum(q['fill_mm3'] for q in stay) / 1000))} cm³ filled over the skin: "
                   f"{'it still hooks' if one else 'they still hook'} up to {max(q['left']['depth_mm'] for q in stay)} mm behind {ms.behind([q['left'] for q in stay])}. Split {'that piece' if one else 'those pieces'} or change {'its arrow' if one else 'their arrows'}.")
    if left:
        n = [str(q["piece"]) for q in left]
        out.append(f"Mother mold {', '.join(n)} cannot pull straight off: it hooks up to {max(q['depth_mm'] for q in left)} mm behind {ms.behind(left)}. Split that piece or change its arrow.")
    return out
