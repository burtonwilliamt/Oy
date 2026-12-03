"""The plans: lists of idempotent shell snippets, each run on one node over SSH.

A step's stdin is ("text", str), ("file", path), ("secret", name) or ("value", name): a secret comes from the
operator (never written to disk), a value from an earlier step's captured output; ("lines", [(kind, name), ...])
is several of those, one per line. Nothing secret is ever part of a command line.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass
from pathlib import Path

from .config import (
    BACKUP_SCRIPT,
    ENV_FILE,
    KEYS,
    LEGACY_APP_FILES,
    LEGACY_CREDENTIALS,
    LEGACY_ENV,
    LEGACY_KEYS,
    LEGACY_UNIT,
    SERVICE_UNIT,
    App,
    Node,
    Settings,
    backup_units,
    hub_toml,
    murmur_toml,
    trust,
    unit,
)

SERVICE = "oy"


@dataclass
class Step:
    phase: str
    title: str
    node: Node
    script: str = ""
    stdin: tuple[str, object] | None = None
    capture: str | None = None  # keep stdout under this name (in memory only)
    wait: str | None = None  # "online", "sync" or "media": poll the node's status until done


def q(s: str) -> str:
    return shlex.quote(s)


def mesh_cmd(n: Node, *args: str) -> str:
    """A command to the node's running hub (its Murmur admin socket), as the hub's user."""
    env = f"env YO_CONFIG={q(n.etc + '/hub.toml')} MURMUR_CONFIG={q(n.etc + '/murmur.toml')}"
    user = f"runuser -u {q(n.run_as)} -- " if n.run_as else ""
    return f"{user}{env} {q(n.bin)} " + " ".join(q(a) for a in args)


def status_script(n: Node) -> str:
    """One JSON line: {"healthy": bool, "status": <the hub's own `status --json`, or {}>}."""
    return f"""s=$({mesh_cmd(n, "status", "--json")} 2>/dev/null) || s='{{}}'
[ -n "$s" ] || s='{{}}'
h=false; curl --noproxy '*' -fsS --max-time 2 http://{n.listen}/ >/dev/null 2>&1 && h=true
printf '{{"healthy":%s,"status":%s}}\\n' "$h" "$s"
"""


def put(path: str, mode: str = "0640", group: str = "yo") -> str:
    return f"install -D -m {mode} -o root -g {group} /dev/stdin {q(path)}"


# --- add: a bare Ubuntu server, end to end -----------------------------------------------------------------------

def base(s: Settings, n: Node) -> list[Step]:
    packages = f"""export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -yq curl ca-certificates ufw unattended-upgrades jq
apt-get purge -yq snapd >/dev/null 2>&1 || true
timedatectl set-timezone {q(s.timezone)}
"""
    users = f"""id -u yo >/dev/null 2>&1 || useradd --system --home-dir {q(n.data)} --shell /usr/sbin/nologin yo
install -d -m 0755 {q(n.bin.rsplit('/', 1)[0])}
install -d -m 0750 -o root -g yo {q(n.etc)}
"""
    ssh = """cat > /etc/ssh/sshd_config.d/05-oy-deploy.conf <<'EOF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin prohibit-password
EOF
sshd -t && systemctl reload ssh
"""
    public = "ufw allow 22/tcp" if s.public_ssh or not s.tailscale else "ufw delete allow 22/tcp >/dev/null 2>&1 || true"
    if s.tailscale:
        mesh = "ufw allow in on tailscale0\nufw allow 41641/udp"
    else:  # the mesh port from the other nodes' mesh hosts only (Murmur: mutual TLS by node key on top)
        hosts = sorted({p.mesh.rsplit(":", 1)[0] for p in s.nodes if p.id != n.id})
        mesh = "\n".join(f"ufw allow proto tcp from {q(h)} to any port {s.mesh_port}" for h in hosts) or "true"
    firewall = f"""ufw default deny incoming
ufw default allow outgoing
{mesh}
{public}
ufw --force enable
"""
    upgrades = f"""cat > /etc/apt/apt.conf.d/52oy-deploy <<'EOF'
Unattended-Upgrade::Origins-Pattern {{ "origin=*"; }};
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "{n.reboot}";
EOF
printf 'APT::Periodic::Update-Package-Lists "1";\\nAPT::Periodic::Unattended-Upgrade "1";\\n' \\
  > /etc/apt/apt.conf.d/20auto-upgrades
systemctl enable --now unattended-upgrades
"""
    return [
        Step("base", "packages", n, packages),
        Step("base", "user yo and directories", n, users),
        Step("base", "SSH by key only", n, ssh),
        Step("base", "firewall: tailnet only" if s.tailscale else "firewall: mesh port from the nodes only", n, firewall),
        Step("base", f"unattended upgrades, reboot at {n.reboot}", n, upgrades),
    ]


def tailscale(s: Settings, n: Node) -> list[Step]:
    if not s.tailscale:
        return []
    tags = f" --advertise-tags={q(s.tailscale_tags)}" if s.tailscale_tags else ""
    install = "command -v tailscale >/dev/null || curl -fsSL https://tailscale.com/install.sh | sh\n"
    up = f"""if tailscale status >/dev/null 2>&1; then echo "tailscale already up"; cat >/dev/null; exit 0; fi
f=$(mktemp -p /run); trap 'rm -f "$f"' EXIT
cat > "$f"
tailscale up --auth-key="file:$f" --hostname={q(n.id)}{tags}
"""
    return [
        Step("tailscale", "install", n, install),
        Step("tailscale", "up", n, up, stdin=("secret", "tailscale-auth-key")),
    ]


def node_files(s: Settings, n: Node, peers: list[Node], binary: str) -> list[Step]:
    return [
        Step("node", "hub binary", n, f"cat > {q(n.bin + '.new')}\nchmod 0755 {q(n.bin + '.new')}\n"
             f"mv -f {q(n.bin + '.new')} {q(n.bin)}\n", stdin=("file", binary)),
        Step("node", "hub.toml", n, put(f"{n.etc}/hub.toml"), stdin=("text", hub_toml(s, n))),
        Step("node", "murmur.toml", n, put(f"{n.etc}/murmur.toml"),
             stdin=("text", murmur_toml(s, n, peers))),
        Step("node", "systemd unit", n, put(f"/etc/systemd/system/{n.service}.service", "0644", "root")
             + f"\nsystemctl daemon-reload\nsystemctl enable {n.service}\n", stdin=("text", unit(n, s))),
    ]


def copy_value(src: Node, n: Node, name: str, read: str, write_path: str, mode: str, group: str,
               optional: bool = False) -> list[Step]:
    """A secret from `src` to `n` through memory: `read` prints it on src (base64 here), never shown or logged."""
    absent = "exit 0" if optional else f"echo {q(name + ': missing on ' + src.id)} >&2; exit 1"
    write = f"""v=$(cat)
if [ -z "$v" ]; then {absent}; fi
printf '%s' "$v" | base64 -d | {put(write_path, mode, group)}
"""
    return [Step("node", f"read {name}", src, read, capture=f"key:{name}"),
            Step("node", f"write {name}", n, write, stdin=("value", f"key:{name}"))]


def read_file(path: str, optional: bool = False) -> str:
    """Prints a file base64, or nothing for an optional one that is not there."""
    if optional:
        return f"if [ -f {q(path)} ]; then base64 -w0 {q(path)}; fi\n"
    return f"base64 -w0 {q(path)}\n"


def server_files(s: Settings, src: Node, n: Node) -> list[Step]:
    """oy.env and the further credentials (root only), from an existing node."""
    out = copy_value(src, n, ENV_FILE, read_file(f"{src.etc}/{ENV_FILE}", True), f"{n.etc}/{ENV_FILE}", "0600",
                     "root", optional=True)
    for c in s.credentials:
        out += copy_value(src, n, c, read_file(f"{src.etc}/{c}"), f"{n.etc}/{c}", "0600", "root")
    return out


def keys(src: Node, n: Node) -> list[Step]:
    """The hub's keys, from the existing node straight to the new one (held in memory, never on the operator's disk)."""
    out = []
    for k in KEYS:
        out.append(Step("node", f"read {k}", src, f"base64 -w0 {q(src.etc + '/' + k)}", capture=f"key:{k}"))
        out.append(Step("node", f"write {k}", n, f"base64 -d | {put(n.etc + '/' + k, '0600', 'root')}",
                        stdin=("value", f"key:{k}")))
    return out


def app_keys(s: Settings, src: Node, n: Node) -> list[Step]:
    """Each app's key files, from the existing node to the new one, as the hub's keys (in memory only)."""
    out = []
    for app in s.apps:
        for name in app.files():
            path = f"{app.name}/{name}"
            out.append(Step("node", f"read {path}", src, f"base64 -w0 {q(src.etc + '/' + path)}", capture=f"key:{path}"))
            out.append(Step("node", f"write {path}", n, f"base64 -d | {put(n.etc + '/' + path)}",
                            stdin=("value", f"key:{path}")))
    return out


# A lost or restored node never comes back: it is removed (`oy remove NAME` on a member) and joins anew with a NEW
# key and an EMPTY data dir. The hub refuses the rest at start (exit 78); the join refuses it before asking for anything.
REFUSE_JOIN = "refused: {why}; remove the old member (oy remove {id} on another node), delete {state} entirely " \
    "(node.key included) and add the node again"

# The operator's machine, where a join authorization is signed with the operator key (from the password manager,
# held in memory): never a server.
OPERATOR = Node(id="operator", zone="-", ssh="local", run_as="")


def node_key(n: Node) -> str:
    """The new node's Murmur key, made on it (`oy node-key new`, as the hub's user): its key id on stdout. A key there
    already (a join tried before) is kept; if it was a member's (a lost disk with the key kept), the mesh's leader
    refuses the join ("was a member") and the hub exits 78."""
    state = f"{n.data}/murmur"
    refuse = lambda why: q(REFUSE_JOIN.format(why=why, id=n.id, state=state))  # noqa: E731
    owner = f" -o {q(n.run_as)} -g {q(n.run_as)}" if n.run_as else ""
    return f"""for m in {q(state + '/restored-from-backup')} {q(n.data + '/restored-from-backup')}; do
  if [ -e "$m" ]; then echo {refuse("the data dir was restored from a backup")} >&2; exit 78; fi
done
install -d -m 0750{owner} {q(n.data)}
if [ -e {q(state + '/node.key')} ]; then {mesh_cmd(n, "node-key", "public")}; else {mesh_cmd(n, "node-key", "new")}; fi
"""


def contact(src: Node) -> str:
    """`HOST:PORT=KEYID` of the member to join through: its mesh address and its key id from its running hub."""
    return f"""s=$({mesh_cmd(src, "status", "--json")}) || {{ echo {q("refused: no status from " + src.id)} >&2; exit 1; }}
k=$(printf '%s' "$s" | jq -r '.key_id // empty')
[ -n "$k" ] || {{ echo {q("refused: " + src.id + " names no key id (a hub before Murmur's join authorizations?)")} >&2; exit 1; }}
printf '%s=%s\\n' {q(src.mesh)} "$k"
"""


def sign(s: Settings, n: Node) -> str:
    """On the operator's machine: a join authorization for the new node's key, signed with the operator key (stdin's
    first line; then the node's key id and the contact). `--pin`: only an operator key the mesh pins signs."""
    oy = q(s.local_binary or s.binary)
    pins = "".join(f" --pin {q(p)}" for p in s.operator_keys)
    return f"""IFS= read -r op; IFS= read -r node; IFS= read -r via
printf '%s\\n' "$op" | {oy} authorize --operator-key - --node-pub "$node" --name {q(n.id)} --mesh {q(s.mesh_name)} \\
  --via "$via" --valid {q(s.authorization_valid)}{pins}
"""


def join(s: Settings, src: Node, n: Node) -> list[Step]:
    """The new node makes its key; the operator's machine signs a join authorization for exactly that key (operator
    key from the password manager, in memory), through `src`; the authorization goes to the new node over SSH
    stdin (/run/oy-deploy/join.env, YO_MURMUR_JOIN) and the hub joins with it."""
    trust(s)
    state = f"{n.data}/murmur"
    start = f"""if [ -e {q(state + '/synchronized.db')} ] && [ -e {q(n.data + '/murmur.last-run')} ]; then
  echo "already a member"; cat >/dev/null; systemctl start {n.service}; exit 0
fi
install -d -m 0700 /run/oy-deploy
umask 077; {{ printf 'YO_MURMUR_JOIN='; cat; echo; }} > /run/oy-deploy/join.env
systemctl restart {n.service}
"""
    return [
        Step("join", f"node key on {n.id}", n, node_key(n), capture="node-key"),
        Step("join", f"contact: {src.id}'s address and key id", src, contact(src), capture="contact"),
        Step("join", "sign the join authorization (here, operator key)", OPERATOR, sign(s, n),
             stdin=("lines", [("secret", "operator-key"), ("value", "node-key"), ("value", "contact")]),
             capture="authorization"),
        Step("join", f"join on {n.id}", n, start, stdin=("value", "authorization")),
        Step("online", "bring online", n, wait="online"),
        Step("online", "drop the used authorization", n, "rm -f /run/oy-deploy/join.env\n"),
        Step("sync", "main sync", n, wait="sync"),
        Step("media", "media distribution", n, wait="media"),
    ]


def copies_no_data_dir(plan: list[Step], new: Node) -> list[Step]:
    """A node's Murmur state (its data dir, node.key in it) is its own: a copy is a second node with the same
    identity, or an older copy of the first. Refuses a plan with any step that reads another node's data dir or
    node.key, or that writes a node.key."""
    for st in plan:
        text = st.script + (st.stdin[1] if st.stdin and st.stdin[0] == "text" else "")
        if st.node.id != new.id and (st.node.data in text or "node.key" in text):
            raise ValueError(f"refused: step '{st.title}' on {st.node.id} would copy a node's Murmur state")
    if any("node.key" in k for k in KEYS):
        raise ValueError("refused: node.key is the node's own, never copied from another")
    return plan


def add_plan(s: Settings, src: Node, n: Node, binary: str) -> list[Step]:
    peers = [p for p in s.nodes if p.id != n.id] + [n]
    plan = base(s, n) + tailscale(s, n) + node_files(s, n, peers, binary) + keys(src, n) + app_keys(s, src, n)
    plan += server_files(s, src, n)
    if not s.tailscale:  # the members' firewalls admit the new node's mesh host before it dials them
        host = q(n.mesh.rsplit(":", 1)[0])
        # A node of the config not provisioned yet has no firewall: its own base step admits every listed node.
        plan += [Step("join", f"firewall on {p.id}: mesh port from {n.id}", p,
                      f"if command -v ufw >/dev/null; then ufw allow proto tcp from {host} to any port {s.mesh_port}; fi\n")
                 for p in s.nodes if p.id != n.id]
    plan += join(s, src, n)
    plan += backup_plan(s, n) if s.backup else []
    return copies_no_data_dir(plan, n)


# --- found: the first node of a new network, from a server from before Oy (Yo's single hub) -------------------

def legacy_read(legacy: Node, source: tuple[str, str], optional: bool = False) -> str:
    """The script that prints one legacy secret base64 on the legacy server, writing nothing there."""
    kind, name = source
    if kind == "file":
        return read_file(f"{legacy.etc}/{name}", optional)
    return f"""python3 -I - {q(name)} {q(legacy.etc + '/hub.env')} <<'EOF'
import base64, sys
var, path = sys.argv[1:]
value = None
for line in open(path):
    line = line.strip()
    if line.startswith(var + "="):
        value = line[len(var) + 1:]
if value and len(value) >= 2 and value[0] == value[-1] and value[0] in "\\"'":
    value = value[1:-1]
if value:
    sys.stdout.write(base64.b64encode(value.encode()).decode())
EOF
"""


def legacy_env(legacy: Node, whole: bool = True) -> str:
    """oy.env from the legacy hub.env, nothing written there. whole (the legacy configuration): every line, its
    credential paths turned from the legacy unit's to this one's. Else (with [[app]]): the server's lines only."""
    env = q(legacy.etc + "/hub.env")
    if whole:
        old, new = f"/run/credentials/{LEGACY_UNIT}/", f"/run/credentials/{SERVICE_UNIT}/"
        return f"sed 's#{old}#{new}#g' {env} | base64 -w0\n"
    names = "|".join(LEGACY_ENV)
    return f"{{ grep -E '^({names})=' {env} || true; }} | base64 -w0\n"


def found_plan(s: Settings, legacy: Node, n: Node, binary: str) -> list[Step]:
    """A bare server made the first node of a new network from a legacy hub: base, tailscale, the hub's files (no
    seeds: `oy migrate` takes only a first node), every key and the server's settings from the legacy /etc/yo, and an
    empty data dir. It starts nothing: the data comes next (`oy migrate`), then `systemctl start oy`."""
    trust(s)  # the operator keys pinned from the start: every later node joins with an authorization they sign
    plan = base(s, n) + tailscale(s, n) + node_files(s, n, [n], binary)
    for name, source in LEGACY_KEYS.items():
        plan += copy_value(legacy, n, name, legacy_read(legacy, source), f"{n.etc}/{name}", "0600", "root")
    for app in s.apps:
        for fname, key in app.named_files():
            if key not in LEGACY_APP_FILES:
                raise SystemExit(f"oy-deploy found: {app.name}: no legacy source for {key}")
            plan += copy_value(legacy, n, f"{app.name}/{fname}", legacy_read(legacy, LEGACY_APP_FILES[key]),
                               f"{n.etc}/{app.name}/{fname}", "0640", "yo")
    for name in s.credentials:
        plan += copy_value(legacy, n, name, legacy_read(legacy, LEGACY_CREDENTIALS[name]), f"{n.etc}/{name}", "0600",
                           "root")
    plan += copy_value(legacy, n, ENV_FILE, legacy_env(legacy, whole=not s.apps), f"{n.etc}/{ENV_FILE}", "0600",
                       "root")
    state = f"{n.data}/murmur"
    plan.append(Step("node", "empty data dir", n, f"""if [ -e {q(state)} ]; then
  echo {q('refused: ' + state + ' exists; a first node starts from an empty one')} >&2; exit 1
fi
install -d -m 0750 -o yo -g yo {q(n.data)}
"""))
    return plan


# --- backup: hourly, encrypted to the operator, off the server (OPERATING.md, Backups) -------------------------

# Files of a backup's etc/ that a restored node gets anew instead: written for the new node (hub.toml, murmur.toml)
# or by `backup install` from the config.
RESTORE_SKIP = {"hub.toml", "murmur.toml", "backup.env", "backup.age-recipients", "rclone.conf"}


OFFSITE_CONF = "offsite-rclone-conf"


def backup_plan(s: Settings, n: Node) -> list[Step]:
    """oy-backup on a node: age, zstd and rclone, the script, the operator's public key, the remote's settings and
    credentials (over SSH stdin), the service and its timer (enabled). The node's private data never leaves it
    unencrypted; the key to read a backup is never on it."""
    b = s.backup
    if b is None:
        raise SystemExit("oy-deploy backup: no [backup] in the config")
    service, timer = backup_units(n, b)
    bin_dir = n.bin.rsplit("/", 1)[0]
    tools = "age zstd" + ("" if b.local and not b.offsite else " rclone") + (" python3" if b.offsite else "")
    plan = [
        Step("backup", f"packages: {tools.replace(' ', ', ')}", n,
             "export DEBIAN_FRONTEND=noninteractive\n"
             + " && ".join(f"command -v {t} >/dev/null" for t in tools.split())
             + f" || {{ apt-get update -q; apt-get install -yq {tools}; }}\n"),
        Step("backup", "oy-backup script", n, f"install -D -m 0755 -o root -g root /dev/stdin {q(bin_dir + '/oy-backup')}\n",
             stdin=("file", str(BACKUP_SCRIPT))),
        Step("backup", "the operator's public key", n, put(f"{n.etc}/backup.age-recipients", "0644", "root"),
             stdin=("file", str(Path(b.recipients).expanduser()))),
    ]
    if b.offsite:  # the off-site remote's credentials: from the operator's command, over SSH stdin, root only
        plan.append(Step("backup", "the off-site remote's credentials (rclone.conf)", n,
                         put(f"{n.etc}/rclone.conf", "0600", "root"), stdin=("secret", OFFSITE_CONF)))
    elif b.local:  # kept on the node for the pull: no remote, no credentials on the node
        plan.append(Step("backup", "no remote credentials on the node", n, f"rm -f {q(n.etc + '/rclone.conf')}\n"))
    elif b.rclone_conf:
        plan.append(Step("backup", "the remote's credentials (rclone.conf)", n, put(f"{n.etc}/rclone.conf", "0600", "root"),
                         stdin=("file", str(Path(b.rclone_conf).expanduser()))))
    plan += [
        Step("backup", "backup.env", n, put(f"{n.etc}/backup.env", "0600", "root"), stdin=("text", b.env(n))),
        Step("backup", f"{n.service}-backup.service", n, put(f"/etc/systemd/system/{n.service}-backup.service", "0644", "root"),
             stdin=("text", service)),
        Step("backup", f"{n.service}-backup.timer, enabled", n,
             put(f"/etc/systemd/system/{n.service}-backup.timer", "0644", "root")
             + f"\nsystemctl daemon-reload\nsystemctl enable --now {n.service}-backup.timer\n", stdin=("text", timer)),
    ]
    return plan


def backup_now(n: Node) -> list[Step]:
    """One backup now, waited for; prints what it uploaded."""
    return [Step("backup", "a backup now", n,
                 f"systemctl start {n.service}-backup.service\ncat {q(n.data + '/backup/last.json')}\n")]


def backup_list_script(n: Node, out: str) -> str:
    """The node's backups kept for the pull: one line each, `SIZE NAME`, oldest first (nothing when there are none)."""
    return f"find {q(out)} -maxdepth 1 -name 'oy-*.tar.zst.age' -printf '%s %f\\n' 2>/dev/null | sort -k2 || true\n"


def backup_status_script(n: Node) -> str:
    return f"cat {q(n.data + '/backup/last.json')} 2>/dev/null || echo '{{}}'\n"


def restore_plan(s: Settings, n: Node, backup: Path, snapshot_tar: str, binary: str) -> list[Step]:
    """A NEW first node from a backup (decrypted by the operator: `backup/etc`, `backup/snapshot`): base, its own files
    (a new id, no seeds), the keys and credentials of the backup, then `oy backup export` and `oy migrate` into an empty
    data dir (a new node.key, a new mesh), started. The snapshot never becomes a data dir (Murmur: a restored data dir
    never rejoins as the old node)."""
    plan = base(s, n) + tailscale(s, n) + node_files(s, n, [n], binary)
    etc = backup / "etc"
    if not (etc / "hub.key").is_file() or not (backup / "snapshot" / "app.db").is_file():
        raise SystemExit(f"oy-deploy restore: {backup}: expected etc/ and snapshot/ (a decrypted backup, `backup fetch`)")
    for f in sorted(p for p in etc.rglob("*") if p.is_file()):
        rel = f.relative_to(etc).as_posix()
        if rel in RESTORE_SKIP:
            continue
        # The hub's keys and credentials (LoadCredential) are root's; an app's files (etc/NAME/...) the hub reads.
        mode, group = ("0600", "root") if "/" not in rel else ("0640", "yo")
        plan.append(Step("node", f"from the backup: {rel}", n, put(f"{n.etc}/{rel}", mode, group), stdin=("file", str(f))))
    state, work = f"{n.data}/murmur", f"{n.data}/restore"
    as_yo = f"runuser -u {q(n.run_as)} --" if n.run_as else ""
    plan.append(Step("restore", "empty data dir", n, f"""if [ -e {q(state)} ]; then
  echo {q('refused: ' + state + ' exists; a restore makes a new first node from an empty one')} >&2; exit 1
fi
install -d -m 0750 -o yo -g yo {q(n.data)}
"""))
    plan.append(Step("restore", "upload the snapshot, export, oy migrate (a new node.key, a new mesh)", n, f"""rm -rf {q(work)}
install -d -m 0700 -o yo -g yo {q(work)}
tar -x -C {q(work)}
chown -R yo:yo {q(work)}
{as_yo} {q(n.bin)} backup export {q(work + '/snapshot')} {q(work + '/export')}
{as_yo} env MURMUR_CONFIG={q(n.etc + '/murmur.toml')} {q(n.bin)} migrate --from {q(work + '/export/yo-hub.sqlite')}
rm -rf {q(work)}
""", stdin=("file", snapshot_tar)))
    plan += [Step("restore", "start", n, f"systemctl start {n.service}\n"), Step("online", "bring online", n, wait="online")]
    plan += backup_plan(s, n) if s.backup else []
    return plan


# --- apps: their sections and keys on every node, then a reload, one node at a time -----------------------------

STAGED = ".new"


def app_files(n: Node, app: App, staged: str = "") -> list[Step]:
    """An app's key files from the operator's key directory to the node (over SSH stdin, never a command line), each
    beside its place with `staged` appended (`apps_plan`), or in place."""
    out = []
    for name in app.files():
        local = str(Path(app.keys).expanduser() / name)
        target = f"{n.etc}/{app.name}/{name}{staged}"
        out.append(Step("apps", f"{app.name}/{name}", n, put(target), stdin=("file", local)))
    return out


def reload_staged(n: Node, targets: list[str]) -> str:
    """Moves the staged files (`<target>.new`) into place and runs `oy reload`. Refused (a section or key that does
    not check, a change a reload never makes), every target goes back to what it was, so the node's next start (a
    restart, the nightly reboot) reads the configuration it serves, never the refused one; exit 1."""
    files = " ".join(q(t) for t in targets)
    return f"""for f in {files}; do
  [ -e "$f{STAGED}" ] || {{ echo "refused: $f{STAGED} is missing" >&2; exit 1; }}
done
for f in {files}; do
  if [ -e "$f" ]; then mv -f "$f" "$f.prev"; else rm -f "$f.prev"; : > "$f.none"; fi
  mv -f "$f{STAGED}" "$f"
done
if out=$({mesh_cmd(n, "reload")}); then
  for f in {files}; do rm -f "$f.prev" "$f.none"; done
  printf '%s\\n' "$out"
else
  for f in {files}; do
    if [ -e "$f.none" ]; then rm -f "$f" "$f.none"; else mv -f "$f.prev" "$f"; fi
  done
  echo "refused: oy reload on {n.id}; its files are as before" >&2
  exit 1
fi
"""


def apps_plan(s: Settings, n: Node) -> list[Step]:
    """The apps of the config onto one node: their key files and hub.toml with their sections, each staged beside its
    place, then into place and `oy reload` in one step (`reload_staged`: a section that does not check is refused
    there, the old files come back, and the node keeps serving the apps it had). Run node by node: a node that does
    not know an app yet answers its requests "later" meanwhile."""
    plan = [st for app in s.apps for st in app_files(n, app, STAGED)]
    hub = f"{n.etc}/hub.toml"
    plan.append(Step("apps", "hub.toml with the apps", n, put(hub + STAGED), stdin=("text", hub_toml(s, n))))
    targets = [f"{n.etc}/{app.name}/{name}" for app in s.apps for name in app.files()] + [hub]
    plan.append(Step("apps", "reload", n, reload_staged(n, targets), capture=f"digest:{n.id}"))
    plan.append(Step("online", "wait healthy", n, wait="online"))
    return plan


# --- admin: the admin page on a node, reading Oy -----------------------------------------------------------------

ADMIN_SRC = Path(__file__).resolve().parents[2] / "admin"
ADMIN_DIR = "/opt/yo/admin"
# What the node runs (tests, docs and dev tools stay in the repo).
ADMIN_FILES = ("admin.py", "users.py", "oy_status.py", "dashboard.html", "login.html", "app.css", "app.js", "icon.svg")
ADMIN_UNITS = ("yo-admin.service", "yo-admin-users.service", "yo-admin-users.timer", "yo-admin-users.path")
# The admin's secrets (login, session key, Cloudflare Access, YO_ADMIN_TOKEN): the operator's file, never written here.
ADMIN_SECRETS = "/etc/yo/admin.env"
STATUS_DIR = "/run/oy-admin-status"


def admin_env(n: Node) -> str:
    """The admin's settings for an Oy node (no secrets): read after ADMIN_SECRETS, so these win."""
    return f"""# Written by oy-deploy admin: the admin page reads this Oy node. Secrets stay in {ADMIN_SECRETS}.
YO_HUB_DB={n.data}/murmur
YO_HUB_ENV_FILE={n.etc}/{ENV_FILE}
YO_HUB_UNIT={n.service}.service
# The dev hub beside it stays a legacy Yo hub (its database: YO_HUB_DEV_DB in {ADMIN_SECRETS}, as before).
YO_HUB_DEV_UNIT=yo-hub-dev.service
YO_HUB_VERSION_FILE={STATUS_DIR}/version
MESH_STATUS_FILE={STATUS_DIR}/status.json
MESH_HISTORY_FILE={STATUS_DIR}/history.json
"""


def admin_dropins(n: Node) -> dict[str, str]:
    """Drop-ins over the admin's units as they are in the repo: the page reads admin-oy.env; the collector reads the
    Murmur files as the hub's user (a -shm it may create stays the hub's), with read access to the legacy dev hub's
    database and the update checks' files as before."""
    env = f"[Service]\nEnvironmentFile={n.etc}/admin-oy.env\n"
    return {
        "yo-admin.service": env,
        "yo-admin-users.service": env + f"""User={n.run_as or "root"}
AmbientCapabilities=CAP_DAC_READ_SEARCH CAP_DAC_OVERRIDE
ReadWritePaths={n.data}/murmur
""",
    }


def admin_status_unit(n: Node) -> str:
    return f"""[Unit]
Description=Oy's status for the admin page (oy-deploy admin)
After={n.service}.service

[Service]
User={n.run_as or "root"}
ExecStart=/usr/bin/python3 -I {ADMIN_DIR}/oy_status.py {STATUS_DIR}
Environment=OY_BIN={n.bin} OY_HUB_CONFIG={n.etc}/hub.toml
RuntimeDirectory={STATUS_DIR.rsplit('/', 1)[1]}
RuntimeDirectoryMode=0755
Restart=always
RestartSec=5
NoNewPrivileges=yes
ProtectSystem=full
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
MemoryMax=128M

[Install]
WantedBy=multi-user.target
"""


def admin_plan(n: Node) -> list[Step]:
    """The admin page on `n`, reading its Oy (Murmur data dir, `oy status`, the oy unit): the page's files into
    /opt/yo/admin (the previous kept as admin.old), its units as in the repo with oy-deploy's drop-ins, the status
    writer. Needs the operator's /etc/yo/admin.env on the node (refused without)."""
    out = [Step("admin", "admin user, secrets present", n, f"""if [ ! -f {ADMIN_SECRETS} ]; then
  echo {q('refused: ' + ADMIN_SECRETS + ' missing (the admin login, session key, Access and YO_ADMIN_TOKEN)')} >&2; exit 1
fi
id -u yo-admin >/dev/null 2>&1 || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin yo-admin
if [ ! -d /run/yo-admin-request ] && ! grep -rqs yo-admin-request /etc/tmpfiles.d /usr/lib/tmpfiles.d; then
  printf 'd /run/yo-admin-request 0750 yo-admin yo-admin -\\n' > /etc/tmpfiles.d/oy-admin.conf
  systemd-tmpfiles --create /etc/tmpfiles.d/oy-admin.conf
fi
rm -rf {ADMIN_DIR}.new
install -d -m 0755 {ADMIN_DIR}.new
""")]
    for f in ADMIN_FILES:
        out.append(Step("admin", f"file {f}", n, f"install -m 0644 /dev/stdin {ADMIN_DIR}.new/{f}\n",
                        stdin=("file", str(ADMIN_SRC / f))))
    for u in ADMIN_UNITS:
        out.append(Step("admin", f"unit {u}", n, put(f"/etc/systemd/system/{u}", "0644", "root"),
                        stdin=("file", str(ADMIN_SRC / "systemd" / u))))
    for u, text in admin_dropins(n).items():
        out.append(Step("admin", f"drop-in {u}", n, put(f"/etc/systemd/system/{u}.d/oy.conf", "0644", "root"),
                        stdin=("text", text)))
    out.append(Step("admin", "unit oy-admin-status.service", n,
                    put("/etc/systemd/system/oy-admin-status.service", "0644", "root"),
                    stdin=("text", admin_status_unit(n))))
    out.append(Step("admin", "admin-oy.env", n, put(f"{n.etc}/admin-oy.env", "0644", "root"),
                    stdin=("text", admin_env(n))))
    out.append(Step("admin", "swap in, start, check", n, f"""rm -rf {ADMIN_DIR}.old
if [ -d {ADMIN_DIR} ]; then mv {ADMIN_DIR} {ADMIN_DIR}.old; fi
mv {ADMIN_DIR}.new {ADMIN_DIR}
systemctl daemon-reload
systemctl enable -q yo-admin.service yo-admin-users.timer yo-admin-users.path oy-admin-status.service
systemctl restart oy-admin-status.service yo-admin.service
systemctl start yo-admin-users.timer yo-admin-users.path
systemctl start yo-admin-users.service
for i in $(seq 30); do [ -s {STATUS_DIR}/status.json ] && break; sleep 1; done
systemctl is-active --quiet yo-admin.service || {{ journalctl -u yo-admin -n 20 --no-pager >&2; exit 1; }}
[ -s {STATUS_DIR}/status.json ] || {{ journalctl -u oy-admin-status -n 20 --no-pager >&2; exit 1; }}
python3 -I - <<'EOF'
import json
f = "/run/yo-admin/users.json"
for env in ("{ADMIN_SECRETS}", "{n.etc}/admin-oy.env"):  # the collector's ADMIN_USERS_FILE, the only line used
    for line in open(env):
        if line.startswith("ADMIN_USERS_FILE="):
            f = line.split("=", 1)[1].strip().strip('"')
d = json.load(open(f))
live = d.get("live") or {{}}
print("users.json:", "accounts", live.get("total"), "devices", live.get("devices"), "waiting", live.get("messages"),
      "errors", sorted((live.get("errors") or {{}}).keys()) or "none", "| live error:", live.get("error"))
print("mesh:", open("{STATUS_DIR}/status.json").read()[:300])
EOF
"""))
    return out


# --- update: one node at a time ----------------------------------------------------------------------------------

def upgrade_check(n: Node) -> Step:
    """Refuses (exit 1, the plan stops) unless the hub says the mesh is safe to update now (Murmur's upgrade blockers:
    a retired member, a recent removal or join, ...; "cannot tell" when the leader does not answer)."""
    check = f"""s=$({mesh_cmd(n, "status", "--json")}) || {{ echo "refused: no status from {n.id}" >&2; exit 1; }}
if [ "$(printf '%s' "$s" | jq -r '.upgrade.safe')" != true ]; then
  echo "refused: not safe to update now:" >&2
  printf '%s' "$s" | jq -r '.upgrade.blockers[]? // "the hub names no upgrade state (too old?)"' | sed 's/^/  /' >&2
  exit 1
fi
"""
    return Step("update", "safe to update (upgrade blockers)", n, check)


def update_plan(n: Node, binary: str, leave: bool = True) -> list[Step]:
    new = q(n.bin + ".new")
    steps = [upgrade_check(n)]
    steps.append(Step("update", "upload binary", n, f"cat > {new}\nchmod 0755 {new}\n", stdin=("file", binary)))
    # The running hub keeps its old file open; the swap first, so a restart by systemd after leave takes the new one.
    steps.append(Step("update", "swap binary", n, f"mv -f {new} {q(n.bin)}\n"))
    if leave:
        steps.append(Step("update", "leave: hand over leadership and stray copies", n, mesh_cmd(n, "leave")))
    steps += [
        Step("update", "restart", n, f"systemctl restart {n.service}\n"),
        Step("online", "wait healthy", n, wait="online"),
        Step("sync", "catch up", n, wait="sync"),
    ]
    return steps
