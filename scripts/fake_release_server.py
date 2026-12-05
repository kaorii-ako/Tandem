"""A stand-in for GitHub Releases, for testing the updater without publishing anything.

    python scripts/fake_release_server.py DIR [PORT]

Serves DIR (put latest.json, latest.json.sig and the release files there; scripts/sign_release.py makes them
with a test key) at http://127.0.0.1:PORT/releases/latest/download/<file>, with ETag / If-None-Match like
GitHub. Point Tandem at it with TANDEM_UPDATE_URL=http://127.0.0.1:PORT/releases/latest/download/latest.json
and, for a test key, TANDEM_UPDATE_KEY=<public key hex>.
"""
from __future__ import annotations

import hashlib
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PREFIX = "/releases/latest/download/"


def serve(folder: Path, port: int = 0) -> ThreadingHTTPServer:
    """Start in a background thread; .server_port has the port, .shutdown() stops it."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            name = self.path.split("?")[0].removeprefix(PREFIX)
            f = folder / name
            if not self.path.startswith(PREFIX) or "/" in name or not f.is_file():
                self.send_error(404)
                return
            data = f.read_bytes()
            etag = '"' + hashlib.sha256(data).hexdigest()[:16] + '"'
            if self.headers.get("If-None-Match") == etag:
                self.send_response(304)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("ETag", etag)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


if __name__ == "__main__":
    s = serve(Path(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 8765)
    print(f"serving {sys.argv[1]} at http://127.0.0.1:{s.server_port}{PREFIX}latest.json")
    threading.Event().wait()
