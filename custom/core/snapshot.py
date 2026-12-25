"""custom 快照与调试状态（R6 自 hooks 抽出）：棋盘快照 / 失败落盘 / debug_state。

状态经参数传入（MatchState），函数体与抽取前逐字一致。
"""

import json
import time
from pathlib import Path


def _equip_count(state, slot):
    counts = getattr(state, "_equip_counts", None) or {}
    v = counts.get((slot.zone, slot.index))
    return slot.unit.equipment if v is None else v


def board_snapshot(board, state):
    from custom.strategies.bond_farm import bond_counts

    return {
        "stage": board.stage,
        "level": board.level,
        "gold": board.gold,
        "hp": board.hp,
        "field": [
            {"name": s.unit.name, "stars": s.unit.stars, "zone": s.zone,
             "equipment": _equip_count(state, s)}
            for s in board.field if s.unit
        ],
        "bench": [s.unit.name for s in board.slots if s.zone == "bench" and s.unit],
        "bond_counts": bond_counts(board, state),
        "worn": {k: list(v) for k, v in state.worn.items()},
        "owned_emblems": dict(state.owned_emblems),
        # §217 芯片状态随快照（感知新鲜 worn/score + 记账等级）
        "silver_wolf_chip": {
            "worn": getattr(state, "silver_wolf_chip_worn", None),
            "level": getattr(state, "silver_wolf_chip_level", None),
            "score": getattr(state, "silver_wolf_chip_score", None),
            "slot": getattr(state, "silver_wolf_chip_slot", None),
        },
        # §228 三类特殊件账 + 当前佩戴类别
        "silver_wolf_special": {
            "kind": getattr(state, "silver_wolf_special_kind", None),
            "chip_level": getattr(
                state, "silver_wolf_chip_level", None),
            "copier_level": getattr(
                state, "silver_wolf_copier_level", None),
            "sunglasses_level": getattr(
                state, "silver_wolf_sunglasses_level", None),
            "virus_level": getattr(
                state, "silver_wolf_virus_level", None),
        },
    }


def dump_failure(reason, snapshot):
    try:
        FAILURE_DIR.mkdir(parents=True, exist_ok=True)
        name = f"fail-{time.strftime('%Y%m%d-%H%M%S')}-{reason}.json"
        (FAILURE_DIR / name).write_text(
            json.dumps(snapshot, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


DEBUG_STATE = Path("custom/data/debug_state.json")


def _registry_view():
    """§463 toast 目标字段读注册表同一真相源，不另算。"""
    try:
        from custom.core.bond_targets import load_registry
        reg = load_registry()
        if not reg or not reg.get("enabled"):
            return None
        cur = reg.get("current")
        info = (reg.get("targets") or {}).get(cur) or {}
        queue = reg.get("queue") or []
        nxt = queue[1] if len(queue) > 1 else None
        return {"bond": cur, "need": info.get("need"),
                "status": info.get("status"),
                "fail_count": info.get("fail_count", 0),
                "difficulty": reg.get("difficulty"),
                "rank_target": reg.get("rank_target"),
                "next": nxt,
                "next_need": ((reg.get("targets") or {})
                              .get(nxt) or {}).get("need")}
    except Exception:
        return None


def write_debug_state(board, snap, state):
    """给 debug 悬浮窗的状态文件：目标/计数/成员有无/星徽记账。"""
    try:
        from custom.strategies import bond_farm

        target = bond_farm.pick_target(board, state)
        owned = bond_farm.owned_names(board)
        members = bond_farm._target_members(target) if target else []
        # §55：本局环境/策略改从 ChoiceMachine 显式状态读（模块镜像；
        # write_debug_state 拿不到 game）。读不到/从未记过则记 None，不崩。
        try:
            from custom.core import choice_machine as _cm55
            _env = _cm55.current_env()
            _strategy = _cm55.current_strategy()
        except Exception:
            _env = None
            _strategy = None
        # §217 debug 全链导出：mode/profile/幻月变体/elation
        # 阶段/芯片佩戴等级此前全缺，overlay 只能显示静态
        # stub（核心那刻夏、shortfall 0 与计数矛盾）。
        try:
            from custom.core import mode as _mode217
            _mode_name = _mode217.mode_name()
            _profile = (_mode217.elation_profile()
                        if _mode_name == "qianxing_elation"
                        else None)
        except Exception:
            _mode_name, _profile = None, None
        _elation_phase = None
        if _mode_name == "qianxing_elation":
            try:
                from custom.strategies.qianxing_elation import \
                    stage_phase
                _elation_phase = stage_phase(board)
            except Exception:
                _elation_phase = None
        _counts = snap.get("bond_counts") or {}
        if target and target.get("bond") in _counts:
            # shortfall 以场上自算计数为准，不用策略 stub 0。
            target = dict(target)
            target["shortfall"] = max(
                0, (target.get("need") or 0)
                - _counts[target["bond"]])
            target["hard"] = target["shortfall"] > 2
        _core = None
        if _mode_name == "phantom_farm":
            _core = "目标成员+花火/火花/阿哈"
        elif _mode_name == "qianxing_elation":
            _core = "火花/银狼LV.999/砂金·戏浪"
        _chip_snap = snap.get("silver_wolf_chip") or {}
        data = {
            "ts": time.strftime("%H:%M:%S"),
            "stage": snap.get("stage"),
            "level": snap.get("level"),
            "gold": snap.get("gold"),
            "hp": snap.get("hp"),
            "target": target,
            "counts_computed": snap.get("bond_counts"),
            "members_owned": [m for m in members if m in owned],
            "members_missing": [m for m in members if m not in owned],
            "emblems_recorded": dict(state.owned_emblems),
            "emblems_worn": {k: list(v) for k, v in state.worn.items()},
            "emblems_unknown": state.owned_unknown,
            "emblems_scanned": state.last_scan["identified"],
            "inventory_unknown_scan": state.last_scan["unknown"],
            "opening_attempts": state.opening_attempts,
            "spend_phase": getattr(state, "spend_phase", None),
            "coin_inventory": state.coin_inventory,
            "env": _env,
            "strategy": _strategy,
            "core": _core,
            "mode": _mode_name,
            "bond_target_registry": _registry_view(),
            "elation_profile": _profile,
            "phantom_variant": getattr(
                state, "phantom_variant", None),
            "elation_phase": _elation_phase,
            "silver_wolf_special": snap.get(
                "silver_wolf_special") or {
                "kind": getattr(
                    state, "silver_wolf_special_kind", None),
                "chip_level": getattr(
                    state, "silver_wolf_chip_level", None),
                "copier_level": getattr(
                    state, "silver_wolf_copier_level", None),
                "sunglasses_level": getattr(
                    state, "silver_wolf_sunglasses_level", None),
                "virus_level": getattr(
                    state, "silver_wolf_virus_level", None),
            },
            "silver_wolf_chip": {
                "worn": _chip_snap.get(
                    "worn",
                    getattr(state, "silver_wolf_chip_worn", None)),
                "level": _chip_snap.get(
                    "level",
                    getattr(state, "silver_wolf_chip_level", None)),
                "score": _chip_snap.get("score")
                if _chip_snap.get("score") is not None else
                getattr(state, "silver_wolf_chip_score", None),
                "slot": _chip_snap.get("slot")
                or getattr(state, "silver_wolf_chip_slot", None),
            },
        }
        tmp = DEBUG_STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(DEBUG_STATE)
        try:
            from custom.core import trace as _trace
            _trace.stash_state("board", board_snapshot(board, state))
            _trace.stash_state("debug", data)
        except Exception:
            pass
        _append_history(board, snap, state, data)
    except Exception:
        pass


HISTORY = Path("custom/data/debug_history.jsonl")


def _append_history(board, snap, state, data):
    """逐节点追加历史快照（2026-11-22 用户要求补 log：debug_state 覆盖写
    无历史、且无场上/备战名单，阵容全靠推演）。
    同一 (stage, phase, gold, hp) 签名只记一次，防 _prepare 多轮重复。"""
    try:
        sig = (data["stage"], data.get("spend_phase"), data["gold"],
               data["hp"], data["level"])
        if getattr(state, "_hist_sig", None) == sig:
            return
        state._hist_sig = sig
        row = {
            "ts": data["ts"],
            "stage": data["stage"],
            "level": data["level"],
            "gold": data["gold"],
            "hp": data["hp"],
            "phase": data.get("spend_phase"),
            "env": data.get("env"),
            "strategy": data.get("strategy"),
            "field": snap.get("field", []),
            "bench": [
                {"name": s.unit.name, "stars": s.unit.stars,
                 "equipment": _equip_count(state, s)}
                for s in board.slots if s.zone == "bench" and s.unit
            ],
            "inventory": data["coin_inventory"],
        }
        with HISTORY.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass
