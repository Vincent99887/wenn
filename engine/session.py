"""会话状态：身体档案 + 当日饮食记录（内存存储，单机演示足够）。"""

import datetime
import threading


class Session:
    def __init__(self, sid):
        self.sid = sid
        self.profile = {}
        self.intake = []          # [{name, grams, kcal, p, f, c}]
        self.day = datetime.date.today().isoformat()
        self.history = []
        self.deep = True           # 智能体模式默认开启；关掉则走规则快答
        self.pending = None        # 待澄清上下文：{"text": 上一轮原话}
        self.merged = False        # 本轮是否是"澄清后合并"的输入，防止反复追问

    def _roll_day(self):
        today = datetime.date.today().isoformat()
        if today != self.day:
            self.day = today
            self.intake = []

    def add_intake(self, name, grams, kcal, p=0, f=0, c=0):
        self._roll_day()
        self.intake.append({"name": name, "grams": round(grams, 1), "kcal": round(kcal, 1),
                            "p": p, "f": f, "c": c})

    def today(self):
        self._roll_day()
        return self.intake

    def totals(self):
        items = self.today()
        return (round(sum(i["kcal"] for i in items), 1),
                round(sum(i["p"] for i in items), 1),
                round(sum(i["f"] for i in items), 1),
                round(sum(i["c"] for i in items), 1))

    def snapshot(self):
        kcal, p, f, c = self.totals()
        return {"profile": self.profile, "date": self.day, "deep": self.deep,
                "intake": self.today(),
                "total": {"kcal": kcal, "protein": p, "fat": f, "carb": c}}


class SessionStore:
    def __init__(self):
        self._d = {}
        self._lock = threading.Lock()

    def get(self, sid):
        with self._lock:
            if sid not in self._d:
                self._d[sid] = Session(sid)
            return self._d[sid]

    def reset(self, sid):
        with self._lock:
            self._d[sid] = Session(sid)
            return self._d[sid]
