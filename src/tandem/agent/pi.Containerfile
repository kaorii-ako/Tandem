# Tandem's isolated pi harness: pi sees only the mounted sandbox copy. Built by `tandem harness setup pi`.
FROM docker.io/library/node:24-bookworm-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates git ripgrep \
 && rm -rf /var/lib/apt/lists/*
ARG PI_VERSION=latest
RUN npm install -g --ignore-scripts @earendil-works/pi-coding-agent@${PI_VERSION} && npm cache clean --force
ENV HOME=/tmp PI_OFFLINE=1 PI_TELEMETRY=0
WORKDIR /work
