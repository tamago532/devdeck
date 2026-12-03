# devdeck - SPDX-License-Identifier: GPL-3.0-or-later
# The docker CLI image ships the compose and buildx plugins the deployer drives.
FROM docker:29-cli
RUN apk add --no-cache python3 py3-yaml
COPY server.py /app/server.py
COPY admin /app/admin
CMD ["python3", "-u", "/app/server.py"]
