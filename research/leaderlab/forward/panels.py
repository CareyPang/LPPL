"""Point-in-time input adapters. No strategy files or caches are created here."""

import json
from bisect import bisect_left
from datetime import date

import numpy as np
import pandas as pd

from .closebars import sha
from .market4 import DAYS, Market


def _finish(m, day):
    if (
        len(m.cal) < 21
        or m.cal[-1] != day
        or m.cal != sorted(set(m.cal))
        or len(m.codes) != len(set(m.codes))
        or not m.codes
    ):
        raise ValueError("Invalid market grid or as-of cutoff")
    m.n = len(m.codes)
    m.ix = {k: i for i, k in enumerate(m.codes)}
    m.shape = (len(m.cal), m.n)
    m.last = len(m.cal) - 1
    m.fast = np.asarray([k.startswith(("30", "68")) for k in m.codes])
    times = m.info["itimes"]
    if not times or times != sorted(set(times)):
        raise ValueError("Industry snapshot dates must be unique, sorted and non-empty")
    m.group_day = [bisect_left(times, d) - 1 for d in m.cal]
    if min(m.group_day[20:]) < 0:
        raise ValueError("A published industry snapshot is required before day 21")
    return m


def table(path):
    return (
        pd.read_csv(path, dtype={"code": str, "date": str})
        if path.suffix == ".csv"
        else pd.read_parquet(path)
    )


def from_tables(daily, industries, day):
    """Long daily panel plus complete dated membership snapshots."""
    m = Market()
    day = date.fromisoformat(day).isoformat()
    df = table(daily)
    df = df.loc[df.date <= day].copy()
    if (
        df.empty
        or df.duplicated(["date", "code"]).any()
        or not df.code.str.fullmatch(r"(?:00|30|60|68)\d{4}").all()
    ):
        raise ValueError("Missing/bad ticker or duplicate symbol on a day")
    if not df.st.isin([0, 1]).all():
        raise ValueError("Missing ST status")
    for k in set(DAYS) - {"st"}:
        if not np.isfinite(df[k]).all() or not (df[k] > 0).all():
            raise ValueError(
                "Daily prices, amounts and volumes must be valid. Omit suspended rows."
            )
    if not ((df.l <= df[["o", "c"]].min(axis=1)) & (df.h >= df[["o", "c"]].max(axis=1))).all():
        raise ValueError("Invalid OHLC range")
    m.cal = sorted(df.date.unique().tolist())
    m.codes = sorted(df.code.unique().tolist())
    q = table(industries)
    q = q.loc[q.date < day].copy()
    if q.duplicated(["date", "code"]).any():
        raise ValueError("Duplicate industry assignment")
    m.info = dict(
        itimes=sorted(q.date.unique().tolist()), itags=sorted(q.industry.dropna().unique().tolist())
    )
    m.first = 0
    _finish(m, day)
    m.ind = np.full((len(m.info["itimes"]), m.n), -1, dtype=np.int32)
    q = q.loc[q.code.isin(m.codes) & q.industry.notna()]
    m.ind[pd.Index(m.info["itimes"]).get_indexer(q.date), q.code.map(m.ix).to_numpy(dtype=int)] = (
        pd.Index(m.info["itags"]).get_indexer(q.industry)
    )
    i = pd.Index(m.cal).get_indexer(df.date)
    j = df.code.map(m.ix).to_numpy(dtype=int)
    for key in DAYS:
        a = np.zeros(m.shape)
        a[i, j] = df[key].to_numpy()
        setattr(m, key, a)
    latest = df.loc[df.date == day]
    m.latest_names = dict(
        zip(
            latest.code,
            latest["name"].fillna("") if "name" in latest else latest.code,
            strict=False,
        )
    )
    m._source = "daily+industry"
    m._sources = {"daily": sha(daily), "industry": sha(industries)}
    return m


def from_archive(base, tails, day):
    """Read the frozen matrix format and ordered parquet extensions, without writing."""
    m = Market()
    m.info = json.loads((base / "info.json").read_bytes())
    m.cal = m.info["cal"][:]
    m.codes = m.info["codes"][:]
    m.first = bisect_left(m.cal, "2023")
    cutoff = date.fromisoformat(day).strftime("%Y%m%d")
    if day < m.cal[-1]:
        raise ValueError("Anchor predates the base archive. Use --daily with --industry instead.")
    dates = len(m.cal)
    n = len(m.codes)
    paths = {}
    for folder in tails:
        for f in folder.glob("????????.parquet"):
            if m.cal[-1].replace("-", "") < f.stem <= cutoff:
                if f.stem in paths and sha(f) != sha(paths[f.stem]):
                    raise ValueError("Conflicting daily archives " + f.stem)
                paths[f.stem] = f
    m._source = "matrix+parquet"
    m._sources = {p.name: sha(p) for p in paths.values()}
    frames = []
    m.latest_names = {}
    for stamp in sorted(paths):
        f = pd.read_parquet(paths[stamp])
        if not f.code.is_unique or not f.date.astype(str).eq(stamp).all() or len(f) <= 4900:
            raise ValueError("Incomplete close " + stamp)
        m.cal.append(date.fromisoformat(stamp).isoformat())
        frames.append(f)
    if frames:
        m.codes.extend(sorted(set.union(*(set(x.code) for x in frames)) - set(m.codes)))
        m.latest_names = dict(zip(frames[-1].code, frames[-1].name, strict=False))
    else:
        m.latest_names = {k: k for k in m.codes}
    _finish(m, day)
    m.ind = np.pad(np.load(base / "ind.npy"), ((0, 0), (0, m.n - n)), constant_values=-1)
    for key in DAYS:
        a = np.zeros(m.shape, dtype=np.float64 if key != "st" else np.uint8)
        a[:dates, :n] = np.load(base / (key + ".npy"), mmap_mode="r")
        for t, f in enumerate(frames, dates):
            col = {"v": "vol", "a": "amt", "p": "pre"}.get(key, key)
            a[t, f.code.map(m.ix).to_numpy(dtype=int)] = (
                f.name.str.contains("ST|退", case=False).to_numpy()
                if key == "st"
                else f[col].to_numpy()
            )
        setattr(m, key, a)
    return m
