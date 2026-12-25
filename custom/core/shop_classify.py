"""商店位分类与神迹登记（§520 自 qianxing_cat rehome）。

神迹登记表 MIRACLE_INFO 是单一真相源（§79 起逐张用户确认入集）；
classify_shop_slots 五栏 tagged union 分类（§132）+ 成功证据
log/头像入库（§298）。挤币/cat 策略删除后本模块独立存活，
elation 基座与 core/shop 共同消费，不再寄生策略文件。
"""

from dataclasses import replace

from custom.core import coin_actions
from custom.core.data import _load

AHA_NAMES = ("星神★阿哈", "星神☆阿哈")


def _event(action, ok=True, shot_tag=None, **detail):
    """结构化 log + 截图落地（复用 coin_actions 原语）。"""
    shot = None
    if shot_tag is not None:
        if shot_tag in ("miracle_seen", "aha_buy"):
            try:
                from custom.core import shop as _shop_mod

                shot = _shop_mod.save_cached_shop_shot(shot_tag)
            except Exception:
                shot = None
        if shot is None:
            shot = coin_actions._save_fail_shot(shot_tag)
    if shot is not None:
        detail["shot"] = shot
    coin_actions._log(action, ok, **detail)


MIRACLE_FIRST_SEEN_REASON = "miracle_first_seen"
# §79 已确认神迹名集（用户目击确认后记入，同名直接买不暂停）。
# §93 内容登记（2026-12-14 用户令名字+内容入已知神迹库）：费用/效果文本
# 以首遇暂停截图卡面为准，未核到效果文本的只记费用与来源，不编造。
MIRACLE_INFO = {
    "新人报到": {"cost": 7, "effect": "获2名未拥有且不同的随机1星4费角色",
                 "first_seen": "2026-12-13 21:20 截图 manual_20261213-2120"},
    "一鼓作气": {"cost": 2, "effect": None,
                 "first_seen": "2026-12-13 22:56 3-6 首读「鼓作气」"},
    "来，财来": {"cost": 0, "effect": None,
                 "first_seen": "2026-12-13 23:10 3-7"},
    "开幕叠甲": {"cost": 0,
                 "effect": "下场开战时，前台角色获自身25%生命上限护盾",
                 "first_seen": "2026-12-14 15:00 3-1 暂停截图 "
                               "miracle_seen_20261214-150005"},
    "肖像速写": {"cost": 3, "effect": "获得1个【员工投影仪】",
                 "first_seen": "2026-12-14 15:40 3-2 暂停截图 "
                               "miracle_seen_20261214-154031，"
                               "用户确认神迹"},
    "浅浅小憩": {"cost": 0, "effect": "恢复2点小队生命值",
                 "first_seen": "2026-12-14 15:51 3-4 暂停截图 "
                               "miracle_seen_20261214-155131，"
                               "用户确认新神迹"},
    "简单午夜魔术": {"cost": 1,
                     "effect": "下场开战时，前台1号位获1件临时随机推荐装备",
                     "first_seen": "2026-12-14 16:01 3-5 暂停截图 "
                                   "miracle_seen_20261214-160114，"
                                   "用户确认新神迹"},
    "开幕雷击·改": {"cost": 5,
                     "effect": "下场开战时，敌方全体扣血90%生命上限",
                     "first_seen": "2026-12-14 16:09 3-6 暂停截图 "
                                   "miracle_seen_20261214-160936，"
                                   "用户确认登记买下"},
    # §110（2026-12-14 22:42 用户定性：新神迹，名字没错；与「简单午夜
    # 魔术」是两张卡——简单=前台1号位1件，经典=前台角色各1件）。
    "经典午夜魔术": {"cost": 1,
                     "effect": "下场开战时，前台角色各获1件临时随机推荐装备",
                     "first_seen": "2026-12-14 22:37 3-6 暂停截图 "
                                   "miracle_seen_20261214-223740，"
                                   "用户确认新神迹名字没错"},
    # §122（2026-12-15 01:53 用户确认新神迹并批准入集买下）。
    "阿哈亮相": {"cost": 5,
                 "effect": "获得一个【星神★阿哈】",
                 "first_seen": "2026-12-15 01:46 2-7 暂停截图 "
                               "miracle_seen_20261215-014616，"
                               "用户确认新神迹"},
    # §125（2026-12-15 02:44 用户确认神迹没问题，批准入集买下）。
    "商店镀金！": {"cost": 3,
                   "effect": "立即刷新商店，使其充满5费角色",
                   "first_seen": "2026-12-15 02:42 3-1 暂停截图 "
                                 "miracle_seen_20261215-024229，"
                                 "用户确认神迹"},
    # §126（2026-12-15 02:51 用户确认神迹没错，批准入集买下）。
    "火与钢": {"cost": 1,
               "effect": "获得【冶金炉】和【拆装扳手】各1个",
               "first_seen": "2026-12-15 02:48 3-2 暂停截图 "
                             "miracle_seen_20261215-024834，"
                             "用户确认神迹"},
    # §133（2026-12-15 03:46 用户确认新神迹商店变紫入集；
    # 与商店镀金同图异文 identity_other 0.998，靠名字+费用区分；
    # §134 用户定图片只定类 tag，身份分不否决精确名路）。
    "商店变紫": {"cost": 1,
                 "effect": "立即刷新商店，使其充满4费角色",
                 "first_seen": "2026-12-15 03:43 3-5 暂停截图 "
                               "miracle_seen_20261215-034354，"
                               "用户确认新神迹"},
    # §131（2026-12-15 03:18 用户确认神迹，批准入集买下）。
    "幸运连环": {"cost": 7,
                 "effect": "获得7次商店刷新",
                 "first_seen": "2026-12-15 03:09 3-4 暂停截图 "
                               "miracle_seen_20261215-030939，"
                               "用户确认神迹"},
    # §141（2026-12-15 04:29 3-6 首遇同店藿藿空名 Unknown 暂停
    # 堵在神迹判定前；用户令入集。卡面红框+中间文字真神迹）。
    "王牌新人": {"cost": 5,
                 "effect": "获得1个随机5费角色",
                 "first_seen": "2026-12-15 04:29 3-6 暂停截图 "
                               "pause_shop_slot_unknown_"
                               "20261215-043610，用户令入集"},
    # §148（2026-12-15 13:12 用户确认新神迹开幕雷击入集买；
    # 与开幕雷击·改同图异文 identity_other 0.998，名字+费用区分：
    # 本卡 1 金扣 12%，改版 5 金扣 90%）。
    "开幕雷击": {"cost": 1,
                 "effect": "下场开战时，敌方全体扣血12%生命上限",
                 "first_seen": "2026-12-15 13:03 3-7 暂停截图 "
                               "miracle_seen_20261215-130339，"
                               "用户确认新神迹"},
    # §190（2026-12-16 02:29 用户确认新神迹明星汇演入集买，
    # 卖人不亏；与肖像速写同图异文 identity_other 0.936，
    # 名字+费用区分：本卡 45 金，肖像速写 3 金）。
    "明星汇演": {"cost": 45,
                 "effect": "获得每名5费角色各1名",
                 "first_seen": "2026-12-16 02:27 3-7 暂停截图 "
                               "miracle_seen_20261216-022750，"
                               "用户确认新神迹"},
    # §198（2026-12-16 14:44 用户确认新神迹惊喜午夜魔术入集买；
    # 与简单午夜魔术同图异文 identity_best 0.973，
    # 名字+费用区分：本卡 3 金，简单版 1 金）。
    "惊喜午夜魔术": {"cost": 3,
                     "effect": "下场开战时，前台1号位全部装备临时变为"
                               "对应特权版",
                     "first_seen": "2026-12-16 14:41 3-2 暂停截图 "
                                   "miracle_seen_20261216-144128，"
                                   "用户确认新神迹"},
    # §206（2026-12-16 16:41 用户确认新神迹商店变绿！入集买，
    # 主要是做任务登记；与商店变紫/商店镀金！同图异文
    # identity_best 商店变紫 0.977，名字+费用区分：
    # 本卡 1 金全店 2 星，变紫 1 金充满 4 费，镀金 3 金充满 5 费）。
    "商店变绿！": {"cost": 1,
                   "effect": "立刻刷新商店，所有角色均变为2星",
                   "first_seen": "2026-12-16 16:34 3-5 暂停截图 "
                                 "miracle_seen_20261216-163450，"
                                 "用户确认新神迹"},
    # §221（2026-12-17 00:00 用户确认新神迹欢愉武备入集买；
    # identity_best 开幕叠甲、miracle_class 0.901，图片只定类，
    # 名字+费用区分：本卡 7 金得两武装箱，开幕叠甲 0 金给护盾）。
    "欢愉武备": {"cost": 7,
                 "effect": "获得【简易武装箱】和【阿哈·简易武装箱】各1个",
                 "first_seen": "2026-12-16 23:40 3-4 暂停截图 "
                               "miracle_seen_20261216-234022，"
                               "用户确认新神迹"},
    # §223（2026-12-17 00:58 用户确认新神迹战后香槟入集买；
    # identity_best 开幕雷击、miracle_class 0.934，图片只定类，
    # 名字区分：本卡 1 金完胜得 5 金，开幕雷击 1 金扣敌 12%）。
    "战后香槟": {"cost": 1,
                 "effect": "若下场战斗完胜（含当前节点），获得5金币",
                 "first_seen": "2026-12-17 00:34 3-5 暂停截图 "
                               "miracle_seen_20261217-003435，"
                               "用户确认新神迹"},
    # §232（2026-12-17 17:58 用户令登记以后不买，这次做任务
    # 买一次；卡面效果备战席全员变随机费用角色，洗掉终局
    # 备战构成，0 金也血亏。policy=never：不买、不暂停、
    # 不挡刷新；无 policy 字段的旧条目默认 buy）。
    "变身魔术": {"cost": 0, "policy": "never",
                 "effect": "备战席全员变为同星级的随机费用角色",
                 "first_seen": "2026-12-17 16:24 3-5 暂停截图 "
                               "miracle_seen_20261217-162413，"
                               "用户确认登记不买"},
    # §246（2026-12-18 10:15 用户确认新神迹开幕放大登记买；
    # identity_best 开幕雷击·改、miracle_class 0.972，图片只定类，
    # 名字+费用区分：本卡 2 金开战激活前台终结技，
    # 开幕雷击·改 5 金扣敌 90%）。
    "开幕放大": {"cost": 2, "policy": "buy",
                 "effect": "下场开战时，激活所有前台角色的终结技",
                 "first_seen": "2026-12-18 03:23 3-5 暂停截图 "
                               "miracle_seen_20261218-032358，"
                               "用户确认登记买"},
    # §247（2026-12-18 11:04 用户确认新神迹舍命悬赏登记买；
    # OCR 读作「舍命悬赏Y」尾部多读 ASCII 字母，截图卡面
    # 无 Y；identity_best 来，财来、miracle_class 0.843，
    # 图片只定类，名字+费用区分：本卡 3 金前台 1 号位
    # 200% 原伤害、其余前台 50%、完胜得 6 金，
    # 来，财来 0 金）。
    "舍命悬赏": {"cost": 3, "policy": "buy",
                 "effect": "下场战斗中，前台1号位造成200%原伤害，"
                           "其余前台角色造成50%原伤害；"
                           "若完胜获得6金币",
                 "first_seen": "2026-12-18 10:21 3-6 暂停截图 "
                               "miracle_seen_20261218-102142，"
                               "用户确认登记买"},
    # §321（2026-12-19 00:39 用户令买新神迹顺便入库；
    # 2-5 商店第 5 栏首遇，miracle_class 0.895、identity_best
    # 经典午夜魔术，图片只定类，名字+费用区分：本卡 1 金
    # 立即刷新商店、其中 2 格为备战席随机 1 名可升星角色
    # 的 1 星版，满席买带星标件自动合成 §320）。
    "同类相吸": {"cost": 1, "policy": "buy",
                 "effect": "立即刷新商店，其中2格为备战席随机1名"
                           "可升星角色的1星版",
                 "first_seen": "2026-12-19 00:38 2-5 暂停截图 "
                               "miracle_seen_20261219-003821，"
                               "用户确认登记买"},
    # §339（2026-12-19 13:06 用户令买了入库；3-4 商店第 5 栏
    # 首遇，OCR 漏首字读作「袋惊喜？」，截图卡面真名
    # 「一袋惊喜？」7 金得垃圾袋，miracle_class 0.984、
    # identity_best 来，财来，图片只定类，名字+费用区分）。
    "一袋惊喜？": {"cost": 7, "policy": "buy",
                 "effect": "获得1个【垃圾袋】",
                 "first_seen": "2026-12-19 12:56 3-4 暂停截图 "
                               "miracle_seen_20261219-125650，"
                               "用户确认登记买"},
    # §347（2026-12-19 15:40 用户令入库购买；3-7 商店
    # 第 5 栏首遇，miracle_class 0.837、identity_best
    # 浅浅小憩，图片只定类，名字+费用区分：本卡 0 金
    # 前台 150% 原伤害、受伤害+50%、完胜得 2 金）。
    "负重回报": {"cost": 0, "policy": "buy",
                 "effect": "下场战斗中，前台角色造成150%原伤害、"
                           "受到伤害提高50%；若完胜获得2金币",
                 "first_seen": "2026-12-19 15:05 3-7 暂停截图 "
                               "miracle_seen_20261219-150519，"
                               "用户确认登记买"},
    # §452（2026-12-21 19:56 用户令买；3-2 商店第 5 栏
    # 首遇，miracle_class 0.936、identity_best 商店变紫，
    # 图片只定类，名字+费用区分：本卡 12 金使阿哈加入
    # 幻月游戏羁绊）。
    # §465 用户定: 目标不是幻月时不买, 目标幻月照旧买
    # （only_bond 判定单点 miracle_policy）。
    "教练热身？！": {"cost": 12, "policy": "buy",
                 "only_bond": "幻月游戏",
                 "effect": "使【阿哈】加入【幻月游戏】羁绊",
                 "first_seen": "2026-12-21 19:55 3-2 暂停截图 "
                               "miracle_seen_20261221-195533，"
                               "用户确认登记买"},
    # §487（2026-12-23 20:44 用户令买；3-1 商店第 5 栏
    # 首遇，卡面 4 金得随机 4 费角色，名字+费用区分）。
    "优秀新人": {"cost": 4, "policy": "buy",
                 "effect": "获得1个随机4费角色",
                 "first_seen": "2026-12-23 20:37 3-1 暂停截图 "
                               "miracle_seen_20261223-203745，"
                               "用户确认登记买"},
}
# §132：已知神迹=登记表本身，无别名集、无排除集。
def miracle_policy(name, *, phantom=False, bond=None):
    """神迹买入 policy 单点（§465）：登记 policy 为底,
    only_bond 神迹在 phantom 目标追踪下目标羁绊不符时
    降 never（不买不暂停不挡刷新, 同 §232 never 路）;
    非 phantom 模式照登记。未知神迹返 buy 旧口径。"""
    info = MIRACLE_INFO.get(name) or {}
    policy = info.get("policy", "buy")
    only = info.get("only_bond")
    if phantom and only and bond != only:
        return "never"
    return policy


def _resolved_miracles():
    """classify 用神迹表视图: policy 按当前模式/目标解析,
    原表不动。返 (表, 缓存键)。"""
    try:
        from custom.core.mode import phantom_mode
        phantom = phantom_mode()
    except Exception:
        phantom = False
    bond = None
    if phantom:
        try:
            from custom.core.bond_targets import target_bond
            bond = target_bond()
        except Exception:
            bond = None
    table = {}
    for name, info in MIRACLE_INFO.items():
        policy = miracle_policy(name, phantom=phantom, bond=bond)
        table[name] = info if policy == info.get(
            "policy", "buy") else {**info, "policy": policy}
    return table, (phantom, bond)


KNOWN_MIRACLES = set(MIRACLE_INFO)
NEVER_MIRACLES = {n for n, i in MIRACLE_INFO.items()
                  if i.get("policy") == "never"}


def _character_names():
    """data/characters.json 全部角色名（神迹判定：最右格文本不在此集内）。"""
    try:
        return set(_load("characters.json")["characters"])
    except Exception:
        return set()


def _equipment_names():
    """装备名全集（§74：最右格是装备不是神迹——2026-12-13 首遇
    「以太钻头」是阿哈专用装备被误判神迹暂停；神迹是方框中间有字）。"""
    try:
        d = _load("currency_wars_equipment.json")
    except Exception:
        return set()
    names = set()
    for key in ("simples", "advanced", "privilege", "misc", "junk",
                "emblems"):
        names.update(d.get(key) or ())
    for recipe in d.get("recipes") or ():
        names.add(recipe.get("output"))
        names.update(recipe.get("inputs") or ())
    names.discard(None)
    return names


def _equipment_shop_prices():
    """装备商店价登记（§393：红色剪影装备名+报价正证据压
    神迹类票；未登记装备类票为真仍暂停，登记后自动过）。"""
    try:
        d = _load("currency_wars_equipment.json")
    except Exception:
        return {}
    return {n: p for n, p in (d.get("shop_prices") or {}).items()
            if isinstance(p, int)}


# ---------------------------------------------------------------- 纯决策函数


def _portrait_needs_normalized(offer, p_name, p_score, p_second):
    """§297 是否在否决票前做亮度归一化重匹配。

    happy path 不算：原始高匹配且不与精确名冲突；精确角色
    名+报价+边框三票已满（头像只是 dissent）；精确神迹/
    装备名且头像不高匹配（无否决）。将否决才算：头像高
    匹配指向他人（否决将落）、精确角色缺票需头像补票、
    未登记名需头像提候选/补 alt 票。"""
    raw = getattr(offer, "name", None)
    high = (p_name is not None and p_score is not None
            and p_score >= 0.85 and p_second is not None
            and p_score - p_second >= 0.15)
    chars = _load("characters.json")["characters"]
    if raw in chars:
        if high:
            return p_name != raw  # 指向他人：否决前复核
        base = (chars.get(raw) or {}).get("cost")
        stars = getattr(offer, "stars", 1) or 1
        price_ok = base is not None and getattr(
            offer, "cost", None) == base * (3 ** (stars - 1))
        border_ok = base is not None and getattr(
            offer, "border", None) == base
        return not (price_ok and border_ok)
    if raw in MIRACLE_INFO or raw in _equipment_names():
        return high  # 高匹配角色将否决神迹/装备，否决前复核
    return not high  # 未登记名：头像票不足才归一化


def _slot_evidence(frame, column, offer=None):
    """采集一栏头像+神迹模板证据（§132 分类输入）。

    crop 读不到两路全 None（弃权），分类层判证据不足。
    §134：图片只定类 tag，精确名神迹靠名字+费用定身份，
    same/other/scores 只记 log；误读神迹身份判定用
    best + scores 全表算报价相容对手。
    §297：亮度归一化只在原始分将触发否决/票不足时算，
    happy path 不算（_portrait_needs_normalized）。"""
    from custom.core import miracle_db as _mdb
    from custom.core import portrait_db as _pdb
    from custom.core.shop_slot import SlotEvidence
    raw_name = getattr(offer, "name", offer)
    crop = None
    if frame is not None and column is not None:
        try:
            crop = frame.shop_card_image(column)
        except Exception:
            crop = None
    if crop is None:
        return SlotEvidence(), None
    p_name, p_score, p_second = _pdb.match_detailed(crop)
    normalized = None
    raw_triple = (None, None, None)
    if _portrait_needs_normalized(offer, p_name, p_score, p_second):
        n_name, n_score, n_second = _pdb.match_detailed_normalized(
            crop)
        if n_name is not None:
            raw_triple = (p_name, p_score, p_second)
            p_name, p_score, p_second = n_name, n_score, n_second
            normalized = True
    ms = _mdb.score(crop, raw_name)
    ev = SlotEvidence(
        portrait_name=p_name, portrait_score=p_score,
        portrait_second=p_second,
        portrait_normalized=normalized,
        portrait_raw_name=raw_triple[0],
        portrait_raw_score=raw_triple[1],
        portrait_raw_second=raw_triple[2],
        miracle_class=ms.get("is_miracle_class"),
        miracle_class_score=ms.get("class_score"),
        miracle_best=ms.get("best"),
        miracle_best_score=ms.get("best_score"),
        miracle_same_score=ms.get("same_score"),
        miracle_other_name=ms.get("other_name"),
        miracle_other_score=ms.get("other_score"),
        miracle_scores=ms.get("scores"))
    return ev, crop


def classify_shop_slots(frame, offers):
    """五栏 tagged union 分类（§132）：证据采集+纯分类。

    frame 为商店展开帧（live 或缓存）；frame=None 时证据全
    弃权，只有名字+报价+边框三路重合的角色能确知，其余
    Unknown——决策层不买，live 闸门暂停。返 (slots, crops)。"""
    from custom.core.shop_slot import classify_columns
    # 同帧同五卡签名分类缓存：shop_step 感知门/shop_purchase/
    # 刷新闸同轮三处分类只算一次证据（头像+神迹模板匹配）。
    _miracles, _policy_key = _resolved_miracles()
    sig = (id(frame), _policy_key, tuple(
        (getattr(o, "column", None), getattr(o, "name", None),
         getattr(o, "cost", None), getattr(o, "border", None),
         getattr(o, "stars", None)) for o in offers or ()))
    cache = getattr(classify_shop_slots, "_cache", None)
    if cache is not None and cache[0] == sig:
        return cache[1]
    chars = _load("characters.json")["characters"]
    evidence, crops = {}, {}
    for offer in offers or ():
        col = getattr(offer, "column", None)
        if col in evidence:
            continue
        ev, crop = _slot_evidence(frame, col, offer)
        pn = getattr(offer, "portrait_name", None)
        if pn is not None and ev.portrait_name is None:
            ev = replace(ev, portrait_name=pn)
        evidence[col], crops[col] = ev, crop
    slots = classify_columns(
        frame, offers, evidence, chars=chars,
        equipment=_equipment_names(), miracles=_miracles,
        aha_names=AHA_NAMES,
        equipment_prices=_equipment_shop_prices())
    classify_shop_slots._cache = (sig, (slots, crops))
    return slots, crops


def log_shop_slot_evidence(state, stage, slots, crops):
    """商店位成功证据 log+头像入库（两策略共用一份，§298）。

    §297 残余修复：归一化成功、槽位确知时此前 coin_log
    什么都不记（portrait_normalized 只进未知暂停 detail），
    首样本永远核对不到。现确知槽位 evidence.portrait_
    normalized 为真记 portrait_normalized_match（原始/归一化
    名分全带，stage+column+raw+name 闩锁防同轮复算刷屏）；
    ocr_alt_match 顺带带 portrait_normalized 与原始三元组，
    名字加权与头像归一化同触发时分得清头像分来源。未知
    槽位不记本条——其 detail 已随 shop_slot_unknown 暂停
    log 全量落盘。"""
    from custom.core import portrait_db as _pdb
    seen_mismatch = getattr(state, "offer_mismatch_seen", None)
    if seen_mismatch is None:
        seen_mismatch = state.offer_mismatch_seen = set()
    seen_normalized = getattr(state, "portrait_normalized_seen", None)
    if seen_normalized is None:
        seen_normalized = state.portrait_normalized_seen = set()
    for slot in slots:
        ev = slot.evidence
        if slot.kind == "character" and slot.ocr_pattern:
            _event("ocr_alt_match", True, None, stage=stage,
                       raw=slot.raw_name, candidate=slot.name,
                       pattern=slot.ocr_pattern,
                       portrait_score=ev.portrait_score,
                       portrait_second=ev.portrait_second,
                       portrait_normalized=ev.portrait_normalized,
                       portrait_raw_name=ev.portrait_raw_name,
                       portrait_raw_score=ev.portrait_raw_score,
                       portrait_raw_second=ev.portrait_raw_second,
                       cost=slot.cost, column=slot.column)
        if slot.kind != "unknown" and ev.portrait_normalized:
            nkey = (stage, slot.column, slot.raw_name,
                    getattr(slot, "name", None))
            if nkey not in seen_normalized:
                seen_normalized.add(nkey)
                _event(
                    "portrait_normalized_match", True, None,
                    stage=stage, column=slot.column, kind=slot.kind,
                    raw=slot.raw_name,
                    name=getattr(slot, "name", None),
                    cost=getattr(slot, "cost", None),
                    portrait_name=ev.portrait_name,
                    portrait_score=ev.portrait_score,
                    portrait_second=ev.portrait_second,
                    portrait_raw_name=ev.portrait_raw_name,
                    portrait_raw_score=ev.portrait_raw_score,
                    portrait_raw_second=ev.portrait_raw_second)
        if slot.kind == "equipment" and slot.dissent:
            # §393 成功也要 log：名+登记报价压过神迹类票留痕，
            # 供巡查核对红色剪影装备样本与类分分布。
            ekey = ("equipment", slot.column, slot.name, slot.dissent)
            if ekey not in seen_mismatch:
                seen_mismatch.add(ekey)
                _event(
                    "equipment_name_price_over_miracle_class",
                    True, None, stage=stage, name=slot.name,
                    column=slot.column, cost=slot.cost,
                    miracle_class_score=ev.miracle_class_score,
                    miracle_best=ev.miracle_best,
                    miracle_best_score=ev.miracle_best_score)
        if slot.kind == "character" and slot.dissent:
            mkey = (slot.column, slot.name, slot.dissent)
            if mkey not in seen_mismatch:
                seen_mismatch.add(mkey)
                _event("offer_evidence_mismatch", True, None,
                           stage=stage, name=slot.name,
                           column=slot.column,
                           mismatches=[[d, None] for d in slot.dissent],
                           verdict="pass_strict_overlap")
        # 头像入库：名字精确+报价+边框全重合才入（防自证循环）。
        # §484 dissent 只许 portrait：旧口径要求零 dissent，缺模板
        # 角色 dissent 恒含 portrait、永不能首种（阿哈库内无条目，
        # 边框一读不到就 2 票暂停）；名+价+边框三路已独立定身份，
        # portrait 票缺席不构成自证，§85 入库条件本即此三路。
        if (slot.kind == "character" and not slot.ocr_pattern
                and set(slot.dissent) <= {"portrait"}
                and crops.get(slot.column) is not None):
            _pdb.grow(slot.name, crops[slot.column], stage=stage)


