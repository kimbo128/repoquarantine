# Limitations

- This is a **Node.js vertical slice** and an offline-independent implementation.
- No OpenShell/OpenClaw live integration has been run. Policy syntax, identity
  mappings, executable paths, and enforcement behavior remain unverified in the
  eventual image.
- The runner provides functional replay, **not hermetic builds**. npm installation
  can resolve mutable dependency content unless the future runbook and image add
  stronger lockfile and network controls.
- Harmless fixture behavior says nothing about whether arbitrary repository code
  is harmless. The runner must not be treated as a sandbox by itself.
- This is **not complete DLP**. Allowed requests can carry data, and method/path
  rules do not inspect or classify payloads. Deny logs are not proof that every
  possible channel is closed.
- The local demo proves collector delivery and useful app/test completion only.
  It is not proof of OpenShell audit or enforcement behavior.
- Fresh directory and unique execution IDs are local evidence fields, not remote
  attestation of two independent machines or sandbox images.
- Log bounds bound retained stdout/stderr, not disk usage by target commands.
- OCSF compatibility is planned best-effort mapping only.
