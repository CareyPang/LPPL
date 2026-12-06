"""标的目录：个股取沪深300 与中证500 成分并集，所属指数与成分名单一致。"""

import json

from research.pipeline import catalog


def test_catalog_lists_csi300_and_csi500_members_with_membership():
    cur = json.loads((catalog.DATA / "universe_current.json").read_text())["indices"]
    known = json.loads((catalog.DATA / "stock_names.json").read_text())
    kept = next(c for c in sorted(cur["sh000300"]) if c in known)
    added = next(c for c in sorted(cur["sh000905"]) if c not in known)
    doc = catalog.build({added: "补充名称", kept: "不应覆盖"})
    stocks = {r["code"]: r for r in doc["rows"] if r["type"] == "stock"}
    assert set(stocks) == set(cur["sh000300"]) | set(cur["sh000905"])
    for key in catalog.MEMBER_KEYS:
        assert {c for c, r in stocks.items() if key in r["member_of"]} == set(cur[key])
    assert stocks[added]["name"] == "补充名称"
    assert stocks[kept]["name"] == known[kept]  # stock_names.json 优先
    assert doc["n"] == len(doc["rows"])


def test_committed_catalog_matches_membership_and_has_names():
    cur = json.loads((catalog.DATA / "universe_current.json").read_text())["indices"]
    rows = json.loads(catalog.OUT.read_text())["rows"]
    csi500 = [r for r in rows if "sh000905" in r["member_of"]]
    assert {r["code"] for r in csi500} == set(cur["sh000905"])
    assert all(r["name"] and r["name"] != r["code"] for r in csi500)
    assert not [r["name"] for r in rows if any("\uff01" <= ch <= "\uff5e" for ch in r["name"])]


def test_list_names_strips_whitespace_and_fullwidth_letters(tmp_path):
    path = tmp_path / "stock_list.json"
    path.write_text(json.dumps({"fields": ["code", "name", "py", "kind"], "rows": [["000002", "万  科Ａ", "wk", "a"]]}))
    assert catalog._list_names(path) == {"000002": "万科A"}
