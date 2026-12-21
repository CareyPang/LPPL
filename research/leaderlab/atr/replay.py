"""Separate P(T), the 09:40 signal, 09:45 execution, and the T+1 ledger."""

from types import SimpleNamespace

import numpy as np

from .engine import ARMS, BASE, Portfolio, audit, trigger
from .screen import CloseSignals, prepare
from .signals import Factory, Signals, atr, clean, snap_am


def morning(s, t, k, row):
    m = s.m
    i = t + 1
    am = s.am(i, k).copy()
    am["ma4"] = s.daily.ma4[t, k] * m.p[i, k] / m.c[t, k]
    keys = np.asarray(row["I"], dtype=int)
    ids = keys[(m.p[i, keys] > 0) & (m.st[i, keys] == 0)]
    floor = s.universe(i)[2]
    px = m.day_tape(i)[ids, 4]
    n = int(np.isfinite(px).sum())
    am["In"] = n
    am["Idown"] = int(np.sum(px <= floor[ids] + 0.0001)) if n >= 5 else None
    return clean(am)


def leadership(f, t, ids, am):
    fwd, rev = f.pulses(t, ids)
    diff = None
    if min(len(fwd), len(rev)) >= 3 and len(ids) >= 6:
        diff = float(np.mean([x[3] for x in fwd]) - np.mean([x[3] for x in rev]))
    peers = np.asarray(ids[1:], int)
    c1, c2 = am[0][peers, :2].T
    pre = f.m.p[t + 1, peers]
    ok = (pre > 0) & np.isfinite(c1) & np.isfinite(c2)
    response = None
    if ok.sum() >= 5 and np.isfinite(am[2]):
        response = bool(
            np.mean(c2[ok] > pre[ok]) >= np.mean(c1[ok] > pre[ok])
            or np.mean(c2[ok] / c1[ok] - 1) > am[2]
        )
    v1 = None if response is None or diff is None else bool(diff > 0 and response)
    return dict(lead=diff, forward=len(fwd), reverse=len(rev), response=response, v1=v1)


def decisions(m, start, s, days):
    pack = {}
    f = Factory(m)
    for t in range(start - 1, m.last):
        day = days[t]
        pool = day["pool"]["young"]
        if not pool:
            continue
        ae = snap_am(m, t + 1)
        for k, mode, ids, _top, _cross in f.lists(t, pool):
            if mode != "HYBRID15":
                continue
            row = day["rows"][k]
            a = morning(s, t, k, row)
            q = leadership(f, t, ids, ae)
            enough = bool(a["strict"] and a["gap"] >= -0.045 - 1e-10)
            base = trigger(a, BASE)
            pack[t, k] = dict(
                T=m.cal[t],
                E=m.cal[t + 1],
                symbol=m.codes[k],
                rank=pool.index(k) + 1,
                regime=day["regime"],
                peakday=row["peakday"],
                peak_dd=row["dd"],
                industry_date=row["industry_date"],
                peers=" ".join(m.codes[j] for j in ids[1:]),
                technical=enough,
                down=a["Idown"],
                base=base,
                low=a["low1"],
                atr=atr(m, t, k),
                **q,
            )
    return pack


def replay(m, start, arms=ARMS, tail=10):
    if not __debug__:
        raise RuntimeError("Ledger audit requires Python assertions")
    if not 21 <= m.first <= start <= m.last or tail < 0:
        raise ValueError("Review warm-up and start date")
    marks = CloseSignals(m, until=m.last - 1)
    days = prepare(m, marks, m.last - 1)
    s = Signals(m, marks)
    pack = decisions(m, start, s, days)
    feed = SimpleNamespace(m=m, daily=days, am=s.am, late=s.late, quote=s.quote, tier=s.tier)
    results = {}
    for arm in arms:
        if arm not in ARMS:
            raise ValueError(arm)
        b = Portfolio(feed, pack, arm)
        for i in range(start, m.last + 1):
            b.step(i, BASE, arm, i <= m.last - tail)
        audit(b)
        results[arm] = b
    return pack, results
