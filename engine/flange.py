"""The printed flange for a skin brushed in two halves.

The parting plane is one of the upright cuts. A flat printed flange stands on
the bench along that plane, its inner edge against the original, and the first
half of the skin is brushed over the original and out over the flange. The keys
stand up from the flange, so they leave sockets in the rubber edge; the second
half is brushed against that edge and fills them. The order this is built for:

  1. stand the flange against the original, brush the first half, let it cure
  2. slide off the feet and clips, set the first half of the mother mold on it
  3. draw the flange straight back off the keys, then away. It lies on the side
     of the second half only, so nothing of the first half has to move
  4. release agent on the bare rubber edge, brush the second half against it
  5. set the second half of the mother mold, whose cut is the same plane

Built in the flange's own frame, in mm: x runs along the bench, y is up, and z
points out of the parting plane to the first half. The flange fills z = -thick
to 0, so its face is the parting plane itself and it prints lying on its back.

The mother mold needs no geometry of its own: join() adds the room for both
rubber edges and their keys to the outside of the skin, and the shell is carved
round that as it is round any skin."""
import math

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

import bend as bends
import insert as ins
import moldbox as mb
import mold_shell as ms
import skin
import split as sp

SETTINGS = {"flange_w_mm": ("Flange width", 15, 120), "flange_t_mm": ("Flange thickness", 2, 10), "flange_gap_mm": ("Flange gap to model", 0, 3)}
# Fixed proportions, all judgment. The sizes someone may want to change are with
# the other limits in mold_materials.json ("Two-piece skin: ...").
KEY_MOST = 6.0          # a key never stands higher than this
KEY_DRAFT = 25.0        # degrees its side leans in, so it parts cleanly
KEY_WIDE = 1.1          # its radius at the foot, for each mm it stands up
KEY_RIM = 2.0           # least rubber between a key and the edge of the flange
TAB = 12.0              # how far a tab sticks out past the rubber, for a clip or a foot
TAB_W = 40.0            # and how wide it is across a joint
CLIP_WALL = 3.0
FOOT_WALL, SOLE = 5.0, 5.0
JOINT = 0.2             # room where two parts of the flange meet
NARROW = 4.0            # a gap narrower than this takes no flange
RUBBER_ROOM = 1.0       # room past the edge of the rubber, on top of the skin's own clearance
MOST_PARTS = 24
PART_WORTH = 150.0      # mm2 of flange that another cut has to save from being filled by hand, for each part it adds
HANGS = 80.0            # mm2 of a part's underside in the air when it is printed: more than this needs supports
MARGIN = 4.0            # kept clear of the printer's edges


def draft(deg=KEY_DRAFT):
    return math.tan(math.radians(deg))


def key_size(thick, L, deg=KEY_DRAFT):
    """(height, radius at the foot, radius at the tip) of a key for a brushed
    skin this thick. deg: how far its side leans in (seams.py has flatter ones,
    which stay low, or they would be too wide for the flange)."""
    h = min(max(thick, L["flange_key_mm"]), max(KEY_MOST, L["flange_key_mm"])) if deg <= KEY_DRAFT else L["flange_key_mm"]
    tip = KEY_WIDE * h - h * draft()
    return h, tip + h * draft(deg), tip


def least_width(thick, L, deg=KEY_DRAFT):
    """The narrowest flange a key fits on, mm."""
    _, r, _ = key_size(thick, L, deg)
    return thick + 1.0 + 2 * r + KEY_RIM


# ------------------------------------------------------------ the parting plane

def plane(spec):
    """(point, level normal) of the parting plane, or why it can't be one."""
    n = Vector(spec["normal"]).normalized()
    lean = math.degrees(math.asin(min(1.0, abs(n.z))))
    if lean > 45:
        raise RuntimeError("That cut is level. The two halves of a skin part along an upright cut, so both are open at the base. Pick an upright cut.")
    if lean > 0.6:
        raise RuntimeError(f"That cut leans {lean:.0f}°. The flange has to stand upright on the bench to be brushed against, and a leaning one would "
                           "trap the first half under it. Set the cut's tilt to 0 on the Cuts tab.")
    n.z = 0
    return Vector(spec["point"]), n.normalized()


def _frame(pt, n):
    ez = Vector((0, 0, 1))
    F = Matrix((ez.cross(n), ez, n)).transposed().to_4x4()
    F.translation = n * pt.dot(n)
    return F


def _local(F, v):
    return F.inverted() @ Vector(v)


class _Lift:
    """Where the parting line follows the shape (bend.py): how far the surface
    the halves part along stands off z = 0 in the flange's own frame. Without a
    bend it is flat. The flange, the edges and the keys are laid out flat, on
    the map, and take the bend at the end."""

    def __init__(self, F, bend):
        self.bend = bend if bend is not None and bend.most() > 0 else None
        if self.bend is None:
            return
        self.F, self.R = F, np.array(F.to_3x3())
        self.o, self.way = np.array(F.translation), 1.0 if float(np.array(F.col[2][:3]) @ self.bend.R[2]) > 0 else -1.0

    def __bool__(self):
        return self.bend is not None

    def _xy(self, x, y):
        x, y = np.broadcast_arrays(np.asarray(x, float), np.asarray(y, float))
        p = self.o + x[..., None] * self.R[:, 0] + y[..., None] * self.R[:, 1]
        return p @ self.bend.R[0], p @ self.bend.R[1]

    def at(self, x, y):
        return self.way * self.bend.at(*self._xy(x, y)) if self.bend else np.zeros(np.broadcast(np.asarray(x), np.asarray(y)).shape)

    def z(self, x, y, z):
        """Where something z off the flat face comes to lie."""
        return self.at(x, y) + z * self.bend.stretch(*self._xy(x, y)) if self.bend else z + np.zeros(np.broadcast(np.asarray(x), np.asarray(y)).shape)

    def points(self, obj):
        """Move a flat solid's corners. For small things: its faces stay flat."""
        if self.bend:
            v = np.array([q.co[:] for q in obj.data.vertices])
            v[:, 2] = self.z(v[:, 0], v[:, 1], v[:, 2])
            obj.data.vertices.foreach_set("co", v.ravel().tolist())
            obj.data.update()
        return obj

    def layer(self, prism, z0, z1):
        """What of an upright solid lies between z0 and z1 off the surface."""
        co = np.array([v.co[:] for v in prism.data.vertices])
        x, y = self._xy(np.array([co[:, 0].min(), co[:, 0].max()]), np.array([co[:, 1].min(), co[:, 1].max()]))
        a, b = sorted((self.way * z0, self.way * z1))
        o = self.bend.layer((x.min() - 9, y.min() - 9), (x.max() + 9, y.max() + 9), a, b)
        o.data.transform(self.F.inverted())
        ms._fast_bool(prism, o, "INTERSECT")
        ms._remove(o)
        return prism


def _flat(M, x0, y0, x1, y1, z0, z1, name="ms_tmp_box"):
    """A plate over a rectangle of the map, from z0 to z1 off the parting surface."""
    if not M.curve:
        return _box(x0, y0, z0, x1, y1, z1, name)
    far = M.high + abs(z0) + abs(z1) + 5
    return M.curve.layer(_box(x0, y0, -far, x1, y1, far, name), z0, z1)


# ------------------------------------------------------------ the plane as a map

class _Map:
    """The parting plane on a grid: how far each spot is from the original's
    outline (below zero inside it), which spots take flange, and the closed-in ones."""

    def __init__(self, co, tris, width, spouts, limit=None):
        self.limit = limit  # (1 or -1, x): a seam that ends at another one: only what lies past that line, on that side
        O = np.zeros(3)
        self.segs = sp._section_segs(co, tris, O, (0, 0, 1), np.array((1.0, 0, 0)), np.array((0, 1.0, 0)))
        if not len(self.segs):
            raise RuntimeError("That cut misses the model. Move it nearer the middle.")
        q = self.segs.reshape(-1, 2)
        self.y0 = float(co[:, 1].min())
        if q[:, 1].min() > self.y0 + 1.0:
            raise RuntimeError("That cut does not reach the base, so the two halves would not open there. Move it nearer the middle.")
        span = float(max(np.ptp(q, axis=0).max(), 50.0))
        self.cell = c = max(0.8, span / 500.0)
        pad = width + TAB + 6 * c + 2
        self.xs = np.arange(q[:, 0].min() - pad, q[:, 0].max() + pad + c, c)
        self.ys = np.arange(self.y0 - 4 * c, q[:, 1].max() + pad + c, c)
        # inside, by the even-odd rule along each row
        a, b = self.segs[:, 0], self.segs[:, 1]
        inside = np.zeros((len(self.xs), len(self.ys)), bool)
        for j, y in enumerate(self.ys + 1e-6):
            m = (a[:, 1] > y) != (b[:, 1] > y)
            if m.any():
                x = np.sort(a[m, 0] + (y - a[m, 1]) * (b[m, 0] - a[m, 0]) / (b[m, 1] - a[m, 1]))
                inside[:, j] = np.searchsorted(x, self.xs) % 2 == 1
        # distance to the outline, from points all along it (the base line is open air: not an edge)
        ln = np.linalg.norm(b - a, axis=1)
        k = np.maximum(1, np.ceil(ln / 0.4)).astype(int)
        of = np.repeat(np.arange(len(k)), k)
        t = (np.arange(len(of)) - np.repeat(np.cumsum(k) - k, k) + 0.5) / k[of]
        p = a[of] + (b[of] - a[of]) * t[:, None]
        kd = KDTree(len(p))
        for i, (x, y) in enumerate(p):
            kd.insert((x, y, 0), i)
        kd.balance()
        find = kd.find
        near = of[np.array([[find((x, y, 0))[1] for y in self.ys] for x in self.xs])]
        A, e = a[near], b[near] - a[near]  # from the nearest of those to the very edge it is on
        q = np.stack(np.meshgrid(self.xs, self.ys, indexing="ij"), 2) - A
        w = np.clip((q * e).sum(2) / np.maximum((e * e).sum(2), 1e-12), 0, 1)
        self.d = np.linalg.norm(q - e * w[..., None], axis=2)
        self.d[inside] *= -1
        self.inside = inside
        # past the end of a spout nothing may cover its opening
        self.off = np.zeros_like(inside)
        X, Y = np.meshgrid(self.xs, self.ys, indexing="ij")
        for s in spouts:
            past = (X - s["top"].x) * s["dir"].x + (Y - s["top"].y) * s["dir"].y - s["top"].z * s["dir"].z
            side = np.sqrt(np.maximum((X - s["top"].x) ** 2 + (Y - s["top"].y) ** 2 + s["top"].z ** 2 - past ** 2, 0))
            self.off |= (past > -0.01) & (side < s["d"] / 2 + width + 3 * c)
        self.X, self.Y = X, Y
        # a gap the original closes in all round (between the legs, say) is filled right across,
        # so the rubber doesn't leave a hole there for the mother mold to lock through
        lab, k = sp._label(~inside)
        edge = np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))
        self.hole = ~inside & ~np.isin(lab, edge)
        # and so is one that only the flange would close in: where the seam just misses a foot, the rubber still runs all round it
        self.hole |= self._ringed(width)

    def at(self, g, x, y, out):
        i, j = int(round((x - self.xs[0]) / self.cell)), int(round((y - self.ys[0]) / self.cell))
        return g[i, j] if 0 <= i < len(self.xs) and 0 <= j < len(self.ys) else out

    def _ringed(self, width):
        """What a flange this wide leaves open in its middle."""
        lab, _ = sp._label(~self.inside & ~self.hole & (self.d >= width))
        return (lab > 0) & ~np.isin(lab, np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]])))

    def field(self, width, drop=None, short=0.0):
        """Below zero where the flange goes: out to width from the outline, right across a closed gap, and in under the original."""
        f = self.d - width
        f = np.where(self.hole, np.minimum(f, -0.5 * self.cell), f)
        f = np.where(self.off, np.maximum(f, 0.5 * self.cell), f)
        if drop is not None:
            f = np.where(drop, np.maximum(f, 0.5 * self.cell), f)
        if self.limit:
            f = np.maximum(f, -self.past(short))
        return f

    def past(self, short=0.0):
        """How far each spot lies past the seam this one ends at, less a little."""
        return self.limit[0] * (self.X - self.limit[1]) - short

    def closed(self, x, y):
        """Whether a spot beside the original is closed in all round in the parting plane."""
        return bool(self.at(self.hole, x, y, False))


def _grow(g, n):
    return mb._spread(g, n)


def _shrink(g, n):
    return ~mb._spread(~g, n)


def _outlines(f, xs, ys):
    """Where the field is zero, as directed edges between points (the lower side on the left)."""
    nx, ny = f.shape
    f = np.where(np.abs(f) < 1e-6, 1e-6, f)
    pts, idx, edges = [], {}, []

    def cross(i, j, k, l):
        key = (i, j, k, l)
        if key not in idx:
            t = f[i, j] / (f[i, j] - f[k, l])
            idx[key] = len(pts)
            pts.append((xs[i] + (xs[k] - xs[i]) * t, ys[j] + (ys[l] - ys[j]) * t))
        return idx[key]
    s = f < 0
    code = s[:-1, :-1] * 1 + s[1:, :-1] * 2 + s[1:, 1:] * 4 + s[:-1, 1:] * 8
    for i, j in np.argwhere((code > 0) & (code < 15)):
        c = code[i, j]
        E = {0: lambda: cross(i, j, i + 1, j), 1: lambda: cross(i + 1, j, i + 1, j + 1), 2: lambda: cross(i, j + 1, i + 1, j + 1), 3: lambda: cross(i, j, i, j + 1)}
        table = {1: [(0, 3)], 2: [(1, 0)], 3: [(1, 3)], 4: [(2, 1)], 6: [(2, 0)], 7: [(2, 3)], 8: [(3, 2)], 9: [(0, 2)], 11: [(1, 2)], 12: [(3, 1)], 13: [(0, 1)], 14: [(3, 0)],
                 5: [(0, 3), (2, 1)], 10: [(1, 0), (3, 2)]}[int(c)]
        for a, b in table:
            edges.append((E[a](), E[b]()))
    return pts, edges


def _slab(f, xs, ys, z0, z1, name="ms_tmp_flange"):
    """The part of the plane where the field is below zero, from z0 to z1. None if there's nothing."""
    f = f.copy()
    for e in (f[0], f[-1], f[:, 0], f[:, -1]):  # closed off at the edge of the map
        np.maximum(e, 0.4, out=e)
    pts, edges = _outlines(f, xs, ys)
    if not edges:
        return None
    # fewer points on straight runs
    nxt = {a: b for a, b in edges}
    keep, seen = [], set()
    for start in list(nxt):
        if start in seen:
            continue
        loop, k = [], start
        while k not in seen and k in nxt:
            seen.add(k)
            loop.append(k)
            k = nxt[k]
        P = np.array([pts[q] for q in loop])
        if len(P) < 3:
            continue
        P = P[_thin(P, 0.03)]
        if len(P) >= 3:
            keep.append(P)
    bm = bmesh.new()
    rim = []
    for P in keep:
        vs = [bm.verts.new((x, y, z0)) for x, y in P]
        rim += [bm.edges.new((vs[i], vs[(i + 1) % len(vs)])) for i in range(len(vs))]
    got = bmesh.ops.triangle_fill(bm, use_beauty=True, use_dissolve=False, edges=rim, normal=(0, 0, 1))["geom"]
    faces = [g for g in got if isinstance(g, bmesh.types.BMFace)]
    ext = bmesh.ops.extrude_face_region(bm, geom=faces, use_keep_orig=True)
    for v in ext["geom"]:
        if isinstance(v, bmesh.types.BMVert):
            v.co.z = z1
    bmesh.ops.triangulate(bm, faces=[g for g in bm.faces if len(g.verts) > 3])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return ms._new_obj(name, bm)


def _thin(P, tol):
    """Which points of a closed outline to keep so none left out is more than tol off it."""
    n = len(P)
    keep = np.zeros(n, bool)
    far = int(np.argmax(np.linalg.norm(P - P[0], axis=1)))
    keep[0] = keep[far] = True
    stack = [(0, far), (far, n)]
    while stack:
        i, j = stack.pop()
        if j - i < 2:
            continue
        a, b = P[i], P[j % n]
        k = np.arange(i + 1, j)
        d, L = b - a, float(np.linalg.norm(b - a))
        q = P[k] - a
        off = np.abs(q[:, 0] * d[1] - q[:, 1] * d[0]) / L if L > 1e-9 else np.linalg.norm(q, axis=1)
        m = int(np.argmax(off))
        if off[m] > tol:
            keep[k[m]] = True
            stack += [(i, k[m]), (k[m], j)]
    return np.nonzero(keep)[0]


# ------------------------------------------------------------ how it comes off

def _ways(key_h, thick, lean=(0.0, 0.0), down=False, bent=0.0):
    """The ways a part may leave: first off the keys, then away. Straight back is
    tried first. lean: how far the keys lean sideways for each mm they stand up
    (handlaid.py). down: it may leave downward too, off the bench as it is.
    bent: how much the parting surface rises and falls. Nothing slides sideways
    along that, so it comes straight back, clear of all of it, before it turns."""
    out = max(key_h + 1.0, thick + 0.5) + bent
    if bent:
        return [((0.0, 0.0, -out), d) for d in ((0, 0, -1), (1, 0, 0), (-1, 0, 0), (0.7, 0.7, 0), (-0.7, 0.7, 0), (0, 1, 0), (0.7, 0, -0.7), (-0.7, 0, -0.7), (0, 0.7, -0.7))]
    k = 0.9 * draft()
    first = [(0, 0)] + [(k * x, k * y) for x, y in ((1, 0), (-1, 0), (0.7, 0.7), (-0.7, 0.7), (0, 1))]
    then = [(0, 0, -1), (1, 0, 0), (-1, 0, 0), (0.7, 0.7, 0), (-0.7, 0.7, 0), (0, 1, 0), (0.7, 0, -0.7), (-0.7, 0, -0.7), (0, 0.7, -0.7)]
    if down:
        then += [(0, -1, 0), (0.7, -0.7, 0), (-0.7, -0.7, 0), (0, -0.7, -0.7)]
    return [(((x + lean[0]) * out, (y + lean[1]) * out, -out), d) for x, y in first for d in then]


def _caught(tree, pts, thick, way, far, zs=None, up=None):
    """Which spots of the flange run into the original on their way out. up: the parting surface, where it is bent."""
    a, d = Vector(way[0]), Vector(way[1]).normalized()
    la, da = a.length, a.normalized()
    ray, bad = tree.ray_cast, np.zeros(len(pts), bool)
    zs = zs or (-0.01, -thick)
    lifted = [[float(q) for q in up.z(pts[:, 0], pts[:, 1], z)] for z in zs] if up and len(pts) else [[z] * len(pts) for z in zs]
    for i, (x, y) in enumerate(pts):
        for zz in lifted:
            p = Vector((x, y, zz[i]))
            if ray(p, da, la)[0] is not None or ray(p + a, d, far)[0] is not None:
                bad[i] = True
                break
    return bad


class _Part:
    """A part of the flange while it is planned: the box it is cut to, its spots on the map, its way out."""

    def __init__(self, box, mask):
        self.box, self.mask = box, mask
        self.way, self.drop, self.extra, self.lost, self.under, self.fit = None, None, 0.0, 0.0, None, True
        self.line, self.halves = None, []  # the cut that made it two or more, and those


def _bits(mask, cell, least=60.0):
    """The separate stretches of a mask, crumbs left out."""
    lab, n = sp._label(mask)
    size = np.bincount(lab.ravel(), minlength=n + 1)
    return [lab == k for k in range(1, n + 1) if size[k] * cell * cell >= least]


def _find_way(M, tree, part, others, L, key_h, thick, far):
    """The way out that catches least. Sets the part's way, and drop: the spots
    to leave out so it can go (a gap to fill by hand)."""
    test = part.mask & (M.d > M.gap + 0.1)  # right against a straight side it only slides along it
    ij = np.argwhere(test)
    d = M.d[test]
    pts = np.stack([M.xs[ij[:, 0]], M.ys[ij[:, 1]]], 1)
    some = np.arange(0, len(pts), max(1, len(pts) // 400))
    best, ways = None, list(_ways(key_h, thick, getattr(M, "lean", (0.0, 0.0)), getattr(M, "down_too", False), getattr(M, "rise", 0.0)))
    up = getattr(M, "curve", None)
    if getattr(M, "limit", None):  # nothing may go into the seam it stands against, nor over the keys of that one's flange
        s = M.limit[0]
        ways = [(a, d) for a, d in ways if s * a[0] >= -1e-9 and s * d[0] >= (0.3 if M.away else -1e-9)]
    free = [w for w in ways if not np.any(w[0][:2]) or not _bumps(M, part, others, np.array(w[0][:2]))]
    # leaning keys can leave no way past the parts beside it: then those come off first, and it goes the way that moves aside least
    for way in free or [min(ways, key=lambda w: float(np.hypot(*w[0][:2])))]:
        bad = _caught(tree, pts[some], thick, way, far, None, up)
        deep = float(d[some][bad].max()) if bad.any() else 0.0
        score = (deep if deep > L["flange_fill_mm"] else 0.0, bad.mean())
        if best is None or score < best[0]:
            best = (score, way)
        if not bad.any():
            break
    part.way = best[1]
    bad = _caught(tree, pts, thick, part.way, far, None, up) if len(some) < len(pts) or best[0][1] else np.zeros(len(pts), bool)
    part.drop = np.zeros_like(part.mask)
    part.drop[ij[bad, 0], ij[bad, 1]] = True
    part.under = None
    part.extra = float(d[bad].max()) if bad.any() else 0.0
    part.lost = float(bad.mean())
    # behind the face the flange follows an original that gets narrower: what of that would catch is left off
    k = int(math.ceil((2 * thick) / M.cell)) + 2
    ij = np.argwhere(_grow(part.mask, k) & (M.d <= M.gap) & (M.d > -2 * thick - 4 * M.cell) & (M.Y >= M.y0))
    if len(ij):
        every = np.stack([M.xs[ij[:, 0]], M.ys[ij[:, 1]]], 1)
        part.under = np.zeros_like(part.mask)
        for back in (0.25 * thick, 0.5 * thick, 0.75 * thick, thick):  # it can get narrower and wide again within the flange's own thickness
            deep = up.z(every[:, 0], every[:, 1], -back) if up else np.full(len(every), -back)
            air = np.array([(lambda q: (p - q[0]).dot(q[1]) > 0)(tree.find_nearest(p)) for p in (Vector((x, y, z)) for (x, y), z in zip(every, deep))])
            bad = _caught(tree, every[air], thick, part.way, far, (-back,), up)
            part.under[ij[air][bad, 0], ij[air][bad, 1]] = True
        part.under = _grow(part.under, 1) & (M.d <= M.gap)  # what lies between two spots of the map goes with the one that catches
    return part


def _bumps(M, part, others, side):
    """Would going sideways while it is still level with the others run into one?"""
    n = int(math.ceil(np.abs(side).max() / M.cell))
    rest = np.zeros_like(part.mask)
    for o in others:
        if o is not part:
            rest |= o.mask
    for k in range(1, n + 1):
        dx, dy = (int(round(v * k / n / M.cell)) for v in side)
        moved = np.roll(part.mask, (dx, dy), (0, 1))
        if (moved & rest).any():
            return True
    return False


def _fits(mask, M, vol, extra):
    ij = np.argwhere(mask)
    e = np.ptp(ij, axis=0) * M.cell + extra
    return sp.fits((e[0], e[1], 1.0), (vol[0] - MARGIN, vol[1] - MARGIN, 1e9))[0]


def _split_line(M, mask, room=None):
    """Where to cut a part in two: where the flange is narrowest, straight across,
    near its middle, or with room (the printer's plate, less the tabs) as far
    along as makes the fewest parts."""
    ij = np.argwhere(mask)
    lo, hi = ij.min(0), ij.max(0)
    axes = [0, 1] if hi[0] - lo[0] >= hi[1] - lo[1] else [1, 0]
    best = None
    for w, ax in enumerate(axes):
        n = hi[ax] - lo[ax]
        if n * M.cell < 30:
            continue
        pieces = max(2, int(math.ceil(n * M.cell / min(room)))) if room else 2
        aim = [lo[ax] + n / pieces, hi[ax] - n / pieces]
        for k in range(int(aim[0] - 0.2 * n / pieces * 2), int(aim[1] + 0.2 * n / pieces * 2) + 1):
            off = min(abs(k - q) for q in aim)
            if off > 0.4 * n / pieces:
                continue
            row = mask[k] if ax == 0 else mask[:, k]
            across = float(row.sum()) * M.cell
            if across < 3:
                continue
            score = across / 40.0 + 1.0 * pieces * off / max(1, n) + 0.6 * w
            if best is None or score < best[0]:
                best = (score, ax, float((M.xs if ax == 0 else M.ys)[k]) + 0.5 * M.cell)
    return best and best[1:]


def _divide(M, tree, L, key_h, thick, vol, far, region):
    """The parts of the flange: small enough for the printer, each with a way out."""
    ex = np.array([-1e5, M.y0, 1e5, 1e5])
    todo = [_Part(ex.copy(), m) for m in _bits(region, M.cell)]
    if not todo:
        raise RuntimeError("There is no room for a flange along that cut. Move the cut.")
    whole, done = list(todo), []
    while todo:
        p = todo.pop(0)
        rest = todo + done
        fit = p.fit = _fits(p.mask, M, vol, 2 * TAB)
        if fit:
            _find_way(M, tree, p, rest, L, key_h, thick, far)
        ok = fit and (p.extra <= L["flange_fill_mm"] or p.lost < 0.02)
        # one that doesn't fit the printer is cut however many there are
        line = None if ok or (fit and len(rest) + 1 >= MOST_PARTS) else _split_line(M, p.mask, None if fit else (vol[0] - MARGIN - 2 * TAB, vol[1] - MARGIN - 2 * TAB))
        if line is None:
            if not fit:
                _find_way(M, tree, p, rest, L, key_h, thick, far)
            done.append(p)
            continue
        ax, at = line
        p.line = (ax, at, p.box.copy(), p.mask)
        for side in (0, 1):
            box = p.box.copy()
            box[ax + (2 if side == 0 else 0)] = at
            half = p.mask & ((M.X if ax == 0 else M.Y) < at if side == 0 else (M.X if ax == 0 else M.Y) >= at)
            p.halves += [_Part(box, m) for m in _bits(half, M.cell)]
        todo += p.halves
    for most in (0.6, 0.3, 0.1, 0.0):  # as few parts as leave enough of the flange (plan() refuses one that loses a tenth)
        parts, lines = [], []
        for p in whole:
            _, a, b = _worth(p, M.cell, most)
            parts, lines = parts + a, lines + b
        if sum(p.drop.sum() for p in parts) <= 0.09 * region.sum():
            break
    return parts, lines


def _worth(p, cell, most):
    """(cost, parts, cuts) of a part, or of what it was cut into where that is worth
    the extra parts. Cutting again and again round a spot that catches either way
    only makes slivers: a little clay there is quicker than ten parts to clip together.
    most: the share of itself a part may leave to be filled by hand."""
    own = 1 + p.drop.sum() * cell * cell / PART_WORTH if p.drop is not None else math.inf  # not worked out: it doesn't fit the printer
    if not p.halves:
        return own, [p], []
    under = [_worth(h, cell, most) for h in p.halves]
    cut = sum(u[0] for u in under)
    if p.fit and own <= cut and p.lost <= most:
        return own, [p], []
    return cut, [q for u in under for q in u[1]], [p.line] + [c for u in under for c in u[2]]


# ------------------------------------------------------------ planning

def _keys_on(M, tree, L, thick, width, region, lines, y0, deg=KEY_DRAFT, off=()):
    """Where the keys go: along the middle of the flange, evenly, clear of the
    skin, the edges and the joints. off: [(x, how far)], where another seam runs into this one."""
    h, r, _ = key_size(thick, L, deg)
    gap = L["flange_key_gap_mm"]
    lo, hi = thick + 1.0 + r, width - r - KEY_RIM
    ok = _shrink(region, int(math.ceil((r + KEY_RIM) / M.cell))) & (M.d >= lo) & (M.d <= hi) & (M.Y > y0 + r + max(KEY_RIM, thick) + 1)
    for ax, at, _, mask in lines:
        near = np.abs((M.X if ax == 0 else M.Y) - at) < r + 3
        ok &= ~(near & _grow(mask, 3))
    for x, clear in off:
        ok &= np.abs(M.X - x) > clear
    if M.limit:  # past the edge of the seam it ends at
        ok &= M.past() > thick + 1.0 + r
    if not ok.any():
        return []
    # nearest the middle of the room first, then spread out by at least the spacing
    ij = np.argwhere(ok)
    off = np.abs(M.d[ok] - (lo + hi) / 2)
    pts = np.stack([M.xs[ij[:, 0]], M.ys[ij[:, 1]]], 1)
    mid = off <= off.min() + 1.5 * M.cell
    pts = np.vstack([pts[mid], pts[~mid]])
    hz, z0 = (getattr(M, "curve", None) or _Lift(None, None)).z(pts[:, 0], pts[:, 1], np.array([[h], [0.0]])) if len(pts) else ((), ())
    free = np.array([tree.find_nearest((x, y, a))[3] >= r + 1.5 and tree.find_nearest((x, y, b))[3] >= r + 1.5 for (x, y), a, b in zip(pts, hz, z0)], bool)
    pts, rank = pts[free], np.concatenate([np.zeros(mid.sum()), np.ones((~mid).sum())])[free]
    out = []
    # from the bench up one side and down the other: start at the lowest spot, always the nearest one far enough away
    left = np.ones(len(pts), bool)
    while left.any():
        c = np.nonzero(left)[0]
        if out:
            near = np.min([np.linalg.norm(pts[c] - q, axis=1) for q in out], axis=0)
            k = c[np.lexsort((near, rank[c]))[0]]
        else:
            k = c[np.lexsort((pts[c, 1], rank[c]))[0]]
        out.append(pts[k])
        left &= np.linalg.norm(pts - pts[k], axis=1) >= gap
    return [(float(x), float(y)) for x, y in out]


def _ends(M, region, ax, at, box_mask):
    """Where a joint reaches the flange's outer edge: [(x, y, which way is out)]."""
    k = int(np.argmin(np.abs((M.xs if ax == 0 else M.ys) - at)))
    row = (region & _grow(box_mask, 1))[k] if ax == 0 else (region & _grow(box_mask, 1))[:, k]
    along = M.ys if ax == 0 else M.xs
    out = []
    e = np.flatnonzero(np.diff(np.concatenate([[0], row.astype(int), [0]])))
    for a, b in zip(e[::2], e[1::2] - 1):
        for j, s in ((a, -1), (b, 1)):
            x, y = (at, along[j]) if ax == 0 else (along[j], at)
            if M.at(M.d, x, y, 0) < 0.6 * M.reach:  # an inner edge, against the original
                continue
            # the edge may stand out further beside the joint: the clip goes past that
            g = region & (np.abs((M.X if ax == 0 else M.Y) - at) < TAB_W / 2) & (np.abs((M.Y if ax == 0 else M.X) - along[j]) < 25)
            j = np.flatnonzero(g.any(0) if ax == 0 else g.any(1))[-1 if s > 0 else 0]
            x, y = (at, along[j]) if ax == 0 else (along[j], at)
            clear = TAB + CLIP_WALL + 2
            q = (x, y + s * clear) if ax == 0 else (x + s * clear, y)
            if M.at(M.d, *q, 1e9) < M.reach + clear - 4 or q[1] < M.y0 + 2:
                continue
            out.append((float(x), float(y), (0, s) if ax == 0 else (s, 0)))
    return out


def plan(latex, spec, thick, clear, data, settings, spouts=(), vol=None, webs=None, progress=None, bend=None, seam=None):
    """Everything about the flange but its solids. thick, clear: the planned skin
    and its extra clearance. webs: the closed gaps in the model (gap web finder), if they were looked for.
    bend: a bend.Bend for this cut, where the parting line follows the shape.
    seam: for a skin in more than two pieces (seams.py): "first" (the normal to
    the side brushed first), "within" ((point, normal) of the seam this one ends
    at, toward its own side), "away" (it stands beside the keys of that seam's
    flange), "deg" (how far the sides of its keys lean) and "off" ([(point,
    normal)] of seams that end at this one)."""
    sm = seam or {}
    deg = sm.get("deg", KEY_DRAFT)
    say = progress or (lambda t: None)
    L = mb.limits(data)
    if ms._open_edges(latex.data):
        raise RuntimeError("The model has holes in its surface, so the flange cannot be fitted to it. Press Repair mesh on the Scan tab.")
    W, T, gap = (float(settings[k]) for k in SETTINGS)
    need = least_width(thick, L, deg)
    if W < need - 0.05:
        raise RuntimeError(f"The flange is too narrow for keys in a {thick:g} mm skin. Set its width to {math.ceil(need):g} mm or more.")
    pt, n = plane(spec)
    say("Following the original along the parting line")
    co, tris = ms.solid(latex)  # what lies inside a scan made of several bodies is no outline, and in nobody's way
    ft = tris
    if bend is not None:
        co, ft = bends.finer(co, tris, 5.0)
        tris = ft
    s = co @ np.array(n) - pt.dot(n)
    if s.max() < 2 or s.min() > -2:
        raise RuntimeError("That cut misses the model, or only just touches it. Move it nearer the middle.")
    h, r, tip = key_size(thick, L, deg)
    vol = vol or (256.0, 256.0, 256.0)
    # the side the flange stands on is the one it has to come away from: try both
    best = None
    for way in (1, -1) if not sm.get("first") else (1 if n.dot(Vector(sm["first"])) > 0 else -1,):
        say("Working out how the flange comes off")
        F = _frame(pt, n * way)
        limit = None
        if sm.get("within"):
            q, m = _local(F, sm["within"][0]), F.to_3x3().transposed() @ Vector(sm["within"][1])
            limit = (1.0 if m.x > 0 else -1.0, q.x)
        lc = np.asarray(co, float) @ np.array(F.to_3x3()) - np.array(F.to_3x3()).T @ np.array(F.translation)
        tree = BVHTree.FromPolygons(lc.tolist(), np.asarray(tris).tolist())
        sps = [{"top": _local(F, q["top"]), "dir": (F.to_3x3().transposed() @ Vector(q["dir"])).normalized(), "d": float(q["d"])} for q in spouts]
        up = _Lift(F, bend)
        M = _Map(_level(lc, up), tris, W, [q for q in sps if abs(q["top"].z) < q["d"] / 2 + thick + clear + 2], limit)
        M.away = bool(sm.get("away"))
        M.reach, M.gap, M.curve, M.high = W, gap, up, bend.most() if up else 0.0
        M.rise = float(np.ptp(bend.h)) if up else 0.0
        air = (M.field(W, None, JOINT) < 0) & (M.d > gap)
        k = max(1, int(round(NARROW / 2 / M.cell)))
        region = _grow(_shrink(air, k), k) & air & (M.Y >= M.y0)  # stretches too narrow for a flange go
        thin = np.zeros_like(region)
        for b in _bits(air & ~_grow(region, 1) & (M.Y >= M.y0), M.cell, 15.0):
            thin |= b
        far = float(np.ptp(lc, axis=0).max()) * 2 + 4 * W
        parts, lines = _divide(M, tree, L, h, T, vol, far, region)
        lost = sum(p.drop.sum() for p in parts) * M.cell ** 2
        worst = max(p.extra for p in parts)
        score = (worst > L["flange_fill_mm"], round(lost / PART_WORTH + len(parts), 1))
        if best is None or score < best[0]:
            best = (score, F, tree, M, region, parts, lines, lc, sps, worst, lost, thin)
        if not lost and len(parts) == 1:
            break
    _, F, tree, M, region, parts, lines, lc, sps, worst, lost, narrow = best
    total = float(region.sum()) * M.cell ** 2
    if worst > L["flange_fill_mm"] and lost > 0.1 * total:
        p = max(parts, key=lambda q: q.extra)
        y = float(M.Y[p.drop].mean()) - M.y0
        raise RuntimeError(f"The original reaches around behind the flange about {y:.0f} mm up, so it could not be taken off there. Move or turn the cut.")
    off = [(_local(F, q).x, r + thick + 2.0 + (h + 1.0 + T if both else 0.0)) for q, _, both in sm.get("off", ())]
    P = {"deg": deg, "F": F, "M": M, "tree": tree, "L": L, "W": W, "T": T, "gap": gap, "t": float(thick), "c": float(clear), "key": (h, r, tip), "parts": parts, "lines": lines,
         "region": region, "thin": narrow, "spouts": sps, "notes": [], "point": pt, "normal": Vector(F.col[2][:3]), "y0": M.y0, "bend": bend, "co": _level(lc, M.curve), "tris": np.asarray(tris)}
    drop = np.zeros_like(region)
    for p in parts:
        drop |= p.drop
    P["drop"] = _grow(drop, 1) if drop.any() else drop
    for p in parts:
        if p.under is not None:
            P["drop"] = P["drop"] | p.under
    P["fill_mm"] = round(worst + gap + M.cell, 1) if worst > 0 else 0.0
    P["keys"] = _keys_on(M, tree, L, thick, W, region & ~P["drop"], lines, M.y0, deg, off)
    # what the seam doesn't free
    nn, d0 = np.array(n), pt.dot(n)
    C = ms.Catching(*ms._world_tris(latex), float(settings.get("draft_deg", 2.0)))  # on its own triangles, as everywhere else it is counted
    base, side = (C.nrm[:, 2] < -0.98) & (C.cen[:, 2] < float(co[:, 2].min()) + 0.5), (C.cen @ nn - d0 if bend is None else bend.side(C.cen)) > 0
    P["overhang_pct"] = round(100 * (C.over(side & ~base, nn) + C.over(~side & ~base, -nn)) / C.total, 1)
    P["gaps"] = None if webs is None else [dict(w, free=_freed(M, F, w)) for w in webs]
    _say_notes(P, narrow.any())
    return P


def _level(lc, up):
    """The original moved by the bend, spot for spot: the parting surface is flat in it."""
    if not up:
        return lc
    lc = lc.copy()
    lc[:, 2] -= up.at(lc[:, 0], lc[:, 1])
    return lc


def _freed(M, F, w):
    """Whether the seam goes across a closed gap, so the halves part in it."""
    q = _local(F, w["point"])
    return bool(M.at(M.d, q.x, q.y, -1) > 0 and M.closed(q.x, q.y))


def _say_notes(P, narrow):
    n, L = P["notes"], P["L"]
    if P["fill_mm"]:
        n.append(f"The original curves back behind the flange in places, so the flange stands up to {P['fill_mm']:g} mm off it there. Fill that with clay before brushing.")
    if narrow:
        n.append(f"The parting line crosses gaps under {NARROW:g} mm wide, where no flange fits. Fill them with clay or a gap web, or the halves join there.")
    if len(P["keys"]) < 2:
        n.append("There is room for fewer than two keys. Make the flange wider, or the spacing under Limits smaller.")
    held = [w for w in P["gaps"] or [] if not w["free"]]
    if held:
        sizes = ", ".join(f"{w['area']:g} cm²" for w in held)
        n.append(f"The seam does not free {mb._count(len(held), 'closed gap')} ({sizes}). Fill {'it' if len(held) == 1 else 'them'} with a gap web on the Scan tab, "
                 "or the rubber locks through.")
    if P["overhang_pct"] > L["thin_skin_overhang"]:
        n.append(f"{P['overhang_pct']:g}% of the surface still catches when the halves part straight. The rubber has to flex past it, and the mother mold may need more cuts.")


# ------------------------------------------------------------ solids

def _box(x0, y0, z0, x1, y1, z1, name="ms_tmp_box"):
    return mb._cube((x0, y0, z0), (x1, y1, z1), name)


def _cone(x, y, z0, z1, r0, r1, seg=40):
    return mb._cone((x, y, z0), (0, 0, 1), r0, r1, z1 - z0, seg)


def _joined(objs):
    """Solids that don't touch each other, as one object."""
    bm = bmesh.new()
    for o in objs:
        bm.from_mesh(o.data)
        ms._remove(o)
    return ms._new_obj("ms_tmp_joined", bm)


def _original(P, latex):
    """The original in the flange's frame, a hair below the bench so no film is left at its base."""
    return ms.sink_base(ms.solid_copy(latex, "ms_tmp_orig", P["F"].inverted()), P["y0"], up=1)


def _keys(P, z0, grow=0.0, up=0.0, on=None):
    """The keys as one object, from z0 up; grow: the rubber over them, measured
    off their sides and tips. on: only the keys at these places."""
    h, r, _ = P["key"]
    M, top, k = P["M"], h + grow, draft(P["deg"])
    r0 = r + grow / math.cos(math.radians(P["deg"])) + up  # at z = 0
    out = []
    for x, y in P["keys"] if on is None else on:
        o = _cone(x, y, z0, top + up, r0 - z0 * k, r0 - (top + up) * k)
        if y - r0 + z0 * k < P["y0"] + 0.1:  # level with the bench
            floor = _box(x - 99, P["y0"], z0 - 9, x + 99, y + 99, top + up + 9)
            ms._fast_bool(o, floor, "INTERSECT")
            ms._remove(floor)
        out.append(M.curve.points(o))
    return _joined(out) if out else None


def _tabs(P):
    """Tabs across the joints, for clips, and at the bench, for feet: (rectangles, clips, feet)."""
    M, T, tabs, clips, feet = P["M"], P["T"], [], [], []
    keep = P["region"] & ~P["drop"]
    clear = lambda x, y: P["tree"].find_nearest((x, y, float(M.curve.z(x, y, -T / 2))))[3] > TAB / 2 + CLIP_WALL  # noqa: E731
    fit = P["L"]["flange_fit_mm"] / 2
    for ax, at, _, mask in P["lines"]:
        for x, y, (dx, dy) in _ends(M, keep, ax, at, mask):
            a, b = -30.0, TAB
            if dx:
                rect = [min(x + dx * a, x + dx * b), y - TAB_W / 2, max(x + dx * a, x + dx * b), y + TAB_W / 2]
            else:
                rect = [x - TAB_W / 2, min(y + dy * a, y + dy * b), x + TAB_W / 2, max(y + dy * a, y + dy * b)]
            if M.curve and _rises(M.curve, rect, 0 if dx else 1) > fit:  # a clip slides on straight, so not where the surface climbs that way
                continue
            if M.limit and min(M.limit[0] * (q - M.limit[1]) for q in (rect[0], rect[2])) < 1:
                continue
            if rect[1] < P["y0"] + 1 or not clear(x + dx * TAB / 2, y + dy * TAB / 2) or any(_over(rect, q, 8) for q in tabs):
                continue
            tabs.append(rect)
            clips.append((x, y, dx, dy))
    # the feet: on the outer edges at the bench
    H = float(M.ys[keep.any(0)].max()) - P["y0"]
    fh = min(80.0, max(25.0, 0.3 * H))
    j = int(np.argmin(np.abs(M.ys - (P["y0"] + SOLE + 2))))
    row = keep[:, j]
    e = np.flatnonzero(np.diff(np.concatenate([[0], row.astype(int), [0]])))
    low = (M.ys >= P["y0"]) & (M.ys <= P["y0"] + fh)
    for a, b in zip(e[::2], e[1::2] - 1):
        for i, s in ((a, -1), (b, 1)):
            if M.d[i, j] < 0.6 * P["W"] or (keep[i + s:, j] if s > 0 else keep[:i, j]).any():
                continue
            if M.limit and M.limit[0] * (M.xs[i] - M.limit[1]) < 8:  # that end stands against the other seam
                continue
            wide = keep[:, low].any(1)
            x = float(M.xs[np.flatnonzero(wide)[-1 if s > 0 else 0]])
            if abs(x - M.xs[i]) > 40:  # the flange runs out low down: hold it right at the bench
                x = float(M.xs[i])
            past = keep & (s * (M.X - x) > 1.5 * M.cell) & (M.Y >= P["y0"]) & (M.Y < P["y0"] + fh + 6)
            top = min(fh, float(M.Y[past].min()) - P["y0"] - 6 - M.cell) if past.any() else fh  # and only as high as nothing of it stands out past the foot
            if top < 20:
                continue
            rect = [min(float(M.xs[i]) - s * 8, x + s * TAB), P["y0"] + SOLE + 0.4, max(float(M.xs[i]) - s * 8, x + s * TAB), P["y0"] + top]
            while M.curve and top > 25.0 and _off(M.curve, (rect[0], rect[1], rect[2], rect[3] + 6)) > fit:  # it may be flat only lower down
                top = max(25.0, top - 5.0)
                rect[3] = P["y0"] + top
            if M.curve and _off(M.curve, (rect[0], rect[1], rect[2], rect[3] + 6)) > fit:  # a foot is straight, and stands on the flat cut
                continue
            tabs.append(rect)
            feet.append((x, s, top, max(70.0, min(160.0, 0.35 * H))))
    clips = [c for c, r in zip(clips, tabs) if not any(_over(r, f, 2) for f in tabs[len(clips):])]
    return tabs, clips, feet


def _rises(up, r, ax):
    """How much the parting surface rises along one side (0: x, 1: y) of a rectangle, at most."""
    X, Y = np.meshgrid(np.linspace(r[0], r[2], 9), np.linspace(r[1], r[3], 9), indexing="ij")
    return float(np.ptp(up.at(X, Y), axis=ax).max())


def _off(up, r):
    """How far the parting surface leaves the flat cut within a rectangle, at most."""
    X, Y = np.meshgrid(np.linspace(r[0], r[2], 9), np.linspace(r[1], r[3], 9), indexing="ij")
    return float(np.abs(up.at(X, Y)).max())


def _over(a, b, m):
    return a[0] - m < b[2] and b[0] - m < a[2] and a[1] - m < b[3] and b[1] - m < a[3]


def _clip(P, c, k):
    """A U that slides onto a tab from outside and holds the two parts level."""
    x, y, dx, dy = c
    g, T, w, half = P["L"]["flange_fit_mm"], P["T"], CLIP_WALL, TAB_W / 2 - 1
    a0, a1 = 1.5, TAB + g + w
    z0, z1 = -T - g - w, g + w
    if dx:
        o = _flat(P["M"], min(x + dx * a0, x + dx * a1), y - half, max(x + dx * a0, x + dx * a1), y + half, z0, z1, f"FLANGE_CLIP_{k}")
        cut = _flat(P["M"], min(x, x + dx * (TAB + g)), y - half - 5, max(x, x + dx * (TAB + g)), y + half + 5, -T - g, g)
    else:
        o = _flat(P["M"], x - half, min(y + dy * a0, y + dy * a1), x + half, max(y + dy * a0, y + dy * a1), z0, z1, f"FLANGE_CLIP_{k}")
        cut = _flat(P["M"], x - half - 5, min(y, y + dy * (TAB + g)), x + half + 5, max(y, y + dy * (TAB + g)), -T - g, g)
    mb._take(o, [cut])
    return _part(o, f"FLANGE_CLIP_{k}", f"Flange clip {k}", "clip", (dx, dy, 0), (0, -1, 0) if dx else (-1, 0, 0))


def _foot(P, f, k):
    """A foot that slides onto the flange's edge from outside: a slot to hold it upright, a sole and two braces."""
    x, s, fh, sole = f
    g, T, w = P["L"]["flange_fit_mm"], P["T"], FOOT_WALL
    y0, zm = P["y0"], -P["T"] / 2
    a0, a1 = 1.5, TAB + g + w
    X = lambda a, b: (min(x + s * a, x + s * b), max(x + s * a, x + s * b))  # noqa: E731
    (l, r) = X(a0, a1)
    o = _box(l, y0, -T - g - w, r, y0 + fh, g + w, f"FLANGE_FOOT_{k}")
    base = _box(l, y0, zm - sole / 2, r, y0 + SOLE, zm + sole / 2)
    (bl, br) = X(a1 - w, a1)
    braces = []
    for side in (-1, 1):
        inner = zm + side * (T / 2 + g + w - 1)
        poly = [(inner, y0 + SOLE - 1), (zm + side * (sole / 2 - 3), y0 + SOLE - 1), (inner, y0 + 0.85 * fh)]
        bm = bmesh.new()
        A, B = [bm.verts.new((bl, y, z)) for z, y in poly], [bm.verts.new((br, y, z)) for z, y in poly]
        bm.faces.new(A)
        bm.faces.new(B[::-1])
        for i in range(3):
            q = (i + 1) % 3
            bm.faces.new((A[i], A[q], B[q], B[i]))
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        braces.append(ms._new_obj("ms_tmp_brace", bm))
    ins._bool(o, [base] + braces, "UNION")
    for q in [base] + braces:
        ms._remove(q)
    (cl, cr) = X(0, TAB + g)
    mb._take(o, [_box(cl, y0 + SOLE, -T - g, cr, y0 + fh + 5, g)])
    return _part(o, f"FLANGE_FOOT_{k}", f"Flange foot {k}", "foot", (s, 0, 0), (0, -1, 0))


def _part(obj, name, label, kind, pull, down, **kw):
    return dict({"obj": obj, "name": name, "label": label, "kind": kind, "pull": pull, "down": down}, **kw)


def _world(P, parts):
    """Out of the flange's frame, tidied and named."""
    F, R = P["F"], P["F"].to_3x3()
    for q in parts:
        ins._tidy(q["obj"])
        ms.mend_closed(q["obj"])
        q["obj"].data.transform(F)
        q["obj"].data.update()
        q["obj"].name = q["obj"].data.name = q["name"]
        for k in ("pull", "down"):
            if q[k] is not None:
                q[k] = [float(v) for v in R @ Vector(q[k])]
        if q.get("way"):
            q["way"] = [[float(v) for v in R @ Vector(w)] for w in q["way"]]
    return parts


def build(latex, P, progress=None):
    """The printed parts, in the scan's own coordinates."""
    say = progress or (lambda t: None)
    say("Shaping the flange")
    M, T, gap = P["M"], P["T"], P["gap"]
    k = 2.0 * T + 4 * M.cell
    drop = P["drop"] | P["thin"]  # what can't come off, or is too narrow
    f = np.maximum(M.field(P["W"], drop, JOINT / 2), -M.d - k)
    far = M.high + T + 5  # a bent one is cut from a thick block, so all that is made along the surface meets exactly
    plate = _slab(f, M.xs, M.ys, *((-far, far) if M.curve else (-T, 0.0)))
    if not M.curve:
        _open_ends(P, plate, P["W"])
    tabs, clips, feet = _tabs(P)
    P["feet"], P["clips"] = len(feet), len(clips)
    for x0, y0, x1, y1 in tabs:
        o = _box(x0, y0, -far, x1, y1, far) if M.curve else _box(x0, y0, -T, x1, y1, 0.0)
        ms._fast_bool(plate, o, "UNION")
        ms._remove(o)
    if M.curve:
        M.curve.layer(plate, -T, 0.0)
        _open_ends(P, plate, P["W"])
    # the inner edge follows the original, the gap away from it
    orig = _original(P, latex)
    reach = T + gap + 3 + (1.3 * T + M.high if M.curve else 0.0)
    near = ms._band(orig, (0, 0, 1), 0.0, reach) or orig
    if gap > 0:
        co, tris = ms._world_tris(near)
        vox = max(0.25, float(np.ptp(co, axis=0).max()) / 1400.0)
        tree = P["tree"]
        cutter = ms._offset_solid(near, gap, vox, "ms_tmp_grown", merge=0.02)
        skin._snap(cutter, tree, gap, vox)
    else:
        cutter = mb._copy(near, "ms_tmp_grown")
    ms._fast_bool(plate, cutter, "DIFFERENCE")
    ms._remove(cutter)
    if near is not orig:
        ms._remove(near)
    ms._remove(orig)
    keys = _keys(P, -min(1.0, T / 2))
    if keys is not None:
        ms._fast_bool(plate, keys, "UNION")
        ms._remove(keys)
    out, y1 = [], float(M.ys[-1]) + 2 * TAB
    for p in P["parts"]:
        x0, yy0, x1, yy1 = p.box
        x0, x1 = max(x0, M.xs[0] - 2 * TAB), min(x1, M.xs[-1] + 2 * TAB)
        j = JOINT / 2
        cut = _box(x0 + (j if p.box[0] > -1e5 else 0), yy0 + (j if yy0 > P["y0"] else 0), -T - 5 - M.high, x1 - (j if p.box[2] < 1e5 else 0), (yy1 - j) if yy1 < 1e5 else y1, 20 + P["key"][0] + M.high)
        # its own stretch only: two can still hang together through a gap too narrow for a flange
        own = _grow(p.mask, 2) | (_grow(p.mask, int(math.ceil(k / M.cell)) + 1) & (M.d <= gap))
        for tx0, ty0, tx1, ty1 in tabs:
            tab = (M.X > tx0 - M.cell) & (M.X < tx1 + M.cell) & (M.Y > ty0 - M.cell) & (M.Y < ty1 + M.cell)
            if (tab & p.mask).any():
                own |= tab
        o = _slab(np.where(own, -1.0, 1.0), M.xs, M.ys, -T - 5 - M.high, 20 + P["key"][0] + M.high)
        ms._fast_bool(o, cut, "INTERSECT")
        ms._remove(cut)
        ms._fast_bool(o, plate, "INTERSECT")
        # just the stretch this part was planned from
        best = None
        for b in ms._split_loose(o) if len(o.data.polygons) else [o]:
            co, tris = ms._world_tris(b)
            hit = 0
            if len(tris):
                c = co[tris].mean(1)
                hit = sum(bool(M.at(p.mask, x, y, False)) for x, y in c[:: max(1, len(c) // 300), :2])
            if hit and (best is None or hit > best[0]):
                if best:
                    ms._remove(best[1])
                best = (hit, b)
            else:
                ms._remove(b)
        if best is None:
            continue
        i = len(out) + 1
        out.append(_part(best[1], f"FLANGE_{i}", f"Flange part {i}", "flange", (0, 0, -1), (0, 0, -1), way=[p.way[0], p.way[1]]))
    ms._remove(plate)
    if not out:
        raise RuntimeError("There is no room for a flange along that cut. Move the cut.")
    if len(out) == 1:
        out[0]["label"] = "Flange"
    out += [_foot(P, f, k) for k, f in enumerate(feet, 1)] + [_clip(P, c, k) for k, c in enumerate(clips, 1)]
    if not feet:
        P["notes"].append("There is no room for feet at the bench. Hold the flange up with clay.")
    out = _world(P, out)
    if P["M"].curve:
        bent = [q["label"] for q in out if q["kind"] == "flange" and hangs(*ms._world_tris(q["obj"]), lay_down(q))]
        if bent:
            no = [t.split()[-1] for t in bent]
            said = bent[0] if len(bent) == 1 else f"Flange parts {', '.join(no[:-1])} and {no[-1]}"
            P["notes"].append(f"{said} {'follows' if len(bent) == 1 else 'follow'} the shape in a curve, so print {'it' if len(bent) == 1 else 'them'} with supports.")
    return out


def hangs(co, tris, R=None):
    """Whether a part, lying as it prints (R: how it is laid down), has an underside in the air: a flat flange has none."""
    co = np.asarray(co, float) if R is None else np.asarray(co, float) @ np.asarray(R, float).T
    a, b, c = (co[np.asarray(tris)[:, k]] for k in range(3))
    n = np.cross(b - a, c - a)
    ln = np.maximum(np.linalg.norm(n, axis=1), 1e-12)
    air = (n[:, 2] / ln < -0.7) & ((a + b + c)[:, 2] / 3 > co[:, 2].min() + 0.6)
    return bool(0.5 * ln[air].sum() > HANGS)


def _open_ends(P, o, width):
    """Cut a slab off level with the end of every spout it goes round, so nothing covers the opening."""
    for s in P["spouts"]:
        if abs(s["top"].z) < s["d"] / 2 + P["t"] + P["c"] + 2:
            c = mb._cone(s["top"], s["dir"], s["d"] / 2 + width + 1, s["d"] / 2 + width + 1, width + 10)
            ms._fast_bool(o, c, "DIFFERENCE")
            ms._remove(c)


def _edge(P, width, z0, z1, name="ms_tmp_edge"):
    """The rubber edge as a slab: out to width from the original, down to the bench."""
    M = P["M"]
    far = M.high + abs(z0) + abs(z1) + 5
    o = _slab(M.field(width) if width <= M.reach else _wider(P, width), M.xs_w if width > M.reach else M.xs, M.ys_w if width > M.reach else M.ys, *((-far, far) if M.curve else (z0, z1)), name)
    if M.curve:
        M.curve.layer(o, z0, z1)
    floor = _box(-1e4, P["y0"], z0 - 5 - M.high, 1e4, 1e4, z1 + 5 + M.high)
    ms._fast_bool(o, floor, "INTERSECT")
    ms._remove(floor)
    _open_ends(P, o, width)
    return o


def _wider(P, width):
    """The field for something wider than the map was made for."""
    M = P["M"]
    if getattr(M, "wide", 0) != width:
        W = _Map(P["co"], P["tris"], width, [dict(q, d=q["d"] + 2 * (P["t"] + P["c"])) for q in P["spouts"] if abs(q["top"].z) < q["d"] / 2 + P["t"] + P["c"] + 2], M.limit)
        M.wide, M.f_w, M.xs_w, M.ys_w = width, W.field(width), W.xs, W.ys
    return M.f_w


def room(P):
    """What the mother mold has to leave open for both rubber edges, in the
    flange's frame: how far they reach, and how much each is squeezed."""
    t, c, L = P["t"], P["c"], P["L"]
    return {"reach": P["W"] + c + RUBBER_ROOM, "half": t - min(L["flange_squeeze_mm"], t / 3), "relief": L["flange_relief_mm"]}


def join(outer, P, name="SKIN_FLANGED"):
    """The outside of the skin (outer) with the room for both edges and their
    keys: what the mother mold is carved round. Returns a new object."""
    q, t, c, rl = room(P), P["t"], P["c"], P["L"]["flange_relief_mm"]
    o = mb._copy(outer, name, P["F"].inverted() @ outer.matrix_world)
    add = [_edge(P, q["reach"], -q["half"], q["half"])]
    if rl > 0:  # brushed rubber fills the corner where the edge leaves the skin
        add.append(_edge(P, t + c + rl, -t - rl, t + rl))
    keys = _keys(P, 0.0, t, c)
    if keys is not None:
        add.append(keys)
    for a in add:
        ms._fast_bool(o, a, "UNION")
        ms._remove(a)
    ms.mend_closed(o)
    if ms._open_edges(o.data):
        ms._remove(o)
        raise RuntimeError("Could not make room for the rubber flanges in the mother mold. Move the cut a little and try again.")
    o.data.transform(P["F"])
    o.data.update()
    o = _in_order(o, name)
    o.hide_render = True
    return o


def _apart(bm):
    """Where two many-sided faces were split along one and the same line, four
    triangles share it: two of them are split the other way instead."""
    for e in [e for e in bm.edges if len(e.link_faces) == 4]:
        a, c = e.verts
        f, *rest = e.link_faces
        g = max(rest, key=lambda q: q.normal.dot(f.normal))
        third = lambda q: next(v for v in q.verts if v not in (a, c))  # noqa: E731, B023
        if not any(q.vert is a and q.link_loop_next.vert is c for q in f.loops):
            f, g = g, f
        p, q = third(f), third(g)
        if p is q or bm.edges.get((p, q)) is not None:
            continue
        bmesh.ops.delete(bm, geom=[f, g], context="FACES_ONLY")
        for tri in ((q, c, p), (q, p, a)):
            bm.faces.new(tri)


def _in_order(o, name):
    """The same solid with its triangles in a set order. The booleans give them
    in another one every time, and what catches is judged at spots picked in
    that order: the Cuts tab, the advisor and the build have to pick the same."""
    me = bpy.data.meshes.new(name)
    faces = [list(p.vertices) for p in o.data.polygons]
    faces = sorted(f[k:] + f[:k] for f in faces for k in [f.index(min(f))])
    me.from_pydata([v.co[:] for v in o.data.vertices], [], faces)
    bm = bmesh.new()  # not the triangles Blender shows many-sided faces with: two of those can share a line inside
    bm.from_mesh(me)
    bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3])
    _apart(bm)
    bm.to_mesh(me)
    bm.free()
    me.update()
    ms._remove(o)
    return ms._new_obj(name, me)


def _half(P, body, s):
    """Everything on one side of a bent parting surface, in the flange's frame."""
    F, b = P["F"], P["bend"]
    at = np.array([(F @ Vector(c))[:] for c in body.bound_box])
    o = b.half(at.min(0) - 20, at.max(0) + 20, s * P["M"].curve.way)
    o.data.transform(F.inverted())
    return o


def halves(latex, P, spouts=(), progress=None):
    """The two halves of the skin at the planned thickness, to look at and to
    measure. Returns (parts, rubber the flanges and keys add in mm³)."""
    say = progress or (lambda t: None)
    say("Working out the two halves of the skin")
    t = P["t"]
    body, _ = skin.make(latex, t, spouts, "ms_tmp_body", grid=min(1.2, t / 3))
    lone = ms._volume(body) - ms._tri_volume(*ms.solid(latex))
    body.data.transform(P["F"].inverted())
    body.data.update()
    edge = _edge(P, P["W"], -t, t)
    ms._fast_bool(body, edge, "UNION")
    ms._remove(edge)
    orig = _original(P, latex)
    big = float(max(body.dimensions)) * 4 + 100
    out, v = [], 0.0
    for k, s in ((1, 1), (2, -1)):
        o = mb._copy(body, f"SKIN_HALF_{k}")
        side = ms._halfspace(Vector((0, 0, 0)), Vector((0, 0, s)), big) if not P["M"].curve else _half(P, body, s)
        over = _keys(P, -1.0 if P["M"].curve else 0.0, t) if P["keys"] and k == 1 else None
        if over is not None and P["M"].curve:  # sunk in and cut off along the bent surface with the rest: its own foot is flat
            ms._fast_bool(o, over, "UNION")
        ms._fast_bool(o, side, "INTERSECT")
        ms._remove(side)
        if P["keys"]:
            if k == 1:
                if not P["M"].curve:
                    ms._fast_bool(o, over, "UNION")
                ms._remove(over)
                socket = _keys(P, -1.0)
                ms._fast_bool(o, orig, "DIFFERENCE")
                ms._fast_bool(o, socket, "DIFFERENCE")
                ms._remove(socket)
            else:
                ms._fast_bool(o, orig, "DIFFERENCE")
                plug = _keys(P, -min(1.0, t / 2))
                ms._fast_bool(o, plug, "UNION")
                ms._remove(plug)
        else:
            ms._fast_bool(o, orig, "DIFFERENCE")
        o = mb._main(o)
        v += ms._volume(o)
        out.append(_part(o, f"SKIN_HALF_{k}", f"Skin, {'first' if k == 1 else 'second'} half", "half", (0, 0, s), None))
    ms._remove(body)
    ms._remove(orig)
    return _world(P, out), max(0.0, v - lone)


def lay_down(q):
    return mb.lay_down(q)


# ------------------------------------------------------------ in words

def info(P, parts, extra_mm3=None):
    """The flange in numbers, for the screen."""
    h, r, _ = P["key"]
    n = [q["kind"] for q in parts]
    M = P["M"]
    low = P["region"][:, (M.ys >= P["y0"]) & (M.ys <= P["y0"] + 25)].any(1)
    side, more = P["F"].col[0], P["c"] + RUBBER_ROOM
    # where both edges stand at the bench, for the insert's lock holes: along the parting line, from the scan's origin
    span = [float(M.xs[low].min()) - more, float(M.xs[low].max()) + more] if low.any() else None
    return {"base": span and {"along": [float(side[0]), float(side[1])], "span": span, "half": round(room(P)["half"] + P["L"]["flange_relief_mm"], 2)}, "point": [float(v) for v in P["point"]], "normal": [float(v) for v in P["normal"]], "width_mm": P["W"], "thick_mm": P["T"], "gap_mm": P["gap"], "skin_mm": P["t"],
            "keys": len(P["keys"]), "key_mm": round(2 * r, 1), "key_h_mm": round(h, 1), "parts": n.count("flange"), "feet": n.count("foot"), "clips": n.count("clip"),
            "fill_mm": P["fill_mm"], "overhang_pct": P["overhang_pct"], "gaps": None if P["gaps"] is None else [{"area": w["area"], "free": w["free"]} for w in P["gaps"]],
            "squeeze_mm": round(P["t"] - room(P)["half"], 2), "extra_mm3": extra_mm3, "bend": P["bend"].report if P.get("bend") is not None else None, "notes": P["notes"], "steps": steps(P, parts)}


def way_words(P, q):
    """How a part leaves, once it is off the keys."""
    a, d = q
    if d[2] < -0.5 and abs(d[0]) < 0.1 and d[1] < 0.1:
        return "straight back"
    return "off past the top" if d[1] > 0.9 else "back and out to the side" if d[2] < -0.5 else "out to the side"


def steps(P, parts):
    """The order of the work with this flange (judgment)."""
    n = [q["kind"] for q in parts]
    f, feet, clips = n.count("flange"), n.count("foot"), n.count("clip")
    slid = [w for w, k in (("feet", feet), ("clips", clips)) if k]
    loose = f - 1 if f > 1 and not clips else 0
    back = {way_words(P, p.way) for p in P["parts"]}
    away = back.pop() if len(back) == 1 else "away"
    return [
        f"Stand the flange against the original on the bench, keys toward the first half." + (f" Slide on the {' and '.join(slid)}." if slid else "") + (" Tape the joints on the back." if loose or f > 1 else ""),
        "Fill any gap along the original with clay. Release the flange's face and keys.",
        "Brush the first half over the original and out to the edge of the flange. Let it cure.",
        (f"Slide off the {' and '.join(slid)}. " if slid else "") + "Set the first half of the mother mold on the first half of the skin, and lay both down on it.",
        ("Draw the flange straight back, off its keys and away" if away == "straight back" else f"Draw the flange straight back until its keys are clear, then {away}")
        + f"{', one part at a time' if f > 1 else ''}. Leave the first half in place.",
        "Put release agent on the bare rubber edge and its sockets, or the halves bond.",
        "Brush the second half over the original and the rubber edge. Let it cure.",
        "Set the second half of the mother mold and tie the halves shut, so both rubber edges are clamped.",
        "To take the original out, take off one half of the mother mold, part the skin at the edge, and lift the original out."]
