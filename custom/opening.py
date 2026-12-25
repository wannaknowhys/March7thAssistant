"""开局状态机（R6）：邀请命中定目标 / 整组刷新 / 放弃重开的唯一决策点。

原先散在 L2 三处（_choose_investment 开局门+命中判定、_choice_option
选卡记账、BOARD 页放弃检查），现合一到这里，L2 只在原处薄调用：

- begin(game, frame)：开局门通过后清局状态、读邀请与标题，返回
  (是否启用开局刷, frame, 刷新前标题, 是否需要整组刷新)。
- resolve(game, frame, titles_before, refreshed)：刷新后判定命中，
  记 opening 日志、定目标并换阵容；返回 (frame, 命中的羁绊或 None)。
  未命中时由 L2 置放弃标志。
- note_pick(text, stage)：选定卡片后的星徽记账与邀请定目标。
- should_abandon()：目标未定才放弃重开。

状态机无自有字段：状态在 hooks.state（attempts/target）与 game 标志上，
与抽取前一致。
"""

from custom.core.data import (DIAMOND_NOBLE_TITLES, pending_invites,
                              resolve_opening_hit)
from custom.core.logging import log_opening
from custom.core.perception import read_titles_with_retry


def _hooks():
    from custom import hooks

    return hooks


def begin(game, frame):
    hooks = _hooks()
    from custom.core.mode import apply_pending_mode
    apply_pending_mode()  # §395 新局才切待切换模式
    # §111：总重置清一切跨局残旗（含 §58/§63 弃局旗，旧版
    # reset_match 不清、begin 手工补清，现统一走 reset_all）。
    hooks.reset_match(game)
    invites = pending_invites()
    # elation 基座命中集小，8 次上限会漏废局（2026-11-22 实跑：
    # 第 9 次开局因上限被放行增发货币）；基座不限次数刷到命中为止
    # （phantom 只认目标邀请/概念股，cap8 会放行错局）。
    from custom.core.mode import elation_base_mode

    cap = 999 if elation_base_mode() else hooks.OPENING_CAP
    if not invites or hooks.OPENING_ATTEMPTS >= cap:
        return False, frame, (), False
    frame, titles = read_titles_with_retry(game, frame)
    want_refresh = not any(t in invites for t in titles)
    return True, frame, frame.investment_titles(), want_refresh


def resolve(game, frame, titles_before, refreshed):
    hooks = _hooks()
    from custom.strategies import bond_farm

    frame, titles = read_titles_with_retry(game, frame)
    # §212 命中排序单一来源：主命中 > 次命中（profile 定次序），
    # 不再按标题出现序/邀请后缀抢（次命中邀请会抢长线利好）。
    hit = resolve_opening_hit(titles)
    # §433 钻贵族首遇定性：效果未登记（investment_cards 无
    # effect_text）时暂停截图拿证据，恢复后照常接受该局；
    # 登记效果后不再暂停。不猜效果。
    from custom.core.mode import phantom_mode
    if hit and phantom_mode():
        # §462 只在钻贵族实际被选（开局序首个在场标题）
        # 且效果未登记时暂停拿证据。
        from custom.core.data import target_opening_order
        chosen = next((t for t in target_opening_order()
                       if t in (titles or ())), None)
        noble = chosen if chosen in DIAMOND_NOBLE_TITLES else None
        if noble:
            if not _noble_effect_registered(noble):
                from custom.core.pause import inspect_pause
                inspect_pause("diamond_noble_first_seen", game=game,
                              title=noble, titles=list(titles or ()))
    hooks.bump_opening_attempts()
    log_opening({"attempt": hooks.OPENING_ATTEMPTS, "hit_bond": hit,
                 "titles": list(titles), "titles_before": list(titles_before),
                 "refreshed": refreshed, "abandon": hit is None})
    # §114：判定在投资页已出（begin 读题+整组刷新+resolve 重读，
    # 双读证据），未命中即确知错局——confirmed 当场置，1-1 首帧
    # BOARD 即弃，不再等 cycle_step 检查点 3 深处置旗后跑完整
    # prepare 链（实测判定→弃局触发 24-39 秒）。命中清旗防残留。
    # §171：双旗同置——_maybe_abandon/match 策略要 opening 旗，
    # 只置 confirmed 会被 §63 清旗口径抹掉，快速弃局永不生效。
    game._custom_abandon_opening = hit is None
    game._custom_abandon_confirmed = hit is None
    if hit:
        hooks.set_target(hit)
        try:
            game.lineup = bond_farm.build_lineup(hooks.state)
        except Exception:
            pass
    return frame, hit


def note_pick(text, stage):
    if not text or not text.endswith(("邀请", "星徽")):
        return
    hooks = _hooks()
    src = "邀请环境" if text.endswith("邀请") else "策略卡"
    # 只认 pending 命中集内的邀请/星徽：原生打分可能选到非目标邀请（如千星
    # 模式下的奇兽花园邀请），若照单定目标，should_abandon 会误判已定目标
    # 而不放弃（2026-11-22 实跑：奇兽花园局被保留）。
    invites = pending_invites()
    if text not in invites and text[:-2] not in invites.values():
        return
    hooks.note_emblem_acquired(text[:-2], src, stage or "opening")
    if src == "邀请环境" and hooks.CURRENT_TARGET is None:
        hooks.set_target(text[:-2])


def should_abandon():
    return _hooks().CURRENT_TARGET is None


def _noble_effect_registered(title):
    """钻贵族效果是否已登记（investment_cards effect_text 非空）。"""
    try:
        from custom.core.data import _load
        cards = _load("investment_cards.json")
        entries = cards if isinstance(cards, list) else cards.get("cards", [])
        for c in entries:
            if c.get("title") == title:
                return bool((c.get("effect_text") or "").strip())
    except Exception:
        return False
    return False
