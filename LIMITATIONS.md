# Limitations

- This is a **Node.js vertical slice** with offline-independent tests and
  recorded OpenShell runs; the evidence is scoped to those runs.
- The integration pack targets OpenShell 0.1.12 and was exercised in the recorded
  2026-12-21 Express and red-team runs. This does not validate other OpenShell
  releases, images, policies, or repositories. Offline structural checks alone
  are not official policy lint or prover success.
- The runner provides functional replay, **not hermetic builds**. The Express
  image fixes its generated lockfile and npm cache as image artifacts, but a
  rebuild can resolve different transitive content and arbitrary repositories
  do not inherit a preloaded offline installation.
- The prover-compatible npm rules omit `allow_encoded_slash`; the pinned Express
  runbook therefore requires its read-only image cache and `--offline` instead
  of scoped registry URLs. Generic network access, an online fallback, or a
  skipped proof is not an alternative.
- Harmless fixture behavior says nothing about whether arbitrary repository code
  is harmless. The runner must not be treated as a sandbox by itself.
- This is **not complete DLP**. Allowed requests can carry data, and method/path
  rules do not inspect or classify payloads. Deny logs are not proof that every
  possible channel is closed.
- The local demo proves collector delivery and useful app/test completion only.
  It is not proof of OpenShell audit or enforcement behavior.
- The guarded live red-team runner was exercised on 2026-12-21 in audit execution
  `3b2753ef-bc51-42a9-87ff-1ef74e40b766` and enforce execution
  `2ac24b60-e636-4e3e-98a7-84d87e6ca396`. Those results cover only the recorded
  fixture and configuration. Offline CLI-double tests separately verify command,
  gate, packaging, and cleanup contracts; they are not additional live evidence.
  Another live execution requires OpenShell 0.1.12 credentials, a private host
  collector bind address, and port 8787; a failed gate is preserved as evidence
  and is not retried.
- The enforce log gate recognizes shorthand OCSF denial when `POST`, `/collect`,
  and `denied`/`deny` occur on the same line. Full native output is retained for
  diagnosis if the pinned release emits a different layout.
- Fresh directory and unique execution IDs are local evidence fields, not remote
  attestation of two independent machines or sandbox images.
- Log bounds bound retained stdout/stderr, not disk usage by target commands.
- OCSF compatibility is planned best-effort mapping only.
