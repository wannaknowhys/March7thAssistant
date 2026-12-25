"""§179 执行器全拆碎：status 前置 → 意图 → 执行 → 感知更新 → 契约验证。

用户令（2026-12-15 23:03）：找现在所有的执行器，全拆碎了，变成
status 前置条件符合则构造意图，执行器执行意图后调用感知器更新
status 验证结果符合契约。

病根链：§178 坐标缓存跨状态转移失效（缓存是状态却被当感知）、
22:01 deploy_verify 与卖人竞态（验证未收尾，另一意图改了
被验证对象）。共同形状：执行器自己读、自己点、自己验、自己改
记账，四件事缠在一个函数里，中间没有 status 快照作唯一真相，
也没有「验证期间对象不许被别的意图动」的互斥。

新契约（所有执行器统一）：
1. 意图构造（决策层，纯）：status 前置条件符合才构造 Intent。
   Intent 是普通数据 + 三个纯谓词/回调槽：precondition(status)
   前置、postcondition(before, after) 后置契约、label/detail。
   意图不带输入坐标身份复核（§133），坐标在 plan 槽。
2. 执行（执行层，无脑）：run_intent 是唯一入口。先拿当前 status
   快照验 precondition，不符 → 不发输入、log+pause（意图过期，
   回上层重感知重算，不续旧意图）。符合 → 调 act() 发输入
   （act 只做输入，不读像素判定、不改记账）。
3. 感知更新（感知层）：act 返回后立刻 sense() 取 fresh 帧 →
   新 status 快照。旧 status 代次过期，禁止再用。
4. 契约验证：postcondition(before, after) 判效果。符合 → log
   intent_verified 返 (frame, after, receipt)。不符/感知失败 →
   log intent_contract_fail + inspect_pause + 抛
   IntentContractError（_m7a_paused），恢复后从根重展开。
5. 互斥：run_intent 期间全局单意图锁（_ACTIVE）。验证未收尾时
   任何嵌套/并发意图构造执行直接拒（log+pause），22:01 竞态
   结构上不可能：卖人意图在 deploy 意图验证期间展开即被拦。
   顺序意图（父意图 act 内展开子意图）须显式 nested=True 且父
   意图后置契约包含子意图效果——默认禁止，先拆平再说。

status 快照：不新造类型。before/after 是调用方感知器产出的
status 对象（GameState / board / frame 派生 dict 皆可），契约
谓词只读它。sense() 返 (frame, status)。
"""

import threading

_LOCK = threading.RLock()
_ACTIVE = {"intent": None, "depth": 0}


class IntentContractError(RuntimeError):
    _m7a_paused = True


class IntentPreconditionError(IntentContractError):
    """前置不符：意图已过期，不发输入。"""


def _log(action, ok=True, **detail):
    try:
        from custom.core import coin_actions
        coin_actions._log(action, ok, **detail)
    except Exception:
        pass


class Intent:
    """意图：status 前置符合才构造，执行后感知验证后置契约。

    kind/label: 标识；detail: 普通数据（log 用，无回调）。
    precondition(status)->bool: 执行前对当前 status 快照的门。
    act()->frame|None: 只发输入（无脑执行），不判定不记账。
    sense()->(frame,status): 执行后感知器更新 status。
    postcondition(before,after)->bool: 效果契约，只看 status 变化。
    四槽缺一构造即拒——没有前置/后置的执行器不许存在。
    """

    __slots__ = ("kind", "label", "detail", "precondition", "act",
                 "sense", "postcondition")

    def __init__(self, kind, label, *, precondition, act, sense,
                 postcondition, detail=None):
        for name, fn in (("precondition", precondition), ("act", act),
                         ("sense", sense),
                         ("postcondition", postcondition)):
            if not callable(fn):
                raise TypeError(f"Intent {kind}/{label} 缺 {name}")
        self.kind = kind
        self.label = label
        self.detail = dict(detail or {})
        self.precondition = precondition
        self.act = act
        self.sense = sense
        self.postcondition = postcondition

    def detail_dict(self):
        return {"kind": self.kind, "label": self.label, **self.detail}


def active_intent():
    return _ACTIVE["intent"]


def run_intent(intent, status, *, game=None, nested=False):
    """唯一执行入口：前置门 → 执行 → 感知更新 → 契约验证。

    status: 当前 status 快照（意图构造所依据的那份）。
    返 (frame, after_status, receipt)。
    前置不符/契约不符/感知失败/互斥冲突：log+pause+抛
    IntentContractError，绝不静默返 False 让调用方猜。
    """
    with _LOCK:
        if _ACTIVE["intent"] is not None and not nested:
            other = _ACTIVE["intent"]
            _log("intent_mutex_conflict", False,
                 **intent.detail_dict(),
                 active_kind=other.kind, active_label=other.label)
            from custom.core.pause import inspect_pause
            inspect_pause("intent_mutex_conflict", game=game,
                           **intent.detail_dict(),
                           active_kind=other.kind,
                           active_label=other.label)
            raise IntentContractError(
                f"intent_mutex_conflict:{intent.kind}/{intent.label}"
                f" active={other.kind}/{other.label}")
        # 前置门：status 不符意图过期，不发输入。
        # §340 证据欠账：失败 log/暂停必须带实际 page/stage，
        # 否则只知不符不知哪一路读错（13:17:53 关店暂停实锤：
        # 截图商店开着 3-4，log 无实际读数无法定性）。
        _actual = {"actual_page": status_page(status),
                   "actual_stage": _status_stage(status)}
        try:
            pre_ok = bool(intent.precondition(status))
        except Exception as exc:
            pre_ok = False
            _log("intent_precondition_error", False,
                 **intent.detail_dict(), **_actual,
                 error=repr(exc)[:200])
        if not pre_ok:
            _log("intent_precondition_fail", False,
                 **intent.detail_dict(), **_actual)
            from custom.core.pause import inspect_pause
            inspect_pause("intent_precondition_fail", game=game,
                           **intent.detail_dict(), **_actual)
            raise IntentPreconditionError(
                f"intent_precondition_fail:{intent.kind}/{intent.label}")
        prev = _ACTIVE["intent"]
        _ACTIVE["intent"] = intent
        _ACTIVE["depth"] += 1
        try:
            frame = intent.act()
            # 感知更新：fresh 帧 → 新 status，旧快照过期
            sensed_frame, after = intent.sense()
            if sensed_frame is not None:
                frame = sensed_frame
            try:
                post_ok = bool(intent.postcondition(status, after))
            except Exception as exc:
                post_ok = False
                _log("intent_postcondition_error", False,
                     **intent.detail_dict(), error=repr(exc)[:200])
            if not post_ok:
                # §415: 子条件明细——after 快照原样入 log，卖出失败能分清
                # 「槽位仍是本人/变成别人/感知None」哪条子条件挂。
                _log("intent_contract_fail", False,
                     **intent.detail_dict(),
                     before=repr(status)[:300], after=repr(after)[:300])
                from custom.core.pause import inspect_pause
                inspect_pause("intent_contract_fail", game=game,
                               **intent.detail_dict())
                raise IntentContractError(
                    f"intent_contract_fail:{intent.kind}/{intent.label}")
            receipt = {"kind": intent.kind, "label": intent.label,
                       "verified": True, **intent.detail}
            _log("intent_verified", True, **receipt)
            return frame, after, receipt
        finally:
            _ACTIVE["depth"] -= 1
            _ACTIVE["intent"] = prev


def _status_stage(status):
    """status 快照取 stage（GameState.data/dict/frame 三形统一）。"""
    if status is None:
        return None
    if isinstance(status, dict):
        return status.get("stage")
    data = getattr(status, "data", None)
    if data is not None:
        return getattr(data, "stage", None)
    return getattr(status, "stage", None)


def frame_status(game, frame):
    """感知器 status 快照：fresh 帧 → GameState（读不到退化为帧字段 dict）。"""
    if frame is None:
        return {"frame": None, "page": None, "stage": None}
    try:
        from custom.core.game_state import derive_game_state
        return derive_game_state(game, frame)
    except Exception:
        page = getattr(frame, "page", None)
        return {"frame": frame,
                "page": getattr(page, "value", page),
                "stage": getattr(frame, "stage", None)}


def status_page(status):
    """status 快照取页名（GameState/dict/frame 三形统一）。"""
    if status is None:
        return None
    if isinstance(status, dict):
        page = status.get("page")
        return getattr(page, "value", page)
    ui = getattr(status, "ui", None)
    if ui is not None:
        return getattr(ui, "page", None)
    page = getattr(status, "page", None)
    return getattr(page, "value", page)
