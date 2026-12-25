# coding:utf-8
"""自由使用任务（本地自定义，不进上游）。

给 Muse 的交互式游戏操控通道：经文件队列收命令（截图/OCR/点击/按键/滚动），
用 m7a 的 Automation 原语执行，结果写回结果文件。协议见同目录 README.md。
"""
import json
import os
import time

from module.automation import auto
from module.logger import log
from utils.pause import pause_ctl

IO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "io")
COMMANDS_FILE = os.path.join(IO_DIR, "commands.jsonl")
RESULTS_FILE = os.path.join(IO_DIR, "results.jsonl")
SHOTS_DIR = os.path.join(IO_DIR, "shots")
POLL_SECONDS = 0.2
MAX_WAIT_SECONDS = 30.0


def _write_result(result):
    with open(RESULTS_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(result, ensure_ascii=False) + "\n")
        f.flush()


def _crop(value):
    if value is None:
        return (0, 0, 1, 1)
    x1, y1, x2, y2 = (float(v) for v in value)
    if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
        raise ValueError("crop 必须是 0~1 内的 (x1, y1, x2, y2)")
    return (x1, y1, x2, y2)


def _cmd_ping(cmd):
    img, pos, scale = auto.take_screenshot()
    return {"window_size": list(img.size), "pos": list(pos) if pos else None, "scale": scale}


def _cmd_screenshot(cmd):
    crop = _crop(cmd.get("crop"))
    img, pos, scale = auto.take_screenshot(crop=crop)
    os.makedirs(SHOTS_DIR, exist_ok=True)
    name = f"shot-{cmd.get('id', 'x')}-{int(time.time() * 1000)}.jpg"
    path = os.path.join(SHOTS_DIR, name)
    img.convert("RGB").save(path, quality=85)
    return {"path": os.path.relpath(path, os.getcwd()), "size": list(img.size), "crop": list(crop)}


def _ocr_boxes():
    img = auto.screenshot
    w, h = img.size
    boxes = []
    for box, (text, conf) in auto.ocr_result:
        xs = [p[0] / w for p in box]
        ys = [p[1] / h for p in box]
        boxes.append({"text": text, "conf": conf, "box": [min(xs), min(ys), max(xs), max(ys)]})
    return boxes


def _cmd_ocr(cmd):
    crop = _crop(cmd.get("crop"))
    auto.take_screenshot(crop=crop)
    auto.perform_ocr()
    return {"boxes": _ocr_boxes(), "crop": list(crop)}


def _cmd_click_pos(cmd):
    x, y = float(cmd["x"]), float(cmd["y"])
    if not (0 <= x <= 1 and 0 <= y <= 1):
        raise ValueError("x/y 必须在 0~1 之间")
    auto.take_screenshot()
    w, h = auto.screenshot.size
    px, py = x * w, y * h
    ok = auto.click_element_with_pos(((px, py), (px, py)), cnt=int(cmd.get("cnt", 1)))
    return {"clicked": [x, y], "ok": bool(ok)}


def _cmd_click_text(cmd):
    target = str(cmd["text"])
    include = bool(cmd.get("include", False))
    auto.take_screenshot()
    auto.perform_ocr()
    w, h = auto.screenshot.size
    for box, (text, conf) in auto.ocr_result:
        if text == target or (include and target in text):
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            ok = auto.click_element_with_pos(((min(xs), min(ys)), (max(xs), max(ys))))
            return {"text": text, "conf": conf, "ok": bool(ok)}
    raise LookupError(f"OCR 未找到文字：{target}")


def _cmd_key(cmd):
    auto.press_key(str(cmd["key"]))
    return {"key": str(cmd["key"])}


def _cmd_drag(cmd):
    start = tuple(float(v) for v in cmd["start"])
    end = tuple(float(v) for v in cmd["end"])
    ok = auto.drag_mouse(start, end, float(cmd.get("duration", 0.8)))
    return {"dragged": [list(start), list(end)], "ok": bool(ok)}


def _cmd_hover(cmd):
    # 瞬移 move_mouse 不触发 hover；慢速微拖（2 秒 ~13px）才弹面板（实锤）。
    x, y = float(cmd["x"]), float(cmd["y"])
    ok = auto.drag_mouse((max(0.0, x - 0.007), y), (x, y), float(cmd.get("duration", 2.0)))
    return {"hovered": [x, y], "ok": bool(ok)}


def _cmd_wait(cmd):
    seconds = min(float(cmd.get("seconds", 1)), MAX_WAIT_SECONDS)
    time.sleep(seconds)
    return {"waited": seconds}


# ---------- REPL：在本进程内逐块执行 Python（持久命名空间） ----------
# 用途：手动调原生函数、读 frame、逐块验证选择流程。命名空间预置 auto/log。
# 注意：代码在本进程主循环里同步执行，死循环会卡住 freeuse，代码保持短小。
_REPL_NS = {"auto": auto, "log": log, "json": json, "time": time, "os": os}


def _cmd_py(cmd):
    import ast
    import io
    import traceback
    from contextlib import redirect_stdout

    code = str(cmd["code"])
    out = io.StringIO()
    value = None
    try:
        tree = ast.parse(code)
        with redirect_stdout(out):
            if tree.body and isinstance(tree.body[-1], ast.Expr):
                head = ast.Module(body=tree.body[:-1], type_ignores=[])
                exec(compile(head, "<repl>", "exec"), _REPL_NS)
                value = eval(compile(ast.Expression(tree.body[-1].value), "<repl>", "eval"), _REPL_NS)
            else:
                exec(compile(tree, "<repl>", "exec"), _REPL_NS)
    except Exception:
        return {"stdout": out.getvalue()[-4000:], "error": traceback.format_exc()[-4000:]}
    return {"stdout": out.getvalue()[-4000:], "value": repr(value)[:4000] if value is not None else None}


def _cmd_py_reset(cmd):
    _REPL_NS.clear()
    _REPL_NS.update({"auto": auto, "log": log, "json": json, "time": time, "os": os})
    return {"reset": True}


_HANDLERS = {
    "ping": _cmd_ping,
    "screenshot": _cmd_screenshot,
    "ocr": _cmd_ocr,
    "click_pos": _cmd_click_pos,
    "click_text": _cmd_click_text,
    "key": _cmd_key,
    "drag": _cmd_drag,
    "wait": _cmd_wait,
    "hover": _cmd_hover,
    "py": _cmd_py,
    "py_reset": _cmd_py_reset,
}


def _execute(cmd):
    name = cmd.get("cmd")
    if name == "quit":
        return {"quit": True}
    handler = _HANDLERS.get(name)
    if handler is None:
        raise ValueError(f"未知命令：{name}")
    return handler(cmd)


def run():
    """自由使用任务主循环：文件队列收命令，执行并回写结果，直到 quit 或停止指令。"""
    os.makedirs(IO_DIR, exist_ok=True)
    os.makedirs(SHOTS_DIR, exist_ok=True)
    offset = os.path.getsize(COMMANDS_FILE) if os.path.exists(COMMANDS_FILE) else 0
    log.info("自由使用任务已启动，等待命令（custom/freeuse/io/commands.jsonl）")
    _write_result({"id": "ready", "ok": True, "result": {"pid": os.getpid()}})
    while True:
        pause_ctl.checkpoint()
        try:
            size = os.path.getsize(COMMANDS_FILE) if os.path.exists(COMMANDS_FILE) else 0
        except OSError:
            size = 0
        if size < offset:
            offset = 0
        if size == offset:
            time.sleep(POLL_SECONDS)
            continue
        with open(COMMANDS_FILE, "r", encoding="utf-8") as f:
            f.seek(offset)
            lines = f.readlines()
            offset = f.tell()
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                cmd = json.loads(line)
            except ValueError:
                log.warning(f"自由使用：无法解析的命令，已跳过：{line[:80]}")
                continue
            cmd_id = cmd.get("id")
            try:
                result = _execute(cmd)
                _write_result({"id": cmd_id, "ok": True, "result": result})
                if result.get("quit"):
                    log.info("自由使用任务收到 quit，结束")
                    return True
            except Exception as error:
                log.warning(f"自由使用命令失败（{cmd.get('cmd')}）：{error}")
                _write_result({"id": cmd_id, "ok": False, "error": str(error)})
