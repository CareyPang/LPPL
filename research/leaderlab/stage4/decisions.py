"""Pure cut-off decisions. Ratios are decimal returns. No execution quotes or labels here."""

import math


def classify(clv, ret, diff, ratio, below_ma, rival, limit_downs, strong_clv=0.55, weak_clv=0.25):
    """Called only for a first broken board or high pullback already known at 14:45."""
    if not all(
        v is not None and math.isfinite(v)
        for v in (clv, ret, diff, ratio, below_ma, rival, limit_downs)
    ):
        return "缺资料"
    if (
        clv < weak_clv
        or ret <= -0.05
        or (ratio >= 2.2 and diff < 0)
        or below_ma
        or rival
        or limit_downs >= 3
    ):
        return "转弱"
    if ret >= 0 and diff >= -0.005 and clv >= strong_clv and ratio <= 1.60:
        return "强承接"
    if ret >= -0.045 and clv >= weak_clv:
        return "待确认"
    return "转弱"


def morning(signal):
    return (
        signal["am_ok"]
        and -0.04 - 1e-10 <= signal["gap"] <= 0.015 + 1e-10
        and signal["rising_low"]
        and signal["c2"] >= signal["prev"]
        and signal["c2"] >= signal["vw2"]
        and signal["down_am"] == 0
    )


def afternoon(signal, mult=3.0, follow=0.60):
    return (
        signal["pm_ok"]
        and signal["c1435"] > signal["amHigh"]
        and signal["c1435"] > signal["vw1435"]
        and signal["mult1435"] >= mult
        and signal["follow"] >= follow
    )


def regime(breadth, up, down, before):
    # Percentile-free rules: all arguments observed at the previous close.
    if breadth < 0.30 or (down >= 20 and down > up):
        return "退潮"
    if breadth < 0.40:
        return "冰点"
    if breadth >= 0.72 and up >= 60:
        return "高潮"
    if breadth >= 0.5 and before < 0.40:
        return "修复"
    return "发酵" if breadth >= 0.5 else "修复"
