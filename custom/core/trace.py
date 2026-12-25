"""§92 callstack 全历史 + 开战前全量状态 IPC 内存持有（loop 侧）。

记录：三路事件流合并进内存 deque（原生 _proc_hist / custom _call_log /
coin_log _log / machine 轮次 / play_step 路由），seq 单调递增。
开战前（出战确认点击前 / 战斗页首见兜底）打包：最新全量状态 stash +
决策状态 + 当前 callstack 链 + 全历史事件，后台线程 TCP 发给持有进程
（tools/trace_holder.py，512MB 环形内存、不落地）。

纪律：观测者不影响被观测者——record/emit 绝不抛错、绝不写 log（防
递归）、loop 线程只组装 dict + 入队，序列化与网络全在后台线程；
队列满丢最旧，连接失败静默丢弃并尝试拉起持有进程，loop 不重发。
"""

import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import traceback
from collections import deque
from pathlib import Path

HOST = "127.0.0.1"
PORT = 18765
# loop 侧历史上限（字节估算）：512MB 是持有进程的环，loop 侧只留
# 本进程全历史，64MB 足够数周事件（实测约 1.15MB/天 proc 口径）。
HISTORY_CAP_BYTES = 64 * 1024 * 1024
_QUEUE_MAX = 64

_RUN_ID = "%s-%d" % (time.strftime("%Y%m%d-%H%M%S"), os.getpid())
_lock = threading.Lock()
_events = deque()
_events_bytes = 0
_seq = 0
_truncated_from = None
_state_stash = {}
_battle_emitted = set()
_send_queue = queue.Queue(maxsize=_QUEUE_MAX)
_sender_started = False
_holder_spawn_tried_at = 0.0


def run_id():
    return _RUN_ID


def reset_match():
    """§100 跨局清：开战去重集+状态 stash（新局同 stage 包不被吞；
    历史事件保留全历史语义，不清）。"""
    with _lock:
        _battle_emitted.clear()
        _state_stash.clear()


def _safe(value, depth=0):
    """JSON 安全化 + 截断：字符串 200 字、容器限深限长、其余 repr。"""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:200]
    if depth >= 3:
        return repr(value)[:200]
    if isinstance(value, dict):
        return {str(k)[:80]: _safe(v, depth + 1)
                for k, v in list(value.items())[:40]}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_safe(v, depth + 1) for v in list(value)[:40]]
    item = getattr(value, "item", None)  # §147 numpy 标量转原生
    if callable(item):
        try:
            return _safe(item(), depth + 1)
        except Exception:
            pass
    return repr(value)[:200]


def record(kind, name, detail=None):
    """记一条 call 事件。绝不抛错。"""
    global _seq, _events_bytes, _truncated_from
    try:
        entry_detail = _safe(detail) if detail else {}
        with _lock:
            _seq += 1
            entry = {"seq": _seq, "ts": time.time(), "kind": kind,
                     "name": str(name)[:120], "detail": entry_detail}
            size = len(json.dumps(entry, ensure_ascii=False).encode("utf-8"))
            entry["_bytes"] = size
            _events.append(entry)
            _events_bytes += size
            while _events_bytes > HISTORY_CAP_BYTES and len(_events) > 1:
                old = _events.popleft()
                _events_bytes -= old.get("_bytes", 0)
                _truncated_from = old["seq"]
    except Exception:
        pass


def history():
    """全历史事件列表（去掉内部字节字段）。"""
    with _lock:
        return [{k: v for k, v in e.items() if k != "_bytes"}
                for e in _events]


def stash_state(key, value):
    """存最新全量状态片段（perceive/machine/board/debug）。"""
    try:
        with _lock:
            _state_stash[key] = _safe(value)
            _state_stash[key + "_ts"] = time.time()
    except Exception:
        pass


def _decision_state(game):
    out = {}
    try:
        planner = getattr(game, "_deployment_planner", None)
        if planner is not None:
            out["deployment_planner"] = {
                "state": planner.state,
                "pending": _safe(planner.pending),
                "failed": {str(k): v for k, v in planner.failed.items()},
            }
        out["deployment_stage"] = getattr(game, "deployment_stage", None)
        out["held_deployment"] = bool(
            getattr(game, "held_deployment", None))
    except Exception:
        pass
    return out


def build_packet(trigger, stage, game=None):
    """组装开战前包：全量状态 + 决策状态 + 当前 callstack + 全历史。"""
    with _lock:
        state = dict(_state_stash)
    stack = []
    try:
        for fr in traceback.extract_stack()[:-1]:
            stack.append("%s:%d:%s" % (
                Path(fr.filename).name, fr.lineno, fr.name))
    except Exception:
        pass
    return {
        "run_id": _RUN_ID,
        "ts": time.time(),
        "trigger": trigger,
        "stage": stage,
        "state": state,
        "decision": _decision_state(game),
        "callstack": stack,
        "history": history(),
        "history_truncated_from": _truncated_from,
    }


def emit_battle(trigger, stage, game=None):
    """开战前 emit：同 stage 去重，入队即返，绝不阻塞。

    战斗页 frame.stage 实测为 None（2026-12-14 live：首包 stage=null，
    去重键 (None,battle) 吞掉后续每战）——stage 缺失时回退到最新
    perceive stash 的 stage（备战每轮更新，开战时即当前节点）。
    """
    try:
        if stage is None:
            with _lock:
                perceive = _state_stash.get("perceive") or {}
            stage = perceive.get("stage")
        key = (stage, "battle")
        with _lock:
            if key in _battle_emitted:
                return False
            _battle_emitted.add(key)
        packet = build_packet(trigger, stage, game)
        _ensure_sender()
        try:
            _send_queue.put_nowait(packet)
        except queue.Full:
            try:
                _send_queue.get_nowait()  # 丢最旧
            except queue.Empty:
                pass
            try:
                _send_queue.put_nowait(packet)
            except queue.Full:
                pass
        record("trace", "emit_battle",
               {"trigger": trigger, "stage": stage})
        return True
    except Exception:
        return False


def emit_inspect_pause(trigger, detail=None, image_path=None, game=None):
    """暂停包：全量状态+callstack+历史+截图（base64）发 holder。

    截图 PNG 实测约 0.8MB，base64 后约 1.1MB；512MB 环约容 400+ 包
    （含历史），按字节淘汰最旧。读图失败只发无图包，绝不抛错。
    """
    try:
        packet = build_packet(trigger, None, game)
        packet["pause"] = _safe(detail or {})
        if image_path:
            try:
                import base64
                data = Path(image_path).read_bytes()
                if len(data) <= 8 * 1024 * 1024:
                    packet["image_png_b64"] = base64.b64encode(
                        data).decode("ascii")
                    packet["image_path"] = str(image_path)
            except Exception:
                pass
        _ensure_sender()
        try:
            _send_queue.put_nowait(packet)
        except queue.Full:
            try:
                _send_queue.get_nowait()
            except queue.Empty:
                pass
            try:
                _send_queue.put_nowait(packet)
            except queue.Full:
                pass
        record("trace", "emit_inspect_pause", {"trigger": trigger})
        return True
    except Exception:
        return False


def _ensure_sender():
    global _sender_started
    with _lock:
        if _sender_started:
            return
        _sender_started = True
    t = threading.Thread(target=_sender_loop, name="trace-sender",
                         daemon=True)
    t.start()


def _sender_loop():
    while True:
        packet = _send_queue.get()
        try:
            _send_packet(packet)
        except Exception:
            pass


def _send_packet(packet):
    payload = json.dumps({"op": "put", "packet": packet},
                         ensure_ascii=False).encode("utf-8")
    frame = len(payload).to_bytes(4, "big") + payload
    try:
        with socket.create_connection((HOST, PORT), timeout=2) as sock:
            sock.sendall(frame)
    except OSError as exc:
        try:
            from custom.core.logging import note_log_loss
            note_log_loss("trace_send", exc)
        except Exception:
            pass
        _maybe_spawn_holder()
        # 消失语义：不重发，本包丢弃；下一战 emit 时 holder 应已在。


def _maybe_spawn_holder():
    global _holder_spawn_tried_at
    now = time.time()
    if now - _holder_spawn_tried_at < 30:
        return
    _holder_spawn_tried_at = now
    try:
        script = Path(__file__).resolve().parent.parent / "tools" / \
            "trace_holder.py"
        if not script.exists():
            return
        kwargs = {"stdout": subprocess.DEVNULL,
                  "stderr": subprocess.DEVNULL,
                  "stdin": subprocess.DEVNULL}
        if os.name == "nt":
            kwargs["creationflags"] = (
                subprocess.CREATE_NO_WINDOW
                | subprocess.CREATE_NEW_PROCESS_GROUP)
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen([sys.executable, str(script)], **kwargs)
    except Exception:
        pass


# 旧名仅兼容非茶歇调用方；语义始终是暂停，不是替代动作。
