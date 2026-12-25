"""§285 溢出暂存小卡直卖。

备战席满时奖励人物以小卡悬在后台右下、备战席上方（既不是
备战席也不是场上，2026-12-18 截图实锤三张：三月七2星/
星辰化身1星/丹恒·饮月1星）。用户令：非保留者直接拖到
右下角卖掉；真的要保留的哪怕溢出也不能简单卖，暂停权衡。

感知：固定三小卡位裁片与 data/overflow_portraits 模板匹配
（样本由茶歇奖励名单+截图身份双证登记）；有卡（裁片 std
高）但认不出=未知暂停，不猜；保留集命中暂停权衡。
执行：drag_action 单意图拖右下角，fresh 帧小卡数减少才算
卖出，无推进由契约暂停。
"""

import json
from pathlib import Path

CENTERS = ((1223, 755), (1308, 755), (1393, 755))
HALF_W, HALF_H = 35, 41
SELL_POINT = (1760, 990)
PRESENT_STD = 55.0
MATCH_MIN, MATCH_LEAD = 0.85, 0.10
TEMPLATE_DIR = Path("custom/data/overflow_portraits")

# 真的要保留：终局十人+伙伴+幻月成员+生存位。命中暂停
# 权衡，永不简单卖（用户 2026-12-18 令）。
RETAIN = frozenset((
    "翡翠", "砂金·戏浪", "爻光", "知更鸟·晴歌", "托帕&账账",
    "真珠", "火花", "银狼LV.999", "花火", "星神★阿哈",
    "星神☆阿哈", "佩佩", "姵姵", "叽米", "杨叔",
    "星期日", "绯英", "千冶·刃", "不死途", "风堇",
    "那刻夏",  # 核心禁卖（§412 溢出首遇补入保留集）
))

_CACHE = None


def _templates():
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    lib = {}
    index_path = TEMPLATE_DIR / "index.json"
    if index_path.exists():
        import cv2
        import numpy as np
        index = json.loads(index_path.read_text(encoding="utf-8"))
        for name, fname in index.items():
            tpl = cv2.imdecode(
                np.fromfile(TEMPLATE_DIR / fname, dtype=np.uint8),
                cv2.IMREAD_COLOR)
            if tpl is not None:
                lib[name] = tpl[:, :, ::-1]  # BGR→RGB 同 frame.crop
    _CACHE = lib
    return lib


def _identify(crop):
    """(name, score, second)；库空/无 cv2 返回 (None, None, None)。"""
    lib = _templates()
    if not lib or crop is None:
        return None, None, None
    import cv2
    scored = sorted(
        ((float(cv2.matchTemplate(crop, tpl, cv2.TM_CCOEFF_NORMED).max()),
          name) for name, tpl in lib.items()
         if tpl.shape == crop.shape), reverse=True)
    if not scored:
        return None, None, None
    top, name = scored[0]
    second = scored[1][0] if len(scored) > 1 else -1.0
    if top >= MATCH_MIN and top - second >= MATCH_LEAD:
        return name, round(top, 3), round(second, 3)
    return None, round(top, 3), round(second, 3)


def perceive(frame):
    """小卡列表 [{center, present, name, score, second, std}]。

    prepare 棋盘页专用：小卡位裁片 std 判有卡（空位背景
    std 约 42、小卡 64–79，阈值 55）；横幅 OCR 不作门
    （live 实测横幅标签读不到会整链漏触发）。"""
    cards = []
    for cx, cy in CENTERS:
        crop = frame.crop((cx - HALF_W, cy - HALF_H,
                           cx + HALF_W, cy + HALF_H))
        std = float(crop.std()) if crop is not None else 0.0
        present = std >= PRESENT_STD
        name = score = second = None
        if present:
            name, score, second = _identify(crop)
        cards.append({"center": (cx, cy), "present": present,
                      "name": name, "score": score,
                      "second": second, "std": round(std, 1),
                      "crop": crop if present else None})
    return [c for c in cards if c["present"]]


def _bench_matches(crop, top=3):
    """跨面证据：bench 头像模板多尺度滑窗匹配溢出裁片。

    只作候选证据记录，不作认名决策（§488：灵砂 bench
    滑窗 0.857/忘归人 0.854 定身份靠此+shop 模板视觉
    双证，单路分数不自动认名、不降 0.85/0.10 门）。"""
    try:
        import cv2
        import numpy as np
        base = TEMPLATE_DIR.parent
        reg = json.loads((base / "recognition_registry.json")
                         .read_text(encoding="utf-8"))
        scored = []
        for e in reg.get("entries") or []:
            if e.get("kind") != "portrait_bench" \
                    or e.get("status") != "confirmed":
                continue
            tpl = cv2.imdecode(
                np.fromfile(base.parent / e["file"], dtype=np.uint8),
                cv2.IMREAD_COLOR)
            if tpl is None:
                continue
            tpl = tpl[:, :, ::-1]
            best = -1.0
            for scale in (0.7, 0.85, 1.0, 1.15, 1.3, 1.5):
                tw = int(tpl.shape[1] * scale)
                th = int(tpl.shape[0] * scale)
                if tw >= crop.shape[1] or th >= crop.shape[0] \
                        or tw < 10:
                    continue
                r = cv2.resize(tpl, (tw, th))
                best = max(best, float(cv2.matchTemplate(
                    crop, r, cv2.TM_CCOEFF_NORMED).max()))
            scored.append((round(best, 3), e["name"]))
        scored.sort(reverse=True)
        return [{"name": n, "score": s} for s, n in scored[:top]]
    except Exception:
        return []


def save_candidates(cards, _log):
    """§488 未知溢出卡进候选队列：裁片+证据落
    overflow_portraits/candidate/，registry candidate
    登记，不入 index 匹配池、不自动认名；转正须离线
    跨面双证定身份后种子入库（同 §484 阿哈口径）。"""
    import hashlib
    for c in cards:
        if c["name"] is not None or c.get("crop") is None:
            continue
        try:
            import cv2
            ok, buf = cv2.imencode(
                ".png", c["crop"][:, :, ::-1])
            if not ok:
                continue
            data = buf.tobytes()
            sha12 = hashlib.sha256(data).hexdigest()[:12]
            cand_dir = TEMPLATE_DIR / "candidate"
            cand_dir.mkdir(parents=True, exist_ok=True)
            path = cand_dir / f"{sha12}.png"
            if path.exists():
                continue
            path.write_bytes(data)
            evidence = {
                "center": list(c["center"]), "std": c["std"],
                "pool_score": c["score"], "pool_second": c["second"],
                "bench_matches": _bench_matches(c["crop"]),
            }
            (cand_dir / f"{sha12}.json").write_text(
                json.dumps(evidence, ensure_ascii=False, indent=1),
                encoding="utf-8")
            from custom.core.recognition_registry import update_entry
            update_entry(
                f"overflow_candidate_{sha12}", "portrait_overflow",
                f"data/overflow_portraits/candidate/{sha12}.png",
                "live_candidate",
                "§488 未知溢出卡候选，待跨面双证转正",
                status="candidate")
            _log("overflow_candidate_saved", True, sha12=sha12,
                 bench_matches=evidence["bench_matches"])
        except Exception as error:
            _log("overflow_candidate_saved", False,
                 reason="save_failed", error=repr(error)[:200])


def _retain_set():
    # §415 phantom 保留只认偏好注册表幻月/欢愉/阿哈+伙伴，
    # 那刻夏/风堇/千星专属溢出直卖（§412 核心保留 supersede）。
    try:
        from custom.core.mode import phantom_mode
        if phantom_mode():
            from custom.core.data import _load
            bonds = _load("bonds.json")["bonds"]
            # §416/§520 保留目标成员+花火+阿哈+伙伴；千星专属
            # （砂金·戏浪/爻光等）溢出直卖。
            from custom.core.bond_targets import target_bond
            return frozenset(
                bonds[target_bond()]["members"]
                + ["花火", "火花", "星神★阿哈", "星神☆阿哈",
                   "佩佩", "姵姵", "叽米", "杨叔"])
    except Exception:
        pass
    return RETAIN


def decide(cards):
    """纯判定：(action, card) action=sell/pause_retain/
    pause_unknown/none。保留或未知在场先暂停，不先卖别的
    把局面搅乱。"""
    for c in cards:
        if c["name"] is None:
            return "pause_unknown", c
        if c["name"] in _retain_set():
            return "pause_retain", c
    if cards:
        return "sell", cards[0]
    return "none", None


def _try_one_buy_level(game, frame, _log):
    """§318 溢出暂停前一买升级：成立且执行成功返回新帧，
    不成立返回 None（走原暂停）；执行失败 inspect_pause。"""
    try:
        _rframe, board = game._read_board(frame)
    except Exception as error:
        _log("overflow_one_buy_level", False,
             reason="read_board_failed", error=repr(error)[:200])
        return None
    if board is None:
        _log("overflow_one_buy_level", False, reason="board_none")
        return None
    from custom.core.one_buy_level import one_buy_level_intent
    price = getattr(frame, "experience_cost", None)
    intent = one_buy_level_intent(board, price)
    if intent is None:
        return None
    _log("overflow_one_buy_level", True, **intent)
    try:
        from custom.core.one_buy_level import buy_one_level
        out = buy_one_level(game, frame, board, price, intent)
    except Exception as error:
        _log("overflow_one_buy_level", False,
             reason="one_buy_level_failed", error=repr(error)[:200],
             **intent)
        from custom.core.pause import inspect_pause
        inspect_pause("overflow_one_buy_level_failed", game=game,
                      error=repr(error)[:200], **intent)
        return frame
    return out if out is not None else game._observe()


def _drag_overflow_to_back(game, frame, card, cards, capacity, _log):
    """§318 溢出卡拖后场空位：field_slots 取 back 未占用未
    锁定格首个；无空后场格返回 None 走原暂停。"""
    try:
        slots = frame.field_slots()
    except Exception:
        slots = ()
    empty_back = [s for s in slots if s.zone == "back"
                  and not s.occupied and not s.blocked]
    if not empty_back:
        _log("overflow_drag_back", False, reason="no_empty_back",
             capacity=list(capacity), name=card["name"])
        return None
    target = empty_back[0].point
    center = card["center"]
    before = len(cards)
    _log("overflow_drag_back", True, capacity=list(capacity),
         name=card["name"], center=list(center),
         target=list(target))
    import time

    import pyautogui
    pyautogui.FAILSAFE = False
    pyautogui.moveTo(center[0], center[1], duration=0.8)
    time.sleep(0.5)
    pyautogui.mouseDown()
    time.sleep(0.5)
    pyautogui.moveTo(target[0], target[1], duration=1.2)
    time.sleep(0.5)
    pyautogui.mouseUp()
    time.sleep(1.0)
    out = game._observe()
    after = len(perceive(out)) if out is not None else None
    if out is None or after >= before:
        _log("overflow_drag_back", False,
             reason="no_advance", name=card["name"],
             center=list(center), target=list(target),
             before=before, after=after)
        from custom.core.pause import inspect_pause
        inspect_pause("overflow_drag_back_no_advance", game=game,
                      name=card["name"], center=list(center),
                      target=list(target))
        return out if out is not None else frame
    _log("overflow_drag_back_done", True, name=card["name"],
         center=list(center), target=list(target), before=before,
         after=after)
    return out


def _sell_bench_to_free(game, frame, card, cards, _log):
    """§367 卖备战非保留 1 星孤卡腾格给溢出保留件。"""
    try:
        _rframe, board = game._read_board(frame)
    except Exception:
        return None
    if board is None:
        return None
    from collections import Counter
    counts = Counter(s.unit.name for s in board.slots
                     if s.unit is not None)
    victim = next(
        (s for s in board.slots
         if s.zone == "bench" and s.unit is not None
         and s.unit.name not in _retain_set()
         and s.unit.name != card["name"]
         and (s.unit.stars or 1) == 1
         and counts[s.unit.name] == 1), None)
    if victim is None:
        _log("overflow_free_bench", False,
             reason="no_victim", name=card["name"])
        return None
    _log("overflow_free_bench", True, name=card["name"],
         victim=victim.unit.name, victim_index=victim.index)
    # sell_card 入口双帧确认 BOARD 页，溢出页恒拒（20:28
    # 实锤）；备战卡直拖右下出售区，同溢出直卖慢拖。
    import time

    import pyautogui
    pyautogui.FAILSAFE = False
    src = tuple(victim.point)
    pyautogui.moveTo(src[0], src[1], duration=0.8)
    time.sleep(0.5)
    pyautogui.mouseDown()
    time.sleep(0.5)
    pyautogui.moveTo(SELL_POINT[0], SELL_POINT[1], duration=1.2)
    time.sleep(0.5)
    pyautogui.mouseUp()
    time.sleep(1.0)
    out = game._observe()
    if out is None:
        return None
    after = len(perceive(out))
    _log("overflow_free_bench_done", True, name=card["name"],
         victim=victim.unit.name, before=len(cards),
         after=after)
    return out


def _choice_overlay_fresh(game, _log):
    """§392 溢出动作前新鲜帧选择浮层门：奖励横扫同开
    武装箱+溢出卡时浮层延迟出现（13:51:44 溢出帧无
    浮层、13:51:46 暂停截图简易武装箱已盖屏），拖卖/
    暂停前先新鲜帧查标题浮层，有浮层返新帧交上层先
    路由选择（§224 选件），溢出下一轮再处理；点浮层
    外会关掉选择（手动点详情实锤武装箱消失），不抢先
    动溢出卡。无浮层返 None 照常处理。"""
    try:
        fresh = game._observe()
    except Exception as error:
        _log("overflow_overlay_gate", False,
             reason="observe_failed", error=repr(error)[:200])
        from custom.core.pause import inspect_pause
        inspect_pause("overflow_observe_failed", game=game,
                      error=repr(error)[:200])
        return None
    if fresh is None:
        return None
    from custom.core.title_classify import choice_overlay_kind
    page = getattr(fresh, "page", None)
    page = getattr(page, "value", page)
    kind = choice_overlay_kind(fresh, page)
    if kind is None:
        return None
    _log("overflow_defer_choice_overlay", True, kind=kind)
    return fresh



def _drag_sell_overflow(game, frame, card, cards, _log):
    """溢出小卡慢拖右下角出售区；小卡数减少返新帧，
    无推进返 None（暂停/闩锁由调用方定）。"""
    before = len(cards)
    center = card["center"]
    import time

    import pyautogui
    pyautogui.FAILSAFE = False
    pyautogui.moveTo(center[0], center[1], duration=0.8)
    time.sleep(0.5)
    pyautogui.mouseDown()
    time.sleep(0.5)
    pyautogui.moveTo(SELL_POINT[0], SELL_POINT[1], duration=1.2)
    time.sleep(0.5)
    pyautogui.mouseUp()
    time.sleep(1.0)
    out = game._observe()
    after = len(perceive(out)) if out is not None else None
    if out is None or after >= before:
        _log("overflow_card_sell", False, name=card["name"],
             center=list(center), before=before, after=after)
        return None
    _log("overflow_card_sell", True, name=card["name"],
         center=list(center), sell_point=list(SELL_POINT),
         before=before, after=after)
    return out

def handle_one(game, frame, board=None):
    """处理一张溢出小卡；无小卡返回 None，卖出一张返回新帧。

    保留/未知 inspect_pause 阻塞等权衡；卖走 drag_action
    单意图，changed=小卡数减少。

    §461 备战席有空位不感知溢出：溢出小卡只在备战席满时
    产生、腾格后自动入备战（§367 实锤），备战未满时小卡
    位裁片的高 std 只可能是污染——21:57:22 赛飞儿部署
    back4 后其装备条（黄图标+红焰）压进小卡位1裁片，
    std 64.4 过门、模板分 0.218 误报未知暂停，截图无卡。
    board 未知（None）不猜 absent，走原感知。"""
    if board is not None:
        bench_empty = [s for s in board.slots
                       if s.zone == "bench" and s.unit is None
                       and not getattr(s, "blocked", False)]
        if bench_empty:
            from custom.core.coin_actions import _log as _skip_log
            _skip_log("overflow_skip_bench_not_full", True,
                      bench_empty=len(bench_empty))
            return None
    cards = perceive(frame)
    from custom.core.coin_actions import _log as _dbg_log
    _dbg_log("overflow_perceive", True,
             cards=[{"name": c["name"], "std": c["std"],
                     "score": c["score"]} for c in cards])
    action, card = decide(cards)
    if action == "none":
        return None
    deferred = _choice_overlay_fresh(game, _dbg_log)
    if deferred is not None:
        return deferred
    from custom.core.coin_actions import _log
    from custom.core.pause import inspect_pause
    if action == "pause_unknown":
        # §406 瞬时误报复核（19:18:15 cards=[null]、截图三
        # 小卡位无卡 std<55 备战席 2 空位）：暂停前新鲜帧
        # 重感知，无卡（或已无未知卡）返新帧继续下一轮，
        # 仍有未知卡才暂停且以新鲜帧读数入 payload；
        # 认名门 0.85/领先 0.10 不降。observe 失败不猜
        # absent，照旧暂停并标 fresh_observe_failed。
        # §536 稳定重试：3-2 三卡全 null 单帧复核仍未知
        # 即暂停且无截图。扩 3 新鲜帧（间隔 0.6s），任一
        # 帧非未知返该帧；全未知才暂停，认名门不降。
        import time as _time536
        for _attempt536 in range(3):
            if _attempt536:
                _time536.sleep(0.6)
            try:
                fresh = game._observe()
            except Exception as error:
                fresh = None
                _log("overflow_unknown_recheck", False,
                     reason="observe_failed",
                     attempt=_attempt536 + 1,
                     error=repr(error)[:200],
                     center=list(card["center"]),
                     std=card["std"], score=card["score"],
                     second=card["second"])
            if fresh is not None:
                fresh_cards = perceive(fresh)
                fresh_action, fresh_card = decide(fresh_cards)
                _log("overflow_unknown_recheck", True,
                     verdict=fresh_action,
                     attempt=_attempt536 + 1,
                     cards=[{"name": c["name"],
                             "std": c["std"],
                             "score": c["score"],
                             "second": c["second"]}
                            for c in fresh_cards])
                if fresh_action != "pause_unknown":
                    return fresh
                frame, cards, card = \
                    fresh, fresh_cards, fresh_card
        # §545 低监督未知溢出卡直卖本身落真动作：3-7
        # 粉发未知卡（0.642/0.619，bench 跨面乱破/灵砂
        # 分数接近不定身份）continue_safe 活锁 75+ 次。
        # 不卖备战已知卡、不买经验；同 stage+卡位尝试
        # 达 3 次闩锁返 None 交 prepare 其他处理。主线
        # 照旧 save_candidates+暂停，认名门不放宽。
        from custom.core import low_supervision as _ls545
        if _ls545.enabled():
            _key545 = (getattr(frame, "stage", None),
                       tuple(card["center"]))
            if _ls545.overflow_unknown_attempts(_key545) >= 3:
                _log("overflow_unknown_latched_skip", True,
                     stage=_key545[0],
                     center=list(card["center"]),
                     score=card["score"],
                     second=card["second"])
                return None
            if _ls545.overflow_unknown_attempts(_key545) == 0:
                save_candidates(cards, _log)
            _n545 = _ls545.note_overflow_unknown_attempt(_key545)
            _log("overflow_unknown_low_supervision_sell", True,
                 stage=_key545[0], attempt=_n545,
                 center=list(card["center"]),
                 score=card["score"], second=card["second"],
                 cards=[c["name"] for c in cards])
            _out545 = _drag_sell_overflow(
                game, frame, card, cards, _log)
            return _out545 if _out545 is not None else frame
        save_candidates(cards, _log)
    if action == "pause_retain":
        # §367 保留件腾位：溢出卡拖备战同名格游戏不合成
        # （20:21 live+手动慢拖双实锤无推进），改卖备战
        # 非保留非合并材料 1 星卡腾格，溢出自动入备战；
        # 无可卖者照旧暂停权衡，不卖保留件。
        freed = _sell_bench_to_free(game, frame, card, cards,
                                    _log)
        if freed is not None:
            return freed
    if action != "sell":
        # §318/§341 满席一买升级先于暂停：溢出即备战满，买一下经验
        # 能升级就买（人口 +1 腾位），不先停下权衡。判定/执行走
        # core/one_buy_level 原子路径（exp/金/等级全读到才成立，
        # 按 F 一次+新鲜帧核对）；读盘/判定不
        # 成立走原暂停，执行失败暂停不盲重试。
        bought = _try_one_buy_level(game, frame, _log)
        if bought is not None:
            return bought
        # §318 人口有空位（如一买升级后 5/6）：溢出卡直接
        # 拖后场空位上场（用户令：买完阿哈可拖后场空位），
        # 不暂停未知/保留。慢拖+fresh 验证溢出减少，失败暂停。
        capacity = getattr(frame, "capacity", None)
        if capacity is not None and capacity[0] < capacity[1]:
            return _drag_overflow_to_back(game, frame, card, cards,
                                          capacity, _log)
        # §545 低监督保留溢出卡落真动作：卖备战非保留
        # 非合并材料腾格（上 §367）/一买/拖后场都不行后，
        # 直卖溢出保留卡本身（如终局银狼副本），不
        # continue_safe 活锁；同 stage+卡位+名尝试达 3
        # 次闩锁返 None 交 prepare 其他处理。主线照旧
        # 暂停权衡、不卖保留件。
        from custom.core import low_supervision as _ls545r
        if action == "pause_retain" and _ls545r.enabled():
            _key545r = (getattr(frame, "stage", None),
                        tuple(card["center"]), card["name"])
            if _ls545r.overflow_unknown_attempts(_key545r) >= 3:
                _log("overflow_retain_latched_skip", True,
                     stage=_key545r[0], name=card["name"],
                     center=list(card["center"]))
                return None
            _n545r = _ls545r.note_overflow_unknown_attempt(
                _key545r)
            _log("overflow_retain_low_supervision_sell", True,
                 stage=_key545r[0], attempt=_n545r,
                 name=card["name"],
                 center=list(card["center"]),
                 cards=[c["name"] for c in cards])
            _out545r = _drag_sell_overflow(
                game, frame, card, cards, _log)
            return _out545r if _out545r is not None else frame
        # §318 修 _log 首参 action 与 kw action 撞名（23:58
        # recover 死循环实锤）：判定名改 verdict 字段。
        # §536 暂停截图落盘：3-2 三卡 null 暂停 shot=null
        # 无图可核。暂停前存 equip_fail_shots 透传 shot。
        try:
            from custom.core.coin_actions import _save_fail_shot
            _shot536 = _save_fail_shot(
                "overflow_card_" + action.removeprefix("pause_"))
        except Exception:
            _shot536 = None
        _log("overflow_card_pause", True, verdict=action,
             name=card["name"], center=list(card["center"]),
             score=card["score"], second=card["second"],
             std=card["std"], shot=_shot536,
             cards=[c["name"] for c in cards])
        inspect_pause(
            "overflow_card_" + action.removeprefix("pause_"),
            game=game, name=card["name"], shot=_shot536,
            center=list(card["center"]), std=card["std"],
            score=card["score"], second=card["second"],
            cards=[c["name"] for c in cards])
        return frame
    out = _drag_sell_overflow(game, frame, card, cards, _log)
    if out is None:
        inspect_pause("overflow_sell_no_advance", game=game,
                      name=card["name"],
                      center=list(card["center"]))
        return frame
    return out
