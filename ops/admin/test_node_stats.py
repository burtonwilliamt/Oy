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

from testing import write_config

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
        self.assertEqual(set(c), {"rtt-as-3", "http", "yo-in"})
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

    def test_a_connector_stopped_out_of_rotation_is_off_not_down(self):
        """The units after the hub's are its tunnel connector: stopped while oy-deploy's rotation-off marker is there,
        "off" (grey on the page); without the marker, or the hub itself stopped, as it is (down)."""
        stopped = "LoadState=loaded\nActiveState=inactive\nSubState=dead\nActiveEnterTimestamp=\nNRestarts=0\n"
        run = lambda args, **kw: type("R", (), {"stdout": stopped})  # noqa: E731
        with tempfile.TemporaryDirectory() as d, patch.object(ns.subprocess, "run", run):
            marker = os.path.join(d, "rotation-off")
            with patch.object(ns, "ROTATION_OFF", marker):
                self.assertNotIn("off", ns.units("oy.service cloudflared-oy.service")["cloudflared-oy.service"])
                Path(marker).write_text("2026-12-05T11:27:51Z\n")
                u = ns.units("oy.service cloudflared-oy.service")
        self.assertEqual(u["cloudflared-oy.service"]["off"], "off: not in rotation")
        self.assertNotIn("off", u["oy.service"])

    def test_peers_from_the_environment(self):
        self.assertEqual(ns.peers("hub-1=100.76.56.87:7400 bad hub-4=100.70.185.21:7400"),
                         {"hub-1": ("100.76.56.87", 7400), "hub-4": ("100.70.185.21", 7400)})


class HealthTests(unittest.TestCase):
    def test_disk_of_the_data_and_root_once_per_filesystem(self):
        with tempfile.TemporaryDirectory() as d:
            out = ns.disk((d, d, "/no/such/dir"))
        self.assertEqual(len(out), 2)
        self.assertTrue(0 <= out[0]["used_pct"] <= 100 and out[0]["free"] >= 0, out)
        self.assertIn("error", out[1])

    def test_offset_from_timesyncd_in_its_units(self):
        status = "       Server: 185.125.190.56 (ntp.ubuntu.com)\n       Offset: {}\n        Delay: 21.4ms\n"
        for text, ms in (("-312us", -0.312), ("+1.234ms", 1.234), ("+2.5s", 2500.0), ("-5min 3s", -303000.0), ("-5min", -300000.0), ("soon", None)):
            self.assertEqual(ns.offset_ms(status.format(text)), ms, text)
        self.assertIsNone(ns.offset_ms("Server: x\n"))

    def run_with(self, outputs):
        """subprocess.run answering each command (by its first two words) from `outputs`; missing: not installed."""
        def run(args, **kw):
            key = " ".join(args[:2])
            if key not in outputs:
                raise FileNotFoundError(args[0])
            return type("R", (), {"returncode": 0, "stdout": outputs[key]})
        return patch.object(ns.subprocess, "run", run)

    def test_clock_from_timesyncd_then_chrony(self):
        with self.run_with({"timedatectl show": "yes\n", "timedatectl timesync-status": "  Offset: -40.5ms\n"}):
            self.assertEqual(ns.clock(), {"synced": True, "offset_ms": -40.5, "source": "timesyncd"})
        chrony = "A9FEA97B,169.254.169.123,3,1733300000.1,-2.000012,0.0001,0.0002,1.2,-0.01,0.05,0.0003,0.0004,64.0,Normal\n"
        with self.run_with({"timedatectl show": "no\n", "chronyc -c": chrony}):
            self.assertEqual(ns.clock(), {"synced": False, "offset_ms": -2000.012, "source": "chrony"})
        with self.run_with({}):
            self.assertEqual(ns.clock(), {"synced": None, "offset_ms": None, "source": None})

    def test_warnings_over_80_percent_unsynced_or_more_than_a_second_off(self):
        ok_disk = [{"path": "/var/lib/oy/murmur", "used_pct": 80.0, "free": 1}]
        self.assertEqual(ns.warnings(ok_disk, {"synced": True, "offset_ms": -999.0}), [])
        self.assertEqual(ns.warnings(ok_disk, {"synced": None, "offset_ms": None}), [], "unknown is no warning")
        full = [{"path": "/", "used_pct": 91.5, "free": 1}, {"path": "/x", "error": "gone"}]
        self.assertEqual(ns.warnings(full, {"synced": False, "offset_ms": 300_000.0}),
                         ["disk / 91.5 % full", "clock not NTP-synchronized", "clock +300.0 s off"])

    def test_health_in_each_round_and_a_change_in_the_journal(self):
        with patch.object(ns, "disk", lambda: [{"path": "/", "used_pct": 85.0, "free": 1}]), \
             patch.object(ns, "clock", lambda: {"synced": True, "offset_ms": 1.0, "source": "timesyncd"}), \
             patch.object(ns, "_warned", {"last": []}), patch("sys.stderr") as err:
            h = ns.health()
            ns.health()
        self.assertEqual(h["warnings"], ["disk / 85 % full"])
        self.assertEqual("".join(c.args[0] for c in err.write.call_args_list if c.args[0].strip()).count("85 % full"), 1)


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
        ns._stray_body = b'{"id":"hub-4","messages":{"n":3}}'
        with urllib.request.urlopen(base + "/stray.json") as r:
            self.assertEqual(json.load(r)["messages"], {"n": 3})
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(base + "/other")


class AdminFetchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name, "node.json")
        env = patch.dict(os.environ, {
            "ADMIN_USER": "test", "ADMIN_PASSWORD_HASH": "unused", "ADMIN_SESSION_KEY": "00", "ACCESS_TEAM": "invalid",
            "ACCESS_AUD": "test", "STATE_DIRECTORY": tmp.name,
            "ADMIN_CONFIG": write_config(tmp.name, live={"node_stats": str(self.file), "nodes": [
                {"id": "hub-1", "zone": "fsn1", "stats": "local"}, {"id": "hub-9", "zone": "x", "stats": "127.0.0.1:9"}]},
                dev={"nodes": [{"id": "hub-1", "zone": "fsn1"}]})})
        env.start()
        self.addCleanup(env.stop)
        spec = importlib.util.spec_from_file_location("admin", HERE / "admin.py")
        self.admin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.admin)

    def test_this_node_from_its_file_the_others_listed_with_their_error(self):
        self.assertEqual(self.admin._nodes("live", 1), [])  # none answers: the card as before
        self.file.write_text(json.dumps({"id": "hub-1", "role": "leader"}))
        nodes = self.admin._nodes("live", 2)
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
        self.assertEqual(self.admin._nodes("dev", 3), [])  # its members have no stats
        self.assertEqual(self.admin._nodes("other", 3), [])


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

    def test_each_fresh_nodes_own_warnings_for_the_status(self):
        source = (HERE / "app.js").read_text()
        fn = source[source.index("// <mesh-view>"):source.index("// </node-stats-view>")]
        now = 100 * 3_600_000
        nodes = [{**node("hub-1", "fsn1", "leader", 100, {}), "health": {"warnings": []}},
                 {**node("hub-4", "nrt", "learner", 100, {}), "health": {"warnings": ["disk / 85 % full", "clock +2.0 s off"]}},
                 {**node("hub-5", "ord", "learner", 90, {}), "health": {"warnings": ["clock not NTP-synchronized"]}},  # stale
                 {"id": "hub-6", "name": "hub-6", "unreachable": "timed out"}, node("hub-7", "fsn1", "learner", 100, {})]
        script = fn + "\nconst c = JSON.parse(process.argv[1]);\nconsole.log(JSON.stringify([nodeWarnings(c.nodes, c.now), nodeWarnings(null, 0)]));\n"
        out = subprocess.run(["node", "-e", script, json.dumps({"nodes": nodes, "now": now})], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(out.stdout), [[{"label": "Tokyo", "text": "disk / 85 % full"},
                                                   {"label": "Tokyo", "text": "clock +2.0 s off"}], []])

    def test_the_header_dials_the_busiest_node_and_the_whole_network(self):
        source = (HERE / "app.js").read_text()
        fn = source[source.index("// <mesh-view>"):source.index("// </node-stats-view>")]
        now = 100 * 3_600_000
        sys = lambda cpu, used, disk, rx: {"cpu": cpu, "rx_per_s": rx, "tx_per_s": rx / 2, "load": [0.5, 0.4, 0.3],  # noqa: E731
                                           "memory": {"total": 100, "available": 100 - used}, "disk": {"total": 10, "used": disk}}
        nodes = [{**node("hub-1", "fsn1", "leader", 100, {}), "system": sys(10, 30, 2, 1000)},
                 {**node("hub-4", "nrt", "learner", 100, {}), "system": sys(70, 20, 9, 3000)},
                 {**node("hub-5", "ord", "learner", 90, {}), "system": sys(99, 99, 10, 9999)},  # not heard from: out
                 {"id": "hub-6", "name": "hub-6", "unreachable": "timed out"}]
        script = fn + ("\nconst c = JSON.parse(process.argv[1]); const m = meshSystem(c.nodes, c.now);"
                       "\nconsole.log(JSON.stringify([m.cpu.label, m.mem.label, m.disk.label, m.rx, m.tx, m.rows.length,"
                       " meshSystem([], 0)]));\n")
        out = subprocess.run(["node", "-e", script, json.dumps({"nodes": nodes, "now": now})], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(out.stdout), ["Tokyo", "Falkenstein", "Tokyo", 4000, 2000, 2, None])

    def test_each_round_has_the_servers_own_figures(self):
        first, second = ns.system(), ns.system()
        self.assertIn("memory", second)
        self.assertIn("disk", second)
        self.assertGreaterEqual(second.get("cpu", 0), 0)
        self.assertNotIn("error", first)

    def test_none_without_nodes(self):
        self.assertIsNone(self.view([], 0))
        self.assertIsNone(self.view(None, 0))


if __name__ == "__main__":
    unittest.main()
