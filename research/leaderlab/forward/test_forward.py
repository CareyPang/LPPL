"""Screen, A/B nesting, execution timing, seal and T+1 checks."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from .__main__ import replay, write
from .closing import build
from .demo import generate
from .panels import from_tables
from .strategy import assess, runbook, threshold


class TestForward(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory()
        cls.root = Path(cls.tmp.name) / "demo"
        generate(cls.root, write)
        cls.calendar = (cls.root / "calendar.txt").read_text().splitlines()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def plan(self, d):
        return json.loads((self.root / "plans" / (d + ".json")).read_bytes())

    def test_prefix_and_v1(self):
        t, e = self.calendar
        p = self.plan(t)
        self.assertEqual(p["counts"]["top3"], 1)
        self.assertEqual(p["candidates"][0]["industry"], "demo")
        self.assertEqual(p["candidates"][0]["min_tick"], 13.5)
        self.assertEqual(threshold(dict(prev=10, ma4=10))["min_tick"], 10.01)
        self.assertGreater(p["candidates"][0]["v1_hist"], 0)
        self.assertEqual(self.plan(e)["metadata"]["industry_date"], t)
        df = (self.root / "daily.csv").read_text().splitlines()
        prefix = self.root / "prefix.csv"
        prefix.write_text("\n".join(line for line in df if not line.startswith(e)))
        m = from_tables(prefix, self.root / "industries.csv", t)
        self.assertEqual(build(m, self.root)["candidates"], p["candidates"])
        absent = build(m, self.root / "absent")
        self.assertTrue(absent["v1_error"])
        self.assertIsNone(absent["candidates"][0]["v1_hist"])

    def test_nested_and_retreat(self):
        t, e = self.calendar
        p = self.plan(t)
        ob = json.loads((self.root / "signals" / (e + "_0940.json")).read_bytes())
        k = "000001"
        self.assertTrue(assess(p, ob)[k]["b"])
        for v, expected in [(None, None), (-0.1, False)]:
            p["candidates"][0]["v1_hist"] = v
            sig = assess(p, ob)[k]
            self.assertTrue(sig["a"])
            self.assertIs(sig["b"], expected)
        p["regime"] = "退潮"
        self.assertFalse(assess(p, ob)[k]["a"])

    def test_account(self):
        state = replay(self.root, self.calendar)["state"]
        dates = list(state["dates"])
        plan = self.plan(dates[-1])
        k = "000001"
        for label, b in state["books"].items():
            self.assertEqual(b["h"]["qty"], 17200)
            self.assertEqual(b["h"]["locked"], 17200)
            self.assertFalse(b["quote_ok"])
            self.assertIsNone(b["curve"][-1]["l1"])
            # Artificial failed close after an intraday entry. T+1 blocks the sale.
            q = {k: dict(px=12, hi=14, lo=12, prev=13.2, vw=13, amt=10_000_000, up=14.52)}
            execution = {k: dict(proxy=12, up=14.52, down=11.88, prev=13.2)}
            results = runbook(label, b, dates, plan, "14:45", q, execution)
            self.assertEqual(results["fills"], [])
            self.assertTrue(b["h"]["pending"])
            opening = {k: dict(prev=14.4, open=13, proxy=13, up=15.84, down=12.96)}
            result = runbook(label, b, dates + ["2025-02-17"], plan, "09:30", opening, opening)
            self.assertEqual(result["fills"][0]["action"], "EXIT")
            self.assertEqual(len(b["trades"]), 1)
            self.assertLess(b["trades"][0]["net_pnl"], 0)
            self.assertIsNone(b["h"])

    def test_bad_seal(self):
        with TemporaryDirectory() as d:
            f = Path(d) / "plans" / (self.calendar[0] + ".json")
            write(f, self.plan(self.calendar[0]))
            f.write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError, "Hash mismatch"):
                replay(Path(d), self.calendar)
