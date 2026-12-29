"""Tests for the local server: names, files, undoing a change that failed, and
requests that don't arrive whole.

    python engine/tests/test_server.py [Names|Files|Scan|Requests]   (needs Blender or the bpy package)
"""
import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from unittest import mock

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]
os.environ["HOME"] = tempfile.mkdtemp()

import mold_shell as ms  # noqa: E402
import server  # noqa: E402
from test_start import until  # noqa: E402

server.OUT_ROOT = tempfile.mkdtemp()
server.SETTINGS_FILE = os.path.join(server.OUT_ROOT, "settings.json")


def box_stl(size=(60.0, 60.0, 60.0)):
    """A closed box as the bytes of an STL."""
    s = np.array(size)
    co = np.array([[x, y, z] for x in (0, 1) for y in (0, 1) for z in (0, 1)], float) * s
    tris = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1], [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])
    path = os.path.join(server.OUT_ROOT, "made.stl")
    ms._write_stl(path, co, tris)
    with open(path, "rb") as f:
        return f.read()


class Names(unittest.TestCase):
    def test_a_dot_in_a_name_stays(self):
        self.assertEqual(server.safe_name("gnome v1.5.stl"), "gnome v1.5")
        self.assertEqual(server.folder_name("gnome v1.5"), "gnome v1.5")

    def test_names_windows_keeps_for_itself(self):
        for n in ("con.stl", "NUL.stl", "com1.stl"):
            self.assertTrue(server.safe_name(n).endswith(" scan"), n)

    def test_no_way_out_of_the_folder(self):
        for n in ("..", "../../x", "", ".", None):
            self.assertNotIn("/", server.folder_name(n))
            self.assertNotIn(server.folder_name(n), ("", ".", ".."))

    def test_parts_past_the_alphabet(self):
        self.assertEqual([server.part_letters(k) for k in (0, 25, 26, 27, 52)], ["A", "Z", "AA", "AB", "BA"])


class Files(unittest.TestCase):
    def test_settings_survive_a_broken_file(self):
        for text in ("[]", "null", "{", "\"x\""):
            with open(server.SETTINGS_FILE, "w") as f:
                f.write(text)
            self.assertEqual(server.load_settings()["wall_mm"], server.DEFAULT_SETTINGS["wall_mm"], text)

    def test_many_writers_leave_one_whole_file(self):
        path = os.path.join(server.OUT_ROOT, "many.json")
        ts = [threading.Thread(target=lambda k=k: [server._write_json(path, {"k": [k] * 2000}) for _ in range(20)]) for k in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        with open(path) as f:
            self.assertEqual(len(set(json.load(f)["k"])), 1)
        self.assertEqual([f for f in os.listdir(server.OUT_ROOT) if f.startswith("many.json") and f != "many.json"], [])

    def test_a_shell_build_replaces_only_its_own(self):
        for f in ("scan.stl", "prepared.stl", "gnome - model.stl", "gnome - paint mask.stl", "gnome - paint mask.3mf", "gnome - part A.stl"):
            self.assertFalse(server._shell_file(f), f)
        for f in ("shell.3mf", "SHELL_1.stl", "test_slices.3mf"):
            self.assertTrue(server._shell_file(f), f)


class Scan(unittest.TestCase):
    def test_a_dotted_name_opens_again(self):
        server.job_load(box_stl(), "gnome v1.5.stl")
        server.job_load(box_stl((20.0, 20.0, 20.0)), "other.stl")
        self.assertEqual(server.job_load_recent("gnome v1.5")["dims"], [60.0, 60.0, 60.0])

    def test_a_flat_file_is_refused_and_the_open_scan_stays(self):
        server.job_load(box_stl(), "kept.stl")
        with self.assertRaises(RuntimeError):
            server.job_load(box_stl((60.0, 60.0, 0.0)), "flat.stl")
        self.assertEqual(server.STATE["name"], "kept")
        self.assertFalse(os.path.isdir(os.path.join(server.OUT_ROOT, "flat")))

    def test_a_change_that_fails_is_taken_back(self):
        server.job_load(box_stl(), "whole.stl")
        server.job_prep("scale", 2)
        with mock.patch.object(server, "_settle", side_effect=RuntimeError("no")):
            with self.assertRaises(RuntimeError):
                server.job_prep("trim_base", 20)
        co, _ = ms._world_tris(server._latex())
        np.testing.assert_allclose(np.ptp(co, axis=0), 120, atol=1e-3)
        self.assertEqual(len(server.STATE["scan_undo"]), 1)
        self.assertEqual(server.job_prep("undo")["dims"], [60.0, 60.0, 60.0])

    def test_trimming_all_of_it_is_refused(self):
        server.job_load(box_stl(), "trim.stl")
        for v in (0, -5, 60, 1e9, float("nan")):
            with self.assertRaises(RuntimeError):
                server.job_prep("trim_base", v)
        self.assertEqual(server.job_prep("trim_base", 20)["dims"], [60.0, 60.0, 40.0])

    def test_the_plan_of_a_split_counts_what_lies_between_the_corners(self):
        server.job_load(box_stl((20.0, 20.0, 600.0)), "post.stl")
        cut = {"point": [0, 0, 100], "normal": [0, 0, 1], "kind": "level"}
        low, high = server.job_split_plan([cut])["parts"]
        self.assertAlmostEqual(low["dims"][2], 110, delta=2.5)  # with its peg
        self.assertAlmostEqual(high["dims"][2], 500, delta=2.5)
        self.assertFalse(high["fits"])

    def test_an_insert_in_a_contour_shell_is_refused_before_the_build(self):
        server.job_load(box_stl(), "insert.stl")
        snap = mock.Mock(side_effect=OSError("asked for"))  # what a build that is let through does first
        for style, args, wrong in (("CONTOUR", {}, RuntimeError), ("BOX", {}, OSError), ("CONTOUR", {"slices_only": True}, OSError)):
            with self.assertRaises(wrong):
                server.build_enqueue({"cuts": [], "settings": {"shell_style": style}, "insert": {"on": True}, **args}, snap)
        self.assertEqual(snap.call_count, 2)


class Requests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = server.EngineServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def say(self, head, body=b"", finish=True):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        s.sendall(head.replace("\n", "\r\n").encode() + body)
        if finish:
            s.shutdown(socket.SHUT_WR)
        out = b""
        while True:
            b = s.recv(65536)
            if not b:
                break
            out += b
        s.close()
        return int(out.split()[1]) if out else None

    def head(self, what, **kw):
        return f"{what} HTTP/1.0\nHost: 127.0.0.1\n" + "".join(f"{k.replace('_', '-')}: {v}\n" for k, v in kw.items()) + "\n"

    def test_lengths_that_make_no_sense(self):
        self.assertEqual(self.say(self.head("POST /api/tabs", Content_Length="lots")), 400)
        self.assertEqual(self.say(self.head("POST /api/settings", Content_Length="50"), b"{}"), 400)
        self.assertEqual(self.say(self.head("POST /api/settings", Content_Length="-1")), 400)
        until(lambda: server.STATE["writing"] == 0, 10)  # counted off just after the answer

    def test_a_get_that_fails_still_answers(self):
        self.assertEqual(self.say(self.head("GET /api/pieces?id=x")), 500)

    def test_only_this_computer(self):
        self.assertEqual(self.say("GET /api/settings HTTP/1.0\nHost: evil.example\n\n"), 403)
        self.assertEqual(self.say(self.head("POST /api/settings", Origin="http://evil.example", Content_Length="2"), b"{}"), 403)
        self.assertEqual(self.say(self.head("GET /../engine/server.py")), 403)


if __name__ == "__main__":
    unittest.main()
