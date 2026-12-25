"""火花欢愉千星策略（elation 基座，phantom 参数化）。

目标：前期火花（1 费欢愉/幻月）追 2 星停，中间银狼LV.999 与
砂金·戏浪有谁上谁，终局十人千星 6 + 火花/银狼999/花火/阿哈，
欢愉 6 档与千星 6 人双跑；幻月 3 人常驻顺带愿力，phantom_wish
profile 只在愿力变体局激活增量（§211）。phantom_farm 为本基座
参数化追踪羁绊链路（§416/§462）。
§520 挤币大删：产币状态机/猫消费者全摘。§521 猫新口径
（用户 2026-12-25）：无猫早早买首张（见到买得起就买、不为
她刷商店、副本不主动买自然合并可）、高优先级维持场上后排
（部署 rank2，普通 outsider 挤不下）、卖出保护到 3-7
（终局可卖换金/腾位）、装备不优先给她（宝钻候选末位、
武装箱名单外）、星徽佩戴候选正常轮到就给。神迹登记表与商店位
分类在 core/shop_classify；装备意图走 core/intents 三组
（宝钻/银狼特殊件/阿哈件）+ core/arbiter 偏序。
"""

from dataclasses import replace

from custom.core import coin_actions, upstream
from custom.core.deploy_solver import DeployPolicy, solve_deployment
from custom.core.data import _load
from custom.core.logging import _log_deploy, _log_shop
from custom.core.unknown_gate import (assert_known, equipment_key,
                                      sell_gate, sellable_name,
                                      stars_key)
from custom.strategies.bond_farm import SPECIAL, WINDOWS, owned_names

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


BOND = "千星商会"
MEMBERS = ("翡翠", "砂金·戏浪", "爻光", "知更鸟·晴歌", "托帕&账账", "真珠")
# §212 名单（§210 二/§211 一截图实测）：火花 1 费前后台欢愉/幻月，
# 银狼LV.999 3 费前台欢愉/幻月，花火 2 费前台欢愉（终局成员），
# 星期日 2 费幻月过渡（mid 后可卖），那刻夏降临时 filler 不买不保护。
SPARK = "火花"
CAT = "赛飞儿"  # §521 猫口径单点（见模块 docstring）
SILVER_WOLF = "银狼LV.999"
SHUISHA = "砂金·戏浪"
ELATION_MEMBERS = (SPARK, "花火", "爻光", SILVER_WOLF, SHUISHA,
                   "星神★阿哈")
PHANTOM_MEMBERS = (SPARK, "真珠", "星期日", "绯英", SILVER_WOLF,
                   "千冶·刃", "不死途")
FINAL_ROSTER = MEMBERS + (SPARK, SILVER_WOLF, "花火", "星神★阿哈")
# §416 phantom_farm = 本通用基座参数化（用户2026-12-21定版）：
# 追踪羁绊换幻月 need9；千星专属不买（真珠是幻月成员照买，
# 砂金·戏浪/爻光虽欢愉也不买）；钱优先升级（无 save50 阶段，
# 未满10只买首张+阿哈重复，副本满10后才买且只到2星不追3星；
# §459 用户2026-12-21放宽：非A0-1低难度且关卡>=2-x时副本
# 不必等满10，提前买到2星，A0-1或1-x仍只首张）；
# 商店付费刷新禁（免费刷/开局刷除外）；
# 阿哈重复买、上场同千星。欢愉次选=花火（银狼/火花本是幻月）。
QIANXING_ONLY = ("翡翠", "砂金·戏浪", "爻光", "知更鸟·晴歌",
                 "托帕&账账")
PHANTOM_FINAL_ROSTER = PHANTOM_MEMBERS + ("花火", "星神★阿哈")


def _phantom():
    from custom.core.mode import phantom_mode
    return phantom_mode()


def target_bond():
    """§462 当前追踪羁绊（注册表单点，未启用回退幻月）。"""
    from custom.core.bond_targets import target_bond as _tb
    return _tb()


def target_members():
    """§462 目标羁绊成员（bonds.json 单点；幻月时与
    PHANTOM_MEMBERS 同集，顺序按 bonds.json）。"""
    from custom.core.bond_targets import bond_members
    members = bond_members(target_bond())
    return members or PHANTOM_MEMBERS


def aux_names():
    """§462 辅助保留：花火/火花欢愉辅助；与目标成员重合
    时不重复。§468 花火退出可买名单、已买保留部署 rank2
    与备战保留，本函数只供保留/部署，不再供购买。"""
    return tuple(n for n in ("花火", SPARK)
                 if n not in target_members())


def _char_cost(name):
    """名单排序费用：characters.json 单点；阿哈按首购价
    （图鉴 cost=7 是升格价，排序/购买用首购 4）。"""
    if name in AHA_NAMES:
        return AHA_FIRST_COST
    chars = _load("characters.json")["characters"]
    return chars.get(name, {}).get("cost") or 99


def phantom_buy_roster():
    """§468/§520 12 人可买名单单点：
    大类序 目标羁绊>阿哈>幻月兜底，类内费用低到高
    （同费按 bonds.json 成员序稳定），去重保留首次出现，
    截断 12。截断只切幻月兜底尾部高费，目标/阿哈恒完整。
    大类序只定名单构成与截断，购买优先级另走 _want_specs
    分组（阿哈>目标首张>兜底首张>目标副本）。
    want/部署/保留/补给/卖出五处消费统一读本名单。"""
    classes = (target_members(), (AHA_NAMES[0],), PHANTOM_MEMBERS)
    roster = []
    for members in classes:
        ordered = sorted(enumerate(members),
                         key=lambda p: (_char_cost(p[1]), p[0]))
        for _i, name in ordered:
            if name not in roster:
                roster.append(name)
    return tuple(roster[:12])


def phantom_fallback_names():
    """§468 幻月兜底集：名单内首次出现于幻月类者（非目标/
    阿哈）。只买首张、部署 rank5 填空不挤人。"""
    head = {AHA_NAMES[0]} | set(target_members())
    return tuple(n for n in phantom_buy_roster()
                 if n not in head)


def _target_thresholds():
    """§462 目标羁绊档位阈值（bonds.json；少女乐队恰好
    1/4 激活，阈值 (1,4) 部署求解按档位增益读）。"""
    from custom.core.bond_targets import bond_thresholds
    return bond_thresholds(target_bond()) or (3, 5, 7, 9)


def phantom_final_roster():
    """§468 保留/终局名单 = 12 人可买名单 + 花火（退可买、
    已买保留）。被截断的幻月成员不在名单，已持有按垃圾卖
    （佩戴者/光环豁免另行）。"""
    roster = list(phantom_buy_roster())
    if "花火" not in roster:
        roster.append("花火")
    return tuple(roster)


def _plan_participants(state):
    """§450 计划参与者：部署保留/卖出豁免读本轮计划快照
    （每轮 prepare 重算覆盖），不再有 intended flag。"""
    plan = getattr(state, "emblem_plan", None)
    if isinstance(plan, dict) and plan.get("wearer") and \
            plan.get("kind") in ("wear_now", "deploy_then_wear",
                                 "level_then_deploy_wear",
                                 "buy_then_deploy_wear",
                                 "unwear_bench"):
        return {plan["wearer"]}
    return set()


def final_roster():
    """当前模式终局名单（armament/gaps 等消费方单点读）。"""
    return phantom_final_roster() if _phantom() else FINAL_ROSTER


def _copy_target(board, state=None):
    """phantom 副本目标当量（单一判定源，§416/§459）。

    满10到2星(3)；§459 用户2026-12-21「非A0-1低难度且
    关卡>=2-x就允许买到2星，好像有点打不动」：两条件同
    时满足提前到2星，不必等满10。其余只首张(1)，不追
    3星。难度读观测 rank_tier（state.rank_tier，cycle
    每轮 resolve_rank 三层解析），无观测时读配置
    rank_target 与命名档 A0-1 敌人难度比（core/rank 单
    点，不硬编码魔法数）；难度未知 fail-closed 只首张。
    stage 解析失败/未知同样 fail-closed。"""
    if (getattr(board, "level", None) or 0) >= 10:
        return 3
    from custom.core.rank import enemy_rank_of, tier_of
    tier = getattr(state, "rank_tier", None)
    if isinstance(tier, int) and not isinstance(tier, bool):
        non_low = tier > tier_of("A0-1")
    else:
        from custom.core.mode import rank_target
        target = rank_target()
        non_low = (target is not None
                   and target > enemy_rank_of("A0-1"))
    if not non_low:
        return 1
    stage = getattr(board, "stage", None)
    try:
        plane_s, node_s = str(stage).split("-", 1)
        plane, _node = int(plane_s), int(node_s)
    except (TypeError, ValueError):
        return 1
    return 3 if plane >= 2 else 1


def _phantom_copy_reserve(board, state):
    """§459 bond_fill reserve：缺口 active 时最便宜缺失幻月
    成员买人钱（与 §424 刷新/§444 买经验 reserve 同口径）；
    非 active 返 0。副本购买不得吃掉这笔钱，首张本身是
    缺失成员不挡。"""
    from custom.core.gaps import phantom_bond_fill
    bf = phantom_bond_fill(board, state)
    if bf["state"] != "active":
        return 0
    costs = bf["evidence"].get("missing_costs") or []
    return min(costs) if costs else 0


def _copy_blocked_by_reserve(name, owned_eq, gold, cost, reserve):
    """纯判定：目标副本（已持有）买后金低于 reserve 则挡；
    §468 幻月兜底首张同挡（bond_fill 刷找目标成员时不许
    兜底先花掉 reserve）；目标首张/阿哈不挡。"""
    if not reserve or gold is None or cost is None:
        return False
    if gold - cost >= reserve:
        return False
    if name in phantom_fallback_names():
        return True
    return bool(owned_eq and name in target_members())
# 阿哈：准确名星神★阿哈（☆ 为另一写法/变体，识别时两者都认）。
# 首购 4 金（2026-12-11 14:32 用户亲口），升格 4→5→7 不实施。
AHA_NAMES = ("星神★阿哈", "星神☆阿哈")
AHA_FIRST_COST = 4
TRANSITION = ("花火", "星期日")
FIELD_SELL_ORDER = ("星期日", "那刻夏")
# 阶段线：第一个 3 星千星成员 → 攒 50 → 刷商店买成员。
SAVE_GOLD = 50
VALVE_GOLD = 70
VALVE_EMPTY_BENCH = 1
BENCH_TARGET_EMPTY = 3
# 神迹登记表/商店位分类单一来源 core/shop_classify（§520
# 自 qianxing_cat rehome），本模块只引用不复制。
from custom.core.shop_classify import (  # noqa: E402
    KNOWN_MIRACLES, MIRACLE_FIRST_SEEN_REASON, MIRACLE_INFO,
    classify_shop_slots, log_shop_slot_evidence)
SUPPLY_GEM_RANK = {"财富宝钻": 3, "红钻": 2, "蓝钻": 1}

# §211 profile 增量表（纯数据，策略函数读表不读 profile 名）：
# qianxing 默认千星优先；phantom_wish 只在愿力变体局激活增量
# （临时幻月件保护到 5 档、千冶·刃首张买留），非愿力局同
# qianxing（次命中次序在 core/data.opening_hit_order）。
PROFILE_TABLE = {
    "qianxing": {
        "phantom_temp_buy": (),
        "phantom_temp_protect": (),
        "sunday_sell_from": "mid_pivot",
    },
    "phantom_wish": {
        "phantom_temp_buy": ("绯英", "千冶·刃"),
        "phantom_temp_protect": ("星期日", "绯英", "千冶·刃"),
        "sunday_sell_from": "dual_bond",
    },
}


def elation_profile(state=None):
    """当前 profile（配置读，缺失 qianxing、未知 pause，见 core/mode）。"""
    from custom.core.mode import elation_profile as _profile
    return _profile()


def profile_table(state=None):
    return PROFILE_TABLE[elation_profile(state)]


def phantom_wish_active(state):
    """愿力增量是否激活：profile=phantom_wish 且变体=愿力。

    变体读不到（None=unknown）不激活、不猜（§211 轴 2）。"""
    state = _resolve_state(state)
    return (elation_profile(state) == "phantom_wish"
            and getattr(state, "phantom_variant", None) == "愿力")



def _resolve_state(state):
    if state is None:
        from custom import hooks

        return hooks.state
    return state


def _event(action, ok=True, shot_tag=None, **detail):
    """§66 埋点：结构化 log + 截图落地（复用 coin_actions 原语）。

    shot_tag 给出时先截图再记 log（shot 字段记相对路径；截图失败记
    log 不带 shot，不阻塞决策）。调用方在“下单/卖出”等动作前调本函数，
    保证截图在动作之前（神迹/阿哈：无截图+log 不下单）。
    """
    shot = None
    if shot_tag is not None:
        # §80-1 截图时机：神迹/阿哈判定可能走 catalog 复算（商店已收起），
        # 优先用 offers 读取时缓存的商店展开帧，无缓存才现截。
        if shot_tag in ("miracle_seen", "aha_buy"):
            try:
                from custom.core import shop as _shop_mod

                shot = _shop_mod.save_cached_shop_shot(shot_tag)
            except Exception:
                shot = None
        if shot is None:
            shot = coin_actions._save_fail_shot(shot_tag)
    if shot is not None:
        detail["shot"] = shot
    coin_actions._log(action, ok, **detail)


def _sustain_names(board):
    """决策层生存位集合：上游 sustain/healers + 真珠 + 长夜月
    （§520 自 qianxing_coin rehome；上游不含长夜月/真珠）。"""
    return (set(board.sustain) | set(board.healers)
            | {"真珠", "长夜月"})


def _owned(board):
    return owned_names(board)


def _stars_of(board):
    return {s.unit.name: (stars_key(s.unit)) for s in board.slots if s.unit}


def _field_names(board):
    return {s.unit.name for s in board.field if s.unit}


def _bench_empty_n(board):
    return sum(1 for s in board.slots
               if s.zone == "bench" and not s.unit)


def _equivalents(board, name):
    """某名全部副本的 1 星当量（1 星=1、2 星=3、3 星=9）。"""
    return sum(3 ** (stars_key(s.unit) - 1)
               for s in board.slots
               if s.unit and s.unit.name == name)


def spark_wanted(board):
    """火花是否还要买：当量 <3（未到 2 星）才买，2 星停（§211
    用户拍板；自然 3 星副本默认不吃，A0 校准再定）。
    §416/§459 phantom 副本目标读 _copy_target 单点。"""
    target = _copy_target(board) if _phantom() else 3
    return _equivalents(board, SPARK) < target


def silver_wolf_wanted(board):
    """银狼999 是否还要买：当量 <3（未到 2 星）才买。
    §416/§459 phantom 副本目标读 _copy_target 单点。"""
    target = _copy_target(board) if _phantom() else 3
    return _equivalents(board, SILVER_WOLF) < target


def cat_wanted(board):
    """§521 猫只买首张：未拥有才要，副本不主动买（升星意义
    不大，自然合并可接受）。target 羁绊成员时走 roster 目标
    口径，本函数只供非 roster 的猫 spec。"""
    return CAT not in _owned(board)


def stage_phase(board):
    """阶段状态机（§210 二）：棋盘推导、重启自然恢复。

    spark_seed：银狼999 与水砂都未拥有（前期火花）；
    mid_pivot：任一拥有（有谁上谁，星期日开始可卖）；
    dual_bond：欢愉场上 ≥5 且千星成员 ≥4 人上场（双羁绊成型，
    只看场上不看备战）。"""
    field = _field_names(board)
    elation_n = len(field & set(ELATION_MEMBERS))
    member_n = len(field & set(MEMBERS))
    if elation_n >= 5 and member_n >= 4:
        return "dual_bond"
    owned = _owned(board)
    if SILVER_WOLF in owned or SHUISHA in owned:
        return "mid_pivot"
    return "spark_seed"


def _transition_phase(board):
    """兼容别名：旧复制点统一改读 stage_phase。"""
    return stage_phase(board)


def _core_names(board):
    """当前核心集（部署 rank 0）：火花 + 已拥有的银狼999/水砂。

    谁先来谁当中间核心、后来者同样上场（§210 二阶段 2），
    棋盘推导不出先后顺序，故三人同 rank 0 不互换下场。"""
    owned = _owned(board)
    return {n for n in (SPARK, SILVER_WOLF, SHUISHA) if n in owned}


def _phantom_temp_names(state):
    """愿力增量临时幻月件（仅 phantom_wish+愿力变体激活）。"""
    if not phantom_wish_active(state):
        return ()
    return profile_table(state)["phantom_temp_buy"]


def _bench_member_waiting(board):
    """备战席有未上场千星成员（卖过渡队友腾位的信号）。"""
    field = _field_names(board)
    return any(s.zone == "bench" and s.unit and s.unit.name in MEMBERS
               and s.unit.name not in field for s in board.slots)



# ---------------------------------------------------------------- 纯决策函数

def copies_to_promote(n1, n2, field_stars=0):
    """到 3 星还差几张 1 星当量副本（3 合 1 链）。

    目标 3 星 = 9 当量；已有 n1 张 1 星 + n2 张 2 星 + 场上 field_stars
    星单位（当量 3^(field_stars-1)；场上无此人时 field_stars=0，当量 0）
    → 还差 max(0, 9 - (n1 + 3*n2 + field_eq))。校验：(1,2)→2、(2,2)→1、
    (0,2)→3、(2,1)→4、(0,0)→9；规格例：备战 (0,2) + 场上 1 星 → 2，
    备战 (0,2) + 场上 2 星 → 0，故 0/2/1 先于 0/2/2。人物自动合并
    保证 n1,n2 ∈ {0,1,2}。本函数只用于未到 3 星的成员（已到 3 星走
    “已到目标星级”分支）。
    """
    field_eq = 3 ** (field_stars - 1) if field_stars >= 1 else 0
    return max(0, 9 - (n1 + 3 * n2 + field_eq))


FINAL_STAGE = "3-7"


def _is_final_stage(board):
    """最后一关（3-7）：开打前没利息机会了，50 金下限无意义
    （2026-12-14 22:30 用户令）。stage 读不到按非终局（下限照旧）。"""
    final = getattr(board, "final_node", None) or FINAL_STAGE
    return getattr(board, "stage", None) == final


def spend_phase(board, state):
    """阶段线（纯函数，只读 board + 锁存 state）。

    spend：未拿到第一个 3 星千星成员（只管花）；save：已拿到、金 <50
    （攒到 50，不买不刷）；farm：金 ≥50（多余的刷商店买千星）。
    第一个 3 星一旦达成即锁存 state.first_3star（跨轮不丢）。
    gold 读不到时保持锁存阶段（读数失败不是阶段回退；shop_purchase /
    should_refresh 入口另有金 None 不买/不刷）。
    """
    state = _resolve_state(state)
    if _phantom():
        # §416 无 save50/farm 阶段：钱优先升级+首张/阿哈，
        # 不攒利息线（升级意图在 prepare 经验段每轮派生）。
        return "spend", False
    stars = _stars_of(board)
    first = bool(getattr(state, "first_3star", False))
    if not first:
        if any(stars.get(m, 0) >= 3 for m in MEMBERS):
            first = True
            state.first_3star = True
    if not first:
        return "spend", False
    gold = getattr(board, "gold", None)
    if gold is None:
        # 金读不到：不翻转阶段（读数失败不是阶段回退），保持锁存阶段。
        return getattr(state, "spend_phase", "spend"), True
    if gold < SAVE_GOLD and not _is_final_stage(board):
        return "save", True
    return "farm", True


def _phase_update(board, state):
    """阶段推进：transition 时记事件 + 截图（只在锁存翻转时记一次）。

    spend→save（第一个 3 星达成）：first_3star + spend_phase；
    save→farm（金到 50）：gold_50 + spend_phase。截图不暂停。
    shop_purchase / cycle_step 入口调；锁存 state.spend_phase 防重复记。
    """
    state = _resolve_state(state)
    phase, _first = spend_phase(board, state)
    before = getattr(state, "spend_phase", "spend")
    if phase == before:
        return phase
    state.spend_phase = phase
    stage = getattr(board, "stage", None)
    gold = getattr(board, "gold", None)
    if before == "spend" and phase == "save":
        stars = _stars_of(board)
        member = next((m for m in MEMBERS if stars.get(m, 0) >= 3), None)
        _event("first_3star", True, "first_3star",
                   stage=stage, gold=gold, member=member)
    elif before == "save" and phase == "farm":
        _event("gold_50", True, "gold_50",
                   stage=stage, gold=gold)
    _event("spend_phase", True, None, stage=stage, gold=gold,
               **{"from": before, "to": phase})
    return phase


def _phase_allows_buy(phase):
    """阶段门（购买）：spend/farm 放行；save 不放行（阿哈、神迹除外，
    调用方在分支里先行处理，不经过本门）。"""
    return phase in ("spend", "farm")


def member_buy_order(board):
    """买优先级：翡翠最高，其次当前未满 3 星的星级最低者。

    「最低」按星级读（设计稿 §七读法 3）；同星级按 MEMBERS 顺序。
    返回未满 3 星的成员名列表（已 3 星的不在内）。
    """
    stars = _stars_of(board)
    pending = [m for m in MEMBERS if stars.get(m, 0) < 3]
    return sorted(pending,
                  key=lambda m: (0 if m == "翡翠" else 1, stars.get(m, 0),
                                 MEMBERS.index(m)))


def aha_wanted(board, state):
    """阿哈是否该买：未拥有（场上+备战皆无）即想买；已拥有即不想买
    （只买一个，不买升星副本）。不判断金够（金够由调用方按 offer.cost 算）。
    §416 phantom 阿哈重复买（见了就买不限份数，用户定）。"""
    if _phantom():
        return True
    owned = _owned(board)
    return not (owned & set(AHA_NAMES))


def fengqin_wanted(board, state):
    """风堇是否该买：无真珠（场上+备战皆无）且场上无生存位且未拥有风堇。

    「只在没有真珠的时候买」按字面以真珠为准；场上已有其他生存
    （白露/长夜月）时再买风堇是浪费，故加了场上无生存条件（设计稿 §七读法 4）。
    """
    if _phantom():
        return False  # §416 非幻月/欢愉/阿哈不买，风堇不例外
    owned = _owned(board)
    if "真珠" in owned or "风堇" in owned:
        return False
    field = _field_names(board)
    return not (field & _sustain_names(board))


def excess_member_bench(board, state=None):
    """§120 三星后多余副本（2026-12-15 用户定）：成员已有 3 星
    主力后，其余备战副本全是多余，不追 4 星（任务要求除外，
    本策略无此任务）直接可卖，不等阀门（备战快满+金>70）。
    主力判定：场上有 3 星→备战全多余；场上未 3 星而备战有
    3 星→留一张备战 3 星主力（部署换上场），其余多余。
    equipment=None unknown 仍保留不卖（§117 fail-safe）。"""
    state = _resolve_state(state)
    out = []
    # §416 phantom 目标2星多余副本卖（不追3星）；§468
    # 兜底只首张（1星即满，备战副本全多余），花火保留2星。
    if _phantom():
        _fb = set(phantom_fallback_names())
        _pairs = [(m, 1 if m in _fb else 2)
                  for m in dict.fromkeys(
                      target_members() + aux_names()
                      + phantom_fallback_names())]
    else:
        _pairs = [(m, 3) for m in MEMBERS]
    for name, _target_stars in _pairs:
        field = [s for s in board.field if s.unit and s.unit.name == name]
        bench = [s for s in board.slots
                 if s.zone == "bench" and not s.blocked and s.unit
                 and s.unit.name == name
                 and s.unit.equipment is not None]
        if not bench:
            continue
        field_max = max((stars_key(s.unit) for s in field), default=0)
        bench_max = max(stars_key(s.unit) for s in bench)
        if max(field_max, bench_max) < _target_stars:
            continue
        keep = None
        if field_max < _target_stars:
            keep = next(s for s in bench
                        if stars_key(s.unit) >= _target_stars)
        out.extend(s for s in bench if s is not keep)
    return tuple(out)


def excess_core_bench(board, state=None):
    """火花/银狼999 到 2 星后的多余备战副本（2 星停）。

    主力判定同 excess_member_bench：场上有 2 星→备战全多余；
    场上未 2 星而备战有 2 星→留一张主力其余多余；总当量 <3
    （未到 2 星）全留。"""
    state = _resolve_state(state)
    out = []
    for name in (SPARK, SILVER_WOLF):
        if _equivalents(board, name) < 3:
            continue
        field = [s for s in board.field
                 if s.unit and s.unit.name == name]
        bench = [s for s in board.slots
                 if s.zone == "bench" and not s.blocked and s.unit
                 and s.unit.name == name
                 and s.unit.equipment is not None]
        if not bench:
            continue
        field_max = max((stars_key(s.unit) for s in field), default=0)
        keep = None
        if field_max < 2:
            keep = next((s for s in bench
                         if stars_key(s.unit) >= 2), None)
        out.extend(s for s in bench if s is not keep)
    return tuple(out)


def valve_sell_list(board, state):
    """卖阀门（规则 7）：备战席快满（空位 ≤1）且金 >70 时才非空。

    顺序：① 已到目标星级的成员多余副本先卖（已 3 星成员的备战副本；
    唯一 3 星主力保留——场上未到 3 星而备战席有 3 星时，那张 3 星是
    主力不是副本；砂金目标星级也是 3 星，不追 4 星——做成就是刷大数字
    之外的事）；② 其余成员副本按 copies_to_promote 降序（距离晋阶最难
    的先卖，场上单位计入当量），同距按（星级升序，MEMBERS 顺序）。数量上限恰好补到 3 个空位（与 L2 消费方式无关：
    全卖/只卖首张都安全）。排除：生效核心、未卖出的过渡
    队友、SPECIAL、有装备的卡、风堇（风堇走真珠规则，不进阀门）。
    本函数只算顺序与数量，不执行卖出（执行由 off_roster_bench 返回、
    L2 卖卡）。
    """
    state = _resolve_state(state)
    if _phantom():
        return ()  # §416 垃圾直卖，不走卖阀门
    gold = getattr(board, "gold", None)
    if gold is None:
        _none_pause(
            "board_gold", kind="unknown", stage=board.stage,
            source="qianxing_elation.valve_sell_list")
        return ()
    if gold <= VALVE_GOLD:
        return ()
    empty_n = _bench_empty_n(board)
    if empty_n > VALVE_EMPTY_BENCH:
        return ()
    if sell_gate(board, state, where="qianxing_elation.valve_sell_list"):
        return ()  # §117 未知不卖
    core = _core_names(board)
    sold = set(getattr(state, "sold_transition", None) or set())
    stars = _stars_of(board)
    field_stars = {}
    for s in board.field:
        if s.unit:
            field_stars[s.unit.name] = max(
                field_stars.get(s.unit.name, 0), stars_key(s.unit))
    # 备战席同名副本计数：(n1, n2, n3) 按星级分。
    counts = {}
    bench_copies = {}
    for s in board.slots:
        if s.zone != "bench" or not s.unit:
            continue
        name = s.unit.name
        if name not in MEMBERS:
            continue
        n1, n2, n3 = counts.get(name, (0, 0, 0))
        st = stars_key(s.unit)
        if st == 1:
            n1 += 1
        elif st == 2:
            n2 += 1
        else:
            n3 += 1
        counts[name] = (n1, n2, n3)
        bench_copies.setdefault(name, []).append(s)
    # 唯一 3 星主力：场上未到 3 星、备战席有 3 星时，留一张备战 3 星
    # （它是主力，部署会换上场；不是“副本”，绝不能卖）。场上有 3 星
    # 时备战席 3 星才是重复副本，可卖。
    keep_3star = {}
    for name, (n1, n2, n3) in counts.items():
        if n3 >= 1 and field_stars.get(name, 0) < 3:
            keep_3star[name] = next(
                s for s in bench_copies[name] if (stars_key(s.unit)) >= 3)
    # 候选：备战席成员副本（无装备）。
    cands = []
    for s in board.slots:
        if s.zone != "bench" or not s.unit or s.blocked:
            continue
        name = s.unit.name
        if name not in MEMBERS:
            continue
        if name in core or name in sold:
            continue
        if (equipment_key(s.unit)) > 0:
            continue
        if keep_3star.get(name) is s:
            continue  # 唯一 3 星主力不卖
        n1, n2, n3 = counts.get(name, (0, 0, 0))
        st = stars_key(s.unit)
        if n3 >= 1 or field_stars.get(name, 0) >= 3:
            # 已到目标星级（3 星）：多余副本全卖，最优先。
            rank = (0, 0, 0)
        else:
            # 未到 3 星：按到 3 星还差的当量降序（差得多的先卖；场上
            # 单位计入当量——0/2/1（场上 1 星，差 2）先于 0/2/2
            # （场上 2 星，差 0））。
            rank = (1, -copies_to_promote(n1, n2, field_stars.get(name, 0)), st)
        cands.append((rank, MEMBERS.index(name), s))
    cands.sort(key=lambda t: (t[0], t[1]))
    # 返回全序列表；数量截断由调用方（off_roster_bench）做：恰好补到
    # 3 个空位（扣掉基础可卖的 junk 数后再取）。
    return tuple(s for _, _, s in cands)


def field_sell_victim(board, state, rank_tier):
    """场上卖人（规则 6）：返回应卖的场上格，或 None。

    只在 A0-1（rank_tier == 0）触发；其余档（A6/未知）一律 None
    （fail-closed，A6 校准后再议）。条件：场上满编且备战席有未上场
    的终局十人（等换位）；受害者按 星期日→那刻夏 取场上首个——
    花火是终局成员永不卖。phantom_wish
    愿力局星期日保护到 dual_bond（profile 表 sunday_sell_from）。
    """
    if rank_tier != 0:
        return None
    if _phantom():
        # §468 场上垃圾（非12人名单/花火/伙伴/光环/佩戴者）
        # 且备战有幻月/花火/阿哈等换时卖场上垃圾一人。
        _keep = (set(phantom_buy_roster()) | set(aux_names())
                 | set(AHA_NAMES) | set(SPECIAL))
        if not _is_final_stage(board):
            _keep.add(CAT)  # §521 卖出保护到 3-7，终局可卖
        _wearers = {n for n, bs in getattr(state, "worn", {}).items()
                    if target_bond() in bs} | _plan_participants(state)
        _field = _field_names(board)
        _waiting = any(
            s.zone == "bench" and s.unit
            and (s.unit.name in _keep or s.unit.name in _wearers)
            and s.unit.name not in _field for s in board.slots)
        if not _waiting:
            return None
        return next((s for s in board.field
                     if s.unit and s.unit.name not in _keep
                     and s.unit.name not in _wearers
                     and not getattr(s.unit, "has_halo", False)),
                    None)
    # 场上是否满编读不到时不卖（fail-closed：没确认满编就卖人是错杀）。
    used = getattr(board, "used", None)
    capacity = getattr(board, "capacity", None)
    if used is None or capacity is None or used < capacity:
        return None
    field = _field_names(board)
    bench_members = [s for s in board.slots
                     if s.zone == "bench" and s.unit
                     and s.unit.name in FINAL_ROSTER
                     and s.unit.name not in field]
    if not bench_members:
        return None
    sell_from = profile_table(state)["sunday_sell_from"]
    phase_order = ("spark_seed", "mid_pivot", "dual_bond")
    sunday_sellable = (phase_order.index(stage_phase(board))
                       >= phase_order.index(sell_from)
                       and not phantom_wish_active(state))
    for name in FIELD_SELL_ORDER:
        if name == "星期日" and not sunday_sellable:
            continue
        slot = next((s for s in board.field
                     if s.unit and s.unit.name == name), None)
        if slot is not None:
            return slot
    return None


# ---------------------------------------------------------------- 策略入口

def pick_target(board=None, state=None):
    if _phantom():
        from custom.core.mode import phantom_need
        need = phantom_need()
        return {"bond": target_bond(), "need": need,
                "shortfall": max(0, need - len(target_members())),
                "hard": False}
    return {"bond": BOND, "need": 6, "shortfall": 0, "hard": False}


def build_lineup(state=None):
    """静态阵容偏好（L2 回退用）：终局十人站位（§210 二）。

    前台水砂/银狼999/阿哈/托帕/火花/花火，后台翡翠/爻光/真珠/
    知更鸟·晴歌；core=火花（前期核心，部署 rank 另走
    _core_names 三人同档）。继承字段清零（§84-7）。"""
    base = upstream.high_anaxa_lineup()
    if _phantom():
        _roster = phantom_final_roster()
        front = _roster[:6]
        back = _roster[6:]
        _fb = set(phantom_fallback_names())
        stars = tuple((m, 1 if m in _fb else 2) for m in _roster)
        kwargs = dict(
            front=front, back=back, stars=stars,
            key_supports=tuple(dict.fromkeys(
                _roster + base.key_supports)),
            emblems=(target_bond() + "星徽",), halos=(), dancers=(),
            settle_with=(), combo=frozenset(), combo_goal=0,
            level_from=(1, 1), three_star_level=None)
        try:
            return replace(base, core=SPARK, **kwargs)
        except TypeError:
            return replace(base, **kwargs)
    front = (SHUISHA, SILVER_WOLF, AHA_NAMES[0], "托帕&账账",
             SPARK, "花火")
    back = ("翡翠", "爻光", "真珠", "知更鸟·晴歌")
    stars = tuple((m, 3) for m in MEMBERS) + ((SPARK, 2),
                                              (SILVER_WOLF, 2))
    kwargs = dict(
        front=front, back=back, stars=stars,
        key_supports=tuple(dict.fromkeys(
            FINAL_ROSTER + base.key_supports)),
        emblems=(), halos=(), dancers=(), settle_with=(),
        combo=frozenset(), combo_goal=0,
        level_from=(1, 1), three_star_level=None)
    try:
        return replace(base, core=SPARK, **kwargs)
    except TypeError:
        return replace(base, **kwargs)

def _want_specs(board, state):
    """§332 全局要购买 specs：名单/目标当量/费用/窗口/顺序。

    目标：千星成员 3 星(9)、火花/银狼999 2 星停(3)、
    阿哈/花火/星期日/幻月临时/风堇首张(1，终局羁绊件
    不追星——花火追星口径未拍板，不发明)。顺序沿旧购买序：
    阿哈>火花>翡翠>银狼>其余成员>花火>星期日>幻月>风堇，
    tier（带星>一星持有>…）在注册表内排在顺序之前。
    """
    owned = _owned(board)
    chars = _load("characters.json")["characters"]

    def cost(name, default=1):
        return chars.get(name, {}).get("cost") or default

    def win(c):
        return WINDOWS.get(c, (6, 10))

    specs = []
    seq = 0

    def add(name, target, c, wanted, save_exempt=False, window=None,
            group=None, copy_group=None, no_refresh=False):
        nonlocal seq
        specs.append({"name": name, "target_eq": target, "cost": c,
                      "window": window or win(c), "wanted": wanted,
                      "seq": seq, "save_exempt": save_exempt,
                      "sort_group": group,
                      "copy_sort_group": copy_group,
                      "no_refresh": no_refresh})
        seq += 1

    if _phantom():
        # §468/§520 12 人名单（phantom_buy_roster 单点）购买序：
        # 阿哈0 > 目标首张1 > 幻月兜底首张2 >
        # 目标副本3（copy_sort_group）。兜底只首张（当量1），
        # 目标副本读 _copy_target，阿哈999 不变；
        # 花火退可买。seq 按名单序（类内费用升序）。
        # 窗口全开（不刷店，见到就买；窗口只供免费刷/硬闸）。
        _ct = _copy_target(board, state)
        _targets = set(target_members())
        _fallback = set(phantom_fallback_names())
        for m in phantom_buy_roster():
            if m in AHA_NAMES:
                add(m, 999, AHA_FIRST_COST, True,
                    save_exempt=True, window=(1, 10), group=0)
            elif m in _targets:
                add(m, _ct, cost(m), True, window=(1, 10),
                    group=1, copy_group=3)
            elif m in _fallback:
                add(m, 1, cost(m), True, window=(1, 10), group=2)
        # §521 猫首张 group2（兜底首张同组、目标副本 group3
        # 之前）：见到就买、不为她刷商店（no_refresh）。
        if CAT not in phantom_buy_roster():
            add(CAT, 1, cost(CAT, 3), cat_wanted(board),
                window=(1, 10), group=2, no_refresh=True)
        return specs
    add(AHA_NAMES[0], 1, AHA_FIRST_COST, aha_wanted(board, state),
        save_exempt=True)
    stage = getattr(board, "stage", None) or ""
    spark_win = (1, 10) if SPARK not in owned and stage.startswith("1-") else win(1)
    add(SPARK, 3, 1, spark_wanted(board), window=spark_win)
    order = member_buy_order(board)
    if "翡翠" in order:
        add("翡翠", 9, cost("翡翠", 5), True)
    add(SILVER_WOLF, 3, 3, silver_wolf_wanted(board))
    for m in order:
        if m != "翡翠":
            add(m, 9, cost(m), True)
    # §521 猫首张：成员之后、花火之前（tier 仍先于 seq，
    # merge_ready/one_copy 成员副本先于猫首张）；窗口全开
    # 早早买、不为她刷商店（no_refresh）、save 阶段不豁免。
    add(CAT, 1, cost(CAT, 3), cat_wanted(board),
        window=(1, 10), no_refresh=True)
    add("花火", 1, cost("花火", 2), "花火" not in owned)
    add("星期日", 1, cost("星期日", 2),
        stage_phase(board) == "spark_seed"
        and not _bench_member_waiting(board)
        and "星期日" not in owned)
    for name in _phantom_temp_names(state):
        add(name, 1, cost(name), name not in owned)
    add("风堇", 1, cost("风堇", 4), fengqin_wanted(board, state))
    return specs


def want_to_buy(board, state=None):
    """§332 全局要购买：game status 变化触发重算+显式 log。

    extra 含阶段/profile/变体——这些变了 wanted 口径就变，
    同属 game status 触发面。"""
    state = _resolve_state(state)
    from custom.core.want_to_buy import refresh_want_to_buy
    extra = (spend_phase(board, state)[0], stage_phase(board),
             getattr(state, "phantom_variant", None),
             _copy_target(board, state) if _phantom() else None)
    return refresh_want_to_buy(
        state, board, _want_specs(board, state), extra=extra,
        log=lambda a, ok, **d: _event(a, ok, None, **d))


def merge_purchase_custom(board, offer, state=None):
    """§332 带星判定自定义替代（删原生 merge_purchase 调用）：
    注册表 merge_ready 且商店一星。显式 log 在调用方。"""
    from custom.core.want_to_buy import is_merge_purchase
    return is_merge_purchase(want_to_buy(board, state), offer.name,
                             getattr(offer, "stars", 1))


def has_merge_ready(board, state=None):
    """§332 是否有带星可买（删原生 has_merge_pair 调用）。"""
    from custom.core.want_to_buy import merge_ready_names
    return bool(merge_ready_names(want_to_buy(board, state)))


def shop_purchase(board, offers, *, experience_price=None, skipped=None, state=None):
    """商店购买决策（L2 _shop 调用；返回 Offer 或 None）。

    顺序（§210 四.1）：神迹 > 阿哈 > 火花（首张+到 2 星副本）>
    翡翠 > 银狼999（首张+到 2 星，优先于非翡翠成员）>
    其余千星成员 > 花火/星期日首张 > 愿力临时幻月件 > 风堇。阶段门：save 阶段不买（阿哈、神迹
    除外——两者是无条件规则）；spend/farm 金够即买。金未读清不买。
    神迹首遇：截图 + log 在先，暂停核实后才返回 offer（恢复=买）；
    阿哈 §108 拆首买暂停，截图+log 后直接返回 offer。
    """
    state = _resolve_state(state)
    assert_known(board, state, where="qianxing_elation.shop_purchase")
    if board.gold is None or board.level is None:
        _none_pause(
            "board_gold_level", kind="unknown", stage=board.stage,
            gold=board.gold, level=board.level,
            source="qianxing_elation.shop_purchase")
        return None
    # §132 商店位 tagged union：先分类再决策。Unknown 在场
    # 不买任何卡（live 闸门 core/shop 已暂停留样本；此处是
    # catalog 复算路，返 None 触发重访）；首遇神迹走下方
    # 暂停定性路；其余只对确知变体分发，裸名字不作身份。
    from custom.core import shop as _shop_mod
    from custom.core.shop_slot import buyable_offer

    cached = _shop_mod.cached_shop_frame()
    slots, crops = classify_shop_slots(cached, offers)
    # §298 成功证据 log（ocr_alt/归一化/mismatch/头像入库）
    # shop_classify.log_shop_slot_evidence 单点。
    log_shop_slot_evidence(state, board.stage, slots, crops)
    # catalog 复算路 offers 可为售空后子集、缓存帧未必是商店
    # 展开帧，missing_column 在此不挡决策（live 感知门在
    # shop_step 用 live 帧严守五栏，缺栏非空照样暂停）。
    unknown_slots = [s for s in slots if s.kind == "unknown"
                     and s.reasons != ("missing_column",)]
    if unknown_slots:
        _event("shop_slot_unknown", False, None, stage=board.stage,
                   slots=[s.detail() for s in unknown_slots])
        return None
    offers = tuple(buyable_offer(s) for s in slots
                   if buyable_offer(s) is not None)
    phase = _phase_update(board, state)
    owned = _owned(board)
    # 1) 神迹变体：已知神迹确知才买；首遇神迹截图+log+暂停
    # 定性，恢复=买（§79）。金不够不买不刷（刷新闸禁刷）。
    miracle_slot = next(
        (s for s in slots if s.kind in ("miracle", "miracle_first_seen")),
        None)
    if miracle_slot is not None:
        m_name = getattr(miracle_slot, "name", None) \
            or miracle_slot.raw_name
        m_cost = miracle_slot.cost
        m_col = miracle_slot.column
        # §232 never 登记神迹：不买、不暂停，落到后续决策
        # （刷新闸同样放行，见 shop_slot.refresh_block_detail）。
        if getattr(miracle_slot, "policy", "buy") == "never":
            _seen_never = getattr(state, "miracle_never_seen",
                                  None)
            if _seen_never is None:
                _seen_never = state.miracle_never_seen = set()
            _nkey = (board.stage, m_name)
            if _nkey not in _seen_never:
                _seen_never.add(_nkey)
                _event("miracle_skip_never", True, None,
                           stage=board.stage, text=m_name,
                           cost=m_cost, column=m_col,
                           gold=board.gold)
        elif board.gold < m_cost:
            _seen_unafford = getattr(state, "miracle_unafford_seen",
                                     None)
            if _seen_unafford is None:
                _seen_unafford = state.miracle_unafford_seen = set()
            _ukey = (board.stage, m_name)
            if _ukey not in _seen_unafford:
                _seen_unafford.add(_ukey)
                _event("miracle_unaffordable", True, None,
                           stage=board.stage, text=m_name, cost=m_cost,
                           column=m_col, gold=board.gold)
        else:
            seen = getattr(state, "seen_miracles", None)
            if seen is None:
                seen = state.seen_miracles = set()
            seen.add(m_name)
            ev = miracle_slot.evidence
            _event("miracle_seen", True, "miracle_seen",
                       stage=board.stage, text=m_name, cost=m_cost,
                       column=m_col, gold=board.gold,
                       kind=miracle_slot.kind,
                       raw=miracle_slot.raw_name,
                       ocr_pattern=getattr(miracle_slot, "ocr_pattern",
                                           None),
                       border=getattr(miracle_slot.offer, "border", None),
                       portrait=ev.portrait_name,
                       miracle_class=ev.miracle_class_score,
                       identity_best=ev.miracle_best,
                       identity_same=ev.miracle_same_score,
                       identity_other=ev.miracle_other_name,
                       identity_other_score=ev.miracle_other_score)
            from custom.core import pause as _pause
            if miracle_slot.kind == "miracle_first_seen":
                _pause.pause_for_inspection_once(
                    f"{MIRACLE_FIRST_SEEN_REASON}:{m_name}",
                    stage=board.stage, text=m_name, cost=m_cost,
                    column=m_col)
            # §339 模板 grow：已知神迹按确知名；首遇 alt 候选
            # （已登记、身份分未证）暂停恢复=用户确认买，按候选
            # 真名 grow，下次截断名靠身份分≥0.99 自动确知。
            # 无候选真首遇不 grow（OCR 名可能截断，不污染库）。
            _grow_name = m_name if miracle_slot.kind == "miracle" \
                else getattr(miracle_slot, "candidate", None)
            if _grow_name and crops.get(m_col) is not None:
                from custom.core import miracle_db as _mdb
                _mdb.grow(_grow_name, crops[m_col],
                          stage=board.stage, source="live")
            if _grow_name:
                m_name = _grow_name
            _mb = getattr(state, "miracles_bought", None)
            if _mb is None:
                _mb = state.miracles_bought = []
            _mb.append(m_name)
            _event("miracle_buy", True, None,
                       stage=board.stage, text=m_name, cost=m_cost,
                       column=m_col, gold=board.gold)
            return buyable_offer(miracle_slot) or replace(
                miracle_slot.offer, name=m_name, cost=m_cost)
    # §332 全局要购买驱动购买（旧分段瀑布删）：注册表按
    # tier（带星 merge_ready > 一星持有 one_copy > progress >
    # first_copy）+既有顺序排。格子紧张（空位<2）不刷只买
    # 带星的——非带星人在店也不买（神迹不占格已在上处理）；
    # 没有两个同人物一星时，一星持有者列可购买优先（买第二
    # 张凑对，注册表 buy_class=one_copy_priority）。
    entries = want_to_buy(board, state)
    # §459 副本不吃 bond_fill reserve（首张优先已在注册表
    # 分组排序，reserve 挡的是金不够同时买副本+留买人钱）。
    _reserve459 = _phantom_copy_reserve(board, state) \
        if _phantom() else 0
    _empty = getattr(board, "empty_bench", None)
    tight = _empty is not None and len(_empty) < 2
    for entry in entries:
        if tight and entry["tier"] != "merge_ready":
            continue
        if not _phase_allows_buy(phase) and not entry["save_exempt"]:
            continue
        for offer in offers:
            if offer.name != entry["name"] and not (
                    entry["name"] in AHA_NAMES
                    and offer.name in AHA_NAMES):
                continue
            cost = getattr(offer, "cost", None)
            if cost is None:
                _none_pause(
                    "offer_cost", kind="unknown", stage=board.stage,
                    name=offer.name, gold=board.gold)
                continue
            if board.gold < cost:
                continue
            if _copy_blocked_by_reserve(
                    entry["name"], entry["owned_eq"],
                    board.gold, cost, _reserve459):
                _seen_r = getattr(state, "_copy_reserve_seen", None)
                if _seen_r is None:
                    _seen_r = state._copy_reserve_seen = set()
                _rkey = (board.stage, entry["name"], board.gold)
                if _rkey not in _seen_r:
                    _seen_r.add(_rkey)
                    _event("phantom_copy_reserve_skip", True,
                               None, stage=board.stage,
                               name=entry["name"], cost=cost,
                               gold=board.gold,
                               reserve=_reserve459)
                continue
            if entry["name"] in AHA_NAMES:
                _event("aha_buy", True, "aha_buy",
                           stage=board.stage, name=offer.name,
                           cost=cost, gold=board.gold)
            _event("want_to_buy_pick", True, None,
                       stage=board.stage, name=offer.name, cost=cost,
                       gold=board.gold, tier=entry["tier"],
                       buy_class=entry["buy_class"], tight=tight,
                       owned_eq=entry["owned_eq"],
                       target_eq=entry["target_eq"])
            return offer
    # §450 商店消费者：计划 buy_then_deploy_wear 才买新人，
    # 区位兼容已在计划生成时匹配验证（前台新人进不了空
    # 后台且无重排时计划根本不生成，不再买完才发现）。
    if not tight:
        from custom import hooks as _hooks450
        _plan450 = _hooks450.emblem_plan_for_offers(board, offers)
        if _plan450 is not None and \
                _plan450.kind == "buy_then_deploy_wear":
            _pick = next((o for o in offers
                          if o.name == _plan450.offer_name), None)
            if _pick is not None:
                _event("emblem_plan_buy_newcomer", True, None,
                           stage=board.stage, name=_pick.name,
                           cost=_pick.cost, gold=board.gold,
                           bond=_plan450.bond,
                           target_zone=_plan450.target_zone)
                return _pick
    if tight:
        _seen_tight = getattr(state, "_tight_starred_seen", None)
        if _seen_tight is None:
            _seen_tight = state._tight_starred_seen = set()
        _tkey = (board.stage, tuple(sorted(o.name for o in offers)))
        if _tkey not in _seen_tight:
            _seen_tight.add(_tkey)
            _event("tight_only_starred_skip", True, None,
                       stage=board.stage, gold=board.gold,
                       offers=[o.name for o in offers],
                       starred=[e["name"] for e in entries
                                if e["tier"] == "merge_ready"],
                       one_copy=[e["name"] for e in entries
                                 if e["buy_class"]
                                 == "one_copy_priority"])
    # 否定决策补 log（沿用旧口径，每 (stage, offers 名单) 只记一次）。
    seen = getattr(state, "_shop_skip_seen", None)
    if seen is None:
        seen = state._shop_skip_seen = set()
    key = (board.stage, tuple(sorted(o.name for o in offers)))
    if key not in seen:
        seen.add(key)
        _log_shop(board, "shop-skip", {
            "trigger": "qianxing_elation.shop_purchase",
            "offers": [[o.name, o.cost] for o in offers],
            "gold": board.gold, "phase": phase})
    # §75 诊断：想要的（成员含变体/阿哈）在店却没买，记定性字段。
    wanted = [o for o in offers
              if o.name in FINAL_ROSTER or o.name in AHA_NAMES]
    if wanted:
        dkey = (board.stage, tuple(sorted(o.name for o in offers)),
                board.gold)
        dseen = getattr(state, "_shop_diag_seen", None)
        if dseen is None:
            dseen = state._shop_diag_seen = set()
        if dkey not in dseen:
            dseen.add(dkey)
            _log_shop(board, "shop-skip-wanted", {
                "trigger": "qianxing_elation.shop_purchase",
                "offers": [[o.name, o.cost] for o in offers],
                "gold": board.gold, "spend_phase": phase,
                "member_stars": {m: _stars_of(board).get(m, 0)
                                 for m in MEMBERS},
                "bench_empty": _bench_empty_n(board)})
    return None


def should_refresh(board, price, refreshes, *, experience_price=None, state=None, events=None):
    """刷新决策（L2 _shop 调用）。

    §332空位<2紧张不刷只买带星（旧金门/豁免删）；save阶段一律不刷（攒50）；farm 阶段只花多余的刷（刷后金 ≥50）；
    最后一关 3-7 去 50 下限（§108b，没利息机会了，phase 亦恒 farm）；
    spend 阶段按缺失集刷（成员/阿哈/过渡队友首张），
    留最便宜缺失项价格。§83 删 cap6：无策略性刷新上限，停止只靠
    save/farm 金币线与缺失集为空；机制护栏在 core/shop.py。
    """
    state = _resolve_state(state)
    assert_known(board, state, where="qianxing_elation.should_refresh")
    if board.gold is None or board.level is None:
        _none_pause(
            "board_gold_level", kind="unknown", stage=board.stage,
            gold=board.gold, level=board.level,
            source="qianxing_elation.should_refresh")
        return False
    phase = _phase_update(board, state)

    def _skip(reason):
        seen = getattr(state, "_refresh_skip_seen", None)
        if seen is None:
            seen = state._refresh_skip_seen = set()
        key = (board.stage, reason)
        if key in seen:
            return
        seen.add(key)
        extra = {"trigger": "qianxing_elation.should_refresh", "reason": reason,
                 "gold": board.gold, "price": price, "refreshes": refreshes,
                 "phase": phase}
        if events is not None:
            events.append(("shop", board, "refresh-skip", extra))
        else:
            _log_shop(board, "refresh-skip", extra)

    # §332 用户令（旧逻辑删）：格子紧张（空位<2）不刷只买
    # 带星的——刷新一律不刷（§325 金<60 与 §326 免费/终局
    # 豁免一并删，带星件靠当前店/腾格后空位>=2 再刷）；
    # empty_bench 未读不猜、按原门。
    _empty = getattr(board, "empty_bench", None)
    if _empty is not None and len(_empty) < 2:
        _skip("tight_no_refresh_only_starred")
        return False
    if _phantom():
        # §424 bond_fill 全局缺口消费：幻月人数（含备战席+
        # 佩戴）<人口且单刷命中概率>=5% 时付费刷找缺失成员，
        # 不封顶，留最便宜缺失成员买人钱 reserve；概率<5%
        # 不刷改买经验解锁（防低等级刷高费死锁）。终局照常刷。
        from custom.core.gaps import bond_fill_refresh_active
        _bf_active, _bf = bond_fill_refresh_active(board, state)
        if _bf_active:
            _reserve = min(_bf["evidence"]["missing_costs"])
            if board.gold >= (price or 0) + _reserve:
                extra = {"trigger": "bond_fill",
                         "missing": _bf["evidence"]["missing"],
                         "count": _bf["evidence"]["count"],
                         "capacity": _bf["evidence"]["capacity"],
                         "hit_probability": round(
                             _bf["evidence"]["hit_probability"], 4),
                         "gold": board.gold, "price": price,
                         "reserve": _reserve,
                         "refreshes": refreshes}
                if events is not None:
                    events.append(("shop", board, "refresh", extra))
                else:
                    _log_shop(board, "refresh", extra)
                return True
            _skip("bond_fill_gold_short")
            return False
        # §416 商店付费刷新禁（钱优先升级/首张）；免费刷
        # （price=0）且有要购买缺口才刷，开局环境刷不在此列。
        if price and price > 0:
            _skip("phantom_no_paid_refresh")
            return False
        _entries = want_to_buy(board, state)
        _missing = [e for e in _entries
                    if not e.get("no_refresh")
                    and (e["name"] not in AHA_NAMES
                         or not (_owned(board) & set(AHA_NAMES)))]
        if _missing:
            return True
        _skip("phantom_free_refresh_no_missing")
        return False
    if phase == "save":
        _skip("save_phase")
        return False
    if phase == "farm" and not _is_final_stage(board) \
            and board.gold - price < SAVE_GOLD:
        _skip("save50_floor")
        return False
    # §332 刷新目标=全局要购买注册表（旧 missing 瀑布删）：
    # 窗口内 wanted 条目即刷新猎取集；带星/一星持有 tier
    # 随 log，game status 变化注册表已重算。
    entries = want_to_buy(board, state)
    missing = [(e["name"], e["cost"]) for e in entries
               if not e.get("no_refresh")
               and e["window"] and e["window"][0] <= board.level
               <= e["window"][1]]
    reserve = min((c for _, c in missing), default=0)
    if missing and board.gold >= price + reserve:
        extra = {"trigger": "qianxing_elation.should_refresh",
                 "missing": [m for m, _ in missing],
                 "starred": [e["name"] for e in entries
                             if e["tier"] == "merge_ready"],
                 "one_copy": [e["name"] for e in entries
                              if e["buy_class"]
                              == "one_copy_priority"],
                 "gold": board.gold, "price": price, "refreshes": refreshes}
        if events is not None:
            events.append(("shop", board, "refresh", extra))
        else:
            _log_shop(board, "refresh", extra)
        return True
    _skip("no_missing" if not missing else "gold_short")
    return False


def one_buy_level_intent(board, price, state=None):
    """§341 买经验唯一路径（用户定性：买经验是傻逼设计，
    只给利息留钱）：备战席爆满且差一点升级才买一下，
    判据/执行在 core/one_buy_level。farm 买经验不许加回。"""
    from custom.core.one_buy_level import \
        one_buy_level_intent as _intent
    return _intent(board, price)


def spend_intent_summary(board, state=None, experience_price=None):
    """§112/§341 开战门用花费意图摘要：窗口内未 3 星成员 +
    满席一买升级意图。gold 硬闸据此判「带钱出战是否策略确认」。"""
    state = _resolve_state(state)
    if _phantom():
        _owned_now = _owned(board)
        # §468 开战门缺失只认目标成员（兜底/花火缺失不挡）
        _missing = [m for m in target_members()
                    if m not in _owned_now]
        from custom.core.one_buy_level import phantom_exp_intent as _pe
        return {"missing_window": _missing, "missing_all": _missing,
                "one_buy_level": _pe(board, experience_price, state)}
    stars = _stars_of(board)
    chars = _load("characters.json")["characters"]
    missing_window, missing_all = [], []
    for name, wanted, cost in ((SPARK, spark_wanted(board), 1),
                               (SILVER_WOLF,
                                silver_wolf_wanted(board), 3)):
        if not wanted:
            continue
        missing_all.append(name)
        start, end = WINDOWS.get(cost, (6, 10))
        stage = getattr(board, "stage", None) or ""
        if board.level is not None and (
                start <= board.level <= end
                or (name == SPARK and stage.startswith("1-"))):
            missing_window.append(name)
    for m in MEMBERS:
        if stars.get(m, 0) >= 3:
            continue
        missing_all.append(m)
        cost = chars.get(m, {}).get("cost") or upstream.costs().get(m, 1)
        start, end = WINDOWS.get(cost, (6, 10))
        if board.level is not None and start <= board.level <= end:
            missing_window.append(m)
    from custom.core.one_buy_level import one_buy_level_intent as _ob
    return {"missing_window": missing_window,
            "missing_all": missing_all,
            "one_buy_level": _ob(board, experience_price)}


def _supply_cost(frame, card):
    """补给卡费用（§82）：characters.json 为准；查不到（如开拓主不在
    图鉴集）按卡面边框费用读数兜底并 log；仍读不到（None=unknown）
    none_pause 后 raise，不按 0 费排序（§101 第二块）。"""
    name = card[0].text
    if name in AHA_NAMES:
        return AHA_FIRST_COST
    try:
        chars = _load("characters.json")["characters"]
        info = chars.get(name) or {}
        if isinstance(info, dict) and info.get("cost"):
            return info["cost"]
        # §472 误读名双票还原（加权名字票+卡面羁绊集等值），
        # 不合仍走下方边框读数→None 暂停，门不放宽。
        from custom.core.ocr_alt import (supply_card_bonds,
                                         supply_name_resolve)
        hit = supply_name_resolve(
            name, chars, supply_card_bonds(frame, card[0].point))
        if hit["ok"] and hit["route"] == "weighted_bond":
            coin_actions._log(
                "supply_name_resolved", True, raw=name,
                candidate=hit["candidate"], score=hit["score"],
                second_score=hit["second_score"])
            return chars[hit["candidate"]]["cost"]
    except Exception:
        pass
    cost = None
    try:
        from types import SimpleNamespace

        cost = frame.card_cost(SimpleNamespace(
            point=card[0].point, zone="bench"))
    except Exception:
        cost = None
    if cost is None:
        try:
            cost = frame.offer_border_cost(card[0].point[0])
        except Exception:
            cost = None
    coin_actions._log("supply_cost_second_read", cost is not None,
                      name=name, cost=cost,
                      kind="unknown" if cost is None else "read")
    if cost is None:
        # 费用 None=unknown：不按 0 费参与最糟选排序，pause+raise。
        # §525 低监督处置放过后显式返 None，调用方排除该卡
        # （此前 None 流进 _worst_key 排序 TypeError）。
        _none_pause_raise(
            "supply_card_cost", kind="unknown", name=name)
        return None
    return cost


def supply_wanted_names(board, state):
    """§82 补给刷新线「想要的」：阿哈未拥有/缺的成员或
    <3 星升星副本（member_buy_order 即未满 3 星成员集）。"""
    if _phantom():
        # §468 补给想要集读 12 人名单：目标到副本目标、
        # 兜底只首张、阿哈恒要；花火退可买不算。
        wanted = set(AHA_NAMES)
        _ct = _copy_target(board, state)
        for m in target_members():
            if _equivalents(board, m) < _ct:
                wanted.add(m)
        for m in phantom_fallback_names():
            if _equivalents(board, m) < 1:
                wanted.add(m)
        return wanted
    wanted = set(member_buy_order(board))
    if spark_wanted(board):
        wanted.add(SPARK)
    if silver_wolf_wanted(board):
        wanted.add(SILVER_WOLF)
    if "花火" not in _owned(board):
        wanted.add("花火")
    if "星期日" not in _owned(board) \
            and stage_phase(board) == "spark_seed" \
            and not _bench_member_waiting(board):
        wanted.add("星期日")
    wanted.update(n for n in _phantom_temp_names(state)
                  if n not in _owned(board))
    if aha_wanted(board, state):
        wanted.update(AHA_NAMES)
    return wanted


def supply_has_wanted(cards, board, state):
    """五卡里有想要的即停刷（已有成员升星副本直接拿，不为更好刷掉）。"""
    if not cards or board is None or state is None:
        return True
    wanted = supply_wanted_names(board, state)
    return any(c and c[0].text in wanted for c in cards)


def _supply_board_from_snapshot(frame):
    """§472 重启接管补给页 board 重建：choice 路由 board=None
    （08:45 接管 3-3 实锤 cards/state 有、board 无），supply_pick
    需 board 算持有当量。读 context_snapshot 人员重建伪棋盘，
    验证：快照关卡与当前同位面且不超前、人员非空；不过返
    None 走原 supply_cards 暂停，不猜。人员一致率在补给页
    无棋盘面可比，靠同位面关卡序+reset_match 失效口径挡
    跨局串用（§352/§404）。"""
    try:
        from types import SimpleNamespace as _NS

        from custom.core.context_snapshot import (_stage_key,
                                                  load_snapshot)
        snap = load_snapshot()
        if not snap or not snap.get("personnel"):
            return None
        snap_key = _stage_key(snap.get("stage"))
        frame_key = _stage_key(getattr(frame, "stage", None))
        if (snap_key is None or frame_key is None
                or snap_key[0] != frame_key[0]
                or snap_key > frame_key):
            return None
        slots = [_NS(unit=_NS(name=m["name"], stars=m.get("stars")),
                     zone=m.get("zone"), occupied=True, blocked=False,
                     index=i, point=(0, 0))
                 for i, m in enumerate(snap["personnel"])
                 if m.get("name")]
        if not slots:
            return None
        coin_actions._log(
            "supply_board_from_snapshot", True,
            snap_stage=snap.get("stage"),
            frame_stage=getattr(frame, "stage", None),
            personnel=len(slots))
        _field = [s for s in slots if s.zone in ("front", "back")]
        return _NS(slots=slots, stage=getattr(frame, "stage", None),
                   level=snap.get("level"), gold=snap.get("gold"),
                   hp=snap.get("hp"), field=_field,
                   capacity=max(snap.get("level") or 0, len(_field)),
                   used=len(_field),
                   front_count=sum(1 for s in slots
                                   if s.zone == "front"),
                   empty_bench=0, lineup=[s.unit.name for s in _field],
                   sustain=None, healers=(), final_node=False)
    except Exception:
        return None


def supply_pick(frame, board, state, layout=None):
    """补给阶段按局内状态选卡（与旧 supply_pick 同签名）。

    优先级同商店购买序：阿哈 > 火花（到 2 星）> 翡翠 >
    银狼999（到 2 星）> 其余成员 > 花火/星期日首张 > 愿力
    临时件 > 风堇 > 最糟选最贵。SPECIAL 只滤伙伴、阿哈保留。
    """
    try:
        cards = frame.supply_cards(layout) if layout is not None else frame.supply_cards()
        if board is None and cards:
            board = _supply_board_from_snapshot(frame)
        if not cards or board is None or state is None:
            # §526 重启接管补给页 board 缺失（快照重建失败）：
            # 低监督选第一张有名卡硬推进不返 None；主线暂停。
            if cards and board is None:
                from custom.core import low_supervision as _ls526
                if _ls526.enabled():
                    _named = [c for c in cards
                              if c and c[0] is not None and c[0].text]
                    if _named:
                        coin_actions._log(
                            "supply_board_missing_first_named", False,
                            names=[c[0].text for c in _named])
                        return _named[0][0]
            _none_pause_raise(
                "supply_cards", kind="unknown",
                stage=getattr(board, "stage", None),
                cards=bool(cards), board=board is not None,
                state=state is not None)
            # 低监督放过后仍无卡可选：返第一张有名卡或 None
            # 上游 recruit_skip 处置（无卡面真无可选）。
            _named = [c for c in (cards or [])
                      if c and c[0] is not None and c[0].text]
            return _named[0][0] if _named else None
        if any(not c or c[0] is None or not c[0].text for c in cards):
            _none_pause_raise(
                "supply_card_name", kind="unknown",
                stage=getattr(board, "stage", None),
                names=[c[0].text if c and c[0] else None
                       for c in cards])
        # §472 误读名双票还原后进优先级匹配（藿蕾→藿藿类），
        # 还原不了保持原名走最糟选费用门/None 暂停，不猜。
        try:
            from types import SimpleNamespace as _NS472

            from custom.core.ocr_alt import (supply_card_bonds,
                                             supply_name_resolve)
            _chars472 = _load("characters.json")["characters"]
            _resolved472 = []
            for c in cards:
                if c[0].text not in _chars472:
                    _hit472 = supply_name_resolve(
                        c[0].text, _chars472,
                        supply_card_bonds(frame, c[0].point))
                    if _hit472["ok"]:
                        coin_actions._log(
                            "supply_name_resolved", True,
                            raw=c[0].text,
                            candidate=_hit472["candidate"],
                            score=_hit472["score"],
                            second_score=_hit472["second_score"])
                        c = (_NS472(text=_hit472["candidate"],
                                    point=c[0].point),) + tuple(c[1:])
                _resolved472.append(c)
            cards = _resolved472
        except Exception:
            pass
        _all_cards = cards
        cards = [c for c in cards
                 if c and (c[0].text not in SPECIAL
                           or c[0].text in AHA_NAMES)]
        if not cards:
            # §525 supply_pick 不得返 None 给下游：全是伙伴卡
            # 也选第一张有名卡（低监督/主线同口径，伙伴可卖）。
            coin_actions._log("supply_pick_all_special", False,
                              names=[c[0].text for c in _all_cards])
            return _all_cards[0][0]
        if _phantom():
            # §429 钻全面压成员（比成员难获得）：红钻>蓝钻>
            # 财富宝钻（宝钻排星徽链后）> 阿哈/幻月/花火。
            for _gem in ("红钻", "蓝钻", "财富宝钻"):
                for c in cards:
                    if len(c) > 1 and c[1] == _gem:
                        return c[0]
            # §468 补给序同购买序：阿哈 > 目标首张 >
            # 幻月兜底首张 > 目标副本 > 最糟最贵（下方）。
            _ct = _copy_target(board, state)
            _roster = phantom_buy_roster()
            _targets = set(target_members())
            _seq = list(AHA_NAMES) + [
                m for m in _roster if m in _targets
                and _equivalents(board, m) == 0]
            _seq += [m for m in phantom_fallback_names()
                     if _equivalents(board, m) < 1]
            _seq += [m for m in _roster if m in _targets
                     and 0 < _equivalents(board, m) < _ct]
            for _name in _seq:
                for c in cards:
                    if c[0].text == _name:
                        return c[0]
        else:
            pass
        # 1) 阿哈（未拥有）：刷到就拿。
        if aha_wanted(board, state):
            for c in cards:
                if c[0].text in AHA_NAMES:
                    return c[0]
        # 2) 火花到 2 星。
        if spark_wanted(board):
            for c in cards:
                if c[0].text == SPARK:
                    return c[0]
        # 3) 翡翠 > 银狼999 到 2 星 > 其余成员。
        order = [] if _phantom() else member_buy_order(board)
        seq = (["翡翠"] if "翡翠" in order else []) + \
            ([SILVER_WOLF] if silver_wolf_wanted(board) else []) + \
            [m for m in order if m != "翡翠"]
        for m in seq:
            for c in cards:
                if c[0].text == m:
                    return c[0]
        # 5) 花火首张任何阶段；星期日仅 spark_seed。
        owned = _owned(board)
        for name in (() if _phantom() else TRANSITION):
            if name in owned:
                continue
            if name == "星期日" and (stage_phase(board) != "spark_seed"
                                     or _bench_member_waiting(board)):
                continue
            for c in cards:
                if c[0].text == name:
                    return c[0]
        for name in _phantom_temp_names(state):
            if name in owned:
                continue
            for c in cards:
                if c[0].text == name:
                    return c[0]
        # 5) 生存：风堇（只在无真珠且场上无生存时）。
        if fengqin_wanted(board, state):
            for c in cards:
                if c[0].text == "风堇":
                    return c[0]
        # 6) 最糟情况（§82，2026-12-14 用户定）：选最贵的，不再
        # None 回上游瞎选。同费用装备偏好：财富宝钻>红钻>蓝钻>
        # 其余装备（SUPPLY_ITEMS 顺序）>无装备。
        try:
            from tasks.weekly.currency_wars import SUPPLY_ITEMS
        except Exception:
            SUPPLY_ITEMS = ()

        # §525 费用先全读：低监督下费用未知卡（叠字/残名读不出
        # 费用）排除出最贵候选并 log 卡名，从已知费用卡选；
        # 全未知选第一张有名卡。主线 _supply_cost 已 pause。
        _costs = {}
        _excluded = []
        for c in cards:
            _cost = _supply_cost(frame, c)
            if _cost is None:
                _excluded.append(c[0].text)
            else:
                _costs[id(c)] = _cost
        if _excluded:
            coin_actions._log("supply_cost_unknown_excluded", False,
                              excluded=_excluded,
                              stage=getattr(board, "stage", None))
        _known = [c for c in cards if id(c) in _costs]
        if not _known:
            coin_actions._log("supply_cost_all_unknown_first", False,
                              names=[c[0].text for c in cards],
                              stage=getattr(board, "stage", None))
            return cards[0][0]

        def _worst_key(c):
            item = c[1] if len(c) > 1 else None
            gem = SUPPLY_GEM_RANK.get(item, 0)
            equip_rank = (len(SUPPLY_ITEMS) - SUPPLY_ITEMS.index(item)
                          if item in SUPPLY_ITEMS else (1 if item else 0))
            # §428 phantom 钻优先跨费用（红>蓝），其余同旧口径
            if _phantom() and gem:
                return (100 + gem, _costs[id(c)], equip_rank)
            return (_costs[id(c)], gem, equip_rank)

        return max(_known, key=_worst_key)[0]
    except _PausedError:
        raise
    except Exception as exc:
        _hook_pause_raise(
            "supply_pick_error", exc,
            stage=getattr(board, "stage", None))


def _deploy_rank(name, core, sustain, healers, final, sold=(),
                 protect=()):
    """§212/§520 部署优先级：核心（火花/银狼999/水砂）0
    阿哈1 生存2（仅1个）终局十人/protect/星期日（spark 期或
    愿力保护期）3 其余4。core 可为名集；sold 内的星期日 rank 4。
    （旧猫1/持币2 档随 §520 删除，相对序不变。）"""
    cores = {core} if isinstance(core, str) else set(core or ())
    if name in cores:
        return 0
    if name in AHA_NAMES:
        return 1
    if name == CAT:
        return 2  # §521 高优先级维持后排，outsider(4)/终局(3)挤不下
    if name in sustain or name in healers \
            or name in ("真珠", "长夜月"):
        return 2
    if name in FINAL_ROSTER or name in protect:
        return 3
    if name == "星期日" and name not in sold:
        return 3
    return 4


def deployment(board, *, overflow=False, state=None, events=None):
    """§214 目标阵容求解器适配器（旧八段瀑布已删，见
    core/deploy_solver.py）：本函数只组装 policy 数据。rank 口径：
    核心三人0 阿哈1 生存2 终局十人3 其余4（§520）。"""
    state = _resolve_state(state)
    assert_known(board, state, where="qianxing_elation.deployment")
    if getattr(board, "capacity", None) is None:
        _none_pause("board_capacity", kind="unknown", stage=board.stage,
                    source="qianxing_elation.deployment")
        return ()
    if overflow:
        return ()
    final = board.stage is not None and board.stage == board.final_node
    core = _core_names(board) or {SPARK}
    sold = ({"星期日"} if stage_phase(board) != "spark_seed"
            and not phantom_wish_active(state) else set())
    protect = set(_phantom_temp_names(state))
    if _phantom():
        # §468/§520 部署序：目标0 佩戴者1 花火/火花2 阿哈3
        # 幻月兜底4填空不挤人 其余5撤下卖。
        _wearers = {n for n, bs in getattr(state, "worn", {}).items()
                    if target_bond() in bs} | _plan_participants(state)
        _members = target_members()
        _fallback = set(phantom_fallback_names())
        def _prank(name):
            # §462 部署羁绊优先：目标成员0 佩戴者1 辅助
            # （花火/火花，已买保留）2 阿哈3；幻月兜底4
            # 填空不挤人（fill_max=4/swap_max=3，
            # field_max=4 上场后不撤）；其余5 撤下卖。
            if name in _members:
                return 0
            if name in _wearers:
                return 1
            if name in aux_names() or name == CAT:
                return 2  # §521 猫同辅助档维持场上
            if name in AHA_NAMES:
                return 3
            if name in _fallback:
                return 4
            return 5
        policy = DeployPolicy(
            rank_of=_prank,
            sustain_names=frozenset(_sustain_names(board)),
            sustain_cap=None,
            final_roster=frozenset(phantom_final_roster()),
            core_names=frozenset(_members),
            final=final,
            capacity=board.capacity,
            can_deploy_to=lambda u, z: upstream.can_deploy_to(board, u, z),
            can_move=lambda s, t, replacing_same_name=False:
                upstream.can_move(board, s, t,
                                  replacing_same_name=replacing_same_name),
            empty_of=upstream.empty,
            stronger_bench_copy=lambda s: upstream.stronger_bench_copy(board, s),
            stars_of=stars_key,
            fill_max_rank=4, swap_max_rank=3, field_max_rank=4,
            bond_groups=(
                (frozenset(_members), _target_thresholds(), 1),
                (frozenset(ELATION_MEMBERS), (3, 4, 5, 6), 1),
            ))
        move, solver_events = solve_deployment(board, policy)
        for reason, extra in solver_events:
            if events is not None:
                events.append(("deploy", board, reason, extra))
            else:
                _log_deploy(board, reason, extra)
        return move
    policy = DeployPolicy(
        rank_of=lambda name: _deploy_rank(
            name, core, board.sustain, board.healers,
            final, sold, protect),
        sustain_names=frozenset(_sustain_names(board)),
        sustain_cap=None if final else 1,
        final_roster=frozenset(FINAL_ROSTER),
        core_names=frozenset(core),
        final=final,
        capacity=board.capacity,
        can_deploy_to=lambda u, z: upstream.can_deploy_to(board, u, z),
        can_move=lambda s, t, replacing_same_name=False:
            upstream.can_move(board, s, t,
                              replacing_same_name=replacing_same_name),
        empty_of=upstream.empty,
        stronger_bench_copy=lambda s: upstream.stronger_bench_copy(board, s),
        stars_of=stars_key,
        # §231 羁绊档位进部署目标：欢愉 3/4/5/6、幻月 3/5/7/9、
        # 千星按场上 3 星成员计级（1..6）。
        bond_groups=(
            (frozenset(ELATION_MEMBERS), (3, 4, 5, 6), 1),
            (frozenset(PHANTOM_MEMBERS), (3, 5, 7, 9), 1),
            (frozenset(MEMBERS), (1, 2, 3, 4, 5, 6), 3),
        ))
    move, solver_events = solve_deployment(board, policy)
    for reason, extra in solver_events:
        if events is not None:
            events.append(("deploy", board, reason, extra))
        else:
            _log_deploy(board, reason, extra)
    return move


def _log_sell_skip_equipped(board, state, slots, *, reason):
    """§112 sell_skip_equipped 诊断 log（去重）：本该卖却因装备
    读数/装备门跳过的备战卡有名有姓，不再静默死结。"""
    if not slots:
        return
    seen = getattr(state, "_sell_skip_eq_seen", None)
    if seen is None:
        seen = state._sell_skip_eq_seen = set()
    for slot in slots:
        key = (board.stage, slot.index, slot.unit.name, reason)
        if key in seen:
            continue
        seen.add(key)
        _event("sell_skip_equipped", True, None,
                   stage=board.stage, slot="bench" + str(slot.index),
                   name=slot.unit.name, stars=slot.unit.stars,
                   equipment=slot.unit.equipment, reason=reason)


def off_roster_bench(board, state=None):
    """备战席保留：终局十人（含升星副本）+ 星期日
    （spark 期或愿力保护期）+ 愿力临时件 + 生存至多 1 个，其余卖。
    那刻夏是临时 filler 不保护、普通可卖（§210 二）。风堇真珠规则、
    卖阀门、位面 1 filler 保留。"""
    state = _resolve_state(state)
    if board.lineup is None:
        return ()
    if sell_gate(board, state, where="qianxing_elation.off_roster_bench"):
        return ()  # §117 未知不卖
    owned = _owned(board)
    if _phantom():
        # §468 保留=12 人名单+花火+佩戴者，其余
        # 直卖（人口不足也卖；伙伴/光环另行保留；被截断
        # 幻月成员不在名单照卖）。
        _wearers = {n for n, bs in getattr(state, "worn", {}).items()
                    if target_bond() in bs} | _plan_participants(state)
        keep = set(phantom_final_roster()) | _wearers
        if not _is_final_stage(board):
            keep.add(CAT)  # §521 卖出保护到 3-7
        sellable = [
            slot for slot in board.slots
            if slot.zone == "bench" and not slot.blocked and slot.unit
            and slot.unit.name not in keep
            and slot.unit.name not in SPECIAL
            and sellable_name(slot.unit.name)
            and not getattr(slot.unit, "has_halo", False)
            and slot.unit.equipment is not None
        ]
        for slot in excess_member_bench(board, state):
            if slot not in sellable:
                sellable.append(slot)
        return tuple(sellable)
    keep = set(FINAL_ROSTER)
    if not _is_final_stage(board):
        keep.add(CAT)  # §521 卖出保护到 3-7，终局可卖换金/腾位
    if stage_phase(board) == "spark_seed" or phantom_wish_active(state):
        keep.add("星期日")
    keep.update(_phantom_temp_names(state))
    sustain_names = _sustain_names(board)
    field_names = {s.unit.name for s in board.field if s.unit}
    if not (field_names & sustain_names):
        bench_sustain = [s.unit.name for s in board.slots
                         if s.zone == "bench" and s.unit
                         and s.unit.name in sustain_names]
        if bench_sustain:
            if "真珠" in bench_sustain:
                keep.add("真珠")
            elif "真珠" not in owned:
                # 无真珠时只留第一个生存（风堇/白露/长夜月）；有真珠在
                # 场上时本分支不进（field 已有生存）；有真珠在备战时
                # 上面已只留真珠，风堇不留（直接卖）。
                keep.add(bench_sustain[0])
    # §112 克拉拉装备门：非保留集带装备卡可卖——sell_card 实锤
    # 卖带装备卡装备全数回背包。旧 equipment==0 门使备战非成员
    # 带装备卡三条卖路全堵、静默无 log（2026-12-14 3-7 克拉拉）。
    # equipment=None 是 unknown 不是 0：不卖 + sell_skip_equipped
    # 诊断 log（去重），不压平未知。
    sellable = [
        slot for slot in board.slots
        if slot.zone == "bench" and not slot.blocked and slot.unit
        and slot.unit.name not in keep
        and slot.unit.name not in SPECIAL
        and sellable_name(slot.unit.name)
        and slot.unit.equipment is not None
    ]
    # 带装备垃圾排无装备之后（稳定排序保现有卖序）。
    sellable.sort(key=lambda s: bool(s.unit.equipment))
    _log_sell_skip_equipped(board, state, [
        slot for slot in board.slots
        if slot.zone == "bench" and not slot.blocked and slot.unit
        and slot.unit.name not in keep
        and slot.unit.name not in SPECIAL
        and slot.unit.equipment is None], reason="equipment_unknown")
    # §120 三星后多余副本直接卖，不等阀门条件。
    for slot in excess_member_bench(board, state):
        if slot not in sellable:
            sellable.append(slot)
            _seen_x = getattr(state, "_excess_logged", None)
            if _seen_x is None:
                _seen_x = state._excess_logged = set()
            _kx = (board.stage, slot.index, slot.unit.name)
            if _kx not in _seen_x:
                _seen_x.add(_kx)
                _event("excess_sell", True, "excess_sell",
                           stage=board.stage,
                           slot="bench" + str(slot.index),
                           name=slot.unit.name,
                           stars=slot.unit.stars,
                           equipment=slot.unit.equipment)
    # 火花/银狼999 到 2 星后多余备战副本直接卖（2 星停、不追 3 星；
    # 场上未 2 星而备战有 2 星主力时留那张）。
    for slot in excess_core_bench(board, state):
        if slot not in sellable:
            sellable.append(slot)
    # 卖阀门（规则 7）：备战席快满 + 金 >70 时追加，恰好补到 3 个空位
    # （扣掉基础可卖数）。阀门追加按 (stage, 名单) 去重记 log + 截图。
    gold = getattr(board, "gold", None)
    empty_n = _bench_empty_n(board)
    if gold is not None and gold > VALVE_GOLD \
            and empty_n <= VALVE_EMPTY_BENCH:
        need = max(0, BENCH_TARGET_EMPTY - empty_n - len(sellable))
        if need > 0:
            picks = [s for s in valve_sell_list(board, state)
                     if s not in sellable][:need]
            if picks:
                sellable.extend(picks)
                _seen = getattr(state, "_valve_logged", None)
                if _seen is None:
                    _seen = state._valve_logged = set()
                _key = (board.stage, tuple(s.unit.name for s in picks))
                if _key not in _seen:
                    _seen.add(_key)
                    _event("valve_sell", True, "valve_sell",
                               stage=board.stage, gold=gold,
                               empty_bench=empty_n,
                               picks=[s.unit.name for s in picks])
    # 位面 1 保留一个过渡 filler，只在场上未满编时有意义。
    if sellable and upstream.progress(board)[0] == 1 \
            and board.used < board.capacity:
        def filler_value(slot):
            return (max((upstream.slot_priority(board, slot.unit, zone)
                         for zone in ("front", "back")
                         if upstream.can_deploy_to(board, slot.unit, zone)),
                        default=0), -slot.index)

        sellable.remove(max(sellable, key=filler_value))
    # 决策点埋点（那刻夏备战卖 / 风堇卖）：按 (stage, 位置) 去重。
    _seen = getattr(state, "_sell_logged", None)
    if _seen is None:
        _seen = state._sell_logged = set()
    for slot in sellable:
        name = slot.unit.name if slot.unit else None
        if name == "那刻夏":
            _key = (board.stage, "bench")
            if _key not in _seen:
                _seen.add(_key)
                _event("elation_filler_sell", True,
                           "elation_filler_sell",
                           stage=board.stage, name=name, where="bench")
        elif name == "风堇":
            _key = (board.stage, "bench")
            if _key not in _seen:
                _seen.add(_key)
                _event("fengqin_sell", True, "fengqin_sell",
                           stage=board.stage, name=name, where="bench")
    # §112 sell_equipped 对账 log：带装备非保护卡进 sellable
    # 即记，首个 live 样本核对装备回栏（推断升级实锤/回滚依据）。
    _eq_seen = getattr(state, "_sell_eq_seen", None)
    if _eq_seen is None:
        _eq_seen = state._sell_eq_seen = set()
    for slot in sellable:
        if slot.unit and slot.unit.equipment:
            _k = (board.stage, slot.index, slot.unit.name)
            if _k not in _eq_seen:
                _eq_seen.add(_k)
                _event("sell_equipped", True, None,
                           stage=board.stage,
                           slot="bench" + str(slot.index),
                           name=slot.unit.name,
                           stars=slot.unit.stars,
                           equipment=slot.unit.equipment, gold=gold)
    # 带装备但未进 sellable 的备战卡 skip 原因全记。
    _sell_ids = {id(s) for s in sellable}
    for slot in board.slots:
        if (slot.zone != "bench" or slot.blocked or not slot.unit
                or not slot.unit.equipment or id(slot) in _sell_ids):
            continue
        if slot.unit.name.startswith("未知占用"):
            _r = "unknown_name"
        else:
            _r = "protected"
        _log_sell_skip_equipped(board, state, [slot], reason=_r)
    return tuple(sellable)


def pick_swap_partner(board, dst, *, state=None):
    """为 dst 场上格挑对换搭档（§四十 Phase 1，bench_full swap 兜底；
    与旧版同签名，用本模块 _deploy_rank 与核心三人集）。"""
    if dst is None or dst.zone == "bench":
        return None
    state = _resolve_state(state)
    assert_known(board, state, where="qianxing_elation.pick_swap_partner")
    core = _core_names(board) or {SPARK}
    sold = ({"星期日"} if stage_phase(board) != "spark_seed"
            and not phantom_wish_active(state) else set())
    bench = [s for s in board.slots
             if s.zone == "bench" and s.unit and not s.blocked]
    candidates = []
    for s in bench:
        name = s.unit.name
        if name in core or name in SPECIAL:
            continue
        if not upstream.can_deploy_to(board, s.unit, dst.zone):
            continue
        rank = _deploy_rank(name, core, board.sustain,
                            board.healers, False, sold,
                            set(_phantom_temp_names(state)))
        candidates.append((rank, stars_key(s.unit), s))
    if not candidates:
        return None
    # rank 4（其余）优先，再 rank 3 成员；同 rank 星级升序（1 星先）。
    candidates.sort(key=lambda t: (-t[0], t[1]))
    return candidates[0][2]


def guard_check(board, state=None):
    """终局双对账（§210 二阶段 3）：千星面板激活档 vs 6 +
    欢愉/幻月场上计数（棋盘推导）。面板与棋盘不一致只 log
    留样本不暂停——星徽可解释面板高于场上计数，探针定性前
    不写死 pause 判据。"""
    state = _resolve_state(state)
    if board.stage not in ("3-7", "3-5"):
        return None
    panel = dict(state.last_panel)
    if _phantom():
        activated = panel.get(target_bond(), 0)
        field = _field_names(board)
        phantom_n = len(field & set(target_members()))
        from custom.core.mode import phantom_need
        need = phantom_need()
        result = {"stage": board.stage, "bond": target_bond(),
                  "need": need, "panel_activated": activated,
                  "phantom_field": phantom_n,
                  "ok": activated >= need, "panel": panel}
        logged = getattr(state, "_guard_logged", None)
        if logged is None:
            logged = state._guard_logged = set()
        if board.stage not in logged:
            logged.add(board.stage)
            coin_actions._log("guard", result["ok"],
                              stage=board.stage,
                              panel_activated=activated, need=need,
                              phantom_field=phantom_n)
        return result
    activated = panel.get(BOND, 0)
    field = _field_names(board)
    elation_n = len(field & set(ELATION_MEMBERS))
    phantom_n = len(field & set(PHANTOM_MEMBERS))
    result = {"stage": board.stage, "bond": BOND, "need": 6,
              "panel_activated": activated,
              "elation_field": elation_n, "phantom_field": phantom_n,
              "phantom_variant": getattr(state, "phantom_variant", None),
              "profile": elation_profile(state),
              "phase": stage_phase(board),
              "ok": activated >= 6, "panel": panel}
    logged = getattr(state, "_guard_logged", None)
    if logged is None:
        logged = state._guard_logged = set()
    if board.stage not in logged:
        logged.add(board.stage)
        coin_actions._log("guard", result["ok"], stage=board.stage,
                          panel_activated=activated, need=6,
                          elation_field=elation_n,
                          phantom_field=phantom_n,
                          phantom_variant=result["phantom_variant"],
                          profile=result["profile"],
                          phase=result["phase"])
    return result

def env_pick(frame):
    """环境回退：与旧版同（长线利好最契合千星 D 牌）。
    §416 phantom 未命中幻月邀请/概念股：选第一张已知非黑名单
    环境卡进1-1弃局刷（§396口径，返None会投资停滞死循环）。"""
    if _phantom():
        try:
            from custom.core import investment_db as _idb
            titles, texts = [], []
            for _i in range(3):
                _t = frame.investment_card_title(_i)
                titles.append(_t.text if _t is not None else None)
                texts.append("".join(
                    _lab.text
                    for _lab in frame.investment_card_texts(_i)))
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
    # §520 自 qianxing_coin rehome：长线利好最契合千星 D 牌。
    from custom.strategies.bond_farm import ENV_PREFS

    for name in ("长线利好",) + tuple(n for n in ENV_PREFS
                                      if n != "长线利好"):
        if label := frame.find(name, area=(210, 360, 1720, 420)):
            coin_actions._log("env_pick", True, env=name)
            return label
    # §112 环境兜底：偏好全 miss 时选第一张已知、非黑名单/限制
    # 环境卡；全未知/全否决仍返 None 走暂停，不盲选。
    try:
        from custom.core import investment_db as _idb
        titles, texts = [], []
        for _i in range(3):
            _t = frame.investment_card_title(_i)
            titles.append(_t.text if _t is not None else None)
            texts.append("".join(
                _lab.text for _lab in frame.investment_card_texts(_i)))
        identified = _idb.identify(titles, texts, kind="env")
        for card in identified:
            if (card["known"] and not card["blacklist"]
                    and not card["restriction"]
                    and not card["suspect_blacklist"]):
                label = frame.investment_card_title(card["index"])
                if label is not None:
                    coin_actions._log(
                        "env_pick_second_route", True, env=card["title"],
                        titles=titles)
                    return label
        coin_actions._log("env_pick_second_route", False, titles=titles,
                          reason="no_known_eligible")
    except Exception as exc:
        coin_actions._log("env_pick_second_route", False,
                          error=repr(exc)[:160])
    return None


def strategy_pick(frame):
    """策略卡（§520 自 qianxing_coin rehome）：投影仪/复制 >
    装备类（武装箱/进阶装备）> 金币/刷新经济 > 星徽 >
    None（落回原生）。"""
    best = None
    titles = []
    for index in range(len(upstream.investment_centers())):
        title = frame.investment_card_title(index)
        titles.append(title.text if title else None)
        effect = "".join(label.text for label in frame.investment_card_texts(index))
        text = (title.text if title else "") + effect
        if "投影仪" in text or "复制" in text:
            tier = 1
        elif "武装箱" in text or "进阶装备" in text or "装备" in text:
            tier = 2
        elif "金币" in text or "刷新" in text:
            tier = 3
        elif "星徽" in text:
            tier = 4  # §253 随便选择无特别强调好默认选星徽
        else:
            continue
        card = title or upstream.label("投资卡牌", frame.investment_card_point(index))
        if best is None or tier < best[0]:
            best = (tier, card)
    # 三选一补 log（2026-11-22 用户要求）：另外两张是什么也要可校验。
    # 去重（2026-11-27 巡查：同一 pick 在 07:39:47 连记 3 条；上游一轮
    # 内多次调用 strategy_pick，同 (titles, chosen) 只记一次）。
    _last = getattr(_resolve_state(None), "_strategy_pick_last", None)
    _key = (tuple(titles), best[1].text if best else None)
    if _key != _last:
        _resolve_state(None)._strategy_pick_last = _key
        coin_actions._log("strategy_pick", best is not None, titles=titles,
                          chosen=best[1].text if best else None,
                          tier=best[0] if best else None)
    return best[1] if best else None


# ---------------------------------------------------------------- 产币状态机


def _sell_deferred_pending_verify(game, board, slot, path):
    """§194 卖人前置门：目标是待验证部署移动的落点时本轮不卖。

    pending 是跨轮状态（本轮移动、下一轮 prepare DEPLOY 段验证），
    cycle_step 的卖人路径先于验证运行；不查 pending 就会把刚上场
    未验证的人卖掉，验证对空位必然失败（12-15/12-16 三连）。命中记
    sell_deferred_pending_verify 并返 True，调用方 return frame
    让本轮走到 prepare 先验证；验证清 pending 后下一轮照常卖。
    stage 不同不 defer（旧 pending 由 planner 节点切换清除）。
    """
    if slot is None:
        return False
    from custom.core.deployment import pending_move

    pending = pending_move(game)
    if not pending or pending.get("stage") != board.stage:
        return False
    dst = pending.get("dst")
    target = (slot.zone, slot.index)
    name = slot.unit.name if slot.unit else None
    hit = target == dst or (
        slot.zone in ("front", "back") and name is not None
        and name == pending.get("name"))
    if not hit:
        return False
    coin_actions._log(
        "sell_deferred_pending_verify", True, stage=board.stage,
        path=path, target=list(target), name=name,
        pending_src=list(pending["src"]) if pending.get("src") else None,
        pending_dst=list(dst) if dst else None,
        pending_name=pending.get("name"),
        pending_stars=pending.get("stars"))
    return True


def cycle_step(game, frame, board, state):
    """elation 基座单步（hooks.elation_cycle_step 调用；通用转场
    守卫链 光环/花园/梦境/遭遇/招募/投资 在前）。场上卖人守卫：
    满编且备战有终局十人等换时按 星期日→那刻夏 卖一人
    （只 A0-1，花火永不卖），卖出记 elation_field_sell + 截图
    + sold_transition，本轮即返；同受害者同 stage 连续 3 次
    失败 inspect_pause+清零再卖。核心缺失诊断以火花为准。
    §520 CoinMachine dispatch 已删：装备意图（芯片/阿哈件/
    宝钻）执行后直接返帧，prepare 仲裁段接管其余。"""
    try:
        from tasks.weekly.currency_wars_ui import Page

        if frame.page == Page.HALO:
            if getattr(state, "_halo_logged", None) != board.stage:
                state._halo_logged = board.stage
                coin_actions._log("halo_page", True, stage=board.stage,
                                  gold=board.gold)
            return frame
        if frame.page == Page.GARDEN or frame.has("选择奇美拉"):
            try:
                from custom.core.pause import inspect_pause
                inspect_pause("garden_unrouted", game=game,
                              stage=board.stage)
                return frame
            except Exception as exc:
                coin_actions._log("garden_second_route", False,
                                  stage=board.stage, error=repr(exc)[:200])
                _hook_pause_raise(
                    "garden_handler_error", exc, game=game,
                    stage=board.stage)
        if coin_actions._is_dream_weave_dialog(frame):
            from custom.core.special_shop import (
                handle_dream_weave_gate)
            frame = handle_dream_weave_gate(game, frame,
                                            board=board)
            return frame
        if frame.has("遭遇节点") and (frame.has("遭遇其一") or frame.has("遭遇其二")):
            frame, handled = coin_actions.handle_encounter(
                game, frame, stage=board.stage, state=state)
            return frame
        if (frame.page == Page.CHOICE and frame.choice == "补给阶段") or (
                frame.has("补给阶段") and frame.supply_selection() is not None):
            frame, handled = coin_actions.handle_recruit(
                game, frame, board, state)
            return frame
        try:
            from tasks.weekly.currency_wars_ui import INVESTMENT_CHOICES as _IC3
            _is_invest = (frame.page == Page.CHOICE
                          and (frame.choice == "投资环境"
                               or frame.choice in _IC3))
        except Exception:
            _is_invest = False
        if _is_invest:
            from custom.core.choice_machine import is_opening_page as _is_opening_page
            if _is_opening_page(game, frame, board):
                return frame
            frame, handled = coin_actions.handle_investment(
                game, frame, board, state)
            return frame
        if frame.page != Page.BOARD:
            return frame
        # §114：弃局已确知（flag+confirmed）直接返帧，prepare
        # 步后检查即抛——不跑 inventory/卖人/dispatch 全链。
        if getattr(game, "_custom_abandon_opening", False) and \
                getattr(game, "_custom_abandon_confirmed", False):
            return frame
        assert_known(board, state, where="qianxing_elation.cycle_step")
        # §66 入口：阶段推进（transition 记事件）+ 缓存 rank_tier。
        # §126：rank 解析三层——原生观测（落盘）> 落盘恢复（stage
        # 守卫）> 配置目标推导。旧口径只读 game._custom_rank，它只在
        # 开局职级页写入一次，重启接管中途对局恒 None，field_sell
        # 守卫（只 A0-1）随之恒关：§76 过渡阶段状态机是棋盘推导、
        # 重启自然恢复，但 rank 守卫没跟上，那刻夏一直卖不掉。
        _phase_update(board, state)
        # §127 rank 感知端：无观测值（重启接管/新局未过职级页）
        # 时点顶部末端 boss 节点（当前/未来恒可点，已过去关卡
        # 点不了）读详情面板左下角「标准博弈 A0 黑铁1 敌人
        # 难度1」，替代 §126 落盘/配置推导；读不到/关不掉
        # 面板 perceive_rank 内 pause+抛，不落回推导猜。
        # 读到写回 game._custom_rank，resolve 走 observed 落盘。
        if not getattr(game, "_custom_rank", None):
            from custom.core.rank_perception import perceive_rank
            _pt, _pe, frame = perceive_rank(game, frame, board.stage)
            game._custom_rank = (_pt, _pe)
        from custom.core.rank import resolve_rank
        (_tier, _enemy, _src) = resolve_rank(game, board.stage)
        state.rank_tier = _tier
        state.rank_source = _src
        if getattr(state, "_rank_source_logged", None) != (_tier, _src):
            state._rank_source_logged = (_tier, _src)
            coin_actions._log("rank_resolved", _tier is not None,
                              stage=board.stage, rank_tier=_tier,
                              enemy_rank=_enemy, source=_src,
                              phase=stage_phase(board),
                              profile=elation_profile(state),
                              phantom_variant=getattr(state, "phantom_variant", None))
        if board.stage in ("1-9", "2-7", "3-7") \
                and getattr(state, "_boss_logged", None) != board.stage:
            state._boss_logged = board.stage
            coin_actions._log(
                "boss_node", True, stage=board.stage, gold=board.gold)
            try:
                _img = getattr(frame, "image", None)
                if _img is not None and hasattr(_img, "save"):
                    import os
                    from datetime import datetime
                    _shot_dir = os.path.join("logs", "screenshots")
                    os.makedirs(_shot_dir, exist_ok=True)
                    _ts = datetime.now().strftime("%Y%m%d-%H%M%S")
                    _stage = board.stage.replace("-", "_")
                    _shot_path = os.path.join(
                        _shot_dir, f"boss_{_stage}_{_ts}.png")
                    _img.save(_shot_path)
                    coin_actions._log("boss_shot", True,
                                      stage=board.stage, path=_shot_path)
            except Exception:
                pass
        _inv_kinds = coin_actions.inventory_kinds(frame)
        state.coin_inventory = [[n, k] for _, n, k in _inv_kinds]
        # 装备意图序：芯片（§213 专穿 999，先占空位）>
        # 阿哈件（§342）> 财富宝钻（§180）；无候选 defer+log
        # 不暂停，识别不确定/穿戴契约不符 pause 留现场。
        from custom.core.intents import (
            maybe_equip_silver_wolf_chip)
        _chip_frame = maybe_equip_silver_wolf_chip(
            game, frame, board, state, coin_actions._log,
            _inv_kinds)
        if _chip_frame is not None:
            return _chip_frame
        # §342 阿哈件只穿阿哈（未上场 defer 留包，永不拖普通角色）。
        from custom.core.intents import maybe_equip_aha
        _aha_frame = maybe_equip_aha(
            game, frame, board, state, coin_actions._log, _inv_kinds)
        if _aha_frame is not None:
            return _aha_frame
        from custom.core.intents import maybe_equip_wealth_gem
        _gem_frame = maybe_equip_wealth_gem(
            game, frame, board, state, SPECIAL, coin_actions._log,
            _inv_kinds)
        if _gem_frame is not None:
            return _gem_frame
        # 核心缺失诊断（火花未上场只 log，前期未拥有是常态）。
        _core = SPARK
        _core_field = any(s.unit and s.unit.name == _core
                          for s in board.field if s.unit)
        if not _core_field:
            _key = (board.stage, "core_missing")
            _seen = getattr(state, "_core_missing_seen", None)
            if _seen is None:
                _seen = state._core_missing_seen = set()
            if _key not in _seen:
                _seen.add(_key)
                _core_bench = any(s.unit and s.unit.name == _core
                                 for s in board.slots
                                 if s.zone == "bench" and s.unit)
                coin_actions._log("core_missing", True, stage=board.stage,
                                  core=_core,
                                  where=("bench_only" if _core_bench
                                         else "not_owned"),
                                  gold=board.gold, level=board.level)
        # 场上卖人守卫（规则 6，替代旧 pivot 守卫）：场上满编且备战席
        # 有终局十人等换时，按 星期日→那刻夏 卖一场上受害者（花火永不卖）
        # （只 A0-1）。每轮至多一人，卖出后记入 sold_transition，
        # 本轮即返；卖失败有界计数达 3 次 pause+清零后照常再卖。
        _victim = field_sell_victim(
            board, state, getattr(state, "rank_tier", None))
        if _victim is not None and _sell_deferred_pending_verify(
                game, board, _victim, "field_sell_victim"):
            return frame
        if _victim is not None:
            _vname = _victim.unit.name
            _fails = getattr(state, "_field_sell_fails", None)
            if _fails is None:
                _fails = state._field_sell_fails = {}
            _fkey = (board.stage, _vname)
            frame, _ok = coin_actions.sell_with_swap_cover(
                game, frame, board, _victim)
            _event("elation_field_sell", bool(_ok),
                       "elation_field_sell",
                       stage=board.stage, name=_vname, where="field",
                       rank_tier=getattr(state, "rank_tier", None),
                       rank_source=getattr(state, "rank_source", None))
            if _ok:
                sold = getattr(state, "sold_transition", None)
                if sold is None:
                    sold = state.sold_transition = set()
                sold.add(_vname)
                _fails.pop(_fkey, None)
            else:
                _bounded_failure(
                    _fails, _fkey, 3, "field_sell_exhausted",
                    game=game, stage=board.stage, name=_vname)
            return frame
        # §55b 检查点 3（与旧版同）：board.stage 变了且不是 None 时验环境。
        _stage_now = getattr(board, "stage", None)
        _last_stage = getattr(state, "last_stage_seen", None)
        if _stage_now is not None and _stage_now != _last_stage:
            state.last_stage_seen = _stage_now
            try:
                from custom.core import choice_machine as _cm55
                _env3 = _cm55.machine_env(game)
            except Exception:
                _env3 = None
            try:
                from custom import hooks as _hooks55
                _target3 = _hooks55.CURRENT_TARGET
            except Exception:
                _target3 = None
            try:
                _ok3 = coin_actions._env_ok(_env3, _target3)
            except Exception:
                _ok3 = None
            if _ok3 is None:
                coin_actions._log("env_unknown", False,
                                  checkpoint="stage", stage=_stage_now)
            elif _ok3 is False and _stage_now == "1-1":  # §312 除1-1外不弃
                coin_actions._log("env_wrong_after_stage", False,
                                  env=_env3, target=_target3,
                                  checkpoint="stage", stage=_stage_now)
                setattr(game, "_custom_abandon_opening", True)
                setattr(game, "_custom_abandon_confirmed", True)
                # §114：确知错局立即返帧（1-1 弃局重开）。
                return frame
        return frame
    except Exception as exc:
        try:
            coin_actions._log("cycle_step", False, error=repr(exc)[:200])
        except Exception:
            pass
        raise


# §80-2 卖人统一出口：保护集显式：终局十人/阿哈/
# 星期日（spark 或愿力保护期）/愿力临时件/无真珠时风堇。顺序：off_roster
# 可卖在先，其余 1 星无装备非保护，overflow 时追加 2 星。
def sell_candidates(board, state=None, reason="shop_space"):
    """§101 fail-closed：保护集算不出（任何异常）
    → inspect_pause + 空候选，永不拿空/残缺保护集卖人。
    lineup 为 None 无阵容上下文：空候选不卖（不暂停）。"""
    state = _resolve_state(state)
    if board.lineup is None:
        return ()
    if sell_gate(board, state, where="qianxing_elation.sell_candidates"):
        return ()  # §117 未知不卖统一
    fail = None
    try:
        protected = (set(final_roster()) | set(AHA_NAMES)
                     | set(SPECIAL))
        if not _is_final_stage(board):
            protected.add(CAT)  # §521 卖出保护到 3-7
        if _phantom():
            protected |= {n for n, bs in
                          getattr(state, "worn", {}).items()
                          if target_bond() in bs}
        if not _phantom() and (stage_phase(board) == "spark_seed"
                or phantom_wish_active(state)):
            protected.add("星期日")
        protected.update(_phantom_temp_names(state))
        if not _phantom() and "真珠" not in _owned(board):
            protected.add("风堇")
        if fail is None and not protected:
            fail = "protected_empty"
        first = None
        if fail is None:
            _excess_ids = {id(s) for s in excess_member_bench(board, state)}
            _excess_ids |= {id(s) for s in excess_core_bench(board, state)}
            first = [s for s in off_roster_bench(board, state)
                     if s.unit and (s.unit.name not in protected
                                    or id(s) in _excess_ids)  # §120 多余副本
                     and sellable_name(s.unit.name)
                     and s.unit.equipment is not None  # §112 带装备可卖，None unknown 不卖
                     and (s.unit.stars == 1 or id(s) in _excess_ids
                          or (reason == "overflow"
                              and s.unit.stars == 2))]
    except Exception as exc:
        fail = "error:" + repr(exc)[:160]
    if fail is not None:
        from custom.core.pause import inspect_pause

        inspect_pause("sell_candidates_protected_unknown",
                       strategy="qianxing_elation", fail_reason=fail,
                       stage=getattr(board, "stage", None))
        return ()
    seen = {id(s) for s in first}
    rest = [s for s in board.slots
            if s.zone == "bench" and not s.blocked and s.unit
            and id(s) not in seen and s.unit.name not in protected and sellable_name(s.unit.name)
            and s.unit.equipment is not None  # §112 同上
            and (s.unit.stars == 1
                 or (reason == "overflow" and s.unit.stars == 2))]
    rest.sort(key=lambda s: (stars_key(s.unit), s.index))
    return tuple(first + rest)


def should_make_shop_space(board, state=None):
    """§80-2：备战空位<2 且有 custom 卖候选且金>0 才腾位。
    删原生 three_star_level=9/位面/金门槛攻略参数。"""
    if board.gold is None:
        _none_pause(
            "board_gold", kind="unknown", stage=board.stage,
            source="qianxing_elation.should_make_shop_space")
        return False
    if not board.lineup or not board.front_count:
        return False
    if len(board.empty_bench) >= 2 or board.gold <= 0:
        return False
    return bool(sell_candidates(board, state, reason="shop_space"))
