"""就医去向模块：按科室与病情，给"该去哪类医院"的分层建议。

设计原则（很重要）：
  1. 不编造医院信息。库里的数据是"示例"，每条都标了来源说明，团队可自行替换成
     官方名单（卫健委发布的医院等级评审结果）。
  2. 不做"一家医院"的硬推荐，而是分层：
     常见病首诊 → 就近二级医院；疑难重症 → 三甲；特定人群 → 专科。
  3. 危重情况不推医院，直接急诊/120——这条优先级高于一切推荐。
"""

import json
import os
import re

from . import symptom

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

with open(os.path.join(DATA_DIR, "hospitals.json"), "r", encoding="utf-8") as f:
    HOSPITALS = json.load(f)

DEFAULT_CITY = "郑州"

# 科室 -> 更适合的医院类型关键词
SPECIAL_HINT = {
    "儿科": "儿童", "妇产科": "妇产", "肿瘤科": "肿瘤", "血液科": "肿瘤",
    "骨科": "骨科", "康复科": "骨科", "运动医学科": "骨科",
    "中医内科": "中医", "针灸科": "中医",
}

CITY_RE = re.compile(r"(北京|上海|广州|深圳|郑州|开封|洛阳|新乡|焦作|许昌|漯河|南阳|信阳|周口|驻马店|安阳|平顶山|商丘|濮阳|三门峡|鹤壁)")

LEVEL_WEIGHT = {"三级甲等": 3, "三级乙等": 2, "二级甲等": 2, "二级乙等": 1, "一级": 0}


def detect_city(text):
    m = CITY_RE.search(text)
    return m.group(1) if m else DEFAULT_CITY


CHILD_WORDS = ["孩子", "儿童", "宝宝", "小孩", "婴儿", "幼儿", "儿子", "女儿"]
PREGNANT_WORDS = ["怀孕", "孕妇", "孕期", "备孕", "产后", "哺乳"]


def detect_dept(text):
    """先判断特殊人群（儿童/孕产），再看症状模式，最后看科室关键词。"""
    if any(w in text for w in CHILD_WORDS):
        return "儿科", ""
    if any(w in text for w in PREGNANT_WORDS):
        return "妇产科", ""

    pats = symptom.match_patterns(text, top=1)
    dept_text = pats[0][2]["dept"] if pats else ""
    if dept_text:
        return dept_text.split("/")[0].strip(), (pats[0][2]["name"] if pats else "")
    for k in ("儿科", "妇产科", "骨科", "眼科", "口腔科", "皮肤科", "耳鼻咽喉科",
              "神经内科", "心血管内科", "消化内科", "呼吸内科", "肿瘤科"):
        if k in text:
            return k, ""
    return "", ""


SEVERE_WORDS = ["剧烈", "突然", "持续加重", "高烧不退", "昏迷", "抽搐", "出血不止",
                "呼吸困难", "剧烈头痛", "疼得受不了", "不能动"]


def _score(h, dept, city):
    s = 0
    if h["city"] == city:
        s += 10
    if dept and dept in h["depts"]:
        s += 8
    for key, hint in SPECIAL_HINT.items():
        if dept.startswith(key[:2]) and hint in h["type"]:
            s += 6
    if h["type"] == "综合":
        s += 2
    s += LEVEL_WEIGHT.get(h["level"], 1)
    return s


def recommend(text):
    """分层推荐：就近首诊 → 三甲综合 → 专科。返回 (text, panel, chips)。"""
    city = detect_city(text)
    dept, condition = detect_dept(text)
    pool = [h for h in HOSPITALS if h["city"] == city]
    severe = any(w in text for w in SEVERE_WORDS)

    lines = []
    if condition:
        lines.append(f"从你的描述看，可能和 **{condition}** 相关，建议挂 **{dept or '相应专科'}**。")
    elif dept:
        lines.append(f"建议就诊科室：**{dept}**。")
    else:
        lines.append("你还没说具体症状，我先按「怎么选医院」给你一套判断标准。")

    if not pool:
        lines += ["", f"目前医院库里没有 **{city}** 的数据（示例库只覆盖郑州）。", "",
                  "**自己查更准的办法**：",
                  f"· 地图 App 搜「{city} 三甲医院」，按距离排序",
                  f"· 微信/支付宝搜「{city} 预约挂号」，能直接看到可挂号的医院和科室",
                  "· 常见病先去社区卫生服务中心或二级医院，别一上来就挤三甲",
                  "· 夜间或病情急，直接去最近的**急诊**，不要先查医院"]
        return "\n".join(lines), None, ["什么情况必须去急诊", "挂错科了怎么办"]

    # 分层：就近首诊 / 三甲综合 / 专科
    near = [h for h in pool if "二级" in h["level"] or "较近" in h["note"]]
    tertiary = [h for h in pool if h["level"].startswith("三级甲等") and h["type"] == "综合"]
    special = [h for h in pool if h["type"] != "综合" and (not dept or dept in h["depts"])]

    near.sort(key=lambda h: -_score(h, dept, city))
    tertiary.sort(key=lambda h: -_score(h, dept, city))
    special.sort(key=lambda h: -_score(h, dept, city))

    lines.append("")
    lines.append("**第一层：就近首诊**（常见病、症状不重，先来这里最省时间）")
    pick = near[:1] or tertiary[:1]
    for h in pick:
        lines.append(f"· **{h['name']}**（{h['level']}·{h['type']}）— {h['note']}")

    lines.append("")
    lines.append("**第二层：需要进一步检查 or 症状较重时**（综合三甲）")
    for h in tertiary[:2]:
        lines.append(f"· **{h['name']}**（{h['level']}）— {h['note']}")

    if special:
        lines.append("")
        label = "**第三层：这类问题直接去专科**"
        lines.append(label)
        for h in special[:2]:
            lines.append(f"· **{h['name']}**（{h['type']}）— {h['note']}")

    if severe:
        lines += ["", "⚠ 你描述的症状偏重，**不要按上面分层慢慢挑**，直接去最近的急诊，或拨打 120。"]

    lines += ["", "**挂号与就诊提示**：",
              "· 三甲医院门诊量大，尽量提前 1-3 天在公众号/APP 预约，现场号很难挂",
              "· 发热、腹泻等传染病症状先去**发热门诊/肠道门诊**，不要直接进普通门诊",
              "· 夜间、节假日只能走**急诊**，急诊按病情分级，不是先到先看",
              "· 带上身份证、医保卡、既往病历和正在吃的药（或药盒照片）"]

    rows = [{"k": "建议科室", "v": dept or "全科医学科（先初诊）"},
            {"k": "首诊建议", "v": "常见病先去二级/社区，复杂再往上转"}]
    for h in (pick + tertiary[:1])[:2]:
        rows.append({"k": h["name"], "v": f"{h['level']}·{h['type']}"})
    rows.append({"k": "数据说明", "v": "示例数据，请以当地卫健委公布的医院等级为准"})

    panel = {"title": "就医去向建议", "subtitle": f"{city} · 按病情分层推荐",
             "rows": rows, "tags": ["就医指引", "非广告"]}
    chips = ["什么情况必须去急诊", "挂错科了怎么办", "医保怎么用"]
    return "\n".join(lines), panel, chips
