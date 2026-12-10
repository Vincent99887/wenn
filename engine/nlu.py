"""轻量中文理解辅助：同义词归一 + 字符二元组相似度。

为什么需要它（答辩要点）：
纯关键词路由一定会被口语表达打败——用户不会说"鼻出血"，他会说"流鼻血"；
不会说"指甲断裂"，他会说"指甲盖劈了"。所以加了两层廉价但有效的补偿：
  1) 同义词归一：把常见口语映射到知识库里的标准说法；
  2) 二元组相似度：关键词都没命中时，用字面相似度找最接近的条目，
     并且只在分数明显高于阈值时才采纳，避免"乱猜"。
"""

import re

# 口语 -> 标准说法（在匹配前做一次替换）
SYNONYMS = [
    (r"指甲盖?(劈了|劈裂|裂了|断了)", "指甲劈裂"),
    (r"拉肚子|窜稀|闹肚子", "腹泻"),
    (r"嗓子疼|喉咙痛|嗓子发炎", "咽痛"),
    (r"烧到|发烧|发热了", "发热"),
    (r"崴了?脚|崴脚", "扭伤"),
    (r"割破|划破|切到", "割伤"),
    (r"流鼻血|出鼻血", "鼻出血"),
    (r"噎着|噎到|卡喉咙", "异物卡喉"),
    (r"我改怎么|我该怎么", "我该怎么"),
    (r"怎么办啊|咋办|咋整", "怎么处理"),
    (r"头有点晕|头晕晕", "头晕"),
    (r"胃不舒服|胃难受", "胃痛"),
    (r"总是很累|很累|疲乏|没力气|没劲|容易累|浑身没劲", "乏力"),
    (r"鼻孔出血|鼻子出血|鼻血", "鼻出血"),
    (r"手指甲|脚指甲", "指甲"),
]


def normalize(text):
    """把口语说法归一化，用于后续匹配（不改变展示给用户的原文）。"""
    out = text
    for pattern, repl in SYNONYMS:
        out = re.sub(pattern, repl, out)
    return out


def bigrams(s):
    s = re.sub(r"[\s，。！？、,.!?~]", "", s)
    return {s[i:i + 2] for i in range(len(s) - 1)} if len(s) > 1 else {s}


def similarity(a, b):
    """字符二元组 Jaccard 相似度，0-1。"""
    A, B = bigrams(a), bigrams(b)
    if not A or not B:
        return 0.0
    return len(A & B) / len(A | B)


def best_fuzzy(text, candidates, threshold=0.42):
    """candidates: [(name, [keywords], payload)]，返回 (score, payload) 或 (0, None)。

    对每个候选取其名称与关键词里与输入最相似的一个作为该候选得分。
    """
    best = (0.0, None)
    for name, keywords, payload in candidates:
        score = max([similarity(text, name)] + [similarity(text, k) for k in keywords] or [0])
        if score > best[0]:
            best = (score, payload)
    if best[0] < threshold:
        return 0.0, None
    return best
