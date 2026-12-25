"""§332 全局「要购买」注册表：game status 变化即重算。

用户 2026-12-19 定性：旧逻辑删——格子紧张不刷、只买带星
的（已持两张同名 1 星、商店第三张自动合成净腾格）；没有
两个同人物一星时，把所有还需要合成的人里面有一个一星的
列为可购买去购买。维护全局要购买，一触发 game status
变化就重算。

本模块纯函数：策略层给 specs（名单/目标当量/费用/窗口/
是否想要/既有顺序），本模块按棋盘副本计数定 tier：
- merge_ready（带星）：一星副本 >=2 且未到目标，买入自动
  合成净腾格，紧张/满席唯一可买的人；
- one_copy：恰一张一星且未到目标——无 merge_ready 时列为
  可购买优先（买第二张凑对）；
- progress：已有当量但无一星副本（如一张二星）；
- first_copy：未拥有首张。
§459 phantom specs 带 sort_group 分组：组序优先、组内
首张压副本（缺失成员首张优先于已持有者升星），tier
只在同组同类内排；无 sort_group 的旧 specs 口径不变。
§468 spec 可带 copy_sort_group：副本（非 first_copy）
改按该组排（目标首张与目标副本之间插入猫/兜底首张）。
注册表挂 state（全局一份），fingerprint 含 stage/gold/
level/全部槽位名星级/策略 extra，任一变化重算并显式
log want_to_buy_recomputed（删原生改显式 log 同令）；
签名不变复用，不刷 log。未知星级不猜：stars 读不到的
槽位计数跳过并在条目记 unknown_copies（决策层既有
unknown_gate 在入口已暂停，此处不放宽）。
"""

TIER_ORDER = {"merge_ready": 0, "one_copy": 1,
              "progress": 2, "first_copy": 3}


def _counts(board):
    counts = {}
    for slot in getattr(board, "slots", ()) or ():
        unit = getattr(slot, "unit", None)
        if not unit or getattr(slot, "blocked", False):
            continue
        name = getattr(unit, "name", None)
        if not name:
            continue
        c = counts.setdefault(name, {"one": 0, "two": 0, "eq": 0,
                                     "unknown": 0})
        stars = getattr(unit, "stars", None)
        if stars not in (1, 2, 3):
            c["unknown"] += 1
            continue
        if stars == 1:
            c["one"] += 1
        elif stars == 2:
            c["two"] += 1
        c["eq"] += 3 ** (stars - 1)
    return counts


def compute_want_to_buy(board, specs):
    """specs: 可迭代 dict(name,target_eq,cost,window,wanted,seq,
    save_exempt)。只收 wanted 且未到目标当量者，返 tuple[dict]
    按 (tier, seq) 排序。"""
    counts = _counts(board)
    entries = []
    for spec in specs:
        if not spec.get("wanted", True):
            continue
        name = spec["name"]
        c = counts.get(name, {"one": 0, "two": 0, "eq": 0,
                              "unknown": 0})
        target = spec["target_eq"]
        if c["eq"] >= target:
            continue
        if c["one"] >= 2:
            tier = "merge_ready"
        elif c["one"] == 1:
            tier = "one_copy"
        elif c["eq"] > 0:
            tier = "progress"
        else:
            tier = "first_copy"
        entries.append({
            "name": name, "tier": tier, "target_eq": target,
            "owned_eq": c["eq"], "one_star": c["one"],
            "two_star": c["two"], "unknown_copies": c["unknown"],
            "cost": spec.get("cost"), "window": spec.get("window"),
            "seq": spec.get("seq", 99),
            "save_exempt": bool(spec.get("save_exempt")),
            "sort_group": spec.get("sort_group"),
            "copy_sort_group": spec.get("copy_sort_group"),
            "no_refresh": bool(spec.get("no_refresh")),
        })
    any_merge = any(e["tier"] == "merge_ready" for e in entries)
    for e in entries:
        # 可购买标记：带星恒可买；无带星时一星持有者列可购买
        # 优先；其余正常可买（不紧张时），紧张时由调用方只认
        # merge_ready（不刷只买带星的）。
        e["buy_class"] = ("starred" if e["tier"] == "merge_ready"
                          else "one_copy_priority"
                          if e["tier"] == "one_copy" and not any_merge
                          else "normal")
    def _sort_key(e):
        if e.get("sort_group") is not None:
            group = e["sort_group"]
            if e["tier"] != "first_copy" and \
                    e.get("copy_sort_group") is not None:
                group = e["copy_sort_group"]
            return (0, group,
                    0 if e["tier"] == "first_copy" else 1,
                    TIER_ORDER[e["tier"]], e["seq"])
        return (1, TIER_ORDER[e["tier"]], 0, 0, e["seq"])
    entries.sort(key=_sort_key)
    return tuple(entries)


def board_fingerprint(board, extra=()):
    slots = []
    for slot in getattr(board, "slots", ()) or ():
        unit = getattr(slot, "unit", None)
        slots.append((getattr(slot, "zone", None),
                      getattr(slot, "index", None),
                      getattr(unit, "name", None) if unit else None,
                      getattr(unit, "stars", None) if unit else None,
                      bool(getattr(slot, "blocked", False))))
    empty = getattr(board, "empty_bench", None)
    return (getattr(board, "stage", None),
            getattr(board, "gold", None),
            getattr(board, "level", None),
            len(empty) if empty is not None else None,
            tuple(slots), tuple(extra))


def refresh_want_to_buy(state, board, specs, *, extra=(), log=None):
    """全局注册表：签名变化才重算+显式 log，返 entries。

    state.want_to_buy / state.want_to_buy_signature 为全局一份；
    game status（棋盘/金/等级/空位/策略 extra）任一变化触发。
    """
    signature = board_fingerprint(board, extra)
    if getattr(state, "want_to_buy_signature", None) == signature \
            and getattr(state, "want_to_buy", None) is not None:
        return state.want_to_buy
    entries = compute_want_to_buy(board, specs)
    state.want_to_buy = entries
    state.want_to_buy_signature = signature
    if log is not None:
        log("want_to_buy_recomputed", True,
            stage=getattr(board, "stage", None),
            gold=getattr(board, "gold", None),
            level=getattr(board, "level", None),
            starred=[e["name"] for e in entries
                     if e["tier"] == "merge_ready"],
            one_copy=[e["name"] for e in entries
                      if e["buy_class"] == "one_copy_priority"],
            want=[(e["name"], e["tier"], e["owned_eq"],
                   e["target_eq"]) for e in entries])
    return entries


def merge_ready_names(entries):
    return tuple(e["name"] for e in entries
                 if e["tier"] == "merge_ready")


def is_merge_purchase(entries, name, offer_stars=1):
    """带星购买判定（删原生 merge_purchase 的自定义替代）：
    商店一星且注册表该名 merge_ready。"""
    if offer_stars != 1:
        return False
    return any(e["name"] == name and e["tier"] == "merge_ready"
               for e in entries)
