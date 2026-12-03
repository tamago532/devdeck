# devdeck - SPDX-License-Identifier: GPL-3.0-or-later
# Sourced from ~/.bashrc (added by the entrypoint). Kept in the image so updates reach existing homes.
export PATH="/opt/devdeck/bin:$HOME/.local/bin:$HOME/.npm-global/bin:$PATH"
export NPM_CONFIG_PREFIX="$HOME/.npm-global"
[ -x "$HOME/.local/bin/mise" ] && eval "$("$HOME/.local/bin/mise" activate bash)"
[ -f "$HOME/.config/mcp/keys.env" ] && { set -a; . "$HOME/.config/mcp/keys.env"; set +a; }
