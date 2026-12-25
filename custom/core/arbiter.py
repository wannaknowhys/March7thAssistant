"""§201 意图仲裁器骨架（实施 §199 阶段 1）。

病根（§199）：prepare 瀑布优先级只有位置、落穿即默认放行。
本模块把优先级变成显式偏序数据（§334 用户定性：
意图优先级是偏序，按偏序执行；不可比意图不发明
名次、不暂停，任一极大元先执行一手后整轮重算）：

- 装备组纯意图（wealth_gem/silver_wolf_chip/aha_equip）
  每轮全派生（§520 挤币意图组已删）。
- 下游整段（deploy/sell_outsider/disassemble/shop_space/
  shop/one_buy_level/black_market）以「整段包装成一个意图」接入：
  生产者按优先级序求值（shop producer 有登记 pending
  意图副作用，不许在高优先级意图在场时提前求值），
  选中一段只执行一段、执行完回轮顶整轮重算，段内
  no-op（拆装无事/腾位无增）记 attempted 签名后同样
  回轮顶，不落穿到下一段。
- 开战充要条件 = 意图集为空 ∧ GUARD 通过
  （battle_reachable）；任一意图成立 finish 不可达。
"""

# §334 偏序：BEFORE[a] = a 必须先于的意图集（只登记
# 有实证/用户令/因果依赖的关系，传递闭包由代码算）。
# 不在关系里的两两不可比：wealth_gem ~ silver_wolf_chip
# ~ deploy 等不排座次，执行任一极大元后整轮重算，
# 不可比不是未知、不暂停。KINDS 顺序只是登记序，
# 仅作极大元并列时的确定性选择，不是优先级。
KINDS = ("wealth_gem", "silver_wolf_chip", "aha_equip", "deploy",
         "sell_outsider", "disassemble", "shop_space",
         "shop", "one_buy_level", "black_market")
BEFORE = {
    # 先部署补位再卖多余人；部署先于进店买人
    "deploy": frozenset(("sell_outsider", "shop")),
    "sell_outsider": frozenset(("shop_space", "shop")),
    # 腾格先于吃格（§330 格子 tag）
    "shop_space": frozenset(("shop",)),
    "shop": frozenset(("one_buy_level", "black_market")),
    "one_buy_level": frozenset(("black_market",)),
}


def _closure():
    reach = {k: set(BEFORE.get(k, ())) for k in KINDS}
    changed = True
    while changed:
        changed = False
        for k in KINDS:
            grown = set(reach[k])
            for mid in list(reach[k]):
                grown |= reach[mid]
            if grown != reach[k]:
                reach[k] = grown
                changed = True
    return {k: frozenset(v) for k, v in reach.items()}


BEFORE_CLOSURE = _closure()


def precedes(a, b):
    """a 是否按偏序必须先于 b。不可比返 False（双向）。"""
    return b in BEFORE_CLOSURE.get(a, ())


def maximal_kinds(kinds):
    """意图 kind 集的极大元：没有另一个在场意图必须
    先于它。不可比者同为极大元。"""
    present = [k for k in KINDS if k in set(kinds)]
    return [k for k in present
            if not any(precedes(other, k)
                       for other in present if other != k)]

EQUIPMENT_KINDS = ("wealth_gem", "silver_wolf_chip", "aha_equip")
DOWNSTREAM_KINDS = ("deploy", "sell_outsider", "disassemble",
                    "shop_space", "shop", "one_buy_level", "black_market")


class ArbIntent:
    """普通数据意图：kind + detail（JSON 友好），不做 DSL。"""

    __slots__ = ("kind", "detail")

    def __init__(self, kind, detail=None):
        if kind not in KINDS:
            raise ValueError("unknown intent kind: %r" % (kind,))
        self.kind = kind
        self.detail = dict(detail or {})


    def __repr__(self):
        return "ArbIntent(%r, %r)" % (self.kind, self.detail)


def select_intent(intents):
    """仲裁（§334 偏序）：只从极大元里选一个执行；
    极大元多个（不可比）按登记序确定性取一，不是
    优先级更高，执行一手后整轮重算其余仍在。"""
    if not intents:
        return None
    maximal = maximal_kinds([i.kind for i in intents])
    for kind in maximal:
        for intent in intents:
            if intent.kind == kind:
                return intent
    return None


def battle_reachable(intents, guard_block):
    """开战充要条件：意图集为空 ∧ GUARD 无拦截。"""
    return not intents and guard_block is None



def _gem_detail(intent):
    return {"gem_n": intent.get("gem_n"),
            "candidates": list(intent.get("candidates") or ()),
            "candidate_tiers": list(
                intent.get("candidate_tiers") or ()),
            "target_tier": intent.get("target_tier"),
            "uncertain": intent.get("uncertain")}


def derive_equipment_intents(board, state, pending=None,
                             intents_mod=None):
    """装备组纯意图全派生（宝钻/芯片/阿哈件）。返 (intents, notes)。

    notes 记未产意图的原因（defer），供 GUARD/选择 log
    说明「为什么没意图」，不静默。pending 保留形参兼容
    调用方（deployment.pending_move），本组意图不消费。
    """
    if intents_mod is None:
        from custom.core import intents as intents_mod
    found = []
    notes = {}

    gem = intents_mod.wealth_gem_pending(board, state)
    if gem is not None:
        found.append(ArbIntent("wealth_gem", _gem_detail(gem)))

    chip_fn = getattr(intents_mod, "silver_wolf_chip_pending", None)
    chip = chip_fn(board, state) if chip_fn else None
    if chip is not None:
        found.append(ArbIntent("silver_wolf_chip", {
            k: chip.get(k) for k in
            ("chip", "chip_n", "chip_level", "worn_level",
             "candidates", "uncertain")}))
    else:
        chip_intent_fn = getattr(
            intents_mod, "silver_wolf_chip_intent", None)
        chip_intent = (chip_intent_fn(board, state)
                       if chip_intent_fn else None)
        if chip_intent is not None:
            notes["silver_wolf_chip_defer"] = {
                k: chip_intent.get(k) for k in
                ("chip", "chip_n", "chip_level", "worn_level",
                 "candidates", "defer_reason")}

    aha_fn = getattr(intents_mod, "aha_equip_pending", None)
    aha = aha_fn(board, state) if aha_fn else None
    if aha is not None:
        found.append(ArbIntent("aha_equip", {
            k: aha.get(k) for k in
            ("item", "item_kind", "item_n", "uncertain")}))
    else:
        aha_intent_fn = getattr(intents_mod, "aha_equip_intent", None)
        aha_intent = (aha_intent_fn(board, state)
                      if aha_intent_fn else None)
        if aha_intent is not None:
            notes["aha_equip_defer"] = {
                k: aha_intent.get(k) for k in
                ("item", "item_kind", "item_n", "defer_reason")}

    # 登记序仅为 log 稳定性，不是优先级（§334）。
    found.sort(key=lambda i: KINDS.index(i.kind))
    return found, notes


def board_signature(board, inventory=None):
    """整段包装意图 attempted 签名：棋盘/资源/背包任一变
    化即新签名，no-op 段可重试；同签名 no-op 不重复进段
    （防仲裁活锁），改由下一优先级意图处理。"""
    slots = []
    for slot in getattr(board, "slots", ()) or ():
        unit = getattr(slot, "unit", None)
        slots.append((
            getattr(slot, "zone", None),
            getattr(slot, "index", None),
            getattr(unit, "name", None) if unit else None,
            getattr(unit, "stars", None) if unit else None,
            getattr(unit, "equipment", None) if unit else None,
        ))
    inv = tuple(sorted(
        (str(n), str(k)) for n, k in (inventory or ())))
    return (getattr(board, "stage", None),
            getattr(board, "gold", None),
            getattr(board, "level", None),
            getattr(board, "capacity", None),
            tuple(slots), inv)


def was_attempted(game, kind, signature):
    attempted = getattr(game, "_arbiter_attempted", None) or {}
    return attempted.get(kind) == signature


def mark_attempted(game, kind, signature):
    attempted = getattr(game, "_arbiter_attempted", None)
    if attempted is None:
        attempted = game._arbiter_attempted = {}
    attempted[kind] = signature
