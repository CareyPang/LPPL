"""前瞻复核评分 v2：先建事件表，再分报警端和事件端计分。

旧口径（forward_log.review 的 v1）把 `main__y` 整列交给 flatnonzero：NaN（未知）也被当成顶，
连续的 1 被当成多个顶，复核期之前的事件也进了 A2 的分母。这里改成：
  事件 = `y == 1` 的连续段，位置取段末 + 1；段末贴着最后一个已知标签的（被成熟期截断）不算事件。
  报警端：只算成熟报警（报警日 + H ≤ 最后已知标签），命中 = 之后 H 日内有事件。无成熟报警时没有分母（NaN）。
          首报 = 报警且前 GAP 日每天都有扫描、都没有报警。前 GAP 日里有缺档的（包括复核起点截断的）
          无法判断是不是首报，计入 n_first_unknown，不进首报命中率和提前量。
  事件端：只算有完整预警机会的事件（事件前 H 日每天都有扫描），召回 = 这 H 日内有过报警。
          有这样的事件而没有报警时召回为 0。前 H 日里有任何缺档的事件计入 n_events_partial，不进分母
          （有缺档时只计命中、不计漏报会把召回抬高，所以两种都不计）。
相邻不足 HORIZON 日的两个顶会并成一个事件（标签本身分不开）。
"""
from __future__ import annotations

import numpy as np

from .precision_baseline import GAP, first_alarms

PENDING, SCORED = "pending", "scored"


def event_positions(y: np.ndarray) -> tuple[np.ndarray, int]:
    """返回（事件位置, 最后一个已知标签的位置）；全未知时后者为 -1。"""
    y = np.asarray(y, dtype=float)
    known = np.flatnonzero(np.isfinite(y))
    if len(known) == 0:
        return np.array([], dtype=int), -1
    known_end = int(known[-1])
    one = y == 1
    ends = np.flatnonzero(one & ~np.r_[one[1:], False])
    ends = ends[ends < known_end]
    return (ends + 1).astype(int), known_end


def score(alarm: np.ndarray, grid_pos: np.ndarray, events: np.ndarray, known_end: int, horizon: int) -> dict:
    """alarm / grid_pos：全部已封存记录（不只成熟的）在行情日历上的布尔与位置，按位置升序。"""
    alarm = np.asarray(alarm, dtype=bool)
    grid_pos = np.asarray(grid_pos, dtype=int)
    events = np.sort(np.asarray(events, dtype=int))
    out = dict(status=PENDING, n_scans=int(len(grid_pos)), n_alarm=int(alarm.sum()), n_alarm_mature=0, n_alarm_pending=0,
               alarm_hit=np.nan, n_first=0, n_first_unknown=0, first_hit=np.nan, lead_median=np.nan,
               n_events=0, n_events_partial=0, n_missing_scans=0, recall=np.nan)
    if len(grid_pos) == 0 or known_end < 0:
        return out
    lo = int(grid_pos.min())
    scanned = np.zeros(int(grid_pos.max()) + 2, dtype=int)
    scanned[grid_pos + 1] = 1
    scanned = np.cumsum(scanned)

    def _n_scans(a: np.ndarray, b: np.ndarray) -> np.ndarray:
        """[a, b) 内有扫描的天数。"""
        top = len(scanned) - 1
        return scanned[np.clip(b, 0, top)] - scanned[np.clip(a, 0, top)]

    mature = grid_pos + horizon <= known_end
    ap = grid_pos[alarm & mature]
    out["n_alarm_mature"] = int(len(ap))
    out["n_alarm_pending"] = int((alarm & ~mature).sum())

    def _lead(a: np.ndarray) -> np.ndarray:
        nxt = np.searchsorted(events, a, side="right")
        ok = nxt < len(events)
        lead = np.full(len(a), np.nan)
        if len(events):
            lead[ok] = events[nxt[ok]] - a[ok]
        return lead

    if len(ap):
        out["alarm_hit"] = float(np.mean(_lead(ap) <= horizon))
        cand = grid_pos[first_alarms(alarm & mature, grid_pos, GAP)]
        clean = _n_scans(cand - GAP, cand) == GAP
        first = cand[clean]
        out.update(n_first=int(len(first)), n_first_unknown=int((~clean).sum()))
        if len(first):
            lead = _lead(first)
            hit = lead <= horizon
            out.update(first_hit=float(hit.mean()), lead_median=float(np.median(lead[hit])) if hit.any() else np.nan)

    seen = events[(events > lo) & (events <= known_end)]
    missing = horizon - _n_scans(seen - horizon, seen)
    full = seen[missing == 0]
    out["n_missing_scans"] = int(missing[seen - horizon >= lo].sum())
    out["n_events"] = int(len(full))
    out["n_events_partial"] = int(len(seen) - len(full))
    if len(full):
        all_alarm = grid_pos[alarm]
        covered = [bool(((all_alarm >= e - horizon) & (all_alarm < e)).any()) for e in full]
        out["recall"] = float(np.mean(covered))
    if out["n_alarm_mature"] or out["n_events"]:
        out["status"] = SCORED
    return out


def null_scores(alarm: np.ndarray, grid_pos: np.ndarray, events: np.ndarray, known_end: int, horizon: int,
                rng: np.random.Generator, n_perm: int = 500) -> np.ndarray:
    """循环平移对照，和实测共用同一份扫描网格、事件表和成熟掩码。列：first_hit、recall。"""
    n = len(alarm)
    k0 = max(1, n // 4)
    if n < 8 or n - k0 <= k0:
        return np.empty((0, 2))
    out = np.empty((n_perm, 2))
    for b in range(n_perm):
        s = score(np.roll(alarm, int(rng.integers(k0, n - k0))), grid_pos, events, known_end, horizon)
        out[b] = s["first_hit"], s["recall"]
    return out
