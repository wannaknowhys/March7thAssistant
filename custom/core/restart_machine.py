"""`_restart_match` 重开机器（状态机重构步骤 6）。

`_restart_match` 本来就是一台状态机，只是状态藏在 `for _restart_round`
循环 + inline if（§三十 CHOICE 先处理、§三十二商店先收）里，失败靠
`except CurrencyWarsRecoverable → CurrencyWarsUnavailable` 抛错——
run a11f（2026-11-30 01:31，1-2 第 7 次弃局）就是这么死的：ESC 发 1 次、
退出确认始终没出现、最后识别为备战，`_restart_match` 抛错而不是返
`(frame, False)`，`_play_with_restarts` 不接 `CurrencyWarsUnavailable`，
run 直接失败（见 plan MD 步骤 6 设计注记的已钉死下游路径）。步骤 6 把
状态显式化：ESC 失败重试 2 次后 RETURN（带原因的大声记 log），caller
收到 ended=False 即 `resume_current` 续旧局，loop 不死。

状态：ENTER → CHOICE / SHOP → EXIT_PROMPT → ESC → VERIFY_EXIT →
REOPEN → VERIFY_BOARD → DONE；另 RETURN（ended=False + 记明原因，
不静默返 False）。CHOICE/SHOP 是状态不是 inline if：CHOICE 调既有
`_choose`（走步骤 5 的 ChoiceMachine），SHOP 调 `_close_shop`，处理完
回 EXIT_PROMPT；轮数上限沿用现行 2 轮。`can_exit` 由 `_play_with_restarts`
原样传入，机器在 EXIT_PROMPT 对 fresh 感知帧显式调用求值（感知谓词），
不再把闭包交给 `_action` 当等待前置条件；`can_exit` 本体与其他调用点
不动。`advanced` 是现行 `_restart_match` 内闭包的原样（退出页集合或
`recovered(f)`，另 `require_same_origin` 且未发 ESC 时 `can_exit` 假
即算 advanced）。VERIFY_EXIT 验原生退出提示（`_native_exit_prompt`）：
提示框在 → 结算旧局 → REOPEN；不在 → 重发 ESC（总计 ≤2 次，与现行
attempts=2 一致）→ 仍不在 → RETURN。REOPEN 用
`_enter_with_recovery(resume=False)` 不动；VERIFY_BOARD 确认新局已进入
（`_can_take_over` 或 `mode_confirmed`），否则抛
`CurrencyWarsUnavailable`（现行行为）。

`hist` 是上游写 proc_history 的函数，由 L2 在建机时传入——staging 不
直接写 proc_history，机器只攒事件、由传入的 hist 落盘，离线测试时传
stub 即可（同 prepare_machine/choice_machine 的做法）。`_observe` /
`_send_recovery_escape` 等抛错按现行传导（L2 wrapper 把
`CurrencyWarsRecoverable` 转 `CurrencyWarsUnavailable`），机器不吞；
`_choose`/`_close_shop` 抛错记 `restart_choice_error` /
`restart_shop_error` 后继续（现行 §三十/§三十二行为）。

§58B（2026-12-07）：EXIT_PROMPT 轮内再加两状态。REVEAL（节点说明页）：
先 `_run_reveal` 原样复用上游 `_click_to` + `reveal_button()` 点掉说明
面板（16 秒上限，连锁 kind 变了再点、上限 3 次/轮），落 BOARD 再走现行
ESC 流程；点掉失败直接 RETURN `reveal_dismiss_failed`（不发 ESC，退化
到 §58A）。BATTLE（战斗页）：`_run_battle` 等开场横幅（4 秒）→ ESC 开
暂停菜单（验 `find("撤退")`）→ pyautogui 点撤退（框架 `_tap` 拒点
BATTLE/UNKNOWN 页，见 `_click_point`）→ 等 END_MATCH_CONFIRM，落点
确认框即 advanced 真 → `_verify_and_reopen` 复用 `_settle_saved_match`
点「放弃并结算」；菜单不开/确认框不出则 RETURN `battle_pause_failed` /
`battle_retreat_failed`（loop 续旧局）。「暂时离开」没有任何调用点。

§58C（2026-12-07）：轮数解耦。旧 `for _round in range(MAX_ROUNDS)` 让
等待轮（can_exit 为假）与 ESC 轮共用 2 轮预算，verify 失败后 continue
只看 esc_count 不看剩余轮数——第 14 局 round 0 等待耗一轮、round 1
发 1 次 ESC 被吞后直接掉 `rounds_exhausted`，第二发没机会发。现改
`while esc_count < MAX_ESC and esc_attempt < MAX_ESC_ATTEMPTS`，预算
分三档：MAX_WAIT_ROUNDS（连续等待轮）、MAX_ESC（发送数）、
MAX_ESC_ATTEMPTS（尝试数，安全阀）；`rounds_exhausted` 被结构消除，
ESC 发不出去时返新原因 `esc_not_sent`。BOARD 路发 ESC 前等
BOARD_ESC_SETTLE（2.0 秒）让画面稳定；VERIFY_EXIT 改时间制
（VERIFY_TOTAL_SECONDS / VERIFY_POLL_SECONDS）。
"""

import time

# §179 意图契约本地入口：status 前置（路由页/stage/来源门）→
# act 原调用无脑执行 → sense 返回帧 derive（无返回帧则 _observe，
# 或调用方 sense 闭包复用原等待/观察序列）→ postcondition 页/
# stage/效果（after 帧非空且页已知、或与 before 不同、或目标页；
# 不恒真）。签名/返回值/act 异常原样透传；前置/后置不符由
# run_intent log+pause+抛 IntentContractError（_m7a_paused）。
# 复合回调执行器（_choose/_play/_restart_match 等内含子意图）与
# 他文件执行器（execute_tap/drag_action/click_point）不在此包裹，
# 否则单意图互斥必冲突——见 §179 子任务3 报告清单。
def _intent_call(game, frame, kind, label, act, *, pages=None,
                 stage=None, target_pages=None, detail=None,
                 sense=None, precondition=None, postcondition=None,
                 sensed=None):
    from custom.core.contracts import (Intent, frame_status,
                                       run_intent, status_page)
    from custom.core.game_state import KNOWN_PAGE_NAMES
    box = {}

    def _result_frame(result):
        if (isinstance(result, tuple) and result
                and hasattr(result[0], "page")):
            return result[0]
        return result if hasattr(result, "page") else None

    def _act():
        box["result"] = act()
        return _result_frame(box["result"])

    def _sense():
        if sense is not None:
            sensed_frame = sense(box.get("result"))
        else:
            sensed_frame = _result_frame(box.get("result"))
            if sensed_frame is None:
                sensed_frame = game._observe()
        box["sensed_frame"] = sensed_frame
        if sensed is not None:
            sensed["frame"] = sensed_frame
        return sensed_frame, frame_status(game, sensed_frame)

    def _pre(status):
        if frame is None or status is None:
            return False
        if pages is not None and status_page(status) not in pages:
            return False
        if stage is not None:
            data = getattr(status, "data", None)
            st = getattr(data, "stage", None) if data is not None \
                else status.get("stage") \
                if isinstance(status, dict) else None
            if st is not None and st != stage:
                return False
        return precondition(status) if precondition is not None else True

    def _post(before, after):
        if box.get("sensed_frame") is None or after is None:
            return False
        page = status_page(after)
        if page is None:
            return False
        if postcondition is not None:
            return bool(postcondition(before, after))
        if target_pages is not None:
            return page in target_pages
        return (page in KNOWN_PAGE_NAMES
                or page != status_page(before))

    run_intent(Intent(kind, label, precondition=_pre, act=_act,
                      sense=_sense, postcondition=_post,
                      detail=detail),
               frame_status(game, frame), game=game)
    return box["result"]


# §58C 轮数解耦：等待预算与 ESC 预算分开，各自独立计数。
# MAX_WAIT_ROUNDS：连续 can_exit 为假的等待轮上限（每 ESC 阶段内计，
# 发 ESC 时清零）；超限 → can_exit_false。
# MAX_ESC：ESC 总发送上限（现行 `_action` 的 attempts=2，不变）。
# MAX_ESC_ATTEMPTS：ESC 总尝试上限（含没发出去的），安全阀——
# `_send_recovery_escape` 恒返非 True 时防死循环；超限且一次也没发出
# → esc_not_sent。
# 旧 MAX_ROUNDS（等待轮与 ESC 轮共用）已删：等待轮偷 ESC 轮预算、
# verify 失败后 continue 不看剩余轮数，正是第 14 局 rounds_exhausted
# 的根子（见 §58C 设计）。
MAX_WAIT_ROUNDS = 2
MAX_ESC = 2
MAX_ESC_ATTEMPTS = 4

# `advanced` 的退出页集合（现行 `_restart_match` 内闭包的
# {END_MATCH_CONFIRM, MATCH_RESULT, HOME, MODES, RANK}，按 Page.value
# 的中文串比对，同 prepare_machine 的 `_page_name` 做法）。
_EXIT_PAGE_NAMES = frozenset({"结束旧对局确认", "对局结算",
                               "入画奇航首页", "模式选择", "职级选择"})
_CHOICE_PAGE_NAME = "节点选择"
_SHOP_PAGE_NAME = "商店"
_REVEAL_PAGE_NAME = "节点说明"
_BATTLE_PAGE_NAME = "战斗"
_BOARD_PAGE_NAME = "备战"
_END_MATCH_CONFIRM_PAGE_NAME = "结束旧对局确认"
# 战斗暂停菜单「撤退」按钮中心（2026-12-07 探针实测，1920x1080）。
_RETREAT_POINT = (1225, 982)
# `frame.find("收起", area=ui.BOARD_SHOP)` 的区域；首选懒 import 上游
# ui 的 BOARD_SHOP，失败时用此快照值（2026-12-02 自框架源码核对）。
_BOARD_SHOP_AREA = (1548, 945, 1696, 1012)


def _click_point(point):
    """点一个固定坐标（pyautogui 真鼠标）。

    框架 `_tap` 拒点 BATTLE/CONFLICT/UNKNOWN 页（`currency_wars.py:487`，
    frame.page 在其内时抛 `CurrencyWarsActionUnready`），暂停菜单读
    UNKNOWN，故撤退点击走 pyautogui（探针已证可行），不用 `_click_to`。
    慢移 + 等 0.5 秒再点（Windows computer-use 规矩：lag >= 500ms，
    永不 0 lag）。`import pyautogui` 懒加载（离线测试无显示器时不
    import）；测试 monkeypatch 本函数。
    """
    import pyautogui
    x, y = point
    pyautogui.moveTo(x, y, duration=1.0)
    time.sleep(0.5)
    pyautogui.click(x, y)


def _page_name(frame):
    try:
        page = frame.page
        return getattr(page, "value", None) or str(page)
    except Exception:
        return None


def _stage(frame):
    try:
        return frame.stage
    except Exception:
        return None


def _board_shop_area():
    try:
        from tasks.weekly import currency_wars_ui as _ui
        return _ui.BOARD_SHOP
    except Exception:
        return _BOARD_SHOP_AREA


def _is_advanced(frame, *, escape_sent, require_same_origin, can_exit,
                 recovered):
    """现行 `advanced` 定义（`_restart_match` 内闭包，原样搬进机器）。

    `can_exit`/`recovered` 抛错时按「未到退出页」处理（现行 `_action`
    把 after() 的异常当未满足回执），不由本函数抛错。
    """
    if require_same_origin and not escape_sent:
        try:
            if not can_exit(frame):
                return True
        except Exception:
            pass
    if _page_name(frame) in _EXIT_PAGE_NAMES:
        return True
    if recovered is not None:
        try:
            return bool(recovered(frame))
        except Exception:
            return False
    return False


def _unavailable(message):
    """抛现行 `CurrencyWarsUnavailable`（REOPEN/VERIFY_BOARD 失败时）。

    上游异常类懒 import（机器模块零依赖）；import 失败时退化为
    RuntimeError（离线测试用 stub currency_wars.py 提供该类）。
    """
    try:
        from tasks.weekly.currency_wars import CurrencyWarsUnavailable
        return CurrencyWarsUnavailable(message)
    except Exception:
        return RuntimeError(message)


class RestartMachine:
    """`_restart_match` 重开的显式状态机（每 task 对象一个实例）。"""

    # 状态名（机器语言；L2 `_restart_match` 以 `_RestartMachine.<NAME>`
    # 引用，log 里记的就是这些串）。模块级同名常量见文件末尾别名。
    ENTER = "enter"
    CHOICE = "choice"
    SHOP = "shop"
    REVEAL = "reveal"
    BATTLE = "battle"
    EXIT_PROMPT = "exit_prompt"
    ESC = "esc"
    VERIFY_EXIT = "verify_exit"
    REOPEN = "reopen"
    VERIFY_BOARD = "verify_board"
    DONE = "done"
    RETURN = "return"

    # VERIFY_EXIT 时间制轮询（§58C）：单次总时长 VERIFY_TOTAL_SECONDS，
    # 间隔 VERIFY_POLL_SECONDS。提示框渲染要一点时间，单次 observe 可能
    # 赶在提示框出现前，故在总时长内轮询（测试可把这两个类属性置小加速）。
    VERIFY_TOTAL_SECONDS = 4.0
    VERIFY_POLL_SECONDS = 0.8

    # BOARD 路发 ESC 前的 settle 等待（§58C）：1-2 备战是转场后第一个
    # 备战点，横幅/浮层可能吞 ESC；2.0 秒盖短时浮层，更长的横幅由解耦后
    # 的第二发 ESC 兜底（测试可置 0）。
    BOARD_ESC_SETTLE = 2.0

    # BATTLE 状态的等待（§58B-BATTLE；测试可覆写为 0 加速）。
    # BANNER_WAIT：开场横幅约 3 秒吞 ESC，捕获 BATTLE 后等 4 秒再发。
    BATTLE_BANNER_WAIT = 4.0
    # MENU_SETTLE：ESC 后等暂停菜单渲染。
    BATTLE_MENU_SETTLE = 1.5
    # CONFIRM_WAIT：点撤退后等 END_MATCH_CONFIRM 的轮询上限。
    BATTLE_CONFIRM_WAIT = 10.0
    # 确认框轮询间隔（与探针的 0.5 秒轮询一致）。
    BATTLE_POLL_SECONDS = 0.5

    def __init__(self, hist):
        self._hist = hist
        self.state = ENTER

    @classmethod
    def for_game(cls, game, hist):
        machine = getattr(game, "_restart_machine", None)
        if machine is None:
            machine = cls(hist)
            game._restart_machine = machine
        return machine

    def dispatch(self, game, frame, *, can_exit, recovered, start_new,
                 owns_exit_prompt, require_same_origin):
        """重开：返回 (frame, ended)，与 `_restart_match` 原接口一致。

        ended=True：旧局已弃、新局已进入（或 start_new=False 时旧局已
        结算）；ended=False：旧局未弃（RETURN，原因见 restart_return），
        caller `_play_with_restarts` 收到后 `resume_current` 续旧局。
        """
        self.state = ENTER
        location = _stage(frame) or _page_name(frame)
        self._hist("restart_enter", stage=_stage(frame),
                   page=_page_name(frame))
        escape_sent = bool(owns_exit_prompt)
        esc_count = 0
        wait_round = 0
        esc_attempt = 0
        last_frame = frame
        # §58C：轮数解耦。循环条件即不变量——ESC 发送数（esc_count）与
        # 尝试数（esc_attempt）未到上限时循环必继续，VERIFY_EXIT 失败后
        # 只要 ESC 还有剩余就必有下一发，`rounds_exhausted` 被结构消除
        # （循环只经显式 RETURN 退出）。等待轮只增 wait_round，不碰
        # ESC 预算；发 ESC 时 wait_round 清零。
        while esc_count < MAX_ESC and esc_attempt < MAX_ESC_ATTEMPTS:
            # --- EXIT_PROMPT：fresh 感知帧，显式求值 can_exit ---
            # 每轮结构与现行 `_restart_match` 的 round 循环一致：CHOICE
            # 处理一次、SHOP 处理一次、advanced 判定、can_exit 判定、
            # ESC、VERIFY_EXIT。`can_exit` 假时只记等待轮、不耗 ESC
            # 预算，连续等待超限才 RETURN。
            self.state = EXIT_PROMPT
            frame = game._observe()
            if _page_name(frame) == _CHOICE_PAGE_NAME:
                self.state = CHOICE
                frame = self._run_choice(game, frame)
            if self._is_shop(frame):
                self.state = SHOP
                frame = self._run_shop(game, frame)
            if _page_name(frame) == _REVEAL_PAGE_NAME:
                self.state = REVEAL
                frame, reveal_failed, reveal_kind = self._dismiss_reveal(
                    game, frame)
                if reveal_failed:
                    return self._return(
                        frame, reason="reveal_dismiss_failed",
                        esc_count=esc_count, kind=reveal_kind)
            if _page_name(frame) == _BATTLE_PAGE_NAME:
                self.state = BATTLE
                frame, battle_escs, battle_fail = self._run_battle(
                    game, frame)
                esc_count += battle_escs
                if battle_escs:
                    escape_sent = True
                if battle_fail is not None:
                    return self._return(
                        frame, reason=battle_fail, esc_count=esc_count)
            if _is_advanced(frame, escape_sent=escape_sent,
                            require_same_origin=require_same_origin,
                            can_exit=can_exit, recovered=recovered):
                return self._verify_and_reopen(
                    game, frame, escape_sent=escape_sent,
                    esc_count=esc_count, start_new=start_new,
                    location=location)
            try:
                ok = bool(can_exit(frame))
            except Exception as exc:
                return self._return(
                    frame, reason="can_exit_error",
                    error=repr(exc)[:160], esc_count=esc_count,
                    esc_attempt=esc_attempt, wait_round=wait_round)
            if not ok:
                wait_round += 1
                self._hist("restart_wait", stage=_stage(frame),
                           page=_page_name(frame), wait_round=wait_round,
                           esc_count=esc_count, esc_attempt=esc_attempt,
                           can_exit=False)
                if wait_round >= MAX_WAIT_ROUNDS:
                    return self._return(
                        frame, reason="can_exit_false",
                        esc_count=esc_count, esc_attempt=esc_attempt,
                        wait_round=wait_round, can_exit=False)
                continue
            # --- ESC：BOARD 路先等画面稳定，再发一次，记 escape_sent ---
            waits_before = wait_round
            wait_round = 0
            if _page_name(frame) == _BOARD_PAGE_NAME and self.BOARD_ESC_SETTLE:
                time.sleep(self.BOARD_ESC_SETTLE)
            self.state = ESC
            esc_attempt += 1
            pressed = _intent_call(
                game, frame, "restart", "send_escape",
                lambda: game._send_recovery_escape(
                    frame, mark_sent=None),
                stage=_stage(frame),
                precondition=lambda s: bool(can_exit(frame)),
                detail={"stage": _stage(frame),
                        "page": _page_name(frame),
                        "esc_attempt": esc_attempt})
            if pressed is True:
                escape_sent = True
                esc_count += 1
            self._hist("restart_esc", stage=_stage(frame),
                       esc_count=esc_count, esc_attempt=esc_attempt,
                       wait_round=waits_before, page=_page_name(frame),
                       sent=bool(pressed is True))
            # --- VERIFY_EXIT：时间制轮询验 advanced ---
            self.state = VERIFY_EXIT
            verified, last_frame = self._verify_exit(
                game, escape_sent=escape_sent,
                require_same_origin=require_same_origin,
                can_exit=can_exit, recovered=recovered)
            if verified is not None:
                return self._verify_and_reopen(
                    game, verified, escape_sent=escape_sent,
                    esc_count=esc_count, start_new=start_new,
                    location=location)
            # verify 失败：循环条件保证 ESC 还有剩余时必再发一发；
            # 出循环即预算耗尽，按耗尽方分流（见循环后）。
        if esc_count >= MAX_ESC:
            return self._return(
                last_frame, reason="verify_exit_failed",
                esc_count=esc_count, esc_attempt=esc_attempt)
        return self._return(
            last_frame, reason="esc_not_sent",
            esc_count=esc_count, esc_attempt=esc_attempt)

    def _run_choice(self, game, frame):
        """CHOICE 状态：调既有 `_choose` 走完选择页（步骤 5 机器）。

        失败只记 `restart_choice_error` 后继续（现行 §三十行为：失败
        只记 warning，不炸重开）。返回处理后的帧（失败时返原帧）。
        """
        try:
            # §179 不包裹：_choose 复合执行器内含子意图（同 play_step）。
            return game._choose(frame)
        except Exception as exc:
            if getattr(exc, "_m7a_paused", False):
                raise
            self._hist("restart_choice_error", stage=_stage(frame),
                       error=repr(exc)[:160])
            return frame

    def _run_shop(self, game, frame):
        """SHOP 状态：调 `_close_shop` 收商店（现行 §三十二行为）。

        §163 弃局途中撞见商店开着先暂停留现场，恢复后才收店；
        pause 异常（停止指令）重抛不吞。失败只记
        `restart_shop_error` 后继续。返回处理后的帧。
        """
        from custom.core.shop_status import pause_unexpected_shop
        pause_unexpected_shop(game, frame, where="restart_abandon")
        try:
            return _intent_call(
                game, frame, "restart", "close_shop",
                lambda: game._close_shop(frame),
                stage=_stage(frame),
                precondition=lambda s: self._is_shop(frame),
                detail={"stage": _stage(frame),
                        "provenance_gate": "paused_then_resumed"})
        except Exception as exc:
            if getattr(exc, "_m7a_paused", False):
                raise
            self._hist("restart_shop_error", stage=_stage(frame),
                       error=repr(exc)[:160])
            return frame

    def _run_reveal(self, game, frame):
        """REVEAL 状态的一次点掉：原样复用上游点掉逻辑。

        即 `_play_step` 的 REVEAL 分支（`cw_live_9.py:5833–5839`）：
        `_click_to` + `reveal_button()`，16 秒上限，退出谓词为页在
        PLAY_PAGES 内且（已离 REVEAL，或仍在 REVEAL 但 kind 变了）。
        返回点掉后的帧。`reveal_button()` 为 None 时 `_click_to` 重试
        后抛错，由调用方（`_dismiss_reveal`）按失败语义处理，不在本
        函数内吞错。

        `PLAY_PAGES` 从上游 ui 模块取（不手抄页集合）；谓词用
        `_page_name`（中文串）比对——与上游的 Page 成员比对等价，且
        stub 帧（FakePage）也能测。`ui.point` 把 Label 转点位。
        """
        from tasks.weekly import currency_wars_ui as _ui
        previous = frame.reveal_kind
        play_names = frozenset(
            getattr(p, "value", None) or str(p) for p in _ui.PLAY_PAGES)
        return _intent_call(
            game, frame, "restart", "dismiss_reveal",
            lambda: game._click_to(
                frame,
                lambda f: _ui.point(f.reveal_button()),
                lambda f: _page_name(f) in play_names and (
                    _page_name(f) != _REVEAL_PAGE_NAME
                    or f.reveal_kind != previous),
                f"{previous}未确认转场",
                seconds=16),
            pages={_REVEAL_PAGE_NAME}, stage=_stage(frame),
            target_pages=play_names,
            detail={"stage": _stage(frame),
                    "reveal_kind": previous})

    def _dismiss_reveal(self, game, frame):
        """REVEAL 状态：同一轮内点掉说明面板（连锁 kind 变了再点）。

        返 `(frame, failed, kind)`：failed 为 False 时帧已离 REVEAL，
        交 dispatch 续走 advanced/can_exit；failed 为 True 时点掉失败
        （`_click_to` 抛错，或 3 次仍在 REVEAL），dispatch 直接 RETURN
        `reveal_dismiss_failed`。kind 为点掉前的 `reveal_kind`（供
        RETURN 附带，便于与 `verify_exit_failed` 区分）。
        上限 3 次是设计值：实测只见过单层与双层连锁。
        """
        kind = None
        for _ in range(3):
            kind = None
            try:
                kind = frame.reveal_kind
            except Exception:
                pass
            try:
                frame = self._run_reveal(game, frame)
            except Exception as exc:
                self._hist("restart_reveal_error", stage=_stage(frame),
                           kind=kind, error=repr(exc)[:160])
                return frame, True, kind
            self._hist("restart_reveal", stage=_stage(frame),
                       page=_page_name(frame), kind=kind)
            if _page_name(frame) != _REVEAL_PAGE_NAME:
                return frame, False, kind
        return frame, True, kind

    def _run_battle(self, game, frame):
        """BATTLE 状态：ESC 开暂停菜单 → 点撤退 → 等退局确认框。

        返 `(frame, esc_sent_count, fail_reason)`：frame 为最新帧；
        esc_sent_count 为本函数内按下的 ESC 数（0/1/2）；fail_reason
        为 None（成功到 END_MATCH_CONFIRM，或战斗已打完、交 dispatch
        正常处理）或 `"battle_pause_failed"` / `"battle_retreat_failed"`
        （失败，dispatch 直接 RETURN，loop 续旧局）。
        流程（§58B-BATTLE 设计）：等开场横幅 → ESC → 验菜单
        （`find("撤退")` / `find("战斗暂停")`）→ pyautogui 点撤退 →
        轮询等 END_MATCH_CONFIRM。确认框出现后 dispatch 续走 advanced
        → `_verify_and_reopen`（`_settle_saved_match` 点「放弃并结算」）。
        「暂时离开」没有任何调用点。
        """
        # 1. 等开场横幅（约 3 秒吞 ESC），再读 fresh 帧。
        if self.BATTLE_BANNER_WAIT:
            time.sleep(self.BATTLE_BANNER_WAIT)
        frame = game._observe()
        if _page_name(frame) != _BATTLE_PAGE_NAME:
            # 战斗已打完（NODE_RESULT / BOARD / MATCH_RESULT 等），不算
            # 失败，返帧交 dispatch 正常处理。
            return frame, 0, None
        # 2. 发 ESC 开暂停菜单（至多 2 次：首发 + 1 次重试）。
        esc_sent = 0
        menu_open = False
        for _ in range(2):
            _sensed = {}

            def _sense_menu(_result):
                if self.BATTLE_MENU_SETTLE:
                    time.sleep(self.BATTLE_MENU_SETTLE)
                return game._observe()

            pressed = _intent_call(
                game, frame, "restart", "battle_escape",
                lambda: game._send_recovery_escape(
                    frame, mark_sent=None),
                pages={_BATTLE_PAGE_NAME}, stage=_stage(frame),
                sense=_sense_menu, sensed=_sensed,
                detail={"stage": _stage(frame)})
            if pressed is True:
                esc_sent += 1
            frame = _sensed["frame"]
            if self._pause_menu_open(frame):
                menu_open = True
                break
            if _page_name(frame) != _BATTLE_PAGE_NAME and not self._is_unknown(frame):
                # ESC 后已离战斗（战斗打完或切到别的确定页），不算失败。
                return frame, esc_sent, None
        if not menu_open:
            self._hist("restart_battle", stage=_stage(frame),
                       page=_page_name(frame), menu_open=False,
                       landing=_page_name(frame))
            return frame, esc_sent, "battle_pause_failed"
        # 3. 点撤退，等 END_MATCH_CONFIRM（至多 2 次点击）。
        for _ in range(2):
            _sense_box = {}

            def _sense_confirm(_result):
                _sense_box["landed"] = self._wait_confirm(game)
                _sense_box["frame"] = (
                    _sense_box["landed"] or game._observe())
                return _sense_box["frame"]

            try:
                _intent_call(
                    game, frame, "restart", "battle_retreat_click",
                    lambda: _click_point(_RETREAT_POINT),
                    stage=_stage(frame),
                    precondition=lambda s: self._pause_menu_open(frame),
                    sense=_sense_confirm,
                    postcondition=lambda b, a: (
                        _sense_box.get("landed") is not None
                        or self._pause_menu_open(
                            _sense_box.get("frame"))
                        or _page_name(_sense_box.get("frame"))
                        not in (None, "未知页面")),
                    detail={"stage": _stage(frame),
                            "point": list(_RETREAT_POINT)})
            except Exception as exc:
                if getattr(exc, "_m7a_paused", False):
                    raise
                self._hist("restart_battle_error", stage=_stage(frame),
                           error=repr(exc)[:160])
                return frame, esc_sent, "battle_retreat_failed"
            landed = _sense_box.get("landed")
            if landed is not None:
                self._hist("restart_battle", stage=_stage(landed),
                           page=_page_name(landed), menu_open=True,
                           landing=_page_name(landed))
                return landed, esc_sent, None
            frame = game._observe()
            if _page_name(frame) != _BATTLE_PAGE_NAME and not self._is_unknown(frame):
                # 点撤退后已离战斗/菜单（意外落点），按失败走、不硬点。
                return frame, esc_sent, "battle_retreat_failed"
        self._hist("restart_battle", stage=_stage(frame),
                   page=_page_name(frame), menu_open=True,
                   landing=_page_name(frame))
        return frame, esc_sent, "battle_retreat_failed"

    @staticmethod
    def _is_unknown(frame):
        return _page_name(frame) == "未知页面"

    @staticmethod
    def _pause_menu_open(frame):
        """暂停菜单是否已开：帧内能找到「撤退」或「战斗暂停」任一。"""
        try:
            if frame.find("撤退") is not None:
                return True
        except Exception:
            pass
        try:
            if frame.find("战斗暂停") is not None:
                return True
        except Exception:
            pass
        return False

    def _wait_confirm(self, game):
        """轮询等 END_MATCH_CONFIRM 帧（BATTLE_CONFIRM_WAIT 上限）。

        到即返该帧；超时返 None。轮询间隔 BATTLE_POLL_SECONDS。
        """
        deadline = time.monotonic() + self.BATTLE_CONFIRM_WAIT
        while True:
            frame = game._observe()
            if _page_name(frame) == _END_MATCH_CONFIRM_PAGE_NAME:
                return frame
            if time.monotonic() >= deadline:
                return None
            time.sleep(self.BATTLE_POLL_SECONDS)

    def _is_shop(self, frame):
        """现行 §三十二的商店判定：page==SHOP 或 shop_open 或找得到
        「收起」（三者任一命中即收商店）。"""
        if _page_name(frame) == _SHOP_PAGE_NAME:
            return True
        try:
            if frame.shop_open:
                return True
        except Exception:
            pass
        try:
            if frame.find("收起", area=_board_shop_area()) is not None:
                return True
        except Exception:
            pass
        return False

    def _verify_exit(self, game, *, escape_sent, require_same_origin,
                     can_exit, recovered):
        """VERIFY_EXIT：时间制轮询验 advanced（§58C）。

        返 `(verified_frame_or_None, last_frame)`：verified 非 None 时
        帧已到退出页；None 时超时，last_frame 为最后一次 observe 的帧
        （供调用方 RETURN 附带）。总时长 VERIFY_TOTAL_SECONDS，间隔
        VERIFY_POLL_SECONDS；测试把 VERIFY_TOTAL_SECONDS 置小、
        VERIFY_POLL_SECONDS 置 0 加速（总时长 0 即单次 observe）。
        """
        deadline = time.monotonic() + self.VERIFY_TOTAL_SECONDS
        last_frame = None
        while True:
            frame = game._observe()
            last_frame = frame
            if _is_advanced(frame, escape_sent=escape_sent,
                            require_same_origin=require_same_origin,
                            can_exit=can_exit, recovered=recovered):
                return frame, frame
            if time.monotonic() >= deadline:
                return None, frame
            time.sleep(self.VERIFY_POLL_SECONDS)

    def _verify_and_reopen(self, game, frame, *, escape_sent, esc_count,
                           start_new, location):
        """VERIFY_EXIT 收尾：advanced 已真 → 验原生退出提示 → 结算 →
        REOPEN → VERIFY_BOARD。成功返 (frame, True)；未到提示框等情形
        RETURN (frame, False)（现行同样返 False，只是现在记明原因）。"""
        self.state = VERIFY_EXIT
        try:
            prompt = bool(game._native_exit_prompt(frame))
        except Exception:
            prompt = False
        try:
            result_set = game.result is not None
        except Exception:
            result_set = False
        if not escape_sent or not prompt or result_set:
            if result_set:
                reason = "result_set"
            elif not escape_sent:
                reason = "no_esc"
            else:
                reason = "no_exit_prompt"
            return self._return(frame, reason=reason,
                                esc_count=esc_count)
        # REOPEN：结算旧局（现行 `_settle_saved_match` + 弃局检查）。
        self.state = REOPEN
        frame = _intent_call(
            game, frame, "restart", "settle_saved_match",
            lambda: game._settle_saved_match(
                frame, current_match=True),
            stage=_stage(frame),
            precondition=lambda s: escape_sent and prompt
            and not result_set,
            detail={"stage": _stage(frame),
                    "page": _page_name(frame)})
        try:
            pending = bool(game._abandon_pending)
        except Exception:
            pending = False
        try:
            result_set = game.result is not None
        except Exception:
            result_set = False
        if not pending or result_set:
            return self._return(
                frame,
                reason="not_abandon_pending" if not pending
                else "result_set",
                esc_count=esc_count)
        game._abandon_pending = False
        game.in_match = False
        game.mode_confirmed = False
        if not start_new:
            self.state = DONE
            self._hist("restart_done", stage=_stage(frame), ended=True,
                       start_new=False, esc_count=esc_count)
            return frame, True
        reopened = _intent_call(
            game, frame, "restart", "enter_with_recovery",
            lambda: game._enter_with_recovery(frame, resume=False),
            stage=_stage(frame),
            precondition=lambda s: bool(
                start_new and escape_sent and prompt),
            detail={"stage": _stage(frame),
                    "page": _page_name(frame)})
        if reopened is None:
            raise _unavailable(
                f"{location} 旧对局已结束，未确认新对局成功进入")
        # VERIFY_BOARD：确认新局已进入，否则抛错（现行无此验，本步新增）。
        self.state = VERIFY_BOARD
        try:
            takeable = bool(game._can_take_over(reopened, resume=False))
        except Exception:
            takeable = False
        if not takeable:
            try:
                takeable = bool(game.mode_confirmed)
            except Exception:
                takeable = False
        if not takeable:
            raise _unavailable(
                f"{location} 旧对局已结束，新局帧不可接管"
                f"（page={_page_name(reopened)}）")
        self.state = DONE
        self._hist("restart_done", stage=_stage(reopened), ended=True,
                   start_new=True, esc_count=esc_count)
        return reopened, True

    def _return(self, frame, *, reason, esc_count=None, error=None,
                kind=None, **diag):
        """RETURN：ended=False + 记明原因（状态、当时 page、ESC 次数、
        原因），不静默返 False。caller 收到后 `resume_current` 续旧局。
        `kind` 仅 REVEAL 失败时附带（点掉前的 `reveal_kind`）。
        `**diag` 为轮次维诊断字段（§58C：wait_round / esc_attempt /
        can_exit），原样附进 restart_return。"""
        self.state = RETURN
        entry = {"stage": _stage(frame), "reason": reason,
                 "page": _page_name(frame)}
        if esc_count is not None:
            entry["esc_count"] = esc_count
        if error is not None:
            entry["error"] = error
        if kind is not None:
            entry["kind"] = kind
        entry.update(diag)
        self._hist("restart_return", **entry)
        return frame, False


# 模块级别名（与类属性同一批串；测试与 L2 引用都用 Class.<NAME> 形式，
# 4b 的教训：L1 新模块凡被 L2 以 Class.X 引用，离线测试必须按 L2 引用
# 形式取一遍）。
ENTER = RestartMachine.ENTER
CHOICE = RestartMachine.CHOICE
SHOP = RestartMachine.SHOP
REVEAL = RestartMachine.REVEAL
BATTLE = RestartMachine.BATTLE
EXIT_PROMPT = RestartMachine.EXIT_PROMPT
ESC = RestartMachine.ESC
VERIFY_EXIT = RestartMachine.VERIFY_EXIT
REOPEN = RestartMachine.REOPEN
VERIFY_BOARD = RestartMachine.VERIFY_BOARD
DONE = RestartMachine.DONE
RETURN = RestartMachine.RETURN
