"""§450 星徽子系统计划器（用户 2026-12-21 批准重构）。

旧形态：佩戴/冶金炉/买新人/部署保留/卖出豁免散落在
hooks/prepare/shop/deploy/sell 多处，靠 emblem_wearer_needed /
emblem_wearer_intended flag 与 stage_once 串联，同一物理星徽
被 scan 模板与 inventory 点读两路双计（2-7 实锤：gap=2、
needed_in_bag 双计成 2、连击星徽+冶金炉在场不转；intended
被覆盖后前一新人被卖；买前台新人进不了空后台）。

新形态三件套，全部纯函数、无全局、无 log：
1. merge_inventory：单一物品事实层。inventory 物理槽位为
   主体，scan_emblems 模板证据按坐标就近合并到同一槽位，
   不再各自计数；scan 独有坐标自成一件；证据冲突显式标记。
2. plan_emblem：纯计划器。输入一份事实（board 摘要/统一
   inventory/worn/商店 offers/区位表），输出 tagged union
   计划一种。计划每轮从事实重算，不保存会过期/被覆盖的
   intended flag。
3. 消费者（佩戴执行/冶金炉/商店买新人/部署保留/卖出豁免/
   买经验/开战门）只读同一计划，不再各判各的。

计划 kind：
  satisfied            计数无缺口且包内无需求星徽（§453：
                       神迹使阿哈入羁绊、其星徽掉回背包时
                       gap 仍 0，旧口径 satisfied 放行开战，
                       用户令没装备完不开战，包内有需求星徽
                       必须继续走佩戴计划）
  none                 有缺口但背包无需求星徽、无可刷 spare
  wear_now             场上非成员直接佩戴
  unwear_bench         佩戴者在备战席，先拆回背包
  deploy_then_wear     备战席候选可部署（区位匹配可行）后佩戴
  level_then_deploy_wear 买经验扩人口后备战候选可部署佩戴
  buy_then_deploy_wear 商店新人区位兼容、买后可部署佩戴
  reroll_spare         冶金炉重铸 spare 星徽后重算
  deferred             §491 暂时不可行延后：佩戴有具体
                       未来路径（买经验扩人口后备战候选
                       可部署 / 商店新人区位可行）但当前
                       金币不可负担，无净收益硬拦只会停
                       局；开战门记 log 放行，计划每轮
                       重算，金够/升级腾位后自动转
                       level/buy/wear 闭环。未知件/证据
                       冲突/区位真不可达不进延后。
  blocked              闭环不了，reason+evidence 给暂停报告
"""

from dataclasses import dataclass, field as _dc_field

from custom.core.emblem_demand import is_needed, wear_gap

POSITION_ZONES = {"前台": ("front",), "后台": ("back",),
                  "前后台": ("front", "back")}


@dataclass(frozen=True)
class ItemFact:
    point: tuple
    name: object = None        # 确知名或 None
    kind: str = "unknown"      # emblem/emblem_unknown/装备类/unknown
    bond: object = None        # 星徽羁绊或 None
    sources: tuple = ()        # 证据来源（inventory/scan）
    conflict: bool = False     # 两路证据羁绊不一致


@dataclass(frozen=True)
class EmblemPlan:
    kind: str
    bond: str
    gap: int = 0
    needed_in_bag: int = 0
    wearer: object = None
    emblem_point: object = None
    spare_point: object = None
    spare_bond: object = None
    offer_name: object = None
    offer_cost: object = None
    target_zone: object = None
    victim: object = None      # 满编换人时的 outgoing 名
    reason: object = None
    stale_wearers: tuple = ()
    evidence: dict = _dc_field(default_factory=dict)

    def to_dict(self):
        return {
            "kind": self.kind, "bond": self.bond, "gap": self.gap,
            "needed_in_bag": self.needed_in_bag,
            "wearer": self.wearer,
            "emblem_point": (list(self.emblem_point)
                             if self.emblem_point else None),
            "spare_point": (list(self.spare_point)
                            if self.spare_point else None),
            "spare_bond": self.spare_bond,
            "offer_name": self.offer_name,
            "offer_cost": self.offer_cost,
            "target_zone": self.target_zone,
            "victim": self.victim, "reason": self.reason,
            "stale_wearers": list(self.stale_wearers),
            "evidence": self.evidence,
        }

    @property
    def participants(self):
        """计划参与者名集：部署保留/卖出豁免单点读这里。"""
        names = set()
        if self.wearer:
            names.add(self.wearer)
        return names


def battle_blocked(plan):
    """§453/§491 开战门判定单点：需求星徽在包或计划
    blocked 即拦（没装备完不开战）；deferred 暂时不可行
    延后放行（只差金币、未来路径已验，每轮重算）；
    satisfied/none 放行。"""
    if plan is None:
        return False
    if plan.kind == "deferred":
        return False
    return plan.needed_in_bag > 0 or plan.kind == "blocked"


def _dist2(a, b):
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2


def merge_inventory(scan_identified, inv_items, scan_unknown=(),
                    tol=36):
    """单一物品事实：inv 物理槽位 + scan 证据就近合并。

    scan_identified: {point: bond}；inv_items: [(point,name,kind)]；
    scan_unknown: scan 未识别坐标（星徽样未知件）。
    同一物理件只产一件 ItemFact，计数从此单点派生。
    """
    items = []
    for point, name, kind in inv_items or ():
        bond = None
        if name and str(name).endswith("星徽"):
            bond = str(name)[:-2]
            kind = "emblem"
        items.append({"point": tuple(point), "name": name,
                      "kind": kind or "unknown", "bond": bond,
                      "sources": ["inventory"], "conflict": False})
    # scan 证据按距离升序贪心配对，每件证据只用一次
    pairs = []
    for spoint, sbond in (scan_identified or {}).items():
        for i, item in enumerate(items):
            d = _dist2(tuple(spoint), item["point"])
            if d <= tol * tol:
                pairs.append((d, tuple(spoint), sbond, i))
    pairs.sort()
    used_scan, used_item = set(), set()
    for _d, spoint, sbond, i in pairs:
        if spoint in used_scan or i in used_item:
            continue
        used_scan.add(spoint)
        used_item.add(i)
        item = items[i]
        item["sources"].append("scan")
        if item["bond"] is None:
            item["bond"] = sbond
            if item["kind"] == "unknown":
                item["kind"] = "emblem"
        elif item["bond"] != sbond:
            item["conflict"] = True
    for spoint, sbond in (scan_identified or {}).items():
        if tuple(spoint) not in used_scan:
            items.append({"point": tuple(spoint), "name": None,
                          "kind": "emblem", "bond": sbond,
                          "sources": ["scan"], "conflict": False})
    for upoint in scan_unknown or ():
        upoint = tuple(upoint)
        if any(_dist2(upoint, it["point"]) <= tol * tol
               for it in items):
            continue  # 与 inv 槽位同一件，身份以 inv 为准
        items.append({"point": upoint, "name": None,
                      "kind": "emblem_unknown", "bond": None,
                      "sources": ["scan"], "conflict": False})
    return [ItemFact(point=it["point"], name=it["name"],
                     kind=it["kind"], bond=it["bond"],
                     sources=tuple(it["sources"]),
                     conflict=it["conflict"]) for it in items]


def _matching(candidate_zones, field_units, cells, capacity,
              zones_of, members, no_victim=()):
    """候选+场上全员到场格的二分匹配；满编可换下一名
    非成员非佩戴者非豁免非 protected 在场者。返
    (target_zone, victim) 或 None。protected/豁免者固定
    原区、不作 victim；§507 本羁绊佩戴者不作 victim——
    换下唯一佩戴者再给候选戴同徽净计数零，计划看似
    deploy_then_wear 实则永不闭环（1-9 花火换星期日）。"""
    def unit_zones(u):
        if u.get("protected") or u.get("exempt"):
            return (u["zone"],)
        return tuple(zones_of.get(u["name"], (u["zone"],)))

    def feasible(units):
        # units[0] 是候选，其余场上；Kuhn 增广
        match_of = {}  # cell idx -> unit idx

        def augment(ui, seen):
            for ci, zone in enumerate(cells):
                if zone not in units[ui][1] or ci in seen:
                    continue
                seen.add(ci)
                if ci not in match_of or augment(match_of[ci], seen):
                    match_of[ci] = ui
                    return True
            return False

        for ui in range(len(units)):
            if not augment(ui, set()):
                return None
        cand_cell = next(ci for ci, ui in match_of.items()
                         if ui == 0)
        return cells[cand_cell]

    cand = ("__candidate__", tuple(candidate_zones))
    field = [(u["name"], unit_zones(u)) for u in field_units]
    if len(field_units) + 1 <= capacity:
        zone = feasible([cand] + field)
        return (zone, None) if zone else None
    for i, u in enumerate(field_units):
        if u["name"] in members or u["name"] in no_victim \
                or u.get("exempt") or u.get("protected"):
            continue
        rest = field[:i] + field[i + 1:]
        zone = feasible([cand] + rest)
        if zone:
            return zone, u["name"]
    return None


def plan_emblem(facts):
    """纯计划器。facts 字段见模块 docstring；缺字段按空/
    None 处理不猜（区位未知=不可部署、金未知=买不起）。"""
    profile = facts.get("profile") or "qianxing"
    bond = facts["bond"]
    members = set(facts.get("members") or ())
    field_units = list(facts.get("field") or ())
    bench_units = list(facts.get("bench") or ())
    capacity = facts.get("capacity")
    cells = list(facts.get("cells") or ())
    items = list(facts.get("items") or ())
    worn = facts.get("worn") or {}
    zones_of = facts.get("zones_of") or {}
    elation = set(facts.get("elation") or ())
    gold = facts.get("gold")

    field_names = {u["name"] for u in field_units}
    bench_names = {u["name"] for u in bench_units}
    field_members = sum(1 for u in field_units
                        if u["name"] in members)
    wearers = [n for n, bs in worn.items() if bond in (bs or ())]
    field_wearers = [n for n in wearers if n in field_names]
    bench_wearers = [n for n in wearers if n in bench_names]
    absent_wearers = [n for n in wearers
                      if n not in field_names
                      and n not in bench_names]

    needed_items = [it for it in items if it.bond == bond]
    needed_in_bag = len(needed_items)
    spare_items = [it for it in items
                   if it.bond and not is_needed(it.bond, profile)]
    unknown_items = [it for it in items
                     if it.kind == "emblem_unknown"]
    conflicts = [it for it in items if it.conflict]

    # 有效佩戴只算场上：备战席佩戴不计数、离场记账陈旧。
    gap = wear_gap(field_members, len(field_wearers),
                   facts.get("thresholds"), facts.get("need"))
    evidence = {
        "field": [u["name"] for u in field_units],
        "bench": [u["name"] for u in bench_units],
        "capacity": capacity, "gold": gold,
        "level": facts.get("level"),
        "exp_price": facts.get("exp_price"),
        "field_members": field_members,
        "field_wearers": field_wearers,
        "bench_wearers": bench_wearers,
        "absent_wearers": absent_wearers,
        "spare": [it.bond for it in spare_items],
        "furnace": bool(facts.get("furnace")),
        "unknown_emblems": len(unknown_items),
    }
    base = dict(bond=bond, gap=gap, needed_in_bag=needed_in_bag,
                evidence=evidence)
    if gap <= 0 and not needed_in_bag:
        return EmblemPlan(kind="satisfied", **base)
    # §453 gap<=0 但需求星徽在包：不 satisfied，落入下方
    # 佩戴计划（wear/deploy/level/buy/blocked），开战门据此
    # 拦下未装备完的开战。
    if conflicts:
        return EmblemPlan(
            kind="blocked", reason="evidence_conflict",
            evidence={**evidence,
                      "conflicts": [[list(it.point), it.name,
                                     it.bond] for it in conflicts]},
            **{k: v for k, v in base.items()
               if k != "evidence"})
    stale = tuple(absent_wearers) if needed_in_bag else ()
    if bench_wearers and not needed_in_bag:
        return EmblemPlan(kind="unwear_bench",
                          wearer=bench_wearers[0],
                          stale_wearers=stale, **base)
    if absent_wearers and not needed_in_bag and not bench_wearers:
        return EmblemPlan(kind="blocked",
                          reason="wearer_not_found",
                          wearer=absent_wearers[0], **base)

    def cand_key(u):
        return (0 if u["name"] in elation else 1,
                u.get("equipment") or 0, u["name"])

    def is_candidate(u):
        # §450：阿哈可佩戴（wear_exempt 只排伙伴）；已佩戴本羁绊
        # 星徽者不可重复装备，成员本就不计候选。
        return not u.get("wear_exempt", u.get("exempt")) \
            and u["name"] not in members \
            and u["name"] not in wearers

    reroll = None
    if gap > needed_in_bag and spare_items and facts.get("furnace"):
        spare = spare_items[0]
        reroll = EmblemPlan(kind="reroll_spare",
                            spare_point=spare.point,
                            spare_bond=spare.bond,
                            stale_wearers=stale, **base)

    if needed_in_bag:
        emblem_point = needed_items[0].point
        field_cand = sorted(
            (u for u in field_units if is_candidate(u)),
            key=cand_key)
        if field_cand:
            return EmblemPlan(kind="wear_now",
                              wearer=field_cand[0]["name"],
                              emblem_point=emblem_point,
                              stale_wearers=stale, **base)
        bench_cand = sorted(
            (u for u in bench_units
             if is_candidate(u) and u["name"] not in field_names),
            key=cand_key)
        if capacity is not None and cells:
            for u in bench_cand:
                zones = zones_of.get(u["name"])
                if not zones:
                    continue
                hit = _matching(zones, field_units, cells,
                                capacity, zones_of, members,
                                no_victim=wearers)
                if hit:
                    zone, victim = hit
                    return EmblemPlan(
                        kind="deploy_then_wear", wearer=u["name"],
                        emblem_point=emblem_point,
                        target_zone=zone, victim=victim,
                        stale_wearers=stale, **base)
        if reroll is not None:
            return reroll
        # 买经验扩人口：备战候选 +1 人口后区位可行才成立。
        # §491 先算区位可行性再验金币可负担：可行但金不够
        # 是暂时不可行（deferred 延后），不是 blocked 暂停；
        # exp_price/gold/level 任一未知不能证明不可负担，
        # 不进延后（感知欠账仍 blocked 拿证据）。
        exp_price = facts.get("exp_price")
        level = facts.get("level")
        level_hit = None
        if capacity is not None and cells and bench_cand \
                and len(field_units) < len(cells):
            for u in bench_cand:
                zones = zones_of.get(u["name"])
                if not zones:
                    continue
                hit = _matching(zones, field_units, cells,
                                capacity + 1, zones_of, members,
                                no_victim=wearers)
                if hit:
                    level_hit = (u, hit)
                    break
        if level_hit is not None \
                and exp_price is not None and gold is not None \
                and gold >= exp_price \
                and (level is None or level < 10):
            u, (zone, victim) = level_hit
            return EmblemPlan(
                kind="level_then_deploy_wear",
                wearer=u["name"],
                emblem_point=emblem_point,
                target_zone=zone, victim=victim,
                stale_wearers=stale, **base)
        # 商店新人：区位兼容由计划生成时验证，不买完才发现
        offers = [o for o in (facts.get("offers") or ())
                  if not o.get("owned")
                  and o.get("name") not in members
                  and zones_of.get(o.get("name"))]
        bench_empty = facts.get("bench_empty")
        buy_unaffordable = None
        if offers and capacity is not None and cells \
                and bench_empty:
            feasible = []
            for o in offers:
                hit = _matching(zones_of[o["name"]], field_units,
                                cells, capacity, zones_of, members,
                                no_victim=wearers)
                if hit and o.get("cost") is not None \
                        and gold is not None and gold >= o["cost"]:
                    feasible.append((o["cost"], o["name"], o, hit))
                elif hit and o.get("cost") is not None \
                        and gold is not None and gold < o["cost"]:
                    buy_unaffordable = buy_unaffordable or (
                        o["cost"], o["name"], o, hit)
                    if o["cost"] < buy_unaffordable[0]:
                        buy_unaffordable = (
                            o["cost"], o["name"], o, hit)
            if feasible:
                feasible.sort(key=lambda t: (t[0], t[1]))
                _cost, _name, offer, (zone, victim) = feasible[0]
                return EmblemPlan(
                    kind="buy_then_deploy_wear",
                    wearer=offer["name"], emblem_point=emblem_point,
                    offer_name=offer["name"],
                    offer_cost=offer["cost"], target_zone=zone,
                    victim=victim, stale_wearers=stale, **base)
        if unknown_items:
            return EmblemPlan(kind="blocked",
                              reason="unknown_items",
                              stale_wearers=stale, **base)
        # §491 延后态：具体未来路径已验（区位可行）只差
        # 金币，当前换人净计数不变/无净收益，开战门放行
        # 记 log；每轮重算，金够后自动转 level/buy 闭环。
        if level_hit is not None \
                and exp_price is not None and gold is not None \
                and gold < exp_price \
                and level is not None and level < 10:
            u, (zone, victim) = level_hit
            return EmblemPlan(
                kind="deferred", reason="level_unaffordable",
                wearer=u["name"], emblem_point=emblem_point,
                target_zone=zone, victim=victim,
                stale_wearers=stale, **base)
        if buy_unaffordable is not None:
            _cost, _name, offer, (zone, victim) = buy_unaffordable
            return EmblemPlan(
                kind="deferred", reason="no_gold_for_wearer",
                wearer=offer["name"], emblem_point=emblem_point,
                offer_name=offer["name"],
                offer_cost=offer["cost"], target_zone=zone,
                victim=victim, stale_wearers=stale, **base)
        reason = "no_wearer"
        if bench_cand or offers:
            reason = "zone_unreachable"
        if offers and gold is not None and all(
                (o.get("cost") or 0) > gold for o in offers):
            reason = "no_gold_for_wearer"
        return EmblemPlan(kind="blocked", reason=reason,
                          stale_wearers=stale, **base)

    if reroll is not None:
        return reroll
    if unknown_items:
        return EmblemPlan(kind="blocked", reason="unknown_items",
                          **base)
    return EmblemPlan(kind="none", **base)
