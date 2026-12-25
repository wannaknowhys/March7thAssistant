"""§219 特殊商店统一首次暂停/决策入库门。

用户定（2026-12-16）：所有特殊商店首次遇见先暂停，看完决定后
入库，以后直接按设计选择。身份不是只认页面：带选项的商店还
认选项集——已入库商店出现新选项，仍按首次遇见暂停，不静默
盲选。暂停期间把决定写进 data/special_shop_policies.json 后
恢复，本门重读登记表（文件签名失效缓存）即按新政策放行；
未入库就恢复仍再暂停（§293 删 proceed_once 原生盲选放行），
不把 F11 恢复本身误记成用户已决策。

已有领域登记表不复制：黑市商品走 black_market_goods.json，
普通商店神迹、投资卡各走既有登记/首遇暂停；本表只登记
商店级政策与领域登记表引用。登记表缺失/损坏/形状不对一律
pending 暂停（fail-closed），不回退原生盲选。
"""

import json
import re
import time
from pathlib import Path

REGISTRY_PATH = (Path(__file__).resolve().parent.parent
                 / "data" / "special_shop_policies.json")
_CACHE = {"signature": None, "registry": None}

# 带选项感知、必须核对选项集的商店；选项读不到即 unknown 暂停。
OPTION_SHOPS = frozenset({
    "silver_wolf_console", "garden", "svarog_modification",
    "armament_box", "halo", "emblem_codex", "dream_weave",
    "ranger_appointment", "bond_choice", "halo_mentor",
})
DECIDED_ACTIONS = frozenset({
    "wait", "close", "claim_all", "free_launch_buy",
    "domain_registry", "strategy_rule", "choose_preferred",
    "choose_aha_recommended_missing", "choose_gap_priority",
    "choose_one_off_override", "choose_strategy_demand",
    "choose_dream_weave_main", "choose_ranger_output",
    "choose_bond_rule", "choose_mentor_benefit",
})


def _log(action, ok=True, **detail):
    try:
        from custom.core.coin_actions import _log as coin_log
        coin_log(action, ok, **detail)
    except Exception:
        pass


# §358 OCR 别名：截图实证光环标题「终结火铳」的铳字
# 被 OCR 吞掉读作「终结火」（record_seen pending 截断名
# 实锤）；精确别名归一到登记全名，不做模糊匹配。
# §378 控制台「数据拷贝仪」OCR 读作「数据考贝仪」
# （2026-12-20 2-4 暂停截图卡面实锤），同口径归一。
OCR_ALIASES = {"终结火": "终结火铳",
               "数据考贝仪": "数据拷贝仪"}


def normalize_option(name):
    """选项身份归一：去空白；等级后缀 LV.n 不算新选项
    （破解芯片 LV.1→LV.2→LV.3 是同一设计的升级线）；
    OCR 别名归一到登记全名（§358）。"""
    text = re.sub(r"\s+", "", str(name or ""))
    text = re.sub(r"LV\.\d+$", "", text, flags=re.IGNORECASE)
    return OCR_ALIASES.get(text, text)


def load_registry(path=None):
    """读登记表（签名缓存，暂停期间改表恢复即生效）。
    缺失/损坏/形状不对返 None，调用方 fail-closed 暂停。"""
    path = Path(path) if path is not None else REGISTRY_PATH
    try:
        stat = path.stat()
        signature = (str(path), stat.st_mtime_ns, stat.st_size)
        if _CACHE["signature"] == signature:
            return _CACHE["registry"]
        registry = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(registry, dict) \
                or not isinstance(registry.get("shops"), dict):
            registry = None
    except Exception:
        signature, registry = None, None
    _CACHE.update(signature=signature, registry=registry)
    return registry


def _label_text(value):
    return getattr(value, "text", value)


# §244 控制台名字区局部重读：原生 board_effect_cards 名字
# 区全屏 OCR 标签不恰为一个时落占位「第N项」（2026-12-18
# 扑满病毒实锤），但同区局部 OCR 单行可 exact 读出。列
# 几何与原生 HACK_COLUMNS 同口径；占位才重读，重读须
# 形状合格（中文名+可选 LV.n/+）才认，读不到保留占位
# 走新选项暂停，不猜。
CONSOLE_COLUMNS = ((563, 1017), (1070, 1534))
CONSOLE_NAME_Y = (383, 426)
_PLACEHOLDER_RE = re.compile(r"^第\d+项$")
_CONSOLE_NAME_RE = re.compile(
    r"^[\u3400-\u9fff][\u3400-\u9fffA-Za-z0-9·.&+]{1,17}"
    r"(?:LV\.\d+)?$")


def console_cards(frame):
    """控制台两卡 [{name, point, effect, source}]。

    board_effect_cards 给卡位/效果；名字占位时名字区
    read_local 局部重读补名（source=local_reread），
    仍读不到保留占位名（source=placeholder）fail-closed。
    """
    cards = getattr(frame, "board_effect_cards", None) or []
    out = []
    for index, (label, effect) in enumerate(cards):
        name = str(_label_text(label)).strip()
        source = "board_effect_cards"
        if _PLACEHOLDER_RE.match(name) \
                and index < len(CONSOLE_COLUMNS):
            left, right = CONSOLE_COLUMNS[index]
            local = None
            try:
                local = frame.read_local(
                    (left, CONSOLE_NAME_Y[0],
                     right, CONSOLE_NAME_Y[1]))
            except Exception:
                local = None
            local = re.sub(r"\s+", "", str(local or ""))
            if _CONSOLE_NAME_RE.match(local):
                name, source = local, "local_reread"
            else:
                # §292 全屏 OCR 标签在名字区扩区内找确知
                # 控制台名（截图名字清晰、read_local 双失败
                # 实锤）；恰一个合格名才认，多义保留占位。
                found = set()
                try:
                    for lb in frame.texts(
                            (left, 370, right, 440)) or []:
                        t = re.sub(r"\s+", "",
                                   str(_label_text(lb)))
                        if _CONSOLE_NAME_RE.match(t) and \
                                not _PLACEHOLDER_RE.match(t):
                            found.add(t)
                except Exception:
                    found = set()
                if len(found) == 1:
                    name, source = found.pop(), "texts_area"
                else:
                    source = "placeholder"
        out.append({"name": name,
                    "point": tuple(label.point),
                    "effect": effect, "source": source})
    return out


# §248 星徽秘典四卡名字栏区（2026-12-18 3-7 首遇截图：
# 四卡 x 约 463-723/753-1013/1043-1303/1333-1593，
# 名字 y 约 320-355，「查看详情」按钮在 y~390）。
# 选项身份=星徽名；卡面不显示效果，效果靠详情页核实
# 入 data/emblem_codex_options.json，不靠名字猜。
EMBLEM_CODEX_NAME_AREAS = (
    (463, 315, 723, 360), (753, 315, 1013, 360),
    (1043, 315, 1303, 360), (1333, 315, 1593, 360),
)


def emblem_codex_cards(frame):
    """星徽秘典四卡 [{name, point}]；任一读不到/多义返 None。"""
    cards = []
    for area in EMBLEM_CODEX_NAME_AREAS:
        found = {}
        for lb in frame.texts(area) or []:
            name = re.sub(r"\s+", "", str(_label_text(lb)))
            if name.endswith("星徽") and len(name) >= 4:
                found[name] = tuple(getattr(lb, "point", ()) or ())
        if len(found) != 1:
            return None
        name, point = next(iter(found.items()))
        if len(point) != 2:
            return None
        cards.append({"name": name, "point": point})
    if len({c["name"] for c in cards}) != len(cards):
        return None
    return cards


_CHAR_NAMES = None


def _character_names():
    global _CHAR_NAMES
    if _CHAR_NAMES is None:
        try:
            data = json.loads((Path(__file__).resolve().parent.parent
                               / "data" / "characters.json")
                              .read_text(encoding="utf-8"))
            _CHAR_NAMES = set((data.get("characters") or {}).keys())
        except Exception:
            _CHAR_NAMES = set()
    return _CHAR_NAMES


def dream_weave_cards(frame):
    """§410 梦境交织候选卡 [{name, point}]：弹层区 OCR 标签
    exact 命中 characters.json 角色名才认（标题/副标题/详情
    不是角色名自动排除）；同名多标签取最左，<2 张返 None
    （unknown 暂停，不猜）。point 为名字标签点，点选打
    肖像区（名字上方约 90px，2026-12-20 1-4 截图几何）。"""
    names = _character_names()
    if not names:
        return None
    found = {}
    for lb in frame.texts((400, 120, 1700, 460)) or []:
        name = re.sub(r"\s+", "", str(_label_text(lb)))
        point = tuple(getattr(lb, "point", ()) or ())
        if name in names and len(point) == 2:
            if name not in found or point[0] < found[name][0]:
                found[name] = point
    cards = [{"name": n, "point": pt}
             for n, pt in sorted(found.items(),
                                 key=lambda kv: kv[1][0])]
    return cards if len(cards) >= 2 else None


def ranger_cards(frame):
    """§424 巡海游侠任命候选卡 [{name, point}]：弹层区 OCR
    标签 exact 命中 characters.json（2-4 首遇截图四卡名字
    y~345）；同名取最左，<1 张返 None unknown 暂停。"""
    names = _character_names()
    if not names:
        return None
    # §424 live 教训：全屏 OCR 把花火读成火花（同为角色名
    # exact 命中却错人，输出主角 rank 被冒领选错）。先按
    # 四卡列区名字栏局部重读，恰一名才认；列区无果才退
    # 全屏标签。列几何自 2-4 首遇截图。
    cards = []
    for left, right in ((580, 800), (815, 1035),
                        (1050, 1270), (1285, 1505)):
        local = None
        try:
            local = frame.read_local((left, 320, right, 370))
        except Exception:
            local = None
        local = re.sub(r"\s+", "", str(local or ""))
        if local in names:
            cards.append({"name": local,
                          "point": ((left + right) // 2, 345)})
    if cards:
        return cards
    found = {}
    for lb in frame.texts((400, 150, 1700, 460)) or []:
        name = re.sub(r"\s+", "", str(_label_text(lb)))
        point = tuple(getattr(lb, "point", ()) or ())
        if name in names and len(point) == 2:
            if name not in found or point[0] < found[name][0]:
                found[name] = point
    cards = [{"name": n, "point": pt}
             for n, pt in sorted(found.items(),
                                 key=lambda kv: kv[1][0])]
    return cards if cards else None


_BOND_NAMES = None


def _bond_names():
    global _BOND_NAMES
    if _BOND_NAMES is None:
        try:
            data = json.loads((Path(__file__).resolve().parent.parent
                               / "data" / "bonds.json")
                              .read_text(encoding="utf-8"))
            _BOND_NAMES = set((data.get("bonds") or {}).keys())
        except Exception:
            _BOND_NAMES = set()
    return _BOND_NAMES


def bond_choice_cards(frame):
    """§486 双龙吟羁绊选择候选卡 [{name, point}]：卡名区
    OCR 标签 exact 命中 bonds.json 羁绊名才认（2026-12-23
    2-7 首遇四卡名字 y~345、详情钮 y~405）；名字数须与
    详情钮数相等且 >=2 才认——部分 OCR 漏卡（尤其漏掉
    追踪羁绊）会让规则在子集上误选，宁可 unknown 暂停。
    新羁绊名不在 bonds.json 同样名字数<详情数暂停登记，
    不猜。point 为名字标签点，点选打图标区（名字上方
    约 90px，首遇截图几何）。"""
    names = _bond_names()
    if not names:
        return None
    found = {}
    for lb in frame.texts((400, 300, 1700, 385)) or []:
        name = re.sub(r"\s+", "", str(_label_text(lb)))
        point = tuple(getattr(lb, "point", ()) or ())
        if name in names and len(point) == 2:
            if name not in found or point[0] < found[name][0]:
                found[name] = point
    details = 0
    for lb in frame.texts((400, 385, 1700, 435)) or []:
        if re.sub(r"\s+", "", str(_label_text(lb))) == "详情":
            details += 1
    cards = [{"name": n, "point": pt}
             for n, pt in sorted(found.items(),
                                 key=lambda kv: kv[1][0])]
    if len(cards) < 2 or len(cards) != details:
        return None
    return cards


def mentor_cards(frame):
    """§495 从师选师父候选卡 [{name, point}] + 截断名列表：
    横排卡名字栏（2026-12-24 2-7 首遇截图名字 y~350、
    卡 x 起 410 步长约 280）OCR 标签 exact 命中
    characters.json 角色名才认；标签是某角色名前缀但
    非 exact（右缘截断卡如「忘归」）记 truncated，
    执行层须滚动核全集后才选，不子集选。"""
    names = _character_names()
    if not names:
        return None, []
    found = {}
    truncated = []
    for lb in frame.texts((380, 300, 1760, 395)) or []:
        name = re.sub(r"\s+", "", str(_label_text(lb)))
        point = tuple(getattr(lb, "point", ()) or ())
        if len(point) != 2 or not name:
            continue
        if name in names:
            if name not in found or point[0] < found[name][0]:
                found[name] = point
        elif len(name) >= 2 and any(
                n.startswith(name) for n in names):
            truncated.append(name)
    cards = [{"name": n, "point": pt}
             for n, pt in sorted(found.items(),
                                 key=lambda kv: kv[1][0])]
    return (cards or None), truncated


def _char_bonds_map():
    """characters.json 非独立羁绊表 {角色: (羁绊...)}；
    独立羁绊在 independent 字段，不入本表。"""
    try:
        data = json.loads((Path(__file__).resolve().parent.parent
                           / "data" / "characters.json")
                          .read_text(encoding="utf-8"))
        return {n: tuple(v.get("bonds") or ())
                for n, v in (data.get("characters")
                             or {}).items()}
    except Exception:
        return {}


def _bond_thresholds():
    """bonds.json 羁绊档位表 {羁绊: [档位...]}；千星商会
    thresholds=null（按 3 星成员数计级）返 None 标记。"""
    try:
        data = json.loads((Path(__file__).resolve().parent.parent
                           / "data" / "bonds.json")
                          .read_text(encoding="utf-8"))
        return {n: v.get("thresholds")
                for n, v in (data.get("bonds") or {}).items()}
    except Exception:
        return {}


def pick_mentor(candidates, disciple, counts, char_bonds_map,
                thresholds_map):
    """§495 选师父收益排序（纯函数）：非独立羁绊=阵营/
    流派羁绊（characters.json bonds 字段，独立羁绊在
    independent 字段不计——BWIKI 从师页+攻略六独立羁绊
    清单核实，2026-12-24）；徒弟受益于师父非独立羁绊
    效果，边际收益只算徒弟尚未是成员的羁绊（已是成员
    本来就受益，重复叠加与否未知不计）。排序：
    1. 已激活新羁绊档位序和（count 达到的档位数）；
    2. 已激活新羁绊个数；
    3. 未激活新羁绊接近激活度 sum(count/下一档)；
    4. 打平候选序第一，log tie（确定性不用随机）。
    disciple 未知时不排除（全羁绊计），log 明说。
    counts 缺项按 0（调用方先 fail-closed 保证来源）。"""
    disciple_bonds = set(char_bonds_map.get(disciple) or ()) \
        if disciple else set()
    ranked = []
    for index, name in enumerate(candidates):
        detail = []
        tier_sum = active_n = 0
        potential = 0.0
        for bond in char_bonds_map.get(name) or ():
            if bond in disciple_bonds:
                detail.append({"bond": bond, "shared": True})
                continue
            count = counts.get(bond, 0)
            tiers = thresholds_map.get(bond)
            if tiers:
                tier = sum(1 for t in tiers if count >= t)
                nxt = next((t for t in tiers if count < t), None)
            else:
                tier = count
                nxt = count + 1
            if tier > 0:
                tier_sum += tier
                active_n += 1
            elif nxt:
                potential += count / nxt
            detail.append({"bond": bond, "count": count,
                           "tier": tier})
        ranked.append({
            "name": name, "index": index, "tier_sum": tier_sum,
            "active_n": active_n,
            "potential": round(potential, 3), "detail": detail})
    ranked.sort(key=lambda c: (-c["tier_sum"], -c["active_n"],
                               -c["potential"], c["index"]))
    tie = len(ranked) > 1 and (
        ranked[0]["tier_sum"], ranked[0]["active_n"],
        ranked[0]["potential"]) == (
        ranked[1]["tier_sum"], ranked[1]["active_n"],
        ranked[1]["potential"])
    return ranked[0]["name"], ranked, tie


def extract_options(shop, frame):
    """从帧提取选项名列表；感知不到返 None（unknown，不猜）。

    银狼控制台/奇兽花园：board_effect_cards [(label, effect)]；
    主角光环：halo_title(0/1) 两卡标题；
    史瓦罗改造：svarog_offers [(label, price)]；开拓商店：
    rail_status 的 launch_name。其余商店无选项集，返 []。
    """
    if frame is None:
        return None if shop in OPTION_SHOPS else []
    try:
        if shop == "silver_wolf_console":
            cards = console_cards(frame)
            if not cards:
                return None
            return [c["name"] for c in cards]
        if shop == "garden":
            cards = getattr(frame, "board_effect_cards", None)
            if not cards:
                return None
            return [str(_label_text(label)) for label, _effect in cards]
        if shop == "halo":
            titles = [frame.halo_title(i) for i in (0, 1)]
            if not all(titles):
                return None
            return [str(t) for t in titles]
        if shop == "svarog_modification":
            offers = getattr(frame, "svarog_offers", None)
            if not offers:
                return None
            return [str(_label_text(label)) for label, _price in offers]
        if shop == "emblem_codex":
            cards = emblem_codex_cards(frame)
            return [c["name"] for c in cards] if cards else None
        if shop == "dream_weave":
            cards = dream_weave_cards(frame)
            return [c["name"] for c in cards] if cards else None
        if shop == "ranger_appointment":
            cards = ranger_cards(frame)
            return [c["name"] for c in cards] if cards else None
        if shop == "bond_choice":
            cards = bond_choice_cards(frame)
            return [c["name"] for c in cards] if cards else None
        if shop == "halo_mentor":
            cards, _trunc = mentor_cards(frame)
            return [c["name"] for c in cards] if cards else None
        if shop == "rail_shop":
            from custom.core import game_state as gs
            rail = gs.rail_status(frame)
            if rail and rail.get("launch_name"):
                return [str(rail["launch_name"])]
            return None
    except Exception:
        return None if shop in OPTION_SHOPS else []
    return []


def decide(registry, shop, options, context=None):
    """纯判定：返 {status, action, reason, unknown_options}。

    decided 且选项全已知（或该商店无选项集）才放行；
    pending/未登记/登记表坏/新选项/选项读不到/首选不在场
    一律 pause。"""
    entry = None
    if isinstance(registry, dict):
        entry = (registry.get("shops") or {}).get(shop)
    if not isinstance(entry, dict):
        return {"status": "pending", "action": "pause_first_seen",
                "reason": "special_shop_unregistered",
                "unknown_options": list(options or [])}
    if entry.get("status") != "decided" \
            or entry.get("action") not in DECIDED_ACTIONS:
        # §314 never_options 硬否决（用户明说拉黑不选，
        # 如光环意志传承/薪火相传）：黑名单件永不被
        # override/偏序选中；对面恰一件且已知非黑时
        # 自动选对面（否决不是偏序外推），双黑暂停等
        # 刷新，对面未知仍首遇暂停入库不盲选。
        never = {normalize_option(o)
                 for o in entry.get("never_options") or []}
        if shop in OPTION_SHOPS and never and options:
            present = {normalize_option(o) for o in options}
            if present & never:
                rest = [o for o in options
                        if normalize_option(o) not in never]
                if not rest:
                    return {"status": "pending",
                            "action": "pause_first_seen",
                            "reason": "special_shop_all_never",
                            "unknown_options": []}
                known = {normalize_option(o) for o in
                         entry.get("known_options") or []}
                if len(rest) == 1 and \
                        normalize_option(rest[0]) in known:
                    winner = normalize_option(rest[0])
                    return {"status": "decided",
                            "action": "choose_preferred_pair",
                            "reason": "never_veto_other",
                            "unknown_options": [],
                            "override": {
                                "option": winner,
                                "options": [normalize_option(o)
                                            for o in options],
                                "id": None}}
                return {"status": "pending",
                        "action": "pause_first_seen",
                        "reason":
                            "special_shop_never_veto_pending",
                        "unknown_options": rest}
        # §373 一次性免费刷新令：用户本次明说刷新（如光环
        # 闪耀蓝星/守阵者首遇，用户令免费刷新两张），只在
        # 选项集精确相等时放行 refresh_one_off，执行刷新
        # 后消费删除；刷新出的新集回本门重判（偏序/高偏好
        # 自动选、首遇/未定仍暂停），不盲选。刷新令优先于
        # override/偏序/高偏好——同集既有高偏好件又有刷新
        # 令时按用户本次明说刷新，不自动选高偏好件。
        refresh = entry.get("one_off_refresh")
        if shop in OPTION_SHOPS and isinstance(refresh, dict) \
                and refresh.get("options"):
            if not options:
                return {"status": "pending",
                        "action": "pause_first_seen",
                        "reason": "special_shop_options_unknown",
                        "unknown_options": []}
            expected = {normalize_option(o) for o in
                        refresh.get("options") or []}
            present = {normalize_option(o) for o in options}
            if expected and present == expected:
                return {"status": "decided",
                        "action": "refresh_one_off",
                        "reason": "one_off_refresh",
                        "unknown_options": [],
                        "override": dict(refresh)}
        # §229 临时不记录：pending 商店也可带一次性
        # override，只在选项集与 override 预期集精确相等
        # 且目标在场时放行本次；消费后回 pending 原样，
        # 未来同选项集仍首遇暂停，不登记 preferred/known。
        override = entry.get("one_off_override")
        if shop in OPTION_SHOPS and isinstance(override, dict) \
                and override.get("option"):
            if not options:
                return {"status": "pending",
                        "action": "pause_first_seen",
                        "reason": "special_shop_options_unknown",
                        "unknown_options": []}
            expected = {normalize_option(o) for o in
                        override.get("options") or []}
            present = {normalize_option(o) for o in options}
            if expected and present == expected and \
                    normalize_option(override["option"]) in present:
                return {"status": "decided",
                        "action": "choose_one_off_override",
                        "reason": "one_off_override_temporary",
                        "unknown_options": [],
                        "override": dict(override)}
        # §236 偏序对：用户逐对定优劣（如刷新视界>
        # 仰卧起坐），只在选项集与该对精确相等时自动选
        # 胜者；异集仍首遇暂停，不外推全序/preferred。
        pairs = entry.get("preferred_pairs") or []
        if shop in OPTION_SHOPS and pairs:
            if not options:
                return {"status": "pending",
                        "action": "pause_first_seen",
                        "reason": "special_shop_options_unknown",
                        "unknown_options": []}
            present = {normalize_option(o) for o in options}
            for pair in pairs:
                if not (isinstance(pair, (list, tuple))
                        and len(pair) == 2):
                    continue
                winner, loser = (normalize_option(pair[0]),
                                 normalize_option(pair[1]))
                if present == {winner, loser}:
                    return {"status": "decided",
                            "action": "choose_preferred_pair",
                            "reason": "preferred_pair",
                            "unknown_options": [],
                            "override": {"option": winner,
                                         "options": [winner, loser],
                                         "id": None}}
        # §467 条件评级（命定主角：羁绊计数翻倍、难度+8）：
        # 用户定做羁绊任务给高分、不然低分。context.bond_task
        # True=高分自动选它，False=低分自动选已知非黑对面，
        # None=上下文未知不猜、落回 pending 暂停；对面未知
        # 仍首遇暂停入库，不盲选。
        cond = {normalize_option(o) for o in
                entry.get("conditional_high_bond_task") or []}
        if shop in OPTION_SHOPS and cond and options:
            present = {normalize_option(o) for o in options}
            winners = present & cond
            rest = present - cond
            known = {normalize_option(o)
                     for o in entry.get("known_options") or []}
            bond_task = (context or {}).get("bond_task")
            if len(winners) == 1 and len(rest) == 1 \
                    and rest <= known and not (rest & never) \
                    and bond_task is not None:
                winner = (next(iter(winners)) if bond_task
                          else next(iter(rest)))
                return {"status": "decided",
                        "action": "choose_preferred_pair",
                        "reason": ("conditional_high_bond_task"
                                   if bond_task else
                                   "conditional_low_no_bond_task"),
                        "unknown_options": [],
                        "override": {
                            "option": winner,
                            "options": [normalize_option(o)
                                        for o in options],
                            "id": None}}
        # §373 高偏好（用户评级 high，如闪耀蓝星「闪耀
        # 可以给高分」）：高偏好件在场、对面恰一件且已知
        # 非黑时自动选高偏好件；对面未知仍首遇暂停入库
        # 不盲选，双高偏好/对面黑名单不自动（黑名单已在
        # 上面 never 否决先行处理）。不外推对面之间的序。
        high = {normalize_option(o)
                for o in entry.get("preferred_high") or []}
        if shop in OPTION_SHOPS and high and options:
            present = {normalize_option(o) for o in options}
            winners = present & high
            rest = present - high
            known = {normalize_option(o)
                     for o in entry.get("known_options") or []}
            if len(winners) == 1 and len(rest) == 1 \
                    and rest <= known and not (rest & never):
                winner = next(iter(winners))
                return {"status": "decided",
                        "action": "choose_preferred_pair",
                        "reason": "preferred_high",
                        "unknown_options": [],
                        "override": {
                            "option": winner,
                            "options": [normalize_option(o)
                                        for o in options],
                            "id": None}}
        # §483 unknown_options 只填未入库件：此前 pending
        # 分支把全部 options 原样填入，已知卡（如重甲护卫）
        # 也被报成 unknown，巡查误读为首遇/同步滞后。
        _known483 = {normalize_option(o) for o in
                     entry.get("known_options") or []}
        return {"status": "pending", "action": "pause_first_seen",
                "reason": "special_shop_policy_pending",
                "unknown_options": [
                    o for o in (options or [])
                    if normalize_option(o) not in _known483]}
    if shop in OPTION_SHOPS:
        if not options:
            return {"status": "pending", "action": "pause_first_seen",
                    "reason": "special_shop_options_unknown",
                    "unknown_options": []}
        # §410 梦境交织 decided 规则覆盖任意候选角色集
        # （用户定主力优先共舞）：候选>=2 即按规则选，
        # 不因新角色名首遇暂停；<2 是感知欠账暂停。
        if shop == "dream_weave" and \
                entry.get("action") == "choose_dream_weave_main":
            if len(options) >= 2:
                return {"status": "decided",
                        "action": "choose_dream_weave_main",
                        "reason": "dream_weave_main_first",
                        "unknown_options": []}
            return {"status": "pending",
                    "action": "pause_first_seen",
                    "reason": "special_shop_options_unknown",
                    "unknown_options": list(options)}
        # §424 巡海游侠 decided 规则覆盖任意候选集（用户定
        # 输出/主角/随便选）：候选>=1 按规则选，不因新角色
        # 首遇暂停；读不到候选感知暂停。
        if shop == "ranger_appointment" and \
                entry.get("action") == "choose_ranger_output":
            if len(options) >= 1:
                return {"status": "decided",
                        "action": "choose_ranger_output",
                        "reason": "ranger_output_first",
                        "unknown_options": []}
            return {"status": "pending",
                    "action": "pause_first_seen",
                    "reason": "special_shop_options_unknown",
                    "unknown_options": list(options)}
        # §486 双龙吟羁绊选择 decided 规则覆盖任意羁绊
        # 选项集（用户定追踪>已有最多>缺口最多、打平随便）：
        # 候选>=2 即按规则选，不因新组合首遇暂停；<2 或
        # 名字数与详情钮数不等是感知欠账暂停（提取层已挡）。
        if shop == "bond_choice" and \
                entry.get("action") == "choose_bond_rule":
            if len(options) >= 2:
                return {"status": "decided",
                        "action": "choose_bond_rule",
                        "reason": "bond_tracked_existing_gap",
                        "unknown_options": []}
            return {"status": "pending",
                    "action": "pause_first_seen",
                    "reason": "special_shop_options_unknown",
                    "unknown_options": list(options)}
        # §495 从师选师父 decided 规则覆盖任意候选集
        # （用户 2026-12-24：不知道咋选、自动不暂停，
        # 或查非独立羁绊按收益大选）：候选>=1 按收益
        # 规则选；读不到候选感知暂停。候选全集由执行层
        # 滚动核实（横排截断卡不子集选）。
        if shop == "halo_mentor" and \
                entry.get("action") == "choose_mentor_benefit":
            if len(options) >= 1:
                return {"status": "decided",
                        "action": "choose_mentor_benefit",
                        "reason": "mentor_benefit_max",
                        "unknown_options": []}
            return {"status": "pending",
                    "action": "pause_first_seen",
                    "reason": "special_shop_options_unknown",
                    "unknown_options": list(options)}
        known = {normalize_option(o)
                 for o in entry.get("known_options") or []}
        unknown = [o for o in options
                   if normalize_option(o) not in known]
        if unknown:
            return {"status": "pending", "action": "pause_first_seen",
                    "reason": "special_shop_new_option",
                    "unknown_options": unknown}
        # §227 一次性 override：用户本次显式选非 preferred
        # 选项、不改优先序。§256 收紧：登记了预期选项集时
        # 须与当前选项集精确相等才生效，不因目标在别的组合
        # 出现就误选；无预期集的旧登记保留目标在场口径。
        # 执行成功后 consume 删除，preferred 原样保留。
        override = entry.get("one_off_override")
        if isinstance(override, dict) and override.get("option"):
            present = {normalize_option(o) for o in options}
            expected = {normalize_option(o) for o in
                        override.get("options") or []}
            if normalize_option(override["option"]) in present \
                    and (not expected or present == expected):
                return {"status": "decided",
                        "action": "choose_one_off_override",
                        "reason": "one_off_override",
                        "unknown_options": [],
                        "override": dict(override)}
        # §243 未定对：新选项已入库 known、但与 preferred
        # 的优劣用户未拍板（如破解芯片 vs 扑满病毒）。
        # 精确同集仍暂停，不让既有 preferred 自动胜出
        # 冒充已记偏序；用户拍板后删 undecided_pairs
        # （选 preferred 删对即自动，选新件走 override
        # 或改 preferred）。override 在上已先放行。
        # §292 decided 商店偏序对：用户逐对定优劣（如病毒
        # 防火墙>破解芯片，强一些非特别好），精确同集自动
        # 选胜者，不外推全序；override 在上先行。
        present = {normalize_option(o) for o in options}
        for pair in entry.get("preferred_pairs") or []:
            if isinstance(pair, (list, tuple)) \
                    and len(pair) == 2:
                winner, loser = (normalize_option(pair[0]),
                                 normalize_option(pair[1]))
                if present == {winner, loser}:
                    return {"status": "decided",
                            "action": "choose_preferred_pair",
                            "reason": "preferred_pair",
                            "unknown_options": [],
                            "override": {"option": winner,
                                         "options": [winner, loser],
                                         "id": None}}
        for pair in entry.get("undecided_pairs") or []:
            if isinstance(pair, (list, tuple)) \
                    and len(pair) == 2 and present == {
                        normalize_option(pair[0]),
                        normalize_option(pair[1])}:
                return {"status": "pending",
                        "action": "pause_first_seen",
                        "reason": "special_shop_undecided_pair",
                        "unknown_options": []}
        preferred = [normalize_option(o)
                     for o in entry.get("preferred") or []]
        if entry.get("action") == "choose_preferred" and preferred:
            present = {normalize_option(o) for o in options}
            if not any(p in present for p in preferred):
                return {"status": "pending",
                        "action": "pause_first_seen",
                        "reason": "special_shop_preferred_absent",
                        "unknown_options": list(options)}
    return {"status": "decided", "action": entry["action"],
            "reason": "special_shop_registered",
            "unknown_options": []}


def _correct_shop_kind(frame, shop, log):
    """§456 转场帧标题误分类纠正：路由按瞬帧 title_kind
    锁定 shop 后，门内新鲜帧标题确知为另一 OPTION_SHOPS
    时以新鲜帧为准纠正（2026-12-21 20:41 1-6 控制台
    「病毒防火墙LV.1 vs 炫酷墨镜LV.1」被路由 halo，
    halo 提取恒空重试三轮暂停；暂停帧 freerun 标题
    OCR exact 读出我来当（？）策划/请选择一个骇入效果
    分类 silver_wolf_console、page HACK）。标题读不到/
    冲突/非选项商店不纠正，不猜。"""
    try:
        from custom.core.title_classify import classify_title
        kind = classify_title(frame).get("title_kind")
    except Exception:
        kind = None
    if kind in OPTION_SHOPS and kind != shop:
        log("special_shop_kind_corrected", True,
            from_shop=shop, to_shop=kind,
            stage=getattr(frame, "stage", None))
        return kind
    return shop


def _decide_context(shop):
    """§467 decide 上下文：羁绊任务是否在做（bond_targets
    注册表 enabled+current）。读不到返 bond_task=None 不猜，
    条件评级件落回暂停。"""
    if shop != "halo":
        return None
    try:
        from custom.core.bond_targets import current_target
        return {"bond_task": current_target() is not None}
    except Exception:
        return {"bond_task": None}

def gate_special_shop(game, frame, shop, *, options=None,
                      registry_path=None, pause_fn=None, log_fn=None):
    """特殊商店入口门：已决策放行；首次/新选项暂停留现场。

    暂停恢复后重读登记表：已入库按新政策放行并记
    registered_after_pause；仍未入库再暂停，永不
    proceed_once 放行原生盲选（§293）。
    """
    log = log_fn or _log
    if options is None:
        shop = _correct_shop_kind(frame, shop, log)
        options = extract_options(shop, frame)
    # §360 选项未证（空/占位）先新鲜帧退避重提取再判：
    # 19:03 控制台转场瞬帧双占位「第1项/第2项」直接
    # 暂停，暂停截图同画面 OCR 却 exact 读出两名——是
    # 感知瞬帧欠账不是新选项。0.6/1.2/2.4 秒重提取，
    # 仍未证才走原暂停登记，不在决策层加例外。
    if shop in OPTION_SHOPS and (not options or any(
            _PLACEHOLDER_RE.match(str(o)) for o in options)):
        for attempt, delay in enumerate((0.6, 1.2, 2.4), 1):
            time.sleep(delay)
            fresh = _fresh_frame(game, frame)
            if fresh is frame:
                break
            frame = fresh
            shop = _correct_shop_kind(frame, shop, log)
            options2 = extract_options(shop, frame)
            log("special_shop_options_retry",
                bool(options2) and not any(
                    _PLACEHOLDER_RE.match(str(o))
                    for o in options2),
                shop=shop, attempt=attempt,
                options=list(options2 or []))
            if options2:
                options = options2
            if options and not any(
                    _PLACEHOLDER_RE.match(str(o))
                    for o in options):
                break
    stage = getattr(frame, "stage", None)
    if shop == "halo" and options:
        # §229 光环选项库只记录出现/新选项，不决策；
        # 偏序未定，门仍 pending 暂停。
        try:
            from custom.core.halo_library import record_seen
            # §358 记录前归一，别名读数不另建 pending 截断名。
            unknown_halo = record_seen(
                [normalize_option(o) for o in options], stage)
            log("halo_library_record", unknown_halo is not None,
                stage=stage, options=list(options),
                unknown=unknown_halo)
        except Exception:
            pass
    verdict = decide(load_registry(registry_path), shop,
                     options, _decide_context(shop))
    # §222 verdict 的 action 键与 _log(action,...) 撞名，
    # 改名 gate_action 入 log（live TypeError 实锤）。
    log("special_shop_gate", verdict["status"] == "decided",
        shop=shop, stage=stage, options=list(options or []),
        status=verdict["status"], gate_action=verdict["action"],
        reason=verdict["reason"],
        unknown_options=verdict["unknown_options"])
    if verdict["status"] == "decided":
        verdict["frame"] = frame
        verdict["shop"] = shop
        return verdict
    # §359 低监督模式:首遇/新选项不暂停,选偏序极大元(登记
    # preferred 在场者)无则第一项,记候选登记;走 one_off
    # 自定义选卡语义,不落原生盲选。主线仍暂停登记。
    try:
        from custom.core import low_supervision as _fm359
        if _fm359.enabled() and options:
            _fm359.record_candidate(
                "special_shop_first_seen",
                {"shop": shop, "options": list(options),
                 "unknown": verdict["unknown_options"]})
            _entry = ((load_registry(registry_path) or {})
                      .get("shops") or {}).get(shop) or {}
            _pref = [normalize_option(o) for o in
                     _entry.get("preferred") or []]
            _pick = next((o for o in options
                          if normalize_option(o) in _pref),
                         options[0])
            log("special_shop_gate", True, shop=shop, stage=stage,
                options=list(options), status="decided",
                gate_action="choose_one_off_override",
                reason="low_supervision_default", unknown_options=[])
            return {"status": "decided", "shop": shop,
                    "action": "choose_one_off_override",
                    "reason": "low_supervision_default",
                    "unknown_options": [],
                    "override": {"option": _pick,
                                 "options": list(options),
                                 "id": None}}
    except Exception as _fe359:
        if getattr(_fe359, "_m7a_paused", False):
            raise
    if pause_fn is None:
        from custom.core.pause import inspect_pause
        pause_fn = inspect_pause
    while True:
        pause_fn("special_shop_first_seen", game=game, shop=shop,
                 stage=stage, options=list(options or []),
                 unknown_options=verdict["unknown_options"],
                 gate_reason=verdict["reason"])
        # §292/§293 暂停后新鲜帧重提取选项再判；仍未
        # decided（未入库/新选项/占位/未知）就再暂停，
        # 永不 proceed_once 放行原生盲选（§292 实锤：
        # 用户选病毒防火墙、原生选了破解芯片）。
        fresh = frame
        try:
            if hasattr(game, "_capture"):
                fresh = game._capture() or frame
            elif hasattr(game, "_observe"):
                fresh = game._observe() or frame
        except Exception:
            fresh = frame
        shop = _correct_shop_kind(fresh, shop, log)
        frame = fresh
        options2 = extract_options(shop, fresh)
        if options2:
            options = options2
        verdict = decide(load_registry(registry_path), shop,
                         options, _decide_context(shop))
        if verdict["status"] == "decided":
            break
    log("special_shop_gate", True, shop=shop, stage=stage,
        options=list(options or []),
        reason="registered_after_pause",
        gate_action=verdict["action"],
        status="decided", unknown_options=[])
    verdict["frame"] = frame
    verdict["shop"] = shop
    return verdict

def consume_one_off_override(shop, override_id, registry_path=None,
                             key="one_off_override"):
    """消费一次性 override：id 匹配才删，原子写回登记表。

    返 True=已删除；id 不匹配/表坏返 False 不乱改。
    删除后清缓存，下次 decide 回到 preferred 优先序。"""
    path = Path(registry_path) if registry_path is not None \
        else REGISTRY_PATH
    try:
        registry = json.loads(path.read_text(encoding="utf-8"))
        entry = (registry.get("shops") or {}).get(shop)
        override = entry.get(key) \
            if isinstance(entry, dict) else None
        if not isinstance(override, dict) \
                or override.get("id") != override_id:
            return False
        del entry[key]
        tmp = path.with_suffix(path.suffix + ".tmp227")
        tmp.write_text(json.dumps(registry, ensure_ascii=False,
                                  sort_keys=True) + "\n",
                       encoding="utf-8")
        tmp.replace(path)
    except Exception:
        return False
    _CACHE.update(signature=None, registry=None)
    return True


class _CardLabel:
    """console_cards 补名卡的 label 形状（text+point），
    供自定义选卡点选。"""
    __slots__ = ("text", "point")

    def __init__(self, text, point):
        self.text = text
        self.point = point


def _fresh_frame(game, frame):
    for name in ("_observe", "_capture"):
        fn = getattr(game, name, None)
        if fn is not None:
            out = fn()
            if out is not None:
                return out
    return frame


def _click_custom(point, label):
    from custom.core.coin_actions import click_point
    receipt = click_point(tuple(point), settle=1.0, label=label)
    return bool(receipt.get("ok"))


def _choose_card_custom(game, frame, *, shop, stage, option_fn,
                        confirm_fn, advanced_fn, message,
                        can_confirm=None):
    """§293 自定义选卡：删原生 _choose_single 黑箱。

    点卡前 option_fn 新鲜感知目标 exact；点卡后 confirm_fn
    必须感知到确认标签才点（无固定点盲点）；点确认后
    advanced_fn 新鲜感知转场。任一步不成立 inspect_pause
    留现场，恢复后重感知同一目标，永不换目标/盲选。
    """
    from custom.core.pause import inspect_pause
    while True:
        label = option_fn(frame, 0)
        if label is not None:
            break
        inspect_pause("special_shop_target_unperceived",
                      game=game, shop=shop, stage=stage,
                      message=message)
        frame = _fresh_frame(game, frame)
    if not _click_custom(tuple(label.point),
                         shop + "_choose_card"):
        inspect_pause("special_shop_card_click_fail",
                      game=game, shop=shop, stage=stage,
                      message=message)
        frame = _fresh_frame(game, frame)
        return _choose_card_custom(
            game, frame, shop=shop, stage=stage,
            option_fn=option_fn, confirm_fn=confirm_fn,
            advanced_fn=advanced_fn, message=message,
            can_confirm=can_confirm)
    frame = _fresh_frame(game, frame)
    while not advanced_fn(frame):
        confirm = confirm_fn(frame)
        if confirm is not None and (can_confirm is None
                                    or can_confirm(frame, 0)):
            break
        inspect_pause("special_shop_confirm_unperceived",
                      game=game, shop=shop, stage=stage,
                      message=message)
        frame = _fresh_frame(game, frame)
    else:
        return frame
    if not _click_custom(tuple(confirm), shop + "_confirm"):
        inspect_pause("special_shop_confirm_click_fail",
                      game=game, shop=shop, stage=stage,
                      message=message)
    frame = _fresh_frame(game, frame)
    while not advanced_fn(frame):
        inspect_pause("special_shop_no_advance",
                      game=game, shop=shop, stage=stage,
                      message=message)
        frame = _fresh_frame(game, frame)
    return frame


def dream_weave_rank(name, *, members=(), wearers=(), elation=(),
                     core="", sustain=(), healers=(), final=False):
    """§410 主力口径 = 部署 rank（镜像 bond_farm.deploy_rank
    §399）：目标成员 0 > 星徽佩戴者 1 > 欢愉 2 > 核心/风堇 3
    > 生存 4 > 核心（终局）5 > 其余 6。"""
    if name in members:
        return 0
    if name in wearers:
        return 1
    if name in elation:
        return 2
    if name == core:
        return 5 if final else 3
    if name == "风堇":
        return 3
    if name in sustain or name in healers:
        return 4
    return 6


def _dream_weave_context(game, board):
    """主力判定上下文：board（策略路直传/接管 last_board）
    + 目标羁绊成员 + 佩戴记账。读不到的项留空集，
    rank 退化为成员/欢愉/核心静态口径并 log 明说。"""
    members, wearers, elation = set(), set(), set()
    core = getattr(board, "core", "") or ""
    sustain = set(getattr(board, "sustain", ()) or ())
    healers = set(getattr(board, "healers", ()) or ())
    final = bool(board is not None
                 and getattr(board, "stage", None) is not None
                 and board.stage == getattr(board, "final_node",
                                            None))
    try:
        bonds = json.loads((Path(__file__).resolve().parent.parent
                            / "data" / "bonds.json")
                           .read_text(encoding="utf-8"))["bonds"]
        elation = set(bonds["欢愉"]["members"])
        from custom.core.mode import phantom_mode
        if phantom_mode():
            from custom.core.bond_targets import target_bond
            members = set(bonds[target_bond()]["members"])
        else:
            from custom.strategies.bond_farm import (
                _target_members, pick_target)
            target = pick_target(board)
            if target:
                members = set(_target_members(target))
    except Exception:
        pass
    try:
        from custom import hooks as _hooks
        worn = getattr(getattr(_hooks, "state", None),
                       "worn", {}) or {}
        wearers = {n for n, bs in worn.items() if bs}
    except Exception:
        pass
    if not core:
        core = "那刻夏"  # 模式核心缺省（board.core 同源）
    return {"members": members, "wearers": wearers,
            "elation": elation, "core": core,
            "sustain": sustain, "healers": healers,
            "final": final, "board_known": board is not None}


def _dream_weave_hint(frame):
    """共舞待选提示文本（请选择N名共舞的角色）；无提示
    返 None。选满 2 名后提示消失、确认启用（正证据）。"""
    try:
        for lb in frame.texts((1200, 480, 1750, 560)) or []:
            text = re.sub(r"\s+", "", str(_label_text(lb)))
            if "共舞" in text and "请选择" in text:
                return text
    except Exception:
        pass
    try:
        if frame.has("请选择2名共舞的角色", contains=True):
            return "请选择2名共舞的角色"
    except Exception:
        pass
    return None


def _is_dream_weave_frame(frame):
    try:
        page = getattr(frame, "page", None)
        if getattr(page, "value", page) == "梦境交织共舞":
            return True
    except Exception:
        pass
    try:
        return bool(frame.has("梦境交织")
                    and frame.has("选择2个角色进行共舞",
                                  "选择2名角色进行共舞",
                                  contains=True)
                    and frame.has("确认选择"))
    except Exception:
        return False


def choose_dream_weave(game, frame, verdict=None, board=None):
    """§410 梦境交织共舞自定义执行（删原生盲 toggle）。

    候选名 exact 感知入 log；按主力（部署 rank）选前 2；
    逐卡点肖像区、每点新鲜帧复核候选集未变；选满以
    待选提示消失+确认标签感知为正证据才点确认；确认后
    界面离开验证。任一步不成立 inspect_pause 留现场，
    恢复重感知，不盲 toggle、不换目标。已选 1 名的
    中间态（提示请选择1名）身份不明暂停，不猜已选谁。"""
    from custom.core.pause import inspect_pause
    stage = getattr(frame, "stage", None)
    if board is None:
        board = getattr(game, "last_board", None)
    while True:
        cards = dream_weave_cards(frame)
        if cards:
            break
        inspect_pause("dream_weave_candidates_unperceived",
                      game=game, shop="dream_weave", stage=stage)
        frame = _fresh_frame(game, frame)
    ctx = _dream_weave_context(game, board)
    units = {}
    if board is not None:
        for slot in getattr(board, "slots", ()) or ():
            unit = getattr(slot, "unit", None)
            if unit is None:
                continue
            info = {"stars": getattr(unit, "stars", 0) or 0,
                    "equipment": getattr(unit, "equipment", 0) or 0,
                    "zone": getattr(slot, "zone", "")}
            old = units.get(unit.name)
            if old is None or (info["stars"], info["equipment"]) \
                    >= (old["stars"], old["equipment"]):
                units[unit.name] = info
    ranked = []
    for index, card in enumerate(cards):
        info = units.get(card["name"], {})
        ranked.append({
            "name": card["name"], "point": card["point"],
            "rank": dream_weave_rank(
                card["name"], members=ctx["members"],
                wearers=ctx["wearers"], elation=ctx["elation"],
                core=ctx["core"], sustain=ctx["sustain"],
                healers=ctx["healers"], final=ctx["final"]),
            "stars": info.get("stars", 0),
            "equipment": info.get("equipment", 0),
            "zone": info.get("zone", ""), "index": index})
    ranked.sort(key=lambda c: (c["rank"], -c["stars"],
                               -c["equipment"],
                               0 if c["zone"] in ("front", "back")
                               else 1, c["index"]))
    chosen = ranked[:2]
    _log("dream_weave_pick", True, stage=stage,
         candidates=[{k: c[k] for k in
                      ("name", "rank", "stars", "equipment",
                       "zone")} for c in ranked],
         chosen=[c["name"] for c in chosen],
         core=ctx["core"], board_known=ctx["board_known"],
         reason="main_first_deploy_rank")
    hint = _dream_weave_hint(frame)
    if hint is None:
        pass  # 已选满（接管中间态）：直接走确认正证据
    elif "1名" in hint or "1个" in hint:
        while _dream_weave_hint(frame) is not None:
            inspect_pause("dream_weave_partial_selected_unknown",
                          game=game, shop="dream_weave",
                          stage=stage, hint=hint,
                          candidates=[c["name"] for c in ranked])
            frame = _fresh_frame(game, frame)
    else:
        for card in chosen:
            point = (card["point"][0], card["point"][1] - 90)
            if not _click_custom(point, "dream_weave_card"):
                inspect_pause("dream_weave_card_click_fail",
                              game=game, shop="dream_weave",
                              stage=stage, chosen=card["name"])
                frame = _fresh_frame(game, frame)
                return choose_dream_weave(game, frame, verdict,
                                          board=board)
            frame = _fresh_frame(game, frame)
            now = dream_weave_cards(frame)
            if not now or {c["name"] for c in now} != \
                    {c["name"] for c in cards}:
                inspect_pause("dream_weave_candidates_changed",
                              game=game, shop="dream_weave",
                              stage=stage,
                              candidates=[c["name"] for c in cards],
                              now=[c["name"] for c in now or []])
                frame = _fresh_frame(game, frame)
                return choose_dream_weave(game, frame, verdict,
                                          board=board)
    while _is_dream_weave_frame(frame):
        confirm = None
        try:
            label = frame.find("确认选择",
                               area=(1250, 520, 1750, 640))
            confirm = tuple(label.point) if label else None
        except Exception:
            confirm = None
        if confirm is not None \
                and _dream_weave_hint(frame) is None:
            break
        inspect_pause("dream_weave_confirm_unperceived",
                      game=game, shop="dream_weave", stage=stage,
                      chosen=[c["name"] for c in chosen],
                      hint=_dream_weave_hint(frame))
        frame = _fresh_frame(game, frame)
    else:
        return frame
    if not _click_custom(confirm, "dream_weave_confirm"):
        inspect_pause("dream_weave_confirm_click_fail",
                      game=game, shop="dream_weave", stage=stage,
                      chosen=[c["name"] for c in chosen])
        frame = _fresh_frame(game, frame)
        return choose_dream_weave(game, frame, verdict,
                                  board=board)
    frame = _fresh_frame(game, frame)
    while _is_dream_weave_frame(frame):
        inspect_pause("dream_weave_no_advance", game=game,
                      shop="dream_weave", stage=stage,
                      chosen=[c["name"] for c in chosen])
        frame = _fresh_frame(game, frame)
    _log("dream_weave_choice", True, stage=stage,
         candidates=[c["name"] for c in ranked],
         chosen=[c["name"] for c in chosen],
         reason="main_first_deploy_rank")
    return frame


def handle_dream_weave_gate(game, frame, board=None):
    """策略路入口：过统一门后按 decided 规则执行；
    未 decided 门内暂停，永不落原生盲 toggle。"""
    verdict = gate_special_shop(game, frame, "dream_weave")
    frame = verdict.get("frame") or frame
    if verdict.get("action") == "choose_dream_weave_main":
        return choose_dream_weave(game, frame, verdict,
                                  board=board)
    from custom.core.pause import inspect_pause
    inspect_pause("dream_weave_undecided", game=game,
                  shop="dream_weave",
                  stage=getattr(frame, "stage", None),
                  gate_action=verdict.get("action"))
    return frame


def bond_need(bond, tracked=None, tracked_need=None):
    """羁绊 need（缺口口径）：最高档含大师之路，与
    bond_targets need 同义；追踪羁绊以注册表 need 为准
    （读不到退最高档）。bonds.json 无此羁绊返 None。"""
    if tracked is not None and bond == tracked \
            and isinstance(tracked_need, int) \
            and tracked_need > 0:
        return tracked_need
    try:
        data = json.loads((Path(__file__).resolve().parent.parent
                           / "data" / "bonds.json")
                          .read_text(encoding="utf-8"))
        info = (data.get("bonds") or {}).get(bond)
    except Exception:
        info = None
    if not isinstance(info, dict):
        return None
    tiers = [t for t in info.get("thresholds") or []
             if isinstance(t, int)]
    master = info.get("master_path_need")
    if isinstance(master, int):
        tiers.append(master)
    return max(tiers) if tiers else None


def pick_bond_choice(options, tracked, counts, needs):
    """§486 用户定长期规则（原话「选追踪大于已有最多大于
    缺口最多吧，后面打平就随便选」）纯排序：
    1. 当前追踪目标羁绊在选项内优先；
    2. 已有计数最多（counts=当前计数，bond_counts 口径
       场上成员+已佩戴星徽+命定双计+双龙吟授予记账）；
    3. 缺口最多（gap=need-已有，need=最高档含大师之路，
       追踪羁绊 need=注册表 need；不截断为 0）；
    4. 仍打平随便选=选项序（左→右）第一，确定性实现
       不用随机，log 记 tie。
    counts/needs 缺项按 0/None 处理由调用方先行 fail-closed，
    本函数不猜。返 (chosen, ranked[{name,tracked,existing,
    need,gap,index}], tie)。"""
    ranked = []
    for index, name in enumerate(options):
        existing = counts.get(name, 0)
        need = needs.get(name)
        ranked.append({
            "name": name, "tracked": name == tracked,
            "existing": existing, "need": need,
            "gap": (need - existing) if need is not None else None,
            "index": index})
    ranked.sort(key=lambda c: (
        0 if c["tracked"] else 1, -c["existing"],
        -(c["gap"] if c["gap"] is not None else -10 ** 9),
        c["index"]))
    tie = len(ranked) > 1 and (
        ranked[0]["tracked"], ranked[0]["existing"],
        ranked[0]["gap"]) == (
        ranked[1]["tracked"], ranked[1]["existing"],
        ranked[1]["gap"])
    return ranked[0]["name"], ranked, tie


def _bond_choice_hint(frame):
    """待选红条「请选择一个羁绊」（右下 y~540）；选中后
    消失作正证据。副标题「请选择一个羁绊加入」在顶部
    标题区，区域限定不混。"""
    try:
        label = frame.find("请选择一个羁绊",
                           area=(1250, 515, 1700, 565))
        return label is not None
    except Exception:
        return False


def _is_bond_choice_frame(frame):
    try:
        from custom.core.title_classify import classify_title
        return classify_title(frame).get("title_kind") \
            == "bond_choice"
    except Exception:
        return False



def _bond_choice_counts(game, board, stage, debug_path=None):
    """已有计数来源：棋盘已知 bond_counts 现算（单一口径）；
    重启接管落弹窗棋盘未读时，退同 stage 的 debug_state
    counts_computed（prepare 每轮落盘的同口径计数，部署
    后弹窗可能差一轮，log 标 source 明说）；都没有返
    (None, None, detail) 调用方暂停并把失败分支落 log，
    不拿左栏部分显示/默认 0 冒充已有。左栏羁绊列只显示
    部分羁绊（低计数行不显示），不作计数源。"""
    detail = {"board_present": board is not None,
              "board_error": None, "debug_stage": None,
              "debug_error": None, "counts_source": None}
    if board is not None:
        try:
            from custom import hooks as _hooks
            from custom.strategies.bond_farm import bond_counts
            counts = bond_counts(board, _hooks.state)
            detail["counts_source"] = "board"
            return counts, "board", detail
        except Exception as exc:
            detail["board_error"] = repr(exc)[:160]
    path = Path(debug_path) if debug_path is not None else (
        Path(__file__).resolve().parent.parent
        / "data" / "debug_state.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        detail["debug_error"] = "missing"
        return None, None, detail
    except Exception as exc:
        detail["debug_error"] = "read_error:" + repr(exc)[:120]
        return None, None, detail
    if not isinstance(data, dict):
        detail["debug_error"] = "not_dict"
        return None, None, detail
    detail["debug_stage"] = data.get("stage")
    if data.get("stage") != stage:
        detail["debug_error"] = "stage_mismatch"
        return None, None, detail
    if not isinstance(data.get("counts_computed"), dict):
        detail["debug_error"] = "counts_missing"
        return None, None, detail
    counts = {k: v for k, v in data["counts_computed"].items()
              if isinstance(v, int)}
    detail["counts_source"] = "debug_state"
    return counts, "debug_state", detail


def choose_bond_choice(game, frame, verdict=None, board=None):
    """§486 双龙吟羁绊选择自定义执行：候选 exact 感知+
    详情钮数对齐、按用户规则选一、点图标区、待选红条
    消失为选中正证据、确认标签感知才点确认、界面离开
    验证；任一步不成立 inspect_pause 留现场，不盲选。
    已有计数读 bond_counts(last_board, state) 单一口径；
    棋盘读不到且追踪羁绊不在选项内时计数未知暂停，
    不拿 0 冒充已有。"""
    from custom.core.pause import inspect_pause
    stage = getattr(frame, "stage", None)
    while True:
        cards = bond_choice_cards(frame)
        if cards:
            break
        inspect_pause("bond_choice_candidates_unperceived",
                      game=game, shop="bond_choice", stage=stage)
        frame = _fresh_frame(game, frame)
    options = [c["name"] for c in cards]
    tracked, tracked_need = None, None
    try:
        from custom.core.bond_targets import (
            current_target, target_bond, target_need)
        if current_target() is not None:
            tracked, tracked_need = target_bond(), target_need()
    except Exception:
        tracked, tracked_need = None, None
    if board is None:
        board = getattr(game, "last_board", None)
    counts, counts_source, counts_detail = \
        _bond_choice_counts(game, board, stage)
    if counts is None and tracked not in options:
        while counts is None:
            inspect_pause("bond_choice_counts_unknown",
                          game=game, shop="bond_choice",
                          stage=stage, options=options,
                          tracked=tracked,
                          counts_source=counts_source,
                          counts_detail=counts_detail)
            frame = _fresh_frame(game, frame)
            board = getattr(game, "last_board", None)
            counts, counts_source, counts_detail = \
                _bond_choice_counts(game, board, stage)
    counts = counts or {}
    needs = {name: bond_need(name, tracked, tracked_need)
             for name in options}
    chosen, ranked, tie = pick_bond_choice(
        options, tracked, counts, needs)
    _log("bond_choice_pick", True, stage=stage,
         candidates=[{k: c[k] for k in
                      ("name", "tracked", "existing", "need",
                       "gap")} for c in ranked],
         chosen=chosen, tracked=tracked, tie=tie,
         counts_source=counts_source,
         counts_detail=counts_detail,
         reason="tracked_existing_gap")
    card = next(c for c in cards if c["name"] == chosen)
    while _bond_choice_hint(frame):
        point = (card["point"][0], card["point"][1] - 90)
        if not _click_custom(point, "bond_choice_card"):
            inspect_pause("bond_choice_card_click_fail",
                          game=game, shop="bond_choice",
                          stage=stage, chosen=chosen)
            frame = _fresh_frame(game, frame)
            continue
        frame = _fresh_frame(game, frame)
        if _bond_choice_hint(frame):
            # 红条仍在=未选中证据；暂停留现场，恢复后重感知
            # 再点（不连点盲 toggle）。
            inspect_pause("bond_choice_select_unverified",
                          game=game, shop="bond_choice",
                          stage=stage, chosen=chosen)
            frame = _fresh_frame(game, frame)
    while _is_bond_choice_frame(frame):
        confirm = None
        try:
            label = frame.find("确认选择",
                               area=(1250, 560, 1700, 640))
            confirm = tuple(label.point) if label else None
        except Exception:
            confirm = None
        if confirm is not None \
                and not _bond_choice_hint(frame):
            break
        inspect_pause("bond_choice_confirm_unperceived",
                      game=game, shop="bond_choice", stage=stage,
                      chosen=chosen,
                      hint=_bond_choice_hint(frame))
        frame = _fresh_frame(game, frame)
    else:
        return frame
    if not _click_custom(confirm, "bond_choice_confirm"):
        inspect_pause("bond_choice_confirm_click_fail",
                      game=game, shop="bond_choice", stage=stage,
                      chosen=chosen)
        frame = _fresh_frame(game, frame)
        return choose_bond_choice(game, frame, verdict,
                                  board=board)
    frame = _fresh_frame(game, frame)
    while _is_bond_choice_frame(frame):
        inspect_pause("bond_choice_no_advance", game=game,
                      shop="bond_choice", stage=stage,
                      chosen=chosen)
        frame = _fresh_frame(game, frame)
    # 授予记账：选定羁绊计数 +1（live 截图验连击 3->4
    # 后 bond_counts 消费此账，见 §486）。
    try:
        from custom import hooks as _hooks
        grants = getattr(_hooks.state, "bond_grants", None)
        if isinstance(grants, dict):
            grants[chosen] = grants.get(chosen, 0) + 1
    except Exception:
        pass
    _log("bond_choice_choice", True, stage=stage,
         candidates=options, chosen=chosen, tracked=tracked,
         tie=tie, counts_source=counts_source,
         counts_detail=counts_detail,
         reason="tracked_existing_gap")
    return frame


def handle_bond_choice_gate(game, frame, board=None):
    """§486 双龙吟入口：过统一门后按 decided 规则执行；
    未 decided 门内暂停，永不落未知页面超时/原生盲选。"""
    verdict = gate_special_shop(game, frame, "bond_choice")
    frame = verdict.get("frame") or frame
    if verdict.get("action") == "choose_bond_rule":
        return choose_bond_choice(game, frame, verdict,
                                  board=board)
    from custom.core.pause import inspect_pause
    inspect_pause("bond_choice_undecided", game=game,
                  shop="bond_choice",
                  stage=getattr(frame, "stage", None),
                  gate_action=verdict.get("action"))
    return frame


def _mentor_hint(frame):
    """待选红条「请选择一名角色」（右下 y~480）；选中后
    消失作正证据。"""
    try:
        return frame.find("请选择一名角色",
                          area=(1250, 455, 1750, 510)) is not None
    except Exception:
        return False


def _is_mentor_frame(frame):
    try:
        from custom.core.title_classify import classify_title
        return classify_title(frame).get("title_kind") \
            == "halo_mentor"
    except Exception:
        return False


def _mentor_collect(game, frame, stage):
    """滚动核候选全集：右缘截断卡存在或最右卡贴右缘时
    左拖横排再提取并集，有界 4 拖；拖后无新名且无截断
    才认全集。拖动是原子执行，效果以重提取验证。"""
    from custom.core.pause import inspect_pause
    seen = []
    # 接管时横排可能已滚到右端（00:32 live：只见右 5 张
    # 漏火花/阿哈）：先右拖回起点，名字集稳定才开始收集。
    prev = None
    for attempt in range(4):
        cards, _trunc = mentor_cards(frame)
        names = [c["name"] for c in cards or []]
        for n in names:
            if n not in seen:
                seen.append(n)
        if names == prev:
            break
        prev = names
        try:
            game._drag(frame, (700, 260), (1400, 260),
                       page=frame.page)
        except Exception:
            break
        frame = _fresh_frame(game, frame)
    _log("mentor_scroll_home", True, stage=stage, seen=seen)
    for attempt in range(5):
        cards, truncated = mentor_cards(frame)
        if not cards:
            inspect_pause("mentor_candidates_unperceived",
                          game=game, shop="halo_mentor",
                          stage=stage)
            frame = _fresh_frame(game, frame)
            continue
        for c in cards:
            if c["name"] not in seen:
                seen.append(c["name"])
        rightmost = max(c["point"][0] for c in cards)
        if not truncated and rightmost < 1500:
            return frame, seen, cards
        if attempt == 4:
            break
        try:
            game._drag(frame, (1400, 260), (700, 260),
                       page=frame.page)
        except Exception as exc:
            _log("mentor_scroll", False, stage=stage,
                 error=repr(exc)[:160])
            break
        frame = _fresh_frame(game, frame)
        cards2, truncated2 = mentor_cards(frame)
        _log("mentor_scroll", True, stage=stage,
             attempt=attempt + 1,
             names=[c["name"] for c in cards2 or []],
             truncated=truncated2)
        if cards2 and not truncated2 and all(
                c["name"] in seen for c in cards2):
            for c in cards2:
                if c["name"] not in seen:
                    seen.append(c["name"])
            return frame, seen, cards2
    cards, truncated = mentor_cards(frame)
    if truncated:
        inspect_pause("mentor_candidates_truncated", game=game,
                      shop="halo_mentor", stage=stage,
                      seen=seen, truncated=truncated)
        frame = _fresh_frame(game, frame)
        return _mentor_collect(game, frame, stage)
    return frame, seen, cards or []



def _mentor_counts_fallback(candidates, debug_path=None):
    """§495 接管无 board 且 debug_state stage 为上一节点
    （2-6 prepare 落盘、2-7 从师页）时的计数兜底：候选
    =场上其余角色，debug 计数减候选成员数与已佩戴星徽
    数的残差应恰为徒弟一人的羁绊集（每项 0/1）；残差
    唯一匹配一名非候选角色才认计数与徒弟，否则返
    (None, None, detail) 暂停，不拿过期计数冒充。"""
    detail = {"fallback": "debug_state_residual"}
    path = Path(debug_path) if debug_path is not None else (
        Path(__file__).resolve().parent.parent
        / "data" / "debug_state.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        detail["debug_error"] = repr(exc)[:120]
        return None, None, detail
    counts = data.get("counts_computed")
    if not isinstance(counts, dict):
        detail["debug_error"] = "counts_missing"
        return None, None, detail
    detail["debug_stage"] = data.get("stage")
    cb = _char_bonds_map()
    residual = {b: n for b, n in counts.items()
                if isinstance(n, int)}
    for name in candidates:
        for bond in cb.get(name) or ():
            residual[bond] = residual.get(bond, 0) - 1
    for wearer, bonds in (data.get("emblems_worn")
                          or {}).items():
        for bond in dict.fromkeys(bonds or ()):
            if bond not in cb.get(wearer, ()):
                residual[bond] = residual.get(bond, 0) - 1
    residual = {b: n for b, n in residual.items() if n}
    detail["residual"] = residual
    if any(n != 1 for n in residual.values()):
        return None, None, detail
    matches = [n for n, bonds in cb.items()
               if n not in candidates
               and set(bonds) == set(residual)]
    detail["disciple_matches"] = matches
    if len(matches) != 1:
        return None, None, detail
    return counts, matches[0], detail

def choose_mentor(game, frame, verdict=None, board=None):
    """§495 从师选师父自定义执行：滚动核候选全集、按
    非独立羁绊边际收益选一、点卡、待选红条消失为选中
    正证据、确认标签感知才点确认、界面离开验证；任一
    步不成立 inspect_pause 留现场，不盲选不随机。"""
    from custom.core.pause import inspect_pause
    stage = getattr(frame, "stage", None)
    frame, candidates, _cards = _mentor_collect(
        game, frame, stage)
    if board is None:
        board = getattr(game, "last_board", None)
    counts, counts_source, counts_detail = \
        _bond_choice_counts(game, board, stage)
    disciple = None
    if counts is None:
        counts, disciple, fb_detail = \
            _mentor_counts_fallback(candidates)
        if counts is not None:
            counts_source = "debug_state_residual"
            counts_detail = {**counts_detail, **fb_detail}
    while counts is None:
        inspect_pause("mentor_counts_unknown", game=game,
                      shop="halo_mentor", stage=stage,
                      candidates=candidates,
                      counts_detail=counts_detail)
        frame = _fresh_frame(game, frame)
        board = getattr(game, "last_board", None)
        counts, counts_source, counts_detail = \
            _bond_choice_counts(game, board, stage)
    field_names = []
    if board is not None:
        try:
            field_names = [s.unit.name for s in board.field
                           if s.unit]
        except Exception:
            field_names = []
    rest = [n for n in field_names if n not in candidates]
    if disciple is None:
        disciple = rest[0] if len(rest) == 1 else None
    chosen, ranked, tie = pick_mentor(
        candidates, disciple, counts, _char_bonds_map(),
        _bond_thresholds())
    _log("mentor_pick", True, stage=stage,
         candidates=[{k: c[k] for k in
                      ("name", "tier_sum", "active_n",
                       "potential", "detail")} for c in ranked],
         chosen=chosen, disciple=disciple,
         field_names=field_names, tie=tie,
         counts_source=counts_source,
         counts_detail=counts_detail,
         reason="non_independent_benefit_max")
    # 选定卡须在当前帧可见；不在则右拖回滚重提取，
    # 有界 4 拖，仍不见暂停不盲点。
    for attempt in range(5):
        cards, _trunc = mentor_cards(frame)
        card = next((c for c in cards or []
                     if c["name"] == chosen), None)
        if card is not None:
            break
        if attempt == 4:
            inspect_pause("mentor_chosen_unperceived",
                          game=game, shop="halo_mentor",
                          stage=stage, chosen=chosen,
                          candidates=candidates)
            frame = _fresh_frame(game, frame)
            return choose_mentor(game, frame, verdict,
                                 board=board)
        try:
            game._drag(frame, (700, 260), (1400, 260),
                       page=frame.page)
        except Exception:
            pass
        frame = _fresh_frame(game, frame)
    while _mentor_hint(frame):
        point = (card["point"][0], card["point"][1] - 100)
        if not _click_custom(point, "mentor_card"):
            inspect_pause("mentor_card_click_fail", game=game,
                          shop="halo_mentor", stage=stage,
                          chosen=chosen)
            frame = _fresh_frame(game, frame)
            continue
        frame = _fresh_frame(game, frame)
        if _mentor_hint(frame):
            inspect_pause("mentor_select_unverified",
                          game=game, shop="halo_mentor",
                          stage=stage, chosen=chosen)
            frame = _fresh_frame(game, frame)
    while _is_mentor_frame(frame):
        confirm = None
        try:
            label = frame.find("确认选择",
                               area=(1250, 500, 1750, 580))
            confirm = tuple(label.point) if label else None
        except Exception:
            confirm = None
        if confirm is not None and not _mentor_hint(frame):
            break
        inspect_pause("mentor_confirm_unperceived", game=game,
                      shop="halo_mentor", stage=stage,
                      chosen=chosen, hint=_mentor_hint(frame))
        frame = _fresh_frame(game, frame)
    else:
        return frame
    if not _click_custom(confirm, "mentor_confirm"):
        inspect_pause("mentor_confirm_click_fail", game=game,
                      shop="halo_mentor", stage=stage,
                      chosen=chosen)
        frame = _fresh_frame(game, frame)
        return choose_mentor(game, frame, verdict, board=board)
    frame = _fresh_frame(game, frame)
    while _is_mentor_frame(frame):
        inspect_pause("mentor_no_advance", game=game,
                      shop="halo_mentor", stage=stage,
                      chosen=chosen)
        frame = _fresh_frame(game, frame)
    _log("mentor_choice", True, stage=stage,
         candidates=candidates, chosen=chosen,
         disciple=disciple, tie=tie,
         counts_source=counts_source,
         reason="non_independent_benefit_max")
    return frame


def handle_mentor_gate(game, frame, board=None):
    """§495 从师选师父入口：过统一门后按 decided 收益
    规则执行；未 decided 门内暂停，永不落原生盲选。"""
    verdict = gate_special_shop(game, frame, "halo_mentor")
    frame = verdict.get("frame") or frame
    if verdict.get("action") == "choose_mentor_benefit":
        return choose_mentor(game, frame, verdict, board=board)
    from custom.core.pause import inspect_pause
    inspect_pause("mentor_undecided", game=game,
                  shop="halo_mentor",
                  stage=getattr(frame, "stage", None),
                  gate_action=verdict.get("action"))
    return frame


_RANGER_ROLES = None


def _character_role(name):
    """characters.json panel_raw 定位词（输出/辅助/治疗/护盾等）。"""
    global _RANGER_ROLES
    if _RANGER_ROLES is None:
        _RANGER_ROLES = {}
        try:
            data = json.loads((Path(__file__).resolve().parent.parent
                               / "data" / "characters.json")
                              .read_text(encoding="utf-8"))
            roles = ("输出", "辅助", "治疗", "护盾", "生存")
            for n, info in (data.get("characters") or {}).items():
                raw = info.get("panel_raw") or []
                _RANGER_ROLES[n] = next(
                    (r for r in roles if r in raw), None)
        except Exception:
            _RANGER_ROLES = {}
    return _RANGER_ROLES.get(name)


def ranger_rank(name):
    """§424 用户定：输出优先，其次主角（火花/银狼LV.999），
    其余随便（候选序）。"""
    main = name in ("火花", "银狼LV.999")
    if _character_role(name) == "输出":
        return 0 if main else 1
    return 2 if main else 3


def _is_ranger_frame(frame):
    try:
        return bool(frame.has("任命1名角色", contains=True)
                    or frame.has("请选择一名角色"))
    except Exception:
        return False


def choose_ranger(game, frame, verdict=None, board=None):
    """§424 巡海游侠任命自定义执行：候选 exact 感知、输出
    优先点肖像区、待选提示消失+确认标签感知才点确认、
    界面离开验证；任一步不成立暂停留现场，不盲选。"""
    from custom.core.pause import inspect_pause
    stage = getattr(frame, "stage", None)
    while True:
        cards = ranger_cards(frame)
        if cards:
            break
        inspect_pause("ranger_candidates_unperceived", game=game,
                      shop="ranger_appointment", stage=stage)
        frame = _fresh_frame(game, frame)
    ranked = sorted(
        ({"name": c["name"], "point": c["point"],
          "role": _character_role(c["name"]),
          "rank": ranger_rank(c["name"]), "index": i}
         for i, c in enumerate(cards)),
        key=lambda c: (c["rank"], c["index"]))
    chosen = ranked[0]
    _log("ranger_pick", True, stage=stage,
         candidates=[{k: c[k] for k in ("name", "role", "rank")}
                     for c in ranked],
         chosen=chosen["name"], reason="output_first")
    if _is_ranger_frame(frame):
        point = (chosen["point"][0], chosen["point"][1] - 90)
        if not _click_custom(point, "ranger_card"):
            inspect_pause("ranger_card_click_fail", game=game,
                          shop="ranger_appointment", stage=stage,
                          chosen=chosen["name"])
            frame = _fresh_frame(game, frame)
            return choose_ranger(game, frame, verdict, board=board)
        frame = _fresh_frame(game, frame)
        now = ranger_cards(frame)
        if not now or {c["name"] for c in now} != \
                {c["name"] for c in cards}:
            if _is_ranger_frame(frame):
                inspect_pause("ranger_candidates_changed",
                              game=game, shop="ranger_appointment",
                              stage=stage,
                              candidates=[c["name"] for c in cards],
                              now=[c["name"] for c in now or []])
                frame = _fresh_frame(game, frame)
                return choose_ranger(game, frame, verdict,
                                     board=board)
    while _is_ranger_frame(frame):
        confirm = None
        try:
            label = frame.find("确认选择",
                               area=(1250, 520, 1750, 640))
            confirm = tuple(label.point) if label else None
        except Exception:
            confirm = None
        hint = None
        try:
            hint = frame.find("请选择一名角色")
        except Exception:
            hint = None
        if confirm is not None and hint is None:
            break
        inspect_pause("ranger_confirm_unperceived", game=game,
                      shop="ranger_appointment", stage=stage,
                      chosen=chosen["name"])
        frame = _fresh_frame(game, frame)
    else:
        return frame
    if not _click_custom(confirm, "ranger_confirm"):
        inspect_pause("ranger_confirm_click_fail", game=game,
                      shop="ranger_appointment", stage=stage,
                      chosen=chosen["name"])
        frame = _fresh_frame(game, frame)
        return choose_ranger(game, frame, verdict, board=board)
    frame = _fresh_frame(game, frame)
    while _is_ranger_frame(frame):
        inspect_pause("ranger_no_advance", game=game,
                      shop="ranger_appointment", stage=stage,
                      chosen=chosen["name"])
        frame = _fresh_frame(game, frame)
    _log("ranger_choice", True, stage=stage,
         candidates=[c["name"] for c in ranked],
         chosen=chosen["name"], reason="output_first")
    return frame


def handle_ranger_gate(game, frame, board=None):
    verdict = gate_special_shop(game, frame, "ranger_appointment")
    frame = verdict.get("frame") or frame
    if verdict.get("action") == "choose_ranger_output":
        return choose_ranger(game, frame, verdict, board=board)
    from custom.core.pause import inspect_pause
    inspect_pause("ranger_undecided", game=game,
                  shop="ranger_appointment",
                  stage=getattr(frame, "stage", None),
                  gate_action=verdict.get("action"))
    return frame


def choose_one_off_override(game, frame, shop, verdict):
    """执行一次性 override 选卡（银狼控制台/花园/机心巧匠共用）。

    只认感知卡面里归一化名 exact 命中的卡（控制台
    console_cards、花园 board_effect_cards、§508 机心巧匠
    svarog_offers 的 label.point）；
    点卡 -> 确认按钮出现或标题消失 -> 点确认 -> 标题
    kind 不再是控制台。验证成功后消费 override 并 log
    one_off_override；消费失败 fail-closed 暂停（选择已
    落地但 override 还在，未来可能重复选，必须留现场）。
    返新 frame。"""
    override = (verdict or {}).get("override") or {}
    target = normalize_option(override.get("option"))
    stage = getattr(frame, "stage", None)
    # §244 控制台走 console_cards（占位名局部重读补名）；
    # 花园仍 board_effect_cards 原口径；§508 机心巧匠
    # svarog_offers=[(label, price)]，label.point 即卡名点。
    def _cards_of(f):
        if shop == "silver_wolf_console":
            return [(c["name"], c["point"])
                    for c in console_cards(f)]
        if shop == "svarog_modification":
            return [(str(_label_text(label)), tuple(label.point))
                    for label, _price in
                    getattr(f, "svarog_offers", None) or []]
        return [(str(_label_text(label)), tuple(label.point))
                for label, _effect in
                getattr(f, "board_effect_cards", None) or []]
    _cards = _cards_of(frame)
    options, chosen_point = [], None
    for name, point in _cards:
        options.append(name)
        if normalize_option(name) == target:
            chosen_point = point
    # §360 目标缺席可能是转场瞬帧占位：新鲜帧退避重读
    # 两次仍缺席才暂停，不按位置盲点。
    for delay in (0.6, 1.2):
        if chosen_point is not None:
            break
        time.sleep(delay)
        fresh = _fresh_frame(game, frame)
        if fresh is frame:
            break
        frame = fresh
        _cards = _cards_of(frame)
        options = [name for name, _point in _cards]
        for name, point in _cards:
            if normalize_option(name) == target:
                chosen_point = point
        _log("one_off_override_target_retry",
             chosen_point is not None, shop=shop,
             stage=stage, options=options, target=target)
    if chosen_point is None:
        from custom.core.pause import inspect_pause
        inspect_pause("one_off_override_target_absent",
                       game=game, shop=shop, stage=stage,
                       options=options, target=target)
        return frame
    # §293 自定义选卡：点卡 -> fresh 感知确认标签 ->
    # 点确认 -> fresh 转场验证。确认标签必须感知到，
    # 无固定点盲点、无原生执行器。
    initial_page = getattr(getattr(frame, "page", None),
                           "value", getattr(frame, "page", None))

    def _option(f, attempt):
        # 每帧新鲜感知复核目标名 exact（控制台含局部重读），
        # 名字对不上不点，不按位置盲点。
        for name, point in _cards_of(f):
            if normalize_option(name) == target:
                return _CardLabel(name, point)
        return None

    def _confirm(f):
        label = None
        # §228 LV.2 控制台确认文案是「确认更换」，LV.1 是
        # 「确认选择」；两文案都认，找不到才退固定点。
        for _text in ("确认更换", "确认选择"):
            try:
                label = f.find(_text,
                               area=(1280, 540, 1700, 640))
            except Exception:
                label = None
            if label is not None:
                break
        return tuple(label.point) if label is not None else None

    def _advanced(f):
        page = getattr(getattr(f, "page", None), "value",
                       getattr(f, "page", None))
        return page is not None and page != initial_page

    def _can_confirm(f, attempt):
        # §508 机心巧匠未选时确认钮灰显但文案可读，另有
        # 「请选择强化」横幅；横幅消失才算已选中可确认，
        # 横幅还在不点灰钮（点了也无推进、只会误判）。
        if shop != "svarog_modification":
            return True
        try:
            return f.find("请选择强化") is None
        except Exception:
            return False

    frame = _choose_card_custom(
        game, frame, shop=shop, stage=stage,
        option_fn=_option, confirm_fn=_confirm,
        advanced_fn=_advanced, can_confirm=_can_confirm,
        message="一次性override选卡确认后未返回备战")
    consumed = True if override.get("id") is None else consume_one_off_override(shop, override.get("id"))
    _log("special_shop_one_off_choice", consumed, shop=shop,
         stage=stage, options=options, chosen=target,
         reason="one_off_override",
         override_id=override.get("id"), consumed=consumed)
    if not consumed:
        from custom.core.pause import inspect_pause
        inspect_pause("one_off_override_consume_fail",
                       game=game, shop=shop, stage=stage,
                       options=options, target=target,
                       override_id=override.get("id"))
    return frame


# §467 命定主角接收者规则：效果是接收者羁绊计数翻倍，
# 用户定主角要选择羁绊任务——接收者必须是当前目标羁绊
# 成员。原生 _enter_halo 只选前台，目标成员在后台
# （如守护真珠/符玄后台专属）须拖后台卡入主角位
# （§329 手动拖真珠入主角位实锤游戏允许）。
HALO_BACK = tuple((710 + 105 * i, 725) for i in range(6))
HALO_TARGET_POINT = (960, 446)


def _fated_recipient(game, target, frame=None):
    """返 (name, zone, index, bond) 或 None。

    target 非命定主角/无羁绊任务返 None（不干预原生
    接收者）；有任务但场上无目标成员返 ("missing",...)
    由调用方暂停不浪费（难度+8 白付）。last_board 读不到
    返 ("unknown",...) 同样暂停不猜。"""
    if target != "命定主角":
        return None
    try:
        from custom.core.bond_targets import (
            bond_members, current_target)
        ct = current_target()
    except Exception:
        return ("unknown", None, None, None)
    if not ct:
        return None
    bond = ct["bond"]
    members = set(bond_members(bond))
    board = getattr(game, "last_board", None)
    slots = getattr(board, "slots", None)
    if not slots:
        # 重启接管光环页 last_board 可能未赋值：前台候选
        # 里有目标成员可直接定接收者；没有则 unknown 暂停
        # （成员可能在后台，读不到不猜 missing）。
        selection = getattr(game, "halo_candidate", None)
        for slot, _mark in getattr(selection, "cards", ()) or ():
            unit = getattr(slot, "unit", None)
            if unit is not None and unit.name in members:
                return (unit.name, "front", slot.index, bond)
        return ("unknown", None, None, bond)
    field = [sl for sl in slots
             if getattr(sl, "zone", None) in ("front", "back")
             and getattr(sl, "unit", None)]
    for sl in field:
        if sl.unit.name in members:
            return (sl.unit.name, sl.zone, sl.index, bond)
    # §467 重建读盘 front_only，后台成员不在 board 名单：
    # 光环页后台格肖像匹配目标成员（同 seed 门 0.70），
    # 命中才定接收者；无命中 missing 暂停不猜。
    if frame is not None:
        try:
            from custom.core.coin_actions import (
                _match_bench_portrait)
            best = None
            scores = {}
            for index, point in enumerate(HALO_BACK):
                for name in members:
                    score = _match_bench_portrait(
                        frame, point, name)
                    if score is None:
                        continue
                    scores[f"back{index}:{name}"] = round(
                        float(score), 3)
                    if best is None or score > best[0]:
                        best = (float(score), name, index)
            _log("halo_fated_recipient_scan",
                 bool(best and best[0] >= 0.70),
                 bond=bond, scores=scores)
            if best is not None and best[0] >= 0.70:
                return (best[1], "back", best[2], bond)
        except Exception as exc:
            _log("halo_fated_recipient_scan", False,
                 bond=bond, error=repr(exc)[:200])
    return ("missing", None, None, bond)


def _place_fated_recipient(game, frame, recipient, stage):
    """把目标成员放入主角位并验证头像。返新 frame 或 None
    （验证失败调用方暂停）。前台成员重排 halo_candidate
    后走原生 _select_halo_target；后台成员原生选人后拖
    后台卡入中央替换，头像模板比对确认。"""
    name, zone, index, bond = recipient
    selection = getattr(game, "halo_candidate", None)
    if zone == "front" and selection is not None:
        cards = list(selection.cards)
        cards.sort(key=lambda c: c[0].unit is None
                   or c[0].unit.name != name)
        if cards and cards[0][0].unit is not None \
                and cards[0][0].unit.name == name:
            from dataclasses import replace as _replace
            game.halo_candidate = _replace(
                selection, cards=tuple(cards))
            frame = game._select_halo_target(frame)
            _log("halo_fated_recipient", True, stage=stage,
                 recipient=name, zone=zone, bond=bond)
            return frame
    # 后台（或前台无 candidate）：先原生放入前台候选
    # （有 candidate 时），再拖目标卡入中央替换。
    if selection is not None:
        frame = game._select_halo_target(frame)
    source = (HALO_BACK[index] if zone == "back"
              else (803 + 105 * index, 618))
    try:
        portrait = frame.slot_mark(source)
    except Exception:
        return None
    try:
        game._drag(frame, source, HALO_TARGET_POINT,
                   page=frame.page)
    except Exception as exc:
        _log("halo_fated_recipient", False, stage=stage,
             recipient=name, zone=zone, bond=bond,
             error=repr(exc)[:200])
        return None
    import time as _time
    _time.sleep(0.8)
    try:
        frame = game._observe()
        score = frame.halo_portrait_scores(
            (HALO_TARGET_POINT,), portrait)[0]
    except Exception:
        return None
    # §467 验证认卡面：放入后命定卡面写「当前生效羁绊：
    # 【目标】…」（live 截图实锤），头像模板跨尺度分数
    # 不可靠（真珠已入中央 score 仅 0.068）只入 log。
    _effect_labels = []
    try:
        for _lb in frame.texts() or []:
            _t = str(getattr(_lb, "text", "") or "")
            _pt = getattr(_lb, "point", None) or (9999, 0)
            # 左卡效果区（x<650）出现目标羁绊名即生效行
            # （live OCR：生效与羁绊名分行，'千星商会守护'）。
            if bond in _t and _pt[0] < 650:
                _effect_labels.append(_t)
        _effect_ok = bool(_effect_labels)
    except Exception:
        _effect_ok = False
    ok = bool(_effect_ok) and not frame.has(
        "尚未选择主角角色和光环", contains=True)
    _log("halo_fated_recipient", ok, stage=stage,
         recipient=name, zone=zone, bond=bond,
         portrait_score=round(float(score), 3),
         effect_labels=_effect_labels[:4])
    if not ok:
        return None
    selection = getattr(game, "halo_candidate", None)
    if selection is not None:
        from dataclasses import replace as _replace
        try:
            from tasks.weekly import currency_wars_ui as _ui
            game.halo_candidate = _replace(
                selection,
                selected_face=frame.crop(
                    _ui.HALO_TARGET_FACE).copy())
        except Exception:
            pass
    return frame

def _halo_can_confirm(frame, selection):
    """§494 光环确认门：接收者身份在点卡前已由
    _option 的 same_face 验过；点卡后选中光束/火花
    覆盖中央脸裁片，像素 same_face 转 false（2-6
    从师/波提欧 live：点卡前过、点卡后持续 false，
    确认标签在场却永不点确认）。确认前只须中央
    接收者仍在场，不再要求像素同脸；读不到在场
    证据 fail-closed。selection 缺失（direct 接管）
    沿旧口径放行，身份由标题集+中央有人保证。"""
    if selection is None:
        return True
    try:
        return bool(frame.halo_target_present())
    except Exception:
        return False


def choose_halo_one_off(game, frame, verdict):
    """§229 主角光环临时选卡：复用原生目标选择，只把
    光环卡换成用户本次指定的一张，不登记策略。

    halo_candidate 缺失（重启接管）时在本函数内重建：
    返回备战→ESC 关角色详情→重读前台→_enter_halo
    重建候选再继续（§229 live：只返回备战会落到详情
    面板开着的预览棋盘，prepare 读盘失败 unknown 暂停
    死循环）。重建失败 fail-closed 暂停、override 不
    消费。目标放入后核两卡标题集与 override 预期集
    精确相等才点选，确认后消费 override 并 log。
    选项对不上 fail-closed 暂停。"""
    override = (verdict or {}).get("override") or {}
    target = normalize_option(override.get("option"))
    expected = {normalize_option(o)
                for o in override.get("options") or []}
    stage = getattr(frame, "stage", None)
    direct = False
    if getattr(game, "halo_candidate", None) is None:
        # 目标角色已在光环页中央、两卡标题与预期集精确
        # 相等时直接选，不绕备战重建（重建读盘会被详情
        # 面板挡住，§229 live 实锤）。标题对不上才重建。
        try:
            _titles = [frame.halo_title(i) for i in (0, 1)]
        except Exception:
            _titles = [None, None]
        _present = {normalize_option(t) for t in _titles if t}
        # §236 中央未选主角时横幅「尚未选择主角角色和
        # 光环」、确认未激活，直选必超时（01:01 live）；
        # §358 目标已放入时横幅是「尚未选择主角光环」，
        # 子串「尚未选择」两态都命中会误杀直选，须认全句。
        try:
            _no_target = frame.has("尚未选择主角角色和光环",
                                   contains=True)
        except Exception:
            _no_target = True
        # §467 命定主角禁用 direct：接收者判定要读棋盘
        # 名单，重启接管中央已有人也不能跳过重建。
        if all(_titles) and _present == expected \
                and target in _present and not _no_target \
                and target != "命定主角":
            direct = True
            _log("special_shop_one_off_choice", True,
                 shop="halo", stage=stage, chosen=target,
                 reason="halo_candidate_missing_direct",
                 options=_titles,
                 override_id=override.get("id"),
                 consumed=False)
    if getattr(game, "halo_candidate", None) is None \
            and not direct:
        _log("special_shop_one_off_choice", True, shop="halo",
             stage=stage, chosen=target,
             reason="halo_candidate_missing_rebuild",
             override_id=override.get("id"), consumed=False)
        # §328:重建原生调用超时曾逃逸 recover,备战光环态
        # page=UNKNOWN 落 blind click 循环;超时 fail-closed
        # 暂停拿证据,override 不消费,恢复后重走重建。
        try:
            frame = game._return_halo_board(frame)
            from module.automation import auto as _auto
            import time as _time
            frame = game._observe()
            # §358 ESC 在备战页开「中断挑战」离开框而非关
            # 详情（18:44 live 实锤读盘超时；离开框 ESC 关
            # 不掉、点右上 X 才关，18:47 手动实锤）。仅详情
            # 面板（天赋标签）在场才 ESC；离开框出现按
            # 「暂时离开」标签几何点 X，仍在场暂停不盲点。
            try:
                _detail = frame.has("天赋", contains=True)
            except Exception:
                _detail = False
            if _detail:
                _auto.press_key("esc")
                _time.sleep(0.8)
                frame = game._observe()
            for _ in range(2):
                try:
                    _leave = frame.find("暂时离开", contains=True)
                except Exception:
                    _leave = None
                if _leave is None:
                    break
                _click_custom(
                    (_leave.point[0] + 298, _leave.point[1] - 404),
                    "halo_leave_dialog_close")
                _time.sleep(0.8)
                frame = game._observe()
            try:
                _leave = frame.has("暂时离开", contains=True)
            except Exception:
                _leave = False
            if _leave:
                from custom.core.pause import inspect_pause
                inspect_pause("halo_candidate_rebuild_fail",
                               game=game, shop="halo",
                               stage=stage, target=target,
                               error="leave_dialog_stuck")
                return frame
            # §375 读盘详情超时 ESC 重读一次（prepare
            # _read_front_board 同口径），再失败 board=None
            # 走下方暂停，不逃逸。
            from custom.core.prepare import _read_front_board
            frame, board = _read_front_board(
                game, frame, full=(target == "命定主角"))
        except Exception as exc:
            if "Timeout" not in type(exc).__name__:
                raise
            from custom.core.pause import inspect_pause
            inspect_pause("halo_candidate_rebuild_fail",
                           game=game, shop="halo", stage=stage,
                           target=target, error=repr(exc)[:200])
            return frame
        if board is None:
            from custom.core.pause import inspect_pause
            inspect_pause("halo_candidate_rebuild_fail",
                           game=game, shop="halo", stage=stage,
                           target=target)
            return frame
        # §467 重建读到的棋盘写回 last_board：接收者判定
        # 与后续计数读同一事实，重启接管不丢场上名单。
        game.last_board = board
        frame = game._enter_halo(frame, board)
        if getattr(game, "halo_candidate", None) is None:
            from custom.core.pause import inspect_pause
            inspect_pause("halo_candidate_rebuild_fail",
                           game=game, shop="halo", stage=stage,
                           target=target)
            return frame
    _fated = _fated_recipient(game, target, frame)
    if _fated is not None and _fated[0] in ("missing", "unknown"):
        from custom.core.pause import inspect_pause
        inspect_pause("halo_fated_recipient_" + _fated[0],
                      game=game, shop="halo", stage=stage,
                      target=target, bond=_fated[3])
        return frame
    if _fated is not None:
        frame = _place_fated_recipient(game, frame, _fated,
                                       stage)
        if frame is None:
            from custom.core.pause import inspect_pause
            inspect_pause("halo_fated_recipient_unverified",
                          game=game, shop="halo", stage=stage,
                          target=target, recipient=_fated[0],
                          bond=_fated[3])
            # 暂停恢复后重走本函数再拖，不确认卡面。
            return game._observe()
    elif not direct:
        frame = game._select_halo_target(frame)
    page = getattr(getattr(frame, "page", None), "value",
                   getattr(frame, "page", None))
    if page != "主角光环":
        return frame
    titles = [frame.halo_title(i) for i in (0, 1)]
    present = {normalize_option(t) for t in titles if t}
    if not all(titles) or present != expected \
            or target not in present:
        from custom.core.pause import inspect_pause
        inspect_pause("one_off_override_target_absent",
                       game=game, shop="halo", stage=stage,
                       options=[t for t in titles if t],
                       target=target)
        return frame
    index = [normalize_option(t) for t in titles].index(target)
    selection = getattr(game, "halo_candidate", None)

    def _option(f, attempt):
        if selection is not None and \
                not selection.same_face(f):
            return None
        label = f.halo_title_label(index)
        if label is not None and \
                normalize_option(label.text) == target:
            return label
        return None

    def _confirm(f):
        label = None
        try:
            label = f.find("确认", area=(760, 913, 1152, 987))
        except Exception:
            label = None
        # §405 诊断：确认门不放行时分清确认标签未感知
        # 还是 same_face 否决，log 两路读数不猜。
        try:
            _sf = None if selection is None \
                else bool(selection.same_face(f))
        except Exception as exc:
            _sf = repr(exc)[:120]
        _log("halo_confirm_gate", label is not None,
             shop="halo", stage=stage, target=target,
             confirm_point=(tuple(label.point)
                            if label is not None else None),
             same_face=_sf,
             target_present=_halo_can_confirm(f, selection))
        return tuple(label.point) if label is not None else None

    def _advanced(f):
        p = getattr(getattr(f, "page", None), "value",
                    getattr(f, "page", None))
        if p == "主角光环":
            return False
        if p == "备战":
            try:
                return not f.halo_preview()
            except Exception:
                return True
        return p is not None

    updated = _choose_card_custom(
        game, frame, shop="halo", stage=stage,
        option_fn=_option, confirm_fn=_confirm,
        advanced_fn=_advanced,
        message="主角光环临时点选并确认后未转场",
        can_confirm=lambda f, _: _halo_can_confirm(
            f, selection))
    updated = game._settle_halo_confirmation(updated)
    if _fated is not None:
        # §467 双计记账：接收者羁绊计数翻倍入 state，
        # bond_counts/bond_fill/星徽事实同读（单点 helper）。
        try:
            from custom import hooks as _hooks467
            _hooks467.state.halo_double_bond_recipient = \
                _fated[0]
            _hooks467.state.save(
                _hooks467.MATCH_STATE, stage)
        except Exception:
            pass
    # §236 偏序对无 override id：不消费、登记保留，
    # 未来同集仍自动选；一次性 override 照常消费删除。
    if override.get("id"):
        consumed = consume_one_off_override("halo",
                                            override.get("id"))
        reason = "one_off_override_temporary"
    else:
        consumed = True
        reason = (verdict or {}).get("reason") or "preferred_pair"
    # §375 接收者名入 log：halo_candidate 有名才记，
    # 读不到记 None 明说不猜（§369 接收者未记录欠账）。
    _recipient = _fated[0] if _fated is not None else None
    try:
        _unit = selection.cards[0][0].unit
        if _recipient is None:
            _recipient = getattr(_unit, "name", None)
    except Exception:
        _recipient = None
    if not isinstance(_recipient, str) or not _recipient:
        _recipient = None
    _log("special_shop_one_off_choice", consumed, shop="halo",
         stage=stage, options=titles, chosen=target,
         recipient=_recipient,
         reason=reason,
         override_id=override.get("id"), consumed=consumed)
    if not consumed:
        from custom.core.pause import inspect_pause
        inspect_pause("one_off_override_consume_fail",
                       game=game, shop="halo", stage=stage,
                       options=titles, target=target,
                       override_id=override.get("id"))
    return updated


def _halo_free_refresh_remaining(frame):
    """读「免费刷新还剩N次」横幅；读不到返 None 不猜。"""
    try:
        for label in frame.texts() or []:
            m = re.search(r"免费刷新还剩\s*(\d+)\s*次",
                          str(getattr(label, "text", "") or ""))
            if m:
                return int(m.group(1))
    except Exception:
        pass
    return None


def _halo_refresh_labels(frame):
    """两卡下方「刷新」按钮标签，按 x 排序；exact 文本
    才认（横幅「免费刷新还剩N次」不算按钮）。"""
    labels = []
    try:
        for label in frame.texts() or []:
            if str(getattr(label, "text", "") or "").strip() \
                    == "刷新":
                labels.append(label)
    except Exception:
        return []
    return sorted(labels, key=lambda lb: lb.point[0])


def refresh_halo_one_off(game, frame, verdict):
    """§373/§374 执行一次性免费刷新令（光环刷指定卡）。

    刷新令 options=预期集精确相等才放行；refresh_options
    缺省=两卡全刷（§373），指定时只刷该子集、保留其余
    （§374 逐日保留只刷收割者、用最后 1 次免费刷新）。
    前置全感知：标题集精确相等、refresh_options 非空无
    重复且为预期集子集、免费剩余>=待刷张数、两个「刷
    新」按钮标签 exact 感知；任一不成立 inspect_pause
    留现场不盲点。逐待刷卡点刷新（左后右，≥500ms lag
    由 click_point settle 保证），每点后新鲜帧验证该卡
    标题已换或免费剩余递减、且保留卡标题未变；未验证
    暂停。刷完消费刷新令（id 匹配才删）并 log；消费失
    败 fail-closed 暂停。返新 frame，loop 回光环门重判
    新集（偏序/高偏好自动选、首遇/未定暂停）。"""
    from custom.core.pause import inspect_pause
    override = (verdict or {}).get("override") or {}
    expected = [normalize_option(o)
                for o in override.get("options") or []]
    refresh_targets = [normalize_option(o) for o in
                       override.get("refresh_options")
                       or expected]
    stage = getattr(frame, "stage", None)
    titles = [frame.halo_title(i) for i in (0, 1)]
    present = [normalize_option(t) for t in titles if t]
    remaining = _halo_free_refresh_remaining(frame)
    if len(expected) != 2 or sorted(present) != sorted(expected) \
            or not refresh_targets \
            or len(set(refresh_targets)) != len(refresh_targets) \
            or not set(refresh_targets) <= set(expected) \
            or remaining is None \
            or remaining < len(refresh_targets):
        inspect_pause("special_shop_refresh_unperceived",
                      game=game, shop="halo", stage=stage,
                      options=titles, expected=expected,
                      refresh_options=refresh_targets,
                      remaining=remaining)
        return frame
    before = list(titles)
    for index in (i for i in (0, 1)
                  if present[i] in refresh_targets):
        labels = _halo_refresh_labels(frame)
        title_now = frame.halo_title(index)
        if len(labels) != 2 or normalize_option(title_now) \
                != present[index]:
            inspect_pause("special_shop_refresh_unperceived",
                          game=game, shop="halo", stage=stage,
                          options=[frame.halo_title(i)
                                   for i in (0, 1)],
                          expected=expected, index=index,
                          refresh_labels=len(labels))
            return frame
        remaining_before = _halo_free_refresh_remaining(frame)
        if not _click_custom(tuple(labels[index].point),
                             "halo_refresh_card"):
            inspect_pause("special_shop_refresh_click_fail",
                          game=game, shop="halo", stage=stage,
                          options=before, index=index)
            return frame
        frame = _fresh_frame(game, frame)
        title_after = frame.halo_title(index)
        remaining_after = _halo_free_refresh_remaining(frame)
        changed = bool(title_after) and normalize_option(
            title_after) != present[index]
        decremented = remaining_before is not None and \
            remaining_after is not None and \
            remaining_after == remaining_before - 1
        _log("halo_one_off_refresh_card", changed or decremented,
             stage=stage, index=index, before=before[index],
             after=title_after,
             remaining_before=remaining_before,
             remaining_after=remaining_after)
        kept_ok = all(
            normalize_option(frame.halo_title(i)) == present[i]
            for i in (0, 1) if present[i] not in refresh_targets)
        if not kept_ok:
            inspect_pause("special_shop_refresh_kept_changed",
                          game=game, shop="halo", stage=stage,
                          options=before, index=index,
                          after=[frame.halo_title(i)
                                 for i in (0, 1)],
                          refresh_options=refresh_targets)
            return frame
        if not (changed or decremented):
            inspect_pause("special_shop_refresh_no_advance",
                          game=game, shop="halo", stage=stage,
                          options=before, index=index,
                          after=title_after,
                          remaining_before=remaining_before,
                          remaining_after=remaining_after)
            return frame
    after_titles = [frame.halo_title(i) for i in (0, 1)]
    consumed = True if override.get("id") is None else \
        consume_one_off_override("halo", override.get("id"),
                                 key="one_off_refresh")
    _log("halo_one_off_refresh", consumed, stage=stage,
         options=before, after=after_titles,
         refresh_options=refresh_targets,
         remaining=_halo_free_refresh_remaining(frame),
         override_id=override.get("id"), consumed=consumed)
    if not consumed:
        inspect_pause("special_shop_refresh_consume_fail",
                      game=game, shop="halo", stage=stage,
                      options=before, after=after_titles,
                      override_id=override.get("id"))
    return frame


# §249 星徽秘典按策略需求选（用户 2026-12-18）：不写
# 偏序。profile 主羁绊星徽第一（刷千星选千星商会、
# 刷幻月选幻月游戏），交叉羁绊二选（刷千星幻月二选、
# 刷幻月千星二选），再按羁绊人员互信息判定；都没有
# 瞎选首件并 log reason。星徽->羁绊映射认选项库 bond
# 字段，库外新星徽去「星徽」后缀后须在羁绊库 exact
# 命中才认，不靠名字猜羁绊。
# §250 星徽口径修正（用户 2026-12-18「星徽都是给非
# 成员佩戴后视为成员这种效果的」）：互信息不是数成员
# 重合本身，价值在给非成员佩戴补羁绊计数——当前/目标
# 阵容已有成员数离下一档阈值（bonds.json thresholds）
# 差 1 且有非成员可佩戴候选=佩戴即跨档最值，差 2 次
# 之；已满最高档或无非成员可戴则补计数价值为零。主/
# 交叉二选不变。阿哈不算可佩戴候选（特殊单位）。
EMBLEM_PROFILE_BONDS = {
    "qianxing": ("千星商会", "幻月游戏"),
    "phantom_wish": ("幻月游戏", "千星商会"),
    "phantom_farm": ("幻月游戏", "幻月游戏"),
}


def _emblem_profile_bonds(profile):
    """§462 phantom 秘典需求=注册表当前目标。"""
    if profile == "phantom_farm":
        from custom.core.bond_targets import target_bond
        bond = target_bond()
        return (bond, bond)
    return EMBLEM_PROFILE_BONDS.get(
        profile, EMBLEM_PROFILE_BONDS["qianxing"])


def _emblem_bond_map():
    """星徽名 -> 羁绊名：选项库 bond 字段单一来源。"""
    try:
        lib = json.loads((Path(__file__).resolve().parent.parent
                          / "data" / "emblem_codex_options.json")
                         .read_text(encoding="utf-8"))
        return {name: info.get("bond") for name, info in
                (lib.get("options") or {}).items()
                if isinstance(info, dict) and info.get("bond")}
    except Exception:
        return {}


def _bond_members():
    """羁绊名 -> 成员元组：data/bonds.json 单一来源。"""
    try:
        bonds = json.loads((Path(__file__).resolve().parent.parent
                            / "data" / "bonds.json")
                           .read_text(encoding="utf-8"))["bonds"]
        return {name: tuple(info.get("members") or ())
                for name, info in bonds.items()}
    except Exception:
        return {}


def _bond_thresholds():
    """羁绊名 -> 档位阈值元组：data/bonds.json 单一来源。

    千星商会 thresholds=None（按 3 星成员数计级，特殊
    口径），返空元组，缺口不可算、只靠主/交叉 tier。"""
    try:
        bonds = json.loads((Path(__file__).resolve().parent.parent
                            / "data" / "bonds.json")
                           .read_text(encoding="utf-8"))["bonds"]
        return {name: tuple(info.get("thresholds") or ())
                for name, info in bonds.items()}
    except Exception:
        return {}


# §250 非成员可佩戴候选排除：阿哈特殊单位不戴星徽。
EMBLEM_WEARER_EXCLUDE = frozenset({"星神★阿哈"})


def _emblem_gap(member_count, thresholds):
    """已有成员数离下一档的缺口；已满最高档/无阈值返 None。"""
    for threshold in thresholds or ():
        if member_count < threshold:
            return threshold - member_count
    return None


def score_emblem_options(options, profile, current_names,
                         target_names, bond_members=None,
                         emblem_bonds=None, bond_thresholds=None):
    """纯打分：返 (chosen, reason, detail)。

    detail 逐件记 bond/tier/thresholds/current_hits/
    target_hits/current_gap/target_gap/current_wearers/
    target_wearers/crosses_current/crosses_target/score
    供 log 复算。tier: 2=profile 主羁绊、1=交叉羁绊、
    0=其余。§250 互信息分按非成员佩戴补计数算：当前
    缺口 1 且有非成员可戴=佩戴即跨档 8 分、目标同形
    4 分；缺口 2 当前 2 分、目标 1 分；无可戴非成员
    或已满最高档补计数价值零。同 tier 再比当前成员数、
    目标成员数、选项序。全零瞎选首件
    reason=no_demand_no_overlap_arbitrary。
    """
    options = [str(o) for o in (options or []) if o]
    if not options:
        return None, "no_options", []
    bond_members = _bond_members() if bond_members is None \
        else bond_members
    emblem_bonds = _emblem_bond_map() if emblem_bonds is None \
        else emblem_bonds
    bond_thresholds = _bond_thresholds() \
        if bond_thresholds is None else bond_thresholds
    primary, cross = _emblem_profile_bonds(profile)
    current = set(current_names or ())
    target = set(target_names or ())
    detail = []
    for index, option in enumerate(options):
        bond = emblem_bonds.get(option)
        if bond is None and option.endswith("星徽") \
                and option[:-2] in bond_members:
            bond = option[:-2]
        members = tuple(bond_members.get(bond) or ())
        member_set = set(members)
        thresholds = tuple(bond_thresholds.get(bond) or ())
        current_hits = [m for m in members if m in current]
        target_hits = [m for m in members if m in target]
        current_wearers = sorted(
            n for n in current - member_set
            if n not in EMBLEM_WEARER_EXCLUDE)
        target_wearers = sorted(
            n for n in target - member_set
            if n not in EMBLEM_WEARER_EXCLUDE)
        current_gap = _emblem_gap(len(current_hits), thresholds)
        target_gap = _emblem_gap(len(target_hits), thresholds)
        crosses_current = current_gap == 1 and bool(current_wearers)
        crosses_target = target_gap == 1 and bool(target_wearers)
        tier = 2 if bond == primary else 1 if bond == cross else 0
        score = (8 if crosses_current else
                 2 if current_gap == 2 and current_wearers else 0)
        score += (4 if crosses_target else
                  1 if target_gap == 2 and target_wearers else 0)
        detail.append({
            "option": option, "bond": bond, "tier": tier,
            "members": list(members),
            "thresholds": list(thresholds),
            "current_hits": current_hits,
            "target_hits": target_hits,
            "current_gap": current_gap,
            "target_gap": target_gap,
            "current_wearers": current_wearers,
            "target_wearers": target_wearers,
            "crosses_current": crosses_current,
            "crosses_target": crosses_target,
            "wearer_semantics":
                "non_member_wearer_counts_as_member",
            "score": score,
            "_key": (tier, score, len(current_hits),
                     len(target_hits), -index),
        })
    best = max(detail, key=lambda d: d["_key"])
    for d in detail:
        del d["_key"]
    if best["tier"] == 2:
        reason = "profile_primary_bond"
    elif best["tier"] == 1:
        reason = "profile_cross_bond"
    elif best["score"] > 0:
        reason = "emblem_wearer_bond_gap"
    else:
        return options[0], "no_demand_no_overlap_arbitrary", detail
    return best["option"], reason, detail


def _emblem_current_names(game, stage=None):
    """当前阵容名单：last_board 场上+备战，退 last_snapshot，
    再退 debug_state members_owned；都没有返 ([], none)，
    打分只剩目标重合，不猜名单。"""
    board = getattr(game, "last_board", None)
    if board is not None and getattr(board, "slots", None):
        names = [slot.unit.name for slot in board.slots
                 if getattr(slot, "unit", None)]
        if names:
            return names, "board"
    try:
        from custom import hooks
        snap = getattr(hooks.state, "last_snapshot", None)
    except Exception:
        snap = None
    if isinstance(snap, dict) and snap.get("field") is not None:
        names = [e["name"] for e in snap.get("field") or []
                 if isinstance(e, dict) and e.get("name")]
        names += [n for n in snap.get("bench") or [] if n]
        if names:
            return names, "snapshot"
    try:
        # debug_history 末行同 stage 场上+备战全名单
        # （debug_state members_owned 只有千星成员子集，
        # 会漏花火这类非千星当前阵容，§249 3-7 实锤）。
        hist = (Path(__file__).resolve().parent.parent
                / "data" / "debug_history.jsonl")
        lines = hist.read_text(encoding="utf-8").strip().splitlines()
        if lines:
            row = json.loads(lines[-1])
            if stage is None or row.get("stage") in (None, stage):
                names = [e["name"] for e in
                         (row.get("field") or [])
                         + (row.get("bench") or [])
                         if isinstance(e, dict) and e.get("name")]
                if names:
                    return names, "debug_history"
    except Exception:
        pass
    try:
        debug = json.loads((Path(__file__).resolve().parent.parent
                            / "data" / "debug_state.json")
                           .read_text(encoding="utf-8"))
        if stage is None or debug.get("stage") in (None, stage):
            owned = [n for n in debug.get("members_owned") or []
                     if n]
            if owned:
                return owned, "debug_state"
    except Exception:
        pass
    return [], "none"


def _execute_emblem_choice(game, frame, target, expected):
    """星徽单点执行：每帧复核四卡集精确相等、目标名
    exact 才点卡，确认选择后验标题消失。失败抛原生
    异常 fail-closed。返 (updated_frame, options)。"""
    cards = emblem_codex_cards(frame)
    options = [c["name"] for c in cards or []]
    present = {normalize_option(o) for o in options}
    if not cards or present != expected or target not in present:
        from custom.core.pause import inspect_pause
        inspect_pause("emblem_codex_target_absent",
                       game=game, shop="emblem_codex",
                       stage=getattr(frame, "stage", None),
                       options=options, target=target)
        return frame, options

    def _option(f, attempt):
        now = emblem_codex_cards(f)
        if not now or {normalize_option(c["name"])
                       for c in now} != expected:
            return None
        for card in now:
            if normalize_option(card["name"]) == target:
                return _CardLabel(card["name"], card["point"])
        return None

    def _confirm(f):
        try:
            label = f.find("确认选择",
                           area=(760, 925, 1160, 1000))
        except Exception:
            label = None
        return tuple(label.point) if label is not None else None

    def _advanced(f):
        try:
            from custom.core.title_classify import classify_title
            if classify_title(f).get("title_kind") == \
                    "emblem_codex":
                return False
        except Exception:
            pass
        page = getattr(getattr(f, "page", None), "value",
                       getattr(f, "page", None))
        return page is not None

    updated = _choose_card_custom(
        game, frame, shop="emblem_codex",
        stage=getattr(frame, "stage", None),
        option_fn=_option, confirm_fn=_confirm,
        advanced_fn=_advanced,
        message="星徽秘典点选并确认后未转场")
    return updated, options


def choose_emblem_codex_strategy(game, frame, verdict):
    """§249 星徽秘典按策略需求选：profile 主/交叉羁绊
    > 羁绊人员互信息 > 瞎选首件，不写偏序。

    目标阵容：phantom 读目标 final_roster，其余
    qianxing_elation.FINAL_ROSTER；
    当前阵容 last_board/snapshot/debug_state 退路。
    逐件分数 log emblem_codex_choice 可复算。"""
    stage = getattr(frame, "stage", None)
    cards = emblem_codex_cards(frame)
    options = [c["name"] for c in cards or []]
    if not cards:
        from custom.core.pause import inspect_pause
        inspect_pause("emblem_codex_options_unknown",
                       game=game, shop="emblem_codex",
                       stage=stage, options=options)
        return frame
    from custom.core.mode import elation_profile, phantom_mode
    profile = "phantom_farm" if phantom_mode() else elation_profile()
    current, current_source = _emblem_current_names(game, stage)
    try:
        from custom.strategies.qianxing_elation import (
            FINAL_ROSTER, phantom_final_roster)
        target_roster = (list(phantom_final_roster())
                         if profile == "phantom_farm"
                         else list(FINAL_ROSTER))
    except Exception:
        target_roster = []
    chosen, reason, detail = score_emblem_options(
        options, profile, current, target_roster)
    _log("emblem_codex_choice", True, shop="emblem_codex",
         stage=stage, options=options, chosen=chosen,
         reason=reason, profile=profile,
         wearer_semantics="non_member_wearer_counts_as_member",
         current_names=current, current_source=current_source,
         target_roster=target_roster, scores=detail)
    expected = {normalize_option(o) for o in options}
    updated, _options = _execute_emblem_choice(
        game, frame, normalize_option(chosen), expected)
    return updated


def choose_emblem_codex_one_off(game, frame, verdict):
    """§248 星徽秘典一次性选卡：只点用户指定星徽。

    成功消费 override，不记偏好/偏序。§249 起常规走
    策略需求选，本路保留给用户显式 override。"""
    override = (verdict or {}).get("override") or {}
    target = normalize_option(override.get("option"))
    expected = {normalize_option(o)
                for o in override.get("options") or []}
    stage = getattr(frame, "stage", None)
    updated, options = _execute_emblem_choice(
        game, frame, target, expected)
    if updated is frame:
        return frame
    consumed = consume_one_off_override(
        "emblem_codex", override.get("id"))
    _log("special_shop_one_off_choice", consumed,
         shop="emblem_codex", stage=stage, options=options,
         chosen=target, reason="one_off_override_temporary",
         override_id=override.get("id"), consumed=consumed)
    if not consumed:
        from custom.core.pause import inspect_pause
        inspect_pause("one_off_override_consume_fail",
                       game=game, shop="emblem_codex",
                       stage=stage, options=options,
                       target=target,
                       override_id=override.get("id"))
    return updated


