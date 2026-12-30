"""The pieces of a finished mold, to look at before anything is built.

Every shape here comes from the tools that build it: the skin from skin.py,
its two halves and the flange from flange.py, the printed mother mold from
mold_shell.py, a mold box from moldbox.py, the insert from insert.py and the
slit from seam.py, a plaster piece mold from plaster.py, a mother mold laid up
by hand and its shims from handlaid.py. This file only decides which of them a
method has, makes them from a lighter copy of the model so it is quick, and
works out how they come apart. It runs in a Blender of its own (server.py, piece
previews), and nothing it makes is ever a file to print.

A piece too big for the printer is there twice: whole, and in the parts the build
splits it into (printed). A skin with no flange planned for its seams comes from the
same cuts and carries `approx`, which says so."""
import contextlib
import math
import struct

import bpy
import numpy as np
from mathutils import Matrix, Vector

import advisor
import seams as skinseams
import flap
import handlaid
import insert as ins
import mold_shell as ms
import moldbox
import plaster
import pour
import room
import seam
import skin
import split
import web as gapweb

ROUGH, FINE = 14000, 90000   # triangles of the model the pieces are made from: the first look, and the good one
SHOW = 160000                # most triangles one piece is drawn with
CREASE_DEG = 32.0            # an edge sharper than this is drawn as an edge, not smoothed over
SLIT_SHARE = 0.007           # how wide a slit is drawn, as a share of the model's size: it has to be seen


class Trouble(RuntimeError):
    """The method can't be shown, in words for the screen."""


# ------------------------------------------------------------ quick, for looking at

@contextlib.contextmanager
def quick(voxel):
    """The same geometry with Blender's fast solver first, and no grid finer
    than voxel (a share of the size, set by how rough the look may be)."""
    slow, grow, busy = ms._apply_booleans, ms._offset_solid, []

    def fast(target, cutters, op="DIFFERENCE"):
        if busy:  # the fast one didn't add up and asks for the careful one
            return slow(target, cutters, op)
        busy.append(1)
        try:
            for c in cutters:
                ms._fast_bool(target, c, op)
        finally:
            busy.pop()
        return target

    def coarse(obj, dist, vox, name="ms_tmp_offset", merge=0.1):
        most = 1.0 if name in ("ms_tmp_flap", "ms_tmp_flapfoot") else voxel  # a card is thin and flat: quick on a finer grid, and lost on a coarse one
        return grow(obj, dist, max(vox, min(voxel, most, max(0.3, abs(dist) / 1.5))), name, merge)
    ms._apply_booleans, ms._offset_solid = fast, coarse
    try:
        yield
    finally:
        ms._apply_booleans, ms._offset_solid = slow, grow


_EXACT = ms._apply_booleans, ms._offset_solid


@contextlib.contextmanager
def exact():
    """Within quick: the build's own grids and solver, for what is said in numbers."""
    was = ms._apply_booleans, ms._offset_solid
    ms._apply_booleans, ms._offset_solid = _EXACT
    try:
        yield
    finally:
        ms._apply_booleans, ms._offset_solid = was


def lighter(obj, most, name="ms_look"):
    """A copy of the model with about `most` triangles, closed like the model
    is. Bodies pushed into one another are one solid in it (ms.solid_copy)."""
    if ms.buried(*ms._world_tris(obj)).any():
        o = ms.solid_copy(obj, name)
        me = o.data
    else:
        me = obj.data.copy()
        me.transform(obj.matrix_world)
        o = ms._new_obj(name, me)
    n = sum(len(p.vertices) - 2 for p in me.polygons) if len(me.polygons) < 4 * most else len(me.polygons)
    if n > most:
        m = o.modifiers.new("ms_less", "DECIMATE")
        m.ratio, m.use_collapse_triangulate = most / n, True
        bpy.context.view_layer.update()
        less = bpy.data.meshes.new_from_object(o.evaluated_get(bpy.context.evaluated_depsgraph_get()))
        o.modifiers.clear()
        full, o.data = o.data, less
        ms.mend_closed(o)
        co, tris = ms._world_tris(o)
        v0 = abs(ms._tri_volume(*ms.solid(obj)))
        if ms._open_edges(o.data) or abs(abs(ms._tri_volume(co, tris)) - v0) > 0.02 * v0:
            less, o.data = o.data, full  # it didn't survive: slower, but right
            bpy.data.meshes.remove(less)
        else:
            bpy.data.meshes.remove(full)
        # its base stays exactly on the floor, where the mold's opening is
        z0 = float(ms._world_tris(obj)[0][:, 2].min())
        for v in o.data.vertices:
            if v.co.z < z0 + 0.02:
                v.co.z = z0
        o.data.update()
    return o


def pack(obj):
    """What the screen draws: a count, then every corner's point (3 floats) and
    its normal (3 signed bytes and a spare)."""
    me = obj.data.copy()
    me.transform(obj.matrix_world)
    tmp = ms._new_obj("ms_tmp_pack", me)
    n = len(me.polygons)
    if n > SHOW:
        m = tmp.modifiers.new("ms_less", "DECIMATE")
        m.ratio = SHOW / n
    tri = tmp.modifiers.new("ms_tri", "TRIANGULATE")
    tri.keep_custom_normals = False
    bpy.context.view_layer.update()
    out = bpy.data.meshes.new_from_object(tmp.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    ms._remove(tmp)
    out.polygons.foreach_set("use_smooth", np.ones(len(out.polygons), bool))
    out.set_sharp_from_angle(angle=math.radians(CREASE_DEG))
    k = len(out.loops)
    at, nor, co = np.empty(k, np.int32), np.empty(k * 3, np.float32), np.empty(len(out.vertices) * 3, np.float32)
    out.loops.foreach_get("vertex_index", at)
    out.corner_normals.foreach_get("vector", nor)
    out.vertices.foreach_get("co", co)
    p = co.reshape(-1, 3)[at]
    q = np.zeros((k, 4), np.int8)
    q[:, :3] = np.clip(np.round(nor.reshape(-1, 3) * 127), -127, 127)
    bpy.data.meshes.remove(out)
    return struct.pack("<I", k) + p.astype("<f4").tobytes() + q.tobytes(), p.min(0), p.max(0)


# ------------------------------------------------------------ the shapes

def _copy(o, name):
    return moldbox._copy(o, name)


def _air(original, J, spouts):
    """Where air stays when the cast is poured, with no vent there yet: how
    many places, how much, and the surface under it (3 corners a triangle)."""
    s = J["settings"]
    co, tris = ms.outside(original)
    least = float(s.get("vent_min_mm3") or 100)
    _, info = pour.suggest(co, tris, spouts, str(s.get("pour_from", "base")), float(s.get("vent_d_mm") or 6), float(s.get("vent_h_mm") or 20), least,
                           float(s.get("pour_d_mm") or 20), float(s.get("pour_h_mm") or 30))
    keep = [k for k, p in enumerate(info["pockets"]) if p["volume"] >= least]
    if not keep:
        return None
    v, t = pour.trap_surface(co, tris, info, keep)
    return {"count": len(keep), "cm3": round(sum(info["pockets"][k]["volume"] for k in keep) / 1000, 1), "at": np.round(np.asarray(v)[t].reshape(-1), 2).tolist()}


def _less(target, other):
    ms._fast_bool(target, other, "DIFFERENCE")
    return target


def _sunk(o, z0, name="ms_tmp_sunk", by=0.05):
    """The model with its base a hair lower, so cutting it out leaves no film there."""
    return ms.sink_base(_copy(o, name), z0, by)


def _inside(latex, t, voxel):
    """What is inside a finished skin t thick: the scan shrunk by it, open at the base."""
    z0 = float(ms._world_tris(latex)[0][:, 2].min())
    long = ms.make_pour_extension(latex, t + 5.0)
    try:
        o = ms._offset_solid(long, -t, voxel, "ms_tmp_inside")
    except RuntimeError:
        return None
    finally:
        ms._remove(long)
    side = ms._halfspace(Vector((0, 0, z0)), Vector((0, 0, 1)), float(max(latex.dimensions)) * 4 + 100)
    ms._fast_bool(o, side, "INTERSECT")
    ms._remove(side)
    if not len(o.data.polygons):
        ms._remove(o)
        return None
    o = moldbox._main(o)
    o.name = o.data.name = "ms_look_inside"  # not a passing one: the shell build clears those away
    return o


def _split(solid, specs, name):
    """A solid in the pieces the cuts make: [(object, spec)]."""
    co = ms._world_tris(solid)[0]
    out = []
    for spec in specs:
        got = ms._cut_piece(solid, spec, co.min(0) - 20, co.max(0) + 20, 5.0)
        if got:
            o = moldbox._main(got[0])
            o.name = o.data.name = f"{name}_{len(out) + 1}"
            out.append((o, spec))
    ms._remove(solid)
    return out


def _pull(spec):
    p = Vector(spec.get("pull") or (0, 0, 0))
    if p.length < 1e-6:
        p = sum((Vector(n).normalized() for c in (spec.get("cells") or [spec.get("hs") or []]) for _, n in c), Vector())
    return [float(x) for x in (p.normalized() if p.length > 1e-6 else Vector((0, 0, 1)))]


def _piece(obj, name, label, material, role, pull=(0, 0, 0), order=0, **more):
    """role: what moves it apart, and how far (see apart). shown: whether it's
    out from the start; swap: what gives way when it's turned on."""
    return dict({"obj": obj, "name": name, "label": label, "material": material, "role": role, "pull": [float(x) for x in pull], "order": int(order),
                 "approx": None, "shown": True, "swap": []}, **more)


def _part(body, card, z0):
    """Take a card out of the skin, down past the bench so no film is left there."""
    c = _sunk(card, z0, "ms_tmp_past", 0.5)
    _less(body, c)
    ms._remove(c)


def _slits(body, latex, cards, t, size, flaps=None):
    """Cut the skin open along its seams. Returns the openings, for the screen
    to spread, and how many couldn't be made. flaps: how thick the cards are
    and how far they stand out, when the skin has its flaps on: they are parted
    where the card was, out through the edge that has to be cut to open them."""
    wide, long = flaps or (max(1.2, size * SLIT_SHARE), size * 0.06)
    out, lost = [], 0
    # the card's inner edge a little inside the model, so the cut goes clean through instead of leaving a film
    core = ms._offset_solid(latex, -max(0.6, size * 0.003), size / 250.0, "ms_tmp_core")
    co = ms._world_tris(core)[0]
    for c in cards:
        try:
            card, info = seam.solid(core, c, width=t * 4 + 6 + long, thick=wide)
        except RuntimeError:
            lost += 1
            continue
        _part(body, card, float(co[:, 2].min()))
        ms._remove(card)
        P, o, along = np.array(info["point"]), np.array(info["out"]), np.array(info.get("along") or (0.0, 0.0, 1.0))
        lo, hi = (-info["back"], info["ahead"]) if c.get("along") else (info["bottom"] - P[2], info["top"] - P[2])
        # how far in the cut reaches: an upright card starts from the middle of the model, one that leans just under the surface
        deep = -max(3.0, 2.5 * t) if c.get("along") else float(np.median((co - P) @ o))
        out.append({"point": P.tolist(), "out": o.tolist(), "along": along.tolist(), "from": round(float(lo), 1), "to": round(float(hi), 1), "wide": round(wide, 2),
                    "deep": round(deep, 1), "flap": round(long + t, 1) if flaps else 0, "skin": t, "own": bool(c.get("along") or lo + P[2] > co[:, 2].min() + 5)})
    ms._remove(core)
    return out, lost


def _flaps(latex, made, t):
    """The rubber round each card, as the skin has it: as thick as the skin, on
    both faces and round the edges. It is flap.py's own shape."""
    return [flap.room(latex, card, t)[0] for card in made]


# ------------------------------------------------------------ each kind of mold

def _webbed(J, latex, say):
    """A two-piece skin still locks through a closed gap its seam doesn't part,
    such as between two legs with one on each side of it. Those are shown as
    they have to be: with a gap web in them. Returns (the gaps to fill, the
    flange's plan on the model as it is)."""
    say("Looking for closed gaps")
    P = _flange_plan(J, latex, gapweb.find(latex), say)
    held = [w for w in P["gaps"] if not w["free"]]
    if held:
        try:
            o = _fill(J, latex, held)
            P = dict(_flange_plan(J, o, None, say), of=o)
        except RuntimeError:  # a web that doesn't go in, or one the flange can't come out past: the plan's own note says what to do
            held = []
    return held, P


def _flange_plan(J, o, webs, say):
    return skinseams.made(o, J["two"], float(J["thickness_mm"]), float(J["clearance_mm"]), J["data"], J["settings"], J.get("spouts") or [], J["printer"], webs, say, J.get("bend"))


def _fill(J, latex, webs):
    """A copy of the model with these gap webs joined on."""
    o = None
    for w in webs:
        try:
            more, _ = gapweb.add_web(o or latex, w["point"], float(w["az"]), float(w["tilt"]), max(1.0, float(J["settings"].get("web_t_mm") or 1.0)))
        finally:
            if o is not None:
                ms._remove(o)
        o = more
        o.name = o.data.name = "ms_look_webbed"
    return o


def _web_note(webs):
    one, sizes = len(webs) == 1, ", ".join(f"{w['area']:g} cm²" for w in webs)
    return (f"{'A closed gap is' if one else f'{len(webs)} closed gaps are'} shown filled with a gap web ({sizes}), because the rubber would lock through {'it' if one else 'them'}. "
            f"Add the web{'' if one else 's'} under Gap webs on the Scan tab before brushing.")


def _brushed(J, latex, say, voxel):
    """A brushed skin in its mother mold."""
    data, s, key, seams = J["data"], J["settings"], J["method"], J["seam"]
    t, c, spouts, notes = float(J["thickness_mm"]), float(J["clearance_mm"]), J.get("spouts") or [], []
    hand = J.get("hand_made")  # laid right on the skin, so without the clearance a printed one needs
    if J.get("webs"):
        notes.append(_web_note(J["webs"]))
    co = ms._world_tris(latex)[0]
    size, z0 = float(np.ptp(co, axis=0).max()), float(co[:, 2].min())
    out, opens = [], []
    done = J["model"] == skin.FINISHED and seams != "two_piece"
    rubber = key.split("_")[0]
    two = None
    if done:  # the scan is the outside of the skin; what is inside it is worked out from the thickness
        say("Working out what is inside the skin")
        outer, sps = latex, spouts
        original = _inside(latex, t, voxel)
        if original is None:
            raise Trouble("The skin is thicker than the scan has room for. If the loaded model is the original, set Loaded model to Original.")
        if ms._volume(original) < 0.35 * ms._volume(latex):
            notes.append("The skin fills most of this scan. If the loaded model is the original, set Loaded model to Original.")
        body = _copy(latex, "ms_tmp_skin")
    else:
        original = latex
        say("Working out the skin")
        outer, _ = skin.make(latex, t + c, spouts, "ms_look_outer", grid=voxel)
        sps = skin.grow_spouts(spouts, t + c)
    placed, made = J.get("placed") or [], []
    if placed:
        say("Placing the seam cards")
        made = J["cards_made"](latex, placed)
    rubbed = _flaps(latex, made, t) if made and not done else []  # a finished skin has its flap in it, or was made without one
    for q in made + rubbed:
        q.name = "ms_look_flap"  # not a passing one: the shell build clears those away
    width, thick = float(s.get("seam_w_mm") or 0) + float(s.get("seam_gap_mm") or 0) + 2 * float(s.get("seam_rim_t_mm") or 0), float(s.get("seam_t_mm") or 0)
    if seams == "two_piece":
        P = dict(hand["plan"], notes=list(hand["plan"]["notes"])) if hand else J["flange"]
        notes += P["notes"] + ([J["line_words"]] if J.get("line_words") else [])
        parts = skinseams.build(latex, P, say)
        both, _ = skinseams.skins(latex, P, spouts, say)
        if rubbed:
            say("Adding the seam cards' flaps")
            _flaps_on_halves(both, latex, rubbed, made, P, size, z0)
        for q in both:
            out.append(_piece(q["obj"], q["name"], q["label"], rubber, "half", q["pull"]))
        for q in parts:
            out.append(_piece(q["obj"], q["name"], q["label"], "printed", "flange", (0, 0, 0), only="apart",
                              about="Stands along the parting line while the first half is brushed, then comes away. It is not part of the finished mold."))
        ext = None
        if not hand and float(s.get("pour_extend_mm") or 0) > 0:
            ext = ms.make_pour_extension(outer, float(s["pour_extend_mm"]), float(s.get("pour_flare_deg") or 0))
        if not hand:
            say("Making room for both rubber edges in the mother mold")
            two = skinseams.join(ext or outer, P, "ms_look_flanged")
    else:
        if not done:
            body, _ = skin.make(latex, t, spouts, "ms_tmp_skin", grid=min(voxel, max(0.35, t / 2.0)))
        for f in rubbed:
            ms._fast_bool(body, f, "UNION")
        low = _sunk(original, z0)
        _less(body, low)
        ms._remove(low)
        if rubbed:
            for card in made:  # what the card took up stays open, its stiff edge too
                _part(body, card, z0)
        if seams == "slit":
            say("Opening the skin along its seam")
            opens, lost = _slits(body, latex, J["cards"], t, size, (max(thick, 0.3), width) if rubbed else None)
            if lost + int(J.get("cards_left") or 0):
                notes.append("One opening along a part held out is not shown. It has to be cut by hand.")
        if seams == "multi_piece":
            why = "GnomeShell builds a flange for one seam, not for a skin in this many pieces. The skin is shown parted along the cuts, without edges or keys."
            for o, spec in _split(body, J["skin_pieces"], "SKIN"):
                out.append(_piece(o, o.name, f"Skin {o.name.split('_')[-1]}", rubber, "half", _pull(spec), spec.get("order", 0), approx=why))
        else:
            o = moldbox._main(body)
            o.name = o.data.name = "SKIN_1"
            out.append(_piece(o, "SKIN_1", "Skin, slit open" if opens else "Skin", rubber, "skin", (0, 0, 1), opens=opens))
    # the mother mold round it
    mother = J["mother"]
    if hand:
        if J.get("insert"):
            notes.append("The insert locks into a printed mother mold, so it is not shown here.")
        out += _hand(J, latex, hand, notes, say)
        _cards_shown(out, made, rubbed)
        for q in made + rubbed:
            ms._remove(q)
        return out + _inner(original, _copy(original, "ms_look_cast")), notes
    kw = J["shell_kw"](sps, bool(two), J.get("insert") if mother == "printed" else None)
    if J.get("insert") and str(kw["shell_style"]) == "CONTOUR":
        kw["insert"] = None
        notes.append("The insert needs the Box shell style, so it is not shown here.")
    round_ = plain = two or outer
    if placed and not done:  # the build's own room for the flaps; what it does for a finished skin is nothing
        round_, collar = J["with_flaps"](latex, plain, placed, bool(two))
        if collar:
            kw["pour_extend_mm"] = 0.0
        held = J["catches"](plain, round_) if round_ is not plain else []
        if held:
            notes.append(f"Mother mold {' and '.join(map(str, held))} would catch on a seam card's flap coming off. Move the card, the cut or the piece's arrow.")
    round_, collar, roomy = J["with_room"](round_, kw["pour_extend_mm"] == 0.0, voxel, outer if two else None)
    if collar:
        kw["pour_extend_mm"] = 0.0
    say("Building the mother mold")
    shells, rep = _shell(round_, J, kw)
    for o in shells:
        n = o.name[len(ms.PIECE_PREFIX):]
        out.append(_piece(o, o.name, f"Mother mold {n}", mother, "shell", list(o.get("pull_direction", (0, 0, 1))), int(o.get("order", 0))))
    if roomy and not J.get("room_done"):
        notes.append("Behind some mother mold pieces a hollow has to be filled before they pull off. How much follows with the detail.")
    elif J.get("room_done"):  # said of the model itself: a light copy hooks a little more or less
        say("Working out what the hollows take")
        with exact():
            notes += room.words(J["room_done"]())
    _cards_shown(out, made, rubbed)
    for q in made + rubbed:
        ms._remove(q)
    cast = _copy(original, "ms_look_cast")
    if kw.get("insert"):
        say("Making the insert")
        spec, box, F = kw["insert"], tuple(rep["box_frame"]), Matrix(rep["frame_R"]).to_4x4()
        void = ins.filled(spec, box)
        holder, sil, cup = ins.make_holder(spec, box, F), ins.make_silicone(spec, box), ins.make_cup(spec, box)
        for o, M in ((void, F), (sil, F), (cup, F @ ins.cup_place(spec, box))):
            o.data.transform(M)
            o.data.update()
        _less(cast, void)
        ms._remove(void)
        out.append(_piece(sil, "INSERT", "Silicone insert", "silicone", "insert", (0, 0, -1)))
        out.append(_piece(holder, "HOLDER", "Insert holder", "printed", "holder", (0, 0, -1)))
        out.append(_piece(cup, "CUP", "Insert mold", "printed", "cup", shown=False, about="The silicone insert is cast in this. It is not part of the finished mold."))
    out += _inner(original, cast)
    return out, notes


def _cards_shown(out, made, rubbed):
    """The printed seam cards, which only stand there while the skin is brushed."""
    for k, card in enumerate(made, 1):
        o = _copy(card, f"SEAM_CARD_{k}")
        out.append(_piece(o, o.name, f"Seam card {k}" if len(made) > 1 else "Seam card", "printed", "card", only="apart",
                          about="Stands against the original while the skin is brushed over it, then comes out of the flap. It is not part of the finished mold." if rubbed else
                          "Printed with the shell. The loaded model is a finished skin, so no flap is added here and the mother mold leaves no room for one."))


def _hand(J, latex, hand, notes, say):
    """The mother mold laid up by hand and its printed shims, as handlaid.py makes them. What it consists of
    is settled on the model itself (make), as saving the shims does it; only the surface is lighter here."""
    P, R = hand["P"], J["hand_round"](latex, hand["plan"])
    J["hand_room"](R, P)
    shims, looks, rep = handlaid.build(R["outer"], P, R["two"]["plates"] if R["two"] else (), say)
    for o in [R["outer"]] + (R["two"]["plates"] if R["two"] else []):
        ms._remove(o)
    out, names = [], {}
    for q in looks:
        if q["kind"] == "hand":
            names.setdefault(q["piece"], []).append(q["name"])
            out.append(_piece(q["obj"], q["name"], q["label"], J["mother"], "shell", q["pull"], q["order"], about=P["why"][0].upper() + P["why"][1:]))
        else:
            out.append(_piece(q["obj"], q["name"], q["label"], "catch", "mark", about="Here the shell faces the wrong way for the pull, so the piece locks on the skin. Pull the pieces apart to see it."))
    for q in shims:
        its = names[q["later"]]
        nos = [n.split("_")[1] for n in its]
        out.append(_piece(q["obj"], q["name"], q["label"], "printed", "shim", q["pull"], P["pieces"][q["later"]]["order"], shown=False, swap=its,
                          about=f"Stands on the skin in the place of piece {' and '.join(nos)} while the one before it is laid against it. It is not part of the finished mold."))
    notes += rep["notes"]
    hand["info"] = handlaid.info(P, rep)
    return out


def _flaps_on_halves(both, latex, rubbed, made, P, size, z0):
    """The flaps on a skin in two halves: each half gets the part on its side, open where the card was."""
    low = _sunk(latex, z0)
    for q in both:
        side = ms._halfspace(P["point"], Vector(q["pull"]), size * 4 + 100)
        for f in rubbed:
            o = _copy(f, "ms_tmp_part")
            ms._fast_bool(o, side, "INTERSECT")
            if len(o.data.polygons):
                _less(o, low)
                ms._fast_bool(q["obj"], o, "UNION")
            ms._remove(o)
        for card in made:
            _part(q["obj"], card, z0)
        ms._remove(side)
        n = q["obj"].name
        q["obj"] = moldbox._main(q["obj"])
        q["obj"].name = n
    ms._remove(low)


def _shell(outer, J, kw):
    """The mother mold as the build makes it: build_shell, on the lighter skin."""
    pieces, rep = ms.build_shell(outer, auto_cut=False, units="MM", explode_mm=0, cuts=[(c["point"], c["normal"], c.get("scope") or []) for c in J["cuts"]],
                                 pieces=J.get("pieces") or None, frame=J.get("frame"), test_slices=False, **kw)
    if not pieces:
        raise Trouble("The cuts leave no mother mold pieces. Check them on the Cuts tab.")
    return pieces, rep


def _inner(original, cast):
    """What stands in the mold: the original while it is made, the cast ever after."""
    o = original if original.name.startswith("ms_look_inside") else _copy(original, "ms_look_original")
    return [_piece(cast, "CAST", "Cast", "cast", "cast", swap=["ORIGINAL"]),
            _piece(o, "ORIGINAL", "Original", "original", "cast", shown=False, swap=["CAST"], about="In the mold's place for the cast while the mold is made.")]


def _poured(J, latex, say):
    """A poured rubber in its printed box."""
    P = moldbox.plan(latex, J["box"], J["data"], J["settings"], J.get("spouts") or [], J.get("measured"), say)
    parts, looks, rep = moldbox.build(latex, P, preview=True, progress=say)
    J["box_parts"], J["box_rim"] = {q["name"]: q for q in parts}, P["L"]["box_rim_mm"]
    halves, rubber, out = P["kind"] == "halves", J["method"].split("_")[0], []
    for q in parts:
        role = "bed" if q["kind"] == "bed" else "vent" if q["kind"] == "vent" else "base" if "_BASE" in q["name"] else "wall"
        out.append(_piece(q["obj"], q["name"], q["label"], "printed", role, q["pull"], q["order"]))
        if role == "bed":
            out[-1].update(shown=False, swap=["RUBBER_2", "BOX_BASE_2"], about="Holds the original while the first half is poured, then comes off for the second. It is not part of the finished mold.")
    for q in looks:
        if q["kind"] == "original":
            q["obj"].name = "ms_look_original"
            out += _inner(q["obj"], _copy(q["obj"], "ms_look_cast"))
        else:
            out.append(_piece(q["obj"], q["name"], q["label"], rubber, "rubber", q["pull"], q["order"]))
            if q["name"] == "RUBBER_2" or not halves:
                out[-1]["swap"] = ["BOX_BED"] if halves else []
    for q in out:
        if q["name"] == "BOX_BASE_2":
            q["swap"] = ["BOX_BED"]
    return out, [n for n in rep["notes"]], P["kind"]


def _plaster(J, latex, full, say):
    """A rigid plaster mold in its pieces, and the printed box and dams they are
    poured with. What it consists of is settled on the model itself (full), as
    a build does it, so only the surface is lighter here."""
    P = J.get("plaster_plan")
    if P is None:
        spec = dict(J.get("box") or {}, pieces=[] if J["seam"] == "one_piece" else J["pieces"], relief=J.get("back") is not None)
        try:
            P = J["plaster_plan"] = plaster.plan(full, spec, J["data"], J["settings"], J.get("spouts") or [], say)
        except plaster.Trouble as e:
            raise Trouble(str(e))
    parts, looks, rep = plaster.build(latex, P, True, say)
    J["box_parts"], J["box_rim"] = {q["name"]: q for q in parts}, P["L"]["box_rim_mm"]
    one, out = len(P["pieces"]) == 1, []
    names = {}
    for q in looks:
        if q["kind"] == "plaster":
            names.setdefault(q["piece"], []).append(q["name"])
            out.append(_piece(q["obj"], q["name"], q["label"], "plaster", "block" if one else "shell", q["pull"], q["order"]))
        elif q["kind"] == "original":
            q["obj"].name = "ms_look_original"
            cast = _inner(q["obj"], _copy(q["obj"], "ms_look_cast"))
        elif q["kind"] == "catch":
            out.append(_piece(q["obj"], q["name"], q["label"], "catch", "mark", about="Here the plaster faces the wrong way for the pull, so the piece locks. Pull the pieces apart to see it."))
        elif q["kind"] == "air":
            out.append(_piece(q["obj"], q["name"], q["label"], "air", "mark", about="Air stays under this place while the piece is poured. The notes say what helps. Pull the pieces apart to see it."))
    for q in parts:
        if q["kind"] == "dam":
            its = names[q["side"]]
            out.append(_piece(q["obj"], q["name"], q["label"], "printed", "dam", q["pull"], P["pieces"][q["side"]]["order"], shown=False, swap=its,
                              about=f"Stands in the place of plaster piece {' and '.join(n.split('_')[1] for n in its)} while the pieces before it are poured. It is not part of the finished mold."))
        else:
            out.append(_piece(q["obj"], q["name"], q["label"], "printed", "form", q["pull"], q["order"], shown=False, about="Part of the box the plaster is poured in. It is not part of the finished mold."))
    bad = plaster.faults(P, rep)
    return out + cast, rep["notes"], bad + [plaster.fix(P)] * bool(bad)


# ------------------------------------------------------------ in the parts the printer makes

def printed(out, J, say):
    """What of these pieces is too big for the printer, in the parts the build
    splits it into, with their pegs: (pieces of the role "print", each "of" the one it is part of,
    [{"piece", "parts", "pegs", and "strips" over the joints of a box's base}]). It is the build's own split, on the lighter piece
    shown here, so a cut can lie a little beside the build's, or a small bit go with another part. They move with
    their piece, and first a little from each other, so the pegs can be seen."""
    s, vol, more, told = J["settings"], J["printer"], [], []
    if not s.get("split_big_pieces", True):
        return more, told
    for q in out:
        box = (J.get("box_parts") or {}).get(q["name"])
        if q["material"] != "printed" or q["role"] != "shell" and box is None:
            continue
        o, words = _copy(q["obj"], "ms_look_whole"), lambda q=q: say(f"Splitting {q['label'][0].lower() + q['label'][1:]} to fit your printer")
        if box is None:
            got = split.for_printer(o, vol, s, None, words)
            ms._remove(o)
            if got is None:
                continue
            names = [split_letters(k) for k in range(len(got[0]))]
            bits, rep = [(b, q["name"] + a, q["label"] + a) for b, a in zip(got[0], names)], {"pegs": got[1].get("pegs", 0)}
            some = {"parts": len(bits)}
        else:
            done, rep = moldbox.split_big([dict(box, obj=o)], vol, s, None, J["box_rim"])
            if not rep:
                ms._remove(done[0]["obj"])
                continue
            bits, rep = [(b["obj"], b["name"], b["label"]) for b in done], rep[0]
            some = {k: rep[k] for k in ("parts", "strips") if rep.get(k)}
        mid = [np.mean([ms._world_tris(b)[0].min(0), ms._world_tris(b)[0].max(0)], 0) for b, _, _ in bits]
        near = min((float(np.linalg.norm(a - b)) for i, a in enumerate(mid) for b in mid[i + 1:]), default=1.0)
        k, whole = 2.2 * float(s["peg_len_mm"]) / max(near, 1.0), np.mean(mid, 0)
        for (b, name, label), m in zip(bits, mid):
            off = (m - whole) * k
            far = float(np.linalg.norm(off))
            more.append(_piece(b, name, label, "printed", "print", q["pull"], q["order"], shown=False, swap=[q["name"]], of=q["name"], only=q.get("only"),
                               about=f"{q['label']} does not fit the printer, so it is printed in {some['parts']} parts and glued together."))
            b.name = b.data.name = name
            more[-1]["moves"] = [dict(v) for v in q.get("moves") or []] + ([{"pull": [float(x) for x in off / far], "start": 0.0, "end": 0.25, "far": round(far, 1)}] if far > 0.1 else [])
        told.append(dict(some, piece=q["label"], pegs=int(rep.get("pegs") or 0)))
    return more, told


def split_letters(k):
    """A, B, ... Z, AA: as the build names the parts (server.part_letters)."""
    return (split_letters(k // 26 - 1) if k > 25 else "") + chr(65 + k % 26)


# ------------------------------------------------------------ coming apart

def apart(out, lo, hi):
    """How each piece moves as the mold opens: a list of (pull, start, end, how
    far) added to it as `moves`. Start and end are shares of the slider. Pieces
    leave in the order they really come off: what holds the mold together
    first, then what it held. A layer always goes further than the one inside
    it, and what a skin or a block lifts off over is cleared by its full height."""
    size, H = float((hi - lo).max()), float(hi[2] - lo[2])
    roles = {q["role"] for q in out}
    lifts = "skin" in roles or any(q["role"] in ("rubber", "block") and abs(q["pull"][2]) > 0.9 for q in out)
    up = 1.1 * H if "skin" in roles or lifts else 0.0
    flat = H < 0.45 * size
    step = 0.42 * size
    late = [q["order"] for q in out if q["role"] in ("shell", "wall", "base", "vent")]
    first, last = min(late, default=0), max(late, default=0)
    span = max(1, last - first)
    core = np.vstack([ms._world_tris(q["obj"])[0] for q in out if q["role"] in ("cast", "skin", "half", "rubber")])  # everything inside
    inner = {"half": 0.26, "rubber": 0.26}
    aside = {}  # pieces that leave sideways while something lifts off after them: {name: how far each needs}
    for q in out:
        r, pull = q["role"], np.array(q["pull"], float)
        if r in ("cast", "flange", "cup", "card", "mark") or not pull.any():
            q["moves"] = []
            continue
        # off sideways far enough that nothing of it is left over what it was round
        pts = ms._world_tris(q["obj"])[0]
        clear = max(float((core @ pull).max()) - float((pts @ pull).min()), 0.0) + 0.05 * size
        start = 0.26 * (q["order"] - first) / span if last > first and r in ("shell", "dam", "shim", "wall", "base", "vent") else 0.0
        far, end = step, start + 0.32
        if r in ("shell", "wall", "base"):
            if lifts:
                far = max(step, clear)
            if "half" in roles or ("rubber" in roles and not lifts):
                far = step * 1.45 if r != "wall" else step
            if lifts and pull[2] > 0.3:  # what lifts off after it goes straight up: past it sideways, or else over its top
                over = max(step, clear) + up / pull[2]
                flat_way = pull * (1, 1, 0)
                level = float(np.linalg.norm(flat_way))
                if level > 0.3:  # sideways only as far as it takes, so a slightly upward piece doesn't fly off
                    h = flat_way / level
                    side = max(float((core @ h).max()) - float((pts @ h).min()), 0.0) + 0.05 * size
                    far = min(over, max(step, side / level))
                else:
                    far = over
            if lifts and far < max(step, clear) + up:  # it goes aside, like its neighbours
                aside[q["name"]] = far
        elif r in inner and not (r == "rubber" and lifts):
            start, end, far = 0.2, 0.9, inner[r] * size
        elif r in ("skin", "rubber", "block"):
            start, end = (0.0, 1.0) if r == "block" else (0.52, 1.0)
            far = max(up, 0.5 * size if flat else 0.0) + (0.04 * size)
        elif r == "holder":
            start, end, far = 0.1, 0.8, 0.62 * size
        elif r == "insert":
            start, end, far = 0.25, 0.9, 0.36 * size
        elif r == "form":  # the box a plaster mold is poured in: out of the way before any of the pieces
            start, end, far = 0.0, 0.3, 1.6 * step
        elif r == "bed":
            start, end, far = 0.1, 0.9, 0.5 * size
        elif r == "vent":
            start, end, far = 0.0, 0.5, step * 1.1
        q["moves"] = [{"pull": [float(x) for x in pull], "start": round(start, 3), "end": round(min(1.0, end), 3), "far": round(float(far), 1)}]
    for q in out:  # those that go aside all go equally far, as far as the one that needs the most
        if q["name"] in aside:
            q["moves"][0]["far"] = round(float(max(aside.values())), 1)


def shift(q, s):
    """Where a piece has moved to at share s of the slider (pieces.js has the same)."""
    d = np.zeros(3)
    for m in q["moves"]:
        x = min(1.0, max(0.0, (s - m["start"]) / (m["end"] - m["start"])))
        d += np.array(m["pull"]) * m["far"] * (x * x * (3 - 2 * x))
    return d


# ------------------------------------------------------------ all of it

def make(latex, J, most=FINE, progress=None):
    """The pieces of one method. J: method, mother, model, thickness_mm,
    clearance_mm, seam (its id), cards, placed (the seam cards on the model),
    two, skin_pieces, cuts, pieces, frame, box, insert, back, settings, data,
    spouts, printer, measured, and the build's own: shell_kw, cards_made,
    with_flaps, with_room, room_done (what the build does about pieces that hook;
    None for a rough look), catches, hand_round and hand_plan. Returns {"pieces", "air", "notes",
    "stop", "hand"}; stop: why this mold can't be used as it is, hand: a mother
    mold laid up by hand in numbers (handlaid.info)."""
    say = progress or (lambda t: None)
    if ms._open_edges(latex.data):
        raise Trouble("The model has holes in its surface. Press Repair mesh on the Scan tab.")
    say("Making a light copy of the model")
    o = lighter(latex, most)
    size = float(max(o.dimensions))
    kind, air, stop, hand = None, None, [], None
    if J["method"] in advisor.BRUSHED and J["seam"] == "two_piece":
        J["webs"], J["flange"] = _webbed(J, o, say)
        o = J["flange"].get("of") or o
    if J["method"] in advisor.BRUSHED and J["mother"] in handlaid.MOTHERS:
        hand = J.get("hand_made")
        if hand is None:  # on the model itself, once for the rough look and the good one
            R = J["hand_round"](_fill(J, latex, J["webs"]) if J.get("webs") else latex)
            try:
                with ms.bending(J.get("bend")):
                    hand = J["hand_made"] = {"P": J["hand_plan"](R), "plan": R["plan"]}
            except handlaid.Trouble as e:
                raise Trouble(str(e))
    with quick(size / (150.0 if most <= ROUGH else 330.0)), ms.bending(J.get("bend")):
        if J["method"] in advisor.BRUSHED:
            try:
                out, notes = _brushed(J, o, say, size / (150.0 if most <= ROUGH else 330.0))
            except handlaid.Trouble as e:
                raise Trouble(str(e))
            if hand:
                stop = hand["info"]["stop"]
        elif J["method"] in moldbox.METHODS:
            try:
                out, notes, kind = _poured(J, o, say)
            except moldbox.Unsuited as e:
                raise Trouble(str(e))
        else:
            out, notes, stop = _plaster(J, o, latex, say)
    if J["method"] in advisor.BRUSHED:
        say("Finding where air gets stuck")
        air = _air(next(q["obj"] for q in out if q["name"] == "ORIGINAL"), J, J.get("spouts") or [])
        if air:
            one = air["count"] == 1
            notes.append(f"{air['count']} air pocket{'' if one else 's'} ({air['cm3']} cm³) {'has' if one else 'have'} no vent, marked red on the cast. Add {'one' if one else 'them'} under Air vents on the Scan tab.")
    co = ms._world_tris(latex)[0]
    apart(out, co.min(0), co.max(0))
    return {"pieces": out, "air": air, "notes": notes, "stop": stop, "kind": kind, "size": size, "hand": hand and hand["info"]}
