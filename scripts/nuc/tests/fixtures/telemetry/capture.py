"""Stands in for Grafana Cloud in telemetry-filter.test.sh (row 81): accepts every OTLP
request and appends it, as one JSON line (path, Authorization header, body unzipped), to
the file named by argv[2]. Listens on argv[1]. Standard library only: runs in
python:3.12-alpine.
"""

import gzip
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Capture(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        line = {
            "path": self.path,
            "auth": self.headers.get("Authorization", ""),
            "body": body.decode("utf-8", "replace"),
        }
        with open(sys.argv[2], "a", encoding="utf-8") as out:
            out.write(json.dumps(line) + "\n")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args: object) -> None:
        pass


ThreadingHTTPServer(("0.0.0.0", int(sys.argv[1])), Capture).serve_forever()
