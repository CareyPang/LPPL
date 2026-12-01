"""ETF 期权持仓与隐含波动率：新浪期权行情的当日收盘读数，逐日累积保存。只作描述，不产生结论。

每个标的取最近两个到期月份的全部合约，列各行权价的认购 / 认沽持仓、平值隐含波动率和由它换算的到期前涨跌范围。
隐含波动率由平值认购、认沽的中间价反推（Black 模型，远期价取自两者的平价关系，贴现率取 RATE），不使用行情源自带的数值。
"""
from __future__ import annotations

import math
from datetime import date
from statistics import NormalDist

UNDERLYINGS = [
    {"code": "510050", "symbol": "sh510050", "name": "50ETF", "index": "sh000016"},
    {"code": "510300", "symbol": "sh510300", "name": "300ETF", "index": "sh000300"},
    {"code": "510500", "symbol": "sh510500", "name": "500ETF", "index": "sh000905"},
    {"code": "588000", "symbol": "sh588000", "name": "科创50ETF", "index": "sh000688"},
    {"code": "159915", "symbol": "sz159915", "name": "创业板ETF", "index": "sz399006"},
]
HEADERS = {"Referer": "https://stock.finance.sina.com.cn/", "User-Agent": "Mozilla/5.0"}
QUOTE_URL = "https://hq.sinajs.cn/list={names}"
API_URL = "https://stock.finance.sina.com.cn/futures/api/openapi.php/StockOptionService.{method}"
RATE = 0.015
KEEP = 250
MONTHS = 2
WALLS = 3
WALL_BAND = 0.15
_N = NormalDist()


def black_price(forward: float, strike: float, years: float, vol: float, call: bool) -> float:
    root = vol * math.sqrt(years)
    d1 = (math.log(forward / strike) + vol * vol / 2 * years) / root
    d2 = d1 - root
    sign = 1 if call else -1
    return math.exp(-RATE * years) * sign * (forward * _N.cdf(sign * d1) - strike * _N.cdf(sign * d2))


def implied_vol(price: float, forward: float, strike: float, years: float, call: bool) -> float | None:
    """二分法反推；价格低于内在价值或高于波动率 5 的理论价时返回 None。"""
    if not (price > 0 and forward > 0 and strike > 0 and years > 0):
        return None
    low, high = 1e-4, 5.0
    if not black_price(forward, strike, years, low, call) < price < black_price(forward, strike, years, high, call):
        return None
    for _ in range(60):
        mid = (low + high) / 2
        if black_price(forward, strike, years, mid, call) < price:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def parse_quotes(text: str) -> dict[str, list[str]]:
    out = {}
    for line in text.strip().splitlines():
        if '="' in line:
            out[line.split("=")[0].replace("var hq_str_", "").strip()] = line.split('"')[1].split(",")
    return out


def parse_contract(fields: list[str], call: bool) -> dict | None:
    """新浪 CON_OP_ 行情：1 买价 3 卖价 2 最新 5 持仓 7 行权价 32 行情时间 41 成交量。"""
    if len(fields) < 43:
        return None
    try:
        bid, last, ask = float(fields[1]), float(fields[2]), float(fields[3])
        row = {"call": call, "strike": float(fields[7]), "oi": float(fields[5]), "volume": float(fields[41]),
               "date": fields[32][:10]}
    except ValueError:
        return None
    row["price"] = (bid + ask) / 2 if bid > 0 and ask >= bid else last
    return row


def summarise(contracts: list[dict], spot: float, days: int) -> dict:
    """一个到期月份：各行权价持仓、现价 ±WALL_BAND 内持仓最多的行权价、平值隐含波动率与换算的涨跌范围。"""
    strikes = sorted({c["strike"] for c in contracts})
    table = {k: [0.0, 0.0] for k in strikes}
    for c in contracts:
        table[c["strike"]][0 if c["call"] else 1] += c["oi"]

    def walls(side: int) -> list[dict]:
        near = [(k, v[side]) for k, v in table.items() if abs(k / spot - 1) <= WALL_BAND and v[side] > 0]
        return [{"strike": k, "oi": oi} for k, oi in sorted(near, key=lambda x: (-x[1], x[0]))[:WALLS]]

    years = days / 365
    price = {(c["strike"], c["call"]): c["price"] for c in contracts}
    both = [k for k in strikes if price.get((k, True), 0) > 0 and price.get((k, False), 0) > 0]
    atm = min(both, key=lambda k: (abs(k - spot), k)) if both else None
    atm_iv = None
    if atm is not None:
        # 认购、认沽平价关系给出的远期价，已含分红与融券成本；按它反推时两边的隐含波动率相同
        forward = atm + math.exp(RATE * years) * (price[atm, True] - price[atm, False])
        atm_iv = implied_vol(price[atm, True], forward, atm, years, True)
    call_oi, put_oi = sum(v[0] for v in table.values()), sum(v[1] for v in table.values())
    return {
        "days": days, "call_oi": call_oi, "put_oi": put_oi, "put_call_oi": put_oi / call_oi if call_oi else None,
        "call_volume": sum(c["volume"] for c in contracts if c["call"]),
        "put_volume": sum(c["volume"] for c in contracts if not c["call"]),
        "atm_strike": atm, "atm_iv": atm_iv, "range_pct": atm_iv * math.sqrt(years) if atm_iv is not None else None,
        "call_walls": walls(0), "put_walls": walls(1),
        "strikes": [[k, table[k][0], table[k][1]] for k in strikes if abs(k / spot - 1) <= WALL_BAND],
    }


def fetch_underlying(item: dict, asof: str, get) -> dict:
    """get(url, params=None) -> requests.Response。行情日不是 asof 的合约不收。"""
    def quotes(names: str) -> dict[str, list[str]]:
        response = get(QUOTE_URL.format(names=names))
        response.encoding = "gbk"
        return parse_quotes(response.text)

    spot_fields = quotes(item["symbol"]).get(item["symbol"]) or []
    if len(spot_fields) < 31 or spot_fields[30] != asof:
        raise ValueError(f"{item['code']} 现价行情日不是 {asof}")
    spot = float(spot_fields[3])
    data = get(API_URL.format(method="getStockName"), params={"exchange": "null", "cate": item["name"]}).json()
    months = [m.replace("-", "") for m in data["result"]["data"]["contractMonth"][1:]]
    expiries = []
    for month in months:
        if len(expiries) == MONTHS:
            break
        label = f"{month[:4]}-{month[4:]}"
        remain = get(API_URL.format(method="getRemainderDay"), params={"date": label}).json()["result"]["data"]
        if not str(remain.get("expireDay", "")).startswith(label):
            continue
        days = (date.fromisoformat(remain["expireDay"]) - date.fromisoformat(asof)).days
        contracts = []
        for prefix, call in (("OP_UP_", True), ("OP_DOWN_", False)):
            name = f"{prefix}{item['code']}{month[2:]}"
            codes = [c for c in quotes(name).get(name, []) if c.startswith("CON_OP_")]
            rows = quotes(",".join(codes)) if codes else {}
            contracts += [r for r in (parse_contract(rows.get(c, []), call) for c in codes) if r and r["date"] == asof]
        if not contracts or days <= 0:
            continue
        expiries.append({"month": label, "expire_day": remain["expireDay"],
                         **summarise(contracts, spot, days)})
    if not expiries:
        raise ValueError(f"{item['code']} 没有行情日为 {asof} 的期权合约")
    return {**{k: item[k] for k in ("code", "name", "index")}, "spot": spot, "expiries": expiries}


def update(asof: str, previous: dict | None, get, universe: list[dict] | None = None) -> dict:
    """取到的标的写入当日读数并在各自的历史里追加一行；没取到的标的沿用已发布内容，不记为零。"""
    universe = universe if universe is not None else UNDERLYINGS
    old = {u["code"]: u for u in (previous or {}).get("underlyings") or []}
    out, errors = [], []
    for item in universe:
        kept = old.get(item["code"])
        try:
            fresh = fetch_underlying(item, asof, get)
        except Exception as exc:
            errors.append(f"{item['code']}: {type(exc).__name__}: {exc}")
            if kept:
                out.append(kept)
            continue
        near = fresh["expiries"][0]
        history = {r[0]: r for r in (kept or {}).get("history") or []}
        history[asof] = [asof, near["atm_iv"], near["put_call_oi"]]
        out.append({**fresh, "asof": asof, "history": [history[d] for d in sorted(history)[-KEEP:]]})
    days = [u["asof"] for u in out]
    return {"schema": "nt_options_v1", "asof": max(days) if days else None, "rate": RATE, "wall_band": WALL_BAND,
            "error": "; ".join(errors) if errors else None, "underlyings": out}
