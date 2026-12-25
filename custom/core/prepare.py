"""§68 Phase 1a：custom _prepare 骨架（上游 `_prepare` 的等行为版 + 步间弃局检查）。

上游本体：`tasks/weekly/currency_wars.py:3319-3615`（297 行）。
本模块是它的逐行搬运（`self.` → `game.`，`_proc_hist` → `hist` 注入，
`Page.BOARD` → `_page_name` 中文名比较），只改两处归属：

- 步间弃局检查（§68）：入口（`_settle_board` 守卫后）+ 每轮 READ_BOARD 后 +
  HOOKS 后（检查点 3 刚跑完 `elation_cycle_step`）+ 每步动作后，调 `_maybe_abandon`。
  条件满足即抛 `RestartRequested`（与策略同款异常、同款 message、同款 game 侧清旗），
  `run()` 的 except 接住后走 `_restart_match`。钩子链的 try/except 不碰它
  （`_maybe_abandon` 不在钩子 try 里），故不记 `hook_fail`。
- `_maybe_abandon` 的判定复用策略同款：`_custom_abandon_opening`（开局门置旗）+
  `CURRENT_TARGET is None` +（`_custom_abandon_confirmed` 一轮确认，或本骨架内
  已见过一次旗——两轮确认的骨架版）。仅当当前帧页为 BOARD 时才弃（REVEAL 守卫：
  弹层在场先走既有分支处理）。“见过一次旗”只由 HOOKS 后的检查计数
  （`count_sight=True`）；入口/轮顶/步后检查只在 confirmed 时才弃、不计数——
  两次检查须隔一个完整钩子周期才等价于策略的两轮确认（2026-12-11 实现时修正：
  初版轮顶检查也计数，会在钩子跑完之前就弃，REVEAL 风险未排除）。

例外契约不变：本模块不捕获 `RestartRequested` / `PageBlocked` 等，`PageBlocked`
原样抛给 `run()` 的 except，与上游一致。`_maybe_abandon` 抛出的
`RestartRequested` 也不进 `hook_fail`（它不在任何 try 里）。

接线：`play_step._route_board` 改调本模块 `prepare`（`match_machine.run()` 经
`play_step` 间接调用）；上游 `_prepare` 原函数不动，一行切回即回滚。
"""

import logging
import time

from custom.core import game_state as _gs

_sleep = time.sleep  # 离线测试可 stub（退避 2/4/8 不真等）


def _choice_overlay(frame):
    """§245/§255 选择浮层守卫：标题确知投资策略/遭遇
    节点页盖住备战时返 kind，prepare 立即交回路由对应
    handler，不读盘、不跑棋盘星级门（02:41 3-2、
    12:27 1-7 stars null unknown_gate 误触发）。
    环境信息面板 page=备战不认。
    §407 商店弹窗（开拓/黑市）盖前排同守卫：交回路由
    先处理关店，新鲜无遮挡帧下一轮重读重跑星级门，
    延后不跳槽（19:38:24 3-5 front1 星级误暂停）。"""
    try:
        from custom.core.title_classify import \
            choice_overlay_kind, occluding_shop_kind
        page = getattr(frame, "page", None)
        page = getattr(page, "value", page)
        return (choice_overlay_kind(frame, page)
                or occluding_shop_kind(frame, page))
    except Exception:
        return None


def leave_dialog_close_point(frame):
    """§480 中断挑战框确知判定（已知页 结束旧对局确认）：
    「暂时离开」+「放弃并结算」同现才认，返右上 X 点
    （§358 几何：暂时离开点 +(298,-404)，live 两次
    [1486,340] verified）。单标签不认、不猜；绝不返
    两按钮坐标。"""
    try:
        leave = frame.find("暂时离开", contains=True)
        abandon = frame.has("放弃并结算", contains=True)
    except Exception:
        return None
    if leave is None or not abandon:
        return None
    return (leave.point[0] + 298, leave.point[1] - 404)


def close_leave_dialog(game, frame, where):
    """§480 prepare 核对遇中断挑战框：点右上 X 关闭，
    新鲜帧重新核对。触发源审计（2026-12-22 16:55-56）：
    unknown_page ESC 自愈本身在备战页开此框，前两次
    play_step 路由点 X 关掉，第三次 shop recover/stall
    核对在 prepare 内吞异常重试、框挡核对致
    prepare_failure_loop。无框返 (frame, False) 不动；
    点后仍在场 log stuck 返新鲜帧由调用方原门暂停，
    不盲点第二下、不点暂时离开/放弃并结算。"""
    point = leave_dialog_close_point(frame)
    if point is None:
        return frame, False
    from custom.core.coin_actions import _log
    from custom.core.special_shop import _click_custom
    _log("leave_dialog_close_prepare", True, where=where,
         stage=getattr(frame, "stage", None), point=list(point))
    _click_custom(point, "halo_leave_dialog_close")
    _sleep(0.8)
    fresh = game._observe()
    gone = leave_dialog_close_point(fresh) is None
    _log("leave_dialog_close_prepare_verify", gone, where=where,
         stage=getattr(fresh, "stage", None))
    return fresh, gone


def _seed_front_identities(game, frame):
    """§375 光环预览棋盘详情页分类失败（page UNKNOWN
    blind click），_read_board 开详情超时。读盘前用
    bench 肖像库对前后台占用格打分（§467 命定主角接收者
    可能是后台成员，后台身份同门预填），≥0.70（portrait_db 门）且领先
    ≥0.15 才预填 slot_cache，读盘走缓存不重开详情；
    不达门不填，照旧开详情/暂停，不猜名。"""
    try:
        from custom.core.coin_actions import (
            _load_bench_portraits, _log, _match_bench_portrait)
        from tasks.weekly.currency_wars import SlotIdentity
        import cv2
        import numpy as np
        _frame, slots = game._board_layout(frame)
        names = list(_load_bench_portraits().keys())
        seeded = {}
        tops = {}
        for slot in slots or ():
            if slot.zone not in ("front", "back") \
                    or not slot.occupied or slot.blocked:
                continue
            if (slot.zone, slot.index) in game.slot_cache:
                continue
            scored = []
            for name in names:
                score = _match_bench_portrait(
                    frame, slot.point, name)
                if score is not None:
                    scored.append((float(score), name))
            if not scored:
                continue
            scored.sort(reverse=True)
            top, name = scored[0]
            tops[f"{slot.zone}{slot.index}"] = [
                name, round(top, 3),
                round(scored[1][0], 3) if len(scored) > 1
                else None]
            second = scored[1][0] if len(scored) > 1 else -1.0
            if top < 0.70 or top - second < 0.15:
                continue
            mark = frame.slot_mark(slot.point)
            mark12 = cv2.resize(mark, (12, 12)).astype(np.int16)
            try:
                stars = game._card_stars(frame, slot)
            except Exception:
                stars = None
            game.slot_cache[(slot.zone, slot.index)] = \
                SlotIdentity(mark12, name, False,
                             mark.copy(), stars)
            seeded[f"{slot.zone}{slot.index}"] = name
        _log("halo_seed_identities", bool(seeded),
             stage=getattr(frame, "stage", None),
             seeded=seeded, tops=tops)
        return seeded
    except Exception as exc:
        if getattr(exc, "_m7a_paused", False):
            raise
        try:
            from custom.core.coin_actions import _log
            _log("halo_seed_identities", False,
                 stage=getattr(frame, "stage", None),
                 error=repr(exc)[:200])
        except Exception:
            pass
        return {}


def _read_front_board(game, frame, full=False):
    """§229 光环预览读前台：详情面板开着时读盘失败
    （board=None）→ ESC 关详情后重读一次。live 样本：
    重启接管落预览棋盘+银狼详情，读盘失败后 unknown
    盲点反复开详情暂停死循环。"""
    # §375 读盘详情超时（front3 详情未确认）同 board=None
    # 处理：ESC 关详情后新鲜帧重读一次，再超时返 None
    # 由调用方暂停，不逃逸成 blind click 循环。
    _seed_front_identities(game, frame)
    for _attempt in range(4):
        try:
            frame, board = game._read_board(
                frame, front_only=not full)
        except Exception as exc:
            if "Timeout" not in type(exc).__name__:
                raise
            board = None
        if board is not None or _attempt == 3:
            return frame, board
        # §375 ESC 只关详情面板：备战页无详情 ESC 开
        # 「中断挑战」离开框（01:37 截图实锤），离开框
        # 点右上 X 关（§358 几何），绝不点暂时离开/放弃。
        frame = game._observe()
        try:
            _leave = frame.find("暂时离开", contains=True)
        except Exception:
            _leave = None
        if _leave is not None:
            from custom.core.special_shop import _click_custom
            _click_custom(
                (_leave.point[0] + 298, _leave.point[1] - 404),
                "halo_leave_dialog_close")
            _sleep(0.8)
            frame = game._observe()
            continue
        try:
            _detail = frame.has("天赋", contains=True)
        except Exception:
            _detail = False
        if _detail:
            try:
                from module.automation import auto as _auto
                _auto.press_key("esc")
            except Exception:
                return frame, board
            _sleep(0.8)
            frame = game._observe()
            # ESC 后若开离开框，点 X 关再重读。
            try:
                _leave = frame.find("暂时离开", contains=True)
            except Exception:
                _leave = None
            if _leave is not None:
                from custom.core.special_shop import _click_custom
                _click_custom(
                    (_leave.point[0] + 298,
                     _leave.point[1] - 404),
                    "halo_leave_dialog_close")
                _sleep(0.8)
                frame = game._observe()
    return frame, board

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



def _board_none_fields(board):
    """board 关键读数 None 清单（§101 第二块）：gold/level/capacity
    为 None（unknown），或 bench/field 占用格无名/未知占用。
    属性缺失不算（stub/旧 board 形状），存在且为 None 才算。"""
    missing = []
    for field in ("gold", "level", "capacity"):
        if hasattr(board, field) and getattr(board, field) is None:
            missing.append(field)
    for slot in getattr(board, "slots", ()) or ():
        if not getattr(slot, "occupied", False):
            continue
        if getattr(slot, "blocked", False) and getattr(
                slot, "zone", None) in ("front", "back"):
            # §486 前后台 blocked 占用=伙伴/双龙吟实体类
            # 不可操作单位（模板证据定 blocked），无名不算
            # unknown；bench blocked 不豁免（锁格角色应有名）。
            continue
        unit = getattr(slot, "unit", None)
        name = getattr(unit, "name", None) if unit is not None else None
        if not name or str(name).startswith("未知占用"):
            missing.append("unknown_slot:%s%s" % (
                getattr(slot, "zone", "?"), getattr(slot, "index", "?")))
    return missing


def _try_level_reread(frame, board, stage):
    """§451 level=None 有界重读：感知单点多路投票，成功
    replace board 并 log 子读数；失败返 (board, votes)，
    votes 供暂停 detail 定性，不猜不放宽。"""
    from custom.core.board_level import level_votes
    level, votes = level_votes(
        frame, capacity=getattr(board, "capacity", None))
    try:
        from custom.core.coin_actions import _log
        _log("board_level_reread", level is not None,
             stage=stage, level=level, votes=votes,
             capacity=getattr(board, "capacity", None),
             used=getattr(board, "used", None))
    except Exception:
        pass
    if level is None:
        return board, votes
    try:
        from dataclasses import replace
        return replace(board, level=level), votes
    except Exception:
        return board, votes


def _deferred_intent(game):
    """deferred 时的部署意图快照（§104）：planner pending 优先，
    其次缓存计划首手、held 暂存。JSON 友好，无意图返 None。"""
    planner = getattr(game, "_deployment_planner", None)
    pending = getattr(planner, "pending", None)
    if pending:
        return {"source": "planner_pending",
                "move": [[pending["src"][0], pending["src"][1],
                          pending["name"], pending["stars"]],
                         [pending["dst"][0], pending["dst"][1]]]}
    moves = getattr(game, "deployment_moves", ()) or ()
    held = getattr(game, "held_deployment", None)
    move = moves[0] if moves else held
    if move:
        src, dst = move
        unit = getattr(src, "unit", None)
        return {"source": "plan" if moves else "held",
                "move": [[src.zone, src.index,
                          unit.name if unit else None,
                          unit.stars if unit else None],
                         [dst.zone, dst.index]],
                "plan_len": len(moves)}
    return None


# §104 deferred 退避重试等待（秒）：短暂 deferred（落位动画/移动
# 未确认 attempts=0 类）先退避重试，耗尽才暂停。
_DEFERRED_RETRY_WAITS = (2, 4)


def _clear_deferred_pause(game, stage, machine, hist_fn):
    """§104：custom prepare 发现本 stage deferred → 先退避重试
    （2/4 秒，清 deferred 后 continue 重读，planner pending 验证
    失败会重规划同一移动重试执行）；重试耗尽仍 deferred →
    inspect_pause（带意图字段）+ clear 后 continue。
    原生 deferred_operations set 不再整节点跳过任何操作。"""
    try:
        ops = sorted(op for (st, op) in game.deferred_operations
                     if st == stage)
    except Exception:
        return False
    counts = getattr(game, "_prepare_deferred_retries", None)
    if counts is None:
        counts = game._prepare_deferred_retries = {}
    if not ops:
        for key in [k for k in counts if k[0] == stage]:
            del counts[key]
        return False
    intent = _deferred_intent(game)
    key = (stage, tuple(ops),
           str(intent["move"]) if intent else None)
    retries = counts.get(key, 0)
    if retries < len(_DEFERRED_RETRY_WAITS):
        wait = _DEFERRED_RETRY_WAITS[retries]
        counts[key] = retries + 1
        hist_fn("prepare:deferred_retry", stage=stage,
                operations=ops, intent=intent,
                retry=retries + 1, wait=wait)
        _sleep(wait)
        for op in ops:
            machine.clear_deferred(game, stage, op,
                                   "deferred_backoff_retry")
        return True
    hist_fn("prepare:deferred_pause_clear", stage=stage,
            operations=ops, intent=intent, retries=retries)
    from custom.core.pause import inspect_pause
    inspect_pause("prepare_deferred", game=game, stage=stage,
                   operations=ops, intent=intent, retries=retries)
    counts[key] = 0
    for op in ops:
        machine.clear_deferred(game, stage, op, "pause_clear_retry")
    return True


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


def _noop_hist(action, **detail):
    return None


try:
    from tasks.weekly.currency_wars import (
        CurrencyWarsActionUnready as _ActionUnready,
        CurrencyWarsRecoverable as _Recoverable,
        CurrencyWarsRestartRequested as _RestartRequested,
    )
except Exception:
    class _Recoverable(Exception):
        pass

    class _ActionUnready(_Recoverable):
        pass

    class _RestartRequested(Exception):
        def __init__(self, frame=None, reason=""):
            super().__init__(reason)
            self.frame = frame
            self.owns_exit_prompt = False


ABANDON_MESSAGE = "开局未刷到目标星徽，放弃重开"


def _maybe_abandon(game, frame, hist_fn, stage, *, count_sight=False):
    """步间弃局检查（§68）。条件满足即抛 `RestartRequested`（不返回）。

    判定复用 `AbandonOpeningStrategy` 同款：`_custom_abandon_opening` +
    `CURRENT_TARGET is None` +（`_custom_abandon_confirmed` 一轮确认，或本骨架内
    已见过一次旗——两轮确认的骨架版，防单帧误读/REVEAL）。仅当当前帧页为 BOARD
    时才弃（REVEAL 守卫）。触发时按策略同款清旗（game 侧）并置
    `_custom_just_abandoned`，hist 记 `prepare:abandon_opening`。

    `count_sight`：只在 HOOKS 后那次检查置真——“见过一次旗”只由完整的钩子
    周期计数（检查点 3 在钩子链里；REVEAL 若在钩子期间弹出，页检查会先行
    返回、不会走到这里）。入口/轮顶/步后检查只在 confirmed 时才弃，不计数，
    避免两次检查相隔仅一次读盘就弃（那与策略的两轮确认不等价）。
    """
    # §171：confirmed 单独即确知错局（opening 旗可能被重启清掉），
    # 任一旗在即评估；两轮确认仍只管未 confirmed 的 opening 旗。
    flag = bool(getattr(game, "_custom_abandon_opening", False)
                or getattr(game, "_custom_abandon_confirmed", False))
    # §312：除 1-1 外不弃。stage 确知非 1-1 时残旗清掉不生效；
    # stage None 不猜、不弃（等确知帧），旗保留待 1-1 确知。
    if flag and stage is not None and stage != "1-1":
        from custom.core.abandon_status import clear_abandon_flags
        clear_abandon_flags(game)
        hist_fn("prepare:abandon_suppressed", stage=stage,
                reason="stage_not_1_1")
        return False
    if flag and stage is None:
        return False
    if not flag:
        game._custom_prepare_abandon_seen = False
        return False
    try:
        from custom import hooks as _hooks
        target = _hooks.CURRENT_TARGET
    except Exception as exc:
        # target 读不到：pause+raise，不静默当未刷到/已刷到。
        from custom.core import coin_actions as _ca
        _hook_pause_raise("abandon_target_unreadable", exc,
                             game=game, stage=stage)
    if target is not None:
        game._custom_prepare_abandon_seen = False
        return False
    if _page_name(frame) != _gs.PAGE_BOARD:
        return False
    confirmed = bool(getattr(game, "_custom_abandon_confirmed", False))
    seen = bool(getattr(game, "_custom_prepare_abandon_seen", False))
    if not (confirmed or (count_sight and seen)):
        if count_sight:
            game._custom_prepare_abandon_seen = True
        return False
    # 触发：按策略同款清旗（game 侧），置 just_abandoned，抛 RestartRequested。
    game._custom_abandon_opening = False
    game._custom_abandon_seen = 0
    game._custom_abandon_confirmed = False
    game._custom_prepare_abandon_seen = False
    game._custom_just_abandoned = True
    hist_fn("prepare:abandon_opening", stage=stage, reason=ABANDON_MESSAGE)
    raise _RestartRequested(frame, ABANDON_MESSAGE)


def _open_labels(frame):
    try:
        labels = [lb for lb in frame.texts((350, 800, 1500, 1000))
                  if (getattr(lb, "text", "") or "").strip() == "开启"]
    except Exception:
        return []
    return sorted(labels, key=lambda lb: lb.point[0])


def _open_bench_openables(game, frame, stage):
    """§159/§222 备战席「开启」物逐个开启（聘用书/武装箱）。

    §159 聘用书票据落备战席格下写「开启」，读盘会当未知
    占用，轮顶读盘前先开。§222 欢愉武备一次给简易+
    阿哈简易两只武装箱、两个「开启」标签，旧「多个多义
    暂停」在此局面必停；改为逐个点开、按浮层标题定身份：
    武装箱过特殊商店门后按用户口径选件（阿哈推荐缺件
    优先、没有随便选首项，core/armament_box.py），校验
    浮层消失后继续下一只。零个标签照常。
    §344 开启结果三态（core/bench_openable tagged union）：
    旧谓词「页变/标签消失」空真致点击未发（sent=False
    verified=True）+非武装箱一律误标聘用书暂停，整删。
    武装箱选件；选择浮层（招募书等）交主路由 handler；
    直开入账继续下一只；仍未开/未知暂停拿证据不冒充。
    """
    if getattr(frame, "shop_open", False):
        return frame
    from custom.core.execute import TapPlan, execute_tap
    from custom.core import coin_actions as _ca
    from custom.core.bench_openable import classify, is_opened
    # §344 招募选人看全局要购买：开票前先读盘重算注册表
    # （choice 页 board=None、重启后注册表空，14:33 实锤
    # want=[] 随便选）。读不到显式 log，不冒充无要购买。
    if not _open_labels(frame):
        return frame
    try:
        _f_want, _board_want = game._read_board(frame)
        if _f_want is not None:
            frame = _f_want
        if _board_want is not None:
            from custom import hooks as _hk_want
            from custom.core.mode import strategy_name
            import importlib as _il_want
            _strat = _il_want.import_module(
                "custom.strategies."
                + (strategy_name() or "qianxing_elation"))
            _entries = _strat.want_to_buy(_board_want,
                                          _hk_want.state)
            _ca._log("hire_want_registry", True, stage=stage,
                     want=[e["name"] for e in _entries])
        else:
            _ca._log("hire_want_registry", False, stage=stage,
                     reason="board_none")
    except Exception as _exc_want:
        _ca._log("hire_want_registry", False, stage=stage,
                 reason=repr(_exc_want)[:160])
    for _round in range(6):
        labels = _open_labels(frame)
        if not labels:
            return frame
        # §479 执行前新鲜帧复查：入口守卫查的是入口帧，读盘
        # 重算（want 注册表）期间页面可合法转场（节点选择→
        # 商店），旧帧「开启」标签已陈旧。商店已开/非备战页
        # 交主路由重新感知，不拿旧坐标点新页面。
        _fresh479 = _ca._fresh_frame(game, 0.5)
        if _fresh479 is not None:
            if getattr(_fresh479, "shop_open", False) or \
                    _page_name(_fresh479) != _gs.PAGE_BOARD:
                _ca._log("bench_openable_defer_stale", True,
                         stage=stage,
                         initial_page=_page_name(frame),
                         fresh_page=_page_name(_fresh479),
                         shop_open=bool(getattr(
                             _fresh479, "shop_open", False)))
                return _fresh479
            frame = _fresh479
            labels = _open_labels(frame)
            if not labels:
                return frame
        point = tuple(labels[0].point)
        # §222b 开箱前背包还是 BOARD 页可现读，作普通箱
        # owned_hint（浮层页 inventory_kinds 返 absent）。
        owned_hint = [name for _pt, name, kind
                      in _ca.inventory_kinds(frame)
                      if name and kind in ("simple", "advanced")]

        def _opened(f, _point=point):
            return is_opened(classify(f, _point))

        from custom.core.execute import StaleIntentError
        try:
            frame, _receipt = execute_tap(
                game, frame, TapPlan(point, "bench_openable_open"),
                _opened, "备战开启物开启", stale_ok=True)
        except StaleIntentError:
            # §479 未发送陈旧意图（转场后原生守卫 attempts=0
            # 拒发）：新鲜帧交主路由重新感知重算，不暂停。
            _ff479 = _ca._fresh_frame(game, 0.5)
            return _ff479 if _ff479 is not None else frame
        verdict = classify(frame, point)
        state = verdict["state"]
        _ca._log("bench_openable_opened", is_opened(verdict),
                 stage=stage, point=list(point), state=state,
                 kind=verdict.get("kind"),
                 page=verdict.get("page"),
                 reason=verdict.get("reason"))
        if state == "armament_box":
            from custom.core.armament_box import choose_and_click
            frame = choose_and_click(game, frame, stage,
                                     owned_hint=owned_hint)
            continue
        if state == "choice_overlay":
            # 招募书/补给等选择浮层：prepare 交回主路由，
            # handler 按标题身份处理，不在此盲选。
            return frame
        if state == "opened_board":
            continue
        from custom.core.pause import inspect_pause
        inspect_pause("bench_openable_unopened", game=game,
                      stage=stage, point=list(point),
                      state=state, page=verdict.get("page"),
                      verdict_reason=verdict.get("reason"))
        return frame
    return frame


# §159 旧名保留（调用点/测试引用不动）。
_open_hire_ticket = _open_bench_openables



def prepare(game, frame, hist=None):
    """一轮的备战执行（上游 `_prepare` 等行为版 + 步间弃局检查）。

    `hist`：proc_history 注入；不传即 no-op。返 frame，异常原样上抛。
    """
    hist_fn = hist if callable(hist) else _noop_hist
    # §114：confirmed 弃局在重 import/settle/collect/read/hooks
    # 之前触发（入口帧已是 BOARD 才抛，_maybe_abandon 内页门守；
    # REVEAL 帧不抛、照常 settle 后入口检查）。ESC 侧 settle 由
    # restart 机器 BOARD_ESC_SETTLE+双 ESC 兜底。
    # §171 判定节点在展开之前：env 已知错局（重启后旗被清、
    # takeover already_checked）首帧重导双旗，_maybe_abandon
    # 当场抛，不进 settle/read_board/unknown_gate/部署/商店。
    try:
        from custom.core.abandon_status import rederive_abandon
        rederive_abandon(game, frame.stage)
    except Exception:
        pass
    _maybe_abandon(game, frame, hist_fn, frame.stage)
    from custom.core.prepare_machine import PrepareMachine as _PrepareMachine
    from custom.core import coin_actions as _ca_shot
    from tasks.weekly import currency_wars_strategy as _strategy
    from tasks.weekly import currency_wars_ui as _ui
    try:
        from module.logger import log
    except Exception:
        log = logging.getLogger(__name__)

    stage = frame.stage
    if stage and game.pointer_parked_stage != stage:
        _intent_call(
            game, frame, "prepare", "park_pointer",
            lambda: game._park_pointer(stage),
            stage=stage, detail={"stage": stage})
    frame = game._settle_board(frame)
    # §480 中断框盖备战：点 X 关后新鲜帧走下方原核对。
    frame, _ld_closed = close_leave_dialog(game, frame, "entry")
    if _choice_overlay(frame) is not None:
        return frame
    if _page_name(frame) != _gs.PAGE_BOARD or frame.stage != stage:
        return frame
    _maybe_abandon(game, frame, hist_fn, stage)
    if frame.halo_preview():
        # 从光环临时返回的预览棋盘会锁住商店，先恢复主角选择。正常准备页仍先运营。
        frame, board = _read_front_board(game, frame)
        return _intent_call(
            game, frame, "prepare", "enter_halo_preview",
            lambda: game._enter_halo(frame, board),
            pages={_gs.PAGE_BOARD}, stage=stage,
            precondition=lambda s: bool(frame.halo_preview()),
            detail={"stage": stage}) if board is not None else frame
    # §474 浮层时 page 仍判备战、stage 不变，须显式交回
    # 主路由先处理浮层，不进收奖励/读盘。
    if _choice_overlay(frame) is not None:
        return frame
    if _page_name(frame) != _gs.PAGE_BOARD or frame.stage != stage:
        return frame
    # §325 砸原生收获外围：自定义 reward_collect（保留横扫，
    # 满席角色球延后交主循环腾位，不在收获链部署/卖人/买经验）。
    from custom.core.reward_collect import collect_rewards as _collect325
    frame, ready = _intent_call(
        game, frame, "prepare", "collect_preparation_rewards",
        lambda: _collect325(game, frame, stage),
        pages={_gs.PAGE_BOARD}, stage=stage,
        detail={"stage": stage})
    if not ready or _choice_overlay(frame) is not None:
        return frame
    # 步骤 4b：PrepareMachine 驱动 _prepare（状态机；custom/core/prepare_machine.py）。
    # 机器挂 task 对象（for_game 缓存），deferred_operations 仍是 task 上的 set，
    # 机器只记 diff / 经 clear_deferred 删（log prepare_deferred/prepare_undeferred）。
    _machine = _PrepareMachine.for_game(game, hist_fn,
                                        shot=_ca_shot._save_fail_shot)
    _machine.enter(stage, default_strategy=game.default_strategy)
    refreshes = game.stage_refreshes.get(stage, 0)
    shop_needed = True
    # §101 第二块：无 try_disassembly/try_experience 整节点跳过旗；
    # ActionUnready 走 _recover_preparation，deferred 由轮顶扫描
    # pause+clear 后重试。

    for _round in range(64 if game.lineup else 40):
        _machine.begin_round(stage, game.preparation_progress)
        _machine.set_state(_PrepareMachine.READ_BOARD)
        # §106 hover 全扫 H1：上一轮 sell/开箱/钩子 click 把鼠标停在
        # 卡区，轮顶全盘读数（stars/名字/装备）在 hover 上抬帧上读，
        # 读错非 None 无兜底（§105 bench4 同型母路径）。轮顶统一
        # park 后再读；drag 系上游自带 move (12,12) 免疫，click 系
        # 全裸，单点覆盖。商店开着时 park 只移鼠标不点击，不关店。
        from custom.core import pointer as _pointer
        _pointer.park(game, stage, reason="prepare_round_top")
        # §480 轮内 ESC 自愈可开中断框，轮顶关后新鲜帧核对。
        frame, _ld_closed = close_leave_dialog(
            game, frame, "round_top")
        if _page_name(frame) != _gs.PAGE_BOARD \
                or frame.stage != stage:
            _machine.set_state(_PrepareMachine.RETURN)
            _machine.log_round(game, stage, frame, None,
                               game.preparation_progress,
                               note="leave_dialog_close_page")
            return frame
        # §159 聘用书票据先开启再读盘（未知占用不进决策）。
        if _choice_overlay(frame) is not None:
            _machine.set_state(_PrepareMachine.RETURN)
            _machine.log_round(game, stage, frame, None,
                               game.preparation_progress,
                               note="choice_overlay")
            return frame
        _frame_before_open331 = frame
        frame = _open_hire_ticket(game, frame, stage)
        if frame is not _frame_before_open331:
            # §331 开箱/聘用书是非主动入账，触发紧张腾格。
            game._slot_passive_trigger = "bench_openable_opened"
        if _page_name(frame) != _gs.PAGE_BOARD or frame.stage != stage:
            _machine.set_state(_PrepareMachine.RETURN)
            _machine.log_round(game, stage, frame, None,
                               game.preparation_progress,
                               note="hire_ticket_open_page")
            return frame
        frame, board = game._read_board(frame)
        if _choice_overlay(frame) is not None:
            _machine.set_state(_PrepareMachine.RETURN)
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress,
                               note="choice_overlay")
            return frame
        if board is None or board.stage != stage:
            _machine.set_state(_PrepareMachine.RETURN)
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress, note="read_board_mismatch")
            return frame
        # §285 溢出暂存小卡：非保留拖右下角直卖，保留/未知
        # 暂停权衡。排在 unknown_gate/部署之前，卖完回轮顶
        # 重读棋盘（小卡既不在备战席也不在场上，board 不含）。
        from custom.core.overflow_sell import handle_one as _ov285
        _ov_frame = _ov285(game, frame, board)
        if _ov_frame is not None:
            game._slot_passive_trigger = "overflow_card"
            frame = _ov_frame
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress,
                               note="overflow_card")
            continue
        # §171 env 未知重启局：takeover 悬停复核提到 unknown_gate/
        # 部署/商店之前（原在 elation_cycle_step 内、unknown_gate 之后，
        # 错局先被未知门暂停/部署）。确知错局双旗已置，
        # _maybe_abandon 当场抛；命中/已查 inside 守卫跳过。
        if stage in ("1-1", "1-2", "1-3"):
            from custom import hooks as _hk171
            frame = _hk171._takeover_env_check(game, frame, board)
            if _page_name(frame) != _gs.PAGE_BOARD or frame.stage != stage:
                _machine.set_state(_PrepareMachine.RETURN)
                _machine.log_round(game, stage, frame, board,
                                   game.preparation_progress,
                                   note="takeover_env_page")
                return frame
            _maybe_abandon(game, frame, hist_fn, stage)
        # §101 第二块 deferred 扫描：发现即 log+pause+clear 后
        # continue 重读重试，永不整节点跳过该操作。
        if _clear_deferred_pause(game, stage, _machine, hist_fn):
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress,
                               note="deferred_pause_clear")
            continue
        # §101 第二块 board None：gold/level/capacity/占用无名
        # 先 2/4/8 退避重读，仍 None 则 none_pause 后 continue
        # 重读重试，不拿 None 读数往下决策。
        _none_fields = _board_none_fields(board)
        _level_votes = None
        if "level" in _none_fields:
            # §451 先有界重读（多路投票），成功免退避；
            # 失败 votes 留暂停 detail。
            board, _level_votes = _try_level_reread(
                frame, board, stage)
            _none_fields = _board_none_fields(board)
        if _none_fields:
            for _wait in (2, 4, 8):
                # §106 H2：旧退避睡完 _read_board(frame) 复用旧帧
                # （§103 stars 版同病漏修此版）+ hover 扰动持续。
                # park 后取新鲜帧再读。
                from custom.core import pointer as _pointer
                _pointer.park(game, stage, reason="board_none_backoff",
                              missing=_none_fields)
                _sleep(_wait)
                _fresh = game._wait(lambda f: True, 1)
                frame, board = game._read_board(
                    _fresh if _fresh is not None else frame)
                if board is None or board.stage != stage:
                    break
                _none_fields = _board_none_fields(board)
                if "level" in _none_fields:
                    board, _level_votes = _try_level_reread(
                        frame, board, stage)
                    _none_fields = _board_none_fields(board)
                if not _none_fields:
                    break
            if board is None or board.stage != stage:
                _machine.set_state(_PrepareMachine.RETURN)
                _machine.log_round(game, stage, frame, board,
                                   game.preparation_progress,
                                   note="read_board_mismatch")
                return frame
            if _none_fields:
                from custom.core import coin_actions as _ca
                _none_pause("board_reading", game=game,
                               kind="unknown", stage=stage,
                               fields=_none_fields,
                               level_votes=_level_votes,
                               capacity=getattr(board, "capacity", None),
                               used=getattr(board, "used", None),
                               gold=getattr(board, "gold", None),
                               exp=getattr(board, "exp", None))
                _machine.log_round(game, stage, frame, board,
                                   game.preparation_progress,
                                   note="board_none_pause")
                continue
        _maybe_abandon(game, frame, hist_fn, stage)
        if frame.shop_open:
            # §173 prepare 轮顶商店开着先过来源门：转场自开/
            # shop_step 留开是预期 provenance 不暂停，unknown
            # 维持 §163 先暂停留现场，恢复后才收店。
            from custom.core.shop_status import gate_shop
            gate_shop(game, frame, where="prepare_shop_open")
            try:
                from custom.core import shop as _shop_mod
                _shop_mod.cache_shop_frame(frame)
            except Exception:
                pass
            # 2026-12-01 §四十二 A：商店面板开着时 page() 返 SHOP、card_equipment
            # 读 0，钩子（穿装/扳手/卖卡）全堵；先收商店再跑钩子。只在 shop_open
            # 时调 _close_shop（未开时调它空烧 7 秒预算并抛错）。
            try:
                frame = _intent_call(
                    game, frame, "prepare", "close_shop_round_top",
                    lambda: game._close_shop(frame),
                    stage=stage,
                    precondition=lambda s: bool(
                        getattr(frame, "shop_open", False)),
                    detail={"stage": stage,
                            "provenance_gate": "passed"})
            except _Recoverable as error:
                frame = _intent_call(
                    game, frame, "prepare", "recover_close_shop",
                    lambda: game._recover_preparation(
                        stage, "收商店", error),
                    stage=stage, detail={"stage": stage})
            if _page_name(frame) != _gs.PAGE_BOARD or frame.stage != stage:
                _machine.log_round(game, stage, frame, board,
                                   game.preparation_progress, note="close_shop_page")
                return frame
            frame, board = game._read_board(frame)
            if board is None or board.stage != stage:
                _machine.set_state(_PrepareMachine.RETURN)
                _machine.log_round(game, stage, frame, board,
                                   game.preparation_progress, note="read_board_mismatch")
                return frame
            hist_fn("prepare:close_shop", stage=stage)
        # §117 批1 决策入口统一三态门：hooks/deploy/sell/shop
        # 之前 stars/equipment/hp 未知退避重读、耗尽暂停不猜
        # （纯决策入口另有 assert_known 兜底）。board 已是本轮新鲜读数
        # （close_shop 后重读过），确知时零额外读盘。
        from custom import hooks as _ch_gate
        frame, board = _ch_gate._unknown_gate_check(
            game, frame, board, where="prepare")
        # §407 门延后交回的遮挡帧：商店弹窗在场先交回
        # 路由关店，不带未知星级进 hooks；关店后下一轮
        # 新鲜帧重读重跑门（不跳槽）。
        if _choice_overlay(frame) is not None or \
                _page_name(frame) != _gs.PAGE_BOARD:
            _machine.set_state(_PrepareMachine.RETURN)
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress,
                               note="occluding_overlay_after_gate")
            return frame
        if board is None or board.stage != stage:
            _machine.set_state(_PrepareMachine.RETURN)
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress,
                               note="unknown_gate_stage")
            return frame
        # §140 装备账本对账（只 log 不暂停，先攒样本）：账本件数
        # vs 棋盘逐槽现读，不一致记 [EQ] equip_reconcile，
        # 同签名去重防刷屏；恢复审计 audit_slot_equipment 重建。
        try:
            from custom import hooks as _hk
            from custom.core import coin_actions as _ca140
            from custom.core import equip_tracking as _et140
            _slots140 = [{
                "key": _et140.slot_key(sl),
                "name": sl.unit.name if getattr(sl, "unit", None) else None,
                "stars": sl.unit.stars if getattr(sl, "unit", None) else None,
                "equipment": (sl.unit.equipment
                              if getattr(sl, "unit", None) else None),
            } for sl in board.slots
                if getattr(sl, "unit", None) is not None]
            _bad140 = _et140.reconcile(_hk.state.equip_ledger, _slots140)
            _sig140 = repr(sorted(
                (b["key"], b["reason"], b["board"], b["ledger"])
                for b in _bad140))
            if _bad140 and getattr(_hk.state, "_eq_reconcile_sig", None) != _sig140:
                _hk.state._eq_reconcile_sig = _sig140
                _ca140._log("equip_reconcile", False, tag="[EQ]",
                            stage=stage, mismatches=_bad140)
        except Exception:
            pass
        _machine.set_state(_PrepareMachine.HOOKS)
        from custom import hooks as _ch1

        _hook_failed = None
        try:
            _ch1.snapshot_board(board)
        except Exception as _hook_err:
            _hook_failed = ("snapshot_board", _hook_err)
        if _hook_failed is None:
            try:
                frame = _ch1.try_reroll(game, frame, board)
            except Exception as _hook_err:
                _hook_failed = ("try_reroll", _hook_err)
        if _hook_failed is None:
            try:
                frame = _ch1.view_selected_investments(game, frame, board)
            except Exception as _hook_err:
                _hook_failed = ("view_selected_investments", _hook_err)
        if _hook_failed is None:
            try:
                frame = _ch1.swap_sustain_gear(game, frame, board)
            except Exception as _hook_err:
                _hook_failed = ("swap_sustain_gear", _hook_err)
        if _hook_failed is None:
            try:
                frame = _ch1.wear_target_emblems(game, frame, board)
            except Exception as _hook_err:
                _hook_failed = ("wear_target_emblems", _hook_err)
        if _hook_failed is None:
            try:
                frame = _ch1.elation_cycle_step(game, frame, board)
            except Exception as _hook_err:
                _hook_failed = ("elation_cycle_step", _hook_err)
        if _hook_failed is not None:
            # §100 钩子上限接线（试水）：note_hook_error 计数触顶
            # HOOK_FAIL_CAP=3 → 暂停 暂停截图 log，恢复后返帧
            # 交外层重入（不无限 RECOVERY 循环）。
            if _machine.note_hook_error(stage, _hook_failed[0],
                                        _hook_failed[1]):
                from custom.core.pause import inspect_pause
                inspect_pause("prepare_hook_fail_cap", stage=stage,
                               hook=_hook_failed[0],
                               error=repr(_hook_failed[1])[:160],
                               game=game)
                _machine.set_state(_PrepareMachine.RETURN)
                _machine.log_round(game, stage, frame, board,
                                   game.preparation_progress,
                                   note="hook_fail_cap")
                return frame
            # 步骤 4b：钩子失败进 RECOVERY——fresh 重读验证，读不到/离 BOARD/
            # 换 stage 即 RETURN；恢复后本轮不执行，下一轮重读。
            _machine.set_state(_PrepareMachine.RECOVERY)
            _frame2, _board2 = _machine.recover(game, frame, stage)
            if _board2 is None:
                _machine.set_state(_PrepareMachine.RETURN)
                _machine.log_round(game, stage, frame, board,
                                   game.preparation_progress, note="recovery_unavailable")
                return frame
            frame, board = _frame2, _board2
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress, note="recovery_ok")
            continue
        if _page_name(frame) != _gs.PAGE_BOARD or frame.stage != stage:
            # 步骤 4b：HOOKS 后页非 BOARD 即 CHOICE，给外层路由，不在非 BOARD 页做棋盘动作。
            _machine.note_choice(stage, frame)
            _machine.set_state(_PrepareMachine.RETURN)
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress, note="choice_page")
            return frame
        # §477 HOOKS 内浮层 defer 须交回路由：elation_cycle_step
        # unknown_gate 遇选择浮层标题（如 halo）跳过星级门后
        # 返帧，prepare 只查原生 page=备战会继续走到
        # disassemble 的 pages={备战} 前置门，标题提升页
        # =节点选择与原生页不一致硬暂停（15:03:29 2-6
        # intent_precondition_fail，截图正常备战无浮层）。
        # 与轮顶同守卫：浮层确知即 RETURN 交主路由，新鲜帧
        # 真浮层走 handler、瞬帧误读下轮重读，不跳未知。
        if _choice_overlay(frame) is not None:
            _machine.set_state(_PrepareMachine.RETURN)
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress,
                               note="choice_overlay_after_hooks")
            return frame
        _maybe_abandon(game, frame, hist_fn, stage, count_sight=True)
        # §201 意图仲裁：hooks 只执行了一个动作，装备组纯意图
        # 全派生（宝钻/芯片/阿哈件，§520 挤币组已删），选中
        # 一个即本轮到此为止、continue 回轮顶由 hooks/cycle
        # 执行，下游整段意图全部被压制，不再有落穿。
        # inventory 现读新鲜帧（cycle 顶旧读数不含新宝钻，
        # 不现读意图永不成立）。
        from custom.core import arbiter as _arb
        from custom.core import coin_actions as _ca201
        from custom.core.deployment import pending_move as _pm201
        _ch1.state.coin_inventory = [
            [n, k] for _p, n, k in _ca201.inventory_kinds(frame)]
        # §350 全局缺口注册表阶段 0 影子：轮顶纯派生只
        # log 不消费（指纹变化才重算），决策行为不变。
        from custom.core.gaps import shadow_gaps as _shadow350
        _shadow350(board, _ch1.state, frame, log=_ca201._log)
        _equip_intents, _equip_notes = _arb.derive_equipment_intents(
            board, _ch1.state, pending=_pm201(game))
        _selected = _arb.select_intent(_equip_intents)
        if _selected is not None:
            # §425 同意图同 detail 连续重复上限：执行无进展
            # 不许跑满 loop_cap（13:09 silver_wolf_chip
            # uncertain 重复 61 轮才 intent_stuck）。3 轮
            # 同签名即暂停拿证据；detail 变化（有进展）清零。
            import json as _json425
            _sig425 = (stage, _selected.kind, _json425.dumps(
                _selected.detail, ensure_ascii=False,
                sort_keys=True, default=str))
            _rep425 = getattr(game, "_intent_repeat425", None)
            if _rep425 is not None and _rep425[0] == _sig425:
                _rep425 = (_sig425, _rep425[1] + 1)
            else:
                _rep425 = (_sig425, 1)
            game._intent_repeat425 = _rep425
            if _rep425[1] >= 3:
                from custom.core.pause import inspect_pause
                inspect_pause(
                    "intent_repeat_stuck", game=game,
                    stage=stage, selected=_selected.kind,
                    repeat=_rep425[1], intent=_selected.detail)
                game._intent_repeat425 = None
            _ca201._log(
                "intent_selected", True, stage=stage,
                selected=_selected.kind,
                detail=_selected.detail,
                intents=[i.kind for i in _equip_intents],
                maximal=_arb.maximal_kinds(
                    [i.kind for i in _equip_intents]),
                suppressed=[i.kind for i in _equip_intents
                            if i is not _selected
                            and _arb.precedes(_selected.kind,
                                              i.kind)]
                + [k for k in _arb.DOWNSTREAM_KINDS
                   if _arb.precedes(_selected.kind, k)],
                deferred_incomparable=[
                    i.kind for i in _equip_intents
                    if i is not _selected
                    and not _arb.precedes(_selected.kind, i.kind)]
                + [k for k in _arb.DOWNSTREAM_KINDS
                   if not _arb.precedes(_selected.kind, k)],
                notes=_equip_notes)
            hist_fn("prepare:intent_" + _selected.kind,
                    stage=stage, intent=_selected.detail)
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress,
                               note="intent_" + _selected.kind)
            continue
        _arb_sig = _arb.board_signature(
            board, _ch1.state.coin_inventory)
        _machine.set_state(_PrepareMachine.DEPLOY)
        if game.held_deployment is not None and not game.deployment_moves:
            frame = _intent_call(
                game, frame, "prepare", "recover_held_deployment",
                lambda: game._recover_deployment(
                    board, _ActionUnready("暂存角色的布阵计划需要重读")),
                pages={_gs.PAGE_BOARD}, stage=stage,
                detail={"stage": stage})
            if _page_name(frame) != _gs.PAGE_BOARD or frame.stage != stage:
                _machine.log_round(game, stage, frame, board,
                                   game.preparation_progress, note="held_recover_page")
                return frame
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress, note="held_recover")
            continue
        # deferred 门为轮内第二道防线（原生中途 add 时本轮暂缓）；
        # 下一轮轮顶扫描 pause+clear 后重试，不整节点跳过。
        # §179 不包裹：_next_deployment 是 planner 决策，verify 内
        # park 子意图在他文件；包裹必互斥。执行在下方 _move 意图。
        move = game._next_deployment(board) if (stage, "部署") not in game.deferred_operations else None
        if move is not None:
            hist_fn("prepare:move", stage=stage,
                    src=move[0].zone + str(move[0].index),
                    dst=move[1].zone + str(move[1].index),
                    src_name=move[0].unit.name if move[0].unit else None)
        else:
            hist_fn("prepare:move", stage=stage, move=None)
        if game.held_deployment is not None and not game.deployment_moves:
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress, note="held_pending")
            continue
        if move:
            # §201 整段包装意图选中：只执行 deploy 一段。
            from custom.core import coin_actions as _ca201d
            _ca201d._log("intent_selected", True, stage=stage,
                         selected="deploy",
                         detail={"src": move[0].zone + str(move[0].index),
                                 "dst": move[1].zone + str(move[1].index),
                                 "name": move[0].unit.name
                                 if move[0].unit else None},
                         intents=["deploy"],
                         suppressed=list(_arb.DOWNSTREAM_KINDS[1:]),
                         notes=_equip_notes)
            source, destination = move
            if destination.zone == "bench" and len(game.deployment_moves) > 1 and game.held_deployment is None:
                game.held_deployment = move
            try:
                # §231 覆盖换位：备战→已占场格走 swap_cover
                # （_move 要求目标格空）；其余走 _move。
                if source.zone == "bench" and destination.occupied:
                    # §368 swap_cover 自带意图契约，顶层直调，
                    # 不嵌 prepare/move 意图（20:30 mutex 实锤）。
                    from custom.core.actions import swap_cover as _swap231
                    frame = _swap231(
                        game, frame, board, source, destination)
                else:
                    frame = _intent_call(
                        game, frame, "prepare", "move",
                        lambda: game._move(
                            frame, board, source, destination),
                    pages={_gs.PAGE_BOARD}, stage=stage,
                    detail={"stage": stage,
                            "src": source.zone + str(source.index),
                            "dst": destination.zone
                            + str(destination.index),
                            "name": source.unit.name
                            if source.unit else None})
            except _Recoverable as error:
                hist_fn("prepare:move_fail", stage=stage,
                        error=repr(error)[:160])
                if isinstance(error, _ActionUnready) and game.held_deployment == move:
                    # 暂存这一步还没发出输入，角色仍在原位，按普通部署失败恢复。
                    game.held_deployment = None
                frame = _intent_call(
                    game, frame, "prepare", "recover_deployment",
                    lambda: game._recover_deployment(board, error),
                    pages={_gs.PAGE_BOARD}, stage=stage,
                    detail={"stage": stage,
                            "error": repr(error)[:160]})
            else:
                if _page_name(frame) == _gs.PAGE_BOARD and frame.stage == stage:
                    game.deployment_history.add(game._deployment_layout(board))
                    game.deployment_moves = game.deployment_moves[1:]
                    if not game.deployment_moves:
                        game.held_deployment = None
            if _page_name(frame) != _gs.PAGE_BOARD or frame.stage != stage:
                _machine.log_round(game, stage, frame, board,
                                   game.preparation_progress, note="move_page")
                return frame
            if not board.has_bench_space and move[0].zone == "bench":
                shop_needed = True
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress, note="move_done")
            _maybe_abandon(game, frame, hist_fn, stage)
            continue
        # 阵容外的卡不占备战席：部署已先用它们补满空位，其余立即出售（第一位面留一张过渡卡）。
        _machine.set_state(_PrepareMachine.SELL)
        # §194 防御：off_roster 候选排除待验证部署落点格。正常
        # 顺序下本段在 DEPLOY 验证之后、pending 已消费；此过滤
        # 防将来顺序调整时卖掉验证对象（与 cycle_step 三条卖人
        # 路径同一前置门、同一 log）。
        _outsiders = ()
        if ((stage, "备战腾位") not in game.deferred_operations
                and not _arb.was_attempted(game, "sell_outsider",
                                           _arb_sig)):
            # §330 删原生 _reserve_sale_candidates 过滤：候选规格
            # 只认 custom off_roster_bench（保留要买的/够星的，
            # 其余不需要的人）；卖失败记 attempted 签名防活锁，
            # 棋盘变化后新签名可重试（同 disassemble §201）。
            _outsiders = _strategy.off_roster_bench(board)
            # §532 残名/未知卡不进 sell 意图（候选层已过滤，
            # 此为 prepare 入口防御，闩锁槽跳过卖出）
            try:
                from custom.core.unknown_gate import sellable_name as _sn532
                _outsiders = tuple(
                    _s for _s in _outsiders
                    if _s.unit and _sn532(_s.unit.name))
            except Exception:
                pass
            # §518 low_supervision 模式同卖意图抑制：同名同格卖失败后本进程
            # 不再重派（签名随金币/棋盘变化会绕过 attempted 活锁）。
            try:
                from custom.core import low_supervision as _fm518
                if _fm518.enabled():
                    _sup518 = getattr(
                        game, "_low_supervision_sell_suppressed", None) or set()
                    _outsiders = tuple(
                        _s for _s in _outsiders
                        if (_s.unit.name if _s.unit else None,
                            _s.zone, _s.index) not in _sup518)
            except Exception:
                pass
            from custom.core.deployment import pending_move as _pm194
            _pending194 = _pm194(game)
            if _pending194 and _pending194.get("stage") == stage \
                    and _pending194.get("dst"):
                _dst194 = tuple(_pending194["dst"])
                _kept194 = []
                for _s194 in _outsiders:
                    if (_s194.zone, _s194.index) == _dst194:
                        from custom.core import coin_actions as _ca194
                        _ca194._log(
                            "sell_deferred_pending_verify", True,
                            stage=stage, path="off_roster_bench",
                            target=list(_dst194),
                            name=_s194.unit.name if _s194.unit else None,
                            pending_dst=list(_dst194),
                            pending_name=_pending194.get("name"),
                            pending_stars=_pending194.get("stars"))
                    else:
                        _kept194.append(_s194)
                _outsiders = tuple(_kept194)
        if _outsiders:
            outsiders = _outsiders
            slot = outsiders[0]
            from custom.core import coin_actions as _ca201s
            _ca201s._log("intent_selected", True, stage=stage,
                         selected="sell_outsider",
                         detail={"name": slot.unit.name
                                 if slot.unit else None,
                                 "slot": slot.zone + str(slot.index)},
                         intents=["sell_outsider"],
                         suppressed=list(_arb.DOWNSTREAM_KINDS[2:]),
                         notes=_equip_notes)
            log.debug(f"{stage}备战席的{slot.unit.name}不在阵容内，出售腾出备战位")
            # §330 腾格子工具 sell_unneeded：删原生 _sell_for_space，
            # 执行走自定义原子 sell_card（姓名复核+新鲜帧验证）。
            from custom.core.coin_actions import sell_card as _sell330
            _sell_box = {}

            def _do_sell330():
                _f, _ok = _sell330(game, frame, board, slot)
                _sell_box["ok"] = _ok
                return _f

            # §333 暂停根因修：sell_card 是复合执行器（内含
            # sell_open_detail 等子意图契约），再包 prepare 父
            # 意图必 intent_mutex_conflict（02:25:59 实锤）。
            # 复合执行器不包裹（_intent_call 注释原口径），
            # 子意图各自 status->执行->新鲜感知验证。
            frame = _do_sell330()
            if not _sell_box.get("ok"):
                _arb.mark_attempted(game, "sell_outsider", _arb_sig)
                try:
                    from custom.core import low_supervision as _fm518
                    if _fm518.enabled():
                        _sup518 = getattr(
                            game, "_low_supervision_sell_suppressed", None)
                        if _sup518 is None:
                            _sup518 = set()
                            game._low_supervision_sell_suppressed = _sup518
                        _sup518.add((
                            slot.unit.name if slot.unit else None,
                            slot.zone, slot.index))
                        _ca201s._log(
                            "low_supervision_sell_suppressed", True,
                            name=slot.unit.name if slot.unit else None,
                            slot=slot.zone + str(slot.index))
                except Exception:
                    pass
                _ca201s._log("slot_tool_noop", True, stage=stage,
                             tool="sell_unneeded",
                             name=slot.unit.name if slot.unit else None)
            if _page_name(frame) != _gs.PAGE_BOARD or frame.stage != stage:
                _machine.log_round(game, stage, frame, board,
                                   game.preparation_progress, note="sell_page")
                return frame
            shop_needed = True
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress, note="sell_for_space")
            _maybe_abandon(game, frame, hist_fn, stage)
            continue
        _machine.set_state(_PrepareMachine.DISASSEMBLE)
        if ((stage, "拆装") not in game.deferred_operations
                and not _arb.was_attempted(game, "disassemble",
                                           _arb_sig)):
            try:
                disassembled = _intent_call(
                    game, frame, "prepare", "disassemble_for_upgrade",
                    lambda: game._disassemble_for_upgrade(frame, board),
                    pages={_gs.PAGE_BOARD}, stage=stage,
                    detail={"stage": stage})
            except _Recoverable as error:
                disassembled = _intent_call(
                    game, frame, "prepare", "recover_disassemble",
                    lambda: game._recover_preparation(
                        stage, "拆装", error),
                    pages={_gs.PAGE_BOARD}, stage=stage,
                    detail={"stage": stage})
            if disassembled is not None:
                frame = disassembled
                if _page_name(frame) != _gs.PAGE_BOARD or frame.stage != stage:
                    _machine.log_round(game, stage, frame, board,
                                       game.preparation_progress, note="disassembly_page")
                    return frame
                _machine.log_round(game, stage, frame, board,
                                   game.preparation_progress, note="disassembly")
                _maybe_abandon(game, frame, hist_fn, stage)
                continue
            # §201 拆装段 no-op：记 attempted 签名回轮顶重算，
            # 不落穿 shop；同签名下轮生产者缺席、下一意图选中。
            _arb.mark_attempted(game, "disassemble", _arb_sig)
            from custom.core import coin_actions as _ca201x
            _ca201x._log("intent_noop", True, stage=stage,
                         selected="disassemble")
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress,
                               note="intent_noop_disassemble")
            continue
        price = frame.experience_cost
        # §332 删原生 has_merge_pair：elation 走全局要购买
        # 注册表 merge_ready，显式 log；其余 mode 沿原生分发。
        try:
            from custom.core.mode import strategy_name as _sn332
            if _sn332() == "qianxing_elation":
                from custom.strategies import qianxing_elation as _qe332
                can_merge = bool(board.lineup) and \
                    _qe332.has_merge_ready(board)
                from custom.core import coin_actions as _ca332
                _ca332._log("has_merge_ready_custom", True,
                            stage=stage, can_merge=bool(can_merge),
                            source="want_to_buy_registry",
                            native_deleted="strategy.has_merge_pair")
            else:
                can_merge = board.lineup and \
                    _strategy.has_merge_pair(board)
        except Exception as _exc332:
            from custom.core import coin_actions as _ca332e
            _ca332e._log("exception_swallowed", False, tag="[EXC]",
                         msg="[EXC]has_merge_ready_custom",
                         reason="has_merge_ready_custom", stage=stage,
                         error=repr(_exc332)[:200])
            raise
        # §320：备战全满带星标合并对可买自动合成（用户定性，
        # 推翻 §230）；腾位只为非合并新角色，shop_space(80)
        # 先于 shop(90)。
        _machine.set_state(_PrepareMachine.SHOP_SPACE)
        # §330 吃格子工具 refresh_shop/buy_person 前先腾格：
        # 删原生 _should_make_shop_space+_free_reward_slot 瀑布
        # （开箱→部署→买经验→disposable 卖人→BenchBlocked）。
        # 开箱已在轮顶自定义、部署段在前、一买升级在策略，
        # 本段只剩卖不需要的人一个腾格工具：候选走 custom
        # disposable_bench 出口（sell_candidates，保留要买的/
        # 够星的），执行 sell_card 原子。腾不出不暂停，商店门
        # 与刷新门按吃格延后处理（满席留球/不刷/拦非合并买）。
        _slot_cands = ()
        _slot_plan = None
        # §331 腾格有机会就跑：格子紧张（空位<2，含空位=1）
        # 即尝试腾，不再只为商店腾位、不限次数、不看金币/
        # shop_needed；被动入账触发名随 log。卖失败记
        # attempted 签名防活锁，棋盘变化后可重试。空位=1
        # 不是商店占格，是备战只剩 1 空位仍紧张、卖不需要
        # 的人补到 >=2（want_empty=2 旧口径由此推广）。
        if ((stage, "备战腾位") not in game.deferred_operations
                and not _arb.was_attempted(game, "slot_free_sell",
                                           _arb_sig)
                and board.lineup and board.front_count
                and len(board.empty_bench) < 2):
            _slot_cands = _strategy.disposable_bench(board)
            from custom.core.slot_tools import \
                plan_opportunistic_free as _plan331
            _slot_trigger = getattr(
                game, "_slot_passive_trigger", None) \
                or "opportunistic_tight"
            _slot_plan = _plan331(
                empty_bench=len(board.empty_bench),
                free_available=(("sell_unneeded",)
                                if _slot_cands else ()),
                trigger=_slot_trigger)
            from custom.core import coin_actions as _ca330
            _ca330._log("slot_tool_plan", True, stage=stage,
                        empty_bench=len(board.empty_bench),
                        trigger=_slot_trigger,
                        candidates=[s.unit.name for s in _slot_cands
                                    if s.unit],
                        plan=_slot_plan)
            if _slot_plan["action"] != "run_free":
                game._slot_passive_trigger = None
        if _slot_plan is not None \
                and _slot_plan["action"] == "run_free":
            game._slot_passive_trigger = None
            empty = len(board.empty_bench)
            _slot_target = _slot_cands[0]
            try:
                from custom.core.coin_actions import \
                    sell_card as _sell330b
                _sell_box2 = {}

                def _do_sell330b():
                    _f, _ok = _sell330b(game, frame, board,
                                        _slot_target)
                    _sell_box2["ok"] = _ok
                    return _f

                # §333 同上：复合 sell_card 不包父意图防 mutex。
                frame = _do_sell330b()
            except _Recoverable as error:
                frame = _intent_call(
                    game, frame, "prepare", "recover_shop_space",
                    lambda: game._recover_preparation(
                        stage, "备战腾位", error),
                    pages={_gs.PAGE_BOARD}, stage=stage,
                    detail={"stage": stage})
                if _page_name(frame) != _gs.PAGE_BOARD or frame.stage != stage:
                    _machine.log_round(game, stage, frame, board,
                                       game.preparation_progress, note="shop_space_recover_page")
                    return frame
                _machine.log_round(game, stage, frame, board,
                                   game.preparation_progress, note="shop_space_recover")
                continue
            if _page_name(frame) != _gs.PAGE_BOARD or frame.stage != stage:
                _machine.log_round(game, stage, frame, board,
                                   game.preparation_progress, note="shop_space_page")
                return frame
            if sum(not s.occupied and not s.blocked for s in frame.bench_slots()) > empty:
                shop_needed = True
                _machine.log_round(game, stage, frame, board,
                                   game.preparation_progress, note="shop_space")
                _maybe_abandon(game, frame, hist_fn, stage)
                continue
            # §331 腾位 no-op：记 attempted 签名防活锁，
            # 同棋盘不再重试，棋盘变化后新签名可再腾。
            _arb.mark_attempted(game, "slot_free_sell", _arb_sig)
            from custom.core import coin_actions as _ca201y
            _ca201y._log("intent_noop", True, stage=stage,
                         selected="shop_space")
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress,
                               note="intent_noop_shop_space")
            continue
        _machine.set_state(_PrepareMachine.SHOP)
        from custom.core import shop as _shop_mod
        # §109 商店 skip 原因 log：前置闸任一不过即记名（去重），
        # needs_visit 不过记 needs_visit_false——refresh 未按
        # 不再无 log 推断（2026-12-14 3-5 100 金出战案）。
        _skip_reason = _shop_mod.shop_gate_skip_reason(
            deferred=(stage, "商店") in game.deferred_operations,
            shop_needed=shop_needed, gold=board.gold,
            lineup=board.lineup,
            has_bench_space=board.has_bench_space,
            can_merge=can_merge,
            bench_full_blocked=(
                getattr(game, "_shop_bench_full_blocked", None)
                or (None,))[0] == stage
            and not board.empty_bench)
        # §112 shop_needed 每轮派生：pending 意图/catalog 未知
        # 在场即需要进店（局部变量不在 §111 注册表，暂停恢复
        # 靠 catalog_unknown=True 强制重访+此派生重算）。
        if _shop_mod.pending_intent(game, stage) is not None or \
                getattr(game, "_shop_catalog_unknown", False):
            shop_needed = True
        # §112 复评不得推翻未执行意图：shop_needed 历史旗为
        # False 但 pending 意图在案 → 意图复活重进店，log 在案。
        if _skip_reason == "shop_needed_false" and \
                (_pend := _shop_mod.pending_intent(game, stage)) is not None \
                and _pend.get("kind") != "refresh_blocked_unknown":
            _shop_mod._log(
                "shop_intent_revived", True, stage=stage,
                intent=_shop_mod.pending_intent(game, stage),
                gold=board.gold, refreshes=refreshes)
            shop_needed = True
            _skip_reason = None
        _needs_visit = False
        if _skip_reason is None:
            _needs_visit = _shop_mod.shop_needs_visit(
                game, board, refreshes, price)
            if not _needs_visit:
                _skip_reason = "needs_visit_false"
        if _skip_reason in ("bench_full_blocked_no_space",
                            "no_bench_space_no_merge"):
            # §266 商店门因满备战永久跳过本轮状态时，pending
            # 意图无执行者：清掉（log 在案），否则 guard
            # pending_shop_intent 每轮拦开战空转到 loop_cap。
            # 状态变化（腾位/换 stage）后 needs_visit 从
            # catalog 重新派生，不丢购买机会的判定权。
            _shop_mod.clear_pending_intent(
                game, "shop_gate_unexecutable:" + _skip_reason)
        if _skip_reason is not None:
            _shop_mod.log_shop_skip(
                game, stage=stage, reason=_skip_reason,
                gold=board.gold, shop_needed=shop_needed,
                has_bench_space=board.has_bench_space,
                can_merge=can_merge, refreshes=refreshes)
        if _skip_reason is None:
            from custom.core import coin_actions as _ca201h
            _ca201h._log("intent_selected", True, stage=stage,
                         selected="shop", intents=["shop"],
                         suppressed=["one_buy_level", "black_market"],
                         notes=_equip_notes)
            # §173 prepare 主动开店武装 prepare_opened 预期
            # （只认 normal/本 stage）：shop_step 把商店留开
            # 返回时来源门消费不暂停；自收回备战后下方清除。
            try:
                from custom.core.shop_status import arm_shop_expectation
                arm_shop_expectation(
                    game, _gs.SHOP_PROV_PREPARE_OPENED, stage=stage,
                    from_page=_gs.PAGE_BOARD, kinds=(_gs.SHOP_NORMAL,),
                    exact_stage=True)  # §365 落盘恢复只认同节点
            except Exception as _exc_arm:
                # §332 删原生改显式 log：预期武装失败不再静默吞。
                _shop_mod._log("exception_swallowed", False,
                               tag="[EXC]",
                               msg="[EXC]arm_shop_expectation",
                               reason="arm_shop_expectation",
                               stage=stage,
                               error=repr(_exc_arm)[:200])
            try:
                frame, refreshes, bought = _shop_mod.shop_step(
                    game, frame, board, refreshes, experience_price=price)
            except _Recoverable as error:
                # §133 吞异常必 log：pending 意图保留（press 前
                # 登记），shop_needed 下行由 pending 派生复活，
                # 不许 bought=False 推翻意图带钱出战。
                _shop_mod._log("exception_swallowed", False, tag="[EXC]",
                               msg="[EXC]prepare_shop_recoverable",
                               reason="prepare_shop_recoverable",
                               stage=stage, error=repr(error)[:200],
                               pending=_shop_mod.pending_intent(game, stage))
                # §480 recover 核对前先关中断框（ESC 自愈开的），
                # 新鲜帧再走原 _recover_preparation 核对。
                frame, _ld_closed = close_leave_dialog(
                    game, game._observe(), "shop_recover")
                frame = _intent_call(
                    game, frame, "prepare", "recover_shop",
                    lambda: game._recover_preparation(
                        stage, "商店", error),
                    stage=stage, detail={"stage": stage})
                _shop_mod.note_shop_recoverable(game, stage)
                bought = False
            if _page_name(frame) == _gs.PAGE_BOARD:
                # shop_step 自收回备战：prepare_opened 预期过期
                # 清除，防祝福之后来源不明商店。
                try:
                    from custom.core.shop_status import clear_shop_expectation
                    clear_shop_expectation(
                        game, source=_gs.SHOP_PROV_PREPARE_OPENED)
                except Exception:
                    pass
            if _page_name(frame) != _gs.PAGE_BOARD or frame.stage != stage:
                _machine.log_round(game, stage, frame, board,
                                   game.preparation_progress, note="shop_page")
                return frame
            _pend2 = _shop_mod.pending_intent(game, stage)
            shop_needed = bought or (_pend2 is not None and
                                     _pend2.get("kind") != "refresh_blocked_unknown")
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress, note="shop")
            _maybe_abandon(game, frame, hist_fn, stage)
            continue
        _machine.set_state(_PrepareMachine.ONE_BUY_LEVEL)
        # §341 买经验唯一路径（用户定性：买经验是傻逼设计，
        # 只给利息留钱）：备战席爆满且差一点升级才买一下
        # 腾格，farm 整批/部分批/probe 全删。判据/执行走
        # core/one_buy_level 原子路径（按 F 一次+新鲜帧核对）。
        from custom.core.one_buy_level import \
            one_buy_level_intent as _one_buy_intent
        from custom.core.mode import phantom_mode as _pm395
        if _pm395():
            from custom.core.one_buy_level import \
                phantom_exp_intent as _phantom_intent
            _one_buy = _phantom_intent(board, price, _ch1.state)
        else:
            _one_buy = _one_buy_intent(board, price)
        if ((stage, "经验") not in game.deferred_operations
                and _one_buy is not None
                and frame.find("购买经验", area=_ui.BOARD_XP)):
            from custom.core import coin_actions as _ca201e
            _ca201e._log("intent_selected", True, stage=stage,
                         selected="one_buy_level",
                         intents=["one_buy_level"],
                         suppressed=["black_market"],
                         notes=_equip_notes)
            try:
                if _pm395():
                    from custom.core.one_buy_level import \
                        buy_exp_once as _buy_one
                else:
                    from custom.core.one_buy_level import \
                        buy_one_level as _buy_one
                frame = _intent_call(
                    game, frame, "prepare", "buy_one_level",
                    lambda: _buy_one(game, frame, board, price,
                                     _one_buy),
                    pages={_gs.PAGE_BOARD}, stage=stage,
                    precondition=lambda s: bool(
                        frame.find("购买经验",
                                   area=_ui.BOARD_XP)),
                    detail={"stage": stage, "price": price})
            except _Recoverable as error:
                frame = _intent_call(
                    game, frame, "prepare", "recover_one_buy_level",
                    lambda: game._recover_preparation(
                        stage, "经验", error),
                    pages={_gs.PAGE_BOARD}, stage=stage,
                    detail={"stage": stage})
            if _page_name(frame) != _gs.PAGE_BOARD or frame.stage != stage:
                _machine.log_round(game, stage, frame, board,
                                   game.preparation_progress,
                                   note="one_buy_level_page")
                return frame
            shop_needed = (frame.capacity is not None and frame.capacity[1] != board.capacity
                           or board.exp is not None and frame.experience is not None
                           and frame.experience[1] != board.exp[1])
            if (frame.capacity is not None and board.capacity is not None and frame.capacity[1] > board.capacity
                    and (stage, "部署") in game.deferred_operations and game.held_deployment is None):
                # 升级后人口上限变大，暂缓的部署按新棋盘重新规划一次，备战席的角色可以补上。
                _machine.clear_deferred(game, stage, "部署", "level_up")
                log.info(f"{stage}人口上限提高到 {frame.capacity[1]}，重新规划上阵")
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress,
                               note="one_buy_level")
            _maybe_abandon(game, frame, hist_fn, stage)
            continue
        # §169 黑市主动开门意图（AST 展开：感知入口→判定→动作
        # →重感知）：每 stage 一次，prepare 商店/经验处理完、
        # 出战门前展开。入口标签不在=无黑市羁绊，正常出战；
        # 入口在场则主动点开走登记库 handler（未知/pending
        # 商品自有暂停）。聘用书票据关店开启时不记 done，
        # 开启卖掉后同 stage 可再展开。handler 返回后 continue
        # 回轮顶重读棋盘，不续旧 board 决策。
        from custom.core import black_market as _bm169
        _bm_done = getattr(game, "_black_market_done_stages", None)
        if _bm_done is None:
            _bm_done = game._black_market_done_stages = set()
        if stage not in _bm_done and _bm169.entry_point(frame) is not None:
            from custom.core import coin_actions as _ca201b
            _ca201b._log("intent_selected", True, stage=stage,
                         selected="black_market",
                         intents=["black_market"], suppressed=[],
                         notes=_equip_notes)
            from custom.core.special_shop import gate_special_shop
            gate_special_shop(game, frame, "black_market")
            # §349 条件购买上下文在备战帧采集（黑市帧场上被
            # 面板遮挡）：星徽秘典只在需要星徽时买，判定走
            # emblem_demand 纯函数，hooks 采集事实。
            from custom import hooks as _hk349
            _emblem_ctx = _hk349.emblem_needed_context(
                game, frame, board)
            _bm_frame = _bm169.open_black_market(game, frame)
            # §209 prepare 已知 stage 作 expected_stage：黑市帧/
            # 打开前帧 stage 读不到时兜底登记 layer，只填缺失。
            _bm_out = _bm169.handle_black_market(
                game, _bm_frame, hist_fn, expected_stage=stage,
                condition_context={"emblem_needed": _emblem_ctx,
                                   "hp": getattr(board, "hp", None)})
            if not getattr(game, "_black_market_close_for_ticket", False):
                _bm_done.add(stage)
            game._black_market_close_for_ticket = False
            frame = _bm_out
            if _page_name(frame) != _gs.PAGE_BOARD or frame.stage != stage:
                _machine.log_round(game, stage, frame, board,
                                   game.preparation_progress,
                                   note="black_market_page")
                return frame
            shop_needed = True
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress,
                               note="black_market_active")
            continue
        _machine.set_state(_PrepareMachine.GUARD)
        # §109 开战门入口 log：带金币/商店 skip 原因。
        # §201 GUARD 只在意图集为空时可达（装备组全派生为空 +
        # 下游生产者全缺席/attempted）；notes 说明未产意图
        # 原因，不静默放行。
        hist_fn("prepare:guard_enter", stage=stage, gold=board.gold,
                shop_needed=shop_needed, refreshes=refreshes,
                has_bench_space=board.has_bench_space,
                can_merge=can_merge, arbiter_intents=[],
                arbiter_notes=_equip_notes,
                last_shop_skip=getattr(game, "_last_shop_skip", None))
        # §112 出战前金币硬闸：未执行意图/金≥100 仍有花费意图
        # 不许开战，回循环执行；轮次耗尽在 loop_cap 处暂停。
        _guard_block = _shop_mod.guard_block_reason(
            game, board, experience_price=price)
        if _guard_block is not None:
            _shop_mod._log("guard_gold_block", False, stage=stage,
                           round=_round, **_guard_block)
            hist_fn("prepare:guard_block", stage=stage,
                    gold=board.gold, block=_guard_block)
            shop_needed = True
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress,
                               note="guard_gold_block")
            continue
        # §444 空位开战必须自带原因 log（1-9 Lv.7 场上6/7
        # 无 log 可查为何没人上场）：场上/备战席实名+容量+
        # bond_fill 缺口一并记，空位是无候选还是概率门下
        # 买经验解锁一眼可判，不静默放行。
        _field444 = [s.unit.name for s in board.slots
                     if s.zone in ("front", "back") and s.unit]
        if board.capacity is not None \
                and len(_field444) < board.capacity:
            from custom.core import coin_actions as _ca444
            _bf444 = None
            try:
                from custom.core.mode import phantom_mode as _pm444
                if _pm444():
                    from custom.core.gaps import phantom_bond_fill
                    _bf444 = phantom_bond_fill(board, _ch1.state)
            except Exception as _exc444:
                _bf444 = {"error": repr(_exc444)[:160]}
            _ca444._log(
                "guard_empty_field_slot", True, stage=stage,
                gold=board.gold, level=board.level,
                capacity=board.capacity, field=_field444,
                bench=[s.unit.name for s in board.slots
                       if s.zone == "bench" and s.unit],
                bond_fill=_bf444,
                last_shop_skip=getattr(
                    game, "_last_shop_skip", None))
        _machine.log_round(game, stage, frame, board,
                           game.preparation_progress, note="break_to_guard")
        break
    else:
        # 达到优化上限后仍可用已经核对的前台出战。先读取最后一次实际操作的结果。
        frame, board = game._read_board(frame)
        if board is None or board.stage != stage:
            _machine.set_state(_PrepareMachine.RETURN)
            _machine.log_round(game, stage, frame, board,
                               game.preparation_progress, note="loop_cap_read_failed")
            return frame
        # §112 loop_cap 仍有未执行意图/金币硬闸触发：暂停截图，
        # 恢复后清意图重读（§111），不带钱静默出战。
        # §201 loop_cap 时装备意图仍成立 = 意图无进展卡死，
        # pause 报卡在哪个意图。inventory 现读新鲜帧再派生，
        # 与仲裁轮同口径。
        from custom.core import arbiter as _arb_cap
        from custom.core import coin_actions as _ca_cap
        from custom.core.deployment import pending_move as _pm_cap
        from custom import hooks as _ch_cap
        _ch_cap.state.coin_inventory = [
            [n, k] for _p, n, k in _ca_cap.inventory_kinds(frame)]
        _cap_intents, _cap_notes = _arb_cap.derive_equipment_intents(
            board, _ch_cap.state, pending=_pm_cap(game))
        _cap_selected = _arb_cap.select_intent(_cap_intents)
        if _cap_selected is not None:
            from custom.core.pause import inspect_pause
            inspect_pause(
                "intent_stuck",
                game=game, stage=stage,
                selected=_cap_selected.kind,
                intent=_cap_selected.detail,
                intents=[i.kind for i in _cap_intents],
                notes=_cap_notes)
        from custom.core import shop as _shop_cap
        _cap_block = _shop_cap.guard_block_reason(game, board)
        if _cap_block is not None:
            _shop_cap._log("guard_gold_block", False, stage=stage,
                           round="loop_cap", **_cap_block)
            from custom.core.pause import inspect_pause
            # §266 _cap_block 自带 reason 键，与 inspect_pause
            # 形参 reason 撞名，展开即 TypeError 且在绑定时抛、
            # 函数体救不了：展开前改名 block_reason。
            _cap_detail = dict(_cap_block)
            _cap_detail["block_reason"] = _cap_detail.pop(
                "reason", None)
            inspect_pause("guard_gold_excess", game=game,
                           stage=stage, **_cap_detail)
        log.warning(f"{stage}备战优化达到上限，使用当前阵容")
        _machine.set_state(_PrepareMachine.RETURN)
        _machine.log_round(game, stage, frame, board,
                           game.preparation_progress, note="loop_cap")
        _machine.set_state(_PrepareMachine.GUARD)

    # §441 开战按钮点击前星徽闭环门：背包需求星徽未佩戴
    # 且计数有缺口暂停，不带星徽在包静默开战。
    from custom import hooks as _hk441
    frame = _hk441.emblem_battle_gate(game, frame, board)
    return _intent_call(
        game, frame, "prepare", "finish_preparation",
        lambda: game._finish_preparation(frame, board),
        pages={_gs.PAGE_BOARD}, stage=stage,
        detail={"stage": stage})


def halo_board_anchored(frame):
    """§328 备战光环态双锚:「备战阶段」+「选择主角」。

    光环未选时出战钮被「选择主角」替代,原生 page 判
    UNKNOWN;双锚同现才确知,单锚不认(防误路由)。"""
    try:
        # 详情面板开着时「选择主角」钮被盖住(01:48 实锤),
        # 右上「返回主角选择」仍可见,二者任一即可。
        # §375 live 双锚未命中 blind click 循环:截图
        # 「备战阶段/选择主角/返回主角选择」俱在,OCR
        # 任一漏读即全否。返回主角选择是光环棋盘独有
        # 标签,单独确知;halo_preview 同为确知信号。
        if frame.has("返回主角选择", contains=True):
            return True
        try:
            if frame.halo_preview():
                return True
        except Exception:
            pass
        return bool(frame.has("备战阶段", contains=True)
                    and frame.has("选择主角", contains=True))
    except Exception:
        return False


def _halo_shop_evidence(frame):
    """§492 光环重建前商店状态多源证据：shop_open 原始
    读数 / shop_kind（含收起标签补 normal）/ page /
    收起标签点。任一确知开着即须关店验证后才读前台；
    全无才认无商店。"""
    from custom.core.shop_status import (shop_collapse_hit,
                                         shop_kind)
    hit = shop_collapse_hit(frame)
    return {
        "shop_open": bool(getattr(frame, "shop_open", False)),
        "kind": shop_kind(frame),
        "page": _page_name(frame),
        "collapse": list(hit.point) if hit is not None else None,
    }


def _halo_shop_is_open(evidence):
    return bool(evidence["shop_open"] or evidence["kind"]
                or evidence["collapse"])


def _close_halo_shop_verified(game, frame, gated):
    """§492 关店后新鲜帧确知商店已关才返 ok。

    先过来源门（kind 确知时；同 episode 只 gate 一次，
    gated 跨轮传入，关店未生效重试不重 gate 误判
    unknown）+记 catalog，再关：shop_open 确知走原生
    _close_shop，只有收起标签证据走点该标签（感知点，
    非固定盲点）；新鲜帧证据仍在换另一法重试一次，
    两法都未关返 ok=False，调用方以
    shop_close_ineffective 暂停，与读盘 None 区分。"""
    from custom.core.coin_actions import _log
    stage = getattr(frame, "stage", None)
    evidence = _halo_shop_evidence(frame)
    if evidence["kind"] is not None and not gated:
        from custom.core.shop_status import gate_shop
        gate_shop(game, frame, where="stall_advance")
        gated = True
    try:
        from custom.core import shop as _shop492
        _shop492.cache_shop_frame(frame)
    except Exception:
        pass
    methods = []
    if evidence["shop_open"]:
        methods.append("native_close")
    if evidence["collapse"]:
        methods.append("collapse_click")
    if not methods:
        methods.append("native_close")
    for attempt, method in enumerate(methods[:2]):
        try:
            if method == "native_close":
                frame = game._close_shop(frame)
            else:
                from custom.core.special_shop import \
                    _click_custom
                _click_custom(tuple(evidence["collapse"]),
                              "halo_shop_collapse")
        except Exception as exc:
            _log("halo_shop_close_verify", False, stage=stage,
                 method=method, attempt=attempt,
                 error=repr(exc)[:160], evidence=evidence)
            if attempt + 1 >= len(methods[:2]):
                return frame, False, gated
            frame = game._observe()
            evidence = _halo_shop_evidence(frame)
            continue
        _sleep(0.8)
        frame = game._observe()
        evidence = _halo_shop_evidence(frame)
        ok = not _halo_shop_is_open(evidence)
        _log("halo_shop_close_verify", ok, stage=stage,
             method=method, attempt=attempt, evidence=evidence)
        if ok:
            return frame, True, gated
    return frame, False, gated


def advance_existing_team(game, hist=None):
    """§80-3 stall advance 接管：删原生 _advance_existing_team 后门
    （它直调原生 _prepare 全套、识别不全仍点出战）。

    路径：非 BOARD 原样返回；商店开着先收；无出战按钮走 custom
    prepare 一轮；部署挡出战走 custom prepare（§101 第三块原生
    default 团队簇已删，不再 deploy_only）；光环/选主角走
    _enter_halo；识别不全（卡位与容量都
    读不到）不点出战，记 stall_advance_blocked 并暂停巡查一次。
    """
    frame = game._observe()
    # §328:光环未选时备战页出战钮变「选择主角」,原生 page
    # 判 UNKNOWN,play_step 落 _expect 超时->recover blind
    # click 循环(01:43-01:46 实锤)。双锚「备战阶段」+
    # 「选择主角」确知即备战光环态,不认原生 page。
    anchored = halo_board_anchored(frame)
    if _page_name(frame) != _gs.PAGE_BOARD and not anchored:
        return frame
    if frame.shop_open and not anchored:
        # §492 光环态商店开着不走单发 stall_close_shop
        # 返回（关没关无验证、下一轮重撞），落下方光环
        # 分支关店验证循环。
        # §173 stall 路同过来源门（预期不暂停，unknown 暂停）。
        from custom.core.shop_status import gate_shop
        gate_shop(game, frame, where="stall_advance")
        # §381 关店前记 catalog（同 _route_shop）：2-7 光环态
        # 商店自开、知更鸟·晴歌带星标满席合并升 3 星，关店
        # 不记 catalog 则 prepare 重开前不知有鸟可买。
        try:
            from custom.core import shop as _shop381
            _shop381.cache_shop_frame(frame)
        except Exception:
            pass
        # §381 前置页是关店前的页：商店开着时 page=商店
        # （光环锚路由进 stall 路亦然），写 PAGE_BOARD 前置
        # 必挂 intent_precondition_fail（02:47:11 实锤，商店
        # 明明开着却暂停）。商店/备战双认，shop_open 谓词守门。
        return _intent_call(
            game, frame, "prepare", "stall_close_shop",
            lambda: game._close_shop(frame),
            pages={_gs.PAGE_SHOP, _gs.PAGE_BOARD},
            stage=getattr(frame, "stage", None),
            precondition=lambda s: bool(
                getattr(frame, "shop_open", False)),
            detail={"stage": getattr(frame, "stage", None),
                    "provenance_gate": "passed",
                    "anchored": anchored})
    fight = frame.board_advance
    if fight is None and not anchored:
        return prepare(game, frame, hist)
    if fight is not None and fight.text == "出战" \
            and game._deployment_blocks_fight(frame):
        return prepare(game, frame, hist)
    if anchored or fight.text == "选择主角" \
            or frame.halo_preview():
        # §404/§492 光环重建前先确知商店状态：多源证据
        # （shop_open/shop_kind/收起标签）任一确知开着先
        # 过来源门+记 catalog+关店，新鲜帧验证已关才读
        # 前台；读盘期间商店晚开（入口帧全无证据、读后
        # 帧证据出现，23:16:40 1-9 实锤）关店验证后
        # 重读，有界 3 轮。关店两法未生效与读盘 None
        # 分开报 error，不混同。
        board = None
        _gated492 = False
        _close_failed492 = False
        _evidence492 = _halo_shop_evidence(frame)
        for _cycle492 in range(3):
            if _halo_shop_is_open(_evidence492):
                frame, _closed492, _gated492 = \
                    _close_halo_shop_verified(
                        game, frame, _gated492)
                anchored = halo_board_anchored(frame)
                fight = frame.board_advance
                _evidence492 = _halo_shop_evidence(frame)
                if not _closed492:
                    _close_failed492 = True
                    break
            frame, board = _read_front_board(game, frame)
            if board is not None:
                break
            _evidence492 = _halo_shop_evidence(frame)
            if not _halo_shop_is_open(_evidence492):
                break
            from custom.core.coin_actions import _log as _log492
            _log492("halo_shop_late_open", True,
                    stage=getattr(frame, "stage", None),
                    cycle=_cycle492, evidence=_evidence492)
        if board is None and anchored:
            # §375 双锚确知光环态读盘失败：暂停拿证据，
            # 不回帧落 unknown blind click 循环。
            from custom.core.pause import inspect_pause
            inspect_pause(
                "halo_candidate_rebuild_fail", game=game,
                shop="halo",
                stage=getattr(frame, "stage", None),
                error=("shop_close_ineffective"
                       if _close_failed492
                       else "read_front_board_none"),
                shop_open=bool(getattr(frame, "shop_open", False)),
                shop_evidence=_evidence492,
                anchored=anchored,
                fight=getattr(fight, "text", None))
            return frame
        if board is not None:
            from custom import hooks as _hk441h
            frame = _hk441h.emblem_battle_gate(game, frame, board,
                                          purpose="halo")
        return _intent_call(
            game, frame, "prepare", "stall_enter_halo",
            lambda: game._enter_halo(frame, board),
            pages=None if anchored else {_gs.PAGE_BOARD},
            stage=getattr(frame, "stage", None),
            detail={"stage": getattr(frame, "stage", None),
                    "fight": getattr(fight, "text", None),
                    "anchored": anchored}) \
            if board is not None else frame
    # 识别不全 fail-closed：卡位读不到且容量读不到时不点出战。
    try:
        slots = frame.field_slots()
    except Exception:
        slots = ()
    try:
        capacity = frame.capacity
    except Exception:
        capacity = None
    # §112 stall 后门同过金币硬闸：未执行意图/金≥100 有花费
    # 意图改走 prepare，不直达出战。
    try:
        from custom.core import shop as _shop_adv
        _pend = _shop_adv.pending_intent(game, frame.stage)
        if _pend is not None and _pend.get("kind") != "refresh_blocked_unknown":
            _shop_adv._log("guard_gold_block", False, stage=frame.stage,
                           reason="pending_shop_intent_stall",
                           intent=_pend)
            return prepare(game, frame, hist)
        if frame.gold is not None and frame.gold >= 100:
            _f2, _b2 = game._read_board(frame)
            if _b2 is not None and _shop_adv.guard_block_reason(
                    game, _b2) is not None:
                return prepare(game, frame, hist)
    except Exception as exc:
        # §133b stall 后门硬闸异常不放行：log+回 prepare 重算。
        # §416 堆栈落 log（_open_shop 无参 TypeError 调用方定位）
        # + 同 stage 有界3次 inspect_pause，不死循环到误弃。
        import traceback as _tb416
        try:
            from custom.core import shop as _s133
            _s133._log("exception_swallowed", False, tag="[EXC]",
                       msg="[EXC]stall_guard",
                       reason="stall_guard", error=repr(exc)[:200],
                       traceback=_tb416.format_exc()[-1500:])
        except Exception:
            pass
        _counts = getattr(game, "_stall_guard_counts", None)
        if _counts is None:
            _counts = game._stall_guard_counts = {}
        _st = getattr(frame, "stage", None)
        _counts[_st] = _counts.get(_st, 0) + 1
        if _counts[_st] >= 3:
            _counts[_st] = 0
            from custom.core.pause import inspect_pause
            inspect_pause("stall_guard_loop", game=game, stage=_st,
                          error=repr(exc)[:200])
        # §480 stall 核对被中断框挡时先点 X 关，新鲜帧回
        # prepare 入口重新核对（入口同守卫，不死循环点）。
        frame, _ld_closed = close_leave_dialog(
            game, game._observe(), "stall_guard")
        return prepare(game, frame, hist)
    if not slots and capacity is None:
        from custom.core import coin_actions as _ca

        _ca._log("stall_advance_blocked", False, stage=frame.stage,
                 kind="unknown",
                 fight=getattr(fight, "text", None))
        _none_pause("stall_capacity", game=game, kind="unknown",
                       stage=frame.stage)
        return frame
    _f441, _b441 = game._read_board(frame)
    if _b441 is None:
        return prepare(game, frame, hist)
    frame = _f441
    from custom import hooks as _hk441a
    frame = _hk441a.emblem_battle_gate(game, frame, _b441)
    fight = frame.board_advance or fight
    return _intent_call(
        game, frame, "prepare", "advance_board",
        lambda: game._advance_board(frame, fight),
        pages={_gs.PAGE_BOARD},
        stage=getattr(frame, "stage", None),
        precondition=lambda s: fight is not None
        and (bool(slots) or capacity is not None),
        detail={"stage": getattr(frame, "stage", None),
                "fight": fight.text})
