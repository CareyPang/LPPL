import pytest

from research.pipeline.stock_history_plan import plan, shards


def entry(asof="2026-12-04", history_asof=None, compatible=False, status="eligible"):
    return {
        "asof": asof,
        "history_asof": history_asof,
        "history_compatible": compatible,
        "status": status,
    }


def test_missing_histories_come_before_stale_ones_and_fresh_ones_are_skipped():
    index = {
        "000001": entry(history_asof="2026-10-30", compatible=True),
        "000002": entry(),
        "000003": entry(history_asof="2026-12-02", compatible=True),
        "000004": entry(history_asof="2026-10-09", compatible=True),
        "000005": entry(history_asof="2026-12-04", compatible=False),
    }
    codes = ["000001", "000002", "000003", "000004", "000005"]
    assert plan(index, codes, 10) == ["000002", "000005", "000004", "000001"]
    assert plan(index, codes, 3) == ["000002", "000005", "000004"]


def test_stocks_without_a_published_current_result_are_not_planned():
    index = {"000001": entry(status="error"), "000002": {"asof": None}}
    assert plan(index, ["000001", "000002", "000009"], 5) == []


def test_limit_must_be_positive():
    with pytest.raises(ValueError):
        plan({}, [], 0)


def test_shards_split_evenly_and_never_exceed_the_code_count():
    assert shards(["a", "b", "c", "d", "e"], 2) == [["a", "c", "e"], ["b", "d"]]
    assert shards(["a"], 10) == [["a"]]
    assert shards([], 10) == []
