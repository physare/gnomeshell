"""
Slicing with Bambu Studio's own slicer, in the background.

GnomeShell hands Bambu Studio a plain 3MF and gets back a plate sliced file
(the same as "Export plate sliced file"), using Bambu Studio's own printer,
process and filament profiles. That keeps each printer's own start code (bed
levelling, purge line, nozzle moves): GnomeShell never writes G-code itself.

The profiles ship with Bambu Studio (resources/profiles/BBL). Each one names
the profile it builds on ("inherits"), so this resolves that chain itself and
hands the command line complete profiles, with only the layer height changed.

Nothing here needs Blender, so it can be tested on its own.
"""

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

CANDIDATES = [
    r"C:\Program Files\Bambu Studio\bambu-studio.exe",
    r"C:\Program Files (x86)\Bambu Studio\bambu-studio.exe",
    os.path.expanduser(r"~\AppData\Local\Programs\Bambu Studio\bambu-studio.exe"),
    "/Applications/BambuStudio.app/Contents/MacOS/BambuStudio",
    "/usr/bin/bambu-studio",
]


class SliceError(RuntimeError):
    pass


def find_studio(path=""):
    """bambu-studio.exe: the one named in Settings, or where it installs."""
    path = (path or "").strip().strip('"')
    if path:
        if os.path.isdir(path):
            path = os.path.join(path, "bambu-studio.exe")
        if os.path.isfile(path):
            return path
        raise SliceError(f"Bambu Studio is not at {path}. Fix the path under Settings, Printing, or leave it empty to find it.")
    for c in CANDIDATES:
        if os.path.isfile(c):
            return c
    raise SliceError("Could not find Bambu Studio on this computer. Install it, or put where bambu-studio.exe is "
                     "under Settings, Printing.")


def profiles_dir(studio):
    """resources/profiles/BBL next to the program (or inside the Mac app)."""
    here = os.path.dirname(studio)
    for d in (os.path.join(here, "resources", "profiles", "BBL"),
              os.path.join(here, "..", "Resources", "profiles", "BBL")):
        if os.path.isfile(os.path.join(d, "..", "BBL.json")) or os.path.isdir(d):
            return os.path.normpath(d)
    raise SliceError("Bambu Studio's printer profiles are not where they should be. Reinstalling Bambu Studio fixes that.")


def _norm(model):
    """'Bambu Lab A2L', 'bambu lab a2l' and 'A2L' are one model; 'A1 mini' is not an A1."""
    m = re.sub(r"^bambu\s*lab\s*", "", str(model or "").strip(), flags=re.I)
    return re.sub(r"[^a-z0-9]+", "", m.lower())


# What a template brings is its settings, not its own name or kind.
_OWN_KEYS = {"name", "inherits", "include", "instantiation", "type", "from", "setting_id", "filament_id", "version"}


class Profiles:
    """Bambu Studio's system profiles, by name, with inheritance resolved."""

    def __init__(self, bbl_dir):
        self.dir = bbl_dir
        self.index = {"machine": {}, "process": {}, "filament": {}}
        top = os.path.join(bbl_dir, "..", "BBL.json")
        listed = False
        if os.path.isfile(top):
            with open(top, encoding="utf-8") as f:
                data = json.load(f)
            for kind in self.index:
                for row in data.get(f"{kind}_list", []):
                    if row.get("name") and row.get("sub_path"):
                        self.index[kind][row["name"]] = os.path.normpath(os.path.join(bbl_dir, row["sub_path"]))
                        listed = True
        if not listed:  # no index: read every file
            for kind in self.index:
                for p in glob.glob(os.path.join(bbl_dir, kind, "*.json")):
                    try:
                        with open(p, encoding="utf-8") as f:
                            name = json.load(f).get("name")
                    except (OSError, ValueError):
                        continue
                    if name:
                        self.index[kind][name] = p
        self.models = {}  # printer model name -> model id (N9, N2S), from BBL.json
        if os.path.isfile(top):
            for row in data.get("machine_model_list", []):
                sub = row.get("sub_path")
                if not sub:
                    continue
                try:
                    with open(os.path.join(bbl_dir, sub), encoding="utf-8") as f:
                        m = json.load(f)
                except (OSError, ValueError):
                    continue
                if m.get("model_id"):
                    self.models[_norm(m.get("name") or row.get("name"))] = m["model_id"]
        if not self.models:  # no index: the model files are the machine/*.json with a model_id
            for p in glob.glob(os.path.join(bbl_dir, "machine", "*.json")):
                try:
                    with open(p, encoding="utf-8") as f:
                        m = json.load(f)
                except (OSError, ValueError):
                    continue
                if m.get("model_id") and m.get("name"):
                    self.models[_norm(m["name"])] = m["model_id"]
        self._cache = {}
        self._scanned = {}

    def model_id(self, model):
        """The code Bambu Studio's file should name for a printer model (N9 for an A2L)."""
        code = self.models.get(_norm(model))
        if not code:
            raise SliceError(f"Bambu Studio does not list a model code for the {model}. Update Bambu Studio, then try again.")
        return code

    def _find(self, kind, name):
        """The file of a profile by its name: from the index, else any file in
        that folder (or the whole BBL folder) whose name or "name" matches.
        Templates pulled in by "include" may not be in the index."""
        p = self.index[kind].get(name)
        if p and os.path.isfile(p):
            return p
        for folder in (os.path.join(self.dir, kind), self.dir):
            exact = os.path.join(folder, name + ".json")
            if os.path.isfile(exact):
                return exact
        if name not in self._scanned:
            self._scanned[name] = None
            for q in glob.glob(os.path.join(self.dir, "**", "*.json"), recursive=True):
                try:
                    with open(q, encoding="utf-8") as f:
                        if json.load(f).get("name") == name:
                            self._scanned[name] = q
                            break
                except (OSError, ValueError, AttributeError):
                    continue
        return self._scanned.get(name)

    def raw(self, kind, name):
        p = self._find(kind, name)
        if not p:
            raise SliceError(f"Bambu Studio has no {kind} profile called \"{name}\".")
        with open(p, encoding="utf-8") as f:
            return json.load(f)

    def full(self, kind, name, _depth=0):
        """The profile with everything it inherits filled in, the way Bambu
        Studio reads it: what it inherits, then what it includes, then its own.
        Bambu Studio 2.x keeps each printer's own start, end and filament change
        G-code in template files a printer profile names under "include"; without
        them the slice gets the generic start code, which never loads filament."""
        key = (kind, name)
        if key in self._cache:
            return dict(self._cache[key])
        if _depth > 20:
            raise SliceError(f"Bambu Studio's {kind} profile \"{name}\" inherits from itself.")
        me = self.raw(kind, name)
        parent = me.get("inherits")
        out = self.full(kind, parent, _depth + 1) if parent else {}
        inc = me.get("include") or []
        for t in [inc] if isinstance(inc, str) else inc:
            tpl = self.full(kind, t, _depth + 1)
            out.update({k: v for k, v in tpl.items() if k not in _OWN_KEYS})
        out.update(me)
        out.pop("inherits", None)
        out.pop("include", None)
        self._cache[key] = dict(out)
        return out

    def root_value(self, kind, name, key):
        """key as the profile at the top of name's inherits chain has it (the
        generic base Bambu Studio falls back on)."""
        seen = 0
        me = self.raw(kind, name)
        while me.get("inherits") and seen < 20:
            me = self.raw(kind, me["inherits"])
            seen += 1
        return self.full(kind, me["name"]).get(key) if me.get("name") else me.get(key)

    def usable(self, kind):
        """The profiles a person can pick (not the hidden base ones)."""
        out = []
        for name in self.index[kind]:
            try:
                p = self.full(kind, name)
            except (SliceError, OSError, ValueError):
                continue
            if str(p.get("instantiation", "true")).lower() == "true":
                out.append(p)
        return out

    def machine(self, model, nozzle="0.4"):
        """The printer profile for a printer model with this nozzle."""
        want = _norm(model)
        for p in self.usable("machine"):
            noz = p.get("nozzle_diameter") or [""]
            noz = noz[0] if isinstance(noz, list) else noz
            if _norm(p.get("printer_model")) == want and str(noz).rstrip("0").rstrip(".") == nozzle.rstrip("0").rstrip("."):
                return p
        raise SliceError(f"Bambu Studio has no profile for a {model} with a {nozzle} mm nozzle. "
                         "Update Bambu Studio, then try again.")

    def process(self, machine_name, layer_mm):
        """The process profile for this printer whose layer height is nearest."""
        best = None
        for p in self.usable("process"):
            if machine_name not in (p.get("compatible_printers") or []):
                continue
            try:
                lh = float(p.get("layer_height"))
            except (TypeError, ValueError):
                continue
            score = (abs(lh - layer_mm), "Standard" not in p.get("name", ""))
            if best is None or score < best[0]:
                best = (score, p)
        if best is None:
            raise SliceError(f"Bambu Studio has no process profile for {machine_name}.")
        return best[1]

    def filament(self, machine_name, wanted="Bambu PLA Basic"):
        """The filament profile whose name starts with `wanted`, for this printer."""
        fits, loose = [], []
        for p in self.usable("filament"):
            name = p.get("name", "")
            if not name.lower().startswith(wanted.lower().strip()):
                continue
            compat = p.get("compatible_printers") or []
            (fits if machine_name in compat else loose if not compat else []).append(p)
        got = fits or loose
        if not got:
            raise SliceError(f"Bambu Studio has no filament profile called \"{wanted}\" for {machine_name}. "
                             "Check the filament name under Settings, Printing.")
        return sorted(got, key=lambda p: len(p.get("name", "")))[0]


def bed_of(machine):
    """(width, depth, height) in mm from a printer profile."""
    pts = machine.get("printable_area") or []
    try:
        xy = [tuple(float(v) for v in str(p).split("x")) for p in pts]
        W = max(x for x, _ in xy) - min(x for x, _ in xy)
        D = max(y for _, y in xy) - min(y for _, y in xy)
    except ValueError:
        W = D = 0
    try:
        H = float(machine.get("printable_height") or 0)
    except ValueError:
        H = 0
    return W or None, D or None, H or None


def check_sliced(path):
    """The printer model code a plate sliced file was sliced for, or an error
    in words: GnomeWork takes only a file that carries its G-code and names
    its printer."""
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            info = z.read("Metadata/slice_info.config").decode("utf-8", "replace") \
                if "Metadata/slice_info.config" in names else ""
    except (OSError, zipfile.BadZipFile) as e:
        raise SliceError(f"Bambu Studio's file could not be read: {e}")
    if not any(re.fullmatch(r"Metadata/plate_\d+\.gcode", n) for n in names):
        raise SliceError("Bambu Studio did not slice the plate (no G-code in its file).")
    m = re.search(r'key="printer_model_id"\s+value="([^"]*)"', info)
    if not m or not m.group(1):
        raise SliceError("Bambu Studio's file does not say which printer it was sliced for.")
    return m.group(1)


def _stamp_model(path, code):
    """Bambu Studio's command line leaves printer_model_id empty in the file it
    exports (the printer app fills it). Write the code in, so GnomeWork can see
    which printer the file was sliced for."""
    tmp = path + ".stamp"
    with zipfile.ZipFile(path) as zi, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zo:
        for item in zi.infolist():
            data = zi.read(item.filename)
            if item.filename == "Metadata/slice_info.config":
                text = data.decode("utf-8", "replace")
                pat = r'(key="printer_model_id"\s+value=")[^"]*(")'
                if re.search(pat, text):
                    text = re.sub(pat, lambda m: m.group(1) + code + m.group(2), text)
                else:
                    text = re.sub(r"(<plate>)", r'\1<metadata key="printer_model_id" value="' + code + '"/>', text, count=1)
                data = text.encode("utf-8")
            zo.writestr(item, data)
    os.replace(tmp, path)


def _gcode_has(path, text):
    """Whether the plate's G-code has text in it."""
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            if re.fullmatch(r"Metadata/plate_\d+\.gcode", n):
                with z.open(n) as f:
                    if text.encode() in f.read():
                        return True
    return False


def _studio_error(work):
    """Bambu Studio puts the reason it stopped in result.json (not on stdout)."""
    try:
        with open(os.path.join(work, "result.json"), encoding="utf-8") as f:
            r = json.load(f)
    except (OSError, ValueError):
        return ""
    return str(r.get("error_string") or "").strip()


def slice_plate(studio, src_3mf, out_path, model, layer_mm=0.28, filament="Bambu PLA Basic",
                nozzle="0.4", bed="Textured PEI Plate", timeout=600, log=None, process_extra=None, what="the test slices"):
    """Slice src_3mf for a printer model into a plate sliced file at out_path.
    Every layer, the first one too, is layer_mm. process_extra: process
    settings to change as well (infill, say). Returns the printer model code
    the file names (N9 for an A2L, N2S for an A1)."""
    prof = Profiles(profiles_dir(studio))
    machine = prof.machine(model, nozzle)
    process = prof.process(machine["name"], layer_mm)
    fil = prof.filament(machine["name"], filament)
    code = prof.model_id(machine.get("printer_model") or model)
    start = machine.get("machine_start_gcode") or ""
    if not start.strip() or start == prof.root_value("machine", machine["name"], "machine_start_gcode"):
        # The generic start code doesn't load filament: the print would run with an empty nozzle.
        raise SliceError(f"Could not find Bambu Studio's own start code for the {model}, so nothing was sliced. "
                         "Update GnomeShell and Bambu Studio, then try again.")
    process.update(layer_height=f"{layer_mm:g}", initial_layer_print_height=f"{layer_mm:g}")
    process.update(process_extra or {})
    if bed:
        process["curr_bed_type"] = bed  # otherwise Cool Plate, and the bed heats to only 35 C
    work = tempfile.mkdtemp(prefix="gs_slice_")
    try:
        files = {}
        for kind, p in (("machine", machine), ("process", process), ("filament", fil)):
            # "system": Bambu Studio refuses a "User" process for a "User" printer
            # ("not compatible with the process preset") and slices nothing.
            p = dict(p, **{"from": "system", "type": kind})
            p.pop("inherits", None)
            files[kind] = os.path.join(work, f"{kind}.json")
            with open(files[kind], "w", encoding="utf-8") as f:
                json.dump(p, f, indent=1)
        out_dir = os.path.dirname(os.path.abspath(out_path))
        os.makedirs(out_dir, exist_ok=True)
        tmp_out = os.path.join(work, "sliced.3mf")
        args = [studio, "--slice", "0", "--arrange", "0", "--orient", "0",
                "--load-settings", f"{files['machine']};{files['process']}",
                "--load-filaments", files["filament"],
                "--export-3mf", tmp_out, src_3mf]
        flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
        try:
            r = subprocess.run(args, cwd=work, capture_output=True, text=True, timeout=timeout, creationflags=flags)
        except subprocess.TimeoutExpired:
            raise SliceError(f"Bambu Studio took too long to slice {what}.")
        except OSError as e:
            raise SliceError(f"Bambu Studio would not start: {e}")
        if log is not None:
            log.append({"args": args, "code": r.returncode, "out": (r.stdout or "")[-4000:], "err": (r.stderr or "")[-4000:]})
        if not os.path.isfile(tmp_out):
            why = _studio_error(work) or " ".join(((r.stderr or "") + (r.stdout or "")).strip().splitlines()[-3:])
            raise SliceError(f"Bambu Studio could not slice {what}" + (": " + why if why else "."))
        _stamp_model(tmp_out, code)
        got = check_sliced(tmp_out)
        if "M620" in start and not _gcode_has(tmp_out, "M620"):
            raise SliceError("Bambu Studio's file does not load the filament, so it was not sent.")
        shutil.move(tmp_out, out_path)
        return got
    finally:
        shutil.rmtree(work, ignore_errors=True)
