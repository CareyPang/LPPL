import json
import shutil
from io import BytesIO

import pandas as pd
import pytest

from research.pipeline import catalog, universe_refresh


def _xls(key, members, day="20261214"):
    frame = pd.DataFrame(
        [[day, key[2:], "x", "x", code, name, "x", "x", "x"] for code, name in members.items()],
        columns=list("abcdefghi"),
    )
    buf = BytesIO()
    frame.to_excel(buf, index=False)
    return buf.getvalue()


@pytest.fixture
def data(tmp_path, monkeypatch):
    for name in ("universe_current.json", "universe_csi500.json", "stock_names.json", "catalog.json"):
        shutil.copy(catalog.DATA / name, tmp_path / name)
    monkeypatch.setattr(catalog, "DATA", tmp_path)
    return tmp_path


def _fetched(data):
    cur = json.loads((data / "universe_current.json").read_text())
    names = {r["code"]: r["name"] for r in json.loads((data / "catalog.json").read_text())["rows"]}
    return {
        key: (cur["source_date"][key], {c: names.get(c, "名称") for c in codes})
        for key, codes in cur["indices"].items()
    }


def test_parse_reads_date_codes_and_halfwidth_names():
    members = {f"{i:06d}": "深桑达Ａ" for i in range(1, 51)}
    day, parsed = universe_refresh.parse(_xls("sh000016", members), "sh000016")
    assert day == "2026-12-14"
    assert parsed["000001"] == "深桑达A" and len(parsed) == 50


def test_parse_rejects_wrong_count_and_wrong_index():
    members = {f"{i:06d}": "名称" for i in range(1, 50)}
    with pytest.raises(ValueError, match="应有 50 只"):
        universe_refresh.parse(_xls("sh000016", members), "sh000016")
    members["000050"] = "名称"
    with pytest.raises(ValueError, match="指数代码"):
        universe_refresh.parse(_xls("sh000300", members), "sh000016")


def test_refresh_without_changes_writes_nothing(data):
    before = {p.name: p.read_bytes() for p in data.iterdir()}
    assert universe_refresh.refresh(_fetched(data)) == {}
    assert {p.name: p.read_bytes() for p in data.iterdir()} == before


def test_refresh_rejects_regression_in_one_file_before_writes(data):
    before = {p.name: p.read_bytes() for p in data.iterdir()}
    fetched = _fetched(data)
    _, codes = fetched["sh000905"]
    fetched["sh000905"] = ("2001-01-01", codes)
    with pytest.raises(ValueError, match="日期倒退"):
        universe_refresh.refresh(fetched)
    assert before == {p.name: p.read_bytes() for p in data.iterdir()}


def test_no_partial_write_on_late_timeout(data, monkeypatch):
    before = {p.name: p.read_bytes() for p in data.iterdir()}
    fetched = _fetched(data)

    def fail_last(key):
        if key == "sh000905":
            raise TimeoutError("timed out")
        return fetched[key]

    monkeypatch.setattr(universe_refresh, "fetch", fail_last)
    monkeypatch.setattr("sys.argv", ["universe_refresh"])
    with pytest.raises(TimeoutError):
        universe_refresh.main()
    assert before == {p.name: p.read_bytes() for p in data.iterdir()}


def test_refresh_moves_a_stock_between_indices_and_rebuilds_outputs(data):
    fetched = _fetched(data)
    out300 = sorted(fetched["sh000300"][1])[0]
    in300 = sorted(fetched["sh000905"][1])[0]
    m300 = dict(fetched["sh000300"][1])
    m500 = dict(fetched["sh000905"][1])
    name_in = m500.pop(in300)
    m300.pop(out300)
    m300[in300] = name_in
    m500["301999"] = "新调入"
    fetched["sh000300"] = ("2999-12-31", m300)
    fetched["sh000905"] = ("2999-12-31", m500)
    if out300 in fetched["sh000016"][1]:
        pytest.skip("样本股同时在上证50")

    changes = universe_refresh.refresh(fetched)

    assert changes["sh000300"] == {"added": [in300], "removed": [out300]}
    assert changes["sh000905"] == {"added": ["301999"], "removed": [in300]}
    cur = json.loads((data / "universe_current.json").read_text())
    assert cur["fetched"] == "2999-12-31" and cur["source_date"]["sh000905"] == "2999-12-31"
    assert {k: len(v) for k, v in cur["indices"].items()} == universe_refresh.SIZES
    csi500 = json.loads((data / "universe_csi500.json").read_text())
    assert csi500["snapshot"] == "2999-12-31" and "301999" in csi500["codes"] and in300 not in csi500["codes"]
    assert json.loads((data / "stock_names.json").read_text())[in300] == name_in
    rows = {r["code"]: r for r in json.loads((data / "catalog.json").read_text())["rows"] if r["type"] == "stock"}
    assert rows["301999"]["name"] == "新调入" and rows["301999"]["member_of"] == ["sh000905"]
    assert rows[in300]["member_of"] == ["sh000300"] and rows[in300]["name"] == name_in
    assert out300 not in rows
    text = universe_refresh.summary(changes, {"301999": "新调入"})
    assert "中证500：调入 1 只，调出 1 只" in text and "新调入（301999）" in text


@pytest.mark.parametrize("bad", [None, "<img src=x onerror=alert(1)>"])
def test_parse_rejects_blank_and_markup_names(bad):
    members = {f"{i:06d}": "名称" for i in range(1, 51)}
    members["000007"] = bad
    with pytest.raises(ValueError, match="名称"):
        universe_refresh.parse(_xls("sh000016", members), "sh000016")
