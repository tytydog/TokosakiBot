"""One bounded QQ official gateway connection; callers own reconnect backoff."""

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from threading import Event
from urllib.parse import urlsplit

from websockets.exceptions import ConnectionClosed, WebSocketException
from websockets.sync.client import connect

_WIRE_LOGGER = logging.getLogger("myai.qq.wire")
_WIRE_LOGGER.disabled = True
_WIRE_LOGGER.propagate = False
_MAX_FRAME = 65536
_HOSTS = {"api.bot.qq.com", "api.sgroup.qq.com"}
_FATAL_CLOSES = {4001, 4002, 4010, 4011, 4012, 4013, 4014, 4914, 4915}


class GatewayError(RuntimeError):
    """A gateway security, protocol, permission or local-handler error."""


class GatewayReconnect(GatewayError):
    """The current connection ended; reconnect after the caller's backoff."""

    def __init__(self, *, clear_session: bool = False, reason="网关中断", code=None):
        self.reason = reason
        self.code = code
        super().__init__("QQ 官方消息网关连接中断，等待重新连接。")
        self.clear_session = clear_session


@dataclass
class GatewaySession:
    """Only in-memory gateway state; command deduplication belongs in durable storage."""

    session_id: str | None = None
    sequence: int | None = None
    last_ready: str = ""

    def clear(self) -> None:
        self.session_id = None
        self.sequence = None


def _opaque(value, maximum=2048) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= maximum
        and not any(
            char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value
        )
    )


def _sequence(value) -> bool:
    return type(value) is int and 0 <= value < 2**63


def _endpoint(gateway: str) -> str:
    try:
        parsed = (
            urlsplit(gateway)
            if isinstance(gateway, str) and len(gateway) <= 2048
            else None
        )
        if (
            parsed is None
            or parsed.scheme != "wss"
            or parsed.hostname not in _HOSTS
            or parsed.port not in {None, 443}
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
            or not parsed.path.startswith("/websocket")
            or any(ord(char) <= 32 or ord(char) == 127 for char in gateway)
        ):
            raise ValueError
    except (ValueError, TypeError):
        raise GatewayError("QQ 官方消息网关地址未通过校验。") from None
    return parsed.hostname


def _packet(raw) -> dict:
    if not isinstance(raw, str | bytes) or len(raw) > _MAX_FRAME:
        raise GatewayError("QQ 官方消息网关事件格式无效。")
    try:
        packet = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError):
        raise GatewayError("QQ 官方消息网关事件格式无效。") from None
    if not isinstance(packet, dict) or type(packet.get("op")) is not int:
        raise GatewayError("QQ 官方消息网关事件格式无效。")
    return packet


def run_gateway(
    gateway: str,
    token: str,
    on_event: Callable[[dict], None],
    stop_event: Event,
    *,
    session: GatewaySession | None = None,
    on_ready: Callable[[], None] | None = None,
) -> GatewaySession:
    """Receive private messages until stopped, preserving successfully handled sequence.

    A supplied session is mutated in place even when reconnect is requested. The
    callback must finish promptly: network replies should run in another worker.
    Only trusted official endpoints receive the token; no frames are logged.
    """
    session = session if session is not None else GatewaySession()
    host = _endpoint(gateway)
    if not _opaque(token, 8192):
        raise GatewayError("QQ 官方消息网关访问凭据无效。")
    if not (
        (session.session_id is None and session.sequence is None)
        or (_opaque(session.session_id) and _sequence(session.sequence))
    ):
        raise GatewayError("QQ 官方消息网关恢复状态无效。")
    if stop_event.is_set():
        return session
    try:
        with connect(
            gateway,
            proxy=None,
            open_timeout=10,
            close_timeout=1,
            ping_interval=None,
            max_size=_MAX_FRAME,
            max_queue=4,
            logger=_WIRE_LOGGER,
        ) as ws:
            # websockets may follow redirects. Validate the actual handshake host
            # before sending a single credential-bearing authentication frame.
            if ws.request.headers.get("Host", "").lower() not in {host, host + ":443"}:
                raise GatewayError("QQ 官方消息网关连接目标发生变化。")
            identified = ready = False
            resuming = session.session_id is not None
            heartbeat_at = float("inf")
            heartbeat_interval = None
            heartbeat_acked = True
            handshake_deadline = time.monotonic() + 15
            replay_started = False
            while not stop_event.is_set():
                now = time.monotonic()
                if not ready and not replay_started and now >= handshake_deadline:
                    raise GatewayReconnect(reason="握手超时")
                if now >= heartbeat_at:
                    if not heartbeat_acked:
                        raise GatewayReconnect(reason="心跳未确认")
                    ws.send(json.dumps({"op": 1, "d": session.sequence}))
                    heartbeat_acked = False
                    heartbeat_at = now + heartbeat_interval
                try:
                    raw = ws.recv(
                        timeout=max(0.01, min(1, heartbeat_at - time.monotonic()))
                    )
                except TimeoutError:
                    continue
                packet = _packet(raw)
                op = packet["op"]
                data = packet.get("d")
                if op == 10:
                    interval = (
                        data.get("heartbeat_interval")
                        if isinstance(data, dict)
                        else None
                    )
                    if (
                        identified
                        or type(interval) is not int
                        or not 1000 <= interval <= 300000
                    ):
                        raise GatewayError("QQ 官方消息网关初始化异常。")
                    authentication = (
                        {
                            "op": 6,
                            "d": {
                                "token": "QQBot " + token,
                                "session_id": session.session_id,
                                "seq": session.sequence,
                            },
                        }
                        if resuming
                        else {
                            "op": 2,
                            "d": {
                                "token": "QQBot " + token,
                                "intents": 1 << 25,
                                "shard": [0, 1],
                            },
                        }
                    )
                    ws.send(json.dumps(authentication))
                    identified = True
                    heartbeat_interval = interval / 1000
                    heartbeat_at = time.monotonic() + heartbeat_interval
                elif op == 11:
                    heartbeat_acked = True
                elif op == 1 and identified:
                    ws.send(json.dumps({"op": 1, "d": session.sequence}))
                    heartbeat_acked = False
                    heartbeat_at = time.monotonic() + heartbeat_interval
                elif op == 7:
                    raise GatewayReconnect(reason="平台请求重连")
                elif op == 9:
                    session.clear()
                    raise GatewayReconnect(clear_session=True, reason="会话失效")
                elif op == 0 and identified:
                    sequence = packet.get("s")
                    if not _sequence(sequence):
                        raise GatewayError("QQ 官方消息网关事件序号无效。")
                    kind = packet.get("t")
                    if kind == "READY":
                        identifier = (
                            data.get("session_id") if isinstance(data, dict) else None
                        )
                        if ready or not _opaque(identifier):
                            raise GatewayError("QQ 官方消息网关鉴权响应异常。")
                        session.session_id = identifier
                        session.sequence = sequence
                        ready = True
                        resuming = False
                        session.last_ready = "新建会话"
                        if on_ready:
                            on_ready()
                    elif kind == "RESUMED":
                        if not resuming or ready:
                            raise GatewayError("QQ 官方消息网关恢复响应异常。")
                        ready = True
                        session.last_ready = "恢复会话"
                        resuming = False
                        if on_ready:
                            on_ready()
                    elif ready or resuming:
                        # Resume sends missed events BEFORE its RESUMED marker.
                        # Queue private messages in gateway order.
                        if kind == "C2C_MESSAGE_CREATE":
                            if not isinstance(data, dict):
                                raise GatewayError("QQ 官方私聊消息事件格式无效。")
                            on_event(packet)
                        replay_started |= resuming
                    else:
                        continue
                    session.sequence = max(session.sequence or 0, sequence)
    except GatewayError:
        raise
    except ConnectionClosed as exc:
        code = exc.rcvd.code if exc.rcvd is not None else None
        clear = code not in {None, 1000, 1001, 1006, 4008, 4009}
        if clear:
            session.clear()
        if code in _FATAL_CLOSES:
            raise GatewayError("QQ 官方消息网关鉴权或订阅权限异常。") from None
        raise GatewayReconnect(
            clear_session=clear, reason="连接关闭", code=code
        ) from None
    except (OSError, TimeoutError, WebSocketException) as exc:
        raise GatewayReconnect(
            reason="网络超时" if isinstance(exc, TimeoutError) else "网络或协议中断"
        ) from None
    except Exception:  # noqa: BLE001 - redact callback errors
        # Neither callback errors nor websocket exception text may expose tokens,
        # identifiers, message bodies or private metadata in a worker log.
        raise GatewayError("QQ 官方消息网关事件处理失败。") from None
    return session
