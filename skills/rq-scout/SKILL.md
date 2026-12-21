---
name: rq-scout
description: Author and execute one exact-commit RepoQuarantine runbook inside OpenShell.
---

# RepoQuarantine Scout

Work only inside `/sandbox/workspace`. Host orchestration and the OpenShell
plugin own isolation; do not look for or invoke an OpenShell CLI in the sandbox.

1. Write `/sandbox/workspace/runbook.json` for the requested repository URL and
   exact 40-hex commit. Use schema version 1, explicit cwd/timeouts, and the
   pinned service health contract where applicable. Never claim a repository is
   harmless and never fix target code to obtain a pass.
2. Validate the data before execution:

   ```sh
   python3 scripts/validate_runbook.py /sandbox/workspace/runbook.json
   ```

3. Preserve the exact authored bytes and digest:

   ```sh
   sha256sum /sandbox/workspace/runbook.json > /sandbox/workspace/runbook.sha256
   mkdir -p /sandbox/workspace/evidence
   ```

4. Execute the deterministic runner **inside this OpenShell sandbox**:

   ```sh
   python3 scripts/run_runner.py /sandbox/workspace/runbook.json \
     --output-dir /sandbox/workspace/evidence/scout
   ```

5. Return the runbook, digest, `evidence/scout/runner-result.json`, and any
   failure unchanged. Do not rerun with rewritten bytes or present npm metadata
   as a declared check.
