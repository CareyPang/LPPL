"""Offline unit tests for research.data.margin_ratio panel builder and zone rules."""
from __future__ import annotations

import pandas as pd

from research.data import margin_ratio as M


def _synthetic_history(n: int = 420):
    days = [str(d.date()) for d in pd.bdate_range("2023-01-03", periods=n)]
    rows = []
    hs = {}
    for i, d in enumerate(days):
        # Wave between 222% and 296% with clear trough and peak
        if 80 <= i <= 95:
            ratio = 225.0 + abs(i - 88) * 1.2
        elif 200 <= i <= 215:
            ratio = 294.0 - abs(i - 208) * 1.2
        elif i >= n - 5:
            ratio = 236.5  # inside 220%-240% watch zone
        else:
            ratio = 262.0 + (i % 15) * 0.6
        rows.append({"date": d, "ratio": ratio, "balance_yi": 16000.0 + i * 8.0})
        hs[d] = 3500.0 + (i - 88) * 1.5
    return rows, hs, days


def test_classify_zone_thresholds():
    assert M.classify_zone(226.0)["zone"] == "deep_low"
    assert M.classify_zone(226.0)["alert_level"] == "high"
    assert M.classify_zone(236.5)["zone"] == "watch_low"
    assert M.classify_zone(236.5)["alert_level"] == "elevated"
    assert M.classify_zone(244.2)["zone"] == "approaching"
    assert M.classify_zone(244.2)["alert_level"] == "watch"
    assert M.classify_zone(266.0)["zone"] == "neutral"
    assert M.classify_zone(286.0)["zone"] == "high"


def test_build_panel_outputs_dual_axis_series_extrema_and_episodes():
    rows, hs, days = _synthetic_history(420)
    panel = M.build_panel(rows + [{"date": "2099-01-01", "ratio": 100.0, "balance_yi": 1.0}], hs, days[-1])
    assert panel["schema"] == M.SCHEMA_PANEL
    assert panel["asof"] == days[-1]
    assert panel["n"] == 420
    assert len(panel["series"]) == 420
    assert panel["latest"]["zone"] == "watch_low"
    assert panel["latest"]["hs300"] == hs[days[-1]]
    assert any(x["ratio"] <= 226.0 for x in panel["extrema"]["lows"])
    assert any(x["ratio"] >= 293.0 for x in panel["extrema"]["highs"])
    ep240 = next(e for e in panel["episodes"] if e["threshold"] == 240)
    assert ep240["episodes"] >= 1
    assert ep240["win_60d_pct"] is not None
