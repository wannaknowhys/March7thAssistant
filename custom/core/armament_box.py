"""§222/§224 武装箱选件：需要装备的角色缺口最大优先，无命中瞎选。

用户定（2026-12-17）：武装箱做成选择阿哈推荐里缺的，
没有就随便选一个。2026-12-17 live 逐只开启核实：
【简易武装箱】/【阿哈·简易武装箱】均为备战页浮层
四选一（标题在顶部、选项名在卡下、卡面点击选择）；
阿哈详情推荐装备三件（胜利之旗=以太钻头+幸运星、
武器大师=和平手枪+折叠小刀、杀红眼·阿哈版=
生命之环+折叠小刀）+ 次选三件（以太钻头+很硬的甲、
和平手枪+和平手枪、生命之环+生命之环，次选产物名
未逐个点开，不冒充，只登记配方输入）。

选件口径（纯函数 choose_option）：
1. 补齐件：某推荐配方已拥有部分输入、只缺一件且缺件
   在选项里 -> 选缺件（配方按推荐序，当前阿哈已穿
   以太钻头时阿哈箱选幸运星补胜利之旗；普通箱背包有
   幸运星时选以太钻头同理）。
2. 缺件：选项里有推荐配方输入且拥有量不足 -> 按配方序
   选第一个缺的。
3. 没有：随便选第一个选项（确定性取首项，不掷随机，
   log 记 reason=any_first 可复盘）。

拥有量口径由调用方给：阿哈箱只认阿哈已穿/已选记账
（state.aha_equipment，普通背包同名件不是阿哈版，不算）；
普通箱认背包现读简易件。选项身份只认选项名文本与
简易装备表 exact 命中，读不到/新选项走特殊商店门暂停，
不在决策层猜。
"""

import re
from collections import Counter

# (产物名或 None, 输入元组, 档位)；次选产物名未核实记 None。
AHA_RECOMMENDED_RECIPES = (
    ("胜利之旗", ("以太钻头", "幸运星"), "recommended"),
    ("武器大师", ("和平手枪", "折叠小刀"), "recommended"),
    ("杀红眼", ("生命之环", "折叠小刀"), "recommended"),
    (None, ("以太钻头", "很硬的甲"), "secondary"),
    (None, ("和平手枪", "和平手枪"), "secondary"),
    (None, ("生命之环", "生命之环"), "secondary"),
)

SIMPLE_EQUIPMENT = (
    "轮滑鞋", "折叠小刀", "和平手枪", "幸运星",
    "生命之花", "量产型装甲", "以太钻头", "光能电池",
)

# 长名在前：阿哈标题含普通标题子串，先判长名防误判。
BOX_TITLES = {
    "阿哈简易武装箱": "aha_simple",
    "简易武装箱": "simple",
    "阿哈进阶武装箱": "aha_advanced",
    "进阶武装箱": "advanced",
}


def _norm(text):
    return re.sub(r"[\s·•・:：]", "", str(text or ""))


# §224 缺口打分（用户 2026-12-17 定）：需要装备的角色
# 缺的零件优先，按缺口最大的最优先，完全没有命中瞎选。
# 角色集合=棋盘上终局十人（qianxing_elation.FINAL_ROSTER，
# 阿哈不在棋盘单独计）；每人目标 3 件进阶=6 个简易零件，
# gap=2*空槽数；背包简易件是共享池，先按缺口降序扣减
# 最大缺口者（effective_gap），扣完仍>0 的角色才算命中。
# 普通简易件两两可合成（图鉴 36 配方=8 件全配对含双同名），
# 故普通箱任一选项都命中一切 effective_gap>0 的角色，
# 区分只在最大缺口与能否与背包件立即合成；阿哈箱只认
# 阿哈推荐配方缺件（阿哈版件普通角色穿不了、普通件
# 阿哈也用不了，两池不互通）。聚合用 max 不用 sum：
# 一个零件被很多小缺口角色命中不得压过最大缺口角色。
# 打分元组 (命中角色最大 effective_gap, 立即合成补齐,
# 命中角色数, -选项序) 取最大；全无命中选首项
# reason=no_gap_hit_arbitrary（用户拍板瞎选，不暂停）。
EQUIPMENT_SLOTS = 3
PARTS_PER_ADVANCED = 2
_SIMPLE_CACHE = None


def simple_equipment():
    """简易件全集单一来源：装备图鉴 JSON simples。

    §224 前本文件与登记表各抄一份 8 件名单；图鉴更新
    新简易件时两处都要手改、漏一处就首遇暂停。现感知
    认图鉴全集，登记表 known_options 同步为图鉴全集
    （test_224 断言两表相等防漂移）。图鉴读不到退回
    内置元组（与图鉴同源抄录，宁可旧表不空表）。"""
    global _SIMPLE_CACHE
    if _SIMPLE_CACHE is not None:
        return _SIMPLE_CACHE
    try:
        import json
        from pathlib import Path
        path = (Path(__file__).resolve().parent.parent
                / "data" / "currency_wars_equipment.json")
        simples = tuple(json.loads(
            path.read_text(encoding="utf-8"))["simples"])
        if not simples:
            raise ValueError("simples empty")
        _SIMPLE_CACHE = simples
    except Exception:
        _SIMPLE_CACHE = SIMPLE_EQUIPMENT
    return _SIMPLE_CACHE


_ADVANCED_CACHE = None


def advanced_equipment():
    """进阶件全集单一来源：装备图鉴 JSON advanced（§234）。

    2026-12-17 23:45 3-7 进阶武装箱首见：标题 OCR
    kind=armament_box_advanced 确知、选项区原文四件
    （战场进化手册/电磁弹射器/反重力皮靴/武器大师）
    OCR 全对，但 parse 只认简易件表、四件全被过滤成
    options=[] 过门暂停。进阶箱选项认图鉴 advanced
    全集，登记表 known_options=simples+advanced
    （test_234 断言防漂移）。图鉴读不到返空表，
    选项读不到走 unknown 暂停不猜。"""
    global _ADVANCED_CACHE
    if _ADVANCED_CACHE is not None:
        return _ADVANCED_CACHE
    try:
        import json
        from pathlib import Path
        path = (Path(__file__).resolve().parent.parent
                / "data" / "currency_wars_equipment.json")
        advanced = tuple(json.loads(
            path.read_text(encoding="utf-8"))["advanced"])
        if not advanced:
            raise ValueError("advanced empty")
        _ADVANCED_CACHE = advanced
    except Exception:
        _ADVANCED_CACHE = ()
    return _ADVANCED_CACHE


_PRIVILEGE_CACHE = None


def privilege_equipment():
    """特权件全集单一来源：装备图鉴 JSON privilege（§454）。

    2026-12-21 20:06 3-5 特权武装箱首见：title 早已在
    title_classify 登记（特权武装箱->armament_box_privilege，
    ui status 不缺），缺的是本模块 kind 映射与选项名表——
    选项名带「·特权」后缀不在简易表，被过滤成 options=[]
    过门暂停。用户定：按普通装备偏好自动选不暂停，即与
    进阶箱同口径（进阶槽缺口打分）。图鉴里「电磁弹射器
    特权」空格写法归一为「·特权」canonical，OCR 空格/
    无点变体在 parse 时归一命中。"""
    global _PRIVILEGE_CACHE
    if _PRIVILEGE_CACHE is not None:
        return _PRIVILEGE_CACHE
    try:
        import json
        from pathlib import Path
        path = (Path(__file__).resolve().parent.parent
                / "data" / "currency_wars_equipment.json")
        privilege = tuple(
            str(n).replace(" 特权", "·特权")
            for n in json.loads(
                path.read_text(encoding="utf-8"))["privilege"])
        if not privilege:
            raise ValueError("privilege empty")
        _PRIVILEGE_CACHE = privilege
    except Exception:
        _PRIVILEGE_CACHE = ()
    return _PRIVILEGE_CACHE


def _privilege_canonical(name):
    """选项名归一：空格/无点特权后缀 -> canonical ·特权。"""
    name = str(name or "").strip()
    for suffix in (" 特权", "特权"):
        if name.endswith(suffix) and not name.endswith("·特权"):
            return name[:-len(suffix)].rstrip("· ") + "·特权"
    return name


def _aha_gap(owned):
    """阿哈缺口：目标 3 件推荐进阶=6 零件，记账件扣减
    （简易件 1 零件、进阶件 2 零件）。"""
    simples = set(simple_equipment())
    have = sum(1 if name in simples else PARTS_PER_ADVANCED
               for name in (owned or []) if name)
    return max(0, EQUIPMENT_SLOTS * PARTS_PER_ADVANCED - have)


def _aha_missing(owned):
    """阿哈推荐配方还缺的输入件集 + 补齐件->产物映射。"""
    owned_counts = Counter(str(o) for o in (owned or []) if o)
    missing, completes = set(), {}
    for output, inputs, _tier in AHA_RECOMMENDED_RECIPES:
        need = Counter(inputs)
        miss = [n for n, k in need.items()
                if owned_counts.get(n, 0) < k]
        missing.update(miss)
        have_some = any(owned_counts.get(n, 0) > 0 for n in need)
        if have_some and len(miss) == 1:
            completes.setdefault(miss[0], output)
    return missing, completes


def demands_for_box(ctx, inventory, owned, phantom, need=None):
    """§434 武装箱全局材料需求组装（纯函数，调用方同测）。

    detail.diamond 是 gaps.diamond_gap 的 evidence 本体，
    emblem_gap/furnace 直接在其下（§431 误读 evidence.emblem_gap
    恒空，live 箱瞎选装甲实锤）。ctx 未采集（新局 1-1 箱在
    备战帧前）时 phantom 常驻需求：目标档位超出 7 名成员的
    部分须佩戴星徽补（need9 缺 2、need7 缺 0，§455），
    手枪保留 3 把本就是常驻，按该 gap 派生不瞎选。
    """
    if not phantom:
        return []
    from custom.core.emblem_demand import material_demands
    dia = ((ctx or {}).get("detail") or {}).get("diamond") or {}
    gap = dia.get("emblem_gap")
    if gap is None:
        if need is None:
            from custom.core.mode import phantom_need
            need = phantom_need()
        from custom.core.bond_targets import (bond_members,
                                              target_bond)
        gap = max(0, need - len(bond_members(target_bond())))
    if not gap:
        return []
    return material_demands("phantom_farm", gap,
                            list(inventory or []) + list(owned or []),
                            dia.get("furnace"))


def score_options(options, characters, bag, box_kind,
                  aha_owned=None, demands=None):
    """纯打分：返 (chosen, reason, recipe, detail)。

    characters=[{name, equipment}]（普通箱需要装备的
    角色）；bag=背包简易件列表；aha_owned=阿哈记账。
    detail 逐选项记命中角色/缺口分供 log 复算。"""
    options = [str(o) for o in (options or []) if o]
    if not options:
        return None, "no_options", None, []
    bag = [str(b) for b in (bag or []) if b]
    if box_kind in ("aha_advanced", "aha_privilege"):
        # §234 阿哈进阶箱：选项即进阶成品，只认阿哈推荐
        # 产物（胜利之旗/武器大师/杀红眼）缺件命中；
        # 缺口按进阶槽计（3-已记账进阶件数，简易记账件
        # 两件折一槽向下取整不冒充成品）。
        owned_counts = Counter(str(o) for o in (aha_owned or []) if o)
        adv_owned = sum(n for name, n in owned_counts.items()
                        if name in set(advanced_equipment()))
        gap = max(0, EQUIPMENT_SLOTS - adv_owned)
        outputs = [o for o, _i, t in AHA_RECOMMENDED_RECIPES
                   if o and t == "recommended"]
        if box_kind == "aha_privilege":
            # §454 阿哈特权箱：选项是推荐产物的特权版，
            # 基名或特权版任一已记账即不缺。
            missing = {o + "·特权" for o in outputs
                       if owned_counts.get(o, 0) == 0
                       and owned_counts.get(o + "·特权", 0) == 0}
        else:
            missing = {o for o in outputs
                       if owned_counts.get(o, 0) == 0}
        chars = [{"name": "星神★阿哈", "equipment": adv_owned,
                  "gap": gap, "effective_gap": gap}]
        hits_of = lambda opt: ([chars[0]] if gap > 0
                               and opt in missing else [])
        completes_of = lambda opt: False
        recipe_of = lambda opt: opt if opt in missing else None
    elif box_kind == "aha_simple":
        gap = _aha_gap(aha_owned)
        missing, completes = _aha_missing(aha_owned)
        chars = [{"name": "星神★阿哈", "equipment": None,
                  "gap": gap, "effective_gap": gap}]
        hits_of = lambda opt: ([chars[0]] if gap > 0
                               and opt in missing else [])
        completes_of = lambda opt: opt in completes
        recipe_of = lambda opt: completes.get(opt)
    else:
        # §234 普通进阶箱：缺口按进阶槽计（3-已穿件数），
        # 背包进阶件共享池扣减；简易箱仍按零件计。
        # 同缺口同命中时阿哈推荐产物优先（武器大师等
        # 成品对终局十人同样是进阶位，推荐序作 tie-break，
        # 不冒充阿哈版记账）。
        per_slot = 1 if box_kind in ("advanced", "privilege") else PARTS_PER_ADVANCED
        chars = []
        for c in characters or []:
            eq = c.get("equipment")
            eq = 0 if eq is None else max(
                0, min(EQUIPMENT_SLOTS, int(eq)))
            chars.append({"name": c["name"], "equipment": eq,
                          "gap": per_slot
                          * (EQUIPMENT_SLOTS - eq)})
        # 背包共享池先扣最大缺口者（同缺口按传入序=名单序）
        pool = len(bag)
        for c in sorted(chars, key=lambda c: -c["gap"]):
            take = min(pool, c["gap"])
            c["effective_gap"] = c["gap"] - take
            pool -= take
        hits_of = lambda opt: [c for c in chars
                               if c["effective_gap"] > 0]
        completes_of = lambda opt: bool(bag) \
            and box_kind not in ("advanced", "privilege")
        recipe_of = lambda opt: None
    detail, best = [], None
    for idx, opt in enumerate(options):
        hits = hits_of(opt)
        aha_rec = 1 if opt.removesuffix("·特权") in {
            o for o, _i, t in AHA_RECOMMENDED_RECIPES
            if o and t == "recommended"} else 0
        try:
            from custom.core.emblem_demand import demand_rank
        except ImportError:
            demand_rank = lambda o, d: next(
                (-int(x.get("tier", 9)) for x in (d or ())
                 if x.get("name") == o), None)
        _dr = demand_rank(opt, demands)
        # §431 分值：直接材料10>上游9>同名补齐8>fodder7
        # （鞋+鞋=反重力皮靴星核猎手装备，压 fodder 基础件）
        _dv = 0 if _dr is None else 10 + _dr
        if _dr == -2:
            _dv = 7
        score = (max(_dv, 8.5 if opt == "轮滑鞋"
                     and opt in (bag or [])
                     else 8 if opt in (bag or []) else 0),
                 max((c["effective_gap"] for c in hits),
                     default=0),
                 1 if hits and completes_of(opt) else 0,
                 len(hits), aha_rec, -idx)
        detail.append({
            "option": opt, "score": list(score),
            "hits": [{"name": c["name"], "gap": c["gap"],
                      "effective_gap": c["effective_gap"]}
                     for c in hits],
            "completes": bool(hits and completes_of(opt)),
            "aha_recommended": bool(aha_rec),
            "recipe": recipe_of(opt) if hits else None,
            "demand_rank": _dr})
        if (hits or _dr is not None) and (best is None or score > best[0]):
            best = (score, opt, recipe_of(opt))
    if best is None:
        return options[0], "no_gap_hit_arbitrary", None, detail
    return best[1], "gap_priority", best[2], detail


def _needing_characters(game, state, stage=None):
    """需要装备的角色集合：棋盘场上+备战终局十人。

    名单单一来源 qianxing_elation.FINAL_ROSTER（阿哈
    不在棋盘、单独计，剔除）；同名多副本取装备最多
    一张（升星合并后那张才是要穿的）。棋盘未知（接管
    浮层）退回 equip_ledger 账本名单；都没有返空集
    并标 source=none，选件走无命中瞎选不猜名单。"""
    try:
        from custom.strategies.qianxing_elation import (
            AHA_NAMES, final_roster)
        roster = [n for n in final_roster()
                  if n not in AHA_NAMES]
    except Exception:
        roster = ["翡翠", "砂金·戏浪", "爻光", "知更鸟·晴歌",
                  "托帕&账账", "真珠", "火花",
                  "银狼LV.999", "花火"]
    board = getattr(game, "last_board", None)
    if board is not None and getattr(board, "slots", None):
        best = {}
        for slot in board.slots:
            unit = getattr(slot, "unit", None)
            if unit and unit.name in roster:
                eq = getattr(unit, "equipment", 0) or 0
                if unit.name not in best or eq > best[unit.name]:
                    best[unit.name] = eq
        return ([{"name": n, "equipment": best[n]}
                 for n in roster if n in best], "board")
    # §224b 接管浮层 live 实锤：重启接管时 last_board
    # 尚未读、账本 1-1 守卫未恢复，characters=[] 走
    # 瞎选——但棋盘上明明有真珠/托帕。退路依次认
    # last_snapshot（本进程上轮棋盘快照）与
    # debug_state.json（上进程同 stage 快照，
    # members_owned 名单、装备数未知按 0 计缺口偏大
    # 但命中方向对，source 入 log 明示）。
    snap = getattr(state, "last_snapshot", None)
    if isinstance(snap, dict) and snap.get("field") is not None:
        best = {}
        for entry in snap.get("field") or []:
            if isinstance(entry, dict) \
                    and entry.get("name") in roster:
                best[entry["name"]] = entry.get("equipment") or 0
        for name in snap.get("bench") or []:
            if name in roster:
                best.setdefault(name, 0)
        if best:
            return ([{"name": n, "equipment": best[n]}
                     for n in roster if n in best], "snapshot")
    ledger = getattr(state, "equip_ledger", None) or {}
    best = {}
    for entry in ledger.values():
        if isinstance(entry, dict)                 and entry.get("name") in roster:
            eq = len(entry.get("items") or [])
            name = entry["name"]
            if name not in best or eq > best[name]:
                best[name] = eq
    if best:
        return ([{"name": n, "equipment": best[n]}
                 for n in roster if n in best], "ledger")
    try:
        import json
        from pathlib import Path
        debug = json.loads((Path(__file__).resolve().parent.parent
                            / "data" / "debug_state.json")
                           .read_text(encoding="utf-8"))
        if stage is None or debug.get("stage") in (None, stage):
            owned = [n for n in debug.get("members_owned") or []
                     if n in roster]
            if owned:
                return ([{"name": n, "equipment": 0}
                         for n in roster if n in owned],
                        "debug_state")
    except Exception:
        pass
    return [], "none"


def _texts(frame, region):
    try:
        return list(frame.texts(region) or [])
    except Exception:
        return []


def parse_box_overlay(frame):
    """读武装箱选择浮层；不是武装箱返 None。

    标题区顶部中央、选项名在卡下（2026-12-17 截图量测：
    标题 y~60、选项名 y~335、卡面中心 y~240）。选项只认
    简易装备表 exact 名；标题是武装箱但选项读不到时返
    options=[]，调用方按特殊商店门 unknown 暂停，不猜。
    点击点取选项名 x、卡面中心 y=250。
    """
    if frame is None:
        return None
    # §226 标题身份走 title_classify 单一来源（标题区
    # 与原生 CHOICE_TITLE 同区）；简易/阿哈简易两类
    # 映射回本模块 kind，其余武装箱档位标题确知但
    # 选件口径未定性，返 kind=title_kind 交特殊商店
    # 门按新选项/未知暂停，不冒充简易箱选件。
    try:
        from custom.core.title_classify import classify_title
    except ImportError:
        import importlib.util as _ilu
        import pathlib as _pl
        _spec = _ilu.spec_from_file_location(
            "title_classify",
            _pl.Path(__file__).with_name("title_classify.py"))
        _mod = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        classify_title = _mod.classify_title
    title_info = classify_title(frame)
    title_kind = title_info.get("title_kind") or ""
    kind = {"armament_box_simple": "simple",
            "armament_box_aha_simple": "aha_simple",
            "armament_box_advanced": "advanced",
            "armament_box_aha_advanced": "aha_advanced",
            "armament_box_privilege": "privilege",
            "armament_box_aha_privilege": "aha_privilege"}.get(
                title_kind)
    if kind is None and title_kind.startswith("armament_box"):
        kind = title_kind
    title = title_info.get("title_text")
    if kind is None:
        return None
    options = []
    seen = set()
    # §234 选项名表随箱档：进阶箱认图鉴 advanced 全集，
    # 简易箱认 simples；§454 特权箱认 privilege 全集
    # （用户定按普通装备偏好自动选）；完整档口径未定
    # 仍返 options=[] 过门暂停，不冒充。
    name_table = (privilege_equipment()
                  if kind in ("privilege", "aha_privilege")
                  else advanced_equipment()
                  if kind in ("advanced", "aha_advanced")
                  else simple_equipment())
    for lb in _texts(frame, (350, 250, 1750, 450)):
        name = _privilege_canonical(
            str(getattr(lb, "text", "") or "").strip())
        if name in name_table and name not in seen:
            seen.add(name)
            point = getattr(lb, "point", (0, 335))
            options.append((name, (int(point[0]), 250)))
    options.sort(key=lambda item: item[1][0])
    confirm = None
    for lb in _texts(frame, (350, 400, 1750, 1100)):
        if _norm(getattr(lb, "text", "")) == "确认":
            confirm = tuple(lb.point)
            break
    return {"kind": kind, "title": title, "options": options,
            "confirm_point": confirm,
            "title_kind": title_kind,
            "title_source": title_info.get("source")}


def _match_state_path():
    from pathlib import Path
    return (Path(__file__).resolve().parent.parent
            / "data" / "match_state.json")


def _restore_aha_equipment(state, stage):
    """接管局阿哈记账直读恢复：存档 stage 不晚于当前才认。"""
    import json
    try:
        saved = json.loads(
            _match_state_path().read_text(encoding="utf-8"))
        saved_stage = saved.get("stage")
        if saved_stage in (None, "1-1"):
            return []
        if stage and saved_stage > stage:
            return []
        items = saved.get("aha_equipment")
        owned = ([str(n) for n in items if n]
                 if isinstance(items, list) else [])
        if owned:
            state.aha_equipment = list(owned)
        return owned
    except Exception:
        return []


def choose_and_click(game, frame, stage, owned_hint=None):
    """武装箱浮层选件执行单点（prepare 开箱与 choice 路由共用）。

    前置：frame 是武装箱浮层（parse_box_overlay 非 None）。
    过特殊商店门 -> 按拥有量选件 -> 点卡面 -> 浮层消失
    或确认按钮出现（有确认再点确认）-> log 选件证据。
    阿哈箱选件记入 state.aha_equipment。返新 frame。
    """
    from custom.core.execute import TapPlan, execute_tap
    from custom.core import coin_actions as _ca
    box = parse_box_overlay(frame)
    if box is None:
        return frame
    # §224 选项感知退避：2026-12-17 03:30:56 1-1 简易
    # 武装箱标题读到、四选项名一格没读到（options=[]）
    # 直接过门暂停；截图四件清晰、登记表与简易件表都含
    # 本次四件，不是未登记，是入口过渡帧 OCR 未 settle。
    # 同 §208 口径先 park+2/4 秒新鲜帧整表重读，耗尽才
    # 过门按 options unknown 暂停；重读 log 带选项区原文
    # 留证，下次可判 OCR 读成什么。
    if not box["options"]:
        try:
            from custom.core import pointer as _pointer
            _pointer.park(game, stage,
                          reason="armament_box_options_unknown")
        except Exception:
            pass
        for wait_s in (2, 4):
            raw = [str(getattr(lb, "text", "") or "")
                   for lb in _texts(frame, (350, 250, 1750, 450))]
            _ca._log("armament_box_options", False,
                     reason="options_unknown_retry",
                     wait_s=wait_s, stage=stage,
                     box_kind=box["kind"], raw_texts=raw)
            fresh = _ca._fresh_frame(game, wait_s)
            if fresh is None:
                continue
            frame = fresh
            retry_box = parse_box_overlay(frame)
            if retry_box is not None and retry_box["options"]:
                box = retry_box
                _ca._log("armament_box_options", True,
                         reason="options_unknown_healed",
                         wait_s=wait_s, stage=stage,
                         box_kind=box["kind"],
                         options=[n for n, _ in box["options"]])
                break
            if retry_box is not None:
                box = retry_box
    options = [name for name, _pt in box["options"]]
    from custom.core.special_shop import gate_special_shop
    gate_special_shop(game, frame, "armament_box",
                      options=options or None)
    # 拥有量：阿哈箱只认阿哈记账（普通背包同名件不是
    # 阿哈版）；普通箱认背包现读简易件，读不到退回
    # state.coin_inventory 上轮现读，不猜。
    from custom import hooks as _hooks
    state = _hooks.state
    if box["kind"] in ("aha_simple", "aha_advanced", "aha_privilege"):
        owned = list(getattr(state, "aha_equipment", []) or [])
        if not owned:
            # §222b choice 路由选件在 snapshot_board/restore
            # 之前，接管局记账还没进内存：按 stage 守卫直读
            # match_state 恢复（live owned=[] 选重复件实锤）。
            owned = _restore_aha_equipment(state, stage)
    else:
        want_kind = ("advanced"
                     if box["kind"] in ("advanced", "privilege")
                     else "simple")
        # §454 特权件背包 kind 并入 advanced，池子同计。
        want_table = (set(advanced_equipment())
                      | set(privilege_equipment())
                      if want_kind == "advanced"
                      else set(simple_equipment()))
        owned = [n for n in (owned_hint or [])
                 if n in want_table]
        if not owned:
            owned = [name for _pt, name, kind
                     in _ca.inventory_kinds(frame)
                     if name and kind == want_kind]
        if not owned:
            owned = [name for name, kind
                     in (getattr(state, "coin_inventory", [])
                         or [])
                     if name and kind == want_kind]
    # §224 缺口打分选件：普通箱按棋盘终局十人缺口、
    # 背包简易件扣减；阿哈箱按阿哈推荐缺口。无命中
    # 瞎选首项（用户拍板），逐选项打分入 log 复算。
    characters, char_source = _needing_characters(game, state, stage)
    # §431 全局材料需求：需求星徽合成材料提升，武装箱随便
    # 选择先读全局需求（手枪/钻/基础件），不瞎选首项。
    _demands = []
    try:
        from custom.core.mode import phantom_mode
        _ctx = getattr(game, "_emblem_needed_context", None) or {}
        _inv = [n for n, _k in
                (getattr(state, "coin_inventory", []) or []) if n]
        _demands = demands_for_box(_ctx, _inv, owned,
                                   phantom_mode())
    except Exception:
        _demands = []
    chosen, reason, recipe, score_detail = score_options(
        options, characters,
        owned if box["kind"] not in ("aha_simple", "aha_advanced",
                                      "aha_privilege") else [],
        box["kind"],
        aha_owned=owned if box["kind"] in (
            "aha_simple", "aha_advanced",
            "aha_privilege") else None,
        demands=_demands)
    if chosen is None:
        from custom.core.pause import inspect_pause
        inspect_pause("armament_box_options_unknown",
                       game=game, stage=stage,
                       box_kind=box["kind"], title=box["title"])
        return frame
    chosen_point = dict(box["options"])[chosen]

    def _chosen_done(f):
        overlay = parse_box_overlay(f)
        return overlay is None or bool(
            overlay.get("confirm_point"))

    # §226 同一视图只认标题 kind：stage 读数跳变
    # （入口 None、轮询 1-9）不代表浮层换了，原生
    # action_context 含 stage 曾使选件 sent=0 超时。
    from custom.core.title_classify import same_title_kind
    _title_kind = box.get("title_kind")
    frame, _receipt = execute_tap(
        game, frame, TapPlan(chosen_point, "armament_box_choose"),
        _chosen_done, "武装箱选件",
        same_view=lambda f: same_title_kind(f, _title_kind))
    overlay = parse_box_overlay(frame)
    if overlay is not None and overlay.get("confirm_point"):
        frame, _receipt = execute_tap(
            game, frame,
            TapPlan(tuple(overlay["confirm_point"]),
                    "armament_box_confirm"),
            lambda f: parse_box_overlay(f) is None,
            "武装箱确认",
            same_view=lambda f: same_title_kind(
                f, overlay.get("title_kind")))
    if box["kind"] in ("aha_simple", "aha_advanced", "aha_privilege"):
        state.aha_equipment = list(
            getattr(state, "aha_equipment", []) or []) + [chosen]
        try:
            state.save(_match_state_path(), stage)
        except Exception:
            pass
    _ca._log("armament_box_choice", True, stage=stage,
             box_kind=box["kind"], title=box["title"],
             title_kind=box.get("title_kind"),
             title_source=box.get("title_source"),
             options=options, owned=owned, chosen=chosen,
             reason=reason, recipe=recipe,
             characters=characters, char_source=char_source,
             scores=score_detail)
    return frame
