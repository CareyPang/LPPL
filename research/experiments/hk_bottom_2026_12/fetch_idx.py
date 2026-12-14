"""拉取脚本用到的 6 条日线（腾讯行情，不复权指数），存成 /tmp/idx.pkl（或 IDX_PKL 指定的路径）。"""
import os
import pandas as pd
import requests

SYMS = {"上证": "sh000001", "科创50": "sh000688", "科创50ETF": "sh588000",
        "恒生科技": "hkHSTECH", "恒指": "hkHSI", "沪深300": "sh000300"}


def fetch(sym: str, start: str = "2005-01-01") -> pd.DataFrame:
    rows, end = {}, ""
    for _ in range(6):
        url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={sym},day,{start},{end},2000,qfq"
        j = requests.get(url, timeout=30).json()["data"][sym]
        d = j.get("qfqday") or j.get("day") or []
        if not d:
            break
        for r in d:
            rows[r[0]] = [float(x) for x in r[1:6]]
        if len(d) < 2000:
            break
        end = (pd.Timestamp(d[0][0]) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    df = pd.DataFrame.from_dict(rows, orient="index", columns=list("ochlv")).sort_index()
    df.index.name = "date"
    return df


if __name__ == "__main__":
    out = {k: fetch(s) for k, s in SYMS.items()}
    for k, v in out.items():
        print(k, v.index[0], v.index[-1], len(v))
    pd.to_pickle(out, os.environ.get("IDX_PKL", "/tmp/idx.pkl"))
