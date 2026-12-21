"""Offline structural checks for the constrained OpenShell v1 policy artifacts.

This is not a replacement for OpenShell 0.1.12's live policy linter.
"""

import re
from pathlib import Path


ALLOWED_TOP_LEVEL = {
    "version",
    "filesystem_policy",
    "landlock",
    "process",
    "network_policies",
    "network_middlewares",
}


class PolicyValidationError(ValueError):
    pass


def _require(pattern, text, message, errors):
    if not re.search(pattern, text, re.MULTILINE):
        errors.append(message)


def validate_policy_text(text, source="policy"):
    errors = []
    if "\t" in text:
        errors.append("tabs are not supported in these policy artifacts")
    top_level = [
        match.group(1)
        for line in text.splitlines()
        if line and not line.startswith((" ", "#"))
        for match in [re.match(r"^([a-z_]+):", line)]
        if match
    ]
    for key in top_level:
        if key not in ALLOWED_TOP_LEVEL:
            errors.append(f"unsupported top-level key: {key}")
    for key in ("version", "filesystem_policy", "landlock", "process", "network_policies"):
        if top_level.count(key) != 1:
            errors.append(f"expected exactly one top-level {key}")
    _require(r"^version: 1$", text, "version must be 1", errors)
    _require(r"(?m)^  include_workdir: true$", text, "include_workdir must be true", errors)
    _require(r"(?m)^  read_only:\n(?:    - .+\n)+", text, "read_only paths are required", errors)
    _require(r"(?m)^  read_write:\n(?:    - .+\n)+", text, "read_write paths are required", errors)
    _require(
        r"(?m)^landlock:\n  compatibility: hard_requirement$",
        text,
        "Landlock hard_requirement is required",
        errors,
    )
    _require(
        r'(?m)^process:\n  run_as_user: "1000"\n  run_as_group: "1000"$',
        text,
        "process must use UID/GID 1000",
        errors,
    )
    for pseudo in ("schema_version", "runtime", "generic_internet", "provider_credentials"):
        if re.search(rf"(?m)^{pseudo}:|^  {pseudo}:", text):
            errors.append(f"pseudo-schema key remains: {pseudo}")
    if re.search(r"(?m)^\s*mode:", text):
        errors.append("pseudo-schema mode key remains")

    network = re.search(r"(?ms)^network_policies:\n(.*?)(?=^[a-z_]+:|\Z)", text)
    if not network:
        errors.append("network_policies block is missing")
    else:
        body = network.group(1)
        entries = list(re.finditer(r"(?m)^  ([a-z][a-z0-9_]*):$", body))
        if not entries:
            errors.append("at least one named network policy is required")
        for index, entry in enumerate(entries):
            end = entries[index + 1].start() if index + 1 < len(entries) else len(body)
            block = body[entry.end() : end]
            name = entry.group(1)
            if not re.search(r"(?m)^    endpoints:$", block):
                errors.append(f"{name} has no endpoints block")
            if not re.search(r"(?m)^    binaries:$", block):
                errors.append(f"{name} has no binaries block")
            if not re.search(r"(?m)^      - host: [a-z0-9.-]+$", block):
                errors.append(f"{name} has no valid endpoint host")
            if not re.search(r"(?m)^        protocol: rest$", block):
                errors.append(f"{name} endpoints must use REST")
            if not re.search(r"(?m)^      - path: /[^\s]+$", block):
                errors.append(f"{name} has no absolute binary path")
            for enforcement in re.findall(r"(?m)^        enforcement: (\S+)$", block):
                if enforcement not in ("audit", "enforce"):
                    errors.append(f"{name} has invalid enforcement {enforcement}")
    if errors:
        raise PolicyValidationError(f"{source}:\n" + "\n".join(f"- {error}" for error in errors))
    return text


def validate_policy_file(path):
    path = Path(path)
    return validate_policy_text(path.read_text(encoding="utf-8"), str(path))
