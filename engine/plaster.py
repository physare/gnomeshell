"""Rigid plaster piece molds: a block of plaster round the original, parted
along the cuts, and the printed parts to pour it with.

The pieces come from the same cuts as the shell pieces (the Cuts tab, or the
Mold advisor's own). They are poured one after another inside one printed box
(moldbox.py), with the original standing on its base all the while. Where the
next piece isn't there yet, a printed dam stands on that piece's side of the
cut and the plaster is poured against it. The keys are bumps on the dam, so
the first piece gets the hollow and the next one, poured against it, fills it.

The order of the pours is the order the pieces come off in, turned round: the
last one off is poured first. So a piece always comes off the ones poured
before it, and the dam, which stands in its room, comes off the same way.

Plaster doesn't give. Every piece is followed along its pull against the
original and against the pieces still there, and one that catches is named,
with how deep and where. A mold with such a piece is never called ready and
its parts are not built.

plan() settles everything that can be counted, on the model as it is; build()
makes the solids, from the model or a lighter copy of it, so a preview and a
build can't differ in pieces, keys, dams or order. Lengths are mm, in the
scan's own coordinates."""
import math

import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
import bmesh
import numpy as np
from mathutils import Matrix, Vector

import insert as ins
import measure
import mold_shell as ms
import moldbox
import plasterair
import plasteroutside
import split as sp

METHOD = "plaster_piece"
RANGE = {"wall_mm": ("Plaster wall", 10.0, 200.0)}
# Fixed proportions, all judgment. The sizes someone may want to change are with
# the other limits in mold_materials.json ("Plaster piece mold: ...").
KEY_DEEP = 0.8        # how deep a key goes, as a share of its radius (the mold box's keys)
KEY_TAPER = 0.5       # how much a key narrows for each mm it goes in, about 27 degrees
KEY_ROOM = 4.0        # least plaster between a key and the original or an edge
KEY_LEAN = 1.8        # a key leans with the pull up to this; past it the pieces slide, and a ridge guides them
KEY_LEAST = 4.0       # a key is never narrower than twice this
TAB = 2.5             # how far a dam reaches into a slot in the side of the box
CORNER = 10.0         # no slot this near a corner, where the sides lock into each other
EDGE = 8.0            # what is left of a side round the window a piece is poured through
OPEN_LEAST = 14.0     # an opening to pour through is at least twice this across
SAMPLES = 24000       # points over the model's surface for the pull check
CRUMB_MM3 = 500.0     # a loose bit of plaster smaller than this is left out
DAM_LEAST = 4.0       # a bit of dam smaller than this, cm², is filled with clay instead


class Trouble(RuntimeError):
    """The mold can't be worked out, in words for the screen."""


# ------------------------------------------------------------ the choices

def check(v, data):
    """The choices as they are saved, or why they can't be used."""
    v = v or {}
    out = {"method": METHOD, "kind": "pieces", "hold": "glue" if v.get("hold") == "glue" else "screws", "relief": bool(v.get("relief")),
           "outside": "shape" if v.get("outside") == "shape" else "block"}
    for k, (label, lo, hi) in RANGE.items():
        x = data["limits"]["plaster_wall_mm"]["value"] if v.get(k) in (None, "") else v[k]
        try:
            x = float(x)
        except (TypeError, ValueError):
            raise Trouble(f"{label} needs a number.")
        if not math.isfinite(x) or not lo <= x <= hi:
            raise Trouble(f"{label} must be from {lo:g} to {hi:g} mm.")
        out[k] = round(x, 3)
    # looked for cuts with this many pieces at most, and found none where nothing catches (freecuts.py)
    if isinstance(v.get("searched"), int) and not isinstance(v["searched"], bool) and 1 < v["searched"] < 100:
        out["searched"] = v["searched"]
    # the slice each shell piece carries on the screen has no part in this
    out["pieces"] = [{k: p[k] for k in ("hs", "cells", "hull", "notches", "pull", "order") if p.get(k) is not None} for p in v.get("pieces") or []]
    return out


# ------------------------------------------------------------ where a piece is

def _cells(spec):
    return [[(np.array(p, float), np.array(n, float) / np.linalg.norm(n)) for p, n in c] for c in (spec.get("cells") or [spec.get("hs") or []])]


def _in(cells, pts, slack=0.0):
    """Which points lie in a piece's part of the block."""
    got = np.zeros(len(pts), bool)
    for c in cells:
        m = np.ones(len(pts), bool)
        for p, n in c:
            m &= ms.past_cut(pts, p, n) >= -slack  # a mother mold laid up by hand may part along a line that follows the shape
        got |= m
    return got


def _unit(v):
    v = np.array(v, float)
    return v / max(1e-12, float(np.linalg.norm(v)))


def _turned(d, about):
    """d with nothing left of it that goes against `about` (unit vectors)."""
    d = np.array(d, float)
    for _ in range(8):
        for n in about:
            d -= min(0.0, float(d @ n)) * n
    return _unit(d) if np.linalg.norm(d) > 1e-6 else None


# ------------------------------------------------------------ does it catch

class _Pull:
    """The model's surface, to follow a rigid piece along its way off."""

    def __init__(self, co, tris, floor, tol):
        self.tree, self.co, self.tris = moldbox._tree(co, tris), co, tris
        self.tol, self.size = tol, float(np.ptp(co, axis=0).max())
        a, b, c = co[tris[:, 0]], co[tris[:, 1]], co[tris[:, 2]]
        cr = np.cross(b - a, c - a)
        ar = np.linalg.norm(cr, axis=1)
        rng = np.random.default_rng(0)
        k = rng.choice(len(tris), SAMPLES, p=ar / ar.sum())
        r1, r2 = np.sqrt(rng.random(SAMPLES)), rng.random(SAMPLES)
        pts = a[k] * (1 - r1)[:, None] + b[k] * (r1 * (1 - r2))[:, None] + c[k] * (r1 * r2)[:, None]
        on = pts[:, 2] > floor + 0.02  # what the box's base covers isn't molded
        self.each = float(ar.sum()) / 2 / SAMPLES
        self.pts, self.nrm = pts[on], (cr[k] / ar[k][:, None])[on]

    def deep(self, p, d, most=0.0):
        """How deep in the model a point gets on its way from p along d, and where that is.
        most: how deep the piece is known to catch already. Of what is no deeper than
        that only whether it catches at all is right, which is all check() needs."""
        need = min(most, self.tol)
        ray, near, D = self.tree.ray_cast, self.tree.find_nearest, Vector(d)
        q, worst, at, left = Vector(p), 0.0, None, 3 * self.size
        for _ in range(12):
            h = ray(q, D, left)
            if h[0] is None:
                break
            if h[1].dot(D) >= 0:  # the way out of something: it began inside by a hair, or grazed an edge
                q = h[0] + D * 1e-3
                continue
            out = ray(h[0] + D * 1e-3, D, left)
            far = out[3] if out[0] is not None else 0.0
            for s, end in ((0.5, 0.5), (0.3, 0.3), (0.7, 0.3), (0.15, 0.15), (0.85, 0.15)):
                past = max(worst, most if worst > self.tol else need)
                if far * end + 2e-3 < past:
                    continue  # no farther from the surface than from where it went in or comes out
                x = h[0] + D * (far * s)
                g = near(x, past) if past else near(x)  # quicker than looking for the nearest wherever it is
                g = (near(x) if g[0] is None else g)[3]
                if g > past:
                    worst, at = g, h[0]
            q = h[0] + D * (far + 2e-3)
        return worst, at

    def blocked(self, p, d):
        """Whether deep() would be more than a piece may catch: the same, but done as soon as it is known."""
        ray, near, D = self.tree.ray_cast, self.tree.find_nearest, Vector(d)
        q, left = Vector(p), 3 * self.size
        for _ in range(12):
            h = ray(q, D, left)
            if h[0] is None:
                return False
            if h[1].dot(D) >= 0:
                q = h[0] + D * 1e-3
                continue
            out = ray(h[0] + D * 1e-3, D, left)
            far = out[3] if out[0] is not None else 0.0
            if far > 2 * self.tol:  # no spot on the way is deeper than half of it
                for s in (0.5, 0.3, 0.7, 0.15, 0.85):
                    if near(h[0] + D * (far * s), self.tol)[0] is None:  # nothing of the surface that near
                        return True
            q = h[0] + D * (far + 2e-3)
        return False

    def check(self, mine, d, more=(), full=True, stop=math.inf):
        """A piece touching the model at the samples `mine`, pulled along d: how
        deep it catches at most, how much of it does, and where. more: other
        points of the piece, where the cuts and not the model bound it. stop: done
        as soon as it catches deeper than this, for a way that is then no use."""
        P, N = self.pts[mine], self.nrm[mine]
        go = np.arange(len(P)) if full else np.nonzero(N @ d < -1e-3)[0]
        worst, at, bad = 0.0, None, []
        for i in go:
            w, _ = self.deep(P[i] + N[i] * 0.01, d, worst)
            if w > self.tol:
                bad.append(i)
            if w > worst:
                worst, at = w, P[i]
                if w > stop:
                    break
        for p in more if full else ():
            w, q = self.deep(p, d, worst)
            if w > worst:
                worst, at = w, np.array(q)
        return {"mm": worst, "at": None if at is None else [float(x) for x in at], "cm2": len(bad) * self.each / 100, "bad": np.nonzero(mine)[0][bad] if bad else np.zeros(0, int)}

    def patch(self, cells, d, floor, most=20000):
        """Every triangle of the model on which a piece catches, to show where: their corners."""
        co, tris = self.co, self.tris
        a, b, c = co[tris[:, 0]], co[tris[:, 1]], co[tris[:, 2]]
        mid, n = (a + b + c) / 3, np.cross(b - a, c - a)
        n /= np.maximum(np.linalg.norm(n, axis=1), 1e-12)[:, None]
        go = np.nonzero(_in(cells, mid, 0.02) & (mid[:, 2] > floor) & (n @ d < -1e-3))[0]
        go = go[:: len(go) // most + 1]
        bad = [i for i in go if self.deep(mid[i] + n[i] * 0.01, d)[0] > self.tol]
        return co[tris[bad]] if bad else np.zeros((0, 3, 3))


def _ways_off(given, walls, dirs):
    """The pulls to try for a piece, nearest to its own arrow first. walls: the
    way out of each neighbor that is still there."""
    ok = [d for d in dirs if all(float(d @ n) >= -1e-9 for n in walls)]
    return sorted(ok, key=lambda d: -float(d @ given))


def _best_pull(pull, mine, given, walls):
    """The way a piece comes off free, as near to its own arrow as there is
    one; else the way it catches least. Returns (direction, what check found)."""
    first = _turned(given, walls)
    tried = []
    if first is not None:
        got = pull.check(mine, first)
        tried.append((got["mm"], first, got))
        if got["mm"] <= pull.tol:
            return first, got
    k = 700
    i = np.arange(k) + 0.5
    z = 1 - 2 * i / k
    r, a = np.sqrt(1 - z * z), i * math.pi * (3 - math.sqrt(5))
    ring = [np.array([math.cos(x), math.sin(x), 0.0]) for x in np.radians(np.arange(0, 360, 5))]
    dirs = [*np.stack([r * np.cos(a), r * np.sin(a), z], -1), *ring, *[n for n in walls], np.array([0.0, 0.0, 1.0])]
    # nothing leaves downward: the original stands on what is under it
    dirs = [d for d in _ways_off(given, walls, dirs) if d[2] > -0.35]
    if not dirs:
        return (first, tried[0][2]) if tried else (_unit(given), pull.check(mine, _unit(given)))
    N = pull.nrm[mine]
    against = np.clip(-(N @ np.array(dirs).T) - 0.01, 0, None).sum(0)
    for j in np.argsort(against + 1e-4 * np.arange(len(dirs)), kind="stable")[:10]:
        quick = pull.check(mine, dirs[j], full=False, stop=max(pull.tol, min((t[0] for t in tried), default=math.inf)))
        tried.append((quick["mm"], dirs[j], None))
    tried.sort(key=lambda t: (max(t[0], pull.tol), -float(t[1] @ given)))
    d, got = tried[0][1], tried[0][2] or pull.check(mine, tried[0][1])
    # the ways tried are a few degrees apart: settle on the exact one, along the faces it only just rubs on
    fine = d.copy()
    for _ in range(40):
        s = N @ fine
        rub = s < -1e-5
        if not rub.any():
            break
        worst = N[int(np.argmin(s))]
        n = _unit(N[rub & (N @ worst > 0.998)].sum(0))
        fine = _turned(fine - min(0.0, float(fine @ n)) * n, walls)
        if fine is None or float(fine @ d) < 0.99:
            return d, got
    better = pull.check(mine, fine)
    return (fine, better) if better["mm"] <= got["mm"] else (d, got)


# ------------------------------------------------------------ the cuts as faces between pieces

def _planes(cells):
    """Every cut that bounds a piece: [(point, normal)], each once."""
    out = []
    for c in cells:
        for cell in c:
            for p, n in cell:
                if not any(abs(float(n @ m)) > 0.99999 and abs(float((p - q) @ m)) < 0.02 for q, m in out):
                    out.append((p, n))
    return out


def _cav_sides(P):
    """The inside of the box as half-spaces, in the scan's coordinates: ends, sides, floor and top."""
    F, c = np.array(P["frame"].to_3x3()), P["cav"]
    o = np.array(P["frame"].translation)
    out = []
    for ax in range(3):
        for s, v in ((1, c[ax]), (-1, c[ax + 3])):
            out.append((o + F[:, ax] * v, F[:, ax] * s))
    return out  # x0, x1, y0, y1, z0, z1; every normal points in


def _face(P, cells, tree, p, n, cell):
    """What lies on both sides of a cut, over a grid of points on it: the points,
    the piece on the normal's side and the one behind (-1 for none), and how
    far each point is from the model (0 inside it)."""
    N, u, v = sp._basis(tuple(n))
    n, u, v = np.array(N), np.array(u), np.array(v)
    cav = _cav_sides(P)
    c, F, o = P["cav"], np.array(P["frame"].to_3x3()), np.array(P["frame"].translation)
    box = np.array([[c[i], c[j], c[k]] for i in (0, 3) for j in (1, 4) for k in (2, 5)]) @ F.T + o
    uv = np.stack([(box - p) @ u, (box - p) @ v], 1)
    lo, hi = uv.min(0) - cell, uv.max(0) + cell
    gu, gv = np.arange(lo[0], hi[0] + cell, cell), np.arange(lo[1], hi[1] + cell, cell)
    U, V = np.meshgrid(gu, gv, indexing="ij")
    pts = (p + U.reshape(-1, 1) * u + V.reshape(-1, 1) * v)
    room = np.min([(pts - q) @ m for q, m in cav], axis=0)
    inside = room > 0
    side = []
    for s in (0.05, -0.05):
        who = np.full(len(pts), -1)
        for k, cs in enumerate(cells):
            who[inside & _in(cs, pts + n * s)] = k
        side.append(who)
    near = np.full(len(pts), np.inf)
    ray = tree.ray_cast
    for i in np.nonzero(inside & (side[0] >= 0) & (side[1] >= 0) & (side[0] != side[1]))[0]:
        q = Vector(pts[i])
        h = ray(q, N)
        w = ray(q, -N) if h[0] is not None else h
        within = h[0] is not None and w[0] is not None and h[1].dot(N) > 0 and w[1].dot(N) < 0
        near[i] = 0.0 if within else tree.find_nearest(q)[3]
    sh = U.shape
    return {"p": p, "n": n, "u": u, "v": v, "gu": gu, "gv": gv, "cell": cell, "pts": pts.reshape(*sh, 3), "up": side[0].reshape(sh), "down": side[1].reshape(sh),
            "near": near.reshape(sh), "room": room.reshape(sh)}


# ------------------------------------------------------------ keys

def _loft(a, b, name="ms_tmp_key"):
    """A closed solid between two rings of as many points."""
    bm = bmesh.new()
    A, B = [bm.verts.new(p) for p in a], [bm.verts.new(p) for p in b]
    bm.faces.new(A)
    bm.faces.new(B[::-1])
    for i in range(len(A)):
        j = (i + 1) % len(A)
        bm.faces.new((A[i], B[i], B[j], A[j]))
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return ms._new_obj(name, bm)


def _lat(v, n):
    """How far a move goes sideways for each mm it goes away from the face with this normal."""
    return v / float(v @ n) - n if float(v @ n) > 1e-6 else None


def key_solid(k, sink=1.5):
    """One key, as it stands on the dam: a blunt cone leaning with the pull, or
    a ridge along it. sink: how far it starts back in what carries it."""
    c, n, r = np.array(k["at"]), np.array(k["n"]), k["r"]
    h = KEY_DEEP * r
    if k["kind"] == "cone":
        s = np.array(k["lean"])
        u = _unit(np.cross(n, (1, 0, 0) if abs(n[0]) < 0.9 else (0, 1, 0)))
        v = np.cross(n, u)
        ring = lambda t: [Vector(c - t * (n + s) + (r - t * KEY_TAPER) * (math.cos(a) * u + math.sin(a) * v)) for a in np.linspace(0, 2 * math.pi, 41)[:-1]]  # noqa: E731
        return _loft(ring(-sink), ring(h))
    u, w = np.array(k["along"]), np.cross(n, np.array(k["along"]))
    end = c + u * k["long"]
    ring = lambda t: [Vector(q + n * -t + w * y) for q, y in ((c + u * t * KEY_TAPER, -(r - t * KEY_TAPER)), (end, -(r - t * KEY_TAPER)), (end, r - t * KEY_TAPER), (c + u * t * KEY_TAPER, r - t * KEY_TAPER))]  # noqa: E731
    return _loft(ring(-sink), ring(h))


def _spread_out(pts, most, apart):
    """Up to `most` of these points, as far from each other as they go."""
    if not len(pts):
        return []
    got = [int(np.argmax(np.linalg.norm(pts - pts.mean(0), axis=1)))]
    while len(got) < most:
        d = np.min([np.linalg.norm(pts - pts[i], axis=1) for i in got], axis=0)
        if d.max() < apart:
            break
        got.append(int(np.argmax(d)))
    return got


def _spine(k):
    """Points along the middle of a key, to keep others off it."""
    c, n, h = np.array(k["at"]), np.array(k["n"]), KEY_DEEP * k["r"]
    far = -h * (n + np.array(k["lean"])) if k["kind"] == "cone" else np.array(k["along"]) * k["long"] - n * h / 2
    return np.array([c + far * f for f in np.linspace(0, 1, 7)])


def _clear(at, far, r, taken):
    """Which keys, from `at` to `at + far`, stay clear of the ones there are."""
    ok = np.ones(len(at), bool)
    for q in taken:
        for x in _spine(q):
            for f in (0.0, 0.5, 1.0):
                ok &= np.linalg.norm(at + far * f - x, axis=1) > r + q["r"] + KEY_ROOM
    return ok


def _keys_on(P, G, who, tree, cells, j, k, n, d_j, d_k, tied, size, taken=()):
    """The keys between piece k and piece j, which is poured after it and comes
    off before it. n points into j. The key belongs to j and goes into k.
    taken: keys there are on other faces, which may come near at a corner."""
    cell, dam = G["cell"], P["L"]["plaster_dam_mm"]
    room = max(KEY_ROOM, dam + 1.0)  # another dam may stand against this face, just past its edge
    free = who & (G["near"] > 0)
    s1 = _lat(d_j, n)
    s2 = _lat(-d_k, n) if tied else None
    slide = s1 is None or np.linalg.norm(s1) > KEY_LEAN
    both = True
    if not slide:
        lean = s1
        if tied:
            both = s2 is not None and np.linalg.norm(s1 - s2) / 2 <= KEY_TAPER * 0.98
            lean = (s1 + s2) / 2 if both else s1
        dep = np.minimum(sp._depth(np.pad(free, 1), cell)[1:-1, 1:-1], np.minimum(G["near"], G["room"]))
        r = size / 2
        best = ([], r)
        while r >= KEY_LEAST:
            ok = np.argwhere(dep >= r + room)
            if len(ok) > 1500:
                ok = ok[:: len(ok) // 1500 + 1]
            if len(ok):
                at = G["pts"][ok[:, 0], ok[:, 1]]
                h, tip = KEY_DEEP * r, r - KEY_DEEP * r * KEY_TAPER
                if np.linalg.norm(lean) > 0.05:  # where it leans to has to be plain plaster of k as well
                    end = at - h * (n + lean)
                    good = _in(cells[k], end, -(tip + 1.0)) & (np.min([(end - q) @ m for q, m in _cav_sides(P)], axis=0) > tip + KEY_ROOM)
                    for f in P["fillers"]:
                        good &= np.array([bool(g) and f.tree.find_nearest(Vector(e))[3] > tip + KEY_ROOM for e, g in zip(end, good)])
                    good &= np.array([bool(g) and tree.find_nearest(Vector(e))[3] > tip + KEY_ROOM for e, g in zip(end, good)])
                    at = at[good]
                at = at[_clear(at, -h * (n + lean), r, taken)]
                got = _spread_out(at, 4, 5 * r)
                if len(got) > len(best[0]):
                    best = ([at[i] for i in got], r)
                if len(got) >= 3:
                    break
            r *= 0.85
        return [{"kind": "cone", "at": [float(x) for x in q], "n": [float(x) for x in n], "lean": [float(x) for x in lean], "r": best[1]} for q in best[0]], both
    # the pieces slide along each other here: a ridge along the way j goes, out through the edge of the block
    u = d_j - n * float(d_j @ n)
    if np.linalg.norm(u) < 1e-6:
        return [], True
    u = _unit(u)
    w = np.cross(n, u)
    both = not tied
    r = size / 2
    gu, gv = G["gu"], G["gv"]

    def on(q):
        """For points on the face: 1 plain plaster of both, 0 not, 2 out of the block."""
        a, b = np.round(((q - G["p"]) @ G["u"] - gu[0]) / cell).astype(int), np.round(((q - G["p"]) @ G["v"] - gv[0]) / cell).astype(int)
        ok = (a >= 0) & (b >= 0) & (a < len(gu)) & (b < len(gv))
        out = np.full(len(q), 2)
        A, B = a[ok], b[ok]
        out[ok] = np.where(G["room"][A, B] <= 0, 2, np.where(free[A, B] & (G["near"][A, B] > KEY_ROOM), 1, 0))
        return out
    start = np.argwhere(free & (G["near"] > r + KEY_ROOM) & (G["room"] > r))
    if len(start) > 2500:
        start = start[:: len(start) // 2500 + 1]
    if not len(start):
        return [], both
    at0 = G["pts"][start[:, 0], start[:, 1]]
    best = ([], r)
    while r >= KEY_LEAST:
        good, run = np.ones(len(at0), bool), np.full(len(at0), np.nan)
        side = [on(at0 + w * y) == 1 for y in (-(r + room), 0.0, r + room)]
        good &= side[0] & side[1] & side[2]
        for step in np.arange(cell, 7 * r + cell, cell):
            go = good & np.isnan(run)
            if not go.any():
                break
            q = [on(at0 + u * step + w * y) for y in (-(r + 1), 0.0, r + 1)]
            run[go & (q[1] == 2)] = step
            good &= ~(go & (q[1] != 2) & ((q[0] == 0) | (q[1] == 0) | (q[2] == 0)))
        ok = good & (run >= 2.5 * r)
        ok[ok] = _clear(at0[ok], u * run[ok][:, None], r, taken)
        got = _spread_out(at0[ok], 2, 5 * r)
        if len(got) > len(best[0]):
            best = ([(at0[ok][i], float(run[ok][i])) for i in got], r)
        if len(got) >= 2:
            break
        r *= 0.85
    # out to the side of the box: where a filler ends the plaster of one, more of the other may lie further out
    reach = lambda q: min(float((q - p) @ m) / -float(u @ m) for p, m in _cav_sides(P)[:4] if float(u @ m) < -1e-6)  # noqa: E731
    return [{"kind": "ridge", "at": [float(x) for x in q], "n": [float(x) for x in n], "along": [float(x) for x in u], "long": (reach(q) if P["fillers"] else far) + 6.0, "r": best[1]} for q, far in best[0]], both


# ------------------------------------------------------------ planning

def _laid(latex, L):
    """The turn that lays a relief on its flat back, or None when it lies there already."""
    co, tris = ms._world_tris(latex)
    b = measure._flat_back(co, *ms._tri_data(co, tris), flat=L["relief_flat"])
    if b is None or b[2][2] < -0.9999:
        return None
    R = Vector(b[2]).rotation_difference(Vector((0, 0, -1))).to_matrix()
    return Matrix.Translation((0, 0, -float((co @ np.array(R).T)[:, 2].min()))) @ R.to_4x4()


def _open_at(P, cells, k):
    """Where piece k can be poured from: ["top" and the numbers of the sides],
    the open top of the box first, then the side it takes most of."""
    cav, c = _cav_sides(P), P["cav"]
    size = [c[i + 3] - c[i] for i in range(3)]
    top, sides = [], []
    for i in (5, 0, 1, 2, 3):
        p, n = cav[i]
        ax = i // 2
        a, b = [q for q in range(3) if q != ax]
        F, o = np.array(P["frame"].to_3x3()), np.array(P["frame"].translation)
        cell = max(1.5, max(size) / 120)
        A, B = np.meshgrid(np.arange(c[a] + cell / 2, c[a + 3], cell), np.arange(c[b] + cell / 2, c[b + 3], cell), indexing="ij")
        q = np.zeros((A.size, 3))
        q[:, a], q[:, b], q[:, ax] = A.ravel(), B.ravel(), c[ax] if i % 2 == 0 else c[ax + 3]
        m = _in(cells[k], q @ F.T + o + n * 0.05).reshape(A.shape)
        if not m.any():
            continue
        half = float(sp._depth(np.pad(m, 1), cell).max())
        if i == 5 and half >= OPEN_LEAST:
            top = ["top"]
        elif i != 5 and half - EDGE >= OPEN_LEAST * 0.6:
            sides.append((-float(m.sum()), i))
    return top + [i for _, i in sorted(sides)]


def _poured_from(P, S, k, ways, pull, free=None):
    """The way to pour piece k where the least air stays: {"from", "air": [{"mm3",
    "at"}], "instead": how much would have stayed from the top or the biggest
    side, "tip": (degrees, the side to raise) when tipping the box lets the rest
    out}, and the pockets themselves. free: whether the piece also comes off along another way."""
    wet, least = S.wet(P["cells"][k]), P["L"]["plaster_air_mm3"]
    tried = []
    for w in ways:
        got = S.pockets(wet, w, EDGE, least)
        tried.append((sum(q["mm3"] for q in got), len(tried), w, got))
        if not got:
            break
    if not tried:
        return {"from": None, "air": [], "instead": 0.0, "tip": None}, []
    mm3, at, way, got = min(tried, key=lambda t: t[:2])
    out = {"from": way, "air": [{"mm3": q["mm3"], "at": q["at"]} for q in got], "instead": tried[0][0] if at else 0.0, "tip": None}
    down = -float(pull @ S.up(way))
    if got and P["pieces"][k]["catch"] is None and 0 < down < 0.5:  # it leaves a little downward as it is poured: raise the side it leaves toward
        side = max((i for i in range(4) if way == "top" or i // 2 != way // 2), key=lambda i: float(pull @ S.F[:, i // 2]) * (1 if i % 2 else -1))
        for f in np.linspace(1, 0, 11) if free else ():  # the least it has to be tipped: the most level way it still comes off
            d = _unit(pull + f * down * S.up(way))
            if free(d):
                pull, down = d, -float(d @ S.up(way))
                break
        out["tip"] = (int(math.ceil(math.degrees(math.asin(down)) + 2)), side)
    return out, got


def plan(latex, spec, data, settings, spouts=(), progress=None):
    """Everything about the mold but its solids: the pieces in the order they are
    poured, the way each comes off and whether it catches, the keys, the dams
    and the box."""
    say = progress or (lambda t: None)
    L, spec = moldbox.limits(data), check(spec, data)
    if ms._open_edges(latex.data):
        raise Trouble("The model has holes in its surface, so the plaster cannot be worked out. Press Repair mesh on the Scan tab.")
    if any(not moldbox._down(s) for s in spouts):
        raise Trouble("A spout on the model points away from the base. A plaster mold is poured through the base, so take it off first.")
    one = len(spec["pieces"]) < 2
    turn = _laid(latex, L) if one and spec["relief"] else None
    P = {"spec": spec, "kind": "block", "L": L, "notes": [], "turn": turn, "guide": None}
    if turn is not None:
        latex = moldbox._copy(latex, "ms_look_laid", turn @ latex.matrix_world)
    co, tris = ms.outside(latex)
    co, tris = np.asarray(co, float), np.asarray(tris)
    tree = moldbox._tree(co, tris)
    t = spec["wall_mm"]
    specs = [{"hs": [], "pull": [0.0, 0.0, 1.0], "order": 1}] if one else spec["pieces"]
    cells = [_cells(q) for q in specs]
    faces = _planes(cells)
    upright = [(p, n) for p, n in faces if abs(n[2]) < 0.02]
    # --- the way in for the casts: the original's own base, or a plug printed on the box's base
    P["spec"] = dict(spec, vents=False)
    say("Finding the pour opening")
    moldbox._ways(P, latex, co, tris, tree, list(spouts), settings, (Vector(upright[0][0]), Vector(upright[0][1])) if upright else None)
    floor = P["face"]
    # --- the box, square to the first upright cut
    if upright:
        X = Vector(upright[0][1])
    else:
        a = math.radians(moldbox._yaw(co))
        X = Vector((math.cos(a), math.sin(a), 0))
    X.z = 0
    X.normalize()
    ez = Vector((0, 0, 1))
    if np.ptp(co @ np.array(X)) < np.ptp(co @ np.array(ez.cross(X))):
        X = ez.cross(X)
    P["frame"] = Matrix((X, ez.cross(X), ez)).transposed().to_4x4()
    lc = co @ np.array(P["frame"].to_3x3())
    lo, hi = lc.min(0), lc.max(0)
    P["cav"] = [float(x) for x in (lo[0] - t, lo[1] - t, floor, hi[0] + t, hi[1] + t, hi[2] + t)]
    # --- the order: off as the cuts have it, poured the other way round
    height = [float(np.mean([p[2] for p in co[tris].mean(1)[_in(c, co[tris].mean(1))]] or [0.0])) for c in cells]
    order = [int(q.get("order", 1)) for q in specs]
    pour = sorted(range(len(specs)), key=lambda k: (-order[k], round(height[k] / max(1.0, 0.1 * float(np.ptp(co[:, 2])))), k))
    place = {k: i for i, k in enumerate(pour)}
    # --- what touches what
    say("Finding where the pieces meet")
    span = max(P["cav"][i + 3] - P["cav"][i] for i in range(3))
    grids = [_face(P, cells, tree, p, n, max(1.5, span / 150)) for p, n in faces]
    meet = []  # (the later one, the earlier one, the way from the earlier into the later, grid, mask)
    for G in grids:
        ids = {(int(a), int(b)) for a, b in zip(G["up"].ravel(), G["down"].ravel()) if a >= 0 and b >= 0 and a != b}
        for a, b in sorted(ids):
            who = (G["up"] == a) & (G["down"] == b)
            if float((who & (G["near"] > 0)).sum()) * G["cell"] ** 2 < 100:
                continue
            meet.append((a, b, G["n"], G, who) if place[a] > place[b] else (b, a, -G["n"], G, who))
    # --- does every piece come off
    say("Following every piece along its pull")
    solid = co, tris
    plug = [r for r in P["rods"] if r["kind"] == "pour" and not r.get("own")]
    if plug and not one:  # the plaster goes round the plug as well
        q = moldbox._copy(latex, "ms_tmp_plugged")
        for r in plug:
            _with_plug(q, r, floor, tree)
        solid = tuple(np.asarray(x) for x in ms._world_tris(q))
        ms._remove(q)
    pull = _Pull(solid[0], solid[1], floor, L["plaster_catch_mm"])
    pieces, P["marks"] = [], {}
    for k, q in enumerate(specs):
        mine = _in(cells[k], pull.pts, 0.02)
        walls = [n for a, b, n, _, _ in meet if a == k]  # those poured before it are still there
        edge = np.vstack([G["pts"][who & (G["near"] > 0.3)][::7] for a, b, _, G, who in meet if k in (a, b)] or [np.zeros((0, 3))])
        d, got = _best_pull(pull, mine, _unit(q.get("pull") or (0, 0, 1)), walls)
        more = pull.check(np.zeros(len(pull.pts), bool), d, edge) if len(edge) else None
        if more and more["mm"] > max(got["mm"], pull.tol):
            got = dict(got, mm=more["mm"], at=more["at"])
        off = math.degrees(math.acos(min(1.0, max(-1.0, float(d @ _unit(q.get("pull") or (0, 0, 1)))))))
        if off > 1.0 and got["mm"] <= pull.tol:
            P["notes"].append(f"Piece {k + 1} comes off {off:.0f}° from its arrow on the Cuts tab, the nearest way where nothing catches.")
        pieces.append({"spec": k, "pull": d, "order": order[k], "turned": off if off > 1.0 else 0.0, "catch": None})
        if got["mm"] > pull.tol:
            pieces[-1]["catch"] = {"mm": round(got["mm"], 2), "cm2": round(got["cm2"], 1), "at": got["at"]}
            P["marks"][k] = pull.patch(cells[k], d, floor)
            if not len(P["marks"][k]):  # so small that no triangle's middle catches: the one it is on
                P["marks"][k] = pull.co[pull.tris[[pull.tree.find_nearest(Vector(got["at"]))[2]]]]
    P["pieces"], P["pour"], P["specs"], P["cells"] = pieces, pour, specs, cells
    # --- the way each is poured
    say("Looking for air caught in each pour")
    S, how = plasterair.Space(P, pull.tree), {}
    for k in pour:
        mine = _in(cells[k], pull.pts, 0.02)
        how[k] = _poured_from(P, S, k, _open_at(P, cells, k), pieces[k]["pull"], lambda d: pull.check(mine, d, full=False, stop=pull.tol)["mm"] <= pull.tol)
    # --- what the plaster is spared where the outside follows the shape
    P["fillers"] = []
    if spec["outside"] == "shape":
        say("Following the shape with the outside")
        P["fillers"] = plasteroutside.plan(P, pull.tree, t, {q[0]["from"] for q in how.values()})
        if not P["fillers"]:
            P["notes"].append("The outside stays a plain block: following the shape would save next to nothing here.")
        for G in grids:  # the keys keep off them, and a face ends there
            pts = G["pts"].reshape(-1, 3)
            for f in P["fillers"]:
                near = np.array([-1.0 if d > 0 else f.tree.find_nearest(Vector(p))[3] for p, d in zip(pts, f.holds(pts))])
                G["room"] = np.minimum(G["room"], near.reshape(G["room"].shape))
        meet = [(a, b, n, G, who & (G["room"] > 0)) for a, b, n, G, who in meet]
        for f in P["fillers"]:
            S.inside |= (f.holds(S.world) > 0).reshape(S.inside.shape)
        if P["fillers"]:
            for k in pour:
                how[k] = _poured_from(P, S, k, [how[k][0]["from"]] if how[k][0]["from"] is not None else [], pieces[k]["pull"])
    # --- keys, and dams for what isn't poured yet
    say("Placing the keys")
    P["keys"], loose = [], []
    for a, b, n, G, who in meet:
        ks, both = _keys_on(P, G, who, tree, cells, a, b, n, pieces[a]["pull"], pieces[b]["pull"], order[a] == order[b], L["plaster_key_mm"], P["keys"])
        if not both:
            loose.append((a, b))
        P["keys"] += [dict(q, male=a, female=b) for q in ks]
        if not ks or (len(ks) < 2 and ks[0]["kind"] == "cone"):
            pair = sorted((a, b))
            text = f"Pieces {pair[0] + 1} and {pair[1] + 1} have room for {'one key' if ks else 'no key'} where they meet. Make the wall thicker, or line them up by their outside."
            if text not in P["notes"]:
                P["notes"].append(text)
    if loose:  # a key lets go one way only, so those pieces come off one after the other
        for i, k in enumerate(reversed(pour), 1):
            pieces[k]["order"] = i
    P["dams"] = []
    for a, b, n, G, who in meet:
        D = next((D for D in P["dams"] if D["side"] == a and abs(float(D["n"] @ n)) > 0.99999 and abs(float((D["p"] - G["p"]) @ n)) < 0.02), None)
        if D is None:
            P["dams"].append(D := {"side": a, "p": G["p"], "n": n, "faces": []})
        D["faces"].append(b)
    for D in P["dams"]:
        D["first"] = min(place[b] for b in D["faces"])  # the pour it goes up for; it stays up until its own piece is poured
    P["dams"].sort(key=lambda D: (D["first"], place[D["side"]]))
    P["pours"], P["air"] = [], {}
    for i, k in enumerate(pour):
        said, air = how[k]
        way = said["from"]
        if air:
            P["air"][k] = S.triangles(air, way, solid[0], solid[1])
        up = sorted({a for a, b, *_ in meet if b == k and place[a] > i}, key=place.get)
        P["pours"].append({"piece": k, **said, "dams": [j for j, D in enumerate(P["dams"]) if D["side"] in up and D["first"] <= i]})
        if way is None:
            P["notes"].append(f"Piece {k + 1} has too little room on the outside of the block to pour it through. Move a cut, or make the wall thicker.")
    P["closed"] = [q["piece"] for q in P["pours"] if q["from"] is None]
    if turn is not None:
        ms._remove(latex)
    return P


def ready(P, rep=None):
    """Whether this mold can be made as it is: every piece comes off and can be poured."""
    return not any(q["catch"] for q in P["pieces"]) and not P["closed"] and not (rep or {}).get("stuck")


# ------------------------------------------------------------ solids

def _bool(target, other, op):
    """The quick boolean on triangles only: a big flat face with a key's hole in
    it can come back with the hole closed over by a film of no thickness."""
    me = target.data
    n = np.empty(len(me.polygons), np.int32)
    me.polygons.foreach_get("loop_total", n)
    if len(n) and n.max() > 3:
        bm = bmesh.new()
        bm.from_mesh(me)
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3])
        bm.to_mesh(me)
        bm.free()
        me.update()
    return ms._fast_bool(target, other, op)


def _with_plug(obj, r, floor, tree, below=0.0):
    """The pour plug on the box's base joined to the original, as moldbox.py makes it: the plaster goes round both."""
    up, rad, long, t = Vector((0, 0, 1)), r["d"] / 2, r["z"] - floor, math.tan(math.radians(moldbox.PLUG_DEG))
    high = long + moldbox._sink(tree, Vector((*r["at"], r["z"])), up, rad)
    c = moldbox._cone((*r["at"], floor - below), up, rad + (high + below) * t, rad, high + below)
    _bool(obj, c, "UNION")
    ms._remove(c)


def _hs(c):
    return [(Vector(p), Vector(n)) for p, n in c]


def _join(objs, name):
    """Several solids as one."""
    objs = [o for o in objs if o is not None and len(o.data.polygons)]
    if not objs:
        return None
    for o in objs[1:]:
        _bool(objs[0], o, "UNION")
        ms._remove(o)
    objs[0].name = objs[0].data.name = name
    return objs[0]


def _flat_on(obj, p, n):
    """The corners, in order, of the side of a convex block that lies on this plane."""
    best = None
    for f in obj.data.polygons:
        if abs(float(np.array(f.normal) @ n)) > 0.9999 and abs(float((np.array(f.center) - p) @ n)) < 0.02 and (best is None or f.area > best.area):
            best = f
    return None if best is None else [np.array(obj.data.vertices[i].co, float) for i in best.vertices]


def _wider(poly, n, g):
    """A flat convex outline grown by g all round, in its own plane."""
    mid = np.mean(poly, axis=0)
    k = len(poly)
    lines = []
    for i in range(k):
        a, b = poly[i], poly[(i + 1) % k]
        if np.linalg.norm(b - a) < 1e-4:
            continue
        o = _unit(np.cross(b - a, n))
        if float((a - mid) @ o) < 0:
            o = -o
        lines.append((a + o * g, _unit(b - a)))
    out = []
    for (a, d), (b, e) in zip(lines[-1:] + lines[:-1], lines):
        m = float(np.cross(d, e) @ n)
        out.append(b if abs(m) < 1e-6 else a + d * (float(np.cross(b - a, e) @ n) / m))
    return out


def _slab(P, D, lo, hi, thick, wide=0.0, top=0.0, inset=0.0, keep=()):
    """A dam's plate: `thick` on its own piece's side of the cut, inside the
    box, as far as the pieces poured against it go and its own thickness on, so
    dams that meet there close. wide: more on both faces. inset: how far short
    of the box's sides it stops. keep: half-spaces it has to be in besides. Returns convex solids."""
    p, n = D["p"], D["n"]
    mine, inner = P["cells"][D["side"]], []
    for i, c in enumerate(mine):
        others = [h for j, q in enumerate(mine) if j != i for h in q]
        inner.append([(a + m * (0.0 if any(float(m @ b) < -0.99999 and abs(float((a - q) @ m)) < 0.02 for q, b in others) or abs(float(m @ n)) > 0.99999 and abs(float((a - p) @ n)) < 0.02 else P["L"]["box_gap_mm"]), m)
                      for a, m in c])
    cav = _cav_sides(P)
    walls = [(q + m * (inset if i < 4 else -top if i == 5 else 0.0), m) for i, (q, m) in enumerate(cav)]
    along = lambda c: [(a, m) for a, m in c if abs(float(m @ n)) < 0.99999]  # noqa: E731
    # what is poured against it, side by side: pieces that meet on the face overlap a little, so they join
    faces = [[(a - m * L_, m) for a, m in along(c)] for b in D["faces"] for c in P["cells"][b] for L_ in (P["L"]["plaster_dam_mm"],)
             if any(float(m @ n) < -0.99999 and abs(float((a - p) @ n)) < 0.02 for a, m in c)]
    out = []
    for c in inner:
        for f in faces:
            o = ms._region(_hs(along(c) + f + walls + list(keep) + [(p - n * wide, n), (p + n * (thick + wide), -n)]), lo, hi, "ms_tmp_slab")
            if len(o.data.polygons) and ms._volume(o) > 1.0:
                out.append(o)
            else:
                ms._remove(o)
    return out


def _inside(tree, p):
    h = tree.ray_cast(Vector(p), Vector((0.0123, 0.0321, 0.9994)))
    return h[0] is not None and h[1].dot(Vector((0.0123, 0.0321, 0.9994))) > 0


def _holds(objs, p):
    """Which of these solids has the point in it (or comes nearest)."""
    best = None
    for o in objs:
        tr = moldbox._tree(*ms._world_tris(o))
        d = 0.0 if _inside(tr, p) else tr.find_nearest(Vector(p))[3]
        if best is None or d < best[0]:
            best = (d, o)
    return best[1] if best and best[0] < 0.5 else None


def _bits(obj, least):
    """The loose bits of a solid that are big enough to keep, biggest first."""
    out = []
    for o in ms._split_loose(obj):
        if ms._volume(o) < least:
            ms._remove(o)
        else:
            out.append(o)
    return sorted(out, key=lambda o: -ms._volume(o))


def _part(obj, name, label, kind, pull, order, down, **more):
    return dict({"obj": obj, "name": name, "label": label, "kind": kind, "pull": [float(x) for x in pull], "order": order, "down": None if down is None else [float(x) for x in down]}, **more)


def build(latex, P, preview=False, progress=None):
    """The solids, in the scan's own coordinates. latex: the model the plan was
    made for, or a lighter copy of it. Returns (parts, looks, report): the box
    and the dams to print, and the plaster pieces and the original, to look at."""
    say = progress or (lambda t: None)
    L, turn = P["L"], P["turn"]
    if turn is not None:
        latex = moldbox._copy(latex, "ms_look_laid", turn @ latex.matrix_world)
    parts, looks, rep = moldbox.build(latex, P, preview, progress)
    rep["notes"] = list(P["notes"])
    block = next(q["obj"] for q in looks if q["name"] == "RUBBER_1")
    original = next(q["obj"] for q in looks if q["name"] == "ORIGINAL")
    walls = {i: next(q for q in parts if q["name"] == nm) for i, nm in enumerate(("BOX_END_1", "BOX_END_2", "BOX_SIDE_1", "BOX_SIDE_2"))}
    co = ms._world_tris(block)[0]
    lo, hi = co.min(0) - 60, co.max(0) + 60
    cav, w, g, dam = _cav_sides(P), L["box_wall_mm"], L["box_gap_mm"], L["plaster_dam_mm"]
    cells, pieces = P["cells"], P["pieces"]

    # --- the fillers, where the outside follows the shape
    fillers, rep["saved_mm3"] = [], 0.0
    if P["fillers"]:
        say("Shaping the fillers")
        rep["saved_mm3"] = ms._volume(block)
        for i, f in enumerate(P["fillers"], 1):
            cut = f.solid(back=2.0)
            _bool(block, cut, "DIFFERENCE")
            ms._remove(cut)
            o, m = f.solid("ms_look_filler"), Vector(-f.inward)
            holes = []
            for at in f.screws:
                holes.append(moldbox._cone(Vector(at) + m * 2, -m, plasteroutside.PILOT / 2, plasteroutside.PILOT / 2, plasteroutside.SCREW_IN + 2, 24))
                hole = moldbox._cone(Vector(at) - m * 2, m, L["box_screw_mm"] / 2, L["box_screw_mm"] / 2, w + 6, 24)
                _bool(walls[f.side]["obj"], hole, "DIFFERENCE")
                ms._remove(hole)
            moldbox._take(o, holes)
            fillers.append(_part(o, f"FILLER_{i}", f"Filler {i}", "filler", walls[f.side]["pull"], walls[f.side]["order"], -f.inward, side=f.side))
        rep["saved_mm3"] -= ms._volume(block)

    # --- the plaster
    say("Parting the plaster along the cuts")
    mine = {}
    for k, q in enumerate(P["specs"]):
        o = moldbox._copy(block, "ms_tmp_piece")
        if len(P["specs"]) > 1:
            cs = [_hs(c) for c in cells[k]]
            room = ms._region(cs[0], lo, hi) if len(cs) == 1 else ms._region_union(cs, lo, hi)
            if room is not None:
                _bool(o, room, "INTERSECT")
                ms._remove(room)
        mine[k] = _bits(o, CRUMB_MM3)
        if not mine[k]:
            raise Trouble(f"The cuts leave no plaster for piece {k + 1}. Check them on the Cuts tab.")
    ms._remove(block)

    # --- the dams
    dams = []
    if P["dams"]:
        say("Shaping the dams")
        round_ = moldbox._copy(original, "ms_tmp_round")
        for r in P["rods"]:
            if r["kind"] == "pour" and not r.get("own"):  # the plug stands there too
                _with_plug(round_, r, P["face"], moldbox._tree(*ms._world_tris(original)), 1.0)
        size = float(max(round_.dimensions))
        grown = ms._offset_solid(round_, L["plaster_dam_gap_mm"], max(0.4, size / 450.0), "ms_look_grown", merge=0.05)
        ms._remove(round_)
        made = {}
        for at_, D in enumerate(P["dams"]):
            j, p, n = D["side"], D["p"], D["n"]
            body = _join(_slab(P, D, lo, hi, dam, top=L["box_rim_mm"], inset=g), "ms_look_dam")
            if body is None:
                continue
            # its edges reach into slots in the sides of the box, straight out so a side still comes off; behind a filler there are none
            c_, up_ = P["cav"], np.array(P["frame"].to_3x3())[:, 2]
            base_ = np.array(P["frame"].translation)
            bands = [[(base_ + up_ * (c_[2] + plasteroutside.FOOT - 2.0), -up_)], [(base_ + up_ * (c_[5] - plasteroutside.FOOT + 2.0), up_)]]
            whole = [(s, None) for s in _slab(P, D, lo, hi, dam, top=L["box_rim_mm"])]
            if P["fillers"]:
                whole += [(s, 1) for b in bands for s in _slab(P, D, lo, hi, dam, top=L["box_rim_mm"], keep=b)]
            filled = {f.side for f in P["fillers"]}
            F, o = np.array(P["frame"].to_3x3()), np.array(P["frame"].translation)
            for i in range(4):
                q, m = cav[i]
                along = 1 if i < 2 else 0
                for s, band in whole:
                    if (band is not None) != (i in filled):
                        continue
                    poly = _flat_on(s, q, m)
                    if poly is None or len(poly) < 3:
                        continue
                    a = (np.array(poly) - o) @ F[:, along]
                    if a.min() < P["cav"][along] + CORNER or a.max() > P["cav"][along + 3] - CORNER:
                        continue
                    tab = _loft([Vector(x + m * 1.5) for x in poly], [Vector(x - m * TAB) for x in poly], "ms_tmp_tab")
                    big = _wider(poly, m, g)
                    slot = _loft([Vector(x + m * 1.0) for x in big], [Vector(x - m * (TAB + g)) for x in big], "ms_tmp_slot")
                    _bool(body, tab, "UNION")
                    _bool(walls[i]["obj"], slot, "DIFFERENCE")
                    ms._remove(tab)
                    ms._remove(slot)
            for s, _ in whole:
                ms._remove(s)
            for E in made.get(j, []):  # two dams of one piece meet at a corner: the later one stops short
                for s in _slab(P, E, lo, hi, dam, wide=g, top=L["box_rim_mm"] + 5):
                    _bool(body, s, "DIFFERENCE")
                    ms._remove(s)
            made.setdefault(j, []).append(D)
            _bool(body, grown, "DIFFERENCE")
            for f in P["fillers"]:
                s = f.solid(more=1.0)
                _bool(body, s, "DIFFERENCE")
                ms._remove(s)
            bits = _bits(body, 100 * DAM_LEAST * dam)
            if not bits:
                continue
            for q in P["keys"]:
                if q["male"] == j and abs(float(np.array(q["n"]) @ n)) > 0.99999 and abs(float((np.array(q["at"]) - p) @ n)) < 0.02:
                    on = _holds(bits, np.array(q["at"]) + n * min(1.0, dam / 2))
                    if on is not None:
                        s = _clipped(q, cav, lo, hi, P["fillers"])
                        _bool(on, s, "UNION")
                        ms._remove(s)
            for o_ in bits:
                m = len(dams) + 1
                dams.append(_part(o_, f"DAM_{m}", f"Dam {m}", "dam", pieces[j]["pull"], 0, n, side=j, dam=at_))
        ms._remove(grown)

    # --- keys in the plaster, and what stands in the windows
    say("Setting the keys in the plaster")
    for q in P["keys"]:
        at, n = np.array(q["at"]), np.array(q["n"])
        a, b = _holds(mine[q["male"]], at + n * 1.0), _holds(mine[q["female"]], at - n * 1.0)
        if a is None or b is None:
            continue
        s = _clipped(q, cav, lo, hi)  # the hollow runs right out, past where a filler was
        _bool(b, s, "DIFFERENCE")
        ms._remove(s)
        s = _clipped(q, cav, lo, hi, P["fillers"])
        _bool(a, s, "UNION")
        ms._remove(s)
    for q in P["pours"]:
        if q["from"] in (None, "top"):
            continue
        i, k = q["from"], q["piece"]
        p, m = cav[i]
        for c in cells[k]:
            hs = [(a + b * EDGE, b) for a, b in c] + [(a + b * EDGE, b) for j, (a, b) in enumerate(cav) if j // 2 != i // 2]
            for obj, out, op in ((walls[i]["obj"], w + 5, "DIFFERENCE"), (None, w, "UNION")):
                s = ms._region(_hs(hs + [(p + m * 0.5, -m), (p - m * out, m)]), lo, hi, "ms_tmp_window")
                if len(s.data.polygons):
                    on = obj or _holds(mine[k], _middle(s) + m * (w / 2 + 0.4))
                    if on is not None:
                        _bool(on, s, op)
                ms._remove(s)

    # --- what it all comes to
    place = {k: i for i, k in enumerate(P["pour"])}
    plaster, label = [], {}
    n = len(P["specs"])
    for k in range(len(P["specs"])):
        for i, o in enumerate(mine[k]):
            no = k + 1 if i == 0 else n + 1
            n += i > 0
            label.setdefault(k, []).append(no)
            plaster.append(_part(o, f"PLASTER_{no}", "Plaster mold" if len(P["specs"]) == 1 and len(mine[k]) == 1 else f"Plaster piece {no}", "plaster",
                                 pieces[k]["pull"], pieces[k]["order"], None, piece=k, number=no))
    plaster.sort(key=lambda q: q["number"])
    rep["numbers"] = label
    say("Checking the pieces against each other")
    rep["stuck"] = _stuck(plaster, place, L["plaster_catch_mm"])
    rep["pours_mm3"] = [sum(ms._volume(o) for o in mine[k]) for k in P["pour"]]
    rep["pieces"] = len(plaster)
    rep["dams"] = [q["label"] for q in dams]
    rep["dam_of"] = {q["label"]: q["dam"] for q in dams}  # which of the plan's dams each printed one is
    rep["keys"] = len(P["keys"])
    rep["key_mm"] = sorted({round(2 * q["r"], 1) for q in P["keys"]})
    marks = []
    for k, tri in P["marks"].items():
        marks.append(_part(_patch(tri), f"CATCH_{k + 1}", f"Where piece {k + 1} catches", "catch", (0, 0, 0), 0, None, piece=k))
    for k, tri in P["air"].items():
        if len(tri):
            marks.append(_part(_patch(tri), f"AIR_{k + 1}", f"Where air stays, piece {k + 1}", "air", (0, 0, 0), 0, None, piece=k))
    rep["notes"] += air_words(P, rep)
    out = plaster + [q for q in looks if q["kind"] == "original"] + marks
    for q in dams + plaster:
        ins._tidy(q["obj"])
        q["obj"].name = q["obj"].data.name = q["name"]
    for q in fillers:
        ins._tidy(q["obj"])
        q["obj"].name = q["obj"].data.name = q["name"]
    rep["fillers"] = {q["label"]: q["side"] for q in fillers}
    parts = [q for q in parts] + fillers + dams
    rep["open_parts"] = [q["label"] for q in parts + plaster if ms.mend_closed(q["obj"])]
    if turn is not None:
        ms._remove(latex)
        back = turn.inverted()
        for q in parts + out:
            q["obj"].data.transform(back)
            q["obj"].data.update()
            q["pull"] = [float(x) for x in back.to_3x3() @ Vector(q["pull"])]
            if q["down"] is not None:
                q["down"] = [float(x) for x in back.to_3x3() @ Vector(q["down"])]
    bpy.context.view_layer.update()
    return parts, out, rep


def _middle(o):
    return np.mean([np.array(v.co) for v in o.data.vertices], axis=0)


def _clipped(q, cav, lo, hi, fillers=()):
    """A key's solid, no further than the block goes."""
    s = key_solid(q)
    if q["kind"] == "ridge":
        r = ms._region(_hs(cav[:4]), lo, hi, "ms_tmp_clip")
        _bool(s, r, "INTERSECT")
        ms._remove(r)
        for f in fillers:
            if f.holds([np.array(q["at"]) + np.array(q["along"]) * x for x in np.linspace(0, q["long"], 9)]).max() > -2:
                r = f.solid(back=2.0)
                _bool(s, r, "DIFFERENCE")
                ms._remove(r)
    return s


def _patch(tris, thick=0.6):
    """Some of the model's triangles as thin closed plates on its surface, to show where something catches."""
    bm = bmesh.new()
    for a, b, c in tris:
        n = np.cross(b - a, c - a)
        if np.linalg.norm(n) < 1e-9:
            continue
        n = _unit(n)
        lo, hi = [bm.verts.new(p - n * 0.1) for p in (a, b, c)], [bm.verts.new(p + n * thick) for p in (a, b, c)]
        bm.faces.new(lo[::-1])
        bm.faces.new(hi)
        for i in range(3):
            j = (i + 1) % 3
            bm.faces.new((lo[i], lo[j], hi[j], hi[i]))
    return ms._new_obj("ms_look_catch", bm)


def _stuck(plaster, place, tol, most=2500):
    """Every plaster piece followed along its pull past the ones still there, as
    they were made, keys and all: [{"piece", "on", "mm"}] for each that doesn't pass."""
    out, trees = [], {q["name"]: moldbox._tree(*ms._world_tris(q["obj"])) for q in plaster}
    rng = np.random.default_rng(2)
    for q in plaster:
        co, tris = ms._world_tris(q["obj"])
        a, b, c = co[tris[:, 0]], co[tris[:, 1]], co[tris[:, 2]]
        cr = np.cross(b - a, c - a)
        ar = np.linalg.norm(cr, axis=1)
        k = rng.choice(len(tris), most, p=ar / ar.sum())
        r1, r2 = np.sqrt(rng.random(most)), rng.random(most)
        pts = a[k] * (1 - r1)[:, None] + b[k] * (r1 * (1 - r2))[:, None] + c[k] * (r1 * r2)[:, None] - cr[k] / ar[k][:, None] * 0.05
        size, d = float(np.ptp(co, axis=0).max()), Vector(q["pull"])
        for o in plaster:
            if o is q or place[o["piece"]] > place[q["piece"]] or o["piece"] == q["piece"]:
                continue
            tr, worst = trees[o["name"]], 0.0
            for p in pts:
                h = tr.ray_cast(Vector(p), d, 2 * size)
                if h[0] is None or h[1].dot(d) >= 0:
                    continue
                e = tr.ray_cast(h[0] + d * 1e-3, d, 4 * size)
                if e[0] is not None:
                    worst = max(worst, max(tr.find_nearest(h[0] + d * (e[3] * s))[3] for s in (0.2, 0.5, 0.8)))
            if worst > max(tol, 0.1):
                out.append({"piece": q["number"], "on": o["number"], "mm": round(worst, 2)})
    return out


# ------------------------------------------------------------ in words

def _names(a):
    a = [str(x) for x in a]
    return a[0] if len(a) == 1 else ", ".join(a[:-1]) + " and " + a[-1]


SIDE = ("end 1", "end 2", "side 1", "side 2")


def where(P, at):
    """Where on the model a spot is, in words: how high, and toward which side of the box."""
    if P["turn"] is not None:
        return "on the face"
    F, o = np.array(P["frame"].to_3x3()), np.array(P["frame"].translation)
    q, c = (np.array(at) - o) @ F, P["cav"]
    off = [(q[0] - (c[0] + c[3]) / 2) / (c[3] - c[0]), (q[1] - (c[1] + c[4]) / 2) / (c[4] - c[1])]
    i = 0 if abs(off[0]) >= abs(off[1]) else 1
    return f"{q[2] - max(0.0, c[2]):.0f} mm above the base, toward {SIDE[2 * i + (off[i] > 0)]} of the box"


def faults(P, rep=None):
    """Why this mold can't be made as it is, one sentence each; empty when it can."""
    out = []
    for k, q in enumerate(P["pieces"]):
        c = q["catch"]
        if c:
            area = f" over {c['cm2']:.1f} cm²" if c["cm2"] >= 0.1 else ""
            who = "The mold" if len(P["pieces"]) == 1 else f"Piece {k + 1}"
            out.append(f"{who} catches on the original by {c['mm']:.1f} mm{area}, deepest {where(P, c['at'])}.")
    for q in (rep or {}).get("stuck") or []:
        out.append(f"Piece {q['piece']} catches on piece {q['on']} by {q['mm']:.1f} mm on its way off.")
    for k in P["closed"]:
        out.append(f"Piece {k + 1} has no opening to pour it through.")
    return out


def _cm3(mm3):
    return f"{mm3 / 1000:.1f} cm³" if mm3 < 99500 else f"{mm3 / 1000:.0f} cm³"


def _air_help(q):
    """What to do about air that stays in a pour."""
    return f"Tip the box {q['tip'][0]}° so that {SIDE[q['tip'][1]]} is higher while you pour, and the air gets out" if q["tip"] else "Brush plaster into the marked places first, then pour"


def air_words(P, rep):
    """What there is to say about air in the pours, one sentence or two each."""
    out, many = [], len(P["pieces"]) > 1
    for q in P["pours"]:
        who = f"Piece {_names(rep['numbers'][q['piece']])}" if many else "The mold"
        if q["instead"] >= P["L"]["plaster_air_mm3"] and q["from"] != "top" and q["from"] is not None:
            out.append(f"{who} is poured through {SIDE[q['from']]}. The usual way would leave {_cm3(q['instead'])} of air under an overhang.")
        if q["air"]:
            n = len(q["air"])
            out.append(f"{who}: air stays in {moldbox._count(n, 'place')} while it is poured, {_cm3(sum(a['mm3'] for a in q['air']))}, marked yellow. {_air_help(q)}.")
    return out


def fix(P):
    """What to do about a piece that catches."""
    if P["spec"].get("searched"):
        return f"Plaster does not give, so this mold would lock. GnomeShell found no flat cuts into {P['spec']['searched']} pieces or fewer that free every piece. Fill the undercut on the original, try cuts of your own, or choose a rubber mold."
    return "Plaster does not give, so this mold would lock. Add or move a cut there, fill the undercut on the original, or choose a rubber mold." if len(P["pieces"]) > 1 else \
        "Plaster does not give, so this mold would lock. Add a cut there, fill the undercut on the original, or choose a rubber mold."


def mix(volume_mm3, mat, waste_pct):
    """The plaster to mix for a pour this big, waste included: liters of wet plaster, dry plaster and water in kg."""
    F = mat["facts"]
    vol, wp = volume_mm3 / 1e6 * (1 + waste_pct / 100), F["water_per_100"]["value"]
    kg = vol * F["wet_density_g_cc"]["value"] / (1 + wp / 100)
    return {"l": round(vol, 4), "kg": round(kg, 4), "water_kg": round(kg * wp / 100, 4)}


def off_order(P, rep):
    """The numbers of the pieces in the order they come off, those that come off together in one list."""
    by = {}
    for k, q in enumerate(P["pieces"]):
        by.setdefault(q["order"], []).extend(rep["numbers"][k])
    return [sorted(v) for _, v in sorted(by.items())]


def with_mix(texts, pours):
    """The order of the work with what to mix for each pour filled in (see mix)."""
    out = []
    for q in texts:
        for i, m in enumerate(pours):
            q = q.replace(f"{{mix:{i}}}", f"{{kg:{m['kg']:.4f}}} plaster into {{kg:{m['water_kg']:.4f}}} water")
        out.append(q)
    return out


def steps(P, rep):
    """The order of the work. {mix:0} stands for what the first pour takes, and so on (see with_mix)."""
    many = len(P["pieces"]) > 1
    screws, own = len(P["screws"] or []), any(r.get("own") for r in P["rods"])
    hold = f"screw it down from below ({moldbox._count(screws, 'screw')})" if screws else "glue it down"
    lay = "Lay the original on the base, flat back down," if P["spec"]["relief"] and not many else "Stand the original on the base"
    out = [("The model's spouts are printed as part of the base. " if own else "") + f"{lay} and {hold}."]
    if rep["fillers"]:
        out.insert(0, "Screw each filler to the inside of its side of the box, through the holes in the side: " + _names([f"{n.lower()} to {SIDE[i]}" for n, i in rep["fillers"].items()]) + ". They stay on it for every pour.")
    of = {}
    for name, k in rep["dam_of"].items():
        of.setdefault(k, []).append(name.split()[-1])
    set_, box = [], "Set the four sides around the base, clamp the ends, and seal the joints."
    dams = lambda a: f"dam{'s' if len(a) > 1 else ''} {_names(a)}"  # noqa: E731
    for i, q in enumerate(P["pours"]):
        need = [d for k in q["dams"] for d in of.get(k, [])]
        nos = rep["numbers"][q["piece"]]
        who = "the mold" if not many else f"piece{'s' if len(nos) > 1 else ''} {_names(nos)}"
        if i:
            out.append(f"Take off the sides{f' and {dams(set_)}' if set_ else ''}. Seal the new plaster faces and keys, and put separator on them, or the pieces bond.")
        if need:
            seal = "Fill the gap along the original and any open slot in the sides with clay."
            prop = " Prop each level dam from below." if any(P["dams"][k]["n"][2] < -0.7 for k in q["dams"]) and q["from"] == "top" else ""
            out.append(f"Stand {dams(need)} against the original, keys toward {who}.{prop} {box if not i else 'Set the sides back and clamp them.'} {seal}")
        else:
            out.append(box if not i else "Set the sides back, clamp them, and fill the open slots with clay.")
        turn = "" if q["from"] == "top" else f"Turn the box so the window in {SIDE[q['from']]} looks up, and prop it level. " if q["from"] is not None else ""
        to = "flush with the window" if turn else "up to the fill line"
        if q["air"]:
            turn += _air_help(q) + ". "
        out.append(f"{turn}Mix {{mix:{i}}} and pour {who} {to}. Tap the box to free the air, and let the plaster set.")
        set_ = need
    out.append("Take off the ends, then the sides, then the base.")
    if many:
        order = off_order(P, rep)
        out.append(f"Take the pieces off the original in this order: {', then '.join(_names(v) for v in order)}. Pull each one straight." if len(order) > 1 else "Pull the pieces straight off the original.")
    else:
        out.append("Lift the mold straight off the original.")
    out.append("Clean the edges and let the plaster dry to a constant weight.")
    if many:
        out.append("Fit the pieces together, keys into their hollows, and strap them together, opening up.")
    return out
