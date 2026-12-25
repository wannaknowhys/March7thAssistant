"""§344 聘用书/招募书开启后选人：看全局要购买，没有随便选。

14:31:33 实锤：5费聘用书开启进选择页（丹恒·饮月/白厄/
不死途/克拉拉），标题 kind=hire_ticket 已确知，却落
unknown_choice 首遇暂停。用户定性：招募看全局要购买
（§332 注册表 tier/seq 序），选项里有要购买的人就选
序最前者；没有随便选（首项）。不刷新、不暂停问人。
选项感知只认 characters.json exact 角色名（卡名条），
点卡中心后确认标签感知才点确认，转场以 hire 标题
消失验证（_choose_card_custom §293，不盲点固定点）。
"""

CARD_REGION = (400, 120, 1600, 440)
CARD_CENTER_Y = 260


def _character_names():
    from custom.core.data import _load
    return set(_load("characters.json")["characters"])


def parse_options(frame, names=None):
    """帧 -> [(name, point)] 按 x 序。名字 exact 才算选项，
    同名多读按 x 聚类去重；读不到返 []（unknown 非 absent，
    调用方暂停不猜）。"""
    if names is None:
        names = _character_names()
    try:
        labels = list(frame.texts(CARD_REGION) or [])
    except Exception:
        return []
    out = []
    for lb in sorted(labels, key=lambda l: l.point[0]):
        text = (getattr(lb, "text", "") or "").strip()
        if text not in names:
            continue
        x = lb.point[0]
        if out and abs(out[-1][1][0] - x) <= 40:
            continue
        out.append((text, (x, CARD_CENTER_Y)))
    return out


def pick_option(options, want_entries):
    """(name, point, reason)：要购买序最前命中者优先，
    无命中随便选首项。options 空返 None。"""
    if not options:
        return None
    by_name = dict(options)
    for entry in want_entries or ():
        name = entry.get("name") if isinstance(entry, dict) \
            else getattr(entry, "name", None)
        if name in by_name:
            return name, by_name[name], "want_to_buy:" + str(
                entry.get("tier") if isinstance(entry, dict)
                else getattr(entry, "tier", ""))
    name, point = options[0]
    return name, point, "arbitrary_first"


def _want_entries(board, state):
    """全局要购买：board 在场按 game status 重算（§332），
    否则用 state 注册表存量；都没有返 ()（随便选）。"""
    if board is not None:
        try:
            from custom.core.mode import strategy_name
            import importlib
            name = strategy_name() or "qianxing_elation"
            strategy = importlib.import_module(
                "custom.strategies." + name)
            return strategy.want_to_buy(board, state)
        except Exception:
            pass
    return getattr(state, "want_to_buy", None) or ()


def choose_hire_recruit(game, frame, board=None, state=None):
    """选人执行：感知选项->要购买/随便选->点卡->确认->转场。
    选项读不到暂停拿证据，恢复重感知，不盲选位置。"""
    from custom.core import coin_actions as _ca
    from custom.core.pause import inspect_pause
    from custom.core.special_shop import _choose_card_custom
    from custom.core.title_classify import classify_title
    stage = getattr(frame, "stage", None) or \
        getattr(board, "stage", None)
    entries = _want_entries(board, state)
    while True:
        options = parse_options(frame)
        if options:
            break
        inspect_pause("hire_recruit_options_unperceived",
                      game=game, stage=stage)
        frame = game._observe()
    name, point, reason = pick_option(options, entries)
    _ca._log("hire_recruit_pick", True, stage=stage,
             options=[n for n, _ in options], chosen=name,
             reason=reason,
             want=[e.get("name") for e in entries
                   if isinstance(e, dict)])
    from types import SimpleNamespace

    def _option(f, attempt):
        for n, p in parse_options(f):
            if n == name:
                return SimpleNamespace(text=n, point=p)
        return None

    def _confirm(f):
        try:
            labels = list(f.texts((0, 440, 1920, 1080)) or [])
        except Exception:
            return None
        for lb in labels:
            if (getattr(lb, "text", "") or "").strip() \
                    in ("确认", "确认选择"):
                return tuple(lb.point)
        return None

    def _advanced(f):
        return classify_title(f).get("title_kind") != "hire_ticket"

    return _choose_card_custom(
        game, frame, shop="hire_recruit", stage=stage,
        option_fn=_option, confirm_fn=_confirm,
        advanced_fn=_advanced,
        message="聘用书选人确认后未离开招募页")
