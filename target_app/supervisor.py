import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import process_manager as pm
from .common.config import SERVICES

PORT = 8099


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
            if self.path != "/restart" or body.get("service") not in SERVICES:
                raise ValueError("expected POST /restart with a valid service")
            out, code = {"pid": pm.restart(body["service"], actor=body.get("actor", "agent"))}, 200
        except Exception as exc: 
            out, code = {"error": str(exc)}, 500
        data = json.dumps(out).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args): 
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
