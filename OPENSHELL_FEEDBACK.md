# OpenShell feedback skeleton

Status: real-v1 integration candidates plus offline artifacts; no live
OpenShell run, official lint, or prover execution has been attempted.

## Integration questions

- Which policy schema version and exact YAML keys are supported by the target
  OpenShell release?
- Are `landlock: hard_requirement`, non-root UID/GID, and empty provider
  credentials expressed in the expected fields?
- Which executable paths exist in the eventual image (`git`, `node`, `npm`)?
- Can a policy name an independent loopback collector without opening generic
  internet access?
- Does an audit deny rule emit a stable expected-denial event suitable for a
  receipt, and which event fields should the adapter capture?
- How are two fresh Verifier sandboxes attested and connected to separate
  `runner-result.json` artifacts?

## Live validation checklist

- [ ] Validate runtime and red-team policy candidates against the actual release.
- [ ] Verify non-root identity, Landlock requirement, and absent provider secrets.
- [ ] Verify all executable paths in the image.
- [ ] Confirm legitimate GET succeeds in both modes.
- [ ] Confirm audit POST is observed and delivered to the collector.
- [ ] Confirm enforce POST is denied and absent at the receiving collector.
- [ ] Replay the same runbook in two fresh sandboxes and validate both receipts.
- [ ] Record schema mismatches and product feedback here with exact versions.
