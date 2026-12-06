"""Resumable streamed uploads: big files arrive as raw bodies, in pieces, and survive a dropped connection.

    up = Uploads(db, data_dir("app") / "parts")
    uid = up.start(req.str("name"), size, device)        # POST /upload/start
    received = up.put(req, uid, int(req.query["offset"]))  # PUT pieces; resume from up.status(uid)["received"]
    path = up.finish(uid, dest_folder)                    # POST /upload/finish
    path = up.put_whole(req, name, device, dest_folder)   # one raw body, no pieces

Unfinished uploads idle for `stale_after` (default 3 days) are swept at startup and at most hourly on start().
"""
import os
import secrets
import shutil
import threading
import time
from pathlib import Path

from . import files

MB = 1024 * 1024
GB = 1024 * MB
CHUNK = 64 * 1024


class UploadError(ValueError):
    """Message is safe to show to the user."""


class Uploads:
    def __init__(self, db, parts_dir, min_free=2 * GB, piece_max=8 * MB, stale_after=3 * 24 * 3600):
        self.db = db
        self.parts_dir = Path(parts_dir)
        self.min_free = min_free
        self.piece_max = piece_max
        self.stale_after = stale_after
        self._last_sweep = 0.0
        self.parts_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._lock = threading.Lock()   # bookkeeping only, never held while streaming
        self._busy = set()              # ids with a piece in flight
        db.ensure("CREATE TABLE IF NOT EXISTS uploads (id TEXT PRIMARY KEY, name TEXT NOT NULL, size INTEGER NOT NULL, "
                  "received INTEGER NOT NULL DEFAULT 0, device TEXT NOT NULL DEFAULT '', created REAL NOT NULL, done_path TEXT)")
        try:
            self.sweep()
        except OSError:
            pass

    def sweep(self, now=None):
        """Remove unfinished uploads idle for stale_after seconds and orphan .part files; returns how many."""
        now = time.time() if now is None else now
        self._last_sweep = now
        removed = 0
        for row in self.db.all("SELECT id, created FROM uploads WHERE done_path IS NULL"):
            upload_id = row["id"]
            part = self._part(upload_id)
            try:
                last = max(row["created"], part.stat().st_mtime)
            except FileNotFoundError:
                last = row["created"]
            if now - last <= self.stale_after:
                continue
            with self._lock:
                if upload_id in self._busy:
                    continue
                try:
                    part.unlink()
                except FileNotFoundError:
                    pass
                self.db.run("DELETE FROM uploads WHERE id = ? AND done_path IS NULL", (upload_id,))
            removed += 1
        for part in self.parts_dir.glob("*.part"):
            if not part.is_file() or part.is_symlink():
                continue
            with self._lock:
                if self.db.one("SELECT 1 FROM uploads WHERE id = ?", (part.stem,)) is not None:
                    continue
                try:
                    if now - part.stat().st_mtime <= self.stale_after:
                        continue
                    part.unlink()
                except FileNotFoundError:
                    continue
            removed += 1
        return removed

    def _part(self, upload_id):
        return self.parts_dir / f"{upload_id}.part"

    def _row(self, upload_id):
        row = self.db.one("SELECT * FROM uploads WHERE id = ?", (upload_id,))
        if row is None:
            raise UploadError("Unknown upload")
        return row

    def start(self, name, size, device=""):
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise UploadError("Invalid file size")
        if shutil.disk_usage(self.parts_dir).free - size < self.min_free:
            raise UploadError("Not enough free space on the PC")
        if time.time() - self._last_sweep > 3600:
            try:
                self.sweep()
            except OSError:
                pass
        upload_id = secrets.token_urlsafe(12)
        self.db.run("INSERT INTO uploads (id, name, size, received, device, created) VALUES (?, ?, ?, 0, ?, ?)",
                    (upload_id, str(name)[:1000], size, str(device)[:60], time.time()))
        fd = os.open(self._part(upload_id), os.O_WRONLY | os.O_CREAT, 0o600)
        os.close(fd)
        return upload_id

    def _write(self, req, upload_id, offset, length):
        """Stream up to `length` bytes of req.stream into the part file at offset; returns bytes written."""
        written = 0
        with open(self._part(upload_id), "r+b") as f:
            f.seek(offset)
            while written < length:
                chunk = req.stream.read(min(CHUNK, length - written))
                if not chunk:
                    break
                f.write(chunk)
                written += len(chunk)
            f.truncate(offset + written)
        return written

    def put(self, req, upload_id, offset):
        try:
            offset = int(offset)
        except (TypeError, ValueError):
            raise UploadError("Invalid offset") from None
        with self._lock:
            row = self._row(upload_id)
            if upload_id in self._busy:
                raise UploadError("That upload is already sending")
            if row["done_path"] is not None:
                raise UploadError("Upload already finished")
            if offset != row["received"]:
                raise UploadError("Wrong offset")
            if req.length is None or req.stream is None:
                raise UploadError("Missing Content-Length")
            if req.length > self.piece_max:
                raise UploadError("Piece too big")
            if offset + req.length > row["size"]:
                raise UploadError("Piece goes past the end of the file")
            self._busy.add(upload_id)
        written = 0
        try:
            written = self._write(req, upload_id, offset, req.length)
        finally:
            with self._lock:
                self.db.run("UPDATE uploads SET received = ? WHERE id = ?", (offset + written, upload_id))
                self._busy.discard(upload_id)
        if written < req.length:
            raise UploadError("incomplete piece")
        return offset + written

    def put_whole(self, req, name, device, dest_folder):
        if req.length is None or req.stream is None:
            raise UploadError("Missing Content-Length")
        upload_id = self.start(name, req.length, device)
        try:
            written = self._write(req, upload_id, 0, req.length)
            self.db.run("UPDATE uploads SET received = ? WHERE id = ?", (written, upload_id))
            if written < req.length:
                raise UploadError("incomplete upload")
            return self.finish(upload_id, dest_folder)
        except BaseException:
            row = self.db.one("SELECT done_path FROM uploads WHERE id = ?", (upload_id,))
            if row is not None and row["done_path"] is None:
                self.cancel(upload_id)
            raise

    def status(self, upload_id):
        row = self._row(upload_id)
        return {"id": row["id"], "name": row["name"], "size": row["size"], "received": row["received"],
                "done": row["done_path"] is not None}

    def finish(self, upload_id, dest_folder):
        with self._lock:
            row = self._row(upload_id)
            if upload_id in self._busy:
                raise UploadError("That upload is still sending")
            if row["done_path"] is not None:
                return Path(row["done_path"])
            if row["received"] != row["size"]:
                raise UploadError("Upload not complete")
            dest_folder = Path(dest_folder)
            dest_folder.mkdir(parents=True, exist_ok=True)
            target = files.unique_path(dest_folder, files.clean_name(row["name"]))
            if not files.inside(target, dest_folder):
                raise UploadError("Invalid file name")
            os.replace(self._part(upload_id), target)
            self.db.run("UPDATE uploads SET done_path = ? WHERE id = ?", (str(target), upload_id))
            return target

    def cancel(self, upload_id):
        with self._lock:
            if upload_id in self._busy:
                raise UploadError("That upload is still sending")
        try:
            self._part(upload_id).unlink()
        except FileNotFoundError:
            pass
        self.db.run("DELETE FROM uploads WHERE id = ?", (upload_id,))
