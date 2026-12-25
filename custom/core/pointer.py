"""§106 停鼠原语：重读感知前把指针 park 到中性位。

bench4 真珠实锤（§105）：动作后鼠标停在 bench 卡上，hover 上抬
使星标移出 ROI，重读新帧同病——退避只换帧不换扰动环境等于白等。
原生 game._park_pointer 每节点只 park 一次（pointer_parked_stage
锁存），后续动作把鼠标带回卡区后无人再 park。本原语重置锁存后
复用原生 park（移左上角+settle），供一切「动作后重读」路径统一
调用：stars/hp 退避、棋盘重读、商店 offers 重读等。

park 失败不吞：log park_fail 并返回 False，调用方决定退避/暂停；
暂停/终端异常原样上抛。返回 True=已 park。

§179 迁移：park 改走 contracts.run_intent（前置门→act→sense→
后置契约，互斥锁）。前置=game 非空（stage 可为 None，调用方
有传 None 的真实路径，不臆造 stage 门）；act 只发输入（重置
锁存+原生 _park_pointer，失败 log park_fail 记 outcome=False）；
sense 不另取帧（park 本就是重读前移鼠，调用方紧接着自取
fresh 帧，此处 _observe 只多一次截图+checkpoint），status 记
parked outcome；后置契约=outcome 已如实记录（True/False）。
park 失败是调用方按 False 决定退避的正常信号，不升级成
pause——成功契约会把每次 park 失败都停成人工暂停，与原语义
及 deployment/prepare/hooks 三处调用方口径冲突。game=None
属意图构造错误，前置不符 log+pause+抛（原为 AttributeError
被吞返 False，无调用方传 None）。
"""


def _contracts():
    """取 contracts 模块（§179 唯一执行入口）。

    live 走 custom.core.contracts；离线直载本文件（test_106 式，
    custom 包为桩、无 contracts 子模块）时按同目录文件加载并
    登记进 sys.modules，保证 execute/actions/pointer 共用同一
    把互斥锁。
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


def park(game, stage=None, reason=None, missing=None):
    contracts = _contracts()
    result = {}

    def precondition(status):
        return status.get("game") is not None

    def act():
        try:
            game.pointer_parked_stage = None
            game._park_pointer(stage)
            result["parked"] = True
        except Exception as exc:
            if getattr(exc, "_m7a_paused", False) or \
                    type(exc).__name__.endswith("TerminalError"):
                raise
            try:
                from custom.core import coin_actions as _ca
                _ca._log("park_fail", False, stage=stage, reason=reason,
                         missing=sorted(missing) if missing else None,
                         error=repr(exc)[:200])
            except Exception:
                pass
            result["parked"] = False
        return None

    def sense():
        return None, {"frame": None, "parked": result.get("parked"),
                      "stage": stage, "reason": reason, "state": None}

    def postcondition(before, after):
        return isinstance(after.get("parked"), bool)

    detail = {"stage": stage, "reason": reason}
    if missing:
        detail["missing"] = sorted(str(item) for item in missing)
    intent = contracts.Intent(
        "park", reason or "park", precondition=precondition, act=act,
        sense=sense, postcondition=postcondition, detail=detail)
    contracts.run_intent(
        intent, {"frame": None, "game": game, "stage": stage},
        game=game)
    return result["parked"]
