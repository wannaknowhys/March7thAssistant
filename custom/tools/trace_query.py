"""§92 查询 CLI：拉持有进程里的开战前包。

用法（.98 上，venv python）：
  python custom/tools/trace_query.py stats
  python custom/tools/trace_query.py list [n]
  python custom/tools/trace_query.py latest [--summary]
  python custom/tools/trace_query.py stage 2-5 [--summary]
--summary 只打元数据+状态摘要+历史事件数，不打全历史。
"""

import json
import socket
import sys

HOST = "127.0.0.1"
PORT = 18765


def query(msg):
    payload = json.dumps(msg, ensure_ascii=False).encode("utf-8")
    with socket.create_connection((HOST, PORT), timeout=5) as sock:
        sock.sendall(len(payload).to_bytes(4, "big") + payload)
        header = b""
        while len(header) < 4:
            chunk = sock.recv(4 - len(header))
            if not chunk:
                raise ConnectionError("holder closed")
            header += chunk
        length = int.from_bytes(header, "big")
        body = b""
        while len(body) < length:
            chunk = sock.recv(min(1 << 20, length - len(body)))
            if not chunk:
                raise ConnectionError("holder closed mid-frame")
            body += chunk
    return json.loads(body.decode("utf-8"))


def summarize(packet):
    if not packet:
        return None
    state = packet.get("state") or {}
    return {
        "run_id": packet.get("run_id"), "ts": packet.get("ts"),
        "stage": packet.get("stage"), "trigger": packet.get("trigger"),
        "history_events": len(packet.get("history") or []),
        "history_truncated_from": packet.get("history_truncated_from"),
        "callstack_tail": (packet.get("callstack") or [])[-5:],
        "decision": packet.get("decision"),
        "state_keys": sorted(state.keys()),
        "perceive": state.get("perceive"),
        "board": state.get("board"),
    }


def main(argv):
    summary = "--summary" in argv
    argv = [a for a in argv if a != "--summary"]
    if not argv:
        print(__doc__)
        return 2
    cmd = argv[0]
    if cmd == "stats":
        msg = {"op": "query", "q": "stats"}
    elif cmd == "list":
        msg = {"op": "query", "q": "list",
               "n": int(argv[1]) if len(argv) > 1 else 20}
    elif cmd == "latest":
        msg = {"op": "query", "q": "latest"}
    elif cmd == "stage" and len(argv) > 1:
        msg = {"op": "query", "q": "stage", "stage": argv[1]}
    else:
        print(__doc__)
        return 2
    try:
        resp = query(msg)
    except OSError as error:
        print(json.dumps({"ok": False, "error": "holder unreachable: %r"
                          % (error,)}, ensure_ascii=False))
        return 1
    result = resp.get("result")
    if summary and cmd in ("latest", "stage"):
        result = summarize(result)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
