"""For the tests: an admin configuration of their own (envs.py), the example's environments "live" and "dev" with
some keys changed. Not installed on a node."""
import json
import os
import tomllib
from pathlib import Path

EXAMPLE = Path(__file__).with_name("admin.example.toml")


def value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, str):
        return json.dumps(v)
    if isinstance(v, list):
        return "[" + ", ".join(value(x) for x in v) + "]"
    return "{ " + ", ".join(f"{json.dumps(k)} = {value(x)}" for k, x in v.items()) + " }"


def write_config(directory, live=None, dev=None, **top) -> str:
    """ADMIN_CONFIG for a test: the example's environments with `live` and `dev` keys over them (a key set to None
    leaves it out), and top-level settings."""
    raw = tomllib.loads(EXAMPLE.read_text())
    lines = [f"{k} = {value(v)}" for k, v in {**{k: v for k, v in raw.items() if k != "environment"}, **top}.items()]
    for env, over in zip(raw["environment"], (live or {}, dev or {})):
        env = {k: v for k, v in {**env, **over}.items() if v is not None}
        tables = {k: env.pop(k) for k in ("services", "release_names") if isinstance(env.get(k), dict)}
        lines += ["", "[[environment]]", *(f"{k} = {value(v)}" for k, v in env.items())]
        for name, table in tables.items():
            lines += ["", f"[environment.{name}]", *(f"{json.dumps(k)} = {value(v)}" for k, v in table.items())]
    path = os.path.join(str(directory), "admin.toml")
    Path(path).write_text("\n".join(lines) + "\n")
    return path
