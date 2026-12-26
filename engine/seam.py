"""Seam cards: a thin printed card that stands straight out from the model,
its inner edge shaped to sit flush against the surface, running up from the
bottom. The latex goes over the model and the card together, which leaves a
flap that opens so the skin can come off."""
import math

import bmesh
import numpy as np
from mathutils import Matrix, Vector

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


def _prism(bm, origin, out, n, ac, z0, z1):
    """A solid standing from z0 to z1 on the outline ac: (a, c) points, a along
    out, c along n, going round anticlockwise seen from above."""
    lo = [bm.verts.new(origin + out * a + n * c + EZ * z0) for a, c in ac]
    hi = [bm.verts.new(origin + out * a + n * c + EZ * z1) for a, c in ac]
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


def flat_matrix(co, out_dir):
    """4x4: from where the card stands (its points co) to lying on its face on
    z = 0, for printing."""
    out, n = _frame(out_dir)
    R = np.array(n.rotation_difference(Vector((0, 0, -1))).to_matrix())
    A = np.eye(4)
    A[:3, :3] = R
    A[:3, 3] = -(np.asarray(co) @ R.T).min(0)
    return A


def lay_flat(card, out_dir):
    """The card turned to lie on its face, on z = 0, for printing."""
    co, tris = ms._world_tris(card)
    A = flat_matrix(co, out_dir)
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


def suggest(latex_obj, stretch=1.5):
    """Does the skin need a seam card, and where? The skin comes off over the
    bottom opening; if it has to stretch over a part well bigger round than
    the narrowest part below it (a head over a neck, shoulders over a narrow
    stand), it needs one. The card goes up the plainest side, from the bottom
    to that bigger part."""
    co, tris = ms._world_tris(latex_obj)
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
    if best < stretch or top is None:
        more = limbs.openings(latex_obj)
        return {"needed": False, "ratio": max([round(best, 2)] + [o["ratio"] for o in more or []]), "body": round(best, 2),
                "openings": more or [], "limbs_seen": more is not None}
    # the plainest side over that height: the smoothest outline seen from each direction
    band = (co[:, 2] >= z0) & (co[:, 2] <= top)
    pts = co[band]
    cx, cy = float(np.median(pts[:, 0])), float(np.median(pts[:, 1]))
    nb = 24
    bins = np.clip(((pts[:, 2] - z0) / max(top - z0, 1e-6) * nb).astype(int), 0, nb - 1)
    scores = []
    for k in range(16):
        th = 2 * math.pi * k / 16
        d = np.array((math.cos(th), math.sin(th)))
        rel = pts[:, :2] - (cx, cy)
        along = rel @ d
        side = np.abs(rel @ np.array((-d[1], d[0])))
        prof = []
        for b in range(nb):
            m = (bins == b) & (side < 10.0)
            prof.append(float(along[m].max()) if m.any() else np.nan)
        prof = np.array(prof)
        if np.isnan(prof).mean() > 0.3:
            scores.append((1e9, th))
            continue
        prof = np.where(np.isnan(prof), np.nanmean(prof), prof)
        rough = float(np.abs(np.diff(prof, 2)).sum())
        scores.append((rough, th))
    # the plainest one that runs all the way down: a side that looks into a gap is no use
    scores.sort()
    rough, th = scores[0]
    line = None
    for rough_, th_ in scores:
        if rough_ < 1e9 and (line := _up_the_side(co, tris, (cx, cy), (math.cos(th_), math.sin(th_)), top)) is not None:
            rough, th = rough_, th_
            break
    d = Vector((math.cos(th), math.sin(th), 0))
    zm = (z0 + top) / 2
    m = (np.abs(co[:, 2] - zm) < 3.0)
    rel = co[m][:, :2] - (cx, cy)
    side = np.abs(rel @ np.array((-d.y, d.x)))
    along = rel @ np.array((d.x, d.y))
    sel = side < 5.0
    a = float(along[sel].max()) if sel.any() else 0.0
    pt = Vector((cx, cy, zm)) + d * a
    more = limbs.openings(latex_obj, None if line is None else thin_line(line, H / 60))
    return {"needed": True, "ratio": max([round(best, 2)] + [o["ratio"] for o in more or []]), "body": round(best, 2), "line": None if line is None else as_list(thin_line(line, H / 150)),
            "openings": more or [], "limbs_seen": more is not None, "point": [float(x) for x in pt], "out": [d.x, d.y, 0.0],
            "top": round(top + 0.15 * (z1 - z0) * 0, 1), "narrow_at": round(low, 1)}
