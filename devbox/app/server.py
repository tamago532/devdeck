#!/usr/bin/env python3
# devdeck - browser tabs for AI coding CLIs on your own server
# Copyright (C) 2026 tamago532
# SPDX-License-Identifier: GPL-3.0-or-later
"""devdeck web app: runs the real claude / codex / agy CLIs in tmux and shows those terminals in a browser.

It never parses what the CLIs print, so their updates can't break it. One project is one tmux session on a
private tmux server (`tmux -L deck`). `newproj` creates projects and starts the CLI; `rmproj` deletes them.

It listens on an abstract unix socket that only the Tailscale sidecar (same network namespace) can reach, so
`tailscale serve` is the only way in. It gives a shell, so every request must also come from a device listed in
the allowed-devices file, which the owner edits on the host (see guard).
"""
import asyncio
import fcntl
import json
import os
import pty
import re
import secrets
import shlex
import shutil
import signal
import socket
import struct
import termios
import time
from pathlib import Path

from aiohttp import ClientError, ClientSession, ClientTimeout, WSMsgType, web

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
HOME = Path.home()
PROJECTS = HOME / "projects"
DATA = HOME / ".local/share/devdeck"
STATE_FILE = DATA / "state.json"
SETUP_FILE = DATA / "setup.json"
BIN = Path(os.environ.get("DEVDECK_BIN", "/opt/devdeck/bin"))
NEWPROJ = str(BIN / "newproj")
RMPROJ = str(BIN / "rmproj")
DEPLOYER_URL = os.environ.get("DEPLOYER_URL", "")
DEPLOYER_TOKEN = os.environ.get("DEPLOYER_TOKEN", "")
ALLOWED_FILE = Path(os.environ.get("DEVDECK_ALLOWED", "/etc/devdeck/allowed-devices"))
HOSTNAME = os.environ.get("DEVDECK_HOSTNAME", "devdeck")
# The full name is <hostname>.<tailnet>.ts.net; the tailnet part is whatever tailscale serve forwards.
HOST_RE = re.compile(rf"^{re.escape(HOSTNAME)}\.[a-z0-9-]+\.ts\.net$")
# Outside the projects, so an attached image can't reach GitHub through a commit or an app through its image.
UPLOADS = DATA / "uploads"
UPLOAD_KEEP_DAYS = 30
MAX_UPLOAD = 25 * 1024 * 1024
OPEN_SOCKET = HOME / ".local/share/devdeck/open.sock"  # xdg-open in devbox hands links here; see open_link
MAX_OPEN_URL = 4096
SOCKET_NAME = "\0devdeck"  # abstract socket: shared with the Tailscale sidecar's network namespace only

TMUX = ["tmux", "-L", "deck", "-f", str(HERE / "tmux.conf"), "-u"]
AGENTS = ("claude", "codex", "agy", "opencode")  # agy = Antigravity CLI; opencode = models set in the admin page
MODEL_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._:/@-]+$")  # provider/model, as `opencode models` prints
opencode_models_cache = {"at": 0.0, "models": []}
LANGS = ("ja", "en", "zh")
HOME_TAB = "_home"  # a plain shell in ~ (for logins and settings); can't clash with a project name
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")  # same rule as newproj
APP_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$")  # same rule as the deployer
APP_ACTIONS = ("stop", "start", "remove")
RUNNING_WINDOW = 5  # seconds since the last output that still count as "running"
MOUSE_PREFIX = b"\x1b[<"
FOCUS_EVENTS = (b"\x1b[I", b"\x1b[O")
URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")
URL_LINE_RE = re.compile(r"[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")
MAX_URLS = 30
AGENT_PATH = [HOME / ".local/bin", HOME / ".npm-global/bin", HOME / ".local/share/mise/shims"]

session_lock = asyncio.Lock()
viewers = {}  # project -> its open terminal WebSockets
open_server = None


def load_json(path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def save_state():
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1))
    tmp.replace(STATE_FILE)


state = load_json(STATE_FILE, {})


def allowed_clients():
    # One tailnet address per line (# starts a comment); read each time so adding a device needs no restart.
    try:
        lines = ALLOWED_FILE.read_text().splitlines()
    except OSError:
        return set()
    return {line.split("#")[0].strip() for line in lines} - {""}


def session_name(name):
    return name.replace(".", "~")  # tmux turns "." into "_" in session names


def pane_target(name):
    return f"={session_name(name)}:"


async def tmux(*args, stdin=None):
    proc = await asyncio.create_subprocess_exec(
        *TMUX, *args,
        stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await proc.communicate(stdin)
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


async def list_panes():
    rc, out, _ = await tmux("list-panes", "-a", "-F", "#{session_name}\t#{pane_pid}\t#{window_activity}")
    panes = {}
    if rc == 0:
        for line in out.splitlines():
            sess, pid, activity = line.split("\t")
            panes[sess] = (int(pid), int(activity or 0))
    return panes


def cli_alive(pid):
    # The pane runs `newproj __run ...` until the CLI quits, then that process execs a plain shell.
    try:
        return b"__run" in Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False


def status_of(pane):
    if pane is None:
        return "stopped"
    pid, activity = pane
    if not cli_alive(pid):
        return "exited"
    return "running" if time.time() - activity < RUNNING_WINDOW else "waiting"


def project_dir(name):
    path = PROJECTS / name
    return path if NAME_RE.match(name) and path.is_dir() else None


def agent_installed(agent):
    return any((d / agent).is_file() and os.access(d / agent, os.X_OK) for d in AGENT_PATH) or bool(shutil.which(agent))


async def ensure_session(name, cols, rows):
    async with session_lock:
        sess = session_name(name)
        rc, _, _ = await tmux("has-session", "-t", f"={sess}")
        if rc == 0:
            return
        if name == HOME_TAB:
            cwd, command = HOME, "exec bash -l"
        else:
            info = state[name]
            mode = "open" if info.get("started") else "new"
            cwd = PROJECTS / name
            args = [NEWPROJ, "__run", info["agent"], mode, info.get("lang", "en")]
            if mode == "new" and info.get("model"):
                args.append(info["model"])
            command = shlex.join(args)
        rc, _, err = await tmux(
            "new-session", "-d", "-s", sess, "-c", str(cwd),
            "-x", str(cols), "-y", str(rows), "-e", "COLORTERM=truecolor", command,
        )
        if rc != 0:
            raise RuntimeError(err.strip())
        if name != HOME_TAB:
            state[name]["started"] = True
            save_state()


async def cancel_copy_mode(name):
    rc, out, _ = await tmux("display-message", "-p", "-t", pane_target(name), "#{pane_in_mode}")
    if rc == 0 and out.strip() == "1":
        await tmux("send-keys", "-t", pane_target(name), "-X", "cancel")


def bad(status, code, detail=None):
    """Errors carry a code the page translates (static/i18n.js), plus an untranslated detail when useful."""
    body = {"error": code}
    if detail:
        body["detail"] = detail
    return web.json_response(body, status=status)


def who(request):
    return request.headers.get("Tailscale-User-Login"), request.headers.get("X-Forwarded-For")


REFUSED_PAGE = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>devdeck</title><style>body{{font:16px/1.6 system-ui,sans-serif;background:#0b0b0f;color:#e4e4e7;padding:24px;max-width:640px}}
code{{background:#15151b;padding:2px 6px;border-radius:4px}}</style>
<h2>devdeck</h2>
<p>This device is not allowed yet. On the server, in the devdeck folder, run:</p>
<p><code>./devdeck.sh allow {ip}</code></p>
<p>この端末はまだ許可されていません。サーバーの devdeck フォルダで上のコマンドを実行してください。</p>
<p>此设备尚未获得许可。请在服务器的 devdeck 文件夹中运行上面的命令。</p>"""


@web.middleware
async def guard(request, handler):
    # tailscale serve, the only way in (no TCP port), sets these headers from the real connection.
    # A user header alone isn't enough: containers that reach the tailnet through the host count as that user,
    # so the device's tailnet address must also be on the owner's list.
    host = request.headers.get("X-Forwarded-Host", "")
    client = request.headers.get("X-Forwarded-For")
    login = request.headers.get("Tailscale-User-Login")
    if not HOST_RE.match(host) or not login or client not in allowed_clients():
        print(time.strftime("%F %T"), "refused", host, login, client, flush=True)
        if HOST_RE.match(host) and login and client and request.method == "GET" and request.path == "/":
            return web.Response(status=403, text=REFUSED_PAGE.format(ip=client), content_type="text/html")
        return web.Response(status=403, text="forbidden")
    # A page on another site can open a WebSocket or POST here from the owner's browser, so check who asks.
    if request.method not in ("GET", "HEAD") or request.headers.get("Upgrade", "").lower() == "websocket":
        if request.headers.get("Origin") != f"https://{host}":
            return web.Response(status=403, text="forbidden")
    request["public_host"] = host
    return await handler(request)


async def security_headers(request, response):
    host = request.get("public_host", "")
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        f"connect-src 'self' wss://{host}; frame-ancestors 'none'; base-uri 'none'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-cache"


def github_logged_in():
    """Whether `gh auth login` was done (gh keeps its login in this file; no keyring in devbox)."""
    try:
        return "oauth_token" in (HOME / ".config/gh/hosts.yml").read_text()
    except OSError:
        return False


async def status(_request):
    """Which CLIs are installed yet, how the first-start setup is going, and whether GitHub is logged in."""
    return web.json_response({
        "agents": {agent: agent_installed(agent) for agent in AGENTS},
        "setup": load_json(SETUP_FILE, {}),
        "github": github_logged_in(),
        "deployer": bool(DEPLOYER_URL and DEPLOYER_TOKEN),
    })


async def list_projects(_request):
    panes = await list_panes()
    items = []
    if PROJECTS.is_dir():
        for path in PROJECTS.iterdir():
            if not path.is_dir() or not NAME_RE.match(path.name):
                continue
            info = state.get(path.name, {})
            items.append({
                "name": path.name,
                "agent": info.get("agent"),
                "status": status_of(panes.get(session_name(path.name))),
                "opened": info.get("opened", 0),
            })
    items.sort(key=lambda p: (-p["opened"], p["name"].lower()))
    home = panes.get(session_name(HOME_TAB))
    return web.json_response({"projects": items, "home": "stopped" if home is None else "waiting"})


async def opencode_models():
    """Models opencode can use now: refreshes its providers from the admin page, then asks it. Cached 30 s."""
    cache = opencode_models_cache
    if time.time() - cache["at"] < 30:
        return cache["models"]
    try:
        setup = await asyncio.create_subprocess_exec(
            str(BIN / "opencode-setup"), "--quiet", stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
        )
        await asyncio.wait_for(setup.wait(), 120)
        exe = next((str(d / "opencode") for d in AGENT_PATH if (d / "opencode").is_file()), "opencode")
        proc = await asyncio.create_subprocess_exec(
            exe, "models", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
        out, _ = await asyncio.wait_for(proc.communicate(), 60)
    except (OSError, asyncio.TimeoutError):
        return cache["models"]
    models = [line.strip() for line in out.decode("utf-8", "replace").splitlines() if MODEL_RE.match(line.strip())]
    cache.update(at=time.time(), models=models)
    return models


async def list_opencode_models(_request):
    if not agent_installed("opencode"):
        return web.json_response({"models": [], "installed": False})
    return web.json_response({"models": await opencode_models(), "installed": True})


async def create_project(request):
    body = await request.json()
    name, agent, lang = body.get("name", ""), body.get("agent"), body.get("lang", "en")
    if not isinstance(name, str) or not NAME_RE.match(name):
        return bad(400, "bad_name")
    if agent not in AGENTS:
        return bad(400, "choose_agent")
    model = body.get("model") if agent == "opencode" else None
    if agent == "opencode" and (not isinstance(model, str) or model not in await opencode_models()):
        return bad(400, "choose_model")
    if lang not in LANGS:
        lang = "en"
    if (PROJECTS / name).exists():
        return bad(409, "name_taken")
    if not github_logged_in():
        return bad(400, "github_login")
    proc = await asyncio.create_subprocess_exec(
        NEWPROJ, name, "--agent", agent, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    out, _ = await proc.communicate()
    text = out.decode("utf-8", "replace")
    if proc.returncode != 0:
        code = next((line[len("ERROR: "):] for line in text.splitlines() if line.startswith("ERROR: ")), None)
        if code in ("github_login", "github_repo_exists", "github_unreachable"):
            return bad(400, code, text.strip()[-300:])
        return bad(500, "create_failed", text.strip()[-300:])
    state[name] = {"agent": agent, "lang": lang, "started": False, "opened": time.time()}
    if model:
        state[name]["model"] = model
    save_state()
    warning = next((line[len("WARNING: "):] for line in text.splitlines() if line.startswith("WARNING: ")), None)
    return web.json_response({"name": name, "warning": warning}, status=201)


def known_project(handler):
    async def wrapped(request):
        name = request.match_info["name"]
        if project_dir(name) is None:
            return bad(404, "no_project")
        return await handler(request, name)
    return wrapped


def known_tab(handler):
    """A project, or the home shell."""
    async def wrapped(request):
        name = request.match_info["name"]
        if name != HOME_TAB and project_dir(name) is None:
            return bad(404, "no_project")
        return await handler(request, name)
    return wrapped


@known_project
async def set_agent(request, name):
    # Only for a project made outside devdeck; after that the same AI is always used.
    body = await request.json()
    agent, lang = body.get("agent"), body.get("lang", "en")
    if agent not in AGENTS:
        return bad(400, "choose_agent")
    if state.get(name, {}).get("agent"):
        return bad(409, "agent_set")
    state[name] = {"agent": agent, "lang": lang if lang in LANGS else "en", "started": True, "opened": time.time()}
    save_state()
    return web.json_response({"name": name, "agent": agent})


@known_tab
async def stop_project(_request, name):
    await tmux("kill-session", "-t", f"={session_name(name)}")
    return web.json_response({"name": name})


class DeployerError(Exception):
    pass


async def deployer(method, path, timeout=30):
    if not (DEPLOYER_URL and DEPLOYER_TOKEN):
        raise DeployerError("deployer_off")
    try:
        async with ClientSession(timeout=ClientTimeout(total=timeout)) as http:
            async with http.request(method, DEPLOYER_URL + path,
                                    headers={"Authorization": f"Bearer {DEPLOYER_TOKEN}"}) as res:
                code = res.status
                body = await res.json(content_type=None)
    except (OSError, ValueError, asyncio.TimeoutError, ClientError) as err:
        raise DeployerError("deployer_down") from err
    if code >= 400:
        raise DeployerError((body or {}).get("error") or f"deployer error {code}")
    return body


async def deployed_as(project):
    return [app["name"] for app in await deployer("GET", "/apps") if app.get("project") == project]


async def git(path, *args):
    proc = await asyncio.create_subprocess_exec(
        "git", "-C", str(path), *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    out, _ = await proc.communicate()
    return out.decode("utf-8", "replace") if proc.returncode == 0 else ""


def deployer_failure(err):
    code = str(err)
    return bad(502, code) if code in ("deployer_off", "deployer_down") else bad(502, "deployer_error", code)


@known_project
async def delete_check(_request, name):
    # What deleting would lose, shown in the confirmation before anything happens.
    path = PROJECTS / name
    deployed = []
    if DEPLOYER_URL:
        try:
            deployed = await deployed_as(name)
        except DeployerError as err:
            return deployer_failure(err)
    return web.json_response({
        "deployed": deployed,
        "uncommitted": len((await git(path, "status", "--porcelain")).splitlines()),
        "unpushed": len((await git(path, "log", "--branches", "--not", "--remotes", "--oneline")).splitlines()),
        "github": (await git(path, "remote", "get-url", "origin")).strip() or None,
    })


@known_project
async def delete_project(request, name):
    if (await request.json()).get("confirm") != name:
        return bad(400, "type_name")
    # A deployed project must lose its app first; when the deployer can't be asked, nothing is deleted.
    if DEPLOYER_URL:
        try:
            deployed = await deployed_as(name)
        except DeployerError as err:
            return deployer_failure(err)
        if deployed:
            return bad(409, "still_deployed", ", ".join(deployed))
    async with session_lock:  # so a tab can't start the CLI again halfway through
        await tmux("kill-session", "-t", f"={session_name(name)}")
        proc = await asyncio.create_subprocess_exec(
            RMPROJ, name, "-y",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await proc.communicate()
        if proc.returncode != 0:
            return bad(500, "delete_failed", out.decode("utf-8", "replace").strip()[-300:])
        state.pop(name, None)
        save_state()
    print(time.strftime("%F %T"), "deleted project", name, *who(request), flush=True)
    return web.json_response({"name": name})


def app_status(services):
    states = list(services.values())
    if states and all(s == "running" for s in states):
        return "running"
    return "partial" if "running" in states else "stopped"


async def list_apps(_request):
    try:
        apps = await deployer("GET", "/apps")
    except DeployerError as err:
        return deployer_failure(err)
    items = [{
        "name": app["name"],
        "project": app.get("project"),
        "url": app.get("url"),
        "public": bool(app.get("public")),
        "pending": bool(app.get("funnel_pending")),
        "status": app_status(app.get("services") or {}),
    } for app in apps]
    items.sort(key=lambda a: a["name"])
    return web.json_response({"apps": items})


async def app_action(request):
    name, action = request.match_info["name"], request.match_info["action"]
    if not APP_RE.match(name) or action not in APP_ACTIONS:
        return bad(404, "no_app")
    body = await request.json() if request.can_read_body else {}
    if action == "remove" and body.get("confirm") != name:
        return bad(400, "type_name")
    try:
        await deployer("POST", f"/apps/{name}/{action}", timeout=330)
    except DeployerError as err:
        return deployer_failure(err)
    print(time.strftime("%F %T"), f"app {action}", name, *who(request), flush=True)
    return web.json_response({"name": name, "action": action})


@known_tab
async def send_text(request, name):
    body = await request.json()
    text = body.get("text", "")
    if not isinstance(text, str) or not text.strip():
        return bad(400, "empty")
    rc, _, _ = await tmux("has-session", "-t", f"={session_name(name)}")
    if rc != 0:
        return bad(409, "not_running")
    await cancel_copy_mode(name)
    # A bracketed paste keeps line breaks from submitting early; CJK text arrives intact.
    await tmux("load-buffer", "-b", "deck-send", "-", stdin=text.rstrip("\n").encode())
    await tmux("paste-buffer", "-p", "-d", "-b", "deck-send", "-t", pane_target(name))
    await asyncio.sleep(0.2)
    await tmux("send-keys", "-t", pane_target(name), "Enter")
    return web.json_response({"ok": True})


def find_urls(text, width):
    """Newest first. The CLIs wrap long URLs themselves, so a URL that fills its line continues on the next one."""
    lines = [line.strip(" │|") for line in text.splitlines()]
    found = []
    for index, line in enumerate(lines):
        for match in URL_RE.finditer(line):
            url = match.group()
            if match.end() == len(line):
                following = index + 1
                current = line
                while following < len(lines) and len(current) >= width - 8 and URL_LINE_RE.fullmatch(lines[following]):
                    current = lines[following]
                    url += current
                    following += 1
            found.append(url.rstrip(".,;:!?'\")]"))
    return list(dict.fromkeys(reversed(found)))[:MAX_URLS]


@known_tab
async def pane_text(_request, name):
    target = pane_target(name)
    rc, out, _ = await tmux("capture-pane", "-p", "-J", "-S", "-5000", "-t", target)
    if rc != 0:
        return bad(409, "not_running")
    _, width, _ = await tmux("display-message", "-p", "-t", target, "#{pane_width}")
    return web.json_response({"text": out.rstrip(), "urls": find_urls(out, int(width.strip() or 80))})


def image_extension(data):
    # Decided from the bytes, never from what the client says.
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


@known_tab
async def upload_image(request, name):
    data = await request.read()
    extension = image_extension(data)
    if extension is None:
        return bad(400, "image_type")
    folder = UPLOADS / name
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    cutoff = time.time() - UPLOAD_KEEP_DAYS * 86400
    for old in folder.iterdir():
        if old.stat().st_mtime < cutoff:
            old.unlink()
    path = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}.{extension}"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return web.json_response({"path": str(path)}, status=201)


def set_winsize(fd, cols, rows):
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


async def wait_readable(fd):
    loop = asyncio.get_running_loop()
    done = loop.create_future()
    loop.add_reader(fd, lambda: done.done() or done.set_result(None))
    try:
        await done
    finally:
        loop.remove_reader(fd)


async def write_all(fd, data):
    while data:
        try:
            data = data[os.write(fd, data):]
        except BlockingIOError:
            await asyncio.sleep(0.01)


def clamp(value, low, high, default):
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


async def terminal_ws(request):
    name = request.match_info["name"]
    ws = web.WebSocketResponse(heartbeat=25, max_msg_size=4 * 1024 * 1024)
    await ws.prepare(request)
    if name != HOME_TAB:
        if project_dir(name) is None:
            await ws.close(code=4404, message=b"no such project")
            return ws
        if not state.get(name, {}).get("agent"):
            await ws.close(code=4409, message=b"agent not chosen")
            return ws

    cols = clamp(request.query.get("cols"), 20, 500, 80)
    rows = clamp(request.query.get("rows"), 5, 200, 24)
    try:
        await ensure_session(name, cols, rows)
    except RuntimeError as err:
        await ws.close(code=4500, message=str(err)[:100].encode())
        return ws
    if name != HOME_TAB:
        state[name]["opened"] = time.time()
        save_state()
    # A record of who attached, since this page is a shell.
    print(time.strftime("%F %T"), "attach", name, f"{cols}x{rows}", *who(request), flush=True)

    master, slave = pty.openpty()
    set_winsize(master, cols, rows)
    proc = await asyncio.create_subprocess_exec(
        *TMUX, "attach-session", "-t", f"={session_name(name)}",
        stdin=slave, stdout=slave, stderr=slave,
        start_new_session=True,
        preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0),  # so tmux gets SIGWINCH on resize
        env={**os.environ, "TERM": "xterm-256color"},
    )
    os.close(slave)
    os.set_blocking(master, False)

    async def pump_output():
        while True:
            await wait_readable(master)
            try:
                data = os.read(master, 65536)
            except BlockingIOError:
                continue
            except OSError:  # EIO: tmux detached or the session ended
                break
            if not data:
                break
            await ws.send_bytes(data)
        await ws.close(code=4000, message=b"session ended")

    pump = asyncio.create_task(pump_output())
    viewers.setdefault(name, set()).add(ws)
    # True when tmux may be in copy mode: after mouse input, or left that way before this client attached.
    # The next key goes to the CLI, not to copy mode.
    maybe_scrolled = True
    try:
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                data = msg.data
                if data.startswith(MOUSE_PREFIX):
                    maybe_scrolled = True
                elif maybe_scrolled and data not in FOCUS_EVENTS:
                    maybe_scrolled = False
                    await cancel_copy_mode(name)
                await write_all(master, data)
            elif msg.type == WSMsgType.TEXT:
                body = json.loads(msg.data)
                if body.get("type") == "resize":
                    set_winsize(master, clamp(body.get("cols"), 20, 500, cols), clamp(body.get("rows"), 5, 200, rows))
    finally:
        viewers.get(name, set()).discard(ws)
        pump.cancel()
        try:
            proc.send_signal(signal.SIGHUP)  # detach only; the CLI keeps running in tmux
        except ProcessLookupError:
            pass
        await proc.wait()
        os.close(master)
    return ws


async def open_link(reader, writer):
    """One line of JSON from xdg-open: {"project": ..., "url": ...}, when you click a link in an agent's screen.

    The page shows the link with a button rather than opening it: a browser blocks tabs a page opens by itself, and
    this way no agent can open a site without you seeing where it goes. The socket is owner-only (dev).
    """
    reply = "error"
    try:
        body = json.loads(await asyncio.wait_for(reader.readline(), 5))
        name, url = str(body.get("project") or ""), str(body.get("url") or "")
        if len(url) <= MAX_OPEN_URL and URL_RE.fullmatch(url):
            targets = [ws for ws in viewers.get(name, ()) if not ws.closed]
            if not targets:  # started outside a project folder: show it in every open tab
                targets = [ws for group in viewers.values() for ws in group if not ws.closed]
            message = json.dumps({"type": "open", "url": url})
            for ws in targets:
                await ws.send_str(message)
            reply = "ok" if targets else "no-tab"
            print(time.strftime("%F %T"), "open", name or "-", url[:200], reply, flush=True)
    except (asyncio.TimeoutError, ValueError, AttributeError, ConnectionError):
        pass
    try:
        writer.write(reply.encode() + b"\n")
        await writer.drain()
        writer.close()
    except ConnectionError:
        pass


async def start_open_server(_app):
    global open_server
    OPEN_SOCKET.parent.mkdir(parents=True, exist_ok=True)
    OPEN_SOCKET.unlink(missing_ok=True)
    old = os.umask(0o177)  # the socket file is 0600
    try:
        open_server = await asyncio.start_unix_server(open_link, path=str(OPEN_SOCKET))
    finally:
        os.umask(old)


async def stop_open_server(_app):
    if open_server:
        open_server.close()


async def page(_request):
    return web.FileResponse(STATIC / "index.html")


def root_file(filename):
    async def handler(_request):
        return web.FileResponse(STATIC / filename)
    return handler


def make_app():
    app = web.Application(middlewares=[guard], client_max_size=MAX_UPLOAD)
    app.on_response_prepare.append(security_headers)
    app.on_startup.append(start_open_server)
    app.on_cleanup.append(stop_open_server)
    app.router.add_get("/", page)
    app.router.add_get("/manifest.webmanifest", root_file("manifest.webmanifest"))
    app.router.add_get("/sw.js", root_file("sw.js"))
    app.router.add_get("/api/status", status)
    app.router.add_get("/api/projects", list_projects)
    app.router.add_post("/api/projects", create_project)
    app.router.add_get("/api/opencode/models", list_opencode_models)
    app.router.add_post("/api/projects/{name}/agent", set_agent)
    app.router.add_post("/api/projects/{name}/stop", stop_project)
    app.router.add_get("/api/projects/{name}/delete-check", delete_check)
    app.router.add_post("/api/projects/{name}/delete", delete_project)
    app.router.add_post("/api/projects/{name}/send", send_text)
    app.router.add_get("/api/projects/{name}/text", pane_text)
    app.router.add_post("/api/projects/{name}/upload", upload_image)
    app.router.add_get("/api/apps", list_apps)
    app.router.add_post("/api/apps/{name}/{action}", app_action)
    app.router.add_get("/ws/{name}", terminal_ws)
    app.router.add_static("/static/", STATIC)
    return app


if __name__ == "__main__":
    # Started from a tmux window or the entrypoint; these would make `tmux attach` refuse to nest.
    os.environ.pop("TMUX", None)
    os.environ.pop("TMUX_PANE", None)
    os.environ["PATH"] = os.pathsep.join([str(BIN), *map(str, AGENT_PATH), os.environ.get("PATH", "")])
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(SOCKET_NAME)
    print(time.strftime("%F %T"), f"devdeck listening (https://{HOSTNAME}.<tailnet>.ts.net)", flush=True)
    web.run_app(make_app(), sock=listener, print=None)
