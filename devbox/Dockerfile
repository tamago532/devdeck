# devdeck - SPDX-License-Identifier: GPL-3.0-or-later
# The sandbox the AI CLIs run in. No docker.sock, no published ports: reachable only through its Tailscale sidecar.
# The CLIs themselves are installed into the persisted home at first start (devdeck-install), so they can
# update themselves and survive image rebuilds.
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8
# devdeck's tools and what devdeck-install puts in the home folder, for every shell (login or not)
ENV PATH=/opt/devdeck/bin:/home/dev/.local/bin:/home/dev/.npm-global/bin:/home/dev/.local/share/mise/shims:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin     NPM_CONFIG_PREFIX=/home/dev/.npm-global

RUN apt-get update && apt-get install -y --no-install-recommends \
      sudo ca-certificates curl wget git tmux less vim nano \
      build-essential pkg-config python3 python3-venv python3-pip \
      ripgrep fd-find jq zstd unzip zip xz-utils tzdata locales bash-completion \
      iproute2 iputils-ping dnsutils htop procps file \
    && rm -rf /var/lib/apt/lists/*

# GitHub CLI (official apt repository)
RUN mkdir -p -m 755 /etc/apt/keyrings \
    && curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg -o /etc/apt/keyrings/githubcli-archive-keyring.gpg \
    && chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" > /etc/apt/sources.list.d/github-cli.list \
    && apt-get update && apt-get install -y --no-install-recommends gh \
    && rm -rf /var/lib/apt/lists/*

# Libraries headless Chromium needs (Playwright MCP), plus CJK and emoji fonts for screenshots.
# The browser itself is downloaded into the persisted home (~/.cache/ms-playwright).
RUN apt-get update && apt-get install -y --no-install-recommends \
      libasound2t64 libatk-bridge2.0-0t64 libatk1.0-0t64 libatspi2.0-0t64 libcairo2 libcups2t64 \
      libdbus-1-3 libdrm2 libgbm1 libglib2.0-0t64 libnspr4 libnss3 libpango-1.0-0 libx11-6 libxcb1 \
      libxcomposite1 libxdamage1 libxext6 libxfixes3 libxkbcommon0 libxrandr2 libxshmfence1 \
      fonts-liberation fonts-noto-cjk fonts-noto-color-emoji \
    && rm -rf /var/lib/apt/lists/*

# Same UID/GID as the host user who runs devdeck, so files under data/home stay theirs
ARG UID=1000
ARG GID=1000
RUN userdel -r ubuntu 2>/dev/null || true \
    && groupadd -o -g "$GID" dev && useradd -m -o -u "$UID" -g "$GID" -s /bin/bash dev \
    && echo 'dev ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/dev && chmod 440 /etc/sudoers.d/dev

COPY app/requirements.txt /opt/devdeck/app/requirements.txt
RUN python3 -m venv /opt/devdeck/venv \
    && /opt/devdeck/venv/bin/pip install --no-cache-dir -r /opt/devdeck/app/requirements.txt

COPY app /opt/devdeck/app
COPY bin /opt/devdeck/bin
COPY skel /opt/devdeck/skel
COPY bashrc.sh /opt/devdeck/bashrc.sh
COPY entrypoint.sh /entrypoint.sh
RUN chmod 755 /entrypoint.sh /opt/devdeck/bin/*

ENTRYPOINT ["/entrypoint.sh"]
