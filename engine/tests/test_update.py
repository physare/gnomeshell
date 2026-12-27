"""Tests for Update while GnomeShell is busy, with stand-ins for GitHub, the
jobs and the phone: nothing is written or restarted until the work is done, a
failed update changes nothing, and what's the person's own stays.

    python engine/tests/test_update.py [Waiting|Failing]   (needs Blender or the bpy package)
    python engine/tests/test_update.py Restart             (a real engine updating itself, with a real build)
(the groups don't depend on each other, so they can run side by side)
"""
try:
    import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
except ImportError:
    bpy = None
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
REPO = os.path.dirname(ENGINE)
sys.path[:0] = [ENGINE, HERE]

from test_start import free_base, get, post, until  # noqa: E402

OLD = {"engine/server.py": b"old server", "web/index.html": b"old page", "web/app.js": b"old app", "GnomeShell.bat": b"old bat"}
NEW = {"engine/server.py": b"new server", "web/index.html": b"new page", "web/app.js": b"old app",
       "GnomeShell.bat": b"new bat", "engine/extra.py": b"added", "version.json": b"{}", "README.md": b"readme"}


def zipped(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for name, data in files.items():
            z.writestr("gnomeshell-main/" + name, data)
    return b.getvalue()


def tree(root):
    out = {}
    for d, _, files in os.walk(root):
        for f in files:
            with open(os.path.join(d, f), "rb") as h:
                out[os.path.relpath(os.path.join(d, f), root).replace(os.sep, "/")] = h.read()
    return out


class Jobs:
    """Stand-in for the phone scans."""
    held = False

    def __init__(self):
        self.building = self.sending = False

    def busy(self):
        return self.building

    def receiving(self):
        return self.sending


class Phone:
    def __init__(self):
        self.scans = Jobs()


class _Update(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.home, "Documents", "Mold Shells", "Gnome"))
        os.environ["HOME"] = os.environ["USERPROFILE"] = cls.home
        import server
        cls.sv = server
        for name in ("settings.json", "mold limits.json", "mold results.json", "Gnome/scan.stl"):
            with open(os.path.join(server.OUT_ROOT, name), "w") as f:
                f.write("the person's own " + name)
        cls.docs = tree(server.OUT_ROOT)
        cls.httpd = server.EngineServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        sv = self.sv
        self.app = tempfile.mkdtemp()
        for rel, data in dict(OLD, **{"blender_path.txt": b"C:\\blender.exe"}).items():
            os.makedirs(os.path.dirname(os.path.join(self.app, rel)), exist_ok=True)
            with open(os.path.join(self.app, rel), "wb") as f:
                f.write(data)
        self.restarts, self.zip, self.offline = [], zipped(NEW), False

        def fetch(url, timeout=8):
            if self.offline:
                raise urllib.error.URLError("offline")
            return json.dumps({"version": "99.0.0"}).encode() if "version.json" in url else self.zip
        self.saved = {k: getattr(sv, k) for k in ("APP_DIR", "_fetch", "_restart_engine", "QUIET_S", "TAKEOVER_S")}
        sv.APP_DIR, sv._fetch, sv.QUIET_S, sv.TAKEOVER_S = self.app, fetch, 0.3, 1.0
        sv._restart_engine = lambda: self.restarts.append(tree(self.app))
        sv.PHONE = Phone()
        sv.STATE.update(busy=False, writing=0, wrote_at=0.0, hold_at=0.0, restarting=None, restart_pending=None,
                        restart_error=None, quit=False, bye_at=None, free_at=None)
        sv.BUILDS["jobs"] = []
        sv.UPDATE.update(staged=None, info=None)

    def tearDown(self):
        self.sv.UPDATE["staged"] = None
        if self.sv.UPDATE["waiter"]:
            self.sv.UPDATE["waiter"].join(5)
        for k, v in self.saved.items():
            setattr(self.sv, k, v)
        self.sv.PHONE = None
        self.assertEqual(tree(self.sv.OUT_ROOT), self.docs, "the person's scans, settings, limits or results changed")
        shutil.rmtree(self.app, ignore_errors=True)

    def press_update(self, **body):
        return post(self.port, "/api/update_install", body)

    def assertUntouched(self):
        self.assertEqual(tree(self.app), dict(OLD, **{"blender_path.txt": b"C:\\blender.exe"}))
        self.assertEqual(self.restarts, [])

    def assertUpdated(self):
        until(lambda: self.restarts, 8)
        files = tree(self.app)
        self.assertEqual(files, dict(OLD, **{k: v for k, v in NEW.items() if k not in ("version.json", "README.md")},
                                     **{"blender_path.txt": b"C:\\blender.exe"}))
        self.assertEqual(self.restarts, [files], "restarted before every file was written")


class Waiting(_Update):
    def _waits_for(self, start, stop, word):
        start()
        code, r = self.press_update()
        self.assertEqual(code, 200, r)
        self.assertIn(word, r["waiting"])
        time.sleep(1.2)
        self.assertUntouched()
        self.assertEqual(get(self.port, "/api/ping")["restart_pending"], "99.0.0")
        stop()
        self.assertUpdated()

    def test_nothing_running(self):
        code, r = self.press_update()
        self.assertEqual((code, r["waiting"], r["version"]), (200, [], "99.0.0"))
        self.assertUpdated()

    def test_a_job(self):
        self._waits_for(lambda: self.sv.STATE.update(busy=True), lambda: self.sv.STATE.update(busy=False), "job")

    def test_builds_running_and_queued(self):
        jobs = [{"state": "running"}, {"state": "queued"}]
        self._waits_for(lambda: self.sv.BUILDS.update(jobs=jobs), lambda: [j.update(state="done") for j in jobs], "2 builds")

    def test_a_phone_scan(self):
        s = self.sv.PHONE.scans
        self._waits_for(lambda: setattr(s, "building", True), lambda: setattr(s, "building", False), "phone scan")

    def test_photos_arriving(self):
        s = self.sv.PHONE.scans
        self._waits_for(lambda: setattr(s, "sending", True), lambda: setattr(s, "sending", False), "phone scan")

    def test_a_result_being_typed(self):
        self._waits_for(lambda: get(self.port, "/api/ping?hold=1"), lambda: get(self.port, "/api/ping?hold=0"), "result form")

    def test_a_result_typed_when_update_is_pressed(self):
        code, r = self.press_update(hold=True)
        self.assertEqual((code, r["waiting"]), (200, ["result form"]))
        get(self.port, "/api/ping?hold=0")
        self.assertUpdated()

    def test_a_save_under_way(self):
        sv = self.sv
        gate, inside = threading.Event(), threading.Event()
        real = sv.tabs_save

        def slow(data):
            inside.set()
            gate.wait(10)
            return {"ok": True}
        sv.tabs_save = slow
        try:
            t = threading.Thread(target=post, args=(self.port, "/api/tabs", {}))
            t.start()
            inside.wait(5)
            self.assertEqual(self.press_update()[0], 200)
            time.sleep(1.2)
            self.assertUntouched()
            gate.set()
            t.join(5)
            self.assertUpdated()
        finally:
            sv.tabs_save = real

    def test_nothing_new_starts_once_restarting(self):
        sv, seen = self.sv, []
        sv.TAKEOVER_S = 4.0
        sv._restart_engine = lambda: (seen.append(post(self.port, "/api/build", {"cuts": []})),
                                      seen.append(self.press_update()), self.restarts.append(tree(self.app)))
        self.press_update()
        self.assertUpdated()
        for code, r in seen:
            self.assertEqual(code, 400)
            self.assertIn("restarting", r["error"])
        self.assertTrue(sv.PHONE.scans.held)


class Failing(_Update):
    def test_offline(self):
        self.offline = True
        code, r = self.press_update()
        self.assertEqual(code, 400, r)
        self.assertIn("GitHub", r["error"])
        self.assertUntouched()

    def test_a_download_that_is_not_gnomeshell(self):
        for bad in (zipped({"web/index.html": b"x"}), b"not a zip"):
            self.zip = bad
            self.assertGreaterEqual(self.press_update()[0], 400)
        self.assertIsNone(self.sv.UPDATE["staged"])
        self.assertUntouched()

    def test_a_file_that_cannot_be_written(self):
        sv, real = self.sv, os.replace
        n = []

        def replace(a, b):
            n.append(b)
            if len(n) == 3:
                raise PermissionError("held by another program")
            real(a, b)
        sv.os.replace = replace
        try:
            self.assertEqual(self.press_update()[0], 200)
            until(lambda: get(self.port, "/api/ping")["restart_error"], 8)
        finally:
            sv.os.replace = real
        self.assertUntouched()
        self.assertIn("nothing was changed", get(self.port, "/api/ping")["restart_error"])
        self.assertIsNone(sv.STATE["restarting"])

    def test_the_new_engine_never_takes_over(self):
        self.press_update()
        until(lambda: get(self.port, "/api/ping")["restart_error"], 8)
        j = get(self.port, "/api/ping")
        self.assertIn("could not restart by itself", j["restart_error"])
        self.assertIsNone(j["restarting"])
        self.assertEqual(post(self.port, "/api/build_cancel", {"id": 0})[0], 200)  # works again

    def test_another_version_put_there_by_hand(self):
        self.sv.STATE.update(busy=True)
        self.press_update()
        with open(os.path.join(self.app, "engine", "server.py"), "wb") as f:
            f.write(b"unzipped by hand")
        self.sv.STATE.update(busy=False)
        until(lambda: get(self.port, "/api/ping")["restart_error"], 8)
        self.assertEqual(tree(self.app)["web/index.html"], b"old page")
        self.assertEqual(self.restarts, [])


# A copy of GnomeShell that really updates itself: GitHub is a stand-in, and the
# new engine is started with this Python (there's no blender.exe for the package).
RUNNER = """
import os, subprocess, sys
try:
    import bpy
except ImportError:
    pass
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "engine"))
import server
def fetch(url, timeout=8):
    if "version.json" in url:
        return b'{"version": "99.0.0"}'
    with open(os.environ["FAKE_ZIP"], "rb") as f:
        return f.read()
def restart():
    subprocess.Popen([sys.executable, os.path.abspath(__file__)], stdin=subprocess.DEVNULL)
server._fetch, server._restart_engine = fetch, restart
server.main()
"""


class Restart(unittest.TestCase):
    def _engine(self):
        root = tempfile.mkdtemp()
        app, home = os.path.join(root, "app"), os.path.join(root, "home")
        os.makedirs(os.path.join(home, "Documents"))
        for d in ("engine", "web"):
            shutil.copytree(os.path.join(REPO, d), os.path.join(app, d), ignore=shutil.ignore_patterns("__pycache__", "tests"))
        with open(os.path.join(app, "run.py"), "w") as f:
            f.write(RUNNER)
        with open(os.path.join(app, "engine", "server.py"), "rb") as f:
            src = f.read()
        at = src.index(b'APP_VERSION = "') + len(b'APP_VERSION = "')
        new = src[:at] + b"99.0.0" + src[src.index(b'"', at):]
        with open(os.path.join(root, "new.zip"), "wb") as f:
            f.write(zipped({"engine/server.py": new, "web/index.html": b"<p>new page</p>"}))
        port = free_base()
        env = dict(os.environ, HOME=home, USERPROFILE=home, MOLDSHELL_PORT=str(port), MOLDSHELL_NO_BROWSER="1",
                   FAKE_ZIP=os.path.join(root, "new.zip"))
        log = open(os.path.join(root, "log.txt"), "w")
        p = subprocess.Popen([sys.executable, os.path.join(app, "run.py")], env=env, stdout=log, stderr=subprocess.STDOUT)
        self.addCleanup(self._stop, p, port, root)
        until(lambda: get(port, "/api/info"), 60)
        return port, app, home

    def _stop(self, p, port, root):
        try:
            post(port, "/api/quit", {})
        except OSError:
            pass
        p.kill()
        p.wait()
        time.sleep(1.5)
        shutil.rmtree(root, ignore_errors=True)

    def _version(self, port):
        try:
            return get(port, "/api/info")["version"]
        except (OSError, ValueError):
            return None

    def test_updating_while_a_shell_builds(self):
        import mold_shell as ms
        import shapes
        from test_sheet import specs
        shapes.clear()
        path = os.path.join(tempfile.mkdtemp(), "m.stl")
        ms._write_stl(path, *ms._world_tris(shapes.mushroom(0.6)))
        with open(path, "rb") as f:
            stl = f.read()
        port, app, home = self._engine()
        code, r = post(port, "/api/load", stl, {"X-Filename": "Gnome.stl"})
        self.assertEqual(code, 200, r)
        code, r = post(port, "/api/build", dict(specs(), settings={}))
        self.assertEqual(code, 200, r)
        code, r = post(port, "/api/update_install", {})
        self.assertEqual((code, r["waiting"]), (200, ["1 build"]))
        with open(os.path.join(app, "web", "index.html"), "rb") as f:
            self.assertNotIn(b"new page", f.read(), "files were replaced under a running build")
        until(lambda: self._version(port) == "99.0.0", 240)  # same port: the open window finds it
        folder = os.path.join(home, "Documents", "Mold Shells", "Gnome")
        self.assertTrue(os.path.isfile(os.path.join(folder, "shell.3mf")) or os.path.isfile(os.path.join(folder, "info.json")),
                        os.listdir(folder))
        self.assertEqual(get(port, "/api/builds"), [])  # the new engine
        code, r = post(port, "/api/load_recent", {"name": "Gnome"})
        self.assertEqual(code, 200, r)

    def test_closed_before_the_restart(self):
        port, app, _ = self._engine()
        get(port, "/api/ping?hold=1")
        code, r = post(port, "/api/update_install", {})
        self.assertEqual(code, 200, r)
        post(port, "/api/bye", {})
        until(lambda: self._version(port) is None, 40)  # quits, without starting another
        with open(os.path.join(app, "web", "index.html"), "rb") as f:
            self.assertEqual(f.read(), b"<p>new page</p>", "the next start wouldn't be the new version")


if __name__ == "__main__":
    unittest.main()
