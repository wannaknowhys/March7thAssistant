"""§140 全位置装备精细追踪：详情格感知 + 账本 + 转移验证。

用户令（2026-12-15 04:49）：全面系统对所有位置装备追踪；人物
详情页装备格轻松可见（备战猫含币 2 不含 1），恢复时可检查；
粗略识别也有；精细追踪每一个名字，动作执行、感知验证、status
转移一起做好，source 和 dst 都感知验证。

实测几何（2026-12-15 04:50 截图 equip_track_now/click）：
- 角色详情右面板三装备格中心 (1648,818)/(1738,818)/(1828,818)，
  格约 76px；占用格 std≈70、空格（灰甲图标）std≈20。
- 悬停装备格不出 tooltip；点击装备格弹装备详情，名字在
  (1020,300,1300,380)（光速螺旋桨实锤），副标题进阶装备。
- 粗略模板：背包落地模板是中心放大裁图，与详情格全图口径不齐
  （同名相关仅 0.45–0.73），只作候选 log，不作身份证据；
  身份只认点格 OCR 名（与 identify_item_at 同纪律）。

账本：MatchState.equip_ledger {slot_key: {name, stars, items[],
unknown_items, evidence, ts}}。items 是确知名字列表；unknown_items
是件数确知但名字未审计的件数。件数对账 = len(items)+unknown。
转移验证：每动作 source 与 dst 两侧都感知——equip 查背包件消失
+目标件数+1，wrench 查目标可剥归零+背包件数增加，sell 查目标
腾空+装备回背包件数增加；不一致 log [EQ] 并标账本 stale，
恢复审计（audit）逐格开详情点格读名重建。
"""

DETAIL_SLOT_CENTERS = ((1648, 818), (1738, 818), (1828, 818))
DETAIL_SLOT_HALF = 34
EQUIP_PANEL_NAME_AREA = (1020, 300, 1300, 380)
OCCUPIED_STD_MIN = 35.0
EMPTY_STD_MAX = 28.0


def slot_key(slot):
    return f"{slot.zone}{slot.index}"


def parse_detail_slots(frame):
    """详情帧三装备格粗感知：occupied/empty/unknown + std 证据。

    frame.crop(area)->np 数组。std 在 (28,35) 之间判 unknown，
    不猜（§117）。返回 [{index, center, state, std}]。"""
    out = []
    for i, (cx, cy) in enumerate(DETAIL_SLOT_CENTERS):
        h = DETAIL_SLOT_HALF
        try:
            crop = frame.crop((cx - h, cy - h, cx + h, cy + h))
            std = float(crop.std())
        except Exception:
            out.append({"index": i, "center": [cx, cy],
                        "state": "unknown", "std": None})
            continue
        if std >= OCCUPIED_STD_MIN:
            state = "occupied"
        elif std <= EMPTY_STD_MAX:
            state = "empty"
        else:
            state = "unknown"
        out.append({"index": i, "center": [cx, cy], "state": state,
                    "std": round(std, 1)})
    return out


def ledger_entry(ledger, key):
    return ledger.setdefault(key, {
        "name": None, "stars": None, "items": [],
        "unknown_items": 0, "evidence": None, "stale": True})


def entry_count(entry):
    return len(entry.get("items") or []) + int(
        entry.get("unknown_items") or 0)


def record_audit(ledger, key, name, stars, items, evidence="detail"):
    """详情审计重建一格账本：items 为确知名字列表（可含 None，
    None 计 unknown_items）。"""
    entry = ledger_entry(ledger, key)
    entry["name"] = name
    entry["stars"] = stars
    entry["items"] = [n for n in items if n]
    entry["unknown_items"] = sum(1 for n in items if not n)
    entry["evidence"] = evidence
    entry["stale"] = entry["unknown_items"] > 0
    return entry


def apply_equip(ledger, key, name, stars, item_name):
    entry = ledger_entry(ledger, key)
    if name:
        entry["name"] = name
    if stars is not None:
        entry["stars"] = stars
    if item_name:
        entry["items"].append(item_name)
    else:
        entry["unknown_items"] = int(entry.get("unknown_items") or 0) + 1
        entry["stale"] = True
    entry["evidence"] = "transition:equip"
    return entry


def apply_wrench(ledger, key):
    """扳手剥全部可剥（§520 coin_name 参数已删）。返回剥回名字列表。"""
    entry = ledger_entry(ledger, key)
    stripped = list(entry["items"])
    entry["items"] = []
    entry["unknown_items"] = 0
    entry["evidence"] = "transition:wrench"
    entry["stale"] = False
    return stripped


def apply_sell(ledger, key):
    entry = ledger.pop(key, None)
    if not entry:
        return []
    return list(entry.get("items") or [])


def reconcile(ledger, board_slots):
    """账本 vs 棋盘逐槽件数对账。board_slots: [{key,name,stars,
    equipment(int|None)}]。返回不一致列表；equipment None=未知，
    不判不一致（感知欠账走 unknown_gate）。"""
    bad = []
    seen = set()
    for s in board_slots:
        key = s["key"]
        seen.add(key)
        eq = s.get("equipment")
        if eq is None:
            continue
        entry = ledger.get(key)
        if entry is None:
            if eq > 0:
                bad.append({"key": key, "name": s.get("name"),
                            "board": eq, "ledger": None,
                            "reason": "no_ledger"})
            continue
        if entry_count(entry) != eq:
            bad.append({"key": key, "name": s.get("name"),
                        "board": eq, "ledger": entry_count(entry),
                        "reason": "count_mismatch"})
        elif entry.get("name") and s.get("name") \
                and entry["name"] != s["name"]:
            bad.append({"key": key, "name": s.get("name"),
                        "board": eq, "ledger": entry_count(entry),
                        "reason": "name_mismatch",
                        "ledger_name": entry["name"]})
    for key, entry in ledger.items():
        if key not in seen and entry_count(entry) > 0:
            bad.append({"key": key, "name": entry.get("name"),
                        "board": None, "ledger": entry_count(entry),
                        "reason": "slot_gone"})
    return bad


def verify_transition(kind, before, after, expect):
    """source/dst 双侧转移验证（纯函数）。

    before/after: {bag:int, dst:int}；expect: {bag_delta, dst_delta}。
    返回 (ok, detail)。任一侧读数 None=未知，ok=False 且
    reason=unknown_reading，不猜。"""
    detail = {"kind": kind, "before": before, "after": after,
              "expect": expect}
    for side in ("bag", "dst"):
        if before.get(side) is None or after.get(side) is None:
            detail["reason"] = f"unknown_reading:{side}"
            return False, detail
        delta = after[side] - before[side]
        detail[f"{side}_delta"] = delta
        if delta != expect.get(f"{side}_delta"):
            detail["reason"] = f"{side}_delta_mismatch"
            return False, detail
    detail["reason"] = "ok"
    return True, detail
