"""§111 总重置注册表：一切状态的唯一清场入口（2026-12-14 用户令）。

用户原话要点：意图集在暂停/任何恢复流程都清空重置；做总重置
函数（game status 之类一切状态都重置），任何需要全面重置的
地方都 call 它。纲领：动作原子化——意图不跨暂停/恢复存活，
恢复后一律对新鲜感知重算，不续旧计划。

三档 scope：
- clear_intents(game, reason)：暂停恢复 / recovery / 任何恢复
  流程。清一切「派生意图与缓存」：部署计划、deferred、商店
  闸/缓存/catalog 标记（强制重访）、identify 缓存、去重集、
  有界失败计数、机器瞬态。不清本局事实
  记账（worn/owned/目标/职级缓存）与
  节点内 done 旗（wear/probe stage，清了会同节点重复执行）——
  那些不是意图，是已发生事实；恢复重读负责校正它们。
- reset_all(game, scope="match")：跨局全面重置。clear_intents
  + MatchState.reset_match + log/trace/shop 去重与缓存 +
  game 侧一切 custom/native 状态属性 + 机器
  复位 + pause 瞬态。opening.begin / hooks.reset_match 走它。
- reset_all(game, scope="run")：进程 run 初始化。match 全清
  + opening_attempts 清零。hooks.reset_run 走它。

永不清（跨档保留，逐项有理由）：
- 模板/头像/神迹/投资 DB 与数据表缓存：知识库，不是状态。
- trace 全历史事件：观测记录，清了毁证据；只清去重/stash。
- log_loss 计数：巡查证据，跨局累积才有意义。
- inspection 暂停锁存（§59 探针/神迹首遇每进程一次）：清了
  恢复即再停、死循环；它们是用户确认记录，不是意图。
- game._custom_just_abandoned：跨局信号，下一局开局门要读。
- opening_attempts（match 档）：跨重开计数，run 档才清。

失败语义：逐项 try 收集错误，全部跑完后有错即 raise
RuntimeError（列明哪项），调用方 pause+raise——重置失败=
旧状态残留决策，不许静默续跑（§100/§101 口径）。
"""

# game 侧意图属性：属性名 -> 清空值（clear_intents 与 reset_all 共用）
_GAME_INTENT_ATTRS = {
    "deployment_moves": (),
    "held_deployment": None,
    "deployment_stage": None,
    "deployment_history": None,  # 原生 set，特殊处理建新（§113 tuple.clear 实锤）
    "_prepare_deferred_retries": None,  # dict，特殊处理建新
    "_last_shop_skip": None,
    "_pending_shop_intent": None,  # §112 暂停/恢复清未执行商店意图
    "_last_shop_decision": None,
    "_needs_visit_price_unknown": None,
    # catalog 未知强制重访：暂停期间商店可能已变，恢复不许凭
    # 旧 catalog 跳过开店（§98 教训）。reset_all 后由 shop
    # reset_match 置 False（新局无 catalog）。
    "_shop_catalog_unknown": True,
    "_black_market_close_for_ticket": False,
    # §173 商店转场预期是一次性派生意图：暂停/恢复清内存，
    # 恢复后商店来源重新判定。§363 转场预期另落盘快照，
    # clear_intents 不清落盘；恢复认领须过同局验证+当前
    # 商店匹配，不过仍 unknown 暂停（fail-closed）。
    "_shop_expectation": None,
    "_ui_shop_layer": None,  # §189 商店层叠记录同为派生意图
    # §174 boss 预告预期同为派生意图：暂停/恢复清，恢复后
    # 横幅靠双锚定 takeover 路点击空白，不卡死。
    "_boss_preview_expectation": None,
    "pointer_parked_stage": None,  # 强制重 park（§105/§106）
}

# game 侧本局状态属性：只在 reset_all 清
_GAME_MATCH_ATTRS = {
    "_custom_abandon_opening": False,
    "_custom_abandon_seen": 0,
    "_custom_abandon_confirmed": False,
    "_custom_prepare_abandon_seen": False,
    "_custom_rank": None,
    "last_board": None,
    "last_result_stage": None,
    "_last_match_page": None,
    "battle_auto_attempts": 0,
    "battle_auto_retry_at": None,
    "result": None,
    "lineup": None,
    # §169 主动开黑市每 stage 一次是已发生事实（非意图），
    # 只跨局清；暂停恢复不清，防同 stage 反复开黑市。
    "_black_market_done_stages": None,
}

# MatchState 动态去重/诊断集（与 state.reset_match 同表，意图档先清）
_STATE_DEDUPE_ATTRS = (
    "offer_mismatch_seen",
    "_boss_logged", "_field_sell_fails", "_refresh_skip_seen",
    "_sell_logged", "_shop_diag_seen", "_shop_skip_seen",
    "_valve_logged", "_core_missing_seen", "_encounter_refreshed",
    "_equip_counts", "_equip_diag",  # §185 bench diag 新鲜表
    "_guard_logged", "_halo_logged", "_hist_sig",
    "_refresh_skip_seen", "_shop_skip_seen", "_strategy_gate_stage",
    "_takeover_skip_seen", "_stars_hp_pause_seen",
)

# MatchState 有界失败计数（§101：达限 pause+清零，恢复重试；
# 意图档一并清，恢复后同一目标从零计数照常重试）
# §520 挤币计数全删，只剩点读识别失败计数。
_STATE_COUNT_DICTS = (
    "identify_fail_counts",
)


def _log(action, ok, **detail):
    try:
        from custom.core.coin_actions import _log as _coin_log
        _coin_log(action, ok, **detail)
    except Exception:
        pass


def _clear_container(value):
    if isinstance(value, (set, dict, list)):
        value.clear()
        return True
    return False


def _clear_state_intents(state):
    # 感知缓存：恢复后旧快照/面板/扫描一律作废，对新帧重读。
    state.last_snapshot = None
    state.last_panel.clear()
    state.last_panel_counts.clear()
    state.last_scan = {"identified": {}, "unknown": 0}
    state.pending_template = None
    state.last_unknown_points = set()
    for name in _STATE_COUNT_DICTS:
        _clear_container(getattr(state, name, None))
    for name in _STATE_DEDUPE_ATTRS:
        value = getattr(state, name, None)
        if value is not None and not _clear_container(value):
            setattr(state, name, None)
    state._gold_last = None


def _clear_game_intents(game):
    if game is None:
        return
    for name, value in _GAME_INTENT_ATTRS.items():
        if name in ("_prepare_deferred_retries",
                    "_needs_visit_price_unknown"):
            setattr(game, name, {})
        elif name == "deployment_history":
            setattr(game, name, set())
        else:
            setattr(game, name, value)
    deferred = getattr(game, "deferred_operations", None)
    if deferred is not None and not _clear_container(deferred):
        game.deferred_operations = set()
    for name in ("_shop_skip_log_seen", "_needs_visit_log_seen"):
        seen = getattr(game, name, None)
        if seen is not None and _clear_container(seen):
            pass
        else:
            setattr(game, name, set())
    # 商店失败闸重建（计数清零，恢复后重试，§101）
    try:
        from custom.core.shop import ShopFailureGate
        game._custom_shop_gate = ShopFailureGate()
    except Exception:
        pass
    # 机器瞬态：prepare/choice 回入口，match/restart 只在
    # reset_all 复位（它们持有跨恢复的 stall/弃局确认语义）。
    pm = getattr(game, "_prepare_machine", None)
    if pm is not None:
        pm.state = "ENTER"
        pm.stage = None
        pm._hook_fail_counts.clear()
        pm._deferred_seen = frozenset()
        pm._round_progress = None
    cm = getattr(game, "_choice_machine", None)
    if cm is not None:
        cm.state = "ENTER"
        # env/strategy 是本局已选事实，不是意图：意图档保留，
        # reset_all 才清（审计：env 跨局不清是犯罪项）。


def clear_intents(game=None, reason=""):
    """暂停恢复/recovery 清意图集。永不抛错拖死恢复路径：
    逐项失败记 intent_reset_fail log（恢复本身不能被清场
    失败二次打断；残留项下轮重算仍会暴露）。"""
    errors = []
    try:
        from custom import hooks
        _clear_state_intents(hooks.state)
    except Exception as exc:
        errors.append("state:%r" % (exc,))
    try:
        _clear_game_intents(game)
    except Exception as exc:
        errors.append("game:%r" % (exc,))
    for mod_name, fn_name in (
            ("custom.core.coin_actions", "clear_identify_cache"),):
        try:
            import importlib
            getattr(importlib.import_module(mod_name), fn_name)()
        except Exception as exc:
            errors.append("%s:%r" % (mod_name, exc))
    try:
        from custom.core import shop as _shop
        _shop._CACHED_SHOP_FRAME = None
    except Exception as exc:
        errors.append("shop_frame:%r" % (exc,))
    _log("intent_reset", not errors, reason=reason,
         errors=errors[:5] or None)
    return not errors


def reset_all(game=None, scope="match", reason=""):
    """总重置：一切状态清场。scope=match|run。有错 raise。"""
    if scope not in ("match", "run"):
        raise ValueError("unknown reset scope: %r" % (scope,))
    errors = []

    def step(name, fn):
        try:
            fn()
        except Exception as exc:
            errors.append("%s:%r" % (name, exc))

    from custom import hooks
    step("clear_intents", lambda: clear_intents(game, reason=reason))
    if scope == "match":
        # §352 新局旧上下文快照失效，防上一局串局
        def _snap():
            from custom.core.context_snapshot import invalidate
            invalidate()
        step("context_snapshot", _snap)
    step("state", hooks.state.reset_match)
    if scope == "run":
        step("state_run", hooks.state.reset_run)

    def _modules():
        from custom.core import logging as _logging
        _logging.reset_match()
        from custom.core import trace as _trace
        _trace.reset_match()
        from custom.core import shop as _shop
        _shop.reset_match(game)  # catalog 标记回 False（新局）
        from custom.core import pause as _pause
        _pause.reset_transient()
        from custom.core import choice_machine as _choice
        _choice.clear_current(game)
    step("modules", _modules)
    if scope == "match":
        # §126：新局清落盘 rank（opening.begin 走 match 档，职级页
        # 观测后重新落盘）；run 档（进程重启接管）不清——清了
        # 持久化就没意义，重启恢复靠它。
        def _rank_file():
            from custom.core.rank import clear_persisted_rank
            clear_persisted_rank()
        step("rank_file", _rank_file)

    def _game():
        if game is None:
            return
        for name, value in _GAME_MATCH_ATTRS.items():
            setattr(game, name, value)
        # 机器复位：match/restart 回入口，prepare/choice
        # 已在 clear_intents 回入口，此处补 match/restart。
        mm = getattr(game, "_match_machine", None)
        if mm is not None:
            mm.reset()
        rm = getattr(game, "_restart_machine", None)
        if rm is not None:
            rm.state = "ENTER"
    step("game", _game)

    _log("reset_all", not errors, scope=scope, reason=reason,
         errors=errors[:5] or None)
    if errors:
        raise RuntimeError("reset_all failed: " + "; ".join(errors))
    return True
