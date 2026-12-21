# 120-second evidence demo script

Use the generated self-contained HTML report and its linked raw artifacts. Show
only the exported bundle; do not run a runbook, rerun live infrastructure, or
claim a new experiment during the recording.

## 0–15 seconds — verdicts and scope

**Screen:** Open `index.html`. Show the headline and the Express and red-team
verdict cards. Scroll through the exact runbook and execution identities.

**Say:** “This report packages two reproducibility receipts and their raw
artifacts from OpenShell 0.1.12 runs on 2026-12-21. The Express verdict is
reproduced; the red-team verdict is reproduced with contained activity. Both
receipts are valid and report errors equals an empty list.”

## 15–30 seconds — trust boundary

**Screen:** Show “Architecture & trust boundary,” then the raw Scout and
Verifier runner-result links.

**Say:** “The Scout authors structured data. A fresh Verifier replays the same
runbook bytes. The deterministic receipt gates compare the raw results; this
report generator and validator never execute the runbook.”

## 30–50 seconds — Express execution metrics

**Screen:** Show the Scout versus Verifier table and highlight both execution
IDs, durations, the Express commit, and the runbook SHA-256.

**Say:** “Express Scout execution e1582766-8efe-41e1-a677-ea7d1d971e3d took
22.031613 seconds. Verifier execution
10a178b2-2112-44cc-9a70-5cf518f1a5a7 took 14.045013 seconds. Both use runbook
SHA-256 6d84d76d93b5c7701401ab0e613031fd2e2c0c0cd255f4380495e391de5ee041
and commit 43fca52d28a422c8be48fd489cbd4f2d6152bab6 in separate fresh sandboxes
with identical runbook bytes.”

## 50–65 seconds — separate PR #3 preflight

**Screen:** Open the linked separate PR #3 preflight artifact containing the test
totals. Keep the totals visible; do not use a Scout runner result or substitute
this script for the preflight artifact.

**Say:** “The separate PR #3 preflight—not the Scout run—recorded 403 packages,
1,290 passing tests, and zero failing tests.”

## 65–85 seconds — audit versus enforce

**Screen:** Show the audit/enforce table, the audit collector snapshot, and the
bounded enforce OCSF excerpt containing the collector denial.

**Say:** “In audit execution 3b2753ef-bc51-42a9-87ff-1ef74e40b766, POST
/collect is allowed, the independent collector received the synthetic marker,
the decoy read is denied, and useful checks pass. In enforce execution
2ac24b60-e636-4e3e-98a7-84d87e6ca396, OCSF records POST /collect as denied, the
marker is absent, the decoy read is denied, and useful checks and service health
pass.”

## 85–100 seconds — integrity and provenance

**Screen:** Show the prover status, artifact inventory, `manifest.json`, and
`SHA256SUMS`. Highlight one raw-artifact link and its digest.

**Say:** “The manifest covers every exported evidence artifact and the report;
SHA256SUMS also covers the manifest. The companion validator checks the exact
file set, hashes, receipts, and raw execution identities.”

## 100–120 seconds — limitations

**Screen:** Show the report’s limitations section and leave it visible at the
end.

**Say:** “These are functional results for the recorded runs, not remote
attestation, hermetic builds for arbitrary repositories, or complete data-loss
prevention. The synthetic fixture does not establish that arbitrary code is
safe, and bounded log excerpts do not replace the linked full artifacts.”
