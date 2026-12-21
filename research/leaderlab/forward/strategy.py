"""Frozen strategy adapter. The two books call the archived engine for size, exits and T+1."""

import copy
import json
import math
from dataclasses import asdict
from decimal import ROUND_CEILING
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from .engine4 import SEED_CAPITAL, Slot
from .engine5 import Book, Config, trigger
from .signals4 import Signals

CFG = Config(**json.loads(Path(__file__).with_name("config.json").read_bytes()))
assert not CFG.enable_add and CFG.take == 3 and CFG.morning_mode == "strict5" and CFG.filter_ma


def ok(*values):
    return all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0 for x in values)


def threshold(r):
    c, m = r["prev"], r["ma4"]
    if not ok(c, m):
        return dict(p_trig=None, g_min=None, min_tick=None, reach="缺收盘")
    ma = D(str(round(m, 9)))
    prev = D(str(round(c, 2)))
    level = max(prev, ma)
    tick = max(prev + D(".01"), ma.quantize(D(".01"), rounding=ROUND_CEILING))
    up = r.get("limit_up")
    if not ok(up):
        reach = "待核上限"
    elif tick > D(str(up)):
        reach = "预计不可达"
    elif tick == D(str(up)):
        reach = "需触板"
    elif level / prev - 1 >= D(".095") and up / c < 1.15:
        reach = "临近涨停"
    else:
        reach = "预计可达"
    return dict(
        p_trig=float(level), g_min=float(level / prev - 1), min_tick=float(tick), reach=reach
    )


def evidence(r, rows, market5):
    k = r["symbol"]
    q = rows.get(k, {})

    def valid(key):
        p = rows.get(key, {})
        return p.get("st") in (False,) and ok(p.get("prev"), p.get("c2"))

    ind = [rows[j] for j in r["peers_a"] if j != k and valid(j) and ok(rows[j].get("down"))]
    hy = [rows[j] for j in r["peers_b"] if j != k and valid(j) and ok(rows[j].get("c1"))]
    n = len(ind)
    nd = sum(x["c2"] <= x["down"] + 0.0001 for x in ind) if n >= 5 else None
    up1 = up2 = ret = response = None
    if len(hy) >= 5:
        up1 = sum(x["c1"] > x["prev"] for x in hy) / len(hy)
        up2 = sum(x["c2"] > x["prev"] for x in hy) / len(hy)
        ret = float(np.mean([x["c2"] / x["c1"] - 1 for x in hy]))
        if up2 >= up1:
            response = True  # these non-ST peers prove the market mean exists
        elif market5 is not None and math.isfinite(market5):
            response = bool(ret > market5)
    v = r["v1_hist"]
    v1 = (v > 0 and response) if v is not None else None
    out = dict(
        code=k,
        peer_n=n,
        peer_down=nd,
        hybrid_n=len(hy),
        red935=up1,
        red940=up2,
        peer5=ret,
        market5=market5,
        response=response,
        v1=v1,
        a=None,
        b=None,
        steps=[None] * 4,
    )
    if not ok(
        *(q.get(x) for x in ("open", "prev", "c1", "c2", "low1", "low2", "vw1", "vw2", "amt2")),
        r["ma4"],
    ):
        return out
    prev = r["prev"]
    gap = q["open"] / prev - 1
    gap_ok = q["open"] < prev and q["low1"] < prev and gap >= -0.045 - 1e-10
    low = q["low2"] > q["low1"]
    back = q["c1"] > max(prev, q["vw1"]) + 0.0001 and q["c2"] > max(prev, q["vw2"]) + 0.0001
    a = dict(
        strict=gap_ok and low and back,
        gap=gap,
        Idown=nd,
        c2=q["c2"],
        ma4=r["ma4"] * q["prev"] / prev,
    )
    test = trigger(a, CFG)
    if a["strict"] and nd is None:
        test = None
    if not gap_ok or not low or not back or nd not in [0, None]:
        test = False
    passed = gap_ok and low
    out.update(
        a=test,
        b=(test and v1),
        steps=[
            gap_ok,
            passed,
            False if not (passed and back) else (nd == 0 if nd is not None else None),
            test,
        ],
        anchor=q["low1"],
        gap=gap,
        ref_change=abs(prev - q["prev"]) > 0.001,
    )
    assert out["b"] is not True or out["a"] is True
    return out


def assess(plan, obs):
    retreat = plan["regime"] == "退潮"
    output = {r["symbol"]: evidence(r, obs["rows"], obs.get("market5")) for r in plan["candidates"]}
    for x in output.values():
        if retreat:
            x.update(a=False, b=False)
    return output


def complete_funnel(plan, tests):
    f = copy.deepcopy(plan["funnel"])
    for i in range(4):
        values = [x["steps"][i] for x in tests.values()]
        unknown = sum(v is None for v in values)
        f[i + 5]["value"] = 0 if plan["regime"] == "退潮" else sum(v is True for v in values)
        f[i + 5]["note"] = f"{unknown} 只缺数据" if unknown else "截至 09:40"
    return f


def late(q, r, rows):
    peers = r["peers"]
    if not ok(
        *(q.get(x) for x in ("px", "hi", "lo", "prev", "vw", "amt", "up")),
        r.get("ma4"),
        r.get("prev"),
        r.get("amount"),
    ):
        return None
    px, hi, lo, p = q["px"], q["hi"], q["lo"], q["prev"]
    ma = (4 * r["ma4"] * p / r["prev"] + px) / 5
    ret = px / p - 1
    n = down = 0
    over = False
    for k, a in peers.items():
        z = rows.get(k, {})
        if z.get("st") not in (False,) or not ok(z.get("prev"), z.get("px"), z.get("down")):
            continue
        down += int(z["px"] <= z["down"] + 0.0001)
        if ok(z.get("amt")):
            n += 1
            if (
                ret < 0
                and a < r["amount"]
                and z["amt"] > q["amt"]
                and z["px"] / z["prev"] > 1 + ret + 1e-10
            ):
                over = True
    evt = (
        "断板"
        if r["board"] and px < q["up"] - 0.0001
        else "趋势首阴"
        if r["trend"] and px < p
        else None
    )
    return dict(
        event=evt,
        clv=(px - lo) / (hi - lo) if hi > lo else math.nan,
        ret=ret,
        diff=px / q["vw"] - 1,
        ratio=q["amt"] * 48 / 45 / r["amount"],
        below_ma=px < ma,
        rival=over,
        limit_downs=down,
        n_late=n,
        px=px,
        lo=lo,
        hi=hi,
        vw=q["vw"],
        ma=ma,
        complete=hi > lo and n >= 10,
    )


def empty():
    return dict(
        cash=SEED_CAPITAL,
        h=None,
        segments=[],
        lastout={},
        reset={},
        block_until=-1,
        trades=[],
        curve=[],
        quote_delta=0.0,
        quote_ok=True,
        quoted_trades=[],
        start_delta=0.0,
    )


def stable_g(r):
    return r["industry"] if r["g"] >= 0 else ""


class Ref:
    def __init__(self, rows, key):
        self.rows = rows
        self.key = key

    def __getitem__(self, idx):
        return self.rows.get(idx[1], {}).get(self.key) or 0


class Adapter:
    tier = staticmethod(Signals.tier)

    def __init__(self, dates, plan, obs, execs):
        self.plan, self.obs, self.execs = plan, obs, execs
        codes = set(plan["controls"]) | set(obs) | set(execs)
        self.m = SimpleNamespace(
            codes={k: k for k in codes},
            floors={k: (200 if k.startswith("68") else 100) for k in codes},
            cal=dates,
            p=Ref(obs, "prev"),
            o=Ref(obs, "open"),
        )

    def am(self, i, k):
        q = self.obs.get(k, {})
        return {x: q.get(x) or math.nan for x in ("low2", "vw2", "c2")}

    def late(self, i, k):
        return late(self.obs.get(k, {}), self.plan["controls"][k], self.obs)

    def quote(self, i, k, time, buy):
        z = self.execs.get(k, {})
        px = z.get("proxy")
        u = z.get("up")
        d = z.get("down")
        if not ok(px, u, d, z.get("prev")):
            return None, "缺执行价或边界"
        if px <= d + 0.0001 or px > u + 0.005:
            return None, "跌停或越界"
        if time == "09:30" and (not ok(z.get("open")) or abs(z["open"] - px) > 0.010001):
            return None, "开盘未确认"
        if buy:
            if px >= u - 0.0001 or z.get("st") not in (False,):
                return None, "涨停或状态受限"
            t = self.plan["controls"][k]
            if abs(t["prev"] - z["prev"]) > 0.001:
                return None, "前收变化"
            o = self.obs[k].get("open")
            if not ok(o, z.get("open")) or abs(o - z["open"]) > 0.0100001:
                return None, "开盘不符"
        return round(float(px), 2), "模拟"


class LiveBook(Book):
    def sell(self, time, reason, target=None):
        h = self.h
        self.orders.append(
            dict(
                code=h.k,
                side="sell",
                qty=min(target, h.qty) if target is not None else h.qty,
                reason=reason,
            )
        )
        if self.preview:
            return
        super().sell(time, reason, target)

    def buy(self, k, *args, **kw):
        self.orders.append(dict(code=k, side="buy", reason="严格低开早修"))
        if not self.preview:
            super().buy(k, *args, **kw)

    def locked(self, row, cfg):
        if row["stockwave"] in self.segments:
            return True
        g = row["g"]
        return bool(
            g
            and g in self.lastout
            and self.i - self.lastout[g] < 15
            and self.reset.get(g, -1) <= self.lastout[g]
        )


def loadbook(state, dates, plan, obs, execs, preview):
    b = LiveBook(Adapter(dates, plan, obs, execs))
    b.i = len(dates) - 1
    b.date = dates[-1]
    b.notes = []
    b.orders = []
    b.preview = preview
    b.tier = "无事件"
    b.clv = None
    for x in ["cash", "block_until", "lastout", "reset"]:
        setattr(b, x, copy.deepcopy(state[x]))
    b.segments = set(state["segments"])
    if state["h"]:
        b.h = Slot(**{**copy.deepcopy(state["h"]), "cfg": CFG})
    for g in plan["unlocks"]:
        b.reset[str(g)] = b.i - 1
    return b


def runbook(label, state, dates, plan, stage, obs, execs, tests=None, preview=False):
    b = loadbook(state, dates, plan, obs, execs, preview)
    h = b.h
    if stage == "09:30":
        if h:
            if not ok(obs.get(h.k, {}).get("prev"), obs.get(h.k, {}).get("open")):
                b.notes.append("缺开盘，保留锁定")
            else:
                b.open_day()
    elif stage == "09:40":
        if h:
            q = obs.get(h.k, {})
            if not ok(q.get("c2"), q.get("low2"), q.get("vw2")):
                b.notes.append("持仓早盘数据不足")
            elif h.locked:
                b.notes.append("开盘复权核验缺失")
            else:
                b.check_morning(plan["regime"])
        elif b.i <= b.block_until:
            b.notes.append("完整冷却日")
        elif plan["regime"] == "退潮":
            b.notes.append("退潮禁入")
        else:
            for r in plan["candidates"][: CFG.take]:
                k = r["symbol"]
                row = dict(
                    r,
                    T=plan["T"],
                    rank_slot=r["rank"],
                    g=stable_g(r),
                    stage_asof=r.get("stage_asof", "观察"),
                    stage4=r.get("stage4", "未标"),
                )
                if b.locked(row, CFG):
                    continue
                signal = tests[k][label.lower()]
                if label == "B" and tests[k]["a"] is True and signal is None:
                    b.notes.append(k + " V1 缺值，按原规则不通过")
                    continue
                if signal is None:
                    b.notes.append(k + " 优先候选缺证据，暂停递补")
                    break
                if not signal:
                    continue
                row["wave_id"] = row["industry"] + "@" + row["T"] if row["g"] else row["stockwave"]
                b.buy(k, row, CFG, "Group_" + label, "09:45", tests[k]["anchor"], False)
                break
    elif stage == "14:45" and h:
        if h.k not in plan["controls"] or b.s.late(b.i, h.k) is None:
            b.notes.append("14:45 缺持仓行情或昨收特征")
        else:
            b.manage_close()
    if not preview:
        if b.h:
            assert not b.h.added and b.h.qty >= b.h.locked >= 0
        state.update(
            cash=b.cash,
            block_until=b.block_until,
            lastout=b.lastout,
            reset=b.reset,
            segments=sorted(b.segments),
            h=asdict(b.h) if b.h else None,
        )
        state["trades"].extend(b.trades)
        for f in b.fills:
            if f["action"] == "ADJUST":
                continue
            q = execs[f["symbol"]]
            buy = f["action"] == "BUY"
            s = "ask1" if buy else "bid1"
            if buy:
                state["start_delta"] = state["quote_delta"]
            qty = f["shares"]
            if q.get("fresh") and ok(q.get(s)) and (q.get(s + "_qty") or 0) >= qty:
                gross = qty * q[s]
                fee = max(5, gross * CFG.commission_rate) + gross * (
                    0.00001 + (0 if buy else 0.0005)
                )
                delta = (gross - qty * f["price"]) * (1 if not buy else -1) + f["fee"] - fee
                state["quote_delta"] += delta
                f["L1_delta"] = delta
            else:
                state["quote_ok"] = False
            if f["action"] == "EXIT" and state["quote_ok"]:
                state["quoted_trades"].append(
                    b.trades[-1]["net_pnl"] + state["quote_delta"] - state["start_delta"]
                )
    return dict(
        orders=b.orders,
        fills=b.fills,
        closed=b.trades,
        blocked=b.blocked,
        notes=b.notes,
        tier=b.tier,
    )


def mark(account, day, plan):
    h = account["h"]
    mv = 0.0
    if h:
        px = plan["marks"].get(h["k"])
        if not ok(px):
            return False
        h["mark"] = px
        mv = h["qty"] * px
    equity = account["cash"] + mv
    account["curve"].append(
        dict(
            date=day,
            equity=equity,
            l1=equity + account["quote_delta"] if account["quote_ok"] else None,
        )
    )
    return True
