# syntax=docker/dockerfile:1
#
# TrumanBox image: one container, many boxes. Builds for linux/amd64 and linux/arm64.
#
#   docker build -f docker/Dockerfile -t trumanbox .
#   docker run ... --security-opt seccomp=docker/seccomp.json ...       # turns Chromium's sandbox on
#   docker build -f docker/Dockerfile --target test -t trumanbox:test .   # adds an RDP client for tests
#
ARG DEBIAN_RELEASE=trixie

FROM node:22-${DEBIAN_RELEASE}-slim AS node

FROM debian:${DEBIAN_RELEASE}-slim AS base
ARG NOVNC_VERSION=1.6.0
ARG NOVNC_SHA256=5066103959ef4e9b10f37e5a148627360dd8414e4cf8a7db92bdbd022e728aaa

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/opt/trumanbox \
    TRUMANBOX_DATA=/data \
    TRUMANBOX_NOVNC_DIR=/opt/novnc \
    TRUMANBOX_PLAYWRIGHT_MCP=/opt/trumanbox/node_modules/@playwright/mcp/cli.js

# Screen (Xvnc), RDP bridge (xrdp + libvnc.so, no sesman session and no xorgxrdp), input (xdotool, xclip)
# and capture tools (xwd from x11-apps, netpbm to turn it into a PNG).
# The browser is Debian's own Chromium (amd64 and arm64, security updates through apt): an ordinary
# browser, not the "Chrome for Testing" build that Playwright downloads. Fonts cover Latin, CJK and emoji.
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl tini openssl procps passwd util-linux \
        python3 python3-aiohttp \
        tigervnc-standalone-server xrdp \
        xdotool xclip x11-apps x11-utils netpbm \
        libegl1 libegl-mesa0 libgles2 \
        chromium fonts-liberation fonts-noto-color-emoji fonts-wqy-zenhei fonts-freefont-ttf \
    && rm -rf /var/lib/apt/lists/* \
    && chromium --version \
    # Keys generated at package install time would be the same for everyone who pulls the image.
    # trumanboxd creates fresh ones on first start (see runtime.ensure_host()).
    && rm -f /etc/xrdp/rsakeys.ini /etc/xrdp/key.pem /etc/xrdp/cert.pem

# Node 22 (same binary the official image ships, for the build platform's architecture).
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

# Pinned @playwright/mcp. It drives the box's Chromium over CDP (--cdp-endpoint), so Playwright's own
# browser download is not needed.
WORKDIR /opt/trumanbox
COPY package.json package-lock.json ./
RUN PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm ci --omit=dev --no-audit --no-fund \
    && rm -rf /root/.npm /tmp/*

# noVNC, vendored at a fixed version and checked against a known hash. Only the client library is kept.
RUN curl -fsSL -o /tmp/novnc.tgz "https://github.com/novnc/noVNC/archive/refs/tags/v${NOVNC_VERSION}.tar.gz" \
    && echo "${NOVNC_SHA256}  /tmp/novnc.tgz" | sha256sum -c - \
    && mkdir -p /opt/novnc \
    && tar -xzf /tmp/novnc.tgz -C /opt/novnc --strip-components=1 \
        "noVNC-${NOVNC_VERSION}/core" "noVNC-${NOVNC_VERSION}/vendor" "noVNC-${NOVNC_VERSION}/LICENSE.txt" \
    && echo "${NOVNC_VERSION}" > /opt/novnc/VERSION \
    && rm /tmp/novnc.tgz

COPY pyproject.toml ./
COPY trumanbox ./trumanbox
COPY docker/entrypoint.sh /usr/local/bin/trumanbox-entrypoint
RUN chmod 755 /usr/local/bin/trumanbox-entrypoint \
    && printf '#!/bin/sh\nexec python3 -m trumanbox.daemon "$@"\n' > /usr/local/bin/trumanboxd \
    && printf '#!/bin/sh\nexec python3 -m trumanbox.cli "$@"\n' > /usr/local/bin/trumanbox \
    && chmod 755 /usr/local/bin/trumanboxd /usr/local/bin/trumanbox

# Inside the container the daemon and xrdp listen on all interfaces so `docker -p` can reach them.
# What the outside world sees is decided by the publish address: keep it 127.0.0.1 (see compose.yaml).
ENV TRUMANBOX_BIND=0.0.0.0
VOLUME /data
EXPOSE 6900 3390-3399
# The official MCP registry checks this label to know the image belongs to the server named in server.json.
LABEL io.modelcontextprotocol.server.name="io.github.NicolasCarrasco/trumanbox"
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD curl -fsS http://127.0.0.1:6900/api/health || exit 1
ENTRYPOINT ["tini", "--", "trumanbox-entrypoint"]

# Test image: the real thing plus an RDP client, to prove that RDP lands on the box's screen.
FROM base AS test
RUN apt-get update && apt-get install -y --no-install-recommends freerdp3-x11 \
    && rm -rf /var/lib/apt/lists/*

# Default target.
FROM base AS runtime
