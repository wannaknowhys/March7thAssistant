"""§101 投资卡数据库：投资环境/投资策略三选一的识别与决策层。

种子（data/investment_cards.json，107 条）：
- env_titles.json 99 条环境标题（BWIKI 97 + live 实测补 2）
  + ENV_PREFS 未收的连击概念股 1 条；
- 原生 INVESTMENT_BLACKLIST 两条（全员晋升/节省工位，硬否决）；
- 原生 INVESTMENT_RESTRICTIONS 六词（节省工位与黑名单重叠，
  其余五词另建条目，restriction=True，同样不进候选）。
generic_priority 映射（小=优先）：
- 环境：ENV_PREFS 顺序，但长线利好置首（qianxing env_pick 现行
  口径），10 起步长 10；
- 策略三档关键词（qianxing strategy_pick 现行口径）：投影仪/复制
  =10，武装箱/进阶装备/装备=20，金币/刷新=30。关键词档在
  identify 时按效果文本现算，不写死进标题条目（策略标题种子
  只有黑名单/限制词，其余策略卡靠 live 候选入库积累）。
target_priority 按 mode（bond_farm/qianxing_elation/phantom_farm；
§520 退役 mode 的历史 occurrences/target_priority 数据保留不删）
分开记，种子全 null；decide 优先级：blacklist/restriction
硬否决 > target_priority[mode] > user_rating=significantly_high
（§261 用户显著高评分）> generic_priority（关键词档）>
user_rating=above_average（高于平均，只压无档卡，不压关键词档）>
prefer_if 条件成立（§354）> user_rating=average（一般）；
user_rating=negative（§306 负分：不进 ranked，关键词档也压不过；
与 blacklist 不能选分开记）。§354 上游打分/validate_pick 已删：
decide 覆盖全部合法选卡，ranked 空直接 pause 等评级。
未知 user_rating 值不认（None），不猜档。

identify 是纯函数（不写盘）：吃 titles+texts 或 frame。
record_seen 才落盘：三选项读数计数、未知标题建候选条目
（confirmed=False，永不自动转正）、live 帧有图时裁模板片。
模板裁片口径与上游 investment_layout_changed 一致：
normal 中心 (460,960,1460) x±145/y177-375；
paired 中心 (514,1005,1409) x±145/y300-500。
"""

import copy
import hashlib
import json
import os
import re
import time
from pathlib import Path

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "investment_cards.json"
TEMPLATE_DIRNAME = "investment_templates"
MODES = ("bond_farm", "qianxing_elation", "phantom_farm")
KINDS = ("env", "strategy")

# 原生 INVESTMENT_BLACKLIST / INVESTMENT_RESTRICTIONS（currency_wars.py）。
BLACKLIST_TITLES = ("全员晋升", "节省工位")
RESTRICTION_WORDS = ("节省工位", "只有3个备战", "奋斗协议",
                     "钻石商人", "长线空头", "无法合成")
# ENV_PREFS（bond_farm）原序；generic 映射时长线利好置首
# （elation env_pick 现行口径）。
ENV_PREFS = ("连击概念股", "人才下沉", "青梅牛马", "银·金·彩", "头彩",
             "长线利好", "增发货币", "人身意外险")
ENV_GENERIC_ORDER = ("长线利好",) + tuple(
    n for n in ENV_PREFS if n != "长线利好")
# 策略三档关键词（elation strategy_pick）：(generic_priority, 词集)。
STRATEGY_KEYWORD_TIERS = (
    (10, ("投影仪", "复制")),
    (20, ("武装箱", "进阶装备", "装备")),
    (30, ("金币", "刷新")),
    # §354 星徽档（原 strategy_pick tier4，§253 随便选择默认
    # 星徽）：rank 排 average 之下，不压评级档。
    (40, ("星徽",)),
)
# §261 用户评分档：significantly_high 压关键词档，above_average
# 只压无档卡；未知值不认。§305 慢慢记录打分：user_rating 是
# 当前档，rating_history 逐条记每次评级（date/rating/note 原话），
# 只记用户明说的评级，不编数值分、不外推未评卡。
# §354 average=一般档（用户评「一般」），排 above_average 之下、
# 无档之上，进 ranked（与 negative 分开：negative 不进 ranked）。
USER_RATINGS = ("significantly_high", "above_average", "average",
                "negative")
# §354 条件优先（tagged，不写死卡名）：卡条目 prefer_if=<条件名>，
# 条件成立时排位升到 above_average 与 average 之间（优先于一般档
# 同类），不成立/事实未知按 user_rating 本档。未知条件名不认。
PREFER_CONDITIONS = ("wrench_or_furnace_needed",)
# §465 影响做任务的投资卡拉黑登记单点（2026-12-21 用户定
# 「影响做任务的拉黑」）：phantom 目标追踪下按目标 need
# 判定, 理由随登记走, 不散落硬否决。多元化团队羁绊封顶
# 4 人口, need>4 必然影响目标计数拉黑, need<=4 不影响
# 照常按评级（significantly_high）候选；控制规模锁最大
# 等级 7（人口上限 8, 断满 Lv.10 买副本/扩人口）, phantom
# 内恒拉黑。非 phantom 模式不适用（千星口径不变）。
TASK_CONFLICT_CARDS = {
    "多元化团队": "羁绊封顶4人口, need>4影响目标计数",
    "控制规模": "锁最大等级7封人口上限8且断满级买副本",
}


def task_conflict_reason(title, mode=None, need=None):
    """影响做任务拉黑判定单点：命中返理由 str, 否则 None。
    need 缺省读目标注册表; need 未知时多元化按影响处理
    （fail-closed, 不猜 need<=4）。"""
    if mode != "phantom_farm":
        return None
    title = normalize_title(title)
    if title not in TASK_CONFLICT_CARDS:
        return None
    if title == "多元化团队":
        if need is None:
            try:
                from custom.core.bond_targets import target_need
                need = target_need()
            except Exception:
                need = None
        if need is not None and need <= 4:
            return None
    return TASK_CONFLICT_CARDS[title]


def decide_wrench_or_furnace_needed(facts):
    """§354 精密拆装·金条件优先纯判定（用户定：需要扳手/
    冶金炉时选择，否则一般）。

    facts: {"furnace": {present, surplus_emblems, demand_gap,
                         blue_diamonds},
            "wrench": {high_difficulty, tool_present,
                       strippable_units}}
    - 冶金炉需要：当前无冶金炉 +（背包有非需要星徽可刷 +
      需求羁绊计数缺口未满足，或有蓝钻待炉升红钻 §437）
      （§251 口径，事实由调用方采集）。
    - 扳手需要：高难度 + 背包/工具区无扳手。机制（用户
      2026-12-19）：低难度扳手无限使用永不算需要；高难度
      扳手是消耗品、无无限兜底。选囤积口径（不要求当下
      存在拆装需求）：拆装需求（卖人/pivot/gather 剥装）
      出现时点不可预测，投资节点又稀疏，等需求出现再找
      扳手来不及；strippable_units 仍记 detail 供校准。
    任一支成立返 True；两支都确知不成立返 False；事实
    缺失/为 None 且无一支成立返 None（调用方按不成立
    处理、按本档 ranked，不暂停猜）。"""
    facts = facts if isinstance(facts, dict) else {}
    furnace = facts.get("furnace") or {}
    wrench = facts.get("wrench") or {}
    detail = {"furnace": dict(furnace), "wrench": dict(wrench)}

    def _branch(needed, known):
        return True if needed else (False if known else None)

    _blue = furnace.get("blue_diamonds")
    _blue_known = _blue is not None
    _surplus_known = all(furnace.get(k) is not None for k in
                         ("surplus_emblems", "demand_gap"))
    f_known = furnace.get("present") is not None and (
        bool(furnace["present"]) or _blue_known or _surplus_known) \
        and (_blue_known or _surplus_known)
    f_needed = bool(furnace.get("present") is False and (
        (_blue_known and _blue)
        or (_surplus_known and furnace["surplus_emblems"]
            and furnace["demand_gap"])))
    detail["furnace_needed"] = _branch(f_needed, f_known)
    w_known = all(wrench.get(k) is not None for k in
                  ("high_difficulty", "tool_present"))
    w_needed = bool(w_known and wrench["high_difficulty"]
                    and not wrench["tool_present"])
    detail["wrench_needed"] = _branch(w_needed, w_known)
    if f_needed or w_needed:
        return True, "wrench_or_furnace_needed", detail
    if f_known and w_known:
        return False, "wrench_and_furnace_not_needed", detail
    return None, "unknown_facts", detail


def record_rating(cards, title, rating, note, date):
    """给已入库卡记一次用户评级（改 cards 列表内条目，返回条目）。

    rating 必须在 USER_RATINGS 内，未知档抛 ValueError 不猜；
    title 不在库抛 KeyError（先入库再评级）。同日同档同 note
    重复调用不重复记（幂等，防重跑脚本刷历史）。"""
    if rating not in USER_RATINGS:
        raise ValueError(f"unknown user_rating: {rating!r}")
    norm = normalize_title(title)
    for card in cards:
        if normalize_title(card["title"]) == norm:
            history = card.setdefault("rating_history", [])
            entry = {"date": date, "rating": rating, "note": note}
            if entry not in history:
                history.append(entry)
            card["user_rating"] = rating
            return card
    raise KeyError(f"investment card not in library: {title}")
NORMAL_CENTERS = (460, 960, 1460)
PAIRED_CENTERS = (514, 1005, 1409)
CARD_FIELDS = ("kind", "title", "aliases", "effect_keywords", "blacklist",
               "restriction", "target_priority", "generic_priority",
               "templates", "confirmed", "source", "samples",
               "first_seen", "last_seen")


def normalize_title(title):
    """标题归一：去空白、分隔符 •・ 统一成 ·、剥尾部标点。"""
    if not title:
        return None
    text = re.sub(r"\s+", "", str(title))
    text = text.replace("•", "·").replace("・", "·")
    text = text.rstrip("?？!！。.,，、:：;；")
    return text or None


def _blank_card(kind, title, *, source, confirmed=True):
    return {
        "kind": kind,
        "title": title,
        "aliases": [],
        "effect_keywords": [],
        "blacklist": False,
        "restriction": False,
        "target_priority": {mode: None for mode in MODES},
        "generic_priority": None,
        "templates": {"normal": None, "paired": None},
        "confirmed": confirmed,
        "source": source,
        "samples": 0,
        "first_seen": None,
        "last_seen": None,
    }


def seed_cards(env_titles):
    """由 env 标题清单建种子卡表（纯函数，JSON 与此对账防漂移）。"""
    cards = []
    env_generic = {normalize_title(name): 10 * (i + 1)
                   for i, name in enumerate(ENV_GENERIC_ORDER)}
    for title in env_titles:
        card = _blank_card("env", title,
                           source="env_titles.json")
        card["generic_priority"] = env_generic.get(normalize_title(title))
        if normalize_title(title) != title:
            card["aliases"] = [normalize_title(title)]
        cards.append(card)
    # ENV_PREFS 里 env_titles 未收的（如连击概念股，表里只有
    # 连击邀请）补条目，否则 generic 映射无处落。
    have = {normalize_title(c["title"]) for c in cards}
    for name in ENV_PREFS:
        if normalize_title(name) in have:
            continue
        card = _blank_card("env", name, source="ENV_PREFS")
        card["generic_priority"] = env_generic.get(normalize_title(name))
        cards.append(card)
    seen = {(c["kind"], normalize_title(c["title"])) for c in cards}
    for title in BLACKLIST_TITLES:
        card = _blank_card("strategy", title,
                           source="upstream INVESTMENT_BLACKLIST")
        card["blacklist"] = True
        card["restriction"] = title in RESTRICTION_WORDS
        card["effect_keywords"] = [title]
        cards.append(card)
        seen.add(("strategy", normalize_title(title)))
    for word in RESTRICTION_WORDS:
        if ("strategy", normalize_title(word)) in seen:
            continue
        card = _blank_card("strategy", word,
                           source="upstream INVESTMENT_RESTRICTIONS")
        card["restriction"] = True
        card["effect_keywords"] = [word]
        cards.append(card)
        seen.add(("strategy", normalize_title(word)))
    return cards


def load_cards(path=None):
    """读卡表 JSON，返回 cards 列表。文件缺失/坏 JSON/结构不对抛错
    （调用方 fail-closed 暂停，不拿空库盲选）。"""
    path = Path(path) if path is not None else DATA_PATH
    data = json.loads(path.read_text(encoding="utf-8"))
    cards = data["cards"] if isinstance(data, dict) else data
    if not isinstance(cards, list) or not cards:
        raise ValueError("investment_cards: empty cards")
    keys = set()
    for card in cards:
        if not isinstance(card, dict) or not card.get("title"):
            raise ValueError("investment_cards: bad card entry")
        key = (card.get("kind"), normalize_title(card["title"]))
        if key in keys:
            raise ValueError(f"investment_cards: duplicate {key}")
        keys.add(key)
    return cards


def save_cards(cards, path=None):
    """原子写卡表（tmp + replace），保留顶层元数据字段。"""
    path = Path(path) if path is not None else DATA_PATH
    meta = {}
    if path.exists():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(old, dict):
                meta = {k: v for k, v in old.items() if k != "cards"}
        except Exception:
            meta = {}
    meta.setdefault("version", 1)
    meta["cards"] = cards
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, path)
    return path


# §376 一次性全刷新令（用户令「全刷新看看」第三次，§316/§351
# 前两次靠手动点）：顶层 meta one_off_refresh_all={titles,note}，
# 精确集命中才逐列刷新、刷完消费删除；新集回 decide 判定，
# 首遇/不可比照旧 pause，不盲选。save_cards 保留 meta 不冲令。
def one_off_refresh_titles(path=None):
    """读刷新令标题集；无令/结构不对返 None（不猜）。"""
    path = Path(path) if path is not None else DATA_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    order = data.get("one_off_refresh_all")
    if not isinstance(order, dict):
        return None
    titles = order.get("titles")
    if not isinstance(titles, list) or len(titles) != 3:
        return None
    if not all(isinstance(t, str) and t for t in titles):
        return None
    return titles


def refresh_order_matches(titles, wanted):
    """纯函数：当前三标题与令精确集（归一后）相等才命中。"""
    if not wanted or not titles or len(titles) != len(wanted):
        return False
    cur = [normalize_title(t) for t in titles]
    if any(t is None for t in cur):
        return False
    return sorted(cur) == sorted(normalize_title(t) for t in wanted)


def consume_one_off_refresh(path=None):
    """消费刷新令：删 meta 键原子写回，cards 与其余 meta 不动。"""
    path = Path(path) if path is not None else DATA_PATH
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "one_off_refresh_all" not in data:
        return False
    del data["one_off_refresh_all"]
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, path)
    return True


# §387 一次性指定选卡令（用户本次指定选某卡，如三卡同 average
# 但关键词档会压过指定卡）：顶层 meta
# one_off_pick={titles,pick,note}，精确集命中且 pick 在集内
# 才覆盖 decide 选 pick，选定关页后消费删除；集不符不生效
# 回 decide，pick 被否决/不在集 pause 不盲选别卡。
def one_off_pick_order(path=None):
    """读指定选卡令；无令/结构不对/pick 不在 titles 返 None。"""
    path = Path(path) if path is not None else DATA_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    order = data.get("one_off_pick")
    if not isinstance(order, dict):
        return None
    titles, pick = order.get("titles"), order.get("pick")
    if not isinstance(titles, list) or len(titles) != 3:
        return None
    if not all(isinstance(t, str) and t for t in titles):
        return None
    if not isinstance(pick, str) or not pick:
        return None
    if normalize_title(pick) not in [normalize_title(t)
                                     for t in titles]:
        return None
    return {"titles": titles, "pick": pick,
            "note": order.get("note")}


def consume_one_off_pick(path=None):
    """消费指定选卡令：删 meta 键原子写回，其余不动。"""
    path = Path(path) if path is not None else DATA_PATH
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "one_off_pick" not in data:
        return False
    del data["one_off_pick"]
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, path)
    return True


def keyword_generic_priority(text):
    """策略三档关键词现算 generic_priority；无命中返回 None。"""
    if not text:
        return None
    for priority, words in STRATEGY_KEYWORD_TIERS:
        if any(word in text for word in words):
            return priority
    return None


def _edit_distance(a, b):
    if abs(len(a) - len(b)) > 2:
        return 3
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                           prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _suspect_blacklist(title_norm, text):
    """黑名单疑似：标题与黑名单名包含/近似，或效果文本含黑名单词
    但标题不是黑名单名本身（原生按整卡文本屏蔽，疑似即不盲点）。
    返回疑似命中的黑名单名或 None。精确黑名单由调用方先判。"""
    for name in BLACKLIST_TITLES:
        if title_norm and title_norm != name and (
                name in title_norm or title_norm in name
                or (len(title_norm) >= 3
                    and _edit_distance(title_norm, name) <= 1)):
            return name
        if text and name in text and title_norm != name:
            return name
    return None


def _index(cards):
    by_title = {}
    for card in cards:
        by_title.setdefault(normalize_title(card["title"]), []).append(card)
        for alias in card.get("aliases") or ():
            by_title.setdefault(normalize_title(alias), []).append(card)
    return by_title


def _pick_entry(candidates, kind):
    if not candidates:
        return None
    for card in candidates:
        if kind is None or card.get("kind") == kind:
            return card
    return candidates[0]


def identify(titles=None, texts=None, *, frame=None, kind=None,
             mode=None, cards=None, path=None):
    """识别三选项（纯函数，不写盘）。

    titles/texts 为等长序列（title 可为 None=读不到，text 为效果
    文本或 None）；或传 frame 现读 investment_card_title/texts，
    kind 缺省按 frame.choice 推（投资环境=env，其余 strategy）。
    返回 list[dict]，每列含 known/confirmed/blacklist/restriction/
    suspect_blacklist/unknown/generic_priority/target_priority/
    vetoed/entry（条目副本或 None）。
    """
    if frame is not None:
        if kind is None:
            kind = "env" if getattr(frame, "choice", None) == "投资环境" \
                else "strategy"
        titles, texts = [], []
        for i in range(3):
            label = frame.investment_card_title(i)
            titles.append(label.text if label is not None else None)
            texts.append("".join(
                lab.text for lab in frame.investment_card_texts(i)))
    titles = list(titles or ())
    texts = list(texts or ())
    if cards is None:
        cards = load_cards(path)
    by_title = _index(cards)
    out = []
    for i, title in enumerate(titles):
        text = texts[i] if i < len(texts) else None
        norm = normalize_title(title)
        entry = _pick_entry(by_title.get(norm), kind) if norm else None
        match = "unreadable" if not norm else (
            "title" if entry and normalize_title(entry["title"]) == norm
            else "alias" if entry else "unknown")
        blacklist = bool(entry and entry.get("blacklist")) \
            or norm in BLACKLIST_TITLES
        restriction_hits = [w for w in RESTRICTION_WORDS
                            if text and w in text]
        restriction = bool(entry and entry.get("restriction")) \
            or bool(restriction_hits) or norm in RESTRICTION_WORDS
        suspect = None if blacklist else _suspect_blacklist(norm, text)
        generic = entry.get("generic_priority") if entry else None
        keyword_generic = keyword_generic_priority(
            (title or "") + (text or "")) if kind == "strategy" else None
        if generic is None:
            generic = keyword_generic
        target = None
        if entry and mode:
            target = (entry.get("target_priority") or {}).get(mode)
        out.append({
            "index": i,
            "title": title,
            "text": text,
            "kind": kind,
            "known": entry is not None,
            "confirmed": bool(entry and entry.get("confirmed")),
            "match": match,
            "entry": copy.deepcopy(entry) if entry else None,
            "blacklist": blacklist,
            "restriction": restriction,
            "restriction_hits": restriction_hits,
            "suspect_blacklist": suspect,
            "unknown": entry is None,
            "generic_priority": generic,
            "keyword_generic_priority": keyword_generic,
            "user_rating": (entry.get("user_rating")
                            if entry and entry.get("user_rating")
                            in USER_RATINGS else None),
            "prefer_if": (entry.get("prefer_if")
                          if entry and entry.get("prefer_if")
                          in PREFER_CONDITIONS else None),
            "prefer_if_unknown": (
                entry.get("prefer_if") if entry
                and entry.get("prefer_if")
                and entry.get("prefer_if") not in PREFER_CONDITIONS
                else None),
            "target_priority": target,
            "vetoed": blacklist or restriction or suspect is not None,
        })
    return out


def _low_supervision_pick(base, cards, reason):
    """§359 低监督模式投资默认处置:pause 改选第一张候选并记候选登记。
    非低监督模式返 None,原 pause 语义不变。"""
    try:
        from custom.core import low_supervision
        if not low_supervision.enabled() or not cards:
            return None
        low_supervision.record_candidate(
            "investment_" + reason,
            {"cards": [c.get("title") for c in cards]})
        top = cards[0]
        return {**base, "action": "pick", "index": top["index"],
                "title": top.get("title"),
                "reason": "low_supervision_default_" + reason}
    except Exception as exc:
        if getattr(exc, "_m7a_paused", False):
            raise
        return None


def _prepare_identified(identified, *, mode=None, paired=False):
    """decide/refresh_plan 共用否决标记（phantom 冲突/成组否决）。"""
    identified = [dict(c) for c in (identified or ())]
    if mode == "phantom_farm":
        for c in identified:
            _reason = task_conflict_reason(c.get("title"),
                                           mode=mode)
            if _reason:
                c["vetoed"] = True
                c["phantom_conflict"] = True
                c["task_conflict"] = _reason
    if paired and len(identified) >= 3 and (
            identified[1]["vetoed"] or identified[2]["vetoed"]):
        for col in identified[1:3]:
            col["vetoed"] = True
            col["group_vetoed"] = True
    return identified


def _phantom_emblem_tier(c, *, mode=None, conditions=None):
    # §399/§437 phantom 刷幻月星徽源档内分序（小=优先）：
    # 0 直给幻月星徽/星徽秘典 > 1 红钻 > 2 蓝钻/和平
    # 手枪/冶金炉（炉只在需要条件成立时）> 3 随机/指定
    # 星徽（fodder 或搏幻月）> 4 财富宝钻。手枪是幻月
    # 星徽直接材料（红钻+手枪）§437 补接。
    if mode != "phantom_farm" or c.get("kind") != "strategy":
        return None
    conditions = conditions if isinstance(conditions, dict) else {}
    text = (c.get("title") or "") + (c.get("text") or "") + \
        ((c.get("entry") or {}).get("effect_text") or "")
    # 装备变现类「可出售…星徽和财富宝钻」只是可卖清单，
    # 不是获得星徽/宝钻，剔除该句防关键词误伤（§437）。
    text = re.sub(r"可出售[^。]*。", "", text)
    # §462 任意目标：0 直给目标星徽/秘典 > 1 公式钻 >
    # 2 其他钻/公式简易/冶金炉(需要时) > 3 随机星徽 > 4 宝钻
    from custom.core.bond_targets import target_bond
    from custom.core.emblem_demand import EMBLEM_FORMULA
    _bond = target_bond()
    _diamond, _base = EMBLEM_FORMULA.get(_bond, (None, None))
    if _bond + "星徽" in text or "星徽秘典" in text:
        return 0
    if _diamond and _diamond in text:
        return 1
    if "红钻" in text or "蓝钻" in text or \
            (_base and _base in text):
        return 2
    if "冶金炉" in text and conditions.get(
            "wrench_or_furnace_needed") is True:
        return 2
    if "星徽" in text:
        return 3
    if "财富宝钻" in text:
        return 4
    return None


def _rank_key(c, *, mode=None, conditions=None, invite_order=None):
    conditions = conditions if isinstance(conditions, dict) else {}
    invite_order = invite_order or {}
    if c["target_priority"] is not None:
        return (0, c["target_priority"], c["index"])
    invite_idx = invite_order.get(normalize_title(c["title"]))
    if c.get("kind") == "env" and invite_idx is not None:
        return (1, invite_idx, c["index"])
    tier = _phantom_emblem_tier(c, mode=mode, conditions=conditions)
    if tier is not None:
        return (2, tier, c["index"])
    if c.get("user_rating") == "significantly_high":
        return (3, 0, c["index"])
    if c["generic_priority"] is not None \
            and c["generic_priority"] < 40:
        return (4, c["generic_priority"], c["index"])
    if c.get("user_rating") == "above_average":
        return (5, 0, c["index"])
    if c.get("prefer_if") and conditions.get(c["prefer_if"]) is True:
        return (6, 0, c["index"])
    if c.get("user_rating") == "average":
        return (7, 0, c["index"])
    if c["generic_priority"] is not None:
        return (8, c["generic_priority"], c["index"])
    return (9, 0, c["index"])


def _is_ranked(c, *, mode=None, conditions=None):
    return bool(
        c.get("known") and not c.get("vetoed")
        and c.get("user_rating") != "negative"
        and (_phantom_emblem_tier(c, mode=mode,
                                  conditions=conditions) is not None
             or c["target_priority"] is not None
             or c["generic_priority"] is not None
             or c.get("user_rating") in USER_RATINGS
             or c.get("kind") == "env"))


def _is_good(c, *, mode=None, conditions=None):
    """§445 投资「好」标准线：target_priority / phantom 星徽
    源档 / significantly_high / above_average（略高于平均）
    / prefer_if 条件成立。generic 关键词档、average、未评级
    不算好——全没好的时最后一个也刷新（用户补充）。"""
    conditions = conditions if isinstance(conditions, dict) else {}
    if not _is_ranked(c, mode=mode, conditions=conditions):
        return False
    return bool(
        c["target_priority"] is not None
        or _phantom_emblem_tier(c, mode=mode,
                                conditions=conditions) is not None
        or c.get("user_rating") in ("significantly_high",
                                    "above_average")
        or (c.get("prefer_if")
            and conditions.get(c["prefer_if"]) is True))


def refresh_plan(identified, counts, *, mode=None, paired=False,
                 conditions=None):
    """§445 投资策略单卡刷新迭代（用户定）：判定当前最高，
    除了最高的都刷新，直到除了最高都 0 为止，最多浪费一次
    （终局最高那列的刷新次数可能没用掉）；全没好的（最高
    未过 _is_good 标准线）最后一个也刷新，不浪费。

    纯函数，一次只给一列刷新（最差的非最高列先刷，最高不
    好也保留到最后才刷），调用方刷完新鲜帧重读重判——新卡
    可能变最高，旧最高随之进刷新集。每列次数有限，迭代必
    终止。最高口径与 decide 同一 rank 键；ranked 之外依次
    未评级 > negative > 未知 > 疑似黑名单 > 否决（全未知/
    全未评级时最高按列序暂定，刷其余两列找更好的，最后
    一个也刷，终局仍无 ranked 交 decide 暂停）。
    counts 任一 None/非法返 pause（None 不是 0，不猜）。
    返回 {action: refresh|done|pause, keep_index, refresh_index,
    order, counts, top_good, reason}；done=非最高全 0 且
    （最高是好的或最高次数也 0），交 decide 选卡。"""
    identified = _prepare_identified(
        identified, mode=mode, paired=paired)
    conditions = conditions if isinstance(conditions, dict) else {}
    counts = list(counts or ())
    if len(counts) != len(identified) or any(
            not isinstance(n, int) or isinstance(n, bool) or n < 0
            for n in counts):
        return {"action": "pause", "reason": "refresh_count_unknown",
                "keep_index": None, "refresh_index": None,
                "order": [], "counts": counts}

    def _order_key(c):
        if _is_ranked(c, mode=mode, conditions=conditions):
            return (0,) + _rank_key(c, mode=mode,
                                    conditions=conditions)
        if c.get("known") and not c.get("vetoed") \
                and c.get("user_rating") != "negative":
            tier = 1  # 未评级已知卡
        elif c.get("known") and not c.get("vetoed"):
            tier = 2  # negative
        elif c.get("unknown"):
            tier = 3
        elif c.get("suspect_blacklist"):
            tier = 4
        else:
            tier = 5  # 否决
        return (tier, 0, 0, c["index"])

    ordered = sorted(identified, key=_order_key)
    order = [c["index"] for c in ordered]
    if not ordered:
        return {"action": "pause", "reason": "refresh_no_cards",
                "keep_index": None, "refresh_index": None,
                "order": [], "counts": counts}
    keep = ordered[0]["index"]
    top_good = _is_good(ordered[0], mode=mode,
                        conditions=conditions)
    # 最差的非最高且次数 >0 者先刷（最高不好也留到最后）。
    for c in reversed(ordered[1:]):
        if counts[c["index"]] > 0:
            return {"action": "refresh", "reason": "refresh_non_top",
                    "keep_index": keep,
                    "refresh_index": c["index"],
                    "order": order, "counts": counts,
                    "top_good": top_good}
    # 非最高全 0：最高是好的就停（浪费其次数至多一次）；
    # 全没好的最后一个也刷新。
    if not top_good and counts[keep] > 0:
        return {"action": "refresh",
                "reason": "refresh_last_not_good",
                "keep_index": keep, "refresh_index": keep,
                "order": order, "counts": counts,
                "top_good": top_good}
    return {"action": "done", "reason": "non_top_exhausted",
            "keep_index": keep, "refresh_index": None,
            "order": order, "counts": counts,
            "top_good": top_good}


def decide(identified, *, mode=None, paired=False, conditions=None,
           env_invite_order=()):
    """三选项决策（纯函数）。

    优先级：blacklist/restriction/疑似黑名单硬否决 >
    target_priority[mode] > significantly_high > generic_priority
    > above_average > prefer_if 条件成立（§354，优先于一般档
    同类）> average；同档按列序。conditions={条件名: bool}，
    缺失/未知条件按不成立（按本档，不暂停）。
    paired 布局右组 (1,2) 成组领取：组内任一否决整组否决
    （原生 _blacklisted_investment_columns 同口径）。
    返回 {action, index, title, reason, ranked, unknown, suspect}：
    - pick：有带优先级的合格卡；
    - pause：三卡全未知/读不到（all_unknown）、无合格卡且有
      黑名单疑似（blacklist_suspect）、全被否决（all_vetoed）；
    - no_pick：理论残留（env 兜底/评级档已覆盖，调用方
      按 pause 处理，不转上游）。
    """
    identified = _prepare_identified(
        identified, mode=mode, paired=paired)
    unknown = [c["index"] for c in identified if c["unknown"]]
    suspect = [c["index"] for c in identified if c["suspect_blacklist"]]
    eligible = [c for c in identified
                if c["known"] and not c["vetoed"]]
    conditions = conditions if isinstance(conditions, dict) else {}
    invite_order = {normalize_title(t): i
                    for i, t in enumerate(env_invite_order or ())}

    def _prefer_met(c):
        name = c.get("prefer_if")
        return bool(name and conditions.get(name) is True)

    def _tier(c):
        return _phantom_emblem_tier(c, mode=mode,
                                    conditions=conditions)

    def _phantom_emblem_source(c):
        return _tier(c) is not None

    ranked = sorted(
        (c for c in eligible
         if _is_ranked(c, mode=mode, conditions=conditions)),
        key=lambda c: _rank_key(c, mode=mode,
                                conditions=conditions,
                                invite_order=invite_order))
    base = {"index": None, "title": None,
            "ranked": [c["index"] for c in ranked],
            "unknown": unknown, "suspect": suspect, "mode": mode,
            "conditions": dict(conditions),
            "prefer_met": [c["index"] for c in ranked
                           if _prefer_met(c)],
            "phantom_tiers": {c["index"]: _tier(c)
                              for c in identified
                              if _tier(c) is not None
                              and not c.get("phantom_conflict")},
            "phantom_conflict": [c["index"] for c in identified
                                 if c.get("phantom_conflict")],
            "task_conflict": {c["index"]: c["task_conflict"]
                              for c in identified
                              if c.get("task_conflict")}}
    if identified and len(unknown) == len(identified):
        return _low_supervision_pick(base, identified, "all_unknown") or {
            **base, "action": "pause", "reason": "all_unknown"}
    if ranked:
        top = ranked[0]
        return {**base, "action": "pick", "index": top["index"],
                "title": top["title"],
                "reason": "target_priority"
                if top["target_priority"] is not None
                else "env_invite_order"
                if top.get("kind") == "env" and normalize_title(
                    top["title"]) in invite_order
                else "phantom_emblem_source"
                if _phantom_emblem_source(top)
                else "user_rating_significantly_high"
                if top.get("user_rating") == "significantly_high"
                else "generic_priority"
                if top["generic_priority"] is not None
                and top["generic_priority"] < 40
                else "user_rating_above_average"
                if top.get("user_rating") == "above_average"
                else "prefer_condition_met"
                if _prefer_met(top)
                else "user_rating_average"
                if top.get("user_rating") == "average"
                else "generic_emblem_default"
                if top["generic_priority"] is not None
                else "env_first_known"}
    if not eligible:
        reason = "blacklist_suspect" if suspect else "all_vetoed"
        return _low_supervision_pick(base, identified, reason) or {
            **base, "action": "pause", "reason": reason}
    # §354 ranked 空且场上有 negative/未评级候选（策略卡）：
    # 直接 pause 等评级，不转上游打分（上游按关键词档会
    # 选 negative/未评级卡，validate 拒后才暂停，16:49 实锤）。
    # 环境卡不适用：env 无评级是常态，靠邀请序/generic/兜底。
    if any(c.get("kind") == "strategy" for c in eligible) and any(
            c.get("user_rating") in (None, "negative")
            for c in eligible):
        return _low_supervision_pick(base, eligible,
                            "no_ranked_unrated_or_negative") or {
            **base, "action": "pause",
            "reason": "no_ranked_unrated_or_negative"}
    return {**base, "action": "no_pick", "reason": "no_priority"}


def crop_box(center_x, paired=False):
    """模板裁片框（纯函数）：normal x±145/y177-375，
    paired x±145/y300-500（上游 investment_layout_changed 口径）。"""
    top, bottom = (300, 500) if paired else (177, 375)
    return (center_x - 145, top, center_x + 145, bottom)


def centers(paired=False):
    return PAIRED_CENTERS if paired else NORMAL_CENTERS


def _save_template(frame, box, dest):
    """live 帧有图才裁：frame.crop 数组走 cv2，PIL image 走 crop。
    成功返回 True；无图/异常返回 False（不阻断决策）。"""
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        image = getattr(frame, "image", None)
        if image is not None and hasattr(image, "crop"):
            image.crop(box).save(str(dest))
            return dest.exists()
        crop = frame.crop(box)
        if crop is None or getattr(crop, "shape", (0, 0))[0] < 20:
            return False
        import cv2

        ok, buf = cv2.imencode(".png", crop[:, :, ::-1])
        if not ok:
            return False
        dest.write_bytes(buf.tobytes())
        return True
    except Exception:
        return False


def record_seen(identified, *, kind=None, frame=None, paired=False,
                cards=None, path=None, now=None, persist=True,
                template_saver=None):
    """三选项读数入库：已知卡 samples+1/first/last_seen 更新；
    未知标题建候选（confirmed=False）；live 帧有图且该布局
    模板为空时裁片存 investment_templates/ 并记文件名。
    返回 {added_candidates, updated, templates_saved}。
    persist=False 时只改内存 cards（离线测试用）。"""
    path = Path(path) if path is not None else DATA_PATH
    if cards is None:
        cards = load_cards(path)
    stamp = now or time.strftime("%Y-%m-%d %H:%M:%S")
    by_key = {(c.get("kind"), normalize_title(c["title"])): c
              for c in cards}
    by_title = _index(cards)
    added, updated, saved = [], [], []
    layout = "paired" if paired else "normal"
    for col in identified or ():
        title = col.get("title")
        norm = normalize_title(title)
        if not norm:
            continue
        col_kind = kind or col.get("kind") or "strategy"
        entry = by_key.get((col_kind, norm)) or _pick_entry(
            by_title.get(norm), col_kind)
        if entry is None:
            entry = _blank_card(col_kind, title,
                                source="live_candidate",
                                confirmed=False)
            entry["blacklist"] = bool(col.get("blacklist"))
            entry["restriction"] = bool(col.get("restriction"))
            entry["effect_keywords"] = [
                w for _p, words in STRATEGY_KEYWORD_TIERS
                for w in words if col.get("text") and w in col["text"]]
            cards.append(entry)
            by_key[(col_kind, norm)] = entry
            by_title.setdefault(norm, []).append(entry)
            added.append(title)
        entry["samples"] = int(entry.get("samples") or 0) + 1
        if not entry.get("first_seen"):
            entry["first_seen"] = stamp
        entry["last_seen"] = stamp
        updated.append(entry["title"])
        templates = entry.setdefault(
            "templates", {"normal": None, "paired": None})
        if frame is not None and not templates.get(layout):
            fname = (hashlib.sha256(
                f"{entry['kind']}:{entry['title']}".encode("utf-8")
            ).hexdigest()[:12] + f"_{layout}.png")
            dest = path.parent / TEMPLATE_DIRNAME / fname
            saver = template_saver or _save_template
            box = crop_box(centers(paired)[col["index"]], paired)
            try:
                if saver(frame, box, dest):
                    templates[layout] = fname
                    saved.append(fname)
                    if persist:
                        # §478 生长同轮写登记（离线 persist=False 不写）
                        try:
                            from custom.core.recognition_registry \
                                import update_entry
                            update_entry(
                                entry["title"], "investment",
                                f"data/{TEMPLATE_DIRNAME}/{fname}",
                                "live_candidate", "首遇入库生长",
                                root=path.parent.parent)
                        except Exception:
                            pass
            except Exception:
                pass
    if persist:
        save_cards(cards, path)
    return {"added_candidates": added, "updated": updated,
            "templates_saved": saved, "cards": cards}
