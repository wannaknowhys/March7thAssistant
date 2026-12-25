"""§330 格子工具 tag 注册表 + 纯规划器（AST 式执行机器第一块）。

用户 2026-12-19 定性：收球/买人吃格子，开箱腾格子；满了
自然留球开战；卖不需要的人规格已有——保留要买的与买到
够星的，其余可卖（off_roster_bench/sell_candidates 编码）。
工具带 tag：腾格子工具（卖不需要的人/开武备箱/部署上场/
买经验升级人口）与吃格子工具（收角色球/买人/刷商店——
刷新目的是买人，同吃格门）。策略=没格子先尝试腾格子工具，
腾不出吃格延后（球留球开战、买人拦、刷新不刷），不暂停、
不进原生瀑布（原生 _free_reward_slot 开箱→部署→买经验→
disposable 卖人→BenchBlocked 整段外围本节从 prepare 删除
调用；原子感知/执行 sell_card/横扫/开箱保留）。

本模块纯函数不碰输入：调用方感知 empty_bench 与各腾格工具
是否可用（候选非空/箱在场/可部署/一买升级），规划器只排
顺序与延后判定，执行仍走各原子契约、执行后回轮顶重算。
empty_bench 未读（None）= unknown，不猜满/不满，返 unknown
交调用方既有门（感知先行，铁律 2）。
"""

SLOT_FREE = "腾格子"
SLOT_EAT = "吃格子"
SLOT_NEUTRAL = "不占备战格"

# 工具注册表：name -> (tags, 腾格优先级, 说明)。
# 腾格优先级小者先：开箱无损先开（装备进背包+腾格），
# 再卖不需要的人（规格=保留要买的/够星的），再部署上场，
# 最后买经验升级（§341 买经验是傻逼设计，只满席+差一点
# 才买一下腾格；一买升级优先于此序的
# 满席暂停前试买不在本表重排）。
TOOLS = {
    "open_armament_box": ((SLOT_FREE,), 10,
                          "开武备箱/聘用书：占备战格的开启物开掉腾格，装备进背包"),
    "buy_merge_person": ((SLOT_FREE,), 15,
                        "商店买带星标人物自动合成：净腾格特殊处理，"
                        "满席不拦、不是吃格买人（§331 用户定）"),
    "sell_unneeded": ((SLOT_FREE,), 20,
                      "卖不需要的人：保留要买的与买到够星的，其余可卖"),
    "deploy_to_field": ((SLOT_FREE,), 30,
                        "备战部署上场腾备战格"),
    "buy_exp_level_up": ((SLOT_FREE,), 40,
                         "买经验升级人口+1 腾位（§341 唯一路径：满席+差一点）"),
    "collect_character_orb": ((SLOT_EAT,), None,
                              "收角色球占备战格，满席延后留球开战"),
    "buy_person": ((SLOT_EAT,), None,
                   "买人占备战格；merge_pair 自动合成净腾格豁免（§320）"),
    "refresh_shop": ((SLOT_EAT,), None,
                     "刷商店目的是买人，同吃格门（§325 空位<2金<60不刷）"),
    "collect_equipment_orb": ((SLOT_NEUTRAL,), None,
                              "装备/金币球进背包，满席照收"),
}


def tool_tags(name):
    return TOOLS[name][0]


def free_tools_ordered(available):
    """可用腾格工具按优先级排序（未知工具名直接报错不猜）。"""
    names = [n for n in available if SLOT_FREE in TOOLS[n][0]]
    return tuple(sorted(names, key=lambda n: TOOLS[n][1]))


def plan_slot(*, empty_bench, eat_tool, free_available=(),
              merge_pair=False, exempt=False, want_empty=1):
    """吃格工具执行前规划。返 dict(action, tool, reason)。

    action: run_eat（有格/豁免直接吃）/ run_free（先腾，
    tool=腾格工具名）/ defer_eat（腾不出延后，球=留球开战）
    / unknown（empty_bench 未读不猜）。
    exempt：调用方已拍板豁免（免费刷新/终局 3-7，§326）。
    want_empty：吃格后想留的空位数（收球/买人 1，商店腾位
    段 2——刷新预吃格还要留 1 格给在场奖励，§325）。
    """
    if eat_tool not in TOOLS or SLOT_EAT not in TOOLS[eat_tool][0]:
        raise ValueError("not an eat-slot tool: %r" % (eat_tool,))
    if merge_pair:
        # §331 特殊处理：买带星标=腾格子工具本身，不是吃格
        # 豁免。两张同名 1 星+商店第三张合成 2 星占 1 格，
        # 净空位 +1；满席照买，克制刷店不拦已在店的合并件。
        return {"action": "run_eat", "tool": "buy_merge_person",
                "tags": [SLOT_FREE], "net_empty_delta": 1,
                "reason": "merge_pair_net_free"}
    if exempt:
        return {"action": "run_eat", "tool": eat_tool,
                "reason": "exempt"}
    if empty_bench is None:
        return {"action": "unknown", "tool": eat_tool,
                "reason": "empty_bench_unknown"}
    if empty_bench >= want_empty:
        return {"action": "run_eat", "tool": eat_tool,
                "reason": "has_empty_bench"}
    free = free_tools_ordered(free_available)
    if free:
        return {"action": "run_free", "tool": free[0],
                "reason": "bench_full_free_first",
                "eat_tool": eat_tool}
    return {"action": "defer_eat", "tool": eat_tool,
            "reason": "bench_full_no_free_tool",
            "disposition": ("leave_orb_battle"
                            if eat_tool == "collect_character_orb"
                            else "defer_until_space")}


def refresh_blocked_by_slot(*, empty_bench, gold=None, price=None,
                            final_stage=False):
    """§332 紧张不刷只买带星：空位<2 一律不刷（§325 金<60
    与 §326 免费/终局豁免旧逻辑删）；empty 未读不猜不拦。
    gold/price/final_stage 保留参数兼容旧调用，不再参与判定。"""
    return slot_tight(empty_bench)


# §331 用户拍板：腾格子有机会就跑。格子紧张=空位<2；
# 非主动购买带来的新东西（收球/聘用书开出/茶歇遭遇奖励/
# 溢出小卡等被动入账）触发腾格；紧张时克制刷店（刷新门
# 上）；满席开球放弃、一律留球开战。触发只是时机，腾谁
# 仍走注册表序与既有规格（保留要买的/够星的）。
PASSIVE_TRIGGERS = ("passive_new_item", "reward_deferred",
                    "bench_openable_opened", "overflow_card",
                    "prepare_round_top", "opportunistic_tight")


def slot_tight(empty_bench):
    """格子紧张：空位确知且 <2。未读=None 不猜。"""
    return empty_bench is not None and empty_bench < 2


def plan_opportunistic_free(*, empty_bench, free_available=(),
                            trigger="opportunistic_tight"):
    """有机会就腾：紧张且有腾格工具即 run_free（注册表序）；
    不紧张 idle；紧张无工具 defer（球留球/克制刷店）；
    空位未读 unknown 不猜。"""
    if trigger not in PASSIVE_TRIGGERS:
        raise ValueError("unknown slot-free trigger: %r" % (trigger,))
    if empty_bench is None:
        return {"action": "unknown", "trigger": trigger,
                "reason": "empty_bench_unknown"}
    if not slot_tight(empty_bench):
        return {"action": "idle", "trigger": trigger,
                "reason": "bench_not_tight"}
    free = free_tools_ordered(free_available)
    if free:
        return {"action": "run_free", "tool": free[0],
                "trigger": trigger,
                "reason": "tight_opportunistic_free"}
    return {"action": "defer", "trigger": trigger,
            "reason": "tight_no_free_tool",
            "disposition": "leave_orb_battle_restrain_refresh"}
