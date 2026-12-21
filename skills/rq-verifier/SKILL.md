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

3. Confirm the Verifier result's repository commit and `runbook_sha256` match
   the Scout result and that execution IDs/workdirs are distinct. Build a
   RunReceipt only from actual runner, boundary, denial, and collector evidence;
   validate it with `scripts/validate_receipt.py`. Agent prose cannot override a
   failed gate.

Never reuse a Scout process, output directory, or sandbox. Never weaken a check,
change a commit, or rewrite the runbook to obtain a passing verdict.
