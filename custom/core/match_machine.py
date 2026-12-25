"""决策状态机 `MatchMachine`（状态机重构步骤 8，三层分离的决策层）。

只决策，不执行。`MatchMachine` 每轮读 `GameState`（`core/game_state.py`
的快照，不读像素、不读帧）定决策状态，转移策略只产出覆盖，不直接调
执行器；执行（`_play_step` / `_advance_existing_team` / `_observe` /
`_escape_blocked_page` / `_restart_match` / `_enter_with_recovery`）
一律由 `run()` / 驱动函数调 `game.<方法>` 做。

状态（类属性 + 模块别名；L2 以 `_MatchMachine.<NAME>` 引用，串与
`game_state` 取同一批）：OPENING / PLAYING / FINAL / RESULT /
RESTART / UNKNOWN / RECOVERY / DONE。**状态是推导的不是存的**：每轮
fresh 感知（`derive_game_state` + 基础表 `derive_match_progress`）定
状态，`self.state` 只存上一轮推导值供转移 log。RESTART / RECOVERY
是机器置的状态（基础表不产出）：RESTART 是边界标记（抛
`RestartRequested` 时置，下一轮按 `resume_current` 记出边），
RECOVERY 是进恢复的状态（调 `_escape_blocked_page` 时置）。

组合框架：转移表分两层。基础表是纯函数 `derive_match_progress`（只
回答“现在在哪”）；转移策略是挂在基础表上的覆盖规则，只作用于自己
负责的状态行；`run()` 每轮先 derive 再按注册顺序逐个过策略，最后
一个非 None 的覆盖赢。`DEFAULT_STRATEGIES = [UnknownRecoveryStrategy(),
StallStrategy(), AbandonOpeningStrategy()]`（env-check 的位置留空，
插在 Stall 之后、Abandon 之前，以后可加）。策略接口：`apply(ctx)`
返覆盖 dict 或 None；ctx = {machine, game, game_state, frame,
progress}。覆盖动作：advance（调 `_advance_existing_team`）/
observe（18 秒观察冲突键）/ reset_stall（冲突已变，清计数 + 下一轮）
/ wait_rederive（等 X 秒再推导一次）/ recover（调
`_escape_blocked_page`）/ restart（抛 `RestartRequested`）/ raise
（抛策略给出的异常实例）。策略不直接调执行器、不抛错（raise 覆盖
除外：策略给出异常实例，`run()` 抛）。

`run(game, frame, *, resume_current=False)`：一局的决策循环，是现行
`_play`（`currency_wars.py:5679`，`cw_live_8.py` 同）的原样搬运，返
frame，契约一致；`resume_current=False` 时 reset（新局），True 时
不 reset（续同一局）。`_play` 的六个局内计数器（same_stage /
prepare_failures / preparation_pauses / page_failures /
failed_context / tried_conflict）由机器拥有；两路 unknown streak
（`ui_unknown_streak` / `data_unknown_streak`）也由机器拥有。

`run_with_restarts(game, frame, hist=None)`：咱们的驱动函数，是上游
`_play_with_restarts`（`currency_wars.py:5566`）的翻版，参考旧代码、
只改影响处——`resume_current=False` 时（新局）先调
`game._enter_with_recovery(frame, resume=False)` 进场，True 时跳过；
进场失败（返 None）记 `match_entry_failed` 后返原帧（仿 `start` 的
break 语义）。can_exit / recovered 闭包、
`_restart_match`、计数、finally。`start` 改调本函数是 L2 的事
（上游 `_play_with_restarts` 原函数不动、不再被调）。

log（`_proc_hist` 注入，动作名即 proc_history 的 func）：
- `match_state`：转移 from → to + stage/page（`self.state` 变时记）。
- `match_stall`：stall 条件触发时记（stage、same_stage、
  prepare_failures、preparation_pauses、tried_conflict）。
- `match_unknown`：一轮两等待尽仍 UNKNOWN 时记（error、before
  page/stage、哪一路 streak、wait_seconds）。
- `match_recovery`：进 RECOVERY 时记（原因、streak、哪一路、stage）。
- `match_restart`：`RestartRequested` 出 `run()` 时记（reason、
  stage；弃局 reason=opening_abandon）。
- `match_entry_failed`：驱动进场失败时记（stage/page）。

上游异常类经懒 import（`tasks.weekly.currency_wars`，失败退化为本地
同层级 stand-in，离线测试可用）；`opening.should_abandon()` 亦懒
import（失败即不弃）。`game_state` 由顶层 import（本层文件，零依
赖，离线可加载）。
"""

import time

from custom.core import game_state as _gs
from custom.core.play_step import play_step as _play_step  # §67 Phase 0：默认执行分支改调 custom 路由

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


# ---- 决策状态名（类属性与模块别名取同一批串，来源 game_state）----
# （类属性在 MatchMachine 类体里定义；模块别名在本文件末尾。）

# ---- 页名集合（Page.value 中文串；来源 currency_wars_ui.py 的 Page
# 枚举与 ACTIVE_PAGES / PLAY_PAGES / PREP_OVERLAYS / BOARD_PAGES /
# ESC_RECOVERY_PAGES 的集合定义，game_state 提供 PAGE_* 常量）----
_PREP_OVERLAY_NAMES = frozenset({
    _gs.PAGE_SHOP, _gs.PAGE_TIMED_SHOP, _gs.PAGE_RAIL_SHOP,
    _gs.PAGE_BLACK_MARKET, _gs.PAGE_REVEAL, _gs.PAGE_OPENING_INTRO,
    _gs.PAGE_CHOICE, _gs.PAGE_DANCE,
    _gs.PAGE_RANGER, _gs.PAGE_SVAROG_MODIFICATION, _gs.PAGE_DRAGON_CLEANSE,
    _gs.PAGE_GARDEN, _gs.PAGE_HACK, _gs.PAGE_TREASURY, _gs.PAGE_BENCH_FULL,
    _gs.PAGE_HALO_TIP, _gs.PAGE_HALO_INFO, _gs.PAGE_HALO_MENTOR,
    _gs.PAGE_EMPTY_FRONT,
})
_PLAY_PAGE_NAMES = _PREP_OVERLAY_NAMES | frozenset({
    _gs.PAGE_BOARD, _gs.PAGE_BATTLE, _gs.PAGE_NODE_RESULT,
    _gs.PAGE_MATCH_RESULT, _gs.PAGE_HALO, _gs.PAGE_HALO_DETAIL,
    _gs.PAGE_HALO_REPLACE, _gs.PAGE_TEA,
})
_ACTIVE_PAGE_NAMES = _PLAY_PAGE_NAMES | frozenset({
    _gs.PAGE_DETAIL, _gs.PAGE_PARTNER_DETAIL, _gs.PAGE_EQUIPMENT,
    _gs.PAGE_CONFIRM_FIGHT,
})
_BOARD_PAGE_NAMES = frozenset({_gs.PAGE_BOARD, _gs.PAGE_BENCH_FULL})
_BATTLE_RESULT_NAMES = frozenset({
    _gs.PAGE_BATTLE, _gs.PAGE_NODE_RESULT, _gs.PAGE_MATCH_RESULT,
})
_ESC_RECOVERY_PAGE_NAMES = (
    (_ACTIVE_PAGE_NAMES - _BATTLE_RESULT_NAMES - frozenset({
        _gs.PAGE_BLACK_MARKET, _gs.PAGE_HALO_REPLACE, _gs.PAGE_HALO_MENTOR,
        _gs.PAGE_DRAGON_CLEANSE, _gs.PAGE_TREASURY,
    }))
    | frozenset({_gs.PAGE_UNKNOWN, _gs.PAGE_CONFLICT})
)
_NO_SUPPLY_RESET_PAGE_NAMES = frozenset({
    _gs.PAGE_CHOICE, _gs.PAGE_UNKNOWN, _gs.PAGE_CONFLICT,
})
_SAME_STAGE_ZERO_PAGE_NAMES = frozenset({
    _gs.PAGE_BATTLE, _gs.PAGE_NODE_RESULT, _gs.PAGE_MATCH_RESULT,
    _gs.PAGE_TIMED_SHOP,
})

# ---- 上游异常类（懒 import；失败退化为本地同层级 stand-in）----
# §101 第二块 pause helper 本地入口：真 pause 模块优先；旧离线
# stub 只有 inspect_pause 时退化为同义 pause（live 语义不变）。
class _PausedError(RuntimeError):
    _m7a_paused = True


def _none_pause(reason, /, game=None, **detail):
    try:
        from custom.core.pause import none_pause
        return none_pause(reason, game=game, **detail)
    except ImportError:
        try:
            from custom.core.pause import inspect_pause
        except ImportError:
            raise _PausedError("none_unknown:" + reason)
        return inspect_pause("none_unknown:" + reason, game=game,
                              **detail)


def _none_pause_raise(reason, /, game=None, **detail):
    _none_pause(reason, game=game, **detail)
    # §359 低监督模式:处置已完成,不 raise 杀 loop
    try:
        from custom.core import low_supervision as _fm359
        if _fm359.enabled():
            return
    except Exception as _fe359:
        if getattr(_fe359, "_m7a_paused", False):
            raise
    raise _PausedError("none_unknown:" + reason)


def _bounded_failure(counts, key, limit, reason, game=None, **detail):
    try:
        from custom.core.pause import note_bounded_failure
        return note_bounded_failure(counts, key, limit, reason,
                                    game=game, **detail)
    except ImportError:
        n = counts.get(key, 0) + 1
        if n >= limit:
            counts[key] = 0
            try:
                from custom.core.pause import inspect_pause
                inspect_pause(reason, game=game, key=str(key),
                               fails=n, limit=limit, **detail)
            except ImportError:
                raise _PausedError(reason)
            return True
        counts[key] = n
        return False


def _hook_pause_raise(reason, exc, /, game=None, **detail):
    try:
        from custom.core.pause import inspect_pause
        inspect_pause(reason, game=game, error=repr(exc)[:200],
                       **detail)
    except ImportError:
        pass
    # §359 低监督模式:处置已完成,不 raise 杀 loop
    try:
        from custom.core import low_supervision as _fm359
        if _fm359.enabled():
            return
    except Exception as _fe359:
        if getattr(_fe359, "_m7a_paused", False):
            raise
    raise _PausedError(reason) from exc


class _StandInError(RuntimeError):
    pass


class _StandInTerminalError(_StandInError):
    pass


class _StandInUnavailable(_StandInTerminalError):
    pass


class _StandInBudgetExceeded(_StandInTerminalError):
    pass


class _StandInPageBlocked(_StandInUnavailable):
    def __init__(self, frame=None, message=""):
        super().__init__(message)
        self.frame = frame


class _StandInRestartRequested(_StandInError):
    def __init__(self, frame=None, reason="", *, owns_exit_prompt=False):
        super().__init__(reason)
        self.frame = frame
        self.owns_exit_prompt = owns_exit_prompt


class _StandInLayoutStalled(_StandInRestartRequested):
    def __init__(self, frame=None, board_key=None):
        super().__init__(frame, "棋盘卡位与部署人数持续冲突")
        self.board_key = board_key


class _StandInOpeningBlocked(_StandInRestartRequested):
    pass


class _StandInEquipmentReplan(_StandInError):
    pass


def _exceptions():
    """上游异常类（名 → 类）。import 失败时逐个退化为同层级 stand-in。"""
    try:
        import tasks.weekly.currency_wars as _cw
    except Exception:
        _cw = None

    def _pick(name, stand_in):
        if _cw is None:
            return stand_in
        return getattr(_cw, name, stand_in)

    return {
        "RestartRequested": _pick("CurrencyWarsRestartRequested",
                                   _StandInRestartRequested),
        "LayoutStalled": _pick("CurrencyWarsLayoutStalled",
                                _StandInLayoutStalled),
        "OpeningBlocked": _pick("CurrencyWarsOpeningBlocked",
                                 _StandInOpeningBlocked),
        "PageBlocked": _pick("CurrencyWarsPageBlocked",
                              _StandInPageBlocked),
        "TerminalError": _pick("CurrencyWarsTerminalError",
                                _StandInTerminalError),
        "EquipmentReplan": _pick("CurrencyWarsEquipmentReplan",
                                  _StandInEquipmentReplan),
        "Unavailable": _pick("CurrencyWarsUnavailable",
                              _StandInUnavailable),
        "BudgetExceeded": _pick("CurrencyWarsBudgetExceeded",
                                _StandInBudgetExceeded),
    }


def _noop_hist(action, **detail):
    return None


def _run_log(level, message):
    """`_play` / 驱动的 run-log（`module.logger.log`，懒 import；离线无
    框架时静默跳过，不影响决策）。"""
    try:
        from module.logger import log as _log
    except Exception:
        return
    try:
        fn = getattr(_log, level, None)
        if callable(fn):
            fn(message)
    except Exception:
        pass


def _page_name(frame):
    """frame.page 的中文名（Page.value；stub 帧可直接给字符串）。"""
    if frame is None:
        return None
    try:
        page = frame.page
    except Exception:
        return None
    if page is None:
        return None
    if isinstance(page, str):
        return page
    try:
        return getattr(page, "value", None) or str(page)
    except Exception:
        return None


def _stage_of(frame):
    if frame is None:
        return None
    try:
        return frame.stage
    except Exception:
        return None


def _derive(game, frame, board=None):
    """本轮推导：`derive_game_state` + 基础表，返 (game_state, progress)。"""
    game_state = _gs.derive_game_state(game, frame, board)
    return game_state, _gs.derive_match_progress(game_state)


def _board_read_evidence(frame, error):
    """§346 数据路证据：棋盘读失败时记 capacity 与可见占用，
    不再 except: pass 吞掉后只剩「数据感知失败」无读数。
    frame 属性读不到记 None，不猜。"""
    def _get(name):
        try:
            return getattr(frame, name, None)
        except Exception:
            return None
    capacity = _get("capacity")
    visible = None
    try:
        slots = frame.slots()
        if slots:
            visible = sum(1 for s in slots
                          if getattr(s, "zone", None) != "bench"
                          and getattr(s, "occupied", False))
    except Exception:
        visible = None
    return {"stage": _stage_of(frame), "page": _page_name(frame),
            "capacity": list(capacity) if capacity else None,
            "visible_field": visible,
            "error": repr(error)[:200]}

# ---- 转移策略（只产出覆盖，不直接调执行器、不抛错）----
class _BaseStrategy:
    """策略基类。`apply(ctx)` 返覆盖 dict 或 None。ctx = {machine,
    game, game_state, frame, progress}。"""

    name = "BaseStrategy"

    def apply(self, ctx):
        return None


class UnknownRecoveryStrategy(_BaseStrategy):
    """UNKNOWN 恢复策略（只作用 UNKNOWN 行；Q5 混合：先 B 后 A）。

    同一轮内先阻塞等 1 秒重推导，还 UNKNOWN 再等 2 秒重推导（等与重推
    导由 `run()` 执行，策略只发 `wait_rederive` 信号；两等不记 streak）。
    两等都还 UNKNOWN，这一轮记 UNKNOWN（对应一路 streak +1），走自然
    重试（返 None，`run()` 照常 `_play_step`）。任一路 streak ≥ 3 →
    RECOVERY（返 `recover` 覆盖，`run()` 调 `_escape_blocked_page`）。
    UI 路与数据路 streak 不混记：`ui_known` 为假走 UI 路，否则
    `data_known` 为假走数据路（UI 不知道时棋盘也读不出，UI 路优先）。
    """

    name = "UnknownRecoveryStrategy"

    def apply(self, ctx):
        machine = ctx["machine"]
        game_state = ctx["game_state"]
        if ctx["progress"] != _gs.UNKNOWN:
            return None
        if not game_state.ui_known:
            road = "ui"
            streak = machine.ui_unknown_streak
        elif not game_state.data_known:
            road = "data"
            streak = machine.data_unknown_streak
        else:
            return None
        if streak >= 3:
            # 已连三轮 UNKNOWN：不再等，直接进 RECOVERY。
            return {"action": "recover", "road": road, "streak": streak,
                    "message": ("UI 感知失败 %d 次" % streak
                                if road == "ui"
                                else "数据感知失败 %d 次" % streak)}
        if machine._unknown_waits == 0:
            return {"action": "wait_rederive", "seconds": 1, "road": road}
        if machine._unknown_waits == 1:
            return {"action": "wait_rederive", "seconds": 2, "road": road}
        # 两等都还 UNKNOWN：本轮记 UNKNOWN，对应一路 streak +1。
        if road == "ui":
            machine.ui_unknown_streak += 1
            streak = machine.ui_unknown_streak
        else:
            machine.data_unknown_streak += 1
            streak = machine.data_unknown_streak
        machine._hist("match_unknown", error=None,
                      before_page=game_state.ui.page,
                      before_stage=game_state.data.stage,
                      road=road, streak=streak, wait_seconds=3,
                      strategy=self.name)
        if streak >= 3:
            return {"action": "recover", "road": road, "streak": streak,
                    "message": ("UI 感知失败 %d 次" % streak
                                if road == "ui"
                                else "数据感知失败 %d 次" % streak)}
        return None


class StallStrategy(_BaseStrategy):
    """stall 策略（只作用 PLAYING/FINAL 行；Q1 A）。

    条件与响应原样搬 `_play` 的 stall 分支：BOARD 且 same_stage > 16
    或 prepare_failures ≥ 2 → 记 `match_stall` 后：
    - `tried_conflict` 非空且冲突键仍同 → `observe`（18 秒观察，
      `run()` 执行；变了清计数 + 下一轮，未变抛 LayoutStalled）。
    - `tried_conflict` 非空但冲突键已变 → `reset_stall`（清计数 +
      下一轮；设计 MD 的动作表未单列此路，见 `run()` 注释）。
    - `tried_conflict` 为空且冲突键非空 → `advance`（记下冲突键，
      `run()` 调 `_advance_existing_team()`）。
    - `tried_conflict` 为空且冲突键为空 → 暂停s ≥ 3 时三路升级
     （OpeningBlocked / RestartRequested / PageBlocked，以 `raise`
      覆盖给出异常实例，`run()` 抛）；否则 `advance`。
    冲突键判定经 `game._conflicted_board_key` 只读调用（策略不自己读
    像素，只把 frame 透传给 game 的只读 helper）。
    """

    name = "StallStrategy"

    def apply(self, ctx):
        machine = ctx["machine"]
        game = ctx["game"]
        game_state = ctx["game_state"]
        frame = ctx["frame"]
        if ctx["progress"] not in (_gs.PLAYING, _gs.FINAL):
            return None
        if game_state.ui.page != _gs.PAGE_BOARD:
            return None
        if not (machine.same_stage > 16 or machine.prepare_failures >= 2):
            return None
        machine._hist("match_stall", stage=game_state.data.stage,
                      page=game_state.ui.page,
                      same_stage=machine.same_stage,
                      prepare_failures=machine.prepare_failures,
                      preparation_pauses=machine.preparation_pauses,
                      tried_conflict=machine.tried_conflict,
                      strategy=self.name)
        conflict = game._conflicted_board_key(frame, machine.tried_conflict)
        tried = machine.tried_conflict
        if tried is not None:
            if conflict == tried:
                return {"action": "observe", "conflict": conflict}
            return {"action": "reset_stall"}
        if conflict is not None:
            return {"action": "advance", "conflict": conflict}
        if machine.preparation_pauses >= machine.MAX_PREPARATION_PAUSES:
            exc = _exceptions()
            if game._opening_front_empty(frame):
                return {"action": "raise",
                        "exc": exc["OpeningBlocked"](
                            frame, "多次复核后仍无法部署前台角色")}
            reason = "多次复核后仍无法完成备战并推进"
            if game._restartable_board(frame):
                return {"action": "raise",
                        "exc": exc["RestartRequested"](frame, reason)}
            return {"action": "raise",
                    "exc": exc["PageBlocked"](
                        frame,
                        f"节点 {game_state.data.stage or '开局'} {reason}，"
                        "已保留当前现场")}
        return {"action": "advance", "conflict": None}


class AbandonOpeningStrategy(_BaseStrategy):
    """弃局两轮确认策略（OPENING/PLAYING 行 + BOARD 页；Q2 C，§58 扩）。

    `_check_custom_abandon_opening` 本体原样搬进策略（`_play_step`
    两处调用点删除是 L2 的事）。`_custom_abandon_opening` /
    `_custom_abandon_seen` / `_custom_just_abandoned` 三个量由机器拥有
    （放机器实例属性）；`_custom_abandon_opening` 的 setter 是 L2
    `_choose_investment`（写 game 侧），策略每轮先从 game 侧同步一次
    再判定，清除时双向同步。`should_abandon()`（`opening`，即
    CURRENT_TARGET is None）须连续确认 2 轮才抛 `RestartRequested`
    （以 `restart` 覆盖给出，`run()` 记 RESTART 转移后重抛）；
    中间一轮不成立即清零。弃局时 `_custom_just_abandoned=True`（机器
    + game 双写），下一局开局门照旧读它。

    §58：门从 OPENING 扩为 (OPENING or PLAYING) 且页为 BOARD（页取
    自 GameState，不读原帧）。备战页 can_exit 真、ESC 能唤出退出提
    示（12-03 实跑）；REVEAL 页 ESC 唤不出提示（16:31:18 实锤）、
    BATTLE 页 can_exit 为假，两者都不纳入触发。FINAL 行不触发。
    """

    name = "AbandonOpeningStrategy"

    def apply(self, ctx):
        machine = ctx["machine"]
        game = ctx["game"]
        frame = ctx["frame"]
        # §58：OPENING 或 PLAYING 行、且当前页为 BOARD 才评估。
        # §114：UNKNOWN 行 + BOARD 页 + confirmed（开局判定已在
        # 投资页确知，§114 opening.resolve 置旗）也评估——首帧
        # BOARD 因 last_board=None 数据路 UNKNOWN，旧门要等
        # 1+2 秒重推导+整轮 prepare 才弃；棋盘数据读没读出与
        # ESC 无关，restart 机器自带 fresh observe+BOARD settle
        # +双 ESC+REVEAL 点掉。未 confirmed 的 UNKNOWN 不评估
        # （单帧误读/REVEAL 两轮确认原义不变）。
        if ctx["game_state"].ui.page != _gs.PAGE_BOARD:
            return None
        # §312：除 1-1 外不弃。stage 确知非 1-1 清残旗不评估；
        # stage None 不猜不弃。
        _stage312 = ctx["game_state"].data.stage
        if _stage312 != "1-1":
            if _stage312 is not None:
                from custom.core.abandon_status import clear_abandon_flags
                clear_abandon_flags(game)
                machine._custom_abandon_opening = False
                machine._custom_abandon_seen = 0
            return None
        if ctx["progress"] not in (_gs.OPENING, _gs.PLAYING):
            if not (ctx["progress"] == _gs.UNKNOWN
                    and getattr(game, "_custom_abandon_confirmed",
                                False)):
                return None
        # setter 在 L2（game 侧）：每轮先同步，再判定。
        # §171：confirmed 单独即确知错局（重启清 opening 旗后
        # 残 confirmed 不许再被 §63 清旗口径抹掉——那正是快速
        # 弃局永不生效的一环）；任一旗在即评估。
        machine._custom_abandon_opening = bool(
            getattr(game, "_custom_abandon_opening", False)
            or getattr(game, "_custom_abandon_confirmed", False))
        if not machine._custom_abandon_opening:
            # §58：旗为假提前返回时同步清 seen（现行只在
            # should_abandon 为假时清，残 seen 跨局/跨旗泄漏）。
            machine._custom_abandon_seen = 0
            game._custom_abandon_seen = 0
            return None
        abandon = False
        try:
            from custom import opening as _op
            abandon = _op.should_abandon()
        except Exception as exc:
            # §101 第二块：should_abandon 抛错不吞成不弃局，
            # pause 后 raise。
            from custom.core import coin_actions as _ca
            _hook_pause_raise("should_abandon_error", exc, game=game)
        if abandon:
            # 两轮确认：1-1 入场奇遇（REVEAL）可能在首轮 BOARD 帧后才
            # 弹出，ESC 关不掉它；等一轮让 REVEAL 分支先点掉再放弃
            # （2026-11-22 实跑教训）。
            machine._custom_abandon_seen = getattr(
                machine, "_custom_abandon_seen", 0) + 1
            # §63：检查点 3 确知 env 错误时一轮确认；开局门单独置旗
            # 保留两轮（防单帧误读/REVEAL）。
            _need = 1 if getattr(game, "_custom_abandon_confirmed",
                                 False) else 2
            if machine._custom_abandon_seen >= _need:
                machine._custom_abandon_opening = False
                machine._custom_abandon_seen = 0
                machine._custom_just_abandoned = True
                game._custom_abandon_opening = False
                game._custom_abandon_seen = 0
                game._custom_abandon_confirmed = False  # §63
                game._custom_just_abandoned = True
                # §252 弃局局终 game status（每局一条，reset 清旗）
                try:
                    from custom import hooks as _hooks252
                    from custom.core.game_end_status import log_game_end
                    log_game_end(game, _hooks252.state, "abandon")
                except Exception:
                    pass
                return {"action": "restart",
                        "message": "开局未刷到目标星徽，放弃重开"}
        else:
            machine._custom_abandon_opening = False
            machine._custom_abandon_seen = 0
            game._custom_abandon_opening = False
            game._custom_abandon_seen = 0
            game._custom_abandon_confirmed = False  # §63
        return None


# 注册顺序即优先级（后者覆盖前者；env-check 若收进来，插在 Stall
# 之后、Abandon 之前）。策略实例无状态（状态全在机器上，可共用），
# 每台机器取一份拷贝，免得调用方原地改注册表影响别台机器。
DEFAULT_STRATEGIES = [
    UnknownRecoveryStrategy(),
    StallStrategy(),
    AbandonOpeningStrategy(),
]


class MatchMachine:
    """一局的决策状态机（只决策不执行，只读 GameState）。

    状态（类属性，串与 game_state 同一批；L2 以 `_MatchMachine.<NAME>`
    引用）：OPENING / PLAYING / FINAL / RESULT / RESTART / UNKNOWN /
    RECOVERY / DONE。`run()` 是 `_play` 的原样搬运；`reset()` 清
    stall 六计数器 + 两路 unknown streak + 弃局确认态，`state` 回
    None（设计 MD 写“state 回 ENTER”，状态表无 ENTER，None 即“上一
    轮无推导值”，首轮转移 log 的 from 为 None）。
    """

    OPENING = _gs.OPENING
    PLAYING = _gs.PLAYING
    FINAL = _gs.FINAL
    RESULT = _gs.RESULT
    RESTART = _gs.RESTART
    UNKNOWN = _gs.UNKNOWN
    RECOVERY = _gs.RECOVERY
    DONE = _gs.DONE

    # 上游常量（类属性，测试可覆写加速）。
    STALL_SECONDS = 18
    ACTION_POLL = 0.22
    MAX_PREPARATION_PAUSES = 3
    MAX_PAGE_FAILURES = 6

    def __init__(self, hist=None, strategies=None):
        self._hist_fn = hist if callable(hist) else _noop_hist
        self.strategies = (list(strategies) if strategies is not None
                           else list(DEFAULT_STRATEGIES))
        self.reset()

    def reset(self):
        """新局复位：清 stall 六计数器 + 两路 unknown streak + 弃局确认
        态，`state` 回 None，`_stage` 回 None。

        `_custom_just_abandoned` 不清：它是跨局信号（上一局弃局时置，
        下一局开局门读），不是本局确认态；`_play` 入口也不清它。
        """
        self.same_stage = 0
        self.prepare_failures = 0
        self.preparation_pauses = 0
        self.page_failures = 0
        self.failed_context = None
        self.tried_conflict = None
        self.ui_unknown_streak = 0
        self.data_unknown_streak = 0
        self._unknown_waits = 0
        self._custom_abandon_seen = 0
        self._custom_abandon_opening = False
        self._custom_abandon_confirmed = False  # §63
        self._stage = None
        self.state = None

    @classmethod
    def for_game(cls, game, hist=None):
        """挂 `game._match_machine` 的缓存（同四机模式）。传入真 hist
        时换上（免得 no-op hist 常驻，§55 同款）。"""
        machine = getattr(game, "_match_machine", None)
        if machine is None:
            machine = cls(hist=hist)
            game._match_machine = machine
        elif hist is not None:
            machine._hist_fn = hist
        return machine

    def _hist(self, action, **detail):
        try:
            self._hist_fn(action, **detail)
        except Exception:
            pass

    def _note_state(self, to_state, game_state):
        """转移 log（`self.state` 变时记 `match_state`，from → to +
        stage/page）；`self.state` 只存上一轮推导值。"""
        from_state = self.state
        if from_state != to_state:
            self._hist("match_state",
                       **{"from": from_state, "to": to_state,
                          "stage": (game_state.data.stage
                                    if game_state is not None else None),
                          "page": (game_state.ui.page
                                   if game_state is not None else None)})
            self.state = to_state

    def _note_restart(self, game, frame, reason):
        """记 RESTART 转移（`match_restart`，reason、stage）：置
        state=RESTART。`RestartRequested` 出 `run()` 的唯一记录点是
        `run()` 的 `(TerminalError, RestartRequested)` except（见该处），
        本 helper 只做记录 + 置状态。"""
        self.state = self.RESTART
        self._hist("match_restart", reason=reason,
                   stage=_stage_of(frame), page=_page_name(frame))

    def _note_stage_change(self, game, frame):
        """`_play` 的 stage 变化检测（原样）：stage 变即清 stall 计数器
        + tried_conflict，记 `last_result_stage`，BOARD 页清
        battle_auto，记节点 log。"""
        current_stage = _stage_of(frame)
        if current_stage and current_stage != self._stage:
            self.tried_conflict = None
            self._stage = current_stage
            game.last_result_stage = current_stage
            self.same_stage = 0
            self.prepare_failures = 0
            self.preparation_pauses = 0
            if _page_name(frame) in _BOARD_PAGE_NAMES:
                game.battle_auto_attempts = 0
                game.battle_auto_retry_at = None
            _run_log("info", f"货币战争节点 {current_stage}")

    def _observe_conflict(self, game, frame, override):
        """stall 的 18 秒观察（执行动作）：轮询 `_observe()`，棋盘冲突
        键变了即返观察到的帧；18 秒未变即抛 LayoutStalled。"""
        conflict = override.get("conflict")
        until = time.monotonic() + self.STALL_SECONDS
        while time.monotonic() < until:
            time.sleep(self.ACTION_POLL)
            frame = game._observe()
            if game._conflicted_board_key(frame, conflict) != conflict:
                break
        else:
            exc_cls = _exceptions()["LayoutStalled"]
            raise exc_cls(frame, conflict)
        return frame

    def _escape_after_blocked(self, game, error, reason, streak, road,
                              strategy=None):
        """RECOVERY 入口（共用）：记 `match_recovery`（原因、streak、
        哪一路、stage），置 state=RECOVERY，调现行
        `_escape_blocked_page(error, _escaped_pages)`；成功回可用帧即
        清两路 streak 与 page_failures 与 stall 计数器，返恢复后的帧。
        §336：原生 ESC 恢复失败不再整轮退出（2026-12-19 09:31 棋盘
        卡位冲突数据感知失败 3 次后 ESC 未推进，loop 静默死亡约
        3 小时、守望只见心跳失联）——改 inspect_pause 截图+log
        阻塞拿证据，恢复后清 streak 以新鲜帧重算；仍读不出会再
        攒满 streak 再暂停，不静默、不盲跑。预算耗尽与重开请求
        是合法终局/转移，照旧重抛；pause_ctl 未启用（暂停不了）
        时重抛原错，不假装停住。"""
        self.state = self.RECOVERY
        self._hist("match_recovery", reason=reason, streak=streak,
                   road=road,
                   stage=_stage_of(getattr(error, "frame", None)),
                   strategy=strategy)
        _error_frame = (getattr(error, "frame", None)
                        or getattr(game, "frame", None))
        try:
            frame = _intent_call(
                game, _error_frame, "match", "escape_blocked_page",
                lambda: game._escape_blocked_page(
                    error, game._escaped_pages),
                stage=_stage_of(_error_frame),
                precondition=lambda s: error is not None
                and getattr(game, "_escaped_pages", None) is not None,
                detail={"reason": reason, "road": road,
                        "stage": _stage_of(_error_frame)})
        except Exception as escape_error:
            _exc = _exceptions()
            if isinstance(escape_error, (_exc["BudgetExceeded"],
                                         _exc["RestartRequested"])):
                raise
            if getattr(escape_error, "_m7a_paused", False):
                # 意图契约已暂停拿过证据，恢复后从根重展开，不双停。
                raise
            from custom.core.pause import inspect_pause
            paused = inspect_pause(
                "recovery_escape_failed", game=game,
                stage=_stage_of(_error_frame), road=road,
                streak=streak, error=repr(escape_error)[:200],
                recovery_reason=str(reason)[:200])
            if not paused:
                raise
            frame = game._observe()
        # §111：recovery 成功即清意图集，恢复后对新鲜感知重算。
        try:
            from custom.core.reset import clear_intents
            clear_intents(game, reason="recovery")
        except Exception:
            pass
        self.ui_unknown_streak = 0
        self.data_unknown_streak = 0
        self.page_failures = 0
        self.same_stage = 0
        self.prepare_failures = 0
        self.preparation_pauses = 0
        return frame

    def _apply_strategies(self, game, game_state, frame, progress):
        """按注册顺序逐个过策略，最后一个非 None 的覆盖赢（组合框架）。"""
        ctx = {"machine": self, "game": game, "game_state": game_state,
               "frame": frame, "progress": progress}
        override = None
        for strategy in self.strategies:
            result = strategy.apply(ctx)
            if result is not None:
                override = result
        return override

    def _return_done(self, game, frame):
        """离开对局（HOME/WEEKLY）：记整局结果，返帧（`_play` 原样）。"""
        outcome = {True: "胜利", False: "失败", None: "未知"}[
            getattr(game, "result", None)]
        _run_log("info", f"已离开货币战争对局，整局结果：{outcome}")
        return frame

    def run(self, game, frame, *, resume_current=False):
        """一局的决策循环（`_play` 的原样搬运，只决策不执行）。

        契约与现行 `_play` 一致：返离开对局时的帧（HOME/WEEKLY），或抛
        `RestartRequested`（弃局/重开，驱动接住）/`TerminalError`（整局
        失败）。`resume_current=False` 时 reset（新局），True 时不
        reset（续同一局）。`run()` 入口若 `self.state == RESTART`，
        按 `resume_current` 记出边（False → OPENING，True → PLAYING）——
        出边在首轮 derive 的 `match_state` 转移 log 里体现（RESTART →
        OPENING/PLAYING）。§67 Phase 0：默认执行分支改调 custom
        `play_step`（等行为薄路由），不再直接调上游 `game._play_step`。
        """
        if not resume_current:
            # reset() 把 state 清回 None，但 RESTART 是上一局的边界标记：
            # 下一轮调入时要记 RESTART → OPENING/PLAYING 的出边，故跨
            # reset 保留 RESTART 态（首轮 derive 的 match_state 转移 log
            # 即出边；resume_current=True 时不 reset，state 自然保留）。
            was_restart = self.state == self.RESTART
            self.reset()
            if was_restart:
                self.state = self.RESTART
        self._stage = getattr(game, "last_result_stage", None)
        board = getattr(game, "last_board", None)
        _exc = _exceptions()
        _PageBlocked = _exc["PageBlocked"]
        _EquipmentReplan = _exc["EquipmentReplan"]
        _TerminalError = _exc["TerminalError"]
        _RestartRequested = _exc["RestartRequested"]
        while True:
            # --- 轮首：冲突清理 + 活跃页记录 + 推导 + DONE ---
            page_name = _page_name(frame)
            if self.tried_conflict is not None and page_name != _gs.PAGE_BOARD:
                self.same_stage = 0
                self.prepare_failures = 0
                self.preparation_pauses = 0
                self.tried_conflict = None
            if page_name in _ACTIVE_PAGE_NAMES:
                game._last_match_page = page_name
            board = getattr(game, "last_board", None)
            game_state, progress = _derive(game, frame, board)
            self._note_state(progress, game_state)
            if progress == _gs.DONE:
                return self._return_done(game, frame)
            game._check_budget()
            progress_snapshot = game.preparation_progress
            before = frame
            try:
                if page_name not in _NO_SUPPLY_RESET_PAGE_NAMES:
                    game._reset_supply()
                self._note_stage_change(game, frame)
                if page_name in _SAME_STAGE_ZERO_PAGE_NAMES:
                    # 游戏内倒计时、战斗和结算有各自的时限，仍受任务总预算约束。
                    self.same_stage = 0
                else:
                    self.same_stage += 1
                    if self.same_stage == 17:
                        _run_log("warning",
                                 f"节点 {self._stage or '开局'} 转场较慢，"
                                 "优先推进现有阵容")
                # --- 策略应用（内层重推导循环：wait_rederive 在此循环内）---
                self._unknown_waits = 0
                override = None
                outer_continue = False
                while True:
                    override = self._apply_strategies(
                        game, game_state, frame, progress)
                    if override is None:
                        break
                    action = override.get("action")
                    if action == "wait_rederive":
                        # Q5：等在同一轮内，不记 streak；等完重推导。
                        time.sleep(override["seconds"])
                        self._unknown_waits += 1
                        frame = game._observe()
                        page_name = _page_name(frame)
                        if override.get("road") == "data":
                            try:
                                frame, board = game._read_board(frame)
                            except Exception as read_error:
                                # §346: 不吞读数。合成动画/卡位冲突
                                # 期间 board=None 是感知欠账，log 带
                                # capacity/visible 供暂停定性。
                                board = None
                                self._hist(
                                    "board_read_failed",
                                    **_board_read_evidence(
                                        frame, read_error))
                        self._note_stage_change(game, frame)
                        game_state, progress = _derive(game, frame, board)
                        self._note_state(progress, game_state)
                        if progress == _gs.DONE:
                            return self._return_done(game, frame)
                        continue
                    if action == "observe":
                        frame = self._observe_conflict(game, frame, override)
                        self.same_stage = 0
                        self.prepare_failures = 0
                        self.preparation_pauses = 0
                        self.tried_conflict = None
                        outer_continue = True
                        break
                    if action == "reset_stall":
                        # 冲突已变：清计数 + 下一轮（`_play` 原样；设计
                        # MD 的动作表未单列此路，见 StallStrategy）。
                        self.same_stage = 0
                        self.prepare_failures = 0
                        self.preparation_pauses = 0
                        self.tried_conflict = None
                        outer_continue = True
                        break
                    break
                if outer_continue:
                    continue
                # 分发用的 before 是实际分发的帧（wait 后已是 fresh 帧）。
                before = frame
                if override is not None:
                    action = override.get("action")
                    if action == "advance":
                        if "conflict" in override:
                            self.tried_conflict = override["conflict"]
                        self.preparation_pauses += 1
                        from custom.core.prepare import advance_existing_team as _advance
                        frame = _advance(game, self._hist)
                    elif action == "restart":
                        raise _RestartRequested(
                            frame, override.get("message", ""))
                    elif action == "recover":
                        error = _exc["PageBlocked"](
                            frame, override.get("message", ""))
                        frame = self._escape_after_blocked(
                            game, error, override.get("message", ""),
                            override.get("streak", 0), override.get("road"),
                            strategy=UnknownRecoveryStrategy.name)
                    elif action == "raise":
                        raise override["exc"]
                    else:
                        raise ValueError(f"未知策略覆盖动作：{action!r}")
                else:
                    # §67 Phase 0：默认执行分支改调 custom play_step（等行为薄路由），
                    # 不再直接调上游 game._play_step；异常契约不变。
                    frame = _play_step(game, frame, self._hist)
                self.page_failures = 0
            except _PageBlocked as error:
                # stall 升级抛 PageBlocked，或 _play_step 抛 PageBlocked：
                # 进 RECOVERY（记 match_recovery，ESC + 同层核对）。
                frame = self._escape_after_blocked(
                    game, error, str(error),
                    max(self.ui_unknown_streak, self.data_unknown_streak),
                    None)
            except _EquipmentReplan as error:
                # 软恢复：记 log、用 self.frame 继续，不进 RECOVERY。
                _run_log("info", str(error))
                frame = game.frame
            except (_TerminalError, _RestartRequested) as error:
                # RESTART 转移的唯一记录点：RestartRequested 出 run()
                # 前记 match_restart（弃局 reason=opening_abandon，
                # 其余 reason=str(error)），后重抛。
                if isinstance(error, _RestartRequested):
                    reason = str(error)
                    if "开局未刷到目标星徽" in reason:
                        reason = "opening_abandon"
                    self._note_restart(
                        game, getattr(error, "frame", None) or frame, reason)
                raise
            except Exception as error:
                if _page_name(before) == _gs.PAGE_BOARD:
                    self.prepare_failures += 1
                    # §225 有界守卫：StallStrategy 只作用 PLAYING/
                    # FINAL，1-1 target 未定时 progress=OPENING，
                    # prepare 反复抛错曾无界静默循环（2026-12-17
                    # 04:04 起每约 2.5 秒一轮、无暂停）。备战页
                    # 连续失败达 6 次 fail-closed 暂停留证据，
                    # 清零后恢复再试（仍有界）。正常推进时
                    # preparation_progress 变化会清零计数，
                    # 不误伤合法多轮备战。
                    if self.prepare_failures >= 3:  # §416 有界收紧
                        failures = self.prepare_failures
                        self.prepare_failures = 0
                        from custom.core.pause import inspect_pause
                        inspect_pause(
                            "prepare_failure_loop", game=game,
                            stage=_stage_of(before),
                            failures=failures,
                            error=repr(error)[:200])
                if _page_name(before) == _gs.PAGE_BOARD:
                    # §416 备战页异常禁原生 _recover_play_step：
                    # 其恢复 ESC 开中断挑战框会被点掉误弃整局
                    # （2026-12-20 3-4 实锤）。堆栈落 log，取新鲜
                    # 帧回轮顶重算；连续失败上方有界暂停拿证据。
                    import traceback as _tb416
                    try:
                        from custom.core import coin_actions as _ca416
                        _ca416._log(
                            "prepare_exception_no_native_recover",
                            False, stage=_stage_of(before),
                            error=repr(error)[:200],
                            traceback=_tb416.format_exc()[-1500:],
                            failures=self.prepare_failures)
                    except Exception:
                        pass
                    frame = game._observe()
                    time.sleep(self.ACTION_POLL)
                    continue
                if _page_name(before) in (_gs.PAGE_UNKNOWN,
                                          _gs.PAGE_CONFLICT):
                    # §548 未知页禁原生 _recover_play_step：其
                    # 恢复点击在旁支页乱点出对局（14:02 实锤）。
                    # 硬闩锁暂停留现场，恢复后新鲜帧回轮顶。
                    from custom.core.pause import fallback_pause
                    fallback_pause(
                        "unknown_page_recover_blocked",
                        stage=_stage_of(before),
                        page=_page_name(before),
                        error=repr(error)[:200])
                    frame = game._observe()
                    time.sleep(self.ACTION_POLL)
                    continue
                try:
                    frame = _intent_call(
                        game, before, "match", "recover_play_step",
                        lambda: game._recover_play_step(before, error),
                        stage=_stage_of(before),
                        detail={"stage": _stage_of(before),
                                "page": _page_name(before),
                                "error": repr(error)[:160]})
                    if (_page_name(before) != _gs.PAGE_BOARD
                            and _page_name(before) in _ESC_RECOVERY_PAGE_NAMES
                            and game._same_recovery_layer(
                                before.action_context,
                                frame.action_context)):
                        page, node, title = frame.action_context
                        _, previous_node, previous_title = before.action_context
                        context = (page, node or previous_node or self._stage,
                                   title or previous_title)
                        if (self.failed_context is None
                                or not game._same_recovery_layer(
                                    self.failed_context, context)):
                            self.page_failures = 0
                        self.page_failures += 1
                        self.failed_context = context
                        if self.page_failures >= self.MAX_PAGE_FAILURES:
                            raise _PageBlocked(
                                frame,
                                f"{_page_name(frame)}多次复核未推进：{error}"
                            ) from error
                    else:
                        self.page_failures = 0
                except _PageBlocked as blocked:
                    # page_failures ≥ 6：进 RECOVERY（记 match_recovery）。
                    frame = self._escape_after_blocked(
                        game, blocked, str(blocked),
                        max(self.ui_unknown_streak, self.data_unknown_streak),
                        None)
            if game.preparation_progress != progress_snapshot:
                self.tried_conflict = None
                # 连续待安放时可留在同一页。只用已确认的经验到账、出队部署或腾位回执重置停滞计数。
                self.same_stage = 0
                self.prepare_failures = 0
                self.preparation_pauses = 0
            time.sleep(self.ACTION_POLL)


def entry_direct_resume_reason(frame):
    """入口帧已是自定义路由确知页则返原因，否则 None。

    茶歇五态（§283）/强敌来袭双锚定（§284）：跳过原生
    enter_with_recovery 复合意图，直进 play 路由单意图执行。
    感知不确知返 None，走原 enter，不猜。
    """
    from custom.core.tea_machine import perceive as _tp
    if _tp(frame)["state"] != "unknown":
        return "tea"
    from custom.core.boss_preview_page import is_boss_preview
    if is_boss_preview(frame):
        return "boss_preview"
    # §446 投资待选备战：返回投资按钮在场确知对局内待选态，
    # 跳过原生 enter（UNKNOWN 帧意图契约必挂）直进 play 路由
    # 点回投资页识别三卡继续。
    try:
        if frame.find("返回投资", contains=True) is not None:
            return "investment_return"
    except Exception:
        pass
    return None


def run_with_restarts(game, frame, hist=None):
    """咱们的驱动函数（`_play_with_restarts` 的翻版，参考旧代码、只改
    影响处；驱动函数与决策函数分开写）。

    唯一改动：`resume_current=False` 时（新局），先调
    `game._enter_with_recovery(frame, resume=False)` 进场，True 时
    跳过；进场失败（返 None）即记 `match_entry_failed` 后返原帧（仿
    `start` 的 break 语义，整局流程优雅结束，不抛错）。其余原样：
    can_exit / recovered 闭包、`_restart_match`、计数（§172 起
    重开无上限，计数只进 log）、
    finally（`in_match` / `unidentified_since`）。`start` 改调本函数
    是 L2 的事（上游 `_play_with_restarts` 原函数不动、不再被调）。

    `hist`：proc_history 注入（`_proc_hist`）；不传即 no-op。
    """
    hist_fn = hist if callable(hist) else _noop_hist
    _exc = _exceptions()
    _RestartRequested = _exc["RestartRequested"]
    restarts = 0
    resume_current = False
    game.in_match = True
    try:
        while True:
            if not resume_current:
                # §462 pending_claim 先领链路奖励换目标再进新局
                try:
                    from custom.core.bond_claim import claim_pending
                    frame, _claimed = claim_pending(game, frame)
                except Exception as _ce:
                    if getattr(_ce, "_m7a_paused", False):
                        raise
                    _hook_pause_raise(
                        "bond_claim_error", _ce,
                        stage=_stage_of(frame))
                # §283/§284 感知先行入口：茶歇五态/强敌来袭
                # 双锚定确知即跳过原生 enter 直进 play 路由。
                # enter 是复合执行器（内含 play_step 路由子意图），
                # 包在 match 意图里再触发 boss_preview click_blank
                # 必 intent_mutex_conflict（15:27 live 实锤）；
                # 强敌没啥可选、点空白就行（用户定），不该暂停。
                if entry_direct_resume_reason(frame) is not None:
                    resume_current = True
                    continue
                entered = _intent_call(
                    game, frame, "match", "enter_with_recovery",
                    lambda: game._enter_with_recovery(
                        frame, resume=False),
                    precondition=lambda s: not resume_current,
                    detail={"stage": _stage_of(frame),
                            "page": _page_name(frame)})
                if entered is None:
                    hist_fn("match_entry_failed", stage=_stage_of(frame),
                            page=_page_name(frame))
                    # §113 入口失败不许静默返回外层无退避空转
                    # （23:02 reset 洪水同类）：pause+raise。
                    _hook_pause_raise(
                        "match_entry_failed",
                        RuntimeError("match_entry_failed"), game=game,
                        stage=_stage_of(frame), page=_page_name(frame))
                    # §521 _hook_pause_raise 主线必 raise PausedError
                    # 暂停拿证据（不喂 None）；低监督 disposition
                    # continue_safe 时它返回，绝不 frame=None 喂
                    # _play——保留入口帧 resume 硬推进 play 路由，
                    # 永不半途弃局。
                    resume_current = True
                    continue
                frame = entered
            try:
                # §179 不包裹：_play 是 MatchMachine 整局循环，
                # 内含全部子意图；_restart_match 同理（RestartMachine）。
                if resume_current:
                    return game._play(frame, resume_current=True)
                return game._play(frame)
            except _RestartRequested as error:
                frame, reason = error.frame, str(error)
                opening = isinstance(error, _exc["OpeningBlocked"])
                custom_abandon = "开局未刷到目标星徽" in reason
                conflict = (error.board_key
                            if isinstance(error, _exc["LayoutStalled"])
                            else None)
                owns_exit_prompt = error.owns_exit_prompt
            stage = _stage_of(frame)
            if stage != "1-1":
                # §416/§519 弃局只许确知 1-1（§312）：中局或
                # stage 未知 RestartRequested（含 OpeningBlocked
                # 前台空）不走 _restart_match ESC 弃局，暂停拿
                # 证据后 resume 续旧局（2026-12-20 3-4 误弃
                # 实锤；§519 用户定永不半途弃局，opening 旗
                # 不再绕门，stage None 不猜是开局）。
                from custom.core.pause import inspect_pause
                inspect_pause("restart_requested_midgame", game=game,
                              stage=stage, restart_reason=str(reason)[:200])
                resume_current = True
                continue
            location = stage or _page_name(frame)
            # §172 无限刷开局：重开无上限（用户 2026-12-15 定）。旧口径
            # 开局 cap 靠 _custom_equip_off 才放开到 999、否则 8，非开局
            # cap 2；§171 快速弃局在 coin_cycle_step 置该旗之前就弃局，
            # 16:42 起连刷 9 局全程 cap=8，16:50 撞上限整轮退出。
            # 上限整段删除（不是改大冒充无限）：restarts 只计数进 log，
            # 任何数值都不再让驱动退出；停不停由暂停/用户决定。
            _run_log("warning",
                     f"{location} {reason}，尝试重开"
                     f"（第 {restarts + 1} 次，无上限）")

            def can_exit(f):
                if custom_abandon:
                    return _page_name(f) in (_gs.PAGE_BOARD, _gs.PAGE_REVEAL)
                if conflict is not None:
                    return game._conflicted_board_key(f, conflict) == conflict
                if opening:
                    return game._opening_front_empty(f)
                return _stage_of(f) == stage and game._restartable_board(f)

            def board_state(f):
                advance = f.board_advance
                field = tuple((s.zone, s.point, s.occupied)
                              for s in f.field_slots())
                return (_stage_of(f), f.capacity,
                        advance.text if advance else None, field)

            blocked_state = (board_state(frame)
                             if _page_name(frame) == _gs.PAGE_BOARD
                             and not opening and conflict is None else None)

            def recovered(f):
                if custom_abandon:
                    return False
                if _page_name(f) != _gs.PAGE_BOARD:
                    return _page_name(f) in _ACTIVE_PAGE_NAMES
                if conflict is not None:
                    # ESC 发出前棋盘已恢复、节点/控件已变或不再可信，交回原局，不弃局。
                    return game._conflicted_board_key(f, conflict) != conflict
                if _stage_of(f) and f.halo_preview():
                    return True
                if opening:
                    return game._opening_can_continue(f)
                return (game._restartable_board(f)
                        and board_state(f) != blocked_state)

            # §172 start_new 恒 True：重开后永远开新局，不存在
            # 「已达上限只结束不开新局」分支。
            frame, ended = game._restart_match(
                frame, can_exit=can_exit, recovered=recovered,
                start_new=True, owns_exit_prompt=owns_exit_prompt,
                require_same_origin=conflict is not None)
            restarts += int(ended)
            resume_current = not ended
    finally:
        game.in_match = False
        game.unidentified_since = None


# ---- 模块级别名（与类属性同一批串；L2 以 `_MatchMachine.<NAME>` 引用类属性）----
OPENING = MatchMachine.OPENING
PLAYING = MatchMachine.PLAYING
FINAL = MatchMachine.FINAL
RESULT = MatchMachine.RESULT
RESTART = MatchMachine.RESTART
UNKNOWN = MatchMachine.UNKNOWN
RECOVERY = MatchMachine.RECOVERY
DONE = MatchMachine.DONE
