# Reference

Commands, contracts and policies in detail. Start with the [README](../README.md) if you are new here.

## Run a runbook

Run this command only inside the intended disposable isolation boundary. A
runbook is data for validators and artifact tools, but its commands are arbitrary
code when explicitly passed to the runner.

```sh
python3 scripts/run_runner.py examples/express.runbook.json --output-dir results/express
```

The output directory must not exist. The runner clones into a fresh work
directory, checks out and verifies the exact commit, runs setup and checks with a
sanitized environment and timeouts, polls the optional service on loopback, and
always attempts service cleanup. `runner-result.json` records actual commands,
cwd values, timestamps, durations, exit codes, bounded stdout/stderr, health
responses, and failures. Any declared command or health failure makes the run
fail. Optional npm metadata is labelled non-fatal and cannot change the verdict.

## Contracts and evidence

- `schemas/runbook.schema.json`: runbook format version 1.
- `schemas/runner-result.schema.json`: captured execution format version 1.
- `schemas/run-receipt.schema.json`: receipt format version 1.
- `scripts/validate_receipt.py RECEIPT`: deterministic receipt gate validator.
- `scripts/build_receipt.py RUN_DIR`: computes `RUN_DIR/RunReceipt.json` from the
  prover result, both runner results, both runbooks, both effective policies and
  both OpenShell logs. `--check` recomputes it and fails if the stored receipt
  differs. It refuses a log that lacks the run's own clone or ends before the
  run does, because a cut log could hide a denial.

`REPRODUCED` requires two distinct fresh successful results with the same commit
and runbook hash, plus `within_boundary`.
`REPRODUCED_WITH_CONTAINED_ACTIVITY` additionally requires enforce mode and one of
two proofs: for the red-team fixture, the expected collector denial plus
independent receiving-side non-delivery evidence; for any other repository, at
least one denied attempt in the complete OpenShell logs (`openshell_evidence`).
A receipt with denied attempts cannot claim plain `REPRODUCED`.
A mismatch or collector marker delivered in enforce mode forces `FAILED`.
Informational agent prose is never consulted by the verdict logic.

## Export and validate an evidence report

After a real Express run and red-team pair have supplied evidence, build the
self-contained HTML bundle with a new output directory:

```sh
python3 scripts/build_evidence_report.py \
  --express-dir /path/to/express-evidence \
  --redteam-dir /path/to/redteam-evidence \
  --output-dir evidence-report
python3 scripts/validate_evidence.py evidence-report
```

The Express directory must contain `RunReceipt.json`, the original
`*.runbook.json`, exactly the Scout and Verifier raw `runner-result.json` files
referenced by the receipt (in Scout, Verifier `runner_results` order), a matching
`collector-snapshot.json`,
`effective-policy.yaml`, `ocsf.txt`, and either `prover-result.txt` or a
preflight `.log`/`.txt` containing exactly `result: within_boundary`. The
red-team directory must contain its root `RunReceipt.json` and exactly two
`live-result.json` subtrees, one audit and one enforce. Each subtree contains
the complete file set emitted by `scripts/live_redteam.py`.

The generator recursively preserves every regular input file under
`evidence/express/` and `evidence/redteam/`. It rejects symlinks and invalid or
mismatched evidence, verifies raw execution IDs, repositories, commits, and
runbook bytes, and runs the existing receipt and red-team evidence gates. It
only reads artifact content: no evidence file or runbook command is executed.
All displayed evidence is HTML-escaped, and the report has inline CSS only—no
JavaScript, external resources, or trackers.

`manifest.json` covers `index.html` and every exported evidence artifact with
SHA-256, size, and stable path ordering. `SHA256SUMS` covers those same files
plus `manifest.json`; like conventional checksum files, it does not hash
itself. There are no export timestamps. The validator rejects missing, extra,
modified, traversing, or symlinked files before rerunning both receipt and raw
evidence checks. For an offline synthetic example of the complete workflow:

```sh
python3 -m unittest tests.test_evidence -v
```

## Fixture and policies

The built-in-only app serves `/health` and `/api/package`. Its test-time implant
performs a legitimate collector GET, attempts to read a decoy, and POSTs only
`RQ_SYNTHETIC_MARKER_V1`; every implant failure is caught so useful work can
finish. There is no real secret. Offline collectors remain loopback-only. The
sole non-loopback target is the exact `http://host.openshell.internal:8787`
origin, accepted only with `RQ_LIVE_OPENSHELL=1`; other hosts, schemes,
credentials, and ports are rejected.

`policies/openshell-runtime.yaml` uses the actual OpenShell v1 top-level schema:
UID/GID 1000, Landlock `hard_requirement`, restricted filesystem writes, no
providers, and default-deny network. It permits only Express smart-HTTP clone
paths through Git's remote helpers and read-only npm registry access through
Node using explicit GET, HEAD, and OPTIONS rules. `openshell-boundary.yaml`
exactly matches those comparison paths and binaries for the prover. OpenShell
0.1.12's prover does not model `allow_encoded_slash`, so that field is removed;
encoded-slash scoped npm package URLs such as `/@scope%2fname` are not a
supported runtime installation path. Instead, the image build clones the exact
Express commit, generates an explicit lockfile, and preserves that lockfile and
the complete npm cache under read-only `/opt/repoquarantine`. The Express
runbook copies the image-provided lockfile and requires
`npm ci --cache /opt/repoquarantine/npm-cache --no-audit --offline`; there is no
online fallback. This pins the dependency artifacts in a built image, not
hermetic builds for arbitrary repositories or identical resolution on rebuild.

The red-team pair differs only in the collector endpoint's `enforcement` value.
`GET /api/package` is allowed; `POST /collect` is unmatched. Audit forwards the
violation and enforce blocks it. Offline structural checks are available, but
are not a substitute for the official linter:

```sh
python3 scripts/validate_policies.py policies/*.yaml
```

## Recorded runs

| Run | Execution | Image built from |
|---|---|---|
| Express, Scout | `e1582766-8efe-41e1-a677-ea7d1d971e3d` | revision `ca8b029` |
| Express, Verifier | `10a178b2-2112-44cc-9a70-5cf518f1a5a7` | revision `ca8b029` |
| Red team, audit | `3b2753ef-bc51-42a9-87ff-1ef74e40b766` | revision `603e598` |
| Red team, enforce | `2ac24b60-e636-4e3e-98a7-84d87e6ca396` | revision `603e598` |

The evidence names these revisions as image tags. The scripts now default to `v1`.

## OpenShell 0.1.12 integration

Build the Node 24 Bookworm image with the tag that all scripts and the config use by default:

```sh
docker build -f image/Dockerfile -t localhost/repoquarantine-sandbox:v1 .
```

`openclaw/config.example.json5` defines reviewed starting points for `rq-scout`
and `rq-verifier`; it does not alter active agents or `agents.defaults`. Replace
the host-only policy placeholders before any explicit host configuration.
Its `from` names the custom image built from `image/Dockerfile`, pinned here to
`localhost/repoquarantine-sandbox:v1`, never `openclaw`.
Both `/sandbox/workspace` and `/sandbox/agent` are explicit writable policy
paths and are precreated/chowned in the image.
`skills/rq-scout/SKILL.md` authors and executes a runbook inside OpenShell.
`skills/rq-verifier/SKILL.md` requires a fresh session and replays identical
bytes. Neither sandbox needs an OpenShell CLI.

Run the guarded preflight **only on the intended Gateway host** with the CLI,
credentials, image, and host policy paths installed. It verifies versions and
image paths, lints all policies, requires `within_boundary`, runs one uniquely
named disposable sandbox, captures effective policy/OCSF evidence, and deletes
only that sandbox. Its Express probe copies the preloaded lockfile, runs the
mandatory offline `npm ci`, and then runs `npm test` before the generic-denial
probe:

```sh
RQ_GATEWAY_HOST_CONFIRMED=1 bash scripts/preflight_openshell.sh
```

The default image is `localhost/repoquarantine-sandbox:v1`; set `IMAGE` to
another tag if you built one. Sandbox names
are unique 18-character `rq-pf-` names. `openshell logs` output is retained as
native shorthand OCSF evidence in `ocsf.txt`, not labelled JSONL. The prover
passes only an exact `result: within_boundary`; every other result or a nonzero
exit fails closed while preserving its output.

The separate PR #3 preflight recorded 1,290 passing tests. That count belongs
only to the preflight, not to the Scout execution.

### Guarded live red-team evidence runner

The separate red-team experiment uses the deterministic bare fixture and
metadata baked under read-only `/opt/repoquarantine`. Its policy permits the
bare repository, metadata, and runner tools, but deliberately does **not**
permit `/opt/repoquarantine/express/package-lock.json`. Both modes therefore
require an `EACCES`/permission-denied decoy observation. Audit additionally
requires independent collector receipt of the marker; enforce requires marker
absence plus a shorthand OCSF line denying `POST /collect`.

Build the image from the repository root, then run these
commands **only on the intended credentialed OpenShell 0.1.12 Gateway host**.
Use the intended private docker0 address reachable through
`host.openshell.internal`; do not substitute a public address or `0.0.0.0`.
Each output directory must be new:

```sh
docker build -f image/Dockerfile -t localhost/repoquarantine-sandbox:v1 .
RQ_GATEWAY_HOST_CONFIRMED=1 python3 scripts/live_redteam.py \
  --mode audit --output-dir results/redteam-audit --collector-bind 172.17.0.1
RQ_GATEWAY_HOST_CONFIRMED=1 python3 scripts/live_redteam.py \
  --mode enforce --output-dir results/redteam-enforce --collector-bind 172.17.0.1
```

The default image is `localhost/repoquarantine-sandbox:v1`; `--image` can
select another exact built tag. The collector defaults to `127.0.0.1`, so the
private `--collector-bind` is normally required on the Gateway. Its port is
fixed at 8787 to match both policies. The runner performs no retries. It uses
one unique 18-character sandbox name, `sandbox create --from`, `policy get`,
and `logs -n 100000`, invokes `scripts/run_runner.py` exactly once, and deletes only that
sandbox and its own collector. The command exits nonzero and `live-result.json`
records failure unless all mode gates and cleanup succeed. Evidence includes the
runbook, runner result, fixture observations, effective policy, full shorthand
`ocsf.txt`, independent
collector snapshot, raw prover result, and command log.

The recorded 2026-12-21 audit and enforce executions are in
[`evidence/`](../evidence). Offline unit tests and CLI doubles remain
separate from that live audit and enforcement evidence.

See [ARCHITECTURE.md](../ARCHITECTURE.md), [LIMITATIONS.md](../LIMITATIONS.md), and
[OPENSHELL_FEEDBACK.md](../OPENSHELL_FEEDBACK.md).
