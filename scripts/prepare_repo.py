#!/usr/bin/env python3
"""Prepare a public npm repository for an offline RepoQuarantine run."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

BASE_IMAGE = "localhost/repoquarantine-sandbox:v1"
REPOSITORY_RE = re.compile(
    r"^https://github\.com/"
    r"(?P<owner>[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?)/"
    r"(?P<repo>[A-Za-z0-9_.-]{1,100})$"
)
COMMIT_RE = re.compile(r"^[0-9a-fA-F]{40}$")
DEPENDENCY_FIELDS = (
    "dependencies",
    "devDependencies",
    "optionalDependencies",
    "peerDependencies",
    "bundleDependencies",
)

DOCKERFILE = r"""FROM localhost/repoquarantine-sandbox:v1

USER root
ARG REPOSITORY_URL
ARG COMMIT

# Arguments are quoted shell inputs. Git and npm receive no interpolated
# repository-controlled text in a command string.
RUN set -eu; \
    git init -q /tmp/repoquarantine-source; \
    git -C /tmp/repoquarantine-source remote add origin "$REPOSITORY_URL"; \
    GIT_TERMINAL_PROMPT=0 git -C /tmp/repoquarantine-source fetch --no-tags --depth=1 origin "$COMMIT"; \
    git -C /tmp/repoquarantine-source checkout --detach FETCH_HEAD; \
    test "$(git -C /tmp/repoquarantine-source rev-parse HEAD)" = "$COMMIT"; \
    rm -rf /opt/repoquarantine/npm-cache; \
    mkdir -p /opt/repoquarantine/repository /opt/repoquarantine/npm-cache/_cacache; \
    cd /tmp/repoquarantine-source; \
    if test -f package-lock.json; then \
      lockfile_source=existing; \
    else \
      lockfile_source=generated; \
      npm install --package-lock-only --ignore-scripts --no-audit --no-fund --cache /opt/repoquarantine/npm-cache; \
    fi; \
    npm ci --ignore-scripts --no-audit --no-fund --cache /opt/repoquarantine/npm-cache; \
    test -d /opt/repoquarantine/npm-cache/_cacache; \
    cp package-lock.json /opt/repoquarantine/repository/package-lock.json; \
    lock_sha256="$(sha256sum /opt/repoquarantine/repository/package-lock.json | cut -d ' ' -f1)"; \
    cache_manifest_sha256="$(find /opt/repoquarantine/npm-cache -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -d ' ' -f1)"; \
    printf '{\n  "schema_version": 1,\n  "repository_url": "%s",\n  "commit": "%s",\n  "lockfile_source": "%s",\n  "package_lock_sha256": "%s",\n  "npm_cache_manifest_sha256": "%s"\n}\n' \
      "$REPOSITORY_URL" "$COMMIT" "$lockfile_source" "$lock_sha256" "$cache_manifest_sha256" \
      > /opt/repoquarantine/repository/preload-manifest.json; \
    rm -rf /tmp/repoquarantine-source; \
    chmod -R a=rX /opt/repoquarantine

USER node
WORKDIR /sandbox/workspace
"""


class PreparationError(ValueError):
    """A repository cannot be prepared safely or explicitly."""


def parse_repository(url, commit):
    """Return validated repository coordinates without opening anything."""

    if not isinstance(url, str):
        raise PreparationError("repository URL must be https://github.com/OWNER/REPO")
    match = REPOSITORY_RE.fullmatch(url)
    if not match:
        raise PreparationError(
            "repository URL must be exactly https://github.com/OWNER/REPO "
            "with no suffix, credentials, query, or traversal"
        )
    owner = match.group("owner")
    repo = match.group("repo")
    if "--" in owner:
        raise PreparationError("owner must contain only alphanumeric characters or single hyphens")
    if repo.endswith(".git"):
        raise PreparationError("repository URL must omit the .git suffix")
    if ".." in owner or ".." in repo or repo in (".", ".."):
        raise PreparationError("owner and repository must not contain '..'")
    if not isinstance(commit, str) or not COMMIT_RE.fullmatch(commit):
        raise PreparationError("commit must be exactly 40 hexadecimal characters")
    return owner, repo, commit.lower()


def _load_json_object(path, label):
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except FileNotFoundError as exc:
        raise PreparationError(f"missing {label}; only npm repositories are supported") from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise PreparationError(f"cannot read {label}: {exc}") from exc
    if not isinstance(value, dict):
        raise PreparationError(f"{label} must contain a JSON object")
    return value


def _looks_like_git_dependency(value):
    if not isinstance(value, str):
        return False
    candidate = value.strip().lower()
    prefixes = (
        "git:",
        "git+",
        "git@",
        "github:",
        "gitlab:",
        "bitbucket:",
        "gist:",
    )
    if candidate.startswith(prefixes):
        return True
    if re.match(r"^(?:https?|ssh)://(?:[^/]*@)?(?:www\.)?(?:github|gitlab|bitbucket)\.com/", candidate):
        return True
    return bool(re.match(r"^[a-z0-9_.-]+/[a-z0-9_.-]+(?:#.*)?$", candidate))


def _reject_git_dependencies(package, lockfile):
    locations = []
    for field in DEPENDENCY_FIELDS:
        dependencies = package.get(field, {})
        if isinstance(dependencies, dict):
            for name, specifier in dependencies.items():
                if _looks_like_git_dependency(specifier):
                    locations.append(f"package.json {field}.{name}")
        elif field != "bundleDependencies" and not isinstance(dependencies, (list, type(None))):
            locations.append(f"package.json {field}")
    def scan_lockfile(value, path=""):
        if not isinstance(value, dict):
            return
        for field in ("resolved", "version"):
            if _looks_like_git_dependency(value.get(field)):
                locations.append(f"package-lock.json {path}{field}".strip())
        for key, entry in value.items():
            if isinstance(entry, dict):
                scan_lockfile(entry, f"{path}{key}.")

    if lockfile:
        scan_lockfile(lockfile)
    if locations:
        raise PreparationError(
            "git dependencies are unsupported; npm preparation accepts registry dependencies only: "
            + ", ".join(locations[:5])
        )


def inspect_checkout(checkout):
    """Validate package-manager support and report the lockfile source."""

    package = _load_json_object(checkout / "package.json", "package.json")
    manager = package.get("packageManager")
    if isinstance(manager, str) and not manager.startswith("npm@"):
        if manager.startswith(("yarn@", "pnpm@")):
            raise PreparationError(f"unsupported package manager {manager}; only npm is supported")
        raise PreparationError(f"unsupported packageManager declaration {manager!r}; only npm is supported")
    has_npm_lock = (checkout / "package-lock.json").is_file()
    other_locks = [name for name in ("yarn.lock", "pnpm-lock.yaml") if (checkout / name).is_file()]
    if not has_npm_lock and other_locks:
        raise PreparationError(
            "pnpm/yarn-only repositories are unsupported; found " + ", ".join(other_locks)
        )
    if (checkout / "npm-shrinkwrap.json").exists() and not has_npm_lock:
        raise PreparationError("npm-shrinkwrap-only repositories are unsupported; package-lock.json is required or generated")
    lockfile = _load_json_object(checkout / "package-lock.json", "package-lock.json") if has_npm_lock else None
    _reject_git_dependencies(package, lockfile)
    return "existing" if has_npm_lock else "generated"


def _output_tail(completed):
    output = "\n".join(part.strip() for part in (completed.stdout, completed.stderr) if part and part.strip())
    return output[-4000:]


def _run(arguments, label, timeout, env=None):
    try:
        completed = subprocess.run(
            arguments,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
        )
    except FileNotFoundError as exc:
        raise PreparationError(f"{label} failed: required executable {arguments[0]!r} was not found") from exc
    except subprocess.TimeoutExpired as exc:
        raise PreparationError(f"{label} timed out after {timeout} seconds") from exc
    except OSError as exc:
        raise PreparationError(f"{label} failed: {exc}") from exc
    if completed.returncode != 0:
        detail = _output_tail(completed)
        raise PreparationError(f"{label} failed with exit code {completed.returncode}" + (f":\n{detail}" if detail else ""))
    return completed


def clone_and_inspect(url, commit, destination):
    env = os.environ.copy()
    env.update({"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "CI": "1"})
    _run(["git", "init", "-q", str(destination)], "git init", 30, env=env)
    _run(
        ["git", "-C", str(destination), "remote", "add", "origin", url],
        "git remote setup",
        30,
        env=env,
    )
    _run(
        ["git", "-C", str(destination), "fetch", "--no-tags", "--depth=1", "origin", commit],
        "repository fetch (private repositories are unsupported; check the public URL and commit)",
        120,
        env=env,
    )
    _run(
        ["git", "-C", str(destination), "checkout", "--detach", "FETCH_HEAD"],
        "commit checkout",
        60,
        env=env,
    )
    actual = _run(
        ["git", "-C", str(destination), "rev-parse", "HEAD"],
        "commit verification",
        30,
        env=env,
    ).stdout.strip()
    if actual != commit:
        raise PreparationError(f"commit verification failed: expected {commit}, got {actual!r}")
    return inspect_checkout(destination)


def generate_policies(owner, repo):
    old_path = "/expressjs/express.git"
    new_path = f"/{owner}/{repo}.git"
    result = {}
    for name in ("openshell-runtime.yaml", "openshell-boundary.yaml"):
        original = (ROOT / "policies" / name).read_text(encoding="utf-8")
        if original.count(old_path) != 2:
            raise PreparationError(f"internal policy template error: expected two GitHub paths in {name}")
        result[name] = original.replace(old_path, new_path)
    return result


def generate_runbook(url, commit, install_scripts=False):
    """Install scripts run only in the sandboxed replay, never during preparation."""

    return {
        "schema_version": 1,
        "repository": {"url": url + ".git", "commit": commit},
        "setup": [
            {
                "cwd": ".",
                "command": "cp /opt/repoquarantine/repository/package-lock.json ./package-lock.json",
                "timeout_seconds": 30,
            },
            {
                # The image cache stays read-only. npm must be able to write next to
                # cached metadata when a lockfile omits its "resolved" URLs.
                "cwd": ".",
                "command": 'cp -r --no-preserve=mode /opt/repoquarantine/npm-cache "$HOME/npm-cache"',
                "timeout_seconds": 300,
            },
            {
                "cwd": ".",
                "command": (
                    'npm ci --cache "$HOME/npm-cache" '
                    + ("" if install_scripts else "--ignore-scripts ")
                    + "--no-audit --no-fund --offline"
                ),
                "timeout_seconds": 600,
            },
        ],
        "checks": [{"cwd": ".", "command": "npm test", "timeout_seconds": 600}],
        "capture_npm_dependency_metadata": True,
    }


def generate_next_steps(out, image):
    return f"""# Next steps

1. Run the OpenShell 0.1.12 prover and require exactly `result: within_boundary`:

   ```sh
   openshell-prover check --boundary {out}/openshell-boundary.yaml {out}/openshell-runtime.yaml
   ```

2. Start a Scout sandbox from `{image}` with `{out}/openshell-runtime.yaml`. Give the Scout `{out}/runbook.json`, run it, and retain its result, effective policy, and logs.
3. Start a fresh Verifier session and sandbox from the same image and policy. Replay the identical runbook bytes and retain the same evidence.
4. Collect the raw evidence in `RUN_DIR` (`prover-result.txt`, and for each of `scout/` and `verifier/`: `runbook.json`, `runner-result.json`, `effective-policy.yaml` from `openshell policy get NAME --full`, `ocsf.txt` from `openshell logs NAME -n 100000`). Then compute the RunReceipt. Agent prose is not evidence:

   ```sh
   python3 scripts/build_receipt.py RUN_DIR
   ```

No service is declared. Add one only after reviewing a specific start command and loopback health check.
Live OpenShell test: not run.
"""


def write_artifacts(staging, url, owner, repo, commit, install_scripts=False):
    (staging / "Dockerfile").write_text(DOCKERFILE, encoding="utf-8")
    for name, content in generate_policies(owner, repo).items():
        (staging / name).write_text(content, encoding="utf-8")
    runbook = generate_runbook(url, commit, install_scripts)
    (staging / "runbook.json").write_text(json.dumps(runbook, indent=2) + "\n", encoding="utf-8")


def prepare(url, commit, out, install_scripts=False):
    owner, repo, commit = parse_repository(url, commit)
    out = Path(out)
    if out.exists() or out.is_symlink():
        raise PreparationError(f"output path already exists: {out}")
    if not out.name or out.name in (".", ".."):
        raise PreparationError("output path must name a new directory")
    out.parent.mkdir(parents=True, exist_ok=True)
    image = f"localhost/repoquarantine-{owner}-{repo}:{commit[:12]}".lower()
    staging = Path(tempfile.mkdtemp(prefix=f".{out.name}.tmp-", dir=out.parent))
    try:
        with tempfile.TemporaryDirectory(prefix="repoquarantine-checkout-") as checkout:
            lockfile_source = clone_and_inspect(url, commit, Path(checkout) / "source")
        write_artifacts(staging, url, owner, repo, commit, install_scripts)
        _run(
            [
                "docker",
                "build",
                "--file",
                str(staging / "Dockerfile"),
                "--tag",
                image,
                "--build-arg",
                f"REPOSITORY_URL={url}",
                "--build-arg",
                f"COMMIT={commit}",
                str(staging),
            ],
            "Docker image preparation (npm install/ci failures are unsupported for this repository)",
            1800,
        )
        # The runbook must be valid before a successful preparation is reported.
        from repoquarantine.runbook import validate_runbook

        validate_runbook(generate_runbook(url, commit, install_scripts))
        metadata = {
            "schema_version": 1,
            "repository": {"url": url, "owner": owner, "repo": repo, "commit": commit},
            "base_image": BASE_IMAGE,
            "image": image,
            "lockfile_source": lockfile_source,
            "cache_fill_command": "npm ci --ignore-scripts --no-audit --no-fund --cache /opt/repoquarantine/npm-cache",
            "install_scripts_in_sandbox": install_scripts,
            "live_openshell_test": "not run",
        }
        (staging / "preparation.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        (staging / "NEXT_STEPS.md").write_text(generate_next_steps(out, image), encoding="utf-8")
        os.replace(staging, out)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return image, lockfile_source


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", help="https://github.com/OWNER/REPO")
    parser.add_argument("--commit", required=True, help="exact 40-character commit SHA")
    parser.add_argument("--out", required=True, type=Path, help="new output directory")
    parser.add_argument(
        "--install-scripts",
        action="store_true",
        help="let npm lifecycle scripts run in the sandboxed Scout and Verifier runs; "
        "preparation itself never runs them",
    )
    args = parser.parse_args(argv)
    try:
        image, lockfile_source = prepare(
            args.repository, args.commit, args.out, args.install_scripts
        )
    except (PreparationError, OSError) as exc:
        parser.exit(2, f"repository preparation failed: {exc}\n")
    source_note = "upstream package-lock.json" if lockfile_source == "existing" else "upstream had no package-lock.json"
    print(f"Prepared image: {image}")
    print(f"Lockfile: {lockfile_source} ({source_note})")
    print("Cache: filled by real npm ci --ignore-scripts")
    print(f"Artifacts: {args.out}")
    print(f"Next steps: {args.out / 'NEXT_STEPS.md'}")
    print("Live OpenShell test: not run")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
