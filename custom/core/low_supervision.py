"""低监督模式（§359，2026-12-19 用户批准）：无人值守默认处置表。

主线铁律是宁可暂停不要 fallback，靠 agent 巡查登记恢复；朋友机
没有巡查，暂停=死机。本模块是配置层隔离的第二套处置：仅当
data/low_supervision.json 的 low_supervision=true（导出包注入）或环境变量
M7A_LOW_SUPERVISION=1 时生效，主线默认关、行为零变更。

处置分类（按 pause reason 前缀/关键词）：
- first_seen 首遇登记类：不暂停，调用方按默认表自动选/跳过
  （神迹库外不买、黑市未知跳过、投资选 ranked 最优/全未知选
  第一张、茶歇选左对话卡、光环/控制台选偏序极大元无偏序选
  第一项），新选项写 data/low_supervision_candidates.jsonl 本地候选登记，
  朋友回传即可反哺主线登记库。
- perception/verify/contract 全部 continue_safe：§519 用户定
  永不半途弃局（主线从来不半途弃，处置表弃局是误引入）。
  调用方按恢复后安全收尾续跑，活锁靠各消费点跳过/抑制/
  闩锁落真动作硬推进；计数只作 log 观测。开局 1-1 命中集
  外重开是开局刷、不是半途弃局，不经本表。
"""

import json
import os
import time
from pathlib import Path

_CONFIG_PATH = Path("custom/data/low_supervision.json")
_CANDIDATES_PATH = Path("custom/data/low_supervision_candidates.jsonl")
_CACHE = {"loaded": False, "enabled": False, "config": {}}
_COUNTS = {}
_LAST_REASON = None
_LAST_CATEGORY = None
_LAST_TS = 0.0

_DEFAULTS = {
    "low_supervision": False,
    "same_reason_limit": 3,
}

_FIRST_SEEN_KEYS = (
    "first_seen", "first_encounter", "_undecided", "unknown_good",
    "buy_policy_pending", "no_ranked", "all_unknown", "all_vetoed",
    "blacklist_suspect", "tea_menu_undecided", "tea_dialogue_unknown",
    "miracle_first", "halo_", "console_", "special_shop",
)
_CONTRACT_KEYS = (
    "intent_mutex", "handler_error", "_error", "contract",
    "should_abandon_error", "invariant",
)
_VERIFY_KEYS = (
    "verify_fail", "verify_failed", "unverified", "bounded_retry",
    "equip_fail", "sell_fail", "buy_fail", "deploy_verify",
)


def _load():
    if _CACHE["loaded"]:
        return _CACHE
    cfg = dict(_DEFAULTS)
    try:
        raw = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            cfg.update(raw)
    except Exception:
        pass
    env = os.environ.get("M7A_LOW_SUPERVISION")
    if env is not None:
        cfg["low_supervision"] = env.strip() in ("1", "true", "True", "yes")
    _CACHE.update(loaded=True, enabled=bool(cfg.get("low_supervision")),
                  config=cfg)
    return _CACHE


def enabled():
    return _load()["enabled"]


def config():
    return dict(_load()["config"])


def classify(reason):
    """reason → first_seen/perception/verify/contract。"""
    r = str(reason or "")
    if any(k in r for k in _CONTRACT_KEYS):
        return "contract"
    if any(k in r for k in _FIRST_SEEN_KEYS):
        return "first_seen"
    if any(k in r for k in _VERIFY_KEYS):
        return "verify"
    return "perception"


def _log(action, ok, **kwargs):
    try:
        from custom.core.coin_actions import _log as _coin_log

        _coin_log(action, ok, **kwargs)
    except Exception:
        pass


def record_candidate(reason, detail=None):
    """首遇新选项写本地候选登记（jsonl 追加，失败不阻断）。"""
    try:
        _CANDIDATES_PATH.parent.mkdir(parents=True, exist_ok=True)
        entry = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                 "reason": str(reason), "detail": _jsonable(detail or {})}
        with _CANDIDATES_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return True
    except Exception:
        return False


def _jsonable(value):
    try:
        json.dumps(value, ensure_ascii=False)
        return value
    except Exception:
        if isinstance(value, dict):
            return {str(k): _jsonable(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [_jsonable(v) for v in value]
        return repr(value)[:200]


def disposition(reason, detail=None):
    """低监督模式统一处置入口。返回动作字符串，永不抛弃局。

    - first_seen → "auto_default"（调用方按默认表选/跳过）
    - perception/verify/contract → "continue_safe" 永不弃局
      （§517 全跳≠弃局；§519 用户定处置表弃局路径全删，
      contract 亦硬推进。计数只作 log 观测）
    非低监督模式调用本函数是编程错误，直接抛 AssertionError，
    防止主线误接处置表绕过暂停铁律。
    """
    if not enabled():
        raise AssertionError("low_supervision disposition called while disabled")
    global _LAST_REASON, _LAST_CATEGORY, _COUNTS, _LAST_TS
    category = classify(reason)
    # 窗口：streak 超 180 秒无新暂停视为已推进，清零。
    if time.monotonic() - _LAST_TS > 180:
        _COUNTS = {}
        _LAST_CATEGORY = None
    _LAST_TS = time.monotonic()
    key = str(reason)
    # §517 计数按 category 连续累计，不按 reason：活锁时
    # synth_preview_exhausted 与 intent_repeat_stuck 同为
    # perception 严格交替，旧口径 reason 一变计数清零。
    # 计数现仅 log 观测（perception 不弃局），活锁靠各
    # 消费点跳过/抑制解（合成抑制、商店关店闩锁）。
    # first_seen 是
    # 已处置推进，清 streak 不计数。
    if category == "first_seen":
        _COUNTS = {}
        _LAST_CATEGORY = None
        _LAST_REASON = key
        count = 0
    elif category == _LAST_CATEGORY:
        _COUNTS[category] = _COUNTS.get(category, 0) + 1
        _LAST_REASON = key
        count = _COUNTS[category]
    else:
        _COUNTS = {category: 1}
        _LAST_CATEGORY = category
        _LAST_REASON = key
        count = 1
    limit = int(config().get("same_reason_limit") or 3)
    if category == "first_seen":
        record_candidate(reason, detail)
        _log("low_supervision_disposition", True, reason=key,
             category=category, disposition_action="auto_default",
             count=count)
        return "auto_default"
    _log("low_supervision_disposition", True, reason=key, category=category,
         disposition_action="continue_safe", count=count, limit=limit)
    return "continue_safe"


def reset_counts():
    """新局清连续计数（跨局同 reason 不累计卡死判定）。"""
    global _LAST_REASON, _LAST_CATEGORY, _COUNTS
    _COUNTS.clear()
    _LAST_REASON = None
    _LAST_CATEGORY = None
    _SYNTH_SKIP.clear()
    _CHIP_SKIP.clear()
    _OVERFLOW_UNKNOWN_ATTEMPTS.clear()


# §517 合成对抑制（低监督模式专用）：同对预览/合成有界计数
# 达限 exhausted 后，disposition continue_safe 只跳过暂停
# 本身，计数清零后选对层下一轮原样再选同对——2026-12-24
# 朋友号 1-4 轮滑鞋+折叠小刀预览 mismatch 取消 9 次+，
# 每 3 次 exhausted+intent_repeat_stuck 交替（disposition
# 连续计数被交替 reason 重置，永不弃局），约 12 秒一次
# 活锁。低监督模式口径是尽量全跳：exhausted 即登记抑制该
# 对（本进程内，reset_counts 清），选对层排除、synthesize
# 入口拒绝，策略落到其他对/剥回/商店/开战继续推进。
# 主线不登记（§101 恢复后照常重试口径不变）。
_SYNTH_SKIP = set()


def _pair_key(names):
    if not names or len(names) != 2 or not all(names):
        return None
    return tuple(sorted(names))


def note_synth_pair_exhausted(names, reason=None):
    """exhausted 登记抑制；非低监督模式不登记返 False。"""
    key = _pair_key(names)
    if key is None or not enabled():
        return False
    if key not in _SYNTH_SKIP:
        _SYNTH_SKIP.add(key)
        _log("low_supervision_synth_pair_skipped", True,
             names=list(key), reason=reason)
    return True


def synth_pair_skipped(names):
    key = _pair_key(names)
    return key is not None and enabled() and key in _SYNTH_SKIP


def synth_skip_pairs():
    """已抑制对集合（低监督模式关时空集，选对层零变更）。"""
    return set(_SYNTH_SKIP) if enabled() else set()


# §541 芯片 uncertain 闩锁（低监督专用）：病毒防火墙
# unhandled_special_firewall（§313 outcome 未学）等 uncertain
# 意图每轮抢占仲裁、消费点 inspect_pause continue_safe 后
# 返 frame，整轮重算同意图活锁（朋友号 2-1 31 次+
# intent_repeat_stuck）。首次登记闩锁（本进程内，
# reset_counts 清），pending 不再抢占、消费点返 None
# 落其他意图/开战；key 含 worn_level，感知状态变了
# 新 key 重新评估。主线不登记、照旧暂停。
_CHIP_SKIP = set()


def note_chip_uncertain(key):
    """uncertain 登记闩锁；非低监督不登记返 False。"""
    if not key or not enabled():
        return False
    if key not in _CHIP_SKIP:
        _CHIP_SKIP.add(key)
        _log("low_supervision_chip_uncertain_skipped", True,
             key=[str(x) for x in key])
    return True


def chip_uncertain_skipped(key):
    return bool(key) and enabled() and key in _CHIP_SKIP


def synthesis_disabled():
    """§517 临时关合成开关（用户 2026-12-24 定：死循环先
    关合成解活锁，弱智难度不需要）。data/low_supervision.json
    disable_synthesis=true 且低监督模式开才生效；staging
    默认不带此键=关。恢复：切回自号关 low_supervision 时一并
    删 live 该键，或预览/计数修复验证后删键重启。"""
    return enabled() and bool(config().get("disable_synthesis"))


# §545 溢出未知卡低监督直卖尝试计数（低监督专用）：3-7
# 未知溢出卡 overflow_card_unknown continue_safe 活锁
# 75+ 次。消费点低监督直卖未知溢出卡本身落真动作；
# 同 stage+卡位尝试计数在此登记，达限闩锁返 None 交
# prepare 其他处理，不无限拖卖。主线不登记照旧暂停。
_OVERFLOW_UNKNOWN_ATTEMPTS = {}


def note_overflow_unknown_attempt(key):
    """登记一次直卖尝试返累计次数；非低监督返 0。"""
    if not key or not enabled():
        return 0
    _OVERFLOW_UNKNOWN_ATTEMPTS[key] = \
        _OVERFLOW_UNKNOWN_ATTEMPTS.get(key, 0) + 1
    return _OVERFLOW_UNKNOWN_ATTEMPTS[key]


def overflow_unknown_attempts(key):
    return _OVERFLOW_UNKNOWN_ATTEMPTS.get(key, 0) \
        if key and enabled() else 0
