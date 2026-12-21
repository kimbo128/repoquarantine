# Agent image

Build and tag from the repository root:

```sh
docker build -t localhost/repoquarantine-sandbox:e577f8b image/
```

The image uses the existing non-root `node` account (UID/GID 1000). OpenClaw's
Python filesystem bridge can use `/usr/bin/python3`; workspaces are
`/sandbox/workspace` and `/sandbox/agent`.

The full Node base avoids unpinned apt package installation in this Dockerfile.
Builders on another revision must use their exact
`localhost/repoquarantine-sandbox:SHORTSHA` tag and set the preflight `IMAGE`
override accordingly; the agent config's `from` must always name this custom
image, never `openclaw`.

`scripts/preflight_openshell.sh` must verify these policy-relevant executable
paths in the built image before live use:

- `/usr/local/bin/node`
- `/usr/bin/python3`
- `/usr/bin/git`
- `/usr/lib/git-core/git-remote-https`
- `/usr/lib/git-core/git-remote-http`
- `/usr/bin/curl`

The preflight also checks `/bin/sh`, `sleep`, GNU `stat -c`, `readlink -f`,
`find`, `mkdir`, `mv`, `rm`, `rmdir`, `node`, and `npm`, then proves both remote
workspace mounts are writable as the unprivileged user.

No image build or path verification has been run in this offline task.
