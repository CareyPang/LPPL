import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from research.eval import limit_v2 as v

ROOT = Path(__file__).resolve().parents[1]


def _rows(n_days=320, n_codes=6, seed=0):
    rng = np.random.default_rng(seed)
    days = [d.date().isoformat() for d in pd.bdate_range("2020-01-01", periods=n_days)]
    parts = []
    for i in range(n_codes):
        keep = rng.random(n_days) > 0.05  # 停牌的日子没有行
        lim = rng.random(n_days) < 0.15
        parts.append(pd.DataFrame({"date": days, "code": f"sz.00000{i}", "lim": lim})[keep])
    return pd.concat(parts, ignore_index=True).sort_values(["code", "date"]).reset_index(drop=True)


def test_rolled_state_matches_full_history_and_survives_a_round_trip(tmp_path):
    r = _rows()
    days = sorted(r.date.unique())
    full = v.full_history(r)
    state = v.make_state(r, days[-40])
    v.write_state(state, tmp_path / "s.csv")
    state = v.read_state(tmp_path / "s.csv")
    window = r[r.date >= days[-45]].reset_index(drop=True)
    for day in (days[-20], days[-1]):  # 分两次滚
        hist, state = v.roll_state(window, state, day)
        want = full[r.date == day].set_index(r.code[r.date == day])
        got = hist.set_index(window.code[hist.index])
        assert len(got) and np.allclose(got, want.loc[got.index])
    again, same = v.roll_state(window, state, days[-1])  # 同一天重跑不重复计数
    assert same["codes"] == state["codes"] and np.allclose(again, hist)


def test_state_must_connect_to_the_window():
    r = _rows(60, 2)
    days = sorted(r.date.unique())
    with pytest.raises(ValueError):
        v.roll_state(r, {"asof": days[-1], "codes": {}}, days[-2])
    with pytest.raises(ValueError):
        v.roll_state(r[r.date > days[10]], {"asof": days[5], "codes": {}}, days[-1])


def test_history_columns_do_not_see_later_rows():
    r = _rows()
    cut = r[r.date <= sorted(r.date.unique())[200]]
    a, b = v.full_history(r).loc[cut.index], v.full_history(cut)
    assert np.allclose(a, b)


def test_tree_scoring_and_missing_values():
    tree = {"f": [0, 0, 0], "t": [0.5, 0, 0], "m": [1, 0, 0], "l": [1, 0, 0], "r": [2, 0, 0],
            "leaf": [0, 1, 1], "v": [0.0, -1.0, 1.0]}  # fmt: skip
    model = {"cols": ["a"], "mu": [0.0], "sd": [1.0], "base": 0.0, "trees": [tree, tree]}
    p = v.predict(model, pd.DataFrame({"a": [0.0, 1.0, np.nan]}))
    assert np.allclose(p, 1 / (1 + np.exp([2.0, -2.0, 2.0])))
    with pytest.raises(ValueError):
        v.predict(model, pd.DataFrame({"b": [0.0]}))


def test_miss_reasons():
    assert v.miss(0.05, True) == "触板未封住"
    assert v.miss(0.05, False) == "高开 3% 以上回落"
    assert v.miss(-0.04, False) == "低开 3% 以上"
    assert v.miss(0.0, False) == "平开走弱"


def test_published_model_only_uses_signals_before_it_starts():
    model = json.loads((ROOT / "reports/limit_v2/model.json").read_text(encoding="utf-8"))
    result = json.loads((ROOT / "reports/limit_v2/result.json").read_text(encoding="utf-8"))
    assert model["version"] == v.VERSION == result["version"]
    for pool in "LS":
        assert model[pool]["train_to"] < model[pool]["start"] <= result[pool]["test"]["range"][1]
        assert result[pool]["dev"]["range"][1] < result[pool]["test"]["range"][0]
        assert len(model[pool]["trees"]) == v.GBM["max_iter"]
    state = v.read_state(ROOT / "reports/limit_v2/state_seed.csv")
    assert state["asof"] == result["L"]["test"]["range"][1] or state["asof"] > model["L"]["start"]
    lbh_path = ROOT / "reports/limit_v2/model_lbh.json"
    assert lbh_path.is_file()
    lbh = json.loads(lbh_path.read_text(encoding="utf-8"))
    assert lbh["version"] == v.LBH_VERSION and lbh["threshold"] == v.LBH_THRESHOLD and lbh["max_picks"] == v.LBH_TOP_N
    assert lbh["L_bh"]["train_to"] < lbh["L_bh"]["start"]
    assert len(lbh["L_bh"]["trees"]) == v.GBM["max_iter"]

