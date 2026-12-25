"""§92 持有进程：开战前全量状态 + callstack 全历史的内存环形缓冲。

纯 stdlib、只内存不落盘、上限默认 512MB 按包字节淘汰最旧；进程
重启即空（消失语义，用户 2026-12-14 定）。协议：TCP 127.0.0.1:18765，
4 字节大端长度前缀 + JSON 帧。
  {"op":"put","packet":{...}}            -> {"ok":true,"stored":N}
  {"op":"query","q":"stats"}             -> 包数/字节/最旧最新
  {"op":"query","q":"list","n":20}       -> 最近 N 包元数据
  {"op":"query","q":"latest"}            -> 最新一包全量
  {"op":"query","q":"stage","stage":"2-5"} -> 该 stage 最新一包全量
查询走 tools/trace_query.py。
"""

import argparse
import json
import socket
import threading
import time
from collections import deque

HOST = "127.0.0.1"
PORT = 18765


class Ring:
    def __init__(self, cap_bytes):
        self.cap = cap_bytes
        self.packets = deque()  # (size, packet)
        self.bytes = 0
        self.lock = threading.Lock()
        self.evicted = 0

    def put(self, packet):
        size = len(json.dumps(packet, ensure_ascii=False).encode("utf-8"))
        with self.lock:
            self.packets.append((size, packet))
            self.bytes += size
            while self.bytes > self.cap and len(self.packets) > 1:
                old_size, _ = self.packets.popleft()
                self.bytes -= old_size
                self.evicted += 1
            return len(self.packets)

    def stats(self):
        with self.lock:
            meta = [self._meta(p) for _, p in self.packets]
            return {"packets": len(self.packets), "bytes": self.bytes,
                    "cap_bytes": self.cap, "evicted": self.evicted,
                    "oldest": meta[0] if meta else None,
                    "newest": meta[-1] if meta else None}

    @staticmethod
    def _meta(packet):
        return {"run_id": packet.get("run_id"), "ts": packet.get("ts"),
                "stage": packet.get("stage"),
                "trigger": packet.get("trigger"),
                "history_events": len(packet.get("history") or [])}

    def list_meta(self, n):
        with self.lock:
            return [self._meta(p) for _, p in list(self.packets)[-n:]]

    def latest(self):
        with self.lock:
            return self.packets[-1][1] if self.packets else None

    def by_stage(self, stage):
        with self.lock:
            for _, packet in reversed(self.packets):
                if packet.get("stage") == stage:
                    return packet
            return None


def _read_frame(conn):
    header = b""
    while len(header) < 4:
        chunk = conn.recv(4 - len(header))
        if not chunk:
            return None
        header += chunk
    length = int.from_bytes(header, "big")
    if length > 256 * 1024 * 1024:
        return None
    body = b""
    while len(body) < length:
        chunk = conn.recv(min(1 << 20, length - len(body)))
        if not chunk:
            return None
        body += chunk
    return json.loads(body.decode("utf-8"))


def _write_frame(conn, obj):
    payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    conn.sendall(len(payload).to_bytes(4, "big") + payload)


def handle(conn, ring):
    try:
        conn.settimeout(10)
        msg = _read_frame(conn)
        if not isinstance(msg, dict):
            return
        if msg.get("op") == "put":
            stored = ring.put(msg.get("packet") or {})
            _write_frame(conn, {"ok": True, "stored": stored})
        elif msg.get("op") == "query":
            q = msg.get("q")
            if q == "stats":
                result = ring.stats()
            elif q == "list":
                result = ring.list_meta(int(msg.get("n") or 20))
            elif q == "latest":
                result = ring.latest()
            elif q == "stage":
                result = ring.by_stage(msg.get("stage"))
            else:
                result = {"error": "unknown query %r" % (q,)}
            _write_frame(conn, {"ok": True, "result": result})
    except Exception:
        pass
    finally:
        try:
            conn.close()
        except Exception:
            pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cap-mb", type=int, default=512)
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args()
    ring = Ring(args.cap_mb * 1024 * 1024)
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((HOST, args.port))
    server.listen(16)
    print("trace_holder listening %s:%d cap=%dMB started=%s" % (
        HOST, args.port, args.cap_mb, time.strftime("%H:%M:%S")),
        flush=True)
    while True:
        conn, _ = server.accept()
        threading.Thread(target=handle, args=(conn, ring),
                         daemon=True).start()


if __name__ == "__main__":
    main()
