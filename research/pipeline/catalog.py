"""原站 F03 资产目录：标的主数据表（代码、名称、交易所、类型、所属指数、是否有单资产契约）。

只整合已有静态来源（universe.py 的 BROAD/INDUSTRY、stock_names.json、universe_current.json 的中证最近公布成分，非 PIT），
个股取沪深300 与中证500 成分的并集；stock_names.json 里没有的名称可用 --names 指向每日发布的 market/stock_list.json 补齐，
不抓取、不计算任何模型量。输出 web/mock/data/catalog.json，供 workbench.html 资产目录页搜索/筛选。
"""

from __future__ import annotations

import argparse
import json
import unicodedata
from pathlib import Path

from .universe import BROAD, INDUSTRY

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "web/mock/data"
OUT = DATA / "catalog.json"
EXCH = {"sh": "SSE 上交所", "sz": "SZSE 深交所"}
BOARD = {"60": "沪市主板", "68": "科创板", "00": "深市主板", "30": "创业板"}


def _sym(code6: str) -> str:
    return ("sh" if code6.startswith(("6", "9")) else "sz") + code6


MEMBER_KEYS = ("sh000016", "sh000300", "sh000905")


def build(extra_names: dict | None = None) -> dict:
    cur = json.loads((DATA / "universe_current.json").read_text())
    names = {**(extra_names or {}), **json.loads((DATA / "stock_names.json").read_text())}
    members = {k: set(v) for k, v in cur["indices"].items()}
    contracts = {
        p.name.split("_")[0] for p in DATA.glob("*_latest.json") if p.name != "universe_latest.json"
    }
    rows = []
    for sym, name in BROAD.items():
        rows.append(
            dict(
                symbol=sym,
                code=sym[2:],
                name=name,
                exchange=EXCH[sym[:2]],
                type="index",
                board=None,
                member_of=[],
                dashboard=sym in contracts,
            )
        )
    for sym, name in INDUSTRY.items():
        rows.append(
            dict(
                symbol=sym,
                code=sym[2:],
                name=name,
                exchange="CSI 中证指数",
                type="industry",
                board=None,
                member_of=[],
                dashboard=sym in contracts,
            )
        )
    for code in sorted(members["sh000300"] | members.get("sh000905", set())):
        sym = _sym(code)
        rows.append(
            dict(
                symbol=sym,
                code=code,
                name=names.get(code, code),
                exchange=EXCH[sym[:2]],
                type="stock",
                board=BOARD.get(code[:2]),
                member_of=[k for k in MEMBER_KEYS if code in members.get(k, ())],
                dashboard=False,
            )
        )
    return dict(
        generated=cur.get("fetched"),
        membership_source=cur.get("note"),
        source_date=cur.get("source_date"),
        n=len(rows),
        index_names={**BROAD, **INDUSTRY},
        rows=rows,
    )


def _list_names(path: Path) -> dict:
    """market/stock_list.json（fields 含 code、name）→ {代码: 名称}；全角字母转半角（深桑达Ａ → 深桑达A），去掉空白。"""
    doc = json.loads(path.read_text())
    fields = doc["fields"]
    ci, ni = fields.index("code"), fields.index("name")
    return {row[ci]: "".join(unicodedata.normalize("NFKC", str(row[ni])).split()) for row in doc["rows"] if row[ni]}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--names", type=Path, help="market/stock_list.json，用来补 stock_names.json 里没有的名称")
    args = ap.parse_args()
    OUT.write_text(json.dumps(build(_list_names(args.names) if args.names else None), ensure_ascii=False, indent=1))
    print(OUT, json.loads(OUT.read_text())["n"])
