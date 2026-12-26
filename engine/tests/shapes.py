"""Made-up models for the Mold advisor's tests, in mm, standing on z = 0."""
import math

import bpy  # first: outside Blender it brings bmesh with it
import bmesh
from mathutils import Matrix, Vector


def _finish(name, bm, voxel):
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(o)
    if voxel:  # one closed skin out of overlapping parts
        o.data.remesh_voxel_size = voxel
        bpy.context.view_layer.objects.active = o
        o.select_set(True)
        with bpy.context.temp_override(object=o, active_object=o, selected_objects=[o]):
            bpy.ops.object.voxel_remesh()
        # a flat base again: everything below z = 0 off, the cut closed
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], plane_co=(0, 0, 0), plane_no=(0, 0, 1), clear_inner=True)
        bmesh.ops.holes_fill(bm, edges=[e for e in bm.edges if e.is_boundary], sides=0)
        bmesh.ops.triangulate(bm, faces=bm.faces[:])
        bm.to_mesh(o.data)
        bm.free()
    bpy.context.view_layer.update()
    return o


def ball(bm, at, r, scale=(1, 1, 1), sub=4):
    bmesh.ops.create_icosphere(bm, subdivisions=sub, radius=r, matrix=Matrix.Translation(at) @ Matrix.Diagonal((*scale, 1)))


def rod(bm, p, q, r1, r2=None, seg=32):
    p, q = Vector(p), Vector(q)
    d = q - p
    bmesh.ops.create_cone(bm, cap_ends=True, segments=seg, radius1=r1, radius2=r1 if r2 is None else r2, depth=d.length,
                          matrix=Matrix.Translation((p + q) / 2) @ d.to_track_quat("Z", "Y").to_matrix().to_4x4())


def clear():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def dome(s=1.0):
    bm = bmesh.new()
    ball(bm, (0, 0, 0), 90 * s, (1, 1, 1.1), 5)
    return _finish("dome", bm, 2.0 * s)


def relief(s=1.0):
    """A plaque 300 x 220 with low bumps, flat behind."""
    bm = bmesh.new()
    n = 150
    verts = {}
    for i in range(n + 1):
        for j in range(n + 1):
            x, y = (i / n - 0.5) * 300, (j / n - 0.5) * 220
            z = 14 + 9 * math.cos(x / 24) * math.cos(y / 24)
            verts[i, j] = bm.verts.new((x * s, y * s, z * s))
    for i in range(n):
        for j in range(n):
            bm.faces.new((verts[i, j], verts[i + 1, j], verts[i + 1, j + 1], verts[i, j + 1]))
    rim = [e for e in bm.edges if e.is_boundary]
    g = bmesh.ops.extrude_edge_only(bm, edges=rim)
    low = [v for v in g["geom"] if isinstance(v, bmesh.types.BMVert)]
    for v in low:
        v.co.z = 0
    bmesh.ops.holes_fill(bm, edges=[e for e in bm.edges if e.is_boundary], sides=0)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return _finish("relief", bm, 0)


def mushroom(s=1.0, stalk=22.0):
    bm = bmesh.new()
    rod(bm, (0, 0, -10 * s), (0, 0, 110 * s), stalk * s)
    ball(bm, (0, 0, 120 * s), 70 * s, (1, 1, 0.6), 5)
    return _finish("mushroom", bm, 1.8 * s)


def figure(s=1.0, name="figure", voxel=2.0):
    """A standing figure: legs apart, a hand on the hip, a big head, a hat brim."""
    bm = bmesh.new()
    rod(bm, (0, 0, -10 * s), (0, 0, 14 * s), 70 * s)
    for x in (-36, 36):
        rod(bm, (x * s, 0, 5 * s), (x * 0.7 * s, 0, 125 * s), 14 * s, 17 * s)
    ball(bm, (0, 0, 165 * s), 42 * s, (1, 0.8, 1.35))
    ball(bm, (0, 0, 262 * s), 40 * s)
    rod(bm, (0, 0, 205 * s), (0, 0, 235 * s), 16 * s)
    rod(bm, (0, 0, 280 * s), (0, 0, 288 * s), 66 * s)
    rod(bm, (0, 0, 286 * s), (0, 0, 350 * s), 38 * s, 6 * s)
    rod(bm, (38 * s, 0, 200 * s), (118 * s, 0, 165 * s), 11 * s)  # hand on the hip: a closed gap
    rod(bm, (118 * s, 0, 165 * s), (34 * s, 0, 130 * s), 11 * s)
    ball(bm, (118 * s, 0, 165 * s), 12 * s)
    rod(bm, (-38 * s, 0, 200 * s), (-80 * s, -60 * s, 190 * s), 11 * s)
    ball(bm, (-80 * s, -60 * s, 190 * s), 15 * s)
    ball(bm, (0, -40 * s, 256 * s), 11 * s)
    return _finish(name, bm, voxel * s)


def bust(s=1.0):
    """Head and shoulders on a socle, about 1.05 m tall."""
    bm = bmesh.new()
    rod(bm, (0, 0, -20 * s), (0, 0, 130 * s), 170 * s, 130 * s)
    rod(bm, (0, 0, 120 * s), (0, 0, 220 * s), 120 * s, 150 * s)
    ball(bm, (0, 0, 380 * s), 250 * s, (1.15, 0.62, 0.8), 5)
    rod(bm, (0, 0, 480 * s), (0, -10 * s, 720 * s), 95 * s, 85 * s)
    ball(bm, (0, -10 * s, 850 * s), 165 * s, (0.86, 1, 1.25), 5)
    ball(bm, (0, -175 * s, 830 * s), 34 * s, (0.8, 1, 1.3))
    for x in (-1, 1):
        ball(bm, (x * 145 * s, 10 * s, 850 * s), 38 * s, (0.4, 0.8, 1.3))
    return _finish("bust", bm, 7.0 * s)


def intricate(s=1.0):
    """A small piece about 75 mm tall covered in fine scales and thin spines."""
    bm = bmesh.new()
    rod(bm, (0, 0, -4), (0, 0, 6), 19)
    rod(bm, (0, 0, 4), (0, 0, 22), 9, 7)
    ball(bm, (0, 0, 38), 19, (1, 0.9, 1.05))
    n = 260
    for k in range(n):
        z = 1 - 2 * (k + 0.5) / n
        if z < -0.8:
            continue
        a = k * math.pi * (3 - math.sqrt(5))
        r = math.sqrt(1 - z * z)
        ball(bm, (18.6 * r * math.cos(a), 16.8 * r * math.sin(a), 38 + 19.4 * z), 1.5, sub=2)
    for k in range(9):
        a = k * 2 * math.pi / 9
        rod(bm, (8 * math.cos(a), 8 * math.sin(a), 52), (17 * math.cos(a), 17 * math.sin(a), 72), 1.6, 0.8, 12)
    o = _finish("intricate", bm, 0.45)
    if s != 1.0:
        o.data.transform(Matrix.Scale(s, 4))
        bpy.context.view_layer.update()
    return o


ALL = {"dome": dome, "relief": relief, "mushroom": mushroom, "figure": figure, "bust": bust, "intricate": intricate}
