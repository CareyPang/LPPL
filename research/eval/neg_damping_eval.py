"""预登记 §26：负泡沫 LPPLS（−ln P）底部方向，阻尼门槛 0.5（主）/ 1.0（严格对照）首报检验。

判据、零对照与门见 docs/preregistration.md §26（先登记后运行）。判定段 = 校准段 + 测试段（2019-01-01 至 2025-08-31，7 指数）；
开发段（2000–2018，6 指数，已看过）只作参考。
用法：LPPLS_BOX=v2 PYTHONPATH=. python -m research.eval.neg_damping_eval"""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pandas as pd

os.environ.setdefault("LPPLS_BOX", "v2")

from ..features.lppls_rules import _derived, rules  # noqa: E402
from ..labels.run_bottom import build  # noqa: E402
from ..labels.run_top import FROZEN, INDEXES  # noqa: E402
from ..labels.top import event_segments  # noqa: E402
from .dataset import price_series  # noqa: E402
from .precision_baseline import first_alarms  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
FEAT = ROOT / "data/features"
LAB = ROOT / "data/labels/bottom_v1"
OUT = ROOT / "reports/neg_damping_rerun"
ARMS = {"D≥0.5（主）": 0.5, "D≥1.0（严格对照）": 1.0, "D≥0.3（只描述）": 0.3, "不设阻尼（只描述）": -np.inf}
PRIMARY, STRICT = "D≥0.5（主）", "D≥1.0（严格对照）"
SCALES = {"6-24m": (127, 504), "6-12m": (127, 252), "12-24m": (253, 504)}
SEGMENTS = {
    "判定段（校准+测试）": ("lppls_v2_neg_lite_caltest", "2019-01-01", "2025-08-31"),
    "校准段": ("lppls_v2_neg_lite_caltest", "2019-01-01", "2021-12-31"),
    "测试段": ("lppls_v2_neg_lite_caltest", "2022-01-01", "2025-08-31"),
    "开发段（已看过）": ("lppls_v2_neg_lite", "2000-01-01", "2018-12-31"),
}
DECISION = "判定段（校准+测试）"
Q, H, COVER_BACK, N_PERM, MIN_SHIFT, SEED = 0.10, 120, 120, 2000, 250, 20261210


def bottom_events(sym: str, logp: pd.Series) -> np.ndarray:
    """阶段底在价格日历上的位置（主标签事件段末 +1 日）。标签文件不入 git，缺失时按冻结数据重建。"""
    f = LAB / f"{sym}.parquet"
    if not f.exists():
        LAB.mkdir(parents=True, exist_ok=True)
        d = pd.read_parquet(FROZEN / f"{sym}_qfq.parquet")
        build(sym, pd.DatetimeIndex(d.date), np.log(d.close.to_numpy(float))).to_parquet(f)
    lab = pd.read_parquet(f)["main__y"]
    cal = logp.index
    out = []
    for _, end in event_segments(lab):
        i = cal.get_indexer([end])[0]
        if 0 <= i + 1 < len(cal):
            out.append(i + 1)
    return np.array(sorted(out), dtype=int)


def confidence(scan: pd.DataFrame, logp: pd.Series) -> dict[tuple[str, str], pd.Series]:
    pos = pd.Series(np.arange(len(logp)), index=logp.index)
    lp = logp.to_numpy()
    end = pos.reindex(scan.date).to_numpy()
    scan = scan.assign(y_std=[lp[e + 1 - n : e + 1].std() for e, n in zip(end, scan.n, strict=True)])
    d = _derived(scan)
    box = rules(d).box
    out = {}
    for arm, thr in ARMS.items():
        ok = box & (d.D >= thr)
        for sc, (lo, hi) in SCALES.items():
            m = d.n.between(lo, hi)
            out[(arm, sc)] = ok[m].groupby(d.date[m]).mean()
    return out


def stats(alarm: np.ndarray, gpos: np.ndarray, epos: np.ndarray, ecov: np.ndarray, h: int) -> tuple[int, int, int]:
    """(首报数, 命中首报数, 被覆盖的阶段底数)。"""
    fa = first_alarms(alarm, gpos)
    a = gpos[fa]
    nxt = np.searchsorted(epos, a, side="right")
    ok = nxt < len(epos)
    hits = int((ok & (epos[np.minimum(nxt, max(len(epos) - 1, 0))] - a <= h)).sum()) if len(epos) else 0
    apos = gpos[alarm]
    lo = np.searchsorted(apos, ecov - COVER_BACK, side="left")
    hi = np.searchsorted(apos, ecov, side="left")
    return len(fa), hits, int((hi > lo).sum())


def evaluate(seg: str, q: float = Q, h: int = H, scale: str = "6-24m", cover_from_scan: bool = False) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    feat, lo, hi = SEGMENTS[seg]
    lo, hi = pd.Timestamp(lo), pd.Timestamp(hi)
    if not any((FEAT / feat).glob("*.parquet")):
        raise FileNotFoundError(f"没有扫描文件：{FEAT / feat}（先跑 lppls_scan，见 §26.1）")
    per, eps = [], []
    null = {arm: np.zeros((N_PERM, 3)) for arm in ARMS}
    obs = {arm: np.zeros(3) for arm in ARMS}
    n_events = 0
    for k, sym in enumerate(INDEXES):
        f = FEAT / feat / f"{sym}.parquet"
        if not f.exists():
            continue
        sc = pd.read_parquet(f)
        sc = sc[(sc.date >= lo) & (sc.date <= hi)]
        if sc.empty:
            continue
        logp = price_series(sym)
        cal = logp.index
        close = np.exp(logp.to_numpy())
        conf = confidence(sc, logp)
        epos = bottom_events(sym, logp)
        grid = conf[(PRIMARY, scale)].index
        gpos = cal.get_indexer(grid)
        # 覆盖率分母的起点：默认从第一个有 127 日以上窗口的 as-of 起算（此前不可能有报警）；
        # cover_from_scan=True 改从第一个扫描日起算（§26.3 另一种读法，只影响科创50，见 §26.7）
        start = cal.get_indexer([sc.date.min()])[0] if cover_from_scan else gpos[0]
        ecov = epos[(epos >= start + COVER_BACK) & (epos <= gpos[-1])]
        n_events += len(ecov)
        step = max(1, int(np.median(np.diff(gpos))))
        for arm in ARMS:
            alarm = conf[(arm, scale)].reindex(grid).fillna(0).to_numpy() >= q
            nf, nh, nc = stats(alarm, gpos, epos, ecov, h)
            obs[arm] += (nf, nh, nc)
            rng = np.random.default_rng(SEED + 1000 * k + int(10 * max(ARMS[arm], -1)))
            sims = np.zeros((N_PERM, 3))
            lo_s, hi_s = MIN_SHIFT // step, len(alarm) - MIN_SHIFT // step
            if alarm.any() and hi_s > lo_s:
                for b in range(N_PERM):
                    sims[b] = stats(np.roll(alarm, int(rng.integers(lo_s, hi_s))), gpos, epos, ecov, h)
            null[arm] += sims
            with np.errstate(invalid="ignore", divide="ignore"):
                nm = np.nanmean(np.where(sims[:, 0] > 0, sims[:, 1] / sims[:, 0], np.nan)) if sims[:, 0].any() else np.nan
            per.append(dict(segment=seg, arm=arm, symbol=sym, alarm_days=int(alarm.sum()), n_first=nf, hits=nh,
                            hit=nh / nf if nf else np.nan, hit_null=nm, events=len(ecov), covered=nc))
            for i in first_alarms(alarm, gpos):
                a = gpos[i]
                nx = epos[epos > a]
                e = int(nx[0]) if len(nx) else -1
                eps.append(dict(segment=seg, arm=arm, symbol=sym, date=cal[a].date(), lead=(e - a) if e >= 0 else np.nan,
                                hit=bool(e >= 0 and e - a <= h),
                                fwd120=close[a + 120] / close[a] - 1 if a + 120 < len(close) else np.nan))
    rows = []
    for arm in ARMS:
        nf, nh, nc = obs[arm]
        s = null[arm]
        with np.errstate(invalid="ignore", divide="ignore"):
            hn = np.where(s[:, 0] > 0, s[:, 1] / s[:, 0], np.nan)
        cn = s[:, 2] / n_events if n_events else np.full(N_PERM, np.nan)
        hit = nh / nf if nf else np.nan
        cov = nc / n_events if n_events else np.nan
        rows.append(dict(segment=seg, arm=arm, q=q, H=h, scale=scale, n_first=int(nf), hits=int(nh), hit=hit,
                         hit_null=np.nanmean(hn) if nf else np.nan,
                         hit_p=float(np.nanmean(hn >= hit)) if nf else np.nan,
                         events=n_events, covered=int(nc), cover=cov, cover_null=float(np.nanmean(cn)),
                         cover_p=float(np.mean(cn >= cov)) if nf else np.nan))
    return pd.DataFrame(rows), pd.DataFrame(per), pd.DataFrame(eps)


def gate(summ: pd.DataFrame, per: pd.DataFrame, arm: str) -> dict:
    s = summ[(summ.segment == DECISION) & (summ.arm == arm)].iloc[0]
    p = per[(per.segment == DECISION) & (per.arm == arm) & (per.n_first >= 3)]
    sub = {seg: summ[(summ.segment == seg) & (summ.arm == arm)].iloc[0] for seg in ("校准段", "测试段")}
    g = {
        "1 首报数 ≥ 20": bool(s.n_first >= 20),
        "2 首报命中率 p ≤ 0.05": bool(s.hit_p <= 0.05),
        "3 阶段底覆盖率 p ≤ 0.05": bool(s.cover_p <= 0.05),
        "4 ≥4 个指数命中率高于本指数零对照": bool((p.hit > p.hit_null).sum() >= 4),
        "5 校准段、测试段命中率都高于零对照": bool(all(x.hit > x.hit_null for x in sub.values())),
    }
    g["通过"] = all(g.values())
    return g


def fmt(df: pd.DataFrame) -> str:
    return df.to_markdown(index=False, floatfmt=".3f")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    S, P, E = [], [], []
    for seg in SEGMENTS:
        s, p, e = evaluate(seg)
        S.append(s), P.append(p), E.append(e)
    summ, per, eps = pd.concat(S), pd.concat(P), pd.concat(E)
    sens = pd.concat([evaluate(DECISION, q=q)[0] for q in (0.05, 0.20)]
                     + [evaluate(DECISION, scale=sc)[0] for sc in ("6-12m", "12-24m")]
                     + [evaluate(DECISION, h=60)[0]])
    summ.to_csv(OUT / "summary.csv", index=False)
    per.to_csv(OUT / "per_index.csv", index=False)
    eps.to_csv(OUT / "episodes.csv", index=False)
    sens.to_csv(OUT / "sensitivity.csv", index=False)
    gates = {arm: gate(summ, per, arm) for arm in (PRIMARY, STRICT)}
    cols = ["segment", "arm", "n_first", "hits", "hit", "hit_null", "hit_p", "events", "covered", "cover", "cover_null", "cover_p"]
    lead = (eps[(eps.segment == DECISION) & eps.hit].groupby("arm").lead.describe()[["count", "25%", "50%", "75%"]].reset_index())
    fwd = eps[eps.segment == DECISION].groupby("arm").fwd120.agg(["count", "median", lambda x: (x > 0).mean()]).reset_index()
    fwd.columns = ["arm", "n", "fwd120_median", "fwd120_up_share"]
    with open(ROOT / "reports/neg_damping_rerun.md", "w", encoding="utf-8") as f:
        f.write("# 负泡沫 LPPLS 底部方向：阻尼 0.5（主）/ 1.0（严格对照）首报检验（预登记 §26）\n\n")
        f.write(f"报警 = 127–504 日窗口合格比例 ≥ {Q}；首报间隔 20 日；命中 = 首报后 {H} 日内出现阶段底；"
                f"零对照 = 报警序列循环平移 {N_PERM} 次（≥{MIN_SHIFT} 日）。\n\n")
        f.write("## 门（判定段，五条全过才通过）\n\n")
        f.write(fmt(pd.DataFrame([{"臂": a, **{k: ("是" if v else "否") for k, v in g.items()}} for a, g in gates.items()])) + "\n\n")
        f.write(f"**主臂结论：{'通过' if gates[PRIMARY]['通过'] else '未通过'}**（严格对照不作为门）\n\n")
        f.write("## 汇总\n\n" + fmt(summ[cols]) + "\n\n")
        f.write("## 判定段逐指数\n\n" + fmt(per[per.segment == DECISION].drop(columns="segment")) + "\n\n")
        f.write("## 判定段：命中首报的提前天数\n\n" + fmt(lead) + "\n\n")
        f.write("## 判定段：首报后 120 日收益\n\n" + fmt(fwd) + "\n\n")
        f.write("## 敏感性（只报告，不参与判定）\n\n" + fmt(sens[["arm", "q", "H", "scale"] + cols[2:]]) + "\n")
    print(open(ROOT / "reports/neg_damping_rerun.md", encoding="utf-8").read())


if __name__ == "__main__":
    main()
