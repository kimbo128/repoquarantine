# What we learned about OpenShell

Field notes from building RepoQuarantine on OpenShell 0.1.12 in December 2026.

## What worked well

The combination of default-deny egress, binary-scoped rules, and REST method/path enforcement made the boundary concrete. I could allow exactly the Git smart-HTTP operations needed to clone one Express repository and, in a separate experiment, allow one legitimate collector GET while denying an implant POST. Landlock `hard_requirement` and non-root execution made the filesystem boundary explicit. OCSF logs and structured denial responses were essential: the final RunReceipt uses actual OpenShell decisions plus independent receiving-collector evidence, not an agent's claim. The policy prover was also valuable as a fail-closed gate; `within_boundary` became part of the reproducibility verdict.

## Where we hit friction, and what would help

OpenShell 0.1.13 lacked the local Docker/Podman compute drivers needed for this setup, so I pinned 0.1.12. In 0.1.12, the prover could not model `allow_encoded_slash`, which real npm installation needs for scoped package URLs. Removing that option made the policy provable but broke installation; I solved it with a pinned Express lockfile and a complete read-only npm cache in the image, then required `npm ci --offline`. It would be useful for the prover to model encoded-slash controls so this workaround is unnecessary.

The default `openshell logs` view returned only 200 lines and could have omitted the critical denial, so evidence collection uses `-n 100000`. A structured JSONL option or a documented stable cursor for post-run evidence would help. OpenShell injects supervisor CA trust variables, but my deliberately sanitized runner initially stripped them, causing Git certificate failures. I fixed this by forwarding only six named, validated non-secret paths under `/run/openshell-supervisor-ca/`; clearer integration guidance for sanitized subprocess environments would help. Finally, local file-backed fixture repositories triggered Git's dubious-ownership protection because the image-owned bare repository was root-owned while the runner used uid 1000. Non-root ownership in the image fixed it; an official image-authoring checklist covering CA trust, ownership, and log retention would have saved iterations.

### GNU make cannot start a single command in the sandbox

Running a real project (superagent, whose `npm test` calls `make`) showed the most surprising one. In our setup every `make` recipe fails:

```text
$ printf 'a:\n\t@echo ok\n' | make -f -
make: echo: Operation not permitted
make: *** [/tmp/GmwQ55Bo:2: a] Error 127
```

The same image without OpenShell prints `ok`. The cause can be reproduced in one line of Python: GNU make 4.3 starts its commands with `posix_spawn` and `POSIX_SPAWN_RESETIDS`, which sets the effective user ID to the value it already has. The sandbox refuses that call even though it changes nothing:

```text
os.posix_spawn("/bin/sh", ["sh", "-c", "true"], {}, resetids=False)   # works
os.posix_spawn("/bin/sh", ["sh", "-c", "true"], {}, resetids=True)    # Operation not permitted
os.seteuid(os.getuid())                                               # Operation not permitted
```

Many repositories build or test through `make`. Allowing `setresuid`/`setresgid` when the IDs do not change, or a documented workaround, would let them run unmodified. Until then such a repository gets the verdict `FAILED` from us, which is the honest answer: see [`receipts/superagent`](receipts/superagent).
