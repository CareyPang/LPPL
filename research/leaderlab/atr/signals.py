"""AM confirmation only uses the first two closed bars. Fill quotes never enter V1."""

import math
from collections import defaultdict

import numpy as np

from .decisions import classify

MODES = ["IND15", "HYBRID15"]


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


def finite(*values):
    return all(math.isfinite(x) for x in values)


class Signals:
    def __init__(self, m, daily):
        self.m, self.daily = m, daily
        self.field = m.fields

    def universe(self, i):
        m = self.m
        t = i - 1
        g = m.group(t)
        mask = (m.a[t] > 0) & (m.c[t] > 0) & (m.st[t] == 0) & (m.p[i] > 0) & (m.st[i] == 0)
        dn, up = m.limits(i)
        return g, mask, dn, up

    def peers(self, i, k):
        groups, mask, dn, up = self.universe(i)
        group = groups[k]
        ids = np.flatnonzero(mask & (groups == group) & (group >= 0))
        return ids[ids != k], dn, up

    def am(self, i, k):
        m = self.m
        matrix = m.day_tape(i)
        peers, dn, _ = self.peers(i, k)
        o, low1, low2, c1, c2, vw1, vw2, amt2 = matrix[k, :8]
        prev = m.c[i - 1, k]
        peer_px = matrix[peers, self.field["c2"]]
        count = int(np.isfinite(peer_px).sum())
        down = int(np.sum(peer_px <= dn[peers] + 1.0e-4))
        complete = finite(o, low1, low2, c1, c2, vw1, vw2, amt2) and prev > 0
        return dict(
            prev=prev,
            open=o,
            low1=low1,
            low2=low2,
            c1=c1,
            c2=c2,
            vw1=vw1,
            vw2=vw2,
            gap=o / prev - 1 if prev else np.nan,
            rising_low=low2 > low1,
            down_am=down,
            n_am=count,
            am_ok=complete and count >= 10,
            strict=complete
            and o < prev
            and low1 < prev
            and low2 > low1
            and c1 > max(prev, vw1) + 1.0e-4
            and c2 > max(prev, vw2) + 1.0e-4,
        )

    def quote(self, i, k, time, buy):
        m = self.m
        if m.st[i, k] < 0:
            return None, "缺失风险警示状态"
        px = (
            m.o[i, k]
            if time == "09:30"
            else m.day_tape(i)[k, self.field["fill" + time.replace(":", "")]]
        )
        if not finite(px) or px <= 0 or m.p[i, k] <= 0:
            return None, "停牌或缺报价"
        if time == "09:30":
            early = m.day_tape(i)[k, 0]
            if not finite(early) or abs(early - px) > 0.010001:
                return None, "开盘时点未核"
        floor, ceiling = self.universe(i)[2:]
        if px <= floor[k] + 0.0001:
            return None, "跌停"
        if px > ceiling[k] + 0.005:
            return None, "价格超界"
        if buy:
            if px >= ceiling[k] - 0.0001:
                return None, "涨停"
            if m.st[i, k]:
                return None, "风险警示"
            if abs(m.c[i - 1, k] - m.p[i, k]) > 0.001:
                return None, "前收变化"
            if time != "09:30":
                observed = m.day_tape(i)[k, 0]
                if not finite(observed) or abs(observed - m.o[i, k]) > 0.01:
                    return None, "开盘不符"
        return round(float(px), 2), "成交"

    def late(self, i, k):
        """Snapshot available at 14:45. Uses prior four closes rebased at the reference change."""
        m = self.m
        p = m.p[i, k]
        t = i - 1
        matrix = m.day_tape(i)
        px, hi, lo, vw, amt = matrix[k, 15:20]
        peers, dn, up = self.peers(i, k)
        prev_board = int(self.daily.boards[t, k])
        trend = bool(self.daily.age[t, k] > 0 and self.daily.high20[t, k])
        ma4 = self.daily.ma4[t, k]
        ma = (4 * ma4 * p / m.c[t, k] + px) / 5 if ma4 > 0 and m.c[t, k] > 0 and p > 0 else np.nan
        clv = (px - lo) / (hi - lo) if finite(px, hi, lo) and hi > lo else np.nan
        ret = px / p - 1 if p > 0 else np.nan
        diff = px / vw - 1 if vw > 0 else np.nan
        ratio = amt * 48 / 45 / m.a[t, k] if m.a[t, k] > 0 else np.nan
        peer_px = matrix[peers, 15]
        peer_amt = matrix[peers, 19]
        paired = np.isfinite(peer_px) & np.isfinite(peer_amt)
        n = int(paired.sum())
        down = int(np.sum(peer_px <= dn[peers] + 0.0001))
        challenge = (
            paired
            & (m.a[t, peers] < m.a[t, k])
            & (peer_amt > amt)
            & (peer_px / m.p[i, peers] > 1 + ret + 1.0e-10)
        )
        over = bool(ret < 0 and challenge.any())
        event = None
        if p > 0 and finite(px):
            if prev_board and px < up[k] - 0.0001:
                event = "断板"
            elif trend and px < p:
                event = "趋势首阴"
        return dict(
            event=event,
            clv=clv,
            ret=ret,
            diff=diff,
            ratio=ratio,
            below_ma=px < ma,
            rival=over,
            limit_downs=down,
            n_late=n,
            px=px,
            lo=lo,
            hi=hi,
            vw=vw,
            ma=ma,
            prior_boards=prev_board,
            complete=finite(clv, ret, diff, ratio, ma) and n >= 10,
        )

    @staticmethod
    def tier(late, strong_clv=0.55, weak_clv=0.25):
        if late["event"] is None:
            return "无事件"
        # A known sufficient exit test still holds when a flat limit-down bar
        # leaves CLV undefined, or one of the other observation fields is absent.
        if (
            late["ret"] <= -0.05 + 1.0e-10
            or late["below_ma"]
            or late["limit_downs"] >= 3
            or late["clv"] < weak_clv
            or late["rival"]
            or (late["ratio"] >= 2.2 and late["diff"] < 0)
        ):
            return "转弱"
        if not late["complete"]:
            return "缺资料"
        return classify(
            *(
                late[x]
                for x in (
                    "clv",
                    "ret",
                    "diff",
                    "ratio",
                    "below_ma",
                    "rival",
                    "limit_downs",
                )
            ),
            strong_clv=strong_clv,
            weak_clv=weak_clv,
        )


def correlations(a):
    finite = np.isfinite(a)
    x = np.where(finite, a, 0.0)
    x -= finite * x.sum(0) / finite.sum(0).clip(1)
    m = finite.astype(float)
    n = m @ m.T
    s = x @ m.T
    v = (x * x) @ m.T - s * s / n.clip(1)
    den = np.sqrt(v.clip(0) * v.T.clip(0))
    rho = np.where(
        (n >= 60) & (den > 1.0e-13),
        (x @ x.T - s * s.T / n.clip(1)) / den.clip(1.0e-13) * n / (n + 30),
        -1.0,
    )
    np.fill_diagonal(rho, -1.0)
    return rho


def snap_am(m, i):
    a = m.day_tape(i)[:, :8]
    ok = (m.p[i] > 0) & (m.st[i] == 0)
    am = np.where(ok[:, None], a[:, [3, 4, 7]], np.nan)
    total = np.nansum(am[:, 2])
    valid = np.sum(np.isfinite(am[:, 2]))
    returns = am[:, 1] / am[:, 0] - 1
    market = np.nanmean(returns) if np.isfinite(returns).any() else np.nan
    return am, total, market, valid


class Factory:
    def __init__(self, m):
        self.m = m
        self.idx = np.asarray(m.codes)
        self.ok = (m.a > 0) & (m.p > 0) & (m.c > 0) & (m.st == 0) & (m.v > 0)
        self.amt = np.where(self.ok, m.a, 0.0)

        self.bars = m.ret15
        self.imp = m.impulse
        self.ex = m.excess

    def lists(self, t, targets):
        m = self.m
        g = m.group(t)
        amount = self.amt[t - 4 : t + 1].sum(0)
        ids = np.flatnonzero(self.ok[t])
        ids = ids[np.lexsort((self.idx[ids], -amount[ids]))]
        hot = ids[:300]
        allp = defaultdict(list)
        for j in ids:
            if g[j] >= 0 and len(allp[g[j]]) < 16:
                allp[g[j]].append(int(j))
        full = t >= m.first + 9
        rho = None
        if full:
            x = self.bars[t - 9 : t + 1, hot].transpose(1, 0, 2).reshape(len(hot), 160)
            rho = correlations(x)
        for k in targets:
            ind = [j for j in allp[g[k]] if j != k][:15]
            extra = []
            if full and k in hot and g[k] >= 0:
                u = np.where(hot == k)[0][0]
                pos = np.flatnonzero((rho[u] >= 0.30) & (g[hot] != g[k]) & (g[hot] >= 0))
                pos = pos[np.lexsort((self.idx[hot[pos]], -rho[u, pos]))]
                extra = hot[pos[:7]].tolist()
            hybrid = (ind[:8] + extra + ind[8:])[:15]
            for mode, peers in zip(MODES, [ind, hybrid], strict=False):
                assert k not in peers and len(set(peers)) == len(peers) <= 15
                yield (
                    k,
                    mode,
                    [k] + peers,
                    bool(k in hot),
                    len(extra) if mode == "HYBRID15" else 0,
                )

    def pulses(self, t, ids):
        if t < self.m.first + 9:
            return [], []
        x = self.ex[t - 9 : t + 1, ids, :]
        hits = self.imp[t - 9 : t + 1, ids, :46]
        y = x[:, :, 1:47] + x[:, :, 2:48]
        events = []
        for d, j, bar in zip(*np.nonzero(hits), strict=False):
            if j == 0:
                mask = np.isfinite(y[d, 1:, bar])
                if mask.sum() < 5:
                    continue
                val = y[d, 1:, bar][mask].mean()
                n = int(mask.sum())
            else:
                val = y[d, 0, bar]
                n = 1
                if not np.isfinite(val):
                    continue
            events.append([int(d), int(j), int(bar), float(val), n])
        return [a for a in events if a[1] == 0], [a for a in events if a[1] != 0]


def atr(m, t, k):
    s = slice(t - 9, t + 1)
    h, low, p, c = [x[s, k] for x in [m.h, m.l, m.p, m.c]]
    if not (np.all(h >= low) and np.all(low > 0) and np.all(c > 0) and np.all(p > 0)):
        return None
    tr = np.maximum(h, p) - np.minimum(low, p)
    return float((tr * np.r_[np.cumprod((p[1:] / c[:-1])[::-1])[::-1], 1.0]).mean())
