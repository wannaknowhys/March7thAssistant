"""§163 非预期商店暂停 + §173 商店 provenance（UI status 收口）。

用户 2026-12-15 15:27 定：一切非预期商店，原来点掉的改成暂停，
然后一步步全收进 UI status。17:23 首样本（命中局长线利好
1-2 普通商店自开、真珠在店）后用户 17:27 定：打完之后预期
商店可能开启，还可能是特殊商店等等——游戏自发的 UI status
流动要加入预期转场，不是异常。

口径（§173）：
- provenance 不从当前帧猜。转场节点（战斗/节点结算/节点选择/
  节点说明/事件节点）完成时 arm_shop_expectation 在 game 上
  武装一次性预期：之后出现的商店（普通/限时/开拓/黑市/装备
  推荐五种全含，特殊商店同口径）种类+stage（武装 stage 或
  紧邻下一节点）匹配即预期来源，gate_shop 消费预期、记
  shop_expected log、不暂停，走各商店既有处理（普通记
  catalog 收店回 prepare 决策、限时等待、开拓 0 代币直买/
  目录态仍暂停定性、黑市登记库、装备关闭）。预期只免
  「来源未知」暂停，不改任何购买口径。
- prepare 主动开店（shop_step）武装 prepare_opened（只认
  normal、只认本 stage），shop_step 自收后 prepare 清预期；
  它把商店留开返回时 gate 消费不暂停。
- 无匹配预期（重启接管落在商店、误点开、弹层串、stage 跳变
  对不上）provenance=unknown，维持 §163：inspect_pause 留
  现场，恢复后才继续旧动作。预期一次性消费，第二个商店
  无新转场武装照样暂停；预期跨 UNKNOWN/CONFLICT 过渡帧
  保留（17:23 实锤链：战斗→过渡帧×2→商店），prepare 轮
  完成无商店则过期清除（play_step 转场后处理）。
- 预期是派生意图：reset.clear_intents 清内存（暂停恢复后
  商店来源重新判定）。§363 转场武装的待消费预期另随
  §352 context_snapshot 落盘（§365 prepare_opened
  exact_stage 同节点一并落盘）：
  武装写、消费/过期清；重启/恢复后内存预期缺失时先读
  落盘预期，过同局验证（关卡>=记录、人员/装备一致率
  >=75%）且与当前商店 kind/stage 匹配才恢复一次性预期
  并 log，任一不过仍 unknown 暂停，不无条件认领已开
  商店（19:29 auto_after_recruit 重启丢失实锤）。
- 商店种类/provenance 词表在 game_state，UIState.shop /
  shop_provenance 每轮 derive 填（peek 不消费）。本模块做
  武装/消费/暂停门，不做感知。
"""

import time as _time

from custom.core import game_state as _gs

# §481 窄预期墙钟存活窗：商店自开延迟是动画墙钟
# （实测结算武装后约 10s 才开店），prepare 空转轮速
# 任意（收奖励+emblem none 一轮约 4s），只数轮数会
# 在开店前耗尽。exact stage+只认 normal 的一次性窄
# 预期在窗内备战轮不耗尽，超窗且轮数耗尽才过期。
NARROW_SURVIVE_WINDOW_SEC = 30.0
NARROW_SURVIVE_SOURCES = frozenset({
    _gs.SHOP_PROV_AUTO_AFTER_PLANE_TRANSITION,
    _gs.SHOP_PROV_AUTO_AFTER_RECRUIT,
    _gs.SHOP_PROV_AUTO_AFTER_BATTLE_RESULT,
    _gs.SHOP_PROV_AUTO_AFTER_REVEAL,
})


def _page_name(frame):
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
    return getattr(page, "value", None) or str(page)


# §492 普通商店面板「收起」标签区（restart_machine
# _is_shop 同几何）：面板开着时右下金币框下恒有「收起」，
# 关着时该区无此标签（截图 2026-12-23 23:16:40 1-9
# 裁片核实，标签中心约 (1620,978) 在区内）。
SHOP_COLLAPSE_AREA = (1548, 945, 1696, 1012)


def shop_collapse_hit(frame):
    """「收起」标签命中（普通商店面板开着的独立证据）。

    只在备战/未知页查：特殊商店页名已定种类，不必多读；
    战斗/选择等页该区不是商店开关，不认。find 异常返
    None（证据缺席，不猜开/关）。"""
    if frame is None:
        return None
    if _page_name(frame) not in (_gs.PAGE_BOARD,
                                 _gs.PAGE_UNKNOWN, None):
        return None
    try:
        return frame.find("收起", area=SHOP_COLLAPSE_AREA)
    except Exception:
        return None


def shop_kind(frame):
    """当前帧商店种类（game_state.shop_kind_for 同口径）。

    §492：shop_open 漏读（面板开启动画中/感知闪烁，
    23:16:28 1-9 入口帧 shop_open=False、page=备战，
    kind=None 致 §404 关店分支未进，读前台被面板盖
    None 暂停，pause 帧 shop_open 已 True）时，「收起」
    标签是面板开着的独立确知证据，补 normal；三路全无
    才 None，不猜。"""
    page = _page_name(frame)
    try:
        raw = getattr(frame, "shop_open", None)
    except Exception:
        raw = None
    shop_open = raw if isinstance(raw, bool) else None
    kind = _gs.shop_kind_for(page, shop_open)
    if kind is None and shop_collapse_hit(frame) is not None:
        return _gs.SHOP_NORMAL
    return kind


# 转场节点页 -> provenance source。节点完成（路由返回）即武装：
# 游戏可能在转场后自开普通或特殊商店，也可能直接回备战
# （预期过期清除）或先经选择/事件节点（新节点完成重新武装）。
TRANSITION_SOURCE_BY_PAGE = {
    _gs.PAGE_BATTLE: _gs.SHOP_PROV_AUTO_AFTER_BATTLE,
    _gs.PAGE_NODE_RESULT: _gs.SHOP_PROV_AUTO_AFTER_NODE_RESULT,
    _gs.PAGE_CHOICE: _gs.SHOP_PROV_AUTO_AFTER_CHOICE,
    _gs.PAGE_REVEAL: _gs.SHOP_PROV_AUTO_AFTER_REVEAL,
    _gs.PAGE_TREASURY: _gs.SHOP_PROV_AUTO_AFTER_EVENT,
    _gs.PAGE_DANCE: _gs.SHOP_PROV_AUTO_AFTER_EVENT,
    _gs.PAGE_RANGER: _gs.SHOP_PROV_AUTO_AFTER_EVENT,
    _gs.PAGE_SVAROG_MODIFICATION: _gs.SHOP_PROV_AUTO_AFTER_EVENT,
    _gs.PAGE_DRAGON_CLEANSE: _gs.SHOP_PROV_AUTO_AFTER_EVENT,
    _gs.PAGE_GARDEN: _gs.SHOP_PROV_AUTO_AFTER_EVENT,
    _gs.PAGE_HACK: _gs.SHOP_PROV_AUTO_AFTER_EVENT,
    _gs.PAGE_TEA: _gs.SHOP_PROV_AUTO_AFTER_EVENT,
    _gs.PAGE_HALO: _gs.SHOP_PROV_AUTO_AFTER_EVENT,
    _gs.PAGE_HALO_MENTOR: _gs.SHOP_PROV_AUTO_AFTER_EVENT,
    _gs.PAGE_HALO_REPLACE: _gs.SHOP_PROV_AUTO_AFTER_EVENT,
}


# §363 落盘预期来源集：转场自发 + 黑市关店露出。
# §365 prepare 主动开店一并落盘（20:00:14 prepare 开店
# 后重启接管落在已开普通商店，prepare_opened 未落盘致
# 20:00:25 unknown 暂停实锤）：恢复窄口径不变——同局
# 验证通过 + 只认 normal + exact_stage 同节点，任一
# 不过照旧 unknown 暂停；消费/回备战清除同步清落盘。
PERSIST_SOURCES = frozenset({
    _gs.SHOP_PROV_AUTO_AFTER_BATTLE,
    _gs.SHOP_PROV_AUTO_AFTER_NODE_RESULT,
    _gs.SHOP_PROV_AUTO_AFTER_CHOICE,
    _gs.SHOP_PROV_AUTO_AFTER_REVEAL,
    _gs.SHOP_PROV_AUTO_AFTER_EVENT,
    _gs.SHOP_PROV_AUTO_AFTER_PLANE_TRANSITION,
    _gs.SHOP_PROV_AUTO_AFTER_RECRUIT,
    _gs.SHOP_PROV_AUTO_AFTER_BATTLE_RESULT,
    _gs.SHOP_PROV_BLACK_MARKET_CLOSE_REVEAL,
    _gs.SHOP_PROV_PREPARE_OPENED,
})


def _persist(exp):
    """§404 武装即落盘结果必回传：成功 True/失败 False，
    异常不再静默吞（18:52 重启无 restored 且无 rejected
    记录，落盘/恢复哪步断的无从定性）。"""
    try:
        from custom.core import context_snapshot as _cs
        if exp is not None and exp.get("source") in PERSIST_SOURCES:
            ok = bool(_cs.persist_shop_expectation(exp))
            if not ok:
                _log("shop_expectation_persist_failed", False,
                     provenance=exp.get("source"),
                     stage=exp.get("stage"))
            return ok
        _cs.clear_persisted_shop_expectation()
        return True
    except Exception as exc:
        _log("shop_expectation_persist_failed", False,
             provenance=(exp or {}).get("source"),
             stage=(exp or {}).get("stage"),
             error=repr(exc)[:160])
        return False


def arm_shop_expectation(game, source, stage=None, from_page=None,
                         kinds=None, exact_stage=False,
                         survive_board_rounds=0, from_stage=None):
    """武装一次性商店预期（覆盖旧预期：最近转场才是来源）。
    exact_stage（§189 层叠露出）只认同 stage，见 game_state。
    survive_board_rounds（§335 位面转场延迟开店）：备战一轮
    无商店时不立即过期，计数递减保留，耗尽下一轮清除。
    §363 转场来源同步落盘待消费预期，非落盘来源清旧落盘。"""
    if game is None:
        return None
    exp = {
        "source": source,
        "stage": stage,
        "from_page": from_page,
        "kinds": frozenset(kinds) if kinds else _gs.SHOP_KINDS,
        "exact_stage": bool(exact_stage),
        "survive_board_rounds": int(survive_board_rounds or 0),
        "armed_at": _time.time(),
    }
    try:
        game._shop_expectation = exp
    except Exception:
        return None
    persisted = _persist(exp)
    # §394 武装必 log：区分从未武装 vs 武装后过期/被覆盖。
    # §404 persisted 入 log：武装即落盘是否成功当场可查。
    _log("shop_expectation_armed", True, provenance=source,
         stage=stage, from_page=from_page, from_stage=from_stage,
         kinds=sorted(exp["kinds"]), exact_stage=exp["exact_stage"],
         survive_board_rounds=exp["survive_board_rounds"],
         persisted=persisted)
    return exp


def arm_shop_after_recruit(game, base_stage=None, out_stage=None):
    """§362/§453/§496 招募确认完成窄预期单点武装。

    补给选人确认即跨下一节点、游戏自开普通商店：只认
    下一节点 normal、exact stage、多活一轮备战，覆盖
    招募节点上旧的 battle_result 等预期（最近转场才是
    来源）。base 是招募节点 stage（board/招募帧），
    target=next_stage(base)；base 读不到时只认返回帧
    已推进的 out_stage 本身，不反推招募节点；两处都无
    不武装并 log 失败（fail-closed，unknown 门不放宽）。

    §496：武装点收在 handle_recruit 确认关闭处单点——
    此前只 ChoiceMachine 路径武装，prepare HOOKS 内
    strategy cycle_step 守卫直调 handle_recruit 绕过
    （2026-12-24 00:56:47 1-5 招募选海瑟音确认转
    1-6，旧 battle_result exact 1-5 被 1-6 备战轮
    过期 age12.8 窗内，1-6 商店自开 unknown 暂停）。"""
    target = _gs.next_stage(base_stage)
    if target is None and out_stage is not None:
        target = out_stage
    if target is None:
        _log("shop_expectation_arm_failed", False,
             provenance=_gs.SHOP_PROV_AUTO_AFTER_RECRUIT,
             reason="stage_unread", base_stage=base_stage,
             out_stage=out_stage)
        return None
    return arm_shop_expectation(
        game, _gs.SHOP_PROV_AUTO_AFTER_RECRUIT,
        stage=target, from_page=_gs.PAGE_CHOICE,
        from_stage=base_stage, kinds={_gs.SHOP_NORMAL},
        exact_stage=True, survive_board_rounds=1)


def clear_shop_expectation(game, source=None):
    """清预期；source 给定时只清同来源（prepare 自收不误清
    转场预期）。§363 同步清落盘待消费预期（同 source
    过滤）；内存已空但落盘残留时也清。返内存是否清掉。"""
    if game is None:
        return False
    exp = getattr(game, "_shop_expectation", None)
    cleared = False
    if isinstance(exp, dict) and (
            source is None or exp.get("source") == source):
        try:
            game._shop_expectation = None
            cleared = True
        except Exception:
            return False
    try:
        from custom.core import context_snapshot as _cs
        _cs.clear_persisted_shop_expectation(source=source)
    except Exception:
        pass
    return cleared


def _collect_board_for_restore(game, frame):
    """§404 重启落在已开商店、人员/装备未读到时先采集再判：
    _read_board 现读棋盘人员 + inventory_kinds 扫背包装备
    名填 state.coin_inventory。采集失败只 log 不猜，返
    (personnel_n, equipment_n)。"""
    personnel_n = equipment_n = 0
    try:
        from custom import hooks as _hk
        from custom.core import context_snapshot as _cs
        if frame is not None and getattr(game, "_read_board", None):
            try:
                _f, board = game._read_board(frame)
                if board is not None and _cs.personnel_of(board):
                    game.last_board = board
            except Exception as exc:
                _log("shop_expectation_restore_collect", False,
                     part="board", error=repr(exc)[:160])
        if frame is not None:
            try:
                from custom.core import coin_actions as _ca
                inv = _ca.inventory_kinds(frame)
                if inv:
                    _hk.state.coin_inventory = [
                        [n, k] for _p, n, k in inv]
            except Exception as exc:
                _log("shop_expectation_restore_collect", False,
                     part="inventory", error=repr(exc)[:160])
        personnel_n = len(_cs.personnel_of(
            getattr(game, "last_board", None)))
        equipment_n = len(_cs.equipment_of(_hk.state))
    except Exception as exc:
        _log("shop_expectation_restore_collect", False,
             part="outer", error=repr(exc)[:160])
    _log("shop_expectation_restore_collect",
         personnel_n > 0 or equipment_n > 0,
         personnel_n=personnel_n, equipment_n=equipment_n)
    return personnel_n, equipment_n


def try_restore_shop_expectation(game, stage, kind=None,
                                 frame=None):
    """§363 内存预期缺失时尝试从落盘恢复一次性预期。

    同局验证（关卡>=记录、人员/装备一致率>=75%，当前
    人员读 game.last_board、装备读 hooks.state 账）通过，
    且 kind 给定时预期与当前商店 kind/stage 匹配，才装回
    game._shop_expectation 并 log shop_expectation_restored。
    §404：失败原因全 log（含无落盘/异常，此前静默返 None
    致 18:52 无从定性）；人员/装备未读到先采集棋盘再判；
    验证确证不符清落盘，采集后仍未读到保留落盘，本轮
    仍返 None 走 unknown 暂停，exact 门不放宽。"""
    if game is None or isinstance(
            getattr(game, "_shop_expectation", None), dict):
        return None
    try:
        from custom import hooks as _hk
        from custom.core import context_snapshot as _cs
        exp, detail = _cs.load_verified_shop_expectation(
            stage, getattr(game, "last_board", None), _hk.state)
        if exp is None and detail.get("reason") not in (
                "no_persisted_expectation",
                "snapshot_missing_or_bad") and (
                not detail.get("current_personnel_n")
                or not detail.get("current_equipment_n")):
            _collect_board_for_restore(game, frame)
            exp, detail = _cs.load_verified_shop_expectation(
                stage, getattr(game, "last_board", None),
                _hk.state)
            detail["collected"] = True
            if exp is None and kind == "normal" \
                    and frame is not None and (
                    not detail.get("current_personnel_n")
                    or not detail.get("current_equipment_n")):
                # §425 重启落在已开普通商店（13:06:01 2-5
                # prepare_opened 落盘 exact stage/kind 全对，
                # _read_board 在商店帧超时「备战页未能确认
                # 部署人数」、人员/装备采到 0/0 误判
                # personnel_mismatch）：商店面板遮挡下棋盘
                # 本就读不齐，采集前提不成立。关店露棋盘
                # 采集同局验证集、再重开回原场景判恢复；
                # 验证不过照旧 unknown 暂停，exact 门不放宽。
                _board_frame = None
                try:
                    _board_frame = game._close_shop(frame)
                except Exception as exc:
                    _log("shop_expectation_restore_close", False,
                         stage=stage, error=repr(exc)[:160])
                if _board_frame is not None:
                    _log("shop_expectation_restore_close", True,
                         stage=stage,
                         page=_page_name(_board_frame))
                    _collect_board_for_restore(
                        game, _board_frame)
                    exp, detail = \
                        _cs.load_verified_shop_expectation(
                            stage,
                            getattr(game, "last_board", None),
                            _hk.state)
                    detail["collected"] = True
                    detail["close_collect"] = True
                    try:
                        from custom.core.shop import open_shop
                        _reopened = open_shop(
                            game, _board_frame)
                        _log("shop_expectation_restore_reopen",
                             _reopened is not None, stage=stage,
                             page=_page_name(_reopened))
                    except Exception as exc:
                        _log("shop_expectation_restore_reopen",
                             False, stage=stage,
                             error=repr(exc)[:160])
                        exp = None
                        detail["reason"] = "restore_reopen_failed"
            if exp is None and not detail.get(
                    "current_personnel_n"):
                # 人员 0 是未读到、不是确证不符：reason
                # 不许写 personnel_mismatch 误导定性。
                detail["collect_reason"] = detail.get("reason")
                detail["reason"] = "personnel_unread"
    except Exception as exc:
        _log("shop_expectation_restore_rejected", False,
             stage=stage, shop=kind, reason="restore_error",
             error=repr(exc)[:160])
        return None
    if exp is None:
        data_present = bool(detail.get("current_personnel_n")) \
            and bool(detail.get("current_equipment_n"))
        if data_present and detail.get("reason") not in (
                "no_persisted_expectation",):
            _persist(None)
        key = (stage, detail.get("reason"),
               detail.get("provenance"))
        if getattr(game, "_shop_expectation_restore_rejected",
                   None) != key:
            try:
                game._shop_expectation_restore_rejected = key
            except Exception:
                pass
            _log("shop_expectation_restore_rejected", False,
                 stage=stage, shop=kind, **detail)
        return None
    if kind is not None:
        import types as _types
        probe = _types.SimpleNamespace(_shop_expectation=exp)
        if _gs.shop_provenance_for(probe, kind, stage) \
                != exp["source"]:
            _persist(None)
            _log("shop_expectation_restore_rejected", False,
                 stage=stage, shop=kind,
                 reason="expectation_mismatch_current_shop",
                 **{k: v for k, v in detail.items()
                    if k != "reason"})
            return None
    try:
        game._shop_expectation = exp
    except Exception:
        return None
    _log("shop_expectation_restored", True, stage=stage,
         shop=kind, **detail)
    return exp


def expire_or_survive_board_round(game, stage=None):
    """备战一轮完成无商店：预期过期清除；§335 位面转场 /
    §362 招募完成窄预期未消费且 survive_board_rounds>0
    时递减保留一轮并显式 log，
    返 True。已消费/无计数照旧清除返 False。§363 内存
    预期缺失先试落盘恢复（备战轮人员已读齐，验证可过），
    恢复出的窄预期照常走 survive/过期，过期同步清落盘。"""
    if not isinstance(getattr(game, "_shop_expectation", None),
                      dict):
        try_restore_shop_expectation(game, stage)
    exp = getattr(game, "_shop_expectation", None)
    # §362 招募预期 stage 是下一节点，备战轮 stage 还是招募
    # 节点（2-3 武装 2-4）：同 stage 或下一节点即本预期都
    # 算对位；位面转场预期 stage 即备战 stage，同口径成立。
    _stage_aligned = (
        stage is not None
        and (exp.get("stage") == stage
             or exp.get("stage") == _gs.next_stage(stage))) \
        if isinstance(exp, dict) else False
    # §481 窄形状（exact stage+只认 normal）+墙钟窗：
    # 2026-12-23 16:05:52 武装 battle_result 1-4
    # survive=1，prepare 空转两轮（16:05:57 存活降 0、
    # 16:06:01 过期），商店 16:06:02 才自开 unknown
    # 暂停。轮数不是延迟的度量：窗内不耗尽，超窗且
    # 轮数耗尽才过期；armed_at 缺失（旧落盘）只认轮数。
    # reveal 窄预期（§432 survive=1）此前不在存活名单，
    # 同口径纳入；generic reveal 形状不符不存活。
    _armed_at = exp.get("armed_at") \
        if isinstance(exp, dict) else None
    _age = (_time.time() - _armed_at
            if isinstance(_armed_at, (int, float))
            and not isinstance(_armed_at, bool) else None)
    _within = _age is not None and \
        0 <= _age <= NARROW_SURVIVE_WINDOW_SEC
    _narrow = (
        isinstance(exp, dict)
        and exp.get("source") in NARROW_SURVIVE_SOURCES
        and bool(exp.get("exact_stage"))
        and set(exp.get("kinds") or ()) == {_gs.SHOP_NORMAL})
    if (_narrow and not exp.get("consumed")
            and (int(exp.get("survive_board_rounds") or 0) > 0
                 or _within)
            and _stage_aligned):
        if int(exp.get("survive_board_rounds") or 0) > 0:
            exp["survive_board_rounds"] = \
                int(exp["survive_board_rounds"]) - 1
        try:
            game._shop_expectation = exp
        except Exception:
            return False
        _persist(exp)
        _log("shop_expectation_survived_board", True, stage=stage,
             provenance=exp.get("source"),
             survive_board_rounds=exp["survive_board_rounds"],
             age_sec=round(_age, 1) if _age is not None else None,
             within_window=_within)
        return True
    if isinstance(exp, dict):
        _log("shop_expectation_expired", True, stage=stage,
             provenance=exp.get("source"),
             armed_stage=exp.get("stage"),
             consumed=bool(exp.get("consumed")),
             age_sec=round(_age, 1) if _age is not None else None)
    clear_shop_expectation(game)
    return False


def peek_provenance(game, frame):
    """当前帧商店 provenance（不消费）。无商店返 None。"""
    return _gs.shop_provenance_for(
        game, shop_kind(frame), getattr(frame, "stage", None))


def peek_provenance_and_stage(game, frame):
    """当前帧商店 (provenance, 预期 stage)（不消费）。

    §209：黑市页帧 stage 读不到（弹层盖住 stage 标签），
    转场预期里记着的 stage 是现成证据，路由层 peek 时
    一并取出传给 handler 登记 layer。provenance 为
    unknown/None（无匹配预期）时 stage 返 None——不借
    不匹配预期的 stage 冒充证据。"""
    provenance = peek_provenance(game, frame)
    if provenance is None or provenance == _gs.SHOP_PROV_UNKNOWN:
        return provenance, None
    exp = getattr(game, "_shop_expectation", None)
    stage = exp.get("stage") if isinstance(exp, dict) else None
    return provenance, stage


def _log(action, ok, **detail):
    try:
        from custom.core.coin_actions import _log as _coin_log
        _coin_log(action, ok, **detail)
    except Exception:
        pass


def gate_shop(game, frame, where):
    """商店来源门：预期来源消费预期+log 不暂停，返 provenance；
    来源 unknown 先暂停留现场（§163），恢复后返 unknown，
    调用方继续旧动作。where 标明撞见位置（play_step_route /
    prepare_shop_open / stall_advance / black_market_route /
    rail_route）。"""
    kind = shop_kind(frame)
    page = _page_name(frame)
    stage = getattr(frame, "stage", None)
    gold = getattr(frame, "gold", None)
    provenance = _gs.shop_provenance_for(game, kind, stage)
    if provenance == _gs.SHOP_PROV_UNKNOWN and stage is None:
        # §403 exact 窄预期已武装且 kind 命中、只是本帧
        # stage 漏读（18:42:07 武装 auto_after_battle_result
        # stage=2-5，18:42:10 商店帧 stage=None 判 unknown
        # 暂停，截图左上 2-5 清晰）：新鲜帧有界重读 stage，
        # 读到才重判 provenance；读不到/错 stage 照旧
        # unknown 暂停，exact 门不放宽、不借预期 stage。
        _exp = getattr(game, "_shop_expectation", None)
        if (isinstance(_exp, dict) and _exp.get("exact_stage")
                and _exp.get("stage")
                and kind in (_exp.get("kinds") or ())):
            _fresh_stage = None
            try:
                _fresh = game._wait(
                    lambda f: getattr(f, "stage", None)
                    is not None, 2)
                _fresh_stage = getattr(_fresh, "stage", None)
            except Exception:
                _fresh_stage = None
            _log("shop_expectation_stage_reread",
                 _fresh_stage is not None, where=where,
                 shop=kind, provenance=_exp.get("source"),
                 armed_stage=_exp.get("stage"),
                 fresh_stage=_fresh_stage)
            if _fresh_stage is not None:
                stage = _fresh_stage
                provenance = _gs.shop_provenance_for(
                    game, kind, stage)
    if provenance == _gs.SHOP_PROV_UNKNOWN:
        # §363 重启接管预期丢失：落盘预期过同局验证+当前
        # 商店匹配才恢复认领，不过照旧 unknown 暂停。
        if try_restore_shop_expectation(game, stage, kind=kind,
                                        frame=frame) is not None:
            provenance = _gs.shop_provenance_for(
                game, kind, stage)
    if provenance is not None and provenance != _gs.SHOP_PROV_UNKNOWN:
        exp = getattr(game, "_shop_expectation", None) or {}
        # §173 live 首样本修正（17:35 1-3）：gate 后收店未关/
        # 游戏重开，同一商店 episode 第二次撞见预期已消费会
        # 误判 unknown 暂停。预期不立即清：标记 consumed 只
        # log 一次，episode 内重复撞见同 provenance 放行，
        # 直到路由返回无商店帧（play_step._after_route）或
        # prepare 一轮无商店过期才清。
        if not exp.get("consumed"):
            exp["consumed"] = True
            try:
                game._shop_expectation = exp
            except Exception:
                pass
            _persist(None)
            _log("shop_expected", True, stage=stage, shop=kind, page=page,
                 where=where, gold=gold, provenance=provenance,
                 from_page=exp.get("from_page"),
                 from_stage=exp.get("stage"))
        return provenance
    return pause_unexpected_shop(game, frame, where=where)


def pause_unexpected_shop(game, frame, where, provenance=None):
    """来源未知商店暂停门：log + inspect_pause，恢复后返
    provenance（unknown）。restart_abandon 弃局途中撞店也走
    这里（预期不放行弃局路，provenance 只进 log 供样本聚合；
    预期同时清除，防弃局后残留预期祝福下一局商店）。"""
    kind = shop_kind(frame)
    page = _page_name(frame)
    stage = getattr(frame, "stage", None)
    gold = getattr(frame, "gold", None)
    if provenance is None:
        provenance = _gs.shop_provenance_for(game, kind, stage)
    if where == "restart_abandon":
        clear_shop_expectation(game)
    _log("unexpected_shop", False, stage=stage, shop=kind,
         page=page, where=where, gold=gold, provenance=provenance)
    from custom.core.pause import inspect_pause
    inspect_pause("unexpected_shop_inspect", game=game, stage=stage,
                   shop=kind, page=page, where=where, gold=gold,
                   provenance=provenance)
    return provenance


# ---- §189 UI 层叠 status：黑市顶层 / 底层商店 ----
# 2026-12-16 02:07、02:12 两次同型暂停：黑市处理完关店，
# 下一帧普通商店已展开，provenance=unknown 触发 §163。
# 本质是 UI status 没记录层叠自发变化：黑市是盖在备战/
# 普通商店上的顶层弹层，关顶层后游戏露出/重展开底层
# 普通商店。修法记录层叠转移本身，不猜当前帧：
# - 黑市打开/接管时 note_black_market_opened 记录底层
#   （打开前帧的页/商店种类/stage；自动弹出接管时底层
#   未观测记 None，不冒充）；
# - handle 结束离开黑市时 note_black_market_closed 看
#   落地帧：同 stage 露出普通商店即武装一次性
#   black_market_close_reveal 预期（只认 normal+同 stage），
#   下一轮 gate 消费不暂停；落地无商店/其它种类不武装，
#   来源不明照旧 §163 暂停。层叠记录随关闭清除，暂停/
#   恢复由 reset.clear_intents 一并清（派生意图不跨暂停）。
#
# §204 延迟露店接上（2026-12-16 16:03 stage3-5 实锤）：
# 节点结算自发黑市（shop_expected provenance=
# auto_after_node_result，底层普通商店事先未被观察，
# layer under_kind/under_page=None）16:03:33 关店验证
# 通过时落地帧还不是普通商店，16:03:36 普通商店才
# 露出。§189 只认落地帧本身即普通商店的即时露出：
# 落地无商店时 layer 无条件清除、不武装，play_step
# _after_route 又清掉已消费的转场预期，3 秒后露出的
# 商店 provenance=unknown 暂停。缺的不是 under_kind
# 检查（§189 从不查 under_kind），是延迟露出的预期
# 没人登记。修法：layer 另记黑市自身 provenance；
# 关店落地同 stage 备战无商店、且黑市 provenance 是
# 预期来源（转场自发 auto_* / prepare 主动开）时，
# 武装一次性 delayed reveal 预期（只认 normal+同
# stage exact），随后露出的普通商店 gate 放行。
# 延迟露出是跨帧推断，证据链须完整：来源不明黑市
# （unknown/重启接管未观察）落地备战不武装、跨
# stage/落地其它页或其它商店种类/stage 读不到不
# 武装，照旧 §163 暂停。预期过期走既有口径：备战
# 一轮完成无商店 _after_route 清除，shop_step 主动
# 开店武装 prepare_opened 覆盖，不祝福后续商店。
#
# §209 预期 stage 接 layer（2026-12-16 17:19 stage3-6
# §204 首个自然样本没接住）：黑市页帧 stage=None（弹层
# 盖住标签），layer stage 两处皆 None，armed_stage=None
# 直接返回不武装；转场预期里 stage=3-6 是现成证据，
# peek_provenance 只返来源把它丢了。修法 peek 同时取
# 预期 stage 传 handler，帧 stage 缺失时兜底登记 layer
# 并记 stage_source；不武装出口全记
# shop_layer_reveal_rejected 诊断 log。fail-closed 不变。

# 黑市 provenance 预期来源集（§204 延迟露店证据链）：
# 转场自发五种 + prepare 主动开（open_black_market
# 点击前登记，底层已观察）。unknown 不在集内。
EXPECTED_BLACK_MARKET_PROVENANCES = frozenset({
    _gs.SHOP_PROV_AUTO_AFTER_BATTLE,
    _gs.SHOP_PROV_AUTO_AFTER_NODE_RESULT,
    _gs.SHOP_PROV_AUTO_AFTER_CHOICE,
    _gs.SHOP_PROV_AUTO_AFTER_REVEAL,
    _gs.SHOP_PROV_AUTO_AFTER_EVENT,
    _gs.SHOP_PROV_PREPARE_OPENED,
})


def note_black_market_opened(game, frame_before=None, stage=None,
                             provenance=None, expected_stage=None):
    """记录黑市顶层打开时的底层 UI status + 黑市 provenance。

    provenance（§204）：黑市自身来源——转场自发 auto_*
    （play_step 路由 gate 消费前 peek 传入）、prepare
    主动开 prepare_opened、来源不明 unknown、未判定
    None。延迟露店武装只认预期来源集。
    expected_stage（§209）：帧 stage 读不到时（黑市页弹层
    盖住 stage 标签，17:19 stage3-6 实锤）用转场预期 /
    prepare 已知 stage 兜底，并记 stage_source 标明证据
    来自帧还是预期；两处都读不到 stage 记 None，关店
    不武装（fail-closed 不变）。"""
    if game is None:
        return None
    under_kind = shop_kind(frame_before) if frame_before is not None else None
    if under_kind == _gs.SHOP_BLACK_MARKET:
        under_kind = None
    layer_stage = stage if stage is not None \
        else getattr(frame_before, "stage", None)
    stage_source = "frame" if layer_stage is not None else None
    if layer_stage is None and expected_stage is not None:
        layer_stage = expected_stage
        stage_source = "expected"
    layer = {
        "top": _gs.SHOP_BLACK_MARKET,
        "under_kind": under_kind,
        "under_page": _page_name(frame_before),
        "stage": layer_stage,
        "stage_source": stage_source,
        "provenance": provenance,
    }
    try:
        game._ui_shop_layer = layer
    except Exception:
        return None
    return layer


def note_black_market_closed(game, result_frame, stage=None):
    """黑市关闭落地：武装 reveal 预期（即时 §189 / 延迟 §204）。

    返 provenance source 或 None。两条路都只认同 stage、
    stage 读不到不武装（fail-closed）：
    - 即时露出（§189）：落地帧本身即普通商店，观测到
      的层叠转移直接武装，不依赖黑市来源/底层记录；
    - 延迟露出（§204）：落地同 stage 备战无商店，且
      layer 记的黑市 provenance 是预期来源（转场自发
      auto_* / prepare 主动开），武装一次性预期等随后
      露出的普通商店。来源不明/重启接管（provenance
      unknown/None）、落地其它页/其它商店种类不武装。"""
    if game is None:
        return None
    layer = getattr(game, "_ui_shop_layer", None)
    try:
        game._ui_shop_layer = None
    except Exception:
        pass
    bm_provenance = layer.get("provenance") \
        if isinstance(layer, dict) else None
    stage_source = layer.get("stage_source") \
        if isinstance(layer, dict) else None
    armed_stage = stage if stage is not None else (
        layer.get("stage") if isinstance(layer, dict) else None)
    if stage is not None:
        stage_source = "frame"

    def _reject(reason, result_stage=None, kind=None, page=None):
        # §209 拒绝诊断：每个不武装出口记一条，下次样本
        # 直接定性（此前全静默，17:19 靠 stage 全 null 反推）。
        _log("shop_layer_reveal_rejected", True, reason=reason,
             stage=result_stage, armed_stage=armed_stage,
             stage_source=stage_source, shop=kind, page=page,
             black_market_provenance=bm_provenance,
             under_kind=layer.get("under_kind")
             if isinstance(layer, dict) else None,
             under_page=layer.get("under_page")
             if isinstance(layer, dict) else None)
        return None

    if result_frame is None:
        return _reject("result_frame_none")
    page = _page_name(result_frame)
    kind = shop_kind(result_frame)
    result_stage = getattr(result_frame, "stage", None)
    if page == _gs.PAGE_BLACK_MARKET:
        return _reject("still_black_market", result_stage, kind, page)
    if result_stage is None:
        return _reject("result_stage_none", result_stage, kind, page)
    if armed_stage is None:
        return _reject("armed_stage_none", result_stage, kind, page)
    if result_stage != armed_stage:
        return _reject("cross_stage", result_stage, kind, page)
    immediate = kind == _gs.SHOP_NORMAL
    delayed = (kind is None
               and page == _gs.PAGE_BOARD
               and bm_provenance in EXPECTED_BLACK_MARKET_PROVENANCES)
    if not immediate and not delayed:
        if kind is not None:
            reason = "landing_kind_not_revealable"
        elif page != _gs.PAGE_BOARD:
            reason = "landing_page_not_board"
        else:
            reason = "provenance_not_expected"
        return _reject(reason, result_stage, kind, page)
    arm_shop_expectation(
        game, _gs.SHOP_PROV_BLACK_MARKET_CLOSE_REVEAL,
        stage=result_stage, from_page=_gs.PAGE_BLACK_MARKET,
        kinds=(_gs.SHOP_NORMAL,), exact_stage=True)
    _log("shop_layer_reveal", True, stage=result_stage, shop=kind,
         page=page,
         provenance=_gs.SHOP_PROV_BLACK_MARKET_CLOSE_REVEAL,
         delayed=delayed, black_market_provenance=bm_provenance,
         armed_stage=armed_stage, stage_source=stage_source,
         under_kind=layer.get("under_kind") if isinstance(layer, dict) else None,
         under_page=layer.get("under_page") if isinstance(layer, dict) else None)
    return _gs.SHOP_PROV_BLACK_MARKET_CLOSE_REVEAL
