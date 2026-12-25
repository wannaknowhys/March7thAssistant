"""自定义羁绊收集策略 v2。

单羁绊、只看最高档：按可达性（成员池 + 已有星徽）动态选一个目标羁绊，
ANAXA 阵容保战斗力，目标成员并入偏好；商店按费用概率窗口买目标成员
（已持有不买不刷，持有状态每轮动态读棋盘，奖励给的人也算）；部署在原
逻辑停稳后收尾：目标成员上场、空位补位、保证至少一个生存位。

概率窗口（零和博弈表沿用，入画奇航待核实）：1费 Lv6 起刷（跟 2费一起），
窗口外不强刷；见到未持有的目标成员任何等级都买。

数据文件（相对安装目录）：custom/data/{characters,bonds,task_state}.json
"""

import json
from dataclasses import replace
from pathlib import Path

from custom.core import upstream
from custom.core.deploy_solver import DeployPolicy, solve_deployment
from custom.core.data import DATA, _load, char_bonds, pending_bonds, pending_invites
from custom.core.logging import _log_deploy, _log_shop
from custom.core.unknown_gate import (assert_known, equipment_key,
                                      sell_gate, sellable_name,
                                      stars_key)


def _none_pause(reason, /, **detail):
    """§101 第二块 None 消费点 pause（懒 import 防循环）。"""
    from custom.core import coin_actions
    return _none_pause(reason, **detail)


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


def _resolve_state(state):
    if state is None:
        from custom import hooks

        return hooks.state
    return state


def _base_strategy():
    """elation 基座模式时返回 qianxing_elation 模块，否则 None
    （入口分发用；§520 coin/cat 策略已删）。"""
    from custom.core.mode import strategy_name

    if strategy_name() == "qianxing_elation":
        from custom.strategies import qianxing_elation

        return qianxing_elation
    return None

# §191（2026-12-16 用户令）：白厄/丹恒·饮月移出 SPECIAL——上游禁移
# 保守名单被扩成永不卖/动作全豁免，明星汇演两张 5 费锁 10 金实锤；
# 两人按普通商店角色处理（可卖/可移/可装备）。余下阿哈+奇遇伙伴。
SPECIAL = {"星神★阿哈", "星神☆阿哈", "佩佩", "姵姵", "叽米", "杨叔"}  # §102 杨叔奇遇伙伴

# 费用 -> (强刷起始等级, 强刷截止等级)。窗口外不为该费用成员刷新。
WINDOWS = {1: (6, 9), 2: (6, 8), 3: (6, 8), 4: (8, 10), 5: (9, 10)}


def owned_names(board):
    return {s.unit.name for s in board.slots if s.occupied and not s.blocked and s.unit}


def pick_target(board=None, state=None):
    """选本局唯一目标羁绊。返回 dict 或 None。

    开局命中邀请后由 state.current_target 定目标（开局全零状态，无所谓
    已有星徽）；无定目标时（接管局等）按缺口最小选。缺口>2 标 hard。
    state 缺省取 hooks.state（L2/调试脚本兼容）。
    """
    if (qs := _base_strategy()) is not None:
        return qs.pick_target(board, state)
    state = _resolve_state(state)

    bonds = _load("bonds.json")["bonds"]
    pend = pending_bonds()
    if state.current_target and state.current_target in pend:
        name = state.current_target
        pool = len([m for m in bonds[name]["members"] if m not in SPECIAL])
        emblems = state.owned_emblems.get(name, 0) + sum(
            1 for worn in state.worn.values() for b in worn if b == name)
        shortfall = pend[name] - pool - emblems
        return {"bond": name, "need": pend[name], "shortfall": shortfall, "hard": shortfall > 2}

    best = None
    for name, info in bonds.items():
        need = pend.get(name)
        if need is None:
            continue
        pool = len([m for m in info["members"] if m not in SPECIAL])
        scanned = state.last_scan.get("identified", {}).get(name, 0)
        emblems = max(state.owned_emblems.get(name, 0), scanned) + sum(
            1 for worn in state.worn.values() for b in worn if b == name)
        shortfall = need - pool - emblems
        # 接管局优先选背包里已有星徽的羁绊（开局定目标的延续）
        score = (0 if (scanned or state.owned_emblems.get(name, 0)) else 1, shortfall, need)
        if best is None or score < best[0]:
            best = (score, name, need, shortfall)
    if best is None:
        return None
    _, name, need, shortfall = best
    return {"bond": name, "need": need, "shortfall": shortfall, "hard": shortfall > 2}


# 环境偏好表（T5，custom 数据）：无邀请/概念股命中时的环境选择顺序，
# 替代原生 preferred 列表（hook 优先于调参，用户 2026-11-21 定）。
ENV_PREFS = ("连击概念股", "人才下沉", "青梅牛马", "银·金·彩", "头彩",
             "长线利好", "增发货币", "人身意外险")


def env_pick(frame):
    """环境回退选择：按 ENV_PREFS 顺序找卡，找不到返回 None 落回原生打分。"""
    if (qs := _base_strategy()) is not None:
        return qs.env_pick(frame)
    for name in ENV_PREFS:
        if label := frame.find(name, area=(210, 360, 1720, 420)):
            return label
    # §396 偏好全 miss 兜底（同 §112）：选第一张已知
    # 非黑名单环境卡。phantom 开局未命中幻月邀请须先选卡进
    # 1-1 才弃局，返 None 会 investment_choose_stalled 死循环
    # （2026-12-20 红钻贵族/人才储备/尾彩实锤）。全未知仍 None。
    try:
        from custom.core import investment_db as _idb
        titles, texts = [], []
        for _i in range(3):
            _t = frame.investment_card_title(_i)
            titles.append(_t.text if _t is not None else None)
            texts.append("".join(
                _lab.text for _lab in frame.investment_card_texts(_i)))
        for card in _idb.identify(titles, texts, kind="env"):
            if (card["known"] and not card["blacklist"]
                    and not card["restriction"]
                    and not card["suspect_blacklist"]):
                label = frame.investment_card_title(card["index"])
                if label is not None:
                    return label
    except Exception:
        pass
    return None


def strategy_pick(frame):
    """策略选择钩子（T4）：直给星徽 > 几率星徽 > None（落回原生打分）。"""
    if (qs := _base_strategy()) is not None:
        return qs.strategy_pick(frame)
    best = None
    for index in range(len(upstream.investment_centers())):
        title = frame.investment_card_title(index)
        effect = "".join(label.text for label in frame.investment_card_texts(index))
        text = (title.text if title else "") + effect
        if "星徽" not in text:
            continue
        tier = 2 if any(w in text for w in ("随机", "几率", "概率")) else 1
        card = title or upstream.label("投资卡牌", frame.investment_card_point(index))
        if best is None or tier < best[0]:
            best = (tier, card)
    return best[1] if best else None


def build_lineup(state=None):
    if (qs := _base_strategy()) is not None:
        return qs.build_lineup(state)
    base = upstream.high_anaxa_lineup()
    target = pick_target(state=state)
    if not target:
        # §84-7 无目标也不沿用原生攻略参数。
        return replace(base, halos=(), dancers=(), settle_with=(),
                       combo=frozenset(), combo_goal=0,
                       level_from=(1, 1), three_star_level=None)
    bonds = _load("bonds.json")["bonds"]
    chars = _load("characters.json")["characters"]
    members = [m for m in bonds[target["bond"]]["members"] if m not in SPECIAL]
    front_extra = tuple(
        m for m in members
        if chars.get(m, {}).get("position") in ("前台", "前后台") and m not in base.front
    )
    back_extra = tuple(m for m in members if m not in front_extra and m not in base.back)
    return replace(
        base,
        # 目标成员排最前：原生部署按顺序优先上场
        front=front_extra + tuple(n for n in base.front if n not in front_extra),
        back=back_extra + tuple(n for n in base.back if n not in back_extra),
        key_supports=base.key_supports + tuple(m for m in members if m not in base.key_supports),
        emblems=(f"{target['bond']}星徽",),
        # 升星只保留核心（那刻夏），其他人一律不追星
        stars=tuple((n, s) for n, s in base.stars if n == base.core),
        # §84-7 继承字段清零：不喂原生那刻夏攻略参数（光环/共舞/停搜/经验窗口）。
        halos=(), dancers=(), settle_with=(), combo=frozenset(), combo_goal=0,
        level_from=(1, 1), three_star_level=None,
    )


def bond_counts(board, state=None):
    """按当前棋盘（上场角色 + 已记录星徽佩戴）算羁绊计数。"""
    state = _resolve_state(state)

    cb = char_bonds()
    counts = {}
    field_names = []
    for slot in board.field:
        if not slot.unit:
            continue
        field_names.append(slot.unit.name)
        for b in cb.get(slot.unit.name, ()):
            counts[b] = counts.get(b, 0) + 1
    # §467 命定主角双计：接收者在场其羁绊各 +1。
    _hdr = getattr(state, "halo_double_bond_recipient", None)
    if _hdr and _hdr in field_names:
        for b in cb.get(_hdr, ()):
            counts[b] = counts.get(b, 0) + 1
    for name in field_names:
        # 同人同羁绊星徽只计一枚：worn 重复记账不得多算
        # （2026-12-21 猫两枚幻月记录致 toast 计数 6、实 5）。
        for b in dict.fromkeys(state.worn.get(name, ())):
            if b not in cb.get(name, ()):
                counts[b] = counts.get(b, 0) + 1
    # §486 双龙吟羁绊选择授予：选定羁绊计数 +1（live
    # 连击 3->4 档实锤），记账在 state.bond_grants。
    for b, n in (getattr(state, "bond_grants", None)
                 or {}).items():
        if isinstance(n, int) and n > 0:
            counts[b] = counts.get(b, 0) + n
    return counts


def _target_members(target):
    bonds = _load("bonds.json")["bonds"]
    return [m for m in bonds[target["bond"]]["members"] if m not in SPECIAL]


def shop_purchase(board, offers, *, experience_price=None, skipped=None, state=None):
    if (qs := _base_strategy()) is not None:
        return qs.shop_purchase(board, offers, experience_price=experience_price,
                                skipped=skipped, state=state)
    assert_known(board, _resolve_state(state),
                 where="bond_farm.shop_purchase")
    if board.gold is None or board.level is None:
        _none_pause("board_gold_level", kind="unknown",
                    stage=board.stage, gold=board.gold,
                    level=board.level, source="bond_farm.shop_purchase")
        return None
    _cost_none = [o.name for o in offers
                  if getattr(o, "name", None)
                  and getattr(o, "cost", None) is None]
    if _cost_none:
        _none_pause("offer_cost", kind="unknown", stage=board.stage,
                    names=_cost_none, source="bond_farm.shop_purchase")
        return None
    if target:
        owned = owned_names(board)
        members = set(_target_members(target))
        for offer in offers:
            if offer.name in members and offer.name not in owned:
                cost = upstream.costs().get(offer.name, stars_key(offer))
                if board.gold >= cost:
                    return offer
        # T2：商店看见风堇就买（未持有、金币够时，优先于一般过滤）
        for offer in offers:
            if offer.name == "风堇" and offer.name not in owned:
                cost = upstream.costs().get(offer.name, stars_key(offer))
                if board.gold >= cost:
                    return offer
        # 升星只保留核心：已拥有的同名卡一律不买（核心除外，保通关）
        core = board.core or (board.lineup.core if board.lineup else None)
        members_done = members <= owned
        offers = tuple(
            o for o in offers
            if o.name == core
            or (o.name not in owned and (stars_key(o)) <= 1)
            # T1：成员买齐后有闲钱，生存位同名卡也放行（升星/补生存）
            or (members_done and (o.name in board.sustain or o.name in board.healers))
        )
    # override 第 1 步 A4（2026-11-27）：无目标羁绊时不买，
    # 不再回原生 _shop_purchase_orig（已删）。
    return None


def one_buy_level_intent(board, price, state=None):
    """§341 买经验唯一路径（用户定性：买经验是傻逼设计，
    只给利息留钱）：备战席爆满且差一点升级才买一下，
    判据/执行在 core/one_buy_level。farm 买经验不许加回。"""
    from custom.core.one_buy_level import \
        one_buy_level_intent as _intent
    return _intent(board, price)


def should_refresh(board, price, refreshes, *, experience_price=None, state=None, events=None):
    """刷新只为买目标羁绊成员（用户 2026-11-21 定）：有目标时不走原生刷新。"""
    if (qs := _base_strategy()) is not None:
        return qs.should_refresh(board, price, refreshes,
                                 experience_price=experience_price, state=state, events=events)
    assert_known(board, _resolve_state(state),
                 where="bond_farm.should_refresh")  # §117
    if board.gold is None or board.level is None:
        _none_pause("board_gold_level", kind="unknown",
                    stage=board.stage, gold=board.gold,
                    level=board.level, source="bond_farm.should_refresh")
        return False
    if target:
        owned = owned_names(board)
        chars = _load("characters.json")["characters"]
        missing = []
        for m in _target_members(target):
            if m in owned:
                continue
            cost = chars.get(m, {}).get("cost") or upstream.costs().get(m, 1)
            start, end = WINDOWS.get(cost, (6, 10))
            if start <= board.level <= end:
                missing.append((m, cost))
        if missing and board.gold >= price + min(c for _, c in missing):
            extra = {"trigger": "bond_farm.should_refresh",
                     "missing": [m for m, _ in missing],
                     "gold": board.gold, "price": price,
                     "refreshes": refreshes}
            if events is not None:
                events.append(("shop", board, "refresh", extra))
            else:
                _log_shop(board, "refresh", extra)
            return True
        return False
    # override 第 1 步 A3（2026-11-27）：无目标羁绊时不刷新，
    # 不再回原生 _should_refresh_orig（已删）。
    return False


def bench_keep_set(board, target, state):
    """备战席保留集：目标成员 + 核心 +（场上无生存时的唯一备战生存卡）。

    接管局目标未定时（state.current_target 为 None）所有 pending 成员都保留，
    避免按错误目标把真目标成员卖掉。返回 (keep, field_names)。
    """
    keep = set(_target_members(target)) if target else set()
    if state.current_target is None:
        bonds = _load("bonds.json")["bonds"]
        for name in pending_bonds():
            keep |= set(bonds[name]["members"])
    keep.add(board.core)
    keep.add(board.lineup.core)
    field_names = {s.unit.name for s in board.field if s.unit}
    if not (field_names & (set(board.sustain) | set(board.healers))):
        bench_sustain = [s.unit.name for s in board.slots
                         if s.zone == "bench" and s.unit
                         and (s.unit.name in board.sustain or s.unit.name in board.healers)]
        if bench_sustain:
            keep.add(bench_sustain[0])
    return keep, field_names


def off_roster_bench(board, state=None):
    """激进出售：备战席只保留有用的，其余立即卖（不缺钱也卖）。

    保留：目标羁绊成员（格子不够上不了场也留）、场上角色的同名卡（升星）、
    核心、生存/治疗、特殊角色、带装备、非一星或星级未读清的卡。
    第一位面仍留一张最能补位的过渡卡（与原逻辑一致）。
    """
    if (qs := _base_strategy()) is not None:
        return qs.off_roster_bench(board, state)
    state = _resolve_state(state)

    if board.lineup is None:
        return ()
    if sell_gate(board, state, where="bond_farm.off_roster_bench"):
        return ()  # §117 未知不卖
    target = pick_target(board, state)
    # 非核心非羁绊一个不留（用户 2026-11-21 定）：保留集只剩目标成员+核心；
    # 例外：场上无生存且备战席只有一张生存卡时留它（部署会换上场，卖掉就没了）。
    keep, field_names = bench_keep_set(board, target, state)
    # 升星只保留核心：非核心同名卡只留一张（星级/装备最好的一张），多余副本可卖。
    # 例外（2026-11-21 3-7 偏差修）：目标成员还没上场时副本不卖（先上场再谈多余），
    # 终局节点目标成员一律不卖（全上场优先，腾位先卖非成员）。
    final = board.stage is not None and board.stage == board.final_node
    copies = {}
    for slot in board.slots:
        if slot.unit and not slot.blocked:
            copies.setdefault(slot.unit.name, []).append(slot)
    dup_sellable = set()
    for name, slots in copies.items():
        if name == board.core or len(slots) <= 1:
            continue
        if name in keep and (final or name not in field_names):
            continue
        best = max(slots, key=lambda s: (stars_key(s.unit), equipment_key(s.unit), s.zone != "bench"))
        for slot in slots:
            if slot is not best and slot.zone == "bench":
                dup_sellable.add(id(slot))
    sellable = [
        slot for slot in board.slots
        if slot.zone == "bench" and not slot.blocked and slot.unit
        and (slot.unit.name not in keep or id(slot) in dup_sellable)
        and slot.unit.name not in SPECIAL
        and sellable_name(slot.unit.name)
        and slot.unit.equipment == 0
    ]  # 非成员非核心无装备卡不论星级全卖（用户"一个都不留"；二星滞留是 B4 主因）
    # 出售顺序：非保留集先卖，成员副本最后（prepare 每轮只卖 outsiders[0]）
    sellable.sort(key=lambda s: s.unit.name in keep)
    # 备战席无空格且目标成员在席上等上场：卖掉最差的非成员非核心一星卡腾位，
    # 否则部署换人永远被堵（2026-11-21 接管局实锤）。
    if target and not board.empty_bench:
        counts = bond_counts(board, state)
        member_waiting = any(
            s.zone == "bench" and s.unit and s.unit.name in keep
            and target["bond"] in char_bonds().get(s.unit.name, ())
            for s in board.slots
        )
        if member_waiting and counts.get(target["bond"], 0) < target["need"]:
            field_sustain = {s.unit.name for s in board.field if s.unit} & (set(board.sustain) | set(board.healers))
            cands = [
                s for s in board.slots
                if s.zone == "bench" and not s.blocked and s.unit
                and s.unit.name not in keep and s.unit.name not in SPECIAL
                and s.unit.stars == 1 and s.unit.equipment == 0
                and s.unit.name not in field_sustain
            ] or [
                s for s in board.slots
                if s.zone == "bench" and not s.blocked and s.unit
                and s.unit.name not in keep and s.unit.name not in SPECIAL
                and s.unit.stars == 1 and s.unit.equipment == 0
            ]
            if cands:
                worst = min(cands, key=lambda s: max(
                    (upstream.slot_priority(board, s.unit, z) for z in ("front", "back")
                     if upstream.can_deploy_to(board, s.unit, z)), default=0))
                if worst not in sellable:
                    sellable.append(worst)
    if sellable and upstream.progress(board)[0] == 1:
        def filler_value(slot):
            return max((upstream.slot_priority(board, slot.unit, zone) for zone in ("front", "back")
                        if upstream.can_deploy_to(board, slot.unit, zone)), default=0), -slot.index

        sellable.remove(max(sellable, key=filler_value))
    return tuple(sellable)


def deploy_rank(name, members, wearers, core, sustain, healers, final,
                elation=(), aha=()):
    """部署优先级：成员 0 > 佩戴者 1 > 欢愉 2（§399 phantom
    佩戴幻月/凑数，没星徽也上场）> 核心/风堇 3 > 生存 4 >
    核心（终局）5 > 其余 6。elation 空集时与旧序等价。"""
    if name in members:
        return 0
    if name in wearers:
        return 1
    if name in elation and name not in aha:
        return 2
    if name in aha:
        return 3
    if name == core:
        return 5 if final else 3
    if name == "风堇":
        return 3  # T2：生存优先风堇（填空位时先于其他生存）
    if name in sustain or name in healers:
        return 4
    return 6


def deployment(board, *, overflow=False, state=None, events=None):
    """§214 目标阵容求解器适配器（bond_farm 同批迁移，旧三段
    瀑布已删）：只组装 policy。rank 口径不变：成员0 佩戴者1
    核心/风堇2 生存3 核心终局4 其余5；非终局成员新增受 need
    上限（group_cap=need-星徽数）、填空 rank<=3、不换人（B5）；
    终局成员全上、rank<=3 可换人、填空 rank<=5。"""
    if (qs := _base_strategy()) is not None:
        return qs.deployment(board, overflow=overflow, state=state,
                             events=events)
    state = _resolve_state(state)
    assert_known(board, state, where="bond_farm.deployment")  # §117
    if getattr(board, "capacity", None) is None:
        _none_pause("board_capacity", kind="unknown",
                    stage=board.stage, source="bond_farm.deployment")
        return ()
    if overflow:
        return ()
    target = pick_target(board, state)
    if not target:
        return ()
    bond = target["bond"]
    final = board.stage is not None and board.stage == board.final_node
    members = set(_target_members(target))
    wearers = {n for n, bs in state.worn.items() if bond in bs}
    bond_now = bond_counts(board, state).get(bond, 0)
    field_members = sum(1 for s in board.field
                        if s.unit and s.unit.name in members)
    emblems = max(0, bond_now - field_members)
    # §416 phantom 已分发 qianxing_elation 通用基座，本文件
    # 只剩羁绊收集。
    policy = DeployPolicy(
        rank_of=lambda name: deploy_rank(
            name, members, wearers, board.core, board.sustain,
            board.healers, final),
        sustain_names=frozenset(set(board.sustain) | set(board.healers)),
        sustain_cap=None,
        final_roster=frozenset(members),
        core_names=frozenset({board.core} if board.core else ()),
        final=final,
        capacity=board.capacity,
        can_deploy_to=lambda u, z: upstream.can_deploy_to(board, u, z),
        can_move=lambda s, t, replacing_same_name=False:
            upstream.can_move(board, s, t,
                              replacing_same_name=replacing_same_name),
        empty_of=upstream.empty,
        stronger_bench_copy=lambda s: upstream.stronger_bench_copy(board, s),
        stars_of=stars_key,
        group_names=frozenset(members),
        group_cap=None if final else max(0, target["need"] - emblems),
        fill_max_rank=6 if final else 4,
        swap_max_rank=4,
        swap_only_final=True)
    move, solver_events = solve_deployment(board, policy)
    for reason, extra in solver_events:
        if reason in ("swap-blocked-no-spare", "final-member-stuck"):
            extra = {**extra, "bond_now": bond_now, "need": target["need"]}
        if events is not None:
            events.append(("deploy", board, reason, extra))
        else:
            _log_deploy(board, reason, extra)
    return move


def guard_check(board, state=None):
    """终局节点对账决策：面板激活档 vs 需求。返回日志 dict 或 None（不适用时）。"""
    if (qs := _base_strategy()) is not None:
        return qs.guard_check(board, state)
    state = _resolve_state(state)
    if board.stage not in ("3-7", "3-5"):
        return None
    target = pick_target(board, state)
    if not target:
        return None
    panel = dict(state.last_panel)
    activated = panel.get(target["bond"], 0)
    ok = activated >= target["need"] or state.last_panel_counts.get(target["bond"], 0) >= target["need"]
    return {"stage": board.stage, "bond": target["bond"], "need": target["need"],
            "panel_activated": activated, "ok": ok, "panel": panel}


# §80-2 卖人双轨合并：腾位候选与是否腾位只走 custom 出口，
# 原生 disposable_bench/overflow_reserves/should_make_shop_space
# 在上游 strategy 层改为转调此处，不再自作决策。
def sell_candidates(board, state=None, reason="shop_space"):
    """§101 fail-closed：保护集算不出（core 为 None/任何异常）
    → inspect_pause + 空候选，永不拿空/残缺保护集卖人。
    core 取 board.core 或 lineup.core，两者皆 None 才算缺失。"""
    if (qs := _base_strategy()) is not None:
        return qs.sell_candidates(board, state, reason=reason)
    state = _resolve_state(state)
    if sell_gate(board, state, where="bond_farm.sell_candidates"):
        return ()  # §117 未知不卖统一
    fail = None
    try:
        core = getattr(board, "core", None) or (
            board.lineup.core if getattr(board, "lineup", None)
            else None)
        if core is None:
            fail = "core_missing"
        if fail is None:
            keep, _field = bench_keep_set(
                board, pick_target(board, state), state)
            protected = set(keep) | SPECIAL | {core}
            protected.discard(None)
            if not protected or core not in protected:
                fail = "protected_empty"
    except Exception as exc:
        fail = "error:" + repr(exc)[:160]
    if fail is not None:
        from custom.core.pause import inspect_pause

        inspect_pause("sell_candidates_protected_unknown",
                       strategy="bond_farm", fail_reason=fail,
                       stage=getattr(board, "stage", None))
        return ()
    return tuple(
        s for s in board.slots
        if s.zone == "bench" and not s.blocked and s.unit
        and s.unit.name not in protected and sellable_name(s.unit.name)
        and (equipment_key(s.unit)) == 0
        and (s.unit.stars == 1
             or (reason == "overflow" and s.unit.stars == 2)))


def should_make_shop_space(board, state=None):
    if (qs := _base_strategy()) is not None:
        return qs.should_make_shop_space(board, state)
    if board.gold is None:
        _none_pause("board_gold", kind="unknown", stage=board.stage,
                    source="bond_farm.should_make_shop_space")
        return False
    if not board.lineup or not board.front_count:
        return False
    if len(board.empty_bench) >= 2 or board.gold <= 0:
        return False
    return bool(sell_candidates(board, state, reason="shop_space"))

def spend_intent_summary(board, state=None, experience_price=None):
    """开战门花费意图摘要（§520 新增，shop guard 非 elation 路）：
    目标成员缺失（窗口内/全部）+ 满席一买升级意图。elation
    基座时委托基座同名函数。"""
    if (qs := _base_strategy()) is not None:
        return qs.spend_intent_summary(board, state, experience_price)
    state = _resolve_state(state)
    target = pick_target(board, state)
    missing_window, missing_all = [], []
    if target:
        owned = owned_names(board)
        chars = _load("characters.json")["characters"]
        for m in _target_members(target):
            if m in owned:
                continue
            missing_all.append(m)
            cost = chars.get(m, {}).get("cost") \
                or upstream.costs().get(m, 1)
            start, end = WINDOWS.get(cost, (6, 10))
            if board.level is not None and start <= board.level <= end:
                missing_window.append(m)
    from custom.core.one_buy_level import one_buy_level_intent as _ob
    return {"missing_window": missing_window,
            "missing_all": missing_all,
            "one_buy_level": _ob(board, experience_price)}


def supply_wanted_names(board, state):
    """补给刷新线「想要的」（§520 bond_farm 路）：目标成员缺失。"""
    if (qs := _base_strategy()) is not None:
        return qs.supply_wanted_names(board, state)
    target = pick_target(board, state)
    if not target:
        return set()
    owned = owned_names(board)
    return {m for m in _target_members(target) if m not in owned}


def supply_has_wanted(cards, board, state):
    if (qs := _base_strategy()) is not None:
        return qs.supply_has_wanted(cards, board, state)
    if not cards or board is None or state is None:
        return True
    wanted = supply_wanted_names(board, state)
    return any(c and c[0].text in wanted for c in cards)


def supply_pick(frame, board, state, layout=None):
    """补给选卡（§520 bond_farm 路，旧 coin supply_pick 已删）：
    目标成员缺失 > 风堇（未持有）> 最糟选最贵。"""
    if (qs := _base_strategy()) is not None:
        return qs.supply_pick(frame, board, state, layout=layout)
    cards = frame.supply_cards(layout) if layout is not None \
        else frame.supply_cards()
    if not cards or board is None or state is None:
        _none_pause_raise(
            "supply_cards", kind="unknown",
            stage=getattr(board, "stage", None),
            cards=bool(cards), board=board is not None,
            state=state is not None)
    if any(not c or c[0] is None or not c[0].text for c in cards):
        _none_pause_raise(
            "supply_card_name", kind="unknown",
            stage=getattr(board, "stage", None),
            names=[c[0].text if c and c[0] else None for c in cards])
    cards = [c for c in cards if c and c[0].text not in SPECIAL]
    if not cards:
        return None
    wanted = supply_wanted_names(board, state)
    for c in cards:
        if c[0].text in wanted:
            return c[0]
    owned = owned_names(board)
    if "风堇" not in owned:
        for c in cards:
            if c[0].text == "风堇":
                return c[0]
    chars = _load("characters.json")["characters"]

    def _cost(c):
        info = chars.get(c[0].text) or {}
        return info.get("cost") or 0

    return max(cards, key=_cost)[0]
