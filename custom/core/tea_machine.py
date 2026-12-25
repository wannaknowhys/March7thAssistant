"""§273 茶歇感知状态机（删原生茶歇链重建）。

用户 2026-12-18：「原生都是傻逼，一个函数都不要信」。
本模块是茶歇唯一链路：只读帧 OCR 标签（frame.texts）
分类五态——菜单 / 对话 / 奖励 / 终局子面板 / 未知；
执行只用自定义单点点击（coin_actions.click_point，
pyautogui 慢移）+ fresh 帧截帧复核感知状态推进。
永不调用任何原生茶歇函数/原生执行器，不读原生页名
判推进（路由入口亦由本模块感知先行，见 play_step）。

身份单一来源 data/tea_options.json：options 每件带
kind（dialogue/terminal）、button、outcome；终局子面板
选项登记在 terminal_suboptions。policies 表只留商店级
登记与用户一次性 override，不再双写 known/preference/
terminal。

done 口径（§273 事故修正，§326 用户改令）：已入库
左对话卡直接选左边（含重启接管菜单，不再
tea_menu_done_unproven 暂停）；本进程亲历走完子页
返回菜单才记 session done 并暂停等用户拍板终局
（§276：绝不自动点享用），防同进程重复领。
session done 只活在本进程内存，不落盘。
"""

import json
import re
import time
from pathlib import Path

LIBRARY_PATH = (Path(__file__).resolve().parent.parent
                / "data" / "tea_options.json")
POLICIES_PATH = (Path(__file__).resolve().parent.parent
                 / "data" / "special_shop_policies.json")

# 几何样本（2026-12-18 截图实测，1920x1080）：
# 菜单双卡标题 y~650、说明 y~720、按钮 y~837；
# 子页标题 y~160 居中；右侧选项面板 x1125-1855，
# 奖励框 y600-745、返回框 y765-875；
# 终局子面板选项框 y390-535、返回框 y550-655。
HEADER_AREA = (555, 120, 1370, 210)
STAGE_AREA = (760, 25, 920, 115)
MENU_TITLE_AREAS = ((180, 620, 590, 685), (1330, 620, 1740, 685))
MENU_DESC_AREAS = ((180, 685, 590, 790), (1330, 685, 1740, 790))
MENU_BUTTON_AREAS = ((180, 800, 590, 880), (1330, 800, 1740, 880))
PANEL_AREA = (1100, 350, 1880, 1020)
PANEL_CENTER_X = 1490
CLAIM_TITLE_AREA = (555, 150, 1370, 260)
CLAIM_BUTTON_AREA = (700, 920, 1220, 1020)
# §295 已离茶歇正锚点（截图实测）：强敌来袭横幅标题+
# 等级行（tea294_after4）；金币结算总览标题+奖励行
# （tea283_after_claim）。只读 OCR 文本，不用原生
# reveal_button 等原生判定。
BOSS_TITLE_AREA = (325, 115, 1620, 780)
BOSS_LEVEL_AREA = (850, 470, 1400, 620)
SETTLEMENT_TITLE_AREA = (555, 120, 1370, 260)
SETTLEMENT_ROWS_AREA = (700, 250, 1250, 450)

CONTINUE_BUTTONS = frozenset({
    "点击空白处继续", "继续旅程", "领取", "结束茶歇",
    "离开茶歇",
})
MENU_BUTTONS = frozenset({"聊一聊", "摇一摇"})

# 本进程亲历 done：{(stage, frozenset(菜单双卡)): 对话卡名}
_SESSION_DONE = {}

# §527 低监督茶歇活锁闩锁：未登记对话卡（如 1-8 菇菇嘎嘎）
# 点进委托子页判 unknown，continue_safe 后回菜单重选同卡，
# 每约 3 秒一轮无闩锁。低监督同卡连续 2 次无推进（点后仍
# 菜单，或回菜单时上次尝试未记 done）即排除该卡，换另一张
# （享用茶歇终局收尾）；主线不计数、暂停口径不变。
_TEA_LATCH_LIMIT = 2
_TEA_LAST_ATTEMPT = {}
_TEA_FAILS = {}
_TEA_EXCLUDED = {}
# §527 同 stage 对话完成闩锁：委托列表态出现即左卡对话
# 已走完，{(stage, 卡名)} 本进程内菜单不再选该卡。
_TEA_STAGE_EXCLUDED = set()
# §542 效果文案不匹配低监督闩锁：{(stage,option): 次数}。
# continue_safe 返 frame 后路由同页重入曾活锁 854 次刷截图；
# 低监督落真动作（点选项框/返回）而非重复暂停。
_TEA_EFFECT_LATCH = {}
# §542 暂停证据截图节流：{(reason,stage): monotonic}，
# 同因 120 秒内只落首张，后续 shot=None 记 throttled。
_TEA_PAUSE_SHOT_LAST = {}
_TEA_PAUSE_SHOT_INTERVAL = 120.0


def _low_supervision_enabled():
    try:
        from custom.core import low_supervision
        return bool(low_supervision.enabled())
    except Exception:
        return False


def _tea_note_no_advance(key, option, log, stage):
    """低监督同卡无推进计数，达限闩锁排除。返当前计数。"""
    fails = _TEA_FAILS.setdefault(key, {})
    fails[option] = fails.get(option, 0) + 1
    excluded = fails[option] >= _TEA_LATCH_LIMIT
    if excluded:
        _TEA_EXCLUDED.setdefault(key, set()).add(option)
    log("tea_low_supervision_no_advance", True, shop="tea",
        stage=stage, option=option, count=fails[option],
        limit=_TEA_LATCH_LIMIT, latched=excluded)
    return fails[option]


def _log(action, ok=True, **detail):
    from custom.core.coin_actions import _log as coin_log
    coin_log(action, ok, **detail)


def _norm(text):
    return re.sub(r"\s+", "", str(text or ""))


def _labels(frame, area):
    """区域 OCR 标签 [{text, point}]；读不到返 []。"""
    out = []
    raw = frame.texts(area)
    if raw is None:
        raise ValueError("tea OCR labels None: %r" % (area,))
    for lb in raw:
        text = str(getattr(lb, "text", lb) or "").strip()
        point = getattr(lb, "point", None)
        if text:
            out.append({"text": text,
                        "point": list(point) if point else None})
    return out


def _single_text(frame, area):
    labels = {lb["text"] for lb in _labels(frame, area)
              if re.search(r"[\u3400-\u9fff]{2}", lb["text"])}
    return next(iter(labels)) if len(labels) == 1 else None


def load_library(path=None):
    lib = json.loads(Path(path or LIBRARY_PATH)
                     .read_text(encoding="utf-8"))
    if not isinstance(lib, dict) \
            or not isinstance(lib.get("options"), dict):
        raise ValueError("tea library malformed")
    return lib


def _alias_map(library=None):
    """登记 ocr_aliases 精确别名 -> 正名（§400 濯洗小犬
    OCR 误读灌洗小犬）。只认登记别名，不做模糊匹配。"""
    options = (library or load_library()).get("options") or {}
    out = {}
    for name, info in options.items():
        for alias in (info or {}).get("ocr_aliases") or []:
            out[_norm(alias)] = name
    return out


def _canonical_title(title, library=None):
    if title is None:
        return None
    return _alias_map(library).get(_norm(title), title)


def _overrides(path=None):
    reg = json.loads(Path(path or POLICIES_PATH)
                     .read_text(encoding="utf-8"))
    entry = (reg.get("shops") or {}).get("tea")
    if not isinstance(entry, dict):
        raise ValueError("tea policies entry malformed")
    return entry


def decide_suboptions(names, library=None):
    """在场子选项按登记 partial_order 取唯一极大元。

    单选项直接选（§294 既有口径）；多选项只认登记对
    [胜者, 败者]，极大元不唯一返 None 暂停，不外推全序。
    """
    names = list(names or [])
    if len(names) == 1:
        return names[0]
    pairs = (library or load_library()).get(
        "partial_order") or []
    beaten = {loser for winner, loser in pairs
              if winner in names and loser in names}
    maximal = [n for n in names if n not in beaten]
    return maximal[0] if len(maximal) == 1 else None


def perceive(frame):
    """帧 -> 茶歇感知 dict。只读 OCR 标签，不碰原生茶歇函数。

    state: menu/dialogue/reward/terminal/unknown。
    menu 带 cards[{side,title,desc,button,button_point}]；
    dialogue/reward/terminal 带 header/panel 标签全列举。
    任何一路读不全/多义落 unknown，不猜。"""
    result = {"state": "unknown", "stage": None, "header": None,
              "cards": [], "panel": [], "texts": []}
    if frame is None:
        return result
    stage_labels = [_norm(lb["text"])
                    for lb in _labels(frame, STAGE_AREA)]
    for text in stage_labels:
        m = re.search(r"[123]-[1-9]", text)
        if m:
            result["stage"] = m.group(0)
            break
    result["header"] = _canonical_title(
        _single_text(frame, HEADER_AREA))
    panel = _labels(frame, PANEL_AREA)
    result["panel"] = panel
    result["texts"] = [lb["text"] for lb in panel]

    # 菜单：双卡标题+按钮全感知才认。
    cards = []
    for side, (t_area, d_area, b_area) in enumerate(zip(
            MENU_TITLE_AREAS, MENU_DESC_AREAS,
            MENU_BUTTON_AREAS)):
        title = _single_text(frame, t_area)
        buttons = [lb for lb in _labels(frame, b_area)
                   if _norm(lb["text"]) in MENU_BUTTONS
                   and lb["point"]]
        if title is None or len(buttons) != 1:
            cards = []
            break
        desc = " ".join(lb["text"]
                        for lb in _labels(frame, d_area))
        cards.append({"side": side,
                      "title": _canonical_title(title),
                      "raw_title": title,
                      "desc": desc,
                      "button": _norm(buttons[0]["text"]),
                      "button_point": buttons[0]["point"]})
    if len(cards) == 2 \
            and cards[0]["title"] != cards[1]["title"]:
        result.update(state="menu", cards=cards)
        return result

    # §283 领取茶歇奖励页：对话点空白后魔术帽+开启按钮。
    claim_titles = [_norm(lb["text"]) for lb in
                    _labels(frame, CLAIM_TITLE_AREA)]
    claim_buttons = [lb for lb in _labels(frame, CLAIM_BUTTON_AREA)
                     if "开启" in _norm(lb["text"]) and lb["point"]]
    result["claim_probe"] = {"titles": claim_titles,
        "buttons": [lb["text"] for lb in _labels(frame, CLAIM_BUTTON_AREA)]}
    if len(claim_buttons) == 1:
        result["claim_button_candidate"] = claim_buttons[0]
    # §542 奖励态先于子选项效果校验：开启钮唯一在场且
    # 领取标题（全/残）或已登记茶歇 header 在场即 claim，
    # 标题 OCR 残缺不再落 option 效果不匹配活锁。
    _lib_headers = set((load_library().get("options") or {}))
    if len(claim_buttons) == 1 and (
            any("领取茶歇奖励" in t or "茶歇奖励" in t
                for t in claim_titles)
            or result["header"] in _lib_headers):
        result.update(state="claim", header="领取茶歇奖励",
                      claim_button=claim_buttons[0])
        return result
    panel_norm = [_norm(t) for t in result["texts"]]
    has_return = "返回" in panel_norm
    reward_texts = [t for t in result["texts"]
                    if _norm(t).startswith("获得")]
    library = load_library()
    suboptions = library.get("terminal_suboptions") or {}
    known_sub = [name for name in suboptions
                 if _norm(name) in panel_norm]
    # §466 对话子选项可为双框二选一（醒香猫语两咖啡，
    # 效果均以「获得」开头）：登记子选项标题在场先于
    # reward 判定，否则双「获得」被误判单奖励框几何暂停。
    # 按登记 partial_order 取极大元，唯一才选；不可比
    # suboption=None 交 handle 暂停，不外推。
    dialogue_subs = library.get("dialogue_suboptions") or {}
    found_subs = []
    for name, info in dialogue_subs.items():
        match = _norm((info or {}).get("title_match") or name)
        titles = [lb for lb in panel
                  if _norm(lb["text"]).startswith(match)
                  and lb["point"]]
        if len(titles) == 1:
            found_subs.append((name, titles[0]))
    if has_return and found_subs and result["header"]:
        names = [name for name, _ in found_subs]
        winner = decide_suboptions(names, library)
        title = dict(found_subs).get(winner)
        result.update(
            state="option", suboption=winner,
            option_title=title, suboptions=names,
            suboption_titles=[{"name": n, "point": lb["point"]}
                              for n, lb in found_subs],
            unknown_gain_n=max(0, len(reward_texts)
                               - len(found_subs)))
        return result
    if has_return and reward_texts and result["header"]:
        # §547 双框形态约束：未登记双框二选一（如菇菇
        # 嘎嘎补给提前/紫奶酪咖啡）只有一个「获得」效果
        # 时曾误判单奖励框，几何恒不证、暂停活锁 1139 次。
        # 双框形态=两个「获得」各有标题行在前，或单个
        # 「获得」前有 >=3 非获得行（对话行+两框标题/效果，
        # 无对话行亦 3 行），或「获得」后还有 >=2 行
        # （第二框标题+效果）。单奖励框至多对话行+标题
        # 2 行在前、效果续行 1 行在后，不误伤。双框不判
        # reward，落 dialogue/unknown 暂停登记；已登记
        # 双框已在上方 found_subs 先行判 option。
        _rows = sorted(
            [lb for lb in panel if lb["point"]
             and _norm(lb["text"]) not in ("返回", "确认")],
            key=lambda lb: lb["point"][1])
        _gain = [i for i, lb in enumerate(_rows)
                 if _norm(lb["text"]).startswith("获得")]
        _titled_gain = sum(
            1 for i in _gain if i > 0
            and not _norm(_rows[i - 1]["text"]).startswith("获得"))
        _before = _gain[0] if _gain else 0
        _after = len(_rows) - _gain[-1] - 1 if _gain else 0
        if not (_titled_gain >= 2 or _before >= 3
                or _after >= 2):
            result.update(state="reward", reward=reward_texts)
            return result
    if has_return and known_sub and result["header"]:
        result.update(state="terminal", suboption=known_sub[0])
        return result
    # §527 委托列表态：对话结束委托二选一页（委托内容行+
    # 返回，如菇菇嘎嘎金币储备/高频刷新II），此前落 unknown
    # 活锁。狼的诱惑已知委托对仍走 dialogue 统计判定，不 divert。
    _wolf_commissions = {"跌跌撞撞II", "完美连胜II",
                         "主角光环", "极限状态"}
    _commission_rows = [t for t in result["texts"]
                        if _norm(t).startswith("委托内容")]
    if has_return and _commission_rows and result["header"] \
            and not (_wolf_commissions & set(panel_norm)):
        _titles = [lb["text"] for lb in panel
                   if lb["point"] and len(_norm(lb["text"])) <= 12
                   and not _norm(lb["text"]).startswith("委托")
                   and _norm(lb["text"]) not in ("返回", "确认")]
        result.update(state="commission", commissions=_titles)
        return result
    dialogue_headers = {name for name, info in
                        (library.get("options") or {}).items()
                        if isinstance(info, dict)
                        and info.get("kind") == "dialogue"}
    has_continue = any(_norm(t) in CONTINUE_BUTTONS
                       or _norm(t).startswith("点击空白处")
                       for t in result["texts"])
    if panel and (result["header"] in dialogue_headers
                  or has_continue):
        # 对话子页：标题须是已登记对话卡，或「点击空白处
        # 继续」明确提示在场（§527 菇菇嘎嘎对话页未登记
        # 标题此前落 unknown）；陌生标题+陌生选项落
        # unknown 暂停留样。
        result.update(state="dialogue")
        return result
    return result


def perceive_exit(frame):
    """已离茶歇落点正锚点 -> boss_preview/gold_settlement/None。

    双锚定才认：强敌标题+等级行；结算标题+奖励行任一。
    单锚不认（茶歇文案也可能提结算/强敌），返 None 由
    调用方结合亲历动作 provenance 与茶歇锚点缺席判定。"""
    if frame is None:
        return None
    def joined(area):
        return "".join(_norm(lb["text"])
                       for lb in _labels(frame, area))
    if "强敌来袭" in joined(BOSS_TITLE_AREA) \
            and "等级" in joined(BOSS_LEVEL_AREA):
        return "boss_preview"
    rows = joined(SETTLEMENT_ROWS_AREA)
    if "金币结算总览" in joined(SETTLEMENT_TITLE_AREA) \
            and any(k in rows for k in
                    ("基础奖励", "利息", "连胜")):
        return "gold_settlement"
    return None


def _tea_anchors_absent(perceived):
    """茶歇锚点全缺席：菜单双卡/子页返回/茶歇标题皆不在。"""
    if perceived.get("cards"):
        return False
    if "返回" in [_norm(t) for t in perceived.get("texts") or []]:
        return False
    header = perceived.get("header")
    if header in ("幕后茶歇", "享用茶歇", "领取茶歇奖励"):
        return False
    options = (load_library().get("options") or {})
    return header not in options


# 可结束茶歇的亲历动作：其后 fresh 落茶歇外页面是游戏
# 自生演化（领取->金币结算->强敌/备战，§294 实锤），
# 不是未知暂停。菜单选卡/对话选项点击不在此列。
_EXIT_ACTIONS = frozenset({
    "tea_claim_open", "tea_terminal_confirm",
    "tea_dialogue_blank", "tea_option_confirm",
    "tea_reward_confirm"})


def is_tea(frame):
    """路由先行判定：感知四态确知才进茶歇链。"""
    return perceive(frame)["state"] != "unknown"


def decide_menu(cards, library, session_done=None,
                override=None):
    """菜单纯判定。返 {action, option, reason, unknown}。

    action: choose_dialogue/choose_terminal/pause。
    新卡首遇暂停；已知对话+终局且无亲历 done 证据时
    选对话（任务向 §271）；亲历 done 后改终局；无亲历
    证据且 override 指定终局才选终局（用户拍板）。
    两对话/两终局/按钮与库登记不符暂停不猜。"""
    options = (library or {}).get("options") or {}
    cards = [dict(c, title=_canonical_title(c["title"], library))
             for c in cards]
    titles = [c["title"] for c in cards]
    unknown = [t for t in titles if t not in options]
    if unknown:
        return {"action": "pause", "option": None,
                "reason": "tea_new_option_first_seen",
                "unknown": unknown}
    kinds = {}
    for card in cards:
        info = options[card["title"]]
        if info.get("button") \
                and _norm(info["button"]) != card["button"]:
            return {"action": "pause", "option": None,
                    "reason": "tea_button_mismatch",
                    "unknown": []}
        kinds.setdefault(info.get("kind"), []).append(card)
    dialogue = kinds.get("dialogue") or []
    terminal = kinds.get("terminal") or []
    if len(dialogue) != 1 or len(terminal) != 1:
        return {"action": "pause", "option": None,
                "reason": "tea_menu_composition_undecided",
                "unknown": []}
    if isinstance(override, dict) and override.get("option"):
        expected = {_norm(o) for o in override.get("options") or []}
        present = {_norm(t) for t in titles}
        if _norm(override["option"]) not in present \
                or (expected and present != expected):
            # override 在场却对不上：暂停，绝不落回普通选择。
            return {"action": "pause", "option": None,
                    "reason": "tea_override_mismatch",
                    "unknown": []}
        kind = options[override["option"]].get("kind")
        return {"action": "choose_dialogue"
                if kind == "dialogue" else "choose_terminal",
                "option": override["option"],
                "reason": "one_off_override", "unknown": []}
    if session_done == dialogue[0]["title"]:
        # §276 用户令：对话做完回菜单就停，享用须用户拍板，
        # 绝不自动点右边终局。
        return {"action": "pause", "option": terminal[0]["title"],
                "reason": "tea_done_await_decision",
                "unknown": []}
    if session_done:
        return {"action": "pause", "option": None,
                "reason": "tea_done_evidence_mismatch",
                "unknown": []}
    # §326 用户令：已入库直接选左边。左卡(side=0)为已登记
    # 对话卡时 reason 标明；对话不在左仍按对话侧任务优先。
    reason = ("registered_left_dialogue"
              if dialogue[0].get("side") == 0
              else "dialogue_side_task_first")
    return {"action": "choose_dialogue",
            "option": dialogue[0]["title"],
            "reason": reason, "unknown": []}


def _effect_variants(info):
    """登记效果变体集合（§422）：effect 与 effect_variants
    并集去重，保留全部实机原文，不以新变体覆盖旧变体。"""
    out = []
    values = [(info or {}).get("effect")]
    values.extend((info or {}).get("effect_variants") or [])
    for value in values:
        text = str(value or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def _option_pause_detail(perceived, title, ret, effects,
                         variants):
    return {
        "option": perceived.get("suboption"),
        "option_title": title,
        "return_label": ret,
        "ocr_labels": perceived.get("panel") or [],
        "matched_effect_labels": effects,
        "expected_effect_variants": variants,
    }


def _pause(reason, game, perceived, **detail):
    # §527 低监督 inspect_pause 只记 disposition 不落截图，
    # 茶歇暂停先落证据图+option/cards log 再处置；主线
    # inspect_pause 自带截图，不重复。
    if _low_supervision_enabled():
        shot = None
        _shot_key = (reason, perceived.get("stage"))
        _now = time.monotonic()
        _throttled = (_now - _TEA_PAUSE_SHOT_LAST.get(
            _shot_key, -1e9) < _TEA_PAUSE_SHOT_INTERVAL)
        if not _throttled:
            _TEA_PAUSE_SHOT_LAST[_shot_key] = _now
            try:
                from custom.core.coin_actions import _save_fail_shot
                shot = _save_fail_shot("pause_" + reason)
            except Exception:
                pass
        detail.setdefault("shot_throttled", _throttled)
        # §543 证据 log 与截图同节流：同因同 stage 120 秒
        # 只记首条，处置计数仍走 inspect_pause 不受影响。
        if not _throttled:
            _log("tea_pause_evidence", True, shop="tea",
                 reason=reason, stage=perceived.get("stage"),
                 tea_state=perceived.get("state"),
                 header=perceived.get("header"),
                 option=detail.get("option"),
                 cards=[c["title"]
                        for c in perceived.get("cards") or []],
                 shot=shot)
        detail.setdefault("shot", shot)
    from custom.core.pause import inspect_pause
    inspect_pause(reason, game=game, shop="tea",
                   stage=perceived.get("stage"),
                   tea_state=perceived.get("state"),
                   header=perceived.get("header"),
                   texts=perceived.get("texts"),
                   cards=[c["title"]
                          for c in perceived.get("cards") or []],
                   **detail)


def _click(point, label):
    from custom.core.coin_actions import click_point
    receipt = click_point(tuple(point), settle=1.0, label=label)
    return bool(receipt.get("ok"))


def _fresh(game):
    frame = game._observe()
    return frame, perceive(frame)


def _panel_label(perceived, text):
    for lb in perceived.get("panel") or []:
        if _norm(lb["text"]) == _norm(text) and lb["point"]:
            return lb
    return None


def _consume_override(kind, override_id):
    """消费 policies 里 tea 的一次性 override（id 匹配才删）。"""
    if not override_id:
        return True
    try:
        reg = json.loads(POLICIES_PATH.read_text(encoding="utf-8"))
        entry = (reg.get("shops") or {}).get("tea")
        override = entry.get(kind) if isinstance(entry, dict) \
            else None
        if not isinstance(override, dict) \
                or override.get("id") != override_id:
            return False
        del entry[kind]
        tmp = POLICIES_PATH.with_suffix(
            POLICIES_PATH.suffix + ".tmp273")
        tmp.write_text(json.dumps(reg, ensure_ascii=False,
                                  sort_keys=True) + "\n",
                       encoding="utf-8")
        tmp.replace(POLICIES_PATH)
        return True
    except Exception:
        return False


def terminal_click_point(perceived, target, library=None):
    """终局上项按钮区域中心；几何不确知返 None，调用方暂停。

    必须同时感知上项标题、其效果文案和下方「返回」：
    标题在效果上方、效果在返回上方且间隔足够，点击点取
    标题与效果中点横移面板中心，严格落在返回框上方。
    绝不以固定偏移猜点，更不点返回。
    """
    labels = perceived.get("panel") or []
    def exact(text):
        return [lb for lb in labels
                if _norm(lb["text"]) == _norm(text) and lb["point"]]
    targets = exact(target)
    returns = exact("返回")
    info = ((library or load_library())
            .get("terminal_suboptions") or {}).get(target) or {}
    effects = exact(info.get("effect")) if info.get("effect") else []
    if len(targets) != 1 or len(returns) != 1 or len(effects) != 1:
        return None
    title_y = targets[0]["point"][1]
    effect_y = effects[0]["point"][1]
    return_y = returns[0]["point"][1]
    if not (title_y < effect_y < return_y - 70):
        return None
    point_y = int((title_y + effect_y) / 2)
    if not (title_y < point_y < return_y - 70):
        return None
    return (PANEL_CENTER_X, point_y)


def reward_box_click_point(perceived):
    """奖励选项框标题点；几何不确知返 None，调用方暂停。

    须同时感知框标题（=子页 header）、奖励文案与下方
    「返回」：标题在奖励上方、奖励在返回上方。点击点取
    标题文字本身（OCR 左端+20，样本约 1195,625），严格
    在奖励文案人物名链接上方，绕开人物名。
    """
    title = _panel_label(perceived, perceived.get("header"))
    ret = _panel_label(perceived, "返回")
    rewards = [lb for lb in perceived.get("panel") or []
               if _norm(lb["text"]).startswith("获得")
               and lb["point"]]
    if title is None or ret is None or len(rewards) != 1:
        return None
    if not (title["point"][1] < rewards[0]["point"][1]
            < ret["point"][1] - 70):
        return None
    return (title["point"][0] + 20, title["point"][1])


def dialogue_blank_click_point(perceived):
    """§283 确认后对话「点击空白处继续」空白点。

    截图实测提示在右下 (1490,920) 一带，正路点空白区
    不是点提示字。须恰一个提示标签且在右下区，才给
    底部中央空白点 (960,950)（截图该处无 UI）；几何
    不确知返 None，调用方暂停。
    """
    hints=[lb for lb in perceived.get("panel") or []
           if _norm(lb["text"]).startswith("点击空白处")
           and lb["point"]]
    if len(hints)!=1: return None
    x,y=hints[0]["point"]
    if not (x>=1100 and y>=800): return None
    return (960,950)


def handle_tea(game, frame, *, click_fn=None, fresh_fn=None,
               pause_fn=None, log_fn=None, max_steps=24):
    """茶歇状态机执行：感知->单点->fresh 复核，循环至离开。

    离开茶歇的正证据：fresh 感知 unknown 且菜单/面板/
    子页标题全不在场（perceive 四态皆不成立），且前一
    步是终局子选项点击。未知/新卡/无 done 证据菜单/
    对话选项一律暂停留现场。返 fresh frame。"""
    _raw_click = click_fn or _click
    last_action = [None]
    def click(point, label):
        ok = _raw_click(point, label)
        if ok:
            last_action[0] = ("tea_dialogue_blank"
                              if label == "tea_点击空白处继续"
                              else label)
        return ok
    fresh = fresh_fn or (lambda: _fresh(game))
    pause = pause_fn or _pause
    log = log_fn or _log
    perceived = perceive(frame)
    # 本轮亲历对话卡（菜单选对话后记，返回菜单转 session）
    pending_dialogue = None
    _dialogue_waits = {}
    _unknown_waits = [0]
    for _step in range(max_steps):
        state = perceived["state"]
        log("tea_state", state != "unknown", shop="tea",
             stage=perceived.get("stage"), tea_state=state,
             header=perceived.get("header"),
             cards=[c["title"] for c in perceived["cards"]],
             texts=perceived["texts"][:20])
        if state == "unknown":
            # §295 UI 转换预期：本轮亲历可结束茶歇的动作后，
            # fresh 落茶歇外（结算/强敌/备战等游戏自生演化）
            # 且茶歇锚点全缺席 = 已离茶歇，交还入口路由
            # （强敌点空白/结算/备战各归其 handler），不攥
            # unknown 暂停。入口未知（未亲历动作）或茶歇锚点
            # 仍在场（对话子页等）照旧暂停留现场。
            if last_action[0] in _EXIT_ACTIONS \
                    and _tea_anchors_absent(perceived):
                log("tea_exited", True, shop="tea",
                    stage=perceived.get("stage"),
                    exit_kind=perceive_exit(frame)
                    or "unanchored_unknown",
                    after=last_action[0],
                    header=perceived.get("header"))
                return frame
            # §327 入口旧帧 OCR 全空（claim 页实锤：外部
            # freerun perceive 判 claim、loop 帧 header/texts
            # 全空）：新鲜帧退避重读 3 次再暂停。
            if _unknown_waits[0] < 3:
                _unknown_waits[0] += 1
                log("tea_unknown_wait_fresh", True, shop="tea",
                    stage=perceived.get("stage"),
                    attempt=_unknown_waits[0],
                    claim_probe=perceived.get("claim_probe"))
                time.sleep(1.5)
                frame, perceived = fresh()
                continue
            if _tea_anchors_absent(perceived):
                # §327 原生 page 仍判 TEA 把强敌页送进来：
                # 重读后茶歇锚点全缺席=已离茶歇，交还入口
                # 路由（强敌 handler），不暂停。
                log("tea_exited", True, shop="tea",
                    stage=perceived.get("stage"),
                    exit_kind=perceive_exit(frame)
                    or "unanchored_unknown",
                    after="unknown_reread",
                    header=perceived.get("header"))
                return frame
            pause("tea_state_unknown", game, perceived,
                  option=perceived.get("header"))
            return frame
        entry = _overrides()
        if state == "menu":
            titles = frozenset(c["title"]
                               for c in perceived["cards"])
            key = (perceived.get("stage"), titles)
            done = _SESSION_DONE.get(key)
            override = entry.get("one_off_override")
            verdict = decide_menu(perceived["cards"],
                                  load_library(),
                                  session_done=done,
                                  override=override)
            # §326 用户令：已入库左对话卡直接选左边，重启
            # 接管菜单亦然（删 §273 tea_menu_done_unproven
            # 暂停）；新卡仍首遇暂停，本进程亲历 done 后
            # 仍暂停等终局拍板防重复领。
            _ls = _low_supervision_enabled()
            if _ls:
                # §527 回菜单且上次尝试未记 done = 该卡一轮
                # 无推进（子页 unknown 被 continue_safe 放过后
                # 路由回菜单重选同卡的活锁形态）。
                _last = _TEA_LAST_ATTEMPT.pop(key, None)
                if _last and _last != done:
                    _tea_note_no_advance(
                        key, _last, log, perceived.get("stage"))
            _excluded = (set(_TEA_EXCLUDED.get(key, set()))
                         | {name for (st, name)
                            in _TEA_STAGE_EXCLUDED
                            if st == perceived.get("stage")}) \
                if _ls else set()
            if verdict["action"] == "pause":
                # §359 低监督模式:新茶歇卡默认选左对话卡(非享用),
                # 记候选登记不暂停;主线仍首遇暂停登记。
                # §527 done 后低监督选享用收尾（不再重选对话卡）；
                # 闩锁排除的卡跳过，换另一张/享用。
                _low_supervision_card = None
                try:
                    from custom.core import low_supervision as _fm
                    if _fm.enabled():
                        _fm.record_candidate(
                            "tea_menu_undecided",
                            {"unknown": verdict["unknown"],
                             "cards": [c["title"] for c in
                                       perceived["cards"]]})
                        _cands = [c for c in perceived["cards"]
                                  if c["title"] not in _excluded]
                        if done:
                            _low_supervision_card = next(
                                (c for c in _cands
                                 if c["title"] == "享用茶歇"),
                                _cands[0] if _cands else None)
                        else:
                            _low_supervision_card = next(
                                (c for c in _cands
                                 if c["title"] != "享用茶歇"),
                                _cands[0] if _cands else None)
                except Exception as _fe:
                    if getattr(_fe, "_m7a_paused", False):
                        raise
                if _low_supervision_card is None:
                    pause("tea_menu_undecided", game, perceived,
                          gate_reason=verdict["reason"],
                          unknown_options=verdict["unknown"])
                    return frame
                verdict = {
                    "action": "choose_terminal"
                    if _low_supervision_card["title"] == "享用茶歇"
                    else "choose_dialogue",
                    "option": _low_supervision_card["title"],
                    "reason": "low_supervision_default_left",
                    "unknown": verdict["unknown"]}
            elif _ls and verdict["option"] in _excluded:
                _other = next(
                    (c for c in perceived["cards"]
                     if c["title"] not in _excluded), None)
                if _other is None:
                    pause("tea_menu_undecided", game, perceived,
                          gate_reason="tea_all_latched",
                          unknown_options=[])
                    return frame
                log("tea_low_supervision_latched_switch", True,
                    shop="tea", stage=perceived.get("stage"),
                    option=_other["title"],
                    excluded=sorted(_excluded),
                    cards=[c["title"]
                           for c in perceived["cards"]])
                verdict = {
                    "action": "choose_terminal"
                    if _other["title"] == "享用茶歇"
                    else "choose_dialogue",
                    "option": _other["title"],
                    "reason": "low_supervision_latched_switch",
                    "unknown": []}
            card = next(c for c in perceived["cards"]
                        if c["title"] == verdict["option"])
            log("tea_menu_click", True, shop="tea",
                stage=perceived.get("stage"),
                option=card["title"],
                cards=[c["title"] for c in perceived["cards"]],
                button=card["button"],
                point=list(card["button_point"]),
                reason=verdict["reason"])
            if _ls:
                _TEA_LAST_ATTEMPT[key] = card["title"]
            if not click(card["button_point"],
                         f"tea_{card['button']}"):
                pause("tea_click_failed", game, perceived,
                      option=card["title"])
                return frame
            if verdict["action"] == "choose_dialogue":
                pending_dialogue = card["title"]
            frame, perceived = fresh()
            if perceived["state"] == "menu":
                if _ls:
                    # §527 点后仍菜单：计数闩锁，不暂停返回，
                    # 本轮循环内重判菜单换卡/享用收尾。
                    _TEA_LAST_ATTEMPT.pop(key, None)
                    _tea_note_no_advance(
                        key, card["title"], log,
                        perceived.get("stage"))
                    continue
                pause("tea_menu_click_no_advance", game,
                      perceived, option=card["title"])
                return frame
            if isinstance(override, dict) \
                    and verdict["reason"] == "one_off_override":
                consumed = _consume_override(
                    "one_off_override", override.get("id"))
                log("tea_one_off_choice", consumed, shop="tea",
                     stage=perceived.get("stage"),
                     chosen=card["title"], consumed=consumed)
                if not consumed:
                    pause("tea_override_consume_failed", game,
                          perceived, option=card["title"])
                    return frame
            continue
        if state == "commission":
            # §527 委托列表：左卡对话已完成，同 stage 闩锁
            # 不再点左卡。低监督点返回回菜单走享用/离场；
            # 主线暂停登记不自动选委托。
            _header = perceived.get("header")
            if _header:
                _TEA_STAGE_EXCLUDED.add(
                    (perceived.get("stage"), _header))
            log("tea_commission_list", True, shop="tea",
                stage=perceived.get("stage"), option=_header,
                commissions=perceived.get("commissions"))
            if not _low_supervision_enabled():
                pause("tea_commission_undecided", game, perceived,
                      option=_header,
                      commissions=perceived.get("commissions"))
                return frame
            _ret = _panel_label(perceived, "返回")
            if _ret is None:
                pause("tea_commission_return_missing", game,
                      perceived, option=_header)
                return frame
            _point = (_ret["point"][0] + 40, _ret["point"][1])
            log("tea_commission_return_click", True, shop="tea",
                stage=perceived.get("stage"), option=_header,
                point=list(_point))
            if not click(_point, "tea_commission_return"):
                pause("tea_click_failed", game, perceived,
                      option=_header, point=list(_point))
                return frame
            frame, perceived = fresh()
            if perceived["state"] == "commission":
                pause("tea_commission_return_no_advance", game,
                      perceived, option=_header,
                      point=list(_point))
                return frame
            continue
        if state == "dialogue":
            override = entry.get("dialogue_override")
            # §327 狼的诱惑委托二选一：按胜率/连胜统计判定
            # （近期完美率<70% 或连胜<=1 选跌跌撞撞II，
            # 否则完美连胜II；样本不足暂停）。点框标题选中
            # 后确认钮出现再点确认，永不点返回。
            from custom.core import battle_stats as _bs
            _commissions = [_bs.COMMISSION_IMPERFECT,
                            _bs.COMMISSION_PERFECT,
                            _bs.COMMISSION_HALO,
                            _bs.COMMISSION_LIMIT]
            _present = [c for c in _commissions
                        if _panel_label(perceived, c)]
            if len(_present) == 2:
                _confirm = _panel_label(perceived, "确认")
                if _confirm is not None:
                    _ret = _panel_label(perceived, "返回")
                    if _ret is None or not (
                            _confirm["point"][1]
                            < _ret["point"][1] - 70):
                        pause("tea_commission_confirm_geometry"
                              "_unproven", game, perceived)
                        return frame
                    _point = (_confirm["point"][0] + 40,
                              _confirm["point"][1])
                    log("tea_commission_confirm_click", True,
                        shop="tea", stage=perceived.get("stage"),
                        point=list(_point))
                    if not click(_point, "tea_commission_confirm"):
                        pause("tea_click_failed", game, perceived,
                              button="确认", point=list(_point))
                        return frame
                    _before = list(perceived["texts"])
                    frame, perceived = fresh()
                    if perceived["state"] == "dialogue" \
                            and perceived["texts"] == _before:
                        pause("tea_commission_no_advance", game,
                              perceived, point=list(_point))
                        return frame
                    if perceived["state"] == "menu" \
                            and pending_dialogue:
                        key = (perceived.get("stage"), frozenset(
                            c["title"]
                            for c in perceived["cards"]))
                        _SESSION_DONE[key] = pending_dialogue
                        pending_dialogue = None
                    continue
            target = None
            if isinstance(override, dict) \
                    and override.get("button"):
                target = str(override["button"])
            elif set(_present) == {_bs.COMMISSION_HALO,
                                    _bs.COMMISSION_LIMIT}:
                # §505 status 判定:同 stage debug_state 读 hp;
                # halo_star 无接收者状态源记 None 不猜。
                _status = {"stage": perceived.get("stage"),
                           "source": "unknown"}
                try:
                    _dbg = json.loads(Path(
                        "custom/data/debug_state.json")
                        .read_text(encoding="utf-8"))
                    if _dbg.get("stage") == perceived.get("stage"):
                        _status = {"hp": _dbg.get("hp"),
                                   "stage": _dbg.get("stage"),
                                   "source": "debug_state"}
                except Exception:
                    pass
                _choice, _basis = _bs.decide_status_commission(
                    _status)
                log("tea_commission_status_decide", True,
                    shop="tea", stage=perceived.get("stage"),
                    choice=_choice, **_basis)
                target = _choice
            elif len(_present) == 2:
                _choice, _summary = _bs.decide_commission(
                    _bs.load_rows_with_backfill())
                log("tea_commission_decide", _choice is not None,
                    shop="tea", stage=perceived.get("stage"),
                    choice=_choice, **_summary)
                if _choice is None:
                    pause("tea_commission_stats_insufficient",
                          game, perceived, **_summary)
                    return frame
                target = _choice
            else:
                continues = [lb for lb in perceived["panel"]
                             if (_norm(lb["text"])
                                 in CONTINUE_BUTTONS
                                 or _norm(lb["text"]).startswith(
                                     "点击空白处"))
                             and lb["point"]]
                if len(continues) == 1:
                    # §327 提示被 overlay 截断时归一标准名
                    target = ("点击空白处继续"
                              if _norm(continues[0]["text"])
                              .startswith("点击空白处")
                              else continues[0]["text"])
            label = _panel_label(perceived, target) \
                if target else None
            if label is None and target == "点击空白处继续":
                _partial = [lb for lb in perceived["panel"]
                            if _norm(lb["text"]).startswith(
                                "点击空白处") and lb["point"]]
                label = _partial[0] if len(_partial) == 1 else None
            if label is None:
                # §327 委托确认后新对话「点击空白处继续」
                # 提示动画/遮挡未读到：新鲜帧退避重读 3 次
                # 再暂停，不盲点空白。
                _sig = tuple(perceived["texts"])
                _waits = _dialogue_waits.get(_sig, 0)
                if _waits < 3:
                    _dialogue_waits[_sig] = _waits + 1
                    log("tea_dialogue_wait_fresh", True,
                        shop="tea",
                        stage=perceived.get("stage"),
                        attempt=_waits + 1)
                    time.sleep(1.5)
                    frame, perceived = fresh()
                    continue
                pause("tea_dialogue_unknown", game, perceived,
                      button=target)
                return frame
            before = list(perceived["texts"])
            click_point = label["point"]
            if target in _commissions:
                # 委托框标题点框本身（同奖励框口径 §282）
                click_point = (label["point"][0] + 20,
                               label["point"][1])
            if _norm(target) == "点击空白处继续":
                click_point = dialogue_blank_click_point(perceived)
                if click_point is None:
                    pause("tea_dialogue_blank_geometry_unproven",
                          game, perceived, button=target)
                    return frame
                log("tea_dialogue_blank_click", True, shop="tea",
                     stage=perceived.get("stage"), button=target,
                     point=list(click_point))
            if not click(click_point, f"tea_{target}"):
                pause("tea_click_failed", game, perceived,
                      button=target)
                return frame
            frame, perceived = fresh()
            if perceived["state"] == "dialogue" \
                    and perceived["texts"] == before:
                pause("tea_dialogue_no_advance", game,
                      perceived, button=target)
                return frame
            if isinstance(override, dict) and override.get("id"):
                consumed = _consume_override(
                    "dialogue_override", override.get("id"))
                log("tea_dialogue_override_choice", consumed,
                     shop="tea", button=target,
                     consumed=consumed)
                if not consumed:
                    pause("tea_override_consume_failed", game,
                          perceived, button=target)
                    return frame
            if perceived["state"] == "menu" \
                    and pending_dialogue:
                key = (perceived.get("stage"), frozenset(
                    c["title"] for c in perceived["cards"]))
                _SESSION_DONE[key] = pending_dialogue
                pending_dialogue = None
            continue
        if state == "reward":
            # §282 方框本身可点（用户截图实锤）：上方奖励框
            # 是选项框，点框标题几字选中（绕开奖励文案里
            # 彩色下划线人物名详情链接），框内出现「确认」
            # 再点确认生效；下方「返回」不是推进正路，永不点。
            confirm = _panel_label(perceived, "确认")
            if confirm is None:
                point = reward_box_click_point(perceived)
                if point is None:
                    pause("tea_reward_box_geometry_unproven",
                          game, perceived)
                    return frame
                log("tea_reward_box_click", True, shop="tea",
                     stage=perceived.get("stage"),
                     option=perceived.get("header"),
                     point=list(point))
                if not click(point, "tea_reward_box"):
                    pause("tea_click_failed", game, perceived,
                          button=perceived.get("header"),
                          point=list(point))
                    return frame
                frame, perceived = fresh()
                if perceived["state"] != "reward" \
                        or _panel_label(perceived, "确认") is None:
                    pause("tea_reward_box_no_confirm", game,
                          perceived, point=list(point))
                    return frame
                continue
            ret = _panel_label(perceived, "返回")
            title = _panel_label(perceived, perceived.get("header"))
            if ret is None or title is None \
                    or not (title["point"][1]
                            < confirm["point"][1]
                            < ret["point"][1] - 70):
                pause("tea_reward_confirm_geometry_unproven",
                      game, perceived)
                return frame
            point = (confirm["point"][0] + 40,
                     confirm["point"][1])
            # 亲历确认即亲历该对话卡完成（接管已选中同理），
            # 回菜单记 done 暂停等拍板，绝不再选聊一聊。
            if pending_dialogue is None:
                pending_dialogue = perceived.get("header")
            log("tea_reward_confirm_click", True, shop="tea",
                 stage=perceived.get("stage"),
                 option=perceived.get("header"),
                 point=list(point))
            if not click(point, "tea_reward_confirm"):
                pause("tea_click_failed", game, perceived,
                      button="确认", point=list(point))
                return frame
            frame, perceived = fresh()
            if perceived["state"] == "dialogue":
                # §283 确认后先新对话+点击空白处继续，
                # 不是直接回菜单；转 dialogue 态继续。
                continue
            if perceived["state"] != "menu":
                pause("tea_reward_confirm_no_menu", game,
                      perceived, point=list(point))
                return frame
            if pending_dialogue:
                key = (perceived.get("stage"), frozenset(
                    c["title"] for c in perceived["cards"]))
                _SESSION_DONE[key] = pending_dialogue
                log("tea_done_observed", True,
                     shop="tea", stage=perceived.get("stage"),
                     option=pending_dialogue)
                pending_dialogue = None
            continue
        if state == "option":
            # §466 双框二选一：偏序极大元不唯一或有未登记
            # 「获得」效果框在场，主线暂停登记不盲选。
            # §543 低监督首遇落真动作：极大元已定选它，未定
            # 按无偏序第一项（面板最上命名选项，与光环/控制台
            # 默认一致）选，不记偏序（长期序等用户拍板）；
            # 未登记额外框只记 log 不阻塞已知选项推进。此前
            # unknown_extra 低监督 continue_safe 同页重入连发
            # 50 次暂停活锁（醒香猫语螺丝钉咖啡首遇）。
            if not perceived.get("suboption") \
                    or perceived.get("unknown_gain_n"):
                if _low_supervision_enabled():
                    _titles = sorted(
                        [t for t in perceived.get(
                            "suboption_titles") or []
                         if t.get("point")],
                        key=lambda t: t["point"][1])
                    _picked = next(
                        (t for t in _titles
                         if t["name"] == perceived.get(
                             "suboption")),
                        _titles[0] if _titles else None)
                    if _picked is None:
                        pause("tea_option_undecided", game,
                              perceived,
                              options=perceived.get(
                                  "suboptions"))
                        return frame
                    log("tea_low_supervision_option_default",
                        True, shop="tea",
                        stage=perceived.get("stage"),
                        header=perceived.get("header"),
                        option=_picked["name"],
                        options=perceived.get("suboptions"),
                        unknown_gain_n=perceived.get(
                            "unknown_gain_n") or 0)
                    perceived["suboption"] = _picked["name"]
                    perceived["option_title"] = {
                        "text": _picked["name"],
                        "point": _picked["point"]}
                elif not perceived.get("suboption"):
                    pause("tea_option_undecided", game, perceived,
                          options=perceived.get("suboptions"))
                    return frame
                else:
                    pause("tea_option_unknown_extra", game,
                          perceived,
                          options=perceived.get("suboptions"),
                          unknown_gain_n=perceived[
                              "unknown_gain_n"])
                    return frame
            # §294 点选项框标题选中→确认生效，永不点返回。
            confirm = _panel_label(perceived, "确认")
            title = perceived.get("option_title") or {}
            ret = _panel_label(perceived, "返回")
            # §542 奖励开启钮在场先领取，不进效果校验。
            _claim_btn = perceived.get("claim_button_candidate")
            if confirm is None and _claim_btn \
                    and _claim_btn.get("point"):
                _point = (960, _claim_btn["point"][1])
                log("tea_claim_priority_click", True, shop="tea",
                    stage=perceived.get("stage"),
                    option=perceived.get("suboption"),
                    point=list(_point))
                if not click(_point, "tea_claim_open"):
                    pause("tea_click_failed", game, perceived,
                          button="开启", point=list(_point))
                    return frame
                frame, perceived = fresh()
                continue
            if confirm is None:
                # §356 效果行按登记 effect 原文匹配（面板
                # 可断行多标签），不再写死金手指「进入」开头。
                _sub = (load_library().get(
                    "dialogue_suboptions") or {}).get(
                        perceived.get("suboption")) or {}
                _variants = _effect_variants(_sub)
                _norm_variants = [_norm(v) for v in _variants]
                effects = [lb for lb in perceived.get("panel") or []
                           if lb["point"]
                           and len(_norm(lb["text"])) >= 4
                           and any(_norm(lb["text"]) in variant
                                   for variant in _norm_variants)]
                _detail = _option_pause_detail(
                    perceived, title or None, ret, effects,
                    _variants)
                if not effects:
                    # §422 标题/返回几何在场但效果原文不在
                    # 登记变体集合：这是登记欠账，不是几何未证。
                    # §542 低监督同 stage 闩锁落真动作：首试
                    # 点选项框标题（几何确知）等确认，再试点
                    # 返回并 stage 排除父卡换享用收尾；主线
                    # 照旧暂停登记，不放宽效果门。
                    if _low_supervision_enabled():
                        _key = (perceived.get("stage"),
                                perceived.get("suboption"))
                        _n = _TEA_EFFECT_LATCH.get(_key, 0) + 1
                        _TEA_EFFECT_LATCH[_key] = _n
                        _geo = bool(title.get("point") and ret
                                    and title["point"][1]
                                    < ret["point"][1] - 70)
                        if _n == 1 and _geo:
                            _point = (title["point"][0] + 20,
                                      title["point"][1])
                            log("tea_effect_mismatch_latched_click",
                                True, shop="tea",
                                stage=perceived.get("stage"),
                                option=perceived.get("suboption"),
                                attempt=_n, point=list(_point),
                                **{k: _detail[k] for k in
                                   ("expected_effect_variants",)})
                            if not click(_point, "tea_option_box"):
                                pause("tea_click_failed", game,
                                      perceived, point=list(_point))
                                return frame
                            frame, perceived = fresh()
                            continue
                        if ret and ret.get("point"):
                            _TEA_STAGE_EXCLUDED.add(
                                (perceived.get("stage"),
                                 perceived.get("header")))
                            _point = (ret["point"][0] + 20,
                                      ret["point"][1])
                            log("tea_effect_mismatch_latched_return",
                                True, shop="tea",
                                stage=perceived.get("stage"),
                                option=perceived.get("suboption"),
                                attempt=_n, point=list(_point))
                            if not click(_point,
                                         "tea_option_return"):
                                pause("tea_click_failed", game,
                                      perceived, point=list(_point))
                                return frame
                            frame, perceived = fresh()
                            continue
                    pause("tea_option_effect_text_mismatch",
                          game, perceived, **_detail)
                    return frame
                _next_y = min(
                    [t["point"][1] for t in
                     perceived.get("suboption_titles") or []
                     if title.get("point")
                     and t["point"][1] > title["point"][1]]
                    or [ret["point"][1] - 70 if ret else 0])
                if not title.get("point") or ret is None or not (
                        title["point"][1]
                        < min(lb["point"][1] for lb in effects)
                        and max(lb["point"][1] for lb in effects)
                        < min(_next_y, ret["point"][1] - 70)):
                    pause("tea_option_box_geometry_unproven",
                          game, perceived, **_detail)
                    return frame
                point = (title["point"][0] + 20, title["point"][1])
                log("tea_option_box_click", True, shop="tea",
                     stage=perceived.get("stage"),
                     option=perceived.get("suboption"),
                     point=list(point))
                if not click(point, "tea_option_box"):
                    pause("tea_click_failed", game, perceived,
                          point=list(point))
                    return frame
                frame, perceived = fresh()
                if perceived["state"] != "option" \
                        or _panel_label(perceived, "确认") is None:
                    pause("tea_option_box_no_confirm", game,
                          perceived, point=list(point))
                    return frame
                continue
            if ret is None or not title.get("point") or not (
                    title["point"][1] < confirm["point"][1]
                    < ret["point"][1] - 70):
                pause("tea_option_confirm_geometry_unproven",
                      game, perceived)
                return frame
            point = (confirm["point"][0] + 40, confirm["point"][1])
            if pending_dialogue is None:
                pending_dialogue = perceived.get("header")
            log("tea_option_confirm_click", True, shop="tea",
                 stage=perceived.get("stage"),
                 option=perceived.get("suboption"),
                 point=list(point))
            if not click(point, "tea_option_confirm"):
                pause("tea_click_failed", game, perceived,
                      button="确认", point=list(point))
                return frame
            frame, perceived = fresh()
            if perceived["state"] == "option":
                pause("tea_option_confirm_no_advance", game,
                      perceived, point=list(point))
                return frame
            if perceived["state"] == "menu" and pending_dialogue:
                key = (perceived.get("stage"), frozenset(
                    c["title"] for c in perceived["cards"]))
                _SESSION_DONE[key] = pending_dialogue
                log("tea_done_observed", True, shop="tea",
                     stage=perceived.get("stage"),
                     option=pending_dialogue)
                pending_dialogue = None
            continue
        if state == "claim":
            btn = perceived.get("claim_button") or {}
            point = btn.get("point")
            if not point:
                pause("tea_claim_geometry_unproven", game, perceived)
                return frame
            # 开启按钮 OCR 点为文字左端，点按钮中心横移。
            point = (960, point[1])
            log("tea_claim_click", True, shop="tea",
                 stage=perceived.get("stage"), point=list(point))
            if not click(point, "tea_claim_open"):
                pause("tea_click_failed", game, perceived,
                      button="开启", point=list(point))
                return frame
            frame, perceived = fresh()
            if perceived["state"] == "claim":
                pause("tea_claim_no_advance", game, perceived,
                      point=list(point))
                return frame
            if perceived["state"] == "menu" and pending_dialogue:
                key = (perceived.get("stage"), frozenset(
                    c["title"] for c in perceived["cards"]))
                _SESSION_DONE[key] = pending_dialogue
                log("tea_done_observed", True, shop="tea",
                     stage=perceived.get("stage"),
                     option=pending_dialogue)
                pending_dialogue = None
            continue
        if state == "terminal":
            # 两步交互（§276 live 实锤）：点上项只是选中，
            # 框内出现「确认」才生效。只点感知上项/确认，
            # override 不得改点返回；几何不确知暂停。
            target = perceived.get("suboption")
            confirm = _panel_label(perceived, "确认")
            if confirm is not None:
                ret = _panel_label(perceived, "返回")
                title = _panel_label(perceived, target)
                if ret is None or title is None \
                        or not (title["point"][1]
                                < confirm["point"][1]
                                < ret["point"][1] - 70):
                    pause("tea_terminal_confirm_geometry_unproven",
                          game, perceived, button=target)
                    return frame
                # 确认按钮在上项框右侧，OCR 点为文字左端，
                # 点文字中心横移至按钮区（样本约 1748,479）。
                point = (confirm["point"][0] + 40,
                         confirm["point"][1])
                log("tea_terminal_confirm_click", True, shop="tea",
                     stage=perceived.get("stage"), option=target,
                     point=list(point))
                if not click(point, "tea_terminal_confirm"):
                    pause("tea_click_failed", game, perceived,
                          button="确认", point=list(point))
                    return frame
                frame, perceived = fresh()
                if perceived["state"] != "unknown" \
                        or perceived.get("header") in (
                            "享用茶歇", "幕后茶歇") \
                        or "返回" in [_norm(t) for t in
                                      perceived["texts"]]:
                    pause("tea_terminal_confirm_no_advance", game,
                          perceived, button=target,
                          point=list(point))
                    return frame
                log("tea_terminal_done", True, shop="tea",
                     stage=perceived.get("stage"), option=target)
                return frame
            point = terminal_click_point(perceived, target)
            if point is None:
                pause("tea_terminal_geometry_unproven", game,
                      perceived, button=target)
                return frame
            log("tea_terminal_click", True, shop="tea",
                 stage=perceived.get("stage"), option=target,
                 point=list(point))
            if not click(point, f"tea_terminal_{target}"):
                pause("tea_click_failed", game, perceived,
                      button=target, point=list(point))
                return frame
            frame, perceived = fresh()
            if perceived["state"] == "terminal" \
                    and _panel_label(perceived, "确认") is not None:
                continue
            pause("tea_terminal_no_advance", game, perceived,
                  button=target, point=list(point))
            return frame
    pause("tea_state_loop_cap", game, perceived)
    return frame
