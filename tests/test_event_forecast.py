from datetime import datetime

import pandas as pd
import pytest

from research.data import event_forecast as ef
from research.data.leader_capture import CN


def _at(text):
    return datetime.fromisoformat(text).replace(tzinfo=CN)


def _item(i, when, title, codes, content=""):
    return {
        "id": i, "ctime": int(_at(when).timestamp()), "title": title, "content": content,
        "stock_list": [{"StockID": c, "name": "股" + c[-2:]} for c in codes],
    }  # fmt: skip


ITEMS = [
    _item(1, "2026-12-22T14:59:00", "旧消息：收到订单", ["sz000001"]),
    _item(2, "2026-12-22T18:33:00", "甲公司：收到 24 亿元订单", ["sz000002"]),
    _item(3, "2026-12-23T08:10:00", "机器人概念活跃", ["sz000002", "sz000003", "sh600004", "hk00700", "sz300005"]),
    _item(4, "2026-12-23T09:14:00", "乙公司：拟回购", ["sz000006"]),
    _item(5, "2026-12-23T09:15:00", "开盘后的消息：签署合同", ["sz000007"]),
    _item(6, "2026-12-23T10:30:00", "丙公司：获批", ["sz000008"]),
    _item(7, "2026-12-23T11:40:00", "午间公告：中标", ["sz000009", "sz000010"]),
    _item(8, "2026-12-23T14:00:00", "下午消息：涨价", ["sz000011"]),
    _item(9, "2026-12-23T21:00:00", "晚间公告：重组", ["sz000012"]),
    _item(10, "2026-12-23T22:00:00", "22 点以后：订单", ["sz000013"]),
    _item(11, "2026-12-23T10:31:00", "没有点名股票", []),
]


def _scores(day, codes):
    return pd.DataFrame(
        {
            "date": day,
            "name": ["名" + c[-2:] for c in codes],
            "score": [0.5 - 0.01 * i for i in range(len(codes))],
            "rank": range(1, len(codes) + 1),
            "style": "其他",
        },
        index=pd.Index(codes, name="code"),
    )


def _quote(pct=1.0, limited=False, touched=False, open_pct=0.5):
    return {"pct": pct, "limited": limited, "touched": touched, "open_pct": open_pct}


def test_plan_windows_never_reach_past_the_freeze_time():
    assert ef.plan(_at("2026-12-26T08:30:00")) is None  # 周六
    assert ef.plan(_at("2026-12-23T02:26:00")) is None  # 凌晨延迟触发不应过早冻结盘前
    assert ef.plan(_at("2026-12-23T07:44:00")) is None
    assert ef.plan(_at("2026-12-23T07:45:00"))["session"] == "pre"
    assert ef.plan(_at("2026-12-23T09:15:00")) is None
    assert ef.plan(_at("2026-12-23T13:00:00")) is None
    assert ef.plan(_at("2026-12-23T15:10:00")) is None
    pre = ef.plan(_at("2026-12-21T08:40:00"))  # 周一：窗口从上周五收盘开始
    assert (pre["session"], pre["date"], pre["score_date"]) == ("pre", "2026-12-21", "2026-12-18")
    assert pre["since"] == _at("2026-12-18T15:00:00") and pre["until"] == _at("2026-12-21T08:40:00")
    noon = ef.plan(_at("2026-12-23T11:36:00"))
    assert (noon["session"], noon["date"], noon["score_date"]) == ("noon", "2026-12-23", "2026-12-22")
    assert noon["since"] == _at("2026-12-23T09:15:00") and noon["until"] == _at("2026-12-23T11:36:00")
    close = ef.plan(_at("2026-12-25T20:30:00"))  # 周五收盘后：预测下周一，用周五收盘的分数
    assert (close["session"], close["date"], close["score_date"]) == ("close", "2026-12-28", "2026-12-25")
    assert close["since"] == _at("2026-12-25T13:00:00") and close["until"] == _at("2026-12-25T20:30:00")
    assert ef.plan(_at("2026-12-23T23:30:00"))["until"] == _at("2026-12-23T22:00:00")
    for when in (pre, noon, close):  # 消息窗口结束于冻结时刻，且早于预测的那段行情
        assert when["until"] <= _at(when["date"] + "T15:00:00")


def test_named_only_uses_news_inside_the_window():
    pre = ef.named(ITEMS, _at("2026-12-22T15:00:00"), _at("2026-12-23T09:15:00"))
    assert set(pre) == {"000002", "000003", "600004", "300005", "000006"}  # 只收沪深代码；窗口外的都不在
    assert pre["000002"]["n_news"] == 2 and pre["000002"]["solo"] is True
    assert pre["000002"]["kinds"] == ["订单合同", "AI 机器人芯片", "盘面异动"]
    assert pre["000003"]["solo"] is False and pre["000006"]["kinds"] == ["回购增持"]
    assert [n["id"] for n in pre["000002"]["news"]] == ["2", "3"]
    noon = ef.named(ITEMS, _at("2026-12-23T09:15:00"), _at("2026-12-23T11:36:00"))
    assert set(noon) == {"000007", "000008"}
    close = ef.named(ITEMS, _at("2026-12-23T13:00:00"), _at("2026-12-23T22:00:00"))
    assert set(close) == {"000011", "000012"}


def test_freeze_ranks_by_market_score_and_records_why_a_stock_is_left_out():
    when = ef.plan(_at("2026-12-23T11:36:00"))
    codes = [f"00000{i}" for i in range(1, 9)]
    stocks = {c: {"name": "", "n_news": 1, "solo": True, "kinds": ["订单合同"], "news": []} for c in codes}
    stocks["300005"] = {"name": "创业", "n_news": 1, "solo": False, "kinds": [], "news": []}
    scores = _scores("2026-12-22", codes[::-1])  # 000008 分数最高
    quotes = {c: _quote() for c in codes}
    quotes["000008"] = _quote(10.0, True, True)
    del quotes["000007"]
    quotes["000006"] = _quote(5.0, False, True)
    frame = ef.freeze(stocks, scores, quotes, when, "2026-12-23T11:36:00+08:00").set_index("code")
    assert list(frame[frame.status == "pick"].index) == ["000006", "000005", "000004", "000003", "000002"]
    assert list(frame[frame.status == "watch"].index) == ["000001"]
    assert frame.loc["000008", "out_reason"] == "午间已经涨停"
    assert frame.loc["000007", "out_reason"] == "午间没有成交或没取到行情"
    assert frame.loc["300005", "out_reason"].startswith("信号日不在首板池")
    assert frame.loc["000006", ["order", "score_rank", "ref_pct", "ref_touched"]].tolist() == ["1", "3", "5.00", "1"]
    assert frame.loc["000006", "window_to"] == "2026-12-23 11:36" and (frame[ef.FILLED] == "").all().all()
    # 盘前不看行情：有分数的都能选
    pre = ef.freeze(stocks, scores, None, ef.plan(_at("2026-12-23T08:40:00")), "x")
    assert pre[pre.status == "pick"].code.tolist()[0] == "000008" and (pre.ref_pct == "").all()


def _ledger():
    when = ef.plan(_at("2026-12-23T08:40:00"))
    stocks = {c: {"name": "", "n_news": 1, "solo": True, "kinds": ["订单合同"], "news": []} for c in ("000001", "000002")}
    pre = ef.freeze(stocks, _scores("2026-12-22", ["000001", "000002"]), None, when, "t0")
    noon_when = ef.plan(_at("2026-12-23T11:36:00"))
    quotes = {"000001": _quote(4.0, False, True), "000002": _quote()}
    noon = ef.freeze(stocks, _scores("2026-12-22", ["000001", "000002"]), quotes, noon_when, "t1")
    close = ef.freeze(stocks, _scores("2026-12-23", ["000001", "000002"]), None, ef.plan(_at("2026-12-23T20:30:00")), "t2")
    return pd.concat([pre, noon, close], ignore_index=True)


def test_fill_only_touches_rows_whose_forecast_day_is_the_quote_day():
    old = _ledger()
    quotes = {"000001": _quote(10.0, True, True, 2.0), "000002": _quote(-1.0, False, True, 4.0)}
    morning = ef.fill(old, "2026-12-23", "093500", quotes, "f")
    assert morning.equals(old)  # 盘中不回填
    noon = ef.fill(old, "2026-12-23", "113600", quotes, "f")
    pre = noon[noon.session == "pre"].set_index("code")
    assert pre.am_limited.tolist() == ["1", "0"] and pre.am_touched.tolist() == ["1", "1"]
    assert (noon.limited == "").all() and (noon[noon.session != "pre"].am_limited == "").all()
    done = ef.fill(noon, "2026-12-23", "150500", quotes, "f2")
    today = done[done.date == "2026-12-23"].set_index(["session", "code"])
    assert today.limited.tolist() == ["1", "0", "1", "0"]
    assert today.loc[("pre", "000002"), ["pct", "touched", "open_pct", "miss"]].tolist() == ["-1.00", "1", "4.00", "触板未封住"]
    assert today.loc[("noon", "000002"), "touched"] == "1"
    assert (done[done.date == "2026-12-24"][ef.FILLED] == "").all().all()  # 收盘后名单要等 12-24 的行情
    assert ef.lost(old, done) == []
    # 午间冻结时已经触过板、收盘没封住的，分不清下午有没有再触板
    again = ef.fill(noon, "2026-12-23", "150500", {"000001": _quote(3.0, False, True, 2.0)}, "f2")
    assert again[(again.session == "noon") & (again.code == "000001")].touched.item() == ""
    next_day = ef.fill(done, "2026-12-24", "150500", quotes, "f3")
    assert (next_day[next_day.date == "2026-12-24"].limited == ["1", "0"]).all()
    assert ef.lost(done, next_day) == []


def test_lost_rejects_rewrites_of_frozen_or_filled_values():
    old = ef.fill(_ledger(), "2026-12-23", "150500", {"000001": _quote(10.0, True, True)}, "f")
    assert ef.lost(old, old) == []
    assert ef.lost(old, old.iloc[1:])[0].startswith("缺少")
    for column, value in (("order", "9"), ("score", "0.9"), ("news", "[1]"), ("limited", "0"), ("status", "watch")):
        changed = old.copy()
        changed.loc[0, column] = value
        assert ef.lost(old, changed) == [f"改写 2026-12-23/pre/000001 的 {column}"]
    assert ef.lost(old, pd.concat([old, old.iloc[:1]]))[-1] == "同一时点同一只股票出现两次"


def test_scores_must_be_from_the_signal_day(tmp_path):
    path = tmp_path / ef.SCORES
    _scores("2026-12-22", ["000001"]).reset_index().to_csv(path, index=False)
    assert list(ef.read_scores(path, "2026-12-22").index) == ["000001"]
    assert ef.read_scores(path, "2026-12-23") is None
    assert ef.read_scores(tmp_path / "missing.csv", "2026-12-22") is None


def test_parse_quotes_skips_other_days_and_suspended_stocks():
    def line(code, price, prev, opened, high, top, pct, volume="100", stamp="20261223113600"):
        f = [""] * 50
        f[2], f[3], f[4], f[5], f[6], f[30], f[32], f[33], f[47] = code, price, prev, opened, volume, stamp, pct, high, top
        return "~".join(f)

    text = ";".join(
        [
            line("000001", "11.00", "10.00", "10.20", "11.00", "11.00", "10.00"),
            line("000002", "10.50", "10.00", "10.00", "11.00", "11.00", "5.00"),
            line("000003", "10.00", "10.00", "0.00", "0.00", "11.00", "0.00", volume="0"),
            line("000004", "10.00", "10.00", "10.00", "10.00", "11.00", "0.00", stamp="20261222150000"),
        ]
    )
    quotes = ef.parse_quotes(text, "2026-12-23")
    assert set(quotes) == {"000001", "000002"}
    assert quotes["000001"]["limited"] and quotes["000001"]["open_pct"] == pytest.approx(2.0)
    assert not quotes["000002"]["limited"] and quotes["000002"]["touched"]


def test_run_freezes_once_then_only_fills(tmp_path, monkeypatch):
    published = tmp_path / "market"
    published.mkdir()
    _scores("2026-12-22", ["000002", "000003", "000006"]).reset_index().to_csv(published / ef.SCORES, index=False)
    state = {"day": "2026-12-22", "clock": "150000", "quotes": {}}
    monkeypatch.setattr(ef, "fetch_news", lambda since, http: ITEMS)
    monkeypatch.setattr(ef, "fetch_quotes", lambda codes, http: (state["day"], state["clock"], state["quotes"]))
    out = tmp_path / "out"
    first = ef.run(published, out, _at("2026-12-23T08:40:00"))
    group = first["current"]["pre"]
    assert [s["code"] for s in group["picks"]] == ["000002", "000003"]  # 09:14 的消息晚于冻结时刻，不用
    assert [s["code"] for s in group["out"]] == ["300005", "600004"] and group["done"] is False and group["tested"] is True
    assert first["current"]["noon"] is None and first["problems"] == []
    (published / ef.LEDGER).write_text((out / ef.LEDGER).read_text(encoding="utf-8"), encoding="utf-8")
    # 同一时点再跑一次：名单不变，也没有可回填的
    assert ef.run(published, out, _at("2026-12-23T09:00:00")) is None
    state.update(day="2026-12-23", clock="150500", quotes={"000002": _quote(10.0, True, True), "000003": _quote()})
    filled = ef.run(published, out, _at("2026-12-23T15:10:00"))
    group = filled["current"]["pre"]
    assert group["done"] is True and [s["limited"] for s in group["picks"]] == [True, False]
    assert filled["tally"]["pre"]["picks"] == {"n": 2, "hit": 1, "touched": 0} and filled["tally"]["pre"]["days"] == 1
    assert {"kind": "订单合同", "n": 1, "hit": 1, "touched": 0} in filled["tally"]["pre"]["kinds"]
    # 收盘后没有当天的分数：不生成名单并说明原因
    (published / ef.LEDGER).write_text((out / ef.LEDGER).read_text(encoding="utf-8"), encoding="utf-8")
    late = ef.run(published, out, _at("2026-12-23T20:30:00"))
    assert late["current"]["close"] is None and "没有 2026-12-23 收盘的行情打分" in late["problems"][0]


def test_every_scored_stock_is_kept_and_noon_needs_lunch_break_quotes(tmp_path, monkeypatch):
    codes = [f"{i:06d}" for i in range(1, 41)]
    stocks = {c: {"name": "", "n_news": 1, "solo": False, "kinds": [], "news": []} for c in codes}
    frame = ef.freeze(stocks, _scores("2026-12-22", codes), None, ef.plan(_at("2026-12-23T08:40:00")), "t")
    assert (frame.status == "pick").sum() == 5 and (frame.status == "watch").sum() == 35
    published = tmp_path / "market"
    published.mkdir()
    _scores("2026-12-22", ["000008"]).reset_index().to_csv(published / ef.SCORES, index=False)
    monkeypatch.setattr(ef, "fetch_news", lambda since, http: ITEMS)
    monkeypatch.setattr(ef, "fetch_quotes", lambda codes, http: ("2026-12-23", "130003", {"000008": _quote(10.0, True, True)}))
    late = ef.run(published, tmp_path / "out", _at("2026-12-23T12:59:50"))
    assert late["current"]["noon"] is None and "不在午间休市时段" in late["problems"][0]


def test_negative_solo_news_is_left_out_of_the_list():
    assert ef.negative("华之杰：终止发行股份及支付现金购买格丽明83.51%股权")
    assert ef.negative("济高发展：主要银行账户被冻结且仍处于冻结状态 12月25日起复牌并被实施其他风险警示")
    assert ef.negative("莎普爱思：公司未通过高新技术企业重新认定")
    assert not ef.negative("ST远智：撤销其他风险警示 12月25日起证券简称变更")
    assert not ef.negative("某公司：股东提前终止减持计划")
    assert not ef.negative("北方稀土：控股股东拟6亿元-12亿元增持公司A股股份")
    base = {"ctime": int(_at("2026-12-23T19:20:00").timestamp()), "content": ""}
    items = [
        {**base, "id": "a", "title": "甲：终止收购乙公司股权", "stock_list": [{"StockID": "sh600001", "name": "甲"}]},
        {**base, "id": "b", "title": "机器人概念震荡回落 丙触及跌停",
         "stock_list": [{"StockID": "sz000002", "name": "丙"}, {"StockID": "sz000003", "name": "丁"}]},
    ]  # fmt: skip
    when = ef.plan(_at("2026-12-23T21:58:00"))
    stocks = ef.named(items, when["since"], when["until"])
    assert stocks["600001"]["neg"] and not stocks["000002"]["neg"]  # 点名多只的盘面消息不算
    frame = ef.freeze(stocks, _scores("2026-12-23", ["600001", "000002", "000003"]), None, when, "x").set_index("code")
    assert frame.loc["600001", "status"] == "neg" and frame.loc["600001", "out_reason"].startswith("利空消息，不选：甲：终止收购")
    assert set(frame[frame.status == "pick"].index) == {"000002", "000003"}
    assert ef.negative("甲：终止重组并拟减持不超过3%股份") and ef.negative("甲：撤销退市风险警示并继续被实施其他风险警示")
    # 只因利空不选的仍回填、仍计入全部点名；同时不在首板池的两条原因都写
    done = ef.fill(frame.reset_index(), when["date"], "150500", {"600001": _quote(10.0, True, True)}, "t")
    assert done.set_index("code").loc["600001", "limited"] == "1"
    assert ef.tally(done)["close"]["named"]["n"] == 1 and ef.tally(done)["close"]["picks"]["n"] == 0
    assert [s["code"] for s in ef._group(done)["out"]] == ["600001"]
    both = ef.freeze(stocks, _scores("2026-12-23", ["000002"]), None, when, "x").set_index("code")
    assert both.loc["600001", "status"] == "out"
    assert both.loc["600001", "out_reason"].startswith("利空消息，不选：甲：终止收购乙公司股权；信号日不在首板池")


def test_delay_fire_blocked_and_hard_positive_ranks_above_recap():
    assert ef.negative("格尔软件：将数据安全管理平台项目延期至2028年12月")
    assert ef.negative("长电科技：江阴厂区一厂房屋顶发生火情 未造成人员伤亡")
    base = {"ctime": int(_at("2026-12-23T19:20:00").timestamp()), "content": ""}
    items = [
        {**base, "id": "n1", "title": "格尔软件：将项目延期至2028年12月", "stock_list": [{"StockID": "sh603232", "name": "格尔软件"}]},
        {**base, "id": "n2", "title": "3D打印概念午后再度拉升", "stock_list": [{"StockID": "sz001296", "name": "长江材料"}]},
        {**base, "id": "n3", "title": "派斯林：签订约5.09亿元仓储自动化销售订单", "stock_list": [{"StockID": "sh600215", "name": "派斯林"}]},
    ]
    when = ef.plan(_at("2026-12-23T21:58:00"))
    stocks = ef.named(items, when["since"], when["until"])
    assert stocks["603232"]["neg"]
    # 即使盘面复述 001296 的行情分更高，真实订单硬催化 600215 仍排在第 1 位
    scores = _scores("2026-12-23", ["603232", "001296", "600215"])
    frame = ef.freeze(stocks, scores, None, when, "x").set_index("code")
    assert frame.loc["603232", "status"] == "neg"
    picks = frame[frame.status == "pick"].sort_values("order")
    assert list(picks.index) == ["600215", "001296"]


def test_channel2_sector_catalyst_freezes_and_backfills_without_stock_list(tmp_path, monkeypatch):
    published = tmp_path / "market"
    published.mkdir()
    _scores("2026-12-22", ["000881", "000777"]).reset_index().to_csv(published / ef.SCORES, index=False)
    items = [
        {
            "id": 901,
            "ctime": int(_at("2026-12-22T20:10:00").timestamp()),
            "title": "国务院常务会议正式核准十台核电机组，加快核电重大工程落地",
            "content": "核能核电千亿级投资加速释放",
            "level": "A",
            "stock_list": [],
        }
    ]
    state = {"day": "2026-12-22", "clock": "150000", "quotes": {}}
    monkeypatch.setattr(ef, "fetch_news", lambda since, http: items)
    monkeypatch.setattr(ef, "fetch_quotes", lambda codes, http: (state["day"], state["clock"], state["quotes"]))
    out = tmp_path / "out"
    first = ef.run(published, out, _at("2026-12-23T08:40:00"))
    sev = first["current"]["pre"]["sector_events"]
    assert len(sev) == 1 and sev[0]["theme_id"] == "nuclear" and sev[0]["grade"] == "S"
    assert "000881" in [p["code"] for p in sev[0]["picks"]]
    assert (out / ef.SECTOR_LEDGER).is_file()
    (published / ef.LEDGER).write_text((out / ef.LEDGER).read_text(encoding="utf-8"), encoding="utf-8")
    (published / ef.SECTOR_LEDGER).write_text((out / ef.SECTOR_LEDGER).read_text(encoding="utf-8"), encoding="utf-8")
    state.update(day="2026-12-23", clock="150500", quotes={"000881": _quote(10.0, True, True, 3.0), "000777": _quote(2.0)})
    filled = ef.run(published, out, _at("2026-12-23T15:10:00"))
    sev_done = filled["current"]["pre"]["sector_events"][0]
    by_code = {p["code"]: p for p in sev_done["picks"]}
    assert by_code["000881"]["limited"] is True and filled["sector_tally"]["pre"]["picks"]["hit"] == 1


def test_core_catalyst_outranks_soft_buyback_and_0925_auction_gate_populates_and_tallies():
    when = ef.plan(_at("2026-12-23T08:40:00"))
    stocks = {
        "000001": {"name": "回购股", "n_news": 1, "solo": True, "kinds": ["回购增持"], "news": []},
        "000002": {"name": "重组股", "n_news": 1, "solo": True, "kinds": ["并购重组"], "news": []},
        "000003": {"name": "芯片股", "n_news": 1, "solo": True, "kinds": ["AI 机器人芯片"], "news": []},
        "000004": {"name": "平开股", "n_news": 1, "solo": False, "kinds": ["盘面异动"], "news": []},
    }
    # 故意把回购股的行情打分设到最高，检验核心催化 tier=2 仍压过软催化 tier=1
    scores = _scores("2026-12-22", ["000001", "000004", "000003", "000002"])
    frame = ef.freeze(stocks, scores, None, when, "t0")
    picks = frame[frame.status == "pick"].sort_values("order")
    order_codes = list(picks.code)
    assert set(order_codes[:2]) == {"000002", "000003"}
    assert order_codes.index("000001") > max(order_codes.index("000002"), order_codes.index("000003"))
    assert order_codes[-1] == "000004"

    # 09:26 集合竞价回填：只填 auction_pct / auction_gate，不填收盘列
    auc_quotes = {
        "000001": _quote(pct=0.2, open_pct=0.2),
        "000002": _quote(pct=3.8, open_pct=3.8),
        "000003": _quote(pct=10.0, limited=True, touched=True, open_pct=10.0),
        "000004": _quote(pct=-2.5, open_pct=-2.5),
    }
    at_auc = ef.fill(frame, "2026-12-23", "092600", auc_quotes, "fa")
    idx = at_auc.set_index("code")
    assert idx.loc["000002", "auction_gate"] == "竞价通过" and idx.loc["000002", "auction_pct"] == "3.80"
    assert idx.loc["000001", "auction_gate"] == "平开观望"
    assert idx.loc["000003", "auction_gate"] == "一字买不到"
    assert idx.loc["000004", "auction_gate"] == "低开走弱"
    assert (at_auc["limited"] == "").all()

    # 收盘后回填不覆盖 09:26 竞价，且 tally 输出 auction_pass 统计
    close_quotes = {
        "000001": _quote(pct=-1.0, open_pct=0.2),
        "000002": _quote(pct=10.0, limited=True, touched=True, open_pct=3.8),
        "000003": _quote(pct=10.0, limited=True, touched=True, open_pct=10.0),
        "000004": _quote(pct=-5.0, open_pct=-2.5),
    }
    done = ef.fill(at_auc, "2026-12-23", "150500", close_quotes, "fc")
    assert ef.lost(at_auc, done) == []
    t = ef.tally(done)["pre"]
    assert t["auction_pass"] == {"n": 1, "hit": 1, "touched": 0}


def test_fetch_quotes_allows_empty_preauction_quotes_before_0925_but_guards_after():
    class _Resp:
        def __init__(self, body: str):
            self.content = body.encode("gbk")

        def raise_for_status(self):
            return None

    class _Sess:
        def __init__(self, body: str):
            self._body = body

        def get(self, url, timeout=15):
            return _Resp(self._body)

    def _row(prefix, code, stamp, opened, vol):
        f = [""] * 50
        f[0], f[2], f[3], f[4], f[5], f[6], f[30], f[32], f[33], f[47] = (
            f'v_{prefix}{code}="1', code, "10.00", "10.00", opened, vol, stamp, "0.00", "0.00", "11.00"
        )
        return "~".join(f)

    # 09:10 盘前竞价未撮合：日期已切到当天，但 open=0、成交量=0，不应崩溃
    pre_body = ";".join([
        _row("sh", "000001", "20261230091028", "0.00", "0"),
        _row("sz", "000002", "20261230091028", "0.00", "0"),
        _row("sz", "000003", "20261230091028", "0.00", "0"),
        _row("sh", "600990", "20261230091028", "0.00", "0"),
    ])
    day, clock, quotes = ef.fetch_quotes(["000002", "000003", "600990"], _Sess(pre_body))
    assert (day, clock, quotes) == ("2026-12-30", "091028", {})

    # 09:26 竞价撮合之后仍全部为空，必须报错提醒接口异常
    live_empty = pre_body.replace("20261230091028", "20261230092610")
    with pytest.raises(RuntimeError, match="腾讯行情没有返回任何个股"):
        ef.fetch_quotes(["000002", "000003", "600990"], _Sess(live_empty))



