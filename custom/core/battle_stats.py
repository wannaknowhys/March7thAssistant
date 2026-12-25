"""§327 胜率/连胜统计（用户令：近期胜率<70% 或连胜低选跌跌撞撞）。

数据源两路：
1. hp 转场分类（主路）：prepare 快照 stage 推进时
   prev_hp->hp。实测每节点回复 +2（debug_history
   2026-12-18/19 两局全程 +2 封顶 100），故
   delta==2（或封顶 100 且 delta==0）=完美通关；
   delta<2=不完美（漏怪扣血吃掉回复）；delta>2=
   治疗污染（茶歇+20 等）判 unknown 不计入分母；
   99->100 delta==1 封顶截断与漏 1 血不可分，
   unknown。封顶 100 delta==0 存在漏 2 血被回复
   掩盖的可能，标 perfect_cap 计数但留痕。
2. 金币结算页「连胜×N」OCR 观测（辅路，游戏自带
   连胜数，tea283_after_claim 截图实锤行格式）：
   play_step 见结算页时解析记 log，不参与判定
   （原生 _watch_battle 可能内部点掉、观测不保证每关）。

委托判定（狼的诱惑二选一，用户 2026-12-19 定）：
近期 20 场已知结果完美率 <70% 或当前连胜 <=1
（连胜比较低）-> 跌跌撞撞II；否则完美连胜II。
已知样本 <5 不判定（返 None，调用方暂停不猜）。
首次启用从 debug_history.jsonl 回填历史转场
（source=debug_history_backfill，只回填一次）。
"""

import json
import re
import time
from pathlib import Path

RESULTS_PATH = Path("custom/data/battle_results.jsonl")
HISTORY_PATH = Path("custom/data/debug_history.jsonl")
RECENT_N = 20
MIN_KNOWN = 5
RATE_THRESHOLD = 0.70
LOW_STREAK = 1

COMMISSION_IMPERFECT = "跌跌撞撞II"
COMMISSION_PERFECT = "完美连胜II"
COMMISSION_HALO = "主角光环"
COMMISSION_LIMIT = "极限状态"


def decide_status_commission(status):
    """§505 狼委托[主角光环,极限状态]按 status 判定。

    用户 2026-12-24:只有一个能达成就选那个,否则选光环委托。
    可达只认 status 已达成证据,不预测未来掉血/升星:
    极限=小队生命<40 已成立;光环=3星主角光环角色
    已登场(halo_star>=3)。恰一达成选它;都达成/都未
    达成/不可判(hp或halo_star未知且另一未达成)选主角光环。
    返回 (选项名, 判定依据 dict)。
    """
    status = status or {}
    hp = status.get("hp")
    halo_star = status.get("halo_star")
    limit_ok = isinstance(hp, int) and hp < 40
    halo_ok = isinstance(halo_star, int) and halo_star >= 3
    if limit_ok and not halo_ok:
        choice, why = COMMISSION_LIMIT, "only_limit_achieved"
    elif halo_ok and not limit_ok:
        choice, why = COMMISSION_HALO, "only_halo_achieved"
    elif limit_ok and halo_ok:
        choice, why = COMMISSION_HALO, "both_achieved_default_halo"
    else:
        choice, why = COMMISSION_HALO, "none_achieved_or_unknown_default_halo"
    return choice, {"hp": hp, "halo_star": halo_star,
                    "status_stage": status.get("stage"),
                    "status_source": status.get("source"),
                    "limit_achieved": limit_ok,
                    "halo_achieved": halo_ok, "why": why}


def stage_index(stage):
    m = re.fullmatch(r"([123])-([1-9])", str(stage or ""))
    return int(m.group(1)) * 10 + int(m.group(2)) if m else None


def classify_transition(prev_stage, prev_hp, stage, hp):
    """stage 推进转场 -> 结果行 dict；非推进/新局/hp 未知返 None。"""
    pi, i = stage_index(prev_stage), stage_index(stage)
    if pi is None or i is None or i <= pi:
        return None
    if not isinstance(prev_hp, int) or not isinstance(hp, int):
        return None
    delta = hp - prev_hp
    if delta > 2:
        verdict = "unknown_heal"
    elif delta == 2:
        verdict = "perfect"
    elif hp >= 100 and delta == 0:
        verdict = "perfect_cap"
    elif hp >= 100 and delta == 1:
        verdict = "unknown_cap"
    else:
        verdict = "imperfect"
    return {"prev_stage": prev_stage, "stage": stage,
            "hp_before": prev_hp, "hp_after": hp,
            "hp_delta": delta, "verdict": verdict}


def summarize(rows, recent=RECENT_N):
    known = [r for r in rows
             if r.get("verdict") in
             ("perfect", "perfect_cap", "imperfect")]
    window = known[-recent:]
    perfect = sum(1 for r in window
                  if r["verdict"].startswith("perfect"))
    streak = 0
    for r in reversed(known):
        if r["verdict"].startswith("perfect"):
            streak += 1
        else:
            break
    return {"known_total": len(known),
            "recent_n": len(window),
            "recent_perfect": perfect,
            "perfect_rate": (perfect / len(window)
                             if window else None),
            "streak": streak}


def decide_commission(rows):
    """-> (选项名, summary)；样本不足返 (None, summary)。"""
    summary = summarize(rows)
    if summary["recent_n"] < MIN_KNOWN:
        return None, summary
    if (summary["perfect_rate"] < RATE_THRESHOLD
            or summary["streak"] <= LOW_STREAK):
        return COMMISSION_IMPERFECT, summary
    return COMMISSION_PERFECT, summary


def load_rows(path=None):
    path = Path(path or RESULTS_PATH)
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8",
                               errors="ignore").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def append_row(row, path=None):
    path = Path(path or RESULTS_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def record_transition(prev, snap, path=None):
    """hooks.snapshot_board stage 推进时调用；返 (row, summary)。"""
    if not prev or not snap:
        return None, None
    row = classify_transition(prev.get("stage"), prev.get("hp"),
                              snap.get("stage"), snap.get("hp"))
    if row is None:
        return None, None
    row.update(ts=time.strftime("%H:%M:%S"),
               source="hp_transition")
    append_row(row, path)
    return row, summarize(load_rows(path))


def backfill_from_history(history_path=None, path=None):
    """battle_results 不存在时从 debug_history 回填转场分类。

    debug_history 每节点多行，取每 (局,stage) 首个 hp：
    stage 回落视为新局，跨局转场不计。返回填行数。
    """
    path = Path(path or RESULTS_PATH)
    if path.exists():
        return 0
    history_path = Path(history_path or HISTORY_PATH)
    if not history_path.exists():
        return 0
    seq = []
    for line in history_path.read_text(
            encoding="utf-8", errors="ignore").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        key = (r.get("stage"), r.get("hp"))
        if stage_index(key[0]) is None \
                or not isinstance(key[1], int):
            continue
        if not seq or seq[-1] != key:
            seq.append(key)
    count = 0
    prev = None
    for stage, hp in seq:
        if prev is not None:
            row = classify_transition(prev[0], prev[1], stage, hp)
            if row is not None:
                row.update(ts=None,
                           source="debug_history_backfill")
                append_row(row, path)
                count += 1
        prev = (stage, hp)
    return count


def load_rows_with_backfill(path=None, history_path=None):
    backfill_from_history(history_path, path)
    return load_rows(path)


def parse_settlement_streak(texts):
    """金币结算行文本 -> {streak, losing_streak}；无连胜行返 None。"""
    labels = [re.sub(r"\s+", "", str(t or ""))
              for t in texts or []]
    if "金币结算总览" not in "".join(labels):
        return None
    # 逐标签解析：整页拼接会把右侧金币数粘到连胜数后
    # （连胜×5 + 金币3 -> ×53），不许拼。
    for label in labels:
        m = re.search(r"连胜[^\d]{0,3}(\d+)", label)
        if m:
            return {"streak": int(m.group(1)),
                    "losing_streak": 0}
        m = re.search(r"连败[^\d]{0,3}(\d+)", label)
        if m:
            return {"streak": 0,
                    "losing_streak": int(m.group(1))}
    return None
