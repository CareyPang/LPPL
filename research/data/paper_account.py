"""双核策略模拟账户（L-R9 Clean + LHB-R3_B3）与四层量化仓位风控自动记账引擎。

职责（严格零未来函数、A 股物理交易规则仿真，仅作策略前瞻验证与规则记账，不构成任何投资建议）：
1. 四层仓位与组合风控（`compute_position_plan`）：
   - 第 1 层（市场制度总敞口闸门）：`G1` 退潮或前日炸板率 ≥ 40% → 新开上限 0%（硬停手）；
     普涨高潮（红盘 ≥ 80%）→ 总敞口上限 40%（单笔 ×0.80 防次日分歧）；
     缩量/冰点（红盘 < 40% 或成交 < 8500 亿）→ 总敞口上限 50%（单笔 ×0.75）；
     常态万亿活跃期 → 总敞口上限 80%（恒留 ≥ 20% 现金安全垫，最多 4 槽：连板 ≤ 2 + 龙虎榜 ≤ 2）。
   - 第 2 层（确信度分档 × 单笔 2.4% 净值风险预算 ATR 反比定仓）：
     S 档（`L-R9` P82 高效用/龙虎榜共振，或 `LHB-R3` 彩田双马甲合体/单核心 ≥ 5000 万）基准上限 25%；
     A 档（标准 `L-R9 Clean` / 标准 `LHB-R3_B3`）基准上限 20%；
     结合个股波动率 `w_vol = min(base_w, 0.024 / max(0.08, 1.6 * atr14_pct))`，高波股自动降仓。
   - 第 3 层（集中度去重与整手摩擦成本）：同股不重仓、同日同题材限新开 1 槽；100 股整手向下取整；
     精确扣减佣金万 2.5（最低 5 元）+ 卖出印花税万 5 + 单边 10bp 冲击滑点。
   - 第 4 层（账户动态回撤熔断）：距峰值净值回撤 ≤ -8.0% 自动半仓（×0.50）；≤ -15.0% 自动四分之一仓（×0.25）。
2. 全时段自动生命周期（接入 `market_daily.yml` 与 `event_forecast.yml`）：
   - 盘后备单（`stage_from_published`）：从 `daily_review_latest.json` 与 `lhb_seats_latest.json` 生成下一交易日
     `staged_orders`（含允许成交的 `09:25` 竞价价格窗口），并独立生成经龙虎榜红橙灯交叉排雷的 `watch_queue`
     （盘中 `09:40` 观察沙盒，不自动混入双核验证主账本）。
   - 早盘 `09:26 / 09:28`（`execute_morning_auction`）：严格校验 `quote_date > signal_asof`，按真实 `09:25`
     开盘价自动建仓或记入纪律放弃流水（一字涨停封死不虚计成交）。
   - 盘中盯市与 `15:06` 收盘结算（`mark_and_settle_close`）：严守 `T+1` 当日不可卖出与一字跌停顺延，
     按 `X2`（连板线）与 `Wave_Close`（龙虎榜线）自动平仓结算并追加不可变账本 `paper_account_ledger.csv` 与净值表。
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np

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
SLIP_SIDE = 0.0010      # 单边 10bp 冲击滑点
MAX_SLOTS = 4
RISK_BUDGET_PER_TRADE = 0.024  # 单笔最大净值风险预算 2.4%

LEDGER_COLS = [
    "trade_id",
    "mode",
    "code",
    "name",
    "track",
    "tier",
    "sig_date",
    "entry_date",
    "exit_date",
    "hold_days",
    "qty",
    "entry_px",
    "entry_fill",
    "exit_px",
    "exit_fill",
    "fees_yuan",
    "pnl_yuan",
    "ret_pct",
    "weight_pct",
    "sizing_note",
    "entry_reason",
    "exit_reason",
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

POSITION_RULES_SPEC = {
    "base_capital": INIT_CAPITAL,
    "lot_size": 100,
    "fee_desc": "佣金万2.5（最低5元）+ 卖出印花税万5 + 单边10bp冲击滑点（双边摩擦约0.28%–0.30%）",
    "t1_rule": "严格 A 股 T+1 锁仓（买入当日不可卖出）；09:25 一字涨停撤单不计成交；一字跌停封死顺延至开板日平仓。",
    "layers": [
        {
            "layer": "第 1 层 · 市场制度总敞口闸门",
            "detail": "G1退潮或前日炸板≥40% → 新开0%硬停手；红盘≥80%高潮期 → 总上限40%(×0.80防次日分歧)；冰点/缩量(<8500亿) → 总上限50%(×0.75)；常态万亿市 → 总上限80%(恒留≥20%现金安全垫，最多4槽)。",
        },
        {
            "layer": "第 2 层 · 确信度分档 × 2.4% ATR 波动率反比定仓",
            "detail": "S档(L-R9高效用P82/榜共振、彩田双马甲合体/单席≥5000万)上限25%；A档(标准L-R9/LHB-R3)上限20%；取 min(档位上限, 2.4% ÷ 预估尾亏1.6×ATR14%)，高波妖股自动缩仓。",
        },
        {
            "layer": "第 3 层 · 集中度去重与双轨道隔离",
            "detail": "同股不重复加仓，同日同细分题材最多新开1只；连板线(X2退出)与龙虎榜线(Wave_Close波段退出)各限最多2槽；未过全周期留存检验的盘中09:40观察池独立列示，不混入主账本净值。",
        },
        {
            "layer": "第 4 层 · 账户动态回撤阶梯熔断",
            "detail": "距历史最高净值峰值回撤达 -8.0% 自动切入半仓防守(新开×0.50)；回撤达 -15.0% 切入四分之一仓恢复态(×0.25)，收复至 -8.0% 以内解锁标准仓位。",
        },
    ],
}


def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def is_trading_day(day_iso: str) -> bool:
    try:
        return len(cn_sessions(day_iso, day_iso)) > 0
    except Exception:
        return False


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
    fill_est = px * (1.0 + SLIP_SIDE)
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
        "budget_yuan": round(actual_gross, 2),
        "est_qty": qty,
        "dd_mult": dd_mult,
        "regime_mult": float(rb["mult"]),
        "sizing_note": note,
    }


def recompute_summary(state: dict[str, Any]) -> dict[str, Any]:
    """根据 nav_series、closed_trades 与当前现金/持仓重算账户核心绩效指标。"""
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
    if len(eqs) >= 2:
        d_rets = eqs[1:] / eqs[:-1] - 1.0
        std_d = float(d_rets.std())
        sharpe = float(d_rets.mean() / std_d * math.sqrt(243.0)) if std_d > 0 else 0.0
        dn_std = float(math.sqrt(float(np.mean(np.minimum(0.0, d_rets) ** 2))))
        sortino = float(d_rets.mean() / dn_std * math.sqrt(243.0)) if dn_std > 0 else 0.0
        max_dd = min([live_dd] + [float(r.get("dd_pct") or 0.0) for r in nav_rows])
        avg_exp = float(np.mean([float(r.get("exposure_pct") or 0.0) for r in nav_rows]))
    else:
        sharpe = sortino = avg_exp = 0.0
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

    n_holdout = sum(1 for t in closed if t.get("mode") == "holdout_replay_2026")
    n_forward = sum(1 for t in closed if t.get("mode") == "live_forward")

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
        "sortino": round(sortino, 2),
        "n_trades": len(closed),
        "n_holdout_trades": n_holdout,
        "n_forward_trades": n_forward,
        "n_open_positions": len(open_pos),
        "win_rate_pct": wr,
        "pl_ratio": pl,
        "pf": pf,
        "total_fees_yuan": round(sum(float(t.get("fees_yuan") or 0.0) for t in closed), 2),
        "avg_exposure_pct": round(avg_exp, 1),
    }


def _extract_lhb_veto_codes(lhb_doc: dict[str, Any] | None) -> dict[str, str]:
    """提取最新龙虎榜红灯逃命与橙灯出货代码，用于对盘中观察沙盒队列做交叉排雷。"""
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


def stage_from_published(
    state: dict[str, Any],
    daily_review: dict[str, Any] | None,
    lhb_seats: dict[str, Any] | None = None,
    event_forecast: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """盘后根据最新发布快照生成下一交易日双核 `staged_orders` 及交叉排雷后的 `watch_queue`。"""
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

    rb = classify_regime_budget(
        regime_blocked=bool(mkt_reg.get("block_entry") or lr7_node.get("regime_blocked")),
        early_brake=bool(mkt_reg.get("early_brake") or lr7_node.get("early_brake")),
        bomb_rate=_num(mkt_reg.get("bomb_rate") or mkt_view.get("break_rate")),
        breadth=_num(mkt_reg.get("breadth")),
        amount_yuan=_num(mkt_view.get("amount")),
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
        for p in (lr7_node.get("lr9_picks") or [])[:2]:
            c6 = bare_code(p.get("code"))
            px = _num(p.get("close"))
            if not c6 or not px or px <= 0:
                continue
            is_s = bool(p.get("utility_high") or p.get("lhb_resonance"))
            theme_first = str(p.get("reason") or "").split("+")[0].strip()
            raw_cands.append({
                "track": "L-R9_Clean",
                "track_label": "连板净效用精选（L-R9 Clean）",
                "code": c6,
                "name": str(p.get("name") or c6),
                "tier": "S" if is_s else "A",
                "signal_asof": sig_asof,
                "ref_close": round(px, 2),
                "lim_t0": True,
                "open_min_pct": 2.0,
                "open_max_pct": 6.5,
                "open_min_px": round(px * 1.02, 2),
                "open_max_px": round(px * 1.065, 2),
                "exit_rule": "X2 骑板纪律（T+1封板续拿最多5日，首次收盘未封板离场）",
                "theme": theme_first,
                "atr14_pct": (_num(p.get("amplitude_pct")) or 7.0) / 100.0 * 0.75,
                "reason": f"{p.get('streak', 1)}板 · 效用分 {p.get('utility_score')} · {p.get('reason') or '主线共振'}",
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
            omin, omax = (-1.5, 6.5) if lim0 else (-5.5, 3.5)
            is_s = bool(p.get("caitian_combo") or "彩田" in str(p.get("tag") or ""))
            raw_cands.append({
                "track": "LHB-R3_B3",
                "track_label": "龙虎榜席位精选（LHB-R3_B3）",
                "code": c6,
                "name": str(p.get("name") or c6),
                "tier": "S" if is_s else "A",
                "signal_asof": sig_asof,
                "ref_close": round(px, 2),
                "lim_t0": lim0,
                "open_min_pct": omin,
                "open_max_pct": omax,
                "open_min_px": round(px * (1.0 + omin / 100.0), 2),
                "open_max_px": round(px * (1.0 + omax / 100.0), 2),
                "exit_rule": "Wave_Close 波段纪律（首日封板按断板走；未封板则T+2≤+0.5%截亏，走强拿至T+4）",
                "theme": "",
                "atr14_pct": 0.055,
                "reason": str(p.get("reason") or p.get("tag") or "格局游资纯买锁仓"),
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
        plan = compute_position_plan(
            equity=eq_now,
            cash=sim_cash,
            current_invested=sim_inv,
            current_dd_pct=dd_now,
            n_open_positions=sim_slots,
            tier=cand["tier"],
            ref_price=cand["ref_close"],
            atr14_pct=cand.get("atr14_pct"),
            regime_budget=rb,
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
            "target_weight_pct": plan["target_weight_pct"],
            "budget_yuan": plan["budget_yuan"],
            "est_qty": plan["est_qty"],
            "sizing_note": plan["sizing_note"],
        })

    out["staged_asof"] = sig_asof
    out["staged_orders"] = staged

    # Build cross-vetoed intraday observation sandbox (`watch_queue`, strictly separated from core auto-fills!)
    lhb_vetos = _extract_lhb_veto_codes(lhb if lhb_asof == sig_asof else None)
    watch_q: list[dict[str, Any]] = []
    seen_w = {s["code"] for s in staged} | held_codes

    # 1) Grade-A direct M&A / restructuring hard catalyst from event_forecast close session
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
                    "note": str(title)[:68],
                })
                seen_w.add(c6)

    # 2) Non-vetoed S5 09:40 5m VWAP ignition candidates (only when market liquidity >= 1.0T CNY!)
    amt_y = _num(mkt_view.get("amount")) or 0.0
    if dr_asof == sig_asof and amt_y >= 1.0e12 and not rb["state"] == "halted":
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
                        "note": f"万亿成交区间（{amt_y / 1e12:.2f}万亿）激活分时观察 · 首板打分 {sp.get('score')}",
                    })
                    seen_w.add(c6)

    # 3) Pullback LeaderLab young 09:40 early-repair observation
    young_picks = (((dr.get("pullback_watch") or {}).get("leaderlab_young")) or {}).get("picks") or []
    if dr_asof == sig_asof and not rb["state"] == "halted":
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
) -> tuple[dict[str, Any], bool]:
    """早盘 09:25 后对 `staged_orders` 按真实开盘价执行建仓或纪律放弃（严格幂等、不重复成交）。"""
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
    open_pos = list(out.get("open_positions") or [])
    skipped = list(out.get("skipped_recent") or [])
    cash = float(out.get("cash") or INIT_CAPITAL)
    rb = out.get("regime_budget") or {"state": "normal_active", "label": "常态活跃档", "max_exposure": 0.80, "mult": 1.0}
    summ = recompute_summary(out)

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
        if not open_px or not pre_px or open_px <= 0 or pre_px <= 0:
            remaining_staged.append(ord_item)
            continue

        open_pct = (open_px / pre_px - 1.0) * 100.0
        lim_pct = board_limit_pct(c6, ord_item.get("name", ""))
        if open_pct >= lim_pct - 0.20 and (high_px / pre_px - 1.0) * 100.0 <= lim_pct + 0.05:
            skipped.append({
                "sig_date": ord_item.get("signal_asof"),
                "entry_date": trade_date,
                "track": ord_item.get("track"),
                "code6": c6,
                "name": ord_item.get("name"),
                "open_pct": round(open_pct, 2),
                "skip_reason": "09:25 一字封死买不进，按纪律撤单",
            })
            changed = True
            continue

        omin = float(ord_item.get("open_min_pct") if ord_item.get("open_min_pct") is not None else 2.0)
        omax = float(ord_item.get("open_max_pct") if ord_item.get("open_max_pct") is not None else 6.5)
        in_win = (omin <= open_pct < omax) if ord_item.get("track") == "L-R9_Clean" or ord_item.get("lim_t0") else (omin <= open_pct <= omax)
        if not in_win:
            skipped.append({
                "sig_date": ord_item.get("signal_asof"),
                "entry_date": trade_date,
                "track": ord_item.get("track"),
                "code6": c6,
                "name": ord_item.get("name"),
                "open_pct": round(open_pct, 2),
                "skip_reason": f"09:25 竞价 {open_pct:+.2f}% 越出允许窗口 [{omin:+.1f}%, {omax:+.1f}%]",
            })
            changed = True
            continue

        cur_inv = sum(float(p.get("qty") or 0) * float(p.get("last_px") or p.get("entry_open") or 0.0) for p in open_pos)
        plan = compute_position_plan(
            equity=summ["equity"],
            cash=cash,
            current_invested=cur_inv,
            current_dd_pct=summ["current_dd_pct"],
            n_open_positions=len(open_pos),
            tier=str(ord_item.get("tier") or "A"),
            ref_price=open_px,
            atr14_pct=_num(ord_item.get("atr14_pct")),
            regime_budget=rb,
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

        fill_px = round(open_px * (1.0 + SLIP_SIDE), 4)
        qty = int(plan["est_qty"])
        gross = qty * fill_px
        fee = max(MIN_FEE, round(gross * FEE_RATE, 2))
        if gross + fee > cash:
            qty = int(math.floor((cash - MIN_FEE - 100.0) / (fill_px * (1.0 + FEE_RATE)) / 100.0)) * 100
            if qty < 100:
                continue
            gross = qty * fill_px
            fee = max(MIN_FEE, round(gross * FEE_RATE, 2))

        cash -= (gross + fee)
        open_pos.append({
            "mode": "live_forward",
            "code": c6,
            "name": str(ord_item.get("name") or c6),
            "track": str(ord_item.get("track") or "L-R9_Clean"),
            "tier": str(ord_item.get("tier") or "A"),
            "sig_date": str(ord_item.get("signal_asof") or ""),
            "entry_date": trade_date,
            "entry_open": round(open_px, 2),
            "entry_fill": round(fill_px, 4),
            "open_pct": round(open_pct, 2),
            "qty": qty,
            "cost_basis": round(gross + fee, 2),
            "buy_fee": fee,
            "target_weight_pct": plan["target_weight_pct"],
            "sizing_note": plan["sizing_note"],
            "reason": str(ord_item.get("reason") or ""),
            "exit_rule": str(ord_item.get("exit_rule") or ""),
            "hold_days": 0,
            "t1_sealed": None,
            "last_px": round(_num(q.get("price")) or open_px, 2),
            "recorded_at": recorded_at,
        })
        changed = True

    if changed or not remaining_staged:
        out["cash"] = round(cash, 2)
        out["open_positions"] = open_pos
        out["staged_orders"] = remaining_staged
        out["skipped_recent"] = skipped[-40:]
        if not remaining_staged:
            out["last_auction_exec_date"] = trade_date
        out["summary"] = recompute_summary(out)
    return out, changed


def mark_and_settle_close(
    state: dict[str, Any],
    quotes: dict[str, dict[str, Any]],
    trade_date: str,
    is_after_close: bool,
    recorded_at: str,
) -> tuple[dict[str, Any], bool]:
    """盘中更新实时盯市净值；15:00 收盘后执行 T+1 解锁持仓的 X2 / Wave_Close 平仓结算与净值归档。"""
    out = deepcopy(state)
    open_pos = list(out.get("open_positions") or [])
    closed = list(out.get("closed_trades") or [])
    nav_rows = list(out.get("nav_series") or [])
    cash = float(out.get("cash") or INIT_CAPITAL)
    changed = False

    still_open: list[dict[str, Any]] = []
    already_settled = out.get("last_close_settle_date") == trade_date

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

        if not is_after_close or already_settled:
            still_open.append(pos)
            continue

        if not q:
            still_open.append(pos)
            continue
        qdt = parse_quote_dt(str(q.get("time") or ""))
        c_px = _num(q.get("price"))
        pre_px = _num(q.get("prev_close"))
        h_px = _num(q.get("high")) or c_px
        if not qdt or qdt[0] != trade_date or not c_px or not pre_px or pre_px <= 0:
            still_open.append(pos)
            continue

        lim_pct = board_limit_pct(c6, pos.get("name", ""))
        day_pct = (c_px / pre_px - 1.0) * 100.0
        high_pct = ((h_px or c_px) / pre_px - 1.0) * 100.0
        sealed_up = day_pct >= lim_pct - 0.25
        locked_dn = (day_pct <= -lim_pct + 0.25) and (high_pct <= -lim_pct + 0.25)

        if pos.get("entry_date") == trade_date:
            pos["t1_sealed"] = sealed_up
            pos["hold_days"] = 1
            still_open.append(pos)
            changed = True
            continue

        pos["hold_days"] = int(pos.get("hold_days") or 1) + 1
        if locked_dn and pos["hold_days"] < 6:
            still_open.append(pos)
            changed = True
            continue

        exit_reason = None
        if pos.get("track") == "L-R9_Clean":
            if (not sealed_up) or pos["hold_days"] >= 6:
                exit_reason = "X2 断板收盘落袋/截亏" if pos["hold_days"] > 2 else "X2 T+2未连板收盘离场"
        else:
            cur_ret = c_px / float(pos.get("entry_fill") or pos.get("entry_open") or c_px) - 1.0
            if pos.get("t1_sealed"):
                if (not sealed_up) or pos["hold_days"] >= 6:
                    exit_reason = "Wave_Close 连板断板收盘锁利"
            else:
                if pos["hold_days"] == 2 and cur_ret <= 0.005:
                    exit_reason = "Wave_Close T+2未走强收盘截亏"
                elif pos["hold_days"] >= 4:
                    exit_reason = "Wave_Close T+4波段到期收盘落袋"

        if not exit_reason:
            still_open.append(pos)
            changed = True
            continue

        sell_fill = round(c_px * (1.0 - SLIP_SIDE), 4)
        qty = int(pos.get("qty") or 0)
        gross_out = qty * sell_fill
        sell_fee = max(MIN_FEE, round(gross_out * FEE_RATE, 2)) + round(gross_out * STAMP_TAX, 2)
        net_out = gross_out - sell_fee
        cost_basis = float(pos.get("cost_basis") or 0.0)
        pnl = net_out - cost_basis
        ret_pct = (net_out / cost_basis - 1.0) * 100.0 if cost_basis > 0 else 0.0
        cash += net_out
        fwd_idx = sum(1 for t in closed if t.get("mode") == "live_forward") + 1
        closed.append({
            "trade_id": f"FWD27-{fwd_idx:03d}",
            "mode": "live_forward",
            "code": c6,
            "name": str(pos.get("name") or c6),
            "track": str(pos.get("track") or ""),
            "tier": str(pos.get("tier") or "A"),
            "sig_date": str(pos.get("sig_date") or ""),
            "entry_date": str(pos.get("entry_date") or ""),
            "exit_date": trade_date,
            "hold_days": max(1, pos["hold_days"] - 1),
            "qty": qty,
            "entry_px": round(float(pos.get("entry_open") or 0.0), 2),
            "entry_fill": round(float(pos.get("entry_fill") or 0.0), 3),
            "exit_px": round(c_px, 2),
            "exit_fill": round(sell_fill, 3),
            "fees_yuan": round(float(pos.get("buy_fee") or 0.0) + sell_fee, 2),
            "pnl_yuan": round(pnl, 2),
            "ret_pct": round(ret_pct, 2),
            "weight_pct": float(pos.get("target_weight_pct") or 0.0),
            "sizing_note": str(pos.get("sizing_note") or ""),
            "entry_reason": str(pos.get("reason") or ""),
            "exit_reason": exit_reason,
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


def _write_csv(path: Path, cols: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k, "") for k in cols})


def run_paper_account(
    prev_dir: Path,
    out_dir: Path,
    *,
    seed_path: Path | None = None,
    now: datetime | None = None,
    force: bool = False,
) -> dict[str, Any] | None:
    """读取已发布状态（或首期从种子初始化），按当前时点执行早盘竞价建仓、收盘结算与盘后备单。"""
    clock = (now or datetime.now(CN)).astimezone(CN)
    today = clock.strftime("%Y-%m-%d")
    minute = clock.hour * 60 + clock.minute
    recorded_iso = clock.isoformat(timespec="seconds")

    state = _load_json(prev_dir / "paper_account_latest.json")
    bootstrapped = False
    if not state or state.get("schema") != SCHEMA:
        seed = _load_json(seed_path or DEFAULT_SEED_PATH)
        if not seed:
            return None
        state = deepcopy(seed)
        state["schema"] = SCHEMA
        bootstrapped = True

    dr = _load_json(prev_dir / "daily_review_latest.json")
    lhb = _load_json(prev_dir / "lhb_seats_latest.json")
    ef = _load_json(prev_dir / "event_forecast_latest.json")

    changed = bootstrapped

    # 1. On trading days >= 09:25, fetch live quotes for staged orders + open positions + sh000300
    if is_trading_day(today) and (minute >= 9 * 60 + 25 or force):
        watch_codes = [
            *(s.get("code") for s in (state.get("staged_orders") or [])),
            *(p.get("code") for p in (state.get("open_positions") or [])),
        ]
        prefixed = sorted({to_prefixed(c) for c in watch_codes if to_prefixed(c)} | {"sh000300"})
        quotes = fetch_tencent_quotes(prefixed) if prefixed else {}
        if quotes:
            state, ch_am = execute_morning_auction(state, quotes, today, recorded_iso)
            changed = changed or ch_am
            state, ch_pm = mark_and_settle_close(
                state,
                quotes,
                today,
                is_after_close=(minute >= 15 * 60),
                recorded_at=recorded_iso,
            )
            changed = changed or ch_pm

    # 2. If newer post-close daily_review / lhb_seats is published, stage next-day orders!
    dr_asof = str((dr or {}).get("asof") or "")
    lhb_asof = str((lhb or {}).get("asof") or "")
    latest_sig_asof = max(dr_asof, lhb_asof)
    if latest_sig_asof and (
        latest_sig_asof > str(state.get("staged_asof") or "")
        or (bootstrapped and latest_sig_asof == str(state.get("staged_asof") or ""))
    ):
        state = stage_from_published(state, dr, lhb, ef)
        changed = True

    if not changed and not force:
        return None

    state["schema"] = SCHEMA
    state["position_rules"] = POSITION_RULES_SPEC
    state["summary"] = recompute_summary(state)
    state["updated_at"] = recorded_iso

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "paper_account_latest.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    _write_csv(out_dir / "paper_account_ledger.csv", LEDGER_COLS, state.get("closed_trades") or [])
    _write_csv(out_dir / "paper_account_nav.csv", NAV_COLS, state.get("nav_series") or [])
    return state


def main() -> None:
    ap = argparse.ArgumentParser(description="Update dual-core paper trading account & 4-layer position sizing ledger.")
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
            f"open={s.get('n_open_positions')}, staged={len(res.get('staged_orders') or [])}"
        )
    else:
        print("[paper_account] skipped (no new signals or trading quotes)")


if __name__ == "__main__":
    main()
