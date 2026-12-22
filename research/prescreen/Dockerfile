FROM node:24-bookworm
ARG REPO
COPY sink.py run.sh /
RUN mkdir /w && chown node /w
USER node
WORKDIR /w
RUN git clone -q --depth 1 https://github.com/$REPO r && cd r && (test -f package-lock.json || npm install --package-lock-only --ignore-scripts --no-audit --no-fund) && npm ci --ignore-scripts --no-audit --no-fund --cache /w/c
USER root
