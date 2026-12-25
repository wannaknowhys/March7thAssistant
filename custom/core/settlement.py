"""custom 局终结算（R6 自 hooks 抽出）：胜局后按终局计数写 expected_done。

状态经参数传入（MatchState），函数体与抽取前逐字一致。
"""

import json
import re
import time

from custom.core.data import STATE_PATH
from custom.core.snapshot import board_snapshot, dump_failure
from custom.strategies.bond_farm import bond_counts


def settle(game, state):
    # §252 局终 game status 单点（通关/提前死/结束未知，每局一条）
    try:
        from custom.core.game_end_status import log_game_end
        _hp = getattr(getattr(game, "last_board", None), "hp", None)
        _reason = ("clear" if game.result else
                   "death" if _hp is not None and _hp <= 0 else "ended")
        log_game_end(game, state, _reason, result=bool(game.result))
    except Exception:
        pass
    if game.last_board is not None:
        try:
            snap = board_snapshot(game.last_board, state)
            if not game.result:
                dump_failure("match-loss", snap)
        except Exception:
            pass
    if not game.result or game.last_board is None:
        return
    from custom.strategies.bond_farm import bond_counts

    counts = bond_counts(game.last_board, state)
    rank_tier, enemy_rank = getattr(game, "_custom_rank", (None, None))
    task_state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    changed = False
    import re

    for t in task_state["tasks"]:
        if t["status"] != "pending":
            continue
        if t["group"] == "羁绊链路":
            try:
                req = int(t["required_count"])
            except (TypeError, ValueError):
                continue
            bond = t["bond"]
            if t["tier"] == "master_standard_only":
                if game.mode != "normal" or rank_tier is None or rank_tier < 6:
                    continue
        elif t["group"] == "预期收益/大师之路":
            m = re.match(r"通关时，激活(\d+)(.+?)羁绊$", t.get("title", ""))
            if not m:
                continue
            req = int(m.group(1))
            bond = m.group(2)
        else:
            continue
        if (counts.get(bond, 0) < req and state.last_panel.get(bond, 0) < req
                and state.last_panel_counts.get(bond, 0) < req):
            continue
        t["status"] = "expected_done"
        t["evidence"] = {
            "mode": game.mode,
            "rank_tier": rank_tier,
            "enemy_rank": enemy_rank,
            "final_counts": counts,
            "worn": {k: list(v) for k, v in state.worn.items()},
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        changed = True
    if changed:
        tmp = STATE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(task_state, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(STATE_PATH)
