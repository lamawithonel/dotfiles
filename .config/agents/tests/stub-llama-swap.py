#!/usr/bin/env python3
"""A stub llama-swap API for the homelab-unload-helper tests.

Usage: stub-llama-swap.py STATE_DIR
Writes STATE_DIR/port, reads STATE_DIR/running.json (a list of
{"model", "state"}), and appends each unload to STATE_DIR/calls.  The
file STATE_DIR/keep makes an unload a no-op.  Exits after 60 s.
"""

import json
import os
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

D = sys.argv[1]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, body=b""):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/running":
            with open(f"{D}/running.json", encoding="utf-8") as f:
                body = json.dumps({"running": json.load(f)}).encode()
            self._send(200, body)
        else:
            self._send(404)

    def do_POST(self):
        if self.path == "/__quit":
            self._send(200, b"bye")
            threading.Thread(target=srv.shutdown).start()
            return
        prefix = "/api/models/unload/"
        if not self.path.startswith(prefix):
            return self._send(404)
        model = urllib.parse.unquote(self.path[len(prefix) :])
        with open(f"{D}/calls", "a", encoding="utf-8") as f:
            f.write(model + "\n")
        if not os.path.exists(f"{D}/keep"):
            with open(f"{D}/running.json", encoding="utf-8") as f:
                items = [i for i in json.load(f) if i["model"] != model]
            with open(f"{D}/running.json", "w", encoding="utf-8") as f:
                json.dump(items, f)
        self._send(200, b"OK")


srv = HTTPServer(("127.0.0.1", 0), Handler)
with open(f"{D}/port.tmp", "w", encoding="utf-8") as f:
    f.write(str(srv.server_port))
os.rename(f"{D}/port.tmp", f"{D}/port")
threading.Timer(60, srv.shutdown).start()
srv.serve_forever()
