"""龙虎榜席位派系识别、持仓避雷与纯买锁仓选股策略引擎。

基于 2024-01 至 2026-12-14 全市场 29,808 股次（60.5 万条席位明细）严格实证（详见证据报告
`reports/shortlab/lhb_seat_strategy_audit.md`）：
  1. 持仓风控/避雷剪刀差跨 2024/2025/2026 三年零失效：
     - 红灯逃命（散户大本营买五 >= 2 家 + 净卖）：T+1 均开 -3.17%，大面率(<-5%) 38.9%
     - 橙灯谨慎（安贞门/上塘路/桑田/红宝石等强兑现席位主买，或彩田系双席同步清仓）：T+1 开买→T+2 收连续三年负期望 (-1.24%)
     - 绿灯锁仓（买五零散户 + 零砸盘 + 零双向做T + 净买 >= 3000 万）：T+1 均开 +3.41%，大面率 14.4%
  2. 空仓 T+1 选股仅保留经三年实证的纯买锁仓结构（均剔除散户大本营、砸盘席位与双向做T）：
     - 路线 A：真机构/真北向纯买锁仓（纯买 >= 3000 万且当日卖/买 <= 15%，卖榜机构/北向无大砸）
     - 路线 B：格局游资纯买锁仓（彩田路系 4 大核心马甲 + 正期望同盟 / 消闲派 / 陈小群 / 交易猿等纯买 >= 1500 万）
     - 彩田系双马甲合体高亮：4 大核心席位（华泰深圳彩田路/华泰长沙湘江中路/中金财富湖南分公司/国泰海通杭州文一西路）
       出现 >= 2 家同日净买，或 1 家核心 + >= 1 家高频同盟席位联动净买（合计净买 >= 2500 万），显式排除李鬼申万宏源深圳彩田路。
     上述空仓选股样本量有限且单一游资存在席位漂移风险，定级为「前瞻观察」，不构成买入建议。
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

DEFAULT_EB_STATE_PATH = Path(__file__).resolve().parents[2] / "data" / "lhb_eb_state.json"
CAITIAN_MAX_PRICE = 25.0
CAITIAN_SWEET_PRICE = 15.0
CAITIAN_SINGLE_DOM_MIN = 5.0e7
LHB_MAX_PRIOR_R20 = 0.40  # LHB-R3_B3 锁定防高位透支上限：信号前 20 日累计涨幅 > +40% 不入空仓精选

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

# 显式排除“李鬼彩田路”（申万宏源深圳彩田路 3 年 X2 -1.40% / 胜率 38.7%，与华泰深圳彩田路完全异质）
FAKE_CAITIAN_RE = re.compile(r"(?:申万宏源|联储证券|东莞证券|财达证券).*彩田路")

# 彩田路系 4 大核心席位（1 主号 + 3 实锤铁马甲：2024–2026 双向共现 Lift 69.9x–129.8x，全正期望）
CAITIAN_CORE_SEATS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"华泰证券.*深圳彩田路"), "彩田路·主号"),
    (re.compile(r"华泰证券.*长沙湘江中路"), "彩田路·长沙湘江"),
    (re.compile(r"中国中金财富.*湖南分公司"), "彩田路·中金湖南"),
    (re.compile(r"(?:国泰海通|国泰君安).*杭州文一西路"), "彩田路·杭州文一"),
)

# 彩田路系 5 大高频同盟席位：(正则, 展示标签, 是否单席位亦纳入格局白名单)
# 仅岳阳大道(+1.87%)、苏州吴中(+1.02%)、义乌丹溪(+4.18%)单席位正期望纳入格局白名单；
# 海宁海昌(-0.34%)、成都龙腾(-0.22%)仅在与核心席位同日联手时作为合体确认信号。
CAITIAN_ALLY_SEATS: tuple[tuple[re.Pattern[str], str, bool], ...] = (
    (re.compile(r"华泰证券.*岳阳岳阳大道"), "彩田同盟·岳阳大道", True),
    (re.compile(r"华泰证券.*苏州吴中大道"), "彩田同盟·苏州吴中", True),
    (re.compile(r"(?:国泰海通|国泰君安).*义乌丹溪北路"), "彩田同盟·义乌丹溪", True),
    (re.compile(r"中信证券.*海宁海昌南路"), "彩田同盟·海宁海昌", False),
    (re.compile(r"(?:国泰海通|国泰君安).*成都龙腾东路"), "彩田同盟·成都龙腾", False),
)

# 经 2024–2026 实证具备锁仓推进/波段格局特征的核心席位（显式排除申万深圳彩田路等李鬼）
PATIENCE_SEAT_RE = re.compile(
    r"华泰证券.*深圳彩田路|"
    r"华泰证券.*长沙湘江中路|"
    r"中国中金财富.*湖南分公司|"
    r"(?:国泰海通|国泰君安).*杭州文一西路|"
    r"华泰证券.*岳阳岳阳大道|"
    r"华泰证券.*苏州吴中大道|"
    r"(?:国泰海通|国泰君安).*义乌丹溪北路|"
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
    "cost_note": (
        "空仓选股严格剔除 T+1 一字涨停（open_lim），按 T+1 开盘买入 → T+2 收盘卖出扣 0.3% 双边成本计算；"
        "已显式排除申万宏源深圳彩田路等李鬼席位（X2 -1.40%）。"
    ),
    "hold_rows": [
        {"tier": "红灯逃命", "rule": "散户大本营(拉萨/昌都/山南/浙互)买五≥2家 + 净卖", "n": 5029, "t1_gap_pct": -3.17, "t1_crash_pct": 38.9, "verdict": "三年稳定大坑，持股优先撤退"},
        {"tier": "橙灯谨慎", "rule": "安贞门/上塘路/桑田/红宝石主买；或彩田系≥2核心同步清仓", "n": 2633, "t1_gap_pct": 1.44, "t1_crash_pct": 23.7, "verdict": "强兑现席位T+1开买→T+2收连亏(-1.24%)；彩田双席清仓(n=8)T+1均开-1.99%/5日-4.34%"},
        {"tier": "绿灯锁仓", "rule": "买五零散户 + 零砸盘 + 零双向做T + 净买≥3000万", "n": 1080, "t1_gap_pct": 3.41, "t1_crash_pct": 14.4, "verdict": "红绿灯次日开盘剪刀差 +6.58%，2024/2025/2026 三年一致"},
    ],
    "buy_rows": [
        {"key": "lhb_r3_b3", "label": "★ LHB-R3 净效用精选（<25元主板 + 动态EB/彩田穿透 + r20≤40%防透支 + 炸板<42% + 分模式竞价 + Wave_Close）", "n": 43, "x2_net_pct": 1.93, "wr_pct": 46.5, "pf": 1.56, "oos26_pct": 1.71, "note": "2025隔离验证胜率 52.6%/PF 1.49/回撤-12.0%(Calmar 2.38)；2026单次留存盲测盈亏比 2.17/PF 1.63(0.6%高滑点 PF 1.47)/回撤-12.6%"},
        {"key": "caitian_combo", "label": "★ 彩田系矩阵精选（<25元非ST主板 + 分模式竞价 + T+2截亏/T+4波段）", "n": 56, "x2_net_pct": 4.79, "wr_pct": 64.3, "pf": 3.81, "oos26_pct": 5.82, "note": "剔除300/688、≥25元高价雷区与20日涨>40%高位透支接盘（历史重算口径）"},
        {"key": "eb_dynamic", "label": "路线B+ · 动态经验贝叶斯正期望席位（60日半衰期滚动收缩，T-3零未来函数）", "n": 37, "x2_net_pct": 1.23, "wr_pct": 56.8, "pf": 1.32, "oos26_pct": 4.68, "note": "自动识别近期正期望席位并降权衰退游资"},
        {"key": "smart_pure", "label": "路线A · 独立机构/北向纯买（单次留存未通过，已移出空仓精选）", "n": 53, "x2_net_pct": 0.14, "wr_pct": 43.4, "pf": 1.01, "oos26_pct": -0.39, "note": "2024训练 PF 0.46 / 2026单次留存 PF 0.89(-0.39%)未过关；仅保留游资×机构双线共振与持仓绿灯参考"},
    ],
}


def normalize_seat_name(name: str) -> str:
    return re.sub(r"股份有限公司|有限责任公司|有限公司", "", str(name or "").strip())


def load_eb_seats(path: Path | None = None) -> dict[str, dict[str, Any]]:
    """读取离线/滚动更新的经验贝叶斯席位后验表（缺失时安全降级为空字典）。"""
    p = path if path is not None else DEFAULT_EB_STATE_PATH
    if not p or not p.is_file():
        return {}
    try:
        payload = json.loads(p.read_text(encoding="utf-8"))
        seats = payload.get("seats") if isinstance(payload, dict) else None
        return seats if isinstance(seats, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def check_caitian_stock_filter(
    code: str,
    name: str = "",
    close: float | None = None,
) -> tuple[bool, str | None, bool]:
    """核验彩田系标的是否满足 <25元非ST沪深主板实证边界（返回 ok, 拦截原因, 是否<15元甜点）。"""
    c = str(code or "").strip().zfill(6)
    nm = str(name or "").strip()
    if "ST" in nm.upper() or "退" in nm:
        return False, "ST/退市风险标的", False
    if not c.startswith(("00", "60")):
        return False, "非沪深主板（300/688/北交实证负期望 PF 0.03）", False
    if close is not None and math.isfinite(close) and close > 0:
        if close >= CAITIAN_MAX_PRICE:
            return False, f"收盘价 {close:.2f}≥25元高价避雷区（实证 PF 0.25）", False
        return True, None, bool(close < CAITIAN_SWEET_PRICE)
    return True, None, False


def infer_caitian_mode(code: str, name: str = "", pct: float | None = None) -> str | None:
    """按信号日涨幅区分彩田 M2 涨停主升板与 M1/M3 非板分歧吸筹·黄金坑。"""
    if pct is None or not math.isfinite(pct):
        return None
    c = str(code or "").strip().zfill(6)
    lim_th = 4.7 if "ST" in str(name or "").upper() else (19.4 if c.startswith(("30", "68")) else 9.5)
    return "caitian_m2" if pct >= lim_th else "caitian_m13"


def update_eb_state_settled(
    state: dict[str, Any],
    settled_date: str,
    summary_rows: list[dict[str, Any]],
    buy_rows: list[dict[str, Any]],
    sell_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """用已满 T+2 结算的历史单日龙虎榜增量更新经验贝叶斯席位后验（严格 T-3 以后调用，零未来函数）。"""
    if not isinstance(state, dict) or state.get("schema") != "lhb_eb_state.v1":
        return state
    settled_list = list(state.get("settled_dates") or [])
    if not settled_date or settled_date in settled_list:
        return state

    stock_ret: dict[str, float] = {}
    for row in summary_rows or []:
        c = str(row.get("SECURITY_CODE") or "").strip().zfill(6)
        d1 = row.get("D1_CLOSE_ADJCHRATE")
        d2 = row.get("D2_CLOSE_ADJCHRATE")
        if not c or d1 is None or d2 is None:
            continue
        try:
            d1_f, d2_f = float(d1), float(d2)
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(d1_f) and math.isfinite(d2_f)):
            continue
        lim_th = 19.5 if c.startswith(("30", "68")) else 9.75
        if d1_f >= lim_th:
            continue  # 近似剔除 T+1 一字封死买不进样本
        r_net = (1.0 + d2_f / 100.0) / max(0.2, 1.0 + 0.5 * d1_f / 100.0) - 1.0 - 0.0025
        stock_ret[c] = max(-0.25, min(0.35, r_net))

    if not stock_ret:
        return state

    tau = float(state.get("tau_days") or 60.0)
    m0 = float(state.get("m0_prior_weight") or 10.0)
    prior_mu = float(state.get("prior_mu") or -0.0045)
    pos_thr = float(state.get("pos_threshold") or 0.006)
    dec_thr = float(state.get("decay_threshold") or -0.012)
    min_neff = float(state.get("min_n_eff") or 3.5)
    decay = math.exp(-1.0 / tau)

    seats_map: dict[str, dict[str, Any]] = {
        k: dict(v) for k, v in (state.get("seats") or {}).items() if isinstance(v, dict)
    }
    for info in seats_map.values():
        info["n_eff"] = float(info.get("n_eff") or 0.0) * decay
        info["w_ret_sum"] = float(info.get("w_ret_sum") or 0.0) * decay

    per_seat_stock: dict[tuple[str, str], tuple[float, float]] = {}
    for row in (*(buy_rows or []), *(sell_rows or [])):
        c = str(row.get("SECURITY_CODE") or "").strip().zfill(6)
        if c not in stock_ret:
            continue
        raw_seat = str(row.get("OPERATEDEPT_NAME") or "").strip()
        dept_code = str(row.get("OPERATEDEPT_CODE") or "").strip()
        if not raw_seat or dept_code == "0" or INST_RE.match(raw_seat) or NORTH_RE.match(raw_seat):
            continue
        if RETAIL_DUMP_RE.search(raw_seat) or FAKE_CAITIAN_RE.search(raw_seat):
            continue
        if any(lbl in raw_seat for lbl in ("自然人", "中小投资者", "其他自然人")):
            continue
        try:
            b_v = float(row.get("BUY") or 0.0)
            s_v = float(row.get("SELL") or 0.0)
        except (TypeError, ValueError):
            continue
        n_seat = normalize_seat_name(raw_seat)
        prev_b, prev_s = per_seat_stock.get((n_seat, c), (0.0, 0.0))
        per_seat_stock[(n_seat, c)] = (max(prev_b, b_v), max(prev_s, s_v))

    for (n_seat, c), (b_v, s_v) in per_seat_stock.items():
        if b_v < 1.5e7 or (s_v / b_v) > 0.15:
            continue
        r_val = stock_ret[c]
        cur = seats_map.setdefault(
            n_seat,
            {"n_trades": 0, "n_eff": 0.0, "w_ret_sum": 0.0, "post_mu": prior_mu, "raw_win": 0.5, "last_date": settled_date, "tier": "neutral"},
        )
        old_n = int(cur.get("n_trades") or 0)
        old_w = float(cur.get("raw_win") or 0.5)
        cur["n_trades"] = old_n + 1
        cur["n_eff"] = float(cur.get("n_eff") or 0.0) + 1.0
        cur["w_ret_sum"] = float(cur.get("w_ret_sum") or 0.0) + r_val
        cur["raw_win"] = round((old_w * old_n + (1.0 if r_val > 0 else 0.0)) / (old_n + 1), 4)
        cur["last_date"] = max(str(cur.get("last_date") or ""), settled_date)

    cleaned: dict[str, dict[str, Any]] = {}
    for n_seat, info in seats_map.items():
        ne = float(info.get("n_eff") or 0.0)
        if ne < 1.2:
            continue
        ws = float(info.get("w_ret_sum") or 0.0)
        pmu = (ws + m0 * prior_mu) / (ne + m0)
        tier = "eb_positive" if (ne >= min_neff and pmu >= pos_thr) else ("eb_decay" if (ne >= min_neff and pmu <= dec_thr) else "neutral")
        info.update(n_eff=round(ne, 3), w_ret_sum=round(ws, 5), post_mu=round(pmu, 5), tier=tier)
        cleaned[n_seat] = info

    settled_list = sorted({*settled_list, settled_date})[-90:]
    return {
        **state,
        "asof": max(str(state.get("asof") or ""), settled_date),
        "settled_dates": settled_list,
        "counts": {
            "tracked": len(cleaned),
            "eb_positive": sum(1 for v in cleaned.values() if v["tier"] == "eb_positive"),
            "eb_decay": sum(1 for v in cleaned.values() if v["tier"] == "eb_decay"),
        },
        "seats": dict(sorted(cleaned.items(), key=lambda kv: -kv[1]["post_mu"])),
    }


def match_caitian_seat(seat_name: str) -> tuple[str | None, str | None]:
    """识别彩田路系 4 大核心马甲与 5 大高频同盟席位，显式排除申万宏源深圳彩田路等李鬼。"""
    name = str(seat_name or "").strip()
    if not name or FAKE_CAITIAN_RE.search(name):
        return None, None
    for pat, label in CAITIAN_CORE_SEATS:
        if pat.search(name):
            return "core", label
    for pat, label, _standalone in CAITIAN_ALLY_SEATS:
        if pat.search(name):
            return "ally", label
    return None, None


def classify_seat_style(seat_name: str, kind: str = "dept") -> str:
    """将单个营业部/机构席位归入五大策略派系。"""
    name = str(seat_name or "").strip()
    if kind in ("institution", "northbound") or INST_RE.match(name) or NORTH_RE.match(name):
        return "smart"
    if kind == "special" or RETAIL_DUMP_RE.search(name):
        return "retail_dump"
    if FAKE_CAITIAN_RE.search(name):
        return "normal"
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
    _tier, ct_label = match_caitian_seat(seat)
    if ct_label:
        return ct_label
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
    short = re.sub(r"股份有限公司|有限责任公司|有限公司|证券营业部", "", seat).strip()
    short = short.replace("证券", "")
    return short[:16] if len(short) > 16 else short


def _wan(amount: float) -> str:
    if abs(amount) >= 1e8:
        return f"{amount / 1e8:.2f}亿"
    return f"{amount / 1e4:.0f}万"


def build_lhb_strategy(
    records: dict[tuple, dict],
    names: dict[str, str],
    alias_lookup,
    stock_meta: dict[str, dict[str, Any]] | None = None,
    eb_seats: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """按股票聚合龙虎榜买卖席位，输出四档实战分类（纯买精选含彩田分模式与经验贝叶斯席位 / 绿灯锁仓 / 橙灯谨慎 / 红灯逃命）。"""
    eb_map = load_eb_seats() if eb_seats is None else eb_seats
    meta_map = stock_meta or {}
    # 1. 按 (code, seat) 合并同一只股票当天单个席位的总买入与总卖出（先去重同股同日因双重单日异动原因产生的重复 TRADE_ID）
    per_stock_seat: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    stock_lists: dict[str, set[str]] = defaultdict(set)
    seen_reason_dup: set[tuple[str, str, str, float, float]] = set()
    for rec in records.values():
        code = rec["code"]
        seat = rec["seat"]
        lst = rec.get("list", "single")
        buy_v = float(rec.get("buy") or 0.0)
        sell_v = float(rec.get("sell") or 0.0)
        dup_key = (code, seat, lst, buy_v, sell_v)
        if dup_key in seen_reason_dup:
            continue
        seen_reason_dup.add(dup_key)
        stock_lists[code].add(lst)
        cur = per_stock_seat[code].get(seat)
        if cur is None:
            cur = {
                "seat": seat,
                "seat_code": rec.get("seat_code", ""),
                "buy": 0.0,
                "sell": 0.0,
            }
            per_stock_seat[code][seat] = cur
        cur["buy"] += buy_v
        cur["sell"] += sell_v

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
        pure_eb_amt = 0.0
        patience_labels: list[str] = []
        eb_pos_labels: list[str] = []
        smart_labels: list[str] = []

        s_meta = meta_map.get(code) or {}
        close_px = s_meta.get("close")
        pct_chg = s_meta.get("pct")
        raw_r20 = s_meta.get("r20")
        r20_val = float(raw_r20) if (raw_r20 is not None and math.isfinite(float(raw_r20))) else None
        overheated_r20 = bool(r20_val is not None and r20_val > LHB_MAX_PRIOR_R20)
        ct_filter_ok, ct_reject_why, ct_sweet_spot = check_caitian_stock_filter(code, name, close_px)
        ct_mode = infer_caitian_mode(code, name, pct_chg)
        ct_blocked_hits: list[str] = []

        caitian_core_buys: list[tuple[str, float, float]] = []
        caitian_core_sell_ratios: list[float] = []
        caitian_ally_buys: list[tuple[str, float, float]] = []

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
            eb_info = eb_map.get(normalize_seat_name(seat)) if (kind == "dept" and not FAKE_CAITIAN_RE.search(seat)) else None
            eb_tier = (eb_info or {}).get("tier")

            # 彩田路系核心马甲 / 同盟净买识别（硬卡 <25元非ST沪深主板；高价股/双创显式拦截不进精选）
            ct_tier, ct_label = match_caitian_seat(seat)
            if ct_tier and not tw and buy >= 1.0e7 and net > 0:
                if ct_filter_ok:
                    if ct_tier == "core":
                        caitian_core_buys.append((ct_label or lbl, buy, net))
                        caitian_core_sell_ratios.append(sell_ratio)
                    else:
                        caitian_ally_buys.append((ct_label or lbl, buy, net))
                else:
                    ct_blocked_hits.append(f"{ct_label or lbl}(净+{_wan(net)}，因{ct_reject_why}不入彩田精选)")

            # 非彩田核心的静态格局席位若近期经验贝叶斯后验恶化为 eb_decay（<=-1.2%），自动降权防失效
            if style == "patience" and ct_tier != "core" and eb_tier == "eb_decay":
                style = "normal"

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
                if ct_tier is None or ct_filter_ok:
                    pure_pat_amt += buy
                    patience_labels.append(f"{lbl}(纯买{_wan(buy)})")
                if eb_tier == "eb_positive" and ct_filter_ok and buy >= 2.0e7:
                    pure_eb_amt += buy
                    pmu_pct = float(eb_info.get("post_mu") or 0.0) * 100.0
                    eb_pos_labels.append(f"{lbl}(EB+{pmu_pct:.1f}%·纯买{_wan(buy)})")
            elif style == "smart":
                if kind == "institution" and buy >= 1.0e7 and sell_ratio <= 0.15:
                    pure_inst_cnt += 1
                    if buy >= 1.5e7:
                        pure_inst_amt += buy
                    smart_labels.append(f"机构(纯买{_wan(buy)})")
                elif kind == "northbound" and buy >= 1.5e7 and sell_ratio <= 0.15:
                    pure_north_amt += buy
                    smart_labels.append(f"{lbl}(纯买{_wan(buy)})")
            elif style == "normal" and eb_tier == "eb_positive" and ct_filter_ok and not tw and buy >= 2.0e7 and sell_ratio <= 0.15:
                pure_eb_amt += buy
                pmu_pct = float(eb_info.get("post_mu") or 0.0) * 100.0
                eb_pos_labels.append(f"{lbl}(EB+{pmu_pct:.1f}%·纯买{_wan(buy)})")

        inst_sell_amt = sum(s["sell"] for s in sell_side if s["seat_code"] == "0" or INST_RE.match(s["seat"]))
        north_sell_amt = sum(s["sell"] for s in sell_side if NORTH_RE.match(s["seat"]))
        caitian_core_sells: list[tuple[str, float]] = []
        caitian_core_net_sell = 0.0
        big_sellers: list[str] = []
        for s in sell_side:
            ct_tier, ct_label = match_caitian_seat(s["seat"])
            if (
                ct_tier == "core"
                and s["sell"] > s["buy"]
                and (s["buy"] / s["sell"]) <= 0.15
            ):
                caitian_core_net_sell += s["sell"] - s["buy"]
                if s["sell"] >= 1.5e7:
                    caitian_core_sells.append((ct_label or s["seat"], s["sell"]))
        for s in sell_side[:3]:
            if s["sell"] >= 1.5e7:
                sk = "institution" if (s["seat_code"] == "0" or INST_RE.match(s["seat"])) else "northbound" if NORTH_RE.match(s["seat"]) else "dept"
                big_sellers.append(f"{_short_seat_label(s['seat'], alias_lookup(s['seat'], sk))}卖{_wan(s['sell'])}")

        # 彩田路系双马甲合体、单核心重仓主导(>=5000万) & 双席同步清仓/单核重仓清仓(净卖>=5000万)判定
        core_combo_net = sum(n for _, _, n in caitian_core_buys)
        all_combo_list = caitian_core_buys + caitian_ally_buys
        all_combo_net = sum(n for _, _, n in all_combo_list)
        caitian_core_combo = ct_filter_ok and len(caitian_core_buys) >= 2 and core_combo_net >= 2.5e7
        caitian_single_dom = (
            ct_filter_ok
            and not caitian_core_combo
            and len(caitian_core_buys) == 1
            and core_combo_net >= CAITIAN_SINGLE_DOM_MIN
        )
        caitian_ally_combo = (
            ct_filter_ok
            and not caitian_core_combo
            and len(caitian_core_buys) >= 1
            and len(all_combo_list) >= 2
            and all_combo_net >= 2.5e7
        )
        caitian_combo = caitian_core_combo or caitian_ally_combo
        caitian_sync_exit = len(caitian_core_sells) >= 2
        caitian_heavy_single_exit = (not caitian_sync_exit) and len(caitian_core_sells) >= 1 and caitian_core_net_sell >= 5.0e7
        caitian_exit_hit = caitian_sync_exit or caitian_heavy_single_exit

        base = {
            "code": code,
            "name": name,
            "close": round(float(close_px), 2) if (close_px is not None and math.isfinite(close_px)) else None,
            "pct": round(float(pct_chg), 2) if (pct_chg is not None and math.isfinite(pct_chg)) else None,
            "r20_pct": round(r20_val * 100.0, 1) if r20_val is not None else None,
            "overheated_r20": overheated_r20,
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
            severe = lhb_net < 0 or (inst_sell_amt >= 2e7) or caitian_exit_hit
            reasons = [f"买五出现 {n_retail_buy} 家散户大本营（{'、'.join(retail_buy_labels[:3])}）"]
            if caitian_exit_hit:
                exit_str = "、".join(f"{lbl}卖{_wan(amt)}" for lbl, amt in caitian_core_sells[:3])
                if caitian_sync_exit:
                    reasons.append(f"彩田路系 {len(caitian_core_sells)} 家核心席位同日同步清仓（{exit_str}）")
                else:
                    reasons.append(f"彩田路系核心席位单日重仓清仓净卖 {_wan(caitian_core_net_sell)}（{exit_str}）")
            if lhb_net < 0:
                reasons.append(f"龙虎榜净卖出 {_wan(abs(lhb_net))}")
            if big_sellers and not caitian_exit_hit:
                reasons.append("卖方主力出货：" + "、".join(big_sellers[:2]))
            red_tag = (
                "红灯必跑·散户接盘+彩田清仓"
                if caitian_exit_hit
                else ("红灯必跑·散户接盘" if severe else "红灯避雷·拉萨聚集")
            )
            escape_red.append(
                {
                    **base,
                    "level": "red_severe" if severe else "red",
                    "caitian_exit": caitian_exit_hit,
                    "tag": red_tag,
                    "reason": "；".join(reasons),
                    "action_hint": "持股次日竞价/冲高优先撤退，空仓严禁接飞刀",
                }
            )
            continue

        # 彩田核心双/三马甲或单主号重仓(>=5000万)绝对主导买盘（无直接砸盘席位如安贞门/上塘路、且彩田核心净买 >= 2 倍配角强兑现净买、全榜净买 > 0）
        # 以及 V2 C2 中军换庄穿透（>=2家彩田核心零卖出纯买>=8000万 + 卖方>=35%为机构/北向换手 + 零散户 + 全榜净差>=-1.2亿）
        dom_floor = 2.5e7 if caitian_core_combo else CAITIAN_SINGLE_DOM_MIN
        caitian_strict_core_buys = [
            item for item, sr in zip(caitian_core_buys, caitian_core_sell_ratios, strict=True) if sr <= 0.05
        ]
        inst_north_sell_share = (inst_sell_amt + north_sell_amt) / max(1.0, tot_sell) if tot_sell > 0 else 0.0
        caitian_handover_override = (
            ct_filter_ok
            and len(caitian_strict_core_buys) >= 2
            and sum(n for _, _, n in caitian_strict_core_buys) >= 8.0e7
            and inst_north_sell_share >= 0.35
            and -1.2e8 <= lhb_net <= 0.0
            and not has_direct_crash_seat
            and not caitian_exit_hit
            and n_retail_buy == 0
            and n_cautious_buy == 0
            and n_twoway_buy <= 1
        )
        caitian_dominant_override = (
            (caitian_core_combo or caitian_single_dom)
            and ct_filter_ok
            and not has_direct_crash_seat
            and not caitian_exit_hit
            and n_retail_buy == 0
            and lhb_net > 0
            and core_combo_net >= max(dom_floor, 2.0 * cautious_net)
            and n_twoway_buy <= 1
        )

        # 2. 橙灯谨慎：安贞门/上塘路/桑田/红宝石等强兑现席位净买 >= 1000 万，或买五 >= 2 家双向做T量化，或彩田系核心清仓
        if not (caitian_dominant_override or caitian_handover_override) and (
            (n_cautious_buy >= 1 and cautious_net >= 1e7) or n_twoway_buy >= 2 or caitian_exit_hit
        ):
            reasons = []
            if caitian_exit_hit:
                exit_str = "、".join(f"{lbl}卖{_wan(amt)}" for lbl, amt in caitian_core_sells[:3])
                if caitian_sync_exit:
                    reasons.append(f"彩田路系 {len(caitian_core_sells)} 家核心席位同日同步清仓（{exit_str}）")
                else:
                    reasons.append(f"彩田路系核心席位单日重仓清仓净卖 {_wan(caitian_core_net_sell)}（{exit_str}）")
            if n_cautious_buy >= 1 and cautious_net >= 1e7:
                reasons.append("强兑现/砸盘席位主买：" + "、".join(cautious_labels[:2]))
            if n_twoway_buy >= 2:
                reasons.append(f"买五含 {n_twoway_buy} 家同日双向做T席位（{'、'.join(twoway_labels[:2])}）")
            if n_retail_buy == 1:
                reasons.append(f"夹杂 1 家散户大本营（{retail_buy_labels[0]}）")
            if caitian_exit_hit and not has_direct_crash_seat:
                level = "orange_caitian_exit"
                tag = "橙灯预警·彩田双席清仓" if caitian_sync_exit else "橙灯预警·彩田重仓清仓"
                hint = "彩田路系核心马甲大额出清（历史实证次日均开 -1.99%、5日 -4.34%），警惕主线退潮，持仓次日开盘优先止盈"
            elif has_direct_crash_seat:
                level = "orange_crash"
                tag = "橙灯高危·防核按钮"
                hint = "含安贞门/上塘路等高大面席位：持股次日严防核按钮，空仓不接盘"
            else:
                level = "orange"
                tag = "橙灯谨慎·防一日游/做T"
                hint = "强兑现/高频做T主导：持股次日逢高兑现，空仓严禁 T+1 开盘追高接盘"
            caution_orange.append(
                {
                    **base,
                    "level": level,
                    "caitian_exit": caitian_exit_hit,
                    "tag": tag,
                    "reason": "；".join(reasons),
                    "action_hint": hint,
                }
            )
            continue

        # 3. 空仓纯买锁仓精选（含彩田路系双马甲合体、C2中军换庄穿透、单核重仓主导及经验贝叶斯动态正期望席位）
        clean_lock = (n_retail_buy == 0) and (n_cautious_buy == 0) and (n_twoway_buy == 0) and (lhb_net > 0)
        combo_allowed = (caitian_combo and (caitian_dominant_override or caitian_handover_override)) or (
            caitian_combo
            and (n_retail_buy == 0)
            and (n_cautious_buy == 0)
            and (lhb_net > 0)
            and (n_twoway_buy <= (1 if caitian_core_combo else 0))
        )
        single_dom_allowed = (
            caitian_single_dom
            and not combo_allowed
            and caitian_dominant_override
            and not clean_lock  # clean_lock 时走原有路线B/双线共振，有配角杂音时才启用单核重仓穿透
        )
        smart_hit = (
            clean_lock
            and ((pure_inst_amt >= 3e7) or (pure_inst_cnt >= 2) or (pure_north_amt >= 3e7))
            and (inst_sell_amt <= 1e7)
            and (north_sell_amt <= 1e7)
        )
        pat_hit = clean_lock and (pure_pat_amt >= 1.5e7)
        eb_hit = clean_lock and (pure_eb_amt >= 2.0e7)

        def _caitian_action_hint(mode: str | None, sweet: bool) -> str:
            tier_txt = "★<15元黄金甜点主板" if sweet else "<25元非ST主板"
            if mode == "caitian_m13":
                return (
                    f"彩田系非板吸筹/黄金坑观察（{tier_txt}）：09:25 竞价观察 [-6.0%, +3.5%] 防高开透支；"
                    "T+2 浮亏即走截亏，浮盈半仓锁利+半仓博 T+5 波段（禁拿 T+10），非买卖建议"
                )
            if mode == "caitian_m2":
                return (
                    f"彩田系涨停主升观察（{tier_txt}）：09:25 竞价观察 [-2.0%, +6.5%] 防深核按钮；"
                    "T+2 浮亏即走截亏，浮盈半仓锁利+半仓博 T+5 波段（禁拿 T+10），非买卖建议"
                )
            return (
                f"彩田系波段前瞻观察（{tier_txt}）：涨停板次日看 [-2.0%, +6.5%]、非板看 [-6.0%, +3.5%] 不透支承接；"
                "T+2 截亏、浮盈半仓博 T+5 波段（禁拿 T+10），非买卖建议"
            )

        # LHB-R3_B3 实证：1) 信号前20日累计涨幅 > 40% 高位透支不入空仓精选（2025验证集回撤从-30%降至-12%）；
        # 2) 独立路线A（smart_hit 无格局游资/动态EB/彩田共振）2024训练 PF 0.46 / 2026留存 PF 0.89 未通过，仅保留共振与绿灯持仓。
        pick_qualified = not overheated_r20 and (combo_allowed or single_dom_allowed or pat_hit or eb_hit)
        if pick_qualified:
            has_caitian_buy = bool(ct_filter_ok and (len(caitian_core_buys) + len(caitian_ally_buys)) >= 1)
            if combo_allowed:
                combo_seats_fmt = [f"{lbl}(净+{_wan(n)})" for lbl, _, n in all_combo_list]
                if caitian_core_combo:
                    has_main = any("主号" in lbl for lbl, _, _ in caitian_core_buys)
                    role_label = "主号+马甲合体" if has_main else "双马甲先行合体"
                    if caitian_handover_override:
                        track = "彩田系合体·中军换庄穿透"
                        tag = f"★ 彩田系{role_label}·中军换庄穿透"
                    else:
                        track = "彩田系合体+机构共振" if smart_hit else "彩田系核心双马甲合体"
                        tag = f"★ 彩田系{role_label}" + ("·机构共振" if smart_hit else "")
                else:
                    role_label = "核心+同盟合体"
                    track = "彩田系主盟合体+机构" if smart_hit else "彩田系主盟合体"
                    tag = f"★ 彩田系{role_label}" + ("·机构共振" if smart_hit else "")
                caveats = []
                if n_cautious_buy > 0:
                    caveats.append(f"同榜含强兑现配角（{'、'.join(cautious_labels[:2])}）")
                if n_twoway_buy > 0:
                    caveats.append(f"同榜含 {n_twoway_buy} 家做T席位（{'、'.join(twoway_labels[:2])}）")
                extra_caveat = f"；注意：{'、'.join(caveats)}" if caveats else "；买五零散户、零砸盘、零做T"
                extra_smart = f"；叠加 {'、'.join(smart_labels[:2])}" if smart_hit and smart_labels else ""
                net_clause = (
                    f"卖方 {inst_north_sell_share * 100:.0f}% 为老机构/北向换手致表面净差 -{_wan(abs(lhb_net))}（C2中军换庄穿透）"
                    if caitian_handover_override
                    else f"全榜净买 +{_wan(lhb_net)}"
                )
                picks.append(
                    {
                        **base,
                        "caitian_combo": True,
                        "caitian_handover": bool(caitian_handover_override),
                        "caitian_pick": True,
                        "caitian_mode": ct_mode,
                        "caitian_sweet_spot": ct_sweet_spot,
                        "caitian_combo_tier": "core" if caitian_core_combo else "ally",
                        "caitian_seats": combo_seats_fmt[:5],
                        "eb_positive": bool(eb_pos_labels),
                        "track": track,
                        "tag": tag,
                        "seats_hit": (combo_seats_fmt + smart_labels)[:5],
                        "reason": (
                            f"彩田路系 {len(all_combo_list)} 席位同日联手净买（{'、'.join(combo_seats_fmt[:4])}，合计净 +{_wan(all_combo_net)}）"
                            f"{extra_smart}；{net_clause}{extra_caveat}"
                        ),
                        "action_hint": _caitian_action_hint(ct_mode, ct_sweet_spot),
                    }
                )
            elif single_dom_allowed:
                dom_lbl, _, dom_net = caitian_core_buys[0]
                dom_fmt = [f"{dom_lbl}(净+{_wan(dom_net)})"]
                caveats = []
                if n_cautious_buy > 0:
                    caveats.append(f"同榜含配角（{'、'.join(cautious_labels[:2])}）")
                if n_twoway_buy > 0:
                    caveats.append(f"同榜含 {n_twoway_buy} 家做T（{'、'.join(twoway_labels[:2])}）")
                extra_caveat = f"；彩田单核净买≥2倍配角主导（{'、'.join(caveats)}）" if caveats else ""
                picks.append(
                    {
                        **base,
                        "caitian_combo": False,
                        "caitian_pick": True,
                        "caitian_mode": ct_mode,
                        "caitian_sweet_spot": ct_sweet_spot,
                        "caitian_seats": dom_fmt,
                        "eb_positive": bool(eb_pos_labels),
                        "track": "彩田系单核重仓主导",
                        "tag": "★ 彩田系单核重仓主导",
                        "seats_hit": (dom_fmt + smart_labels)[:5],
                        "reason": f"{dom_fmt[0]} 单席重仓主导；全榜净买 +{_wan(lhb_net)}{extra_caveat}",
                        "action_hint": _caitian_action_hint(ct_mode, ct_sweet_spot),
                    }
                )
            else:
                if smart_hit and (pat_hit or eb_hit):
                    track = "双线共振"
                elif pat_hit:
                    track = "路线B·格局游资纯买"
                else:
                    track = "路线B+·经验贝叶斯正期望"
                highlights = patience_labels + [x for x in eb_pos_labels if x.split("(")[0] not in " ".join(patience_labels)] + smart_labels
                hint = (
                    _caitian_action_hint(ct_mode, ct_sweet_spot)
                    if has_caitian_buy
                    else "前瞻观察：剔除 T+1 一字板，仅看开盘温和走强确认（+2%~+7%，防低开接飞刀），次日按 X2 纪律跟踪"
                )
                picks.append(
                    {
                        **base,
                        "caitian_combo": False,
                        "caitian_pick": has_caitian_buy,
                        "caitian_mode": ct_mode if has_caitian_buy else None,
                        "caitian_sweet_spot": ct_sweet_spot if has_caitian_buy else False,
                        "eb_positive": bool(eb_pos_labels),
                        "track": track,
                        "tag": f"纯买锁仓·{track}",
                        "seats_hit": highlights[:4],
                        "reason": f"{'、'.join(highlights[:3])}；买五零散户、零砸盘、零做T，龙虎榜净买 +{_wan(lhb_net)}",
                        "action_hint": hint,
                    }
                )

        # 4. 持仓绿灯锁仓（买五零散户 + 零砸盘 + 零做T + 龙虎榜净买 >= 3000 万）
        if clean_lock and lhb_net >= 3e7:
            lead = (patience_labels + smart_labels) or [
                f"{_short_seat_label(s['seat'], alias_lookup(s['seat'], 'dept'))}(买{_wan(s['buy'])})"
                for s in buy_side[:2]
            ]
            overheat_note = (
                f"；注意近20日已涨 +{r20_val * 100:.1f}%>40%（按 LHB-R3 防高位透支不入空仓新追，仅作持仓观察）"
                if overheated_r20 and r20_val is not None
                else ""
            )
            hold_green.append(
                {
                    **base,
                    "caitian_combo": bool(caitian_combo),
                    "tag": "绿灯锁仓·彩田系合体" if caitian_combo else "绿灯锁仓·结构干净",
                    "reason": f"买五零散户/零砸盘/零做T，净买 +{_wan(lhb_net)}；主导席位：{'、'.join(lead[:3])}{overheat_note}",
                    "action_hint": "持股结构占优（3年实证次日均开 +3.41%、大面率仅 14.4%），次日看承接不急卖；空仓不盲追高位股",
                }
            )

    def _pick_rank(x: dict[str, Any]) -> tuple:
        if x.get("caitian_combo") and x.get("caitian_combo_tier") == "core":
            prio = 0
        elif x.get("caitian_combo"):
            prio = 1
        elif x.get("track") == "彩田系单核重仓主导":
            prio = 2
        elif x.get("track") == "双线共振":
            prio = 3
        else:
            prio = 4
        return (prio, -x["net"], x["code"])

    picks.sort(key=_pick_rank)
    hold_green.sort(key=lambda x: (not x.get("caitian_combo"), -x["net"], x["code"]))
    caution_orange.sort(
        key=lambda x: (
            0 if x["level"] == "orange_caitian_exit" else 1 if x["level"] == "orange_crash" else 2,
            -(x["n_cautious_buy"] * 10 + x["n_twoway_buy"]),
            x["net"],
            x["code"],
        )
    )
    escape_red.sort(key=lambda x: (x["level"] != "red_severe", -x["n_retail_buy"], x["net"], x["code"]))

    n_caitian_combo = sum(1 for p in picks if p.get("caitian_combo"))
    n_eb_picks = sum(1 for p in picks if p.get("eb_positive"))
    n_caitian_exit = sum(1 for c in caution_orange if c.get("caitian_exit")) + sum(
        1 for e in escape_red if e.get("caitian_exit")
    )

    return {
        "schema": "lhb_strategy.v1",
        "evidence": "untested_forward",
        "counts": {
            "picks": len(picks),
            "caitian_combo": n_caitian_combo,
            "eb_positive": n_eb_picks,
            "hold_green": len(hold_green),
            "caution_orange": len(caution_orange),
            "caitian_exit": n_caitian_exit,
            "escape_red": len(escape_red),
        },
        "picks": picks[:12],
        "hold_green": hold_green[:12],
        "caution_orange": caution_orange[:15],
        "escape_red": escape_red[:15],
        "backtest": BACKTEST_SUMMARY,
        "note": (
            "席位策略基于 2024–2026 三年全市场实证归纳：红绿灯持仓风控剪刀差三年一致；"
            "彩田路系已纳入 4 大核心马甲（华泰深圳彩田路/长沙湘江中路/中金财富湖南分公司/国泰海通杭州文一西路）与同盟席位，"
            "显式排除申万宏源深圳彩田路等李鬼；空仓纯买及双马甲合体样本偏少，仅作前瞻观察与风控参考，不构成买卖建议。"
        ),
    }
