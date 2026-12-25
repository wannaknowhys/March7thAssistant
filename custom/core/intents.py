"""装备意图集（§129 意图重算制；§520 挤币意图组已删）。

保留三组通用装备意图：财富宝钻（§180）、银狼特殊件
（§213 芯片/拷贝仪/墨镜/病毒/防火墙）、阿哈件（§342）。
每轮从 board+state+inventory 纯派生，仲裁器
（core/arbiter.derive_equipment_intents）全派生后按偏序
选一执行、整轮重算；意图不跨暂停续旧。
"""

AHA_NAMES = frozenset(("星神★阿哈", "星神☆阿哈"))
PARTNER_NAMES = frozenset(("杨叔", "佩佩", "姵姵", "叽米"))


WEALTH_GEM = "财富宝钻"
# §184 千星成员集（与 strategies/qianxing_elation.MEMBERS 同集；
# intents 不 import 策略层防环，改成员须两处同改）。
QIANXING_MEMBERS = ("翡翠", "砂金·戏浪", "爻光",
                    "知更鸟·晴歌", "托帕&账账", "真珠")
# §184 宝钻永不碰集（伙伴 §116 + 阿哈）：调用方 SPECIAL 与此
# 取并集，prepare/shop 重算不传 special 时口径也不漂移。
# §191 白厄/丹恒·饮月移出 SPECIAL，宝钻候选同普通场上人。
GEM_EXCLUDED = frozenset(("杨叔", "佩佩", "姵姵", "叽米",
                          "星神★阿哈", "星神☆阿哈"))


def wealth_gem_intent(board, state, special=()):
    """背包有财富宝钻 → 自动找人装备意图（§180，用户令）。

    现状根因：财富宝钻在图鉴 misc 类，inventory_kinds 归
    kind="other"，普通装备意图不认领。本意图纯派生：
    inventory（state.coin_inventory，cycle 每轮现读）有
    name 精确「财富宝钻」即成立；kind 不是 other 属分类
    冲突（图鉴/识别口径对不上），标 uncertain 交调用方
    pause，不猜。效果不猜：只执行用户令「找个人装备上」。

    选人（§184 用户令 2026-12-16 00:07：给场上最稳定的
    成员，千星里面谁空着给谁，都没有就其它任何场上的人；
    §521 赛飞儿宝钻候选末位，装备不优先给她）：
    - 只选场上（front/back）：备战装备读数不可信（§137
      误读 3），且备战副本可能被卖，宝钻跟人走不跟副本走。
    - special 全集永不碰（奇遇伙伴杨叔/佩佩/姵姵/叽米
      §116，阿哈同豁免；§191 白厄/丹恒·饮月已移出）。
    - equipment=None 未知不作候选（unknown_gate 先停）；
      满 3 格（无空位）不选，「空着」=装备<3 有空位。
    - 候选（§270 用户令 2026-12-18 修正 §269：不双穿）：
      只认确知无钻者。已穿 ≥1 者永不候选；账本
      unknown_items>0 且无确知宝钻者状态未知、也非确知
      无钻，不候选，防未知件实为宝钻时误双穿。无确知
      无钻候选时宝钻留背包，意图每轮重算，等阵容变更
      后重新判断是否有新人物可穿。确知无钻者之间千星
      成员优先于非成员，档内星级降序、equipment 升序、
      front 先于 back、index 升序。已穿计数取专用记账
      state.wealth_gem_wearers 与 equip_ledger 同名条目
      items 中宝钻数之 max（旧局双穿靠账本播种）。
    无候选返 candidates=[]（调用方 defer+log 不 pause：
    全员满格/无确知无钻目标时状态一致，部署换人后下轮
    重算，暂停只会把刷局停死在非不一致状态上）。
    """
    inventory = getattr(state, "coin_inventory", None)
    if inventory is None:
        return None
    gems = [(n, k) for n, k in inventory if n == WEALTH_GEM]
    if not gems:
        return None
    uncertain = None
    bad_kinds = sorted({k for _n, k in gems if k != "other"})
    if bad_kinds:
        uncertain = "gem_kind_conflict:" + ",".join(
            str(k) for k in bad_kinds)
    special = set(special or ()) | GEM_EXCLUDED
    cands = []
    for slot in getattr(board, "slots", ()) or ():
        unit = getattr(slot, "unit", None)
        if not unit or slot.zone not in ("front", "back"):
            continue
        if unit.name in special:
            continue
        eq = getattr(unit, "equipment", None)
        if eq is None or eq >= 3:
            continue
        cands.append(slot)
    wearers = getattr(state, "wealth_gem_wearers", None) or {}
    ledger = getattr(state, "equip_ledger", None) or {}
    def gem_status(slot):
        name = slot.unit.name
        dedicated = wearers.get(name) or 0
        ledger_n = 0
        unknown = False
        for key, entry in ledger.items():
            if not isinstance(entry, dict):
                continue
            if entry.get("name") != name:
                continue
            ledger_n += sum(1 for n in (entry.get("items") or [])
                            if n == WEALTH_GEM)
            if key == slot.zone + str(slot.index) and int(
                    entry.get("unknown_items") or 0) > 0:
                unknown = True
        count = max(int(dedicated), ledger_n)
        if count >= 1:
            return count, "worn"
        return 0, ("unknown" if unknown else "none")
    status = {id(s): gem_status(s) for s in cands}
    excluded = [s for s in cands if status[id(s)][1] != "none"]
    cands = [s for s in cands if status[id(s)][1] == "none"]
    # §521 装备不优先给猫：宝钻候选成员0/普通场上1/赛飞儿2末位
    cands.sort(key=lambda s: (
        0 if s.unit.name in QIANXING_MEMBERS
        else 2 if s.unit.name == "赛飞儿" else 1,
        -(getattr(s.unit, "stars", None) or 0),
        s.unit.equipment,
        0 if s.zone == "front" else 1,
        getattr(s, "index", 0)))
    return {"kind": "wealth_gem", "gem_n": len(gems),
            "uncertain": uncertain,
            "candidates": [s.unit.name for s in cands],
            "candidate_tiers": [
                "member" if s.unit.name in QIANXING_MEMBERS
                else "other" for s in cands],
            "candidate_gem_counts": [
                status[id(s)][0] for s in cands],
            "candidate_gem_status": [
                status[id(s)][1] for s in cands],
            "excluded_gem_candidates": [
                s.unit.name for s in excluded],
            "excluded_gem_counts": [
                status[id(s)][0] for s in excluded],
            "excluded_gem_status": [
                status[id(s)][1] for s in excluded],
            "target_slot": cands[0] if cands else None,
            "target_tier": (
                ("member" if cands[0].unit.name in QIANXING_MEMBERS
                 else "other") if cands else None),
            "target_gem_count": (
                status[id(cands[0])][0] if cands else None),
            "target_gem_status": (
                status[id(cands[0])][1] if cands else None)}


def wealth_gem_pending(board, state, special=()):
    """宝钻意图是否应抢占 prepare/shop 瀑布（§184）。

    live 病根（2026-12-16 00:13）：cycle 顶背包读数里宝钻
    是 unknown（模板匹配未过、坐标缓存被背包补位清掉），
    意图不成立；点读识别出宝钻后同轮 prepare 直接
    进商店刷新瀑布，宝钻被拖到商店轮次结束、期间还撞
    翡翠买到暂停。意图每轮重算的口径须覆盖识别后边界：
    prepare hooks 后重算与 shop 刷新 press 前重算都查本
    函数，成立即让路回 cycle 顶执行穿戴。
    成立条件：宝钻意图在 + 有合法候选（无候选不抢占，
    部署换人后重算）。uncertain 也抢占——回 cycle 顶
    走 wealth_gem_uncertain pause 留现场，不在商店里拖。"""
    intent = wealth_gem_intent(board, state, special)
    if intent is None:
        return None
    if not intent["uncertain"] and intent["target_slot"] is None:
        return None
    return intent


def wealth_gem_postcondition(before, after, ok):
    """§261 宝钻穿戴证据：拖拽 ok + 背包宝钻恰 -1 + 目标
    装备读数增加且不超 3。读数增量不恒 1（13:42 托帕
    0→2、详情只穿一颗、背包 7→6），不按 +1 硬判。"""
    eq_after = (after or {}).get("target_eq")
    return bool(ok
                and (after or {}).get("gem_n")
                == before["gem_n"] - 1
                and eq_after is not None
                and before["target_eq"] < eq_after <= 3)


def maybe_equip_wealth_gem(game, frame, board, state, special, log,
                           inv_kinds):
    """cycle_step 入口财富宝钻检查（§180）：有宝钻本轮只做
    穿宝钻一件原子动作并返 frame；无宝钻/让路/defer 返
    None 调用方照常走。

    选人 §184：场上千星成员空位最稳定者先，
    无成员空位才给其它场上人（见 wealth_gem_intent）。
    意图每轮重算，不续旧意图。

    执行走 §179 Intent 契约：status 前置=背包宝钻≥1+目标
    合法（场上/非伙伴/装备<3，成员档优先）；act 只拖拽
    （equip_item_to kind="gem"，其内 fresh 帧按点复读名字
    精确「财富宝钻」才放行，drag 子意图显式 nested）；
    sense 用 act 返回帧重读背包宝钻数+目标装备数；
    postcondition=宝钻-1 且目标装备数增加（§261 实测一颗
    宝钻装备条读数 0→2，详情只穿一颗，计数感知对宝钻图标
    不恒 +1；证据式判定同 §237，不把读数增量当件数）且
    拖拽回执 ok，
    不符 run_intent log intent_contract_fail+pause+抛
    （装备塞失败必须暂停，用户 2026-12-15 21:57 定）。
    识别不确定（kind 冲突/点位对不上）pause 留现场；
    无候选 defer+log（同 stage 同因去重）不 pause。
    """
    intent = wealth_gem_intent(board, state, special)
    if intent is None:
        state._wealth_gem_defer_key = None
        return None

    def _defer(reason):
        key = (board.stage, reason, intent["gem_n"],
               tuple(intent.get("excluded_gem_candidates") or ()),
               tuple(intent.get("excluded_gem_status") or ()))
        if getattr(state, "_wealth_gem_defer_key", None) != key:
            state._wealth_gem_defer_key = key
            log("wealth_gem_defer", True, stage=board.stage,
                reason=reason, gem_n=intent["gem_n"],
                candidates=intent["candidates"],
                candidate_tiers=intent.get("candidate_tiers"),
                candidate_gem_counts=intent.get(
                    "candidate_gem_counts"),
                candidate_gem_status=intent.get(
                    "candidate_gem_status"),
                excluded_gem_candidates=intent.get(
                    "excluded_gem_candidates"),
                excluded_gem_counts=intent.get(
                    "excluded_gem_counts"),
                excluded_gem_status=intent.get(
                    "excluded_gem_status"),)
        return None

    if intent["uncertain"]:
        from custom.core.pause import inspect_pause
        inspect_pause("wealth_gem_uncertain", game=game,
                       stage=board.stage, gem_n=intent["gem_n"],
                       uncertain=intent["uncertain"],
                       candidates=intent["candidates"])
        return frame
    slot = intent["target_slot"]
    if slot is None:
        return _defer(
            "no_ungemmed_candidate_wait_lineup_change"
            if intent.get("excluded_gem_candidates")
            else "no_candidate")
    points = [p for p, n, k in (inv_kinds or [])
              if n == WEALTH_GEM and k == "other"]
    if len(points) != intent["gem_n"]:
        from custom.core.pause import inspect_pause
        inspect_pause("wealth_gem_uncertain", game=game,
                       stage=board.stage, gem_n=intent["gem_n"],
                       uncertain="gem_point_mismatch",
                       points_n=len(points))
        return frame
    point = points[0]
    target_eq = slot.unit.equipment
    status = {"gem_n": intent["gem_n"], "target": slot.unit.name,
              "target_eq": target_eq, "stage": board.stage}
    result = {}

    def precondition(st):
        return (st.get("gem_n", 0) >= 1
                and intent.get("target_gem_status") == "none"
                and st.get("target") == slot.unit.name
                and st.get("target_eq") is not None
                and st["target_eq"] < 3)

    def act():
        from custom.core import coin_actions
        from custom.core.actions import nested_drag_scope
        with nested_drag_scope():
            out, ok = coin_actions.equip_item_to(
                game, frame, point, slot, kind="gem")
        result["frame"] = out
        result["ok"] = bool(ok)
        return out

    def sense():
        from custom.core import coin_actions
        after_frame = result.get("frame")
        if after_frame is None:
            return None, {"gem_n": None, "target": slot.unit.name,
                          "target_eq": None, "stage": board.stage}
        gems_after = sum(
            1 for _p, n, _k in coin_actions.inventory_kinds(after_frame)
            if n == WEALTH_GEM)
        eq_after = coin_actions.equipment_reading(
            after_frame.card_equipment(slot), slot)
        return after_frame, {"gem_n": gems_after,
                             "target": slot.unit.name,
                             "target_eq": eq_after,
                             "stage": board.stage}

    def postcondition(before, after):
        return wealth_gem_postcondition(
            before, after, result.get("ok") is True)

    from custom.core.contracts import Intent, run_intent
    gem_intent = Intent(
        "wealth_gem", "equip:" + slot.unit.name,
        precondition=precondition, act=act, sense=sense,
        postcondition=postcondition,
        detail={"stage": board.stage, "gem_n": intent["gem_n"],
                "target": slot.unit.name,
                "target_tier": intent.get("target_tier"),
                "target_gem_count": intent.get("target_gem_count"),
                "target_gem_status": intent.get(
                    "target_gem_status"),
                "slot": slot.zone + str(slot.index),
                "target_eq_before": target_eq,
                "point": list(point)})
    out_frame, after, _receipt = run_intent(
        gem_intent, status, game=game)
    state._wealth_gem_defer_key = None
    _wearers = getattr(state, "wealth_gem_wearers", None)
    if not isinstance(_wearers, dict):
        _wearers = {}
        state.wealth_gem_wearers = _wearers
    _wearers[slot.unit.name] = max(
        int(_wearers.get(slot.unit.name) or 0),
        int(intent.get("target_gem_count") or 0)) + 1
    log("wealth_gem_equip", True, stage=board.stage,
        target=slot.unit.name,
        target_tier=intent.get("target_tier"),
        target_gem_count_before=intent.get("target_gem_count"),
        target_gem_status=intent.get("target_gem_status"),
        target_gem_count_after=_wearers[slot.unit.name],
        slot=slot.zone + str(slot.index),
        gem_before=intent["gem_n"], gem_after=after["gem_n"],
        target_eq_before=target_eq, target_eq_after=after["target_eq"])
    return out_frame


# §213 破解芯片专穿银狼LV.999（2026-12-16 用户令）；
# §217 状态链治本：芯片占卡左上角特殊图标位、不占普通
# 装备条，旧意图以装备<3 为门/后置装备+1 全错（20:31
# 实际穿上仍 intent_contract_fail）。现口径 core/chip 单点：
# 背包芯片等级 > 已佩戴等级才穿，普通装备满不满无关；
# 后置=背包芯片-1 且图标确知佩戴且等级记账为目标等级。
try:
    from custom.core.chip import (
        DATA_COPIERS, FIREWALLS, HACK_CHIPS, SILVER_WOLF,
        SUNGLASSES, VIRUSES, chip_level, copier_level,
        firewall_level, sunglasses_level, virus_level)
except ImportError:  # 离线 stub 无 custom 包时同名复述
    SILVER_WOLF = "银狼LV.999"
    HACK_CHIPS = ("破解芯片LV.1", "破解芯片LV.2", "破解芯片LV.3")
    DATA_COPIERS = ("数据拷贝仪LV.1", "数据拷贝仪LV.2",
                    "数据拷贝仪LV.3")
    SUNGLASSES = ("炫酷墨镜LV.1", "炫酷墨镜LV.2",
                  "炫酷墨镜LV.3")
    VIRUSES = ("扑满病毒", "扑满病毒+")
    FIREWALLS = ("病毒防火墙", "病毒防火墙LV.1",
                 "病毒防火墙LV.2", "病毒防火墙LV.3")

    def chip_level(name):
        return {n: i + 1 for i, n in enumerate(HACK_CHIPS)}.get(name)

    def copier_level(name):
        return {n: i + 1
                for i, n in enumerate(DATA_COPIERS)}.get(name)

    def sunglasses_level(name):
        return {n: i + 1
                for i, n in enumerate(SUNGLASSES)}.get(name)

    def virus_level(name):
        return {n: i + 1
                for i, n in enumerate(VIRUSES)}.get(name)

    def firewall_level(name):
        return {"病毒防火墙": 1, "病毒防火墙LV.1": 1,
                "病毒防火墙LV.2": 2,
                "病毒防火墙LV.3": 3}.get(name)


def silver_wolf_chip_intent(board, state):
    """背包有破解芯片 → 给场上 999 穿的纯意图。

    只选场上（front/back）999，且背包芯片等级严格高于
    已佩戴等级（state.silver_wolf_chip_level，感知对账后
    0=未佩戴/1-3=已佩戴/None=unknown）：
    - 已佩戴 >= 背包等级：defer chip_not_upgrade（不降级
      不重复穿，芯片留背包）；
    - 等级 unknown 且背包 LV.3：可穿（最高级必为升级）；
    - 等级 unknown 且背包 LV.1/2：uncertain 交 pause 留
      样本定级，不猜已佩戴等级；
    - 999 备战/未拥有：defer。kind 不是 other 属分类
      冲突，标 uncertain 交 pause。普通装备数不参与判定。
    多枚芯片取最高等级一枚先穿。
    """
    inventory = getattr(state, "coin_inventory", None)
    if inventory is None:
        return None
    # §227/§228 特殊件佩戴序：芯片 > 墨镜 > 拷贝仪；
    # §244 病毒居首——病毒只经控制台用户选择进背包，
    # 进包即本次选择须佩戴生效（替换现穿芯片）。这只是
    # 背包多件时的穿戴序，不改控制台 preferred（仍芯片；
    # 芯片 vs 病毒 undecided 对未来仍暂停）。防往返振荡：
    # 病毒已佩戴时回包旧芯片 defer（仅 LV.3 芯片对
    # rank1 病毒放行，未来控制台升级选择）；芯片 LV.3
    # 已佩戴时 rank1 病毒 defer（回包旧件），病毒+ 放行。
    groups = []
    for _kind, _names, _level_fn in (
            ("firewall", FIREWALLS, firewall_level),
            ("virus", VIRUSES, virus_level),
            ("chip", HACK_CHIPS, chip_level),
            ("sunglasses", SUNGLASSES, sunglasses_level),
            ("copier", DATA_COPIERS, copier_level)):
        _items = [(n, k) for n, k in inventory if n in _names]
        _items.sort(key=lambda nk: _level_fn(nk[0]),
                    reverse=True)
        groups.append((_kind, _items, _level_fn))
    if not any(_items for _k, _items, _f in groups):
        # §313 背包未知件可能是未识别的特殊件：不许当
        # 不存在容忍。uncertain 交 maybe_equip 先点读认名，
        # 认不出暂停；纯意图层不猜身份。
        _unknown = [(n, k) for n, k in inventory
                    if n is None or k == "unknown"]
        if _unknown:
            return {"kind": "silver_wolf_chip",
                    "chip": None, "chip_level": None,
                    "worn_level": None,
                    "chip_n": len(_unknown),
                    "item_kind": "unknown",
                    "uncertain": "bag_unknown_may_be_special",
                    "candidates": [], "target_slot": None,
                    "defer_reason": "bag_unknown_may_be_special"}
        return None
    item_kind, _chosen, _level_fn = next(
        g for g in groups if g[1])
    chip_name = _chosen[0][0]
    bag_level = _level_fn(chip_name)
    if item_kind == "firewall":
        # §313 outcome 未学：暂停拿证据，不猜佩戴序/效果。
        return {"kind": "silver_wolf_chip", "chip": chip_name,
                "chip_level": bag_level, "worn_level": None,
                "chip_n": len(_chosen), "item_kind": item_kind,
                "uncertain": "unhandled_special_firewall",
                "candidates": [], "target_slot": None,
                "defer_reason": "unhandled_special_firewall"}
    worn_level = getattr(
        state, f"silver_wolf_{item_kind}_level", None)
    # §312 模板串级旧账未验不作事实：当前佩戴件等级
    # unknown，背包件经详情OCR定级后可替换/升级。
    if worn_level and getattr(
            state, "silver_wolf_special_kind", None) == item_kind \
            and not getattr(
                state, "silver_wolf_special_level_verified", False):
        worn_level = None
    item_n = len(_chosen)
    uncertain = None
    bad = sorted({k for _kind, _items, _f in groups
                  for _n, k in _items if k != "other"})
    if bad:
        uncertain = "chip_kind_conflict:" + ",".join(
            str(k) for k in bad)
    target = None
    defer = "silver_wolf_absent"
    for slot in getattr(board, "slots", ()) or ():
        unit = getattr(slot, "unit", None)
        if not unit or unit.name != SILVER_WOLF:
            continue
        if slot.zone not in ("front", "back"):
            defer = "silver_wolf_bench"
            continue
        _cur_kind = getattr(
            state, "silver_wolf_special_kind", None)
        if item_kind == "virus" and _cur_kind == "chip" and (
                getattr(state, "silver_wolf_chip_level", None)
                or 0) >= 3 and bag_level < 2:
            defer = "chip_worn_preferred"
        elif item_kind == "chip" and _cur_kind == "virus" and not (
                bag_level >= 3 and (
                    getattr(state, "silver_wolf_virus_level",
                            None) or 0) < 2):
            defer = "virus_worn_preferred"
        elif item_kind in ("copier", "sunglasses") and (
                _cur_kind == "virus" or (
                    getattr(state, "silver_wolf_chip_level",
                            None) or 0) > 0):
            defer = "chip_worn_preferred"
        elif item_kind == "copier" and (
                getattr(state,
                        "silver_wolf_sunglasses_level", None)
                or 0) > 0:
            defer = "special_worn_preferred"
        elif worn_level is not None and bag_level <= worn_level:
            defer = "chip_not_upgrade"
        elif item_kind == "chip" and worn_level is None \
                and bag_level < 3:
            uncertain = uncertain or "chip_worn_level_unknown"
            defer = "chip_worn_level_unknown"
            target = slot
        else:
            target = slot
            defer = None
        break
    return {"kind": "silver_wolf_chip", "chip": chip_name,
            "chip_level": bag_level,
            "worn_level": worn_level,
            "chip_n": item_n, "item_kind": item_kind,
            "uncertain": uncertain,
            "candidates": [SILVER_WOLF] if target else [],
            "target_slot": target, "defer_reason": defer}


def _chip_latch_key(intent):
    """§541 低监督闩锁 key：件名+uncertain+已佩戴等级，
    感知状态变（定级/换件）即新 key 重新评估。"""
    return (intent.get("chip"), intent.get("uncertain"),
            intent.get("worn_level"))


def silver_wolf_chip_pending(board, state):
    """芯片意图是否抢占下游（仲裁/prepare 重算口径）：
    有合法目标或 uncertain 才成立；defer 不抢占。"""
    intent = silver_wolf_chip_intent(board, state)
    if intent is None:
        return None
    if intent["uncertain"]:
        # §541 低监督已闩锁的 uncertain 不再抢占仲裁，
        # 落其他意图/开战；主线 enabled() False 零变更。
        from custom.core import low_supervision as _ls541
        if _ls541.chip_uncertain_skipped(_chip_latch_key(intent)):
            return None
    if not intent["uncertain"] and intent["target_slot"] is None:
        return None
    if intent["uncertain"]:
        # §313 uncertain 无 target 也抢占（防火墙/背包未知），
        # 否则仲裁 notes 记完照常开战=静默容忍。
        return intent
    if intent["target_slot"] is None:
        return None
    return intent


# §346: AHA_NAMES 只许文件头 frozenset 一处定义；§342 曾在此重定义为 tuple 影子覆盖，


def aha_equip_intent(board, state):
    """§342 阿哈穿装备纯意图：背包阿哈件只穿场上阿哈。阿哈未
    上场/备战/装备满 = defer（留包，不拖普通角色、不暂停）；
    unknown_aha = uncertain。多件先 advanced 后 simple。"""
    inventory = getattr(state, "coin_inventory", None)
    if inventory is None:
        return None
    items = [(n, k) for n, k in inventory
             if k in ("aha_simple", "aha_advanced")]
    unknown = [(n, k) for n, k in inventory if k == "unknown_aha"]
    if not items and not unknown:
        return None
    items.sort(key=lambda nk: nk[1] != "aha_advanced")
    target = None
    defer = "aha_absent"
    for slot in getattr(board, "slots", ()) or ():
        unit = getattr(slot, "unit", None)
        if not unit or unit.name not in AHA_NAMES:
            continue
        if slot.zone not in ("front", "back"):
            defer = "aha_bench"
            continue
        eq = getattr(unit, "equipment", None)
        if eq is not None and eq >= 3:
            defer = "aha_equipment_full"
            continue
        target = slot
        defer = None
        break
    return {"kind": "aha_equip",
            "item": items[0][0] if items else None,
            "item_kind": items[0][1] if items else "unknown_aha",
            "item_n": len(items),
            "uncertain": ("unknown_aha_in_bag" if unknown
                          and not items else None),
            "target_slot": target, "defer_reason": defer}


def aha_equip_pending(board, state):
    """仲裁口径：有合法目标或 uncertain 才抢占；defer 只记 note。
    §343 横幅无空槽（第三槽锁定）缓存命中同 stage 不抢占，
    否则仲裁每轮选 aha_equip 又 defer、堵开战。"""
    intent = aha_equip_intent(board, state)
    if intent is None:
        return None
    cache = getattr(state, "_aha_banner_cache", None)
    if cache is not None and cache[0] == board.stage \
            and cache[1] == intent["item"] and cache[2] == 0:
        return None
    if intent["uncertain"] or intent["target_slot"] is not None:
        return intent
    return None


def maybe_equip_aha(game, frame, board, state, log, inv_kinds):
    """§342 cycle 入口阿哈穿装：意图成立本轮只做一件原子拖拽
    （equip_item_to kind=aha_* 硬门复读阿哈版名+阿哈目标）；
    后置=背包该件消失，成功记 state.aha_equipment 本体名；
    defer 同 stage 去重 log；uncertain/点位对不上 pause。"""
    intent = aha_equip_intent(board, state)
    if intent is None:
        state._aha_equip_defer_key = None
        return None
    if intent["uncertain"]:
        from custom.core.pause import inspect_pause
        inspect_pause("aha_equip_uncertain", game=game,
                      stage=board.stage,
                      uncertain=intent["uncertain"])
        return frame
    slot = intent["target_slot"]
    if slot is None:
        key = (board.stage, intent["defer_reason"],
               intent["item"], intent["item_n"])
        if getattr(state, "_aha_equip_defer_key", None) != key:
            state._aha_equip_defer_key = key
            log("aha_equip_defer", True, stage=board.stage,
                item=intent["item"], item_kind=intent["item_kind"],
                item_n=intent["item_n"],
                reason=intent["defer_reason"])
        return None
    points = [p for p, n, k in (inv_kinds or [])
              if n == intent["item"] and k == intent["item_kind"]]
    if len(points) != 1:
        from custom.core.pause import inspect_pause
        inspect_pause("aha_equip_uncertain", game=game,
                      stage=board.stage, item=intent["item"],
                      uncertain="aha_point_mismatch",
                      points_n=len(points))
        return frame
    from custom.core import coin_actions
    from custom.core.actions import nested_drag_scope
    # §343 容量门：阿哈横幅槽 filled/locked/empty 三态感知，
    # 无空槽 defer 留包（不拖、不暂停）；读不出暂停拿证据。
    from custom.core.equipment_tag import aha_banner_empty_n
    banner = coin_actions.aha_banner_slots(frame)
    empty_n = aha_banner_empty_n(banner)
    log("aha_banner_slots", empty_n is not None, stage=board.stage,
        slots=banner, empty_n=empty_n, item=intent["item"])
    if empty_n is None:
        from custom.core.pause import inspect_pause
        inspect_pause("aha_equip_uncertain", game=game,
                      stage=board.stage, item=intent["item"],
                      uncertain="aha_banner_slots_unknown",
                      slots=banner)
        return frame
    state._aha_banner_cache = (board.stage, intent["item"], empty_n)
    if empty_n == 0:
        key = (board.stage, "aha_equipment_full_banner",
               intent["item"], intent["item_n"])
        if getattr(state, "_aha_equip_defer_key", None) != key:
            state._aha_equip_defer_key = key
            log("aha_equip_defer", True, stage=board.stage,
                item=intent["item"], item_kind=intent["item_kind"],
                item_n=intent["item_n"],
                reason="aha_equipment_full_banner", slots=banner)
        return None
    before_n = sum(1 for n, k in (state.coin_inventory or [])
                   if n == intent["item"])
    with nested_drag_scope():
        out, ok = coin_actions.equip_item_to(
            game, frame, points[0], slot, kind=intent["item_kind"])
    after_inv = coin_actions.inventory_kinds(out)
    after_n = sum(1 for _p, n, _k in after_inv
                  if n == intent["item"])
    state.coin_inventory = [[n, k] for _p, n, k in after_inv]
    success = bool(ok) and after_n < before_n
    log("aha_equip", success, stage=board.stage,
        item=intent["item"], item_kind=intent["item_kind"],
        before_n=before_n, after_n=after_n)
    if success:
        base = intent["item"][:-len("·阿哈版")]
        if base not in state.aha_equipment:
            state.aha_equipment.append(base)
        return out
    from custom.core.pause import inspect_pause
    inspect_pause("aha_equip_failed", game=game, stage=board.stage,
                  item=intent["item"], before_n=before_n,
                  after_n=after_n)
    return out


def _special_worn_tristate(chip_before, chip_after, bag_before,
                           bag_after, unknown_before,
                           unknown_after, returned):
    """§355 特殊件穿戴后置三态（纯函数，模板计数证据）。

    True=确知穿上：该类恰减 1 且背包 -1/不变且未知件
    未新增（消失不能被 unknown 遮蔽冒充）；或旧件具名
    回包（更换）且背包不变、未知未新增。
    False=确知没穿：该类具名件数与背包总数都不变、
    未知未新增、无回包——件还在包里具名可见。
    None=证据不足：未知件新增遮蔽消失/回包（模板读不出
    特殊件名，17:13 墨镜 badge_ambiguous 实锤），或计数
    形状异常。None 不猜：外层意图结束后下一轮顶层
    _verify_special_bag_levels 点读定级再重算意图。
    """
    if None in (chip_before, chip_after, bag_before, bag_after,
                unknown_before, unknown_after):
        return None
    if unknown_after > unknown_before:
        return None
    if returned and bag_after == bag_before \
            and chip_after <= chip_before:
        return True
    if chip_after == chip_before - 1 \
            and bag_after in (bag_before - 1, bag_before):
        return True
    if chip_after == chip_before and bag_after == bag_before \
            and not returned:
        return False
    return None


def _verify_special_bag_levels(game, frame, board, state, log,
                               inv_kinds):
    """§312 特殊件模板只定类，详情OCR定级。

    实锤卡面LV.1背包模板读LV.2并记账2，真LV.2被
    chip_not_upgrade堵住。背包特殊件逐件点读详情名，
    OCR名覆盖模板名并同步state/inv_kinds；同点同袋
    签名缓存防每轮点。读不到保留模板名但不冒充验级，
    意图层旧账未验口径仍可替换，equip硬门复读模板。
    """
    specials = (HACK_CHIPS + DATA_COPIERS + SUNGLASSES
                + VIRUSES + FIREWALLS)
    cache = getattr(state, "_special_level_verified_cache", None)
    if cache is None:
        cache = {}
        state._special_level_verified_cache = cache
    changed = False
    absent_idx = []
    for idx, (point, name, kind) in enumerate(inv_kinds or []):
        if name is None or kind == "unknown":
            # §313 未知件点读认名：认出即更新清单（特殊件
            # 走意图、普通装备归还下游），认不出保留 unknown
            # 交意图 uncertain 暂停。同签名缓存防每轮点。
            key = (tuple(point), None, len(inv_kinds))
            if key in cache:
                verified, vkind = cache[key]
            else:
                from custom.core import coin_actions
                verified, vkind = coin_actions.identify_item_at(
                    game, frame, point, state)
                cache[key] = (verified, vkind)
            if vkind == "absent":
                # §516 点读 absent=已证非物品（详情从未打开+
                # 双帧占用复核不在集，§218 C），必须从清单
                # 剔除：spare 列场景纹理幻影点（朋友号 1-2
                # x1766/1688 四点，主列 x1844 四件真件）此前
                # absent 后仍留 unknown，芯片意图 uncertain
                # 暂停且缓存命中后每轮秒停。absent 不是
                # unknown 放宽：认不出（unknown）照旧暂停。
                absent_idx.append(idx)
                log("bag_unknown_absent_removed", True,
                    stage=getattr(board, "stage", None),
                    point=list(point))
                continue
            if verified is not None:
                log("bag_unknown_identified", True,
                    stage=getattr(board, "stage", None),
                    name=verified, kind=vkind,
                    point=list(point))
                inv_kinds[idx] = (point, verified, vkind)
                changed = True
                # §425 单点真相：点读认名必须喂回坐标识别
                # 缓存（§370 入口），否则 prepare 轮顶
                # inventory_kinds 新鲜模板扫描仍 unknown、
                # 仲裁 uncertain 重复 61 轮 intent_stuck
                # （13:09:20 反重力皮靴 badge_ambiguous）。
                from custom.core import coin_actions as _ca425
                _ca425._note_identify_cache(
                    point, verified, vkind, len(inv_kinds))
            continue
        if name not in specials:
            continue
        key = (tuple(point), name, len(inv_kinds))
        if key in cache:
            verified = cache[key]
        else:
            from custom.core import coin_actions
            verified, _kind = coin_actions.identify_item_at(
                game, frame, point, state)
            if verified not in specials:
                log("special_level_verify_failed", False,
                    stage=getattr(board, "stage", None),
                    template_name=name, ocr_name=verified,
                    point=list(point))
                continue
            cache[key] = verified
        if verified != name:
            log("special_level_corrected", True,
                stage=getattr(board, "stage", None),
                template_name=name, ocr_name=verified,
                point=list(point))
            inv_kinds[idx] = (point, verified, kind)
            changed = True
    if absent_idx:
        # §516 原地剔除 absent 幻影点，调用方持有的
        # inv_kinds 同步收口；state 一并同步防意图重算
        # 仍见 unknown。
        drop = set(absent_idx)
        inv_kinds[:] = [item for i, item in enumerate(inv_kinds)
                        if i not in drop]
        changed = True
    if changed:
        state.coin_inventory = [[n, k] for _, n, k in inv_kinds]
    return inv_kinds


def maybe_equip_silver_wolf_chip(game, frame, board, state, log,
                                 inv_kinds):
    """cycle 入口芯片检查：有升级芯片且 999 在场，本轮只
    做穿芯片一件原子动作（§179 契约，kind="chip" 硬门
    复读名字+目标）；无芯片/defer 返 None 并 log defer
    原因（同 stage 去重）；uncertain/点位对不上 pause。"""
    inv_kinds = _verify_special_bag_levels(
        game, frame, board, state, log, inv_kinds)
    intent = silver_wolf_chip_intent(board, state)
    if intent is None:
        state._chip_defer_key = None
        return None
    if intent["uncertain"]:
        # §541 低监督闩锁跳过返 None 推进（防火墙未学语义
        # 等 uncertain 整轮重算活锁）；主线照旧暂停。
        from custom.core import low_supervision as _ls541
        if _ls541.note_chip_uncertain(_chip_latch_key(intent)):
            log("silver_wolf_chip_latched_skip", True,
                stage=board.stage, chip=intent["chip"],
                uncertain=intent["uncertain"],
                worn_level=intent["worn_level"])
            return None
        from custom.core.pause import inspect_pause
        inspect_pause("silver_wolf_chip_uncertain", game=game,
                       stage=board.stage, chip=intent["chip"],
                       uncertain=intent["uncertain"],
                       worn_level=intent["worn_level"])
        return frame
    slot = intent["target_slot"]
    if slot is None:
        key = (board.stage, intent["defer_reason"],
               intent["chip_n"], intent["worn_level"])
        if getattr(state, "_chip_defer_key", None) != key:
            state._chip_defer_key = key
            log("silver_wolf_chip_defer", True,
                stage=board.stage, chip=intent["chip"],
                reason=intent["defer_reason"],
                worn_level=intent["worn_level"])
        return None
    points = [p for p, n, k in (inv_kinds or [])
              if n == intent["chip"] and k == "other"]
    if len(points) != 1:
        # §541 同上：点位对不上低监督闩锁跳过返 None。
        from custom.core import low_supervision as _ls541
        _key541 = (intent["chip"], "chip_point_mismatch",
                   len(points))
        if _ls541.note_chip_uncertain(_key541):
            log("silver_wolf_chip_latched_skip", True,
                stage=board.stage, chip=intent["chip"],
                uncertain="chip_point_mismatch",
                points_n=len(points))
            return None
        from custom.core.pause import inspect_pause
        inspect_pause("silver_wolf_chip_uncertain", game=game,
                       stage=board.stage, chip=intent["chip"],
                       uncertain="chip_point_mismatch",
                       points_n=len(points))
        return frame
    point = points[0]
    status = {"chip_n": intent["chip_n"],
              "bag_n": len(state.coin_inventory or []),
              "unknown_n": sum(
                  1 for n, k in (state.coin_inventory or [])
                  if n is None or k == "unknown"),
              "inventory_names": [n for n, _k in
                                  (state.coin_inventory or [])],
              "target": SILVER_WOLF,
              "worn_level": intent["worn_level"],
              "chip_level": intent["chip_level"],
              "item_kind": intent.get("item_kind"),
              "stage": board.stage}
    result = {}

    def precondition(st):
        # §227 拷贝仪无图标感知、等级账 None=从未佩戴记录，
        # 背包有件即放行佩戴；芯片 unknown 仍只放 LV.3。
        if st.get("item_kind") in ("copier", "sunglasses",
                                       "virus"):
            return (st.get("chip_n", 0) >= 1
                    and st.get("target") == SILVER_WOLF
                    and (st.get("worn_level") is None
                         or st.get("chip_level", 0)
                         > st["worn_level"]))
        return (st.get("chip_n", 0) >= 1
                and st.get("target") == SILVER_WOLF
                and (st.get("worn_level") is None
                     and st.get("chip_level") == 3
                     or st.get("worn_level") is not None
                     and st.get("chip_level", 0)
                     > st["worn_level"]))

    def act():
        from custom.core import coin_actions
        from custom.core.actions import nested_drag_scope
        with nested_drag_scope():
            out, ok = coin_actions.equip_item_to(
                game, frame, point, slot, kind="chip",
                verified_name=intent["chip"])
        result["frame"] = out
        result["ok"] = bool(ok)
        return out

    def sense():
        # §355 sense 只读新鲜帧/背包模板计数做三态后置，
        # 绝不在外层意图 active 时点读验级——点读是
        # identify_open 意图，嵌套必 intent_mutex_conflict
        # （17:13:46 实锤：墨镜模板 badge_ambiguous 读不出
        # 名，sense 内 _verify 点读被互斥门拦暂停，点击前
        # 被拦、穿戴亦未成功）。需 OCR 定级（未知件/回包
        # 旧件等级）时清验级缓存，外层意图结束后下一轮
        # maybe_equip 顶层 _verify_special_bag_levels 作为
        # 独立顶层意图点读再重算；不许 nested=True 把复合
        # 点读塞回感知阶段。
        from custom.core import chip as chip_mod
        from custom.core import coin_actions
        after_frame = result.get("frame")
        if after_frame is None:
            return None, {"chip_n": None,
                          "target": SILVER_WOLF,
                          "worn": None, "worn_level": None,
                          "chip_level": intent["chip_level"],
                          "stage": board.stage}
        _names = {"copier": DATA_COPIERS,
                  "sunglasses": SUNGLASSES,
                  "virus": VIRUSES}.get(
                      intent.get("item_kind"), HACK_CHIPS)
        _before_names = [n for n, _k in
                         (state.coin_inventory or [])]
        _unknown_before = sum(
            1 for n, k in (state.coin_inventory or [])
            if n is None or k == "unknown")
        _special = (HACK_CHIPS + DATA_COPIERS + SUNGLASSES
                    + VIRUSES)

        def _counts(kinds):
            names = [n for _p, n, _k in kinds]
            return {
                "names": names,
                "chips": sum(1 for n in names if n in _names),
                "unknown": sum(
                    1 for _p, n, k in kinds
                    if n is None or k == "unknown"),
                "returned": [n for n in _special
                             if names.count(n)
                             > _before_names.count(n)],
            }

        _after_kinds = coin_actions.inventory_kinds(after_frame)
        _c = _counts(_after_kinds)
        if intent.get("item_kind") in (
                "copier", "sunglasses", "virus"):
            # 无图标模板：模板计数三态。未知件新增遮蔽
            # 消失/回包判 None 延后顶层点读，不冒充穿上
            # （旧口径 sense 内 OCR 具名后才计数，移出后
            # 具名消失+unknown 新增恰是未穿仍在包的形状）。
            worn = _special_worn_tristate(
                intent["chip_n"], _c["chips"],
                len(_before_names), len(_c["names"]),
                _unknown_before, _c["unknown"],
                _c["returned"])
            score = None
        else:
            # §237 图标确知优先；图标 unknown 带时模板计数
            # 三态兜底（未知遮蔽判 None 不认消失）。证据
            # 不齐 park+2/4s 新鲜帧重读，耗尽仍 None 延后
            # 下一轮顶层验级重算，不在 sense 内点读。
            worn, score = chip_mod.read_worn(after_frame, slot)
            for _wait in (0, 2, 4):
                if _wait:
                    try:
                        from custom.core import pointer as _ptr
                        _ptr.park(game, board.stage,
                                  reason="chip_sense_reread")
                    except Exception:
                        pass
                    _fresh = coin_actions._fresh_frame(game, _wait)
                    if _fresh is None:
                        continue
                    after_frame = _fresh
                    _after_kinds = coin_actions.inventory_kinds(
                        after_frame)
                    _c = _counts(_after_kinds)
                    worn, score = chip_mod.read_worn(
                        after_frame, slot)
                if worn is True or worn is False:
                    break
                _tri = _special_worn_tristate(
                    intent["chip_n"], _c["chips"],
                    len(_before_names), len(_c["names"]),
                    _unknown_before, _c["unknown"],
                    _c["returned"])
                if _tri is not None:
                    worn = _tri
                    break
        # 背包账同步为模板读数（未知件保留 unknown 交下轮
        # 顶层点读）；清验级缓存保证下轮顶层必点读新件/
        # 回包旧件，不被同点同名旧缓存冒充（§312）。
        state.coin_inventory = [[n, k]
                                for _p, n, k in _after_kinds]
        state._special_level_verified_cache = {}
        if worn is None:
            log("special_level_verify_deferred", True,
                stage=board.stage, chip=intent["chip"],
                item_kind=intent.get("item_kind"),
                chip_before=intent["chip_n"],
                chip_after=_c["chips"],
                bag_before=len(_before_names),
                bag_after=len(_c["names"]),
                unknown_before=_unknown_before,
                unknown_after=_c["unknown"],
                returned_specials=_c["returned"])
        return after_frame, {"chip_n": _c["chips"],
                             "bag_n": len(_c["names"]),
                             "unknown_n": _c["unknown"],
                             "returned_specials": _c["returned"],
                             "target": SILVER_WOLF,
                             "worn": worn, "score": score,
                             "worn_level": intent["chip_level"]
                             if worn is True else None,
                             "chip_level": intent["chip_level"],
                             "stage": board.stage}

    def postcondition(before, after):
        # §355 三态：worn True 确知穿上；worn None 证据被
        # 未知件遮蔽，延后下一轮顶层点读定级再重算（act
        # 已成功且计数形状不矛盾才放行，不记账）；worn
        # False 确知没穿，契约失败暂停留现场。
        return (result.get("ok") is True
                and after.get("chip_n") is not None
                and after.get("chip_n") <= before["chip_n"]
                and after.get("worn") is not False
                and after.get("worn_level") in
                (before["chip_level"], None)
                and after.get("bag_n") in
                (before.get("bag_n", 1) - 1,
                 before.get("bag_n")))

    from custom.core.contracts import Intent, run_intent
    chip_intent = Intent(
        "silver_wolf_chip", "equip:" + SILVER_WOLF,
        precondition=precondition, act=act, sense=sense,
        postcondition=postcondition,
        detail={"stage": board.stage, "chip": intent["chip"],
                "chip_level": intent["chip_level"],
                "worn_level_before": intent["worn_level"],
                "target": SILVER_WOLF,
                "slot": slot.zone + str(slot.index),
                "point": list(point)})
    out_frame, after, _receipt = run_intent(
        chip_intent, status, game=game)
    if after.get("worn") is True:
        from custom.core.chip import note_equipped
        note_equipped(state, intent["chip"], stage=board.stage,
                      returned=after.get("returned_specials")
                      or ())
    # worn None：不记账，下一轮顶层点读定级后意图重算
    # （件还在包则重试穿，件已消失则按新账 defer）。
    state._chip_defer_key = None
    log("silver_wolf_chip_equip", True, stage=board.stage,
        chip=intent["chip"], target=SILVER_WOLF,
        slot=slot.zone + str(slot.index),
        chip_before=intent["chip_n"],
        chip_after=after["chip_n"],
        worn_level_before=intent["worn_level"],
        worn_level_after=after["worn_level"],
        worn_score=after.get("score"),
        item_kind=intent.get("item_kind"),
        bag_before=len(state.coin_inventory or []),
        bag_after=after.get("bag_n"),
        returned_specials=after.get("returned_specials"))
    return out_frame
