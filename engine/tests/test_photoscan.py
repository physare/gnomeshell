"""Tests for the link with the phone: codes, photos that don't arrive whole,
and scans left half built.

    python engine/tests/test_photoscan.py   (needs numpy only)
"""
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import photoscan as ps  # noqa: E402
from test_start import until  # noqa: E402

JPEG = b"\xff\xd8" + b"x" * 5000


class Link(unittest.TestCase):
    def setUp(self):
        ps._GUESSES.clear()
        self.scans = ps.Scans(tempfile.mkdtemp())
        self.scans.set(auto_build=False)
        self.httpd = ps.PhoneServer(("127.0.0.1", 0), ps.make_phone_handler(self.scans, "1"))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def ask(self, how, path, body=None, code=None, length=None):
        c = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        c.putrequest(how, path)
        c.putheader("X-GnomeShell-Code", self.scans.settings["code"] if code is None else code)
        if body is not None:
            c.putheader("Content-Length", str(len(body) if length is None else length))
        c.endheaders()
        if body:
            c.send(body)
        if length is not None:
            c.sock.shutdown(1)  # the phone is gone
        r = c.getresponse()
        got = r.status, json.loads(r.read())
        c.close()
        return got

    def new(self):
        return self.ask("POST", "/phone/scans", b'{"name": "Gnome"}')[1]["id"]

    def photo(self, sid, **kw):
        return self.ask("PUT", f"/phone/scans/{sid.replace(' ', '%20')}/photos/IMG_001.jpg", JPEG, **kw)

    def test_a_photo_arrives(self):
        sid = self.new()
        self.assertEqual(self.photo(sid), (200, {"photos": 1}))
        with open(os.path.join(self.scans.folder(sid), "photos", "IMG_001.jpg"), "rb") as f:
            self.assertEqual(f.read(), JPEG)

    def test_half_a_photo_is_not_kept(self):
        sid = self.new()
        self.assertEqual(self.photo(sid, length=len(JPEG) * 2)[0], 400)
        self.assertEqual(os.listdir(os.path.join(self.scans.folder(sid), "photos")), [])
        until(lambda: self.scans.sending == 0, 10)  # counted off just after the answer

    def test_the_same_wrong_code_counts_once(self):
        wrong = "x"
        for _ in range(ps.GUESSES_MAX + 5):
            self.assertFalse(self.ask("GET", "/phone/hello", code=wrong)[1]["paired"])
        self.assertTrue(self.ask("GET", "/phone/hello")[1]["paired"])

    def test_guessing_locks_and_a_new_code_unlocks(self):
        for k in range(ps.GUESSES_MAX):
            self.ask("GET", "/phone/hello", code=f"no{k}")
        r = self.ask("GET", "/phone/hello")[1]
        self.assertEqual((r["paired"], r["locked"]), (False, True))
        self.assertIn("Too many", self.ask("POST", "/phone/scans", b"{}")[1]["error"])
        self.scans.set(new_code=True)
        self.assertTrue(self.ask("GET", "/phone/hello")[1]["paired"])

    def test_a_length_that_makes_no_sense(self):
        for n in ("-5", "lots"):
            self.assertEqual(self.ask("POST", "/phone/scans", b"", length=n)[0], 200, n)
        until(lambda: self.scans.sending == 0, 10)  # counted off just after the answer

    def test_a_phone_that_goes_quiet_is_let_go(self):
        self.assertTrue(ps.make_phone_handler(self.scans, "1").timeout)


class Folders(unittest.TestCase):
    def test_a_build_cut_short_says_so(self):
        root = tempfile.mkdtemp()
        s = ps.Scans(root)
        ids = [s.new(n) for n in ("one", "two", "three")]
        for i, st in zip(ids, ("building", "queued", "done")):
            s.put_status(i, state=st)
        again = ps.Scans(root)
        self.assertEqual([again.status(i)["state"] for i in ids], ["stopped", "stopped", "done"])

    def test_settings_that_are_no_settings(self):
        root = tempfile.mkdtemp()
        with open(os.path.join(root, "phone.json"), "w") as f:
            f.write("[1]")
        self.assertRegex(ps.Scans(root).settings["code"], r"^\d{6}$")


class Reading(unittest.TestCase):
    def test_a_photo_without_points_does_not_shift_the_rest(self):
        path = os.path.join(tempfile.mkdtemp(), "images.txt")
        with open(path, "w") as f:
            f.write("# made up\n1 1 0 0 0 0 0 0 1 photos/a.jpg\n\n2 1 0 0 0 1 2 3 1 photos/b.jpg\n5 6 7\n")
        got = ps.read_images_txt(path)
        self.assertEqual([got[k]["name"] for k in (1, 2)], ["photos/a.jpg", "photos/b.jpg"])
        self.assertEqual([len(got[k]["points2D"]) for k in (1, 2)], [0, 1])

    def test_a_small_mesh_is_kept(self):
        co = np.array([[0, 0, 5], [10, 0, 5], [0, 10, 5], [0, 0, 15.0]])
        tris = np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [0, 3, 2]])
        r = ps.clean_mesh(co, tris, {"ok": True, "M": np.eye(4)})
        self.assertEqual(r["triangles"], 4)


if __name__ == "__main__":
    unittest.main()
