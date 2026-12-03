#!/usr/bin/env python3
"""Draw the lines-of-code chart for README.md: python3 -I dev/loc-chart.py (stdlib and Chromium).

Writes the numbers into dev/loc-chart.html and renders it with headless Chromium to dev/loc-chart.png, which the README
shows: a line of lines per day without tests, and one bar of today's code by part, each label under its part.

Each day counts the tree of main's last commit that day (first parents, UTC days, clock regressions clamped, a day
without commits carries the day before), up to today: lines of source per part, blanks and comments included, binary
files skipped. The days before Oy's own first commit are the history of the protocol, server and deploy tool imported
from YoAgain/yo (shaded). A mark is a commit drawn at its own time, with the line just before it and just after it,
so a jump there has its reason beside it: the repository's start (the import) and the client core's import from Yo.
Test code counts apart as Tests: files in test directories or named as tests, and in Rust files everything from
`#[cfg(test)]` on. Only committed main history counts, never the working tree.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import math
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SOURCE = {".rs", ".swift", ".kt", ".kts", ".py", ".sh", ".bash", ".c", ".h", ".cpp", ".hpp", ".m", ".mm",
          ".js", ".jsx", ".ts", ".tsx", ".css", ".html", ".sql", ".proto"}
TITLE = "Lines of code per day, without tests"
# Today's parts, in the bar's order, and the brackets over them.
GROUPS = (("Protocol", ("Protocol",)), ("Client", ("Client", "Reference")), ("Server", ("Server",)),
          ("Ops", ("Ops",)), ("Tests", ("Tests",)))
COLORS = {"Protocol": "#9b59b6", "Client": "#e67e22", "Reference": "#f1c40f", "Server": "#3498db", "Ops": "#2ecc71",
          "Tests": "#59636e"}
# Commits marked on the line: (commit, label).
MARKS = (("00fc6e5", "Oy repo starts"), ("77ce3d1", "client/ imported from Yo"))
# Shaded spans: (label, from the first day to this mark's commit).
BANDS = (("Imported from Yo", "00fc6e5"),)
# Path prefixes by part, the first match counts: today's layout (client/reference/, ops/), the one before it (cli/,
# deploy/, server/admin/) and the imported history's own (core/wire/ the protocol, hub/ the server, admin/).
PARTS = (("protocol/", "Protocol"), ("core/wire/", "Protocol"), ("client/reference/", "Reference"),
         ("client/", "Client"), ("core/client/", "Client"), ("cli/", "Reference"), ("server/admin/", "Ops"),
         ("server/", "Server"), ("hub/", "Server"), ("ops/", "Ops"), ("deploy/", "Ops"), ("admin/", "Ops"),
         ("tests/", "Tests"), ("dev/tests/", "Tests"))


def part(path):
    """Which part a source file belongs to, or None (dev/ tools and docs are not counted)."""
    if Path(path).suffix.lower() not in SOURCE:
        return None
    name = next((name for prefix, name in PARTS if path.startswith(prefix)), None)
    return "Tests" if name and is_test(path) else name


def is_test(path):
    """Test code: anything under a tests/test/androidTest/fuzz directory, or a file named as a test."""
    parts = path.lower().split("/")
    stem = Path(path).stem.lower()
    return (any(p in ("tests", "test", "androidtest", "testdata", "fuzz") for p in parts[:-1])
            or stem.endswith(("_test", "_tests", "test", "tests")) or stem.startswith("test_"))


def test_lines(lines):
    """A Rust file's test lines: everything from its `#[cfg(test)]` on."""
    cut = next((i for i, line in enumerate(lines) if line.strip() == b"#[cfg(test)]"), len(lines))
    return len(lines) - cut


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args])


def counts_at(commit):
    """Lines per part in the tree of one commit, test code under Tests."""
    totals = {}
    names = [n.decode("utf-8", "surrogateescape") for n in git("ls-tree", "-r", "-z", "--name-only", commit).split(b"\0") if n]
    wanted = [n for n in names if part(n)]
    if not wanted:
        return totals
    blobs = subprocess.run(["git", "-C", str(ROOT), "cat-file", "--batch"], check=True, capture_output=True,
                           input="".join(f"{commit}:{n}\n" for n in wanted).encode()).stdout
    at = 0
    for name in wanted:
        header_end = blobs.index(b"\n", at)
        size = int(blobs[at:header_end].split()[2])
        body = blobs[header_end + 1:header_end + 1 + size]
        at = header_end + 1 + size + 1
        if b"\0" in body[:8000]:
            continue
        lines = body.split(b"\n")
        kind = part(name)
        tests = len(lines) if kind == "Tests" else test_lines(lines) if name.endswith(".rs") else 0
        totals[kind] = totals.get(kind, 0) + len(lines) - tests
        totals["Tests"] = totals.get("Tests", 0) + tests
    return totals


def code(counts):
    return sum(n for kind, n in counts.items() if kind != "Tests")


def day_of(stamp):
    return datetime.fromtimestamp(int(stamp), timezone.utc).date()


def history():
    """The line: a point per day from the first commit to today (x = 0, 1, …), and each mark's commit at its own
    time within its day (x between the day before and its day) with the line just before it and just after it."""
    raw = git("log", "main", "--first-parent", "--reverse", "--format=%H %ct").decode().split()
    if not raw:
        raise SystemExit("main has no commits")
    last, day = {}, None
    for commit, stamp in zip(raw[::2], raw[1::2]):
        day = max(day, day_of(stamp)) if day else day_of(stamp)
        last[day] = commit
    first = min(last)
    end = max(max(last), datetime.now(timezone.utc).date())
    points, commit = [], None
    for i in range((end - first).days + 1):
        commit = last.get(first + timedelta(days=i), commit)
        points.append([i, code(counts_at(commit))])
    dots = [p[0] for p in points]
    marks = []
    for ref, label in MARKS:
        full, stamp = git("log", "-1", "--format=%H %ct", ref).decode().split()
        when = datetime.fromtimestamp(int(stamp), timezone.utc)
        at = (when.date() - first).days - 1 + (when - when.replace(hour=0, minute=0, second=0)).seconds / 86400
        before, after = code(counts_at(full + "^1")), code(counts_at(full))
        points += [[at - 1e-6, before], [at, after]]
        marks.append({"x": at, "label": label, "ref": ref})
    bands = [{"x0": 0, "x1": next(m["x"] for m in marks if m["ref"] == ref), "label": label} for label, ref in BANDS]
    points.sort(key=lambda p: p[0])
    points[0].append(True)
    n = len(dots)
    step = max(1, math.ceil(n / 12))
    xlabels = [[i, f"Day {i + 1}"] for i in range(0, n, step)]
    if (n - 1) % step:
        xlabels = [l for l in xlabels if n - 1 - l[0] >= step * 0.75] + [[n - 1, f"Day {n}"]]
    return {"points": points, "dots": dots, "xmax": n - 1, "xlabels": xlabels, "marks": marks,
            "bands": bands}


def main():
    data = history()
    today = counts_at("main")
    data.update(title=TITLE, colors=COLORS,
                groups=[[name, [[p, today.get(p, 0)] for p in parts]] for name, parts in GROUPS])
    page = (ROOT / "dev" / "loc-chart.html").read_text().replace("DATA", json.dumps(data))
    browser = shutil.which("chromium") or shutil.which("google-chrome-stable") or shutil.which("google-chrome")
    if not browser:
        raise SystemExit("needs Chromium to render the chart")
    with tempfile.TemporaryDirectory() as tmp:
        html = Path(tmp) / "chart.html"
        html.write_text(page)
        out = ROOT / "dev" / "loc-chart.png"
        subprocess.run([browser, "--headless=new", f"--user-data-dir={tmp}/profile", "--disable-gpu", "--hide-scrollbars",
                        "--force-device-scale-factor=2", "--window-size=900,440", f"--screenshot={out}", str(html)],
                       check=True, capture_output=True, timeout=60)
    readme = ROOT / "README.md"
    text = readme.read_text()
    start, end = "<!-- loc -->", "<!-- /loc -->"
    if start not in text or end not in text:
        raise SystemExit("README.md has no <!-- loc --> … <!-- /loc --> block")
    block = f"{start}\n![Lines of code: per day and by part](dev/loc-chart.png)\n{end}"
    before, rest = text.split(start, 1)
    after = rest.split(end, 1)[1]
    readme.write_text(before + block + after)


if __name__ == "__main__":
    main()
