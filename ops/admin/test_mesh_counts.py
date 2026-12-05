"""Each node counts what it took itself (a Yo where it was taken, its ack where it was fetched): the admin adds the
three nodes' counters up, never their levels, and says when one is missing or stale. A 3-node fixture: this node's
local.db (hub-1) and two members' counts.json (hub-4, hub-5) as oy_node_stats.py writes them."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from test_help import load
from testing import write_config

HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location("oy_node_stats", HERE / "oy_node_stats.py")
ns = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ns)
DAY = 86_400_000
NOW = 20_792 * DAY + 10 * 3_600_000  # 5 Dec 2026, 10:00 UTC
HOUR, MINUTE = NOW // 3_600_000, NOW // 60_000


def local_db(path, rows, minutes=()):
    db = sqlite3.connect(path)
    db.executescript("""CREATE TABLE stat (metric TEXT, key TEXT NOT NULL DEFAULT '', hour INTEGER, value INTEGER,
                            PRIMARY KEY (metric, key, hour));
                        CREATE TABLE stat_minute (kind TEXT, minute INTEGER, n INTEGER, PRIMARY KEY (kind, minute));
                        CREATE TABLE account (id, created_at);""")
    db.executemany("INSERT INTO stat VALUES (?, ?, ?, ?)", rows)
    db.executemany("INSERT INTO stat_minute VALUES (?, ?, ?)", minutes)
    db.commit()
    db.close()


class ExportTests(unittest.TestCase):
    def test_counters_by_the_hour_a_week_back_by_the_day_before_never_the_levels(self):
        with tempfile.TemporaryDirectory() as d:
            cut = (HOUR // 24 - ns.HOURLY_DAYS) * 24
            local_db(os.path.join(d, "local.db"), [
                ("yo-out", "", HOUR, 5), ("yo-out", "", cut, 7), ("yo-out", "", cut - 1, 3), ("yo-out", "", cut - 2, 4),
                ("bot-media:Chatbot", "", HOUR, 1), ("rtt-as-3", "", HOUR, 2), ("diagnostics:crash", "", HOUR, 1),
                ("deliveries", "", HOUR, 9), ("diag", "17", HOUR, 1),  # a report group's own count: not a counter
                ("active-48h", "", HOUR, 300), ("queue-envelopes", "", HOUR, 40), ("build:ios/1", "", HOUR, 2)],
                [("yo-in", MINUTE, 2), ("yo-in", MINUTE - 200, 9)])
            out = ns.counter_rows(NOW, d)
        self.assertEqual(out["cut"], cut)
        self.assertEqual(sorted(m for m, _, _ in out["hours"]),
                         ["bot-media:Chatbot", "deliveries", "diagnostics:crash", "rtt-as-3", "yo-out", "yo-out"])
        self.assertEqual(out["days"], [["yo-out", (cut - 1) // 24, 7]])  # two hours of the day before, summed
        self.assertEqual(out["minutes"], [["yo-in", MINUTE, 2]])


class SumTests(unittest.TestCase):
    """hub-1's local.db and the members' counts: 4 Dec's yo-out as counted live (5,478 + 23,709 + 2,476)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        yesterday = (HOUR // 24 - 1) * 24
        self.db = os.path.join(self.dir, "hub.sqlite")
        local_db(self.db, [("yo-out", "", yesterday + 9, 5478), ("yo-in", "", HOUR, 10), ("active-48h", "", HOUR, 300)],
                 [("yo-in", MINUTE, 1)])
        env = patch.dict(os.environ, {"STATE_DIRECTORY": self.dir, "ADMIN_CONFIG": write_config(self.dir, live={
            "data": self.db, "nodes": [{"id": "hub-1", "zone": "fsn1", "stats": "local"},
                                       {"id": "hub-4", "zone": "nrt", "stats": "127.0.0.1:1"},
                                       {"id": "hub-5", "zone": "ord", "stats": "127.0.0.1:2"}]})})
        env.start()
        self.addCleanup(env.stop)
        self.users = load("users")
        self.counts = Path(self.dir, "counts", "live")
        self.counts.mkdir(parents=True)

        def member(node, rows, at=NOW, days=(), minutes=()):
            (self.counts / f"{node}.json").write_text(json.dumps(
                {"id": node, "at_ms": at, "hour": HOUR, "hours": rows, "days": list(days), "minutes": list(minutes)}))
        self.member = member
        member("hub-4", [["yo-out", yesterday + 9, 23709], ["yo-in", HOUR, 20]], days=[["yo-out", HOUR // 24 - 20, 100]],
               minutes=[["yo-in", MINUTE, 3]])
        member("hub-5", [["yo-out", yesterday + 12, 2476], ["yo-in", HOUR, 30]])

    def snapshot(self):
        with patch.object(self.users.time, "time", return_value=NOW / 1000):
            return self.users.hub("live", self.db)

    def test_counters_summed_over_the_three_nodes_levels_not(self):
        h = self.snapshot()
        self.assertEqual(h["events"]["yo-out"]["days"][-2], 5478 + 23709 + 2476)  # 4 Dec: the three nodes' sum
        self.assertEqual(h["events"]["yo-out"]["total"], 5478 + 23709 + 2476 + 100)  # with hub-4's older days
        self.assertEqual(h["events"]["yo-in"]["hours"][-1], 10 + 20 + 30)
        self.assertEqual(h["events"]["yo-in"]["minutes"][-1], 1 + 3)
        self.assertEqual(h["live"]["minutes"][-1], 1 + 3)  # the header's live strip
        with sqlite3.connect(self.db) as db:  # the level as stored: one node's sample, never added up
            self.assertEqual(db.execute("SELECT value FROM stat WHERE metric = 'active-48h'").fetchone()[0], 300)
        self.assertEqual([(c["id"], c["error"]) for c in h["counted"]], [("this node", None), ("hub-4", None), ("hub-5", None)])

    def test_a_member_missing_or_stale_is_left_out_and_said_so(self):
        os.remove(self.counts / "hub-5.json")
        self.member("hub-4", [["yo-in", HOUR, 20]], at=NOW - 20 * 60_000)
        h = self.snapshot()
        self.assertEqual(h["events"]["yo-in"]["hours"][-1], 10)
        self.assertEqual({c["id"]: c["error"] for c in h["counted"]}, {"this node": None, "hub-4": "stale", "hub-5": "missing"})

    def test_a_level_from_a_member_is_never_taken(self):
        self.member("hub-5", [["active-48h", HOUR, 999], ["queue-envelopes", HOUR, 5], ["yo-in", HOUR, 30]])
        h = self.snapshot()  # a member's file with a level in it (it never sends one): the level is not taken
        self.assertEqual(h["events"]["yo-in"]["hours"][-1], 60)
        db = self.users.sqlite3.connect(self.db)
        self.users.prepare_stats(db)
        with patch.object(self.users.time, "time", return_value=NOW / 1000):
            self.users.add_peer_counts(db, "live", NOW)
        self.assertEqual(db.execute("SELECT value FROM stat WHERE metric = 'active-48h'").fetchall(), [(300,)])
        self.assertEqual(db.execute("SELECT count(*) FROM stat WHERE metric = 'queue-envelopes'").fetchone()[0], 0)
        db.close()


class FetchTests(unittest.TestCase):
    def test_the_admin_keeps_each_members_counts_and_notes_who_did_not_answer(self):
        body = json.dumps({"id": "hub-4", "at_ms": NOW, "hours": [["yo-in", HOUR, 5]]}).encode()

        class Member(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                self.send_response(200 if self.path == "/counts.json" else 404)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Member)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {
                "ADMIN_USER": "test", "ADMIN_PASSWORD_HASH": "unused", "ADMIN_SESSION_KEY": "00", "ACCESS_TEAM": "invalid",
                "ACCESS_AUD": "test", "STATE_DIRECTORY": d, "ADMIN_CONFIG": write_config(d, live={"nodes": [
                    {"id": "hub-1", "zone": "fsn1", "stats": "local"},
                    {"id": "hub-4", "zone": "nrt", "stats": "127.0.0.1:%d" % server.server_address[1]},
                    {"id": "hub-5", "zone": "ord", "stats": "127.0.0.1:9"}]})}):
            admin = load("admin")
            result = admin.fetch_counts()
            self.assertIsNone(result["live"]["hub-4"])
            self.assertTrue(result["live"]["hub-5"])
            self.assertNotIn("hub-1", result["live"])  # this server's own counts are its local.db
            self.assertEqual(json.loads(Path(d, "counts", "live", "hub-4.json").read_text()), json.loads(body))
            self.assertFalse(Path(d, "counts", "live", "hub-5.json").exists())


if __name__ == "__main__":
    unittest.main()
