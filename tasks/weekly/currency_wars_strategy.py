"""货币战争 S2 的战前决策。所有输入都来自当前已观察到的对局状态。"""

from dataclasses import dataclass, replace
from typing import Literal

PROMOTION_CAP_DIFFICULTY = "promotion_cap"
HIGH_ANAXA = "s2_anaxa_high"
CUSTOM_BOND = "custom_bond"
_CUSTOM_ACTIVE = False


def set_custom_active(active: bool) -> None:
    """custom 羁绊收集策略开关（由 currency_wars.start 设置）。"""
    global _CUSTOM_ACTIVE
    _CUSTOM_ACTIVE = bool(active)

CORE = "那刻夏"
BACK_LEAD = "刻律德菈"
EVERNIGHT = "长夜月"
# 只校验已核对的固定价格。其它角色和可变价格以当前商店的显示为准。
COSTS = {CORE: 1, "刻律德菈": 1, "火花": 1, "瓦尔特": 1, "灵砂": 1,
         "花火": 2, "星期日": 2, "白露": 2, "知更鸟": 2, "飞霄": 3,
         "寒鸦": 4, "流萤": 2, "希露瓦": 4}
HEALERS = frozenset(("白露", "藿藿", "风堇", "罗刹", "灵砂", "加拉赫", "娜塔莎", "玲可", EVERNIGHT))
SUSTAIN = HEALERS | {"符玄", "砂金", "杰帕德"}
HIGH_HEALERS = HEALERS | {"真珠"}
HIGH_SUSTAIN = SUSTAIN | HIGH_HEALERS | {"丹恒·腾荒"}
# 这些对象的站位或拖放机制有额外规则。
# §191（2026-12-16 用户令）：白厄/丹恒·饮月移出 SPECIAL，按普通
# 商店角色可卖/可移/可装备（custom bond_farm/move_rules 同改）。
SPECIAL = frozenset(("星神★阿哈", "星神☆阿哈", "佩佩", "姵姵", "叽米"))
Zone = Literal["front", "back", "bench"]
Point = tuple[int, int]


@dataclass(frozen=True)
class Lineup:
    core: str
    front: tuple[str, ...]
    back: tuple[str, ...]
    stars: tuple[tuple[str, int], ...]
    compatible_front: frozenset[str]
    dot: frozenset[str] = frozenset()
    # 遇到就选的主角光环，不为找它额外刷新。
    halos: tuple[str, ...] = ()
    # 最早开始买经验的节点（位面, 节点）。
    level_from: tuple[int, int] = (1, 1)
    # 人口等级到这里才为三星目标继续收同名卡。None 时按位面判断。
    three_star_level: int | None = None
    # 停搜条件：核心二星在场、settle_with 的角色都在场、combo 里至少 combo_goal 人在场。
    # combo_goal 为 0 时不按停搜判断，刷新照旧按星级目标找牌。
    settle_with: tuple[str, ...] = ()
    combo: frozenset[str] = frozenset()
    combo_goal: int = 0
    # 关键辅助：还没有时见到就买，满编也不因候补多而暂缓；停搜后只为找它们刷新。
    key_supports: tuple[str, ...] = ()
    # 星徽秘典里先于通用顺序挑选的星徽。
    emblems: tuple[str, ...] = ()
    # 梦境交织共舞优先指定的角色。
    dancers: tuple[str, ...] = ()

    @property
    def preferences(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys((self.core, *(name for name, _ in self.stars), *self.front, *self.back)))


COMBO_SUPPORT = ("刻律德菈", "白露", "寒鸦", "星期日")
# 按《货币战争 S2 梦境那刻夏攻略》：那刻夏、刻律德菈、星期日、白露、花火五人口过渡，九人口为前台那刻夏、花火、
# 知更鸟、昔涟，后台刻律德菈、寒鸦、星期日、风堇、千冶·刃，更多人口再补缇宝、不死途。白露在换上寒鸦、风堇时退场，
# 部署时仍保持四连击。1-4 前不买经验；主角光环遇到「逐日」就选。
# 开局只为二星那刻夏、花火和四连击刷新；三者到位后停搜升级，只在新开人口位时找还没有的关键辅助。
# 核心迟迟没来时少刷：一张都没有时每节点最多刷两次；第二位面起一星那刻夏在场也算停搜，同名卡见到照买。
# 追三星排在上人口和补关键辅助之后：九级前那刻夏和刻律德菈只做到二星，九级起也只在离三星差两张以内时为它刷新，
# 同名卡见到照买；白露、缇宝不设追星目标。
ANAXA_FRONT = (CORE, "花火", "知更鸟", "昔涟", "星期日")
ANAXA_BACK = (BACK_LEAD, "寒鸦", "星期日", "风堇", "千冶·刃", "白露", "缇宝", "不死途")
LINEUPS = {
    HIGH_ANAXA: Lineup(CORE, ANAXA_FRONT, ANAXA_BACK,
                      ((CORE, 3), (BACK_LEAD, 3), ("星期日", 2), ("寒鸦", 2), ("花火", 2)),
                      frozenset(("花火", "知更鸟", "昔涟", "星期日")),
                      halos=("逐日",), level_from=(1, 4), three_star_level=9, emblems=("梦境交织星徽",),
                      dancers=(CORE, "花火"), settle_with=("花火",), combo=frozenset((CORE, *COMBO_SUPPORT)),
                      combo_goal=4, key_supports=("昔涟", "知更鸟", "寒鸦", "风堇", "千冶·刃")),
}
LINEUPS[CUSTOM_BOND] = LINEUPS[HIGH_ANAXA]


def resolve_strategy(value: str) -> str:
    # §101 第三块：legacy/default/high 阵容全删，路由回退不可能；
    # 配置只认 CUSTOM_BOND，其余 fail-closed 报错停机。
    if value == CUSTOM_BOND:
        return value
    raise ValueError("货币战争策略配置无效。请将 currencywars_strategy 设为 custom_bond。")


@dataclass(frozen=True)
class Unit:
    name: str
    front: bool
    back: bool
    stars: int | None = None
    output: bool = False
    equipment: int | None = None
    has_halo: bool = False
    cost: int | None = None

    @property
    def is_output(self) -> bool:
        return self.name == CORE or self.output


@dataclass(frozen=True)
class Slot:
    zone: Zone
    index: int
    point: Point
    occupied: bool
    unit: Unit | None = None
    blocked: bool = False


Move = tuple[Slot, Slot]


@dataclass(frozen=True)
class Offer:
    name: str
    cost: int | None  # §84-5 读不到报价显式 None，不再 cost=0 假商品
    point: Point
    column: int
    front: bool = False
    back: bool | None = None
    stars: int = 1
    conflict: str | None = None  # §84-5 名字/报价证据冲突说明
    border: int | None = None  # §85 边框色档证据
    portrait_name: str | None = None  # §85 头像模板证据


@dataclass(frozen=True)
class Board:
    stage: str
    gold: int | None
    hp: int | None
    used: int
    capacity: int
    level: int | None
    exp: tuple[int, int] | None
    slots: tuple[Slot, ...]
    lineup: Lineup | None = None
    final_node: str | None = None

    @property
    def core(self) -> str:
        return self.lineup.core if self.lineup else CORE

    @property
    def healers(self):
        return HIGH_HEALERS if self.lineup else HEALERS

    @property
    def sustain(self):
        return HIGH_SUSTAIN if self.lineup else SUSTAIN

    @property
    def units(self) -> tuple[Unit, ...]:
        return tuple(slot.unit for slot in self.slots if slot.unit is not None)

    @property
    def field(self) -> tuple[Slot, ...]:
        return tuple(slot for slot in self.slots if slot.zone != "bench" and slot.occupied)

    @property
    def core_ready(self) -> bool:
        return any(slot.zone == "front" and slot.unit and slot.unit.name == self.core
                   and (slot.unit.stars or 0) >= 2 for slot in self.field)

    @property
    def core_upgraded(self) -> bool:
        return any(slot.unit and not slot.blocked and slot.unit.name == self.core
                   and (slot.unit.stars or 0) >= 2 for slot in self.slots)

    @property
    def front_count(self) -> int:
        return sum(slot.occupied for slot in self.slots if slot.zone == "front")

    @property
    def front_output_count(self) -> int:
        return sum(slot.zone == "front" and slot.unit is not None and (slot.unit.is_output or slot.unit.name == self.core)
                   for slot in self.field)

    @property
    def empty_bench(self) -> tuple[Slot, ...]:
        return tuple(slot for slot in self.slots if slot.zone == "bench" and not slot.occupied and not slot.blocked)

    @property
    def has_bench_space(self) -> bool:
        return bool(self.empty_bench)


def slot_priority(board: Board, unit: Unit, zone: Zone) -> int:
    lineup = board.lineup
    if lineup is None:
        # 默认策略的棋盘按卡位命名，只比较星级。
        return 10 + 5 * (unit.stars or 1)
    if unit.name == lineup.core:
        if lineup.core == "希露瓦" and (unit.stars or 0) < 2:
            return 124 if zone == "front" else 0
        return 155 if zone == "front" else 0
    preferred = lineup.front if zone == "front" else lineup.back
    quality = 16 * ((unit.stars or 1) - 1)
    if unit.name in preferred:
        base = 96 - 5 * preferred.index(unit.name)
    elif unit.name in board.sustain:
        base = 62
    else:
        base = 26 if zone == "front" and unit.is_output else 20
    if zone == "back" and unit.name in lineup.dot and unit.name in preferred:
        base += 12
    if zone == "back" and unit.name == "星期日" and lineup.core == CORE:
        base += 8
    return base + quality + 4 * (unit.equipment or 0)


def _can_use_zone(unit: Unit, zone: Zone, core=CORE) -> bool:
    if zone == "front":
        return unit.front
    return zone == "back" and unit.back and unit.name != core


def _prefers_back(board: Board, name: str) -> bool:
    return board.core == CORE and name == EVERNIGHT


def _can_deploy_to(board: Board, unit: Unit, zone: Zone) -> bool:
    # 策略偏好只用于自动布阵。物理站位仍由游戏标记和 can_move 复核。
    return _can_use_zone(unit, zone, board.core) and (zone != "front" or not _prefers_back(board, unit.name))


def _empty(slot: Slot) -> Slot:
    return replace(slot, occupied=False, unit=None)


def deployment(board: Board, *, overflow=False) -> tuple[Move, ...]:
    # override 第 1 步 A6（2026-11-27）：原生 _deployment_orig 已删，
    # 不再回退。custom 全程经 bond_farm（→ qianxing_coin）。
    # _front_lead_moves / _back_lead_moves 随 _deployment_orig 一起删
    # （仅它调）；overflow/终局均由 custom 段覆盖，无移动时返回 ()。
    # events 仍由本层回填 _log_deploy（与 wrapper 成功路径行为一致）。
    from custom.core.logging import _log_deploy
    from custom.strategies import bond_farm

    _events = []
    _moves = bond_farm.deployment(board, overflow=overflow, events=_events)
    for _kind, _board, _event, _extra in _events:
        _log_deploy(_board, _event, _extra)
    return _moves


def shop_purchase(board: Board, offers: tuple[Offer, ...], *, experience_price: int | None = None,
                  skipped: dict[Offer, str] | None = None) -> Offer | None:
    # override 第 1 步 A4（2026-11-27）：原生 _shop_purchase_orig 已删，
    # 不再回退。custom 全程经 bond_farm（→ qianxing_coin）。
    # §101 第三块：原生 _high_purchase/_high_refresh 簇已删。
    from custom.strategies import bond_farm

    return bond_farm.shop_purchase(board, offers, experience_price=experience_price, skipped=skipped)


def should_refresh(board: Board, price: int, refreshes: int, *, experience_price=None) -> bool:
    # override 第 1 步 A3（2026-11-27）：原生 _should_refresh_orig 已删，
    # 不再回退。custom 全程经 bond_farm（→ qianxing_coin）。
    # events 仍由本层回填 _log_shop（与 wrapper 成功路径行为一致）。
    from custom.core.logging import _log_shop
    from custom.strategies import bond_farm

    _events = []
    _result = bond_farm.should_refresh(board, price, refreshes, experience_price=experience_price, events=_events)
    for _kind, _board, _event, _extra in _events:
        _log_shop(_board, _event, _extra)
    return _result


def _progress(board: Board) -> tuple[int, int, bool]:
    plane, _, node = (board.stage or "1-1").partition("-")
    return int(plane), int(node), board.stage is not None and board.stage == board.final_node


def _owned(board: Board, name: str) -> tuple[Slot, ...]:
    return tuple(slot for slot in board.slots if slot.occupied and not slot.blocked
                 and slot.unit and slot.unit.name == name)


def _merge_ready(copies: tuple[Slot, ...]) -> bool:
    # 游戏在收到第三张一星牌时自动合成，也会连锁合成已有的二星牌。
    return sum(slot.unit.stars == 1 for slot in copies) >= 2


def merge_purchase(board: Board, offer: Offer) -> bool:
    return board.lineup is not None and offer.stars == 1 and _merge_ready(_owned(board, offer.name))


def has_merge_pair(board: Board) -> bool:
    lineup = board.lineup
    if lineup is None:
        return False
    # 按攻略停搜的阵容对没设星级目标的阵容角色也补能立即合成的第三张。
    names = lineup.preferences if lineup.combo_goal else tuple(name for name, _ in lineup.stars)
    return any(_merge_ready(_owned(board, name)) for name in names)


def off_roster_bench(board: Board) -> tuple[Slot, ...]:
    # override 第 1 步 A1（2026-11-27）：原生 _off_roster_bench_orig 已删，
    # 不再回退。custom 全程经 bond_farm（→ qianxing_coin）。
    from custom.strategies import bond_farm

    return bond_farm.off_roster_bench(board)


def _custom_target_names():
    try:
        from custom import hooks
        from custom.strategies import bond_farm

        if hooks.CURRENT_TARGET is None:
            bonds = bond_farm._load("bonds.json")["bonds"]
            names = set()
            for name in bond_farm.pending_bonds():
                names |= set(bonds[name]["members"])
            return names
        target = bond_farm.pick_target()
        return set(bond_farm._target_members(target)) if target else set()
    except Exception as exc:
        # §101 第三块：保护集算不出不返空集（空集=全可卖），
        # fallback_pause 后返 None，调用方空候选收尾。
        from custom.core.pause import fallback_pause

        fallback_pause("sell_protected_unknown", error=repr(exc)[:200])
        return None


def disposable_bench(board: Board, *, kept: dict[Slot, str] | None = None) -> tuple[Slot, ...]:
    # §80-2 卖人双轨合并：原生候选规则删除，转调 custom 统一出口。
    from custom.strategies import bond_farm

    return bond_farm.sell_candidates(board, reason="shop_space")

def should_make_shop_space(board: Board, *, kept: dict[Slot, str] | None = None) -> bool:
    # §80-2：原生攻略门槛（九级追三星/位面/金）删除，转调 custom。
    from custom.strategies import bond_farm

    return bond_farm.should_make_shop_space(board)

def overflow_reserves(board: Board) -> tuple[Slot, ...]:
    # §80-2：原生 overflow 保护集删除，转调 custom 统一出口。
    from custom.strategies import bond_farm

    return bond_farm.sell_candidates(board, reason="overflow")
