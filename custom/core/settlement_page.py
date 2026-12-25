"""§100 结算页识别（挑战失败/对局评价样本，2026-12-14 18:54 实锤）。

上游 page() 要求 RESULT_TITLE 区内 node_title+对局评价同现才判
MATCH_RESULT；实测该帧判 UNKNOWN（OCR 区/动画期漏读），loop 在
UNKNOWN 反复、暂停 暂停。custom 识别放宽：标题区宽区文本
含「对局评价」且含胜负标题任一，即结算页。处理：点空白推进
动画/出按钮，再交上游 _result_page 走按钮流程。
"""

RESULT_TITLES = ("挑战失败", "挑战成功", "挑战结束",
                 "对局失败", "对局胜利", "对局未完成", "晋升失败", "晋升成功")
# 宽于上游 RESULT_TITLE=(410,135,1350,410)：标题居中大字+评价在下。
TITLE_AREA = (300, 100, 1620, 520)
BUTTON_TEXTS = ("下一页", "下一步", "继续挑战", "前往结算", "返回货币战争")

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



def _texts(frame, area):
    try:
        return "".join(getattr(lab, "text", "") or ""
                       for lab in frame.texts(area))
    except Exception:
        return ""


def is_settlement_page(frame):
    """宽区文本含对局评价+胜负标题 → 结算页（纯读，异常即 False）。"""
    if frame is None:
        return False
    text = _texts(frame, TITLE_AREA)
    if "对局评价" not in text:
        return False
    return any(t in text for t in RESULT_TITLES)


def handle_settlement_page(game, frame, hist_fn=None):
    """结算页处理：记 log，点空白推进，按钮出现交 _result_page。

    无按钮时点 (960,700) 空白区（评价徽章下方，不压标题/按钮区）；
    转场判据：页变已知页或按钮文字出现。失败抛给外层既有恢复。
    """
    try:
        from custom.core import coin_actions
        coin_actions._log("settlement_page_recognized", True,
                          stage=getattr(frame, "stage", None))
    except Exception:
        pass
    if hist_fn is not None:
        try:
            hist_fn("settlement_page", stage=getattr(frame, "stage", None))
        except Exception:
            pass

    def advanced(f):
        try:
            from custom.core import game_state as _gs
            page = getattr(f, "page", None)
            name = page if isinstance(page, str) else getattr(
                page, "value", None)
            if name in _gs.KNOWN_PAGE_NAMES:
                return True
        except Exception:
            pass
        text = _texts(f, (520, 735, 1900, 1055))
        return any(t in text for t in BUTTON_TEXTS)

    if advanced(frame):
        return _intent_call(
            game, frame, "settlement", "result_page",
            lambda: game._result_page(frame),
            precondition=lambda s: is_settlement_page(frame)
            or advanced(frame),
            stage=getattr(frame, "stage", None),
            detail={"stage": getattr(frame, "stage", None)})
    frame = _intent_call(
        game, frame, "settlement", "click_blank",
        lambda: game._click_to(
            frame, lambda f: (960, 700), advanced,
            "结算页点空白未推进", seconds=10, attempts=2),
        precondition=lambda s: is_settlement_page(frame),
        stage=getattr(frame, "stage", None),
        detail={"stage": getattr(frame, "stage", None)})
    # 推进后若仍结算页（按钮已出），交上游按钮流程；已转场原样返。
    try:
        from custom.core import game_state as _gs
        page = getattr(frame, "page", None)
        name = page if isinstance(page, str) else getattr(page, "value", None)
        if name == _gs.PAGE_MATCH_RESULT or is_settlement_page(frame):
            return _intent_call(
                game, frame, "settlement", "result_page_after_blank",
                lambda: game._result_page(frame),
                precondition=lambda s: is_settlement_page(frame)
                or name == _gs.PAGE_MATCH_RESULT,
                stage=getattr(frame, "stage", None),
                detail={"stage": getattr(frame, "stage", None)})
    except Exception:
        pass
    return frame
