"""§531 残名槽详情修复 + 低监督未知闩锁（感知层）。

§518 残名（光←爻光）进 unknown_gate kind=name 后，朋友
elation 2-5 bench2 每轮重读仍截断、低监督 inspect_pause
返 False 后上层每 10 秒重试 14 次不推进。修法在感知层：
残名槽开详情面板读全名（employee_name，详情证据为准，
不后缀猜），全名在登记集内才写回 board 槽位 unit.name；
同 stage 同槽同残名缓存写回（_read_board 每轮重截断，
不重复开详情）。写回失败：主线照旧暂停拿证据；低监督
闩锁该槽（unknown_readings 过滤 + 卖出抑制），跳过卖出
与计数硬推进，不无限重试。通用未知同因低监督闩锁同理
（hooks 门耗尽后 latch_miss）。
"""

# (stage, zone, index, residual, stars) -> 全名（详情证据）
_REPAIR_CACHE = {}
# (stage, slot_str, name) 低监督闩锁槽；slot_str 如 bench2
_LATCHED = set()


def _log(action, ok, **kwargs):
    try:
        from custom.core.coin_actions import _log as _coin_log
        _coin_log(action, ok, **kwargs)
    except Exception:
        pass


def _slot_str(slot):
    return "%s%s" % (getattr(slot, "zone", "?"),
                     getattr(slot, "index", "?"))


def _cache_key(board, slot):
    unit = getattr(slot, "unit", None)
    return (getattr(board, "stage", None), getattr(slot, "zone", None),
            getattr(slot, "index", None),
            getattr(unit, "name", None), getattr(unit, "stars", None))


def apply_cached(board):
    """缓存全名写回残名槽（无详情动作）。返写回清单。"""
    out = []
    if board is None:
        return out
    try:
        from custom.core.data import known_unit_names
        known = known_unit_names()
    except Exception:
        known = set()
    for slot in getattr(board, "slots", ()) or ():
        unit = getattr(slot, "unit", None)
        if unit is None or not getattr(unit, "name", None):
            continue
        if known and unit.name in known:
            continue
        full = _REPAIR_CACHE.get(_cache_key(board, slot))
        if full and full != unit.name:
            out.append({"slot": _slot_str(slot),
                        "residual": unit.name, "full": full,
                        "source": "cache"})
            # unit 为 frozen dataclass，感知写回走 object.__setattr__
            object.__setattr__(unit, "name", full)
    return out


def is_latched(stage, slot_str, name):
    return (stage, slot_str, name) in _LATCHED


def latch_slot(stage, slot_str, name):
    _LATCHED.add((stage, slot_str, name))


def latch_miss(stage, miss):
    """低监督未知闩锁：miss 槽位全闩（hp/board 无槽按名 None）。"""
    for m in miss or ():
        latch_slot(stage, m.get("slot"), m.get("name"))


def latched_name_kind(name, kind):
    """stars_key/equipment_key 低监督硬推进查：该名该 kind
    是否已闩锁（任一 stage/槽）。"""
    return any(n == name for (_s, _slot, n) in _LATCHED)


def _detail_evidence(detail, residual, known):
    """详情证据读全名，返 (employee_name 原读数, 解析名, 来源)。

    employee_name → 名区扩扫 label 拼接 → 羁绊+站位+费用与
    characters.json 唯一交集。原读数是已知全名（哪怕与期望
    不同）直接返原读数，融合不许覆盖真读数；无唯一证据返
    原读数（可为残名/None），不后缀猜。"""
    try:
        name = detail.employee_name(local=True)
    except Exception:
        name = None
    if name and name in known:
        return name, name, "employee_name"
    labels = []
    for area in ((1440, 180, 1900, 340), (1440, 180, 1920, 720)):
        try:
            labels = [getattr(t, "text", str(t))
                      for t in detail.texts(area)]
        except Exception:
            labels = []
        joined = "".join(labels)
        hits = [k for k in known if k in joined and k != name]
        if len(hits) == 1:
            return name, hits[0], "detail_labels"
        if area[3] > 400:
            break
    # 羁绊+站位+费用唯一交集（爻光详情 OCR 掉爻字实锤：
    # employee_name 只读光，面板羁绊千星/欢愉+后台+3费唯一）
    try:
        import json as _json
        from custom.core.data import DATA as _DATA
        chars = _json.loads(
            (_DATA / "characters.json").read_text(
                encoding="utf-8")).get("characters") or {}
        bonds = {b for info in chars.values()
                 for b in (info.get("bonds") or ())}
        seen_bonds = {b for b in bonds
                      if any(b in t for t in labels)}
        role = next((r for r in ("前台", "后台", "前后台")
                     if any(t == r for t in labels)), None)
        costs = {int(t) for t in labels
                 if t.isdigit() and 1 <= int(t) <= 5}
        if seen_bonds and role:
            cand = [n for n, info in chars.items()
                    if seen_bonds <= set(info.get("bonds") or ())
                    and info.get("position") == role
                    and (not costs
                         or info.get("cost") in costs)]
            if len(cand) == 1:
                return name, cand[0], "bonds_role_cost"
    except Exception:
        pass
    return name, name, None


def _detail_full_name(detail, residual, known):
    return _detail_evidence(detail, residual, known)[1]


def resolve_detail_name(detail, expected=None):
    """§534 sell 详情姓名门共用解析：返 (原读数, 解析名, 来源)。

    原读数残名/读空/未知才走 §531 证据融合；原读数是别的
    已知全名原样返，调用方姓名门照旧拒卖，不放宽。"""
    try:
        from custom.core.data import known_unit_names
        known = known_unit_names()
    except Exception:
        known = set()
    if not known:
        try:
            raw = detail.employee_name(local=True)
        except Exception:
            raw = None
        return raw, raw, None
    return _detail_evidence(detail, expected, known)


def repair_residual_names(game, frame, board):
    """残名槽逐个开详情读全名写回。返 (frame, repaired, failed)。

    repaired/failed 元素 {slot,residual,full|error}。详情证据
    全名不在登记集 = 失败，不猜、不写回。关详情失败返详情帧
    交路由 close_detail，不吞。
    """
    repaired, failed = [], []
    if board is None or game is None:
        return frame, repaired, failed
    try:
        from custom.core.data import known_unit_names
        known = known_unit_names()
    except Exception:
        known = set()
    if not known:
        return frame, repaired, failed
    for slot in list(getattr(board, "slots", ()) or ()):
        unit = getattr(slot, "unit", None)
        if unit is None or not getattr(unit, "name", None):
            continue
        residual = unit.name
        if residual in known or str(residual).startswith("未知占用"):
            continue
        if is_latched(getattr(board, "stage", None),
                      _slot_str(slot), residual):
            continue
        detail = None
        full = None
        error = None
        try:
            detail = game._open_detail(frame, slot,
                                       check_portrait=False)
            # 以详情 employee_name 读数为据，读不到即失败不猜
            full = _detail_full_name(detail, residual, known)
        except Exception as exc:
            if getattr(exc, "_m7a_paused", False):
                raise
            error = repr(exc)[:200]
        finally:
            if detail is not None:
                try:
                    frame = game._close_detail(detail)
                except Exception as exc:
                    if getattr(exc, "_m7a_paused", False):
                        raise
                    frame = detail
                    error = error or ("close_detail:%s"
                                      % repr(exc)[:160])
        if full and full in known and full != residual:
            _REPAIR_CACHE[_cache_key(board, slot)] = full
            object.__setattr__(unit, "name", full)
            entry = {"slot": _slot_str(slot), "residual": residual,
                     "full": full, "source": "detail"}
            repaired.append(entry)
            _log("residual_name_repaired", True,
                 stage=getattr(board, "stage", None), **entry)
        else:
            entry = {"slot": _slot_str(slot), "residual": residual,
                     "detail_name": full,
                     "error": error or "detail_name_unknown"}
            failed.append(entry)
            _log("residual_name_repair_failed", False,
                 stage=getattr(board, "stage", None), **entry)
    return frame, repaired, failed


def reset_for_test():
    _REPAIR_CACHE.clear()
    _LATCHED.clear()
