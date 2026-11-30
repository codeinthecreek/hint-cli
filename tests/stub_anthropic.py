#!/usr/bin/env python3
"""Stub of the Anthropic Messages API for testing eval/anthropic_shim.py.

  stub_anthropic.py PORT_FILE REQUEST_FILE

Binds to a free port on 127.0.0.1 and writes the port number to PORT_FILE.
Each request to /v1/messages is saved to REQUEST_FILE as JSON with its
"headers" and "body" (the last one wins). The reply text is read from the file
named by STUB_ANTHROPIC_REPLY_FILE at request time. A reply file starting with
"!error N" answers HTTP N with an API-style error whose message repeats the
request's x-api-key, so a test can check that the shim hides the key.
"""
import http.server
import json
import os
import sys

port_file, request_file = sys.argv[1], sys.argv[2]


class Handler(http.server.BaseHTTPRequestHandler):
    def send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        with open(request_file, "w") as f:
            json.dump({"path": self.path, "headers": dict(self.headers), "body": json.loads(raw)}, f)
        if self.path != "/v1/messages":
            return self.send(404, {"type": "error", "error": {"message": "not found"}})
        with open(os.environ["STUB_ANTHROPIC_REPLY_FILE"]) as f:
            text = f.read()
        if text.startswith("!error "):
            code = int(text.split()[1])
            key = self.headers.get("x-api-key", "")
            return self.send(code, {"type": "error",
                                    "error": {"message": "bad request (key %s)" % key}})
        self.send(200, {"type": "message", "role": "assistant",
                        "content": [{"type": "text", "text": text}],
                        "stop_reason": "end_turn"})

    def log_message(self, *args):
        pass


server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
with open(port_file + ".tmp", "w") as f:
    f.write(str(server.server_address[1]))
os.replace(port_file + ".tmp", port_file)
server.serve_forever()
