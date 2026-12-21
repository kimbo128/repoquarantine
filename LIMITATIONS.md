# Limitations

- This is a **Node.js vertical slice** and an offline-independent implementation.
- The integration pack targets OpenShell 0.1.12 but remains candidates only.
  Offline structural checks are not official policy lint or prover success.
  Identity mappings, executable paths, smart-HTTP matchers, enforcement,
  effective-policy capture, and OCSF commands still require the guarded host
  preflight and live Gate A.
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
- The guarded live red-team runner is implemented but has not been executed on
  a Gateway here. Its offline CLI-double tests verify command, gate, packaging,
  and cleanup contracts only, never OpenShell enforcement. Live execution
  requires OpenShell 0.1.12 credentials, a private host collector bind address,
  and port 8787; a failed gate is preserved as evidence and is not retried.
- The enforce log gate recognizes shorthand OCSF denial when `POST`, `/collect`,
  and `denied`/`deny` occur on the same line. Full native output is retained for
  diagnosis if the pinned release emits a different layout.
- Fresh directory and unique execution IDs are local evidence fields, not remote
  attestation of two independent machines or sandbox images.
- Log bounds bound retained stdout/stderr, not disk usage by target commands.
- OCSF compatibility is planned best-effort mapping only.
