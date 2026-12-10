"""工具层：智能体能调用的全部"外部能力"。

智能体不直接生成医学结论，它通过调用这些工具去"查"。
这样做的意义：
  1) 每个工具的输出都是结构化、可核对的（剂量来自说明书条目，不是模型编的）；
  2) 模型负责"决定查什么、查几次、怎么组织答案"，这才是"思考"；
  3) 任何一个工具都能被单独测试，不依赖模型。
"""

import json

from . import coach, drug, drug_faq, firstaid, food, hospital, symptom


def _food(args, sess):
    q = (args.get("query") or "").strip()
    items = food.find_foods(q)
    if not items:
        return {"ok": False, "summary": f"食物库里没有「{q}」，可以换个说法再查。"}
    if len(items) == 1:
        f, alias, pos = items[0]
        grams, desc = food.parse_portion(q, f, alias, pos)
        if grams:
            return {"ok": True, "summary":
                    f"{f['name']}：{desc}（{grams:g}g）约 {food.kcal_of(f, grams):g} kcal；"
                    f"蛋白质 {food.macros_of(f, grams)[0]:g}g、脂肪 {food.macros_of(f, grams)[1]:g}g、"
                    f"碳水 {food.macros_of(f, grams)[2]:g}g。备注：{f.get('note','')}"}
        cal = list(f.get("units", {}).values())
        extra = f"常见份量 1{list(f['units'].keys())[0]}≈{cal[0]}g 约 {food.kcal_of(f, cal[0]):g}kcal。" if cal else ""
        return {"ok": True, "summary":
                f"{f['name']}：每100g {f['kcal']} kcal，蛋白质{f['protein']}g、脂肪{f['fat']}g、碳水{f['carb']}g。"
                f"{extra}备注：{f.get('note','')}"}
    parts = []
    for f, alias, pos in items[:4]:
        g, _ = food.parse_portion(q, f, alias, pos)
        g = g or 100
        parts.append(f"{f['name']} {g:g}g≈{food.kcal_of(f, g):g}kcal")
    return {"ok": True, "summary": "；".join(parts)}


def _log_meal(args, sess):
    text = args.get("text") or ""
    items = food.find_foods(text)
    if not items:
        return {"ok": False, "summary": "没识别出具体食物，请说出食物名称和份量。"}
    added = []
    for f, alias, pos in items:
        g, desc = food.parse_portion(text, f, alias, pos)
        g = g or (list(f["units"].values())[0] if f.get("units") else 100)
        p, fa, c = food.macros_of(f, g)
        sess.add_intake(f["name"], g, food.kcal_of(f, g), p, fa, c)
        added.append(f"{f['name']} {g:g}g（{food.kcal_of(f, g):g}kcal）")
    tk, tp, tf, tc = sess.totals()
    plan = coach.target_kcal(sess.profile) if sess.profile.get("weight") else None
    return {"ok": True, "summary":
            f"已记录：{'、'.join(added)}。今日累计 {tk:g} kcal（蛋白 {tp:g}g/脂肪 {tf:g}g/碳水 {tc:g}g）。"
            + (f"目标 {plan:g} kcal，剩余 {plan - tk:g} kcal。" if plan else "（尚未设置身高体重，无法算目标）")}


def _target(args, sess):
    if not sess.profile.get("weight") or not sess.profile.get("height"):
        return {"ok": False, "summary": "还没有身高体重，无法算每日目标，请先让用户提供。"}
    plan = coach.target_kcal(sess.profile)
    tk, tp, tf, tc = sess.totals()
    return {"ok": True, "summary":
            f"身高{sess.profile['height']:g}cm 体重{sess.profile['weight']:g}kg，"
            f"建议每日 {plan:g} kcal；今日已摄入 {tk:g} kcal，剩余 {plan - tk:g} kcal；"
            f"蛋白质 {tp:g}g、脂肪 {tf:g}g、碳水 {tc:g}g。"}


def _drug(args, sess):
    name = (args.get("name") or "").strip()
    ds = drug.find_drugs(name)
    if not ds:
        return {"ok": False, "summary": f"药品库里没有「{name}」。"}
    d = ds[0]
    return {"ok": True, "summary":
            f"{d['name']}（{'OTC 非处方药' if d['otc'] else '处方药，必须医生开具'}）："
            f"用于{'；'.join(d['indications'][:3])}。成人用量：{d['adult_dose']}。"
            f"上限：{d.get('max_dose','见说明书')}。不良反应：{'；'.join(d['adverse'][:3])}。"
            f"禁忌：{'；'.join(d['contra'][:3])}。购买：{d['purchase']}"}


def _drug_faq(args, sess):
    topic = (args.get("topic") or "").strip()
    e, _ = drug_faq.match(topic)
    if not e:
        return {"ok": False, "summary": f"用药原则库里没有「{topic}」。"}
    return {"ok": True, "summary":
            f"{e['title']}：{e['lead']} 要点：{'；'.join(e['points'][:4])}。"
            f"注意：{'；'.join(e.get('warn', [])[:2])}。就医信号：{'；'.join(e.get('see_doctor', [])[:2])}。"}


def _triage(args, sess):
    desc = (args.get("description") or "").strip()
    orig = (getattr(sess, "current_text", "") or "").strip()
    # 原话 + 模型描述一起用，避免模型漏掉关键症状词
    merged = " ".join(x for x in (orig, desc) if x)
    pats = symptom.match_patterns(merged, top=2)
    if not pats:
        return {"ok": False, "summary": "没有匹配到明确的症状模式，建议按全科医学科就诊或补充更多细节。"}
    out = []
    for _s, _h, p in pats:
        out.append(f"{p['name']}（建议科室 {p['dept']}；照护：{'；'.join(p['advice'][:3])}）")
    return {"ok": True, "summary": "；".join(out)}


def _hospital(args, sess):
    city = (args.get("city") or "").strip()
    dept = (args.get("dept") or "").strip()
    desc = (args.get("description") or "").strip()
    orig = (getattr(sess, "current_text", "") or "").strip()
    text = " ".join(x for x in (orig, desc, city, dept) if x)
    txt, _panel, _chips = hospital.recommend(text)
    return {"ok": True, "summary": txt.replace("\n", " ")}


def _firstaid(args, sess):
    desc = (args.get("description") or "").strip()
    orig = (getattr(sess, "current_text", "") or "").strip()
    # 优先用用户原话匹配：模型改写参数时可能把"头"写成"手指"，那会给出错误的急救条目
    e, _ = firstaid.match(orig) if orig else (None, None)
    if not e:
        e, _ = firstaid.match(desc)
    if not e:
        return {"ok": False, "summary": "没有匹配到具体的急救条目，可以先按通用流程：冲洗→止血→消毒→包扎，并说明什么情况要就医。"}
    return {"ok": True, "summary":
            f"{e['name']}：{e['intro']} 步骤：{'；'.join(e['steps'][:4])}。"
            f"禁止：{'；'.join(e.get('avoid', [])[:2])}。就医信号：{'；'.join(e.get('see_doctor', [])[:3])}。"}


TOOLS = {
    "食物热量": {
        "fn": _food,
        "desc": "查某种食物的热量与营养（含份量换算）。参数 query：食物名，可带份量，如'两碗米饭'",
        "schema": {"query": "食物名称+份量"},
    },
    "记录饮食": {
        "fn": _log_meal,
        "desc": "把用户这一餐记录到今日饮食并计算累计。参数 text：用户原话，如'我吃了两碗米饭和宫保鸡丁'",
        "schema": {"text": "饮食描述"},
    },
    "我的目标": {
        "fn": _target,
        "desc": "查询用户的身高体重、每日热量目标、今日已摄入与剩余额度。无参数",
        "schema": {},
    },
    "药品说明": {
        "fn": _drug,
        "desc": "查具体某种药的作用、剂量、副作用、禁忌、能否自购。参数 name：药名，如'布洛芬'",
        "schema": {"name": "药名"},
    },
    "用药原则": {
        "fn": _drug_faq,
        "desc": "查某一类药或用药场景的原则，如'癌痛''抗生素''孕产妇''喝酒''漏服'。参数 topic",
        "schema": {"topic": "主题词"},
    },
    "症状分诊": {
        "fn": _triage,
        "desc": "根据症状描述给出可能方向与建议科室。参数 description：症状描述",
        "schema": {"description": "症状描述"},
    },
    "医院推荐": {
        "fn": _hospital,
        "desc": "用户问去哪家医院、挂什么科、怎么选医院时用。参数：city 城市、dept 科室、description 情况描述",
        "schema": {"city": "城市", "dept": "科室", "description": "情况描述"},
    },
    "外伤急救": {
        "fn": _firstaid,
        "desc": "查外伤/意外的处理步骤、禁止做法、就医信号。参数 description：如'手指被门夹了'",
        "schema": {"description": "受伤描述"},
    },
}


def catalogue():
    """给模型看的工具清单（文本形式，兼容小模型的 JSON 输出）。"""
    lines = []
    for name, t in TOOLS.items():
        params = ", ".join(t["schema"].keys()) or "无"
        lines.append(f"- {name}｜{t['desc']}｜参数：{params}")
    return "\n".join(lines)


def run(name, args, sess):
    """执行工具，返回 {ok, summary}。任何异常都转成可读的失败信息，不中断对话。"""
    t = TOOLS.get(name)
    if not t:
        return {"ok": False, "summary": f"没有名为「{name}」的工具。可用工具：{'、'.join(TOOLS)}"}
    try:
        return t["fn"](args or {}, sess)
    except Exception as e:
        return {"ok": False, "summary": f"工具执行出错：{type(e).__name__}"}
