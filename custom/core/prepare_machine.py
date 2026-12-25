"""`_prepare` 机器驱动（状态机重构步骤 4b）。

`_prepare` 的 coin 循环本来就是一轮轮的状态机，只是状态藏在 `if/continue`
里、失败靠 `try/except: pass` 静默跳过。4b 把状态显式化：每轮记
`prepare_round`（状态 / 转移 / 验证），钩子失败进 RECOVERY 而不是静默
跳过，`deferred_operations` 的变更由机器记账。

backing store 仍在 task 对象上（同步骤 2 四份部署状态的做法）：
`deferred_operations` 这个 set 本身不动，机器只拥有“记账 + 有理由的
增删”。§101 第二块：prepare 每轮入口扫描本 stage deferred，
发现即 log+inspect_pause+clear 后重试（clear_deferred 记
pause_clear_retry），deferred 不再整节点跳过操作。
`_proc_hist` 是上游写 proc_history 的函数，由 L2 在建机时传入——
staging 不直接写 proc_history，机器只攒事件、由传入的 hist 落盘，
离线测试时传 stub 即可。

状态（每轮的 log 用这些名字复述）：
ENTER → READ_BOARD → HOOKS →（DEPLOY → SELL → DISASSEMBLE →
SHOP_SPACE → SHOP → ONE_BUY_LEVEL）→ GUARD → BATTLE；另 RECOVERY / RETURN。
GUARD/BATTLE 的执行仍在 `_finish_preparation`（步骤 3 的守门不动），
机器只记交接。§101 第三块原生 default 团队簇已删，
ENTER 的 default 恒 False（字段保留兼容 log schema）。
"""

# 同节点钩子失败触顶次数（步骤 3 守门 3 次记 guard_recovery_needed 的同款口径）。
HOOK_FAIL_CAP = 3


def _page_name(frame):
    try:
        page = frame.page
        return getattr(page, "value", None) or str(page)
    except Exception:
        return None


class PrepareMachine:
    """`_prepare` coin 循环的显式状态机（每 task 对象一个实例）。"""

    # 状态名（机器语言；L2 _prepare 以 _PrepareMachine.<NAME> 引用，
    # log 里记的就是这些串）。模块级同名常量见文件末尾别名。
    ENTER = "enter"
    READ_BOARD = "read_board"
    HOOKS = "hooks"
    RECOVERY = "recovery"
    DEPLOY = "deploy"
    SELL = "sell"
    DISASSEMBLE = "disassemble"
    SHOP_SPACE = "shop_space"
    SHOP = "shop"
    ONE_BUY_LEVEL = "one_buy_level"
    GUARD = "guard"
    BATTLE = "battle"
    RETURN = "return"

    def __init__(self, hist, shot=None):
        self._hist = hist
        # §四十三截图 hook（步骤 5 一起做）：可选拍帧回调（for_game 传
        # coin_actions._save_fail_shot；缺省 None，离线测试传 stub）。
        # 只在 note_choice 时调用；回调本身失败不影响机器。
        self._shot = shot
        self.state = ENTER
        self.stage = None
        self._hook_fail_counts = {}  # stage -> int（本节点钩子失败次数）
        self._deferred_seen = frozenset()  # 上轮结束时本 stage 的 deferred op 集
        self._round_progress = None

    @classmethod
    def for_game(cls, game, hist, shot=None):
        machine = getattr(game, "_prepare_machine", None)
        if machine is None:
            machine = cls(hist, shot=shot)
            game._prepare_machine = machine
        elif shot is not None:
            machine._shot = shot
        return machine

    def _ensure_stage(self, stage):
        if stage != self.stage:
            self.stage = stage
            self._hook_fail_counts.clear()
            self._deferred_seen = frozenset()

    def enter(self, stage, *, default_strategy):
        """`_prepare` 入口：记一次访问（default 分支也记，state 不进循环）。"""
        self._ensure_stage(stage)
        self.state = ENTER
        self._hist("prepare_enter", stage=stage,
                   default=bool(default_strategy))

    def begin_round(self, stage, progress):
        self._ensure_stage(stage)
        self.state = READ_BOARD
        self._round_progress = progress

    def set_state(self, name):
        self.state = name

    def note_hook_error(self, stage, hook, error):
        """4a 的 hook_fail 事件 + 计数；触顶（3 次）返回 True。"""
        self._hist("hook_fail", stage=stage, hook=hook,
                   error=repr(error)[:160])
        n = self._hook_fail_counts.get(stage, 0) + 1
        self._hook_fail_counts[stage] = n
        if n >= HOOK_FAIL_CAP:
            self._hist("prepare_recovery_needed", stage=stage,
                       hook=hook, streak=n)
            return True
        return False

    def recover(self, game, frame, stage):
        """RECOVERY：fresh 重读棋盘验证。返回 (frame, board)；
        board 为 None 表示不可恢复（读不到 / 换 stage），调用方 RETURN。"""
        try:
            frame, board = game._read_board(frame)
        except Exception:
            return frame, None
        if board is None or board.stage != stage:
            return frame, None
        return frame, board

    def note_choice(self, stage, page):
        # §四十三：prepare_choice 时拍一帧（tag choice_<slug>，ASCII 映射：
        # 节点选择→node、商店→shop、未知页面→unknown、其余→other），路径
        # 记进 hist 条目（shot= 字段）。只拍 prepare_choice，不拍其它
        # RETURN 点。shot 缺省/失败时记 shot=None，不影响机器。
        name = _page_name(page)
        slug = {"节点选择": "node", "商店": "shop",
                "未知页面": "unknown"}.get(name, "other")
        shot_path = None
        if self._shot is not None:
            try:
                shot_path = self._shot(f"choice_{slug}")
            except Exception:
                shot_path = None
        self._hist("prepare_choice", stage=stage, page=name, shot=shot_path)

    def note_deferred(self, stage, operation, reason, *, source="custom"):
        self._hist("prepare_deferred", stage=stage, operation=operation,
                   reason=reason, source=source)

    def clear_deferred(self, game, stage, operation, reason):
        """有理由地丢一个 deferred（pause_clear_retry/level_up）：
        记账 + 删 set。"""
        try:
            game.deferred_operations.discard((stage, operation))
        except Exception:
            pass
        self._hist("prepare_undeferred", stage=stage, operation=operation,
                   reason=reason)

    def sync_deferred(self, game, stage):
        """每轮 diff：上游新加的 deferred 记 prepare_deferred(source=upstream)。
        外层 `_reset_match_state` 清空 set 时只重建基线，不刷屏。"""
        try:
            current = frozenset(op for (s, op) in game.deferred_operations
                                if s == stage)
        except Exception:
            return
        added = current - self._deferred_seen
        for op in sorted(added):
            self._hist("prepare_deferred", stage=stage, operation=op,
                       reason=None, source="upstream")
        self._deferred_seen = current

    def log_round(self, game, stage, frame, board, progress, *, note=None):
        """一轮结束：状态 / 转移 / 验证（deferred 集 + progress 增量）。"""
        try:
            stage_after = getattr(frame, "stage", None)
        except Exception:
            stage_after = None
        self.sync_deferred(game, stage)
        try:
            deferred = sorted(op for (s, op) in game.deferred_operations
                              if s == stage)
        except Exception:
            deferred = []
        entry = {"stage": stage, "state": self.state,
                 "progress_before": self._round_progress,
                 "progress_after": progress,
                 "page_after": _page_name(frame),
                 "stage_after": stage_after,
                 "deferred": deferred}
        if note is not None:
            entry["note"] = note
        self._hist("prepare_round", **entry)


# 模块级别名（与类属性同一批串；测试与旧调用点用 pm.<NAME>；方法体内的
# 裸名 ENTER/READ_BOARD/… 解析到这里，调用时已存在）。
ENTER = PrepareMachine.ENTER
READ_BOARD = PrepareMachine.READ_BOARD
HOOKS = PrepareMachine.HOOKS
RECOVERY = PrepareMachine.RECOVERY
DEPLOY = PrepareMachine.DEPLOY
SELL = PrepareMachine.SELL
DISASSEMBLE = PrepareMachine.DISASSEMBLE
SHOP_SPACE = PrepareMachine.SHOP_SPACE
SHOP = PrepareMachine.SHOP
ONE_BUY_LEVEL = PrepareMachine.ONE_BUY_LEVEL
GUARD = PrepareMachine.GUARD
BATTLE = PrepareMachine.BATTLE
RETURN = PrepareMachine.RETURN
