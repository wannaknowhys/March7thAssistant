"""图鉴批量截图：挨个点 8 简易装备公式页（上/下两段）+ 主网格上划。

半有监督数据库更新通路（§435）：机器截图存 temp，人/模型读图对表登记，
差异才定性，不猜。computer use 每步 lag>=600ms。
用法: python3 tools/codex_equipment_scan.py [outdir]
"""
import base64
import json
import os
import subprocess
import sys
import time

CLIENT = os.path.expanduser(
    "~/workspace/custom-connectors/custom.agent-mcp-game/bin/client.py")
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    os.path.dirname(__file__), "..", "temp", "codex435")
SIMPLES = [  # (名, x, y) 图鉴全部装备网格前 8 格，1920x1080
    ("轮滑鞋", 152, 340), ("折叠小刀", 326, 340), ("和平手枪", 500, 340),
    ("幸运星", 673, 340), ("生命之花", 847, 340), ("量产型装甲", 1020, 340),
    ("以太钻头", 1194, 340), ("光能电池", 152, 590),
]


def call(op, params=None):
    args = "/tmp/codex_scan_args.json"
    json.dump({"op": op, "params": params or {}}, open(args, "w"))
    r = subprocess.run(["python3", CLIENT, "call-tool", "--name", "computer",
                        "--arguments-file", args],
                       capture_output=True, text=True)
    time.sleep(0.6)  # lag>=500ms 铁律
    if r.returncode != 0:
        raise RuntimeError(f"{op} failed: {r.stdout[:300]}")
    return r.stdout


def shot(name):
    d = json.loads(call("screenshot"))
    for c in d["content"]:
        if c.get("data"):
            path = os.path.join(OUT, name)
            open(path, "wb").write(base64.b64decode(c["data"]))
            print(path)
            return path
    raise RuntimeError("screenshot no data")


def main():
    os.makedirs(OUT, exist_ok=True)
    for i, (name, x, y) in enumerate(SIMPLES):
        call("mouse-click", {"x": x, "y": y})
        shot(f"{i}_{name}_top.png")
        call("mouse-drag", {"x1": 1650, "y1": 650, "x2": 1650, "y2": 400})
        shot(f"{i}_{name}_bottom.png")
    # 主网格上划看进阶/星徽区未显示部分（--no-grid 跳过）
    for i in range(0 if "--no-grid" in sys.argv else 6):
        call("mouse-drag", {"x1": 700, "y1": 800, "x2": 700, "y2": 350})
        shot(f"grid_scroll_{i}.png")


if __name__ == "__main__":
    main()
