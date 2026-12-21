"""Stage 7 technical screening. Same market history and two independent count paths."""

import math

import numpy as np

from . import closebars
from .features5 import clean, prepare
from .market4 import CloseSignals, ranks
from .strategy import threshold


def gates(m, picks, regime):
    # Reconstruct the original fine-grained funnel, independent of features5.prepare.
    n = m.n
    closes = np.zeros((21, n))
    known = np.full(n, -9999, dtype=int)
    origin = known.copy()
    proof = known.copy()
    peak_day = known.copy()
    peak = np.zeros(n)
    pamt = np.zeros(n)
    for t in range(m.last + 1):
        c, p, a, v = m.c[t], m.p[t], m.a[t], m.v[t]
        ok = (p > 0) & (c > 0) & (a > 0) & (v > 0)
        tradable = ok & (m.st[t] == 0)
        ratio = np.divide(c, p, out=np.ones(n), where=ok)
        if t:
            link = np.divide(p, m.c[t - 1], out=np.ones(n), where=ok & (m.c[t - 1] > 0))
            closes[:-1] = closes[1:] * link
            peak *= link
        closes[-1] = c
        if t < 20:
            continue
        complete = tradable & (closes > 0).all(0)

        def gain(d, tradable=tradable, c=c):
            mask = tradable & (closes[-d - 1 :] > 0).all(0)
            rise = np.round(
                100 * (np.divide(c, closes[-d - 1], out=np.ones(n), where=mask) - 1.0), 8
            )
            return rise, mask

        amt_rank = ranks(a, tradable)
        hot_rank = np.minimum.reduce([ranks(*gain(d)) for d in [5, 10, 20]])
        flag = (amt_rank <= 50) & (hot_rank <= 15)
        known[flag] = t
        above10 = c > closes[-10:].mean(0) + 1e-7
        below = c < closes[-20:].mean(0) - 1e-7
        active = origin >= 0
        lag = t - peak_day
        draw = 1 - np.divide(c, peak, out=np.ones(n), where=peak > 0)
        prevamt = m.a[t - 5 : t].mean(0)
        weak = (active & (draw >= 0.15 - 1e-9)) | (below & (a >= prevamt * 1.3))
        spread = m.h[t] - m.l[t]
        upper = m.h[t] - np.maximum(c, m.o[t])
        wick = (
            (spread > 0)
            & (upper >= 0.45 * spread - 1e-7)
            & (a >= 1.5 * prevamt)
            & (c >= closes[-20:].max(0) * 0.9)
            & (ratio <= 1.03 + 1e-9)
        )
        hot = wick | (gain(3)[0] >= np.where(m.fast, 38.0, 25.0))
        if t == m.last:
            break
        new = (~active) & complete & (~weak) & (~hot) & (t - known < 10) & above10
        origin[new] = t
        proof[new] = known[new]
        update = new | (active & (c >= peak - 1e-7))
        peak[update] = c[update]
        peak_day[update] = t
        pamt[update] = a[update]
        stop = weak | ~complete
        origin[stop] = known[stop] = proof[stop] = peak_day[stop] = -9999
        peak[stop] = 0
    counts = {}
    elig = complete.copy()
    for name, mask in zip(
        ["complete", "identified", "lag", "draw", "above20", "not_hot", "amount", "liquid"],
        [
            complete,
            active,
            (lag >= 1) & (lag <= 8),
            (draw >= 0.05 - 1e-9) & (draw < 0.15 - 1e-9),
            ~below,
            ~hot,
            a <= pamt,
            amt_rank <= 300,
        ],
        strict=False,
    ):
        elig &= mask
        counts[name] = int(elig.sum())
    fresh = sorted(np.flatnonzero(elig).tolist(), key=lambda idx: (-a[idx], m.codes[idx]))[:3]
    if fresh != picks:
        raise ValueError("独立漏斗核验未通过")
    counts["top3"] = len(picks)
    rows = [
        ("完整交易日线", counts["complete"], "沪深非风险警示股，前 21 收盘齐全"),
        ("曾获辨识度", counts["identified"], "量额与涨幅达标，仍在有效波段"),
        ("峰后 1–8 日", counts["lag"], "按交易日计"),
        ("回撤 5%–不足15%", counts["draw"], "以前峰收盘为准"),
        ("缩量与流动性", len(picks), "守 MA20 且未过热，成交额不高于峰日且排前 300，再取前三"),
    ]
    early = ["低开探低", "两根低点抬高", "站回并无同伴跌停", "守住动态 MA5"]
    reason = "退潮禁入" if regime == "退潮" else "无备选" if not picks else None
    rows.extend((name, 0 if reason else None, reason or "等待次日 09:40") for name in early)
    return (
        [dict(name=n, value=v, note=s) for n, v, s in rows],
        counts,
        {
            k: dict(
                recognition=m.cal[proof[k]],
                origin=m.cal[origin[k]],
                peak=m.cal[peak_day[k]],
                lag=lag[k],
                amt_keep=a[k] / pamt[k],
                last4=closes[-4:, k].tolist(),
            )
            for k in picks
        },
    )


def controls(m, ds, held):
    t = m.last
    g = m.group(t)
    valid = (m.c[t] > 0) & (m.a[t] > 0) & (m.st[t] == 0)
    out = {}
    for code in sorted(set(held)):
        k = m.ix.get(code)
        if k is None:
            continue
        active = valid & (g == g[k]) & (g[k] >= 0)
        peers = {m.codes[j]: m.a[t, j] for j in np.flatnonzero(active) if j != k}
        out[code] = dict(
            prev=m.c[t, k],
            ma4=ds.ma4[t, k],
            board=bool(ds.boards[t, k] > 0),
            trend=bool(ds.age[t, k] > 0 and ds.high20[t, k]),
            amount=m.a[t, k],
            peers=peers,
        )
    return out


def build(m, bars, held=()):
    day = m.cal[-1]
    ds = CloseSignals(m)
    t = m.last
    # Only construct rows at T. The state pass is from the original first day.
    first = m.first
    m.first = t + 1
    try:
        d = prepare(m, ds, t)[0][t]
    finally:
        m.first = first
    picks = d["pool"]["young"]
    funnel, counts, detail = gates(m, picks, d["regime"])
    extra = {}
    evidence = []
    issue = None
    if picks:
        try:
            extra, evidence = closebars.enrich(m, picks, bars)
        except (FileNotFoundError, ValueError, KeyError) as e:
            issue = type(e).__name__ + " " + str(e)[:250]
    result = []
    for rank, k in enumerate(picks, 1):
        r = d["rows"][k]
        row = {key: value for key, value in r.items() if key not in ("X", "I")}
        sym = m.codes[k]
        cap = math.floor(r["prev"] * (120 if m.fast[k] else 110) + 0.500001) / 100
        row.update(detail[k])
        row.update(
            name=m.latest_names[sym],
            rank=rank,
            ma4=ds.ma4[t, k],
            limit_up=cap,
            peers_a=[m.codes[j] for j in r["I"]],
        )
        row.update(extra.get(k, dict(peers_b=[], v1_hist=None, v1_status="缺分时截面")))
        row.update(threshold(row))
        row.update(
            reachable=row["min_tick"] <= cap, near_limit=(not m.fast[k] and row["g_min"] >= 0.095)
        )
        result.append(row)
    marks = {m.codes[k]: m.c[t, k] for k in np.flatnonzero(m.c[t] > 0)}
    metadata = dict(
        source=m._source,
        history=m._sources,
        industry_date=m.info["itimes"][m.group_day[t]],
        count=len(marks),
        eligible=int(((m.c[t] > 0) & (m.st[t] == 0)).sum()),
        up_stocks=int(((m.c[t] > m.p[t]) & (m.st[t] == 0)).sum()),
        v1_source="历史未复权五分钟线",
        v1_evidence=evidence,
        v1_error=issue,
    )
    if evidence:
        focus = {r["symbol"] for r in result}.union(*(r["peers_a"] + r["peers_b"] for r in result))
        metadata["v1_coverage"] = dict(
            data_days=sum(x["day_symbols"] for x in evidence),
            expected=sum(x["expected_bars"] for x in evidence),
            missing=sum(x["missing_bars"] for x in evidence),
            quarantined=sum(len(x["quarantined"]) for x in evidence),
            no_terminal=sum(len(x["missing_terminal"]) for x in evidence),
            affected_candidates_or_peers=sorted(
                focus & set().union(*(x["missing_by_symbol_zero_based_slots"] for x in evidence))
            ),
            policy="整日缺失或全市场时段缺失则阻断；孤立缺失与分时日收冲突作空值，截面及脉冲按有效样本计算，缺失原因未核实",
        )
    return clean(
        dict(
            T=day,
            regime=d["regime"],
            breadth=d["breadth"],
            up=ds.days[t]["up"],
            down=ds.days[t]["down"],
            unlocks=[m.info["itags"][k] for k in d["unlocks"]],
            funnel=funnel,
            counts=counts,
            candidates=result,
            marks=marks,
            controls=controls(m, ds, list(held) + [m.codes[k] for k in picks]),
            metadata=metadata,
            source=m._source,
            v1_error=issue,
        )
    )
