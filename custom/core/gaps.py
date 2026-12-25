"""§350 全局缺口注册表阶段 0：影子派生，只 log 不消费。

用户 2026-12-19 拍板设计稿（inspect 根《全局缺口注册表
设计稿-2026-12-19.md》）12 项校准全按推荐默认值，先实施
阶段 0：七种缺口（slot/emblem/member/interest/equipment/
hp/population）纯派生 derive_gaps，game-status 指纹变化
重算 + gaps_recomputed log，prepare 轮顶调用只 log，
任何现有决策行为不变。消费迁移分阶段：黑市阶段 1、特殊
商店阶段 2、商店门阶段 3、三原型退役阶段 4；校准默认值
中属行为变更者（merge_ready 豁免 save 门等）阶段 0 只进
派生/log 口径，生效阶段见 CALIBRATION 注释与 03/07 层卡。

缺口是状态读模型不是新状态：不存、不锁存、不跨轮；唯一
挂 state 的是重算缓存（签名+结果），与 want_to_buy 同构。
severity 只在 kind 内可比，跨 kind 不发明全序（§334）。
state=unknown 是显式变体：派生输入读不到不猜（铁律 1/2）。
"""

from custom.core.emblem_demand import (demand_bonds, wear_gap,
    material_demands)
from custom.core.one_buy_level import purchases_to_level

# 12 项校准默认值（用户 2026-12-19 全按推荐拍板）。
# 生效阶段：cap/阈值进派生口径（阶段 0），消费行为变更
# 随对应迁移阶段生效，不在影子期偷改决策。
CALIBRATION = {
    "emblem_price_cap": 15,          # 1 秘典现价即上限，终局不放宽（2）
    "emblem_any_gap_counts": True,   # 2 有 gap 就算缺，不要求跨档
    "hp_low": 20,                    # 3 low<=20 买、critical<=10 挡卖血
    "hp_critical": 10,               # 3 终局 low 不买 critical 买
    "interest_blocks_emblem": True,  # 4 save/破 50 线挡秘典（阶段 1 生效）
    "merge_ready_save_exempt": True,  # 5 行为变更，阶段 3 生效
    "black_market_equipment_cap": 0,  # 6 黑市装备永不买（§177 不变）
    "final_population_buy": True,    # 7 终局满席一买仍买
    "gold_contention": "opportunity_window",  # 8 不给硬序
    "hire_book_policy": "buy",       # 9 聘用书 buy 保留，开启动作查 slot
    "furnace_satisfies_emblem_cap": 5,  # 10 冶金炉条件件（阶段 1 生效）
    "dream_experience_policy": "never",  # 11 梦幻体验 never 保留
    "equipment_scope": "final_roster_plus_aha",  # 12 终局十人+阿哈
}

SAVE_GOLD = 50
HP_FULL = 100
MAIN_CARRIES = ("火花", "银狼LV.999", "砂金·戏浪")  # §322 主力豁免名单

_SATISFIERS = {
    "slot": ["open_armament_box", "buy_merge_person",
             "sell_unneeded", "deploy_to_field",
             "buy_exp_level_up"],
    "emblem": ["black_market_codex", "emblem_codex_choice",
               "furnace_reroll", "default_emblem_pick"],
    "member": ["shop_purchase", "hire_book_open",
               "recruit_book", "black_market_hire_book"],
    "interest": ["dont_spend", "sell_hp_arbitrage",
                 "sell_excess"],
    "equipment": ["armament_box", "bag_synthesis",
                  "aha_box", "black_market_equipment"],
    "hp": ["black_market_10_hp"],
    "population": ["one_buy_level"],
    "bond_fill": ["refresh_shop"],
    "diamond": ["diamond_source", "blue_furnace_upgrade",
                "red_pistol_synthesis", "black_market_pistol"],
}
_BLOCKERS = {
    "slot": ["collect_character_orb", "buy_person",
             "refresh_shop"],
    "emblem": ["diamond_wealth_synthesis"],
    "member": [],
    "interest": ["save_buy", "paid_refresh"],
    "equipment": ["strip_main_carry"],
    "hp": ["sell_hp_arbitrage"],
    "population": [],
    "bond_fill": ["buy_exp"],
    "diamond": ["diamond_wealth_synthesis", "pistol_synthesis"],
}


def _gap(kind, key, state, severity, magnitude, evidence,
         price_cap=None):
    return {"kind": kind, "key": key, "state": state,
            "severity": severity, "magnitude": magnitude,
            "evidence": evidence, "price_cap": price_cap,
            "satisfiers": list(_SATISFIERS[kind]),
            "blockers": list(_BLOCKERS[kind])}


def _slot_gap(inputs):
    empty = inputs.get("empty_bench")
    if empty is None:
        return _gap("slot", "", "unknown", None, None,
                    {"empty_bench": None})
    if empty < 2:
        return _gap("slot", "", "active",
                    "full" if empty == 0 else "tight",
                    2 - empty, {"empty_bench": empty})
    return _gap("slot", "", "inactive", None, 0,
                {"empty_bench": empty})


def _emblem_gaps(inputs):
    profile = inputs.get("profile") or "qianxing"
    facts = inputs.get("emblem_facts") or {}
    unknown_n = inputs.get("inventory_unknown_n") or 0
    out = []
    for idx, bond in enumerate(demand_bonds(profile)):
        fact = facts.get(bond)
        if not isinstance(fact, dict) or any(
                fact.get(k) is None for k in (
                    "field_members", "worn",
                    "wearer_candidates", "inventory_count")):
            out.append(_gap("emblem", bond, "unknown", None,
                            None, {"fact": fact},
                            CALIBRATION["emblem_price_cap"]))
            continue
        gap = wear_gap(fact["field_members"], fact["worn"],
                       fact.get("thresholds"), fact.get("need"))
        evidence = dict(fact, gap=gap,
                        inventory_unknown_n=unknown_n)
        needed = bool(gap > 0 and fact["wearer_candidates"]
                      and fact["inventory_count"] == 0)
        if needed and unknown_n > 0:
            # 未识别件可能是需求星徽（设计稿 4.2）：影子期
            # 标 unknown 暴露与 §349 判定口径差异，阶段 1
            # 消费前须定性，不在影子期偷改 §349 行为。
            out.append(_gap("emblem", bond, "unknown", None,
                            gap, dict(evidence,
                                       needed_computed=True),
                            CALIBRATION["emblem_price_cap"]))
        elif needed:
            severity = ("primary_cross"
                        if idx == 0 and gap == 1 else
                        "primary" if idx == 0 else "cross")
            out.append(_gap("emblem", bond, "active",
                            severity, gap, evidence,
                            CALIBRATION["emblem_price_cap"]))
        else:
            out.append(_gap("emblem", bond, "inactive", None,
                            gap, evidence,
                            CALIBRATION["emblem_price_cap"]))
    return out


def _member_gaps(inputs):
    out = []
    for entry in inputs.get("want_entries") or ():
        evidence = {k: entry.get(k) for k in (
            "tier", "owned_eq", "target_eq", "one_star",
            "two_star", "unknown_copies", "cost", "window",
            "seq", "save_exempt", "buy_class")}
        state = ("unknown"
                 if (entry.get("unknown_copies") or 0) > 0
                 else "active")
        out.append(_gap(
            "member", entry["name"], state, entry.get("tier"),
            (entry.get("target_eq") or 0)
            - (entry.get("owned_eq") or 0),
            evidence, entry.get("cost")))
    return out


def _interest_gap(inputs):
    phase = inputs.get("phase")
    gold = inputs.get("gold")
    evidence = {"phase": phase, "gold": gold,
                "final_stage": bool(inputs.get("final_stage")),
                "save_gold": SAVE_GOLD}
    if phase is None or gold is None:
        return _gap("interest", "", "unknown", None, None,
                    evidence)
    if inputs.get("final_stage") or phase == "spend":
        return _gap("interest", "", "inactive", None, 0,
                    evidence)
    if phase == "save":
        return _gap("interest", "", "active", "save",
                    max(0, SAVE_GOLD - gold), evidence, 0)
    if phase == "farm":
        return _gap("interest", "", "active", "floor",
                    max(0, SAVE_GOLD - gold), evidence,
                    gold - SAVE_GOLD)
    return _gap("interest", "", "unknown", None, None,
                evidence)


def _equipment_gaps(inputs):
    chars = inputs.get("equipment_chars")
    if chars is None:
        return [_gap("equipment", "", "unknown", None, None,
                     {"source": inputs.get("equipment_source")})]
    pool = inputs.get("bag_pool_n") or 0
    rows = []
    for char in chars:
        eq = char.get("equipment")
        if eq is None:
            rows.append((char["name"], None, None))
            continue
        eq = max(0, min(3, int(eq)))
        rows.append((char["name"], eq, 3 - eq))
    effective = {}
    for name, eq, gap in sorted(
            (r for r in rows if r[2] is not None),
            key=lambda r: -r[2]):
        take = min(pool, gap)
        effective[name] = gap - take
        pool -= take
    out = []
    for name, eq, gap in rows:
        evidence = {"equipment": eq, "gap": gap,
                    "effective_gap": effective.get(name),
                    "bag_pool_n": inputs.get("bag_pool_n"),
                    "source": inputs.get("equipment_source")}
        if gap is None:
            out.append(_gap("equipment", name, "unknown",
                            None, None, evidence,
                            CALIBRATION[
                                "black_market_equipment_cap"]))
            continue
        severity = ("main" if name in MAIN_CARRIES
                    else "roster")
        eff = effective[name]
        out.append(_gap(
            "equipment", name,
            "active" if eff > 0 else "inactive",
            severity if eff > 0 else None, eff, evidence,
            CALIBRATION["black_market_equipment_cap"]))
    aha_gap = inputs.get("aha_gap")
    if aha_gap is None:
        out.append(_gap("equipment", "星神★阿哈", "unknown",
                        None, None,
                        {"aha_owned": inputs.get("aha_owned")},
                        CALIBRATION[
                            "black_market_equipment_cap"]))
    else:
        out.append(_gap(
            "equipment", "星神★阿哈",
            "active" if aha_gap > 0 else "inactive",
            "aha" if aha_gap > 0 else None, aha_gap,
            {"aha_owned": inputs.get("aha_owned"),
             "aha_gap_parts": aha_gap},
            CALIBRATION["black_market_equipment_cap"]))
    return out


def _hp_gap(inputs):
    hp = inputs.get("hp")
    evidence = {"hp": hp,
                "final_stage": bool(inputs.get("final_stage")),
                "low": CALIBRATION["hp_low"],
                "critical": CALIBRATION["hp_critical"]}
    if hp is None:
        return _gap("hp", "", "unknown", None, None,
                    evidence, 5)
    if hp <= CALIBRATION["hp_critical"]:
        return _gap("hp", "", "active", "critical",
                    CALIBRATION["hp_critical"] - hp,
                    evidence, 5)
    if hp <= CALIBRATION["hp_low"] \
            and not inputs.get("final_stage"):
        return _gap("hp", "", "active", "low",
                    CALIBRATION["hp_low"] - hp, evidence, 5)
    return _gap("hp", "", "inactive", None, 0, evidence, 5)


def _population_gap(inputs):
    empty = inputs.get("empty_bench")
    exp = inputs.get("exp")
    level = inputs.get("level")
    gold = inputs.get("gold")
    price = inputs.get("exp_price")
    purchases = purchases_to_level(exp)
    evidence = {"empty_bench": empty, "exp": exp,
                "level": level, "gold": gold,
                "exp_price": price, "purchases": purchases,
                "final_stage": bool(inputs.get("final_stage"))}
    if empty is None or level is None or gold is None \
            or price is None or not exp:
        return _gap("population", "", "unknown", None, None,
                    evidence, price)
    active = (empty == 0 and purchases == 1 and level < 10
              and gold >= price)
    return _gap("population", "",
                "active" if active else "inactive",
                "one_buy" if active else None,
                1 if active else 0, evidence, price)


# §424 bond_fill：幻月人数（含备战席成员+佩戴星徽）< 可上场
# 人数时，钱改刷商店找缺失成员（用户 2026-12-21 拍板：
# 计数含备战席、概率门 5%、刷新不封顶、花火不纳入触发集；
# 终局照常刷、低血不例外）。全局缺口第一个真消费点：
# 缺口 active 且概率过门产 refresh 意图并抑制买经验，互斥
# 只写意图派生一处，不写瀑布。概率表 data/shop_probabilities
# （上赛季两源表未核实，log 对账）。
BOND_FILL_GATE = 0.05
_PHANTOM_MEMBERS = ("火花", "真珠", "星期日", "绯英",
                    "银狼LV.999", "千冶·刃", "不死途")
_MEMBER_COSTS = {"火花": 1, "真珠": 1, "星期日": 2, "绯英": 2,
                 "银狼LV.999": 3, "千冶·刃": 4, "不死途": 5}
_CHAR_COSTS = None


def _target_members():
    """§462 目标成员（注册表单点，未启用回退幻月名单）。"""
    try:
        from custom.core.bond_targets import bond_members, target_bond
        return bond_members(target_bond()) or _PHANTOM_MEMBERS
    except Exception:
        return _PHANTOM_MEMBERS


def _member_cost(name):
    global _CHAR_COSTS
    if name in _MEMBER_COSTS:
        return _MEMBER_COSTS[name]
    if _CHAR_COSTS is None:
        import json
        from pathlib import Path
        try:
            chars = json.loads(
                (Path(__file__).resolve().parent.parent
                 / "data" / "characters.json")
                .read_text(encoding="utf-8"))["characters"]
            _CHAR_COSTS = {n: i.get("cost") for n, i in chars.items()}
        except Exception:
            _CHAR_COSTS = {}
    return _CHAR_COSTS.get(name)
_PROB_CACHE = None


def _shop_probabilities():
    global _PROB_CACHE
    if _PROB_CACHE is None:
        import json
        from pathlib import Path
        try:
            _PROB_CACHE = json.loads(
                (Path(__file__).resolve().parent.parent
                 / "data" / "shop_probabilities.json")
                .read_text(encoding="utf-8"))
        except Exception:
            _PROB_CACHE = {}
    return _PROB_CACHE


def hit_probability(level, missing):
    """单刷（5 格）至少刷出 1 名缺失成员概率；表缺失返 None。"""
    data = _shop_probabilities()
    levels = data.get("levels") or {}
    pool = data.get("pool_counts") or {}
    slots = data.get("slots") or 5
    row = levels.get(str(level))
    if row is None:
        return None
    per_slot = 0.0
    for name in missing:
        cost = _member_cost(name)
        if cost is None or not pool.get(str(cost)):
            return None
        per_slot += row.get(str(cost), 0.0) / pool[str(cost)]
    return 1.0 - (1.0 - per_slot) ** slots


def bond_fill_gap(capacity, owned, worn, level, final=False,
                  members=None, bond="幻月游戏", need=None,
                  bonus=0):
    """纯派生 bond_fill 缺口。owned=全棋盘（含备战席）名字集，
    worn=已佩戴目标星徽数。§462 任意目标成员/need：计数达
    need 即 inactive（不再为多余成员刷店）。unknown 不猜。"""
    if capacity is None or level is None or worn is None:
        return _gap("bond_fill", bond, "unknown", None,
                    None, {"capacity": capacity, "level": level,
                           "worn": worn})
    members = members or _PHANTOM_MEMBERS
    owned_members = [m for m in members if m in owned]
    missing = [m for m in members if m not in owned]
    count = len(owned_members) + worn + (bonus or 0)
    prob = hit_probability(level, missing) if missing else None
    evidence = {"capacity": capacity, "level": level,
                "count": count, "owned_members": owned_members,
                "worn": worn, "bonus": bonus or 0,
                "missing": missing,
                "missing_costs": [_member_cost(m) for m in missing],
                "hit_probability": prob, "gate": BOND_FILL_GATE,
                "final_stage": bool(final)}
    if count >= capacity or not missing or \
            (need is not None and count >= need):
        evidence["reason"] = (
            "need_met" if need is not None and count >= need
            else "count_caught_up" if count >= capacity
            else "no_missing_members")
        return _gap("bond_fill", bond, "inactive", None,
                    max(0, capacity - count), evidence)
    if prob is None:
        return _gap("bond_fill", bond, "unknown", None,
                    capacity - count, evidence)
    evidence["refresh_intent"] = prob >= BOND_FILL_GATE
    evidence["reason"] = ("bond_fill_refresh" if prob >= BOND_FILL_GATE
                          else "probability_below_gate")
    return _gap("bond_fill", bond, "active",
                "refresh" if prob >= BOND_FILL_GATE else "below_gate",
                capacity - count, evidence)


def phantom_bond_fill(board, state):
    """board/state -> bond_fill 缺口（消费方单点读）。"""
    owned = {s.unit.name for s in getattr(board, "slots", ()) or ()
             if getattr(s, "unit", None)}
    from custom.core.bond_targets import target_bond, target_need
    bond = target_bond()
    worn = 0
    for value in (getattr(state, "worn", None) or {}).values():
        worn += (value.count(bond) if isinstance(value, list)
                 else 1 if value == bond else 0)
    final = (getattr(board, "stage", None) is not None
             and getattr(board, "stage", None)
             == getattr(board, "final_node", None))
    from custom.core.bond_targets import double_bond_bonus
    _field = [s.unit.name for s in
              getattr(board, "field", ()) or ()
              if getattr(s, "unit", None)]
    return bond_fill_gap(
        getattr(board, "capacity", None), owned,
        worn, getattr(board, "level", None), final,
        members=_target_members(), bond=bond,
        need=target_need(),
        bonus=double_bond_bonus(
            getattr(state, "halo_double_bond_recipient", None),
            _field, bond))


def bond_fill_refresh_active(board, state):
    gap = phantom_bond_fill(board, state)
    return bool(gap["state"] == "active"
                and gap["evidence"].get("refresh_intent")), gap


def diamond_gap(profile, emblem_gap, inventory_names,
                furnace_present=None, unknown_n=0):
    """§428 全局 diamond 缺口：phantom 幻月缺口>0 时星徽链
    active，evidence 带钻/手枪保留3/炉；选择面统一读它。"""
    names=list(inventory_names or ())
    evidence={"profile":profile,"emblem_gap":emblem_gap,
              "red":names.count("红钻"),"blue":names.count("蓝钻"),
              "pistols":names.count("和平手枪"),
              "pistol_reserve":3,"furnace":furnace_present,
              "unknown_n":unknown_n}
    from custom.core.bond_targets import target_bond
    _bond = target_bond()
    evidence["bond"] = _bond
    if profile!="phantom_farm" or emblem_gap is None:
        return _gap("diamond",_bond,"unknown",None,None,evidence)
    if emblem_gap<=0:
        return _gap("diamond",_bond,"inactive",None,0,evidence)
    evidence["diamond_source_priority"]=True
    evidence["material_demands"]=material_demands(
        profile, emblem_gap, names, furnace_present)
    # §462 黑市手枪条件只在目标公式简易=和平手枪时成立
    from custom.core.emblem_demand import EMBLEM_FORMULA
    _formula = EMBLEM_FORMULA.get(_bond, (None, None))
    evidence["formula"] = list(_formula)
    evidence["pistol_needed"]=bool(
        _formula[1] == "和平手枪"
        and evidence["pistols"] < min(emblem_gap, 3)
        and (evidence["red"] or evidence["blue"]))
    return _gap("diamond",_bond,"active","emblem_chain",
                emblem_gap,evidence)


def derive_gaps(inputs):
    """纯派生：GapInputs plain dict -> tuple[Gap]。

    inputs 键：stage/gold/hp/level/exp/empty_bench/
    final_stage/phase/profile/want_entries/emblem_facts/
    inventory_unknown_n/equipment_chars/equipment_source/
    bag_pool_n/aha_owned/aha_gap/exp_price。缺键按 unknown
    派生不猜。"""
    inputs = inputs or {}
    gaps = [_slot_gap(inputs)]
    gaps += _emblem_gaps(inputs)
    gaps += _member_gaps(inputs)
    gaps.append(_interest_gap(inputs))
    gaps += _equipment_gaps(inputs)
    gaps.append(_hp_gap(inputs))
    gaps.append(_population_gap(inputs))
    dg = inputs.get("diamond")
    if isinstance(dg, dict):
        gaps.append(diamond_gap(
            dg.get("profile"), dg.get("emblem_gap"),
            dg.get("inventory_names"), dg.get("furnace"),
            dg.get("unknown_n") or 0))
    bf = inputs.get("bond_fill")
    if isinstance(bf, dict):
        gaps.append(bond_fill_gap(
            bf.get("capacity"), set(bf.get("owned") or ()),
            bf.get("worn"), bf.get("level"),
            bool(bf.get("final_stage")),
            members=bf.get("members"), bond=bf.get("bond")
            or "幻月游戏", need=bf.get("need"),
            bonus=bf.get("bonus") or 0))
    return tuple(gaps)


def gaps_fingerprint(inputs):
    """全部派生输入规范化元组：改任一字段指纹必变。"""
    def canon(value):
        if isinstance(value, dict):
            return tuple(sorted(
                (k, canon(v)) for k, v in value.items()))
        if isinstance(value, (list, tuple)):
            return tuple(canon(v) for v in value)
        return value
    return canon(inputs or {})


def refresh_gaps(state, inputs, *, log=None):
    """签名变化才重算 + gaps_recomputed log；不变复用。"""
    signature = gaps_fingerprint(inputs)
    if getattr(state, "gaps_signature", None) == signature \
            and getattr(state, "gaps_cache", None) is not None:
        return state.gaps_cache
    gaps = derive_gaps(inputs)
    state.gaps_cache = gaps
    state.gaps_signature = signature
    if log is not None:
        log("gaps_recomputed", True,
            stage=(inputs or {}).get("stage"),
            gold=(inputs or {}).get("gold"),
            hp=(inputs or {}).get("hp"),
            empty_bench=(inputs or {}).get("empty_bench"),
            shadow=True,
            gaps=[{k: g[k] for k in (
                "kind", "key", "state", "severity",
                "magnitude", "price_cap")} for g in gaps],
            active=[(g["kind"], g["key"], g["severity"],
                     g["magnitude"]) for g in gaps
                    if g["state"] == "active"],
            unknown=[(g["kind"], g["key"]) for g in gaps
                     if g["state"] == "unknown"])
    return gaps


_BONDS_CACHE = None


def _bond_data():
    global _BONDS_CACHE
    if _BONDS_CACHE is not None:
        return _BONDS_CACHE
    import json
    from pathlib import Path
    try:
        bonds = json.loads((Path(__file__).resolve().parent.parent
                            / "data" / "bonds.json")
                           .read_text(encoding="utf-8"))["bonds"]
        _BONDS_CACHE = {n: (tuple(i.get("members") or ()),
                            tuple(i.get("thresholds") or ()))
                        for n, i in bonds.items()}
    except Exception:
        _BONDS_CACHE = {}
    return _BONDS_CACHE


def build_gap_inputs(board, state, frame=None):
    """备战帧组装 GapInputs（只读 board/state/frame）。

    星徽事实口径同 hooks.emblem_needed_context（§349）：
    场上成员/已佩戴/非成员可佩戴候选（排除伙伴/阿哈、
    装备<3）；背包星徽与未知件数读 coin_inventory 新鲜
    扫描投影（prepare 轮顶已刷新），不在影子期另点读。
    装备名单=终局十人棋盘最佳副本（armament_box 口径），
    背包池=简易件数，阿哈缺口零件计。"""
    from custom.core.mode import (elation_profile, phantom_mode,
                                  phantom_need as _phantom_need)
    from custom.core.bond_targets import double_bond_bonus
    from custom.core.move_rules import is_action_exempt
    from custom.strategies import qianxing_elation as _qe
    profile = "phantom_farm" if phantom_mode() else elation_profile()
    inventory = list(getattr(state, "coin_inventory", None) or [])
    inv_names = [n for n, _k in inventory if n]
    unknown_n = sum(1 for n, _k in inventory if not n)
    field = [s for s in (getattr(board, "slots", ()) or ())
             if getattr(s, "zone", None) == "field"
             and getattr(s, "unit", None)]
    # board.field 若存在优先（hooks 同口径）；slots zone 兜底
    board_field = getattr(board, "field", None)
    if board_field:
        field = [s for s in board_field
                 if getattr(s, "unit", None)]
    data = _bond_data()
    emblem_facts = {}
    for bond in demand_bonds(profile):
        members, thresholds = data.get(bond, ((), ()))
        member_set = set(members)
        worn = 0
        for value in (getattr(state, "worn", None) or {}).values():
            worn += (value.count(bond) if isinstance(value, list)
                     else 1 if value == bond else 0)
        candidates = []
        equip_unknown = False
        for slot in field:
            name = slot.unit.name
            if is_action_exempt(name) or name in member_set:
                continue
            if name == "星神★阿哈" and profile != "phantom_farm":
                continue
            eq = getattr(slot.unit, "equipment", None)
            if eq is None:
                equip_unknown = True
                continue
            if eq < 3:
                candidates.append(name)
        if profile == "phantom_farm":
            candidates.sort(key=lambda n: n != "星神★阿哈")
        emblem_facts[bond] = {
            "field_members": sum(
                1 for s in field if s.unit.name in member_set)
            + double_bond_bonus(
                getattr(state, "halo_double_bond_recipient",
                        None),
                [s.unit.name for s in field], bond),
            "worn": worn, "thresholds": thresholds,
            "need": (4 if bond == "千星商会"
                     else _phantom_need()
                     if profile == "phantom_farm" else None),
            "wearer_candidates": (None if equip_unknown
                                  and not candidates
                                  else candidates),
            "inventory_count": sum(
                1 for n in inv_names if n == bond + "星徽"),
        }
    roster = [n for n in _qe.final_roster()
              if n not in _qe.AHA_NAMES]
    best = {}
    for slot in getattr(board, "slots", ()) or ():
        unit = getattr(slot, "unit", None)
        if unit and unit.name in roster:
            eq = getattr(unit, "equipment", None)
            if unit.name not in best or (
                    eq is not None
                    and (best[unit.name] is None
                         or eq > best[unit.name])):
                best[unit.name] = eq
    equipment_chars = [{"name": n, "equipment": best[n]}
                       for n in roster if n in best]
    try:
        from custom.core.armament_box import (
            _aha_gap, simple_equipment)
        simples = set(simple_equipment())
        bag_pool_n = sum(1 for n in inv_names if n in simples)
        aha_owned = list(getattr(state, "aha_equipment", None)
                         or [])
        aha_gap = _aha_gap(aha_owned)
    except Exception:
        bag_pool_n, aha_owned, aha_gap = 0, [], None
    empty = getattr(board, "empty_bench", None)
    from custom.core.bond_targets import target_bond as _tb
    _tbond = _tb()
    return {
        "stage": getattr(board, "stage", None),
        "gold": getattr(board, "gold", None),
        "hp": getattr(board, "hp", None),
        "level": getattr(board, "level", None),
        "exp": getattr(board, "exp", None),
        "empty_bench": len(empty) if empty is not None else None,
        "final_stage": _qe._is_final_stage(board),
        "phase": _qe.spend_phase(board, state)[0],
        "profile": profile,
        "want_entries": _qe.want_to_buy(board, state),
        "emblem_facts": emblem_facts,
        "inventory_unknown_n": unknown_n,
        "equipment_chars": equipment_chars,
        "equipment_source": "board",
        "bag_pool_n": bag_pool_n,
        "aha_owned": aha_owned,
        "aha_gap": aha_gap,
        "exp_price": getattr(frame, "experience_cost", None),
        "diamond": ({
            "profile": profile,
            "emblem_gap": wear_gap(
                emblem_facts[_tbond]["field_members"],
                emblem_facts[_tbond]["worn"],
                emblem_facts[_tbond].get("thresholds"),
                _phantom_need()),
            "inventory_names": inv_names,
            "furnace": None,
            "unknown_n": unknown_n,
        } if profile == "phantom_farm"
            and _tbond in emblem_facts else None),
        "bond_fill": ({
            "capacity": getattr(board, "capacity", None),
            "owned": sorted({s.unit.name for s in
                             getattr(board, "slots", ()) or ()
                             if getattr(s, "unit", None)}),
            "worn": sum(
                (v.count(_tbond) if isinstance(v, list)
                 else 1 if v == _tbond else 0)
                for v in (getattr(state, "worn", None)
                          or {}).values()),
            "level": getattr(board, "level", None),
            "final_stage": _qe._is_final_stage(board),
            "members": _target_members(), "bond": _tbond,
            "need": _phantom_need(),
            "bonus": double_bond_bonus(
                getattr(state, "halo_double_bond_recipient",
                        None),
                [s.unit.name for s in field], _tbond),
        } if profile == "phantom_farm" else None),
    }


def shadow_gaps(board, state, frame=None, *, log=None):
    """prepare 轮顶影子调用：组装+派生+log，绝不消费。

    影子失败显式 log gaps_shadow_error 不暂停、不改决策
    （阶段 0 契约：只 log；派生错靠影子样本暴露）。"""
    try:
        inputs = build_gap_inputs(board, state, frame)
        return refresh_gaps(state, inputs, log=log)
    except Exception as exc:
        if log is not None:
            log("gaps_shadow_error", False,
                stage=getattr(board, "stage", None),
                error=repr(exc)[:200])
        return ()
