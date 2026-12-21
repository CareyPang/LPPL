"""Single-position A-share paper ledger. All balance changes use actual simulated fills.
The controller chooses entry rules. Open positions keep the rule with which they were opened.
"""

import math
from dataclasses import dataclass

from .market4 import STAGES, TRADE_STAGES
from .signals4 import finite

SEED_CAPITAL = 1_000_000.0


@dataclass(frozen=True)
class BacktestConfig:
    pool: str = "G"
    cooldown_days: int = 1
    forbid_same_wave_reentry: bool = True
    enable_regime_gate: bool = True
    enable_afternoon_window: bool = True
    enable_broken_board_3tier: bool = True
    use_pair: bool = False
    enable_add: bool = True
    enable_stop: bool = True
    ma_only: bool = False
    morning_mode: str = "normal"
    fixed_hold_days: int = 5
    strong_clv_min: float = 0.55
    div_clv_min: float = 0.25
    afternoon_vol_mult_min: float = 3.0
    afternoon_peer_follow_min: float = 0.60
    pyramid_min_profit: float = 0.08
    heavy_target_weight: float = 0.55
    trial_max_weight: float = 0.30
    max_single_risk_pct: float = 0.02
    risk_buffer: float = 0.004
    slippage_bps: float = 10.0
    commission_rate: float = 0.00025
    default_stop_pct: float = 0.06


@dataclass
class Slot:
    k: str
    enter: int
    rule: str
    cfg: BacktestConfig
    row: dict
    window: str
    qty: int
    locked: int
    basis: float
    average: float
    stop: float
    mark: float
    entry_equity: float
    risk: float
    recovered: float = 0.0
    added: bool = False
    reduced: bool = False
    first_event: str = ""
    first_tier: str = ""
    check: bool = False
    pending: str = ""
    pending_qty: int = 0
    floor: float = 0.0
    delays: int = 0


def cost(gross, date, cfg, sell):
    comm = max(5.0, gross * cfg.commission_rate)
    tax = gross * (0.001 if date < "2023-08-28" else 0.0005) if sell else 0.0
    transfer = 0.00002 if date and date < "2022-04-29" else 0.00001
    return comm + tax + gross * (transfer + cfg.slippage_bps / 10000)


def planned_size(m, k, equity, price, stop, cfg, cash, adding=0, date=""):
    per_share = max(price - stop + price * cfg.risk_buffer, price * 0.02)
    if adding:
        budget = min(cash, equity * cfg.heavy_target_weight - adding * price)
    else:
        budget = min(cash, equity * cfg.trial_max_weight)
    count = 100 * math.floor(budget / price / 100)
    if not adding:
        count = min(count, 100 * math.floor(equity * cfg.max_single_risk_pct / per_share / 100))
    while count >= m.floors[k]:
        gross = count * price
        # No sell tax on purchases. The transfer rate changed in April 2022.
        if gross + cost(gross, date, cfg, False) <= budget + 1.0e-6:
            return count, per_share * count
        count -= 100
    return 0, 0.0


class DragonStateMachineEngine:
    def __init__(self, signals, initial=SEED_CAPITAL):
        self.s = signals
        self.m = signals.m
        self.cash = initial
        self.initial = initial
        self.h = None
        self.block_until = -1
        self.waves = set()
        self.segments = set()
        self.trades = []
        self.fills = []
        self.days = []
        self.blocked = []

    def log(self, time, action, price, count, fee, why):
        h = self.h
        self.fills.append(
            dict(
                date=self.date,
                time=time,
                action=action,
                rule=h.rule,
                symbol=self.m.codes[h.k],
                shares=count,
                price=price,
                fee=fee,
                cash=self.cash,
                remaining=h.qty,
                locked=h.locked,
                reason=why,
                wave_id=h.row["wave_id"],
                stop=max(h.stop, h.floor),
            )
        )
        self.notes.append(time + " " + why)

    def note_block(self, time, reason, k):
        self.blocked.append(dict(date=self.date, time=time, symbol=self.m.codes[k], reason=reason))
        self.notes.append(time + " " + reason)

    def buy(self, k, row, cfg, rule, time, anchor, adding=False):
        px, reason = self.s.quote(self.i, k, time, True)
        if px is None:
            self.note_block(time, reason, k)
            return
        current = self.h.qty if adding else 0
        eq = self.cash + current * px
        if adding:
            stop = self.h.stop
        elif time == "14:40":
            stop = max(anchor * 0.97, px * (1 - cfg.default_stop_pct))
        else:
            stop = min(anchor, px * (1 - cfg.default_stop_pct))
        if px <= stop or stop <= 0:
            self.note_block(time, "执行价已穿防线", k)
            return
        qty, planned = planned_size(self.m, k, eq, px, stop, cfg, self.cash, current, self.date)
        if not qty:
            self.note_block(time, "额度不足", k)
            return
        fees = cost(qty * px, self.date, cfg, False)
        spent = qty * px + fees
        if adding:
            h = self.h
            average = (h.average * current + spent) / (current + qty)
            defense = max(stop, h.floor, average * 1.002)
            if px <= defense * 1.025:
                self.note_block(time, "推仓后防线过近", k)
                return
            h.average = average
            h.added = True
            h.basis += spent
            h.qty += qty
            h.locked += qty
            h.stop = defense
        else:
            assert not self.h and planned <= eq * cfg.max_single_risk_pct + 0.01
            self.h = Slot(
                k, self.i, rule, cfg, row, time, qty, qty, spent, spent / qty, stop, px, eq, planned
            )
            self.waves.add(row["wave_id"])
            self.segments.add(row["stockwave"])
        self.cash -= spent
        assert self.cash >= -0.001
        self.log(
            time, "ADD" if adding else "BUY", px, qty, fees, "浮盈加仓" if adding else "试错建仓"
        )

    def sell(self, time, reason, target=None):
        h = self.h
        target = h.qty if target is None else min(target, h.qty)
        qty = min(target, h.qty - h.locked)
        px, why = self.s.quote(self.i, h.k, time, False)
        if qty < h.qty:
            qty = qty // 100 * 100
            if qty < self.m.floors[h.k]:
                qty = 0
        if px is None:
            qty = 0
        if 0 < target - qty < self.m.floors[h.k] and target < h.qty and qty > 0:
            self.notes.append("余量不足最小申报，保留风控")
            target = qty
        if target > qty:
            h.delays += 1
            self.note_block(time, why if px is None else "当日锁仓或订单不足", h.k)
            h.pending = reason
            h.pending_qty = target - qty
        else:
            h.pending = ""
            h.pending_qty = 0
        if not qty:
            return
        assert 0 < qty <= h.qty - h.locked
        fees = cost(qty * px, self.date, h.cfg, True)
        proceeds = qty * px - fees
        self.cash += proceeds
        h.qty -= qty
        h.recovered += proceeds
        h.reduced = True
        self.log(time, "TRIM" if h.qty else "EXIT", px, qty, fees, reason)
        if h.qty:
            return
        pnl = h.recovered - h.basis
        self.trades.append(
            dict(
                rule=h.rule,
                symbol=self.m.codes[h.k],
                wave_id=h.row["wave_id"],
                stockwave=h.row["stockwave"],
                stage=h.row["stage_asof"],
                entry=self.m.cal[h.enter],
                entry_time=h.window,
                exit=self.date,
                exit_time=time,
                days=self.i - h.enter,
                exit_reason=reason,
                bought=h.basis,
                net_pnl=pnl,
                net_return=pnl / h.basis,
                account_return=pnl / h.entry_equity,
                planned_risk=h.risk,
                risk_overrun=pnl < -h.entry_equity * h.cfg.max_single_risk_pct,
                first_event=h.first_event,
                first_tier=h.first_tier,
                added=h.added,
                delays=h.delays,
            )
        )
        self.block_until = self.i + h.cfg.cooldown_days
        self.h = None

    def open_day(self):
        h = self.h
        h.locked = 0
        # A reference-price change is reflected only on the effective morning.
        p = self.m.p[self.i, h.k]
        if p > 0 and self.m.o[self.i, h.k] > 0 and abs(p - h.mark) > 0.0001:
            scale = h.mark / p
            value = h.qty * scale
            whole = math.floor(value + 1.0e-8)
            residual = (value - whole) * p
            self.cash += residual
            h.recovered += residual
            h.qty = whole
            h.average /= scale
            h.stop /= scale
            h.floor /= scale
            if h.pending:
                target = h.pending_qty * scale
                h.pending_qty = whole if target >= whole else int(target // 100) * 100
                if h.pending_qty < whole and h.pending_qty < self.m.floors[h.k]:
                    h.pending_qty = 0
                    h.pending = ""
                    self.notes.append("余量不足最小申报，转早盘风控")
            h.mark = p
            self.log("09:25", "ADJUST", p, whole, 0.0, "前收调整")
        if h.pending:
            self.sell("09:30", h.pending, h.pending_qty)

    def check_morning(self, phase):
        h = self.h
        cfg = h.cfg
        if h.pending and h.pending_qty >= h.qty:
            return
        am = self.s.am(self.i, h.k)
        if not finite(am["c2"]):
            self.notes.append("09:40 数据不足")
            return
        floor = max(h.stop, h.floor)
        broke = am["c2"] <= floor
        failed = h.check and (am["c2"] < am["vw2"] or am["low2"] < floor)
        if (cfg.enable_stop and broke) or failed:
            self.sell("09:45", "早盘防线失守" if broke else "分歧次日未修复")
            return
        if not finite(am["vw2"], am["low2"]):
            self.notes.append("09:40 均价或低点不足")
            return
        if h.check:
            h.check = False
            self.notes.append("09:40 次日复核通过")
        if (
            h.pending
            or not cfg.enable_add
            or h.added
            or h.reduced
            or (cfg.enable_regime_gate and phase == "退潮")
        ):
            return
        if not cfg.enable_broken_board_3tier and self.i - h.enter >= cfg.fixed_hold_days:
            return
        stage = STAGES[self.s.daily.stage[self.i - 1, h.k]]
        if (
            stage in TRADE_STAGES
            and am["c2"] >= h.average * (1 + cfg.pyramid_min_profit)
            and am["rising_low"]
            and am["c2"] >= am["vw2"]
        ):
            self.buy(h.k, h.row, cfg, h.rule, "09:45", floor, True)

    def close_control(self):
        h = self.h
        cfg = h.cfg
        late = self.s.late(self.i, h.k)
        self.clv = late["clv"] if math.isfinite(late["clv"]) else None
        if h.pending and h.pending_qty >= h.qty:
            return
        if not cfg.enable_broken_board_3tier:
            if self.i - h.enter >= cfg.fixed_hold_days:
                self.sell("14:50", "固定五日")
            return
        if late["event"] and not h.first_event and not cfg.ma_only:
            self.tier = self.s.tier(late, cfg.strong_clv_min, cfg.div_clv_min)
            h.first_tier = self.tier
            h.first_event = late["event"]
            self.notes.append("14:45 " + late["event"] + " · " + self.tier)
            if self.tier == "转弱":
                self.sell("14:50", "首次转弱")
                return
            if self.tier in ("强承接", "待确认"):
                h.floor = max(h.floor, late["lo"])
                if self.tier == "待确认":
                    h.check = True
                    qty = h.qty // 200 * 100
                    if qty >= self.m.floors[h.k]:
                        self.sell("14:50", "分歧减半", qty)
                    else:
                        self.notes.append("减半不足最小委托")
                return
        if late["below_ma"]:
            self.sell("14:50", "动态五日线失守")
