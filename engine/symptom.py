"""症状分诊模块：关键词匹配 → 常见相关情况 → 建议科室 → 自我照护 → 就医时机。

注意措辞：输出"可能相关的常见情况"，绝不下诊断结论。
"""

import json
import os
import re

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

with open(os.path.join(DATA_DIR, "symptoms.json"), "r", encoding="utf-8") as f:
    DATA = json.load(f)

PATTERNS = DATA["patterns"]
DEPTS = DATA["departments"]


def match_patterns(text, top=2):
    """按命中关键词数量与长度打分排序。"""
    scored = []
    for p in PATTERNS:
        hits = [k for k in p["keywords"] if k in text]
        if not hits:
            continue
        score = sum(len(k) for k in hits) + len(hits) * 2
        scored.append((score, hits, p))
    scored.sort(key=lambda x: -x[0])
    return scored[:top]


def parse_duration(text):
    """粗略识别病程，返回天数（识别不到返回 None）。"""
    m = re.search(r"(\d+|[一二两三四五六七八九十]+)\s*(天|日|周|星期|个月|月)", text)
    if not m:
        return None
    num = m.group(1)
    if not num.isdigit():
        cn = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7,
              "八": 8, "九": 9, "十": 10}
        n = cn.get(num, 1)
    else:
        n = int(num)
    unit = m.group(2)
    if unit in ("周", "星期"):
        return n * 7
    if unit in ("个月", "月"):
        return n * 30
    return n


def analyze(text):
    """返回 (text, panel, chips)。"""
    scored = match_patterns(text)
    duration = parse_duration(text)

    if not scored:
        lines = ["我没能准确识别出你说的症状。可以试着这样描述：",
                 "· 哪里不舒服（部位）+ 什么感觉（痛/胀/痒/晕）+ 多久了 + 有没有伴随症状",
                 "例如：\"右下腹隐痛两天，按压更痛，有点恶心\"。",
                 "",
                 "如果症状明显、进展快，或你不确定，直接去**全科医学科/急诊科**面诊是最稳妥的选择。"]
        return "\n".join(lines), None, ["头痛怎么办", "胃不舒服", "发烧了怎么处理"]

    # 结论：取前 1-2 个可能方向
    names = [p["name"] for _, _, p in scored]
    main = scored[0][2]

    lines = ["从你描述的情况看，**可能与以下常见情况相关**（这只是线索，不是诊断）："]
    for i, (score, hits, p) in enumerate(scored, 1):
        lines.append(f"{i}. **{p['name']}**　依据：{'、'.join(hits[:4])}")

    lines.append("")
    lines.append(f"**建议就诊科室**：{main['dept']}")

    advice = main["advice"]
    if advice:
        lines.append("")
        lines.append("**可以先这样处理**：")
        for a in advice[:4]:
            lines.append("· " + a)

    # 就医时机
    lines.append("")
    has_fever = any(k in text for k in ["发烧", "发热", "体温", "度", "烧"])
    if duration and duration >= 3 and has_fever:
        lines.append(f"**就医时机**：发热已持续约 {duration} 天，建议今天或明天就去就诊（查血常规等），"
                     "不要继续自行吃退烧药观察——退热只压症状，不解决病因。")
    elif duration and duration >= 7:
        lines.append(f"**就医时机**：症状已持续约 {duration} 天仍未缓解，建议本周内就诊，不要继续自行观察或用药。")
    elif duration and duration <= 2:
        lines.append(f"**就医时机**：病程约 {duration} 天，可先按上面的方式观察 2-3 天；若加重或出现新症状，及时就诊。")
    else:
        lines.append("**就医时机**：观察 2-3 天无好转，或症状加重、出现发热/持续疼痛/精神变差，请及时就诊。")

    lines.append("")
    lines.append("**出现以下任一情况，请立即急诊，不要等待**：胸痛或胸闷压迫感、呼吸困难、意识改变或抽搐、"
                 "突发剧烈头痛、呕血黑便、无法缓解的剧烈腹痛、单侧肢体无力或言语不清。")

    panel = {
        "title": "症状分诊结果",
        "subtitle": "建议科室：" + main["dept"],
        "rows": [
            {"k": "可能的常见情况", "v": "；".join(names)},
            {"k": "建议科室", "v": main["dept"]},
            {"k": "病程", "v": f"约 {duration} 天" if duration else "未提及"},
            {"k": "危险信号", "v": "未识别到红旗症状"},
        ],
        "tags": ["分诊", "非诊断"],
        "level": "info",
    }
    chips = ["这个需要做什么检查", f"{main['dept']}挂什么号", "什么情况必须去急诊"]
    return "\n".join(lines), panel, chips
