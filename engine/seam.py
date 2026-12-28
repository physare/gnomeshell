"""Seam cards: a thin printed card that stands straight out from the model,
its inner edge shaped to sit flush against the surface, running up from the
bottom. The latex goes over the model and the card together, which leaves a
flap that opens so the skin can come off.

A card can also lean, up to level, to follow an arm or a leg (lean_solid). It
lies in one plane, and so does the line it meets the model along: that line is
where the plane cuts the surface (follow)."""
import math

import bpy
import bmesh
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

import keepoff
import limbs
import mold_shell as ms
import split as sp

EZ = Vector((0, 0, 1))


def _frame(out_dir):
    out = Vector((out_dir[0], out_dir[1], 0.0))
    if out.length < 1e-6:
        out = Vector((1, 0, 0))
    out.normalize()
    n = EZ.cross(out).normalized()  # the card's face points this way
    return out, n


def _box(bm, origin, out, n, a0, a1, z0, z1, c0, c1):
    """A block in the card's frame: a along out, z up, c along n."""
    vs = []
    for a in (a0, a1):
        for z in (z0, z1):
            for c in (c0, c1):
                vs.append(bm.verts.new(origin + out * a + EZ * z + n * c))
    # vertex index = ia*4 + iz*2 + ic
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    for f in faces:
        bm.faces.new([vs[i] for i in f])


def _prism(bm, origin, out, n, ac, z0, z1, up=EZ):
    """A solid standing from z0 to z1 on the outline ac: (a, c) points, a along
    out, c along n, going round anticlockwise seen from above. up: the way it
    stands, for a card that leans."""
    lo = [bm.verts.new(origin + out * a + n * c + up * z0) for a, c in ac]
    hi = [bm.verts.new(origin + out * a + n * c + up * z1) for a, c in ac]
    k = len(ac)
    for i in range(k):
        j = (i + 1) % k
        bm.faces.new([lo[i], lo[j], hi[j], hi[i]])
    bm.faces.new(hi)
    bm.faces.new(lo[::-1])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])


def card_solid(latex_obj, point, out_dir, top, width=50.0, thick=0.56, gap=0.0, rim_w=0.0, rim_t=2.0, name="ms_tmp_card", bottom=None):
    """The card as a solid, in place against the model. point: where on the
    surface it goes; out_dir: which way it stands out (made level); top: the
    height of its top edge; bottom: where it starts, for a card along an arm or
    a raised leg (left out, it stands on the floor). Returns (card, info)."""
    out, n = _frame(out_dir)
    co, tris = ms._world_tris(latex_obj)
    z0 = float(co[:, 2].min())
    if bottom is not None:
        z0 = max(z0, min(float(bottom), float(co[:, 2].max()) - 5.0))
    top = max(z0 + 5.0, min(float(top), float(co[:, 2].max())))
    P = Vector(point)
    origin = Vector((P.x, P.y, 0.0))
    rel = co - np.array(origin)
    a = rel @ np.array(out)
    c = rel @ np.array(n)
    # how far the model reaches out along the card, over the card's height
    near = (np.abs(c) < max(2.0, thick)) & (co[:, 2] >= z0 - 0.01) & (co[:, 2] <= top + 0.01)
    reach = float(a[near].max()) if near.any() else float((P - origin).dot(out))
    a0 = float(np.median(a))  # start from the middle of the model, so the card meets it all the way up
    a0 = min(a0, reach - 1.0)
    a1 = reach + float(gap) + float(width)
    # the card with its stiff edge as one solid: a boolean union of a card this
    # thin and the edge strip comes out torn
    t2 = thick / 2
    ac = [(a0, -t2), (a1, -t2), (a1, t2), (a0, t2)]
    if rim_w > 0 and rim_t > thick:
        ar, r2 = max(a0 + 1.0, a1 - min(rim_w, width)), rim_t / 2
        ac = [(a0, -t2), (ar, -t2), (ar, -r2), (a1, -r2), (a1, r2), (ar, r2), (ar, t2), (a0, t2)]
    bm = bmesh.new()
    _prism(bm, origin, out, n, ac, z0, top)
    card = ms._new_obj(name, bm)
    # take the model (grown by the gap) out of it, so the inner edge follows the surface
    if gap > 0:
        span = float(np.ptp(co, axis=0).max())
        cutter = ms._offset_solid(latex_obj, float(gap), max(0.25, min(gap / 2, span / 500.0)), "ms_tmp_cardgap")
    else:
        me = latex_obj.data.copy()
        me.transform(latex_obj.matrix_world)
        cutter = ms._new_obj("ms_tmp_cardcut", me)
    # the careful (Exact) boolean: the quick one flattens a card this thin into
    # long triangles that run through it from face to face
    ms._apply_booleans(card, [cutter], "DIFFERENCE")
    ms._remove(cutter)
    # keep only the card itself: bits left inside hollows of the model go
    bm = bmesh.new()
    bm.from_mesh(card.data)
    parts = [p for _, p in ms._pieces_by_area(bm)]  # (area, faces), biggest first
    if len(parts) > 1:
        def outer(part):
            return max((v.co - origin).dot(out) for f in part for v in f.verts)
        keep = max(parts, key=lambda p: (outer(p), len(p)))
        drop = [f for p in parts if p is not keep for f in p]
        bmesh.ops.delete(bm, geom=drop, context="FACES")
        loose = [v for v in bm.verts if not v.link_faces]
        if loose:
            bmesh.ops.delete(bm, geom=loose, context="VERTS")
    ms._drop_loose_bits(bm)  # and close any pinhole the boolean left
    bm.to_mesh(card.data)
    bm.free()
    card.data.update()
    info = {"point": [float(x) for x in P], "out": [float(x) for x in out], "top": round(top, 1), "bottom": round(z0, 1),
            "width": float(width), "reach": round(reach, 1), "thick": float(thick)}
    return card, info


LEAST_FLAP_MM = 5.0  # judgment: a flap narrower than this can't be held or brushed
SHORT = "The card cannot reach along the whole line there. Make it shorter, or cut that opening by hand."
BLOCKED = "Another part of the model, or the bench, is in the card's way, so the skin would not open along the whole line. Turn it, or cut that opening by hand."


def lean_frame(out_dir, along):
    """(out, face normal, along), square to each other, for a card that runs along `along`."""
    t = Vector(along).normalized()
    o = Vector(out_dir)
    o = o - t * o.dot(t)
    if o.length < 1e-6:
        raise RuntimeError("The card has to stand out from the model, not along it.")
    o.normalize()
    return o, t.cross(o).normalized(), t


def follow(co, tris, point, along, out_dir, back, ahead):
    """The line a leaning card meets the model along: where its plane cuts the
    surface, from `back` behind the point to `ahead` in front of it, or to the
    bench. (points, how far behind and in front it got; all the way when it
    ends at the bench), or None if the surface isn't there."""
    o, n, t = lean_frame(out_dir, along)
    P, T = np.array(point, float), np.array(t)
    slack, best = max(1.0, 0.03 * (back + ahead)), None
    for q in outlines(co, tris, P, n):
        d = np.linalg.norm(q - P, axis=1)
        k = int(np.argmin(d))
        if best is None or d[k] < best[0]:
            best = (float(d[k]), q, k)
    if best is None or best[0] > max(4.0, 2 * slack):
        return None
    near, q, k = best[0] + 1e-3, best[1], best[2]  # the point is a little off the surface's own points
    arms, floor = [], float(co[:, 2].min()) + 0.05
    for way in (1, -1):
        w = np.roll(q[::way], -(k if way > 0 else len(q) - 1 - k), axis=0)
        s = (w - P) @ T
        end = np.nonzero((s >= ahead + near) | (s <= -back - near) | (w[:, 2] <= floor))[0]  # the skin stops at the bench
        stop = int(end[0]) if len(end) else len(w) - 1
        arms.append((w[:stop + 1], s[:stop + 1]))
    up = 0 if arms[0][1][-1] >= arms[1][1][-1] else 1
    parts = []
    for (w, s), sign, far in ((arms[up], 1.0, ahead), (arms[1 - up], -1.0, back)):
        s = s * sign
        turned = np.nonzero(np.maximum.accumulate(s) - s > slack)[0]  # round the end and back the other side
        if len(turned):
            s = s[:turned[0]]
        m = int(np.argmax(s))
        w, s = w[:m + 1], s[:m + 1]
        if s[-1] > far and m:  # to the length asked for exactly
            f = (far - s[-2]) / max(s[-1] - s[-2], 1e-9)
            w = np.vstack([w[:-1], w[-2] + (w[-1] - w[-2]) * min(1.0, max(0.0, f))])
            s = np.append(s[:-1], far)
        parts.append((w, far if w[-1][2] <= floor else float(s[-1])))
    line = np.vstack([parts[1][0][::-1], parts[0][0][1:]])
    if len(line) < 2 or parts[0][1] + parts[1][1] < 1.0:
        return None
    return line, max(0.0, parts[1][1]), max(0.0, parts[0][1])


def _slice(latex_obj, P, n, half):
    """The model just round the plane (P, n), closed on both sides: all a card
    there can touch, and far quicker to cut with. The whole model when it
    doesn't close."""
    me = latex_obj.data.copy()
    me.transform(latex_obj.matrix_world)
    bm = bmesh.new()
    bm.from_mesh(me)
    for s in (1, -1):
        bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], plane_co=P + n * (half * s), plane_no=n * s, clear_outer=True)
        rim = [e for e in bm.edges if e.is_boundary]
        if rim:
            bmesh.ops.holes_fill(bm, edges=rim, sides=0)
    bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3])
    if not bm.faces or any(not e.is_manifold for e in bm.edges):
        bm.free()
        return ms._new_obj("ms_tmp_cardcut", me)
    o = ms._new_obj("ms_tmp_cardcut", bm)
    if ms._volume(o) <= 0:
        ms._remove(o)
        return ms._new_obj("ms_tmp_cardcut", me)
    bpy.data.meshes.remove(me)
    return o


def lean_solid(latex_obj, point, out_dir, along, back, ahead, width=50.0, thick=0.56, gap=0.0, rim_w=0.0, rim_t=2.0, name="ms_tmp_card"):
    """A card that runs along an arm or a leg: from `back` behind the point to
    `ahead` in front of it, standing out `width` past the furthest part of the
    model along that line. Returns (card, info) or raises when it can't open the
    skin along all of it. Nothing of it goes below the floor."""
    o, n, t = lean_frame(out_dir, along)
    co, tris = ms.outside(latex_obj)
    z0, H = float(co[:, 2].min()), float(np.ptp(co[:, 2]))
    back, ahead = max(0.0, float(back)), max(0.0, float(ahead))
    got = follow(co, tris, point, t, o, back, ahead)
    if got is None:
        raise RuntimeError("The card does not meet the model there. Change its lean or its length.")
    line, had_back, had_ahead = got
    if had_back + had_ahead < 0.97 * (back + ahead):
        raise RuntimeError(SHORT)
    P = Vector(point)
    a = (line - np.array(P)) @ np.array(o)
    reach = float(a.max())
    a0, a1 = float(a.min()) - max(3.0, thick), reach + float(gap) + float(width)
    s0, s1 = -had_back, had_ahead
    floor = z0 + 0.01 * H + 0.2
    if t.z > 0.05 and line[0][2] < floor:  # it starts on the bench: down to it over its whole width
        s0 -= abs(o.z) / t.z * (a1 - a0) + 1.0
    if t.z < -0.05 and line[-1][2] < floor:
        s1 += abs(o.z) / -t.z * (a1 - a0) + 1.0
    t2 = thick / 2
    ac = [(a0, -t2), (a1, -t2), (a1, t2), (a0, t2)]
    if rim_w > 0 and rim_t > thick:
        ar, r2 = max(a0 + 1.0, a1 - min(rim_w, width)), rim_t / 2
        ac = [(a0, -t2), (ar, -t2), (ar, -r2), (a1, -r2), (a1, r2), (ar, r2), (ar, t2), (a0, t2)]
    bm = bmesh.new()
    _prism(bm, P, o, n, ac, s0, s1, t)
    if min(v.co.z for v in bm.verts) < z0 - 1e-4:
        bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], plane_co=(0, 0, z0), plane_no=(0, 0, 1), clear_inner=True)
        rim = [e for e in bm.edges if e.is_boundary]
        if rim:
            bmesh.ops.holes_fill(bm, edges=rim, sides=0)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    card = ms._new_obj(name, bm)
    if gap > 0:
        span = float(np.ptp(co, axis=0).max())
        cutter = ms._offset_solid(latex_obj, float(gap), max(0.25, min(gap / 2, span / 500.0)), "ms_tmp_cardgap")
    else:
        cutter = _slice(latex_obj, P, n, max(thick, rim_t if rim_w > 0 else 0.0) / 2 + 3.0)
    ms._apply_booleans(card, [cutter], "DIFFERENCE")
    ms._remove(cutter)
    # the piece that lies along the line: what came out the far side of the limb, or past another part, goes
    want = np.array(thin_line(line, 1.5))[1:-1] if len(line) > 2 else line
    bm = bmesh.new()
    bm.from_mesh(card.data)
    parts, best = [p for _, p in ms._pieces_by_area(bm)], None
    near = float(gap) + 0.6 + 0.3 * thick
    for p in parts:
        tree = BVHTree.FromPolygons(*_faces_of(p))
        away = lambda q: (tree.find_nearest(Vector(q))[3] or 0.0) if tree.find_nearest(Vector(q))[0] is not None else math.inf  # noqa: E731
        on = float(np.mean([away(q) < near for q in want]))
        flap = float(np.mean([away(q + np.array(o) * (float(gap) + LEAST_FLAP_MM)) < 1.5 for q in want]))
        if best is None or on + flap > best[0] + best[2]:
            best = (on, p, flap)
    if best is None or best[0] < 0.97 or best[2] < 0.85:  # where a limb meets the body the flap runs out to nothing
        bm.free()
        ms._remove(card)
        raise RuntimeError(BLOCKED)
    drop = [f for p in parts if p is not best[1] for f in p]
    if drop:
        bmesh.ops.delete(bm, geom=drop, context="FACES")
        loose = [v for v in bm.verts if not v.link_faces]
        if loose:
            bmesh.ops.delete(bm, geom=loose, context="VERTS")
    ms._drop_loose_bits(bm)
    bm.to_mesh(card.data)
    bm.free()
    card.data.update()
    z = line[:, 2]
    info = {"point": [float(x) for x in P], "out": [float(x) for x in o], "along": [float(x) for x in t], "normal": [float(x) for x in n],
            "back": round(had_back, 2), "ahead": round(had_ahead, 2), "top": round(float(z.max()), 1), "bottom": round(float(z.min()), 1),
            "width": float(width), "reach": round(reach, 1), "thick": float(thick), "line": as_list(thin_line(line, 2.0)),
            **_edges(card, P, o, n, t, a0, a1, s0, s1, z0)}
    return card, info


def _faces_of(faces):
    vs = {}
    fs = [[vs.setdefault(v, len(vs)) for v in f.verts] for f in faces]
    return [tuple(v.co) for v in vs], fs


def _edges(card, P, o, n, t, a0, a1, s0, s1, z0):
    """Points over the card and along its edges, to tell whether a piece of the
    mother mold would catch on it: {"face": [...], "cell_mm2", "rim": [[point,
    way out of the card, mm of edge], ...]}."""
    co, tris = ms._world_tris(card)
    tree = BVHTree.FromPolygons([tuple(v) for v in co], [tuple(x) for x in tris])
    step, A, S_ = _grid(a0, a1, s0, s1)
    here = lambda a, s: (lambda q: q.z > z0 and tree.find_nearest(q)[3] is not None and tree.find_nearest(q)[3] < 1.2)(P + o * a + t * s)  # noqa: E731
    g = np.array([[here(a, s) for a in A] for s in S_]).reshape(len(S_), len(A))
    return _look(g, step, A, S_, P, o, t, a1, s0, s1)


def _grid(a0, a1, s0, s1):
    step = max(2.0, min(a1 - a0, s1 - s0) / 14, math.sqrt((a1 - a0) * (s1 - s0) / 900))
    return step, np.arange(a0 + step / 2, a1, step), np.arange(s0 + step / 2, s1, step)


def _look(g, step, A, S_, P, o, t, a1, s0, s1):
    """_edges from the grid cells the card is in."""
    pts = lambda a, s: [round(float(x), 1) for x in P + o * float(a) + t * float(s)]  # noqa: E731
    face = [pts(A[j], S_[i]) for i, j in zip(*np.nonzero(g))]
    rim = []
    # only the card's own straight edges: the inner one lies against the model
    for i, s, w in ((0, s0, -t), (len(S_) - 1, s1, t)):
        rim += [[pts(A[j], s), [round(float(x), 4) for x in w], round(step, 2)] for j in np.nonzero(g[i])[0]]
    rim += [[pts(a1, S_[i]), [round(float(x), 4) for x in o], round(step, 2)] for i in np.nonzero(g[:, -1])[0]]
    return {"face": face, "cell_mm2": round(step * step, 2), "rim": rim}


def faces(latex_obj, card, info):
    """What _edges gives for a leaning card, for an upright one from card_solid."""
    out, n = _frame(info["out"])
    P, co = Vector(info["point"]), ms._world_tris(card)[0]
    a = (co - np.array(P)) @ np.array(out)
    z0 = float(ms._world_tris(latex_obj)[0][:, 2].min())
    return dict(_edges(card, P, out, n, EZ, float(a.min()), float(a.max()), info["bottom"] - P.z, info["top"] - P.z, z0), normal=[float(x) for x in n])


def outlook(co, tris, c, width=50.0, thick=0.56, gap=0.0):
    """What _edges gives for a card that isn't made yet, from where its plane
    cuts the model: quick enough to compare many places. None where it doesn't
    meet the model."""
    P, z0 = Vector(c["point"]), float(co[:, 2].min())
    if c.get("along"):
        o, n, t = lean_frame(c["out"], c["along"])
        got = follow(co, tris, P, t, o, float(c["back"]), float(c["ahead"]))
        if got is None:
            return None
        a = (got[0] - np.array(P)) @ np.array(o)
        a0, reach, s0, s1 = float(a.min()), float(a.max()), -got[1], got[2]
    else:
        (o, n), t = _frame(c["out"]), EZ
        a, b = (co - np.array(P)) @ np.array(o), (co - np.array(P)) @ np.array(n)
        near = (np.abs(b) < max(2.0, thick)) & (co[:, 2] <= c["top"] + 0.01)
        if not near.any():
            return None
        reach = float(a[near].max())
        a0, s0, s1 = min(float(np.median(a)), reach - 1.0), (c.get("bottom") or z0) - P.z, c["top"] - P.z
    a1 = reach + gap + width
    step, A, S_ = _grid(a0, a1, s0, s1)
    aa, ss = np.meshgrid(A, S_)
    q = np.stack([aa.ravel(), ss.ravel()], 1)
    inside = np.zeros(len(q), bool)
    for w in outlines(co, tris, P, n):
        inside ^= sp._pip(q, np.stack([(w - np.array(P)) @ np.array(o), (w - np.array(P)) @ np.array(t)], 1))
    free = (~inside & (P.z + q[:, 0] * o.z + q[:, 1] * t.z > z0)).reshape(aa.shape)
    g = np.zeros_like(free)
    g[:, -1] = free[:, -1]
    while True:  # what hangs together with the outer edge: bits in hollows of the model go
        m = g.copy()
        m[1:] |= g[:-1]
        m[:-1] |= g[1:]
        m[:, 1:] |= g[:, :-1]
        m[:, :-1] |= g[:, 1:]
        m &= free
        if (m == g).all():
            break
        g = m
    return dict(_look(g, step, A, S_, P, o, t, a1, s0, s1), normal=[float(x) for x in n], thick=float(thick))


def solid(latex_obj, c, **kw):
    """A card from what the screen keeps of it: one that leans has "along"."""
    if c.get("along"):
        return lean_solid(latex_obj, c["point"], c["out"], c["along"], float(c.get("back") or 0), float(c.get("ahead") or 0), **kw)
    return card_solid(latex_obj, c["point"], c["out"], float(c["top"]), bottom=c.get("bottom"), **kw)


def flat_matrix(co, out_dir, normal=None):
    """4x4: from where the card stands (its points co) to lying on its face on
    z = 0, for printing. normal: its face's own, for one that leans."""
    n = Vector(normal) if normal is not None else _frame(out_dir)[1]
    R = np.array(n.rotation_difference(Vector((0, 0, -1))).to_matrix())
    A = np.eye(4)
    A[:3, :3] = R
    A[:3, 3] = -(np.asarray(co) @ R.T).min(0)
    return A


def lay_flat(card, out_dir, normal=None):
    """The card turned to lie on its face, on z = 0, for printing."""
    co, tris = ms._world_tris(card)
    A = flat_matrix(co, out_dir, normal)
    return np.asarray(co) @ A[:3, :3].T + A[:3, 3], tris


def _perimeter(co, tris, z):
    n, u, v = sp._basis((0, 0, 1))
    segs = sp._section_segs(co, tris, np.array((0, 0, z)), n, u, v)
    if not len(segs):
        return 0.0
    return float(np.linalg.norm(segs[:, 1] - segs[:, 0], axis=1).sum())


def outlines(co, tris, p, n):
    """The outlines where the plane (p, n) cuts the mesh, each as its points in
    order (n, 3), the first not repeated at the end. The triangles it crosses
    are chained by the mesh edges they share."""
    n = np.asarray(n, float) / np.linalg.norm(n)
    d = (co - np.asarray(p, float)) @ n
    d = np.where(np.abs(d) < 1e-9, 1e-9, d)
    s = d[tris] > 0
    k = s.sum(1)
    cross = (k == 1) | (k == 2)
    T, s = tris[cross], s[cross]
    if not len(T):
        return []
    odd = np.where(s.sum(1) == 1, s.argmax(1), (~s).argmax(1))
    r = np.arange(len(T))
    a = T[r, odd]
    ends = []
    for j in (1, 2):
        b = T[r, (odd + j) % 3]
        ends.append(np.minimum(a, b).astype(np.int64) * len(co) + np.maximum(a, b))
    keys, inv = np.unique(np.concatenate(ends), return_inverse=True)
    i, j = keys // len(co), keys % len(co)
    P = co[i] + (co[j] - co[i]) * (d[i] / (d[i] - d[j]))[:, None]
    e1, e2 = inv[:len(T)].tolist(), inv[len(T):].tolist()
    at = {}
    for x, y in zip(e1, e2):
        at.setdefault(x, []).append(y)
        at.setdefault(y, []).append(x)
    out, seen = [], set()
    for start in sorted(at, key=lambda x: len(at[x]) != 1):  # an open outline from its end
        if start in seen:
            continue
        line, x = [], start
        while x is not None:
            seen.add(x)
            line.append(x)
            x = next((y for y in at[x] if y not in seen), None)
        if len(line) > 2:
            out.append(P[line])
    return out


def thin_line(p, step):
    """The points of a line about step apart, both ends kept."""
    p = np.asarray(p, float)
    far = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))])
    want = np.linspace(0.0, far[-1], max(2, int(math.ceil(far[-1] / step)) + 1))
    return np.stack([np.interp(want, far, p[:, k]) for k in range(3)], 1)


def as_list(p):
    return [[round(float(v), 1) for v in q] for q in p]


def _up_the_side(co, tris, at, d, top):
    """Along the surface from the bottom to height top, on the side d of the
    point at: (n, 3), or None when that side has no way down to the bottom,
    as in front of a gap between the legs."""
    z0, H = float(co[:, 2].min()), float(np.ptp(co[:, 2]))
    floor, best = z0 + 0.01 * H + 0.2, None
    for p in outlines(co, tris, (at[0], at[1], 0.0), (-d[1], d[0], 0.0)):
        along = p[:, 0] * d[0] + p[:, 1] * d[1] - (at[0] * d[0] + at[1] * d[1])
        near = np.nonzero((np.abs(p[:, 2] - top) < 0.02 * H) & (along > 0))[0]
        if not len(near) or p[:, 2].min() > floor:
            continue
        s = int(near[np.argmax(along[near])])
        for way in (1, -1):
            q = np.roll(p[::way], -(s if way > 0 else len(p) - 1 - s), axis=0)
            low = np.nonzero(q[:, 2] <= floor)[0]
            if not len(low):
                continue
            q, a = q[:low[0] + 1], q[:low[0] + 1, 0] * d[0] + q[:low[0] + 1, 1] * d[1] - (at[0] * d[0] + at[1] * d[1])
            size = float(np.linalg.norm(np.diff(q, axis=0), axis=1).sum()) if len(q) > 1 else 0.0
            if len(q) > 1 and a.min() > -0.02 * H and (best is None or size < best[0]):
                best = (size, q[::-1])
    return None if best is None else best[1]


def _tightest(co, tris):
    """(bottom, top of the model, how far the skin has to stretch to come off
    over the bottom, the height of the part that stretches it, the height of the
    narrowest part below that)."""
    z0, z1 = float(co[:, 2].min()), float(co[:, 2].max())
    H = z1 - z0
    zs = [z0 + H * (k + 0.5) / 40 for k in range(40)]
    per = [_perimeter(co, tris, z) for z in zs]
    best, top, low = 1.0, None, None
    lowest = None
    for z, p in zip(zs, per):
        if p <= 0:
            continue
        if lowest is None or p < lowest[1]:
            lowest = (z, p)
        r = p / lowest[1]
        if r > best:
            best, top, low = r, z, lowest[0]
    return z0, z1, best, top, low


def _rough(pts, at, th, z0, top):
    """How uneven the side th of the point at is, up to height top: the plainest is best. 1e9 when much of it is missing."""
    nb = 24
    bins = np.clip(((pts[:, 2] - z0) / max(top - z0, 1e-6) * nb).astype(int), 0, nb - 1)
    d = np.array((math.cos(th), math.sin(th)))
    rel = pts[:, :2] - at
    along = rel @ d
    side = np.abs(rel @ np.array((-d[1], d[0])))
    prof = []
    for b in range(nb):
        m = (bins == b) & (side < 10.0)
        prof.append(float(along[m].max()) if m.any() else np.nan)
    prof = np.array(prof)
    if np.isnan(prof).mean() > 0.3:
        return 1e9
    prof = np.where(np.isnan(prof), np.nanmean(prof), prof)
    return float(np.abs(np.diff(prof, 2)).sum())


def _beside(co, at, th, zm):
    """(direction, the point on the surface that way from at, at height zm)."""
    d = Vector((math.cos(th), math.sin(th), 0))
    m = (np.abs(co[:, 2] - zm) < 3.0)
    rel = co[m][:, :2] - at
    side = np.abs(rel @ np.array((-d.y, d.x)))
    along = rel @ np.array((d.x, d.y))
    sel = side < 5.0
    a = float(along[sel].max()) if sel.any() else 0.0
    return d, Vector((at[0], at[1], zm)) + d * a


def suggest(latex_obj, stretch=1.5, rings=None):
    """Does the skin need a seam card, and where? The skin comes off over the
    bottom opening; if it has to stretch over a part well bigger round than
    the narrowest part below it (a head over a neck, shoulders over a narrow
    stand), it needs one. The card goes up the plainest side, from the bottom
    to that bigger part, and clear of the places marked for seams to keep off
    (keepoff.now) where any side is ("crosses": none was).
    rings: the model's limbs.Rings, when they're at hand."""
    K = keepoff.now()
    co, tris = ms.outside(latex_obj)
    z0, z1, best, top, low = _tightest(co, tris)
    H = z1 - z0
    if best < stretch or top is None:
        more = limbs.openings(latex_obj, rings=rings)
        return {"needed": False, "ratio": max([round(best, 2)] + [o["ratio"] for o in more or []]), "body": round(best, 2),
                "openings": more or [], "limbs_seen": more is not None}
    # the plainest side over that height: the smoothest outline seen from each direction
    pts = co[(co[:, 2] >= z0) & (co[:, 2] <= top)]
    cx, cy = float(np.median(pts[:, 0])), float(np.median(pts[:, 1]))
    scores = []
    for k in range(16):
        th = 2 * math.pi * k / 16
        scores.append((_rough(pts, (cx, cy), th, z0, top), th))
    # the plainest one that runs all the way down: a side that looks into a gap is no use
    scores.sort()
    rough, th = scores[0]
    line, over = None, None
    for rough_, th_ in scores:
        if rough_ < 1e9 and (line := _up_the_side(co, tris, (cx, cy), (math.cos(th_), math.sin(th_)), top)) is not None:
            if K and K.hit(line):  # the next plainest may stay clear
                over, line = over or (line, rough_, th_), None
                continue
            rough, th = rough_, th_
            break
    if line is None and over:
        line, rough, th = over
    d, pt = _beside(co, (cx, cy), th, (z0 + top) / 2)
    more = limbs.openings(latex_obj, None if line is None else thin_line(line, H / 60), rings=rings)
    return {"needed": True, "ratio": max([round(best, 2)] + [o["ratio"] for o in more or []]), "body": round(best, 2), "line": None if line is None else as_list(thin_line(line, H / 150)),
            "openings": more or [], "limbs_seen": more is not None, "point": [float(x) for x in pt], "out": [d.x, d.y, 0.0], "crosses": over is not None and line is over[0],
            "top": round(top + 0.15 * (z1 - z0) * 0, 1), "narrow_at": round(low, 1)}


def spots(latex_obj, cuts, stretch=1.5, width=50.0, thick=0.56, gap=0.0):
    """Other places for the cards suggest() gives, for a mother mold with these
    cuts, [(point, normal)]: {"spots": for the main card, "openings": suggest's
    own, each with its "spots"}. The sides suggest() looks at are in it, and the
    two along each cut. Every one opens the skin just as far: from the bottom to
    the same height, or over the same two rings of an arm or a leg. Each has
    "look" (see outlook) for the check on what the mother mold catches on, and
    "score", lower being plainer and less on show; for the main card it counts
    the size of the flap too, so a card doesn't fill the whole space under an
    arm when another side is as plain. A place for the main card
    brings the "openings" that are left with it."""
    co, tris = ms.outside(latex_obj)
    K = keepoff.now()
    z0, z1, best, top, _ = _tightest(co, tris)
    kw = {"width": width, "thick": thick, "gap": gap}
    R = limbs.Rings(latex_obj)

    def left(line):
        out = limbs.openings(latex_obj, line, rings=R, cuts=cuts) or []
        for o in out:
            o["spots"] = [dict(q, look=k) for q in o["spots"] if (k := outlook(co, tris, q["card"], **kw)) is not None]
        return out
    if best < stretch or top is None:
        return {"spots": [], "openings": left(None)}
    H = z1 - z0
    pts = co[(co[:, 2] >= z0) & (co[:, 2] <= top)]
    c = np.array((float(np.median(pts[:, 0])), float(np.median(pts[:, 1]))))
    tries = [(c, 2 * math.pi * k / 16) for k in range(16)]
    for p, n in cuts:
        n = np.array(n, float) / np.linalg.norm(n)
        flat = float(np.hypot(n[0], n[1]))
        if flat < 0.7:  # a level cut has no side to stand along
            continue
        # where the cut runs halfway up, in line with the middle of the model
        m = np.array((c[0], c[1], (z0 + top) / 2))
        at = c - n[:2] / flat * (float((m - np.array(p, float)) @ n) / flat)
        th = math.atan2(n[0], -n[1])
        tries += [(at, th), (at, th + math.pi)]
    out = []
    for at, th in tries:
        rough = _rough(pts, tuple(at), th, z0, top)
        line = _up_the_side(co, tris, tuple(at), (math.cos(th), math.sin(th)), top) if rough < 1e9 else None
        if line is None:
            continue
        d, pt = _beside(co, tuple(at), th, (z0 + top) / 2)
        card = {"point": [float(x) for x in pt], "out": [d.x, d.y, 0.0], "top": round(top, 1)}
        look = outlook(co, tris, card, **kw)
        if look is not None:
            size = len(look["face"]) * look["cell_mm2"] / 100
            out.append({"card": card, "score": round(rough * size, 1), "look": look, "line": as_list(thin_line(line, H / 150)), "openings": left(thin_line(line, H / 60))})
    if K:  # rather one that stays clear of what is marked
        out = [q for q in out if not K.hit(q["line"])] or out
    return {"spots": out, "openings": None}
