bl_info = {
    "name": "Mold Shell Builder",
    "author": "Gnome and Garden",
    "version": (0, 54, 0),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar (N) > Mold Shell",
    "description": "Builds a split, 3D-printable mother mold shell around a latex mold scan",
    "category": "Object",
}

"""
Mold Shell Builder
==================

What it does, in order:
  1. Takes the selected latex-mold scan.
  2. Suggest Cut: searches flat cut planes (any direction, tilted up to +/-30 deg)
     for the one whose two halves have the least overhang, and drops it in the
     scene as an object named CUT_auto. You can move/rotate it, delete it, or add
     your own planes named CUT_<anything> (Add > Mesh > Plane, then rename).
     Every visible mesh object whose name starts with "CUT" is used as a cut.
     The plane's surface is the cut; its local Z axis is the pull direction.
  3. Build Shell: a box around the scan with at least the wall thickness
     everywhere (default 1/4 in), open at the bottom, scan subtracted out,
     6 mm bungee channels bored at 45 deg across each outside vertical corner
     (4 per corner, evenly spaced, 1/4 in from the edge), then split by the
     cut planes into pieces named SHELL_1, SHELL_2, ...
     From Python you can also pass `pieces`: each piece is the part of the box
     on the kept side of its own list of planes, so a cut can split just one
     piece (a level cut across the middle columns only, say).
     Each piece also gets a fit-test slice (SHELL_n_TEST): a 0.56 mm (2 layer)
     upright slice across the seam through the tallest point of the latex,
     exported lying flat, to print first and check the fit. A test slice is
     always a contour skin round the latex (test_slice_band times Contour
     thickness wide), and by default one piece (SHELL_WHOLE_TEST).
  4. Export Files: an STL per piece and per test slice, plus shell.3mf
     (pieces assembled) and test_slices.3mf, all in millimetres.

Everything also works from Python (e.g. through a Blender MCP):
    import mold_shell as ms                # if installed as an add-on
    ms.suggest_cut(bpy.data.objects["LatexScan"])
    ms.build_shell(bpy.data.objects["LatexScan"])
    ms.export_pieces(r"C:\\path\\to\\folder")
"""

import contextlib
import math
import os
import struct
import threading
import zlib
from concurrent.futures import ThreadPoolExecutor

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

try:
    import keepoff
except ImportError:  # this file on its own, as a Blender add-on
    keepoff = None

INCH = 25.4
DEFAULTS = dict(
    wall_mm=0.25 * INCH,        # min plastic between latex and outside
    hole_d_mm=6.0,              # bungee channel diameter
    holes_per_corner=4,         # levels per corner
    channel_pairs=False,        # two channels side by side at each level
    pair_gap_mm=10.0,           # centre-to-centre spacing of a pair
    hole_edge_mm=0.25 * INCH,   # plastic between corner edge and channel
    bottom_trim_mm=1.0,         # box floor sits this far above the scan's lowest point, so the bottom is open
    explode_mm=15.0,            # move pieces apart along their pull direction after splitting
    max_tilt_deg=30.0,
    pour_extend_mm=0.0,         # carry the base opening down this far for a pour collar
    pour_flare_deg=0.0,         # flare the collar outward like a funnel
    test_slice_mm=0.56,         # fit-test slice thickness: 2 layers at 0.28 mm
    test_slice_band=3.0,        # the slice is a contour skin this many times Contour thickness wide, whatever the shell style
    test_slice_whole=True,      # one slice in one piece, ignoring the cuts
    test_slice_at=0.5,          # HORIZONTAL style only: height of the slice as a fraction of the shell
    test_slice_style="VERTICAL",  # VERTICAL: upright slice across the seam through the top of the latex
    bed_mm=256.0,               # build plate size used to centre the 3MF
    units="AUTO",               # AUTO, MM (1 unit = 1 mm), SCENE (use scene unit scale)
    # shell style: BOX (a block with bungee channels) or CONTOUR (an even skin
    # round the latex, with notched strips along each seam for the cords)
    shell_style="BOX",
    contour_mm=4.0,             # CONTOUR: shell thickness
    strip_w_mm=12.0,            # CONTOUR: how far the seam strips stand out from the shell
    strip_t_mm=5.0,             # CONTOUR: strip thickness on each piece (twice this where two meet)
    notch_gap_mm=40.0,          # CONTOUR: spacing of the cord notches up each seam
    foot_mm=12.0,               # CONTOUR: flat foot round the base opening, this wide (0 = none)
    bump_r_mm=3.0,              # CONTOUR: alignment bumps on the strips (0 = none)
    # CONTOUR: a skirt ring at the top of the shell, so it stands upside down
    # on the bench for the pour; never wider than the shell where it starts
    stand_h_mm=25.0,            # how tall the skirt is, from the bench (0 = none)
    stand_wall_mm=3.0,          # thickness of the skirt's wall
    stand_lift_mm=2.0,          # gap between the shell's tip and the bench
)
CUT_PREFIX = "CUT"
PIECE_PREFIX = "SHELL_"
COLLECTION = "Mold Shell"
CHANNEL_EDGE_MIN_MM = 3.0  # judgment: a channel moved out keeps at least this much plastic to the box's corner edge.
# The cord pulls toward the cavity, so that is the side that keeps the full wall.


# ----------------------------------------------------------------- helpers

def _mm_to_bu(latex_obj, units):
    """Blender units per millimetre."""
    scale = bpy.context.scene.unit_settings.scale_length or 1.0
    if units == "MM":
        return 1.0
    if units == "SCENE":
        return 0.001 / scale
    # AUTO: a bust is 50-1000 mm tall. If the scene scale says metres but the
    # object is tens or hundreds of units tall, the scan was imported in mm.
    h = max(latex_obj.dimensions) if latex_obj else 1.0
    by_scene = 0.001 / scale
    real_mm = h / by_scene
    return 1.0 if real_mm > 5000 else by_scene


def _collection():
    col = bpy.data.collections.get(COLLECTION)
    if col is None:
        col = bpy.data.collections.new(COLLECTION)
        bpy.context.scene.collection.children.link(col)
    return col


def _remove(name_or_obj):
    obj = bpy.data.objects.get(name_or_obj) if isinstance(name_or_obj, str) else name_or_obj
    if obj is None:
        return
    me = obj.data if obj.type == "MESH" else None
    bpy.data.objects.remove(obj, do_unlink=True)
    if me is not None and me.users == 0:
        bpy.data.meshes.remove(me)


def _new_obj(name, bm_or_mesh, col=None, matrix=None):
    if isinstance(bm_or_mesh, bmesh.types.BMesh):
        me = bpy.data.meshes.new(name)
        bm_or_mesh.to_mesh(me)
        bm_or_mesh.free()
    else:
        me = bm_or_mesh
        me.name = name
    obj = bpy.data.objects.new(name, me)
    (col or _collection()).objects.link(obj)
    if matrix is not None:
        obj.matrix_world = matrix
    return obj


def _corners(me):
    """The vertices of a mesh's triangles (after calc_loop_triangles), three for each."""
    tris = np.empty(len(me.loop_triangles) * 3, np.int32)
    if len(me.loop_triangles) == len(me.polygons):  # nothing but triangles: they are the corners as they stand, read in one go
        me.attributes[".corner_vert"].data.foreach_get("value", tris)
    else:
        me.loop_triangles.foreach_get("vertices", tris)
    return tris


def _world_tris(obj):
    """World-space triangles of the evaluated object: verts (V,3), tris (T,3)."""
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    me = ev.to_mesh()
    me.calc_loop_triangles()
    nv = len(me.vertices)
    co = np.empty(nv * 3, dtype=np.float32)  # as Blender keeps them: anything else is read one number at a time
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3).astype(np.float64)
    tris = _corners(me).reshape(-1, 3).astype(np.int64)
    ev.to_mesh_clear()
    mw = np.array(obj.matrix_world)
    co = co @ mw[:3, :3].T + mw[:3, 3]
    return co, tris


_BURIED = {}  # what was found for the models seen last


def buried(co, tris):
    """Which triangles lie inside another body of the same model. A scan made of
    several closed parts pushed into one another (a figure into its base) keeps
    the surface inside: no rubber or shell ever touches it, so it must not count
    as surface, as overhang or as a hook. One closed body has none."""
    key = (len(co), len(tris), zlib.crc32(np.ascontiguousarray(co).tobytes()), zlib.crc32(np.ascontiguousarray(tris).tobytes()))
    if key not in _BURIED:
        if len(_BURIED) >= 4:
            _BURIED.pop(next(iter(_BURIED)))
        _BURIED[key] = _find_buried(np.asarray(co, float), np.asarray(tris))
    return _BURIED[key]


def _bodies(co, tris):
    """Which separate body each triangle belongs to, by its lowest corner."""
    low = np.arange(len(co))
    while True:
        new, m = low.copy(), low[tris].min(1)
        for k in range(3):
            np.minimum.at(new, low[tris[:, k]], m)
        new = new[new]
        if np.array_equal(new, low):
            break
        low = new
    return low[tris[:, 0]]


_OUTSIDE = {}  # as _BURIED: the outside of the models seen last
MOST_BODIES = 200  # more than this is loose crumbs, not parts pushed into one another


def outside(obj):
    """(points, triangles) of the model as one skin round everything: bodies
    pushed into one another are joined, so no line, ray or ring measured on it
    meets a surface inside the model. A model of one body comes back as it is.
    Overhang and hooks go by buried() instead, on the model's own triangles,
    because the screen counts on those too."""
    co, tris = _world_tris(obj)
    lost = buried(co, tris)
    if not lost.any():
        return co, tris
    key = next(reversed([k for k, v in _BURIED.items() if v is lost]))
    if key not in _OUTSIDE:
        if len(_OUTSIDE) >= 2:
            _OUTSIDE.pop(next(iter(_OUTSIDE)))
        _OUTSIDE[key] = _join_bodies(co, tris, lost) or (co, tris[~lost])  # at least without what is buried
    return _OUTSIDE[key]


def solid(obj):
    """(points, triangles) of the model for its volume: what bodies pushed into
    one another share counts once. Where they can't be joined the model comes
    back as it is, because what outside() gives then is not closed."""
    co, tris = _world_tris(obj)
    out = outside(obj)
    return (co, tris) if np.array_equal(out[0], co) else out


def solid_copy(obj, name, matrix=None):
    """solid() as an object of its own, moved by matrix, to cut the original out
    of something. With the bodies still in one another, what they share comes
    out of the cut a second time and stays there as a lump inside the original."""
    co, tris = solid(obj)
    me = bpy.data.meshes.new(name)
    me.from_pydata(np.asarray(co).tolist(), [], np.asarray(tris).tolist())
    if matrix is not None:
        me.transform(matrix)
    return _new_obj(name, me)


def _join_bodies(co, tris, lost):
    """The bodies of a model as one closed solid, or None when that can't be made."""
    body = _bodies(co, tris)
    ids = [i for i in np.unique(body) if not lost[body == i].all()]  # one wholly inside another adds nothing
    if not ids or len(ids) > MOST_BODIES:
        return None
    made = []
    for i in ids:
        used, t = np.unique(tris[body == i], return_inverse=True)
        me = bpy.data.meshes.new("ms_tmp_body")
        me.from_pydata(co[used].tolist(), [], t.reshape(-1, 3).tolist())
        made.append(_new_obj("ms_tmp_body", me))
    try:
        made.sort(key=lambda o: -len(o.data.polygons))
        if any(_open_edges(o.data) for o in made):
            return None
        whole = made[0]
        for o in made[1:]:
            _fast_bool(whole, o, "UNION")
        return None if _open_edges(whole.data) else _world_tris(whole)
    finally:
        for o in made:
            _remove(o)


def _find_buried(co, tris):
    out = np.zeros(len(tris), bool)
    body = _bodies(co, tris)
    ids = np.unique(body)
    if len(ids) < 2:
        return out
    a, b, c = co[tris[:, 0]], co[tris[:, 1]], co[tris[:, 2]]
    n = np.cross(b - a, c - a)
    n /= np.maximum(np.linalg.norm(n, axis=1), 1e-30)[:, None]
    if np.einsum("ij,ij->", a, np.cross(b, c)) < 0:
        n = -n
    at = (a + b + c) / 3 + n * 0.05  # just off the surface
    way = Vector((0.5773, 0.5774, 0.5772))
    for i in ids:
        mine = body == i
        t = tris[mine]
        edges = np.sort(np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]]), axis=1)
        if np.any(np.unique(edges[:, 0].astype(np.int64) * len(co) + edges[:, 1], return_counts=True)[1] != 2):
            continue  # an open part holds nothing
        lo, hi = co[t].reshape(-1, 3).min(0), co[t].reshape(-1, 3).max(0)
        near = np.flatnonzero(~mine & ~out & np.all((at >= lo) & (at <= hi), axis=1))
        if not len(near):
            continue
        tree = BVHTree.FromPolygons(co.tolist(), t.tolist())
        for k, p in zip(near.tolist(), at[near].tolist()):
            p, crossed = Vector(p), 0
            while crossed < 64:
                hit = tree.ray_cast(p, way)[0]
                if hit is None:
                    break
                crossed, p = crossed + 1, hit + way * 1e-3
            out[k] = crossed % 2 == 1  # out through it an odd number of times: it started inside
    return out


def _tri_data(co, tris, every=False):
    """Middle, outward direction and area of each triangle. What is buried inside
    the model has no area, unless every is asked for."""
    a, b, c = co[tris[:, 0]], co[tris[:, 1]], co[tris[:, 2]]
    cross = np.cross(b - a, c - a)
    area2 = np.linalg.norm(cross, axis=1)
    keep = area2 > 1e-12
    cen = ((a + b + c) / 3.0)[keep]
    nrm = (cross[keep] / area2[keep, None])
    area = 0.5 * area2[keep]
    if not every:
        area[buried(co, tris)[keep]] = 0.0
    # make normals point out of the latex (into the shell)
    mid = (cen * area[:, None]).sum(0) / area.sum()
    if np.sum(area * np.einsum("ij,ij->i", cen - mid, nrm)) < 0:
        nrm = -nrm
    return cen, nrm, area


def _cut_planes():
    """Visible mesh objects named CUT*: list of (point, unit normal, obj)."""
    bpy.context.view_layer.update()  # pick up planes moved since the last redraw
    planes = []
    for obj in bpy.context.scene.objects:
        if obj.type == "MESH" and obj.name.upper().startswith(CUT_PREFIX) and obj.visible_get():
            mw = obj.matrix_world
            n = (mw.to_3x3() @ Vector((0, 0, 1))).normalized()
            planes.append((Vector(mw.translation), n, obj))
    return planes


# ------------------------------------------------------- overhang scoring

def _overhang_score(cen, nrm, area, n, d, tol):
    """Area of latex surface that would lock a piece, for a cut plane n.x = d.
    The + side piece pulls along +n, the - side along -n. A surface facing
    against its piece's pull direction is an overhang."""
    side = cen @ n - d
    dots = nrm @ n
    bad = np.where(side > 0, dots < -tol, dots > tol)
    return float(np.sum(area[bad]))


# Surface that faces the right way can still be held: another part of the model
# is in front of it along the pull (a base under a hat, a chest behind an arm).
# A height map of the model as seen along the pull tells, much faster than a
# ray for every triangle. web/hidden.js and bestPull in web/tree.js do the same
# as Hidden and Catching, step for step, so the advisor, the marks on the model
# and the Cuts tab give one number for one set of pieces. Change both.
WORKERS = 4      # sums that do not depend on one another are worked out side by side, and leave the computer free for other work


def side_by_side(fn, items):
    """[fn(x) for x in items], several at a time. Only for sums in numpy, which
    let one another run; nothing of Blender may be touched in fn."""
    items = list(items)
    most = min(WORKERS, max(1, (os.cpu_count() or 2) - 1), len(items))
    if most < 2:
        return [fn(x) for x in items]
    with ThreadPoolExecutor(most) as ex:
        return list(ex.map(fn, items))


FINE, QUICK = 500_000, 100_000  # points spread over the model: for a number that is shown, and to compare hundreds of pulls
SPOTS = 8000     # triangles asked about when hundreds of pulls are compared
PER_CELL = 3.0   # points for each cell of the map
AHEAD = 2.0      # cells: nearer than this in front of a surface is the roughness of a scan, not another part


class Hidden:
    """Which triangles have the model in front of them, for any pull."""

    def __init__(self, co, tris, points=FINE):
        a, b, c = co[tris[:, 0]], co[tris[:, 1]], co[tris[:, 2]]
        upto = np.cumsum(0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1) * ~buried(co, tris))
        total = float(upto[-1])
        j = np.arange(points) + 0.5
        k = np.minimum(np.searchsorted(upto, j * (total / points)), len(tris) - 1)
        r, s = (j * 0.7548776662466927) % 1.0, (j * 0.5698402909980532) % 1.0  # evenly over each triangle
        over = r + s > 1
        r[over], s[over] = 1 - r[over], 1 - s[over]
        lo, hi = co.min(0), co.max(0)
        half = math.sqrt(float((hi - lo) @ (hi - lo))) / 2
        self.mid = (lo + hi) / 2
        self.points = (a[k] + (b[k] - a[k]) * r[:, None] + (c[k] - a[k]) * s[:, None] - self.mid).astype(np.float32)
        self.cell = max(math.sqrt(PER_CELL * total / points), half / 1000)
        self.n = 2 * (int(half / self.cell) + 4)
        self.points = np.ascontiguousarray(self.points.T)  # x, y and z each in one stretch: quicker to turn

    def __call__(self, d, cen, nrm):
        g, n = self.cell, self.n
        u = np.array([-d[1], d[0], 0.0]) if abs(d[2]) < 0.9 else np.array([0.0, -d[2], d[1]])
        u /= math.sqrt(float(u @ u))
        v = np.cross(d, u)
        X, Y, Z = self.points
        x, y, z = (a[0] * X + a[1] * Y + a[2] * Z for a in np.array([u / g, v / g, d], np.float32))
        x += n / 2
        y += n / 2
        top = np.full(n * n, -np.inf, np.float32)
        np.maximum.at(top, x.astype(np.int32) + n * y.astype(np.int32), z)
        c = cen - self.mid
        # looked up one cell off the surface, so a wall is not in its own way
        x = (c @ u) / g + nrm @ u + n / 2 - 0.5
        y = (c @ v) / g + nrm @ v + n / 2 - 0.5
        i = x.astype(np.int32) + n * y.astype(np.int32)
        # all four cells round the spot: what only touches one of them is beside it, not in front
        return np.minimum(np.minimum(top[i], top[i + 1]), np.minimum(top[i + n], top[i + n + 1])) > c @ d + AHEAD * g


class Catching:
    """What of the model catches for a pull: surface that faces against it, and
    surface with another part of the model in front of it. bare: (co, tris) of
    the skin without its rubber edges, when the surface has them on. The shell's
    box and the share that catches go by that, so edges can only add to it."""

    def __init__(self, co, tris, draft_deg=2.0, bare=None):
        self.cen, self.nrm, self.area = _tri_data(co, tris)
        self.tol = math.sin(math.radians(draft_deg))
        self.total = float(self.area.sum())
        self.around, _, a = (self.cen, None, self.area) if bare is None else _tri_data(*bare)
        self.whole = float(a.sum())  # 100%: the Cuts tab's tri.whole
        # no shell touches the open base, so nothing "hides" it: a wide one that leans a hair would hide itself
        z0, H = float(co[:, 2].min()), float(np.ptp(co[:, 2]))
        self.base = (self.nrm[:, 2] < -0.98) & (self.cen[:, 2] < z0 + 0.01 * H + 0.2)
        self._mesh, self._maps, self._seen, self._search = (co, tris), {}, {}, None
        self.spots = np.minimum(np.searchsorted(np.cumsum(self.area), (np.arange(SPOTS) + 0.5) * (self.total / SPOTS)), len(self.area) - 1)
        self.spot = self.total / SPOTS  # the surface each of them stands for
        self._at = self.cen[self.spots], self.nrm[self.spots], ~self.base[self.spots]

    def _map(self, points):
        if points not in self._maps:
            self._maps[points] = Hidden(*self._mesh, points)
        return self._maps[points]

    def mask(self, d):
        """Every triangle that catches when pulled along d."""
        d = np.asarray(d, float)
        d = d / math.sqrt(float(d @ d))
        key = ("all", *np.round(d, 6))
        if key not in self._seen:
            self._seen[key] = (self.nrm @ d < -self.tol) | (self._map(FINE)(d, self.cen, self.nrm) & ~self.base)
        return self._seen[key]

    def held(self, d):
        """Which of the spots face the right way and still have something in front of them (the quick map)."""
        d = np.asarray(d, float)
        d = d / math.sqrt(float(d @ d))
        key = tuple(np.round(d, 6))
        if key not in self._seen:
            cen, nrm, off = self._at
            self._seen[key] = (nrm @ d >= -self.tol) & self._map(QUICK)(d, cen, nrm) & off
        return self._seen[key]

    def held_all(self, dirs):
        """held() for many pulls at once."""
        self._map(QUICK)  # made once, before they part
        return side_by_side(self.held, dirs)

    def over(self, faces, d):
        """How much of the faces (a mask) catches, mm\u00b2."""
        return float(self.area[faces & self.mask(d)].sum())

    def search(self):
        if self._search is None:
            self._search = _PullSearch(self.nrm, self.area, self.tol, catching=self)
        return self._search

    def best_pull(self, faces, natural, seams=()):
        """The way a piece comes off with the least that catches, as the Cuts
        tab picks it (bestPull in web/tree.js). faces: a mask. natural: away
        from its neighbors. seams: unit vectors into each neighbor."""
        P, spots = self.search(), faces[self.spots]
        w = np.bincount(P.bins[faces], weights=self.area[faces], minlength=P.nb)
        tot = float(w.sum())
        over = w @ P.M + P.held(spots)
        g = np.array(natural, float)
        g[2] = max(0.0, g[2])
        size = math.sqrt(float(g @ g))
        g = g / size if size > 1e-9 else None
        lean = (lambda D: 0.03 * tot * (1 - D @ g)) if g is not None else (lambda D: 0.0 * D[..., 0])
        clear = lambda D: np.all([D @ np.asarray(s, float) <= 0.05 for s in seams], axis=0) if len(seams) else np.ones(D.shape[:-1], bool)  # noqa: E731
        score = over + lean(P.dirs)
        k = int(np.argmin(score))
        free = clear(P.dirs)
        kept = False
        if free.any():
            f = int(np.argmin(np.where(free, score, np.inf)))
            if over[f] - over[k] <= 0.02 * tot:  # rather one that leaves the neighbors alone, unless that costs
                k, kept = f, True
        # straight away from its neighbors, and a fine search round the winner
        nrm, area = self.nrm[faces], self.area[faces]
        cost = lambda d: float(area[nrm @ d < -self.tol].sum()) + self.spot * int((self.held(d) & spots).sum()) + float(lean(d))  # noqa: E731
        d0 = P.dirs[k]
        best = (cost(d0), d0)
        if g is not None and (not kept or clear(g)):
            c = cost(g)
            if c < best[0]:
                best = (c, g)
        az0, el0 = math.atan2(d0[1], d0[0]), math.asin(min(1.0, d0[2]))
        for i in range(-2, 3):
            for j in range(-2, 3):
                if not i and not j:
                    continue
                el, az = max(0.0, el0 + math.radians(3 * j)), az0 + math.radians(3 * i)
                d = np.array([math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)])
                if kept and not clear(d):
                    continue
                c = cost(d)
                if c < best[0]:
                    best = (c, d)
        return best[1]


def suggest_cut(latex_obj, max_tilt_deg=None, sample=60000, verbose=True, catching=None):
    """Find the flat cut with the least overhang and place it as CUT_auto.
    catching: this model's Catching, when there is one already. Where places are
    marked for seams to keep off (keepoff.now), the cuts that stay clear of them
    come first, however much they catch.
    Returns dict(point, normal, overhang_pct, object, and with marked places
    kept_off: {"crossed": the places it could not keep off, "free_pct": what
    catches with the best cut that need not})."""
    K = keepoff and keepoff.now()
    max_tilt = DEFAULTS["max_tilt_deg"] if max_tilt_deg is None else max_tilt_deg
    co, tris = _world_tris(latex_obj)
    cen, nrm, area = _tri_data(co, tris)
    total_area = area.sum()
    rng = np.random.default_rng(0)
    if len(cen) > sample:
        idx = rng.choice(len(cen), sample, replace=False)
        s_cen, s_nrm, s_area = cen[idx], nrm[idx], area[idx]
        s_area = s_area * (total_area / s_area.sum())
    else:
        s_cen, s_nrm, s_area = cen, nrm, area
    tol = math.sin(math.radians(2.0))

    C = catching or Catching(co, tris)
    p_cen = cen[C.spots]
    tilts = [0.0]
    t = 10.0
    while t <= max_tilt + 1e-6:
        tilts += [t, -t]
        t += 10.0

    def tried(way):
        """Every place for a cut that faces this way, with what catches there."""
        tilt, az = way
        a, p, out = math.radians(az), math.radians(tilt), []
        n = np.array([math.cos(a) * math.cos(p), math.sin(a) * math.cos(p), math.sin(p)])
        proj, dots = s_cen @ n, s_nrm @ n
        # what catches on the + side pulled along +n, and on the - side along -n, as in _overhang_score
        wrong = [np.nonzero(dots < -tol)[0], np.nonzero(dots > tol)[0]]
        up, down = [(proj[k], s_area[k]) for k in wrong]
        at = p_cen @ n
        hid_up, hid_down = at[C.held(n)], at[C.held(-n)]
        ds = np.percentile(proj, np.linspace(30, 70, 9))
        if K:  # just past each place too, where the cut still runs well through the model
            lo, hi = np.percentile(proj, (15, 85))
            ds = np.concatenate([ds, [d for d in K.beside(n) if lo < d < hi]])
        miss = K.cut(n, ds) if K else np.zeros(len(ds))
        for d, bad in zip(ds, miss):
            s = float(up[1][up[0] > d].sum() + down[1][down[0] <= d].sum()) + C.spot * int((hid_up > d).sum() + (hid_down <= d).sum())
            # small nudges toward level cuts through the middle
            s_adj = s + total_area * (abs(tilt) * 2e-5)
            out.append((s_adj, s, n, float(d), float(bad)))
        return out
    C.held_all([])
    cands = [c for some in side_by_side(tried, [(tilt, az) for tilt in tilts for az in range(0, 180, 5)]) for c in some]
    cross = lambda c: (c[4] > 0, c[0] + (c[4] * keepoff.CROSS_PCT / 100 * total_area if c[4] else 0.0))  # noqa: E731
    cands.sort(key=cross)

    # the best few again, on every triangle
    def closest(some):
        best = None
        for s_adj, s, n, d, bad in some:
            side = cen @ n - d > 0
            raw = C.over(side, n) + C.over(~side, -n)
            score = s_adj - s + raw
            rank = cross((score, raw, n, d, bad))
            if best is None or rank < best[0]:
                best = (rank, raw, n, d)
        return best
    _, raw, n, d = closest(cands[:12])
    kept = {}
    if K:
        any_ = closest([(*c[:4], 0.0) for c in sorted(cands, key=lambda c: c[0])[:4]])
        kept = {"kept_off": {"crossed": K.crossed(n * d, n), "free_pct": round(float(100.0 * min(raw, any_[1]) / total_area), 2)}}

    nv = Vector(n)
    # point on the plane closest to the scan's centre
    c = Vector(co.mean(0))
    point = c - nv * (c.dot(nv) - d)
    obj = _place_cut_plane("CUT_auto", point, nv, latex_obj)
    pct = 100.0 * raw / total_area
    obj["overhang_pct"] = round(pct, 3)
    if verbose:
        print(f"[mold shell] suggested cut: normal {tuple(round(x, 3) for x in n)}, "
              f"overhang {pct:.2f}% of surface")
    return dict(point=point, normal=nv, overhang_pct=pct, object=obj, **kept)


# ------------------------------------------- piece-by-piece splitting

def canonical_normal(n):
    """Cut normals are kept pointing up (level cuts) or with a turn of
    0-180 degrees (upright cuts), so both sides of a cut get stable names."""
    n = np.asarray(n, dtype=float)
    n = n / np.linalg.norm(n)
    if abs(n[2]) > 0.7071:
        return n if n[2] > 0 else -n
    if n[1] < -1e-9 or (abs(n[1]) <= 1e-9 and n[0] < 0):
        return -n
    return n


class _PullSearch:
    """Best pull direction for a set of latex faces, fast: face normals are
    binned on a 4-degree grid and tested against a few hundred directions."""

    def __init__(self, nrm, area, tol, extra_dirs=(), catching=None):
        th = np.arccos(np.clip(nrm[:, 2], -1, 1))
        ph = np.arctan2(nrm[:, 1], nrm[:, 0])
        nt, npf = 45, 90
        it = np.minimum((th / np.pi * nt).astype(int), nt - 1)
        ip = np.minimum(((ph + np.pi) / (2 * np.pi) * npf).astype(int), npf - 1)
        self.bins = it * npf + ip
        self.nb = nt * npf
        tc = (np.arange(nt) + 0.5) / nt * np.pi
        pc = (np.arange(npf) + 0.5) / npf * 2 * np.pi - np.pi
        T, P = np.meshgrid(tc, pc, indexing="ij")
        bdirs = np.stack([np.sin(T) * np.cos(P), np.sin(T) * np.sin(P), np.cos(T)], -1).reshape(-1, 3)
        # candidate pulls: the upper half of a sphere, plus any directions passed in
        k = 600
        i = np.arange(k) + 0.5
        z = 1 - i / k
        r = np.sqrt(1 - z * z)
        a = i * math.pi * (3 - math.sqrt(5))
        d = np.stack([r * np.cos(a), r * np.sin(a), z], -1)
        ring = np.array([[math.cos(x), math.sin(x), 0.0] for x in np.radians(np.arange(0, 360, 5))])
        extra = [np.asarray(e, float) / np.linalg.norm(e) for e in extra_dirs if np.linalg.norm(e) > 1e-9]
        self.dirs = np.vstack([d, ring] + ([np.array(extra)] if extra else []))
        # a hair more than tol: the bins of upright walls lie right on it, and rounding must not decide
        self.M = (bdirs @ self.dirs.T < -tol - 1e-6).astype(np.float32)
        self.area = area
        # and what is hidden for each of them, at the catching's own spots
        self.H = None if catching is None else np.ascontiguousarray(np.array(catching.held_all(self.dirs), np.float32).T * catching.spot)
        self._room = threading.local()

    def held(self, spots):
        """The hidden surface for each direction, of the spots in a piece (a mask)."""
        # the same sums as spots @ H, to the last bit, and far quicker: Blender's numpy has no fast matrix product
        k = np.flatnonzero(spots)
        if 2 * len(k) > len(self.H):
            return np.einsum("i,ij->j", np.asarray(spots, np.float32), self.H)
        if not hasattr(self._room, "rows"):  # used again and again: fresh memory for every sum takes longer than the sum
            self._room.rows = np.empty((len(self.H) // 2 + 1, self.H.shape[1]), np.float32)
        return np.einsum("i,ij->j", np.ones(len(k), np.float32), np.take(self.H, k, axis=0, out=self._room.rows[:len(k)], mode="clip"))

    def best(self, mask, natural=None, seams=(), held=0.0):
        """mask: faces in the piece. held: its hidden surface for each direction. natural: preferred direction (ties go to
        it). seams: unit vectors pointing from this piece into a neighbour;
        the pull may not drive into them. Returns (overhang area, direction)."""
        w = np.bincount(self.bins[mask], weights=self.area[mask], minlength=self.nb).astype(np.float32)
        tot = float(w.sum())
        over = np.einsum("i,ij->j", w, self.M) + held  # as w @ M, to the last bit, and quicker
        score = over.astype(float)
        if natural is not None:
            g = np.array(natural, float)
            g[2] = max(g[2], 0.0)
            if np.linalg.norm(g) > 1e-9:
                score = score + 0.03 * tot * (1 - self.dirs @ (g / np.linalg.norm(g)))
        for sv in seams:
            score[self.dirs @ np.asarray(sv, float) > 0.05] = np.inf
        k = int(np.argmin(score))
        if not np.isfinite(score[k]):
            return float("inf"), self.dirs[k]
        return float(over[k]), self.dirs[k]


FLEX_MM = 2.0            # judgment: how far a rigid piece can be eased sideways past something, the rubber giving way
HOLD_MM2 = 40.0          # judgment: less of the surface than this held isn't worth a word
HOLD_POINTS = 1500       # spots looked at on a piece
EDGE_OFF = 0.6           # mm from the skin itself: what is farther out belongs to a rubber edge or its keys
HOLD_STEPS = (4.0, 7.0, 11.0, 16.0, 24.0, 36.0, 54.0, 80.0)  # how deep, mm


class Hold:
    """Whether a rigid mold piece can really come off. The overhang score says
    how much of the surface catches; a hook round an arm is a small
    share of a figure, yet it holds the piece for good. Here a spot of the piece
    travels along the pull: if the model is in its way, and still is when the
    piece is eased FLEX_MM to any side, the spot is held. How far it would have
    to be eased to get by is how deep the hook is. It is the whole model that can
    be in the way, not just the part this piece covers."""

    def __init__(self, co, tris, cen, nrm, area, flex=FLEX_MM, bare=None):
        self.bare = bare  # a tree of the skin without its rubber edges, to tell what a piece hooks behind
        self.tree = BVHTree.FromPolygons(co.tolist(), tris.tolist())
        self.cen, self.nrm, self.area, self.flex = cen, nrm, area, flex
        z0, H = float(co[:, 2].min()), float(np.ptp(co[:, 2]))
        self.on = ~((nrm[:, 2] < -0.98) & (cen[:, 2] < z0 + 0.01 * H + 0.2)) & (area > 0)  # the open base and what is buried touch no shell
        self.eps = max(0.02, float(np.ptp(co, axis=0).max()) * 2e-4)

    def _stuck(self, at, pull, ring, r):
        """Of these spots, the ones that still can't get by when eased r to any side."""
        ray = self.tree.ray_cast
        return np.array([all(ray(p + d * r, pull)[0] is not None for d in ring) for p in at], bool)

    def _pick(self, mask, pull, most):
        """(the spots of a piece to look at, as rows of cen; how much surface each stands for; the pull)"""
        idx = np.flatnonzero(mask & self.on)
        d = Vector([float(x) for x in pull]).normalized()
        if not len(idx):
            return idx, 0.0, d
        w = self.area[idx]
        n, whole = min(most, len(idx)), float(w.sum())
        # evenly by surface, always the same ones
        pick = np.unique(idx[np.minimum(np.searchsorted(np.cumsum(w), (np.arange(n) + 0.5) / n * whole), len(idx) - 1)])
        u = d.orthogonal().normalized()
        v = d.cross(u)
        self._ring = [u * math.cos(a) + v * math.sin(a) for a in np.arange(8) * math.pi / 4]
        return pick, whole / len(pick), d

    def holds(self, mask, pull, most=HOLD_POINTS):
        """Whether check() finds something, and no more than that: done as soon as it is known."""
        pick, each, d = self._pick(mask, pull, most)
        if not len(pick):
            return False
        need, ray, eps, near, far = max(HOLD_MM2, 2.5 * each), self.tree.ray_cast, self.eps, 0.5 * self.flex, self.flex
        pick, got = pick[np.argsort(self.nrm[pick] @ np.array(d), kind="stable")], 0  # what faces against the pull is the likeliest
        for c, m in zip(self.cen[pick].tolist(), self.nrm[pick].tolist()):
            p = Vector(c) + Vector(m) * eps
            if ray(p, d)[0] is not None and all(ray(p + r * near, d)[0] is not None for r in self._ring) and all(ray(p + r * far, d)[0] is not None for r in self._ring):
                got += 1
                if float(got) * each >= need:
                    return True
        return False

    def spots(self, mask, pull, most=HOLD_POINTS):
        """(the spots, as rows of cen; which are held; how much surface each stands for)"""
        pick, each, d = self._pick(mask, pull, most)
        if not len(pick):
            return pick, np.zeros(0, bool), 0.0
        self._at = [Vector(c) + Vector(m) * self.eps for c, m in zip(self.cen[pick].tolist(), self.nrm[pick].tolist())]
        ray = self.tree.ray_cast
        held = np.array([ray(p, d)[0] is not None for p in self._at], bool)
        for r in (0.5 * self.flex, self.flex):
            k = np.flatnonzero(held)
            if len(k):
                held[k] = self._stuck([self._at[i] for i in k], d, self._ring, r)
        return pick, held, each

    def check(self, mask, pull, most=HOLD_POINTS):
        """What holds a piece, for the screen: None, or its area, how deep it
        hooks, and where. most: spots to look at, fewer for a first glance."""
        pick, held, each = self.spots(mask, pull, most)
        got = float(held.sum()) * each
        if got < max(HOLD_MM2, 2.5 * each):
            return None
        k, d, deep = np.flatnonzero(held), Vector([float(x) for x in pull]).normalized(), np.full(int(held.sum()), self.flex)
        left = np.arange(len(k))
        for r in HOLD_STEPS:
            left = left[self._stuck([self._at[k[i]] for i in left], d, self._ring, r)]
            if not len(left):
                break
            deep[left] = r
        most = float(np.percentile(deep, 90))
        P = self.cen[pick[k[deep >= most]]]
        mid = P[np.argmin(np.linalg.norm(P - np.median(P, axis=0), axis=1))]
        out = {"area_mm2": round(got), "depth_mm": round(most), "at": [round(float(x), 1) for x in mid]}
        if self.bare is not None:
            edge = each * sum(self.bare.find_nearest(Vector(p))[3] > EDGE_OFF for p in self.cen[pick[k]].tolist())
            out["behind"] = "model" if edge < HOLD_MM2 else "edge" if got - edge < HOLD_MM2 else "both"
        return out


TURN_TRIES = 40    # of the other ways a piece could be pulled, how many are looked at: those where least of it catches
TURN_GLANCE = 250  # spots of it for the first look at one


def turned(C, H, spec, seams):
    """Another way to pull a piece that hooks, on which nothing holds it: a unit
    vector, or None when none of those tried is free. It runs into no neighbor,
    and where several do, less of the piece catches on it than on the others.
    C, H: the surface's Catching and Hold. seams: unit vectors into each neighbor."""
    cells = spec.get("cells") or [spec.get("hs") or []]
    faces, mine = cells_mask(C.cen, cells), cells_mask(H.cen + H.nrm * 0.1, cells)  # as in held_pieces
    P = C.search()
    w = np.bincount(P.bins[faces], weights=C.area[faces], minlength=P.nb)
    over = w @ P.M + P.held(faces[C.spots])
    clear = np.all([P.dirs @ np.asarray(s, float) <= 0.05 for s in seams], axis=0) if len(seams) else np.ones(len(P.dirs), bool)
    for k in np.argsort(np.where(clear, over, np.inf), kind="stable")[:min(TURN_TRIES, int(clear.sum()))]:
        if not H.holds(mine, P.dirs[k], TURN_GLANCE) and not H.holds(mine, P.dirs[k]):
            return P.dirs[k]
    return None


# A cut whose parting line follows the shape (bend.py) is given by its flat cut
# like any other. While its bend is in use, everything that asks on which side of
# that cut something lies, and everything cut along it, goes by the bent surface.
_BENDS = []


@contextlib.contextmanager
def bending(bend):
    """Use a bend.Bend for the cut it belongs to. None: nothing changes."""
    if bend is not None:
        _BENDS.append(bend)
    try:
        yield
    finally:
        if bend is not None:
            _BENDS.remove(bend)


def bent(p, n):
    """(the bend in use for this cut, 1 or -1 for the way n looks, how far beside it p lies), or None for a flat cut."""
    for b in _BENDS:
        s = b.same(p, n)
        if s:
            return (b, *s)
    return None


def past_cut(pts, p, n):
    """How far points lie past a cut, along n."""
    b = bent(p, n)
    return (np.asarray(pts, float) - np.array(p, float)) @ np.array(n, float) if b is None else b[0].side(pts, *b[1:])


def cells_mask(cen, cells):
    """Which of these points lie in a piece made of these blocks."""
    out = np.zeros(len(cen), bool)
    for hs in cells:
        m = np.ones(len(cen), bool)
        for pt, n in hs:
            m &= past_cut(cen, pt, n) >= 0
        out |= m
    return out


def held_pieces(obj, specs, kept=None, bare=None, flex=FLEX_MM):
    """For each piece ({"hs" or "cells", "pull"}): what holds it, or None.
    bare: the skin without its rubber edges, when obj has them on. Each answer
    then says what the piece hooks behind: "model", "edge" or "both".
    kept: a dict to keep the model's own part of the work in, for asking again
    about other pieces of the same one. flex: how far a piece can be eased."""
    co, tris = _world_tris(obj)
    key = (zlib.crc32(np.ascontiguousarray(co).tobytes()), len(tris))
    H = (kept or {}).get(key)
    if H is None:
        H = Hold(co, tris, *_tri_data(co, tris), flex, bare=None if bare is None else BVHTree.FromPolygons(*[x.tolist() for x in _world_tris(bare)]))
        if kept is not None:
            kept.clear()
            kept[key] = H
    cen, nrm = H.cen, H.nrm
    out_ = cen + nrm * 0.1  # just off the surface, where the shell is: a face that lies on a cut belongs to the piece it looks at
    out = []
    for q in specs or []:
        pull = np.array(q.get("pull") or (0, 0, 0), float)
        out.append(None if np.linalg.norm(pull) < 1e-6 else H.check(cells_mask(out_, q.get("cells") or [q.get("hs") or []]), pull))
    return out


def behind(held):
    """What these pieces hook behind, in words: the model, the rubber edge of a skin made in halves, or both."""
    at = {h.get("behind", "model") for h in held if h}
    return "the rubber edge" if at == {"edge"} else "the model" if at <= {"model"} else "the model and the rubber edge"


def suggest_more_cuts(latex_obj, pieces, next_id, max_pieces=6, draft_deg=2.0, frame=None,
                      target_pct=1.0, sample=60000, gain=0.15, catching=None):
    """Keep splitting the piece with the most overhang.

    pieces: list of {"id": str, "hs": [(point, normal), ...]} as they stand now,
    or {"id": str, "cells": [[(point, normal), ...], ...]} for a piece made of
    several joined blocks.
    Each new cut splits one piece, upright (any turn) or level. The kept side
    of a cut (normal side) becomes "<piece id>.<cut id>p", the other side
    "<piece id>.<cut id>n". Returns dict(cuts=[{id, parent, point, normal}],
    before_pct, after_pct, pulls={piece id: the way it comes off}, blocked: how
    many pieces stay whole because every cut that helps enough would cross a
    place marked for seams to keep off)."""
    K, blocked = keepoff and keepoff.now(), 0
    co, tris = _world_tris(latex_obj)
    cen, nrm, area = _tri_data(co, tris)
    total = float(area.sum())
    if len(cen) > sample:
        idx = np.random.default_rng(0).choice(len(cen), sample, replace=False)
        cen, nrm, area = cen[idx], nrm[idx], area[idx] * (total / area[idx].sum())
    C = catching or Catching(co, tris, draft_deg)
    spots = C.cen[C.spots]
    tol = math.sin(math.radians(draft_deg))
    ex = np.array(frame[0], float) if frame else np.array([1.0, 0, 0])
    ey = np.array(frame[1], float) if frame else np.array([0, 1.0, 0])
    search = _PullSearch(nrm, area, tol, extra_dirs=[ex, -ex, ey, -ey, ex + ey, ex - ey, -ex + ey, -ex - ey], catching=C)

    leaves = []
    for pc in pieces:
        # a piece is one convex block ("hs") or several joined blocks ("cells")
        cells = pc.get("cells") or [pc["hs"]]
        cells = [[(np.array(a, float), np.array(b, float) / np.linalg.norm(b)) for a, b in c] for c in cells]
        m, ms_ = (np.any([np.all([past_cut(q, a, b) >= 0 for a, b in c], axis=0) for c in cells], axis=0) for q in (cen, spots))
        hs = [h for c in cells for h in c]
        nat = sum((b for _, b in hs), np.zeros(3)) / len(cells)
        over, d = search.best(m, nat, held=search.held(ms_))
        leaves.append({"id": pc["id"], "hs": hs, "cells": cells, "mask": m, "spots": ms_, "nat": nat, "over": over, "pull": d, "stuck": False})
    before = sum(l["over"] for l in leaves if np.isfinite(l["over"]))

    # upright cuts every 15 degrees plus the box's own axes, and level cuts
    normals = [canonical_normal(ex), canonical_normal(ey)]
    for az in range(0, 180, 15):
        v = canonical_normal([math.cos(math.radians(az)), math.sin(math.radians(az)), 0.0])
        if all(abs(v @ u) < math.cos(math.radians(5)) for u in normals):
            normals.append(v)
    normals.append(np.array([0.0, 0.0, 1.0]))

    cuts = []
    cid = int(next_id)
    while len(leaves) < max_pieces:
        live = [l for l in leaves if not l["stuck"] and np.isfinite(l["over"])]
        if not live or 100 * sum(l["over"] for l in leaves) / total < target_pct:
            break
        L = max(live, key=lambda l: l["over"])
        m, ms_ = L["mask"], L["spots"]
        la, held = float(area[m].sum()), search.held(ms_)
        K_ = K and K.within(L["cells"])

        def tried(n, m=m, ms_=ms_, L=L, la=la, held=held, K_=K_):
            """The best place for a cut that faces this way, and how much is left with the best of
            those that cross a marked place, which are left out."""
            along, at, best, over = cen @ n, spots @ n, None, None
            ds = np.percentile(along[m], np.linspace(12.5, 87.5, 7))
            if K_:
                ds = np.concatenate([ds, [d for d in K_.beside(n) if ds[0] < d < ds[-1]]])
            miss = K_.cut(n, ds) if K_ else np.zeros(len(ds))
            for dval, bad in zip(ds, miss):
                side = (along - dval) >= 0
                mp, mn = m & side, m & ~side
                ap, an = float(area[mp].sum()), float(area[mn].sum())
                if min(ap, an) < 0.06 * la:
                    continue
                hp = search.held(ms_ & (at >= dval))
                op, dp = search.best(mp, L["nat"] + n, seams=[-n], held=hp)
                on, dn = search.best(mn, L["nat"] - n, seams=[n], held=held - hp)
                sc = op + on
                # prefer cuts square to the box, and not stacking layers inside a piece
                if not (abs(n @ normals[0]) > 0.999 or abs(n @ normals[1]) > 0.999 or n[2] > 0.999):
                    sc += 0.004 * total
                if any(abs(n @ hn) > 0.95 for _, hn in L["hs"]):
                    sc += 0.004 * total
                if bad:
                    over = sc if over is None else min(over, sc)
                    continue
                if best is None or sc < best[0]:
                    best = (sc, n, float(dval), mp, mn, op, on, dp, dn)
            return best, over
        got = side_by_side(tried, normals) if np.count_nonzero(m) >= 50 else []
        # of equally good ones the first counts, as they stand in the list
        best = min((b for b, _ in got if b), key=lambda b: b[0], default=None)
        over = min((o for _, o in got if o is not None), default=None)
        enough = max(0.003 * total, gain * L["over"])
        if best is None or L["over"] - best[0] < enough:
            L["stuck"] = True
            blocked += over is not None and L["over"] - over >= enough
            continue
        sc, n, dval, mp, mn, op, on, dp, dn = best
        c = cen[m].mean(0)
        point = c - n * (c @ n - dval)
        right = spots @ n >= dval
        cuts.append({"id": cid, "parent": L["id"], "point": point.tolist(), "normal": n.tolist()})
        leaves.remove(L)
        leaves.append({"id": f"{L['id']}.{cid}p", "hs": L["hs"] + [(point, n)], "cells": [c + [(point, n)] for c in L["cells"]], "mask": mp, "spots": ms_ & right, "nat": L["nat"] + n, "over": op, "pull": dp, "stuck": False})
        leaves.append({"id": f"{L['id']}.{cid}n", "hs": L["hs"] + [(point, -n)], "cells": [c + [(point, -n)] for c in L["cells"]], "mask": mn, "spots": ms_ & ~right, "nat": L["nat"] - n, "over": on, "pull": dn, "stuck": False})
        cid += 1
    after = sum(l["over"] for l in leaves if np.isfinite(l["over"]))
    if K:
        K.blocked += blocked
    return {"cuts": cuts, "blocked": int(blocked), "before_pct": round(100 * before / total, 2), "after_pct": round(100 * after / total, 2),
            "pulls": {l["id"]: [float(x) for x in l["pull"]] for l in leaves}}


def _place_cut_plane(name, point, normal, latex_obj):
    _remove(name)
    size = max(latex_obj.dimensions) * 0.75 + 1e-6
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=size)
    rot = Vector((0, 0, 1)).rotation_difference(normal).to_matrix().to_4x4()
    obj = _new_obj(name, bm, matrix=Matrix.Translation(point) @ rot)
    obj.display_type = "WIRE"
    obj.show_in_front = True
    obj.hide_render = True
    return obj


# ----------------------------------------------------------- shell build

def _box_frame(planes):
    """Box axes: Y follows the first cut's horizontal pull direction so the
    main cut runs parallel to the box faces."""
    ez = Vector((0, 0, 1))
    if planes:
        n = planes[0][1]
        h = Vector((n.x, n.y, 0))
        if h.length > 1e-3:
            ey = h.normalized()
            ex = ey.cross(ez).normalized()
            return Matrix((ex, ey, ez)).transposed()  # columns = axes
    return Matrix.Identity(3)


def _cylinder(bm, center, direction, radius, length, segments=32):
    rot = Vector((0, 0, 1)).rotation_difference(direction).to_matrix().to_4x4()
    mat = Matrix.Translation(center) @ rot
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segments,
                          radius1=radius, radius2=radius, depth=length, matrix=mat)


def _apply_booleans(target, cutters, op="DIFFERENCE"):
    """Boolean the cutters into target. Tries Blender's Exact solver (with
    self-intersection handling, which real scans need) and falls back to the
    Manifold solver if the result looks wrong (e.g. the whole shell vanished)."""
    v_target = _volume(target)
    v_cut = sum(min(_volume(c), v_target) for c in cutters if c.type == "MESH")
    expect_min = v_target - v_cut - 0.02 * v_target if op == "DIFFERENCE" else \
        (v_target * 1e-6 if op == "INTERSECT" else None)
    # no boolean may open up the mesh: compare open edges too (a cut that
    # grazes a thin bit of wall can leave a piece that isn't closed)
    open_before = _open_edges(target.data) + sum(_open_edges(c.data) for c in cutters)
    best = None
    # the Manifold solver refuses meshes with open edges (it gives back
    # nothing), so don't ask it
    solvers = ("EXACT",) if open_before else ("EXACT", "MANIFOLD")
    for solver in solvers:
        for c in cutters:
            m = target.modifiers.new("ms_bool", "BOOLEAN")
            m.operation = op
            m.solver = solver
            m.object = c
            if solver == "EXACT":
                m.use_hole_tolerant = True
                m.use_self = True
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        me = bpy.data.meshes.new_from_object(target.evaluated_get(dg))
        target.modifiers.clear()
        bm = bmesh.new()
        bm.from_mesh(me)
        vol = abs(bm.calc_volume()) if len(bm.faces) else 0.0
        bad = sum(1 for e in bm.edges if not e.is_manifold)
        bm.free()
        # nothing left is never right when there was something to cut
        vol_ok = (expect_min is None or vol >= expect_min) and (vol > 0 or v_target <= 0)
        rank = (not vol_ok, max(0, bad - open_before))
        if best is None or rank < best[2]:
            if best is not None:
                bpy.data.meshes.remove(best[0])
            best = (me, vol, rank)
        else:
            bpy.data.meshes.remove(me)
        if rank == (False, 0):
            break
        if not vol_ok:
            print(f"[mold shell] {solver} boolean looked wrong ({vol:.0f} vs >= {expect_min:.0f}), retrying")
        else:
            print(f"[mold shell] {solver} boolean left {bad - open_before} open edges, retrying")
    old = target.data
    target.data = best[0]
    if old.users == 0:
        bpy.data.meshes.remove(old)
    return target


def _open_edges(me):
    bm = bmesh.new()
    bm.from_mesh(me)
    n = sum(1 for e in bm.edges if not e.is_manifold)
    bm.free()
    return n


def fill_holes(bm):
    """Close every hole in a surface. Blender's own hole fill does most; any
    hole it leaves (an odd-shaped or twisted rim) is closed with a fan of
    triangles around the middle of its rim. Returns the number of holes closed."""
    rim = [e for e in bm.edges if e.is_boundary]
    if not rim:
        return 0
    filled = len(bmesh.ops.holes_fill(bm, edges=rim, sides=0)["faces"])
    left = {e for e in bm.edges if e.is_boundary}
    while left:
        e0 = left.pop()
        start, v, prev = e0.verts[0], e0.verts[1], e0
        loop = [start]
        while v is not start:
            loop.append(v)
            nxt = [e for e in v.link_edges if e in left]
            if not nxt:
                break
            prev = nxt[0]
            left.discard(prev)
            v = prev.other_vert(v)
        if v is not start or len(loop) < 3:
            continue
        mid = bm.verts.new(sum((x.co for x in loop), Vector()) / len(loop))
        for a, b in zip(loop, loop[1:] + loop[:1]):
            try:
                bm.faces.new((b, a, mid))
            except ValueError:
                pass
        filled += 1
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return filled


def _loose_geometry(bm):
    bmesh.ops.delete(bm, geom=[e for e in bm.edges if not e.link_faces], context="EDGES")
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_edges], context="VERTS")


def _pieces_by_area(bm):
    """Connected pieces of the surface (through any shared edge), biggest first."""
    seen, parts = set(), []
    for f in bm.faces:
        if f in seen:
            continue
        stack, part, area = [f], [], 0.0
        seen.add(f)
        while stack:
            cur = stack.pop()
            part.append(cur)
            area += cur.calc_area()
            for e in cur.edges:
                for nb in e.link_faces:
                    if nb not in seen:
                        seen.add(nb)
                        stack.append(nb)
        parts.append((area, part))
    parts.sort(key=lambda p: -p[0])
    return parts


def repair_scan(bm):
    """Fix the ways scans come out broken, in order: seams that were never
    welded, stray edges, doubled triangles, crumbs floating off the surface,
    fins and double layers (an edge shared by three or more triangles),
    bow-ties (two parts touching at one point) and holes. Anything still
    wrong after a pass is cut back to clean surface and filled again.
    Returns what it did, as counts."""
    did = dict(welded=0, doubles=0, crumbs=0, trimmed=0, holes=0)
    if not bm.verts:
        return did
    lo = [min(v.co[i] for v in bm.verts) for i in range(3)]
    hi = [max(v.co[i] for v in bm.verts) for i in range(3)]
    span = max(h - l for h, l in zip(hi, lo)) or 1.0
    n0 = len(bm.verts)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=span * 1e-6)
    # a crack where the scan's halves were never joined: weld the open edges' points a little further apart
    rim = list({v for e in bm.edges if not e.is_manifold for v in e.verts})
    if rim:
        bmesh.ops.remove_doubles(bm, verts=rim, dist=max(span * 1e-4, 0.01))
    did["welded"] = n0 - len(bm.verts)
    bmesh.ops.dissolve_degenerate(bm, edges=bm.edges[:], dist=span * 1e-7)
    _loose_geometry(bm)
    seen, extra = set(), []
    for f in bm.faces:
        key = frozenset(f.verts)
        if key in seen:
            extra.append(f)
        else:
            seen.add(key)
    if extra:
        bmesh.ops.delete(bm, geom=extra, context="FACES_ONLY")
        _loose_geometry(bm)
    did["doubles"] = len(extra)
    parts = _pieces_by_area(bm)
    if len(parts) > 1:
        crumbs = [p for a, p in parts[1:] if a < parts[0][0] * 0.02]
        for p in crumbs:
            bmesh.ops.delete(bm, geom=p, context="FACES_ONLY")
        _loose_geometry(bm)
        did["crumbs"] = len(crumbs)
    for _ in range(6):
        did["holes"] += fill_holes(bm)
        # triangulate the patches now: splitting a big patch can add an edge that's already there
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3], quad_method="BEAUTY", ngon_method="BEAUTY")
        bad_e = [e for e in bm.edges if not e.is_manifold]
        bad_v = [v for v in bm.verts if not v.is_manifold]
        if not bad_e and not bad_v:
            break
        # cut back to clean surface around every bad spot (one ring further out), then fill again
        kill = {f for e in bad_e for f in e.link_faces} | {f for v in bad_v for f in v.link_faces}
        kill |= {g for f in list(kill) for v in f.verts for g in v.link_faces}
        did["trimmed"] += len(kill)
        bmesh.ops.delete(bm, geom=list(kill), context="FACES_ONLY")
        _loose_geometry(bm)
        parts = _pieces_by_area(bm)  # trimming can cut crumbs loose
        for a, p in parts[1:]:
            if a < parts[0][0] * 0.02:
                bmesh.ops.delete(bm, geom=p, context="FACES_ONLY")
        _loose_geometry(bm)
    bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return did


def sink_base(o, z0, by=0.05, up=2):
    """Lower the underside of a solid a hair below the floor, so cutting it out
    leaves no film there. A scanned base is never quite level: whatever faces
    down close to the floor is part of it, the steep sides of its dents too.
    up: the axis that points up."""
    me = o.data
    low = max(0.02, 0.004 * max(o.dimensions))
    under = {k for f in me.polygons if f.normal[up] < -0.2 and f.center[up] < z0 + low for k in f.vertices}
    for v in me.vertices:
        if v.index in under and v.co[up] < z0 + low:
            v.co[up] = z0 - by
        elif v.co[up] < z0 + 0.02:
            v.co[up] -= by
    me.update()
    return o


def _halfspace(point, normal, size):
    """Big block whose bottom face lies on the plane, extending along +normal."""
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co = Vector((v.co.x * 2 * size, v.co.y * 2 * size, (v.co.z + 0.5) * size))
    rot = Vector((0, 0, 1)).rotation_difference(normal).to_matrix().to_4x4()
    obj = _new_obj("ms_tmp_half", bm, matrix=Matrix.Translation(point) @ rot)
    obj.hide_render = True
    return obj


def _region(halfspaces, lo, hi, name="ms_tmp_region"):
    """Convex block: the box lo..hi (world, padded) cut down to the kept side
    (n . (x - p) >= 0) of every (point, normal) in halfspaces."""
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co = Vector(tuple((lo[i] if v.co[i] < 0 else hi[i]) for i in range(3)))
    curved = []
    for p, n in halfspaces:
        if not bm.faces:
            break
        if (b := bent(p, n)) is not None:
            curved.append(b)
            continue
        bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:],
                               plane_co=Vector(p), plane_no=Vector(n), clear_inner=True)
        rim = [e for e in bm.edges if e.is_boundary]
        if rim:
            bmesh.ops.holes_fill(bm, edges=rim, sides=0)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    o = _new_obj(name, bm)
    for b, way, off in curved:
        if o.data.polygons:
            half = b.half(lo, hi, way, off)
            _fast_bool(o, half, "INTERSECT")
            _remove(half)
    return o


def _region_union(cells, lo, hi, name="ms_tmp_region"):
    """Several convex blocks that touch, joined into one (maybe L or T shaped)
    block. Tries Exact, then Manifold, and keeps the one whose volume adds up."""
    regs = [_region(hs, lo, hi, name=f"ms_tmp_region_{i}") for i, hs in enumerate(cells)]
    regs = [r for r in regs if r.data.polygons]
    if not regs:
        return None
    first, rest = regs[0], regs[1:]
    if not rest:
        return first
    want = sum(_volume(r) for r in regs)
    best = None
    for solver in ("EXACT", "MANIFOLD"):
        for r in rest:
            m = first.modifiers.new("ms_union", "BOOLEAN")
            m.operation = "UNION"
            m.solver = solver
            m.object = r
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        me = bpy.data.meshes.new_from_object(first.evaluated_get(dg))
        first.modifiers.clear()
        bm = bmesh.new()
        bm.from_mesh(me)
        vol = abs(bm.calc_volume()) if len(bm.faces) else 0.0
        bad = sum(1 for e in bm.edges if not e.is_manifold)
        bm.free()
        err = abs(vol - want) / max(want, 1e-9)
        if best is None or (bad, err) < (best[2], best[1]):
            if best is not None:
                bpy.data.meshes.remove(best[0])
            best = (me, err, bad)
        else:
            bpy.data.meshes.remove(me)
        if bad == 0 and err < 1e-3:
            break
        print(f"[mold shell] {solver} union of {len(regs)} blocks looked wrong (volume off {err:.1%}, {bad} open edges)")
    old = first.data
    first.data = best[0]
    if old.users == 0:
        bpy.data.meshes.remove(old)
    for r in rest:
        _remove(r)
    first.name = name
    return first


def _volume(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    v = abs(bm.calc_volume()) if len(bm.faces) else 0.0
    bm.free()
    return v


def _facts(me):
    """(volume, surface, whether it is a closed solid whose faces all look out) of a mesh, without the detour through a bmesh."""
    if not len(me.polygons):
        return 0.0, 0.0, False
    me.calc_loop_triangles()
    co, tris = np.empty(len(me.vertices) * 3, np.float32), _corners(me)
    me.vertices.foreach_get("co", co)
    q = co.astype(float).reshape(-1, 3)[tris.reshape(-1, 3)]
    n = np.cross(q[:, 1] - q[:, 0], q[:, 2] - q[:, 0])
    at = np.empty(len(me.loops), np.int32)
    me.attributes[".corner_edge"].data.foreach_get("value", at)  # as loops' edge_index, in a third of the time
    return (abs(float(np.einsum("ij,ij->", q[:, 0], n))) / 6, float(np.linalg.norm(n, axis=1).sum()) / 2,
            bool((np.bincount(at, minlength=len(me.edges)) == 2).all()) and _paired(me))


def _paired(me):
    """Whether as many faces run along every edge one way as the other. It is
    what the Manifold solver asks of a mesh; four faces at an edge are fine."""
    at, corner, ends = np.empty(len(me.loops), np.int32), np.empty(len(me.loops), np.int32), np.empty(2 * len(me.edges), np.int32)
    me.attributes[".corner_edge"].data.foreach_get("value", at)
    me.attributes[".corner_vert"].data.foreach_get("value", corner)
    me.attributes[".edge_verts"].data.foreach_get("value", ends)
    return not np.bincount(at, weights=np.where(ends[2 * at] == corner, 1.0, -1.0), minlength=len(me.edges)).any()


def _sound(obj):
    """(volume, surface, whether the solver takes it) of a solid that is about
    to be joined or cut. The Manifold solver refuses one with a single flaw in
    it, and hands back the other as it was without a word. A triangle lying on
    another is such a flaw, and so are a few that look inward, where a pinhole
    was closed. They are mended here."""
    fit = not len(obj.data.polygons) or _paired(obj.data)
    if not fit:
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        if _remove_doubled_faces(bm) + _turn_back(bm):
            bm.to_mesh(obj.data)
            obj.data.update()
            fit = _paired(obj.data)
        bm.free()
    return (*_facts(obj.data)[:2], fit)


def _remove_doubled_faces(bm):
    """Delete pairs of faces that sit back to back on the same vertices
    (zero-thickness fins a boolean can leave on thin slices)."""
    seen = {}
    kill = set()
    for f in bm.faces:
        key = frozenset(v.index for v in f.verts)
        if key in seen:
            kill.add(f)
            kill.add(seen[key])
        else:
            seen[key] = f
    if kill:
        bmesh.ops.delete(bm, geom=list(kill), context="FACES_ONLY")
        bmesh.ops.delete(bm, geom=[e for e in bm.edges if not e.link_faces], context="EDGES")
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_edges], context="VERTS")
    return len(kill)


def _turn_back(bm, most=500):
    """Turn small patches of a closed surface that look the other way than all
    round them. Returns how many faces that were. most: more than this together
    is no patch."""
    turned = 0
    for e in [e for e in bm.edges if e.is_manifold and not e.is_contiguous]:
        if e.is_contiguous:  # done with another of its edges
            continue
        sides = []
        for f in e.link_faces:
            patch, todo = {f}, [f]
            while todo and len(patch) <= most:
                for x in todo.pop().edges:
                    if x.is_manifold and x.is_contiguous:
                        new = [g for g in x.link_faces if g not in patch]
                        patch.update(new)
                        todo += new
            sides.append(patch)
        patch = min(sides, key=len)
        if len(patch) <= most:
            bmesh.ops.reverse_faces(bm, faces=list(patch))
            turned += len(patch)
    return turned


def _drop_loose_bits(bm, keep_fraction=0.01):
    """Delete small disconnected chunks (shell material trapped in pockets
    under the base, for example) that would print as loose crumbs."""
    if bm.verts:
        span = max(max(v.co[i] for v in bm.verts) - min(v.co[i] for v in bm.verts) for i in range(3))
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=span * 1e-6)
    _remove_doubled_faces(bm)
    bm.faces.ensure_lookup_table()
    bm.faces.index_update()
    seen, parts = set(), []
    for f in bm.faces:
        if f.index in seen:
            continue
        stack, part = [f], []
        seen.add(f.index)
        while stack:
            cur = stack.pop()
            part.append(cur)
            for e in cur.edges:
                if len(e.link_faces) != 2:
                    continue  # don't walk across fins that only touch along an edge
                for nb in e.link_faces:
                    if nb.index not in seen:
                        seen.add(nb.index)
                        stack.append(nb)
        vol = abs(sum(t.verts[0].co.dot(t.verts[1].co.cross(t.verts[2].co)) for t in part if len(t.verts) == 3)) / 6
        parts.append((vol, part))
    drop = []
    if len(parts) > 1:
        biggest = max(v for v, _ in parts)
        drop = [p for v, p in parts if v < biggest * keep_fraction]
    for p in drop:
        bmesh.ops.delete(bm, geom=p, context="FACES_ONLY")
    bmesh.ops.delete(bm, geom=[e for e in bm.edges if not e.link_faces], context="EDGES")
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_edges], context="VERTS")
    holes = [e for e in bm.edges if e.is_boundary]  # also a pinhole a boolean left
    if holes:  # patch where a fin was attached
        bmesh.ops.holes_fill(bm, edges=holes, sides=0)
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3])
    return len(drop)


def mend_closed(obj):
    """Make a piece a closed solid if a cut left it with small flaws: welds
    points a hair apart, drops back-to-back fins and loose edges, and patches
    pinholes. Returns how many open edges are left (0 = closed, safe to print)."""
    if not _open_edges(obj.data):
        return 0
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    if bm.verts:
        span = max(max(v.co[i] for v in bm.verts) - min(v.co[i] for v in bm.verts) for i in range(3))
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=max(span * 1e-6, 1e-5))
    _remove_doubled_faces(bm)
    _loose_geometry(bm)
    if any(e.is_boundary for e in bm.edges):
        fill_holes(bm)
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3])
    _turn_back(bm)
    bm.normal_update()
    left = sum(1 for e in bm.edges if not e.is_manifold)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return left


def _inside_loop(p, loop):
    """Is the point p (x, y) inside the closed loop of edges (seen from above)?"""
    x, y, n = p[0], p[1], 0
    for e in loop:
        (x1, y1), (x2, y2) = e.verts[0].co.xy, e.verts[1].co.xy
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            n += 1
    return n % 2 == 1


def make_pour_extension(latex_obj, extend_mm, flare_deg=0.0, mm=1.0, cut_mm=0.5, every_outer=False):
    """Carry the latex's base opening straight down by extend_mm (optionally
    flaring outward by flare_deg) so the shell gets a pour collar. Returns a
    temporary object to use in place of the latex; the latex is untouched."""
    co, tris = _world_tris(latex_obj)
    zmin = float(co[:, 2].min())
    zc = zmin + cut_mm * mm
    bm = bmesh.new()
    verts = [bm.verts.new(tuple(v)) for v in co]
    for t in tris:
        try:
            bm.faces.new([verts[i] for i in t])
        except ValueError:
            pass
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-6 * float(np.ptp(co, axis=0).max()))
    bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:],
                           plane_co=(0, 0, zc), plane_no=(0, 0, 1), clear_inner=True)
    rim = [e for e in bm.edges if e.is_boundary]
    if not rim:
        bm.free()
        raise RuntimeError("Could not find the base outline to extend.")
    # split the base outline into loops; only the outer one becomes the
    # collar, smaller ones (recesses in the base) are capped off
    seen, loops = set(), []
    for e in rim:
        if e in seen:
            continue
        stack, loop = [e], []
        while stack:
            x = stack.pop()
            if x in seen:
                continue
            seen.add(x)
            loop.append(x)
            for v in x.verts:
                stack.extend(e2 for e2 in v.link_edges if e2.is_boundary and e2 not in seen)
        loops.append((sum(x.calc_length() for x in loop), loop))
    loops.sort(key=lambda L: -L[0])
    loops = [L for _, L in loops]
    if every_outer:
        # a model standing on more than one foot: every outline that isn't a
        # recess inside another one goes down
        outer = [L for i, L in enumerate(loops)
                 if not any(j != i and _inside_loop(L[0].verts[0].co.xy, M) for j, M in enumerate(loops))]
    else:
        outer = loops[:1]
    for loop in loops:
        if not any(loop is L for L in outer):
            bmesh.ops.edgeloop_fill(bm, edges=loop)
    drop = zc - (zmin - extend_mm * mm)
    grow = math.tan(math.radians(flare_deg)) * drop
    for rim in outer:
        ext = bmesh.ops.extrude_edge_only(bm, edges=rim)
        new_v = [g for g in ext["geom"] if isinstance(g, bmesh.types.BMVert)]
        cx = sum(v.co.x for v in new_v) / len(new_v)
        cy = sum(v.co.y for v in new_v) / len(new_v)
        for v in new_v:
            d = Vector((v.co.x - cx, v.co.y - cy, 0))
            if grow and d.length > 1e-9:
                v.co += d.normalized() * grow
            v.co.z = zmin - extend_mm * mm
        bottom = [e for e in ext["geom"] if isinstance(e, bmesh.types.BMEdge) and e.is_boundary]
        bmesh.ops.edgeloop_fill(bm, edges=bottom)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    obj = _new_obj("ms_tmp_pour", bm)
    obj.hide_render = True
    if _volume(obj) <= 0:
        _remove(obj)
        raise RuntimeError("The pour extension did not close up; try repairing the scan first.")
    return obj


def _hull_area(pts):
    from mathutils.geometry import convex_hull_2d
    if len(pts) < 3:
        return 0.0
    h = pts[list(convex_hull_2d([tuple(p) for p in pts]))]
    x, y = h[:, 0], h[:, 1]
    return 0.5 * abs(float(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1))))


def base_cover(latex_obj, reach=0.0):
    """How much of the model's underside the base will meet, 0 to 1: the
    footprint at the level the base reaches up to, against the footprint of
    the bottom quarter of the model. Low means only a bit of it touches the
    floor (a paw, a corner) and the base should reach further up."""
    co, _ = _world_tris(latex_obj)
    zmin, span = float(co[:, 2].min()), float(np.ptp(co[:, 2]))
    lvl = zmin + max(0.5, float(reach), 0.01 * span)
    whole = _hull_area(co[co[:, 2] < zmin + 0.25 * span][:, :2])
    return _hull_area(co[co[:, 2] < lvl][:, :2]) / whole if whole > 0 else 1.0


def _outer_outline_segs(latex_obj, zc):
    """The model's outline at height zc, seen from above, as segments
    (x1, y1, x2, y2): only the outer loops, so recesses get filled."""
    co, tris = _world_tris(latex_obj)
    bm = bmesh.new()
    verts = [bm.verts.new(tuple(v)) for v in co]
    for t in tris:
        try:
            bm.faces.new([verts[i] for i in t])
        except ValueError:
            pass
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-6 * float(np.ptp(co, axis=0).max()))
    bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:],
                           plane_co=(0, 0, zc), plane_no=(0, 0, 1), clear_inner=True)
    rim = [e for e in bm.edges if e.is_boundary]
    seen, loops = set(), []
    for e in rim:
        if e in seen:
            continue
        stack, loop = [e], []
        while stack:
            x = stack.pop()
            if x in seen:
                continue
            seen.add(x)
            loop.append(x)
            for v in x.verts:
                stack.extend(e2 for e2 in v.link_edges if e2.is_boundary and e2 not in seen)
        loops.append(loop)
    outer = [L for i, L in enumerate(loops)
             if not any(j != i and _inside_loop(L[0].verts[0].co.xy, M) for j, M in enumerate(loops))]
    segs = np.array([(e.verts[0].co.x, e.verts[0].co.y, e.verts[1].co.x, e.verts[1].co.y) for L in outer for e in L])
    bm.free()
    if not len(segs):
        raise RuntimeError("Could not find the outline to put a base under.")
    return segs


def _outline_area(segs, cell):
    """Area inside the outline segments, counted on a grid (mm²)."""
    lo, hi = segs.reshape(-1, 2).min(0), segs.reshape(-1, 2).max(0)
    nx, ny = int((hi[0] - lo[0]) / cell) + 1, int((hi[1] - lo[1]) / cell) + 1
    xc = lo[0] + (np.arange(nx) + 0.5) * cell
    x1, y1, x2, y2 = segs.T
    n = 0
    for j in range(ny):
        y = lo[1] + (j + 0.5) * cell
        m = (y1 > y) != (y2 > y)
        if not m.any():
            continue
        xi = np.sort(x1[m] + (y - y1[m]) * (x2[m] - x1[m]) / (y2[m] - y1[m]))
        for a, b in zip(xi[0::2], xi[1::2]):
            n += int(((xc >= a) & (xc <= b)).sum())
    return n * cell * cell


def auto_reach(latex_obj):
    """How far up the base should reach so it meets the whole underside, in mm
    above the lowest point. 0 when the bottom already sits flat. Looks at the
    model's outline at a few heights in its bottom fifth: if the outline at the
    floor is much smaller than it gets a little higher (a tilted or rounded
    underside, a cat sitting on its haunches), it goes up to where the outline
    has nearly filled out."""
    co, _ = _world_tris(latex_obj)
    zmin, span = float(co[:, 2].min()), float(np.ptp(co[:, 2]))
    cell = max(0.5, float(np.ptp(co[:, :2], axis=0).max()) / 200.0)
    levels = [l for l in (0.5, 1, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 25, 30, 40) if l <= max(1.0, 0.2 * span)]
    areas = []
    for l in levels:
        try:
            areas.append(_outline_area(_outer_outline_segs(latex_obj, zmin + l), cell))
        except RuntimeError:
            areas.append(0.0)
    top = max(areas) if areas else 0.0
    if top <= 0 or areas[0] >= 0.5 * top:
        return 0.0
    for l, a in zip(levels, areas):
        if a >= 0.85 * top:
            return float(l)
    return float(levels[-1])


def _widened_base(segs, widen, top, bot, grow=0.0):
    """A solid from z=bot up to z=top whose outline is the given one grown by
    widen mm all round (a rounded offset, worked out on a fine grid so it never
    folds over itself in the tight spots), and flared out by grow at the bottom."""
    lo = segs.reshape(-1, 2).min(0) - widen
    hi = segs.reshape(-1, 2).max(0) + widen
    cell = max(0.4, float((hi - lo).max()) / 400.0)
    pad = int(math.ceil(widen / cell)) + 3
    lo = lo - pad * cell + widen  # widen is already in the pad
    nx = int(math.ceil((hi[0] + widen - lo[0]) / cell)) + pad + 2
    ny = int(math.ceil((hi[1] + widen - lo[1]) / cell)) + pad + 2
    grid = np.zeros((ny, nx), bool)
    xc = lo[0] + (np.arange(nx) + 0.5) * cell
    x1, y1, x2, y2 = segs.T
    for j in range(ny):
        y = lo[1] + (j + 0.5) * cell
        m = (y1 > y) != (y2 > y)
        if not m.any():
            continue
        xi = np.sort(x1[m] + (y - y1[m]) * (x2[m] - x1[m]) / (y2[m] - y1[m]))
        for a, b in zip(xi[0::2], xi[1::2]):
            grid[j, (xc >= a) & (xc <= b)] = True
    r = widen / cell
    R = int(math.ceil(r))
    out = grid.copy()
    for dy in range(-R, R + 1):
        for dx in range(-R, R + 1):
            if (dx or dy) and dx * dx + dy * dy <= r * r:
                out[max(0, dy):ny + min(0, dy), max(0, dx):nx + min(0, dx)] |= \
                    grid[max(0, -dy):ny - max(0, dy), max(0, -dx):nx - max(0, dx)]
    while True:  # cells touching only at a corner would make a pinched solid
        a, b, c, d = out[:-1, :-1], out[:-1, 1:], out[1:, :-1], out[1:, 1:]
        diag = (a & d & ~b & ~c) | (b & c & ~a & ~d)
        if not diag.any():
            break
        out[:-1, 1:] |= diag
        out[1:, :-1] |= diag
    J, I = np.nonzero(out)
    if not len(J):
        raise RuntimeError("Could not find the outline to put a base under.")
    W = nx + 1
    quads = np.stack([J * W + I, J * W + I + 1, (J + 1) * W + I + 1, (J + 1) * W + I], 1)
    used, inv = np.unique(quads, return_inverse=True)
    quads = inv.reshape(-1, 4)
    vx = lo[0] + (used % W) * cell
    vy = lo[1] + (used // W) * cell
    me = bpy.data.meshes.new("ms_tmp_grid")
    me.from_pydata(np.stack([vx, vy, np.full(len(used), top)], 1).tolist(), [], quads.tolist())
    bm = bmesh.new()
    bm.from_mesh(me)
    bpy.data.meshes.remove(me)
    # round off the grid's steps along the edge
    edge_v = [v for v in bm.verts if v.is_boundary]
    for _ in range(4):
        new = {}
        for v in edge_v:
            nb = [e.other_vert(v) for e in v.link_edges if e.is_boundary]
            if len(nb) == 2:
                new[v] = v.co * 0.5 + (nb[0].co + nb[1].co) * 0.25
        for v, p in new.items():
            v.co = p
    # keep only the outline and fill it again (a fill is quick; merging the
    # grid's cells into one face is not)
    rim = set(e for e in bm.edges if e.is_boundary)
    bmesh.ops.delete(bm, geom=bm.faces[:], context="FACES_ONLY")
    bmesh.ops.delete(bm, geom=[e for e in bm.edges if e not in rim], context="EDGES")
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_edges], context="VERTS")
    rim = bm.edges[:]
    bmesh.ops.triangle_fill(bm, use_beauty=True, use_dissolve=False, edges=rim, normal=(0, 0, 1))
    outn = {}
    if grow:
        # each outline point's outward direction (away from the top face),
        # smoothed along the outline so tight spots don't fold over
        for e in rim:
            if len(e.link_faces) != 1:
                continue
            a_, b_ = e.verts[0].co.xy, e.verts[1].co.xy
            n = Vector(((b_ - a_).y, -(b_ - a_).x))
            if n.length < 1e-9:
                continue
            n.normalize()
            if (e.link_faces[0].calc_center_median().xy - (a_ + b_) / 2).dot(n) > 0:
                n = -n
            for v in e.verts:
                outn[v] = outn.get(v, Vector((0, 0))) + n
        nbrs = {v: [e.other_vert(v) for e in v.link_edges if e in rim_set] for v in outn} if (rim_set := set(rim)) else {}
        for _ in range(min(40, max(2, int(grow / cell)))):
            outn = {v: (n + sum((outn.get(w, Vector((0, 0))) for w in nbrs[v]), Vector((0, 0)))) for v, n in outn.items()}
            outn = {v: (n.normalized() if n.length > 1e-9 else n) for v, n in outn.items()}
    ext = bmesh.ops.extrude_edge_only(bm, edges=rim)
    new_v = [g for g in ext["geom"] if isinstance(g, bmesh.types.BMVert)]
    for v in new_v:
        v.co.z = bot
    # fill the bottom while it's the same shape as the top, then flare it
    bottom = [e for e in bm.edges if e.is_boundary]
    bmesh.ops.triangle_fill(bm, use_beauty=True, use_dissolve=False, edges=bottom, normal=(0, 0, 1))
    if grow:
        for v in new_v:
            up = next((e.other_vert(v) for e in v.link_edges if e.other_vert(v) in outn), None)
            if up is not None:
                v.co.x += outn[up].x * grow
                v.co.y += outn[up].y * grow
    bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    obj = _new_obj("ms_tmp_wbase", bm)
    obj.hide_render = True
    return obj


def _underside_base(latex_obj, height, reach=None, widen=0.0, grow=0.0):
    """A base that fills in under the model right up to its underside, however
    uneven or tilted that is, down to a flat bottom height mm below the lowest
    point. Only underside within reach mm of the lowest point is filled (so a
    raised paw or a chin isn't); reach None works it out from the model.
    widen grows it out all round at the height of the nearest underside; grow
    slopes that rim down to the bottom like a flare. Returns (solid, reach)."""
    co, tris = _world_tris(latex_obj)
    zmin = float(co[:, 2].min())
    hgt = float(np.ptp(co[:, 2]))
    bot = zmin - float(height)
    tree = BVHTree.FromPolygons([tuple(v) for v in co], [tuple(t) for t in tris])
    lo, hi = co[:, :2].min(0), co[:, :2].max(0)
    span = float((hi - lo).max())
    cell = max(0.5, span / 300.0, (widen + grow) / 40.0)
    pad = widen + grow + 3 * cell
    lo, hi = lo - pad, hi + pad
    nx, ny = int(math.ceil((hi[0] - lo[0]) / cell)), int(math.ceil((hi[1] - lo[1]) / cell))
    xs, ys = lo[0] + np.arange(nx + 1) * cell, lo[1] + np.arange(ny + 1) * cell
    hz = np.full((ny + 1, nx + 1), np.inf)
    up = Vector((0, 0, 1))
    for j, y in enumerate(ys):
        for i, x in enumerate(xs):
            h = tree.ray_cast(Vector((x + 1.3e-4, y + 2.9e-4, zmin - 1.0)), up)
            if h[0] is not None:
                hz[j, i] = h[0].z
    cz = np.maximum(np.maximum(hz[:-1, :-1], hz[:-1, 1:]), np.maximum(hz[1:, :-1], hz[1:, 1:]))  # each cell's highest corner
    if reach is None:
        # go up until the filled area stops growing much: the whole underside, not what's raised above it
        rs = np.arange(0.5, max(1.5, 0.3 * hgt), 0.5)
        A = np.array([(cz <= zmin + r).sum() for r in rs], float)
        reach = float(rs[-1])
        for k, r in enumerate(rs):
            k5 = min(len(rs) - 1, k + 10)  # 5 mm further up
            if A[k] > 0 and (A[k5] - A[k]) < 0.02 * A[k]:
                reach = float(r)
                break
    cap = zmin + max(0.5, float(reach))
    core_v = hz <= cap
    # grow out from the filled part: each new point takes the height of the nearest one in it
    h = np.where(core_v, hz, np.nan)
    dist = np.where(core_v, 0.0, np.inf)
    reachd = widen + grow
    if reachd > 0:
        rr = reachd / cell
        Rn = int(math.ceil(rr))
        offs = sorted(((dx * dx + dy * dy) ** 0.5 * cell, dy, dx) for dy in range(-Rn, Rn + 1) for dx in range(-Rn, Rn + 1)
                      if 0 < dx * dx + dy * dy <= rr * rr)
        H, Wd = h.shape
        for d, dy, dx in offs:
            ty, tx = slice(max(0, dy), H + min(0, dy)), slice(max(0, dx), Wd + min(0, dx))
            sy, sx = slice(max(0, -dy), H - max(0, dy)), slice(max(0, -dx), Wd - max(0, dx))
            take = core_v[sy, sx] & np.isinf(dist[ty, tx])
            if take.any():
                dist[ty, tx][take] = d
                h[ty, tx][take] = hz[sy, sx][take]
    ok_v = dist <= reachd + 1e-9
    top = np.where(dist <= widen + 1e-9, h, h - (dist - widen) / max(grow, 1e-9) * (h - bot))
    top = np.where(ok_v, np.maximum(top + 0.3, bot + 0.6), np.nan)  # 0.3 into the model so they fuse
    filled = ok_v[:-1, :-1] & ok_v[:-1, 1:] & ok_v[1:, :-1] & ok_v[1:, 1:]
    while True:  # cells touching only at a corner would make a pinched solid
        a, b, c, d = filled[:-1, :-1], filled[:-1, 1:], filled[1:, :-1], filled[1:, 1:]
        diag = (a & d & ~b & ~c) | (b & c & ~a & ~d)
        if not diag.any():
            break
        filled[:-1, 1:] |= diag
        filled[1:, :-1] |= diag
    J, I = np.nonzero(filled)
    if not len(J):
        raise RuntimeError("Could not find the underside to put a base under.")
    # a cell filled by the pinch fix may have a corner with no height: borrow the lowest nearby
    top = np.where(np.isnan(top), bot + 0.6, top)
    Wv = nx + 1
    quads = np.stack([J * Wv + I, J * Wv + I + 1, (J + 1) * Wv + I + 1, (J + 1) * Wv + I], 1)
    used, inv = np.unique(quads, return_inverse=True)
    quads = inv.reshape(-1, 4)
    vy, vx = used // Wv, used % Wv
    verts = np.stack([xs[vx], ys[vy], top[vy, vx]], 1)
    me = bpy.data.meshes.new("ms_tmp_grid")
    me.from_pydata(verts.tolist(), [], quads.tolist())
    bm = bmesh.new()
    bm.from_mesh(me)
    bpy.data.meshes.remove(me)
    edge_v = [v for v in bm.verts if v.is_boundary]
    for _ in range(4):  # round off the grid's steps along the edge
        new = {}
        for v in edge_v:
            nb = [e.other_vert(v) for e in v.link_edges if e.is_boundary]
            if len(nb) == 2:
                q = v.co.xy * 0.5 + (nb[0].co.xy + nb[1].co.xy) * 0.25
                new[v] = q
        for v, q in new.items():
            v.co.x, v.co.y = q.x, q.y
    rim = [e for e in bm.edges if e.is_boundary]
    ext = bmesh.ops.extrude_edge_only(bm, edges=rim)
    for g in ext["geom"]:
        if isinstance(g, bmesh.types.BMVert):
            g.co.z = bot
    bottom = [e for e in bm.edges if e.is_boundary]
    bmesh.ops.triangle_fill(bm, use_beauty=True, use_dissolve=False, edges=bottom, normal=(0, 0, 1))
    bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    obj = _new_obj("ms_tmp_ubase", bm)
    obj.hide_render = True
    return obj, float(reach)


def spout_solid(latex_obj, point, direction, diameter, height, name="ms_tmp_spout"):
    """A round pour spout standing out of the model at point: diameter wide,
    height out from the surface along direction, sunk in far enough to join it
    even on a slope. Returns (solid, the spout's outer end)."""
    d = Vector(direction).normalized()
    r = float(diameter) / 2
    sink = max(float(diameter), 5.0)
    p = Vector(point)
    bm = bmesh.new()
    _cylinder(bm, p + d * (height - sink) / 2, d, r, height + sink, segments=48)
    return _new_obj(name, bm), p + d * height


def add_spout(latex_obj, point, direction, diameter, height):
    """The model with a pour spout joined on. Returns (object, spout record)."""
    co, tris = _world_tris(latex_obj)
    near = BVHTree.FromPolygons(co.tolist(), tris.tolist()).find_nearest(Vector(point))
    if near[0] is None or near[3] > max(2.0, float(diameter) / 4):  # placed before the model was moved or trimmed, say
        raise RuntimeError("The spout does not touch the model there. Place it again on the surface.")
    sp_obj, top = spout_solid(latex_obj, point, direction, diameter, height)
    me = latex_obj.data.copy()
    me.transform(latex_obj.matrix_world)
    work = _new_obj("ms_tmp_spouted", me)
    v0 = _volume(work)
    if _open_edges(work.data):
        bm = bmesh.new()
        bm.from_mesh(work.data)
        bm.from_mesh(sp_obj.data)
        bm.to_mesh(work.data)
        bm.free()
    else:
        vs = _volume(sp_obj)
        _fast_union(work, sp_obj)
        # it must add some of its own volume (a thin vent adds far less than
        # a ten-thousandth of a big model, so that's no test)
        if _volume(work) - v0 <= 0.1 * vs or _open_edges(work.data):
            _remove(sp_obj)
            _remove(work)
            raise RuntimeError("The spout did not join the model cleanly; try Repair mesh first, or move it.")
    _remove(sp_obj)
    rec = {"top": [float(x) for x in top], "dir": [float(x) for x in Vector(direction).normalized()],
           "d": float(diameter), "h": float(height)}
    return work, rec


def _fast_union(target, other):
    """Union two closed solids: Blender's Manifold solver first (seconds on a
    big scan), the careful Exact one only if that comes out wrong."""
    v_need = max(_volume(target), _volume(other)) * 0.999
    m = target.modifiers.new("ms_bool", "BOOLEAN")
    m.operation, m.solver, m.object = "UNION", "MANIFOLD", other
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    me = bpy.data.meshes.new_from_object(target.evaluated_get(dg))
    target.modifiers.clear()
    bm = bmesh.new()
    bm.from_mesh(me)
    ok = len(bm.faces) and abs(bm.calc_volume()) >= v_need and not any(not e.is_manifold for e in bm.edges)
    bm.free()
    if ok:
        old = target.data
        target.data = me
        if old.users == 0:
            bpy.data.meshes.remove(old)
        return target
    bpy.data.meshes.remove(me)
    return _apply_booleans(target, [other], "UNION")


def make_base(latex_obj, height, flare_deg=0.0, shape="outline", margin=5.0, preview=False, reach=0.0, widen=0.0, reach_auto=False):
    """A base under the model itself, height mm below its lowest point.
    "outline" carries the model's outline straight down (flaring out by
    flare_deg), like the pour collar does for the shell. "slab" is a flat
    plinth round the whole footprint, margin mm wider, fused on. When only a
    bit of the model touches the floor, reach (mm above the lowest point) takes
    the base up to meet the rest: the outline is taken at that level, and the
    parts that hang lower are kept. Returns a new object: the model with its
    base, or with preview=True just the base. The model is untouched."""
    height = float(height)
    reach = max(0.0, float(reach or 0))
    if not height > 0:
        raise RuntimeError("Give the base a height first.")
    widen = max(0.0, float(widen or 0))
    if shape != "slab":
        # fill in under the whole underside, however uneven
        grow = math.tan(math.radians(float(flare_deg))) * float(height)
        base, used = _underside_base(latex_obj, height, reach if reach_auto is False else None, widen, grow)
        base["reach"] = used
        if preview:
            return base
        me = latex_obj.data.copy()
        me.transform(latex_obj.matrix_world)
        work = _new_obj("ms_tmp_base", me)
        if _open_edges(work.data):
            # the scan has holes, so a boolean can't be trusted: keep the base as
            # its own overlapping part (slicers merge overlapping parts anyway)
            bm = bmesh.new()
            bm.from_mesh(work.data)
            bm.from_mesh(base.data)
            bm.to_mesh(work.data)
            bm.free()
            _remove(base)
            work["reach"] = used
            return work
        v0 = _volume(work)
        _fast_union(work, base)
        _remove(base)
        if _volume(work) <= v0 * 1.001 or _open_edges(work.data):
            _remove(work)
            raise RuntimeError("The base did not join the model cleanly; try Repair mesh first, or the flat slab.")
        work["reach"] = used
        return work
    if shape != "slab" and (widen > 0 or reach > 0.5):
        # the outline (grown all round, or taken higher up): built as its own
        # solid and fused on, so whatever hangs lower is kept
        co, _ = _world_tris(latex_obj)
        zmin = float(co[:, 2].min())
        top, bot = zmin + max(0.5, reach), zmin - height
        segs = _outer_outline_segs(latex_obj, top)
        base = _widened_base(segs, widen, top, bot, math.tan(math.radians(float(flare_deg))) * (top - bot))
        if flare_deg and _open_edges(base.data):
            print("[mold shell] flared base did not close; making it straight")
            _remove(base)
            base = _widened_base(segs, widen, top, bot, 0.0)
        if preview:
            return base
        me = latex_obj.data.copy()
        me.transform(latex_obj.matrix_world)
        work = _new_obj("ms_tmp_base", me)
        v0 = _volume(work)
        _fast_union(work, base)
        _remove(base)
        if _volume(work) <= v0 * 1.001:
            _remove(work)
            raise RuntimeError("The base did not join the model; try Repair mesh first, or the flat slab.")
        if _open_edges(work.data):
            _remove(work)
            raise RuntimeError("The base did not join the model cleanly; try Repair mesh first, or the flat slab.")
        return work
    if shape != "slab":
        obj = make_pour_extension(latex_obj, height, flare_deg, 1.0, every_outer=True)
        obj.name = "ms_tmp_base"
        return obj
    from mathutils.geometry import convex_hull_2d
    co, _ = _world_tris(latex_obj)
    zmin, span = float(co[:, 2].min()), float(np.ptp(co[:, 2]))
    foot = co[co[:, 2] < zmin + max(1.0, 0.02 * span, reach)][:, :2]
    hull = foot[list(convex_hull_2d([tuple(p) for p in foot]))]
    margin = max(0.0, float(margin))
    if margin > 0:  # round the corners: the footprint grown by a circle
        a = np.linspace(0, 2 * math.pi, 32, endpoint=False)
        ring = np.stack([np.cos(a), np.sin(a)], -1) * margin
        pts = (hull[:, None, :] + ring[None]).reshape(-1, 2)
        hull = pts[list(convex_hull_2d([tuple(p) for p in pts]))]
    c = hull.mean(0)
    top, bot = zmin + max(0.5, reach), zmin - height
    grow = math.tan(math.radians(float(flare_deg))) * (top - bot)
    bm = bmesh.new()
    up = [bm.verts.new((p[0], p[1], top)) for p in hull]
    dn = []
    for p in hull:
        d = p - c
        L = float(np.hypot(*d))
        q = p + (d / L * grow if L > 1e-9 else 0)
        dn.append(bm.verts.new((q[0], q[1], bot)))
    n = len(hull)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((up[i], up[j], dn[j], dn[i]))
    bm.faces.new(up)
    bm.faces.new(dn[::-1])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    slab = _new_obj("ms_tmp_slab", bm)
    slab.hide_render = True
    if preview:
        return slab
    me = latex_obj.data.copy()
    me.transform(latex_obj.matrix_world)
    work = _new_obj("ms_tmp_base", me)
    _fast_union(work, slab)
    _remove(slab)
    if _open_edges(work.data):
        _remove(work)
        raise RuntimeError("The slab did not join the model cleanly; try Repair mesh first, or the outline base.")
    return work


INSERT_NEEDS_BOX = "The silicone insert needs the Box shell style. Switch Shell style to Box on the Settings tab, or turn the insert off."
on_piece = None  # optional callback(k, n) while pieces are cut; (None, n) when done
on_carve = None  # optional callback() before the latex is cut out of the whole shell
on_plane = None  # optional callback(g, n) before each test-slice carve in build_test_slices


def _slab(centre, normal, thickness, size, name="ms_tmp_slab"):
    """A thin block, `thickness` through, centred on `centre` and square to `normal`."""
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co = Vector((v.co.x * size, v.co.y * size, v.co.z * thickness))
    rot = Vector((0, 0, 1)).rotation_difference(Vector(normal).normalized()).to_matrix().to_4x4()
    obj = _new_obj(name, bm, matrix=Matrix.Translation(Vector(centre)) @ rot)
    obj.hide_render = True
    return obj


def _band(obj, normal, d, half, name="ms_tmp_band"):
    """Just the part of obj within `half` of the plane n.x = d, closed off flat
    on both sides. Carving a test slice out of this instead of the whole scan
    gives the same slice in a fraction of the time. None if it won't close."""
    n = Vector(normal).normalized()
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.transform(obj.matrix_world)
    for off, outer in ((d + half, True), (d - half, False)):
        res = bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], dist=1e-7,
                                     plane_co=n * off, plane_no=n, clear_outer=outer, clear_inner=not outer)
        rim = [e for e in res["geom_cut"] if isinstance(e, bmesh.types.BMEdge) and e.is_valid and e.is_boundary]
        if rim:
            bmesh.ops.triangle_fill(bm, use_beauty=True, use_dissolve=False, edges=rim, normal=n if outer else -n)
    ok = bool(bm.faces) and all(e.is_manifold for e in bm.edges)
    if ok:
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        return _new_obj(name, bm)
    bm.free()
    return None


def _offset_solid(obj, dist, voxel, name="ms_tmp_offset", merge=0.1):
    """The solid grown out by dist all round (an even offset that never folds
    over itself), worked out on a voxel grid of the given size. Smooth and
    closed; the fine detail of the scan is softened to about one voxel. merge:
    how readily flat parts are joined into bigger triangles (fewer, less exact)."""
    ng = bpy.data.node_groups.new("ms_offset", "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    gi, go = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")
    sdf, g2m = ng.nodes.new("GeometryNodeMeshToSDFGrid"), ng.nodes.new("GeometryNodeGridToMesh")
    sdf.inputs["Voxel Size"].default_value = voxel
    sdf.inputs["Band Width"].default_value = int(math.ceil(abs(dist) / voxel)) + 3
    g2m.inputs["Threshold"].default_value = dist
    g2m.inputs["Adaptivity"].default_value = merge
    ng.links.new(gi.outputs[0], sdf.inputs["Mesh"])
    ng.links.new(sdf.outputs[0], g2m.inputs["Grid"])
    ng.links.new(g2m.outputs[0], go.inputs[0])
    me = obj.data.copy()
    me.transform(obj.matrix_world)
    tmp = _new_obj("ms_tmp_offsrc", me)
    m = tmp.modifiers.new("ms_offset", "NODES")
    m.node_group = ng
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    out = bpy.data.meshes.new_from_object(tmp.evaluated_get(dg))
    _remove(tmp)
    bpy.data.node_groups.remove(ng)
    res = _new_obj(name, out)
    res.hide_render = True
    if not len(out.polygons):
        _remove(res)
        raise RuntimeError("Could not grow the shell around the scan. Try Repair mesh on the Scan tab.")
    return res


def _section_prism(obj, ez, at, lo, hi, name="ms_tmp_prism"):
    """The cross-section of the solid obj at height `at` along ez, run
    straight up and down from lo to hi: a prism the shape of that slice.
    None if the slice is empty."""
    ez = Vector(ez).normalized()
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.transform(obj.matrix_world)
    res = bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], dist=1e-7,
                                 plane_co=ez * at, plane_no=ez, clear_outer=True)
    rim = [e for e in res["geom_cut"] if isinstance(e, bmesh.types.BMEdge) and e.is_valid and e.is_boundary]
    cap = bmesh.ops.triangle_fill(bm, use_beauty=True, use_dissolve=False, edges=rim, normal=ez)["geom"] if rim else []
    cap = [f for f in cap if isinstance(f, bmesh.types.BMFace)]
    if not cap:
        bm.free()
        return None
    out = bmesh.new()
    lift = lambda co, h: out.verts.new(co + ez * (h - co.dot(ez)))
    bot, top = {}, {}
    for f in cap:
        for v in f.verts:
            if v not in bot:
                bot[v], top[v] = lift(v.co, lo), lift(v.co, hi)
    capset = set(cap)
    for f in cap:
        vs = list(f.verts)
        if f.normal.dot(ez) < 0:
            vs.reverse()
        out.faces.new([top[v] for v in vs])
        out.faces.new([bot[v] for v in reversed(vs)])
        for a, b in zip(vs, vs[1:] + vs[:1]):
            e = bm.edges.get((a, b))
            if e is not None and sum(1 for g in e.link_faces if g in capset) == 1:
                out.faces.new([bot[a], bot[b], top[b], top[a]])
    bm.free()
    bmesh.ops.remove_doubles(out, verts=out.verts[:], dist=1e-9)
    bmesh.ops.recalc_face_normals(out, faces=out.faces[:])
    if not all(e.is_manifold for e in out.edges):
        out.free()
        return None
    return _new_obj(name, out)


def _pour_stand(outer, p, ez, top, t, voxel, mm, report):
    """A skirt ring for pouring upside down: a tube that drops straight from
    the shell to the bench beyond the shell's tip, the shape of the shell's
    own cross-section where it starts, so it never reaches out past the
    shell. top: the latex's highest point along ez. Returns (solid, the
    skirt's middle height) or (None, None)."""
    H = p.get("stand_h_mm", 0) * mm
    if H <= 0:
        return None, None
    wall = max(0.8 * mm, p.get("stand_wall_mm", 3.0) * mm)
    bench = top + t + max(0.0, p.get("stand_lift_mm", 0.0)) * mm
    oz = _world_tris(outer)[0] @ np.array(ez)
    at = max(bench - H, float(oz.min()) + t + mm)
    if bench - at < 2 * wall:
        report["stand_note"] = "The pour stand was too short to build; make Stand height bigger."
        return None, None
    skirt = _section_prism(outer, ez, at, at - wall, bench, "ms_tmp_stand")
    tall = _section_prism(outer, ez, at, at - 4 * wall, bench + 4 * wall, "ms_tmp_standin")
    if skirt is None or tall is None:
        for o in (skirt, tall):
            if o is not None:
                _remove(o)
        report["stand_note"] = "Could not fit a pour stand to this shell."
        return None, None
    hollow = _offset_solid(tall, -wall, voxel, "ms_tmp_standhollow")
    _remove(tall)
    _fast_bool(skirt, hollow, "DIFFERENCE")
    _remove(hollow)
    report["stand_mm"] = round((bench - at) / mm, 1)
    return skirt, (at + bench) / 2


def _surface(me):
    """The mesh's surface area, counted over its triangles."""
    me.calc_loop_triangles()
    ar = np.empty(len(me.loop_triangles), dtype=np.float64)
    me.loop_triangles.foreach_get("area", ar)
    return float(ar.sum())


def _fast_bool(target, other, op):
    """A boolean with Blender's Manifold solver (quick on big meshes), checked;
    the careful Exact one if the result doesn't add up. A big flat face with a
    hole in it (a contour piece's seam) can come back tiled right across the
    hole: a film with no thickness, closed and of the right volume. No boolean
    has more surface than its two solids together, so that gives it away; cut
    into triangles first, the same face comes out right."""
    (v0, s0, fit), (v1, s1, fits) = _sound(target), _sound(other)
    if not (fit and fits):  # it would be refused
        return _apply_booleans(target, [other], op)
    most = s0 + s1
    whole = target.data
    for again in (False, True):
        if again:
            bm = bmesh.new()
            bm.from_mesh(whole)
            bmesh.ops.triangulate(bm, faces=bm.faces[:])
            target.data = bpy.data.meshes.new(whole.name)
            bm.to_mesh(target.data)
            bm.free()
        m = target.modifiers.new("ms_bool", "BOOLEAN")
        m.operation, m.solver, m.object = op, "MANIFOLD", other
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        me = bpy.data.meshes.new_from_object(target.evaluated_get(dg))
        target.modifiers.clear()
        if again:
            cut, target.data = target.data, whole
            bpy.data.meshes.remove(cut)
        vol, surface, closed = _facts(me)
        film = surface > most * 1.001
        ok = closed and not film and (vol >= max(v0, v1) * 0.999 if op == "UNION" else
                                      vol <= v0 * 1.0001 if op == "DIFFERENCE" else vol <= min(v0, v1) * 1.0001)
        if ok:
            target.data = me
            if whole.users == 0:
                bpy.data.meshes.remove(whole)
            return target
        bpy.data.meshes.remove(me)
        if not film:
            break
        print("[mold shell] a boolean left a film across a hole, retrying")
    return _apply_booleans(target, [other], op)


def _join_all(target, others):
    """All of these solids joined to the target in one go, which is far quicker
    than one by one on a big mesh; one by one if that doesn't come out closed.
    The others are gone afterwards. Returns the target's (volume, surface, closed)."""
    if others:
        before, whole, fit = _sound(target), target.data, all([_sound(o)[2] for o in others])
        col = bpy.data.collections.new("ms_tmp_join")
        for o in others:
            col.objects.link(o)
        m = target.modifiers.new("ms_bool", "BOOLEAN")
        m.operation, m.solver, m.operand_type, m.collection = "UNION", "MANIFOLD", "COLLECTION", col
        bpy.context.view_layer.update()
        me = bpy.data.meshes.new_from_object(target.evaluated_get(bpy.context.evaluated_depsgraph_get()))
        target.modifiers.clear()
        bpy.data.collections.remove(col)
        now = _facts(me)
        if fit and before[2] and now[2] and now[0] >= before[0] * 0.999 and now[1] <= (before[1] + sum(_surface(o.data) for o in others)) * 1.001:
            target.data = me
            if whole.users == 0:
                bpy.data.meshes.remove(whole)
        else:
            bpy.data.meshes.remove(me)
            for o in sorted(others, key=lambda o: len(o.data.polygons)):
                _fast_bool(target, o, "UNION")
            now = _facts(target.data)
        for o in list(others):
            _remove(o)
        return now
    return _facts(target.data)


def _contour_outer(work, p, planes, scopes, R, box, mm, report):
    """The outside of a contour shell, before the latex is carved out of it:
    the scan grown by the shell thickness, a strip along each seam standing out
    further, a flat foot round the base opening, trimmed flat at the bottom,
    with a notch for the cord at the tip of the strips every so often up each
    seam. Where the parting line follows the shape (bending), so do its strips.
    Returns the solid and the places for alignment bumps."""
    t = p["contour_mm"] * mm
    W = p["strip_w_mm"] * mm
    st = p["strip_t_mm"] * mm
    F = p["foot_mm"] * mm
    gap = max(10.0, p["notch_gap_mm"]) * mm
    rc = (p["hole_d_mm"] / 2 + 0.4) * mm  # the cord, with a little room
    x0, y0, z0, x1, y1, z1 = box
    co, _ = _world_tris(work)
    span = float(np.ptp(co, axis=0).max())
    voxel = max(0.4 * mm, span / 450.0)
    big = span * 4 + 20 * (t + W + F)
    ez = R.col[2].normalized()
    lo, hi = co.min(0) - (t + W + F + 10 * mm), co.max(0) + (t + W + F + 10 * mm)

    outer = _offset_solid(work, t, voxel, "ms_tmp_outer")
    steep = []
    if planes:
        slabs = None
        for (pt, n, _), scope in zip(planes, scopes):
            pt, n = Vector(pt), Vector(n).normalized()
            b = bent(pt, n)
            if b is None:
                s = _slab(pt, n, 2 * st, big, name="ms_tmp_strip")
            else:
                c = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]) @ b[0].R.T
                s = b[0].layer(c.min(0)[:2], c.max(0)[:2], -st, st, "ms_tmp_strip")
            if scope:
                reg = _region(scope, lo, hi)
                _fast_bool(s, reg, "INTERSECT")
                _remove(reg)
            if slabs is None:
                slabs = s
            else:
                _fast_bool(slabs, s, "UNION")
                _remove(s)
            u = n.cross(ez)
            if u.length > 0.5:  # a seam that runs up the side: cords go round it
                steep.append((pt, n, u.normalized(), scope))
        if slabs is not None and len(slabs.data.polygons):
            wide = _offset_solid(work, t + W, voxel, "ms_tmp_wide")
            _fast_bool(wide, slabs, "INTERSECT")
            _fast_bool(outer, wide, "UNION")
            _remove(wide)
        if slabs is not None:
            _remove(slabs)
    if F > 0:
        footslab = _slab(R @ Vector(((x0 + x1) / 2, (y0 + y1) / 2, z0 + t / 2)), ez, t, big, name="ms_tmp_foot")
        foot = _offset_solid(work, t + F, voxel, "ms_tmp_footw")
        _fast_bool(foot, footslab, "INTERSECT")
        _fast_bool(outer, foot, "UNION")
        _remove(foot)
        _remove(footslab)
    # flat and open at the bottom, like the box
    floor = _halfspace(R @ Vector((0, 0, z0)), ez, big)
    _fast_bool(outer, floor, "INTERSECT")
    _remove(floor)
    # the skirt ring it stands on upside down for the pour
    stand, stand_mid = _pour_stand(outer, p, ez, float((co @ np.array(ez)).max()), t, voxel, mm, report)
    if stand is not None:
        _fast_bool(outer, stand, "UNION")
        _remove(stand)

    # notches at the strip tips, and places for the alignment bumps between them
    zf = co @ np.array(ez)
    oco, otris = _world_tris(outer)
    otree = BVHTree.FromPolygons([tuple(v) for v in oco], [tuple(x) for x in otris])

    def tip(origin, d):
        """Where a line in the seam plane, coming in along d, first meets the
        outside of the shell: the very tip of the strip."""
        h = otree.ray_cast(origin - d * big, d, 2 * big)
        return h[0]

    def tip_bent(origin, d, on):
        """The same along a seam that follows the shape: the line comes in on that surface, step by step."""
        def deep(s):
            q = on(origin + d * s)
            h = otree.find_nearest(q)
            return (q - h[0]).dot(h[1]) < 0
        s, step = -(span + t + W + F), 0.5 * mm
        while s < span and not deep(s):
            s += step
        if s >= span:
            return None
        a, b = s - step, s
        for _ in range(8):
            m = (a + b) / 2
            a, b = (a, m) if deep(m) else (m, b)
        return on(origin + d * b)

    bm = bmesh.new()
    notches, bumps = 0, []
    in_scope = lambda q, scope: all(past_cut(np.array([q]), sp, Vector(sn).normalized())[0] >= -mm for sp, sn in scope)
    straight = tip
    for pt, n, u, scope in steep:
        w = u.cross(n).normalized()
        if w.dot(ez) < 0:
            w = -w
        c, tip = past_cut(co, pt, n), straight
        near = np.abs(c) < 2.0 * mm
        on = lambda q: q  # noqa: E731
        if bent(pt, n):
            on = lambda q, pt=pt, n=n: q - n * float(past_cut(np.array([q]), pt, n)[0])  # noqa: E731
            tip = lambda q, d, on=on: tip_bent(q, d, on)  # noqa: E731
        if not near.any():
            continue
        top = float(zf[near].max())
        a_all = (co - np.array(pt)) @ np.array(u)

        def at_level(L):
            sel = near & (np.abs(zf - L) < 2.0 * mm)
            if not sel.any():
                return None
            return float(a_all[sel].min()), float(a_all[sel].max())

        def on_plane(a, L):
            b = (L - ez.dot(pt)) / w.dot(ez)
            return pt + u * a + w * b

        levels = []
        L = z0 + t + gap * 0.5
        while L < top - gap * 0.25:
            levels.append(L)
            L += gap
        for i, L in enumerate(levels):
            ext = at_level(L)
            if ext is None:
                continue
            for a_ext, sgn in ((ext[1], 1), (ext[0], -1)):
                q = tip(on_plane(a_ext, L), -u * sgn)
                if q is None:
                    continue
                q = on(q - u * sgn * 0.3 * rc)  # the cord sits in a U open to the outside
                if scope and not in_scope(q, scope):
                    continue
                _cylinder(bm, q, n, rc, 2 * st + 4 * mm)
                notches += 1
            # an alignment bump half way to the next notch
            Lb = L + gap / 2
            extb = at_level(Lb) if Lb < top - t else None
            if extb is not None and p.get("bump_r_mm", 0) > 0:
                for a_ext, sgn in ((extb[1], 1), (extb[0], -1)):
                    q = tip(on_plane(a_ext, Lb), -u * sgn)
                    if q is None:
                        continue
                    q = on(q - u * sgn * (W * 0.5))  # half way across the strip
                    if not scope or in_scope(q, scope):
                        bumps.append((tuple(q), tuple(n)))
        if stand_mid is not None:
            # one round the skirt, in place of the cord over the top
            for sgn in (1, -1):
                q = tip(on_plane(0.0, stand_mid), -u * sgn)
                if q is None:
                    continue
                q = on(q - u * sgn * 0.3 * rc)
                if scope and not in_scope(q, scope):
                    continue
                _cylinder(bm, q, n, rc, 2 * st + 4 * mm)
                notches += 1
            continue
        # one at the top for a cord over the top
        i_top = int(np.argmax(np.where(near, zf, -np.inf)))
        q = Vector(co[i_top])
        q = on(q) if bent(pt, n) else q - n * (q - pt).dot(n)
        q = tip(q, -ez)
        if q is not None:
            q = on(q - ez * 0.3 * rc)
        if q is not None and (not scope or in_scope(q, scope)):
            _cylinder(bm, q, n, rc, 2 * st + 4 * mm)
            notches += 1
    if notches:
        cut = _new_obj("ms_tmp_notches", bm)
        _fast_bool(outer, cut, "DIFFERENCE")
        _remove(cut)
    else:
        bm.free()
    report["notches"] = notches
    report["contour_mm"] = p["contour_mm"]
    return outer, bumps


def _add_bumps(pieces, bumps, r, clear, mm):
    """Where a strip meets the next piece's strip: a round bump on one, a
    socket a little bigger in the other, so the pieces only go together one way."""
    def bvh(o):
        b = bmesh.new()
        b.from_mesh(o.data)
        b.transform(o.matrix_world)
        t = BVHTree.FromBMesh(b)
        b.free()
        return t

    def inside(tree, q):
        n, o, d = 0, Vector(q) + Vector((1.3e-3, 2.9e-3, 0)) * mm, Vector((0.01, 0.02, 1)).normalized()
        for _ in range(60):
            h = tree.ray_cast(o, d)
            if h[0] is None:
                break
            n += 1
            o = h[0] + d * 2e-3 * mm  # less is lost to rounding on a tall model
        return n % 2 == 1

    TILT = Matrix.Rotation(math.radians(11.3), 4, Vector((0.31, 0.52, 0.79)).normalized())
    trees = [bvh(o) for o in pieces]
    spots = []  # (point, piece with the bump, piece with the socket)
    for q, n in bumps:
        q, n = Vector(q), Vector(n)
        a = next((i for i, t in enumerate(trees) if inside(t, q + n * (r + mm))), None)
        b = next((i for i, t in enumerate(trees) if inside(t, q - n * (r + mm))), None)
        if a is None or b is None or a == b:
            continue
        spots.append((q, a, b))  # the piece on the + side gets the bump, poking into the - side

    def apply(o, ks, radius, op):
        """These bumps (or sockets) on o, as long as o stays closed; one at a
        time if all together won't go. Returns the ones that went on."""
        def tryit(group):
            bm = bmesh.new()
            for k in group:
                # turned an odd amount, so no ring of the sphere's points lies
                # exactly on the cut face it straddles (points right on it make
                # slivers the boolean can't close)
                bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=12, radius=radius,
                                          matrix=Matrix.Translation(spots[k][0]) @ TILT)
            tool = _new_obj("ms_tmp_bumps", bm)
            keep, before = o.data.copy(), _welded_open_edges(o.data)
            _fast_bool(o, tool, op)
            _remove(tool)
            if os.environ.get("GS_DEBUG_SPLIT"):
                print("[dbg] bumps", o.name, op, len(group), "open", before, "->", _welded_open_edges(o.data))
            if _welded_open_edges(o.data) <= before:
                bpy.data.meshes.remove(keep)
                return True
            old = o.data
            o.data = keep  # it opened the piece up (a bump in a thin bit): leave it off
            if old.users == 0:
                bpy.data.meshes.remove(old)
            return False
        if not ks or tryit(ks):
            return list(ks)
        return [k for k in ks if len(ks) > 1 and tryit([k])]

    # sockets first: a bump only goes on where its socket did
    ok = set()
    for i, o in enumerate(pieces):
        ok |= set(apply(o, [k for k, (_, _, b) in enumerate(spots) if b == i], r + clear, "DIFFERENCE"))
    used = 0
    for i, o in enumerate(pieces):
        used += len(apply(o, [k for k, (_, a, _) in enumerate(spots) if a == i and k in ok], r, "UNION"))
    return used


def _channel_room(u, v, D, floor):
    """How far in from the box's corner edge a channel's middle can sit and
    still be D from the cavity along its whole length. u, v: the ends of the
    cavity's edges, n x 2, as seen looking along the channel: u in from the
    corner edge, v up from the channel's middle. floor: the shell's open face,
    on v; what's below it isn't in the shell. inf when nothing is near.

    Seen that way the channel is a dot, and the cavity comes closest at the
    edge of its outline, so checking the edges covers every point. Beyond the
    channel's ends the box's own wall already keeps the distance."""
    lo = max(-D, floor)
    flip = v[:, 0] > v[:, 1]
    u, v = np.where(flip[:, None], u[:, ::-1], u), np.where(flip[:, None], v[:, ::-1], v)
    near = (v[:, 1] > lo) & (v[:, 0] < D)
    if lo >= D or not near.any():
        return math.inf
    (u0, u1), (v0, v1) = u[near].T, v[near].T
    dv = v1 - v0
    m = np.divide(u1 - u0, dv, out=np.zeros_like(dv), where=dv > 1e-12)
    a, b = np.maximum(v0, lo), np.minimum(v1, D)
    at = lambda w: u0 + m * (w - v0) - np.sqrt(np.maximum(D * D - w * w, 0.0))
    touch = np.clip(-m * D / np.sqrt(1 + m * m), a, b)  # where a circle D round the channel first meets the edge
    level = np.minimum(u0, u1) - np.sqrt(np.maximum(D * D - v0 * v0, 0.0))
    return float(np.where(dv > 1e-12, np.minimum(np.minimum(at(a), at(b)), at(touch)), level).min())


def _place_channels(local, tris, box, zs, r, edge, wall, mm, skip):
    """Where each bungee channel goes: [(sx, sy, z, a)], a being how far its
    middle sits in from the box's corner edge; how far every side of the box
    has to move out for them; and whether any corner lacks the room, a cut
    through the channel there or not. A channel sits where the settings put it
    unless that leaves less than the wall to the cavity somewhere along it;
    then it moves out, toward the corner. When the corner has no room for that
    (a model that fills its box right into the corners), the box grows by what
    is missing: a smaller hole wouldn't take the cord, and leaving the channels
    out would leave nothing to strap the shell with. All four sides grow
    alike, so the middle of the box, which the insert's holder turns about,
    stays put. skip(sx, sy, z, a, grow) says a cut runs through a channel; one
    of those isn't made, so it doesn't move anything."""
    x0, y0, z0, x1, y1, z1 = box
    want, least, D = edge + r, min(edge, CHANNEL_EDGE_MIN_MM * mm) + r, r + wall
    rooms, grow, tight = {}, 0.0, False
    for sx in (-1, 1):
        for sy in (-1, 1):
            u = ((x1 - local[:, 0] if sx > 0 else local[:, 0] - x0) + (y1 - local[:, 1] if sy > 0 else local[:, 1] - y0)) / math.sqrt(2)
            t = tris[u[tris].min(axis=1) < want + D]  # the rest is too far in to matter
            e = np.vstack([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]])
            for z in zs:
                room = _channel_room(u[e], local[e, 2] - z, D, z0 - z) if len(e) else math.inf
                rooms[sx, sy, z] = room
                tight |= room < least
                if room < least and not skip(sx, sy, z, least, (least - room) / math.sqrt(2)):
                    grow = max(grow, (least - room) / math.sqrt(2))
    if grow:
        grow = math.ceil(grow / mm * 10 - 1e-6) / 10 * mm
    out = []
    for (sx, sy, z), room in rooms.items():
        room += grow * math.sqrt(2)
        a = want if room > want - 0.01 * mm else max(room, least)
        out.append((sx, sy, z, a))
    return out, grow, tight


def _shell_setup(latex_obj, p, planes, cuts, frame, report):
    """The box, its axes and the bungee channels, before anything is carved.
    build_shell and build_test_slices both start here, so a slice printed on
    its own matches the shell built later."""
    mm = _mm_to_bu(latex_obj, p["units"])
    wall = p["wall_mm"] * mm
    r = p["hole_d_mm"] * mm / 2
    edge = p["hole_edge_mm"] * mm

    # --- box in the cut-aligned frame
    if frame is not None:
        ex = Vector(frame[0]).normalized()
        ey = Vector(frame[1]).normalized()
        R = Matrix((ex, ey, ex.cross(ey).normalized())).transposed()
    else:
        R = _box_frame(planes)        # columns ex, ey, ez
    Rinv = R.transposed()
    # pour collar: build around an extended copy of the latex
    work = latex_obj
    if p.get("pour_extend_mm"):
        work = make_pour_extension(latex_obj, p["pour_extend_mm"], p.get("pour_flare_deg", 0.0), mm)
        report["pour_extend_mm"] = p["pour_extend_mm"]
    co, tris = _world_tris(work)
    local = co @ np.array(Rinv).T
    lo, hi = local.min(0), local.max(0)
    x0, y0 = lo[0] - wall, lo[1] - wall
    x1, y1 = hi[0] + wall, hi[1] + wall
    z0, z1 = lo[2] + p["bottom_trim_mm"] * mm, hi[2] + wall
    frame4 = R.to_4x4()

    # --- 45 degree bungee channels at the 4 vertical corners
    n_h = int(p["holes_per_corner"])
    zs = [z0 + (z1 - z0) * (i + 0.5) / n_h for i in range(n_h)]
    if p.get("channel_pairs"):
        g = p.get("pair_gap_mm", 10.0) * mm / 2
        zs = [z + s for z in zs for s in (-g, g)]
    world_planes = [(Vector(pt), Vector(nn)) for pt, nn, _ in planes]
    scopes = [[(Vector(sp), Vector(sn).normalized()) for sp, sn in (c[2] or [])] for c in cuts] if cuts is not None \
        else [[] for _ in planes]
    contour = str(p.get("shell_style", "BOX")).upper() == "CONTOUR"

    def channel(sx, sy, z, a, grow=0.0):
        """Middle, direction and length of a channel whose middle is a from the corner edge."""
        c = math.sqrt(2) * a           # centreline offset along each face from the corner edge
        cx, cy = x1 + grow if sx > 0 else x0 - grow, y1 + grow if sy > 0 else y0 - grow
        return Vector((cx - sx * c / 2, cy - sy * c / 2, z)), Vector((sx, -sy, 0)).normalized(), c * math.sqrt(2) + 6 * r

    def cut_through(*at):
        """Would a cut slice through this channel?"""
        centre_l, dir_l, length = channel(*at)
        centre_w, dir_w, half = R @ centre_l, R @ dir_l, length / 2
        for (pt, nn), scope in zip(world_planes, scopes):
            da, db, dc = (float(past_cut(np.array([q[:]]), pt, nn)[0]) for q in (centre_w - dir_w * half, centre_w + dir_w * half, centre_w))
            if da * db < 0 or min(abs(da), abs(db), abs(dc)) < r + mm:
                # a cut that only splits one piece matters only inside that piece
                x = centre_w - dir_w * half + dir_w * (2 * half) * (da / (da - db)) if da * db < 0 else centre_w
                if all((x - sp).dot(sn) >= -(r + mm) for sp, sn in scope):
                    return True
        return False

    placed, grow, tight = ([], 0.0, False) if contour or not zs else \
        _place_channels(local, np.asarray(tris), (x0, y0, z0, x1, y1, z1), zs, r, edge, wall, mm, cut_through)
    x0, y0, x1, y1 = x0 - grow, y0 - grow, x1 + grow, y1 + grow
    report["corners_tight"] = tight
    if grow:
        report["box_grown_mm"] = round(grow / mm, 1)  # every side
    bm = bmesh.new()
    hole_count, moved, rims = 0, [], []
    for sx, sy, z, a in placed:
        if cut_through(sx, sy, z, a):
            report["skipped_channels"] += 1
            continue
        centre_l, dir_l, length = channel(sx, sy, z, a)
        _cylinder(bm, centre_l, dir_l, r, length)
        hole_count += 1
        if a < edge + r:
            moved.append(edge + r - a)
        # points all round the channel, every 2 mm or so along the part inside the box
        side = dir_l.cross(Vector((0, 0, 1)))
        n = max(2, int(2 * a / (2 * mm)))
        rims += [centre_l + dir_l * (a * (2 * i / n - 1)) + (side * math.cos(w) + Vector((0, 0, math.sin(w)))) * r
                 for i in range(n + 1) for w in np.linspace(0, 2 * math.pi, 16, endpoint=False)]
    holes = _new_obj("ms_tmp_holes", bm, matrix=frame4) if hole_count else None
    report["channels"] = hole_count
    if moved:
        report["moved_channels"] = len(moved)
        report["channel_moved_mm"] = round(max(moved) / mm, 1)
        report["channel_edge_mm"] = round((edge - max(moved)) / mm, 1)

    # clearance check: the whole length of every channel, against the cavity
    if holes is not None:
        bvh = BVHTree.FromPolygons(co.tolist(), tris.tolist())
        worst = min(bvh.find_nearest(R @ q)[3] for q in rims)
        report["channel_clearance_mm"] = round(worst / mm, 2)
    report["box_mm"] = [round(float(v) / mm, 1) for v in (x1 - x0, y1 - y0, z1 - z0)]
    outer, bumps = None, []
    if contour:
        if p.get("insert"):
            raise RuntimeError(INSERT_NEEDS_BOX)
        outer, bumps = _contour_outer(work, p, planes, scopes, R, (x0, y0, z0, x1, y1, z1), mm, report)
        oco, _ = _world_tris(outer)
        olo, ohi = (oco @ np.array(Rinv).T).min(0), (oco @ np.array(Rinv).T).max(0)
        report["box_mm"] = [round(float(v) / mm, 1) for v in (ohi - olo)]
        report["shell_style"] = "CONTOUR"

    # silicone insert: the shell gets a twist-lock slot at each corner of its open face
    locks = None
    if p.get("insert"):
        import insert as ins
        spec = ins.spec_from(p["insert"])
        ins.check(spec)
        box = (x0 / mm, y0 / mm, z0 / mm, x1 / mm, y1 / mm, z1 / mm)
        locks = ins.lock_cutters(spec, box, frame4 @ Matrix.Scale(mm, 4))
        L = ins.layout(spec, box)
        if zs:
            report["lock_channel_gap_mm"] = round(min(zs) / mm - r / mm - L["pocket_hi"], 1)
    report["box_frame"] = [float(v) / mm for v in (x0, y0, z0, x1, y1, z1)]
    report["frame_R"] = [list(row) for row in R]
    return dict(mm=mm, wall=wall, r=r, R=R, zs=[] if contour else zs, co=co, work=work, holes=holes, locks=locks,
                box=(x0, y0, z0, x1, y1, z1), frame4=frame4, outer=outer, bumps=bumps, spouts=p.get("spouts") or [])


def _cut_latex(shell, latex):
    """Cut the whole latex out of the shell. The Exact solver takes most of an
    hour over a scan of a few hundred thousand triangles, and _fast_bool
    seconds. That one takes what two bodies share out twice, so where they
    can't be joined first the Exact solver does it after all."""
    if callable(on_carve):
        on_carve()
    body = solid_copy(latex, "ms_tmp_latex")
    if buried(*_world_tris(body)).any():
        _apply_booleans(shell, [latex], "DIFFERENCE")
    else:
        _fast_bool(shell, body, "DIFFERENCE")
    _remove(body)


def _carve(ctx, clip=None, name="ms_tmp_shell"):
    """The box minus the latex and the channels. clip=(centre, normal,
    thickness) first trims the box to that slab, so only a test slice's worth
    of shell is carved."""
    x0, y0, z0, x1, y1, z1 = ctx["box"]
    if ctx.get("outer") is not None:
        shell = _new_obj(name, ctx["outer"].data.copy())
    else:
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        for v in bm.verts:
            v.co = Vector((x0 if v.co.x < 0 else x1, y0 if v.co.y < 0 else y1, z0 if v.co.z < 0 else z1))
        shell = _new_obj(name, bm, matrix=ctx["frame4"])
    if clip is not None:
        slab = _slab(clip[0], clip[1], clip[2], max(x1 - x0, y1 - y0, z1 - z0) * 4 + 1)
        _apply_booleans(shell, [slab], "INTERSECT")
        _remove(slab)
        if not len(shell.data.polygons):
            return shell
    band = None
    if clip is not None:  # only the latex near the slice matters
        n = Vector(clip[1]).normalized()
        band = _band(ctx["work"], n, Vector(clip[0]).dot(n), clip[2] / 2 + 2.0 * ctx["mm"])
    spouts = None
    if ctx.get("spouts"):
        bm = bmesh.new()
        far = max(x1 - x0, y1 - y0, z1 - z0) * 3 + 10 * ctx["mm"]
        for s in ctx["spouts"]:
            d = Vector(s["dir"]).normalized()
            top = Vector(s["top"]) * ctx["mm"]
            _cylinder(bm, top + d * (far / 2 - 1.0 * ctx["mm"]), d, s["d"] / 2 * ctx["mm"], far, segments=48)
        spouts = _new_obj("ms_tmp_spoutholes", bm)
    small = [o for o in (ctx["holes"], ctx.get("locks"), spouts) if o]
    if band is not None:
        _apply_booleans(shell, [band] + small, "DIFFERENCE")
    else:
        if small:
            _apply_booleans(shell, small, "DIFFERENCE")
        _cut_latex(shell, ctx["work"])
    if spouts is not None:
        _remove(spouts)
    if band is not None:
        _remove(band)
    # tidy the shell before cutting it up: triangles only, no doubled
    # vertices or back-to-back faces, so each piece's boolean starts clean
    # (and the tidying mustn't open it up: an open shell can only be cut with
    # the Exact solver, and every piece it touches comes out open too)
    open_before = _open_edges(shell.data)
    bm = bmesh.new()
    bm.from_mesh(shell.data)
    bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="BEAUTY", ngon_method="BEAUTY")
    if bm.verts:
        span = max(max(v.co[i] for v in bm.verts) - min(v.co[i] for v in bm.verts) for i in range(3))
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=span * 1e-6)
    _remove_doubled_faces(bm)
    if sum(1 for e in bm.edges if not e.is_manifold) > open_before:
        fill_holes(bm)
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3])
    if sum(1 for e in bm.edges if not e.is_manifold) <= open_before:
        bm.to_mesh(shell.data)
    # else the tidying did more harm than good: the shell stays as carved
    bm.free()
    return shell


def _world_box(ctx, pad):
    x0, y0, z0, x1, y1, z1 = ctx["box"]
    pts = np.array([(ctx["frame4"] @ Vector((x, y, z)))[:] for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)])
    if ctx.get("outer") is not None:  # a contour shell's strips and foot stand out past the box
        oco, _ = _world_tris(ctx["outer"])
        pts = np.vstack([pts, oco.min(0), oco.max(0)])
    return pts.min(0) - pad, pts.max(0) + pad


def _cut_piece(shell, spec, lo_w, hi_w, min_vol, quick=False):
    """One piece: a copy of the shell inside the piece's region, or None if
    nothing is left. Returns (object, the piece's half-spaces). quick: with
    _fast_bool, for a shell that is one clean solid."""
    cut = (lambda o, by, op: _fast_bool(o, by[0], op)) if quick else _apply_booleans
    V = lambda hs: [(Vector(a), Vector(b).normalized()) for a, b in hs]
    cells = [V(c) for c in (spec.get("cells") or [spec.get("hs") or []])]
    hs = [h for c in cells for h in c]
    a = shell.copy()
    a.data = shell.data.copy()
    _collection().objects.link(a)
    if spec.get("hull") is not None:
        # an L or T shaped piece: the block around it, minus the
        # notches where other pieces sit (each cleaner than a union)
        hull = V(spec["hull"])
        if hull:
            region = _region(hull, lo_w, hi_w)
            cut(a, [region], "INTERSECT")
            _remove(region)
        for group in spec.get("notches") or []:
            group = [V(c) for c in group]
            notch = _region(group[0], lo_w, hi_w, name="ms_tmp_notch") if len(group) == 1 else \
                _region_union(group, lo_w, hi_w, name="ms_tmp_notch")
            if notch is None:
                continue
            if notch.data.polygons and len(a.data.vertices):
                cut(a, [notch], "DIFFERENCE")
            _remove(notch)
    else:
        region = _region(cells[0], lo_w, hi_w) if len(cells) == 1 else _region_union(cells, lo_w, hi_w)
        if region is None or not region.data.polygons:
            if region is not None:
                _remove(region)
            _remove(a)
            return None
        cut(a, [region], "INTERSECT")
        _remove(region)
    if not len(a.data.vertices) or _volume(a) <= min_vol:
        _remove(a)
        return None
    return a, hs


def _tri_volume(co, tris):
    a, b, c = co[tris[:, 0]], co[tris[:, 1]], co[tris[:, 2]]
    return abs(float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum()) / 6.0)


def _split_loose(obj):
    """The object's separate solid bits, each an object of its own (just
    [obj] when it's all one piece). Faces count as joined when they share an
    edge, so the mesh itself is kept exactly as it is."""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    seen, comps = set(), []
    for f in bm.faces:
        if f.index in seen:
            continue
        stack, comp = [f], [f.index]
        seen.add(f.index)
        while stack:
            cur = stack.pop()
            for e in cur.edges:
                for nb in e.link_faces:
                    if nb.index not in seen:
                        seen.add(nb.index)
                        comp.append(nb.index)
                        stack.append(nb)
        comps.append(set(comp))
    bm.free()
    if len(comps) <= 1:
        return [obj]
    out = []
    for keep in comps:
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bm.faces.ensure_lookup_table()
        bmesh.ops.delete(bm, geom=[f for f in bm.faces if f.index not in keep], context="FACES")
        out.append(_new_obj(obj.name + "_bit", bm, matrix=obj.matrix_world.copy()))
    _remove(obj)
    return out


def _welded_open_edges(me, dist=1e-4):
    """Open edges once points closer than dist are taken as one. Two solids
    that only touch can come out of a boolean as two sheets lying on top of
    each other, each closed on its own; welded (as any slicer or STL file
    does) they're a double wall that isn't closed."""
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=dist)
    n = sum(1 for e in bm.edges if not e.is_manifold)
    bm.free()
    return n


def _press_into(other, target, depth=0.05):
    """Push the points of other that lie on target's surface (where the two
    touch face to face) a hair into target, so they overlap instead of only
    touching and a union really joins them."""
    from mathutils.bvhtree import BVHTree
    co, tris = _world_tris(target)
    tree = BVHTree.FromPolygons([tuple(x) for x in co], [tuple(t) for t in tris])
    mw = other.matrix_world
    inv = mw.inverted()
    moved = 0
    for v in other.data.vertices:
        w = mw @ v.co
        loc, nrm, _, d = tree.find_nearest(w, 1e-3)
        if loc is not None:
            v.co = inv @ (w - nrm.normalized() * depth)  # target's normals point out of it
            moved += 1
    other.data.update()
    return moved


def _union_ok(target, other):
    """Union other into target if that comes out a clean closed solid (also
    once welded, so no double wall where they touch); otherwise leave target
    as it was. True if it joined."""
    keep = target.data.copy()
    _fast_union(target, other)
    if len(target.data.polygons) and not _welded_open_edges(target.data):
        bpy.data.meshes.remove(keep)
        return True
    # they only touch: press other a hair into target and try again
    old = target.data
    target.data = keep.copy()
    if old.users == 0:
        bpy.data.meshes.remove(old)
    was = [v.co.copy() for v in other.data.vertices]
    if _press_into(other, target):
        _fast_union(target, other)
        if len(target.data.polygons) and not _welded_open_edges(target.data):
            bpy.data.meshes.remove(keep)
            return True
        for v, c in zip(other.data.vertices, was):  # printed on its own: as it was
            v.co = c
        other.data.update()
    old = target.data
    target.data = keep
    if old.users == 0:
        bpy.data.meshes.remove(old)
    return False


def _props(obj):
    """The object's own settings as plain values (they outlive the object)."""
    return {k: (obj[k].to_list() if hasattr(obj[k], "to_list") else obj[k].to_dict() if hasattr(obj[k], "to_dict") else obj[k])
            for k in obj.keys()}


def _settle_bits(pieces, wall, report, small=0.15):
    """A piece whose region catches the shell in more than one place would
    print as separate bits. A small bit is joined onto the bit it meets across
    a cut; a big one becomes a piece of its own. Each piece file is then one
    solid part."""
    from mathutils.kdtree import KDTree
    props = [_props(obj) for obj, _ in pieces]
    if os.environ.get("GS_DEBUG_SPLIT"):
        print("[settle] open before", [_open_edges(o.data) for o, _ in pieces])
    pulls = [pull for _, pull in pieces]
    bits, dropped = [], 0  # [piece index, object, points, triangles, volume]
    for i, (obj, _) in enumerate(pieces):
        for o in _split_loose(obj):
            co, tris = _world_tris(o)
            tris = np.asarray(tris)
            v = _tri_volume(co, tris)
            if v <= (wall ** 3) * 0.001:
                _remove(o)
                dropped += 1
                continue
            bits.append([i, o, co, tris, v])
    if len(bits) == len(pieces) and not dropped:
        return pieces
    main = {}
    for b, (i, _, _, _, v) in enumerate(bits):
        if i not in main or v > bits[main[i]][4]:
            main[i] = b
    pts = [(b, v) for b, bit in enumerate(bits) for v in bit[2]]
    kd = KDTree(len(pts))
    for j, (_, v) in enumerate(pts):
        kd.insert(Vector(v), j)
    kd.balance()

    def touching(b):
        """The other bits this bit meets face to face, and over how many faces."""
        near = set()
        for v in bits[b][2]:
            for _, j, _ in kd.find_range(Vector(v), 2e-3):
                if pts[j][0] != b:
                    near.add(pts[j][0])
        cnt = {}
        cen = bits[b][2][bits[b][3]].mean(1)
        for o in near:
            tree = BVHTree.FromPolygons([tuple(x) for x in bits[o][2]], [tuple(t) for t in bits[o][3]])
            n = sum(1 for c in cen if tree.find_nearest(Vector(c), 0.02)[0] is not None)
            if n:
                cnt[o] = n
        return cnt
    # where each bit ends up: its own piece's main part, a piece of its own,
    # or (a small one) with the bit it meets over the most faces
    home, follow = {}, {}
    for b, (i, _, _, _, v) in enumerate(bits):
        if main[i] == b:
            home[b] = ("piece", i)
        elif v >= small * bits[main[i]][4]:
            home[b] = ("own", b)
        else:
            cnt = touching(b)
            if cnt:
                follow[b] = max(cnt, key=cnt.get)
            elif v < 0.01 * bits[main[i]][4]:
                home[b] = None  # a crumb touching nothing: as before, left out
            else:
                home[b] = ("own", b)

    def resolve(b, seen=()):
        if b in home:
            return home[b]
        if b in seen:
            return ("own", b)  # small bits only touching each other: one piece
        h = resolve(follow[b], seen + (b,))
        home[b] = ("own", b) if h is None else h
        return home[b]
    for b in list(follow):
        resolve(b)
    groups = {}
    for b in range(len(bits)):
        if home[b] is None:
            _remove(bits[b][1])
            dropped += 1
        else:
            groups.setdefault(home[b], []).append(b)
    for key in [k for k in groups if k[0] == "own" and sum(bits[b][4] for b in groups[k]) < wall ** 3]:
        for b in groups.pop(key):  # slivers touching only each other
            _remove(bits[b][1])
            dropped += 1
    out, joined, own = [], 0, 0
    order = sorted(groups, key=lambda k: (k[0] != "piece", k[1]))
    for key in order:
        mine = sorted(groups[key], key=lambda b: -bits[b][4])
        if key[0] == "piece":
            mine.remove(main[key[1]])
            mine.insert(0, main[key[1]])
        i = key[1] if key[0] == "piece" else bits[key[1]][0]
        target = bits[mine[0]][1]
        alone = []
        for b in mine[1:]:
            if os.environ.get("GS_DEBUG_SPLIT"):
                print("[settle] join", target.name, round(bits[mine[0]][4]), "<-", bits[b][1].name, round(bits[b][4]))
            if _union_ok(target, bits[b][1]):
                _remove(bits[b][1])
                joined += 1
            elif bits[b][4] < wall ** 3:  # less than a cube of the wall: a sliver, not a part to print
                _remove(bits[b][1])
                dropped += 1
            else:
                alone.append(b)  # wouldn't join cleanly: printed on its own
        for o in [target] + [bits[b][1] for b in alone]:
            for k, v in props[i].items():
                o[k] = v
            out.append((o, pulls[i]))
        own += (key[0] == "own") + len(alone)
    if os.environ.get("GS_DEBUG_SPLIT"):
        print("[settle] open after", [(o.name, _open_edges(o.data)) for o, _ in out])
    report["bits_joined"] = joined
    report["bits_own_piece"] = own
    report["loose_bits_removed"] = report.get("loose_bits_removed", 0) + dropped
    return out


def _keep_slice_plan(obj, spec):
    """Remember where this piece's test slice goes, as worked out in the app."""
    plan = spec.get("slice") or {}
    if plan.get("point") and plan.get("normal"):
        obj["slice_point"] = tuple(float(x) for x in plan["point"])
        obj["slice_normal"] = tuple(float(x) for x in plan["normal"])
        obj["slice_why"] = str(plan.get("why") or "")
        if plan.get("alt"):
            obj["slice_alt"] = tuple(float(x) for x in plan["alt"])


def build_shell(latex_obj, auto_cut=True, test_slices=True, cuts=None, pieces=None, frame=None, **params):
    """Build the split shell. Returns list of piece objects and a report dict.

    cuts:   optional list of (point, normal, scope). scope is the list of
            (point, normal) half-spaces of the piece that cut splits; empty
            means it runs through the whole box. Used for the box's alignment
            (first cut) and to skip channels a cut runs through.
    pieces: optional list of dicts {"hs": [(point, normal), ...],
            "pull": (x, y, z), "id": str, "order": int}. Each piece is the
            shell on the kept side of all its planes. A piece made of several
            joined blocks gives "cells": [[(point, normal), ...], ...] instead
            of "hs", and for building, "hull" (the convex block around it)
            plus "notches" (groups of blocks to take out of the hull).
            "slice": {"point", "normal", "alt"} says where its test slice goes
            (centre of the slice, and a second place to try if that one
            misses the piece). Without pieces, every cut splits every piece it
            crosses (the original behaviour).
    frame:  optional (ex, ey) box axes; by default they follow the first cut."""
    p = dict(DEFAULTS)
    p.update({k: v for k, v in params.items() if v is not None})
    p["test_slices"] = test_slices
    report = {"skipped_channels": 0}

    planes = _cut_planes() if cuts is None else \
        [(Vector(c[0]), Vector(c[1]).normalized(), None) for c in cuts]
    if not planes and auto_cut:
        res = suggest_cut(latex_obj, p["max_tilt_deg"], verbose=False)
        report["overhang_pct"] = res["overhang_pct"]
        planes = _cut_planes()
    if not planes and not (pieces and frame):
        raise RuntimeError("No cut planes. Run Suggest Cut or add a plane named CUT_something.")

    for o in [o for o in bpy.data.objects if o.name.startswith((PIECE_PREFIX, "ms_tmp", "POUR_PREVIEW"))]:
        _remove(o)

    ctx = _shell_setup(latex_obj, p, planes, cuts, frame, report)
    mm, wall, R, zs, r, co, work = ctx["mm"], ctx["wall"], ctx["R"], ctx["zs"], ctx["r"], ctx["co"], ctx["work"]
    report["units_per_mm"] = mm
    world_planes = [(Vector(pt), Vector(nn)) for pt, nn, _ in planes]
    shell = _carve(ctx)
    if ctx.get("outer") is not None:
        _remove(ctx["outer"])
    if ctx["holes"]:
        _remove(ctx["holes"])
    if ctx.get("locks"):
        _remove(ctx["locks"])
    if work is not latex_obj:
        work.name = "POUR_PREVIEW"  # kept so you can see the collar; ignored by later builds
        work.display_type = "WIRE"

    # --- split
    size = float(np.ptp(co, axis=0).max()) * 4 + 10 * wall
    specs = pieces
    pieces = [(shell, Vector((0, 0, 0)))]
    if specs is not None:
        # each piece is the shell inside its own convex region
        sco, _ = _world_tris(shell)
        pad = 10 * wall + 1.0
        lo_w, hi_w = sco.min(0) - pad, sco.max(0) + pad
        pieces = []
        for k, spec in enumerate(specs):
            if callable(on_piece):
                on_piece(k + 1, len(specs))
            got = _cut_piece(shell, spec, lo_w, hi_w, (wall ** 3) * 0.01, quick=True)
            if got is None:
                continue
            a, hs = got
            pull = Vector(spec.get("pull") or (0, 0, 0))
            if pull.length < 1e-6:
                pull = sum((n for _, n in hs), Vector((0, 0, 0)))
            a["piece_id"] = str(spec.get("id", k))
            a["order"] = int(spec.get("order", 0))
            _keep_slice_plan(a, spec)
            pieces.append((a, pull))
        _remove(shell)
        world_planes = []
        if callable(on_piece):
            on_piece(None, len(specs))
    for pt, nn in world_planes:
        nxt = []
        for obj, pull in pieces:
            hs = _halfspace(pt, nn, size)
            a = obj.copy()
            a.data = obj.data.copy()
            _collection().objects.link(a)
            _apply_booleans(a, [hs], "INTERSECT")
            _apply_booleans(obj, [hs], "DIFFERENCE")
            _remove(hs)
            for o, s in ((a, 1), (obj, -1)):
                if len(o.data.vertices) and _volume(o) > (wall ** 3) * 0.01:
                    nxt.append((o, pull + nn * s))
                else:
                    _remove(o)
        pieces = nxt
    # every piece one solid part: stray bits onto a neighbour, or their own piece
    if len(pieces) > 1:
        pieces = _settle_bits(pieces, wall, report)

    if os.environ.get("GS_DEBUG_SPLIT"):
        print("[dbg] after settle welded", [(o.name, _welded_open_edges(o.data, 1e-3)) for o, _ in pieces])
    if ctx.get("bumps") and len(pieces) > 1:
        report["bumps"] = _add_bumps([o for o, _ in pieces], ctx["bumps"], p["bump_r_mm"] * mm, 0.3 * mm, mm)
    if os.environ.get("GS_DEBUG_SPLIT"):
        print("[dbg] after bumps welded", [(o.name, _welded_open_edges(o.data, 1e-3)) for o, _ in pieces])
    out = []
    for i, (obj, pull) in enumerate(pieces, 1):
        # triangulate here: the boolean leaves big many-sided faces that some
        # exporters split badly, which slicers then flag as non-manifold
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="BEAUTY", ngon_method="BEAUTY")
        report["loose_bits_removed"] = report.get("loose_bits_removed", 0) + _drop_loose_bits(bm)
        bm.to_mesh(obj.data)
        bm.free()
        obj.name = obj.data.name = f"{PIECE_PREFIX}{i}"
        if p["explode_mm"] and pull.length > 1e-6:
            obj.matrix_world = Matrix.Translation(pull.normalized() * p["explode_mm"] * mm) @ obj.matrix_world
        obj["pull_direction"] = tuple(pull.normalized()) if pull.length else (0, 0, 0)
        obj["channel_z"] = [float((R @ Vector((0, 0, z))).z) for z in zs]
        obj["channel_r"] = r
        obj["units_per_mm"] = mm
        obj["box_angle"] = math.atan2(R[1][0], R[0][0])  # box rotation about Z
        obj["frame_ex"] = tuple(R.col[0])
        obj["top_point"] = tuple(co[int(np.argmax(co[:, 2]))])
        obj["explode_offset"] = tuple(pull.normalized() * p["explode_mm"] * mm) if (p["explode_mm"] and pull.length > 1e-6) else (0, 0, 0)
        out.append(obj)
    report["pieces"] = [o.name for o in out]
    bpy.context.scene["mold_shell_units_per_mm"] = mm
    if p.get("test_slices", True):
        report["test_slices"] = [o.name for o in make_test_slices(out, p["test_slice_mm"], p["test_slice_at"], p["test_slice_style"])]
    print("[mold shell]", report)
    return out, report


def _carve_fit(ctx, clip, band_mm, name="ms_tmp_fit"):
    """A test slice's worth of contour skin: the latex near the slice grown by
    band_mm all round (the contour shell's own offset), trimmed to the slab
    clip=(centre, normal, thickness) and flat at the bottom where the shell
    stops, with the latex carved out exactly. Used whatever the shell style,
    so a slice is a band round the latex rather than a slice of the box."""
    pt, n, t = Vector(clip[0]), Vector(clip[1]).normalized(), clip[2]
    mm = ctx["mm"]
    T = band_mm * mm
    d = pt.dot(n)
    work = ctx["work"]
    # only the latex within reach of the slab can shape it
    reach = _band(work, n, d, T + t / 2 + 2.0 * mm, name="ms_tmp_reach")
    src = reach or work
    co, _ = _world_tris(src)
    span = float(np.ptp(co, axis=0).max())
    voxel = max(0.15 * mm, min(T / 10.0, span / 600.0))
    skin = _offset_solid(src, T, voxel, name)
    if reach is not None:
        _remove(reach)
    x0, y0, z0, x1, y1, z1 = ctx["box"]
    big = max(x1 - x0, y1 - y0, z1 - z0) * 4 + 4 * T + 10 * mm
    slab = _slab(pt, n, t, big)
    _fast_bool(skin, slab, "INTERSECT")
    _remove(slab)
    if not len(skin.data.polygons):
        return skin
    # flat at the bottom, where the shell's own floor gap leaves the latex open
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    pad = T + 20 * mm
    for v in bm.verts:
        v.co = Vector((x0 - pad if v.co.x < 0 else x1 + pad, y0 - pad if v.co.y < 0 else y1 + pad,
                       z0 if v.co.z < 0 else z1 + pad))
    floor = _new_obj("ms_tmp_floor", bm, matrix=ctx["frame4"])
    _fast_bool(skin, floor, "INTERSECT")
    _remove(floor)
    if not len(skin.data.polygons):
        return skin
    band = _band(work, n, d, t / 2 + 2.0 * mm)
    _apply_booleans(skin, [band or work], "DIFFERENCE")
    if band is not None:
        _remove(band)
    bm = bmesh.new()
    bm.from_mesh(skin.data)
    bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="BEAUTY", ngon_method="BEAUTY")
    if bm.verts:
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=span * 1e-6)
    _remove_doubled_faces(bm)
    bm.to_mesh(skin.data)
    bm.free()
    return skin


WHOLE = "WHOLE"  # the name of a test slice made in one piece: SHELL_WHOLE_TEST


def build_test_slices(latex_obj, cuts=None, pieces=None, frame=None, clear=True, **params):
    """Only the fit-test slices, without the shell.

    A test slice is always a contour skin round the latex, test_slice_band
    times Contour thickness wide and test_slice_mm thick, whatever the shell
    style: it checks the fit of the latex, not the box. With test_slice_whole
    (the default) it is one piece, SHELL_WHOLE_TEST, ignoring the cuts;
    otherwise each piece the slice crosses gets its own part of it.

    cuts, pieces, frame: as for build_shell. A piece's "slice" plan
    ({"point", "normal", "alt"}) says where the slice goes. Pieces whose slices
    lie in the same plane share one carve. clear=False keeps the shell
    pieces already built (only old test slices go). Returns the slice objects
    (SHELL_n_TEST, n being the piece's number) and a report."""
    p = dict(DEFAULTS)
    p.update({k: v for k, v in params.items() if v is not None})
    report = {"skipped_channels": 0}
    whole = bool(p.get("test_slice_whole", True))
    if not pieces and not whole:
        raise RuntimeError("Add at least one cut first.")
    pieces = pieces or [{"id": WHOLE, "slice": p.get("slice") or {}}]
    cuts = cuts or []
    planes = [(Vector(c[0]), Vector(c[1]).normalized(), None) for c in cuts]
    for o in [o for o in bpy.data.objects if o.name.startswith(("ms_tmp", "POUR_PREVIEW"))
              or (o.name.startswith(PIECE_PREFIX) and (clear or o.name.endswith(TEST_SUFFIX)))]:
        _remove(o)
    # the box's frame and floor, with no channels and no contour shell: the slice makes its own skin
    q = dict(p, shell_style="BOX", holes_per_corner=0, insert=None)
    ctx = _shell_setup(latex_obj, q, planes, cuts, frame, report)
    report.pop("channels", None)
    mm, wall, R, work = ctx["mm"], ctx["wall"], ctx["R"], ctx["work"]
    report["units_per_mm"] = mm
    t = p["test_slice_mm"] * mm
    T = p["test_slice_band"] * p["contour_mm"]
    report["test_slice_band_mm"] = round(T, 2)
    lo_w, hi_w = _world_box(ctx, 10 * wall + T * mm + 1.0)
    min_vol = wall * wall * t * 0.01

    def plane_of(k, use_alt):
        plan = pieces[k].get("slice") or {}
        n = Vector(plan.get("normal") or (0, 0, 1)).normalized()
        pt = Vector(plan.get("alt") if use_alt else plan.get("point") or (0, 0, 0))
        return pt, n

    got = {}
    carves = {"done": 0}
    if whole:
        # one slice where the app planned it (the first piece that has a plan)
        k0 = next((k for k in range(len(pieces)) if (pieces[k].get("slice") or {}).get("point")), 0)
        pt, n = plane_of(k0, False)
        if callable(on_plane):
            on_plane(1, 1)
        shell = _carve_fit(ctx, (pt, n, t), T)
        if len(shell.data.polygons):
            got[k0] = ((shell, []), n, (pieces[k0].get("slice") or {}).get("why", ""))
        else:
            _remove(shell)
        todo = []
    else:
        # the app plans one slice for the whole mold, on one piece; the rest have none
        todo = [(k, False) for k in range(len(pieces)) if (pieces[k].get("slice") or {}).get("point")] or \
            [(k, False) for k in range(len(pieces))]
    step, steps = 0, len(todo)
    while todo:
        # the pieces whose slices lie in one plane are carved together
        groups = {}
        for k, use_alt in todo:
            pt, n = plane_of(k, use_alt)
            key = (round(pt.dot(n) / mm, 3),) + tuple(round(x, 5) for x in n)
            groups.setdefault(key, (pt, n, use_alt, []))[3].append(k)
        nxt = []
        round_total = carves["done"] + len(groups)
        for pt, n, use_alt, ks in groups.values():
            carves["done"] += 1
            if callable(on_plane):
                on_plane(carves["done"], round_total)
            shell = _carve_fit(ctx, (pt, n, t), T)
            for k in ks:
                step += 1
                if callable(on_piece):
                    on_piece(min(step, steps), steps)
                res = _cut_piece(shell, pieces[k], lo_w, hi_w, min_vol) if len(shell.data.polygons) else None
                if res is not None:
                    got[k] = (res, n, "middle of the piece" if use_alt else (pieces[k].get("slice") or {}).get("why", ""))
                elif not use_alt and (pieces[k].get("slice") or {}).get("alt"):
                    nxt.append((k, True))  # this slice misses the piece: try its middle
                    steps += 1
            _remove(shell)
        todo = nxt
    if ctx.get("outer") is not None:
        _remove(ctx["outer"])
    if ctx["holes"]:
        _remove(ctx["holes"])
    if ctx.get("locks"):
        _remove(ctx["locks"])
    if work is not latex_obj:
        work.name = "POUR_PREVIEW"
        work.display_type = "WIRE"
    if callable(on_piece):
        on_piece(None, len(pieces))

    out = []
    for k in sorted(got):
        (sl, hs), n, why = got[k]
        spec = pieces[k]
        bm = bmesh.new()
        bm.from_mesh(sl.data)
        bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="BEAUTY", ngon_method="BEAUTY")
        _drop_loose_bits(bm)
        bm.to_mesh(sl.data)
        bm.free()
        if not len(sl.data.polygons):
            _remove(sl)
            continue
        pull = Vector(spec.get("pull") or (0, 0, 0))
        if pull.length < 1e-6:
            pull = sum((h for _, h in hs), Vector((0, 0, 0)))
        tag = WHOLE if whole else str(k + 1)
        sl.name = sl.data.name = f"{PIECE_PREFIX}{tag}{TEST_SUFFIX}"
        sl["piece_id"] = str(spec.get("id", k))
        sl["order"] = int(spec.get("order", 0))
        sl["pull_direction"] = tuple(pull.normalized()) if pull.length else (0, 0, 0)
        sl["units_per_mm"] = mm
        sl["frame_ex"] = tuple(R.col[0])
        sl["flat_normal"] = tuple(n)
        sl["slice_through"] = why
        out.append(sl)
    report["test_slices"] = [o.name for o in out]
    bpy.context.scene["mold_shell_units_per_mm"] = mm
    print("[mold shell] slices only", report)
    return out, report


# --------------------------------------------------- sizes and labels for test prints

def slice_section_width(latex_obj, point, normal):
    """How wide the latex is where a test slice crosses it, in scene units:
    across the slice, level (for an upright slice) or along the box (for a
    level one). None if the plane misses it. This is the size cut into the
    slice and the size a second test size grows."""
    n = Vector(normal).normalized()
    band = _band(latex_obj, n, Vector(point).dot(n), 1e-3, name="ms_tmp_section")
    if band is None:
        co, _ = _world_tris(latex_obj)
        nn = np.array(n)
        co = co[np.abs(co @ nn - Vector(point).dot(n)) < 0.5]
    else:
        co, _ = _world_tris(band)
        _remove(band)
    if len(co) < 3:
        return None
    e1 = _section_axis(n)
    return float(np.ptp(co @ np.array(e1)))


def _section_axis(n, frame_ex=(1, 0, 0)):
    """The level direction across a slice (e1 of test_flat_basis)."""
    return test_flat_basis({"flat_normal": tuple(n), "frame_ex": tuple(frame_ex)})[:, 0]


def scale_about_section(latex_obj, point, normal, factor):
    """Grow (or shrink) the latex evenly by factor about the bottom middle of
    its section through the slice, so the slice still cuts the same place and
    the bottom stays put. Returns the old matrix, to put it back."""
    n = Vector(normal).normalized()
    co, _ = _world_tris(latex_obj)
    near = co[np.abs(co @ np.array(n) - Vector(point).dot(n)) < max(1.0, float(np.ptp(co, axis=0).max()) / 50)]
    if not len(near):
        near = co
    B = test_flat_basis({"flat_normal": tuple(n), "frame_ex": (1, 0, 0)})
    e1, e2 = B[:, 0], B[:, 1]
    mid = float((near @ e1).min() + np.ptp(near @ e1) / 2)
    pt = np.array(point, float)
    anchor = pt + e1 * (mid - pt.dot(e1))
    if abs(e2[2]) > 0.5:  # an upright slice: anchor at the bottom of the latex, in the slice's plane
        anchor = anchor + e2 * ((float(co[:, 2].min()) - anchor[2]) / e2[2])
    anchor = Vector(anchor)
    old = latex_obj.matrix_world.copy()
    latex_obj.matrix_world = Matrix.Translation(anchor) @ Matrix.Scale(factor, 4) @ Matrix.Translation(-anchor) @ old
    bpy.context.view_layer.update()
    return old


def engrave_label(obj, text, depth, size_mm=5.0, margin_mm=1.0, mm=1.0):
    """Cut `text` (say "84") into the top of a test slice, `depth` deep, where
    it fits inside the plastic. The top is the side its flat_normal points to,
    the side that faces up when it prints. Tries smaller text if it doesn't
    fit. Returns the text height used in mm, or None if no spot was found."""
    from mathutils.bvhtree import BVHTree as _BVH
    B = test_flat_basis(obj)
    e1, e2, e3 = (Vector(B[:, i]) for i in range(3))
    co, tris = _world_tris(obj)
    if not len(tris):
        return None
    bvh = _BVH.FromPolygons([tuple(v) for v in co], [tuple(t) for t in tris])
    u, v, w = co @ B[:, 0], co @ B[:, 1], co @ B[:, 2]
    top = float(w.max())
    g = 0.4 * mm
    us = np.arange(u.min() + g / 2, u.max(), g)
    vs = np.arange(v.min() + g / 2, v.max(), g)
    mask = np.zeros((len(vs), len(us)), bool)
    for j, vv in enumerate(vs):
        for i, uu in enumerate(us):
            o = e1 * float(uu) + e2 * float(vv) + e3 * (top + 1.0 * mm)
            hit = bvh.ray_cast(o, -e3, 2.0 * mm + (top - float(w.min())))
            mask[j, i] = hit[0] is not None and hit[3] < 1.0 * mm + depth * 0.5
    ii = np.zeros((mask.shape[0] + 1, mask.shape[1] + 1))
    ii[1:, 1:] = mask.cumsum(0).cumsum(1)

    def fits(hc, wc):
        """Where a box hc rows by wc columns is all plastic: its top-left cells."""
        if hc > mask.shape[0] or wc > mask.shape[1]:
            return np.zeros((0, 2), int)
        tot = ii[hc:, wc:] - ii[:-hc, wc:] - ii[hc:, :-wc] + ii[:-hc, :-wc]
        return np.argwhere(tot >= hc * wc - 0.5)

    for size in (size_mm, size_mm * 0.8, size_mm * 0.6):
        txt, (tw, th) = _text_mesh(text, size * mm, depth + 1.0 * mm)
        # the roomiest spot first: a wide margin all round, then narrower
        for turn, m in [(tn, m) for m in (3 * margin_mm, 2 * margin_mm, margin_mm) for tn in (0, 90)]:
            w_, h_ = (tw, th) if turn == 0 else (th, tw)
            hc, wc = int(math.ceil((h_ + 2 * m * mm) / g)), int(math.ceil((w_ + 2 * m * mm) / g))
            ok = fits(hc, wc)
            if not len(ok):
                continue
            centres = np.stack([vs[0] + (ok[:, 0] + hc / 2 - 0.5) * g, us[0] + (ok[:, 1] + wc / 2 - 0.5) * g], 1)
            c = centres[np.argmin(((centres - centres.mean(0)) ** 2).sum(1))]
            rot = Matrix.Rotation(math.radians(turn), 4, "Z")
            basis = Matrix((e1, e2, e3)).transposed().to_4x4()
            at = e1 * float(c[1]) + e2 * float(c[0]) + e3 * (top - depth + (depth + 1.0 * mm) / 2)
            txt.matrix_world = Matrix.Translation(at) @ basis @ rot
            bpy.context.view_layer.update()
            _apply_booleans(obj, [txt], "DIFFERENCE")
            _remove(txt)
            return round(size, 2)
        _remove(txt)
    return None


def _text_mesh(text, height, depth):
    """Bold-ish digits as a closed mesh, `height` tall (the digits themselves),
    `depth` thick, centred on the origin. Returns the object and its (w, h)."""
    cu = bpy.data.curves.new("ms_tmp_label", "FONT")
    cu.body = str(text)
    cu.align_x, cu.align_y = "CENTER", "CENTER"
    cu.size = 1.0
    cu.offset = 0.06  # a little bolder, so the strokes print with a 0.4 mm nozzle
    cu.extrude = 0.5
    cu.resolution_u = 6
    tmp = bpy.data.objects.new("ms_tmp_label", cu)
    _collection().objects.link(tmp)
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    me = bpy.data.meshes.new_from_object(tmp.evaluated_get(dg))
    bpy.data.objects.remove(tmp)
    bpy.data.curves.remove(cu)
    bm = bmesh.new()
    bm.from_mesh(me)
    bpy.data.meshes.remove(me)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-5)
    xs = [v.co.x for v in bm.verts]
    ys = [v.co.y for v in bm.verts]
    zs = [v.co.z for v in bm.verts]
    k = height / max(1e-6, max(ys) - min(ys))
    cx, cy, cz = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2, (max(zs) + min(zs)) / 2
    sz = depth / max(1e-6, max(zs) - min(zs))
    for vv in bm.verts:
        vv.co = Vector(((vv.co.x - cx) * k, (vv.co.y - cy) * k, (vv.co.z - cz) * sz))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    w = (max(xs) - min(xs)) * k
    obj = _new_obj("ms_tmp_label", bm)
    return obj, (w, height)


# --------------------------------------------------- fit-test slices

TEST_SUFFIX = "_TEST"


def _pieces(tests=False):
    objs = [o for o in bpy.context.scene.objects
            if o.type == "MESH" and o.name.startswith(PIECE_PREFIX)
            and o.name.endswith(TEST_SUFFIX) == tests]
    return sorted(objs, key=lambda o: o.name)


def make_test_slices(pieces=None, thickness_mm=None, at=None, style=None):
    """For each shell piece, a thin slice (default 2 layers, 0.4 mm) to print
    first and check the fit against the latex.
    A piece that carries a slice plan from the app (slice_point,
    slice_normal, slice_alt) is sliced there. Otherwise:
    style "VERTICAL" (default): an upright slice running across the seam,
      through the tallest point of the latex, so each piece gives its full
      top-to-bottom profile. Exported lying flat.
    style "HORIZONTAL": a level slice at `at` of the height, clear of channels."""
    thickness_mm = DEFAULTS["test_slice_mm"] if thickness_mm is None else thickness_mm
    at = DEFAULTS["test_slice_at"] if at is None else at
    style = style or DEFAULTS["test_slice_style"]
    pieces = pieces or _pieces()
    # the app plans one slice for the whole mold: then only that piece gets one
    if any("slice_point" in p for p in pieces):
        for p in pieces:
            _remove(p.name + TEST_SUFFIX)
        pieces = [p for p in pieces if "slice_point" in p]
    out = []
    for piece in pieces:
        _remove(piece.name + TEST_SUFFIX)
        mm = piece.get("units_per_mm", bpy.context.scene.get("mold_shell_units_per_mm", 1.0))
        t = thickness_mm * mm
        pv = np.array([(piece.matrix_world @ v.co)[:] for v in piece.data.vertices])
        shift = Vector(piece.get("explode_offset", (0, 0, 0)))  # the piece may have been spread apart along its pull
        planned = "slice_point" in piece and "slice_normal" in piece
        tries = []  # (centre of the slice, normal, what it goes through)
        if planned:
            n = Vector(piece["slice_normal"]).normalized()
            tries.append((Vector(piece["slice_point"]) + shift, n, ("slice_through", piece.get("slice_why") or "as planned")))
            if "slice_alt" in piece:
                tries.append((Vector(piece["slice_alt"]) + shift, n, ("slice_through", "middle of the piece")))
            if len(pv):  # a piece made from a stray bit keeps its parent's plan, which can miss it
                tries.append((Vector(pv.mean(0).tolist()), n, ("slice_through", "middle of the piece")))
        elif style == "VERTICAL" and "top_point" in piece and "frame_ex" in piece:
            n = Vector(piece["frame_ex"]).normalized()
            top = Vector(piece["top_point"]) + shift
            mid = Vector(pv.mean(0).tolist()) if len(pv) else top
            dist = (pv - np.array(top[:])) @ np.array(n[:]) if len(pv) else np.zeros(1)
            if dist.max() < -t / 2 or dist.min() > t / 2:  # the slice misses this piece: go straight to its middle
                tries.append((mid, n, ("slice_through", "middle of the piece")))
            else:
                tries.append((top, n, ("slice_through", "top of the latex")))
                tries.append((mid, n, ("slice_through", "middle of the piece")))
        else:
            zs_w = pv[:, 2] if len(pv) else np.zeros(1)
            lo, hi = float(zs_w.min()), float(zs_w.max())
            z = lo + (hi - lo) * at - t / 2
            r = piece.get("channel_r", 0.0)
            for _ in range(20):  # step clear of any channel
                if all(abs(z + t / 2 - cz) > r + 2 * mm for cz in piece.get("channel_z", [])):
                    break
                z += 2 * r + 2 * mm
            n = Vector((0, 0, 1))
            tries.append((Vector((0, 0, z + t / 2)), n, ("slice_height_mm", round((z - lo) / mm, 2))))
        sl, info = None, None
        for centre, n, info in tries:
            # big enough to reach every part of the piece from the slice's centre
            size = 2 * float(np.linalg.norm(pv - np.array(centre[:]), axis=1).max()) + 1 if len(pv) else 1.0
            slab = _slab(centre, n, t, size)
            sl = piece.copy()
            sl.data = piece.data.copy()
            _collection().objects.link(sl)
            sl.name = sl.data.name = piece.name + TEST_SUFFIX
            _apply_booleans(sl, [slab], "INTERSECT")
            _remove(slab)
            if len(sl.data.polygons):
                break
            _remove(sl)
            sl = None
        if sl is None:
            continue
        bm = bmesh.new()
        bm.from_mesh(sl.data)
        bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="BEAUTY", ngon_method="BEAUTY")
        _drop_loose_bits(bm)
        bm.to_mesh(sl.data)
        bm.free()
        sl["flat_normal"] = tuple(n)
        sl[info[0]] = info[1]
        out.append(sl)
    return out


# ------------------------------------------------------------- export

def _mm_mesh(obj, mm, angle=0.0):
    """Mesh in mm, turned about Z so the shell box lines up with the plate."""
    co, tris = _world_tris(obj)
    co = co / mm
    if angle:
        c, s_ = math.cos(-angle), math.sin(-angle)
        co = co @ np.array([[c, s_, 0], [-s_, c, 0], [0, 0, 1]])
    return co, tris


def _write_stl(path, co, tris):
    a, b, c = co[tris[:, 0]], co[tris[:, 1]], co[tris[:, 2]]
    n = np.cross(b - a, c - a)
    ln = np.linalg.norm(n, axis=1)
    ln[ln == 0] = 1
    n = n / ln[:, None]
    with open(path, "wb") as f:
        f.write(b"Mold Shell Builder".ljust(80, b" "))
        f.write(struct.pack("<I", len(tris)))
        rec = np.zeros(len(tris), dtype=[("n", "<f4", 3), ("a", "<f4", 3), ("b", "<f4", 3), ("c", "<f4", 3), ("x", "<u2")])
        rec["n"], rec["a"], rec["b"], rec["c"] = n, a, b, c
        f.write(rec.tobytes())


def arrange_on_plate(named_meshes, bed_mm, gap=8.0):
    """Each mesh set down on the plate (its lowest point at z = 0) and moved so
    none of them touch: rows from front to back, in the order given, the whole
    layout centred on the plate. Anything past the plate's back edge is still
    kept apart, and the number of plates it would take is returned too."""
    out, rows, row, x, depth = [], [], [], 0.0, 0.0
    for name, v, t in named_meshes:
        lo, hi = v.min(0), v.max(0)
        w, d = hi[0] - lo[0], hi[1] - lo[1]
        if row and x + w > bed_mm:
            rows.append((row, depth))
            row, x, depth = [], 0.0, 0.0
        row.append((name, v - np.array([lo[0] - x, lo[1], lo[2]]), t, d))
        x += w + gap
        depth = max(depth, d)
    if row:
        rows.append((row, depth))
    y = 0.0
    for row, depth in rows:
        for name, v, t, d in row:
            out.append((name, v + np.array([0.0, y + (depth - d) / 2, 0.0]), t))
        y += depth + gap
    allv = np.vstack([m[1] for m in out])
    lo, hi = allv.min(0), allv.max(0)
    fits = hi[1] - lo[1] <= bed_mm and hi[0] - lo[0] <= bed_mm
    off = np.array([bed_mm / 2 - (lo[0] + hi[0]) / 2,
                    bed_mm / 2 - (lo[1] + hi[1]) / 2 if hi[1] - lo[1] <= bed_mm else -lo[1], 0.0])
    return [(n, v + off, t) for n, v, t in out], fits


def _turn_z(deg):
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])


def plan_plates(items, bed_w, bed_d, bed_h=None, gap=6.0, margin=0.0):
    """Every piece set down on printer plates, as many plates as it takes.
    items: (name, verts_mm) as they print (upright, box lined up with the
    plate). Each piece may be turned about the vertical to fit (square on
    first, then whatever angle makes it fit). Pieces go biggest first into
    rows on the first plate with room, the rows of each plate centred.
    Returns a list of plates; each plate a list of
    {"name", "turn" (degrees about Z), "off" (mm, after turning), "dims", "too_big"}."""
    W, D = bed_w - 2 * margin, bed_d - 2 * margin
    sized = []
    for name, v in items:
        v = np.asarray(v, float)
        best = None
        for deg in [0, 90] + list(range(5, 90, 5)):
            p = v @ _turn_z(deg).T
            w, d = float(np.ptp(p[:, 0])), float(np.ptp(p[:, 1]))
            if w < d and w <= D and d <= W:  # wide side along the plate's width packs rows better
                deg, p, w, d = deg + 90, v @ _turn_z(deg + 90).T, d, w
            fits = w <= W and d <= D
            score = (not fits, deg not in (0, 90, 180, 270) and fits, w * d)
            if best is None or score < best[0]:
                best = (score, deg % 360, w, d, fits)
        _, deg, w, d, fits = best
        tall = bed_h is not None and float(np.ptp(v[:, 2])) > bed_h
        sized.append({"name": name, "turn": deg, "w": w, "d": d, "fits": fits and not tall, "tall": tall, "v": v})
    sized.sort(key=lambda s: (-s["d"], -s["w"]))
    plates = []  # each: {"rows": [[y, h, x]], "y": next free y, "items": []}
    for it in sized:
        w, d = it["w"], it["d"]
        spot = None
        if it["fits"]:
            for pl in [q for q in plates if not q.get("closed")]:
                for row in pl["rows"]:
                    if row[2] + w <= W + 1e-6 and d <= row[1] + 1e-6:
                        spot = (pl, row[2], row[0]); row[2] += w + gap
                        break
                if spot:
                    break
                if pl["y"] + d <= D + 1e-6:
                    pl["rows"].append([pl["y"], d, w + gap])
                    spot = (pl, 0.0, pl["y"]); pl["y"] += d + gap
                    break
        if not spot:
            pl = {"rows": [[0.0, d, w + gap]], "y": d + gap, "items": [], "closed": not it["fits"]}  # too big: a plate of its own
            plates.append(pl)
            spot = (pl, 0.0, 0.0)
        pl, x, y = spot
        pl["items"].append((it, x, y))
    out = []
    for pl in plates:
        # centre what's on the plate
        xs = [x + it["w"] for it, x, y in pl["items"]]
        ys = [y + it["d"] for it, x, y in pl["items"]]
        cx = (bed_w - max(xs)) / 2 if max(xs) <= bed_w else margin
        cy = (bed_d - max(ys)) / 2 if max(ys) <= bed_d else margin
        rec = []
        for it, x, y in pl["items"]:
            p = it["v"] @ _turn_z(it["turn"]).T
            lo = p.min(0)
            off = np.array([cx + x - lo[0], cy + y - lo[1], -lo[2]])
            rec.append({"name": it["name"], "turn": it["turn"], "off": [float(a) for a in off],
                        "dims": [round(it["w"], 1), round(it["d"], 1), round(float(np.ptp(p[:, 2])), 1)],
                        "too_big": bool(not it["fits"] or it["tall"])})
        out.append(rec)
    return out


def write_3mf(path, named_meshes, bed_mm=None, arrange=False, keep=False):
    """named_meshes: list of (name, verts_mm, tris). Each becomes its own
    object. arrange=False keeps them in place relative to each other (an
    assembly to look at), centred on the plate; arrange=True sets each one down
    on the plate apart from the others, ready to slice; keep=True writes them
    exactly where they are (already laid out on a plate)."""
    import zipfile
    from xml.sax.saxutils import quoteattr
    bed = DEFAULTS["bed_mm"] if bed_mm is None else bed_mm
    if keep:
        off = np.zeros(3)
    elif arrange:
        named_meshes, _ = arrange_on_plate(named_meshes, bed)
        off = np.zeros(3)
    else:
        allv = np.vstack([m[1] for m in named_meshes])
        lo, hi = allv.min(0), allv.max(0)
        off = np.array([bed / 2 - (lo[0] + hi[0]) / 2, bed / 2 - (lo[1] + hi[1]) / 2, -lo[2]])
    objs = []
    for i, (name, v, t) in enumerate(named_meshes, 1):
        v = v + off
        vs = "".join(f'<vertex x="{a:.5f}" y="{b:.5f}" z="{c:.5f}"/>' for a, b, c in v)
        ts = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in t)
        objs.append(f'<object id="{i}" name={quoteattr(name)} type="model"><mesh><vertices>{vs}</vertices>'
                    f'<triangles>{ts}</triangles></mesh></object>')
    items = "".join(f'<item objectid="{i}"/>' for i in range(1, len(named_meshes) + 1))
    model = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
             + "".join(objs) + f'</resources><build>{items}</build></model>')
    ct = ('<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("3D/3dmodel.model", model)
    return path


def write_bambu_project(path, plates, W, D):
    """One 3MF with every plate in it, as Bambu Studio keeps a project: plates
    is a list of plates, each a list of (name, verts_mm, tris) already set out
    on a W x D plate. Bambu lays its plates out in a grid (columns: the
    smallest square that holds them all), a fifth of a plate apart, the next
    row toward -y; each object sits at its plate's spot in that grid, and
    Metadata/model_settings.config says which plate each one is on. Other
    slicers read it as one plate with everything on it, side by side."""
    import zipfile
    from xml.sax.saxutils import quoteattr
    n = len(plates)
    cols = max(1, int(math.ceil(math.sqrt(n))))
    objs, items, conf, plate_conf = [], [], [], []
    oid = 0
    for k, pl in enumerate(plates):
        ox, oy = (k % cols) * W * 1.2, -(k // cols) * D * 1.2
        inst = []
        for name, v, t in pl:
            oid += 1
            v = np.asarray(v, dtype=float)
            c = np.array([(v[:, 0].min() + v[:, 0].max()) / 2, (v[:, 1].min() + v[:, 1].max()) / 2, 0.0])
            lv = v - c
            vs = "".join(f'<vertex x="{a:.5f}" y="{b:.5f}" z="{z:.5f}"/>' for a, b, z in lv)
            ts = "".join(f'<triangle v1="{a}" v2="{b}" v3="{z}"/>' for a, b, z in t)
            objs.append(f'<object id="{oid}" name={quoteattr(name)} type="model"><mesh><vertices>{vs}</vertices>'
                        f'<triangles>{ts}</triangles></mesh></object>')
            tx, ty = c[0] + ox, c[1] + oy
            items.append(f'<item objectid="{oid}" transform="1 0 0 0 1 0 0 0 1 {tx:.5f} {ty:.5f} 0" printable="1"/>')
            conf.append(f'  <object id="{oid}">\n    <metadata key="name" value={quoteattr(name)}/>\n    <metadata key="extruder" value="1"/>\n'
                        f'    <part id="1" subtype="normal_part">\n      <metadata key="name" value={quoteattr(name)}/>\n    </part>\n  </object>')
            inst.append(f'    <model_instance>\n      <metadata key="object_id" value="{oid}"/>\n      <metadata key="instance_id" value="0"/>\n'
                        f'      <metadata key="identify_id" value="{100 + oid}"/>\n    </model_instance>')
        plate_conf.append(f'  <plate>\n    <metadata key="plater_id" value="{k + 1}"/>\n    <metadata key="plater_name" value=""/>\n'
                          f'    <metadata key="locked" value="false"/>\n' + "\n".join(inst) + '\n  </plate>')
    model = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
             'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021">'
             '<metadata name="Application">BambuStudio-01.10.00.00</metadata>'
             '<metadata name="BambuStudio:3mfVersion">1</metadata>'
             '<metadata name="Title">GnomeShell shell</metadata><resources>'
             + "".join(objs) + '</resources><build>' + "".join(items) + '</build></model>')
    config = '<?xml version="1.0" encoding="UTF-8"?>\n<config>\n' + "\n".join(conf + plate_conf) + '\n</config>\n'
    ct = ('<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
          '<Default Extension="config" ContentType="text/xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("3D/3dmodel.model", model)
        z.writestr("Metadata/model_settings.config", config)
    return path


def test_flat_basis(obj):
    """3x3 B: a test slice's points @ B lie it flat (its slice normal up)."""
    e3 = np.array(obj.get("flat_normal", (0, 0, 1)), dtype=float)
    e3 /= np.linalg.norm(e3)
    ex = np.array(obj.get("frame_ex", (1, 0, 0)), dtype=float)
    up = np.array([0.0, 0.0, 1.0])
    e2 = up - e3 * up.dot(e3)
    if np.linalg.norm(e2) < 1e-6:  # level slice: keep the box's own axes
        e2 = np.cross(e3, ex)
    e2 /= np.linalg.norm(e2)
    e1 = np.cross(e2, e3)
    return np.stack([e1, e2, e3], axis=1)


def export_pieces(folder, units="AUTO", latex_obj=None, include_latex_in_3mf=False, bed_mm=None):
    """Write, in millimetres:
      SHELL_n.stl        each shell piece
      SHELL_n_TEST.stl   each fit-test slice, laid flat
      shell.3mf          all pieces set out on the plate, one object each
      test_slices.3mf    all fit-test slices laid flat and set out on the plate"""
    os.makedirs(folder, exist_ok=True)
    mm = bpy.context.scene.get("mold_shell_units_per_mm") or (_mm_to_bu(latex_obj, units) if latex_obj else 1.0)
    paths, assembly, tests = [], [], []
    angle = _pieces()[0].get("box_angle", 0.0) if _pieces() else 0.0
    for obj in _pieces() + _pieces(tests=True):
        is_test = obj.name.endswith(TEST_SUFFIX)
        if is_test:
            # lay the slice flat: its slice normal becomes up
            co, tris = _mm_mesh(obj, mm)
            B = test_flat_basis(obj)
            co = co @ B
            if np.linalg.det(B) < 0:
                tris = tris[:, ::-1]
            flat = co - np.array([0, 0, co[:, 2].min()])
            path = os.path.join(folder, obj.name + ".stl")
            _write_stl(path, flat, tris)
            paths.append(path)
            tests.append((obj.name, flat, tris))
            continue
        co, tris = _mm_mesh(obj, mm, angle)
        path = os.path.join(folder, obj.name + ".stl")
        _write_stl(path, co - np.array([0, 0, co[:, 2].min()]), tris)
        paths.append(path)
        assembly.append((obj.name, co, tris))
    if include_latex_in_3mf and latex_obj is not None:
        co, tris = _mm_mesh(latex_obj, mm, angle)
        assembly.insert(0, (latex_obj.name, co, tris))
    if assembly:
        paths.append(write_3mf(os.path.join(folder, "shell.3mf"), assembly, bed_mm, arrange=True))
    if tests:
        paths.append(write_3mf(os.path.join(folder, "test_slices.3mf"), tests, bed_mm, arrange=True))
    print("[mold shell] exported", paths)
    return paths


# ------------------------------------------------------------------- UI

class MoldShellProps(bpy.types.PropertyGroup):
    wall_mm: bpy.props.FloatProperty(name="Wall (mm)", default=DEFAULTS["wall_mm"], min=1.0)
    hole_d_mm: bpy.props.FloatProperty(name="Channel Ø (mm)", default=DEFAULTS["hole_d_mm"], min=1.0)
    holes_per_corner: bpy.props.IntProperty(name="Channels per corner", default=DEFAULTS["holes_per_corner"], min=0, max=12)
    hole_edge_mm: bpy.props.FloatProperty(name="From edge (mm)", default=DEFAULTS["hole_edge_mm"], min=0.5)
    channel_pairs: bpy.props.BoolProperty(name="Channels in pairs", default=DEFAULTS["channel_pairs"])
    pair_gap_mm: bpy.props.FloatProperty(name="Pair spacing (mm)", default=DEFAULTS["pair_gap_mm"], min=1.0)
    explode_mm: bpy.props.FloatProperty(name="Spread pieces (mm)", default=DEFAULTS["explode_mm"], min=0.0)
    max_tilt_deg: bpy.props.FloatProperty(name="Max cut tilt (°)", default=DEFAULTS["max_tilt_deg"], min=0.0, max=60.0)
    units: bpy.props.EnumProperty(name="Scan units", default="AUTO", items=[
        ("AUTO", "Auto", "Guess from size and scene units"),
        ("MM", "1 unit = 1 mm", "Scan was imported in millimetres"),
        ("SCENE", "Scene units", "Use the scene's unit scale"),
    ])
    test_slice_mm: bpy.props.FloatProperty(name="Test slice (mm)", default=DEFAULTS["test_slice_mm"], min=0.1)
    test_slice_style: bpy.props.EnumProperty(name="Test slice", default="VERTICAL", items=[
        ("VERTICAL", "Upright, through top", "Upright slice across the seam through the tallest point of the latex"),
        ("HORIZONTAL", "Level", "Level slice at the height below"),
    ])
    test_slice_at: bpy.props.FloatProperty(name="Test slice height", default=DEFAULTS["test_slice_at"], min=0.05, max=0.95, subtype="FACTOR")
    export_dir: bpy.props.StringProperty(name="Export folder", subtype="DIR_PATH", default="//shell_stl")


def _latex_from_context(ctx):
    obj = ctx.active_object
    if obj is None or obj.type != "MESH" or obj.name.startswith((CUT_PREFIX, PIECE_PREFIX)):
        return None
    return obj


class MOLDSHELL_OT_suggest(bpy.types.Operator):
    bl_idname = "moldshell.suggest_cut"
    bl_label = "Suggest Cut"
    bl_description = "Find the flat cut with the least overhang and add it as CUT_auto"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, ctx):
        latex = _latex_from_context(ctx)
        if latex is None:
            self.report({"ERROR"}, "Select the latex scan first")
            return {"CANCELLED"}
        ctx.scene["mold_shell_latex"] = latex.name
        res = suggest_cut(latex, ctx.scene.mold_shell.max_tilt_deg)
        self.report({"INFO"}, f"CUT_auto placed, overhang {res['overhang_pct']:.2f}% of surface")
        return {"FINISHED"}


class MOLDSHELL_OT_build(bpy.types.Operator):
    bl_idname = "moldshell.build"
    bl_label = "Build Shell"
    bl_description = "Build the box, bungee channels and split pieces using the visible CUT planes"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, ctx):
        latex = _latex_from_context(ctx) or bpy.data.objects.get(ctx.scene.get("mold_shell_latex", ""))
        if latex is None:
            self.report({"ERROR"}, "Select the latex scan first")
            return {"CANCELLED"}
        ctx.scene["mold_shell_latex"] = latex.name
        pr = ctx.scene.mold_shell
        try:
            pieces, rep = build_shell(latex, wall_mm=pr.wall_mm, hole_d_mm=pr.hole_d_mm,
                                      holes_per_corner=pr.holes_per_corner, hole_edge_mm=pr.hole_edge_mm,
                                      channel_pairs=pr.channel_pairs, pair_gap_mm=pr.pair_gap_mm,
                                      explode_mm=pr.explode_mm, max_tilt_deg=pr.max_tilt_deg, units=pr.units,
                                      test_slice_mm=pr.test_slice_mm, test_slice_at=pr.test_slice_at,
                                      test_slice_style=pr.test_slice_style)
        except RuntimeError as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        ctx.scene["mold_shell_units_per_mm"] = rep["units_per_mm"]
        self.report({"INFO"}, f"{len(pieces)} pieces, {rep['channels']} channels")
        return {"FINISHED"}


class MOLDSHELL_OT_export(bpy.types.Operator):
    bl_idname = "moldshell.export"
    bl_label = "Export Files"
    bl_description = "Write STLs for each piece and test slice, plus shell.3mf and test_slices.3mf, in millimetres"

    def execute(self, ctx):
        folder = bpy.path.abspath(ctx.scene.mold_shell.export_dir)
        latex = bpy.data.objects.get(ctx.scene.get("mold_shell_latex", ""))
        paths = export_pieces(folder, ctx.scene.mold_shell.units, latex)
        self.report({"INFO"}, f"Exported {len(paths)} files to {folder}")
        return {"FINISHED"}


class MOLDSHELL_PT_panel(bpy.types.Panel):
    bl_label = "Mold Shell"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Mold Shell"

    def draw(self, ctx):
        pr = ctx.scene.mold_shell
        col = self.layout.column(align=True)
        col.label(text="1. Select the latex scan")
        col.operator("moldshell.suggest_cut", icon="MOD_BOOLEAN")
        col.label(text="2. Adjust or add CUT planes (optional)")
        col.operator("moldshell.build", icon="MESH_CUBE")
        col.separator()
        for name in ("wall_mm", "hole_d_mm", "holes_per_corner", "hole_edge_mm", "channel_pairs", "pair_gap_mm", "explode_mm", "max_tilt_deg", "units", "test_slice_style", "test_slice_mm", "test_slice_at"):
            col.prop(pr, name)
        col.separator()
        col.prop(pr, "export_dir")
        col.operator("moldshell.export", icon="EXPORT")


CLASSES = (MoldShellProps, MOLDSHELL_OT_suggest, MOLDSHELL_OT_build, MOLDSHELL_OT_export, MOLDSHELL_PT_panel)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Scene.mold_shell = bpy.props.PointerProperty(type=MoldShellProps)


def unregister():
    del bpy.types.Scene.mold_shell
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)


if __name__ == "__main__":
    register()
