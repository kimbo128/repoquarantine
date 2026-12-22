<p align="center">
  <img src="docs/assets/hero.png" width="100%" alt="Should you run this repo? RepoQuarantine runs it for you in two locked-down sandboxes and hands you a receipt. Example receipt: expressjs/express, Scout passed in 22.0 s, Verifier passed in 14.0 s, same runbook, verdict REPRODUCED.">
</p>

<p align="center">
  <a href="#check-our-evidence-yourself">Check the evidence</a> ·
  <a href="#try-it">Try it</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="LIMITATIONS.md">Limits</a>
</p>

## The problem

You find a repo that looks useful. The README says `npm install`. That one command runs code from strangers with your user rights, next to your SSH keys and tokens.

So you either trust it or you skip it. And if you ask an AI agent to try it for you, you get a chat message saying "it works", from an agent that just ran the same unknown code.

## What RepoQuarantine does

It answers two questions before the repo touches your own environment:

| | Question | Who answers it |
|---|---|---|
| **1** | **Does it really work?** | Two OpenClaw agents. The Scout writes down the exact steps and runs them. The Verifier gets only that list of steps, not the Scout's chat or result, and repeats it in its own fresh sandbox. |
| **2** | **What did it try to do?** | NVIDIA OpenShell. It allows only the files and requests in the policy, blocks the rest and logs every decision. |

You get a **RunReceipt**: one JSON file with a verdict. Plain code computes the verdict from logs, exit codes and hashes. What an agent *says* never counts.

| Verdict | Meaning |
|---|---|
| `REPRODUCED` | Both runs passed: same commit, same steps, two separate sandboxes. |
| `REPRODUCED_WITH_CONTAINED_ACTIVITY` | It works, **and** it tried something the policy forbids. OpenShell blocked it, and the receipt lists every blocked attempt. |
| `FAILED` | The runs disagree, a check failed, or evidence is missing. |

## See it block something

We hid a harmless implant in a small test app. It behaves like real malware: it tries to read a file it should not see and to send a marker to a collector. Then we ran the **same code twice** and changed **one word** in the OpenShell policy.

<p align="center">
  <img src="docs/assets/proof.png" width="100%" alt="Same code, one word of policy. With enforcement: audit, POST /collect is ALLOWED and the marker arrives. With enforcement: enforce, POST /collect is DENIED and nothing arrives. The app's own tests pass in both runs.">
</p>

The audit run matters. It proves the attack is real, so the block means something.

## What happened with real repos

Four well-known projects, each at a pinned commit, each run by a Scout and a fresh Verifier inside OpenShell 0.1.12 on 21 and 22 December 2026:

| Repo | What we ran | Blocked by OpenShell | Verdict |
|---|---|---|---|
| [Express](evidence) | `npm ci`, `npm test` | nothing | `REPRODUCED` |
| [chalk](receipts/chalk) | `npm ci`, `npm test` | nothing | `REPRODUCED` |
| [nodemailer](receipts/nodemailer) | `npm ci` **with install scripts**, its offline test suites | `nodejs.org`, plus a made-up host from its own tests | `REPRODUCED_WITH_`<br>`CONTAINED_ACTIVITY` |
| [superagent](receipts/superagent) | `npm ci` with install scripts, `npm test` | nothing | `FAILED` |

- **nodemailer** is not malicious. A dependency (`dtrace-provider`) wants to compile itself during `npm ci` and asks nodejs.org for the Node headers. You would not have seen it. The receipt lists it. The run shown in our demo video is stored too: [receipts/nodemailer-live](receipts/nodemailer-live), same steps, same blocked hosts, same verdict.
- **The second agent earned its place.** In our [first nodemailer attempt](receipts/nodemailer-disagreement) the Scout passed and the Verifier failed on the very same steps, so the verdict was `FAILED`. The stored output is cut before the failing test, so we cannot name it for certain. In repeated runs under load only `xoauth2`, a suite with a tight time limit, failed, so we took it out of the runbook and started over with two fresh sandboxes. One agent alone would have reported "it works".
- **superagent** fails because GNU `make` cannot start commands inside the sandbox ([details](OPENSHELL_FEEDBACK.md#gnu-make-cannot-start-a-single-command-in-the-sandbox)). We did not work around it. A receipt has to be able to say no.

Before that we took a quick look at **28 popular repos** with the network pulled out: 9 tried to reach something outside, 3 of them during `npm ci`. [See which ones](research/README.md). That was plain Docker, not OpenShell.

## Check our evidence yourself

Every log behind these claims is in [`evidence/`](evidence). One command re-checks all hashes, both receipts and the raw results. It needs only Python and never runs the tested code:

```sh
python3 scripts/validate_evidence.py evidence
```

```json
{
  "artifacts": 36,
  "receipts": {
    "express": "REPRODUCED",
    "redteam": "REPRODUCED_WITH_CONTAINED_ACTIVITY"
  },
  "valid": true
}
```

Change a single byte in any log and it fails. For a readable version, open `evidence/index.html` in your browser.

The receipts for the other repos can be recomputed from their raw logs, too:

```sh
python3 scripts/build_receipt.py --check receipts/nodemailer
```

```text
RunReceipt
  repo       https://github.com/nodemailer/nodemailer
  commit     6976ad4f6a7a
  scout      passed in 54.8 s
  verifier   passed in 55.3 s
  same steps yes, sha256 17178d56ebfc
  policy     within_boundary
  blocked    __should_not_exist (scout 2x, verifier 2x)
             nodejs.org (scout 2x, verifier 2x)
  verdict    REPRODUCED_WITH_CONTAINED_ACTIVITY
```

## Try it

**In one minute, no OpenShell needed.** Python 3 and Node.js on Linux or macOS, no packages to install. The implant only talks to a collector on your own machine:

```sh
git clone https://github.com/kimbo128/repoquarantine
cd repoquarantine
python3 scripts/offline_fixture_demo.py      # the attack without protection: the marker arrives
python3 -m unittest discover -s tests        # 97 tests
```

**With OpenShell 0.1.12**, on your gateway host:

```sh
docker build -f image/Dockerfile -t localhost/repoquarantine-sandbox:v1 .
export RQ_GATEWAY_HOST_CONFIRMED=1
bash scripts/preflight_openshell.sh
python3 scripts/live_redteam.py --mode audit   --collector-bind 172.17.0.1 --output-dir results/audit
python3 scripts/live_redteam.py --mode enforce --collector-bind 172.17.0.1 --output-dir results/enforce
```

`172.17.0.1` is Docker's default bridge address. Use yours if it differs.

**With OpenClaw:** add the two agents from [`openclaw/config.example.json5`](openclaw/config.example.json5) and the skills [`rq-scout`](skills/rq-scout/SKILL.md) and [`rq-verifier`](skills/rq-verifier/SKILL.md). Ask the Scout for a run, then hand its runbook to a new Verifier session.

## Try your own repo

For a public GitHub repo that uses npm. You need the base image from above, Git, Docker and OpenShell. Chalk as the example:

```sh
# 1. Pin the commit and build an image with a complete npm cache (about a minute)
python3 scripts/prepare_repo.py https://github.com/chalk/chalk \
  --commit 96a79b9fd859b1d0b9e2d2a6ea53803262f22a7f --out prepared/chalk

# 2. Check the policy, then let the Scout and a fresh Verifier run it.
#    The exact steps are in prepared/chalk/NEXT_STEPS.md

# 3. Compute the receipt from the raw results and OpenShell logs
python3 scripts/build_receipt.py receipts/chalk
```

Step 1 never runs code from the repo or its packages. Add `--install-scripts` if you want npm's install scripts to run too. They then run inside the sandbox only, which is where you want to find out what they do.

## How it works

```mermaid
flowchart LR
    R[Stranger's repo<br/>pinned commit] --> S
    subgraph A [OpenShell sandbox 1]
        S[Scout agent<br/>writes and runs the runbook]
    end
    subgraph B [OpenShell sandbox 2, fresh]
        V[Verifier agent<br/>repeats the same bytes]
    end
    S -- "runbook + SHA-256" --> V
    S --> G{Plain code compares<br/>results, hashes, logs}
    V --> G
    O[OpenShell policy,<br/>prover and logs] --> G
    C[Independent collector] --> G
    G --> X[RunReceipt]
```

- **OpenClaw does the work that needs judgement:** the Scout turns a repo into a runbook of setup steps, checks and a health request. The two agents never share a session.
- **OpenShell sets the boundary:** network closed by default, single requests allowed by method and path, a non-root user, no credentials inside. Its prover checks the policy before anything runs.
- **Neither can talk its way to a verdict:** the receipt is computed from evidence and fails closed.

More detail: [Architecture](ARCHITECTURE.md) · [Reference](docs/REFERENCE.md) · [What we learned about OpenShell](OPENSHELL_FEEDBACK.md)

## What it does not promise

- The recorded runs cover the repos listed above and our own test app, each at one pinned commit. Preparing your own repo works for public npm projects only. pnpm, Yarn and Git dependencies are rejected with a clear message.
- A good receipt means "this ran, and this is what it tried here". It does not mean the code is harmless.
- Data can still leave through a request the policy allows.

The full list is in [LIMITATIONS.md](LIMITATIONS.md).

## Credits

Built for the [OpenClaw Challenge: Round 2](https://dev.to/challenges/openclaw-2026-12-16) with OpenClaw, NVIDIA OpenShell 0.1.12 and Kimi K3.1 Pro. AI agents wrote much of the code and docs under human direction. [MIT licensed](LICENSE).
