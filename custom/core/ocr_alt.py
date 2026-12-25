"""§88 OCR alternative match（2026-12-14 用户批准口径）。

名字未命中已知集时，按误读模式表生成候选原名；四条件全满足
才按候选角色处理，任一不满足走原 §79 首遇暂停。模式表从实证
样本长出来，不做编辑距离（§77 近似猜测已删，此为多证据放行）。

模式（变换步数 = 距离）：
- 首字漏读：已知名为误读名的后缀，漏 1-2 字，步数=漏字数
  （月七←三月七、光←爻光、鼓作气←一鼓作气）。
- 形近字替换：等长、差异位字对在形近表内，步数=替换位数
  （日露←白露、干冶·刃←千冶·刃、藿蕾←藿藿 §135
  2026-12-15 03:53 3-5 实证：头像藿藿 0.996 第二名
  0.547、神迹类假，四路全齐只差模式登记，用户批准入表）。
  形近表只收实证字对，结构上可加字对，新字对须有首遇
  确认样本才入表。
- 尾部数字漏读：已知名为误读名+1-2 位尾随数字，步数=漏
  位数（银狼LV.99←银狼LV.999，用户 2026-12-14 定性银狼
  SP 欢愉命途，OCR 少读一个 9）。只认数字尾巴，不做尾字
  漏读通则，防与首字漏读镜像误杀。
- 整名叠字（§529，2026-12-25 朋友号 2-4/1-5 实锤）：误读名
  =已知名整名重复一遍（火花火花←火花），步数=1。名字条
  OCR 把短名扫两遍；仍须头像/报价/边框多证据放行。
- 尾部多读 ASCII 字母（§119，2026-12-15 用户批准）：误读名
  =已知名+1-2 位尾随 ASCII 字母，步数=多读位数（椒丘Y
  ←椒丘，01:04 商店实证：头像/边框 3 档/报价 3 全对、
  神迹类分 -0.03 强反证，名字条多读一个 Y）。只认 ASCII
  字母尾巴，不做尾字多读通则。

放行四条件：
① 候选唯一且距离拉开：最小步数候选只有一个，且第二候选
   不存在或步数 ≥ 候选步数+2。
② 头像高度 match：模板分 ≥0.85 且领先第二名 ≥0.15，
   命中名 == 候选（冷启动无样本不放行，库慢慢 grow）。
③ 报价 == 图鉴费用（二星 3 倍）且边框色档 == 基础费用。
④ 无神迹红框文字反证：候选/误读名不在已知神迹集，且
   边框色档吻合费用色（神迹红框读不出费用色档，③已含此
   反证；无独立红框检测器，red_frame 显式传入时一票否决）。
"""

# 形近字对（无向）：实证种子 日/白（日露←白露）、干/千（干冶←千冶）、
# 蕾/藿（藿蕾←藿藿，§135）。
CONFUSABLE_PAIRS = (("日", "白"), ("干", "千"), ("蕾", "藿"))
_CONFUSABLE = {}
for _a, _b in CONFUSABLE_PAIRS:
    _CONFUSABLE.setdefault(_a, set()).add(_b)
    _CONFUSABLE.setdefault(_b, set()).add(_a)

PORTRAIT_MIN_SCORE = 0.85
PORTRAIT_MIN_LEAD = 0.15
DISTANCE_MARGIN = 2

# §297 加权编辑距离（2026-12-18 用户令）：模式表变操作代价表。
# 只在名字未精确命中、将要投否决票（未知暂停）之前算；
# happy path 精确命中不算。名字票门：最优分 ≤0.6 且与第二名
# 间隔 ≥0.8；名字票仍进 §197 四选三，不单独定身份。
WEIGHTED_MAX_SCORE = 0.6
WEIGHTED_MIN_MARGIN = 0.8
_COST_TAIL_EXTRA = 0.3     # 尾随数字/ASCII 多读或漏读（受限，见下）
_COST_HEAD_DROP = 0.5      # 首字漏读/字（前两字）
_COST_CONFUSABLE = 0.4     # 形近表内替换
_COST_ORDINARY = 1.0       # 普通替换/插入/删除
_COST_DIGIT = 2.0          # 数字替换/增删：语义本身，贵价堵删+插绕行


def _tail_extra_cheap(extra_char, owner, other):
    """尾随多读/漏读一位是否便宜（0.3）。

    数字：对方名无数字（白露0←白露，金币图标扫成 0），或
    多读位与前一位同数字（银狼LV.99←银狼LV.999 少读一个
    重复 9）。LV.2→LV.3 式删尾数字再插新数字：删位前一位
    是 '.' 非同数字、对方有数字，两步都贵，绕不过。
    ASCII 字母：对方名无 ASCII（椒丘Y←椒丘）。"""
    if extra_char.isdigit():
        if not any(c.isdigit() for c in other):
            return True
        return len(owner) >= 2 and owner[-2] == extra_char
    if extra_char.isascii() and extra_char.isalpha():
        return not any(c.isascii() and c.isalpha() for c in other)
    return False


def weighted_distance(bare, known):
    """误读名 bare 到已知名的加权编辑距离（DP）。

    操作代价见上表；数字替换/增删贵价（LV.2/LV.3、4费/5费
    的数字是语义），尾随受限便宜位防删+插绕行。"""
    if not bare or not known:
        return float("inf")
    if bare == known:
        return 0.0
    # §529 整名叠字：bare=known 整名重复，单步代价 0.5
    # （过 ≤0.6 名字票门，仍进四选三不单独定身份）。
    if bare == known + known:
        return 0.5
    n, m = len(known), len(bare)
    # dp[i][j] = known[:i] 变 bare[:j] 的代价。
    dp = [[float("inf")] * (m + 1) for _ in range(n + 1)]
    dp[0][0] = 0.0
    for i in range(n + 1):
        for j in range(m + 1):
            cur = dp[i][j]
            if cur == float("inf"):
                continue
            if i < n and j < m:  # 匹配/替换
                a, b = known[i], bare[j]
                if a == b:
                    cost = 0.0
                elif a.isdigit() or b.isdigit():
                    cost = _COST_DIGIT
                elif b in _CONFUSABLE.get(a, ()):
                    cost = _COST_CONFUSABLE
                else:
                    cost = _COST_ORDINARY
                dp[i + 1][j + 1] = min(dp[i + 1][j + 1], cur + cost)
            if i < n:  # 删除 known[i]（OCR 漏读）
                a = known[i]
                if i == n - 1 and _tail_extra_cheap(a, known, bare):
                    cost = _COST_TAIL_EXTRA
                elif a.isdigit():
                    cost = _COST_DIGIT
                elif i < 2:
                    cost = _COST_HEAD_DROP
                else:
                    cost = _COST_ORDINARY
                dp[i + 1][j] = min(dp[i + 1][j], cur + cost)
            if j < m:  # 插入 bare[j]（OCR 多读）
                b = bare[j]
                if j == m - 1 and _tail_extra_cheap(b, bare, known):
                    cost = _COST_TAIL_EXTRA
                elif b.isdigit():
                    cost = _COST_DIGIT
                else:
                    cost = _COST_ORDINARY
                dp[i][j + 1] = min(dp[i][j + 1], cur + cost)
    return round(dp[n][m], 3)


def weighted_candidates(bare, known_names):
    """全部候选 [(加权分, 已知名)] 按分升序（只算将否决时）。"""
    out = [(weighted_distance(bare, known), known)
           for known in known_names or () if known != bare]
    out.sort(key=lambda t: (t[0], t[1]))
    return out


def weighted_alt(bare, known_names):
    """名字票判定：返 (分, 第二分, 候选名) 或 (None, reason...)。

    门：最优 ≤0.6 且间隔 ≥0.8。返 dict 便于 log 记连续分。"""
    cands = weighted_candidates(bare, known_names)
    if not cands:
        return {"ok": False, "candidate": None, "score": None,
                "second_score": None, "reason": "no_candidate"}
    score, candidate = cands[0]
    second = cands[1][0] if len(cands) > 1 else None
    ok = score <= WEIGHTED_MAX_SCORE and (
        second is None or second - score >= WEIGHTED_MIN_MARGIN)
    return {"ok": ok, "candidate": candidate, "score": score,
            "second_score": second,
            "reason": "pass" if ok else "weighted_gate_fail"}


def _pattern_steps(bare, known):
    """误读名 bare 到已知名的模式步数与模式名；不合模式返回 None。"""
    if not bare or not known or bare == known:
        return None
    # 整名叠字（§529）：误读名=已知名重复一遍。
    if bare == known + known:
        return 1, "整名叠字"
    # 首字漏读：已知名以误读名为后缀，漏 1-2 字。
    if known.endswith(bare) and 1 <= len(known) - len(bare) <= 2:
        return len(known) - len(bare), "首字漏读"
    # 尾部数字漏读：已知名 = 误读名 + 1-2 位尾随数字。
    if known.startswith(bare):
        tail = known[len(bare):]
        if 1 <= len(tail) <= 2 and tail.isdigit():
            return len(tail), "尾部数字漏读"
    # 尾部多读 ASCII 字母（§119）：误读名 = 已知名 + 1-2 位
    # 尾随 ASCII 字母（椒丘Y←椒丘）。
    if bare.startswith(known):
        tail = bare[len(known):]
        if 1 <= len(tail) <= 2 and tail.isascii() and tail.isalpha():
            return len(tail), "尾部多读ASCII字母"
    # 形近字替换：等长，差异位全在形近表内。
    if len(known) == len(bare):
        diffs = [(a, b) for a, b in zip(bare, known) if a != b]
        if diffs and all(b in _CONFUSABLE.get(a, ()) for a, b in diffs):
            return len(diffs), "形近字替换"
    return None


def alt_candidates(bare, known_names):
    """全部模式候选 [(步数, 模式, 已知名)]，按步数升序。"""
    out = []
    for known in known_names or ():
        hit = _pattern_steps(bare, known)
        if hit is not None:
            out.append((hit[0], hit[1], known))
    out.sort(key=lambda t: (t[0], t[2]))
    return out


def alt_match(bare, *, chars, known_miracles=(), price=None, border=None,
              stars=1, portrait_name=None, portrait_score=None,
              portrait_second=None, red_frame=False):
    """判定误读名能否按候选角色放行。

    chars: {角色名: {cost,...}}；候选池 = 角色名 ∪ 已知神迹名
    （神迹名参与距离竞争防误杀，但候选本身必须是角色）。
    返回 dict: ok, candidate, pattern, steps, second_steps, reason。
    """
    pool = set(chars or ()) | set(known_miracles or ())
    cands = alt_candidates(bare, pool)
    base = {"ok": False, "candidate": None, "pattern": None,
            "steps": None, "second_steps": None, "reason": None}
    if not cands:
        base["reason"] = "no_candidate"
        return base
    steps, pattern, candidate = cands[0]
    second_steps = cands[1][0] if len(cands) > 1 else None
    base.update(candidate=candidate, pattern=pattern, steps=steps,
                second_steps=second_steps)
    # ① 唯一且距离拉开（同为最小步数的第二候选即不唯一）。
    if second_steps is not None and second_steps < steps + DISTANCE_MARGIN:
        base["reason"] = "not_unique_or_close"
        return base
    # 候选必须是角色（神迹名候选走 §79 神迹流程，不在此放行）。
    if candidate not in (chars or {}):
        base["reason"] = "candidate_not_character"
        return base
    # ④ 神迹反证。§106：red_frame=None=类证据无法判定（模板库
    # 空/crop 缺失），不提供反证、不放行，走 §79 首遇暂停。
    if red_frame is None:
        base["reason"] = "miracle_class_unknown"
        return base
    if red_frame or bare in set(known_miracles or ()):
        base["reason"] = "miracle_counter_evidence"
        return base
    # ② 头像高度 match。
    if (portrait_name != candidate or portrait_score is None
            or portrait_score < PORTRAIT_MIN_SCORE
            or portrait_second is None
            or portrait_score - portrait_second < PORTRAIT_MIN_LEAD):
        base["reason"] = "portrait_not_high_match"
        return base
    # ③ 报价与边框色吻合。
    char_cost = (chars.get(candidate) or {}).get("cost")
    expected = char_cost * (3 ** (stars - 1)) if char_cost else None
    if expected is None or price != expected or border != char_cost:
        base["reason"] = "price_border_mismatch"
        return base
    base["ok"] = True
    base["reason"] = "pass"
    return base


def supply_card_bonds(frame, point):
    """补给卡羁绊行读数（§472）：名字点上方羁绊区 texts。

    几何实证（2026-12-22 3-3 暂停截图离线喂帧）：装备版名字
    点 (x,566)、羁绊行中心 y453/489/526；星徽版名字点
    (x,516)、第三行中心约 y475。区 (x-129,y-150,x+129,y-25)
    两版都收全羁绊行且不吞名字条。读不到返空 tuple
    （unknown，不是无羁绊）。
    """
    x, y = point
    try:
        return tuple(label.text for label in
                     frame.texts((x - 129, y - 150, x + 129, y - 25))
                     if label.text)
    except Exception:
        return ()


def supply_name_resolve(raw, chars, card_bonds):
    """补给卡名还原（§472）：精确命中直通；误读名须双票。

    票一名字：weighted_alt 门（最优 ≤0.6 且间隔 ≥0.8，
    §297 同门不放宽）；票二羁绊：卡面羁绊集与候选
    bonds+independent 集等值（克拉拉卡面含独立羁绊
    机心巧匠，§472 截图实证）。任一不合返 ok=False，
    调用方走原 None 暂停，不猜。背景：3-3 藿藿误读藿蕾，
    characters 查不到、边框费用几何读不到 → 费用 None 暂停；
    藿蕾→藿藿加权 0.4/第二 2.0，卡面治疗/能量/小小巨人
    与图鉴等值。
    """
    base = {"ok": False, "candidate": None, "route": None,
            "score": None, "second_score": None, "reason": None}
    if not raw or not chars:
        base["reason"] = "empty_input"
        return base
    if raw in chars:
        base.update(ok=True, candidate=raw, route="exact",
                    reason="pass")
        return base
    hit = weighted_alt(raw, chars.keys())
    base.update(candidate=hit["candidate"], score=hit["score"],
                second_score=hit["second_score"])
    if not hit["ok"]:
        base["reason"] = "weighted_gate_fail"
        return base
    info = chars.get(hit["candidate"]) or {}
    expected = set(info.get("bonds") or ()) | set(
        info.get("independent") or ())
    if not card_bonds or set(card_bonds) != expected:
        base["reason"] = "bond_vote_mismatch"
        return base
    base.update(ok=True, route="weighted_bond", reason="pass")
    return base
