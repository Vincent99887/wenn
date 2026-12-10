"""用药模块：说明书检索、OTC/Rx 判定、购买建议与风险提示。"""

import json
import os

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

with open(os.path.join(DATA_DIR, "drugs.json"), "r", encoding="utf-8") as f:
    DRUGS = json.load(f)

ALIAS = {}
for d in DRUGS:
    for a in set(d["alias"] + [d["name"]]):
        ALIAS[a] = d
ALIAS_SORTED = sorted(ALIAS.keys(), key=len, reverse=True)

# 用户问"哪种药"时的泛化词（不指向具体药品）
GENERIC = ["感冒药", "退烧药", "止痛药", "消炎药", "抗生素", "止咳药", "胃药", "泻药", "安眠药"]

INTENT_WORDS = ["副作用", "不良反应", "用量", "怎么吃", "吃多少", "能不能吃", "可以吃吗",
                "禁忌", "说明书", "作用", "功效", "买", "处方", "OTC", "合用", "一起吃", "儿童能吃"]


def find_drugs(text):
    found = []
    for alias in ALIAS_SORTED:
        pos = text.find(alias)
        if pos >= 0:
            d = ALIAS[alias]
            if d["name"] not in [x["name"] for x in found]:
                found.append(d)
    return found


def trim(s, n=80):
    s = s.strip()
    return s if len(s) <= n else s[:n] + "…"


# 儿童明确禁忌/慎用的药物（必须显式提示，不能只藏在"禁用"里）
PEDIATRIC_RED = {
    "阿司匹林": "儿童及 18 岁以下青少年在病毒感染（如流感、水痘）期间禁用阿司匹林，可能诱发瑞氏综合征（可致命）。儿童退热请用对乙酰氨基酚或布洛芬的儿童剂型。",
    "左氧氟沙星": "18 岁以下未成年人禁用喹诺酮类药物（可能影响软骨发育），请改用儿科医生指定的替代药物。",
    "多潘立酮": "儿童使用多潘立酮需儿科医生严格评估，不建议家长自行给药，婴儿禁用。",
    "布洛芬": "6 个月以下婴儿使用布洛芬须遵医嘱；儿童按体重计算剂量（每次 5-10mg/kg）。",
    "对乙酰氨基酚": "儿童按体重计算（每次 10-15mg/kg），两次间隔不少于 4 小时；过量会造成严重肝损伤。",
}


def answer_drug(drug, text, special_groups=None):
    """单药回答：结构化 + 购买指引 + 提醒。"""
    otc = "🟢 OTC 非处方药" if drug["otc"] else "🔴 处方药（Rx）"
    lines = [f"**{drug['name']}**（{drug['category']}）　{otc}", ""]
    lines.append("**用于**：" + "；".join(drug["indications"]))
    lines.append("**成人常规用法**：" + drug["adult_dose"] + "（具体以药品说明书为准）")
    if drug.get("max_dose"):
        lines.append("**剂量上限**：" + drug["max_dose"])
    lines.append("**常见不良反应**：" + "；".join(drug["adverse"][:4]))
    if drug.get("contra"):
        lines.append("**禁用/慎用**：" + "；".join(drug["contra"][:4]))
    lines.append("")
    lines.append("**能不能自己买**：" + drug["purchase"])

    warn = []
    if not drug["otc"]:
        warn.append("这是处方药，不要凭经验自行购买服用；需要医生根据你的具体情况开具。")
    if drug.get("note"):
        warn.append(drug["note"])
    for grp in (special_groups or []):
        if grp == "儿童" and drug["name"] in PEDIATRIC_RED and any(
                k in text for k in ["孩子", "宝宝", "小孩", "儿童", "婴儿"]):
            continue  # 已有更精确的儿童禁忌提示，避免重复刷屏
        warn.append({
            "儿童": "如果是给儿童使用，必须先确认该药是否有儿童剂型并按体重计算剂量。",
            "孕产妇": "孕期/哺乳期使用前必须咨询医生，很多常见药在此阶段属于禁忌。",
            "老年人": "老年人使用建议从低剂量开始，并注意与正在服用的其他药物是否有冲突。",
            "慢性病": "你有慢性病或长期用药，需特别关注药物相互作用与肝肾功能影响。",
            "多药同服": "请把正在服用的所有药物（含中成药、保健品）一并告知医生或药师。",
        }.get(grp, ""))
    if any(k in text for k in ["孩子", "宝宝", "小孩", "儿童", "婴儿"]):
        warn.append(PEDIATRIC_RED.get(
            drug["name"],
            "儿童不是“缩小版成人”，剂量须按体重计算，请使用儿童剂型并遵医嘱。"))

    warn = [w for w in warn if w]
    if warn:
        lines.append("")
        for w in warn:
            lines.append("⚠ " + w)

    rows = [
        {"k": "类别", "v": drug["category"]},
        {"k": "处方属性", "v": "非处方药（OTC）" if drug["otc"] else "处方药（Rx）"},
        {"k": "适应症", "v": "；".join(drug["indications"])},
        {"k": "成人用量", "v": drug["adult_dose"]},
        {"k": "不良反应", "v": "；".join(drug["adverse"][:3])},
        {"k": "购买建议", "v": drug["purchase"]},
    ]
    panel = {"title": drug["name"], "subtitle": drug["category"],
             "rows": rows, "tags": ["OTC" if drug["otc"] else "处方药"]}

    chips = [f"{drug['name']}的副作用", "感冒可以吃抗生素吗", "这些药能一起吃吗"]
    return "\n".join(lines), panel, chips


def otc_table():
    """返回 OTC/处方药对照小结（用于“怎么看能不能自己买”这类问题）。"""
    otc = [d["name"] for d in DRUGS if d["otc"]]
    rx = [d["name"] for d in DRUGS if not d["otc"]]
    text = ("判断能不能自己买，核心看包装上的标识：\n"
            "· **OTC（红底/绿底“OTC”字样）**：可按说明书自行购买使用，但仍需注意禁忌与疗程。\n"
            "· **Rx（无 OTC 标识，标注“凭医师处方销售”）**：必须由医生开具处方，药店不得随意售卖。\n\n"
            f"本知识库中的非处方药示例：{'、'.join(otc[:12])} 等。\n"
            f"处方药示例：{'、'.join(rx[:10])} 等。\n\n"
            "即便是 OTC，出现以下情况也应先就医而不是自行用药：症状持续超过 1 周不缓解、反复发作、"
            "伴发热或体重下降、儿童/孕妇/老人、正在服用其他药物。")
    return text
