"""Local 5-minute bars only. All missing cross-sections block V1."""

import hashlib
import json

import numpy as np
import pandas as pd


def _bars(path, m, day, i):
    """Read an immutable NPZ or an end-labelled local CSV of unadjusted bars."""
    if path.is_file():
        with np.load(path, allow_pickle=False) as f:
            if str(f["day"]) != day or str(f["stamp"]) > m.cal[-1]:
                raise ValueError("五分钟截点错误")
            data = np.full((m.n, 48, 3), np.nan)
            data[[m.ix[k] for k in f["codes"].tolist()]] = f["bars"]
            return (
                path,
                data,
                str(f["stamp"]),
                json.loads(str(f["mode"])),
                str(f["evidence"]),
                json.loads(str(f["rejected"])),
            )
    path = path.with_suffix(".csv")
    df = pd.read_csv(path, dtype={"date": str, "code": str, "time": str})
    slots = {
        f"{x // 60:02d}:{x % 60:02d}": j
        for j, x in enumerate([*range(575, 691, 5), *range(785, 901, 5)])
    }
    if (
        not df.date.eq(day).all()
        or not df.time.isin(slots).all()
        or df.duplicated(["code", "time"]).any()
        or not df.code.isin(m.codes).all()
    ):
        raise ValueError("Bad 5m timestamp, code or duplicate")
    df = df.loc[(df.v > 0) & (df.l > 0) & (df.c > 0) & (df.h >= df.l)]
    data = np.full((m.n, 48, 3), np.nan)
    k = df.code.map(m.ix).to_numpy(dtype=int)
    data[k, df.time.map(slots).to_numpy(dtype=int)] = df[["h", "l", "c"]].to_numpy()
    data[m.a[i] <= 0] = np.nan
    bad = np.abs(data[:, -1, 2] - m.c[i]) > 0.005
    rejected = {m.codes[j]: [float(data[j, -1, 2]), float(m.c[i, j])] for j in np.flatnonzero(bad)}
    data[bad, -1, :] = np.nan
    return path, data, day, {"CSV": 1}, sha(path), rejected


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_panel(m, folder):
    days = m.cal[-10:]
    t = m.last
    paths = [folder / ("bars_" + d + ".npz") for d in days]
    cube = np.full((10, m.n, 48, 3), np.nan)
    sources = []
    for i, path in enumerate(paths):
        path, cube[i], stamp, mode, evidence, rejected = _bars(path, m, days[i], t - 9 + i)
        active = (m.p[t - 9 + i] > 0) & (m.a[t - 9 + i] > 0)
        missing_mask = (~np.isfinite(cube[i, :, :, 2])) & active[:, None]
        missing_by_code = {
            m.codes[k]: np.flatnonzero(missing_mask[k]).tolist()
            for k in np.flatnonzero(missing_mask.any(1))
        }
        if missing_mask.all(1).any():
            raise ValueError("缺整日分时 " + days[i])
        if (missing_mask.sum(0) >= active.sum()).any():
            raise ValueError("缺市场分时截面 " + days[i])
        terminals = {
            m.codes[j]: {
                "st": bool(m.st[t - 9 + i, j]),
                "reason": "源端末根缺失或无有效成交记录，原因未确认",
            }
            for j in np.flatnonzero(missing_mask[:, -1])
            if m.codes[j] not in rejected
        }
        sources.append(
            dict(
                day=days[i],
                sha256=sha(path),
                available=stamp,
                source=mode,
                raw_hash=evidence,
                quarantined=rejected,
                day_symbols=int(active.sum()),
                expected_bars=int(active.sum()) * 48,
                missing_terminal=terminals,
                missing_by_symbol_zero_based_slots=missing_by_code,
                missing_bars=int(
                    (~np.isfinite(cube[i, :, :, 2]) & (m.p[t - 9 + i] > 0)[:, None]).sum()
                ),
            )
        )
    return cube, sources


class Tail:
    """Map the ten-day local window onto the Stage 6 full-history time axis."""

    def __init__(self, arr):
        self.arr = arr

    def __getitem__(self, key):
        if key[0].stop - key[0].start != 10:
            raise IndexError("只支持冻结的十日窗口")
        return self.arr[(slice(None), *key[1:])]


def panel(m, cube):
    # Identical formulas to Stage 6 bars/bars6.py and pulse/build7.py.
    from .factors7 import Factory

    h, lows, c = [cube[:, :, :, i] for i in range(3)]
    p = m.p[-10:]
    allow = (m.st[-10:] == 0) & (p > 0)
    den = np.concatenate([p[:, :, None], c[:, :, :-1]], axis=2)
    use = allow[:, :, None] & np.isfinite(c) & np.isfinite(den) & (den > 0)
    ret = np.divide(c, den, out=np.full(c.shape, np.nan), where=use) - 1
    n = use.sum(axis=1)
    if (n == 0).any():
        raise ValueError("缺全市场五分钟截面")
    ret -= np.nansum(ret, axis=1)[:, None, :] / n[:, None, :]
    upper = np.floor(p * np.where(m.fast, 120, 110) + 0.500001) / 100
    pulse = use & (ret >= 0.015) & (c < upper[:, :, None] - 0.0001)
    h, lows, c = [a.reshape(10, m.n, 16, 3) for a in (h, lows, c)]
    high = h.max(3)
    low = lows.min(3)
    close = c[:, :, :, 2]
    den = np.concatenate([p[:, :, None], close[:, :, :-1]], axis=2)
    live = (
        np.isfinite(close)
        & np.isfinite(low)
        & np.isfinite(high)
        & (high > low + 1e-5)
        & np.isfinite(den)
        & (den > 0)
    )
    bars = np.divide(close, den, out=np.full(close.shape, np.nan), where=live) - 1
    f = Factory.__new__(Factory)
    f.m = m
    f.bars = Tail(np.clip(bars, -0.05, 0.05))
    f.imp = Tail(pulse)
    f.ex = Tail(ret)
    f.idx = np.asarray(m.codes)
    f.ok = (m.a > 0) & (m.p > 0) & (m.c > 0) & (m.st == 0) & (m.v > 0)
    f.amt = np.where(f.ok, m.a, 0.0)
    return f


def enrich(m, picks, folder):
    cube, sources = make_panel(m, folder)
    f = panel(m, cube)
    result = {}
    for k, mode, ids, top, cross in f.lists(m.last, picks):
        if mode != "HYBRID15":
            continue
        fw, rv = f.pulses(m.last, ids)
        lead = None
        if len(ids) >= 6 and len(fw) >= 3 and len(rv) >= 3:
            lead = float(np.mean([x[3] for x in fw]) - np.mean([x[3] for x in rv]))
        result[k] = dict(
            peers_b=[m.codes[j] for j in ids[1:]],
            v1_hist=lead,
            v1_events=dict(fwd=fw, rev=rv, cross=cross, top300=top),
            v1_status=("脉冲或同伴不足" if lead is None else "净领先" if lead > 0 else "未领先"),
        )
    return result, sources
