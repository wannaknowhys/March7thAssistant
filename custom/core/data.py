"""custom 数据层（R1 自 bond_farm 抽出）：JSON 加载（mtime 缓存）与任务状态解析。

数据文件（相对安装目录）：custom/data/{characters,bonds,task_state}.json
纯数据访问，不依赖 game/frame/策略；函数体与抽取前逐字一致。
"""

import json
from pathlib import Path

DATA = Path("custom/data")
STATE_PATH = DATA / "task_state.json"
_cache = {}


def _load(name):
    p = DATA / name
    mtime = p.stat().st_mtime
    hit = _cache.get(name)
    if hit is None or hit[0] != mtime:
        _cache[name] = (mtime, json.loads(p.read_text(encoding="utf-8")))
    return _cache[name][1]


def partner_names():
    """§102 奇遇伙伴名集（杨叔/佩佩/姵姵/叽米）：前后台非人物
    单位，不进商店角色集，详情名区与角色不同，永不卖/不拖。"""
    try:
        return set(_load("characters.json").get("partners") or ())
    except Exception:
        return set()


def known_unit_names():
    """§518 已登记单位全名集（characters+partners+阿哈异体字形）。
    残名（光←爻光）不在集=感知未知，决策/入库一律不认。"""
    try:
        d = _load("characters.json")
    except Exception:
        return set()
    return (set(d.get("characters") or ())
            | set(d.get("partners") or ()) | {"星神☆阿哈"})


def unit_category(name):
    """单位类别：奇遇伙伴 / 角色 / None（未登记）。"""
    try:
        d = _load("characters.json")
    except Exception:
        return None
    if name in (d.get("partners") or {}):
        return "奇遇伙伴"
    info = (d.get("characters") or {}).get(name)
    return info.get("category", "角色") if isinstance(info, dict) else None


def char_bonds():
    chars = _load("characters.json")["characters"]
    return {name: tuple(c.get("bonds", ())) for name, c in chars.items()}


def _num(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


def pending_bonds():
    """仍未完成的羁绊 -> 本局需求数。

    需求数优先取大师之路档（2026-11-21 用户定：直接按大师之路数字刷，
    一局同时清链路三档）；无大师之路项的羁绊取链路最高档。
    """
    import re

    state = _load("task_state.json")
    bonds = _load("bonds.json")["bonds"]
    out = {}
    # 链路最高档
    pending = {}
    for t in state["tasks"]:
        if t["group"] == "羁绊链路" and t["status"] == "pending":
            pending.setdefault(t["bond"], {})[t["tier"]] = t["required_count"]
    for name, tiers in pending.items():
        need = _num(tiers.get("master_standard_only")) or _num(tiers.get("high"))
        if need is not None:
            out[name] = need
    # 大师之路（预期收益）覆盖为更高需求
    for t in state["tasks"]:
        if t["group"] != "预期收益/大师之路" or t["status"] != "pending":
            continue
        m = re.match(r"通关时，激活(\d+)(.+?)羁绊$", t.get("title", ""))
        if m and m.group(2) in bonds:
            out[m.group(2)] = int(m.group(1))
    return out


# §212 开局命中分层：主命中三标题（千星邀请/长线利好/千星概念股）
# 优先；qianxing_elation 次命中欢愉邀请/幻月游戏邀请只在三张里
# 没有主命中时接受（§210 三、§211 次命中已定接受），profile 决定
# 次命中次序。顺序表是 opening.resolve 的唯一排序来源。
MAIN_HIT_TITLES = ("千星商会邀请", "长线利好", "千星商会概念股")
# §433 phantom 开局命中序（用户定）：幻月邀请>概念股>红钻贵族
# >蓝钻贵族。钻贵族效果 §438 图鉴实锤（开局钻+简易武装箱）。
# §439 扩 fodder 层（用户定「把这些都接入」）：粗星佩佩（潜在
# 3 星徽）>劳务派遣合同（随机星徽）>火药味（2 箱搏手枪）>
# 欢愉邀请（可佩戴凑数）>其他邀请（1 fodder，图鉴 16 张）>
# 深井角斗场（宝钻排星徽链后）。命中目标仍幻月游戏（need9）。
PHANTOM_OPENING_ORDER = (
    "幻月游戏邀请", "幻月游戏概念股", "红钻贵族", "蓝钻贵族",
    "粗星佩佩", "劳务派遣合同", "火药味", "欢愉邀请",
    "仙舟舰队邀请", "击破邀请", "反击邀请", "召唤邀请",
    "奇兽花园邀请", "小小巨人邀请", "开拓银轨邀请",
    "持续伤害邀请", "星间旅人邀请", "梦境交织邀请", "群攻邀请",
    "能量邀请", "连击邀请", "追击邀请", "黄金大饭店邀请",
    "星核猎手邀请", "深井角斗场")
# §462 目标追踪开局序（用户 2026-12-21 拍板）：目标邀请>
# 目标概念股>通用强（粗星佩佩/劳务派遣/火药味）>钻贵族
# （公式钻色优先，无公式红>蓝）>深井角斗场；fodder 层
# （其他羁绊邀请）不留，纯给别的星徽的开局弃掉。邀请/
# 概念股只认现行图鉴登记（env effect_text 非空），守护/
# 少女/云上/治疗无邀请概念股则靠通用强开局。
UNIVERSAL_STRONG_OPENING = ("粗星佩佩", "劳务派遣合同", "火药味")


def target_opening_order():
    from custom.core.bond_targets import target_bond
    from custom.core.emblem_demand import EMBLEM_FORMULA
    bond = target_bond()
    order = []
    env = {}
    try:
        for c in _load("investment_cards.json").get("cards", []):
            if c.get("kind") == "env" and c.get("effect_text"):
                env[c.get("title")] = c
    except Exception:
        env = {}
    for suffix in ("邀请", "概念股"):
        title = bond + suffix
        if title in env:
            order.append(title)
    order.extend(UNIVERSAL_STRONG_OPENING)
    diamond = EMBLEM_FORMULA.get(bond, (None, None))[0]
    nobles = (("红钻贵族", "蓝钻贵族") if diamond != "蓝钻"
              else ("蓝钻贵族", "红钻贵族"))
    order.extend(nobles)
    order.append("深井角斗场")
    return tuple(order)


DIAMOND_NOBLE_TITLES = ("红钻贵族", "蓝钻贵族")
SECONDARY_HITS = {"欢愉邀请": "欢愉", "幻月游戏邀请": "幻月游戏"}


def opening_hit_order():
    """开局命中标题全序（主命中 > 次命中，次序随 profile）。"""
    from custom.core.mode import elation_mode, elation_profile, phantom_mode

    if phantom_mode():  # §462 按目标生成开局序
        return target_opening_order()
    order = list(MAIN_HIT_TITLES)
    if elation_mode():
        secondary = (("幻月游戏邀请", "欢愉邀请")
                     if elation_profile() == "phantom_wish"
                     else ("欢愉邀请", "幻月游戏邀请"))
        order.extend(secondary)
    return tuple(order)


def resolve_opening_hit(titles):
    """三张环境标题 -> 命中的羁绊名或 None（纯函数）。

    按 opening_hit_order 全序取首个在场标题：主命中在场时次命中
    永不抢；只有次命中时按 profile 次序接受。"""
    invites = pending_invites()
    present = set(titles or ())
    from custom.core.mode import phantom_mode
    if phantom_mode():  # §462 按目标开局序全序
        for title in target_opening_order():
            if title in present and title in invites:
                return invites[title]
        return None
    for title in opening_hit_order():
        if title in present and title in invites:
            return invites[title]
    # 非 elation 基座（bond_farm 任务羁绊）保持旧口径：邀请后缀
    # 优先、其余按标题出现序，不被主/次命中表截断。
    from custom.core.mode import elation_base_mode
    if not elation_base_mode():
        for title in titles or ():
            if title in invites and title.endswith("邀请"):
                return invites[title]
        for title in titles or ():
            if title in invites:
                return invites[title]
    return None


def pending_invites():
    """开局匹配集：pending 羁绊的邀请（给星徽）与概念股（给成员+刷新率）环境标题。

    概念股效果（BWIKI 投资环境一览）：开局获得该羁绊角色和初始简易装备，
    该羁绊角色刷新概率提高——对凑成员直接有利，与邀请同为命中。
    elation 基座（插队）：认千星商会邀请/概念股 + 长线利好（攻略定：开局最好
    长线利好，刷新 30 次返 20 金、之后刷新 1 金，成员容错最大）。
    §212 另认次命中欢愉邀请/幻月游戏邀请（星徽让
    欢愉提前一档/幻月接近 5 档），排序见 opening_hit_order。
    """
    from custom.core.mode import elation_base_mode, elation_mode, phantom_mode

    if phantom_mode():
        from custom.core.bond_targets import target_bond
        return {t: target_bond()
                for t in target_opening_order()}
    if elation_base_mode():
        out = {"千星商会邀请": "千星商会", "千星商会概念股": "千星商会",
               "长线利好": "千星商会"}
        if elation_mode():
            out.update(SECONDARY_HITS)
        return out
    out = {}
    for name in pending_bonds():
        out[f"{name}邀请"] = name
        out[f"{name}概念股"] = name
    out.setdefault("仙舟概念股", "仙舟舰队")
    return out
