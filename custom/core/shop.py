"""§80-1 商店执行层接管（custom/core/shop.py）。

原生 _shop 的 bomb（审计 S1/S2/A1/A3）：刷新前不查未知栏位、
deferred 节点永久跳过、购买确认只验余额下限、catalog 决定
不开店。本模块接管商店循环与闸门，点击机制复用原生原语
（_open_shop/_close_shop/_settle_shop/_refresh_shop/_action）。

闸门：
- §132 商店位 tagged union（core/shop_slot）：五栏分类为
  售空/角色/装备/已知神迹/首遇神迹/Unknown，证据多路重合
  才确知；Unknown 退避重读耗尽暂停，禁买禁刷；首遇神迹
  暂停定性；已知神迹买不起禁刷新保住。无排除集概念。
- deferred 去拉黑（§101 第二块，supersede 有界拉黑）：商店动作
  失败只跳本轮，同节点连败 3 次 inspect_pause+计数清零，恢复
  后重试，永不整节点放弃。原生 _refresh_shop/_recover_preparation
  add 的 deferred 一律清除（prepare 入口另有 deferred 扫描
  pause+clear 兜底）。
- 购买回执：栏位售空/商品消失且余额不低于 before-cost 才记
  已购买（§107：合并升星并发 +5 收入两例实锤，严格扣费等式
  误报；收入额显式 log buy_verify_income）；余额低于
  before-cost（多扣无解释）记 buy_verify_fail + 截图。
- §107 刷新价 None：2/4 秒退避取新鲜帧重读（同 §103 口径），
  耗尽才 none_pause；每次 miss log 读数细节（刷新标签/栏位
  sold_out/missing/空栏判定）。售空栏显式建模 sold_out_columns，
  缺栏非空才 missing，offers<5 本身不触发 unknown。
- catalog：有 unknown 记录（game._shop_catalog_unknown）必须
  开店复查，不许凭缓存跳过。§98 needs_visit 全 custom 复算
  （审计 A3 残余：catalog.refresh_price=None 时原生短路静默
  不开店，farm 金136 缺爻光直接开战实证）：刷新价未知显式
  log + 重访重读（同签名有界 2 次），每次判定记
  shop_needs_visit 决策事件（去重），trace 包自然带上。
- §98 尾部标点噪声通用剥离：名字尾缀 ?/？/!/！/。/… 等
  标点且剥后命中已知集才归一（赛飞儿? 实证）；已知集无
  标点尾缀真名（角色/装备/神迹全查），不误剥。
- §83 删 cap6 后机制护栏：同一商店五卡不变连续 2 次停
  （shop_refresh_unchanged）；刷新价读不到记 refresh_price_unknown
  不静默 break；每次刷新记 shop_refresh_count（单节点总数可见）。
  无策略性刷新上限。
- 截图时机：offers 读取时缓存商店展开帧（cache_shop_frame），
  神迹首遇暂停截图用缓存帧——判定走 catalog 复算时商店已收起，
  现截截不到商店（2026-12-13 21:34 月七实证）。
"""

import logging
import pathlib
from dataclasses import replace

log = logging.getLogger(__name__)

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

    # §340 期望值进 detail：前置失败时与 contracts 的
    # actual_page/actual_stage 对照，一眼定哪一路不符。
    _detail = dict(detail or {})
    if pages is not None:
        _detail.setdefault("expected_pages", sorted(pages))
    if stage is not None:
        _detail.setdefault("expected_stage", stage)
    run_intent(Intent(kind, label, precondition=_pre, act=_act,
                      sense=_sense, postcondition=_post,
                      detail=_detail),
               frame_status(game, frame), game=game)
    return box["result"]


MAX_SHOP_FAILURES = 3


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

_CACHED_SHOP_FRAME = None


# ---------------------------------------------------------------- 截图缓存

def cache_shop_frame(frame):
    """缓存最近一帧商店展开画面（供暂停截图用判定帧）。"""
    global _CACHED_SHOP_FRAME
    _CACHED_SHOP_FRAME = frame
    return frame


def cached_shop_frame():
    return _CACHED_SHOP_FRAME


def reset_match(game=None):
    """§100 跨局清：缓存商店帧+game 侧 gate/计数/去重/catalog 标记。"""
    global _CACHED_SHOP_FRAME
    _CACHED_SHOP_FRAME = None
    if game is not None:
        game._custom_shop_gate = ShopFailureGate()
        game._needs_visit_log_seen = set()
        game._needs_visit_price_unknown = {}
        game._shop_catalog_unknown = False


def save_cached_shop_shot(tag):
    """把缓存的商店帧存成截图，返回路径；无缓存/失败返回 None。"""
    frame = _CACHED_SHOP_FRAME
    if frame is None:
        return None
    try:
        from custom.core import coin_actions

        return coin_actions._save_frame_png(frame, tag)
    except Exception:
        return None


# ---------------------------------------------------------------- 纯判定

def column_states(frame, offers):
    """五栏显式状态（§107）：offer/sold_out/missing。

    缺栏且空栏=sold_out（已售空，正常，offers<5 不触发
    unknown）；缺栏非空=missing（感知丢栏，未知商品可能被吞）；
    空栏判定抛错按 missing（fail-closed，不冒充售空）。"""
    columns = {getattr(o, "column", None) for o in offers or ()}
    states = {}
    for column in range(5):
        if column in columns:
            states[column] = "offer"
            continue
        try:
            empty = frame.shop_slot_empty(column)
        except Exception:
            empty = False
        states[column] = "sold_out" if empty else "missing"
    return states


def sold_out_columns(frame, offers):
    return [c for c, v in column_states(frame, offers).items()
            if v == "sold_out"]


def missing_columns(frame, offers):
    """缺栏且非空栏的栏号（感知丢栏，未知商品可能被吞）。"""
    return [c for c, v in column_states(frame, offers).items()
            if v == "missing"]


def refresh_blocked(frame, offers, slots=None):
    """刷新闸（§132 tagged union）：unknown/首遇神迹/已知神迹
    在场禁刷新；全确知（角色/装备/售空）才放行。slots 未给
    时按 frame 现场分类。返回 (blocked, detail)。"""
    if slots is None:
        from custom.core.shop_classify import classify_shop_slots
        slots, _crops = classify_shop_slots(frame, offers)
    from custom.core.shop_slot import refresh_block_detail
    detail = refresh_block_detail(slots)
    return (detail is not None), (detail or {})


def buy_income(before_gold, cost, after_gold):
    """并发收入额 = after-(before-cost)；任一未知返 None。"""
    if before_gold is None or cost is None or after_gold is None:
        return None
    return after_gold - (before_gold - cost)


def buy_verified(before_gold, cost, after_gold, slot_gone):
    """购买回执（§107）：栏位售空/消失 + 收入额非负。

    21:36 托帕&账账 15-1→19、21:40 知更鸟·晴歌 50-2→53，
    两例 slot_gone 且恰 +5 并发收入（合并升星时点），严格
    扣费等式误报 buy_verify_fail。售空是购买正证据，收入只
    能为正；收入额为负=多扣无解释，仍 fail。"""
    income = buy_income(before_gold, cost, after_gold)
    return income is not None and income >= 0 and bool(slot_gone)


def refresh_status(frame):
    """§169 统一刷新 UI status（game_state.shop_refresh_status）。

    执行层递归展开口径：每轮新鲜帧先展开感知节点定 status，
    再按 kind 分支——free cost=0、paid cost=金价、auto 不可
    手动点、unknown 退避/暂停。status 不删，AST 展开读它。"""
    from custom.core import game_state as _gs
    return _gs.shop_refresh_status(frame)


def refresh_price_second_read(frame):
    """兼容入口：投票实现已抽感知单点 core/refresh_price（§220），
    status 吸收投票后店内/catalog 不再各读一遍；保留此名供
    旧测试/调用方，逻辑只有一份。"""
    try:
        from custom.core.refresh_price import paid_refresh_price_votes
    except ImportError:
        import importlib.util
        _p = pathlib.Path(__file__).with_name("refresh_price.py")
        _spec = importlib.util.spec_from_file_location(
            "refresh_price", _p)
        _mod = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        paid_refresh_price_votes = _mod.paid_refresh_price_votes
    return paid_refresh_price_votes(frame)


def refresh_price_detail(frame, offers):
    """刷新价读数细节（§107 log）：标签/栏位状态/空栏判定。

    原生 shop_refresh_price 两步：find 刷新标签 + number 读价，
    任一 miss 返 None 且无细节。log 带标签文本与五栏状态，
    下次 miss 直接定位是标签没找到还是数字没读出。"""
    detail = {"offers": [getattr(o, "name", None) for o in offers or ()],
              "offer_columns": [getattr(o, "column", None)
                                for o in offers or ()]}
    try:
        states = column_states(frame, offers)
        detail["column_states"] = {str(c): v for c, v in states.items()}
        detail["sold_out_columns"] = [c for c, v in states.items()
                                      if v == "sold_out"]
        detail["missing_columns"] = [c for c, v in states.items()
                                     if v == "missing"]
    except Exception as exc:
        detail["column_states_error"] = repr(exc)[:120]
    try:
        from tasks.weekly import currency_wars_ui as ui
        area, labels = ui.SHOP_REFRESH, ui.SHOP_REFRESH_LABELS
        cost_area = ui.SHOP_REFRESH_COST
    except Exception:
        area, labels = (1540, 451, 1700, 564), ("刷新", "免费刷新", "千星刷新")
        cost_area = (1594, 505, 1670, 558)
    detail["refresh_area"] = list(area)
    detail["refresh_cost_area"] = list(cost_area)
    try:
        label = frame.find(*labels, area=area)
        detail["refresh_label"] = getattr(label, "text", None)
        detail["refresh_label_point"] = (
            list(label.point) if label is not None
            and getattr(label, "point", None) else None)
    except Exception as exc:
        detail["refresh_label"] = None
        detail["refresh_label_error"] = repr(exc)[:120]
    try:
        detail["refresh_area_texts"] = [
            getattr(t, "text", None) for t in frame.texts(area)]
    except Exception as exc:
        detail["refresh_area_texts_error"] = repr(exc)[:120]
    return detail


class ShopFailureGate:
    """有界重试计数（§101 第二块去拉黑）：同节点连败达限即清零
    并返 True（调用方 inspect_pause），恢复后照常重试。"""

    def __init__(self, limit=MAX_SHOP_FAILURES):
        self.limit = limit
        self._fails = {}

    def note_failure(self, stage):
        n = self._fails.get(stage, 0) + 1
        if n >= self.limit:
            self._fails[stage] = 0
            return True
        self._fails[stage] = n
        return False

    def note_success(self, stage):
        self._fails.pop(stage, None)

    def failures(self, stage):
        return self._fails.get(stage, 0)


def _gate(game):
    gate = getattr(game, "_custom_shop_gate", None)
    if gate is None:
        gate = game._custom_shop_gate = ShopFailureGate()
    return gate


def _log(action, ok=True, **detail):
    try:
        from custom.core import coin_actions

        coin_actions._log(action, ok, **detail)
    except Exception as exc:  # §332 删原生改显式 log：log 本身
        # 失败不能再静默吞，stderr 明示（B 级基础设施）。
        import sys as _sys
        print(f"[EXC]shop_log_failed action={action} "
              f"error={exc!r}", file=_sys.stderr)



def _merge_purchase(board, offer):
    """§332 带星判定：elation 走全局要购买注册表（删原生
    strategy.merge_purchase 调用），显式 log 定性；其余 mode
    暂沿原生分发（非 live，不在本节范围）。"""
    try:
        from custom.core.mode import strategy_name as _sn
        if _sn() == "qianxing_elation":
            from custom.strategies import qianxing_elation as _qe
            result = _qe.merge_purchase_custom(board, offer)
            _log("merge_purchase_custom", True,
                 stage=getattr(board, "stage", None),
                 name=getattr(offer, "name", None),
                 merge_pair=bool(result),
                 source="want_to_buy_registry",
                 native_deleted="strategy.merge_purchase")
            return result
    except Exception as exc:
        _log("exception_swallowed", False, tag="[EXC]",
             msg="[EXC]merge_purchase_custom",
             reason="merge_purchase_custom",
             name=getattr(offer, "name", None),
             error=repr(exc)[:200])
        raise
    from tasks.weekly import currency_wars_strategy as strategy
    return strategy.merge_purchase(board, offer)


def buy_blocked_bench_full(empty_bench_count, slot_kind,
                           merge_pair=False):
    """买入前置：无备战空位只拦不能自动合成的角色（§320）。

    用户 2026-12-19 定性推翻 §230 合并对部分：没空间也能
    买带星标人物自动合成——merge_pair（已持两张同名 1 星、
    商店第三张）买入即自动合成腾位，不需要备战空位。
    §230 当时点击无反应应是点击/感知事故，不是游戏规则。
    非合并角色满席仍拦（回 prepare 腾位）；神迹/装备不占
    备战位，不受此门。§330 买人=吃格子工具，判定走
    slot_tools 规划器（merge_pair 净腾格豁免）。"""
    if slot_kind != "character":
        return False
    from custom.core.slot_tools import plan_slot
    return plan_slot(empty_bench=empty_bench_count,
                     eat_tool="buy_person",
                     merge_pair=merge_pair)["action"] == "defer_eat"


def shop_gate_skip_reason(*, deferred, shop_needed, gold, lineup,
                          has_bench_space, can_merge,
                          bench_full_blocked=False):
    """§109 prepare 商店门前置闸 skip 原因（纯函数，log 用）。

    判定顺序与 prepare 原短路链一致；全过返 None（再走
    shop_needs_visit 决策，其 reason 由 shop_needs_visit log）。
    只解释、不改判定：100 金出战案（2026-12-14 3-5）refresh
    未按且 log 无原因，事后只能推断相位推进——此后每种
    skip 都有名。"""
    if deferred:
        return "deferred_shop"
    if not shop_needed:
        return "shop_needed_false"
    if gold is None:
        return "gold_unknown"
    if gold <= 0 and not lineup:
        return "gold_zero_no_lineup"
    if not has_bench_space and bench_full_blocked:
        # §230 闩锁：本 stage 已实证满备战买角色被拦且腾位
        # 无候选，catalog_unknown 复活也不许再进店空转；
        # 腾出空位或换 stage 后闩锁自然失效（prepare 传参）。
        return "bench_full_blocked_no_space"
    if not has_bench_space and not can_merge:
        return "no_bench_space_no_merge"
    return None


def log_shop_skip(game, *, stage, reason, gold, shop_needed,
                  has_bench_space, can_merge, refreshes):
    """§109 商店 skip log（coin_log，去重）：同签名只记一次，
    记 game._last_shop_skip 供 GUARD 入口 log 引用。"""
    detail = {"stage": stage, "reason": reason, "gold": gold,
              "shop_needed": bool(shop_needed),
              "has_bench_space": bool(has_bench_space),
              "can_merge": bool(can_merge), "refreshes": refreshes}
    game._last_shop_skip = detail
    key = tuple(detail[k] for k in
                ("stage", "reason", "gold", "shop_needed",
                 "has_bench_space", "can_merge", "refreshes"))
    seen = getattr(game, "_shop_skip_log_seen", None)
    if seen is None:
        seen = game._shop_skip_log_seen = set()
    if key not in seen:
        seen.add(key)
        _log("prepare_shop_skip", True, **detail)
    return detail

# ---------------------------------------------------------------- §112 意图回执
def set_pending_intent(game, kind, stage, **detail):
    """记未执行商店意图（refresh/buy/重访）。意图有回执才清：
    pressed/bought/no_refresh_decision 清；丢弃/被闸挡保留，
    prepare 复评不得用 shop_needed 历史旗推翻（§109/§112）。"""
    intent = {"kind": kind, "stage": stage, **detail}
    game._pending_shop_intent = intent
    return intent


def clear_pending_intent(game, reason):
    intent = getattr(game, "_pending_shop_intent", None)
    if intent is not None:
        _log("shop_intent_cleared", True, reason=reason, intent=intent)
    game._pending_shop_intent = None
    return intent


def pending_intent(game, stage=None):
    intent = getattr(game, "_pending_shop_intent", None)
    if intent is None:
        return None
    if stage is not None and intent.get("stage") not in (None, stage):
        return None
    return intent


def guard_block_reason(game, board, experience_price=None):
    """§112/§341 出战前金币硬闸：未执行意图在案，或金≥100 且仍有
    窗口内缺失成员/满席一买升级意图 → 不许开战（回循环执行或暂停）。
    金<100 且无意图、或缺失全在窗口外 → 放行
    （带钱是策略确认，fixed_point 由 guard log 证明）。"""
    # §529 商店闩锁与金币闸打架：低监督本 stage 商店未知
    # 闩锁跳过=本阶段无花费路径（shop_step 闩锁直返、
    # needs_visit 判 False 清意图），guard 再按金≥100+缺人
    # 拦开战只会空转到 loop_cap（2-4 金127 实锤 63 轮）。
    # 闩锁同 stage 直接放行并 log 一次；主线无闩锁不变。
    try:
        from custom.core import low_supervision as _ls529
        if (_ls529.enabled() and getattr(
                game, "_low_supervision_shop_unknown_stage", None)
                == getattr(board, "stage", None)):
            _seen529 = getattr(game, "_guard_latched_log_seen", None)
            if _seen529 is None:
                _seen529 = game._guard_latched_log_seen = set()
            _key529 = (getattr(board, "stage", None),
                       getattr(board, "gold", None))
            if _key529 not in _seen529:
                _seen529.add(_key529)
                _log("guard_gold_latched_skip", True,
                     stage=_key529[0], gold=_key529[1])
            return None
    except Exception:
        pass
    intent = pending_intent(game, getattr(board, "stage", None))
    # refresh_blocked_unknown（已知神迹买不起保住/未知候选待定性）
    # 是有意禁刷新，意图在案但不堵开战，否则保神迹变死锁。
    if intent is not None and intent.get("kind") != "refresh_blocked_unknown":
        return {"reason": "pending_shop_intent", "intent": intent,
                "gold": getattr(board, "gold", None)}
    gold = getattr(board, "gold", None)
    if gold is None or gold < 100:
        return None
    try:
        # 花费意图摘要按 mode 分发（§520：bond_farm 摘要看
        # 目标成员，elation 摘要含火花/银狼999 缺失）。
        from custom.strategies import bond_farm as _bf
        summary = _bf.spend_intent_summary(
            board, experience_price=experience_price)
    except Exception as exc:
        # §133b fail-open 修复：硬闸算不出=未知，log+拦开战，
        # 不许返 None 放行（审计 A 类优先项）。
        _log("exception_swallowed", False, tag="[EXC]",
             msg="[EXC]guard_block_reason",
             reason="guard_block_reason", gold=gold,
             error=repr(exc)[:200])
        return {"reason": "guard_error_unknown", "gold": gold,
                "error": repr(exc)[:200]}
    if summary["missing_window"] or summary["one_buy_level"]:
        return {"reason": "gold_excess_with_spend_intent",
                "gold": gold, "summary": {
                    k: summary[k] for k in
                    ("missing_window", "missing_all")},
                "one_buy_level": summary["one_buy_level"]}
    return None


# ---------------------------------------------------------------- catalog

def shop_needs_visit(game, board, refreshes, price):
    """§98 全 custom 复算（审计 A3 残余拆除）：不再委托原生
    _shop_needs_visit——其 refresh_price=None 短路静默不开店。
    判定顺序同原生，差异：刷新价未知显式 log + 重访重读
    （同 stage/refreshes/五卡签名有界 2 次，达限 none_pause+
    清零后继续重访）；每次判定记 shop_needs_visit 决策事件（同键去重，
    进事件流供 trace 包）。"""
    stage = getattr(board, "stage", None)
    gold = getattr(board, "gold", None)
    catalog = getattr(game, "shop_catalog", None)
    cat_price = getattr(catalog, "refresh_price", None)
    cat_refreshes = getattr(catalog, "refreshes", None)
    offers = getattr(catalog, "offers", ()) or ()
    detail = {"stage": stage, "gold": gold, "refreshes": refreshes,
              "catalog_is_none": catalog is None,
              "catalog_stage": getattr(catalog, "stage", None),
              "catalog_price": cat_price,
              "catalog_refreshes": cat_refreshes,
              "offers": [getattr(o, "name", None) for o in offers]}

    def decide(decision, reason, **extra):
        key = (stage, refreshes, gold, cat_price, cat_refreshes,
               tuple(detail["offers"]), decision, reason)
        seen = getattr(game, "_needs_visit_log_seen", None)
        if seen is None:
            seen = game._needs_visit_log_seen = set()
        if key not in seen:
            seen.add(key)
            _log("shop_needs_visit", True, decision=decision,
                 reason=reason, **detail, **extra)
        # §112：decision=True 即未执行意图登记，decision=False
        # 是策略确认不动点，清意图。复评翻案须走此登记，不许
        # prepare 历史旗静默推翻。
        game._last_shop_decision = {
            "decision": decision, "reason": reason, "stage": stage,
            "gold": gold, "refreshes": refreshes}
        if decision:
            set_pending_intent(game, reason, stage, gold=gold,
                               refreshes=refreshes)
        else:
            clear_pending_intent(game, "needs_visit_false")
        return decision

    # §519 低监督商店闩锁完整性（TEMP523 正式并入）：本 stage
    # 商店未知耗尽已关店闩锁（shop_step 置旗）后 catalog 恒
    # None，若仍判 needs_visit 会连环 shop_no_catalog_stall
    # 到 guard 才出战。闩锁同 stage 直接判 False 落部署/出战。
    try:
        from custom.core import low_supervision as _ls519
        if (_ls519.enabled() and getattr(
                game, "_low_supervision_shop_unknown_stage", None)
                == stage):
            return decide(
                False, "low_supervision_shop_unknown_latched_skip")
    except Exception:
        pass
    if getattr(game, "_shop_catalog_unknown", False):
        return decide(True, "catalog_unknown")
    if getattr(game, "default_strategy", False):
        return decide(True, "default_strategy")
    if catalog is None or getattr(catalog, "stage", None) != stage:
        # §416 no_catalog 有界：同 stage 连续重访达3次仍无
        # catalog（开店失败/意图死循环，2026-12-20 3-4 误弃
        # 实锤）inspect_pause 拿证据，不无界循环到原生恢复弃局。
        counts = getattr(game, "_no_catalog_counts", None)
        if counts is None:
            counts = game._no_catalog_counts = {}
        counts[stage] = counts.get(stage, 0) + 1
        if counts[stage] >= 3:
            counts[stage] = 0
            _log("shop_no_catalog_stall", False, stage=stage,
                 gold=gold, refreshes=refreshes,
                 catalog_is_none=catalog is None,
                 catalog_stage=getattr(catalog, "stage", None),
                 no_catalog_count=counts[stage])
            from custom.core.pause import inspect_pause
            inspect_pause("shop_no_catalog_stall", game=game,
                          stage=stage, gold=gold,
                          refreshes=refreshes)
        return decide(True, "no_catalog")
    if cat_refreshes != refreshes:
        return decide(True, "refreshes_changed")
    from tasks.weekly import currency_wars_strategy as strategy

    offer = strategy.shop_purchase(board, offers, experience_price=price)
    if offer is not None:
        return decide(True, "would_buy",
                      purchase=getattr(offer, "name", None))
    if cat_price is None:
        # §540 低监督刷新价闩锁：同 stage 重访耗尽已闩锁，
        # 不再重访活锁（would_buy 已在上方先判，买路不挡）。
        try:
            from custom.core import low_supervision as _ls540
            if (_ls540.enabled() and getattr(
                    game, "_low_supervision_refresh_price_stage",
                    None) == stage):
                return decide(
                    False,
                    "low_supervision_refresh_price_latched_skip")
        except Exception:
            pass
        # 刷新价未知：不静默吞。重访开店重读（shop_step 内
        # 仍读不到会记 refresh_price_unknown 并停刷新）。
        counts = getattr(game, "_needs_visit_price_unknown", None)
        if counts is None:
            counts = game._needs_visit_price_unknown = {}
        ckey = (stage, refreshes, tuple(detail["offers"]))
        counts[ckey] = counts.get(ckey, 0) + 1
        if counts[ckey] <= 2:
            _log("refresh_price_unknown", False, stage=stage,
                 refreshes=refreshes, gold=gold,
                 offers=detail["offers"], source="needs_visit",
                 reason="catalog_price_missing",
                 shot=save_cached_shop_shot(
                     "refresh_price_unknown"),
                 revisit=counts[ckey])
            return decide(True, "refresh_price_unknown_revisit",
                          revisit=counts[ckey])
        # §101 第二块：刷新价 None（unknown）有界重访达限 →
        # none_pause+计数清零，恢复后继续重访，永不放弃不开店。
        counts[ckey] = 0
        # §540 低监督耗尽闩锁本 stage 刷新价（不活锁、不猜价）；
        # 主线照旧 none_pause。
        try:
            from custom.core import low_supervision as _ls540b
            if _ls540b.enabled():
                game._low_supervision_refresh_price_stage = stage
                _log("refresh_price_latched_skip", False,
                     stage=stage, refreshes=refreshes, gold=gold,
                     reason="catalog_price_missing_exhausted",
                     shot=save_cached_shop_shot(
                         "refresh_price_unknown"))
                return decide(
                    False,
                    "low_supervision_refresh_price_latched_skip")
        except Exception:
            pass
        _none_pause("refresh_price", game=game, kind="unknown",
                       stage=stage, refreshes=refreshes, gold=gold,
                       reason="catalog_price_missing_exhausted",
                       shot=save_cached_shop_shot(
                           "refresh_price_unknown"))
        return decide(True, "refresh_price_unknown_revisit",
                      revisit=3)
    refresh = strategy.should_refresh(board, cat_price, refreshes,
                                      experience_price=price)
    return decide(bool(refresh),
                  "would_refresh" if refresh else "no_buy_no_refresh",
                  should_refresh=bool(refresh))


def _remember_catalog(game, frame, board, offers, refreshes, sold=None):
    """记 catalog 并同步 unknown 标记（原生 _remember_catalog 有
    unknown 时不记 catalog，本模块把该事实显式化供 needs_visit）。"""
    blocked, _detail = refresh_blocked(frame, offers)
    game._shop_catalog_unknown = blocked
    if blocked:
        return
    game._remember_catalog(frame, board.stage, offers, refreshes, sold=sold)
    # §220 catalog 存 status 的统一 cost（千星/免费 cost=0，
    # 付费含窄区投票价，见 game_state._enrich_paid_refresh_cost）。
    # 原生 ShopCatalog 是 frozen dataclass：旧代码两处赋值回填
    # 抛 FrozenInstanceError 被 except:pass 吞掉，log 还记
    # second_read 假装存好，catalog 实际仍 None，needs_visit
    # 反复重访达限暂停（2026-12-16 23:14 实锤）。改 replace
    # 生成新 catalog 赋回 + 读回校验；存不进去是状态链断裂，
    # log + pause fail-closed，永不静默吞。
    backfill_catalog_price(game, frame, source="remember_catalog",
                           stage=board.stage)


def backfill_catalog_price(game, frame, *, source, stage=None):
    """§540 catalog 刷新价回填单点：商店帧在场时读 status
    cost 回填 catalog（replace+读回校验）。结算自开店走原生
    _remember_open_shop 记 catalog 不带价（2026-12-25 3-6
    实锤：06:05:01 自开店关店、06:05:20 needs_visit
    catalog_price=null 报 unknown、重访开店价 1 可读），
    关店前必须在此回填。读不到记 reason+shot 不猜价，
    返回 None 交 needs_visit 有界重访/低监督闩锁。"""
    catalog = getattr(game, "shop_catalog", None)
    if catalog is None:
        return None
    if getattr(catalog, "refresh_price", None) is not None:
        return catalog.refresh_price
    if stage is None:
        stage = getattr(catalog, "stage", None)
    _rs = refresh_status(frame) if frame is not None else None
    if _rs is not None and _rs.get("cost") is not None:
        price = _rs["cost"]
        try:
            game.shop_catalog = replace(catalog, refresh_price=price)
        except Exception as exc:
            _log("refresh_price_catalog_store_fail", False,
                 stage=stage, price=price, source=source,
                 error=repr(exc)[:200])
            _none_pause("refresh_price_catalog_store", game=game,
                        kind="unknown", stage=stage,
                        price=price, error=repr(exc)[:200])
            return None
        stored = getattr(game.shop_catalog, "refresh_price", None)
        _log("refresh_price_catalog_stored", stored == price,
             stage=stage, price=price, stored=stored, source=source,
             price_source=_rs.get("price_source") or _rs.get("source"),
             votes=_rs.get("price_votes"))
        if stored != price:
            _none_pause("refresh_price_catalog_store", game=game,
                        kind="unknown", stage=stage,
                        price=price, stored=stored)
            return None
        return price
    cache_shop_frame(frame)
    _log("refresh_price_catalog_missing", False, stage=stage,
         source=source,
         reason=("status_none" if _rs is None else
                 "cost_none:" + str(_rs.get("kind")) + ":"
                 + str(_rs.get("label"))),
         status=_rs,
         shot=save_cached_shop_shot("refresh_price_unknown"))
    return None


def offers_signature(offers):
    """五卡签名（名字/费用/栏位/星级），判刷新是否生效。"""
    return tuple(sorted(
        (getattr(o, "column", None), getattr(o, "name", None),
         getattr(o, "cost", None), getattr(o, "stars", None))
        for o in offers or ()))


# ---------------------------------------------------------------- 商店循环

def _park_and_wait_unknown(game, stage, wait_s, sleep=None):
    """§192 商店位 Unknown 退避重读前先移开鼠标再等满时长。

    2026-12-16 姬子·启行样本：名字/价格确知，边框 null、
    头像本人 0.730<0.85，当前帧整体发白。用户指出鼠标停在
    卡上会触发 hover 高光——旧退避只 sleep 换帧、不移鼠标，
    扰动环境不变等于白等（§105/§106 同病）。先 park 到中性
    位（pointer 原语，§179 契约），再等 wait_s 让高光消退，
    调用方随后取新鲜帧重分类。park 失败如实返回 False 并由
    调用方记进 log，退避照常走完、耗尽照旧暂停，不猜放行。
    """
    if sleep is None:
        import time as _time
        sleep = _time.sleep
    from custom.core import pointer as _pointer
    parked = _pointer.park(game, stage, reason="shop_slot_unknown")
    sleep(wait_s)
    return parked


def open_shop(game, frame):
    """§417 custom 开店原子动作，取代原生 _open_shop。

    原生 currency_wars.py:2071 游离 @staticmethod（§415 删原生
    函数后装饰器落到 _open_shop 上，签名 (self, frame) 被当静态
    函数，game._open_shop(frame) 把 frame 当 self、缺 frame 抛
    TypeError）——3-4 误弃与 00:24 1-1 shop_no_catalog_stall 同根。
    开店语义 custom 自有：点 BOARD_SHOP 区「商店」，落备战弹层
    为确认，_click_to 原子点击/等待原语复用（attempts=2 受控
    重试同原生参数）。"""
    from tasks.weekly import currency_wars_ui as ui
    from tasks.weekly.currency_wars import PREP_OVERLAYS
    _log("shop_open_attempt", True,
         stage=getattr(frame, "stage", None),
         page=str(getattr(frame, "page", None)),
         catalog_is_none=getattr(game, "shop_catalog", None) is None)
    return game._click_to(
        frame, lambda f: ui.point(f.find("商店", area=ui.BOARD_SHOP)),
        lambda f: f.page in PREP_OVERLAYS,
        "未确认打开商店", seconds=12, attempts=2, allow_zero_send=True)


def shop_step(game, frame, board, refreshes, *, experience_price=None):
    """接管原生 _shop：同签名同返回 (frame, refreshes, bought)。"""
    from tasks.weekly import currency_wars_strategy as strategy
    from tasks.weekly.currency_wars import Page, PREP_OVERLAYS
    # §117 商店入口门兜底（prepare 轮顶已退避门；原生直调此路）
    from custom.core.unknown_gate import assert_known
    from custom import hooks as _hooks117
    assert_known(board, _hooks117.state, where="shop_step")

    gate = _gate(game)
    unchanged_streak = 0
    last_signature = None
    price_unknown_retries = 0
    press_no_click_retries = 0
    unknown_retries = 0
    game.shop_catalog = None
    # §517 低监督模式商店未知闩锁：本 stage 已因未知关店
    # 跳过则不再开店，落部署/开战（主线无此闩锁）。
    try:
        from custom.core import low_supervision as _fm517s
        if (_fm517s.enabled() and getattr(
                game, "_low_supervision_shop_unknown_stage", None)
                == board.stage):
            _log("shop_step_exit", True, stage=board.stage,
                 reason="low_supervision_shop_unknown_latched",
                 refreshes=refreshes)
            return frame, refreshes, False
    except Exception:
        pass
    frame = _intent_call(
        game, frame, "shop", "open_shop",
        lambda: open_shop(game, frame),
        pages={"备战", "商店"}, stage=board.stage,
        detail={"stage": board.stage})
    while frame.page == Page.SHOP:
        frame = game._settle_shop(frame)
        if frame.page != Page.SHOP or frame.stage not in (None, board.stage):
            break
        cache_shop_frame(frame)
        if frame.gold is None:
            # gold None=unknown：none_pause 后收店，本轮不买不刷，
            # 下一轮 prepare 重读重试（§101 第二块）。
            from custom.core import coin_actions as _ca
            _none_pause("shop_gold", game=game, kind="unknown",
                           stage=board.stage)
            _log("shop_step_exit", True, stage=board.stage,
                 reason="gold_unknown", refreshes=refreshes)
            break
        shop_board = replace(board, gold=frame.gold)
        offers = frame.offers
        # §132 live 感知门：五栏 tagged union 分类，Unknown 先
        # 2/4 秒退避新鲜帧重读（落位动画帧不误停），耗尽
        # inspect_pause 留样本，恢复后重分类仍未知再停。
        # 不买不刷不猜；首遇神迹由 shop_purchase 暂停定性。
        # §192 退避前先 park 移开鼠标（hover 高光发白压头像分/
        # 边框读数，姬子·启行 0.730 样本），等满时长再重读。
        from custom.core.shop_classify import classify_shop_slots
        _slots, _crops = classify_shop_slots(frame, offers)
        _unknown = [x for x in _slots if x.kind == "unknown"]
        if _unknown:
            if unknown_retries < 2:
                wait_s = (2, 4)[unknown_retries]
                unknown_retries += 1
                _log("shop_slot_unknown", False, stage=board.stage,
                     retry=unknown_retries, wait_s=wait_s,
                     slots=[x.detail() for x in _unknown])
                # §192 先移开鼠标再等满时长，park 失败 pointer
                # 原语自记 park_fail；退避照常、耗尽照旧暂停。
                _park_and_wait_unknown(game, board.stage, wait_s)
                try:
                    fresh = game._wait(lambda f: f.page == Page.SHOP, 1)
                except Exception:
                    fresh = None
                if fresh is not None:
                    frame = fresh
                continue
            unknown_retries = 0
            _log("shop_slot_unknown", False, stage=board.stage,
                 exhausted=True,
                 slots=[x.detail() for x in _unknown])
            # §517 低监督模式：未知耗尽不 inspect_pause 后
            # continue 原地重分类（disposition continue_safe
            # 旧弃局被 stall_guard 吞=活锁实锤，§519 弃局已删），
            # 关店跳过本 stage 商店、清 pending 落开战。
            try:
                from custom.core import low_supervision as _fm517u
                _low_supervision517 = _fm517u.enabled()
            except Exception:
                _low_supervision517 = False
            if _low_supervision517:
                _fm517u.record_candidate(
                    "shop_slot_unknown",
                    {"stage": board.stage,
                     "slots": [x.detail() for x in _unknown]})
                game._low_supervision_shop_unknown_stage = board.stage
                frame = _intent_call(
                    game, frame, "shop",
                    "close_shop_low_supervision_unknown",
                    lambda: game._close_shop(frame),
                    pages={"商店"}, stage=board.stage,
                    detail={"stage": board.stage})
                clear_pending_intent(
                    game, "low_supervision_shop_unknown_skip")
                _log("shop_step_exit", True, stage=board.stage,
                     reason="low_supervision_shop_unknown_skip",
                     refreshes=refreshes, gold=frame.gold,
                     bought=False)
                return frame, refreshes, False
            from custom.core.pause import inspect_pause
            inspect_pause("shop_slot_unknown", game=game,
                           stage=board.stage,
                           slots=[x.detail() for x in _unknown])
            continue
        unknown_retries = 0
        offer = strategy.shop_purchase(
            shop_board, offers, experience_price=experience_price)
        # §320 满席可执行重选：首选是不能自动合成的新角色被
        # 满席拦时，不关店丢掉同店带星标可合成件——排除被拦
        # 栏位按策略序重选，直到可执行 offer 或无可选。
        _excluded_cols = set()
        while offer:
            _mp = _merge_purchase(shop_board, offer)
            _sk = next((x.kind for x in _slots
                        if x.column == offer.column), None)
            if not buy_blocked_bench_full(len(board.empty_bench),
                                          _sk, _mp):
                break
            _log("shop_buy_bench_full_reselect", True,
                 stage=board.stage, name=offer.name,
                 column=offer.column, merge_pair=bool(_mp),
                 empty_bench=len(board.empty_bench))
            _excluded_cols.add(offer.column)
            offer = strategy.shop_purchase(
                shop_board,
                tuple(o for o in offers
                      if o.column not in _excluded_cols),
                experience_price=experience_price)
        if offer:
            before = frame
            merge_pair = _merge_purchase(shop_board, offer)
            _slot_kind = next(
                (x.kind for x in _slots if x.column == offer.column),
                None)
            if (not board.empty_bench and merge_pair
                    and _slot_kind == "character"):
                _log("shop_buy_merge_bench_full_allow", True,
                     stage=board.stage, name=offer.name,
                     column=offer.column, tool="buy_merge_person",
                     tags=["腾格子"], net_empty_delta=1,
                     empty_bench=len(board.empty_bench))
            if buy_blocked_bench_full(len(board.empty_bench),
                                      _slot_kind, merge_pair):
                game._shop_bench_full_blocked = (
                    board.stage, offer.name)
                _log("shop_buy_blocked_bench_full", True,
                     stage=board.stage, name=offer.name,
                     column=offer.column, merge_pair=bool(merge_pair),
                     empty_bench=len(board.empty_bench))
                frame = _intent_call(
                    game, frame, "shop", "close_shop_bench_full",
                    lambda: game._close_shop(frame),
                    pages={"商店"}, stage=board.stage,
                    detail={"stage": board.stage,
                            "name": offer.name})
                _log("shop_step_exit", True, stage=board.stage,
                     reason="bench_full_no_buy", name=offer.name,
                     refreshes=refreshes, gold=frame.gold,
                     bought=False)
                # §266 满备战买角色被游戏规则实证不可执行：
                # pending 意图（needs_visit would_buy 登记）必须
                # 清，否则 guard 每轮 pending_shop_intent 拦开战、
                # 商店门 bench_full 闩锁跳过，意图无执行者空转
                # 到 loop_cap。catalog 保留，腾出空位后
                # needs_visit 从 catalog 重新派生 would_buy。
                clear_pending_intent(game, "bench_full_no_buy")
                return frame, refreshes, False
            # §133 pending press 前登记：执行抛错意图不丢，
            # prepare 不许 shop_needed_false 带钱出战。
            # pending=未执行意图登记（kind/stage/名字/栏位），
            # 回执确认（买成/买败定性）后才被新意图覆盖。
            set_pending_intent(game, "buy", board.stage,
                               name=offer.name, column=offer.column,
                               cost=offer.cost, gold=before.gold,
                               refreshes=refreshes)
            # §133 执行解耦：位置来自感知帧卡面 point，无脑点；
            # 校验只看栏位售空/金币效果，不拿还原名找卡
            # （光→爻光 locate 恒空案）。
            from custom.core.execute import TapPlan, execute_tap
            plan = TapPlan(offer.point, "shop_buy:" + str(offer.name))

            def sold(f):
                return (f.page == Page.SHOP
                        and f.shop_changed(before, offer.column)
                        and (f.gold == before.gold - offer.cost
                             or f.shop_slot_empty(offer.column)))

            frame, _receipt = execute_tap(
                game, frame, plan,
                lambda f: f.page in PREP_OVERLAYS - {Page.SHOP} or sold(f),
                f"购买{offer.name}后未确认扣费和商店卡位变化",
                seconds=8, attempts=1, game_for_pause=game)
            pressed = _receipt["sent"]
            if frame.page != Page.SHOP:
                # §187 翡翠买到暂停已删（用户定：比较稳定）；
                # 买后离店仍直接返回上层按页面来源展开，不在此点击。
                if pressed:
                    _note_shop_failure(game, board.stage)
                _log("shop_step_exit", True, stage=board.stage,
                     reason="buy_page_left", name=offer.name,
                     refreshes=refreshes, gold=frame.gold)
                return frame, refreshes, False
            balance = frame.gold
            slot_gone = frame.shop_slot_empty(offer.column) or sold(frame)
            # §187 翡翠与普通成员同路：回执确认后正常收店推进，
            # 不再 pre_close 暂停；黑市由主动展开/来源预期处理。
            frame = _intent_call(
                game, frame, "shop", "close_shop_after_buy",
                lambda: game._close_shop(frame),
                pages={"商店"}, stage=board.stage,
                detail={"stage": board.stage,
                        "name": offer.name})
            if frame.page == Page.BOARD and frame.gold is not None:
                balance = frame.gold
            confirmed = buy_verified(before.gold, offer.cost, balance,
                                     slot_gone)
            income = buy_income(before.gold, offer.cost, balance)
            if confirmed and income:
                _log("buy_verify_income", True, stage=board.stage,
                     name=offer.name, cost=offer.cost,
                     before_gold=before.gold, after_gold=balance,
                     income=income, slot_gone=slot_gone)
            if confirmed:
                gate.note_success(board.stage)
                stars = f"{offer.stars} 星" if offer.stars > 1 else ""
                log.info(f"已购买{stars}{offer.name}，金币 {before.gold} → {balance}")
                _remember_catalog(game, before, board, offers, refreshes,
                                  sold=offer)
                if not merge_pair:
                    from tasks.weekly.currency_wars import PurchasedCard

                    game.purchased_card = PurchasedCard(
                        board.stage, offer.name,
                        frozenset(s.index for s in board.empty_bench))
                if merge_pair and frame.page == Page.BOARD:
                    frame = game._verify_merge(board, offer.name)
            else:
                shot = save_cached_shop_shot("buy_verify_fail")
                _log("buy_verify_fail", False, stage=board.stage,
                     name=offer.name, cost=offer.cost,
                     before_gold=before.gold, after_gold=balance,
                     income=income, slot_gone=slot_gone, shot=shot)
                log.warning(f"购买{offer.name}回执对不上：报价 {offer.cost}，"
                            f"金币 {before.gold} → {balance}，不记已购买")
                _note_shop_failure(game, board.stage)
            _log("shop_step_exit", True, stage=board.stage,
                 reason="bought" if confirmed else "buy_verify_fail",
                 name=offer.name, refreshes=refreshes,
                 gold=balance, bought=bool(confirmed))
            # §112 买后意图：买成须重评（可能还要买/刷），买败
            # 意图未执行——两者都登记 pending，prepare 不许用
            # bought=False 历史旗把意图推翻带钱出战。
            set_pending_intent(
                game, "bought_reevaluate" if confirmed
                else "buy_verify_retry", board.stage,
                name=offer.name, gold=balance, refreshes=refreshes)
            return frame, refreshes, confirmed
        _rstatus = refresh_status(frame)
        _log("shop_refresh_status", True, stage=board.stage,
             status=_rstatus, refreshes=refreshes, gold=frame.gold)
        if _rstatus is not None and _rstatus.get("kind") == "auto":
            # 自动刷新不可手动点：重感知等待（递归展开子节点），
            # 不盲点、不当未知暂停——状态确知，只是等它刷完。
            import time as _time
            _time.sleep(2)
            try:
                fresh = game._wait(lambda f: f.page == Page.SHOP, 1)
            except Exception:
                fresh = None
            if fresh is not None:
                frame = fresh
            continue
        # §220 价格只认 status（已吸收窄区投票）：不再直读原生
        # frame.shop_refresh_price、不再执行层二次投票，三处
        # （店内/catalog/debug）同一真相。status None/unknown
        # 即价格未知，走下方退避/暂停，不猜。
        price = _rstatus.get("cost") if _rstatus is not None else None
        if price is not None and _rstatus.get("price_source"):
            _log("refresh_price_second_read", True,
                 stage=board.stage, price=price,
                 votes=_rstatus.get("price_votes"),
                 source="shop_step_status")
        if price is None and price_unknown_retries < 2:
            # §107：刷新价瞬时 miss 先 2/4 秒退避取新鲜帧重读
            # （21:45 2-7 按钮明写 1 金却读 None 首触暂停实锤；
            # 同 §103 口径，判定不放宽）。重读走 loop 顶 settle，
            # offers/gold 全量刷新，不拿旧帧决策。
            import time as _time
            wait_s = (2, 4)[price_unknown_retries]
            price_unknown_retries += 1
            _log("refresh_price_unknown", False, stage=board.stage,
                 refreshes=refreshes, gold=frame.gold,
                 kind="unknown", retry=price_unknown_retries,
                 wait_s=wait_s,
                 reason=("status_none" if _rstatus is None else
                         "cost_none:" + str(_rstatus.get("kind"))),
                 shot=save_cached_shop_shot(
                     "refresh_price_unknown"),
                 **refresh_price_detail(frame, offers))
            log.warning(f"{board.stage}刷新价读不到，{wait_s}秒后"
                        f"取新鲜帧重读（{price_unknown_retries}/2）")
            _time.sleep(wait_s)
            try:
                fresh = game._wait(lambda f: f.page == Page.SHOP, 1)
            except Exception:
                fresh = None
            if fresh is not None:
                frame = fresh
            last_signature = None
            unchanged_streak = 0
            continue
        if price is not None:
            price_unknown_retries = 0
        signature = offers_signature(offers)
        if last_signature is not None and signature == last_signature:
            unchanged_streak += 1
        else:
            unchanged_streak = 0
        last_signature = signature
        if unchanged_streak >= 2:
            _log("shop_refresh_unchanged", True, stage=board.stage,
                 refreshes=refreshes,
                 offers=[o.name for o in offers or ()])
            log.warning(f"{board.stage}商店五卡连续不变，停刷新"
                        f"（本节点已刷 {refreshes} 次）")
            _remember_catalog(game, frame, board, offers, refreshes)
            _log("refresh_intent_dropped", False, stage=board.stage,
                 reason="refresh_unchanged", refreshes=refreshes,
                 gold=frame.gold)
            clear_pending_intent(game, "refresh_unchanged")
            _log("shop_step_exit", True, stage=board.stage,
                 reason="refresh_unchanged", refreshes=refreshes,
                 gold=frame.gold)
            break
        if price is None:
            _log("refresh_price_unknown", False, stage=board.stage,
                 refreshes=refreshes, gold=frame.gold,
                 kind="unknown", retry=price_unknown_retries,
                 exhausted=True,
                 reason=("status_none" if _rstatus is None else
                         "cost_none:" + str(_rstatus.get("kind"))),
                 shot=save_cached_shop_shot(
                     "refresh_price_unknown"),
                 **refresh_price_detail(frame, offers))
            log.warning(f"{board.stage}刷新价读不到，暂停后停刷新"
                        f"（本节点已刷 {refreshes} 次）")
            from custom.core import coin_actions as _ca
            _none_pause("refresh_price", game=game,
                           kind="unknown", stage=board.stage,
                           refreshes=refreshes, gold=frame.gold)
            _remember_catalog(game, frame, board, offers, refreshes)
            _log("shop_step_exit", True, stage=board.stage,
                 reason="refresh_price_unknown", refreshes=refreshes,
                 gold=frame.gold)
            break
        from custom import hooks as _hooks129
        # §184 宝钻刷新边界重算：宝钻意图成立时收店回
        # prepare/cycle 先穿，不被商店刷新瀑布拖住（00:13
        # 识别后进店刷到翡翠暂停、宝钻未穿实锤）。商店帧
        # inventory_kinds 是 absent（非 BOARD 返 []），不
        # 现读覆写 state——用 cycle/prepare 现读的库存判。
        from custom.core.intents import wealth_gem_pending as _gem_pending
        _gi = _gem_pending(shop_board, _hooks129.state)
        if _gi is not None:
            _log("intent_recompute", True, stage=board.stage,
                 intent={"kind": "wealth_gem",
                         "gem_n": _gi["gem_n"],
                         "candidates": _gi["candidates"],
                         "candidate_tiers": _gi["candidate_tiers"],
                         "target_tier": _gi["target_tier"],
                         "uncertain": _gi["uncertain"]},
                 deferred=["shop_refresh"],
                 offers=[o.name for o in offers or ()],
                 refreshes=refreshes, gold=frame.gold)
            set_pending_intent(game, "wealth_gem_before_refresh",
                               board.stage, refreshes=refreshes,
                               gold=frame.gold, price=price)
            _remember_catalog(game, frame, board, offers, refreshes)
            _log("shop_step_exit", True, stage=board.stage,
                 reason="wealth_gem_before_refresh",
                 refreshes=refreshes, gold=frame.gold)
            break
        if not strategy.should_refresh(
                shop_board, price, refreshes,
                experience_price=experience_price):
            _remember_catalog(game, frame, board, offers, refreshes)
            clear_pending_intent(game, "no_refresh_decision")
            _log("shop_step_exit", True, stage=board.stage,
                 reason="no_refresh_decision", refreshes=refreshes,
                 gold=frame.gold, price=price)
            break
        blocked, detail = refresh_blocked(frame, offers, slots=_slots)
        if blocked:
            _log("shop_unknown_no_refresh", True, stage=board.stage,
                 **detail)
            log.warning(f"{board.stage}商店有未知栏位 {detail}，禁刷新")
            _log("refresh_intent_blocked", False, stage=board.stage,
                 reason="refresh_blocked_unknown", refreshes=refreshes,
                 gold=frame.gold, price=price, **detail)
            set_pending_intent(game, "refresh_blocked_unknown",
                               board.stage, refreshes=refreshes,
                               gold=frame.gold, price=price)
            _remember_catalog(game, frame, board, offers, refreshes)
            _log("shop_step_exit", True, stage=board.stage,
                 reason="refresh_blocked_unknown", refreshes=refreshes,
                 gold=frame.gold, price=price)
            break
        # §112 refresh 意图回执：press 前登记意图，pressed 才清；
        # 未 pressed 是意图丢弃——log + inspect_pause，恢复后
        # 重读重试，永不静默带钱出战（金139案）。
        _gold_before_refresh = frame.gold
        set_pending_intent(game, "refresh", board.stage,
                           refreshes=refreshes, price=price,
                           gold=frame.gold)
        _log("shop_refresh_intent", True, stage=board.stage,
             refreshes=refreshes, price=price, gold=frame.gold,
             offers=[o.name for o in offers or ()])
        try:
            frame, pressed = _intent_call(
                game, frame, "shop", "refresh_shop",
                lambda: game._refresh_shop(
                    frame, price, refreshes, board.stage),
                pages={"商店"}, stage=board.stage,
                precondition=lambda s: price is not None
                and pending_intent(game, board.stage) is not None,
                detail={"stage": board.stage, "price": price,
                        "refreshes": refreshes})
        except Exception as exc:
            # §235 sent=0（点击未发出，00:03:53 免费刷新 locate
            # 瞬时不命中、恢复后同刷新成功）有界重试：pending
            # 保留、签名清零防 unchanged 误停，2 秒新鲜帧重入
            # loop 顶全量重评；耗尽仍走下方 log+pause。sent>0
            # 已点击不重试（防双刷）。
            if ("已尝试 0 次" in str(exc)
                    and press_no_click_retries < 2):
                press_no_click_retries += 1
                _log("refresh_press_retry", True, stage=board.stage,
                     refreshes=refreshes, price=price,
                     gold=frame.gold,
                     retry=press_no_click_retries,
                     error=repr(exc)[:200])
                import time as _time
                _time.sleep(2)
                try:
                    fresh = game._wait(
                        lambda f: f.page == Page.SHOP, 1)
                except Exception:
                    fresh = None
                if fresh is not None:
                    frame = fresh
                last_signature = None
                unchanged_streak = 0
                continue
            # press 前异常（原生 locate 四合一门不命中 sent=0 等）：
            # 意图丢弃 log+pause，保留 pending，恢复后重访重试；
            # 原样 raise 给 prepare 恢复路（shop_needed 由 pending
            # 派生，不被 bought=False 推翻）。
            _log("refresh_intent_dropped", False, stage=board.stage,
                 reason="press_exception", refreshes=refreshes,
                 price=price, gold=frame.gold,
                 error=repr(exc)[:200])
            from custom.core.pause import inspect_pause
            inspect_pause("refresh_intent_dropped", game=game,
                           stage=board.stage, refreshes=refreshes,
                           price=price, gold=frame.gold,
                           error=repr(exc)[:200])
            raise
        refreshes += int(pressed)
        if pressed:
            press_no_click_retries = 0
            _log("refresh_intent_receipt", True, stage=board.stage,
                 pressed=True, refreshes=refreshes, price=price,
                 gold=frame.gold,
                 gold_delta=(frame.gold - _gold_before_refresh
                             if frame.gold is not None
                             and _gold_before_refresh is not None
                             else None))
            clear_pending_intent(game, "refresh_pressed")
            _log("shop_refresh_count", True, stage=board.stage,
                 refreshes=refreshes, price=price, gold=frame.gold)
        else:
            _log("refresh_intent_dropped", False, stage=board.stage,
                 reason="press_not_sent", refreshes=refreshes,
                 price=price, gold=frame.gold)
            from custom.core.pause import inspect_pause
            inspect_pause("refresh_intent_dropped", game=game,
                           stage=board.stage, refreshes=refreshes,
                           price=price, gold=frame.gold)
            continue
        if pressed and (board.stage, "商店") in game.deferred_operations:
            # 原生 _refresh_shop 未确认即 add deferred：计数，
            # deferred 一律清除（§101 第二块去拉黑）。
            _note_shop_failure(game, board.stage)
        elif pressed:
            gate.note_success(board.stage)
    if frame.page == Page.SHOP:
        frame = _intent_call(
            game, frame, "shop", "close_shop_loop_end",
            lambda: game._close_shop(frame),
            pages={"商店"}, stage=board.stage,
            detail={"stage": board.stage})
    _log("shop_step_exit", True, stage=board.stage,
         reason="loop_end", refreshes=refreshes,
         gold=getattr(frame, "gold", None), bought=False)
    return frame, refreshes, False


def _refresh_area():
    from tasks.weekly import currency_wars_ui as ui

    return ui.SHOP_REFRESH


def _note_shop_failure(game, stage):
    """记一次商店失败；deferred 一律清除，达限 pause+清零。

    返回是否达限已 pause（§101 第二块：永不整节点放弃商店）。"""
    gate = _gate(game)
    exhausted = gate.note_failure(stage)
    try:
        game.deferred_operations.discard((stage, "商店"))
    except Exception:
        pass
    if exhausted:
        _log("shop_failure_exhausted", False, stage=stage,
             failures=MAX_SHOP_FAILURES)
        log.warning(f"{stage}商店连败 {MAX_SHOP_FAILURES} 次，"
                    "暂停后清零重试")
        from custom.core.pause import inspect_pause
        inspect_pause("shop_failure_exhausted", game=game,
                       stage=stage, failures=MAX_SHOP_FAILURES)
    return exhausted


def note_shop_recoverable(game, stage):
    """prepare 捕获商店 Recoverable 时调：计数 + 清 deferred。

    原生 _recover_preparation 会 add deferred；一律清除，本轮
    跳过、下轮重试。返回是否达限已 pause。"""
    return _note_shop_failure(game, stage)
