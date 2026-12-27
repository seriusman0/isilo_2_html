#!/usr/bin/env python3
"""Serve iSilo static reader from output/ on localhost only."""
import http.server
import os
import sys
from functools import partial

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "output")
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8097


class Handler(http.server.SimpleHTTPRequestHandler):
    def _rewrite_root(self):
        if self.path in ("/", ""):
            self.path = "/viewer.html"

    def do_GET(self):
        self._rewrite_root()
        return super().do_GET()

    def do_HEAD(self):
        self._rewrite_root()
        return super().do_HEAD()

    def end_headers(self):
        self.send_header("Cache-Control", "public, max-age=300")
        super().end_headers()


if __name__ == "__main__":
    handler = partial(Handler, directory=ROOT)
    with http.server.ThreadingHTTPServer(("127.0.0.1", PORT), handler) as httpd:
        print(f"iSilo serving {ROOT} on http://127.0.0.1:{PORT}", flush=True)
        httpd.serve_forever()
