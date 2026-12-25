"""§253 星徽三规则纯判定（用户 2026-12-18 12:05 定，12:11 批准实施）。

①随便选择无特别强调好默认选星徽；②非需要星徽冶金炉刷新
直到需要；③有用佩戴：非成员佩戴视为成员补计数。
需要口径同 §249：profile 主羁绊第一、交叉二选。
"""

PROFILE_BONDS = {
    "qianxing": ("千星商会", "幻月游戏"),
    "phantom_wish": ("幻月游戏", "千星商会"),
    # §395 幻月刷羁绊：只认幻月星徽，其余全是冶金炉 fodder
    # §462 目标追踪：phantom_farm 需求羁绊=注册表当前目标
    # （bond_targets 单点），注册表未启用回退幻月。
    "phantom_farm": ("幻月游戏", "幻月游戏"),
}


def demand_bonds(profile):
    if profile == "phantom_farm":
        try:
            from custom.core.bond_targets import target_bond
            bond = target_bond()
        except Exception:
            bond = "幻月游戏"
        return (bond, bond)
    return PROFILE_BONDS.get(profile, PROFILE_BONDS["qianxing"])


def is_needed(bond, profile):
    """星徽羁绊是否需要（主或交叉二选）。"""
    return bond in demand_bonds(profile)


def demand_tier(bond, profile):
    primary, cross = demand_bonds(profile)
    return 2 if bond == primary else 1 if bond == cross else 0


def wear_gap(field_member_count, worn_count, thresholds, need=None):
    """补计数缺口：下一档阈值（或 need）-（场上成员+已佩戴）。

    已满最高档且无 need 返 0（不戴）；need 给定（如千星
    任务计数）按 need 算。"""
    current = field_member_count + worn_count
    if need is not None:
        return max(0, need - current)
    for threshold in thresholds or ():
        if current < threshold:
            return threshold - current
    return 0


def decide_emblem_needed(profile, facts):
    """§349 星徽秘典条件购买纯判定（用户定：只在需要星徽
    时才买）。facts: {羁绊: {field_members, worn, thresholds,
    need, wearer_candidates, inventory_count}}，事实由调用方
    在备战帧采集，本函数不读游戏状态（单一事实源口径：
    gap 复用 wear_gap，主羁绊 need=4 同佩戴系统）。

    需要 = 任一需求羁绊（主优先、交叉二选）同时满足：
    计数缺口 gap>0、有非成员可佩戴候选、背包无可直接
    佩戴的该羁绊星徽。事实缺失/为 None 返 (None,
    "unknown_facts", detail) 不猜，调用方暂停拿证据。"""
    demand = demand_bonds(profile)
    detail = {"profile": profile, "demand": list(demand), "bonds": {}}
    if not isinstance(facts, dict):
        return None, "unknown_facts", detail
    for bond in demand:
        fact = facts.get(bond)
        if not isinstance(fact, dict):
            detail["bonds"][bond] = {"unknown": True}
            return None, "unknown_facts", detail
        required = ("field_members", "worn", "wearer_candidates",
                    "inventory_count")
        if any(fact.get(k) is None for k in required):
            detail["bonds"][bond] = {"unknown": True, "fact": fact}
            return None, "unknown_facts", detail
        gap = wear_gap(fact["field_members"], fact["worn"],
                       fact.get("thresholds"), fact.get("need"))
        entry = {
            "field_members": fact["field_members"],
            "worn": fact["worn"],
            "thresholds": list(fact.get("thresholds") or ()),
            "need": fact.get("need"),
            "gap": gap,
            "wearer_candidates": list(fact["wearer_candidates"]),
            "inventory_count": fact["inventory_count"],
        }
        # §399 phantom need9 需多枚：背包已有幻月星徽但
        # gap 仍大于背包枚数时秘典仍需要（其余 profile
        # 保持背包有需求星徽先佩戴不买秘典口径）
        _inv_ok = (gap > fact["inventory_count"]
                   if profile == "phantom_farm"
                   else fact["inventory_count"] == 0)
        entry["needed"] = bool(
            gap > 0 and entry["wearer_candidates"] and _inv_ok)
        detail["bonds"][bond] = entry
        if entry["needed"]:
            detail["needed_bond"] = bond
            return True, "emblem_needed", detail
    return False, "emblem_not_needed", detail


def default_emblem_pick(options, profile="qianxing", bond_of=None):
    """随便选择默认星徽：选项含星徽（名以星徽结尾）时按
    需求档选；无星徽返 None。bond_of: 名->羁绊，缺省去后缀。"""
    emblems = [(i, o) for i, o in enumerate(options or [])
               if o and str(o).endswith("星徽")]
    if not emblems:
        return None
    def bond(name):
        return bond_of(name) if bond_of else str(name)[:-2]
    return max(emblems,
               key=lambda io: (demand_tier(bond(io[1]), profile),
                               -io[0]))[1]


DIAMONDS = ("红钻", "蓝钻")
# §462 星徽合成公式全表（§435 图鉴 52 公式核对）：红钻+简易
# =8 阵营星徽，蓝钻+简易=8 流派星徽；欢愉=垃圾袋无钻。
# 无公式：千星商会/黄金大饭店/云上五骁/少女乐队/治疗/守护。
EMBLEM_FORMULA = {
    "奇兽花园": ("红钻", "轮滑鞋"), "仙舟舰队": ("红钻", "折叠小刀"),
    "幻月游戏": ("红钻", "和平手枪"), "小小巨人": ("红钻", "幸运星"),
    "梦境交织": ("红钻", "生命之花"), "星核猎手": ("红钻", "量产型装甲"),
    "星间旅人": ("红钻", "以太钻头"), "开拓银轨": ("红钻", "光能电池"),
    "追击": ("蓝钻", "轮滑鞋"), "连击": ("蓝钻", "折叠小刀"),
    "反击": ("蓝钻", "和平手枪"), "群攻": ("蓝钻", "幸运星"),
    "召唤": ("蓝钻", "生命之花"), "持续伤害": ("蓝钻", "量产型装甲"),
    "击破": ("蓝钻", "以太钻头"), "能量": ("蓝钻", "光能电池"),
    "欢愉": (None, "垃圾袋"),
}
SYNTHABLE_EMBLEM_BASE = {b: base for b, (_d, base)
                         in EMBLEM_FORMULA.items()}
PISTOL_RESERVE = 3
BASE_RESERVE_CAP = 3  # §462 用户定：公式简易按 gap 上限 3


def synth_guard_reserved(profile, inventory_names, emblem_gap=None):
    """§440 需求星徽合成材料 guard（用户定）：需求星徽有
    合成公式时，钻/材料不参与随便合成，只走钻链。

    返 {name: 保留件数}。phantom 幻月公式红钻+手枪、
    上游蓝钻+炉升红钻：按缺口保留红/蓝钻，手枪保留
    max(缺口,3)（§428 保留口径）；缺口未知（None）按
    保留下限 3 算，缺口 0 不保留。非 phantom 需求羁绊
    有公式（基础件+钻）时保留基础件 1 + 钻 1（红优先）。
    无公式的需求羁绊（如千星商会）不保留。"""
    from collections import Counter
    have = Counter(inventory_names or ())
    reserved = Counter()
    for bond in dict.fromkeys(demand_bonds(profile)):
        base = SYNTHABLE_EMBLEM_BASE.get(bond)
        if not base:
            continue
        if profile == "phantom_farm":
            # §462 任意目标：公式钻+简易按 gap 保留，简易
            # 上限 3（用户定）；红钻目标另保留蓝钻（升红）。
            gap = BASE_RESERVE_CAP if emblem_gap is None \
                else emblem_gap
            if gap <= 0:
                continue
            diamond = EMBLEM_FORMULA.get(bond, (None, None))[0]
            caps = [(base, min(gap, BASE_RESERVE_CAP))]
            if diamond:
                caps.append((diamond, gap))
            if diamond == "红钻":
                caps.append(("蓝钻", gap))
            for name, cap in caps:
                reserved[name] = max(reserved[name],
                                     min(have.get(name, 0), cap))
        else:
            reserved[base] = max(reserved[base],
                                 min(have.get(base, 0), 1))
            for name in DIAMONDS:
                if have.get(name, 0):
                    reserved[name] = max(reserved[name], 1)
                    break
    return {n: c for n, c in reserved.items() if c > 0}


def decide_diamond_chain(inventory_names, furnace_present,
                         profile="phantom_farm", unknown_n=0,
                         emblem_gap=0):
    """§428/§462 钻链纯判定：目标星徽公式钻+简易→目标星徽
    第一；红钻目标时蓝钻+冶金炉（炉消耗）→红钻第二。
    无公式目标（守护/治疗等）钻链不激活。仅 phantom 且
    目标缺口>0；未知件在场不猜。"""
    names=list(inventory_names or ())
    bond=demand_bonds(profile)[0] if profile=="phantom_farm" else None
    diamond, base = EMBLEM_FORMULA.get(bond, (None, None))
    detail={"profile":profile,"emblem_gap":emblem_gap,"bond":bond,
            "diamond":diamond,"base":base,
            "red":names.count("红钻"),"blue":names.count("蓝钻"),
            "base_count":names.count(base) if base else 0,
            "pistols":names.count("和平手枪"),
            "furnace":bool(furnace_present)}
    if profile!="phantom_farm" or emblem_gap<=0 or not diamond:
        return None,"diamond_chain_inactive",detail
    if unknown_n:
        return None,"unknown_items",detail
    if names.count(diamond) and names.count(base):
        return {"action":"synthesize","names":[diamond,base],
                "product":bond+"星徽"},"diamond_base_to_target_emblem",detail
    if diamond=="红钻" and detail["blue"] and furnace_present:
        return {"action":"furnace_upgrade","names":["蓝钻"],
                "product":"红钻"},"blue_furnace_to_red",detail
    return None,"diamond_chain_no_material",detail


def decide_diamond_wealth(inventory_names, emblem_bonds, worn_bonds,
                          furnace_present, profile="qianxing",
                          unknown_n=0):
    """§333 用户令纯判定：需要的星徽不能合成+有多余星徽+
    没有冶金炉 → 两钻（红蓝/红红/蓝蓝）合成财富宝钻装备。

    inventory_names 背包确知名字多重集；emblem_bonds 背包星徽
    羁绊；worn_bonds 已佩戴。任一不成立返 (False, reason, {})：
    有炉先冶金炉刷多余星徽；需要的星徽已在包/已戴先佩戴；
    需要的星徽可由基础装备+钻合成且材料齐不挪钻；未知件
    在场不猜（可能是需要的星徽/钻）；无多余星徽不触发；
    钻少于 2 不合成。成立返钻名对（红蓝优先序稳定）。"""
    names = list(inventory_names or ())
    bonds = list(emblem_bonds or ())
    worn = list(worn_bonds or ())
    demand = demand_bonds(profile)
    surplus = [b for b in bonds if not is_needed(b, profile)]
    diamonds = [n for n in names if n in DIAMONDS]
    detail = {"demand": list(demand), "surplus_emblems": surplus,
              "diamonds": diamonds, "furnace": bool(furnace_present)}
    if unknown_n:
        return False, "unknown_items", detail
    # §428/§462 宝钻降级：目标星徽有钻公式时钻先走星徽
    # 链；无公式目标（守护等）钻可合财富宝钻。
    if profile == "phantom_farm" and diamonds and \
            EMBLEM_FORMULA.get(demand[0], (None, None))[0]:
        return False, "diamond_chain_first", detail
    if furnace_present:
        return False, "furnace_reroll_first", detail
    if not surplus:
        return False, "no_surplus_emblem", detail
    if any(b in demand for b in bonds + worn):
        return False, "needed_emblem_present", detail
    # §440 guard：需求星徽有合成公式时钻不挪作宝钻，
    # 哪怕基础材料还没到手（材料可后得，钻更难获得）。
    for bond in demand:
        base = SYNTHABLE_EMBLEM_BASE.get(bond)
        if base and diamonds:
            detail["synthable_needed"] = bond
            detail["synthable_base"] = base
            detail["synth_guard"] = synth_guard_reserved(
                profile, names)
            return False, "needed_emblem_synthable", detail
    if len(diamonds) < 2:
        return False, "diamonds_lt2", detail
    pair = tuple(sorted(diamonds, key=DIAMONDS.index)[:2])
    detail["pair"] = list(pair)
    detail["product"] = "财富宝钻"
    return True, "diamond_pair_to_wealth_gem", detail


def material_demands(profile, emblem_gap, inventory_names,
                     furnace_present=None):
    """§431/§462 全局材料需求递归派生（用户定）：目标星徽
    能合成则合成材料提升为全局需求，一切随便选择面统一
    读它排序。任意目标参数化：公式钻+简易 tier0（简易
    按 gap 上限 3，用户 2026-12-21 定）；红钻目标上游
    蓝钻+冶金炉 tier1；fodder 基础件 tier2（合成非目标
    星徽喂炉刷目标）。无公式目标：随机星徽来源靠冶金炉
    刷，冶金炉 tier1、fodder 基础件 tier2。库存已满足
    不产需求。非 phantom/无缺口返 []。"""
    if profile != "phantom_farm" or not emblem_gap or emblem_gap <= 0:
        return []
    names = list(inventory_names or ())
    from collections import Counter
    have = Counter(names)
    bond = demand_bonds(profile)[0]
    diamond, base = EMBLEM_FORMULA.get(bond, (None, None))
    out = []
    if diamond and base:
        convertible = have.get("蓝钻", 0) if diamond == "红钻" else 0
        diamond_need = max(0, emblem_gap - have.get(diamond, 0)
                           - convertible)
        if diamond_need:
            out.append({"name": diamond, "tier": 0,
                        "need": diamond_need,
                        "have": have.get(diamond, 0),
                        "why": f"{bond}星徽合成直接材料"})
        base_need = max(0, min(emblem_gap, BASE_RESERVE_CAP)
                        - have.get(base, 0))
        if base_need:
            out.append({"name": base, "tier": 0,
                        "need": base_need,
                        "have": have.get(base, 0),
                        "why": f"{bond}星徽合成直接材料/gap上限3"})
        if diamond == "红钻" and diamond_need:
            out.append({"name": "蓝钻", "tier": 1,
                        "need": diamond_need,
                        "have": have.get("蓝钻", 0),
                        "why": "蓝钻+冶金炉升红钻"})
        if diamond == "红钻" and have.get("蓝钻", 0) \
                and not furnace_present:
            out.append({"name": "冶金炉", "tier": 1,
                        "need": have.get("蓝钻", 0), "have": 0,
                        "why": "蓝钻升红钻消耗炉"})
    elif not furnace_present:
        out.append({"name": "冶金炉", "tier": 1, "need": 1,
                    "have": 0,
                    "why": f"{bond}星徽无公式,冶金炉刷非目标星徽"})
    # fodder 基础件：钻+基础=非目标星徽喂冶金炉刷目标徽
    for other, (_d, other_base) in EMBLEM_FORMULA.items():
        if other == bond or other_base == base:
            continue
        if have.get(other_base, 0) == 0:
            out.append({"name": other_base, "tier": 2, "need": 1,
                        "have": 0,
                        "why": f"钻+{other_base}={other}星徽fodder"})
    return out

def demand_rank(option, demands):
    """选项在全局需求中的档位：命中返 -tier（越大越优先），
    未命中返 None。随便选择面统一用它压过瞎选首项。"""
    for d in demands or ():
        if d.get("name") == option:
            return -int(d.get("tier", 9))
    return None
