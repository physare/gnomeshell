"""Gap webs: a thin flat sheet across a gap you can see through, such as
between the legs or between an arm and the body. The latex goes straight
across it instead of down into the gap, so the skin comes off, and the
concrete gets a thin fin there that is punched out afterwards.

A gap is found by looking at the model from a direction: the places you can
see through that are closed in all round (legs, crotch and base around the
gap between the legs) are gaps. The best direction for a gap is the one that
looks most squarely through it, which is where it shows biggest."""
import math

import bmesh
import numpy as np

import mold_shell as ms
import split as sp

EZ = np.array((0.0, 0.0, 1.0))
MARGIN = 3.0  # how far the web reaches into the model all round, so it joins
EDGE_PASSES = 4  # rounds of letting the web's edge settle smoothly inside the model
EDGE_STEPS = 60  # smoothing steps along the edge in each round
EDGE_SPIKE_MM = 6.0  # an edge cell this far off the cells round it is left out
FILL_MM = 60.0  # how far past the see-through part the web may spread to meet the model at its own depth
FILL_LEAK_MM = 8.0  # how far it spreads when the air at its depth isn't closed in
FILL_GAP_MM = 40.0  # both are for a gap about this wide (square root of its area), and grow with a bigger one


def direction(az, tilt):
    """Looking direction from degrees: az round the vertical, tilt up or down."""
    a, t = math.radians(az), math.radians(tilt)
    return np.array((math.cos(t) * math.cos(a), math.cos(t) * math.sin(a), math.sin(t)))


def angles(d):
    d = np.asarray(d, float) / np.linalg.norm(d)
    return math.degrees(math.atan2(d[1], d[0])), math.degrees(math.asin(max(-1.0, min(1.0, d[2]))))


def _frame(d):
    d = np.asarray(d, float)
    d = d / np.linalg.norm(d)
    u = np.cross(EZ, d)
    if np.linalg.norm(u) < 1e-6:
        u = np.array((1.0, 0.0, 0.0))
    u /= np.linalg.norm(u)
    return d, u, np.cross(d, u)


class View:
    """The model seen along d on a grid: which cells it covers, and how near
    and far it reaches in each."""

    def __init__(self, co, tris, d, cell):
        self.d, self.u, self.v = _frame(d)
        self.cell = cell
        P = np.stack([co @ self.u, co @ self.v], 1)
        D = co @ self.d
        self.lo = P.min(0) - 4 * cell
        hi = P.max(0) + 4 * cell
        self.W, self.H = int((hi[0] - self.lo[0]) / cell) + 1, int((hi[1] - self.lo[1]) / cell) + 1
        n = self.W * self.H
        near = np.full(n, np.inf)
        far = np.full(n, -np.inf)
        tp, td = P[tris], D[tris]
        p0, p1, p2 = tp[:, 0], tp[:, 1], tp[:, 2]
        ext = np.maximum(np.maximum(p0, p1), p2) - np.minimum(np.minimum(p0, p1), p2)  # max and min along so short an axis take five times as long
        ext = np.maximum(ext[:, 0], ext[:, 1])
        # sample every triangle finely enough that no cell it covers is missed
        k = np.maximum(1, np.ceil(ext / (0.5 * cell))).astype(int)
        for kk in np.unique(k):
            sel = np.nonzero(k == kk)[0]
            a, b = np.meshgrid(np.arange(kk + 1), np.arange(kk + 1))
            m = (a + b) <= kk
            w1, w2 = a[m] / kk, b[m] / kk
            w0 = 1 - w1 - w2
            W3 = np.stack([w0, w1, w2], 1)  # (s, 3)
            for chunk in np.array_split(sel, max(1, len(sel) * len(W3) // 2_000_000 + 1)):
                q = (W3 @ tp[chunk]).reshape(-1, 2)
                z = (td[chunk] @ W3.T).reshape(-1)
                idx = self._cells(q)
                np.minimum.at(near, idx, z)
                np.maximum.at(far, idx, z)
        self.near = near.reshape(self.H, self.W)
        self.far = far.reshape(self.H, self.W)
        self.solid = np.isfinite(self.near)

    def _cells(self, q):
        ij = np.floor((q - self.lo) / self.cell).astype(int)
        ij[:, 0] = np.clip(ij[:, 0], 0, self.W - 1)
        ij[:, 1] = np.clip(ij[:, 1], 0, self.H - 1)
        return ij[:, 1] * self.W + ij[:, 0]

    def cell_of(self, p):
        p = np.asarray(p, float)
        i = int((p @ self.u - self.lo[0]) / self.cell)
        j = int((p @ self.v - self.lo[1]) / self.cell)
        return j, i

    def point(self, j, i, depth):
        x = self.lo[0] + (i + 0.5) * self.cell
        y = self.lo[1] + (j + 0.5) * self.cell
        return self.u * x + self.v * y + self.d * depth


def _grow(g, n=1):
    for _ in range(n):
        h = g.copy()
        h[1:] |= g[:-1]
        h[:-1] |= g[1:]
        h[:, 1:] |= g[:, :-1]
        h[:, :-1] |= g[:, 1:]
        g = h
    return g


def _holes(view):
    """Cells you can see through that are closed in all round, labelled."""
    s = _grow(view.solid, 1)  # close hairline cracks
    empty = ~s
    out = np.zeros_like(empty)
    out[0], out[-1], out[:, 0], out[:, -1] = empty[0], empty[-1], empty[:, 0], empty[:, -1]
    n = out.sum()
    while True:
        out = _grow(out, 4) & empty
        m = out.sum()
        if m == n:
            break
        n = m
    lab, count = sp._label(empty & ~out)
    return lab, count, s


def _depth(view, hole, s):
    """Where the web goes along the looking direction: through the middle of
    the model all round the gap."""
    ring = _grow(hole, 3) & s & view.solid
    if not ring.any():
        return None
    return float(np.median((view.near[ring] + view.far[ring]) / 2))


def _find_label(lab, j, i, reach):
    H, W = lab.shape
    if 0 <= j < H and 0 <= i < W and lab[j, i]:
        return lab[j, i]
    j0, j1, i0, i1 = max(0, j - reach), min(H, j + reach + 1), max(0, i - reach), min(W, i + reach + 1)
    win = lab[j0:j1, i0:i1]
    ys, xs = np.nonzero(win)
    if not len(ys):
        return 0
    k = np.argmin((ys + j0 - j) ** 2 + (xs + i0 - i) ** 2)
    return win[ys[k], xs[k]]


def _coarse(co):
    return max(1.0, float(np.ptp(co, axis=0).max()) / 90.0)


def _fine(co):
    return min(1.0, max(0.35, float(np.ptp(co, axis=0).max()) / 350.0))


def _gap_at(co, tris, d, cell, point, reach_mm=12.0):
    """The gap that point is in (or next to), seen along d: (area mm2, view, hole mask, label grid, s)."""
    view = View(co, tris, d, cell)
    lab, count, s = _holes(view)
    if not count:
        return 0.0, view, None, s
    j, i = view.cell_of(point)
    L = _find_label(lab, j, i, int(reach_mm / cell))
    if not L:
        return 0.0, view, None, s
    hole = lab == L
    view.lab = lab
    return float(hole.sum()) * cell * cell, view, hole, s


def best_for_point(latex_obj, point, look, progress=None):
    """Click a gap: the direction near `look` that sees most squarely through
    the gap at `point`. Returns a web record, or None if there's no closed gap there."""
    co, tris = ms.outside(latex_obj)
    cell = _coarse(co)
    az0, t0 = angles(look)
    looks = []
    for az in range(-45, 46, 15):
        for tl in (-20, 0, 20):
            t = max(-80, min(80, t0 + tl))
            looks.append((_gap_at(co, tris, direction(az0 + az, t), cell, point)[0], az0 + az, t))
    if max(f[0] for f in looks) <= 0:
        return None
    az, tl = _middle(looks)
    az, tl = _refine(co, tris, point, az, tl, cell)
    return _record(co, tris, point, az, tl, cell)


def _middle(looks):
    """The middle of the directions that see the gap about as big as the best
    one does: a gap often looks the same over a spread of angles."""
    top = max(f[0] for f in looks)
    near = [f for f in looks if f[0] >= 0.97 * top]
    # turn is averaged on doubled angles, since looking from the front or the back is the same web
    z = sum(np.exp(2j * math.radians(f[1])) for f in near)
    ref = max(near)[1]
    az = math.degrees(np.angle(z)) / 2
    az += 180 * round((ref - az) / 180)  # the copy of it nearest the best look
    return az, float(np.mean([f[2] for f in near]))


def _refine(co, tris, point, az, tl, cell):
    """A closer look round a direction, on a finer grid: along each of turn and
    tilt, fit a curve through the gap's size either side and go to its peak,
    so a gap that looks the same over a range of angles is faced square on."""
    fine = cell / 2
    size = lambda a, t: _gap_at(co, tris, direction(a, max(-80, min(80, t))), fine, point)[0]  # noqa: E731
    f0 = size(az, tl)
    for step in (8.0, 4.0):
        for axis in (0, 1):
            da, dt = (step, 0) if axis == 0 else (0, step)
            fm, fp = size(az - da, tl - dt), size(az + da, tl + dt)
            if fm > f0 * 1.01 and fm >= fp:  # clearly bigger that way (not just grid noise)
                off = -step
            elif fp > f0 * 1.01:
                off = step
            else:
                den = fm - 2 * f0 + fp
                off = 0.0 if den >= 0 else max(-step, min(step, step * (fm - fp) / (2 * den)))
            if abs(off) > 0.5:
                na, nt = (az + off, tl) if axis == 0 else (az, max(-80, min(80, tl + off)))
                fn = size(na, nt)
                if fn >= f0 * 0.98:  # the peak of the curve, or near enough
                    az, tl, f0 = na, nt, max(fn, f0)
    return az, tl


def _record(co, tris, point, az, tilt, cell):
    a, view, hole, s = _gap_at(co, tris, direction(az, tilt), cell, point)
    if hole is None:
        return None
    depth = _depth(view, hole, s)
    ys, xs = np.nonzero(hole)
    jc, ic = float(ys.mean()), float(xs.mean())
    # the middle of the gap, on the web
    j, i = ys[np.argmin((ys - jc) ** 2 + (xs - ic) ** 2)], xs[np.argmin((ys - jc) ** 2 + (xs - ic) ** 2)]
    p = view.point(j, i, depth)
    return {"point": [float(x) for x in p], "az": round(float(az) % 360, 1), "tilt": round(float(tilt), 1),
            "area": round(a / 100.0, 1)}  # cm2


def find(latex_obj, progress=None):
    """Every closed gap you can see through, each looked at from its best direction."""
    co, tris = ms.outside(latex_obj)
    cell = _coarse(co)
    span = float(np.ptp(co, axis=0).max())
    min_area = max(30.0, (span * 0.04) ** 2)
    found = []  # (area, az, tilt, centre)
    dirs = [(az, tl) for tl in (0, -20, 20) for az in range(0, 180, 15)]
    for k, (az, tl) in enumerate(dirs):
        if progress:
            progress(f"Looking for gaps ({k + 1} of {len(dirs)})")
        if k % ms.WORKERS == 0:
            views = ms.side_by_side(lambda q: View(co, tris, direction(*q), cell), dirs[k:k + ms.WORKERS])
        view = views[k % ms.WORKERS]
        lab, count, s = _holes(view)
        for L in range(1, count + 1):
            hole = lab == L
            a = float(hole.sum()) * cell * cell
            if a < min_area:
                continue
            depth = _depth(view, hole, s)
            if depth is None:
                continue
            ys, xs = np.nonzero(hole)
            c = view.point(float(ys.mean()), float(xs.mean()), depth)
            j, i = ys[np.argmin((ys - ys.mean()) ** 2 + (xs - xs.mean()) ** 2)], xs[np.argmin((ys - ys.mean()) ** 2 + (xs - xs.mean()) ** 2)]
            found.append((a, az, tl, c, view.point(j, i, depth), view, _grow(hole, 2)))
    # the same gap seen from several directions: keep the best look at each
    found.sort(key=lambda f: -f[0])
    keep = []
    for f in found:
        if not any(_same_gap(f, g) for g in keep):
            keep.append(f)
    out = []
    for k, (a, az, tl, c, p, _, _) in enumerate(keep[:6]):
        same = [(g[0], g[1], g[2]) for g in found if _same_gap(g, keep[k])]
        az, tl = _middle(same)
        if progress:
            progress(f"Finding the best angle for gap {k + 1} of {min(len(keep), 6)}")
        az, tl = _refine(co, tris, p, az, tl, cell)
        r = _record(co, tris, p, az, tl, cell)
        if r:
            out.append(r)
    return out


def outline(latex_obj, webs):
    """Where each gap (a record from find) is on the model: its edge as loops of
    points, the outside one first, on the plane its web goes across."""
    co, tris = ms.outside(latex_obj)
    cell = _fine(co)
    out = []
    for w in webs:
        _, view, hole, s = _gap_at(co, tris, direction(w["az"], w["tilt"]), cell, w["point"])
        depth = None if hole is None else _depth(view, hole, s)
        if depth is None:  # too fine a gap for the closer look: just its middle
            out.append([])
            continue
        open_ = _clean(_grow(hole, 1) & ~view.solid | hole)  # the look for gaps closes hairline cracks by a cell
        loops = []
        for q in _edges(open_):
            for _ in range(3):  # off the grid's own steps
                q = 0.5 * q + 0.25 * (np.roll(q, 1, 0) + np.roll(q, -1, 0))
            q = q[::max(1, len(q) // 160)]
            loops.append(np.outer(view.lo[0] + q[:, 1] * cell, view.u) + np.outer(view.lo[1] + q[:, 0] * cell, view.v) + view.d * depth)
        out.append([[[round(float(v), 1) for v in p] for p in q] for q in loops])
    return out


def _edges(mask):
    """The loops round a mask's cells, as (row, column) corners, the longest first."""
    m = np.pad(mask, 1)
    step = {}
    for (dj, di), a, b in (((-1, 0), (0, 0), (0, 1)), ((0, 1), (0, 1), (1, 1)), ((1, 0), (1, 1), (1, 0)), ((0, -1), (1, 0), (0, 0))):
        for j, i in zip(*np.nonzero(m & ~np.roll(m, (-dj, -di), (0, 1)))):
            step[(int(j) + a[0], int(i) + a[1])] = (int(j) + b[0], int(i) + b[1])
    loops = []
    while step:
        start, x = next(iter(step.items()))
        del step[start]
        q = [start]
        while x != start and x in step:
            q.append(x)
            x = step.pop(x)
        loops.append(np.array(q, float) - 1)
    return sorted((q for q in loops if len(q) > 3), key=lambda q: -len(q))


def _seen_in(p, view, hole):
    """Whether point p, looked at along view, falls in the hole."""
    j, i = view.cell_of(p)
    return 0 <= j < hole.shape[0] and 0 <= i < hole.shape[1] and bool(hole[j, i])


def _same_gap(f, g):
    """Two looks at a gap (from find) are the same gap if their middles are
    close, or fairly close and either one's middle is in the other's gap when
    looked at its way: a gap between legs seen slanting from either side has
    the middles of what it sees far apart."""
    if np.linalg.norm(f[3] - g[3]) <= max(15.0, 0.5 * math.sqrt(g[0])):
        return True
    if np.linalg.norm(f[4] - g[4]) > max(25.0, math.sqrt(max(f[0], g[0]))):
        return False
    return _seen_in(f[4], g[5], g[6]) or _seen_in(g[4], f[5], f[6])


def _web_area(view, hole, depth, tree):
    """The cells the web spreads over at its own depth. The see-through gap is
    only where nothing at any depth is in the way; at the web's own depth the
    model is often further back (a loincloth hanging in front of the crotch, a
    calf bulging forward), and the web has to go all the way to it or it leaves
    holes. So: spread from the gap through the air at the web's depth until the
    model closes it in. Returns the mask."""
    from mathutils import Vector
    state = np.zeros(hole.shape, np.int8)  # 0 untested, 1 air, 2 model, at the web's depth
    state[hole] = 1

    def test(mask):
        ys, xs = np.nonzero(mask & (state == 0))
        for j, i in zip(ys, xs):
            p = Vector(view.point(j, i, depth))
            hit = tree.find_nearest(p)
            inside = hit[0] is not None and (p - hit[0]).dot(hit[1]) < 0
            state[j, i] = 2 if inside else 1

    near = _grow(view.solid, 1)  # the model as seen, closed over hairline cracks as the gap was found
    outside = ~near & (view.lab == 0)  # open air round the model

    def spread(limit):
        reg = hole.copy()
        for _ in range(limit):
            front = _grow(reg, 1) & ~reg & near
            test(front)
            new = front & (state == 1)
            if not new.any():
                return reg, False
            reg |= new
            if (_grow(reg, 1) & outside).any():
                return reg, True  # the air at this depth gets out round the model
        return reg, True

    # a gap in a model scaled up (a statue twice the size) needs it spread as
    # much further, or the air behind a leg gets round the web's edge
    k = max(1.0, math.sqrt(float(hole.sum())) * view.cell / FILL_GAP_MM)
    reg, leaked = spread(int(k * FILL_MM / view.cell))
    if leaked:
        reg, _ = spread(max(1, int(k * FILL_LEAK_MM / view.cell)))
        reg &= ~_grow(outside, 1) | hole
    return reg


def _spans(tree, view, j, i):
    """The stretches of model along the looking line through cell (j, i), as
    (near, far) depths, front to back."""
    from mathutils import Vector
    d = Vector(view.d)
    z0 = float(view.near[j, i]) - 1.0
    o = Vector(view.point(j, i, z0))
    hits, z = [], z0
    for _ in range(64):
        loc, nrm, _, dist = tree.ray_cast(o, d, float(view.far[j, i]) + 1.0 - z)
        if loc is None:
            break
        z += dist
        hits.append((z, nrm.dot(d) < 0))
        o = loc + d * 2e-3  # less is lost to rounding on a tall model
        z += 2e-3
    spans, start = [], None
    for z, entering in hits:
        if entering and start is None:
            start = z
        elif not entering and start is not None:
            spans.append((start, z))
            start = None
    if not spans and len(hits) >= 2:  # normals that don't say in from out: take the whole run
        spans = [(hits[0][0], hits[-1][0])]
    return spans


def _edge_room(view, band, tree, thick):
    """Where the web may go in each cell of the band round it: the depths
    inside each stretch of model along the line (thick/2 in from its
    surfaces), as {(j, i): [(near, far), ...]}. Cells whose line misses the
    model are left out."""
    room = {}
    for j, i in zip(*np.nonzero(band)):
        r = []
        for lo, hi in _spans(tree, view, j, i):
            if hi - lo <= thick:
                r.append(((lo + hi) / 2, (lo + hi) / 2))
            else:
                r.append((lo + thick / 2, hi - thick / 2))
        if r:
            room[(int(j), int(i))] = r
    return room


def _nbrs(a):
    """Sum of each cell's four neighbours."""
    s = np.zeros_like(a)
    s[1:] += a[:-1]
    s[:-1] += a[1:]
    s[:, 1:] += a[:, :-1]
    s[:, :-1] += a[:, 1:]
    return s


def _membrane(mask, fixed, z0, depth, iters=600, warm=False):
    """Depth in every cell of mask: the fixed cells keep theirs, the rest are
    filled in smoothly between them (a soap film stretched across the gap), so
    the web meets the model all round without a hole or a step."""
    ys, xs = np.nonzero(mask)
    if not len(ys):
        return np.array(z0, float) if warm else np.where(fixed, z0, depth).astype(float)
    j0, j1, i0, i1 = max(0, ys.min() - 1), ys.max() + 2, max(0, xs.min() - 1), xs.max() + 2
    out = (np.array(z0, float) if warm else np.where(fixed, z0, depth)).astype(float)
    win = (slice(j0, j1), slice(i0, i1))
    out[win] = _film(mask[win], fixed[win], np.asarray(z0, float)[win], depth, iters, warm)
    return out


def _film(mask, fixed, z0, depth, iters, warm):
    free = mask & ~fixed
    z = (np.array(z0, float) if warm else np.where(fixed, z0, depth)).astype(float)
    if not free.any():
        return z
    m = mask.astype(float)
    nbrs = _nbrs
    deg = nbrs(m)

    def A(x):  # the graph Laplacian of the free cells (fixed and outside cells as zero)
        x = np.where(free, x, 0.0)
        return np.where(free, deg * x - nbrs(x * m), 0.0)

    b = np.where(free, nbrs(np.where(fixed, z, 0.0)), 0.0)
    x = np.where(free, z, 0.0)
    r = b - A(x)
    p = r.copy()
    rr = float((r * r).sum())
    for _ in range(iters):
        if rr < 1e-10 * max(1.0, float(free.sum())):
            break
        Ap = A(p)
        a = rr / float((p * Ap).sum())
        x += a * p
        r -= a * Ap
        rn = float((r * r).sum())
        p = r + (rn / rr) * p
        rr = rn
    # free cells cut off from every fixed cell stay at the web's depth
    return np.where(free, x, z)


def _clean(mask):
    """No cells that touch only at a corner (the mesh would pinch there)."""
    for _ in range(20):
        a, b, c, d = mask[:-1, :-1], mask[:-1, 1:], mask[1:, :-1], mask[1:, 1:]
        diag = (a & d & ~b & ~c) | (b & c & ~a & ~d)
        if not diag.any():
            return mask
        ys, xs = np.nonzero(diag)
        mask[ys, xs + 1] = True
        mask[ys + 1, xs] = True
    return mask


def web_solid(latex_obj, point, az, tilt, thick=1.0, name="ms_tmp_web"):
    """The web as a closed solid in place. Returns (object, info) or raises."""
    co, tris = ms.outside(latex_obj)
    cell = _fine(co)
    a, view, hole, s = _gap_at(co, tris, direction(az, tilt), cell, point, reach_mm=15.0)
    if hole is None:
        raise RuntimeError("There is no closed gap there from this angle. Turn or tilt it back, or click the gap again.")
    depth = _depth(view, hole, s)
    if depth is None:
        raise RuntimeError("Could not tell where the gap's edges are.")
    from mathutils.bvhtree import BVHTree
    tree = BVHTree.FromPolygons([tuple(v) for v in co], [tuple(t) for t in tris])
    # out to the model at the web's depth, then into it all round: bent to meet
    # it where the model there is in front of or behind the web
    m = max(1, int(round(MARGIN / cell)))
    reg = _web_area(view, hole, depth, tree)
    band = _grow(reg, m) & ~reg & view.solid
    room = _edge_room(view, band, tree, thick)
    area = reg.copy()
    for j, i in room:
        area[j, i] = True
    mask = _grow(area, 1)
    mask = ~_grow(~mask, 1)  # close small notches
    mask = _clean(mask & _grow(area, 1))
    # the edge is held inside the model, and the rest filled in smoothly
    # between (a soap film). Each edge cell starts at the web's own depth (or
    # the model nearest it), then is let slide along its line, anywhere
    # inside the model, toward the cells round it: so the edge follows the
    # model smoothly instead of jumping from cell to cell
    held = np.array([(j, i) for j, i in room if mask[j, i]], int).reshape(-1, 2)
    K = max((len(room[(j, i)]) for j, i in held), default=1)
    lo = np.full((len(held), K), np.nan)
    hi = np.full((len(held), K), np.nan)
    for n, (j, i) in enumerate(held):
        for k, (a_, b_) in enumerate(room[(j, i)]):
            lo[n, k], hi[n, k] = a_, b_

    def into(z):
        t = np.clip(z[:, None], lo, hi)
        d = np.where(np.isnan(t), np.inf, np.abs(t - z[:, None]))
        return t[np.arange(len(z)), np.argmin(d, 1)]

    fixed = np.zeros_like(mask)
    hj, hi_ = held[:, 0], held[:, 1]
    fixed[hj, hi_] = True
    vals = np.zeros(mask.shape)
    vals[hj, hi_] = into(np.full(len(held), depth))
    zc = _membrane(mask, fixed, vals, depth)
    ys, xs = np.nonzero(mask)
    j0, i0 = max(0, ys.min() - 1), max(0, xs.min() - 1)
    win = (slice(j0, ys.max() + 2), slice(i0, xs.max() + 2))
    m_ = mask[win].astype(float)
    deg = np.maximum(_nbrs(m_), 1)
    for _ in range(EDGE_PASSES):
        zw = zc[win]
        for _ in range(EDGE_STEPS):
            avg = _nbrs(zw * m_) / deg
            zw[hj - j0, hi_ - i0] = into(avg[hj - j0, hi_ - i0])
        zc = _membrane(mask, fixed, zc, depth, warm=True)
    # an edge cell whose line only catches the model far off from where the
    # web is round it (a toe's tip, the far side of the base) would stick out
    # as a spike: leave it out, the cells round it hold the web in the model
    avg = _nbrs(zc[win] * m_) / deg
    far = np.abs(zc[hj, hi_] - avg[hj - j0, hi_ - i0]) > max(EDGE_SPIKE_MM, 4 * cell)
    if far.any():
        mask[hj[far], hi_[far]] = False
        fixed[hj[far], hi_[far]] = False
        zc = _membrane(mask, fixed, zc, depth, warm=True)
    H, W = mask.shape
    ys, xs = np.nonzero(mask)
    # one vertex per used grid corner, on each face of the sheet, at the depth
    # of the cells round it
    zs = np.zeros((H + 1, W + 1))
    ns = np.zeros((H + 1, W + 1))
    for dj in (0, 1):
        for di in (0, 1):
            zs[dj:dj + H, di:di + W] += np.where(mask, zc, 0.0)
            ns[dj:dj + H, di:di + W] += mask
    zs = zs / np.maximum(ns, 1)
    # thickness along the looking line, more where the sheet slopes, so it's as thick across
    gj, gi = np.gradient(np.where(ns > 0, zs, np.nan), cell)
    gj, gi = np.nan_to_num(gj), np.nan_to_num(gi)
    tt = thick * np.minimum(3.0, np.sqrt(1 + gj ** 2 + gi ** 2))
    corners = np.unique(np.concatenate([ys * (W + 1) + xs, ys * (W + 1) + xs + 1,
                                        (ys + 1) * (W + 1) + xs, (ys + 1) * (W + 1) + xs + 1]))
    vid = {int(c): k for k, c in enumerate(corners)}
    nc = len(corners)
    cj, ci = corners // (W + 1), corners % (W + 1)
    px = view.lo[0] + ci * view.cell
    py = view.lo[1] + cj * view.cell
    base = np.outer(px, view.u) + np.outer(py, view.v)
    zz, th = zs[cj, ci], tt[cj, ci]
    top = base + np.outer(zz + th / 2, view.d)
    bot = base + np.outer(zz - th / 2, view.d)
    bm = bmesh.new()
    verts = [bm.verts.new(p) for p in np.vstack([top, bot])]
    def V(j, i, layer):
        return verts[vid[j * (W + 1) + i] + layer * nc]
    for j, i in zip(ys, xs):
        q = [(j, i), (j, i + 1), (j + 1, i + 1), (j + 1, i)]
        bm.faces.new([V(a, b, 0) for a, b in q])
        bm.faces.new([V(a, b, 1) for a, b in reversed(q)])
        for (j1, i1), (j2, i2), (nj, ni) in (((j, i), (j, i + 1), (j - 1, i)), ((j, i + 1), (j + 1, i + 1), (j, i + 1)),
                                             ((j + 1, i + 1), (j + 1, i), (j + 1, i)), ((j + 1, i), (j, i), (j, i - 1))):
            if not (0 <= nj < H and 0 <= ni < W and mask[nj, ni]):
                bm.faces.new([V(j1, i1, 0), V(j1, i1, 1), V(j2, i2, 1), V(j2, i2, 0)])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bmesh.ops.dissolve_limit(bm, angle_limit=0.0005, verts=bm.verts[:], edges=bm.edges[:])
    obj = ms._new_obj(name, bm)
    info = {"point": [float(x) for x in point], "az": float(az), "tilt": float(tilt), "thick": float(thick),
            "area": round(float(hole.sum()) * cell * cell / 100.0, 1), "depth": depth}
    return obj, info


def add_web(latex_obj, point, az, tilt, thick=1.0):
    """The model with the web joined on. Returns (object, info)."""
    w, info = web_solid(latex_obj, point, az, tilt, thick)
    me = latex_obj.data.copy()
    me.transform(latex_obj.matrix_world)
    work = ms._new_obj("ms_tmp_webbed", me)
    if ms._open_edges(work.data):
        bm = bmesh.new()
        bm.from_mesh(work.data)
        bm.from_mesh(w.data)
        bm.to_mesh(work.data)
        bm.free()
    else:
        v0 = ms._volume(work)
        ms._fast_union(work, w)
        if ms._volume(work) <= v0 * 1.00001 or ms._open_edges(work.data):
            ms._remove(w)
            ms._remove(work)
            raise RuntimeError("The web did not join the model cleanly; try Repair mesh first, or turn it a little.")
    ms._remove(w)
    return work, info
