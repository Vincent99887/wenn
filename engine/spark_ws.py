"""星火 WebSocket 版客户端（纯标准库实现，不依赖 websocket-client）。

为什么需要它：讯飞控制台里"服务接口认证信息"分两套——
  · HTTP 版：只需要 APIPassword（Bearer 认证）
  · WebSocket 版：需要 AppID + APIKey + APISecret，并用 HMAC-SHA256 签名
很多账号只给后者，所以这里完整实现签名 + WebSocket 握手 + 帧收发。

协议要点（别改错）：
  1) signature_origin = "host: {host}\ndate: {date}\nGET {path} HTTP/1.1"
  2) signature = base64(hmac_sha256(api_secret, signature_origin))
  3) authorization_origin = 'api_key="...", algorithm="hmac-sha256",
        headers="host date request-line", signature="..."'
  4) authorization = base64(authorization_origin)
  5) 最终 URL 带 authorization / date / host 三个查询参数
"""

import base64
import hashlib
import hmac
import json
import os
import socket
import ssl
import time
from email.utils import formatdate
from urllib.parse import urlencode, urlparse

# 模型名 -> (WebSocket 路径, 请求里的 domain)
ENDPOINTS = {
    "lite":        ("/v1.1/chat", "lite"),
    "generalv3":   ("/v3.1/chat", "generalv3"),
    "generalv3.5": ("/v3.5/chat", "generalv3.5"),
    "max-32k":     ("/v3.5/chat", "max-32k"),
    "4.0Ultra":    ("/v4.0/chat", "4.0Ultra"),
}

HOST = "spark-api.xf-yun.com"


def _auth_url(app_id, api_key, api_secret, model):
    path, _domain = ENDPOINTS.get(model, ENDPOINTS["generalv3.5"])
    date = formatdate(timeval=None, localtime=False, usegmt=True)
    origin = f"host: {HOST}\ndate: {date}\nGET {path} HTTP/1.1"
    sig = base64.b64encode(
        hmac.new(api_secret.encode(), origin.encode(), hashlib.sha256).digest()).decode()
    auth_origin = (f'api_key="{api_key}", algorithm="hmac-sha256", '
                   f'headers="host date request-line", signature="{sig}"')
    auth = base64.b64encode(auth_origin.encode()).decode()
    query = urlencode({"authorization": auth, "date": date, "host": HOST})
    return f"wss://{HOST}{path}?{query}"


# ---------------- 极简 WebSocket 客户端 ----------------

def _ws_open(url, timeout=10):
    u = urlparse(url)
    host = u.hostname
    secure = (u.scheme == "wss")
    port = u.port or (443 if secure else 80)
    path = u.path + ("?" + u.query if u.query else "")

    sock = socket.create_connection((host, port), timeout=timeout)
    if secure:
        ctx = ssl.create_default_context()
        sock = ctx.wrap_socket(sock, server_hostname=host)

    key = base64.b64encode(os.urandom(16)).decode()
    req = (f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\n"
           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
           f"Sec-WebSocket-Version: 13\r\n\r\n")
    sock.sendall(req.encode())

    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise ConnectionError("握手时连接被关闭")
        buf += chunk
    head, rest = buf.split(b"\r\n\r\n", 1)
    if b"101" not in head.split(b"\r\n")[0]:
        raise ConnectionError("握手失败：" + head.split(b"\r\n")[0].decode("latin-1", "ignore"))
    return sock, rest


def _send_text(sock, text):
    payload = text.encode("utf-8")
    header = bytearray([0x81])  # FIN + text
    n = len(payload)
    mask_bit = 0x80
    if n < 126:
        header.append(mask_bit | n)
    elif n < 65536:
        header.append(mask_bit | 126)
        header += n.to_bytes(2, "big")
    else:
        header.append(mask_bit | 127)
        header += n.to_bytes(8, "big")
    key = os.urandom(4)
    header += key
    masked = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
    sock.sendall(bytes(header) + masked)


class _Reader:
    """按需从 socket 读取完整帧。"""

    def __init__(self, sock, leftover=b""):
        self.sock = sock
        self.buf = leftover

    def _need(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("连接被关闭")
            self.buf += chunk

    def read_frame(self):
        self._need(2)
        b0, b1 = self.buf[0], self.buf[1]
        opcode = b0 & 0x0F
        masked = b1 & 0x80
        ln = b1 & 0x7F
        off = 2
        if ln == 126:
            self._need(4)
            ln = int.from_bytes(self.buf[2:4], "big")
            off = 4
        elif ln == 127:
            self._need(10)
            ln = int.from_bytes(self.buf[2:10], "big")
            off = 10
        mask_key = b""
        if masked:
            self._need(off + 4)
            mask_key = self.buf[off:off + 4]
            off += 4
        self._need(off + ln)
        data = self.buf[off:off + ln]
        self.buf = self.buf[off + ln:]
        if masked and mask_key:
            data = bytes(b ^ mask_key[i % 4] for i, b in enumerate(data))
        return opcode, data

    def send_pong(self, data):
        payload = data
        header = bytearray([0x8A])
        n = len(payload)
        header.append(0x80 | n if n < 126 else 0x80 | 126)
        if n >= 126:
            header += n.to_bytes(2, "big")
        key = os.urandom(4)
        header += key
        self.sock.sendall(bytes(header) + bytes(b ^ key[i % 4] for i, b in enumerate(payload)))


# ---------------- 业务封装 ----------------

class SparkWSClient:
    """与 LLMClient 保持同样的调用面：chat_json(system, user) -> dict | None。"""

    def __init__(self, app_id, api_key, api_secret, model="generalv3.5", timeout=15):
        self.app_id = app_id
        self.api_key = api_key
        self.api_secret = api_secret
        self.cfg = {"model": model, "timeout": timeout}
        self.enabled = bool(app_id and api_key and api_secret)
        self.local = False
        self.last_error = ""

    @property
    def model(self):
        return self.cfg.get("model", "generalv3.5")

    def ensure_ready(self):
        if not self.enabled:
            self.last_error = "缺少 AppID / APIKey / APISecret"
        return self.enabled

    def status(self):
        return {"enabled": self.enabled, "model": self.model,
                "base_url": f"wss://{HOST}", "local": False,
                "provider": "spark-ws", "last_error": self.last_error}

    def chat_json(self, system, user, temperature=0.2, max_tokens=512):
        if not self.ensure_ready():
            return None
        full = _auth_url(self.app_id, self.api_key, self.api_secret, self.model)
        override = os.environ.get("SPARK_WS_URL")
        if override:
            # 测试时只替换地址，签名参数仍然带上（这样签名逻辑也能被测到）
            query = full.split("?", 1)[1] if "?" in full else ""
            url = override + (("&" if "?" in override else "?") + query if query else "")
        else:
            url = full
        content = (system + "\n\n" + user).strip() if system else user
        domain = ENDPOINTS.get(self.model, ENDPOINTS["generalv3.5"])[1]
        payload = {
            "header": {"app_id": self.app_id, "uid": "health-agent"},
            "parameter": {"chat": {"domain": domain, "temperature": temperature,
                                   "max_tokens": max_tokens}},
            "payload": {"message": {"text": [{"role": "user", "content": content}]}},
        }

        sock = None
        try:
            sock, rest = _ws_open(url, timeout=self.cfg.get("timeout", 15))
            reader = _Reader(sock, rest)
            _send_text(sock, json.dumps(payload, ensure_ascii=False))

            chunks = []
            while True:
                opcode, data = reader.read_frame()
                if opcode == 0x8:            # close
                    break
                if opcode == 0x9:            # ping
                    reader.send_pong(data)
                    continue
                if opcode not in (0x1, 0x0):
                    continue
                try:
                    msg = json.loads(data.decode("utf-8"))
                except Exception:
                    continue
                header = msg.get("header") or {}
                code = header.get("code", 0)
                if code not in (0, None):
                    self.last_error = f"星火错误 {code}: {header.get('message', '')}"
                    return None
                for ch in ((msg.get("payload") or {}).get("choices") or []):
                    for t in (ch.get("text") or []):
                        chunks.append(t.get("content") or "")
                if header.get("status") == 2:
                    break
            text = "".join(chunks).strip()
            if not text:
                self.last_error = "返回内容为空"
                return None
            from .llm import _parse_json_block
            return _parse_json_block(text)
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}"
            return None
        finally:
            try:
                if sock:
                    sock.close()
            except Exception:
                pass
