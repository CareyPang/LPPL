import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from research.data import theme_catalyst as tc

CN = ZoneInfo("Asia/Shanghai")


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=CN)


def _item(i, when, title, codes=(), content="", level=""):
    return {
        "id": i,
        "ctime": int(_at(when).timestamp()),
        "title": title,
        "content": content,
        "level": level,
        "stock_list": [{"StockID": c, "name": "股" + c[-2:]} for c in codes],
    }


def test_expanded_negative_filter_catches_delay_fire_and_clarification():
    # 实盘曾漏网的真实利空：项目延期、厂房火情（即使未造成人员伤亡）、澄清无关系、减值、解禁
    assert tc.negative("格尔软件：将数据安全管理平台项目延期至2028年12月")
    assert tc.negative("长电科技：江阴厂区一厂房屋顶发生火情 未造成人员伤亡")
    assert tc.negative("某公司澄清：与华为鸿蒙无业务往来且尚未形成收入")
    assert tc.negative("某公司：预计计提商誉减值准备3亿元")
    assert tc.negative("某公司：3亿股限售股将于下周解禁")
    # 正文里藏利空也能拦住
    assert tc.negative("某公司公告项目进展", "经审慎评估，决定暂缓推进募投项目建设并推迟至明年")
    # 反向正向表达不被误杀
    assert not tc.negative("ST远智：撤销其他风险警示 12月25日起证券简称变更")
    assert not tc.negative("某公司：股东提前终止减持计划")
    assert not tc.negative("派斯林：签订约5.09亿元仓储自动化销售订单")
    assert not tc.negative("某公司：不存在应披露而未披露的重大事项")


def test_multi_stock_negative_only_blocks_targeted_stock_not_tape_recap():
    # 多只股票同框的真实公司利空只拦点名到的那一只
    hit_a = tc.multi_stock_negative("甲公司项目延期至2028年；乙公司中标5亿元大单", "", "甲公司", False)
    hit_b = tc.multi_stock_negative("甲公司项目延期至2028年；乙公司中标5亿元大单", "", "乙公司", False)
    assert hit_a == "延期" and hit_b == ""
    # 盘面复述（如“机器人概念震荡回落 丙触及跌停”）不按多股硬利空误杀
    assert tc.multi_stock_negative("机器人概念震荡回落 丙触及跌停", "", "丙", True) == ""


def test_classify_prioritizes_hard_positive_above_recap():
    pos = {"kinds": ["订单合同"], "news": [{"title": "派斯林：签订约5.09亿元销售订单"}], "solo": True, "neg": ""}
    recap = {"kinds": ["盘面异动"], "news": [{"title": "3D打印概念午后再度拉升 华曙高科20CM涨停"}], "solo": False, "neg": ""}
    neg = {"kinds": ["AI 机器人芯片"], "news": [{"title": "格尔软件：项目延期至2028年"}], "solo": True, "neg": "延期"}
    assert tc.classify_stock_catalyst(pos)[0] == "hard_positive"
    assert tc.classify_stock_catalyst(pos)[2] == 2
    assert tc.classify_stock_catalyst(recap) == ("recap", "C", 0)
    assert tc.classify_stock_catalyst(neg) == ("negative", "D", -1)


def test_sector_catalyst_detects_nuclear_and_maps_cgn_without_stock_list(tmp_path):
    # 模拟真实场景：国常会核准核电机组新闻完全没有 stock_list，仍精准识别核电 S/A 级催化并映射 000881 中广核技
    items = [
        _item(
            101,
            "2026-12-24T20:15:00",
            "国务院常务会议正式核准十台核电机组，加快核电常态化批量建设",
            codes=[],
            content="会议强调推进重大工程落地，带动千亿核能产业链投资。",
            level="A",
        ),
        _item(
            102,
            "2026-12-24T20:30:00",
            "国家能源局印发核能核电高质量发展实施方案",
            codes=[],
            level="B",
        ),
        # 盘面事后复述和利空应被通道 2 过滤
        _item(103, "2026-12-24T14:30:00", "核电板块午后拉升 掀涨停潮", codes=[]),
        _item(104, "2026-12-24T20:40:00", "某核电项目延期推迟并面临停产风险", codes=[]),
    ]
    cats = tc.detect_sector_catalysts(items, _at("2026-12-24T13:00:00"), _at("2026-12-24T22:00:00"))
    assert len(cats) == 1
    cat = cats[0]
    assert cat["theme_id"] == "nuclear" and cat["grade"] == "S" and cat["ceiling_score"] >= 72
    assert cat["n_news"] == 2 and cat["max_level"] == "A"

    # 严格 PIT 历史记忆：只读 date < asof 的历史涨停文件（2026-12-24 及以后不读）
    (tmp_path / "2026-12-20.json").write_text(
        json.dumps(
            {
                "limit_pools": {
                    "zt_rows": [
                        {"code": "000881", "streak": 2, "first_seal": "09:35:00", "reason": "核能核电+核污染防治"},
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "2026-12-24.json").write_text(
        json.dumps({"limit_pools": {"zt_rows": [{"code": "000777", "streak": 5, "first_seal": "09:25:00"}]}}),
        encoding="utf-8",
    )
    memory = tc.build_theme_memory(tmp_path, "2026-12-24")
    assert memory["000881"]["zt_days"] == 1 and memory["000881"]["early_seals"] == 1
    assert "000777" not in memory  # 严格 PIT：不读 asof 当天及未来

    concepts = tc.load_concepts()
    assert not concepts.empty
    scores = pd.DataFrame(
        {
            "date": "2026-12-24",
            "name": ["榕基软件", "中广核技", "中核科技"],
            "score": [0.250, 0.125, 0.125],
            "rank": [5, 18, 19],
            "style": ["断板", "近10日涨停过", "其他"],
        },
        index=pd.Index(["002474", "000881", "000777"], name="code"),
    )
    mapped = tc.map_sector_pioneers(cats, concepts, scores, memory=memory)
    assert len(mapped) == 1
    picks = mapped[0]["picks"]
    # 002474 仅带“核污染防治”标签，即使行情分最高也不应混入核电与可控核聚变池
    assert "002474" not in [p["code"] for p in picks]
    # 同首板行情分下，000881 凭借 PIT 历史早盘涨停记忆胜出
    assert picks[0]["code"] == "000881"
    assert set(picks[0]["matched_concepts"]) >= {"核能核电"}
    assert "核污染防治" not in picks[0]["matched_concepts"]
    assert picks[0]["memory_zt"] == 1 and picks[0]["memory_early"] == 1


def test_guobu_2027_splits_clean_home_auto_and_equip_without_fishery_pollution():
    items = [
        _item(
            201,
            "2026-12-29T20:10:00",
            "发改委、财政部印发2027年大规模设备更新和消费品以旧换新政策通知",
            codes=[],
            content="新增支持家庭清洁机器人、厨房燃气安防与北方煤改气燃气壁挂炉、住宅电梯更新与二次供水设施改造；新增直接购新新能源乘用车、新能源皮卡补贴。",
            level="A",
        ),
    ]
    cats = tc.detect_sector_catalysts(items, _at("2026-12-29T13:00:00"), _at("2026-12-29T22:00:00"))
    ids = {c["theme_id"] for c in cats}
    assert {"guobu_home", "guobu_auto", "equip_upgrade"} <= ids
    assert "consumption" not in ids
    concepts = tc.load_concepts()
    scores = pd.DataFrame(
        {
            "date": "2026-12-29",
            "name": ["东方海洋", "万和电气", "科沃斯", "比亚迪"],
            "score": [0.145, 0.012, 0.005, 0.001],
            "rank": [10, 1116, 2200, 2942],
            "style": ["断板", "其他", "其他", "其他"],
        },
        index=pd.Index(["002086", "002543", "603486", "002594"], name="code"),
    )
    mapped = {m["theme_id"]: m for m in tc.map_sector_pioneers(cats, concepts, scores)}
    home_codes = [p["code"] for p in mapped["guobu_home"]["picks"]]
    auto_codes = [p["code"] for p in mapped["guobu_auto"]["picks"]]
    assert "002543" in home_codes and "603486" in home_codes
    assert "002086" not in home_codes
    assert "002594" in auto_codes
