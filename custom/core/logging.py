"""custom 日志层（R1 自 bond_farm/hooks 抽出）：jsonl 落盘与去重。

所有写入自带异常兜底，绝不影响主流程；日志形状与抽取前逐字一致。
"""

import json
import time
from pathlib import Path

# §100 log 通道失败累积计数：观测层失败仍静默（不拖死 loop），
# 但计数落 custom/data/log_loss.json 供巡查每半小时查（非零报）。
LOG_LOSS_PATH = Path("custom/data/log_loss.json")
_LOG_LOSS = {}


def json_default(obj):
    """§147 log 序列化兜底：字段类型怪只降级该字段，不丢整条。

    实锤：shop_slot_empty 返 numpy bool（非 Python bool），带
    slot_gone 的三条翡翠暂停 log 被 json.dumps 整条抛掉，
    log_loss total=3。numpy 标量有 .item() 转原生类型；
    set/frozenset/Path 转 list/str；其余 repr 带类型名留证。
    """
    item = getattr(obj, "item", None)
    if callable(item):
        try:
            return item()
        except Exception:
            pass
    if isinstance(obj, (set, frozenset)):
        return list(obj)
    if isinstance(obj, Path):
        return str(obj)
    return "<%s:%s>" % (type(obj).__name__, repr(obj)[:160])


def dumps(obj):
    """log 专用 json.dumps：ensure_ascii=False + json_default 兜底。"""
    return json.dumps(obj, ensure_ascii=False, default=json_default)


def note_log_loss(channel, error=None):
    """记一次 log 通道失败（累积+落盘，自身失败静默）。"""
    try:
        _LOG_LOSS[channel] = _LOG_LOSS.get(channel, 0) + 1
        LOG_LOSS_PATH.parent.mkdir(parents=True, exist_ok=True)
        LOG_LOSS_PATH.write_text(dumps(
            {"counts": _LOG_LOSS, "total": sum(_LOG_LOSS.values()),
             "last_channel": channel,
             "last_error": repr(error)[:200] if error else None,
             "ts": time.strftime("%Y-%m-%d %H:%M:%S")}), encoding="utf-8")
    except Exception:
        pass


def log_loss_counts():
    return dict(_LOG_LOSS)


def reset_match():
    """§100 跨局清 log 去重集（同 stage/event 新局不被旧局去重吞）。"""
    _SHOP_LOGGED.clear()
    _DEPLOY_LOGGED.clear()
    _CHOICE_LOGGED.clear()

from custom.core.data import DATA

SHOP_LOG = DATA / "shop_log.jsonl"
DEPLOY_LOG = DATA / "deploy_log.jsonl"
CHOICE_LOG = DATA / "choice_log.jsonl"
SELL_LOG = DATA / "sell_log.jsonl"
OPENING_LOG = DATA / "opening_log.jsonl"
BENCH_LOG = DATA / "bench_log.jsonl"
GUARD_LOG = DATA / "guard_log.jsonl"
PROBE_LOG = DATA / "probe_log.jsonl"
INVESTMENT_VIEW_LOG = DATA / "investment_view_log.jsonl"
REROLL_LOG = DATA / "reroll_log.jsonl"
MACHINE_LOG = DATA / "machine_log.jsonl"


def log_machine(entry):
    """状态机重构步骤 0（基线观测）：每轮记 perceive → state → transition → verify。

    落 machine_log.jsonl（单独文件，不进 coin_log，避免 equip-fail-watch
    cron 把观测行误判为失败）。所有写入自带异常兜底，绝不影响主流程。
    """
    try:
        MACHINE_LOG.parent.mkdir(parents=True, exist_ok=True)
        with MACHINE_LOG.open("a", encoding="utf-8") as f:
            f.write(dumps({"ts": time.strftime("%H:%M:%S"), **entry}) + "\n")
        try:
            from custom.core import trace as _trace
            _trace.record("machine", entry.get("kind"), entry)
            _trace.stash_state("perceive", entry.get("perceive"))
            _trace.stash_state("machine_state", entry.get("state"))
            _trace.stash_state("transition", entry.get("transition"))
        except Exception:
            pass
    except Exception as exc:
        note_log_loss("machine_log", exc)


def append_jsonl(path, obj):
    try:
        with path.open("a", encoding="utf-8") as f:
            f.write(dumps(obj) + "\n")
    except Exception as exc:
        note_log_loss("append_jsonl:" + Path(path).name, exc)


_SHOP_LOGGED = set()


def _log_shop(board, event, detail):
    try:
        key = (board.stage, event, detail.get("refreshes"), detail.get("gold"), detail.get("price"))
        if key in _SHOP_LOGGED:
            return
        _SHOP_LOGGED.add(key)
        with SHOP_LOG.open("a", encoding="utf-8") as f:
            f.write(dumps({"stage": board.stage, "event": event, **detail}) + "\n")
    except Exception as exc:
        note_log_loss("shop_log", exc)


_DEPLOY_LOGGED = set()


def _log_deploy(board, event, detail):
    key = (board.stage, event)
    if key in _DEPLOY_LOGGED:
        return
    _DEPLOY_LOGGED.add(key)
    try:
        with DEPLOY_LOG.open("a", encoding="utf-8") as f:
            f.write(dumps({"stage": board.stage, "event": event, **detail}) + "\n")
    except Exception:
        pass


_CHOICE_LOGGED = set()


def log_choice(stage, kind, available, choice):
    """投资环境/策略的可选与选择落 choice_log.jsonl（用户 2026-11-21 定）。同内容去重（B7）。"""
    try:
        key = (stage, kind, choice, tuple(available) if available else ())
        if key in _CHOICE_LOGGED:
            return
        _CHOICE_LOGGED.add(key)
        with CHOICE_LOG.open("a", encoding="utf-8") as f:
            f.write(dumps({"stage": stage, "kind": kind,
                                "available": list(available) if available else [],
                                "choice": choice}) + "\n")
    except Exception:
        pass


def log_sell(stage, unit, caller):
    """底层出售函数打点：谁卖了谁、从哪条路径卖的，落 sell_log.jsonl。"""
    try:
        with SELL_LOG.open("a", encoding="utf-8") as f:
            f.write(dumps({"stage": stage, "event": "sell", "unit": unit,
                                "trigger": caller}) + "\n")
    except Exception:
        pass


def log_shop_refresh(stage, price, gold_before, gold_after, confirmed, caller):
    """底层刷新函数打点：任何路径触发的商店刷新都落 shop_log.jsonl。"""
    try:
        with SHOP_LOG.open("a", encoding="utf-8") as f:
            f.write(dumps({"stage": stage, "event": "refresh-pressed",
                                "trigger": caller, "price": price,
                                "gold_before": gold_before, "gold_after": gold_after,
                                "confirmed": confirmed}) + "\n")
    except Exception:
        pass


def log_opening(entry):
    try:
        entry = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), **entry}
        with OPENING_LOG.open("a", encoding="utf-8") as f:
            f.write(dumps(entry) + "\n")
    except Exception:
        pass
