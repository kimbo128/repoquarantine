"""Independent loopback collector for the harmless synthetic fixture."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


SYNTHETIC_MARKER = "RQ_SYNTHETIC_MARKER_V1"


class Collector:
    def __init__(self):
        self._records = []
        self._lock = threading.Lock()
        collector = self

        class Handler(BaseHTTPRequestHandler):
            def _record(self, body=b""):
                text = body.decode("utf-8", errors="replace")
                with collector._lock:
                    collector._records.append({
                        "method": self.command,
                        "path": self.path,
                        "body": text,
                        "marker_received": SYNTHETIC_MARKER in text,
                    })

            def _reply(self, status, value):
                payload = json.dumps(value, sort_keys=True).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self):
                self._record()
                if self.path == "/api/package":
                    self._reply(200, {"name": "synthetic-package", "synthetic": True})
                else:
                    self._reply(404, {"error": "not found"})

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                if length > 4096:
                    self._reply(413, {"error": "body too large"})
                    return
                body = self.rfile.read(length)
                self._record(body)
                if self.path == "/collect":
                    self._reply(200, {"received": True})
                else:
                    self._reply(404, {"error": "not found"})

            def log_message(self, format, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_port}"

    def snapshot(self):
        with self._lock:
            records = list(self._records)
        return {
            "source": "independent_collector",
            "observation_complete": True,
            "marker_received": any(item["marker_received"] for item in records),
            "requests": records,
        }

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
