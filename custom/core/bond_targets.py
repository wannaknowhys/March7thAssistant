"""§462 羁绊链路目标追踪注册表（单一真相源）。

用户 2026-12-21 拍板：易→难顺序，need 按最高档努力
（大师之路也算上，不封顶），部署 3-7 前肯定上羁绊、
过渡期羁绊优先；刷初始早弃局不计失败，正式局没做成
超过 4 次（第 5 次失败后）换下一个目标并汇报失败形态
（早死还是人不够）；通用强开局保留、fodder 不留；
公式简易按 gap 上限 3；通关后自动领红点。

注册表 data/bond_targets.json：current/queue/targets
{need,status,fail_count,history}/completed/rank_target。
完成状态只从链路界面感知回写（mark_completed），对局内
计数达成只记 pending_claim，不冒充完成。失败换目标：
旧目标 status=deferred 回队列尾部（不放弃，将来 A0-1
再刷），fail_count 清零、history 保留逐局分类。
注册表缺失/未启用时 current_target() 返 None，消费方
回退旧 phantom 幻月口径（低监督版/回滚安全）。
"""

import json
import time
from pathlib import Path

_PATH = Path(__file__).resolve().parent.parent / "data" \
    / "bond_targets.json"
_BONDS_PATH = Path(__file__).resolve().parent.parent / "data" \
    / "bonds.json"
_cache = None
_bonds_cache = None

FAIL_LIMIT = 4  # 超过 4 次没做成换下一个（第 5 次失败触发）


def _load():
    global _cache
    try:
        mtime = _PATH.stat().st_mtime
    except OSError:
        return None
    if _cache is None or _cache[0] != mtime:
        try:
            _cache = (mtime, json.loads(
                _PATH.read_text(encoding="utf-8")))
        except Exception:
            return None
    return _cache[1]


def _save(reg):
    global _cache
    tmp = _PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    tmp.replace(_PATH)
    _cache = None


def registry():
    return _load()


def enabled():
    reg = _load()
    return bool(reg and reg.get("enabled") and reg.get("current"))


def current_target():
    """当前目标 {bond, need, rank_target, difficulty} 或 None。"""
    reg = _load()
    if not reg or not reg.get("enabled"):
        return None
    bond = reg.get("current")
    entry = (reg.get("targets") or {}).get(bond) or {}
    if not bond or not entry.get("need"):
        return None
    return {"bond": bond, "need": int(entry["need"]),
            "rank_target": reg.get("rank_target"),
            "difficulty": reg.get("difficulty"),
            "status": entry.get("status")}


def target_bond(default="幻月游戏"):
    target = current_target()
    return target["bond"] if target else default


def target_need(default=None):
    target = current_target()
    return target["need"] if target else default


def _bonds():
    global _bonds_cache
    if _bonds_cache is None:
        try:
            _bonds_cache = json.loads(
                _BONDS_PATH.read_text(encoding="utf-8"))["bonds"]
        except Exception:
            _bonds_cache = {}
    return _bonds_cache


def bond_members(bond):
    return tuple((_bonds().get(bond) or {}).get("members") or ())


def bond_category(bond):
    return (_bonds().get(bond) or {}).get("category")


def bond_thresholds(bond):
    return tuple((_bonds().get(bond) or {}).get("thresholds")
                 or ())


def double_bond_bonus(recipient, field_names, bond):
    """§467 命定主角双计：接收者在场且是该羁绊成员时
    额外 +1（其羁绊提供 2 个计数）。读不到/不在场返 0
    不猜。计数消费者（bond_counts/bond_fill/星徽事实）
    共用此单点，不各写一份。"""
    if not recipient or not bond:
        return 0
    if recipient not in set(field_names or ()):
        return 0
    return 1 if recipient in set(bond_members(bond)) else 0

def classify_failure(reason, stage, hp, count, need):
    """失败形态分类（纯判定）：早死=没活到后期（提前死）；
    人不够=通关/活到 3-x 但计数未达 need。读不到记 unknown
    不猜。返 (kind, detail)。"""
    if reason == "death" or (hp is not None and hp <= 0):
        # §465 用户定: early_death 写第几关死的, death_stage
        # 显式字段进 history/event/log, 3-7 打输与早期死
        # 靠 death_stage 区分, 不新造分类名。
        return "early_death", {"stage": stage,
                               "death_stage": stage, "hp": hp,
                               "count": count, "need": need}
    if reason == "clear":
        return "not_enough", {"stage": stage, "hp": hp,
                              "count": count, "need": need,
                              "short": (need - count
                                        if count is not None
                                        and need is not None
                                        else None)}
    return "unknown", {"reason": reason, "stage": stage,
                       "hp": hp, "count": count, "need": need}


def record_game_result(reason, stage=None, hp=None, count=None,
                       log=None):
    """局终记账（game_end_status 单点调用）。

    早弃（abandon）不计；通关且计数>=need 记 pending_claim
    等链路页领奖确认，不计失败；其余正式局失败计数+1 并
    分类，超过 FAIL_LIMIT 换下一个目标（旧目标 deferred
    回队列尾）。返事件 dict 或 None（未启用/早弃）。"""
    reg = _load()
    if not reg or not reg.get("enabled"):
        return None
    if reason == "abandon":
        return None
    bond = reg.get("current")
    entry = (reg.get("targets") or {}).get(bond)
    if not bond or entry is None:
        return None
    need = entry.get("need")
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    if reason == "clear" and count is not None and need \
            and count >= need:
        entry["status"] = "pending_claim"
        entry.setdefault("history", []).append(
            {"ts": ts, "result": "achieved_pending_claim",
             "stage": stage, "hp": hp, "count": count,
             "need": need})
        _save(reg)
        event = {"bond": bond, "result": "achieved_pending_claim",
                 "count": count, "need": need}
        if log:
            log("bond_target_achieved", True, **event)
        return event
    kind, detail = classify_failure(reason, stage, hp, count,
                                    need)
    entry["fail_count"] = int(entry.get("fail_count") or 0) + 1
    entry.setdefault("history", []).append(
        {"ts": ts, "result": "failed", "kind": kind, **detail})
    event = {"bond": bond, "result": "failed", "kind": kind,
             "fail_count": entry["fail_count"], **detail}
    if entry["fail_count"] > FAIL_LIMIT:
        event["switched"] = _advance(reg, bond, "deferred")
    _save(reg)
    if log:
        log("bond_target_failed", True, **event)
        if event.get("switched"):
            log("bond_target_switched", True, **event)
    return event


def _advance(reg, bond, old_status):
    """当前目标移出队首：deferred 回尾部，completed 不回。
    返新目标名或 None（队列空）。"""
    queue = [b for b in reg.get("queue") or () if b != bond]
    entry = (reg.get("targets") or {}).get(bond) or {}
    entry["status"] = old_status
    entry["fail_count"] = 0
    if old_status == "deferred":
        queue.append(bond)
    reg["queue"] = queue
    reg["current"] = queue[0] if queue else None
    if reg["current"]:
        nxt = (reg.get("targets") or {}).get(reg["current"])
        if nxt is not None:
            nxt["status"] = "active"
    return reg["current"]


def mark_completed(bond, tasks_done=None, log=None):
    """链路页感知确认完成+领奖后回写，换下一个目标。"""
    reg = _load()
    if not reg:
        return None
    completed = reg.setdefault("completed", {})
    entry = completed.setdefault(bond, {})
    if tasks_done:
        entry["tasks_done"] = list(tasks_done)
    entry["claimed_ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
    nxt = None
    if reg.get("current") == bond:
        nxt = _advance(reg, bond, "completed")
    else:
        reg["queue"] = [b for b in reg.get("queue") or ()
                        if b != bond]
    _save(reg)
    if log:
        log("bond_target_completed", True, bond=bond, next=nxt)
    return nxt
