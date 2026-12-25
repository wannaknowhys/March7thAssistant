"""§352 emblem_needed+game status 上下文落地快照（用户定）。

固定位置 data/context_snapshot.json：每次备战帧采集
emblem_needed 上下文时原子写（临时文件+os.replace）。
恢复/接管时内存上下文缺失，先读快照验证同一局：
当前关卡 >= 记录关卡、人员一致率 >=75%、装备一致率
>=75%，三条全过才用落地上下文判定；任一不过/文件
缺失/损坏/schema 不符，走 §350 关店采集重开路，不猜。

一致率定义：多重集交集大小 / 记录集大小（记录集为空
不算通过）。人员按名字计（星级合成升星是正常演化，
不进一致率）；装备按名字计、只认背包感知面
（coin_inventory 已识别件，§430 单点真相：记录面与
重启采集面必须同一感知面；equip_ledger/aha_equipment
是记账面、重启恢复时序未到采集点，混入记录集致
13:57:40 记录 17 件（账本佩戴 5+背包 12）对采集
11 件（背包扫描、未知鞋 1 件未命名）比值 0.647
误拒 prepare_opened 恢复）。
新局 reset_all(match) 失效删除旧快照，防跨局串用。

§363 待消费商店预期随快照落盘：预期原是进程内状态，
重启接管时商店已开、预期丢失，unknown 再暂停一次
（19:29 auto_after_recruit 实锤）。武装时把预期
（provenance/stage/shop kinds）合并写进本快照，
消费/过期清除；重启恢复先过同局验证才恢复一次性
预期，验证不过仍 unknown 暂停，不无条件认领已开
商店。备战帧 write_snapshot 保留待消费预期字段，
不被整文件覆写冲掉。
"""

import json
import os
import time
from collections import Counter
from pathlib import Path

SCHEMA = 1
SNAPSHOT_PATH = (Path(__file__).resolve().parent.parent
                 / "data" / "context_snapshot.json")
MATCH_RATIO = 0.75


def _stage_key(stage):
    try:
        a, b = str(stage).split("-", 1)
        return int(a), int(b)
    except Exception:
        return None


def personnel_of(board):
    out = []
    for slot in getattr(board, "slots", ()) or ():
        unit = getattr(slot, "unit", None)
        if unit is not None and getattr(unit, "name", None):
            out.append({"name": unit.name,
                        "stars": getattr(unit, "stars", None),
                        "zone": getattr(slot, "zone", None)})
    return out


def equipment_of(state):
    """§430 同局验证装备面=背包感知面单点真相：只读
    coin_inventory 已识别名。记录（write_snapshot）与
    当前（重启采集 inventory_kinds 填 coin_inventory）
    两侧同一函数同一面；equip_ledger 佩戴账与
    aha_equipment 记账不进验证集（重启采集时账本恢复
    时序未到，混面必误拒，13:57:40 实锤 11/17=0.647；
    背包面同局为 11/12=0.917，未知件未命名是唯一差）。"""
    return [entry[0] for entry in
            getattr(state, "coin_inventory", None) or []
            if entry and entry[0]]


def build_snapshot(board, state, emblem_context):
    return {
        "schema": SCHEMA,
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "stage": getattr(board, "stage", None),
        "gold": getattr(board, "gold", None),
        "hp": getattr(board, "hp", None),
        "level": getattr(board, "level", None),
        "personnel": personnel_of(board),
        "equipment": equipment_of(state),
        "emblem_needed": emblem_context,
    }


def _read_raw(path):
    try:
        snap = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return None
    return snap if isinstance(snap, dict) else None


def _atomic_write(path, snap):
    path = Path(path)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(snap, ensure_ascii=False),
                   encoding="utf-8")
    os.replace(tmp, path)


def write_snapshot(board, state, emblem_context, path=None):
    """原子写快照；失败返回 False 不抛（采集路不因落地失败
    停摆，log 由调用方记）。§363 待消费商店预期字段从
    旧快照携带过来，备战帧覆写不冲掉未消费预期（消费/
    过期清除走 clear_persisted_shop_expectation 同步删）。"""
    path = Path(path) if path else SNAPSHOT_PATH
    try:
        snap = build_snapshot(board, state, emblem_context)
        pending = (_read_raw(path) or {}).get(
            "pending_shop_expectation")
        if isinstance(pending, dict):
            snap["pending_shop_expectation"] = pending
        _atomic_write(path, snap)
        return True
    except Exception:
        return False


def persist_shop_expectation(exp, path=None):
    """§363 武装时把待消费预期合并写进快照（provenance/
    stage/shop kinds/exact/survive）。快照不存在时建骨架
    （人员/装备空，恢复验证必不过，fail-closed）；已有
    快照只换预期字段，人员/装备/emblem 上下文不动。
    失败返 False 不抛，log 由调用方记。"""
    if not isinstance(exp, dict) or not exp.get("source"):
        return False
    path = Path(path) if path else SNAPSHOT_PATH
    try:
        snap = _read_raw(path) or {
            "schema": SCHEMA, "stage": exp.get("stage"),
            "personnel": [], "equipment": [],
            "emblem_needed": {}}
        snap["pending_shop_expectation"] = {
            "source": exp.get("source"),
            "stage": exp.get("stage"),
            "from_page": exp.get("from_page"),
            "kinds": sorted(exp.get("kinds") or []),
            "exact_stage": bool(exp.get("exact_stage")),
            "survive_board_rounds": int(
                exp.get("survive_board_rounds") or 0),
            # §481 墙钟存活窗起算点随落盘，重启恢复不重置窗
            "armed_at": exp.get("armed_at"),
            "armed_ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        _atomic_write(path, snap)
        return True
    except Exception:
        return False


def clear_persisted_shop_expectation(path=None, source=None):
    """§363 消费/过期清落盘预期；source 给定时只清同来源。
    无字段/文件缺失返 False 不抛。"""
    path = Path(path) if path else SNAPSHOT_PATH
    try:
        snap = _read_raw(path)
        if not snap:
            return False
        pending = snap.get("pending_shop_expectation")
        if not isinstance(pending, dict):
            return False
        if source is not None and pending.get("source") != source:
            return False
        del snap["pending_shop_expectation"]
        _atomic_write(path, snap)
        return True
    except Exception:
        return False


def persisted_shop_expectation(path=None):
    """读落盘待消费预期并验形状；不合格返 None 不猜。"""
    path = Path(path) if path else SNAPSHOT_PATH
    pending = (_read_raw(path) or {}).get(
        "pending_shop_expectation")
    if not isinstance(pending, dict):
        return None
    source = pending.get("source")
    kinds = pending.get("kinds")
    if not isinstance(source, str) or not source:
        return None
    if not isinstance(kinds, list) or not kinds or not all(
            isinstance(k, str) and k for k in kinds):
        return None
    stage = pending.get("stage")
    if stage is not None and _stage_key(stage) is None:
        return None
    return {
        "source": source,
        "stage": stage,
        "from_page": pending.get("from_page"),
        "kinds": frozenset(kinds),
        "exact_stage": bool(pending.get("exact_stage")),
        "survive_board_rounds": int(
            pending.get("survive_board_rounds") or 0),
        "armed_at": (pending.get("armed_at")
                     if isinstance(pending.get("armed_at"),
                                   (int, float))
                     and not isinstance(
                         pending.get("armed_at"), bool)
                     else None),
    }


def load_snapshot(path=None):
    path = Path(path) if path else SNAPSHOT_PATH
    try:
        snap = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(snap, dict) or snap.get("schema") != SCHEMA:
        return None
    if not isinstance(snap.get("emblem_needed"), dict):
        return None
    return snap


def invalidate(path=None):
    """§404 reset_match 在进程重启接管时也会跑（19:04 实锤
    reset_all match 在 gate 前删快照，落盘预期连同验证集
    一起没了，恢复必 no_persisted）。保留 pending 预期与
    人员/装备验证集、只清 emblem 上下文：跨局串用由同局
    验证（关卡/人员/装备一致率）+ exact kind/stage 挡，
    不靠删文件。无 pending 才删文件。"""
    path = Path(path) if path else SNAPSHOT_PATH
    try:
        snap = _read_raw(path)
        pending = (snap or {}).get("pending_shop_expectation")
        if isinstance(pending, dict):
            snap["emblem_needed"] = {}
            _atomic_write(path, snap)
            return True
        path.unlink()
        return True
    except FileNotFoundError:
        return True
    except Exception:
        return False


def _ratio(recorded, current):
    if not recorded:
        return None
    inter = sum((Counter(recorded) & Counter(current)).values())
    return inter / len(recorded)


def _diff(recorded, current):
    """§430 差集 log：多重集 记录-当前（missing）与
    当前-记录（extra），拒绝时一眼定性混面/真异局。"""
    rec, cur = Counter(recorded), Counter(current)
    return (sorted((rec - cur).elements()),
            sorted((cur - rec).elements()))


def verify_same_match(snap, stage, personnel_names,
                      equipment_names):
    """同局验证纯函数。返回 (ok, detail)；detail 带记录/
    当前关卡与两项一致率，log 明细用。"""
    rec_stage = (snap or {}).get("stage")
    detail = {"recorded_stage": rec_stage,
              "current_stage": stage,
              "personnel_ratio": None,
              "equipment_ratio": None}
    rk, ck = _stage_key(rec_stage), _stage_key(stage)
    if rk is None or ck is None or ck < rk:
        detail["reason"] = "stage_regressed_or_unknown"
        return False, detail
    rec_people = [p.get("name") for p in
                  snap.get("personnel") or []
                  if isinstance(p, dict) and p.get("name")]
    cur_people = list(personnel_names or [])
    rec_equip = list(snap.get("equipment") or [])
    cur_equip = list(equipment_names or [])
    detail["personnel_ratio"] = _ratio(rec_people, cur_people)
    detail["equipment_ratio"] = _ratio(rec_equip, cur_equip)
    detail["personnel_recorded_n"] = len(rec_people)
    detail["equipment_recorded_n"] = len(rec_equip)
    (detail["personnel_missing"],
     detail["personnel_extra"]) = _diff(rec_people, cur_people)
    (detail["equipment_missing"],
     detail["equipment_extra"]) = _diff(rec_equip, cur_equip)
    if detail["personnel_ratio"] is None \
            or detail["personnel_ratio"] < MATCH_RATIO:
        detail["reason"] = "personnel_mismatch"
        return False, detail
    if detail["equipment_ratio"] is None \
            or detail["equipment_ratio"] < MATCH_RATIO:
        detail["reason"] = "equipment_mismatch"
        return False, detail
    detail["reason"] = "same_match"
    return True, detail


def load_verified_context(stage, board, state, path=None):
    """内存上下文缺失时读快照验证；通过返回 (context,
    detail)，否则 (None, detail)。当前人员读 board
    （game.last_board），装备读 state 账。"""
    snap = load_snapshot(path)
    if snap is None:
        return None, {"reason": "snapshot_missing_or_bad",
                      "current_stage": stage}
    people = [p["name"] for p in personnel_of(board)] \
        if board is not None else []
    ok, detail = verify_same_match(
        snap, stage, people, equipment_of(state))
    if not ok:
        return None, detail
    return snap["emblem_needed"], detail


def load_verified_shop_expectation(stage, board, state,
                                   path=None):
    """§363 重启恢复待消费商店预期：落盘预期存在且同局
    验证通过（关卡>=记录、人员/装备一致率>=75%）才返
    (exp, detail)；否则 (None, detail)。detail 带当前
    人员/装备读数个数，调用方据此分「数据未读到保留
    落盘」与「确证不符清除落盘」。当前商店 kind/stage
    与预期是否匹配由调用方再验，不在这里认领。"""
    exp = persisted_shop_expectation(path)
    if exp is None:
        return None, {"reason": "no_persisted_expectation",
                      "current_stage": stage}
    snap = load_snapshot(path)
    if snap is None:
        return None, {"reason": "snapshot_missing_or_bad",
                      "current_stage": stage,
                      "provenance": exp["source"]}
    people = [p["name"] for p in personnel_of(board)] \
        if board is not None else []
    equipment = equipment_of(state)
    ok, detail = verify_same_match(snap, stage, people,
                                   equipment)
    detail["provenance"] = exp["source"]
    detail["expectation_stage"] = exp["stage"]
    detail["current_personnel_n"] = len(people)
    detail["current_equipment_n"] = len(equipment)
    if not ok:
        return None, detail
    return exp, detail
