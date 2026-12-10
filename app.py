# -*- coding: utf-8 -*-
"""Wenn健康助手 —— 本地 Web 服务（仅用 Python 标准库，零依赖）。

启动：双击 run.cmd，或命令行执行 python app.py
访问：http://127.0.0.1:8765
"""

import json
import os
import socket
import sys
import threading
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from engine import Agent  # noqa: E402

BASE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(BASE, "web")
PORT = int(os.environ.get("PORT", "8765"))
# 默认只监听本机；设 HOST=0.0.0.0 后，同一 Wi-Fi 下的手机/电脑也能访问（答辩演示用）
HOST = os.environ.get("HOST", "127.0.0.1")


def lan_ip():
    """取本机局域网地址，不依赖 DNS。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return None

agent = Agent()
_lock = threading.Lock()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=WEB, **kw)

    def log_message(self, fmt, *args):  # 安静一点，避免刷屏
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/state":
            sid = (parse_qs(urlparse(self.path).query).get("sid") or ["default"])[0]
            sess = agent.store.get(sid)
            return self._json(sess.snapshot())
        if path == "/api/info":
            from engine import llm, semantic, food, drug, firstaid
            c = llm.get_client()
            c.ensure_ready()          # 先探测再报告，避免界面上显示"已就绪"其实没通
            return self._json({
                "engine": c.status(),
                "semantic_threshold": semantic.THRESHOLD,
                "kb": {"foods": len(food.FOODS), "drugs": len(drug.DRUGS),
                       "firstaid": len(firstaid.ENTRIES)},
            })
        if path == "/api/lan":
            ip = lan_ip()
            return self._json({"lan": f"http://{ip}:{PORT}" if ip else None,
                               "local": f"http://127.0.0.1:{PORT}", "port": PORT,
                               "lan_enabled": HOST in ("0.0.0.0", "")})
        if path == "/api/health":
            return self._json({"ok": True})
        return super().do_GET()

    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            return self._json({"error": "bad json"}, 400)

        if path == "/api/chat":
            msg = (data.get("message") or "").strip()
            sid = data.get("sid") or "default"
            with _lock:
                payload = agent.respond(msg, sid)
            return self._json(payload)

        if path == "/api/reset":
            sid = data.get("sid") or "default"
            agent.store.reset(sid)
            return self._json({"ok": True})

        if path == "/api/mode":
            sid = data.get("sid") or "default"
            sess = agent.store.get(sid)
            sess.deep = bool(data.get("deep"))
            return self._json({"ok": True, "deep": sess.deep})

        return self._json({"error": "not found"}, 404)


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    local = "http://127.0.0.1:%d" % PORT
    share = ("http://%s:%d" % (lan_ip(), PORT)) if (lan_ip() and HOST in ("0.0.0.0", "")) else None

    print("=" * 52)
    print("  Wenn健康助手 已启动")
    print("  本机访问： %s" % local)
    if share:
        print("  同一 Wi-Fi 下其它设备： %s" % share)
        print("  （首次运行如弹出防火墙提示，请允许“专用网络”）")
    else:
        print("  想让别人访问：关闭后运行 run_lan.cmd（同 Wi-Fi 即可）")
    print("  关闭此窗口即停止服务")
    print("=" * 52)

    if os.environ.get("NO_BROWSER") != "1":
        threading.Timer(1.0, lambda: webbrowser.open(local)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
