FROM node:24-bookworm

# The full Node base supplies Python, Git, curl, CA certificates, GNU coreutils,
# and findutils without introducing unpinned apt package resolutions here.
RUN mkdir -p /sandbox/workspace /sandbox/agent /sandbox/scratch \
    && chown -R node:node /sandbox

# The base image's node account is UID/GID 1000 and has no root privileges.
USER node
WORKDIR /sandbox/workspace
ENV PYTHONUNBUFFERED=1
