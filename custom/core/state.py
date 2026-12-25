"""custom 对局状态（R2 自 hooks 全局量收拢）：单局状态 + match_state 持久化/接管恢复。

字段与重置语义与抽取前 hooks 全局量逐字对应；dict/set 字段在 reset 时原地清空，
保持对象身份（外部经 hooks.__getattr__ 读到的始终是同一对象）。
"""

import json
from dataclasses import dataclass, field


@dataclass
class MatchState:
    # 星徽记账：佩戴关系 / 已获得计数 / 身份不明计数 / 获得去重
    worn: dict = field(default_factory=dict)
    owned_emblems: dict = field(default_factory=dict)
    owned_unknown: int = 0
    acq_seen: set = field(default_factory=set)
    # 开局尝试计数（跨重开保留）与本局目标羁绊
    opening_attempts: int = 0
    current_target: object = None
    # 快照 / 面板 / 背包扫描结果
    last_snapshot: object = None
    last_panel: dict = field(default_factory=dict)
    last_panel_counts: dict = field(default_factory=dict)
    # §212 幻月变体（愿力/经验/唱名，局内随机）：parse_panel 从左侧
    # 标签「幻月游戏·X」读；读不到 None=unknown 不猜，跨局清。
    phantom_variant: object = None
    last_scan: dict = field(default_factory=lambda: {"identified": {}, "unknown": 0})
    # 每节点至多一次的动作标志
    wear_stage: object = None
    probe_stage: object = None
    probed_points: set = field(default_factory=set)
    view_stages_done: set = field(default_factory=set)
    sustain_swap_stage: object = None
    rerolls_done: int = 0
    reroll_stage: object = None
    diamond_wealth_stage: object = None  # §333 每节点至多一次
    tool_captured: bool = False
    # 星徽模板自动生长（scan_emblems）
    pending_template: object = None
    last_unknown_points: set = field(default_factory=set)
    # 接管恢复是否已尝试
    restored: bool = False
    # 背包清单通用字段（[name, kind] 投影，§520 保留不动名：
    # 全仓消费者与持久化形状已定，改名收益不抵 churn）。
    coin_inventory: list = field(default_factory=list)
    # §101 第二块全面去拉黑：只留有界重试计数，达限
    # inspect_pause + 清零、恢复后重试，永不整局跳过。
    # 点读识别失败计数（coin_actions 通用执行层）。
    identify_fail_counts: dict = field(default_factory=dict)
    # §185 bench 装备 diag 新鲜表 {"bench:<idx>": {wide,span,
    # center_off,n}}：perceive 每轮现写、读失败清；非记账。
    _equip_diag: dict = field(default_factory=dict)
    takeover_env_checked: bool = False
    takeover_env_attempts: int = 0
    # 检查点 3（进下一关后验环境）：上一次见到的 stage。
    last_stage_seen: object = None
    # elation 基座每局状态：spend/save/farm 阶段线锁存、
    # rank 观测缓存（cycle 每轮 resolve_rank 写入）、
    # 已卖过渡队友、已见神迹。reset_match 里清。
    first_3star: bool = False
    spend_phase: str = "spend"
    sold_transition: set = field(default_factory=set)
    rank_tier: object = None
    rank_source: object = None  # §126 observed/persisted/config
    seen_miracles: set = field(default_factory=set)
    # §252 本局神迹买入名单（game_end_status 神迹数）+ 局终 log 去重旗
    miracles_bought: list = field(default_factory=list)
    _game_end_logged: bool = False
    # §140 全位置装备账本 {slot_key:{name,stars,items,unknown_items,
    # evidence,stale}}，详情审计重建、转移验证更新、落盘恢复。
    equip_ledger: dict = field(default_factory=dict)
    # §269 宝钻佩戴计数 {角色名: 已穿颗数}：一人一颗优先，
    # 穿戴成功记账、落盘恢复、跨局清；旧局靠 equip_ledger 播种。
    wealth_gem_wearers: dict = field(default_factory=dict)
    # §217 破解芯片佩戴等级（core/chip.py 单点口径）：None=
    # unknown（接管无存档且图标在场不编造等级），0=确知
    # 未佩戴，1-3=已佩戴等级（穿戴成功记账、落盘恢复）。
    # worn/score 是本轮感知新鲜读数（三态），非记账。
    silver_wolf_chip_level: object = None
    silver_wolf_chip_worn: object = None
    silver_wolf_chip_score: object = None
    silver_wolf_chip_slot: object = None
    # §227 数据拷贝仪佩戴等级记账（0/None=未佩戴记账，
    # 1-3=已佩戴；图标感知不覆盖此账）。
    silver_wolf_copier_level: object = None
    # §228 炫酷墨镜等级与当前特殊件类别（chip/copier/
    # sunglasses/None）；各类 level 是最近佩戴账，current
    # kind 才表示当前佩戴，避免多账同时冒充当前。
    silver_wolf_sunglasses_level: object = None
    # §244 扑满病毒 rank 记账（1=原版/2=+，None=未佩戴记账）。
    silver_wolf_virus_level: object = None
    silver_wolf_special_kind: object = None
    # §312 特殊件等级记账是否经详情OCR定级；模板会串级
    # (LV.1读LV.2)，未验旧账不作升级比较事实。
    silver_wolf_special_level_verified: bool = False
    # §222 阿哈装备记账：阿哈已穿/武装箱已选的阿哈版装备
    # 基础名列表（可重复）。阿哈是欢愉召唤实体不在棋盘上，
    # equip_ledger 无其槽位；武装箱选件按此算推荐缺件，
    # 普通背包同名件不是阿哈版不算。落盘恢复、跨局清。
    aha_equipment: list = field(default_factory=list)
    # §467 命定主角接收者：其羁绊计数翻倍，计数消费者
    # 经 bond_targets.double_bond_bonus 单点读。跨局清、
    # 落盘恢复（重启接管不丢双计）。
    halo_double_bond_recipient: object = None
    # §486 双龙吟羁绊选择授予记账 {羁绊名: +计数}：选定
    # 后 +1，bond_counts 消费；跨局清、落盘恢复。
    bond_grants: dict = field(default_factory=dict)

    def reset_run(self):
        self.opening_attempts = 0

    def reset_match(self):
        self.sustain_swap_stage = None
        self.pending_template = None
        self.last_unknown_points = set()
        self.restored = False
        self.probe_stage = None
        self.view_stages_done.clear()
        self.probed_points.clear()
        self.current_target = None
        self.worn.clear()
        self.owned_emblems.clear()
        self.acq_seen.clear()
        self.owned_unknown = 0
        self.last_snapshot = None
        self.rerolls_done = 0
        self.reroll_stage = None
        self.diamond_wealth_stage = None
        self.tool_captured = False
        self.wear_stage = None
        self.emblem_plan = None
        self.emblem_facts = None
        self.emblem_facts_stage = None
        self._emblem_plan_sig = None
        self.last_panel.clear()
        self.last_panel_counts.clear()
        self.phantom_variant = None
        self.coin_inventory = []
        self.identify_fail_counts.clear()
        # 接管环境复核门控以 current_target 为主，checked 只作
        # 「已读过面板」标记，reset 置 False（2026-11-23 实跑）。
        self.takeover_env_checked = False
        self.takeover_env_attempts = 0
        self.first_3star = False
        self.spend_phase = "spend"
        self.sold_transition.clear()
        self.rank_tier = None
        self.rank_source = None
        self.seen_miracles.clear()
        self.last_stage_seen = None
        self.miracles_bought = []
        self._game_end_logged = False
        self.equip_ledger.clear()
        self.wealth_gem_wearers.clear()
        self.silver_wolf_chip_level = None
        self.silver_wolf_chip_worn = None
        self.silver_wolf_chip_score = None
        self.silver_wolf_chip_slot = None
        self.silver_wolf_copier_level = None
        self.silver_wolf_sunglasses_level = None
        self.silver_wolf_virus_level = None
        self.silver_wolf_special_kind = None
        self.silver_wolf_special_level_verified = False
        self.aha_equipment = []
        self.halo_double_bond_recipient = None
        self.bond_grants.clear()
        # §100 跨局全面彻查：动态属性（未声明字段）逐项清。
        # 去重/已报集（同 stage 新局不被吞）、失败计数、诊断 seen。
        self.last_scan = {"identified": {}, "unknown": 0}
        for _attr in (
                "offer_mismatch_seen",
                "_boss_logged", "_field_sell_fails",
                "_sell_fails", "_refresh_skip_seen", "_sell_logged",
                "_shop_diag_seen", "_shop_skip_seen",
                "_valve_logged", "_core_missing_seen",
                "_encounter_refreshed", "_equip_counts",
                "_equip_diag",
                "_guard_logged", "_halo_logged", "_hist_sig",
                "_refresh_skip_seen", "_shop_skip_seen",
                "_strategy_gate_stage", "_takeover_skip_seen",
                "_stars_hp_pause_seen"):
            _v = getattr(self, _attr, None)
            if isinstance(_v, (set, dict, list)):
                _v.clear()
            elif _v is not None:
                setattr(self, _attr, None)
        self._sell_fails = 0
        self._gold_last = None
        # 不清（跨局有效，已定）：opening_attempts（跨重开计数，
        # reset_run 清）。

    def equipment_items(self):
        """§342 game status 装备 tagged union 视图：coin_inventory
        的 [name, kind] 投影还原为 EquipmentItem 列表（tag 决定
        进池/穿戴资格）。coin_inventory 仍是持久化投影，tag 不丢。"""
        from custom.core.equipment_tag import from_inventory_entry
        return [from_inventory_entry(n, k)
                for n, k in (self.coin_inventory or [])]

    def aha_bag_items(self):
        """背包阿哈件（tagged union 过滤，普通池永不见）。"""
        return [it for it in self.equipment_items() if it.is_aha]

    def save(self, path, stage):
        """把目标/星徽记账/佩戴落 match_state.json（接管恢复用）。"""
        try:
            path.write_text(json.dumps({
                "stage": stage,
                "target": self.current_target,
                "owned_emblems": self.owned_emblems,
                "owned_unknown": self.owned_unknown,
                "worn": self.worn,
                "equip_ledger": self.equip_ledger,
                "wealth_gem_wearers": self.wealth_gem_wearers,
                "silver_wolf_chip_level":
                    self.silver_wolf_chip_level,
                "silver_wolf_copier_level":
                    self.silver_wolf_copier_level,
                "silver_wolf_sunglasses_level":
                    self.silver_wolf_sunglasses_level,
                "silver_wolf_virus_level":
                    self.silver_wolf_virus_level,
                "silver_wolf_special_kind":
                    self.silver_wolf_special_kind,
                "silver_wolf_special_level_verified":
                    bool(self.silver_wolf_special_level_verified),
                "aha_equipment": list(self.aha_equipment),
                "halo_double_bond_recipient":
                    self.halo_double_bond_recipient,
                "bond_grants": dict(self.bond_grants),
            }, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def restore(self, path, board_stage):
        """接管局恢复：目标/星徽记账/佩戴/芯片/账本。

        §520 前旧 snapshot 含 coin_phase/coin_holders/
        coins_done/coin_stuff_* 等键：直接忽略不崩。
        stage 守卫未过不锁存（1-1 首帧返回后后续节点
        仍可恢复）。"""
        if self.restored:
            return
        try:
            if not path.is_file():
                return
            saved = json.loads(path.read_text(encoding="utf-8"))
            if saved.get("stage") in (None, "1-1") or board_stage == "1-1":
                return
            # 同局判定：存档节点不晚于当前节点（单数字节点字符串序即进度序）。
            # 存档节点晚于当前 = 新开的另一局，不恢复；否则视为同一局重启接管，
            # 恢复锁定目标，避免 暂停 按缺口漂移（2026-11-21 B2）。
            if saved.get("stage") > board_stage:
                return
            if not self.restored:
                self.restored = True
                if self.current_target is None:
                    self.current_target = saved.get("target")
                self.owned_emblems.clear()
                self.owned_emblems.update(
                    saved.get("owned_emblems") or {})
                self.owned_unknown = saved.get("owned_unknown") or 0
                self.worn.clear()
                # §441 恢复清洗同人同羁绊重复佩戴记录
                for _n, _bs in (saved.get("worn") or {}).items():
                    _seen = []
                    for _b in (_bs or ()):
                        if _b not in _seen:
                            _seen.append(_b)
                    if _seen:
                        self.worn[_n] = _seen
                _hdr = saved.get("halo_double_bond_recipient")
                self.halo_double_bond_recipient = (
                    _hdr if isinstance(_hdr, str) and _hdr
                    else None)
                self.bond_grants.clear()
                for _b, _n in (saved.get("bond_grants")
                               or {}).items():
                    if isinstance(_b, str) and _b \
                            and isinstance(_n, int) and _n > 0:
                        self.bond_grants[_b] = _n
            # §217 芯片等级恢复：只认 0-3 整数，余者 unknown；
            # 佩戴布尔不恢复，perceive 首轮图标感知复核对账
            # （图标不在则清零，见 core/chip.reconcile_state）。
            _chip_level = saved.get("silver_wolf_chip_level")
            self.silver_wolf_chip_level = (
                _chip_level if isinstance(_chip_level, int)
                and 0 <= _chip_level <= 3 else None)
            _copier_level = saved.get("silver_wolf_copier_level")
            self.silver_wolf_copier_level = (
                _copier_level if isinstance(_copier_level, int)
                and 0 <= _copier_level <= 3 else None)
            _sun_level = saved.get("silver_wolf_sunglasses_level")
            self.silver_wolf_sunglasses_level = (
                _sun_level if isinstance(_sun_level, int)
                and 0 <= _sun_level <= 3 else None)
            _virus_level = saved.get("silver_wolf_virus_level")
            self.silver_wolf_virus_level = (
                _virus_level if isinstance(_virus_level, int)
                and 0 <= _virus_level <= 2 else None)
            _special_kind = saved.get("silver_wolf_special_kind")
            self.silver_wolf_special_kind = (
                _special_kind if _special_kind in
                ("chip", "copier", "sunglasses", "virus")
                else None)
            self.silver_wolf_special_level_verified = bool(
                saved.get("silver_wolf_special_level_verified"))
            _aha_eq = saved.get("aha_equipment")
            self.aha_equipment = (
                [str(n) for n in _aha_eq if n]
                if isinstance(_aha_eq, list) else [])
            _gem_wearers = saved.get("wealth_gem_wearers")
            self.wealth_gem_wearers.clear()
            if isinstance(_gem_wearers, dict):
                for _k, _v in _gem_wearers.items():
                    if isinstance(_v, int) and _v > 0:
                        self.wealth_gem_wearers[str(_k)] = _v
            # §140 账本恢复后标 stale：恢复审计逐格详情复核才转正。
            self.equip_ledger.clear()
            for _k, _v in (saved.get("equip_ledger") or {}).items():
                if isinstance(_v, dict):
                    _v = dict(_v); _v["stale"] = True
                    self.equip_ledger[_k] = _v
            # 接管同局：允许接管环境复核跑一次（2026-11-22 实跑定位：
            # opening.begin 在接管时也会走 reset_match 把 checked 置 True，
            # 复核永远 already_checked 跳过；restore 成功后清掉才轮得到它。
            # target 已恢复（开局命中过）时复核仍会因 target_set 跳过，
            # 只兜 target=None 的漏网局）。
            self.takeover_env_checked = False
            self.takeover_env_attempts = 0
        except Exception:
            pass
