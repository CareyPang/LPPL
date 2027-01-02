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


def test_classify_seat_style_distinguishes_caitian_aliases_allies_fakes_anzhenmen_and_retail():
    # 彩田路系 4 大核心（1 主号 + 3 铁马甲）均归入格局锁仓 + core 簇
    for seat, expected_label in [
        ("华泰证券股份有限公司深圳彩田路证券营业部", "彩田路·主号"),
        ("华泰证券股份有限公司长沙湘江中路证券营业部", "彩田路·长沙湘江"),
        ("中国中金财富证券有限公司湖南分公司", "彩田路·中金湖南"),
        ("国泰海通证券股份有限公司杭州文一西路证券营业部", "彩田路·杭州文一"),
    ]:
        assert lhb_strategy.classify_seat_style(seat) == "patience"
        assert lhb_strategy.match_caitian_seat(seat) == ("core", expected_label)

    # 3 家正期望同盟既入格局锁仓又入 ally；2 家弱同盟仅作 ally 联动确认、不单独入格局
    for seat, expected_label, expected_style in [
        ("华泰证券股份有限公司岳阳岳阳大道证券营业部", "彩田同盟·岳阳大道", "patience"),
        ("华泰证券股份有限公司苏州吴中大道证券营业部", "彩田同盟·苏州吴中", "patience"),
        ("国泰海通证券股份有限公司义乌丹溪北路证券营业部", "彩田同盟·义乌丹溪", "patience"),
        ("中信证券股份有限公司海宁海昌南路证券营业部", "彩田同盟·海宁海昌", "normal"),
        ("国泰海通证券股份有限公司成都龙腾东路营业部", "彩田同盟·成都龙腾", "normal"),
    ]:
        assert lhb_strategy.classify_seat_style(seat) == expected_style
        assert lhb_strategy.match_caitian_seat(seat) == ("ally", expected_label)

    # 显式排除李鬼彩田路（申万宏源 / 联储 / 东莞 / 财达深圳彩田路），严禁误判为格局或彩田系
    for fake in [
        "申万宏源证券有限公司深圳彩田路证券营业部",
        "联储证券股份有限公司深圳彩田路证券营业部",
        "东莞证券股份有限公司深圳福田彩田路证券营业部",
        "财达证券股份有限公司深圳彩田路证券营业部",
    ]:
        assert lhb_strategy.classify_seat_style(fake) == "normal"
        assert lhb_strategy.match_caitian_seat(fake) == (None, None)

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


def test_aggregate_lhb_seats_emits_four_strategy_buckets_and_caitian_combos():
    summary = [
        _summary_row("600001", "单席机构共振", "t1", 90_000_000, 20_000_000),
        _summary_row("600002", "安贞门高危股", "t2", 80_000_000, 30_000_000),
        _summary_row("600003", "拉萨接盘股", "t3", 50_000_000, 90_000_000),
        _summary_row("600004", "量化做T股", "t4", 70_000_000, 60_000_000),
        _summary_row("002439", "双马甲先行股", "t5", 110_000_000, 15_000_000),
        _summary_row("600821", "主盟合体股", "t6", 85_000_000, 15_000_000),
        _summary_row("603890", "双席清仓股", "t7", 20_000_000, 180_000_000),
        _summary_row("000999", "李鬼彩田股", "t8", 50_000_000, 10_000_000),
    ]
    buys = [
        # 600001: 华泰深圳彩田路单席纯买 + 机构纯买 -> picks (双线共振) 和 hold_green
        _detail_row("t1", "600001", "单席机构共振", "d1", "华泰证券股份有限公司深圳彩田路证券营业部", 40_000_000, 0),
        _detail_row("t1", "600001", "单席机构共振", "0", "机构专用", 50_000_000, 0),
        # 600002: 北京安贞门净买 3000 万 -> caution_orange (orange_crash)
        _detail_row("t2", "600002", "安贞门高危股", "d2", "国泰海通证券股份有限公司北京安贞门证券营业部", 35_000_000, 5_000_000),
        # 600003: 拉萨 + 东财昌都 2 家散户大本营接盘 + 机构大卖 -> escape_red (red_severe)
        _detail_row("t3", "600003", "拉萨接盘股", "d3", "东方财富证券股份有限公司拉萨团结路第一证券营业部", 25_000_000, 5_000_000),
        _detail_row("t3", "600003", "拉萨接盘股", "d4", "东方财富证券股份有限公司昌都两江大道证券营业部", 25_000_000, 2_000_000),
        # 600004: 瑞银 + 摩根 2 家同日双向做T -> caution_orange
        _detail_row("t4", "600004", "量化做T股", "d5", "瑞银证券有限责任公司上海花园石桥路证券营业部", 35_000_000, 30_000_000),
        _detail_row("t4", "600004", "量化做T股", "d6", "摩根大通证券(中国)有限公司上海银城中路证券营业部", 35_000_000, 28_000_000),
        # 002439: 杭州文一 + 中金湖南双马甲同日净买 -> 置顶 picks 且 caitian_combo=True (core)
        _detail_row("t5", "002439", "双马甲先行股", "d7", "国泰海通证券股份有限公司杭州文一西路证券营业部", 73_000_000, 100_000),
        _detail_row("t5", "002439", "双马甲先行股", "d8", "中国中金财富证券有限公司湖南分公司", 35_000_000, 200_000),
        # 600821: 华泰彩田主号 + 中信海宁海昌同盟同日净买 -> picks 且 caitian_combo=True (ally)
        _detail_row("t6", "600821", "主盟合体股", "d9", "华泰证券股份有限公司深圳彩田路证券营业部", 45_000_000, 0),
        _detail_row("t6", "600821", "主盟合体股", "d10", "中信证券股份有限公司海宁海昌南路证券营业部", 20_000_000, 0),
        # 603890: 普通买盘，卖五华泰彩田 + 中金湖南同步零买清仓 -> caution_orange (orange_caitian_exit)
        _detail_row("t7", "603890", "双席清仓股", "d11", "普通买入营业部", 20_000_000, 0),
        # 000999: 李鬼申万宏源深圳彩田路 + 联储深圳彩田路 -> 严禁进 picks 或触发合体
        _detail_row("t8", "000999", "李鬼彩田股", "d12", "申万宏源证券有限公司深圳彩田路证券营业部", 30_000_000, 0),
        _detail_row("t8", "000999", "李鬼彩田股", "d13", "联储证券股份有限公司深圳彩田路证券营业部", 20_000_000, 0),
    ]
    sells = [
        _detail_row("t1", "600001", "单席机构共振", "s1", "普通卖出营业部", 0, 20_000_000),
        _detail_row("t2", "600002", "安贞门高危股", "s2", "普通卖出营业部", 0, 25_000_000),
        _detail_row("t3", "600003", "拉萨接盘股", "0", "机构专用", 0, 83_000_000),
        _detail_row("t4", "600004", "量化做T股", "d5", "瑞银证券有限责任公司上海花园石桥路证券营业部", 35_000_000, 30_000_000),
        _detail_row("t4", "600004", "量化做T股", "d6", "摩根大通证券(中国)有限公司上海银城中路证券营业部", 35_000_000, 28_000_000),
        _detail_row("t5", "002439", "双马甲先行股", "s5", "普通卖出营业部", 0, 15_000_000),
        _detail_row("t6", "600821", "主盟合体股", "s6", "普通卖出营业部", 0, 15_000_000),
        _detail_row("t7", "603890", "双席清仓股", "s7", "华泰证券股份有限公司深圳彩田路证券营业部", 0, 114_000_000),
        _detail_row("t7", "603890", "双席清仓股", "s8", "中国中金财富证券有限公司湖南分公司", 0, 68_000_000),
        _detail_row("t8", "000999", "李鬼彩田股", "s9", "普通卖出营业部", 0, 10_000_000),
    ]

    result = lhb_seats.aggregate_lhb_seats("2026-12-29", summary, buys, sells)
    st = result["strategy"]
    assert st["schema"] == "lhb_strategy.v1"
    # 排序：核心双马甲合体 (002439) > 主盟合体 (600821) > 双线共振 (600001)；李鬼 000999 绝不进 picks
    assert [p["code"] for p in st["picks"]] == ["002439", "600821", "600001"]
    assert st["counts"]["caitian_combo"] == 2
    assert st["counts"]["caitian_exit"] == 1
    assert st["picks"][0]["caitian_combo"] is True
    assert st["picks"][0]["caitian_combo_tier"] == "core"
    assert "双马甲先行合体" in st["picks"][0]["tag"]
    assert st["picks"][1]["caitian_combo"] is True
    assert st["picks"][1]["caitian_combo_tier"] == "ally"
    assert st["picks"][2]["caitian_combo"] is False
    assert st["picks"][2]["track"] == "双线共振"

    # 橙灯排序：彩田双席清仓 (603890) 与安贞门 (600002) 置顶
    assert {c["code"] for c in st["caution_orange"]} == {"603890", "600002", "600004"}
    assert st["caution_orange"][0]["code"] == "603890"
    assert st["caution_orange"][0]["level"] == "orange_caitian_exit"
    assert st["caution_orange"][0]["caitian_exit"] is True
    assert st["caution_orange"][1]["code"] == "600002"
    assert st["caution_orange"][1]["level"] == "orange_crash"
    assert [e["code"] for e in st["escape_red"]] == ["600003"]
    assert st["escape_red"][0]["level"] == "red_severe"

    # 著名席位映射：4 大核心统一归入 alias="彩田路"，申万深圳彩田路不得命中 alias
    alias_by_seat = {row["seat"]: row["alias"] for row in result["seats"]}
    assert alias_by_seat["华泰证券股份有限公司深圳彩田路证券营业部"] == "彩田路"
    assert alias_by_seat["中国中金财富证券有限公司湖南分公司"] == "彩田路"
    assert alias_by_seat["国泰海通证券股份有限公司杭州文一西路证券营业部"] == "彩田路"
    assert alias_by_seat["中信证券股份有限公司海宁海昌南路证券营业部"] == "彩田同盟·海宁海昌"
    assert alias_by_seat["申万宏源证券有限公司深圳彩田路证券营业部"] is None


def test_caitian_dominant_core_combo_overrides_minor_side_seat_but_respects_anzhenmen_veto():
    summary = [
        _summary_row("002268", "三席主导合体", "t1", 550_000_000, 120_000_000),
        _summary_row("002269", "安贞门一票否决", "t2", 200_000_000, 40_000_000),
    ]
    buys = [
        # 002268: 彩田3核心净买 4.2亿 + 配角国新北京 7600万 + 深股通做T -> 仍直通 picks 并披露杂音
        _detail_row("t1", "002268", "三席主导合体", "d1", "华泰证券股份有限公司深圳彩田路证券营业部", 252_000_000, 400_000),
        _detail_row("t1", "002268", "三席主导合体", "d2", "华泰证券股份有限公司长沙湘江中路证券营业部", 101_000_000, 500_000),
        _detail_row("t1", "002268", "三席主导合体", "d3", "国泰海通证券股份有限公司杭州文一西路证券营业部", 68_000_000, 0),
        _detail_row("t1", "002268", "三席主导合体", "d4", "国新证券股份有限公司北京分公司", 76_000_000, 0),
        _detail_row("t1", "002268", "三席主导合体", "d5", "深股通专用", 53_000_000, 52_000_000),
        # 002269: 虽有彩田双席，但同榜含北京安贞门直接砸盘席位 -> 严守橙灯一票否决，不进 picks
        _detail_row("t2", "002269", "安贞门一票否决", "d6", "华泰证券股份有限公司深圳彩田路证券营业部", 80_000_000, 0),
        _detail_row("t2", "002269", "安贞门一票否决", "d7", "华泰证券股份有限公司长沙湘江中路证券营业部", 60_000_000, 0),
        _detail_row("t2", "002269", "安贞门一票否决", "d8", "国泰海通证券股份有限公司北京安贞门证券营业部", 30_000_000, 0),
    ]
    sells = [
        _detail_row("t1", "002268", "三席主导合体", "d5", "深股通专用", 53_000_000, 52_000_000),
        _detail_row("t1", "002268", "三席主导合体", "s1", "普通卖出营业部", 0, 68_000_000),
        _detail_row("t2", "002269", "安贞门一票否决", "s2", "普通卖出营业部", 0, 40_000_000),
    ]
    st = lhb_seats.aggregate_lhb_seats("2026-12-07", summary, buys, sells)["strategy"]
    assert [p["code"] for p in st["picks"]] == ["002268"]
    assert st["picks"][0]["caitian_combo"] is True
    assert "国新" in st["picks"][0]["reason"]
    assert [c["code"] for c in st["caution_orange"]] == ["002269"]
    assert st["caution_orange"][0]["level"] == "orange_crash"


def test_short_seat_label_preserves_broker_prefix_without_left_truncation():
    assert lhb_strategy._short_seat_label("国泰海通证券股份有限公司上海松江区中山东路证券营业部", None).startswith("国泰海通")
    assert lhb_strategy._short_seat_label("高盛(中国)证券有限责任公司上海浦东新区世纪大道证券营业部", None).startswith("高盛(中国)")
    assert lhb_strategy._short_seat_label("东方财富证券股份有限公司拉萨东城区江苏大道证券营业部", None).startswith("东方财富")
    assert lhb_strategy._short_seat_label("国泰海通证券股份有限公司上海自贸试验区第二分公司", None).startswith("国泰海通")


def test_caitian_price_board_filter_single_core_dominance_mode_split_and_eb_seat():
    summary = [
        # 1) 17.60元主板非板吸筹双马甲 (启明星辰 12-28 真实例子: 15~25元主板必须保留，识别为 caitian_m13)
        {**_summary_row("002439", "启明星辰", "t1", 120_000_000, 10_000_000), "CLOSE_PRICE": 17.60, "CHANGE_RATE": 1.15},
        # 2) 8.47元<15元甜点主板涨停单核重仓 8500万 + 配角国新北京 2000万 -> 单核重仓穿透直通 picks 且 caitian_m2
        {**_summary_row("002212", "天融信", "t2", 120_000_000, 15_000_000), "CLOSE_PRICE": 8.47, "CHANGE_RATE": 10.00},
        # 3) >=25元高价主板德明利 (273.97元) -> 严禁进入彩田精选 picks
        {**_summary_row("001309", "德明利", "t3", 250_000_000, 10_000_000), "CLOSE_PRICE": 273.97, "CHANGE_RATE": 10.00},
        # 4) 300 创业板猎奇智能 -> 非主板严禁进入彩田精选 picks
        {**_summary_row("301661", "猎奇智能", "t4", 80_000_000, 5_000_000), "CLOSE_PRICE": 12.50, "CHANGE_RATE": 20.00},
        # 5) 经验贝叶斯动态正期望席位 (eb_positive) 纯买 <25元主板 -> 自动入选路线B+
        {**_summary_row("600100", "同方股份", "t5", 45_000_000, 5_000_000), "CLOSE_PRICE": 9.80, "CHANGE_RATE": 10.01},
    ]
    buys = [
        _detail_row("t1", "002439", "启明星辰", "d1", "国泰海通证券股份有限公司杭州文一西路证券营业部", 73_000_000, 0),
        _detail_row("t1", "002439", "启明星辰", "d2", "中国中金财富证券有限公司湖南分公司", 35_000_000, 0),
        _detail_row("t2", "002212", "天融信", "d3", "华泰证券股份有限公司深圳彩田路证券营业部", 85_000_000, 0),
        _detail_row("t2", "002212", "天融信", "d4", "国新证券股份有限公司北京分公司", 20_000_000, 0),
        _detail_row("t3", "001309", "德明利", "d5", "中国中金财富证券有限公司湖南分公司", 220_000_000, 0),
        _detail_row("t3", "001309", "德明利", "d6", "华泰证券股份有限公司深圳彩田路证券营业部", 30_000_000, 0),
        _detail_row("t4", "301661", "猎奇智能", "d7", "华泰证券股份有限公司深圳彩田路证券营业部", 50_000_000, 0),
        _detail_row("t4", "301661", "猎奇智能", "d8", "华泰证券股份有限公司长沙湘江中路证券营业部", 30_000_000, 0),
        _detail_row("t5", "600100", "同方股份", "d9", "东方证券股份有限公司杭州龙井路证券营业部", 32_000_000, 0),
    ]
    sells = [
        _detail_row("t1", "002439", "启明星辰", "s1", "普通卖出营业部", 0, 10_000_000),
        _detail_row("t2", "002212", "天融信", "s2", "普通卖出营业部", 0, 15_000_000),
        _detail_row("t3", "001309", "德明利", "s3", "普通卖出营业部", 0, 10_000_000),
        _detail_row("t4", "301661", "猎奇智能", "s4", "普通卖出营业部", 0, 5_000_000),
        _detail_row("t5", "600100", "同方股份", "s5", "普通卖出营业部", 0, 5_000_000),
    ]
    eb_mock = {
        "东方证券杭州龙井路证券营业部": {"n_eff": 6.2, "post_mu": 0.0185, "tier": "eb_positive"},
    }
    st = lhb_seats.aggregate_lhb_seats("2026-12-28", summary, buys, sells, eb_seats=eb_mock)["strategy"]
    by_code = {p["code"]: p for p in st["picks"]}
    assert set(by_code) == {"002439", "002212", "600100"}
    assert "001309" not in by_code and "301661" not in by_code
    assert by_code["002439"]["caitian_mode"] == "caitian_m13"
    assert by_code["002439"]["caitian_sweet_spot"] is False
    assert by_code["002212"]["track"] == "彩田系单核重仓主导"
    assert by_code["002212"]["caitian_mode"] == "caitian_m2"
    assert by_code["002212"]["caitian_sweet_spot"] is True
    assert "002212" not in {c["code"] for c in st["caution_orange"]}
    assert by_code["600100"]["eb_positive"] is True
    assert by_code["600100"]["track"] == "路线B+·经验贝叶斯正期望"


def test_lhb_r3_blocks_overheated_r20_above_40pct_and_demotes_standalone_route_a_to_hold_green():
    summary = [
        # 1) 信号前20日已暴涨 +58% (>40% LHB-R3防透支红线)：不入空仓 picks，但仍可入 hold_green 持仓观察
        {**_summary_row("002100", "高位透支股", "t1", 90_000_000, 10_000_000), "CLOSE_PRICE": 14.20, "CHANGE_RATE": 10.0, "RCHANGE_20DC": 58.4},
        # 2) 信号前20日温和上涨 +18% (<=40%)：正常进入 picks
        {**_summary_row("002101", "温和主升股", "t2", 85_000_000, 10_000_000), "CLOSE_PRICE": 12.80, "CHANGE_RATE": 10.0, "RCHANGE_20DC": 18.2},
        # 3) 独立路线A（仅机构专用纯买 5000万，无格局游资/动态EB/彩田共振）：移出 picks，仅归入 hold_green
        {**_summary_row("600500", "纯机构股", "t3", 55_000_000, 10_000_000), "CLOSE_PRICE": 11.50, "CHANGE_RATE": 6.5, "RCHANGE_20DC": 12.0},
    ]
    buys = [
        _detail_row("t1", "002100", "高位透支股", "d1", "华泰证券股份有限公司深圳彩田路证券营业部", 60_000_000, 0),
        _detail_row("t1", "002100", "高位透支股", "d2", "华泰证券股份有限公司长沙湘江中路证券营业部", 30_000_000, 0),
        _detail_row("t2", "002101", "温和主升股", "d3", "华泰证券股份有限公司深圳彩田路证券营业部", 55_000_000, 0),
        _detail_row("t2", "002101", "温和主升股", "d4", "华泰证券股份有限公司长沙湘江中路证券营业部", 30_000_000, 0),
        _detail_row("t3", "600500", "纯机构股", "0", "机构专用", 55_000_000, 0),
    ]
    sells = [
        _detail_row("t1", "002100", "高位透支股", "s1", "普通卖出营业部", 0, 10_000_000),
        _detail_row("t2", "002101", "温和主升股", "s2", "普通卖出营业部", 0, 10_000_000),
        _detail_row("t3", "600500", "纯机构股", "s3", "普通卖出营业部", 0, 10_000_000),
    ]
    st = lhb_seats.aggregate_lhb_seats("2026-12-30", summary, buys, sells)["strategy"]
    pick_codes = [p["code"] for p in st["picks"]]
    assert pick_codes == ["002101"]
    assert st["picks"][0]["r20_pct"] == 18.2
    green_by_code = {g["code"]: g for g in st["hold_green"]}
    assert {"002100", "002101", "600500"} <= set(green_by_code)
    assert green_by_code["002100"]["overheated_r20"] is True
    assert "40%" in green_by_code["002100"]["reason"]


def test_caitian_v2_c2_institutional_handover_penetration_and_single_seat_heavy_exit():
    summary = [
        # 1) 12-28 启明星辰原型：杭州文一7302万 + 中金湖南3528万零卖出纯买1.083亿，卖方老机构卖出1.25亿致全榜净差 -8500万 -> C2中军换庄穿透进 picks!
        {**_summary_row("002439", "启明星辰", "t1", 115_000_000, 200_000_000), "CLOSE_PRICE": 17.60, "CHANGE_RATE": 1.15, "RCHANGE_20DC": 15.0},
        # 2) 12-31 启明星辰原型：单家彩田核心席位重仓清仓卖出 1.456亿（买仅36万） -> 触发 orange_caitian_exit 且 caitian_exit=True!
        {**_summary_row("002440", "单席清仓股", "t2", 40_000_000, 220_000_000), "CLOSE_PRICE": 22.82, "CHANGE_RATE": 3.50, "RCHANGE_20DC": 32.0},
    ]
    buys = [
        _detail_row("t1", "002439", "启明星辰", "d1", "国泰海通证券股份有限公司杭州文一西路证券营业部", 73_020_000, 0),
        _detail_row("t1", "002439", "启明星辰", "d2", "中国中金财富证券有限公司湖南分公司", 35_280_000, 0),
        _detail_row("t2", "002440", "单席清仓股", "d3", "普通接盘营业部", 40_000_000, 0),
    ]
    sells = [
        _detail_row("t1", "002439", "启明星辰", "0", "机构专用", 0, 125_000_000),
        _detail_row("t1", "002439", "启明星辰", "s1", "普通卖出营业部", 0, 75_000_000),
        _detail_row("t2", "002440", "单席清仓股", "s2", "中国中金财富证券有限公司湖南分公司", 360_000, 145_640_000),
        _detail_row("t2", "002440", "单席清仓股", "s3", "普通卖出营业部", 0, 74_360_000),
    ]
    st = lhb_seats.aggregate_lhb_seats("2026-12-31", summary, buys, sells)["strategy"]
    assert [p["code"] for p in st["picks"]] == ["002439"]
    assert st["picks"][0]["caitian_handover"] is True
    assert "中军换庄穿透" in st["picks"][0]["tag"]
    assert "C2中军换庄穿透" in st["picks"][0]["reason"]

    assert [c["code"] for c in st["caution_orange"]] == ["002440"]
    assert st["caution_orange"][0]["caitian_exit"] is True
    assert st["caution_orange"][0]["level"] == "orange_caitian_exit"
    assert st["counts"]["caitian_exit"] == 1





