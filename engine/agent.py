"""编排入口：意图识别 → 模块调用 → 安全护栏 → 统一输出。

输出协议（前端渲染用）：
  text   : 支持 **粗体** 与换行
  panel  : {title, subtitle, rows:[{k,v}], tags:[], level}  结构化卡片
  chips  : 快捷追问建议
  meta   : {intent, red_flag, special_groups}
"""

import re

from . import (answerer, coach, drug, drug_faq, firstaid, food, hospital, llm, nlu,
               react, safety, semantic, symptom)
from .session import SessionStore

GREETING = ["你好", "您好", "hi", "hello", "在吗", "嗨"]
HELP_WORDS = ["你能做什么", "会什么", "怎么用", "帮助", "介绍一下你", "功能"]
THANKS = ["谢谢", "感谢", "好的", "明白"]

EAT_WORDS = ["吃了", "喝了", "吃的是", "早餐", "午餐", "晚餐", "夜宵", "加餐", "帮我记", "记录一下"]
CAL_WORDS = ["热量", "卡路里", "多少卡", "多少千卡", "kcal", "大卡", "热量高", "热量低", "胖不胖"]
MEAL_WORDS = ["吃什么", "推荐", "配餐", "这顿", "下一餐", "怎么吃", "食谱", "搭配"]
SYMPTOM_WORDS = ["不舒服", "疼", "痛", "发烧", "发热", "咳嗽", "头晕", "恶心", "拉肚子", "腹泻",
                 "痒", "肿", "麻", "失眠", "乏力", "心慌", "胸闷", "便秘", "呕吐", "过敏", "起疹"]
GENERAL_WORDS = ["怎么减肥", "如何减肥", "减肥方法", "运动", "健身", "减脂原理", "平台期", "反弹",
                 "睡眠", "熬夜", "喝水", "戒糖", "碳水", "蛋白质摄入", "基础代谢"]
HEALTH_TIPS = {
    "减肥": [        "减脂的唯一底层逻辑是**能量缺口**：摄入 < 消耗，其余方法都是围绕“更容易坚持”做文章。",
        "三个最有效的杠杆（按性价比排序）：",
        "1. **戒掉液体热量**：奶茶、果汁、含糖饮料，一杯可能就是 400-600 kcal。",
        "2. **提高蛋白质与蔬菜比例**：蛋白质 1.2-1.6 g/kg 体重，蔬菜每天 300-500g，饱腹感换热量。",
        "3. **每周 2-3 次抗阻训练**：保住肌肉，基础代谢不掉，减下来的体型才好看。",
        "常见坑：不吃主食（易暴食）、只做有氧（掉肌肉）、追求每周掉 2 斤以上（多为水分和肌肉）。",
        "健康速度：每周减重 0.5-1% 体重，一个月 2-4 斤是可持续的。",
    ],
    "运动": [
        "**有氧**负责消耗，**抗阻**负责保肌肉，两者都要，不是二选一。",
        "新手起步：每周 3 次快走/慢跑 30 分钟 + 2 次全身抗阻（深蹲、推、拉、髋铰链各 1 个动作）。",
        "久坐人群每小时起身活动 2-3 分钟，对血糖和腰背的意义比一次猛练更大。",
        "运动后不必刻意“补偿性进食”，那是最容易把消耗吃回去的环节。",
    ],
    "睡眠": [
        "睡眠不足会升高饥饿素、降低瘦素，直接表现为第二天更想吃高热量食物。",
        "优先固定**起床时间**；睡前 1 小时减少强光与屏幕；卧室只用于睡眠。",
        "连续 3 周以上入睡困难、早醒，建议到睡眠门诊评估，不要自行长期服用安眠药。",
    ],
}


# 判断"是否与健康相关"的词表，用于兜底时区分"没听懂"和"不归我管"
HEALTH_WORDS = ["吃", "喝", "食物", "饭", "菜", "热量", "卡", "kcal", "减肥", "减脂", "胖", "瘦",
                "体重", "身高", "bmi", "营养", "蛋白", "脂肪", "碳水", "药", "剂量", "副作用",
                "疼", "痛", "病", "症", "伤", "血", "医", "医院", "科", "挂号", "发烧", "发热",
                "咳", "晕", "吐", "泻", "睡", "失眠", "运动", "健身", "身体", "健康", "过敏",
                "累", "疲", "乏力", "血压", "血糖", "体检", "疫苗", "孕", "月经", "儿童", "手术",
                # 部位与致伤方式：缺了它们，"头被门夹住了"会被误判成非健康问题
                "头", "脸", "眼", "耳", "鼻", "牙", "嘴", "喉", "手", "脚", "腿", "腰", "背",
                "脖子", "肩", "关节", "皮肤", "指", "肘", "膝", "腕", "踝",
                "夹", "砸", "撞", "碰", "摔", "压", "卡", "割", "划", "烫", "烧", "扭", "崴",
                "咬", "蜇", "肿", "流血", "出血", "伤口", "骨折", "麻木", "痒", "红", "疹"]

# 明确属于"不归我管"的话题线索：只有认出这类词才敢直接拒绝
OFF_TOPIC_WORDS = ["论文", "代码", "编程", "程序", "天气", "股票", "基金", "翻译", "写诗", "作文",
                   "作业", "电影", "游戏", "音乐", "数学", "英语", "简历", "ppt", "表格", "小说"]


# 各模块的示例问法：兜底时用字面相似度匹配，猜"你可能想问什么"
EXAMPLES = [
    ("食物热量", "一碗米饭多少热量"),
    ("饮食记账", "我吃了两碗米饭和一份宫保鸡丁"),
    ("配餐建议", "这一顿吃什么"),
    ("药品查询", "布洛芬有什么副作用"),
    ("能不能自己买", "阿莫西林能自己买吗"),
    ("症状分诊", "我头痛两天了"),
    ("外伤急救", "割伤了怎么止血"),
    ("烫伤处理", "烫伤怎么处理"),
    ("减肥科普", "怎么减肥"),
]


class Agent:
    def __init__(self):
        self.store = SessionStore()

    # ---------- 入口 ----------
    def respond(self, text, sid="default"):
        text = nlu.normalize((text or "").strip())
        sess = self.store.get(sid)
        sess.history.append(("user", text))
        if not text:
            return self._finish(sess, self._fallback("", sess), intent="empty",
                                meta={"red_flag": False, "special_groups": []}, disclaimer=False)

        # 0) 上一轮在等澄清信息，这轮很可能是在回答它 → 合并后一起理解
        if sess.pending and len(text) <= 24 and not any(w in text for w in HELP_WORDS):
            text = sess.pending["text"] + "，" + text
            sess.pending = None
            sess.merged = True

        special = safety.detect_special_groups(text)
        ctx = self._context(sess)       # 最近几轮对话，用于连续追问
        # 追问时把上一句和本句拼起来做匹配，避免规则层"看不懂省略句"
        mtext = text
        if self._need_ctx(text, ctx):
            prev = self._last_user(sess)
            if prev:
                mtext = prev + " " + text
        # 工具优先按这句完整的话匹配，防止模型改写实体（如"头"写成"手指"）
        sess.current_text = mtext

        # 1) 红旗症状最高优先级：命中即只输出急救指引
        flags = safety.check_red_flags(text)
        if flags:
            flag, matched = flags[0]
            r = safety.red_flag_reply(flag, matched)
            body = self._compose(r)
            return self._finish(sess, body, intent="red_flag",
                                meta={"red_flag": True, "special_groups": special},
                                disclaimer=False)

        # 2) 寒暄与帮助
        if any(w in text for w in HELP_WORDS):
            return self._finish(sess, self._help(), intent="help",
                                meta={"red_flag": False, "special_groups": special}, disclaimer=False)
        if len(text) <= 6 and any(text.lower().startswith(w) for w in GREETING):
            return self._finish(sess, self._greet(), intent="greeting",
                                meta={"red_flag": False, "special_groups": special}, disclaimer=False)
        if text in THANKS:
            return self._finish(sess, {"text": "不客气。有饮食、用药或身体不适的问题随时问我。",
                                       "chips": ["这一顿吃什么", "布洛芬有什么副作用", "头痛怎么办"]},
                                intent="thanks", meta={"red_flag": False, "special_groups": special},
                                disclaimer=False)

        # 2.2) 急诊指征：问"什么情况必须去急诊"这类，直接给红线清单
        if any(w in text for w in ("急诊",)) and any(
                w in text for w in ("什么情况", "什么时候", "必须", "指征", "要命", "危险")):
            flags = safety.SYMPTOM_DATA["red_flags"]
            lines = ["**这些情况不要等，直接去急诊或拨打 120**："]
            for f in flags[:10]:
                lines.append(f"· **{f['name']}**")
            lines += ["", "判断原则：**突然发生的、剧烈的、伴意识/呼吸改变的**，一律按急症处理；"
                          "不确定就先打 120 咨询，宁可白跑一趟。"]
            panel = {"title": "急诊指征", "subtitle": "出现任一条立即就医",
                     "rows": [{"k": f["name"], "v": "立即急诊"} for f in flags[:6]],
                     "tags": ["红色警报"], "level": "danger"}
            return self._finish(sess, {"text": "\n".join(lines), "panel": panel,
                                       "chips": ["怎么选医院", "挂号挂什么科"]},
                                intent="emergency_guide",
                                meta={"red_flag": False, "special_groups": special}, disclaimer=True)

        # 2.3) 就医去向：问"去哪家医院/挂什么科"
        if any(w in text for w in ("医院", "哪家", "挂号", "就诊", "看病", "门诊")) \
                and not any(w in text for w in ("什么情况必须", "必须去急诊", "急诊指征")):
            txt, panel, chips = hospital.recommend(mtext)
            return self._finish(sess, {"text": txt, "panel": panel, "chips": chips},
                                intent="hospital",
                                meta={"red_flag": False, "special_groups": special}, disclaimer=True)

        # 2.4) 结构化操作走确定性逻辑：比让模型规划更快也更准
        if any(w in text for w in MEAL_WORDS) and not food.find_foods(text):
            return self._meal(sess, text, special)
        if any(w in text for w in ["统计", "还剩", "还能吃", "今天吃了多少", "今日摄入"]):
            return self._stats(sess, special)

        # 2.5) 智能体模式：模型自己决定调哪个工具、调几次（需配置模型）
        #      关掉"深度思考"开关则走下面的规则快答路径
        if getattr(sess, "deep", True) and llm.get_client().enabled:
            try:
                result = react.run_agent(text, sess, context=ctx)
            except Exception as e:
                result = {"text": None, "trace": [], "degraded": True, "reason": str(e)}
            if result and result.get("text"):
                return self._finish(sess, {"text": result["text"],
                                           "chips": ["还有什么要注意的", "什么情况必须去医院"],
                                           "trace": result.get("trace", [])},
                                    intent="agent",
                                    meta={"red_flag": False, "special_groups": special,
                                          "engine": "agent", "tools": result.get("tools_used", []),
                                          "degraded": result.get("degraded", False)},
                                    disclaimer=True)

            # ReAct 没跑通：退一步"模型分类 + 代码选工具 + 模型作答"，仍由模型组织语言
            try:
                assist = react.assist_answer(text, sess, context=ctx)
            except Exception:
                assist = None
            if assist and assist.get("text"):
                return self._finish(sess, {"text": assist["text"],
                                           "chips": ["还有什么要注意的", "什么情况必须去医院"],
                                           "trace": assist.get("trace", [])},
                                    intent="agent_assist",
                                    meta={"red_flag": False, "special_groups": special,
                                          "engine": "agent-assist", "tools": assist.get("tools_used", [])},
                                    disclaimer=True)

        # 3) 身体档案
        prof = coach.parse_profile(text)
        if prof and (("height" in prof and "weight" in prof) or
                     (("weight" in prof or "height" in prof) and any(k in text for k in ["记录", "我的", "帮我算", "档案", "减脂", "减肥"]))):
            sess.profile.update(prof)
            r = coach.profile_reply(sess.profile, sess)
            if r:
                txt, panel = r
                return self._finish(sess, {"text": txt, "panel": panel,
                                           "chips": ["这一顿吃什么", "今日摄入统计"]},
                                    intent="profile",
                                    meta={"red_flag": False, "special_groups": special}, disclaimer=False)

        # 4) 饮食记录
        foods = food.find_foods(text)
        if foods and any(w in text for w in EAT_WORDS):
            return self._log_intake(sess, text, foods, special)

        # 5) 用药查询（具体药名优先）
        drugs = drug.find_drugs(text)
        if drugs:
            return self._answer_drug(sess, text, drugs, special)

        # 5.1) 用药通用原则（"癌痛能不能用止痛药""抗生素能停吗"这类按类提问）
        faq, faq_hits = drug_faq.match(text)
        if faq:
            txt, panel, chips = drug_faq.answer(faq)
            return self._finish(sess, {"text": txt, "panel": panel, "chips": chips},
                                intent="drug_faq",
                                meta={"red_flag": False, "special_groups": special}, disclaimer=True)

        # 6) 单条食物热量 / 歧义时交给语义层判断是"查热量"还是"记账"
        if foods and (any(w in text for w in CAL_WORDS) or len(foods) == 1):
            ambiguous = not any(w in text for w in (CAL_WORDS + EAT_WORDS))
            if ambiguous:
                sem, source = semantic.classify(text, context=ctx if self._need_ctx(text, ctx) else None)
                if sem and sem["confidence"] >= semantic.THRESHOLD and sem["intent"] in ("food_query", "intake_log"):
                    out = self._dispatch_semantic(sem, text, sess, special, source)
                    if out:
                        return out
            f, alias, pos = foods[0]
            if len(foods) > 1:
                items = []
                for fo, al, po in foods:
                    g, desc = food.parse_portion(text, fo, al, po)
                    items.append((fo, g, desc or ""))
                txt, total = food.multi_food_answer(items)
                return self._finish(sess, {"text": txt, "chips": ["这一顿吃什么", "今日摄入统计"]},
                                    intent="food_multi",
                                    meta={"red_flag": False, "special_groups": special}, disclaimer=False)
            txt, panel, chips = food.answer_food(text, f, alias, pos)
            return self._finish(sess, {"text": txt, "panel": panel, "chips": chips},
                                intent="food_query",
                                meta={"red_flag": False, "special_groups": special}, disclaimer=False)

        # 7) 配餐建议
        if any(w in text for w in MEAL_WORDS):
            return self._meal(sess, text, special)

        # 8) 摄入统计 / 清空
        if "清空" in text and ("记录" in text or "摄入" in text):
            sess.intake.clear()
            return self._finish(sess, {"text": "已清空今日饮食记录。重新开始记吧。",
                                       "chips": ["这一顿吃什么", "今日摄入统计"]},
                                intent="reset_intake",
                                meta={"red_flag": False, "special_groups": special}, disclaimer=False)
        if any(w in text for w in ["吃多了", "超标", "暴食", "罪恶感"]):
            txt = ("偶尔一次吃多完全不会毁掉你的进度，真正的问题是为了“补偿”而绝食或疯狂运动。\n"
                   "**接下来 24 小时这样做就够了**：\n"
                   "· 正常吃三餐，不要跳过任何一餐；\n"
                   "· 下一餐把油炸和主食各减 1/3，蛋白质和蔬菜不变；\n"
                   "· 多喝水，正常活动即可，不需要额外加练“还债”；\n"
                   "· 记录一下这次吃多的场景（熬夜？情绪？聚会？），比自责有用得多。")
            return self._finish(sess, {"text": txt,
                                       "chips": ["今日摄入统计", "这一顿吃什么"]},
                                intent="overeat", meta={"red_flag": False, "special_groups": special},
                                disclaimer=False)
        if any(w in text for w in ["统计", "还剩", "还能吃", "今天吃了多少", "今日摄入"]):
            return self._stats(sess, special)

        # 9) 外伤 / 家庭急救
        fa_entry, _how = firstaid.match(mtext)
        if fa_entry or firstaid.looks_like_firstaid(mtext):
            txt, panel, chips = firstaid.answer(mtext)
            return self._finish(sess, {"text": txt, "panel": panel, "chips": chips},
                                intent="firstaid",
                                meta={"red_flag": False, "special_groups": special}, disclaimer=True)

        # 10) 症状分诊（只有命中具体症状模式才直接作答）
        pats = symptom.match_patterns(mtext)
        if pats:
            txt, panel, chips = symptom.analyze(mtext)
            return self._finish(sess, {"text": txt, "panel": panel, "chips": chips},
                                intent="symptom",
                                meta={"red_flag": False, "special_groups": special}, disclaimer=True)

        # 11) 通用健康知识
        for key, tip in HEALTH_TIPS.items():
            if any(w in text for w in [key, key + "方法"]) or (key == "减肥" and "减脂" in text):
                return self._finish(sess, {"text": "\n".join(tip),
                                           "chips": ["这一顿吃什么", "帮我算一下每天能吃多少"]},
                                    intent="general", meta={"red_flag": False, "special_groups": special},
                                    disclaimer=False)

        # 12) 语义层兜底：规则没接住的"人话"交给模型分类，答案仍来自知识库
        sem, source = semantic.classify(text, context=ctx if self._need_ctx(text, ctx) else None)
        if sem and sem["confidence"] >= semantic.THRESHOLD and sem["intent"] != "out_of_scope":
            out = self._dispatch_semantic(sem, text, sess, special, source)
            if out:
                return out

        # 13) 检索增强：从知识库捞出相关条目，让模型组织语言（严格受控）
        grounded = answerer.grounded_answer(text)
        if grounded:
            ans, used = grounded
            return self._finish(sess, {"text": ans,
                                       "chips": ["还有什么要注意的", "什么情况必须去医院"]},
                                intent="grounded",
                                meta={"red_flag": False, "special_groups": special, "engine": "llm-rag",
                                      "used": used},
                                disclaimer=True)

        # 14) 最终兜底（带"你可能想问"的猜测）
        return self._finish(sess, self._fallback(text, sess), intent="fallback",
                            meta={"red_flag": False, "special_groups": special,
                                  "engine": source}, disclaimer=False)

    # ---------- 语义层分发 ----------
    def _dispatch_semantic(self, sem, text, sess, special, source):
        """把模型的分类结果落到知识库上。

        任何一个实体在知识库里对不上，就返回 None，让调用方回落到规则——
        宁可说"没听懂"，也不让模型自由发挥。
        """
        intent = sem["intent"]
        ent = sem.get("entity") or ""
        qty = sem.get("quantity") or ""
        engine = "mock" if sem.get("_mock") else "llm"
        base_meta = {"red_flag": False, "special_groups": special, "engine": engine}

        # 吃 / 查热量：用模型抽出的实体和数量重组查询，交给原有的解析逻辑
        if intent in ("food_query", "intake_log"):
            merged = (qty + ent).strip()
            if not merged:
                return None
            probe = ("我吃了" + merged) if intent == "intake_log" else merged
            foods = food.find_foods(probe)
            if not foods:
                foods = food.find_foods(text)
                probe = text
            if not foods:
                return None
            if intent == "intake_log":
                return self._log_intake(sess, probe, foods, special, meta=base_meta)
            f, alias, pos = foods[0]
            txt, panel, chips = food.answer_food(probe, f, alias, pos)
            return self._finish(sess, {"text": txt, "panel": panel, "chips": chips},
                                intent="food_query", meta=base_meta, disclaimer=False)

        if intent == "drug":
            drugs = drug.find_drugs(ent) or drug.find_drugs(text)
            if not drugs:
                return None
            return self._answer_drug(sess, text, drugs, special, meta=base_meta)

        if intent == "firstaid":
            txt, panel, chips = firstaid.answer(ent or text)
            return self._finish(sess, {"text": txt, "panel": panel, "chips": chips},
                                intent="firstaid", meta=base_meta, disclaimer=True)

        if intent == "symptom":
            # 用模型抽出的规范症状词补充原文，提升症状模式命中率
            merged = (ent + " " + text).strip() if ent else text
            txt, panel, chips = symptom.analyze(merged)
            return self._finish(sess, {"text": txt, "panel": panel, "chips": chips},
                                intent="symptom", meta=base_meta, disclaimer=True)

        if intent == "meal":
            return self._meal(sess, text, special, meta=base_meta)

        if intent == "stats":
            return self._stats(sess, special, meta=base_meta)

        if intent == "profile":
            prof = coach.parse_profile(text)
            if not prof:
                return None
            sess.profile.update(prof)
            r = coach.profile_reply(sess.profile, sess)
            if not r:
                return None
            txt, panel = r
            return self._finish(sess, {"text": txt, "panel": panel,
                                       "chips": ["这一顿吃什么", "今日摄入统计"]},
                                intent="profile", meta=base_meta, disclaimer=False)

        if intent == "general":
            return self._finish(sess, {"text": "这个问题我更建议先描述一下具体情况（比如目标、现状、时间），"
                                               "我再给针对性的说明。\n\n"
                                               "如果你问的是减脂、运动或睡眠，我可以直接讲方法。",
                                       "chips": ["怎么减肥", "运动怎么安排", "睡眠怎么改善"]},
                                intent="general", meta=base_meta, disclaimer=False)

        if intent == "chitchat":
            return self._finish(sess, self._greet(), intent="greeting", meta=base_meta, disclaimer=False)

        return None

    # ---------- 各模块 ----------
    def _need_ctx(self, text, ctx):
        """这句话是不是"追问"：短、且含指代词，就需要把上文一起给模型。"""
        if not ctx or len(text) > 16:
            return False
        return any(w in text for w in ("这", "那", "它", "要不要", "还要", "多久", "然后呢", "继续"))

    def _last_user(self, sess, n=2):
        """最近 n 条用户消息，拼起来把追问补全成完整句子。

        只取一条不够：连续追问两轮后，"多久"前面那句已经不含部位了，
        所以要把"头被门夹住"这类关键上下文也带上。
        """
        hist = list(getattr(sess, "history", []))[:-1]
        msgs = [t.strip() for r, t in hist if r == "user" and (t or "").strip()]
        if not msgs:
            return ""
        return "，".join(msgs[-n:])[:80]

    def _context(self, sess, turns=3):
        """拼最近几轮对话，供模型理解"这个/那要不要"这类追问。"""
        h = list(getattr(sess, "history", []))[:-1]   # 去掉本轮刚写入的用户消息
        if not h:
            return ""
        h = h[-turns * 2:]
        lines = []
        for role, txt in h:
            who = "用户" if role == "user" else "助手"
            clean = (txt or "").strip().replace("\n", " ")
            lines.append(f"{who}：{clean[:160]}")
        return "【对话历史】\n" + "\n".join(lines)

    def _compose(self, r):
        """把 safety.red_flag_reply / coach 返回的结构统一成输出协议。"""
        text = r.get("body") or r.get("text") or ""
        panel = None
        if r.get("title"):
            panel = {"title": r["title"], "subtitle": r.get("subtitle", ""),
                     "rows": [], "tags": [r.get("tag", "")] if r.get("tag") else [],
                     "level": r.get("level", "info")}
        return {"text": text, "panel": panel, "chips": ["什么情况必须去急诊", "最近的急诊在哪"]}

    def _answer_drug(self, sess, text, drugs, special, meta=None):
        if len(drugs) > 1:
            names = "、".join(d["name"] for d in drugs)
            txt, panel, chips = drug.answer_drug(drugs[0], text, special)
            extra = (f"\n\n⚠ 你同时提到了 **{names}**。多种药物同服需要评估相互作用，"
                     "尤其是退烧药与感冒药重复成分、抗生素与口服避孕药等组合，建议直接咨询药师。")
            txt += extra
            panel["rows"].append({"k": "同时提及", "v": names})
        else:
            txt, panel, chips = drug.answer_drug(drugs[0], text, special)
        for g in special:
            if g in safety.GROUP_ADVICE:
                if g == "儿童" and drugs[0]["name"] in drug.PEDIATRIC_RED:
                    continue
                txt += "\n⚠ " + safety.GROUP_ADVICE[g]
        return self._finish(sess, {"text": txt, "panel": panel, "chips": chips},
                            intent="drug", meta=meta or {"red_flag": False, "special_groups": special},
                            disclaimer=True)

    def _log_intake(self, sess, text, foods, special, meta=None):
        items, added = [], []
        for f, alias, pos in foods:
            g, desc = food.parse_portion(text, f, alias, pos)
            if not g:
                g = list(f["units"].values())[0] if f.get("units") else 100
            kcal = food.kcal_of(f, g)
            p, fa, c = food.macros_of(f, g)
            sess.add_intake(f["name"], g, kcal, p, fa, c)
            items.append((f, g, desc or ""))
            added.append(f"{f['name']} {desc + '（约%gg）' % g if desc else '%gg' % g}≈{kcal:g}kcal")

        txt, total = food.multi_food_answer(items)
        tk, tp, tf, tc = sess.totals()
        plan = coach.target_kcal(sess.profile) if sess.profile.get("weight") else None
        head = "已记入今日饮食：\n" + "\n".join("· " + a for a in added)
        tail = f"\n\n今日累计：**{tk:g} kcal**（蛋白质 {tp:g}g / 脂肪 {tf:g}g / 碳水 {tc:g}g）"
        if plan:
            left = plan - tk
            tail += f"\n目标 {plan:g} kcal，{'还剩 **%.0f kcal**' % left if left >= 0 else '已超出 **%.0f kcal**' % (-left)}"
            if left < 0:
                tail += "\n超出部分不必“第二天不吃”来惩罚自己，把下一餐的油和主食减一点即可。"
        else:
            tail += "\n想知道还能吃多少，告诉我身高体重，我帮你算每日目标。"
        return self._finish(sess, {"text": head + "\n" + txt + tail,
                                   "chips": ["这一顿吃什么", "今日摄入统计", "我吃多了怎么办"]},
                            intent="intake_log", meta=meta or {"red_flag": False, "special_groups": special},
                            disclaimer=False)

    def _meal(self, sess, text, special, meta=None):
        plan = coach.target_kcal(sess.profile) if sess.profile.get("weight") else None
        if not plan:
            txt = ("要给出配餐，我需要先知道你的身高和体重（可选：年龄、性别、目标）。\n"
                   "例如：\"我身高 165，体重 70，女，28 岁，想减脂\"。\n\n"
                   "先给一个通用参考：成年女性减脂期约 1400-1600 kcal/天，男性约 1700-1900 kcal/天，"
                   "具体取决于体重与活动量。")
            return self._finish(sess, {"text": txt,
                                       "chips": ["我身高 165，体重 70，女，28 岁，想减脂"]},
                                intent="meal", meta=meta or {"red_flag": False, "special_groups": special},
                                disclaimer=False)
        txt, panel = coach.meal_plan(plan, variety=("换" in text))
        return self._finish(sess, {"text": txt, "panel": panel,
                                   "chips": ["换一个配餐", "今日摄入统计", "我吃了" + "米饭 150g"]},
                            intent="meal", meta=meta or {"red_flag": False, "special_groups": special},
                            disclaimer=False)

    def _stats(self, sess, special, meta=None):
        tk, tp, tf, tc = sess.totals()
        items = sess.today()
        if not items:
            return self._finish(sess, {"text": "今天还没有记录饮食。告诉我\"我吃了…\"，我帮你记账并算热量。",
                                       "chips": ["我吃了两碗米饭和一份宫保鸡丁", "这一顿吃什么"]},
                                intent="stats", meta=meta or {"red_flag": False, "special_groups": special},
                                disclaimer=False)
        plan = coach.target_kcal(sess.profile) if sess.profile.get("weight") else None
        lines = [f"**今日已记录 {len(items)} 项，共 {tk:g} kcal**",
                 f"蛋白质 {tp:g}g / 脂肪 {tf:g}g / 碳水 {tc:g}g"]
        for i in items:
            lines.append(f"· {i['name']} {i['grams']:g}g — {i['kcal']:g} kcal")
        if plan:
            left = plan - tk
            lines.append("")
            lines.append(f"目标 {plan:g} kcal，" + (f"还剩 **{left:.0f} kcal**" if left >= 0
                                                  else f"已超出 **{-left:.0f} kcal**"))
            if left > 500:
                lines.append("距离目标还有较大空间，注意别靠零食填，优先蛋白质+蔬菜。")
        panel = {"title": "今日摄入", "subtitle": f"{tk:g} kcal",
                 "rows": [{"k": "热量", "v": f"{tk:g} kcal"},
                          {"k": "蛋白质", "v": f"{tp:g} g"},
                          {"k": "脂肪", "v": f"{tf:g} g"},
                          {"k": "碳水", "v": f"{tc:g} g"}],
                 "tags": ["饮食记录"]}
        return self._finish(sess, {"text": "\n".join(lines), "panel": panel,
                                   "chips": ["这一顿吃什么", "清空今日记录"]},
                            intent="stats", meta=meta or {"red_flag": False, "special_groups": special},
                            disclaimer=False)

    # ---------- 静态文案 ----------
    def _greet(self):
        return {"text": "你好，我是**Wenn健康助手**，可以帮你做三件事：\n"
                        "1. **算热量、配餐**：查食物热量、算份量、按目标给三餐方案；\n"
                        "2. **查药品**：作用、副作用、用法用量，以及能不能自己买；\n"
                        "3. **症状分诊**：根据你的描述给可能方向、建议科室和就医时机。\n\n"
                        "先告诉我身高体重，或者直接问点具体的。",
                "chips": ["我身高 170，体重 80，男，30 岁，想减脂", "布洛芬有什么副作用", "我头痛两天了"]}

    def _help(self):
        return {"text": "我能做的事：\n"
                        "**饮食**：\"一碗米饭多少热量\"、\"我吃了两碗米饭和一份宫保鸡丁\"、\"这一顿吃什么\"、\"今日摄入统计\"\n"
                        "**用药**：\"布洛芬的副作用\"、\"阿莫西林一次吃多少\"、\"这个药能自己买吗\"\n"
                        "**症状**：\"我发烧 38.5 度还咳嗽三天了\"、\"胃痛怎么办\"\n"
                        "**科普**：\"怎么减肥\"、\"运动怎么安排\"、\"熬夜有什么影响\"\n\n"
                        "说明：我只做健康科普与分诊建议，不做诊断、不开处方。",
                "chips": ["一碗米饭多少热量", "布洛芬有什么副作用", "我头痛两天了"]}

    def _fallback(self, text="", sess=None):
        """兜底回复：优先用一个具体问题换回准确答案，而不是甩一大段说明。

        顺序：
          1) 明显与健康无关 -> 说明边界；
          2) 能猜到你可能想问 -> 给候选 + 直接点选；
          3) 猜不到但属于健康话题 -> 只问一个最关键的问题（并记住上下文，下一轮自动合并）；
          4) 合并后仍然不行 -> 老实说没判断出来，给出就医指引。
        """
        if text and any(w in text for w in OFF_TOPIC_WORDS) and not any(w in text for w in HEALTH_WORDS):
            return {"text": "这个问题超出我的范围了——我是一个健康管理助手，只处理饮食、用药和身体不适相关的问题。\n\n"
                            "如果是身体上的问题，换个说法我大概率能接住。",
                    "chips": ["割伤了怎么止血", "一碗米饭多少热量", "布洛芬有什么副作用"]}

        if sess is not None and getattr(sess, "merged", False):
            sess.merged = False
            sess.pending = None
            return {"text": "我根据你补充的信息还是没能匹配到明确条目，不想给你猜出来的答案。\n\n"
                            "**建议直接走这两条路**：\n"
                            "· 症状明显或持续加重 → 全科医学科先看，必要时转专科；\n"
                            "· 不确定算不算急症 → 拨打 120 咨询或直接去急诊，宁可白跑一趟。",
                    "chips": ["什么情况必须去急诊", "帮我算一下今天还能吃多少"]}

        best = []
        if text:
            scored = []
            for label, example in EXAMPLES:
                scored.append((nlu.similarity(text, example), label, example))
            scored.sort(key=lambda x: -x[0])
            best = [s for s in scored[:2] if s[0] >= 0.18]

        # 能猜到你在问什么：给候选，不追问
        if best:
            lines = ["这句话我没完全确定，但**可能是这几类问题**："]
            for score, label, example in best:
                lines.append(f"· {label}——你是想问\"{example}\"这种吗？")
            lines.append("")
            lines.append("直接点下面的例子最快；如果是别的问题，补一句\"哪里、怎么了、多久了\"，我就能接上。")
            return {"text": "\n".join(lines), "chips": [b[2] for b in best]}

        # 猜不到但属于健康话题：只问一个最关键的问题，并记住上下文
        q, chips = self._clarify(text)
        if sess is not None:
            sess.pending = {"text": text}
        return {"text": "我想确认一个信息，才能给出准确的处理建议：\n\n**" + q + "**",
                "chips": chips}

    BODY_PARTS = ["头", "脸", "眼", "耳", "鼻", "牙", "嘴", "喉", "手", "脚", "腿", "腰", "背",
                  "脖子", "肩", "关节", "肚子", "腹", "胸", "皮肤", "指", "膝", "腕", "踝"]
    HOW_WORDS = ["撞", "夹", "割", "划", "烫", "扭", "砸", "咬", "摔", "压", "蜇", "卡", "噎", "进", "扎"]

    def _clarify(self, text):
        """挑一个最能补齐信息的问题。

        要先分清"外伤"还是"内科不适"——对"耳朵疼"问"是撞到还是夹到"
        属于答非所问，比沉默更伤体验。
        """
        injury_like = any(w in text for w in self.HOW_WORDS) or \
            any(w in text for w in ["伤", "血", "劈", "裂", "碰"])
        has_body = any(w in text for w in self.BODY_PARTS)

        if not injury_like and any(w in text for w in SYMPTOM_WORDS):
            return ("持续多久了？有没有发热、肿胀、活动受限，或者受伤过？",
                    ["两天了，没别的", "一周了，还发烧", "摔过一跤之后开始的"])

        if has_body and not injury_like:
            return ("是怎么弄的？（撞到 / 夹到 / 割伤 / 烫伤 / 扭伤）",
                    ["撞到的", "夹到的", "割伤", "烫伤"])
        if injury_like and not has_body:
            return ("是哪个部位？（头 / 手指 / 脚踝 / 眼睛 / 牙齿）",
                    ["头", "手指", "脚踝", "眼睛"])
        if has_body and injury_like:
            return ("现在是什么情况？（有没有出血、肿胀、动不了、发热）",
                    ["有出血", "肿起来了", "动不了"])
        return ("能说具体一点吗：哪个部位、怎么弄的、多久了？",
                ["手指被门夹了", "头撞到墙了", "脚踝扭了"])

    # ---------- 收尾：统一附加免责声明 ----------
    def _finish(self, sess, payload, intent, meta, disclaimer):
        if disclaimer:
            text = payload.get("text", "")
            if safety.DISCLAIMER not in text:
                payload["text"] = text + "\n\n*" + safety.DISCLAIMER + "*"
        payload.setdefault("chips", [])
        payload["meta"] = dict(meta, intent=intent)
        sess.history.append(("assistant", payload.get("text", "")))
        return payload
