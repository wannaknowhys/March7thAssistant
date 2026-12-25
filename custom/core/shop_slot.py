"""§132 商店位 tagged union（2026-12-15 用户令重构）。

旧感知的问题不是阈值不够严，而是类型不存在：offer 只有一个
name 字符串，「确认非神迹」「已知可刷新」「OCR 变体待还原」
全挤在排除集一个集合里，语义滑移三处（03:09「光」=爻光
漏读被当已知卡刷新掉）。本模块把每个商店栏位分类成带标签
的变体，决策层只能对变体分发，不许再拿裸名字猜身份：

- SoldOutSlot        缺栏且空栏确知（售空，正常）
- CharacterSlot      角色身份多路证据重合确知（可买/可刷新过）
- EquipmentSlot      装备/物品身份确知（可刷新过，不买）
- MiracleSlot        已知神迹确知（买；买不起禁刷新保住）
- MiracleFirstSeenSlot 神迹类证据确知、身份未登记（首遇暂停
                     定性；禁刷新，恢复=买，沿 §79 语义）
- UnknownSlot        证据不足/冲突/缺失（暂停留样本；禁买禁刷）

严格口径（§197 用户令：角色身份全 4 路选 3）：
- 角色四路 = 名字（精确/尾标点剥后精确/OCR 误读模式唯一
  候选）、报价、边框、头像高匹配（≥0.85 且领先≥0.15）；
  至少三路同指同一角色才确知，任一路可缺失/读错。候选可由
  名字路提出，也可在名字未登记且无 alt 候选时由头像高匹配
  提出（白日露案：名字路败，报价+边框+头像三路同指白露）。
- 两类冲突不算普通异议票、仍一票否决：头像高匹配指向另一
  角色（两条身份路正面冲突，报价/边框只是费用档不能裁决）、
  神迹类证据为真。神迹类未知不否决，与旧精确名路一致。
- 月七/光/日露不再有登记表身份；四路凑满三路是 Character，
  不满三路是 Unknown 暂停——排除集概念彻底删除。
- 装备：名字精确在装备登记表 + 报价读到 + 神迹类证据确知
  为假 + 头像不高匹配角色。阿哈·简易武装箱是登记表里的
  真物品（misc），不是排除项；类证据读不到 = Unknown。
  §393 红色剪影装备（翻飞之币）卡面与神迹同视觉类，24 张
  神迹模板全 0.832–0.979、最佳次佳间隔 0.001，类分只证
  「红卡」不证神迹身份；名字精确 + 报价与装备商店价登记表
  精确命中作装备正证据压过类票（dissent 记 miracle_class
  并 log），与 §134 神迹名字+费用定身份对称。报价未登记/
  不符时类票仍否决暂停登记，不发明类分间隔阈值。
- 已知神迹（§134 用户定：靠名字+费用，图片只定类 tag）：
  名字精确在登记表 + 报价 == 登记费用 + 神迹类证据为真
  即确知，模板身份分只记 log 不否决——商店变紫对商店
  镀金同图异文交叉 0.998 落进同卡区间，身份分对同系列
  无区分力。误读神迹名（鼓作气←一鼓作气）名字路不精确，
  仍须模式唯一+报价+类证据+身份分≥0.99 同指候选，且
  other 否决只算报价相容对手（登记费用 == 实测报价；
  已被报价路排除的对手不重复计票），否则首遇/Unknown
  暂停，不再有别名集。
- 首遇神迹：名字未登记但神迹类证据为真 + 报价读到。
- 其余一切（空名、缺栏非空、报价/边框/头像/类证据缺失或
  冲突、重复栏位）= Unknown，带 reasons 证据链暂停。

纯分类：证据（头像/神迹模板分）由调用方采集传入，本模块
不读帧、不 log、不暂停。offer 原对象保留在变体里供执行层
点击/回执，resolved name/cost 只在确知变体上存在。
"""

from dataclasses import dataclass, field, replace
from typing import ClassVar

TAIL_PUNCT = "?？!！。…·、,，;；:："
PORTRAIT_HIGH_SCORE = 0.85
PORTRAIT_HIGH_LEAD = 0.15
MIRACLE_IDENTITY_MIN = 0.99


@dataclass(frozen=True)
class SlotEvidence:
    """一栏的非名字证据。None = 该路没读到（弃权不算同意）。"""
    portrait_name: object = None
    portrait_score: object = None
    portrait_second: object = None
    miracle_class: object = None      # True/False/None 三态（§106）
    miracle_class_score: object = None
    miracle_best: object = None
    miracle_best_score: object = None
    miracle_same_score: object = None
    miracle_other_name: object = None
    miracle_other_score: object = None
    miracle_scores: object = None   # {神迹名: 分} 全表（§134）
    # §297 亮度归一化重匹配（只在原始分将触发否决/票不足时
    # 才算，happy path 原始高匹配不算）：True=portrait_* 为
    # 归一化后读数，raw_* 为原始读数，供 log 对账。
    portrait_normalized: object = None
    portrait_raw_name: object = None
    portrait_raw_score: object = None
    portrait_raw_second: object = None

    def portrait_high(self):
        return (self.portrait_name is not None
                and self.portrait_score is not None
                and self.portrait_score >= PORTRAIT_HIGH_SCORE
                and self.portrait_second is not None
                and self.portrait_score - self.portrait_second
                >= PORTRAIT_HIGH_LEAD)

    def as_dict(self):
        return {k: getattr(self, k) for k in (
            "portrait_name", "portrait_score", "portrait_second",
            "miracle_class", "miracle_class_score", "miracle_best",
            "miracle_best_score", "miracle_same_score",
            "miracle_other_name", "miracle_other_score",
            "miracle_scores", "portrait_normalized",
            "portrait_raw_name", "portrait_raw_score",
            "portrait_raw_second")}


@dataclass(frozen=True)
class _Slot:
    kind: ClassVar[str] = "slot"
    column: object
    raw_name: object
    offer: object = None
    evidence: SlotEvidence = field(default_factory=SlotEvidence)
    reasons: tuple = ()

    def detail(self):
        return {"kind": self.kind, "column": self.column,
                "raw_name": self.raw_name,
                "name": getattr(self, "name", None),
                "cost": getattr(self, "cost", None),
                # §150 证据缺口：Unknown 的 cost 恒 None 看不出哪路
                # 读错，offer 原始报价/边框/冲突原样进 log。
                "candidate": getattr(self, "candidate", None),
                "offer_cost": getattr(self.offer, "cost", None),
                "offer_border": getattr(self.offer, "border", None),
                "offer_conflict": getattr(self.offer, "conflict", None),
                "reasons": list(self.reasons),
                "dissent": list(getattr(self, "dissent", ())),
                "evidence": self.evidence.as_dict()}


@dataclass(frozen=True)
class SoldOutSlot(_Slot):
    kind: ClassVar[str] = "sold_out"


@dataclass(frozen=True)
class CharacterSlot(_Slot):
    kind: ClassVar[str] = "character"
    name: str = ""
    cost: object = None
    stars: int = 1
    ocr_pattern: object = None
    dissent: tuple = ()          # 读错但被多路重合压过的路


@dataclass(frozen=True)
class EquipmentSlot(_Slot):
    kind: ClassVar[str] = "equipment"
    name: str = ""
    cost: object = None
    dissent: tuple = ()          # §393 被名+报价正证据压过的路


@dataclass(frozen=True)
class MiracleSlot(_Slot):
    kind: ClassVar[str] = "miracle"
    name: str = ""
    cost: object = None
    ocr_pattern: object = None
    policy: str = "buy"   # §232 登记口径 buy/never


@dataclass(frozen=True)
class MiracleFirstSeenSlot(_Slot):
    kind: ClassVar[str] = "miracle_first_seen"
    cost: object = None
    # §339 alt 候选已登记神迹但身份分未证：候选名随槽位走，
    # 用户确认买后按候选名 grow 模板（下次身份分可证），
    # 不拿 OCR 截断名入库污染模板库。
    candidate: object = None


@dataclass(frozen=True)
class UnknownSlot(_Slot):
    kind: ClassVar[str] = "unknown"


KNOWN_KINDS = ("sold_out", "character", "equipment", "miracle")


def strip_tail_punct(name):
    if not name:
        return name
    stripped = name.rstrip(TAIL_PUNCT)
    return stripped or name


def _weighted_alt(raw, pool):
    try:
        from custom.core.ocr_alt import weighted_alt
    except ImportError:  # 离线 spec 加载
        from ocr_alt import weighted_alt
    return weighted_alt(raw, pool)


def _unique_alt(raw, pool):
    """§297 加权编辑距离名字票（只在未精确命中、将否决前算；
    happy path 精确命中根本不进这里）。门：最优分 ≤0.6 且与
    第二名间隔 ≥0.8。返 (score,pattern,name) 或 (None,reason)，
    reason 带连续分供 log 校准。"""
    hit = _weighted_alt(raw, pool)
    if not hit["ok"]:
        return None, "weighted_alt_fail:%s:%.2f/%.2f" % (
            hit["candidate"], hit["score"] or -1,
            hit["second_score"] if hit["second_score"] is not None
            else -1)
    pattern = "weighted:%.2f/%.2f" % (
        hit["score"],
        hit["second_score"] if hit["second_score"] is not None else -1)
    return (hit["score"], pattern, hit["candidate"]), None


def _character_slot(offer, raw, name, chars, ev, *, pattern=None,
                    aha_names=(), name_route="exact"):
    """角色严格判定：返 CharacterSlot 或 UnknownSlot。"""
    column = getattr(offer, "column", None)
    price = getattr(offer, "cost", None)
    border = getattr(offer, "border", None)
    stars = getattr(offer, "stars", 1) or 1
    base = (chars.get(name) or {}).get("cost")
    aha = name in set(aha_names or ())
    reasons = []
    if base is None:
        reasons.append("character_cost_unregistered")
    expected = base * (3 ** (stars - 1)) if base else None
    price_ok = price in (4, 5, 7) if aha else (
        expected is not None and price == expected)
    border_ok = border in (4, 5) if aha else (
        base is not None and border == base)
    portrait_ok = ev.portrait_high() and ev.portrait_name == name
    # 一票否决：头像高匹配指向他人 / 神迹类证据为真。
    if ev.portrait_high() and ev.portrait_name != name:
        reasons.append("portrait_points_elsewhere:%s" % ev.portrait_name)
    if ev.miracle_class is True:
        reasons.append("miracle_class_true")
    # §197 全 4 选 3：名字路 exact/alt 计一票，portrait 候选
    # 时名字路明确败票；报价/边框/头像各一票。冲突否决已在
    # 上面记 reasons，不许靠费用档两票压过身份冲突。
    name_ok = name_route in ("exact", "alt")
    votes = {"name": bool(name_ok), "price": bool(price_ok),
             "border": bool(border_ok), "portrait": bool(portrait_ok)}
    if sum(votes.values()) < 3:
        reasons.append(
            "character_evidence_lt3_of_name_price_border_portrait")
    if reasons:
        return UnknownSlot(column=column, raw_name=raw, offer=offer,
                           evidence=ev, reasons=tuple(reasons))
    dissent = tuple(route for route, ok in votes.items() if not ok)
    cost = price if aha else expected
    return CharacterSlot(column=column, raw_name=raw, offer=offer,
                         evidence=ev, name=name, cost=cost,
                         stars=stars, ocr_pattern=pattern,
                         dissent=dissent)


def _equipment_slot(offer, raw, name, ev, equipment_prices=None):
    column = getattr(offer, "column", None)
    price = getattr(offer, "cost", None)
    reasons = []
    dissent = ()
    if not isinstance(price, int) or price < 0:
        reasons.append("equipment_price_unknown")
    if ev.miracle_class is True:
        # §393 类票为真只证红卡视觉类；名字已精确命中装备
        # 登记表（classify 顺序保证非角色/非已登记神迹），
        # 报价再与商店价登记精确命中即装备身份正证据，
        # 压过类票。未登记/报价不符不猜，暂停登记价格。
        registered = (equipment_prices or {}).get(name)
        if registered is not None and price == registered:
            dissent = ("miracle_class",)
        else:
            reasons.append("equipment_miracle_class_not_false")
            reasons.append(
                "equipment_shop_price_unregistered"
                if registered is None
                else "equipment_shop_price_mismatch")
    elif ev.miracle_class is not False:
        # 类证据读不到（None）仍 Unknown：反证器瞎了不自动过。
        reasons.append("equipment_miracle_class_not_false")
    if ev.portrait_high():
        reasons.append("portrait_points_character:%s" % ev.portrait_name)
    if reasons:
        return UnknownSlot(column=column, raw_name=raw, offer=offer,
                           evidence=ev, reasons=tuple(reasons))
    return EquipmentSlot(column=column, raw_name=raw, offer=offer,
                         evidence=ev, name=name, cost=price,
                         dissent=dissent)


def _compatible_other(ev, name, price, miracles):
    """报价相容对手的最高模板分（§134）：只算登记费用 ==
    实测报价的异卡；已被报价路排除的对手不重复计票。
    全表分数在场时逐名算；只有 top-other 摘要时，对手
    报价不相容/未登记即不计（次高相容对手无摘要可查，
    采集层已补全表，此路只兜旧证据）。返 (对手名, 分)。"""
    scores = ev.miracle_scores
    if isinstance(scores, dict) and scores:
        cands = [(n, s) for n, s in scores.items()
                 if n != name and isinstance(s, (int, float))
                 and (miracles.get(n) or {}).get("cost") == price]
        if not cands:
            return None, None
        return max(cands, key=lambda kv: kv[1])
    other = ev.miracle_other_name
    if (other and other != name
            and (miracles.get(other) or {}).get("cost") == price):
        return other, ev.miracle_other_score
    return None, None


def _miracle_slot(offer, raw, name, info, ev, *, pattern=None,
                  miracles=None):
    column = getattr(offer, "column", None)
    price = getattr(offer, "cost", None)
    reasons = []
    if price != (info or {}).get("cost"):
        reasons.append("miracle_price_mismatch")
    if ev.miracle_class is not True:
        reasons.append("miracle_class_not_true")
    if ev.portrait_high():
        reasons.append("portrait_points_character:%s" % ev.portrait_name)
    if pattern is not None:
        # 误读名无精确名字路，身份分必须同指候选且 ≥0.99，
        # 且不输报价相容对手（§134）。
        best = ev.miracle_best_score
        if not (ev.miracle_best == name and best is not None
                and best >= MIRACLE_IDENTITY_MIN):
            reasons.append("miracle_alt_identity_not_proven")
        else:
            other_name, other_score = _compatible_other(
                ev, name, price, miracles or {})
            if other_score is not None and other_score >= best:
                reasons.append(
                    "miracle_identity_loses_to_compatible_other:%s"
                    % other_name)
    # 精确名路（§134）：名字+费用+类 tag 定身份，模板身份
    # 分只随 evidence 记 log，不否决（同图异文交叉可达
    # 0.998，否决只会误停不会防误买）。
    if reasons:
        return UnknownSlot(column=column, raw_name=raw, offer=offer,
                           evidence=ev, reasons=tuple(reasons))
    return MiracleSlot(column=column, raw_name=raw, offer=offer,
                       evidence=ev, name=name, cost=price,
                       ocr_pattern=pattern,
                       policy=(info or {}).get("policy", "buy"))


def classify_offer(offer, ev, *, chars, equipment, miracles,
                   aha_names=(), equipment_prices=None):
    """单栏分类。chars {名:{cost}}、equipment 名集、
    miracles {名:{cost}}、equipment_prices {装备名:商店价}
    （§393 名+报价正证据）。返 tagged union 变体之一。"""
    column = getattr(offer, "column", None)
    raw = getattr(offer, "name", None)
    ev = ev or SlotEvidence()
    if column is None or not isinstance(column, int) \
            or not 0 <= column < 5:
        return UnknownSlot(column=column, raw_name=raw, offer=offer,
                           evidence=ev, reasons=("column_unknown",))
    if not raw or not isinstance(raw, str):
        return UnknownSlot(column=column, raw_name=raw, offer=offer,
                           evidence=ev, reasons=("name_empty",))
    # 尾标点：剥后精确命中才按剥后名走严格判定，raw 保留。
    # §134：raw 本身是登记名时不剥——「商店镀金！」的！
    # 是名字的一部分，剥掉永不精确命中登记表。
    name = raw if (raw in chars or raw in miracles
                   or raw in equipment) else strip_tail_punct(raw)
    # 特权装备：全名或去「·特权」后在装备表。
    equip_name = None
    if name in equipment:
        equip_name = name
    elif name.endswith("·特权") and name[:-3] in equipment:
        equip_name = name
    if name in chars:
        return _character_slot(offer, raw, name, chars, ev,
                               aha_names=aha_names)
    if name in miracles:
        return _miracle_slot(offer, raw, name, miracles[name], ev)
    if equip_name is not None:
        return _equipment_slot(offer, raw, equip_name, ev,
                               equipment_prices)
    # 未登记名：先试 OCR 误读还原（角色/神迹候选同池竞争）。
    # §339 候选池尾标点归一：raw 已剥尾标点（袋惊喜？→袋惊喜），
    # 登记名带尾标点（一袋惊喜？/商店镀金！）不归一则距离多算
    # 尾标点删除 1.0、首字漏读 0.5 合计 1.5 超门。归一后映射回
    # 原登记名；归一名撞车（两登记名只差尾标点）整组剔除不猜。
    pool_map = {}
    for _n in set(chars) | set(miracles):
        _k = strip_tail_punct(_n)
        if _k in pool_map and pool_map[_k] != _n:
            pool_map[_k] = None
        else:
            pool_map.setdefault(_k, _n)
    pool_map = {k: v for k, v in pool_map.items() if v is not None}
    alt, alt_reason = _unique_alt(name, set(pool_map))
    if alt is not None:
        _steps, pattern, candidate = alt
        candidate = pool_map[candidate]
        if candidate in chars:
            slot = _character_slot(offer, raw, candidate, chars, ev,
                                   pattern=pattern,
                                   aha_names=aha_names,
                                   name_route="alt")
            if slot.kind == "character":
                return slot
            return UnknownSlot(
                column=column, raw_name=raw, offer=offer, evidence=ev,
                reasons=("ocr_alt_character_unproven:" + candidate,)
                + slot.reasons)
        slot = _miracle_slot(offer, raw, candidate,
                             miracles[candidate], ev, pattern=pattern,
                             miracles=miracles)
        if slot.kind == "miracle":
            return slot
        # 误读神迹未证但类证据为真：按首遇暂停定性，不刷新。
        if ev.miracle_class is True and isinstance(
                getattr(offer, "cost", None), int):
            return MiracleFirstSeenSlot(
                column=column, raw_name=raw, offer=offer, evidence=ev,
                cost=offer.cost, candidate=candidate,
                reasons=("miracle_alt_unproven:" + candidate,)
                + slot.reasons)
        return UnknownSlot(
            column=column, raw_name=raw, offer=offer, evidence=ev,
            reasons=("ocr_alt_miracle_unproven:" + candidate,)
            + slot.reasons)
    # §197 名字路败票时，头像高匹配可提出候选；报价+边框+
    # 头像三路同指才过（名字是唯一 dissent）。头像指向未登记
    # 名/装备/神迹不走此路，仍按下面首遇/Unknown 定性。
    if ev.portrait_high() and ev.portrait_name in chars:
        slot = _character_slot(offer, raw, ev.portrait_name, chars, ev,
                               aha_names=aha_names,
                               name_route="portrait")
        if slot.kind == "character":
            return slot
        return UnknownSlot(
            column=column, raw_name=raw, offer=offer, evidence=ev,
            reasons=("portrait_candidate_unproven:"
                     + ev.portrait_name, alt_reason) + slot.reasons)
    # 无候选：神迹类证据确知为真 = 首遇神迹；其余 Unknown。
    price = getattr(offer, "cost", None)
    if ev.miracle_class is True and isinstance(price, int) \
            and not ev.portrait_high():
        return MiracleFirstSeenSlot(
            column=column, raw_name=raw, offer=offer, evidence=ev,
            cost=price, reasons=("unregistered_miracle_class",))
    reasons = ["name_unregistered", alt_reason]
    if ev.miracle_class is None:
        reasons.append("miracle_class_unknown")
    elif ev.miracle_class is True:
        reasons.append("miracle_class_true_but_price_or_portrait_conflict")
    return UnknownSlot(column=column, raw_name=raw, offer=offer,
                       evidence=ev, reasons=tuple(reasons))


def classify_columns(frame, offers, evidence_by_column, **registries):
    """五栏全分类：缺栏空=sold_out、缺栏非空/空判定抛错=
    unknown(missing_column)、同栏重复=unknown(duplicate)。"""
    by_column = {}
    duplicates = set()
    for offer in offers or ():
        col = getattr(offer, "column", None)
        if col in by_column:
            duplicates.add(col)
        else:
            by_column[col] = offer
    slots = []
    for column in range(5):
        offer = by_column.get(column)
        if offer is None:
            try:
                empty = frame.shop_slot_empty(column)
            except Exception:
                empty = False
            if empty:
                slots.append(SoldOutSlot(column=column, raw_name=None))
            else:
                slots.append(UnknownSlot(
                    column=column, raw_name=None,
                    reasons=("missing_column",)))
            continue
        if column in duplicates:
            slots.append(UnknownSlot(
                column=column, raw_name=getattr(offer, "name", None),
                offer=offer, reasons=("duplicate_column",)))
            continue
        slots.append(classify_offer(
            offer, (evidence_by_column or {}).get(column),
            **registries))
    # 栏号非法 offer 不许静默丢弃。
    for offer in offers or ():
        col = getattr(offer, "column", None)
        if col not in range(5):
            slots.append(classify_offer(
                offer, SlotEvidence(), **registries))
    return tuple(slots)


def buyable_offer(slot):
    """确知变体 → 执行层 offer（resolved name/cost）；其余 None。"""
    if slot.kind not in ("character", "equipment", "miracle"):
        return None
    offer = slot.offer
    try:
        return replace(offer, name=slot.name, cost=slot.cost,
                       conflict=None)
    except Exception:
        offer.name = slot.name
        offer.cost = slot.cost
        return offer


def refresh_block_detail(slots):
    """刷新闸纯判定：unknown/首遇/已知神迹在场禁刷新。
    全确知（角色/装备/售空）才放行。返 detail dict 或 None。"""
    unknown = [s for s in slots if s.kind == "unknown"]
    first = [s for s in slots if s.kind == "miracle_first_seen"]
    # §232 never 神迹不买也不挡刷新（挡了会不买不刷卡死）。
    miracle = [s for s in slots if s.kind == "miracle"
               and getattr(s, "policy", "buy") != "never"]
    if not (unknown or first or miracle):
        return None
    return {
        "unknown": [s.detail() for s in unknown],
        "miracle_first_seen": [s.detail() for s in first],
        "miracle": [s.name for s in miracle],
        "sold_out_columns": [s.column for s in slots
                             if s.kind == "sold_out"],
    }
