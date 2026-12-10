"""食物热量模块：别名检索、份量换算、单条食物卡片、替代建议。"""

import os
import re

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

import json

with open(os.path.join(DATA_DIR, "foods.json"), "r", encoding="utf-8") as f:
    FOODS = json.load(f)

# 别名索引：别名/正名 -> 食物对象（长别名优先，避免"米饭"命中"糙米饭"）
ALIAS_INDEX = {}
for f in FOODS:
    for a in set(f["alias"] + [f["name"]]):
        ALIAS_INDEX[a] = f
ALIAS_SORTED = sorted(ALIAS_INDEX.keys(), key=len, reverse=True)

CN_NUM = {"半": 0.5, "一": 1, "两": 2, "俩": 2, "二": 2, "三": 3, "四": 4, "五": 5,
          "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}

WEIGHT_UNITS = {"克": 1, "g": 1, "毫升": 1, "ml": 1, "千克": 1000, "kg": 1000, "斤": 500, "两": 50}

UNIT_RE = r"(千克|kg|克|g|斤|两|毫升|ml|个|碗|杯|片|根|块|份|袋|瓶|罐|勺|把|只|盒|条|颗)"
QTY_RE = re.compile(r"(\d+(?:\.\d+)?|[一二两三四五六七八九十半]+)\s*" + UNIT_RE + r"?")


def cn_to_num(s):
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return float(s)
    if s in CN_NUM:
        return CN_NUM[s]
    # 十X / X十 / X十Y
    total = 0
    if "十" in s:
        parts = s.split("十")
        tens = CN_NUM.get(parts[0], 1) if parts[0] else 1
        ones = CN_NUM.get(parts[1], 0) if len(parts) > 1 and parts[1] else 0
        total = tens * 10 + ones
        return float(total)
    for ch in s:
        total += CN_NUM.get(ch, 0)
    return float(total) if total else None


def find_foods(text):
    """返回 [(food, alias, pos)]，同一食物只取一次，按出现顺序。"""
    found, used = [], set()
    for alias in ALIAS_SORTED:
        if len(alias) < 2 and alias not in ("梨", "藕"):
            continue
        pos = text.find(alias)
        if pos >= 0:
            f = ALIAS_INDEX[alias]
            if f["name"] in used:
                continue
            # 短别名被更长别名包含时跳过（如"米饭"在"糙米饭"中）
            overlap = False
            for _, a2, p2 in found:
                if p2 <= pos and pos + len(alias) <= p2 + len(a2):
                    overlap = True
                    break
            if overlap:
                continue
            used.add(f["name"])
            found.append((f, alias, pos))
    found.sort(key=lambda x: x[2])
    return found


def parse_portion(text, food, alias, pos):
    """在食物名附近解析份量，返回 (克数, 份量描述)，解析不到返回 (None, None)。

    关键：取"离食物名最近"的数量词，否则"两碗米饭和一份宫保鸡丁"里的
    "两碗"会被错误地套到宫保鸡丁上。
    """
    window = text[max(0, pos - 18): pos + len(alias) + 12]
    best = None
    best_dist = 10 ** 9
    for m in QTY_RE.finditer(window):
        # 数量词必须在食物名之前或紧随其后
        end_in_text = max(0, pos - 18) + m.end()
        if end_in_text > pos + len(alias) + 3:
            continue
        dist = abs(end_in_text - pos)
        if dist < best_dist:
            q = cn_to_num(m.group(1))
            if q is None:
                continue
            best_dist = dist
            best = (q, m.group(2) or "克", m.group(1))
    if not best:
        return None, None
    q, unit, raw = best
    if unit in WEIGHT_UNITS:
        # 液体的 ml 保留原描述，避免显示成"500g"让人困惑
        return q * WEIGHT_UNITS[unit], (f"{raw}{unit}" if unit in ("毫升", "ml") else None)
    if unit in food.get("units", {}):
        return q * food["units"][unit], f"{raw}{unit}"
    if food.get("units"):
        u0, g0 = list(food["units"].items())[0]
        return q * g0, f"{raw}{unit}"
    return q * 100, f"{raw}{unit}"


def kcal_of(food, grams):
    return round(food["kcal"] * grams / 100, 1)


def macros_of(food, grams):
    r = grams / 100.0
    return (round(food["protein"] * r, 1), round(food["fat"] * r, 1), round(food["carb"] * r, 1))


def suggest_by_tag(tag, limit=3, exclude=None):
    out = []
    for f in FOODS:
        if f["tag"] != tag:
            continue
        if exclude and f["name"] in exclude:
            continue
        out.append(f)
        if len(out) >= limit:
            break
    return out


def food_advice(food, grams):
    """针对某食物的减脂场景建议。"""
    tips = []
    if food["kcal"] >= 400:
        tips.append("热量密度很高，减脂期建议减半或换同类低脂做法。")
    elif food["kcal"] <= 60:
        tips.append("热量很低，可以作为加餐或增加饱腹感的填充食物。")
    if food["tag"] == "饮料" and food["kcal"] > 0:
        tips.append("液体热量饱腹感差，最容易在不知不觉中超标。")
    if food["tag"] == "坚果":
        tips.append("坚果是健康脂肪来源，但每天 10-15g（约一小把）就够。")
    if food["tag"] == "菜品":
        tips.append("此值为同类菜品估算值，实际取决于餐厅用油量。")
    if food.get("gi") and food["gi"] >= 70:
        tips.append(f"升糖指数较高（GI {food['gi']}），建议与蛋白质、蔬菜同食以平缓血糖。")
    if grams and grams >= 500:
        tips.append(f"一次吃 {grams:g}g 量偏大，建议分次或减少份量。")
    return tips


def card(food, grams=None):
    """返回结构化卡片数据。"""
    if grams:
        kcal = kcal_of(food, grams)
        p, fa, c = macros_of(food, grams)
        rows = [
            {"k": "本次份量", "v": f"{grams:g} g"},
            {"k": "热量", "v": f"{kcal:g} kcal"},
            {"k": "蛋白质", "v": f"{p:g} g"},
            {"k": "脂肪", "v": f"{fa:g} g"},
            {"k": "碳水", "v": f"{c:g} g"},
        ]
    else:
        rows = [{"k": "热量", "v": f"{food['kcal']:g} kcal / 100g"},
                {"k": "蛋白质", "v": f"{food['protein']:g} g"},
                {"k": "脂肪", "v": f"{food['fat']:g} g"},
                {"k": "碳水", "v": f"{food['carb']:g} g"}]
        if food.get("gi"):
            rows.append({"k": "升糖指数", "v": f"GI {food['gi']}"})
        if food.get("units"):
            rows.append({"k": "常见份量", "v": " · ".join(f"1{u}≈{g}g" for u, g in food["units"].items())})

    tags = [food["tag"]]
    if food["kcal"] >= 400:
        tags.append("高热量")
    elif food["kcal"] <= 60:
        tags.append("低热量")
    if food.get("gi") and food["gi"] >= 70:
        tags.append("高GI")
    return {"title": food["name"], "subtitle": "食物营养卡片", "rows": rows, "tags": tags}


def answer_food(text, food, alias, pos):
    """单条食物问答。返回 (text, panel, chips)。"""
    grams, desc = parse_portion(text, food, alias, pos)
    if grams:
        kcal = kcal_of(food, grams)
        p, fa, c = macros_of(food, grams)
        head = f"**{food['name']}**　{desc}（约 {grams:g}g）" if desc else f"**{food['name']}**　{grams:g}g"
        lines = [head,
                 f"热量约 **{kcal:g} kcal**；蛋白质 {p:g}g、脂肪 {fa:g}g、碳水 {c:g}g。"]
    else:
        lines = [f"**{food['name']}**　每 100g 约 **{food['kcal']:g} kcal**（蛋白质 {food['protein']:g}g、脂肪 {food['fat']:g}g、碳水 {food['carb']:g}g）。"]
        if food.get("units"):
            u, g = list(food["units"].items())[0]
            lines.append(f"按常见份量估算：1{u}≈{g}g，约 **{kcal_of(food, g):g} kcal**。")

    if food.get("note"):
        lines.append("提示：" + food["note"])
    for t in food_advice(food, grams):
        lines.append("· " + t)

    chips = [f"{food['name']}适合减肥吃吗", "这一顿吃什么", "今日摄入统计"]
    return "\n".join(lines), card(food, grams), chips


def multi_food_answer(items):
    """多食物合计。items: [(food, grams or None, desc)]"""
    lines = ["这一餐合计："]
    total = 0.0
    tp = tf = tc = 0.0
    for food, grams, desc in items:
        g = grams if grams else (list(food["units"].values())[0] if food.get("units") else 100)
        k = kcal_of(food, g)
        p, fa, c = macros_of(food, g)
        total += k
        tp += p; tf += fa; tc += c
        lines.append(f"· {food['name']} {g:g}g → {k:g} kcal")
    lines.append(f"**合计约 {total:g} kcal**（蛋白质 {tp:g}g、脂肪 {tf:g}g、碳水 {tc:g}g）")
    if len(items) >= 2 and total > 800:
        lines.append("这一餐热量偏高，如果目标是减脂，建议减少主食或油炸部分。")
    elif len(items) >= 2 and total < 300:
        lines.append("这一餐热量偏低，注意别因为太饿而在下一餐报复性进食。")
    return "\n".join(lines), total
