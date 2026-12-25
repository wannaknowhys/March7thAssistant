"""custom 移动规则（override 第 1 步 Phase B）。

从 `tasks/weekly/currency_wars_strategy.py` verbatim 直译的纯决策函数，
不再回原生。`upstream.py` 的 `stronger_bench_copy` / `can_move` /
`anaxa_front_cover` 改指本文件。

注意：为避循环导入（`upstream` → 本文件），本文件不从 `upstream`
取 helper，`_can_deploy_to` / `_can_use_zone` / `_prefers_back` /
`slot_priority` 在函数内懒导入（与 strategy.py wrapper 同款写法）。
`SPECIAL` 在此另定义一份（与 strategy.py 同内容，避免 import bond_farm
造成的 `bond_farm → upstream → move_rules → bond_farm` 循环）。
"""

# §191：白厄/丹恒·饮月移出 SPECIAL（与 bond_farm/原生 strategy 三处同改），
# 按普通商店角色可移/可卖/可装备；余下阿哈+奇遇伙伴（§102 杨叔）。
SPECIAL = frozenset(("星神★阿哈", "星神☆阿哈", "佩佩", "姵姵", "叽米", "杨叔"))

# §91（2026-12-14）：阿哈是明确买入上场的单位，SPECIAL
# 一刀切禁移让它永远坐备战席（部署计划第二腿每节点 invalidated
# slot_changed）。收窄放行：仅阿哈、仅 bench→front，其余校验照常；
# 阿哈下场/去后台、其余 SPECIAL 一切移动仍禁。
AHA_NAMES = frozenset(("星神★阿哈", "星神☆阿哈"))

# §116（2026-12-15 用户令伙伴全豁免）：奇遇伙伴（杨叔/佩佩/姵姵/
# 叽米）与 SPECIAL 一切动作候选全排除——wrench/equip/合成
# 身上件/投影/骰子/卖人/拖动都不许碰。佩佩携带装备特殊角色
# 无法拆除。阿哈买入/上场走商店与部署专路（§91 bench→front
# 放行不变），通用动作同样豁免（专属装备走专路）。
# §207 阿哈可穿翻飞之币例外已随 §520 挤币删除。
PARTNER_NAMES = frozenset(("杨叔", "佩佩", "姵姵", "叽米"))
ACTION_EXEMPT = SPECIAL | PARTNER_NAMES
# §450 用户令：阿哈可佩戴需求星徽，伙伴永不佩戴。
EMBLEM_WEAR_EXCLUDED = PARTNER_NAMES


def is_action_exempt(name):
    """§116 动作全豁免判定：伙伴/SPECIAL 名字命中即 True。

    name 为 None（无名占用）返 False——无名走 §84/§99 暂停路，
    不在此冒充豁免放行。"""
    return name is not None and name in ACTION_EXEMPT


def is_emblem_wear_excluded(name):
    """§450 星徽佩戴排除判定：只排奇遇伙伴，阿哈可佩戴。"""
    return name is not None and name in EMBLEM_WEAR_EXCLUDED




def stronger_bench_copy(board, deployed, *, preserve_gear=True):
    """找备战席同名、更高星、可部署到 deployed.zone、且（不保装备 或
    装备数 >= 场上）的副本，取星级最高、装备最多者。

    override 第 1 步 B1（2026-11-27）：strategy.py 原体 verbatim 直译。
    deployed.unit.equipment is None（装备未读清）时返回 None，防误判。
    preserve_gear=False 时只要求星级更高，不要求装备数
    （_disassemble_for_upgrade 用此模式）。
    """
    from custom.core import upstream

    unit = deployed.unit
    if unit is None or deployed.blocked or unit.name in SPECIAL or unit.stars is None or unit.equipment is None:
        return None
    return max(
        (slot for slot in board.slots if slot.zone == "bench" and slot.occupied and not slot.blocked and slot.unit
         and slot.unit.name == unit.name and upstream.can_deploy_to(board, slot.unit, deployed.zone)
         and slot.unit.stars is not None and slot.unit.stars > unit.stars
         and slot.unit.equipment is not None
         and (not preserve_gear or slot.unit.equipment >= unit.equipment)),
        key=lambda slot: (slot.unit.stars, slot.unit.equipment), default=None,
    )


# 与 strategy.py:22/24 同值。
CORE = "那刻夏"
EVERNIGHT = "长夜月"


def _prefers_back(board, name):
    return board.core == CORE and name == EVERNIGHT


def anaxa_front_cover(board):
    """常规运营结束后，给仍然空置的前台补一名可出战的角色。

    override 第 1 步 B2（2026-11-27）：strategy.py 原体 verbatim 直译。
    can_move / slot_priority 经 upstream 懒导入（B3 后 upstream.can_move
    自动改指本文件版，无需再改此处）。
    """
    from custom.core import upstream

    if board.core != CORE or board.front_count or board.used > board.capacity:
        return None
    target = next((s for s in board.slots if s.zone == "front" and not s.occupied and not s.blocked), None)
    if target is None:
        return None
    source = max(
        (s for s in board.slots if upstream.can_move(board, s, target)),
        key=lambda s: (not _prefers_back(board, s.unit.name), upstream.slot_priority(board, s.unit, "front")),
        default=None,
    )
    return (source, target) if source is not None else None


def _can_use_zone(unit, zone, core=CORE):
    # override 第 1 步 B3：随 can_move 一起迁入（仅 can_move 调它）。
    # strategy.py 原体 verbatim 直译。
    if zone == "front":
        return unit.front
    return zone == "back" and unit.back and unit.name != core


def can_move(board, source, target, *, replacing_same_name=False):
    """移动合法性校验（执行锚：_move / _next_deployment / _recover_deployment
    三处共享）。

    override 第 1 步 B3（2026-11-27）：strategy.py 原体 verbatim 直译。
    关键分支逐条保留：源格未占/被锁/无单位/SPECIAL/目标已占/被锁 → False；
    目标备战席须源非备战席且（无光环或同名替换）；站位合法性经
    _can_use_zone；源在备战席须未满编且场上无同名；前台→后台须前台
    剩 >1 人且（非输出/核心或前台输出 >1）。其余 → True。
    """
    unit = source.unit
    if (not source.occupied or source.blocked or unit is None
            or target.occupied or target.blocked):
        return False
    if unit.name in SPECIAL and not (
            unit.name in AHA_NAMES and source.zone == "bench"
            and target.zone == "front"):
        return False
    if target.zone == "bench":
        return source.zone != "bench" and (not unit.has_halo or replacing_same_name)
    if not _can_use_zone(unit, target.zone, board.core):
        return False
    if source.zone == "bench":
        return board.used < board.capacity and all(
            slot.unit is None or slot.unit.name != unit.name for slot in board.field
        )
    if source.zone == "front" and target.zone == "back":
        return board.front_count > 1 and (not (unit.is_output or unit.name == board.core) or board.front_output_count > 1)
    return True
