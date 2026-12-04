"""oy-backup-pull.service: its ExecStart as systemd runs it, with a stand-in oy-deploy."""
import re
import subprocess
from pathlib import Path

UNIT = Path(__file__).resolve().parents[1] / "backup" / "oy-backup-pull.service"


def exec_start(home: Path) -> str:
    line = next(x for x in UNIT.read_text().splitlines() if x.startswith("ExecStart="))
    script = re.fullmatch(r"ExecStart=/bin/sh -c '(.*)'", line).group(1)
    return script.replace("%h", str(home)).replace("$$", "$")  # systemd's specifiers and $$ escape


def run(tmp_path, exit_code=0):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    stub = bin_dir / "oy-deploy"
    stub.write_text(f'#!/bin/sh\necho "oy-deploy $*" >> {tmp_path}/calls\nexit {exit_code}\n')
    stub.chmod(0o755)
    return subprocess.run(["/bin/sh", "-c", exec_start(tmp_path)], capture_output=True, text=True,
                          env={"PATH": f"{bin_dir}:/usr/bin:/bin"})


def configs() -> list[str]:
    script = exec_start(Path("/HOME"))
    return re.search(r"for c in (.*?); do", script).group(1).split()


def test_a_missing_config_fails_the_run_with_an_error(tmp_path):
    done = run(tmp_path)
    assert done.returncode == 1
    assert done.stderr.startswith("<3>oy-backup-pull: ") and "no such config" in done.stderr  # journal priority err
    assert not (tmp_path / "calls").exists()


def test_each_listed_config_is_pulled(tmp_path):
    for c in configs():
        path = Path(c.replace("/HOME", str(tmp_path)))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")
    done = run(tmp_path)
    assert done.returncode == 0, done.stderr
    calls = (tmp_path / "calls").read_text().splitlines()
    assert len(calls) == len(configs()) and all(" backup pull hub-1" in c for c in calls)
    assert run(tmp_path, exit_code=1).returncode == 1  # a failed pull fails the run
