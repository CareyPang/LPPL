"""Replay recorded snapshots from independent paper accounts, without a network connection."""

import copy

from .strategy import assess, complete_funnel, empty, mark, ok, runbook


def summary(book, label):
    wins = sum(r["net_pnl"] > 0 for r in book["trades"])
    profit = sum(max(r["net_pnl"], 0) for r in book["trades"])
    loss = sum(max(-r["net_pnl"], 0) for r in book["trades"])
    peak = 1e6
    dd = 0
    for x in book["curve"]:
        peak = max(peak, x["equity"])
        dd = min(dd, x["equity"] / peak - 1)
    h = book["h"]
    return dict(
        equity=book["curve"][-1]["equity"] if book["curve"] else 1e6,
        curve=book["curve"],
        mdd=dd,
        position=h["k"] + " · " + str(h["qty"]) + " 股" if h else "空仓",
        closed=len(book["trades"]),
        target=15 if label == "A" else 8,
        wins=wins,
        pf=profit / loss if loss else None,
        l1_available=book["quote_ok"],
    )


def radar(plan, tests=None):
    rows = []
    for x in plan["candidates"]:
        signal = (tests or {}).get(x["symbol"], {})
        r = {
            k: x.get(k)
            for k in (
                "name",
                "ma4",
                "p_trig",
                "min_tick",
                "g_min",
                "limit_up",
                "reach",
                "v1_hist",
                "v1_status",
                "rank",
            )
        }
        r.update(code=x["symbol"], close=x["prev"], a=signal.get("a"), b=signal.get("b"))
        rows.append(r)
    return rows


def held(state):
    return sorted({b["h"]["k"] for b in state["books"].values() if b["h"]})


def init():
    return dict(
        T=None,
        dates=[],
        books={k: empty() for k in "AB"},
        observed=None,
        quotes=[],
        issue=None,
        gaps=[],
    )


def problems(state, day, text):
    state["issue"] = text
    state["gaps"].append(dict(date=day, reason=text))


def start(state, day):
    if not state["dates"] or state["dates"][-1] != day:
        if state["dates"] and max(state["dates"]) >= day:
            raise RuntimeError("日期倒退")
        state["dates"].append(day)


def settlement(state, day, plan):
    start(state, day)
    state["issue"] = None
    if plan.get("v1_error"):
        problems(state, day, "当日 V1 数据源不全，B 组信号不可核。")
    for k, book in state["books"].items():
        if not mark(book, day, plan):
            problems(state, day, k + " 缺持仓收盘，暂停更新净值")
    state["T"] = day
    return dict(
        gate=plan["regime"],
        breadth=plan["breadth"],
        funnel=plan["funnel"],
        technical=len(plan["candidates"]),
    )


def precheck(state, plan, day, stage, ob):
    am = stage == "09:40"
    tests = assess(plan, ob) if am else {}
    if am:
        state["observed"] = dict(
            date=day,
            T=plan["T"],
            retreat=plan["regime"] == "退潮",
            tests=tests,
            funnel=complete_funnel(plan, tests),
            candidates=radar(plan, tests),
        )
    preview = {
        key: runbook(key, b, state["dates"], plan, stage, ob["rows"], {}, tests, True)
        for key, b in state["books"].items()
    }
    codes = {z["code"] for x in preview.values() for z in x["orders"]}
    codes.update(k for k, v in tests.items() if v["a"] is True)
    if any(z.get("a") is None or (z.get("a") and z["b"] is None) for z in tests.values()):
        problems(state, day, "部分早盘条件缺证，未放行缺失项。")
    return dict(preview=preview, tests=tests, codes=sorted(codes), ob=ob, stage=stage)


def quote_rows(day, tm, execution, orders):
    out = []
    for k, z in execution.items():
        p = z.get("proxy")
        sell = any(o["side"] == "sell" and o["code"] == k for o in orders)
        side = "bid1" if sell else "ask1"
        v = z.get(side)
        fresh = z.get("fresh") is True
        slip = (v / p - 1) * 10000 * (-1 if sell else 1) if fresh and ok(v, p) else None
        msg = (
            "缺实时盘口"
            if not fresh
            else "缺代理价或对手价"
            if slip is None
            else "超 10 bp"
            if slip > 10 + 1e-8
            else "≤10 bp"
        )
        out.append(
            dict(
                code=k,
                date=day,
                time=(z.get("stamp") or "")[11:19] or tm,
                checkpoint=tm,
                side=side,
                ask1=z.get("ask1") if fresh else None,
                ask1_qty=z.get("ask1_qty") if fresh else None,
                bid1=z.get("bid1") if fresh else None,
                bid1_qty=z.get("bid1_qty") if fresh else None,
                proxy=p,
                slip_bps=slip,
                status=msg,
                stamp=z.get("stamp"),
                received=z.get("quote_received"),
            )
        )
    return out


def execute(state, plan, day, point, quote, following):
    obs = point["ob"]
    stage = point["stage"]
    rows = copy.deepcopy(quote["rows"])
    if following:
        for code, z in rows.items():
            value = following["rows"].get(code, {}).get("proxy")
            if ok(value):
                if ok(z.get("proxy")) and abs(value - z["proxy"]) > 0.0001:
                    z["proxy"] = None
                    problems(state, day, code + " 开价复核冲突")
                else:
                    z["proxy"] = value
    results = {}
    for label, book in state["books"].items():
        snap = runbook(label, book, state["dates"], plan, stage, obs["rows"], rows, point["tests"])
        assert snap["orders"] == point["preview"][label]["orders"]
        results[label] = snap
    orders = [z for x in results.values() for z in x["orders"]]
    quotes = quote_rows(day, quote["stage"], rows, orders)
    state["quotes"] = (state["quotes"] + quotes)[-100:]
    if any(q["slip_bps"] is None for q in quotes):
        problems(state, day, "执行价或实时盘口缺证，详见审计记录。")
    return dict(books=results, quotes=quotes, has_check=bool(following))


def one_day(state, plan, day, read):
    """read(slot) must return one session's snapshot at a time, with no future fields."""
    if state["T"] != plan["T"] or day <= state["T"]:
        raise ValueError("Wrong prior closing plan")
    start(state, day)
    state["issue"] = None
    opening = read("0930")
    books = {
        label: runbook(label, b, state["dates"], plan, "09:30", opening["rows"], opening["rows"])
        for label, b in state["books"].items()
    }
    sells = [z for a in books.values() for z in a["orders"]]
    state["quotes"] += quote_rows(
        day, "09:30", {x["code"]: opening["rows"][x["code"]] for x in sells}, sells
    )
    events = {"0930": books}
    for signal, fill, review in (("0940", "0945", "0950"), ("1445", "1450", "1455")):
        ob = read(signal)
        point = precheck(state, plan, day, ob["stage"], ob)
        events[signal] = dict(preview=point["preview"], tests=point["tests"])
        quote = read(fill)
        follow = read(review) if point["codes"] else None
        events[fill] = execute(state, plan, day, point, quote, follow)
    return events
