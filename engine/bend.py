"""A parting line that follows the shape, for a skin brushed in two halves.

A flat cut takes the seam wherever it happens to go: across fine detail, over
the flat side of a thin part, past a gap it should have opened. Here the surface
the halves part along leaves the flat cut by some way at each spot, h, measured
square to the cut. It is one height for each spot, so both halves, the flange
and the mother mold still come off along one straight pull: nothing of either
side can lie behind the other. How steep it may get is limited (MOST_SLOPE), so
the flange can be printed and brushed against.

find() looks for that surface: over a grid of spots, each with every height it
could take, it weighs the surface that would catch, the fine detail and thin
sides the seam would cross, the gaps it would miss, and how much it bends. It
gives the surface only where it is clearly better than the flat cut.

A Bend stands with its cut. Everywhere the engine asks on which side of that cut
something lies, mold_shell.past_cut() goes by the bend while it is in use (mold_shell.
bending), so the flange, the skin, the mother mold and what is counted on the
Cuts tab cannot disagree."""
import math

import bmesh
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

import keepoff
import mold_shell as ms

# All judgment, until a skin is brushed against one.
MOST_SLOPE = 0.7        # mm the surface may rise for each mm along it: 35 degrees
MOST_OFF = 45.0         # mm it may leave the flat cut
SPACING = 4.0           # mm between the spots of the grid; more on a big model
NEAR = 4.0              # mm to either side of the seam where detail counts as crossed
SKIM = 1.5              # and a thin part's flat side: less, or the middle of the part, which is where the seam should run, would count
DETAIL_W, THIN_W = 3.0, 3.0  # how much worse than plain surface that catches: a mm2 of detail, or of a thin part's side, at the seam
BENDS_W = 0.35          # and a mm of rise between two spots, so it stays flat where nothing is gained
KEEP_W = 30.0           # a mm2 of a place marked by hand for the seam to keep off: ten times fine detail
OFF_W = 0.02            # and a mm away from the flat cut at one spot
GAP_W = 25.0            # and a mm that the seam misses a closed gap by, at one spot
ROUNDS = 70
WORTH_MM = 20.0         # mm less of the seam over detail or a thin side
WORTH_PCT = 0.5         # or this much less of the surface that catches, in % of it
MORE_PCT = 1.5          # but never more than this much more of it, whatever the seam goes round
KEPT_PCT = 8.0          # to get past a place marked by hand it may be this much more
SAMPLES = 300_000
FOOT_LEAST = 25.0       # mm: to get past a marked place the feet may be this low instead of up to 80 mm
HAIR = 0.5              # mm: a cut this close beside the parting cut is that cut, grown or shrunk a little by whoever asks


class Bend:
    """h over a grid in the cut's own frame: x along the bench, y up, z out of the cut."""

    def __init__(self, point, normal, x0, y0, step, h, report=None):
        n = Vector([float(v) for v in normal]).normalized()
        self.point, self.normal = [float(v) for v in point], [float(v) for v in n]
        self.x0, self.y0, self.step, self.h = float(x0), float(y0), float(step), np.asarray(h, float)
        self.report, self._s = report or {}, None
        self.d = float(Vector(self.point).dot(n))
        self.R = np.array([np.cross((0.0, 0.0, 1.0), n), (0.0, 0.0, 1.0), n], float)  # rows: ex, ey, ez

    # ---- as it is sent and kept
    def as_dict(self):
        return {"point": self.point, "normal": self.normal, "x0": round(self.x0, 3), "y0": round(self.y0, 3), "step": round(self.step, 4),
                "n": list(self.h.shape), "h": np.round(self.h, 3).ravel().tolist()}

    # ---- the surface
    def at(self, x, y, of=None):
        """h (or another figure for each spot) at these places: straight between the corners of the grid's triangles, level past its edge."""
        h, s = self.h if of is None else of, self.step
        u = np.clip((np.asarray(x, float) - self.x0) / s, 0, h.shape[0] - 1 - 1e-9)
        v = np.clip((np.asarray(y, float) - self.y0) / s, 0, h.shape[1] - 1 - 1e-9)
        i, j = u.astype(int), v.astype(int)
        a, b = u - i, v - j
        p, q = h[i, j], h[i + 1, j + 1]
        return np.where(a >= b, p + a * (h[i + 1, j] - p) + b * (q - h[i + 1, j]), p + b * (h[i, j + 1] - p) + a * (q - h[i, j + 1]))

    def of(self, pts):
        """h at points given in the model's own coordinates."""
        q = np.asarray(pts, float)
        return self.at(q @ self.R[0], q @ self.R[1])

    def side(self, pts, sign=1.0, off=0.0):
        """How far points lie past the bent surface along the cut's normal (sign -1: along the other way)."""
        return sign * (np.asarray(pts, float) @ self.R[2] - self.d - off - self.of(pts))

    def stretch(self, x, y):
        """How much longer something is along the cut's normal than square to the surface there."""
        if self._s is None:
            gx, gy = np.gradient(self.h, self.step)
            self._s = np.sqrt(1 + gx ** 2 + gy ** 2)
        return self.at(x, y, self._s)

    def same(self, p, n):
        """(1 or -1, how far off) when (p, n) is this very cut, seen from its own
        or the other side, or one a hair beside it; else None."""
        m = np.asarray(n, float)
        m = m / max(1e-12, math.sqrt(float(m @ m)))
        c, off = float(m @ self.R[2]), float(np.asarray(p, float) @ self.R[2]) - self.d
        return None if abs(c) < 1 - 1e-6 or abs(off) > HAIR else (1 if c > 0 else -1, off)

    def most(self):
        return float(np.abs(self.h).max())

    # ---- solids
    def half(self, lo, hi, sign, off=0.0, name="ms_tmp_bent_half"):
        """Everything on one side of the bent surface, within the box lo..hi and well past it."""
        c = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]) @ self.R.T
        a, b = c.min(0) - 5.0, c.max(0) + 5.0
        far = (max(b[2], self.d) if sign > 0 else min(a[2], self.d)) + sign * (self.most() + 5.0)
        return self._between(a, b, lambda X, Y: self.d + off + self.at(X, Y), lambda X, Y: np.full_like(X, far), name)

    def layer(self, a, b, z0, z1, name="ms_tmp_layer"):
        """The sheet that lies from z0 to z1 off the surface, square to it, over
        a..b (x and y in the cut's frame). Its faces have the corners of half()'s,
        so what is made with the one and with the other meets exactly."""
        z = lambda q: lambda X, Y: self.d + self.at(X, Y) + q * self.stretch(X, Y)  # noqa: E731
        return self._between(np.asarray(a, float), np.asarray(b, float), z(z0), z(z1), name)

    def _between(self, a, b, low, high, name):
        xs, ys = self._lines(self.x0, self.h.shape[0], a[0], b[0]), self._lines(self.y0, self.h.shape[1], a[1], b[1])
        X, Y = np.meshgrid(xs, ys, indexing="ij")
        nx, ny = X.shape
        top, end = (np.stack([X, Y, z(X, Y)], -1).reshape(-1, 3) for z in (low, high))
        k = np.arange(nx * ny).reshape(nx, ny)
        p, q, r, s = k[:-1, :-1].ravel(), k[1:, :-1].ravel(), k[1:, 1:].ravel(), k[:-1, 1:].ravel()
        f = np.vstack([np.stack([p, q, r], 1), np.stack([p, r, s], 1)])  # the same diagonal as at()
        N = nx * ny
        rim = np.concatenate([k[:, 0], k[-1, 1:], k[-2::-1, -1], k[0, -2:0:-1]])
        nxt = np.roll(rim, -1)
        wall = np.vstack([np.stack([rim, rim + N, nxt + N], 1), np.stack([rim, nxt + N, nxt], 1)])
        V, F = np.vstack([top, end]) @ self.R, np.vstack([f[:, ::-1], f + N, wall[:, ::-1]])
        me = ms.bpy.data.meshes.new(name)
        me.from_pydata(V.tolist(), [], F.tolist())
        me.update()
        bm = bmesh.new()
        bm.from_mesh(me)
        ms.bpy.data.meshes.remove(me)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        o = ms._new_obj(name, bm)
        o.hide_render = True
        return o

    def _lines(self, x0, n, a, b):
        """The grid's lines within a..b, with the two ends."""
        x = x0 + self.step * np.arange(n)
        return np.concatenate([[a], x[(x > a + 0.5) & (x < b - 0.5)], [b]])


def finer(co, tris, longest):
    """The same surface with no edge longer than this, so where it crosses a bent surface is found well: (co, tris)."""
    co, tris = np.asarray(co, float), np.asarray(tris)
    if not len(tris) or max(np.linalg.norm(co[tris[:, k]] - co[tris[:, (k + 1) % 3]], axis=1).max() for k in range(3)) <= longest:
        return co, tris
    me = ms.bpy.data.meshes.new("ms_tmp_finer")
    me.from_pydata(co.tolist(), [], tris.tolist())
    bm = bmesh.new()
    bm.from_mesh(me)
    ms.bpy.data.meshes.remove(me)
    for _ in range(12):
        long = [e for e in bm.edges if e.calc_length() > longest]
        if not long:
            break
        bmesh.ops.subdivide_edges(bm, edges=long, cuts=1)
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3])
    bm.verts.index_update()
    out = np.array([v.co[:] for v in bm.verts], float), np.array([[v.index for v in f.verts] for f in bm.faces])
    bm.free()
    return out


# ------------------------------------------------------------ looking for it

def _spread(co, tris, n=SAMPLES):
    """Points all over the surface: (where, which triangle, how much surface each stands for)."""
    a, b, c = (co[tris[:, k]] for k in range(3))
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    upto = np.cumsum(area)
    i = np.arange(n) + 0.5
    k = np.minimum(np.searchsorted(upto, i * (upto[-1] / n)), len(tris) - 1)
    r, s = (i * 0.7548776662466927) % 1.0, (i * 0.5698402909980532) % 1.0
    over = r + s > 1
    r[over], s[over] = 1 - r[over], 1 - s[over]
    return a[k] + (b[k] - a[k]) * r[:, None] + (c[k] - a[k]) * s[:, None], k, float(upto[-1]) / n


def flags(co, tris, nrm, L):
    """(which triangles are fine detail, which are the side of a thin part)."""
    T = len(tris)
    cen, area = co[tris].mean(1), 0.5 * np.linalg.norm(np.cross(co[tris[:, 1]] - co[tris[:, 0]], co[tris[:, 2]] - co[tris[:, 0]]), axis=1)
    # detail: how sharply the surface turns between neighbors, as measure._detail counts it
    e = np.sort(np.vstack([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]]), axis=1)
    f = np.tile(np.arange(T), 3)
    key = e[:, 0].astype(np.int64) * (int(tris.max()) + 1) + e[:, 1]
    o = np.argsort(key, kind="stable")
    key, f = key[o], f[o]
    same = np.nonzero(key[1:] == key[:-1])[0]
    f1, f2 = f[same], f[same + 1]
    ang = np.arccos(np.clip(np.einsum("ij,ij->i", nrm[f1], nrm[f2]), -1, 1))
    gap = np.linalg.norm(cen[f1] - cen[f2], axis=1)
    tight = (ang / np.maximum(gap, 1e-6) > 1 / float(L["detail_mm"])) & (ang > math.radians(8)) & (gap < 2 * float(L["detail_mm"]))
    hit = np.zeros(T)
    np.add.at(hit, f1[tight], 1)
    np.add.at(hit, f2[tight], 1)
    # one sharp crease is not detail, a patch full of them is: the share of sharp surface within a few mm
    c = 5.0
    ijk = np.floor((cen - co.min(0)) / c).astype(int) + 1
    n = ijk.max(0) + 2
    flat = np.ravel_multi_index(ijk.T, n)
    A = np.bincount(flat, area, int(np.prod(n))).reshape(n)
    S = np.bincount(flat, area * (hit > 0), int(np.prod(n))).reshape(n)
    for ax in range(3):
        A, S = (g + np.roll(g, 1, ax) + np.roll(g, -1, ax) for g in (A, S))
    detail = (S / np.maximum(A, 1e-9)).ravel()[flat] > DETAIL_FULL
    return detail, cen, area


DETAIL_FULL = 0.45      # judgment: this share of the surface within some 7 mm turns sharply


def _thin_sides(co, tris, cen, nrm, ez, thin):
    """The triangles facing along the pull on a part thinner than this: a seam there runs over its flat side."""
    k = np.flatnonzero(np.abs(nrm @ ez) > 0.6)
    out = np.zeros(len(tris), bool)
    if not len(k):
        return out
    tree = BVHTree.FromPolygons(co.tolist(), tris.tolist())
    ray, some = tree.ray_cast, k[:: max(1, len(k) // 20000)]
    c, m = cen[some].tolist(), nrm[some].tolist()
    hit = np.array([(lambda h: h[0] is not None and h[3] < thin and abs(h[1].dot(Vector(d))) > 0.7)(ray(Vector(p) - Vector(d) * 1e-3, -Vector(d), thin)) for p, d in zip(c, m)], bool)
    if len(some) == len(k):
        out[k] = hit
        return out
    # the others go by their neighborhood
    cell = 4.0
    lo = co.min(0)
    n = np.floor((co.max(0) - lo) / cell).astype(int) + 2
    at = lambda q: np.ravel_multi_index(np.floor((cen[q] - lo) / cell).astype(int).T, n)  # noqa: E731
    yes, all_ = np.bincount(at(some), hit, int(np.prod(n))), np.bincount(at(some), minlength=int(np.prod(n)))
    out[k] = (yes / np.maximum(all_, 1))[at(k)] > 0.5
    return out


def _least_near(E, r, w):
    """For every height the least of E at one within r steps of it, plus w for each step away."""
    out = E.copy()
    for k in range(1, r + 1):
        np.minimum(out[..., k:], E[..., :-k] + w * k, out=out[..., k:])
        np.minimum(out[..., :-k], E[..., k:] + w * k, out=out[..., :-k])
    return out


def _settle(E, r, w):
    """The heights with about the least total cost: every spot tells its
    neighbors what each height would cost it, over and over (min-sum)."""
    M = [np.zeros_like(E) for _ in range(4)]  # from the left, the right, below, above
    for _ in range(ROUNDS):
        S = E + M[0] + M[1] + M[2] + M[3]
        new = []
        for k, (ax, way) in enumerate(((0, 1), (0, -1), (1, 1), (1, -1))):
            out = _least_near(S - M[k ^ 1], r, w)  # to that neighbor goes all but what it said itself
            out -= out.min(-1, keepdims=True)
            m = np.zeros_like(E)
            a, b = [slice(None)] * 3, [slice(None)] * 3
            a[ax], b[ax] = (slice(1, None), slice(None, -1)) if way > 0 else (slice(None, -1), slice(1, None))
            m[tuple(a)] = out[tuple(b)]
            new.append(0.5 * m + 0.5 * M[k])
        M = new
    return np.argmin(E + M[0] + M[1] + M[2] + M[3], -1)


def _even(h, most):
    """The nearest thing to h that nowhere rises more than most between neighbors, then smoothed a little."""
    lo, hi = h.copy(), h.copy()
    for _ in range(sum(h.shape)):
        was = lo.sum() - hi.sum()
        for g, f, s in ((lo, np.minimum, most), (hi, np.maximum, -most)):
            f(g[1:], g[:-1] + s, out=g[1:])
            f(g[:-1], g[1:] + s, out=g[:-1])
            f(g[:, 1:], g[:, :-1] + s, out=g[:, 1:])
            f(g[:, :-1], g[:, 1:] + s, out=g[:, :-1])
        if abs(lo.sum() - hi.sum() - was) < 1e-9:
            break
    return _soft((lo + hi) / 2)


def _soft(h):
    for ax in (0, 1):
        q = np.pad(h, [(2, 2) if k == ax else (0, 0) for k in (0, 1)], mode="edge")
        cut = lambda a, b: q[a:b if b else None] if ax == 0 else q[:, a:b if b else None]  # noqa: E731, B023
        h = (cut(0, -4) + 4 * cut(1, -3) + 6 * cut(2, -2) + 4 * cut(3, -1) + cut(4, 0)) / 16
    return h


def _past(h, off, R, d, x0, y0, g, most, pin, cost):
    """h moved just past every marked place it still runs over, to the side most
    of the place lies on already, no steeper than allowed. A place it cannot get
    past without moving what is pinned, or only with KEPT_PCT more that catches
    (cost(h), in %), stays as it was."""
    dear = cost(np.zeros_like(h)) + KEPT_PCT
    for p in off.pts:
        q = p @ R.T - np.array([0, 0, d])
        B = Bend((0, 0, 0), (0, 1, 0), x0, y0, g, h)
        s = q[:, 2] - B.at(q[:, 0], q[:, 1])
        if not len(p) or s.min() > 0.3 or s.max() < -0.3:
            continue
        for way in (1, -1) if (s > 0).mean() < 0.5 else (-1, 1):  # 1: h goes over the place, which then lies below it
            need = np.full(h.shape, -np.inf)
            i, j = (np.floor((q[:, a] - o) / g).astype(int) for a, o in ((0, x0), (1, y0)))
            for a in (0, 1):
                for b in (0, 1):
                    np.maximum.at(need, (np.clip(i + a, 0, h.shape[0] - 1), np.clip(j + b, 0, h.shape[1] - 1)), way * q[:, 2] + keepoff.CLEAR)
            up = way * h
            for smooth in (True, False):  # the crease it leaves is smoothed once, and what that took is put back
                up = np.maximum(up, need)
                for _ in range(sum(h.shape)):
                    was = up.sum()
                    for x in (up, up.T):
                        np.maximum(x[1:], x[:-1] - most, out=x[1:])
                        np.maximum(x[:-1], x[1:] - most, out=x[:-1])
                    if up.sum() - was < 1e-9:
                        break
                if smooth:
                    up = np.where(pin, up, _soft(up))
            if np.abs(way * up - h)[pin].max(initial=0.0) < 0.05 and np.abs(up).max() <= MOST_OFF and cost(way * up) <= dear:
                h = way * up
                break
    return h


def _crossed(lc, tris, h, marks):
    """How much of the seam, in mm, runs over each kind of marked triangle. h: the bend at every corner."""
    z = lc[:, 2] - h
    s = z[tris]
    on = ((s > 0).any(1) & (s <= 0).any(1))
    t, s = tris[on], s[on]
    ends, count = np.zeros((len(t), 2, 3)), np.zeros(len(t), int)
    for k in range(3):
        a, b = s[:, k], s[:, (k + 1) % 3]
        m = (a > 0) != (b > 0)
        f = np.where(m, a / np.where(m, a - b, 1), 0)[:, None]
        p = lc[t[:, k]] + (lc[t[:, (k + 1) % 3]] - lc[t[:, k]]) * f
        ends[m, np.minimum(count[m], 1)] = p[m]
        count[m] += 1
    ln = np.linalg.norm(ends[:, 0] - ends[:, 1], axis=1)
    return [float(ln[q[on]].sum()) for q in marks], float(ln.sum())


def _gap_span(tree, p):
    """The open stretch across the cut at a spot in a closed gap: (from, to), or None when it is open along the pull."""
    a, b = tree.ray_cast(Vector(p), Vector((0, 0, 1))), tree.ray_cast(Vector(p), Vector((0, 0, -1)))
    return None if a[0] is None or b[0] is None else (p[2] - b[3], p[2] + a[3])


def _catching(co, tris, B):
    """What of the surface (%) still catches when both halves part straight, along the flat cut and along the bent one: counted as
    everywhere else, with what lies hidden behind another part. The search itself goes by what faces the wrong way, which is far quicker."""
    C, n = ms.Catching(co, tris), B.R[2]
    return [100 * (C.over(past & ~C.base, n) + C.over(~past & ~C.base, -n)) / C.total for past in (C.cen @ n - B.d > 0, B.side(C.cen) > 0)]


def find(co, tris, point, normal, webs, L, width, foot=(0.0, 0.0), spouts=(), ends=()):
    """The parting surface that follows the shape. Its report says under "worth"
    whether it is clearly better than the flat cut, which else stays. co, tris: the original. webs: its closed gaps.
    width: how far the flange stands out. foot: how far out and how high the
    feet reach that hold it, where it stays flat, as it does round the spouts and
    where another seam ends on it (ends: [(a point of that seam, how far to either side of it)]). The
    places marked for seams to keep off (keepoff.now) weigh more than all else. The
    report also has "why", what it is good for, and the figures for both."""
    B = Bend(point, normal, 0, 0, 1, np.zeros((2, 2)))
    co, tris = np.asarray(co, float), np.asarray(tris)
    cr = np.cross(co[tris[:, 1]] - co[tris[:, 0]], co[tris[:, 2]] - co[tris[:, 0]])
    ln = np.linalg.norm(cr, axis=1)
    inside = ms.buried(co, tris)[ln > 1e-9]  # where parts of the model run into one another: no rubber ever touches it
    tris, nrm = tris[ln > 1e-9], (cr[ln > 1e-9] / ln[ln > 1e-9][:, None])
    if ms._tri_volume(co, tris) and np.einsum("ij,ij->", co[tris[:, 0]] - co.mean(0), np.cross(co[tris[:, 1]] - co.mean(0), co[tris[:, 2]] - co.mean(0))) < 0:
        nrm = -nrm
    lc = co @ B.R.T - np.array([0, 0, B.d])
    ln_ = nrm @ B.R.T
    y0, H = float(lc[:, 1].min()), float(np.ptp(lc[:, 1]))
    detail, _, area = flags(co, tris, nrm, L)
    cen = lc[tris].mean(1)
    base = (ln_[:, 1] < -0.98) & (cen[:, 1] < y0 + 0.01 * H + 0.2) | inside
    detail &= ~base
    off = keepoff.now()
    thin = _thin_sides(lc, tris, cen, ln_, np.array([0, 0, 1.0]), float(L["thin_mm"])) & ~base

    g = max(SPACING, float(max(np.ptp(lc[:, 0]), H)) / 90.0)
    pad = width + 24.0
    xs = np.arange(lc[:, 0].min() - pad, lc[:, 0].max() + pad + g, g)
    ys = np.arange(y0 - g, lc[:, 1].max() + pad + g, g)
    dz, r = MOST_SLOPE * g / 2, 2
    top = min(MOST_OFF, 0.45 * float(np.ptp(lc[:, 2])))
    K = int(top / dz)
    zs = dz * np.arange(-K, K + 1)
    nx, ny, nz = len(xs), len(ys), len(zs)

    p, k, each = _spread(lc, tris)
    n, on = ln_[k], ~base[k]
    i, j = (np.rint((p[:, a] - q[0]) / g).astype(int) for a, q in ((0, xs), (1, ys)))
    m = np.rint((p[:, 2] - zs[0]) / dz).astype(int)

    def grid(sel, w, lim):
        """The marked surface at every spot and height; past the last height it counts at that one, or not at all."""
        q = sel & on
        mm = np.clip(m[q], 0, nz - 1)
        w = np.full(int(q.sum()), w)
        if lim:
            w = np.where((m[q] < 0) | (m[q] >= nz), 0.0, w)
        return np.bincount(np.ravel_multi_index((i[q], j[q], mm), (nx, ny, nz)), w, nx * ny * nz).reshape(nx, ny, nz)
    tol = math.sin(math.radians(2.0))
    down, up = grid(n[:, 2] < -tol, each, False), grid(n[:, 2] > tol, each, False)
    # taken along +z what faces down and lies above the seam catches; along -z what faces up and lies below it
    E = (down.sum(-1, keepdims=True) - np.cumsum(down, -1)) + (np.cumsum(up, -1) - up)
    at = np.arange(nz)
    marks = [(grid(off.on((p + np.array([0, 0, B.d])) @ B.R, nrm[k]), each * KEEP_W, True), keepoff.CLEAR + 1.05 * g)] if off else []  # smoothing (_even) takes about a step off the top of a narrow rise
    for near, r_ in (*marks, (grid(detail[k], each * DETAIL_W, True), NEAR), (grid(thin[k], each * THIN_W * NEAR / SKIM, True), SKIM)):
        c, w = np.cumsum(np.pad(near, ((0, 0), (0, 0), (1, 0))), -1), max(1, int(round(r_ / dz)))
        E += c[..., np.minimum(at + w + 1, nz)] - c[..., np.maximum(at - w, 0)]
    E += OFF_W * np.abs(zs)
    tree = BVHTree.FromPolygons(lc.tolist(), tris.tolist())
    X, Y = np.meshgrid(xs, ys, indexing="ij")
    gaps = []
    for q in webs or []:
        c3 = B.R @ np.array(q["point"], float) - np.array([0, 0, B.d])
        span = _gap_span(tree, c3)
        if span is None or span[1] - span[0] < 6.0:
            continue
        mid, half = (span[0] + span[1]) / 2, (span[1] - span[0]) / 2 - 3.0
        gaps.append((c3, span))
        if abs(mid) - half < top:
            E[(np.abs(X - c3[0]) <= 1.6 * g) & (np.abs(Y - c3[1]) <= 1.6 * g)] += GAP_W * np.maximum(0, np.abs(zs - mid) - half)
    # flat at the bench, where the halves stand and the insert locks, and where the feet hold the flange
    low = lc[(lc[:, 1] < y0 + max(6.0, 0.03 * H))]
    def pinned(high):
        pin = Y <= y0 + 3 * g
        if high > 0:
            out = width - foot[0] - 2 * g
            pin |= ((X < low[:, 0].min() - out) | (X > low[:, 0].max() + out)) & (Y <= y0 + high + 2 * g)
        for s in spouts:
            c3 = B.R @ np.array([float(v) for v in s["top"]])
            pin |= np.hypot(X - c3[0], Y - c3[1]) < float(s["d"]) / 2 + width + 2 * g
        for q, wide in ends:
            pin |= np.abs(X - float(np.array(q, float) @ B.R[0])) <= wide + g
        return pin
    pin = pinned(foot[1])
    E[pin] += 1e6 * (np.abs(zs) > 1e-9)

    h = _even(zs[_settle(E, r, BENDS_W * dz)], MOST_SLOPE * g)
    for q, wide in ends:  # smoothing reaches a step or two into what is pinned, and another flat seam has to stand here
        h[np.abs(X - float(np.array(q, float) @ B.R[0])) <= wide + g] = 0.0
    total = float(area.sum())
    catch = lambda s: 100 * float(area[~base & (((s > 0) & (ln_[:, 2] < -tol)) | ((s <= 0) & (ln_[:, 2] > tol)))].sum()) / total  # noqa: E731
    if off:
        h = _past(h, off, B.R, B.d, xs[0], ys[0], g, MOST_SLOPE * g, pinned(min(foot[1], FOOT_LEAST)), lambda h: catch(cen[:, 2] - Bend(point, normal, xs[0], ys[0], g, h).at(cen[:, 0], cen[:, 1])))
    B = Bend(point, normal, xs[0], ys[0], g, h)

    # against the flat cut
    hv = B.at(lc[:, 0], lc[:, 1])
    (d0, t0), len0 = _crossed(lc, tris, np.zeros(len(lc)), (detail, thin))
    (d1, t1), len1 = _crossed(lc, tris, hv, (detail, thin))
    through = lambda f: [a + 1.0 < f(q) < b - 1.0 for q, (a, b) in gaps]  # noqa: E731
    g0, g1 = through(lambda q: 0.0), through(lambda q: float(B.at(q[0], q[1])))
    c0, c1 = _catching(co, tris, B)
    R = B.report = {"detail_mm": [round(d0), round(d1)], "thin_mm": [round(t0), round(t1)], "catch_pct": [round(c0, 1), round(c1, 1)],
                    "gaps": [int(sum(g0)), int(sum(g1))], "length_mm": [round(len0), round(len1)], "off_mm": round(B.most(), 1), "why": []}
    around = False
    if off:
        (k0, over0), (k1, over1) = off.share(lambda q: q @ B.R[2] - B.d), off.share(B.side)
        around = k1 < 0.5 * k0
        R["kept_off"] = {"places": len(off), "flat": over0, "bent": over1}
        if around:
            R["why"].append("kept")
    if sum(g1) > sum(g0):
        R["why"].append("gap")
    if d0 - d1 >= WORTH_MM:
        R["why"].append("detail")
    if t0 - t1 >= WORTH_MM:
        R["why"].append("thin")
    if c0 - c1 >= WORTH_PCT:
        R["why"].append("catch")
    # all of it on one scale, as it was looked for
    gain = (c0 - c1) / 100 * total + 2 * NEAR * (DETAIL_W * (d0 - d1) + THIN_W * (t0 - t1))
    worse = sum(g1) < sum(g0) or c1 > c0 + (KEPT_PCT if around else MORE_PCT) or (not around and gain <= 0 and sum(g1) == sum(g0)) or bool(off and k1 > k0 + 1e-9)
    R["worth"] = bool(R["why"] and not worse and B.most() > 1.0)
    return B
