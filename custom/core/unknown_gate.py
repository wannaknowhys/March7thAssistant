"""§117 批1 未知统一门（2026-12-15 用户令：先全改未知暂停，不猜）。

纲领（design/00-纲领）：未知最终要在感知端消灭；消灭之前，
决策入口一律三态门——有值 / 确知没有 / 未知。未知不许压平成
默认值（`stars or 1` / `equipment or 0` 全面清零，合法计数器
白名单见本文件 WHITELIST_OR_DEFAULTS），退避重读耗尽仍未知
→ inspect_pause（截图+log unknown_gate 带槽位与读数类型），
恢复后重检、仍未知再停，永不恢复即猜。

三态口径：
- stars：伙伴（杨叔/佩佩/姵姵/叽米）与阿哈无星级概念，
  stars=None 是确知没有，不暂停（§102/§105 既有口径）。
  其余单位 stars=None = 未知。白厄/丹恒·饮月不在确知无
  名单：既有 _stars_hp_check 只豁免伙伴/阿哈，他们星级
  正常可读，读不到即未知暂停。
- equipment：奇遇伙伴全豁免一切动作（§116），装备数
  对任何决策都不参与，None 是确知无关；其余单位
  equipment=None = 未知（如 lineup
  未设时原生不读装备，那是感知端没交货，暂停而不是按
  0 件猜——感知端消灭未知时改原生恒读，见 design/02-感知层）。
- hp：board.hp=None = 未知（§100 既有口径并入门）。
- 未知占用格（无名/「未知占用」）不在本门重复报：
  prepare _board_none_fields 已守（unknown_slot），本门
  只管有名字单位的读数类型，避免双暂停同根。
"""

# 确知无星级：奇遇伙伴 + 阿哈（§102/§105）。
NO_STARS_NAMES = frozenset(("杨叔", "佩佩", "姵姵", "叽米",
                            "星神★阿哈", "星神☆阿哈"))
# 装备确知无关：只剩奇遇伙伴。§191 白厄/丹恒·饮月移出
# SPECIAL 后装备参与决策，None=未知照常暂停，不按 0 件猜。
EQUIPMENT_IRRELEVANT_NAMES = frozenset(("杨叔", "佩佩", "姵姵", "叽米"))

# 合法 `or` 默认白名单（计数器/持久化恢复，不是感知读数猜测）：
# - core/state.py restore: owned_unknown `or 0`
#   （存档字段缺失=计数器归零，确知语义）；
# - core/investment_db.py samples `or 0`（样本计数器）。
# 以上之外 `or 1`/`or 0` 决策路径 grep 必须清零（test_117 守）。
WHITELIST_OR_DEFAULTS = (
    "core/state.py:restore counters",
    "core/investment_db.py:samples counter",
    "debug_overlay.py:display only",
)


class UnknownGateError(RuntimeError):
    """未知门暂停后抛出，中止本轮决策（恢复后重读重算）。"""

    _m7a_paused = True


def unknown_readings(board, state=None):
    """纯函数：返回未知读数清单 [{slot,name,kind}]，空=全确知。

    kind ∈ stars/equipment/hp/name。
    """
    out = []
    if board is None:
        return [{"slot": None, "name": None, "kind": "board"}]
    # §531 低监督闩锁槽过滤：详情修复失败已闩锁的槽不重复报
    # 未知（跳过卖出与计数硬推进）；主线闩锁集不生效。
    _latched = None
    try:
        from custom.core import low_supervision as _ls531
        if _ls531.enabled():
            from custom.core import residual_name as _rn531
            _latched = _rn531.is_latched
    except Exception:
        _latched = None
    _stage531 = getattr(board, "stage", None)
    if getattr(board, "hp", None) is None and hasattr(board, "hp"):
        if not (_latched and _latched(_stage531, None, None)):
            out.append({"slot": None, "name": None, "kind": "hp"})
    for slot in getattr(board, "slots", ()) or ():
        unit = getattr(slot, "unit", None)
        if unit is None:
            continue
        name = getattr(unit, "name", None)
        if not name or str(name).startswith("未知占用"):
            continue  # unknown_slot 已由 prepare 门守，不双报
        where = "%s%s" % (getattr(slot, "zone", "?"),
                          getattr(slot, "index", "?"))
        if _latched and _latched(_stage531, where, name):
            continue
        # §518 残名（光←爻光）不是确知身份：未登记全名按未知，
        # 不流入卖出/部署决策（详情校验保住成员只是最后防线）。
        try:
            from custom.core.data import known_unit_names
            _known = known_unit_names()
        except Exception:
            _known = set()
        if _known and name not in _known:
            out.append({"slot": where, "name": name, "kind": "name"})
        if getattr(unit, "stars", None) is None \
                and name not in NO_STARS_NAMES:
            out.append({"slot": where, "name": name, "kind": "stars"})
        if getattr(unit, "equipment", None) is None \
                and name not in EQUIPMENT_IRRELEVANT_NAMES:
            out.append({"slot": where, "name": name,
                        "kind": "equipment"})
    return out



def sellable_name(name):
    """§532 残名/未知卡不进 sell 意图：登记全名才可卖。
    闩锁过滤读数后 sell_gate 放行，候选层须逐卡过滤残名
    （2-7 残名光被 sell_outsider 选中契约失败实锤）。"""
    if not name or str(name).startswith("未知占用"):
        return False
    try:
        from custom.core.data import known_unit_names
        known = known_unit_names()
    except Exception:
        known = set()
    return not known or name in known


def assert_known(board, state=None, *, where):
    """纯决策入口门：未知 → log unknown_gate + inspect_pause
    （截图）+ raise UnknownGateError 中止本轮。确知直接返 None。

    无 game/frame 无法退避重读的入口（strategy 纯函数）用此；
    有 game 的入口（hooks/prepare）先退避重读、耗尽才暂停，
    见 hooks._unknown_gate_check。pause 模块不可用（离线
    stub 无 inspect_pause）时仍 raise，永不静默放行。
    """
    missing = unknown_readings(board, state)
    if not missing:
        return None
    detail = {"where": where, "stage": getattr(board, "stage", None),
              "missing": missing}
    try:
        from custom.core.coin_actions import _log
        _log("unknown_gate", False, **detail)
    except Exception:
        pass
    # §531 低监督同因未知闩锁硬推进，不抛门无限重试
    try:
        from custom.core import low_supervision as _ls531
        if _ls531.enabled():
            from custom.core import residual_name as _rn531
            _rn531.latch_miss(getattr(board, "stage", None), missing)
            try:
                from custom.core.coin_actions import _log as _l531
                _l531("unknown_gate_latched_low_supervision", True,
                      **detail)
            except Exception:
                pass
            return None
    except Exception:
        pass
    try:
        from custom.core.pause import inspect_pause
        inspect_pause("unknown_gate", **detail)
    except ImportError:
        pass
    raise UnknownGateError("unknown_gate:%s:%s" % (where, missing))


def stars_key(unit):
    """星级确知值/排序键：有值返值；确知无星级（伙伴/阿哈）
    返 0（排序定义，非猜测）；未知 raise UnknownGateError。
    取代全部 `stars or 1`/`stars or 0` 压平。"""
    stars = getattr(unit, "stars", None)
    if stars is not None:
        return stars
    if getattr(unit, "name", None) in NO_STARS_NAMES:
        return 0
    # §531 低监督已闩锁未知硬推进（排序按 0，不再抛门循环）
    try:
        from custom.core import low_supervision as _ls531
        from custom.core import residual_name as _rn531
        if _ls531.enabled() and _rn531.latched_name_kind(
                getattr(unit, "name", None), "stars"):
            return 0
    except Exception:
        pass
    raise UnknownGateError(
        "unknown_gate:stars:%s" % getattr(unit, "name", None))


def equipment_key(unit):
    """装备数确知值：有值返值；奇遇伙伴确知无关返 0；
    未知 raise（None 不压平）。
    取代全部 `unit.equipment or 0`。"""
    equipment = getattr(unit, "equipment", None)
    if equipment is not None:
        return equipment
    if getattr(unit, "name", None) in EQUIPMENT_IRRELEVANT_NAMES:
        return 0
    try:
        from custom.core import low_supervision as _ls531
        from custom.core import residual_name as _rn531
        if _ls531.enabled() and _rn531.latched_name_kind(
                getattr(unit, "name", None), "equipment"):
            return 0
    except Exception:
        pass
    raise UnknownGateError(
        "unknown_gate:equipment:%s" % getattr(unit, "name", None))


def equipment_reading(value, slot=None):
    """frame.card_equipment 现读值：原生恒返 0-3 int，None=
    未知 raise（不按 0 件猜）。取代 `card_equipment(...) or 0`。"""
    if value is None:
        raise UnknownGateError(
            "unknown_gate:equipment_reading:%s%s" % (
                getattr(slot, "zone", "?"),
                getattr(slot, "index", "?")))
    return value



def sell_gate(board, state, *, where):
    """卖人统一门（§117）：未知读数 → log
    unknown_gate + inspect_pause 截图 + 返 True，调用方返
    空候选不卖；全确知返 False。lineup None 无阵容上下文
    的既有不卖不暂停由调用方在此之前处理。"""
    missing = unknown_readings(board, state)
    if not missing:
        return False
    detail = {"where": where, "stage": getattr(board, "stage", None),
              "missing": missing}
    try:
        from custom.core.coin_actions import _log
        _log("unknown_gate", False, **detail)
    except Exception:
        pass
    try:
        from custom.core import low_supervision as _ls531
        if _ls531.enabled():
            from custom.core import residual_name as _rn531
            _rn531.latch_miss(getattr(board, "stage", None), missing)
            try:
                from custom.core.coin_actions import _log as _l531
                _l531("unknown_gate_latched_low_supervision", True,
                      **detail)
            except Exception:
                pass
            return True
    except Exception:
        pass
    try:
        from custom.core.pause import inspect_pause
        inspect_pause("unknown_gate", **detail)
    except ImportError:
        pass
    return True
