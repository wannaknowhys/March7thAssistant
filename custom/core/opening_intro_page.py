"""§113 开局预览页（本场对局首领/本局奇遇/下一步）UI 状态。

原生已有识别：currency_wars_ui.intro_button()（本场对局首领+
本局奇遇→下一步按钮）、reveal_kind="开局预览"、page()=REVEAL，
play REVEAL 分支点 reveal_button 并验转场。2026-12-14 23:02
空转实锤不在识别：页判「节点说明」接管成功，随后
_reset_match_state 对 deployment_history.clear() 抛
'tuple' object has no attribute 'clear'（§111 reset 把原生
set 设成 tuple），start() except 吞成 return False，外层
currencywarsloop 无退避重试→reset log 洪水、无暂停报警。

本模块把该页提升为 custom UI 状态机显式状态「开局预览」
（game_state.PAGE_OPENING_INTRO）：识别三路（reveal_kind/
intro_button/宽区文本三特征）、动作只点「下一步」按钮本身
（不盲点坐标）、正证据=离开开局预览且进入已知游玩页；
按钮读不到先 2/4 秒退避取新帧，耗尽 inspect_pause+raise，
不许静默落空/空转（§99 口径）。
"""

import time

# §179 意图契约本地入口：status 前置（路由页/stage/来源门）→
# act 原调用无脑执行 → sense 返回帧 derive（无返回帧则 _observe，
# 或调用方 sense 闭包复用原等待/观察序列）→ postcondition 页/
# stage/效果（after 帧非空且页已知、或与 before 不同、或目标页；
# 不恒真）。签名/返回值/act 异常原样透传；前置/后置不符由
# run_intent log+pause+抛 IntentContractError（_m7a_paused）。
# 复合回调执行器（_choose/_play/_restart_match 等内含子意图）与
# 他文件执行器（execute_tap/drag_action/click_point）不在此包裹，
# 否则单意图互斥必冲突——见 §179 子任务3 报告清单。
def _intent_call(game, frame, kind, label, act, *, pages=None,
                 stage=None, target_pages=None, detail=None,
                 sense=None, precondition=None, postcondition=None,
                 sensed=None):
    from custom.core.contracts import (Intent, frame_status,
                                       run_intent, status_page)
    from custom.core.game_state import KNOWN_PAGE_NAMES
    box = {}

    def _result_frame(result):
        if (isinstance(result, tuple) and result
                and hasattr(result[0], "page")):
            return result[0]
        return result if hasattr(result, "page") else None

    def _act():
        box["result"] = act()
        return _result_frame(box["result"])

    def _sense():
        if sense is not None:
            sensed_frame = sense(box.get("result"))
        else:
            sensed_frame = _result_frame(box.get("result"))
            if sensed_frame is None:
                sensed_frame = game._observe()
        box["sensed_frame"] = sensed_frame
        if sensed is not None:
            sensed["frame"] = sensed_frame
        return sensed_frame, frame_status(game, sensed_frame)

    def _pre(status):
        if frame is None or status is None:
            return False
        if pages is not None and status_page(status) not in pages:
            return False
        if stage is not None:
            data = getattr(status, "data", None)
            st = getattr(data, "stage", None) if data is not None \
                else status.get("stage") \
                if isinstance(status, dict) else None
            if st is not None and st != stage:
                return False
        return precondition(status) if precondition is not None else True

    def _post(before, after):
        if box.get("sensed_frame") is None or after is None:
            return False
        page = status_page(after)
        if page is None:
            return False
        if postcondition is not None:
            return bool(postcondition(before, after))
        if target_pages is not None:
            return page in target_pages
        return (page in KNOWN_PAGE_NAMES
                or page != status_page(before))

    run_intent(Intent(kind, label, precondition=_pre, act=_act,
                      sense=_sense, postcondition=_post,
                      detail=detail),
               frame_status(game, frame), game=game)
    return box["result"]


TITLE_AREA = (250, 100, 1700, 820)
BUTTON_AREA = (1150, 900, 1700, 1060)


def _texts(frame, area):
    try:
        return "".join(getattr(lab, "text", "") or ""
                       for lab in frame.texts(area))
    except Exception:
        return ""


def intro_button(frame):
    """下一步按钮 label（原生 intro_button 优先，宽区文本兜底找）。"""
    if frame is None:
        return None
    try:
        btn = frame.intro_button()
        if btn is not None:
            return btn
    except Exception:
        pass
    try:
        return frame.find("下一步", area=BUTTON_AREA)
    except Exception:
        return None


def is_opening_intro(frame):
    """开局预览识别（纯读）：reveal_kind/intro_button/三特征文本。"""
    if frame is None:
        return False
    try:
        if getattr(frame, "reveal_kind", None) == "开局预览":
            return True
    except Exception:
        pass
    try:
        if frame.intro_button() is not None:
            return True
    except Exception:
        pass
    text = _texts(frame, TITLE_AREA)
    return ("本场对局首领" in text and "本局奇遇" in text
            and "下一步" in _texts(frame, BUTTON_AREA))


def _log(action, ok, **detail):
    try:
        from custom.core.coin_actions import _log as _coin_log
        _coin_log(action, ok, **detail)
    except Exception:
        pass


def handle_opening_intro(game, frame, hist_fn=None):
    """开局预览处理：点下一步，正证据验转场；无按钮退避后暂停。"""
    _log("opening_intro_recognized", True,
         stage=getattr(frame, "stage", None))
    if hist_fn is not None:
        try:
            hist_fn("opening_intro", stage=getattr(frame, "stage", None))
        except Exception:
            pass
    for wait in (0, 2, 4):
        if wait:
            time.sleep(wait)
            frame = game._observe()
            if not is_opening_intro(frame):
                _log("opening_intro_backoff_healed", True, wait=wait)
                return frame
        if intro_button(frame) is not None:
            break
    else:
        from custom.core.pause import inspect_pause
        inspect_pause("opening_intro_no_button", game=game,
                       stage=getattr(frame, "stage", None))
        raise RuntimeError("opening_intro_no_button")

    def advanced(f):
        if is_opening_intro(f):
            return False
        try:
            from custom.core import game_state as _gs
            page = getattr(f, "page", None)
            name = page if isinstance(page, str) else getattr(
                page, "value", None)
            return name in _gs.KNOWN_PAGE_NAMES
        except Exception:
            return False

    def point(f):
        btn = intro_button(f)
        return getattr(btn, "point", None) if btn is not None else None

    frame = _intent_call(
        game, frame, "opening_intro", "next",
        lambda: game._click_to(frame, point, advanced,
                               "开局预览下一步未确认转场",
                               seconds=16),
        pages={"开局预览", "节点说明"},
        stage=getattr(frame, "stage", None),
        detail={"stage": getattr(frame, "stage", None)})
    _log("opening_intro_advanced", True,
         stage=getattr(frame, "stage", None))
    return frame
