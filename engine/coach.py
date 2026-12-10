"""减脂/配餐模块：身体档案 → 能量需求 → 三餐方案 → 当日摄入统计。

计算依据（可在文档中引用）：
  BMI = 体重(kg) / 身高(m)^2
  基础代谢 BMR（Mifflin-St Jeor）：
    男 = 10×体重 + 6.25×身高 − 5×年龄 + 5
    女 = 10×体重 + 6.25×身高 − 5×年龄 − 161
  每日总消耗 TDEE = BMR × 活动系数（久坐 1.2 / 轻活动 1.375 / 中活动 1.55）
  减脂目标热量 = TDEE − 400，且不低于 BMR×1.1 与安全下限（女 1200 / 男 1500 kcal）
"""

import re

from . import food as food_mod

CN_NUM = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6,
          "七": 7, "八": 8, "九": 9, "十": 10}

ACTIVITY = {"久坐": 1.2, "轻活动": 1.375, "中活动": 1.55, "高活动": 1.725}


def _num(s):
    s = s.strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return float(s)
    return float(CN_NUM.get(s, 0))


def parse_profile(text):
    """从自然语言中抽取身体档案字段，返回 dict（只含识别到的字段）。"""
    p = {}
    m = re.search(r"身高\s*(\d{2,3}(?:\.\d)?)\s*(?:cm|厘米|公分)?", text)
    if m:
        p["height"] = float(m.group(1))
    m = re.search(r"体重\s*(\d{2,3}(?:\.\d)?)\s*(?:kg|公斤|千克|斤)?", text)
    if m:
        p["weight"] = float(m.group(1))
    m = re.search(r"(\d{1,2})\s*(?:岁|周岁)", text)
    if m:
        p["age"] = int(m.group(1))
    if re.search(r"我是(?:个)?男|男生|男性|男，", text):
        p["sex"] = "male"
    if re.search(r"我是(?:个)?女|女生|女性|女，", text):
        p["sex"] = "female"
    if re.search(r"减脂|减肥|瘦|掉秤|控体重", text):
        p["goal"] = "cut"
    elif re.search(r"增肌|长肌肉|变壮", text):
        p["goal"] = "bulk"
    elif re.search(r"保持|维持", text):
        p["goal"] = "keep"
    # 兼容 "170 80 男 30岁" 这类连写（只在没有显式字段时兜底）
    if "height" not in p and "weight" not in p:
        m = re.search(r"(\d{3})\s*(?:cm|厘米)?\s*(\d{2,3})\s*(?:kg|公斤|斤)?", text)
        if m:
            p["height"], p["weight"] = float(m.group(1)), float(m.group(2))
    return p


def bmi(weight, height_cm):
    h = height_cm / 100.0
    return round(weight / (h * h), 1)


def bmi_label(v):
    if v < 18.5:
        return "偏瘦"
    if v < 24:
        return "正常"
    if v < 28:
        return "超重"
    return "肥胖"


def bmr(weight, height_cm, age, sex):
    base = 10 * weight + 6.25 * height_cm - 5 * age
    return base + (5 if sex == "male" else -161)


def target_kcal(profile):
    weight = profile.get("weight")
    height = profile.get("height")
    age = profile.get("age", 25)
    sex = profile.get("sex", "female")
    if not weight or not height:
        return None
    b = bmr(weight, height, age, sex)
    tdee = b * ACTIVITY["轻活动"]
    goal = profile.get("goal", "cut")
    if goal == "cut":
        t = tdee - 400
    elif goal == "bulk":
        t = tdee + 300
    else:
        t = tdee
    floor = max(b * 1.1, 1200 if sex == "female" else 1500)
    return round(max(t, floor))


def profile_reply(profile, session):
    """档案确认 + 结论。"""
    if not profile.get("weight") or not profile.get("height"):
        return None
    w, h = profile["weight"], profile["height"]
    v = bmi(w, h)
    t = target_kcal(profile)
    b = bmr(w, h, profile.get("age", 25), profile.get("sex", "female"))
    tdee = round(b * ACTIVITY["轻活动"])
    lines = [f"已记录：身高 {h:g}cm、体重 {w:g}kg"
             + (f"、{profile['age']} 岁" if profile.get("age") else "")
             + ("、男性" if profile.get("sex") == "male" else ("、女性" if profile.get("sex") == "female" else "")),
             "",
             f"**BMI = {v}**，属于「{bmi_label(v)}」范围。",
             f"估算基础代谢约 **{round(b)} kcal/天**，日常轻活动总消耗约 **{tdee} kcal/天**。",
             f"按你的目标，建议每日摄入控制在 **{t} kcal** 左右；蛋白质建议 **{round(w * 1.4)}g/天**"
             "（减脂期保肌肉的关键）。"]
    if v >= 28:
        lines.append("BMI 已达肥胖范围，建议同步到内分泌科或营养门诊做一次评估，排查代谢问题后再定方案。")
    elif v < 18.5:
        lines.append("BMI 偏低，不建议继续减重，先评估是否存在营养不足或基础疾病。")
    lines.append("")
    lines.append("接下来你可以直接问我\"这一顿吃什么\"，或者告诉我\"我吃了两碗米饭和一份宫保鸡丁\"，我帮你记账。")
    panel = {
        "title": "身体档案",
        "subtitle": "BMI " + str(v) + " · " + bmi_label(v),
        "rows": [
            {"k": "身高 / 体重", "v": f"{h:g} cm / {w:g} kg"},
            {"k": "BMI", "v": f"{v}（{bmi_label(v)}）"},
            {"k": "基础代谢", "v": f"{round(b)} kcal"},
            {"k": "每日总消耗", "v": f"{tdee} kcal"},
            {"k": "建议摄入", "v": f"{t} kcal"},
            {"k": "蛋白质目标", "v": f"{round(w * 1.4)} g"},
        ],
        "tags": ["档案"],
    }
    return "\n".join(lines), panel


# 三餐模板：按“主食 + 蛋白 + 蔬菜 + 油脂”的结构，克数会按目标热量微调
TEMPLATES = {
    "早餐": [("燕麦片（干）", 50, "主食"), ("鸡蛋（全蛋）", 100, "蛋白质"),
             ("牛奶（全脂）", 250, "蛋白质")],
    "午餐": [("米饭（熟）", 150, "主食"), ("鸡胸肉", 120, "蛋白质"),
             ("西兰花", 150, "蔬菜"), ("橄榄油", 8, "油脂")],
    "晚餐": [("红薯", 150, "主食"), ("虾（基围虾）", 120, "蛋白质"),
             ("菠菜", 150, "蔬菜"), ("橄榄油", 6, "油脂")],
    "加餐": [("苹果", 200, "水果")],
}
SHARE = {"早餐": 0.30, "午餐": 0.40, "晚餐": 0.30}

# 可替换食材池：用户说"换一个"时从同类里换，保证结构不变
POOL = {
    "主食": ["米饭（熟）", "糙米饭（熟）", "红薯", "玉米（鲜）", "藜麦（熟）", "意大利面（煮）", "全麦面包", "紫薯"],
    "蛋白质": ["鸡胸肉", "牛肉（瘦）", "虾（基围虾）", "北豆腐", "鸡蛋（全蛋）", "三文鱼", "鸡腿肉（去皮）"],
    "蔬菜": ["西兰花", "菠菜", "生菜", "青椒", "鲜蘑菇", "豆角", "冬瓜", "苦瓜"],
    "水果": ["苹果", "蓝莓", "橙子", "猕猴桃", "草莓"],
}


def _lookup(name):
    for f in food_mod.FOODS:
        if f["name"] == name:
            return f
    return None


def meal_plan(plan_kcal, weights=None, variety=False):
    """生成三餐方案；weights 为可选 {食物名: 克数} 覆盖；variety=True 时换同类食材。"""
    weights = weights or {}
    out_lines = []
    total = 0.0
    meals_detail = []
    for meal, share in SHARE.items():
        budget = plan_kcal * share
        items = []
        for name, grams, tag in TEMPLATES[meal]:
            g = weights.get(name, grams)
            f = _lookup(name)
            if not f:
                continue
            items.append([f, float(g), tag])
        # 换一个：同结构换食材
        if variety:
            import random
            for it in items:
                pool = POOL.get(it[2])
                if not pool:
                    continue
                cand = random.choice([n for n in pool if n != it[0]["name"]] or pool)
                nf = _lookup(cand)
                if nf:
                    it[0] = nf
        # 用主食吸收差额，让本餐接近预算
        cur = sum(food_mod.kcal_of(f, g) for f, g, _ in items)
        staple = next((it for it in items if it[2] == "主食"), None)
        if staple and staple[0]["kcal"] > 0:
            delta_g = (budget - cur) / (staple[0]["kcal"] / 100.0)
            new_g = max(40.0, min(300.0, staple[1] + delta_g))
            staple[1] = round(new_g / 5) * 5
        meal_kcal = sum(food_mod.kcal_of(f, g) for f, g, _ in items)
        total += meal_kcal
        meals_detail.append((meal, budget, meal_kcal, items))
        out_lines.append(f"**{meal}**（约 {meal_kcal:g} kcal）")
        for f, g, _ in items:
            out_lines.append(f"· {f['name']} {g:g}g　{food_mod.kcal_of(f, g):g} kcal")
        out_lines.append("")

    gap = plan_kcal - total
    out_lines.append(f"全天合计约 **{total:g} kcal**，目标 {plan_kcal:g} kcal。")
    if gap > 150:
        out_lines.append("")
        out_lines.append(f"**下午加餐**（约 {gap:g} kcal 的余量）：无糖酸奶 150g + 蓝莓 100g，"
                         "或无糖豆浆 250ml + 一小把坚果（15g）。")
        out_lines.append("把热量吃够比一味少吃更重要——长期吃太少会掉肌肉、掉代谢，也更容易暴食。")
    out_lines.append("")
    out_lines.append("**执行要点**：烹调油全天控制在 25-30g；蔬菜每天 300-500g；主食优先杂粮；"
                     "蛋白质分散到三餐，每餐 20-30g；饮水 1.5-2L。")
    panel = {
        "title": "今日配餐方案",
        "subtitle": f"目标 {plan_kcal:g} kcal",
        "rows": [{"k": m, "v": f"{mk:g} kcal"} for m, _b, mk, _it in meals_detail]
                + ([{"k": "加餐余量", "v": f"{gap:g} kcal"}] if gap > 150 else []),
        "tags": ["配餐"],
    }
    return "\n".join(out_lines), panel
