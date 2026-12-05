"""The request/response contract between the Nook and its apps.

A route is fn(req) -> (status, headers, body). body is bytes, or a Path (streamed by the hub).
Raw (non-JSON) uploads arrive with req.stream (file-like, .read(n)) and req.length (Content-Length).
"""
import json
import mimetypes
import urllib.parse
from http import cookies
from pathlib import Path


# Types a browser may display inline. Never html, svg or xml: they run script on the hub's origin.
SAFE_INLINE = frozenset({
    "image/png", "image/jpeg", "image/gif", "image/webp", "image/avif", "image/bmp", "image/heic", "image/heif",
    "video/mp4", "video/webm", "video/quicktime", "video/ogg",
    "audio/mpeg", "audio/mp4", "audio/ogg", "audio/wav", "audio/webm", "audio/flac",
    "application/pdf", "text/plain",
})
SCRIPTY = frozenset({"text/html", "application/xhtml+xml", "image/svg+xml", "text/xml", "application/xml",
                     "text/javascript", "application/javascript"})


class Request:
    def __init__(self, method, path, query, body, remote, headers=None, stream=None, length=None):
        self.method = method      # "GET" | "POST"
        self.path = path          # "/status" (the part after /api/<app>)
        self.query = query        # {"id": "3"}
        self.body = body          # parsed JSON for POST, {} for GET
        self.remote = remote      # True when it comes from another device (a phone)
        self.headers = headers or {}
        self.stream = stream      # file-like for a raw streamed body, None for JSON requests
        self.length = length      # Content-Length of a raw body (int), else None

    # ---- reading ----
    def cookie(self, name):
        c = cookies.SimpleCookie(self.headers.get("Cookie", ""))
        return c[name].value if name in c else None

    def str(self, key, default="", max_len=2000):
        """A string field from the JSON body, trimmed and length-capped."""
        return str(self.body.get(key, default) or default).strip()[:max_len]

    # ---- responses ----
    @staticmethod
    def json(obj, code=200, headers=None):
        return code, {"Content-Type": "application/json", "Cache-Control": "no-store", **(headers or {})}, json.dumps(obj).encode()

    @staticmethod
    def error(msg, code=400):
        return Request.json({"error": msg}, code)

    @staticmethod
    def file(path, download_name=None, inline=False, content_type=None):
        """Serve a file. Only SAFE_INLINE types ever display inline; script-capable ones go out as opaque downloads."""
        path = Path(path)
        ctype = (content_type or mimetypes.guess_type(path.name)[0] or "application/octet-stream").split(";")[0].strip().lower()
        if ctype not in SAFE_INLINE:
            inline = False
            if ctype in SCRIPTY:
                ctype = "application/octet-stream"
        out_type = ctype + "; charset=utf-8" if ctype == "text/plain" else ctype
        headers = {"Content-Type": out_type, "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"}
        if ctype != "application/pdf":  # Chrome's PDF viewer won't load under sandbox; PDF scripts run in the viewer, not on our origin
            headers["Content-Security-Policy"] = "sandbox"
        if download_name or not inline:
            how = "inline" if inline else "attachment"
            headers["Content-Disposition"] = f"{how}; filename*=UTF-8''{urllib.parse.quote(download_name or path.name)}"
        return 200, headers, path


def with_headers(resp, **extra):
    """Add headers to a response tuple: with_headers(req.json(...), **{"Set-Cookie": c})"""
    code, headers, body = resp
    return code, {**headers, **extra}, body
