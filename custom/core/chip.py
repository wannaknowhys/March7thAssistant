"""§217 破解芯片佩戴感知与等级状态（单点）。

实锤（2026-12-16 20:31）：芯片占银狼LV.999 卡左上角特殊
图标位，不占卡下普通装备条；card_equipment 对 LV.1/LV.2
都读 0。§213 意图以普通装备<3 为门、后置要求装备数+1，
芯片实际穿上（背包 7→6、图标上身）仍判 intent_contract_fail。

本模块是芯片事实的唯一口径：
- 佩戴与否：卡左上角图标模板匹配（assets/hack_chip_icon.png，
  2026-12-16 20:31 LV.2 暂停截图 front1 中心 (888,405) 裁
  (829,341)-(851,363) 内缩4px；LV.1 截图同区相关 0.94，图标不分
  等级）。分数三态：>=0.80 确知佩戴，<=0.50 确知未佩戴，
  中间 unknown 不猜（消费点 fail-closed）。
- 等级：图标不分级，等级是记账事实——穿戴成功时由背包
  芯片名定级写 state.silver_wolf_chip_level 并落盘
  match_state；感知只对账佩戴布尔：图标确知不在而记账
  >0 = 记账失效（卖卡/升星丢芯片等），等级清零并 log；
  图标确知在而等级未知（接管无存档）保持 None=unknown，
  不编造等级，意图层据此决定（LV.3 可穿、LV.1/2 pause）。
"""

from pathlib import Path

SILVER_WOLF = "银狼LV.999"
HACK_CHIPS = ("破解芯片LV.1", "破解芯片LV.2", "破解芯片LV.3")
# §227 数据拷贝仪同为控制台特殊件（选后进背包 kind=other，
# 04:55 live 点读实锤），专穿 999 特殊位；图标与芯片不同，
# 佩戴验证认背包消失+记账，不冒充芯片图标模板。
DATA_COPIERS = ("数据拷贝仪LV.1", "数据拷贝仪LV.2", "数据拷贝仪LV.3")
# §228 炫酷墨镜同为控制台特殊件；用户 LV.2 本次选它，
# 不改控制台 preferred（仍破解芯片）。
SUNGLASSES = ("炫酷墨镜LV.1", "炫酷墨镜LV.2", "炫酷墨镜LV.3")
# §244 扑满病毒同为控制台特殊件（图鉴 misc，选后进背包
# 拖给 999；无 LV 后缀，扑满病毒+ 为强化形态 rank2）。
VIRUSES = ("扑满病毒", "扑满病毒+")
# §313 病毒防火墙从未真正选成功（§292 原生误选芯片），
# outcome 未知：可能即时生效、也可能进背包拖给 999。
# 先登记进特殊件集，背包出现即 uncertain 暂停学 outcome，
# 不许因不在组里被意图层当不存在静默容忍。
FIREWALLS = ("病毒防火墙", "病毒防火墙LV.1",
             "病毒防火墙LV.2", "病毒防火墙LV.3")
SPECIAL_ITEMS = (HACK_CHIPS + DATA_COPIERS + SUNGLASSES
                 + VIRUSES + FIREWALLS)
CHIP_LEVELS = {name: i + 1 for i, name in enumerate(HACK_CHIPS)}
COPIER_LEVELS = {name: i + 1 for i, name in enumerate(DATA_COPIERS)}
SUNGLASSES_LEVELS = {name: i + 1 for i, name in enumerate(SUNGLASSES)}
VIRUS_LEVELS = {name: i + 1 for i, name in enumerate(VIRUSES)}
FIREWALL_LEVELS = {"病毒防火墙": 1, "病毒防火墙LV.1": 1,
                   "病毒防火墙LV.2": 2, "病毒防火墙LV.3": 3}
TEMPLATE = Path("custom/assets/hack_chip_icon.png")
# 图标相对卡中心偏移（front/back 场上卡同尺寸）：模板
# 22x22，期望左上角 (-59,-64)，搜索窗放宽 ±9px 容动画/
# 透视抖动；bench 卡更小、图标缩放无样本，不读 bench。
_ICON_DX, _ICON_DY = -59, -64
_SEARCH = 9
WORN_SCORE = 0.80
ABSENT_SCORE = 0.50

_template = None
_template_missing_logged = False


def chip_level(name):
    """芯片名 -> 等级 1-3；非芯片返 None。"""
    return CHIP_LEVELS.get(name)


def copier_level(name):
    """数据拷贝仪名 -> 等级 1-3；非拷贝仪返 None。"""
    return COPIER_LEVELS.get(name)


def sunglasses_level(name):
    """炫酷墨镜名 -> 等级 1-3；非墨镜返 None。"""
    return SUNGLASSES_LEVELS.get(name)


def virus_level(name):
    """扑满病毒名 -> rank 1（原版）/2（+）；非病毒返 None。"""
    return VIRUS_LEVELS.get(name)


def firewall_level(name):
    """病毒防火墙名 -> 等级 1-3；非防火墙返 None。"""
    return FIREWALL_LEVELS.get(name)


def special_kind(name):
    if name in CHIP_LEVELS:
        return "chip"
    if name in COPIER_LEVELS:
        return "copier"
    if name in SUNGLASSES_LEVELS:
        return "sunglasses"
    if name in VIRUS_LEVELS:
        return "virus"
    if name in FIREWALL_LEVELS:
        return "firewall"
    return None


def _load_template():
    global _template, _template_missing_logged
    if _template is not None:
        return _template
    try:
        import numpy as np

        if not TEMPLATE.exists():
            if not _template_missing_logged:
                _template_missing_logged = True
                _log("chip_template_missing", False,
                     path=str(TEMPLATE))
            return None
        try:
            import cv2

            tpl = cv2.imdecode(
                np.fromfile(TEMPLATE, dtype=np.uint8),
                cv2.IMREAD_COLOR)
            if tpl is None:
                return None
            _template = tpl[:, :, ::-1]  # BGR -> RGB
        except ImportError:
            from PIL import Image

            _template = np.array(
                Image.open(TEMPLATE).convert("RGB"))
        return _template
    except Exception as exc:
        _log("chip_perception_unknown", False,
             source="template", error=repr(exc)[:160])
        return None


def _ncc_best(area, tpl):
    """numpy 归一化互相关最大值（不依赖 cv2；搜索窗小，
    逐移位算相关，口径同 TM_CCOEFF_NORMED）。"""
    import numpy as np

    a = np.asarray(area, dtype=np.float64)
    t = np.asarray(tpl, dtype=np.float64)
    th, tw = t.shape[:2]
    if a.shape[0] < th or a.shape[1] < tw:
        return None
    t0 = t - t.mean()
    t_norm = float(np.sqrt((t0 * t0).sum()))
    if t_norm == 0:
        return None
    best = -1.0
    for dy in range(a.shape[0] - th + 1):
        for dx in range(a.shape[1] - tw + 1):
            patch = a[dy:dy + th, dx:dx + tw]
            p0 = patch - patch.mean()
            denom = float(np.sqrt((p0 * p0).sum())) * t_norm
            if denom == 0:
                continue
            score = float((p0 * t0).sum() / denom)
            if score > best:
                best = score
    return best


def _log(action, ok, **detail):
    try:
        from custom.core import coin_actions as _ca

        _ca._log(action, ok, **detail)
    except Exception:
        pass


def icon_score(frame, slot):
    """999 场上卡左上角芯片图标模板分数；读不到返 None。

    只认 front/back（bench 图标缩放无样本）；slot 无 point
    或 frame 无 crop 返 None=unknown，不冒充未佩戴。
    """
    if slot is None or getattr(slot, "zone", None) not in (
            "front", "back"):
        return None
    point = getattr(slot, "point", None)
    if not point or not hasattr(frame, "crop"):
        return None
    tpl = _load_template()
    if tpl is None:
        return None
    try:
        x, y = int(point[0]), int(point[1])
        x0 = x + _ICON_DX - _SEARCH
        y0 = y + _ICON_DY - _SEARCH
        area = frame.crop((x0, y0, x0 + tpl.shape[1] + 2 * _SEARCH,
                           y0 + tpl.shape[0] + 2 * _SEARCH))
        if area is None or area.shape[0] < tpl.shape[0] \
                or area.shape[1] < tpl.shape[1]:
            return None
        return _ncc_best(area, tpl)
    except Exception as exc:
        _log("chip_perception_unknown", False,
             source="icon_score", error=repr(exc)[:160])
        return None


def worn_reading(score):
    """分数 -> True 佩戴 / False 未佩戴 / None unknown。"""
    if score is None:
        return None
    if score >= WORN_SCORE:
        return True
    if score <= ABSENT_SCORE:
        return False
    return None


def read_worn(frame, slot):
    """(worn 三态, score) 一次读清。"""
    score = icon_score(frame, slot)
    return worn_reading(score), score


def equip_evidence(worn, bag_before, bag_after,
                   item_before, item_after):
    """§237 芯片佩戴效果谓词（单点纯函数）。

    2026-12-18 01:16 LV.1 实锤：拖前点名与目标双核对、
    背包 6->5、该芯片 1->0、截图图标已上身，但图标
    NCC 0.773 落 unknown 带（模板源自 LV.2），旧谓词
    只认图标确知 True 把成功判 contract_fail。效果证据
    改为：该芯片恰减 1 且背包恰减 1（更换时旧件回包
    背包不变）且图标不确知不在（worn is not False），
    即佩戴确知，等级由调用方按拖前芯片名记账；或图标
    确知佩戴且背包总数减少（件名计数不可用时）。图标
    确知不在时背包消失不认（可能丢弃/误拖他处），
    件数不恰减不认，背包不稳定帧由调用方退避重读。
    """
    if worn is False:
        return False
    if item_before is not None and item_after is not None \
            and bag_before is not None and bag_after is not None:
        return (item_after == item_before - 1
                and bag_after in (bag_before - 1, bag_before))
    return (worn is True
            and bag_before is not None and bag_after is not None
            and bag_after < bag_before)


def find_silver_wolf(board):
    """board 里 999 槽位（场上优先）；无返 None。"""
    bench = None
    for slot in getattr(board, "slots", ()) or ():
        unit = getattr(slot, "unit", None)
        if not unit or unit.name != SILVER_WOLF:
            continue
        if slot.zone in ("front", "back"):
            return slot
        bench = bench or slot
    return bench


def reconcile_state(state, worn, score=None, stage=None):
    """感知佩戴布尔对账记账等级，返回状态 dict。

    - worn False：等级确知 0（记账 >0 说明芯片已不在，
      log chip_level_cleared，不保留陈旧等级冒充事实）。
    - worn True：等级保留记账值（None=unknown 不编造）。
    - worn None：什么都不改，unknown 不覆盖已有证据。
    """
    level = getattr(state, "silver_wolf_chip_level", None) \
        if state is not None else None
    if state is not None:
        state.silver_wolf_chip_worn = worn
        state.silver_wolf_chip_score = score
        if worn is False:
            if level:
                _log("chip_level_cleared", True, stage=stage,
                     level_before=level, score=score)
            state.silver_wolf_chip_level = 0
            level = 0
    return {"worn": worn, "level": level, "score": score}


def perceive_chip(frame, board, state):
    """感知入口：读 999 图标并对账 state，返回状态 dict。

    999 不在场上（备战/未拥有）时图标不可读：worn=None
    unknown，记账等级保留（芯片随卡走，备战不丢）。
    """
    slot = find_silver_wolf(board)
    if state is not None:
        state.silver_wolf_chip_slot = (
            slot.zone + str(slot.index)) if slot else None
    if slot is None or slot.zone not in ("front", "back"):
        return reconcile_state(
            state, None, None,
            stage=getattr(board, "stage", None)) | {
                "slot": (slot.zone + str(slot.index)) if slot else None}
    worn, score = read_worn(frame, slot)
    out = reconcile_state(state, worn, score,
                          stage=getattr(board, "stage", None))
    out["slot"] = slot.zone + str(slot.index)
    return out


def note_equipped(state, chip_name, stage=None, returned=()):
    """穿戴成功记账三类特殊件。

    各类 level 是该类最近佩戴等级；silver_wolf_special_kind
    是当前佩戴件类别，避免同时声称多件都是当前佩戴。
    returned 是拖后背包新出现的特殊件名（更换时旧件回包
    的实测证据）：出现哪类就清哪类 level。无 returned 时
    旧件可能消失或并存，证据不足不擅自清旧账，只更新
    当前类别。"""
    kind = special_kind(chip_name)
    level = {"chip": chip_level, "copier": copier_level,
             "sunglasses": sunglasses_level,
             "virus": virus_level}.get(
                 kind, lambda _n: None)(chip_name)
    if state is not None and kind is not None:
        setattr(state, f"silver_wolf_{kind}_level", level)
        state.silver_wolf_special_kind = kind
        state.silver_wolf_special_level_verified = True
        if kind == "chip":
            state.silver_wolf_chip_worn = True
        for old_name in returned or ():
            old_kind = special_kind(old_name)
            if old_kind and old_kind != kind:
                setattr(state, f"silver_wolf_{old_kind}_level", 0)
    _log(f"{kind}_level_recorded" if kind else "special_level_recorded",
         True, stage=stage, chip=chip_name, level=level,
         returned=list(returned or ()))
    return level
