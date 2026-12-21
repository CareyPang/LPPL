"""Synthetic, end-to-end cutoff, rank and paper tests."""

import csv
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

if __package__:
    from . import paper as p
    from . import screen as s
else:
    import paper as p
    import screen as s


class ScreenTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.calendar = self.root / "calendar.csv"
        self.daily = self.root / "daily.csv"
        start = date(2025, 1, 6)
        # Artificial trading calendar. No claims about actual exchange holidays.
        days = [start + timedelta(days=i) for i in range(42)]
        self.days = [d.isoformat() for d in days if d.weekday() < 5][:27]
        self.cut = p.stamp(self.days[20], "16:00")
        self.data = []
        with self.calendar.open("w", newline="", encoding="utf8") as out:
            writer = csv.writer(out)
            writer.writerow(["date", "expected_rows"])
            for i, day in enumerate(self.days):
                writer.writerow([day, 60 if i < 21 else ""])
                if i >= 21:
                    continue
                for n in range(1, 61):
                    self.data.append(
                        {
                            "code": f"{n:06d}",
                            "date": day,
                            "name": "ST" if n == 1 else "测试",
                            "c": 10 if i < 20 else 10 + (61 - n) / 100,
                            "pre": 10,
                            "vol": 1000,
                            "amt": 10000,
                            "available_at": p.stamp(day, "15:15").isoformat(),
                        }
                    )

    def run_screen(self):
        with self.daily.open("w", newline="", encoding="utf8") as out:
            writer = csv.DictWriter(out, fieldnames=self.data[0].keys())
            writer.writeheader()
            writer.writerows(self.data)
        return s.screen(self.calendar, self.daily, self.cut)

    def test_rank_tie_pin_and_empty_book(self):
        result = self.run_screen()
        self.assertEqual([r["code"] for r in result["picks"]], ["000002", "000003", "000004"])
        self.assertEqual(
            result["picks"][0]["ranks"], {"rank5": 1, "rank10": 1, "rank20": 1, "rankA": 1}
        )
        folder = self.root / "book"
        pin = s.freeze(result, folder)
        with self.assertRaises(FileExistsError):
            s.freeze(result, folder)
        trial = p.Trial.read(folder, pin)
        self.assertEqual(p.evaluate(trial, {}, self.cut)["accounts"]["S"]["status"], "待核")
        with self.assertRaises(ValueError):
            p.Trial.read(folder, "0" * 64)

    def test_empty_focus_is_cash(self):
        for row in self.data:
            row["amt"] = 10000 + int(row["code"])
        # 59 eligible names put the 10th return in amount rank 50; add a 60th eligible
        # name to make the top-ten and top-fifty lists disjoint.
        self.data[-60]["name"] = "测试"
        result = self.run_screen()
        self.assertEqual(result["picks"], [])
        replay = p.evaluate(p.Trial(result, "test"), {}, self.cut)
        self.assertTrue(all(r["trades"] == 0 for r in replay["accounts"].values()))

    def test_cutoff_and_incomplete_universe(self):
        self.data[-1]["available_at"] = p.stamp(self.days[20], "16:01").isoformat()
        with self.assertRaisesRegex(ValueError, "晚于截点"):
            self.run_screen()
        self.data.pop()
        with self.assertRaisesRegex(ValueError, "行数"):
            self.run_screen()

    def test_link_reference_and_stop_at_gaps(self):
        days = [{"x": {"pre": 20, "c": 20}}, {"x": {"pre": 10, "c": 11}}]
        self.assertEqual(s.ranked_history(days, "x"), [10.0, 11.0])
        self.assertEqual(s.ranked_history([days[0], {}, days[1]], "x"), [11.0])


if __name__ == "__main__":
    unittest.main()
