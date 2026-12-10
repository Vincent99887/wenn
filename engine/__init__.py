"""健康智能体引擎包。

模块划分：
  safety.py   安全护栏（红旗症状、特殊人群、免责声明）
  router.py   意图识别
  food.py     食物热量与份量换算
  drug.py     药品说明书检索
  symptom.py  症状分诊
  coach.py    减脂/配餐计算
  session.py  会话状态
  agent.py    编排入口
"""

from .agent import Agent

__all__ = ["Agent"]
