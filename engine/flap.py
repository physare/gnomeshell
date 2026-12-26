"""The flap a seam card leaves in a brushed skin, and the room the mother mold
keeps for it.

The rubber goes over the original and over both faces of the card, so what
comes out is the original and its cards together, grown by the skin: a fin as
thick as the card with a skin on each side, standing out as far as the card
does and a skin more. The skin planned over the original alone doesn't have it.

  - The model is the original, with a planned skin: the flap stands outside the
    skin, and a shell carved to the skin alone would be solid right where the
    flap is. The room is made here, from the same thickness and clearance as
    the skin and from the card itself.
  - The model is a scan of the finished skin: the shell is carved to the scan.
    A flap that was there when it was scanned is in it already, and one that
    wasn't has no thickness anyone gave. Nothing is added.

One number is judgment, and it is the two-piece skin's own: brushed rubber
rounds the corner where a flap leaves the skin (flange_relief_mm)."""
import bmesh
import numpy as np
from mathutils import Vector

import mold_shell as ms
import skin

NAME = "SKIN_FLAPPED"


def _copy(obj, name):
    me = obj.data.copy()
    me.transform(obj.matrix_world)
    return ms._new_obj(name, me)


def _above(obj, z0):
    """Nothing of it below the bench."""
    co, _ = ms._world_tris(obj)
    if float(co[:, 2].min()) >= z0:
        return
    floor = ms._halfspace(Vector((*co[:, :2].mean(0), z0)), Vector((0, 0, 1)), float(np.ptp(co, axis=0).max()) * 4 + 100)
    ms._fast_bool(obj, floor, "INTERSECT")
    ms._remove(floor)


def room(original, card, d, relief=0.0):
    """What the mother mold leaves open for one card's flap: the card grown as
    far as the skin is, d mm, and relief more in the corner where it leaves the
    skin. card: the card in place (seam.solid). Returns solids to join on."""
    co, _ = ms._world_tris(card)
    z0 = float(ms._world_tris(original)[0][:, 2].min())
    grid = skin.grid_size(float(np.ptp(co, axis=0).max()), d)
    out = [ms._offset_solid(card, d, grid, "ms_tmp_flap", merge=0.02)]
    if relief > 0:
        near = ms._offset_solid(card, d + relief, grid, "ms_tmp_flapfoot", merge=0.02)
        # only the original round the card matters, and all of it is slow on a big scan
        lo, hi = co.min(0) - 3 * (d + relief), co.max(0) + 3 * (d + relief)
        body = _crop(original, lo, hi)
        wide = ms._offset_solid(body, d + relief, max(grid, (d + relief) / 6), "ms_tmp_flapbody", merge=0.02)
        ms._remove(body)
        ms._fast_bool(near, wide, "INTERSECT")
        ms._remove(wide)
        if len(near.data.polygons):
            out.append(near)
        else:
            ms._remove(near)
    for o in out:
        _above(o, z0)
    return out


def _crop(original, lo, hi):
    """The original inside a box, closed; all of it if that doesn't close."""
    o = _copy(original, "ms_tmp_crop")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co = Vector(lo[k] + (v.co[k] + 0.5) * (hi[k] - lo[k]) for k in range(3))
    box = ms._new_obj("ms_tmp_cropbox", bm)
    ms._fast_bool(o, box, "INTERSECT")
    ms._remove(box)
    if len(o.data.polygons) and not ms._open_edges(o.data):
        return o
    ms._remove(o)
    return _copy(original, "ms_tmp_crop")


def join(outer, original, cards, d, relief=0.0, name=NAME):
    """The outside of the skin (outer) with every card's flap on it: what the
    mother mold is carved round. Returns a new object."""
    o = _copy(outer, name)
    for c in cards:
        for q in room(original, c, d, relief):
            ms._fast_bool(o, q, "UNION")
            ms._remove(q)
    ms.mend_closed(o)
    if ms._open_edges(o.data):
        ms._remove(o)
        raise RuntimeError("Couldn't make room for a seam card's flap in the mother mold. Move the card a little and try again.")
    o.hide_render = True
    return o
