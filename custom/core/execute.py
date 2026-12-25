"""§133 执行层解耦：输入位置、无脑执行、感知校验。

病根（2026-12-15 03:40 爻光案）：执行层 locate 拿决策层还原名
「爻光」去新帧 offers 里按 (name,cost,column) 找卡，新帧 OCR 名
还是「光」，恒不命中，点击一次没发，异常被 prepare 吞成
recoverable，pending 未登记，带 59 金出战。执行耦合了身份判定：
感知已在 tagged union 分类时用四路重合证完身份，执行又用最弱的
一路（OCR 名字相等）复核一遍，复核口径比原判定还严且错位。

新契约三段，互不越界：
1. 决策层产出 TapPlan/DragPlan——只有位置和标签，不带名字身份。
   位置来自感知帧上那张卡的 point（分类时已确知）。
2. 执行层无脑执行：locate 无条件返计划位置（不查名字/金币/页面
   身份），_action 发输入并记 sent 回执。执行层唯一失败是输入
   没发出去（sent=0）或 verify 超时。
3. 感知校验：verify 谓词只看效果证据（栏位售空/金币变化/页面
   变化），不看名字。校验失败 log execute_verify_fail +
   inspect_pause + 抛 ExecuteVerifyError（带 _m7a_paused，恢复后
   prepare 重感知重算，不续旧计划）。

pending（未执行意图登记）与本模块关系：意图在 press 前登记、
回执确认后才清；执行抛错时 pending 保留，prepare 复评不许用
bought=False 历史旗推翻意图带钱出战（§112/§133）。

§179 迁移：execute_tap 改走 contracts.run_intent（前置门→act→
sense→后置契约，互斥锁）。precondition 用当前 frame/status 真实
条件（frame 非空、plan.point 为二元位置；TapPlan 无预期页，不
臆造 page 门）；act 只发输入（上游 _action 的 locate/send/等待
verify 仍在 act 内——_action 是上游黑箱，attempts/seconds/retry
语义不在 staging 内，拆单发会丢重试口径，故 act 边界划在
_action 调用，见 §179 报告）；sense 用 act 返回帧
frame_status/derive_game_state 产新 status；postcondition 用原
verify 谓词对 after 帧复核。签名/返回不变；前置/契约/互斥失败
由 run_intent log+pause 后翻译回 ExecuteVerifyError（不二次
pause），_action 自身失败保持原 log+pause+ExecuteVerifyError。
"""


class ExecuteVerifyError(RuntimeError):
    _m7a_paused = True


class StaleIntentError(ExecuteVerifyError):
    """§479 未发送陈旧意图：原生守卫 attempts=0 未发输入即抛
    ActionUnready（合法转场后页面已变、意图基于旧帧）。与真
    验证失败（已发送/效果不符）区分：不暂停，调用方重新
    感知重算。仅 execute_tap(stale_ok=True) opt-in 启用，
    其余调用方保持原 log+pause 语义。"""
    _m7a_paused = False
    _m7a_stale = True


def _log(action, ok=True, **detail):
    try:
        from custom.core import coin_actions
        coin_actions._log(action, ok, **detail)
    except Exception:
        pass


def _contracts():
    """取 contracts 模块（§179 唯一执行入口）。

    live 走 custom.core.contracts；离线直载本文件（test_133 式，
    custom 包为桩、无 contracts 子模块）时按同目录文件加载并登记
    进 sys.modules，保证 execute/actions/pointer 共用同一把互斥
    锁（各载一份副本会把互斥拆成三把）。
    """
    import sys

    mod = sys.modules.get("custom.core.contracts")
    if mod is not None:
        return mod
    try:
        from custom.core import contracts as mod
        return mod
    except Exception:
        pass
    import importlib.util
    import os

    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "contracts.py")
    spec = importlib.util.spec_from_file_location(
        "custom.core.contracts", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["custom.core.contracts"] = mod
    spec.loader.exec_module(mod)
    return mod


def _status(contracts, game, frame, *, derive=False):
    """frame → status 快照（frame 本体 + page/stage）。

    derive=True 只在 sense 用：derive_game_state 不是纯函数
    （mode 配置读不到会 inspect_pause+截图，choice/hooks 上下
    文懒读），before 快照再 derive 一遍会把副作用翻倍且前置门
    只需 frame/page/stage/available。sense 按 §179 用 act 返回
    帧 derive 新 status。
    """
    page = getattr(frame, "page", None)
    return {"frame": frame,
            "page": getattr(page, "value", page),
            "stage": getattr(frame, "stage", None),
            "state": contracts.frame_status(game, frame)
            if derive else None}


class TapPlan:
    """单点输入计划：位置+标签，无身份。"""
    __slots__ = ("point", "label")

    def __init__(self, point, label):
        if point is None:
            raise ValueError("TapPlan point is None: " + str(label))
        self.point = tuple(point)
        self.label = label

    def detail(self):
        return {"point": list(self.point), "label": self.label}


class DragPlan:
    __slots__ = ("start", "end", "label")

    def __init__(self, start, end, label):
        if start is None or end is None:
            raise ValueError("DragPlan endpoint None: " + str(label))
        self.start = tuple(start)
        self.end = tuple(end)
        self.label = label

    def detail(self):
        return {"start": list(self.start), "end": list(self.end),
                "label": self.label}


def execute_tap(game, frame, plan, verify, message, *,
                seconds=8, attempts=1, game_for_pause=None,
                same_view=None, stale_ok=False):
    """无脑点 plan.point，verify(frame)->bool 感知校验效果。

    返回 (frame, receipt)；receipt={sent, verified, label, point}。
    输入未发/校验超时：log + inspect_pause + 抛
    ExecuteVerifyError，绝不静默返 False 让调用方猜。"""
    contracts = _contracts()
    sent = {"v": False}
    result = {}

    def locate(f):
        return (plan.point,)

    def send(f, point, *, mark_sent):
        # §138 原生 _dispatch_input 在点击已发出后调
        # mark_sent(dispatched_at)；旧 mark() 无参抛 TypeError，
        # 点击其实已落地（04:28:54 翡翠金 64→59）却记
        # sent=False+「暂未发送输入」假回执。透传 dispatched_at。
        def mark(dispatched_at=None):
            sent["v"] = True
            try:
                mark_sent(dispatched_at)
            except TypeError:
                mark_sent()
        return game._tap(f, point, mark_sent=mark)

    def precondition(status):
        point = getattr(plan, "point", None)
        return (status.get("frame") is not None
                and point is not None and len(point) == 2)

    def act():
        # act 只发输入：上游 _action 内 locate/send/verify 等待与
        # attempts 重试是黑箱口径，整段作 act（见模块头 §179）。
        # _action 失败保持原语义：log+pause+ExecuteVerifyError，
        # 已暂停/终端异常原样上抛。
        try:
            # §226 same_view：调用方给出更稳定的同一视图
            # 谓词（如标题 kind）时透传原生 _action，替代
            # action_context=(page,stage,choice)——stage
            # 读数跳变（None->1-9）曾使武装箱选件恒
            # same_context=False、sent=0 超时暂停。
            _kw = {"same_view": same_view} if same_view else {}
            out = game._action(frame, locate, send, verify, message,
                               seconds=seconds, attempts=attempts,
                               **_kw)
        except Exception as exc:
            if getattr(exc, "_m7a_paused", False) or \
                    type(exc).__name__.endswith("TerminalError"):
                raise
            if stale_ok and not sent["v"] and \
                    type(exc).__name__.endswith("ActionUnready"):
                # §479 未发送陈旧意图：输入一次没发、页面已
                # 合法转场。log 带 sent/初始页/新鲜页，不暂停，
                # 抛 StaleIntentError 交调用方重新感知重算。
                _init_page = getattr(getattr(frame, "page", None),
                                     "value",
                                     getattr(frame, "page", None))
                _fresh_page = None
                try:
                    from custom.core import coin_actions as _ca479
                    _ff = _ca479._fresh_frame(game, 0.5)
                    if _ff is not None:
                        result["frame"] = _ff
                        _fresh_page = getattr(
                            getattr(_ff, "page", None), "value",
                            getattr(_ff, "page", None))
                except Exception:
                    pass
                _log("execute_stale_intent", True, **plan.detail(),
                     sent=False, initial_page=_init_page,
                     fresh_page=_fresh_page,
                     error=repr(exc)[:200])
                raise StaleIntentError(
                    f"execute_stale_intent:{plan.label}"
                    f":initial={_init_page}:fresh={_fresh_page}"
                ) from exc
            _log("execute_verify_fail", False, **plan.detail(),
                 sent=sent["v"], error=repr(exc)[:200])
            from custom.core.pause import inspect_pause
            inspect_pause("execute_verify_fail",
                           game=game_for_pause or game,
                           **plan.detail(), sent=sent["v"],
                           error=repr(exc)[:200])
            raise ExecuteVerifyError(
                f"execute_verify_fail:{plan.label}:sent={sent['v']}"
            ) from exc
        result["frame"] = out
        return out

    def sense():
        after = result.get("frame")
        return after, _status(contracts, game, after, derive=True)

    def postcondition(before, after):
        after_frame = after.get("frame")
        return after_frame is not None and bool(verify(after_frame))

    intent = contracts.Intent(
        "tap", plan.label, precondition=precondition, act=act,
        sense=sense, postcondition=postcondition,
        detail={"point": list(plan.point), "message": message,
                "seconds": seconds, "attempts": attempts})
    try:
        out, _after, _receipt = contracts.run_intent(
            intent, _status(contracts, game, frame),
            game=game_for_pause or game)
    except contracts.IntentContractError as exc:
        # 前置/契约/互斥失败：run_intent 已 log+pause，此处只把
        # 异常类型翻译回原 ExecuteVerifyError，不二次 pause。
        _log("execute_verify_fail", False, **plan.detail(),
             sent=sent["v"], error=repr(exc)[:200])
        raise ExecuteVerifyError(
            f"execute_verify_fail:{plan.label}:sent={sent['v']}"
            f":{exc}") from exc
    receipt = {"sent": sent["v"], "verified": True,
               "label": plan.label, "point": list(plan.point)}
    _log("execute_receipt", True, **receipt)
    return out, receipt
