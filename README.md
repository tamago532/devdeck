# devdeck

**English** | [日本語](README.ja.md) | [简体中文](README.zh-CN.md)

Browser tabs for AI coding CLIs (Claude Code, Codex, Antigravity CLI, opencode) running on your own Linux server.
Open a project from your phone or PC, talk to the AI, close the tab: the AI keeps working on the server, and
your phone gets a notification when it finishes or needs you.

devdeck runs the real CLIs in tmux and shows their terminals in the browser. It never parses what they print,
so their updates don't break it.

## What you get

- **Projects as tabs**: create, open, stop and delete projects; one project = one tab = one AI.
  Works on a phone (input box, special keys, swipe to scroll) and on a PC (several tabs, Ctrl+V images).
- **Four AI tools**: Claude Code, Codex, Antigravity CLI and opencode, installed for you and sharing the same rules
  (`~/.agents/AGENTS.md`), skills and MCP servers (Context7, Playwright, basic-memory).
- **Images and text**: attach screenshots to the AI; view the screen as plain text to copy it or open URLs.
- **GitHub backup**: each project gets a private repository and every commit is pushed automatically.
- **Deploy**: ask the AI to "deploy this" and the app runs on your server as its own Tailscale machine
  (`https://<app>.<tailnet>.ts.net`). Public internet access (Funnel) only after you approve it.
- **Long-term memory**: `~/knowledge`, Markdown notes (Obsidian format) that every AI reads and writes,
  so new projects learn from old ones.
- **Your own models**: opencode can use DeepSeek, OpenAI, OpenRouter, Ollama on your PC, Google Colab or any
  OpenAI-compatible server. API keys are set in the admin page and stay out of devbox.
- **Notifications**: ntfy and/or Discord, set up in the admin page.
- **Languages**: English, 日本語, 简体中文.

## How it is kept safe

devdeck gives AIs a shell with "skip permissions" turned on, so it is built around containment:

- **Only reachable over your tailnet** ([Tailscale](https://tailscale.com)). No port is opened on your server
  or your router. On top of the Tailscale login, only devices you allow can open it.
- **The AIs run in a container (devbox)** that can reach the internet but **not your home network, the server,
  other containers or other tailnet machines** (`host/firewall.sh`). It has no Docker access.
- **Deploying goes through a separate service** that writes the Docker setup itself: a project can't ask for
  privileged mode, host folders or Docker access. Apps and image builds get the same internet-only network.
- **Secrets stay out of reach of the AIs**: your Tailscale key, notification URLs, opencode's API keys and app
  secrets are kept outside devbox.

Still, treat it like giving someone a shell on a sandboxed machine: the AIs can use whatever accounts you log
in to inside devbox (GitHub, the AI services) and anything on the internet.

## Requirements

- A 64-bit Linux server (x86_64; arm64 untested) that stays on, with **Docker Engine** and the
  **Compose plugin** (`docker compose`). 4 GB RAM minimum, 8 GB+ recommended; ~20 GB free disk.
- **iptables** on the host (Ubuntu, Debian, Fedora... all have it) and sudo for the one-time firewall install.
- A **Tailscale** account (the free plan is fine) and Tailscale on the devices you'll use devdeck from.
  The server itself doesn't need Tailscale installed.
- Accounts for the AI tools you want: Claude (Pro/Max or API), ChatGPT (for Codex), Google (Antigravity), and for
  opencode an API key (DeepSeek, OpenAI, OpenRouter...) or a model server of your own.
- A **GitHub** account: every project is backed up to a private repository, so devdeck needs `gh auth login`.
- Optional: ntfy or Discord (notifications).

## Install

### 1. Prepare Tailscale

In the [Tailscale admin console](https://login.tailscale.com/admin):

1. **DNS**: make sure **MagicDNS** and **HTTPS Certificates** are enabled.
2. **Settings → Keys → Generate auth key**: turn on **Reusable**. devdeck, its admin page and each app you
   deploy join your tailnet with this key.
   - Auth keys expire (90 days at most). When yours does, deploying new apps fails until you put a new key
     in `.env` and run `./devdeck.sh up`. Running machines are not affected.
   - Optional: give the key a tag (e.g. `tag:devdeck`, which you first define under `tagOwners` in the access
     controls). Tagged machines don't have to log in again every 180 days. If you use a tag and want public
     apps, also give that tag the `funnel` attribute in `nodeAttrs`.

### 2. Get devdeck and run setup

```sh
git clone https://github.com/tamago532/devdeck.git
cd devdeck
./devdeck.sh setup
```

`setup` creates `.env`, asks for the auth key (the input is hidden) and creates the `data/` and `config/`
folders. Run it as your normal user (who must be in the `docker` group), not as root.

### 3. Install the firewall

```sh
sudo ./host/firewall.sh install
```

This installs a small systemd service that keeps devdeck's containers on the internet only. Read the script
first if you like; `sudo ./host/firewall.sh remove` takes it out again.

### 4. Start

```sh
./devdeck.sh up
```

The first start builds the images and then installs the AI tools inside devbox, which takes a few minutes.
`./devdeck.sh status` shows the progress and the URLs.

### 5. Allow your devices

Open `https://devdeck.<your-tailnet>.ts.net` on your phone or PC. The first time, the page says the device is
not allowed yet and shows a command like:

```sh
./devdeck.sh allow 100.101.102.103 my-phone
```

Run it on the server and reload the page. Later you can allow more devices with one click in the admin page
(`https://devdeck-admin.<your-tailnet>.ts.net`).

### 6. Log in to the AI tools and GitHub

In devdeck, open **Home terminal** (a plain shell in devbox) and run what you need:

```sh
claude                   # Claude Code: follow the login link
codex login --device-auth  # Codex: log in with a code (the browser flow can't reach a server)
agy                      # Antigravity CLI
gh auth login            # GitHub (required): projects can be created after this
mcp-keys                 # optional: Tavily web search / Snyk keys for the AIs (input hidden)
```

Then create your first project on the home page. The AI starts in plan mode: it asks what you want to build and
proposes a plan before it writes anything.

### 7. Notifications (optional)

In the admin page, set an **ntfy** topic URL (e.g. `https://ntfy.sh/<a-long-random-name>`, then subscribe to
the same topic in the ntfy app) and/or a **Discord webhook** (channel settings → Integrations → Webhooks), and
press **Send a test**. The AIs notify you when they finish or wait for input; deploys, approvals and builds
are notified too. Tapping a notification opens that project.

### 8. opencode with your own models (optional)

[opencode](https://opencode.ai) is a fourth AI tool that can use models you choose: an API such as DeepSeek,
OpenAI or OpenRouter, or a model running on your own hardware (Ollama, llama.cpp, LM Studio...).

> **Not tested yet.** This part of the public kit was written but has not been run as a whole: the admin page
> section, the relay in the deployer, `opencode-setup`, the model picker and the Colab notebook. In particular,
> **a model running on the devdeck server itself** (Ollama on the server's GPU, through
> `host.docker.internal`) and the **OpenAI and OpenRouter** presets have never been tried. The same design works
> in the author's own setup with DeepSeek, Ollama on another PC and Colab. Please open an issue if something fails.

1. In the admin page, **AI for opencode → Add a connection**: pick a kind, enter the API key (hidden), save.
   The page tests the connection right away. Keys are stored in `config/ai.json` on the server and never enter
   devbox: opencode talks to the deployer (`$DEPLOYER_URL/ai/<name>/v1`), which adds the key and forwards the
   request.
2. On the home page, choose **opencode**. A **Model** list appears with the models of every connection; pick
   one and create the project. Inside opencode, `/models` switches models later.

**Ollama on a PC of yours**

- On that PC, set the environment variables `OLLAMA_HOST=0.0.0.0` (listen on the network, not only on the PC)
  and `OLLAMA_CONTEXT_LENGTH=32768` or more (opencode's first prompt alone is about 18,000 tokens; Ollama's
  default is too small), then restart Ollama. On Windows, allow `ollama.exe` in the firewall for private networks.
- The URL is `http://<pc>.<your-tailnet>.ts.net:11434` if the PC is on your tailnet, or `http://<lan-ip>:11434`.
  Enter the same context size in the admin page.
- Your tailnet policy must let the **devdeck-admin** machine reach that PC (the default policy allows everything;
  with your own rules, allow it to port 11434).
- devdeck's firewall keeps devbox off your network, but the deployer (which has no AI running in it) may reach
  it; that is how the relay gets there.

**A model on the devdeck server itself**: run Ollama (or another server) on the host so that it listens on the
Docker bridge (e.g. `OLLAMA_HOST=0.0.0.0`; don't open that port to the internet), and use
`http://host.docker.internal:11434`. Untested, see above.

**Google Colab** (a Colab GPU instead of your own; the L4 it needs requires a paid plan or compute units): [`colab/inkling2mini_colab.ipynb`](colab/inkling2mini_colab.ipynb)
runs Inkling 2 Mini with llama.cpp on an L4 GPU and joins your tailnet as `colab-inkling`.

1. In the Tailscale access controls, add `"tag:colab": ["autogroup:admin"]` to `tagOwners`. If your policy lets
   every device reach every other one, restrict it so `tag:colab` can't start connections (it only has to be
   reached).
2. Generate an auth key that is **Reusable** and **Ephemeral** with the tag `tag:colab`. In Colab, add it as the
   secret `TS_AUTHKEY` (key icon on the left) and give the notebook access.
3. In the admin page, add a connection of kind **Other (OpenAI-compatible)**, name `colab`, URL
   `http://colab-inkling.<your-tailnet>.ts.net:8088`, context `131072`.
4. Each time: open the notebook in Colab, choose an **L4** runtime, run the cells up to 4.5 and allow Drive access (the first run
   takes 10–20 minutes and keeps the build and the model, about 18 GB, in your Drive; later runs take a few minutes), then pick `colab/inkling-2-mini` in devdeck. Run cell 7 and delete the runtime when done.

Colab disconnects runtimes that sit idle or run too long (how long depends on your plan), and an L4 uses compute
units while it is on. opencode just shows connection errors then: start the notebook again (a few minutes, thanks
to the Drive copies) and continue the session. For long unattended work, use a model that doesn't disconnect
(an API, or Ollama on your PC); `/models` in opencode switches in the middle of a session.

## Everyday use

| | |
|---|---|
| New project | Home page → name, AI (opencode: also the model) → **Create and open** |
| Talk to the AI | type in the terminal (PC) or the input box (phone) |
| Attach an image | **Image** button, Ctrl+V or drag and drop (PC) |
| Copy text / open a URL | **Text** shows the screen as plain text |
| Run an app | ask the AI to deploy it; check **Deployed** for its URL, stop/start/delete it there |
| Make an app public | the AI sets `funnel: true`; you approve it in the admin page |
| Builds (apk, exe...) | the AI runs `publish-build`; files appear in `data/builds/<project>/` on the server |
| Preview a dev server | `http://devdeck:<port>` from a device on your tailnet |

`~/knowledge` (in devbox, `data/home/knowledge` on the server) holds the shared notes. You can sync it to
Obsidian on your PC or phone with Syncthing if you like. Edit `~/.agents/AGENTS.md` to tell the AIs about
yourself and your rules; add Agent Skills to `~/.agents/skills/`.

## Commands

```text
./devdeck.sh setup              create .env and folders
./devdeck.sh up                 build and start
./devdeck.sh down               stop (deployed apps keep running)
./devdeck.sh status             containers, setup progress, URLs
./devdeck.sh allow <ip> [name]  allow a device         ./devdeck.sh disallow <ip>
./devdeck.sh devices            list allowed devices
./devdeck.sh logs [service]     follow logs (devbox, deployer, devdeck-ts, admin-ts)
./devdeck.sh shell              shell in devbox
./devdeck.sh update             git pull, rebuild, restart
./devdeck.sh upgrade-ai         reinstall the newest AI CLIs
```

## Files on the server

```text
.env                 settings and your Tailscale key (keep it private)
config/notify.json   notification settings (written by the admin page)
config/ai.json       opencode's AI connections and their API keys (written by the admin page)
config/devbox/allowed-devices
data/home/           devbox's home folder: projects, knowledge, AI logins and settings
data/apps/<app>/     generated stacks of deployed apps, their data/ and secrets.env
data/builds/         files sent with publish-build
data/ts/             Tailscale state of the devdeck and admin machines
```

Back up `data/` (at least `data/home/knowledge`, `data/apps/*/data` and your projects' unpushed work).

## Troubleshooting

- **The page doesn't open**: is your device on the tailnet? `./devdeck.sh logs devdeck-ts` shows whether the
  machine logged in. Check that MagicDNS and HTTPS certificates are on.
- **"This device is not allowed yet"**: run the command shown on the page on the server.
- **An AI tool is missing**: the home page shows the setup progress; `./devdeck.sh logs devbox` shows errors.
  Run `./devdeck.sh upgrade-ai` to try again.
- **Deploy fails with an auth error**: the auth key in `.env` has probably expired. Create a new one, put it
  in `.env` and run `./devdeck.sh up`.
- **Networks clash with your LAN**: change the subnets in `.env`, then `sudo ./host/firewall.sh install` and
  `./devdeck.sh up` again.
- **opencode shows no models**: add a connection in the admin page and press **Test** there. For Ollama, check
  `OLLAMA_HOST` and the firewall on that PC. Then choose opencode again on the home page (the list is refreshed).
- **opencode stops with "Response still truncated" or a context error**: the context size in the admin page is
  bigger than what the model server really uses. Set both to the same value, then start a new session.
- **After removing an app**, delete its machine in the Tailscale admin console if you no longer need it.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE). xterm.js (bundled in `devbox/app/static/vendor/`) is MIT-licensed.

devdeck is not affiliated with Anthropic, OpenAI, Google or Tailscale.
