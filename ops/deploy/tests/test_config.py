import tomllib

import pytest

from oy_deploy import config

RAW = {
    "mesh_name": "test",
    "operator_keys": ["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"],
    "voters": 5,
    "limits": {"new_contacts_per_day": 7},
    "modules": {"support": True},
    "node": [
        {"id": "hub-1", "zone": "eu", "ssh": "root@192.0.2.10"},
        {"id": "hub-2", "zone": "us", "ssh": "admin@192.0.2.20", "mesh": "198.51.100.2:7400", "reboot": "04:30"},
    ],
}


def settings():
    return config.parse(RAW)


def test_defaults_and_staggered_reboots():
    s = settings()
    one, two = s.nodes
    assert one.mesh == "hub-1:7400" and one.mesh_listen == "0.0.0.0:7400"
    assert one.reboot == "03:00" and two.reboot == "04:30"
    third = config.fill(s, config.Node(id="hub-3", zone="asia", ssh="root@192.0.2.30"), 2)
    assert third.reboot == "03:40"
    assert not one.sudo and two.sudo and not config.Node("hub-4", "x", "local").sudo


@pytest.mark.parametrize("node", [
    {"id": "node-1", "zone": "eu", "ssh": "x"},
    {"id": "hub-1024", "zone": "eu", "ssh": "x"},
    {"id": "hub-1", "zone": "EU!", "ssh": "x"},
    {"id": "hub-1", "zone": "eu", "ssh": "x", "reboot": "25:00"},
])
def test_rejects_bad_nodes(node):
    with pytest.raises(SystemExit):
        config.parse({"node": [node]})


def test_hub_toml():
    s = settings()
    hub = tomllib.loads(config.hub_toml(s, s.nodes[0]))
    assert hub["listen"] == "127.0.0.1:8080"
    assert hub["limits"] == {"accounts_per_ip_per_day": 10, "new_contacts_per_day": 7,
                             "storage_per_user": 1073741824}
    assert hub["mail"] == {"enabled": True} and hub["support"] == {"enabled": True}
    assert hub["push"] == {"enabled": False}
    assert "node" not in hub and "tables" not in hub  # Oy only


def test_murmur_toml_matches_repo_tables():
    s = settings()
    new = config.fill(s, config.Node(id="hub-3", zone="asia", ssh="root@192.0.2.30"), 2)
    m = tomllib.loads(config.murmur_toml(s, new, s.nodes + [new]))
    assert m["node"] == {"id": "hub-3", "zone": "asia", "listen": "0.0.0.0:7400",
                         "data_dir": "/var/lib/yo/murmur", "key": "node.key"}
    assert m["cluster"] == {"mesh": "test", "operator_keys": ["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"], "voters": 5,
                            "seeds": ["hub-1:7400", "198.51.100.2:7400"]}
    repo = tomllib.loads(config.TABLES.read_text())
    assert m["tables"] == repo["tables"]  # the shared table list, unchanged


def test_unit_passes_every_key_as_credential():
    n = settings().nodes[0]
    u = config.unit(n)
    for key, var in config.KEYS.items():
        assert f"LoadCredential={key}:/etc/yo/{key}" in u and f"{var}=%d/{key}" in u
    assert "ExecStart=/opt/yo/oy --config /etc/yo/hub.toml" in u and "User=yo" in u
    assert "EnvironmentFile=-/run/oy-deploy/join.env" in u


def test_unit_trusts_cloudflared_unless_the_network_says_not():
    s = settings()
    assert "Environment=YO_TRUST_CLOUDFLARE=1" in config.unit(s.nodes[0], s)
    off = config.parse({**RAW, "trust_cloudflare": False})
    assert "YO_TRUST_CLOUDFLARE" not in config.unit(off.nodes[0], off)


def test_unit_does_not_restart_a_node_murmur_refused_for_good():
    u = config.unit(settings().nodes[0])
    assert "Restart=always" in u and "RestartPreventExitStatus=78" in u


def test_config_lookup(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OY_DEPLOY_CONFIG", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert config.load().nodes == []
    (tmp_path / "oy-deploy.toml").write_text('[[node]]\nid = "hub-0"\nzone = "eu"\nssh = "local"\n')
    assert config.load().nodes[0].id == "hub-0"
    with pytest.raises(SystemExit):
        config.load("missing.toml")


def test_a_networks_directory_and_paths_relative_to_its_config(tmp_path, monkeypatch):
    net = tmp_path / "hub" / "networks" / "yo"
    (net / "apps").mkdir(parents=True)
    (net / "network.toml").write_text('tables = "murmur-tables.toml"\n[[node]]\nid = "hub-1"\nzone = "eu"\n'
                                      'ssh = "local"\n[[app]]\nname = "yo"\n'
                                      'section = ["../../../yo/oy-app.yo.toml", "apps/yo.toml"]\nkeys = "keys/yo"\n'
                                      '[[app]]\nname = "todo"\nsection = "/abs/todo.toml"\nkeys = "~/k"\n')
    monkeypatch.chdir(tmp_path)  # anywhere but the network's directory
    monkeypatch.setenv("HOME", str(tmp_path))
    s = config.load(str(net))
    assert s.nodes[0].id == "hub-1"
    assert s.tables == str(net / "murmur-tables.toml")
    assert s.apps[0].sections() == [str(net / "../../../yo/oy-app.yo.toml"), str(net / "apps/yo.toml")]
    assert s.apps[0].keys == str(net / "keys/yo")
    assert s.apps[1].section == "/abs/todo.toml" and s.apps[1].keys == str(tmp_path / "k")
    with pytest.raises(SystemExit):
        config.load(str(tmp_path))  # a directory without network.toml


def test_an_apps_sections_merge_in_order(tmp_path):
    (tmp_path / "app.toml").write_text('min_build = []\nlink = false\n[names]\nmin = 3\nattest = false\n'
                                       '[push]\nenabled = true\napns_topic = "app.example"\nalert = "Hi"\n')
    (tmp_path / "net.toml").write_text('min_build = ["ios/1"]\n[names]\nattest = true\n'
                                       '[push]\napns_key_id = "KEYID"\n[attestation]\nenabled = true\n')
    app = config.App(name="yo", section=[str(tmp_path / "app.toml"), str(tmp_path / "net.toml")], keys="k")
    assert app.table() == {"min_build": ["ios/1"], "link": False, "names": {"min": 3, "attest": True},
                           "push": {"enabled": True, "apns_topic": "app.example", "alert": "Hi",
                                    "apns_key_id": "KEYID"},
                           "attestation": {"enabled": True}}


def test_an_apps_section_may_be_the_table_itself(tmp_path):
    (tmp_path / "app.toml").write_text('[apps.yo]\nlink = false\n[apps.yo.push]\nenabled = true\nalert = "Hi"\n')
    (tmp_path / "net.toml").write_text('[apps.yo]\nlink = true\n[apps.yo.push]\napns_topic = "t"\n')
    app = config.App(name="yo", section=[str(tmp_path / "app.toml"), str(tmp_path / "net.toml")], keys="k")
    assert app.table() == {"link": True, "push": {"enabled": True, "alert": "Hi", "apns_topic": "t"}}
    other = config.App(name="todo", section=str(tmp_path / "app.toml"), keys="k")
    with pytest.raises(SystemExit):
        other.table()  # another app's table


def test_mesh_and_operator_keys_are_checked():
    with pytest.raises(SystemExit, match="64 hex"):
        config.parse({"operator_keys": ["not-a-pin"]})
    with pytest.raises(SystemExit, match="mesh"):
        config.parse({"mesh_name": "Has Spaces"})
    with pytest.raises(SystemExit, match="a list"):
        config.parse({"operator_key_command": "op read op://x"})
    s = config.parse({"node": [{"id": "hub-1", "zone": "eu", "ssh": "root@192.0.2.10"}]})
    with pytest.raises(SystemExit, match="set mesh_name"):
        config.murmur_toml(s, s.nodes[0], s.nodes)
    s.mesh_name = "test"
    with pytest.raises(SystemExit, match="operator_keys"):
        config.trust(s)
    assert 'operator_keys = []' in config.murmur_toml(s, s.nodes[0], s.nodes)  # a first node may come first
