"""Point-in-time A-share observation adapter. Prices, amounts in CNY; sizes in shares.
No execution, no credentials, no filesystem side effects. Naive Chinese clocks
are interpreted as UTC+8. Receipt time and vendor time are both retained.
"""

import concurrent.futures as cf
import hashlib
import json
import math
import re
import threading
import time
from datetime import datetime, timedelta, timezone

import requests

TZ = timezone(timedelta(hours=8))
SINA = "https://hq.sinajs.cn/list="
QQ = "https://qt.gtimg.cn/q="
K5 = (
    "https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20kline=/CN_MarketDataService.getKLineData"
    "?symbol={}&scale=5&ma=no&datalen=48"
)
LABELS = tuple(f"{v // 60:02}:{v % 60:02}" for v in (*range(575, 691, 5), *range(785, 901, 5)))
PROXY = {"09:30": "09:35", "09:45": "09:50", "14:50": "14:55"}
N = {"09:40": 2, "14:45": 45}
FIELDS = (
    "prev open quote_open st up down stamp ask1 bid1 ask1_qty bid1_qty proxy low1 "
    "low2 c1 c2 vw1 vw2 amt2 px hi lo vw amt"
).split()
local = threading.local()


def _now():
    return datetime.now(TZ)


def _ts(when):
    return when.isoformat(timespec="milliseconds")


def _time(date, hm):
    return datetime.fromisoformat(date + "T" + hm + ":00+08:00")


def _codes(codes):
    if isinstance(codes, str):
        codes = [codes]
    ids = list(dict.fromkeys(codes))
    if any(not isinstance(c, str) or not re.fullmatch(r"(00|30|60|68)\d{4}", c) for c in ids):
        raise ValueError("沪深代码必须为六位字符串")
    return ids


def _symbol(c):
    return ("sh" if c[0] == "6" else "sz") + c


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def _new(code):
    return dict.fromkeys(FIELDS) | dict(code=code, fresh=False, am_ok=False, pm_ok=False)


def _blank(stage, ids, date, now):
    if stage not in (*N, *PROXY):
        raise ValueError("unknown observation stage")
    date = date or now.date().isoformat()
    _time(date, stage)
    return dict(
        stage=stage,
        date=date,
        started=_ts(now),
        received=_ts(now),
        errors=[],
        coverage=dict(total=len(ids), valid=0),
        rows={c: _new(c) for c in ids},
        market5=None,
    )


def _request(url):
    if not hasattr(local, "s"):
        local.s = requests.Session()
        local.s.headers.update(
            {
                "User-Agent": "Mozilla/5.0",
                "Cache-Control": "no-cache",
                "Referer": "https://finance.sina.com.cn/",
            }
        )
    r = local.s.get(url, timeout=(2.0, 3.0))
    r.raise_for_status()
    return r.content, _now()


def _pos(v):
    x = float(v)
    if not math.isfinite(x) or x <= 0:
        raise ValueError("nonpositive price or volume")
    return x


def _decode_quote(raw, provider, ts, date, codes):
    """The Sina bid/ask volume fields are in exact shares. Tencent rounds to lots,
    so only its reference, open and quoted limits are used, never its L1 sizes."""
    result = {}
    for line in raw.decode("gbk", "replace").splitlines():
        name, sep, q = line.partition('="')
        code = name[-6:]
        if not sep or code not in codes or not name.endswith(_symbol(code)):
            continue
        s = q.rstrip('";\r').split("," if provider == "sina" else "~")
        try:
            if provider == "sina":
                stamp = datetime.fromisoformat(s[30] + "T" + s[31] + "+08:00")
                title, prev, op = s[0], _pos(s[2]), float(s[1])
            else:
                if code != s[2]:
                    continue
                stamp = datetime.strptime(s[30], "%Y%m%d%H%M%S").replace(tzinfo=TZ)
                title, prev, op = s[1], _pos(s[4]), float(s[5])
            if (
                not title.strip()
                or not math.isfinite(op)
                or stamp.date().isoformat() != date
                or stamp > ts
            ):
                continue
            x = dict(
                stamp=_ts(stamp),
                quote_received=_ts(ts),
                prev=prev,
                quote_open=op if op > 0 else None,
                st="ST" in title.upper(),
                name=title.strip(),
                source=provider,
                line_sha256=_sha(line.encode("utf8")),
            )
            if provider == "qq":
                x.update(up=_pos(s[47]), down=_pos(s[48]))
            else:
                x["suspended"] = s[32] == "03" and op == 0 and float(s[8]) == 0 and float(s[9]) == 0
                for side, j in [("ask1", 20), ("bid1", 10)]:
                    qty = int(s[j])
                    px = float(s[j + 1])
                    if math.isfinite(px) and px > 0 and qty > 0:
                        x[side] = px
                        x[side + "_qty"] = qty
            result[code] = x
        except (ValueError, IndexError, TypeError, OverflowError):
            continue
    return result


def _get_quotes(codes, provider, date):
    base = SINA if provider == "sina" else QQ
    raw, ts = _request(base + ",".join(map(_symbol, codes)))
    return _decode_quote(raw, provider, ts, date, set(codes))


def _quotes(ids, date, errors, dual=True):
    store = dict(sina={}, qq={})
    with cf.ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {
            pool.submit(_get_quotes, ids[i : i + 160], source, date): source
            for i in range(0, len(ids), 160)
            for source in (["sina", "qq"] if dual else ["sina"])
        }
        for job, kind in jobs.items():
            try:
                store[kind].update(job.result())
            except Exception as exc:
                errors.append(kind + " 行情 " + type(exc).__name__)
    return store


def _metadata(dest, book, stage, date):
    """At close-of-bar observations expose only pre-session quote attributes.
    At order checkpoints require timely L1 and corroborated reference/limit data.
    Quarantined stale snapshots can never populate bid1 or ask1."""
    a, b = book["sina"].get(dest["code"]), book["qq"].get(dest["code"])
    if not a and not b:
        return "无同日报价"
    q = a or b
    for field in (
        "prev",
        "quote_open",
        "name",
        "st",
        "stamp",
        "source",
        "line_sha256",
        "quote_received",
    ):
        dest[field] = q[field]
    if a and a.get("suspended"):
        dest["suspended"] = True
        return "当日零开盘及成交且停牌标志03"
    if a and b:
        dest.update(qq_stamp=b["stamp"], qq_sha256=b["line_sha256"])
        if (
            abs(a["prev"] - b["prev"]) > 0.001
            or a["st"] != b["st"]
            or (
                a["quote_open"]
                and b["quote_open"]
                and abs(a["quote_open"] - b["quote_open"]) > 0.010001
            )
        ):
            dest.update(prev=None, quote_open=None, st=None)
            return "双源前收、开盘或风险标记不符"
    if b and b["up"] > q["prev"] > b["down"] > 0:
        dest.update(up=b["up"], down=b["down"], limit_source="qq")
    elif stage in N:
        # Same rounding as Stage 6, only for peer diagnostic fields.
        rate = 20 if dest["code"].startswith(("30", "68")) else 10
        dest.update(
            up=math.floor(q["prev"] * (100 + rate) + 0.500001) / 100,
            down=math.floor(q["prev"] * (100 - rate) + 0.500001) / 100,
            limit_source="stage6",
        )
    if stage in N:
        return None
    dest["open"] = q["quote_open"]
    if not a:
        return "缺逐股数量的卖一买一报价"
    stamp = datetime.fromisoformat(a["stamp"])
    rx = datetime.fromisoformat(a["quote_received"])
    start = _time(date, stage)
    dest["latency_seconds"] = (rx - stamp).total_seconds()
    if not start <= stamp <= rx <= start + timedelta(seconds=15):
        return "盘口未落在目标时点后15秒内"
    for key in ("ask1", "bid1", "ask1_qty", "bid1_qty"):
        dest[key] = a.get(key)
    if not dest["up"] or not dest["down"] or not dest["open"]:
        return "缺涨跌停价或日开盘"
    bid, ask = dest["bid1"], dest["ask1"]
    if (
        not bid
        and not ask
        or (bid and ask and bid > ask)
        or any(not dest["down"] - 0.0001 <= x <= dest["up"] + 0.0001 for x in (bid, ask) if x)
    ):
        return "买卖盘不完整或越界"
    dest["fresh"] = True
    if stage == "09:30":
        dest.update(proxy=dest["open"], proxy_source="daily_open", proxy_at=dest["quote_received"])
    return None


def session(date=None):
    """Confirm a same-day session from timestamped index evidence. Unknown is not closed."""
    now = _now()
    date = date or now.date().isoformat()
    indices = ("sh000001", "sz399001", "sh000300")
    out = dict(date=date, active=None, observed={}, errors=[], received=_ts(now))
    if date != now.date().isoformat():
        out["errors"].append("该接口只确认当日")
        return out
    try:
        raw, ts = _request(SINA + ",".join(indices))
        out.update(received=_ts(ts), sha256=_sha(raw))
        for line in raw.decode("gbk", "replace").splitlines():
            key, _, q = line.partition('="')
            idx = key[-8:]
            if idx not in indices:
                continue
            try:
                parts = q.rstrip('";\r').split(",")
                stamp = datetime.fromisoformat(parts[30] + "T" + parts[31] + "+08:00")
                if (
                    _time(date, "09:25") <= stamp <= ts
                    and stamp.date() == now.date()
                    and _pos(parts[1])
                    and _pos(parts[8])
                ):
                    out["observed"][idx] = _ts(stamp)
            except (ValueError, IndexError):
                continue
        if len(out["observed"]) >= 2:
            out["active"] = True
        else:
            out["errors"].append("开市证据不足")
    except Exception as exc:
        out["errors"].append("指数行情 " + type(exc).__name__)
    return out


class NoTradeInterval(ValueError):
    pass


def _bar_data(raw, date, stage, ts, check=False):
    """Select end-labelled bars. Execution exposes the next bar's OPEN only,
    even if the source includes partial/future OHLCV. Quotes never enter this function."""
    data = raw.decode("utf8")
    arr = json.loads(data[data.index("[") : data.rindex("]") + 1])
    label = PROXY.get(stage)
    requested = [label] if label else LABELS[: N[stage]]
    wanted = {date + " " + hm + ":00": hm for hm in requested}
    if ts.date().isoformat() != date or ts < _time(date, label if check else stage):
        raise ValueError("bar not yet observable")
    selected = {}
    for record in arr:
        hm = wanted.get(record.get("day"))
        if hm:
            if hm in selected:
                raise ValueError("duplicate bar")
            selected[hm] = record
    if len(selected) != len(wanted):
        raise KeyError("missing bar")
    if label:
        op = _pos(selected[label]["open"])
        return dict(
            proxy=op,
            proxy_at=_ts(ts),
            proxy_label=label,
            proxy_source="sina5_open",
            proxy_completed=ts >= _time(date, label),
            proxy_check=check,
        )
    rows = []
    for hm in requested:
        r = selected[hm]
        if float(r["volume"]) == 0 and float(r["amount"]) == 0:
            raise NoTradeInterval()
        op, hi, lo, cl, v, a = (
            _pos(r[x]) for x in ("open", "high", "low", "close", "volume", "amount")
        )
        if not (lo <= cl <= hi and lo <= op <= hi and lo - 0.01 <= a / v <= hi + 0.01):
            raise ValueError("invalid bar bounds or units")
        rows.append([op, hi, lo, cl, v, a])
    amount = sum(x[5] for x in rows)
    shares = sum(x[4] for x in rows)
    result = dict(
        bar_received=_ts(ts),
        bars=len(rows),
        open=rows[0][0],
        bar_sha256=_sha(json.dumps(rows, separators=(",", ":")).encode()),
    )
    if stage == "09:40":
        a, b = rows
        result.update(
            low1=a[2],
            low2=b[2],
            c1=a[3],
            c2=b[3],
            vw1=a[5] / a[4],
            vw2=amount / shares,
            amt1=a[5],
            amt2=amount,
            vol1=a[4],
            vol2=shares,
            am_bars=rows,
        )
    else:
        result.update(
            px=rows[-1][3],
            hi=max(x[1] for x in rows),
            lo=min(x[2] for x in rows),
            vw=amount / shares,
            amt=amount,
            vol=shares,
        )
    return result


def _fetch_bar(code, date, stage, check, deadline):
    if _now() >= deadline:
        raise TimeoutError()
    raw, ts = _request(K5.format(_symbol(code)))
    if ts > deadline:
        raise TimeoutError()
    return _bar_data(raw, date, stage, ts, check)


def _run_bars(ids, date, stage, deadline, errors, check=False, bulk=False, zero=None):
    """Bounded fan-out. Stop on rate/refusal errors or budget exhaustion.
    Slow symbols cannot push the next execution past the checkpoint."""
    done = {}
    failure = {}
    counts = {}
    stop = False
    workers = 4
    pace = 0.040 if bulk else 0.085
    # Fetch first symbol immediately. Reuse one HTTPS session per worker.
    pending = {}
    rest = iter(ids)
    ended = False
    last = 0.0
    with cf.ThreadPoolExecutor(max_workers=workers) as pool:
        while (not ended or pending) and not stop:
            if _now() + timedelta(seconds=6) > deadline:
                break
            if not ended and len(pending) < workers:
                try:
                    code = next(rest)
                    if wait := max(0.0, pace - (time.monotonic() - last)):
                        time.sleep(wait)
                    last = time.monotonic()
                    pending[pool.submit(_fetch_bar, code, date, stage, check, deadline)] = code
                except StopIteration:
                    ended = True
            if not pending:
                continue
            ready, _ = cf.wait(
                pending,
                timeout=None if ended or len(pending) == workers else 0,
                return_when=cf.FIRST_COMPLETED,
            )
            for job in ready:
                code = pending.pop(job)
                try:
                    done[code] = job.result()
                except Exception as exc:
                    if isinstance(exc, NoTradeInterval) and zero is not None:
                        zero.append(code)
                        continue
                    cause = type(exc).__name__
                    response = getattr(exc, "response", None)
                    if response is not None:
                        cause += "_" + str(response.status_code)
                        if response.status_code in (401, 403, 429):
                            stop = True
                    failure[code] = cause
                    counts[cause] = counts.get(cause, 0) + 1
                    if len(failure) >= 6 and len(failure) > len(done):
                        stop = True
    if failure:
        errors.append("五分钟数据 " + str(counts) + " " + ",".join(list(failure)[:10]))
    remaining = len(ids) - len(done) - len(failure) - len(zero or ())
    if remaining > 0:
        errors.append("按时限或服务响应中断，未完成 " + str(remaining) + " 只")
    return done


def _observe(stage, codes, date, check=False):
    now = _now()
    ids = _codes(codes)
    out = _blank(stage, ids, date, now)
    date = out["date"]
    errors = out["errors"]
    rows = out["rows"]
    cutoff = _time(date, PROXY[stage] if check else stage)
    if check:
        # A later price audit is always labelled separately and cannot retrieve L1.
        deadline = _time(date, "23:59")
    elif stage in N:
        deadline = cutoff + timedelta(minutes=4, seconds=30)
    else:
        deadline = cutoff + timedelta(seconds=15)
    if not (cutoff <= now < deadline):
        errors.append("不在采样窗口内，禁止倒填")
        return out
    if not ids:
        return out
    if not check:
        quotes = _quotes(ids, date, errors)
        for code, item in rows.items():
            issue = _metadata(item, quotes, stage, date)
            if issue:
                errors.append(code + " " + issue)
    if check or stage != "09:30":
        # For simultaneous narrow L1 checks, the receipt clock for the opening
        # proxy may lag the L1 query. Only its time-invariant open is projected.
        limit = deadline + timedelta(seconds=10) if not check and stage in PROXY else deadline
        active = [k for k in ids if not rows[k].get("suspended")]
        data = _run_bars(active, date, stage, limit, errors, check)
        for code, value in data.items():
            item = rows[code]
            item.update(value)
            if stage in N and item["prev"] and item["quote_open"] and item["down"] and item["up"]:
                if abs(item["open"] - item["quote_open"]) > 0.010001:
                    errors.append(code + " 开盘价交叉核验失败")
                    item.update(
                        {
                            k: None
                            for k in (
                                "open",
                                "low1",
                                "low2",
                                "c1",
                                "c2",
                                "vw1",
                                "vw2",
                                "amt2",
                                "px",
                                "lo",
                                "hi",
                                "vw",
                                "amt",
                            )
                        }
                    )
                else:
                    item["am_ok" if stage == "09:40" else "pm_ok"] = True
    if stage in N:
        key = "am_ok" if stage == "09:40" else "pm_ok"
        out["coverage"]["valid"] = sum(x[key] for x in rows.values())
    else:
        out["coverage"].update(
            valid=sum(x["proxy"] is not None for x in rows.values()),
            l1=sum(x["fresh"] for x in rows.values()),
        )
    out["received"] = _ts(_now())
    return out


def sample(stage, codes, date=None, universe=None):
    out = _observe(stage, codes, date)
    if stage == "09:40" and universe is not None:
        info = market(universe, out["date"])
        out.update(market5=info["market5"], market_evidence=info, received=info["received"])
    return out


def proxy_check(stage, codes, date=None):
    """After the end label, return the open of the 09:45–09:50 or 14:50–14:55
    execution bar. Never reads a live quote and never rewrites the first observation."""
    if stage not in PROXY:
        raise ValueError("proxy check requires an execution stage")
    return _observe(stage, codes, date, True)


def market(universe, date=None):
    """Only call for a genuine V1 check. Never substitutes an index or a
    later last-price snapshot. Publish a mean only for a completed universe.
    The supplied universe is the full active feed list, including date-specific
    risk and reference checks. Retain both benchmark closes for independent audit."""
    now = _now()
    ids = _codes(universe)
    date = date or now.date().isoformat()
    deadline = _time(date, "09:40") + timedelta(minutes=4, seconds=30)
    coverage = dict(total=len(ids), valid=0)
    errors = []
    out = dict(
        date=date,
        stage="09:40",
        started=_ts(now),
        received=_ts(now),
        market5=None,
        coverage=coverage,
        errors=errors,
        observations={},
    )
    if not ids or not _time(date, "09:40") <= now < deadline:
        errors.append("无截面或非当日09:40采集窗口")
        return out
    # Do not allow accidental peer-only calls to masquerade as whole-market data.
    if len(ids) < 4000:
        errors.append("未提供完整沪深截面")
        return out
    q = _quotes(ids, date, errors, False)["sina"]
    missing = sorted(set(ids) - q.keys())
    out["suspended"] = {k: x["stamp"] for k, x in q.items() if x["suspended"]}
    eligible = [
        k for k in ids if k in q and not q[k]["st"] and not q[k]["suspended"] and q[k]["prev"] > 0
    ]
    coverage.update(quote_count=len(q), eligible=len(eligible), missing_quotes=len(missing))
    out["excluded_st"] = [k for k, x in q.items() if x["st"]]
    if missing:
        out.update(missing_quotes=missing, received=_ts(_now()))
        errors.append("当日证券状态缺失，无法确认完整截面")
        return out
    zero = []
    records = _run_bars(eligible, date, "09:40", deadline, errors, bulk=True, zero=zero)
    out["zero_intervals"] = sorted(zero)
    eligible = set(eligible) - set(zero)
    obs = {k: [v["c1"], v["c2"], v["bar_received"]] for k, v in sorted(records.items())}
    coverage["valid"] = len(obs)
    out.update(observations=obs, received=_ts(_now()))
    if len(obs) == len(eligible) and obs and _now() <= deadline:
        out["market5"] = math.fsum(v[1] / v[0] - 1 for v in obs.values()) / len(obs)
    else:
        out["missing_bars"] = sorted(set(eligible) - obs.keys())
        errors.append("09:35、09:40全市场双时点缺失，未代入均值")
    return out
