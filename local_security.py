"""Loopback request boundaries and per-user protection for private attachments."""
import asyncio
import ctypes
import re
import sys

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse


class LocalRequests:
    """Reject cross-origin API requests and cap uploads before parsing multipart data."""

    upload_routes = {"/api/imports", "/api/profile", "/api/resume/preview", "/api/resume", "/api/resume/check"}
    # Serve only the UI bundle. A document or .env accidentally dropped here is private.
    assets = re.compile(r"/web/(?:(?:app|global|resume|studio)\.js|(?:style|studio)\.css|index\.html|"
                        r"(?:mark|landscape|icons)\.svg|inter\.woff2|icons/[a-z0-9_-]+\.svg)")
    headers = {
        "Content-Security-Policy": (
            "default-src 'self'; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'self'; frame-src 'none'; worker-src 'none'"
        ),
        "X-Frame-Options": "DENY",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Cross-Origin-Opener-Policy": "same-origin",
    }

    def __init__(self, app, port):
        self.app = app
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.uploads = 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        path = scope["path"]
        headers = Headers(scope=scope)
        host = headers.get("host")
        api = path.startswith("/api/")
        uploading = path in self.upload_routes and scope["method"] == "POST"

        async def secure_send(message):
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                out.update(self.headers)
                out["Cache-Control"] = "no-cache" if path.startswith("/web/") else "no-store"
            await send(message)

        async def reject(code, detail):
            await JSONResponse({"detail": detail}, code)(scope, receive, secure_send)

        if (len(headers.getlist("host")) != 1 or host not in self.hosts
                or any(origin != f"http://{host}" for origin in headers.getlist("origin"))
                or (api and (headers.getlist("x-jobpilot") != ["local"]
                             or headers.get("sec-fetch-site", "same-origin") != "same-origin"))):
            return await reject(403, "Use the local Jobpilot window.")
        if path.startswith("/web/") and not self.assets.fullmatch(path):
            return await reject(404,"Asset unavailable.")
        if scope["method"] not in ("GET","HEAD","POST"):
            return await reject(405, "Unsupported method.")
        if scope["method"] != "POST":
            return await self.app(scope, receive, secure_send)

        limit = 11_000_000 if uploading else 128_000
        sizes = headers.getlist("content-length")
        if sizes and (len(sizes) != 1 or not sizes[0].isascii() or not sizes[0].isdigit() or len(sizes[0]) > 10):
            return await reject(400, "Invalid request length.")
        if sizes and int(sizes[0]) > limit:
            return await reject(413, "Request too large.")
        if uploading and self.uploads >= 2:
            return await reject(429, "An upload is in progress. Try again shortly.")

        if uploading:
            self.uploads += 1
        try:
            # Count the actual bytes, including streaming bodies without Content-Length.
            body = bytearray()
            try:
                async with asyncio.timeout(30 if uploading else 10):
                    while True:
                        event = await receive()
                        if event["type"] == "http.disconnect":
                            return
                        chunk = event.get("body", b"")
                        if len(body) + len(chunk) > limit:
                            return await reject(413, "Request too large.")
                        body.extend(chunk)
                        if not event.get("more_body"):
                            break
            except TimeoutError:
                return await reject(408, "Upload timed out. Try again.")
            if sizes and int(sizes[0]) != len(body):
                return await reject(400, "Incomplete request.")
            content_type = headers.get("content-type", "").split(";")[0].strip().lower()
            expected = "multipart/form-data" if uploading else "application/json"
            if api and body and content_type != expected:
                return await reject(415, "Unexpected request format.")

            async def read_body():
                nonlocal body
                if body is None:
                    return await receive()
                data = bytes(body)
                body = None
                return {"type": "http.request", "body": data, "more_body": False}

            return await self.app(scope, read_body, secure_send)
        finally:
            if uploading:
                self.uploads -= 1


PROTECTED_KEYS = {"profile", "resume", "resume-info", "resume-draft"}
PREFIX = b"Jobpilot-DPAPI-1\0"


class DataBlob(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _windows_protect(data, decrypt):
    """Use Windows DPAPI's current-user scope and forbid interactive prompts."""
    from ctypes import wintypes

    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    free = ctypes.WinDLL("kernel32").LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    blob = ctypes.POINTER(DataBlob)
    operation.argtypes = [blob, ctypes.c_void_p, blob, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, blob]
    operation.restype = wintypes.BOOL
    buffer = ctypes.create_string_buffer(data)
    source = DataBlob(len(data), ctypes.cast(buffer, ctypes.c_void_p))
    result = DataBlob()
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError("Windows could not access the protected Jobpilot data under this account.")
    try:
        return ctypes.string_at(result.data, result.length)
    finally:
        free(result.data)


def protect(key, value):
    if key not in PROTECTED_KEYS or sys.platform != "win32":
        return value
    raw = value.encode("utf-8") if isinstance(value, str) else value
    return PREFIX + _windows_protect(raw, False)


def unprotect(key, value):
    if key not in PROTECTED_KEYS or not isinstance(value, bytes) or not value.startswith(PREFIX):
        return value
    if sys.platform != "win32":
        raise OSError("Open this private Jobpilot store with the Windows account that saved it.")
    return _windows_protect(value[len(PREFIX):], True)
