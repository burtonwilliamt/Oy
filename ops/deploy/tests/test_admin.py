from pathlib import Path

from oy_deploy import cli, config, steps

CFG = """
[[node]]
id = "hub-1"
zone = "fsn1"
ssh = "root@192.0.2.10"
etc = "/etc/oy"
data = "/var/lib/oy"
"""


def node():
    return config.parse({"node": [{"id": "hub-1", "zone": "fsn1", "ssh": "root@192.0.2.10", "etc": "/etc/oy",
                                   "data": "/var/lib/oy"}]}).nodes[0]


def test_admin_dry_run_installs_the_page_reading_the_node(tmp_path, capsys):
    path = tmp_path / "oy-deploy.toml"
    path.write_text(CFG)
    assert cli.main(["--config", str(path), "admin", "hub-1", "--dry-run"]) == 0
    out = capsys.readouterr().out
    for f in steps.ADMIN_FILES:
        assert f"/opt/yo/admin.new/{f}" in out
    for u in steps.ADMIN_UNITS + ("oy-admin-status.service",):
        assert f"/etc/systemd/system/{u}" in out
    assert "/etc/systemd/system/yo-admin-users.service.d/oy.conf" in out
    assert "/etc/oy/admin-oy.env" in out


def test_node_stats_on_every_node_the_learners_open_to_the_admins_node_only(tmp_path, capsys):
    path = tmp_path / "oy-deploy.toml"
    path.write_text(CFG.replace('data = "/var/lib/oy"', 'data = "/var/lib/oy"\nmesh = "100.76.56.87:7400"') + """
[[node]]
id = "hub-4"
zone = "nrt"
ssh = "root@192.0.2.14"
mesh = "100.70.185.21:7400"
role = "learner"
""")
    assert cli.main(["--config", str(path), "admin", "hub-1", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "oy-node-stats.socket" in out and "/opt/yo/node-stats/oy_node_stats.py" in out
    hub1, hub4 = config.parse({"node": [
        {"id": "hub-1", "zone": "fsn1", "ssh": "root@192.0.2.10", "mesh": "100.76.56.87:7400", "etc": "/etc/oy", "data": "/var/lib/oy"},
        {"id": "hub-4", "zone": "nrt", "ssh": "root@192.0.2.14", "mesh": "100.70.185.21:7400", "role": "learner"}]}).nodes
    plan = steps.admin_plan(hub1, [hub4])
    on1, on4 = [st for st in plan if st.node is hub1], [st for st in plan if st.node is hub4]
    assert {st.phase for st in on4} == {"node stats"}
    sock = next(st for st in on4 if st.title.startswith("socket")).stdin[1]
    assert "ListenStream=100.70.185.21:8081" in sock and "IPAddressAllow=100.76.56.87" in sock and "IPAddressDeny=any" in sock
    # The admin's own node reads the file: no socket there (its mesh address's 8081 is the page's, for the ingress).
    assert not any(st.title.startswith("socket") for st in on1)
    unit = steps.node_stats_unit(hub4, [hub1, hub4])
    assert "User=yo\n" in unit and "OY_DATA=/var/lib/yo/murmur" in unit
    assert 'OY_NODE_PEERS=hub-1=100.76.56.87:7400 hub-4=100.70.185.21:7400' in unit
    assert 'NODE_STATS_PEERS="hub-4=100.70.185.21:8081"' in steps.admin_env(hub1, [hub4])
    # The services the Status lists: oy, and the connector on an ingress node.
    assert "OY_NODE_UNITS=oy.service\"" in steps.node_stats_unit(hub4, [hub1, hub4], "cloudflared-oy")
    hub4.ingress = True
    assert "OY_NODE_UNITS=oy.service cloudflared-oy.service\"" in steps.node_stats_unit(hub4, [hub1, hub4], "cloudflared-oy")
    # Nothing of Oy itself is restarted on the learner: only oy-node-stats.
    assert not any("restart" in st.script or "oy.service " in st.script for st in on4)


def test_the_dev_hub_is_oys_dev_node_not_the_legacy_one():
    env = steps.admin_env(node())
    assert "YO_HUB_DEV_UNIT=oy-dev.service\n" in env and "yo-hub-dev" not in env
    assert "YO_HUB_DEV_URL=http://127.0.0.1:8090\n" in env
    assert "YO_HUB_DEV_DB=/var/lib/oy-dev/murmur\n" in env and "YO_HUB_DEV_ENV_FILE=/etc/oy-dev/oy.env\n" in env
    assert "ReadWritePaths=/var/lib/oy/murmur -/var/lib/oy-dev/murmur\n" in steps.admin_dropins(node())["yo-admin-users.service"]


def test_every_file_it_sends_is_in_the_repo():
    for st in steps.admin_plan(node()):
        if st.stdin and st.stdin[0] == "file":
            assert Path(st.stdin[1]).is_file(), st.stdin[1]


def test_the_admin_reads_this_nodes_oy_and_keeps_the_secrets_where_they_are():
    n = node()
    env = steps.admin_env(n)
    assert "YO_HUB_DB=/var/lib/oy/murmur\n" in env
    assert "YO_HUB_ENV_FILE=/etc/oy/oy.env\n" in env
    assert "YO_HUB_UNIT=oy.service\n" in env
    assert "MESH_STATUS_FILE=/run/oy-admin-status/status.json\n" in env
    assert "TOKEN" not in env and "PASSWORD" not in env and "SESSION" not in env
    dropins = steps.admin_dropins(n)
    # The collector reads Murmur's files as the hub's user: a -shm it creates stays the hub's.
    assert "User=yo\n" in dropins["yo-admin-users.service"]
    assert "ReadWritePaths=/var/lib/oy/murmur -/var/lib/oy-dev/murmur\n" in dropins["yo-admin-users.service"]
    assert "EnvironmentFile=/etc/oy/admin-oy.env\n" in dropins["yo-admin.service"]
    unit = steps.admin_status_unit(n)
    assert "User=yo\n" in unit and "OY_BIN=/opt/yo/oy OY_HUB_CONFIG=/etc/oy/hub.toml" in unit
    # Refuses without the operator's secrets file; never writes it.
    first = steps.admin_plan(n)[0].script
    assert "refused: /etc/yo/admin.env missing" in first
    assert not any(st.script.startswith(f"install -D -m 0644 -o root -g root /dev/stdin {steps.ADMIN_SECRETS}")
                   for st in steps.admin_plan(n))
