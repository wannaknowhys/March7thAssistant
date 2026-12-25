"""custom 星徽记账（R6 自 hooks 抽出）：星徽推断 / 佩戴记录 / 获得记账。

状态经参数传入（MatchState），函数体与抽取前逐字一致。
"""

from custom.core.perception import _emblem_templates


def infer_emblem(name, ingredients):
    """由装备名/合成材料推断星徽羁绊；推不出返回 None。"""
    if name and name.endswith("星徽"):
        return name[:-2]
    ings = [i for i in (ingredients or ()) if i]
    if len(ings) == 1 and ings[0] in EMBLEM_FROM_BASE:
        return EMBLEM_FROM_BASE[ings[0]]
    return None


# 基础装备+蓝钻=流派星徽；+红钻=阵营星徽（§435 图鉴8简易公式页
# 批量截图实锤全表，data emblem_recipes）。infer_emblem 分不清钻色，
# 红钻选项会误判为流派，风险已知。
EMBLEM_FROM_BASE = {
    "轮滑鞋": "追击",
    "折叠小刀": "连击",
    "和平手枪": "反击",
    "幸运星": "群攻",
    "生命之花": "召唤",
    "量产型装甲": "持续伤害",
    "以太钻头": "击破",
    "光能电池": "能量",
    "垃圾袋": "欢愉",
}
EMBLEM_FROM_BASE_RED = {
    "轮滑鞋": "奇兽花园",
    "折叠小刀": "仙舟舰队",
    "和平手枪": "幻月游戏",
    "幸运星": "小小巨人",
    "生命之花": "梦境交织",
    "量产型装甲": "星核猎手",
    "以太钻头": "星间旅人",
    "光能电池": "开拓银轨",
}


def worn_count(state, bond):
    """§441 worn 是 {名字:[羁绊]}，计数须展开 list（旧写法
    b==bond 对 list 恒 False，佩戴数恒 0）。"""
    return sum(1 for bs in state.worn.values()
               for b in (bs or ()) if b == bond)


def remove_wear(state, unit_name, bond):
    bs = state.worn.get(unit_name) or []
    if bond in bs:
        bs.remove(bond)
    if not bs:
        state.worn.pop(unit_name, None)


def record_wear(state, unit_name, emblem_bond):
    # 佩戴不重复记账：星徽在获得时已计数，这里只记佩戴关系。
    if unit_name and emblem_bond:
        bs = state.worn.setdefault(unit_name, [])
        # §441 同人同羁绊星徽只记一枚（第二枚不增计数，
        # 旧弱谓词误记账曾致猫两枚自算多 1）。
        if emblem_bond not in bs:
            bs.append(emblem_bond)


def note_emblem_acquired(state, bond, source, stage):
    """记录获得一枚星徽；同 (来源, 节点, 羁绊) 只记一次（选项轮询会重复调用）。"""
    key = (source, stage, bond)
    if key in state.acq_seen:
        return
    state.acq_seen.add(key)
    if bond:
        state.owned_emblems[bond] = state.owned_emblems.get(bond, 0) + 1
        if bond not in _emblem_templates():
            state.pending_template = bond
    else:
        state.owned_unknown += 1
