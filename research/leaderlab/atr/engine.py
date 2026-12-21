"""Stage 4 transaction engine, Stage 5 book and Stage 9/11 portfolio. Frozen arms only."""

import math
from collections import Counter, defaultdict
from dataclasses import dataclass, replace

import numpy as np

from .decisions import morning
from .signals import finite


def numbers(x):
    return {k: math.nan if v is None and k != "event" else v for k, v in x.items()}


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
    k: int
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
                k,
                self.i,
                rule,
                cfg,
                row,
                time,
                qty,
                qty,
                spent,
                spent / qty,
                stop,
                px,
                eq,
                planned,
            )
            self.waves.add(row["wave_id"])
            self.segments.add(row["stockwave"])
        self.cash -= spent
        assert self.cash >= -0.001
        self.log(
            time,
            "ADD" if adding else "BUY",
            px,
            qty,
            fees,
            "浮盈加仓" if adding else "试错建仓",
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

    def locked(self, row, cfg):
        if row["stockwave"] in self.segments:
            return True
        g = row["g"]
        if g < 0 or g not in self.lastout:
            return False
        last = self.lastout[g]
        return self.i - last < 15 and self.reset.get(g, -1) <= last

    def manage_close(self):
        h = self.h
        if h.pending and h.pending_qty >= h.qty:
            return
        self.close_control()

    def step(self, i, cfg, rule, allow=True):
        self.i = i
        self.date = self.m.cal[i]
        self.notes = []
        self.tier = "无事件"
        self.clv = None
        m = self.m
        day = self.s.daily[i - 1]
        for g in day["unlocks"]:
            self.reset[g] = i - 1
        old = self.h is not None
        count = len(self.fills)
        if old:
            self.open_day()
            status = "已有持仓"
            if self.h:
                self.check_morning(day["regime"])
        elif i <= self.block_until:
            status = "完整冷却日"
        elif not allow:
            status = "样本末端"
        elif cfg is None:
            status = "未通过季初门槛"
        else:
            status = self.pick(cfg, rule, day)
        if self.h:
            self.manage_close()
        h = self.h
        if h and m.c[i, h.k] > 0:
            h.mark = m.c[i, h.k]
        mv = h.qty * h.mark if h else 0.0
        eq = self.cash + mv
        self.days.append(
            dict(
                date=self.date,
                T=m.cal[i - 1],
                rule=rule,
                selection=status,
                market_regime=day["regime"],
                account_state="S1" if h else ("S3" if i < self.block_until else "S0"),
                holding_symbol=m.codes[h.k] if h else None,
                holding_rule=h.rule if h else None,
                mark=h.mark if h else None,
                position_weight=mv / eq,
                cash=self.cash,
                total_equity=eq,
                shares=h.qty if h else 0,
                locked_shares=h.locked if h else 0,
                full_empty=not old and count == len(self.fills),
                pending_shares=h.pending_qty if h else 0,
                notes=" | ".join(self.notes) or status,
            )
        )


BASE = Config(pool="young", filter_ma=True, exit_mode="base")
ARMS = ("A0", "B0", "A_ATR", "B_ATR")


class Portfolio(Book):
    def __init__(self, feed, pack, arm):
        super().__init__(feed)
        self.arm = arm
        self.legacy = pack
        self.examine = []
        self.selection = []

    def pick(self, cfg, rule, day):
        if day["regime"] == "退潮":
            return "退潮禁入"
        arm = self.arm
        t = self.i - 1
        shortlist = []
        if arm not in ARMS:
            raise ValueError(arm)
        for k in day["pool"]["young"][:3]:
            q = self.legacy[t, k]
            yes = bool(q["base"] and (not arm.startswith("B") or q["v1"] is True))
            shortlist.append((k, day["rows"][k], yes, q["low"], q["atr"], None))
        if not shortlist:
            return "无候选"
        for idx, (k, r, ok, low, atr10, K) in enumerate(shortlist, 1):
            if not ok or self.locked(r, cfg):
                continue
            if arm not in ("A0", "B0") and not (atr10 and atr10 > 0):
                continue
            row = dict(
                r,
                rank_slot=idx,
                wave_id=r["industry"] + "@" + r["T"] if r["g"] >= 0 else r["stockwave"],
            )
            assert row["T"] == self.m.cal[t] < self.date
            px = self.s.quote(self.i, k, "09:45", True)[0]
            if arm not in ("A0", "B0") and px:
                cfg = replace(cfg, default_stop_pct=0.8 * atr10 / px, risk_buffer=0.015)
            self.buy(k, row, cfg, rule, "09:45", low, False)
            self.attempt.append(
                dict(
                    T=row["T"],
                    E=self.date,
                    symbol=row["symbol"],
                    mode=r["stage_asof"],
                    K=K,
                    rank=idx,
                    filled=bool(self.h),
                    atr=atr10,
                    low1=low,
                )
            )
            return "成交" if self.h else "尝试未成"
        return "未触发"

    def manage_close(self):
        h = self.h
        if not (h.pending and h.pending_qty >= h.qty):
            q = self.s.late(self.i, h.k)
            self.examine.append(
                dict(
                    entry=self.m.cal[h.enter],
                    date=self.date,
                    symbol=self.m.codes[h.k],
                    held=h.qty,
                    can_sell=h.qty - h.locked,
                    event=q["event"],
                    tier=self.s.tier(q, h.cfg.strong_clv_min, h.cfg.div_clv_min)
                    if q["event"]
                    else "",
                    close1445=q["px"],
                    below=q["below_ma"],
                )
            )
        return super().manage_close()


def audit(b):
    cash = b.initial
    qty = 0
    opened = None
    mark = 0.0
    fills = defaultdict(list)
    for u in b.fills:
        fills[u["date"]].append(u)
    m = b.m
    for d in b.days:
        for u in fills[d["date"]]:
            a = u["action"]
            px = u["price"]
            n = u["shares"]
            date = u["date"]
            i = m.cal.index(date)
            k = m.ix[u["symbol"]]
            assert a != "ADD" and m.c[i, k] > 0 and m.v[i, k] > 0 and m.a[i, k] > 0
            if a == "ADJUST":
                raw = qty * mark / m.p[i, k]
                qty = int(np.floor(raw + 1e-8))
                cash += (raw - qty) * px
            else:
                buy = a == "BUY"
                assert px == b.s.quote(i, k, u["time"], buy)[0]
                fee = cost(n * px, date, BASE, not buy)
                assert abs(fee - u["fee"]) < 1e-5
                if buy:
                    assert (
                        not qty
                        and n * px + fee <= cash * 0.30 + 0.01
                        and (px - u["stop"] + px * (0.004 if b.arm in ("A0", "B0") else 0.015)) * n
                        <= cash * 0.015 + 0.01
                    )
                    opened = date
                else:
                    assert opened < date and qty >= n
                qty += n if buy else -n
                cash += (-n * px if buy else n * px) - fee
            assert abs(u["cash"] - cash) < 0.001 and u["remaining"] == qty
        mark = d["mark"] or 0
        assert (
            qty == d["shares"]
            and abs(d["total_equity"] - cash - qty * mark) < 0.001
            and abs(cash - d["cash"]) < 0.001
        )
    if not qty:
        assert abs(sum(r["net_pnl"] for r in b.trades) - cash + b.initial) < 0.001


def metrics(b):
    nav = np.array([b.initial] + [d["total_equity"] for d in b.days])
    pnl = np.array([r["net_pnl"] for r in b.trades])
    n = len(pnl)
    w = int(sum(pnl > 0))
    loss = -sum(pnl[pnl < 0])
    dd = nav / np.maximum.accumulate(nav) - 1
    return dict(
        start=b.days[0]["date"],
        end=b.days[-1]["date"],
        sessions=len(b.days),
        trades=n,
        wins=w,
        win=w / n if n else None,
        total=nav[-1] / b.initial - 1,
        mdd=dd.min(),
        pf=sum(pnl[pnl > 0]) / loss if loss else None,
        net=pnl.sum(),
        fees=sum(f["fee"] for f in b.fills),
        open_end=int(bool(b.h)),
        attempts=len(b.attempt),
        blocked=len(b.blocked),
        risk_over=sum(r["risk_overrun"] for r in b.trades),
        best_trade=pnl.max() if n else None,
        ex_best=(pnl.sum() - pnl.max()) / b.initial if n else None,
        empty=np.mean([d["full_empty"] for d in b.days]),
        audited_fills=len(b.fills),
        audit="PASS",
    )
