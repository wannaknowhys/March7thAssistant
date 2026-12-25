"""策略模式开关（B 阶段）：custom/data/strategy_mode.json，mtime 缓存。

mode: "bond_farm"（默认，羁绊收集）
| "qianxing_elation"（§212 火花欢愉千星：前期火花 2 星、中间银狼999/
水砂有谁上谁、千星+欢愉双跑；先 A0-1 校准再拉 A6-1）
| "phantom_farm"（§416 elation 通用基座参数化追踪羁绊）。
§520 挤币大删：qianxing_coin/qianxing_cat 两 mode 退役，配置写
旧值走 mode_unknown 暂停不猜（不静默落 bond_farm）。
elation_profile: qianxing_elation 的目标 profile（§211 轴 1，局外选）：
"qianxing"（默认，千星优先、愿力顺带）| "phantom_wish"（幻月愿力优先，
只在愿力变体局激活增量）。缺失=qianxing；未知值 pause 不猜。
rank_target: 职级拨档目标敌人难度。strategy_mode.json 显式写 rank_target
时优先（0 = 不拨档）；键缺失时按模式取命名档（core/rank.py）：
qianxing_elation -> A0-1（校准期），phantom_farm -> A6-1，
bond_farm -> A6-1（敌人难度 43，旧缺省）。改文件即生效
（mtime 缓存），不用重启 loop。
phantom_need: phantom_farm 幻月目标档位（§455 用户改 A6-1 要
7 幻月）；缺失=9（旧 need9 任务），只认幻月档位 3/5/7/9，
未知值 pause 不猜。所有 need 消费者单点读 phantom_need()。
"""

import json
from pathlib import Path

MODE_BOND_FARM = "bond_farm"
MODE_ELATION = "qianxing_elation"
MODE_PHANTOM = "phantom_farm"  # §395 幻月刷羁绊；§416 千星通用基座参数化
# elation 基座集合：elation 本体 + phantom 参数化（§416 追踪
# 羁绊微调），分发直达 qianxing_elation，不再 bond_farm 骨架。
ELATION_BASE_MODES = frozenset({MODE_ELATION, MODE_PHANTOM})
ELATION_PROFILES = ("qianxing", "phantom_wish")

import json
from pathlib import Path

_PATH = Path("custom/data/strategy_mode.json")
_cache = None


# §101 第二块 pause helper 本地入口：真 pause 模块优先；旧离线
# stub 只有 inspect_pause 时退化为同义 pause（live 语义不变）。
class _PausedError(RuntimeError):
    _m7a_paused = True


def _none_pause(reason, /, game=None, **detail):
    try:
        from custom.core.pause import none_pause
        return none_pause(reason, game=game, **detail)
    except ImportError:
        try:
            from custom.core.pause import inspect_pause
        except ImportError:
            raise _PausedError("none_unknown:" + reason)
        return inspect_pause("none_unknown:" + reason, game=game,
                              **detail)


def _none_pause_raise(reason, /, game=None, **detail):
    _none_pause(reason, game=game, **detail)
    # §359 低监督模式:处置已完成,不 raise 杀 loop
    try:
        from custom.core import low_supervision as _fm359
        if _fm359.enabled():
            return
    except Exception as _fe359:
        if getattr(_fe359, "_m7a_paused", False):
            raise
    raise _PausedError("none_unknown:" + reason)


def _bounded_failure(counts, key, limit, reason, game=None, **detail):
    try:
        from custom.core.pause import note_bounded_failure
        return note_bounded_failure(counts, key, limit, reason,
                                    game=game, **detail)
    except ImportError:
        n = counts.get(key, 0) + 1
        if n >= limit:
            counts[key] = 0
            try:
                from custom.core.pause import inspect_pause
                inspect_pause(reason, game=game, key=str(key),
                               fails=n, limit=limit, **detail)
            except ImportError:
                raise _PausedError(reason)
            return True
        counts[key] = n
        return False


def _hook_pause_raise(reason, exc, /, game=None, **detail):
    try:
        from custom.core.pause import inspect_pause
        inspect_pause(reason, game=game, error=repr(exc)[:200],
                       **detail)
    except ImportError:
        pass
    # §359 低监督模式:处置已完成,不 raise 杀 loop
    try:
        from custom.core import low_supervision as _fm359
        if _fm359.enabled():
            return
    except Exception as _fe359:
        if getattr(_fe359, "_m7a_paused", False):
            raise
    raise _PausedError(reason) from exc



def _config():
    global _cache
    try:
        mtime = _PATH.stat().st_mtime
        if _cache is None or _cache[0] != mtime:
            _cache = (mtime, json.loads(_PATH.read_text(encoding="utf-8")))
        return _cache[1]
    except Exception as exc:
        # §101 第二块：配置读不到不静默换策略，pause 后 raise。
        _hook_pause_raise("mode_config_unreadable", exc)


def mode_name():
    """当前 mode 名（debug 导出用）；未知值原样返回不猜。"""
    return _config().get("mode")


def elation_base_mode():
    """elation 基座是否激活（elation 本体或 phantom 参数化）。"""
    return _config().get("mode") in ELATION_BASE_MODES


def phantom_mode():
    """§395 幻月刷羁绊模式是否激活。"""
    return _config().get("mode") == MODE_PHANTOM


PHANTOM_NEED_TIERS = (3, 5, 7, 9)


def parse_phantom_need(value):
    """纯解析 phantom_need 配置值：缺失(None)=9 旧任务；
    只认档位 3/5/7/9，其余抛 ValueError 由调用方 pause。"""
    if value is None:
        return 9
    need = int(value)
    if need not in PHANTOM_NEED_TIERS:
        raise ValueError(value)
    return need


def phantom_need():
    """§455/§462 phantom 目标 need 单点真相：注册表启用时
    读当前目标 need（最高档含大师之路，任意数字）；否则
    读配置 phantom_need 幻月档位。"""
    try:
        from custom.core.bond_targets import target_need
        need = target_need()
        if need is not None:
            return need
    except Exception:
        pass
    try:
        return parse_phantom_need(_config().get("phantom_need"))
    except Exception as exc:
        _hook_pause_raise("phantom_need_invalid", exc,
                          value=str(_config().get("phantom_need")))


def apply_pending_mode():
    """§395 待切换模式落盘生效：opening.begin（新局开局门）
    调用，本局中途接管不触发。pending_mode/pending_rank_target
    写回 mode/rank_target 并清 pending，原子写+清缓存，返新mode或None。"""
    global _cache
    cfg = dict(_config())
    pending = cfg.get("pending_mode")
    if not pending:
        return None
    cfg["mode"] = pending
    if "pending_rank_target" in cfg:
        cfg["rank_target"] = cfg.pop("pending_rank_target")
    cfg.pop("pending_mode", None)
    tmp = _PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    tmp.replace(_PATH)
    _cache = None
    return pending


def elation_mode():
    """火花欢愉千星模式（§212）是否激活。"""
    return _config().get("mode") == MODE_ELATION


def elation_profile():
    """目标 profile（§211 轴 1）：缺失=qianxing，未知 pause 不猜。"""
    value = _config().get("elation_profile")
    if value is None:
        return "qianxing"
    if value not in ELATION_PROFILES:
        _hook_pause_raise("elation_profile_invalid", ValueError(value),
                          value=str(value))
    return value


def strategy_name():
    """当前策略模块名（分发点用，不 import 策略模块，避循环）。

    elation 基座（elation/phantom）-> "qianxing_elation"；
    bond_farm/缺失 -> None（分发点走 bond_farm 原逻辑）。
    未知 mode 值（含 §520 退役的 qianxing_coin/qianxing_cat）
    不静默落 bond_farm：pause 后 raise。
    """
    mode = _config().get("mode")
    if mode in ELATION_BASE_MODES:
        return MODE_ELATION
    if mode in (None, MODE_BOND_FARM):
        return None
    _hook_pause_raise("mode_unknown", ValueError(mode), value=str(mode))


def rank_target():
    # §462 注册表难度单点：phantom+注册表启用时 rank_target
    # 以注册表为准（A6-1=43，将来切 A0-1 只改注册表）。
    if phantom_mode():
        try:
            from custom.core.bond_targets import current_target
            target = current_target()
            if target and target.get("rank_target"):
                return int(target["rank_target"])
        except Exception:
            pass
    cfg = _config()
    if "rank_target" in cfg:
        try:
            value = int(cfg["rank_target"])
        except Exception as exc:
                _hook_pause_raise("rank_target_invalid", exc,
                                 value=str(cfg["rank_target"]))
        return value if value > 0 else None
    # 无显式覆盖：按模式取命名档（core/rank.py）。
    from custom.core.rank import rank_target_for

    return rank_target_for(cfg.get("mode"))
