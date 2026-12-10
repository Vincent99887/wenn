"""家庭急救 / 外伤模块。

这是知识库原先的空白：食物、药品、内科症状都覆盖了，但"手指割破了""烫伤了"
这类最常见的居家意外没有入口，用户只能收到一句"我还答不好"。

设计上仍然是结构化条目：步骤（按顺序）、明确禁止的做法、必须就医的信号、对应科室。
"""

import json
import os

from . import nlu

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

with open(os.path.join(DATA_DIR, "firstaid.json"), "r", encoding="utf-8") as f:
    ENTRIES = json.load(f)

# 触发急救模块的信号词（要求与"求处理"的意图同现，避免误伤普通叙述）
INJURY_WORDS = ["伤", "血", "烫", "燎", "烧伤", "灼伤", "扭", "崴", "蜇", "咬", "割", "划", "喇",
                "夹", "砸", "撞", "碰", "压到", "压伤", "摔倒", "摔了", "劈", "裂了", "卡住", "卡喉",
                "噎", "异物", "包扎", "创可贴", "止血", "骨折", "脱臼", "消毒", "磕", "摔破", "蹭破"]

# 高优先级规则：部位 + 致伤方式。先于关键词匹配，
# 避免"头被门夹住"被归到"夹伤"条目而不是"头部外伤"。
PRIORITY_RULES = [
    (r"头.{0,8}(撞|磕|夹|砸|碰|摔)", "head"),
    (r"(撞|磕|夹|砸|碰).{0,4}(到头|脑袋)", "head"),
    (r"眼.{0,6}(进|溅|刺|扎|飞)", "eye"),
    (r"(烫|燎|烧伤).{0,6}(手|脚|胳膊|臂|腿|脸)", "burn"),
    (r"(猫|狗|仓鼠|老鼠|兔子).{0,4}(咬|抓|挠)", "animal"),
    (r"(手|脚|胳膊|臂|腿|膝|腕|踝|指|腰|背|肩).{0,6}(砸|撞|夹|碰|压|挤)", "crush"),
]

BY_ID = {e["id"]: e for e in ENTRIES}

ASK_WORDS = ["怎么", "如何", "处理", "办", "要不要", "严重", "需要", "能", "该", "？", "?"]


def _candidates():
    return [(e["name"], e["keywords"], e) for e in ENTRIES]


def looks_like_firstaid(text):
    """是否属于急救/外伤类提问。"""
    has_injury = any(w in text for w in INJURY_WORDS)
    has_ask = any(w in text for w in ASK_WORDS)
    return has_injury and has_ask


def match(text):
    """返回 (entry, 命中方式) 或 (None, None)。

    命中方式：priority（部位+致伤规则）/ exact（关键词）/ fuzzy（相似度兜底）
    """
    import re as _re
    for pattern, eid in PRIORITY_RULES:
        if _re.search(pattern, text) and eid in BY_ID:
            return BY_ID[eid], "priority"

    scored = []
    for e in ENTRIES:
        hits = [k for k in e["keywords"] if k in text]
        if hits:
            scored.append((sum(len(h) for h in hits) + len(hits) * 2, e))
    if scored:
        scored.sort(key=lambda x: -x[0])
        return scored[0][1], "exact"

    score, entry = nlu.best_fuzzy(text, _candidates())
    if entry:
        return entry, "fuzzy"
    return None, None


def answer(text):
    """返回 (text, panel, chips)。"""
    entry, how = match(text)
    if not entry:
        return generic(text)

    lines = [f"**{entry['name']}**", "", entry["intro"], "", "**按这个顺序做**："]
    for i, s in enumerate(entry["steps"], 1):
        lines.append(f"{i}. {s}")

    if entry.get("avoid"):
        lines.append("")
        lines.append("**别这么做**：")
        for a in entry["avoid"][:4]:
            lines.append("· " + a)

    if entry.get("see_doctor"):
        lines.append("")
        lines.append("**出现以下情况要就医**：")
        for s in entry["see_doctor"][:4]:
            lines.append("· " + s)

    rows = [
        {"k": "处理原则", "v": entry["intro"][:60]},
        {"k": "关键步骤", "v": entry["steps"][0][:40] + "…" if len(entry["steps"][0]) > 40 else entry["steps"][0]},
        {"k": "就医信号", "v": "；".join(entry["see_doctor"][:2])[:70]},
        {"k": "就诊科室", "v": entry.get("doctor_dept", "急诊科")},
    ]
    panel = {"title": entry["name"], "subtitle": "家庭急救处理",
             "rows": rows, "tags": ["急救", "外伤"]}
    chips = ["什么情况必须去急诊", "需要打破伤风吗", "伤口怎么换药"]

    if how == "fuzzy":
        lines.insert(0, "（我按最接近的情况理解，如果不对请纠正我）\n")

    return "\n".join(lines), panel, chips


def generic(text):
    """识别到"受伤"但没匹配到具体条目：给通用止血清洁流程并追问部位。"""
    body = ("看起来是受伤/出血的问题。在没有明确部位之前，先给一套通用处理流程，"
            "这些步骤对绝大多数小外伤都适用：\n\n"
            "1. **冲洗**：流动清水冲掉血迹和脏东西，看清伤口。\n"
            "2. **止血**：干净纱布直接压迫 10-15 分钟，不要反复掀开看，抬高患处。\n"
            "3. **消毒**：碘伏从伤口中心向外涂，不要用酒精直接冲。\n"
            "4. **包扎**：创可贴或无菌敷料覆盖，保持干燥。\n"
            "5. **观察**：24-48 小时内红肿热痛加重、有脓，要去医院。\n\n"
            "**这些情况别自己处理，直接就医**：喷溅状出血或压迫 15 分钟不止、伤口深到看见脂肪或肌肉、"
            "被生锈金属或动物致伤（要评估破伤风/狂犬疫苗）、面部或关节处伤口。")
    panel = {"title": "通用外伤处理", "subtitle": "冲洗 → 止血 → 消毒 → 包扎 → 观察",
             "rows": [{"k": "第 1 步", "v": "流动清水冲洗"},
                      {"k": "第 2 步", "v": "直接压迫止血 10-15 分钟"},
                      {"k": "第 3 步", "v": "碘伏消毒"},
                      {"k": "第 4 步", "v": "覆盖包扎、保持干燥"}],
             "tags": ["急救", "通用流程"]}
    chips = ["指甲劈了流血怎么办", "割伤了怎么处理", "烫伤怎么处理"]
    return body, panel, chips
