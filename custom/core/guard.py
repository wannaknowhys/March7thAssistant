"""§133 吞异常系统化：一切吞异常变 log+暂停（分层诚实边界）。

617 处 except 不能字面全暂停，分三层（审计见设计稿 §133）：
A 决策/执行/感知身份路径：异常即未知，log exception_swallowed
  + inspect_pause（截图+trace）+ 抛 GuardPaused（_m7a_paused），
  恢复后重感知重算。guarded() 上下文管理器是唯一入口，
  新代码禁止裸 except: pass/return None。
B 基础设施 best-effort（log/截图/trace/热键/停鼠本身）：暂停
  依赖它们，暂停会递归；改为 note_swallowed 计数进 log_loss
  通道（巡查 3g 非零变化报），不静默。
C 预期控制流（ImportError 离线 stub、ValueError 解析、KeyError
  查表）：不是吞异常，是类型化结果，保留但须窄类型+注释语义；
  宽 except Exception 冒充 C 层按 A 层处理。
"""
import contextlib


class GuardPaused(RuntimeError):
    _m7a_paused = True


def _log(action, ok=True, **detail):
    try:
        from custom.core import coin_actions
        coin_actions._log(action, ok, **detail)
    except Exception:
        pass


@contextlib.contextmanager
def guarded(reason, game=None, **detail):
    """A 层：块内异常 log+pause+抛 GuardPaused；暂停/终端透传。"""
    try:
        yield
    except Exception as exc:
        if getattr(exc, "_m7a_paused", False) or \
                type(exc).__name__.endswith("TerminalError"):
            raise
        _log("exception_swallowed", False, tag="[EXC]",
             msg="[EXC]guarded:" + reason, reason=reason,
             error=repr(exc)[:200], **detail)
        from custom.core.pause import inspect_pause
        inspect_pause("exception_swallowed:" + reason, game=game,
                       error=repr(exc)[:200], **detail)
        raise GuardPaused(reason) from exc


def note_swallowed(channel, exc, **detail):
    """B 层：基础设施异常计数 log，不暂停不递归。"""
    _log("exception_swallowed_infra", False, tag="[EXC-INFRA]",
         msg="[EXC-INFRA]" + channel, channel=channel,
         error=repr(exc)[:200], **detail)
    try:
        from custom.core import logging as _lg
        _lg.note_log_loss(channel, exc)
    except Exception:
        pass
