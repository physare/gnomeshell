"""Parts that stand clear of the body (an arm, a raised leg, a head on a thin
neck), each measured on its own.

A skin peels off starting at the bottom opening, so every ring of it has to
stretch over whatever lies further from that opening. Rings are taken at equal
distances along the surface from the bottom, which makes them go round an arm
whichever way it points: level slices add the arm to the body beside it. Rings
that touch are chained together, and a chain that leads to a free end is a
part of its own. One that comes back to the body (an arm on the hip) is a
closed gap, and web.py finds those."""
import heapq
import math

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

import keepoff
import mold_shell as ms

CELLS = 150.0    # the size of the model in cells of the even mesh this works on
RING_CELLS = 3.0  # rings are this many cells apart
LEAST_LONG = 0.06  # a part shorter than this share of the model's size is a detail, not a limb
OVER = 100.0  # an opening across a place marked for seams to keep off comes after every other
LEAST_RATIO = 1.15  # the rings are measured to within about this: less than it is not a finding


def _even_mesh(latex_obj, cell):
    """(points, triangles) of the model with triangles of one size, or None if
    it isn't closed enough to make one."""
    me = latex_obj.data.copy()
    me.transform(latex_obj.matrix_world)
    o = ms._new_obj("ms_tmp_limbs", me)
    try:
        v0 = ms._tri_volume(*ms.outside(o))  # what bodies pushed into one another share counts once
        mod = o.modifiers.new("even", "REMESH")
        mod.mode, mod.voxel_size, mod.adaptivity = "VOXEL", cell, 0.0
        co, tris = ms._world_tris(o)
        if not len(tris) or v0 <= 0 or abs(abs(ms._tri_volume(co, tris)) / v0 - 1) > 0.15:
            return None
        return np.asarray(co, float), np.asarray(tris)
    finally:
        ms._remove(o)


def _links(tris):
    """Neighbors in the mesh, those across a shared edge too: (a, b), (mesh edges only)."""
    n = int(tris.max()) + 1
    e = np.vstack([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]])
    opp = np.concatenate([tris[:, 2], tris[:, 0], tris[:, 1]])
    e = np.sort(e, axis=1)
    key = e[:, 0].astype(np.int64) * n + e[:, 1]
    o = np.argsort(key, kind="stable")
    key, opp, e = key[o], opp[o], e[o]
    same = np.nonzero(key[1:] == key[:-1])[0]
    first = np.concatenate([[True], key[1:] != key[:-1]])
    return e[first], np.stack([opp[same], opp[same + 1]], 1)


def _distance(co, links, start):
    """How far each point is from the start points along the surface, and the
    point it was reached from."""
    n = len(co)
    a, b = np.concatenate([links[:, 0], links[:, 1]]), np.concatenate([links[:, 1], links[:, 0]])
    d = np.linalg.norm(co[a] - co[b], axis=1)
    o = np.argsort(a, kind="stable")
    b, d = b[o].tolist(), d[o].tolist()
    at = np.searchsorted(a[o], np.arange(n + 1)).tolist()
    far, prev = [math.inf] * n, [-1] * n
    heap = [(0.0, int(s)) for s in start]
    for _, s in heap:
        far[s] = 0.0
    while heap:
        f, i = heapq.heappop(heap)
        if f > far[i]:
            continue
        for k in range(at[i], at[i + 1]):
            j, g = b[k], f + d[k]
            if g < far[j]:
                far[j], prev[j] = g, i
                heapq.heappush(heap, (g, j))
    return np.array(far), prev


def _join(n, a, b):
    """Label for each of n things, the same for those linked by (a, b)."""
    lab = np.arange(n)
    while True:
        new = lab.copy()
        m = np.minimum(lab[a], lab[b])
        np.minimum.at(new, a, m)
        np.minimum.at(new, b, m)
        new = new[new]
        if (new == lab).all():
            return np.unique(lab, return_inverse=True)[1]
        lab = new


class Rings:
    """The model as rings at equal distances from its bottom, and how they hang together."""

    def __init__(self, latex_obj):
        size = float(max(latex_obj.dimensions))
        self.cell = cell = size / CELLS
        self.size = size
        self.ok = False
        got = _even_mesh(latex_obj, cell)
        if got is None:
            return
        self.co, self.tris = co, tris = got
        edges, across = _links(tris)
        start = np.nonzero(co[:, 2] < co[:, 2].min() + 0.75 * cell)[0]
        self.f, self.prev = _distance(co, np.vstack([edges, across]), start)
        w = self.w = RING_CELLS * cell
        seen = np.isfinite(self.f)  # not a separate bit inside or beside the model
        f = np.where(seen, self.f, 0.0)
        band = np.where(seen, np.floor(f / w), -1).astype(int)
        same = band[edges[:, 0]] == band[edges[:, 1]]
        self.node = _join(len(co), edges[same, 0], edges[same, 1])
        n = self.n = int(self.node.max()) + 1
        self.band = np.zeros(n, int)
        self.band[self.node] = band
        # how long each ring is: the line at the middle of its band
        ft = f[tris]
        kb = np.floor(ft.max(1) / w - 0.5).astype(int)
        lv = (kb + 0.5) * w
        cross = (ft.min(1) < lv) & (ft.max(1) >= lv) & (kb >= 0) & seen[tris].all(1)
        T, F, lv, kb = tris[cross], ft[cross], lv[cross], kb[cross]
        up = F >= lv[:, None]
        odd = np.where(up.sum(1) == 1, up.argmax(1), (~up).argmax(1))
        r = np.arange(len(T))

        def at(j):
            t = ((lv - F[r, odd]) / (F[r, j] - F[r, odd]))[:, None]
            return co[T[r, odd]] + (co[T[r, j]] - co[T[r, odd]]) * t
        seg = np.linalg.norm(at((odd + 1) % 3) - at((odd + 2) % 3), axis=1)
        mine = band[T] == kb[:, None]
        ok = mine.any(1)
        self.girth = np.bincount(self.node[T[r, mine.argmax(1)]][ok], weights=seg[ok], minlength=n)
        a, b = self.node[edges[:, 0]], self.node[edges[:, 1]]
        m = (a != b) & (band[edges[:, 0]] >= 0) & (band[edges[:, 1]] >= 0)
        self.near = [set() for _ in range(n)]
        for x, y in {(int(x), int(y)) for x, y in zip(a[m], b[m])}:
            self.near[x].add(y)
            self.near[y].add(x)
        self.roots = sorted(set(self.node[start].tolist()))
        self._hang()
        self.ok = True

    def _hang(self):
        """The links that everything beyond hangs on: {ring: the rings beyond it, itself first}."""
        top = self.n  # the open bottom, where every foot meets
        near = self.near + [set(self.roots)]
        for r in self.roots:
            near[r] = near[r] | {top}
        order, low, up, seq = {top: 0}, {top: 0}, {top: None}, [top]
        stack = [(top, iter(sorted(near[top])))]
        while stack:
            x, it = stack[-1]
            y = next(it, None)
            if y is None:
                stack.pop()
                if up[x] is not None:
                    low[up[x]] = min(low[up[x]], low[x])
            elif y not in order:
                order[y] = low[y] = len(order)
                up[y] = x
                seq.append(y)
                stack.append((y, iter(sorted(near[y]))))
            elif y != up[x]:
                low[x] = min(low[x], order[y])
        self.up, kids = up, {}
        for x in reversed(seq):
            kids[x] = [x] + [z for y in kids.pop(("k", x), []) for z in kids[y]]
            if up[x] is not None:
                kids.setdefault(("k", up[x]), []).append(x)
        # the way into x is the only one when nothing beyond it links back past it
        self.beyond = {x: kids[x] for x in seq if up[x] is not None and up[x] != top and low[x] > order[up[x]]}

    def ratio(self, x):
        """(how far ring x has to stretch over what lies beyond it, the ring there that is widest)."""
        far = self.beyond[x]
        by = {}
        for y in far:
            by[self.band[y]] = by.get(self.band[y], 0.0) + self.girth[y]
        b = max(by, key=by.get)
        return by[b] / self.girth[x], max((y for y in far if self.band[y] == b), key=lambda y: self.girth[y])

    def long(self, far):
        return (max(self.band[y] for y in far) - min(self.band[y] for y in far) + 1) * self.w

    def ring(self, x):
        """A few points round ring x."""
        p = self.co[self.node == x]
        return [[round(float(v), 1) for v in q] for q in p[::max(1, len(p) // 40)]]


def _smooth(p, times=6):
    p = np.array(p, float)
    for _ in range(times):
        if len(p) > 2:
            p[1:-1] = 0.5 * p[1:-1] + 0.25 * (p[:-2] + p[2:])
    return p


def _card(R, mesh, tree, join, tight, wide, cuts=(), every=None):
    """A seam card along a limb, from the ring where it joins to its widest one:
    (line on the surface, normals there, the card), or None when no flat card
    can follow it. The card's plane goes through the middle of the limb, and
    one straight up or down from the limb is tried first: the shell's upright
    cuts can run along it. every: a list to put each place that would do in, the
    ones along these cuts [(point, normal)] too: {"card", "score"}."""
    import seam  # it uses this file too
    J, T, W = (R.co[R.node == k].mean(0) for k in (join, tight, wide))
    A = T if np.linalg.norm(W - T) > 0.4 * np.linalg.norm(W - J) else J
    t = W - A
    if np.linalg.norm(W - J) < 3 * R.cell or np.linalg.norm(t) < 1e-6:
        return None
    t = t / np.linalg.norm(t)
    lo, hi = float((J - A) @ t), float((W - A) @ t)
    M = A + t * (lo + hi) / 2
    down = np.array((0.0, 0.0, -1.0)) + t * t[2]
    down = np.array((1.0, 0.0, 0.0)) - t * t[0] if np.linalg.norm(down) < 0.3 else down
    down = down / np.linalg.norm(down)
    side, best, K = np.cross(t, down), None, keepoff.now()
    size = lambda x: float(np.linalg.norm(np.diff(x, axis=0), axis=1).sum())  # noqa: E731
    rings = [np.array(R.ring(k)) for k in (tight, wide)]
    ways = [(M, t, down * math.cos(math.radians(a)) + side * math.sin(math.radians(a))) for a in range(0, 360, 30)]
    if every is not None:
        for p, n in cuts:  # in the cut's own plane, where that still runs through the limb
            n = np.array(n, float) / np.linalg.norm(n)
            t_ = t - n * float(t @ n)
            if np.linalg.norm(t_) < 0.8:
                continue
            t_, M_ = t_ / np.linalg.norm(t_), M - n * float((M - np.array(p, float)) @ n)
            ways += [(M_, t_, np.cross(n, t_)), (M_, t_, -np.cross(n, t_))]
    for M, t, o in ways:
        hit = tree.ray_cast(Vector(M), Vector(o))
        if hit[0] is None or hit[1].dot(Vector(o)) < 0.2:  # the middle isn't inside the limb: it bends too much
            continue
        half = (hi - lo) / 2
        got = seam.follow(*mesh, hit[0], t, o, half, half)
        if got is None or got[1] + got[2] < 1.97 * half:
            continue
        line = seam.thin_line(got[0], R.size / 150)
        if size(line) > 1.35 * 2 * half or any(np.linalg.norm(line[:, None] - r[None], axis=2).min() > 3 * R.cell for r in rings):
            continue  # it goes off somewhere else, or misses a ring it has to open
        nrm = np.array([tree.find_nearest(Vector(x))[1] for x in line])
        shut = float(np.mean([tree.ray_cast(Vector(x) + Vector(o), Vector(o), 50.0)[0] is not None for x in line[2:-2:2]] or [0]))
        score = 0.6 * float(nrm[:, 2].mean()) + 2.0 * shut + (OVER if K and K.hit(line) else 0.0)  # rather underneath than on show, with room for the card to stand out
        card = {"point": [round(float(x), 2) for x in hit[0]], "out": [round(float(x), 5) for x in o],
                "along": [round(float(x), 5) for x in t], "back": round(half, 1), "ahead": round(half, 1)}
        if every is not None:
            every.append({"card": card, "score": round(score, 3)})
        if best is None or score < best[0] - 1e-3:
            best = (score, line, nrm, card)
    return best and best[1:]


def _line(R, mesh, tree, inside, join, tight, wide):
    """The opening along a limb from where it joins to its widest ring: where a
    seam card meets it, or without one the straightest of the shortest paths on
    the model's own surface. Returns (points, normals there, the card or None)."""
    got = _card(R, mesh, tree, join, tight, wide)
    if got:
        return got
    ends = np.nonzero(R.node == wide)[0]
    mid = R.co[ends].mean(0)
    best, K = None, keepoff.now()
    q = R.co[ends] - mid
    _, _, V = np.linalg.svd(q, full_matrices=False)
    turn = np.arctan2(q @ V[1], q @ V[0])
    for a in np.linspace(-math.pi, math.pi, 13)[:-1]:
        i = int(ends[np.argmin(np.abs(np.angle(np.exp(1j * (turn - a)))))])
        path = [i]
        while R.prev[path[-1]] >= 0 and int(R.node[path[-1]]) in inside:
            path.append(R.prev[path[-1]])
        if len(path) < 4:
            continue
        p = _smooth(R.co[path[::-1]])
        st = np.diff(p, axis=0)
        st = st / np.maximum(np.linalg.norm(st, axis=1), 1e-9)[:, None]
        bend = float(np.arccos(np.clip((st[1:] * st[:-1]).sum(1), -1, 1)).sum())
        hits = [tree.find_nearest(Vector(x)) for x in p]
        score = bend + 0.6 * float(np.mean([h[1].z for h in hits])) + (OVER if K and K.hit([h[0] for h in hits]) else 0.0)
        if best is None or score < best[0]:
            best = (score, hits)
    return None if best is None else ([list(h[0]) for h in best[1]], [list(h[1]) for h in best[1]], None)


def openings(latex_obj, covered=None, progress=None, rings=None, cuts=None):
    """The parts that need an opening of their own, the tightest first:
    [{"ratio", "line": points from where it joins to its widest part, "out":
    level direction away from the surface, "card": the seam card along it (see
    seam.lean_solid) or None when a flat card can't follow it, "tight" and
    "wide": points round the two rings}], or None if the model is too open to
    tell. covered: points along the main opening; what it already opens isn't
    listed again. cuts: the mother mold's, [(point, normal)]; then each has
    "spots" as well, every place a card for it could go. rings: the model's
    Rings, when they're at hand."""
    R = rings or Rings(latex_obj)
    if not R.ok:
        return None
    from_ = set()
    if covered is not None and len(covered):
        for p in np.asarray(covered, float):
            from_.add(int(R.node[np.argmin(((R.co - p) ** 2).sum(1))]))
    out, tree, taken, count = [], None, set(), np.bincount(R.node, minlength=R.n)
    rated = []
    for y, far in R.beyond.items():
        if R.girth[y] > 0 and R.long(far) >= LEAST_LONG * R.size and not from_ & set(far) and count[far].sum() < 0.5 * count.sum():
            r, wide = R.ratio(y)
            if r >= LEAST_RATIO:
                rated.append((r, y, wide))
    for r, y, wide in sorted(rated, key=lambda o: -o[0]):
        if taken & set(R.beyond[y]):
            continue
        # back toward the body for as long as the rings are tighter than the widest part beyond them
        a = y
        while R.up[a] in R.beyond and not from_ & set(R.beyond[R.up[a]]) and not taken & set(R.beyond[R.up[a]]) and \
                R.girth[R.up[a]] * 1.05 < r * R.girth[y]:
            a = R.up[a]
        taken.update(R.beyond[a])
        out.append(((r, y, wide), set(R.beyond[a]), a))
    # two feet with nothing under them: each leg past the first has to open as far as where they meet
    if len(R.roots) > 1:
        whole = np.bincount(R.band[R.band >= 0], weights=R.girth[R.band >= 0])
        for r in R.roots:
            leg, x = [r], r
            while True:
                up = [y for y in R.near[x] if R.band[y] > R.band[x]]
                if len(up) != 1 or len([z for z in R.near[up[0]] if R.band[z] < R.band[up[0]]]) != 1:
                    break
                x = up[0]
                leg.append(x)
            if from_ & set(leg) or R.long(leg) < LEAST_LONG * R.size:
                continue
            tight = min((y for y in leg if R.girth[y] > 0), key=lambda y: R.girth[y], default=None)
            if tight is not None and up:
                ratio = float(whole[R.band[x]:].max() / R.girth[tight])
                if ratio >= LEAST_RATIO:
                    out.append(((ratio, tight, x), set(leg), r))
    found = []
    for (ratio, tight, wide), far, join in sorted(out, key=lambda o: -o[0][0]):
        if tree is None:  # the model itself, so the line lies on it
            co, tris = ms.outside(latex_obj)
            tree = BVHTree.FromPolygons([tuple(v) for v in co], [tuple(t) for t in tris])
        got = _line(R, (co, tris), tree, far, join, tight, wide)
        if got is None:
            continue
        line, nrm, card = got
        o = np.mean(np.array(nrm), axis=0)
        o[2] = 0.0
        if np.linalg.norm(o) < 1e-3:
            o = np.array(line[-1]) - np.array(line[0])
            o[2] = 0.0
        o = o / (np.linalg.norm(o) or 1.0)
        found.append({"ratio": round(float(ratio), 2), "line": [[round(float(v), 1) for v in p] for p in line], "out": [round(float(v), 4) for v in o],
                      "card": card,
                      "tight": R.ring(tight), "wide": R.ring(wide)})
        if cuts is not None:
            found[-1]["spots"] = []
            _card(R, (co, tris), tree, join, tight, wide, cuts, found[-1]["spots"])
    return found
