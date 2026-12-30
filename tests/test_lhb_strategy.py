from research.data import lhb_seats, lhb_strategy


def _summary_row(code, name, trade_id, buy, sell):
    return {
        "TRADE_ID": trade_id,
        "SECURITY_CODE": code,
        "SECURITY_NAME_ABBR": name,
        "EXPLANATION": "日涨幅偏离值达到7%",
        "BILLBOARD_BUY_AMT": buy,
        "BILLBOARD_SELL_AMT": sell,
    }


def _detail_row(trade_id, code, name, dept_code, seat, buy, sell):
    return {
        "TRADE_ID": trade_id,
        "SECURITY_CODE": code,
        "SECURITY_NAME_ABBR": name,
        "OPERATEDEPT_CODE": dept_code,
        "OPERATEDEPT_NAME": seat,
        "BUY": buy,
        "SELL": sell,
        "EXPLANATION": "日涨幅偏离值达到7%",
    }


def test_classify_seat_style_distinguishes_caitian_branches_anzhenmen_and_hidden_retail():
    # 华泰深圳彩田路为格局锁仓，申万深圳彩田路不误判为格局锁仓
    assert lhb_strategy.classify_seat_style("华泰证券股份有限公司深圳彩田路证券营业部") == "patience"
    assert lhb_strategy.classify_seat_style("申万宏源证券有限公司深圳彩田路证券营业部") == "normal"
    # 北京安贞门、杭州上塘路、华鑫红宝石路归入强兑现/警惕
    assert lhb_strategy.classify_seat_style("国泰海通证券股份有限公司北京安贞门证券营业部") == "cautious"
    assert lhb_strategy.classify_seat_style("中国银河证券股份有限公司北京安贞门证券营业部") == "cautious"
    assert lhb_strategy.classify_seat_style("财通证券股份有限公司杭州上塘路证券营业部") == "cautious"
    assert lhb_strategy.classify_seat_style("华鑫证券有限责任公司上海红宝石路证券营业部") == "cautious"
    # 拉萨天团及 3 大实证隐形散户营统一归入散户大本营
    assert lhb_strategy.classify_seat_style("东方财富证券股份有限公司拉萨团结路第一证券营业部") == "retail_dump"
    assert lhb_strategy.classify_seat_style("东方财富证券股份有限公司昌都两江大道证券营业部") == "retail_dump"
    assert lhb_strategy.classify_seat_style("东方财富证券股份有限公司山南香曲东路证券营业部") == "retail_dump"
    assert lhb_strategy.classify_seat_style("国信证券股份有限公司浙江互联网分公司") == "retail_dump"
    # 量化外资与机构/北向
    assert lhb_strategy.classify_seat_style("瑞银证券有限责任公司上海花园石桥路证券营业部") == "quant"
    assert lhb_strategy.classify_seat_style("机构专用", "institution") == "smart"
    assert lhb_strategy.classify_seat_style("深股通专用", "northbound") == "smart"


def test_aggregate_lhb_seats_emits_four_strategy_buckets_accurately():
    summary = [
        _summary_row("600001", "格局锁仓股", "t1", 90_000_000, 20_000_000),
        _summary_row("600002", "安贞门高危股", "t2", 80_000_000, 30_000_000),
        _summary_row("600003", "拉萨接盘股", "t3", 50_000_000, 90_000_000),
        _summary_row("600004", "量化做T股", "t4", 70_000_000, 60_000_000),
    ]
    buys = [
        # 600001: 华泰深圳彩田路纯买 + 机构纯买，零散户零做T -> 同时进 picks (双线共振) 和 hold_green
        _detail_row("t1", "600001", "格局锁仓股", "d1", "华泰证券股份有限公司深圳彩田路证券营业部", 40_000_000, 0),
        _detail_row("t1", "600001", "格局锁仓股", "0", "机构专用", 50_000_000, 0),
        # 600002: 北京安贞门净买 3000 万 -> caution_orange (orange_crash)
        _detail_row("t2", "600002", "安贞门高危股", "d2", "国泰海通证券股份有限公司北京安贞门证券营业部", 35_000_000, 5_000_000),
        # 600003: 拉萨 + 东财昌都 2 家散户大本营接盘 + 机构大卖 -> escape_red (red_severe)
        _detail_row("t3", "600003", "拉萨接盘股", "d3", "东方财富证券股份有限公司拉萨团结路第一证券营业部", 25_000_000, 5_000_000),
        _detail_row("t3", "600003", "拉萨接盘股", "d4", "东方财富证券股份有限公司昌都两江大道证券营业部", 25_000_000, 2_000_000),
        # 600004: 瑞银 + 摩根 2 家同日双向做T -> caution_orange
        _detail_row("t4", "600004", "量化做T股", "d5", "瑞银证券有限责任公司上海花园石桥路证券营业部", 35_000_000, 30_000_000),
        _detail_row("t4", "600004", "量化做T股", "d6", "摩根大通证券(中国)有限公司上海银城中路证券营业部", 35_000_000, 28_000_000),
    ]
    sells = [
        _detail_row("t1", "600001", "格局锁仓股", "s1", "普通卖出营业部", 0, 20_000_000),
        _detail_row("t2", "600002", "安贞门高危股", "s2", "普通卖出营业部", 0, 25_000_000),
        _detail_row("t3", "600003", "拉萨接盘股", "0", "机构专用", 0, 83_000_000),
        _detail_row("t4", "600004", "量化做T股", "d5", "瑞银证券有限责任公司上海花园石桥路证券营业部", 35_000_000, 30_000_000),
        _detail_row("t4", "600004", "量化做T股", "d6", "摩根大通证券(中国)有限公司上海银城中路证券营业部", 35_000_000, 28_000_000),
    ]

    result = lhb_seats.aggregate_lhb_seats("2026-12-29", summary, buys, sells)
    st = result["strategy"]
    assert st["schema"] == "lhb_strategy.v1"
    assert [p["code"] for p in st["picks"]] == ["600001"]
    assert st["picks"][0]["track"] == "双线共振"
    assert [g["code"] for g in st["hold_green"]] == ["600001"]
    assert {c["code"] for c in st["caution_orange"]} == {"600002", "600004"}
    assert st["caution_orange"][0]["code"] == "600002" and st["caution_orange"][0]["level"] == "orange_crash"
    assert [e["code"] for e in st["escape_red"]] == ["600003"]
    assert st["escape_red"][0]["level"] == "red_severe"
