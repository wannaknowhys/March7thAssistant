"""§319 loop 单例门：同一桌面会话只许一个 currencywarsloop 活着。

实锤（2026-12-19 00:24）：--force 从不杀旧 loop，18:07/18:50/
20:31/21:20/21:26/00:14/00:17/00:21 八代 loop 并存抢同一游戏
输入——一个 inspect_pause 阻塞时另一个继续点背包 identify，
详情开/关互相打架（equip_identify no_match、unknown_page、
RegisterHotKey failed 都是多代并存的症状，不是装备本身失败）。

机制：Windows 命名 mutex（会话级）。loop 入口（hooks.reset_run /
coin_cycle_step）首次调用 acquire()：拿到 mutex 的进程是唯一
loop，句柄持有到进程退出自动释放；发现 mutex 已存在 =
已有 loop 在跑，本进程记 duplicate_loop_exit 后 os._exit(3)
整进程退出——不暂停（暂停只停自己、旧 loop 照抢）、不重试
（上游重试会再起一代）、不发任何游戏输入。
venv shim 不执行 Python 代码，mutex 只被真实解释器子进程持有。
非 Windows（VM 单测/freerun）不设门，decide 纯函数供单测。
"""

import os
import sys

_MUTEX_NAME = "March7thAssistantCurrencyWarsLoop"
_HANDLE = None
_ACQUIRED = False


def decide(already_owned_by_self, mutex_already_existed):
    """纯判定：返回 own（本进程是唯一 loop）/ duplicate（退出）。"""
    if already_owned_by_self:
        return "own"
    if mutex_already_existed:
        return "duplicate"
    return "own"


def acquire():
    """loop 入口调用，幂等。重复进程在此整进程退出，不返回。"""
    global _HANDLE, _ACQUIRED
    if _ACQUIRED:
        return True
    if sys.platform != "win32":
        _ACQUIRED = True
        return True
    import ctypes

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, _MUTEX_NAME)
    existed = kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS
    if decide(False, existed) == "duplicate":
        try:
            from custom.core.coin_actions import _log

            _log("duplicate_loop_exit", False, pid=os.getpid(),
                 reason="another_currencywarsloop_alive")
        except Exception:
            pass
        os._exit(3)
    _HANDLE = handle
    _ACQUIRED = True
    try:
        from custom.core.coin_actions import _log

        _log("loop_single_instance", True, pid=os.getpid())
    except Exception:
        pass
    return True
