"""§451 棋盘等级感知单点（custom/core/board_level.py）。

实锤（2026-12-21 19:44 3-2，幻月 9/9）：board_reading
暂停子读数只有 level。暂停截图 Lv.9 清晰、人口 10/11
（宝钻人口加成，capacity 子读数 (10,11) 正常，与 level
无关）。用暂停截图在 .98 复现原生 Frame.level 三路：
整屏 OCR 在 BOARD_LEVEL 区只读到「LV」（大字 9 漏检），
局部 recognition_only 读「Ly.9」被原生 pattern Lv 拒绝
（v→y OCR 变体），局部 single_line 返 None。三路全灭，
prepare 2/4/8 退避重读新鲜帧同病，暂停。

最终形态同 §220 刷新价：等级只有一个感知真相，读法
修正进感知单点，不在决策层加例外。本模块只在
board.level 为 None 时有界重读（最多 4 次局部 OCR）：
原生区 recognition（容 v/y 变体）+ 高区 recognition +
宽区 recognition + 宽区 single。≥2 路一致且无冲突才
接受；与 capacity 冲突（level>capacity，人口加成只会
让 capacity≥level）拒绝。单路/冲突返 None 走原退避/
暂停，不猜。votes 原样交调用方 log，暂停带子读数。
"""

import re

# Lv 的 OCR 变体：v→y（Ly.9 实锤）、L.9（v 漏读，宽区实锤）。
_PATTERN = re.compile(r"L[vVyY]?\.?([3-9]|10)", re.IGNORECASE)
# 宽区 single_line 只读大字本身（实锤读「9」）。
_DIGIT = re.compile(r"([3-9]|10)")

# (vote 名, ROI, recognition_only, pattern)
# 原生 BOARD_LEVEL=(242,881,352,932) 底部切大字下半截；
# 高区上移 11px 实锤读 LV.9；宽区实锤 recog L.9/single 9。
_READS = (
    ("native_recog", (242, 881, 352, 932), True, _PATTERN),
    ("tall_recog", (242, 870, 352, 932), True, _PATTERN),
    ("wide_recog", (230, 870, 365, 945), True, _PATTERN),
    ("wide_single", (230, 870, 365, 945), False, _DIGIT),
)


def level_votes(frame, capacity=None):
    """有界重读等级，返回 (level, votes)。

    votes 值是各路解析出的 int / None / error 串；raw 原文
    以 "<name>_raw" 并记，暂停时可直接定性哪路读成什么。
    """
    votes = {}
    for name, area, recog, pattern in _READS:
        try:
            raw = frame.read_local(area, recognition_only=recog)
        except Exception as exc:
            votes[name] = "error:" + repr(exc)[:80]
            votes[name + "_raw"] = None
            continue
        votes[name + "_raw"] = raw
        match = pattern.fullmatch(raw or "")
        votes[name] = int(match[1]) if match else None
    vals = [v for k, v in votes.items()
            if not k.endswith("_raw") and isinstance(v, int)]
    if len(vals) >= 2 and len(set(vals)) == 1:
        level = vals[0]
        if capacity is not None and level > capacity:
            votes["capacity_conflict"] = capacity
            return None, votes
        return level, votes
    return None, votes
