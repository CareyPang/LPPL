"""前瞻日志（FBE 做法）：把日更契约 JSON 原样封存并记录 sha256，事后按同一判据复盘。

seal  ：把 web/mock/data/<sym>_latest.json 复制到 forward_log/<asof>/<sym>.json，追加 forward_log/ledger.jsonl
        {asof, symbol, sha256, sealed_at, data_version, model_version, close_history_hash, bars_hash,
         input_close_sha256, input_n_bars, code_version, artifact_commit, published_at}；
        同一 (asof, symbol) 已封存则跳过（不覆盖）；早于 as-of 当日 15:30（Asia/Shanghai）的不封存。
        --src DIR 指定来源目录；--artifact-commit / --published-at 记下这份文件在 stock-results 上的提交和提交时间
        （forward_log_seal 用它直接封存 index_daily 已发布的那份文件，不再另算一遍）。提交时间早于 15:30 的不封存。
published：核对某目录下的 <sym>_latest.json 与已封存的同一 as-of 记录是否逐字节相同，不同则 exit 1。
preclose：现在是交易日且未到 15:30 则 exit 3（拟合前调用：此时取到的当日日线不是收盘价）。
annotate：给 sealed_at 早于 as-of 当日 15:30 的旧记录在 forward_log/annotations.jsonl 追加 PRE_CLOSE 标注；
        原档与 ledger 不改。review / precision 不读带标注的记录。
review：（下述为 v1 旧口径，保留为 review-v1；默认的 review 用 research.eval.forward_events 的 v2 口径）读取 ledger 中 since 之后的记录，取 top.indicators[scale].confidence[set]（6–12m / 12–24m × box/standard/end），
        报警 = 置信度 ≥ 0.05；用最新行情重算 ε-回撤顶标签（research.labels.run_top.build），按 H=120 算 A1/A2 与循环平移对照
        （与开发/校准/测试段同一函数）。顶标签需要事件后 ≥80 日成熟，所以复盘只覆盖 asof ≤ 最新日 − 120 交易日的记录。
用法：python -m research.pipeline.forward_log seal | review [--since 2026-01-01]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from collections.abc import Sequence
from datetime import date, datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from ..data.trading_calendar import cn_sessions, future_trading_days
from ..features.lppls_scan import OPTIMIZER_NAMES

UTC = timezone.utc  # noqa: UP017 — 运行环境 Python 3.10
SHANGHAI = ZoneInfo("Asia/Shanghai")

ROOT = Path("forward_log")
LEDGER = ROOT / "ledger.jsonl"
CLOSE_READY = time(15, 30)  # 15:00 收盘 + 30 分钟，等数据源写完当日日线
PRE_CLOSE = "PRE_CLOSE"
SRC = Path("web/mock/data")
SYMS = ("sh000001", "sh000016", "sh000300", "sh000905", "sz399001", "sz399006")
Q, H = 0.05, 120
SETS = ("box", "standard", "end")
SCALES = ("6-12m", "12-24m")


def seal_deadline(asof: date | str) -> datetime:
    asof_date = date.fromisoformat(asof) if isinstance(asof, str) else asof
    next_trading_day = future_trading_days(pd.Timestamp(asof_date), 1)[0].date()
    return datetime.combine(next_trading_day, time(9, 15), tzinfo=SHANGHAI)


def seal_open(asof: date | str) -> datetime:
    """as-of 当日日线可视为收盘数据的最早时刻。"""
    asof_date = date.fromisoformat(asof) if isinstance(asof, str) else asof
    return datetime.combine(asof_date, CLOSE_READY, tzinfo=SHANGHAI)


def _shanghai(now: datetime | str | None) -> datetime:
    if isinstance(now, str):
        now = datetime.fromisoformat(now)
    current = now or datetime.now(SHANGHAI)
    if current.tzinfo is None:
        current = current.replace(tzinfo=SHANGHAI)
    return current.astimezone(SHANGHAI)


def session_open_now(now: datetime | str | None = None) -> tuple[bool, str]:
    """True = 今天是交易日且还没到 15:30：此时取数会把盘中价当成当日收盘。"""
    current = _shanghai(now)
    day = pd.Timestamp(current.date())
    if len(cn_sessions(day, day)) and current < seal_open(current.date()):
        return True, f"{current.isoformat(timespec='minutes')} is before close-ready {CLOSE_READY.isoformat(timespec='minutes')} on a trading day"
    return False, f"{current.isoformat(timespec='minutes')}: no session in progress"


def price_hashes(rec: dict) -> dict[str, str | None]:
    """close_history_hash = 契约里 price_history 的日期 + 收盘；bars_hash = 同一段的日期 + OHLCV。旧档没有 price_history 时为 None。

    注意：price_history 是导出时截取的最近约 756 根、保留三位小数的展示序列，不是拟合实际读入的全部价格
    （daily 用到约 1500 根未取整的收盘）。两个哈希只能发现这段展示序列的差异，不能证明入模输入相同。
    """
    ph = rec.get("price_history") or {}
    if not ph.get("dates") or not ph.get("close"):
        return dict(close_history_hash=None, bars_hash=None)

    def digest(keys: tuple[str, ...]) -> str:
        body = json.dumps([ph.get(k) for k in keys], separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(body.encode()).hexdigest()

    return dict(close_history_hash=digest(("dates", "close")),
                bars_hash=digest(("dates", "open", "high", "low", "close", "volume")))


def _trading_days_after(start: date, end: date) -> list[str]:
    start_day = pd.Timestamp(start).normalize() + pd.Timedelta(days=1)
    end_day = pd.Timestamp(end).normalize()
    if end_day < start_day:
        return []
    return [day.date().isoformat() for day in cn_sessions(start_day, end_day)]


def guard(asofs: Sequence[date | str], now: datetime | str | None = None) -> tuple[bool, str]:
    try:
        distinct_asofs = {
            date.fromisoformat(asof) if isinstance(asof, str) else asof for asof in asofs
        }
    except ValueError as exc:
        return False, f"invalid as-of date: {exc}"

    if len(distinct_asofs) != 1:
        return False, f"expected exactly one distinct new as-of, got {len(distinct_asofs)}"

    asof = next(iter(distinct_asofs))
    current = _shanghai(now)
    if asof > current.date():
        return False, f"as-of {asof} is after today {current.date()} Asia/Shanghai"
    if current < seal_open(asof):
        return False, f"sealed before close-ready {seal_open(asof).isoformat(timespec='minutes')} (intraday bar)"

    deadline = seal_deadline(asof)
    if current >= deadline:
        return False, f"sealed after deadline {deadline.isoformat(timespec='minutes')}"
    return True, f"within seal deadline {deadline.isoformat(timespec='minutes')}"


def _ledger() -> pd.DataFrame:
    if not LEDGER.exists():
        return pd.DataFrame(columns=["asof", "symbol", "sha256", "sealed_at", "data_version", "model_version", "path"])
    return pd.DataFrame([json.loads(x) for x in LEDGER.read_text().splitlines() if x.strip()])


def _annotations_path() -> Path:
    return ROOT / "annotations.jsonl"


def _sealed_early(asof: str, sealed_at: object) -> bool:
    try:
        return _shanghai(str(sealed_at)) < seal_open(asof)
    except ValueError:  # 无法解析的时间不判为盘中
        return False


def annotations() -> pd.DataFrame:
    if not _annotations_path().exists():
        return pd.DataFrame(columns=["asof", "symbol", "sha256", "flag", "reason", "annotated_at"])
    return pd.DataFrame([json.loads(x) for x in _annotations_path().read_text(encoding="utf-8").splitlines() if x.strip()])


def _pre_close_rows(led: pd.DataFrame) -> pd.DataFrame:
    if not len(led):
        return led
    early = [_sealed_early(a, t) for a, t in zip(led["asof"], led["sealed_at"], strict=True)]
    return led[np.array(early, dtype=bool)]


def annotate_pre_close() -> list[dict]:
    """给早于收盘的旧记录追加标注（幂等）。原档字节、ledger 行和 sha256 都不动。"""
    ann = annotations()
    done = set(zip(ann["asof"], ann["symbol"], ann["flag"], strict=True)) if len(ann) else set()
    out = []
    for r in _pre_close_rows(_ledger()).itertuples():
        if (r.asof, r.symbol, PRE_CLOSE) in done:
            continue
        local = _shanghai(r.sealed_at).isoformat(timespec="seconds")
        out.append(dict(asof=r.asof, symbol=r.symbol, sha256=r.sha256, flag=PRE_CLOSE,
                        reason=f"sealed_at {local} 早于当日 {CLOSE_READY.isoformat(timespec='minutes')}，末条日线是盘中价",
                        annotated_at=datetime.now(UTC).isoformat(timespec="seconds")))
    if out:
        with _annotations_path().open("a", encoding="utf-8") as f:
            for row in out:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return out


def eod_only(led: pd.DataFrame) -> pd.DataFrame:
    """去掉带 PRE_CLOSE 标注的记录（日终实绩只算收盘后封存的）。"""
    ann = annotations()
    if not len(led) or not len(ann):
        return led
    bad = set(zip(ann.loc[ann["flag"] == PRE_CLOSE, "asof"], ann.loc[ann["flag"] == PRE_CLOSE, "symbol"], strict=True))
    keep = [(a, s) not in bad for a, s in zip(led["asof"], led["symbol"], strict=True)]
    return led[np.array(keep, dtype=bool)]


def seal(syms: tuple[str, ...] = SYMS, now: datetime | str | None = None, src: Path | None = None,
         artifact_commit: str | None = None, published_at: datetime | str | dict | None = None,
         optimizer: str | None = None) -> list[dict]:
    """src 默认为 SRC。给了 published_at（这份文件发布到 stock-results 的提交时间；可以是 {symbol: 时间}，
    各文件不在同一次提交里发布时每个指数记自己的时间，字典里没有的指数不封存）时，
    早于 as-of 当日 15:30 发布的文件不封存：它是盘中算的。
    给了 optimizer 时只封存用这个优化器算的文件（手动用别的优化器发布的结果不进前瞻记录）。"""
    led = _ledger()
    current = _shanghai(now)
    per_symbol = published_at if isinstance(published_at, dict) else None
    src = SRC if src is None else Path(src)
    done = set(zip(led["asof"], led["symbol"], strict=True)) if len(led) else set()
    out = []
    for s in syms:
        p = src / f"{s}_latest.json"
        if not p.exists():
            continue
        rec = json.loads(p.read_text())
        asof = rec["asof"]
        if (asof, s) in done:
            continue
        if per_symbol is not None and not per_symbol.get(s):
            print(f"skip {s}@{asof}: no publish time")
            continue
        when = per_symbol[s] if per_symbol is not None else published_at
        published = _shanghai(when) if when is not None else None
        used = (rec.get("params") or {}).get("optimizer")
        if optimizer is not None and used != OPTIMIZER_NAMES[optimizer]:
            print(f"skip {s}@{asof}: optimizer {used!r} is not {OPTIMIZER_NAMES[optimizer]!r}")
            continue
        if min(current, published or current) < seal_open(asof):
            print(f"skip {s}@{asof}: before close-ready {seal_open(asof).isoformat(timespec='minutes')}")
            continue
        dst = ROOT / asof / f"{s}.json"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dst)
        row = dict(asof=asof, symbol=s, sha256=hashlib.sha256(dst.read_bytes()).hexdigest(),
                   sealed_at=current.astimezone(UTC).isoformat(timespec="seconds"),
                   data_version=rec.get("data_version"), model_version=rec.get("model_version"), path=str(dst),
                   **price_hashes(rec), **_provenance(rec, artifact_commit, published))
        with LEDGER.open("a") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        out.append(row)
    return out


def _provenance(rec: dict, artifact_commit: str | None, published: datetime | None) -> dict:
    """入模价格指纹与来源。旧档没有 inputs 时相应字段为 None，不补算。"""
    inputs = rec.get("inputs") or {}
    return dict(input_close_sha256=inputs.get("close_sha256"), input_n_bars=inputs.get("n_bars"),
                code_version=inputs.get("code"), artifact_commit=artifact_commit,
                published_at=published.astimezone(UTC).isoformat(timespec="seconds") if published else None)


def published_matches(src: Path, syms: tuple[str, ...] = SYMS) -> pd.DataFrame:
    """src 下每个 <sym>_latest.json 对照已封存的同一 (asof, symbol)：
    same = 逐字节相同；sealed = False 表示这个 as-of 没有封存（不算不一致）。"""
    led = _ledger()
    sha = {(a, s): h for a, s, h in zip(led["asof"], led["symbol"], led["sha256"], strict=True)} if len(led) else {}
    rows = []
    for s in syms:
        p = Path(src) / f"{s}_latest.json"
        if not p.exists():
            rows.append(dict(symbol=s, asof=None, sealed=False, same=None))
            continue
        asof = json.loads(p.read_text())["asof"]
        want = sha.get((asof, s))
        rows.append(dict(symbol=s, asof=asof, sealed=want is not None,
                         same=None if want is None else hashlib.sha256(p.read_bytes()).hexdigest() == want))
    return pd.DataFrame(rows)


def verify() -> pd.DataFrame:
    led = _ledger()
    led["ok"] = [hashlib.sha256(Path(p).read_bytes()).hexdigest() == h if Path(p).exists() else False
                 for p, h in zip(led.path, led.sha256, strict=True)]
    return led


def check(max_stale_bdays: int = 5) -> dict:
    """Phase 4 硬化核验：(1) 每条 ledger 的文件存在且 sha256 一致；(2) ledger 内 (asof, symbol) 无重复；
    (3) 首次封存至今的工作日中缺封存的日期（节假日会被计入，需人工对照）与最近一次封存距今的工作日数（> max_stale_bdays 视为停更）；
    (4) 字段漂移：首条记录的顶层键在后续文件中缺失为硬失败，新增键只记录；(5) model_version 分段。返回 dict，ok=False 表示有硬性失败（哈希/重复/漂移）。"""
    led = verify()
    out: dict = dict(n=int(len(led)), bad_hash=led.loc[~led.ok, "path"].tolist() if len(led) else [])
    if len(led) == 0:
        return dict(ok=False, reason="empty ledger", **out)
    dup = led.duplicated(["asof", "symbol"], keep=False)
    out["duplicates"] = led.loc[dup, ["asof", "symbol"]].to_dict("records")
    asofs = sorted(set(led["asof"]))
    asof_set = set(asofs)
    expected_tdays = _trading_days_after(
        date.fromisoformat(asofs[0]), date.fromisoformat(asofs[-1])
    )
    out["missing_bdays"] = [day for day in expected_tdays if day not in asof_set]
    today = datetime.now(SHANGHAI).date()
    out["stale_bdays"] = len(_trading_days_after(date.fromisoformat(asofs[-1]), today))
    out["stale"] = out["stale_bdays"] > max_stale_bdays
    keys0, drift, added = None, [], []
    for _, r in led[led.ok].iterrows():
        k = set(json.loads(Path(r.path).read_text()).keys())
        if keys0 is None:
            keys0 = k
            continue
        if keys0 - k:
            drift.append(dict(path=r.path, missing=sorted(keys0 - k)))
        if k - keys0:
            added.append(dict(path=r.path, extra=sorted(k - keys0)))
    out["schema_drift"] = drift  # 首条记录有、后续缺失的顶层键：硬失败（复盘函数会读不到）
    out["schema_added"] = added  # 后续新增的顶层键：只记录（契约加字段是允许的）
    out["model_versions"] = (
        led.assign(model_version=led["model_version"].fillna("<null>"))
        .groupby("model_version")["asof"]
        .agg(["min", "max", "count"])
        .reset_index()
        .to_dict("records")
    )
    syms_seen = sorted(set(led["symbol"]))
    have = set(zip(led["asof"], led["symbol"], strict=True))
    first = led.groupby("symbol")["asof"].min().to_dict()
    out["missing_pairs"] = [dict(asof=a, symbol=s) for a in asofs for s in syms_seen if a >= first[s] and (a, s) not in have]
    pre = _pre_close_rows(led)
    ann = annotations()
    flagged = set(zip(ann.loc[ann["flag"] == PRE_CLOSE, "asof"], ann.loc[ann["flag"] == PRE_CLOSE, "symbol"], strict=True)) if len(ann) else set()
    out["pre_close"] = pre[["asof", "symbol"]].to_dict("records") if len(pre) else []
    out["pre_close_unannotated"] = [r for r in out["pre_close"] if (r["asof"], r["symbol"]) not in flagged]
    out["ok"] = not out["bad_hash"] and not out["duplicates"] and not drift and not out["pre_close_unannotated"]
    return out


def review(since: str = "2026-01-01", refresh: bool = False) -> pd.DataFrame:
    """v2 口径（research.eval.forward_events）：事件表去掉未知标签和被截断的段；报警端只算成熟报警，
    事件端只算有完整预警机会的事件。没有可评分样本时 status = pending（随访未完成），不出命中率。"""
    from ..data import cache
    from ..eval.calibration_lppls import _nanmean, _perm_pvalue
    from ..eval.forward_events import event_positions, null_scores, score
    from ..labels.run_top import build

    led = verify()
    led = eod_only(led[(led["asof"] >= since) & led["ok"]])
    rows = []
    for s, g in led.groupby("symbol"):
        ohlc = cache.load(s, auto_refresh=refresh)
        px = ohlc.set_index(pd.to_datetime(ohlc["date"]))["close"] if "date" in ohlc.columns else ohlc["close"]
        cal = px.index
        events, known_end = event_positions(build(s, cal, np.log(px.to_numpy(float)))["main__y"].to_numpy())
        gpos, alarms = _alarm_matrix(g, cal, len(cal) - 1, Q)
        rng = np.random.default_rng(0)
        for key, alarm in alarms.items():
            sc = score(alarm, gpos, events, known_end, H)
            can_perm = sc["n_first"] >= 3 and len(gpos) >= 8
            nul = null_scores(alarm, gpos, events, known_end, H, rng) if can_perm else np.empty((0, 2))
            rows.append(dict(symbol=s, indicator=key, scoring="v2", **sc,
                             first_hit_null=_nanmean(nul[:, 0]), first_hit_p=_perm_pvalue(nul[:, 0], sc["first_hit"]) if can_perm else float("nan"),
                             recall_null=_nanmean(nul[:, 1])))
    tab = pd.DataFrame(rows)
    out = ROOT / f"review_{datetime.now(UTC).date()}.csv"
    tab.to_csv(out, index=False)
    if len(tab) and (tab["status"] == "scored").any():
        print(tab.round(3).to_string(index=False))
    else:
        print("随访未完成：没有成熟的报警，也没有具备完整预警机会的事件")
    return tab


def review_v1(since: str = "2026-01-01") -> pd.DataFrame:
    """旧口径，只为对照保留：NaN 标签会被当成顶，连续的 1 被重复计数，复核期之前的顶进 A2 分母。新结果用 review()。"""
    from ..data import cache
    from ..eval.calibration_lppls import _nanmean, _null, _perm_pvalue
    from ..eval.original_standard import _alarm_metrics
    from ..labels.run_top import build

    led = verify()
    led = eod_only(led[(led["asof"] >= since) & led["ok"]])
    rows = []
    for s, g in led.groupby("symbol"):
        ohlc = cache.load(s, auto_refresh=False)
        px = ohlc.set_index(pd.to_datetime(ohlc["date"]))["close"] if "date" in ohlc.columns else ohlc["close"]
        logp = np.log(px.to_numpy(float))
        cal = px.index
        lab = build(s, cal, logp)
        tops = np.sort(np.flatnonzero(lab["main__y"].to_numpy()))
        mature_end = len(cal) - 1 - H
        recs = []
        for r in g.sort_values("asof").itertuples():
            j = json.loads(Path(r.path).read_text())
            ind = j.get("top", {}).get("indicators", {})
            pos = cal.get_indexer([pd.Timestamp(r.asof)])[0]
            if pos < 0 or pos > mature_end:
                continue
            recs.append((pos, {f"{st}__{sc}": (ind.get(sc, {}).get("confidence") or {}).get(st) for sc in SCALES for st in SETS}))
        if len(recs) < 3:
            continue
        gpos = np.array([p for p, _ in recs])
        rng = np.random.default_rng(0)
        for key in [f"{st}__{sc}" for sc in SCALES for st in SETS]:
            x = np.array([(d.get(key) or 0.0) for _, d in recs], float)
            alarm = x >= Q
            a1, a2 = _alarm_metrics(alarm, tops, gpos, H)
            can_perm = int(alarm.sum()) >= 3 and len(gpos) >= 8
            nul = _null(alarm, tops, gpos, H, rng) if can_perm else np.full((0, 2), np.nan)
            rows.append(dict(symbol=s, indicator=key, n_asof=len(gpos), n_alarm=int(alarm.sum()), n_tops=int(((tops >= gpos.min()) & (tops <= gpos.max() + H)).sum()),
                             A1=a1, A1_null=_nanmean(nul[:, 0]), A1_p=_perm_pvalue(nul[:, 0], a1) if can_perm else float("nan"),
                             A2=a2, A2_null=_nanmean(nul[:, 1])))
    tab = pd.DataFrame(rows)
    out = ROOT / f"review_v1_{datetime.now(UTC).date()}.csv"
    tab.to_csv(out, index=False)
    print(tab.round(3).to_string(index=False) if len(tab) else "成熟记录不足，暂无可复盘样本")
    return tab


def _alarm_matrix(led: pd.DataFrame, cal: pd.DatetimeIndex, mature_end: int, q: float) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """成熟记录（asof 位置 ≤ mature_end）的 as-of 位置与各 (set, scale) 的报警布尔序列；置信度缺失按 0。"""
    recs = []
    for r in led.sort_values("asof").itertuples():
        pos = cal.get_indexer([pd.Timestamp(r.asof)])[0]
        if pos < 0 or pos > mature_end:
            continue
        ind = json.loads(Path(r.path).read_text()).get("top", {}).get("indicators", {})
        recs.append((pos, {f"{st}__{sc}": float((ind.get(sc, {}).get("confidence") or {}).get(st) or 0.0) for sc in SCALES for st in SETS}))
    gpos = np.array([p for p, _ in recs], dtype=int)
    return gpos, {k: np.array([d[k] for _, d in recs]) >= q for k in [f"{st}__{sc}" for sc in SCALES for st in SETS]}


def precision(since: str = "2026-01-01", refresh: bool = False) -> pd.DataFrame:
    """Phase 4 四指标落盘（顶部侧 T-top / P-top；底部侧契约里 state_p/thrust_p 为 null，无可评指标）：
    对成熟记录（asof ≤ 最新日 − H）的首报（前 GAP 日无报警），用 research.eval.precision_baseline.episodes 的同一定义算
    提前量 lead、命中 hit（H 日内有合格顶）、miss_up、avoid、fwd120；顶标签用最新行情重算（run_top.build）。写 forward_log/precision_<date>.csv。"""
    from ..data import cache
    from ..eval.precision_baseline import episodes, event_segments
    from ..labels.run_top import build

    led = verify()
    led = eod_only(led[(led["asof"] >= since) & led["ok"]])
    rows = []
    for s, g in led.groupby("symbol"):
        ohlc = cache.load(s, auto_refresh=refresh)
        px = ohlc.set_index(pd.to_datetime(ohlc["date"]))["close"] if "date" in ohlc.columns else ohlc["close"]
        close = px.to_numpy(float)
        cal = px.index
        lab = build(s, cal, np.log(close))["main__y"]
        epos = np.array([cal.get_indexer([end])[0] + 1 for _, end in event_segments(lab)], dtype=int)
        epos = epos[(epos > 0) & (epos < len(cal))]
        gpos, alarms = _alarm_matrix(g, cal, len(cal) - 1 - H, Q)
        if len(gpos) == 0:
            continue
        for key, alarm in alarms.items():
            if alarm.sum() == 0:
                continue
            e = episodes(s, "top", close, cal, gpos, alarm, epos)
            rows.append(e.assign(indicator=key))
    tab = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=["symbol", "side", "date", "lead", "hit", "indicator"])
    out = ROOT / f"precision_{datetime.now(UTC).date()}.csv"
    tab.to_csv(out, index=False)
    print(tab.round(3).to_string(index=False) if len(tab) else "成熟记录中无首报，暂无精度样本")
    return tab


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["seal", "verify", "review", "review-v1", "check", "precision", "guard", "preclose", "annotate", "published"])
    ap.add_argument("--since", default="2026-01-01")
    ap.add_argument("--max-stale", type=int, default=5, help="最近一次封存距今工作日数上限，超过即判停更（exit 2）")
    ap.add_argument("--refresh", action="store_true", help="precision：本地无价格缓存时联网取数（CI 全新 runner 需要；默认只读缓存）")
    ap.add_argument("--asof", action="append", default=[])
    ap.add_argument("--now")
    ap.add_argument("--src", type=Path, help="seal / published：来源目录（默认 web/mock/data）")
    ap.add_argument("--artifact-commit", help="seal：来源文件在 stock-results 上的提交")
    ap.add_argument("--published-at", help="seal：发布时间（ISO 8601），或 {symbol: 时间} 的 JSON 文件路径")
    ap.add_argument("--optimizer", choices=sorted(OPTIMIZER_NAMES), help="seal：只封存用这个优化器算的文件")
    a = ap.parse_args()
    if a.cmd == "seal":
        when = a.published_at
        if when and Path(when).is_file():
            when = json.loads(Path(when).read_text())
        rows = seal(now=a.now, src=a.src, artifact_commit=a.artifact_commit, published_at=when,
                    optimizer=a.optimizer)
        print(f"sealed {len(rows)}: " + ", ".join(f"{r['symbol']}@{r['asof']}" for r in rows))
    elif a.cmd == "published":
        m = published_matches(a.src or SRC)
        print(m.to_string(index=False))
        if (m["same"] == False).any():  # noqa: E712 — same 为 None 表示未封存
            raise SystemExit(1)
    elif a.cmd == "preclose":
        is_open, message = session_open_now(a.now)
        print(message)
        if is_open:
            raise SystemExit(3)
    elif a.cmd == "annotate":
        rows = annotate_pre_close()
        print(f"annotated {len(rows)}: " + ", ".join(f"{r['symbol']}@{r['asof']}" for r in rows))
    elif a.cmd == "guard":
        valid, message = guard(a.asof, a.now)
        print(message)
        if not valid:
            raise SystemExit(3)
    elif a.cmd == "check":
        c = check(a.max_stale)
        print(json.dumps(c, ensure_ascii=False, indent=1))
        if not c["ok"]:
            raise SystemExit(1)
        if c["stale"]:
            raise SystemExit(2)
    elif a.cmd == "precision":
        precision(a.since, refresh=a.refresh)
    elif a.cmd == "verify":
        v = verify()
        print(v[["asof", "symbol", "ok"]].to_string(index=False) if len(v) else "ledger 为空")
    elif a.cmd == "review":
        review(a.since, refresh=a.refresh)
    elif a.cmd == "review-v1":
        review_v1(a.since)


if __name__ == "__main__":
    main()
