"""As-of close. Stage 4 marks plus the frozen Stage 5 young pullback pool."""

from collections import defaultdict

import numpy as np

from .decisions import regime

STAGES = ("初期", "中期")
STAGES = ("未成段", "初期", "中期", "高位", "分歧", "转弱")


def ranks(values, valid):
    """Minimum rank on ties, invalid values last."""
    result = np.full(len(values), 32767, dtype=np.int16)
    use = np.flatnonzero(valid)
    sorted_values = np.sort(-values[use])
    result[use] = 1 + np.searchsorted(sorted_values, -values[use])
    return result


class CloseSignals:
    """A single forward pass. No intraday execution or post-event labels."""

    def __init__(self, m, until=None):
        self.m = m
        self.end = len(m.cal) - 1 if until is None else until
        self.stage = np.zeros(m.shape, np.int8)
        self.age = np.zeros(m.shape, np.int16)
        self.high20 = np.zeros(m.shape, bool)
        self.boards = np.zeros(m.shape, np.int16)
        self.ma4 = np.zeros(m.shape, np.float64)
        self.days = {}
        self.build()

    def build(self):
        m = self.m
        # Series linked on each date using that day's reference previous close.
        price_history = np.zeros((21, m.n))
        above = np.zeros(m.n, bool)
        peak = np.zeros(m.n)
        age = np.zeros(m.n, int)
        stale = np.zeros(m.n, int)
        scale = np.ones(m.n)
        active = np.zeros(m.n, bool)
        last_breadth = 0.5

        for i in range(self.end + 1):
            c, p, a, v = m.c[i], m.p[i], m.a[i], m.v[i]
            valid = (c > 0) & (p > 0) & (a > 0) & (v > 0)
            ok = valid & (m.st[i] == 0)
            ratio = np.divide(c, p, out=np.ones(m.n), where=valid)
            # Historical marks on today's price basis. Gaps force a new ranking window.
            if i:
                adjustment = np.divide(
                    p, m.c[i - 1], out=np.ones(m.n), where=(m.c[i - 1] > 0) & valid
                )
                price_history[:-1] = price_history[1:] * adjustment
            price_history[-1] = c
            prev_streak = self.boards[i - 1] if i else np.zeros(m.n, int)
            dn, up = m.limits(i)
            sealed = ok & (np.abs(c - up) < 0.001)
            self.boards[i] = np.where(sealed, prev_streak + 1, 0)
            if i < 20:
                continue
            no_gaps = (price_history > 0)[::-1].cumprod(axis=0).astype(bool)
            history = ok & no_gaps[20]
            self.ma4[i] = np.where(no_gaps[3], price_history[-4:].mean(0), 0.0)
            high20 = history & (c >= price_history[-20:].max(0) - 1.0e-7)
            self.high20[i] = high20
            rs = {}
            gains = {}
            cut = {}
            for j in (5, 10, 20):
                good = ok & no_gaps[j]
                gains[j] = np.round(
                    100 * (np.divide(c, price_history[-j - 1], out=np.zeros(m.n), where=good) - 1),
                    8,
                )
                rs[j] = ranks(gains[j], good)
                cut[j] = max(1, int(np.ceil(good.sum() * 0.01)))

            ra = ranks(a, ok)
            impulse = (
                history
                & high20
                & (ra <= 300)
                & (
                    ((gains[5] >= 10) & (rs[5] <= cut[5]))
                    | ((gains[10] >= 15) & (rs[10] <= cut[10]))
                )
            )
            continuing = active & history
            active = continuing | impulse
            age = np.where(continuing, age + 1, active.astype(int))
            self.age[i] = age
            scale = np.where(continuing, scale * ratio, 1.0)
            newhigh = scale > peak + 1.0e-9
            stale = np.where(continuing & ~newhigh, stale + 1, 0)
            peak = np.where(continuing, np.maximum(peak, scale), 1.0)
            dd = scale / peak - 1
            under10 = c < price_history[-10:].mean(0) - 1.0e-7
            stop = active & ((under10 & above) | (dd <= -0.15 + 1.0e-10) | (stale >= 10))
            above = under10
            fade = (
                stop
                | ((c < price_history[-5:].mean(0) - 1.0e-7) & (c < p))
                | (dd <= -0.1 + 1.0e-10)
            )
            div = (c < p) | ((m.h[i] >= up - 0.001) & ~sealed) | (c * v < a - 0.01)
            stage = np.select(
                [~active, fade, div, (age >= 11) | (scale >= 1.5 - 1.0e-10), age <= 3],
                [0, 5, 4, 3, 1],
                default=2,
            )
            self.stage[i] = stage
            breadth = (ok & (c > p)).sum() / max(1, ok.sum())
            dn_count = int(((c <= dn + 0.001) & ok).sum())
            phase = regime(breadth, int(sealed.sum()), dn_count, last_breadth)
            last_breadth = breadth
            self.days[i] = dict(regime=phase, breadth=float(breadth))
            active &= ~stop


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


def prepare(m, ds, end):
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
    np.zeros(end + 1)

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
        if t < 20:
            continue
        no_gaps = (ph > 0)[::-1].cumprod(axis=0).astype(bool)
        complete = ok & no_gaps[20]

        def gain(j, c=c, ok=ok, no_gaps=no_gaps):
            return np.round(
                100 * (np.divide(c, ph[-1 - j], out=np.ones(n), where=ok & no_gaps[j]) - 1),
                8,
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
        hot = wick | (r3 >= np.where(m.fast_at(t), 38.0, 25.0))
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

            pool = {"young": pick(young)}
            rows = {}
            selected = pool["young"]
            for k in selected:
                sym = m.codes[k]
                sector = int(g[k])
                same = [j for j in peers.get(sector, []) if j != k][:15]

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
                row["I"] = same
                rows[k] = row
            days[t] = dict(
                T=m.cal[t],
                pool=pool,
                rows=rows,
                regime=day["regime"],
                breadth=day["breadth"],
                unlocks=unlocks,
            )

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

    return days
