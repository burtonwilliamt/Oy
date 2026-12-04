"""The Mesh card (app.js's pure part, run in node) and the mesh part of stats.json: an environment's members from its
status file (by zone, shown by city), each line the round trip of both directions, green or red; a stale file makes
everything red."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from testing import write_config

SOURCE = (Path(__file__).with_name("app.js")).read_text()
FN = SOURCE[SOURCE.index("// <mesh-view>"):SOURCE.index("// </mesh-view>")]
HISTORY_FN = SOURCE[SOURCE.index("// <mesh-history-view>"):SOURCE.index("// </mesh-history-view>")]
NOW = 1_800_000_000_000


def up(rtt):
    return {"online": True, "rtt_ms": rtt, "last_ok_ms": NOW - 1000, "error": None}


DOWN = {"online": False, "rtt_ms": None, "last_ok_ms": NOW - 60000, "error": "ping timed out"}
STATUS = {"node": "fsn1", "version": "0.1.0", "at_ms": NOW - 1000, "peers": {
    "nrt": {**up(252.0), "view": {"fsn1": up(254.0), "nbg1": DOWN}},
    "nbg1": {**up(107.0), "view": {"fsn1": up(106.0), "nrt": DOWN}}}}


def view(status, now=NOW):
    script = FN + "\nconst c = JSON.parse(process.argv[1]);\nconsole.log(JSON.stringify(meshView(c.m, c.now)));\n"
    out = subprocess.run(["node", "-e", script, json.dumps({"m": status, "now": now})], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class MeshViewTests(unittest.TestCase):
    def test_lines_both_directions_green_or_red_details_in_the_hover(self):
        v = view(STATUS)
        self.assertEqual([(n["label"], n["state"]) for n in v["nodes"]], [("Falkenstein", "ok"), ("Nuremberg", "ok"), ("Tokyo", "ok")])
        self.assertEqual([(e["a"], e["b"], e["rtt"], e["state"]) for e in v["edges"]],
                         [("fsn1", "nbg1", 107, "ok"), ("fsn1", "nrt", 253, "ok"),
                          ("nbg1", "nrt", None, "bad")])
        self.assertEqual((v["up"], v["total"]), (3, 3))
        self.assertEqual([d["label"] for d in v["dirs"]],
                         ["Falkenstein → Nuremberg", "Nuremberg → Falkenstein", "Falkenstein → Tokyo", "Tokyo → Falkenstein", "Nuremberg → Tokyo", "Tokyo → Nuremberg"])
        self.assertEqual([d["value"] for d in v["dirs"]], ["107 ms", "106 ms", "252 ms", "254 ms", "down", "down"])
        self.assertIn({"label": "Error", "value": "ping timed out"}, v["dirs"][4]["tip"]["rows"])
        self.assertEqual(v["edges"][0]["tip"]["head"], "Falkenstein – Nuremberg")
        self.assertEqual([(r.get("label"), r.get("value")) for r in v["edges"][0]["tip"]["rows"][:2]],
                         [("Falkenstein → Nuremberg", "107 ms"), ("Nuremberg → Falkenstein", "106 ms")])
        self.assertIn({"label": "Error", "value": "ping timed out"}, v["edges"][2]["tip"]["rows"])
        rows = [(r.get("label"), r.get("value")) for r in v["rows"]]
        self.assertIn(("Falkenstein → Nuremberg", "107 ms"), rows)
        self.assertIn(("Nuremberg → Tokyo", "down"), rows)
        self.assertIn(("Error", "ping timed out"), rows)
        self.assertFalse(v["ok"])

    def test_rtt_shares(self):
        script = FN + HISTORY_FN + """
          const assert = require('node:assert/strict');
          const r = userRttView([[2, 1, 3, 0, 4], [0, 0, 0, 0, 0], [0, 0, 1, 0, 0]],
                                ["first", "second", "third"], "Europe", String);
          assert.deepEqual(r.values, [30, null, 0]);
          assert.equal(r.tip(0).head, "first");
          assert.deepEqual(r.tip(0).rows.slice(1).map(r => r.value), [10, "30", 2, 1, 3, 0, 4]);
        """
        subprocess.run(["node", "-e", script], check=True)

    def test_nodes_by_city_with_the_zone_small_unknown_zones_as_they_are(self):
        status = {"node": "fsn1", "at_ms": NOW - 1000, "peers": {"nrt": up(250.0), "ord": up(110.0), "xyz9": up(5.0),
                                                                  "nbg1/hub-2": up(3.0)}}
        v = view(status)
        self.assertEqual([(n["label"], n["zone"]) for n in v["nodes"]],
                         [("Falkenstein", "fsn1"), ("Nuremberg hub-2", "nbg1/hub-2"), ("Tokyo", "nrt"), ("Chicago", "ord"), ("XYZ9", "xyz9")])
        self.assertEqual(v["dirs"][0]["label"], "Falkenstein → Nuremberg hub-2")

    def test_stale_status_is_all_red_and_none_is_none(self):
        v = view(STATUS, NOW + 60000)
        self.assertEqual({n["state"] for n in v["nodes"]} | {e["state"] for e in v["edges"]}, {"bad"})
        self.assertEqual([d["state"] for d in v["dirs"]], ["bad"] * 6)
        self.assertIsNone(view(None))


class MeshStatsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.status = Path(tmp.name, "status.json")
        env = patch.dict(os.environ, {
            "ADMIN_USER": "test", "ADMIN_PASSWORD_HASH": "unused", "ADMIN_SESSION_KEY": "00", "ACCESS_TEAM": "invalid",
            "ACCESS_AUD": "test", "STATE_DIRECTORY": tmp.name,
            "ADMIN_CONFIG": write_config(tmp.name, live={"status_dir": tmp.name}, dev={"status_dir": tmp.name + "/none"})})
        env.start()
        self.addCleanup(env.stop)
        spec = importlib.util.spec_from_file_location("admin", Path(__file__).with_name("admin.py"))
        self.admin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.admin)

    def test_reads_the_environments_status_file_or_none(self):
        self.assertIsNone(self.admin.mesh("live"))
        self.status.write_text(json.dumps(STATUS))
        self.assertEqual(self.admin.mesh("live"), STATUS)
        self.assertIsNone(self.admin.mesh("dev"))
        self.assertIsNone(self.admin.mesh("other"))


if __name__ == "__main__":
    unittest.main()
