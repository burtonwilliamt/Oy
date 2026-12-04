"""The base step that makes sshd offer post-quantum hybrid key exchanges only: run here against fake ssh, sshd and
systemctl, with the drop-in in a temporary directory."""

import subprocess

from oy_deploy import steps

MODERN = "curve25519-sha256\nmlkem768x25519-sha256\nsntrup761x25519-sha512\nsntrup761x25519-sha512@openssh.com\n"
NOBLE = "curve25519-sha256\nsntrup761x25519-sha512@openssh.com\necdh-sha2-nistp256\n"  # OpenSSH 9.6
OLD = "curve25519-sha256\necdh-sha2-nistp256\n"


def run(tmp_path, kex, sshd_ok=True):
    bin_ = tmp_path / "bin"
    bin_.mkdir(exist_ok=True)
    (tmp_path / "kex").write_text(kex)
    fakes = {
        "ssh": f'[ "$1" = -Q ] && cat {tmp_path / "kex"}',
        "sshd": "exit 0" if sshd_ok else "exit 1",
        "systemctl": f'echo "$*" >> {tmp_path / "systemctl.log"}',
    }
    for name, body in fakes.items():
        (bin_ / name).write_text(f"#!/bin/sh\n{body}\n")
        (bin_ / name).chmod(0o755)
    conf = tmp_path / "sshd_config.d"
    script = steps.pq_kex(str(conf))
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                       env={"PATH": f"{bin_}:/usr/bin:/bin"})
    log = tmp_path / "systemctl.log"
    return r, conf / steps.PQ_KEX_FILE, log.read_text().splitlines() if log.exists() else []


def test_offers_only_the_pq_exchanges_this_openssh_knows_and_reloads(tmp_path):
    r, f, reloads = run(tmp_path, MODERN)
    assert r.returncode == 0, r.stderr
    assert "KexAlgorithms mlkem768x25519-sha256,sntrup761x25519-sha512,sntrup761x25519-sha512@openssh.com\n" in f.read_text()
    assert reloads == ["reload ssh"]


def test_an_older_openssh_gets_sntrup_only(tmp_path):
    r, f, _ = run(tmp_path, NOBLE)
    assert r.returncode == 0, r.stderr
    assert f.read_text().endswith("KexAlgorithms sntrup761x25519-sha512@openssh.com\n")


def test_a_second_run_changes_nothing_and_does_not_reload(tmp_path):
    run(tmp_path, MODERN)
    r, _, reloads = run(tmp_path, MODERN)
    assert r.returncode == 0 and r.stdout.startswith("unchanged:")
    assert reloads == ["reload ssh"]  # the first run's only


def test_a_config_sshd_refuses_is_put_back_and_never_reloaded(tmp_path):
    run(tmp_path, NOBLE)
    before = (tmp_path / "sshd_config.d" / steps.PQ_KEX_FILE).read_text()
    r, f, reloads = run(tmp_path, MODERN, sshd_ok=False)
    assert r.returncode == 1 and "refused" in r.stderr
    assert f.read_text() == before
    assert reloads == ["reload ssh"]


def test_a_refused_first_drop_in_is_removed(tmp_path):
    r, f, reloads = run(tmp_path, MODERN, sshd_ok=False)
    assert r.returncode == 1 and not f.exists() and reloads == []


def test_an_openssh_without_pq_exchanges_stops_the_plan_and_writes_nothing(tmp_path):
    r, f, reloads = run(tmp_path, OLD)
    assert r.returncode == 1 and "9.0" in r.stderr
    assert not f.exists() and reloads == []


def test_every_new_node_gets_it_in_its_base_steps():
    from oy_deploy import config
    s = config.parse({"mesh_name": "t", "operator_keys": ["a" * 64],
                      "node": [{"id": "hub-1", "zone": "eu", "ssh": "root@192.0.2.10"}]})
    titles = [st.title for st in steps.base(s, s.node("hub-1"))]
    assert titles.index("SSH: post-quantum key exchange only") == titles.index("SSH by key only") + 1
