"""双核策略模拟账户（L-R9 Clean + LHB-R3_B3）、四层量化仓位风控与真实盘口/动态滑点自动撮合引擎。

职责（严格零未来函数、A 股物理交易规则与盘口微观结构仿真，仅作策略前瞻验证与规则记账，不构成任何投资建议）：
1. 四层仓位与组合风控（`compute_position_plan`）：
   - 第 1 层（市场制度总敞口闸门）：`G1` 退潮或前日炸板率 ≥ 40% → 新开上限 0%（硬停手）；
     普涨高潮（红盘 ≥ 80%）→ 总敞口上限 40%（单笔 ×0.80 防次日分歧）；
     缩量/冰点（红盘 < 40% 或成交 < 8500 亿）→ 总敞口上限 50%（单笔 ×0.75）；
     常态万亿活跃期 → 总敞口上限 80%（恒留 ≥ 20% 现金安全垫，最多 4 槽：连板 ≤ 2 + 龙虎榜 ≤ 2）。
   - 第 2 层（确信度分档 × 单笔 2.4% 净值风险预算 ATR 反比定仓）：
     S 档基准上限 25%，A 档基准上限 20%；`w_vol = min(base_w, 0.024 / max(0.08, 1.6 * atr14_pct))`。
   - 第 3 层（集中度去重、流动性参与率上限与四因子动态滑点）：
     同股不重仓、同日同题材限新开 1 槽；100 股整手向下取整；
     拒绝固定低估滑点，采用「最小报价价差(tick) + 开盘抢筹/尾盘炸板漂移 + ATR波动扩差 + 平方根成交参与率冲击」
     + 实时五档盘口逐档吃单（`sweep_order_book`）+ 保护限价单（越界踏空不虚计成交）+ 执行窗口 ≤10% 参与率上限。
   - 第 4 层（账户动态回撤熔断）：距峰值净值回撤 ≤ -8.0% 自动半仓（×0.50）；≤ -15.0% 自动四分之一仓（×0.25）。
2. 五时点竞价与盘中实时决策状态机（接入 `event_forecast.yml`、`market_daily.yml` 与 Cloudflare Worker 5s L1 盘口）：
   - ① 盘后备单（`stage_from_published`）：锁定候选单、09:25 竞价窗口、保护限价规则及交叉排雷后的 `watch_queue`。
   - ② 09:25–09:29 竞价定型决策：读取 09:25 锁定开盘价、竞价成交额、五档委买委卖与同批共振，提交保护限价单或纪律撤单。
   - ③ 09:30–09:35 首分钟连续竞价撮合：结合腾讯 `m1`（`09:30` 独立竞价根 + `09:31` 连续首分钟根）与 L1 卖一~卖五盘口完成真实撮合（防延迟启动偷看后市价格）。
   - ④ 09:40+ 盘中双 5m 分时核验：刷新持仓实时盯市，并联动 `intraday_5m_latest.json` 更新 `watch_queue` 分时点火/承接判定。
   - ⑤ 14:52 尾盘连续竞价平仓 + 15:06 日终归档：对已满 T+1 持仓在收盘竞价前按买一~买五深度与动态滑点执行 `X2` / `Wave_Close` 平仓；尾盘跌停封死零买盘时严格锁仓顺延（绝不虚构跌停板卖出）。
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import requests

from .auction_gate import (
    bare_code,
    board_limit_pct,
    fetch_tencent_quotes,
    parse_quote_dt,
    to_prefixed,
)
from .trading_calendar import cn_sessions

CN = ZoneInfo("Asia/Shanghai")
SCHEMA = "paper_account.v1"
DEFAULT_SEED_PATH = Path(__file__).resolve().parents[2] / "data" / "market" / "paper_account_seed.json"

INIT_CAPITAL = 1_000_000.0
FEE_RATE = 0.00025      # 万 2.5 佣金
MIN_FEE = 5.0           # 单笔最低 5 元佣金
STAMP_TAX = 0.0005      # 卖出万 5 印花税
TRANSFER_FEE_RATE = 0.00001  # 中国结算双边十万分之一过户费 (0.001%)
SLIP_EST_BASE = 0.0030  # 定仓预算预留 30bp 基准滑点缓冲（实际撮合走四因子+五档动态滑点）
MAX_SLOTS = 4
RISK_BUDGET_PER_TRADE = 0.024  # 单笔最大净值风险预算 2.4%
MAX_WINDOW_PARTICIPATION = 0.10  # 单笔最多吃掉执行窗口 10% 真实成交额
RISK_FREE_ANNUAL = 0.020       # 年化无风险利率基准 2.0%（消除空仓现金期零利率毛夏普虚高）
FIVE_YEAR_BENCHMARK_TRADE_SHARPE = 1.03  # 2022–2026 全5年76笔逐笔年化基准夏普
AUCTION_FACTOR_MIN_SAMPLES = 60  # 09:20–09:25 竞价因子攒满 60 样本前仅作前瞻记录，满 60 后升级核心门控
DEFAULT_WORKER_EDGE_URL = "https://lppl-stock-query.careypang.workers.dev"

AUCTION_FACTOR_COLS = [
    "trade_date",
    "code",
    "n_frames",
    "early_peak_pct",
    "final_open_pct",
    "trial_cancel_ratio_0920",
    "late_90s_bid_slope_pct",
    "late_90s_px_slope_pct",
    "final_bid_depth_yuan",
    "signal",
    "recorded_at",
]

SEAL_DECAY_COLS = [
    "trade_date",
    "code",
    "name",
    "triggered_at",
    "seal_yuan",
    "amount_yuan",
    "seal_to_turnover_pct",
    "drop_step1_pct",
    "drop_step2_pct",
    "shadow_lock_px",
]

TENCENT_KLINE_HOSTS = (
    "https://proxy.finance.qq.com/ifzqgtimg",
    "https://ifzq.gtimg.cn",
    "https://web.ifzq.gtimg.cn",
)

LEDGER_COLS = [
    "trade_id",
    "mode",
    "code",
    "name",
    "track",
    "tier",
    "sig_date",
    "signal_time",
    "entry_date",
    "entry_time",
    "exit_date",
    "exit_signal_time",
    "exit_time",
    "exit_trigger_type",
    "hold_days",
    "qty",
    "entry_px",
    "entry_fill",
    "prot_limit_px",
    "buy_slip_bps",
    "exit_px",
    "exit_fill",
    "sell_slip_bps",
    "commission_yuan",
    "stamp_tax_yuan",
    "transfer_fee_yuan",
    "fees_yuan",
    "pnl_yuan",
    "ret_pct",
    "weight_pct",
    "part_pct",
    "sizing_note",
    "entry_reason",
    "exit_reason",
]

DELIVERY_COLS = [
    "fill_id",
    "trade_id",
    "datetime",
    "trigger_time",
    "code",
    "name",
    "track",
    "tier",
    "side",
    "action",
    "order_px",
    "ref_px",
    "fill_px",
    "slip_bps",
    "qty",
    "gross_yuan",
    "commission_yuan",
    "stamp_tax_yuan",
    "transfer_fee_yuan",
    "fees_yuan",
    "net_cash_flow",
    "cash_after",
    "realized_pnl_yuan",
    "realized_ret_pct",
    "note",
]

NAV_COLS = [
    "date",
    "mode",
    "equity",
    "cash",
    "pos_val",
    "exposure_pct",
    "n_pos",
    "nav",
    "dd_pct",
    "hs300_nav",
]

DECISION_PIPELINE_SPEC = [
    {
        "step": "① 盘后备单 (17:30/22:02)",
        "feed": "daily_review + lhb_seats + event_forecast",
        "action": "四层定仓锁定候选、昨涨停基准池与题材总龙头映射，红橙灯交叉排雷",
    },
    {
        "step": "② 竞价轨迹与温度 (09:21–09:29)",
        "feed": "09:21/09:25 双帧五档深度 + 昨涨停池 09:25 竞价溢价温度计",
        "action": "识别 09:20 诱多撤单；昨涨停接力骤冷时对非逆势(<+1.5%)A档自动半仓节流，S档与逆势高开满额保留",
    },
    {
        "step": "③ 首分撮合 (09:30–09:35)",
        "feed": "L1 五档深度 + 腾讯 m1(09:30/09:31) + getMingxiV2 逐笔主动流 OFI",
        "action": "盘口毒化否决(WOBI_5≤-0.60且外盘<32%)；水下A档 60%首仓+40%分时确认，S档/强势全额快进",
    },
    {
        "step": "④ 盘中联动巡检 (09:42–14:30)",
        "feed": "实时 L1 累计 VWAP + 涨停买一封单留存率/封成比 + 同题材高标联动",
        "action": "监控涨停封单骤减(>75%)预警；同题材高标炸板跳水时收紧跟风反核线，T+2无垫破VWAP实时截亏",
    },
    {
        "step": "⑤ 尾盘平仓与结算 (14:52/15:06)",
        "feed": "14:52 L1 买一~买五深度 + 15:00 收盘快照",
        "action": "有盈利垫/T+1封板波段严禁盘中洗出，统一在 14:52 按 X2 / Wave_Close 扫买盘平仓（封跌停零买盘顺延）",
    },
]

POSITION_RULES_SPEC = {
    "base_capital": INIT_CAPITAL,
    "lot_size": 100,
    "fee_desc": "佣金万2.5（最低5元）+ 卖出印花税万5 + 双边十万分之1过户费 + 五档/四因子动态滑点（V4实测买均27.6bp、卖均37.6bp，双边综合摩擦75.2bp）",
    "t1_rule": "严格 A 股 T+1 锁仓；09:25 一字或秒冲越保护限价不虚计成交；09:25 接力骤冷对非逆势A档自动半仓节流；T+2无封板垫破VWAP盘中反核；尾盘封跌停强制顺延。",
    "layers": [
        {
            "layer": "第 1 层 · 盘后制度闸门 + 09:25 昨涨停接力温度计",
            "detail": "盘后G1退潮/炸板≥40%硬停手，高潮≤40%，缩量≤50%，常态≤80%；次日09:25若昨涨停池均开≤-0.45%或核按钮≥15%，对非逆势(<+1.5%)A档自动×0.50半仓节流（S档与≥+1.5%逆势真卡位不缩仓）。",
        },
        {
            "layer": "第 2 层 · 确信度分档 × 2.4% ATR 波动率反比定仓",
            "detail": "S档(L-R9高效用P82/榜共振、彩田双马甲合体/单席≥5000万)上限25%；A档(标准L-R9/LHB-R3)上限20%；取 min(档位上限, 2.4% ÷ 预估尾亏1.6×ATR14%)，高波妖股自动缩仓。",
        },
        {
            "layer": "第 3 层 · 竞价轨迹(09:21→09:25)、WOBI_5/OFI 盘口与封单联动反核",
            "detail": "09:21→09:25 诱多撤单(>65%)自动缩仓警示；WOBI_5/OFI 极度毒化硬否决；水下A档拆 60%@09:30+40%@09:40站VWAP；盘中监控涨停封成比/封单留存率，同题材高标跳水收紧跟风反核阈值。",
        },
        {
            "layer": "第 4 层 · 账户动态回撤阶梯熔断",
            "detail": "距历史最高净值峰值回撤达 -8.0% 自动切入半仓防守(新开×0.50)；回撤达 -15.0% 切入四分之一仓恢复态(×0.25)，收复至 -8.0% 以内解锁标准仓位。",
        },
    ],
}

WOBI_DECAY_WEIGHTS = (1.0, 0.6065, 0.3679, 0.2231, 0.1353)


def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def round_tick(px: float) -> float:
    return round(float(px) + 1e-9, 2)


def is_trading_day(day_iso: str) -> bool:
    try:
        return len(cn_sessions(day_iso, day_iso)) > 0
    except Exception:
        return False


def parse_tencent_m1(payload: dict[str, Any], symbol: str, trade_date: str | None = None) -> dict[str, dict[str, Any]]:
    """解析腾讯 1 分钟线，精准分离 `09:30`（独立集合竞价撮合根）与 `09:31`（连续竞价首分钟根）。"""
    if not isinstance(payload, dict):
        return {}
    node = (payload.get("data") or {}).get(symbol)
    if not isinstance(node, dict) or not isinstance(node.get("m1"), list):
        return {}
    c6 = bare_code(symbol)
    lot_mult = 1.0 if c6.startswith(("688", "689")) else 100.0
    out: dict[str, dict[str, Any]] = {}
    for item in node["m1"]:
        if not isinstance(item, list) or len(item) < 6:
            continue
        stamp = str(item[0] or "").strip()
        if not re.fullmatch(r"\d{12}", stamp):
            continue
        d_part = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}"
        hm_part = f"{stamp[8:10]}:{stamp[10:12]}"
        if trade_date and d_part != trade_date:
            continue
        try:
            op, cl, hi, lo, vol_raw = (
                float(item[1]),
                float(item[2]),
                float(item[3]),
                float(item[4]),
                float(item[5]),
            )
        except (TypeError, ValueError):
            continue
        if cl <= 0 or lo <= 0 or hi < lo or vol_raw < 0:
            continue
        vol_shares = vol_raw * lot_mult
        typ_px = (op + hi + lo + cl) / 4.0
        out[hm_part] = {
            "date": d_part,
            "time": hm_part,
            "open": round(op, 4),
            "high": round(hi, 4),
            "low": round(lo, 4),
            "close": round(cl, 4),
            "volume_shares": round(vol_shares, 2),
            "amount_yuan": round(vol_shares * typ_px, 2),
        }
    return out


def fetch_live_1m_bars(code: str, trade_date: str, datalen: int = 250, timeout: int = 5) -> dict[str, dict[str, Any]]:
    """三域名轮换拉取腾讯 `m1` 分钟线（优先 proxy.finance.qq.com），用于还原精确 09:25 竞价量与 09:31 首分撮合。"""
    sym = to_prefixed(code)
    if not sym or sym.startswith("bj"):
        return {}
    for host in TENCENT_KLINE_HOSTS:
        try:
            resp = requests.get(
                f"{host}/appstock/app/kline/mkline",
                params={"param": f"{sym},m1,,{min(320, max(30, datalen))}"},
                headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"},
                timeout=timeout,
            )
            if resp.status_code == 200 and resp.text.strip():
                parsed = parse_tencent_m1(resp.json(), sym, trade_date=trade_date)
                if parsed:
                    return parsed
        except (requests.RequestException, ValueError):
            continue
    return {}


def compute_micro_price_and_wobi5(
    bids: list[list[float]] | None,
    asks: list[list[float]] | None,
) -> dict[str, Any]:
    """计算 Stoikov (2018) 一档微观公允价 (Micro-Price) 与五档指数衰减订单簿失衡度 WOBI_5 ∈ [-1, +1]。"""
    valid_bids = [
        (float(lv[0]), float(lv[1]))
        for lv in (bids or [])
        if isinstance(lv, (list, tuple)) and len(lv) >= 2 and (_num(lv[0]) or 0) > 0 and (_num(lv[1]) or 0) > 0
    ]
    valid_asks = [
        (float(lv[0]), float(lv[1]))
        for lv in (asks or [])
        if isinstance(lv, (list, tuple)) and len(lv) >= 2 and (_num(lv[0]) or 0) > 0 and (_num(lv[1]) or 0) > 0
    ]
    w_bid = sum(WOBI_DECAY_WEIGHTS[i] * q for i, (_, q) in enumerate(valid_bids[:5]))
    w_ask = sum(WOBI_DECAY_WEIGHTS[i] * q for i, (_, q) in enumerate(valid_asks[:5]))
    if w_bid + w_ask > 0:
        wobi5 = round((w_bid - w_ask) / (w_bid + w_ask), 4)
    else:
        wobi5 = 0.0

    mid_px = None
    micro_px = None
    micro_drift_bps = 0.0
    if valid_bids and valid_asks:
        pb1, qb1 = valid_bids[0]
        pa1, qa1 = valid_asks[0]
        mid_px = round((pb1 + pa1) / 2.0, 4)
        if qb1 + qa1 > 0 and mid_px > 0:
            imb1 = qb1 / (qb1 + qa1)
            micro_raw = imb1 * pa1 + (1.0 - imb1) * pb1
            micro_px = round(micro_raw, 4)
            micro_drift_bps = round((micro_raw / mid_px - 1.0) * 10000.0, 2)
    elif valid_bids and not valid_asks:
        mid_px = micro_px = round(valid_bids[0][0], 4)
    elif valid_asks and not valid_bids:
        mid_px = micro_px = round(valid_asks[0][0], 4)

    return {
        "mid_px": mid_px,
        "micro_px": micro_px,
        "micro_drift_bps": micro_drift_bps,
        "wobi5": wobi5,
    }


def parse_mingxi_ticks(raw_data: str) -> dict[str, Any]:
    """解析腾讯 `getMingxiV2` 3 秒逐笔成交明细，计算 Cont-Kukanov-Stoikov 签名主动订单流 OFI 与外盘主动买占比。"""
    if not isinstance(raw_data, str) or not raw_data.strip():
        return {"n_ticks": 0, "buy_amt": 0.0, "sell_amt": 0.0, "tick_ofi": None, "active_buy_ratio": None}
    buy_amt = 0.0
    sell_amt = 0.0
    neutral_amt = 0.0
    n_ticks = 0
    for seg in raw_data.split("|"):
        parts = seg.strip().split("/")
        if len(parts) < 7:
            continue
        amt = _num(parts[5])
        side = parts[6].strip().upper()
        if amt is None or amt < 0:
            continue
        n_ticks += 1
        if side == "B":
            buy_amt += amt
        elif side == "S":
            sell_amt += amt
        else:
            neutral_amt += amt
    dir_tot = buy_amt + sell_amt
    return {
        "n_ticks": n_ticks,
        "buy_amt": round(buy_amt, 2),
        "sell_amt": round(sell_amt, 2),
        "neutral_amt": round(neutral_amt, 2),
        "tick_ofi": round((buy_amt - sell_amt) / dir_tot, 4) if dir_tot > 0 else None,
        "active_buy_ratio": round(buy_amt / dir_tot, 4) if dir_tot > 0 else None,
    }


def fetch_recent_ticks_ofi(code: str, limit: int = 80, timeout: int = 4) -> dict[str, Any]:
    """拉取腾讯最新 N 笔 3 秒逐笔成交明细（`getMingxiV2`），失败时静默降级至 L1 内外盘。"""
    sym = to_prefixed(code)
    if not sym or sym.startswith("bj"):
        return {}
    for host in ("https://ifzq.gtimg.cn", "https://web.ifzq.gtimg.cn", "https://proxy.finance.qq.com/ifzqgtimg"):
        try:
            resp = requests.get(
                f"{host}/appstock/app/kline/getMingxiV2",
                params={"code": sym, "start": 0, "limit": min(120, max(20, limit)), "direction": 1},
                headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"},
                timeout=timeout,
            )
            if resp.status_code == 200 and resp.text.strip():
                node = resp.json()
                raw_str = (((node.get("data") or {}).get("data")) if isinstance(node, dict) else None)
                if isinstance(raw_str, str) and raw_str:
                    parsed = parse_mingxi_ticks(raw_str)
                    if parsed.get("n_ticks", 0) > 0:
                        return parsed
        except (requests.RequestException, ValueError):
            continue
    return {}


def compute_quote_microstructure(
    q: dict[str, Any] | None,
    code: str = "",
    tick_metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """融合实时 L1 五档盘口、内外盘与逐笔明细，输出 `micro_px`、`wobi5`、`active_buy_ratio` 与当日累计 `cum_vwap`。"""
    if not isinstance(q, dict):
        return {"mid_px": None, "micro_px": None, "micro_drift_bps": 0.0, "wobi5": 0.0, "active_buy_ratio": None, "ofi": None, "cum_vwap": None}
    bm = compute_micro_price_and_wobi5(q.get("bids"), q.get("asks"))
    active_buy = _num((tick_metrics or {}).get("active_buy_ratio"))
    ofi = _num((tick_metrics or {}).get("tick_ofi"))
    if active_buy is None:
        outer = _num(q.get("outer_lots"))
        inner = _num(q.get("inner_lots"))
        if outer is not None and inner is not None and (outer + inner) > 0:
            active_buy = round(outer / (outer + inner), 4)
            ofi = round((outer - inner) / (outer + inner), 4)

    c6 = bare_code(code)
    lot_shares = 1.0 if c6.startswith(("688", "689")) else 100.0
    amt_y = _num(q.get("amount_yuan"))
    vol_lots = _num(q.get("volume_lots"))
    cum_vwap = None
    if amt_y and vol_lots and amt_y > 0 and vol_lots > 0:
        vw = amt_y / (vol_lots * lot_shares)
        px_ref = _num(q.get("price")) or _num(q.get("open"))
        if px_ref and 0.5 * px_ref <= vw <= 1.5 * px_ref:
            cum_vwap = round(vw, 4)
    return {
        **bm,
        "active_buy_ratio": active_buy,
        "ofi": ofi,
        "cum_vwap": cum_vwap,
    }


def sweep_order_book(
    side: str,
    levels: list[list[float]] | None,
    desired_shares: int,
    limit_px: float | None = None,
) -> dict[str, Any]:
    """在实时五档委买/委卖盘口上逐档吃单，返回盘口内可成交股数、加权均价与剩余未吃满股数。"""
    if not levels or desired_shares < 100:
        return {"swept_shares": 0, "vwap": None, "levels_used": 0, "last_px": None, "residual_shares": desired_shares}
    rem = int(desired_shares)
    cost = 0.0
    swept = 0
    used = 0
    last_lv_px = None
    for lv in levels:
        if not isinstance(lv, (list, tuple)) or len(lv) < 2:
            continue
        px = _num(lv[0])
        lots = _num(lv[1])
        if px is None or px <= 0 or lots is None or lots <= 0:
            continue
        if side == "buy" and limit_px is not None and px > limit_px + 1e-6:
            break
        if side == "sell" and limit_px is not None and px < limit_px - 1e-6:
            break
        avail_shares = int(math.floor(lots)) * 100
        if avail_shares < 100:
            continue
        take = min(rem, avail_shares)
        take = (take // 100) * 100
        if take < 100:
            break
        cost += take * px
        swept += take
        rem -= take
        used += 1
        last_lv_px = px
        if rem < 100:
            break
    return {
        "swept_shares": swept,
        "vwap": round(cost / swept, 4) if swept > 0 else None,
        "levels_used": used,
        "last_px": last_lv_px,
        "residual_shares": max(0, desired_shares - swept),
    }


def compute_protection_limit(track: str, trigger_px: float, pre_px: float, up_px: float) -> float:
    """计算买入保护限价（精确到 0.01 元最小报价单位，且绝不触碰涨停封板价）。"""
    if track == "L-R9_Clean":
        raw = min(up_px - 0.01, round_tick(trigger_px * 1.016), round_tick(pre_px * 1.078))
    else:
        raw = min(up_px - 0.01, round_tick(trigger_px * 1.014))
    return round_tick(max(min(trigger_px, up_px), raw))


def simulate_buy_execution(
    *,
    track: str,
    open_px: float,
    pre_px: float,
    up_px: float,
    desired_yuan: float,
    atr14_pct: float | None = None,
    high_px: float | None = None,
    low_px: float | None = None,
    close_px: float | None = None,
    day_amount_yuan: float | None = None,
    prev_amount_yuan: float | None = None,
    auction_amount_yuan: float | None = None,
    m1_0931: dict[str, Any] | None = None,
    asks: list[list[float]] | None = None,
    bids: list[list[float]] | None = None,
    wobi5: float | None = None,
    active_buy_ratio: float | None = None,
) -> dict[str, Any]:
    """真实情景买入模拟：融合保护限价单、Stoikov微观价/WOBI_5毒化否决、五档盘口扫单、09:31首分K线与四因子动态滑点。"""
    atr_p = max(0.025, _num(atr14_pct) or 0.055)
    open_pct = (open_px / pre_px - 1.0) * 100.0
    prot_px = compute_protection_limit(track, open_px, pre_px, up_px)
    bm = compute_micro_price_and_wobi5(bids, asks)
    eff_wobi5 = _num(wobi5) if _num(wobi5) is not None else bm["wobi5"]
    eff_abr = _num(active_buy_ratio)

    # 0. 盘口微观结构毒化否决（仅在有实盘连续竞价五档挂单且非强势高开时拦截极端卖墙倾泻）
    if (
        asks
        and open_pct < 2.0
        and eff_wobi5 is not None
        and eff_wobi5 <= -0.60
        and eff_abr is not None
        and eff_abr < 0.32
    ):
        return {
            "filled": False,
            "toxicity_veto": True,
            "reason": f"盘口微观结构毒化否决：五档卖压失衡 WOBI_5={eff_wobi5:+.2f} (≤-0.60) 且主动买占比 {eff_abr * 100:.1f}% (<32%)，放弃接刀",
        }

    # 1. 竞价成交额真实性门控（当有实测竞价额时校验枯竭或巨量透支）
    auc_amt = _num(auction_amount_yuan)
    prev_amt = _num(prev_amount_yuan) or 0.0
    day_amt = _num(day_amount_yuan) or 0.0
    if auc_amt is not None and auc_amt > 0:
        if auc_amt < 1.5e6:
            return {"filled": False, "reason": f"09:25 竞价成交仅 {auc_amt / 1e4:.0f}万 (<150万)，流动性过薄撤单"}
        if prev_amt > 0 and open_pct >= 4.0 and (auc_amt / prev_amt) > 0.28:
            return {
                "filled": False,
                "reason": f"09:25 竞价爆量 {auc_amt / 1e4:.0f}万（占昨全天 {auc_amt / prev_amt * 100:.1f}%>28%），防高开兑现撤单",
            }
    elif day_amt > 0:
        win_share_est = 0.045 if track == "L-R9_Clean" else 0.032
        auc_proxy = day_amt * win_share_est * 0.42
        if prev_amt > 0 and open_pct >= 4.0 and (auc_proxy / prev_amt) > 0.28:
            return {"filled": False, "reason": "竞价爆量透支（预估竞价>昨全天28%），防高开核按钮撤单"}
        if day_amt < 4.0e7:
            return {"filled": False, "reason": "当日流动性不足（全天成交<4000万），放弃参与"}

    # 2. 若有实盘五档盘口且卖盘全空（涨停封死零卖一）
    if asks is not None and len(asks) == 0 and open_px >= up_px - 0.02:
        return {"filled": False, "reason": "卖盘五档挂单为 0（涨停封死），无法买入撤单"}

    # 3. 若有 09:31 首分钟连续竞价 K 线，校验是否开盘直接跳空越过保护限价
    if isinstance(m1_0931, dict) and (_num(m1_0931.get("low")) or 0) > prot_px + 1e-4:
        return {
            "filled": False,
            "reason": f"09:30 连续竞价最低价 {m1_0931['low']:.2f}元 跳空越过保护限价 {prot_px:.2f}元，踏空撤单",
        }

    # 4. 计算执行窗口有效流动性与 10% 参与率上限
    if isinstance(m1_0931, dict) and (_num(m1_0931.get("amount_yuan")) or 0) > 0:
        win_amt = float(m1_0931["amount_yuan"]) + (auc_amt or 0.0) * 0.35
    elif auc_amt is not None and auc_amt > 0:
        win_amt = max(2.5e6, auc_amt * 2.4)
    elif day_amt > 0:
        win_amt = max(1.5e6, day_amt * (0.045 if track == "L-R9_Clean" else 0.032))
    else:
        win_amt = 2.0e7

    lo = _num(low_px) or (float(m1_0931["low"]) if isinstance(m1_0931, dict) and _num(m1_0931.get("low")) else open_px)
    cl = _num(close_px) or open_px
    no_dip_rocket = (lo >= open_px - 0.01) and (cl >= up_px - 0.01)

    max_part = 0.04 if (no_dip_rocket and open_pct >= 4.5) else MAX_WINDOW_PARTICIPATION
    cap_yuan = win_amt * max_part
    exec_budget = min(float(desired_yuan), cap_yuan)
    part_ratio = min(max_part, exec_budget / max(1.0, win_amt))

    # 5. 四因子状态依赖动态滑点（最小价差 + 抢筹漂移 + 波动扩差 + √参与率冲击）
    base_px = max(open_px, float(m1_0931["open"])) if (isinstance(m1_0931, dict) and _num(m1_0931.get("open"))) else open_px
    tick_bps = max(5.0, (0.01 / max(0.5, base_px)) * 10000.0)
    if track == "L-R9_Clean":
        urgency_bps = 10.0 + 3.0 * max(0.0, open_pct) + (18.0 if no_dip_rocket else 0.0)
    else:
        urgency_bps = (6.0 + 2.0 * open_pct) if open_pct > 1.5 else (4.0 + (10.0 if no_dip_rocket else 0.0))
    vol_bps = 120.0 * max(0.0, atr_p - 0.04)
    impact_bps = 85.0 * math.sqrt(max(0.0, part_ratio)) * (max(0.03, atr_p) / 0.05)
    model_bps = min(135.0, max(8.0, tick_bps + urgency_bps + vol_bps + impact_bps))
    model_fill = base_px * (1.0 + model_bps / 10000.0)

    if model_fill > prot_px and no_dip_rocket and not asks:
        return {
            "filled": False,
            "reason": f"09:30 开盘抢筹秒冲越过保护限价 {prot_px:.2f}元（预估冲击价 {model_fill:.2f}），踏空撤单",
        }

    # 6. 若存在实时五档卖盘 asks，优先在五档卖盘上逐档扫单，剩余部分叠加上冲击模型
    est_shares = int(math.floor(exec_budget / (base_px * (1.0 + FEE_RATE)) / 100.0)) * 100
    exec_source = "model_4factor"
    if asks and est_shares >= 100:
        sw = sweep_order_book("buy", asks, est_shares, limit_px=prot_px)
        if sw["swept_shares"] > 0 and sw["vwap"] is not None:
            exec_source = f"L1_book_{sw['levels_used']}lv"
            if sw["residual_shares"] < 100:
                # 叠加半档延迟排队滑点（约 0.5 tick）
                raw_fill = max(sw["vwap"], base_px) + 0.005
            else:
                tail_px = max(sw["last_px"] or model_fill, model_fill)
                raw_fill = (sw["swept_shares"] * sw["vwap"] + sw["residual_shares"] * tail_px) / est_shares
        else:
            return {"filled": False, "reason": f"实时卖一价高于保护限价 {prot_px:.2f}元，保护撤单"}
    else:
        raw_fill = model_fill

    fill_px = min(prot_px, raw_fill)
    fill_px = max(open_px, fill_px)
    qty = int(math.floor(exec_budget / (fill_px * (1.0 + FEE_RATE)) / 100.0)) * 100
    if qty < 100:
        return {"filled": False, "reason": "流动性参与率上限约束下可买不足 1 手（100股）"}

    realized_bps = (fill_px / open_px - 1.0) * 10000.0
    partial = exec_budget < float(desired_yuan) * 0.92
    return {
        "filled": True,
        "fill_px": round(fill_px, 4),
        "prot_limit_px": prot_px,
        "qty": qty,
        "exec_budget": round(qty * fill_px, 2),
        "partial": partial,
        "part_pct": round(part_ratio * 100.0, 2),
        "slip_bps": round(max(0.0, realized_bps), 1),
        "exec_source": exec_source,
        "micro_px": bm["micro_px"],
        "wobi5": eff_wobi5,
        "breakdown": {
            "tick_bps": round(tick_bps, 1),
            "urgency_bps": round(urgency_bps, 1),
            "vol_bps": round(vol_bps, 1),
            "impact_bps": round(impact_bps, 1),
        },
    }


def simulate_sell_execution(
    *,
    ref_px: float,
    pre_px: float,
    dn_px: float,
    qty: int,
    atr14_pct: float | None = None,
    high_px: float | None = None,
    low_px: float | None = None,
    day_amount_yuan: float | None = None,
    bids: list[list[float]] | None = None,
) -> dict[str, Any]:
    """真实情景卖出模拟：严禁尾盘封跌停虚构卖出，支持实时买一~买五扫单与炸板/深跌非对称抽梯滑点。"""
    no_bids = bids is not None and len(bids) == 0
    if ref_px <= dn_px + 0.01 and (bids is None or no_bids):
        return {
            "filled": False,
            "locked_limit_down": True,
            "reason": f"跌停封死（{ref_px:.2f}元 · 买盘挂单为0），当日无法平仓顺延下一交易日",
        }

    atr_p = max(0.025, _num(atr14_pct) or 0.055)
    hi = _num(high_px) or ref_px
    day_amt = _num(day_amount_yuan) or 0.0
    notional = float(qty) * ref_px
    est_tail_amt = max(2.0e6, day_amt * 0.045) if day_amt > 0 else 2.5e7
    part_ratio = min(0.15, notional / max(1.0, est_tail_amt))

    tick_bps = max(5.0, (0.01 / max(0.5, ref_px)) * 10000.0)
    upper_drop = (hi - ref_px) / max(0.01, pre_px)
    day_ret = ref_px / max(0.01, pre_px) - 1.0
    panic_bps = 5.0
    if upper_drop >= 0.05:
        panic_bps += 16.0  # 炸板/大幅冲高回落买盘抽梯
    if day_ret <= -0.06:
        panic_bps += 18.0  # 深跌恐慌尾盘冲击
    vol_bps = 100.0 * max(0.0, atr_p - 0.04)
    impact_bps = 80.0 * math.sqrt(max(0.0, part_ratio)) * (max(0.03, atr_p) / 0.05)

    total_bps = min(140.0, max(8.0, tick_bps + panic_bps + vol_bps + impact_bps))
    model_sell = ref_px * (1.0 - total_bps / 10000.0)

    exec_source = "model_4factor"
    if bids:
        sw = sweep_order_book("sell", bids, qty, limit_px=dn_px)
        if sw["swept_shares"] > 0 and sw["vwap"] is not None:
            exec_source = f"L1_book_{sw['levels_used']}lv"
            if sw["residual_shares"] < 100:
                raw_sell = min(sw["vwap"], ref_px) - 0.005
            else:
                tail_px = min(sw["last_px"] or model_sell, model_sell)
                raw_sell = (sw["swept_shares"] * sw["vwap"] + sw["residual_shares"] * tail_px) / qty
        else:
            raw_sell = model_sell
    else:
        raw_sell = model_sell

    # 严禁用当日最低价 lo 向上截断卖出成交价（否则在破日内新低 lo == ref_px 触发盘中止损时会出现 0.0bp 假滑点）
    fill_px = max(dn_px, raw_sell)
    fill_px = min(ref_px, fill_px)
    realized_bps = (1.0 - fill_px / ref_px) * 10000.0
    return {
        "filled": True,
        "fill_px": round(fill_px, 4),
        "slip_bps": round(max(0.0, realized_bps), 1),
        "part_pct": round(part_ratio * 100.0, 2),
        "exec_source": exec_source,
    }


def classify_regime_budget(
    *,
    regime_blocked: bool = False,
    early_brake: bool = False,
    bomb_rate: float | None = None,
    breadth: float | None = None,
    amount_yuan: float | None = None,
) -> dict[str, Any]:
    """第 1 层：根据截至信号日收盘的客观市场状态输出下一交易日总敞口上限与单笔缩放系数。"""
    zb = _num(bomb_rate)
    br = _num(breadth)
    amt = _num(amount_yuan)

    if regime_blocked or early_brake or (zb is not None and zb >= 0.40):
        reasons = []
        if regime_blocked:
            reasons.append("触发 G1 退潮硬停手")
        if early_brake or (zb is not None and zb >= 0.40):
            reasons.append(f"前日炸板率 {(zb or 0.40) * 100:.1f}% ≥ 40%")
        return {
            "state": "halted",
            "label": "退潮/高炸板硬停手（禁开新仓 0%）",
            "max_exposure": 0.0,
            "mult": 0.0,
            "reason": "；".join(reasons) or "市场退潮门控拦截",
        }
    if br is not None and br >= 0.80:
        return {
            "state": "climax_cap",
            "label": "普涨高潮控仓（总敞口 ≤ 40% · 单笔 ×0.80）",
            "max_exposure": 0.40,
            "mult": 0.80,
            "reason": f"前日红盘占比 {br * 100:.1f}% ≥ 80% 处于情绪高潮，压缩隔日追高总敞口防集体分歧",
        }
    if (br is not None and br < 0.40) or (amt is not None and 0 < amt < 8.5e11):
        why = (
            f"红盘占比 {br * 100:.1f}% < 40%"
            if (br is not None and br < 0.40)
            else f"成交额 {(amt or 0) / 1e8:.0f} 亿 < 8500 亿"
        )
        return {
            "state": "cautious_cap",
            "label": "冰点/缩量谨慎档（总敞口 ≤ 50% · 单笔 ×0.75）",
            "max_exposure": 0.50,
            "mult": 0.75,
            "reason": f"{why}，降低总敞口与单笔头寸",
        }
    return {
        "state": "normal_active",
        "label": "常态活跃档（总敞口 ≤ 80% · 恒留 ≥20% 现金垫）",
        "max_exposure": 0.80,
        "mult": 1.00,
        "reason": "市场非退潮且流动性充沛，执行标准双核四槽风控预算",
    }


def compute_position_plan(
    *,
    equity: float,
    cash: float,
    current_invested: float,
    current_dd_pct: float,
    n_open_positions: int,
    tier: str,
    ref_price: float,
    atr14_pct: float | None = None,
    regime_budget: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """第 1–4 层联合定仓计算：返回目标权重、预算金额、整手股数与定仓依据说明。"""
    eq = max(1.0, float(equity))
    avail_cash = max(0.0, float(cash))
    rb = regime_budget or {"state": "normal_active", "label": "常态活跃档", "max_exposure": 0.80, "mult": 1.0}

    if rb["max_exposure"] <= 0.0 or rb["mult"] <= 0.0:
        return {
            "allowed": False,
            "target_weight_pct": 0.0,
            "budget_yuan": 0.0,
            "est_qty": 0,
            "sizing_note": f"禁开新仓：{rb.get('label', '退潮停手')}",
        }
    if n_open_positions >= MAX_SLOTS:
        return {
            "allowed": False,
            "target_weight_pct": 0.0,
            "budget_yuan": 0.0,
            "est_qty": 0,
            "sizing_note": f"组合已满 {MAX_SLOTS} 槽上限",
        }

    dd = float(current_dd_pct or 0.0)
    dd_mult = 0.25 if dd <= -15.0 else (0.50 if dd <= -8.0 else 1.0)
    base_w = 0.25 if str(tier).upper() == "S" else 0.20

    atr_p = _num(atr14_pct)
    if atr_p is None or atr_p <= 0:
        atr_p = 0.055
    est_tail_risk = max(0.08, 1.6 * atr_p)
    vol_cap_w = min(base_w, RISK_BUDGET_PER_TRADE / est_tail_risk)
    raw_w = vol_cap_w * float(rb["mult"]) * dd_mult

    rem_cap_w = max(0.0, float(rb["max_exposure"]) - max(0.0, float(current_invested)) / eq)
    final_w = min(raw_w, rem_cap_w)
    budget = min(max(0.0, avail_cash - 2000.0), eq * final_w)

    px = max(0.01, float(ref_price or 0.0))
    fill_est = px * (1.0 + SLIP_EST_BASE)
    qty = int(math.floor(budget / (fill_est * (1.0 + FEE_RATE)) / 100.0)) * 100
    if qty < 100:
        return {
            "allowed": False,
            "target_weight_pct": 0.0,
            "budget_yuan": 0.0,
            "est_qty": 0,
            "sizing_note": "剩余风险敞口或可用现金不足 1 手（100股）",
        }

    actual_gross = qty * fill_est
    actual_w_pct = round(actual_gross / eq * 100.0, 1)
    dd_tag = " · 触发回撤减仓" if dd_mult < 1.0 else ""
    note = (
        f"{str(tier).upper()}档上限{int(base_w * 100)}% × ATR风控(预估波幅{atr_p * 100:.1f}%) "
        f"→ 拟配 {actual_w_pct:.1f}%（{rb.get('label', '').split('（')[0]}{dd_tag}）"
    )
    return {
        "allowed": True,
        "target_weight_pct": actual_w_pct,
        "budget_yuan": round(eq * final_w, 2),
        "est_qty": qty,
        "dd_mult": dd_mult,
        "regime_mult": float(rb["mult"]),
        "sizing_note": note,
    }


def recompute_summary(state: dict[str, Any]) -> dict[str, Any]:
    """根据 nav_series、closed_trades 与当前现金/持仓重算账户核心绩效与真实滑点摩擦统计。"""
    init_cap = float(state.get("init_capital") or INIT_CAPITAL)
    nav_rows = state.get("nav_series") or []
    closed = state.get("closed_trades") or []
    open_pos = state.get("open_positions") or []
    cash = float(state.get("cash") or init_cap)

    pos_val = sum(
        float(p.get("qty") or 0) * float(p.get("last_px") or p.get("entry_open") or 0.0)
        for p in open_pos
    )
    live_eq = round(cash + pos_val, 2)
    hwm = max([init_cap, live_eq] + [float(r.get("equity") or init_cap) for r in nav_rows])
    live_dd = round((live_eq / hwm - 1.0) * 100.0, 2) if hwm > 0 else 0.0

    eqs = np.array([float(r.get("equity") or init_cap) for r in nav_rows], dtype=float)
    rf_daily = RISK_FREE_ANNUAL / 243.0
    if len(eqs) >= 2:
        d_rets = eqs[1:] / eqs[:-1] - 1.0
        std_d = float(d_rets.std(ddof=1)) if len(d_rets) > 1 else float(d_rets.std())
        raw_sharpe_rf0 = float(d_rets.mean() / std_d * math.sqrt(243.0)) if std_d > 0 else 0.0
        naive_daily_vol_pct = std_d * math.sqrt(243.0) * 100.0
        zero_cash_days_pct = float(np.mean(np.abs(d_rets) <= 1e-9) * 100.0)

        # Andrew Lo (2002) 自相关方差修正日频超额夏普（消除多日连板正自相关对波动率的低估）
        q_lag = min(21, max(2, len(d_rets) // 4))
        centered = d_rets - d_rets.mean()
        var0 = float(np.dot(centered, centered))
        lo_scale = 1.0
        if var0 > 0 and q_lag >= 2:
            rhos = [float(np.dot(centered[k:], centered[:-k]) / var0) for k in range(1, q_lag)]
            lo_scale = max(1.0, 1.0 + 2.0 * sum((1.0 - k / q_lag) * rhos[k - 1] for k in range(1, q_lag)))
        lo2002_sharpe = (
            float((d_rets.mean() - rf_daily) / std_d * math.sqrt(243.0 / lo_scale)) if std_d > 0 else 0.0
        )

        # 私募/基金真实月频超额夏普（按自然月复利收益率、扣 2.0% 年化无风险利率、ddof=1 样本标准差 × sqrt(12)）：
        # 彻底消除 75.5% 零敞口空仓日与 T+1 连续涨停日间自相关造成的日频夏普虚高（如 2.21 / 2.48 -> 真实 1.35 / 1.48）
        month_end_eq: dict[str, float] = {}
        for r in nav_rows:
            ym = str(r.get("date") or "")[:7]
            if len(ym) == 7:
                month_end_eq[ym] = float(r.get("equity") or init_cap)
        m_rets_list: list[float] = []
        prev_m_eq = init_cap
        for ym in sorted(month_end_eq):
            cur_m_eq = month_end_eq[ym]
            if prev_m_eq > 0:
                m_rets_list.append(cur_m_eq / prev_m_eq - 1.0)
            prev_m_eq = cur_m_eq
        if len(m_rets_list) >= 4:
            m_arr = np.array(m_rets_list, dtype=float)
            rf_m = RISK_FREE_ANNUAL / 12.0
            m_std = float(m_arr.std(ddof=1))
            sharpe = float((float(m_arr.mean()) - rf_m) / m_std * math.sqrt(12.0)) if m_std > 0 else 0.0
            ann_vol_pct = m_std * math.sqrt(12.0) * 100.0
            m_dn = float(math.sqrt(float(np.mean(np.minimum(0.0, m_arr - rf_m) ** 2))))
            sortino = float((float(m_arr.mean()) - rf_m) / m_dn * math.sqrt(12.0)) if m_dn > 0 else 0.0
            sharpe_method = "monthly_excess_rf2_ddof1"
        else:
            sharpe = lo2002_sharpe
            ann_vol_pct = std_d * math.sqrt(243.0 * lo_scale) * 100.0
            dn_std = float(math.sqrt(float(np.mean(np.minimum(0.0, d_rets - rf_daily) ** 2))))
            sortino = float((d_rets.mean() - rf_daily) / dn_std * math.sqrt(243.0 / lo_scale)) if dn_std > 0 else 0.0
            sharpe_method = "lo2002_autocorr_rf2"

        max_dd = min([live_dd] + [float(r.get("dd_pct") or 0.0) for r in nav_rows])
        avg_exp = float(np.mean([float(r.get("exposure_pct") or 0.0) for r in nav_rows]))
    else:
        sharpe = lo2002_sharpe = raw_sharpe_rf0 = sortino = avg_exp = 0.0
        ann_vol_pct = naive_daily_vol_pct = zero_cash_days_pct = 0.0
        sharpe_method = "monthly_excess_rf2_ddof1"
        max_dd = live_dd

    tot_ret = round((live_eq / init_cap - 1.0) * 100.0, 2)
    hs_nav = float(nav_rows[-1].get("hs300_nav") or 1.0) if nav_rows else 1.0
    hs_ret = round((hs_nav - 1.0) * 100.0, 2)
    calmar = round(tot_ret / abs(max_dd), 2) if max_dd < -1e-6 else 0.0

    pcts = np.array([float(t.get("ret_pct") or 0.0) for t in closed], dtype=float)
    pnls = np.array([float(t.get("pnl_yuan") or 0.0) for t in closed], dtype=float)
    wins = pcts[pcts > 0]
    losses = pcts[pcts <= 0]
    wr = round(float(len(wins) / len(pcts) * 100.0), 1) if len(pcts) else 0.0
    pl = round(float(wins.mean() / abs(losses.mean())), 2) if (len(wins) and len(losses)) else 0.0
    pf = round(float(pnls[pnls > 0].sum() / abs(pnls[pnls <= 0].sum())), 2) if (pnls <= 0).any() else (99.0 if len(pnls) else 0.0)

    n_years_est = max(1.0, (len(eqs) - 1) / 242.0) if len(eqs) >= 2 else 1.0
    trades_per_yr = len(pcts) / n_years_est
    trade_std = float(pcts.std()) if len(pcts) > 1 else 0.0
    trade_sharpe_ann = round(float(pcts.mean() / trade_std * math.sqrt(trades_per_yr)), 2) if trade_std > 0 else 0.0
    sorted_pnls = sorted([float(x) for x in pnls], reverse=True)
    net_pnl_tot = float(pnls.sum()) if len(pnls) else 0.0
    top3_pnl_share = round(sum(sorted_pnls[:3]) / net_pnl_tot * 100.0, 1) if net_pnl_tot > 0 else 0.0

    n_holdout = sum(1 for t in closed if t.get("mode") == "holdout_replay_2026")
    n_forward = sum(1 for t in closed if t.get("mode") == "live_forward")

    buy_slips = [float(t["buy_slip_bps"]) for t in closed if _num(t.get("buy_slip_bps")) is not None]
    sell_slips = [float(t["sell_slip_bps"]) for t in closed if _num(t.get("sell_slip_bps")) is not None]
    avg_buy_slip = round(float(np.mean(buy_slips)), 1) if buy_slips else 0.0
    avg_sell_slip = round(float(np.mean(sell_slips)), 1) if sell_slips else 0.0
    avg_rt_cost = round(avg_buy_slip + avg_sell_slip + 10.0, 1) if (buy_slips or sell_slips) else 0.0

    return {
        "init_capital": init_cap,
        "equity": live_eq,
        "cash": round(cash, 2),
        "pos_val": round(pos_val, 2),
        "exposure_pct": round(pos_val / live_eq * 100.0, 1) if live_eq > 0 else 0.0,
        "nav": round(live_eq / init_cap, 4),
        "hwm": round(hwm, 2),
        "current_dd_pct": live_dd,
        "total_return_pct": tot_ret,
        "hs300_return_pct": hs_ret,
        "alpha_pct": round(tot_ret - hs_ret, 2),
        "max_dd_pct": round(max_dd, 2),
        "calmar": calmar,
        "sharpe": round(sharpe, 2),
        "sharpe_method": sharpe_method,
        "lo2002_sharpe": round(lo2002_sharpe, 2),
        "raw_sharpe_rf0": round(raw_sharpe_rf0, 2),
        "risk_free_rate_pct": round(RISK_FREE_ANNUAL * 100.0, 1),
        "trade_sharpe_annualized": trade_sharpe_ann,
        "five_year_trade_sharpe": FIVE_YEAR_BENCHMARK_TRADE_SHARPE,
        "annual_vol_pct": round(ann_vol_pct, 2),
        "naive_daily_vol_pct": round(naive_daily_vol_pct, 2),
        "zero_cash_days_pct": round(zero_cash_days_pct, 1),
        "top3_pnl_share_pct": top3_pnl_share,
        "sortino": round(sortino, 2),
        "n_trades": len(closed),
        "n_holdout_trades": n_holdout,
        "n_forward_trades": n_forward,
        "n_open_positions": len(open_pos),
        "win_rate_pct": wr,
        "pl_ratio": pl,
        "pf": pf,
        "total_fees_yuan": round(sum(float(t.get("fees_yuan") or 0.0) for t in closed), 2),
        "avg_buy_slip_bps": avg_buy_slip,
        "avg_sell_slip_bps": avg_sell_slip,
        "avg_roundtrip_cost_bps": avg_rt_cost,
        "avg_exposure_pct": round(avg_exp, 1),
    }


def _append_order_event(state: dict[str, Any], event: dict[str, Any]) -> None:
    evs = list(state.get("order_events") or [])
    evs.append(event)
    state["order_events"] = evs[-60:]


def _extract_lhb_veto_codes(lhb_doc: dict[str, Any] | None) -> dict[str, str]:
    """提取最新龙虎榜红灯逃命与橙灯出货代码，用于对盘中观察沙盒队列与新开仓候选做交叉排雷。"""
    veto: dict[str, str] = {}
    if not isinstance(lhb_doc, dict):
        return veto
    st = lhb_doc.get("strategy") or {}
    for r in st.get("escape_red") or []:
        c = bare_code(r.get("code"))
        if c:
            veto[c] = f"龙虎榜红灯排雷（{str(r.get('reason') or '')[:36]}）"
    for r in st.get("caution_orange") or []:
        c = bare_code(r.get("code"))
        if c and c not in veto:
            veto[c] = f"龙虎榜橙灯谨慎（{str(r.get('reason') or '')[:36]}）"
    for y in lhb_doc.get("youzi") or []:
        alias = str(y.get("alias") or y.get("name") or "")
        if any(k in alias for k in ("彩田", "章盟主", "小群", "消闲派")):
            for tr in y.get("top") or y.get("stocks") or y.get("trades") or []:
                if not isinstance(tr, dict):
                    continue
                c = bare_code(tr.get("code"))
                b_v = float(tr.get("buy") or 0.0)
                s_v = float(tr.get("sell") or 0.0)
                if c and (s_v - b_v) >= 1.5e7 and c not in veto:
                    veto[c] = f"顶级游资净卖排雷（{alias}净卖{(s_v - b_v) / 1e4:.0f}万）"
    return veto


def _extract_lhb_core_exit_alerts(lhb_doc: dict[str, Any] | None) -> dict[str, str]:
    """提取在途 50% 底仓（partial_riding）专属清仓触发信号（与彩田 V2 回测 lhb_exit_alerts 严格同构）：
    1) 彩田路核心席位同日双席清仓，或彩田路单日合计净卖出 >= 5,000 万元（如 2026-12-31 启明星辰净卖 1.45 亿）；
    2) 买榜出现 >= 2 家散户大本营且全榜净卖出 < 0（散户接盘红灯）。
    普通非彩田配角做 T 橙灯不会误杀在途趋势底仓。
    """
    alerts: dict[str, str] = {}
    if not isinstance(lhb_doc, dict):
        return alerts
    for y in lhb_doc.get("youzi") or []:
        alias = str(y.get("alias") or y.get("name") or "")
        if "彩田" in alias and "同盟" not in alias:
            for tr in y.get("trades") or y.get("stocks") or y.get("top") or []:
                if not isinstance(tr, dict):
                    continue
                c = bare_code(tr.get("code"))
                b_v = float(tr.get("buy") or 0.0)
                s_v = float(tr.get("sell") or 0.0)
                if c and (s_v - b_v) >= 5.0e7:
                    alerts[c] = f"彩田路核心席位大幅净卖出{(s_v - b_v) / 1e4:.0f}万（卖{s_v / 1e4:.0f}万/买{b_v / 1e4:.0f}万）"
    st = lhb_doc.get("strategy") or {}
    for r in [*(st.get("caution_orange") or []), *(st.get("escape_red") or [])]:
        if not isinstance(r, dict):
            continue
        c = bare_code(r.get("code"))
        if not c:
            continue
        if r.get("caitian_exit") and c not in alerts:
            alerts[c] = f"彩田路核心席位清仓预警（{str(r.get('reason') or r.get('tag') or '')[:48]}）"
    for r in st.get("escape_red") or []:
        if not isinstance(r, dict):
            continue
        c = bare_code(r.get("code"))
        n_ret = int(_num(r.get("n_retail_buy")) or 2)
        net_v = _num(r.get("net"))
        if c and c not in alerts and n_ret >= 2 and (net_v is None or net_v < 0 or r.get("level") == "red_severe"):
            alerts[c] = f"买榜出现{n_ret}家拉萨散户接盘且全榜净卖出（{str(r.get('reason') or '')[:44]}）"
    return alerts


def extract_prev_relay_and_theme_leaders(
    daily_review: dict[str, Any] | None,
    lhb_seats: dict[str, Any] | None = None,
) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """提取信号日涨停/前排活跃基准池代码（供次日 09:25 计算接力溢价温度计）及各题材最高连板龙头映射。"""
    pool: list[str] = []
    seen: set[str] = set()
    theme_leaders: dict[str, dict[str, Any]] = {}
    dr = daily_review if isinstance(daily_review, dict) else {}
    lhb = lhb_seats if isinstance(lhb_seats, dict) else {}

    def _add_code(raw_code: Any) -> str:
        c = bare_code(raw_code)
        if c and c not in seen and len(pool) < 42:
            seen.add(c)
            pool.append(c)
        return c

    lr7 = dr.get("l_r7") or {}
    for lst in (lr7.get("clean_picks") or [], lr7.get("picks") or [], lr7.get("lr9_picks") or []):
        for p in lst:
            if not isinstance(p, dict):
                continue
            c6 = _add_code(p.get("code"))
            st = int(_num(p.get("streak")) or 1)
            th = str(p.get("reason") or p.get("theme") or "").split("+")[0].strip()
            if c6 and th and st >= 2:
                cur = theme_leaders.get(th)
                if cur is None or st > int(cur.get("streak") or 0):
                    theme_leaders[th] = {"code": c6, "name": str(p.get("name") or c6), "streak": st}

    for r in dr.get("rules") or []:
        if isinstance(r, dict) and r.get("key") in ("Z1", "Z2", "S5"):
            for p in (r.get("picks") or [])[:10]:
                if isinstance(p, dict):
                    _add_code(p.get("code"))

    for row in (dr.get("limit_up_pool") or dr.get("leaders") or [])[:25]:
        if isinstance(row, dict):
            _add_code(row.get("code"))

    st_lhb = lhb.get("strategy") or {}
    for lst in (st_lhb.get("picks") or [], st_lhb.get("hold_green") or []):
        for p in lst[:10]:
            if isinstance(p, dict):
                _add_code(p.get("code"))

    return pool, theme_leaders


def compute_morning_relay_thermometer(
    quotes: dict[str, dict[str, Any]],
    pool_codes: list[str] | None,
    trade_date: str,
) -> dict[str, Any]:
    """09:25+ 计算昨涨停/前排活跃池竞价溢价温度计，识别隔夜情绪骤冷（负溢价/高核按钮率）。"""
    opens: list[float] = []
    for raw_c in pool_codes or []:
        q = quotes.get(to_prefixed(raw_c))
        if not q:
            continue
        qdt = parse_quote_dt(str(q.get("time") or ""))
        if not qdt or qdt[0] != trade_date or qdt[1] < 9 * 60 + 25:
            continue
        op = _num(q.get("open"))
        pre = _num(q.get("prev_close"))
        if op and pre and op > 0 and pre > 0:
            opens.append((op / pre - 1.0) * 100.0)

    n = len(opens)
    if n < 4:
        return {
            "trade_date": trade_date,
            "n_sample": n,
            "lu_open_mean_pct": None,
            "lu_nuke_pct": None,
            "lu_red_pct": None,
            "is_relay_freeze": False,
            "label": "昨涨停样本不足4只，保持标准仓位",
        }
    arr = np.array(opens, dtype=float)
    mean_pct = round(float(arr.mean()), 2)
    nuke_pct = round(float((arr <= -3.0).mean() * 100.0), 1)
    red_pct = round(float((arr > 0.0).mean() * 100.0), 1)
    is_freeze = bool(mean_pct <= -0.45 or nuke_pct >= 15.0 or red_pct < 22.0)
    lbl = (
        f"09:25接力骤冷（昨板均开 {mean_pct:+.2f}% · 核按钮 {nuke_pct:.1f}% · 红开 {red_pct:.0f}% → 非逆势A档×0.50）"
        if is_freeze
        else f"09:25接力正常（昨板均开 {mean_pct:+.2f}% · 红开 {red_pct:.0f}%）"
    )
    return {
        "trade_date": trade_date,
        "n_sample": n,
        "lu_open_mean_pct": mean_pct,
        "lu_nuke_pct": nuke_pct,
        "lu_red_pct": red_pct,
        "is_relay_freeze": is_freeze,
        "label": lbl,
    }


def analyze_auction_trajectory(
    frames: list[dict[str, Any]] | None,
    final_open_pct: float | None = None,
    final_bid_depth: float | None = None,
) -> dict[str, Any]:
    """对比 09:20–09:24 试盘帧与 09:25 定型帧，识别「09:20诱多撤单」与「竞价末段真金抢筹上翘」。"""
    flist = [f for f in (frames or []) if isinstance(f, dict) and _num(f.get("pct")) is not None]
    if not flist:
        return {"tag": "NO_TRAJECTORY", "fake_wall_cancel": False, "late_bid_surge": False, "label": ""}
    early = [f for f in flist if str(f.get("hm") or "") <= "09:24"]
    base_f = early[0] if early else flist[0]
    end_pct = _num(final_open_pct) if _num(final_open_pct) is not None else float(flist[-1]["pct"])
    end_bid = _num(final_bid_depth) if _num(final_bid_depth) is not None else float(flist[-1].get("bid_depth_yuan") or 0.0)
    base_pct = float(base_f["pct"])
    base_bid = float(base_f.get("bid_depth_yuan") or 0.0)
    delta_pct = round(end_pct - base_pct, 2)
    bid_ret = round(end_bid / base_bid, 3) if base_bid > 1e5 else None

    fake_cancel = bool(
        early
        and base_pct >= 7.0
        and (delta_pct <= -3.5 or (bid_ret is not None and bid_ret <= 0.35 and delta_pct <= -1.5))
    )
    late_surge = bool(
        early
        and (not fake_cancel)
        and delta_pct >= 0.8
        and (bid_ret is None or bid_ret >= 1.30)
    )
    if fake_cancel:
        return {
            "tag": "FAKE_LIMIT_CANCEL_WARN",
            "fake_wall_cancel": True,
            "late_bid_surge": False,
            "delta_pct": delta_pct,
            "bid_retention": bid_ret,
            "label": f"竞价诱多撤单警示({base_f.get('hm')}虚顶{base_pct:+.1f}%→09:25落至{end_pct:+.1f}%)",
        }
    if late_surge:
        return {
            "tag": "AUCTION_BID_SURGE",
            "fake_wall_cancel": False,
            "late_bid_surge": True,
            "delta_pct": delta_pct,
            "bid_retention": bid_ret,
            "label": f"竞价末段抢筹上翘({base_f.get('hm')} {base_pct:+.1f}%→09:25 {end_pct:+.1f}%)",
        }
    return {
        "tag": "AUCTION_STEADY",
        "fake_wall_cancel": False,
        "late_bid_surge": False,
        "delta_pct": delta_pct,
        "bid_retention": bid_ret,
        "label": f"竞价轨迹平稳(Δ{delta_pct:+.2f}%)" if early else "",
    }


def sample_auction_trajectory(
    state: dict[str, Any],
    quotes: dict[str, dict[str, Any]],
    trade_date: str,
    recorded_at: str,
) -> tuple[dict[str, Any], bool]:
    """在 09:19–09:29 期间对预备单与观察池采集多帧集合竞价五档快照，沉淀不可撤单段轨迹。"""
    targets = [
        *(bare_code(s.get("code")) for s in (state.get("staged_orders") or [])),
        *(bare_code(w.get("code")) for w in (state.get("watch_queue") or [])),
    ]
    uniq = sorted({c for c in targets if c})
    if not uniq:
        return state, False
    out = deepcopy(state)
    traj_root = dict(out.get("auction_trajectories") or {})
    if traj_root.get("trade_date") != trade_date:
        traj_root = {"trade_date": trade_date, "by_code": {}}
    by_code = dict(traj_root.get("by_code") or {})
    changed = False

    for c6 in uniq:
        q = quotes.get(to_prefixed(c6))
        if not q:
            continue
        qdt = parse_quote_dt(str(q.get("time") or ""))
        if not qdt or qdt[0] != trade_date or not (9 * 60 + 15 <= qdt[1] <= 9 * 60 + 29):
            continue
        ind_px = _num(q.get("open")) or _num(q.get("bid1_px")) or _num(q.get("price"))
        pre_px = _num(q.get("prev_close"))
        if not ind_px or not pre_px or ind_px <= 0 or pre_px <= 0:
            continue
        hm = f"{qdt[1] // 60:02d}:{qdt[1] % 60:02d}"
        frames = list(by_code.get(c6) or [])
        if any(f.get("hm") == hm for f in frames):
            continue
        bm = compute_micro_price_and_wobi5(q.get("bids"), q.get("asks"))
        frames.append({
            "hm": hm,
            "px": round(ind_px, 2),
            "pct": round((ind_px / pre_px - 1.0) * 100.0, 2),
            "bid1_lots": _num(q.get("bid1_lots")) or 0.0,
            "bid_depth_yuan": round(_num(q.get("bid_depth_yuan")) or 0.0, 2),
            "ask_depth_yuan": round(_num(q.get("ask_depth_yuan")) or 0.0, 2),
            "wobi5": bm["wobi5"],
            "recorded_at": recorded_at,
        })
        by_code[c6] = frames[-6:]
        changed = True

    if changed:
        traj_root["by_code"] = by_code
        out["auction_trajectories"] = traj_root
    return out, changed


def _plain_trader_lhb_text(raw: str) -> str:
    s = str(raw or "").strip()
    s = re.sub(r"动态EB正期望席位纯买", "历史跟买正收益游资席位纯买锁仓", s)
    s = re.sub(r"动态EB", "历史跟买正收益席位", s)
    s = re.sub(r"高胜率", "高胜算", s)
    return s or "主力游资席位真金白银纯买锁仓"


def stage_from_published(
    state: dict[str, Any],
    daily_review: dict[str, Any] | None,
    lhb_seats: dict[str, Any] | None = None,
    event_forecast: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """盘后根据最新发布快照生成下一交易日双核 `staged_orders`（含保护限价规则与实战大白话理由）及排雷后的 `watch_queue`。"""
    out = deepcopy(state)
    dr = daily_review or {}
    lhb = lhb_seats or {}
    ef = event_forecast or {}

    dr_asof = str(dr.get("asof") or "")
    lhb_asof = str(lhb.get("asof") or "")
    sig_asof = max(dr_asof, lhb_asof)
    if not sig_asof:
        return out

    mkt_reg = dr.get("market_regime") or dr.get("regime") or {}
    mkt_view = dr.get("market") or {}
    lr7_node = dr.get("l_r7") or {}

    hard_g1_block = bool(mkt_reg.get("block_entry") or lr7_node.get("regime_blocked"))
    zb_val = _num(mkt_reg.get("bomb_rate") or mkt_view.get("break_rate"))
    br_val = _num(mkt_reg.get("breadth"))
    amt_mkt = _num(mkt_view.get("amount"))
    rb = classify_regime_budget(
        regime_blocked=hard_g1_block,
        early_brake=bool(mkt_reg.get("early_brake") or lr7_node.get("early_brake")),
        bomb_rate=zb_val,
        breadth=br_val,
        amount_yuan=amt_mkt,
    )
    out["regime_budget"] = {**rb, "signal_asof": sig_asof}

    summ = recompute_summary(out)
    eq_now = summ["equity"]
    cash_now = summ["cash"]
    inv_now = summ["pos_val"]
    dd_now = summ["current_dd_pct"]
    held_codes = {bare_code(p.get("code")) for p in (out.get("open_positions") or [])}
    n_slots = len(held_codes)
    used_themes: set[str] = set()

    raw_cands: list[dict[str, Any]] = []
    if dr_asof == sig_asof:
        lr9_src = list(lr7_node.get("lr9_picks") or [])
        if not lr9_src:
            for rule in dr.get("rules") or []:
                if isinstance(rule, dict) and rule.get("key") == "L3":
                    lr9_src = [
                        p for p in (rule.get("picks") or [])
                        if isinstance(p, dict) and p.get("lr9_clean_pass") and not p.get("vetoed")
                    ]
                    break
        for p in lr9_src[:2]:
            c6 = bare_code(p.get("code"))
            px = _num(p.get("close"))
            if not c6 or not px or px <= 0:
                continue
            is_s = bool(p.get("utility_high") or p.get("lhb_resonance"))
            theme_first = str(p.get("reason") or "").split("+")[0].strip()
            lim_pct = board_limit_pct(c6, str(p.get("name") or ""))
            up_est = round_tick(px * (1.0 + lim_pct / 100.0))
            prev_amt_p = _num(p.get("amount"))
            u_sc = _num(p.get("utility_score"))
            u_txt = f"扣滑点后历史同类干净连板平均预期净赚{u_sc * 100:+.2f}%" if u_sc is not None else "历史同类干净连板封板胜算居前"
            is_cap_lr9 = bool(is_s and (prev_amt_p or 0.0) >= 1.0e9)
            raw_cands.append({
                "track": "L-R9_Clean",
                "track_label": "连板精选（L-R9）",
                "code": c6,
                "name": str(p.get("name") or c6),
                "tier": "S" if is_s else "A",
                "is_capacity_core": is_cap_lr9,
                "signal_asof": sig_asof,
                "ref_close": round(px, 2),
                "prev_amount_yuan": prev_amt_p,
                "lim_t0": True,
                "open_min_pct": 2.0,
                "open_max_pct": 6.5,
                "open_min_px": round(px * 1.02, 2),
                "open_max_px": round(px * 1.065, 2),
                "max_prot_px": min(up_est - 0.01, round_tick(px * 1.078)),
                "prot_rule": "保护限价 = min(开盘价×1.016, 昨收×1.078, 涨停-0.01)",
                "exit_rule": (
                    "容量主线分批纪律（首次断板未破5日线先止盈50%锁利，余50%底仓沿10日均线趋势骑乘）"
                    if is_cap_lr9
                    else "连板断板纪律（买入首日封板则续拿最多5日，首次尾盘14:52未封住涨停立即扫买盘落袋）"
                ),
                "theme": theme_first,
                "atr14_pct": (_num(p.get("amplitude_pct")) or 7.0) / 100.0 * 0.75,
                "reason": (
                    f"当日收盘走出{p.get('streak', 1)}连板涨停（收盘{px:.2f}元），{u_txt}，"
                    f"所属主线题材：{p.get('reason') or '主线共振'}"
                ),
            })

    if lhb_asof == sig_asof:
        st_lhb = lhb.get("strategy") or {}
        for p in (st_lhb.get("picks") or [])[:2]:
            c6 = bare_code(p.get("code"))
            px = _num(p.get("close"))
            if not c6 or not px or px <= 0 or px >= 25.0 or not c6.startswith(("00", "60")):
                continue
            if p.get("overheated_r20"):
                continue
            pct0 = _num(p.get("pct")) or 0.0
            lim0 = pct0 >= 9.5
            is_ct_combo = bool(p.get("caitian_combo") or "双马甲" in str(p.get("tag") or ""))
            is_handover = bool(p.get("caitian_handover") or "换庄穿透" in str(p.get("tag") or ""))
            is_s = bool(is_ct_combo or "彩田" in str(p.get("tag") or ""))
            # C3 冰点首阴豁免：仅因高炸板率停手（非G1崩盘跌停潮）时，对彩田双核心马甲逆势首阴水下承接予以0.75倍仓位豁免
            is_ice_yin = bool((not hard_g1_block) and rb["state"] == "halted" and is_ct_combo and (not lim0))
            omin, omax = (-1.5, 6.5) if lim0 else (-5.5, (5.5 if is_ice_yin else 3.5))
            lim_pct = board_limit_pct(c6, str(p.get("name") or ""))
            up_est = round_tick(px * (1.0 + lim_pct / 100.0))
            prev_amt_lhb = _num(p.get("amount"))
            is_cap_lhb = bool(is_s and (is_ct_combo or (prev_amt_lhb or 0.0) >= 8.0e8))
            plain_lhb_rsn = _plain_trader_lhb_text(str(p.get("reason") or p.get("tag") or ""))
            raw_cands.append({
                "track": "LHB-R3_B3",
                "track_label": "龙虎榜精选（彩田V2）",
                "code": c6,
                "name": str(p.get("name") or c6),
                "tier": "S" if is_s else "A",
                "is_capacity_core": is_cap_lhb,
                "is_icepoint_first_yin": is_ice_yin,
                "signal_asof": sig_asof,
                "ref_close": round(px, 2),
                "prev_amount_yuan": prev_amt_lhb,
                "lim_t0": lim0,
                "open_min_pct": omin,
                "open_max_pct": omax,
                "open_min_px": round(px * (1.0 + omin / 100.0), 2),
                "open_max_px": round(px * (1.0 + omax / 100.0), 2),
                "max_prot_px": min(up_est - 0.01, round_tick(px * (1.0 + omax / 100.0) * 1.014)),
                "prot_rule": "保护限价 = min(开盘价×1.014, 涨停-0.01)",
                "exit_rule": (
                    "容量主线分批纪律（首次断板站稳5日线先止盈50%锁利，余50%底仓沿10日均线或见主力卖榜清仓）"
                    if is_cap_lhb
                    else "游资波段纪律（首日封板按断板走；未封板则次日尾盘≤+0.5%截亏，走强拿至第4日落袋）"
                ),
                "theme": "",
                "atr14_pct": 0.055,
                "reason": (
                    f"盘后公开龙虎榜确认：{plain_lhb_rsn}（当日收盘{px:.2f}元，涨跌幅{pct0:+.2f}%，买五零拉萨散户接盘）"
                    + (" · 触发C2中军换庄穿透" if is_handover else "")
                    + (" · 触发冰点期双核心逆势首阴0.75倍仓位豁免" if is_ice_yin else "")
                ),
            })

    raw_cands.sort(key=lambda x: (0 if x["tier"] == "S" else 1, 0 if x["track"] == "L-R9_Clean" else 1))
    staged: list[dict[str, Any]] = []
    sim_cash = cash_now
    sim_inv = inv_now
    sim_slots = n_slots

    for cand in raw_cands:
        c6 = cand["code"]
        if c6 in held_codes or any(s["code"] == c6 for s in staged):
            continue
        th = cand.get("theme") or ""
        if th and th in used_themes:
            continue
        eff_rb = (
            {"state": "cautious_cap", "label": "冰点首阴逆势豁免档（总敞口 ≤ 50% · 0.75倍仓位）", "max_exposure": 0.50, "mult": 0.75}
            if cand.get("is_icepoint_first_yin")
            else rb
        )
        plan = compute_position_plan(
            equity=eq_now,
            cash=sim_cash,
            current_invested=sim_inv,
            current_dd_pct=dd_now,
            n_open_positions=sim_slots,
            tier=cand["tier"],
            ref_price=cand["ref_close"],
            atr14_pct=cand.get("atr14_pct"),
            regime_budget=eff_rb,
        )
        if not plan["allowed"]:
            continue
        if th:
            used_themes.add(th)
        sim_cash -= plan["budget_yuan"]
        sim_inv += plan["budget_yuan"]
        sim_slots += 1
        staged.append({
            **cand,
            "order_state": "STAGED_OVERNIGHT",
            "target_weight_pct": plan["target_weight_pct"],
            "budget_yuan": plan["budget_yuan"],
            "est_qty": plan["est_qty"],
            "sizing_note": plan["sizing_note"],
        })

    out["staged_asof"] = sig_asof
    out["staged_orders"] = staged
    out["decision_pipeline"] = DECISION_PIPELINE_SPEC
    relay_pool, theme_leaders = extract_prev_relay_and_theme_leaders(
        dr if dr_asof == sig_asof else None,
        lhb if lhb_asof == sig_asof else None,
    )
    out["prev_relay_pool_codes"] = relay_pool
    out["theme_leader_map"] = theme_leaders

    # Build cross-vetoed intraday observation sandbox (`watch_queue`, strictly separated from core auto-fills!)
    lhb_vetos = _extract_lhb_veto_codes(lhb if lhb_asof == sig_asof else None)
    lhb_core_exits = _extract_lhb_core_exit_alerts(lhb if lhb_asof == sig_asof else None)
    if lhb_asof == sig_asof:
        out["latest_lhb_vetos"] = lhb_vetos
        out["latest_lhb_core_exits"] = lhb_core_exits
        out["latest_lhb_asof"] = lhb_asof
        for pos in out.get("open_positions") or []:
            c_pos = bare_code(pos.get("code"))
            if (
                pos.get("partial_riding")
                and c_pos in lhb_core_exits
                and str(pos.get("entry_date") or "") <= lhb_asof
            ):
                alert_txt = lhb_core_exits[c_pos]
                pos["pending_lhb_exit_asof"] = lhb_asof
                pos["pending_lhb_exit_alert"] = (
                    f"{lhb_asof} 17:35 盘后龙虎榜清仓预警：{alert_txt} → 已锁定下一交易日 09:30 开盘优先清仓剩余50%底仓"
                )
                pos["exit_rule"] = f"【已触发盘后榜清仓预警 · 下一交易日09:30开盘卖出】{alert_txt}"
                if not any(
                    ev.get("phase") == "LHB_CORE_EXIT_PREWARN"
                    and bare_code(ev.get("code")) == c_pos
                    and ev.get("trade_date") == lhb_asof
                    for ev in (out.get("order_events") or [])
                ):
                    _append_order_event(out, {
                        "time": f"{lhb_asof}T17:40:00+08:00",
                        "trade_date": lhb_asof,
                        "phase": "LHB_CORE_EXIT_PREWARN",
                        "code": c_pos,
                        "name": str(pos.get("name") or c_pos),
                        "status": "LOCKED_NEXT_OPEN_EXIT",
                        "detail": f"盘后龙虎榜监测到在途50%底仓触发清仓信号：{alert_txt}，已挂入下一交易日 09:30 开盘优先清仓队列",
                    })
    watch_q: list[dict[str, Any]] = []
    seen_w = {s["code"] for s in staged} | held_codes

    ef_close = ((ef.get("current") or {}).get("close")) or {}
    if str(ef_close.get("score_date") or "") == sig_asof:
        for ep in ef_close.get("picks") or []:
            c6 = bare_code(ep.get("code"))
            if not c6 or c6 in seen_w or c6 in lhb_vetos:
                continue
            if ep.get("grade") == "A" and "并购重组" in (ep.get("kinds") or []):
                title = ((ep.get("news") or [{}])[0]).get("title") or "重大资产重组催化"
                watch_q.append({
                    "code": c6,
                    "name": str(ep.get("name") or c6),
                    "source_track": "事件硬催化（A级重组）",
                    "gate_rule": "09:25 竞价 [+1.5%, +7.5%] 且 09:40 站稳分时 VWAP 放量承接",
                    "trial_cap_pct": 10.0,
                    "auto_exec": False,
                    "intraday_status": "待次日 09:25/09:40 喂数核验",
                    "note": str(title)[:68],
                })
                seen_w.add(c6)

    amt_y = _num(mkt_view.get("amount")) or 0.0
    if dr_asof == sig_asof and amt_y >= 1.0e12 and rb["state"] != "halted":
        for rule in dr.get("rules") or []:
            if rule.get("key") == "S5":
                for sp in (rule.get("picks") or [])[:5]:
                    c6 = bare_code(sp.get("code"))
                    if not c6 or c6 in seen_w or sp.get("vetoed") or c6 in lhb_vetos:
                        continue
                    watch_q.append({
                        "code": c6,
                        "name": str(sp.get("name") or c6),
                        "source_track": "首板 S5 · 09:40 分时点火观察",
                        "gate_rule": "禁 09:25 盲买；须 09:35–09:40 低点抬高 + 双站 VWAP + 涨幅 [+2%, +7%]",
                        "trial_cap_pct": 10.0,
                        "auto_exec": False,
                        "intraday_status": "待次日 09:40 双 5m 收线核验",
                        "note": f"万亿成交区间（{amt_y / 1e12:.2f}万亿）激活分时观察 · 首板打分 {sp.get('score')}",
                    })
                    seen_w.add(c6)

    young_picks = (((dr.get("pullback_watch") or {}).get("leaderlab_young")) or {}).get("picks") or []
    if dr_asof == sig_asof and rb["state"] != "halted":
        for yp in young_picks[:2]:
            c6 = bare_code(yp.get("code"))
            if not c6 or c6 in seen_w or c6 in lhb_vetos:
                continue
            watch_q.append({
                "code": c6,
                "name": str(yp.get("name") or c6),
                "source_track": "强势回调 young · 09:40 早修观察",
                "gate_rule": "禁 09:25 低开直买；须开盘 [-4.0%, +0.5%] 且 09:40 双 5m 收复昨收与 VWAP",
                "trial_cap_pct": 10.0,
                "auto_exec": False,
                "intraday_status": "待次日 09:40 双 5m 收线核验",
                "note": f"见峰 {yp.get('days_from_peak')} 日回撤 {yp.get('drawdown_pct')}% · ATR防守参考 {yp.get('stop_ref_atr')}",
            })
            seen_w.add(c6)

    out["watch_queue"] = watch_q[:6]
    out["vetoed_watch_examples"] = [
        {"code": k, "reason": v} for k, v in list(lhb_vetos.items())[:6]
    ]
    out["summary"] = recompute_summary(out)
    return out


def execute_morning_auction(
    state: dict[str, Any],
    quotes: dict[str, dict[str, Any]],
    trade_date: str,
    recorded_at: str,
    *,
    m1_map: dict[str, dict[str, dict[str, Any]]] | None = None,
    tick_map: dict[str, dict[str, Any]] | None = None,
    two_phase_pre0930: bool = False,
) -> tuple[dict[str, Any], bool]:
    """早盘 09:25 竞价决策与 09:30+ 连续竞价真实撮合（支持 WOBI_5/OFI 毒化否决及水下A档 60/40 自适应分批建仓）。"""
    out = deepcopy(state)
    staged = out.get("staged_orders") or []
    if not staged:
        return out, False
    if out.get("last_auction_exec_date") == trade_date:
        return out, False

    sig_asof = str(out.get("staged_asof") or "")
    if sig_asof and trade_date <= sig_asof:
        return out, False

    changed = False
    remaining_staged: list[dict[str, Any]] = []
    pending_tranches: list[dict[str, Any]] = list(out.get("pending_tranches") or [])
    open_pos = list(out.get("open_positions") or [])
    skipped = list(out.get("skipped_recent") or [])
    cash = float(out.get("cash") or INIT_CAPITAL)
    rb = out.get("regime_budget") or {"state": "normal_active", "label": "常态活跃档", "max_exposure": 0.80, "mult": 1.0}
    summ = recompute_summary(out)

    # 同批候选竞价情绪共振核验 + V4 09:25 昨涨停池接力溢价温度计
    peer_opens: list[float] = []
    for s_it in staged:
        q_it = quotes.get(to_prefixed(s_it.get("code")))
        if q_it and _num(q_it.get("open")) and _num(q_it.get("prev_close")):
            peer_opens.append((float(q_it["open"]) / float(q_it["prev_close"]) - 1.0) * 100.0)
    peer_crash_veto = len(peer_opens) >= 2 and float(np.mean(peer_opens)) <= -3.5

    therm = compute_morning_relay_thermometer(quotes, out.get("prev_relay_pool_codes"), trade_date)
    if therm.get("n_sample", 0) > 0:
        out["morning_relay_thermometer"] = therm
    traj_by_code = ((out.get("auction_trajectories") or {}).get("by_code") or {})
    if (out.get("auction_trajectories") or {}).get("trade_date") != trade_date:
        traj_by_code = {}

    for ord_item in staged:
        c6 = bare_code(ord_item.get("code"))
        q = quotes.get(to_prefixed(c6))
        if not q:
            remaining_staged.append(ord_item)
            continue
        qdt = parse_quote_dt(str(q.get("time") or ""))
        if not qdt or qdt[0] != trade_date or qdt[1] < 9 * 60 + 25:
            remaining_staged.append(ord_item)
            continue
        open_px = _num(q.get("open"))
        pre_px = _num(q.get("prev_close")) or _num(ord_item.get("ref_close"))
        high_px = _num(q.get("high")) or open_px
        low_px = _num(q.get("low")) or open_px
        if not open_px or not pre_px or open_px <= 0 or pre_px <= 0:
            remaining_staged.append(ord_item)
            continue

        open_pct = (open_px / pre_px - 1.0) * 100.0
        lim_pct = board_limit_pct(c6, ord_item.get("name", ""))
        up_px = _num(q.get("limit_up")) or round_tick(pre_px * (1.0 + lim_pct / 100.0))

        asks_live = q.get("asks") if (9 * 60 + 30 <= qdt[1] <= 14 * 60 + 57) else None
        is_oneword = open_pct >= lim_pct - 0.20 and (
            (high_px / pre_px - 1.0) * 100.0 <= lim_pct + 0.05
            or (isinstance(q.get("asks"), list) and len(q.get("asks") or []) == 0 and qdt[1] < 9 * 60 + 31)
        )
        if is_oneword:
            reason_txt = "09:25 一字涨停封死（卖盘为0），按纪律撤单不虚计成交"
            skipped.append({
                "sig_date": ord_item.get("signal_asof"),
                "entry_date": trade_date,
                "track": ord_item.get("track"),
                "code6": c6,
                "name": ord_item.get("name"),
                "open_pct": round(open_pct, 2),
                "skip_reason": reason_txt,
            })
            _append_order_event(out, {
                "time": recorded_at, "trade_date": trade_date, "phase": "AUCTION_0925",
                "code": c6, "name": ord_item.get("name"), "status": "CANCELED_ONEWORD",
                "detail": reason_txt,
            })
            changed = True
            continue

        omin = float(ord_item.get("open_min_pct") if ord_item.get("open_min_pct") is not None else 2.0)
        omax = float(ord_item.get("open_max_pct") if ord_item.get("open_max_pct") is not None else 6.5)
        in_win = (
            (omin <= open_pct < omax)
            if (ord_item.get("track") == "L-R9_Clean" or ord_item.get("lim_t0"))
            else (omin <= open_pct <= omax)
        )
        if not in_win:
            reason_txt = f"09:25 竞价 {open_pct:+.2f}% 越出允许窗口 [{omin:+.1f}%, {omax:+.1f}%]"
            skipped.append({
                "sig_date": ord_item.get("signal_asof"),
                "entry_date": trade_date,
                "track": ord_item.get("track"),
                "code6": c6,
                "name": ord_item.get("name"),
                "open_pct": round(open_pct, 2),
                "skip_reason": reason_txt,
            })
            _append_order_event(out, {
                "time": recorded_at, "trade_date": trade_date, "phase": "AUCTION_0925",
                "code": c6, "name": ord_item.get("name"), "status": "CANCELED_WINDOW",
                "detail": reason_txt,
            })
            changed = True
            continue

        if peer_crash_veto and ord_item.get("track") == "L-R9_Clean":
            reason_txt = f"同批候选竞价均值 {float(np.mean(peer_opens)):+.2f}% 集体核按钮，触发板块共振保护撤单"
            skipped.append({
                "sig_date": ord_item.get("signal_asof"),
                "entry_date": trade_date,
                "track": ord_item.get("track"),
                "code6": c6,
                "name": ord_item.get("name"),
                "open_pct": round(open_pct, 2),
                "skip_reason": reason_txt,
            })
            changed = True
            continue

        # 提取 09:25 精确竞价成交额（优先 m1['09:30']，其次 09:25–09:29 盘前快照 amount_yuan）
        stock_m1 = (m1_map or {}).get(c6) or {}
        m1_0930 = stock_m1.get("09:30")
        m1_0931 = stock_m1.get("09:31")
        auc_amt = _num((m1_0930 or {}).get("amount_yuan"))
        if auc_amt is None and qdt[1] < 9 * 60 + 30:
            auc_amt = _num(q.get("amount_yuan"))
        if auc_amt is None:
            auc_amt = _num(ord_item.get("locked_auction_amount_yuan"))

        # 两阶段真实委托：09:25–09:29 休市暂存期只锁定保护限价委托单，待 09:30 连续竞价开盘后撮合成交
        prot_px = compute_protection_limit(str(ord_item.get("track") or "L-R9_Clean"), open_px, pre_px, up_px)
        if two_phase_pre0930 and qdt[1] < 9 * 60 + 30:
            if ord_item.get("order_state") != "SUBMITTED_WAIT_0930":
                ord_locked = {
                    **ord_item,
                    "order_state": "SUBMITTED_WAIT_0930",
                    "locked_open_px": round(open_px, 2),
                    "locked_open_pct": round(open_pct, 2),
                    "prot_limit_px": prot_px,
                    "locked_auction_amount_yuan": auc_amt,
                    "submitted_at": recorded_at,
                }
                remaining_staged.append(ord_locked)
                _append_order_event(out, {
                    "time": recorded_at, "trade_date": trade_date, "phase": "AUCTION_0925",
                    "code": c6, "name": ord_item.get("name"), "status": "SUBMITTED_WAIT_0930",
                    "detail": f"09:25 竞价 {open_pct:+.2f}% 通过门控，已挂保护限价单 ≤{prot_px:.2f}元 待 09:30 连续撮合",
                })
                changed = True
            else:
                remaining_staged.append(ord_item)
            continue

        cur_inv = sum(float(p.get("qty") or 0) * float(p.get("last_px") or p.get("entry_open") or 0.0) for p in open_pos)
        eff_rb_am = (
            {"state": "cautious_cap", "label": "冰点首阴逆势豁免档（总敞口 ≤ 50% · 0.75倍仓位）", "max_exposure": 0.50, "mult": 0.75}
            if ord_item.get("is_icepoint_first_yin")
            else rb
        )
        plan = compute_position_plan(
            equity=summ["equity"],
            cash=cash,
            current_invested=cur_inv,
            current_dd_pct=summ["current_dd_pct"],
            n_open_positions=len(open_pos),
            tier=str(ord_item.get("tier") or "A"),
            ref_price=open_px,
            atr14_pct=_num(ord_item.get("atr14_pct")),
            regime_budget=eff_rb_am,
        )
        if not plan["allowed"] or plan["est_qty"] < 100:
            skipped.append({
                "sig_date": ord_item.get("signal_asof"),
                "entry_date": trade_date,
                "track": ord_item.get("track"),
                "code6": c6,
                "name": ord_item.get("name"),
                "open_pct": round(open_pct, 2),
                "skip_reason": plan["sizing_note"],
            })
            changed = True
            continue

        track_name = str(ord_item.get("track") or "L-R9_Clean")
        tier_name = str(ord_item.get("tier") or "A").upper()
        # V4 竞价轨迹与 09:25 昨涨停接力骤冷节流（S档与 >=+1.5% 逆势真卡位不缩仓）：
        traj_info = analyze_auction_trajectory(traj_by_code.get(c6), open_pct, _num(q.get("bid_depth_yuan")))
        throttle_tags: list[str] = []
        throttle_mult = 1.0
        if therm.get("is_relay_freeze") and tier_name != "S" and open_pct < 1.5:
            throttle_mult *= 0.50
            throttle_tags.append(f"09:25接力骤冷(昨板均开{therm['lu_open_mean_pct']:+.2f}%)A档半仓节流")
        if traj_info.get("fake_wall_cancel") and tier_name != "S":
            throttle_mult = min(throttle_mult, 0.50)
            throttle_tags.append(traj_info["label"])
        elif traj_info.get("late_bid_surge"):
            throttle_tags.append(traj_info["label"])

        # 自适应两笔拆单规则（M2d_DivSplit）：
        # S档彩田双马甲/高效用连板与高开信号 100% 首分快进（严防踏空 3 分钟秒板）；
        # 水下 A 档龙虎榜分歧低开（< 0.0%）首笔先建 60%，留 40% 待 09:35–09:45 回站分时 VWAP 确认加仓！
        use_split_60_40 = track_name == "LHB-R3_B3" and tier_name != "S" and open_pct < 0.0
        w1 = 0.60 if use_split_60_40 else 1.00
        full_budget = min(cash - MIN_FEE - 100.0, float(plan["budget_yuan"]) * throttle_mult)
        bids_live = q.get("bids") if (9 * 60 + 30 <= qdt[1] <= 14 * 60 + 57 and isinstance(q.get("bids"), list)) else None
        micro = compute_quote_microstructure(q, code=c6, tick_metrics=(tick_map or {}).get(c6))

        exec_res = simulate_buy_execution(
            track=track_name,
            open_px=open_px,
            pre_px=pre_px,
            up_px=up_px,
            desired_yuan=full_budget * w1,
            atr14_pct=_num(ord_item.get("atr14_pct")),
            high_px=high_px,
            low_px=low_px,
            close_px=_num(q.get("price")) or open_px,
            day_amount_yuan=_num(q.get("amount_yuan")) if qdt[1] >= 14 * 60 + 50 else None,
            prev_amount_yuan=_num(ord_item.get("prev_amount_yuan")),
            auction_amount_yuan=auc_amt,
            m1_0931=m1_0931,
            asks=asks_live if isinstance(asks_live, list) else None,
            bids=bids_live,
            wobi5=micro["wobi5"] if asks_live is not None else None,
            active_buy_ratio=micro["active_buy_ratio"] if asks_live is not None else None,
        )
        if not exec_res["filled"]:
            skipped.append({
                "sig_date": ord_item.get("signal_asof"),
                "entry_date": trade_date,
                "track": ord_item.get("track"),
                "code6": c6,
                "name": ord_item.get("name"),
                "open_pct": round(open_pct, 2),
                "skip_reason": exec_res["reason"],
            })
            _append_order_event(out, {
                "time": recorded_at, "trade_date": trade_date, "phase": "OPEN_MATCH_0931",
                "code": c6, "name": ord_item.get("name"), "status": "MISSED_OR_VETOED",
                "detail": exec_res["reason"],
            })
            changed = True
            continue

        fill_px = float(exec_res["fill_px"])
        qty = int(exec_res["qty"])
        gross = round(qty * fill_px, 2)
        buy_comm = max(MIN_FEE, round(gross * FEE_RATE, 2))
        buy_xfer = round(gross * TRANSFER_FEE_RATE, 2)
        fee = round(buy_comm + buy_xfer, 2)
        if gross + fee > cash:
            qty = int(math.floor((cash - MIN_FEE - 100.0) / (fill_px * (1.0 + FEE_RATE + TRANSFER_FEE_RATE)) / 100.0)) * 100
            if qty < 100:
                continue
            gross = round(qty * fill_px, 2)
            buy_comm = max(MIN_FEE, round(gross * FEE_RATE, 2))
            buy_xfer = round(gross * TRANSFER_FEE_RATE, 2)
            fee = round(buy_comm + buy_xfer, 2)

        cash = round(cash - (gross + fee), 2)
        actual_w_pct = round(gross / max(1.0, summ["equity"]) * 100.0, 1)
        part_tag = " · 流动性上限部分成交" if exec_res.get("partial") else ""
        split_tag = " · 水下分歧首笔60%建仓(余40%待09:40回站VWAP)" if use_split_60_40 else ""
        throt_str = f" · {' / '.join(throttle_tags)}" if throttle_tags else ""
        sig_asof_s = str(ord_item.get("signal_asof") or "")
        sig_ts = f"{sig_asof_s} 15:05:00" if track_name == "L-R9_Clean" else f"{sig_asof_s} 17:35:00"
        auc_ts = f"{trade_date} 09:25:05"
        exec_ts = str(recorded_at or "").replace("T", " ")[:19] or f"{trade_date} 09:30:10"
        dl_list = list(out.get("delivery_ledger") or [])
        fwd_pos_seq = sum(1 for t in (out.get("closed_trades") or []) if t.get("mode") == "live_forward") + len(open_pos) + 1
        pos_trade_id = f"FWD27-{fwd_pos_seq:03d}"
        dl_list.append({
            "fill_id": f"DL27-{sum(1 for r in dl_list if str(r.get('fill_id') or '').startswith('DL27-')) + 1:03d}",
            "trade_id": pos_trade_id,
            "datetime": exec_ts,
            "trigger_time": auc_ts,
            "code": c6,
            "name": str(ord_item.get("name") or c6),
            "track": track_name,
            "tier": tier_name,
            "side": "BUY",
            "action": "首笔60%建仓" if use_split_60_40 else "买入建仓",
            "order_px": exec_res["prot_limit_px"],
            "ref_px": round(open_px, 2),
            "fill_px": round(fill_px, 3),
            "slip_bps": exec_res["slip_bps"],
            "qty": qty,
            "gross_yuan": gross,
            "commission_yuan": buy_comm,
            "stamp_tax_yuan": 0.0,
            "transfer_fee_yuan": buy_xfer,
            "fees_yuan": fee,
            "net_cash_flow": round(-(gross + fee), 2),
            "cash_after": cash,
            "realized_pnl_yuan": "",
            "realized_ret_pct": "",
            "note": f"【买入理由】{ord_item.get('reason') or track_name}；{trade_date} 09:25 竞价 {open_pct:+.2f}% 锁保护限价 ≤{exec_res['prot_limit_px']:.2f}元 → {exec_ts[-8:]} 成交 {fill_px:.3f}元(滑点{exec_res['slip_bps']:.1f}bp)",
        })
        out["delivery_ledger"] = dl_list
        if use_split_60_40 and full_budget * 0.40 >= open_px * 100:
            pending_tranches.append({
                "code": c6,
                "name": str(ord_item.get("name") or c6),
                "track": track_name,
                "tier": tier_name,
                "trade_date": trade_date,
                "pre_px": pre_px,
                "up_px": up_px,
                "open_px": open_px,
                "atr14_pct": _num(ord_item.get("atr14_pct")) or 0.055,
                "rem_budget_yuan": round(full_budget * 0.40, 2),
            })
        open_pos.append({
            "trade_id": pos_trade_id,
            "mode": "live_forward",
            "code": c6,
            "name": str(ord_item.get("name") or c6),
            "track": track_name,
            "tier": tier_name,
            "theme": str(ord_item.get("theme") or ""),
            "sig_date": sig_asof_s,
            "signal_time": sig_ts,
            "auction_check_time": auc_ts,
            "entry_date": trade_date,
            "entry_time": exec_ts,
            "entry_open": round(open_px, 2),
            "entry_fill": round(fill_px, 4),
            "prot_limit_px": exec_res["prot_limit_px"],
            "buy_slip_bps": exec_res["slip_bps"],
            "part_pct": exec_res["part_pct"],
            "exec_source": exec_res["exec_source"],
            "open_pct": round(open_pct, 2),
            "qty": qty,
            "cost_basis": round(gross + fee, 2),
            "buy_comm": buy_comm,
            "buy_xfer": buy_xfer,
            "buy_fee": fee,
            "atr14_pct": _num(ord_item.get("atr14_pct")) or 0.055,
            "target_weight_pct": actual_w_pct,
            "sizing_note": f"{plan['sizing_note']}{throt_str}{part_tag}{split_tag}（买滑点 {exec_res['slip_bps']:.1f}bp · {exec_res['exec_source']}）",
            "reason": (
                f"{sig_ts} {ord_item.get('reason') or track_name} → {trade_date} 09:25 竞价开 {open_px:.2f}元({open_pct:+.2f}%，保护限价≤{exec_res['prot_limit_px']:.2f}元)，"
                f"实配仓位 {actual_w_pct:.1f}%（{exec_ts[-8:]} 成交 {fill_px:.3f}元 · 滑点 {exec_res['slip_bps']:.1f}bp）"
            ),
            "exit_rule": str(ord_item.get("exit_rule") or ""),
            "is_capacity_core": bool(ord_item.get("is_capacity_core")),
            "partial_riding": False,
            "partial_settled_in_closed": False,
            "recent_closes": [round(pre_px, 2)],
            "hold_days": 0,
            "t1_sealed": None,
            "last_px": round(_num(q.get("price")) or open_px, 2),
            "recorded_at": recorded_at,
        })
        _append_order_event(out, {
            "time": recorded_at, "trade_date": trade_date, "phase": "OPEN_MATCH_0931",
            "code": c6, "name": ord_item.get("name"), "status": "FILLED_TRANCHE1" if use_split_60_40 else "FILLED",
            "detail": (
                f"保护限价 {exec_res['prot_limit_px']:.2f}元 → 实盘撮合 {fill_px:.3f}元 × {qty}股 "
                f"（滑点 {exec_res['slip_bps']:.1f}bp，窗口参与率 {exec_res['part_pct']:.1f}%{split_tag}）"
            ),
        })
        changed = True

    if changed or not remaining_staged:
        out["cash"] = round(cash, 2)
        out["open_positions"] = open_pos
        out["staged_orders"] = remaining_staged
        out["pending_tranches"] = pending_tranches
        out["skipped_recent"] = skipped[-40:]
        if not remaining_staged:
            out["last_auction_exec_date"] = trade_date
        out["summary"] = recompute_summary(out)
    return out, changed


def execute_pending_tranches(
    state: dict[str, Any],
    quotes: dict[str, dict[str, Any]],
    trade_date: str,
    recorded_at: str,
    *,
    tick_map: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], bool]:
    """09:35–09:55 对水下分歧首笔 60% 仓位核验分时累计 VWAP 与盘口失衡 WOBI_5：回站均线则加满剩余 40%，否则停加省敞口。"""
    pending = list(state.get("pending_tranches") or [])
    if not pending:
        return state, False
    out = deepcopy(state)
    open_pos = list(out.get("open_positions") or [])
    cash = float(out.get("cash") or INIT_CAPITAL)
    summ = recompute_summary(out)
    still_pending: list[dict[str, Any]] = []
    changed = False

    for tr_item in pending:
        if tr_item.get("trade_date") != trade_date:
            changed = True
            continue
        c6 = bare_code(tr_item.get("code"))
        q = quotes.get(to_prefixed(c6))
        if not q:
            still_pending.append(tr_item)
            continue
        qdt = parse_quote_dt(str(q.get("time") or ""))
        px = _num(q.get("price"))
        if not qdt or qdt[0] != trade_date or qdt[1] < 9 * 60 + 35 or not px or px <= 0:
            still_pending.append(tr_item)
            continue

        pos = next((p for p in open_pos if bare_code(p.get("code")) == c6 and p.get("entry_date") == trade_date), None)
        if pos is None:
            changed = True
            continue

        micro = compute_quote_microstructure(q, code=c6, tick_metrics=(tick_map or {}).get(c6))
        cum_vwap = micro["cum_vwap"] or float(tr_item.get("open_px") or px)
        up_px = float(tr_item.get("up_px") or round_tick(px * 1.10))
        pre_px = float(tr_item.get("pre_px") or px)
        reclaimed = (px >= cum_vwap * 0.998) and (px < up_px - 0.01) and (micro["wobi5"] > -0.35)

        if not reclaimed:
            pos["sizing_note"] = f"{pos.get('sizing_note', '')} · 09:40未回站VWAP({px:.2f}<{cum_vwap:.2f})停加40%敞口"
            _append_order_event(out, {
                "time": recorded_at, "trade_date": trade_date, "phase": "TRANCHE2_VWAP_0942",
                "code": c6, "name": tr_item.get("name"), "status": "TRANCHE2_SKIPPED_WEAK_VWAP",
                "detail": f"现价 {px:.2f} 未站上累计 VWAP {cum_vwap:.2f} (WOBI_5={micro['wobi5']:+.2f})，纪律停加剩余 40% 防接飞刀",
            })
            changed = True
            continue

        bud2 = min(cash - MIN_FEE - 100.0, float(tr_item.get("rem_budget_yuan") or 0.0))
        res2 = simulate_buy_execution(
            track=str(tr_item.get("track") or "LHB-R3_B3"),
            open_px=px,
            pre_px=pre_px,
            up_px=up_px,
            desired_yuan=bud2,
            atr14_pct=_num(tr_item.get("atr14_pct")),
            asks=q.get("asks") if isinstance(q.get("asks"), list) else None,
            bids=q.get("bids") if isinstance(q.get("bids"), list) else None,
            wobi5=micro["wobi5"],
            active_buy_ratio=micro["active_buy_ratio"],
        )
        if res2.get("filled"):
            q2 = int(res2["qty"])
            f2_px = float(res2["fill_px"])
            g2 = round(q2 * f2_px, 2)
            c2_fee = max(MIN_FEE, round(g2 * FEE_RATE, 2))
            x2_fee = round(g2 * TRANSFER_FEE_RATE, 2)
            fee2 = round(c2_fee + x2_fee, 2)
            if q2 >= 100 and (g2 + fee2) <= cash:
                old_qty = int(pos["qty"])
                old_fill = float(pos["entry_fill"])
                new_qty = old_qty + q2
                new_avg_fill = (old_qty * old_fill + g2) / new_qty
                cash = round(cash - (g2 + fee2), 2)
                exec2_ts = str(recorded_at or "").replace("T", " ")[:19] or f"{trade_date} 09:40:05"
                pos["qty"] = new_qty
                pos["entry_fill"] = round(new_avg_fill, 4)
                pos["entry_time"] = f"{pos.get('entry_time') or (trade_date + ' 09:30:10')} + {exec2_ts[-8:]}"
                pos["buy_comm"] = round(float(pos.get("buy_comm") or pos.get("buy_fee") or 0.0) + c2_fee, 2)
                pos["buy_xfer"] = round(float(pos.get("buy_xfer") or 0.0) + x2_fee, 2)
                pos["buy_fee"] = round(float(pos.get("buy_fee") or 0.0) + fee2, 2)
                pos["cost_basis"] = round(float(pos.get("cost_basis") or 0.0) + g2 + fee2, 2)
                pos["target_weight_pct"] = round((new_qty * new_avg_fill) / max(1.0, summ["equity"]) * 100.0, 1)
                pos["sizing_note"] = f"{pos.get('sizing_note', '')} + 09:40回站VWAP确认加满40%({q2}股@{f2_px:.3f})"
                dl_list = list(out.get("delivery_ledger") or [])
                dl_list.append({
                    "fill_id": f"DL27-{sum(1 for r in dl_list if str(r.get('fill_id') or '').startswith('DL27-')) + 1:03d}",
                    "trade_id": pos.get("trade_id") or "",
                    "datetime": exec2_ts,
                    "trigger_time": f"{trade_date} 09:40:00",
                    "code": c6,
                    "name": str(tr_item.get("name") or c6),
                    "track": str(tr_item.get("track") or "LHB-R3_B3"),
                    "tier": str(tr_item.get("tier") or "A"),
                    "side": "BUY",
                    "action": "分时确认加仓40%",
                    "order_px": res2["prot_limit_px"],
                    "ref_px": round(px, 2),
                    "fill_px": round(f2_px, 3),
                    "slip_bps": res2["slip_bps"],
                    "qty": q2,
                    "gross_yuan": g2,
                    "commission_yuan": c2_fee,
                    "stamp_tax_yuan": 0.0,
                    "transfer_fee_yuan": x2_fee,
                    "fees_yuan": fee2,
                    "net_cash_flow": round(-(g2 + fee2), 2),
                    "cash_after": cash,
                    "realized_pnl_yuan": "",
                    "realized_ret_pct": "",
                    "note": f"09:40:00 确认回站累计 VWAP {cum_vwap:.2f} → {exec2_ts[-8:]} 补齐第 2 笔 40% 仓位",
                })
                out["delivery_ledger"] = dl_list
                _append_order_event(out, {
                    "time": recorded_at, "trade_date": trade_date, "phase": "TRANCHE2_VWAP_0942",
                    "code": c6, "name": tr_item.get("name"), "status": "FILLED_TRANCHE2",
                    "detail": f"现价 {px:.2f} 回站累计 VWAP {cum_vwap:.2f} (WOBI_5={micro['wobi5']:+.2f})，加仓 {q2}股@{f2_px:.3f}元",
                })
        changed = True

    if changed:
        out["cash"] = round(cash, 2)
        out["open_positions"] = open_pos
        out["pending_tranches"] = still_pending
        out["summary"] = recompute_summary(out)
    return out, changed


def update_intraday_watch_queue(
    state: dict[str, Any],
    quotes: dict[str, dict[str, Any]],
    intraday_5m_doc: dict[str, Any] | None,
    trade_date: str,
) -> tuple[dict[str, Any], bool]:
    """09:40+ 将实时五档快照与 `intraday_5m_latest.json` 双 5m 分时核验结果喂给 `watch_queue` 观察沙盒。"""
    out = deepcopy(state)
    wq = list(out.get("watch_queue") or [])
    if not wq:
        return out, False

    m5_by_code: dict[str, dict[str, Any]] = {}
    if isinstance(intraday_5m_doc, dict) and str(intraday_5m_doc.get("trade_date") or "") == trade_date:
        for grp in ("pullback_young", "first_board_s", "l_r9", "lhb_pick"):
            for r in intraday_5m_doc.get(grp) or []:
                if isinstance(r, dict) and bare_code(r.get("code")):
                    m5_by_code[bare_code(r.get("code"))] = r

    changed = False
    for item in wq:
        c6 = bare_code(item.get("code"))
        q = quotes.get(to_prefixed(c6))
        m5 = m5_by_code.get(c6)
        prev_snap = (item.get("live_px"), item.get("intraday_status"))
        if q:
            qdt = parse_quote_dt(str(q.get("time") or ""))
            if qdt and qdt[0] == trade_date:
                px = _num(q.get("price"))
                op = _num(q.get("open"))
                pre = _num(q.get("prev_close"))
                if px and pre and pre > 0:
                    item["live_px"] = round(px, 2)
                    item["live_pct"] = round((px / pre - 1.0) * 100.0, 2)
                    if op and op > 0:
                        item["open_pct"] = round((op / pre - 1.0) * 100.0, 2)
                        up_px = _num(q.get("limit_up")) or round_tick(pre * (1.0 + board_limit_pct(c6, item.get("name", "")) / 100.0))
                        sim = simulate_buy_execution(
                            track="LHB-R3_B3",
                            open_px=px,
                            pre_px=pre,
                            up_px=up_px,
                            desired_yuan=100_000.0,
                            asks=q.get("asks") if isinstance(q.get("asks"), list) else None,
                        )
                        if sim.get("filled"):
                            item["sim_fill_px"] = round(float(sim["fill_px"]), 3)
                            item["sim_slip_bps"] = sim["slip_bps"]
        if m5:
            lbl = str(m5.get("label_0940") or "")
            if lbl:
                item["intraday_status"] = f"09:40 分时核验：{lbl}"
        elif item.get("open_pct") is not None and "待次日" in str(item.get("intraday_status") or ""):
            item["intraday_status"] = f"09:25 竞价 {item['open_pct']:+.2f}% · 待 09:40 分时确认"
        if (item.get("live_px"), item.get("intraday_status")) != prev_snap:
            changed = True

    if changed:
        out["watch_queue"] = wq
    return out, changed


def mark_and_settle_close(
    state: dict[str, Any],
    quotes: dict[str, dict[str, Any]],
    trade_date: str,
    is_after_close: bool,
    recorded_at: str,
    *,
    is_tail_exit_window: bool = False,
    is_intraday_patrol: bool = False,
) -> tuple[dict[str, Any], bool]:
    """盘中刷新实时盯市并执行 T+2 无盈利垫破 VWAP 反核截亏；14:52 尾盘或收盘后执行标准 T+1 平仓撮合。"""
    out = deepcopy(state)
    open_pos = list(out.get("open_positions") or [])
    closed = list(out.get("closed_trades") or [])
    nav_rows = list(out.get("nav_series") or [])
    cash = float(out.get("cash") or INIT_CAPITAL)
    changed = False

    still_open: list[dict[str, Any]] = []
    already_settled = out.get("last_close_settle_date") == trade_date
    can_tail_exit = (is_tail_exit_window or is_after_close) and not already_settled
    can_anti_nuke = is_intraday_patrol and (not can_tail_exit) and (not already_settled)

    for pos in open_pos:
        c6 = bare_code(pos.get("code"))
        q = quotes.get(to_prefixed(c6))
        if q:
            qdt = parse_quote_dt(str(q.get("time") or ""))
            px = _num(q.get("price"))
            if qdt and qdt[0] == trade_date and px and px > 0:
                if pos.get("last_px") != round(px, 2):
                    pos["last_px"] = round(px, 2)
                    changed = True

        lhb_core_map = out.get("latest_lhb_core_exits") or {}
        lhb_veto_map = out.get("latest_lhb_vetos") or {}
        lhb_veto_dt = str(pos.get("pending_lhb_exit_asof") or out.get("latest_lhb_asof") or "")
        raw_core_alert = lhb_core_map.get(c6) or pos.get("pending_lhb_exit_alert") or (
            lhb_veto_map.get(c6) if ("红灯" in str(lhb_veto_map.get(c6) or "") or "彩田" in str(lhb_veto_map.get(c6) or "")) else None
        )
        prior_lhb_alert = (
            raw_core_alert
            if (raw_core_alert and str(pos.get("entry_date") or "") <= lhb_veto_dt < trade_date)
            else None
        )
        can_morning_lhb_exit = bool(
            (not already_settled)
            and (not can_tail_exit)
            and pos.get("partial_riding")
            and prior_lhb_alert
        )

        if not (can_tail_exit or can_anti_nuke or can_morning_lhb_exit):
            still_open.append(pos)
            continue

        if not q:
            still_open.append(pos)
            continue
        qdt = parse_quote_dt(str(q.get("time") or ""))
        c_px = _num(q.get("price"))
        pre_px = _num(q.get("prev_close"))
        h_px = _num(q.get("high")) or c_px
        l_px = _num(q.get("low")) or c_px
        if not qdt or qdt[0] != trade_date or not c_px or not pre_px or pre_px <= 0:
            still_open.append(pos)
            continue
        if can_morning_lhb_exit and not (can_tail_exit or can_anti_nuke) and qdt[1] < 9 * 60 + 30:
            still_open.append(pos)
            continue

        lim_pct = board_limit_pct(c6, pos.get("name", ""))
        dn_px = _num(q.get("limit_down")) or round_tick(pre_px * (1.0 - lim_pct / 100.0))
        day_pct = (c_px / pre_px - 1.0) * 100.0
        sealed_up = day_pct >= lim_pct - 0.25

        # A 股 T+1 铁律：建仓当日锁仓不可卖
        if pos.get("entry_date") == trade_date:
            if is_after_close and pos.get("last_hold_mark_date") != trade_date:
                pos["t1_sealed"] = sealed_up
                pos["hold_days"] = 1
                pos["last_hold_mark_date"] = trade_date
                rc_init = [float(x) for x in (pos.get("recent_closes") or []) if _num(x)]
                pos["recent_closes"] = [*rc_init, round(c_px, 2)][-9:]
                changed = True
            still_open.append(pos)
            continue

        entry_fill_ref = max(0.01, float(pos.get("entry_fill") or pos.get("entry_open") or c_px))
        cur_ret = c_px / entry_fill_ref - 1.0

        # V4 盘中 09:30+ 底仓盘后榜优先清仓 + 09:45–14:45 封单质量监控 + 同题材高标跳水联动 + 非对称反核巡检：
        if can_anti_nuke or can_morning_lhb_exit:
            if pos.get("partial_riding"):
                if prior_lhb_alert:
                    cur_hold = int(pos.get("hold_days") or 1) + (0 if pos.get("last_hold_mark_date") == trade_date else 1)
                    exit_reason = f"昨夜({lhb_veto_dt})公开龙虎榜触发底仓清仓信号：{prior_lhb_alert} → 次日早盘清仓剩余50%底仓"
                    is_anti_nuke_fire = False
                else:
                    still_open.append(pos)
                    continue
            else:
                # 1) 涨停封单峰值 + 连续快照衰减速度监控（买一封单/成交额 < 1.5% 且连续两次快照锐减 > 70% 触发阴影抢跑信号）
                asks_q = q.get("asks") if isinstance(q.get("asks"), list) else None
                bids_q = q.get("bids") if isinstance(q.get("bids"), list) else None
                if sealed_up and (asks_q is not None and len(asks_q) == 0) and bids_q:
                    seal_yuan = float(bids_q[0][0]) * float(bids_q[0][1]) * 100.0
                    if pos.get("peak_seal_date") != trade_date:
                        pos["peak_seal_date"] = trade_date
                        pos["peak_seal_yuan"] = round(seal_yuan, 2)
                        pos["seal_series"] = []
                    else:
                        pos["peak_seal_yuan"] = round(max(float(pos.get("peak_seal_yuan") or 0.0), seal_yuan), 2)
                    peak_s = float(pos.get("peak_seal_yuan") or seal_yuan)
                    amt_now = _num(q.get("amount_yuan")) or 0.0
                    retent = (seal_yuan / peak_s * 100.0) if peak_s > 0 else 100.0
                    seal_turn = (seal_yuan / amt_now * 100.0) if amt_now > 0 else 10.0

                    s_hist = list(pos.get("seal_series") or [])
                    prev_seal = float(s_hist[-1]["seal_yuan"]) if s_hist and _num(s_hist[-1].get("seal_yuan")) else 0.0
                    drop_prev = round((1.0 - seal_yuan / prev_seal) * 100.0, 2) if prev_seal > 0 else 0.0
                    if not s_hist or s_hist[-1].get("ts") != recorded_at:
                        s_hist.append({
                            "ts": recorded_at,
                            "seal_yuan": round(seal_yuan, 2),
                            "amount_yuan": round(amt_now, 2),
                            "seal_to_turnover_pct": round(seal_turn, 3),
                            "drop_from_prev_pct": drop_prev,
                        })
                        s_hist = s_hist[-12:]
                    pos["seal_series"] = s_hist
                    two_consec_70 = (
                        len(s_hist) >= 3
                        and float(s_hist[-2].get("drop_from_prev_pct") or 0.0) > 70.0
                        and float(s_hist[-1].get("drop_from_prev_pct") or 0.0) > 70.0
                    )
                    preemptive_shadow = bool(seal_turn < 1.5 and two_consec_70)
                    pos["seal_monitor"] = {
                        "seal_yuan": round(seal_yuan, 2),
                        "peak_seal_yuan": round(peak_s, 2),
                        "retention_pct": round(retent, 1),
                        "seal_to_turnover_pct": round(seal_turn, 2),
                        "consecutive_two_drops_gt70": two_consec_70,
                        "preemptive_shadow_signal": preemptive_shadow,
                    }
                    if preemptive_shadow and pos.get("seal_preemptive_date") != trade_date:
                        pos["seal_preemptive_date"] = trade_date
                        shadow_rows = list(out.get("seal_decay_shadow_records") or [])
                        shadow_rows.append({
                            "trade_date": trade_date,
                            "code": c6,
                            "name": str(pos.get("name") or c6),
                            "triggered_at": recorded_at,
                            "seal_yuan": round(seal_yuan, 2),
                            "amount_yuan": round(amt_now, 2),
                            "seal_to_turnover_pct": round(seal_turn, 3),
                            "drop_step1_pct": s_hist[-2]["drop_from_prev_pct"],
                            "drop_step2_pct": s_hist[-1]["drop_from_prev_pct"],
                            "shadow_lock_px": round(float(bids_q[0][0]), 2),
                        })
                        out["seal_decay_shadow_records"] = shadow_rows[-120:]
                        _append_order_event(out, {
                            "time": recorded_at, "trade_date": trade_date, "phase": "SEAL_PREEMPTIVE_SHADOW",
                            "code": c6, "name": pos.get("name"), "status": "SHADOW_PREEMPTIVE_LOCK",
                            "detail": (
                                f"封成比 {seal_turn:.2f}% (<1.5%) 且连续两帧买一封单锐减 "
                                f"{s_hist[-2]['drop_from_prev_pct']:.1f}% / {s_hist[-1]['drop_from_prev_pct']:.1f}% (>70%)，"
                                f"已记录阴影抢买一对照价 {float(bids_q[0][0]):.2f}元（待2027序列回测达标后启用自动抢跑）"
                            ),
                        })
                    elif peak_s >= 3.0e7 and retent <= 25.0 and seal_turn < 1.2 and pos.get("seal_alert_date") != trade_date:
                        pos["seal_alert_date"] = trade_date
                        _append_order_event(out, {
                            "time": recorded_at, "trade_date": trade_date, "phase": "SEAL_DECAY_MONITOR",
                            "code": c6, "name": pos.get("name"), "status": "SEAL_DECAY_ALERT",
                            "detail": f"涨停买一封单从峰值 {peak_s / 1e4:.0f}万 骤降至 {seal_yuan / 1e4:.0f}万（留存 {retent:.1f}%，封成比 {seal_turn:.2f}%），进入薄封严密监控",
                        })
                    changed = True

                if qdt[1] < 9 * 60 + 45:
                    still_open.append(pos)
                    continue

                # 2) 同题材最高连板龙头盘口联动（同步校验总龙 WOBI_5、涨停封单状态与炸板破分时 VWAP）
                theme_leaders = out.get("theme_leader_map") or {}
                th_ldr = theme_leaders.get(str(pos.get("theme") or ""))
                leader_collapsed = False
                ldr_note = ""
                if isinstance(th_ldr, dict) and bare_code(th_ldr.get("code")) not in ("", c6) and int(th_ldr.get("streak") or 0) >= 3:
                    lc6 = bare_code(th_ldr["code"])
                    lq = quotes.get(to_prefixed(lc6))
                    if lq and _num(lq.get("price")) and _num(lq.get("prev_close")):
                        l_px = float(lq["price"])
                        l_pre = float(lq["prev_close"])
                        l_hi = _num(lq.get("high")) or l_px
                        l_lim_pct = board_limit_pct(lc6, str(th_ldr.get("name") or ""))
                        l_up = _num(lq.get("limit_up")) or round_tick(l_pre * (1.0 + l_lim_pct / 100.0))
                        l_micro = compute_quote_microstructure(lq, code=lc6)
                        l_vw = l_micro["cum_vwap"] or l_px
                        l_ret = l_px / l_pre - 1.0
                        l_drop = (l_hi - l_px) / l_pre
                        l_asks = lq.get("asks") if isinstance(lq.get("asks"), list) else None
                        l_sealed = (l_px >= l_up - 0.02) and (l_asks is None or len(l_asks) == 0)
                        l_blown_board = (l_hi >= l_up - 0.02) and (not l_sealed)
                        pos["sector_leader_tape"] = {
                            "code": lc6,
                            "name": str(th_ldr.get("name") or lc6),
                            "streak": int(th_ldr.get("streak") or 3),
                            "price": round(l_px, 2),
                            "cum_vwap": round(l_vw, 3),
                            "wobi5": l_micro["wobi5"],
                            "sealed_up": l_sealed,
                            "blown_board": l_blown_board,
                        }
                        if (l_blown_board and l_px < l_vw * 0.998) or (l_px < l_vw * 0.992 and (l_ret <= -0.040 or l_drop >= 0.055)):
                            leader_collapsed = True
                            why_ldr = "炸板破VWAP先行联动" if l_blown_board else "跳水先行联动破VWAP"
                            ldr_note = f" · 同题材高标{th_ldr.get('name')}{why_ldr}(WOBI_5={l_micro['wobi5']:+.2f})"

                prov_hold = int(pos.get("hold_days") or 1) + (0 if pos.get("last_hold_mark_date") == trade_date else 1)
                micro = compute_quote_microstructure(q, code=c6)
                cum_vwap = micro["cum_vwap"] or ((float(_num(q.get("open")) or c_px) + h_px + l_px + c_px) / 4.0)
                below_vwap = c_px < cum_vwap * 0.995
                cost_cut_thr = -0.025 if leader_collapsed else -0.035
                day_cut_thr = -0.022 if leader_collapsed else -0.030
                t2_failed = prov_hold == 2 and cur_ret <= cost_cut_thr and (day_pct / 100.0) <= day_cut_thr
                deep_collapse = prov_hold >= 3 and cur_ret <= -0.060 and (day_pct / 100.0) <= -0.045
                if (not pos.get("t1_sealed")) and below_vwap and (t2_failed or deep_collapse):
                    hm_str = f"{qdt[1] // 60:02d}:{qdt[1] % 60:02d}"
                    anti_reason = f"盘中 {hm_str} T+2接力失败破VWAP反核截亏(浮亏{cur_ret * 100:.1f}% · 现{c_px:.2f}<VWAP {cum_vwap:.2f}{ldr_note})"
                    cur_hold = prov_hold
                    exit_reason = anti_reason
                    is_anti_nuke_fire = True
                else:
                    still_open.append(pos)
                    continue
        else:
            is_anti_nuke_fire = False
            # 确保同一交易日 14:52 尾盘与 15:06 收盘不会把 hold_days 重复 +1
            cur_hold = int(pos.get("hold_days") or 1)
            if pos.get("last_hold_mark_date") != trade_date:
                cur_hold += 1
                pos["hold_days"] = cur_hold
                pos["last_hold_mark_date"] = trade_date
                changed = True

            rc_hist = [float(x) for x in (pos.get("recent_closes") or []) if _num(x)]
            ma5_now = (sum(rc_hist[-4:]) + c_px) / (len(rc_hist[-4:]) + 1) if rc_hist else (entry_fill_ref * 1.03)
            ma10_now = (sum(rc_hist[-9:]) + c_px) / (len(rc_hist[-9:]) + 1) if rc_hist else (_num(pos.get("ma10_px")) or entry_fill_ref * 0.98)

            exit_reason = None
            if pos.get("partial_riding"):
                if prior_lhb_alert:
                    exit_reason = f"昨夜公开龙虎榜触发底仓清仓信号：{prior_lhb_alert} → 清仓剩余50%底仓"
                elif c_px < ma10_now or cur_hold >= 22:
                    exit_reason = (
                        f"剩余50%底仓尾盘现价 {c_px:.2f}元 跌破10日均线({ma10_now:.2f}元，较买入成本{cur_ret * 100:+.2f}%)，按趋势破位纪律清仓底仓"
                        if c_px < ma10_now
                        else f"剩余50%底仓持仓满波段周期上限({c_px:.2f}元，较买入成本{cur_ret * 100:+.2f}%)，按纪律落袋清仓"
                    )
                else:
                    if is_after_close:
                        pos["recent_closes"] = [*rc_hist, round(c_px, 2)][-9:]
                        pos["ma10_px"] = round(ma10_now, 2)
                        pos["exit_rule"] = f"剩余50%底仓10日均线趋势骑乘（当前10日线 {ma10_now:.2f}元；尾盘跌破MA10或见彩田主力净卖/散户红灯即清仓）"
                        changed = True
                    still_open.append(pos)
                    continue
            elif (
                pos.get("is_capacity_core")
                and (pos.get("t1_sealed") or cur_ret >= 0.08)
                and (not sealed_up)
                and (c_px >= ma5_now)
                and (cur_ret >= 0.05)
                and (not prior_lhb_alert)
                and int(pos.get("qty") or 0) >= 200
            ):
                # C1 容量主线首次断板未破 MA5：先止盈 50% 锁利，余 50% 改按 MA10 趋势骑乘
                half_qty = (int(pos["qty"]) // 200) * 100
                bids_half = q.get("bids") if ((is_tail_exit_window and not is_after_close) and isinstance(q.get("bids"), list)) else None
                half_res = simulate_sell_execution(
                    ref_px=c_px, pre_px=pre_px, dn_px=dn_px, qty=half_qty,
                    atr14_pct=_num(pos.get("atr14_pct")), high_px=h_px, low_px=l_px,
                    day_amount_yuan=_num(q.get("amount_yuan")), bids=bids_half,
                )
                if half_res["filled"]:
                    h_fill = float(half_res["fill_px"])
                    g_half = round(half_qty * h_fill, 2)
                    hc_comm = max(MIN_FEE, round(g_half * FEE_RATE, 2))
                    hc_tax = round(g_half * STAMP_TAX, 2)
                    hc_xfer = round(g_half * TRANSFER_FEE_RATE, 2)
                    hc_fee = round(hc_comm + hc_tax + hc_xfer, 2)
                    net_half = round(g_half - hc_fee, 2)
                    tot_q_prev = int(pos["qty"])
                    frac_h = half_qty / max(1, tot_q_prev)
                    alloc_c = round(float(pos.get("cost_basis") or 0.0) * frac_h, 2)
                    b_comm_h = round(float(pos.get("buy_comm") or pos.get("buy_fee") or 0.0) * frac_h, 2)
                    b_xfer_h = round(float(pos.get("buy_xfer") or 0.0) * frac_h, 2)
                    b_fee_h = round(float(pos.get("buy_fee") or 0.0) * frac_h, 2)
                    pnl_h = round(net_half - alloc_c, 2)
                    ret_h = round((net_half / max(1.0, alloc_c) - 1.0) * 100.0, 2)
                    cash = round(cash + net_half, 2)

                    pos["qty"] = tot_q_prev - half_qty
                    pos["cost_basis"] = round(float(pos.get("cost_basis") or 0.0) - alloc_c, 2)
                    pos["buy_comm"] = round(float(pos.get("buy_comm") or 0.0) - b_comm_h, 2)
                    pos["buy_xfer"] = round(float(pos.get("buy_xfer") or 0.0) - b_xfer_h, 2)
                    pos["buy_fee"] = round(float(pos.get("buy_fee") or 0.0) - b_fee_h, 2)
                    pos["partial_riding"] = True
                    pos["partial_settled_in_closed"] = True
                    pos["ma10_px"] = round(ma10_now, 2)
                    if is_after_close:
                        pos["recent_closes"] = [*rc_hist, round(c_px, 2)][-9:]
                    pos["exit_rule"] = f"剩余50%底仓10日均线趋势骑乘（当前10日线 {ma10_now:.2f}元；尾盘跌破MA10或见彩田主力净卖/散户红灯即清仓）"
                    base_tid = str(pos.get("trade_id") or f"FWD27-{len(closed) + 1:03d}")
                    exec_h_ts = str(recorded_at or "").replace("T", " ")[:19] or f"{trade_date} 14:52:05"
                    h_note = (
                        f"首次断板但尾盘股价 {c_px:.2f}元 稳站5日均线({ma5_now:.2f}元)上方且未见主力出货榜，"
                        f"按容量主线分批纪律先止盈50%仓位({half_qty}股@{h_fill:.3f}元，锁定净利{pnl_h:+,.2f}元/卖滑点{half_res['slip_bps']:.1f}bp)，"
                        f"剩余{pos['qty']}股底仓改按10日均线({ma10_now:.2f}元)趋势骑乘"
                    )
                    dl_list = list(out.get("delivery_ledger") or [])
                    dl_list.append({
                        "fill_id": f"DL27-{sum(1 for r in dl_list if str(r.get('fill_id') or '').startswith('DL27-')) + 1:03d}",
                        "trade_id": f"{base_tid}A",
                        "datetime": exec_h_ts,
                        "trigger_time": f"{trade_date} 14:50:00",
                        "code": c6, "name": str(pos.get("name") or c6),
                        "track": str(pos.get("track") or ""), "tier": str(pos.get("tier") or "S"),
                        "side": "SELL", "action": "止盈·断板站稳5日线半仓锁利(50%)",
                        "order_px": round(dn_px, 2), "ref_px": round(c_px, 2), "fill_px": round(h_fill, 3),
                        "slip_bps": half_res["slip_bps"], "qty": half_qty, "gross_yuan": g_half,
                        "commission_yuan": hc_comm, "stamp_tax_yuan": hc_tax, "transfer_fee_yuan": hc_xfer, "fees_yuan": hc_fee,
                        "net_cash_flow": net_half, "cash_after": cash,
                        "realized_pnl_yuan": pnl_h, "realized_ret_pct": ret_h,
                        "note": f"【半仓锁利交割】{h_note}",
                    })
                    out["delivery_ledger"] = dl_list
                    closed.append({
                        "trade_id": f"{base_tid}A",
                        "mode": "live_forward",
                        "code": c6, "name": str(pos.get("name") or c6),
                        "track": str(pos.get("track") or ""), "tier": str(pos.get("tier") or "S"),
                        "sig_date": str(pos.get("sig_date") or ""), "signal_time": str(pos.get("signal_time") or ""),
                        "entry_date": str(pos.get("entry_date") or ""),
                        "entry_time": str(pos.get("entry_time") or f"{pos.get('entry_date') or ''} 09:30:10"),
                        "exit_date": trade_date, "exit_signal_time": f"{trade_date} 14:50:00", "exit_time": exec_h_ts,
                        "exit_trigger_type": "止盈·断板站稳5日线半仓锁利",
                        "hold_days": max(1, cur_hold - 1), "qty": half_qty,
                        "entry_px": round(float(pos.get("entry_open") or 0.0), 2),
                        "entry_fill": round(float(pos.get("entry_fill") or 0.0), 3),
                        "prot_limit_px": pos.get("prot_limit_px"),
                        "buy_slip_bps": _num(pos.get("buy_slip_bps")) or 0.0,
                        "exit_px": round(c_px, 2), "exit_fill": round(h_fill, 3), "sell_slip_bps": half_res["slip_bps"],
                        "commission_yuan": round(b_comm_h + hc_comm, 2), "stamp_tax_yuan": hc_tax,
                        "transfer_fee_yuan": round(b_xfer_h + hc_xfer, 2), "fees_yuan": round(b_fee_h + hc_fee, 2),
                        "pnl_yuan": pnl_h, "ret_pct": ret_h,
                        "weight_pct": round(float(pos.get("target_weight_pct") or 0.0) * frac_h, 1),
                        "part_pct": _num(pos.get("part_pct")) or half_res["part_pct"],
                        "sizing_note": str(pos.get("sizing_note") or ""),
                        "entry_reason": str(pos.get("reason") or pos.get("entry_reason") or ""),
                        "exit_reason": f"[止盈·断板站稳5日线半仓锁利] {h_note}",
                    })
                    _append_order_event(out, {
                        "time": recorded_at, "trade_date": trade_date, "phase": "SPLIT50_PROFIT_LOCK",
                        "code": c6, "name": pos.get("name"), "status": "PARTIAL_50_LOCKED_RIDE_MA10",
                        "detail": h_note,
                    })
                    still_open.append(pos)
                    changed = True
                    continue
            else:
                if pos.get("track") == "L-R9_Clean":
                    if (not sealed_up) or cur_hold >= 6:
                        exit_reason = "X2 断板尾盘落袋/截亏" if cur_hold > 2 else "X2 T+2未连板尾盘离场"
                else:
                    if pos.get("t1_sealed"):
                        if (not sealed_up) or cur_hold >= 6:
                            exit_reason = "Wave_Close 连板断板尾盘锁利"
                    else:
                        if cur_hold == 2 and cur_ret <= 0.005:
                            exit_reason = "Wave_Close T+2未走强尾盘截亏"
                        elif cur_hold >= 4:
                            exit_reason = "Wave_Close T+4波段到期尾盘落袋"

        if not exit_reason:
            if is_after_close:
                rc_cur = [float(x) for x in (pos.get("recent_closes") or []) if _num(x)]
                pos["recent_closes"] = [*rc_cur, round(c_px, 2)][-9:]
            still_open.append(pos)
            continue

        bids_live = (
            q.get("bids")
            if ((is_anti_nuke_fire or (is_tail_exit_window and not is_after_close)) and isinstance(q.get("bids"), list))
            else None
        )
        sell_res = simulate_sell_execution(
            ref_px=c_px,
            pre_px=pre_px,
            dn_px=dn_px,
            qty=int(pos.get("qty") or 0),
            atr14_pct=_num(pos.get("atr14_pct")),
            high_px=h_px,
            low_px=l_px,
            day_amount_yuan=_num(q.get("amount_yuan")),
            bids=bids_live,
        )
        if not sell_res["filled"]:
            # 尾盘/收盘封死跌停零买盘，严禁虚构卖出！保留持仓顺延至开板日
            pos["exit_blocked_reason"] = sell_res["reason"]
            still_open.append(pos)
            _append_order_event(out, {
                "time": recorded_at, "trade_date": trade_date, "phase": "TAIL_EXIT_1455",
                "code": c6, "name": pos.get("name"), "status": "LOCKED_LIMIT_DOWN",
                "detail": sell_res["reason"],
            })
            changed = True
            continue

        sell_fill = float(sell_res["fill_px"])
        qty = int(pos.get("qty") or 0)
        gross_out = round(qty * sell_fill, 2)
        s_comm = max(MIN_FEE, round(gross_out * FEE_RATE, 2))
        s_tax = round(gross_out * STAMP_TAX, 2)
        s_xfer = round(gross_out * TRANSFER_FEE_RATE, 2)
        sell_fee = round(s_comm + s_tax + s_xfer, 2)
        net_out = round(gross_out - sell_fee, 2)
        cost_basis = float(pos.get("cost_basis") or 0.0)
        pnl = round(net_out - cost_basis, 2)
        ret_pct = round((net_out / cost_basis - 1.0) * 100.0, 2) if cost_basis > 0 else 0.0
        cash = round(cash + net_out, 2)
        fwd_idx = sum(1 for t in closed if t.get("mode") == "live_forward") + 1
        raw_tid = str(pos.get("trade_id") or f"FWD27-{fwd_idx:03d}")
        tr_id = f"{raw_tid}B" if pos.get("partial_settled_in_closed") else raw_tid
        exec_exit_ts = str(recorded_at or "").replace("T", " ")[:19] or f"{trade_date} 14:52:05"
        if is_anti_nuke_fire:
            exit_trig_type = "止损·盘中破VWAP反核"
            exit_sig_ts = f"{trade_date} {qdt[1] // 60:02d}:{qdt[1] % 60:02d}:00" if qdt else exec_exit_ts
        elif "公开龙虎榜触发底仓清仓" in str(exit_reason):
            exit_trig_type = "止盈·底仓见榜主力兑现清仓" if pnl >= 0 else "止损·底仓见榜主力兑现离场"
            exit_sig_ts = f"{trade_date} 09:30:00"
        elif "10日均线" in str(exit_reason) or pos.get("partial_riding"):
            exit_trig_type = "止盈·底仓破10日线清仓" if pnl >= 0 else "止损·底仓破10日线离场"
            exit_sig_ts = f"{trade_date} 14:50:00"
        elif "T+2未走强" in str(exit_reason):
            exit_trig_type = "止损·T+2未走强尾盘截亏"
            exit_sig_ts = f"{trade_date} 14:50:00"
        elif "T+4" in str(exit_reason):
            exit_trig_type = "止盈·T+4波段到期" if pnl >= 0 else "止损·T+4波段到期"
            exit_sig_ts = f"{trade_date} 14:50:00"
        elif pos.get("track") == "L-R9_Clean":
            exit_trig_type = "止盈·X2断板尾盘锁利" if pnl >= 0 else "止损·X2断板尾盘截亏"
            exit_sig_ts = f"{trade_date} 14:50:00"
        else:
            exit_trig_type = "止盈·连板断板尾盘锁利" if pnl >= 0 else "止损·断板回落尾盘平仓"
            exit_sig_ts = f"{trade_date} 14:50:00"

        phase_tag = (
            "盘中反核扫买盘"
            if is_anti_nuke_fire
            else ("14:52尾盘撮合" if (is_tail_exit_window and not is_after_close) else "收盘结算")
        )
        ev_phase = "INTRADAY_ANTI_NUKE" if is_anti_nuke_fire else "TAIL_EXIT_1455"
        buy_comm_prev = float(pos.get("buy_comm") or pos.get("buy_fee") or 0.0)
        buy_xfer_prev = float(pos.get("buy_xfer") or 0.0)
        tot_fees = round(float(pos.get("buy_fee") or 0.0) + sell_fee, 2)

        dl_list = list(out.get("delivery_ledger") or [])
        dl_list.append({
            "fill_id": f"DL27-{sum(1 for r in dl_list if str(r.get('fill_id') or '').startswith('DL27-')) + 1:03d}",
            "trade_id": tr_id,
            "datetime": exec_exit_ts,
            "trigger_time": exit_sig_ts,
            "code": c6,
            "name": str(pos.get("name") or c6),
            "track": str(pos.get("track") or ""),
            "tier": str(pos.get("tier") or "A"),
            "side": "SELL",
            "action": exit_trig_type,
            "order_px": round(dn_px, 2),
            "ref_px": round(c_px, 2),
            "fill_px": round(sell_fill, 3),
            "slip_bps": sell_res["slip_bps"],
            "qty": qty,
            "gross_yuan": gross_out,
            "commission_yuan": s_comm,
            "stamp_tax_yuan": s_tax,
            "transfer_fee_yuan": s_xfer,
            "fees_yuan": sell_fee,
            "net_cash_flow": net_out,
            "cash_after": cash,
            "realized_pnl_yuan": pnl,
            "realized_ret_pct": ret_pct,
            "note": f"{exit_reason}（{phase_tag} · 卖滑点 {sell_res['slip_bps']:.1f}bp）",
        })
        out["delivery_ledger"] = dl_list

        closed.append({
            "trade_id": tr_id,
            "mode": "live_forward",
            "code": c6,
            "name": str(pos.get("name") or c6),
            "track": str(pos.get("track") or ""),
            "tier": str(pos.get("tier") or "A"),
            "sig_date": str(pos.get("sig_date") or ""),
            "signal_time": str(pos.get("signal_time") or ""),
            "entry_date": str(pos.get("entry_date") or ""),
            "entry_time": str(pos.get("entry_time") or f"{pos.get('entry_date') or ''} 09:30:10"),
            "exit_date": trade_date,
            "exit_signal_time": exit_sig_ts,
            "exit_time": exec_exit_ts,
            "exit_trigger_type": exit_trig_type,
            "hold_days": max(1, cur_hold - 1),
            "qty": qty,
            "entry_px": round(float(pos.get("entry_open") or 0.0), 2),
            "entry_fill": round(float(pos.get("entry_fill") or 0.0), 3),
            "prot_limit_px": pos.get("prot_limit_px"),
            "buy_slip_bps": _num(pos.get("buy_slip_bps")) or 0.0,
            "exit_px": round(c_px, 2),
            "exit_fill": round(sell_fill, 3),
            "sell_slip_bps": sell_res["slip_bps"],
            "commission_yuan": round(buy_comm_prev + s_comm, 2),
            "stamp_tax_yuan": s_tax,
            "transfer_fee_yuan": round(buy_xfer_prev + s_xfer, 2),
            "fees_yuan": tot_fees,
            "pnl_yuan": pnl,
            "ret_pct": ret_pct,
            "weight_pct": float(pos.get("target_weight_pct") or 0.0),
            "part_pct": _num(pos.get("part_pct")) or sell_res["part_pct"],
            "sizing_note": str(pos.get("sizing_note") or ""),
            "entry_reason": str(pos.get("reason") or pos.get("entry_reason") or ""),
            "exit_reason": f"{exit_reason}（{phase_tag} · 卖滑点 {sell_res['slip_bps']:.1f}bp）",
        })
        _append_order_event(out, {
            "time": recorded_at, "trade_date": trade_date, "phase": ev_phase,
            "code": c6, "name": pos.get("name"), "status": "EXITED",
            "detail": f"{exit_reason}：参考价 {c_px:.2f} → 含滑成交 {sell_fill:.3f}元（卖滑点 {sell_res['slip_bps']:.1f}bp，净盈亏 {pnl:+,.2f}元）",
        })
        changed = True

    out["cash"] = round(cash, 2)
    out["open_positions"] = still_open
    out["closed_trades"] = closed

    if is_after_close and not already_settled:
        pos_val = sum(float(p.get("qty") or 0) * float(p.get("last_px") or p.get("entry_open") or 0.0) for p in still_open)
        eod_eq = round(cash + pos_val, 2)
        init_cap = float(out.get("init_capital") or INIT_CAPITAL)
        prev_hwm = max([init_cap] + [float(r.get("equity") or init_cap) for r in nav_rows])
        hwm = max(prev_hwm, eod_eq)
        eod_dd = round((eod_eq / hwm - 1.0) * 100.0, 2) if hwm > 0 else 0.0

        hs_q = quotes.get("sh000300")
        hs_base_px = _num(out.get("hs300_base_px")) or 4620.0
        prev_hs_nav = float(nav_rows[-1].get("hs300_nav") or 1.0) if nav_rows else 1.0
        if hs_q and _num(hs_q.get("price")):
            hs_nav = round(float(hs_q["price"]) / hs_base_px, 4)
        else:
            hs_nav = prev_hs_nav

        nav_entry = {
            "date": trade_date,
            "mode": "live_forward",
            "equity": eod_eq,
            "cash": round(cash, 2),
            "pos_val": round(pos_val, 2),
            "exposure_pct": round(pos_val / eod_eq * 100.0, 1) if eod_eq > 0 else 0.0,
            "n_pos": len(still_open),
            "nav": round(eod_eq / init_cap, 4),
            "dd_pct": eod_dd,
            "hs300_nav": hs_nav,
        }
        nav_rows = [r for r in nav_rows if r.get("date") != trade_date] + [nav_entry]
        out["nav_series"] = nav_rows
        out["last_close_settle_date"] = trade_date
        out["asof"] = trade_date
        changed = True

    if changed:
        out["updated_at"] = recorded_at
        out["summary"] = recompute_summary(out)
    return out, changed


def _load_json(path: Path | None) -> dict[str, Any] | None:
    if not path or not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def fetch_worker_paper_edge(trade_date: str, worker_url: str | None = None, timeout: int = 3) -> dict[str, Any] | None:
    """从 Cloudflare Durable Object (`GET /paper-edge`) 拉取当日亚分钟级 (09:20–09:25/09:30:10/09:40:05) L1 五档边缘快照。"""
    base = (worker_url if worker_url is not None else os.environ.get("LPPL_WORKER_URL", DEFAULT_WORKER_EDGE_URL)).strip().rstrip("/")
    if not base:
        return None
    try:
        resp = requests.get(
            f"{base}/paper-edge",
            params={"date": trade_date},
            headers={"Origin": "https://careypang.github.io", "User-Agent": "lppl-paper-sync"},
            timeout=timeout,
        )
        if resp.status_code == 200:
            doc = resp.json()
            if isinstance(doc, dict) and doc.get("ready") and doc.get("trade_date") == trade_date:
                return doc
    except (requests.RequestException, ValueError):
        return None
    return None


def _load_csv_rows(path: Path | None) -> list[dict[str, Any]]:
    if not path or not path.is_file():
        return []
    try:
        with path.open("r", encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))
    except OSError:
        return []


def merge_worker_edge_snapshot(
    state: dict[str, Any],
    edge_doc: dict[str, Any] | None,
    quotes: dict[str, dict[str, Any]],
    trade_date: str,
    auction_factor_rows: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]], list[dict[str, Any]], bool]:
    """将 Cloudflare DO 09:20–09:25 四帧竞价轨迹与 09:30:10 毫秒级五档快照合并入账本，彻底消除 Actions 排队延迟。"""
    if not isinstance(edge_doc, dict) or not edge_doc.get("ready") or edge_doc.get("trade_date") != trade_date:
        return state, quotes, auction_factor_rows, False
    out = deepcopy(state)
    merged_quotes = deepcopy(quotes)
    fac_rows = list(auction_factor_rows)
    changed = False

    # 1. 合并 DO 采集的 09:19:50 / 09:20 / 09:22 / 09:24 / 09:25 竞价五档序列与撤单比/末90s斜率因子
    do_frames = edge_doc.get("auction_frames") or {}
    do_metrics = edge_doc.get("auction_metrics") or {}
    if isinstance(do_frames, dict) and do_frames:
        traj_root = {"trade_date": trade_date, "by_code": {}}
        existing_by_code = ((out.get("auction_trajectories") or {}).get("by_code") or {}) if (out.get("auction_trajectories") or {}).get("trade_date") == trade_date else {}
        for c6, flist in do_frames.items():
            if not isinstance(flist, list):
                continue
            norm_f = [
                {
                    "hm": str(f.get("stage") or "")[:5],
                    "stage": f.get("stage"),
                    "px": f.get("px"),
                    "pct": f.get("pct"),
                    "bid1_lots": f.get("bid1_lots"),
                    "bid_depth_yuan": f.get("bid_depth_yuan"),
                    "ask_depth_yuan": f.get("ask_depth_yuan"),
                    "wobi5": f.get("wobi5"),
                }
                for f in flist if isinstance(f, dict)
            ]
            traj_root["by_code"][bare_code(c6)] = norm_f or existing_by_code.get(bare_code(c6), [])
        out["auction_trajectories"] = traj_root
        changed = True

    seen_fac = {(str(r.get("trade_date")), bare_code(r.get("code"))) for r in fac_rows}
    if isinstance(do_metrics, dict):
        for c6, m in do_metrics.items():
            bc = bare_code(c6)
            if not bc or not isinstance(m, dict) or int(m.get("n_frames") or 0) < 2:
                continue
            if (trade_date, bc) not in seen_fac:
                seen_fac.add((trade_date, bc))
                fac_rows.append({
                    "trade_date": trade_date,
                    "code": bc,
                    "n_frames": m.get("n_frames"),
                    "early_peak_pct": m.get("early_peak_pct"),
                    "final_open_pct": m.get("final_open_pct"),
                    "trial_cancel_ratio_0920": m.get("trial_cancel_ratio_0920"),
                    "late_90s_bid_slope_pct": m.get("late_90s_bid_slope_pct"),
                    "late_90s_px_slope_pct": m.get("late_90s_px_slope_pct"),
                    "final_bid_depth_yuan": m.get("final_bid_depth_yuan"),
                    "signal": m.get("signal"),
                    "recorded_at": edge_doc.get("updated_at") or "",
                })
                changed = True

    out["edge_sync"] = {
        "trade_date": trade_date,
        "stages_completed": edge_doc.get("stages_completed") or [],
        "auction_factor_samples": len(fac_rows),
        "auction_factor_target": AUCTION_FACTOR_MIN_SAMPLES,
        "auction_factor_gate_active": len(fac_rows) >= AUCTION_FACTOR_MIN_SAMPLES,
        "updated_at": edge_doc.get("updated_at"),
    }

    # 2. 若当日早盘撮合尚未完成且 DO 已在 09:30:10 精确抓取到开盘五档盘口，用 09:30:10 边缘五档替换延迟行情！
    q0930 = edge_doc.get("quotes_093010") or {}
    if out.get("last_auction_exec_date") != trade_date and isinstance(q0930, dict):
        for c6, eq in q0930.items():
            pref = to_prefixed(c6)
            if not pref or not isinstance(eq, dict):
                continue
            eb = eq.get("book") or {}
            merged_quotes[pref] = {
                **merged_quotes.get(pref, {}),
                "price": eq.get("price"),
                "prev_close": eq.get("prev_close"),
                "open": eq.get("open"),
                "high": eq.get("high"),
                "low": eq.get("low"),
                "time": eq.get("time") or f"{trade_date.replace('-', '')}093010",
                "bids": eb.get("bids") or [],
                "asks": eb.get("asks") or [],
                "amount_yuan": eb.get("amount_yuan"),
                "volume_lots": eb.get("volume_lots"),
                "outer_lots": eb.get("outer_lots"),
                "inner_lots": eb.get("inner_lots"),
                "limit_up": eb.get("limit_up"),
                "limit_down": eb.get("limit_down"),
                "edge_093010": True,
            }
            changed = True

    return out, merged_quotes, fac_rows, changed


def _write_csv(path: Path, cols: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k, "") for k in cols})


def classify_wujiang_node_live(
    daily_review: dict[str, Any] | None,
    relay_therm: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """乌江望月三态情绪节点仓位机：退潮空仓(0%) -> 混沌试错(单笔<=8%) -> 主升重仓(主板28%/创业板25%)。"""
    dr = daily_review or {}
    mkt_reg = dr.get("market_regime") or dr.get("regime") or {}
    mkt_view = dr.get("market") or {}
    lr7_node = dr.get("l_r7") or {}

    blocked = bool(mkt_reg.get("block_entry") or lr7_node.get("regime_blocked"))
    up = _num(mkt_reg.get("breadth"))
    if up is None:
        up = 0.50
    zb = _num(mkt_reg.get("bomb_rate") or mkt_view.get("break_rate")) or 0.25
    yzt_pct = _num(mkt_view.get("prev_lu_avg_pct") or mkt_reg.get("prev_lu_avg_pct")) or 0.5
    maxh = int(_num(mkt_view.get("max_streak") or lr7_node.get("max_streak")) or 3)
    top_ilim = int(_num(mkt_view.get("top_theme_lu") or lr7_node.get("top_theme_lu")) or 3)

    if blocked or up < 0.32 or zb >= 0.42:
        return {
            "state": "halted",
            "node": "retreat_empty",
            "label": "退潮空仓节点（新开 0%）",
            "single_w": 0.0,
            "max_exposure": 0.0,
            "mult": 0.0,
            "reason": f"大盘红盘率{up * 100:.1f}%、炸板率{zb * 100:.1f}%，处于亏钱退潮期空仓避险",
        }
    if isinstance(relay_therm, dict) and int(relay_therm.get("n_sample") or 0) > 0:
        lu_op = float(relay_therm.get("lu_open_mean_pct") or 0.0)
        lu_nk = float(relay_therm.get("lu_nuke_pct") or 0.0)
        if lu_op <= -1.20 or lu_nk >= 22.0:
            return {
                "state": "halted",
                "node": "retreat_empty",
                "label": "早盘核按钮退潮（新开 0%）",
                "single_w": 0.0,
                "max_exposure": 0.0,
                "mult": 0.0,
                "reason": f"09:25昨涨停平均开盘{lu_op:+.2f}%、深水核按钮占比{lu_nk:.1f}%，接力冰封放弃开仓",
            }

    relay_ok = True if not isinstance(relay_therm, dict) or not relay_therm.get("n_sample") else (float(relay_therm.get("lu_open_mean_pct") or 0.0) >= 0.10)
    if top_ilim >= 3 and maxh >= 3 and yzt_pct >= 0.5 and up >= 0.42 and zb < 0.36 and relay_ok:
        return {
            "state": "normal_active",
            "node": "main_wave_heavy",
            "label": "主升重仓节点（主板28%/创业板25%集中最强总龙 · 总敞口≤56%）",
            "single_w": 0.28,
            "max_exposure": 0.56,
            "mult": 1.0,
            "reason": f"主线单日{top_ilim}家涨停共振、最高{maxh}板拓展高度、昨板溢价{yzt_pct:+.2f}%、红盘率{up * 100:.1f}%，进入主升重仓进攻节点",
        }
    return {
        "state": "cautious_cap",
        "node": "chaos_probe",
        "label": "混沌试错节点（单笔 ≤ 8% 轻仓探路 · 总敞口 ≤ 20%）",
        "single_w": 0.08,
        "max_exposure": 0.20,
        "mult": 0.32,
        "reason": f"市场连板高度{maxh}板、最强题材{top_ilim}家涨停、红盘率{up * 100:.1f}%，处于过渡试错节点，仅用8%轻仓试错拿先手",
    }


def stage_wujiang_from_published(
    wj_state: dict[str, Any],
    daily_review: dict[str, Any] | None,
    lhb_seats: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """为乌江望月子账户筛选下一交易日主线高辨识度裸K领涨候选（支持00/60主板 + 300创业板20cm）。"""
    out = deepcopy(wj_state)
    dr = daily_review or {}
    sig_asof = str(dr.get("asof") or "")
    if not sig_asof:
        return out
    node_info = classify_wujiang_node_live(dr)
    out["regime_budget"] = {**node_info, "signal_asof": sig_asof}
    out["staged_asof"] = sig_asof
    if node_info["single_w"] <= 0:
        out["staged_orders"] = []
        return out

    lhb_vetos = _extract_lhb_veto_codes(lhb_seats)
    held = {bare_code(p.get("code")) for p in (out.get("open_positions") or [])}
    summ = recompute_summary(out)
    eq_now = summ["equity"]
    dd_now = summ["current_dd_pct"]
    dd_mult = 0.25 if dd_now <= -15.0 else (0.50 if dd_now <= -8.0 else 1.0)

    lr7_node = dr.get("l_r7") or {}
    l3_rule_picks: list[dict[str, Any]] = []
    for r in dr.get("rules") or []:
        if isinstance(r, dict) and r.get("key") == "L3":
            l3_rule_picks = [p for p in (r.get("picks") or []) if isinstance(p, dict)]
            break
    raw_picks = (
        list(lr7_node.get("lr9_picks") or [])
        + list(lr7_node.get("clean_picks") or [])
        + l3_rule_picks
        + list(lr7_node.get("picks") or [])
    )
    staged: list[dict[str, Any]] = []
    seen_c: set[str] = set(held)
    for p in raw_picks:
        if len(staged) >= 2:
            break
        if not isinstance(p, dict) or p.get("vetoed"):
            continue
        c6 = bare_code(p.get("code"))
        px = _num(p.get("close"))
        if not c6 or c6 in seen_c or c6 in lhb_vetos or not px or px <= 0:
            continue
        if not c6.startswith(("00", "60", "300", "301")):
            continue
        is_20 = c6.startswith(("300", "301"))
        amt_p = _num(p.get("amount"))
        if amt_p is not None and amt_p < 3.0e8:
            continue
        amp_p = _num(p.get("amplitude_pct"))
        if amp_p is not None and amp_p > (15.0 if is_20 else 11.5):
            continue
        streak = int(_num(p.get("streak")) or 1)
        if streak > 3:
            continue
        # W5 涨跌停制度波动率等风险配平（主板10cm 1.0x -> 8%/28%；创业板20cm 0.5x -> 4%/14%，零额外魔法参数）
        vol_parity_mult = 0.50 if is_20 else 1.0
        target_w = float(node_info["single_w"]) * vol_parity_mult * dd_mult
        bud = round(min(float(out.get("cash") or INIT_CAPITAL) * 0.95, eq_now * target_w), 2)
        est_qty = int(math.floor(bud / (px * 1.02) / 100.0)) * 100
        if est_qty < 100:
            continue
        lim_pct = board_limit_pct(c6, str(p.get("name") or ""))
        up_est = round_tick(px * (1.0 + lim_pct / 100.0))
        omax = 9.5 if is_20 else 6.5
        omin = -2.0 if is_20 else -1.5
        track_lbl = "WJ_20cm_Dragon" if is_20 else "WJ_Main_Dragon"
        sz_note = (
            f"{node_info['label']} · 创业板20cm等风险折半拟配 {target_w * 100:.1f}%"
            if is_20
            else f"{node_info['label']} · 拟配 {target_w * 100:.1f}%"
        )
        seen_c.add(c6)
        staged.append({
            "track": track_lbl,
            "code": c6,
            "name": str(p.get("name") or c6),
            "tier": "S" if node_info["node"] == "main_wave_heavy" else "A",
            "signal_asof": sig_asof,
            "ref_close": round(px, 2),
            "prev_amount_yuan": amt_p,
            "lim_t0": True,
            "open_min_pct": omin,
            "open_max_pct": omax,
            "open_min_px": round(px * (1.0 + omin / 100.0), 2),
            "open_max_px": round(px * (1.0 + omax / 100.0), 2),
            "max_prot_px": min(up_est - 0.01, round_tick(px * 1.078)),
            "prot_rule": "09:25弱转强高开首分买入 或 09:35放量突破分时均价线半路点火",
            "exit_rule": "首日未封板次日09:35–09:45破均价快刀立砍；首日封板沿5日均线锁仓吃主升",
            "target_weight_pct": round(target_w * 100.0, 1),
            "budget_yuan": bud,
            "est_qty": est_qty,
            "sizing_note": sz_note,
            "reason": f"{sig_asof} 主线{streak}板高辨识度干净K线龙头（{p.get('reason') or '主线领涨'}，收盘{px:.2f}元）",
        })
    out["staged_orders"] = staged
    out["summary"] = recompute_summary(out)
    return out


def step_wujiang_live_account(
    wj_state: dict[str, Any],
    quotes: dict[str, dict[str, Any]],
    trade_date: str,
    minute: int,
    recorded_at: str,
    *,
    relay_therm: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], bool]:
    """乌江望月子账户盘中快刀止损(09:35–09:48)、右侧确认建仓(09:30–09:45)与尾盘MA5主升结算(14:50+)。"""
    out = deepcopy(wj_state)
    open_pos = list(out.get("open_positions") or [])
    closed = list(out.get("closed_trades") or [])
    dl_list = list(out.get("delivery_ledger") or [])
    staged = list(out.get("staged_orders") or [])
    skipped = list(out.get("skipped_recent") or [])
    nav_rows = list(out.get("nav_series") or [])
    cash = float(out.get("cash") or INIT_CAPITAL)
    changed = False

    # 1) 09:35–14:45 首日未封板试错单「早盘快刀斩乱麻」
    still_open: list[dict[str, Any]] = []
    if 9 * 60 + 35 <= minute < 14 * 60 + 50 and out.get("last_close_settle_date") != trade_date:
        for pos in open_pos:
            c6 = bare_code(pos.get("code"))
            q = quotes.get(to_prefixed(c6))
            if not q or pos.get("entry_date") == trade_date or pos.get("t1_sealed"):
                if q and _num(q.get("price")):
                    pos["last_px"] = round(float(q["price"]), 2)
                still_open.append(pos)
                continue
            px = _num(q.get("price"))
            op = _num(q.get("open"))
            pre = _num(q.get("prev_close"))
            qdt = parse_quote_dt(str(q.get("time") or ""))
            if not qdt or qdt[0] != trade_date or not px or not pre or pre <= 0:
                still_open.append(pos)
                continue
            pos["last_px"] = round(px, 2)
            is_20 = c6.startswith(("300", "301", "688"))
            micro = compute_quote_microstructure(q, code=c6)
            vw = micro["cum_vwap"] or px
            entry_f = max(0.01, float(pos.get("entry_fill") or px))
            ret_cost = px / entry_f - 1.0
            day_r = px / pre - 1.0
            low_open_cut = (op or px) < pre * (0.991 if is_20 else 0.997) and px < vw * (0.992 if is_20 else 0.996) and ret_cost < 0.02
            fade_cut = day_r <= (-0.020 if is_20 else -0.012) and px < vw * (0.991 if is_20 else 0.995) and ret_cost < 0.02
            if low_open_cut or fade_cut:
                lim_p = board_limit_pct(c6, pos.get("name", ""))
                dn_px = _num(q.get("limit_down")) or round_tick(pre * (1.0 - lim_p / 100.0))
                s_res = simulate_sell_execution(
                    ref_px=px, pre_px=pre, dn_px=dn_px, qty=int(pos["qty"]),
                    atr14_pct=_num(pos.get("atr14_pct")), bids=q.get("bids") if isinstance(q.get("bids"), list) else None,
                )
                if s_res["filled"]:
                    sf = float(s_res["fill_px"])
                    q_s = int(pos["qty"])
                    g_s = round(q_s * sf, 2)
                    sc = max(MIN_FEE, round(g_s * FEE_RATE, 2))
                    stx = round(g_s * STAMP_TAX, 2)
                    sxf = round(g_s * TRANSFER_FEE_RATE, 2)
                    sfee = round(sc + stx + sxf, 2)
                    net_s = round(g_s - sfee, 2)
                    pnl_s = round(net_s - float(pos.get("cost_basis") or 0.0), 2)
                    ret_s = round((net_s / max(1.0, float(pos.get("cost_basis") or 1.0)) - 1.0) * 100.0, 2)
                    cash = round(cash + net_s, 2)
                    trig_lbl = "止盈·早盘转弱快刀锁利" if pnl_s >= 0 else "止损·早盘不及预期快刀砍仓"
                    ts_s = str(recorded_at).replace("T", " ")[:19]
                    rsn_s = f"买入首日未封板，次日早盘现价 {px:.2f}元 跌破分时均价线 {vw:.2f}元（当日{day_r * 100:+.2f}%），触发乌江早盘快刀纪律立即离场（成交@{sf:.3f}元，卖滑点{s_res['slip_bps']:.1f}bp）"
                    dl_list.append({
                        "fill_id": f"WD27-{sum(1 for r in dl_list if str(r.get('fill_id') or '').startswith('WD27-')) + 1:03d}",
                        "trade_id": pos.get("trade_id") or "",
                        "datetime": ts_s, "trigger_time": ts_s,
                        "code": c6, "name": pos.get("name"), "track": pos.get("track"), "tier": pos.get("tier"),
                        "side": "SELL", "action": trig_lbl, "order_px": round(dn_px, 2), "ref_px": round(px, 2),
                        "fill_px": round(sf, 3), "slip_bps": s_res["slip_bps"], "qty": q_s, "gross_yuan": g_s,
                        "commission_yuan": sc, "stamp_tax_yuan": stx, "transfer_fee_yuan": sxf, "fees_yuan": sfee,
                        "net_cash_flow": net_s, "cash_after": cash, "realized_pnl_yuan": pnl_s, "realized_ret_pct": ret_s,
                        "note": f"【快刀卖出·{trig_lbl}】{rsn_s}",
                    })
                    closed.append({
                        "trade_id": pos.get("trade_id") or "", "mode": "live_forward",
                        "code": c6, "name": pos.get("name"), "track": pos.get("track"), "tier": pos.get("tier"),
                        "sig_date": pos.get("sig_date", ""), "signal_time": pos.get("signal_time", ""),
                        "entry_date": pos.get("entry_date", ""), "entry_time": pos.get("entry_time", ""),
                        "exit_date": trade_date, "exit_signal_time": ts_s, "exit_time": ts_s,
                        "exit_trigger_type": trig_lbl, "hold_days": max(1, int(pos.get("hold_days") or 1)),
                        "qty": q_s, "entry_px": pos.get("entry_open", px), "entry_fill": pos.get("entry_fill", px),
                        "prot_limit_px": pos.get("prot_limit_px"), "buy_slip_bps": pos.get("buy_slip_bps", 0.0),
                        "exit_px": round(px, 2), "exit_fill": round(sf, 3), "sell_slip_bps": s_res["slip_bps"],
                        "commission_yuan": round(float(pos.get("buy_comm") or 0.0) + sc, 2), "stamp_tax_yuan": stx,
                        "transfer_fee_yuan": round(float(pos.get("buy_xfer") or 0.0) + sxf, 2),
                        "fees_yuan": round(float(pos.get("buy_fee") or 0.0) + sfee, 2),
                        "pnl_yuan": pnl_s, "ret_pct": ret_s, "weight_pct": pos.get("target_weight_pct", 8.0),
                        "part_pct": s_res["part_pct"], "sizing_note": pos.get("sizing_note", ""),
                        "entry_reason": pos.get("entry_reason") or pos.get("reason") or "",
                        "exit_reason": f"[{trig_lbl}] {rsn_s}",
                    })
                    changed = True
                    continue
            still_open.append(pos)
        open_pos = still_open

    # 2) 09:30–09:45 右侧确认买入（竞价弱转强高开 或 分时突破均价半路点火）
    if staged and 9 * 60 + 30 <= minute <= 9 * 60 + 50 and out.get("last_auction_exec_date") != trade_date:
        rem_staged: list[dict[str, Any]] = []
        rb_w = out.get("regime_budget") or {}
        if isinstance(relay_therm, dict) and relay_therm.get("lu_open_mean_pct") is not None and float(relay_therm.get("lu_open_mean_pct") or 0) <= -1.2:
            for s_it in staged:
                skipped.append({
                    "sig_date": s_it.get("signal_asof"), "entry_date": trade_date, "track": s_it.get("track"),
                    "code6": s_it.get("code"), "name": s_it.get("name"), "open_pct": 0.0,
                    "skip_reason": f"09:25昨涨停平均开盘{relay_therm['lu_open_mean_pct']:+.2f}%接力冰封，节点仓位机切换空仓撤单",
                })
            staged = []
            out["last_auction_exec_date"] = trade_date
            changed = True
        for s_it in staged:
            if len(open_pos) >= 2:
                break
            c6 = bare_code(s_it.get("code"))
            q = quotes.get(to_prefixed(c6))
            if not q or not _num(q.get("open")) or not _num(q.get("prev_close")):
                rem_staged.append(s_it)
                continue
            op, pre = float(q["open"]), float(q["prev_close"])
            px = float(_num(q.get("price")) or op)
            op_pct = (op / pre - 1.0) * 100.0
            lim_p = board_limit_pct(c6, s_it.get("name", ""))
            up_px = _num(q.get("limit_up")) or round_tick(pre * (1.0 + lim_p / 100.0))
            if op >= up_px - 0.01 and (_num(q.get("high")) or op) <= up_px + 0.01:
                skipped.append({
                    "sig_date": s_it.get("signal_asof"), "entry_date": trade_date, "track": s_it.get("track"),
                    "code6": c6, "name": s_it.get("name"), "open_pct": round(op_pct, 2),
                    "skip_reason": "09:25一字涨停封死零卖盘，按纪律撤单不虚计成交",
                })
                changed = True
                continue
            omax = float(s_it.get("open_max_pct") or 6.5)
            omin = float(s_it.get("open_min_pct") or -1.5)
            micro = compute_quote_microstructure(q, code=c6)
            vw = micro["cum_vwap"] or op
            is_auct_ok = 1.5 <= op_pct < omax
            is_half_ok = (not is_auct_ok) and (minute >= 9 * 60 + 35) and (omin <= op_pct < 1.5) and (px >= vw * 1.003) and (px >= pre * 1.015)
            if not (is_auct_ok or is_half_ok):
                if minute >= 9 * 60 + 42:
                    skipped.append({
                        "sig_date": s_it.get("signal_asof"), "entry_date": trade_date, "track": s_it.get("track"),
                        "code6": c6, "name": s_it.get("name"), "open_pct": round(op_pct, 2),
                        "skip_reason": f"开盘{op_pct:+.2f}%且09:40前未出现放量突破分时均价线的右侧点火确认，纪律放弃",
                    })
                    changed = True
                else:
                    rem_staged.append(s_it)
                continue
            ref_in = op if is_auct_ok else px
            bud = min(cash - MIN_FEE - 100.0, float(s_it.get("budget_yuan") or 80_000.0))
            b_res = simulate_buy_execution(
                track="L-R9_Clean", open_px=ref_in, pre_px=pre, up_px=up_px, desired_yuan=bud,
                asks=q.get("asks") if isinstance(q.get("asks"), list) else None,
            )
            if not b_res["filled"]:
                skipped.append({
                    "sig_date": s_it.get("signal_asof"), "entry_date": trade_date, "track": s_it.get("track"),
                    "code6": c6, "name": s_it.get("name"), "open_pct": round(op_pct, 2), "skip_reason": b_res["reason"],
                })
                changed = True
                continue
            qb = int(b_res["qty"])
            fb = float(b_res["fill_px"])
            gb = round(qb * fb, 2)
            bc = max(MIN_FEE, round(gb * FEE_RATE, 2))
            bx = round(gb * TRANSFER_FEE_RATE, 2)
            bf = round(bc + bx, 2)
            if gb + bf > cash:
                continue
            cash = round(cash - (gb + bf), 2)
            tid = f"WJF27-{sum(1 for t in closed if t.get('mode') == 'live_forward') + len(open_pos) + 1:03d}"
            ts_b = str(recorded_at).replace("T", " ")[:19]
            style_s = f"09:25弱转强高开{op_pct:+.2f}%首分确认" if is_auct_ok else f"早盘放量突破分时均价线({px:.2f}>{vw:.2f}元)右侧半路点火"
            full_b_rsn = f"【{rb_w.get('label', '乌江节点')}】{s_it.get('reason')} → {trade_date} {style_s}，实配{s_it.get('target_weight_pct')}%（{qb}股@{fb:.3f}元，买滑点{b_res['slip_bps']:.1f}bp）"
            dl_list.append({
                "fill_id": f"WD27-{sum(1 for r in dl_list if str(r.get('fill_id') or '').startswith('WD27-')) + 1:03d}",
                "trade_id": tid, "datetime": ts_b, "trigger_time": f"{trade_date} 09:25:05",
                "code": c6, "name": s_it.get("name"), "track": s_it.get("track"), "tier": s_it.get("tier"),
                "side": "BUY", "action": "主升重仓建仓" if s_it.get("tier") == "S" else "混沌试错探路",
                "order_px": b_res["prot_limit_px"], "ref_px": round(ref_in, 2), "fill_px": round(fb, 3),
                "slip_bps": b_res["slip_bps"], "qty": qb, "gross_yuan": gb,
                "commission_yuan": bc, "stamp_tax_yuan": 0.0, "transfer_fee_yuan": bx, "fees_yuan": bf,
                "net_cash_flow": round(-(gb + bf), 2), "cash_after": cash,
                "realized_pnl_yuan": "", "realized_ret_pct": "", "note": f"【买入交割】{full_b_rsn}",
            })
            open_pos.append({
                "trade_id": tid, "mode": "live_forward", "code": c6, "name": s_it.get("name"),
                "track": s_it.get("track"), "tier": s_it.get("tier"), "sig_date": s_it.get("signal_asof"),
                "signal_time": f"{s_it.get('signal_asof')} 15:05:00", "entry_date": trade_date, "entry_time": ts_b,
                "entry_open": round(ref_in, 2), "entry_fill": round(fb, 4), "prot_limit_px": b_res["prot_limit_px"],
                "buy_slip_bps": b_res["slip_bps"], "part_pct": b_res["part_pct"], "qty": qb,
                "cost_basis": round(gb + bf, 2), "buy_comm": bc, "buy_xfer": bx, "buy_fee": bf,
                "target_weight_pct": s_it.get("target_weight_pct", 8.0), "sizing_note": s_it.get("sizing_note", ""),
                "entry_reason": full_b_rsn, "reason": full_b_rsn, "exit_rule": s_it.get("exit_rule", ""),
                "recent_closes": [round(pre, 2)], "hold_days": 0, "t1_sealed": None, "last_px": round(px, 2),
            })
            changed = True
        staged = rem_staged
        if not staged:
            out["last_auction_exec_date"] = trade_date

    # 3) 14:50+ 尾盘 MA5 主升骑乘与日终净值结算
    is_tail = 14 * 60 + 50 <= minute < 15 * 60
    is_close = minute >= 15 * 60
    if (is_tail or is_close) and out.get("last_close_settle_date") != trade_date:
        rem_open: list[dict[str, Any]] = []
        for pos in open_pos:
            c6 = bare_code(pos.get("code"))
            q = quotes.get(to_prefixed(c6))
            if not q or not _num(q.get("price")) or not _num(q.get("prev_close")):
                rem_open.append(pos)
                continue
            c_px, pre = float(q["price"]), float(q["prev_close"])
            pos["last_px"] = round(c_px, 2)
            lim_p = board_limit_pct(c6, pos.get("name", ""))
            sealed_u = (c_px / pre - 1.0) * 100.0 >= lim_p - 0.25
            rc_w = [float(x) for x in (pos.get("recent_closes") or []) if _num(x)]
            if pos.get("entry_date") == trade_date:
                if is_close and pos.get("last_hold_mark_date") != trade_date:
                    pos["t1_sealed"] = sealed_u
                    pos["hold_days"] = 1
                    pos["last_hold_mark_date"] = trade_date
                    pos["recent_closes"] = [*rc_w, round(c_px, 2)][-5:]
                    changed = True
                rem_open.append(pos)
                continue
            cur_h = int(pos.get("hold_days") or 1)
            if pos.get("last_hold_mark_date") != trade_date:
                cur_h += 1
                pos["hold_days"] = cur_h
                pos["last_hold_mark_date"] = trade_date
                changed = True
            ma5_w = (sum(rc_w[-4:]) + c_px) / (len(rc_w[-4:]) + 1) if rc_w else (float(pos.get("entry_fill") or c_px) * 1.02)
            cur_r = c_px / max(0.01, float(pos.get("entry_fill") or c_px)) - 1.0
            ex_w = None
            if not sealed_u:
                if c_px < ma5_w:
                    ex_w = f"尾盘股价 {c_px:.2f}元 跌破5日均线({ma5_w:.2f}元，较买入成本{cur_r * 100:+.2f}%)，按主升破线纪律离场"
                elif cur_h == 2 and cur_r <= 0.005:
                    ex_w = f"试错持仓第2日尾盘 {c_px:.2f}元 未脱离成本区({cur_r * 100:+.2f}%≤+0.5%)，去弱留强腾出资金"
                elif cur_h >= 10:
                    ex_w = f"主升波段持仓满周期上限({c_px:.2f}元，较成本{cur_r * 100:+.2f}%)，主动落袋"
            if not ex_w:
                if is_close:
                    pos["recent_closes"] = [*rc_w, round(c_px, 2)][-5:]
                rem_open.append(pos)
                continue
            dn_px = _num(q.get("limit_down")) or round_tick(pre * (1.0 - lim_p / 100.0))
            s_res = simulate_sell_execution(
                ref_px=c_px, pre_px=pre, dn_px=dn_px, qty=int(pos["qty"]),
                atr14_pct=_num(pos.get("atr14_pct")),
                bids=q.get("bids") if (is_tail and isinstance(q.get("bids"), list)) else None,
            )
            if not s_res["filled"]:
                rem_open.append(pos)
                continue
            sf = float(s_res["fill_px"])
            qs = int(pos["qty"])
            gs = round(qs * sf, 2)
            sc = max(MIN_FEE, round(gs * FEE_RATE, 2))
            stx = round(gs * STAMP_TAX, 2)
            sxf = round(gs * TRANSFER_FEE_RATE, 2)
            sfee = round(sc + stx + sxf, 2)
            nets = round(gs - sfee, 2)
            pnls = round(nets - float(pos.get("cost_basis") or 0.0), 2)
            rets = round((nets / max(1.0, float(pos.get("cost_basis") or 1.0)) - 1.0) * 100.0, 2)
            cash = round(cash + nets, 2)
            trig_w = ("止盈·跌破5日均线主升落袋" if pnls >= 0 else "止损·试错不及预期离场")
            ts_x = str(recorded_at).replace("T", " ")[:19]
            dl_list.append({
                "fill_id": f"WD27-{sum(1 for r in dl_list if str(r.get('fill_id') or '').startswith('WD27-')) + 1:03d}",
                "trade_id": pos.get("trade_id") or "", "datetime": ts_x, "trigger_time": f"{trade_date} 14:50:00",
                "code": c6, "name": pos.get("name"), "track": pos.get("track"), "tier": pos.get("tier"),
                "side": "SELL", "action": trig_w, "order_px": round(dn_px, 2), "ref_px": round(c_px, 2),
                "fill_px": round(sf, 3), "slip_bps": s_res["slip_bps"], "qty": qs, "gross_yuan": gs,
                "commission_yuan": sc, "stamp_tax_yuan": stx, "transfer_fee_yuan": sxf, "fees_yuan": sfee,
                "net_cash_flow": nets, "cash_after": cash, "realized_pnl_yuan": pnls, "realized_ret_pct": rets,
                "note": f"【尾盘卖出·{trig_w}】{ex_w}（成交@{sf:.3f}元，卖滑点{s_res['slip_bps']:.1f}bp）",
            })
            closed.append({
                "trade_id": pos.get("trade_id") or "", "mode": "live_forward",
                "code": c6, "name": pos.get("name"), "track": pos.get("track"), "tier": pos.get("tier"),
                "sig_date": pos.get("sig_date", ""), "signal_time": pos.get("signal_time", ""),
                "entry_date": pos.get("entry_date", ""), "entry_time": pos.get("entry_time", ""),
                "exit_date": trade_date, "exit_signal_time": f"{trade_date} 14:50:00", "exit_time": ts_x,
                "exit_trigger_type": trig_w, "hold_days": max(1, cur_h - 1), "qty": qs,
                "entry_px": pos.get("entry_open", c_px), "entry_fill": pos.get("entry_fill", c_px),
                "prot_limit_px": pos.get("prot_limit_px"), "buy_slip_bps": pos.get("buy_slip_bps", 0.0),
                "exit_px": round(c_px, 2), "exit_fill": round(sf, 3), "sell_slip_bps": s_res["slip_bps"],
                "commission_yuan": round(float(pos.get("buy_comm") or 0.0) + sc, 2), "stamp_tax_yuan": stx,
                "transfer_fee_yuan": round(float(pos.get("buy_xfer") or 0.0) + sxf, 2),
                "fees_yuan": round(float(pos.get("buy_fee") or 0.0) + sfee, 2),
                "pnl_yuan": pnls, "ret_pct": rets, "weight_pct": pos.get("target_weight_pct", 8.0),
                "part_pct": s_res["part_pct"], "sizing_note": pos.get("sizing_note", ""),
                "entry_reason": pos.get("entry_reason") or pos.get("reason") or "",
                "exit_reason": f"[{trig_w}] {ex_w}（成交@{sf:.3f}元，卖滑点{s_res['slip_bps']:.1f}bp）",
            })
            changed = True
        open_pos = rem_open
        if is_close:
            pval = sum(float(p.get("qty") or 0) * float(p.get("last_px") or 0.0) for p in open_pos)
            eeq = round(cash + pval, 2)
            icap = float(out.get("init_capital") or INIT_CAPITAL)
            hwm_w = max([icap, eeq] + [float(r.get("equity") or icap) for r in nav_rows])
            hs_q = quotes.get("sh000300")
            hs_nav = float(nav_rows[-1].get("hs300_nav") or 1.0) if nav_rows else 1.0
            if hs_q and _num(hs_q.get("price")) and _num(out.get("hs300_base_px")):
                hs_nav = round(float(hs_q["price"]) / float(out["hs300_base_px"]), 4)
            nav_rows = [r for r in nav_rows if r.get("date") != trade_date] + [{
                "date": trade_date, "mode": "live_forward", "equity": eeq, "cash": round(cash, 2),
                "pos_val": round(pval, 2), "exposure_pct": round(pval / eeq * 100.0, 1) if eeq > 0 else 0.0,
                "n_pos": len(open_pos), "nav": round(eeq / icap, 4),
                "dd_pct": round((eeq / hwm_w - 1.0) * 100.0, 2) if hwm_w > 0 else 0.0, "hs300_nav": hs_nav,
            }]
            out["nav_series"] = nav_rows
            out["last_close_settle_date"] = trade_date
            out["asof"] = trade_date
            changed = True

    if changed:
        out["cash"] = round(cash, 2)
        out["open_positions"] = open_pos
        out["closed_trades"] = closed
        out["delivery_ledger"] = dl_list
        out["staged_orders"] = staged
        out["skipped_recent"] = skipped[-45:]
        out["summary"] = recompute_summary(out)
    return out, changed


def _sync_caitian_account_mirror(state: dict[str, Any]) -> None:
    """保持 `state['accounts']['caitian_v2']` 与顶层主账户字段严格镜像同步。"""
    accts = state.get("accounts")
    if not isinstance(accts, dict) or not isinstance(accts.get("caitian_v2"), dict):
        return
    ct_obj = accts["caitian_v2"]
    for k in (
        "asof", "staged_asof",
        "cash", "open_positions", "staged_orders", "pending_tranches",
        "watch_queue", "vetoed_watch_examples", "regime_budget",
        "closed_trades", "delivery_ledger", "skipped_recent",
        "nav_series", "order_events", "summary", "overfitting_audit",
        "price_verification", "causal_audit", "microstructure_audit",
    ):
        if k in state:
            ct_obj[k] = state[k]


def run_paper_account(
    prev_dir: Path,
    out_dir: Path,
    *,
    seed_path: Path | None = None,
    now: datetime | None = None,
    force: bool = False,
) -> dict[str, Any] | None:
    """读取已发布状态，按当前时点驱动双模拟账户（彩田波段 V2 + 乌江望月超短快刀）五阶段竞价/盘中/尾盘/盘后模拟决策与真实滑点撮合。"""
    clock = (now or datetime.now(CN)).astimezone(CN)
    today = clock.strftime("%Y-%m-%d")
    minute = clock.hour * 60 + clock.minute
    recorded_iso = clock.isoformat(timespec="seconds")

    state = _load_json(prev_dir / "paper_account_latest.json")
    seed = _load_json(seed_path or DEFAULT_SEED_PATH)
    bootstrapped = False
    if not state or state.get("schema") != SCHEMA:
        if not seed:
            return None
        state = deepcopy(seed)
        state["schema"] = SCHEMA
        bootstrapped = True
    elif seed:
        holdout_end = str(state.get("holdout_cutoff") or "2026-12-31")
        has_forward = (
            any(t.get("mode") == "live_forward" for t in (state.get("closed_trades") or []))
            or any(
                p.get("mode") == "live_forward" or str(p.get("entry_date") or "") > holdout_end
                for p in (state.get("open_positions") or [])
            )
            or any(r.get("mode") == "live_forward" for r in (state.get("nav_series") or []))
        )
        wj_cur_meta = (((state.get("accounts") or {}).get("wujiang_v1")) or {}).get("microstructure_audit")
        wj_seed_meta = (((seed.get("accounts") or {}).get("wujiang_v1")) or {}).get("microstructure_audit")
        needs_meta_upgrade = (
            state.get("evidence_tier") != seed.get("evidence_tier")
            or state.get("microstructure_audit") != seed.get("microstructure_audit")
            or state.get("overfitting_audit") != seed.get("overfitting_audit")
            or (state.get("summary") or {}).get("sharpe_method") != "monthly_excess_rf2_ddof1"
            or "five_year_trade_sharpe" not in (state.get("summary") or {})
            or not isinstance(state.get("delivery_ledger"), list)
            or not isinstance(state.get("accounts"), dict)
            or wj_cur_meta != wj_seed_meta
            or state.get("caitian_real_comparison") != seed.get("caitian_real_comparison")
            or state.get("intraday_t_audit") != seed.get("intraday_t_audit")
            or state.get("portfolio_synergy") != seed.get("portfolio_synergy")
        )
        if not has_forward and needs_meta_upgrade:
            state = deepcopy(seed)
            state["schema"] = SCHEMA
            bootstrapped = True
        elif has_forward and needs_meta_upgrade:
            for meta_key in (
                "evidence_tier", "microstructure_audit", "overfitting_audit",
                "causal_audit", "price_verification", "decision_pipeline",
                "position_rules", "active_account_default", "account_order",
                "caitian_real_comparison",
                "intraday_t_audit",
                "portfolio_synergy",
            ):
                if seed.get(meta_key) is not None:
                    state[meta_key] = deepcopy(seed[meta_key])
            if isinstance(seed.get("accounts"), dict):
                cur_accts = dict(state.get("accounts") or {})
                for ak, av in seed["accounts"].items():
                    if ak not in cur_accts:
                        cur_accts[ak] = deepcopy(av)
                    elif ak == "wujiang_v1":
                        wj_obj = cur_accts[ak]
                        wj_has_fwd = any(t.get("mode") == "live_forward" for t in (wj_obj.get("closed_trades") or [])) or any(
                            p.get("mode") == "live_forward" for p in (wj_obj.get("open_positions") or [])
                        )
                        if not wj_has_fwd:
                            cur_accts[ak] = deepcopy(av)
                state["accounts"] = cur_accts
            state["summary"] = recompute_summary(state)
            _sync_caitian_account_mirror(state)
            bootstrapped = True

    dr = _load_json(prev_dir / "daily_review_latest.json")
    lhb = _load_json(prev_dir / "lhb_seats_latest.json")
    ef = _load_json(prev_dir / "event_forecast_latest.json")
    m5_doc = _load_json(out_dir / "intraday_5m_latest.json") or _load_json(prev_dir / "intraday_5m_latest.json")
    auction_factor_rows = _load_csv_rows(prev_dir / "paper_auction_factors_ledger.csv")
    seal_shadow_rows = _load_csv_rows(prev_dir / "paper_seal_decay_ledger.csv")

    changed = bootstrapped

    # 1. 交易日 >= 09:19：优先同步 Cloudflare Durable Object 亚分钟边缘快照 + 拉取腾讯 L1 五档实时行情
    if is_trading_day(today) and (minute >= 9 * 60 + 19 or force):
        edge_doc = fetch_worker_paper_edge(today) if (minute >= 9 * 60 + 19) else None
        staged_codes = [bare_code(s.get("code")) for s in (state.get("staged_orders") or []) if bare_code(s.get("code"))]
        pend_codes = [bare_code(s.get("code")) for s in (state.get("pending_tranches") or []) if bare_code(s.get("code"))]
        relay_codes = (
            [bare_code(c) for c in (state.get("prev_relay_pool_codes") or [])]
            if (staged_codes and 9 * 60 + 25 <= minute <= 9 * 60 + 45)
            else []
        )
        ldr_codes = [
            bare_code((v or {}).get("code"))
            for v in ((state.get("theme_leader_map") or {}).values())
            if isinstance(v, dict)
        ]
        wj_acct_pre = ((state.get("accounts") or {}).get("wujiang_v1")) or {}
        wj_codes = [
            *(bare_code(s.get("code")) for s in (wj_acct_pre.get("staged_orders") or [])),
            *(bare_code(p.get("code")) for p in (wj_acct_pre.get("open_positions") or [])),
        ]
        watch_codes = [
            *staged_codes,
            *pend_codes,
            *relay_codes,
            *ldr_codes,
            *(p.get("code") for p in (state.get("open_positions") or [])),
            *(w.get("code") for w in (state.get("watch_queue") or [])),
            *wj_codes,
        ]
        prefixed = sorted({to_prefixed(c) for c in watch_codes if to_prefixed(c)} | {"sh000300"})
        quotes = fetch_tencent_quotes(prefixed) if prefixed else {}
        if edge_doc:
            state, quotes, auction_factor_rows, ch_edge = merge_worker_edge_snapshot(
                state, edge_doc, quotes, today, auction_factor_rows
            )
            changed = changed or ch_edge
        if quotes:
            if 9 * 60 + 15 <= minute <= 9 * 60 + 29:
                state, ch_trj = sample_auction_trajectory(state, quotes, today, recorded_iso)
                changed = changed or ch_trj

        if quotes and (minute >= 9 * 60 + 25 or force):
            m1_map: dict[str, dict[str, dict[str, Any]]] = {}
            tick_map: dict[str, dict[str, Any]] = {}
            if staged_codes and minute >= 9 * 60 + 30 and state.get("last_auction_exec_date") != today:
                for c6 in staged_codes:
                    m1_bars = fetch_live_1m_bars(c6, today)
                    if m1_bars:
                        m1_map[c6] = m1_bars
                    tk = fetch_recent_ticks_ofi(c6)
                    if tk:
                        tick_map[c6] = tk
            for c6 in pend_codes:
                if c6 not in tick_map and 9 * 60 + 35 <= minute <= 10 * 60:
                    tk = fetch_recent_ticks_ofi(c6)
                    if tk:
                        tick_map[c6] = tk

            state, ch_am = execute_morning_auction(
                state,
                quotes,
                today,
                recorded_iso,
                m1_map=m1_map,
                tick_map=tick_map,
                two_phase_pre0930=(9 * 60 + 25 <= minute < 9 * 60 + 30),
            )
            changed = changed or ch_am

            if 9 * 60 + 35 <= minute <= 10 * 60 + 30 and (state.get("pending_tranches") or []):
                state, ch_tr2 = execute_pending_tranches(state, quotes, today, recorded_iso, tick_map=tick_map)
                changed = changed or ch_tr2

            state, ch_wq = update_intraday_watch_queue(state, quotes, m5_doc, today)
            changed = changed or ch_wq

            state, ch_pm = mark_and_settle_close(
                state,
                quotes,
                today,
                is_after_close=(minute >= 15 * 60),
                is_tail_exit_window=(14 * 60 + 50 <= minute < 15 * 60),
                is_intraday_patrol=(9 * 60 + 45 <= minute < 14 * 60 + 50),
                recorded_at=recorded_iso,
            )
            changed = changed or ch_pm

            if isinstance((state.get("accounts") or {}).get("wujiang_v1"), dict):
                wj_cur = state["accounts"]["wujiang_v1"]
                wj_cur["hs300_base_px"] = state.get("hs300_base_px", 4717.75)
                wj_upd, ch_wj = step_wujiang_live_account(
                    wj_cur,
                    quotes,
                    today,
                    minute,
                    recorded_iso,
                    relay_therm=state.get("morning_relay_thermometer"),
                )
                if ch_wj:
                    state["accounts"]["wujiang_v1"] = wj_upd
                    changed = True

    # 2. 盘后新快照发布后自动备单（彩田 V2 主账户 + 乌江望月子账户同步备单）
    dr_asof = str((dr or {}).get("asof") or "")
    lhb_asof = str((lhb or {}).get("asof") or "")
    latest_sig_asof = max(dr_asof, lhb_asof)
    if latest_sig_asof and (
        latest_sig_asof > str(state.get("staged_asof") or "")
        or (bootstrapped and latest_sig_asof == str(state.get("staged_asof") or ""))
    ):
        state = stage_from_published(state, dr, lhb, ef)
        if isinstance((state.get("accounts") or {}).get("wujiang_v1"), dict):
            state["accounts"]["wujiang_v1"] = stage_wujiang_from_published(state["accounts"]["wujiang_v1"], dr, lhb)
        changed = True

    if not changed and not force:
        return None

    state["schema"] = SCHEMA
    state["decision_pipeline"] = DECISION_PIPELINE_SPEC
    state["summary"] = recompute_summary(state)
    _sync_caitian_account_mirror(state)
    state["updated_at"] = recorded_iso

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "paper_account_latest.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    _write_csv(out_dir / "paper_account_ledger.csv", LEDGER_COLS, state.get("closed_trades") or [])
    _write_csv(out_dir / "paper_delivery_ledger.csv", DELIVERY_COLS, state.get("delivery_ledger") or [])
    _write_csv(out_dir / "paper_account_nav.csv", NAV_COLS, state.get("nav_series") or [])
    wj_export = (state.get("accounts") or {}).get("wujiang_v1")
    if isinstance(wj_export, dict):
        _write_csv(out_dir / "paper_wujiang_ledger.csv", LEDGER_COLS, wj_export.get("closed_trades") or [])
        _write_csv(out_dir / "paper_wujiang_delivery_ledger.csv", DELIVERY_COLS, wj_export.get("delivery_ledger") or [])
        _write_csv(out_dir / "paper_wujiang_nav.csv", NAV_COLS, wj_export.get("nav_series") or [])
    if auction_factor_rows:
        _write_csv(out_dir / "paper_auction_factors_ledger.csv", AUCTION_FACTOR_COLS, auction_factor_rows)
    new_shadows = list(state.get("seal_decay_shadow_records") or [])
    if seal_shadow_rows or new_shadows:
        seen_sh = {(str(r.get("trade_date")), bare_code(r.get("code"))) for r in seal_shadow_rows}
        merged_sh = list(seal_shadow_rows)
        for nr in new_shadows:
            k = (str(nr.get("trade_date")), bare_code(nr.get("code")))
            if k not in seen_sh:
                seen_sh.add(k)
                merged_sh.append(nr)
        _write_csv(out_dir / "paper_seal_decay_ledger.csv", SEAL_DECAY_COLS, merged_sh)
    return state


def main() -> None:
    ap = argparse.ArgumentParser(description="Update dual-core paper trading account & realistic microstructure ledger.")
    ap.add_argument("--previous", type=Path, required=True, help="Published market directory")
    ap.add_argument("--out", type=Path, required=True, help="Output directory")
    ap.add_argument("--seed", type=Path, default=DEFAULT_SEED_PATH, help="Initial 2026 holdout replay seed JSON")
    ap.add_argument("--force", action="store_true", help="Force write even if no intraday change")
    args = ap.parse_args()
    res = run_paper_account(args.previous, args.out, seed_path=args.seed, force=args.force)
    if res:
        s = res.get("summary") or {}
        print(
            f"[paper_account] saved asof={res.get('asof')} staged_asof={res.get('staged_asof')}: "
            f"equity={s.get('equity')} ({s.get('total_return_pct'):+.2f}%), "
            f"open={s.get('n_open_positions')}, staged={len(res.get('staged_orders') or [])}, "
            f"avg_rt_cost={s.get('avg_roundtrip_cost_bps')}bp"
        )
    else:
        print("[paper_account] skipped (no new signals or trading quotes)")


if __name__ == "__main__":
    main()
