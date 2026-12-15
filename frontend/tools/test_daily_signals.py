"""Run with python -B frontend/tools/test_daily_signals.py."""

import csv
import importlib.util
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).with_name("daily-signals.py")
spec = importlib.util.spec_from_file_location("daily_signals", SCRIPT)
daily = importlib.util.module_from_spec(spec)
spec.loader.exec_module(daily)
HEADER = "time,LPPL_BS\n"


def convert(text, column="LPPL_BS", symbol="sh000001"):
    return daily.convert(io.StringIO(text, newline=""), column, symbol)


class SignalTests(unittest.TestCase):
    def test_only_selected_plot_and_original_signal_dates(self):
        text = (
            'time,open,high,low,close,Volume,Other,"LPPL_BS"\r\n'
            '2024-03-01,10,12,9,11,1234,+1,-1.000\r\n'
            '2024-02-28,10,12,9,11,99,-1,"+1"\r\n'
            '2024-02-29,10,12,9,11,0,,0.000\r\n'
        )
        self.assertEqual(convert(text), [
            ("2024-02-28", "B", "sh000001"), ("2024-03-01", "S", "sh000001")
        ])

    def test_explicit_code_and_optional_identity(self):
        for symbol in ["SH000001", "sz000001", "bj920001", "US_BRK.B", "KR_KOSPI", "KR_SKHYNIX", "JP_N225"]:
            with self.subTest(symbol=symbol):
                rows = convert(f"LPPL_BS,time,symbol\n1.0,2024-02-29,{symbol}", symbol=symbol)
                self.assertEqual(rows, [("2024-02-29", "B", daily.canonical_symbol(symbol))])
        for symbol in ["", "000001", "sh1", "SSE:000001", "US_..", "US_12", "US_ABCDEFG", "KR_BAD", "=1", "sh000001\n"]:
            with self.subTest(symbol=symbol), self.assertRaises(ValueError):
                convert(HEADER + "2024-02-29,1", symbol=symbol)
        with self.assertRaisesRegex(ValueError, "标的"):
            convert("time,LPPL_BS,ticker\n2024-02-29,1,sz000001")

    def test_not_a_trade_converter_or_script_reader(self):
        for text in [
            "Trade #,Type,Signal,Date/Time,Price\n1,Entry long,Long,2024-02-29,100",
            "time,LPPL_BS,Exit Price\n2024-02-29,1,102",
            "time,LPPL_BS,成交价\n2024-02-29,1,102",
            "time,LPPL_BS,Order\n2024-02-29,1,Entry long",
            "//@version=6\nstrategy('buy')",
        ]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                convert(text)

    def test_unknown_or_duplicate_fields_and_invalid_rows(self):
        for text in [
            "", HEADER, HEADER+"2024-02-29,0", "date,LPPL_BS\n2024-02-29,1",
            "time,other\n2024-02-29,1", "time,LPPL_BS,lppl_bs\n2024-02-29,1,1",
            "time,time,LPPL_BS\n2024-02-29,2024-03-01,1", HEADER+"2024-02-29,1\n\n",
            HEADER+"2024-02-29,1\n2024-02-29,0", HEADER+"2024-02-29,1,extra",
            HEADER+'2024-02-29,"1', HEADER+'2024-02-29,"+1\n"',
        ]:
            with self.subTest(text=text), self.assertRaises((ValueError, csv.Error)):
                convert(text)
        for name in ["", "lppl_bs", "open", "volume", "time"]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                convert("time,open,volume,LPPL_BS\n2024-02-29,1,1,1", column=name)

    def test_exact_day_format_and_exact_signal_magnitudes(self):
        for day in ["2023-02-29", "2024-02-30", "2024-2-9", "20240229", "2024-02-29 00:00:00",
                    "2024-02-29T00:00:00Z", "1709164800", ""]:
            with self.subTest(day=day), self.assertRaisesRegex(ValueError, "日"):
                convert(HEADER+day+",1")
        for value in ["", "NaN", "inf", "B", "sell", "2", "-1.1", "1.00000000000000001", "1e0"]:
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "信号只能"):
                convert(HEADER+"2024-02-29,"+value)
        with patch.object(daily, "MAX_SIGNALS", 1), self.assertRaisesRegex(ValueError, "上限"):
            convert(HEADER+"2024-02-28,1\n2024-02-29,-1")

    def test_rejects_formulas_even_in_unselected_fields(self):
        for value in ["=1", " @SUM()", "+cmd", "-1+2", "\t=1", "\u202e+1"]:
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "公式|控制"):
                convert("time,LPPL_BS,extra\n2024-02-29,1,"+value)
        with self.assertRaisesRegex(ValueError, "公式"):
            convert("time,LPPL_BS,=1\n2024-02-29,1,2")


class FileTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory(dir=os.getenv("CODEX_ANALYSIS_WORK"))
        self.addCleanup(self.tempdir.cleanup)
        self.source = Path(self.tempdir.name, "chart.csv")
        self.target = self.source.with_name("signals.csv")
        self.source.write_bytes(("\ufeff"+HEADER+"2024-02-29,+1\n").encode("utf-8"))

    def test_cli_and_no_overwrite(self):
        command = [sys.executable, "-B", str(SCRIPT), str(self.source), str(self.target)]
        for missing in [[], ["--symbol", "sh000001"], ["--column", "LPPL_BS"]]:
            self.assertNotEqual(subprocess.run(command+missing, capture_output=True).returncode, 0)
            self.assertFalse(self.target.exists())
        original = self.source.read_bytes()
        args = ["--column", "LPPL_BS", "--symbol", "sh000001"]
        subprocess.run(command+args, check=True, capture_output=True)
        self.assertEqual(self.target.read_bytes(), b"date,side,symbol\n2024-02-29,B,sh000001\n")
        self.target.write_bytes(b"existing data")
        with self.assertRaisesRegex(ValueError, "已存在"):
            daily.convert_file(self.source, self.target, "LPPL_BS", "sh000001")
        self.assertEqual(self.target.read_bytes(), b"existing data")
        with self.assertRaisesRegex(ValueError, "覆盖源"):
            daily.convert_file(self.source, self.source, "LPPL_BS", "sh000001")
        self.assertEqual(self.source.read_bytes(), original)

    def test_no_partial_file_on_invalid_input(self):
        for raw in [b"\xff\xfe", (HEADER+"2024-02-28,1\n2024-02-29,error").encode()]:
            self.source.write_bytes(raw)
            with self.assertRaises(ValueError):
                daily.convert_file(self.source, self.target, "LPPL_BS", "sh000001")
            self.assertFalse(self.target.exists())
        with patch.object(daily, "MAX_FILE_BYTES", 1), self.assertRaisesRegex(ValueError, "MiB"):
            daily.convert_file(self.source, self.target, "LPPL_BS", "sh000001")
        self.assertFalse(self.target.exists())


if __name__ == "__main__":
    unittest.main()
