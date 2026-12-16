"""全市场宽度历史补数（研究用，本地运行，不接页面、模型、调度）。

输入：baostock 逐股不复权日线三段 + 通达信盘后包（baostock 之后的日期）。
输出：roster.csv、calendar.csv、daily/<code>.csv、breadth_daily.csv、
chain_breaks.csv、gaps.csv、verification.json。规则见 docs/breadth_history_v1.md。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

ALGO = "breadth-history-v1"
WINDOWS = (20, 60, 250)
TIE = 1e-9
MCL_WARMUP = 300  # 前 300 个交易日 EMA 受初值影响，mcl_warm=0
COLS = ["date", "code", "open", "high", "low", "close", "preclose",
        "volume", "amount", "tradestatus", "isST"]
PREFIX = ("sh.60", "sh.68", "sz.00", "sz.30")
PIT_CUTS = ("2015-06-30", "2018-12-28", "2021-09-30", "2025-11-12")


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load(src: Path) -> tuple[pd.DataFrame, pd.DataFrame, list[dict]]:
    """读三段 baostock 文件和通达信日包，返回长表、名册底表、源文件清单。"""
    sources, parts = [], []
    for seg in ("stocks", "stocks2", "stocks3"):
        files = sorted((src / seg).glob("*.csv"))
        h = hashlib.sha256()
        for f in files:
            if not f.name.startswith(PREFIX):
                continue
            h.update(f.name.encode())
            h.update(f.read_bytes())
            d = pd.read_csv(f, dtype={"code": str})
            if len(d):
                d["source"] = f"baostock:{seg}"
                parts.append(d)
        mt = max(f.stat().st_mtime for f in files)
        sources.append({
            "name": f"baostock:{seg}", "files": len(files),
            "sha256_of_names_and_bytes": h.hexdigest(),
            "fetched_at_latest_mtime_utc": dt.datetime.fromtimestamp(
                mt, dt.UTC).isoformat(timespec="seconds"),
            "source_published_at": "unknown",
            "user_first_visible_at": "unknown",
        })
    long = pd.concat(parts, ignore_index=True)
    last_bao = long["date"].max()
    log = json.loads((src / "tdx_raw" / "fetch_log.json").read_text())
    for rec in log:
        if not rec.get("ok") or rec["date"] <= last_bao:
            continue
        t = pd.read_parquet(src / "tdx_raw" / f"{rec['date']}.parquet")
        t["code"] = t["market"].str.lower() + "." + t["code"].str.zfill(6)
        t = t[t["code"].str.startswith(PREFIX)].copy()
        live = (t["volume"] > 0) & (t["close"] > 0) & (t["prev_close"] > 0)
        px = t["close"].where(t["close"] > 0, t["prev_close"])
        st = t["name"].str.contains("ST", na=False).astype(int)
        parts.append(pd.DataFrame({
            "date": rec["date"], "code": t["code"], "open": t["open"],
            "high": t["high"], "low": t["low"], "close": px,
            "preclose": t["prev_close"], "volume": t["volume"],
            "amount": t["amount"], "tradestatus": live.astype(int),
            "isST": st.to_numpy(), "source": "tdx:daily_package",
        }))
        sources.append({
            "name": f"tdx:{rec['date']}", "files": 1, "sha256": rec["sha256"],
            "fetched_at_utc": rec["fetched_at"],
            "source_published_at": "unknown",
            "user_first_visible_at": "unknown",
        })
    long = pd.concat(parts, ignore_index=True)
    for c in ("open", "high", "low", "close", "preclose", "volume", "amount"):
        long[c] = pd.to_numeric(long[c], errors="coerce")
    long["tradestatus"] = pd.to_numeric(
        long["tradestatus"], errors="coerce").fillna(0).astype(int)
    long["isST"] = pd.to_numeric(
        long["isST"], errors="coerce").fillna(0).astype(int)
    long = long.drop_duplicates(["date", "code"], keep="first")
    long = long.sort_values(["code", "date"]).reset_index(drop=True)
    basic = pd.read_csv(src / "basic3.csv", dtype=str)
    basic = basic[(basic["type"] == "1") & basic["code"].str.startswith(PREFIX)]
    return long, basic, sources


def _roll(x: np.ndarray, k: int) -> dict[str, np.ndarray]:
    s = pd.Series(x)
    ma = s.rolling(k, min_periods=k).mean().to_numpy()
    hi = s.shift(1).rolling(k - 1, min_periods=k - 1).max().to_numpy()
    lo = s.shift(1).rolling(k - 1, min_periods=k - 1).min().to_numpy()
    ok = ~np.isnan(ma)
    # 相对容差：均值和连乘价格有浮点尾差，价格相等不算突破
    # NLT：触及前低也算（<=），与严格口径 NL（<）并列
    return {"ok": ok, "P": ok & (x > ma * (1 + TIE)),
            "NH": ok & (x > hi * (1 + TIE)), "NL": ok & (x < lo * (1 - TIE)),
            "NLT": ok & (x <= lo * (1 + TIE))}


def compute(long: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """按日汇总。只用到每个日期及之前的行，截断输入不改变已算日期。"""
    d = long
    live = ((d["tradestatus"] == 1) & (d["volume"] > 0) & (d["close"] > 0)
            & (d["preclose"] > 0)).to_numpy()
    v = d.loc[live].copy()
    v["ret"] = v["close"] / v["preclose"] - 1.0
    g = v.groupby("code", sort=False)
    v["adj"] = np.exp(np.log1p(v["ret"]).groupby(v["code"], sort=False).cumsum())
    prev = g["close"].shift(1)
    brk = v[(prev.notna()) & ((v["preclose"] / prev - 1).abs() > 1e-4)][
        ["date", "code", "preclose"]].assign(prev_close=prev)
    flags: dict[str, np.ndarray] = {}
    for basis, col in (("adj", "adj"), ("raw", "close")):
        for k in WINDOWS:
            for name in ("ok", "P", "NH", "NL", "NLT"):
                flags[f"{name}{k}_{basis}"] = np.zeros(len(v), dtype=bool)
        pos = 0
        for _, x in v.groupby("code", sort=False)[col]:
            arr = x.to_numpy()
            n = len(arr)
            for k in WINDOWS:
                if n >= k:
                    r = _roll(arr, k)
                    for name in ("ok", "P", "NH", "NL", "NLT"):
                        flags[f"{name}{k}_{basis}"][pos:pos + n] = r[name]
            pos += n
    for key, val in flags.items():
        v[key] = val
    up, dn = v["ret"] > 0, v["ret"] < 0
    fl = ~(up | dn)
    for nm, m in (("up", up), ("dn", dn), ("flat", fl)):
        v[f"n_{nm}"] = m.astype(int)
        v[f"amt_{nm}"] = v["amount"].where(m, 0.0)
        v[f"vol_{nm}"] = v["volume"].where(m, 0.0)
    v["ra"] = v["ret"] * v["amount"]
    agg = {"code": "size", "ret": "mean", "ra": "sum", "amount": "sum",
           "volume": "sum", "isST": "sum"}
    agg.update({c: "sum" for c in v.columns if c[:2] in ("n_",)
                or c.startswith(("amt_", "vol_"))})
    agg.update({c: "sum" for c in flags})
    day = v.groupby("date").agg(agg).rename(columns={
        "code": "eligible_n", "ret": "ret_equal", "isST": "st_n",
        "n_up": "adv", "n_dn": "dec", "n_flat": "flat"})
    day["ret_amount_weighted"] = day.pop("ra") / day["amount"]
    rank = v.groupby("date")["amount"].rank(ascending=False, method="first")
    day["top50_share"] = v["amount"].where(rank <= 50, 0).groupby(
        v["date"]).sum() / day["amount"]
    day["top100_share"] = v["amount"].where(rank <= 100, 0).groupby(
        v["date"]).sum() / day["amount"]
    allr = d.groupby("date").agg(
        listed_n=("code", "size"),
        zero_amount_n=("amount", lambda s: int((s.fillna(0) <= 0).sum())))
    day = allr.join(day, how="left")
    day["suspended_n"] = day["listed_n"] - day["eligible_n"]
    src = d.groupby("date")["source"].agg(lambda s: s.iloc[0].split(":")[0])
    day.insert(0, "source", src)
    out = pd.DataFrame(index=day.index)
    for c in ("source", "listed_n", "suspended_n", "zero_amount_n",
              "eligible_n", "st_n", "adv", "dec", "flat"):
        out[c] = day[c]
    for nm in ("up", "dn", "flat"):
        out[f"amount_{nm}"] = day[f"amt_{nm}"]
        out[f"volume_{nm}"] = day[f"vol_{nm}"]
    for c in ("amount", "volume", "ret_equal", "ret_amount_weighted",
              "top50_share", "top100_share"):
        out[c] = day[c]
    net = (out["adv"] - out["dec"]).astype(float)
    out["net_adv"] = net
    out["ema_010"] = net.ewm(alpha=0.10, adjust=False).mean()
    out["ema_005"] = net.ewm(alpha=0.05, adjust=False).mean()
    out["mcl"] = out["ema_010"] - out["ema_005"]
    out["mcl_prev"] = out["mcl"].shift(1)
    out["ema_records"] = np.arange(1, len(out) + 1)
    # 比例口径：净上涨家数除以涨跌家数之和再乘 1000，不随上市只数增长而放大
    ratio = (net / (out["adv"] + out["dec"]).astype(float) * 1000.0)
    out["ratio_net_adv"] = ratio
    out["ratio_mcl"] = (ratio.ewm(alpha=0.10, adjust=False).mean()
                        - ratio.ewm(alpha=0.05, adjust=False).mean())
    out["mcl_warm"] = (out["ema_records"] > MCL_WARMUP).astype(int)
    for basis in ("adj", "raw"):
        for k in WINDOWS:
            valid = day[f"ok{k}_{basis}"]
            out[f"valid{k}_{basis}"] = valid
            out[f"missing{k}_{basis}"] = out["eligible_n"] - valid
            for name in ("P", "NH", "NL"):
                out[f"{name}{k}_{basis}_n"] = day[f"{name}{k}_{basis}"]
    out["nl60_strict_n"] = day["NL60_adj"]
    out["nl60_touch_n"] = day["NLT60_adj"]
    out["nl60_touch_raw_n"] = day["NLT60_raw"]
    ints = [c for c in out.columns if c.endswith("_n") or c.startswith(
        ("valid", "missing")) or c in ("adv", "dec", "flat")]
    out[ints] = out[ints].astype("Int64")
    return out.reset_index(), brk.reset_index(drop=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--reviewer", default="unreviewed")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "daily").mkdir(exist_ok=True)
    long, basic, sources = load(a.src)
    dates = sorted(long["date"].unique())
    daily, brk = compute(long)
    pit = []
    for cut in PIT_CUTS:
        part, _ = compute(long[long["date"] <= cut])
        ref = daily[daily["date"] <= cut].reset_index(drop=True)
        num = [c for c in ref.columns if c not in ("date", "source")]
        diff = (part[num].astype(float) - ref[num].astype(float)).abs()
        pit.append({"cutoff": cut, "rows": len(part),
                    "max_abs_diff": float(np.nanmax(diff.to_numpy())),
                    "identical": bool(part[num].astype(float).equals(
                        ref[num].astype(float)))})
    daily.to_csv(a.out / "breadth_daily.csv", index=False)
    brk.to_csv(a.out / "chain_breaks.csv", index=False)
    idx = {x: i for i, x in enumerate(dates)}
    roster, gaps = [], []
    info = basic.set_index("code")
    for code, g in long.groupby("code", sort=True):
        f = a.out / "daily" / f"{code}.csv"
        g[COLS + ["source"]].to_csv(f, index=False)
        i0, i1 = idx[g["date"].iloc[0]], idx[g["date"].iloc[-1]]
        if i1 - i0 + 1 != len(g):
            have = set(g["date"])
            miss = [x for x in dates[i0:i1 + 1] if x not in have]
            gaps.append({"code": code, "missing_days": len(miss),
                         "first": miss[0], "last": miss[-1]})
        b = info.loc[code] if code in info.index else None
        roster.append({
            "code": code,
            "listed": b["ipoDate"] if b is not None else "unknown",
            "last": (b["outDate"] if b is not None and isinstance(
                b["outDate"], str) else ""),
            "first_row": g["date"].iloc[0], "last_row": g["date"].iloc[-1],
            "rows": len(g), "name": b["code_name"] if b is not None else "",
            "hash": sha(f)})
    roster = pd.DataFrame(roster)
    roster.to_csv(a.out / "roster.csv", index=False)
    pd.DataFrame(gaps, columns=["code", "missing_days", "first", "last"]
                 ).to_csv(a.out / "gaps.csv", index=False)
    daily[["date", "listed_n", "suspended_n", "zero_amount_n", "eligible_n"]
          ].to_csv(a.out / "calendar.csv", index=False)
    s, e = dates[0], dates[-1]
    want = basic[(basic["ipoDate"] <= e) & (basic["outDate"].isna()
                                            | (basic["outDate"] >= s))]
    live_bad = long[(long["tradestatus"] == 0) & (long["volume"] > 0)]
    ver = {
        "algo": ALGO,
        "generated_at_utc": dt.datetime.now(dt.UTC).isoformat(
            timespec="seconds"),
        "reviewer": a.reviewer,
        "source_asof": e,
        "roster": {"codes": len(roster),
                   "expected_from_basic": len(want),
                   "expected_without_file": sorted(
                       set(want["code"]) - set(roster["code"])),
                   "file_without_basic": sorted(
                       set(roster["code"]) - set(basic["code"])),
                   "duplicate_codes_in_basic": int(
                       basic["code"].duplicated().sum())},
        "calendar": {"first": s, "last": e, "days": len(dates)},
        "census": {"listed_n_min": int(daily["listed_n"].min()),
                   "listed_n_max": int(daily["listed_n"].max()),
                   "eligible_n_last": int(daily["eligible_n"].iloc[-1])},
        "coverage": {"codes_with_gaps": len(gaps),
                     "gap_days_total": int(sum(x["missing_days"]
                                               for x in gaps)),
                     "suspended_with_volume_rows": len(live_bad),
                     "chain_breaks": len(brk)},
        "market_scope": "沪深 A 股（sh.60/68，sz.00/30），含 ST，不含北交所、B 股",
        "units": {"amount": "元", "volume": "股"},
        "pit_replay": pit,
        "ema": {"alpha": [0.10, 0.05], "adjust": False,
                "start_date": s,
                "initial_value": float(daily["net_adv"].iloc[0]),
                "last": {"ema_010": float(daily["ema_010"].iloc[-1]),
                         "ema_005": float(daily["ema_005"].iloc[-1])},
                "records": len(daily),
                "missing_rule": "缺日不参与递推；本次无缺日"},
        "sources": sources,
        "failures": json.loads((a.src / "failures.json").read_text())
        if (a.src / "failures.json").exists() else [],
        "roster_sha256": sha(a.out / "roster.csv"),
        "calendar_sha256": sha(a.out / "calendar.csv"),
        "breadth_daily_sha256": sha(a.out / "breadth_daily.csv"),
    }
    (a.out / "verification.json").write_text(
        json.dumps(ver, ensure_ascii=False, indent=1))
    print(json.dumps({k: ver[k] for k in ("roster", "calendar", "census",
                                          "coverage", "pit_replay")},
                     ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
