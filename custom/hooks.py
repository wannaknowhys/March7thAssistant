"""自定义钩子：星徽记账 + 局终写 expected_done + 开局刷日志 + 失败状态落盘。

由 L2 钩子调用（currency_wars.py 的 _on_match_result / _equip_on_page /
_select_rank / _prepare / _choose_investment / _choice_option）。
§101 第二块：决策 hook 异常不再吞错落回原生——inspect_pause
后 raise（prepare 机器记 hook_fail 进 RECOVERY）；观测层 log
通道 except 保留（§100 丢失计数）。
"""

import json
import sys
import re
import time
from pathlib import Path

import numpy as np

from custom.core.data import STATE_PATH
from custom.core.logging import (
    BENCH_LOG,
    GUARD_LOG,
    INVESTMENT_VIEW_LOG,
    OPENING_LOG,
    PROBE_LOG,
    REROLL_LOG,
    append_jsonl,
    log_choice,
    log_machine,
    log_opening,
    log_sell,
    log_shop_refresh,
)

FAILURE_DIR = Path("custom/data/failures")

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


from custom.core.state import MatchState
from custom.core.unknown_gate import equipment_key, equipment_reading
from custom.core import accounting, perception, settlement, snapshot
from custom.core.accounting import infer_emblem
from custom.core.actions import drag_action, hover_until, stage_once, stage_once_set
from custom.core.perception import (
    EMBLEM_TPL_DIR,
    TOOL_AREA,
    _emblem_templates,
    find_furnace,
    perceive,
    read_titles_with_retry,
)

# 本局状态（R2 起收拢为 MatchState；旧全局名经模块 __getattr__ 兼容外部读取）
state = MatchState()

# 开局刷尝试上限（尝试计数在 state.opening_attempts，跨重开保留，start() 时 reset_run 清零）
OPENING_CAP = 8

_STATE_ATTRS = {
    "WORN": "worn",
    "OWNED_EMBLEMS": "owned_emblems",
    "OWNED_UNKNOWN": "owned_unknown",
    "OPENING_ATTEMPTS": "opening_attempts",
    "CURRENT_TARGET": "current_target",
    "LAST_SNAPSHOT": "last_snapshot",
    "LAST_PANEL": "last_panel",
    "LAST_PANEL_COUNTS": "last_panel_counts",
    "LAST_SCAN": "last_scan",
    "REROLLS_DONE": "rerolls_done",
}


def __getattr__(name):
    field_name = _STATE_ATTRS.get(name)
    if field_name is not None:
        return getattr(state, field_name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def set_target(bond):
    state.current_target = bond


def bump_opening_attempts():
    state.opening_attempts += 1


def reset_run():
    """§111：run 档总重置（match 全清+opening_attempts 清零）。"""
    # §319 单例门先于一切重置：重复 loop 在此整进程退出，
    # 不许先清共享状态文件再被发现是第二代。
    from custom.core.single_instance import acquire as _acquire_single

    _acquire_single()
    try:
        from custom.core.reset import reset_all
        reset_all(scope="run", reason="reset_run")
    except Exception as exc:
        _hook_pause_raise("reset_run_error", exc)
    try:
        from custom.core import pause as _pause

        _pause.ensure_listener()
    except Exception:
        pass


def reset_match(game=None):
    """§111：跨局全面重置唯一入口 core.reset.reset_all。
    opening.begin 传 game；run 初始化无 game 时清模块级。
    重置失败=旧状态残留决策，pause+raise 不静默续跑。"""
    try:
        from custom.core.reset import reset_all
        reset_all(game, scope="match", reason="reset_match")
    except Exception as exc:
        _hook_pause_raise("reset_match_error", exc, game=game)


def parse_panel(frame):
    return perception.parse_panel(frame, state)


def scan_emblems(frame):
    return perception.scan_emblems(frame, state)


def record_wear(unit_name, emblem_bond):
    accounting.record_wear(state, unit_name, emblem_bond)


def note_emblem_acquired(bond, source, stage):
    accounting.note_emblem_acquired(state, bond, source, stage)


MATCH_STATE = Path("custom/data/match_state.json")


def _restore_match_state(board):
    state.restore(MATCH_STATE, board.stage)


def snapshot_board(board):
    """缓存当前上场状态；小队生命值下降（战斗失败）时把战前快照落盘。

    步骤 4b：不再全吞异常——失败抛给 _prepare 的机器包装记 hook_fail 进 RECOVERY。
    """
    _restore_match_state(board)
    snap = snapshot.board_snapshot(board, state)
    prev = state.last_snapshot
    if (prev and prev.get("hp") is not None and snap.get("hp") is not None
            and snap["hp"] < prev["hp"] and snap["stage"] != prev["stage"]):
        snapshot.dump_failure("battle-loss", {**prev, "hp_after": snap["hp"]})
    # §327 胜率/连胜统计：stage 推进转场按 hp delta 分类落盘
    # battle_results.jsonl 并 log 汇总（委托判定数据源）。
    if prev and prev.get("stage") != snap.get("stage"):
        from custom.core import battle_stats as _bs
        _row, _summary = _bs.record_transition(prev, snap)
        if _row is not None:
            from custom.core import coin_actions as _ca
            _ca._log("battle_result", True, **_row,
                     recent_perfect_rate=_summary["perfect_rate"],
                     recent_n=_summary["recent_n"],
                     streak=_summary["streak"])
    state.last_snapshot = snap
    if prev is None or prev.get("stage") != snap.get("stage"):
        append_jsonl(BENCH_LOG, {"stage": snap.get("stage"), "bench": snap.get("bench"),
                                 "field": [u["name"] for u in snap.get("field", [])],
                                 "gold": snap.get("gold")})
    guard_final(board)
    snapshot.write_debug_state(board, snap, state)
    state.save(MATCH_STATE, snap.get("stage"))


def probe_unknown_items(game, frame, board, unknown):
    """点开未识别物品读名称：是星徽则裁模板并记账，其余只记日志。

    每节点至多探 2 件，同一点位只探一次。点击后 esc 关详情。
    """
    try:
        if not unknown or stage_once(state, "probe_stage", board.stage):
            return frame
        import cv2

        from module.automation import auto

        for point in unknown[:2]:
            if point in state.probed_points:
                continue
            state.probed_points.add(point)
            try:
                append_jsonl(PROBE_LOG, {"ts": time.strftime("%H:%M:%S"), "stage": board.stage,
                                         "point": point, "event": "tap"})
                frame = game.frame or frame
                _sensed = {}
                _intent_call(
                    game, frame, "probe_unknown_items", "tap_item",
                    lambda: game._tap(frame, point),
                    pages={"备战"}, stage=board.stage,
                    sense=lambda _r: game._wait(
                        lambda f: f is not frame, 3) or frame,
                    sensed=_sensed,
                    detail={"stage": board.stage,
                            "point": list(point)})
                new_frame = _sensed["frame"]
                texts = [t.text for t in new_frame.texts()]
                emblem_name = next((t for t in texts if t.endswith("星徽")), None)
                append_jsonl(PROBE_LOG, {"ts": time.strftime("%H:%M:%S"), "stage": board.stage,
                                         "point": point, "emblem": emblem_name,
                                         "texts": texts[:20]})
                if emblem_name:
                    # §478 星徽生长门：OCR 以「星徽」结尾不等于
                    # 羁绊名（用于合成阵营垃圾模板实锤），bond
                    # 须已知羁绊；裁图洗白不存；已有模板与新
                    # 样本相关 >=0.85 不覆写（首版为准，suspect
                    # 摘池件不在池内、点读新图正好换掉坏图）；
                    # 落盘同轮写登记。
                    from custom.core.recognition_registry import (
                        is_washed_array, known_bonds, update_entry)
                    bond = emblem_name[:-2]
                    x, y = point
                    mark = frame.crop((x - 24, y - 24, x + 24, y + 24))[:, :, ::-1]
                    _existing = _emblem_templates().get(bond)
                    _sim = None
                    if _existing is not None:
                        _sim = float(cv2.matchTemplate(
                            mark, _existing,
                            cv2.TM_CCOEFF_NORMED).max())
                    if bond not in known_bonds():
                        append_jsonl(PROBE_LOG, {
                            "ts": time.strftime("%H:%M:%S"),
                            "stage": board.stage, "point": point,
                            "event": "emblem_grow_rejected",
                            "bond": bond, "reason": "unknown_bond"})
                    elif is_washed_array(mark):
                        append_jsonl(PROBE_LOG, {
                            "ts": time.strftime("%H:%M:%S"),
                            "stage": board.stage, "point": point,
                            "event": "emblem_grow_rejected",
                            "bond": bond, "reason": "washed"})
                    elif _sim is not None and _sim >= 0.85:
                        append_jsonl(PROBE_LOG, {
                            "ts": time.strftime("%H:%M:%S"),
                            "stage": board.stage, "point": point,
                            "event": "emblem_grow_keep_existing",
                            "bond": bond, "sim": round(_sim, 3)})
                    else:
                        EMBLEM_TPL_DIR.mkdir(parents=True, exist_ok=True)
                        ok, buf = cv2.imencode(".png", mark)
                        if ok:
                            (EMBLEM_TPL_DIR / f"{bond}.png").write_bytes(buf.tobytes())
                            _emblem_templates()[bond] = mark
                            if not update_entry(
                                    bond, "emblem",
                                    f"assets/emblems/{bond}.png",
                                    "live_point_read",
                                    "详情OCR星徽名点读生长"):
                                append_jsonl(PROBE_LOG, {
                                    "ts": time.strftime("%H:%M:%S"),
                                    "stage": board.stage,
                                    "point": point,
                                    "event": "registry_update_failed",
                                    "bond": bond})
                _sensed = {}
                _intent_call(
                    game, new_frame, "probe_unknown_items",
                    "esc_close_detail",
                    lambda: auto.press_key("esc"),
                    stage=board.stage,
                    sense=lambda _r: game._wait(
                        lambda f: f.page is not None, 2) or new_frame,
                    sensed=_sensed,
                    detail={"stage": board.stage,
                            "point": list(point)})
                frame = _sensed["frame"]
            except Exception as e:
                append_jsonl(PROBE_LOG, {"ts": time.strftime("%H:%M:%S"), "stage": board.stage,
                                         "point": point, "error": repr(e)})
                from custom.core import coin_actions as _ca
                _hook_pause_raise("probe_unknown_error", e,
                                     game=game, stage=board.stage,
                                     point=list(point))
        return frame
    except Exception as exc:
        from custom.core import coin_actions as _ca
        if getattr(exc, "_m7a_paused", False):
            raise
        _hook_pause_raise("probe_unknown_error", exc, game=game,
                             stage=getattr(board, "stage", None))


def view_selected_investments(game, frame, board):
    """主动点击查看已选投资环境/策略并 OCR 记录（每位面一次）。

    入口在阶段条下方、人口数上方、屏幕正中间的图标排（用户 2026-11-21
    指认）：第一个是环境图标，后面六边形是已选策略。商店打开时会被挡，
    等商店收起（无「刷新」按钮）再点；点开读文字后 esc 关闭。

    步骤 4b：不再全吞异常——失败抛给 _prepare 的机器包装记 hook_fail 进 RECOVERY。
    """
    from custom.core.mode import elation_base_mode
    from tasks.weekly.currency_wars_ui import Page

    if elation_base_mode():
        return frame  # elation 基座环境一局不变不查；phantom
        # 悬停面板致 unknown_page 循环（2026-12-20 1-2 实锤）
    if frame.page != Page.BOARD or board.stage not in ("1-2", "2-1", "3-1", "3-7"):
        return frame
    if stage_once_set(state.view_stages_done, board.stage, mark=False):
        return frame
    if frame.has("刷新"):
        return frame  # 商店开着，入口被挡，下一轮再试
    stage_once_set(state.view_stages_done, board.stage)
    entry = {"stage": board.stage, "panels": []}
    # 悬停弹出：环境+策略全部同时显示（微拖原语见 core.actions.hover_until）。
    from module.automation import auto

    panel, wait_s = hover_until(
        game, (0.495, 0.125), (0.502, 0.125), 2.0,
        lambda f: f.page == Page.BOARD and f.has("投资环境"))
    entry["attempts"] = wait_s
    if panel is not None:
        entry["panels"].append([t.text for t in panel.texts()][:60])
        frame = panel
    _sense_box = {}

    def _sense_back(_result):
        _sense_box["back"] = game._wait(
            lambda f: f.page == Page.BOARD, 2)
        return _sense_box["back"] or frame

    _intent_call(
        game, frame, "view_selected_investments", "move_away",
        lambda: game._dispatch_input(
            auto.move_mouse, (60 / 1920, 60 / 1080)),
        pages={"备战"}, stage=board.stage,
        precondition=lambda s: board.stage in (
            "1-2", "2-1", "3-1", "3-7"),
        sense=_sense_back, target_pages={"备战"},
        detail={"stage": board.stage})
    back = _sense_box.get("back")
    if back is not None:
        frame = back
    append_jsonl(INVESTMENT_VIEW_LOG, entry)
    return frame


def swap_sustain_gear(game, frame, board):
    """T3：风堇在备战席、场上是其他生存且带装备时，用扳手拆其装备回物品栏。

    半抄原生 _disassemble_for_upgrade 的拖拽动作（工具拖到角色卡上），
    目标改为跨名生存换位；拆完后部署会把风堇换上场、装备由原生配装再分配。
    每节点至多一次。

    步骤 4b：不再全吞异常——失败抛给 _prepare 的机器包装记 hook_fail 进 RECOVERY。
    """
    from custom.core.mode import elation_base_mode
    from tasks.weekly.currency_wars_ui import Page

    if elation_base_mode():
        return frame  # elation 基座：原生配装已关，拆装换位无意义
    if frame.page != Page.BOARD or stage_once(state, "sustain_swap_stage", board.stage, mark=False):
        return frame
    bench_names = [s.unit.name for s in board.slots if s.zone == "bench" and s.unit]
    if "风堇" not in bench_names:
        return frame
    from custom.core.move_rules import is_action_exempt
    source = next((s for s in board.field if s.unit
                   and not is_action_exempt(s.unit.name)  # §116 伙伴全豁免
                   and (s.unit.name in board.sustain or s.unit.name in board.healers)
                   and s.unit.name != "风堇" and s.unit.equipment > 0), None)
    if source is None:
        return frame
    tool_origin = frame.disassembly_tool()
    if tool_origin is None:
        return frame
    stage_once(state, "sustain_swap_stage", board.stage)
    source_face = frame.slot_mark(source.point)
    sent = {}

    def positions(f):
        tool = f.disassembly_tool()
        if (tool is not None and max(abs(a - b) for a, b in zip(tool, tool_origin)) <= 5
                and f.slot_occupied(source.point)
                and f.slot_portrait_matches(source.point, source_face)
                and (equipment_reading(f.card_equipment(source), source)) > 0):
            return tool, source.point
        return None

    # §179 不包裹：send 回调在 drag_action 意图内执行，
    # 再包 _drag 必互斥；drag_action 本体在他文件迁移。
    def disassemble(f, tool, recipient, *, mark_sent):
        sent["frame"] = f
        return game._drag(f, tool, recipient, mark_sent=mark_sent)

    def transferred(f):
        return (f.page == Page.BOARD and f.stage == board.stage
                and f.slot_portrait_matches(source.point, source_face)
                and f.card_equipment(source) == 0)

    updated = drag_action(game, frame, positions, transferred,
                          "未确认拆下旧生存位装备", seconds=8, attempts=2,
                          send=disassemble, retry_after=4, track_control=False)
    return updated


def wear_target_emblems(game, frame, board):
    """把背包里的目标星徽拖到上场非成员身上（每节点至多一枚）。

    星徽必须给非成员戴才计数；佩戴者须上场；单角色上限 3 枚。

    步骤 4b：不再全吞异常——失败抛给 _prepare 的机器包装记 hook_fail 进 RECOVERY。
    """
    from custom.core.mode import elation_mode, phantom_mode
    from tasks.weekly.currency_wars_ui import Page

    if elation_mode() or phantom_mode():
        # §349 每轮备战帧刷新星徽需要上下文缓存，供黑市
        # 条件购买（星徽秘典）判定；判定本身走纯函数。
        emblem_needed_context(game, frame, board)
        return _wear_demand_emblems(game, frame, board)
    if frame.page != Page.BOARD:
        return frame
    if stage_once(state, "wear_stage", board.stage, mark=False):
        return frame
    parse_panel(frame)
    identified0, unknown0 = scan_emblems(frame)
    if not identified0 and not unknown0:
        return frame
    if unknown0:
        frame = probe_unknown_items(game, frame, board, unknown0)
    stage_once(state, "wear_stage", board.stage)
    from custom.strategies import bond_farm

    target = bond_farm.pick_target(board, state)
    if not target:
        return frame
    bond = target["bond"]
    if state.current_target != bond:
        set_target(bond)
        try:
            game.lineup = bond_farm.build_lineup(state)
        except Exception as exc:
            from custom.core import coin_actions as _ca
            _hook_pause_raise("wear_build_lineup_error", exc,
                                 game=game, stage=board.stage,
                                 bond=bond)
    members = set(bond_farm._target_members(target))
    field = [s for s in board.field if s.unit]
    field_members = sum(1 for s in field if s.unit.name in members)
    from custom.core.accounting import worn_count as _wc441
    worn_target = _wc441(state, bond)
    if field_members + worn_target >= target["need"]:
        return frame
    identified, _ = scan_emblems(frame)
    emblem_pts = [p for p, b in identified.items() if b == bond]
    if not emblem_pts:
        return frame
    from custom.core.move_rules import is_action_exempt
    cand = [s for s in field
            if not is_action_exempt(s.unit.name)  # §116 伙伴不戴星徽
            and s.unit.name not in members and (equipment_key(s.unit)) < 3]
    if not cand:
        return frame
    slot = cand[0]
    before_items = frame.inventory_items() + frame.spare_inventory_items()

    def available(f):
        ident, _u = scan_emblems(f)
        pts = [p for p, b in ident.items() if b == bond]
        if not pts:
            return None
        return (pts[0], slot.point)

    def changed(f):
        return (f.inventory_items() + f.spare_inventory_items()) != before_items

    new_frame = drag_action(game, frame, available, changed,
                            "目标星徽佩戴未确认", seconds=8, attempts=1)
    record_wear(slot.unit.name, bond)
    return new_frame


def _takeover_env_check(game, frame, board):
    """接管局开局环境复核（用户 2026-11-22 定）：接管且 stage=1-1 时悬停读（§312 除 1-1 外不弃）
    已选投资环境，非命中集（长线利好/千星邀请/千星概念股）则置放弃标志，
    走既有两轮确认重开。读不到已知环境名不放弃、下一轮重试；1-2 起不查不弃。

    §69（2026-12-12）：环境已从 choice 记下（machine_env 非空）则跳过——
    正常 miss 局环境已知、弃局由 checkpoint 3 决定，不悬停；只兜真接管局
    （进程重启接管、choice 未见、机器 env 为 None）。悬停谓词不要求 BOARD
    （面板盖棋盘使分类器翻 UNKNOWN，要求 BOARD 等于要求面板不开）。
    展开必及时主动关闭：无论成功、panel_none 还是异常，都移开鼠标并等
    面板文字消失，绝不把光标停在徽章排上（2026-12-12 01:47 面板常开
    卡死 run 的根因：panel_none 直接 return、光标停徽章、面板常开）。
    """
    try:
        from tasks.weekly.currency_wars_ui import Page

        def _skip(reason):
            # 跳过原因补 log（2026-11-22 用户要求）：复核从未触发，
            # 至少要能从 log 看出卡在哪道门。每 (stage, reason) 记一次。
            seen = getattr(state, "_takeover_skip_seen", None)
            if seen is None:
                seen = state._takeover_skip_seen = set()
            key = (board.stage, reason)
            if key in seen:
                return
            seen.add(key)
            from custom.core import coin_actions as _ca
            _ca._log("takeover_env_skip", False, stage=board.stage,
                     reason=reason)

        # §171：env 已知错局先重导双旗，already_checked/env_known
        # 跳过口径不挡判定生效（16:30 重启错局被放行实锤）。
        try:
            from custom.core.abandon_status import rederive_abandon
            if rederive_abandon(game, board.stage):
                return frame
        except Exception:
            pass
        # §171 同 board 去重：prepare 前置调用与 elation_cycle_step
        # 原调用同轮同一 board 只复核一次，不双悬停。
        if getattr(state, "_takeover171_board", None) is board:
            return frame
        state._takeover171_board = board
        if state.takeover_env_checked or state.current_target is not None:
            if board.stage == "1-1":
                _skip("already_checked" if state.takeover_env_checked
                      else "target_set")
            return frame
        # §69 收紧：环境已从 choice 记下则不悬停。机器 env 跨局不清除，
        # 但正常流 choice 在 1-1 prepare 前已记本局环境；记漏时失败方向
        # 是跳过悬停（安全侧），checkpoint 3 仍负责弃局。
        from custom.core.choice_machine import machine_env
        if machine_env(game) is not None:
            if board.stage == "1-1":
                _skip("env_known")
            return frame
        # §524 stage 门先于 attempts 门：离开 1-1 即关闭本局复核
        # （注释「1-2 起不查」与代码一致），attempts 清零不跨关
        # 累计；stage 未知不查不累计。
        if board.stage != "1-1":
            if board.stage is not None:
                if not state.takeover_env_checked:
                    _skip("stage_past_opening")
                state.takeover_env_checked = True
                state.takeover_env_attempts = 0
            return frame
        if getattr(state, "takeover_env_attempts", 0) >= 3:
            # §101/§524：1-1 有界重试达限。主线 pause+清零恢复后
            # 照常复核；低监督标记本局已查不再重复复核/暂停。
            _fail = getattr(state, "_takeover_last_fail", None)
            from custom.core import low_supervision as _ls524
            if _ls524.enabled():
                state.takeover_env_checked = True
                state.takeover_env_attempts = 0
                from custom.core import coin_actions as _ca524
                _ca524._log("takeover_env_exhausted_low_supervision",
                            False, stage=board.stage,
                            last_fail=_fail)
                return frame
            _skip("attempts_exhausted_pause")
            state.takeover_env_attempts = 0
            from custom.core.pause import inspect_pause
            inspect_pause("takeover_env_exhausted", game=game,
                           stage=board.stage, last_fail=_fail)
            return frame
        if frame.page != Page.BOARD:
            state._takeover_last_fail = "page_not_board"
            return frame
        if frame.has("刷新"):
            state._takeover_last_fail = "shop_open"
            _skip("shop_open")
            return frame  # 商店开着挡入口，下一轮再试
        state.takeover_env_attempts = getattr(state, "takeover_env_attempts", 0) + 1
        from module.automation import auto

        from custom.core import coin_actions
        from custom.core.data import pending_invites
        from custom.core.perception import _known_env_titles

        panel = None
        texts = []
        try:
            panel, _wait_s = hover_until(
                game, (0.495, 0.125), (0.502, 0.125), 2.0,
                lambda f: f.has("投资环境"))
            if panel is not None:
                texts = [t.text for t in panel.texts()]
        finally:
            # §69 展开必及时主动关闭：移开鼠标 + 左键点击才消失（用户
            # 2026-12-12 实测：只移开不够，须点一下）。沿用 2026-11-24
            # 关详情实锤组合：pyautogui 慢移安全位 (500,550)（空棋盘、
            # 面板外）+ 等 0.5s + click，再等面板文字消失（不看 BOARD
            # 闪烁帧）。关不掉记 log，不静默；绝不停光标在徽章排。
            # 停止请求期间不发键鼠（§59 同款守卫）。
            try:
                _stop = False
                try:
                    from utils.pause import pause_ctl as _pause_ctl
                    _stop = bool(_pause_ctl.stop_requested)
                except Exception:
                    pass
                if not _stop:
                    try:
                        import pyautogui
                        pyautogui.moveTo(500, 550, duration=0.8)
                        time.sleep(0.5)
                        pyautogui.click()
                    except Exception:
                        game._dispatch_input(auto.move_mouse,
                                             (500 / 1920, 550 / 1080))
                        time.sleep(0.5)
                        game._dispatch_input(
                            auto.click_element_with_pos,
                            ((500, 550), (500, 550)))
                back = game._wait(lambda f: not f.has("投资环境"), 2)
                if back is not None:
                    frame = back
                else:
                    coin_actions._log("takeover_env_close_fail", False,
                                      stage=board.stage)
            except Exception:
                pass
        if panel is None:
            state._takeover_last_fail = "panel_none"
            _skip("panel_none")
            return frame
        found = [t for t in texts if t in _known_env_titles()]
        if not found:
            state._takeover_last_fail = "no_known_title"
            from custom.core import coin_actions as _ca524b
            _ca524b._log("takeover_env_no_known_title", False,
                         stage=board.stage, texts=texts[:8])
            return frame  # 没读到已知环境名，不放弃，下一轮重试
        state.takeover_env_checked = True
        hit = any(t in pending_invites() for t in found)
        coin_actions._log("takeover_env", hit, stage=board.stage, found=found[:4])
        if not hit:
            # §171：悬停读到非命中环境即确知错局，双旗同置，
            # prepare 步后 _maybe_abandon 一轮即弃，不等两轮确认。
            game._custom_abandon_opening = True
            game._custom_abandon_confirmed = True
        return frame
    except Exception as exc:
        from custom.core import coin_actions as _ca
        if getattr(exc, "_m7a_paused", False):
            raise
        _hook_pause_raise("takeover_env_error", exc, game=game,
                             stage=getattr(board, "stage", None))


def _encounter_gate(game, frame):
    """接管落在遭遇节点备战页（右上角有「返回遭遇选择」）时先点回去。

    未选遭遇时部署/商店/合成确认都不生效，_prepare 会逐项重试耗尽
    （2026-11-22 实跑）。点回遭遇选择页后由上游自己的遭遇逻辑选卡。

    步骤 4b：不再全吞异常——失败抛给 _prepare 的机器包装记 hook_fail 进 RECOVERY。
    """
    from tasks.weekly.currency_wars_ui import Page

    if frame.page != Page.BOARD:
        return frame
    label = frame.find("返回遭遇选择")
    if label is None:
        return frame

    return _intent_call(
        game, frame, "encounter_gate", "return_to_choice",
        lambda: game._action(
            frame, lambda f: (label.point,),
            lambda f, point, *, mark_sent: game._tap(
                f, point, mark_sent=mark_sent),
            lambda f: not f.has("返回遭遇选择"),
            "返回遭遇选择", seconds=6, attempts=2),
        pages={"备战"},
        stage=getattr(frame, "stage", None),
        precondition=lambda s: frame.find("返回遭遇选择") is not None,
        detail={"stage": getattr(frame, "stage", None)})


def _strategy_gate(game, frame, board):
    """备战页有待选投资策略时先点回策略页（§446 恢复）。

    策略未选时商店/出战都不生效，_prepare 会逐项重试耗尽
    （2026-11-23 实跑；2026-12-21 18:26 手动关投资页回备战，
    右上按钮实文「返回投资策略选择」，旧门只找「选择投资策略」
    精确标签没命中，商店打不开连败暂停）。按钮在场即待选
    事实本身：不做 stage-once（手动再关再点回，选完按钮自
    消失），两种实文都认。点回后由 choice 机 investment
    handler 识别三卡继续选（§445 刷新迭代+decide）。

    步骤 4b：不再全吞异常——失败抛给 _prepare 的机器包装记 hook_fail 进 RECOVERY。
    """
    from tasks.weekly.currency_wars_ui import Page

    if frame.page != Page.BOARD:
        return frame
    label = None
    label_text = None
    for _text in ("返回投资策略选择", "返回投资", "选择投资策略"):
        label = frame.find(_text) or frame.find(_text, contains=True)
        if label is not None:
            label_text = _text
            break
    if label is None:
        return frame
    state._strategy_gate_stage = board.stage
    from custom.core.coin_actions import _log as _ca_log
    _ca_log("strategy_gate_return", True, stage=board.stage,
            label=label_text, point=list(label.point))

    return _intent_call(
        game, frame, "strategy_gate", "choose_strategy",
        lambda: game._action(
            frame, lambda f: (label.point,),
            lambda f, point, *, mark_sent: game._tap(
                f, point, mark_sent=mark_sent),
            lambda f: f.page != Page.BOARD
            or f.find(label_text) is None,
            label_text, seconds=6, attempts=2),
        pages={"备战"}, stage=board.stage,
        precondition=lambda s: frame.find(label_text) is not None,
        detail={"stage": board.stage, "label": label_text})


GOLD_LOG = Path("custom/data/gold_log.jsonl")


def _gold_track(board):
    """细粒度金币追踪（2026-11-23 用户要求）：board.gold 是上游每帧从
    UI 直读的金币数（不依赖过程记账、无需额外截屏键鼠）；每轮与上次
    读数比对，变化即落 gold_log（delta 正=获取、负=消费，带 stage 与
    phase 上下文）。新局首读只记基线不记 delta。"""
    try:
        gold = board.gold
        if gold is None:
            return
        last = getattr(state, "_gold_last", None)
        state._gold_last = gold
        if last is None or gold == last:
            return
        append_jsonl(GOLD_LOG, {
            "ts": time.strftime("%H:%M:%S"),
            "stage": board.stage,
            "phase": getattr(state, "spend_phase", None),
            "gold": gold,
            "delta": gold - last,
            "kind": "income" if gold > last else "spend",
        })
    except Exception:
        pass


def _page_name(frame):
    try:
        page = frame.page
        return getattr(page, "value", None) or str(page)
    except Exception:
        return None


def _machine_snapshot(board, frame, phase):
    """步骤 0 基线观测快照（只读）：本轮 perceive 的状态机语言描述。

    field/bench/used/capacity/gold 取自本轮 _prepare 入口的 board（即
    loop 本轮实际看到的棋盘）；verify 另以新帧 page 与 phase 为准，
    全量重新感知在步骤 1 的 perceive() 里做。
    """
    snap = {"page": _page_name(frame), "stage": None, "field": None,
            "used": None, "capacity": None, "bench": None,
            "gold": None, "level": None, "phase": phase}
    try:
        snap["stage"] = getattr(board, "stage", None)
        snap["gold"] = getattr(board, "gold", None)
        snap["level"] = getattr(board, "level", None)
        snap["used"] = getattr(board, "used", None)
        snap["capacity"] = getattr(board, "capacity", None)
        try:
            snap["field"] = [s.unit.name for s in board.field if s.unit]
        except Exception:
            pass
        try:
            snap["bench"] = [s.unit.name for s in board.slots
                             if s.zone == "bench" and s.unit]
        except Exception:
            pass
    except Exception:
        pass
    return snap


# 步骤 0：对局内页面值集合（currency_wars_ui.py Page 枚举的 value，非成员名；
# 注意 BOARD 的 value 是 "备战"，不要拿成员名 "BOARD" 去比——旧快照就是这么
# 把备战页全记成 UNKNOWN 的）。对局结算/首页/模式选择等局外页不在此列。
_IN_MATCH_PAGES = frozenset({
    "备战", "前台未部署提示", "备战席溢出",
    "商店", "限时商店", "开拓商店", "黑市商店",
    "角色详情", "奇遇伙伴详情", "装备推荐",
    "节点选择", "珠珠鱼宝库", "梦境交织共舞", "巡海游侠任命",
    "机心巧匠改装", "苍龙濯世", "奇兽花园", "骇入效果",
    "主角光环", "主角光环角色详情", "替换已有光环提示", "从师",
    "重选光环提示", "主角光环与奇遇详情", "幕后茶歇",
    "出战确认", "节点说明", "战斗", "节点结算",
})


def _log_machine_round(board, perceive, phase_before, frame_entry, frame_after, kind):
    """步骤 0：每轮记 perceive → state → transition → verify（只观测，不改行为）。

    kind: "elation"（基座 cycle 跑了）/ "inactive"（非基座模式）/
    "error"（本轮抛错）。verify 只看新帧 page 与 phase 是否如预期。
    """
    try:
        phase_after = getattr(state, "spend_phase", None)
        log_machine({
            "kind": kind,
            "perceive": perceive,
            "state": {
                "top": "PLAYING" if (perceive or {}).get("page") in _IN_MATCH_PAGES else "UNKNOWN",
                "prepare": "elation_cycle_step",
                "phase": phase_before,
            },
            "transition": {
                "step": None,
                "from": phase_before,
                "to": phase_after,
            },
            "verify": {
                "page_after": _page_name(frame_after),
                "phase_after": phase_after,
                "phase_changed": phase_after != phase_before,
                "frame_changed": frame_after is not frame_entry,
            },
        })
    except Exception:
        pass


def _unknown_gate_check(game, frame, board, *, where="hooks"):
    """§117 批1 决策入口统一三态门 + §124 settle 重读。

    stars/equipment/hp 未知一律
    不猜。§124 修法 1/4/5：stars 未知不再 2/4 秒盲等——park
    后星标 ROI 帧间差分判 settle（上限 8 秒，动画帧不交货），
    pending 目标格以期望星级为成功判据；非 stars 未知保留
    2/4 秒退避。每轮重读记 unknown_gate_reread（miss 前后/
    settle 样本/异常），异常不静默 break 提前耗尽。两轮仍
    未知 inspect_pause 截图+log unknown_gate（missing +
    stars_diag 连通块证据，修法 2），恢复后重检、仍未知再
    停（pause 无限制）；停不住 raise UnknownGateError。
    返回 (frame, board)。"""
    from custom.core.unknown_gate import (UnknownGateError,
                                          unknown_readings)
    from custom.core import stars_perception as _sp
    import re as _re
    import time as _time
    from custom.core import coin_actions as _ca

    def _slot_of(board_, miss_slot):
        m = _re.match(r"([a-z]+)(\d+)$", miss_slot or "")
        if not m:
            return None
        zone, index = m.group(1), int(m.group(2))
        return next((s for s in getattr(board_, "slots", ()) or ()
                     if s.zone == zone and s.index == index), None)

    def _overlay_skip(fr, board_):
        """§245/§255 选择浮层在场不跑棋盘星级门：标题
        确知即交回路由对应 handler（02:41 3-2 投资页、
        12:27 1-7 遭遇页误触发）。返 True=已 log 跳过。"""
        try:
            from custom.core.title_classify import \
                choice_overlay_kind, occluding_shop_kind
            _pg = getattr(fr, "page", None)
            _pg = getattr(_pg, "value", _pg)
            # §457 普通商店自开盖盘同 §407 延后：门在商店页
            # 重读棋盘必败暂停。交回路由先处理商店，关店后
            # 新鲜帧重扫，不跳过未知。
            if _pg == "商店" or getattr(fr, "shop_open", False):
                _ca._log("unknown_gate_defer_normal_shop",
                         True, where=where,
                         stage=getattr(board_, "stage", None),
                         native_page=_pg)
                return True
            _kind = (choice_overlay_kind(fr, _pg)
                     or occluding_shop_kind(fr, _pg))
            # §477 浮层 log 带标题证据（text/source/raw）：
            # 15:03:28 halo 误读只有 kind 无原文，无法区分
            # OCR 误读/frame.choice 陈旧/真浮层。
            _title477 = {}
            if _kind is not None:
                try:
                    from custom.core.title_classify import \
                        classify_title as _ct477
                    _t = _ct477(fr)
                    _title477 = {
                        "title_text": _t.get("title_text"),
                        "title_source": _t.get("source"),
                        "title_raw": _t.get("raw_texts")}
                except Exception:
                    _title477 = {}
        except Exception:
            return False
        if _kind is None:
            return False
        # §407 商店弹窗遮挡是延后不是跳过：交回路由先
        # 处理关店，调用方（prepare 门后守卫）返帧重路由，
        # 关店后新鲜无遮挡帧重跑门，未知槽位不跳过。
        _ca._log("unknown_gate_skip_encounter_overlay"
                 if _kind == "encounter" else
                 "unknown_gate_skip_investment_overlay"
                 if _kind.startswith("investment") else
                 "unknown_gate_defer_occluding_shop"
                 if _kind in ("rail_shop", "black_market") else
                 "unknown_gate_skip_choice_overlay",
                 True, where=where,
                 stage=getattr(board_, "stage", None),
                 title_kind=_kind, native_page=_pg,
                 **_title477)
        return True

    while True:
        if _overlay_skip(frame, board):
            return frame, board
        # §531 残名缓存写回（详情证据同 stage 同槽，不重开详情）
        try:
            from custom.core import residual_name as _rn531
            _rn531.apply_cached(board)
        except Exception:
            pass
        miss = unknown_readings(board, state)
        if not miss:
            return frame, board
        # §531 残名槽详情修复：开详情读全名写回（不后缀猜）；
        # 失败低监督闩锁该槽+卖出抑制硬推进，主线落原暂停门。
        if any(m.get("kind") == "name" for m in miss):
            try:
                from custom.core import residual_name as _rn531
                frame, _rep531, _fail531 = \
                    _rn531.repair_residual_names(game, frame, board)
                if _fail531:
                    from custom.core import low_supervision as _ls531
                    if _ls531.enabled():
                        for _f531 in _fail531:
                            _rn531.latch_slot(
                                getattr(board, "stage", None),
                                _f531["slot"], _f531["residual"])
                            _sup531 = getattr(
                                game,
                                "_low_supervision_sell_suppressed",
                                None)
                            if _sup531 is None:
                                _sup531 = set()
                                game._low_supervision_sell_suppressed = \
                                    _sup531
                            _zone531 = "".join(
                                c for c in _f531["slot"]
                                if not c.isdigit())
                            _idx531 = int("".join(
                                c for c in _f531["slot"]
                                if c.isdigit()) or 0)
                            _sup531.add((_f531["residual"],
                                         _zone531, _idx531))
                        _ca._log(
                            "residual_name_latched_low_supervision",
                            True, where=where,
                            stage=getattr(board, "stage", None),
                            failed=_fail531)
                miss = unknown_readings(board, state)
                if not miss:
                    return frame, board
            except Exception as _e531:
                if getattr(_e531, "_m7a_paused", False):
                    raise
                _ca._log("residual_name_repair_error", False,
                         where=where, error=repr(_e531)[:200])
        for round_no, wait_s in enumerate((2, 4), start=1):
            from custom.core import pointer as _pointer
            _pointer.park(game, getattr(board, "stage", None),
                          reason="unknown_gate_reread", missing=miss)
            miss_before = miss
            settle_log, round_error = [], None
            try:
                expects = _sp.pending_expect(game, miss)
                stars_miss = [m for m in miss
                              if m.get("kind") == "stars"]
                settle_frame = None
                for m in stars_miss:
                    slot = _slot_of(board, m.get("slot"))
                    if slot is None:
                        settle_log.append(
                            {"slot": m.get("slot"),
                             "error": "slot_not_found"})
                        continue
                    res = _sp.settle_read_stars(
                        game, slot,
                        expect=expects.get((slot.zone, slot.index)))
                    settle_log.append(
                        {"slot": m.get("slot"), "ok": res["ok"],
                         "stars": res["stars"],
                         "reason": res["reason"],
                         "samples": res["samples"]})
                    if res.get("frame") is not None:
                        settle_frame = res["frame"]
                if not stars_miss:
                    _time.sleep(wait_s)
                fresh = settle_frame
                if fresh is None:
                    fresh = game._wait(lambda f: True, 1)
                # §255 重读轮次中选择浮层新出现立即交回
                # 路由，不再读盘/耗完两轮重读后暂停。
                if fresh is not None and _overlay_skip(fresh, board):
                    return fresh, board
                frame2, board2 = game._read_board(
                    fresh if fresh is not None else frame)
                if board2 is not None:
                    frame, board = frame2, board2
                    if _overlay_skip(frame, board):
                        return frame, board
                    miss = unknown_readings(board, state)
                else:
                    round_error = round_error or "board_none"
            except Exception as exc:
                if getattr(exc, "_m7a_paused", False):
                    raise
                round_error = repr(exc)[:200]
            _ca._log("unknown_gate_reread", not miss, where=where,
                     stage=getattr(board, "stage", None),
                     round=round_no, wait_s=wait_s,
                     miss_before=miss_before, miss_after=miss,
                     settle=settle_log, error=round_error)
            if not miss:
                return frame, board
        # §531 低监督未知耗尽闩锁硬推进，不 inspect_pause 抛门
        # 无限重试（同因每 stage 每槽只闩一次，读数过滤）。
        try:
            from custom.core import low_supervision as _ls531
            if _ls531.enabled():
                from custom.core import residual_name as _rn531
                _rn531.latch_miss(getattr(board, "stage", None),
                                  miss)
                _ca._log("unknown_gate_latched_low_supervision",
                         True, where=where,
                         stage=getattr(board, "stage", None),
                         missing=miss)
                return frame, board
        except Exception:
            pass
        stars_diag = []
        for m in miss:
            if m.get("kind") == "stars":
                slot = _slot_of(board, m.get("slot"))
                if slot is not None:
                    try:
                        stars_diag.append(
                            _sp.card_stars_diag(frame, slot))
                    except Exception as exc:
                        stars_diag.append(
                            {"slot": m.get("slot"),
                             "error": repr(exc)[:200]})
        _ca._log("unknown_gate", False, where=where,
                 stage=getattr(board, "stage", None), missing=miss,
                 stars_diag=stars_diag)
        from custom.core.pause import inspect_pause
        paused = inspect_pause(
            "unknown_gate", game=game, where=where,
            stage=getattr(board, "stage", None), missing=miss,
            stars_diag=stars_diag)
        if not paused:
            raise UnknownGateError(
                "unknown_gate:%s:%s" % (where, miss))
        # 恢复后取新鲜帧重检（while 顶）；仍未知再 settle 再停。


def _stars_hp_check(game, frame, board):
    """§117 别名：旧名保留兼容调用/测试，语义已扩为统一门。"""
    return _unknown_gate_check(game, frame, board,
                               where="stars_hp_check")


def elation_cycle_step(game, frame, board):
    """elation 基座单步（L2 在 _prepare 钩子序列调用）。

    每轮先把原生配装开关对齐模式（基座模式关 _equip/_disassemble），
    再直调 qianxing_elation.cycle_step。非基座模式只对齐开关、
    不做动作（§520 coin dispatch 已删）。
    """
    # §319 单例门（幂等）：没走 reset_run 的接管路径也在此拦第二代，
    # 不进下面 try/except——重复进程必须整进程退出，不许被吞。
    from custom.core.single_instance import acquire as _acquire_single

    _acquire_single()
    # F11 暂停/恢复（2026-11-29）：热键监听懒启动（幂等）；刚恢复时先做
    # 彻底重读，再跑本轮 perceive（重读后的 phase 进 machine_log）。
    try:
        from custom.core import pause as _pause

        _pause.ensure_listener()
        if _pause.consume_just_resumed():
            _pause.resume_reread(game, frame, board, state)
    except Exception:
        pass
    # 步骤 1 感知层：本轮 perceive（统一入口，带时间戳的新 PerceivedState；
    # 失败即 UNKNOWN，不用旧状态）。旧的 _machine_snapshot 快照已由
    # perceive() 替代（函数保留，供步骤 0 复盘对照）。本段自带异常兜底，
    # 观测失败不影响主流程。
    try:
        _m_perceive = perceive(game, frame, board, state)
        _m_phase_before = _m_perceive["phase"]
    except Exception:
        # 感知层观测失败：UNKNOWN 态标注（perceive 内部已区分），
        # 决策仍以本轮 board 为准；PausedError 不吞。
        from custom.core import coin_actions as _ca0
        if isinstance(sys.exc_info()[1], _ca0.PausedError):
            raise
        _m_perceive, _m_phase_before = None, None
    _m_frame_entry = frame
    try:
        from custom.core.mode import elation_base_mode

        active = elation_base_mode()
        game._custom_equip_off = active
        _gold_track(board)
        frame = _encounter_gate(game, frame)
        frame = _strategy_gate(game, frame, board)
        if not active:
            _log_machine_round(board, _m_perceive, _m_phase_before,
                               _m_frame_entry, frame, "inactive")
            return frame
        frame, board = _unknown_gate_check(game, frame, board,
                                           where="elation_cycle_step")
        # §457 门 defer 商店页：本轮不跑策略，交回 prepare
        # 页门路由商店，关店后新鲜帧重跑。
        _pg457 = getattr(frame, "page", None)
        if getattr(_pg457, "value", _pg457) == "商店":
            return frame
        frame = _takeover_env_check(game, frame, board)
        try:
            from custom.strategies import qianxing_elation as _strategy
        except Exception as exc:
            from custom.core import coin_actions as _ca
            _hook_pause_raise("elation_dispatch_error", exc,
                                 game=game, stage=board.stage)
        out = _strategy.cycle_step(game, frame, board, state)
        _log_machine_round(board, _m_perceive, _m_phase_before,
                           _m_frame_entry, out, "elation")
        return out
    except Exception:
        try:
            _log_machine_round(board, _m_perceive, _m_phase_before,
                               _m_frame_entry, frame, "error")
        except Exception:
            pass
        # 步骤 4b：记 log 后重抛——L2 _prepare 的机器包装记 hook_fail 进 RECOVERY，
        # 不再静默回旧 frame（旧行为会让失败的钩子看起来像成功）。
        raise


def rank_target(game):
    """职阶拨档目标（敌人难度）：L2 _select_rank 在 current 档调用。

    目标由 custom.core.mode.rank_target() 给：strategy_mode.json 显式
    写 rank_target 时优先（0 = 不拨档）；缺失时按模式取命名档
    （core/rank.py：qianxing_elation -> A0-1，bond_farm -> A6-1）。
    """
    try:
        from custom.core.mode import rank_target as _rank_target

        return _rank_target()
    except Exception as exc:
        from custom.core import coin_actions as _ca
        _hook_pause_raise("rank_target_error", exc, game=game)


def guard_final(board):
    """终局节点前对账：决策在 bond_farm.guard_check，这里只落日志。
    决策异常 pause+raise（§101 第二块），不静默跳过对账。"""
    try:
        from custom.strategies import bond_farm

        entry = bond_farm.guard_check(board, state)
        if entry is not None:
            append_jsonl(GUARD_LOG, {"ts": time.time(), **entry})
    except Exception as exc:
        from custom.core import coin_actions as _ca
        if getattr(exc, "_m7a_paused", False):
            raise
        _hook_pause_raise("guard_final_error", exc,
                             stage=getattr(board, "stage", None))


def on_match_result(game):
    try:
        settlement.settle(game, state)
    except Exception as exc:
        try:
            import traceback

            with open("custom/data/hook_errors.log", "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + traceback.format_exc() + "\n")
        except Exception:
            pass
        from custom.core import coin_actions as _ca
        if getattr(exc, "_m7a_paused", False):
            raise
        _hook_pause_raise("on_match_result_error", exc, game=game)


# ---------- 投资环境整组免费刷新（custom） ----------

def custom_env_refresh(game, frame, titles_before):
    """投资环境整组免费刷新：点「剩余次数：1」左侧的圆形刷新按钮。

    m7a 自带的 _refresh_unusable_investments 按「刷新次数」文本识别，
    投资环境页显示的是「剩余次数」，故单独实现。按钮中心在标签中心左侧
    100px（实测：标签 (772,984)，按钮 (672,984)）。等标题可读后才点，
    已有邀请命中则不刷新；以「剩余次数」变 0 或标题变化确认生效。
    返回 (frame, 是否刷新成功)。
    """
    from tasks.weekly.currency_wars_ui import Page

    from custom.strategies import bond_farm

    invites = bond_farm.pending_invites()
    issued = False
    # §112b 前置核对：剩余次数已 0/非投资页/邀请命中时不试刷
    # （重启接管已刷过的环境页，available 永不命中→超时暂停
    # custom_env_refresh_error 实锤 2026-12-14 23:00）。
    try:
        if frame.page != Page.CHOICE:
            return frame, False
        _label0 = frame.find("剩余次数", contains=True)
        if _label0 is None or "1" not in _label0.text:
            return frame, False
        _titles0 = frame.investment_titles()
        if any(t in invites for t in _titles0 if t):
            return frame, False
    except Exception:
        return frame, False

    def available(f):
        if f.page != Page.CHOICE:
            return None
        titles = f.investment_titles()
        if not all(titles):
            return None
        if any(t in invites for t in titles):
            return None
        label = f.find("剩余次数", contains=True)
        if label is None or "1" not in label.text:
            return None
        return ((label.point[0] - 100, label.point[1]),)

    def mark():
        nonlocal issued
        issued = True

    def changed(f):
        if not issued or f.page != Page.CHOICE:
            return False
        current = f.investment_titles()
        if not all(current):
            return False
        label = f.find("剩余次数", contains=True)
        if label is not None and "0" in label.text:
            return True
        return all(titles_before) and tuple(current) != tuple(titles_before)

    try:
        new_frame = _intent_call(
            game, frame, "custom_env_refresh", "refresh",
            lambda: game._action(
                frame, available,
                lambda f, target, *, mark_sent: game._tap(
                    f, target, mark_sent=mark_sent,
                    before_click=mark),
                changed, "未确认投资环境免费刷新生效",
                seconds=10, attempts=1),
            pages={"节点选择"},
            stage=getattr(frame, "stage", None),
            precondition=lambda s: (
                frame.find("剩余次数", contains=True) is not None
                and "1" in frame.find(
                    "剩余次数", contains=True).text),
            target_pages={"节点选择"},
            detail={"stage": getattr(frame, "stage", None)})
        return new_frame, issued
    except Exception as exc:
        from custom.core import coin_actions as _ca
        if getattr(exc, "_m7a_paused", False):
            raise
        _hook_pause_raise("custom_env_refresh_error", exc,
                             game=game)



# ---------- §253 星徽三规则 elation 接线 ----------

def _demand_bond_data():
    import json as _json
    from pathlib import Path as _P
    try:
        bonds = _json.loads((_P(__file__).resolve().parent
                             / "data" / "bonds.json")
                            .read_text(encoding="utf-8"))["bonds"]
        return {n: (tuple(i.get("members") or ()),
                    tuple(i.get("thresholds") or ()))
                for n, i in bonds.items()}
    except Exception:
        return {}


def _phantom_need():
    """§455 phantom 幻月目标档位（配置单点，hooks 消费者共用）。"""
    from custom.core.mode import phantom_need
    return phantom_need()


def emblem_needed_context(game, frame, board):
    """§349 星徽秘典条件购买上下文：备战帧采集事实（场上
    成员/已佩戴/可佩戴候选/背包需求星徽），判定走
    emblem_demand.decide_emblem_needed 纯函数，结果缓存到
    game 供黑市 handler 用（黑市帧场上被面板遮挡读不全，
    不在黑市帧猜）。事实采集异常记 needed=None 不猜。"""
    from custom.core.emblem_demand import (decide_emblem_needed,
                                           demand_bonds)
    from custom.core.mode import elation_profile, phantom_mode
    from custom.core.move_rules import is_action_exempt
    from custom.core import coin_actions as _ca
    profile = "phantom_farm" if phantom_mode() else elation_profile()
    try:
        from tasks.weekly.currency_wars_ui import Page
        if frame.page != Page.BOARD:
            raise ValueError("emblem_context_not_board_page")
        identified, unknown_pts = scan_emblems(frame)
        data = _demand_bond_data()
        field = [s for s in board.field if s.unit]
        facts = {}
        for bond in demand_bonds(profile):
            members, thresholds = data.get(bond, ((), ()))
            member_set = set(members)
            worn = 0
            for value in state.worn.values():
                worn += (value.count(bond) if isinstance(value, list)
                         else 1 if value == bond else 0)
            candidates = []
            equip_unknown = False
            for slot in field:
                name = slot.unit.name
                if is_action_exempt(name) or name in member_set:
                    continue
                # §429 phantom 佩戴优先阿哈（买完经验腾位后），
                # 其余 profile 阿哈仍排除。
                if name == "星神★阿哈" and profile != "phantom_farm":
                    continue
                try:
                    equip = equipment_key(slot.unit)
                except Exception:
                    equip_unknown = True
                    continue
                if equip < 3:
                    candidates.append(name)
            if profile == "phantom_farm":
                candidates.sort(key=lambda n: n != "星神★阿哈")
            from custom.core.bond_targets import (
                double_bond_bonus as _dbb467)
            facts[bond] = {
                "field_members": sum(
                    1 for s in field if s.unit.name in member_set)
                + _dbb467(
                    getattr(state,
                            "halo_double_bond_recipient", None),
                    [s.unit.name for s in field], bond),
                "worn": worn,
                "thresholds": thresholds,
                "need": 4 if bond == "千星商会" else
                        _phantom_need() if profile == "phantom_farm" else None,
                "wearer_candidates": (None if equip_unknown
                                      and not candidates
                                      else candidates),
                "inventory_count": sum(
                    1 for b in identified.values() if b == bond),
            }
        needed, reason, detail = decide_emblem_needed(profile, facts)
        detail["inventory_emblems"] = sorted(identified.values())
        # §428 diamond 缺口事实同帧采集（黑市手枪条件/钻链）
        try:
            from custom.core.gaps import diamond_gap as _dg428
            _inv428 = [n for n, _k in (state.coin_inventory or []) if n]
            from custom.core.bond_targets import target_bond as _tb428
            _fact428 = facts.get(_tb428()) or {}
            from custom.core.emblem_demand import wear_gap as _wg428
            _gap428 = _wg428(_fact428.get("field_members") or 0,
                             _fact428.get("worn") or 0,
                             _fact428.get("thresholds"),
                             _fact428.get("need"))
            detail["diamond"] = _dg428(
                profile, _gap428, _inv428,
                find_furnace(frame) is not None,
                len(unknown_pts))["evidence"]
        except Exception as _e428:
            detail["diamond"] = {"error": repr(_e428)[:120]}
        detail["inventory_unknown_n"] = len(unknown_pts)
        # §354 投资条件优先事实（同备战帧采集，投资页被面板
        # 遮挡不在投资帧猜）：冶金炉需要=无炉+（有非需要星徽
        # 可刷+需求缺口未满足，或有蓝钻待升红钻 §437）；
        # 扳手需要=高难度+无扳手（低
        # 难度扳手无限使用永不算需要，高难度消耗品囤积口径，
        # 用户 2026-12-19 机制）。判定走 investment_db 纯函数，
        # 事实未知条件不成立按本档，不暂停。
        try:
            from custom.core.emblem_demand import is_needed, wear_gap
            from custom.core.investment_db import (
                decide_wrench_or_furnace_needed)
            from custom.core.mode import rank_target
            try:
                _high = rank_target() > 1
            except Exception:
                _high = None
            try:
                _tool = frame.disassembly_tool() is not None or any(
                    n in ("拆装扳手", "精密拆装扳手")
                    for n, _k in (state.coin_inventory or []))
            except Exception:
                _tool = None
            _strippable = []
            for _slot in list(board.slots):
                if not _slot.unit or is_action_exempt(_slot.unit.name):
                    continue
                try:
                    if _ca.strippable_equipment(frame, _slot) > 0:
                        _strippable.append(_slot.unit.name)
                except Exception:
                    pass
            _cond_facts = {
                "furnace": {
                    "present": find_furnace(frame) is not None,
                    "surplus_emblems": sorted(
                        b for b in identified.values()
                        if not is_needed(b, profile)),
                    "demand_gap": any(
                        wear_gap(f["field_members"], f["worn"],
                                 f.get("thresholds"),
                                 f.get("need")) > 0
                        for f in facts.values()),
                    # §437 有蓝钻无炉需炉升红钻；背包有未知件
                    # 且未见蓝钻时蓝钻数未知（None 不冒充 0）。
                    "blue_diamonds": (
                        sum(1 for n, _k in
                            (state.coin_inventory or [])
                            if n == "蓝钻") or
                        (None if unknown_pts else 0)),
                },
                "wrench": {
                    "high_difficulty": _high,
                    "tool_present": _tool,
                    "strippable_units": _strippable,
                },
            }
            _cond, _cond_reason, _cond_detail = \
                decide_wrench_or_furnace_needed(_cond_facts)
            game._investment_conditions = {
                "stage": getattr(board, "stage", None),
                "conditions": {
                    "wrench_or_furnace_needed": _cond is True},
                "reason": _cond_reason, "detail": _cond_detail}
            _ca._log("investment_condition_decide", _cond is not None,
                     stage=getattr(board, "stage", None),
                     needed=_cond, reason=_cond_reason,
                     detail=_cond_detail)
        except Exception as _cond_exc:
            game._investment_conditions = {
                "stage": getattr(board, "stage", None),
                "conditions": {}, "reason": "collect_error",
                "detail": {"error": repr(_cond_exc)[:160]}}
    except Exception as exc:
        needed, reason = None, "emblem_context_error"
        detail = {"profile": profile, "error": repr(exc)[:160]}
    context = {"stage": getattr(board, "stage", None),
               "needed": needed, "reason": reason, "detail": detail}
    if reason != "emblem_context_error":
        game._emblem_needed_context = context
        # §352 上下文+game status 落地固定文件，恢复验证同局用
        from custom.core.context_snapshot import write_snapshot
        if not write_snapshot(board, state, context):
            _ca._log("context_snapshot_write_failed", False,
                     stage=context["stage"])
    _ca._log("emblem_needed_decide", needed is not None,
             stage=context["stage"], needed=needed, reason=reason,
             detail=detail)
    return context


def _board_back_unnamed(board):
    """§442 棋盘完整性 tag：后台占用格无 unit 名即不完整
    （front_only 读盘只认前台，后台/备战 unit=None）。
    此类棋盘上「佩戴者不在 field」不能推出在备战席——
    1-9 猫后台佩戴被误判 bench 暂停实锤。备战席伙伴
    无名不计（佩戴者永非伙伴）。"""
    if board is None:
        return []
    return [s for s in board.slots
            if s.zone == "back" and s.occupied
            and not s.unit and not getattr(s, "blocked", False)]


# ---------- §450 星徽计划器接线（单一事实+纯计划+消费者） ----------

_ZONES_OF_CACHE = None


def _zones_of_map():
    """characters.json position -> 区位元组（计划器区位表，
    单点真相；商店新人区位也读它，不再 stub unit 猜）。"""
    global _ZONES_OF_CACHE
    if _ZONES_OF_CACHE is None:
        import json as _json
        from pathlib import Path as _P

        from custom.core.emblem_planner import POSITION_ZONES
        try:
            chars = _json.loads(
                (_P(__file__).resolve().parent / "data"
                 / "characters.json").read_text(
                     encoding="utf-8"))["characters"]
            _ZONES_OF_CACHE = {
                n: POSITION_ZONES[i["position"]]
                for n, i in chars.items()
                if i.get("position") in POSITION_ZONES}
        except Exception:
            _ZONES_OF_CACHE = {}
    return _ZONES_OF_CACHE


def _emblem_facts(game, frame, board, offers=()):
    """单一物品事实采集：scan 模板 + inventory 点读合并成
    一份 ItemFact 列表（merge_inventory），board 摘要/区位/
    worn/offers 一并打包给纯计划器。每轮 prepare 重采，
    不跨轮保存 intended。返 (frame, facts_by_bond)。"""
    from custom.core import coin_actions as _ca
    from custom.core.emblem_demand import demand_bonds
    from custom.core.emblem_planner import merge_inventory
    from custom.core.mode import elation_profile, phantom_mode
    from custom.core.move_rules import (is_action_exempt,
                                       is_emblem_wear_excluded)
    parse_panel(frame)
    identified, unknown_pts = scan_emblems(frame)
    if unknown_pts:
        frame = probe_unknown_items(game, frame, board, unknown_pts)
        identified, unknown_pts = scan_emblems(frame)
    inv = _ca.inventory_kinds(frame, state=state)
    items = merge_inventory(identified, inv,
                            scan_unknown=unknown_pts)
    profile = "phantom_farm" if phantom_mode() else elation_profile()
    data = _demand_bond_data()

    def _unit(slot):
        name = slot.unit.name
        return {"name": name, "zone": slot.zone,
                "equipment": equipment_key(slot.unit),
                "exempt": is_action_exempt(name),
                "wear_exempt": is_emblem_wear_excluded(name),
                "protected": bool(
                    is_action_exempt(name)
                    or getattr(slot.unit, "has_halo", False))}

    field = [_unit(s) for s in board.field if s.unit]
    bench = [_unit(s) for s in board.slots
             if s.zone == "bench" and s.unit and not s.blocked]
    owned = {u["name"] for u in field + bench}
    offer_facts = [{"name": o.name,
                    "cost": getattr(o, "cost", None),
                    "owned": o.name in owned}
                   for o in offers or () if getattr(o, "name", None)]
    facts_by_bond = {}
    for bond in dict.fromkeys(demand_bonds(profile)):
        members, thresholds = data.get(bond, ((), ()))
        facts_by_bond[bond] = {
            "profile": profile, "bond": bond,
            "members": members, "thresholds": thresholds,
            "need": 4 if bond == "千星商会" else
                    _phantom_need() if profile == "phantom_farm" else None,
            "field": field, "bench": bench,
            "capacity": board.capacity,
            "cells": [s.zone for s in board.slots
                      if s.zone in ("front", "back")
                      and not s.blocked],
            "gold": board.gold, "level": board.level,
            "exp_price": getattr(frame, "experience_cost", None),
            "bench_empty": len(board.empty_bench or ()),
            "items": items,
            "furnace": find_furnace(frame) is not None,
            "worn": {n: list(bs or ())
                     for n, bs in state.worn.items()},
            "offers": offer_facts,
            "zones_of": _zones_of_map(),
            "elation": set(data.get("欢愉", ((), ()))[0]),
        }
    return frame, facts_by_bond


def current_emblem_plan(game, frame, board, offers=()):
    """本轮计划：主羁绊优先，主计划 satisfied/none 时看
    交叉羁绊。计划快照存 state.emblem_plan（每轮覆盖，
    部署保留/卖出豁免/买经验消费者读它），事实快照存
    state.emblem_facts 供商店面带 offers 重算。"""
    from custom.core import coin_actions as _ca
    from custom.core.emblem_planner import plan_emblem
    frame, facts_by_bond = _emblem_facts(game, frame, board,
                                         offers=offers)
    plan = None
    for bond, facts in facts_by_bond.items():
        candidate = plan_emblem(facts)
        if plan is None or (plan.kind in ("satisfied", "none",
                                          "deferred")
                            and candidate.kind
                            not in ("satisfied", "none",
                                    "deferred")):
            plan = candidate
    state.emblem_plan = plan.to_dict() if plan else None
    state.emblem_facts = facts_by_bond
    state.emblem_facts_stage = board.stage
    if plan is not None:
        sig = (board.stage, plan.kind, plan.bond, plan.wearer,
               plan.offer_name, plan.reason, plan.gap,
               plan.needed_in_bag)
        if getattr(state, "_emblem_plan_sig", None) != sig:
            state._emblem_plan_sig = sig
            _ca._log("emblem_plan", plan.kind != "blocked",
                     stage=board.stage, **plan.to_dict())
    return frame, plan


def emblem_plan_for_offers(board, offers):
    """商店消费者：用本轮事实快照 + 当前 offers 重算计划。
    快照 stage 不符/缺失返 None（不拿旧事实买新人）。"""
    from custom.core.emblem_planner import plan_emblem
    facts_by_bond = getattr(state, "emblem_facts", None)
    if not facts_by_bond or getattr(
            state, "emblem_facts_stage", None) != board.stage:
        return None
    owned = {s.unit.name for s in board.slots if s.unit}
    offer_facts = [{"name": o.name,
                    "cost": getattr(o, "cost", None),
                    "owned": o.name in owned}
                   for o in offers or () if getattr(o, "name", None)]
    plan = None
    for bond, facts in facts_by_bond.items():
        facts = {**facts, "offers": offer_facts,
                 "gold": board.gold,
                 "bench_empty": len(board.empty_bench or ())}
        candidate = plan_emblem(facts)
        if plan is None or (plan.kind in ("satisfied", "none",
                                          "deferred")
                            and candidate.kind
                            not in ("satisfied", "none",
                                    "deferred")):
            plan = candidate
    if plan is not None:
        state.emblem_plan = plan.to_dict()
    return plan


def _execute_wear_plan(game, frame, board, plan):
    """wear_now/unwear_bench 原子执行+强验证（§441 谓词
    保留：背包该星徽减少且目标装备数增加才记账）。"""
    from custom.core import coin_actions as _ca
    from custom.core.accounting import remove_wear
    from custom.core.pause import inspect_pause
    bond = plan.bond
    for name in plan.stale_wearers:
        remove_wear(state, name, bond)
        _ca._log("emblem_worn_stale_cleared", True,
                 stage=board.stage, bond=bond, wearer=name)
    if plan.kind == "unwear_bench":
        slot = next((s for s in board.slots
                     if s.unit and s.unit.name == plan.wearer), None)
        if slot is None:
            inspect_pause("emblem_wearer_not_found", game=game,
                          stage=board.stage, bond=bond,
                          wearer=plan.wearer,
                          plan=plan.to_dict())
            return frame
        frame, ok = _ca.use_wrench_on(game, frame, slot)
        if not ok:
            inspect_pause("emblem_wear_strip_failed", game=game,
                          stage=board.stage, bond=bond,
                          wearer=plan.wearer, where="bench")
            return frame
        remove_wear(state, plan.wearer, bond)
        _ca._log("emblem_unwear_bench", True, stage=board.stage,
                 bond=bond, wearer=plan.wearer)
        return frame
    # wear_now
    slot = next((s for s in board.field
                 if s.unit and s.unit.name == plan.wearer), None)
    if slot is None:
        inspect_pause("emblem_wearer_not_found", game=game,
                      stage=board.stage, bond=bond,
                      wearer=plan.wearer, where="field",
                      plan=plan.to_dict())
        return frame
    if equipment_key(slot.unit) >= 3:
        frame, ok = _ca.use_wrench_on(game, frame, slot)
        if not ok:
            inspect_pause("emblem_wear_strip_failed", game=game,
                          stage=board.stage, bond=bond,
                          wearer=plan.wearer, where="field")
            return frame
        _ca._log("emblem_wear_strip_full", True,
                 stage=board.stage, bond=bond, wearer=plan.wearer)
        frame2, board2 = game._read_board(frame)
        if board2 is None:
            inspect_pause("emblem_wear_board_unread", game=game,
                          stage=board.stage, bond=bond,
                          wearer=plan.wearer)
            return frame
        frame, board = frame2, board2
        slot = next((s for s in board.field
                     if s.unit and s.unit.name == plan.wearer),
                    None)
        if slot is None or equipment_key(slot.unit) >= 3:
            inspect_pause("emblem_wear_strip_failed", game=game,
                          stage=board.stage, bond=bond,
                          wearer=plan.wearer, where="still_full")
            return frame
    _eq_before = equipment_key(slot.unit)

    def _bag_count(f):
        ident, _u = scan_emblems(f)
        inv_names = [n for _pt, n, _k in
                     _ca.inventory_kinds(f, state=state) if n]
        return max(sum(1 for b in ident.values() if b == bond),
                   inv_names.count(bond + "星徽"))

    _bag_before = _bag_count(frame)

    def available(f, bond=bond, slot=slot):
        ident, _u = scan_emblems(f)
        pts = [p for p, b in ident.items() if b == bond]
        if not pts:
            pts = [pt for pt, n, _k in
                   _ca.inventory_kinds(f, state=state)
                   if n == bond + "星徽"]
        return (pts[0], slot.point) if pts else None

    def changed(f, slot=slot, _bag_before=_bag_before,
                _eq_before=_eq_before):
        try:
            eq_now = f.card_equipment(slot)
        except Exception:
            eq_now = None
        return (_bag_count(f) < _bag_before or _bag_before == 0) \
            and eq_now is not None and eq_now > _eq_before

    try:
        frame = drag_action(game, frame, available, changed,
                            "需求星徽佩戴未确认", seconds=8,
                            attempts=2)
    except Exception as exc:
        inspect_pause("emblem_wear_unverified", game=game,
                      stage=board.stage, bond=bond,
                      wearer=plan.wearer, error=repr(exc)[:200])
        return frame
    if not changed(frame):
        inspect_pause("emblem_wear_unverified", game=game,
                      stage=board.stage, bond=bond,
                      wearer=plan.wearer)
        return frame
    record_wear(plan.wearer, bond)
    _ca._log("emblem_wear", True, stage=board.stage, bond=bond,
             wearer=plan.wearer, gap_before=plan.gap)
    return frame


def _wear_demand_emblems(game, frame, board):
    """§450 佩戴消费者：计划 wear_now/unwear_bench 才执行；
    deploy/level/buy/reroll/blocked 交各自消费者与开战门，
    本轮只 log 计划（current_emblem_plan 内签名去重）。"""
    from tasks.weekly.currency_wars_ui import Page
    if frame.page != Page.BOARD:
        return frame
    frame, plan = current_emblem_plan(game, frame, board)
    if plan is not None and plan.kind in ("wear_now",
                                          "unwear_bench"):
        frame = _execute_wear_plan(game, frame, board, plan)
        # 穿完重算计划快照，部署/卖出消费者读新事实
        frame2, board2 = game._read_board(frame)
        if board2 is not None:
            frame = frame2
            frame, _plan2 = current_emblem_plan(game, frame,
                                                board2)
    return frame


def emblem_battle_gate(game, frame, board, *, purpose="battle"):
    """§441/§450 开战/选主角门：只验计划终态。先执行
    wear/unwear 一步再重算；仍有需求星徽在包（§453：
    gap=0 也不放行，没装备完不开战）即暂停并带计划
    原因。光环门延后。"""
    from custom.core import coin_actions as _ca
    from custom.core.mode import elation_mode, phantom_mode
    from custom.core.pause import inspect_pause
    if board is None or not (phantom_mode() or elation_mode()):
        return frame
    # §442 front_only 棋盘门内自读全盘，不完整暂停拿证据
    if _board_back_unnamed(board):
        frame2, board2 = game._read_board(frame)
        if board2 is None or _board_back_unnamed(board2):
            inspect_pause(
                "emblem_gate_board_incomplete", game=game,
                stage=board.stage,
                back_unnamed=[s.index for s in
                              _board_back_unnamed(board2 or board)],
                reread_none=board2 is None)
            return frame
        frame, board = frame2, board2
        _ca._log("emblem_gate_full_reread", True,
                 stage=board.stage,
                 field=[s.unit.name for s in board.field if s.unit])
    frame = _wear_demand_emblems(game, frame, board)
    frame2, board2 = game._read_board(frame)
    if board2 is not None and not _board_back_unnamed(board2):
        frame, board = frame2, board2
    elif _board_back_unnamed(board):
        inspect_pause(
            "emblem_gate_board_incomplete", game=game,
            stage=board.stage, where="final_reread",
            back_unnamed=[s.index for s in
                          _board_back_unnamed(board2 or board)],
            reread_none=board2 is None)
        return frame
    frame, plan = current_emblem_plan(game, frame, board)
    if plan is None:
        return frame
    from custom.core.emblem_planner import battle_blocked
    if plan.kind == "deferred":
        # §491 暂时不可行延后佩戴：只差金币、未来路径已验，
        # 记 log 放行开战，计划每轮重算自动闭环。
        _ca._log("emblem_gate_defer_unaffordable", True,
                 stage=board.stage, purpose=purpose,
                 plan=plan.to_dict())
        return frame
    if not battle_blocked(plan):
        return frame
    if purpose == "halo":
        _ca._log("emblem_gate_defer_halo", False,
                 stage=board.stage, plan=plan.to_dict())
        return frame
    _ca._log("emblem_battle_gate_block", False,
             stage=board.stage, plan=plan.to_dict())
    inspect_pause("emblem_unworn_before_battle", game=game,
                  stage=board.stage, bond=plan.bond,
                  gap=plan.gap, in_bag=plan.needed_in_bag,
                  plan_kind=plan.kind, plan_reason=plan.reason,
                  plan=plan.to_dict())
    return frame


def _diamond_chain(game, frame, board):
    """§428 钻链执行：红钻+手枪合成幻月星徽；蓝钻+炉
    （炉拖到蓝钻，消耗炉）升红钻。返 (frame, acted)。"""
    from custom.core import coin_actions as _ca
    from custom.core.emblem_demand import decide_diamond_chain, wear_gap
    from custom.core.mode import phantom_mode
    if not phantom_mode():
        return frame, False
    data = _demand_bond_data()
    from custom.core.bond_targets import target_bond
    _bond = target_bond()
    members, thresholds = data.get(_bond, ((), ()))
    field = [s for s in board.field if s.unit]
    gap = wear_gap(sum(1 for s in field if s.unit.name in set(members)),
                   __import__("custom.core.accounting", fromlist=["worn_count"]).worn_count(state, _bond),
                   thresholds, _phantom_need())
    inv = _ca.inventory_kinds(frame, game=game, state=state)
    frame = game.frame or frame
    names = [n for _p, n, _k in inv if n]
    unknown_n = sum(1 for _p, n, _k in inv if not n)
    act, reason, detail = decide_diamond_chain(
        names, find_furnace(frame) is not None,
        unknown_n=unknown_n, emblem_gap=gap)
    _ca._log("diamond_chain_decide", act is not None,
             stage=board.stage, reason=reason, **detail)
    if not act:
        return frame, False
    if act["action"] == "synthesize":
        points = []
        used = set()
        for want in act["names"]:
            for point, name, _k in inv:
                if name == want and point not in used:
                    points.append(point); used.add(point); break
        if len(points) != 2:
            from custom.core.pause import inspect_pause
            inspect_pause("diamond_chain_point_mismatch", game=game,
                          stage=board.stage, names=act["names"])
            return frame, True
        frame, done = _ca.synthesize(
            game, frame, points[0], points[1],
            names=act["names"], state=state)
        _ca._log("diamond_chain_synthesize", bool(done),
                 stage=board.stage, names=act["names"],
                 product=act["product"])
        return frame, True
    # furnace upgrade: drag furnace onto blue diamond
    before = frame.inventory_items() + frame.spare_inventory_items()
    def available(f):
        pt = find_furnace(f)
        if pt is None:
            return None
        inv2 = _ca.inventory_kinds(f)
        cand = [p for p, n, _k in inv2 if n == "蓝钻"]
        return (pt, cand[0]) if cand else None
    def changed(f, before=before):
        return ((f.inventory_items() + f.spare_inventory_items()) != before
                or find_furnace(f) is None)
    frame = drag_action(game, frame, available, changed,
                        "蓝钻冶金炉升红钻未确认", seconds=8, attempts=1)
    _ca._log("diamond_chain_furnace_upgrade", True,
             stage=board.stage, product="红钻")
    return frame, True


def _reroll_demand_emblems(game, frame, board):
    """§450 冶金炉消费者：计划 reroll_spare 才拖炉重铸，
    每刷一次重采事实重算计划（删 stage_once，spare 后到
    同节点下一轮自然进计划）；单次至多 12 刷防死循环。"""
    from custom.core import coin_actions as _ca
    for _round in range(12):
        frame, plan = current_emblem_plan(game, frame, board)
        if plan is None or plan.kind != "reroll_spare":
            if plan is not None:
                _ca._log("emblem_reroll_skip", False,
                         stage=board.stage, plan_kind=plan.kind,
                         bond=plan.bond, gap=plan.gap,
                         needed_in_bag=plan.needed_in_bag,
                         reason=plan.reason)
            return frame
        before = frame.inventory_items()
        spare_point = plan.spare_point

        def available(f, spare_point=spare_point):
            pt = find_furnace(f)
            return (pt, spare_point) if pt is not None else None

        def changed(f, before=before):
            return (f.inventory_items() != before
                    or find_furnace(f) is None)

        frame = drag_action(game, frame, available, changed,
                            "冶金炉重铸未确认", seconds=8,
                            attempts=1)
        state.rerolls_done += 1
        _ca._log("emblem_reroll", True, stage=board.stage,
                 bond=plan.bond, spare_bond=plan.spare_bond,
                 gap_before=plan.gap,
                 rerolls_done=state.rerolls_done)
        frame2, board2 = game._read_board(frame)
        if board2 is None:
            return frame
        frame, board = frame2, board2
    return frame



def _diamond_wealth_gem(game, frame, board):
    """§333：需要的星徽不能合成+多余星徽+无冶金炉 →
    两钻合成财富宝钻（红蓝/红红/蓝蓝），装备走既有
    wealth_gem 意图（cycle/仲裁每轮重算找确知无钻者）。
    每节点至多尝试一次；未知件先点读，仍未知不猜不合。"""
    from tasks.weekly.currency_wars_ui import Page
    from custom.core import coin_actions as _ca
    from custom.core.emblem_demand import decide_diamond_wealth
    from custom.core.mode import elation_profile
    if frame.page != Page.BOARD:
        return frame
    if stage_once(state, "diamond_wealth_stage", board.stage,
                  mark=False):
        return frame
    identified, unknown_pts = scan_emblems(frame)
    if unknown_pts:
        frame = probe_unknown_items(game, frame, board, unknown_pts)
        identified, unknown_pts = scan_emblems(frame)
    # 钻是 other 类不在星徽未知集，且 probe 每节点至多2件：
    # 必须传 game 让 inventory_kinds 点读全部无名件，否则
    # 名字恒空、判定恒 unknown（02:40/02:48 实锤）。
    inv = _ca.inventory_kinds(frame, game=game, state=state)
    frame = game.frame or frame
    identified, unknown_pts = scan_emblems(frame)
    names = [n for _p, n, _k in inv if n]
    # scan_emblems 未知与 inv 无名是同一件的两种读法，不许
    # 双计（02:54 钻已认出仍 unknown_items 实锤）：未知只数
    # inv 无名；星徽身份用 inv 点读名补 scan 漏认。
    emblem_bonds = list(identified.values()) + [
        n[:-2] for n in names if n.endswith("星徽")
        and n[:-2] not in identified.values()]
    unknown_n = sum(1 for _p, n, _k in inv if not n)
    ok, reason, detail = decide_diamond_wealth(
        names, emblem_bonds, list(state.worn.values()),
        find_furnace(frame) is not None,
        profile=elation_profile(), unknown_n=unknown_n)
    _ca._log("diamond_wealth_decide", ok, stage=board.stage,
             reason=reason, unknown_n=unknown_n,
             inv_names=names, **detail)
    # unknown/钻名未读是感知欠账，不消费本节点机会：identify
    # 缓存补名后下一 prepare 轮重判（02:34:23 实锤钻在包
    # 但 inventory_kinds 未点读名字为空）。定论才 mark。
    if reason not in ("unknown_items", "diamonds_lt2"):
        stage_once(state, "diamond_wealth_stage", board.stage)
    if not ok:
        return frame
    pair = detail["pair"]
    points = []
    used = set()
    for want in pair:
        for point, name, _kind in inv:
            if name == want and point not in used:
                points.append(point)
                used.add(point)
                break
    if len(points) != 2:
        from custom.core.pause import inspect_pause
        inspect_pause("diamond_wealth_point_mismatch", game=game,
                      stage=board.stage, pair=pair,
                      points=[list(p) for p in points])
        return frame
    frame, done = _ca.synthesize(game, frame, points[0], points[1],
                                 names=pair, state=state)
    _ca._log("diamond_wealth_synthesize", bool(done),
             stage=board.stage, pair=pair, product="财富宝钻",
             surplus_emblems=detail["surplus_emblems"])
    return frame


# ---------- 冶金炉重铸星徽 ----------

def try_reroll(game, frame, board):
    """冶金炉重铸：目标羁绊缺星徽且背包有非目标星徽时，拖炉子到星徽上重铸。

    星徽只会转星徽。每节点至多尝试一次；模板缺失时在第二位面起
    保存一次工具区截图供提取模板。步骤 4b：异常抛给 _prepare 机器包装
    （记 hook_fail 进 RECOVERY），不再兜底。
    """
    from custom.core.mode import elation_mode, phantom_mode

    if phantom_mode():
        frame, _acted428 = _diamond_chain(game, frame, board)
        if _acted428:
            return frame
        return _reroll_demand_emblems(game, frame, board)
    if elation_mode():
        frame = _reroll_demand_emblems(game, frame, board)
        return _diamond_wealth_gem(game, frame, board)
    stage = board.stage
    if stage_once(state, "reroll_stage", stage):
        return frame
    from custom.strategies import bond_farm

    target = bond_farm.pick_target(board, state)
    if not target:
        return frame
    bond = target["bond"]
    # 相对缺口：需求 −（已持有目标成员 + 已持有目标星徽）。买不到成员时星徽补位。
    members = set(bond_farm._target_members(target))
    owned_members = len(members & bond_farm.owned_names(board))
    identified, unknown_pts = scan_emblems(frame)
    scanned_target = sum(1 for b in identified.values() if b == bond)
    from custom.core.accounting import worn_count as _wc441
    worn_target = _wc441(state, bond)
    target_emblems = max(state.owned_emblems.get(bond, 0), scanned_target + worn_target)
    rel_shortfall = target["need"] - owned_members - target_emblems
    if rel_shortfall <= 0:
        return frame
    spare_pts = [p for p, b in identified.items() if b != bond] + unknown_pts
    if not spare_pts:
        return frame
    if find_furnace(frame) is None:
        if not state.tool_captured and stage and not stage.startswith("1-"):
            state.tool_captured = True
            try:
                import cv2

                cv2.imwrite(f"custom/data/tool_area_{stage}.png",
                            frame.crop(TOOL_AREA)[:, :, ::-1])
            except Exception:
                pass
        return frame
    before_items = frame.inventory_items()

    def available(f):
        pt = find_furnace(f)
        if pt is None:
            return None
        ident, unk = scan_emblems(f)
        cand = [p for p, b in ident.items() if b != bond] + unk
        if not cand:
            return None
        return (pt, cand[0])

    def changed(f):
        return f.inventory_items() != before_items or find_furnace(f) is None

    new_frame = drag_action(game, frame, available, changed,
                            "冶金炉重铸未确认", seconds=8, attempts=1)
    state.rerolls_done += 1
    append_jsonl(REROLL_LOG,
                 {"ts": time.time(), "stage": stage, "target": bond,
                  "rel_shortfall": rel_shortfall, "owned_members": owned_members,
                  "target_emblems": target_emblems, "rerolls_done": state.rerolls_done})
    return new_frame
