#!/usr/bin/env python3
"""Tiny test server for the health checker.

  /ok -> 200   /error -> 500   /missing -> 404   /redirect -> 301   /slow -> hangs 30 s

Usage:
  python mock_server.py [PORT]                       # plain HTTP on 127.0.0.1
  python mock_server.py PORT --tls CERT.pem KEY.pem  # HTTPS
"""
import ssl
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/slow":
            time.sleep(30)
        code = {"/ok": 200, "/error": 500, "/missing": 404, "/redirect": 301}.get(self.path, 404)
        self.send_response(code)
        if code == 301:
            self.send_header("Location", "/ok")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


def make_server(port, cert=None, key=None):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    if cert:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
    return server


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18080
    cert = key = None
    if "--tls" in sys.argv:
        i = sys.argv.index("--tls")
        cert, key = sys.argv[i + 1], sys.argv[i + 2]
    make_server(port, cert, key).serve_forever()
