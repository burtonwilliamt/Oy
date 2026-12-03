#!/usr/bin/env bash
# Nothing in Oy depends on an app built on it: no package of Yo in the dependency graph, no git source of YoAgain,
# no path out of this repository, no import of Yo's crates. Run from anywhere; CI runs it on every push.
set -euo pipefail
cd "$(dirname "$0")/.."
fail=0
meta=$(cargo metadata --format-version 1 --locked)
bad=$(python3 -c '
import json, os, sys
root = os.path.realpath(".")
m = json.load(sys.stdin)
for p in m["packages"]:
    name, src, path = p["name"], p.get("source") or "", os.path.realpath(p["manifest_path"])
    if name in ("yo", "yoip") or name.startswith(("yo-", "yo_")) or "yoagain" in src.lower():
        print(f"package {name} ({src or path})")
    elif not src and not path.startswith(root + os.sep):
        print(f"path dependency outside the repository: {name} ({path})")
' <<<"$meta")
if [ -n "$bad" ]; then echo "$bad"; fail=1; fi
if grep -rnE '\b(yo_core|yo-core|yo_ui|yo-ui|yo_bindings|yo-bindings|yo_cli|yo-cli)\b' \
    --include='*.rs' --include='*.toml' --include='*.py' protocol server deploy client cli tests 2>/dev/null; then
  echo "a Yo crate is named above"; fail=1
fi
[ $fail = 0 ] && echo "no-yo: nothing in Oy depends on Yo"
exit $fail
