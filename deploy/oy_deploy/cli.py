"""oy-deploy add | found | update | apps | admin | status. The TUI on a terminal; --plain for scripts, --dry-run prints every command."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import subprocess
import sys
from pathlib import Path

from . import config, run, steps

AUTH_KEY_ENV = ("OY_DEPLOY_TS_AUTHKEY", "TS_AUTHKEY")


def auth_key() -> str | None:
    return next((os.environ[k] for k in AUTH_KEY_ENV if os.environ.get(k)), None)


OPERATOR_KEY_ENV = "OY_DEPLOY_OPERATOR_KEY"


def operator_key(s: config.Settings) -> str | None:
    """The operator key (its seed, hex) for signing join authorizations here: `operator_key_command`'s first line
    (a password manager's CLI), else $OY_DEPLOY_OPERATOR_KEY; None: ask. Held in memory only."""
    if s.operator_key_command:
        try:
            r = subprocess.run(s.operator_key_command, capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise SystemExit(f"oy-deploy: operator_key_command: {e}") from None
        if r.returncode != 0:
            raise SystemExit(f"oy-deploy: operator_key_command: exit {r.returncode}")
        return (r.stdout.strip().splitlines() or [""])[0].strip()
    return os.environ.get(OPERATOR_KEY_ENV) or None


def new_node(s: config.Settings, ssh: str, ident: str, zone: str) -> config.Node:
    """The node to add: its entry in the config if there is one (a re-run), else a new one from the flags."""
    for n in s.nodes:
        if n.id == ident:
            if n.ssh != ssh:
                raise SystemExit(f"oy-deploy: {ident} already exists in the config with another SSH login")
            return n
    return config.fill(s, config.Node(id=ident, zone=zone, ssh=ssh), len(s.nodes))


def snippet(n: config.Node) -> str:
    return (f'[[node]]\nid = "{n.id}"\nzone = "{n.zone}"\nssh = "{n.ssh}"\nmesh = "{n.mesh}"\n'
            f'reboot = "{n.reboot}"\n')


def use_tui(a) -> bool:
    if a.plain or a.dry_run or not sys.stdout.isatty():
        return False
    try:
        import textual  # noqa: F401
    except ImportError:
        print("oy-deploy: textual not installed; plain output", file=sys.stderr)
        return False
    return True


def binary(s: config.Settings, a) -> str:
    path = a.binary or s.binary
    if not a.dry_run and not Path(path).is_file():
        raise SystemExit(f"oy-deploy: binary {path}: not found (--binary)")
    return path


def cmd_add(s: config.Settings, a) -> int:
    if use_tui(a):
        from .tui import AddApp
        return AddApp(s, a, binary(s, a)).run() or 0
    missing = [f for f in ("source", "ssh", "id", "zone") if not getattr(a, f)]
    if missing:
        raise SystemExit("oy-deploy add: missing " + ", ".join("--" + ("from" if f == "source" else f) for f in missing))
    src, n = s.node(a.source), new_node(s, a.ssh, a.id, a.zone)
    plan = steps.add_plan(s, src, n, binary(s, a))
    secrets = {}
    if not a.dry_run and s.tailscale:
        secrets["tailscale-auth-key"] = auth_key() or getpass.getpass("Tailscale auth key: ")
    if not a.dry_run:
        local = s.local_binary or s.binary
        if not Path(local).is_file():
            raise SystemExit(f"oy-deploy: {local}: no oy here to sign the join authorization (local_binary)")
        secrets["operator-key"] = operator_key(s) or getpass.getpass("Operator key (from the password manager): ")
    run.Runner(secrets, dry_run=a.dry_run, timeout=a.timeout, voters=s.voters).run(plan)
    if not a.dry_run:
        print(f"\n{n.id} is in the mesh. Add it to your oy-deploy config:\n\n{snippet(n)}")
    return 0


def cmd_found(s: config.Settings, a) -> int:
    """The first node of a new network from a legacy hub (Yo's single server): provisioned, keys and settings copied
    through memory, an empty data dir; nothing started (the runbook's `oy migrate` comes next)."""
    missing = [f for f in ("legacy", "ssh", "id", "zone") if not getattr(a, f)]
    if missing:
        raise SystemExit("oy-deploy found: missing " + ", ".join("--" + f for f in missing))
    legacy = config.Node(id="legacy", zone="legacy", ssh=a.legacy, etc=a.legacy_etc, run_as="")
    n = new_node(s, a.ssh, a.id, a.zone)
    plan = steps.found_plan(s, legacy, n, binary(s, a))
    secrets = {}
    if not a.dry_run and s.tailscale:
        secrets["tailscale-auth-key"] = auth_key() or getpass.getpass("Tailscale auth key: ")
    run.Runner(secrets, dry_run=a.dry_run, timeout=a.timeout).run(plan)
    if not a.dry_run:
        print(f"\n{n.id} is ready for `oy migrate` (nothing started). Its entry in your oy-deploy config:\n\n"
              f"{snippet(n)}")
    return 0


def targets(s: config.Settings, a) -> list[config.Node]:
    if a.all:
        return list(s.nodes)
    if not a.nodes:
        raise SystemExit("oy-deploy update: name nodes or --all")
    return [s.node(x) for x in a.nodes]


def cmd_update(s: config.Settings, a) -> int:
    if not a.dry_run:  # `leave` is final, a node that left does not come back by itself: --all could end the mesh
        raise SystemExit("oy-deploy update: blocked, it can take every hub out of the mesh; only --dry-run works")
    nodes, path = targets(s, a), binary(s, a)
    plans = [steps.update_plan(n, path, leave=not a.skip_leave) for n in nodes]
    if use_tui(a):
        from .tui import RunApp
        return RunApp(s, [st for p in plans for st in p], f"update {', '.join(n.id for n in nodes)}").run() or 0
    runner = run.Runner(dry_run=a.dry_run, timeout=a.timeout)
    for plan in plans:  # rolling: the next node only once this one is healthy and caught up
        runner.run(plan)
    return 0


def cmd_apps(s: config.Settings, a) -> int:
    """`apps push`: every node, one after the other, gets the apps' sections and keys and reloads."""
    if not s.apps:
        raise SystemExit("oy-deploy apps: no [[app]] in the config")
    nodes = targets(s, a) if (a.all or a.nodes) else list(s.nodes)
    runner = run.Runner(dry_run=a.dry_run, timeout=a.timeout)
    for n in nodes:  # rolling: the next node only once this one reloaded and answers
        runner.run(steps.apps_plan(s, n))
    return 0


def cmd_admin(s: config.Settings, a) -> int:
    """The admin page on the named nodes (usually the one behind a.justyo.app), reading their Oy."""
    if not a.nodes:
        raise SystemExit("oy-deploy admin: name the node(s)")
    runner = run.Runner(dry_run=a.dry_run, timeout=a.timeout)
    for n in (s.node(x) for x in a.nodes):
        runner.run(steps.admin_plan(n))
    return 0


def cmd_status(s: config.Settings, a) -> int:
    if not s.nodes:
        raise SystemExit("oy-deploy: no nodes in the config")
    if a.watch and use_tui(a):
        from .tui import RunApp
        return RunApp(s, [], "status").run() or 0
    rows = [run.row(n) for n in s.nodes]
    print(json.dumps(rows, indent=2) if a.json else run.table(rows))
    return 0 if all(r["reachable"] and r["healthy"] for r in rows) else 1


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="oy-deploy", description="Provision, update and watch Oy servers.")
    p.add_argument("--config", help="local config (default: $OY_DEPLOY_CONFIG, ./oy-deploy.toml, "
                                    "~/.config/oy-deploy/config.toml)")
    sub = p.add_subparsers(dest="command", required=True)

    def common(q):
        q.add_argument("--dry-run", action="store_true", help="print every command, run nothing")
        q.add_argument("--plain", action="store_true", help="no TUI: lines on stdout")
        q.add_argument("--timeout", type=float, default=3600, help="seconds per step or wait (default 3600)")

    add = sub.add_parser("add", help="provision a bare Ubuntu server and join it to the mesh")
    add.add_argument("--from", dest="source", help="an existing node: its id or SSH login from the config")
    add.add_argument("--ssh", help="SSH login of the new server, e.g. root@192.0.2.10")
    add.add_argument("--id", help="node id of the new server, hub-0 to hub-1023")
    add.add_argument("--zone", help="failure zone of the new server, e.g. eu")
    add.add_argument("--binary", help="the oy binary to install")
    common(add)

    fo = sub.add_parser("found", help="the first node of a new network, keys and settings from a legacy Yo hub")
    fo.add_argument("--legacy", help="SSH login of the legacy hub (read only: keys from its /etc/yo)")
    fo.add_argument("--legacy-etc", default="/etc/yo", help="its key directory (default /etc/yo)")
    fo.add_argument("--ssh", help="SSH login of the new server")
    fo.add_argument("--id", help="node id of the new server, hub-0 to hub-1023")
    fo.add_argument("--zone", help="failure zone of the new server")
    fo.add_argument("--binary", help="the oy binary to install")
    common(fo)

    up = sub.add_parser("update", help="rolling update: leave, replace binary, restart, wait healthy")
    up.add_argument("nodes", nargs="*", help="node ids (in this order)")
    up.add_argument("--all", action="store_true", help="every node in the config, one after the other")
    up.add_argument("--binary", help="the oy binary to install")
    up.add_argument("--skip-leave", action="store_true", help="for a node that is down: no leave first")
    common(up)

    ap = sub.add_parser("apps", help="the apps' sections and keys onto the nodes, then oy reload, one by one")
    ap.add_argument("action", choices=["push"])
    ap.add_argument("nodes", nargs="*", help="node ids (default: every node, in config order)")
    ap.add_argument("--all", action="store_true", help="every node in the config")
    common(ap)

    ad = sub.add_parser("admin", help="the admin page on a node, reading its Oy (needs /etc/yo/admin.env there)")
    ad.add_argument("nodes", nargs="+", help="node ids")
    common(ad)

    st = sub.add_parser("status", help="table of nodes: reachable, ping, Raft role, sync lag")
    st.add_argument("--json", action="store_true")
    st.add_argument("--watch", action="store_true", help="refresh in the TUI")
    st.add_argument("--plain", action="store_true", help=argparse.SUPPRESS)
    st.set_defaults(dry_run=False)
    return p


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    s = config.load(a.config)
    try:
        return {"add": cmd_add, "found": cmd_found, "update": cmd_update, "apps": cmd_apps, "admin": cmd_admin,
                "status": cmd_status}[a.command](s, a)
    except run.Failed as e:
        print(f"oy-deploy: failed: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
