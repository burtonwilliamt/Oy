"""Every node's own numbers for the Mesh card: oy_node_stats.py (counts from local.db, the probes' slots, the
read-only socket), admin.py's fetch of all of them, and the card's pure view (app.js, run in node)."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import unittest
import urllib.request
from unittest.mock import patch

HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location("oy_node_stats", HERE / "oy_node_stats.py")
ns = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ns)
HOUR = 500_000
NOW = HOUR * 3_600_000 + 1_800_000


class CountsTests(unittest.TestCase):
    def test_last_24_hours_per_kind_the_running_hour_last(self):
        with tempfile.TemporaryDirectory() as d:
            db = sqlite3.connect(os.path.join(d, "local.db"))
            db.execute("CREATE TABLE stat (metric TEXT, key TEXT, hour INTEGER, value INTEGER)")
            db.executemany("INSERT INTO stat VALUES (?, ?, ?, ?)", [
                ("rtt-as-3", "", HOUR, 2), ("rtt-as-3", "", HOUR - 23, 1), ("rtt-as-3", "", HOUR - 24, 9),
                ("http", "", HOUR, 100), ("http", "x", HOUR, 7), ("yo-in", "", HOUR, 5)])
            db.commit()
            db.close()
            c = ns.counts(NOW, d)
        self.assertEqual(set(c), {"rtt-as-3", "http"})
        self.assertEqual((c["rtt-as-3"][0], c["rtt-as-3"][23], sum(c["rtt-as-3"])), (1, 2, 3))
        self.assertEqual(c["http"][23], 100)

    def test_units_states_and_a_unit_that_is_not_there(self):
        shows = {"oy.service": "LoadState=loaded\nActiveState=active\nSubState=running\nActiveEnterTimestamp=@1700000000\nNRestarts=2\n",
                 "gone.service": "LoadState=not-found\nActiveState=inactive\nSubState=dead\nActiveEnterTimestamp=\nNRestarts=0\n"}
        run = lambda args, **kw: type("R", (), {"stdout": shows[args[2]]})  # noqa: E731
        with patch.object(ns.subprocess, "run", run):
            u = ns.units("oy.service gone.service")
        self.assertEqual(u["oy.service"], {"state": "active", "sub": "running", "since": 1700000000, "restarts": 2})
        self.assertEqual(u["gone.service"]["state"], "not-found")
        self.assertEqual(ns.units(""), {})

    def test_peers_from_the_environment(self):
        self.assertEqual(ns.peers("hub-1=100.76.56.87:7400 bad hub-4=100.70.185.21:7400"),
                         {"hub-1": ("100.76.56.87", 7400), "hub-4": ("100.70.185.21", 7400)})


class HistoryTests(unittest.TestCase):
    def test_ten_minute_slots_average_and_failures_kept_across_a_restart(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "probes.json")
            h = ns.History(path)
            end = 1000 * 60 + 5
            h.add(end - 2000, {"edge": 1, "mesh": {}})  # older than 24 h: dropped
            h.add(end - 1, {"edge": 10, "cold": 30, "mesh": {"hub-1": 200}})
            h.add(end, {"edge": 20, "cold": None, "mesh": {"hub-1": None}})
            s = ns.History(path).slots(end)
        self.assertEqual(len(s["edge"]), ns.SLOTS)
        self.assertEqual(s["start_min"] + (ns.SLOTS - 1) * ns.STEP, end - end % ns.STEP)
        self.assertEqual(s["edge"][-1], [15.0, 0])
        self.assertEqual(s["cold"][-1], [30.0, 1])
        self.assertEqual(s["mesh"], {"hub-1": [[None, 0]] * (ns.SLOTS - 1) + [[200.0, 1]]})
        self.assertEqual(s["edge"][0], [None, 0])


class ServeTests(unittest.TestCase):
    def test_serves_node_json_only(self):
        from http.server import ThreadingHTTPServer
        ns._body = b'{"id":"hub-4"}'
        server = ThreadingHTTPServer(("127.0.0.1", 0), ns.Serve)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"
        with urllib.request.urlopen(base + "/node.json") as r:
            self.assertEqual(json.load(r), {"id": "hub-4"})
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(base + "/other")


class AdminFetchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name, "node.json")
        env = patch.dict(os.environ, {
            "ADMIN_USER": "test", "ADMIN_PASSWORD_HASH": "unused", "ADMIN_SESSION_KEY": "00", "ACCESS_TEAM": "invalid",
            "ACCESS_AUD": "test", "STATE_DIRECTORY": tmp.name, "NODE_STATS_FILE": str(self.file),
            "NODE_STATS_PEERS": "hub-9=127.0.0.1:9"})
        env.start()
        self.addCleanup(env.stop)
        spec = importlib.util.spec_from_file_location("admin", HERE / "admin.py")
        self.admin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.admin)

    def test_this_node_from_its_file_the_others_listed_with_their_error(self):
        self.assertEqual(self.admin._nodes(1), [])  # none answers: the card as before
        self.file.write_text(json.dumps({"id": "hub-1", "role": "leader"}))
        nodes = self.admin._nodes(2)
        self.assertEqual([(n["name"], n.get("role")) for n in nodes], [("hub-1", "leader"), ("hub-9", None)])
        self.assertIn("unreachable", nodes[1])

    def test_the_mesh_lines_get_every_nodes_own_round_trips_learner_to_learner_too(self):
        now = 10_000_000
        status = {"node": "fsn1", "id": "hub-1", "at_ms": now, "peers": {
            "nrt": {"online": True, "rtt_ms": None, "id": "hub-4"}, "ord": {"online": True, "rtt_ms": None, "id": "hub-5"}}}
        probe = lambda mesh: {"last": {"mesh": mesh}}  # noqa: E731
        nodes = [{"id": "hub-1", "at_ms": now, "probe": probe({"hub-4": 252.0, "hub-5": 109.0})},
                 {"id": "hub-4", "at_ms": now, "probe": probe({"hub-1": 251.0, "hub-5": 145.0})},
                 {"id": "hub-5", "at_ms": now - 600_000, "probe": probe({"hub-1": 108.0, "hub-4": None})}]  # stale
        m = self.admin.mesh_with_probes(status, nodes, now)
        self.assertEqual((m["peers"]["nrt"]["rtt_ms"], m["peers"]["ord"]["rtt_ms"]), (252.0, 109.0))
        self.assertEqual(m["peers"]["nrt"]["view"]["ord"], {"online": True, "rtt_ms": 145.0, "last_ok_ms": now, "error": None})
        self.assertEqual(m["peers"]["nrt"]["view"]["fsn1"]["rtt_ms"], 251.0)
        self.assertNotIn("view", m["peers"]["ord"])
        nodes[2]["at_ms"] = now
        self.assertFalse(self.admin.mesh_with_probes(status, nodes, now)["peers"]["ord"]["view"]["nrt"]["online"])
        self.assertIs(self.admin.mesh_with_probes(status, [], now), status)
        self.assertIsNone(self.admin.mesh_with_probes(None, nodes, now))

    def test_nothing_without_node_stats_anywhere(self):
        os.environ["NODE_STATS_PEERS"] = ""
        self.assertEqual(self.admin._nodes(3), [])


def node(id, zone, role, hour, counts, mesh=None, at=None):
    return {"id": id, "zone": zone, "role": role, "hour": hour, "at_ms": at if at is not None else hour * 3_600_000,
            "lag": 0, "counts": counts, "probe": {"step": 10, "start_min": 0, "edge": [[20, 0], [None, 1], [18, 0]],
            "mesh": mesh or {}, "last": {"warm": 18, "cold": 60, "colo": "NRT", "mesh": {k: v[-1][0] for k, v in (mesh or {}).items()}}}}


@unittest.skipUnless(shutil.which("node"), "node not installed")
class ViewTests(unittest.TestCase):
    def view(self, nodes, now):
        source = (HERE / "app.js").read_text()
        fn = source[source.index("// <mesh-view>"):source.index("// </node-stats-view>")]
        script = fn + "\nconst c = JSON.parse(process.argv[1]);\nconsole.log(JSON.stringify(nodeStatsView(c.nodes, c.now)));\n"
        out = subprocess.run(["node", "-e", script, json.dumps({"nodes": nodes, "now": now})], capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_continents_over_all_nodes_and_per_node_with_probes_to_the_leader(self):
        tokyo_as = [0] * 23 + [4]
        nodes = [node("hub-1", "fsn1", "leader", 100, {"rtt-eu-0": [0] * 23 + [9], "rtt-eu-3": [0] * 23 + [1],
                                                       "rtt-as-4": [0] * 23 + [1], "http": [10] * 24, "http-5xx": [1] + [0] * 23}),
                 # an hour behind: its last hour is the leader's hour 22
                 node("hub-4", "nrt", "learner", 99, {"rtt-as-1": tokyo_as, "http": [1] * 24},
                      mesh={"hub-1": [[250, 0], [None, 2], [248, 0]]}, at=100 * 3_600_000),
                 {"name": "hub-5", "id": "hub-5", "unreachable": "timed out"}]
        v = self.view(nodes, 100 * 3_600_000 + 60_000)
        self.assertEqual(v["end"], 100)
        asia = next(r for r in v["regions"] if r["region"] == "as")
        self.assertEqual((asia["reports"], round(asia["share"])), (5, 80))
        self.assertEqual(asia["hours"][22], [0, 4, 0, 0, 0])
        self.assertEqual(asia["hours"][23], [0, 0, 0, 0, 1])
        eu = next(r for r in v["regions"] if r["region"] == "eu")
        self.assertEqual((eu["reports"], eu["share"]), (10, 90))
        fsn, nrt, ord_ = v["nodes"]
        self.assertEqual((fsn["label"], fsn["requests"], fsn["e5xx"], fsn["mesh"]), ("Falkenstein", 240, 1, None))
        self.assertEqual([r["region"] for r in fsn["regions"]], ["eu", "as"])
        self.assertEqual((nrt["label"], nrt["requests"], nrt["mesh"]["to"], nrt["mesh"]["last"]), ("Tokyo", 23, "Falkenstein", 248))
        self.assertEqual((nrt["mesh"]["slots"], nrt["mesh"]["fails"]), ([250, None, 248], 2))
        self.assertEqual((nrt["edge"]["last"], nrt["edge"]["slots"], nrt["edge"]["fails"]), (18, [20, None, 18], 1))
        self.assertTrue(nrt["stale"] is False)
        self.assertEqual((ord_["label"], ord_["unreachable"]), ("HUB-5", "timed out"))

    def test_none_without_nodes(self):
        self.assertIsNone(self.view([], 0))
        self.assertIsNone(self.view(None, 0))


if __name__ == "__main__":
    unittest.main()
