"""Single slot. Uses opening, 09:40, 14:45, and close in that order."""

import math
from collections import Counter
from dataclasses import dataclass

from .decisions import morning
from .engine4 import BacktestConfig, DragonStateMachineEngine


def numbers(x):
    return {k: math.nan if v is None and k != "event" else v for k, v in x.items()}


@dataclass(frozen=True)
class Config(BacktestConfig):
    pool: str = "new"
    enable_add: bool = False
    max_single_risk_pct: float = 0.015
    morning_mode: str = "strict5"
    peers: str = "I"
    enable_afternoon_window: bool = False
    afternoon_vol_mult_min: float = 3.5
    wave: str = "new"
    take: int = 3
    exit_mode: str = "base"
    filter_ma: bool = False
    veto: bool = False


def trigger(a, cfg):
    s = cfg.peers
    if cfg.morning_mode == "legacy":
        return bool(a["strict"])
    if cfg.morning_mode == "broad":
        test = morning(numbers(a))
    else:
        test = a["strict"] and a["gap"] >= -0.045 - 1e-10 and a[s + "down"] == 0
        if cfg.morning_mode == "flat" and a.get("gap") == 0:
            z = numbers(a)
            test = (
                z["low1"] < z["prev"]
                and z["low2"] > z["low1"]
                and z["c1"] > max(z["prev"], z["vw1"]) + 0.0001
                and z["c2"] > max(z["prev"], z["vw2"]) + 0.0001
                and a[s + "down"] == 0
            )
    if cfg.filter_ma and test:
        test = a["ma4"] is not None and a["ma4"] > 0 and a["c2"] >= a["ma4"] - 1.0e-7
    return bool(test)


class Book(DragonStateMachineEngine):
    def __init__(self, s):
        super().__init__(s)
        self.lastout = {}
        self.reset = {}
        self.counts = Counter()
        self.vwloss = 0
        self.attempt = []

    def sell(self, time, reason, target=None):
        h = self.h
        super().sell(time, reason, target)
        if h and not self.h:
            self.lastout[h.row["g"]] = self.i
            self.trades[-1].update(
                track=h.row["alloc"],
                prev_stage=h.row["stage4"],
                rank_slot=h.row["rank_slot"],
                signal_day=h.row["T"],
                industry=h.row["industry"],
                signal_pool=h.cfg.pool,
                peer=h.cfg.peers,
            )
            self.vwloss = 0

    def manage_close(self):
        h = self.h
        mode = h.cfg.exit_mode
        kind = h.row["alloc"]
        if h.pending and h.pending_qty >= h.qty:
            return
        if mode == "five":
            if self.i - h.enter >= 5:
                self.sell("14:50", "固定五日")
            return
        if mode in ("dual", "r10", "board") and kind == "连板":
            late = self.s.late(self.i, h.k)
            if late["event"] == "断板":
                h.first_event = "断板"
                self.sell("14:50", "连板未封")
            elif late["below_ma"]:
                self.sell("14:50", "动态五日线失守")
            return
        if mode in ("dual", "r10", "capacity") and kind == "容量":
            # These two marks exist only AFTER 15:00. No same-day sale is possible.
            q = self.s.observation(self.i, h.k)
            self.vwloss = self.vwloss + 1 if q["under_vw"] else 0
            signal = self.vwloss >= 2 if mode == "r10" else q["lost_ma"]
            if signal:
                h.pending = "两日收于均价下" if mode == "r10" else "收盘失守五日线"
                h.pending_qty = h.qty
                self.notes.append("15:00 " + h.pending)
            return
        self.close_control()
