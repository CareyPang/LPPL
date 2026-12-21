"""Compute closing observations only. All history ends at t. Never reads outcomes."""

import math
from collections import defaultdict

import numpy as np

from .market4 import STAGES, ranks


def clean(d):
    if isinstance(d, dict):
        return {str(k): clean(v) for k, v in d.items()}
    if isinstance(d, (list, tuple, np.ndarray)):
        return [clean(v) for v in d]
    if isinstance(d, np.generic):
        d = d.item()
    if isinstance(d, float) and not math.isfinite(d):
        return None
    return d


def sortamt(ids, a, codes):
    return sorted(map(int, ids), key=lambda k: (-a[k], codes[k]))


def core(t, m, ds, ok, group, sum10, under10):
    ids = sortamt(np.flatnonzero(ok & (sum10 > 0)), sum10, m.codes)
    pools = defaultdict(list)
    for k in ids:
        g = int(group[k])
        if g >= 0 and len(pools[g]) < 16:
            pools[g].append(k)
    active = np.flatnonzero(ok & (ds.age[t] > 0))
    also = defaultdict(set)
    for k in active:
        if group[k] >= 0:
            also[int(group[k])].add(int(k))
    resets = []
    for g, lst in pools.items():
        key = list(also[g].union(lst[:15]))
        if len(key) >= 5 and np.mean(under10[key]) > 0.70:
            resets.append(g)
    return pools, sorted(resets)


def prepare(m, ds, end, emit=False):
    n = m.n
    ph = np.zeros((21, n))
    days = {}
    seen = np.full(n, -100, np.int32)
    start = np.full(n, -1, np.int32)
    leg = start.copy()
    peak = np.zeros(n)
    peak_t = start.copy()
    pamt = np.zeros(n)
    shrunk = np.ones(n) * 1e8
    bad = np.zeros(n, bool)
    maxdrop = np.zeros(n)
    wasbelow = bad.copy()
    under5 = bad.copy()
    np.zeros(n)
    amt_tot = np.zeros(end + 1)
    ret_hist = np.zeros((10, n))
    market_r = np.zeros(10)
    before = []
    for t in range(end + 1):
        c, p, a, v = m.c[t], m.p[t], m.a[t], m.v[t]
        valid = (p > 0) & (c > 0) & (a > 0) & (v > 0)
        ok = valid & (m.st[t] == 0)
        ratio = np.divide(c, p, out=np.ones(n), where=valid)
        if t:
            link = np.divide(p, m.c[t - 1], out=np.ones(n), where=valid & (m.c[t - 1] > 0))
            ph[:-1] = ph[1:] * link
            peak *= link
        ph[-1] = c
        ret_hist[:-1] = ret_hist[1:]
        ret_hist[-1] = ratio - 1
        market_r[:-1] = market_r[1:]
        market_r[-1] = np.mean(ratio[ok] - 1)
        amt_tot[t] = a[ok].sum()
        if t < 20:
            continue
        no_gaps = (ph > 0)[::-1].cumprod(axis=0).astype(bool)
        complete = ok & no_gaps[20]

        def gain(j, c=c, ok=ok, no_gaps=no_gaps):
            return np.round(
                100 * (np.divide(c, ph[-1 - j], out=np.ones(n), where=ok & no_gaps[j]) - 1), 8
            )

        r5, r10, r20 = (ranks(gain(j), ok & no_gaps[j]) for j in (5, 10, 20))
        r3 = gain(3)
        ra = ranks(a, ok)
        top = (ra <= 50) & (np.minimum.reduce([r5, r10, r20]) <= 15)
        seen = np.where(top, t, seen)
        ma5, ma10, ma20 = [ph[-j:].mean(0) for j in (5, 10, 20)]
        price_ok = c > ma10 + 1.0e-7
        below = c < ma20 - 1.0e-7
        after = start >= 0
        d = t - peak_t
        draw = 1 - np.divide(c, peak, out=np.ones(n), where=peak > 0)
        meanamt = m.a[t - 5 : t].mean(0)
        weak = ((draw >= 0.15 - 1e-9) & after) | (below & (a >= meanamt * 1.30))
        upper = m.h[t] - np.maximum(c, m.o[t])
        bar = m.h[t] - m.l[t]
        wick = (
            (bar > 0)
            & (upper >= 0.45 * bar - 1.0e-7)
            & (a >= 1.5 * meanamt)
            & (c >= ph[-20:].max(0) * 0.9)
            & (ratio <= 1.03 + 1e-9)
        )
        hot = wick | (r3 >= np.where(m.fast, 38.0, 25.0))
        first = (t - seen < 10) & price_ok
        turn = under5 & (c > ma5 + 1e-7) & (c > m.o[t])
        rest = (
            after & (d >= 3) & (d <= 9) & (maxdrop < 0.15 - 1e-9) & ~bad & (shrunk < 0.65 - 1e-10)
        )
        reset = rest & turn & (r20 <= 30)
        phase = np.select([~complete, weak, hot, reset, first], [0, 4, 3, 2, 1], default=0)
        good = (phase == 1) | (phase == 2)
        young = (
            after
            & (d >= 1)
            & (d <= 8)
            & (draw >= 0.05 - 1e-9)
            & ~below
            & (a <= pamt)
            & complete
            & ~weak
            & ~hot
        )
        selectable = complete & (ra <= 300)
        # Capture first prior segment and peak even on the day of a break.
        newseg = good & ~after
        start[newseg] = t
        leg[newseg | (phase == 2)] = t
        day = ds.days[t]
        if t >= m.first - 1:
            g = m.group(t)
            sum10 = m.a[t - 9 : t + 1].sum(0) * no_gaps[9]
            peers, unlocks = core(t, m, ds, ok, g, sum10, c < ma10 - 1e-7)

            def pick(mask, selectable=selectable, a=a):
                return sortamt(np.flatnonzero(selectable & mask), a, m.codes)[:3]

            pool = {
                "old": [int(k) for k in day["broad"] if ds.stage[t, k] in (1, 2)],
                "weak": [] if day["pool"]["FADE"] is None else [int(day["pool"]["FADE"])],
                "new": pick(good),
                "one": pick(phase == 1),
                "two": pick(phase == 2),
                "rise": pick((phase == 2) & (a > m.a[t - 1])),
                "young": pick(young),
            }
            # Classify every identified pullback before knowing its path.
            watch = (
                after
                & complete
                & (d >= 1)
                & (d <= 9)
                & ((draw >= 0.05 - 1e-9) | (maxdrop >= 0.05 - 1e-9) | reset | weak)
            )
            events = []
            for k in np.flatnonzero(watch):
                label = (
                    "破位"
                    if weak[k]
                    else "透支"
                    if hot[k]
                    else "二波重置"
                    if reset[k]
                    else "缩量待转"
                    if rest[k]
                    else "早修观察"
                    if young[k]
                    else "其他回落"
                )
                events.append(
                    dict(
                        symbol=m.codes[k],
                        T=m.cal[t],
                        origin=m.cal[start[k]],
                        peak=m.cal[peak_t[k]],
                        lag=d[k],
                        peak_ratio=peak[k] / c[k],
                        dd=draw[k],
                        max_dd=maxdrop[k],
                        min_amt_ratio=shrunk[k] if d[k] > 1 else None,
                        rank20=int(r20[k]),
                        state=label,
                        above10=price_ok[k],
                        back5=turn[k],
                        phase=int(phase[k]),
                        liquid=ra[k] <= 300,
                        ratio_today=a[k] / pamt[k],
                        cash_up=a[k] > m.a[t - 1, k],
                    )
                )
            # Lead and cross-industry proxies are computed on a prefix only.
            idx = np.flatnonzero(ok & (ra <= 300) & no_gaps[10])
            z = ret_hist[:, idx] - ret_hist[:, idx].mean(0)
            z /= np.maximum(np.linalg.norm(z, axis=0), 1e-12)
            defaultdict(list)
            rows = {}
            selected = sorted(
                set(sum(pool.values(), []))
                | set(pick(good))
                | set(np.flatnonzero(selectable & good).tolist())
            )
            for k in selected:
                sym = m.codes[k]
                sector = int(g[k])
                same = [j for j in peers.get(sector, []) if j != k][:15]
                u = ret_hist[:, k] - ret_hist[:, k].mean()
                corr = (u @ z) / max(1e-12, np.linalg.norm(u))
                pos = np.flatnonzero((corr > 1.0e-9) & (idx != k))
                cross = idx[pos[np.argsort(-corr[pos], kind="stable")[:15]]].tolist()
                old = day["rows"].get(k, {})
                origin = (
                    m.cal[leg[k]]
                    if leg[k] >= 0
                    else (m.cal[t - int(ds.age[t, k]) + 1] if ds.age[t, k] else m.cal[t])
                )
                denom = m.info["itags"][sector] if sector >= 0 else "无行业"
                board = bool(np.any(ds.boards[t - 1 : t + 1, k] >= 2))
                row = dict(
                    T=m.cal[t],
                    symbol=sym,
                    industry=denom,
                    g=sector,
                    industry_date=m.info["itimes"][m.group_day[t]],
                    stockwave=sym + "@" + origin,
                    oldstock=old.get("stockwave", ""),
                    oldwave=old.get("wave_id", ""),
                    stage_asof=["观察", "一波", "二波", "透支", "破位"][phase[k]],
                    stage4=STAGES[ds.stage[t, k]],
                    rank5=int(r5[k]),
                    rank10=int(r10[k]),
                    rank20=int(r20[k]),
                    rankAmt=int(ra[k]),
                    r3=r3[k],
                    prev=c[k],
                    amount=a[k],
                    prior_seen=int(t - seen[k]),
                    above10=price_ok[k],
                    up5=turn[k],
                    peakday=m.cal[peak_t[k]] if after[k] else "",
                    peakgap=d[k] if after[k] else None,
                    dd=draw[k] if after[k] else None,
                    min_amt=shrunk[k] if after[k] and d[k] > 1 else None,
                    alloc="连板" if board else "容量" if ra[k] <= 30 else "其他",
                    young=young[k],
                    tagged=bool(good[k] and selectable[k]),
                    rest=rest[k],
                )
                for key, ids in [("I", same), ("X", cross)]:
                    row[key] = ids
                    leader = linkage = carry = False
                    if len(ids) >= 5:
                        amt5 = m.a[t - 5 : t + 1, ids].sum(1) / amt_tot[t - 5 : t + 1]
                        share = amt5[-1] / amt5[:-1].mean()
                        active = int((ret_hist[-1, ids] >= 0.05 - 1e-9).sum())
                        lead = (ret_hist[-6:-1, k] >= 0.03 - 1e-9) & (
                            ret_hist[-5:, ids].mean(1) > market_r[-5:]
                        )
                        carry = bool(lead.any())
                        relative = int((a[ids] > a[k]).sum()) + 1
                        strength = int((r5[ids] < r5[k]).sum()) + 1
                        leader = relative <= 2 and strength <= 3
                        linkage = active >= 2 and share > 1.1
                        rival = np.any(
                            (m.a[t - 1, ids] < m.a[t - 1, k])
                            & (a[ids] > a[k])
                            & (ratio[ids] > ratio[k])
                        )
                        row.update(
                            {
                                key + "share": share,
                                key + "strong": active,
                                key + "lead": int(lead.sum()),
                                key + "amt": relative,
                                key + "pos": strength,
                                key + "rival": rival,
                                key + "excess": ret_hist[-1, k] - ret_hist[-1, ids].mean(),
                            }
                        )
                    row.update(
                        {key + "leader": leader, key + "theme": linkage, key + "follow": carry}
                    )
                rows[k] = row
            for side in ("I", "X"):
                for suffix in ("leader", "theme", "follow", "both", "full"):

                    def target(k, rows=rows, suffix=suffix, side=side):
                        r = rows[k]
                        if not r["tagged"]:
                            return False
                        if suffix in ("both", "full"):
                            return (
                                r[side + "leader"]
                                and r[side + "theme"]
                                and (suffix == "both" or r[side + "follow"])
                            )
                        return r[side + suffix]

                    pool[side + suffix] = sortamt([k for k in rows if target(k)], a, m.codes)[:3]
            days[t] = dict(
                T=m.cal[t],
                pool=pool,
                rows=rows,
                regime=day["regime"],
                breadth=day["breadth"],
                unlocks=unlocks,
            )
            before.extend(events)
        # Update state only after classification. Today's close cannot enter the earlier rest.
        update = newseg | ((start >= 0) & (c >= peak - 1.0e-7))
        old = (start >= 0) & ~update
        peak_t[update] = t
        peak[update] = c[update]
        pamt[update] = a[update]
        shrunk[update] = 1e8
        bad[update] = False
        maxdrop[update] = 0
        shrunk[old] = np.minimum(shrunk[old], a[old] / pamt[old])
        bad[old] |= below[old] & wasbelow[old]
        maxdrop[old] = np.maximum(maxdrop[old], draw[old])
        stop = weak | ~complete
        leg[stop] = -1
        start[stop] = -1
        peak[stop] = 0
        peak_t[stop] = -1
        seen[stop] = -100
        wasbelow = below
        under5 = c <= ma5 + 1e-7
        if emit and t % 200 == 0:
            print("daily", m.cal[t], len(before), flush=True)
    return days, before
