#!/usr/bin/env python3
# devdeck - browser tabs for AI coding CLIs on your own server
# Copyright (C) 2026 tamago532
# SPDX-License-Identifier: GPL-3.0-or-later
"""deployer: runs devbox projects on the host's Docker, each behind its own Tailscale machine, and serves the
owner's admin page.

devbox only supplies deploy.yaml and a Dockerfile. The compose file is written here, so a project can't ask
for privileged mode, host mounts, host networking or docker.sock. Image builds run in a BuildKit container on
the isolated "devdeck-build" network. Tailnet-only deploys go through at once; making an app public (Funnel)
waits until the owner approves it in the admin page.

API for devbox (http://<box gateway>:8095, Authorization: Bearer $DEPLOY_TOKEN):
  POST /deploy                 {"project": "<dir under ~/projects>"}
  GET  /apps                   deployed apps
  GET  /apps/<name>/logs?tail=200
  GET  /apps/<name>/check?path=/   fetch the app's tailnet URL (devbox can't reach it)
  POST /apps/<name>/stop | /start | /remove
  POST /artifacts              {"project", "path"}: copy a finished build to data/builds/<project>/ (write-only)
  POST /notify                 {"title", "body", "project", "priority"}: forwarded to ntfy / Discord
  GET  /ai                     AI upstreams set in the admin page (names and kinds only, no keys)
  GET|POST /ai/<name>/v1/...   relayed to that upstream with its API key (opencode's providers point here)

Admin page: abstract unix socket @devdeck-admin, published only by the admin Tailscale sidecar's
`tailscale serve`, and only for devices on the owner's allowed-devices list (see admin_guard).
"""
import http.client
import json
import os
import re
import secrets
import shutil
import socket
import socketserver
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import yaml

DEVDECK_DIR = os.environ["DEVDECK_DIR"]
DATA = os.path.join(DEVDECK_DIR, "data")
PROJECTS = os.path.join(DATA, "home", "projects")
STACKS = os.path.join(DATA, "apps")
BUILDS = os.path.join(DATA, "builds")
STATE_DIR = os.path.join(DATA, "deployer")
CONFIG = os.environ.get("CONFIG_DIR", "/config")
NOTIFY_FILE = os.path.join(CONFIG, "notify.json")
DEVICES_FILE = os.path.join(CONFIG, "devbox", "allowed-devices")
ADMIN_STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "admin")

TOKEN = os.environ["DEPLOY_TOKEN"]
TS_AUTHKEY = os.environ.get("TS_AUTHKEY", "")
DEVDECK_HOSTNAME = os.environ.get("DEVDECK_HOSTNAME", "devdeck")
ADMIN_HOSTNAME = os.environ.get("ADMIN_HOSTNAME", "devdeck-admin")
LISTEN = os.environ.get("LISTEN", "0.0.0.0:8095")
TS_SOCKET = os.environ.get("TS_SOCKET", "/var/run/tailscale/tailscaled.sock")
TS_PROXY = os.environ.get("TS_PROXY", "http://127.0.0.2:1056")
TAILNET_FALLBACK = os.environ.get("TS_TAILNET", "")
APPS_PREFIX = os.environ.get("APPS_PREFIX", "10.90")
BUILD_SUBNET = os.environ.get("BUILD_SUBNET", "10.89.2.0/24")
BUILDER = "devdeck"
BUILD_NETWORK = "devdeck-build"  # bridge name too; host/firewall.sh confines every devdeck-* bridge

APP_NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$")
PROJECT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
RESERVED = {DEVDECK_HOSTNAME, ADMIN_HOSTNAME, "devdeck", "devdeck-admin", "localhost"}
MEMORY_RE = re.compile(r"^(\d+)([mg])$")
MAX_MEMORY_MB = 2048
IP_RE = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}$|^[0-9a-f:]+$")

ARTIFACT_EXT = {".apk", ".aab", ".exe", ".msi", ".msix", ".msixbundle", ".appx", ".appimage", ".deb", ".rpm",
                ".dmg", ".pkg", ".zip", ".7z"}
MAX_ARTIFACT = 2 * 1024 ** 3
BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

NOTIFY_RATE = 30  # notifications from devbox per 10 minutes
notify_times: list[float] = []
notify_guard = threading.Lock()
locks: dict[str, threading.Lock] = {}
locks_guard = threading.Lock()


class DeployError(Exception):
    pass


def log(*parts):
    print(time.strftime("%F %T"), *parts, flush=True)


def app_lock(name):
    with locks_guard:
        return locks.setdefault(name, threading.Lock())


def app_dir(name):
    return os.path.join(STACKS, name)


def run(args, cwd=None, timeout=1200, env=None):
    p = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                       env={**os.environ, **(env or {})})
    return p.returncode, (p.stdout + p.stderr)[-6000:]


def write_private(path, text, mode=0o600):
    """Writes a file atomically (temp + rename), readable by its owner only unless mode says otherwise."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp-{secrets.token_hex(4)}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def read_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


# ---------------------------------------------------------------- Tailscale (LocalAPI of the admin sidecar)

class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("local-tailscaled.sock", timeout=5)
        self.unix_path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(5)
        self.sock.connect(self.unix_path)


def ts_status():
    conn = UnixHTTPConnection(TS_SOCKET)
    try:
        conn.request("GET", "/localapi/v0/status", headers={"Host": "local-tailscaled.sock"})
        res = conn.getresponse()
        if res.status != 200:
            raise OSError(f"LocalAPI status {res.status}")
        return json.loads(res.read())
    finally:
        conn.close()


_tailnet = None


def tailnet():
    """The tailnet's DNS suffix (e.g. tail1234.ts.net), from the admin sidecar."""
    global _tailnet
    if _tailnet:
        return _tailnet
    try:
        suffix = (ts_status().get("MagicDNSSuffix") or "").strip(".")
        if suffix:
            _tailnet = suffix
            return suffix
    except (OSError, ValueError) as err:
        log("could not ask tailscaled for the tailnet name:", err)
    if TAILNET_FALLBACK:
        return TAILNET_FALLBACK
    raise DeployError("the tailnet name is not known yet (is the admin Tailscale sidecar logged in?)")


def app_url(name):
    try:
        return f"https://{name}.{tailnet()}"
    except DeployError:
        return f"https://{name}.<tailnet>.ts.net"


# ---------------------------------------------------------------- notifications

MESSAGES = {
    "deployed": {"en": "{name}: deployed", "ja": "{name}: デプロイしました", "zh": "{name}：已部署"},
    "deployed_body": {"en": "{url} (tailnet only)", "ja": "{url} (tailnet 内のみ)", "zh": "{url}（仅 tailnet 内）"},
    "deployed_public": {"en": "{url} (public)", "ja": "{url} (公開中)", "zh": "{url}（已公开）"},
    "pending": {"en": "{name}: waiting for your approval to go public",
                "ja": "{name}: インターネット公開の承認待ち", "zh": "{name}：等待批准公开到互联网"},
    "pending_body": {"en": "Open the admin page to check the app and approve it.",
                     "ja": "管理ページでアプリを確認してから承認してください。",
                     "zh": "请在管理页面检查应用后批准。"},
    "published": {"en": "{name}: now public", "ja": "{name}: 公開しました", "zh": "{name}：已公开"},
    "build": {"en": "📦 {project}: {file}", "ja": "📦 {project}: {file}", "zh": "📦 {project}：{file}"},
    "build_body": {"en": "Saved to data/builds/{project}/ ({mb} MB)",
                   "ja": "data/builds/{project}/ に置きました ({mb} MB)",
                   "zh": "已保存到 data/builds/{project}/（{mb} MB）"},
    "test": {"en": "devdeck test notification", "ja": "devdeck のテスト通知", "zh": "devdeck 测试通知"},
    "test_body": {"en": "Notifications work.", "ja": "通知は届いています。", "zh": "通知正常。"},
}
NTFY_PRIORITY = {"low": 2, "default": 3, "high": 4}


def notify_config():
    cfg = read_json(NOTIFY_FILE, {})
    return cfg if isinstance(cfg, dict) else {}


def msg(key, **values):
    lang = notify_config().get("lang", "en")
    table = MESSAGES[key]
    return table.get(lang, table["en"]).format(**values)


def admin_url():
    try:
        return f"https://{ADMIN_HOSTNAME}.{tailnet()}/"
    except DeployError:
        return None


def send_ntfy(cfg, title, body, priority, click):
    url = urlparse(cfg["url"])
    topic = url.path.rstrip("/").rsplit("/", 1)[-1]
    base = f"{url.scheme}://{url.netloc}{url.path.rstrip('/').rsplit('/', 1)[0]}"
    payload = {"topic": topic, "title": title, "message": body or title,
               "priority": NTFY_PRIORITY.get(priority, 3), "tags": ["robot"]}
    if click:
        payload["click"] = click
    headers = {"Content-Type": "application/json"}
    if cfg.get("token"):
        headers["Authorization"] = f"Bearer {cfg['token']}"
    req = urllib.request.Request(base or "/", data=json.dumps(payload).encode(), headers=headers)
    urllib.request.urlopen(req, timeout=10).read()


def send_discord(cfg, title, body, priority, click):
    text = f"**{title}**"
    if body:
        text += f"\n{body}"
    if click:
        text += f"\n<{click}>"
    payload = {"username": "devdeck", "content": text[:1900], "allowed_mentions": {"parse": []}}
    req = urllib.request.Request(cfg["webhook"], data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "devdeck"})
    urllib.request.urlopen(req, timeout=10).read()


def notify(title, body="", priority="default", click=None, wait=False):
    """Sends to every configured channel. Returns {channel: error or None}. Best effort."""
    cfg = notify_config()
    jobs = []
    if (cfg.get("ntfy") or {}).get("url"):
        jobs.append(("ntfy", send_ntfy, cfg["ntfy"]))
    if (cfg.get("discord") or {}).get("webhook"):
        jobs.append(("discord", send_discord, cfg["discord"]))
    results = {}

    def deliver(label, sender, conf):
        try:
            sender(conf, title, body, priority, click)
            results[label] = None
        except Exception as err:  # never let a notification break a deploy
            results[label] = f"{type(err).__name__}: {err}"[:300]
            log(f"{label} notification failed:", results[label])

    threads = [threading.Thread(target=deliver, args=job, daemon=True) for job in jobs]
    for t in threads:
        t.start()
    if wait:
        for t in threads:
            t.join(15)
    return results


def notify_from_devbox(body):
    now = time.time()
    with notify_guard:
        notify_times[:] = [t for t in notify_times if now - t < 600]
        if len(notify_times) >= NOTIFY_RATE:
            raise DeployError("too many notifications; try again later")
        notify_times.append(now)
    title = str(body.get("title") or "devdeck")[:120]
    text = str(body.get("body") or "")[:400]
    priority = body.get("priority") if body.get("priority") in NTFY_PRIORITY else "default"
    project = str(body.get("project") or "")
    click = None
    if PROJECT_RE.match(project):
        try:
            click = f"https://{DEVDECK_HOSTNAME}.{tailnet()}/#/p/{project}"
        except DeployError:
            pass
    notify(title, text, priority, click)
    return {"ok": True}


# ---------------------------------------------------------------- deploy

def read_manifest(project):
    """Reads ~/projects/<project>/deploy.yaml without following symlinks out of the project."""
    if not PROJECT_RE.match(project):
        raise DeployError("project name may contain letters, digits, '.', '_', '-' only")
    pdir = os.path.join(PROJECTS, project)
    if os.path.realpath(pdir) != pdir or not os.path.isdir(pdir):
        raise DeployError(f"project not found: {project}")
    try:
        fd = os.open(os.path.join(pdir, "deploy.yaml"), os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        raise DeployError("deploy.yaml not found in the project root")
    except OSError:
        raise DeployError("deploy.yaml must be a regular file (not a symlink)")
    with os.fdopen(fd) as f:
        raw = f.read(65536)
    try:
        m = yaml.safe_load(raw) or {}
    except yaml.YAMLError as e:
        raise DeployError(f"deploy.yaml is not valid YAML: {e}")
    if not isinstance(m, dict):
        raise DeployError("deploy.yaml must be a mapping")

    allowed = {"name", "port", "funnel", "env", "secrets", "data", "memory", "dockerfile"}
    unknown = set(m) - allowed
    if unknown:
        raise DeployError(f"unknown keys in deploy.yaml: {', '.join(sorted(unknown))} (allowed: {', '.join(sorted(allowed))})")

    name = m.get("name", project.lower())
    if not isinstance(name, str) or not APP_NAME_RE.match(name):
        raise DeployError("name must be lowercase letters, digits and '-', 1-40 chars")
    if name in RESERVED:
        raise DeployError(f"name '{name}' is reserved")

    port = m.get("port")
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise DeployError("port (the app's HTTP port inside the container) is required, 1-65535")

    funnel = m.get("funnel", False)
    if not isinstance(funnel, bool):
        raise DeployError("funnel must be true or false")

    env = m.get("env", {}) or {}
    if not isinstance(env, dict) or not all(isinstance(k, str) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", k) for k in env):
        raise DeployError("env must be a mapping of VAR_NAME: value")
    # "$" -> "$$" so compose can't interpolate e.g. ${TS_AUTHKEY} from the stack's .env into the app
    env = {k: str(v).replace("$", "$$") for k, v in env.items()}

    secret_names = m.get("secrets", []) or []
    if (not isinstance(secret_names, list) or len(secret_names) > 20
            or not all(isinstance(s, str) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", s) for s in secret_names)):
        raise DeployError("secrets must be a list of up to 20 VAR_NAMEs")
    clash = set(secret_names) & set(env)
    if clash:
        raise DeployError(f"names in both env and secrets: {', '.join(sorted(clash))}")

    data = m.get("data")
    if data is not None and (not isinstance(data, str) or not re.match(r"^/[A-Za-z0-9._/-]*$", data)):
        raise DeployError("data must be an absolute path inside the container, e.g. /app/data")

    memory = str(m.get("memory", "512m")).lower()
    mm = MEMORY_RE.match(memory)
    if not mm:
        raise DeployError("memory must look like 512m or 1g")
    if int(mm[1]) * (1024 if mm[2] == "g" else 1) > MAX_MEMORY_MB:
        raise DeployError(f"memory is capped at {MAX_MEMORY_MB}m")

    dockerfile = m.get("dockerfile", "Dockerfile")
    if not isinstance(dockerfile, str):
        raise DeployError("dockerfile must be a path relative to the project")
    dpath = os.path.realpath(os.path.join(pdir, dockerfile))
    if not dpath.startswith(pdir + os.sep) or not os.path.isfile(dpath) or os.path.islink(os.path.join(pdir, dockerfile)):
        raise DeployError(f"{dockerfile} not found inside the project (symlinks are not allowed)")

    return {"name": name, "project": project, "context": pdir, "port": port, "funnel": funnel,
            "env": env, "secrets": secret_names, "data": data, "memory": memory,
            "dockerfile": os.path.relpath(dpath, pdir)}


def load_state(name):
    return read_json(os.path.join(app_dir(name), "state.json"), None)


def save_state(name, state):
    write_private(os.path.join(app_dir(name), "state.json"), json.dumps(state, indent=2), 0o644)


def managed_apps():
    if not os.path.isdir(STACKS):
        return []
    # APP_NAME_RE also skips "<name>.removed-<ts>" leftovers
    return [d for d in sorted(os.listdir(STACKS))
            if APP_NAME_RE.match(d) and os.path.isfile(os.path.join(STACKS, d, "state.json"))]


def allocate_subnet(name):
    used = {(load_state(n) or {}).get("index") for n in managed_apps() if n != name}
    for i in range(1, 255):
        if i not in used:
            return i
    raise DeployError("no free app network left")


def write_serve_config(name, port, public):
    cfg = {
        "TCP": {"443": {"HTTPS": True}},
        "Web": {"${TS_CERT_DOMAIN}:443": {"Handlers": {"/": {"Proxy": f"http://127.0.0.1:{port}"}}}},
    }
    if public:
        cfg["AllowFunnel"] = {"${TS_CERT_DOMAIN}:443": True}
    path = os.path.join(app_dir(name), "ts-config", "serve.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # Written in place: containerboot watches this file and applies changes live
    with open(path, "w") as f:
        json.dump(cfg, f, indent=2)


def read_secrets(name):
    values = {}
    try:
        with open(os.path.join(app_dir(name), "secrets.env")) as f:
            for line in f:
                k, sep, v = line.rstrip("\n").partition("=")
                if sep and not k.startswith("#"):
                    values[k] = v
    except FileNotFoundError:
        pass
    return values


def ensure_secrets(name, wanted):
    """Keeps existing values in secrets.env and generates any missing ones."""
    values = read_secrets(name)
    for k in wanted:
        values.setdefault(k, secrets.token_urlsafe(24))
    write_private(os.path.join(app_dir(name), "secrets.env"),
                  "# Generated by the devdeck deployer. devbox never sees these values.\n"
                  + "".join(f"{k}={v}\n" for k, v in values.items()))


def write_compose(m, index):
    name = m["name"]
    app = {
        "build": {"context": m["context"], "dockerfile": m["dockerfile"]},
        "image": f"devdeck-app-{name}:latest",
        "container_name": f"devdeck-{name}",
        "network_mode": "service:tailscale",
        "depends_on": ["tailscale"],
        "environment": m["env"],
        "env_file": ["secrets.env"],
        "mem_limit": m["memory"],
        "cpus": 1.0,
        "pids_limit": 512,
        "security_opt": ["no-new-privileges:true"],
        "restart": "unless-stopped",
    }
    if m["data"]:
        app["volumes"] = [f"./data:{m['data']}"]
    compose = {
        "name": f"devdeck-app-{name}",
        "services": {
            "tailscale": {
                "image": "tailscale/tailscale:stable",
                "container_name": f"devdeck-{name}-ts",
                "hostname": name,
                "environment": {"TS_AUTHKEY": "${TS_AUTHKEY}", "TS_STATE_DIR": "/var/lib/tailscale",
                                "TS_SERVE_CONFIG": "/config/serve.json", "TS_USERSPACE": "true"},
                "volumes": ["./ts-state:/var/lib/tailscale", "./ts-config:/config"],
                "restart": "unless-stopped",
            },
            "app": app,
        },
        "networks": {"default": {
            # The bridge name is what host/firewall.sh matches, so the app reaches the internet only
            "driver_opts": {"com.docker.network.bridge.name": f"devdeck-app{index}"},
            "ipam": {"config": [{"subnet": f"{APPS_PREFIX}.{index}.0/24"}]},
        }},
    }
    d = app_dir(name)
    header = (f"# Written by the devdeck deployer for project '{m['project']}'. Don't edit: redeploy instead.\n"
              f"# If devdeck-{name}-ts restarts, run `docker compose up -d --force-recreate app` here.\n")
    with open(os.path.join(d, "compose.yaml"), "w") as f:
        f.write(header + yaml.safe_dump(compose, sort_keys=False, allow_unicode=True))
    write_private(os.path.join(d, ".env"), f"TS_AUTHKEY={TS_AUTHKEY}\n")


def ensure_builder():
    """A BuildKit container on the devdeck-build network, so RUN steps reach the internet only."""
    code, _ = run(["docker", "network", "inspect", BUILD_NETWORK], timeout=30)
    if code != 0:
        code, out = run(["docker", "network", "create", "--driver", "bridge", "--subnet", BUILD_SUBNET,
                         "-o", f"com.docker.network.bridge.name={BUILD_NETWORK}", BUILD_NETWORK], timeout=60)
        if code != 0:
            raise DeployError(f"could not create the build network:\n{out}")
    code, _ = run(["docker", "buildx", "inspect", BUILDER], timeout=60)
    if code != 0:
        code, out = run(["docker", "buildx", "create", "--name", BUILDER, "--driver", "docker-container",
                         "--driver-opt", f"network={BUILD_NETWORK}"], timeout=120)
        if code != 0:
            raise DeployError(f"could not create the build container:\n{out}")


def deploy(project):
    m = read_manifest(project)
    name = m["name"]
    if not TS_AUTHKEY:
        raise DeployError("TS_AUTHKEY is not set in the server's .env")
    with app_lock(name):
        state = load_state(name)
        if state and state["project"] != project:
            raise DeployError(f"app name '{name}' is already used by project '{state['project']}'")
        if not state and os.path.exists(app_dir(name)):
            raise DeployError(f"{app_dir(name)} exists but was not created by the deployer")
        os.makedirs(app_dir(name), exist_ok=True)
        state = state or {"project": project, "index": allocate_subnet(name), "funnel_approved": False}
        state["port"] = m["port"]
        state["funnel"] = m["funnel"]
        if not m["funnel"]:
            state["funnel_approved"] = False
        ensure_secrets(name, m["secrets"])
        write_compose(m, state["index"])
        write_serve_config(name, m["port"], m["funnel"] and state["funnel_approved"])
        save_state(name, state)
        ensure_builder()
        code, out = run(["docker", "compose", "build", "--builder", BUILDER], app_dir(name))
        if code != 0:
            raise DeployError(f"build failed:\n{out}")
        code, up = run(["docker", "compose", "up", "-d", "--remove-orphans"], app_dir(name), timeout=600)
        if code != 0:
            raise DeployError(f"docker compose up failed:\n{up}")
        url = app_url(name)
        result = {"name": name, "url": url, "tailnet_only": True, "log": (out + up)[-1500:]}
        if m["secrets"]:
            result["secrets"] = ", ".join(m["secrets"])
        if m["funnel"] and not state["funnel_approved"]:
            result["funnel"] = "pending"
            notify(msg("pending", name=name), msg("pending_body"), "high", admin_url())
        else:
            if m["funnel"]:
                result["tailnet_only"] = False
                result["funnel"] = url
            notify(msg("deployed", name=name), msg("deployed_public" if m["funnel"] else "deployed_body", url=url),
                   click=url)
        log("deployed", name, "from", project)
        return result


def known_app(name):
    if not APP_NAME_RE.match(name) or not load_state(name):
        raise DeployError(f"unknown app: {name}")


def set_public(name, public):
    """Owner only (admin page): approve or withdraw public access through Funnel."""
    known_app(name)
    with app_lock(name):
        state = load_state(name)
        if public and not state.get("funnel"):
            raise DeployError("this app did not ask to be public (funnel: true in deploy.yaml)")
        state["funnel_approved"] = public
        save_state(name, state)
        write_serve_config(name, state["port"], public)
    if public:
        notify(msg("published", name=name), app_url(name), click=app_url(name))
    log("public" if public else "tailnet-only", name)


def app_action(name, action):
    known_app(name)
    with app_lock(name):
        if action == "remove":
            # Expire the node key so the leftover machine can never reconnect; it still has to be
            # deleted from the Tailscale admin console by hand
            run(["docker", "compose", "exec", "-T", "tailscale", "tailscale", "logout"], app_dir(name), timeout=60)
        cmd = {"stop": ["stop"], "start": ["up", "-d"], "remove": ["down", "--rmi", "local"]}[action]
        code, out = run(["docker", "compose", *cmd], app_dir(name), timeout=300)
        if code != 0:
            raise DeployError(out)
        if action == "remove":
            # Keep data/ and secrets on disk for the owner; rename so the name can be reused
            os.rename(app_dir(name), app_dir(name) + f".removed-{int(time.time())}")
        log(action, name)
        return out


def check_app(name, path):
    """GETs the app's tailnet URL through the admin sidecar, the way a user's device would reach it."""
    known_app(name)
    if not re.match(r"^/[A-Za-z0-9._~/?&=%:+,@-]*$", path):
        raise DeployError("path must start with / and contain URL-safe characters only")
    url = app_url(name) + path
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"https": TS_PROXY, "http": TS_PROXY}))
    req = urllib.request.Request(url, headers={"User-Agent": "devdeck-check"})
    started = time.time()
    try:
        with opener.open(req, timeout=20) as r:
            status, headers, body = r.status, dict(r.headers), r.read(2000)
    except urllib.error.HTTPError as e:
        status, headers, body = e.code, dict(e.headers), e.read(2000)
    except Exception as e:
        return {"url": url, "error": f"{type(e).__name__}: {e}",
                "hint": "right after a deploy the Tailscale machine and its certificate can take ~30s; check `deploy logs` too"}
    keep = ("Content-Type", "Content-Length", "Location", "Server")
    return {"url": url, "status": status, "elapsed_ms": int((time.time() - started) * 1000),
            "headers": {k: v for k, v in headers.items() if k in keep},
            "body_head": body.decode("utf-8", "replace")}


def list_apps():
    apps = []
    for name in managed_apps():
        state = load_state(name)
        _, out = run(["docker", "compose", "ps", "--all", "--format", "json"], app_dir(name), timeout=30)
        services = {}
        for line in out.splitlines():
            try:
                s = json.loads(line)
                services[s["Service"]] = s["State"]
            except (ValueError, KeyError, TypeError):
                pass
        apps.append({"name": name, "project": state["project"], "url": app_url(name),
                     "public": bool(state.get("funnel_approved")),
                     "funnel_pending": bool(state.get("funnel") and not state.get("funnel_approved")),
                     "secrets": sorted(read_secrets(name)), "services": services})
    return apps


def app_logs(name, tail):
    known_app(name)
    tail = str(min(int(tail), 2000)) if str(tail).isdigit() else "200"
    _, out = run(["docker", "compose", "logs", "--no-color", "--tail", tail, "app"], app_dir(name), timeout=60)
    return out


def publish_artifact(project, rel):
    """Copies one build output from ~/projects/<project>/ to data/builds/<project>/."""
    if not PROJECT_RE.match(project):
        raise DeployError("project name may contain letters, digits, '.', '_', '-' only")
    pdir = os.path.join(PROJECTS, project)
    if os.path.realpath(pdir) != pdir or not os.path.isdir(pdir):
        raise DeployError(f"project not found: {project}")
    src = os.path.realpath(os.path.join(pdir, rel))
    if not src.startswith(pdir + os.sep):
        raise DeployError("the file must be inside the project (symlinks out of it are refused)")
    ext = os.path.splitext(src)[1].lower()
    if ext not in ARTIFACT_EXT:
        raise DeployError(f"only builds can be shared: {' '.join(sorted(ARTIFACT_EXT))}")
    if not os.path.isfile(src):
        raise DeployError(f"not a file: {rel}")
    size = os.path.getsize(src)
    if size > MAX_ARTIFACT:
        raise DeployError("larger than 2 GB")
    name = BAD_NAME.sub("_", os.path.basename(src)).rstrip(" .") or f"build{ext}"
    dest_dir = os.path.join(BUILDS, project)
    os.makedirs(dest_dir, exist_ok=True)
    tmp = os.path.join(dest_dir, f".deployer-tmp-{secrets.token_hex(6)}")
    shutil.copyfile(src, tmp)
    os.replace(tmp, os.path.join(dest_dir, name))
    notify(msg("build", project=project, file=name), msg("build_body", project=project, mb=size // 1024 // 1024))
    return {"ok": True, "file": f"data/builds/{project}/{name}", "bytes": size}


# ---------------------------------------------------------------- allowed devices (shared with devbox, read-only there)

def read_devices():
    devices = []
    try:
        with open(DEVICES_FILE) as f:
            for line in f:
                ip, _, label = line.partition("#")
                if ip.strip():
                    devices.append({"ip": ip.strip(), "label": label.strip()})
    except FileNotFoundError:
        pass
    return devices


def write_devices(devices):
    lines = ["# Tailnet addresses allowed to open devdeck and its admin page (one per line, # label)"]
    lines += [f"{d['ip']}  # {d['label']}" if d["label"] else d["ip"] for d in devices]
    write_private(DEVICES_FILE, "\n".join(lines) + "\n", 0o644)


def allowed_clients():
    return {d["ip"] for d in read_devices()}


def tailnet_devices():
    """The owner's tailnet machines (not tagged ones), so allowing one is a click in the admin page."""
    try:
        status = ts_status()
    except (OSError, ValueError):
        return []
    users = status.get("User") or {}
    items = []
    for peer in (status.get("Peer") or {}).values():
        if peer.get("Tags"):
            continue  # servers and apps, not someone's device
        ips = peer.get("TailscaleIPs") or []
        ipv4 = next((ip for ip in ips if "." in ip), ips[0] if ips else None)
        if not ipv4:
            continue
        user = users.get(str(peer.get("UserID"))) or {}
        items.append({"ip": ipv4, "name": (peer.get("HostName") or peer.get("DNSName") or "").split(".")[0],
                      "os": peer.get("OS", ""), "online": bool(peer.get("Online")),
                      "user": user.get("LoginName", "")})
    items.sort(key=lambda d: (not d["online"], d["name"].lower()))
    return items


# ---------------------------------------------------------------- AI relay (opencode -> API services / local models)
#
# opencode in devbox talks to <deployer>/ai/<name>/v1/... with DEPLOYER_TOKEN; the relay swaps in the real API key,
# so keys never enter devbox. Upstreams are set in the admin page. Tailnet hosts (*.ts.net, 100.64.0.0/10) are
# reached through the admin sidecar's proxy; LAN and the server itself (host.docker.internal) directly.

AI_FILE = os.path.join(CONFIG, "ai.json")
AI_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
AI_PATH_RE = re.compile(r"^(v1/[A-Za-z0-9._~/:-]*|api/(?:tags|show|version))$")
AI_URL_RE = re.compile(r"^https?://[A-Za-z0-9.\-\[\]:]+(/[A-Za-z0-9._~/-]*)?$")
AI_TYPES = {  # type -> default URL; key: True = required, False = not used, None = optional
    "deepseek": ("https://api.deepseek.com", True),
    "openai": ("https://api.openai.com", True),
    "openrouter": ("https://openrouter.ai/api", True),
    "ollama": ("", False),
    "custom": ("", None),  # any OpenAI-compatible server: llama.cpp, Strata, vLLM, LM Studio, a Colab notebook...
}
AI_FORWARD = {"content-type", "accept", "accept-encoding", "user-agent", "openai-beta", "x-stainless-retry-count",
              "http-referer", "x-title"}
AI_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
          "transfer-encoding", "upgrade", "set-cookie", "content-length"}
AI_MAX_BODY = 64 * 1024 * 1024
AI_TIMEOUT = 900  # a local model can think for a long time before the first byte
AI_CONNECT_TIMEOUT = 10
ai_guard = threading.Lock()


def ai_config():
    cfg = read_json(AI_FILE, {})
    ups = cfg.get("upstreams") if isinstance(cfg, dict) else None
    return ups if isinstance(ups, dict) else {}


def ai_view():
    return [{"name": name, "type": u.get("type", "custom"), "url": u.get("url", ""), "key": mask(u.get("key", "")),
             "context": u.get("context")} for name, u in sorted(ai_config().items())]


def ai_devbox_view():
    """What devbox may know: names, kinds and context sizes, no keys or addresses."""
    return {"upstreams": [{"name": name, "type": u.get("type", "custom"), "context": u.get("context")}
                          for name, u in sorted(ai_config().items())]}


def save_ai(body):
    name = str(body.get("name", "")).strip().lower()
    kind = str(body.get("type", ""))
    if not AI_NAME_RE.match(name):
        raise DeployError("ai_name")
    if kind not in AI_TYPES:
        raise DeployError("ai_type")
    default_url, needs_key = AI_TYPES[kind]
    url = (str(body.get("url") or "").strip() or default_url).rstrip("/")
    if url.endswith("/v1"):
        url = url[:-3]  # the relay adds v1/... itself
    if not AI_URL_RE.match(url):
        raise DeployError("ai_url")
    context = body.get("context")
    if context in (None, ""):
        context = None
    else:
        try:
            context = int(context)
        except (TypeError, ValueError):
            raise DeployError("ai_context")
        if not 2048 <= context <= 10_000_000:
            raise DeployError("ai_context")
    with ai_guard:
        cfg = {"upstreams": ai_config()}
        old = cfg["upstreams"].get(name, {})
        key = old.get("key", "") if body.get("key") is None else str(body["key"]).strip()  # null keeps, "" clears
        if needs_key is False:
            key = ""
        if needs_key and not key:
            raise DeployError("ai_key")
        cfg["upstreams"][name] = {"type": kind, "url": url, "key": key, "context": context}
        write_private(AI_FILE, json.dumps(cfg, indent=2))
    return ai_view()


def delete_ai(name):
    with ai_guard:
        cfg = {"upstreams": ai_config()}
        cfg["upstreams"].pop(name, None)
        write_private(AI_FILE, json.dumps(cfg, indent=2))
    return ai_view()


def on_tailnet(host):
    if host.endswith(".ts.net"):
        return True
    try:
        import ipaddress
        return ipaddress.ip_address(host) in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        return False


def ai_open(target, method, rest, query, headers, body):
    """Sends one request upstream; returns the open connection and response."""
    url = urlparse(target["url"])
    https = url.scheme == "https"
    host, port = url.hostname, url.port or (443 if https else 80)
    path = f"{url.path.rstrip('/')}/{rest}" + (f"?{query}" if query else "")
    send_headers = {k: v for k, v in headers.items() if k.lower() in AI_FORWARD}
    if target.get("key"):
        send_headers["Authorization"] = f"Bearer {target['key']}"
    if on_tailnet(host):
        proxy = urlparse(TS_PROXY)
        if https:
            conn = http.client.HTTPSConnection(proxy.hostname, proxy.port, timeout=AI_CONNECT_TIMEOUT)
            conn.set_tunnel(host, port)
        else:
            conn = http.client.HTTPConnection(proxy.hostname, proxy.port, timeout=AI_CONNECT_TIMEOUT)
            path = f"http://{host}:{port}{path}"  # absolute form: the proxy picks the tailnet host from it
    else:
        cls = http.client.HTTPSConnection if https else http.client.HTTPConnection
        conn = cls(host, port, timeout=AI_CONNECT_TIMEOUT)
    conn.connect()
    conn.sock.settimeout(AI_TIMEOUT)
    conn.request(method, path, body=body if method == "POST" else None, headers=send_headers)
    return conn, conn.getresponse()


def ai_test(name):
    target = ai_config().get(name)
    if not target:
        raise DeployError("ai_unknown")
    conn = None
    try:
        conn, res = ai_open(target, "GET", "v1/models", "", {"accept": "application/json"}, None)
        data = res.read(4 * 1024 * 1024)
        if res.status != 200:
            return {"ok": False, "error": f"HTTP {res.status}: {data[:200].decode('utf-8', 'replace')}"}
        models = (json.loads(data) or {}).get("data") or []
        return {"ok": True, "models": len(models)}
    except (OSError, ValueError, http.client.HTTPException) as err:
        return {"ok": False, "error": f"{type(err).__name__}: {err}"[:300]}
    finally:
        if conn:
            conn.close()


# ---------------------------------------------------------------- devbox API

class ApiHandler(BaseHTTPRequestHandler):
    server_version = "devdeck-deployer"

    def send(self, code, body, ctype="application/json"):
        data = (json.dumps(body, ensure_ascii=False, indent=2) if ctype == "application/json" else body).encode()
        self.send_response(code)
        self.send_header("Content-Type", f"{ctype}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        length = min(int(self.headers.get("Content-Length", 0) or 0), 8192)
        return json.loads(self.rfile.read(length) or b"{}")

    def handle_any(self, method):
        url = urlparse(self.path)
        path = url.path.rstrip("/")
        query = parse_qs(url.query)
        got = self.headers.get("Authorization", "")
        if not secrets.compare_digest(got.encode(), f"Bearer {TOKEN}".encode()):
            return self.send(401, {"error": "unauthorized"})
        if url.path.startswith("/ai/"):
            return self.ai_relay(method, url)
        try:
            if method == "GET" and path == "/ai":
                return self.send(200, ai_devbox_view())
            if method == "POST" and path == "/deploy":
                return self.send(200, deploy(str(self.body().get("project", ""))))
            if method == "GET" and path == "/apps":
                return self.send(200, list_apps())
            if method == "POST" and path == "/artifacts":
                body = self.body()
                return self.send(200, publish_artifact(str(body.get("project", "")), str(body.get("path", ""))))
            if method == "POST" and path == "/notify":
                return self.send(200, notify_from_devbox(self.body()))
            parts = path.split("/")
            if len(parts) == 4 and parts[1] == "apps":
                name, action = parts[2], parts[3]
                if method == "GET" and action == "logs":
                    return self.send(200, app_logs(name, query.get("tail", ["200"])[0]), "text/plain")
                if method == "GET" and action == "check":
                    return self.send(200, check_app(name, query.get("path", ["/"])[0]))
                if method == "POST" and action in ("stop", "start", "remove"):
                    return self.send(200, {"ok": True, "log": app_action(name, action)})
            return self.send(404, {"error": "not found"})
        except DeployError as e:
            return self.send(400, {"error": str(e)})
        except Exception as e:
            log("error:", repr(e))
            return self.send(500, {"error": "internal error, see ./devdeck.sh logs deployer on the server"})

    def ai_relay(self, method, url):
        started = time.time()
        name, _, rest = url.path[len("/ai/"):].partition("/")
        target = ai_config().get(name) if AI_NAME_RE.match(name) else None
        if not target or not AI_PATH_RE.match(rest) or ".." in rest:
            return self.send(404, {"error": {"message": f"unknown AI upstream or path: {name}/{rest}"}})
        if self.headers.get("Transfer-Encoding"):
            return self.send(411, {"error": {"message": "send a Content-Length"}})
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length > AI_MAX_BODY:
            return self.send(413, {"error": {"message": "request too large"}})
        body = self.rfile.read(length) if length else b""
        conn = None
        try:
            try:
                conn, res = ai_open(target, method, rest, url.query, self.headers, body)
            except (OSError, http.client.HTTPException) as err:
                log("ai", method, f"{name}/{rest}", "unreachable:", repr(err))
                return self.send(502, {"error": {"message": f"cannot reach AI upstream '{name}': {type(err).__name__}",
                                                 "type": "relay_error"}})
            # HTTP/1.0 reply without Content-Length: the body streams until the connection closes
            self.send_response(res.status, res.reason)
            for k, v in res.getheaders():
                if k.lower() not in AI_HOP:
                    self.send_header(k, v)
            self.send_header("Connection", "close")
            self.end_headers()
            while True:
                chunk = res.read1(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
            log("ai", method, f"{name}/{rest}", res.status, f"{time.time() - started:.1f}s")
        except (BrokenPipeError, ConnectionResetError):
            pass  # the client (opencode) went away, e.g. the user pressed Esc
        except (OSError, http.client.HTTPException) as err:
            log("ai", method, f"{name}/{rest}", "stream ended:", repr(err))
        finally:
            if conn:
                conn.close()
            self.close_connection = True

    def do_GET(self):
        self.handle_any("GET")

    def do_POST(self):
        self.handle_any("POST")

    def log_message(self, fmt, *args):
        if " /ai/" not in (fmt % args):  # relay requests are logged by ai_relay, without the noise
            log("api", fmt % args)


# ---------------------------------------------------------------- admin page

ADMIN_HOST_RE = re.compile(rf"^{re.escape(ADMIN_HOSTNAME)}\.[a-z0-9-]+\.ts\.net$")
STATIC_TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".png": "image/png"}
REFUSED_PAGE = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>devdeck admin</title><style>body{{font:16px/1.6 system-ui,sans-serif;background:#0b0b0f;color:#e4e4e7;padding:24px;max-width:640px}}
code{{background:#15151b;padding:2px 6px;border-radius:4px}}</style>
<h2>devdeck admin</h2>
<p>This device is not allowed yet. On the server, in the devdeck folder, run:</p>
<p><code>./devdeck.sh allow {ip}</code></p>
<p>この端末はまだ許可されていません。サーバーの devdeck フォルダで上のコマンドを実行してください。</p>
<p>此设备尚未获得许可。请在服务器的 devdeck 文件夹中运行上面的命令。</p>"""


def mask(value):
    return f"…{value[-6:]}" if value and len(value) > 10 else ("set" if value else "")


def notify_view():
    cfg = notify_config()
    ntfy, discord = cfg.get("ntfy") or {}, cfg.get("discord") or {}
    return {"lang": cfg.get("lang", "en"),
            "ntfy_url": ntfy.get("url", ""),  # a topic URL is shown in full so it can be checked
            "ntfy_token": mask(ntfy.get("token", "")),
            "discord_webhook": mask(discord.get("webhook", ""))}


def save_notify(body):
    cfg = notify_config()
    lang = body.get("lang")
    if lang in ("en", "ja", "zh"):
        cfg["lang"] = lang
    if "ntfy_url" in body:
        url = str(body["ntfy_url"]).strip()
        if url and not re.match(r"^https?://[^/\s]+/[A-Za-z0-9_-]{1,64}$", url):
            raise DeployError("ntfy_url")
        cfg.setdefault("ntfy", {})["url"] = url
    if body.get("ntfy_token") is not None:  # empty string clears it; null keeps it
        cfg.setdefault("ntfy", {})["token"] = str(body["ntfy_token"]).strip()
    if body.get("discord_webhook") is not None:
        hook = str(body["discord_webhook"]).strip()
        if hook and not re.match(r"^https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/\d+/[A-Za-z0-9_-]+$", hook):
            raise DeployError("discord_webhook")
        cfg["discord"] = {"webhook": hook}
    write_private(NOTIFY_FILE, json.dumps(cfg, indent=2))
    return notify_view()


def admin_state():
    return {"apps": list_apps(), "notify": notify_view(), "ai": ai_view(), "devices": read_devices(),
            "tailnet_devices": tailnet_devices(), "devdeck_url": f"https://{DEVDECK_HOSTNAME}.{tailnet()}/",
            "data_dir": DATA}


class AdminHandler(BaseHTTPRequestHandler):
    server_version = "devdeck-admin"

    def send(self, code, body, ctype="application/json", extra=None):
        data = body if isinstance(body, bytes) else (
            json.dumps(body, ensure_ascii=False) if ctype == "application/json" else body).encode()
        self.send_response(code)
        self.send_header("Content-Type", f"{ctype}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def guard(self, method):
        # tailscale serve (the only way in) sets these from the real connection; the device must be listed too
        host = self.headers.get("X-Forwarded-Host", "")
        client = self.headers.get("X-Forwarded-For")
        login = self.headers.get("Tailscale-User-Login")
        if not ADMIN_HOST_RE.match(host) or not login or client not in allowed_clients():
            log("admin refused", host, login, client)
            if ADMIN_HOST_RE.match(host) and login and client and method == "GET" and self.path == "/":
                self.send(403, REFUSED_PAGE.format(ip=client), "text/html")
            else:
                self.send(403, {"error": "forbidden"})
            return None
        if method != "GET" and self.headers.get("Origin") != f"https://{host}":
            self.send(403, {"error": "forbidden"})
            return None
        return login

    def body(self):
        length = min(int(self.headers.get("Content-Length", 0) or 0), 8192)
        return json.loads(self.rfile.read(length) or b"{}")

    def static(self, path):
        name = "index.html" if path in ("", "/") else path.lstrip("/")
        if not re.match(r"^[a-z0-9-]+\.(html|js|css|png)$", name):
            return self.send(404, {"error": "not found"})
        try:
            with open(os.path.join(ADMIN_STATIC, name), "rb") as f:
                data = f.read()
        except FileNotFoundError:
            return self.send(404, {"error": "not found"})
        return self.send(200, data, STATIC_TYPES[os.path.splitext(name)[1]])

    def handle_any(self, method):
        login = self.guard(method)
        if login is None:
            return
        path = urlparse(self.path).path.rstrip("/")
        try:
            if method == "GET" and not path.startswith("/api/"):
                return self.static(path)
            if method == "GET" and path == "/api/state":
                return self.send(200, admin_state())
            if method == "POST" and path == "/api/notify":
                return self.send(200, save_notify(self.body()))
            if method == "POST" and path == "/api/notify/test":
                results = notify(msg("test"), msg("test_body"), wait=True, click=admin_url())
                return self.send(200, {"results": results})
            if method == "POST" and path == "/api/ai":
                body = self.body()
                ai = save_ai(body)
                log("ai upstream", body.get("name"), "saved by", login)
                return self.send(200, {"ai": ai})
            if method == "POST" and re.match(r"^/api/ai/[a-z0-9-]+/(delete|test)$", path):
                name, action = path.split("/")[3:5]
                if action == "test":
                    return self.send(200, ai_test(name))
                log("ai upstream", name, "deleted by", login)
                return self.send(200, {"ai": delete_ai(name)})
            if method == "POST" and path == "/api/devices":
                body = self.body()
                ip, label = str(body.get("ip", "")).strip(), re.sub(r"[#\n\r]", " ", str(body.get("label", "")))[:60]
                if not IP_RE.match(ip):
                    raise DeployError("bad_ip")
                devices = [d for d in read_devices() if d["ip"] != ip]
                if body.get("allow", True):
                    devices.append({"ip": ip, "label": label.strip()})
                elif ip == self.headers.get("X-Forwarded-For"):
                    raise DeployError("self_remove")
                write_devices(devices)
                log("devices", "allow" if body.get("allow", True) else "remove", ip, "by", login)
                return self.send(200, {"devices": read_devices()})
            parts = path.split("/")
            if len(parts) == 5 and parts[1:3] == ["api", "apps"]:
                name, action = parts[3], parts[4]
                body = self.body() if method == "POST" else {}
                if method == "GET" and action == "secrets":
                    known_app(name)
                    return self.send(200, {"secrets": read_secrets(name)})
                if method == "GET" and action == "logs":
                    return self.send(200, {"logs": app_logs(name, 300)})
                if method == "POST" and action in ("approve", "unpublish"):
                    set_public(name, action == "approve")
                    return self.send(200, {"ok": True})
                if method == "POST" and action in ("stop", "start", "remove"):
                    if action == "remove" and body.get("confirm") != name:
                        raise DeployError("type_name")
                    app_action(name, action)
                    log("admin", action, name, "by", login)
                    return self.send(200, {"ok": True})
            return self.send(404, {"error": "not found"})
        except DeployError as e:
            return self.send(400, {"error": str(e)})
        except Exception as e:
            log("admin error:", repr(e))
            return self.send(500, {"error": "internal"})

    def do_GET(self):
        self.handle_any("GET")

    def do_POST(self):
        self.handle_any("POST")

    def address_string(self):
        return self.headers.get("X-Forwarded-For", "-") if hasattr(self, "headers") else "-"

    def log_message(self, fmt, *args):
        pass  # guard() logs refusals; actions are logged where they happen


class AbstractUnixServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


if __name__ == "__main__":
    os.makedirs(STACKS, exist_ok=True)
    os.makedirs(BUILDS, exist_ok=True)
    admin = AbstractUnixServer("\0devdeck-admin", AdminHandler)
    threading.Thread(target=admin.serve_forever, daemon=True).start()
    host, _, port = LISTEN.rpartition(":")
    log(f"deployer API on {LISTEN}, admin page on @devdeck-admin (https://{ADMIN_HOSTNAME}.<tailnet>.ts.net)")
    try:
        ensure_builder()
    except DeployError as err:
        log("build container not ready yet:", err)
    ThreadingHTTPServer((host, int(port)), ApiHandler).serve_forever()
