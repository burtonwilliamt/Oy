"""`remove NAME` is safe to repeat and finishes what a failed run left (soak F-J: a removal whose outcome was unknown,
"peer did not reply", had committed; the re-run then stopped at "no member named", never reaching the hub, the
forwarding or the server). The steps run locally against a fake `oy` that keeps its members in a JSON file."""

import json
import sys

import pytest

from oy_deploy import addnode, provider, run, steps
from test_addnode import network

FAKE_OY = r"""#!PYTHON
import json, os, sys
state = os.environ["FAKE_OY_STATE"]
s = json.load(open(state))
a = sys.argv[1:]
s["calls"].append(a)
def save():
    json.dump(s, open(state, "w"))
if a[:2] == ["status", "--json"]:
    save(); print(json.dumps({"id": "hub-1", "members": s["members"]})); sys.exit(0)
if a[0] == "remove":
    if a[1] == "--id":
        m = [m for m in s["members"] if m["member_id"] == a[2] and m["generation"] == a[4]]
    else:
        m = [m for m in s["members"] if m["id"] == a[1]]
        if not m:
            save(); print("oy: no member named %s (removed already, or never one)" % a[1], file=sys.stderr); sys.exit(1)
    if s.get("timeouts", 0) > 0:  # the peer did not reply, but the removal committed
        s["timeouts"] -= 1
        for x in m: x["retired"] = True
        save(); print("removing: the outcome is unknown (peer did not reply)", file=sys.stderr); sys.exit(1)
    if s.get("stuck"):
        save(); print("removing: no majority", file=sys.stderr); sys.exit(1)
    s["members"] = [x for x in s["members"] if x not in m]
    save(); print("ok: removed"); sys.exit(0)
save(); sys.exit(2)
"""


def member(name, mid, gen="1", retired=False):
    return {"id": name, "member_id": mid, "generation": gen, "zone": "z", "reachable": True, "retired": retired}


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """Every node local; systemctl, ufw and sleep stubs that log; oy the fake above."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "log"
    for tool in ("systemctl", "ufw", "sleep"):
        (bin_dir / tool).write_text(f"#!/bin/sh\necho {tool} \"$@\" >> {log}\n")
        (bin_dir / tool).chmod(0o755)
    oy = bin_dir / "oy"
    oy.write_text(FAKE_OY.replace("#!PYTHON", "#!" + sys.executable))
    oy.chmod(0o755)
    state = tmp_path / "state.json"
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    monkeypatch.setenv("FAKE_OY_STATE", str(state))
    s = network(tailscale=False, mesh_port=7400)
    for n in s.nodes:
        n.ssh, n.run_as, n.bin = "local", "", str(oy)
    s.node("hub-4").mesh = "192.0.2.4:7400"

    class Fake:
        settings = s

        def members(self, *ms, **extra):
            state.write_text(json.dumps({"members": list(ms), "calls": [], **extra}))

        def state(self):
            return json.loads(state.read_text())

        def log(self):
            return log.read_text() if log.exists() else ""
    return Fake()


@pytest.fixture
def no_provider(monkeypatch):
    deleted = []
    monkeypatch.setattr(provider.Vultr, "find", lambda self, node_id: provider.Server(
        "i-4", self.label(node_id), "127.0.0.1", "", "active", "nrt", "p", []))
    monkeypatch.setattr(provider.Vultr, "delete", lambda self, node_id: deleted.append(node_id) or True)
    return deleted


def remove(fake, lines=None):
    addnode.removal(fake.settings, "hub-4", None, dry_run=False, timeout=30, log=(lines if lines is not None else []).append,
                    observer=Quiet())


class Quiet(run.Printer):
    def step(self, step, state):
        pass

    def log(self, text):
        pass


def test_an_unknown_outcome_that_committed_is_done_and_the_rest_runs(fake, no_provider):
    fake.members(member("hub-1", "1"), member("hub-4", "4"), timeouts=1)
    remove(fake)
    st = fake.state()
    assert st["calls"][1] == ["remove", "--id", "4", "--generation", "1"], st["calls"]
    assert any(m["retired"] for m in st["members"] if m["id"] == "hub-4")
    out = fake.log()
    assert "systemctl disable --now oy" in out, out  # the hub off: the old remove stopped before it
    assert "ufw delete allow proto tcp from 192.0.2.4 to any port 7400" in out, out
    assert "ufw delete allow proto tcp from 192.0.2.4 to any port 8081" in out, out
    assert no_provider == ["hub-4"]


def test_a_rerun_after_the_member_is_gone_finishes_the_job(fake, no_provider):
    fake.members(member("hub-1", "1"))  # removed by hand (`oy remove --id`), as in the soak
    remove(fake)
    assert [c for c in fake.state()["calls"] if c[0] == "remove"] == []
    assert "systemctl disable --now oy" in fake.log()
    assert no_provider == ["hub-4"]
    remove(fake)  # and again: nothing left, still fine
    assert no_provider == ["hub-4", "hub-4"]


def test_a_name_re_added_is_removed_by_its_live_admission(fake, no_provider):
    fake.members(member("hub-4", "4", retired=True), member("hub-4", "9", "2"))
    remove(fake)
    assert ["remove", "--id", "9", "--generation", "2"] in fake.state()["calls"]


def test_a_member_still_listed_keeps_its_server_and_says_what_is_left(fake, no_provider):
    fake.members(member("hub-1", "1"), member("hub-4", "4"), stuck=True)
    with pytest.raises(run.Failed) as e:
        remove(fake)
    msg = str(e.value)
    assert "oy remove hub-4 (on hub-1)" in msg and "deleted at vultr (once it is no member)" in msg, msg
    assert "Repeat `oy-deploy remove hub-4`" in msg
    assert no_provider == [], "a member's server is never deleted"
    assert "disable --now oy\n" not in fake.log(), "its hub keeps running while it is a member"
    assert len([c for c in fake.state()["calls"] if c[0] == "remove"]) == 3
    fake.members(member("hub-1", "1"), member("hub-4", "4"))  # the majority is back: the re-run finishes
    remove(fake)
    assert no_provider == ["hub-4"]


def test_a_server_gone_already_skips_its_steps(fake, monkeypatch):
    monkeypatch.setattr(provider.Vultr, "find", lambda self, node_id: None)
    monkeypatch.setattr(provider.Vultr, "delete", lambda self, node_id: False)
    fake.settings.node("hub-4").ssh = "auto"
    fake.members(member("hub-1", "1"), member("hub-4", "4"))
    lines = []
    remove(fake, lines)
    assert not any(m["id"] == "hub-4" for m in fake.state()["members"])
    assert "disable --now oy\n" not in fake.log() and "no server at vultr" in lines[0]
    assert lines[-1].endswith("no such server")


def test_a_provider_that_refuses_the_delete_is_what_is_left(fake, monkeypatch, no_provider):
    def refuse(self, node_id):
        raise SystemExit("oy-deploy: vultr DELETE: 401 Unauthorized IP address")
    monkeypatch.setattr(provider.Vultr, "delete", refuse)
    fake.members(member("hub-1", "1"))
    with pytest.raises(run.Failed, match="left: server oy-hub-4 deleted at vultr|left: server .*hub-4 deleted at vultr"):
        remove(fake)


def test_the_plan_with_tailscale_keeps_the_mesh_rule_and_drops_only_the_forwarding():
    s = network()
    s.node("hub-4").mesh = "100.64.0.4:7400"
    plan = steps.remove_plan(s, s.node("hub-1"), s.node("hub-4"))
    fw = [st for st in plan if st.title.startswith("firewall")]
    assert [st.node.id for st in fw] == ["hub-1"] and "port 7400" not in fw[0].script
    assert "from 100.64.0.4 to any port 8081" in fw[0].script
