"""Build colours by support: the newest allowed build green through the oldest allowed yellow, below the minimum red."""
import json
import re
import subprocess
import unittest
from pathlib import Path


class ReleaseColorTests(unittest.TestCase):
    def test_scale(self):
        src = Path(__file__).with_name("app.js").read_text()
        fn = re.search(r"// @release-color\n(.*?)// @end", src, re.S).group(1)
        calls = "[releaseColor(0, 3), releaseColor(1, 3), releaseColor(2, 3), releaseColor(0, 1), releaseColor(-1, 3, true)]"
        out = subprocess.run(["node", "-e", fn + f"console.log(JSON.stringify({calls}))"],
                             capture_output=True, text=True, check=True).stdout
        c = json.loads(out)
        hue = [int(re.search(r"hsl\((\d+)", x).group(1)) for x in c]
        self.assertEqual(hue[0], 135)  # newest: green
        self.assertTrue(hue[0] > hue[1] > hue[2] >= 45)  # oldest still taken: yellow
        self.assertEqual(hue[3], 135)  # the only one: green
        self.assertEqual(hue[4], 4)  # below the minimum: red


    def test_bands_coloured_by_where_they_stand(self):
        """With each build's state (users.py app_builds): the current release green, a fresher one lighter green, one
        release behind yellow, two amber, below the minimum red; the newest band is not green just for being newest."""
        src = Path(__file__).with_name("app.js").read_text()
        fn = "".join(re.search(rf"// @{k}\n(.*?)// @end", src, re.S).group(1) for k in ("release-color", "release-groups"))
        apps = {"android/202612051232": ["1.0.3-RC1", "fresh"], "android/202612032353": ["1.0.2", "current"],
                "android/202612012153": ["1.0.0-RC46", "update"], "android/202611261721": ["1.0.0-RC46", "update"],
                "android/202611201200": ["1.0.0-RC40", "update"], "android/202610010000": ["1.0.0-RC1", "update"]}
        js = (fn + f"const a = {json.dumps(apps)};"
              "const g = releaseGroups(Object.keys(a), (x) => a[x][0], (x) => x < 'android/202611000000', (x) => a[x][1]);"
              "console.log(JSON.stringify(g.map((x) => [x.name, x.color])));")
        out = dict(json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout))
        hue = {k: int(re.search(r"hsl\((\d+)", v).group(1)) for k, v in out.items()}
        self.assertEqual(list(out), ["1.0.3-RC1", "1.0.2", "1.0.0-RC46", "1.0.0-RC40", "Below minimum"])
        self.assertEqual(hue["1.0.2"], 135)  # the current release
        self.assertTrue(hue["1.0.3-RC1"] > 135)  # fresher: a lighter green
        self.assertTrue(60 >= hue["1.0.0-RC46"] > hue["1.0.0-RC40"] > hue["Below minimum"])  # behind: yellow, amber
        self.assertEqual(hue["Below minimum"], 4)


    def test_last_seen_by_the_utc_day(self):
        src = Path(__file__).with_name("app.js").read_text()
        fn = re.search(r"// @seen-day\n(.*?)// @end", src, re.S).group(1)
        day, now = 86_400_000, 20_793 * 86_400_000 + 3_600_000  # 6 Dec 2026, 01:00 UTC
        calls = [now - 1, now - 2 * 3_600_000, 20_792 * day, 20_791 * day + 5, 20_400 * day, 0, None]
        js = fn + f"console.log(JSON.stringify({json.dumps(calls)}.map((ms) => seenDayOf(ms, {now}))))"
        out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)
        # 23:00 the day before is "yesterday", not "today" (two hours ago).
        self.assertEqual(out, ["today", "yesterday", "yesterday", "Dec 4", "Nov 8, 2025", "–", "–"])


if __name__ == "__main__":
    unittest.main()
