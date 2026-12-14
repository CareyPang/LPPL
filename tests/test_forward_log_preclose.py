"""收盘下限：盘中取到的当日日线不能当成收盘价封存；已有的盘中记录只加标注，不改原档。"""
import hashlib
import json

import pandas as pd
import pytest

from research.pipeline import forward_log as fl


@pytest.mark.parametrize(
    ("asof", "now", "ok", "fragment"),
    [
        ("2026-12-11", "2026-12-11T04:36:38+00:00", False, "before close-ready"),  # 12:36，实际发生过
        ("2026-12-11", "2026-12-11T14:59:00+08:00", False, "before close-ready"),
        ("2026-12-11", "2026-12-11T15:29:59+08:00", False, "before close-ready"),
        ("2026-12-11", "2026-12-11T15:30:00+08:00", True, "within seal deadline"),
        ("2026-12-11", "2026-12-12T10:00:00+08:00", True, "within seal deadline"),  # 周六
        ("2026-12-11", "2026-12-14T09:14:00+08:00", True, "within seal deadline"),  # 跨周末
        ("2026-12-11", "2026-12-14T09:15:00+08:00", False, "sealed after deadline"),
    ],
)
def test_guard_has_close_lower_bound(asof, now, ok, fragment):
    valid, message = fl.guard([asof], now)
    assert valid is ok
    assert fragment in message


@pytest.mark.parametrize(
    ("now", "is_open"),
    [
        ("2026-12-11T11:44:50+08:00", True),
        ("2026-12-11T15:29:00+08:00", True),
        ("2026-12-11T15:30:00+08:00", False),
        ("2026-12-11T18:30:00+08:00", False),
        ("2026-12-12T11:00:00+08:00", False),  # 周六
        ("2026-10-01T11:00:00+08:00", False),  # 国庆休市
    ],
)
def test_session_open_now(now, is_open):
    assert fl.session_open_now(now)[0] is is_open


def _contract(asof, close):
    return dict(asof=asof, data_version="v", model_version="m",
                price_history=dict(dates=["2026-12-10", asof], open=[1, 2], high=[1, 2], low=[1, 2],
                                   close=[3600.0, close], volume=[1, 2]))


@pytest.fixture
def box(tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    root = tmp_path / "forward_log"
    monkeypatch.setattr(fl, "SRC", src)
    monkeypatch.setattr(fl, "ROOT", root)
    monkeypatch.setattr(fl, "LEDGER", root / "ledger.jsonl")
    root.mkdir()
    return src, root


def test_seal_skips_intraday_and_one_failed_symbol_does_not_block_others(box):
    src, root = box
    (src / "sh000001_latest.json").write_text(json.dumps(_contract("2026-12-11", 3615.40)))
    assert fl.seal(("sh000001", "sh000016"), now="2026-12-11T12:36:38+08:00") == []
    assert not (root / "ledger.jsonl").exists()

    (src / "sh000001_latest.json").write_text(json.dumps(_contract("2026-12-11", 3629.10)))
    rows = fl.seal(("sh000001", "sh000016"), now="2026-12-11T17:00:00+08:00")  # sh000016 没有文件
    assert [r["symbol"] for r in rows] == ["sh000001"]
    assert rows[0]["sealed_at"] == "2026-12-11T09:00:00+00:00"
    assert len(rows[0]["close_history_hash"]) == 64 and len(rows[0]["bars_hash"]) == 64


def test_same_day_rerun_keeps_first_seal(box):
    src, root = box
    (src / "sh000001_latest.json").write_text(json.dumps(_contract("2026-12-11", 3629.10)))
    first = fl.seal(("sh000001",), now="2026-12-11T17:00:00+08:00")
    (src / "sh000001_latest.json").write_text(json.dumps(_contract("2026-12-11", 3630.00)))  # 来源修订
    assert fl.seal(("sh000001",), now="2026-12-11T19:00:00+08:00") == []
    sealed = root / "2026-12-11" / "sh000001.json"
    assert hashlib.sha256(sealed.read_bytes()).hexdigest() == first[0]["sha256"]


def test_price_hash_changes_with_last_close_only_not_with_generation_time():
    a, b = _contract("2026-12-11", 3615.40), _contract("2026-12-11", 3629.10)
    assert fl.price_hashes(a)["close_history_hash"] != fl.price_hashes(b)["close_history_hash"]
    assert fl.price_hashes(a) == fl.price_hashes({**a, "generated_at": "later", "top": {"x": 1}})
    assert fl.price_hashes({"asof": "2026-12-11"}) == dict(close_history_hash=None, bars_hash=None)


def _ledger_row(root, asof, sym, sealed_at):
    p = root / asof / f"{sym}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(_contract(asof, 1.0)))
    row = dict(asof=asof, symbol=sym, sha256=hashlib.sha256(p.read_bytes()).hexdigest(), sealed_at=sealed_at,
               data_version="v", model_version="m", path=str(p))
    with (root / "ledger.jsonl").open("a") as f:
        f.write(json.dumps(row) + "\n")


def test_annotate_is_append_only_and_idempotent(box):
    _, root = box
    _ledger_row(root, "2026-12-10", "sh000001", "2026-12-10T10:50:00+00:00")
    _ledger_row(root, "2026-12-11", "sh000001", "2026-12-11T04:36:38+00:00")
    before = (root / "ledger.jsonl").read_bytes(), (root / "2026-12-11" / "sh000001.json").read_bytes()

    assert fl.check()["ok"] is False and fl.check()["pre_close_unannotated"] == [dict(asof="2026-12-11", symbol="sh000001")]
    rows = fl.annotate_pre_close()
    assert [(r["asof"], r["flag"]) for r in rows] == [("2026-12-11", "PRE_CLOSE")]
    assert fl.annotate_pre_close() == []
    assert ((root / "ledger.jsonl").read_bytes(), (root / "2026-12-11" / "sh000001.json").read_bytes()) == before
    c = fl.check()
    assert c["ok"] is True and c["pre_close"] == [dict(asof="2026-12-11", symbol="sh000001")]

    kept = fl.eod_only(fl.verify())
    assert list(kept["asof"]) == ["2026-12-10"]


def test_check_reports_missing_symbol_on_a_sealed_day(box):
    _, root = box
    for sym in ("sh000001", "sh000016"):
        _ledger_row(root, "2026-12-09", sym, "2026-12-09T10:50:00+00:00")
    _ledger_row(root, "2026-12-10", "sh000001", "2026-12-10T10:50:00+00:00")
    assert fl.check()["missing_pairs"] == [dict(asof="2026-12-10", symbol="sh000016")]


def test_repo_ledger_pre_close_rows_are_all_annotated():
    led = fl._ledger()
    pre = fl._pre_close_rows(led)
    ann = fl.annotations()
    assert set(zip(pre["asof"], pre["symbol"], strict=True)) == set(zip(ann["asof"], ann["symbol"], strict=True))
    assert set(pre["asof"]) == {"2026-12-11"} and len(pre) == 6
    assert isinstance(fl.eod_only(led), pd.DataFrame) and len(fl.eod_only(led)) == len(led) - 6
