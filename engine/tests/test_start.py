"""Tests for starting GnomeShell when its port is taken or an older one is
running. Stand-ins play the other program and the older engine; the engine
started is the real one.

    python engine/tests/test_start.py [Start|Launcher]   (Start needs Blender or the bpy package)
"""
import json
import os
import random
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SERVER = os.path.join(REPO, "engine", "server.py")


def get(port, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
        return json.loads(r.read())


def post(port, path, body, headers=None):
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers or {}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def until(fn, seconds):
    end = time.time() + seconds
    while True:
        try:
            if fn():
                return
        except (OSError, ValueError):
            pass
        if time.time() > end:
            raise AssertionError(f"not within {seconds} s")
        time.sleep(0.2)


def free_base():
    """Ten free ports in a row, away from those of a group running side by side."""
    for base in random.sample(range(20000, 60000, 10), 200):
        socks = []
        try:
            for p in range(base, base + 10):
                s = socket.socket()
                s.bind(("127.0.0.1", p))
                socks.append(s)
            return base
        except OSError:
            continue
        finally:
            for s in socks:
                s.close()


class Other:
    """Another program on a port: a web server, or (with info) an older GnomeShell."""

    def __init__(self, port, info=None, quits=True):
        other = self
        self.asked = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, code, body):
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if info is not None and self.path == "/api/info":
                    return self.send(200, json.dumps(info).encode())
                self.send(404, b"not found")

            def do_POST(self):
                other.asked.append(self.path)
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send(200, b"{}")
                if quits and self.path == "/api/quit":
                    threading.Thread(target=other.close, daemon=True).start()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), H)
        self.closed = False
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        if not self.closed:
            self.closed = True
            self.httpd.shutdown()
            self.httpd.server_close()


class Start(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.home, "Documents"))
        self.base = free_base()
        self.log = os.path.join(self.home, "log.txt")
        self.addCleanup(shutil.rmtree, self.home, True)

    def other(self, offset=0, **kw):
        o = Other(self.base + offset, **kw)
        self.addCleanup(o.close)
        return o

    def start(self):
        env = dict(os.environ, HOME=self.home, USERPROFILE=self.home, MOLDSHELL_PORT=str(self.base), MOLDSHELL_NO_BROWSER="1")
        with open(self.log, "w") as log:
            p = subprocess.Popen([sys.executable, SERVER], env=env, stdout=log, stderr=subprocess.STDOUT)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        return p

    def engine_on(self, offset):
        self.start()
        until(lambda: get(self.base + offset, "/api/info").get("blender"), 60)

    def test_the_port_is_free(self):
        self.engine_on(0)

    def test_another_program_has_the_port(self):
        php = self.other()
        self.engine_on(1)
        self.assertEqual(php.asked, [], "it was told to do something")
        with self.assertRaises(urllib.error.HTTPError):  # still there
            get(self.base, "/icon.png")

    def test_other_programs_answering_oddly(self):
        for i, info in enumerate((5, "out_root", ["out_root"])):
            self.other(i, info=info)
        self.engine_on(3)

    def test_an_older_gnomeshell_is_asked_to_quit(self):
        old = self.other(info={"version": "0.17.0", "out_root": "x"})
        self.engine_on(0)
        self.assertEqual(old.asked, ["/api/quit"])

    def test_an_older_one_further_along_gives_up_its_port(self):
        php = self.other()
        old = self.other(1, info={"version": "0.17.0", "out_root": "x"})
        real = old.close
        old.close = lambda: (php.close(), real())  # the other program leaves at the same moment
        self.engine_on(1)  # where the open window is, though the first port is free now

    def test_an_older_gnomeshell_that_will_not_quit(self):
        old = self.other(info={"version": "0.17.0", "out_root": "x"}, quits=False)
        self.engine_on(1)
        self.assertEqual(old.asked, ["/api/quit"])
        self.assertEqual(get(self.base, "/api/info")["version"], "0.17.0")

    def test_this_version_already_running(self):
        with open(SERVER, encoding="utf-8") as f:
            version = f.read().split('APP_VERSION = "')[1].split('"')[0]
        same = self.other(info={"version": version, "out_root": "x"})
        self.assertEqual(self.start().wait(60), 0)
        self.assertEqual(same.asked, [])

    def test_no_port_free(self):
        for i in range(10):
            self.other(i)
        self.assertEqual(self.start().wait(60), 1)
        with open(self.log) as f:
            self.assertIn("No free port", f.read())


class Launcher(unittest.TestCase):
    """GnomeShell.bat can't run here, so this checks its shape."""

    def setUp(self):
        with open(os.path.join(REPO, "GnomeShell.bat"), "rb") as f:
            self.bat = f.read()

    def test_an_older_launcher_stops_at_the_guard(self):
        # 0.17.13 to 0.23.0 shipped a 1731 byte launcher whose last line starts Blender: cmd reads on from there
        rest = self.bat[1731:].split(b"\r\n")
        self.assertEqual(set(rest[0]), {ord(":")})
        then = next(x for x in rest[1:] if not x.startswith(b"rem "))
        self.assertEqual(then, b'if not "%GS_LAUNCHER%"=="2" exit /b')
        self.assertIn(b'set "GS_LAUNCHER=2"', self.bat[:self.bat.index(b"setlocal")])

    def test_launch_and_exit_are_one_block(self):
        self.assertTrue(self.bat.rstrip().endswith(
            b'(\r\n  "%BL%" -b --factory-startup --python "%HERE%engine\\server.py" > "%LOG%" 2>&1\r\n  exit /b\r\n)'))
        self.assertEqual(self.bat.count(b"\n"), self.bat.count(b"\r\n"))


if __name__ == "__main__":
    unittest.main()
