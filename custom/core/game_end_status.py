"""§252 每局结束 game status（2026-12-18 12:08 用户令）。

单点 log `game_end_status` 入 coin_log，半小时巡查逐局汇报：
局终原因（通关/提前死/弃局/结束未知）、stage 终点、HP/金/等级、
千星成员数与星级分布（如刷出 5 人 2 人 3 星）、欢愉/幻月档、
阿哈有无、火花/银狼星级、神迹买入数。入口两处：结算
（settlement.settle，on_match_result）与开局弃局
（match_machine AbandonOpeningStrategy）；state 旗去重每局一条，
reset_match 清旗。纯读 last_board + state 记账，读不到记 None
不编造；log 失败走 coin_actions._log 既有 log_loss 通道。
"""

QIANXING_MEMBERS = ("翡翠", "砂金·戏浪", "爻光", "知更鸟·晴歌",
                    "托帕&账账", "真珠")
ELATION_MEMBERS = ("火花", "花火", "爻光", "银狼LV.999",
                   "砂金·戏浪", "星神★阿哈")
PHANTOM_MEMBERS = ("火花", "真珠", "星期日", "绯英", "银狼LV.999",
                   "千冶·刃", "不死途")
AHA_NAMES = ("星神★阿哈", "星神☆阿哈")
ELATION_TIERS = (3, 4, 5, 6)
PHANTOM_TIERS = (3, 5, 7, 9)
REASON_ZH = {"clear": "通关", "death": "提前死了",
             "abandon": "弃局", "ended": "对局结束"}


def _tier(count, tiers):
    hit = [t for t in tiers if count is not None and count >= t]
    return max(hit) if hit else 0


def _units(board):
    """name -> {stars(最高), zone(场上优先)}；board None 返 {}。"""
    out = {}
    if board is None:
        return out
    for slot in getattr(board, "slots", ()) or ():
        unit = getattr(slot, "unit", None)
        if not unit or not getattr(unit, "name", None):
            continue
        zone = getattr(slot, "zone", None)
        cur = out.get(unit.name)
        stars = getattr(unit, "stars", None)
        if cur is None:
            out[unit.name] = {"name": unit.name, "stars": stars,
                              "zone": zone}
        else:
            if stars is not None and (cur["stars"] is None
                                      or stars > cur["stars"]):
                cur["stars"] = stars
            if zone != "bench":
                cur["zone"] = zone
    return out


def build_status(game, state, reason, result=None):
    board = getattr(game, "last_board", None)
    units = _units(board)
    counts = {}
    if board is not None:
        try:
            from custom.strategies.bond_farm import bond_counts
            counts = bond_counts(board, state) or {}
        except Exception:
            counts = {}
    members = [units[m] for m in QIANXING_MEMBERS if m in units]
    dist = {}
    for m in members:
        if m["stars"] is not None:
            dist[str(m["stars"])] = dist.get(str(m["stars"]), 0) + 1
    three = [m["name"] for m in members
             if m["stars"] is not None and m["stars"] >= 3]
    # bond_counts 读不到数据文件时本地成员表兜底（场上+星徽佩戴）
    field_names = {n for n, u in units.items() if u["zone"] != "bench"}
    worn = getattr(state, "worn", None) or {}
    def _local(members, bond):
        n = len(field_names & set(members))
        n += sum(1 for name in field_names
                 if bond in (worn.get(name) or ())
                 and name not in members)
        return n
    elation_n = counts.get("欢愉")
    if elation_n is None and board is not None:
        elation_n = _local(ELATION_MEMBERS, "欢愉")
    phantom_n = counts.get("幻月游戏")
    if phantom_n is None and board is not None:
        phantom_n = _local(PHANTOM_MEMBERS, "幻月游戏")
    miracles = list(getattr(state, "miracles_bought", None) or [])
    try:
        from custom.core import mode as _mode
        mode_name = _mode.mode_name()
        profile = (_mode.elation_profile()
                   if mode_name == "qianxing_elation" else None)
        rank_target = _mode.rank_target()
    except Exception:
        mode_name = profile = rank_target = None
    status = {
        "end_reason": reason,
        "end_reason_zh": REASON_ZH.get(reason, reason),
        "result": result,
        "stage": getattr(board, "stage", None),
        "hp": getattr(board, "hp", None),
        "gold": getattr(board, "gold", None),
        "level": getattr(board, "level", None),
        "mode": mode_name,
        "profile": profile,
        "rank_target": rank_target,
        "qianxing_count": len(members),
        "qianxing_members": members,
        "qianxing_stars_dist": dist,
        "qianxing_3star_count": len(three),
        "qianxing_3star": three,
        "elation_count": elation_n,
        "elation_tier": _tier(elation_n, ELATION_TIERS),
        "phantom_count": phantom_n,
        "phantom_tier": _tier(phantom_n, PHANTOM_TIERS),
        "phantom_variant": getattr(state, "phantom_variant", None),
        "aha_owned": any(n in units for n in AHA_NAMES),
        "spark_stars": (units.get("火花") or {}).get("stars"),
        "silver_wolf_stars": (units.get("银狼LV.999") or {}).get("stars"),
        "miracle_count": len(miracles),
        "miracles_bought": miracles,
    }
    # §462 目标追踪：目标羁绊终局计数（bond_counts 全羁绊）
    try:
        from custom.core.bond_targets import current_target
        _target = current_target()
    except Exception:
        _target = None
    if _target:
        status["bond_target"] = _target["bond"]
        status["bond_target_need"] = _target["need"]
        status["bond_target_count"] = counts.get(_target["bond"])
    status["summary"] = (
        "%s stage=%s HP=%s 金=%s Lv=%s 千星刷出%d人%d人3星 "
        "欢愉%d档(%s) 幻月%d档(%s) 阿哈%s 火花%s星 银狼%s星 神迹%d张"
        % (status["end_reason_zh"], status["stage"], status["hp"],
           status["gold"], status["level"], len(members), len(three),
           status["elation_tier"], elation_n,
           status["phantom_tier"], phantom_n,
           "有" if status["aha_owned"] else "无",
           status["spark_stars"], status["silver_wolf_stars"],
           len(miracles)))
    return status


def log_game_end(game, state, reason, result=None):
    """每局一条：state 旗去重，reset_match 清。返 status 或 None。"""
    if state is not None and getattr(state, "_game_end_logged", False):
        return None
    status = build_status(game, state, reason, result=result)
    if state is not None:
        state._game_end_logged = True
    from custom.core import coin_actions
    coin_actions._log("game_end_status", True, **status)
    # §462 失败计数/达成待领记账（早弃不计，>4 次换目标
    # 并 log 分类供汇报；记账失败显式 log 不吞）。
    try:
        from custom.core.bond_targets import record_game_result
        from custom.core.mode import phantom_mode
        if phantom_mode():
            record_game_result(
                reason, stage=status.get("stage"),
                hp=status.get("hp"),
                count=status.get("bond_target_count"),
                log=lambda a, ok, **d: coin_actions._log(a, ok, **d))
    except Exception as exc:
        coin_actions._log("bond_target_record_error", False,
                          error=repr(exc)[:200])
    return status
