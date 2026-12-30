"""
GnomeShell app engine.

Runs inside Blender (started by "GnomeShell.bat" as
`blender -b --factory-startup --python engine/server.py`), serves the app's
screens to your browser on http://127.0.0.1:8765, and does the geometry
with Blender. Only your own computer can reach it.
"""

import base64
import contextlib
import functools
import inspect
import io
import json
import math
import os
import queue
import re
import subprocess
import urllib.request
import uuid
import zlib
import shutil
import socket
import sys
import tempfile
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(os.path.dirname(HERE), "web")
sys.path.insert(0, HERE)

import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Matrix, Vector  # noqa: E402

import mold_shell as ms  # noqa: E402
import insert as ins  # noqa: E402
import split as sp  # noqa: E402
import pour  # noqa: E402
import web as gapweb  # noqa: E402
import seam  # noqa: E402
import flap  # noqa: E402
import room  # noqa: E402
import skin  # noqa: E402
import bend as bends  # noqa: E402
import flange  # noqa: E402
import seams  # noqa: E402
import handlaid  # noqa: E402
import photoscan  # noqa: E402
import marker_sheet  # noqa: E402
import cleanup as scanclean  # noqa: E402
import keepoff  # noqa: E402
import paint_mask  # noqa: E402
import measure  # noqa: E402
import advisor  # noqa: E402
import estimate  # noqa: E402
import casting  # noqa: E402
import moldbox  # noqa: E402
import plaster  # noqa: E402
import pieces as moldpieces  # noqa: E402
import results as moldlog  # noqa: E402
import sheet  # noqa: E402
import bambu  # noqa: E402
import gnomework as gw  # noqa: E402
import winfocus  # noqa: E402

HOME_DOCS = os.path.join(os.path.expanduser("~"), "Documents")
OUT_ROOT = os.path.join(HOME_DOCS if os.path.isdir(HOME_DOCS) else os.path.expanduser("~"), "Mold Shells")
SETTINGS_FILE = os.path.join(OUT_ROOT, "settings.json")
PREVIEW_DIR = tempfile.mkdtemp(prefix="moldshell_")
PORT = int(os.environ.get("MOLDSHELL_PORT", "8765"))
APP_VERSION = "0.54.0"  # the web screens check this, so a window never talks to an older engine
BOOT = f"{os.getpid()}-{int(time.time())}"  # tells an open window that a different engine has taken over

DEFAULT_SETTINGS = {
    "wall_mm": ms.DEFAULTS["wall_mm"],
    "hole_d_mm": ms.DEFAULTS["hole_d_mm"],
    "holes_per_corner": ms.DEFAULTS["holes_per_corner"],
    "channel_pairs": ms.DEFAULTS["channel_pairs"],
    "pair_gap_mm": ms.DEFAULTS["pair_gap_mm"],
    "hole_edge_mm": ms.DEFAULTS["hole_edge_mm"],
    "test_slice_mm": ms.DEFAULTS["test_slice_mm"],
    "test_slice_style": ms.DEFAULTS["test_slice_style"],
    "test_slice_at": ms.DEFAULTS["test_slice_at"],
    "test_slice_band": ms.DEFAULTS["test_slice_band"],
    "test_slice_whole": ms.DEFAULTS["test_slice_whole"],
    "test_size_step_mm": 2.0,
    # Send test slices: GnomeWork's Print Queue, and Bambu Studio to slice with
    "gnomework_url": gw.DEFAULT_URL,
    "gnomework_token": "",
    "bambu_path": "",
    "print_filament": "Bambu PLA Basic",
    # Send shell to printers: the printer model and nozzle it's sliced for, the layer and infill
    "shell_printer": "A2L",
    "shell_nozzle": "0.4",
    "shell_layer_mm": 0.28,
    "shell_infill_pct": 7.0,
    "bed_mm": ms.DEFAULTS["bed_mm"],
    "bed_h_mm": 256.0,
    "bed_d_mm": 256.0,
    "peg_d_mm": 8.0,
    "peg_len_mm": 10.0,
    "peg_clear_mm": 0.2,
    "pegs_on": True,
    "peg_count": 1,
    "peg_style": "round",
    "pour_from": "base",
    "vent_d_mm": 6.0,
    "vent_h_mm": 20.0,
    "vent_min_mm3": 100.0,
    "vent_rise": False,
    "pour_d_mm": 20.0,
    "pour_h_mm": 30.0,
    "split_big_pieces": True,
    "piece_room": True,          # room behind an arm or a leg that would hook a rigid shell piece (room.py)
    "seam_t_mm": 0.56,
    "seam_w_mm": 50.0,
    "seam_gap_mm": 0.0,
    "seam_rim_w_mm": 0.0,
    "seam_rim_t_mm": 2.0,
    "web_t_mm": 1.0,
    "flange_w_mm": 30.0,
    "flange_t_mm": 3.0,
    "flange_gap_mm": 0.2,
    "bottom_trim_mm": ms.DEFAULTS["bottom_trim_mm"],
    "pour_extend_mm": 0.0,
    "pour_flare_deg": 0.0,
    "max_tilt_deg": ms.DEFAULTS["max_tilt_deg"],
    "draft_deg": 2.0,
    "auto_max_pieces": 6,
    "min_piece_pct": 7.0,
    "shell_style": "BOX",
    "contour_mm": ms.DEFAULTS["contour_mm"],
    "strip_w_mm": ms.DEFAULTS["strip_w_mm"],
    "strip_t_mm": ms.DEFAULTS["strip_t_mm"],
    "notch_gap_mm": ms.DEFAULTS["notch_gap_mm"],
    "foot_mm": ms.DEFAULTS["foot_mm"],
    "bump_r_mm": ms.DEFAULTS["bump_r_mm"],
    "stand_h_mm": ms.DEFAULTS["stand_h_mm"],
    "stand_wall_mm": ms.DEFAULTS["stand_wall_mm"],
    "stand_lift_mm": ms.DEFAULTS["stand_lift_mm"],
    "mask_t_mm": 1.2,
    "mask_gap_mm": 0.1,
    "mask_fine_edge": True,
    "mask_smooth": True,
    "mask_lip": True,
    "mask_lip_mm": 6.0,
    "mask_lip_t_mm": 1.6,
}
SHELL_STYLES = ("BOX", "CONTOUR")

# what each setting may be: (name on screen, lowest, highest, whole numbers only)
LIMITS = {
    "wall_mm": ("Wall", 1, 50, False),
    "hole_d_mm": ("Channel diameter", 1, 30, False),
    "holes_per_corner": ("Channels per corner", 0, 12, True),
    "pair_gap_mm": ("Pair spacing", 1, 100, False),
    "hole_edge_mm": ("Channel from edge", 0.5, 30, False),
    "test_slice_mm": ("Test slice thickness", 0.1, 20, False),
    "test_slice_at": ("Level slice height", 0.05, 0.95, False),
    "test_slice_band": ("Test slice width", 1, 10, False),
    "test_size_step_mm": ("Second size", -20, 20, False),
    "bed_mm": ("Plate width", 50, 1000, False),
    "bed_h_mm": ("Max height", 50, 1000, False),
    "bed_d_mm": ("Plate depth", 50, 1000, False),
    "peg_d_mm": ("Peg diameter", 2, 30, False),
    "peg_len_mm": ("Peg length", 3, 60, False),
    "peg_clear_mm": ("Peg clearance", 0, 2, False),
    "peg_count": ("Pegs per cut", 1, 3, True),
    "vent_d_mm": ("Vent diameter", 3, 30, False),
    "vent_h_mm": ("Vent height", 3, 200, False),
    "vent_min_mm3": ("Smallest air pocket to vent", 1, 100000, False),
    "pour_d_mm": ("Pour spout diameter", 5, 100, False),
    "pour_h_mm": ("Pour spout height", 5, 200, False),
    "seam_t_mm": ("Seam card thickness", 0.1, 5, False),
    "mask_t_mm": ("Paint mask thickness", 0.4, 10, False),
    "mask_gap_mm": ("Paint mask gap", -10, 5, False),
    "mask_lip_mm": ("Tape lip height", 1, 40, False),
    "mask_lip_t_mm": ("Tape lip thickness", 0.4, 10, False),
    "seam_w_mm": ("Seam card sticks out", 5, 300, False),
    "seam_gap_mm": ("Seam card gap", 0, 5, False),
    "seam_rim_w_mm": ("Stiff edge width", 0, 100, False),
    "seam_rim_t_mm": ("Stiff edge thickness", 0.5, 10, False),
    "web_t_mm": ("Gap web thickness", 0.2, 10, False),
    **{k: (*v, False) for k, v in flange.SETTINGS.items()},
    "bottom_trim_mm": ("Floor gap", 0, 50, False),
    "pour_extend_mm": ("Pour collar", 0, 200, False),
    "pour_flare_deg": ("Collar flare", 0, 60, False),
    "max_tilt_deg": ("Auto-cut max tilt", 0, 60, False),
    "draft_deg": ("Overhang tolerance", 0, 15, False),
    "auto_max_pieces": ("Maximum pieces", 2, 16, True),
    "min_piece_pct": ("Minimum piece", 1, 45, False),
    "contour_mm": ("Contour thickness", 1.5, 20, False),
    "strip_w_mm": ("Strip width", 4, 40, False),
    "strip_t_mm": ("Strip thickness", 2, 15, False),
    "notch_gap_mm": ("Notch spacing", 10, 200, False),
    "foot_mm": ("Foot", 0, 40, False),
    "bump_r_mm": ("Alignment bumps", 0, 8, False),
    "stand_h_mm": ("Pour stand height", 0, 80, False),
    "stand_wall_mm": ("Stand wall", 1.5, 15, False),
    "stand_lift_mm": ("Tip clearance", 0, 20, False),
    "shell_layer_mm": ("Shell layer height", 0.08, 0.6, False),
    "shell_infill_pct": ("Shell infill", 0, 100, False),
}
SHELL_PRINTERS = ("A2L", "A1")
SHELL_NOZZLES = ("0.4", "0.8")

BUSY_LOCK = threading.Lock()  # one job at a time; checked and taken in one step
STATE = {"latex": None, "name": None, "folder": None, "progress": "", "busy": False,
         "last_ping": None, "bye_at": None, "quit": False, "job_end": 0.0,
         # for an update that waits its turn (see updates below)
         "writing": 0, "wrote_at": 0.0, "hold_at": 0.0, "restarting": None, "restart_pending": None, "restart_error": None}
GATE = threading.RLock()  # whether new work may start, and how many requests are changing something
JOBS = queue.Queue()


# ------------------------------------------------------------ helpers

def bad_setting(k, v):
    """Why a setting's value can't be used, or None if it's fine."""
    if k not in LIMITS:
        return None
    name, lo, hi, whole = LIMITS[k]
    try:
        x = float(v)
    except (TypeError, ValueError):
        return f"{name} needs a number."
    if not math.isfinite(x) or x < lo or x > hi or (whole and x != int(x)):
        unit = " mm" if k.endswith("_mm") else "°" if k.endswith("_deg") else ""
        return f"{name} must be {'a whole number ' if whole else ''}from {lo:g} to {hi:g}{unit}."
    return None


def check_settings(s):
    """Refuse settings that would build nonsense, saying which one is off."""
    problems = [m for m in (bad_setting(k, s.get(k)) for k in LIMITS) if m]
    if str(s.get("shell_style", "BOX")).upper() not in SHELL_STYLES:
        problems.append("Shell style must be Box or Contour.")
    if str(s.get("peg_style", "round")) not in sp.PEG_STYLES:
        problems.append("Peg style must be Round, Square key or Dowel pins.")
    if str(s.get("pour_from", "base")) not in ("base", "top"):
        problems.append("Pour from must be the base or the top.")
    if str(s.get("shell_printer", "A2L")) not in SHELL_PRINTERS:
        problems.append("Shell printer must be an A2L or an A1.")
    if str(s.get("shell_nozzle", "0.4")) not in SHELL_NOZZLES:
        problems.append("Nozzle must be 0.4 or 0.8 mm.")
    elif not bad_setting("shell_layer_mm", s.get("shell_layer_mm")) and float(s.get("shell_layer_mm")) > 0.75 * float(s.get("shell_nozzle", "0.4")) + 1e-9:
        problems.append(f"Shell layer height can be at most {0.75 * float(s.get('shell_nozzle', '0.4')):g} mm with a {s.get('shell_nozzle')} mm nozzle.")
    if problems:
        raise RuntimeError(" ".join(problems))
    return s


def load_settings():
    s = dict(DEFAULT_SETTINGS)
    own = _read_json(SETTINGS_FILE, {})
    if isinstance(own, dict):
        s.update({k: v for k, v in own.items() if k in DEFAULT_SETTINGS})
    for k in LIMITS:  # a value saved by an older version that it shouldn't have taken
        if bad_setting(k, s.get(k)):
            s[k] = DEFAULT_SETTINGS[k]
    if str(s.get("peg_style")) not in sp.PEG_STYLES:
        s["peg_style"] = DEFAULT_SETTINGS["peg_style"]
    if str(s.get("pour_from")) not in ("base", "top"):
        s["pour_from"] = DEFAULT_SETTINGS["pour_from"]
    if s.get("test_slice_mm") == 0.4:  # the old default (2 layers at 0.2 mm): test slices are 2 at 0.28 mm now
        s["test_slice_mm"] = DEFAULT_SETTINGS["test_slice_mm"]
    for k in ("gnomework_url", "gnomework_token", "bambu_path", "print_filament"):
        s[k] = str(s.get(k) or "").strip() or DEFAULT_SETTINGS[k]
    if str(s.get("shell_style")).upper() not in SHELL_STYLES:
        s["shell_style"] = "BOX"
    s["shell_style"] = str(s["shell_style"]).upper()
    s["shell_printer"] = s["shell_printer"] if s.get("shell_printer") in SHELL_PRINTERS else DEFAULT_SETTINGS["shell_printer"]
    s["shell_nozzle"] = str(s.get("shell_nozzle")) if str(s.get("shell_nozzle")) in SHELL_NOZZLES else DEFAULT_SETTINGS["shell_nozzle"]
    if float(s["shell_layer_mm"]) > 0.75 * float(s["shell_nozzle"]):
        s["shell_layer_mm"] = DEFAULT_SETTINGS["shell_layer_mm"]
    return s


def save_settings(s):
    os.makedirs(OUT_ROOT, exist_ok=True)
    _write_json(SETTINGS_FILE, {k: s[k] for k in DEFAULT_SETTINGS if k in s})


# Folder names Windows keeps for itself, and the one in Mold Shells that isn't a scan
TAKEN_NAMES = {"con", "prn", "aux", "nul", "phone scans", moldlog.PHOTOS} | {f"{x}{k}" for x in ("com", "lpt") for k in range(1, 10)}


def folder_name(name):
    """A scan's name as its folder has it. Any dot in it stays ("gnome v1.5"):
    this is for a name GnomeShell already gave, safe_name for a file's."""
    keep = "".join(c if c.isalnum() or c in " -_()." else "_" for c in str(name or "")).strip(" .")
    return (keep + " scan" if keep.split(".")[0].strip().lower() in TAKEN_NAMES else keep) or "scan"


def safe_name(filename):
    """The name of the scan in a file: the file's own, without its extension."""
    return folder_name(os.path.splitext(os.path.basename(filename or "scan"))[0])


def progress(msg):
    STATE["progress"] = msg
    print("@@progress" if IS_WORKER else "[mold shell]", msg, flush=True)  # a queued build's progress goes back to the engine


def _read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


FILES_LOCK = threading.RLock()  # held while one of the person's files is read, changed and written back


def _write_json(path, data):
    """Written whole beside the file, which it then replaces, so it's never left half written."""
    tmp = f"{path}.{threading.get_ident()}.tmp"  # requests run side by side: each has its own
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        for left in range(9, -1, -1):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:  # Windows won't replace a file another request is reading just now
                if not left:
                    raise
                time.sleep(0.05)
    finally:
        _drop_file(tmp)


def _one_at_a_time(fn):
    """Two requests at once can't both read a file and then write over each other's change."""
    @functools.wraps(fn)
    def locked(*a, **k):
        with FILES_LOCK:
            return fn(*a, **k)
    return locked


def recent():
    out = []
    if not os.path.isdir(OUT_ROOT):
        return out
    for d in os.listdir(OUT_ROOT):
        folder = os.path.join(OUT_ROOT, d)
        if not os.path.isfile(os.path.join(folder, "scan.stl")):
            continue
        info = _read_json(os.path.join(folder, "info.json"), {}) or {}
        lay = _read_json(os.path.join(folder, "layouts.json"), {}) or {}
        auto = lay.get("auto") or {}
        if not info and not auto:
            continue
        r = {"name": info.get("name", d), "built_at": info.get("built_at", ""), "pieces": info.get("pieces"),
             "scan_dims": info.get("scan_dims") or auto.get("dims"), "saved_at": auto.get("at", ""),
             "layouts": len(lay.get("saved") or []), "slices_only": bool(info.get("slices_only"))}
        r["when"] = max(r["built_at"], r["saved_at"])
        out.append(r)
    out.sort(key=lambda r: r["when"], reverse=True)
    return out[:1000]  # the screen shows the newest few, searches the rest


# The scans open in tabs, so they open again next time.
TABS_FILE = os.path.join(OUT_ROOT, "tabs.json")


def tabs_load():
    t = _read_json(TABS_FILE, {}) or {}
    names = [n for n in (t.get("tabs") or []) if isinstance(n, str) and os.path.isfile(os.path.join(OUT_ROOT, folder_name(n), "scan.stl"))]
    active = t.get("active") if t.get("active") in names else (names[0] if names else None)
    return {"tabs": names, "active": active}


@_one_at_a_time
def tabs_save(data):
    names = []
    for n in data.get("tabs") or []:
        if isinstance(n, str) and n and os.path.basename(n) == n and n not in (".", "..") and n not in names:
            names.append(n)
    active = data.get("active") if data.get("active") in names else None
    _write_json(TABS_FILE, {"tabs": names[:30], "active": active})
    return {"tabs": names[:30], "active": active}


# ------------------------------------------------------- geometry jobs
# These run on Blender's main thread only (see main loop at the bottom).

MODEL_TYPES = (".stl", ".obj", ".ply", ".blend")
PHONE = None  # photoscan.PhoneLink: photos from the GnomeShell Scan phone app (started in main)


def _as_stl(data, filename):
    """An OBJ, PLY or .blend file turned into STL bytes: every visible mesh in it
    joined into one model, in millimetres. Text, curves and modifiers in a
    .blend come out as they look in Blender."""
    import tempfile
    ext = os.path.splitext(filename or "")[1].lower()
    what = os.path.basename(filename or "That file")
    tmp = tempfile.mkdtemp(prefix="moldshell_")
    path = os.path.join(tmp, "model" + ext)
    with open(path, "wb") as f:
        f.write(data)
    f_mm = 1.0
    try:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        if ext == ".obj":
            bpy.ops.wm.obj_import(filepath=path)
            objs = list(bpy.context.scene.objects)
        elif ext == ".ply":
            bpy.ops.wm.ply_import(filepath=path)
            objs = list(bpy.context.scene.objects)
        else:
            try:
                with bpy.data.libraries.load(path, link=False) as (src, dst):
                    dst.scenes = list(src.scenes)[:1]
            except Exception:
                raise RuntimeError(f"{what} will not open here. If it was saved in a newer Blender, "
                                   "export the model as an STL or OBJ from Blender and load that.")
            if not dst.scenes:
                raise RuntimeError(f"{what} has no scene in it.")
            sc = dst.scenes[0]
            vl = sc.view_layers[0] if sc.view_layers else None
            def shown(o):
                try:
                    return o.visible_get(view_layer=vl) if vl else not o.hide_render
                except Exception:
                    return not o.hide_render
            objs = [o for o in sc.objects if o.type in ("MESH", "CURVE", "SURFACE", "META", "FONT") and shown(o)]
            for o in objs:
                bpy.context.scene.collection.objects.link(o)
            u = sc.unit_settings
            if u.system != "NONE" and u.scale_length > 0:
                f_mm = u.scale_length * 1000.0  # Blender units to mm
        objs = [o for o in objs if o.type in ("MESH", "CURVE", "SURFACE", "META", "FONT")]
        cos, tris, n = [], [], 0
        for o in objs:
            try:
                co, t = ms._world_tris(o)
            except Exception:
                continue
            if len(t):
                cos.append(co)
                tris.append(t + n)
                n += len(co)
        if not tris:
            raise RuntimeError(f"{what} has no 3D model in it that GnomeShell can read.")
        co, t = np.vstack(cos), np.vstack(tris)
        big = float(np.ptp(co, axis=0).max())
        if not 5 <= big * f_mm <= 3000:
            f_mm = 1.0  # the units must have meant mm
        co = co * f_mm
        out = os.path.join(tmp, "model.stl")
        ms._write_stl(out, co, t)
        with open(out, "rb") as f:
            return f.read()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def job_load(stl_bytes, filename, resave=True, prepared=False):
    """Load a file; if it won't open, put back the scan that was open (loading
    starts by clearing Blender, so the screen and the engine would disagree)."""
    before = STATE.get("folder") if STATE.get("latex") else None
    try:
        return _job_load(stl_bytes, filename, resave, prepared)
    except Exception:
        if before and os.path.isfile(os.path.join(before, "scan.stl")):
            try:
                with open(os.path.join(before, "scan.stl"), "rb") as f:
                    _job_load(f.read(), os.path.basename(before) + ".stl", resave=False, prepared=True, quick=True)
            except Exception:
                traceback.print_exc()
        raise


MASK_FILES = " - paint mask"  # the paint mask's STL and 3MF: "<name> - paint mask.stl"


def _shell_file(f):
    """Whether a file in a scan's folder is one the shell's build makes, and so
    replaces. The scan and what the other tools saved there are not."""
    low = f.lower()
    return low.endswith((".stl", ".3mf")) and f not in ("scan.stl", "prepared.stl") and not low.endswith((" - model.stl", MASK_FILES + ".stl", MASK_FILES + ".3mf")) \
        and " - part " not in f and " - seam card" not in f and FLANGE_FILES not in f and SHIM_FILES not in f and not f.startswith(BOX_FILES)


CAST_FILE = "cast.json"  # what the piece is cast in, and how thick a finished skin is
SKIN_FILE = "skin.json"  # what the loaded model is, and the skin planned for an original


def _drop_file(path):
    if os.path.isfile(path):
        os.remove(path)


def _job_load(stl_bytes, filename, resave=True, prepared=False, quick=False):
    """Load a scan. A new file starts from the scan as it is; reopening a recent
    scan (prepared=True) brings back how you last sized, turned or trimmed it.
    OBJ, PLY and .blend files are turned into an STL first."""
    progress("Loading scan")
    if resave and os.path.splitext(filename or "")[1].lower() in (".obj", ".ply", ".blend"):
        progress("Reading " + os.path.splitext(filename)[1][1:].upper() + " file")
        stl_bytes = _as_stl(stl_bytes, filename)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    STATE["scan_undo"] = []
    STATE["scan_redo"] = []
    name = safe_name(filename)
    folder = os.path.join(OUT_ROOT, name)
    if resave and not _readable_stl(stl_bytes):
        raise RuntimeError(f"{os.path.basename(filename or 'That file')} is not a 3D model GnomeShell can read. "
                           "Save the scan as an STL again from your scan software and load that.")
    new_folder = not os.path.isdir(folder)
    os.makedirs(folder, exist_ok=True)
    src = os.path.join(folder, "scan.stl")
    prep_stl = os.path.join(folder, "prepared.stl")
    another = False
    if resave:
        with open(src, "rb") if os.path.isfile(src) else io.BytesIO() as f:
            another = f.read() != stl_bytes
        if os.path.isfile(src):
            shutil.copyfile(src, src + ".last")  # the last good scan, in case this one won't open
        with open(src, "wb") as f:
            f.write(stl_bytes)
    use_prep = prepared and os.path.isfile(prep_stl)
    try:
        bpy.ops.wm.stl_import(filepath=prep_stl if use_prep else src)
        latex = bpy.context.selected_objects[0] if bpy.context.selected_objects else None
        if latex is None or latex.type != "MESH" or not len(latex.data.polygons):
            raise RuntimeError("empty")
        if min(latex.dimensions) <= 0:
            raise RuntimeError("flat")
    except Exception:
        if new_folder:
            shutil.rmtree(folder, ignore_errors=True)
        elif os.path.isfile(src + ".last"):
            os.replace(src + ".last", src)
        raise RuntimeError(f"{os.path.basename(filename or 'That file')} has no 3D model in it that GnomeShell can read. "
                           "Save the scan as an STL again from your scan software and load that.")
    if os.path.isfile(src + ".last"):
        os.remove(src + ".last")
    if another:  # another file by the same name may be the skin this time: ask again
        _drop_file(os.path.join(folder, SKIN_FILE))
        _drop_file(os.path.join(folder, CAST_FILE))
    if not use_prep and os.path.isfile(prep_stl):
        os.remove(prep_stl)  # starting over from the scan itself
    latex.name = "LATEX"
    bpy.context.view_layer.objects.active = latex
    STATE.update(latex=latex.name, name=name, folder=folder)
    prep = _read_json(os.path.join(folder, "prep.json"), {}) if use_prep else {}
    if prep.get("spouts"):
        latex["spouts"] = json.dumps(prep["spouts"])
    latex["webs"] = int(prep.get("webs") or 0)
    try:
        latex["skin"] = json.dumps(skin.check(_read_json(os.path.join(folder, SKIN_FILE), {})))
    except RuntimeError:  # the file was changed by hand into something that can't be built
        latex["skin"] = json.dumps({"model": skin.FINISHED})
    # a scan only millimetres across was saved in other units: bring it up to size
    big = float(max(latex.dimensions))
    grow = _tiny_scale(big)
    if grow != 1:
        _apply_matrix(latex, Matrix.Scale(grow, 4))  # spouts move with it
        if use_prep:
            prep = _read_json(os.path.join(folder, "prep.json"), {}) or {}
            if prep.get("loaded_dims") and max(prep["loaded_dims"]) < TINY_MM:
                prep["loaded_dims"] = [round(x * grow, 2) for x in prep["loaded_dims"]]
                _write_json(os.path.join(folder, "prep.json"), prep)
    _settle(latex)
    if not use_prep:
        prep = {"loaded_dims": [round(x, 2) for x in latex.dimensions]}
        _write_json(os.path.join(folder, "prep.json"), prep)
    # how the model was turned, sized and moved since the scan was loaded: what is placed on it is kept in the loaded scan's own place
    STATE["frame"], STATE["keep_off"] = _frame_of(prep) if use_prep else Matrix.Identity(4), []
    if grow != 1 and use_prep:
        STATE["frame"] = Matrix.Scale(grow, 4) @ STATE["frame"]
        _frame_keep()
        co, tris = ms._world_tris(latex)
        ms._write_stl(prep_stl, co, tris)
    info = _scan_info(latex)
    if grow != 1:
        info["grown"] = {"factor": grow, "was": float(f"{big:.3g}")}
    info["file"] = os.path.basename(filename or "scan.stl")
    info["prepared"] = bool(use_prep)
    if not use_prep:  # a fresh scan that still has the floor it was scanned on: offer to clean it up
        try:
            co, tris = ms._world_tris(latex)
            fl = scanclean.find_floor(co, tris)
            if scanclean.is_floor(fl):
                info["floor_share"] = round(float(fl[2]), 3)
            else:
                bn = scanclean.find_bench(co, tris)  # stood on a bench or table, with no floor round it
                if bn is not None:
                    info["floor_share"] = round(float(bn[3]), 3)
        except Exception:
            traceback.print_exc()
    info["layouts"] = _read_json(os.path.join(folder, "layouts.json"), {}) or {}
    info["paint_mask"] = _mask_saved(latex)
    if not quick:
        progress("Finding the best cut")
        info["suggested"] = job_suggest(load_settings().get("max_tilt_deg", 30))
    return info


TINY_MM = 20.0  # a scan smaller than this across was saved in other units (Blender's metres, say)


def _tiny_scale(big):
    """How much to scale a scan that came in far too small, by a power of ten:
    the one that makes it 50 to 1000 mm across, preferring metres (x1000), then
    x100, then cm (x10); failing those, whatever lands nearest 200 mm."""
    if not big or big >= TINY_MM:
        return 1
    for f in (1000, 100, 10):
        if 50 <= big * f <= 1000:
            return f
    return min((10, 100, 1000, 10000, 100000), key=lambda f: abs(math.log(big * f / 200.0)))


def _readable_stl(b):
    """A quick look at the bytes: a binary STL's size, or a text STL with at
    least one facet. Blender has the last word when it reads the file."""
    if len(b) >= 134 and (len(b) - 84) % 50 == 0:
        return True  # binary: 80-byte header, a count, then 50 bytes per triangle
    head = b[:4096].lstrip().lower()
    return head.startswith(b"solid") and b"facet" in b[:200000].lower()


def _open_edge_count(obj):
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    n = sum(1 for e in bm.edges if not e.is_manifold)
    bm.free()
    return n


def _m4(R=None, t=None):
    M = np.eye(4)
    if R is not None:
        M[:3, :3] = np.asarray(R, float)
    if t is not None:
        M[:3, 3] = t
    return M


def _xf(M, co):
    """4x4 M applied to points co (n x 3)."""
    return np.asarray(co, float) @ M[:3, :3].T + M[:3, 3]


def part_letters(k):
    """A to Z, then AA, AB and on: the letter of a piece's k-th part."""
    return (part_letters(k // 26 - 1) if k > 25 else "") + chr(65 + k % 26)


def part_label(name):
    """What a part is called on the plates and in the plate files."""
    if name.startswith(ms.PIECE_PREFIX) and name.endswith(ms.TEST_SUFFIX):
        tag = name[len(ms.PIECE_PREFIX):-len(ms.TEST_SUFFIX)]
        return "Test slice" if tag == ms.WHOLE else "Test slice, piece " + tag
    if name.startswith(ms.PIECE_PREFIX):
        return "Shell " + name[len(ms.PIECE_PREFIX):]
    if name.startswith("SEAM_CARD_"):
        return "Seam card " + name[len("SEAM_CARD_"):]
    m = re.fullmatch(r"(FLANGE|FLANGE_FOOT|FLANGE_CLIP|SKIN_HALF)_(\d+)", name)
    if m:
        return {"FLANGE": "Flange part", "FLANGE_FOOT": "Flange foot", "FLANGE_CLIP": "Flange clip", "SKIN_HALF": "Skin piece"}[m[1]] + " " + m[2]
    return {"HOLDER": "Insert holder", "CUP": "Insert mold", "INSERT": "Silicone insert",
            "INSERT_POUR": "Silicone insert, poured"}.get(name, name)


def _insert_parts(spec, report, folder, bed_mm, latex, skin_mm=0.0, outer=None):
    """The holder and the cup (the insert's mold) for a silicone insert, saved
    next to the shell, and the silicone itself as it would come out of the cup.
    Returns the holder, its info, and the parts to show: each with its points
    where it shows in the scan's space and A, the 4x4 from there to how it
    prints (None for the silicone, which isn't printed)."""
    box = tuple(report["box_frame"])
    R = Matrix(report["frame_R"])
    F = np.array(R.to_4x4())  # box frame -> scan
    progress("Making the insert holder")
    holder = ins.make_holder(spec, box, R.to_4x4())
    progress("Making the insert mold")
    cup = ins.make_cup(spec, box)
    progress("Pouring the silicone (a preview)")
    sil = ins.make_silicone(spec, box)
    parts = []
    # the holder where it locks on; it prints hub down, as made
    co_w, tris = ms._world_tris(holder)
    loc = _xf(np.linalg.inv(F), co_w)
    A_h = _m4(t=(0, 0, -loc[:, 2].min())) @ np.linalg.inv(F)
    parts.append({"name": "HOLDER", "co": co_w, "tris": tris, "A": A_h, "pull": [0, 0, -1], "kind": "holder"})
    # the cup stands beside the shell, on the same face; it prints as made
    Wc = F @ np.array(ins.cup_place(spec, box))
    co_c, tris_c = ins.mesh_local(cup)
    parts.append({"name": "CUP", "co": _xf(Wc, co_c), "tris": tris_c, "A": np.linalg.inv(Wc), "pull": [0, 0, 0], "kind": "cup"})
    # the silicone: hanging on the holder, and still in the cup as poured
    co_s, tris_s = ins.mesh_local(sil)
    parts.append({"name": "INSERT", "co": _xf(F, co_s), "tris": tris_s, "A": None, "pull": [0, 0, -1], "kind": "insert"})
    parts.append({"name": "INSERT_POUR", "co": _xf(Wc @ np.array(ins.cup_matrix(spec, box)), co_s), "tris": tris_s, "A": None,
                  "pull": [0, 0, 0], "kind": "pour", "in": "CUP"})
    out = {}
    for p, name in ((parts[0], "holder"), (parts[1], "insert_cup")):
        co = _xf(p["A"], p["co"])
        ms._write_stl(os.path.join(folder, name + ".stl"), co, p["tris"])
        ms.write_3mf(os.path.join(folder, name + ".3mf"), [(part_label(p["name"]), co, p["tris"])], bed_mm, arrange=True)
        out[name] = [round(float(x), 1) for x in co.max(0) - co.min(0)]
    for p in parts:
        ms._write_stl(os.path.join(PREVIEW_DIR, p["name"] + ".stl"), p["co"], p["tris"])
    ms._remove(cup)
    ms._remove(sil)
    clear = ins.clearances(spec, box, R, latex, skin_mm, outer)
    info = {"holder_mm": out["holder"], "cup_mm": out["insert_cup"], "silicone_l": round(ins.silicone_ml(spec) / 1000, 2),
            "thinnest_mm": clear["thinnest_mm"], "turning_mm": clear["turning_mm"], "lock_room_mm": clear["lock_room_mm"],
            "air_holes": int(holder.get("air_holes", 0)), "lock_channel_gap_mm": report.get("lock_channel_gap_mm"),
            "taper": spec["taper"],
            "fits_plate": bool(max(out["holder"][:2]) <= bed_mm and max(out["insert_cup"][:2]) <= bed_mm)}
    return holder, info, parts


def _seam_parts(cards, folder, settings=None):
    """The seam cards for the build: saved laid flat as "<name> - seam card N.stl"
    (as Save seam card STL does), and the parts to show."""
    made = _seam_cards(cards, settings=settings)
    for f in os.listdir(folder):
        if " - seam card" in f and f.lower().endswith(".stl"):
            os.remove(os.path.join(folder, f))
    parts, files = [], []
    for k, (card, info, c) in enumerate(made, 1):
        co, tris = ms._world_tris(card)
        A = seam.flat_matrix(co, info["out"], info.get("normal"))
        name = f"{STATE['name']} - seam card {k}.stl" if len(made) > 1 else f"{STATE['name']} - seam card.stl"
        ms._write_stl(os.path.join(folder, name), _xf(A, co), tris)
        files.append(name)
        parts.append({"name": f"SEAM_CARD_{k}", "co": co, "tris": tris, "A": A, "pull": [float(x) for x in info["out"]], "kind": "seam"})
        ms._write_stl(os.path.join(PREVIEW_DIR, f"SEAM_CARD_{k}.stl"), co, tris)
        ms._remove(card)
    return parts, files


# The printed flange for a skin brushed in two halves (see flange.py). Its files
# all have " - flange" in their name, so a shell build leaves them alone.
FLANGE_FILES = " - flange"
FLANGE_PARTS = "flange parts"  # the last flange saved, kept for Send flange to printers
FLANGE_KEYS = tuple(flange.SETTINGS)


def _two_key(latex, two, settings):
    """Everything the flange and the room for it depend on."""
    lim = {k: v["value"] for k, v in _advisor_data()["limits"].items() if k.startswith("flange_") or k == "thin_skin_overhang"}
    keys = FLANGE_KEYS + ("pour_extend_mm", "pour_flare_deg", "bed_mm", "bed_d_mm", "bed_h_mm", "draft_deg")
    lim.update({k: v["value"] for k, v in _advisor_data()["limits"].items() if _follows(two) and k in BEND_LIMITS})
    return json.dumps([_shape_key(latex), _spouts(latex), _skin(latex), two["point"], two["normal"], _follows(two), seams.more(two), lim, {k: settings.get(k) for k in keys}, _keep_key() if _follows(two) else []])


BEND_LIMITS = ("detail_mm", "thin_mm")


# Places marked by hand for seams to keep off (keepoff.py). The screen keeps them
# with the layout, in the loaded scan's own place, and sends them along with what
# it asks for; every search on the model that is loaded finds them through keepoff.now.
def _keep_places():
    """The marked places on the model as it stands now."""
    return keepoff.moved(STATE.get("keep_off") or [], STATE.get("frame") or Matrix.Identity(4))


def _keep_key():
    """What was worked out with other marked places is not the same."""
    return [[round(v, 2) for v in d] for q in _keep_places() for d in [[q["id"]], *q["discs"]]]


def _keep_now():
    if not STATE.get("keep_off") or not STATE.get("latex") or STATE["latex"] not in bpy.data.objects:
        return None
    latex = bpy.data.objects[STATE["latex"]]
    key = [latex.data.as_pointer(), len(latex.data.vertices), [tuple(c) for c in latex.bound_box], [tuple(r) for r in latex.matrix_world], _keep_key()]  # cheap: it is asked often
    had = STATE.get("keep_made") or {}
    if had.get("key") != key:
        STATE["keep_made"] = had = {"key": key, "K": keepoff.KeepOff(*ms._world_tris(latex), _keep_places())}
    return had["K"]


keepoff.provider = _keep_now


def _follows(two):
    """Whether the parting line is to follow the shape. A layout from before there was a choice has the flat cut."""
    return bool(two) and two.get("line") == "shape"


def _bend(latex, two, settings, gaps=None):
    """The parting surface that follows the shape for this cut (bend.Bend), or
    None for the flat cut: chosen, or because nothing better was found. What was
    found is kept, for the screen too (_line)."""
    if not _follows(two):
        return None
    flange.plane(two)
    lim, W = {k: v["value"] for k, v in _advisor_data()["limits"].items()}, float(settings["flange_w_mm"])
    ends = seams.ends(two, _skin(latex).get("thickness_mm") or 0, _skin(latex).get("clearance_mm") or 0, _advisor_data())
    key, kept = json.dumps([_shape_key(latex), _spouts(latex), two["point"], two["normal"], W, [lim[k] for k in BEND_LIMITS], _keep_key(), [[[float(x) for x in p], w] for p, w in ends]]), STATE.setdefault("bends", [])
    B = next((b for k, b in kept if k == key), None)
    if B is None:
        gaps = _gaps_of(latex) if gaps is None else gaps
        progress("Finding a parting line that follows the shape")
        H = float(latex.dimensions.z) + W
        B = bends.find(*ms.outside(latex), two["point"], two["normal"], gaps, lim, W, (flange.TAB, min(80.0, max(25.0, 0.3 * H))), _spouts(latex), ends)
    else:
        kept[:] = [q for q in kept if q[0] != key]  # the last one asked for goes last (_line)
    kept.append((key, B))
    del kept[:-4]
    return B if B.report["worth"] else None


def _line(latex, two, settings):
    """The parting line for the screen: what it does, and how it compares with the flat cut. None: the flat cut was chosen."""
    if not _follows(two):
        return None
    B = _bend(latex, two, settings)
    R = B.report if B is not None else next(b for k, b in reversed(STATE["bends"]) if json.loads(k)[2:4] == json.loads(json.dumps([two["point"], two["normal"]]))).report
    return dict(R, text=advisor.line_words(R))


def _gaps_of(latex):
    """The closed gaps in the model, looked for once for each shape."""
    key = _shape_key(latex)
    if (STATE.get("gaps_found") or {}).get("key") != key:
        STATE["gaps_found"] = {"key": key, "webs": gapweb.find(latex, progress)}
    return STATE["gaps_found"]["webs"]


def _two_plan(latex, two, settings, look=True):
    """The flange along the parting line. look: look for closed gaps too, to say which the seam frees."""
    c = _skin(latex)
    if c["model"] != skin.ORIGINAL:
        raise RuntimeError("The flange is made against the original, and this scan is set as a finished skin. Set the loaded model to Original first.")
    if not all(isinstance(two.get(k), (list, tuple)) and len(two[k]) == 3 for k in ("point", "normal")):
        raise RuntimeError("Pick the cut the two halves part along.")
    flange.plane(two)  # a cut that can't be used says so before the slow part
    return seams.made(latex, two, c["thickness_mm"], c["clearance_mm"], _advisor_data(), settings, _spouts(latex), _printer(settings),
                       _gaps_of(latex) if look else None, progress, _bend(latex, two, settings))


def _seams_work(latex, settings):
    """For seams.suggest: raises when no flange can be made along these seams, or one could not be taken off again."""
    c = _skin(latex)
    each = (c["thickness_mm"], c["clearance_mm"], _advisor_data(), settings, _spouts(latex), _printer(settings))

    def works(two, quick):
        progress("Checking that the flange of a second seam comes off")
        if quick:
            seams.second_off(latex, two, *each)
        else:
            seams.made(latex, two, *each, None, progress, _bend(latex, dict({"line": "shape"}, **two), settings))
    return works


def _two_outer(latex, two, settings, P=None):
    """_outer with the room for both rubber edges on it: (object, spouts, plan). Kept until something it depends on changes."""
    key, had = _two_key(latex, two, settings), STATE.get("two_outer") or {}
    if had.get("key") == key and had.get("name") in bpy.data.objects:
        return bpy.data.objects[had["name"]], had["spouts"], had["plan"]
    P = P or next((x["plan"] for x in STATE.get("edged") or [] if x["key"] == key and x.get("plan")), None) or _two_plan(latex, two, settings, look=False)
    outer, spouts = _outer(latex)
    ext = None
    if float(settings.get("pour_extend_mm") or 0) > 0:  # the pour collar follows the skin's own opening, not the flange
        outer = ext = ms.make_pour_extension(outer, float(settings["pour_extend_mm"]), float(settings.get("pour_flare_deg") or 0))
    progress("Making room for both rubber edges in the mother mold")
    if had.get("name"):
        ms._remove(had["name"])
    obj = seams.join(outer, P)
    if ext is not None:
        ms._remove(ext)
    STATE["two_outer"] = {"key": key, "name": obj.name, "spouts": spouts, "plan": P}
    return obj, spouts, P


EDGED = "SKIN_EDGED"
EDGED_KEEP = 2  # the Cuts tab's own, and the advisor's


def _edged(latex, two, settings):
    """The outside of the planned skin with its rubber edges along this cut,
    for what catches on the Cuts tab and in the advice: {"name", "url", "plan"}, or
    {"why"} when no flange can be made there. The build's own (_two_outer) has
    the pour collar on it too. The last ones are kept."""
    key, kept = _two_key(latex, two, settings), STATE.setdefault("edged", [])
    for x in [x for x in kept if x.get("name") and x["name"] not in bpy.data.objects]:
        kept.remove(x)  # another scan was opened
    had = next((x for x in kept if x["key"] == key), None)
    if had is None:
        STATE["edged_rev"] = n = STATE.get("edged_rev", 0) + 1
        had = {"key": key}
        try:
            if not two or _skin(latex)["model"] != skin.ORIGINAL:
                raise RuntimeError("The rubber edges are worked out from the original with a planned skin.")
            flange.plane(two)  # a cut that can't be used says so before the slow part
            progress("Working out the rubber edges")
            c, (outer, _) = _skin(latex), _outer(latex)
            P = seams.made(latex, two, c["thickness_mm"], c["clearance_mm"], _advisor_data(), settings, _spouts(latex), _printer(settings), None, progress, _bend(latex, two, settings))
            obj = seams.join(outer, P, f"{EDGED}_{n}")
            had.update(plan=P, name=obj.name, url=f"/api/preview/{EDGED}_{n}.stl")
            co, tris = ms._world_tris(obj)
            ms._write_stl(os.path.join(PREVIEW_DIR, f"{EDGED}_{n}.stl"), co, tris)
            had["buried"] = np.flatnonzero(ms.buried(co, tris)).tolist()
        except RuntimeError as e:
            had["why"] = str(e)
    else:
        kept.remove(had)
    kept.append(had)
    while len(kept) > EDGED_KEEP:
        old = kept.pop(0)
        if old.get("name"):
            ms._remove(old["name"])
            with contextlib.suppress(OSError):
                os.remove(os.path.join(PREVIEW_DIR, old["url"].rsplit("/", 1)[1]))
    return had


def job_edges(two):
    """The Cuts tab's surface with the rubber edges of a two-piece skin on it."""
    latex, s = _latex(), load_settings()
    got = _edged(latex, two, s)
    B = got["plan"]["bend"] if got.get("plan") else None
    return dict({k: got.get(k) for k in ("url", "why", "buried")}, bend=B and B.as_dict(), line=_line(latex, two, s) if got.get("url") else None)


def _round_two(latex, two, settings):
    """What the Cuts tab counts on: (the skin with its rubber edges, the skin
    without them), or (the skin, None) when there are no edges."""
    outer = _outer_or_scan(latex)[0]
    name = _edged(latex, two, settings).get("name") if two and outer is not latex else None
    return (bpy.data.objects[name], outer) if name else (outer, None)


def _flap_cards(latex, cards):
    """The seam cards whose flap stands outside the skin the shell is built
    round: all of them on an original with a planned skin. A scan of a finished
    skin has its flap in it already, or was made without one."""
    return list(cards or []) if _skin(latex)["model"] == skin.ORIGINAL else []


def _cards_now(latex, cards):
    """The cards where the model stands: a test slice at a second size grows it without touching its mesh."""
    M, f = latex.matrix_world, latex.matrix_world.median_scale
    if M == Matrix.Identity(4):
        return cards
    out = []
    for c in cards:
        at = lambda z: (M @ Vector((c["point"][0], c["point"][1], z))).z  # noqa: B023, E731
        q = dict(c, point=list(M @ Vector(c["point"])))
        q.update({k: at(c[k]) for k in ("top", "bottom") if c.get(k) is not None})
        q.update({k: c[k] * f for k in ("back", "ahead") if c.get(k) is not None})
        out.append(q)
    return out


def _flap_relief():
    return float(_advisor_data()["limits"]["flange_relief_mm"]["value"])


def _with_flaps(latex, outer, cards, settings, collar=False):
    """What the shell is built round with room for the seam cards' flaps on it:
    (object, whether the pour collar is on it already). No card, or a finished
    skin: outer itself, untouched. collar: outer has it already. Kept until
    something it depends on changes."""
    cards = _flap_cards(latex, cards)
    if not cards:
        return outer, collar
    ext, flare, relief = float(settings.get("pour_extend_mm") or 0), float(settings.get("pour_flare_deg") or 0), _flap_relief()
    co, tris = ms._world_tris(outer)
    key = json.dumps([zlib.crc32(co.tobytes()), zlib.crc32(np.asarray(tris).tobytes()), cards, _skin(latex), relief, {k: dict(load_settings(), **settings)[k] for k in SEAM_KEYS}, collar or [ext, flare]])
    had = bpy.data.objects.get(flap.NAME)
    if had is not None and had.get("key") == key:
        return had, collar or ext > 0
    if had is not None:
        ms._remove(had)
    progress("Making room for the seam cards' flaps in the mother mold")
    made = [card for card, _, _ in _seam_cards(_cards_now(latex, cards), latex=latex, settings=settings)]
    base = ms.make_pour_extension(outer, ext, flare) if ext > 0 and not collar else outer  # the collar follows the skin's own opening, not the flap
    try:
        o = flap.join(base, latex, made, _skin_mm(latex), relief)
    finally:
        for card in made:
            ms._remove(card)
        if base is not outer:
            ms._remove(base)
    o["key"] = key
    return o, collar or ext > 0


def _with_room(outer, specs, settings, collar=False, finest=room.CELL, bare=None, say=None):
    """What the shell is built round with room behind whatever would hold a
    rigid piece (room.py): (object, whether the pour collar is on it already,
    what was done). Every piece comes off as it is, or the setting is off:
    outer itself, untouched. bare: the skin without its rubber edges, when outer
    has them on. say: where its progress goes. Kept until something it depends on changes."""
    specs, say = [q for q in specs or []], say or progress
    if not specs or not settings.get("piece_room", True):
        return outer, collar, []
    ext, flare = float(settings.get("pour_extend_mm") or 0), float(settings.get("pour_flare_deg") or 0)
    co, tris = ms._world_tris(outer)
    key = json.dumps([zlib.crc32(co.tobytes()), zlib.crc32(np.asarray(tris).tobytes()), [[q.get("hs"), q.get("cells"), q.get("pull")] for q in specs], finest, collar or [ext, flare], bare is not None])
    kept = STATE.get("roomy") or {}
    had = bpy.data.objects.get(room.NAME)
    if kept.get("key") == key and (not kept["made"] or had is not None):
        return (had, collar or ext > 0, kept["info"]) if kept["made"] else (outer, collar, kept["info"])
    if had is not None:
        ms._remove(had)
    say("Checking that every mother mold piece can pull off")
    base = outer
    if ext > 0 and not collar and any(ms.held_pieces(outer, specs, None, bare)):
        base = ms.make_pour_extension(outer, ext, flare)  # the collar follows the skin's own opening
    try:
        o, info = room.clear(base, specs, progress=say, finest=finest, bare=bare)
        made = o is not base
    finally:
        if base is not outer:
            ms._remove(base)
    STATE["roomy"] = {"key": key, "made": made, "info": info}
    return (o, collar or ext > 0, info) if made else (outer, collar, info)


def _room_done(outer, specs, bare=None, say=None):
    """What the build does about these pieces when one hooks (room.clear), for
    the advice and the Cuts tab. It is the build's own step, kept for it."""
    s = load_settings()
    return _with_room(outer, specs, dict(s, piece_room=True), bare=bare, say=say)[2]


EDGE_CATCH_MM2 = 60.0  # judgment: less of the rubber edge than this in a piece's way isn't worth a word


def _edge_catches(skin_only, outer, specs, draft_deg):
    """The pieces, counted from 1, that the way they pull off would catch on the
    edges of a two-piece skin more than on the skin itself."""
    tol, faces = math.sin(math.radians(float(draft_deg))), []
    for o in (skin_only, outer):
        faces.append(ms._tri_data(*ms._world_tris(o)))

    def caught(cen, nrm, area, cells, pull):
        inside = np.zeros(len(cen), bool)
        for hs in cells:
            m = np.ones(len(cen), bool)
            for pt, n in hs:
                m &= (cen - np.array(pt, float)) @ np.array(n, float) > 0
            inside |= m
        return float(area[inside & (nrm @ pull < -tol)].sum())
    out = []
    for k, sp_ in enumerate(specs, 1):
        pull = np.array(sp_.get("pull") or (0, 0, 0), float)
        if np.linalg.norm(pull) < 1e-6:
            continue
        a, b = (caught(*f, sp_.get("cells") or [sp_.get("hs") or []], pull / np.linalg.norm(pull)) for f in faces)
        if b - a > EDGE_CATCH_MM2:
            out.append(k)
    return out


def _two_info(latex, P, parts, extra_mm3, line=None):
    """The two-piece skin in numbers, with the rubber to brush, both edges included."""
    out, c, data = seams.info(P, parts, round(extra_mm3)), _skin(latex), _advisor_data()
    out["line"] = line
    if c.get("material") in advisor.BRUSHED:
        cen, nrm, area = ms._tri_data(*ms._world_tris(latex))
        base = (nrm[:, 2] < -0.98) & (cen[:, 2] < float(cen[:, 2].min()) + 0.01 * latex.dimensions.z + 0.2)
        m = {"skin_mm2": float(area[~base].sum()), "size": float(max(latex.dimensions)), "dims": list(latex.dimensions)}
        out["amount"] = advisor.planned_amount(c["material"], m, data, c["thickness_mm"], extra_mm3)
        plain = advisor.planned_amount(c["material"], m, data, c["thickness_mm"])
        out["edges"] = {k: round(out["amount"][k] - plain[k], 3) for k in ("l", "kg")}
        out["material"], out["waste_pct"] = data["materials"][c["material"]]["name"], data["limits"]["waste_pct"]["value"]
    return out


def _two_made(latex, two, settings, quick=False):
    """The flange's parts, the two halves of the skin and the numbers: (plan, parts, halves, info)."""
    P = _two_plan(latex, two, settings)
    parts = seams.build(latex, P, progress)
    halves, extra = seams.skins(latex, P, _spouts(latex), progress)
    info = _two_info(latex, P, parts, extra, _line(latex, two, settings))
    STATE["two_seen"] = {"key": _two_key(latex, two, settings), "info": info}
    return P, parts, halves, info


def job_second_seam(two):
    """Where a second seam (or a third, on the other side) would do the most: its cut, and what it frees."""
    latex, s = _latex(), load_settings()
    if _skin(latex)["model"] != skin.ORIGINAL:
        raise RuntimeError("The seams are worked out on the original. Set the loaded model to Original first.")
    taken = {int(q["side"]) for q in seams.more(two)}
    gaps = _gaps_of(latex)
    progress("Looking for the best place for a second seam")
    got = seams.suggest(latex, two, gaps, float(s.get("draft_deg", 2.0)), None, [k for k in (1, -1) if k not in taken], works=_seams_work(latex, s))
    if got is None:
        raise RuntimeError("There is no room for another seam. Each side of the parting cut takes one, well away from its ends.")
    if got.get("no_flange"):
        raise RuntimeError(f"No further seam was found whose flange could be taken off. Of the best one: {got['no_flange']} Another parting cut may leave room for one.")
    return dict(got, gaps=len(gaps))


def _two_seen(latex, two, settings):
    """The numbers of a two-piece skin for the build sheet, worked out if the screen hasn't."""
    seen = STATE.get("two_seen") or {}
    if seen.get("key") != _two_key(latex, two, settings):
        _, parts, halves, _ = _two_made(latex, two, settings)
        for q in parts + halves:
            ms._remove(q["obj"])
    return STATE["two_seen"]["info"]


def _two_rows(parts):
    """The flange's parts as a build keeps them: points where they stand, and A, from there to how they print."""
    out = []
    for q in parts:
        co, tris = ms._world_tris(q["obj"])
        A = _m4(flange.lay_down(q)) if q["down"] is not None else None
        if A is not None:
            A[2, 3] = -float(_xf(A, co)[:, 2].min())
        out.append({"name": q["name"], "co": co, "tris": tris, "A": A, "pull": q["pull"], "kind": q["kind"], "label": q["label"]})
    return out


def _two_files(rows, folder, mark=FLANGE_FILES):
    """Save the flange's parts (or the shims) as they print, one STL each. Returns the file names."""
    for f in os.listdir(folder):
        if mark in f and f.lower().endswith((".stl", ".3mf")):
            os.remove(os.path.join(folder, f))
    files = []
    for r in rows:
        if r["A"] is not None:
            files.append(f"{STATE['name']} - {r['label'].lower()}.stl")
            ms._write_stl(os.path.join(folder, files[-1]), _xf(r["A"], r["co"]), r["tris"])
    return files


def _two_open(parts):
    return [q["label"] for q in parts if ms.mend_closed(q["obj"])]


def job_two_preview(two):
    """The flange, both halves of the skin and the skin with its edges, to look at before building."""
    latex, s, t0 = _latex(), load_settings(), time.time()
    P, parts, halves, info = _two_made(latex, two, s)
    outer, _, _ = _two_outer(latex, two, s, P)
    STATE["two_rev"] = STATE.get("two_rev", 0) + 1
    prev = []
    for r in _two_rows(parts + halves):
        ms._write_stl(os.path.join(PREVIEW_DIR, r["name"] + ".stl"), r["co"], r["tris"])
        prev.append({"name": r["name"], "label": r["label"], "kind": r["kind"], "pull": r["pull"], "url": f"/api/preview/{r['name']}.stl?t={STATE['two_rev']}"})
    vol, big = _printer(s), []
    for q in parts:
        flat = ms._world_tris(q["obj"])[0] @ flange.lay_down(q).T
        if not sp.fits((*sp._footprint(flat[::max(1, len(flat) // 20000)], vol=vol), float(np.ptp(flat[:, 2]))), vol)[0]:
            big.append(q["label"])
    for q in parts + halves:
        ms._remove(q["obj"])
    return dict(info, previews=prev, too_big=big, dims=[round(float(x), 1) for x in np.ptp(ms._world_tris(outer)[0], axis=0)],
                seconds=round(time.time() - t0, 1))


def job_two_save(two, open_folder=False):
    """The flange on its own: an STL for each part and a 3MF set out on plates, to print before the shell."""
    latex, s = _latex(), load_settings()
    P, parts, halves, info = _two_made(latex, two, s)
    bad, rows = _two_open(parts), _two_rows(parts)
    for q in parts + halves:
        ms._remove(q["obj"])
    folder = STATE["folder"]
    files = _two_files(rows, folder)
    main = [(r["label"], _xf(r["A"], r["co"]), r["tris"], None) for r in rows]
    name, named = _plates_3mf(main, folder, f"{STATE['name']}{FLANGE_FILES}.3mf", _printer(s))
    _keep_print_parts(folder, main, FLANGE_PARTS)
    if open_folder:
        _show_in_folder(os.path.join(folder, name))
    return {"files": [name] + files, "folder": folder, "plates": len(named), "open_parts": bad, "info": info}


# ------------------------------------------------------------ hand-laid mother molds
# The shell laid up by hand over the skin, and the printed shims to lay it
# against (see handlaid.py). The shims' files all have " - shim" in their name,
# so a shell build leaves them alone.
SHIM_FILES = " - shim"
SHIM_PARTS = "shim parts"  # the last shims saved, kept for Send shims to printers


def _hand_inputs(latex, hand, settings):
    """Everything a hand-laid mother mold depends on, to compare later."""
    two, cards = hand.get("two_piece") or None, _flap_cards(latex, hand.get("seam_cards"))
    keys = ("bed_mm", "bed_d_mm", "bed_h_mm", "piece_room") + (SEAM_KEYS if cards else ()) + (FLANGE_KEYS if two else ())
    lim = handlaid.LIMITS + ((TWO_LIMITS,) if two else ()) + ("box_gap",)
    return json.loads(json.dumps({
        "model": _shape_key(latex), "skin": _skin(latex), "spouts": _spouts(latex), "mother": hand.get("mother"),
        "cuts": handlaid.check(hand, _advisor_data())["pieces"], "seam_cards": cards, "two_piece": two and {"point": two["point"], "normal": two["normal"], **(dict({"line": "shape"}, **({"keep_off": _keep_key()} if STATE.get("keep_off") else {})) if _follows(two) else {}), **({"more": seams.more(two)} if seams.more(two) else {})},
        "settings": {k: settings.get(k) for k in keys}, "limits": {k: v["value"] for k, v in _advisor_data()["limits"].items() if k.startswith(lim)}}))


def _hand_round(latex, two, cards, settings, P=None):
    """What a hand-laid mother mold goes over: the skin itself, with its flaps
    and rubber edges, without the clearance a printed shell needs. Returns
    {"outer", "spouts", "clear", "two", "plan"}: two is what handlaid.plan takes,
    plan the flange's. P: the flange as planned on the full model, for a lighter
    copy of it. The caller removes the objects (_hand_drop)."""
    c, M, f = _skin(latex), latex.matrix_world, latex.matrix_world.median_scale
    sps, planned = [dict(x, top=list(M @ Vector(x["top"])), d=float(x["d"]) * f) for x in _spouts(latex)], c["model"] == skin.ORIGINAL
    t = float(c["thickness_mm"]) if planned else 0.0
    if not planned:
        outer = moldbox._copy(latex, "ms_look_skin")
    else:
        progress("Working out the skin")
        outer, _ = skin.make(latex, t, sps, "ms_look_skin")
        sps = skin.grow_spouts(sps, t)
    out = {"spouts": sps, "clear": float(c["clearance_mm"]) if planned else 0.0, "two": None, "plan": None}

    def instead(o):
        ms._remove(outer)
        return o
    if two:
        P = P or _two_plan(latex, two, settings, look=False)
        plates = []
        for q in flange.build(latex, dict(P, notes=[]), progress):  # the first seam's: those of the others are off by then
            if q["kind"] == "flange":
                q["obj"].name = "ms_look_plate"
                plates.append(q["obj"])
            else:
                ms._remove(q["obj"])
        bare = lambda S: dict(S, c=0.0, L=dict(S["L"], flange_squeeze_mm=0.0))  # noqa: E731  laid right on the rubber: nothing to squeeze
        outer = instead(seams.join(outer, dict(bare(P), more=[bare(S) for S in P.get("more") or []]), "ms_look_edges"))
        out.update(plan=P, two={"point": list(P["point"]), "normal": list(P["normal"]), "plates": plates, "pieces": 2 + len(P.get("more") or [])})
    cards = _flap_cards(latex, cards)
    if cards:
        progress("Adding the seam cards' flaps to the skin")
        made = [card for card, _, _ in _seam_cards(_cards_now(latex, cards), latex=latex, settings=settings)]
        try:
            outer = instead(flap.join(outer, latex, made, t, _flap_relief(), "ms_look_flapped"))
        finally:
            for card in made:
                ms._remove(card)
    return dict(out, outer=outer)


def _hand_drop(R):
    for o in [R["outer"]] + (R["two"]["plates"] if R["two"] else []):
        ms._remove(o)


def _hand_plan(R, mother, pieces, settings):
    """handlaid.plan, and once more with the undercuts filled when a piece would
    lock behind the model (room.py). R's skin is then the filled one."""
    plan = lambda q, **k: handlaid.plan(R["outer"], {"mother": mother, "pieces": q}, _advisor_data(), R["spouts"], _printer(settings), R["clear"], R["two"], progress, **k)  # noqa: E731
    P = plan(pieces)
    if handlaid.ready(P) or not settings.get("piece_room", True):
        return P
    was, best, fills, filled = R["outer"], P, [], {}
    R["outer"] = moldbox._copy(was, "ms_look_unfilled")
    for turn in range(room.TURNS):  # what is still left is filled a step wider, only round there and on a finer grid
        last = best if not fills else Q
        spots = [np.asarray(last["marks"].get(k, []), float).reshape(-1, 3, 3).mean(1).tolist() for k in range(len(last["specs"]))] if turn else None
        fills.append({"wide": turn > 0, "spots": spots, "pieces": [dict(q, pull=[float(x) for x in p["pull"]], catch=p["catch"]) for q, p in zip(last["specs"], last["pieces"])]})
        info = _hand_room(R, {"fill": fills[-1:]})
        if not info:
            fills.pop()
            break
        for q in info:
            had = filled.get(q["piece"])
            filled[q["piece"]] = dict(had or q, fill_mm3=q["fill_mm3"] + (had["fill_mm3"] if had else 0))
        turned = [dict(q, pull=f["pull"]) for q, f in zip(pieces, fills[-1]["pieces"])]
        Q = plan(turned, only_off=True)
        if handlaid.ready(Q):
            break
    if not fills or not handlaid.ready(Q) and len(handlaid.faults(Q)) >= len(handlaid.faults(P)):
        ms._remove(R["outer"])
        R["outer"] = was
        return P
    ms._remove(was)
    return dict(plan(turned), fill=fills, filled=[filled[k] for k in sorted(filled)])


def _hand_room(R, P):
    """Fill what the pieces of a hand-laid mother mold would lock behind, on R's skin: what was done."""
    out = []
    for f in P.get("fill") or []:
        held = [q["catch"] and {"depth_mm": max(1, round(q["catch"]["mm"])), "area_mm2": round(100 * q["catch"]["cm2"]), "at": q["catch"]["at"]} for q in f["pieces"]]
        o, info = room.join(R["outer"], f["pieces"], 0.0, progress, "ms_look_filled", held=held, wide=f["wide"], spots=f["spots"])
        if o is R["outer"]:
            return out
        ms._remove(R["outer"])
        R["outer"] = o
        out += info
    return out


def _hand_made(latex, hand, settings):
    """The shims, the shell's pieces and the numbers: (shims, looks, info)."""
    if _open_edge_count(latex):
        raise RuntimeError("The model has holes in its surface, so the mother mold cannot be worked out. Press Repair mesh on the Scan tab.")
    R = _hand_round(latex, hand.get("two_piece"), hand.get("seam_cards"), settings)
    try:
        with ms.bending(R["plan"] and R["plan"].get("bend")):
            P = _hand_plan(R, hand.get("mother"), hand.get("pieces"), settings)
            shims, looks, rep = handlaid.build(R["outer"], P, R["two"]["plates"] if R["two"] else (), progress)
    finally:
        _hand_drop(R)
    info = dict(handlaid.info(P, rep), open_parts=rep["open_parts"], printed=_printed_size([ms._world_tris(q["obj"]) for q in shims]))
    STATE.setdefault("hand_seen", {})[info["mother"]] = {"inputs": _hand_inputs(latex, hand, settings), "info": info}
    return shims, looks, info


def job_hand_preview(hand):
    """A hand-laid mother mold and its shims, to look at before anything is printed."""
    latex, s, t0 = _latex(), load_settings(), time.time()
    shims, looks, info = _hand_made(latex, hand, s)
    STATE["hand_rev"] = STATE.get("hand_rev", 0) + 1
    out = dict(info, previews=_box_previews(shims, looks, STATE["hand_rev"]), seconds=round(time.time() - t0, 1))
    for q in shims + looks:
        ms._remove(q["obj"])
    return out


def job_hand_save(hand, open_folder=False):
    """The shims: an STL for each and a 3MF set out on plates. Never for a mother mold with a piece that catches."""
    latex, s = _latex(), load_settings()
    shims, looks, info = _hand_made(latex, hand, s)
    try:
        if not info["ready"]:
            raise RuntimeError("Not ready. " + " ".join(info["stop"]))
        if not shims:
            raise RuntimeError("This mother mold is in one piece, so it needs no shims.")
        rows = _two_rows(shims)
    finally:
        for q in shims + looks:
            ms._remove(q["obj"])
    folder = STATE["folder"]
    files = _two_files(rows, folder, SHIM_FILES)
    main = [(r["label"], _xf(r["A"], r["co"]), r["tris"], None) for r in rows]
    name, plates = _plates_3mf(main, folder, f"{STATE['name']}{SHIM_FILES}s.3mf", _printer(s))
    _keep_print_parts(folder, main, SHIM_PARTS)
    _built_keep("hand", _hand_inputs(latex, hand, s), {"folder": folder, "pieces": len(rows), "plates": plates, "split_pieces": [], "order": [], "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                                       "scan_dims": [round(x, 1) for x in latex.dimensions]}, [r["label"] for r in rows], hand=info, printed=info["printed"])
    if open_folder:
        _show_in_folder(os.path.join(folder, name))
    return {"files": [name] + files, "folder": folder, "plates": len(plates), "open_parts": [q for q in info["open_parts"] if q.startswith("Shim")], "info": info}


def job_send_shims(settings):
    """Send shims to printers: the shims saved last, sent the way a shell is."""
    parts = _print_parts(STATE["folder"], SHIM_PARTS)
    if not parts:
        raise RuntimeError("Save the shims first, then send them.")
    return _send_plates(parts, settings, "shims", "Set the plate to the printer's under Settings and save the shims again.")


def _plates_3mf(main, folder, name, vol):
    """Parts as they print, set out on as many plates as they take, in one file: (its name, the plates)."""
    W, D, H = vol
    got, named = {m[0]: m for m in main}, []
    for pl in ms.plan_plates([(m[0], m[1]) for m in main], W, D, H):
        named.append([(it["name"], got[it["name"]][1] @ ms._turn_z(it["turn"]).T + np.array(it["off"]), got[it["name"]][2]) for it in pl])
    if len(named) > 1:
        ms.write_bambu_project(os.path.join(folder, name), named, W, D)
    else:
        ms.write_3mf(os.path.join(folder, name), named[0], W, arrange=False, keep=True)
    return name, named


def job_send_flange(settings):
    """Send flange to printers: the flange saved last, sent the way a shell is."""
    folder = STATE["folder"]
    parts = _print_parts(folder, FLANGE_PARTS) if folder else None
    if not parts:
        raise RuntimeError("Save the flange first, then send it.")
    return _send_plates(parts, settings, "flange", "Set the plate to the printer's under Settings and save the flange again.")


def _measure_box(latex, cuts, settings, frame=None, insert=None, two=None, cards=None):
    """The box and its channels as the build will make them, without building."""
    p = dict(ms.DEFAULTS)
    p.update(wall_mm=settings["wall_mm"], hole_d_mm=settings["hole_d_mm"], holes_per_corner=int(settings["holes_per_corner"]),
             hole_edge_mm=settings["hole_edge_mm"], channel_pairs=bool(settings.get("channel_pairs")),
             pair_gap_mm=float(settings.get("pair_gap_mm", 10)), bottom_trim_mm=settings["bottom_trim_mm"],
             pour_extend_mm=settings["pour_extend_mm"], pour_flare_deg=settings["pour_flare_deg"], insert=insert)
    planes = [(Vector(c["point"]), Vector(c["normal"]).normalized(), None) for c in cuts]
    report = {"skipped_channels": 0}
    outer, _ = _outer(latex)
    if two:
        outer = _two_outer(latex, two, settings)[0]
        p["pour_extend_mm"] = 0.0  # already on it
    outer, collar = _with_flaps(latex, outer, cards, settings, bool(two))
    if collar:
        p["pour_extend_mm"] = 0.0
    ctx = ms._shell_setup(outer, p, planes, [(c["point"], c["normal"], c.get("scope") or []) for c in cuts], frame, report)
    for k in ("holes", "locks"):
        if ctx.get(k):
            ms._remove(ctx[k])
    if ctx["work"] is not outer:
        ms._remove(ctx["work"])
    report["box_frame"] = list(ctx["box"])
    report["frame_R"] = [list(r) for r in ctx["R"]]
    return report


def _bent_job(fn):
    """A job about the shell of a two-piece skin, with its parting line as it is chosen."""
    @functools.wraps(fn)
    def run(*args, **kw):
        two = inspect.signature(fn).bind(*args, **kw).arguments.get("two")
        with ms.bending(_bend(_latex(), two, load_settings()) if two else None):
            return fn(*args, **kw)
    return run


@_bent_job
def job_box(cuts, settings, frame=None, two=None, cards=None):
    """How much bigger the box gets so its bungee channels stay clear of the
    latex, for the view, the printer fit and the insert before a build. tight:
    a corner lacks the room, so moving a cut can change the answer."""
    check_settings(settings)
    cards = _flap_cards(_latex(), cards)
    report = _measure_box(_latex(), cuts, settings, frame, two=two, cards=cards)
    out = {"grown_mm": report.get("box_grown_mm", 0), "tight": bool(report.get("corners_tight"))}
    if two or cards:  # its edges and flaps make the box bigger on some sides only, so the whole box
        out["box"] = [round(float(v), 3) for v in report["box_frame"]]
    return out


@_bent_job
def job_insert_only(spec_in, cuts, settings, frame=None, two=None, cards=None):
    """Just the holder and the cup, without building the shell."""
    latex = _latex()
    check_settings(settings)
    spec = ins.spec_from(spec_in)
    ins.check(spec)
    t0 = time.time()
    progress("Measuring the box")
    report = _measure_box(latex, cuts, settings, frame, spec, two, cards)
    folder = STATE["folder"]
    for f in ("holder.stl", "holder.3mf", "insert_cup.stl", "insert_cup.3mf"):
        if os.path.isfile(os.path.join(folder, f)):
            os.remove(os.path.join(folder, f))
    holder, info, _ = _insert_parts(spec, report, folder, settings["bed_mm"], latex, _skin_mm(latex), _with_flaps(latex, _two_outer(latex, two, settings)[0] if two else _outer(latex)[0], cards, settings, bool(two))[0] if two or _flap_cards(latex, cards) else None)
    ms._remove(holder)
    progress("Done")
    files = [{"name": f, "size": os.path.getsize(os.path.join(folder, f))}
             for f in ("holder.3mf", "holder.stl", "insert_cup.3mf", "insert_cup.stl")]
    return {"insert": info, "files": files, "folder": folder, "seconds": round(time.time() - t0),
            "holder_url": f"/api/preview/HOLDER.stl?t={int(time.time())}"}


def _shell_kw(settings, spouts, two, insert):
    """The settings as build_shell takes them. A build and the preview of its
    pieces both use this. What the shell is carved round is put together twice,
    though: in job_build, and in pieces.py (_brushed) for the preview. Room added
    to one of them belongs in the other too, as _with_flaps is."""
    return dict(
        shell_style="CONTOUR" if str(settings.get("shell_style", "BOX")).upper() == "CONTOUR" else "BOX", spouts=spouts,
        contour_mm=float(settings["contour_mm"]), strip_w_mm=float(settings["strip_w_mm"]),
        strip_t_mm=float(settings["strip_t_mm"]), notch_gap_mm=float(settings["notch_gap_mm"]),
        foot_mm=float(settings["foot_mm"]), bump_r_mm=float(settings["bump_r_mm"]),
        stand_h_mm=float(settings.get("stand_h_mm", ms.DEFAULTS["stand_h_mm"])),
        stand_wall_mm=float(settings.get("stand_wall_mm", ms.DEFAULTS["stand_wall_mm"])),
        stand_lift_mm=float(settings.get("stand_lift_mm", ms.DEFAULTS["stand_lift_mm"])),
        wall_mm=settings["wall_mm"], hole_d_mm=settings["hole_d_mm"],
        holes_per_corner=int(settings["holes_per_corner"]), hole_edge_mm=settings["hole_edge_mm"],
        channel_pairs=bool(settings.get("channel_pairs")), pair_gap_mm=float(settings.get("pair_gap_mm", 10)),
        test_slice_mm=settings["test_slice_mm"], test_slice_style=settings["test_slice_style"],
        test_slice_at=settings["test_slice_at"], bottom_trim_mm=settings["bottom_trim_mm"],
        test_slice_band=float(settings.get("test_slice_band", 3.0)),
        test_slice_whole=bool(settings.get("test_slice_whole", True)),
        pour_extend_mm=0.0 if two else settings["pour_extend_mm"], pour_flare_deg=settings["pour_flare_deg"],
        insert=ins.spec_from(insert) if insert else None)


def job_build(cuts, settings, pieces=None, frame=None, slices_only=False, insert=None, seam_cards=None, two_piece=None):
    """_build, with the parting line of a two-piece skin as it is chosen."""
    with ms.bending(_bend(_latex(), two_piece, settings) if two_piece else None):
        return _build(cuts, settings, pieces, frame, slices_only, insert, seam_cards, two_piece)


def _build(cuts, settings, pieces=None, frame=None, slices_only=False, insert=None, seam_cards=None, two_piece=None):
    """Build the shell and its test slices, or with slices_only, just the slices."""
    piece_specs = [dict(x) for x in (pieces or [])]
    latex = bpy.data.objects.get(STATE["latex"] or "")
    if latex is None:
        raise RuntimeError("Load a scan first.")
    check_settings(settings)
    holes = _open_edge_count(latex)
    if holes:
        raise RuntimeError(f"The scan has holes in its surface ({holes} open edges), so the shell cannot be carved "
                           "around it properly. Press Repair mesh on the Scan tab, then build again.")
    for o in [o for o in bpy.data.objects if o.name.upper().startswith(ms.CUT_PREFIX)]:
        ms._remove(o)
    cut_list = [(c["point"], c["normal"], c.get("scope") or []) for c in cuts]
    inputs = _shell_inputs(latex, {"cuts": cuts, "pieces": pieces, "frame": frame, "insert": insert, "seam_cards": seam_cards, "two_piece": two_piece}, settings)

    # everything the shell is built round: the scan of a finished skin, or the skin planned over an original
    outer, spouts = _outer(latex)
    skin_plan = _skin(latex)
    skin_only = outer
    two = None
    if two_piece:
        if not any(not c[2] and _same_plane(c, two_piece) for c in cut_list):
            raise RuntimeError("The two halves of the skin part along a cut that is not there any more, or that does not run right through. Pick the parting cut again on the Mold tab.")
        for q in seams.more(two_piece):
            if not any(_same_plane(c, q) for c in cut_list):
                raise RuntimeError("One of the skin's seams runs along a cut that is not there any more. Pick the seams again on the Mold tab.")
        outer, spouts, two = _two_outer(latex, two_piece, settings)
    plain = outer
    outer, collar = _with_flaps(latex, outer, seam_cards, settings, bool(two))
    flaps = outer is not plain
    # the shell itself goes round what a rigid piece would hook behind; a test slice still tries the skin's own fit
    round_, round_collar, roomy = (outer, collar, []) if slices_only else _with_room(outer, piece_specs, settings, collar, bare=skin_only if two else None)

    # report progress from inside the build
    steps = {"n": 0}
    real_bool = ms._apply_booleans

    n_pieces = len(pieces) if pieces else 0
    contour = str(settings.get("shell_style", "BOX")).upper() == "CONTOUR"
    carving = "Carving out the latex" if contour else "Carving the cavity and bungee channels"

    def counted(target, cutters, op="DIFFERENCE"):
        steps["n"] += 1
        if slices_only:
            if steps.get("planes", 0) > 1:
                progress(f"Cutting the test slices, part {steps['plane']} of {steps['planes']}")
            else:
                progress("Cutting the test slices")
            return real_bool(target, cutters, op)
        label = carving if steps["n"] == 1 else \
            "Cutting the test slices" if steps.get("slices") else \
            f"Cutting piece {steps['piece']} of {n_pieces}" if steps.get("piece") else \
            "Splitting the pieces" if any(c.name.startswith("ms_tmp_half") for c in cutters) else \
            "Cutting the test slices"
        progress(label)
        return real_bool(target, cutters, op)

    def on_piece(k, n):
        steps["piece"] = k
        steps["of"] = n
        if k and not slices_only and not steps.get("slices"):
            progress(f"Cutting piece {k} of {n}")

    def on_carve():
        steps["n"] += 1
        progress(carving)

    def on_plane(g, n):
        steps["plane"], steps["planes"] = g, n

    ms._apply_booleans = counted
    ms.on_piece = on_piece
    ms.on_carve = on_carve
    ms.on_plane = on_plane
    t0 = time.time()
    try:
        progress("Shaping the shell around the latex, with its strips and cord notches" if contour and not slices_only else "Building the box")
        kw = _shell_kw(settings, spouts, collar, None if slices_only else insert)
        if slices_only:
            pieces, report = ms.build_test_slices(outer, units="MM", explode_mm=0, cuts=cut_list, pieces=pieces, frame=frame, **kw)
            if not pieces:
                raise RuntimeError("None of the slices reached the shell. Check the cuts and try again.")
        else:
            pieces, report = ms.build_shell(round_, auto_cut=False, units="MM", explode_mm=0, cuts=cut_list, pieces=pieces, frame=frame,
                                            test_slices=False, **dict(kw, pour_extend_mm=0.0 if round_collar else kw["pour_extend_mm"]))
            # test slices are a contour skin round the latex whatever the shell style, as with Test slices only
            if pieces and (piece_specs or kw["test_slice_whole"]):
                steps["slices"] = True
                progress("Cutting the test slices")
                ms.build_test_slices(outer, units="MM", explode_mm=0, cuts=cut_list, pieces=piece_specs, frame=frame,
                                     clear=False, **dict(kw, insert=None))
    finally:
        ms._apply_booleans = real_bool
        ms.on_piece = None
        ms.on_carve = None
        ms.on_plane = None
    # a piece too big for the printer is cut into parts that fit, pegged together
    split_pieces = []
    if not slices_only and settings.get("split_big_pieces", True):
        vol = _printer(settings)
        for o in list(ms._pieces()):
            got = sp.for_printer(o, vol, settings, progress, lambda: progress(f"Splitting {o.name.replace('SHELL_', 'piece ')} to fit your printer"))  # noqa: B023
            if got is None:
                continue
            parts, rep = got
            # plain copies: values still tied to the piece would crash once it's removed
            props = {k: (o[k].to_list() if hasattr(o[k], "to_list") else o[k].to_dict() if hasattr(o[k], "to_dict") else o[k])
                     for k in o.keys()}
            base = o.name
            ms._remove(o)
            for k, q in enumerate(parts):
                q.name = q.data.name = base + part_letters(k)
                for kk, vv in props.items():
                    q[kk] = vv
            split_pieces.append({"piece": base, "parts": len(parts), "pegs": rep.get("pegs", 0), "nudged_mm": rep.get("nudged_mm", 0)})
        if split_pieces:
            pieces = ms._pieces()
    # every piece should come out closed; say so if one didn't, before anyone prints it
    # (small flaws a cut left are mended first)
    open_pieces = [o.name for o in ms._pieces() + ms._pieces(tests=True) if ms.mend_closed(o)]

    progress("Saving files")
    folder = STATE["folder"]
    holder = insert_info = None
    for f in os.listdir(folder):
        if _shell_file(f):
            os.remove(os.path.join(folder, f))
    paths = ms.export_pieces(folder, units="MM", latex_obj=None, bed_mm=settings["bed_mm"])
    extras, seam_files = [], []
    if kw.get("insert"):
        holder, insert_info, extras = _insert_parts(kw["insert"], report, folder, settings["bed_mm"], latex, _skin_mm(latex), outer if two or flaps else None)
    if seam_cards and not slices_only:
        progress("Making the seam cards")
        got, seam_files = _seam_parts(seam_cards, folder, settings)
        extras += got
    flap_info = None
    if flaps:
        grew = np.ptp(ms._world_tris(outer)[0], axis=0) - np.ptp(ms._world_tris(plain)[0], axis=0)
        caught = _edge_catches(plain, outer, piece_specs, settings.get("draft_deg", 2.0))
        flap_info = {"cards": len(seam_cards), "skin_mm": _skin_mm(latex), "relief_mm": _flap_relief(), "bigger_mm": [round(float(x), 1) for x in grew], "caught": caught}
    two_info, two_files, two_bad = None, [], []
    if two and not slices_only:
        _, fparts, fhalves, two_info = _two_made(latex, two_piece, settings)
        two_bad = _two_open(fparts)
        made = {q["piece"] for q in roomy}  # a hollow was left there, and the room's own words say so
        held = [(k, h) for k, h in enumerate(ms.held_pieces(plain, piece_specs, None, skin_only), 1) if h and h["behind"] != "model" and k not in made]
        if held:
            many = len(held) > 1
            two_info = dict(two_info, notes=two_info["notes"] + [
                f"Shell piece{'s' if many else ''} {', '.join(str(k) for k, _ in held)} would hook up to {max(h['depth_mm'] for _, h in held)} mm behind {ms.behind([h for _, h in held])} the way {'they pull' if many else 'it pulls'} off. "
                f"Pull {'them' if many else 'it'} straight away from the parting cut, or change that cut, and build again."])
        rows = _two_rows(fparts + fhalves)
        for q in fparts + fhalves:
            ms._remove(q["obj"])
        two_files = _two_files(rows, folder)
        for r in rows:
            ms._write_stl(os.path.join(PREVIEW_DIR, r["name"] + ".stl"), r["co"], r["tris"])
        extras += rows
    # a viewing copy with the latex in place
    mm = 1.0
    angle = pieces[0].get("box_angle", 0.0) if pieces else 0.0
    if not slices_only:
        inside = [("Latex scan", latex)] if outer is latex else [("Original", latex), ("Planned skin", skin_only)]
        assembly = [(n,) + ms._mm_mesh(o, mm, angle) for n, o in inside] + \
                   [(o.name,) + ms._mm_mesh(o, mm, angle) for o in ms._pieces()]
        ms.write_3mf(os.path.join(folder, "preview_with_latex.3mf"), assembly, settings["bed_mm"])

    # every printed part set out on printer plates, as many as it takes; a file for each plate.
    # The shell, the insert holder and mold and the seam cards share plates; the
    # test slices get their own, since they're printed first.
    W, D, Hh = _printer(settings)
    main, tests = [], []  # (name, points as they print, tris, A: scan -> as they print)
    if not slices_only:
        Rb = _m4(ms._turn_z(-math.degrees(angle)))  # the box lined up with the plate, as _mm_mesh turns it
        for o in ms._pieces():
            co, tris = ms._world_tris(o)
            main.append((o.name, _xf(Rb, co), tris, Rb))
        for e in extras:
            if e["A"] is not None:
                main.append((e["name"], _xf(e["A"], e["co"]), e["tris"], e["A"]))
    for o in ms._pieces(tests=True):
        co, tris = ms._world_tris(o)
        B = ms.test_flat_basis(o)
        A = _m4(B.T)
        if np.linalg.det(B) < 0:
            tris = tris[:, ::-1]
        tests.append((o.name, _xf(A, co), tris, A))

    def lay_out(items, kind):
        if not items:
            return []
        got = {n: (co, tris, A) for n, co, tris, A in items}
        plan = ms.plan_plates([(n, co) for n, co, _, _ in items], W, D, Hh)
        out = []
        for k, pl in enumerate(plan, 1):
            named = []
            for it in pl:
                R = ms._turn_z(it["turn"])
                co, tris, A = got[it["name"]]
                placed = co @ R.T + np.array(it["off"])
                named.append((part_label(it["name"]), placed, tris))
                M = _m4(R, it["off"]) @ A
                it["matrix"] = [float(x) for x in M.reshape(-1)]  # scan coordinates to the plate, row by row
                it["label"] = part_label(it["name"])
            for e in extras:  # the poured silicone shows in its cup
                cup = next((it for it in pl if it["name"] == e.get("in")), None)
                if cup:
                    pl.append({"name": e["name"], "label": part_label(e["name"]), "ghost": True, "matrix": cup["matrix"]})
            if kind == "test":
                fname = "test_slices.3mf" if len(plan) == 1 else f"test slices {k}.3mf"
            else:
                fname = f"plate {k}.3mf" if len(plan) > 1 else "shell.3mf"  # one plate: shell.3mf is laid out the same way
            ms.write_3mf(os.path.join(folder, fname), named, W, arrange=False, keep=True)
            out.append({"items": pl, "file": fname, "kind": kind, "named": named})
        # every plate in one Bambu Studio project too (one plate: shell.3mf already is that)
        if len(out) > 1:
            ms.write_bambu_project(os.path.join(folder, "shell.3mf" if kind == "shell" else "test_slices.3mf"), [o["named"] for o in out], W, D)
        for o in out:
            del o["named"]
        return out

    plates = lay_out(main, "shell") + lay_out(tests, "test")
    plate_files = [p["file"] for p in plates]
    _keep_print_parts(folder, main)

    # previews for the browser, in scan coordinates
    for f in os.listdir(PREVIEW_DIR):
        if f.startswith(ms.PIECE_PREFIX):
            os.remove(os.path.join(PREVIEW_DIR, f))
    prev = []
    for e in extras:
        prev.append({"name": e["name"], "label": part_label(e["name"]), "kind": e["kind"], "test": False, "holder": e["kind"] == "holder",
                     "url": f"/api/preview/{e['name']}.stl?t={int(time.time())}", "pull": e["pull"], "order": 0, "piece_id": ""})
    if holder is not None:
        ms._remove(holder)
    for o in ms._pieces() + ms._pieces(tests=True):
        co, tris = ms._world_tris(o)
        ms._write_stl(os.path.join(PREVIEW_DIR, o.name + ".stl"), co, tris)
        test = o.name.endswith(ms.TEST_SUFFIX)
        prev.append({"name": o.name, "label": part_label(o.name), "kind": "test" if test else "piece", "test": test,
                     "url": f"/api/preview/{o.name}.stl?t={int(time.time())}", "pull": list(o.get("pull_direction", (0, 0, 0))),
                     "order": int(o.get("order", 0)), "piece_id": o.get("piece_id", "")})

    # box size in mm, along the box's own axes
    dims = report.get("box_mm") if slices_only else None
    if pieces and not slices_only:
        allco = np.vstack([ms._mm_mesh(o, mm, angle)[0] for o in pieces])
        dims = [round(float(x), 1) for x in allco.max(0) - allco.min(0)]
    files = sorted(
        ({"name": f, "size": os.path.getsize(os.path.join(folder, f))}
         for f in os.listdir(folder) if _shell_file(f)),
        key=lambda f: (not (f["name"].startswith("test_slices") or "_TEST" in f["name"]), f["name"]))
    if not insert_info:
        files = [f for f in files if not f["name"].startswith(("holder", "insert_cup"))]
    files += [{"name": f, "size": os.path.getsize(os.path.join(folder, f))} for f in seam_files + two_files]
    seconds = round(time.time() - t0)
    summary = {
        "name": STATE["name"], "folder": folder, "seconds": seconds,
        "pieces": len(pieces), "channels": report.get("channels", 0),
        "skipped_channels": report.get("skipped_channels", 0),
        "moved_channels": report.get("moved_channels", 0), "channel_moved_mm": report.get("channel_moved_mm", 0),
        "box_grown_mm": report.get("box_grown_mm", 0),
        "loose_bits_removed": report.get("loose_bits_removed", 0),
        "bits_joined": report.get("bits_joined", 0), "bits_own_piece": report.get("bits_own_piece", 0),
        "shell_style": "CONTOUR" if contour else "BOX",
        "notches": report.get("notches", 0), "bumps": report.get("bumps", 0),
        "stand_mm": report.get("stand_mm"), "stand_note": report.get("stand_note"),
        "split_pieces": split_pieces,
        "plates": plates, "plate_bed": list(_printer(settings)),
        "box_mm": dims, "fits_plate": bool(dims and (sp.fits(dims, _printer(settings))[0] or (not slices_only and pieces and all(
            sp.fits([float(x) for x in np.ptp(ms._mm_mesh(o, mm, angle)[0], axis=0)], _printer(settings))[0] for o in pieces)))),
        "files": files, "previews": prev,
        "order": [] if slices_only else [{"name": o.name, "order": int(o.get("order", 0))} for o in pieces],
        "slices_only": slices_only, "slice_mm": settings["test_slice_mm"],
        "slices": [{"name": o.name, "through": o.get("slice_through", "")} for o in ms._pieces(tests=True)],
        "open_pieces": open_pieces + two_bad,
        "insert": insert_info, "two_piece": two_info,
        "seam_cards": len(seam_files), "flap_room": flap_info, "room": roomy, "room_words": room.words(roomy),
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "scan_dims": [round(x, 1) for x in latex.dimensions],
        "skin": skin_plan if outer is not latex else None,
    }
    with open(os.path.join(folder, "info.json"), "w", encoding="utf-8") as f:
        json.dump({k: summary[k] for k in ("name", "folder", "pieces", "box_mm", "built_at", "scan_dims", "slices_only")}, f, indent=2)
    if not slices_only:
        _built_keep("shell", inputs, summary, [part_label(o.name) for o in pieces] + [part_label(o.name) for o in ms._pieces(tests=True)] +
                    (["Insert holder", "Insert mold"] if insert_info else []) + [part_label(p["name"]) for p in extras if p["name"].startswith(("SEAM_CARD_", "FLANGE_"))],
                    channels=summary["channels"], notches=summary["notches"], hole_d_mm=settings["hole_d_mm"], insert=insert_info, two_piece=two_info,
                    printed=dict(_printed_size([(co, t) for _, co, t, _ in main]), flange=any(n.startswith("FLANGE_") for n, _, _, _ in main)))
    progress("Done")
    return summary


def _same_plane(cut, two):
    """Whether a cut (point, normal, scope) lies in the parting plane."""
    n, m = Vector(cut[1]).normalized(), Vector(two["normal"]).normalized()
    return abs(n.dot(m)) > 0.99999 and abs((Vector(cut[0]) - Vector(two["point"])).dot(m)) < 0.05


# ------------------------------------------------------------ mold boxes
# A printed box to pour rubber in, round the original (see moldbox.py), or the
# box and dams of a plaster piece mold (plaster.py), which work alike. Its files
# all start with "mold box", so a box and a shell of the same scan don't
# clear each other away.
BOX_FILES = "mold box"
BOX_PARTS = "mold box parts"  # the last box built, kept for Send mold box to printers


BOXED = moldbox.METHODS + (plaster.METHOD,)  # the methods with a printed box


def _box_of(spec):
    """The tool that makes this method's box: they have the same check, plan, build and steps."""
    return plaster if (spec or {}).get("method") == plaster.METHOD else moldbox


def _box_plan(latex, spec, settings):
    if _box_of(spec) is plaster:
        return plaster.plan(latex, spec, _advisor_data(), settings, _spouts(latex), progress)
    return moldbox.plan(latex, spec, _advisor_data(), settings, _spouts(latex), _measured(latex), progress)


def _box_mix(pours_mm3, mat, waste_pct):
    return [{k: round(x, 4) for k, x in advisor.pour_mix(v, mat, waste_pct).items()} for v in pours_mm3]


def _box_pours(spec, pours_mm3, data):
    """What to mix for each pour of a box."""
    mat, waste = data["materials"][spec["method"]], data["limits"]["waste_pct"]["value"]
    return [plaster.mix(v, mat, waste) for v in pours_mm3] if _box_of(spec) is plaster else _box_mix(pours_mm3, mat, waste)


def _plaster_info(P, rep):
    """A plaster piece mold in numbers, for the screen and the build sheet."""
    data = _advisor_data()
    mat, pours, bad = data["materials"][plaster.METHOD], _box_pours(P["spec"], rep["pours_mm3"], data), plaster.faults(P, rep)
    return {"spec": P["spec"], "kind": "pieces", "suggest": "pieces", "fit": {}, "notes": rep["notes"], "material": mat["name"], "waste_pct": P["L"]["waste_pct"],
            "ready": plaster.ready(P, rep), "pour_air": [sum(a["mm3"] for a in q["air"]) for q in P["pours"]], "stop": bad + [plaster.fix(P)] * bool(bad), "pieces": rep["pieces"], "dams": rep["dams"], "fillers": list(rep["fillers"]), "filler_screws": sum(len(f.screws) for f in P["fillers"]), "filler_screw_mm": [P["L"]["box_wall_mm"], P["L"]["box_wall_mm"] + plaster.plasteroutside.SCREW_IN], "saved_kg": round(plaster.mix(rep["saved_mm3"], mat, P["L"]["waste_pct"])["kg"], 3),
            "lighter_kg": round(rep["saved_mm3"] / 1e6 * mat["facts"]["density_g_cc"]["value"], 3), "off": plaster.off_order(P, rep),
            "pours": pours, "pours_mm3": [round(v, 1) for v in rep["pours_mm3"]], "pour_pieces": [rep["numbers"][k] for k in P["pour"]], "pour_from": [q["from"] for q in P["pours"]],
            "pour_dams": [[d for d in rep["dams"] if rep["dam_of"][d] in q["dams"]] for q in P["pours"]],
            "box_mm": rep["box_mm"], "lift_kg": round(rep["lift_mm3"] / 1e6 * mat["facts"]["wet_density_g_cc"]["value"], 3), "screws": len(P["screws"]), "screw_mm": P["L"]["box_screw_mm"],
            "straps": P["straps"], "strap_mm": P["strap_mm"], "rods": P["rods_n"], "rod_mm": P["rod_mm"], "keys": rep["keys"], "key_mm": rep["key_mm"][-1] if rep["key_mm"] else None,
            "plug": any(r["kind"] == "pour" and not r.get("own") for r in P["rods"]), "steps_mix": (raw := plaster.steps(P, rep)), "steps": plaster.with_mix(raw, pours)}


def _box_info(P, rep=None):
    """The box in numbers, for the screen."""
    if _box_of(P["spec"]) is plaster:
        return _plaster_info(P, rep)
    data = _advisor_data()
    mat = data["materials"][P["spec"]["method"]]
    out = {"spec": P["spec"], "kind": P["kind"], "suggest": P["suggest"], "fit": P["fit"], "notes": (rep or P)["notes"], "pour": P.get("pour"), "material": mat["name"],
           "waste_pct": P["L"]["waste_pct"]}
    if rep is None:
        return out
    out.update(pours=_box_mix(rep["pours_mm3"], mat, P["L"]["waste_pct"]), pours_mm3=[round(v, 1) for v in rep["pours_mm3"]], box_mm=rep["box_mm"],
               lift_kg=round(advisor.pour_mix(rep["lift_mm3"], mat, 0)["kg"], 3), screws=len(P["screws"]), screw_mm=P["L"]["box_screw_mm"],
               straps=P["straps"], strap_mm=P["strap_mm"], rods=P["rods_n"], rod_mm=P["rod_mm"], keys=rep.get("keys"), key_mm=rep.get("key_mm"),
               vents=sum(1 for r in P["rods"] if r["kind"] == "vent"), plug=any(r["kind"] == "pour" and not r.get("own") for r in P["rods"]),
               cut=bool(P["guide"]), overhang_pct=P.get("overhang_pct"), steps=moldbox.steps(P, rep))
    return out


def _box_previews(parts, looks, stamp):
    out = []
    for q in parts + looks:
        co, tris = ms._world_tris(q["obj"])
        ms._write_stl(os.path.join(PREVIEW_DIR, q["name"] + ".stl"), co, tris)
        out.append({"name": q["name"], "label": q["label"], "kind": q["kind"], "test": False, "url": f"/api/preview/{q['name']}.stl?t={stamp}",
                    "pull": q["pull"], "order": q["order"], "piece_id": ""})
    return out


def _box_clear():
    for o in [o for o in bpy.data.objects if o.name.startswith(("BOX_", "RUBBER_", "PLASTER_", "DAM_", "FILLER_", "CATCH_", "AIR_", "ORIGINAL", "ms_tmp", "ms_look"))]:
        ms._remove(o)


def job_box_preview(spec):
    """The box, the rubber and the original as they would be built, to look at
    first. If this kind of box doesn't suit the model, what does and why."""
    latex, t0 = _latex(), time.time()
    _box_clear()
    try:
        P = _box_plan(latex, spec, load_settings())
        parts, looks, rep = _box_of(P["spec"]).build(latex, P, preview=True, progress=progress)
        STATE["box_rev"] = STATE.get("box_rev", 0) + 1
        out = dict(_box_info(P, rep), previews=_box_previews(parts, [q for q in looks if q["kind"] != "original"], STATE["box_rev"]))
        vol = _printer(load_settings())
        big = []
        for q in parts:
            co = ms._world_tris(q["obj"])[0] @ moldbox.lay_down(q).T
            if not sp.fits((*sp._footprint(co[::max(1, len(co) // 20000)], vol=vol), float(np.ptp(co[:, 2]))), vol)[0]:
                big.append(q["label"])
        out["too_big"] = big
        STATE["box_seen"] = {"inputs": _box_inputs(latex, spec, load_settings()), "info": out, "printed": _printed_size([ms._world_tris(q["obj"]) for q in parts])}  # what the screen shows, for the build sheet
    except moldbox.Unsuited as e:
        out = dict(_box_info(e.plan), unsuited=str(e))
    finally:
        _box_clear()
    out["seconds"] = round(time.time() - t0, 1)
    return out


def job_box_build(spec, settings):
    """Build the mold box: its parts as STLs and on printer plates."""
    latex, t0 = _latex(), time.time()
    check_settings(settings)
    P = _box_plan(latex, spec, settings)
    made = _box_of(P["spec"])
    if made is plaster and not plaster.ready(P):
        raise RuntimeError(" ".join(plaster.faults(P) + [plaster.fix(P)]))
    parts, looks, rep = made.build(latex, P, progress=progress)
    if made is plaster and not plaster.ready(P, rep):
        raise RuntimeError(" ".join(plaster.faults(P, rep) + [plaster.fix(P)]))
    vol = _printer(settings)
    split_pieces = []
    if settings.get("split_big_pieces", True):
        parts, split_pieces = moldbox.split_big(parts, vol, settings, progress, P["L"]["box_rim_mm"])
    open_pieces = [q["label"] for q in parts if ms.mend_closed(q["obj"])]
    progress("Saving files")
    folder, stamp = STATE["folder"], int(time.time())
    for f in os.listdir(folder):
        if f.startswith(BOX_FILES) and f.lower().endswith((".stl", ".3mf")):
            os.remove(os.path.join(folder, f))
    W, D, H = vol
    main = []
    for q in parts:
        co, tris = ms._world_tris(q["obj"])
        A = _m4(q.get("R") if q.get("R") is not None else moldbox.lay_down(q))
        flat = _xf(A, co)
        ms._write_stl(os.path.join(folder, f"{BOX_FILES} - {q['label'].lower()}.stl"), flat - np.array([0, 0, flat[:, 2].min()]), tris)
        main.append((q["name"], flat, tris, A, q["label"]))
    ms.write_3mf(os.path.join(folder, f"{BOX_FILES} - assembled.3mf"), [(q["label"],) + tuple(ms._world_tris(q["obj"])) for q in looks + [q for q in parts if q["kind"] != "dam"]], W)  # a dam stands where a piece goes later
    got = {m[0]: m for m in main}
    plan = ms.plan_plates([(m[0], m[1]) for m in main], W, D, H)
    plates, named = [], []
    for k, pl in enumerate(plan, 1):
        put = []
        for it in pl:
            _, co, tris, A, label = got[it["name"]]
            R = ms._turn_z(it["turn"])
            put.append((label, co @ R.T + np.array(it["off"]), tris))
            it["matrix"] = [float(x) for x in (_m4(R, it["off"]) @ A).reshape(-1)]
            it["label"] = label
        fname = f"{BOX_FILES}.3mf" if len(plan) == 1 else f"{BOX_FILES} plate {k}.3mf"
        ms.write_3mf(os.path.join(folder, fname), put, W, arrange=False, keep=True)
        plates.append({"items": pl, "file": fname, "kind": "box"})
        named.append(put)
    if len(plan) > 1:
        ms.write_bambu_project(os.path.join(folder, f"{BOX_FILES}.3mf"), named, W, D)
    _keep_print_parts(folder, [(m[4], m[1], m[2], None) for m in main], BOX_PARTS)
    files = [{"name": f, "size": os.path.getsize(os.path.join(folder, f))} for f in sorted(os.listdir(folder))
             if f.startswith(BOX_FILES) and f.lower().endswith((".stl", ".3mf"))]
    summary = {
        "name": STATE["name"], "folder": folder, "seconds": round(time.time() - t0), "pieces": len(parts), "box_mm": rep["box_mm"],
        "split_pieces": split_pieces, "plates": plates, "plate_bed": list(vol), "files": files, "previews": _box_previews(parts, looks, stamp),
        "fits_plate": not any(it["too_big"] for pl in plan for it in pl), "order": [], "slices_only": False, "open_pieces": open_pieces,
        "box": _box_info(P, rep), "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "scan_dims": [round(x, 1) for x in latex.dimensions]}
    _write_json(os.path.join(folder, "info.json"), {k: summary[k] for k in ("name", "folder", "pieces", "box_mm", "built_at", "scan_dims", "slices_only")})
    _built_keep("box", _box_inputs(latex, spec, settings), summary, [q["label"] for q in parts], printed=_printed_size([(q[1], q[2]) for q in main]))
    progress("Done")
    return summary


def job_load_recent(name):
    folder = os.path.join(OUT_ROOT, folder_name(name))
    src = os.path.join(folder, "scan.stl")
    if not os.path.isfile(src):
        raise RuntimeError("That scan's file is gone from its folder.")
    with open(src, "rb") as f:
        data = f.read()
    info = job_load(data, folder_name(name) + ".stl", resave=False, prepared=True)
    info["last_build"] = last_build(folder)
    return info


# The last finished build of each scan (its pieces, plates and file list) is kept
# in the scan's folder, so it shows again when the scan is opened after GnomeShell closes.
LAST_BUILD = "last build"


def keep_build(name, folder, res, pdir):
    """Copy a finished build's previews out of the temp folder, next to its files."""
    keep = os.path.join(folder, LAST_BUILD)
    tmp = keep + ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    saved = json.loads(json.dumps(res))
    stamp = int(time.time())
    for p in saved.get("previews") or []:
        f = os.path.basename(p["url"].split("?")[0])
        shutil.copyfile(os.path.join(pdir, f), os.path.join(tmp, f))
        p["url"] = f"/api/last_build/{name}/{f}?t={stamp}"
    _write_json(os.path.join(tmp, "build.json"), saved)
    shutil.rmtree(keep, ignore_errors=True)
    os.replace(tmp, keep)


def last_build(folder):
    """The kept build of this scan, with its file list as the folder has it now; None if there isn't one."""
    res = _read_json(os.path.join(folder, LAST_BUILD, "build.json"), None)
    if not isinstance(res, dict) or not res.get("previews"):
        return None
    files = []
    for f in res.get("files") or []:
        path = os.path.join(folder, os.path.basename(f.get("name", "")))
        if os.path.isfile(path):
            files.append({"name": f["name"], "size": os.path.getsize(path)})
    res["files"] = files
    res["kept"] = True
    return res


# ------------------------------------------------------------ scan prep

def _mm_text(x):
    """118 for 118.0, 118.5 for 118.5: the scan height cut into a test slice."""
    x = round(float(x), 1)
    return f"{x:.0f}" if abs(x - round(x)) < 0.05 else f"{x:.1f}"


def _slicer_for(settings):
    """Bambu Studio, and its profiles. Raises in words if it isn't there."""
    studio = bambu.find_studio(settings.get("bambu_path", ""))
    return studio, bambu.Profiles(bambu.profiles_dir(studio))


MAX_LAYER_MM = 0.28  # the thickest layer a 0.4 mm nozzle prints well (Bambu's own Extra Draft)
MIN_LAYER_MM = 0.08


def _layer_for(thick_mm):
    """The layer height that prints thick_mm in whole layers, none over 0.28 mm:
    0.56 mm is two 0.28 mm layers, 1 mm is four 0.25 mm layers."""
    n = max(1, math.ceil(thick_mm / MAX_LAYER_MM - 1e-6))
    layer = thick_mm / n
    if layer < MIN_LAYER_MM - 1e-9:
        raise RuntimeError(f"A {thick_mm:g} mm test slice is thinner than one printed layer. Set Test slice thickness to "
                           f"{MIN_LAYER_MM:g} mm or more under Settings, Test slice.")
    return round(layer, 4)


# Every part of the shell plates as it prints (upright, box lined up), kept with
# the build so Send shell to printers can lay them out again for the printer it
# picks, whatever plate size the build was laid out for.
PRINT_PARTS = "print parts"


def _keep_print_parts(folder, main, sub=PRINT_PARTS):
    d = os.path.join(folder, sub)
    shutil.rmtree(d, ignore_errors=True)
    if not main:
        return
    os.makedirs(d)
    arrays = {}
    for i, (n, co, tris, _) in enumerate(main):
        arrays[f"co{i}"] = np.asarray(co, np.float64)
        arrays[f"tris{i}"] = np.asarray(tris, np.int64)
    np.savez_compressed(os.path.join(d, "parts.npz"), **arrays)
    _write_json(os.path.join(d, "parts.json"), [{"name": n, "label": part_label(n)} for n, _, _, _ in main])


def _print_parts(folder, sub=PRINT_PARTS):
    parts = _read_json(os.path.join(folder, sub, "parts.json"), None)
    path = os.path.join(folder, sub, "parts.npz")
    if not parts or not os.path.isfile(path):
        return None
    with np.load(path) as z:
        return [(p["name"], p["label"], z[f"co{i}"], z[f"tris{i}"]) for i, p in enumerate(parts)]


def spread_plates(rows, n):
    """Which printer each of n plates goes to: the free ones first, then the
    shortest queues, one plate at a time, so they spread out. rows: GnomeWork's
    printers of the right model. Returns a list of n rows."""
    load = {}
    for k, r in enumerate(rows):
        if r.get("state") == "free":
            load[k] = int(r.get("queued") or 0)
        elif r.get("state") == "busy":
            load[k] = 1 + int(r.get("queued") or 0)
    if not load:
        return None
    out = []
    for _ in range(n):
        k = min(load, key=lambda i: (load[i], i))
        out.append(rows[k])
        load[k] += 1
    return out


def job_send_shell(settings):
    """Send shell to printers: the shell plates of the last build, laid out for
    the printer model in Settings (an A2L, or an A1), sliced in Bambu Studio
    (layer height and adaptive cubic infill from Settings), and spread over
    GnomeWork's printers of that model: free ones first, then the shortest
    queues. Nothing starts: a person presses Start in GnomeWork."""
    folder = STATE["folder"]
    parts = _print_parts(folder) if folder else None
    if not parts:
        raise RuntimeError("Build shell again, then send it. A build from before GnomeShell 0.17.12 cannot be sent.")
    return _send_plates(parts, settings, "shell", "Turn on Split big pieces (or set the plate to the printer's) and build again.")


def job_send_parts(settings):
    """Send parts to printers: the parts of the last Split and save parts
    (dowel pins too), sent the way Send shell to printers sends a shell."""
    folder = STATE["folder"]
    parts = _print_parts(folder, SPLIT_PARTS) if folder else None
    if not parts:
        raise RuntimeError("Press Split and save parts first, then send them.")
    return _send_plates(parts, settings, "parts", "Set your printer under Settings, then Suggest cuts and Split and save parts again.")


def job_send_box(settings):
    """Send mold box to printers: the last box built, sent the way a shell is."""
    folder = STATE["folder"]
    parts = _print_parts(folder, BOX_PARTS) if folder else None
    if not parts:
        raise RuntimeError("Build the mold box first, then send it.")
    return _send_plates(parts, settings, "mold box", "Turn on Split shell pieces that do not fit the printer (or set the plate to the printer's) and build again.")


def _send_plates(parts, settings, kind, too_big_fix):
    """parts (name, label, points, triangles) laid out for the printer model
    in Settings, sliced in Bambu Studio and spread over GnomeWork's printers
    of that model. kind ("shell", "parts", "mold box", "flange" or "shims") names them in files and titles."""
    folder = STATE["folder"]
    check_settings(settings)
    t0 = time.time()
    url = settings.get("gnomework_url") or gw.DEFAULT_URL
    token = settings.get("gnomework_token") or load_settings().get("gnomework_token") or ""
    model, nozzle = settings["shell_printer"], str(settings["shell_nozzle"])
    layer, infill = float(settings["shell_layer_mm"]), float(settings["shell_infill_pct"])

    progress("Asking GnomeWork which printers are free")
    rows = gw.printers(url, token)
    mine = [r for r in rows if bambu._norm(r.get("model")) == bambu._norm(model)]
    if not mine:
        names = ", ".join(f"{r.get('name', '?')} ({r.get('model') or '?'})" for r in rows) or "none"
        raise RuntimeError(f"GnomeWork has no {model} printer (it has {names}). Change Shell printer under Settings, Printing.")
    studio, prof = _slicer_for(settings)
    machine = prof.machine(model, nozzle)
    W, D, H = bambu.bed_of(machine)
    if not (W and D):
        raise RuntimeError(f"Bambu Studio's {model} profile does not say how big its plate is.")

    progress(f"Setting the {kind} out on the {model}'s plates")
    got = {n: (lab, co, tris) for n, lab, co, tris in parts}
    # a flange that follows the shape needs supports, and nothing else should get them: plates of its own
    hung = {n for n, lab, co, tris in parts if re.fullmatch(r"Flange( part \d+)?|FLANGE_\d+|Shim \d+|SHIM_\d+", lab) and flange.hangs(co, tris)}
    plan = [pl for some in ([p for p in parts if p[0] not in hung], [p for p in parts if p[0] in hung]) if some for pl in ms.plan_plates([(n, co) for n, _, co, _ in some], W, D, H)]
    big = [got[it["name"]][0] for pl in plan for it in pl if it.get("too_big")]
    if big:
        raise RuntimeError(f"{', '.join(big)} will not fit on the {model}'s plate ({W:g} × {D:g} mm). " + too_big_fix)
    who = spread_plates(mine, len(plan))
    if who is None:
        why = "; ".join(f"{r['name']}: {r.get('problem')}" for r in mine if r.get("problem"))
        raise RuntimeError(f"No {model} can take prints now." + (" " + why if why else ""))

    name = STATE.get("name") or "Scan"
    send_dir = os.path.join(folder, f"{kind} prints")
    os.makedirs(send_dir, exist_ok=True)
    n = len(plan)
    extra = {"sparse_infill_density": f"{infill:g}%", "sparse_infill_pattern": "adaptivecubic"}
    sliced = []
    for k, pl in enumerate(plan, 1):
        named = []
        for it in pl:
            lab, co, tris = got[it["name"]]
            named.append((lab, co @ ms._turn_z(it["turn"]).T + np.array(it["off"]), tris))
        what = f"plate {k} of {n}" if n > 1 else "plate"
        src = os.path.join(send_dir, f"{name} {kind} {what}.3mf")
        dst = os.path.join(send_dir, f"{name} {kind} {what}.gcode.3mf")
        ms.write_3mf(src, named, W, arrange=False, keep=True)
        whose = {"parts": "the parts'", "mold box": "the mold box's", "flange": "the flange's", "shims": "the shims'"}.get(kind, "the shell's")
        progress(f"Slicing {whose} {what} in Bambu Studio for the {model}")
        bambu.slice_plate(studio, src, dst, model, layer_mm=layer, filament=settings.get("print_filament") or "Bambu PLA Basic",
                          nozzle=nozzle, process_extra=dict(extra, enable_support="1", support_type="tree(auto)") if hung & {it["name"] for it in pl} else extra, what=f"{whose} {what}", timeout=1800)
        sliced.append((k, dst, [got[it["name"]][0] for it in pl]))

    sent = []
    for (k, dst, labels), row in zip(sliced, who):
        title = f"{name} {kind}" + (f" plate {k} of {n}" if n > 1 else "")
        progress(f"Putting plate {k} in {row['name']}'s queue")
        try:
            ans = gw.queue_file(url, token, row["id"], dst, title)
        except (RuntimeError, OSError) as e:
            if not sent:
                raise
            done = ", ".join(f"plate {x['plate']} ({x['printer']})" for x in sent)
            raise RuntimeError(f"{e} {done} {'is' if len(sent) == 1 else 'are'} already in GnomeWork's queue, "
                               "so take them out there before sending again.")
        sent.append({"plate": k, "parts": labels, "printer": row["name"], "file": os.path.basename(dst), "id": ans.get("id"),
                     "ready": bool(ans.get("ready")), "ahead": int(ans.get("ahead") or 0), "problem": ans.get("problem")})
    progress("Done")
    return {"send": {"kind": kind, "model": model, "nozzle": nozzle, "layer_mm": layer, "infill_pct": infill,
                     "plates": n, "prints": sent, "folder": send_dir, "gnomework": url.rstrip("/")},
            "name": STATE.get("name"), "folder": folder, "seconds": round(time.time() - t0), "slices_only": True}


def job_send_test(cuts, settings, pieces=None, frame=None, seam_cards=None):
    """Send test slices: the test slice at the scan's height and at a second
    height (Second size mm taller, grown evenly), each with that height cut
    into its top, sliced in Bambu Studio for a free printer GnomeWork knows (or the one
    with the shortest queue), and put in that printer's queue. Both go on one
    plate if they fit, otherwise one after the other. Nothing starts: a person
    presses Start in GnomeWork and ticks Bed is clear."""
    latex = bpy.data.objects.get(STATE["latex"] or "")
    if latex is None:
        raise RuntimeError("Load a scan first.")
    check_settings(settings)
    t0 = time.time()
    url = settings.get("gnomework_url") or gw.DEFAULT_URL
    token = settings.get("gnomework_token") or load_settings().get("gnomework_token") or ""

    progress("Asking GnomeWork which printers are free")
    rows = gw.printers(url, token)
    studio, prof = _slicer_for(settings)

    def can(model):
        try:
            prof.machine(model)
            return True
        except bambu.SliceError:
            return False

    row, why = gw.pick_printer(rows, can)  # only to stop early when no printer could take it at all
    if row is None:
        raise RuntimeError(why)

    def bed(model):
        W, D, H = bambu.bed_of(prof.machine(model))
        return W or float(settings["bed_mm"]), D or float(settings.get("bed_d_mm") or settings["bed_mm"]), H or float(settings["bed_h_mm"])

    # where the slice goes: as the app planned it
    plan = next((pc.get("slice") for pc in (pieces or []) if (pc.get("slice") or {}).get("point")), None)
    if not plan:
        raise RuntimeError("Add a cut first, so GnomeShell knows where the test slice goes.")
    pt, n = Vector(plan["point"]), Vector(plan["normal"]).normalized()
    if not ms.slice_section_width(_outer(latex)[0], pt, n):
        raise RuntimeError("The test slice misses the scan. Drag its pink dot onto the model and try again.")
    # Each test size is the whole scan at a height, the height you'd type under Scan, Size:
    # the scan as it is, and Second size mm taller (grown evenly). That height is cut into the slice.
    co_now, _ = ms._world_tris(latex)
    h0 = float(np.ptp(co_now[:, 2]))
    step = float(settings.get("test_size_step_mm", 2.0))
    sizes = [h0, h0 + step] if abs(step) >= 0.05 else [h0]
    if min(sizes) < 5:
        raise RuntimeError("The second size is too small. Change Second size under Settings, Test slice.")

    cut_list = [(c["point"], c["normal"], c.get("scope") or []) for c in cuts]
    contour_kw = dict(contour_mm=float(settings["contour_mm"]), wall_mm=settings["wall_mm"],
                      hole_d_mm=settings["hole_d_mm"], hole_edge_mm=settings["hole_edge_mm"],
                      test_slice_mm=settings["test_slice_mm"], test_slice_style=settings["test_slice_style"],
                      test_slice_at=settings["test_slice_at"], bottom_trim_mm=settings["bottom_trim_mm"],
                      test_slice_band=float(settings["test_slice_band"]), test_slice_whole=bool(settings["test_slice_whole"]),
                      pour_extend_mm=settings["pour_extend_mm"], pour_flare_deg=settings["pour_flare_deg"],
                      spouts=[])
    layer = _layer_for(float(settings["test_slice_mm"]))
    items, labels, unlabelled = [], [], []
    for k, size in enumerate(sizes):
        label = _mm_text(size)
        labels.append(label)
        progress(f"Cutting the test slice at {label} mm tall")
        old = ms.scale_about_section(latex, pt, n, size / h0) if k else None
        try:
            outer, contour_kw["spouts"] = _outer(latex)  # the same skin, on the original at this size
            outer, collar = _with_flaps(latex, outer, seam_cards, settings)
            contour_kw["pour_extend_mm"] = 0.0 if collar else settings["pour_extend_mm"]
            out, _ = ms.build_test_slices(outer, units="MM", explode_mm=0, cuts=cut_list, pieces=[dict(x) for x in (pieces or [])],
                                          frame=frame, **contour_kw)
        finally:
            if old is not None:
                latex.matrix_world = old
                bpy.context.view_layer.update()
        if not out:
            raise RuntimeError("The test slice did not reach the shell. Move its pink dot and try again.")
        progress(f"Cutting {label} into that slice")
        for o in out:
            if ms.engrave_label(o, label, layer) is None:
                unlabelled.append(label)  # no room for the number: say so, so the slices aren't mixed up
            co, tris = ms._world_tris(o)
            B = ms.test_flat_basis(o)
            if np.linalg.det(B) < 0:
                tris = tris[:, ::-1]
            flat = co @ B
            flat = flat - np.array([0.0, 0.0, flat[:, 2].min()])
            tag = o.name[len(ms.PIECE_PREFIX):-len(ms.TEST_SUFFIX)]
            items.append((f"{label} mm" + ("" if tag == ms.WHOLE else f", piece {tag}"), flat, tris, label))
            ms._remove(o)

    # Which printer, now the slices are cut: a free one, the fewest plates, then the
    # smallest plate they fit (a free A1 before an A2L). One plate if they fit.
    progress("Picking the printer and setting them out on its plate")
    got = {nm: (co, tris) for nm, co, tris, _ in items}
    plans = {}
    for r in rows:
        m = r.get("model")
        if m and m not in plans and can(m):
            W_, D_, H_ = bed(m)
            pl = ms.plan_plates([(nm, co) for nm, co, _, _ in items], W_, D_, H_)
            plans[m] = None if any(it.get("too_big") for p_ in pl for it in p_) else (pl, W_ * D_, (W_, D_, H_))
    row, why = gw.pick_printer(rows, lambda m: bool(plans.get(m)), lambda r: (len(plans[r["model"]][0]), plans[r["model"]][1]))
    if row is None:
        if not any(plans.values()):
            raise RuntimeError("A test slice is bigger than every printer's plate.")
        raise RuntimeError(why)
    plan_, _, (W, D, H) = plans[row["model"]]
    folder = STATE["folder"]
    send_dir = os.path.join(folder, "test prints")
    os.makedirs(send_dir, exist_ok=True)
    name = STATE.get("name") or "Scan"
    sent = []
    for k, pl in enumerate(plan_, 1):
        named = []
        for it in pl:
            co, tris = got[it["name"]]
            R = ms._turn_z(it["turn"])
            named.append((f"Test slice {it['name']}", co @ R.T + np.array(it["off"]), tris))
        these = [nm for nm, _, _, lab in items if any(it["name"] == nm for it in pl)]
        sizes_here = sorted({lab for nm, _, _, lab in items if nm in these}, key=float)
        what = " and ".join(sizes_here) + " mm tall"
        src = os.path.join(send_dir, f"{name} test slices {what}.3mf")
        ms.write_3mf(src, named, W, arrange=False, keep=True)
        progress(f"Slicing the {what} test slice{'s' if len(sizes_here) > 1 else ''} in Bambu Studio for {row['model']}")
        dst = os.path.join(send_dir, f"{name} test slices {what}.gcode.3mf")
        try:
            bambu.slice_plate(studio, src, dst, row["model"], layer_mm=layer, filament=settings.get("print_filament") or "Bambu PLA Basic")
            progress(f"Putting it in {row['name']}'s queue")
            ans = gw.queue_file(url, token, row["id"], dst, f"{name} test slice{'s' if len(sizes_here) > 1 else ''} {what}")
        except (RuntimeError, OSError) as e:
            if not sent:
                raise
            done = " and ".join(" and ".join(x["sizes"]) + " mm tall" for x in sent)
            raise RuntimeError(f"{e} The {done} test slices are already in {row['name']}'s queue, so send only "
                               f"the rest again (or take them out of the queue first).")
        sent.append({"file": os.path.basename(dst), "sizes": sizes_here, "id": ans.get("id"), "ready": bool(ans.get("ready")),
                     "ahead": int(ans.get("ahead") or 0), "problem": ans.get("problem")})
    progress("Done")
    return {"send": {"printer": row["name"], "model": row["model"], "picked": why, "sizes": labels, "prints": sent,
                     "ready": bool(sent and sent[0]["ready"]), "folder": send_dir, "gnomework": url.rstrip("/"),
                     "unlabelled": sorted(set(unlabelled), key=float)},
            "name": STATE.get("name"), "folder": folder, "seconds": round(time.time() - t0), "slices_only": True}


def _latex():
    latex = bpy.data.objects.get(STATE["latex"] or "")
    if latex is None:
        raise RuntimeError("Load a scan first.")
    return latex


def _spouts(latex):
    try:
        return json.loads(latex.get("spouts", "[]"))
    except (TypeError, ValueError):
        return []


def _set_spouts(latex, spouts):
    latex["spouts"] = json.dumps(spouts)
    if STATE.get("folder"):
        prep = _read_json(os.path.join(STATE["folder"], "prep.json"), {}) or {}
        prep["spouts"] = spouts
        _write_json(os.path.join(STATE["folder"], "prep.json"), prep)


def _set_webs(latex, n):
    """How many gap webs were joined onto the model, for the build sheet."""
    latex["webs"] = int(n)
    if STATE.get("folder"):
        path = os.path.join(STATE["folder"], "prep.json")
        prep = _read_json(path, {}) or {}
        if int(prep.get("webs") or 0) != int(n):
            prep["webs"] = int(n)
            _write_json(path, prep)


def _skin(latex):
    """What the loaded model is: a finished skin, or an original with the skin
    planned for it (see skin.check)."""
    try:
        return skin.check(json.loads(latex.get("skin", "{}")))
    except (TypeError, ValueError, RuntimeError):
        return {"model": skin.FINISHED}


def _set_skin(latex, choice):
    latex["skin"] = json.dumps(choice)
    if STATE.get("folder"):
        path = os.path.join(STATE["folder"], SKIN_FILE)
        if choice["model"] == skin.ORIGINAL or os.path.isfile(path):
            _write_json(path, choice)


def _skin_mm(latex):
    """How far the shell's surface sits from the loaded model, mm (0 for a finished skin)."""
    c = _skin(latex)
    return skin.grown(c) if c["model"] == skin.ORIGINAL else 0.0


def _outer(latex):
    """The outside of the skin, which the shell and everything about it is
    worked out from, and the spouts as the shell has to clear them. For a scan
    of a finished skin that is the scan itself. For an original it is the
    original with the planned skin on it, made once and kept until the model or
    the skin changes."""
    d = _skin_mm(latex)
    M = latex.matrix_world
    f = M.median_scale  # a test slice at a second size grows the model without touching its mesh
    sps = [dict(x, top=list(M @ Vector(x["top"])), d=float(x["d"]) * f) for x in _spouts(latex)]
    if not d:
        return latex, sps
    co, tris = ms._world_tris(latex)
    key = f"{zlib.crc32(co.tobytes())}|{zlib.crc32(np.asarray(tris).tobytes())}|{d}|{json.dumps(sps)}"
    had = bpy.data.objects.get(skin.NAME)
    if had is None or had.get("key") != key:
        if had is not None:
            ms._remove(had)
        if _open_edge_count(latex):
            raise RuntimeError("The model has holes in its surface, so the skin cannot be worked out. Press Repair mesh on the Scan tab.")
        progress("Working out the skin")
        had, info = skin.make(latex, d, sps)
        had["key"] = key
        STATE["skin_made"] = {"key": key, "hollows": [(tuple(m), v) for m, v in info["hollows"]]}
    return had, skin.grow_spouts(sps, d)


def _outer_or_scan(latex):
    """_outer for a look at the model: a mesh too broken for a skin yet is
    shown and scored as it is (a build says what's wrong instead)."""
    try:
        return _outer(latex)
    except RuntimeError:
        return latex, _spouts(latex)


def _skin_info(latex):
    """The skin for the screen: the choice, its surface to look at, how big it
    is, and where it closes a gap."""
    c = _skin(latex)
    data = _advisor_data()
    size = max(latex.dimensions)
    out = dict(c, materials=advisor.skins(size, data), clearance_default=skin.CLEARANCE_MM)
    out["chosen"] = os.path.isfile(os.path.join(STATE["folder"], SKIN_FILE))  # said by hand, not just where it starts
    if c["model"] != skin.ORIGINAL:
        given = ((_read_json(os.path.join(STATE["folder"], "advice.json"), {}) or {}).get("given") or {}).get("methods") or []
        out["suggest"] = next((m.get("id") for m in given if m.get("id") in advisor.BRUSHED), advisor.BRUSHED[0])
        return out
    try:
        obj, _ = _outer(latex)
    except RuntimeError as e:
        return dict(out, error=str(e))
    made = STATE["skin_made"]
    co, tris = ms._world_tris(obj)
    if "bridges" not in made:
        made["bridges"], over = skin.find_bridges(latex, obj, skin.grown(c), made["hollows"])
        ms._write_stl(os.path.join(PREVIEW_DIR, "SKIN.stl"), co, tris)
        ms._write_stl(os.path.join(PREVIEW_DIR, "BRIDGE.stl"), co, np.asarray(tris)[over])
        made["over"] = int(over.sum())
        STATE["skin_rev"] = STATE.get("skin_rev", 0) + 1
    return dict(out, url=f"/api/preview/SKIN.stl?rev={STATE['skin_rev']}", bridges=made["bridges"], buried=np.flatnonzero(ms.buried(co, np.asarray(tris))).tolist(),
                bridge_url=f"/api/preview/BRIDGE.stl?rev={STATE['skin_rev']}" if made["over"] else None,
                dims=[round(float(x), 1) for x in np.ptp(co, axis=0)])


def _apply_matrix(latex, mat):
    latex.data.transform(mat)
    latex.data.update()
    STATE["moved"] = mat @ STATE.get("moved", Matrix.Identity(4))
    sps = _spouts(latex)
    if sps:  # a spout moves and turns with the model
        rot = mat.to_3x3()
        for s in sps:
            s["top"] = list(mat @ Vector(s["top"]))
            s["dir"] = list((rot @ Vector(s["dir"])).normalized())
        _set_spouts(latex, sps)


def _settle(latex):
    """Base on the floor (z = 0), centred over the origin."""
    co, _ = ms._world_tris(latex)
    lo, hi = co.min(0), co.max(0)
    _apply_matrix(latex, Matrix.Translation((-(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2, -lo[2])))


def _frame_of(prep):
    try:
        M = Matrix(prep["frame"])
        return M if len(M) == 4 and len(M[0]) == 4 and abs(M.determinant()) > 1e-9 else Matrix.Identity(4)
    except (KeyError, TypeError, ValueError):  # prepared before 0.37.0
        return Matrix.Identity(4)


def _frame_keep():
    path = os.path.join(STATE["folder"], "prep.json")
    _write_json(path, dict(_read_json(path, {}) or {}, frame=[list(r) for r in STATE["frame"]]))


def _scan_info(latex):
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(latex.data)
    open_edges = sum(1 for e in bm.edges if not e.is_manifold)
    bm.free()
    co, _ = ms._world_tris(latex)
    path = os.path.join(PREVIEW_DIR, "LATEX.stl")
    os.makedirs(PREVIEW_DIR, exist_ok=True)
    co_, tris = ms._world_tris(latex)
    ms._write_stl(path, co_, tris)
    STATE["latex_rev"] = STATE.get("latex_rev", 0) + 1
    # what it encloses, spouts and webs included (only when it's closed); job_cast says what the finished cast weighs
    volume = ms._tri_volume(*ms.solid(latex)) if open_edges == 0 else None
    return {
        "volume_mm3": None if volume is None else round(volume),
        "name": STATE["name"],
        "dims": [round(x, 1) for x in latex.dimensions],
        "triangles": len(latex.data.polygons),
        "watertight": open_edges == 0,
        "open_edges": open_edges,
        "center": [float(x) for x in (co.min(0) + co.max(0)) / 2],
        "size": [round(float(x), 3) for x in latex.dimensions],
        "frame": [list(r) for r in STATE.get("frame") or Matrix.Identity(4)],
        "loaded_dims": (_read_json(os.path.join(STATE["folder"], "prep.json"), {}) or {}).get("loaded_dims"),
        "stl_url": f"/api/preview/LATEX.stl?rev={STATE['latex_rev']}",
        "buried": np.flatnonzero(ms.buried(co_, tris)).tolist(),  # inside another body of the model: not surface
        "skin": _skin_info(latex),
        "cast": job_cast(),
    }


def _open_count(me):
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(me)
    n = sum(1 for e in bm.edges if not e.is_manifold) + sum(1 for v in bm.verts if not v.is_manifold)
    bm.free()
    return n


def _volume(me):
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(me)
    v = abs(bm.calc_volume())
    bm.free()
    return v


def _dims(me):
    import numpy as np
    co = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    return tuple(co.max(0) - co.min(0)) if len(co) else (0.0, 0.0, 0.0)


def _repair(latex):
    """Repair the scan in place and say what was done. First the surface is
    fixed bit by bit (see ms.repair_scan). If anything is still open after
    that, the whole surface is rebuilt from a fine grid of tiny cubes (a voxel
    remesh), which always comes out closed, then thinned back to about the
    triangle count it had. Returns a sentence for the person."""
    import bmesh
    tris0 = len(latex.data.polygons)
    bm = bmesh.new()
    bm.from_mesh(latex.data)
    did = ms.repair_scan(bm)
    bm.to_mesh(latex.data)
    bm.free()
    latex.data.update()
    said = []
    if did["welded"]:
        said.append(f"joined {did['welded']} loose points")
    if did["doubles"]:
        said.append(f"removed {did['doubles']} doubled triangles")
    if did["crumbs"]:
        said.append(f"removed {did['crumbs']} loose crumb{'s' if did['crumbs'] != 1 else ''}")
    if did["trimmed"]:
        said.append("cut back and refilled a few tangled spots")
    if did["holes"]:
        said.append(f"filled {did['holes']} hole{'s' if did['holes'] != 1 else ''}")
    if _open_count(latex.data):
        span = max(latex.dimensions) or 1.0
        size = max(0.15, span / 700.0)
        dims0, vol0 = tuple(latex.dimensions), _volume(latex.data)
        me = None
        for attempt in range(2):
            m = latex.modifiers.new("remesh", "REMESH")
            m.mode = "VOXEL"
            m.voxel_size = size
            m.adaptivity = 0.0
            bpy.context.view_layer.update()
            dg = bpy.context.evaluated_depsgraph_get()
            me = bpy.data.meshes.new_from_object(latex.evaluated_get(dg))
            latex.modifiers.clear()
            # keep it only if it closed and is still the same shape: a scan that's
            # still badly open comes out of this as scraps, which would be worse
            same = len(me.polygons) and abs(_volume(me) - vol0) <= 0.05 * vol0 and all(
                abs(a - b) <= 0.03 * span for a, b in zip(_dims(me), dims0))
            if same and not _open_count(me):
                break
            bpy.data.meshes.remove(me)
            me = None
            size *= 1.6
        if me is not None:
            old = latex.data
            latex.data = me
            bpy.data.meshes.remove(old)
            target = max(0.05, tris0 * 1.1 / len(me.polygons))
            for ratio in (target, target * 1.5, target * 2.2):  # thin it back, but only keep that if it stays closed
                if ratio > 0.77:
                    break
                d = latex.modifiers.new("thin", "DECIMATE")
                d.ratio = ratio
                bpy.context.view_layer.update()
                dg = bpy.context.evaluated_depsgraph_get()
                me2 = bpy.data.meshes.new_from_object(latex.evaluated_get(dg))
                latex.modifiers.clear()
                bm = bmesh.new()  # thinning can leave a few tangled spots; tidy them
                bm.from_mesh(me2)
                ms.repair_scan(bm)
                bm.to_mesh(me2)
                bm.free()
                if len(me2.polygons) and not _open_count(me2):
                    latex.data = me2
                    bpy.data.meshes.remove(me)
                    break
                bpy.data.meshes.remove(me2)
            said.append(f"rebuilt the surface on a {size:.2g} mm grid to close the rest")
    left = _open_count(latex.data)
    if left:
        said.append(f"but {left} spot{'s are' if left != 1 else ' is'} still open")
    if not said:
        return "Nothing needed fixing."
    note = ", ".join(said)
    return note[0].upper() + note[1:] + "."


SCAN_STEPS = 15  # how many scan changes Ctrl+Z can take back


def _scan_snap(latex):
    """The scan's mesh, spouts and planned skin as plain data, so a later Ctrl+Z can put
    them back (Blender's own data is wiped when a scan is reloaded)."""
    co, tris = ms._world_tris(latex)
    return (co.copy(), tris.copy(), latex.get("spouts", "[]"), _skin(latex), int(latex.get("webs", 0)), (STATE.get("frame") or Matrix.Identity(4)).copy())


def _scan_hist(op):
    src, dst = ("scan_undo", "scan_redo") if op == "undo" else ("scan_redo", "scan_undo")
    if not STATE.get(src):
        raise RuntimeError("There is no scan change to " + op + ".")
    latex = _latex()
    STATE.setdefault(dst, []).append(_scan_snap(latex))
    co, tris = _scan_put(latex, STATE[src].pop())
    _frame_keep()
    ms._write_stl(os.path.join(STATE["folder"], "prepared.stl"), co, tris)
    return _scan_info(latex)


def _scan_put(latex, snap):
    """Put a snapshot from _scan_snap back on the scan. Returns (co, tris)."""
    co, tris, spouts, plan, webs, STATE["frame"] = snap
    me = bpy.data.meshes.new("LATEX")
    me.from_pydata(co.tolist(), [], tris.tolist())
    me.update()
    old = latex.data
    latex.data = me
    latex.matrix_world = Matrix.Identity(4)
    if old.users == 0:
        bpy.data.meshes.remove(old)
    try:
        _set_spouts(latex, json.loads(spouts or "[]"))
    except (TypeError, ValueError):
        _set_spouts(latex, [])
    if plan != _skin(latex):
        _set_skin(latex, plan)
    _set_webs(latex, webs)
    return co, tris


def _scan_push(snap):
    STATE["scan_undo"] = (STATE.get("scan_undo") or [])[-(SCAN_STEPS - 1):] + [snap]
    STATE["scan_redo"] = []


def job_prep(op, value=None):
    if op in ("undo", "redo"):
        return _scan_hist(op)
    latex = _latex()
    snap = _scan_snap(latex)
    try:
        return _prep(op, value, latex, snap)
    except Exception:
        if op not in ("skin", "reset"):  # those two put things back themselves
            _prep_undo(latex, snap)
        raise


def _prep_undo(latex, snap):
    """A change that failed half way is taken back whole, so the engine never
    works on a model the screen doesn't show."""
    try:
        latex.modifiers.clear()
        co, tris = _scan_put(latex, snap)
        path = os.path.join(STATE["folder"], "prepared.stl")
        if os.path.isfile(path):
            ms._write_stl(path, co, tris)
        if STATE.get("scan_undo") and STATE["scan_undo"][-1] is snap:
            STATE["scan_undo"].pop()
    except Exception:
        traceback.print_exc()  # what went wrong first is what the person needs to hear


def _prep(op, value, latex, snap):
    import bmesh
    STATE["moved"] = Matrix.Identity(4)
    if op == "skin":  # what the model is: the mesh itself stays as it is
        _set_skin(latex, skin.check(value))
        try:
            info = _skin_info(latex)
        except Exception:
            _set_skin(latex, snap[3])
            raise
        _scan_push(snap)
        return {"skin": info, "cast": job_cast()}
    if op == "rotate":
        axis, deg = value["axis"], float(value["deg"])
        co, _ = ms._world_tris(latex)
        c = Vector(((co.min(0) + co.max(0)) / 2).tolist())
        _apply_matrix(latex, Matrix.Translation(c) @ Matrix.Rotation(math.radians(deg), 4, axis.upper()) @ Matrix.Translation(-c))
    elif op == "lay_flat":
        # put the biggest flat face of the outline (usually the mold opening) on the floor
        bm = bmesh.new()
        bm.from_mesh(latex.data)
        hull = bmesh.ops.convex_hull(bm, input=bm.verts[:])
        faces = [g for g in hull["geom"] if isinstance(g, bmesh.types.BMFace)]
        groups = {}
        for f in faces:
            key = tuple(round(x, 2) for x in f.normal)
            groups[key] = groups.get(key, 0.0) + f.calc_area()
        bm.free()
        if not groups:
            raise RuntimeError("Could not find a flat base.")
        n = Vector(max(groups, key=groups.get)).normalized()
        _apply_matrix(latex, n.rotation_difference(Vector((0, 0, -1))).to_matrix().to_4x4())
    elif op == "scale":
        f = [float(v) for v in value] if isinstance(value, (list, tuple)) else [float(value)] * 3
        if not all(0.05 <= v <= 50 for v in f):
            raise RuntimeError("That size is too far from the scan's.")
        _apply_matrix(latex, Matrix.Diagonal((f[0], f[1], f[2], 1.0)))
    elif op == "trim_base":
        mm_ = float(value)
        co, _ = ms._world_tris(latex)
        tall = float(np.ptp(co[:, 2]))
        if not 0 < mm_ < tall:
            raise RuntimeError(f"The model is {tall:.1f} mm tall, so trim more than 0 and less than that.")
        zc = float(co[:, 2].min()) + mm_
        bm = bmesh.new()
        bm.from_mesh(latex.data)
        bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:],
                               plane_co=(0, 0, zc), plane_no=(0, 0, 1), clear_inner=True)
        rim = [e for e in bm.edges if e.is_boundary]
        if rim:
            bmesh.ops.holes_fill(bm, edges=rim, sides=0)
        bm.to_mesh(latex.data)
        bm.free()
    elif op == "add_base":
        v = value or {}
        obj = ms.make_base(latex, float(v.get("height", 0)), float(v.get("flare", 0)),
                           v.get("shape", "outline"), float(v.get("margin", 5)), reach=float(v.get("reach", 0)),
                           widen=float(v.get("widen", 0)))
        old = latex.data
        latex.data = obj.data
        ms._remove(obj)
        if old.users == 0:
            bpy.data.meshes.remove(old)
    elif op == "add_spout":
        v = value or {}
        obj, rec = ms.add_spout(latex, v["point"], v.get("dir") or (0, 0, 1), float(v.get("d", 20)), float(v.get("h", 30)))
        old = latex.data
        latex.data = obj.data
        ms._remove(obj)
        if old.users == 0:
            bpy.data.meshes.remove(old)
        rec["kind"] = "vent" if v.get("kind") == "vent" else "pour"
        _set_spouts(latex, _spouts(latex) + [rec])
    elif op == "add_spouts":
        todo = (value or {}).get("spouts") or []
        for k, v in enumerate(todo, 1):
            progress(f"Joining spout {k} onto the model")
            try:
                obj, rec = ms.add_spout(latex, v["point"], v.get("dir") or (0, 0, 1), float(v.get("d", 6)), float(v.get("h", 20)))
            except RuntimeError as e:
                _scan_put(latex, snap)  # all or none: not the ones before it, left on but never saved
                what = "The pour spout" if v.get("kind") != "vent" else f"Vent {sum(1 for x in todo[:k] if x.get('kind') == 'vent')}"
                raise RuntimeError(f"{what} did not join the model, so none were added. Untick it and add the rest. ({e})")
            old = latex.data
            latex.data = obj.data
            ms._remove(obj)
            if old.users == 0:
                bpy.data.meshes.remove(old)
            rec["kind"] = "vent" if v.get("kind") == "vent" else "pour"
            _set_spouts(latex, _spouts(latex) + [rec])
    elif op == "add_webs":
        todo = _web_list((value or {}).get("webs"))
        for k, (w, t) in enumerate(todo, 1):
            progress(f"Joining gap web {k} onto the model")
            try:
                obj, _ = gapweb.add_web(latex, w["point"], float(w["az"]), float(w["tilt"]), t)
            except RuntimeError as e:
                _scan_put(latex, snap)  # all or none
                raise RuntimeError(f"Web {k}: {e} None were added.")
            old = latex.data
            latex.data = obj.data
            ms._remove(obj)
            if old.users == 0:
                bpy.data.meshes.remove(old)
        _set_webs(latex, latex.get("webs", 0) + len(todo))
    elif op == "repair":
        STATE["repair_note"] = _repair(latex)
    elif op == "cleanup":
        r = scanclean.clean_scan(latex)
        STATE["moved"] = r["turn"] @ STATE["moved"]
        said = []
        if r["floor"] and r["bench"]:
            said.append("Took away the floor and the bench it stood on, and closed it flat underneath")
        elif r["bench"]:
            said.append("Took away the bench it stood on and closed it flat underneath")
        elif r["floor"]:
            said.append("Took away the floor it was scanned on and closed it flat underneath")
        if r["bits"]:
            said.append(f"removed {r['bits']} loose bit{'s' if r['bits'] != 1 else ''} around it")
        if not said:
            said.append("Found no floor or loose bits to take away")
        STATE["clean_note"] = (", and ".join(said) + (f" ({round(100 * r['dropped'])}% of the scan's surface)." if r["dropped"] >= 0.005 else "."))
    elif op == "keep_box":
        v = value or {}
        r = scanclean.keep_box(latex, v["min"], v["max"], v.get("frame"))
        said = "Kept what is inside the box and closed it flat underneath"
        # the bottom set a little low leaves a thin slice of the bench top: that's a floor now
        r2 = scanclean.clean_scan(latex, bench=False)
        STATE["moved"] = r2["turn"] @ r["turn"] @ STATE["moved"]
        if r2["floor"]:
            said += ", and took off a thin slice of the bench left under the bottom of the box"
            r["dropped"] = 1 - (1 - r["dropped"]) * (1 - r2["dropped"])
        if r["bits"]:
            said += f", with {r['bits']} loose bit{'s' if r['bits'] != 1 else ''} around it taken away"
        said += f" ({round(100 * r['dropped'])}% of the scan's surface went)." if r["dropped"] >= 0.005 else "."
        if r["open"]:
            said += " A side or the top of the box went through the mold, and that cut was closed flat too."
        STATE["clean_note"] = said
    elif op == "simplify":
        ratio = max(0.05, min(1.0, float(value)))
        m = latex.modifiers.new("simplify", "DECIMATE")
        m.ratio = ratio
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        me = bpy.data.meshes.new_from_object(latex.evaluated_get(dg))
        latex.modifiers.clear()
        old = latex.data
        latex.data = me
        bpy.data.meshes.remove(old)
    elif op == "reset":
        src = os.path.join(STATE["folder"], "scan.stl")
        with open(src, "rb") as f:
            data = f.read()
        keep = STATE.get("scan_undo") or []
        info = job_load(data, STATE["name"] + ".stl", resave=False)
        STATE["scan_undo"] = keep
        _scan_push(snap)
        return info
    else:
        raise RuntimeError(f"Unknown tool: {op}")
    if not len(latex.data.polygons):
        raise RuntimeError("Nothing would be left of the model, so it stays as it was.")
    _settle(latex)
    STATE["frame"] = STATE["moved"] @ (STATE.get("frame") or Matrix.Identity(4))
    _frame_keep()
    # keep the prepared scan, so it opens this way next time
    co, tris = ms._world_tris(latex)
    ms._write_stl(os.path.join(STATE["folder"], "prepared.stl"), co, tris)
    info = _scan_info(latex)
    info["moved"] = [list(r) for r in STATE["moved"]]  # how what was placed on the model goes along with it
    _scan_push(snap)
    if op == "repair":
        info["repair_note"] = STATE.pop("repair_note", "")
    if op in ("cleanup", "keep_box"):
        info["clean_note"] = STATE.pop("clean_note", "")
        progress("Finding the best cut")
        info["suggested"] = job_suggest(load_settings().get("max_tilt_deg", 30))  # a first cut for the new shape
    return info


@_one_at_a_time
def layouts_op(data):
    """The cut layouts for the open scan: the one you're working on ("auto",
    brought back when you open the scan again) and any you saved by name."""
    folder = STATE["folder"]
    if not folder:
        raise RuntimeError("Load a scan first.")
    path = os.path.join(folder, "layouts.json")
    lay = _read_json(path, {}) or {}
    lay.setdefault("saved", [])
    op = data.get("op")
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    if op == "auto":
        lay["auto"] = dict(data["layout"], at=now)
    elif op == "save":
        name = (str(data.get("name") or "").strip() or "Layout")[:60]
        lay["saved"] = [x for x in lay["saved"] if x.get("name") != name]
        lay["saved"].insert(0, {"name": name, "at": now, "layout": data["layout"]})
    elif op == "delete":
        lay["saved"] = [x for x in lay["saved"] if x.get("name") != data.get("name")]
    elif op != "list":
        raise RuntimeError("Unknown layout request.")
    if op != "list":
        _write_json(path, lay)
    return lay


def job_suggest(max_tilt):
    latex = _latex()
    progress("Finding the best cut")
    res = ms.suggest_cut(_outer_or_scan(latex)[0], max_tilt_deg=float(max_tilt), verbose=False)
    return {"point": list(res["point"]), "normal": list(res["normal"]), "overhang_pct": round(res["overhang_pct"], 2), "kept_off": res.get("kept_off")}


def job_held(pieces, two=None):
    """What would hold each piece of a rigid shell, for the Cuts tab."""
    s, latex = load_settings(), _latex()
    around, bare = _round_two(latex, two, s)
    with ms.bending(_bend(latex, two, s) if bare else None):
        held = ms.held_pieces(around, pieces, STATE.setdefault("hold", {}), bare)
        if not any(held):
            return {"held": held}
        kept, C = STATE["hold"], STATE.get("hold_catching")
        key = (next(iter(kept)), s.get("draft_deg"), bare is not None)
        if not C or C[0] != key:
            C = STATE["hold_catching"] = (key, ms.Catching(*ms._world_tris(around), float(s.get("draft_deg") or 2.0), None if bare is None else ms._world_tris(bare)))
        # another arrow comes before a cut or a filling
        turn = [ms.turned(C[1], next(iter(kept.values())), q, q.get("near") or []) if h else None for q, h in zip(pieces, held)]
    return {"held": held, "turn": [None if d is None else [round(float(x), 5) for x in d] for d in turn]}


def job_held_filled(pieces, two=None):
    """What filling the hollows behind these pieces does: how much it takes, and
    what still hooks, as the build does it. It takes a while on a big scan, so
    it gives way to whatever else is asked meanwhile: {"later": True}."""
    class Later(Exception):
        pass

    def say(_):
        if not JOBS.empty():
            raise Later
    s, latex = load_settings(), _latex()
    try:
        around, bare = _round_two(latex, two, s)
        with ms.bending(_bend(latex, two, s) if bare else None):
            return {"filled": [{k: r[k] for k in ("piece", "fill_mm3", "left")} for r in _room_done(around, pieces, bare, say)]}
    except Later:
        return {"later": True}


def job_autosplit(pieces, next_id, frame, settings, two=None):
    latex = _latex()
    progress("Looking for more cuts")
    around, bare = _round_two(latex, two, settings)
    with ms.bending(_bend(latex, two, settings) if bare else None):
        return ms.suggest_more_cuts(around, pieces, next_id, max_pieces=int(settings.get("auto_max_pieces", 6)),
                                    draft_deg=float(settings.get("draft_deg", 2.0)), frame=frame)


def job_base_preview(v):
    """The base on its own, for display while you set it up."""
    latex = _latex()
    path = os.path.join(PREVIEW_DIR, "BASE.stl")
    h = float(v.get("height", 0))
    if h <= 0:
        return {"url": None}
    auto = v.get("reach") == "auto"
    slab = v.get("shape") == "slab"
    if auto and slab:
        key = (STATE.get("latex_rev"), STATE.get("name"))
        if STATE.get("reach_key") != key:
            STATE["reach_auto"], STATE["reach_key"] = ms.auto_reach(latex), key
        reach = STATE["reach_auto"]
    else:
        reach = 0.0 if auto else float(v.get("reach") or 0)
    obj = ms.make_base(latex, h, float(v.get("flare", 0)), v.get("shape", "outline"), float(v.get("margin", 5)), preview=True, reach=reach,
                       widen=float(v.get("widen", 0)), reach_auto=auto and not slab)
    if not slab:
        reach = round(float(obj.get("reach", reach)), 1)
    co, tris = ms._world_tris(obj)
    ms._remove(obj)
    ms._write_stl(path, co, tris)
    STATE["base_rev"] = STATE.get("base_rev", 0) + 1
    return {"url": f"/api/preview/BASE.stl?rev={STATE['base_rev']}", "reach": reach, "auto": auto,
            "cover": None if auto else round(ms.base_cover(latex, reach), 3)}


def _show_in_folder(path):
    """Open Explorer at the file's folder with the file picked out."""
    if os.name == "nt":
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])


def job_save_model():
    """The model as it is now (sized, turned, with its base) as an STL in the
    scan's folder, to print or use somewhere else."""
    latex = _latex()
    co, tris = ms._world_tris(latex)
    path = os.path.join(STATE["folder"], STATE["name"] + " - model.stl")
    ms._write_stl(path, co, tris)
    return {"path": path, "file": os.path.basename(path)}


def _mask_saved(latex):
    """The mask area chosen on this scan last time, if it still fits it."""
    m = _read_json(os.path.join(STATE["folder"], "paint_mask.json"), {}) or {}
    if not m.get("field"):
        return None
    try:
        _, n = paint_mask.screen_ids(*ms._world_tris(latex))
    except Exception:
        return None
    return {"nv": n, "field": m["field"], "splits": m.get("splits") or ""} if m.get("nv") == n else None


def job_mask_save(nv, field, name=None, splits=""):
    """Keep the chosen area with the scan, so it comes back next time."""
    folder = os.path.join(OUT_ROOT, folder_name(name)) if name else STATE["folder"]
    if not folder or not os.path.isdir(folder):
        return {}
    with open(os.path.join(folder, "paint_mask.json"), "w", encoding="utf-8") as f:
        json.dump({"nv": int(nv), "field": field or "", "splits": splits or ""}, f)
    return {"saved": True}


def job_mask_features(nv, field_b64, feature_mm=None):
    """Raised bumps (eyes, say) inside the painted area, to cut out as the
    openings: each with its signed distance field, in the screen's corner numbering."""
    latex = _latex()
    progress("Looking for raised features")
    co, tris = ms._world_tris(latex)
    sid, n = paint_mask.screen_ids(co, tris)
    if int(nv) != n:
        raise RuntimeError("The scan changed. Paint the area again.")
    area = paint_mask.field_from_b64(field_b64, co, tris) < 0
    found = paint_mask.find_raised(co, tris, float(feature_mm) if feature_mm else None, area=area)
    out = []
    ok = sid >= 0
    for f in found:
        d = np.full(n, paint_mask.OUT, dtype=np.float32)
        d[sid[ok]] = f["dist"][ok]
        out.append({"center": [round(float(x), 2) for x in f["center"]], "normal": [round(float(x), 4) for x in f["normal"]],
                    "width_mm": round(f["width_mm"], 1), "raised_mm": round(f["raised_mm"], 2), "cut": f["cut"], "dist": paint_mask.to_b64(d)})
    return {"features": out, "nv": n}


def job_paint_mask(nv, field_b64, settings, splits_b64=""):
    """Build the paint mask from the chosen area: saved as
    "<name> - paint mask.stl" and ".3mf" (dome up, ready to slice) in the scan's folder."""
    latex = _latex()
    t0 = time.time()
    progress("Making the paint mask")
    co, tris = ms._world_tris(latex)
    _, n = paint_mask.screen_ids(co, tris)
    if int(nv) != n:
        raise RuntimeError("The scan changed. Paint the area again.")
    co, tris = paint_mask.screen_mesh(co, tris, splits_b64)  # with the finer detail added round the mask's edge
    field = paint_mask.field_from_list(field_b64, len(co))
    V, F, info = paint_mask.build(co, tris, field, thickness=float(settings["mask_t_mm"]), gap=float(settings["mask_gap_mm"]),
                                  fine_edge=bool(settings.get("mask_fine_edge", True)), smooth=bool(settings.get("mask_smooth", True)),
                                  lip_mm=float(settings.get("mask_lip_mm", 6)) if settings.get("mask_lip", True) else 0,
                                  lip_t_mm=float(settings.get("mask_lip_t_mm", 1.6)))
    job_mask_save(nv, field_b64, splits=splits_b64)
    progress("Saving the paint mask")
    folder, name = STATE["folder"], STATE["name"] + MASK_FILES
    M = paint_mask.print_pose(V, F, info.get("layer_corners"))
    P = V @ M[:3, :3].T + M[:3, 3]
    ms._write_stl(os.path.join(folder, name + ".stl"), P, F)
    ms.write_3mf(os.path.join(folder, name + ".3mf"), [("Paint mask", P, F)], settings["bed_mm"], arrange=True)
    ms._write_stl(os.path.join(PREVIEW_DIR, "MASK.stl"), V, F)
    STATE["mask_rev"] = STATE.get("mask_rev", 0) + 1
    progress("Done")
    dims = P.max(0) - P.min(0)
    info.update(files=[{"name": name + ".3mf", "size": os.path.getsize(os.path.join(folder, name + ".3mf"))},
                       {"name": name + ".stl", "size": os.path.getsize(os.path.join(folder, name + ".stl"))}],
                print_mm=[round(float(x), 1) for x in dims], fits_plate=sp.fits([float(x) for x in dims], _printer(settings))[0],
                url=f"/api/preview/MASK.stl?rev={STATE['mask_rev']}", seconds=round(time.time() - t0, 1))
    return info


def _printer(settings):
    return (float(settings["bed_mm"]), float(settings.get("bed_d_mm") or settings["bed_mm"]), float(settings["bed_h_mm"]))


def _parts_report(co, cuts, vol, peg_out=0.0):
    parts = sp.part_sizes(co, cuts, vol, peg_out)
    for p in parts:
        p["fits"], p["over"] = sp.fits(p["dims"], vol)
    return parts


def _seam_cards(cards, said=False, latex=None, settings=None):
    """The cards as solids: [(card, info, what the screen sent)]. said: one that
    can't be made comes back as (None, {"error"}) for the screen to say so.
    latex, settings: other than the open model and the saved settings."""
    latex = latex or _latex()
    s = dict(load_settings(), **(settings or {}))
    out = []
    for c in cards or []:
        try:
            card, info = seam.solid(latex, c, width=float(s["seam_w_mm"]), thick=float(s["seam_t_mm"]), gap=float(s["seam_gap_mm"]),
                                    rim_w=float(s["seam_rim_w_mm"]), rim_t=float(s["seam_rim_t_mm"]))
        except RuntimeError as e:
            if not said:
                raise RuntimeError(f"Seam card {len(out) + 1}: {e}")
            card, info = None, {"error": str(e)}
        out.append((card, info, c))
    return out


def job_seam_preview(cards):
    """The seam cards in place against the model, for the view."""
    # only the card that changed is worked out again
    s, had, now = load_settings(), STATE.get("seam_seen") or {}, {}
    base = [STATE.get("name"), STATE.get("latex_rev"), {k: s[k] for k in SEAM_KEYS}]
    co_all, tri_all, infos, off = [], [], [], 0
    for c in cards or []:
        key = json.dumps([base, c])
        if key not in had:
            card, info, _ = _seam_cards([c], True)[0]
            if card is not None and not info.get("normal"):
                info = dict(info, **seam.faces(_latex(), card, info))  # what the mother mold could catch on, now it goes round the flap
            had[key] = (None, None, info) if card is None else (*ms._world_tris(card), info)
            if card is not None:
                ms._remove(card)
        co, tris, info = now[key] = had[key]
        infos.append(info)
        if co is not None:
            co_all.append(co)
            tri_all.append(tris + off)
            off += len(co)
    STATE["seam_seen"] = now
    STATE["seam_rev"] = STATE.get("seam_rev", 0) + 1
    if not co_all:
        return {"url": None, "cards": infos}
    ms._write_stl(os.path.join(PREVIEW_DIR, "SEAM.stl"), np.vstack(co_all), np.vstack(tri_all))
    return {"url": f"/api/preview/SEAM.stl?rev={STATE['seam_rev']}", "cards": infos}


def job_seam_suggest(cuts=None):
    """Where the seam cards go. cuts: the mother mold's, [{point, normal}], for
    the other places those cards could go (seam.spots)."""
    if cuts is not None:
        progress("Looking for a side the mother mold comes off past")
        s = load_settings()
        return seam.spots(_latex(), [(c["point"], c["normal"]) for c in cuts], width=float(s["seam_w_mm"]), thick=float(s["seam_t_mm"]), gap=float(s["seam_gap_mm"]))
    progress("Checking whether the skin needs a seam card")
    return seam.suggest(_latex())


def job_seam_save(cards, open_folder=False):
    """Each card laid flat for printing, as "<name> - seam card N.stl"."""
    made = _seam_cards(cards)
    if not made:
        raise RuntimeError("Place a seam card first.")
    folder = STATE["folder"]
    for f in os.listdir(folder):
        if " - seam card" in f and f.lower().endswith(".stl"):
            os.remove(os.path.join(folder, f))
    files = []
    for k, (card, info, c) in enumerate(made, 1):
        pts, tris = seam.lay_flat(card, info["out"], info.get("normal"))
        name = f"{STATE['name']} - seam card {k}.stl" if len(made) > 1 else f"{STATE['name']} - seam card.stl"
        ms._write_stl(os.path.join(folder, name), pts, tris)
        files.append({"file": name, "size": [round(float(x), 1) for x in pts.max(0)], "closed": not ms._open_edges(card.data)})
        ms._remove(card)
    if open_folder:
        _show_in_folder(os.path.join(folder, files[0]["file"]))
    return {"files": files, "folder": folder}


# The mold advisor. What was measured is kept with the scan (advice.json), so
# opening it again or changing a choice doesn't measure it again; a scan that
# was sized, turned or changed since gets measured afresh. The limits changed on
# the Mold tab are the person's own and stay in Documents, clear of updates.
def _limits_file():
    return os.path.join(OUT_ROOT, "mold limits.json")


def _advisor_data():
    """The facts and limits in use, with the products picked for the open scan."""
    own = _read_json(_limits_file(), {})
    kept = (_read_json(os.path.join(STATE["folder"], "advice.json"), {}) if STATE.get("folder") else None) or {}
    return advisor.with_products(advisor.load_data(own if isinstance(own, dict) else {}), kept.get("picks"))


def advisor_options():
    d = _advisor_data()
    names = lambda g: [{"id": k, "name": v if isinstance(v, str) else v["name"]} for k, v in d[g].items()]  # noqa: E731
    return {"castings": names("castings"), "originals": names("originals"), "defaults": advisor.DEFAULTS, "checked": d["checked"],
            "limits": [dict(v, id=k) for k, v in d["limits"].items()]}


@_one_at_a_time
def advisor_limits(v):
    """Change limits ({id: number}), or put them all back with {"reset": true}."""
    if v.get("reset"):
        _write_json(_limits_file(), {})
        return advisor_options()
    d = advisor.load_data()
    own = _read_json(_limits_file(), {}) or {}
    for k, x in (v.get("limits") or {}).items():
        bad = advisor.bad_limit(d, k, x)
        if bad:
            raise RuntimeError(bad)
        own[k] = float(x)
        if own[k] == float(d["limits"][k]["value"]):
            del own[k]
    os.makedirs(OUT_ROOT, exist_ok=True)
    _write_json(_limits_file(), own)
    return advisor_options()


# The person's own prices are kept the same way, and win over the built-in ones.
def _prices_file():
    return os.path.join(OUT_ROOT, "mold prices.json")


def _own_prices():
    own = _read_json(_prices_file(), {})
    return own if isinstance(own, dict) else {}


@_one_at_a_time
def mold_prices(v=None):
    """Every price in use. v: {"set": {"key", "product", "amount", "unit", "price"}},
    {"reset": key} to go back to the built-in price, or {"reset": true} for all of them."""
    names, own = estimate.names(advisor.load_data()), _own_prices()
    if v:
        r = v.get("set")
        if r:
            if r.get("key") not in names:
                raise RuntimeError("Pick a material from the list.")
            c = estimate.own_container(r)
            own[r["key"]] = {"product": c["product"], "amount": float(r["amount"]), "unit": r["unit"], "price": c["price"], "read": time.strftime("%Y-%m-%d")}
        elif v.get("reset") is True:
            own = {}
        else:
            own.pop(v.get("reset"), None)
        os.makedirs(OUT_ROOT, exist_ok=True)
        _write_json(_prices_file(), own)
    built_in, now = estimate.load_prices(), estimate.load_prices(own)
    return {"prices": [{"key": k, "name": n, "own": own.get(k) if now.get(k, [{}])[0].get("own") else None, "built_in": built_in.get(k) or []} for k, n in names.items()],
            "units": [{"id": k, "name": estimate.UNIT_WORD.get(k, k)} for k in estimate.UNITS]}


def _printed_now(latex, s, data):
    """What the shell and the mold box took as built, for the methods they still fit: {method: {"shell" | "box": size}}."""
    out, built = {}, _built(STATE["folder"])
    b = built.get("shell") or {}
    if b.get("printed") and b.get("inputs"):
        now = _shell_inputs(latex, {}, s)
        if not sheet.changes(b["inputs"], {k: now[k] for k in ("model", "skin")}) and sheet.same({k: v for k, v in b["inputs"]["settings"].items() if k in now["settings"]}, now["settings"]):
            for k in advisor.BRUSHED:
                if not sheet.other_skin(b["inputs"].get("skin"), k, data):
                    out[k] = {"shell": b["printed"]}
    b = built.get("box") or {}
    if b.get("printed") and b.get("inputs") and not sheet.changes(b["inputs"], _box_inputs(latex, b["box"]["spec"], s)):
        out[b["box"]["spec"]["method"]] = {"box": b["printed"]}
    # a plaster mold goes by its own pieces: as built, else as last shown
    seen, made = STATE.get("box_seen"), out.get(plaster.METHOD)
    info, size = (b["box"], b["printed"]) if made else (seen["info"], seen["printed"]) if seen and seen["inputs"]["spec"]["method"] == plaster.METHOD and \
        seen["info"].get("ready") and not sheet.changes(seen["inputs"], _box_inputs(latex, seen["inputs"]["spec"], s)) else (None, None)
    if info:
        kg = sum(p["kg"] for p in _box_pours(info["spec"], info["pours_mm3"], data))
        out.setdefault(plaster.METHOD, {})["plaster"] = {"kg": kg, "mm3": size["mm3"], "mm2": size["mm2"]}
    return out


def _advice_key(latex, s, lim):
    return ["places 8", measure.VERSION] + measure.signature(latex) + [s[k] for k in ("draft_deg", "auto_max_pieces", "pour_from", "vent_d_mm", "vent_min_mm3", "pour_d_mm")] + \
        _keep_key() + \
        [lim[k] for k in ("thin_mm", "detail_mm", "detail_share", "relief_flat", "relief_height", "rigid_ok", "plaster_catch_mm", "plaster_pieces", "box_seat_mm", "slit_latex", "slit_urethane", "slit_silicone", "gaps_many")]


def _advice_skin(latex, s, lim):
    """What the mother mold was judged round: the skin planned on an original,
    and what its rubber edges depend on when it is made in halves (None: the scan itself)."""
    if not _skin_mm(latex):
        return None
    c = _skin(latex)
    return [_skin_mm(latex), _spouts(latex), "edges 4", c["thickness_mm"], c["clearance_mm"]] + [s.get(k) for k in FLANGE_KEYS + ("bed_mm", "bed_d_mm", "bed_h_mm")] + \
        [lim[k] for k in sorted(lim) if k.startswith(TWO_LIMITS)]


def _advice_edged(latex, s):
    """For measure.mother: the skin with its rubber edges along a cut it gives."""
    def edged(cut):
        got = _edged(latex, {"point": cut["point"], "normal": cut["normal"], "line": "shape", **({"more": cut["more"]} if cut.get("more") else {})}, s)
        if got.get("why"):
            raise RuntimeError(got["why"])
        return bpy.data.objects[got["name"]], got["plan"]["bend"]
    edged.works = _seams_work(latex, s)
    return edged


def _advice_outer(latex):
    """The outside of the planned skin for the advisor, or None: a finished skin, or a mesh too broken for one."""
    outer = _outer_or_scan(latex)[0]
    return None if outer is latex else outer


def _measured(latex):
    """The advisor's measurements of this model, if it ran and nothing changed since."""
    kept = _read_json(os.path.join(STATE["folder"], "advice.json"), {}) or {}
    lim = {k: v["value"] for k, v in _advisor_data()["limits"].items()}
    return kept["measures"] if kept.get("measures") and kept.get("key") == _advice_key(latex, load_settings(), lim) else None


def _cast_choice():
    """What this scan's piece is cast in, and the thickness given for a finished skin (None: the usual one)."""
    v = _read_json(os.path.join(STATE["folder"], CAST_FILE), {})
    v = v if isinstance(v, dict) else {}
    mm = v.get("rubber_mm")
    return {"casting": v["casting"] if v.get("casting") in _advisor_data()["castings"] else advisor.DEFAULTS["casting"],
            "rubber_mm": float(mm) if isinstance(mm, (int, float)) and not isinstance(mm, bool) and 0 <= mm <= casting.RUBBER_MAX_MM else None}


def _cast_of(latex, given=None):
    """The finished cast: its volume without rubber, spouts and vents, and what fills the mold with them (None when the mesh is open)."""
    finished = _skin(latex)["model"] != skin.ORIGINAL
    usual = advisor.skin_thickness("latex", max(latex.dimensions), _advisor_data())
    given = _cast_choice()["rubber_mm"] if given is None else given
    mm = (usual if given is None else given) if finished else 0.0
    out = {"finished": finished, "rubber_mm": mm, "rubber_usual": usual, "cast_mm3": None, "fill_mm3": None}
    if _open_edge_count(latex):
        return out
    co, tris = ms._world_tris(latex)
    sps = _spouts(latex)
    key = f"{zlib.crc32(co.tobytes())}|{zlib.crc32(np.asarray(tris).tobytes())}|{mm}|{json.dumps(sps)}"
    if STATE.get("cast_made", {}).get("key") != key:
        STATE["cast_made"] = {"key": key, "mm3": casting.volume_mm3(*ms.solid(latex), sps, mm)}
    v = STATE["cast_made"]["mm3"]
    return dict(out, cast_mm3=v, fill_mm3=v + casting.spouts_mm3(casting.inside(sps, mm)))


def job_cast(v=None):
    """What the finished cast weighs in each casting material, for the whole
    cast: the screen takes a silicone insert off. v changes the choice:
    {"casting": id, "rubber_mm": number, or null for the usual thickness}."""
    latex, data, v = _latex(), _advisor_data(), v or {}
    now = _cast_choice()
    if "casting" in v:
        now["casting"] = advisor.check_inputs(data, {"casting": v["casting"]})["casting"]
    if "rubber_mm" in v:
        now["rubber_mm"] = casting.check_rubber(v["rubber_mm"])
    if v:
        _write_json(os.path.join(STATE["folder"], CAST_FILE), now)
    c = _cast_of(latex, now["rubber_mm"])
    kg = lambda k: None if c["cast_mm3"] is None or data["castings"][k].get("hollow") else advisor.cast_kg(c["cast_mm3"], k, data)  # noqa: E731
    return dict(c, casting=now["casting"], materials=[{"id": k, "name": m["name"], "kg": kg(k), "hollow": bool(m.get("hollow")), "density": m["density_g_cc"]["value"],
                                                       "note": m["density_g_cc"].get("note")} for k, m in data["castings"].items()])


def job_advise(inputs=None, peek=False, insert=None):
    """The ways to mold the loaded model, best first. With peek, only if it was
    measured before and hasn't changed since (else no methods)."""
    latex = _latex()
    data = _advisor_data()
    path = os.path.join(STATE["folder"], "advice.json")
    kept = _read_json(path, {}) or {}
    s = load_settings()
    lim = {k: v["value"] for k, v in data["limits"].items()}
    key = _advice_key(latex, s, lim)
    same, round_ = kept.get("key") == key and kept.get("measures"), _advice_skin(latex, s, lim)
    if peek and not same:
        return {"methods": []}
    if peek and kept.get("skin") != round_:  # only the mother mold is judged anew, so the screen asks for it by itself
        return {"methods": [], "again": True, "inputs": advisor.check_inputs(data, dict(kept.get("inputs") or {}, casting=_cast_choice()["casting"]))}
    inp = advisor.check_inputs(data, inputs or dict(kept.get("inputs") or {}, casting=_cast_choice()["casting"]))
    if inputs and inp["casting"] != _cast_choice()["casting"]:  # one choice, wherever it is changed
        _write_json(os.path.join(STATE["folder"], CAST_FILE), dict(_cast_choice(), casting=inp["casting"]))
    if same:
        m, places = kept["measures"], kept.get("places") or {}
        if kept.get("skin") != round_:
            outer = _advice_outer(latex)
            m["mother"], places["mother"] = measure.mother(outer or latex, s, lim, places["upright"][0], m["stretch"], others=places["cuts"] if outer else None, progress=progress, edged=_advice_edged(latex, s) if outer else None, fill=_room_done,
                                                             original=latex, gaps=_gaps_of(latex))
            m["mother"]["on_skin"] = outer is not None
    else:
        outer = _advice_outer(latex)
        m = measure.measure(latex, s, lim, progress, _gaps_of(latex), outer, _advice_edged(latex, s) if outer else None, fill=_room_done)
        places = m.pop("places")
    c = _cast_of(latex)
    out = advisor.advise(dict(m, cast_mm3=c["cast_mm3"], fill_mm3=c["fill_mm3"]), inp, data, original=_skin(latex)["model"] == skin.ORIGINAL, insert_mm3=ins.displaced_mm3(ins.spec_from(insert)) if insert else 0.0)
    if not peek:
        _write_json(path, {"key": key, "skin": round_, "measures": m, "places": places, "inputs": inp, "picks": out["picks"], "given": moldlog.snapshot(out, data)})
    estimate.add_to(out, data, estimate.load_prices(_own_prices()), s, _skin(latex)["model"] == skin.ORIGINAL, _printed_now(latex, s, data),
                    round(ins.silicone_ml(ins.spec_from(insert)) / 1000, 2) if insert else None)
    try:
        kept = _results().read()["results"]
        out["similar"] = moldlog.similar(m, kept, data["limits"], STATE["name"], now=measure.VERSION)
        out["by_product"] = moldlog.by_product(moldlog.similar(m, kept, data["limits"], STATE["name"], most=None, now=measure.VERSION), kept, data)
    except RuntimeError:  # the results can't be read; the Results panel says so
        out["similar"], out["by_product"] = [], {}
    out["places"] = places
    return out


# How real molds turned out, kept in Documents, "mold results.json"
def _results():
    return moldlog.Store(OUT_ROOT)


def _scan_kept(name):
    return os.path.isfile(os.path.join(OUT_ROOT, folder_name(name), "scan.stl"))


def results_all():
    """Every result, newest first, where its measurements stand, and the limit changes they call for."""
    d, data = _results().read(), _advisor_data()
    names = lambda g: {k: v["name"] for k, v in data[g].items()}  # noqa: E731
    rows = [dict(r, standing=moldlog.standing(r, measure.VERSION, _scan_kept)) for r in d["results"]]
    return {"results": sorted(rows, key=lambda r: r["created"], reverse=True),
            "proposals": moldlog.proposals(d["results"], data, d.get("dismissed"), measure.VERSION), "changes": d.get("changes") or [],
            "names": {"methods": names("materials"), "examples": {k: v["example"] for k, v in data["materials"].items()},
                      "mothers": names("mothers"), "castings": names("castings"), "seams": moldlog.SEAMS, "outcomes": moldlog.OUTCOMES,
                      "failures": moldlog.FAILURES},
            "products": _products_known(d["results"], data), "max_photos": moldlog.MAX_PHOTOS, "again": remeasure_state(),
            "seams_for": {k: moldlog.SEAMS_FOR[moldlog.kind(k)] for k in data["materials"]}}


def _products_known(results, data):
    """The products to pick from for each material: {method: {"listed": [...], "own": [typed before, newest first]}}."""
    out = {k: {"listed": [p["name"] for p in m.get("base", m).get("products") or []], "own": []} for k, m in data["materials"].items()}
    seen = set()
    for r in sorted(results, key=lambda r: r["created"], reverse=True):
        k = r["result"]["method"]
        key, name = moldlog.product_key(r["result"].get("product"), data["materials"][k]) if k in out else ("", "")
        if key.startswith("own ") and (k, key) not in seen:
            seen.add((k, key))
            out[k]["own"].append(name)
    return out


def _photos_sent(data):
    """The new photos of a result, as the screen sends them: [(JPEG, small JPEG)]."""
    try:
        return [tuple(base64.b64decode(p[k], validate=True) for k in ("full", "small")) for p in data.get("photos") or []]
    except (KeyError, TypeError, ValueError):
        raise RuntimeError("The photos did not arrive whole. Try again.")


def job_result_new(fields, scan, inputs=None, photos=()):
    """A new result for the open scan, with its measurements and the advice it
    was last given (worked out now if it never was), and the skin planned for it."""
    if scan != STATE["name"]:
        raise RuntimeError("Another scan is open now. Go back to its tab, then save.")
    data = _advisor_data()
    moldlog.check(fields, data)  # say what's missing before measuring anything
    if not job_advise(None, True)["methods"]:
        job_advise(inputs)
    kept = _read_json(os.path.join(STATE["folder"], "advice.json"), {}) or {}
    given = kept.get("given") or moldlog.snapshot(advisor.advise(kept["measures"], kept["inputs"], data), data)
    context = {"scan": STATE["name"], "app": APP_VERSION, "measure_version": measure.VERSION, "measures": kept["measures"], "advice": given}
    planned = _skin(_latex())
    if planned["model"] == skin.ORIGINAL:
        context["planned"] = {k: planned[k] for k in ("material", "thickness_mm", "clearance_mm")}
    return _results().save(fields, data, context, photos=photos)


def results_op(data, busy):
    op = data.get("op")
    if op == "save" and not data.get("id"):
        rid = busy(job_result_new, data.get("fields") or {}, data.get("scan"), data.get("inputs"), _photos_sent(data))["id"]
        return dict(results_all(), saved=rid)
    if op == "save":
        _results().save(data.get("fields") or {}, _advisor_data(), rid=data["id"], photos=_photos_sent(data), drop=[str(x) for x in data.get("drop") or []])
        return dict(results_all(), saved=data["id"])
    if op == "remeasure":
        return remeasure_start(data.get("ids"))
    if op == "remeasure_stop":
        return remeasure_stop()
    if op == "delete":
        _results().delete(data.get("id"))
        return results_all()
    if op in ("accept", "dismiss"):
        with moldlog.LOCK:  # the change must still be the one that was shown
            p = next((p for p in results_all()["proposals"] if p["limit"] == data.get("limit") and p["to"] == data.get("to")), None)
            if p is None:
                raise RuntimeError("The results have changed since this was suggested. Look at the new suggestion.")
            if op == "accept":
                advisor_limits({"limits": {p["limit"]: p["to"]}})
                _results().accepted(p)
            else:
                _results().dismiss(p)
        return results_all()
    raise RuntimeError("Unknown results request.")


# When the way of measuring changed (measure.VERSION), the scans behind older
# results can be measured again. That runs in a Blender of its own like a build,
# a scan at a time, and each scan's numbers are kept as soon as they are there,
# beside the recorded ones. Stopping loses only the scan it is on.
AGAIN = {"job": None, "lock": threading.Lock()}


def remeasure_state():
    j = AGAIN["job"]
    return {k: j[k] for k in ("state", "done", "total", "scan", "failed", "problem")} if j else None


def remeasure_start(ids=None):
    """Measure the scans behind older results again: these, or all that have not been tried yet."""
    with AGAIN["lock"]:
        if AGAIN["job"] and AGAIN["job"]["state"] == "running":
            return remeasure_state()
        items = {}
        for r in _results().read()["results"]:
            at = moldlog.standing(r, measure.VERSION, _scan_kept)
            if (r["id"] in ids and at in ("older", "changed")) if ids else at == "older":
                m = {k: r["measures"][k] for k in ("dims", "area_mm2", "volume_mm3", "closed")}
                items.setdefault(json.dumps([r["scan"], m, r.get("planned")]), {"scan": r["scan"], "folder": os.path.join(OUT_ROOT, folder_name(r["scan"])), "was": m, "planned": r.get("planned"), "ids": []})["ids"].append(r["id"])
        if not items:
            raise RuntimeError("There is no scan here to measure again.")
        s = load_settings()
        pdir = tempfile.mkdtemp(prefix="again-", dir=PREVIEW_DIR)
        j = AGAIN["job"] = {"state": "running", "done": 0, "total": len(items), "scan": "", "failed": 0, "problem": None, "proc": None, "dir": pdir, "items": list(items.values())}
        _write_json(os.path.join(pdir, "job.json"), {"preview_dir": pdir, "args": {"measure_again": j["items"], "settings": {k: v for k, v in s.items() if k != "gnomework_token"},
                                                                                "limits": {k: v["value"] for k, v in _advisor_data()["limits"].items()}}})
    threading.Thread(target=_remeasure_run, args=(j,), daemon=True).start()
    return remeasure_state()


def remeasure_stop():
    with AGAIN["lock"]:
        j = AGAIN["job"]
        if j and j["state"] == "running":
            j["state"] = "stopped"
            if j["proc"] is not None:
                j["proc"].kill()
    return remeasure_state()


def _remeasure_run(j):
    try:
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
        with AGAIN["lock"]:
            if j["state"] != "running":
                return
            proc = j["proc"] = subprocess.Popen(_worker_cmd(os.path.join(j["dir"], "job.json")), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                                stdin=subprocess.DEVNULL, creationflags=flags, text=True, encoding="utf-8", errors="replace")
        for line in proc.stdout:
            line = line.rstrip()
            if line.startswith("@@again "):
                k = int(line.split()[1])
                got = _read_json(os.path.join(j["dir"], f"{k}.json"), {}) or {}
                _results().measured(j["items"][k]["ids"], measure.VERSION, APP_VERSION, got.get("measures"), got.get("why"))
                j["done"], j["failed"] = k + 1, j["failed"] + (not got.get("measures"))
            elif line.startswith("@@scan "):
                j["scan"] = j["items"][int(line.split()[1])]["scan"]
            else:
                print("  [measure again]", line, flush=True)
        proc.wait()
        with AGAIN["lock"]:
            if j["state"] == "running":
                whole = j["done"] == j["total"]
                j.update(state="done" if whole else "failed", problem=None if whole else "Measuring stopped before it finished. What was measured is kept. Try again for the rest.")
    except Exception as e:
        traceback.print_exc()
        if j["proc"] is not None:
            j["proc"].kill()
        j.update(state="failed", problem=str(e))
    finally:
        j["proc"] = None
        shutil.rmtree(j["dir"], ignore_errors=True)


def _alike(was, latex):
    """Whether this is the model a result was measured on. Its area leaves out
    what lies inside the model since measure.VERSION 3, and its volume counts
    that once since 5: results from before counted more."""
    co, tris = ms._world_tris(latex)
    dims, areas = [float(x) for x in np.ptp(co, axis=0)], [float(ms._tri_data(co, tris, every=every)[2].sum()) for every in (False, True)]
    return any(moldlog.same_model(was, dims, ms._tri_volume(*solid), area) for solid in (ms.solid(latex), (co, tris)) for area in areas)


def _measured_again(item, settings, limits):
    """In a Blender of its own: the measurements of the model a result was
    recorded with, from the scan as it was prepared or as it came. The scan's
    folder is only read."""
    why = "The scan could not be read."
    for f in ("prepared.stl", "scan.stl"):
        path = os.path.join(item["folder"], f)
        if not os.path.isfile(path):
            continue
        bpy.ops.wm.read_factory_settings(use_empty=True)
        try:
            bpy.ops.wm.stl_import(filepath=path)
            latex = bpy.context.selected_objects[0]
            latex.name = "LATEX"
            bpy.context.view_layer.objects.active = latex
            grow = _tiny_scale(float(max(latex.dimensions)))
            if grow != 1:
                _apply_matrix(latex, Matrix.Scale(grow, 4))
            _settle(latex)
            alike = _alike(item["was"], latex)
        except Exception:
            traceback.print_exc()
            continue
        if not alike:
            why = "The scan was sized, turned or changed after this result was recorded."
            continue
        outer = None
        if item.get("planned"):  # its mother mold went round the skin planned then
            try:
                outer = skin.make(latex, skin.grown(item["planned"]))[0]
            except RuntimeError:  # the mesh has holes: by the model itself, as the advice does
                pass
        m = measure.measure(latex, settings, limits, outer=outer)
        m.pop("places", None)
        return {"measures": m}
    return {"why": why}


def _measure_again_worker(a):
    for k, item in enumerate(a["measure_again"]):
        print(f"@@scan {k}", flush=True)
        try:
            got = _measured_again(item, a["settings"], a["limits"])
        except Exception:  # one scan that will not measure does not stop the rest
            traceback.print_exc()
            got = {"why": "The scan could not be measured."}
        _write_json(os.path.join(PREVIEW_DIR, f"{k}.json"), got)
        print(f"@@again {k}", flush=True)
    return {"ok": True}


# ------------------------------------------------------------ build sheets
# What the last shell and mold box of a scan were built from is kept in its
# folder (built.json), so the sheet can say when the parts are out of date.
BUILT_FILE = "built.json"
SHEETS = {}  # the sheets made since GnomeShell started, for their windows: {id: sheet}
SHELL_KEYS = ("wall_mm", "bottom_trim_mm", "pour_extend_mm", "pour_flare_deg", "shell_style", "test_slice_mm", "test_slice_style", "test_slice_at",
              "test_slice_band", "test_slice_whole", "bed_mm", "bed_d_mm", "bed_h_mm", "split_big_pieces", "piece_room", "peg_d_mm", "peg_len_mm", "peg_clear_mm")
BOX_KEYS = ("hole_d_mm", "holes_per_corner", "hole_edge_mm", "channel_pairs", "pair_gap_mm")
CONTOUR_KEYS = ("contour_mm", "strip_w_mm", "strip_t_mm", "notch_gap_mm", "foot_mm", "bump_r_mm", "stand_h_mm", "stand_wall_mm", "stand_lift_mm")
TWO_LIMITS = "flange_"  # and the limits by these names, for a two-piece skin
SEAM_KEYS = ("seam_t_mm", "seam_w_mm", "seam_gap_mm", "seam_rim_w_mm", "seam_rim_t_mm")


def _shape_key(latex):
    """One shape from another, the same before and after a trip through a file:
    triangles, size, middle, spread and volume."""
    co, tris = ms._world_tris(latex)
    cen, _, area = ms._tri_data(co, tris, every=True)
    w = np.asarray(area) / float(np.sum(area))
    mid = w @ cen
    return [len(tris)] + [round(float(x), 3) for x in (*np.ptp(co, axis=0), *(mid - co.min(0)), *np.sqrt(w @ (cen - mid) ** 2))] + [round(float(ms._tri_volume(co, tris)))]


def _shell_inputs(latex, args, settings):
    """Everything a shell depends on, to compare later."""
    two = args.get("two_piece") or None
    keys = SHELL_KEYS + (CONTOUR_KEYS if str(settings.get("shell_style")).upper() == "CONTOUR" else BOX_KEYS) + (SEAM_KEYS if args.get("seam_cards") else ()) + \
        (FLANGE_KEYS if two else ())
    return json.loads(json.dumps({
        "model": _shape_key(latex), "skin": _skin(latex), "spouts": _spouts(latex),
        "cuts": [[[c["point"], c["normal"], c.get("scope") or []] for c in args.get("cuts") or []],
                 [[p.get("pull"), p.get("order")] for p in args.get("pieces") or []], args.get("frame")],
        "insert": args.get("insert") or None, "seam_cards": args.get("seam_cards") or [],
        **({"flap_room": {"relief_mm": _flap_relief()}} if _flap_cards(latex, args.get("seam_cards")) else {}),
        "two_piece": two and {"point": two["point"], "normal": two["normal"], **(dict({"line": "shape"}, **({"keep_off": _keep_key()} if STATE.get("keep_off") else {})) if _follows(two) else {}), **({"more": seams.more(two)} if seams.more(two) else {}), "limits": {k: v["value"] for k, v in _advisor_data()["limits"].items() if k.startswith(TWO_LIMITS)}},
        "settings": {k: settings.get(k) for k in keys}}))


def _box_inputs(latex, spec, settings):
    data = _advisor_data()
    return json.loads(json.dumps({
        "model": _shape_key(latex), "spouts": _spouts(latex), "spec": _box_of(spec).check(spec, data),
        "settings": {k: settings.get(k) for k in ("pour_d_mm", "vent_d_mm", "vent_min_mm3", "bed_mm", "bed_d_mm", "bed_h_mm", "split_big_pieces", "peg_d_mm", "peg_len_mm", "peg_clear_mm")},
        "limits": {k: v["value"] for k, v in data["limits"].items() if k.startswith(("box_", "block_", "relief_") + (("plaster_key", "plaster_catch", "plaster_dam", "plaster_air") if _box_of(spec) is plaster else ()))}}))


def _printed_size(parts):
    """The volume and surface of printed parts, [(points, triangles)], for what they take to print."""
    return {"mm3": round(sum(abs(float(ms._tri_volume(co, t))) for co, t in parts)), "mm2": round(sum(float(np.sum(ms._tri_data(co, t)[2])) for co, t in parts))}


def _built_keep(kind, inputs, summary, parts, **more):
    path = os.path.join(summary["folder"], BUILT_FILE)
    had = _read_json(path, {}) or {}
    had[kind] = dict(more, inputs=inputs, parts=parts, pieces=summary["pieces"], plates=len(summary["plates"]), split=summary["split_pieces"],
                     order=summary["order"], built_at=summary["built_at"], scan_dims=summary["scan_dims"], box=summary.get("box"))
    _write_json(path, had)


def _built(folder):
    """The last shell and mold box still in the scan's folder: {"shell", "box"}.
    A build from before built.json is read from the last build kept."""
    had = _read_json(os.path.join(folder, BUILT_FILE), {}) or {}
    last = last_build(folder)
    if last and not last.get("slices_only"):
        kind = "box" if last.get("box") else "shell"
        if (had.get(kind) or {}).get("built_at", "") < last.get("built_at", ""):
            skip = ("rubber", "plaster", "catch", "air", "original", "insert", "pour")
            had[kind] = {"parts": [p.get("label") or part_label(p["name"]) for p in last["previews"] if p.get("kind") not in skip], "pieces": last["pieces"],
                         "plates": len(last.get("plates") or []), "split": last.get("split_pieces") or [], "order": last.get("order") or [], "built_at": last["built_at"],
                         "scan_dims": last.get("scan_dims"), "box": last.get("box"), "channels": 0, "insert": last.get("insert"), "skin": last.get("skin")}
    for kind, f in (("shell", "shell.3mf"), ("box", BOX_FILES + ".3mf"), ("hand", f"{STATE['name']}{SHIM_FILES}s.3mf")):
        if had.get(kind):
            had[kind]["file"] = f
            if not os.path.isfile(os.path.join(folder, f)):
                del had[kind]
    return had


def _off_order(order):
    """"1 and 2, then 3": how the shell's pieces come off."""
    by = {}
    for o in order or []:
        n = re.match(r"SHELL_(\d+)", o["name"])
        if n and n.group(1) not in by.setdefault(o["order"], []):
            by[o["order"]].append(n.group(1))
    return ", then ".join(" and ".join(v) for _, v in sorted(by.items())) if len(by) > 1 else ""


def job_sheet(v):
    """The build sheet of one method for the open scan. v: the method, the
    advisor's choices, and what the screen holds that the engine doesn't."""
    latex, data, method = _latex(), _advisor_data(), v.get("method")
    if v.get("scan") not in (None, STATE["name"]):
        raise RuntimeError("Another scan is open now. Go back to its tab, then make the sheet.")
    advice = job_advise(v.get("inputs"), True)
    if not advice["methods"]:
        advice = job_advise(v.get("inputs"))
    s, args = load_settings(), v.get("shell")
    x = next((q for q in advice["methods"] if q["id"] == method), None)
    if x is None:
        raise RuntimeError("Pick a method from the list.")
    built, dims = _built(STATE["folder"]), [round(q, 1) for q in latex.dimensions]
    ctx = {"name": STATE["name"], "skin": _skin(latex), "spouts": _spouts(latex), "webs": int(latex.get("webs", 0)), "webs_placed": int(v.get("webs") or 0),
           "seam_cards": v.get("seam_cards") or [], "pieces": len((args or {}).get("pieces") or []),
           "mother_pieces": {k: n for k, n in (v.get("mother_pieces") or {}).items() if k == "printed" and type(n) is int and 0 < n < 1000}}
    shell = built.get("shell")
    if shell and method in advisor.BRUSHED:
        had = (shell.get("inputs") or {}).get("seam_cards") or []
        ctx["seam_cards"] = ctx["seam_cards"] or had  # a card isn't kept on the screen once the scan is closed; the build remembers
        now = _shell_inputs(latex, dict(args or {}, seam_cards=ctx["seam_cards"]), s)
        if not args:
            now.pop("cuts"), now.pop("insert"), now.pop("two_piece")
        plan = (shell.get("inputs") or shell).get("skin")
        ctx["shell"] = dict(shell, standing=sheet.other_skin(plan, method, data) or sheet.standing(shell, dict(now, dims=dims)), order=_off_order(shell.get("order")))
    want = (args or {}).get("insert")
    if want:
        fresh = shell and shell.get("insert") and sheet.same((shell.get("inputs") or {}).get("insert"), want)
        ctx["insert"] = dict(shell["insert"] if fresh else {"silicone_l": round(ins.silicone_ml(ins.spec_from(want)) / 1000, 2)},
                             displaced_mm3=ins.displaced_mm3(ins.spec_from(want)))
    two = (args or {}).get("two_piece")
    if two and method in advisor.BRUSHED and _skin(latex).get("material") == method:
        ctx["two"] = _two_seen(latex, two, s)
    if method in advisor.BRUSHED:
        ctx["hand"], ctx["hand_built"] = _hand_now(latex, v, args or {}, s, method, built.get("hand"))
    if method in BOXED:
        spec = v.get("box") if (v.get("box") or {}).get("method") == method else {"method": method}
        now, box, seen = _box_inputs(latex, spec, s), built.get("box"), STATE.get("box_seen")
        if box and box["box"]["spec"]["method"] == method:
            ctx["box_built"] = dict(box, standing=sheet.standing(box, dict(now, dims=dims)))
        elif box:
            ctx["box_other"] = box["box"]["material"]
        b = ctx.get("box_built")
        if b and b["standing"]["state"] != "old":
            ctx["box"] = dict(b["box"], built=True)
        elif seen and not sheet.changes(seen["inputs"], now):
            ctx["box"] = dict(seen["info"], built=False)
        elif method == plaster.METHOD and v.get("box"):  # its pieces, dams and plaster are counted, never guessed from the cuts
            try:
                ctx["box"] = dict(job_box_preview(spec), built=False)
            except RuntimeError as e:
                ctx["box_trouble"] = str(e)
        if ctx.get("box") and ctx["box"].get("pours_mm3"):  # the waste may have been changed under Limits since
            ctx["box"]["pours"] = _box_pours(spec, ctx["box"]["pours_mm3"], data)
            if ctx["box"].get("steps_mix"):
                ctx["box"]["steps"] = plaster.with_mix(ctx["box"]["steps_mix"], ctx["box"]["pours"])
        ctx["plain_kind"] = "face" if advice["relief"] else "halves" if x["seam"]["id"] == "two_piece" else "block"
        ctx["plain_steps"] = moldbox.steps({"kind": ctx["plain_kind"], "screws": None, "rods": [], "guide": x["seam"]["id"] == "slit"}, {})
    data = advisor.with_products(data, advice["picks"])
    sid = v.get("id") if v.get("id") in SHEETS else uuid.uuid4().hex[:12]  # the same sheet again, once its pictures are made
    old, compared = SHEETS.get(sid) or {}, v.get("compare") or {}
    out = dict(sheet.make(advice, method, data, ctx), app=APP_VERSION, folder=STATE["folder"], scan=STATE["name"],
               rev=old.get("rev", 0) + 1, pending=bool(v.get("pending")), progress=None, at=time.time(), photo=_sheet_photo(STATE["name"], method),
               compare={"data": compared["data"]} if str(compared.get("data") or "").startswith("data:image/") else None,
               picture=v.get("picture") if str(v.get("picture") or "").startswith("data:image/") else None,
               pieces_picture=v.get("pieces_picture") if str(v.get("pieces_picture") or "").startswith("data:image/") else None, pieces_mother=v.get("pieces_mother"))
    SHEETS[sid] = out
    for k in list(SHEETS)[:-30]:
        del SHEETS[k]
    return {"id": sid}


def _sheet_photo(name, method):
    """The photo of the newest result recorded for this scan with this method: {"data", "date"}, or None."""
    try:
        store = _results()
        for r in sorted(store.read()["results"], key=lambda r: r["created"], reverse=True):
            if r.get("scan") == name and r["result"]["method"] == method and r.get("photos"):
                path = store.photo(r["id"], r["photos"][0]["id"])
                if path:
                    with open(path, "rb") as f:
                        return {"data": "data:image/jpeg;base64," + base64.b64encode(f.read()).decode("ascii"), "date": r["created"]}
    except (RuntimeError, OSError):
        pass  # the results can't be read: the sheet does without
    return None


def sheet_progress(v):
    """What the app's window says about the pictures it is still making for a sheet."""
    d = SHEETS.get(v.get("id"))
    if d:
        d.update(progress=str(v.get("text") or "")[:300] or None, pending=not v.get("done"), at=time.time())
    return {"ok": bool(d)}


def sheet_state(sid):
    d = SHEETS.get(sid)
    return {"gone": True} if not d else {"rev": d["rev"], "pending": d["pending"], "progress": d["progress"], "quiet_s": round(time.time() - d["at"])}


def sheet_data(sid):
    d = SHEETS.get(sid)
    return dict({k: x for k, x in d.items() if k != "folder"}, id=sid) if d else {"gone": True}


def _hand_now(latex, v, args, s, method, built):
    """The hand-laid mother molds counted for this method: ({mother: its numbers}, the shims saved last). From
    the Hand-laid mother mold panel or the preview, whichever was shown, while nothing they depend on changed."""
    seen, out, had = STATE.get("hand_seen") or {}, {}, None
    if _skin(latex).get("material") in (None, method) and args:
        hand = {"pieces": args.get("pieces"), "seam_cards": v.get("seam_cards"), "two_piece": args.get("two_piece")}
        for k, q in seen.items():
            if sheet.same(q["inputs"], _hand_inputs(latex, dict(hand, mother=k), s)):
                out[k] = q["info"]
        if built and built.get("hand"):
            k = built["hand"]["mother"]
            had = dict(built, standing=sheet.standing(built, _hand_inputs(latex, dict(hand, mother=k), s)))
            if had["standing"]["state"] == "current":
                out[k] = built["hand"]
    shot = v.get("hand")  # what the preview of this method showed last: the screen sends it only while it still holds
    if isinstance(shot, dict) and shot.get("mother") in handlaid.MOTHERS and shot["mother"] not in out:
        out[shot["mother"]] = shot
    return out, had


def sheet_page(sid):
    """The sheet's page with its contents in it, so it is whole as soon as it opens."""
    with open(os.path.join(WEB, "sheet.html"), encoding="utf-8") as f:
        page = f.read()
    return page.replace("/*SHEET*/null", json.dumps(dict(sheet_data(sid), id=sid)).replace("<", "\\u003c"))


def sheet_pdf(v):
    """Save a sheet as a PDF in the scan's folder, printed by the browser that shows the app."""
    d = SHEETS.get(v.get("id"))
    if not d:
        raise RuntimeError("This sheet is from before GnomeShell restarted. Make it again on the Mold tab.")
    exe, k = _app_browser(), max(0, min(len(d["sheets"]) - 1, int(v.get("k") or 0)))
    s = d["sheets"][k]
    if not exe:
        raise RuntimeError("Microsoft Edge was not found. Press Print and pick Save as PDF.")
    name = f"{d['scan']} - build sheet - {s['method']['name'].lower()}.pdf"
    units = v.get("units") if v.get("units") in ("mm", "cm", "in") else "mm"
    with tempfile.TemporaryDirectory(prefix="gnomesheet_", ignore_cleanup_errors=True) as tmp:
        made = os.path.join(tmp, "sheet.pdf")
        cmd = [exe, "--headless=new", "--disable-gpu", "--no-first-run", "--no-pdf-header-footer", f"--user-data-dir={os.path.join(tmp, 'profile')}",
               "--virtual-time-budget=8000", f"--print-to-pdf={made}", f"http://127.0.0.1:{v['port']}/sheet/{v['id']}?k={k}&units={units}{'' if v.get('pictures', True) else '&pics=0'}"]
        if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() == 0:
            cmd.insert(1, "--no-sandbox")
        try:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=60,
                           creationflags=0x08000000 if os.name == "nt" else 0)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if not os.path.isfile(made) or not os.path.getsize(made):
            raise RuntimeError("The PDF could not be saved. Press Print and pick Save as PDF.")
        path = os.path.join(d["folder"], name)
        try:
            shutil.copyfile(made, path)
        except OSError:
            raise RuntimeError(f"{name} could not be replaced. Close it if it is open, then save again.")
    if v.get("open", True):
        _show_in_folder(path)
    return {"file": name, "path": path}


def _web_list(webs):
    t = float(load_settings().get("web_t_mm", 1.0))
    return [(w, float(w.get("thick") or t)) for w in (webs or [])]


def job_web_find():
    progress("Looking for gaps")
    return {"webs": _gaps_of(_latex())}


def job_web_click(point, look):
    progress("Finding the best angle for the gap")
    r = gapweb.best_for_point(_latex(), point, look)
    if not r:
        raise RuntimeError("There is no closed-in gap there to fill. Click in the middle of a gap you can see through, "
                           "like between the legs, with the model turned so you look straight through it.")
    return r


def job_web_preview(webs):
    """The webs in place, for the view (each one on its own, not joined yet)."""
    latex = _latex()
    co_all, tri_all, infos, off = [], [], [], 0
    for w, t in _web_list(webs):
        try:
            obj, info = gapweb.web_solid(latex, w["point"], float(w["az"]), float(w["tilt"]), t)
        except RuntimeError as e:
            infos.append({"error": str(e)})
            continue
        co, tris = ms._world_tris(obj)
        ms._remove(obj)
        co_all.append(co)
        tri_all.append(tris + off)
        off += len(co)
        infos.append(info)
    STATE["web_rev"] = STATE.get("web_rev", 0) + 1
    if not co_all:
        return {"url": None, "webs": infos}
    ms._write_stl(os.path.join(PREVIEW_DIR, "WEB.stl"), np.vstack(co_all), np.vstack(tri_all))
    return {"url": f"/api/preview/WEB.stl?rev={STATE['web_rev']}", "webs": infos}


def job_spout_preview(v):
    latex = _latex()
    obj, top = ms.spout_solid(latex, v["point"], v.get("dir") or (0, 0, 1), float(v.get("d", 20)), float(v.get("h", 30)))
    co, tris = ms._world_tris(obj)
    ms._remove(obj)
    ms._write_stl(os.path.join(PREVIEW_DIR, "SPOUT.stl"), co, tris)
    STATE["spout_rev"] = STATE.get("spout_rev", 0) + 1
    return {"url": f"/api/preview/SPOUT.stl?rev={STATE['spout_rev']}"}


def job_pour_check(settings=None):
    """Where air gets stuck in the pour, and the spouts that would fix it:
    a vent at the top of each air pocket, a pour spout when there's no good
    way in, and a check of every spout already on the model (does it point
    up, does its end clear the pour line, does it run into the model)."""
    latex = _latex()
    s = load_settings()
    s.update({k: v for k, v in (settings or {}).items() if k in DEFAULT_SETTINGS})
    progress("Finding where air gets stuck")
    co, tris = ms.outside(latex)
    tris = np.asarray(tris)
    have = _spouts(latex)
    pour_from = str(s.get("pour_from", "base"))
    vmin = float(s["vent_min_mm3"])
    sug, info = pour.suggest(co, tris, have, pour_from, float(s["vent_d_mm"]), float(s["vent_h_mm"]), vmin,
                             float(s["pour_d_mm"]), float(s["pour_h_mm"]), bool(s.get("vent_rise")))
    # the map: every pocket big enough to matter (a fifth of what gets a vent, and more than a couple of cells)
    small = max(2.5 * info["cell"] ** 3, 0.2 * vmin)
    show = [k for k, p in enumerate(info["pockets"]) if p["volume"] >= small]
    tco, ttris = pour.trap_surface(co, tris, info, show)
    STATE["air_rev"] = STATE.get("air_rev", 0) + 1
    url = None
    if len(ttris):
        ms._write_stl(os.path.join(PREVIEW_DIR, "AIR.stl"), tco, ttris)
        url = f"/api/preview/AIR.stl?rev={STATE['air_rev']}"
    from mathutils.bvhtree import BVHTree
    tree = BVHTree.FromPolygons([tuple(x) for x in co], [tuple(t) for t in tris])
    checks = [dict(pour.spout_check(x, co, tris, have, pour_from, tree), kind=x.get("kind", "pour"), d=x.get("d"), h=x.get("h"))
              for x in have]
    pockets = [{"top": info["pockets"][k]["top"], "volume": round(info["pockets"][k]["volume"])} for k in show]
    return {"suggested": sug, "pockets": pockets, "air_url": url, "air_mm3": round(sum(p["volume"] for p in pockets)),
            "open_area_mm2": round(info["open_area"]), "pour_from": pour_from, "spouts": checks, "cell": round(info["cell"], 2)}


def job_split_plan(cuts=None, suggest=False):
    """How the model sits in the printer, and the parts these cuts (or the
    suggested ones) would make."""
    latex = _latex()
    settings = load_settings()
    vol = _printer(settings)
    co, tris = ms._world_tris(latex)
    peg_out = float(settings["peg_len_mm"]) if settings.get("pegs_on", True) and settings.get("peg_style") != "dowel" else 0.0
    if suggest:
        progress("Finding cuts that fit your printer")
        cuts = sp.suggest(latex, vol, float(settings["peg_d_mm"]), peg_out=peg_out)
    cuts = cuts or []
    dims = [round(float(x), 1) for x in np.ptp(co, axis=0)]
    fit, over = sp.fits(dims, vol)
    return {"cuts": cuts, "parts": _parts_report(sp.edge_points(co, tris), cuts, vol, peg_out) if cuts else [], "dims": dims, "fits": fit, "over": over,
            "printer": list(vol), "lo": [round(float(x), 1) for x in co.min(0)], "hi": [round(float(x), 1) for x in co.max(0)]}


def job_cut_check(cuts):
    """Before a build: the cuts that only just touch a bit of the scan (a flat
    bit or the tip of a bump), which can leave a piece that isn't closed, and
    how far to move each one to be clear of it."""
    outer, spouts = _outer_or_scan(_latex())
    co, tris = ms.outside(outer)
    tris = np.asarray(tris)
    risky = {}
    for c in cuts or []:
        key = c.get("id")
        if key in risky:
            continue
        got = sp.graze_check(co, tris, c["point"], c["normal"], c.get("scope") or [])
        if got:
            risky[key] = dict(got, id=key, normal=[float(x) for x in c["normal"]])
    return {"risky": list(risky.values()), "spouts": pour.cut_through_spouts(cuts, spouts)}


SPLIT_PARTS = "split parts"  # the last Split and save parts, kept for Send parts to printers


def job_split(cuts, open_folder=False, save=True):
    """Cut the model into the parts, with pegs and holes (or dowel pins, or
    none, as Settings say), and save each one, and the parts set out on
    printer plates as 3MFs. With save off, the parts are only made for the
    view (Pull the parts apart)."""
    latex = _latex()
    settings = load_settings()
    if not cuts:
        raise RuntimeError("Add a cut first, or press Suggest cuts.")
    t0 = time.time()
    progress("Splitting the model")
    report = {}
    vol = _printer(settings)
    peg_d = float(settings["peg_d_mm"])
    parts = sp.split_model(latex, cuts, vol, peg_d, float(settings["peg_len_mm"]), float(settings["peg_clear_mm"]),
                           report=report, progress=progress, pegs_on=bool(settings.get("pegs_on", True)),
                           peg_count=int(settings.get("peg_count", 1)), peg_style=str(settings.get("peg_style", "round")))
    folder = STATE["folder"]
    for f in os.listdir(folder) if save else []:
        if f.startswith(STATE["name"] + " - part ") and f.lower().endswith((".stl", ".3mf")):  # "Gnome - part 2" is a name too
            os.remove(os.path.join(folder, f))
    # bottom part first, then up
    parts.sort(key=lambda o: (round(float(ms._world_tris(o)[0][:, 2].min()) / 5), float(ms._world_tris(o)[0][:, 0].min())))
    out, keep = [], []
    for f in os.listdir(PREVIEW_DIR):
        if f.startswith("PART_"):
            os.remove(os.path.join(PREVIEW_DIR, f))
    STATE["split_rev"] = STATE.get("split_rev", 0) + 1
    rev = STATE["split_rev"]
    name = STATE["name"]
    for k, o in enumerate(parts, 1):
        co, tris = ms._world_tris(o)
        fname = f"{name} - part {k}.stl"
        if save:
            ms._write_stl(os.path.join(folder, fname), co, tris)
        ms._write_stl(os.path.join(PREVIEW_DIR, f"PART_{k}.stl"), co, tris)
        dims = [round(float(x), 1) for x in np.ptp(co, axis=0)]
        fx, fy = sp._footprint(co[::max(1, len(co) // 20000)], vol=vol)
        fit, over = sp.fits((fx, fy, dims[2]), vol)
        out.append({"file": fname if save else None, "dims": [round(fx, 1), round(fy, 1), dims[2]], "fits": fit, "over": over,
                    "closed": not ms._open_edges(o.data), "url": f"/api/preview/PART_{k}.stl?rev={rev}"})
        keep.append((f"Part {k}", co - np.array([0.0, 0.0, co[:, 2].min()]), tris, None))
        ms._remove(o)
    # dowel pins: where they go for the view, standing in a row for printing
    pins = report.get("pins") or []
    pins_url = pins_file = None
    if pins:
        r = peg_d / 2
        co, tris = sp.pin_meshes(pins, r)
        ms._write_stl(os.path.join(PREVIEW_DIR, "PART_pins.stl"), co, tris)
        pins_url = f"/api/preview/PART_pins.stl?rev={rev}"
        co, tris = sp.pin_meshes(pins, r, laid_out=True)
        if save:
            pins_file = f"{name} - part dowel pins.stl"
            ms._write_stl(os.path.join(folder, pins_file), co, tris)
        keep.append(("Dowel pins", co, tris, None))
    plates = []
    if save:
        plates = _part_plates(folder, name, keep, vol)
        _keep_print_parts(folder, keep, SPLIT_PARTS)
    if save and open_folder and out:
        _show_in_folder(os.path.join(folder, out[0]["file"]))
    progress("Done")
    return {"parts": out, "pegs": report.get("pegs", 0), "no_room": report.get("no_room", []),
            "too_thin": report.get("too_thin", []), "pins": len(pins), "pins_url": pins_url, "pins_file": pins_file,
            "joined": report.get("joined", 0), "nudged_mm": report.get("nudged_mm", 0), "open_parts": report.get("open_parts", 0),
            "plates": plates, "folder": folder, "seconds": round(time.time() - t0)}


def _part_plates(folder, name, items, vol):
    """The split parts set out on plates the size of the printer, each plate
    saved as a 3MF ready to slice. Returns the file names."""
    W, D, H = vol
    got = {n: (co, tris) for n, co, tris, _ in items}
    plan = ms.plan_plates([(n, co) for n, co, _, _ in items], W, D, H)
    files = []
    for k, pl in enumerate(plan, 1):
        named = []
        for it in pl:
            co, tris = got[it["name"]]
            named.append((it["name"], co @ ms._turn_z(it["turn"]).T + np.array(it["off"]), tris))
        fname = f"{name} - part plate {k}.3mf" if len(plan) > 1 else f"{name} - part plate.3mf"
        ms.write_3mf(os.path.join(folder, fname), named, W, arrange=False, keep=True)
        files.append(fname)
    return files


def job_pour(extend_mm, flare_deg):
    latex, _ = _outer_or_scan(_latex())  # the collar carries on from the outside of the skin
    path = os.path.join(PREVIEW_DIR, "POUR.stl")
    if float(extend_mm) <= 0:
        return {"url": None}
    obj = ms.make_pour_extension(latex, float(extend_mm), float(flare_deg), 1.0)
    co, tris = ms._world_tris(obj)
    ms._remove(obj)
    keep = co[tris].min(axis=1)[:, 2] < float(ms._world_tris(latex)[0][:, 2].min()) + 0.5
    ms._write_stl(path, co, tris[keep])  # only the collar, for display
    STATE["pour_rev"] = STATE.get("pour_rev", 0) + 1
    return {"url": f"/api/preview/POUR.stl?rev={STATE['pour_rev']}"}


def run_job(fn, *args):
    """Hand work to Blender's main thread and wait for it."""
    box = {"done": threading.Event()}
    JOBS.put((fn, args, box))
    box["done"].wait()
    if "error" in box:
        raise RuntimeError(box["error"])
    return box["result"]


# ------------------------------------------------------------ build queue
# Builds run one at a time in a Blender of their own, so the window stays free
# to work on other scans (each in its own tab) while a shell builds. A build
# waits its turn in the queue; it works from the scan as saved in its folder
# (prepared.stl and prep.json, kept up to date as you go) and its own copy of
# the cuts and settings.

BUILDS = {"jobs": [], "next": 1, "lock": threading.Lock(), "wake": threading.Event()}
WORKER_FLAG = "--build-worker"
IS_WORKER = WORKER_FLAG in sys.argv


def _build_public(j):
    out = {k: j.get(k) for k in ("id", "name", "state", "progress", "error", "slices_only", "send", "box", "queued_at", "started_at")}
    ahead = [x for x in BUILDS["jobs"] if x["state"] in ("queued", "running")]
    out["place"] = next((k for k, x in enumerate(ahead) if x is j), None)  # 0: building now
    if j["state"] == "done":
        out["result"] = j.get("result")
    return out


def builds_list():
    with BUILDS["lock"]:
        return [_build_public(j) for j in BUILDS["jobs"]]


def builds_waiting():
    return any(j["state"] in ("queued", "running") for j in BUILDS["jobs"])


def job_snapshot(path):
    """The scan as it is now (sized, turned, trimmed...) for a queued build, so
    changing it afterwards doesn't change a build that's waiting its turn."""
    latex = _latex()
    co, tris = ms._world_tris(latex)
    ms._write_stl(path, co, tris)
    return _spouts(latex), _skin(latex)


def build_enqueue(args, snap):
    """Queue a build of the scan open now. A build of the same scan that hasn't
    started yet is brought up to date instead of queued twice. snap(path) saves
    the scan as it is now and gives back its spouts and planned skin."""
    name, folder = STATE.get("name"), STATE.get("folder")
    if not STATE.get("latex") or not folder:
        raise RuntimeError("Load a scan first.")
    whole = not args.get("box") and not args.get("slices_only") and args.get("send") in (None, False, "shell")
    if whole and args.get("insert") and str((args.get("settings") or {}).get("shell_style")).upper() == "CONTOUR":
        raise RuntimeError(ms.INSERT_NEEDS_BOX)  # said now, not minutes into the build
    with BUILDS["lock"]:
        send = args.get("send") or False  # "test" or "shell": a send, not a build
        if send and any(j["name"] == name and j["state"] == "running" and j.get("send") == send for j in BUILDS["jobs"]):
            # A second click would slice and queue the same test slices again, maybe on another printer.
            what = {"shell": "shell", "box": "mold box", "flange": "flange", "shims": "shims"}.get(send, "test slices")
            raise RuntimeError(f"This scan's {what} {'is' if send in ('shell', 'box', 'flange') else 'are'} being sent now. Wait for that to finish; "
                               "it says which printers' queues they went in.")
        same = next((j for j in BUILDS["jobs"] if j["name"] == name and j["state"] == "queued" and (j.get("send") or False) == send
                     and j.get("box") == bool(args.get("box"))), None)
        bid = same["id"] if same else BUILDS["next"]
        pdir = os.path.join(PREVIEW_DIR, f"build-{bid}")
        os.makedirs(pdir, exist_ok=True)
        spouts, plan = snap(os.path.join(pdir, "scan.stl"))
        if same:
            same.update(args=args, spouts=spouts, skin=plan, slices_only=bool(args.get("slices_only") or send), queued_at=time.time())
            j = same
        else:
            j = {"id": bid, "name": name, "folder": folder, "state": "queued", "progress": "Waiting its turn",
                 "args": args, "spouts": spouts, "skin": plan, "slices_only": bool(args.get("slices_only") or send), "send": send, "box": bool(args.get("box")), "queued_at": time.time(),
                 "started_at": None, "error": None, "result": None, "proc": None}
            BUILDS["next"] += 1
            BUILDS["jobs"].append(j)
        # finished builds of this scan are done with; only the newest one counts
        BUILDS["jobs"] = [x for x in BUILDS["jobs"] if x is j or x["name"] != name or x["state"] in ("queued", "running")
                          or (x.get("send") or False) != send]
        out = _build_public(j)
    BUILDS["wake"].set()
    return out


def build_cancel(bid):
    with BUILDS["lock"]:
        j = next((x for x in BUILDS["jobs"] if x["id"] == bid), None)
        if j is None:
            return {"ok": True}
        if j["state"] == "queued":
            j.update(state="cancelled", progress="")
        elif j["state"] == "running":
            j["cancel"] = True
            if j.get("proc") is not None:
                try:
                    j["proc"].kill()
                except Exception:
                    pass
        else:  # finished: the window has seen it, forget it
            BUILDS["jobs"].remove(j)
    return {"ok": True}


def builds_stop():
    """The build running now goes with this engine: left on its own, it would write
    into the scan's folder beside the engine that takes over."""
    for j in list(BUILDS["jobs"]):
        proc = j.get("proc")
        if j["state"] == "running":
            j["cancel"] = True
            if proc is not None:
                try:
                    proc.kill()
                    proc.wait(5)
                except Exception:
                    traceback.print_exc()


def _worker_cmd(job_path):
    blender = getattr(bpy.app, "binary_path", "") or ""
    me = os.path.abspath(__file__)
    if blender and os.path.basename(blender).lower().startswith("blender"):
        return [blender, "-b", "--factory-startup", "--python", me, "--", WORKER_FLAG, job_path]
    return [sys.executable, me, WORKER_FLAG, job_path]  # Blender as a Python module (tests)


def _run_build(j):
    pdir = os.path.join(PREVIEW_DIR, f"build-{j['id']}")
    os.makedirs(pdir, exist_ok=True)
    job_path = os.path.join(pdir, "job.json")
    args = dict(j["args"])
    if isinstance(args.get("settings"), dict):  # the worker reads the GnomeWork token from settings.json, not a temp file
        args["settings"] = {k: v for k, v in args["settings"].items() if k != "gnomework_token"}
    _write_json(job_path, {"name": j["name"], "preview_dir": pdir, "url_dir": f"build-{j['id']}", "args": args,
                           "scan": os.path.join(pdir, "scan.stl"), "spouts": j.get("spouts") or [], "skin": j.get("skin") or {}})
    flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
    proc = subprocess.Popen(_worker_cmd(job_path), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, creationflags=flags, text=True, encoding="utf-8", errors="replace")
    j["proc"] = proc
    if j.get("cancel"):
        proc.kill()
    for line in proc.stdout:
        line = line.rstrip()
        if line.startswith("@@progress "):
            j["progress"] = line[len("@@progress "):]
        print("  [build " + str(j["id"]) + "]", line, flush=True)
    proc.wait()
    res = _read_json(os.path.join(pdir, "result.json"), None)
    if j.get("cancel"):
        j.update(state="cancelled", progress="Stopped")
    elif res is None:
        j.update(state="failed", error="The build stopped before it finished. Try again; if it keeps happening, send the GnomeShell.log in your Temp folder.")
    elif res.get("error"):
        j.update(state="failed", error=res["error"])
    else:
        j.update(state="done", result=res, progress="Done")
        if not j.get("send"):
            try:
                keep_build(j["name"], j["folder"], res, pdir)
            except Exception:
                traceback.print_exc()  # the build is still there to see now; it just won't open again later
    j["proc"] = None
    j.pop("args", None)


def _build_loop():
    while True:
        BUILDS["wake"].wait(1.0)
        BUILDS["wake"].clear()
        with BUILDS["lock"]:
            j = next((x for x in BUILDS["jobs"] if x["state"] == "queued"), None)
            if j is None or any(x["state"] == "running" for x in BUILDS["jobs"]):
                continue
            j.update(state="running", progress="Starting", started_at=time.time())
        try:
            _run_build(j)
        except Exception as e:
            traceback.print_exc()
            j.update(state="failed", error=str(e), proc=None)
        BUILDS["wake"].set()  # the next one, if any


def worker_main(job_path):
    """A build in a Blender of its own (see the build queue above)."""
    global PREVIEW_DIR
    job = _read_json(job_path, {})
    shutil.rmtree(PREVIEW_DIR, ignore_errors=True)  # made on import; this build has its own
    PREVIEW_DIR = job["preview_dir"]
    out = os.path.join(PREVIEW_DIR, "result.json")
    try:
        a = job["args"]
        if a.get("measure_again"):
            _write_json(out, _measure_again_worker(a))
            sys.stdout.flush()
            os._exit(0)
        progress("Opening the scan")
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.wm.stl_import(filepath=job["scan"])
        latex = bpy.context.selected_objects[0]
        latex.name = "LATEX"
        bpy.context.view_layer.objects.active = latex
        STATE.update(latex=latex.name, name=job["name"], folder=os.path.join(OUT_ROOT, job["name"]))
        if job.get("spouts"):
            latex["spouts"] = json.dumps(job["spouts"])
        latex["skin"] = json.dumps(job.get("skin") or {})
        STATE["keep_off"] = (a.get("look") or a).get("keep_off") or []  # as they lie on the scan this works from
        if a.get("look"):
            res = _pieces_look(latex, a["look"])
        elif a.get("send") == "shell":
            res = job_send_shell(a["settings"])
        elif a.get("send") == "parts":
            res = job_send_parts(a["settings"])
        elif a.get("send") == "box":
            res = job_send_box(a["settings"])
        elif a.get("send") == "flange":
            res = job_send_flange(a["settings"])
        elif a.get("send") == "shims":
            res = job_send_shims(a["settings"])
        elif a.get("box"):
            res = job_box_build(a["box"], a["settings"])
        elif a.get("send"):
            res = job_send_test(a["cuts"], a["settings"], a.get("pieces"), a.get("frame"), a.get("seam_cards"))
        else:
            res = job_build(a["cuts"], a["settings"], a.get("pieces"), a.get("frame"), bool(a.get("slices_only")),
                            a.get("insert"), a.get("seam_cards"), a.get("two_piece"))
        for p in res.get("previews", []):
            p["url"] = p["url"].replace("/api/preview/", f"/api/preview/{job['url_dir']}/", 1)
        _write_json(out, res)
    except Exception as e:
        traceback.print_exc()
        _write_json(out, {"error": str(e) or e.__class__.__name__})
    sys.stdout.flush()
    os._exit(0)


# ----------------------------------------------------- piece previews
# The finished pieces of a mold, to look at before anything is built (see
# pieces.py). One at a time, in a Blender of its own beside the build queue, so
# neither the window nor a build waits for it: first a rough look, then the good
# one. Its files stay in folders of their own under the temp folder. What was
# worked out is kept until the model or something it depends on changes.
PIECES = {"jobs": [], "next": 1, "lock": threading.Lock(), "scan": None}
PIECES_KEPT = 12
PIECES_LIMITS = ("box_", "block_", "relief_", "flange_", "plaster_") + handlaid.LIMITS


def _pieces_key(shape, args, spouts, limits):
    s = args["settings"]
    keep = {k: v for k, v in args.items() if k not in ("settings", "scan")}
    keys = [k for k in SHELL_KEYS if not k.startswith("test_slice")] + list(BOX_KEYS + CONTOUR_KEYS + FLANGE_KEYS + SEAM_KEYS) + ["draft_deg", "pour_d_mm", "vent_d_mm", "vent_min_mm3"]
    return json.dumps([shape, spouts, keep, {k: s.get(k) for k in keys}, limits], sort_keys=True)


def job_pieces_scan():
    """The model as it is now, for a preview to work from. Written again only when it changed."""
    latex = _latex()
    if _open_edge_count(latex):
        raise RuntimeError("The model has holes in its surface, so its mold cannot be shown. Press Repair mesh on the Scan tab.")
    shape, had = _shape_key(latex), PIECES["scan"]
    if not had or had["shape"] != shape or not os.path.isfile(had["path"]):
        path = os.path.join(PREVIEW_DIR, f"pieces-scan-{uuid.uuid4().hex[:8]}.stl")
        ms._write_stl(path, *ms._world_tris(latex))
        if had:
            pieces_stop()  # it was reading the old one
            _drop_file(had["path"])
        PIECES["scan"] = {"shape": shape, "path": path}
    return shape, PIECES["scan"]["path"], _spouts(latex)


def _pieces_public(j):
    return {k: j.get(k) for k in ("id", "state", "progress", "error", "look", "seconds", "first_s")}


def pieces_start(args):
    """Show a method's pieces: the ones kept if nothing changed, else a new preview in place of the one running."""
    if not STATE.get("latex") or not STATE.get("folder"):
        raise RuntimeError("Load a scan first.")
    if args.get("scan") not in (None, STATE["name"]):
        raise RuntimeError("Another scan is open now. Go back to its tab first.")
    s = load_settings()
    s.update({k: v for k, v in (args.get("settings") or {}).items() if k in s})
    check_settings(s)
    args = dict(args, settings={k: v for k, v in s.items() if k != "gnomework_token"}, keep_off=_keep_places())
    shape, path, spouts = run_job(job_pieces_scan)  # it waits its turn instead of turning away what is pressed next
    key = _pieces_key(shape, args, spouts, {k: v["value"] for k, v in _advisor_data()["limits"].items() if k.startswith(PIECES_LIMITS)})
    with PIECES["lock"]:
        had = next((j for j in PIECES["jobs"] if j["key"] == key and j["state"] in ("running", "done")), None)
        if had:
            PIECES["jobs"].remove(had)
            PIECES["jobs"].append(had)  # the last one used goes last
        _pieces_kill(had)
        if had:
            return _pieces_public(had)
        j = {"id": PIECES["next"], "key": key, "state": "running", "progress": "Starting", "error": None, "look": None, "proc": None, "started": time.time()}
        PIECES["next"] += 1
        j["dir"] = os.path.join(PREVIEW_DIR, f"pieces-{j['id']}")
        os.makedirs(j["dir"])
        _write_json(os.path.join(j["dir"], "job.json"), {"name": STATE["name"], "preview_dir": j["dir"], "url_dir": f"pieces-{j['id']}", "scan": path, "spouts": spouts,
                                                         "skin": {}, "args": {"look": args}})
        PIECES["jobs"].append(j)
        old = [x for x in PIECES["jobs"] if x["state"] != "running"]
        for x in [x for x in old if x["state"] != "done"] + [x for x in old if x["state"] == "done"][:-PIECES_KEPT]:
            PIECES["jobs"].remove(x)
            shutil.rmtree(x["dir"], ignore_errors=True)
    threading.Thread(target=_pieces_run, args=(j,), daemon=True).start()
    return _pieces_public(j)


def _pieces_kill(but=None):
    for j in PIECES["jobs"]:
        if j["state"] == "running" and j is not but:
            j["state"] = "cancelled"
            if j["proc"] is not None:
                j["proc"].kill()


def pieces_stop():
    with PIECES["lock"]:
        _pieces_kill()
    return {"ok": True}


def pieces_state(pid):
    j = next((x for x in PIECES["jobs"] if x["id"] == pid), None)
    return _pieces_public(j) if j else {"id": pid, "state": "gone"}


def _pieces_run(j):
    try:
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
        with PIECES["lock"]:
            if j["state"] != "running":
                return
            proc = j["proc"] = subprocess.Popen(_worker_cmd(os.path.join(j["dir"], "job.json")), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                                stdin=subprocess.DEVNULL, creationflags=flags, text=True, encoding="utf-8", errors="replace")
        for line in proc.stdout:
            line = line.rstrip()
            if line.startswith("@@progress "):
                j["progress"] = line[len("@@progress "):]
            elif line == "@@look":
                j["look"] = _read_json(os.path.join(j["dir"], "look.json"), j["look"])
                j.setdefault("first_s", round(time.time() - j["started"], 1))
            print("  [pieces " + str(j["id"]) + "]", line, flush=True)
        proc.wait()
        res = _read_json(os.path.join(j["dir"], "result.json"), None)
        with PIECES["lock"]:
            if j["state"] == "running":
                bad = "The preview stopped before it finished. Try again." if res is None else res.get("error")
                j.update(state="failed" if bad else "done", error=bad, progress="", seconds=round(time.time() - j["started"], 1))
    except Exception as e:
        traceback.print_exc()
        if j["state"] == "running":
            j.update(state="failed", error=str(e))
    finally:
        j["proc"] = None


def _pieces_tools(J):
    """The build's own steps, for the preview to use, so the two can't disagree."""
    s = J["settings"]

    def planned(o):  # the light copy stands for the model, with the skin this preview is of
        o["spouts"] = json.dumps(J["spouts"])
        o["skin"] = json.dumps({"model": J["model"], "material": J["method"], "thickness_mm": J["thickness_mm"], "clearance_mm": J["clearance_mm"]})
        return o

    def room_done(latex):
        """What the build does about mother mold pieces that hook (_build has the same steps), on the model itself."""
        two = J.get("two") if J["seam"] == "two_piece" else None
        skin_only = _outer(planned(latex))[0]
        outer = _two_outer(latex, two, s)[0] if two else skin_only
        outer, collar = _with_flaps(latex, outer, J.get("placed"), s, bool(two))
        return _with_room(outer, J.get("pieces"), s, collar, bare=skin_only if two else None)[2]
    return dict(J, whole_room=room_done, shell_kw=lambda spouts, two, insert: _shell_kw(s, spouts, two, insert),
                cards_made=lambda o, cards: [card for card, _, _ in _seam_cards(cards, latex=o, settings=s)],
                with_flaps=lambda o, outer, cards, collar: _with_flaps(planned(o), outer, cards, s, collar),
                with_room=lambda outer, collar, voxel, bare=None: _with_room(outer, J.get("pieces"), s, collar, voxel, bare),
                hand_round=lambda o, P=None: _hand_round(planned(o), J.get("two") if J["seam"] == "two_piece" else None, J.get("placed"), s, P),
                hand_room=_hand_room,
                hand_plan=lambda R: _hand_plan(R, J["mother"], J.get("pieces"), s),
                catches=lambda plain, outer: _edge_catches(plain, outer, J.get("pieces") or [], s.get("draft_deg", 2.0)))


def _pieces_look(latex, a):
    """In the preview's own Blender: the pieces, rough and then good, as files for the screen."""
    data, s = _advisor_data(), a["settings"]
    J = _pieces_tools(dict(a, data=data, spouts=_spouts(latex), printer=_printer(s), back=None))
    if a.get("relief") and a["seam"] == "one_piece":
        co, tris = ms._world_tris(latex)
        b = measure._flat_back(co, *ms._tri_data(co, tris), flat=float(data["limits"]["relief_flat"]["value"]))
        J["back"] = None if b is None else [float(x) for x in b[2]]
    if a["method"] in BOXED:
        J["box"] = _box_of(a).check(a.get("box"), data)
    if a["method"] in advisor.BRUSHED and a["seam"] == "two_piece":  # from the model itself, as the build has it, not from the light copy
        J["bend"], line = _bend(latex, J["two"], s), _line(latex, J["two"], s)
        J["line_words"] = line and line["text"]
    rough = len(latex.data.polygons) > 2 * moldpieces.ROUGH
    for rev, most in enumerate((moldpieces.ROUGH, moldpieces.FINE) if rough else (moldpieces.FINE,), 1):
        last = not rough or rev == 2
        J["room_done"] = (lambda: J["whole_room"](latex)) if last else None
        say = progress if not rough else lambda t, w="First look" if not last else "Adding detail": progress(f"{w}: {t[0].lower() + t[1:]}")
        try:
            got = moldpieces.make(latex, J, most, say)
        except Exception:
            if not last:  # the coarse copy may be too coarse for this shape; the good one still has its turn
                traceback.print_exc()
                continue
            raise
        out = []

        def put(pieces):
            for q in pieces:
                raw, lo, hi = moldpieces.pack(q["obj"])
                f = f"{rev}-{q['name']}.bin"  # noqa: B023
                with open(os.path.join(PREVIEW_DIR, f), "wb") as fh:
                    fh.write(raw)
                out.append(dict({k: v for k, v in q.items() if k != "obj"}, url=f"/api/preview/{os.path.basename(PREVIEW_DIR)}/{f}",  # noqa: B023
                                lo=[round(float(x), 2) for x in lo], hi=[round(float(x), 2) for x in hi]))

        def look(rev, **more):
            _write_json(os.path.join(PREVIEW_DIR, "look.json"), dict({"hand": got.get("hand"), "rev": rev, "rough": not last, "pieces": out, "air": got["air"], "notes": got["notes"], "stop": got["stop"], "kind": got["kind"], "size": got["size"]}, **more))  # noqa: B023
            print("@@look", flush=True)
        put(got["pieces"])
        look(rev)
        if last:  # what is too big for the printer, in the parts it is printed in: added once the rest can be seen
            try:
                parts, split = moldpieces.printed(got["pieces"], J, progress)
            except Exception:
                traceback.print_exc()
                parts, split = [], []
            if parts:
                put(parts)
                look(rev + 1, split=split)
        for o in list(bpy.data.objects):
            if o is not latex:
                ms._remove(o)
    return {"ok": True}


def pieces_picture(v):
    """Save a picture of the preview in the scan's folder, beside its other files. Never over an earlier one."""
    raw = str(v.get("picture") or "")
    if not raw.startswith("data:image/png;base64,"):
        raise RuntimeError("There is no picture to save.")
    if not STATE.get("folder") or v.get("scan") != STATE["name"]:
        raise RuntimeError("Another scan is open now. Go back to its tab, then save the picture.")
    base = folder_name(f"{STATE['name']} - {v.get('title') or 'mold pieces'}")
    path, k = os.path.join(STATE["folder"], base + ".png"), 1
    while os.path.exists(path):
        k += 1
        path = os.path.join(STATE["folder"], f"{base} {k}.png")
    with open(path, "wb") as f:
        f.write(base64.b64decode(raw.split(",", 1)[1]))
    if v.get("open"):
        _show_in_folder(path)
    return {"file": os.path.basename(path), "path": path}


# ----------------------------------------------------------------- updates
# New versions go to the public GitHub repo's main branch, with version.json
# saying which version it is. The app checks that file once when it opens.
# Update downloads the branch as a zip straight away, busy or not, and keeps it
# in memory. Once nothing is running it's written over this folder and the new
# engine starts in this one's place, so a build or a save never runs on a mix
# of old and new files, or gets cut off by the restart.
UPDATE_REPO = "physare/gnomeshell"
UPDATE_BRANCH = "main"
APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UPDATE = {"checked": 0, "info": None, "staged": None, "waiter": None}
APPLY_LOCK = threading.Lock()      # one hand writes the new files
DOWNLOAD_LOCK = threading.Lock()   # one Update at a time
QUIET_S = 2.0       # nothing running and nothing saved for this long before restarting
HOLD_S = 90.0       # how long a window's "don't restart yet" lasts without being said again
TAKEOVER_S = 120.0  # a new engine that hasn't taken over by now isn't coming
SKIP_ON_UPDATE = {"README.md", "NEXT.md", "mockups", "version.json", ".gitattributes", ".gitignore"}


def _ver(v):
    try:
        return tuple(int(x) for x in str(v).lstrip("vV").split("."))
    except ValueError:
        return (0,)


def _fetch(url, timeout=8):
    req = urllib.request.Request(url, headers={"User-Agent": "GnomeShell-updater", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def update_check(force=False):
    # a found update is remembered for an hour; "nothing new" only for a minute, so a reopened window looks again
    keep = 3600 if (UPDATE["info"] or {}).get("newer") else 60
    if not force and UPDATE["info"] and time.time() - UPDATE["checked"] < keep:
        return UPDATE["info"]
    info = {"current": APP_VERSION, "newer": False}
    try:
        v = json.loads(_fetch(f"https://raw.githubusercontent.com/{UPDATE_REPO}/{UPDATE_BRANCH}/version.json?t={int(time.time())}") or b"{}")
        latest = str(v.get("version") or "")
        tag = str(v.get("tag") or "")
        info.update(latest=latest, notes=str(v.get("notes") or "")[:2000], newer=_ver(latest) > _ver(APP_VERSION),
                    tag=tag if re.fullmatch(r"v[0-9][0-9.]*", tag) else "")
    except Exception as e:  # offline, or GitHub didn't answer: no update, no fuss
        info["error"] = str(e)
    UPDATE.update(checked=time.time(), info=info)
    print(f"  Update check: running {APP_VERSION}, latest {info.get('latest', '?')}" + (f" ({info['error']})" if info.get("error") else ""), flush=True)
    return info


def update_install():
    """Download the newer version and line it up. Nothing is written here; see
    _restart_when_free."""
    with DOWNLOAD_LOCK:
        if STATE["restarting"]:
            raise RuntimeError(f"GnomeShell is already restarting into {STATE['restarting']}.")
        info = update_check(force=True)
        if not info.get("newer"):
            raise RuntimeError("There is no newer version to install." if not info.get("error") else
                               "Could not reach GitHub to download the update. Check the internet connection and try again.")
        files = _download_update(info)
        running = _engine_on_disk()  # to notice a newer copy unzipped over this one meanwhile
        with GATE:
            UPDATE["staged"] = {"version": info["latest"], "files": files, "running": running}
            STATE["restart_pending"], STATE["restart_error"] = info["latest"], None
            if UPDATE["waiter"] is None or not UPDATE["waiter"].is_alive():
                UPDATE["waiter"] = threading.Thread(target=_restart_when_free, daemon=True)
                UPDATE["waiter"].start()
        return {"ok": True, "version": info["latest"], "changed": len(files), "waiting": _work_waiting()}


def _download_update(info):
    """The files that differ from the ones here, as {path: bytes}."""
    import zipfile
    # the release's own tag when version.json names one, so a half-finished push to main never reaches anyone
    ref = f"tags/{info['tag']}" if info.get("tag") else f"heads/{UPDATE_BRANCH}"
    try:
        data = _fetch(f"https://codeload.github.com/{UPDATE_REPO}/zip/refs/{ref}", timeout=180)
    except urllib.error.HTTPError as e:  # the tag isn't up yet: the main branch has the same release
        if e.code != 404 or not info.get("tag"):
            raise
        data = _fetch(f"https://codeload.github.com/{UPDATE_REPO}/zip/refs/heads/{UPDATE_BRANCH}", timeout=180)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = {}
        for n in z.namelist():
            parts = n.replace("\\", "/").split("/")[1:]  # drop the "gnomeshell-main/" (or tag) folder
            if not parts or not parts[-1] or ".." in parts or ":" in n or parts[0] in SKIP_ON_UPDATE:
                continue
            names["/".join(parts)] = n
        if "engine/server.py" not in names or "web/index.html" not in names:
            raise RuntimeError("The update download does not look like GnomeShell. Nothing was changed.")
        files = {}
        for rel, n in names.items():
            new = z.read(n)
            dest = os.path.join(APP_DIR, *rel.split("/"))
            if os.path.isfile(dest):
                with open(dest, "rb") as f:
                    if f.read() == new:
                        continue  # unchanged; leaves the running launcher alone too
            files[rel] = new
    return files


def _engine_on_disk():
    try:
        with open(os.path.join(APP_DIR, "engine", "server.py"), "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def apply_update():
    """Write the downloaded version over this folder: all of it or none of it.
    Returns whether it was written."""
    with APPLY_LOCK:
        staged, UPDATE["staged"] = UPDATE["staged"], None
        if not staged:
            return False
        if _engine_on_disk() != staged["running"]:
            return False  # someone put another version here by hand: leave it be
        done, temps = [], []
        try:
            for rel, new in staged["files"].items():  # everything on disk first, then swapped in
                dest = os.path.join(APP_DIR, *rel.split("/"))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                temps.append((dest + ".new", dest))
                with open(dest + ".new", "wb") as f:
                    f.write(new)
            for tmp, dest in temps:
                old = None
                if os.path.isfile(dest):
                    with open(dest, "rb") as f:
                        old = f.read()
                os.replace(tmp, dest)
                done.append((dest, old))
        except Exception:
            for dest, old in reversed(done):  # put back what was swapped
                try:
                    if old is None:
                        os.remove(dest)
                    else:
                        with open(dest, "wb") as f:
                            f.write(old)
                except OSError:
                    traceback.print_exc()
            for tmp, _ in temps:
                if os.path.exists(tmp):
                    os.remove(tmp)
            raise
        return True


def _work_waiting():
    """What an update has to wait for. Empty when nothing is in the way."""
    out = []
    if STATE["busy"]:
        out.append("job")
    n = sum(1 for j in BUILDS["jobs"] if j["state"] in ("queued", "running"))
    if n:
        out.append(f"{n} build{'s' if n != 1 else ''}")
    if any(j["state"] == "running" for j in PIECES["jobs"]):
        out.append("piece preview")
    if AGAIN["job"] and AGAIN["job"]["state"] == "running":
        out.append("measuring")
    if PHONE is not None and (PHONE.scans.busy() or PHONE.scans.receiving()):
        out.append("phone scan")
    if time.time() - STATE["hold_at"] < HOLD_S:
        out.append("result form")  # a mold result typed but not saved yet
    return out


def _hold_work(version):
    """Stop (or with None, let through again) anything new, for the restart."""
    STATE["restarting"] = version
    if PHONE is not None:
        PHONE.scans.held = bool(version)


def _restart_when_free():
    """Wait until nothing is running or being saved, then write the new files
    and start the new engine. New work is turned away from that moment on, so
    there's nothing for the restart to cut off."""
    while True:
        time.sleep(0.25)
        with GATE:
            staged = UPDATE["staged"]
            if not staged:
                return
            if (_work_waiting() or STATE["writing"] or time.time() - STATE["wrote_at"] < QUIET_S
                    or STATE["quit"] or STATE["bye_at"]):  # window closing: main() installs it on the way out
                STATE["free_at"] = None
                continue
            STATE["free_at"] = STATE.get("free_at") or time.time()
            if time.time() - STATE["free_at"] < QUIET_S:
                continue
            version = staged["version"]
            _hold_work(version)
        try:
            written = apply_update()
        except Exception:
            traceback.print_exc()
            written = False
        if not written:
            with GATE:
                _hold_work(None)
                STATE["restart_pending"] = None
                STATE["restart_error"] = (f"The update to {version} could not be written, so nothing was changed. "
                                          "Try Update again after starting GnomeShell afresh, or run GnomeShell-Setup.bat.")
            return
        if os.environ.get("GNOMESHELL_NO_RESTART"):
            with GATE:
                _hold_work(None)
                STATE["restart_pending"] = None
            return
        stuck = (f"GnomeShell {version} is installed, but it could not restart by itself. "
                 "Close this window and open GnomeShell again from its shortcut.")
        _restart_engine()
        end = time.time() + TAKEOVER_S
        while time.time() < end and not STATE["restart_error"]:
            time.sleep(0.25)  # the new engine asks this one to quit, which ends this thread too
        with GATE:
            _hold_work(None)
            STATE["restart_pending"], STATE["restart_error"] = None, stuck
        return


def _restart_engine():
    """Start the new engine without a window of its own; it asks this one to
    quit and takes its port, and the open window reloads onto it."""
    env = dict(os.environ, MOLDSHELL_NO_BROWSER="1")
    # its own log: GnomeShell.log is still held open by the launcher that started this engine
    log = os.path.join(tempfile.gettempdir(), "GnomeShell-restart.log")
    flags = (0x00000008 | 0x00000200) if os.name == "nt" else 0  # detached, own process group
    cmd = [bpy.app.binary_path, "-b", "--factory-startup", "--python", os.path.join(APP_DIR, "engine", "server.py")]
    try:
        try:
            out = open(log, "wb")
        except OSError:
            out = subprocess.DEVNULL
        subprocess.Popen(cmd, env=env, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         creationflags=flags, cwd=APP_DIR, close_fds=True, start_new_session=os.name != "nt")
        print("  Started the updated engine:", " ".join(cmd), flush=True)
    except Exception as e:
        traceback.print_exc()
        STATE["restart_error"] = str(e)


# ----------------------------------------------------------------- web

MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg",
        ".stl": "model/stl", ".woff2": "font/woff2", ".json": "application/json"}


class EngineServer(ThreadingHTTPServer):
    """Takes a port only when nothing else is listening on it. Python's own
    server reuses the address, and on Windows that lets it share a port another
    program (a test web server, say) already listens on, with no error: the
    loading screen then talks to that program and never opens."""
    allow_reuse_address = os.name != "nt"  # elsewhere it never shares a port, only skips the wait after a restart

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path):
        if not os.path.isfile(path):
            return self._send(404, {"error": "not found"})
        with open(path, "rb") as f:
            self._send(200, f.read(), MIME.get(os.path.splitext(path)[1].lower(), "application/octet-stream"))

    def _local_only(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _own_page(self):
        """A command must come from GnomeShell's own window (or a tool with no
        Origin, like a newer engine asking for the port), never another site."""
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        port = self.server.server_address[1]
        return origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")

    def do_GET(self):
        try:
            self._get()
        except ConnectionError:
            pass  # the window was closed or reloaded before its answer
        except Exception as e:
            traceback.print_exc()
            self._send(500, {"error": str(e) or e.__class__.__name__})

    def _body(self):
        """What was sent, or None when it didn't all arrive (the window closed, say)."""
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        body = self.rfile.read(n) if n > 0 else b""
        return body if len(body) == n else None

    def _get(self):
        if not self._local_only():
            return self._send(403, {"error": "local only"})
        p = unquote(self.path.split("?")[0])
        if p == "/api/ping":
            STATE["last_ping"] = time.time()
            STATE["bye_at"] = None
            query = self.path.partition("?")[2]
            if query in ("hold=1", "hold=0"):
                STATE["hold_at"] = time.time() if query == "hold=1" else 0.0
            return self._send(200, {"ok": True, "version": APP_VERSION, "boot": BOOT, "restart_error": STATE["restart_error"],
                                    "restart_pending": STATE["restart_pending"], "restarting": STATE["restarting"]})
        if p == "/api/status":
            return self._send(200, {"busy": STATE["busy"], "progress": STATE["progress"]})
        if p == "/api/settings":
            return self._send(200, load_settings())
        if p == "/api/advisor":
            return self._send(200, advisor_options())
        if p == "/api/mold_prices":
            return self._send(200, mold_prices())
        if p == "/api/results":
            try:
                return self._send(200, results_all())
            except RuntimeError as e:
                return self._send(400, {"error": str(e)})
        if p == "/api/results/again":
            return self._send(200, remeasure_state() or {"state": "none"})
        if p.startswith("/api/results/photo/"):
            sub = p[len("/api/results/photo/"):].split("/")
            path = _results().photo(sub[0], sub[1], self.path.endswith("?small")) if len(sub) == 2 else None
            return self._file(path) if path else self._send(404, {"error": "not found"})
        if p == "/api/recent":
            return self._send(200, recent())
        if p.startswith("/api/preview/"):
            sub = p[len("/api/preview/"):].split("/")
            if len(sub) == 2 and re.fullmatch(r"(build|pieces)-\d+", sub[0]):  # a queued build's own previews, or a piece preview's
                return self._file(os.path.join(PREVIEW_DIR, sub[0], os.path.basename(sub[1])))
            return self._file(os.path.join(PREVIEW_DIR, os.path.basename(p)))
        if p.startswith("/api/last_build/"):
            sub = p[len("/api/last_build/"):].split("/")
            if len(sub) == 2 and sub[0] not in ("", ".", "..") and os.path.basename(sub[0]) == sub[0]:
                return self._file(os.path.join(OUT_ROOT, sub[0], LAST_BUILD, os.path.basename(sub[1])))
            return self._send(404, {"error": "not found"})
        if p == "/api/builds":
            return self._send(200, builds_list())
        if p == "/api/pieces":
            return self._send(200, pieces_state(int(self.path.partition("?id=")[2] or 0)))
        if p == "/api/sheet_state":
            return self._send(200, sheet_state(self.path.partition("?id=")[2]))
        if p == "/api/sheet_data":
            return self._send(200, sheet_data(self.path.partition("?id=")[2]))
        if p == "/api/tabs":
            return self._send(200, tabs_load())
        if p == "/api/info":
            return self._send(200, {"out_root": OUT_ROOT, "blender": bpy.app.version_string,
                                    "version": APP_VERSION, "boot": BOOT})
        if p == "/api/phone":
            if PHONE is None:
                return self._send(200, {"error": "Phone scans are not running."})
            return self._send(200, {**PHONE.info(), "scans": PHONE.scans.list(), "busy": PHONE.scans.busy()})
        if p == "/api/phone/sheet.pdf":
            return self._send(200, marker_sheet.pdf_bytes(), "application/pdf")
        if p.startswith("/api/phone/model/") and PHONE is not None:
            try:
                return self._file(os.path.join(PHONE.scans.folder(p.rsplit("/", 1)[1]), "model.stl"))
            except ValueError:
                return self._send(404, {"error": "not found"})
        if p.startswith("/sheet/"):
            return self._send(200, sheet_page(os.path.basename(p)), "text/html; charset=utf-8")
        if p.startswith("/api/scan/"):
            return self._file(os.path.join(OUT_ROOT, folder_name(p.rsplit("/", 1)[1]), "scan.stl"))
        rel = "index.html" if p in ("/", "") else p.lstrip("/")
        full = os.path.normpath(os.path.join(WEB, rel))
        if not (full == WEB or full.startswith(WEB + os.sep)):
            return self._send(403, {"error": "no"})
        return self._file(full)

    def do_POST(self):
        if not self._local_only() or not self._own_page():
            return self._send(403, {"error": "local only"})
        p = self.path.split("?")[0]
        if p == "/api/bye":
            STATE["bye_at"] = time.time()
            return self._send(200, {"ok": True})
        if p == "/api/quit":  # a newer GnomeShell is starting and wants this port
            STATE["quit"] = True
            return self._send(200, {"ok": True})
        body = self._body()
        if body is None:
            return self._send(400, {"error": "That did not all arrive. Try again."})
        if p in ("/api/update_check", "/api/update_install"):
            return self._command(p, body)
        with GATE:  # counted, so an update's restart waits for it; none starts once the restart has
            version = STATE["restarting"]
            if not version:
                STATE["writing"] += 1
        if version:
            return self._send(400, {"error": f"GnomeShell is restarting into {version}. Try again in a moment."})
        try:
            return self._command(p, body)
        finally:
            with GATE:
                STATE["writing"] -= 1
                STATE["wrote_at"] = time.time()

    def _command(self, p, body):
        try:
            if p == "/api/load":
                res = self._busy(job_load, body, unquote(self.headers.get("X-Filename", "scan.stl")))
                return self._send(200, res)
            data = json.loads(body or b"{}")
            if isinstance(data, dict) and "keep_off" in data:  # what is marked on the model shown, for whatever is asked for with it
                STATE["keep_off"] = keepoff.clean(data.pop("keep_off"))
            if p == "/api/update_check":
                return self._send(200, update_check(bool(data.get("force"))))
            if p == "/api/update_install":
                if data.get("hold"):
                    STATE["hold_at"] = time.time()
                return self._send(200, update_install())  # busy or not: installing and restarting wait their turn
            if p == "/api/load_recent":
                return self._send(200, self._busy(job_load_recent, data["name"]))
            if p == "/api/prep":
                return self._send(200, self._busy(job_prep, data["op"], data.get("value")))
            if p == "/api/held_filled":
                return self._send(200, {"busy": True} if BUSY_LOCK.locked() else run_job(job_held_filled, data.get("pieces") or [], data.get("two_piece")))
            if p == "/api/held":  # asked on its own after a change, so it never makes another request wait its turn
                return self._send(200, {"busy": True} if BUSY_LOCK.locked() else run_job(job_held, data.get("pieces") or [], data.get("two_piece")))
            if p == "/api/edges":  # as with the last: only when nothing else is being worked on
                return self._send(200, {"busy": True} if BUSY_LOCK.locked() else run_job(job_edges, data.get("two_piece")))
            if p == "/api/suggest":
                return self._send(200, self._busy(job_suggest, data.get("max_tilt", 30)))
            if p == "/api/base":
                return self._send(200, self._busy(job_base_preview, data))
            if p == "/api/save_model":
                res = self._busy(job_save_model)
                if data.get("open"):
                    _show_in_folder(res["path"])
                return self._send(200, res)
            if p == "/api/seam":
                return self._send(200, self._busy(job_seam_preview, data.get("cards") or []))
            if p == "/api/advise":
                return self._send(200, self._busy(job_advise, data.get("inputs"), bool(data.get("peek")), data.get("insert")))
            if p == "/api/cast":
                return self._send(200, self._busy(job_cast, data))
            if p == "/api/sheet":
                return self._send(200, self._busy(job_sheet, data))
            if p == "/api/sheet_pdf":
                return self._send(200, sheet_pdf(dict(data, port=self.server.server_address[1])))
            if p == "/api/results":
                return self._send(200, results_op(data, self._busy))
            if p == "/api/mold_prices":
                return self._send(200, mold_prices(data))
            if p == "/api/advisor_limits":
                return self._send(200, advisor_limits(data))
            if p == "/api/web_find":
                return self._send(200, self._busy(job_web_find))
            if p == "/api/web_click":
                return self._send(200, self._busy(job_web_click, data["point"], data["look"]))
            if p == "/api/web_preview":
                return self._send(200, self._busy(job_web_preview, data.get("webs") or []))
            if p == "/api/seam_suggest":
                return self._send(200, self._busy(job_seam_suggest, data.get("cuts")))
            if p == "/api/seam_save":
                return self._send(200, self._busy(job_seam_save, data.get("cards") or [], bool(data.get("open"))))
            if p == "/api/pour_check":
                return self._send(200, self._busy(job_pour_check, data.get("settings")))
            if p == "/api/spout":
                return self._send(200, self._busy(job_spout_preview, data))
            if p == "/api/split_plan":
                return self._send(200, self._busy(job_split_plan, data.get("cuts"), bool(data.get("suggest"))))
            if p == "/api/cut_check":
                return self._send(200, self._busy(job_cut_check, data.get("cuts") or []))
            if p == "/api/split":
                return self._send(200, self._busy(job_split, data.get("cuts") or [], bool(data.get("open")), not data.get("preview")))
            if p == "/api/show_model":
                path = os.path.join(STATE["folder"] or "", (STATE["name"] or "") + " - model.stl")
                if not os.path.isfile(path):
                    raise RuntimeError("There is no saved model for this scan yet. Press Save model STL first.")
                _show_in_folder(path)
                return self._send(200, {"path": path})
            if p == "/api/pour":
                return self._send(200, self._busy(job_pour, data.get("extend", 0), data.get("flare", 0)))
            if p == "/api/box":
                settings = load_settings()
                settings.update({k: data.get("settings", {}).get(k, v) for k, v in settings.items()})
                # asked for in the background, so it waits its turn instead of turning away what the person presses next
                return self._send(200, run_job(job_box, data.get("cuts") or [], settings, data.get("frame"), data.get("two_piece"), data.get("seam_cards")))
            if p == "/api/build":
                settings = load_settings()
                settings.update({k: data.get("settings", {}).get(k, v) for k, v in settings.items()})
                check_settings(settings)
                save_settings(settings)
                snap = lambda path: self._busy(job_snapshot, path)  # noqa: E731
                return self._send(200, build_enqueue({"cuts": data["cuts"], "settings": settings, "pieces": data.get("pieces"),
                                                      "frame": data.get("frame"), "slices_only": bool(data.get("slices_only")),
                                                      "insert": data.get("insert"), "seam_cards": data.get("seam_cards"), "two_piece": data.get("two_piece") or None, "box": data.get("box") or None, "keep_off": _keep_places(),
                                                      "send": data.get("send") if data.get("send") in ("shell", "parts", "box", "flange", "shims") else "test" if data.get("send") else False}, snap))
            if p == "/api/mold_box":
                return self._send(200, self._busy(job_box_preview, data.get("box") or {}))
            if p == "/api/hand_shell":
                hand = data.get("hand") or {}
                return self._send(200, self._busy(job_hand_save, hand, bool(data.get("open"))) if data.get("save") else self._busy(job_hand_preview, hand))
            if p == "/api/second_seam":
                return self._send(200, self._busy(job_second_seam, data["two_piece"]))
            if p == "/api/two_piece":
                return self._send(200, self._busy(job_two_save, data["two_piece"], bool(data.get("open"))) if data.get("save") else self._busy(job_two_preview, data.get("two_piece") or {}))
            if p == "/api/pieces":
                return self._send(200, pieces_stop() if data.get("stop") else pieces_start(data))
            if p == "/api/sheet_progress":
                return self._send(200, sheet_progress(data))
            if p == "/api/pieces_picture":
                return self._send(200, pieces_picture(data))
            if p == "/api/build_cancel":
                return self._send(200, build_cancel(int(data.get("id") or 0)))
            if p == "/api/tabs":
                return self._send(200, tabs_save(data))
            if p == "/api/insert":
                settings = load_settings()
                settings.update({k: data.get("settings", {}).get(k, v) for k, v in settings.items()})
                return self._send(200, self._busy(job_insert_only, data["insert"], data.get("cuts") or [], settings, data.get("frame"), data.get("two_piece"), data.get("seam_cards")))
            if p == "/api/paint_mask":
                settings = load_settings()
                settings.update({k: data.get("settings", {}).get(k, v) for k, v in settings.items()})
                check_settings(settings)
                save_settings(settings)
                return self._send(200, self._busy(job_paint_mask, data["nv"], data.get("field") or "", settings, data.get("splits") or ""))
            if p == "/api/paint_mask_save":
                return self._send(200, job_mask_save(data["nv"], data.get("field") or "", data.get("name"), data.get("splits") or ""))
            if p == "/api/mask_features":
                return self._send(200, self._busy(job_mask_features, data["nv"], data.get("field") or "", data.get("feature_mm")))
            if p == "/api/autosplit":
                settings = load_settings()
                settings.update({k: data.get("settings", {}).get(k, v) for k, v in settings.items()})
                return self._send(200, self._busy(job_autosplit, data["pieces"], data["next_id"], data.get("frame"), settings, data.get("two_piece")))
            if p == "/api/layouts":
                return self._send(200, layouts_op(data))
            if p == "/api/settings/reset":
                save_settings(dict(DEFAULT_SETTINGS))
                return self._send(200, load_settings())
            if p == "/api/settings":
                with FILES_LOCK:
                    s = load_settings()
                    s.update({k: data[k] for k in DEFAULT_SETTINGS if k in data})
                    save_settings(check_settings(s))
                return self._send(200, s)
            if p.startswith("/api/phone/"):
                return self._send(200, self._phone(p, data))
            if p == "/api/open":
                folder = os.path.join(OUT_ROOT, folder_name(data["name"])) if data.get("name") else STATE["folder"] or OUT_ROOT  # name: a tab's scan
                target = os.path.join(folder, os.path.basename(folder) + MASK_FILES + ".3mf") if data.get("what") == "mask" else \
                    os.path.join(folder, "shell.3mf") if data.get("what") == "bambu" else \
                    os.path.join(folder, BOX_FILES + ".3mf") if data.get("what") == "box" else \
                    os.path.join(folder, "test_slices.3mf") if data.get("what") == "slices" else \
                    os.path.join(folder, os.path.basename(str(data.get("file") or ""))) if data.get("what") == "file" else folder
                if data.get("what") == "file" and not target.lower().endswith((".stl", ".3mf")):
                    raise RuntimeError("That is not one of the build's files.")
                if not os.path.exists(target):
                    raise RuntimeError("That is not saved yet. Build first.")
                winfocus.open_front(target)  # the program set for .3mf, or Explorer, brought to the front
                return self._send(200, {"opened": target})
        except (ValueError, RuntimeError) as e:  # a bad value, or a job that can't run now: say why
            print("  Refused:", e, flush=True)
            return self._send(400, {"error": str(e)})
        except Exception as e:  # report to the screen instead of dying
            traceback.print_exc()
            return self._send(500, {"error": str(e)})
        return self._send(404, {"error": "old_engine"})

    def _phone(self, p, data):
        """The Phone scans panel's buttons."""
        if PHONE is None:
            raise RuntimeError("Phone scans are not running. Start GnomeShell again.")
        sc = PHONE.scans
        if p == "/api/phone/settings":
            return sc.set(**{k: data[k] for k in ("detail", "new_code", "auto_build") if k in data})
        sid = str(data.get("id") or "")
        folder = sc.folder(sid)
        if p == "/api/phone/build":
            if len([f for f in os.listdir(os.path.join(folder, "photos")) if f.lower().endswith((".jpg", ".jpeg"))]) < 12:
                raise RuntimeError("This scan has fewer than 12 photos, too few to build from.")
            sc.build(sid)
            return {"ok": True}
        if p == "/api/phone/stop":
            sc.stop(sid)
            return {"ok": True}
        if p == "/api/phone/folder":
            winfocus.open_front(folder)
            return {"opened": folder}
        if p == "/api/phone/open":
            stl = os.path.join(folder, "model.stl")
            if not os.path.isfile(stl):
                raise RuntimeError("This scan has not been built yet.")
            with open(stl, "rb") as f:
                b = f.read()
            return self._busy(job_load, b, sid + ".stl")
        raise ValueError("Unknown phone scan request.")

    def _busy(self, fn, *args):
        if not BUSY_LOCK.acquire(blocking=False):
            raise RuntimeError("Still working on the last request.")
        STATE["busy"] = True
        try:
            return run_job(fn, *args)
        finally:
            STATE["busy"] = False
            BUSY_LOCK.release()


def _app_browser():
    """Edge (always on Windows 10/11) or Chrome, to show the app in its own window."""
    env = os.environ.get
    candidates = [
        os.path.join(env("ProgramFiles(x86)", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(env("ProgramFiles", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(env("ProgramFiles", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(env("ProgramFiles(x86)", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(env("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
    ]
    return next((c for c in candidates if c and os.path.isfile(c)), None)


def open_window(url):
    """Open the app in its own window: no tabs or address bar, its own
    taskbar button. Returns the window's process so we can tell when it closes."""
    if os.environ.get("MOLDSHELL_NO_BROWSER") or os.environ.get("GNOMESHELL_SPLASH"):
        return None  # GNOMESHELL_SPLASH: the shortcut already opened the window, on the loading screen
    exe = _app_browser()
    if exe:
        profile = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "GnomeShell", "window")  # its own window profile, so Edge shows the GnomeShell icon
        os.makedirs(profile, exist_ok=True)
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
        return subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={profile}", "--start-fullscreen",
                                 "--no-first-run", "--no-default-browser-check", "--disable-features=Translate"],
                                creationflags=flags)
    webbrowser.open(url)
    return None


def take_port(first=(), wait_s=10.0):
    """The server, on a port nothing else has. `first` are ports an older
    GnomeShell has just let go of: the open window is there, so they're tried
    before the others, and for a while (Windows can take a moment)."""
    for port in first:
        end = time.time() + wait_s
        while True:
            try:
                return EngineServer(("127.0.0.1", port), Handler), port
            except OSError:
                if time.time() >= end:
                    break
                time.sleep(0.25)
    for port in range(PORT, PORT + 10):
        try:
            return EngineServer(("127.0.0.1", port), Handler), port
        except OSError:
            continue
    return None, None


def _engine_at(port):
    """What a GnomeShell engine already running on this port says about itself, or None."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/info", timeout=1) as r:
            info = json.loads(r.read() or b"{}")
            return info if r.status == 200 and isinstance(info, dict) and "out_root" in info else None
    except Exception:
        return None


def _ask_to_quit(port):
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/quit", data=b"{}", method="POST")
        urllib.request.urlopen(req, timeout=2).close()
        return True
    except Exception:
        return False  # engines before 0.4.1 can't be asked; they quit on their own once their window closes


ASLEEP_S = 30.0  # the main loop comes round twice a second; this long without a job means the computer slept


def main():
    os.makedirs(OUT_ROOT, exist_ok=True)
    # already running? open another window onto it, but only if it's this same version.
    # An older engine left running (say, from before an update) gets asked to quit, and
    # if it can't be, this one starts on the next free port instead.
    freed = []
    for port in range(PORT, PORT + 10):
        info = _engine_at(port)
        if info is None:
            continue
        if info.get("version") == APP_VERSION:
            open_window(f"http://127.0.0.1:{port}/")
            os._exit(0)
        print(f"  An older GnomeShell engine ({info.get('version', 'before 0.4.1')}) is running on port {port}.", flush=True)
        if _ask_to_quit(port):
            for _ in range(40):  # it finishes any job first
                if _engine_at(port) is None:
                    freed.append(port)
                    break
                time.sleep(0.25)
    httpd, port = take_port(freed)
    if httpd is None:
        print("  No free port for GnomeShell. Close other GnomeShell windows, or end blender.exe in Task Manager.", flush=True)
        os._exit(1)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    threading.Thread(target=_build_loop, daemon=True).start()
    global PHONE
    try:
        PHONE = photoscan.PhoneLink(photoscan.Scans(OUT_ROOT), APP_VERSION)
    except Exception:
        traceback.print_exc()
    url = f"http://127.0.0.1:{port}/"
    print(f"\n  GnomeShell is running at {url}\n  Files are saved in {OUT_ROOT}\n", flush=True)
    window = open_window(url)
    started = turn = time.time()
    while True:  # Blender work happens here, on the main thread
        now = time.time()
        if now - max(turn, STATE["job_end"]) > ASLEEP_S:  # the computer was asleep: the window needs a moment to check in again
            STATE["job_end"] = now
        turn = now
        if window is not None and window.poll() is not None and now - started < 10:
            window = None  # handed straight to an Edge window that was already open; go by the page's pings
        closed = window is not None and window.poll() is not None
        # A long job holds up the window's check-ins, so quiet time counts from the end of the last job.
        since = lambda t: now - max(t, STATE["job_end"])  # noqa: E731
        said_bye = STATE["bye_at"] and since(STATE["bye_at"]) > 15        # page closed and no window checked in since
        gone_quiet = STATE["last_ping"] and since(STATE["last_ping"]) > 180  # no window has checked in for 3 min
        never_came = not STATE["last_ping"] and now - started > 300         # the window never opened
        building = (PHONE is not None and PHONE.scans.busy() or builds_waiting()) and not STATE["quit"]  # a phone scan or queued build finishes first
        saving = STATE["writing"] and not STATE["quit"]
        if (closed or said_bye or gone_quiet or never_came or STATE["quit"]) and not STATE["busy"] and not building and not saving:
            try:
                if not STATE["quit"]:
                    apply_update()  # downloaded while busy, and closed before the restart: next start is the new one
                else:
                    with APPLY_LOCK:
                        pass  # don't leave in the middle of writing one
            except Exception:
                traceback.print_exc()
            print("  Window closed, quitting." if not STATE["quit"] else "  A newer GnomeShell took over, quitting.", flush=True)
            pieces_stop()  # nobody is left to look at it
            remeasure_stop()  # what it measured so far is kept
            builds_stop()
            shutil.rmtree(PREVIEW_DIR, ignore_errors=True)
            if PHONE is not None:
                PHONE.close()
            os._exit(0)  # closing the app window quits the engine too
        try:
            fn, args, box = JOBS.get(timeout=0.5)
        except queue.Empty:
            continue
        try:
            box["result"] = fn(*args)
        except Exception as e:
            traceback.print_exc()
            box["error"] = str(e) or e.__class__.__name__
            STATE["progress"] = ""
        STATE["job_end"] = time.time()
        box["done"].set()


if __name__ == "__main__":
    if WORKER_FLAG in sys.argv:
        worker_main(sys.argv[sys.argv.index(WORKER_FLAG) + 1])
    main()
