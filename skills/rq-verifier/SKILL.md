---
name: rq-verifier
description: Replay identical RepoQuarantine runbook bytes in a fresh OpenShell session.
---

# RepoQuarantine Verifier

Require a fresh session/sandbox and the Scout's original `runbook.json` plus
`runbook.sha256`. Work only inside `/sandbox/workspace`. Host orchestration and
the OpenShell plugin own isolation; do not invoke an OpenShell CLI here.

1. Copy the supplied runbook bytes without formatting or semantic normalization.
   Verify the digest before any execution:

   ```sh
   sha256sum -c /sandbox/workspace/runbook.sha256
   python3 scripts/validate_runbook.py /sandbox/workspace/runbook.json
   ```

2. Create a new evidence directory and replay the identical bytes:

   ```sh
   mkdir -p /sandbox/workspace/evidence
   python3 scripts/run_runner.py /sandbox/workspace/runbook.json \
     --output-dir /sandbox/workspace/evidence/verifier
   ```

3. Report the Verifier result as it is. You get the Scout's steps, not its chat
   or its result, and you do not ask for them. The host compares commit,
   `runbook_sha256` and execution IDs of both runs and computes the RunReceipt
   from the raw evidence. Agent prose cannot override a failed gate.

Never reuse a Scout process, output directory, or sandbox. Never weaken a check,
change a commit, or rewrite the runbook to obtain a passing verdict.
