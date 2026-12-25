"""§341 买经验唯一保留路径：差一点升级 + 备战席爆满。

用户 2026-12-19 定性：买经验是傻逼设计，只给利息留钱
（50 金线），不再给经验预留；farm 整批/部分批买经验、
exp probe、原生 _buy_exp 一大坨全删（§338 部分批口径
被本令取代）。唯一例外是腾格工具：备战席爆满
（empty_bench=0）且差一点就升级（purchases==1，一次
+4 经验恰升级）时买一下，人口 +1 部署腾位。不许把
farm 买经验以任何名义加回来。
"""

import time

_sleep = time.sleep  # 离线测试可 stub

EXP_PER_PURCHASE = 4


def purchases_to_level(exp):
    """原子感知算术：还差几次购买升级。exp 未读/非法返 0
    （unknown 不猜，不触发 one-buy）。"""
    if not exp:
        return 0
    try:
        current, required = exp
    except (TypeError, ValueError):
        return 0
    if current is None or required is None \
            or not 0 <= current < required:
        return 0
    return (required - current + EXP_PER_PURCHASE - 1) \
        // EXP_PER_PURCHASE


def one_buy_level_intent(board, price):
    """§318/§341 满席一买升级判据（纯函数）：备战席爆满
    且 purchases==1 且金够 price 才成立；不受 farm 阶段/
    50 金利息线约束（腾格优先于利息）。exp 未读不猜；
    Lv10 已满级不买。返回 dict 或 None。"""
    if price is None or board.gold is None or board.level is None:
        return None
    if board.level >= 10 or board.gold < price:
        return None
    empty_bench = getattr(board, "empty_bench", None)
    if empty_bench is None or len(empty_bench) > 0:
        return None
    if purchases_to_level(getattr(board, "exp", None)) != 1:
        return None
    return {"target_level": board.level + 1, "level": board.level,
            "batch": price, "purchases": 1, "gold": board.gold,
            "exp": board.exp, "stage": board.stage,
            "reason": "bench_full_one_buy_level"}


def _page_name(frame):
    page = getattr(frame, "page", None)
    return getattr(page, "value", page)


def verify_one_buy(frame, board, price):
    """纯核对：同 stage 备战页、金币恰扣 price（少扣且已
    升级=有收入入账，显式记 income 不静默放行；多扣=
    失败）、等级或人口上限确实 +1。"""
    gold_after = getattr(frame, "gold", None)
    expected = board.gold - price
    detail = {"gold_before": board.gold, "gold_after": gold_after,
              "price": price, "expected_gold": expected,
              "stage": getattr(board, "stage", None)}
    if _page_name(frame) not in ("备战", "备战席已满") \
            or getattr(frame, "stage", None) != board.stage:
        detail["reason"] = "page_stage_mismatch"
        return False, detail
    if gold_after is None:
        detail["reason"] = "gold_unread"
        return False, detail
    capacity = getattr(frame, "capacity", None)
    leveled = bool(
        (capacity is not None and board.capacity is not None
         and capacity[1] > board.capacity)
        or (getattr(frame, "level", None) is not None
            and board.level is not None
            and frame.level > board.level))
    detail.update({"level_before": board.level,
                   "level_after": getattr(frame, "level", None),
                   "capacity_after": capacity,
                   "leveled": leveled})
    if gold_after < expected:
        detail["reason"] = "gold_over_deducted"
        return False, detail
    if not leveled:
        detail["reason"] = "not_leveled"
        return False, detail
    if gold_after > expected:
        detail["income"] = gold_after - expected
    detail["reason"] = "ok"
    return True, detail


def buy_one_level(game, frame, board, price, intent):
    """原子执行：按 F 一次（lag>=500ms）-> 新鲜帧核对
    金币扣减+等级推进；核对不上退避重读一次，仍不上
    inspect_pause 拿证据（恢复后整轮重算，不盲目重买）。"""
    from custom.core import coin_actions as _ca
    assert intent["purchases"] == 1 and intent["batch"] == price, intent
    from module.automation import auto as _auto
    _auto.press_key("f")
    _sleep(0.6)
    frame = game._observe()
    ok, detail = verify_one_buy(frame, board, price)
    if not ok:
        _sleep(2.0)
        frame = game._observe()
        ok, detail = verify_one_buy(frame, board, price)
    _ca._log("one_buy_level_buy", ok, **detail)
    if not ok:
        from custom.core.pause import inspect_pause
        inspect_pause("one_buy_level_unverified", game=game, **detail)
        frame = game._observe()
    return frame


def phantom_exp_intent(board, price, state=None):
    """§395 幻月刷羁绊模式例外（用户2026-12-20「全升级」）：
    未满10级、金够、exp确知就买经验拉人口；其余模式
    §341 口径不变（本函数只被 phantom 分支调用）。"""
    if price is None or board.gold is None or board.level is None:
        return None
    # §424 bond_fill 刷新意图 active 时抑制买经验（互斥一处）：
    # 钱改刷商店找幻月成员；概率<5% 时不抑制、买经验解锁。
    # §444 概率<5% 买经验也不许吃掉最便宜缺失成员的买人钱：
    # 1-9 Lv.7 场上6/7、金6 买经验到金2，千冶·刃(4金)
    # 再刷出来也买不起、空位开战。reserve 与 bond_fill
    # 刷新 reserve 同口径，缺口 active 才留。
    # §450 计划 level_then_deploy_wear：佩戴闭环明确需要
    # 扩人口，bond_fill reserve 不挡（计划每轮重算，非 flag）。
    _plan450 = getattr(state, "emblem_plan", None) if state else None
    _plan_level = isinstance(_plan450, dict) and \
        _plan450.get("kind") == "level_then_deploy_wear"
    if state is not None and not _plan_level:
        from custom.core.gaps import phantom_bond_fill
        _bf = phantom_bond_fill(board, state)
        if _bf["evidence"].get("refresh_intent"):
            return None
        if _bf["state"] == "active":
            _costs = _bf["evidence"].get("missing_costs") or []
            if _costs and board.gold - price < min(_costs):
                return None
    if board.level >= 10 or board.gold < price:
        return None
    if purchases_to_level(getattr(board, "exp", None)) < 1:
        return None
    return {"target_level": board.level + 1, "level": board.level,
            "batch": price, "purchases": 1, "gold": board.gold,
            "exp": board.exp, "stage": board.stage,
            "reason": "phantom_farm_full_level"}


def verify_exp_purchase(frame, board, price):
    """买经验核对：同stage备战、金恰扣（少扣=收入记账）、
    exp推进或等级+1。"""
    gold_after = getattr(frame, "gold", None)
    detail = {"gold_before": board.gold, "gold_after": gold_after,
              "price": price, "stage": getattr(board, "stage", None),
              "level_before": board.level,
              "level_after": getattr(frame, "level", None),
              "exp_before": getattr(board, "exp", None),
              "exp_after": getattr(frame, "experience", None)}
    if _page_name(frame) not in ("备战", "备战席已满") \
            or getattr(frame, "stage", None) != board.stage:
        detail["reason"] = "page_stage_mismatch"; return False, detail
    if gold_after is None or gold_after < board.gold - price:
        detail["reason"] = "gold_unread_or_over"; return False, detail
    leveled = detail["level_after"] is not None \
        and board.level is not None and detail["level_after"] > board.level
    exp_up = bool(detail["exp_after"] and board.exp
                  and detail["exp_after"][0] > board.exp[0])
    detail.update(leveled=leveled, exp_up=exp_up)
    if not (leveled or exp_up):
        detail["reason"] = "no_progress"; return False, detail
    detail["reason"] = "ok"; return True, detail


def buy_exp_once(game, frame, board, price, intent):
    """按F一次买经验（lag600ms）新鲜帧核对，失败退避重读
    一次仍失败暂停拿证据，不盲买。"""
    from custom.core import coin_actions as _ca
    from module.automation import auto as _auto
    _auto.press_key("f"); _sleep(0.6)
    frame = game._observe()
    ok, detail = verify_exp_purchase(frame, board, price)
    if not ok:
        _sleep(2.0); frame = game._observe()
        ok, detail = verify_exp_purchase(frame, board, price)
    _ca._log("phantom_exp_buy", ok, **detail)
    if not ok:
        from custom.core.pause import inspect_pause
        inspect_pause("phantom_exp_unverified", game=game, **detail)
        frame = game._observe()
    return frame
