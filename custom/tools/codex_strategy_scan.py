"""投资策略图鉴批量截图：挨个点卡存右侧详情面板裁图（§436）。

半有监督数据库更新通路（同 §435 装备图鉴）：机器截图存 temp，
OCR 对表登记，差异才定性，不猜。computer use 每步 lag>=600ms。
网格 7 列；拖拽滚动量不稳定（实测 250px 滚 1.4-2 排），故每页
先截图按卡片底部白线定位排中心再点，重叠排靠 OCR 名去重。
停在图鉴，不放行游戏。
用法: python3 tools/codex_strategy_scan.py <start_page> <pages> [outdir]
"""
import base64
import io
import json
import os
import subprocess
import sys
import time

from PIL import Image

CLIENT = os.path.expanduser(
    "~/workspace/custom-connectors/custom.agent-mcp-game/bin/client.py")
COLS = [152, 326, 500, 673, 847, 1020, 1194]
PANEL = (1380, 110, 1920, 760)  # 名+效果+出现位面


def call(op, params=None):
    args = "/tmp/codex_strategy_args.json"
    json.dump({"op": op, "params": params or {}}, open(args, "w"))
    r = subprocess.run(["python3", CLIENT, "call-tool", "--name", "computer",
                        "--arguments-file", args],
                       capture_output=True, text=True)
    time.sleep(0.6)  # lag>=500ms 铁律
    if r.returncode != 0:
        raise RuntimeError(f"{op} failed: {r.stdout[:300]}")
    return r.stdout


def shot_image():
    d = json.loads(call("screenshot"))
    for c in d["content"]:
        if c.get("data"):
            return Image.open(io.BytesIO(base64.b64decode(c["data"]))).convert("RGB")
    raise RuntimeError("screenshot no data")


def row_centers(grid):
    """grid 为全屏图；卡片底部线定位排，244 排距格点拟合。

    彩/金卡底线亮（>150），灰卡暗（>110）；名字带也会出候选，
    靠排距 244 的格点组合选真底边（偏移时点击仍落在卡内）。
    """
    import itertools

    import numpy as np
    a = np.asarray(grid.convert("L"), dtype=float)
    row = a[:, 80:1300].mean(axis=1)
    cand = [(y, row[y]) for y in range(260, 980)
            if row[y] > 110 and row[y + 8:y + 12].mean() < 95]
    clusters = []
    for y, v in cand:
        if clusters and y - clusters[-1][-1][0] <= 6:
            clusters[-1].append((y, v))
        else:
            clusters.append([(y, v)])
    pts = [(int(sum(y for y, v in c) / len(c)), max(v for y, v in c))
           for c in clusters]
    best = None
    for r in range(1, 4):
        for combo in itertools.combinations(pts, r):
            bs = [b for b, v in combo]
            if any(b < 380 or b > 920 for b in bs):
                continue
            if any(abs((bs[i + 1] - bs[i]) - 244) > 8
                   for i in range(len(bs) - 1)):
                continue
            score = sum(v for b, v in combo) + 60 * len(combo)
            if best is None or score > best[0]:
                best = (score, bs)
    return [b - 115 for b in best[1]] if best else []


def main():
    start, pages = int(sys.argv[1]), int(sys.argv[2])
    out = sys.argv[3] if len(sys.argv) > 3 else os.path.join(
        os.path.dirname(__file__), "..", "temp", "codex436")
    os.makedirs(out, exist_ok=True)
    for page in range(start, start + pages):
        grid = shot_image()
        grid.crop((60, 200, 1300, 960)).save(
            os.path.join(out, f"p{page:02d}_grid.jpg"), quality=88)
        centers = row_centers(grid)
        print(f"page {page} rows {centers}", flush=True)
        if not centers:
            raise RuntimeError(f"page {page}: no rows detected")
        for row, y in enumerate(centers):
            for col, x in enumerate(COLS):
                call("mouse-click", {"x": x, "y": y})
                panel = shot_image().crop(PANEL)
                name = f"p{page:02d}_r{row}_c{col}.jpg"
                panel.save(os.path.join(out, name), quality=90)
                print(name, flush=True)
        if page != start + pages - 1:
            call("mouse-drag", {"x1": 700, "y1": 850, "x2": 700, "y2": 600})


if __name__ == "__main__":
    main()
