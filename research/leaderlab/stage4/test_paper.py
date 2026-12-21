"""Deterministic fixtures only. This suite never writes to the live paper book."""

import copy
import csv
import json
import tempfile
import unittest
from pathlib import Path

if __package__:
    from . import paper as p
else:
    import paper as p


def cohort():
    picks = [
        dict(
            code=code,
            name="synthetic",
            close_history=[px * 0.8] * 20 + [px],
            close=px,
            ranks={},
            structure="",
            amount=3_000_000,
        )
        for code, px in [("000001", 27.57), ("000002", 7.73)]
    ]
    frozen = dict(
        signal_day="2026-12-18",
        accounts=p.TRIAL_GROUPS,
        picks=picks,
        trading_days=[f"2026-12-{d}" for d in (21, 22, 23, 24, 25, 28)],
        checkpoints=[1, 3, 5],
    )
    return p.Trial(frozen, p.checksum(p.encode(frozen)))


TRIAL = cohort()
A, B = TRIAL.picks
E = TRIAL.days[0]
AFTER = p.stamp(TRIAL.days[-1], "15:01")


def event(code, day, kind, **values):
    return dict(
        code=code,
        date=day,
        event=kind,
        available_at=p.stamp(day, p.EARLIEST[kind]).isoformat(),
        **values,
    )


def opening(code=A, day=E, pre=27.57, price=27.2, **values):
    fields = dict(
        flag="OK",
        pre=pre,
        price=price,
        check=price,
        up=round(pre * 1.10, 2),
        down=round(pre * 0.90, 2),
    )
    fields.update(values)
    return event(code, day, "OPEN", **fields)


def fixture():
    data = [
        opening(),
        event(A, E, "B1", low=27.1, price=27.8, amount=27_500, volume=1_000),
        event(A, E, "B2", low=27.5, price=28.0, amount=27_750, volume=1_000),
        event(A, E, "AM", flag="OK", price=28.1),
        opening(B, pre=7.73, price=7.5),
        event(B, E, "B1", low=7.40, price=7.78, amount=7700, volume=1_000),
        event(B, E, "B2", low=7.60, price=7.80, amount=7780, volume=1_000),
        event(B, E, "AM", flag="OK", price=7.81),
    ]
    for i, day in enumerate(TRIAL.days[:-1]):
        if i:
            data.extend(
                [
                    opening(A, day, 28.5, 28.4),
                    event(A, day, "B1", low=28.0, price=28.5, amount=28_300, volume=1000),
                    event(A, day, "B2", low=28.2, price=28.6, amount=28_400, volume=1000),
                ]
            )
        data.extend(
            [
                event(
                    A,
                    day,
                    "TAIL",
                    price=28.7,
                    low=27.1,
                    high=29.3,
                    volume=100_000,
                    amount=2_820_000,
                    active=1,
                    downs=0,
                    rival=0,
                ),
                event(A, day, "CLOSE", price=28.5, amount=3_000_000),
            ]
        )
    data.append(opening(A, TRIAL.days[-1], 28.5, 29.0))
    return {p.event_key(r): r for r in data}


class TrialTests(unittest.TestCase):
    def setUp(self):
        self.rows = fixture()

    def run_group(self, group="S", now=AFTER):
        return p.evaluate(TRIAL, self.rows, now)["accounts"][group]

    def test_as_of_and_future_perturbation(self):
        no_prices = self.run_group(now=p.stamp("2026-12-18", "16:00"))
        self.assertIsNone(no_prices["entry_price"])
        self.assertIsNone(no_prices["checkpoints"][5]["value"])
        cut = p.stamp(E, "09:40")
        first = p.evaluate(TRIAL, self.rows, cut)
        self.assertTrue(first["watch"][0]["trigger"])
        self.assertIsNone(first["accounts"]["S"]["entry_price"])
        self.assertEqual(first["accounts"]["O"]["entry_price"], 27.2)
        self.rows[E, A, "AM"]["price"] = 29.99
        self.rows[E, A, "CLOSE"]["price"] = 0
        self.assertEqual(p.evaluate(TRIAL, self.rows, cut), first)
        self.assertEqual(self.run_group(now=p.stamp(E, "09:50"))["entry_price"], 29.99)

    def test_priority_and_missing(self):
        self.assertEqual(self.run_group()["symbol"], A)
        b1 = self.rows.pop((E, A, "B1"))
        self.assertEqual(self.run_group()["status"], "待核")
        self.rows[E, A, "B1"] = dict(b1, price=27.57)
        self.assertEqual(self.run_group()["symbol"], B)
        self.assertEqual(self.run_group("SHADOW")["symbol"], B)
        self.assertEqual(self.run_group("P")["symbol"], A)
        self.rows[E, B, "B1"]["price"] = 7.60
        no_buy = self.run_group()
        self.assertEqual(no_buy["trades"], 0)
        self.assertIsNone(no_buy["win"])
        self.assertEqual(no_buy["checkpoints"][5]["value"], p.CAPITAL)

    def test_no_substitution(self):
        for key, value in (("check", 26.8), ("flag", "ST"), ("pre", 27.2)):
            self.rows = fixture()
            self.rows[E, A, "OPEN"][key] = value
            result = self.run_group()
            self.assertEqual(result["symbol"], A)
            self.assertIsNone(result["entry_price"])
        self.rows = fixture()
        self.rows[E, A, "AM"]["price"] = self.rows[E, A, "OPEN"]["up"]
        self.assertEqual(self.run_group()["trades"], 0)
        self.rows[E, A, "AM"] = event(A, E, "AM", flag="NO_FILL")
        self.assertEqual(self.run_group()["trades"], 0)

    def test_fee_nav_and_term(self):
        p.validate_cross_sections(self.rows)
        account = self.run_group()
        self.assertEqual(account["status"], "已退出")
        self.assertEqual(account["exit_date"], TRIAL.days[5])
        n = account["events"][0]["qty"]
        self.assertEqual(n, 11_800)
        self.assertEqual(
            account["net_pnl"], round(n * (29.0 * (1 - 0.00131) - 28.1 * (1 + 0.00081)), 2)
        )
        self.assertEqual(
            account["checkpoints"][1]["value"],
            round(p.CAPITAL + n * (28.4 * (1 - 0.00131) - 28.1 * (1 + 0.00081)), 2),
        )
        self.assertEqual(len(account["daily"]), 5)
        self.assertEqual(self.run_group("SHADOW")["net_pnl"], account["net_pnl"])

    def test_t1_turns_weak_and_queued(self):
        self.rows[E, A, "TAIL"].update(price=26.55, low=26.5, active=1, amount=2_775_000)
        shadow = self.run_group("SHADOW")
        self.assertEqual(shadow["exit_date"], TRIAL.days[1])
        self.assertEqual(
            [e["event"] for e in shadow["events"]][1:3], ["趋势首阴", "顺延至可售开盘"]
        )
        self.assertEqual(self.run_group()["exit_date"], TRIAL.days[5])
        self.rows[TRIAL.days[1], A, "OPEN"] = event(A, TRIAL.days[1], "OPEN", flag="HALT")
        self.assertEqual(self.run_group("SHADOW")["exit_date"], TRIAL.days[2])

    def test_pending_half_and_review(self):
        self.rows[E, A, "TAIL"].update(price=27.3, low=26.2, high=28.7, amount=2_780_000)
        self.rows[TRIAL.days[1], A, "B2"]["price"] = 28.20
        self.rows[TRIAL.days[1], A, "AM"] = event(A, TRIAL.days[1], "AM", flag="OK", price=28.2)
        result = self.run_group("SHADOW")
        self.assertEqual(result["events"][1]["tier"], "待确认")
        self.assertEqual(result["events"][3]["event"], "减半")
        self.assertEqual(result["events"][3]["qty"], 5900)
        self.assertEqual(result["events"][-1]["time"], "09:45")
        self.assertEqual(result["exit_date"], TRIAL.days[1])

    def test_first_break_after_board(self):
        self.rows[E, A, "CLOSE"]["price"] = self.rows[E, A, "OPEN"]["up"]
        upper = self.rows[E, A, "CLOSE"]["price"]
        self.rows[TRIAL.days[1], A, "OPEN"] = opening(A, TRIAL.days[1], upper, 30.0)
        self.rows[TRIAL.days[1], A, "TAIL"].update(
            low=29.0, high=31.0, price=30.8, amount=3_030_000
        )
        self.assertEqual(self.run_group("SHADOW")["events"][1]["tier"], "强承接")
        del self.rows[TRIAL.days[1], A, "TAIL"]["downs"]
        self.assertIn("同行业截面", self.run_group("SHADOW")["missing"])
        self.assertEqual(self.run_group()["status"], "已退出")

    def test_expiry_down_limit_then_retry(self):
        terminal = TRIAL.days[5]
        self.rows[terminal, A, "OPEN"]["price"] = self.rows[terminal, A, "OPEN"]["down"]
        self.rows[terminal, A, "CLOSE"] = event(A, terminal, "CLOSE", price=27.0, amount=3_000_000)
        result = self.run_group()
        self.assertIn("未卖出", result["status"])
        self.assertIsNone(result["checkpoints"][5]["value"])
        self.assertIsNone(result["net_pnl"])
        next_day = "2026-12-29"
        self.rows[next_day, A, "OPEN"] = opening(A, next_day, 27.0, 26.8)
        self.assertEqual(self.run_group(now=p.stamp(next_day, "09:30"))["exit_date"], next_day)

    def test_evidence_and_time(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            evidence = folder / "evidence"
            evidence.mkdir()
            source = evidence / "test.txt"
            source.write_bytes(b"fixture")
            batch = folder / "test.csv"
            with batch.open("w", encoding="utf-8-sig", newline="") as out:
                writer = csv.DictWriter(out, fieldnames=p.HEADERS)
                writer.writeheader()
                for row in self.rows.values():
                    writer.writerow(dict(row, file=source.name, source="fixture"))
            with self.assertRaises(ValueError):
                p.read_batch(TRIAL, batch, {}, p.stamp(E, "09:40"), evidence)
            additions = p.read_batch(TRIAL, batch, {}, AFTER, evidence)
            p.append_block(folder, additions, TRIAL.pin, 0, AFTER)
            data, _, count, _ = p.load_book(TRIAL, folder, AFTER)
            self.assertEqual(count, 1)
            early = p.load_book(TRIAL, folder, p.stamp(E, "09:40"), historical=True)
            self.assertEqual(early, ({}, TRIAL.pin, 0, None))
            with self.assertRaises(ValueError):
                p.load_book(TRIAL, folder, p.stamp(E, "09:40"))
            self.assertEqual(p.read_batch(TRIAL, batch, data, AFTER, evidence), [])
            changed = copy.deepcopy(data)
            changed[E, A, "OPEN"]["price"] += 0.01
            with self.assertRaises(ValueError):
                p.read_batch(TRIAL, batch, changed, AFTER, evidence)
            source.write_bytes(b"revised")
            with self.assertRaises(ValueError):
                p.load_book(TRIAL, folder, AFTER)
            source.write_bytes(b"fixture")
            page = folder / "records" / "00001.json"
            block = json.loads(page.read_bytes())
            block["events"][0]["price"] += 0.01
            page.write_bytes(p.encode(block))
            with self.assertRaises(ValueError):
                p.load_book(TRIAL, folder, AFTER)


if __name__ == "__main__":
    unittest.main(verbosity=2)
