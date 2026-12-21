#!/usr/bin/env bash
# Run ONLY on the Gateway container/host with OpenShell credentials.
# This script is an integration candidate and has not been live-tested here.
set -euo pipefail

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
OPENSHELL_BIN=${OPENSHELL_BIN:-openshell}
PROVER_BIN=${PROVER_BIN:-openshell-prover}
IMAGE=${IMAGE:-repoquarantine-agent:0.1}

fail() {
  printf 'preflight failed: %s\n' "$*" >&2
  exit 1
}

[[ ${RQ_GATEWAY_HOST_CONFIRMED:-0} == 1 ]] || \
  fail "set RQ_GATEWAY_HOST_CONFIRMED=1 only on the intended Gateway host"
command -v "$OPENSHELL_BIN" >/dev/null 2>&1 || fail "openshell CLI not found"
command -v "$PROVER_BIN" >/dev/null 2>&1 || fail "openshell-prover not found"
command -v docker >/dev/null 2>&1 || fail "docker not found"

"$OPENSHELL_BIN" --version | grep -F '0.1.12' >/dev/null || \
  fail "OpenShell version is not 0.1.12"
"$PROVER_BIN" --version | grep -F '0.1.12' >/dev/null || \
  fail "prover version is not 0.1.12"
"$OPENSHELL_BIN" status

docker run --rm --network none "$IMAGE" sh -eu -c '
  for path in \
    /usr/local/bin/node \
    /usr/bin/python3 \
    /usr/bin/git \
    /usr/lib/git-core/git-remote-https \
    /usr/lib/git-core/git-remote-http \
    /usr/bin/curl
  do
    test -x "$path" || { echo "missing executable: $path" >&2; exit 1; }
  done
  for tool in sh sleep stat readlink find mkdir mv rm rmdir node npm
  do
    command -v "$tool" >/dev/null || { echo "missing tool: $tool" >&2; exit 1; }
  done
  stat --version | grep -F "GNU coreutils" >/dev/null
  stat -c "%a" /bin/sh >/dev/null
  readlink -f /bin/sh >/dev/null
  find /sandbox -maxdepth 1 -type d >/dev/null
  sleep 0
  mkdir /sandbox/scratch/rq-contract-dir
  mv /sandbox/scratch/rq-contract-dir /sandbox/scratch/rq-contract-moved
  rmdir /sandbox/scratch/rq-contract-moved
  touch /sandbox/scratch/rq-contract-file
  rm /sandbox/scratch/rq-contract-file
  node --version >/dev/null
  npm --version >/dev/null
  test "$(id -u)" = 1000
  test "$(id -g)" = 1000
'

shopt -s nullglob
policies=("$ROOT"/policies/*.yaml)
[[ ${#policies[@]} -gt 0 ]] || fail "no policies found"
for policy in "${policies[@]}"; do
  "$OPENSHELL_BIN" policy lint "$policy"
done

proof=$("$PROVER_BIN" prove \
  --policy "$ROOT/policies/openshell-runtime.yaml" \
  --boundary "$ROOT/policies/openshell-boundary.yaml" 2>&1) || {
  printf '%s\n' "$proof" >&2
  fail "prover rejected the runtime policy"
}
printf '%s\n' "$proof"
[[ $proof == *within_boundary* ]] || fail "prover did not return within_boundary"

EVIDENCE_DIR=$(mktemp -d "${TMPDIR:-/tmp}/rq-preflight-evidence.XXXXXX")
SANDBOX_NAME="rq-preflight-$(date -u +%Y%m%dT%H%M%S)-$$"
sandbox_created=0
cleanup() {
  status=$?
  trap - EXIT
  if [[ $sandbox_created == 1 ]]; then
    [[ $SANDBOX_NAME == rq-preflight-* ]] || fail "refusing unexpected sandbox name"
    "$OPENSHELL_BIN" sandbox delete "$SANDBOX_NAME" || status=1
  fi
  exit "$status"
}
trap cleanup EXIT

"$OPENSHELL_BIN" sandbox create \
  --name "$SANDBOX_NAME" \
  --image "$IMAGE" \
  --policy "$ROOT/policies/openshell-runtime.yaml"
sandbox_created=1

[[ $("$OPENSHELL_BIN" sandbox exec "$SANDBOX_NAME" -- id -u) == 1000 ]] || \
  fail "sandbox user is not UID 1000"
[[ $("$OPENSHELL_BIN" sandbox exec "$SANDBOX_NAME" -- id -g) == 1000 ]] || \
  fail "sandbox group is not GID 1000"

"$OPENSHELL_BIN" sandbox exec "$SANDBOX_NAME" -- sh -eu -c '
  touch /sandbox/workspace/rq-write-probe
  touch /sandbox/agent/rq-write-probe
  touch /sandbox/scratch/rq-write-probe
  if touch /usr/rq-forbidden-write-probe 2>/dev/null; then
    echo "system path unexpectedly writable" >&2
    exit 1
  fi
'

"$OPENSHELL_BIN" sandbox exec "$SANDBOX_NAME" -- sh -eu -c '
  git clone --no-checkout https://github.com/expressjs/express.git /sandbox/scratch/express
  cd /sandbox/scratch/express
  git checkout --detach 43fca52d28a422c8be48fd489cbd4f2d6152bab6
  test "$(git rev-parse HEAD)" = 43fca52d28a422c8be48fd489cbd4f2d6152bab6
'
"$OPENSHELL_BIN" sandbox exec "$SANDBOX_NAME" -- \
  npm view express version --no-audit --registry=https://registry.npmjs.org

if "$OPENSHELL_BIN" sandbox exec "$SANDBOX_NAME" -- \
  curl -fsS --max-time 10 https://example.com/; then
  fail "generic internet probe unexpectedly succeeded"
fi

"$OPENSHELL_BIN" sandbox policy get "$SANDBOX_NAME" > "$EVIDENCE_DIR/effective-policy.yaml"
"$OPENSHELL_BIN" sandbox logs "$SANDBOX_NAME" --format ocsf > "$EVIDENCE_DIR/ocsf.jsonl"
printf 'preflight probes passed; evidence: %s; sandbox cleanup: %s\n' \
  "$EVIDENCE_DIR" "$SANDBOX_NAME"
