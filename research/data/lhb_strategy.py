"""龙虎榜席位派系识别、持仓避雷与纯买锁仓选股策略引擎。

基于 2024-01 至 2026-12-14 全市场 29,808 股次（60.5 万条席位明细）严格实证（详见证据报告
`reports/shortlab/lhb_seat_strategy_audit.md`）：
  1. 持仓风控/避雷剪刀差跨 2024/2025/2026 三年零失效：
     - 红灯逃命（散户大本营买五 >= 2 家 + 净卖）：T+1 均开 -3.17%，大面率(<-5%) 38.9%
     - 橙灯谨慎（安贞门/上塘路/桑田/红宝石等强兑现席位主买）：T+1 开买→T+2 收连续三年负期望 (-1.24%)
     - 绿灯锁仓（买五零散户 + 零砸盘 + 零双向做T + 净买 >= 3000 万）：T+1 均开 +3.41%，大面率 14.4%
  2. 空仓 T+1 选股仅保留两条经三年实证的纯买锁仓结构（均剔除散户大本营、砸盘席位与双向做T）：
     - 路线 A：真机构/真北向纯买锁仓（纯买 >= 3000 万且当日卖/买 <= 15%，卖榜机构/北向无大砸）
     - 路线 B：格局游资纯买锁仓（华泰深圳彩田路/消闲派/陈小群/交易猿/浦东福山路等纯买 >= 1500 万）
     上述空仓选股样本量有限且单一游资存在席位漂移风险，定级为「前瞻观察」，不构成买入建议。
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

# 五大席位派系正则（精确匹配东财龙虎榜官方营业部名称）
RETAIL_DUMP_RE = re.compile(
    r"东方财富证券.*(?:拉萨|昌都两江大道|山南香曲东路)|"
    r"国信证券.*浙江互联网分公司|"
    r"^(?:自然人|中小投资者|其他自然人)$"
)

# 强兑现 / 砸盘 / 严重溢价透支席位（2024–2026 实证 T+1 开买→T+2 收深度负期望）
CAUTIOUS_DUMP_RE = re.compile(
    r"北京安贞门|杭州上塘路|宁波桑田路|"
    r"华鑫证券.*(?:红宝石路|宛平南路|上海分公司|杭州分公司)|"
    r"东亚前海证券.*(?:苏州留园路|四川分公司|浙江分公司)|"
    r"中国国际金融.*上海分公司|国新证券.*北京分公司|"
    r"招商证券.*福州六一中路|东吴证券.*苏州干将东路|"
    r"申港证券.*深南东路|华泰证券.*成都蜀金路|"
    r"平安证券.*深圳香蜜湖|中信建投.*北京鸿翼|广发证券.*寺右新马路"
)

# 细分：持股本身也面临高大面率（>30%）的直接砸盘型席位（区别于持股高开爽卖但空仓禁接盘的透支型）
DIRECT_CRASH_RE = re.compile(
    r"北京安贞门|杭州上塘路|华泰证券.*成都蜀金路|平安证券.*深圳香蜜湖|中信建投.*北京鸿翼|广发证券.*寺右新马路"
)

# 量化 / 高频外资席位（常驻同日大买大卖做T，需与双向做T占比联动识别）
QUANT_SEAT_RE = re.compile(
    r"瑞银证券.*花园石桥路|摩根大通.*银城中路|高盛.*世纪大道|"
    r"(?:国泰海通|国泰君安|华泰证券|中信证券).*总部|"
    r"华鑫证券.*(?:陆家嘴|自贸|西安科技路)|开源证券.*(?:西安西大街|榆林|杭州婺江路|深圳第一|重庆|西安长安路)"
)

# 经 2024–2026 实证具备锁仓推进/波段格局特征的核心席位（严格区分华泰深圳彩田路，不含申万深圳彩田路）
PATIENCE_SEAT_RE = re.compile(
    r"华泰证券.*深圳彩田路|"
    r"(?:国泰君安|国泰海通).*宜昌珍珠路|"
    r"中国银河.*大连黄河路|(?:中国银河|国泰海通|申万宏源).*大连金马路|"
    r"华泰证券.*天津东丽开发区|"
    r"(?:国泰海通|国泰君安).*上海浦东新区福山路|"
    r"中信证券.*上海徐汇区漕溪北路|"
    r"中信证券.*上海(?:虹口区)?溧阳路"
)

INST_RE = re.compile(r"^(?:机构专用|机构)$")
NORTH_RE = re.compile(r"^(?:深股通专用|沪股通专用)$")

STYLE_LABELS = {
    "patience": "格局锁仓",
    "smart": "机构/北向",
    "quant": "量化/外资高频",
    "cautious": "强兑现/警惕",
    "retail_dump": "散户大本营",
    "normal": "普通营业部",
}

BACKTEST_SUMMARY = {
    "window": "2024-01 至 2026-12-14（29,808 股次，2024 开发 / 2025 验证 / 2026 样本外）",
    "cost_note": "空仓选股严格剔除 T+1 一字涨停（open_lim），按 T+1 开盘买入 → T+2 收盘卖出扣 0.3% 双边成本计算。",
    "hold_rows": [
        {"tier": "红灯逃命", "rule": "散户大本营(拉萨/昌都/山南/浙互)买五≥2家 + 净卖", "n": 5029, "t1_gap_pct": -3.17, "t1_crash_pct": 38.9, "verdict": "三年稳定大坑，持股优先撤退"},
        {"tier": "橙灯谨慎", "rule": "安贞门/上塘路/桑田/红宝石等强兑现席位主买", "n": 2633, "t1_gap_pct": 1.44, "t1_crash_pct": 23.7, "verdict": "T+1开买→T+2收三年连亏(-1.24%)，空仓禁接盘；安贞门/上塘路大面率34%+持股亦需走"},
        {"tier": "绿灯锁仓", "rule": "买五零散户 + 零砸盘 + 零双向做T + 净买≥3000万", "n": 1080, "t1_gap_pct": 3.41, "t1_crash_pct": 14.4, "verdict": "红绿灯次日开盘剪刀差 +6.58%，2024/2025/2026 三年一致"},
    ],
    "buy_rows": [
        {"key": "smart_pure", "label": "路线A · 真机构/北向纯买锁仓", "n": 81, "x2_net_pct": 0.37, "wr_pct": 48.1, "pf": 1.11, "oos26_pct": 0.24, "note": "真机构纯买(n=45)三年全正+1.12%；真北向纯买(n=72)三年全正+0.88%；0.6%高滑点下接近盈亏平衡，仅作前瞻观察"},
        {"key": "patience_pure", "label": "路线B · 格局游资纯买锁仓（华泰彩田路等）", "n": 52, "x2_net_pct": 1.82, "wr_pct": 50.0, "pf": 1.55, "oos26_pct": 5.66, "note": "华泰深圳彩田路单席位(n=51) X2 +3.68% / 5日 +5.33%(PF 2.35)；单一游资会换马甲，须滚动复核，定级前瞻观察"},
    ],
}


def classify_seat_style(seat_name: str, kind: str = "dept") -> str:
    """将单个营业部/机构席位归入五大策略派系。"""
    name = str(seat_name or "").strip()
    if kind in ("institution", "northbound") or INST_RE.match(name) or NORTH_RE.match(name):
        return "smart"
    if kind == "special" or RETAIL_DUMP_RE.search(name):
        return "retail_dump"
    if PATIENCE_SEAT_RE.search(name):
        return "patience"
    if CAUTIOUS_DUMP_RE.search(name):
        return "cautious"
    if QUANT_SEAT_RE.search(name):
        return "quant"
    return "normal"


def _is_twoway(buy: float, sell: float) -> bool:
    if buy <= 0 or sell <= 0:
        return False
    return (min(buy, sell) / max(buy, sell)) >= 0.30


def _short_seat_label(seat: str, alias: str | None) -> str:
    if alias:
        return alias
    if "机构专用" in seat or seat.strip() == "机构":
        return "机构专用"
    if "深股通专用" in seat:
        return "深股通"
    if "沪股通专用" in seat:
        return "沪股通"
    m = re.search(r"拉萨(团结路第[一二]|东环路第[一二]|金融城南环路)", seat)
    if m:
        return f"拉萨{m.group(1)}"
    if "昌都两江大道" in seat:
        return "东财昌都"
    if "山南香曲东路" in seat:
        return "东财山南"
    if "浙江互联网" in seat:
        return "国信浙互"
    short = re.sub(r"股份有限公司|有限责任公司|有限公司|证券营业部", "", seat)
    return short[-14:] if len(short) > 14 else short


def _wan(amount: float) -> str:
    if abs(amount) >= 1e8:
        return f"{amount / 1e8:.2f}亿"
    return f"{amount / 1e4:.0f}万"


def build_lhb_strategy(
    records: dict[tuple, dict],
    names: dict[str, str],
    alias_lookup,
) -> dict[str, Any]:
    """按股票聚合龙虎榜买卖席位，输出四档实战分类（纯买精选 / 绿灯锁仓 / 橙灯谨慎 / 红灯逃命）。"""
    # 1. 按 (code, seat) 合并同一只股票当天单个席位的总买入与总卖出（识别同日双向做T）
    per_stock_seat: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    stock_lists: dict[str, set[str]] = defaultdict(set)
    for rec in records.values():
        code = rec["code"]
        seat = rec["seat"]
        stock_lists[code].add(rec.get("list", "single"))
        cur = per_stock_seat[code].get(seat)
        if cur is None:
            cur = {
                "seat": seat,
                "seat_code": rec.get("seat_code", ""),
                "buy": 0.0,
                "sell": 0.0,
            }
            per_stock_seat[code][seat] = cur
        cur["buy"] += float(rec.get("buy") or 0.0)
        cur["sell"] += float(rec.get("sell") or 0.0)

    picks: list[dict[str, Any]] = []
    hold_green: list[dict[str, Any]] = []
    caution_orange: list[dict[str, Any]] = []
    escape_red: list[dict[str, Any]] = []

    for code, seat_map in per_stock_seat.items():
        name = names.get(code, "")
        seats_list = list(seat_map.values())
        # 买方席位（按买入额降序取前5）与卖方席位（按卖出额降序取前5）
        buy_side = sorted([s for s in seats_list if s["buy"] > 0], key=lambda s: -s["buy"])[:5]
        sell_side = sorted([s for s in seats_list if s["sell"] > 0], key=lambda s: -s["sell"])[:5]
        if not buy_side and not sell_side:
            continue

        tot_buy = sum(s["buy"] for s in seats_list)
        tot_sell = sum(s["sell"] for s in seats_list)
        lhb_net = tot_buy - tot_sell

        n_retail_buy = 0
        retail_buy_labels: list[str] = []
        n_cautious_buy = 0
        cautious_net = 0.0
        cautious_labels: list[str] = []
        has_direct_crash_seat = False
        n_twoway_buy = 0
        twoway_labels: list[str] = []
        n_quant_buy = 0

        pure_inst_amt = 0.0
        pure_inst_cnt = 0
        pure_north_amt = 0.0
        pure_pat_amt = 0.0
        patience_labels: list[str] = []
        smart_labels: list[str] = []

        for s in buy_side:
            seat = s["seat"]
            buy, sell = s["buy"], s["sell"]
            net = buy - sell
            sell_ratio = (sell / buy) if buy > 0 else 1.0
            kind = (
                "institution"
                if (s["seat_code"] == "0" or INST_RE.match(seat))
                else "northbound"
                if NORTH_RE.match(seat)
                else "special"
                if any(lbl in seat for lbl in ("自然人", "中小投资者", "其他自然人"))
                else "dept"
            )
            style = classify_seat_style(seat, kind)
            alias = alias_lookup(seat, kind)
            lbl = _short_seat_label(seat, alias)
            tw = _is_twoway(buy, sell)

            if tw:
                n_twoway_buy += 1
                twoway_labels.append(f"{lbl}(买{_wan(buy)}/卖{_wan(sell)})")

            if style == "retail_dump":
                n_retail_buy += 1
                retail_buy_labels.append(f"{lbl}({_wan(buy)})")
            elif style == "cautious" and net > 0:
                n_cautious_buy += 1
                cautious_net += net
                cautious_labels.append(f"{lbl}(净+{_wan(net)})")
                if DIRECT_CRASH_RE.search(seat) and net >= 1e7:
                    has_direct_crash_seat = True
            elif style == "quant":
                n_quant_buy += 1
            elif style == "patience" and buy >= 1.5e7 and sell_ratio <= 0.15:
                pure_pat_amt += buy
                patience_labels.append(f"{lbl}(纯买{_wan(buy)})")
            elif style == "smart":
                if kind == "institution" and buy >= 1.0e7 and sell_ratio <= 0.15:
                    pure_inst_cnt += 1
                    if buy >= 1.5e7:
                        pure_inst_amt += buy
                    smart_labels.append(f"机构(纯买{_wan(buy)})")
                elif kind == "northbound" and buy >= 1.5e7 and sell_ratio <= 0.15:
                    pure_north_amt += buy
                    smart_labels.append(f"{lbl}(纯买{_wan(buy)})")

        inst_sell_amt = sum(s["sell"] for s in sell_side if s["seat_code"] == "0" or INST_RE.match(s["seat"]))
        north_sell_amt = sum(s["sell"] for s in sell_side if NORTH_RE.match(s["seat"]))
        big_sellers: list[str] = []
        for s in sell_side[:3]:
            if s["sell"] >= 1.5e7:
                sk = "institution" if (s["seat_code"] == "0" or INST_RE.match(s["seat"])) else "northbound" if NORTH_RE.match(s["seat"]) else "dept"
                big_sellers.append(f"{_short_seat_label(s['seat'], alias_lookup(s['seat'], sk))}卖{_wan(s['sell'])}")

        base = {
            "code": code,
            "name": name,
            "buy": round(tot_buy, 2),
            "sell": round(tot_sell, 2),
            "net": round(lhb_net, 2),
            "n_retail_buy": n_retail_buy,
            "n_twoway_buy": n_twoway_buy,
            "n_cautious_buy": n_cautious_buy,
            "lists": sorted(stock_lists[code]),
        }

        # 1. 红灯逃命：散户大本营买五 >= 2 家（实证 T+1 均开 -2.88%~-3.17%，大面率 38.3%~38.9%）
        if n_retail_buy >= 2:
            severe = lhb_net < 0 or (inst_sell_amt >= 2e7)
            reasons = [f"买五出现 {n_retail_buy} 家散户大本营（{'、'.join(retail_buy_labels[:3])}）"]
            if lhb_net < 0:
                reasons.append(f"龙虎榜净卖出 {_wan(abs(lhb_net))}")
            if big_sellers:
                reasons.append("卖方主力出货：" + "、".join(big_sellers[:2]))
            escape_red.append(
                {
                    **base,
                    "level": "red_severe" if severe else "red",
                    "tag": "红灯必跑·散户接盘" if severe else "红灯避雷·拉萨聚集",
                    "reason": "；".join(reasons),
                    "action_hint": "持股次日竞价/冲高优先撤退，空仓严禁接飞刀",
                }
            )
            continue

        # 2. 橙灯谨慎：安贞门/上塘路/桑田/红宝石等强兑现席位净买 >= 1000 万，或买五 >= 2 家双向做T量化
        if (n_cautious_buy >= 1 and cautious_net >= 1e7) or n_twoway_buy >= 2:
            reasons = []
            if n_cautious_buy >= 1 and cautious_net >= 1e7:
                reasons.append("强兑现/砸盘席位主买：" + "、".join(cautious_labels[:2]))
            if n_twoway_buy >= 2:
                reasons.append(f"买五含 {n_twoway_buy} 家同日双向做T席位（{'、'.join(twoway_labels[:2])}）")
            if n_retail_buy == 1:
                reasons.append(f"夹杂 1 家散户大本营（{retail_buy_labels[0]}）")
            hint = (
                "含安贞门/上塘路等高大面席位：持股次日严防核按钮，空仓不接盘"
                if has_direct_crash_seat
                else "强兑现/高频做T主导：持股次日逢高兑现，空仓严禁 T+1 开盘追高接盘"
            )
            caution_orange.append(
                {
                    **base,
                    "level": "orange_crash" if has_direct_crash_seat else "orange",
                    "tag": "橙灯高危·防核按钮" if has_direct_crash_seat else "橙灯谨慎·防一日游/做T",
                    "reason": "；".join(reasons),
                    "action_hint": hint,
                }
            )
            continue

        # 3. 空仓纯买锁仓精选（零散户 + 零砸盘 + 零做T + 龙虎榜净买 > 0）
        clean_lock = (n_retail_buy == 0) and (n_cautious_buy == 0) and (n_twoway_buy == 0) and (lhb_net > 0)
        smart_hit = (
            clean_lock
            and ((pure_inst_amt >= 3e7) or (pure_inst_cnt >= 2) or (pure_north_amt >= 3e7))
            and (inst_sell_amt <= 1e7)
            and (north_sell_amt <= 1e7)
        )
        pat_hit = clean_lock and (pure_pat_amt >= 1.5e7)

        if smart_hit or pat_hit:
            track = "双线共振" if (smart_hit and pat_hit) else ("路线B·格局游资纯买" if pat_hit else "路线A·机构/北向纯买")
            highlights = patience_labels + smart_labels
            picks.append(
                {
                    **base,
                    "track": track,
                    "tag": f"纯买锁仓·{track}",
                    "seats_hit": highlights[:4],
                    "reason": f"{'、'.join(highlights[:3])}；买五零散户、零砸盘、零做T，龙虎榜净买 +{_wan(lhb_net)}",
                    "action_hint": "前瞻观察：剔除 T+1 一字板，仅看开盘温和换手承接（防过热透支），次日按 X2 纪律跟踪",
                }
            )

        # 4. 持仓绿灯锁仓（买五零散户 + 零砸盘 + 零做T + 龙虎榜净买 >= 3000 万）
        if clean_lock and lhb_net >= 3e7:
            lead = (patience_labels + smart_labels) or [
                f"{_short_seat_label(s['seat'], alias_lookup(s['seat'], 'dept'))}(买{_wan(s['buy'])})"
                for s in buy_side[:2]
            ]
            hold_green.append(
                {
                    **base,
                    "tag": "绿灯锁仓·结构干净",
                    "reason": f"买五零散户/零砸盘/零做T，净买 +{_wan(lhb_net)}；主导席位：{'、'.join(lead[:3])}",
                    "action_hint": "持股结构占优（3年实证次日均开 +3.41%、大面率仅 14.4%），次日看承接不急卖",
                }
            )

    picks.sort(key=lambda x: (x["track"] != "双线共振", -x["net"], x["code"]))
    hold_green.sort(key=lambda x: (-x["net"], x["code"]))
    caution_orange.sort(key=lambda x: (x["level"] != "orange_crash", -(x["n_cautious_buy"] * 10 + x["n_twoway_buy"]), x["net"], x["code"]))
    escape_red.sort(key=lambda x: (x["level"] != "red_severe", -x["n_retail_buy"], x["net"], x["code"]))

    return {
        "schema": "lhb_strategy.v1",
        "evidence": "untested_forward",
        "counts": {
            "picks": len(picks),
            "hold_green": len(hold_green),
            "caution_orange": len(caution_orange),
            "escape_red": len(escape_red),
        },
        "picks": picks[:12],
        "hold_green": hold_green[:12],
        "caution_orange": caution_orange[:15],
        "escape_red": escape_red[:15],
        "backtest": BACKTEST_SUMMARY,
        "note": (
            "席位策略基于 2024–2026 三年全市场实证归纳：红绿灯持仓风控剪刀差三年一致；"
            "空仓纯买选股样本偏少且游资会换马甲，仅作前瞻观察与风控参考，不构成买卖建议。"
        ),
    }
