"""Deterministic runbook runner for use inside a fresh isolation boundary."""

import argparse
import hashlib
import http.client
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

from repoquarantine.runbook import ValidationError, load_json, validate_runbook


DEFAULT_LOG_LIMIT = 64 * 1024
_OPENSHELL_CA_ROOT = Path("/run/openshell-supervisor-ca")
_OPENSHELL_CA_ENV_NAMES = (
    "SSL_CERT_FILE",
    "CURL_CA_BUNDLE",
    "GIT_SSL_CAINFO",
    "REQUESTS_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS",
    "DENO_CERT",
)


def _timestamp():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _descendants(root):
    processes = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text(encoding="utf-8")
            fields = stat[stat.rfind(")") + 2 :].split()
            processes[int(entry.name)] = (int(fields[1]), fields[0])
        except (OSError, IndexError, ValueError):
            continue
    found = {}
    pending = [(root, 0)]
    while pending:
        parent, depth = pending.pop()
        for pid, (ppid, state) in processes.items():
            if ppid == parent and pid not in found:
                found[pid] = (depth + 1, state)
                pending.append((pid, depth + 1))
    return found


def _living_descendants(root):
    return {pid: depth for pid, (depth, state) in _descendants(root).items() if state != "Z"}


def _signal_descendants(root, sig):
    descendants = _descendants(root)
    for pid, (depth, state) in sorted(descendants.items(), key=lambda item: item[1][0], reverse=True):
        if state == "Z":
            continue
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            pass


class _Process:
    def __init__(self, argv, cwd, env, log_limit):
        self.log_limit = log_limit
        self.started_at = _timestamp()
        self.monotonic = time.monotonic()
        self.timed_out = False
        self.background_descendants = False
        self.control = tempfile.TemporaryDirectory(prefix="repoquarantine-process-")
        control = Path(self.control.name)
        self.status_path = control / "status.json"
        self.stdout_path = control / "stdout"
        self.stderr_path = control / "stderr"
        supervisor = Path(__file__).with_name("process_supervisor.py")
        self.popen = subprocess.Popen(
            [sys.executable, str(supervisor), str(self.status_path), str(self.stdout_path),
             str(self.stderr_path), "--", *argv],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status = self._status()
            if status.get("target_pid") is not None:
                return
            if status.get("launch_error") or self.popen.poll() is not None:
                self._stop_supervisor()
                self.control.cleanup()
                raise OSError(status.get("launch_error") or "process supervisor exited during launch")
            time.sleep(0.005)
        self.terminate()
        self.control.cleanup()
        raise OSError("process supervisor launch timed out")

    def _status(self):
        try:
            return json.loads(self.status_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _wait_for_target_status(self, timeout=1):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = self._status()
            if status.get("target_exit_code") is not None:
                return status
            time.sleep(0.005)
        return self._status()

    def _kill_and_reap_descendants(self, timeout=1):
        deadline = time.monotonic() + timeout
        while True:
            _signal_descendants(self.popen.pid, signal.SIGKILL)
            if not _living_descendants(self.popen.pid) or time.monotonic() >= deadline:
                break
            time.sleep(0.005)
        self._wait_for_target_status()

    def _stop_supervisor(self):
        if self.popen.poll() is None:
            self.popen.terminate()
            try:
                self.popen.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.popen.kill()
                self.popen.wait()
        self.popen.communicate()

    def wait(self, timeout=None):
        deadline = time.monotonic() + timeout if timeout is not None else None
        while True:
            status = self._status()
            target_done = status.get("target_exit_code") is not None
            descendants = _living_descendants(self.popen.pid)
            if target_done:
                if descendants:
                    self.background_descendants = True
                    self._kill_and_reap_descendants()
                self._stop_supervisor()
                return self.timed_out
            if deadline is not None and time.monotonic() >= deadline:
                self.timed_out = True
                self._kill_and_reap_descendants()
                self._stop_supervisor()
                return True
            if self.popen.poll() is not None:
                raise OSError("process supervisor exited before target completion")
            time.sleep(0.005)

    def terminate(self):
        _signal_descendants(self.popen.pid, signal.SIGTERM)
        deadline = time.monotonic() + 2
        while _living_descendants(self.popen.pid) and time.monotonic() < deadline:
            time.sleep(0.005)
        forced = bool(_living_descendants(self.popen.pid))
        if forced:
            self._kill_and_reap_descendants()
        else:
            self._wait_for_target_status()
        self._stop_supervisor()
        return forced

    def service_exit_code(self):
        status = self._status()
        exit_code = status.get("target_exit_code")
        target_pid = status.get("target_pid")
        if exit_code is None and target_pid is not None:
            try:
                stat = Path(f"/proc/{target_pid}/stat").read_text(encoding="utf-8")
                target_exited = stat[stat.rfind(")") + 2 :].split()[0] == "Z"
            except OSError:
                target_exited = True
            if target_exited:
                exit_code = self._wait_for_target_status().get("target_exit_code")
        if exit_code is not None:
            if exit_code != 0 or not _living_descendants(self.popen.pid):
                return exit_code
        return None

    def _read_log(self, path):
        try:
            with path.open("rb") as handle:
                data = handle.read(self.log_limit + 1)
        except FileNotFoundError:
            data = b""
        return data[: self.log_limit].decode("utf-8", errors="replace"), len(data) > self.log_limit

    def record(self, command, cwd, timed_out=False):
        stdout, stdout_truncated = self._read_log(self.stdout_path)
        stderr, stderr_truncated = self._read_log(self.stderr_path)
        status = self._status()
        exit_code = status.get("target_exit_code")
        if exit_code is None and timed_out:
            exit_code = -signal.SIGKILL
        ended_at = _timestamp()
        record = {
            "command": command,
            "cwd": cwd,
            "started_at": self.started_at,
            "ended_at": ended_at,
            "duration_seconds": round(time.monotonic() - self.monotonic, 6),
            "exit_code": exit_code,
            "timed_out": timed_out,
            "background_descendants": self.background_descendants,
            "stdout": stdout,
            "stderr": stderr,
            "stdout_truncated": stdout_truncated,
            "stderr_truncated": stderr_truncated,
        }
        self.control.cleanup()
        return record


class _RunFailure(Exception):
    def __init__(self, stage, message):
        super().__init__(message)
        self.stage = stage
        self.message = message


def _environment(home, temporary):
    environment = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(temporary),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "CI": "1",
        "NO_COLOR": "1",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    try:
        ca_root = _OPENSHELL_CA_ROOT.resolve(strict=True)
    except (OSError, RuntimeError):
        return environment
    for name in _OPENSHELL_CA_ENV_NAMES:
        value = os.environ.get(name)
        if value is None:
            continue
        try:
            path = Path(value)
            if not path.is_absolute():
                continue
            resolved = path.resolve(strict=True)
            resolved.relative_to(ca_root)
            if not resolved.is_file():
                continue
        except (OSError, RuntimeError, ValueError):
            continue
        environment[name] = value
    return environment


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
            "background_descendants": False,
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
    if declared and (timed_out or record["background_descendants"] or record["exit_code"] != 0):
        if timed_out:
            detail = "timed out"
        elif record["background_descendants"]:
            detail = "left background descendants"
        else:
            detail = f"exited with {record['exit_code']}"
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
        service_exit = process.service_exit_code()
        if service_exit is not None:
            if service_exit != 0:
                response["error"] = f"service exited with {service_exit}"
            else:
                response["error"] = response["error"] or f"service exited with {service_exit}"
            break
        try:
            request = urllib.request.Request(url, method=health["method"])
            try:
                reply = urllib.request.urlopen(
                    request, timeout=min(1.0, max(0.01, deadline - time.monotonic()))
                )
            except urllib.error.HTTPError as exc:
                reply = exc
            with reply:
                body = reply.read(log_limit + 1)
                response["status"] = reply.status
                response["error"] = None
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
            body = b""
            response["status"] = None
            response["error"] = f"{type(exc).__name__}: {exc}"[:500]
        response["body_truncated"] = len(body) > log_limit
        response["body"] = body[:log_limit].decode("utf-8", errors="replace")
        if (
            response["status"] == health["expect_status"]
            and health["expect_body_contains"] in response["body"]
        ):
            service_exit = process.service_exit_code()
            if service_exit is not None:
                response["error"] = f"service exited with {service_exit}"
                return response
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
        if service:
            service_exit = service_process.service_exit_code()
            if service_exit not in (None, 0):
                raise _RunFailure("health", f"service target exited with {service_exit}")
        result["status"] = "passed"
    except _RunFailure as exc:
        result["failure"] = {"stage": exc.stage, "message": exc.message}
    except (OSError, subprocess.SubprocessError) as exc:
        result["failure"] = {"stage": "runner", "message": f"{type(exc).__name__}: {exc}"[:2000]}
    except Exception as exc:
        result["failure"] = {"stage": "runner", "message": f"{type(exc).__name__}: {exc}"[:2000]}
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
