"""Local-only QQ C2C worker. The web server owns exactly one connection."""

import hashlib
import json
import logging
import queue
import re
import threading
import time

import httpx
import diagnostics

from .delivery import send_part
from .qq_messages import payloads, qq_text as qq_text, send_delay
from .official_gateway import (
    GatewaySession,
    GatewayReconnect,
    GatewayError,
    run_gateway,
)

LOG = logging.getLogger("myai.qq")


class LocalBot:
    def __init__(self, app, credentials, bridge_key):
        self.app = app
        self.credentials = credentials
        self.app_id = credentials["appId"]
        self.qq = httpx.Client(
            base_url="https://api.bot.qq.com", trust_env=False, timeout=12
        )
        self.local = httpx.Client(
            transport=httpx.WSGITransport(app=app),
            base_url="http://localhost",
            headers={"Authorization": "Bearer " + bridge_key},
        )
        self.jobs = queue.Queue(maxsize=16)
        self.lock = threading.Lock()
        self.expires = 0
        self.stop = threading.Event()
        self.session = GatewaySession()
        self.disconnected = None
        self.delay = 2

    def token(self):
        with self.lock:
            if time.monotonic() >= self.expires:
                result = self.qq.post("/app/getAppAccessToken", json=self.credentials)
                data = result.raise_for_status().json()
                self.access = data["access_token"]
                self.expires = time.monotonic() + int(data["expires_in"]) - 60
            return self.access

    def request(self, method, path, **kwargs):
        for attempt in range(2):
            token = self.token()
            response = self.qq.request(
                method, path, headers={"Authorization": "QQBot " + token}, **kwargs
            )
            if response.status_code != 401 or attempt:
                return response.raise_for_status().json()
            with self.lock:
                self.expires = 0

    def enqueue(self, packet):
        if packet.get("t") != "C2C_MESSAGE_CREATE":
            return
        try:
            self.jobs.put_nowait((packet["d"], diagnostics.Trace("QQ")))
        except queue.Full:
            diagnostics.gateway("队列已满")
            LOG.warning("QQ 私聊队列已满，跳过新消息")

    def deliver(self, data):
        data, trace = (
            data if isinstance(data, tuple) else (data, diagnostics.Trace("QQ"))
        )
        trace.step("排队", trace.start)
        token = diagnostics.bridge.set(trace)
        try:
            self._deliver(data, trace)
            if not trace.attempted and trace.status == "成功":
                trace.status = "忽略"
        except Exception as exc:
            if trace.status == "成功":
                trace.status = "处理失败"
            trace.step("处理异常", detail=diagnostics.failure(exc))
            raise
        finally:
            diagnostics.bridge.reset(token)
            trace.finish()

    def _deliver(self, data, trace):
        author = data.get("author")
        uid = author.get("user_openid") if isinstance(author, dict) else None
        mid = data.get("id")
        if not isinstance(uid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", uid):
            return
        if not isinstance(mid, str) or not 1 <= len(mid) <= 2048:
            return

        def scoped(value):
            return self.app_id + "_" + hashlib.sha256(value.encode()).hexdigest()

        def send(reply):
            messages = payloads(mid, reply)
            for message in messages:
                if delay := send_delay(message):
                    start = time.monotonic()
                    time.sleep(delay)
                    trace.step("QQ 分条等待", start)
                send_part(
                    scoped(mid),
                    trace,
                    message["msg_seq"],
                    len(messages),
                    lambda message=message: self.request(
                        "POST",
                        f"/v2/users/{uid}/messages",
                        timeout=5,
                        json=message,
                    ),
                )

        trace.sender = send
        response = self.local.post(
            "/internal/qq",
            json={
                "uid": scoped(uid),
                "id": scoped(mid),
                "text": str(data.get("content") or "")[:12000],
                "attachments": data.get("attachments") or [],
            },
        )
        if trace.attempted:
            return
        if response.status_code == 400:
            reply = response.json()["error"]
        elif response.status_code == 502:
            reply = "上游服务暂时不可用，请稍后重发。"
        else:
            reply = response.raise_for_status().json().get("reply")
        if reply:
            trace.send(reply)

    def process(self):
        while True:
            try:
                self.deliver(self.jobs.get())
            except Exception as exc:  # noqa: BLE001 - isolate worker failures without logging sensitive data
                LOG.warning("QQ 私聊处理失败 %s", type(exc).__name__)

    def ready(self):
        self.delay = 2
        self.app.config["QQ_STATUS"] = "已连接"
        duration = (
            round((time.monotonic() - self.disconnected) * 1000)
            if self.disconnected is not None
            else 0
        )
        self.disconnected = None
        diagnostics.gateway("已连接", self.session.last_ready, duration)
        LOG.info(
            "QQ gateway ready mode=%s downtime_ms=%s", self.session.last_ready, duration
        )

    def listen(self):
        self.delay = 2
        while not self.stop.is_set():
            try:
                gateway = self.request("GET", "/gateway")["url"]
                run_gateway(
                    gateway,
                    self.token(),
                    self.enqueue,
                    self.stop,
                    session=self.session,
                    on_ready=self.ready,
                )
            except Exception as exc:  # noqa: BLE001 - isolate worker failures without logging sensitive data
                self.app.config["QQ_STATUS"] = "连接中断，正在重试"
                if self.disconnected is None:
                    self.disconnected = time.monotonic()
                reason = diagnostics.failure(exc)
                if isinstance(exc, GatewayReconnect):
                    reason = exc.reason
                    if exc.code is not None:
                        reason += " " + str(exc.code)
                elif isinstance(exc, GatewayError):
                    reason = "网关鉴权或协议异常"
                detail = f"{reason}，{self.delay} 秒后重试，" + (
                    "尝试恢复" if self.session.session_id else "重新建立"
                )
                diagnostics.gateway("中断", detail)
                LOG.warning("QQ 网关连接失败 %s", detail)
                self.stop.wait(self.delay)
                self.delay = min(self.delay * 2, 120)

    def start(self):
        self.app.config.update(QQ_APP_ID=self.app_id, QQ_STATUS="连接中")
        for target in (self.process, self.listen):
            threading.Thread(target=target, daemon=True).start()


def start_bot(app, root):
    credentials = json.loads((root / "qq-bot.json").read_text(encoding="utf-8-sig"))
    app_id = credentials["appId"]
    secret = credentials["clientSecret"]
    if (
        not re.fullmatch(r"[0-9]{1,20}", app_id)
        or not isinstance(secret, str)
        or not secret.strip()
    ):
        raise ValueError("QQ 配置无效")
    LocalBot(
        app,
        {"appId": app_id, "clientSecret": secret},
        (root / "bridge.key").read_text().strip(),
    ).start()
