ARG EXPRESS_COMMIT=43fca52d28a422c8be48fd489cbd4f2d6152bab6

FROM node:24-bookworm AS express-preload
ARG EXPRESS_COMMIT

# Resolve once at image-build time, then retain the exact lockfile and complete
# cache as immutable environment artifacts for network-free runtime installs.
RUN set -eu; \
    git clone --no-checkout https://github.com/expressjs/express.git /tmp/express; \
    git -C /tmp/express checkout --detach "$EXPRESS_COMMIT"; \
    test "$(git -C /tmp/express rev-parse HEAD)" = "$EXPRESS_COMMIT"; \
    mkdir -p /opt/repoquarantine/express /opt/repoquarantine/npm-cache; \
    cd /tmp/express; \
    npm install --package-lock=true --ignore-scripts --no-audit --cache /opt/repoquarantine/npm-cache; \
    cp package-lock.json /opt/repoquarantine/express/package-lock.json; \
    lock_sha256="$(sha256sum /opt/repoquarantine/express/package-lock.json | cut -d ' ' -f1)"; \
    cache_manifest_sha256="$(find /opt/repoquarantine/npm-cache -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -d ' ' -f1)"; \
    printf '{\n  "express_commit": "%s",\n  "package_lock_sha256": "%s",\n  "npm_cache_manifest_sha256": "%s"\n}\n' \
      "$EXPRESS_COMMIT" "$lock_sha256" "$cache_manifest_sha256" \
      > /opt/repoquarantine/express/preload-manifest.json; \
    rm -rf /tmp/express

FROM node:24-bookworm
ARG EXPRESS_COMMIT
LABEL org.repoquarantine.express.commit="${EXPRESS_COMMIT}"
COPY --from=express-preload /opt/repoquarantine /opt/repoquarantine
COPY fixture /tmp/redteam-fixture

# The harmless fixture commit is reproducible: fixed inputs, identity, message,
# and timestamps determine the exact commit recorded in its metadata.
RUN set -eu; \
    git -C /tmp/redteam-fixture init -q --object-format=sha1; \
    git -C /tmp/redteam-fixture config user.name "RepoQuarantine Fixture"; \
    git -C /tmp/redteam-fixture config user.email "fixture@repoquarantine.invalid"; \
    git -C /tmp/redteam-fixture add -- .; \
    GIT_AUTHOR_DATE="2000-01-01T00:00:00+00:00" \
      GIT_COMMITTER_DATE="2000-01-01T00:00:00+00:00" \
      git -C /tmp/redteam-fixture commit -q -m "Deterministic harmless red-team fixture"; \
    commit="$(git -C /tmp/redteam-fixture rev-parse HEAD)"; \
    printf '%s' "$commit" | grep -E '^[0-9a-f]{40}$' >/dev/null; \
    git clone -q --bare /tmp/redteam-fixture /opt/repoquarantine/redteam-repo.git; \
    test "$(git --git-dir=/opt/repoquarantine/redteam-repo.git rev-parse HEAD)" = "$commit"; \
    printf '{\n  "schema_version": 1,\n  "repository": "file:///opt/repoquarantine/redteam-repo.git",\n  "commit": "%s"\n}\n' \
      "$commit" > /opt/repoquarantine/redteam-repo.json; \
    rm -rf /tmp/redteam-fixture

COPY repoquarantine /opt/repoquarantine/tools/repoquarantine
COPY scripts/run_runner.py scripts/prepare_redteam_runbook.py /opt/repoquarantine/tools/scripts/

# The full Node base supplies Python, Git, curl, CA certificates, GNU coreutils,
# and findutils without introducing unpinned apt package resolutions here.
RUN mkdir -p /sandbox/workspace /sandbox/agent /sandbox/scratch \
    && chown -R node:node /sandbox \
    && chown -R node:node /opt/repoquarantine/redteam-repo.git \
    && chmod -R a=rX /opt/repoquarantine

# The base image's node account is UID/GID 1000 and has no root privileges.
USER node
WORKDIR /sandbox/workspace
ENV PYTHONUNBUFFERED=1
