"""Point-in-time, descriptive leadership snapshots. No trading or outcome labels."""

import csv
import hashlib
import math
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "data/market"


def _a(code):
    return bool(re.fullmatch(r"(?:00|30|60|68)\d{4}", str(code)))


def _rows(pools, key):
    return {r["code"]: r for r in pools.get(key, []) if _a(r.get("code"))}


def _read(filename):
    with (DATA / filename).open(encoding="utf-8-sig", newline="") as fp:
        yield from csv.DictReader(fp)


def _universe(asof):
    # Never materialize a group on a date earlier than its file's snapshot.
    groups = defaultdict(set)
    snapshot = max(
        (r["snapshot"] for r in _read("concept_members.csv") if r["snapshot"] <= asof), default=None
    )
    if snapshot:
        for r in _read("concept_members.csv"):
            if r["snapshot"] == snapshot and _a(r["code"]):
                groups[("theme", r["concept"])].add(r["code"])
    codes = {r["ind"]: r["l1"] for r in _read("sw_industry_codes.csv")}
    inds = {}
    for r in _read("sw_industry_history.csv"):
        if r["start"] <= asof and _a(r["code"]) and r["start"] > inds.get(r["code"], ("",))[0]:
            inds[r["code"]] = r["start"], r["ind"]
    for code, (_, ind) in inds.items():
        if ind in codes:
            groups[("industry", codes[ind])].add(code)
    return groups, snapshot


def _tags(pools, themes):
    reasons = {r.get("code"): r.get("reason") for r in (themes or {}).get("harden_rows", [])}
    out = defaultdict(set)
    for code, row in _rows(pools, "zt_rows").items():
        raw = reasons.get(code) or row.get("reason") or ""
        tags = (
            {t.strip(' \t\r\n"').replace("“", "").replace("”", "") for t in raw.split("+")}
            if isinstance(raw, str)
            else set()
        )
        for tag in tags - {""} or {"未归类"}:
            out[tag].add(code)
    return out


def _flow(codes, flows):
    selected = [flows[c] for c in sorted(codes) if c in flows]
    coverage = ",".join(
        c for c in sorted(codes) if c in flows and flows[c].get("amount") is not None
    )

    def total(key):
        values = [r.get(key) for r in selected if r.get(key) is not None and math.isfinite(r[key])]
        return round(sum(values), 2) if values else None

    return dict(
        net_codes=hashlib.sha256(
            ",".join(
                c for c in sorted(codes) if c in flows and flows[c].get("net") is not None
            ).encode()
        ).hexdigest()[:16],
        coverage=hashlib.sha256(coverage.encode()).hexdigest()[:16],
        net=total("net"),
        inflow=total("inflow"),
        outflow=total("outflow"),
        amount=total("amount"),
        covered=sum(r.get("net") is not None for r in selected),
        priced=sum(r.get("amount") is not None for r in selected),
        members=len(codes),
    )


def _stage(n, high, broken, prior, prev, hm):
    """Daily totals guide context. Never diagnose an early retreat from a partial day alone."""
    if not prior and prev is None:
        return "待观察", "缺少更早快照"
    before = prev["up"] if prev is not None else None
    yesterday = prior[-1] if prior else None
    if before is not None and before >= 3 and n * 2 <= before:
        return "退潮", "在封家数较上次减半"
    if (
        hm >= "14:30"
        and yesterday is not None
        and yesterday >= 4
        and n * 2 <= yesterday
        and high < 3
    ):
        return "退潮", "尾盘在封数不足上个可用收盘一半或刚好一半，高度低于三板"
    if (before is not None and n < before) or (broken is not None and broken >= max(n, 2)):
        return "分歧", "封板减少或炸板数压过在封数"
    if n >= 5 and high >= 3 and (yesterday or 0) >= 3:
        return "主升", "上个可用收盘至少三股封板，当前至少五股在封，有三板或以上"
    if len(prior) >= 2 and prior[-1] < prior[-2] and n > prior[-1] and n >= 2:
        return "修复", "上个可用收盘收缩后在封家数回升"
    if n >= 2 and (yesterday is not None and yesterday <= 1 or before is not None and before <= 1):
        return "初期", "从不足两家扩展到至少两家"
    if n >= 3 and high >= 2:
        return "发酵", "至少三家在封，已出现连板"
    return "待观察", "扩散或延续证据不足"


def _roles(sealed):
    """Ranks are within the currently sealed pool. Ties don't imply uniqueness."""
    rows = sorted(
        sealed.values(), key=lambda x: (-x["streak"], x.get("first_seal") or "99", x["code"])
    )
    high = rows[0]["streak"] if rows else 0
    heights = [r["code"] for r in rows if r["streak"] == high and high >= 2]
    amounts = sorted([r["amount"] for r in rows if r.get("amount")], reverse=True)
    complete = bool(rows and len(amounts) == len(rows))
    core = None
    roles = []
    for r in rows:
        c = r["code"]
        first = r.get("first_seal")
        n = sum(bool(first and s.get("first_seal") and s["first_seal"] > first) for s in rows)
        rank = 1 + sum(v > r["amount"] for v in amounts) if r.get("amount") and complete else None
        badges = []
        if c in heights:
            badges.append("高度龙" if len(heights) == 1 else "并列高度")
        if (
            rank == 1
            and n >= 2
            and r.get("break_times") in (0, 1)
            and amounts.count(r["amount"]) == 1
        ):
            core = c
            badges.append("容量龙")
        elif (
            rank
            and rank <= 2
            and len(rows) >= 3
            and r["amount"] >= sum(amounts) * 0.25
            and not badges
        ):
            badges.append("中军")
        if not badges:
            anchor = any(
                x.get("first_seal") and first and x["first_seal"] < first and x["streak"] >= 2
                for x in rows
            )
            if anchor and high >= 3 and r["streak"] == 1:
                badges.append("补涨")
            elif first and any(x.get("first_seal") and x["first_seal"] < first for x in rows):
                badges.append("跟风")
            else:
                badges.append("待辨")
        roles.append(dict(code=c, roles=badges, later=n if first else None, rank=rank))
    return roles, heights, core


def _change(prev, core, stocks, flows, broken, now):
    """A transition needs simultaneous evidence for both names from two distinct observations."""
    if prev is None or not prev.get("incumbent"):
        return dict(incumbent=core, change=None)
    old = prev["incumbent"]
    if old == core:
        return dict(incumbent=old, change=None)
    lost = old in broken
    old_amt = flows.get(old, {}).get("amount")
    new_amt = flows.get(core, {}).get("amount") if core else None
    if not (lost and core and old_amt and new_amt and new_amt > old_amt):
        return dict(incumbent=old, change=None)
    last = prev.get("change") or {}
    repeat = (
        last.get("state") == "挑战"
        and last.get("new") == core
        and last.get("old") == old
        and (datetime.fromisoformat(now) - datetime.fromisoformat(last["at"])).total_seconds() >= 60
    )
    change = dict(
        old=old,
        new=core,
        old_name=broken[old]["name"],
        new_name=stocks[core]["name"],
        state="换位" if repeat else "挑战",
        at=now,
        old_amount=old_amt,
        new_amount=new_amt,
        since=last["at"] if repeat else now,
    )
    return dict(incumbent=core if repeat else old, change=change)


def _difference(new, old):
    return round(new - old, 5) if old is not None and new is not None else None


def _prior(history, asof, stamp):
    # De-duplicate by date; unknown or later revision times never enter this view.
    accepted = {}
    for day in history:
        date = day.get("asof", "")
        try:
            made = datetime.fromisoformat(day["generated_at"])
            if not date or date >= asof or made > stamp:
                continue
        except (ValueError, KeyError, TypeError):
            continue
        pools = day.get("limit_pools") or {}
        if pools.get("date", "").replace("-", "") != date.replace("-", ""):
            continue
        rows = _rows(pools, "zt_rows")
        if not rows and pools.get("zt") != 0:
            continue
        if date not in accepted or made > accepted[date][0]:
            accepted[date] = (made, set(rows), _tags(pools, day.get("themes")))
    return [(d, *accepted[d][1:]) for d in sorted(accepted)[-5:]]


def build_frame(
    *, asof, captured_at, pools, themes, flows, history, frames, source, warnings, backfill=False
):
    stamp = datetime.fromisoformat(captured_at)
    stamp_day = stamp.date().isoformat()
    valid_day = (
        (stamp_day > asof and stamp.strftime("%H:%M") < "09:15")
        if backfill
        else stamp_day == asof
    )
    if (
        stamp.tzinfo is None
        or stamp.strftime("%z") != "+0800"
        or not valid_day
        or pools.get("date", "").replace("-", "") != asof.replace("-", "")
    ):
        raise ValueError("Trading date and Shanghai observation time must match the pool")
    groups, snapshot = _universe(asof)
    old = _prior(history, asof, stamp)
    earlier = sorted(
        [
            x
            for x in frames
            if x["asof"] == asof and datetime.fromisoformat(x["captured_at"]) < stamp
        ],
        key=lambda f: f["captured_at"],
    )
    previous = earlier[-1] if earlier else {}
    lookup = {(r["kind"], r["name"]): r for r in previous.get("groups", [])}
    flows = {code: r for code, r in flows.items() if _a(code)}
    up, down, broke = (_rows(pools, k + "_rows") for k in ("zt", "dt", "zb"))
    if set(up) & set(broke) or set(up) & set(down):
        raise ValueError("Overlapping live limit pools")
    stamp_iso = stamp.strftime("%Y-%m-%dT%H:%M:%S")
    for entry in (*up.values(), *down.values(), *broke.values()):
        for field in ("first_seal", "last_seal"):
            if entry.get(field) and f"{asof}T{entry[field]}" > stamp_iso:
                raise ValueError("A seal postdates the captured frame")
    market = _flow(flows, flows)

    def pool_summary(pool):
        return {**_flow(pool, flows), "count": len(pool)}

    market.update(
        up=pool_summary(up),
        down=pool_summary(down),
        broken=len(broke),
        height=max((r["streak"] for r in up.values()), default=0),
    )
    previous_market = previous.get("market", {})
    n = len(up)
    prior_n = [len(r[1]) for r in old]
    if (
        previous_market
        and previous_market["up"]["count"] >= 10
        and n * 2 <= previous_market["up"]["count"]
    ):
        mood = "退潮"
    elif len(down) >= max(10, n) and len(broke) >= n:
        mood = "退潮"
    elif len(broke) >= max(10, n):
        mood = "分歧"
    elif prior_n and n >= prior_n[-1] and n >= 30 and market["height"] >= 3 and len(down) * 3 < n:
        mood = "活跃"
    elif len(prior_n) >= 2 and prior_n[-2] > prior_n[-1] and n > prior_n[-1]:
        mood = "修复"
    else:
        mood = "待观察"
    market["mood"] = mood
    tags = _tags(pools, themes)
    tag_names = set(tags)
    if "未归类" not in tags:
        tag_names.update(*(set(t) for _, _, t in old))
    market["tagged"] = len(up) - len(tags.get("未归类", ()))
    for tag in tag_names:
        groups["reason", tag] = tags[tag]
    stocks = {
        c: {
            **{
                k: r.get(k)
                for k in (
                    "name",
                    "streak",
                    "first_seal",
                    "last_seal",
                    "break_times",
                    "seal_fund",
                    "amount",
                    "industry",
                    "turnover",
                    "pct",
                )
            },
            "net": flows.get(c, {}).get("net"),
        }
        for c, r in up.items()
    }
    all_sealed = (
        sum(r.get("amount") or 0 for r in up.values())
        if all(r.get("amount") is not None for r in up.values())
        else None
    )
    board = []
    for (kind, name), members in sorted(groups.items()):
        head = members & up.keys()
        detail = kind == "reason"
        pool = {c: up[c] for c in head}
        b = None if detail else len(members & broke.keys())
        d = None if detail else len(members & down.keys())
        prev = lookup.get((kind, name))
        prior = []
        for day, then, reasons in old:
            if kind == "theme" and (not snapshot or snapshot > day):
                continue
            if detail and not reasons.keys() - {"未归类"}:
                continue
            prior.append([day, len(reasons.get(name, ())) if detail else len(then & members)])
        if not head and not (
            d
            or b
            or prior
            and prior[-1][1] >= 2
            or prev
            and prev["up"]
            or not detail
            and flows.keys() & members
        ):
            continue
        roles, heights, core = _roles(pool)
        high = max((v["streak"] for v in pool.values()), default=0)
        n = len(head)
        stage_hm = "15:00" if backfill else stamp.strftime("%H:%M")
        stage, why = _stage(n, high, b, [p[1] for p in prior], prev, stage_hm)
        flow = _flow(members, flows)
        share = (
            round(100 * flow["amount"] / market["amount"], 5)
            if flow["priced"] and market["amount"]
            else None
        )
        if detail or kind == "theme" and not snapshot:
            flow = _flow([], {})
            share = None
        # Avoid deltas across changes of membership, unit, source or quote coverage.
        comparable = bool(
            prev
            and not detail
            and previous["source"] == source
            and previous["market"].get("coverage") == market["coverage"]
            and prev["flow"].get("coverage") == flow["coverage"]
            and prev["flow"]["priced"] == flow["priced"]
            and prev["flow"]["members"] == flow["members"]
        )
        delta = _difference(share, prev["share"]) if comparable else None
        # Net-flow change uses the same observed names in this group.
        # A new ticker elsewhere in the market does not change that denominator.
        same_net = (
            prev
            and previous.get("source") == source
            and prev["flow"].get("net_codes") == flow["net_codes"]
        )
        net_change = _difference(flow["net"], prev["flow"]["net"]) if same_net else None
        sealed_share = (
            round(100 * sum(r["amount"] for r in pool.values()) / all_sealed, 4)
            if all_sealed
            else None
        )
        move = _change(
            prev if previous.get("source") == source else None,
            core,
            stocks,
            flows,
            broke,
            captured_at,
        )
        if detail and market["tagged"] < len(up):
            stage, why = "待观察", "涨停原因缺失或部分覆盖"
        if detail and name == "未归类":
            stage, why = "待观察", "未能归入题材"
            roles = [dict(code=c, roles=["待辨"], rank=None, later=None) for c in sorted(head)]
            heights, core, move = [], None, dict(incumbent=None, change=None)
        ladder = sorted(
            (j, sum(r["streak"] == j for r in pool.values()))
            for j in set(r["streak"] for r in pool.values())
        )
        # Keep count-based phase and conflicting capital evidence separately visible.
        tension = None
        if not detail and flow["net"] is not None:
            if n >= 3 and flow["net"] < 0:
                tension = "涨停集中，但已覆盖成分合计净流出"
            elif stage in {"分歧", "退潮"} and flow["net"] > 0:
                tension = "封板转弱，但已覆盖成分合计净流入"
        board.append(
            dict(
                kind=kind,
                name=name,
                up=n,
                down=d,
                broken=b,
                high=high,
                ladder=ladder,
                stage=stage,
                tension=tension,
                reason=why,
                prior=prior,
                flow=flow,
                share=share,
                sealed_share=sealed_share,
                net_change=net_change,
                delta=delta,
                up_delta=n - prev["up"] if prev else None,
                roles=roles,
                heights=heights,
                capacity=core,
                **move,
            )
        )
    result = dict(
        asof=asof,
        captured_at=captured_at,
        source=source,
        market=market,
        stocks=stocks,
        groups=board,
        snapshot=snapshot,
        warnings=list(warnings),
        previous=previous.get("captured_at"),
    )
    if backfill:
        result["backfill"] = True
    return result
