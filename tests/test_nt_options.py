import math

import pytest

from research.data import nt_options

ASOF = "2026-12-01"


def _contract(strike, oi, call, bid, ask, day=ASOF, volume=10):
    fields = ["0"] * 51
    fields[1], fields[2], fields[3] = str(bid), str((bid + ask) / 2), str(ask)
    fields[5], fields[7], fields[32], fields[41] = str(oi), str(strike), f"{day} 15:00:00", str(volume)
    return fields


class _Response:
    def __init__(self, text="", data=None):
        self.text, self._data, self.encoding = text, data, None

    def json(self):
        return self._data


def _fake_get(chains, spot_day=ASOF, spot=4.0):
    """chains: {月份 YYMM: [(行权价, 认购持仓, 认沽持仓, 认购价, 认沽价, 行情日)]}"""
    expire = {"2612": "2026-12-23", "2701": "2027-01-27", "2703": "2027-03-24"}

    def line(name, fields):
        return f'var hq_str_{name}="{",".join(fields)}";'

    def get(url, params=None):
        if "getStockName" in url:
            return _Response(data={"result": {"data": {"contractMonth": ["2026-12", "2026-12", "2027-01", "2027-03"]}}})
        if "getRemainderDay" in url:
            return _Response(data={"result": {"data": {"expireDay": expire[params["date"][2:].replace("-", "")]}}})
        names = url.split("list=")[1].split(",")
        out = []
        for name in names:
            if name.startswith("sh") or name.startswith("sz"):
                fields = ["x"] * 33
                fields[3], fields[30] = str(spot), spot_day
                out.append(line(name, fields))
            elif name.startswith(("OP_UP_", "OP_DOWN_")):
                side, month = ("C" if "UP" in name else "P"), name[-4:]
                out.append(line(name, [f"CON_OP_{side}{month}{i}" for i in range(len(chains.get(month, [])))]))
            else:
                side, month, i = name[7], name[8:12], int(name[12:])
                k, call_oi, put_oi, call_px, put_px, day = chains[month][i]
                px = call_px if side == "C" else put_px
                out.append(line(name, _contract(k, call_oi if side == "C" else put_oi, side == "C", px - 0.001, px + 0.001, day)))
        return _Response(text="\n".join(out))

    return get


ITEM = [{"code": "510300", "symbol": "sh510300", "name": "300ETF", "index": "sh000300"}]


def test_implied_vol_recovers_the_volatility_used_to_price():
    for call in (True, False):
        price = nt_options.black_price(4.1, 4.2, 0.1, 0.25, call)
        assert nt_options.implied_vol(price, 4.1, 4.2, 0.1, call) == pytest.approx(0.25, abs=1e-6)
    assert nt_options.implied_vol(0.0001, 4.1, 3.0, 0.1, True) is None
    assert nt_options.implied_vol(0, 4.1, 4.2, 0.1, True) is None


def test_summarise_walls_stay_near_spot_and_iv_uses_parity_forward():
    years, vol, forward = 22 / 365, 0.2, 3.98
    contracts = []
    for strike, call_oi, put_oi in [(3.9, 100, 900), (4.0, 500, 400), (4.1, 800, 50), (6.0, 99999, 0)]:
        for call, oi in ((True, call_oi), (False, put_oi)):
            contracts.append({"call": call, "strike": strike, "oi": oi, "volume": 1,
                              "price": nt_options.black_price(forward, strike, years, vol, call)})
    out = nt_options.summarise(contracts, 4.0, 22)
    assert [w["strike"] for w in out["call_walls"]] == [4.1, 4.0, 3.9]
    assert [w["strike"] for w in out["put_walls"]] == [3.9, 4.0, 4.1]
    assert [row[0] for row in out["strikes"]] == [3.9, 4.0, 4.1]
    assert out["call_oi"] == 99999 + 1400 and out["put_call_oi"] == pytest.approx(1350 / 101399)
    assert out["atm_strike"] == 4.0
    assert out["atm_iv"] == pytest.approx(vol, abs=1e-4)
    assert out["range_pct"] == pytest.approx(vol * math.sqrt(years), abs=1e-4)


def test_update_keeps_two_months_and_appends_history():
    chains = {"2612": [(3.9, 10, 90, 0.14, 0.03, ASOF), (4.0, 50, 40, 0.07, 0.06, ASOF)],
              "2701": [(4.0, 5, 4, 0.11, 0.10, ASOF)]}
    previous = {"underlyings": [{"code": "510300", "asof": "2026-11-30", "history": [["2026-11-30", 0.2, 1.0]]}]}
    out = nt_options.update(ASOF, previous, _fake_get(chains), ITEM)
    assert out["asof"] == ASOF and out["error"] is None
    under = out["underlyings"][0]
    assert [e["month"] for e in under["expiries"]] == ["2026-12", "2027-01"]
    assert [e["days"] for e in under["expiries"]] == [22, 57]
    assert [row[0] for row in under["history"]] == ["2026-11-30", ASOF]
    assert under["history"][-1][1] == under["expiries"][0]["atm_iv"] and under["history"][-1][1] > 0


def test_stale_quotes_are_not_recorded_and_previous_reading_is_kept():
    chains = {"2612": [(4.0, 50, 40, 0.07, 0.06, "2026-11-30")], "2701": []}
    previous = {"underlyings": [{"code": "510300", "asof": "2026-11-30", "expiries": [], "history": []}]}
    out = nt_options.update(ASOF, previous, _fake_get(chains), ITEM)
    assert out["underlyings"] == previous["underlyings"]
    assert out["asof"] == "2026-11-30" and "510300" in out["error"]
    out = nt_options.update(ASOF, None, _fake_get({"2612": [(4.0, 50, 40, 0.07, 0.06, ASOF)]}, spot_day="2026-11-30"), ITEM)
    assert out["underlyings"] == [] and out["asof"] is None and "现价行情日" in out["error"]


def test_month_expiring_today_does_not_use_up_a_slot():
    day = "2026-12-23"
    chains = {"2612": [(4.0, 50, 40, 0.07, 0.06, day)], "2701": [(4.0, 5, 4, 0.11, 0.10, day)],
              "2703": [(4.0, 3, 2, 0.15, 0.14, day)]}
    out = nt_options.update(day, None, _fake_get(chains, spot_day=day), ITEM)
    assert [e["month"] for e in out["underlyings"][0]["expiries"]] == ["2027-01", "2027-03"]
