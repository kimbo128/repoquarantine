"""Internal Linux process supervisor; not a CLI for runbook authors."""

import ctypes
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path


def _write_status(path, status):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(status), encoding="utf-8")
    temporary.replace(path)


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


def _kill_descendants(root):
    descendants = _descendants(root)
    for pid, (depth, state) in sorted(descendants.items(), key=lambda item: item[1][0], reverse=True):
        if state == "Z":
            continue
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def main():
    status_path = Path(sys.argv[1])
    stdout_path = Path(sys.argv[2])
    stderr_path = Path(sys.argv[3])
    argv = sys.argv[5:]
    stopping = False

    def stop(signum, frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
            raise OSError(ctypes.get_errno(), "prctl(PR_SET_CHILD_SUBREAPER) failed")
        libc.prctl(1, signal.SIGTERM, 0, 0, 0)  # PR_SET_PDEATHSIG
    except (AttributeError, OSError) as exc:
        _write_status(status_path, {"launch_error": str(exc)})
        return 2

    try:
        with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
            target = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
            )
    except OSError as exc:
        _write_status(status_path, {"launch_error": str(exc)})
        return 2

    _write_status(status_path, {"target_pid": target.pid, "target_exit_code": None})
    target_reaped = False
    while not stopping:
        try:
            while True:
                pid, wait_status = os.waitpid(-1, os.WNOHANG)
                if pid == 0:
                    break
                if pid == target.pid:
                    target_reaped = True
                    _write_status(status_path, {
                        "target_pid": target.pid,
                        "target_exit_code": os.waitstatus_to_exitcode(wait_status),
                    })
        except ChildProcessError:
            if not target_reaped:
                _write_status(status_path, {"launch_error": "target disappeared without wait status"})
                return 2
        time.sleep(0.005)

    _kill_descendants(os.getpid())
    deadline = time.monotonic() + 1
    while time.monotonic() < deadline:
        try:
            if os.waitpid(-1, os.WNOHANG) == 0:
                time.sleep(0.005)
        except ChildProcessError:
            break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
