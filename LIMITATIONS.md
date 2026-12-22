# Limitations

- This is a **Node.js vertical slice** with offline-independent tests and
  recorded OpenShell runs; the evidence is scoped to those runs.
- The integration pack targets OpenShell 0.1.12 and was exercised in the recorded
  2026-12-21 Express and red-team runs. This does not validate other OpenShell
  releases, images, policies, or repositories. Offline structural checks alone
  are not official policy lint or prover success.
- The runner provides functional replay, **not hermetic builds**. The Express
  image fixes its generated lockfile and npm cache as image artifacts, but a
  rebuild can resolve different transitive content. Other repositories need
  `scripts/prepare_repo.py` first.
- `scripts/prepare_repo.py` supports public GitHub repositories with a
  `package.json`, npm-compatible registry dependencies, and either an existing
  `package-lock.json` or enough npm metadata to generate one. Private
  repositories, pnpm/yarn-only repositories, Git dependencies, and
  npm-shrinkwrap-only repositories fail explicitly. Preparation requires Git,
  Docker, the `localhost/repoquarantine-sandbox:v1` base image, and network
  access to GitHub and the npm registry. Its generated runbook omits a service;
  a service command and health check need repository-specific review.
- Preparing another repository does not record or imply an OpenShell run. Its
  generated lockfile and cache make the subsequent offline install possible,
  but do not make dependency resolution reproducible across separate image
  rebuilds or prove that `npm test` works. The prover, Scout and Verifier must
  still run and supply evidence for a RunReceipt.
- The prover-compatible npm rules omit `allow_encoded_slash`; the pinned Express
  runbook therefore requires its read-only image cache and `--offline` instead
  of scoped registry URLs. Generic network access, an online fallback, or a
  skipped proof is not an alternative.
- `scripts/build_receipt.py` attributes a denied event to the repository when it
  falls between the end of the checkout and the end of the run. It trusts the
  host's OpenShell log and clock. It lists what OpenShell denied and logged;
  denied file reads are not part of that list. Without a collector there is no
  receiving-side confirmation, only OpenShell's own decision.
- `research/` is a DNS-only pre-screen in plain Docker. It is not OpenShell
  evidence and produces no receipt.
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
