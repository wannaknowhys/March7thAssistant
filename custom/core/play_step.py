"""§67 Phase 0：custom play_step（上游 `_play_step` 的等行为薄路由）。

上游本体：`tasks/weekly/currency_wars.py:5715-5842`（约 128 行），纯按页分发，
分发时不问策略。本模块是它的逐行搬运，只改两处归属：

- 路由键不用上游 `Page` 枚举，改按 `_page_name(frame)` 的中文名
  （`game_state.PAGE_*`），枚举帧与字符串 stub 帧都走同一条路；
  页集合（`PREP_OVERLAY_NAMES` / `PLAY_PAGE_NAMES` /
  `ACTIVE_PAGE_NAMES` / `RECOVERABLE_PAGE_NAMES`）与上游
  `currency_wars.py:92-98` 的 `PREP_OVERLAYS` / `PLAY_PAGES` /
  `ACTIVE_PAGES` / `recoverable` 同成员，按 `Page.value` 取名。
- CHOICE 分支的退出验证（2026-12-02 步骤 5，记 `choice_verified` /
  `choice_failed`）从 patch 分支搬进本模块，`hist` 即上游 `_proc_hist`，
  不传即 no-op；行为不变，只是归 custom 所有。

例外：

- 只有 `_go_back` 需要真枚举（它在内部按 `f.page == expected` 等值比较，
  `Page` 是普通 `Enum`、不是 str-Enum，传中文串永远等不上）。`_page_member`
  懒 import `tasks.weekly.currency_wars_ui.Page`（coin_actions 同款），
  离线返回 None；其余路由一律不碰枚举。
- `ui.point` 在此复刻为 `_label_point`（`label.point if label is not None
  else None`，与 `currency_wars_ui.point` 同义）。
- 未知页 暂停 的报错文案用页名字符串；上游原样是 `f"……（{page.value}）"`，
  `page` 为 None 时上游会在调 `_expect` 之前先抛 AttributeError（live
  从未发生），本模块则照常等 20 秒——唯一已知微差，且只往更安全的方向差。

例外契约不变：本模块不捕获任何异常，`PageBlocked` 等原样抛给 `run()` 的
except（`match_machine.py:750` 一带），与上游一致。

接线：`MatchMachine.run()` 无策略干预分支改调本模块 `play_step`
（`match_machine.py` 唯一 live 调用点，§67 设计稿 §一）；上游
`_play_step` 原函数不动。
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



# ---- 页集合（中文名；与上游 currency_wars.py:92-98 同成员）----

PREP_OVERLAY_NAMES = frozenset({
    _gs.PAGE_SHOP, _gs.PAGE_TIMED_SHOP, _gs.PAGE_RAIL_SHOP,
    _gs.PAGE_BLACK_MARKET, _gs.PAGE_REVEAL, _gs.PAGE_OPENING_INTRO, _gs.PAGE_CHOICE,
    _gs.PAGE_DANCE, _gs.PAGE_RANGER, _gs.PAGE_SVAROG_MODIFICATION,
    _gs.PAGE_DRAGON_CLEANSE, _gs.PAGE_GARDEN, _gs.PAGE_HACK,
    _gs.PAGE_TREASURY, _gs.PAGE_BENCH_FULL, _gs.PAGE_HALO_TIP,
    _gs.PAGE_HALO_INFO, _gs.PAGE_HALO_MENTOR, _gs.PAGE_EMPTY_FRONT,
})

PLAY_PAGE_NAMES = PREP_OVERLAY_NAMES | {
    _gs.PAGE_BOARD, _gs.PAGE_BATTLE, _gs.PAGE_NODE_RESULT,
    _gs.PAGE_MATCH_RESULT, _gs.PAGE_HALO, _gs.PAGE_HALO_DETAIL,
    _gs.PAGE_HALO_REPLACE, _gs.PAGE_TEA,
}

ACTIVE_PAGE_NAMES = PLAY_PAGE_NAMES | {
    _gs.PAGE_DETAIL, _gs.PAGE_PARTNER_DETAIL, _gs.PAGE_EQUIPMENT,
    _gs.PAGE_CONFIRM_FIGHT,
}

RECOVERABLE_PAGE_NAMES = PLAY_PAGE_NAMES | {
    _gs.PAGE_HOME, _gs.PAGE_CONFIRM_FIGHT, _gs.PAGE_DETAIL,
    _gs.PAGE_PARTNER_DETAIL, _gs.PAGE_EQUIPMENT,
}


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


def _label_point(label):
    """`ui.point` 同义：label 为 None 返 None，否则返 label.point。"""
    return label.point if label is not None else None


def _page_member(name):
    """上游 Page 枚举成员（懒 import；离线返回 None）。

    只有 `_go_back` 需要真枚举。调用方须保证 live 环境 import 成功；
    测试时可 monkeypatch 本函数。
    """
    try:
        from tasks.weekly.currency_wars_ui import Page as _Page
    except Exception:
        return None
    return getattr(_Page, name, None)


# ---- 单页路由（签名一律 (game, frame, hist_fn)，返 frame）----

def _route_modes(game, frame, hist_fn):
    expected_mode = game.mode if game.mode_confirmed else None
    if (frame.unfinished_match and frame.menu_mode is not None
            and (expected_mode is None or frame.menu_mode == expected_mode)):
        return _intent_call(
            game, frame, "route_modes", "resume_saved_match",
            lambda: game._resume_saved_match(
                frame, expected_mode=expected_mode),
            pages={_gs.PAGE_MODES},
            precondition=lambda s: bool(frame.unfinished_match)
            and frame.menu_mode is not None,
            detail={"expected_mode": expected_mode})
    return _intent_call(
        game, frame, "route_modes", "go_back_home",
        lambda: game._go_back(frame, _page_member("HOME")),
        pages={_gs.PAGE_MODES}, target_pages={_gs.PAGE_HOME})


def _route_end_match_confirm(game, frame, hist_fn):
    return _intent_call(
        game, frame, "route_end_match_confirm", "cancel_end_match",
        lambda: game._cancel_end_match(frame),
        pages={_gs.PAGE_END_MATCH_CONFIRM})


def _route_rank(game, frame, hist_fn):
    return _intent_call(
        game, frame, "route_rank", "go_back_modes",
        lambda: game._go_back(frame, _page_member("MODES")),
        pages={_gs.PAGE_RANK}, target_pages={_gs.PAGE_MODES})


def _route_homepage(game, frame, hist_fn):
    return _intent_call(
        game, frame, "route_homepage", "homepage",
        lambda: game._homepage(frame),
        pages={_gs.PAGE_REWARD_RECEIPT, _gs.PAGE_REWARD_LIMIT})


def _route_board(game, frame, hist_fn):
    # §68 Phase 1a：BOARD 走 custom _prepare 骨架（上游 _prepare 等行为版 +
    # 步间弃局检查）；上游 _prepare 原函数不动，一行切回即回滚。
    from custom.core import prepare as _prepare_mod
    return _prepare_mod.prepare(game, frame, hist_fn)


def _route_empty_front(game, frame, hist_fn):
    return _intent_call(
        game, frame, "route_empty_front", "confirm",
        lambda: game._click_to(
            frame, lambda f: _label_point(f.empty_front_confirm()),
            lambda f: _page_name(f) in PLAY_PAGE_NAMES
            - {_gs.PAGE_EMPTY_FRONT},
            "未确认返回棋盘重新部署前台", seconds=5, attempts=2),
        pages={_gs.PAGE_EMPTY_FRONT},
        target_pages=PLAY_PAGE_NAMES - {_gs.PAGE_EMPTY_FRONT})


def _route_bench_full(game, frame, hist_fn):
    # §392 选择浮层（武装箱等）盖屏时先选浮层，溢出
    # 卡下一轮再处理：点浮层外会关掉选择，溢出拖卖/
    # 暂停都不得抢先（13:51 简易武装箱+溢出大黑塔同屏）。
    try:
        from custom.core.title_classify import \
            choice_overlay_kind
        _kind = choice_overlay_kind(frame, _page_name(frame))
    except Exception:
        _kind = None
    if _kind is not None:
        from custom.core.coin_actions import _log
        _log("bench_full_defer_choice_overlay", True, kind=_kind)
        return _route_choice(game, frame, hist_fn)
    # §285 溢出小卡自定义直卖/保留暂停，删原生
    # _free_reward_slot（原生一个函数不要信）。
    from custom.core.overflow_sell import handle_one
    out = handle_one(game, frame)
    if out is None:
        # §318 人口有空位：溢出 defer 交 prepare 部署腾位，
        # 不是无卡异常，不暂停。
        capacity = getattr(frame, "capacity", None)
        if capacity is not None and capacity[0] < capacity[1]:
            return _route_board(game, frame, hist_fn)
        from custom.core.pause import inspect_pause
        inspect_pause("overflow_card_none_on_bench_full", game=game,
                      stage=getattr(frame, "stage", None))
        return frame
    return out


def _gate_shop(game, frame, where="play_step_route"):
    # §173 商店来源门：打完/节点转场后游戏自开商店（普通或
    # 特殊）是预期 provenance，消费预期不暂停；来源 unknown
    # 维持 §163 先暂停留现场，恢复后才走旧关闭/等待/处理。
    from custom.core.shop_status import gate_shop
    return gate_shop(game, frame, where=where)


def _gate_special_shop(game, frame, shop):
    # §219 特殊商店统一门：已入库按设计选择；首次/新选项暂停。
    from custom.core.special_shop import gate_special_shop
    return gate_special_shop(game, frame, shop)


def _route_shop(game, frame, hist_fn):
    # §173 普通商店先过来源门（预期转场自开不暂停，unknown
    # 暂停），再记 catalog 并收店回棋盘，prepare 按 catalog
    # 决策买/刷（真珠样本：收店重开一轮的瀑布残留，AST 化
    # 时商店节点直接展开，见 §169 文档批次）。
    _gate_shop(game, frame)
    # 奖励节点有时自动展开商店，先回棋盘重新读阵容和余额。稳定的商品先记下，备战时不必再开一次。
    try:
        from custom.core import shop as _shop_mod
        _shop_mod.cache_shop_frame(frame)
    except Exception:
        pass
    # §179 不包裹：_remember_open_shop 只记 catalog+settle 等待，
    # 无输入（感知/记账）。
    frame = game._remember_open_shop(frame)
    if _page_name(frame) != _gs.PAGE_SHOP:
        return frame
    # §540 关店前回填 catalog 刷新价：原生 _remember_open_shop
    # 只记五卡不带价，关店后 needs_visit 每关首访报
    # refresh_price_unknown 再重访开店（3-2/3-5/3-6 实锤）。
    # 商店帧在场先读价回填；转场帧读不到取新鲜帧有界重读
    # 一次，仍无价记 reason+shot 交 needs_visit，不猜价。
    try:
        from custom.core import shop as _shop540
        if _shop540.backfill_catalog_price(
                game, frame, source="route_shop") is None:
            import time as _time540
            _time540.sleep(0.6)
            try:
                _fresh540 = game._wait(
                    lambda f: _page_name(f) == _gs.PAGE_SHOP, 1)
            except Exception:
                _fresh540 = None
            if _fresh540 is not None:
                frame = _fresh540
                _shop540.cache_shop_frame(frame)
                _shop540.backfill_catalog_price(
                    game, frame, source="route_shop_fresh")
    except Exception as _e540:
        if getattr(_e540, "_m7a_paused", False):
            raise
    return _intent_call(
        game, frame, "route_shop", "close_shop",
        lambda: game._close_shop(frame),
        pages={_gs.PAGE_SHOP},
        stage=getattr(frame, "stage", None),
        detail={"provenance_gate": "passed"})


def _route_timed_shop(game, frame, hist_fn):
    # §173 限时商店同过来源门：转场自开预期内等待结束，
    # unknown 先暂停。
    _gate_shop(game, frame)
    _gate_special_shop(game, frame, "timed_shop")
    return game._expect(
        lambda f: _page_name(f) in PLAY_PAGE_NAMES - {_gs.PAGE_TIMED_SHOP},
        65, "限时商店结束后未确认货币战争页面")


def _route_rail_shop(game, frame, hist_fn):
    # §171 开拓商店 0 代币启动项是预期内（用户 2026-12-15
    # 16:35 定：这个 0 代币的直接买，也加入 ui status）：
    # UIState.rail.free_launch 在场直接走原生 _rail_shop 买下
    # 不暂停；目录态/读数未知维持 §163 暂停留现场。
    # §171 优先序：快速弃局先生效。早期 stage 且 env 错/未知
    # （重启接管落在开拓商店）先回棋盘判定，不先买后判；
    # env 命中/target 已定/中局才走下面直买。
    try:
        from custom.core.abandon_status import abandon_gate
        gate = abandon_gate(game, getattr(frame, "stage", None))
    except Exception:
        gate = None
    if gate is not None:
        try:
            from custom.core.coin_actions import _log
            _log("rail_abandon_gate_first", True,
                 stage=getattr(frame, "stage", None), gate=gate)
        except Exception:
            pass
        # 启动态是模态：(12,12)/面板外/ESC 实测都关不掉，只有
        # 买下 0 代币启动项才能退出回棋盘。gate 时买下只作模态
        # 退出 transit（log 与直买分开、不算直买样本），回棋盘
        # prepare 入口/takeover 立即判定弃局，部署/商店不展开。
        _rail_gate = _gs.rail_status(frame)
        if _rail_gate is not None and _rail_gate.get("free_launch"):
            try:
                from custom.core.coin_actions import _log
                _log("rail_abandon_gate_transit", True,
                     stage=getattr(frame, "stage", None), gate=gate,
                     launch_name=_rail_gate.get("launch_name"))
            except Exception:
                pass
            return _intent_call(
                game, frame, "route_rail_shop", "abandon_gate_transit",
                lambda: game._rail_shop(frame),
                pages={_gs.PAGE_RAIL_SHOP},
                stage=getattr(frame, "stage", None),
                precondition=lambda s: bool(
                    _rail_gate and _rail_gate.get("free_launch")),
                detail={"gate": gate})
        # 关店点面板外空棋盘 (300,620)：原生 (12,12) 在启动态
        # 实测关不掉（16:39-16:40 三轮空转），左下空区无槽位。
        # 有界失败：3 次关不掉暂停留现场，不无限空转（§101）。
        fails = getattr(game, "_rail_gate_close_fails", 0) + 1
        game._rail_gate_close_fails = fails
        if fails > 3:
            game._rail_gate_close_fails = 0
            from custom.core.pause import inspect_pause
            inspect_pause("rail_gate_close_fail", game=game,
                           stage=getattr(frame, "stage", None), gate=gate)
        try:
            out = _intent_call(
                game, frame, "route_rail_shop", "abandon_gate_close",
                lambda: game._click_to(
                    frame,
                    lambda f: (300, 620)
                    if _page_name(f) == _gs.PAGE_RAIL_SHOP else None,
                    lambda f: _page_name(f) in PLAY_PAGE_NAMES
                    - {_gs.PAGE_RAIL_SHOP},
                    "未从开拓商店返回备战做弃局判定", seconds=10),
                pages={_gs.PAGE_RAIL_SHOP},
                stage=getattr(frame, "stage", None),
                target_pages=PLAY_PAGE_NAMES - {_gs.PAGE_RAIL_SHOP},
                detail={"gate": gate})
            game._rail_gate_close_fails = 0
            return out
        except Exception:
            raise
    rail = _gs.rail_status(frame)
    if rail is not None and rail.get("free_launch"):
        # §173 直买消费转场预期（有则记 shop_expected），防残留
        # 预期祝福下一个来源不明商店；provenance unknown 不暂停
        # （§171 0 代币直买本身即预期口径，来源门不叠加）。
        try:
            from custom.core import shop_status as _ss173
            if _ss173.peek_provenance(game, frame) not in (
                    None, _gs.SHOP_PROV_UNKNOWN):
                _ss173.gate_shop(game, frame, where="rail_route")
            else:
                _ss173.clear_shop_expectation(game)
        except Exception:
            pass
        _gate_special_shop(game, frame, "rail_shop")
        try:
            from custom.core.coin_actions import _log
            _log("rail_free_launch_direct", True,
                 stage=getattr(frame, "stage", None),
                 balance=rail.get("balance"),
                 launch_name=rail.get("launch_name"),
                 launch_price=rail.get("launch_price"))
        except Exception:
            pass
        return _intent_call(
            game, frame, "route_rail_shop", "free_launch_direct",
            lambda: game._rail_shop(frame),
            pages={_gs.PAGE_RAIL_SHOP},
            stage=getattr(frame, "stage", None),
            precondition=lambda s: bool(
                rail and rail.get("free_launch")),
            detail={"launch_name": rail.get("launch_name")})
    # 目录态/读数未知：购买口径未定，provenance 预期也不放行
    # 直买，暂停留现场（log 带 provenance 区分来源）。
    from custom.core.shop_status import pause_unexpected_shop
    pause_unexpected_shop(game, frame, where="rail_route")
    return _intent_call(
        game, frame, "route_rail_shop", "after_unexpected_pause",
        lambda: game._rail_shop(frame),
        pages={_gs.PAGE_RAIL_SHOP},
        stage=getattr(frame, "stage", None),
        detail={"provenance_gate": "paused_then_resumed"})


def _route_black_market(game, frame, hist_fn):
    # §142 黑市框架：出现走 core.black_market 处理（感知商品
    # +log+decide 占位首现暂停/之后关闭验回）；需要重开时
    # black_market.open_black_market 点羁绊栏入口图标。
    # §173 黑市也是特殊商店：转场自开先过来源门消费预期
    # （unknown 不在此暂停——handler 登记库/未知商品自有门，
    # 来源样本靠 shop_expected/unexpected log 区分；gate 对
    # unknown 会暂停，故此处只消费预期不走 gate 全门）。
    # §204 gate 消费前 peek 黑市 provenance 传给 handler
    # 登记 layer：转场自发 auto_* 是延迟露店武装的证据
    # 链一环，unknown（来源不明/重启接管）落地备战后
    # 露出的商店照旧暂停。peek 失败传 None，handler
    # 自行 peek 兜底。
    # §209 peek 同时取预期 stage：黑市帧 stage 读不到时
    # handler 用它兜底登记 layer（17:19 stage3-6 实锤
    # 只传 provenance 把预期 stage 丢了，关店不武装）。
    _bm_provenance = None
    _bm_expected_stage = None
    try:
        from custom.core import shop_status as _ss173
        _bm_provenance, _bm_expected_stage = \
            _ss173.peek_provenance_and_stage(game, frame)
        if _bm_provenance not in (None, _gs.SHOP_PROV_UNKNOWN):
            _ss173.gate_shop(game, frame, where="black_market_route")
    except Exception:
        pass
    _gate_special_shop(game, frame, "black_market")
    from custom.core.black_market import handle_black_market
    return handle_black_market(game, frame, hist_fn,
                               provenance=_bm_provenance,
                               expected_stage=_bm_expected_stage)


def _route_close_detail(game, frame, hist_fn):
    return _intent_call(
        game, frame, "route_close_detail", "close_detail",
        lambda: game._close_detail(frame),
        pages={_gs.PAGE_DETAIL, _gs.PAGE_PARTNER_DETAIL})


def _route_close_equipment(game, frame, hist_fn):
    # 装备推荐是商店类弹层：§173 转场自开预期内直接关闭，
    # unknown 先暂停（§163）。
    _gate_shop(game, frame)
    _gate_special_shop(game, frame, "equipment_shop")
    return _intent_call(
        game, frame, "route_close_equipment", "close_equipment",
        lambda: game._close_equipment(frame),
        pages={_gs.PAGE_EQUIPMENT},
        detail={"provenance_gate": "passed"})


def _route_battle(game, frame, hist_fn):
    return _intent_call(
        game, frame, "route_battle", "watch_battle",
        lambda: game._watch_battle(frame),
        pages={_gs.PAGE_BATTLE},
        stage=getattr(frame, "stage", None))


def _route_choice(game, frame, hist_fn):
    # 2026-12-02 步骤 5：ChoiceMachine 退出验证——_choose 返回后
    # 验已离 CHOICE，记 choice_verified/choice_failed。_choose
    # 抛错走既有 prepare_failures + _recover_play_step（外层
    # _play），此处只验返回帧。
    # §179 不包裹：_choose 是 L2 ChoiceMachine 复合执行器，
    # 内含子意图，外层 run_intent 必触发单意图互斥。
    _after = game._choose(frame)
    try:
        _after_page = _page_name(_after)
    except Exception:
        _after_page = None
    if _after_page != _gs.PAGE_CHOICE:
        hist_fn("choice_verified", stage=getattr(_after, "stage", None))
    else:
        try:
            _after_title = _after.choice
        except Exception:
            _after_title = None
        hist_fn("choice_failed", stage=getattr(_after, "stage", None),
                title=_after_title)
    return _after


def _route_bond_choice(game, frame, hist_fn):
    # §486 双龙吟羁绊选择走统一门+用户规则执行器
    # （追踪>已有最多>缺口最多、打平随便），不落未知页超时。
    from custom.core.special_shop import handle_bond_choice_gate
    return handle_bond_choice_gate(game, frame)


def _route_treasury(game, frame, hist_fn):
    _gate_special_shop(game, frame, "treasury")
    return _intent_call(
        game, frame, "route_treasury", "claim_treasury",
        lambda: game._claim_treasury(frame),
        pages={_gs.PAGE_TREASURY})


def _route_employee_event(game, frame, hist_fn):
    # §410 梦境交织走统一门+自定义主力优先执行器（删原生
    # _employee_event 盲 toggle）；巡海游侠 §424 输出优先。
    if _page_name(frame) == _gs.PAGE_DANCE:
        from custom.core.special_shop import (
            handle_dream_weave_gate)
        return handle_dream_weave_gate(game, frame)
    # §424 巡海游侠走统一门+自定义输出优先执行器（删原生
    # _employee_event 盲选路）。
    from custom.core.special_shop import handle_ranger_gate
    return handle_ranger_gate(game, frame)


def _route_special_event(game, frame, hist_fn):
    # §508 机心巧匠删原生 _choose_special_event 盲选（原生
    # 只选免费项口径未经用户确认）：统一门 decided 的
    # 一次性 override 走自定义选卡（目标名 exact 感知+
    # 选中横幅消失+确认标签感知），其余 verdict 暂停
    # 不盲选，未来长期规则登记后再扩分发。
    verdict = _gate_special_shop(game, frame,
                                 "svarog_modification")
    frame = verdict.get("frame") or frame
    if verdict.get("action") == "choose_one_off_override":
        from custom.core.special_shop import (
            choose_one_off_override)
        return choose_one_off_override(
            game, frame, "svarog_modification", verdict)
    from custom.core.pause import inspect_pause
    inspect_pause("svarog_undecided", game=game,
                  shop="svarog_modification",
                  stage=getattr(frame, "stage", None),
                  gate_action=verdict.get("action"))
    return frame


def _route_dragon_cleanse(game, frame, hist_fn):
    _gate_special_shop(game, frame, "dragon_cleanse")
    return _intent_call(
        game, frame, "route_dragon_cleanse", "choose_dragon_cleanse",
        lambda: game._choose_dragon_cleanse(frame),
        pages={_gs.PAGE_DRAGON_CLEANSE})


def _route_board_effect(game, frame, hist_fn):
    # §219 银狼控制台/奇兽花园走特殊商店统一门：控制台已
    # 入库（破解芯片优先、已知选项集），以后自动选；出现
    # 新选项或花园首次遇见仍暂停定性后入库。
    # §308 标题 kind 定 shop（原生 page 判备战盖住形态下
    # page 不是骇入效果，靠 page 分会误判 garden）。
    try:
        from custom.core.title_classify import classify_title
        _tk = classify_title(frame).get("title_kind")
    except Exception:
        _tk = None
    shop = (_tk if _tk in ("silver_wolf_console", "garden")
            else "silver_wolf_console"
            if _page_name(frame) == _gs.PAGE_HACK else "garden")
    verdict = _gate_special_shop(game, frame, shop)
    # §456 门内标题纠正为光环时按光环选卡分发。
    if verdict.get("shop") == "halo":
        frame = verdict.get("frame") or frame
        if verdict.get("action") in (
                "choose_one_off_override",
                "choose_preferred_pair"):
            from custom.core.special_shop import (
                choose_halo_one_off)
            return choose_halo_one_off(game, frame, verdict)
        from custom.core.pause import inspect_pause
        inspect_pause("halo_undecided", game=game, shop="halo",
                      stage=getattr(frame, "stage", None),
                      gate_action=verdict.get("action"))
        return frame
    shop = verdict.get("shop") or shop
    # §360 gate 退避重提取的新鲜帧才是选项证据帧，选卡
    # 不用转场瞬帧（占位名目标缺席误暂停）。
    frame = verdict.get("frame") or frame
    # §227/§293 一次性 override/偏序对/preferred 全走
    # 自定义选卡（目标名 exact 感知+确认标签感知），
    # 删原生 _choose_board_effect 盲选执行。
    if verdict.get("action") == "choose_preferred":
        from custom.core.special_shop import load_registry
        entry = ((load_registry() or {}).get("shops") or {}).get(shop) or {}
        preferred = entry.get("preferred") or []
        if preferred:
            verdict = dict(verdict, override={
                "option": preferred[0], "options": [], "id": None})
            from custom.core.special_shop import (
                choose_one_off_override)
            return choose_one_off_override(game, frame, shop, verdict)
    if verdict.get("action") in ("choose_one_off_override",
                                  "choose_preferred_pair"):
        # 直调不包 _intent_call：choose 内 execute_tap 自带
        # intent 契约，嵌套触发 intent_mutex_conflict
        # （04:51:02 live 实锤，同武装箱 choose_and_click
        # 直调口径）。
        from custom.core.special_shop import (
            choose_one_off_override)
        return choose_one_off_override(game, frame, shop, verdict)
    # §293 其余 decided action 无自定义选卡语义：暂停，
    # 永不落原生盲选。
    from custom.core.pause import inspect_pause
    inspect_pause("board_effect_undecided", game=game, shop=shop,
                  stage=getattr(frame, "stage", None),
                  gate_action=verdict.get("action"))
    return frame


def _route_halo_tip(game, frame, hist_fn):
    return _intent_call(
        game, frame, "route_halo_tip", "dismiss",
        lambda: game._click_to(
            frame, lambda f: (125, 170)
            if _page_name(f) == _gs.PAGE_HALO_TIP else None,
            lambda f: _page_name(f) in PLAY_PAGE_NAMES
            - {_gs.PAGE_HALO_TIP},
            "未确认重选主角光环提示的转场", seconds=10, attempts=2),
        pages={_gs.PAGE_HALO_TIP},
        target_pages=PLAY_PAGE_NAMES - {_gs.PAGE_HALO_TIP})


def _route_halo_info(game, frame, hist_fn):
    tip_area = (640, 164, 1360, 260)
    if frame.has("前往重选", area=tip_area, contains=True):
        return _intent_call(
            game, frame, "route_halo_info", "dismiss_tip_text",
            lambda: game._click_to(
                frame,
                lambda f: _label_point(
                    f.find("前往重选", area=tip_area, contains=True)),
                lambda f: _page_name(f) == _gs.PAGE_HALO_INFO
                    and not f.has("前往重选", area=tip_area,
                                  contains=True)
                    or _page_name(f) == _gs.PAGE_BOARD,
                "未确认关闭光环详情内的教学文字",
                seconds=10, attempts=2),
            pages={_gs.PAGE_HALO_INFO},
            target_pages={_gs.PAGE_HALO_INFO, _gs.PAGE_BOARD})
    return _intent_call(
        game, frame, "route_halo_info", "close",
        lambda: game._click_to(
            frame, lambda f: (1862, 65)
            if _page_name(f) == _gs.PAGE_HALO_INFO else None,
            lambda f: _page_name(f) == _gs.PAGE_BOARD
                or _page_name(f) in PREP_OVERLAY_NAMES
                - {_gs.PAGE_HALO_INFO},
            "未从主角光环与奇遇详情返回备战", seconds=10, attempts=2),
        pages={_gs.PAGE_HALO_INFO},
        target_pages={_gs.PAGE_BOARD}
        | (PREP_OVERLAY_NAMES - {_gs.PAGE_HALO_INFO}))


def _route_halo(game, frame, hist_fn):
    verdict = _gate_special_shop(game, frame, "halo")
    # §456 门内标题纠正（如转场瞬帧误判 halo、实为银狼
    # 控制台）：按纠正后 shop 分发选卡，不拿 halo 选卡器
    # 点控制台。
    if verdict.get("shop") not in (None, "halo"):
        frame = verdict.get("frame") or frame
        if verdict.get("action") in (
                "choose_one_off_override",
                "choose_preferred_pair"):
            from custom.core.special_shop import (
                choose_one_off_override)
            return choose_one_off_override(
                game, frame, verdict["shop"], verdict)
        from custom.core.pause import inspect_pause
        inspect_pause("board_effect_undecided", game=game,
                      shop=verdict.get("shop"),
                      stage=getattr(frame, "stage", None),
                      gate_action=verdict.get("action"))
        return frame
    # §229 临时不记录：用户本次指定光环卡走 one_off
    # 自定义选卡并消费 override；无 override 仍 pending
    # 暂停（gate 内），不登记 preferred/known。
    if verdict.get("action") == "refresh_one_off":
        # §373 用户一次性免费刷新令：两卡各刷一次后回门
        # 重判新集，不盲选。
        from custom.core.special_shop import refresh_halo_one_off
        return refresh_halo_one_off(game, frame, verdict)
    if verdict.get("action") in ("choose_one_off_override",
                                  "choose_preferred_pair"):
        from custom.core.special_shop import choose_halo_one_off
        return choose_halo_one_off(game, frame, verdict)
    # §293 光环无 override/偏序对不落原生 _halo 盲选。
    from custom.core.pause import inspect_pause
    inspect_pause("halo_undecided", game=game, shop="halo",
                  stage=getattr(frame, "stage", None),
                  gate_action=verdict.get("action"))
    return frame


def _route_close_halo_detail(game, frame, hist_fn):
    return _intent_call(
        game, frame, "route_close_halo_detail", "close_halo_detail",
        lambda: game._close_halo_detail(frame),
        pages={_gs.PAGE_HALO_DETAIL})


def _route_cancel_halo_replacement(game, frame, hist_fn):
    return _intent_call(
        game, frame, "route_cancel_halo_replacement",
        "cancel_halo_replacement",
        lambda: game._cancel_halo_replacement(frame),
        pages={_gs.PAGE_HALO_REPLACE})


def _route_halo_mentor(game, frame, hist_fn):
    # §495 从师选师父 decided 收益规则自定义执行，
    # 原生 _halo_mentor 零调用（删原生黑箱）。
    from custom.core.special_shop import handle_mentor_gate
    return handle_mentor_gate(game, frame)


def _route_tea(game, frame, hist_fn):
    # §273 茶歇感知状态机唯一链路：原生茶歇函数零调用，
    # 不读 frame.page 判推进。菜单/对话/奖励/终局子面板
    # /未知五态由 core.tea_machine 只读 OCR 标签分类，
    # 自定义单点点击+fresh 帧复核。
    from custom.core.tea_machine import handle_tea
    return handle_tea(game, frame)


def _route_result_page(game, frame, hist_fn):
    return _intent_call(
        game, frame, "route_result_page", "result_page",
        lambda: game._result_page(frame),
        pages={_gs.PAGE_NODE_RESULT, _gs.PAGE_MATCH_RESULT})


def _route_confirm_fight(game, frame, hist_fn):
    # §92 开战前 emit：出战确认点击前打包全量状态+全历史发持有进程。
    try:
        from custom.core import trace as _trace
        _trace.emit_battle("confirm_fight",
                           getattr(frame, "stage", None), game)
    except Exception:
        pass
    return _intent_call(
        game, frame, "route_confirm_fight", "confirm",
        lambda: game._click_to(
            frame, lambda f: _label_point(
                f.find("确认", area=(780, 605, 1280, 830))),
            lambda f: _page_name(f) in PLAY_PAGE_NAMES
            - {_gs.PAGE_BOARD, _gs.PAGE_CHOICE},
            "出战确认后未进入战斗", seconds=22,
            before_click=game._mark_battle_entry),
        pages={_gs.PAGE_CONFIRM_FIGHT},
        stage=getattr(frame, "stage", None),
        target_pages=PLAY_PAGE_NAMES
        - {_gs.PAGE_BOARD, _gs.PAGE_CHOICE})


def _route_opening_intro(game, frame, hist_fn):
    # §113 开局预览显式状态：点下一步+正证据验转场（见模块）。
    from custom.core.opening_intro_page import handle_opening_intro
    return handle_opening_intro(game, frame, hist_fn)


def _route_boss_preview(game, frame, hist_fn):
    # §174 强敌来袭预告：双锚定认出后点击空白验转场
    # （预期/接管 provenance 在模块内记 log）。
    from custom.core.boss_preview_page import handle_boss_preview
    return handle_boss_preview(game, frame, hist_fn)


def _route_synth_dialog(game, frame, hist_fn):
    # §175 合成确认弹窗：合成下半段确认节点（双锚定点 ✓
    # 验弹窗消失），模态展开优先于页面节点。
    from custom.core.synth_dialog_page import handle_synth_dialog
    return handle_synth_dialog(game, frame, hist_fn)


def _route_reveal(game, frame, hist_fn):
    previous = frame.reveal_kind
    return _intent_call(
        game, frame, "route_reveal", "advance",
        lambda: game._click_to(
            frame, lambda f: _label_point(f.reveal_button()),
            lambda f: _page_name(f) in PLAY_PAGE_NAMES
                and (_page_name(f) != _gs.PAGE_REVEAL
                     or f.reveal_kind != previous),
            f"{previous}未确认转场", seconds=16),
        pages={_gs.PAGE_REVEAL},
        target_pages=PLAY_PAGE_NAMES,
        detail={"reveal_kind": previous})


# ---- 路由表（页中文名 → 路由函数；表本身就是契约）----

PAGE_ROUTES = {
    _gs.PAGE_MODES: _route_modes,
    _gs.PAGE_END_MATCH_CONFIRM: _route_end_match_confirm,
    _gs.PAGE_RANK: _route_rank,
    _gs.PAGE_REWARD_RECEIPT: _route_homepage,
    _gs.PAGE_REWARD_LIMIT: _route_homepage,
    _gs.PAGE_BOARD: _route_board,
    _gs.PAGE_EMPTY_FRONT: _route_empty_front,
    _gs.PAGE_BENCH_FULL: _route_bench_full,
    _gs.PAGE_SHOP: _route_shop,
    _gs.PAGE_TIMED_SHOP: _route_timed_shop,
    _gs.PAGE_RAIL_SHOP: _route_rail_shop,
    _gs.PAGE_BLACK_MARKET: _route_black_market,
    _gs.PAGE_DETAIL: _route_close_detail,
    _gs.PAGE_PARTNER_DETAIL: _route_close_detail,
    _gs.PAGE_EQUIPMENT: _route_close_equipment,
    _gs.PAGE_BATTLE: _route_battle,
    _gs.PAGE_CHOICE: _route_choice,
    _gs.PAGE_TREASURY: _route_treasury,
    _gs.PAGE_DANCE: _route_employee_event,
    _gs.PAGE_RANGER: _route_employee_event,
    _gs.PAGE_SVAROG_MODIFICATION: _route_special_event,
    _gs.PAGE_DRAGON_CLEANSE: _route_dragon_cleanse,
    _gs.PAGE_GARDEN: _route_board_effect,
    _gs.PAGE_HACK: _route_board_effect,
    _gs.PAGE_HALO_TIP: _route_halo_tip,
    _gs.PAGE_HALO_INFO: _route_halo_info,
    _gs.PAGE_HALO: _route_halo,
    _gs.PAGE_HALO_DETAIL: _route_close_halo_detail,
    _gs.PAGE_HALO_REPLACE: _route_cancel_halo_replacement,
    _gs.PAGE_HALO_MENTOR: _route_halo_mentor,
    _gs.PAGE_TEA: _route_tea,
    _gs.PAGE_NODE_RESULT: _route_result_page,
    _gs.PAGE_MATCH_RESULT: _route_result_page,
    _gs.PAGE_CONFIRM_FIGHT: _route_confirm_fight,
    _gs.PAGE_REVEAL: _route_reveal,
    _gs.PAGE_OPENING_INTRO: _route_opening_intro,
    _gs.PAGE_BOSS_PREVIEW: _route_boss_preview,
}


def _after_route(game, before_name, before_stage, result):
    """§173 转场后处理：节点完成武装商店预期 / 预期过期。

    - before 是转场节点（战斗/节点结算/选择/说明/事件）：
      武装一次性预期（五种商店全含），stage 取返回帧 stage
      （读不到退 before stage），from_page 记来源节点。返回帧
      已是商店时下一轮路由 gate 消费；返回 UNKNOWN 过渡帧
      预期保留；返回备战且商店面板开着 prepare gate 消费。
    - before 是备战（prepare 一轮完成）且返回帧无商店：预期
      过期清除（转场后没开店，之后商店不再算转场自开）。
    - before 是商店页：gate 已消费，残留预期清除防祝福下店。
    其余页（详情关闭等）不动预期。异常路由不经此处（不武装）。
    """
    try:
        # §174 boss 预告预期：转场节点完成落 boss 节点、或
        # 从 boss 前节点（1-8/2-6/3-6）转场出发，武装一次
        # 性预期，横幅出现记 expected 不暂停（同 §173 口径）。
        from custom.core import boss_preview_page as _bp
        from custom.core.shop_status import TRANSITION_SOURCE_BY_PAGE
        if before_name in TRANSITION_SOURCE_BY_PAGE:
            _result_stage = getattr(result, "stage", None)
            _boss_stage = (_result_stage if _result_stage in _gs.BOSS_STAGES
                           else _gs.BOSS_STAGE_BY_PRE_BOSS.get(before_stage))
            if _boss_stage is not None:
                _bp.arm_boss_preview_expectation(
                    game, _boss_stage, from_page=before_name,
                    from_stage=before_stage)
        elif before_name == _gs.PAGE_BOARD and before_stage in _gs.BOSS_STAGES:
            # boss 节点备战已展开，预告 episode 已过，清残留预期。
            _bp.clear_boss_preview_expectation(game)
    except Exception:
        pass
    try:
        from custom.core import shop_status as _ss
        source = _ss.TRANSITION_SOURCE_BY_PAGE.get(before_name)
        if source is not None:
            _result_stage = getattr(result, "stage", None)
            _next_plane = _gs.NEXT_PLANE_FIRST_STAGE.get(before_stage)
            # §335 位面转场：boss 节点转场完成已落下一面首节点，
            # 或返回未知过渡帧（stage 读不到）——登记窄预期：
            # 只认下一面首节点普通商店 exact stage、多活一轮
            # 备战（延迟自开实锤 03:15:20 无店 -> 03:15:30 开店）。
            # 返回仍是 boss stage（说明页等）走通用预期不冒充跨面。
            # §427 位面预览(reveal)落下一面首节点同 §335:
            # 13:42:43 reveal 3-1 武装通用 auto_after_reveal
            # survive=0,收奖励一轮过期,13:42:51 商店自开
            # unknown 暂停。reveal 页 before_stage 已是首节点,
            # _next_plane 查不到,按结果 stage 认首节点窄预期。
            _reveal_plane = (
                before_name == _gs.PAGE_REVEAL
                and _result_stage in _gs.NEXT_PLANE_FIRST_STAGE.values())
            if _reveal_plane or (_next_plane is not None and (
                    _result_stage == _next_plane
                    or (_result_stage is None and _page_name(result)
                        in (_gs.PAGE_UNKNOWN, _gs.PAGE_CONFLICT, None)))):
                _ss.arm_shop_expectation(
                    game, _gs.SHOP_PROV_AUTO_AFTER_PLANE_TRANSITION,
                    stage=_next_plane or _result_stage, from_page=before_name,
                    kinds={_gs.SHOP_NORMAL}, exact_stage=True,
                    survive_board_rounds=1)
            elif before_name == _gs.PAGE_REVEAL \
                    and _result_stage is not None \
                    and _ss.shop_kind(result) is None:
                # §432 reveal 落已知节点（3-7 实锤）：通用
                # auto_after_reveal survive=0 被收奖励一轮
                # 过期，商店延迟自开 unknown 暂停。同 §427
                # 窄预期：只认本节点 normal exact、多活一轮。
                _ss.arm_shop_expectation(
                    game, _gs.SHOP_PROV_AUTO_AFTER_REVEAL,
                    stage=_result_stage, from_page=before_name,
                    kinds={_gs.SHOP_NORMAL}, exact_stage=True,
                    survive_board_rounds=1)
            elif before_name in (_gs.PAGE_BATTLE,
                                 _gs.PAGE_NODE_RESULT) \
                    and _result_stage is not None \
                    and _ss.shop_kind(result) is None \
                    and (_result_stage
                         == _gs.next_stage(before_stage)
                         or before_name == _gs.PAGE_NODE_RESULT):
                # §394 战斗结算落下一节点备战（节点结算帧
                # stage 已推进到下一节点，14:51 实锤 3-6）：
                # 商店延迟到收奖励备战一轮后才自开，通用
                # 预期会被该轮过期。窄预期只认本节点
                # normal exact、多活一轮备战；落商店帧仍
                # 走通用预期（特殊店同口径不收窄）。
                _ss.arm_shop_expectation(
                    game,
                    _gs.SHOP_PROV_AUTO_AFTER_BATTLE_RESULT,
                    stage=_result_stage, from_page=before_name,
                    kinds={_gs.SHOP_NORMAL}, exact_stage=True,
                    survive_board_rounds=1)
            else:
                _ss.arm_shop_expectation(
                    game, source,
                    stage=_result_stage or before_stage,
                    from_page=before_name)
        elif before_name == _gs.PAGE_BOARD:
            if _ss.shop_kind(result) is None:
                _ss.expire_or_survive_board_round(
                    game, stage=getattr(result, "stage", None)
                    or before_stage)
        elif before_name in _gs.SHOP_KIND_BY_PAGE:
            # 商店 episode 结束（返回无商店帧）才清预期；收店
            # 未关/游戏重开返回仍是商店时保留，同一 episode
            # 重复撞见不误判 unknown（§173 live 17:35 1-3）。
            # §204 例外：黑市关店落地备战刚武装的未消费
            # delayed reveal 预期不清除——它等的正是随后
            # 露出的普通商店（16:03 关店 3 秒后露店实锤）；
            # 备战一轮完成无商店由上面 board 分支过期清除，
            # 已消费 reveal 在商店 episode 结束照常清除。
            if _ss.shop_kind(result) is None:
                _exp = getattr(game, "_shop_expectation", None)
                _keep_reveal = (
                    before_name == _gs.PAGE_BLACK_MARKET
                    and isinstance(_exp, dict)
                    and _exp.get("source")
                    == _gs.SHOP_PROV_BLACK_MARKET_CLOSE_REVEAL
                    and not _exp.get("consumed"))
                if not _keep_reveal:
                    _ss.clear_shop_expectation(game)
    except Exception:
        pass
    return result


def play_step(game, frame, hist=None):
    """一轮的节点分发（上游 `_play_step` 等行为版）。

    `hist`：proc_history 注入；不传即 no-op。返 frame，异常原样上抛。
    """
    hist_fn = hist if callable(hist) else _noop_hist
    name = _page_name(frame)
    # §328 诊断:未知页循环时 coin_log 无路由记录,入口记
    # page 名+光环锚,下轮实锤卡在哪条路。
    if name in (_gs.PAGE_UNKNOWN, _gs.PAGE_CONFLICT, None):
        try:
            from custom.core.coin_actions import _log
            from custom.core.prepare import halo_board_anchored
            _log("play_step_unknown_entry", True,
                 stage=getattr(frame, "stage", None),
                 native_page=name,
                 halo_anchored=halo_board_anchored(frame))
        except Exception:
            pass
    try:
        from custom.core import trace as _trace
        _trace.record("route", name,
                      {"stage": getattr(frame, "stage", None)})
        if name == _gs.PAGE_BATTLE:
            # §92 兜底触发：没经出战确认页直接进战斗时首见 emit
            # （同 stage 与 confirm 路径共享去重键，只发一包）。
            _trace.emit_battle("battle_page",
                               getattr(frame, "stage", None), game)
    except Exception:
        pass
    # §327 金币结算页连胜观测：游戏自带连胜×N 行，见页
    # 解析记 log（同 stage+连胜去重），不改路由不点任何钮。
    if name in (_gs.PAGE_REVEAL, _gs.PAGE_UNKNOWN,
                _gs.PAGE_CONFLICT, None):
        try:
            from custom.core import battle_stats as _bs
            _texts = [getattr(lb, "text", "")
                      for lb in frame.texts((555, 120, 1370, 520))]
            _streak = _bs.parse_settlement_streak(_texts)
            if _streak is not None:
                _key = (getattr(frame, "stage", None),
                        _streak["streak"],
                        _streak["losing_streak"])
                if getattr(game, "_settlement_streak_seen",
                           None) != _key:
                    game._settlement_streak_seen = _key
                    from custom.core import coin_actions as _ca
                    _ca._log("settlement_streak", True,
                             stage=_key[0], **_streak)
        except Exception:
            pass
    if name in (_gs.PAGE_REVEAL, _gs.PAGE_UNKNOWN, _gs.PAGE_CONFLICT, None):
        try:
            from custom.core.opening_intro_page import is_opening_intro
            if is_opening_intro(frame):
                return _after_route(game, name, getattr(frame, "stage", None),
                                    _route_opening_intro(game, frame, hist_fn))
        except Exception as exc:
            if getattr(exc, "_m7a_paused", False):
                raise
            _hook_pause_raise("opening_intro_error", exc, game=game,
                              page=name)
    # §174 强敌来袭优先于路由表：横幅原生分类在 UNKNOWN/
    # REVEAL 间闪烁（reveal_button 读到即 REVEAL 节点说明），
    # 双锚定认出先走 boss 节点点击空白，不落 _route_reveal
    # 通用路（17:58 live 靠 REVEAL 路过、无 boss log）。
    if name in (_gs.PAGE_REVEAL, _gs.PAGE_UNKNOWN, _gs.PAGE_CONFLICT, None):
        try:
            from custom.core.boss_preview_page import is_boss_preview
            if is_boss_preview(frame):
                return _after_route(game, name, getattr(frame, "stage", None),
                                    _route_boss_preview(game, frame, hist_fn))
        except Exception as exc:
            if getattr(exc, "_m7a_paused", False):
                raise
            _hook_pause_raise("boss_preview_error", exc, game=game,
                              page=name)
    # §175 合成确认弹窗模态节点优先于页面路由：弹窗压在
    # 备战/商店上时 page 可能仍判备战/商店、也可能 UNKNOWN
    # （18:00 1-9 实锤 UNKNOWN 暂停），双锚定认出先展开
    # 合成下半段确认，父页面下一轮重新感知。战斗页不查。
    if name != _gs.PAGE_BATTLE:
        try:
            from custom.core.synth_dialog_page import is_synth_dialog
            if is_synth_dialog(frame):
                return _after_route(game, name, getattr(frame, "stage", None),
                                    _route_synth_dialog(game, frame, hist_fn))
        except Exception as exc:
            if getattr(exc, "_m7a_paused", False):
                raise
            _hook_pause_raise("synth_dialog_error", exc, game=game,
                              page=name)
    # §273 茶歇感知先行：五态确知即进茶歇状态机，不靠
    # 原生 page 分菜单/子页。亲历入口判定：本进程上一轮
    # 确知非茶歇、本轮进茶歇=亲历开始（对话未做）；首轮
    # 即茶歇菜单=接管无证据，状态机暂停拍板。战斗页不查。
    if name != _gs.PAGE_BATTLE:
        try:
            from custom.core.tea_machine import perceive as _tea_perceive
            _tea_state = _tea_perceive(frame)["state"]
        except Exception:
            _tea_state = "unknown"
        _prev_seen = getattr(game, "_prev_seen_tea", False)
        _prev_was_tea = getattr(game, "_prev_was_tea", False)
        if _tea_state != "unknown":
            if _prev_seen and not _prev_was_tea:
                game._witnessed_tea_entry = True
            elif not _prev_seen:
                game._witnessed_tea_entry = False
            game._prev_seen_tea = True
            game._prev_was_tea = True
            return _after_route(game, _gs.PAGE_TEA,
                                getattr(frame, "stage", None),
                                _route_tea(game, frame, hist_fn))
        game._prev_seen_tea = True
        game._prev_was_tea = False
        game._witnessed_tea_entry = False
    # §245/§255/§308 选择浮层标题分类先行：模态浮层
    # 盖住备战时原生 page 可能仍判备战（02:41 投资、
    # 12:27 遭遇、20:01 控制台 unknown_gate 误触发），
    # 标题确知先路由对应 handler，不进 prepare 星级门。
    # 战斗页不查。
    if name != _gs.PAGE_BATTLE:
        try:
            from custom.core.title_classify import \
                choice_overlay_kind
            _inv_kind = choice_overlay_kind(frame, name)
        except Exception:
            _inv_kind = None
        if _inv_kind is not None and name != _gs.PAGE_CHOICE:
            # §308 按 kind 路由专用 handler：控制台/花园/
            # 光环等不落 _route_choice 未知标题门，其余
            # （投资/遭遇/武装箱/星徽/补给…）走选择机。
            _overlay_route = {
                "silver_wolf_console": _route_board_effect,
                "garden": _route_board_effect,
                "halo": _route_halo,
                "svarog_modification": _route_special_event,
                "dragon_cleanse": _route_dragon_cleanse,
                "dream_weave": _route_employee_event,
                "ranger_appointment": _route_employee_event,
                "treasury": _route_treasury,
                "bond_choice": _route_bond_choice,
            }.get(_inv_kind, _route_choice)
            try:
                from custom.core.coin_actions import _log
                _log("encounter_overlay_route"
                     if _inv_kind == "encounter"
                     else "investment_overlay_route"
                     if _inv_kind.startswith("investment")
                     else "choice_overlay_route", True,
                     stage=getattr(frame, "stage", None),
                     native_page=name, title_kind=_inv_kind)
            except Exception:
                pass
            return _after_route(
                game, _gs.PAGE_CHOICE,
                getattr(frame, "stage", None),
                _overlay_route(game, frame, hist_fn))
    # §407 商店弹窗盖棋盘先行：开拓/黑市标题确知而原生
    # page 判备战（19:38:24 3-5 开拓弹窗盖前排），先路由
    # 商店 handler 处理/关店，不进 prepare 星级门；关店后
    # 新鲜无遮挡帧重读重跑门。原生页已是商店页走页路由。
    if name != _gs.PAGE_BATTLE and name not in (
            _gs.PAGE_RAIL_SHOP, _gs.PAGE_BLACK_MARKET):
        try:
            from custom.core.title_classify import \
                occluding_shop_kind
            _shop_kind = occluding_shop_kind(frame, name)
        except Exception:
            _shop_kind = None
        if _shop_kind is not None:
            from custom.core.coin_actions import _log
            _log("occluding_shop_route", True,
                 stage=getattr(frame, "stage", None),
                 native_page=name, title_kind=_shop_kind)
            return _after_route(
                game,
                _gs.PAGE_RAIL_SHOP if _shop_kind == "rail_shop"
                else _gs.PAGE_BLACK_MARKET,
                getattr(frame, "stage", None),
                (_route_rail_shop if _shop_kind == "rail_shop"
                 else _route_black_market)(game, frame, hist_fn))
    # §328:备战光环态(选择主角钮)原生 page=UNKNOWN,
    # 双锚确知走 stall 进光环,不落 _expect/recover
    # blind click 循环。§375 双锚不看原生 page 名：
    # 接管落预览棋盘 page 判备战时 prepare 提前回帧、
    # _expect 仍 blind click 循环（01:32-01:34 实锤），
    # 双锚同现即确知光环态，任何 page 名都路由。
    if name != _gs.PAGE_BATTLE:
        # §446 投资待选恢复：手动关投资页回备战后右上
        # 「返回投资策略选择」在场即待选事实，原生 page 常
        # 判 UNKNOWN、prepare/商店路由都到不了（2026-12-21
        # 18:26-18:33 商店打不开+unknown blind click 循环）。
        # 任何 page 名确知标签即点回投资页，下一轮 choice 机
        # investment handler 识别三卡继续（§445 刷新+decide，
        # 未关重试 §446）。备战页同路由，hooks 门作第二道。
        try:
            _inv_back = frame.find("返回投资策略选择")
            if _inv_back is None:
                _inv_back = frame.find("返回投资", contains=True)
        except Exception:
            _inv_back = None
        if _inv_back is not None:
            from custom.core.coin_actions import _log, click_point
            _log("investment_return_route", True,
                 stage=getattr(frame, "stage", None),
                 native_page=name,
                 point=list(_inv_back.point))
            click_point(tuple(_inv_back.point), settle=0.8,
                        label="investment_return")
            import time as _time_inv
            _time_inv.sleep(0.8)
            return _after_route(
                game, _gs.PAGE_CHOICE,
                getattr(frame, "stage", None),
                game._observe())
        # §375 中断挑战离开框（ESC 误开）专用路由：
        # 暂时离开+放弃并结算同现确知，点右上 X 关
        # （§358 几何），绝不点两按钮，不落 blind click。
        try:
            _leave = frame.find("暂时离开", contains=True)
            _abandon = frame.has("放弃并结算", contains=True)
        except Exception:
            _leave, _abandon = None, False
        if _leave is not None and _abandon:
            from custom.core.coin_actions import _log
            from custom.core.special_shop import _click_custom
            _log("leave_dialog_close_route", True,
                 stage=getattr(frame, "stage", None),
                 native_page=name)
            _click_custom(
                (_leave.point[0] + 298, _leave.point[1] - 404),
                "halo_leave_dialog_close")
            import time as _time
            _time.sleep(0.8)
            return _after_route(
                game, _gs.PAGE_BOARD,
                getattr(frame, "stage", None),
                game._observe())
        try:
            from custom.core.prepare import (
                advance_existing_team as _advance_halo,
                halo_board_anchored as _halo_anchored)
            if not _halo_anchored(frame) and \
                    getattr(frame, "stage", None) and \
                    not getattr(game, "_halo_anchor_diag", False):
                # §375 锚未命中诊断（每进程一次）：记各锚
                # 读数+右上/右下文本，定 OCR 漏读哪路。
                game._halo_anchor_diag = True
                from custom.core.coin_actions import _log
                def _has(t):
                    try:
                        return bool(frame.has(t, contains=True))
                    except Exception as e:
                        return repr(e)[:60]
                def _texts(area):
                    try:
                        return [getattr(x, "text", "")
                                for x in frame.texts(area)][:12]
                    except Exception as e:
                        return [repr(e)[:60]]
                _log("halo_anchor_diag", True,
                     stage=getattr(frame, "stage", None),
                     native_page=name,
                     has_prepare=_has("备战阶段"),
                     has_choose=_has("选择主角"),
                     has_return=_has("返回主角选择"),
                     preview=_has("halo_preview"),
                     top_right=_texts((1500, 0, 1920, 160)),
                     bottom_right=_texts((1500, 650, 1920, 850)))
            if _halo_anchored(frame):
                from custom.core.coin_actions import _log
                _log("halo_board_anchor_route", True,
                     stage=getattr(frame, "stage", None),
                     native_page=name)
                return _after_route(
                    game, _gs.PAGE_BOARD,
                    getattr(frame, "stage", None),
                    _advance_halo(game, hist_fn))
        except Exception as exc:
            if getattr(exc, "_m7a_paused", False):
                raise
            _hook_pause_raise("halo_board_anchor_error", exc,
                              game=game, page=name)
    route = PAGE_ROUTES.get(name)
    if route is not None:
        return _after_route(game, name, getattr(frame, "stage", None),
                            route(game, frame, hist_fn))
    # §100 结算页：UNKNOWN/CONFLICT 但宽区识别为结算页 → 点空白推进
    # 后交上游按钮流程，不落 _expect 等待/UNKNOWN 恢复。
    # §101 第二块：结算页处理异常 pause+raise，不吞错落 _expect。
    try:
        from custom.core.settlement_page import (
            handle_settlement_page, is_settlement_page)
        if is_settlement_page(frame):
            return _after_route(game, name, getattr(frame, "stage", None),
                                handle_settlement_page(game, frame, hist_fn))
    except Exception as exc:
        from custom.core import coin_actions as _ca
        if getattr(exc, "_m7a_paused", False):
            raise
        _hook_pause_raise("settlement_page_error", exc, game=game,
                             page=name)
    return _after_route(game, name, getattr(frame, "stage", None),
                        game._expect(
                            lambda f: _page_name(f) in RECOVERABLE_PAGE_NAMES, 20,
                            f"货币战争页面未确认（{name}）"))
