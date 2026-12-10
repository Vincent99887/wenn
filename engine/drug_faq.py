"""用药通用原则知识库（FAQ）。

补的是这样一个洞：用户问的往往不是某个具体药（"布洛芬"），而是**一类药或一条原则**
（"癌症能吃止痛药吗""抗生素能停吗""吃药能喝酒吗"）。
这类问题在具体药品库里查不到，但恰恰是风险最高、最需要说清楚的。

所以单独建一层：按类别的用药原则，条目里带"不能做什么"和"什么时候必须就医"。
"""

import json
import os

from . import nlu

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

with open(os.path.join(DATA_DIR, "drug_faq.json"), "r", encoding="utf-8") as f:
    FAQ = json.load(f)


def _cands():
    return [(e["title"], e["keywords"], e) for e in FAQ]


# 语境优先规则：疾病/人群语境比"药名类别"更能决定该答哪条。
# 例如"癌症能吃止痛药吗"——命中"止痛药"是表象，真正该答的是癌痛原则。
CONTEXT_RULES = [
    (("癌", "肿瘤", "化疗", "放疗", "癌痛"), "cancer_pain"),
    (("孕", "怀孕", "孕期", "哺乳", "喂奶", "备孕", "坐月子"), "pregnancy_med"),
    (("儿童用药", "孩子吃药", "宝宝吃药", "小孩吃药", "儿童剂量", "孩子能"), "child_med"),
    (("老人", "老年", "多种药", "同服"), "polypharmacy"),
    (("酒", "喝酒", "饮酒", "酒精"), "alcohol"),
    (("漏服", "忘记吃", "忘了吃", "补服"), "missed_dose"),
    (("抗生素", "消炎药", "头孢", "抗菌"), "antibiotics"),
    (("感冒药", "复方感冒"), "cold_med"),
    (("激素", "糖皮质激素"), "steroid"),
    (("保健品", "中成药", "中药"), "supplement"),
]


def match(text):
    """返回 (entry, 命中关键词列表) 或 (None, [])。"""
    for kws, eid in CONTEXT_RULES:
        if any(k in text for k in kws):
            for e in FAQ:
                if e["id"] == eid:
                    return e, [k for k in kws if k in text]

    best = None
    for e in FAQ:
        hits = [k for k in e["keywords"] if k in text]
        if not hits:
            continue
        score = sum(len(h) for h in hits) + len(hits) * 2
        if best is None or score > best[0]:
            best = (score, e, hits)
    if best:
        return best[1], best[2]

    # 相似度兜底（阈值较高，避免误吞别的模块的问题）
    score, entry = nlu.best_fuzzy(text, _cands(), threshold=0.45)
    if entry:
        return entry, []
    return None, []


def answer(entry):
    lines = [f"**{entry['title']}**", "", entry["lead"]]
    if entry.get("points"):
        lines.append("")
        for p in entry["points"]:
            lines.append("· " + p)
    if entry.get("warn"):
        lines.append("")
        lines.append("**要注意的**：")
        for w in entry["warn"]:
            lines.append("· " + w)
    if entry.get("see_doctor"):
        lines.append("")
        lines.append("**出现这些情况要就医**：")
        for s in entry["see_doctor"][:3]:
            lines.append("· " + s)

    rows = [
        {"k": "核心原则", "v": entry["lead"][:48]},
        {"k": "类别", "v": entry["title"]},
    ]
    if entry.get("dept"):
        rows.append({"k": "就诊科室", "v": entry["dept"]})
    if entry.get("see_doctor"):
        rows.append({"k": "就医信号", "v": "；".join(entry["see_doctor"][:2])[:60]})

    panel = {"title": entry["title"], "subtitle": "用药原则", "rows": rows, "tags": ["用药安全"]}
    chips = ["布洛芬有什么副作用", "这些药能一起吃吗", "吃药期间能喝酒吗"]
    return "\n".join(lines), panel, chips
