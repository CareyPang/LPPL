"""Feed invariants with mock data. No historical L1 substitution."""

import copy
import json
import unittest
from datetime import timedelta
from unittest.mock import patch

from . import feed as f

DATE = "2026-12-18"
CODE = "000001"


def when(stage, seconds=5):
    return f._time(DATE, stage) + timedelta(seconds=seconds)


def raw():
    return [
        dict(
            day=DATE + " " + t + ":00",
            open=10 + i / 100,
            high=11,
            low=9,
            close=10 + i / 100,
            volume=100,
            amount=1000 + i,
        )
        for i, t in enumerate(f.LABELS)
    ]


def body(rows):
    return ("var kline=(" + json.dumps(rows) + ");").encode()


def quote(stamp=5, rx=6, halt=False):
    r = ["0"] * 33
    r[0] = "TEST"
    r[1] = "0" if halt else "10"
    r[2] = "10"
    r[8] = "0" if halt else "870"
    r[9] = "0" if halt else "8700"
    r[10] = "117"
    r[11] = "10.1"
    r[20] = "2903"
    r[21] = "10.2"
    r[30] = DATE
    r[31] = when("09:45", stamp).strftime("%H:%M:%S")
    r[32] = "03" if halt else "00"
    a = ('var hq_str_sz000001="' + ",".join(r) + '";').encode()
    r = ["0"] * 49
    r[1] = "TEST"
    r[2] = CODE
    r[4] = r[5] = "10"
    r[30] = when("09:45", stamp).strftime("%Y%m%d%H%M%S")
    r[47] = "11"
    r[48] = "9"
    b = ('v_sz000001="' + "~".join(r) + '";').encode()
    return {
        k: f._decode_quote(blob, k, when("09:45", rx), DATE, {CODE})
        for k, blob in [("sina", a), ("qq", b)]
    }


class Tests(unittest.TestCase):
    def test_frontier(self):
        for stage, n in f.N.items():
            r = raw()
            got = f._bar_data(body(r), DATE, stage, when(stage))
            for x in r[n:]:
                x.update(
                    open="invalid",
                    high="invalid",
                    low="invalid",
                    close="invalid",
                    volume="invalid",
                    amount="invalid",
                )
            self.assertEqual(got, f._bar_data(body(r), DATE, stage, when(stage)))
            with self.assertRaises(ValueError):
                f._bar_data(body(r), DATE, stage, when(stage, -1))
            self.assertEqual(got["bars"], n)
            self.assertEqual(got["amt2" if n == 2 else "amt"], sum(1000 + i for i in range(n)))
            self.assertAlmostEqual(got["vw2" if n == 2 else "vw"], 10 + (n - 1) / 200)

    def test_proxy(self):
        for stage, index in [("09:45", 3), ("14:50", 46)]:
            x = raw()[index]
            data = body([dict(day=x["day"], open=x["open"])])
            q = f._bar_data(data, DATE, stage, when(stage))
            self.assertEqual(q["proxy"], 10 + index / 100)
            self.assertFalse(q["proxy_completed"])
            with self.assertRaises(ValueError):
                f._bar_data(data, DATE, stage, when(stage), True)
            q = f._bar_data(data, DATE, stage, when(f.PROXY[stage]), True)
            self.assertTrue(q["proxy_completed"])
            self.assertNotIn("ask1", q)

    def test_bad_bars(self):
        r = raw()
        for bad in (
            r[:1],
            [r[0], *r],
            [dict(r[0], volume=0, amount=0), r[1]],
            [dict(r[0], volume=1), r[1]],
        ):
            with self.assertRaises((KeyError, ValueError)):
                f._bar_data(body(bad), DATE, "09:40", when("09:40"))

    def test_l1(self):
        q = quote()
        row = f._new(CODE)
        self.assertIsNone(f._metadata(row, q, "09:45", DATE))
        self.assertTrue(row["fresh"])
        self.assertEqual(
            [row[x] for x in ("bid1_qty", "ask1_qty", "up", "down")], [117, 2903, 11, 9]
        )
        for bad in [quote(5, 17), quote(-1, 6), quote(10, 2), quote(5, 6, True)]:
            row = f._new(CODE)
            self.assertTrue(f._metadata(row, bad, "09:45", DATE))
            self.assertFalse(row["fresh"])
        conflict = copy.deepcopy(q)
        conflict["qq"][CODE]["prev"] = 9
        row = f._new(CODE)
        self.assertTrue(f._metadata(row, conflict, "09:45", DATE))
        self.assertIsNone(row["prev"])

    def test_out_of_window(self):
        with (
            patch.object(f, "_now", return_value=when("14:55")),
            patch.object(f, "_request") as req,
        ):
            for stage in ["09:30", "09:40", "09:45", "14:45", "14:50"]:
                r = f.sample(stage, [CODE], DATE)
                self.assertIsNone(r["rows"][CODE]["ask1"])
                self.assertTrue(r["errors"])
            req.assert_not_called()

    def test_market(self):
        universe = [str(600000 + i) for i in range(4000)]
        rows = {k: dict(prev=10, suspended=False, st=False) for k in universe}
        rows[universe[0]]["st"] = True
        rows[universe[1]].update(suspended=True, stamp=DATE)

        def simulate(ids, date, stage, limit, errors, bulk, zero):
            zero.append(ids[0])
            return {k: dict(c1=10, c2=10.1, bar_received=DATE) for k in ids[1:]}

        with (
            patch.object(f, "_now", return_value=when("09:40")),
            patch.object(f, "_quotes", return_value={"sina": rows}),
            patch.object(f, "_run_bars", side_effect=simulate),
        ):
            output = f.market(universe, DATE)
            self.assertEqual(output["coverage"]["valid"], 3997)
            self.assertAlmostEqual(output["market5"], 0.01)
            rows.pop(universe[-1])
            self.assertIsNone(f.market(universe, DATE)["market5"])
