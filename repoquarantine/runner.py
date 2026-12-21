"""Deterministic runbook runner for use inside a fresh isolation boundary."""

import argparse
import hashlib
import json
import os
import signal
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

from repoquarantine.runbook import ValidationError, load_json, validate_runbook


DEFAULT_LOG_LIMIT = 64 * 1024


def _timestamp():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class _StreamCapture:
    def __init__(self, stream, limit):
        self.stream = stream
        self.limit = limit
        self.data = bytearray()
        self.truncated = False
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self):
        while True:
            chunk = self.stream.read(8192)
            if not chunk:
                break
            remaining = self.limit - len(self.data)
            if remaining > 0:
                self.data.extend(chunk[:remaining])
            if len(chunk) > remaining:
                self.truncated = True
        self.stream.close()

    def finish(self):
        self.thread.join()
        return self.data.decode("utf-8", errors="replace"), self.truncated


class _Process:
    def __init__(self, argv, cwd, env, log_limit):
        self.argv = argv
        self.cwd = str(cwd)
        self.started_at = _timestamp()
        self.monotonic = time.monotonic()
        self.popen = subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        self.stdout = _StreamCapture(self.popen.stdout, log_limit)
        self.stderr = _StreamCapture(self.popen.stderr, log_limit)

    def wait(self, timeout=None):
        timed_out = False
        try:
            self.popen.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            os.killpg(self.popen.pid, signal.SIGKILL)
            self.popen.wait()
        return timed_out

    def terminate(self):
        if self.popen.poll() is not None:
            return False
        os.killpg(self.popen.pid, signal.SIGTERM)
        try:
            self.popen.wait(timeout=2)
            return False
        except subprocess.TimeoutExpired:
            os.killpg(self.popen.pid, signal.SIGKILL)
            self.popen.wait()
            return True

    def record(self, command, cwd, timed_out=False):
        stdout, stdout_truncated = self.stdout.finish()
        stderr, stderr_truncated = self.stderr.finish()
        ended_at = _timestamp()
        return {
            "command": command,
            "cwd": cwd,
            "started_at": self.started_at,
            "ended_at": ended_at,
            "duration_seconds": round(time.monotonic() - self.monotonic, 6),
            "exit_code": self.popen.returncode,
            "timed_out": timed_out,
            "stdout": stdout,
            "stderr": stderr,
            "stdout_truncated": stdout_truncated,
            "stderr_truncated": stderr_truncated,
        }


class _RunFailure(Exception):
    def __init__(self, stage, message):
        super().__init__(message)
        self.stage = stage
        self.message = message


def _environment(home, temporary):
    return {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(temporary),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "CI": "1",
        "NO_COLOR": "1",
        "GIT_CONFIG_NOSYSTEM": "1",
    }


def _display_command(argv):
    import shlex

    return shlex.join(str(part) for part in argv)


def _execute(argv, cwd, display_cwd, env, timeout, kind, result, log_limit, declared=True, label=None):
    command = _display_command(argv)
    try:
        process = _Process(argv, cwd, env, log_limit)
    except OSError as exc:
        if declared:
            raise
        record = {
            "command": command,
            "cwd": display_cwd,
            "started_at": _timestamp(),
            "ended_at": _timestamp(),
            "duration_seconds": 0.0,
            "exit_code": None,
            "timed_out": False,
            "stdout": "",
            "stderr": str(exc)[:2000],
            "stdout_truncated": False,
            "stderr_truncated": False,
            "kind": kind,
            "declared": False,
        }
        if label:
            record["label"] = label
        result["commands"].append(record)
        return record
    timed_out = process.wait(timeout)
    record = process.record(command, display_cwd, timed_out)
    record.update({"kind": kind, "declared": declared})
    if label:
        record["label"] = label
    result["commands"].append(record)
    if declared and (timed_out or process.popen.returncode != 0):
        detail = "timed out" if timed_out else f"exited with {process.popen.returncode}"
        raise _RunFailure(kind, f"{record['command']} {detail}")
    return record


def _health_check(process, service, log_limit, timeout_seconds):
    health = service["health"]
    url = f"http://127.0.0.1:{service['port']}{health['path']}"
    deadline = time.monotonic() + timeout_seconds
    response = {
        "url": url,
        "method": health["method"],
        "attempts": 0,
        "matched": False,
        "status": None,
        "body": "",
        "body_truncated": False,
        "error": None,
    }
    while time.monotonic() < deadline:
        response["attempts"] += 1
        if process.popen.poll() is not None:
            response["error"] = f"service exited with {process.popen.returncode}"
            break
        try:
            request = urllib.request.Request(url, method=health["method"])
            with urllib.request.urlopen(request, timeout=min(1.0, max(0.01, deadline - time.monotonic()))) as reply:
                body = reply.read(log_limit + 1)
                response["status"] = reply.status
                response["error"] = None
        except urllib.error.HTTPError as exc:
            body = exc.read(log_limit + 1)
            response["status"] = exc.code
            response["error"] = None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            body = b""
            response["status"] = None
            response["error"] = str(exc)[:500]
        response["body_truncated"] = len(body) > log_limit
        response["body"] = body[:log_limit].decode("utf-8", errors="replace")
        if (
            response["status"] == health["expect_status"]
            and health["expect_body_contains"] in response["body"]
        ):
            response["matched"] = True
            return response
        time.sleep(min(0.1, max(0, deadline - time.monotonic())))
    response["error"] = response["error"] or "health response did not match before deadline"
    return response


def run_runbook(runbook_path, output_dir, log_limit=DEFAULT_LOG_LIMIT, health_timeout=15.0):
    """Run a validated runbook and always write runner-result.json after execution starts."""

    if log_limit < 1:
        raise ValueError("log_limit must be positive")
    source = Path(runbook_path).resolve()
    runbook = validate_runbook(load_json(source))
    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=False)
    work = output / "work"
    work.mkdir()
    home = output / "home"
    home.mkdir()
    temporary = output / "tmp"
    temporary.mkdir()
    env = _environment(home, temporary)
    repository_dir = work / "repository"
    result = {
        "schema_version": 1,
        "execution_id": str(uuid.uuid4()),
        "repository": dict(runbook["repository"]),
        "runbook_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "status": "failed",
        "workdir_fresh": True,
        "started_at": _timestamp(),
        "ended_at": "",
        "duration_seconds": 0.0,
        "commands": [],
        "service": None,
        "failure": None,
    }
    started = time.monotonic()
    service_process = None
    service_record = None
    try:
        _execute(
            ["git", "clone", "--no-checkout", "--", runbook["repository"]["url"], str(repository_dir)],
            work,
            "work",
            env,
            120,
            "repository",
            result,
            log_limit,
        )
        _execute(
            ["git", "-C", str(repository_dir), "checkout", "--detach", runbook["repository"]["commit"]],
            work,
            "work",
            env,
            120,
            "repository",
            result,
            log_limit,
        )
        revision = _execute(
            ["git", "-C", str(repository_dir), "rev-parse", "HEAD"],
            work,
            "work",
            env,
            30,
            "repository",
            result,
            log_limit,
        )
        if revision["stdout"].strip().lower() != runbook["repository"]["commit"].lower():
            raise _RunFailure("repository", "checked-out HEAD does not match the requested commit")

        for index, item in enumerate(runbook["setup"]):
            _execute(
                ["/bin/sh", "-c", item["command"]],
                repository_dir / item["cwd"],
                item["cwd"],
                env,
                item["timeout_seconds"],
                "setup",
                result,
                log_limit,
            )

        if runbook.get("capture_npm_dependency_metadata", False):
            _execute(
                ["npm", "ls", "--all", "--json"],
                repository_dir,
                ".",
                env,
                60,
                "dependency_metadata",
                result,
                log_limit,
                declared=False,
                label="npm dependency metadata (non-fatal)",
            )

        service = runbook.get("service")
        if service:
            service_process = _Process(
                ["/bin/sh", "-c", service["command"]],
                repository_dir / service["cwd"],
                env,
                log_limit,
            )
            service_record = {
                "command": service["command"],
                "cwd": service["cwd"],
                "port": service["port"],
                "started_at": service_process.started_at,
                "health": None,
                "cleanup": None,
            }
            result["service"] = service_record
            health = _health_check(
                service_process, service, log_limit, health_timeout
            )
            service_record["health"] = health
            if not health["matched"]:
                raise _RunFailure("health", "service health check did not match")

        for item in runbook["checks"]:
            _execute(
                ["/bin/sh", "-c", item["command"]],
                repository_dir / item["cwd"],
                item["cwd"],
                env,
                item["timeout_seconds"],
                "check",
                result,
                log_limit,
            )
        result["status"] = "passed"
    except _RunFailure as exc:
        result["failure"] = {"stage": exc.stage, "message": exc.message}
    except (OSError, subprocess.SubprocessError) as exc:
        result["failure"] = {"stage": "runner", "message": str(exc)[:2000]}
    finally:
        if service_process is not None:
            forced = service_process.terminate()
            process_record = service_process.record(
                service_record["command"], service_record["cwd"]
            )
            service_record["cleanup"] = {
                "attempted": True,
                "forced_kill": forced,
                "exit_code": service_process.popen.returncode,
            }
            for field in (
                "ended_at", "duration_seconds", "exit_code", "stdout", "stderr",
                "stdout_truncated", "stderr_truncated",
            ):
                service_record[field] = process_record[field]
        result["ended_at"] = _timestamp()
        result["duration_seconds"] = round(time.monotonic() - started, 6)
        with (output / "runner-result.json").open("w", encoding="utf-8") as handle:
            json.dump(result, handle, indent=2, sort_keys=True)
            handle.write("\n")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runbook")
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--log-limit", type=int, default=DEFAULT_LOG_LIMIT)
    parser.add_argument("--health-timeout", type=float, default=15.0)
    args = parser.parse_args(argv)
    try:
        result = run_runbook(args.runbook, args.output_dir, args.log_limit, args.health_timeout)
    except (ValidationError, OSError, ValueError) as exc:
        parser.exit(2, f"validation/runner setup error: {exc}\n")
    print(json.dumps({"status": result["status"], "failure": result["failure"]}, sort_keys=True))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
