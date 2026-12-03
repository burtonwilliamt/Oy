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
    assert "ReadWritePaths=/var/lib/oy/murmur\n" in dropins["yo-admin-users.service"]
    assert "EnvironmentFile=/etc/oy/admin-oy.env\n" in dropins["yo-admin.service"]
    unit = steps.admin_status_unit(n)
    assert "User=yo\n" in unit and "OY_BIN=/opt/yo/oy OY_HUB_CONFIG=/etc/oy/hub.toml" in unit
    # Refuses without the operator's secrets file; never writes it.
    first = steps.admin_plan(n)[0].script
    assert "refused: /etc/yo/admin.env missing" in first
    assert not any(st.script.startswith(f"install -D -m 0644 -o root -g root /dev/stdin {steps.ADMIN_SECRETS}")
                   for st in steps.admin_plan(n))
