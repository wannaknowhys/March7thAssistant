"""§174 强敌来袭预告（每面 boss 关前横幅）UI 状态与预期转场。

用户 2026-12-15 17:54 定：每个 1/2/3 面最后之前都是 boss
关卡（标准博弈 boss 节点 1-9/2-7/3-7），boss 关卡前出
「强敌来袭」预告横幅，记得状态转移预期这个强敌来袭，
跟 §173 商店 provenance 一样，然后点击空白就行。

17:51:50 首样本：1-8 打完进 1-9，整屏红色横幅「强敌
来袭 / 绘师家族产业 / 等级90 始作画者，无量塔绘世」，
横幅下淡字「点击空白处继续」，背景模糊备战页。Page 词表
无此页判 UNKNOWN，§169 未知转暂停正确触发、没盲点——
游戏自发 UI status 流动又一例，缺的是预期转场建模。

口径：
- 感知双锚定：横幅标题区「强敌来袭」+（等级行「等级」
  或提示「点击空白处继续」）同时在场才认。标题单锚不认
  （开局预览/节点说明文本也可能提强敌），任一锚缺失维持
  UNKNOWN 暂停，不放宽成「未知页随便点」。
- 预期不从当前帧猜：转场节点（战斗/节点结算/选择/说明/
  事件，同 §173 武装源）完成且落点是 boss 节点或出发点
  是 boss 前一节点（1-8/2-6/3-6）时，play_step 武装
  一次性预期 _boss_preview_expectation；横幅出现 stage
  匹配（boss 节点/boss 前节点/读不到）即 expected_before_boss，
  记 boss_preview_expected log 不暂停。
- 重启接管落在横幅上无转场观测：双锚定本身即强证据，
  provenance=takeover_double_anchor，同样点空白（动作语义
  单一、误点风险低，用户定点击空白就行）；log 与预期路
  分开，样本可区分。预期是派生意图，reset.clear_intents
  清（暂停恢复后靠双锚定接管路，不卡死）。
- 动作只点横幅上方空白 (960,180)（避开横幅本体与右下
  debug 浮窗），点后感知校验离开横幅且落已知页；校验
  不过由 play_step wrapper pause+raise，不盲点第二下。
- 原生两处窄豁免（tasks/weekly/currency_wars.py）：
  _observe UNKNOWN 计数/暂停前先认横幅，认出直接返帧
  交 play_step（否则 _observe 先暂停、路由根本跑不到）；
  _tap 只在横幅双锚定且点位恰为空白点时放行 UNKNOWN
  输入，其余 UNKNOWN 输入仍拒。
"""

from custom.core import game_state as _gs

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


# 标题宽区同原生 reveal_kind 读法 (325,115,1620,780)：
# 横幅标题位置随 boss 立绘变，紧框易漏读（17:58 live）。
TITLE_AREA = (325, 115, 1620, 780)
LEVEL_AREA = (850, 470, 1400, 620)
HINT_AREA = (700, 720, 1250, 840)
BLANK_POINT = (960, 180)


def _texts(frame, area):
    try:
        return "".join(getattr(lab, "text", "") or ""
                       for lab in frame.texts(area))
    except Exception:
        return ""


def anchors(frame):
    """三锚读数 (title, level, hint)，纯读不判定。

    hint 除提示区文本外，原生 reveal_button()（点击空白处
    继续 label，REVEAL_CONTINUE 宽区）也算提示证据——淡字
    整屏 OCR 易漏，原生读法已实锤能读（17:58 REVEAL 路）。"""
    if frame is None:
        return (False, False, False)
    title = "强敌来袭" in _texts(frame, TITLE_AREA)
    level = "等级" in _texts(frame, LEVEL_AREA)
    hint = "点击空白" in _texts(frame, HINT_AREA)
    if not hint:
        try:
            hint = frame.reveal_button() is not None
        except Exception:
            hint = False
    return (title, level, hint)


def is_boss_preview(frame):
    """双锚定识别：标题 +（等级行或点击空白提示）。"""
    title, level, hint = anchors(frame)
    return title and (level or hint)


def arm_boss_preview_expectation(game, boss_stage, from_page=None,
                                 from_stage=None):
    """武装一次性 boss 预告预期（覆盖旧预期）。"""
    if game is None or boss_stage not in _gs.BOSS_STAGES:
        return None
    exp = {"boss_stage": boss_stage, "from_page": from_page,
           "from_stage": from_stage}
    try:
        game._boss_preview_expectation = exp
    except Exception:
        return None
    return exp


def clear_boss_preview_expectation(game):
    if game is None:
        return False
    if getattr(game, "_boss_preview_expectation", None) is None:
        return False
    try:
        game._boss_preview_expectation = None
    except Exception:
        return False
    return True


def provenance_for(game, stage):
    """横幅 provenance 纯判定（peek，不消费预期）。

    预期 stage 匹配（boss 节点/boss 前节点/stage 读不到）
    返 expected_before_boss；无预期返 takeover_double_anchor
    （调用方须已双锚定认出横幅，接管路才成立）。"""
    exp = getattr(game, "_boss_preview_expectation", None) \
        if game is not None else None
    if isinstance(exp, dict):
        boss_stage = exp.get("boss_stage")
        pre = _gs.PRE_BOSS_STAGE_BY_BOSS.get(boss_stage)
        if stage is None or stage in (boss_stage, pre):
            return _gs.BOSS_PREV_EXPECTED
    return _gs.BOSS_PREV_TAKEOVER


def boss_preview_status(game, frame):
    """UI status 子状态 dict 或 None（非横幅帧）。

    derive 每轮填 UIState.boss_preview（peek 不消费预期）：
    provenance / stage / 三锚读数。"""
    title, level, hint = anchors(frame)
    if not (title and (level or hint)):
        return None
    stage = getattr(frame, "stage", None)
    return {"provenance": provenance_for(game, stage),
            "stage": stage, "title": title,
            "level": level, "hint": hint}


def _log(action, ok, **detail):
    try:
        from custom.core.coin_actions import _log as _coin_log
        _coin_log(action, ok, **detail)
    except Exception:
        pass


def transition_evidence(frame):
    """§527 点击空白后转场成功证据。

    已知页名，或选择主角按钮/备战盘面锚点（备战光环态
    原生 page=UNKNOWN，§328；强敌横幅点空白后落选择
    主角实锤转场已发生却被判未确认）。仍在横幅不算。
    """
    if frame is None or is_boss_preview(frame):
        return False
    page = getattr(frame, "page", None)
    name = page if isinstance(page, str) else getattr(
        page, "value", None)
    if name in _gs.KNOWN_PAGE_NAMES \
            and name != _gs.PAGE_BOSS_PREVIEW:
        return True
    for text in ("选择主角", "选择主角光环", "备战阶段",
                 "前台区域", "后台区域"):
        try:
            if frame.has(text, contains=True):
                return True
        except Exception:
            pass
    try:
        from custom.core.prepare import halo_board_anchored
        return bool(halo_board_anchored(frame))
    except Exception:
        return False


def handle_boss_preview(game, frame, hist_fn=None):
    """强敌来袭处理：记 provenance，点击空白，验落已知页。"""
    stage = getattr(frame, "stage", None)
    provenance = provenance_for(game, stage)
    exp = getattr(game, "_boss_preview_expectation", None) or {}
    _log("boss_preview_expected"
         if provenance == _gs.BOSS_PREV_EXPECTED
         else "boss_preview_takeover",
         True, stage=stage, provenance=provenance,
         boss_stage=exp.get("boss_stage"),
         from_page=exp.get("from_page"),
         from_stage=exp.get("from_stage"))
    if hist_fn is not None:
        try:
            hist_fn("boss_preview", stage=stage,
                    provenance=provenance)
        except Exception:
            pass
    clear_boss_preview_expectation(game)

    def advanced(f):
        return transition_evidence(f)

    def point(f):
        return BLANK_POINT if is_boss_preview(f) else None

    sensed = {}
    try:
        frame = _intent_call(
            game, frame, "boss_preview", "click_blank",
            lambda: game._click_to(frame, point, advanced,
                                   "强敌来袭点击空白未确认转场",
                                   seconds=16, attempts=2),
            pages={_gs.PAGE_BOSS_PREVIEW}, stage=stage,
            postcondition=lambda before, after:
                transition_evidence(sensed.get("frame")),
            sensed=sensed,
            detail={"stage": stage, "provenance": provenance})
    except Exception:
        # §527 低监督：抛错前新鲜帧复核一次，转场实际已
        # 发生（选择主角/备战盘面）则认推进不抛；主线原样抛。
        _ls = False
        try:
            from custom.core import low_supervision
            _ls = bool(low_supervision.enabled())
        except Exception:
            pass
        if not _ls:
            raise
        fresh = game._observe()
        if not transition_evidence(fresh):
            raise
        _log("boss_preview_advanced_recheck", True,
             stage=getattr(fresh, "stage", None),
             provenance=provenance)
        frame = fresh
    _log("boss_preview_advanced", True,
         stage=getattr(frame, "stage", None),
         provenance=provenance)
    return frame
