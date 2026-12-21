"""Strict, dependency-free validation for versioned runbook data."""

import json
import re
from pathlib import Path, PurePosixPath


COMMIT_RE = re.compile(r"^[0-9a-fA-F]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class ValidationError(ValueError):
    """A runbook or result does not satisfy its versioned contract."""


def _object_no_duplicates(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValidationError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


def load_json(path):
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            return json.load(handle, object_pairs_hook=_object_no_duplicates)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"cannot load JSON {path}: {exc}") from exc


def _require_keys(value, required, optional, location, errors):
    if not isinstance(value, dict):
        errors.append(f"{location} must be an object")
        return
    for key in required:
        if key not in value:
            errors.append(f"{location}.{key} is required")
    for key in value:
        if key not in required and key not in optional:
            errors.append(f"{location}.{key} is not allowed")


def _validate_cwd(cwd, location, errors):
    if not isinstance(cwd, str) or not cwd:
        errors.append(f"{location} must be a non-empty relative POSIX path")
        return
    path = PurePosixPath(cwd)
    if path.is_absolute() or ".." in path.parts or "\\" in cwd:
        errors.append(f"{location} must stay inside the repository")


def _validate_command(value, location, errors, service=False):
    required = {"cwd", "command"}
    optional = {"port", "health"} if service else set()
    if not service:
        required.add("timeout_seconds")
    _require_keys(value, required, optional, location, errors)
    if not isinstance(value, dict):
        return
    _validate_cwd(value.get("cwd"), f"{location}.cwd", errors)
    if not isinstance(value.get("command"), str) or not value.get("command", "").strip():
        errors.append(f"{location}.command must be a non-empty string")
    if not service:
        timeout = value.get("timeout_seconds")
        if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= 3600:
            errors.append(f"{location}.timeout_seconds must be an integer from 1 to 3600")


def validate_runbook(runbook):
    """Return the runbook or raise ValidationError with all useful messages."""

    errors = []
    _require_keys(
        runbook,
        {"schema_version", "repository", "setup", "checks"},
        {"service", "capture_npm_dependency_metadata"},
        "runbook",
        errors,
    )
    if not isinstance(runbook, dict):
        raise ValidationError("runbook must be an object")
    if runbook.get("schema_version") != 1 or isinstance(runbook.get("schema_version"), bool):
        errors.append("runbook.schema_version must be 1")

    repository = runbook.get("repository")
    _require_keys(repository, {"url", "commit"}, set(), "repository", errors)
    if isinstance(repository, dict):
        if not isinstance(repository.get("url"), str) or not repository.get("url", "").strip():
            errors.append("repository.url must be a non-empty string")
        if not isinstance(repository.get("commit"), str) or not COMMIT_RE.fullmatch(repository["commit"]):
            errors.append("repository.commit must be exactly 40 hexadecimal characters")

    for field in ("setup", "checks"):
        commands = runbook.get(field)
        if not isinstance(commands, list):
            errors.append(f"{field} must be an array")
            continue
        if field == "checks" and not commands:
            errors.append("checks must contain at least one command")
        for index, command in enumerate(commands):
            _validate_command(command, f"{field}[{index}]", errors)

    service = runbook.get("service")
    if service is not None:
        _validate_command(service, "service", errors, service=True)
        if isinstance(service, dict):
            _require_keys(
                service,
                {"cwd", "command", "port", "health"},
                set(),
                "service",
                errors,
            )
            port = service.get("port")
            if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
                errors.append("service.port must be an integer from 1 to 65535")
            health = service.get("health")
            _require_keys(
                health,
                {"method", "path", "expect_status", "expect_body_contains"},
                set(),
                "service.health",
                errors,
            )
            if isinstance(health, dict):
                if health.get("method") not in ("GET", "HEAD"):
                    errors.append("service.health.method must be GET or HEAD")
                path = health.get("path")
                if not isinstance(path, str) or not path.startswith("/") or ".." in path:
                    errors.append("service.health.path must be an absolute HTTP path without '..'")
                status = health.get("expect_status")
                if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599:
                    errors.append("service.health.expect_status must be an HTTP status integer")
                if not isinstance(health.get("expect_body_contains"), str):
                    errors.append("service.health.expect_body_contains must be a string")

    capture = runbook.get("capture_npm_dependency_metadata", False)
    if not isinstance(capture, bool):
        errors.append("capture_npm_dependency_metadata must be a boolean")
    if errors:
        raise ValidationError("\n".join(errors))
    return runbook


def validate_runner_result(result):
    """Validate fields consumed by receipt gates and result consumers."""

    errors = []
    required = {
        "schema_version", "execution_id", "repository", "runbook_sha256",
        "status", "workdir_fresh", "started_at", "ended_at", "duration_seconds",
        "commands", "service", "failure",
    }
    _require_keys(result, required, set(), "runner_result", errors)
    if not isinstance(result, dict):
        raise ValidationError("\n".join(errors))
    if result.get("schema_version") != 1 or isinstance(result.get("schema_version"), bool):
        errors.append("runner_result.schema_version must be 1")
    if not isinstance(result.get("execution_id"), str) or not result.get("execution_id"):
        errors.append("runner_result.execution_id must be a non-empty string")
    if result.get("status") not in ("passed", "failed"):
        errors.append("runner_result.status must be passed or failed")
    if result.get("workdir_fresh") is not True:
        errors.append("runner_result.workdir_fresh must be true")
    if not isinstance(result.get("runbook_sha256"), str) or not SHA256_RE.fullmatch(
        result.get("runbook_sha256", "")
    ):
        errors.append("runner_result.runbook_sha256 must be a lowercase SHA-256 hex digest")
    repository = result.get("repository")
    _require_keys(repository, {"url", "commit"}, set(), "runner_result.repository", errors)
    if isinstance(repository, dict):
        if not isinstance(repository.get("url"), str) or not repository.get("url"):
            errors.append("runner_result.repository.url must be a non-empty string")
        if not isinstance(repository.get("commit"), str) or not COMMIT_RE.fullmatch(
            repository["commit"]
        ):
            errors.append("runner_result.repository.commit must be 40 hexadecimal characters")
    if not isinstance(result.get("commands"), list):
        errors.append("runner_result.commands must be an array")
    for field in ("started_at", "ended_at"):
        if not isinstance(result.get(field), str) or not result.get(field):
            errors.append(f"runner_result.{field} must be a non-empty timestamp string")
    duration = result.get("duration_seconds")
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or duration < 0:
        errors.append("runner_result.duration_seconds must be a non-negative number")
    if errors:
        raise ValidationError("\n".join(errors))
    return result
