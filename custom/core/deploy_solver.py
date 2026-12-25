"""§214 目标阵容求解器：消灭部署瀑布分支的单一决策点。

旧部署是八段分支各自决策、靠先后顺序拼优先级（撤多余生存 /
生存顶替 / 同名互换 / rank 填空位 / 猫强制 / 高优先级换人 /
终局换人 / 终局硬换），段间无共同势函数，两段可互相撤销合成
横跳环（2026-12-16 长夜月×托帕实锤）。本求解器先算唯一目标集
（拥有池 + policy + capacity 的确定函数），再把当前场面与目标
的差翻译成一步移动；每步使 |incoming|+|outgoing| 严格减小，
横跳构造上不可能。生存上限、rank、终局名单全部是 policy
输入数据，不再各拥一条分支（§520 猫/持币者 policy 字段已删）。

纯函数：不读全局、不写 log，事件以返回值带出。移动合法性经
policy 回调（can_deploy_to/can_move/empty_of/stronger_bench_copy，
适配器传 upstream 版），本文件不 import 策略模块。
"""

from dataclasses import dataclass, field as _dc_field

from custom.core.move_rules import AHA_NAMES, PARTNER_NAMES


@dataclass(frozen=True)
class DeployPolicy:
    rank_of: object            # name -> int（策略 _deploy_rank 闭包）
    sustain_names: frozenset
    sustain_cap: object        # int 或 None（终局不限）
    final_roster: frozenset
    core_names: frozenset
    final: bool
    capacity: int
    can_deploy_to: object      # (unit, zone) -> bool
    can_move: object           # (src, tgt, replacing_same_name=False)
    empty_of: object           # slot -> 空位标记（upstream.empty）
    stronger_bench_copy: object  # field_slot -> bench_slot | None
    stars_of: object           # unit -> int
    # §214 bond_farm 同批迁移的接口字段（elation 基座用默认值）：
    group_names: frozenset = frozenset()   # 羁绊成员集
    group_cap: object = None   # 非终局目标内 group 上限（need-星徽）
    fill_max_rank: int = 5     # 备战填空位 rank 门槛
    swap_max_rank: int = 4     # 备战挤在场 rank 门槛
    swap_only_final: bool = False  # bond 非终局不换人（B5）
    # §231 羁绊档位组：(成员集, 阈值元组, 最低星级)。档位增益
    # 进目标函数——满编时备战者凑档可挤同 rank 在场者。
    bond_groups: tuple = ()
    field_max_rank: int = 99  # §415 在场 rank 上限（phantom 其余撤下卖）


def _sustain_keep_key(policy, slot):
    """§68 生存保留序：真珠 > 风堇 > 其余，同档星级高优先。"""
    name = slot.unit.name
    if name == "真珠":
        tier = 0
    elif name == "风堇":
        tier = 1
    else:
        tier = 2
    return (tier, -policy.stars_of(slot.unit))


def _representatives(board, policy):
    """同名只选一张代表卡参与目标选择，其余副本不进目标。

    stronger_bench_copy（高星且装备保全）才换代表，核心
    只许升级由此保证；平局选场上。伙伴备战副本不可移动
    不作候选。"""
    field = [s for s in board.field if s.unit]
    bench = [s for s in board.slots
             if s.zone == "bench" and s.unit and not s.blocked]
    by_name = {}
    for s in field:
        by_name.setdefault(s.unit.name, {"field": [], "bench": []})
        by_name[s.unit.name]["field"].append(s)
    for s in bench:
        by_name.setdefault(s.unit.name, {"field": [], "bench": []})
        by_name[s.unit.name]["bench"].append(s)
    reps = []
    for name, group in by_name.items():
        f, b = group["field"], group["bench"]
        if name in PARTNER_NAMES and not f:
            continue
        if f:
            incoming = policy.stronger_bench_copy(f[0])
            if incoming is not None:
                reps.append(incoming)
            else:
                reps.append(f[0])
            continue
        reps.append(max(b, key=lambda s: (
            policy.stars_of(s.unit),
            s.unit.equipment if s.unit.equipment is not None else -1)))
    return reps


def _protected(policy, slot):
    """物理下不来或下场被既有规则禁止的在场者，先占目标名额。"""
    name = slot.unit.name
    if slot.zone == "bench":
        return False
    if name in PARTNER_NAMES or name in AHA_NAMES:
        return True
    if slot.blocked or getattr(slot.unit, "has_halo", False):
        return True
    return False


def _order_key(policy, slot):
    """全序键（小优先）：终局名单 > rank > 生存 keep 序 >
    在场加成（同档保在场者，迟滞）> 星级 > 名字。

    终局名单优先于 rank 是终局硬换的等价表达：成员 rank 4 可
    挤掉核心 rank 0；非终局 final_roster 只是 rank 4 的来源
    之一，不额外加权。"""
    name = slot.unit.name
    final_tier = 0
    if policy.final and name not in policy.final_roster:
        final_tier = 1
    keep = (_sustain_keep_key(policy, slot)
            if name in policy.sustain_names else (0, 0))
    on_field = 0 if slot.zone in ("front", "back") else 1
    return (final_tier, policy.rank_of(name), keep, on_field,
            -policy.stars_of(slot.unit), name)


def _zones_for(policy, slot):
    if slot.zone in ("front", "back"):
        # §445 在场者不固定原区：前后台皆可的灵活成员可换区
        # 给只站一区的备战者让位（1-9 花火只站前台、前台满
        # 4 人含 3 名灵活幻月成员、后台空位、容量 7 却上不
        # 去实锤）。protected（持币/伙伴/阿哈/光环）不挪。
        if _protected(policy, slot):
            return (slot.zone,)
        zones = [z for z in ("front", "back")
                 if policy.can_deploy_to(slot.unit, z)]
        if slot.zone not in zones:
            zones.append(slot.zone)
        return tuple(zones)
    zones = [z for z in ("front", "back")
             if policy.can_deploy_to(slot.unit, z)]
    if slot.unit.name in AHA_NAMES:
        zones = [z for z in zones if z == "front"]
    return tuple(zones)


def _matching_feasible(board, policy, target):
    """目标集到场上格的二分匹配可行性（区资格 + 锁定格占用）。

    §445 在场代表不固定原格：灵活成员可换区让位，目标集
    全员一起匹配到场上格（占用格 + 按区截取的空位）。"""
    # §225 native Board.field 只含已占用格（currency_wars_strategy
    # Board.field property），空场位不在其中；匹配必须用 slots
    # 全部前/后台格，否则场上空时 free=[]、备战代表全被拒、
    # 部署恒空（2026-12-17 1-1 静默循环实锤）。test stub 的
    # field 曾给全部场格，掩盖了语义差。
    field_slots = [s for s in board.slots
                   if s.zone in ("front", "back") and not s.blocked]
    # §231 空场位只按剩余人口计：满编时空后台格不是可进位，
    # 备战者只能匹配 outgoing 腾出的格（否则后台爻光会被判
    # 可换前台知更鸟，移动生成才发现区不兼容）。
    # §418 空位须按区各取 _empty_seats 个：slots 前台在前，
    # 全局切片 [:seats] 被空前台格吃光，后台备战者（1-1
    # cap4 used2 bench 真珠 rank0）无格可匹配被目标排除，
    # 求解空转、守门 has_deployable 说有棋，prepare 失败
    # 循环暂停。按区取不放宽满编（seats=0 两区皆空）。
    _used = sum(1 for s in field_slots if s.unit)
    _empty_seats = max(0, policy.capacity - _used)
    # §445 占用格全进匹配池：在场目标成员可换到 outgoing
    # 腾出的格或空位，备战者进其让出的格。
    free = [s for s in field_slots if s.unit]
    for _zone in ("front", "back"):
        free += [s for s in field_slots
                 if not s.unit and s.zone == _zone][:_empty_seats]
    bench_reps = list(target)
    # Kuhn 增广路：备战代表 -> 可进格
    match_of = {}

    def augment(rep, seen):
        for cell in free:
            if cell.zone not in _zones_for(policy, rep):
                continue
            if id(cell) in seen:
                continue
            seen.add(id(cell))
            if id(cell) not in match_of or augment(match_of[id(cell)],
                                                   seen):
                match_of[id(cell)] = rep
                return True
        return False

    return all(augment(rep, set()) for rep in bench_reps)


def solve_deployment(board, policy):
    """返回 (move_tuple, events)。move 形态与旧瀑布一致：
    () / ((src, tgt),) / ((out, spare), (in, empty(out)))。"""
    events = []
    reps = _representatives(board, policy)
    field = [s for s in board.field if s.unit]
    spare = next((s for s in board.slots
                  if s.zone == "bench" and not s.unit), None)

    protected = [s for s in reps if _protected(policy, s)]
    target = list(protected)
    target_ids = {id(s) for s in target}
    sustain_in = sum(1 for s in target
                     if s.unit.name in policy.sustain_names)
    if len(target) > policy.capacity or (
            policy.sustain_cap is not None
            and sustain_in > policy.sustain_cap):
        events.append(("deploy_target_protected_overflow", {
            "protected": [s.unit.name for s in protected],
            "capacity": policy.capacity}))

    rest = sorted((s for s in reps if id(s) not in target_ids),
                  key=lambda s: _order_key(policy, s))
    group_in = sum(1 for s in target
                   if s.unit.name in policy.group_names)
    empty_seats = max(0, policy.capacity - len(field))
    incoming_in = sum(1 for s in target if s.zone == "bench")
    for slot in rest:
        if slot.zone in ("front", "back") and \
                policy.rank_of(slot.unit.name) > policy.field_max_rank:
            continue  # §415 在场垃圾不进目标，outgoing 撤下卖
        if len(target) >= policy.capacity:
            break
        if policy.sustain_cap is not None \
                and slot.unit.name in policy.sustain_names \
                and sustain_in >= policy.sustain_cap:
            continue
        if slot.zone == "bench":
            r = policy.rank_of(slot.unit.name)
            if r > policy.fill_max_rank:
                continue
            # group_cap 只挡新增（备战成员），在场超 need 不撤。
            if policy.group_cap is not None \
                    and slot.unit.name in policy.group_names \
                    and group_in >= policy.group_cap:
                continue
            # 无空位时备战者进目标即挤在场者：须过换人门
            # （rank 门槛 + bond 非终局不换人）。
            swap_allowed = r <= policy.swap_max_rank and (
                policy.final or not policy.swap_only_final)
            if incoming_in >= empty_seats and not swap_allowed:
                continue
        if not _matching_feasible(board, policy, target + [slot]):
            continue
        target.append(slot)
        target_ids.add(id(slot))
        if slot.unit.name in policy.sustain_names:
            sustain_in += 1
        if slot.unit.name in policy.group_names:
            group_in += 1
        if slot.zone == "bench":
            incoming_in += 1

    # §231 羁绊档位换位：贪心 rank 目标选完后，评估备战代表
    # 换下在场者带来的档位净增益（2026-12-17 3-1 花火在备战、
    # 欢愉 2/3，rank 同档迟滞保在场知更鸟，花火永远上不去）。
    # 净增益 >0 才换；持币/伙伴/阿哈/光环等 protected 不作
    # victim，核心 rank 更优者不作 victim，唯一生存不换下。
    def _tiers(slots):
        total = 0
        for names, thresholds, min_stars in policy.bond_groups:
            n = sum(1 for x in slots if x.unit.name in names
                    and policy.stars_of(x.unit) >= min_stars)
            total += sum(1 for t in thresholds if n >= t)
        return total

    if policy.bond_groups and len(target) >= policy.capacity:
        improved = True
        while improved:
            improved = False
            base = _tiers(target)
            best = None
            for cand in reps:
                if id(cand) in target_ids or cand.zone != "bench":
                    continue
                if policy.rank_of(cand.unit.name) > policy.swap_max_rank:
                    continue
                for victim in list(target):
                    if victim.zone == "bench" or _protected(policy, victim):
                        continue
                    if policy.rank_of(victim.unit.name) < \
                            policy.rank_of(cand.unit.name):
                        continue
                    if policy.sustain_cap is not None \
                            and victim.unit.name in policy.sustain_names \
                            and cand.unit.name not in policy.sustain_names \
                            and sum(1 for x in target
                                    if x.unit.name in policy.sustain_names) \
                            <= policy.sustain_cap:
                        continue
                    trial = [x for x in target if x is not victim] + [cand]
                    if not _matching_feasible(board, policy, trial):
                        continue
                    delta = _tiers(trial) - base
                    if delta <= 0:
                        continue
                    key = (delta, _order_key(policy, victim),
                           tuple(-v if isinstance(v, (int, float)) else 0
                                 for v in _order_key(policy, cand)[:2]))
                    if best is None or key > best[0]:
                        best = (key, cand, victim, delta)
            if best is not None:
                _, cand, victim, delta = best
                target = [x for x in target if x is not victim] + [cand]
                target_ids.discard(id(victim))
                target_ids.add(id(cand))
                events.append(("deploy_bond_swap", {
                    "incoming": cand.unit.name,
                    "outgoing": victim.unit.name,
                    "tier_delta": delta}))
                improved = True

    incoming = sorted((s for s in target if s.zone == "bench"),
                      key=lambda s: _order_key(policy, s))
    outgoing = sorted((s for s in field if id(s) not in target_ids),
                      key=lambda s: _order_key(policy, s), reverse=True)

    if policy.final:
        stuck = [s.unit.name for s in board.slots
                 if s.zone == "bench" and s.unit
                 and s.unit.name in policy.final_roster
                 and s.unit.name not in {f.unit.name for f in field}]
        if stuck:
            events.append(("final-member-stuck",
                           {"members_on_bench": stuck}))

    empty_field = [s for s in board.slots
                   if s.zone in ("front", "back")
                   and not s.unit and not s.blocked]
    # 填空位：incoming 最高优先者进空场位（front 优先，同旧口径）。
    if incoming and empty_field and len(field) < policy.capacity:
        for src in incoming:
            for zone in ("front", "back"):
                if zone not in _zones_for(policy, src):
                    continue
                for tgt in empty_field:
                    if tgt.zone == zone and policy.can_move(src, tgt):
                        return ((src, tgt),), events
        # §445 区重排让位：incoming 只站一区且该区满、另一区
        # 有空位时，先把该区灵活在场目标成员挪到空位区，下轮
        # incoming 填腾出的格（1-9 花火前台/灵活幻月成员让
        # 后台）。protected 不挪，核心成员最后挪。
        for src in incoming:
            for zone in _zones_for(policy, src):
                movers = [s for s in field
                          if s.zone == zone
                          and id(s) in target_ids
                          and not _protected(policy, s)
                          and any(z != zone
                                  for z in _zones_for(policy, s))]
                movers.sort(key=lambda s: (
                    s.unit.name in policy.core_names,
                    -policy.rank_of(s.unit.name),
                    s.unit.name))
                for mover in movers:
                    for tgt in empty_field:
                        if tgt.zone != zone \
                                and tgt.zone in _zones_for(
                                    policy, mover) \
                                and policy.can_move(mover, tgt):
                            events.append((
                                "deploy_zone_rearrange", {
                                    "mover": mover.unit.name,
                                    "from_zone": zone,
                                    "to_zone": tgt.zone,
                                    "for_incoming":
                                        src.unit.name}))
                            return ((mover, tgt),), events
        if not outgoing:
            events.append(("deploy_target_unreachable", {
                "want": [s.unit.name for s in incoming]}))
            return (), events
        # 填空被同名在场等门挡住时落到两步换人（代表卡升级型）。

    # 两步换人：incoming 与 outgoing 配对，区兼容 + outgoing 可下。
    if incoming and outgoing:
        if spare is None:
            # §231 满备战覆盖换位：备战者直接拖到 outgoing 身上
            # 互换（swap_cover 原语，prepare 执行层分发），不再
            # 因无 spare 放弃目标阵容。
            # §390 swap_cover 硬门拒 SPECIAL 任一侧（阿哈 bench→
            # front 只许 §91 空格 _move）与带光环 victim；求解器
            # 生成这种对必被执行层拒、拖拽零发送，verify 两次
            # 失败暂停（2026-12-20 11:33:20 2-4 bench8 星神★阿哈
            # 覆盖 front0 花火实锤）。跳过必拒对；无合法覆盖对
            # 返空让 prepare 卖人腾格，spare 出现后走下面两步
            # 换（victim 下备战、阿哈进空格），不放宽 verify。
            for src in incoming:
                if src.unit.name in AHA_NAMES \
                        or src.unit.name in PARTNER_NAMES:
                    continue
                for victim in outgoing:
                    if victim.zone not in _zones_for(policy, src):
                        continue
                    if src.unit.name == victim.unit.name:
                        continue
                    if victim.unit.name in AHA_NAMES \
                            or victim.unit.name in PARTNER_NAMES \
                            or getattr(victim.unit, "has_halo", False):
                        continue
                    events.append(("deploy_cover_swap", {
                        "incoming": src.unit.name,
                        "outgoing": victim.unit.name}))
                    return ((src, victim),), events
            if any(s.unit.name in AHA_NAMES for s in incoming):
                events.append(("deploy_aha_cover_blocked_no_spare", {
                    "want": [s.unit.name for s in incoming],
                    "outgoing": [s.unit.name for s in outgoing]}))
                return (), events
            events.append(("deploy_blocked_no_spare", {
                "want": [s.unit.name for s in incoming],
                "outgoing": [s.unit.name for s in outgoing]}))
            events.append(("swap-blocked-no-spare",
                           {"want": incoming[0].unit.name}))
            return (), events
        for src in incoming:
            for victim in outgoing:
                if victim.zone not in _zones_for(policy, src):
                    continue
                same = src.unit.name == victim.unit.name
                if policy.can_move(victim, spare,
                                   replacing_same_name=same):
                    # §409 原生 _move 高星同名门：victim 下备战
                    # 时备战有高星同名副本、且计划第二步不是
                    # 该副本上场（目标阵容整名排除，如 20:21
                    # 1-2 front2 波提欧1星下、bench4 波提欧2星、
                    # 真珠上），_move 未发输入即 ActionUnready，
                    # 两次 verify 耗尽暂停——不是拖拽没抓起/
                    # 弹回。改覆盖换单步（incoming 直接拖到
                    # victim 身上互换，prepare 分发 swap_cover），
                    # 不经 _move 该门；swap_cover 硬门同 §390
                    # （SPECIAL/伙伴/光环 victim/同名不生成）。
                    # incoming 即高星副本时两步 replacing_same_
                    # name 原生放行，保持两步。
                    upgrade = policy.stronger_bench_copy(victim)
                    # §490 原生 _move 同门另一半：victim 是
                    # board.core（phantom lineup core=火花，
                    # 部署 rank2）时下备战同样未发输入拒
                    # （21:58 1-1 front2火花->bench2、忘归人
                    # 待上，verify 两次耗尽暂停）。core 与
                    # 高星同名同改覆盖换单步，不经 _move。
                    core_guard = victim.unit.name == getattr(
                        board, "core", None)
                    if ((upgrade is not None and src is not upgrade
                            or core_guard)
                            and not same
                            and src.unit.name not in AHA_NAMES
                            and src.unit.name not in PARTNER_NAMES
                            and victim.unit.name not in AHA_NAMES
                            and victim.unit.name not in PARTNER_NAMES
                            and not getattr(victim.unit,
                                            "has_halo", False)):
                        events.append(("deploy_cover_swap", {
                            "incoming": src.unit.name,
                            "outgoing": victim.unit.name,
                            "reason": ("core_bench_guard" if core_guard
                                       else "stronger_bench_copy_guard")}))
                        return ((src, victim),), events
                    return ((victim, spare),
                            (src, policy.empty_of(victim))), events
        # §445 区不兼容重排：incoming 区与 outgoing 区不同，
        # 但目标匹配可行（灵活在场成员换区链）时先撤 outgoing
        # 到 spare，下轮空位区重排、再填 incoming。高星同名
        # 门（§409）未清的 victim 不先撤。
        for victim in outgoing:
            upgrade = policy.stronger_bench_copy(victim)
            if upgrade is not None and all(
                    src is not upgrade for src in incoming):
                continue
            # §490 core 先撤同样撞原生门，不生成必拒移动。
            if victim.unit.name == getattr(board, "core", None):
                continue
            if policy.can_move(victim, spare):
                events.append(("deploy_rearrange_outgoing_first", {
                    "outgoing": victim.unit.name,
                    "want": [s.unit.name for s in incoming]}))
                return ((victim, spare),), events
        events.append(("deploy_target_unreachable", {
            "want": [s.unit.name for s in incoming],
            "outgoing": [s.unit.name for s in outgoing]}))
        return (), events

    # 只撤下：超额生存/超员，outgoing 最低优先者下备战。
    if outgoing and spare is not None:
        for victim in outgoing:
            # §490 只撤 core 无 incoming 可覆盖换，生成必被
            # 原生门拒、verify 耗尽暂停；跳过选其他 outgoing，
            # 只剩 core 时返空记事件（不静默、不必拒循环）。
            if victim.unit.name == getattr(board, "core", None):
                events.append(("deploy_core_withdraw_blocked", {
                    "outgoing": victim.unit.name}))
                continue
            if policy.can_move(victim, spare):
                # §409 只撤下同病（20:21 实锤本支）：incoming
                # 为空（真珠只进后台、满编匹配无后台腾位被
                # 目标排除），victim 下备战撞原生 _move 高星
                # 同名门未发输入拒。先同名覆盖换高星副本上
                # victim 格（swap_cover，星级交叉验证），下轮
                # 撤高星时备战只剩低星、原生门放行，再填空
                # 位。光环 victim 不生成（swap_cover 硬门）。
                upgrade = policy.stronger_bench_copy(victim)
                if (upgrade is not None
                        and victim.unit.name not in AHA_NAMES
                        and victim.unit.name not in PARTNER_NAMES
                        and not getattr(victim.unit,
                                        "has_halo", False)):
                    events.append(("deploy_cover_swap", {
                        "incoming": upgrade.unit.name,
                        "outgoing": victim.unit.name,
                        "reason": "stronger_bench_copy_guard"}))
                    return ((upgrade, victim),), events
                return ((victim, spare),), events
    # §225 部署空诊断：场上未满且备战有人却无移动——把求解器
    # 输入原样带出（capacity/used/代表卡 rank/可进区），不许
    # 静默返空让上层无界循环猜。事件经适配器 _log_deploy 落盘。
    bench_occupied = [s for s in board.slots
                      if s.zone == "bench" and s.unit]
    if bench_occupied and len(field) < policy.capacity:
        events.append(("deploy_empty_diag", {
            "capacity": policy.capacity,
            "used": len(field),
            "front": sum(1 for s in field if s.zone == "front"),
            "target": [s.unit.name for s in target],
            "reps": [{
                "name": s.unit.name, "zone": s.zone,
                "rank": policy.rank_of(s.unit.name),
                "zones": list(_zones_for(policy, s)),
                "blocked": bool(s.blocked),
                "stars": policy.stars_of(s.unit),
            } for s in reps],
            "bench": [s.unit.name for s in bench_occupied],
        }))
    return (), events
