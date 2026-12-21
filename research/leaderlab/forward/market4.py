"""Daily close calculation. The caller supplies the point-in-time panel."""

import numpy as np

from .decisions import regime

TRADE_STAGES = ("初期", "中期")
STAGES = ("未成段", "初期", "中期", "高位", "分歧", "转弱")
DAYS = ("c", "o", "l", "h", "a", "v", "p", "st")


def ranks(values, valid):
    """Minimum rank on ties, invalid values last."""
    result = np.full(len(values), 32767, dtype=np.int16)
    use = np.flatnonzero(valid)
    sorted_values = np.sort(-values[use])
    result[use] = 1 + np.searchsorted(sorted_values, -values[use])
    return result


class Market:
    def group(self, i):
        idx = self.group_day[i]
        assert idx >= 0 and self.info["itimes"][idx] < self.cal[i]
        return self.ind[idx]

    def limits(self, i):
        main = np.where((self.st[i] != 0) & (self.cal[i] < "2026-07-06"), 5, 10)
        rate = np.where(self.fast, 20, main)
        p = self.p[i]
        return (
            np.floor(p * (100 - rate) + 0.500001) / 100,
            np.floor(p * (100 + rate) + 0.500001) / 100,
        )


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
        sector_wave = {}
        last_outside = {}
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
            top = (np.minimum.reduce(list(rs.values())) <= 10) & (rs[5] < 32767)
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
            group = m.group(i)
            sectors = set(int(x) for x in np.unique(group[active]) if x >= 0)
            sector_wave = {g: sector_wave.get(g, i) for g in sectors}
            live = (stage == 1) | (stage == 2)

            def by_amount(mask, a=a):
                return sorted(
                    np.flatnonzero(mask).tolist(), key=lambda idx: (-a[idx], m.codes[idx])
                )

            focus = by_amount(top & (ra <= 50))[:3]
            both = by_amount(top & (ra <= 10))
            broad = by_amount((ra <= 300) & active)
            gpool = [k for k in broad[:3] if live[k]]

            def first(pool):
                return pool[0] if pool else None

            breadth = (ok & (c > p)).sum() / max(1, ok.sum())
            dn_count = int(((c <= dn + 0.001) & ok).sum())
            phase = regime(breadth, int(sealed.sum()), dn_count, last_breadth)
            last_breadth = breadth
            leader = None
            for k in broad:
                if not live[k] or group[k] < 0:
                    continue
                gr = ok & (group == group[k])
                gr[k] = False
                if gr.sum() < 10 or a[gr].max() > a[k]:
                    continue
                rest = ok & (group != group[k])
                if (c[gr] > p[gr]).mean() <= (c[rest] > p[rest]).mean():
                    continue
                if (rs[5][gr] < rs[5][k]).sum() + 1 <= np.ceil(
                    0.1 * (1 + np.sum(rs[5][gr] < 32767))
                ):
                    leader = k
                    break
            pool = {
                "G": first(gpool),
                "F": first(focus),
                "D10": first(both),
                "J": leader,
                "ALL": first(broad),
            }
            for num, key in [(1, "EARLY"), (2, "MID"), (3, "LATE"), (4, "DIV"), (5, "FADE")]:
                pool[key] = first([k for k in broad if stage[k] == num])
            # Include all three WF03 candidates and the top of each stage for audit.
            selected = sorted(
                set(x for x in pool.values() if x is not None) | set(focus + broad[:3])
            )
            rows = {}
            outside = {}
            for k in selected:
                sym = m.codes[k]
                g = int(group[k])
                start = i - age[k] + 1 if active[k] else last_outside.get(k, i)
                if not active[k]:
                    outside[k] = start
                stockwave = sym + "@" + m.cal[start]
                wave = (
                    m.info["itags"][g] + "@" + m.cal[sector_wave[g]]
                    if g in sector_wave
                    else stockwave
                )
                rows[k] = dict(
                    T=m.cal[i],
                    symbol=sym,
                    stage_asof=STAGES[stage[k]],
                    age=int(age[k]),
                    stockwave=stockwave,
                    wave_id=wave,
                    industry=m.info["itags"][g] if g >= 0 else "",
                    industry_date=m.info["itimes"][m.group_day[i]],
                    prev=float(c[k]),
                    rank5=int(rs[5][k]),
                    rank10=int(rs[10][k]),
                    rank20=int(rs[20][k]),
                    rankAmt=int(ra[k]),
                    amount_T=float(a[k]),
                    boards=int(self.boards[i, k]),
                    recovered=bool(live[k] and self.stage[i - 1, k] >= 4),
                )
            self.days[i] = dict(
                regime=phase,
                breadth=float(breadth),
                up=int(sealed.sum()),
                down=dn_count,
                pool=pool,
                rows=rows,
                focus=focus,
                broad=broad[:3],
                count=len(broad),
            )
            last_outside = outside
            active &= ~stop
