"""`_choose` 路由机器（状态机重构步骤 5）。

CHOICE 页的选择路由收进机器：路由按 `frame.choice`，三 handler 是执行
动作（接口不动，仍 2 元组），开局门是状态转移（INVESTMENT → OPENING），
handler 异常进 PAUSED（记 `choice_handler_error`）。
§101 第二块：PAUSED 改 inspect_pause 后 raise，不再返 verdict
让 `_choose` 跑上游分路（不换原生）；opening verdict 不变
（开局门委托既有 `_choose_investment` 头部门）。

状态：ENTER → ENCOUNTER / RECRUIT / INVESTMENT → DONE（验已离 CHOICE）；
INVESTMENT → OPENING（开局页）→ 委托既有 `_choose_investment` 头部门
执行 begin/resolve；任一 handler 失败/异常 → PAUSED。

verdict（`dispatch` 返回）：
- `("handled", frame)`：handler 已处理，`_choose` 直接返帧。
- `("opening", frame)`：开局页，`_choose` 照旧跑既有上游分路
  （`_choose_investment` 头部门执行 begin/resolve）。
- PAUSED：handler 无选/异常，pause 后 raise PausedError。
- `None`：不接管（非 elation 基座、choice 为 None、未知标题），`_choose`
  照旧跑既有上游分路。

`hist` 是上游写 proc_history 的函数，由 L2 在建机时传入——staging 不
直接写 proc_history，机器只攒事件、由传入的 hist 落盘，离线测试时传
stub 即可（同 prepare_machine 的做法）。

§55（2026-12-03）：本局环境与策略改由本机器显式状态持有
（`self.env` / `self.strategy`，初始 None）。调用点
（L2 `_choose_investment` 选定确认后、L1 `handle_investment` 选定后）
经模块级 helper `note_env(game, title)` / `note_strategy(game, title)`
记；检查点（cycle_step 进关后）经
`machine_env(game)` / `machine_strategy(game)` 安全取（机器不存在
时返 None）。模块级 `_CURRENT_ENV` / `_CURRENT_STRATEGY` 是同一份
值的镜像（供 `snapshot.write_debug_state` 读——它拿不到 game；只由
note_*  helper 写，与实例状态同写同值，不另设写处）。
"""

# handler 在 dispatch 内懒 import（模块零依赖；`custom.core.coin_actions`
# 与 `tasks.weekly.currency_wars_ui` 都只在调用时 import，失败即不接管）。


# §101 第二块 pause helper 本地入口：真 pause 模块优先；旧离线
# stub 只有 inspect_pause 时退化为同义 pause（live 语义不变）。
class _PausedError(RuntimeError):
    _m7a_paused = True


def _none_pause(reason, /, game=None, **detail):
    try:
        from custom.core.pause import none_pause
        return none_pause(reason, game=game, **detail)
    except ImportError:
        try:
            from custom.core.pause import inspect_pause
        except ImportError:
            raise _PausedError("none_unknown:" + reason)
        return inspect_pause("none_unknown:" + reason, game=game,
                              **detail)


def _none_pause_raise(reason, /, game=None, **detail):
    _none_pause(reason, game=game, **detail)
    # §359 低监督模式:处置已完成,不 raise 杀 loop
    try:
        from custom.core import low_supervision as _fm359
        if _fm359.enabled():
            return
    except Exception as _fe359:
        if getattr(_fe359, "_m7a_paused", False):
            raise
    raise _PausedError("none_unknown:" + reason)


def _bounded_failure(counts, key, limit, reason, game=None, **detail):
    try:
        from custom.core.pause import note_bounded_failure
        return note_bounded_failure(counts, key, limit, reason,
                                    game=game, **detail)
    except ImportError:
        n = counts.get(key, 0) + 1
        if n >= limit:
            counts[key] = 0
            try:
                from custom.core.pause import inspect_pause
                inspect_pause(reason, game=game, key=str(key),
                               fails=n, limit=limit, **detail)
            except ImportError:
                raise _PausedError(reason)
            return True
        counts[key] = n
        return False


def _hook_pause_raise(reason, exc, /, game=None, **detail):
    try:
        from custom.core.pause import inspect_pause
        inspect_pause(reason, game=game, error=repr(exc)[:200],
                       **detail)
    except ImportError:
        pass
    # §359 低监督模式:处置已完成,不 raise 杀 loop
    try:
        from custom.core import low_supervision as _fm359
        if _fm359.enabled():
            return
    except Exception as _fe359:
        if getattr(_fe359, "_m7a_paused", False):
            raise
    raise _PausedError(reason) from exc


def _stage(frame):
    try:
        return frame.stage
    except Exception:
        return None


def _title(frame):
    try:
        return frame.choice
    except Exception:
        return None


# §55：本局环境/策略的模块级镜像（与机器实例状态同写同值，只由
# note_env / note_strategy 写）。`snapshot.write_debug_state` 拿不到
# game（调用链 _prepare → hooks.snapshot_board(board) 只传 board），
# 故经 current_env() / current_strategy() 读镜像；其它读处一律走
# machine_env(game) / machine_strategy(game)（读机器实例）。
_CURRENT_ENV = None
_CURRENT_STRATEGY = None


def _arm_shop_after_choice(game, frame, out_frame):
    """§291 游戏自生演化预期：choice 在 prepare 内完成
    （遭遇确认/投资选定/补给/武装箱/星徽秘典）不经
    play_step._after_route，游戏随后自开商店没人登记
    provenance（16:32 1-7 遭遇确认后普通商店露出
    unexpected_shop_inspect 实锤）。完成即武装一次性
    auto_after_choice 预期，同 play_step 转场口径；
    无商店出现由 prepare 一轮无商店过期清除。"""
    try:
        from custom.core import game_state as _gs
        from custom.core.shop_status import arm_shop_expectation
        arm_shop_expectation(
            game, _gs.SHOP_PROV_AUTO_AFTER_CHOICE,
            stage=getattr(out_frame, "stage", None)
            or getattr(frame, "stage", None),
            from_page=_gs.PAGE_CHOICE)
    except Exception:
        pass


def current_env():
    """本局已记环境标题（镜像值；从未记过返 None）。"""
    return _CURRENT_ENV


def current_strategy():
    """本局已记策略卡标题（镜像值；从未记过返 None）。"""
    return _CURRENT_STRATEGY


def clear_current(game=None):
    """§111 总重置：env/strategy 镜像+机器实例同清（跨局不清
    是审计犯罪项）。意图档不清——已选环境是本局事实。"""
    global _CURRENT_ENV, _CURRENT_STRATEGY
    _CURRENT_ENV = None
    _CURRENT_STRATEGY = None
    if game is not None:
        machine = getattr(game, "_choice_machine", None)
        if machine is not None:
            machine.env = None
            machine.strategy = None
            machine.state = ENTER


def _noop_hist(*args, **kwargs):
    return None


def note_env(game, title):
    """记本局环境：机器实例 `self.env` + 模块镜像同写。

    title 为空/非字符串时不记（留 None），返 False；记下返 True。
    用 for_game 取机；机器不存在时以 no-op hist 建机（§55 任务口径）——
    for_game 会在之后 _choose 传入真 hist 时把 _hist 换上（见 for_game），
    避免 no-op hist 常驻吞掉 choice_opening 等 log。
    """
    if not title or not isinstance(title, str):
        return False
    try:
        machine = ChoiceMachine.for_game(game, _noop_hist)
        machine.env = title
        global _CURRENT_ENV
        _CURRENT_ENV = title
        return True
    except Exception as exc:
        from custom.core import coin_actions as _ca
        _hook_pause_raise("note_env_error", exc, game=game,
                             title=title)


def note_strategy(game, title):
    """记本局策略卡：机器实例 `self.strategy` + 模块镜像同写（同 note_env）。"""
    if not title or not isinstance(title, str):
        return False
    try:
        machine = ChoiceMachine.for_game(game, _noop_hist)
        machine.strategy = title
        global _CURRENT_STRATEGY
        _CURRENT_STRATEGY = title
        return True
    except Exception as exc:
        from custom.core import coin_actions as _ca
        _hook_pause_raise("note_strategy_error", exc, game=game,
                             title=title)


def machine_env(game):
    """取机器的 env；机器不存在/异常返 None=unknown（非 absent，
    消费点记 env_unknown 并 pause/重读，不当环境已确知）。"""
    try:
        machine = getattr(game, "_choice_machine", None)
        return getattr(machine, "env", None) if machine is not None else None
    except Exception:
        return None


def machine_strategy(game):
    """安全取机器的 strategy（机器不存在时返 None，不抛）。"""
    try:
        machine = getattr(game, "_choice_machine", None)
        return getattr(machine, "strategy", None) if machine is not None else None
    except Exception:
        return None


def is_opening_page(game, frame, board, title=None):
    """§31 开局页条件（原 handle_investment 自判块，步骤 5 改由机器判定）。

    只在 INVESTMENT 分支内调用（标题已是投资环境/投资策略），故不含标题
    条件：frame.stage in (None, "1-1") 且 not default_strategy。§54
    （2026-12-03）：去掉 `(board is None 或 _custom_just_abandoned)`——
    投资环境每局只在 1-1 出现一次，后面全是投资策略（标题不同），stage +
    标题已足够判定开局；board/flag 双条件太脆（21:03 弃局后新局 1-1
    投资页没被认成 CHOICE，门没通过，之后每局都过不去）。board 形参
    保留（签名不动），不再参与判定；`_custom_just_abandoned` 仍是“刚
    弃局”标记供他处参考，开局门不再依赖它。
    """
    # §245 投资策略页永不是开局页：开局只有投资环境。
    # stage 读不到（None）时旧判定把 3-2 策略页误判
    # opening 落原生 _choose_investment，投资库 handler
    # 永不运行、未知卡不入库不暂停（02:41/03:04 实锤）。
    if title in ("请选择投资策略", "投资策略"):
        return False
    try:
        stage = frame.stage
    except Exception:
        stage = None
    try:
        return (stage in (None, "1-1")
                and not getattr(game, "default_strategy", False))
    except Exception:
        return False


class ChoiceMachine:
    """`_choose` CHOICE 页路由的显式状态机（每 task 对象一个实例）。"""

    # 状态名（机器语言；L2 _choose 以 _ChoiceMachine.<NAME> 引用，
    # log 里记的就是这些串）。模块级同名常量见文件末尾别名。
    ENTER = "enter"
    ENCOUNTER = "encounter"
    RECRUIT = "recruit"
    INVESTMENT = "investment"
    OPENING = "opening"
    PAUSED = "paused"
    DONE = "done"

    def __init__(self, hist):
        self._hist = hist
        self.state = ENTER
        # §55：本局环境/策略显式状态（初始 None；由 note_env /
        # note_strategy 记；for_game 建机时即有，不懒创建）。
        self.env = None
        self.strategy = None

    @classmethod
    def for_game(cls, game, hist):
        machine = getattr(game, "_choice_machine", None)
        if machine is None:
            machine = cls(hist)
            game._choice_machine = machine
        elif hist is not None:
            # §55：note_* 可能先以 no-op hist 建机；_choose 传入真 hist
            # 时换上，避免 no-op 常驻吞掉 choice_opening 等 log。_choose
            # 每次传的都是同一 _proc_hist，重复赋值无害。
            machine._hist = hist
        return machine

    def _investment_choices(self):
        try:
            from tasks.weekly.currency_wars_ui import INVESTMENT_CHOICES
            return INVESTMENT_CHOICES
        except Exception:
            return ()

    def dispatch(self, game, frame, board, state):
        """CHOICE 路由：返回 verdict（见模块 docstring），不接管返 None。"""
        self.state = ENTER
        title = _title(frame)
        # §222/§226 武装箱浮层被路由成节点选择页：
        # 标题 kind（title_classify 单一来源）定身份，
        # 接管/开箱后都走选件单点，不落未知标题门。
        from custom.core.armament_box import (
            choose_and_click, parse_box_overlay)
        from custom.core.title_classify import classify_title
        _title_kind = classify_title(frame).get("title_kind") or ""
        # §245/§255 原生 choice 读不到但标题确知选择浮层
        # 时，标题定身份（原生 page 判备战的盖住形态）：
        # 投资两类与遭遇节点统一走 choice_overlay_kind。
        if title not in ("投资环境", "遭遇节点") \
                and title not in self._investment_choices():
            from custom.core.title_classify import \
                choice_overlay_kind
            _page = getattr(frame, "page", None)
            _page = getattr(_page, "value", _page)
            _inv = choice_overlay_kind(frame, _page)
            if _inv == "investment_strategy":
                title = "请选择投资策略"
            elif _inv == "investment_env":
                title = "投资环境"
            elif _inv == "encounter":
                title = "遭遇节点"
        if _title_kind.startswith("armament_box") \
                or parse_box_overlay(frame) is not None:
            out = choose_and_click(game, frame, _stage(frame))
            _arm_shop_after_choice(game, frame, out)
            self.state = DONE
            return ("handled", out)
        # §344 聘用书/招募书开启选人：标题 kind 确知即接管，
        # 看全局要购买选、没有随便选（用户定），不落
        # unknown_choice 首遇暂停。
        if _title_kind == "hire_ticket":
            from custom.core.hire_recruit import \
                choose_hire_recruit
            self.state = RECRUIT
            out = choose_hire_recruit(game, frame, board, state)
            _arm_shop_after_choice(game, frame, out)
            self.state = DONE
            return ("handled", out)
        if title is None:
            return None
        # §248/§249 星徽秘典四选一走特殊商店门：新星徽
        # 首遇暂停入库，已知件按策略需求选（profile 主/
        # 交叉羁绊>羁绊人员互信息>瞎选首件，不写偏序）；
        # one_off_override 显式指定优先。恢复放行
        # proceed_once 不知选哪张仍暂停，不落原生盲选。
        if title == "星徽秘典" or _title_kind == "emblem_codex":
            from custom.core.special_shop import (
                choose_emblem_codex_one_off,
                choose_emblem_codex_strategy, gate_special_shop)
            verdict = gate_special_shop(
                game, frame, "emblem_codex")
            if verdict.get("action") == \
                    "choose_one_off_override":
                out = choose_emblem_codex_one_off(
                    game, frame, verdict)
                _arm_shop_after_choice(game, frame, out)
                self.state = DONE
                return ("handled", out)
            if verdict.get("action") == \
                    "choose_strategy_demand":
                out = choose_emblem_codex_strategy(
                    game, frame, verdict)
                _arm_shop_after_choice(game, frame, out)
                self.state = DONE
                return ("handled", out)
            from custom.core.pause import inspect_pause
            inspect_pause(
                "emblem_codex_undecided", game=game,
                shop="emblem_codex", stage=_stage(frame),
                gate_action=verdict.get("action"))
            return ("handled", frame)
        # §219 未知选择标题首遇暂停入库，不落上游盲选；
        # 已知三类标题走既有 handler/领域登记。
        if title not in ("遭遇节点", "补给阶段", "投资环境") \
                and title not in self._investment_choices():
            from custom.core.special_shop import gate_special_shop
            gate_special_shop(game, frame, "unknown_choice",
                              options=[title])
            return None
        # 只在 elation 基座接管；bond_farm 走上游。mode 读失败
        # pause+raise，不静默当非基座落回上游。
        from custom.core.mode import elation_base_mode
        if not elation_base_mode():
            return None
        if title == "遭遇节点":
            self.state = ENCOUNTER
            return self._run_handler(game, frame, board, state,
                                     "encounter", title)
        if title == "补给阶段":
            self.state = RECRUIT
            return self._run_handler(game, frame, board, state,
                                     "recruit", title)
        if title == "投资环境" or title in self._investment_choices():
            self.state = INVESTMENT
            if is_opening_page(game, frame, board, title):
                self.state = OPENING
                self._hist("choice_opening", stage=_stage(frame),
                           title=title)
                return ("opening", frame)
            # §54：门没过记 opening_gate_skip（stage、title、board 是否
            # 为空、flag 值），便于定位“刷环境失效”；hist 是 proc_history
            # 的 _proc_hist(func, **detail)，按本文件现有用法写（无 ok）。
            try:
                _flag = getattr(game, "_custom_just_abandoned", False)
            except Exception:
                _flag = None
            self._hist("opening_gate_skip", stage=_stage(frame),
                       title=title, board_none=board is None,
                       just_abandoned=_flag)
            return self._run_handler(game, frame, board, state,
                                     "investment", title)
        return None

    def _run_handler(self, game, frame, board, state, kind, title):
        """调 handler（2 元组接口不动）；失败/异常进 PAUSED。"""
        try:
            from custom.core import coin_actions as _ca
            fn = {"encounter": _ca.handle_encounter,
                  "recruit": _ca.handle_recruit,
                  "investment": _ca.handle_investment}[kind]
        except Exception as exc:
            self._hist("choice_handler_error", stage=_stage(frame),
                       title=title, kind=kind, error=repr(exc)[:160])
            return self._pause_and_raise(frame, title, kind, "import_error")
        try:
            if kind == "encounter":
                out_frame, handled = fn(game, frame,
                                        stage=_stage(frame), state=state)
            else:
                out_frame, handled = fn(game, frame, board, state)
        except Exception as exc:
            self._hist("choice_handler_error", stage=_stage(frame),
                       title=title, kind=kind, error=repr(exc)[:160])
            return self._pause_and_raise(frame, title, kind, "handler_error")
        if handled:
            # §496 招募预期由 handle_recruit 确认关闭处单点
            # 武装（shop_status.arm_shop_after_recruit），
            # 本路与 strategy cycle_step 守卫路同口径，
            # 此处不重复武装。
            if kind != "recruit":
                _arm_shop_after_choice(game, frame, out_frame)
            self.state = DONE
            return ("handled", out_frame)
        # 返 False：重读返回帧——仍在该 CHOICE 标题上即 handler 见过页但未
        # 处理（无选/失败）→ PAUSED；已不在该标题上即 handler 没见过页
        # → 不接管（返 None，_choose 照旧走上游）。
        try:
            still = _title(out_frame) == title
            if not still and kind in ("investment", "encounter"):
                # §245/§255 标题强证据仍在场即 handler 见过
                # 页未处理，进 PAUSED 暂停，不落原生盲选。
                # 身份须与 kind 对应，别的浮层不冒充本页。
                from custom.core.title_classify import \
                    choice_overlay_kind
                _pg = getattr(out_frame, "page", None)
                _pg = getattr(_pg, "value", _pg)
                _still_kind = choice_overlay_kind(out_frame, _pg)
                still = (_still_kind == "encounter"
                         if kind == "encounter" else
                         _still_kind in ("investment_strategy",
                                         "investment_env"))
        except Exception:
            still = False
        if still:
            return self._pause_and_raise(out_frame, title, kind, "not_handled")
        return None

    def _pause_and_raise(self, frame, title, kind, reason):
        self.state = PAUSED
        self._hist("choice_pause", stage=_stage(frame),
                   title=title, kind=kind, reason=reason)
        # §101 第二块：choice 暂停 不落回上游——pause 后 raise。
        from custom.core import coin_actions as _ca
        from custom.core.pause import inspect_pause
        inspect_pause("choice_pause", stage=_stage(frame),
                       title=title, kind=kind, fb_reason=reason)
        raise _PausedError("choice_pause:%s:%s" % (kind, reason))


# 模块级别名（与类属性同一批串；测试与 L2 引用都用 Class.<NAME> 形式，
# 4b 的教训：L1 新模块凡被 L2 以 Class.X 引用，离线测试必须按 L2 引用
# 形式取一遍）。
ENTER = ChoiceMachine.ENTER
ENCOUNTER = ChoiceMachine.ENCOUNTER
RECRUIT = ChoiceMachine.RECRUIT
INVESTMENT = ChoiceMachine.INVESTMENT
OPENING = ChoiceMachine.OPENING
PAUSED = ChoiceMachine.PAUSED
DONE = ChoiceMachine.DONE
