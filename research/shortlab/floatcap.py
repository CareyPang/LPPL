"""月度换手率 → 每只股票每个月的流通股本（当月成交量 ÷ 当月换手率）。
用法：信号日所在月份只能用上一个月（及更早）算出的股本，见 slab.add_float()。
python -m research.shortlab.floatcap --turn <fetch_turn.py 的输出目录> --out <SHORTLAB_DATA>"""

import argparse
from pathlib import Path

import pandas as pd


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--turn", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    out = []
    for f in sorted(a.turn.glob("*.csv")):
        if f.stat().st_size < 40:
            continue
        d = pd.read_csv(f)
        d = d[(d.turn > 0) & (d.volume > 0) & (d.date <= "2024-12-31")]
        out.append(
            pd.DataFrame({"code": d.code, "ym": d.date.str[:7], "fshare": d.volume / d.turn * 100})
        )
    r = pd.concat(out, ignore_index=True)
    r.to_parquet(a.out / "fshare.parquet")
    print(len(r), r.code.nunique(), r.ym.min(), r.ym.max())


if __name__ == "__main__":
    main()
