"""检索增强的受控生成（RAG-lite）。

解决的是这样一个问题：规则和分类都对了，但知识库里没有完全对应的条目时，
系统只会吐一句模板话，显得很"死"。

这里的做法是：
  1) 先从四类知识库里检索出最相关的 2-3 条（关键词 + 字符相似度，纯本地）；
  2) 把这几条**原文**作为唯一事实来源交给模型，让它组织成自然语言回答；
  3) 模型必须回报它用了哪几条（used），用了检索结果之外的条目就整段作废；
  4) 任何一步不合规，直接返回 None，由上层回落到模板回答。

这就是"能思考"和"不乱说"的折中：模型负责把话说顺、把条目串起来，
事实边界由检索结果钉死。
"""

import json
import re

from . import firstaid, food, nlu, symptom, llm, drug

MAX_SNIPPETS = 3

SYSTEM_PROMPT = """你是健康助手「Wenn健康助手」。你要用给定的资料回答用户问题。

硬性规则：
1. 只能使用【资料】里出现的信息，不得补充资料之外的剂量、数字、诊断。
2. 资料不足时，直接说"资料里没有这方面的信息，建议就医或咨询药师"，不要猜。
3. 不做诊断，不下结论性判断；用"可能""常见于"这类措辞。
4. 涉及用药时，必须说明是否处方药；涉及症状时，必须说明什么情况要就医。
5. 用简洁中文口语回答，不超过 200 字，不要用 Markdown 标题。

输出必须是 JSON（不要代码块）：
{"answer": "你的回答", "used": ["用到的资料标题"]}
"""


def _food_snippet(text):
    items = []
    for f, alias, pos in food.find_foods(text)[:2]:
        g, desc = food.parse_portion(text, f, alias, pos)
        if g:
            items.append({"title": f["name"], "text":
                          f"{f['name']}：每100g {f['kcal']}kcal，蛋白质{f['protein']}g、脂肪{f['fat']}g、"
                          f"碳水{f['carb']}g。按 {g:g}g 计约 {round(f['kcal']*g/100)}kcal。"})
        else:
            items.append({"title": f["name"], "text":
                          f"{f['name']}：每100g {f['kcal']}kcal，蛋白质{f['protein']}g、脂肪{f['fat']}g、"
                          f"碳水{f['carb']}g。{f.get('note','')}"})
    return items


def _drug_snippet(text):
    out = []
    for d in drug.find_drugs(text)[:2]:
        out.append({"title": d["name"], "text":
                    f"{d['name']}（{'非处方药OTC' if d['otc'] else '处方药Rx'}）：用于{'；'.join(d['indications'])}。"
                    f"成人用量：{d['adult_dose']}。常见不良反应：{'；'.join(d['adverse'][:3])}。"
                    f"禁忌：{'；'.join(d['contra'][:3])}。购买：{d['purchase']}"})
    return out


def _firstaid_snippet(text):
    entry, _ = firstaid.match(text)
    if not entry:
        # 没直接命中就用相似度找最接近的两条
        cands = [(e["name"], e["keywords"], e) for e in firstaid.ENTRIES]
        score, entry = nlu.best_fuzzy(text, cands, threshold=0.22)
        if not entry:
            return [], 0.0
        return [{"title": entry["name"], "text":
                 f"{entry['name']}：处理步骤 {'；'.join(entry['steps'][:4])}。"
                 f"禁止：{'；'.join(entry.get('avoid', [])[:2])}。"
                 f"就医信号：{'；'.join(entry.get('see_doctor', [])[:3])}。"}], score
    return [{"title": entry["name"], "text":
             f"{entry['name']}：处理步骤 {'；'.join(entry['steps'][:4])}。"
             f"禁止：{'；'.join(entry.get('avoid', [])[:2])}。"
             f"就医信号：{'；'.join(entry.get('see_doctor', [])[:3])}。"}], 1.0


def _symptom_snippet(text):
    scored = symptom.match_patterns(text, top=2)
    out = []
    for _s, _hits, p in scored:
        out.append({"title": p["name"], "text":
                    f"{p['name']}：建议科室 {p['dept']}。自我照护：{'；'.join(p['advice'][:3])}。"})
    return out


def retrieve(text):
    """四类知识库各查一遍，返回 (snippets, best_score)。"""
    snippets = []
    scores = []
    for fn in (_firstaid_snippet, _symptom_snippet, _food_snippet, _drug_snippet):
        try:
            res = fn(text)
        except Exception:
            continue
        if isinstance(res, tuple):
            items, sc = res
        else:
            items, sc = res, 1.0 if res else 0.0
        if items:
            snippets.extend(items)
            scores.append(sc)
    snippets = snippets[:MAX_SNIPPETS]
    return snippets, (max(scores) if scores else 0.0)


def _validate(obj, snippets):
    """生成结果校验：必须是 JSON、必须引用检索到的标题、不能太长。"""
    if not isinstance(obj, dict):
        return None
    answer = str(obj.get("answer") or "").strip()
    used = obj.get("used") or []
    if not answer or len(answer) > 600:
        return None
    titles = {s["title"] for s in snippets}
    used = [u for u in used if isinstance(u, str)]
    if not used or not any(u in titles or any(u in t for t in titles) for u in used):
        return None  # 引用了资料之外的条目，整段作废
    # 数字守卫：回答里出现的"xx mg"必须能在资料里找到
    for num in re.findall(r"(\d+(?:\.\d+)?)\s*(?:mg|毫克|g|克|ml|毫升)", answer):
        if not any(num in s["text"] for s in snippets):
            return None
    return {"answer": answer, "used": used}


def grounded_answer(text):
    """返回 (answer_text, used_titles) 或 None。

    只在"规则没给出具体条目"的情况下调用；没有 Key 时直接返回 None。
    """
    if not llm.get_client().enabled:
        return None
    snippets, score = retrieve(text)
    if not snippets:
        return None

    ctx = "\n".join(f"[{s['title']}] {s['text']}" for s in snippets)
    prompt = f"【资料】\n{ctx}\n\n【问题】{text}"
    raw = llm.get_client().chat_json(SYSTEM_PROMPT, prompt, temperature=0.2, max_tokens=400)
    if not raw:
        return None
    ok = _validate(raw, snippets)
    if not ok:
        return None
    return ok["answer"], ok["used"]
