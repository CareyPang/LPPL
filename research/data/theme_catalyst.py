"""事件驱动极性过滤与行业/政策大题材首板映射引擎（严格 PIT，不构成买入建议）。

负责解决事件预测里的两类核心问题：
1. 极性把关：扩充利空黑名单（覆盖延期、火情/事故、停产、解禁、减值、诉讼、澄清等），
   检查标题与正文，分离“硬利好”与“盘面异动复述”，并支持可选 LLM 语义复核（无 Key 时完全离线运行）。
2. 通道 2（行业/政策级催化 → 首板先锋映射）：不再丢弃财联社未直接点名个股的宏观/行业重磅电报，
   按四维天花板评分筛选 S/A/B 级大题材，结合 PIT 概念成分表、历史涨停题材记忆库（严格 < asof）
   和信号日首板池分数，输出可观察的首板弹性先锋名单与次日 09:25 竞价领涨确认框架。
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import requests

CN = ZoneInfo("Asia/Shanghai")
SH_SZ = re.compile(r"^(?:sh60|sz00|sz30|sh68)\d{4}$")

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONCEPTS = ROOT / "data" / "market" / "concept_members.csv"

# 反向说法（出现这些短语时先剥离，避免把“撤销风险警示”“终止减持”误判为利空）。
# 注意：绝不剥离“未造成人员伤亡”前面的“火情/火灾/爆炸”等真实安全事故词。
NEG_SKIP = re.compile(
    r"撤销(?:其他|退市)?风险警示|(?:终止|完成|完毕|届满)(?:本次|实施)?减持|"
    r"减持(?:计划|股份)?(?:实施|期限|时间)?(?:提前)?(?:终止|完成|完毕|届满)|"
    r"不存在(?:应披露而未披露|重大|违规|资金占用|担保|影响)[^，。；\s]*|"
    r"未发生(?:重大)?(?:变化|不利)|未涉及(?:违法|违规|诉讼|仲裁|退市)"
)

# 强利空词（覆盖终止、延期、事故、减值、诉讼、解禁、澄清、监管、减持、亏损等）
NEG_RE = re.compile(
    r"终止|立案|处罚|退市|风险警示|冻结|查封|轮候冻结|未通过|未获|减持|预亏|亏损|下修|"
    r"问询函|监管函|警示函|被调查|留置|违规|失败|取消|跌停|下滑|下降|预减|被执行|破产|被起诉|"
    r"延期|推迟|暂缓|延后|失火|火情|火灾|爆炸|安全事故|停产|停工|限产|减产|"
    r"商誉减值|计提减值|资产减值|违约|逾期|解禁|澄清|无业务往来|无直接关系|尚未形成收入|"
    r"不涉及[^，。；\s]{1,12}业务|未签署[^，。；\s]{0,8}(?:协议|合同)|不及预期|低于预期|"
    r"停牌核查|异动核查|驳回|撤回申请|放弃收购|放弃参股|诉讼|仲裁|索赔|司法拍卖"
)

# 仅限“非盘面复述”的公司级硬利空词（多只股票电报中若精准落到某只股票的短句里也拦截）
HARD_COMPANY_NEG_RE = re.compile(
    r"终止(?:发行|收购|重组|合作|上市)|立案|处罚|退市|风险警示|冻结|查封|未通过|未获|"
    r"减持|预亏|亏损|下修|问询函|监管函|警示函|被调查|留置|违规|被执行|破产|被起诉|"
    r"延期|推迟|暂缓|失火|火情|火灾|爆炸|安全事故|停产|停工|商誉减值|计提减值|违约|逾期|"
    r"解禁|澄清|不及预期|停牌核查|驳回|撤回申请"
)

# 盘面事后复述（非新鲜催化）
RECAP_RE = re.compile(
    r"涨停|封板|连板|拉升|大涨|走强|异动|活跃|震荡回落|冲高回落|跳水|领涨|领跌|"
    r"上演.{0,4}地天板|20CM涨停|直线拉升|午后拉升|盘中拉升|掀起涨停潮"
)

# 核心硬催化类别（进入 tier=2 优先排序；常规回购增持/一般合作降为 tier=1 避免挤占大单/重组/政策/热门主线名额）
CORE_POSITIVE_KINDS = frozenset({"订单合同", "并购重组", "业绩", "涨价", "获批", "政策", "AI 机器人芯片"})
SOFT_POSITIVE_KINDS = frozenset({"回购增持", "合作"})
# 向后兼容别名
POSITIVE_KINDS = CORE_POSITIVE_KINDS | SOFT_POSITIVE_KINDS

# 强硬利好短语（标题/正文命中后提升催化等级）
HARD_POSITIVE_RE = re.compile(
    r"重大合同|中标|大额订单|签订.{0,12}(?:订单|合同)|控制权变更|实控人变更|重大资产重组|"
    r"借壳|要约收购|业绩大增|扭亏为盈|预增.{0,6}[5-9]\d%|预增.{0,6}\d{3}%|超预期|"
    r"正式核准|核准批复|获批上市|获得.{0,8}注册证|正式开工|印发.{0,12}(?:方案|规划|意见|指南)|"
    r"首台套|重大突破|战略合作|大股东.{0,6}增持|拟.{0,8}亿元.{0,6}回购"
)

# 09:25 竞价确认窗口（+1.5% ~ +7.5% 为资金有效表态且非一字买不到的观察区间）
AUCTION_OPEN_WINDOW = (1.5, 7.5)
AUCTION_OVERHEAT_PCT = 7.5
AUCTION_ONEWORD_PCT = 9.5
AUCTION_WEAK_PCT = -1.5

# 行业/政策大题材词库 → 精确对应 data/market/concept_members.csv 中的概念名称
THEME_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "nuclear",
        "name": "核电与可控核聚变",
        "pattern": r"核电|核电机组|核能|可控核聚变|核聚变|人造太阳|核燃料|核技术应用|中广核|中核集团",
        # 严格剔除“核污染防治”，避免仅沾环保/海关监测软件标签的非核电股混入核电与核聚变池
        "concepts": ("核能核电", "可控核聚变"),
        "mega_scale": True,
    },
    {
        "id": "yajiang_hydro",
        "name": "雅江/重大水电工程",
        "pattern": r"雅鲁藏布江|雅下水电|雅江水电|重大水电|超级水电|藏电外送|水电工程核准",
        "concepts": ("雅下水电概念", "水利建设", "民爆概念"),
        "mega_scale": True,
    },
    {
        "id": "guobu_home",
        "name": "国补·清洁机器人与厨卫适老",
        "pattern": (
            r"清洁机器人|扫地机器人|擦窗机器人|壁挂炉|燃气安防|燃烧器具|煤改气|"
            r"适老化改造|节水.{0,6}改造|以旧换新.{0,24}(?:家居|厨卫|清洁|适老|壁挂炉|燃气)"
        ),
        "concepts": ("智能家居", "空气能热泵", "净水概念", "节能环保", "养老概念"),
        "mega_scale": True,
    },
    {
        "id": "guobu_auto",
        "name": "国补·新能源车购新与以旧换新",
        "pattern": r"新能源乘用车|新能源皮卡|汽车以旧换新|汽车.{0,8}(?:报废更新|置换更新|直接购新)|货车.{0,6}新能源替代",
        "concepts": ("新能源车", "汽车整车", "华为汽车", "汽车拆解"),
        "mega_scale": True,
    },
    {
        "id": "equip_upgrade",
        "name": "大规模设备更新·电梯与市政环保",
        "pattern": r"大规模设备更新|住宅电梯|老旧小区加装电梯|二次供水|生态环境监测|两新.{0,12}(?:政策|通知|设备更新)",
        "concepts": ("节能环保", "智慧城市", "交运设备", "机器人概念"),
        "mega_scale": True,
    },
    {
        "id": "consumption",
        "name": "大消费与零售提振",
        "pattern": r"提振消费|促消费|扩大内需|消费券|首发经济|冰雪经济|免税政策|餐饮消费|新消费|零售提振",
        # 剔除宽泛的“预制菜概念/文娱消费”，避免水产、造纸等沾边股在消费政策出台时挤占前排
        "concepts": ("新消费", "新零售", "零售概念", "内贸流通", "免税概念", "旅游酒店"),
        "mega_scale": True,
    },
    {
        "id": "huawei_harmony",
        "name": "华为鸿蒙与昇腾生态",
        "pattern": r"鸿蒙|HarmonyOS|纯血鸿蒙|昇腾|海思|欧拉|鲲鹏|华为开发者大会|华为.{0,6}(?:发布|突破|生态)",
        "concepts": ("鸿蒙概念", "华为昇腾", "华为海思", "华为欧拉", "华为鲲鹏", "华为概念"),
        "mega_scale": True,
    },
    {
        "id": "humanoid_robot",
        "name": "人形机器人与具身智能",
        "pattern": r"人形机器人|具身智能|灵巧手|物理AI|机器人标准|丝杠|减速器.{0,8}机器人|Optimus|宇树|优必选",
        "concepts": ("人形机器人", "机器人执行器", "机器人概念", "物理AI"),
        "mega_scale": True,
    },
    {
        "id": "compute_optical",
        "name": "国产算力与高速光通信",
        "pattern": r"算力|智算中心|AIDC|算力券|东数西算|光模块|CPO|800G|1\.6T|液冷服务器|超节点",
        "concepts": ("算力概念", "算力租赁", "智算中心（AIDC）", "光通信模块", "CPO概念", "液冷服务器"),
        "mega_scale": True,
    },
    {
        "id": "semiconductor",
        "name": "半导体与自主可控",
        "pattern": r"半导体|光刻机|光刻胶|国产芯片|存储芯片|HBM|第三代半导体|先进封装|晶圆厂|集成电路.{0,6}(?:政策|基金|突破)",
        "concepts": ("半导体概念", "第三代半导体", "光刻机", "光刻胶", "存储芯片", "AI芯片"),
        "mega_scale": True,
    },
    {
        "id": "low_altitude",
        "name": "低空经济",
        "pattern": r"低空经济|eVTOL|飞行汽车|通航|低空空域|低空基础设施|无人机.{0,6}(?:物流|适航|批复)",
        "concepts": ("低空经济",),
        "mega_scale": True,
    },
    {
        "id": "commercial_space",
        "name": "商业航天与卫星互联网",
        "pattern": r"商业航天|卫星互联网|低轨卫星|星链|千帆星座|可回收火箭|航天发射|商业火箭",
        "concepts": ("商业航天", "卫星互联网", "卫星导航", "航天航空"),
        "mega_scale": True,
    },
    {
        "id": "quantum",
        "name": "量子科技与后量子密码",
        "pattern": r"量子计算|量子通信|量子科技|后量子密码|抗量子|量子比特",
        "concepts": ("量子科技",),
        "mega_scale": False,
    },
    {
        "id": "solid_battery",
        "name": "固态电池与新型储能",
        "pattern": r"固态电池|全固态|硫化物电解质|凝聚态电池|新型储能|构网型储能",
        "concepts": ("固态电池", "储能概念"),
        "mega_scale": True,
    },
    {
        "id": "ai_app",
        "name": "AI 应用与智能体",
        "pattern": r"AI智能体|AI Agent|大模型.{0,6}(?:发布|升级|突破)|多模态|AI眼镜|AI手机|AIPC|Sora|DeepSeek",
        "concepts": ("AI应用", "AI智能体", "AIGC概念", "多模态AI", "AI眼镜", "AI手机", "AIPC"),
        "mega_scale": True,
    },
    {
        "id": "data_xinchuang",
        "name": "信创与数据要素",
        "pattern": r"信创|国产替代.{0,6}(?:软件|系统)|数据要素|数据局|公共数据|数据安全法|数据确权",
        "concepts": ("信创", "数据要素", "数据安全", "数据确权"),
        "mega_scale": False,
    },
    {
        "id": "ai_medical",
        "name": "AI 医疗与创新药械",
        "pattern": r"AI医疗|AI制药|医疗设备更新|创新药.{0,6}(?:支持|医保|获批)|脑机接口",
        "concepts": ("AI制药（医疗）", "创新医疗服务", "智能医疗", "脑机接口", "医疗器械概念"),
        "mega_scale": False,
    },
    {
        "id": "defense",
        "name": "军工与国防安全",
        "pattern": r"国防预算|军工订单|新型战机|军贸|无人作战|航母|军工重组",
        "concepts": ("军工", "航天航空"),
        "mega_scale": False,
    },
    {
        "id": "grid_power",
        "name": "特高压与绿色电力",
        "pattern": r"特高压|新型电力系统|电网投资|绿电直连|虚拟电厂|电力体制改革",
        "concepts": ("智能电网", "电网概念", "绿色电力"),
        "mega_scale": True,
    },
    {
        "id": "rare_earth_6g",
        "name": "稀土永磁与 6G/超导",
        "pattern": r"稀土.{0,6}(?:配额|出口管制|涨价|整合)|6G.{0,6}(?:标准|试验|推进)|室温超导|高温超导",
        "concepts": ("稀土永磁", "6G概念", "超导概念"),
        "mega_scale": False,
    },
)

THEME_COMPILED = tuple({**t, "re": re.compile(t["pattern"], re.IGNORECASE)} for t in THEME_CATALOG)

AUTHORITY_HIGH_RE = re.compile(
    r"国务院|国常会|中央政治局|中央经济工作会议|中央财经委|两会|十五五|发改委|国家能源局|"
    r"工信部|财政部|商务部|央行|证监会|国资委|九部门|多部门|联合印发|新华社"
)
AUTHORITY_MID_RE = re.compile(r"省政府|市政府|部委|行业协会|白皮书|标准体系|工作会议|实施方案")
SCALE_HIGH_RE = re.compile(
    r"万亿|千亿|百亿|重大工程|国家战略|全国性|全面推广|全产业链|底座|大规模|十台|批量核准|常态化核准"
)
NOVELTY_HIGH_RE = re.compile(
    r"正式核准|获批|核准|正式开工|首次|首发|突破|正式印发|重磅|超预期|加速|大幅提高|新政|落地|中标|量产"
)
RUMOR_RE = re.compile(r"传闻|小作文|市场传言|网传|据悉未证实|分析师认为|券商研报|机构称")

AUCTION_RULE_TEXT = (
    "次日 09:25 竞价高开 +2%~+6% 且居映射池前 2，或 09:30–09:45 首波放量领涨（剔除一字无量不可买）；"
    "渠道 2 尚未回测，仅作前瞻观察留存，不构成买入建议。"
)


def negative_reason(title: str, content: str = "") -> str:
    """检查标题与正文是否含利空信号，返回命中的短语（无利空返回空字符串）。"""
    for raw in (title, content):
        if not raw:
            continue
        cleaned = NEG_SKIP.sub("", str(raw))
        m = NEG_RE.search(cleaned)
        if m:
            return m.group(0)
    return ""


def negative(title: str, content: str = "") -> bool:
    """标题或正文是否含利空关键词（向后兼容原单参调用）。"""
    return bool(negative_reason(title, content))


def multi_stock_negative(title: str, content: str, stock_name: str, is_recap: bool) -> str:
    """多只股票同被点名时，只对非盘面复述的“公司级硬利空”做精确归因，避免误杀无关同框股。"""
    if is_recap or not stock_name:
        return ""
    text = f"{title} {content}"
    cleaned = NEG_SKIP.sub("", text)
    if not HARD_COMPANY_NEG_RE.search(cleaned):
        return ""
    # 按句拆分，仅当该股票名与硬利空出现在同一子句里时拦截
    clauses = re.split(r"[。；;！!\n]+", cleaned)
    for clause in clauses:
        if stock_name in clause:
            m = HARD_COMPANY_NEG_RE.search(clause)
            if m:
                return m.group(0)
    return ""


def is_recap_text(title: str, content: str = "") -> bool:
    """是否为纯盘面异动/涨停潮事后复述，而非新鲜基本面/政策催化。"""
    text = f"{title} {content}"
    if HARD_POSITIVE_RE.search(text):
        return False
    return bool(RECAP_RE.search(title or content[:60]))


def classify_stock_catalyst(info: dict[str, Any]) -> tuple[str, str, int]:
    """给定单只股票汇总后的 news/kinds/neg，输出 (polarity, grade, priority_tier)。

    priority_tier 用于同类行情打分前的催化分层：
      2 = hard_positive（核心硬催化：并购重组/订单合同/业绩/涨价/获批/政策/AI芯片 或命中强硬利好短语）
      1 = neutral（一般公告、常规回购增持/合作等中性或弱催化，不挤占核心硬催化名额）
      0 = recap（纯盘面异动复述，降权防止挤占硬利好名额）
     -1 = negative（利空拦截）
    """
    if info.get("neg"):
        return "negative", "D", -1
    kinds = set(info.get("kinds") or [])
    news_list = info.get("news") or []
    has_core_kind = bool(kinds & CORE_POSITIVE_KINDS)
    has_soft_kind = bool(kinds & SOFT_POSITIVE_KINDS)
    titles = " ".join(str(n.get("title") or "") for n in news_list)
    has_hard_pos = bool(HARD_POSITIVE_RE.search(titles))
    only_recap = bool(news_list) and all(is_recap_text(str(n.get("title") or "")) for n in news_list)
    if has_hard_pos:
        grade = "A" if info.get("solo") or len(kinds & CORE_POSITIVE_KINDS) >= 2 else "B"
        return "hard_positive", grade, 2
    if has_core_kind and not only_recap:
        grade = "B" if info.get("solo") or len(kinds & CORE_POSITIVE_KINDS) >= 2 else "C"
        return "hard_positive", grade, 2
    if only_recap or (kinds == {"盘面异动"}):
        return "recap", "C", 0
    if has_soft_kind:
        return "neutral", "C", 1
    return "neutral", "C", 1


def catalyst_rank_bonus(info: dict[str, Any], style: str = "") -> float:
    """通道 1 同层内的催化质量加权（加到首板行情分上用于排序，不改变原始行情分字段）。"""
    pol, grade, tier = classify_stock_catalyst(info)
    if tier < 0:
        return -1.0
    kinds = set(info.get("kinds") or [])
    bonus = 0.0
    if pol == "hard_positive":
        bonus += {"A": 0.04, "B": 0.02, "C": 0.005}.get(grade, 0.0)
        if info.get("solo"):
            bonus += 0.015
        if len(kinds & CORE_POSITIVE_KINDS) >= 2:
            bonus += 0.015
    if "融资" in kinds or "异动澄清" in kinds:
        bonus -= 0.02
    if style in ("断板", "炸板", "近10日涨停过"):
        bonus += 0.01
    return round(bonus, 5)


def classify_auction(open_pct: float | None) -> str:
    """按 09:25 集合竞价开盘涨幅划分执行门控标签（单位：%）。"""
    if open_pct is None or pd.isna(open_pct):
        return ""
    val = float(open_pct)
    if val >= AUCTION_ONEWORD_PCT:
        return "一字买不到"
    if val > AUCTION_OVERHEAT_PCT:
        return "高开过热"
    if val >= AUCTION_OPEN_WINDOW[0]:
        return "竞价通过"
    if val >= AUCTION_WEAK_PCT:
        return "平开观望"
    return "低开走弱"


def verify_polarity_llm(
    stocks: dict[str, dict[str, Any]],
    session: requests.Session | None = None,
    timeout: int = 20,
) -> dict[str, dict[str, Any]]:
    """可选的 DeepSeek 语义极性复核：仅在环境变量 DEEPSEEK_API_KEY 存在时启用。

    只复核尚未被正则拦截的候选股标题，识别隐性利空（如“尚未产生收入”“合作终止风险”
    “无实质业务往来”等），任何超时或异常一律安全降级到规则结果，不阻塞发布。
    """
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key or not stocks:
        return stocks
    targets = [(c, info) for c, info in stocks.items() if not info.get("neg") and info.get("news")][:30]
    if not targets:
        return stocks
    lines = []
    for code, info in targets:
        t = " | ".join(str(n.get("title") or "")[:70] for n in (info.get("news") or [])[-2:])
        lines.append(f"{code} {info.get('name', '')}: {t}")
    prompt = (
        "你是A股短线事件风控审查员。请逐条判断以下股票关联电报的真实极性，只输出严格 JSON 数组，"
        '每项格式：{"code":"6位代码","polarity":"hard_positive|neutral|recap|negative","grade":"S|A|B|C|D","reason":"不超过15字"}。'
        "凡是项目延期、澄清无直接关系、事故火情、减持、亏损、问询处罚、解禁、终止合作、不及预期一律判 negative；"
        "凡是单纯复述盘中拉升/涨停潮一律判 recap；只有实打实大单/重组/获批/强政策/业绩暴增/实质增持回购才判 hard_positive。\n"
        + "\n".join(lines)
    )
    base_url = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
    model = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")
    http = session or requests
    try:
        resp = http.post(
            f"{base_url}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "temperature": 0.0,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=timeout,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        m = re.search(r"\[.*\]", content, re.S)
        if not m:
            return stocks
        verdicts = json.loads(m.group(0))
        for item in verdicts:
            code = str(item.get("code") or "").strip()
            if code not in stocks:
                continue
            pol = str(item.get("polarity") or "").strip()
            reason = str(item.get("reason") or "").strip()[:40]
            grade = str(item.get("grade") or "").strip()
            if pol == "negative":
                stocks[code]["neg"] = reason or (stocks[code]["news"][-1]["title"][:50] if stocks[code]["news"] else "LLM判为利空")
                stocks[code]["polarity"] = "negative"
                stocks[code]["grade"] = "D"
                stocks[code]["llm_verified"] = True
            elif pol in ("hard_positive", "neutral", "recap"):
                stocks[code]["polarity"] = pol
                if grade in ("S", "A", "B", "C"):
                    stocks[code]["grade"] = grade
                stocks[code]["llm_verified"] = True
    except Exception:
        return stocks
    return stocks


def score_sector_headline(title: str, content: str, level: str = "") -> dict[str, int]:
    """对单条行业/政策催化电报做四维天花板打分（0–100）。"""
    text = f"{title} {content}"
    # 1. 政策层级与权威度 (0-30)
    if AUTHORITY_HIGH_RE.search(text):
        authority = 26
    elif AUTHORITY_MID_RE.search(text):
        authority = 16
    elif RUMOR_RE.search(text):
        authority = 4
    else:
        authority = 11
    if str(level).upper() == "A":
        authority = min(30, authority + 6)
    elif str(level).upper() == "B":
        authority = min(30, authority + 3)

    # 2. 市场容量与想象空间 (0-30)
    scale = 26 if SCALE_HIGH_RE.search(text) else 15
    if RUMOR_RE.search(text):
        scale = min(scale, 10)

    # 3. 首次性与硬催化词 (0-25)
    hits = len(set(NOVELTY_HIGH_RE.findall(text)))
    novelty = min(25, 8 + hits * 6) if hits else 6

    return {"authority": authority, "scale": scale, "novelty": novelty}


def detect_sector_catalysts(
    items: list[dict[str, Any]],
    since: datetime,
    until: datetime,
    min_score: int = 42,
) -> list[dict[str, Any]]:
    """通道 2：扫描窗口内全部电报（含未点名个股的政策/行业新闻），识别 S/A/B 级大题材催化。"""
    grouped: dict[str, dict[str, Any]] = {}
    seen_ids: set[Any] = set()
    for item in sorted(items, key=lambda x: int(x.get("ctime") or 0)):
        item_id = item.get("id")
        if item_id in seen_ids:
            continue
        stamp = datetime.fromtimestamp(int(item.get("ctime") or 0), CN)
        if not (since <= stamp < until):
            continue
        seen_ids.add(item_id)
        content = str(item.get("content") or "")
        title = str(item.get("title") or "") or content[:50]
        text = f"{title} {content}"
        # 剔除利空与纯盘面事后复述（如“XX概念午后拉升涨停潮”）
        if negative(title) or is_recap_text(title, content):
            continue
        level = str(item.get("level") or "")
        raw_stocks = [
            s["StockID"][2:]
            for s in (item.get("stock_list") or [])
            if SH_SZ.fullmatch(str(s.get("StockID") or ""))
        ]
        # 若单条消息只点名了一只股票且完全没有权威/行业词，属于个股公告而非行业大题材
        is_macro_or_sector = (len(raw_stocks) != 1) or bool(AUTHORITY_HIGH_RE.search(text) or SCALE_HIGH_RE.search(text))
        if not is_macro_or_sector:
            continue
        dims = score_sector_headline(title, content, level)
        for theme in THEME_COMPILED:
            if not theme["re"].search(text):
                continue
            tid = theme["id"]
            mega_bonus = 4 if theme["mega_scale"] else 0
            entry = grouped.setdefault(
                tid,
                {
                    "theme_id": tid,
                    "theme_name": theme["name"],
                    "concepts": list(theme["concepts"]),
                    "authority": 0,
                    "scale": 0,
                    "novelty": 0,
                    "mega_bonus": mega_bonus,
                    "news": [],
                    "direct_codes": set(),
                    "max_level": "",
                },
            )
            entry["authority"] = max(entry["authority"], dims["authority"])
            entry["scale"] = max(entry["scale"], min(30, dims["scale"] + mega_bonus))
            entry["novelty"] = max(entry["novelty"], dims["novelty"])
            if str(level).upper() == "A" or (str(level).upper() == "B" and entry["max_level"] != "A"):
                entry["max_level"] = str(level).upper()
            entry["direct_codes"].update(raw_stocks)
            entry["news"].append(
                {
                    "id": str(item_id),
                    "time": stamp.strftime("%Y-%m-%d %H:%M"),
                    "level": str(level).upper() or None,
                    "title": title[:90],
                }
            )

    catalysts: list[dict[str, Any]] = []
    for entry in grouped.values():
        n_news = len(entry["news"])
        resonance = min(15, 5 + (n_news - 1) * 5)
        ceiling = min(100, entry["authority"] + entry["scale"] + entry["novelty"] + resonance)
        if ceiling < min_score:
            continue
        grade = "S" if ceiling >= 72 else "A" if ceiling >= 55 else "B"
        catalysts.append(
            {
                "theme_id": entry["theme_id"],
                "theme_name": entry["theme_name"],
                "concepts": entry["concepts"],
                "grade": grade,
                "ceiling_score": int(ceiling),
                "axes": {
                    "authority": int(entry["authority"]),
                    "scale": int(entry["scale"]),
                    "novelty": int(entry["novelty"]),
                    "resonance": int(resonance),
                },
                "n_news": n_news,
                "max_level": entry["max_level"] or None,
                "direct_codes": sorted(entry["direct_codes"]),
                "news": entry["news"][-4:],
            }
        )
    catalysts.sort(key=lambda c: (-c["ceiling_score"], -c["n_news"], c["theme_id"]))
    return catalysts[:5]


def build_theme_memory(market_dir: Path | None, asof: str) -> dict[str, dict[str, Any]]:
    """严格 PIT（仅读 date < asof 的历史盘后快照），统计每只股票的历史涨停辨识度记忆。"""
    if not market_dir or not market_dir.is_dir():
        return {}
    memory: dict[str, dict[str, Any]] = {}
    for path in sorted(market_dir.glob("20*.json")):
        day = path.stem
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or day >= asof:
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        zt_rows = ((payload.get("limit_pools") or {}).get("zt_rows")) or []
        for r in zt_rows:
            code = str(r.get("code") or "").strip()
            if not re.fullmatch(r"\d{6}", code):
                continue
            rec = memory.setdefault(
                code,
                {"zt_days": 0, "max_streak": 0, "early_seals": 0, "tags": set()},
            )
            rec["zt_days"] += 1
            rec["max_streak"] = max(rec["max_streak"], int(r.get("streak") or 1))
            first_seal = str(r.get("first_seal") or "")
            if first_seal and first_seal <= "10:00:00":
                rec["early_seals"] += 1
            for tag in str(r.get("reason") or "").split("+"):
                tag = tag.strip()
                if tag:
                    rec["tags"].add(tag)
    return memory


def load_concepts(path: Path | None = None) -> pd.DataFrame:
    target = path or DEFAULT_CONCEPTS
    if not target.is_file():
        return pd.DataFrame(columns=["concept", "code", "snapshot"])
    df = pd.read_csv(target, dtype=str)
    if not {"concept", "code"} <= set(df.columns):
        return pd.DataFrame(columns=["concept", "code", "snapshot"])
    return df[["concept", "code"]].dropna().drop_duplicates()


def map_sector_pioneers(
    catalysts: list[dict[str, Any]],
    concepts: pd.DataFrame,
    scores: pd.DataFrame | None,
    memory: dict[str, dict[str, Any]] | None = None,
    quotes: dict[str, dict[str, Any]] | None = None,
    max_per_theme: int = 6,
) -> list[dict[str, Any]]:
    """将 S/A/B 级行业/政策催化映射到信号日首板池，按行情分 + 题材历史记忆 + 概念纯度排序。"""
    if not catalysts or concepts.empty or scores is None or scores.empty:
        return []
    mem = memory or {}
    out: list[dict[str, Any]] = []
    for cat in catalysts:
        matched = concepts[concepts["concept"].isin(cat["concepts"])]
        if matched.empty:
            continue
        code_concepts = matched.groupby("code")["concept"].apply(list).to_dict()
        direct_set = set(cat.get("direct_codes") or [])
        candidates = []
        for code, c_list in code_concepts.items():
            if code not in scores.index:
                continue
            q = None if quotes is None else quotes.get(code)
            if quotes is not None and (q is None or q.get("limited")):
                continue
            s = scores.loc[code]
            base_score = float(s["score"])
            rec = mem.get(code)
            zt_hist = int(rec["zt_days"]) if rec else 0
            early_hist = int(rec["early_seals"]) if rec else 0
            max_streak_hist = int(rec["max_streak"]) if rec else 0
            # 透明、可复现的综合排序分：以首板行情分为主，叠加概念纯度与 PIT 历史涨停记忆
            purity_bonus = min(0.03, 0.015 * (len(c_list) - 1))
            memory_bonus = min(0.06, 0.015 * zt_hist + 0.01 * early_hist)
            direct_bonus = 0.025 if code in direct_set else 0.0
            rank_score = round(base_score + purity_bonus + memory_bonus + direct_bonus, 5)
            candidates.append(
                {
                    "code": code,
                    "name": str(s["name"]),
                    "score": round(base_score, 5),
                    "rank_score": rank_score,
                    "score_rank": int(s["rank"]),
                    "style": None if pd.isna(s["style"]) else str(s["style"]),
                    "matched_concepts": sorted(c_list),
                    "direct_mention": code in direct_set,
                    "memory_zt": zt_hist,
                    "memory_max_streak": max_streak_hist,
                    "memory_early": early_hist,
                    "ref_pct": round(float(q["pct"]), 2) if q else None,
                    "limited": None,
                    "touched": None,
                    "pct": None,
                    "open_pct": None,
                    "miss": None,
                }
            )
        candidates.sort(key=lambda x: (-x["rank_score"], -x["score"], x["code"]))
        picks = candidates[:max_per_theme]
        if not picks:
            continue
        out.append(
            {
                **{k: cat[k] for k in ("theme_id", "theme_name", "concepts", "grade", "ceiling_score", "axes", "n_news", "max_level", "news")},
                "pool_total": len(candidates),
                "auction_rule": AUCTION_RULE_TEXT,
                "picks": picks,
            }
        )
    return out
