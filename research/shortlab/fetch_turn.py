"""取历史月度换手率（baostock，a-stock-data skill §6.5 的接口，频率改成月线：日线每只要 8 秒，
全市场取不完）。流通股本 = 当月成交量 ÷ 当月换手率；用的时候只用信号日所在月份之前的月份。

    python -m research.shortlab.fetch_turn --daily <daily 目录> --out <目录>

只取到 2024-12-31（留存段不取）。串行、每只之间停 0.3 秒；已有文件跳过，可断点续跑。
"""

import argparse
import time
from pathlib import Path

import baostock as bs
import pandas as pd

START, END = "2014-06-01", "2024-12-31"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--daily", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    codes = sorted(p.stem for p in a.daily.glob("*.csv"))
    for _ in range(5):
        if bs.login().error_code == "0":
            break
        time.sleep(10)
    else:
        raise SystemExit("baostock 登录失败")
    for i, code in enumerate(codes):
        f = a.out / f"{code}.csv"
        if f.exists():
            continue
        for _attempt in range(3):
            rs = bs.query_history_k_data_plus(
                code, "date,code,volume,amount,turn", start_date=START, end_date=END,
                frequency="m", adjustflag="3",
            )  # fmt: skip
            if rs.error_code == "0":
                break
            time.sleep(5)
            bs.logout()
            bs.login()
        else:
            print("fail", code, rs.error_msg, flush=True)
            continue
        rows = []
        while rs.next():
            rows.append(rs.get_row_data())
        df = pd.DataFrame(rows, columns=rs.fields)
        assert df.empty or df.date.max() <= END
        df.to_csv(f, index=False)
        if i % 200 == 0:
            print(i, len(codes), code, len(df), time.strftime("%H:%M:%S"), flush=True)
        time.sleep(0.3)
    bs.logout()


if __name__ == "__main__":
    main()
