"""Convert a daily chart's explicitly chosen +1/0/-1 plot to close decisions.

Example:
    python -B frontend/tools/daily-signals.py chart.csv signals.csv \
        --column LPPL_BS --symbol sh000001

Only use your own or licensed signal files. Use a causal plot sampled at the close of each completed daily bar.
The converter does not run Pine or turn historical fills into decisions.
It cannot verify whether a plot repaints, whether dates are trading days,
or whether the user chose the correct asset when no symbol field is present.
The simulator checks against its own calendar and attempts the next open.
"""

import argparse
import csv
from datetime import date
import io
from pathlib import Path
import re
import sys

MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_SIGNALS = 20_000
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
# Match a printed integer or decimal exactly. Never round a near-one value.
PLOT = re.compile(r"([+-]?)([01])(?:\.0+)?")
UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]")
TRADES = re.compile(
    r"\b(?:trades?|entry|exit|fills?|contracts?|profit|commission|pnl|qty|type|side)\b"
    r"|list of trades|p&l|交易编号|交易清单|交易列表|开仓|平仓|入场|出场|进场|离场|成交时间|成交价|盈亏",
    re.I,
)
BASE = {"time", "date", "open", "high", "low", "close", "volume", "symbol", "ticker", "price"}


def canonical_symbol(raw):
    """Require an explicit site identity. This is a syntax check, not a listing lookup."""
    if re.fullmatch(r"(?:sh|sz|bj)[0-9]{6}", raw, re.I | re.ASCII):
        return raw.lower()
    if raw.isascii():
        code = raw.upper()
        if code in {"JP_N225", "KR_KOSPI", "KR_KOSDAQ", "KR_SKHYNIX"}:
            return code
        if len(code) <= 9 and re.fullmatch(r"US_[A-Z]+(?:\.[A-Z]+)?", code):
            return code
    raise ValueError("请填完整站内代码，如 sh000001、sz000001 或 US_NDX，不能自动补交易所。")


def clean_cell(raw, row):
    if UNSAFE.search(raw):
        raise ValueError(f"第 {row} 行含控制字符或跨行字段。")
    value = raw.strip()
    if value.startswith(("=", "@", "+", "-")) and not NUMBER.fullmatch(value):
        raise ValueError(f"第 {row} 行含公式或异常前缀，只支持数值图表。")
    return value


def convert(stream, column, symbol):
    symbol = canonical_symbol(symbol)
    if not column or column != column.strip() or column.casefold() in BASE:
        raise ValueError("--column 必须明确指定独立的收盘信号列，如 LPPL_BS。")
    reader = csv.reader(stream, strict=True)
    headers = [clean_cell(s, 1) for s in next(reader, [])]
    if not headers or not all(headers):
        raise ValueError("CSV 文件或列名为空。")
    normalized = [s.casefold() for s in headers]
    if len(set(normalized)) != len(headers):
        raise ValueError("表头有重复列名，无法唯一识别信号。")
    if any(TRADES.search(s.replace("_", " ")) for s in headers):
        raise ValueError("拒绝成交记录或 List of trades，请使用自己的日线收盘信号。")
    if "time" not in headers or column not in headers:
        raise ValueError("缺少 time 或指定的信号列，请检查列名和大小写。")
    day_idx, signal_idx = headers.index("time"), headers.index(column)
    identities = {i for i, name in enumerate(normalized) if name in {"symbol", "ticker"}}
    seen, signals = set(), []
    for row in reader:
        number = reader.line_num
        if len(row) != len(headers):
            raise ValueError(f"第 {number} 行为空或列数与表头不符。")
        fields = [clean_cell(value, number) for value in row]
        day = fields[day_idx]
        if not DATE.fullmatch(day):
            raise ValueError(f"第 {number} 行 time 必须是日线日期 YYYY-MM-DD，不支持时间戳或盘中时刻。")
        try:
            date.fromisoformat(day)
        except ValueError as exc:
            raise ValueError(f"第 {number} 行日期不存在。") from exc
        if day in seen:
            raise ValueError(f"第 {number} 行日期重复，日线每天只能有一行。")
        seen.add(day)
        for i, value in enumerate(fields):
            if i in (day_idx, signal_idx):
                continue
            if i in identities:
                if not value.isascii() or value.upper() != symbol.upper():
                    raise ValueError(f"第 {number} 行的标的与 --symbol 不匹配。")
            elif value and not NUMBER.fullmatch(value):
                raise ValueError(f"第 {number} 行含未知字段值，仅支持日线图表的数值列。")
        match = PLOT.fullmatch(fields[signal_idx])
        if not match:
            raise ValueError(f"第 {number} 行信号只能是 +1、-1 或 0，无信号请明确写 0。")
        sign, digit = match.groups()
        if digit == "1":
            signals.append((day, "S" if sign == "-" else "B", symbol))
            if len(signals) > MAX_SIGNALS:
                raise ValueError("超过模拟盘每次 20,000 条信号的上限。")
    if not signals:
        raise ValueError("没有非零收盘信号，不生成空文件。")
    return sorted(signals)


def convert_file(source, target, column, symbol):
    source, target = Path(source), Path(target)
    if source.suffix.lower() != ".csv" or target.suffix.lower() != ".csv":
        raise ValueError("输入和输出都必须使用 .csv 文件。")
    if not source.is_file():
        raise ValueError("找不到输入的 CSV 文件。")
    if source.resolve() == target.resolve() or (target.exists() and source.samefile(target)):
        raise ValueError("不能覆盖源文件，请指定新的输出路径。")
    if target.exists() or target.is_symlink():
        raise ValueError("输出已存在，请指定新的文件名。")
    with source.open("rb") as file:
        data = file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ValueError("输入文件不能超过 32 MiB。")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("输入文件必须使用 UTF-8 编码。") from exc
    signals = convert(io.StringIO(text, newline=""), column, symbol)
    # Validate the entire input before creating anything. Exclusive creation
    # also protects an existing destination created after the path check.
    with target.open("x", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(("date", "side", "symbol"))
        writer.writerows(signals)
    return len(signals)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="将日线图表 CSV 中明确指定的收盘信号列转换为模拟盘 CSV。不会运行 Pine 或转换成交记录。",
        allow_abbrev=False,
    )
    parser.add_argument("source", type=Path, help="UTF-8 日线图表 CSV，time 列为 YYYY-MM-DD")
    parser.add_argument("target", type=Path, help="新的输出 CSV，已有文件不会被覆盖")
    parser.add_argument("--column", required=True, help="精确列名，如 LPPL_BS。买入 +1，卖出 -1，无信号 0")
    parser.add_argument("--symbol", required=True, help="图表的站内完整代码，如 sh000001")
    args = parser.parse_args(argv)
    try:
        count = convert_file(args.source, args.target, args.column, args.symbol)
    except (ValueError, OSError, csv.Error) as exc:
        parser.error(str(exc))
    print(f"已生成 {count} 条收盘信号，标的 {canonical_symbol(args.symbol)}。请在模拟盘核对交易日，按下一根开盘尝试成交。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
