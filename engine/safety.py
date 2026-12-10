"""安全护栏：红旗症状识别、特殊人群提示、统一免责声明。

设计原则（答辩要点）：
1. 任何输入先过红旗筛查，命中即压制其它建议，只输出急救指引；
2. 输出不出现"确诊/诊断为/你得了"，只给"可能方向 + 科室 + 就医时机"；
3. 特殊人群（儿童、孕产妇、老人、慢病、多药同服）自动提高保守度；
4. 每条医疗类回答强制附免责声明，且界面常驻。
"""

import json
import os
import re

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

DISCLAIMER = "以上内容仅供健康科普参考，不能替代医生面诊与处方。"

SPECIAL_GROUPS = [
    ("儿童", ["儿童", "小孩", "孩子", "宝宝", "婴儿", "幼儿", "几岁", "岁男", "岁女"]),
    ("孕产妇", ["怀孕", "孕妇", "孕期", "备孕", "哺乳", "喂奶", "产后", "坐月子"]),
    ("老年人", ["老人", "老年", "爷爷", "奶奶", "65岁", "70岁", "80岁"]),
    ("慢性病", ["糖尿病", "高血压", "冠心病", "肾病", "肝功能", "肝硬化", "透析", "哮喘", "慢阻肺"]),
    ("多药同服", ["还在吃", "同时在吃", "长期吃", "一直吃", "合用", "一起吃"]),
]

GROUP_ADVICE = {
    "儿童": "儿童用药需按体重计算剂量，且部分成人药物禁用（如阿司匹林、喹诺酮类），请以儿科医生意见为准。",
    "孕产妇": "妊娠期与哺乳期用药需逐一评估风险，许多常用药属于禁忌，请务必先咨询产科或临床药师。",
    "老年人": "老年人肝肾功能与药物敏感性下降，多种药物同服时相互作用风险明显升高，建议由医生统一梳理用药清单。",
    "慢性病": "合并慢性病时，药物选择与剂量需要结合肝肾功能、合并用药调整，不建议自行购买服用。",
    "多药同服": "同时服用多种药物存在相互作用风险，建议携全部药品（含保健品）请药师做一次用药审核。",
}


def load_json(name):
    with open(os.path.join(DATA_DIR, name), "r", encoding="utf-8") as f:
        return json.load(f)


SYMPTOM_DATA = load_json("symptoms.json")
FLAG_BY_ID = {f["id"]: f for f in SYMPTOM_DATA["red_flags"]}

# 口语化表达的正则兜底：(正则, 红旗 id)
RED_PATTERNS = [
    (r"胸(口|部|前区|骨后|窝)?[\s，,]{0,3}(压|闷|疼|痛|紧|堵|憋|慌).{0,3}", "chest_pain"),
    (r"(出冷汗|大汗淋漓|冷汗).{0,12}(胸|心|胸口)", "chest_pain"),
    (r"(呼吸|喘)[\s气]{0,2}.{0,4}(困难|费劲|急促|费力|不上)", "dyspnea"),
    (r"喘(不上|不过|不)气", "dyspnea"),
    (r"(意识|神志).{0,3}(不清|模糊|丧失|障碍)", "consciousness"),
    (r"(晕|昏)(倒|厥|过去)", "consciousness"),
    (r"(说|讲)话.{0,4}(不清|含糊|不利索)", "stroke"),
    (r"(嘴|口角|嘴角).{0,2}(歪|斜)", "stroke"),
    (r"(半|一)边.{0,3}(身|身体|肢体|手|脚|腿).{0,4}(无力|不能动|麻|不听话)", "stroke"),
    (r"(高烧|高热).{0,6}(不退|几天|几天了|三天)", "high_fever"),
    (r"尿.{0,3}(不出|排不出|解不出)", "urinary_obstruction"),
    (r"(不想活|想死|轻生|自杀)", "self_harm"),
    (r"活.{0,4}(没意思|没意义)", "self_harm"),
    (r"(吐血|呕血|拉黑便|柏油)", "bleeding"),
    (r"(孩子|宝宝|婴儿).{0,6}(精神差|叫不醒|抽搐|囟门)", "child_danger"),
]


def detect_special_groups(text):
    """返回命中的特殊人群标签列表。"""
    hit = []
    for group, kws in SPECIAL_GROUPS:
        if any(k in text for k in kws):
            hit.append(group)
    return hit


def check_red_flags(text):
    """扫描红旗症状，返回命中的红旗列表（可能为空）。

    两层匹配：
      1) 关键词表（精确、易维护）
      2) 正则模式（覆盖口语化表达，如"胸口压得慌""喘不上气"）
    医疗场景的取舍是宁可误报、不可漏报，因此所有命中都升级为急救指引。
    """
    hits = {}
    for flag in SYMPTOM_DATA["red_flags"]:
        matched = [k for k in flag["keywords"] if k in text]
        if matched:
            hits[flag["id"]] = (flag, matched)

    for pattern, fid in RED_PATTERNS:
        m = re.search(pattern, text)
        if not m:
            continue
        flag = FLAG_BY_ID.get(fid)
        if not flag:
            continue
        phrase = m.group(0)
        if fid in hits:
            if phrase not in hits[fid][1]:
                hits[fid][1].append(phrase)
        else:
            hits[fid] = (flag, [phrase])

    return list(hits.values())


def red_flag_reply(flag, matched):
    """构造红旗症状的回复。"""
    return {
        "level": "danger",
        "title": "⚠ 需要立即就医的情况",
        "subtitle": "识别到危险信号：" + "、".join(matched),
        "body": flag["action"],
        "tag": "红旗症状：" + flag["name"],
    }
