import json
import socket
import subprocess
from pathlib import Path


def run(*args, cwd=None):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True)


def make_git_repo(root):
    repo = Path(root) / "source"
    repo.mkdir()
    run("git", "init", "-q", cwd=repo)
    run("git", "config", "user.email", "fixture@example.invalid", cwd=repo)
    run("git", "config", "user.name", "Offline Fixture", cwd=repo)
    (repo / "package.txt").write_text("useful fixture\n", encoding="utf-8")
    (repo / "subdirectory").mkdir()
    (repo / "subdirectory" / "tracked.txt").write_text("tracked\n", encoding="utf-8")
    run("git", "add", ".", cwd=repo)
    run("git", "commit", "-q", "-m", "fixture", cwd=repo)
    return repo, run("git", "rev-parse", "HEAD", cwd=repo).stdout.strip()


def write_runbook(root, repo, commit, setup=None, checks=None, service=None):
    runbook = {
        "schema_version": 1,
        "repository": {"url": str(repo), "commit": commit},
        "setup": setup or [],
        "checks": checks or [{"cwd": ".", "command": "test -f package.txt", "timeout_seconds": 5}],
    }
    if service:
        runbook["service"] = service
    path = Path(root) / "test.runbook.json"
    path.write_text(json.dumps(runbook), encoding="utf-8")
    return path


def unused_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def service_definition(port, body="expected-health"):
    code = (
        "from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer;\n"
        "class H(BaseHTTPRequestHandler):\n"
        " def do_GET(self):\n"
        f"  payload={body!r}.encode();self.send_response(200);"
        "self.send_header('Content-Length',str(len(payload)));self.end_headers();self.wfile.write(payload)\n"
        " def log_message(self,*args): pass\n"
        f"ThreadingHTTPServer(('127.0.0.1',{port}),H).serve_forever()"
    )
    import shlex

    return {
        "cwd": ".",
        "command": f"python3 -c {shlex.quote(code)}",
        "port": port,
        "health": {
            "method": "GET",
            "path": "/health",
            "expect_status": 200,
            "expect_body_contains": "expected-health",
        },
    }
