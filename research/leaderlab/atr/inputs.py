"""Unadjusted daily data and right-labelled 5-minute bars. No preselected candidates."""

from bisect import bisect_left

import numpy as np
import pandas as pd

from .bars import FIELDS, fast_mask, values

MARKS = [
    f"{minute // 60:02d}:{minute % 60:02d}" for minute in [*range(575, 691, 5), *range(785, 901, 5)]
]
OHLCVA = ["o", "h", "l", "c", "v", "a"]


def check(frame, fields):
    if frame.empty or not set(fields) <= set(frame):
        raise ValueError(f"Expected {fields}")
    if not frame.code.str.fullmatch(r"\d{6}").fillna(False).all():
        raise ValueError("code must be six digits")
    if not frame.date.str.fullmatch(r"\d{4}-\d\d-\d\d").fillna(False).all():
        raise ValueError("date must be YYYY-MM-DD")
    pd.to_datetime(frame.date, format="%Y-%m-%d", errors="raise")


class Panel:
    def __init__(self, daily, industry, start):
        check(daily, ["date", "code", "p", "st", *OHLCVA])
        check(industry, ["date", "code", "industry"])
        for frame in (daily, industry):
            if frame.duplicated(["date", "code"]).any():
                raise ValueError("duplicate daily key")
        self.cal = sorted(daily.date.unique())
        self.codes = sorted(daily.code.unique())
        self.n = len(self.codes)
        self.last = len(self.cal) - 1
        self.first = self.cal.index(start)
        if self.first < 21:
            raise ValueError("At least 21 warm-up days are required")
        self.ix = {s: k for k, s in enumerate(self.codes)}
        self.floors = np.array([200 if s.startswith("68") else 100 for s in self.codes])
        self.shape = (len(self.cal), self.n)
        self.fields = {name: j for j, name in enumerate(FIELDS)}
        itimes = sorted(industry.date.unique())
        tags = sorted(industry.industry.dropna().unique())
        self.info = {"itimes": itimes, "itags": tags}
        self.group_day = [bisect_left(itimes, d) - 1 for d in self.cal]
        if self.group_day[0] < 0:
            raise ValueError("Provide a snapshot before the first warm-up day")
        mapping = {tag: j for j, tag in enumerate(tags)}
        self.ind = (
            industry.assign(g=industry.industry.map(mapping))
            .pivot(index="date", columns="code", values="g")
            .reindex(index=itimes, columns=self.codes)
            .fillna(-1)
            .to_numpy(dtype=int)
        )
        if not daily.st.isin([0, 1]).all():
            raise ValueError("st must be available at the open (0,1)")
        for name in OHLCVA + ["p", "st"]:
            frame = daily.pivot(index="date", columns="code", values=name).reindex(
                index=self.cal, columns=self.codes
            )
            v = frame.fillna(-1 if name == "st" else 0).to_numpy(dtype=float)
            if not np.isfinite(v).all() or (name != "st" and (v < 0).any()):
                raise ValueError(name)
            setattr(self, name, v)
        self.tape = np.full((*self.shape, len(FIELDS)), np.nan)
        self.ret15 = np.full((*self.shape, 16), np.nan)
        self.excess = np.full((*self.shape, 48), np.nan)
        self.impulse = np.zeros((*self.shape, 48), bool)

    def group(self, i):
        return self.ind[self.group_day[i]]

    def fast_at(self, i):
        return fast_mask(self.codes, self.cal[i])

    def day_tape(self, i):
        return self.tape[i]

    def limits(self, i):
        main = np.where((self.st[i] != 0) & (self.cal[i] < "2026-07-06"), 5, 10)
        rate = np.where(self.fast_at(i), 20, main)
        return tuple(np.floor(self.p[i] * (100 + sign * rate) + 0.500001) / 100 for sign in (-1, 1))

    def add(self, i, frame):
        check(frame, ["date", "time", "code", *OHLCVA])
        if frame.duplicated(["code", "time"]).any() or not frame.date.eq(self.cal[i]).all():
            raise ValueError("Wrong day or duplicate bar")
        ids = frame.code.map(self.ix)
        slots = frame.time.map({mark: j for j, mark in enumerate(MARKS)})
        if ids.isna().any() or slots.isna().any():
            raise ValueError("Unknown code or time")
        raw = np.full((self.n, 48, 6), np.nan)
        raw[ids.to_numpy(), slots.to_numpy()] = frame[OHLCVA].to_numpy(dtype=float)
        tape, ret, ex, open_mask, malformed = values(raw, self.p[i], self.st[i], self.fast_at(i))
        if malformed:
            raise ValueError(f"Malformed bars on {self.cal[i]}")
        if not np.isfinite(ex).any(axis=0).all():
            raise ValueError(f"Empty market time slot {self.cal[i]}")
        ex -= np.nanmean(ex, axis=0)
        self.tape[i] = tape
        self.ret15[i] = ret
        self.excess[i] = ex
        self.impulse[i] = open_mask & (ex >= 0.015)


def read(root, start):
    def csv(name):
        return pd.read_csv(root / name, dtype={"code": str})

    m = Panel(csv("daily.csv"), csv("industries.csv"), start)
    for i in range(m.first, m.last + 1):
        m.add(i, csv("bars/" + m.cal[i] + ".csv"))
    return m, m.first


def demo_frames():
    """Invented price paths with a positive lead, a pullback and a later failed MA test."""
    dates = pd.bdate_range("2025-01-01", periods=48).strftime("%Y-%m-%d")
    codes = [f"{k + 1:06d}" for k in range(22)]
    industry = pd.DataFrame(
        {"code": codes, "date": "2024-12-31", "industry": ["synthetic"] * 21 + ["control"]}
    )
    daily = []
    bars = {}
    previous = np.full(len(codes), 10.0)
    for i, date in enumerate(dates):
        session = []
        for k, code in enumerate(codes):
            p = previous[k]
            c = 10 + 0.01 * i
            if k == 0:
                c = (
                    10 + 0.4 * max(0, i - 20)
                    if i <= 30
                    else {31: 13.2, 32: 14.4, 33: 14.5, 34: 13.3}.get(i, 13.3)
                )
            o = 13.1 if not k and i == 32 else p
            px = np.full(48, p)
            if 22 <= i <= 31:
                if not k:
                    px[0] = p * 1.03
                if k:
                    px[1:3] = p * 1.01
                if k == 1:
                    px[10] = p * 1.03
            if not k and i == 32:
                px[:4] = [13.5, 13.65, 13.66, 13.7]
            px[4:] = np.linspace(px[3], c, 44) if i >= 32 else px[4:]
            px[-1] = c
            op = np.r_[o, px[:-1]]
            hi = np.maximum(op, px) + 0.01
            lo = np.minimum(op, px) - 0.01
            vol = (14000 if i == 31 else 20000) if not k else 500
            amt = (op + px) / 2 * vol
            daily.append([date, code, p, o, max(hi), min(lo), c, 48 * vol, sum(amt), 0])
            previous[k] = c
            if i >= 22:
                session.extend(
                    (date, code, mark, op[j], hi[j], lo[j], px[j], vol, amt[j])
                    for j, mark in enumerate(MARKS)
                )
        if session:
            bars[date] = pd.DataFrame(session, columns=["date", "code", "time", *OHLCVA])
    return pd.DataFrame(daily, columns="date code p o h l c v a st".split()), industry, bars


def demo():
    daily, industry, bars = demo_frames()
    m = Panel(daily, industry, min(bars))
    for date, frame in bars.items():
        m.add(m.cal.index(date), frame)
    return m, m.first
