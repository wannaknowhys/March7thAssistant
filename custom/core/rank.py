"""职级目标（纯决策）：命名职级 <-> 敌人难度，策略按模式选档。

敌人难度数值的核实来源（只收录已核实的三档，其余不编，需要时再补）：
- 1 = A0-1（最低）：上游 _select_lowest_rank 以 enemy_rank == 1 为终点。
- 6 = A1-1：调研 MD（Fandom Opponent 页）A1-1 累积敌人难度 6。
- 43 = A6-1：core/mode.py 旧注释「默认 43 = A6-1」。

目标按模式分：火花欢愉千星
（qianxing_elation，§212）校准期 A0-1、拉 A6 靠显式 rank_target=43；原策略
（bond_farm）保持旧缺省 A6-1，不回归。难度跟目的走，不跟 JSON 里的
魔法数字走。strategy_mode.json 显式写 rank_target 时仍优先覆盖。
§462 phantom_farm 难度以 bond_targets 注册表为单点
（当前 A6-1），本表仅作无注册表/无显式配置时回退。
"""

RANK_ENEMY = {"A0-1": 1, "A1-1": 6, "A6-1": 43}
RANK_TIER = {"A0-1": 0, "A1-1": 1, "A6-1": 6}
TARGET_BY_MODE = {"qianxing_elation": "A0-1", "bond_farm": "A6-1",
                  "phantom_farm": "A6-1"}

_DEFAULT_NAME = "A6-1"


def enemy_rank_of(name):
    """命名职级 -> 敌人难度；未知返回 None（不编造）。"""
    return RANK_ENEMY.get(name)


def tier_of(name):
    """命名职级 -> 档号（A0=0 … A6=6 … A8=8）；未知返回 None。"""
    return RANK_TIER.get(name)


def rank_target_for(mode):
    """模式 -> 拨档目标敌人难度。

    qianxing_elation（§212 校准期）-> 1（A0-1，最低）；其余/未知 -> 43（A6-1，
    与旧缺省一致）。返回恒为 int，不返回 None（不拨档只由 JSON 显式
    rank_target=0 表达，不由本函数表达）。
    """
    name = TARGET_BY_MODE.get(mode or "bond_farm", _DEFAULT_NAME)
    return RANK_ENEMY[name]


# §126 rank 持久化与恢复（2026-12-15 那刻夏卖不掉实锤）：
# game._custom_rank 只在开局职级页由原生写入一次（tasks/weekly/
# currency_wars.py:885），进程重启接管中途对局不再经过职级页，
# rank 恒 None，只在 A0-1 触发的守卫（field_sell_victim 等）
# 恒关。§76 过渡阶段状态机是棋盘推导、重启自然恢复，rank 不是。
# §127 起感知端优先：cycle_step 无观测值时点节点面板直读
# （core/rank_perception），落盘/配置只剩观测缓存与兜底，
# 感知失败 pause 不落回推导。解析三层，来源可查（log rank_resolved）：
# 1 observed：原生观测值，顺手落盘 custom/data/rank_state.json；
# 2 persisted：落盘恢复，stage 守卫（落盘 stage 须 ≤ 当前 stage，
#    防上一局残留冒充本局；新局 opening.begin 的 reset match
#    档还会清文件，双保险）；
# 3 config：配置目标推导（strategy_mode 的 rank_target/模式档，
#    即开局拨档所用同一来源）。推导不落盘——不许把推断洗成证据。
# 三层皆无（显式 rank_target 非已知档等）返回 (None, enemy, source)，
# 守卫保持 fail-closed，不猜。
import json as _json
import os as _os
import time as _time
from pathlib import Path as _Path

_RANK_STATE_PATH = _Path("custom/data/rank_state.json")
_TIER_BY_ENEMY = {v: RANK_TIER[k] for k, v in RANK_ENEMY.items()}
_last_persisted = None


def _stage_key(stage):
    try:
        a, b = str(stage).split("-", 1)
        return (int(a), int(b))
    except Exception:
        return None


def persist_rank(rank_tier, enemy_rank, stage):
    """观测值落盘（同值跳过，cycle_step 每轮调用不刷盘）。"""
    global _last_persisted
    key = (rank_tier, enemy_rank, stage)
    if key == _last_persisted:
        return True
    try:
        _RANK_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = _RANK_STATE_PATH.with_suffix(".json.tmp")
        tmp.write_text(_json.dumps(
            {"rank_tier": rank_tier, "enemy_rank": enemy_rank,
             "stage": stage, "ts": _time.time()}), encoding="utf-8")
        _os.replace(tmp, _RANK_STATE_PATH)
        _last_persisted = key
        return True
    except Exception:
        return False


def load_persisted_rank(stage):
    """读落盘 rank；stage 守卫不过/文件坏一律 None（不猜）。"""
    try:
        data = _json.loads(_RANK_STATE_PATH.read_text(encoding="utf-8"))
        tier, enemy = data["rank_tier"], data["enemy_rank"]
        if not isinstance(tier, int) or not isinstance(enemy, int):
            return None
        saved, now = _stage_key(data.get("stage")), _stage_key(stage)
        if saved is None or now is None or saved > now:
            return None
        return (tier, enemy)
    except Exception:
        return None


def clear_persisted_rank():
    global _last_persisted
    _last_persisted = None
    try:
        _RANK_STATE_PATH.unlink(missing_ok=True)
    except Exception:
        pass


def resolve_rank(game, stage):
    """-> (rank_tier, enemy_rank, source)。见上方三层口径。"""
    observed = getattr(game, "_custom_rank", None)
    if observed:
        try:
            tier, enemy = observed[0], observed[1]
        except Exception:
            tier = enemy = None
        if isinstance(tier, int) and (isinstance(enemy, int)
                                      or enemy is None):
            # §515 tier-only 观测（面板只给档名）：enemy 未知不
            # 落盘、不落回 config 推导冒充（config 档会把 A4 误
            # 判 A0 开守卫）。
            if isinstance(enemy, int):
                persist_rank(tier, enemy, stage)
            return (tier, enemy, "observed")
    saved = load_persisted_rank(stage)
    if saved is not None:
        return (saved[0], saved[1], "persisted")
    from custom.core.mode import rank_target
    enemy = rank_target()
    if enemy is None:
        return (None, None, "config_no_target")
    tier = _TIER_BY_ENEMY.get(enemy)
    return (tier, enemy, "config" if tier is not None
            else "config_unknown_tier")
