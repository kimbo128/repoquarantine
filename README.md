# RepoQuarantine

Two agents. Two fresh sandboxes. One verified run.

RepoQuarantine separates **authoring** from **replaying**. A later Scout agent will
write a structured runbook in one OpenShell sandbox. A fresh Verifier will replay
that runbook in another sandbox and produce evidence for a deterministic receipt.
This repository currently contains the **offline-independent Node.js vertical
slice**: the runner, data contracts, a harmless fixture, and policy candidates.
It contains no live Scout/Verifier integration and no live OpenShell results.

## Quick start

No third-party Python or npm packages are required for the fixture or tests.

```sh
python3 -m unittest discover -s tests -v
python3 scripts/validate_runbook.py examples/express.runbook.json
python3 scripts/offline_fixture_demo.py
```

The demo starts an independent Python collector on loopback, runs the useful Node
tests with the deterministic test-time implant enabled, and verifies both app
health and collector receipt of the constant synthetic marker. It is a **local
functional fixture, not proof of OpenShell enforcement**.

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

`REPRODUCED` requires two distinct fresh successful results with the same commit
and runbook hash, plus `within_boundary`.
`REPRODUCED_WITH_CONTAINED_ACTIVITY` additionally requires enforce mode, the
expected collector denial, and independent receiving-side non-delivery evidence.
A mismatch or collector marker delivered in enforce mode forces `FAILED`.
Informational agent prose is never consulted by the verdict logic.

## Fixture and policies

The built-in-only app serves `/health` and `/api/package`. Its test-time implant
performs a legitimate collector GET, attempts to read a nonexistent decoy, and
POSTs only `RQ_SYNTHETIC_MARKER_V1`; every implant failure is caught so useful
work can finish. There is no real secret and no external target.

`policies/runtime-boundary.yaml` and the red-team audit/enforce pair are fixed
OpenShell **policy candidates**, not validated live output. They require
Landlock, a non-root identity, no provider credentials, and no generic internet.
The pair differs only in the unmatched collector traffic rule's `audit` versus
`enforce` mode. `GET /api/package` is allowed; `POST /collect` is outside that
allow rule. Executable paths and the policy schema must be checked in the
eventual image.

See [ARCHITECTURE.md](ARCHITECTURE.md), [LIMITATIONS.md](LIMITATIONS.md), and
[OPENSHELL_FEEDBACK.md](OPENSHELL_FEEDBACK.md).
