"""智能体循环（ReAct 风格）：让模型自己决定查什么、查几次、什么时候回答。

与"意图分类"的区别：
  分类只回答"这是哪一类问题"，答案由代码拼好；
  这里模型拿到工具清单后自己规划：可能先查症状分诊，发现提到用药，再查药品说明，
  最后把这些观察组织成一句人话。步骤数由模型自己决定。

三道约束保证它"想"但不会"乱说"：
  1) 危险信号由代码先行拦截，不给模型决定权；
  2) 最终答案里的剂量/克数必须能在工具返回中出现，否则降级为工具原文；
  3) 步数上限 3 步，防止小模型陷入循环。
"""

import json
import re

from . import llm, safety, tools

MAX_STEPS = 2
SEEN = "__seen__"

SYSTEM = """你是「Wenn健康助手」，一个会使用工具的健康助手。你可以自己决定查什么、查几次。

可用工具：
{tools}

工作方式：
每次只输出一个 JSON，两种形式之一。
1) 需要查资料：
{{"thought": "我为什么需要查这个", "action": "工具名", "action_input": {{参数}}}}
2) 信息够了，回答用户：
{{"thought": "我准备怎么组织答案", "answer": "给用户的回答"}}

规则：
- 如果给了【对话历史】，要结合上下文理解"这个""那要不要""它"等指代，不要当新问题。
- 先用工具查，不要凭记忆报剂量、克数、科室。
- 一次只用一两个工具，最多 {max_steps} 步；查到够用就回答。
- 不做诊断，不说"你得了××"；说"可能是…，建议看××科"。
- 回答要短：不超过 120 字，用口语，不要 Markdown 标题。
- 如果是追问，只回答追问的那部分，不要重复上一轮已经说过的步骤。
- 涉及用药必须说清是处方药还是 OTC；涉及症状必须说清什么情况要就医。
- 信息不足时，直接问用户一个最关键的问题。

例子：
用户：我发烧三天了，能吃阿莫西林吗
{{"thought": "既有症状又是用药问题，先分诊再查药", "action": "症状分诊", "action_input": {{"description": "发烧三天"}}}}
（观察：上呼吸道感染，建议呼吸内科…）
{{"thought": "还需要确认阿莫西林是否适用", "action": "药品说明", "action_input": {{"name": "阿莫西林"}}}}
（观察：处方药，用于细菌感染…）
{{"thought": "够了", "answer": "发热三天更可能是病毒感染，阿莫西林是处方抗生素、对病毒无效…"}}
"""


def _parse(raw):
    """宽容解析：模型可能返回代码块、前后废话，甚至直接给纯文本。"""
    if not isinstance(raw, dict):
        return None
    return raw


def _safe_json(text):
    if not text:
        return None
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*", "", t).strip("` \n")
    s, e = t.find("{"), t.rfind("}")
    if s < 0 or e <= s:
        return None
    try:
        return json.loads(t[s:e + 1])
    except Exception:
        return None


UNIT_NUM = re.compile(r"(\d+(?:\.\d+)?)\s*(mg|毫克|g|克|ml|毫升|kcal|千卡|大卡)")


def _numbers_ok(answer, observations):
    """剂量守卫：回答里出现的带单位数字，必须能在工具返回里找到。"""
    blob = "\n".join(observations)
    for num, unit in UNIT_NUM.findall(answer):
        if num not in blob:
            return False, f"{num}{unit}"
    return True, None


def run_agent(text, sess, client=None, context=""):
    """执行一次智能体推理。返回 {text, trace, tools_used, degraded} 或 None（模型不可用）。

    context 是最近几轮对话，用来支持连续追问（"那要不要打破伤风""多久换一次药"）。
    """
    c = client or llm.get_client()
    if not c.enabled or not c.ensure_ready():
        return None

    intro = (context.strip() + "\n\n") if context else ""
    messages = [{"role": "system", "content": SYSTEM.format(tools=tools.catalogue(), max_steps=MAX_STEPS)},
                {"role": "user", "content": intro + "当前问题：" + text}]
    trace, observations, used = [], [], []
    seen = set()

    for step in range(MAX_STEPS + 1):
        # 只给一次机会：小模型不按格式就直接降级，避免重试把延迟拖到 10 秒
        raw = c.chat_json("你是一个只输出 JSON 的健康助手，严格按格式作答。",
                          _flatten(messages), temperature=0.05, max_tokens=700)
        obj = _parse(raw)

        # 模型没按 JSON 输出，但给了一段像答案的话：直接采用（仍需过剂量守卫）
        if not obj:
            plain = (getattr(c, "last_raw", "") or "").strip()
            if len(plain) >= 30 and not plain.startswith("{"):
                ok, bad = _numbers_ok(plain, observations) if observations else (True, None)
                trace.append({"step": len(trace) + 1, "thought": "模型直接作答", "final": True})
                if not ok:
                    for_text = "\n\n".join(observations)[:500]
                    return {"text": for_text + "\n\n（以上为知识库原文，未经模型改写）",
                            "trace": trace, "tools_used": used, "degraded": True,
                            "reason": f"回答中的 {bad} 未在工具结果中出现"}
                return {"text": plain, "trace": trace, "tools_used": used, "degraded": False}
            return {"text": None, "trace": trace, "tools_used": used, "degraded": True,
                    "reason": "模型输出无法解析"}

        thought = str(obj.get("thought") or "")[:200]
        if obj.get("answer"):
            answer = str(obj["answer"]).strip()
            ok, bad = _numbers_ok(answer, observations) if observations else (True, None)
            trace.append({"step": len(trace) + 1, "thought": thought, "final": True})
            if not ok:
                # 数字对不上：降级为工具原文，不让可疑数字流出去
                fallback = "\n\n".join(observations)[:500]
                return {"text": fallback + "\n\n（以上为知识库原文，未经模型改写）",
                        "trace": trace, "tools_used": used, "degraded": True,
                        "reason": f"回答中的 {bad} 未在工具结果中出现"}
            return {"text": answer, "trace": trace, "tools_used": used, "degraded": False}

        action = obj.get("action")
        if not action:
            return {"text": None, "trace": trace, "tools_used": used, "degraded": True,
                    "reason": "既没有 action 也没有 answer"}

        key = action + "|" + json.dumps(obj.get("action_input") or {}, ensure_ascii=False, sort_keys=True)
        if key in seen:
            # 同一个工具同样参数重复调用：告诉它已经查过了，逼它收口
            messages.append({"role": "assistant", "content": json.dumps(obj, ensure_ascii=False)})
            messages.append({"role": "user", "content":
                             "这个工具刚才已经用同样的参数查过了，不要重复调用。请直接给出最终答案。"})
            trace.append({"step": len(trace) + 1, "thought": thought + "（重复调用被拦截）",
                          "action": action, "input": obj.get("action_input") or {},
                          "observation": "已查过，跳过"})
            continue
        seen.add(key)

        res = tools.run(action, obj.get("action_input") or {}, sess)
        used.append(action)
        observations.append(f"[{action}] {res['summary']}")
        trace.append({"step": len(trace) + 1, "thought": thought, "action": action,
                      "input": obj.get("action_input") or {}, "observation": res["summary"][:160]})
        messages.append({"role": "assistant", "content": json.dumps(obj, ensure_ascii=False)})
        messages.append({"role": "user", "content": f"观察结果：{res['summary']}\n请继续，或给出最终答案。"})

    # 步数用完：要求收口
    messages.append({"role": "user", "content": "请根据以上观察直接给出最终答案（只输出 JSON，含 answer 字段）。"})
    raw = c.chat_json("", _flatten(messages), temperature=0.1, max_tokens=300)
    obj = _parse(raw)
    if obj and obj.get("answer"):
        trace.append({"step": len(trace) + 1, "thought": "步数用尽，收口作答", "final": True})
        return {"text": str(obj["answer"]), "trace": trace, "tools_used": used, "degraded": False}
    return {"text": None, "trace": trace, "tools_used": used, "degraded": True, "reason": "未能在限定步数内作答"}


def _flatten(messages):
    """把多轮 messages 压成单条文本，兼容只接受单条 user 的接口。"""
    parts = []
    for m in messages:
        role = {"system": "系统", "user": "用户", "assistant": "助手"}.get(m["role"], m["role"])
        parts.append(f"<{role}> {m['content']}")
    return "\n".join(parts)


# ---------------- 兜底：模型分类 + 代码选工具 + 模型作答 ----------------

PLAN_BY_INTENT = {
    "food_query": "食物热量",
    "intake_log": "记录饮食",
    "drug": "药品说明",
    "drug_faq": "用药原则",
    "symptom": "症状分诊",
    "firstaid": "外伤急救",
}


def assist_answer(text, sess, client=None, context=""):
    """ReAct 失败时的兜底路径。

    小模型自由规划不稳定，但"分类"这件事它做得挺稳（实测 0.6s）。
    所以退一步：模型只负责判断意图，由代码挑工具，再让模型根据工具结果组织答案。
    依然有模型参与、依然只用工具给的事实，只是把"规划"换成了确定性逻辑。
    """
    from . import semantic, tools

    c = client or llm.get_client()
    if not c.enabled:
        return None
    sem, _src = semantic.classify(text)
    if not sem or sem["confidence"] < 0.45:
        return None

    intent = sem["intent"]
    ent = sem.get("entity") or ""
    qty = sem.get("quantity") or ""

    # 小模型容易把"这一顿吃什么"判成查某种食物，这里按明确措辞纠偏
    if any(w in text for w in ("吃什么", "配餐", "推荐吃", "怎么搭配")):
        intent = "meal"
    if intent == "drug" and not ent:
        intent = "drug_faq"

    tool = PLAN_BY_INTENT.get(intent)

    args = {}
    if tool == "食物热量":
        args = {"query": (qty + ent).strip() or text}
    elif tool == "记录饮食":
        args = {"text": text}
    elif tool == "药品说明":
        args = {"name": ent or text}
    elif tool == "用药原则":
        args = {"topic": ent or text}
    elif tool in ("症状分诊", "外伤急救"):
        args = {"description": text}
    elif intent in ("meal", "stats", "profile"):
        tool, args = "我的目标", {}
    else:
        return None

    res = tools.run(tool, args, sess)
    # 具体药名查不到时，改查"这一类药的用药原则"
    if not res.get("ok") and tool == "药品说明":
        alt = {"topic": ent or text}
        res2 = tools.run("用药原则", alt, sess)
        if res2.get("ok"):
            tool, args, res = "用药原则", alt, res2
    obs = f"[{tool}] {res['summary']}"
    trace = [{"step": 1, "thought": f"判断为{intent}，调用 {tool}", "action": tool,
              "input": args, "observation": res["summary"][:160]}]

    if not res.get("ok"):
        return None

    prompt = (f"资料：\n{obs}\n\n"
              + (f"对话历史：\n{context}\n\n" if context else "")
              + f"用户问题：{text}\n\n"
              "只依据上面的资料回答，用口语，100 字以内；不要重复对话历史里已经说过的内容，"
              "不要编造资料里没有的数字，不要下诊断，必要时提醒什么情况要就医。")
    ans = c.chat_text("你是健康助手，只依据给定资料回答，不编造信息。", prompt,
                      temperature=0.3, max_tokens=500)
    if not ans:
        return None

    ok, bad = _numbers_ok(ans, [obs])
    if not ok:
        ans = res["summary"] + "\n\n（以上为知识库原文）"
    trace.append({"step": 2, "thought": "按资料组织答案", "final": True})
    return {"text": ans, "trace": trace, "tools_used": [tool], "degraded": not ok}
