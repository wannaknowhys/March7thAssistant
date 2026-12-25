"""custom 动作原语（R4 自 hooks 抽出）：每节点一次 / 悬停微拖 / 拖拽确认。

语义与抽取前 hooks 内联写法逐字对应：stage_once 的 mark 时机由调用方决定
（有的函数在前置条件全过后才标记），mark=False 只查不记。

swap_cover（覆盖拖拽对换，2026-11-30 用户令，校验清单 §四）：备战席人物
直接拖到已占用的场上人物身上，两格互换，不需要空备战格。场上前后台调整
（场上格 → 空的场上格）走现有上游 _move（can_move 允许 front→back /
back→front，destination_free 要求目标格空），不另写。

§179 迁移：hover_until/drag_action/swap_cover 改走
contracts.run_intent（前置门→act→sense→后置契约，互斥锁）。
drag 前置=当前 frame 上 available 非空（调用方构造 available
所依据的正是入口帧；入口即不可用属意图过期，不发输入
log+pause+抛，不再进 _action 空等 attempts）；act 只发输入
（上游 _action 的等待/重试/retry_after/track_control 口径在
staging 外，整段作 act）；sense 用 act 返回帧
frame_status/derive_game_state；后置=原 changed 谓词对 after
帧复核（调用方本就 changed(frame) 复读，谓词须幂等读帧）。
swap_cover 合法性硬门保持原 _fail（ActionUnready，不 pause），
其后整段拖拽作 swap 意图、内层 drag_action 显式 nested（父
后置 _swap_changed 包含子拖拽效果，属 contracts 允许的顺序
嵌套）；后置不符由 run_intent pause+抛，swap 仍 log+截图。
hover 是感知探针：谓词未命中是正常重试信号（两调用方都按
panel=None 下轮再试），后置契约=命中帧须满足 predicate、未
命中如实返 (None, wait)，不把正常未命中升级成 pause。
"""

import threading
import time

# §179 swap_cover 父意图 act 内展开 drag_action 子意图的显式
# nested 标记（线程本地：互斥冲突只发生在同线程重入，别的
# 线程的 drag 不得借此标记绕锁）。
_TLS = threading.local()


import contextlib


@contextlib.contextmanager
def nested_drag_scope():
    """§180 父意图 act 内展开 drag_action 子意图的显式 nested 标记。

    swap_cover 原地手写同一增减（§179）；财富宝钻父意图在
    core/intents.py，跨模块共用此 scope，语义不变：仅本线程
    深度内 drag_action 以 nested=True 进 run_intent，父意图
    后置契约须包含子意图效果。"""
    _TLS.nested_drag_depth = getattr(_TLS, "nested_drag_depth", 0) + 1
    try:
        yield
    finally:
        _TLS.nested_drag_depth -= 1


def _contracts():
    """取 contracts 模块（§179 唯一执行入口）。

    live 走 custom.core.contracts；离线直载本文件（custom 包为
    桩、无 contracts 子模块）时按同目录文件加载并登记进
    sys.modules，保证 execute/actions/pointer 共用同一把互斥锁。
    """
    import sys

    mod = sys.modules.get("custom.core.contracts")
    if mod is not None:
        return mod
    try:
        from custom.core import contracts as mod
        return mod
    except Exception:
        pass
    import importlib.util
    import os

    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "contracts.py")
    spec = importlib.util.spec_from_file_location(
        "custom.core.contracts", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["custom.core.contracts"] = mod
    spec.loader.exec_module(mod)
    return mod


def _status(contracts, game, frame, *, derive=False):
    """frame → status 快照（frame 本体 + page/stage）。

    derive=True 只在 sense 用：derive_game_state 不是纯函数
    （mode 配置读不到会 inspect_pause+截图，choice/hooks 上下
    文懒读），before 快照再 derive 一遍会把副作用翻倍且前置门
    只需 frame/page/stage/available。sense 按 §179 用 act 返回
    帧 derive 新 status。
    """
    page = getattr(frame, "page", None)
    return {"frame": frame,
            "page": getattr(page, "value", page),
            "stage": getattr(frame, "stage", None),
            "state": contracts.frame_status(game, frame)
            if derive else None}


def _mark12(mark):
    """卡面缩略图（12x12 int16）：SlotIdentity 缓存用，与 _move 同口径。"""
    import cv2
    import numpy as np

    return cv2.resize(mark, (12, 12)).astype(np.int16)


# 跨区（备战席↔场上）肖像分阈值：两排肖像尺寸不同（上游 deployed_copy 为
# 此用多尺度 0.96–1.20），live 实测跨区正确匹配 0.657–0.833、错卡基线
# ~0.25，0.55 干净分开且留有余量（同格同尺寸仍用上游 0.70）。
_PORTRAIT_CROSS_MIN = 0.55


def _read_stars(frame, slot):
    """读星级：先 separate_glow，None 时 plain 兜底（§105 口径翻转）。

    三样本（2026-12-14 bench4 暂停截图离线复算）：front0 二星 plain
    多算 3、glow 读 2；bench1 二星 plain 两星光晕合并面积 164>140
    读 None、glow 读 2；bench4 真珠一星 hover 上抬、星标只剩 sliver
    进 ROI，glow 面积 20<21 读 None、plain 读 1。plain 先行会把
    front0 的多算直接放行（读出非 None 不触发兜底），glow 先行只在
    glow 漏读时才轮到 plain，多算风险被关在 glow 读不出的格子里。
    旧实测同向：刚落位的备战席卡 plain 读 None、glow 读出正确星级
    （bench6 知更鸟 2 星）。
    glow 抛错不吞成 None：log 后 plain 兜底；plain 再抛错原样上抛
    （旧口径 plain 先行时其异常本就上抛，不降级成 None 放行）。
    """
    try:
        stars = frame.card_stars(slot, separate_glow=True)
    except Exception as exc:
        from custom.core import coin_actions as _ca
        _ca._log("read_stars_glow_fail", False, error=repr(exc))
        stars = None
    if stars is None:
        stars = frame.card_stars(slot)
    return stars

def stage_once(state, attr, stage, *, mark=True):
    """每节点至多一次（标量标志）：本节点已标记返回 True，否则（mark 时）标记并返回 False。"""
    if getattr(state, attr) == stage:
        return True
    if mark:
        setattr(state, attr, stage)
    return False


def stage_once_set(done, stage, *, mark=True):
    """每节点至多一次（集合标志，如已查看位面集合）。"""
    if stage in done:
        return True
    if mark:
        done.add(stage)
    return False


def hover_until(game, start, end, duration, predicate, waits=(1, 2, 4, 8), timeout=3):
    """悬停弹出：瞬移 move_mouse 不触发 hover，必须慢速微拖产生连续移动事件。

    按 waits 退避重试微拖+等待谓词帧；返回 (命中的帧或 None, 最后一次等待秒数)。
    Windows 操作默认 ≥500ms lag，永不 0 lag（2026-11-21 freerun 实锤）。
    """
    from module.automation import auto

    contracts = _contracts()
    result = {}

    def precondition(status):
        return (status.get("start") is not None
                and status.get("end") is not None
                and isinstance(duration, (int, float))
                and duration > 0
                and bool(waits) and callable(predicate))

    def act():
        # act 只发输入：退避微拖+等谓词帧（原循环逐字保留）。
        frame = None
        wait_s = waits[-1]
        for wait_s in waits:
            time.sleep(wait_s)
            game._dispatch_input(auto.drag_mouse, start, end, duration)
            frame = game._wait(predicate, timeout)
            if frame is not None:
                break
        result["frame"] = frame
        result["wait_s"] = wait_s
        return frame

    def sense():
        frame = result.get("frame")
        status = _status(contracts, game, frame, derive=True)
        status["wait_s"] = result.get("wait_s")
        return frame, status

    def postcondition(before, after):
        # 命中帧须满足原 predicate；未命中（frame None）是正常
        # 重试信号，如实返调用方，不 pause（见模块头 §179）。
        frame = after.get("frame")
        return frame is None or bool(predicate(frame))

    intent = contracts.Intent(
        "hover", "hover_until", precondition=precondition, act=act,
        sense=sense, postcondition=postcondition,
        detail={"start": list(start) if isinstance(start, (list, tuple))
                else start,
                "end": list(end) if isinstance(end, (list, tuple))
                else end,
                "duration": duration, "timeout": timeout})
    contracts.run_intent(
        intent,
        {"frame": None, "start": start, "end": end,
         "duration": duration},
        game=game)
    return result.get("frame"), result.get("wait_s", waits[-1])


def drag_action(game, frame, available, changed, message, *, seconds=8, attempts=1,
                send=None, **kwargs):
    """拖拽确认：available 给 (起点, 终点)，默认 send 走 game._drag，changed 确认生效。

    §179：走 run_intent。前置=入口 frame 上 available 非空，
    不符不发输入 log+pause+抛 IntentPreconditionError；act=
    上游 _action 整段（等待/重试口径在 staging 外），其异常
    原样上抛（调用方 recoverable/False 路径不变）；sense 用
    act 返回帧 derive status；后置=changed 对 after 帧复核，
    不符 pause+抛 IntentContractError。swap_cover 父意图内
    展开时显式 nested（见 _TLS 标记），其余嵌套被互斥拦。
    """
    if send is None:
        def send(f, start, end, *, mark_sent):
            return game._drag(f, start, end, mark_sent=mark_sent)

    contracts = _contracts()
    result = {}

    def precondition(status):
        entry = status.get("frame")
        if entry is None:
            return False
        points = available(entry)
        return points is not None and len(points) > 0

    def act():
        out = game._action(frame, available, send, changed, message,
                           seconds=seconds, attempts=attempts, **kwargs)
        result["frame"] = out
        return out

    def sense():
        after = result.get("frame")
        return after, _status(contracts, game, after, derive=True)

    def postcondition(before, after):
        after_frame = after.get("frame")
        return after_frame is not None and bool(changed(after_frame))

    intent = contracts.Intent(
        "drag", message, precondition=precondition, act=act,
        sense=sense, postcondition=postcondition,
        detail={"message": message, "seconds": seconds,
                "attempts": attempts,
                "action_kwargs": sorted(kwargs)})
    out, _after, _receipt = contracts.run_intent(
        intent, _status(contracts, game, frame), game=game,
        nested=bool(getattr(_TLS, "nested_drag_depth", 0)))
    return out


def _swap_available(frame, board, src, dst, src_mark, dst_mark):
    """swap_cover 的 available 谓词（模块级，供 live 测试直接调用）。

    两格仍是拖前的卡（上游 slot_portrait_matches，≥0.70；同格同尺寸，
    与 _move 拖前核对同口径），返回 (起点, 终点)；否则返回 None
    （_action 等待，不发拖拽）。
    """
    from tasks.weekly.currency_wars_ui import Page

    if frame.page != Page.BOARD or frame.stage != board.stage:
        return None
    if frame.capacity != (board.used, board.capacity):
        return None
    if not (frame.slot_occupied(src.point) and frame.slot_occupied(dst.point)):
        return None
    if not frame.slot_portrait_matches(src.point, src_mark):
        return None
    if not frame.slot_portrait_matches(dst.point, dst_mark):
        return None
    return src.point, dst.point


def _swap_changed(frame, board, src, dst, src_mark, dst_mark,
                  src_stars, dst_stars, src_name=None, dst_name=None):
    """swap_cover 的 changed 谓词（模块级，供 live 测试直接调用）。

    返回 (ok, stars_confirmed)：两格仍占用 + 人数不变 + 肖像交叉对上
    （上游 slot_portrait_score；跨区阈值 0.55，见 _PORTRAIT_CROSS_MIN）。
    星级两边都可读时须交叉对上（glow 先行、plain 兜底，§105）；
    星级不可读时，不同名靠肖像已足够（stars_confirmed=False，不拦），
    同名则无法区分是否互换（肖像相同），fail-closed 拒掉。
    """
    from tasks.weekly.currency_wars_ui import Page

    if frame.page != Page.BOARD or frame.stage != board.stage:
        return False, False
    if frame.capacity != (board.used, board.capacity):
        return False, False
    if not (frame.slot_occupied(src.point) and frame.slot_occupied(dst.point)):
        return False, False
    cross_src = frame.slot_portrait_score(dst.point, src_mark)
    cross_dst = frame.slot_portrait_score(src.point, dst_mark)
    if cross_src < _PORTRAIT_CROSS_MIN or cross_dst < _PORTRAIT_CROSS_MIN:
        return False, False
    s_src = _read_stars(frame, src)
    s_dst = _read_stars(frame, dst)
    if s_src is not None and s_dst is not None:
        if s_src == dst_stars and s_dst == src_stars:
            return True, True
        return False, False
    if src_name is not None and src_name == dst_name:
        return False, False
    return True, False


def swap_cover(game, frame, board, src, dst, *, seconds=8, attempts=3):
    """覆盖拖拽对换（用户 2026-11-30 提出的新原语；校验清单 §四）。

    把 src 格的角色直接拖到已占用的 dst 格身上，两格互换，不需要空备战格
    （spare）。不走上游 _move——_move 的 destination_free 要求目标格空，
    占用的目标格直接拒掉（CurrencyWarsActionUnready）。用 drag_action
    （game._drag，auto.drag_mouse 1.2s + 0.5s 收尾）+ 闭环验证。

    只支持备战席↔场上（任一方向）与场上↔场上（前/后互换，2026-11-30
    live 验证：front0↔back0 肖像交叉 0.853/0.834、恢复后与 before
    一致）；同区对换（前↔前、后↔后、备战席↔备战席）无意义，拒掉。
    场上前后台调整（场上格 → 空的场上格）走现有 _move（can_move 允许
    front→back/back→front，destination_free 要求目标格空；前场→空
    后场格 live 验证通过：front 2→1、back 1→2），不另写。

    前场人数守门（用户 2026-11-30 03:11 补正：前场 1–4 人）：对换不
    改变前场人数，上下限自动满足；棋盘已处无效状态（前场 0 或 >4）
    时拒掉，不从无效状态出发。改变前场人数的移动走 _move/can_move
    （前场→后台由 front_count > 1 守下限，上限由 4 个前场格 + 目标
    已占结构保证）。live 实测：游戏本身不拒绝拖走最后 1 名前场
    （前场可到 0、无提示、无自动补位），但 _finish_preparation 在
    出战时拦 front_count==0——下限是真实约束，只是 enforcement 点
    在出战守门而不在拖拽；故此处是策略侧守门，不是游戏规则复述。

    闭环验证（changed 谓词）：两格仍占用 + 人数不变 + 肖像交叉对上
    （上游 slot_portrait_score，跨区阈值 0.55——备战席↔场上肖像尺寸
    不同，live 实测跨区正确匹配 0.657–0.833、错卡基线 ~0.25；刚性
    12x12 像素差会因背景/上抬误拒，已弃用）+ 星级交叉对上（两边都
    可读时；glow 先行 plain 兜底（§105），刚落位的卡可能上
    抬；不同名时星级不可读不拦，只记 stars_confirmed=False，同名
    时星级不可读则 fail-closed）。成功返回更新后的 frame；失败记
    swap_cover（ok:false + 截图）后把 _action 的异常原样抛回（调用
    方按 CurrencyWarsRecoverable 走恢复路径）。

    成功后按 _move 同款交叉更新 slot_cache / moved_identities，使 loop
    下次 _read_board 不重开详情。光环保护：任一场上侧有已指派光环时
    拒掉（光环跟不跟人走未验证，fail-closed；场上↔场上时两格都查）。
    SPECIAL 角色拒掉（与 can_move 同口径）。
    """
    from tasks.weekly.currency_wars import CurrencyWarsActionUnready, SlotIdentity
    from tasks.weekly.currency_wars_ui import Page

    from custom.core.move_rules import SPECIAL

    try:
        from custom.core.coin_actions import _log as _coin_log
        from custom.core.coin_actions import _save_fail_shot
    except Exception:
        _coin_log = None
        _save_fail_shot = None

    src_name = src.unit.name if src.unit else None
    dst_name = dst.unit.name if dst.unit else None
    tag = f"{src.zone}{src.index}:{src_name}->{dst.zone}{dst.index}:{dst_name}"

    def _fail(reason, **extra):
        if _coin_log is not None:
            shot = _save_fail_shot("swap_cover_miss") if _save_fail_shot else None
            # §390 drag log 补坐标：拒拖/失败也要能看出源目标点位，
            # 不必回翻截图猜坐标时序。
            _coin_log("swap_cover", False, swap=tag, reason=reason,
                      src_point=list(src.point) if getattr(src, "point", None) else None,
                      dst_point=list(dst.point) if getattr(dst, "point", None) else None,
                      **({"shot": shot} if shot else {}), **extra)
        raise CurrencyWarsActionUnready(f"覆盖拖拽对换未执行（{tag}）：{reason}")

    # §84-6 未知占用格不拖拽（身份未确认，fail-closed）。
    if (src_name and src_name.startswith("未知占用")) or \
            (dst_name and dst_name.startswith("未知占用")):
        _fail("unknown_unit")
    # -- 合法性（fail-closed；与 can_move 同口径，唯独不要求目标格空）--
    zones = {src.zone, dst.zone}
    if zones not in ({"bench", "front"}, {"bench", "back"}, {"front", "back"}):
        _fail("zones_not_swappable")
    if not src.occupied or not dst.occupied or src.blocked or dst.blocked:
        _fail("slot_not_occupied_or_blocked")
    if src.unit is None or dst.unit is None:
        _fail("slot_no_unit")
    if src_name in SPECIAL or dst_name in SPECIAL:
        _fail("special_unit")
    # 前场人数 1–4 守门（见 docstring）：对换不改变前场人数，此处只
    # 拦已处无效状态的棋盘。front_count 取不到时也拒掉（fail-closed）。
    front_n = getattr(board, "front_count", None)
    if front_n is None:
        slots = getattr(board, "slots", None)
        if slots is not None:
            front_n = sum(1 for s in slots
                          if s.zone == "front" and s.occupied)
    if front_n is None or not 1 <= front_n <= 4:
        _fail("front_count_out_of_range", front_count=front_n)
    if frame.page != Page.BOARD or frame.stage != board.stage:
        _fail("not_board_page")
    # 光环：任一场上侧（前/后）有已指派光环都拒掉；备战席↔场上时只
    # 查场上那格，场上↔场上时两格都查（光环跟不跟人走未验证）。
    try:
        halo = any(slot.zone in ("front", "back")
                   and frame.assigned_halo(slot.point)
                   for slot in (src, dst))
    except Exception:
        _fail("halo_check_error")
    if halo:
        _fail("field_side_has_halo")
    src_mark = frame.slot_mark(src.point)
    dst_mark = frame.slot_mark(dst.point)
    src_mark12 = _mark12(src_mark)
    dst_mark12 = _mark12(dst_mark)
    src_stars = src.unit.stars
    dst_stars = dst.unit.stars

    def available(f):
        return _swap_available(f, board, src, dst, src_mark, dst_mark)

    def changed(f):
        ok, _ = _swap_changed(f, board, src, dst, src_mark, dst_mark,
                              src_stars, dst_stars, src_name, dst_name)
        return ok

    # §179：合法性硬门（上）保持原 _fail；其后整段作 swap 意图
    # 走 run_intent，前置=入口帧 available 非空（page/stage/
    # capacity/双占/肖像，_swap_available 全集），act=drag_action
    # 子意图（显式 nested，父后置包含子效果），sense 用 act
    # 返回帧 derive status，后置=_swap_changed 对 after 帧
    # （原拖后复核，stars_confirmed 由此捕获）。前置/契约不符
    # run_intent log+pause+抛，此处仍记 swap_cover ok:false+
    # 截图后原样上抛（契约不符 reason 沿用 changed_false_after_drag）。
    contracts = _contracts()
    result = {}

    def precondition(status):
        entry = status.get("frame")
        if entry is None:
            return False
        points = available(entry)
        return points is not None and len(points) > 0

    def act():
        _TLS.nested_drag_depth = \
            getattr(_TLS, "nested_drag_depth", 0) + 1
        try:
            out = drag_action(game, frame, available, changed,
                              f"覆盖拖拽对换未确认（{tag}）",
                              seconds=seconds, attempts=attempts)
        finally:
            _TLS.nested_drag_depth -= 1
        result["frame"] = out
        return out

    def sense():
        after = result.get("frame")
        return after, _status(contracts, game, after, derive=True)

    def postcondition(before, after):
        after_frame = after.get("frame")
        if after_frame is None:
            return False
        ok, stars_confirmed = _swap_changed(
            after_frame, board, src, dst, src_mark, dst_mark,
            src_stars, dst_stars, src_name, dst_name)
        result["stars_confirmed"] = stars_confirmed
        return ok

    intent = contracts.Intent(
        "swap_cover", tag, precondition=precondition, act=act,
        sense=sense, postcondition=postcondition,
        detail={"swap": tag, "seconds": seconds,
                "attempts": attempts})
    try:
        frame, _after, _receipt = contracts.run_intent(
            intent, _status(contracts, game, frame), game=game)
    except Exception as exc:
        if _coin_log is not None:
            shot = _save_fail_shot("swap_cover_miss") if _save_fail_shot else None
            reason = ("changed_false_after_drag"
                      if "intent_contract_fail" in str(exc)
                      else type(exc).__name__)
            _coin_log("swap_cover", False, swap=tag,
                      reason=reason, error=repr(exc)[:200],
                      src_point=list(src.point) if getattr(src, "point", None) else None,
                      dst_point=list(dst.point) if getattr(dst, "point", None) else None,
                      **({"shot": shot} if shot else {}))
        raise
    stars_confirmed = result.get("stars_confirmed", False)
    # -- 成功：按 _move 同款交叉更新姓名缓存（两格互换），下次读盘不重开详情 --
    try:
        entry_src = SlotIdentity(dst_mark12, dst_name, dst.unit.output,
                                 frame.slot_mark(src.point).copy())
        entry_dst = SlotIdentity(src_mark12, src_name, src.unit.output,
                                 frame.slot_mark(dst.point).copy())
        game.slot_cache[(src.zone, src.index)] = entry_src
        game.slot_cache[(dst.zone, dst.index)] = entry_dst
        game.moved_identities[(src.zone, src.index)] = (board.stage, entry_src)
        game.moved_identities[(dst.zone, dst.index)] = (board.stage, entry_dst)
    except Exception:
        pass
    if _coin_log is not None:
        _coin_log("swap_cover", True, swap=tag,
                  stars_confirmed=stars_confirmed,
                  src_point=list(src.point) if getattr(src, "point", None) else None,
                  dst_point=list(dst.point) if getattr(dst, "point", None) else None,
                  src_stars=src_stars, dst_stars=dst_stars)
    return frame
