"""Printed boxes to pour rubber in, round the original itself.

Three kinds:
  face    a relief lies on the base, face up; the rubber goes over it.
  block   the original is held to the base, rubber all round. Turned over, the
          hole the base (or a printed pour plug) leaves is where casts are poured.
  halves  the parting plane lies level. A printed bed fills the space of the
          second half, the room under the first half's overhangs included, and
          holds the original up to the parting plane while the first half is
          poured; the box is turned over, the bed comes off, and
          the second half is poured against the first.

Every box is a base and four flat sides. The two end sides (A) carry grooves
that take a tongue on the ends of the other two (B), so only the ends need
clamping: straps round the box, or rods through their ears. Each part comes off
in a straight line: the ends first, along x, then the sides, along y, then the
base. The base steps up inside the sides, so a leak has to turn a corner.

Built in the box's own frame, in mm: x runs from end to end, z is up while
the (first) rubber is poured. In a block the original's base looks down (-z);
in halves it looks at the first end (-x), which stays its fixing for both pours."""
import math

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

import advisor
import insert as ins
import keepoff
import lap
import measure
import mold_shell as ms
import pour
import seam
import split as sp

KINDS = ("face", "block", "halves")
METHODS = ("urethane_pour", "silicone_pour")
RANGE = {"wall_mm": ("Rubber wall", 3.0, 100.0), "depth_mm": ("Rubber depth", 3.0, 100.0)}
# Fixed proportions, all judgment. The sizes someone may want to change are
# with the other limits in mold_materials.json ("Mold box: ...").
EAR = 18.0            # how far the ends stick out past the sides, for the rods and straps
ROD_D = 6.8           # holes for 1/4 in or M6 threaded rod
STRAP_W, STRAP_T = 28.0, 3.0  # a seat for a 1 in strap
PLATE = 6.0           # the base plate
RIB = 1.6             # the ridge round the base that keeps the sides down
PLUG_DEG = 8.0        # taper of the pour plug, so it draws out of the rubber
STUB = 40.0           # a vent up to this long is part of a block's base; others are loose rods
HEAD_W, HEAD_T = 4.0, 2.0  # a loose rod goes in from outside, up to its head
SCREW_IN = 8.0        # least plastic-free room round a screw in the original's base
BED_CLEAR = 0.4       # room between the original and the printed bed
KEY_ROOM = 2.5        # least rubber round a key
GUIDE_D, GUIDE_W = 1.5, 5.0   # the raised line that shows where to cut a block
THROAT, THROAT_MIN = 0.75, 0.35  # share of the pour opening that has to meet the model: under the first it's worth a word, under the second it won't do
FIN = 3.0             # the bed fills in under an overhang where the filling is at least this thick


# ------------------------------------------------------------ the choices

def check(v, data):
    """The choices as they are saved, or why they can't be used."""
    v = v or {}
    m = v.get("method") if v.get("method") in METHODS else METHODS[0]
    t = float(data["materials"][m]["facts"]["thickness_mm"]["value"][0])
    out = {"method": m, "kind": v.get("kind") if v.get("kind") in KINDS else "auto",
           "hold": "glue" if v.get("hold") == "glue" else "screws",
           "cut": v.get("cut") if v.get("cut") in ("none", "side") else "auto",
           "vents": v.get("vents") is not False,
           "parting": v.get("parting") if isinstance(v.get("parting"), dict) else None}
    for k, (label, lo, hi) in RANGE.items():
        x = t if v.get(k) in (None, "") else v[k]
        try:
            x = float(x)
        except (TypeError, ValueError):
            raise RuntimeError(f"{label} needs a number.")
        if not math.isfinite(x) or not lo <= x <= hi:
            raise RuntimeError(f"{label} must be from {lo:g} to {hi:g} mm.")
        out[k] = round(x, 3)
    at = v.get("pour_at")
    if at is not None:  # the pour opening placed by hand: a point on the model. Not there at all when it's the suggested one
        try:
            at = [round(float(x), 2) for x in at]
        except (TypeError, ValueError):
            at = []
        if len(at) != 3 or not all(math.isfinite(x) for x in at):
            raise RuntimeError("The pour opening's place could not be read. Place it on the model again.")
        out["pour_at"] = at
    return out


def limits(data):
    return {k: float(x["value"]) for k, x in data["limits"].items()}


# ------------------------------------------------------------ does it suit

def quick(latex, L):
    """What decides between the three kinds, from the tools the advisor uses,
    without the slow ones (closed gaps come from the advisor, if it ran)."""
    co, tris = ms._world_tris(latex)
    C = ms.Catching(co, tris)
    cen, nrm, area = C.cen, C.nrm, C.area
    z0, H = float(co[:, 2].min()), float(np.ptp(co[:, 2]))
    base = (nrm[:, 2] < -0.98) & (cen[:, 2] < z0 + 0.01 * H + 0.2)
    lift = 100 * C.over(~base, (0.0, 0.0, 1.0)) / C.total
    m = {"lift_pct": lift, "stretch": 1.0 if lift < 1.0 else float(seam.suggest(latex)["ratio"]), "gaps_cm2": None}
    b = measure._flat_back(co, cen, nrm, area, L["relief_flat"])
    if b is not None:
        m["back"] = {"flat": min(1.0, b[0]), "depth_ratio": float(b[1]), "way": [float(x) for x in b[2]], "depth": b[3]}
    return m


def suits(m, L, spouts=()):
    """For each kind: "suited", "possible" or "no", and why; and which to start with."""
    gaps = m.get("gaps_cm2") or []
    relief, b, r = advisor._is_relief(m, L), m.get("back"), m["stretch"]
    out = {}
    if not b or b["flat"] < L["relief_flat"]:
        out["face"] = ("no", "The model has no flat back to lie on, so rubber would run under it.")
    elif not relief:
        out["face"] = ("no", f"It is {b['depth_ratio']:.2f} times as deep as it is wide. An open face suits reliefs up to {L['relief_height']:g} times.")
    elif b["way"][2] > -0.5:
        out["face"] = ("no", "The flat back is not on the floor. Press Lay flat on the Scan tab.")
    else:
        out["face"] = ("suited", "The back is flat, so the rubber goes over the face and peels off in one piece.")
    if gaps:
        out["block"] = ("no", f"{len(gaps)} closed gap{'s' if len(gaps) > 1 else ''} would lock one solid block. Fill {'them' if len(gaps) > 1 else 'it'} with a gap web on the Scan tab, or pour two halves.")
    elif relief:
        out["block"] = ("possible", "It is a flat relief, so an open face does the same with less setup.")
    elif r > L["block_slit"]:
        out["block"] = ("possible", f"The block would have to stretch {r:.1f}×, too far even when cut on one side. Two halves suit it better.")
    elif r > L["block_whole"]:
        out["block"] = ("suited", f"The block has to open {r:.1f}×, so it is cut down one side after it cures.")
    else:
        out["block"] = ("suited", "The original slides out of the base without a cut.")
    out["halves"] = ("no", "It is a flat relief. One pour over its face does it.") if relief else \
        ("suited", "The two halves come away sideways.") if gaps or r > L["block_slit"] else \
        ("possible", "One block is enough here, and has no seam.")
    if any(not _down(s) for s in spouts):
        out = {k: ("no", "A spout on the model points away from the base. A mold box is poured through the base, so take it off first.") for k in KINDS}
    return out, ("face" if relief else "halves" if gaps or r > L["block_slit"] else "block")


def _down(s):
    d = Vector(s["dir"]).normalized()
    return d.z < -0.98


# ------------------------------------------------------------ shapes

def _prism(poly, z0, z1, name="ms_tmp_box"):
    """A polygon (x, y) run from z0 to z1."""
    bm = bmesh.new()
    lo, hi = [bm.verts.new((x, y, z0)) for x, y in poly], [bm.verts.new((x, y, z1)) for x, y in poly]
    bm.faces.new(lo[::-1])
    bm.faces.new(hi)
    for i in range(len(poly)):
        j = (i + 1) % len(poly)
        bm.faces.new((lo[i], lo[j], hi[j], hi[i]))
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return ms._new_obj(name, bm)


def _bar(axis, a0, a1, profile, name="ms_tmp_bar"):
    """A profile run along x (profile points are (y, z)) or y (points (x, z))."""
    bm = bmesh.new()
    at = (lambda a, p: (a, p[0], p[1])) if axis == "x" else (lambda a, p: (p[0], a, p[1]))
    lo, hi = [bm.verts.new(at(a0, p)) for p in profile], [bm.verts.new(at(a1, p)) for p in profile]
    bm.faces.new(lo[::-1])
    bm.faces.new(hi)
    for i in range(len(profile)):
        j = (i + 1) % len(profile)
        bm.faces.new((lo[i], lo[j], hi[j], hi[i]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return ms._new_obj(name, bm)


def _cube(lo, hi, name="ms_tmp_cube"):
    return _prism([(lo[0], lo[1]), (hi[0], lo[1]), (hi[0], hi[1]), (lo[0], hi[1])], lo[2], hi[2], name)


def _stack(levels, rect, name):
    """Rectangles on top of each other, joined: levels are (z, how much bigger
    than rect all round). Two at one height make a step."""
    x0, y0, x1, y1 = rect
    bm = bmesh.new()
    rings = [[bm.verts.new((x, y, z)) for x, y in ((x0 - g, y0 - g), (x1 + g, y0 - g), (x1 + g, y1 + g), (x0 - g, y1 + g))] for z, g in levels]
    bm.faces.new(rings[0][::-1])
    bm.faces.new(rings[-1])
    for a, b in zip(rings, rings[1:]):
        for i in range(4):
            j = (i + 1) % 4
            bm.faces.new((a[i], a[j], b[j], b[i]))
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return ms._new_obj(name, bm)


def _cone(p, d, r0, r1, length, seg=48, name="ms_tmp_cone"):
    """A round bar from p along d: r0 wide at p, r1 at its far end."""
    d = Vector(d).normalized()
    bm = bmesh.new()
    mat = Matrix.Translation(Vector(p) + d * length / 2) @ Vector((0, 0, 1)).rotation_difference(d).to_matrix().to_4x4()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=seg, radius1=r0, radius2=r1, depth=length, matrix=mat)
    return ms._new_obj(name, bm)


def _take(target, cutters):
    """Cut clean shapes out of a clean shape."""
    cutters = [c for c in cutters if c is not None]
    if cutters:
        ins._bool(target, cutters, "DIFFERENCE")
    for c in cutters:
        ms._remove(c)
    return target


def _copy(obj, name, matrix=None):
    me = obj.data.copy()
    me.transform(obj.matrix_world if matrix is None else matrix)
    return ms._new_obj(name, me)


def _main(obj):
    """Just the biggest bit: what a cut leaves loose is dropped."""
    name = obj.name
    bits = ms._split_loose(obj)
    best = max(bits, key=ms._volume)
    for o in bits:
        if o is not best:
            ms._remove(o)
    best.name = best.data.name = name
    return best


# ------------------------------------------------------------ planning

def _tree(co, tris):
    return BVHTree.FromPolygons(co.tolist(), np.asarray(tris).tolist())


def _yaw(co):
    """The turn about the vertical that makes the smallest box, 0 to 90
    degrees; square on unless turning saves something."""
    pts = co[:, :2]
    if len(pts) > 20000:
        pts = pts[:: len(pts) // 20000]
    area = {}
    for a in range(0, 90):
        c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
        area[a] = np.ptp(pts @ (c, s)) * np.ptp(pts @ (-s, c))
    best = min(area, key=area.get)
    return best if area[best] < 0.97 * area[0] else 0


def _parting(latex, spec, catching=None):
    """The parting plane for halves: the person's own cut, or the upright one
    with the least overhang. Returns (point, normal)."""
    p = spec.get("parting")
    if p:
        n = Vector(p["normal"]).normalized()
        lean = math.degrees(math.asin(min(1.0, abs(n.z))))
        if lean > 45:
            raise RuntimeError("That cut is level. Two poured halves part along an upright cut, so both reach the pour opening. Pick an upright cut.")
        if lean > 0.6:
            raise RuntimeError(f"That cut leans {lean:.0f}°. Set its tilt to 0 on the Cuts tab, or pick Best upright cut.")
        n.z = 0
        return Vector(p["point"]), n.normalized()
    had = bpy.data.objects.get("CUT_auto")
    if had is not None:
        had.name = "KEPT_auto"
    try:
        r = ms.suggest_cut(latex, max_tilt_deg=0.0, verbose=False, catching=catching)
        return Vector(r["point"]), Vector(r["normal"])
    finally:
        ms._remove("CUT_auto")
        if had is not None:
            had.name = "CUT_auto"


def _blocked(tree, cen, up, n):
    """Which triangles catch on the rubber however the bed is shaped: the half
    that touches them, the first (pulled along n) for those that look up and the
    second for those that look down, has another part of the model in its way.
    up: how far each one looks along n, -1 to 1."""
    tol = math.sin(math.radians(2.0))
    out = np.zeros(len(cen), bool)
    for k in np.nonzero(np.abs(up) > tol)[0]:
        d = n if up[k] > 0 else -n
        out[k] = tree.ray_cast(Vector(cen[k]) + d * 0.05, d)[0] is not None
    return out


def _spots(co, tris, z, most=4):
    """Where screws can go up into the original: well inside its base, spread out."""
    info = sp.section_info(co, tris, (0, 0, z), (0, 0, 1))
    pts, dep = [], []
    for isl in info["islands"]:
        ok = np.argwhere(isl["dep"] >= SCREW_IN)
        if len(ok) > 400:
            ok = ok[:: len(ok) // 400]
        for j, i in ok:
            pts.append(sp._to_world(info, j, i)[:])
            dep.append(isl["dep"][j, i])
    if not pts:
        return []
    pts, dep = np.array(pts), np.array(dep)
    span = float(np.ptp(pts, axis=0).max())
    n = min(most, 1 if span < 40 else 2 if span < 120 else 4)
    if n == 1:
        return [pts[int(np.argmax(dep))]]
    # spread out, but not right at the edge of what's allowed
    ok = pts[dep >= min(2 * SCREW_IN, np.percentile(dep, 60))]
    got = [ok[int(np.argmax(np.linalg.norm(ok - ok.mean(0), axis=1)))]]
    while len(got) < n:
        d = np.min([np.linalg.norm(ok - g, axis=1) for g in got], axis=0)
        k = int(np.argmax(d))
        if d[k] < 25:
            break
        got.append(ok[k])
    return got


def _cm3(mm3):
    v = mm3 / 1000
    return f"{v:.0f} cm³" if v >= 10 else f"{max(v, 0.1):.1f} cm³"


def _cone_points(at, z, d, face):
    """Points on the side of a pour plug from z down to the face it stands on, its top left out: [(point, which way is out)]."""
    out, r = [], d / 2
    for h in np.linspace(face, max(face, z - r), 8):
        for a in np.linspace(0, 2 * math.pi, 13)[:-1]:
            c, s = math.cos(a), math.sin(a)
            q = r + (z - h) * math.tan(math.radians(PLUG_DEG))
            out.append((Vector((at[0] + q * c, at[1] + q * s, float(h))), Vector((c, s, 0))))
    return out


def _hand_rod(P, tree, hand, d, near):
    """The pour plug at the place chosen by hand, or why it can't go there.
    near: how far off the surface the place may be, in mm: a preview is worked
    out on a lighter copy of the model."""
    x, y, z = hand
    up, r = Vector((0, 0, 1)), d / 2
    under = lambda a, b: tree.ray_cast(Vector((a, b, -1000.0)), up)[0]  # noqa: E731
    P["pour"]["bad"] = True  # until it's known to work
    h = under(x, y)
    if h is None or abs(h.z - z) > near:
        inside = tree.ray_cast(Vector((x, y, z - 0.3)), -up)
        if h is None or h.z > z or inside[0] is not None and inside[1].z < 0:
            raise Unsuited("The pour opening is on a side that faces away from the base. Casts are poured in through the base, so choose a place that faces it.", P)
        raise Unsuited("Another part of the model is between this place and the base, so a straight pour opening cannot reach it. Choose a place with a clear way to the base.", P)
    z = float(h.z)
    ring = [(0.0, 0.0)] + [(q * math.cos(a), q * math.sin(a)) for q in (0.35 * r, 0.65 * r, 0.92 * r) for a in np.linspace(0, 2 * math.pi, 17)[:-1]]
    hits = [under(x + a, y + b) for a, b in ring]
    share = sum(1 for q in hits if q is not None and -r <= q.z - z <= 1.2 * r) / len(ring)
    if share < THROAT_MIN:
        raise Unsuited(f"The model is too narrow here for a {d:g} mm pour opening. Choose a wider place, or set a smaller pour spout under Air vents on the Scan tab.", P)
    if share < THROAT:
        P["notes"].append(f"Only about {5 * round(20 * share)}% of the pour opening meets the model here, so casts fill slowly. Move it in from the edge.")
    side = [p for p, _ in _cone_points((x, y), z, d, 0.0)] if z > r + KEY_ROOM else []
    within = sum(1 for p in side if (h := tree.ray_cast(p, up))[0] is not None and h[1].z > 0)
    if within > 0.05 * len(side):
        raise Unsuited("The pour opening would run into another part of the model here, because it widens on its way out. Choose a place with more room around it.", P)
    if any(tree.find_nearest(p)[3] < KEY_ROOM for p in side):
        P["notes"].append("The pour opening runs close beside another part of the model, so the rubber between them is thin and may tear.")
    P["pour"]["bad"] = False
    return {"kind": "pour", "at": [float(x), float(y)], "z": z, "d": d}


def _hand_fits(P, tree, co):
    """Whether the plug placed by hand stays inside the box's sides, and for two
    halves, whether the cast's sprue comes out of the rubber with the cast."""
    x, y, z = P["pour"]["at"]
    q, face, (x0, y0, z0, x1, y1, z1) = P["frame"].inverted() @ Vector((x, y, z)), P["face"], P["cav"]
    root = P["pour"]["d"] / 2 + (z - face) * math.tan(math.radians(PLUG_DEG))
    free = min(q.y - y0, y1 - q.y, q.z - z0, z1 - q.z) if P["kind"] == "halves" else min(q.x - x0, x1 - q.x, q.y - y0, y1 - q.y)
    if free < root + 1.0:
        P["pour"]["bad"] = True
        raise Unsuited("The pour opening would run into the side of the box here, because it widens on its way out. Choose a place nearer the middle, or a thicker rubber wall.", P)
    if P["kind"] != "halves":
        return
    n = P["normal"]
    side = [(p, o.dot(n)) for p, o in _cone_points((x, y), z, P["pour"]["d"], face) if abs(o.dot(n)) > 0.3]
    # each half leaves along n, the second one the other way: is the model in the way of the rubber on the sprue?
    caught = sum(1 for p, o in side if tree.ray_cast(p, n if o > 0 else -n)[0] is not None)
    if caught > 0.1 * len(side):
        P["notes"].append("The cast's sprue is caught in the rubber at this place, because another part of the model is in the way. Cut the rubber beside it, or choose a place nearer the parting line.")


def _vents(co, tris, tree, rods, face, vent_d, vmin, place=True, shut=False):
    """The rods with a vent added for each pocket of air that a straight one
    reaches (unless place is False), and how big the pockets are that stay (mm³).
    shut: the base is closed, so air leaves through the rods alone."""
    rods = list(rods)
    have = [{"kind": r["kind"], "top": [*r["at"], face], "dir": (0, 0, -1), "d": r["d"], "h": r["z"] - face} for r in rods]
    info, stuck = pour.air_traps(co, tris, have, "base", shut=shut), []
    for p in info["pockets"]:
        if p["volume"] < vmin:
            continue
        q = np.array(p["top"], float)
        if any(np.hypot(*(q[:2] - r["at"])) < 1.5 * vent_d + r["d"] / 2 for r in rods if r["kind"] == "vent" or not r.get("own")):
            continue
        ring = [(0, 0)] + [(math.cos(a) * vent_d / 2, math.sin(a) * vent_d / 2) for a in np.linspace(0, 2 * math.pi, 9)[:-1]]
        clear = place and q[2] > face + 1 and tree.ray_cast(Vector((q[0], q[1], q[2] - 0.6)), Vector((0, 0, -1)), q[2] - face)[0] is None and all(
            (h := tree.ray_cast(Vector((q[0] + a, q[1] + b, q[2] - vent_d)), Vector((0, 0, -1)), max(0.1, q[2] - vent_d - face)))[0] is None for a, b in ring)
        if clear:
            rods.append({"kind": "vent", "at": [float(q[0]), float(q[1])], "z": float(q[2]), "d": vent_d})
        else:
            stuck.append(p["volume"])
    return rods, stuck


def _ways(P, latex, co, tris, tree, spouts, settings, line=None):
    """The rods the rubber goes round (the pour opening and the vents, all down
    through the base), how high the box's floor is, and the screws that hold the
    original. line: the parting plane (point, normal) a pour plug has to stand on."""
    kind, spec, L, t = P["kind"], P["spec"], P["L"], P["spec"]["wall_mm"]
    pour_d, vent_d = float(settings.get("pour_d_mm", 20)), float(settings.get("vent_d_mm", 6))
    vmin = float(settings.get("vent_min_mm3", 100))
    rods, face = [], L["box_seat_mm"]
    if spouts:
        face = 0.0  # the spouts' own ends sit on the box
        for s in spouts:
            rods.append({"kind": s.get("kind", "pour"), "at": [float(s["top"][0]), float(s["top"][1])], "z": float(s["top"][2]) + float(s["h"]),
                         "d": float(s["d"]), "own": True})
    elif kind != "face":
        info = pour.air_traps(co, tris, (), "base")
        P["open_mm2"] = info["open_area"]
        hand, small = spec.get("pour_at"), info["open_area"] < math.pi * (pour_d / 2) ** 2
        if small:
            if line:  # on the parting plane, so each half lets go of it
                nn, u, v = sp._basis(tuple(line[1]))
                segs = sp._section_segs(co, tris, np.array(line[0]), nn, u, v)
                q = segs.reshape(-1, 2)
                w = np.array(line[0]) + q[:, :1] * np.array(u) + q[:, 1:] * np.array(v)
                at = w[int(np.argmin(w[:, 2]))]
            else:
                sug, _ = pour.suggest(co, tris, (), "base", vent_d, 20.0, 1e12, pour_d, t)
                at = np.array(next(s for s in sug if s["kind"] == "pour")["point"])
            rods.append({"kind": "pour", "at": [float(at[0]), float(at[1])], "z": float(at[2]), "d": pour_d})
        if hand:
            P["pour"] = {"by": "hand", "at": hand, "d": pour_d, "closed": not small}
            usual, rods = rods, [_hand_rod(P, tree, hand, pour_d, max(1.5, float(np.ptp(co, axis=0).max()) / 150))]
            P["pour"]["at"] = [round(v, 3) for v in (*rods[0]["at"], rods[0]["z"])]
        elif small:
            P["pour"] = {"by": "suggested", "at": [*rods[0]["at"], rods[0]["z"]], "d": pour_d}
        if small or hand:
            face = -t
    P["face"] = face
    if kind != "face":
        P.setdefault("pour", {"by": "spouts" if spouts else "base"})
        by_hand, vents = P["pour"]["by"] == "hand", spec["vents"]
        if vents or by_hand:
            rods, stuck = _vents(co, tris, tree, rods, face, vent_d, vmin, vents, by_hand)
            worse = False
            if by_hand and stuck:
                _, was = _vents(co, tris, tree, usual, -t if usual else L["box_seat_mm"], vent_d, vmin, vents, bool(usual))
                worse = sum(stuck) > sum(was) + vmin
                if worse:
                    P["notes"].append(f"This place for the pour opening traps air: {_count(len(stuck), 'pocket')}, about {_cm3(sum(stuck))}, "
                                      f"{'where no straight vent reaches' if vents else 'without air vents'}. The suggested place leaves {_cm3(sum(was)) if was else 'none'}.")
            if stuck and vents and not worse:
                P["notes"].append(f"{_count(len(stuck), 'air pocket')} cannot be reached by a straight vent. Tip and tap the mold while pouring the cast.")
        if spouts and spec.get("pour_at"):
            P["notes"].append("The model has its own spouts, so the pour opening placed by hand is not used.")
    P["rods"] = rods
    # --- screws up into the original
    P["screws"] = []
    if spec["hold"] == "screws":
        mine = [r for r in rods if r["kind"] == "pour"]
        P["screws"] = [[*r["at"], face] for r in mine] if mine else [[float(p[0]), float(p[1]), face] for p in _spots(co, tris, max(0.3, face + 0.3))]
        if not P["screws"]:
            P["notes"].append("The original's base is too small for a screw. Glue it down.")


def plan(latex, spec, data, settings, spouts=(), measured=None, progress=None):
    """Everything about the box but its solids. measured: the advisor's own
    measurements, if this model has them."""
    say = progress or (lambda t: None)
    L, spec = limits(data), check(spec, data)
    if ms._open_edges(latex.data):
        raise RuntimeError("The model has holes in its surface, so the rubber cannot be worked out. Press Repair mesh on the Scan tab.")
    say("Checking which box suits it")
    m = measured or quick(latex, L)
    if measured and measured.get("back"):
        co_, tr_ = ms._world_tris(latex)
        b = measure._flat_back(co_, *ms._tri_data(co_, tr_), flat=L["relief_flat"])
        m = dict(m, back=dict(m["back"], way=[float(x) for x in b[2]]))
    fit, start = suits(m, L, spouts)
    kind = spec["kind"] if spec["kind"] != "auto" else start
    P = {"spec": spec, "kind": kind, "suggest": start, "L": L, "notes": [], "gaps_known": m.get("gaps_cm2") is not None,
         "fit": {k: {"fit": a, "why": b} for k, (a, b) in fit.items()}, "stretch": round(m["stretch"], 2)}
    if fit[kind][0] == "no":
        raise Unsuited(fit[kind][1], P)
    co, tris = ms.outside(latex)
    co, tris = np.asarray(co, float), np.asarray(tris)
    tree = _tree(co, tris)
    t, depth = spec["wall_mm"], spec["depth_mm"]
    top = float(co[:, 2].max())
    if kind == "halves":
        say("Finding the parting plane")
        P["point"], P["normal"] = _parting(latex, spec)
        n, K = P["normal"], keepoff.now()
        over = K.crossed(P["point"], n) if K else []
        if over:
            P["notes"].append(f"The halves part across {advisor.said_places(over, len(K))}." + ("" if spec.get("parting") else " No upright cut that was tried keeps off."))
        cen, nrm, area = ms._tri_data(co, tris)
        d = P["point"].dot(n)
        # The bed opens straight up from the lowest point of whatever is under the
        # parting plane, so the first half reaches down round it, and it stands up
        # under what hangs over it above the plane, so the second half reaches up
        # there. What still catches is what has another part of the model in the way
        # (_blocked). The side with less facing down goes first: less for the bed to fill.
        s_, up_ = cen @ np.array(n) - d, nrm @ np.array(n)
        tol = math.sin(math.radians(2.0))
        a, b = float(area[(s_ > 0) & (up_ < -tol)].sum()), float(area[(s_ < 0) & (up_ > tol)].sum())
        if b < a:
            n, d, a = -n, -d, b
            P["normal"] = n
        P["catch_pct"] = round(100 * a / float(area.sum()), 1)  # at a plain parting plane, without the bed's help
        P["overhang_pct"] = round(100 * float(area[_blocked(tree, cen, nrm @ np.array(n), n)].sum()) / float(area.sum()), 1)
        side = (co @ np.array(n)) - d
        if side.max() < 2 or side.min() > -2:
            raise RuntimeError("That cut misses the model, or only just touches it. Move it nearer the middle.")
    # --- the way in, and the way out for the air: all through the base
    say("Finding where air gets stuck")
    _ways(P, latex, co, tris, tree, spouts, settings, (P["point"], P["normal"]) if kind == "halves" else None)
    face = P["face"]
    # --- the box, in its own frame
    ez = Vector((0, 0, 1))
    if kind == "halves":
        n = P["normal"]
        X, Y, Z = ez, n.cross(ez), n
        P["frame"] = Matrix((X, Y, Z)).transposed().to_4x4()
        P["frame"].translation = n * P["point"].dot(n)
    else:
        a = math.radians(_yaw(co))
        X = Vector((math.cos(a), math.sin(a), 0))
        if np.ptp(co @ np.array(X)) < np.ptp(co @ np.array(ez.cross(X))):
            X = ez.cross(X)
        P["frame"] = Matrix((X, ez.cross(X), ez)).transposed().to_4x4()
    lc = co @ np.array(P["frame"].to_3x3()) - np.array(P["frame"].to_3x3()).T @ np.array(P["frame"].translation)
    lo, hi = lc.min(0), lc.max(0)
    if kind == "halves":
        P["cav"] = [face, lo[1] - t, lo[2] - depth, top + t, hi[1] + t, hi[2] + depth]
    else:
        P["cav"] = [lo[0] - t, lo[1] - t, face, hi[0] + t, hi[1] + t, top + depth]
    P["cav"] = [float(x) for x in P["cav"]]
    if (P.get("pour") or {}).get("by") == "hand":
        _hand_fits(P, tree, co)
    # --- where a block is cut open
    P["guide"] = None
    closed = kind == "block" and (P.get("pour") or {}).get("closed")  # rubber under a base that would have been open
    if closed:
        P["fit"]["block"]["why"] = "The base is closed around the pour opening, so the block is cut down one side after it cures."
        if spec["cut"] == "none":
            P["notes"].append("The base is closed around the pour opening. Without a cut, the original cannot come out of the block.")
    if kind == "block" and (closed and spec["cut"] != "none" or spec["cut"] == "side" or spec["cut"] == "auto" and m["stretch"] > L["block_whole"]):
        s = seam.suggest(latex, 1.0001)
        if s.get("needed"):
            out = P["frame"].to_3x3().transposed() @ Vector(s["out"])
            pt = P["frame"].inverted() @ Vector(s["point"])
            on = "x" if abs(out.x) > abs(out.y) else "y"
            x0, y0, z0, x1, y1, z1 = P["cav"]
            along = pt.y if on == "x" else pt.x
            a0, a1 = (y0, y1) if on == "x" else (x0, x1)
            P["guide"] = {"on": on, "side": 1 if (out.x if on == "x" else out.y) > 0 else 0,
                          "at": min(max(along, a0 + 8), a1 - 8), "top": min(s["top"] + 10.0, z1 - depth / 2)}
        elif closed:  # nothing on the model says where: the side nearest the opening, all the way up
            q = P["frame"].inverted() @ Vector(P["pour"]["at"])
            x0, y0, _, x1, y1, z1 = P["cav"]
            _, on, side, at = min((q.x - x0, "x", 0, q.y), (x1 - q.x, "x", 1, q.y), (q.y - y0, "y", 0, q.x), (y1 - q.y, "y", 1, q.x))
            P["guide"] = {"on": on, "side": side, "at": float(at), "top": top}
        elif spec["cut"] == "side":
            P["notes"].append("Nothing on this model needs a cut: it slides out of the block.")
    deep = (max(P["cav"][5], -P["cav"][2]) if kind == "halves" else P["cav"][5] - face)
    if deep > L["box_brace_mm"]:
        P["notes"].append(f"The rubber stands {deep:.0f} mm deep. Hold a board against each side so the walls cannot bow.")
    if not P["gaps_known"] and kind == "block":
        P["notes"].append("Closed gaps were not checked, and one would lock a block. Recommend a mold looks for them.")
    if kind != "halves" and fit[kind][0] == "possible" and spec["kind"] != "auto":
        P["notes"].append(fit[kind][1])
    if P.get("overhang_pct", 0) > L["thin_skin_overhang"]:
        P["notes"].append(f"{P['overhang_pct']:g}% of the surface still catches at this cut. The rubber has to flex past it.")
    return P


class Unsuited(RuntimeError):
    """This kind of box, or the place for its pour opening, doesn't suit the model; plan has what does."""

    def __init__(self, why, plan_):
        super().__init__(why)
        self.plan = plan_


def _count(n, w):
    return f"{n} {w}{'' if n == 1 else 's'}"


# ------------------------------------------------------------ solids

def _part(obj, name, label, kind, pull, order, down):
    """A finished part. pull and down are in the box's frame; down is the way
    it lies on the printer."""
    return {"obj": obj, "name": name, "label": label, "kind": kind, "pull": pull, "order": order, "down": down}


def _sides(P, z_lo, z_hi, base_top=None, fills=()):
    """The four sides, from z_lo to z_hi. base_top: the floor's height, when the
    base has a ridge to hook. fills: the fill lines (height, which way is out)."""
    x0, y0, _, x1, y1, _ = P["cav"]
    L = P["L"]
    w, g, ph = L["box_wall_mm"], L["box_gap_mm"], L["box_rim_mm"]
    pr, root = min(2.5, 0.35 * w), 0.8 * w
    tip = root - 2 * pr
    H = z_hi - z_lo
    out = []

    def lines(axis, at, s, a0, a1):
        """The grooves along the inside of a side whose face is at `at`, plastic toward s."""
        got = []
        for z, up in fills:
            d, h = 0.6, 1.2
            got.append(_bar(axis, a0, a1, [(at - s * 0.5, z), (at, z), (at + s * d, z + up * h / 2), (at, z + up * h), (at - s * 0.5, z + up * h)]))
        if base_top is not None:
            zc, r = base_top - ph / 2, RIB
            got.append(_bar(axis, a0, a1, [(at - s * 0.5, zc - r - 0.4 - g), (at, zc - r - 0.4 - g), (at + s * (r + g), zc - 0.4 - g), (at + s * (r + g), zc + 0.4 + g),
                                           (at, zc + r + 0.4 + g), (at - s * 0.5, zc + r + 0.4 + g)]))
        return got

    def guide(on, side, at, s):
        c = P.get("guide")
        if not c or c["on"] != on or c["side"] != side:
            return []
        a, h = c["at"], GUIDE_W / 2
        poly = [(at - s * 0.5, a - h), (at, a - h), (at + s * GUIDE_D, a), (at, a + h), (at - s * 0.5, a + h)]
        if on == "y":
            poly = [(q, p) for p, q in poly]
        return [_prism(poly, base_top - 0.01, c["top"])]

    # the ends, at x0 and x1
    ylo, yhi = y0 - w - EAR, y1 + w + EAR
    n_rod = max(2, int(math.ceil(H / 150.0)) + 1)
    n_strap = max(1, int(round(H / 100.0)))
    for side, (at, s) in enumerate(((x0, -1), (x1, 1))):
        def groove(yc):
            a, b, dp = root / 2 + g, tip / 2 + g, pr + g
            return [(at, yc - a), (at + s * dp, yc - b), (at + s * dp, yc + b), (at, yc + a)]
        poly = [(at, ylo)] + groove(y0 - w / 2) + groove(y1 + w / 2) + [(at, yhi), (at + s * w, yhi), (at + s * w, ylo)]
        o = _prism(poly, z_lo, z_hi, f"BOX_END_{side + 1}")
        cut = lines("y", at, s, y0 - 2, y1 + 2) + guide("x", side, at, s)
        for ys, edge in ((y0 - w - EAR / 2 + 0.5, ylo), (y1 + w + EAR / 2 - 0.5, yhi)):
            for k in range(n_rod):
                z = z_lo + 10 + (H - 20) * k / (n_rod - 1)
                cut.append(_cone((at - s * 5, ys, z), (s, 0, 0), ROD_D / 2, ROD_D / 2, w + 10, 32))
            for k in range(n_strap):
                z = z_lo + H * (k + 0.5) / n_strap
                h = min(STRAP_W / 2, H / 2 - 3)
                e = 1 if edge == yhi else -1
                cut.append(_cube((min(at - s * 5, at + s * (w + 5)), min(edge - e * STRAP_T, edge + e * 5), z - h), (max(at - s * 5, at + s * (w + 5)), max(edge - e * STRAP_T, edge + e * 5), z + h)))
        _take(o, cut)
        out.append(_part(o, o.name, f"End {side + 1}", "box", (s, 0, 0), 1, (s, 0, 0)))
    # the sides between them, with a tongue on each edge
    for side, (at, s) in enumerate(((y0, -1), (y1, 1))):
        yc = at + s * w / 2
        def tongue(x, e):
            return [(x, yc - root / 2), (x + e * pr, yc - tip / 2), (x + e * pr, yc + tip / 2), (x, yc + root / 2)]
        ya, yb = min(at, at + s * w), max(at, at + s * w)
        poly = [(x0, ya), (x1, ya)] + tongue(x1, 1) + [(x1, yb), (x0, yb)] + tongue(x0, -1)[::-1]
        o = _prism(poly, z_lo, z_hi, f"BOX_SIDE_{side + 1}")
        # the grooves run out through both edges: nothing to catch on, and the ends close them
        _take(o, lines("x", at, s, x0 - pr - 1, x1 + pr + 1) + guide("y", side, at, s))
        out.append(_part(o, o.name, f"Side {side + 1}", "box", (0, s, 0), 2, (0, s, 0)))
    P["strap_mm"] = round(2 * (x1 - x0 + 2 * w) + 2 * (yhi - ylo))
    P["rod_mm"] = round(x1 - x0 + 2 * w)
    P["straps"], P["rods_n"] = n_strap, 2 * n_rod
    return out


def _grown_foot(M, axis, seat, g):
    """The original's base, a little bigger all round, to sink it into the box:
    everything of M within `seat` of the face it stands on. axis 2: M stands
    on z = 0 of its frame; 0: on x = 0."""
    e = Vector((0, 0, 1)) if axis == 2 else Vector((1, 0, 0))
    big = max(M.dimensions) * 4 + 100
    slab = _copy(M, "ms_tmp_foot")
    lid = ms._halfspace(e * (seat + 2.0), -e, big)
    ms._fast_bool(slab, lid, "INTERSECT")
    ms._remove(lid)
    if not len(slab.data.polygons):
        ms._remove(slab)
        return None
    up = ms._offset_solid(slab, g, max(0.25, min(0.5, max(slab.dimensions) / 900)), "ms_tmp_footup", merge=0.05)
    ms._remove(slab)
    floor = ms._halfspace(Vector((0, 0, 0)), e, big)
    ms._fast_bool(up, floor, "INTERSECT")
    ms._remove(floor)
    return up


def _heights(M, rect, cell):
    """From straight below, over a grid of points: how low the original starts
    (nan where there's nothing), and at the parting plane (z = 0) whether the
    point is inside it and how far above the plane it starts again."""
    x0, y0, x1, y1 = rect
    nx, ny = int((x1 - x0) / cell) + 2, int((y1 - y0) / cell) + 2
    xs, ys = x0 + np.arange(nx) * cell, y0 + np.arange(ny) * cell
    co, tris = ms._world_tris(M)
    tree = _tree(co, tris)
    zb = float(co[:, 2].min()) - 1.0
    up = Vector((0, 0, 1))
    low = np.full((nx, ny), np.nan)
    inside = np.zeros((nx, ny), bool)
    above = np.full((nx, ny), np.inf)
    mlo, mhi = co.min(0) - cell, co.max(0) + cell
    ray = tree.ray_cast
    for i in range(nx):
        if not mlo[0] <= xs[i] <= mhi[0]:
            continue
        for j in range(ny):
            if not mlo[1] <= ys[j] <= mhi[1]:
                continue
            h = ray((xs[i], ys[j], zb), up)
            if h[0] is None:
                continue
            if h[0].z < 0:
                low[i, j] = h[0].z
                h = ray((xs[i], ys[j], 0.0), up)
                if h[0] is None:
                    continue
                inside[i, j] = h[1].z > 0
            above[i, j] = h[0].z
    return xs, ys, low, inside, above


def _spread(g, n):
    """A mask grown by n cells."""
    for _ in range(n):
        q = g.copy()
        q[1:] |= g[:-1]
        q[:-1] |= g[1:]
        q[:, 1:] |= g[:, :-1]
        q[:, :-1] |= g[:, 1:]
        g = q
    return g


def _shadow(xs, ys, low, top=3.0):
    """The space the lower half sweeps when the bed is drawn off it: each
    column from its lowest point up past the parting plane. Goes into a grown
    solid with the half itself, which rounds off the grid's steps. top: one
    height, or one for each point."""
    got = ~np.isnan(low)
    q = got[:-1, :-1] & got[1:, :-1] & got[:-1, 1:] & got[1:, 1:]
    if not q.any():
        return np.zeros((0, 3)), np.zeros((0, 3), int)
    nx, ny = low.shape
    X, Y = np.meshgrid(xs, ys, indexing="ij")
    bot = np.stack([X, Y, np.where(got, low, 0)], 2).reshape(-1, 3)
    tp = np.stack([X, Y, np.full(low.shape, top)], 2).reshape(-1, 3)
    N = nx * ny
    i, j = np.nonzero(q)
    a, b, c, d = i * ny + j, (i + 1) * ny + j, (i + 1) * ny + j + 1, i * ny + j + 1
    t = [np.stack([a, c, b], 1), np.stack([a, d, c], 1), np.stack([a, b, c], 1) + N, np.stack([a, c, d], 1) + N]
    Q = np.zeros((nx + 1, ny + 1), bool)
    Q[1:-1, 1:-1] = q
    q0 = Q[1:-1, 1:-1]
    for nb, (p, r) in ((Q[:-2, 1:-1], (d, a)), (Q[2:, 1:-1], (b, c)), (Q[1:-1, :-2], (a, b)), (Q[1:-1, 2:], (c, d))):
        edge = (~nb & q0)[i, j]
        p, r = p[edge], r[edge]
        t += [np.stack([p, r, r + N], 1), np.stack([p, r + N, p + N], 1)]
    t = np.vstack(t)
    used, inv = np.unique(t, return_inverse=True)
    return np.vstack([bot, tp])[used], inv.reshape(-1, 3)


def _low_near(h, n):
    """The lowest value within n cells of each cell, in a round neighborhood."""
    out = h.copy()
    for i in range(-n, n + 1):
        for j in range(-n, n + 1):
            if (i or j) and i * i + j * j <= (n + 0.5) ** 2:
                a, b = max(0, i), max(0, j)
                c, d = h.shape[0] + min(0, i), h.shape[1] + min(0, j)
                out[a:c, b:d] = np.minimum(out[a:c, b:d], h[a - i:c - i, b - j:d - j])
    return out


def _into(tree, x, y, z):
    """How far to go on up into the original from its underside at (x, y, z), never near its far side."""
    k = tree.ray_cast(Vector((x, y, float(z) + 0.02)), Vector((0, 0, 1)))
    return min(2.0, 0.5 * k[3]) if k[0] is not None else 0.0


def _filling(xs, ys, low, inside, above, slots, tree, cell, clear):
    """What stands on the bed under the overhangs of the upper side. Only where
    nothing of the original is below, so it comes away with the bed. Returns
    (the bed's height there, the second rubber's height there), nan elsewhere,
    both still to be grown by `clear` all round, which rounds off the grid's
    steps: the bed then ends `clear` short of the original, the rubber goes
    right up to it. None when there's nothing to fill. slots: cells a vent rod
    runs through."""
    free = np.isnan(low) & np.isfinite(above) & (above > clear + 0.5) & ~slots
    core = sp._depth(free, cell) > max(FIN / 2, 1.5 * cell)
    if not core.any():
        return None
    wide = _spread(core, int(math.ceil(FIN / 2 / cell)) + 1) & free
    n = int(math.ceil(clear / cell))
    solid = inside | ~np.isnan(low)
    # the edge that shows from below goes in by what it is grown again
    rim = lambda m: sp._depth(np.pad(m, 1), cell)[1:-1, 1:-1] > clear  # noqa: E731
    # the bed: short of the lowest bit of the overhang near each cell, and of the original beside it
    h = np.where(solid, 0.0, above)
    h = _low_near(h, 2 * n + 1) - 2 * clear
    bed = np.where(rim(wide) & (h > 0.3), h, np.nan)
    if np.isnan(bed).all():
        return None
    # the rubber: a little way into the original, but never out through its far side
    full = np.full(low.shape, np.nan)
    for i, j in np.argwhere(wide):
        full[i, j] = above[i, j] - clear + _into(tree, xs[i], ys[j], above[i, j])
    # and into the original's side where that comes up through the parting plane
    edge = _spread(wide, n + 2) & inside & ~wide
    if edge.any():
        side = -_low_near(np.where(np.isnan(full), np.inf, -full), n + 2)
        full = np.where(edge, np.minimum(side, above - clear - 0.1), full)
    full = np.where(rim(wide | edge) & np.isfinite(full) & (full > 0.2), full, np.nan)
    return bed, full


def _columns(xs, ys, top, grow, cell, box, name):
    """Columns from under the parting plane up to top (heights on the grid, nan
    where there are none), grown by `grow` and kept inside box."""
    co, t = _shadow(xs, ys, np.where(np.isnan(top), np.nan, -2.0), np.where(np.isnan(top), 0.0, top))
    if not len(t):
        return None
    me = bpy.data.meshes.new("ms_tmp_fill")
    me.from_pydata(co.tolist(), [], t.tolist())
    me.update()
    raw = ms._new_obj("ms_tmp_fill", me)
    o = ms._offset_solid(raw, grow, max(0.35, cell * 0.9), name, merge=0.05)
    ms._remove(raw)
    room = _cube(*box)
    ms._fast_bool(o, room, "INTERSECT")
    ms._remove(room)
    return o


def _keys(P, xs, ys, low, above, filled, cell):
    """Where the round keys go on the parting face: in plain rubber, well away
    from the original and the edges, spread as far apart as they'll go."""
    x0, y0, _, x1, y1, _ = P["cav"]
    X, Y = np.meshgrid(xs, ys, indexing="ij")
    want = P["L"]["box_key_mm"] / 2
    free = np.isnan(low) & (above > want + 3) & ~filled
    free[[0, -1], :] = free[:, [0, -1]] = False
    dep = np.minimum(sp._depth(free, cell), np.minimum(np.minimum(X - x0, x1 - X), np.minimum(Y - y0, y1 - Y)))
    best = ([], 0)
    r = want
    while r >= 2.5:
        ok = np.argwhere(dep >= r + KEY_ROOM)
        if len(ok):
            pts = np.stack([xs[ok[:, 0]], ys[ok[:, 1]]], 1)
            mid = np.array([(x0 + x1) / 2, (y0 + y1) / 2])
            got = [pts[int(np.argmax(np.linalg.norm(pts - mid, axis=1)))]]
            while len(got) < 4:
                d = np.min([np.linalg.norm(pts - q, axis=1) for q in got], axis=0)
                if d.max() < 5 * r:
                    break
                got.append(pts[int(np.argmax(d))])
            if len(got) > len(best[0]):
                best = (got, r)
            if len(got) >= 4:
                break
        r *= 0.85
    return best


def _key(p, r, sink=0.0, grow=0.0):
    """A key: a blunt cone standing on the parting plane, 27 degrees of draft."""
    h = 0.8 * r
    s = 0.4 * r / h
    return _cone((p[0], p[1], -sink), (0, 0, 1), r + sink * s + grow, 0.6 * r + grow, h + sink + grow, 40)


def _shut_in(tree, tip, down, long):
    """Whether a rod lies all the way under an overhang the bed fills."""
    if tip.z <= 0:
        return False
    for f in np.linspace(0.02, 0.98, 25):
        p = tip + down * (long * float(f))
        if tree.ray_cast(p, Vector((0, 0, 1)))[0] is None or tree.ray_cast(p, Vector((0, 0, -1)))[0] is not None:
            return False
    return True


def _sink(tree, tip, up, rad):
    """How far a printed plug or vent goes on into the original, so the two are one."""
    thick = tree.ray_cast(tip + up * 0.3, up)
    return min(rad * 1.5 + 1.0, 0.5 * thick[3] if thick[0] is not None else 1.0)


def build(latex, P, preview=False, progress=None):
    """The solids of the box, in the scan's own coordinates. Returns
    (parts, looks, report): parts to print, and the rubber and the original
    standing in the box, to look at."""
    say = progress or (lambda t: None)
    kind, L, F = P["kind"], P["L"], P["frame"]
    x0, y0, z0, x1, y1, z1 = P["cav"]
    w, g, ph = L["box_wall_mm"], L["box_gap_mm"], L["box_rim_mm"]
    face, Fi = P["face"], F.inverted()
    halves = kind == "halves"
    down = Vector((-1, 0, 0)) if halves else Vector((0, 0, -1))  # the way the original's base looks, in the box's frame
    M = ms.solid_copy(latex, "ms_tmp_model", Fi)  # its bodies as one, or the rubber where they meet is taken off twice
    mco, mtris = ms._world_tris(M)
    mtree = _tree(mco, mtris)
    rep = {"notes": list(P["notes"])}

    # --- the plug and the vents: printed, and part of what the rubber goes round
    def at(r, z):
        return Fi @ Vector((r["at"][0], r["at"][1], z))
    stubs, loose, inner = [], [], []
    thick_face = w if halves else ph + PLATE  # the plastic the original stands on
    for r in P["rods"]:
        tip = at(r, r["z"])
        long = r["z"] - face
        rad = r["d"] / 2
        sink = 0.0 if r.get("own") else _sink(mtree, tip, -down, rad)
        solo = r["kind"] == "vent" and not r.get("own") and (halves or long > STUB)
        r["late"] = bool(solo and halves and (tip.z < -(rad + 0.5) or _shut_in(mtree, tip, down, long)))  # where the second pour goes: goes in for that one
        more = 0.0 if r.get("own") or r["kind"] == "vent" else long * math.tan(math.radians(PLUG_DEG))
        root = tip + down * (long + (thick_face - 0.3 if solo else 2.0))
        full = long + (thick_face - 0.3 if solo else 2.0) + sink
        k = full / long if more else 1.0
        o = _cone(root, -down, rad + more * k, rad, full)
        if solo:
            head = _cone(root, -down, rad + HEAD_W, rad + HEAD_W, HEAD_T)
            ins._bool(o, [head], "UNION")
            ms._remove(head)
        if not r.get("own"):
            inner.append((_cone(tip + down * long, -down, rad + more * (long + sink) / long, rad, long + sink), r["late"]))
        r["long"], r["loose"] = round(long, 1), solo
        (loose if solo else stubs).append((o, r))
    first = _copy(M, "ms_tmp_first")  # what is in the box for the first pour
    for o, late in inner:
        if not late:
            ms._fast_bool(first, o, "UNION")
    if 0 <= face < 0.2:  # a flat base level with the box: a hair past it, so no film is left
        for v in first.data.vertices:
            if (v.co.x if halves else v.co.z) < 0.2:
                if halves:
                    v.co.x = -0.05
                else:
                    v.co.z = -0.05
    solid = _copy(first, "ms_tmp_solid")
    for o, late in inner:
        if late:
            ms._fast_bool(solid, o, "UNION")
        ms._remove(o)

    # --- the parts
    say("Building the mold box")
    rect = (x0, y0, x1, y1)
    parts = []

    def on_face(o):
        """What the original stands on gets the plug, the vents, the seat, the screw holes."""
        for s_, _ in stubs:
            ms._fast_bool(o, s_, "UNION")
            ms._remove(s_)
        cut = []
        for _, r in loose:
            q, rr = at(r, face), r["d"] / 2 + g
            cut.append(_cone(q - down * 5, down, rr, rr, thick_face + 10))
            cut.append(_cone(q + down * (thick_face - HEAD_T - 0.3), down, rr + HEAD_W, rr + HEAD_W, HEAD_T + 5))
        thick = thick_face
        for s in P["screws"]:
            p = Fi @ Vector(s)
            hd, hr = L["box_screw_mm"] / 2, L["box_screw_mm"]
            deep = max((r["z"] - face for r in P["rods"] if r["kind"] == "pour"), default=0.0)
            cut.append(_cone(p - down * (deep + 30), down, hd, hd, deep + 30 + thick + 2, 24))
            head = hr - hd
            cut.append(_cone(p + down * (thick - head), down, hd, hr + 0.01, head + 0.01, 24))
        _take(o, cut)
        if [1 for r in P["rods"] if not r.get("own") and not r["loose"]]:
            ms._fast_bool(o, M, "DIFFERENCE")
        if face > 0.05:
            foot = _grown_foot(M, 0 if halves else 2, face, g)
            if foot is not None:
                ms._fast_bool(o, foot, "DIFFERENCE")
                ms._remove(foot)
        return _main(o)

    if not halves:
        zb = z0 - ph
        zc = z0 - ph / 2
        base = _stack([(zb - PLATE, w), (zb, w), (zb, -g), (zc - RIB - 0.4, -g), (zc - 0.4, RIB - g), (zc + 0.4, RIB - g), (zc + RIB + 0.4, -g), (z0, -g)], rect, "BOX_BASE")
        base = on_face(base)
        parts += _sides(P, zb, z1 + ph, z0, [(z1, 1)])
        parts.append(_part(base, "BOX_BASE", "Base", "box", (0, 0, -1), 3, (0, 0, -1)))
    else:
        sides = _sides(P, z0 - ph, z1 + ph, None, [(z1, 1), (z0, -1)])
        end = sides[0]
        end["obj"] = on_face(end["obj"])
        end["label"] = "Pour end"
        end["name"] = "BOX_END_1"
        parts += sides
        for k, (z, s) in enumerate(((z1, 1), (z0, -1)), 1):
            b = _stack([(z + s * (ph + PLATE), w), (z + s * ph, w), (z + s * ph, -g), (z, -g)], rect, f"BOX_BASE_{k}")
            parts.append(_part(b, b.name, f"Base {k}", "box", (0, 0, s), 3, (0, 0, s)))
        say("Shaping the bed the original lies in")
        most = 250000 if preview else 600000
        cell = max(0.4, math.sqrt(float((x1 - x0) * (y1 - y0)) / most))
        xs, ys, low, inside, above = _heights(first, rect, cell)
        clear = max(BED_CLEAR, 1.05 * cell)
        half = _copy(first, "ms_tmp_half")
        cap = ms._halfspace(Vector((0, 0, 3.0)), Vector((0, 0, -1)), max(solid.dimensions) * 4 + 100)
        ms._fast_bool(half, cap, "INTERSECT")
        ms._remove(cap)
        sco, st = _shadow(xs, ys, low)
        hco, ht = ms._world_tris(half)
        me = bpy.data.meshes.new("ms_tmp_sweep")
        me.from_pydata(np.vstack([hco, sco]).tolist(), [], np.vstack([ht, st + len(hco)]).tolist())
        me.update()
        ms._remove(half)
        raw = ms._new_obj("ms_tmp_sweep", me)
        sweep = ms._offset_solid(raw, clear, max(0.35, cell * 0.9), "ms_tmp_sweepup", merge=0.05)
        ms._remove(raw)
        bed = _stack([(z0 - ph - PLATE, w), (z0 - ph, w), (z0 - ph, -g), (0.0, -g)], rect, "BOX_BED")
        ms._fast_bool(bed, sweep, "DIFFERENCE")
        ms._remove(sweep)
        bed = _main(bed)
        # under what hangs over it above the parting plane, the bed stands up to it
        slots = np.zeros(low.shape, bool)
        for _, r in loose:
            tip = at(r, r["z"])
            if not r["late"]:
                slots |= (xs[:, None] <= tip.x + clear + 1) & (np.abs(ys[None, :] - tip.y) <= r["d"] / 2 + clear + 1)
        fill, filled = None, np.zeros(low.shape, bool)
        tops = _filling(xs, ys, low, inside, above, slots, _tree(*ms._world_tris(first)), cell, clear)
        if tops:
            up_ = z1 - z0
            prop = _columns(xs, ys, tops[0], clear, cell, ((x0 + g, y0, -1.9), (x1 - g, y1, up_)), "ms_tmp_prop")
            fill = _columns(xs, ys, tops[1], clear, cell, ((x0, y0, -1.0), (x1, y1, up_)), "ms_tmp_fillup")
            if prop is not None:
                ms._fast_bool(bed, prop, "UNION")
                bed = _main(bed)
                ms._remove(prop)
            filled = _spread(~np.isnan(tops[1]), 2)
            rep["filled_cm2"] = round(float((~np.isnan(tops[0])).sum()) * cell * cell / 100, 1)
        k = max(1, int(0.8 / cell))
        spots, kr = _keys(P, xs[::k], ys[::k], low[::k, ::k], above[::k, ::k], filled[::k, ::k], cell * k)
        if len(spots) < 2:
            rep["notes"].append("There is no room for keys on the parting face. Make the rubber wall wider.")
        for p in spots:
            o = _key(p, kr, sink=1.5)
            ms._fast_bool(bed, o, "UNION")
            ms._remove(o)
        P["keys"] = {"at": [[float(a) for a in p] for p in spots], "r": kr}
        rep["keys"], rep["key_mm"] = len(spots), round(2 * kr, 1)
        parts.append(_part(bed, "BOX_BED", "Bed for the first pour", "bed", (0, 0, -1), 0, (0, 0, -1)))
        # where the original reaches out under the parting plane, the first half goes down to it
        dip = None
        open_ = ~np.isnan(low) & ~inside & (low < -0.5)
        core = sp._depth(open_, cell) > max(1.0, 1.5 * cell)
        if core.any():
            wide = _spread(core, int(math.ceil(1.5 / cell)) + 1) & open_
            # from a little way inside the lower part, so no film of the first half is left under it
            ftree, start = _tree(*ms._world_tris(first)), np.full(low.shape, np.nan)
            for i, j in np.argwhere(wide):
                start[i, j] = low[i, j] + clear + _into(ftree, xs[i], ys[j], low[i, j])
            sco, st = _shadow(xs, ys, start)
            if len(st):
                me = bpy.data.meshes.new("ms_tmp_dip")
                me.from_pydata(sco.tolist(), [], st.tolist())
                me.update()
                raw = ms._new_obj("ms_tmp_dip", me)
                dip = ms._offset_solid(raw, clear, max(0.35, cell * 0.9), "ms_tmp_dipup", merge=0.05)
                ms._remove(raw)
                lid = ms._halfspace(Vector((0, 0, 1.0)), Vector((0, 0, -1)), max(solid.dimensions) * 4 + 100)
                ms._fast_bool(dip, lid, "INTERSECT")
                ms._remove(lid)
                room = _cube((x0, y0, z0), (x1, y1, 2.0))
                ms._fast_bool(dip, room, "INTERSECT")
                ms._remove(room)
    # loose vents
    for k, (o, r) in enumerate(loose, 1):
        ms._fast_bool(o, M, "DIFFERENCE")
        o = _main(o)
        o.name = o.data.name = f"BOX_VENT_{k}"
        parts.append(_part(o, o.name, f"Vent rod {k}", "vent", tuple(down), 0, tuple(down)))

    # --- the rubber
    say("Working out the rubber")
    looks = []
    if halves:
        for k, (lo_, hi_) in enumerate(((0.0, z1), (z0, 0.0)), 1):
            o = _cube((x0, y0, lo_), (x1, y1, hi_), f"RUBBER_{k}")
            for p in P["keys"]["at"]:
                c = _key(p, P["keys"]["r"], sink=1.5)
                ms._fast_bool(o, c, "DIFFERENCE" if k == 1 else "UNION")
                ms._remove(c)
            if dip is not None:
                ms._fast_bool(o, dip, "UNION" if k == 1 else "DIFFERENCE")
            if fill is not None:
                ms._fast_bool(o, fill, "DIFFERENCE" if k == 1 else "UNION")
            ms._fast_bool(o, solid, "DIFFERENCE")
            looks.append(_part(_main(o), f"RUBBER_{k}", "Rubber, first half" if k == 1 else "Rubber, second half", "rubber", (0, 0, 1 if k == 1 else -1), 5, None))
        for o in (dip, fill):
            if o is not None:
                ms._remove(o)
    else:
        o = _cube((x0, y0, z0), (x1, y1, z1), "RUBBER_1")
        ms._fast_bool(o, solid, "DIFFERENCE")
        looks.append(_part(_main(o), "RUBBER_1", "Rubber", "rubber", (0, 0, 1), 5, None))
    rep["pours_mm3"] = [ms._volume(q["obj"]) for q in looks]
    rep["lift_mm3"] = ms._volume(M)
    ms._remove(solid)
    ms._remove(first)
    looks.append(_part(M, "ORIGINAL", "Original", "original", (0, 0, 0), 0, None))
    M.name = M.data.name = "ORIGINAL"

    R = F.to_3x3()
    for q in parts + looks:
        ins._tidy(q["obj"]) if q["obj"] is not M else None
        q["obj"].data.transform(F)
        q["obj"].data.update()
        q["obj"].name = q["obj"].data.name = q["name"]
        q["pull"] = [float(v) for v in R @ Vector(q["pull"])]
        if q["down"] is not None:
            q["down"] = [float(v) for v in R @ Vector(q["down"])]
    rep["box_mm"] = [round(x1 - x0 + 2 * w, 1), round(y1 - y0 + 2 * w + 2 * EAR, 1),
                     round(z1 - z0 + 2 * ph + (2 if halves else 1) * PLATE, 1)]
    rep["open_parts"] = [q["label"] for q in parts if ms.mend_closed(q["obj"])]
    return parts, looks, rep


def lay_down(q):
    """3x3: turns a part from where it stands in the box to how it prints, its
    `down` side on the plate and its long edge along x."""
    d = Vector(q["down"]).normalized()
    R = np.array(d.rotation_difference(Vector((0, 0, -1))).to_matrix())
    co = ms._world_tris(q["obj"])[0] @ R.T
    a = math.radians(_yaw(co))
    T = np.array(Matrix.Rotation(-a, 3, "Z"))
    if np.ptp((co @ T.T)[:, 0]) < np.ptp((co @ T.T)[:, 1]):
        T = np.array(Matrix.Rotation(math.radians(90), 3, "Z")) @ T
    return T @ R


def _lettered(label, tag):
    return label + (tag if label[-1].isdigit() else " " + tag).rstrip()


def split_big(parts, vol, settings, progress=None, rim=8.0):
    """Cut the parts that don't fit the printer into ones that do: the flat
    walls with lap joints and the bases with strips over the joints (lap.py),
    the rest as Shell pieces are, each cut square to the way the part lies on
    the plate. rim: how far a base stands up inside the walls."""
    done, told = [], []
    for q in parts:
        q["R"] = lay_down(q)
        co, _ = ms._world_tris(q["obj"])
        flat = co @ q["R"].T
        fx, fy = sp._footprint(flat[:: max(1, len(flat) // 20000)], vol=vol)
        if sp.fits((fx, fy, float(np.ptp(flat[:, 2]))), vol)[0]:
            done.append(q)
            continue
        if progress:
            progress(f"Splitting {q['label'].lower()} to fit your printer")
        if q["name"].startswith(("BOX_END", "BOX_SIDE")):
            got = lap.split(q["obj"], q["down"], q["R"], vol, float(settings["peg_clear_mm"]))
            if got:
                bits, over = got
                bits.sort(key=lambda b: tuple(np.round(ms._world_tris(b[0])[0].mean(0), 0)))
                for k, (b, down, air) in enumerate(bits):
                    b.name = b.data.name = q["name"] + chr(65 + k)
                    b = dict(q, obj=b, name=q["name"] + chr(65 + k), label=_lettered(q["label"], chr(65 + k)), down=down)
                    b["R"] = lay_down(b)
                    done.append(b)
                told.append({"piece": q["label"], "parts": len(bits), "pegs": 0, "lap_mm": over, "nudged_mm": 0,
                             "supports": [_lettered(q["label"], chr(65 + k)) for k, b in enumerate(bits) if b[2]]})
                ms._remove(q["obj"])
                continue
        if q["name"].startswith("BOX_BASE"):
            got = lap.split_base(q["obj"], q["R"], PLATE, PLATE + rim, vol, float(settings["peg_clear_mm"]))
            if got:
                bits, strips, over = got
                near = lambda b: tuple(np.round(ms._world_tris(b)[0].mean(0), 0))  # noqa: E731
                for some, tag, words in ((bits, "", ""), (strips, "_STRIP_", " strip ")):
                    for k, b in enumerate(sorted(some, key=near)):
                        b.name = b.data.name = q["name"] + tag + chr(65 + k)
                        b = dict(q, obj=b, name=b.name, label=q["label"] + words + chr(65 + k) if words else _lettered(q["label"], chr(65 + k)))
                        b["R"] = lay_down(b)
                        done.append(b)
                told.append({"piece": q["label"], "parts": len(bits), "pegs": 0, "strips": len(strips), "strip_mm": over, "nudged_mm": 0})
                ms._remove(q["obj"])
                continue
        o, T = q["obj"], Matrix(q["R"].tolist()).to_4x4()
        o.data.transform(T)
        o.data.update()
        bpy.context.view_layer.update()
        cuts = sp.suggest(o, vol, float(settings["peg_d_mm"]), peg_out=float(settings["peg_len_mm"]))
        rep = {}
        bits = sp.split_closed(o, cuts, vol, float(settings["peg_d_mm"]), float(settings["peg_len_mm"]), float(settings["peg_clear_mm"]), report=rep, progress=progress) if cuts else [o]
        bits.sort(key=lambda b: tuple(np.round(ms._world_tris(b)[0].mean(0), 0)))
        for k, b in enumerate(bits):
            b.data.transform(T.inverted())
            b.data.update()
            tag = chr(65 + k) if len(bits) > 1 else ""
            b.name = b.data.name = q["name"] + tag
            done.append(dict(q, obj=b, name=q["name"] + tag, label=_lettered(q["label"], tag)))
        if len(bits) > 1:
            told.append({"piece": q["label"], "parts": len(bits), "pegs": rep.get("pegs", 0), "nudged_mm": rep.get("nudged_mm", 0)})
        if o.name in bpy.data.objects and o not in bits:
            ms._remove(o)
    bpy.context.view_layer.update()
    return done, told


# ------------------------------------------------------------ in words

def steps(P, rep):
    """The order of the work, for this box. Before a box is worked out, screws
    is None: how the original is held isn't known yet."""
    kind, screws = P["kind"], len(P["screws"] or [])
    hold = f"screw it down from {'outside' if kind == 'halves' else 'below'} ({_count(screws, 'screw')})" if screws else "glue it down" if P["screws"] is not None else "screw or glue it down"
    rods = [r for r in P["rods"] if r.get("loose")]
    now = [k for k, r in enumerate(rods, 1) if not r.get("late")]
    late = [k for k, r in enumerate(rods, 1) if r.get("late")]
    push = lambda ks: "" if not ks else f" Push vent rod{'s' if len(ks) > 1 else ''} {', '.join(map(str, ks))} in from outside, up to the head{'s' if len(ks) > 1 else ''}."  # noqa: E731
    own = sum(1 for r in P["rods"] if r.get("own"))
    out = []
    if kind == "halves":
        out.append(("The model's spouts are printed as part of the pour end. " if own else "") + f"Stand the original on the pour end and {hold}." + push(now))
        out.append("Lay it in the bed. Fit the other sides, clamp the box, and seal the joints.")
        out.append("Pour the first half to its fill line and let it cure.")
        out.append("Put base 1 on the rubber, turn the box over, and lift off the bed. Leave the original in the rubber." + push(late))
        out.append("Put release agent on the cured rubber, or the halves bond. Pour the second half to its fill line.")
        out.append(("Pull out the vent rods. " if rods else "") + "Take off the pour end, then the other end, the sides and the bases. Part the halves and take out the original.")
        out.append("To cast, put the halves back between both bases, with the pour end off and facing up.")
        return out
    what = "Lay the relief on the base, face up," if kind == "face" else "Stand the original on the base"
    out.append(f"{what} and {hold}." + push(now))
    out.append("Set the four sides around the base, clamp the ends, and seal the joints.")
    out.append("Pour the rubber in one low corner up to the fill line and let it cure.")
    out.append(("Pull out the vent rods. " if rods else "") + "Take off the ends, then the sides, then the base.")
    if P.get("guide"):
        across = " and across the base to the pour opening" if any(r["kind"] == "pour" and not r.get("own") for r in P["rods"]) else ""
        out.append(f"Cut the rubber along the raised line, in to the original{across}, and open it to take the original out.")
        out.append("Set the sides back around the block to hold the cut shut for each cast.")
    else:
        out.append("Peel the rubber off the original." if kind == "face" else "Turn the block over and work the original out.")
    if own:
        out[0] = "The model's spouts are printed as part of the base. " + out[0]
    return out
