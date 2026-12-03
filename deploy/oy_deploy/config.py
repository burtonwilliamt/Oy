"""The operator's local config (never in the repo) and the two files each server gets.

Lookup: --config, $OY_DEPLOY_CONFIG, ./oy-deploy.toml, ~/.config/oy-deploy/config.toml.
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The repo's table list (server/murmur.toml); only its [tables.*] part is used.
TABLES = HERE.parents[1] / "server" / "murmur.toml"

# oy.example.toml's defaults; the local config overrides any of them.
LIMITS = {"accounts_per_ip_per_day": 10, "new_contacts_per_day": 20, "storage_per_user": 1 << 30}
MODULES = {"mail": True, "push": False, "attestation": False, "support": False, "diag": False, "killswitch": False}
# The hub's key files: copied from an existing node, passed to the hub as systemd credentials.
KEYS = {"hub.key": "YO_HUB_KEY_FILE", "server.cert": "YO_SERVER_CERT_FILE", "zk.params": "YO_ZK_PARAMS_FILE",
        "ohttp.key": "YO_OHTTP_KEY_FILE"}


# The files of an app every node has, beside hub.toml in a directory of the app's name (`[apps.NAME]` names them so
# by default): its server certificate (key id of its own under the network's trust root) and its zkgroup params.
APP_KEYS = ("server.cert", "zk.params")
# Keys of an app's section that name further files (push and attestation credentials), relative to /etc/yo.
APP_FILE_KEYS = {"push": ("apns_key_file", "fcm_service_account_file"),
                 "attestation": ("play_decrypt_key_file", "play_verify_key_file")}
APP_NAME = re.compile(r"^[a-z][a-z0-9-]{1,15}$")


@dataclass
class App:
    """An app the network serves: its section (the body of `[apps.NAME]`, from the app's repo: no secrets) and the
    local directory with its key files (never in a repo; sent to the nodes over SSH stdin)."""
    name: str
    section: str  # path to the app's section file, e.g. ../yo/server/oy-app.yo.toml
    keys: str  # local directory: server.cert, zk.params and the files the section names

    def table(self) -> dict:
        return tomllib.loads(Path(self.section).expanduser().read_text())

    def files(self) -> list[str]:
        """The key files this app's nodes need, relative to its key directory."""
        table = self.table()
        names = list(APP_KEYS)
        for sub, keys in APP_FILE_KEYS.items():
            for key in keys:
                value = table.get(sub, {}).get(key)
                if value:
                    names.append(str(Path(value).relative_to(self.name)) if value.startswith(self.name + "/")
                                 else value)
        return names


@dataclass
class Node:
    id: str
    zone: str
    ssh: str  # user@host, or "local" for the dev cluster on this machine
    mesh: str = ""  # host:port the other nodes dial; default "<id>:<mesh_port>" (MagicDNS)
    listen: str = "127.0.0.1:8080"
    mesh_listen: str = ""  # default 0.0.0.0:<mesh_port>; the firewall keeps it to the tailnet
    reboot: str = ""  # HH:MM local time; default staggered by position, so nodes never reboot together
    etc: str = "/etc/yo"
    data: str = "/var/lib/yo"
    bin: str = "/opt/yo/oy"
    run_as: str = "yo"  # "" runs mesh commands as the SSH user (dev cluster)

    @property
    def sudo(self) -> bool:
        """Remote steps need root: sudo unless the login is root (or the local dev cluster)."""
        return self.ssh != "local" and "@" in self.ssh and not self.ssh.startswith("root@")


@dataclass
class Settings:
    nodes: list[Node] = field(default_factory=list)
    mesh_port: int = 7400
    voters: int = 3
    binary: str = "target/release/oy"
    tables: str = str(TABLES)
    timezone: str = "UTC"
    tailscale_tags: str = ""  # e.g. "tag:oy-deploy"
    public_ssh: bool = True  # False: SSH only over the tailnet once it is up
    limits: dict = field(default_factory=lambda: dict(LIMITS))
    modules: dict = field(default_factory=lambda: dict(MODULES))
    apps: list[App] = field(default_factory=list)

    def node(self, ident: str) -> Node:
        for n in self.nodes:
            if ident in (n.id, n.ssh):
                return n
        raise SystemExit(f"oy-deploy: no node {ident!r} in the config")


ID = re.compile(r"^hub-([0-9]|[1-9][0-9]{1,2}|10[01][0-9]|102[0-3])$")
HHMM = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


def config_path(arg: str | None) -> Path | None:
    if arg:
        return Path(arg).expanduser() if Path(arg).expanduser().is_file() else None
    for p in (os.environ.get("OY_DEPLOY_CONFIG"), "oy-deploy.toml", "~/.config/oy-deploy/config.toml"):
        if p and Path(p).expanduser().is_file():
            return Path(p).expanduser()
    return None


def load(arg: str | None = None) -> Settings:
    path = config_path(arg)
    if arg and not path:
        raise SystemExit(f"oy-deploy: {arg}: not found")
    return parse(tomllib.loads(path.read_text()) if path else {})


def parse(raw: dict) -> Settings:
    raw = dict(raw)
    nodes = [Node(**n) for n in raw.pop("node", [])]
    apps = [App(**a) for a in raw.pop("app", [])]
    s = Settings(**{k: v for k, v in raw.items() if k not in ("limits", "modules")})
    s.limits.update(raw.get("limits", {}))
    s.modules.update(raw.get("modules", {}))
    for a in apps:
        if not APP_NAME.match(a.name):
            raise SystemExit(f"oy-deploy: app {a.name!r}: 2 to 16 of a-z, 0-9 and -, a letter first")
        if any(b.name == a.name for b in s.apps):
            raise SystemExit(f"oy-deploy: app {a.name}: named twice")
        s.apps.append(a)
    if s.apps:
        # Push and attestation are each app's then ([apps.NAME.push], [apps.NAME.attestation]): the server refuses
        # them outside.
        s.modules["push"] = False
        s.modules["attestation"] = False
    for n in nodes:
        fill(s, n, len(s.nodes))
        s.nodes.append(n)
    return s


def fill(s: Settings, n: Node, index: int) -> Node:
    """Check a node and set its derived defaults; `index` is its place in the mesh."""
    if not ID.match(n.id):
        raise SystemExit(f"oy-deploy: node id {n.id!r}: expected hub-0 to hub-1023")
    if not re.match(r"^[a-z0-9-]+$", n.zone):
        raise SystemExit(f"oy-deploy: {n.id}: zone {n.zone!r}: lowercase letters, digits, dashes")
    n.mesh = n.mesh or f"{n.id}:{s.mesh_port}"
    n.mesh_listen = n.mesh_listen or f"0.0.0.0:{s.mesh_port}"
    if not n.reboot:
        minutes = (3 * 60 + 20 * index) % (24 * 60)  # 03:00, 03:20, 03:40, ...
        n.reboot = f"{minutes // 60:02d}:{minutes % 60:02d}"
    if not HHMM.match(n.reboot):
        raise SystemExit(f"oy-deploy: {n.id}: reboot {n.reboot!r}: expected HH:MM")
    return n


def toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(v, list):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    raise TypeError(f"no TOML for {v!r}")


def hub_toml(s: Settings, n: Node) -> str:
    """hub.toml: Oy only (listen, limits, modules), and each app's [apps.NAME] as its section says."""
    out = ["# Written by oy-deploy; beside murmur.toml.", f"listen = {toml_value(n.listen)}", "", "[limits]"]
    out += [f"{k} = {toml_value(v)}" for k, v in s.limits.items()]
    for module, on in s.modules.items():
        out += ["", f"[{module}]", f"enabled = {toml_value(bool(on))}"]
    for app in s.apps:
        out += app_toml(app.name, app.table())
    return "\n".join(out) + "\n"


def app_toml(name: str, table: dict) -> list[str]:
    """An app's section as `[apps.NAME]` lines: its values, then each sub-table (`[apps.NAME.push]`, ...)."""
    out = ["", f"[apps.{name}]"]
    out += [f"{k} = {toml_value(v)}" for k, v in table.items() if not isinstance(v, dict)]
    for sub, values in table.items():
        if isinstance(values, dict):
            out += ["", f"[apps.{name}.{sub}]"]
            out += [f"{k} = {toml_value(v)}" for k, v in values.items()]
    return out


def tables(path: str) -> str:
    text = Path(path).read_text()
    start = text.find("[tables.")
    if start < 0:
        raise SystemExit(f"oy-deploy: {path}: no [tables.*]")
    # Keep a comment line directly above the first table.
    head = text[:start].rstrip("\n").rsplit("\n", 1)
    if len(head) == 2 and head[1].startswith("#"):
        start -= len(head[1]) + 1
    return text[start:].strip("\n") + "\n"


def murmur_toml(s: Settings, n: Node, peers: list[Node]) -> str:
    """murmur.toml: [node] for this server, [cluster] with the others as seeds, then the shared tables."""
    node = {
        "id": n.id,
        "zone": n.zone,
        "listen": n.mesh_listen,
        "data_dir": f"{n.data}/murmur",
        "key": "node.key",
    }
    seeds = [p.mesh for p in peers if p.id != n.id]
    out = ["# Written by oy-deploy; only [node] differs between servers.", "[node]"]
    out += [f"{k} = {toml_value(v)}" for k, v in node.items()]
    out += ["", "[cluster]", f"voters = {s.voters}", f"seeds = {toml_value(seeds)}", ""]
    return "\n".join(out) + "\n" + tables(s.tables)


def unit(n: Node) -> str:
    """The systemd unit: the hub as user yo, keys as credentials, state in StateDirectory."""
    creds = "\n".join(f"LoadCredential={k}:{n.etc}/{k}" for k in KEYS)
    env = " ".join(f"{var}=%d/{k}" for k, var in KEYS.items())
    return f"""[Unit]
Description=Oy, a Murmur node (oy-deploy)
After=network-online.target tailscaled.service
Wants=network-online.target

[Service]
User={n.run_as or "root"}
ExecStart={n.bin} --config {n.etc}/hub.toml
EnvironmentFile=-/run/oy-deploy/join.env
Environment=YO_DB={n.data}/yo-hub.sqlite YO_BLOB_DIR={n.data}/blobs
Environment={env}
{creds}
StateDirectory=yo
UMask=0077
Restart=always
RestartSec=2
# 78: Murmur refused this node for good (an older copy of its data dir, removed, a key whose disk is gone). Starting
# again asks the mesh the same every two seconds; the operator has to act (journalctl says what).
RestartPreventExitStatus=78
TimeoutStopSec=60
LimitNOFILE=65536
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
RestrictNamespaces=yes
LockPersonality=yes
MemoryDenyWriteExecute=yes
SystemCallArchitectures=native
SystemCallFilter=@system-service

[Install]
WantedBy=multi-user.target
"""
