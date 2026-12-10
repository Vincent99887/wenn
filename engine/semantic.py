"""语义理解层：把一句话映射成「意图 + 实体 + 数量」。

核心约束（也是本项目的技术主张）：
    模型只输出"这是哪类问题、涉及哪个食物/药品/症状"，**不输出任何医学结论**。
    真正的答案仍由知识库与规则生成。模型出错，最多是路由错，不会凭空产生剂量或诊断。

三层保护：
  1) 输出必须通过白名单校验（intent 在枚举内、confidence 是数字）；
  2) 置信度低于阈值 → 不采信，回落规则或追问；
  3) 调用失败/超时/未配置 → 自动回落纯规则，功能不中断。

没有 API Key 时可以用 mock 模式跑通整条链路（用规则模拟一个分类器），
方便答辩前离线演示与调试。
"""

import os
import re
import time

from . import llm

INTENTS = {
    "food_query": "询问某种食物的热量/营养/能不能吃",
    "intake_log": "报告自己吃了什么",
    "meal": "询问该吃什么/求配餐",
    "stats": "查询今日摄入统计或剩余额度",
    "profile": "提供或修改身高体重年龄性别目标",
    "drug": "询问药品的作用/副作用/用法/能否自行购买",
    "symptom": "描述身体不适（内科、慢性、疼痛、发热等）",
    "firstaid": "描述外伤或意外（割伤、烫伤、扭伤、出血、噎住、咬伤、异物入眼）",
    "general": "健康科普（减肥方法、运动、睡眠等）",
    "chitchat": "寒暄、感谢、打招呼",
    "out_of_scope": "与健康无关的内容",
}

SYSTEM_PROMPT = """你是健康助手「Wenn健康助手」的意图识别器。你的唯一任务是分类，不要回答问题。

可用意图（只能选一个）：
""" + "\n".join(f"- {k}：{v}" for k, v in INTENTS.items()) + """

抽取规则：
- entity：用户提到的食物名 / 药品名 / 受伤部位或症状关键词。没有就给空字符串。
  要还原成规范说法：\"造了俩馒头\"→\"馒头\"，\"热水燎了\"→\"烫伤\"，\"手喇了个口子\"→\"割伤\"。
- quantity：数量+单位，如\"两碗\"\"200g\"\"半根\"。没有就给空字符串。
- confidence：0-1 的小数，表示你对分类的把握。

严格只输出一个 JSON 对象，不要 Markdown 代码块，不要解释：
{"intent":"...","entity":"...","quantity":"...","confidence":0.0}

判断要点：
- 有明确伤口、出血、烫伤、扭伤、异物、咬伤 → firstaid
- 只是内科不适（头痛、发烧、腹痛、乏力） → symptom
- 问具体食物多少热量 → food_query；说自己吃了什么 → intake_log
- 提到具体药名或\"吃什么药\" → drug
- 与健康完全无关（写论文、天气、编程） → out_of_scope，confidence 可以高
"""

CACHE = {}
CACHE_MAX = 500
THRESHOLD = 0.55


def available():
    c = llm.get_client()
    if not c.enabled:
        return False
    return os.environ.get("LLM_MOCK") != "1"


def _mock_classify(text):
    """无 Key 时的模拟分类器：用规则冒充模型，用来验证整条链路。

    它的存在是为了证明"接线正确"，不代表模型效果。答辩时应说明这是离线演示档。
    """
    from . import firstaid, food, drug, safety, symptom

    if safety.check_red_flags(text):
        return {"intent": "firstaid", "entity": "", "quantity": "", "confidence": 0.9, "_mock": True}
    if any(w in text for w in ["吃了", "喝了", "造了", "炫了", "干了两", "吃的是"]):
        foods = food.find_foods(text)
        return {"intent": "intake_log", "entity": foods[0][0]["name"] if foods else "",
                "quantity": "", "confidence": 0.7, "_mock": True}
    if any(w in text for w in ["烫", "割", "划", "扭", "崴", "出血", "流血", "噎", "咬", "蜇", "异物"]) \
            or firstaid.looks_like_firstaid(text) or firstaid.match(text)[0]:
        return {"intent": "firstaid", "entity": "", "quantity": "", "confidence": 0.7, "_mock": True}
    foods = food.find_foods(text)
    if foods:
        return {"intent": "food_query", "entity": foods[0][0]["name"], "quantity": "",
                "confidence": 0.7, "_mock": True}
    drugs = drug.find_drugs(text)
    if drugs:
        return {"intent": "drug", "entity": drugs[0]["name"], "quantity": "",
                "confidence": 0.8, "_mock": True}
    if any(w in text for w in ["吃什么", "配餐", "推荐"]):
        return {"intent": "meal", "entity": "", "quantity": "", "confidence": 0.6, "_mock": True}
    if symptom.match_patterns(text):
        return {"intent": "symptom", "entity": "", "quantity": "", "confidence": 0.6, "_mock": True}
    return {"intent": "out_of_scope", "entity": "", "quantity": "", "confidence": 0.3, "_mock": True}


def _validate(obj):
    """白名单校验：任何越界字段都视为无效，宁可回落规则。"""
    if not isinstance(obj, dict):
        return None
    intent = obj.get("intent")
    if intent not in INTENTS:
        return None
    try:
        conf = float(obj.get("confidence", 0))
    except (TypeError, ValueError):
        conf = 0.0
    conf = max(0.0, min(1.0, conf))
    return {
        "intent": intent,
        "entity": str(obj.get("entity") or "")[:40].strip(),
        "quantity": str(obj.get("quantity") or "")[:20].strip(),
        "confidence": conf,
    }


def classify(text, use_mock=None, context=None):
    """返回 (result, source)。source ∈ {"llm","mock","none"}。

    result 为 None 表示"没把握/不可用"，调用方应回落到规则路由。
    """
    if not text:
        return None, "none"

    key = (context or "") + "||" + text.strip()
    if key in CACHE:
        return CACHE[key], "llm"

    mock = (os.environ.get("LLM_MOCK") == "1") if use_mock is None else use_mock
    if mock:
        r = _validate(_mock_classify(text))
        return r, "mock"

    if not available():
        return None, "none"

    client = llm.get_client()
    t0 = time.time()
    payload = (f"对话历史：\n{context}\n\n当前这句话：{text}" if context else text)
    raw = client.chat_json(SYSTEM_PROMPT, payload)
    if not raw:
        return None, "none"
    r = _validate(raw)
    if not r:
        return None, "none"
    if time.time() - t0 > 6:
        return None, "none"
    if len(CACHE) < CACHE_MAX:
        CACHE[key] = r
    return r, "llm"
