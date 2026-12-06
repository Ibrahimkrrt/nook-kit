import io
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from nookkit import store
from nookkit.http import Request
from nookkit.uploads import UploadError, Uploads


def body(data, length=None):
    return Request("POST", "/", {}, {}, False, {}, io.BytesIO(data), len(data) if length is None else length)


class UploadsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.db = store.Database(self.tmp / "t.db")
        self.parts = self.tmp / "parts"
        self.up = Uploads(self.db, self.parts, min_free=0)
        self.dest = self.tmp / "out"

    def test_two_pieces_then_finish(self):
        uid = self.up.start("a.bin", 10)
        self.assertEqual(self.up.put(body(b"012345"), uid, 0), 6)
        self.assertEqual(self.up.put(body(b"6789"), uid, 6), 10)
        path = self.up.finish(uid, self.dest)
        self.assertEqual(path.read_bytes(), b"0123456789")
        self.assertTrue(self.up.status(uid)["done"])

    def test_resume_after_short_put(self):
        uid = self.up.start("a.bin", 6)
        with self.assertRaises(UploadError):
            self.up.put(body(b"abc", 6), uid, 0)
        self.assertEqual(self.up.status(uid)["received"], 3)
        self.up.put(body(b"def"), uid, 3)
        self.assertEqual(self.up.finish(uid, self.dest).read_bytes(), b"abcdef")

    def test_wrong_offset(self):
        uid = self.up.start("a.bin", 10)
        with self.assertRaises(UploadError):
            self.up.put(body(b"abc"), uid, 5)

    def test_put_over_size(self):
        uid = self.up.start("a.bin", 4)
        with self.assertRaises(UploadError):
            self.up.put(body(b"abcdef"), uid, 0)
        self.assertEqual((self.parts / f"{uid}.part").stat().st_size, 0)

    def test_put_short_body(self):
        uid = self.up.start("a.bin", 4)
        req = Request("POST", "/", {}, {}, False, {}, io.BytesIO(b"abc"), None)
        with self.assertRaises(UploadError):
            self.up.put(req, uid, 0)

    def test_piece_too_big(self):
        up = Uploads(self.db, self.parts, min_free=0, piece_max=4)
        uid = up.start("a.bin", 10)
        with self.assertRaises(UploadError):
            up.put(body(b"12345"), uid, 0)

    def test_finish_incomplete(self):
        uid = self.up.start("a.bin", 10)
        self.up.put(body(b"123"), uid, 0)
        with self.assertRaises(UploadError):
            self.up.finish(uid, self.dest)

    def test_finish_unique(self):
        names = []
        for _ in range(2):
            uid = self.up.start("IMG_0001.JPG", 1)
            self.up.put(body(b"x"), uid, 0)
            names.append(self.up.finish(uid, self.dest).name)
        self.assertEqual(names, ["IMG_0001.JPG", "IMG_0001 (2).JPG"])

    def test_finish_name_traversal(self):
        uid = self.up.start("../../evil.sh", 1)
        self.up.put(body(b"x"), uid, 0)
        path = self.up.finish(uid, self.dest)
        self.assertEqual(path.parent, self.dest)
        self.assertEqual(path.name, "evil.sh")

    def test_min_free(self):
        up = Uploads(self.db, self.parts, min_free=10**18)
        with self.assertRaises(UploadError):
            up.start("a", 1)

    def test_put_whole(self):
        data = os.urandom(MB)
        path = self.up.put_whole(body(data), "big.bin", "phone", self.dest)
        self.assertEqual(path.read_bytes(), data)

    def test_put_whole_incomplete(self):
        with self.assertRaises(UploadError):
            self.up.put_whole(body(b"abcd", 10), "x.bin", "", self.dest)
        self.assertEqual(self.db.all("SELECT id FROM uploads"), [])
        self.assertEqual(list(self.parts.glob("*.part")), [])

    def test_cancel(self):
        uid = self.up.start("a.bin", 3)
        self.up.cancel(uid)
        self.assertFalse((self.parts / f"{uid}.part").exists())
        with self.assertRaises(UploadError):
            self.up.status(uid)

    def _blocked_put(self, uid):
        """Start a put on uid whose stream blocks until released; returns (event, thread, errors)."""
        gate, started = threading.Event(), threading.Event()

        class Slow(io.BytesIO):
            def read(self, n=-1):
                started.set()
                gate.wait(5)
                return super().read(n)

        req = Request("POST", "/", {}, {}, False, {}, Slow(b"abc"), 3)
        errors = []

        def run():
            try:
                self.up.put(req, uid, 0)
            except UploadError as e:
                errors.append(e)

        t = threading.Thread(target=run)
        t.start()
        self.assertTrue(started.wait(2))
        return gate, t, errors

    def test_parallel_puts_do_not_block(self):
        a, b = self.up.start("a.bin", 3), self.up.start("b.bin", 3)
        gate, t, errors = self._blocked_put(a)
        done = threading.Thread(target=lambda: self.up.put(body(b"xyz"), b, 0))
        done.start()
        done.join(2)
        finished = not done.is_alive()
        gate.set()
        t.join()
        self.assertTrue(finished)
        self.assertEqual(errors, [])
        self.assertEqual(self.up.status(a)["received"], 3)

    def test_concurrent_put_same_id_refused(self):
        a = self.up.start("a.bin", 3)
        gate, t, errors = self._blocked_put(a)
        try:
            with self.assertRaises(UploadError):
                self.up.put(body(b"abc"), a, 0)
            with self.assertRaises(UploadError):
                self.up.finish(a, self.dest)
            with self.assertRaises(UploadError):
                self.up.cancel(a)
        finally:
            gate.set()
            t.join()

    def test_zero_byte_file(self):
        uid = self.up.start("empty.txt", 0)
        path = self.up.finish(uid, self.dest)
        self.assertTrue(path.exists())
        self.assertEqual(path.read_bytes(), b"")

    def _age(self, uid, secs):
        t = time.time() - secs
        os.utime(self.parts / f"{uid}.part", (t, t))
        self.db.run("UPDATE uploads SET created = ? WHERE id = ?", (t, uid))

    def test_sweep_removes_stale_unfinished(self):
        uid = self.up.start("a.bin", 10)
        self.up.put(body(b"abc"), uid, 0)
        self.assertEqual(self.up.sweep(now=time.time() + 30 * 86400), 1)
        self.assertFalse((self.parts / f"{uid}.part").exists())
        with self.assertRaises(UploadError):
            self.up.status(uid)

    def test_sweep_keeps_recent(self):
        uid = self.up.start("a.bin", 10)
        self.assertEqual(self.up.sweep(now=time.time()), 0)
        self.assertTrue((self.parts / f"{uid}.part").exists())
        self.assertEqual(self.up.status(uid)["id"], uid)

    def test_sweep_uses_part_mtime(self):
        uid = self.up.start("a.bin", 10)
        self.db.run("UPDATE uploads SET created = ? WHERE id = ?", (time.time() - 10 * 86400, uid))
        now = time.time()
        os.utime(self.parts / f"{uid}.part", (now, now))
        self.assertEqual(self.up.sweep(now=now), 0)
        self.assertEqual(self.up.status(uid)["id"], uid)

    def test_sweep_keeps_finished(self):
        uid = self.up.start("a.bin", 3)
        self.up.put(body(b"abc"), uid, 0)
        path = self.up.finish(uid, self.dest)
        self.assertEqual(self.up.sweep(now=time.time() + 30 * 86400), 0)
        self.assertEqual(self.up.finish(uid, self.dest), path)

    def test_sweep_skips_busy(self):
        uid = self.up.start("a.bin", 10)
        self.up._busy.add(uid)
        self.assertEqual(self.up.sweep(now=time.time() + 30 * 86400), 0)
        self.assertTrue((self.parts / f"{uid}.part").exists())
        self.assertEqual(self.up.status(uid)["id"], uid)

    def test_sweep_removes_orphan_parts(self):
        old = time.time() - 10 * 86400
        orphan = self.parts / "zzz.part"
        other = self.parts / "keep.txt"
        orphan.write_bytes(b"x")
        other.write_bytes(b"x")
        for p in (orphan, other):
            os.utime(p, (old, old))
        self.assertEqual(self.up.sweep(), 1)
        self.assertFalse(orphan.exists())
        self.assertTrue(other.exists())

    def test_init_sweeps(self):
        uid = self.up.start("a.bin", 10)
        self._age(uid, 10 * 86400)
        Uploads(self.db, self.parts, min_free=0)
        self.assertFalse((self.parts / f"{uid}.part").exists())


MB = 1024 * 1024

if __name__ == "__main__":
    unittest.main()
