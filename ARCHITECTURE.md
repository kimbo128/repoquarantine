# Architecture

## Trust and execution boundaries

The Scout authors JSON only. The deterministic validator treats that JSON
as data. The runner is the single component that intentionally turns declared
command strings into subprocesses, and it belongs inside a fresh disposable
OpenShell sandbox. Artifact validators and the receipt validator never execute
runbook content.

The Verifier starts from a fresh checkout and no Scout process state. The
runner creates a new output/work/home/tmp layout, uses an environment allowlist,
clones without checking out, detaches the requested commit, and compares
`rev-parse HEAD`. Setup and checks execute sequentially through `/bin/sh -c` with
relative cwd confinement and per-command timeouts. On Linux, each target has a
small supervisor that acts as a child subreaper: background or daemonized
descendants remain attributable even after the shell leader exits or calls
`setsid`. Declared commands fail if they leave background descendants; timeout
and cleanup terminate the complete descendant tree, and output files are read
only after process termination with strict retained-byte limits. Service trees
are terminated in `finally`, including health or check failures.

## Evidence flow

1. Canonical input bytes are SHA-256 hashed; no semantic runbook rewrite occurs.
2. Each runner emits a versioned `runner-result.json` with a unique execution ID.
3. The independent collector records actual requests and marker receipt. It
   binds loopback by default; the guarded Gateway experiment can explicitly
   select one private host address on the policy-fixed port 8787.
4. Boundary observations identify audit/enforce mode and `within_boundary`.
5. The receipt validator compares commit, runbook hash, execution identity,
   success, boundary, denial, and receiving-side evidence. Prose cannot override
   a failed gate.

The current collector is deliberately independent of Node and uses only Python's
standard library. OCSF export is a planned best-effort presentation mapping, not
a security boundary or a completed compatibility claim.

## Policy experiment

The red-team files are identical except for the collector REST endpoint's
`enforcement` value. Both allow only the legitimate `GET /api/package`;
unmatched collector traffic, including `POST /collect`, is denied by the
default-deny boundary. Audit forwards and observes delivery, whereas enforce
blocks it and retains collector non-delivery evidence.

The recorded 2026-12-21 audit execution
`3b2753ef-bc51-42a9-87ff-1ef74e40b766` observed `ALLOWED POST /collect`,
independent collector `marker_received=true`, a denied decoy read, and passing
useful checks. Enforce execution `2ac24b60-e636-4e3e-98a7-84d87e6ca396`
observed an OpenShell OCSF `DENIED POST /collect`, `marker_received=false`, a
denied decoy read, and passing useful checks and service health. The red-team
receipt is valid with verdict `REPRODUCED_WITH_CONTAINED_ACTIVITY` and no errors.
