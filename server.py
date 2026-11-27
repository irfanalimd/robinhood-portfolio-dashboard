#!/usr/bin/env python3
"""Local portfolio dashboard.

    python3 server.py [activity.csv] [--port 8765] [--no-open]

Serves on 127.0.0.1 only. Give it a CSV on the command line, or drag one onto
the page. The last CSV you loaded is remembered in data/current.csv.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from portfolio import analyze, parse_csv

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
CURRENT = DATA / "current.csv"
STATIC = ROOT / "static"
MAX_UPLOAD = 25 * 1024 * 1024
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".json": "application/json"}


def build(force: bool = False) -> dict:
    if not CURRENT.exists():
        return {"empty": True}
    return analyze(parse_csv(CURRENT.read_text(encoding="utf-8-sig", errors="replace")), force)


class Handler(BaseHTTPRequestHandler):
    server_version = "PortfolioDashboard/1.0"

    def log_message(self, fmt, *args):  # quiet
        pass

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, default=str).encode(), "application/json")

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/api/portfolio":
            force = "refresh" in parse_qs(url.query)
            try:
                self._json(build(force))
            except Exception as e:  # surface parse errors in the UI
                self._json({"error": str(e)}, 400)
            return
        rel = "index.html" if url.path in ("/", "") else url.path.lstrip("/")
        f = (STATIC / rel).resolve()
        if not str(f).startswith(str(STATIC)) or not f.is_file():
            self._send(404, b"not found", "text/plain")
            return
        self._send(200, f.read_bytes(), TYPES.get(f.suffix, "application/octet-stream"))

    def do_POST(self):
        if urlparse(self.path).path != "/api/upload":
            self._send(404, b"not found", "text/plain")
            return
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > MAX_UPLOAD:
            self._json({"error": "Empty or too-large file."}, 400)
            return
        text = self.rfile.read(n).decode("utf-8-sig", errors="replace")
        try:
            result = analyze(parse_csv(text))
        except Exception as e:
            self._json({"error": str(e)}, 400)
            return
        DATA.mkdir(exist_ok=True)
        CURRENT.write_text(text, encoding="utf-8")
        self._json(result)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv", nargs="?", help="brokerage activity CSV to load")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-open", action="store_true", help="don't open a browser")
    a = ap.parse_args()

    if a.csv:
        src = Path(a.csv).expanduser()
        if not src.is_file():
            sys.exit(f"No such file: {src}")
        parse_csv(src.read_text(encoding="utf-8-sig", errors="replace"))  # fail fast on bad files
        DATA.mkdir(exist_ok=True)
        shutil.copyfile(src, CURRENT)

    httpd = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    url = f"http://127.0.0.1:{a.port}/"
    print(f"Portfolio dashboard → {url}   (Ctrl+C to stop)")
    if not a.no_open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
