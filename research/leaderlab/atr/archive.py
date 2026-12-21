"""Read-only adapter for the original panels. Does not load old code, results or pickles."""

import json
from bisect import bisect_left, bisect_right

import numpy as np
import pandas as pd

from .bars import FIELDS, fast_mask

HISTORY_END = "2026-09-24"
TAIL_END = "2026-12-08"
DAYS = ("c", "o", "l", "h", "a", "v", "p", "st")


class Market:
    def __init__(self, root, live=True):
        CACHE = root / "wf3/cache"
        self.panel = root / "stage4/panel"
        self.info = json.loads((CACHE / "info.json").read_text(encoding="utf8"))
        self.cal = self.info["cal"][:]
        self.codes = self.info["codes"][:]
        self.nbase = len(self.codes)
        self.dbase = len(self.cal)
        assert self.cal[-1] == HISTORY_END
        self.latest_names = {}
        frames = []
        if live:
            files = sorted(
                f
                for f in (root / "stage4/live").glob("????????.parquet")
                if "20260924" < f.stem < "20261218"
            )
            files.append(root / "stage4/live/20261218_sina_close01.parquet")
            for f in files:
                frame = pd.read_parquet(f)
                assert frame.code.is_unique and frame.date.nunique() == 1
                self.cal.append(str(pd.to_datetime(frame.date.iloc[0]).date()))
                frames.append(frame)
            assert len(frames) == 55 and self.cal == sorted(set(self.cal))
            new = set().union(*(set(x.code) for x in frames)) - set(self.codes)
            self.codes.extend(sorted(new))
            self.latest_names = dict(zip(frames[-1].code, frames[-1].name, strict=False))
        self.ix = {code: k for k, code in enumerate(self.codes)}
        self.n = len(self.codes)
        self.last = bisect_right(self.cal, TAIL_END) - 1
        self.first = bisect_left(self.cal, "2023")
        self.test = bisect_left(self.cal, "2024")
        self.hist = self.dbase - 1
        self.shape = (len(self.cal), self.n)
        self.fast = np.array([s.startswith(("30", "68")) for s in self.codes])
        self.floors = np.array([200 if s.startswith("68") else 100 for s in self.codes])
        self.ind = np.pad(
            np.load(CACHE / "ind.npy"),
            ((0, 0), (0, self.n - self.nbase)),
            constant_values=-1,
        )
        self.group_day = [bisect_left(self.info["itimes"], d) - 1 for d in self.cal]
        for field in DAYS:
            old = np.load(CACHE / (field + ".npy"), mmap_mode="r")
            arr = np.zeros(self.shape, np.float64 if field != "st" else np.uint8)
            arr[: self.dbase, : self.nbase] = old
            for j, f in enumerate(frames, self.dbase):
                idx = f.code.map(self.ix).to_numpy(dtype=int)
                col = {"v": "vol", "a": "amt", "p": "pre"}.get(field, field)
                arr[j, idx] = (
                    f.name.str.contains("ST|退", case=False).to_numpy()
                    if field == "st"
                    else f[col].to_numpy()
                )
            setattr(self, field, arr)
        self.cached_tape = None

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

    def load_tape(self):
        PANEL = self.panel
        self.fields = dict(zip(FIELDS, range(len(FIELDS)), strict=False))
        self.base = np.load(PANEL / "tape.npy", mmap_mode="r")
        assert self.base.shape == (self.dbase, self.nbase, len(FIELDS))
        if self.last > self.hist:
            self.extra = np.load(PANEL / "tape_tail.npy", mmap_mode="r")
            assert self.extra.shape == (self.last - self.hist, self.n, len(FIELDS))
        self.cached_tape = None

    def day_tape(self, i):
        if self.cached_tape is not None and self.cached_tape[0] == i:
            return self.cached_tape[1]
        if i <= self.hist:
            day = self.base[i]
            if self.nbase < self.n:
                day = np.pad(day, ((0, self.n - self.nbase), (0, 0)), constant_values=np.nan)
        else:
            day = self.extra[i - self.dbase]
        self.cached_tape = (i, day)
        return day

    def fast_at(self, i):
        return self.fast


class Market9(Market):
    def __init__(self, dest):
        self.dest = dest
        self.info = info = json.loads((dest / "info.json").read_bytes())
        self.cal = info["cal"]
        self.codes = info["codes"]
        self.ix = {k: j for j, k in enumerate(self.codes)}
        self.n = self.nbase = len(self.codes)
        self.dbase = len(self.cal)
        self.last = self.hist = self.dbase - 1
        self.first = info["first"]
        self.test = self.first
        self.shape = (self.dbase, self.n)
        self.latest_names = {}
        self.fast = fast_mask(self.codes, "2020-08-24")
        self.fast_before = fast_mask(self.codes, "2020-08-21")
        self.floors = np.asarray([200 if s.startswith("68") else 100 for s in self.codes])
        self.group_day = [bisect_left(info["itimes"], d) - 1 for d in self.cal]
        assert min(self.group_day) >= 0
        for name in [
            "c",
            "p",
            "o",
            "a",
            "v",
            "h",
            "l",
            "st",
            "ind",
            "status",
            "ret15",
            "impulse",
            "excess",
            "market_mean",
        ]:
            setattr(self, name, np.load(dest / (name + ".npy"), mmap_mode="r"))
        self.load_tape()

    def fast_at(self, i):
        return self.fast if self.cal[i] >= "2020-08-24" else self.fast_before

    def limits(self, i):
        rate = np.where(self.fast_at(i), 20, np.where(self.st[i] != 0, 5, 10))
        p = self.p[i]
        return np.floor(p * (100 - rate) + 0.500001) / 100, np.floor(
            p * (100 + rate) + 0.500001
        ) / 100

    def load_tape(self):
        self.fields = {k: j for j, k in enumerate(FIELDS)}
        self.base = np.load(self.dest / "tape.npy", mmap_mode="r")
        assert self.base.shape == (*self.shape, 23)
        self.cached_tape = None


def load(root, period):
    if period == "cross":
        m = Market9(root / "stage8_round2/data_once")
        return m, m.cal.index("2021-07-01")
    if period != "main":
        raise ValueError(period)
    m = Market(root)
    m.load_tape()
    for name in ["ret15", "impulse", "excess"]:
        directory = "stage6/bars" if name == "ret15" else "stage6_factors/pulse"
        setattr(m, name, np.load(root / directory / (name + ".npy"), mmap_mode="r"))
    return m, m.first
