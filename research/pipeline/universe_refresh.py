"""中证指数公司公布的上证50 / 沪深300 / 中证500 成分名单定期刷新（非 PIT，只是最近公布名单）。

成分有增减时改写 universe_current.json、universe_csi500.json、stock_names.json（只补新代码）和 catalog.json；
没有增减时不写任何文件。名单的数量和代码格式都对才接受，取数失败直接报错，不留半份结果。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import unicodedata
from datetime import datetime
from io import BytesIO
from pathlib import Path

import pandas as pd

from research.data.constituent_download import download
from scripts.make_universe import make_universe

from . import catalog

URL = "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/cons/{code}cons.xls"
SIZES = {"sh000016": 50, "sh000300": 300, "sh000905": 500}
UA = "Mozilla/5.0"


def parse(content: bytes, key: str) -> tuple[str, dict[str, str]]:
    """成分文件 → (文件日期 YYYY-MM-DD, {代码: 名称})；列顺序固定：日期、指数代码、…、成份券代码、成份券名称。"""
    frame = pd.read_excel(BytesIO(content), dtype=str)
    if frame.shape[1] < 6 or frame.empty:
        raise ValueError(f"{key} 成分文件格式不对")
    if set(frame.iloc[:, 1].str.strip()) != {key[2:]}:
        raise ValueError(f"{key} 成分文件里的指数代码不是 {key[2:]}")
    dates = set(frame.iloc[:, 0].str.strip())
    if len(dates) != 1 or not re.fullmatch(r"[0-9]{8}", str(next(iter(dates)))):
        raise ValueError(f"{key} 成分文件日期不唯一或格式不对")
    day = datetime.strptime(next(iter(dates)), "%Y%m%d").date().isoformat()
    if frame.iloc[:, 4:6].isna().any().any():
        raise ValueError(f"{key} 成分文件里有空的代码或名称")
    members = {
        str(code).strip().zfill(6): "".join(unicodedata.normalize("NFKC", str(name)).split())
        for code, name in zip(frame.iloc[:, 4], frame.iloc[:, 5], strict=True)
    }
    if len(members) != SIZES[key] or len(frame) != SIZES[key]:
        raise ValueError(f"{key} 应有 {SIZES[key]} 只成分，文件里是 {len(members)} 只（{len(frame)} 行）")
    if any(
        not re.fullmatch(r"\d{6}", code) or not name or re.search(r"[<>&\"'`]", name)
        for code, name in members.items()
    ):
        raise ValueError(f"{key} 成分文件里有无效代码、空名称或名称含 HTML 字符")
    return day, members


def fetch(key: str) -> tuple[str, dict[str, str]]:
    return parse(download(URL.format(code=key[2:]), UA), key)


def refresh(fetched: dict[str, tuple[str, dict[str, str]]]) -> dict[str, dict[str, list[str]]]:
    """返回各指数的增减；全部为空表示没有变化、没有写文件。"""
    data = catalog.DATA
    path = data / "universe_current.json"
    current = json.loads(path.read_text(encoding="utf-8"))
    changes = {}
    for key in SIZES:
        previous = current["source_date"].get(key)
        if previous and fetched[key][0] < previous:
            raise ValueError(f"{key} 成分日期倒退：{fetched[key][0]} < {previous}，保留原名单")
        old, new = set(current["indices"].get(key, [])), set(fetched[key][1])
        if old != new:
            changes[key] = {"added": sorted(new - old), "removed": sorted(old - new)}
    if not changes:
        return changes
    latest = max(day for day, _ in fetched.values())
    current["fetched"] = latest
    for key in SIZES:
        current["indices"][key] = sorted(fetched[key][1])
        current["source_date"][key] = fetched[key][0]
    path.write_text(json.dumps(current, ensure_ascii=False), encoding="utf-8")
    make_universe("sh000905", path, data)

    names_path = data / "stock_names.json"
    names = json.loads(names_path.read_text(encoding="utf-8"))
    cons_names = {code: name for _, members in fetched.values() for code, name in members.items()}
    for code in fetched["sh000300"][1]:
        names.setdefault(code, cons_names[code])
    names_path.write_text(
        json.dumps(dict(sorted(names.items())), ensure_ascii=False, indent=0), encoding="utf-8"
    )
    existing = {
        row["code"]: row["name"]
        for row in json.loads((data / "catalog.json").read_text(encoding="utf-8"))["rows"]
        if row["type"] == "stock"
    }
    (data / "catalog.json").write_text(
        json.dumps(catalog.build({**cons_names, **existing}), ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return changes


def summary(changes: dict[str, dict[str, list[str]]], names: dict[str, str]) -> str:
    label = {"sh000016": "上证50", "sh000300": "沪深300", "sh000905": "中证500"}
    lines = []
    for key, diff in changes.items():
        lines.append(f"- {label[key]}：调入 {len(diff['added'])} 只，调出 {len(diff['removed'])} 只")
        if diff["added"]:
            lines.append("  - 调入：" + "、".join(f"{names.get(c, c)}（{c}）" for c in diff["added"]))
        if diff["removed"]:
            lines.append("  - 调出：" + "、".join(f"{names.get(c, c)}（{c}）" for c in diff["removed"]))
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", type=Path, help="把增减清单写到这个文件")
    args = parser.parse_args()
    fetched = {key: fetch(key) for key in SIZES}
    old_names = {
        row["code"]: row["name"]
        for row in json.loads((catalog.DATA / "catalog.json").read_text(encoding="utf-8"))["rows"]
    }
    changes = refresh(fetched)
    names = {**old_names, **{c: n for _, members in fetched.values() for c, n in members.items()}}
    text = summary(changes, names) if changes else "成分没有变化。"
    print(text)
    if args.summary:
        args.summary.write_text(text + "\n", encoding="utf-8")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            out.write(f"changed={'true' if changes else 'false'}\n")


if __name__ == "__main__":
    main()
