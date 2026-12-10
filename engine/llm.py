"""大模型接入层：只负责「听懂人话」，不负责给医学结论。

支持两种后端，共用 OpenAI 风格的 /chat/completions 接口：
  · 讯飞星火 HTTP 版（默认，协办方，答辩加分）
  · 任意 OpenAI 兼容服务（DeepSeek / 通义 / 本地 vLLM ...）

配置优先级：环境变量 > config.json > 未配置（自动降级为纯规则，功能不受影响）

相关环境变量：
  SPARK_API_PASSWORD   星火 HTTP 接口的 APIPassword（控制台「星火认知大模型」页可复制）
  LLM_BASE_URL         自定义 OpenAI 兼容地址，如 https://api.deepseek.com/v1
  LLM_API_KEY          自定义服务的 key
  LLM_MODEL            模型名，默认 generalv3.5
  LLM_DISABLE=1        强制关闭模型，回到纯规则
"""

import json
import os
import time
import urllib.error
import urllib.request

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")

DEFAULTS = {
    "base_url": "https://spark-api-open.xf-yun.com/v1",
    "model": "generalv3.5",
    "api_password": "",
    "timeout": 8,
    "app_id": "",
    "api_key": "",
    "api_secret": "",
    "enable_thinking": False,   # 星辰 MaaS 的推理模型默认会"思考"，吃满 max_tokens，需要显式关闭
    "max_tokens": 800,
}

LOCAL_HINTS = ("127.0.0.1", "localhost", "0.0.0.0", "::1")


def _is_local(url):
    return any(h in url for h in LOCAL_HINTS)


def _load_config():
    cfg = dict(DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg.update({k: v for k, v in json.load(f).items() if v not in ("", None)})
        except Exception:
            pass
    # 环境变量覆盖
    if os.environ.get("LLM_DISABLE") == "1":
        cfg["api_password"] = ""
    if os.environ.get("SPARK_API_PASSWORD"):
        cfg["api_password"] = os.environ["SPARK_API_PASSWORD"]
    if os.environ.get("LLM_BASE_URL"):
        cfg["base_url"] = os.environ["LLM_BASE_URL"].rstrip("/")
    if os.environ.get("LLM_API_KEY"):
        cfg["api_password"] = os.environ["LLM_API_KEY"]
    if os.environ.get("LLM_MODEL"):
        cfg["model"] = os.environ["LLM_MODEL"]
    if os.environ.get("SPARK_APP_ID"):
        cfg["app_id"] = os.environ["SPARK_APP_ID"]
    if os.environ.get("SPARK_API_KEY"):
        cfg["api_key"] = os.environ["SPARK_API_KEY"]
    if os.environ.get("SPARK_API_SECRET"):
        cfg["api_secret"] = os.environ["SPARK_API_SECRET"]
    return cfg


class LLMClient:
    """极简 OpenAI 兼容客户端（只用标准库，避免装依赖）。

    本地端点（Ollama / LM Studio / llama.cpp server）不需要 key，
    启动时探测一次 /models，探到就自动启用，探不到就退回纯规则。
    """

    def __init__(self):
        self.cfg = _load_config()
        self.key = self.cfg.get("api_password") or ""
        self.local = _is_local(self.cfg.get("base_url", ""))
        self.enabled = bool(self.key) or self.local
        self._probed = not self.local
        self.last_error = ""
        self.last_raw = ""

    @property
    def model(self):
        return self.cfg.get("model", "generalv3.5")

    def ensure_ready(self):
        """本地端点做一次可达性探测（0.8 秒超时），结果缓存。"""
        if self._probed or not self.local:
            return self.enabled
        self._probed = True
        url = self.cfg["base_url"].rstrip("/") + "/models"
        try:
            with urllib.request.urlopen(url, timeout=0.8) as r:
                data = json.loads(r.read().decode("utf-8"))
            models = [m.get("id") for m in (data.get("data") or [])]
            if models:
                # 模型名对不上时自动纠偏：先精确匹配，再前缀匹配，最后退到第一个
                want = self.cfg.get("model") or ""
                if want and want not in models:
                    cand = [m for m in models if m.split(":")[0] == want.split(":")[0]]
                    self.cfg["model"] = cand[0] if cand else models[0]
                    if not cand:
                        self.last_error = f"配置的模型 {want} 不存在，已改用 {models[0]}"
                self.enabled = True
                return True
            self.last_error = "本地端点在线，但没有可用模型（先 ollama pull）"
            self.enabled = False
        except Exception as e:
            self.last_error = f"本地端点不可达：{type(e).__name__}"
            self.enabled = False
        return self.enabled

    def status(self):
        return {"enabled": self.enabled, "model": self.model if self.enabled else None,
                "base_url": self.cfg.get("base_url"), "local": self.local,
                "last_error": self.last_error}

    def chat_text(self, system, user, temperature=0.3, max_tokens=None):
        """要一段自然语言（不要求 JSON）时用这个。"""
        if not self.enabled or not self.ensure_ready():
            return None
        try:
            data = self._post(system, user, temperature, max_tokens)
            if not data:
                return None
            return (data["choices"][0]["message"].get("content") or "").strip()
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}"
            return None

    def _post(self, system, user, temperature, max_tokens):
        url = self.cfg["base_url"].rstrip("/") + "/chat/completions"
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "temperature": temperature,
            "max_tokens": max_tokens or self.cfg.get("max_tokens", 800),
            "stream": False,
        }
        if "maas" in self.cfg.get("base_url", ""):
            payload["enable_thinking"] = bool(self.cfg.get("enable_thinking", False))
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = "Bearer " + self.key
        req = urllib.request.Request(
            url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.cfg.get("timeout", 8) * 3) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if "choices" not in data:
            code = data.get("code")
            self.last_error = f"服务返回错误 {code}: {data.get('message') or str(data)[:120]}"
            return None
        return data

    def chat_json(self, system, user, temperature=0.05, max_tokens=None):
        """调用模型并返回解析后的 dict；任何失败都返回 None（调用方回落到规则）。"""
        if not self.enabled or not self.ensure_ready():
            return None
        try:
            data = self._post(system, user, temperature, max_tokens)
            if not data:
                return None
            content = data["choices"][0]["message"].get("content") or ""
            if not content:
                reason = data["choices"][0].get("finish_reason")
                if reason == "length":
                    self.last_error = "输出被截断：模型思考占满了 token，可增大 max_tokens 或关闭 enable_thinking"
                else:
                    self.last_error = "返回内容为空"
                return None
            self.last_raw = content
            return _parse_json_block(content)
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "ignore")[:200]
            except Exception:
                pass
            self.last_error = f"HTTP {e.code} {body}"
            return None
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}"
            return None


def _parse_json_block(text):
    """从模型输出里抠出 JSON（容忍 ```json 包裹、前后废话）。"""
    if not text:
        return None
    t = text.strip()
    if t.startswith("```"):
        t = t.split("```")[1] if "```" in t[3:] else t.strip("`")
        t = t.replace("json", "", 1).strip()
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(t[start:end + 1])
    except Exception:
        return None


_CLIENT = None


def get_client():
    global _CLIENT
    if _CLIENT is None:
        cfg = _load_config()
        # 三件套齐全 -> 走星火 WebSocket 版（控制台只给 AppID/APIKey/APISecret 的账号）
        if cfg.get("app_id") and cfg.get("api_key") and cfg.get("api_secret"):
            from .spark_ws import SparkWSClient
            _CLIENT = SparkWSClient(cfg["app_id"], cfg["api_key"], cfg["api_secret"],
                                    model=cfg.get("model") or "generalv3.5",
                                    timeout=cfg.get("timeout", 15))
        else:
            _CLIENT = LLMClient()
    return _CLIENT
