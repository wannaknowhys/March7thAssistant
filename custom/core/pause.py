"""F11 全局热键暂停/恢复（2026-11-29 用户令）。

复用框架已有的暂停控制器（utils.pause.pause_ctl）：暂停本身不新造机制，
F11 只是给它加一个键盘入口；恢复时的彻底重读在 custom 层做。

- 暂停：pause_ctl.request_pause() → 下一个 checkpoint()（_play 循环顶 /
  _observe / _action 路径的 _check_budget）处阻塞；框架进暂停前先释放
  后台输入键鼠并清理临时前台状态，故不会留半截拖拽（拖拽是同步 _action，
  卡点只落在动作之间或重试间隙）。
- 恢复：pause_ctl.request_resume() 放行卡点；同时置 _JUST_RESUMED，
  由 hooks.elation_cycle_step 在下一轮 BOARD 回合入口消费，做彻底重读
  （resume_reread）。若恢复时不在 BOARD 页，标志保留到下一轮 BOARD
  回合再消费——BOARD 之外的 handler 都用新帧决策，不消费 custom 的
  旧状态，所以晚一轮重读无害。
- 热键：ctypes `RegisterHotKey` + 消息泵线程（标准库，无新依赖）。
  不用 `keyboard` 库：2026-11-29 实测其低层键盘钩子在本环境收不到
  任何事件（2 秒 settle 后合成 F11 仍无回调），而 RegisterHotKey
  同场实测一次即收到 WM_HOTKEY。F11 默认无星铁游戏内绑定
  （2026-09-25 核实默认键位表；假设用户未在游戏内重映射 F11）。
  不拦截按键：F11 照常透传给游戏。防抖：1 秒内重复触发忽略
  （按住 F11 自动重复会多次触发）。
- 注册失败（F11 已被别的程序占走）时记 `loop_hotkey` False，
  loop 不受影响（仍可用 `main.py --control` 暂停/恢复）。
- pause_ctl 未启用（无控制文件）时 F11 不假装暂停：记 loop_hotkey
  False 并直接返回。
- 切换必须同步写控制文件：只调 request_pause()/request_resume() 会
  被 watcher 0.3 秒内回滚（2026-11-29 实锤），见 `_sync_command_file`。
- log 进 coin_log（loop_pause / loop_resume / loop_resume_reread，
  ok:true，非失败类，cron 不误报）；machine_log 是轮次 schema，
  不记控制事件。
"""

import ctypes
import inspect as _inspect
import threading
import time
from ctypes import wintypes

_DEBOUNCE_S = 1.0
_LAST_TOGGLE = 0.0
_LISTENER_STARTED = False
_LISTENER_LOCK = threading.Lock()
_REGISTERED = threading.Event()
_JUST_RESUMED = threading.Event()
# §59 临时探针（2026-12-09 用户令）：遇到「随便骰子·特权」暂停看详情。
# 只停一次/进程，恢复后不反复打断；看完描述定规则后整段删除。
_INSPECTION_PAUSE_DONE = False
# §66 刷猫特殊策略：按 reason 锁存的检查暂停（每进程每 reason 只停一次）。
# §59 的单次全局锁存不动（两个机制各管各的 reason，不互相消耗）。
# reason 例：miracle_first_seen（神迹首遇）；阿哈首买暂停 §108 已拆
# （首遇神迹）。log 动作沿用 temp_inspect_pause，巡查条款 3c 已覆盖。
_INSPECTION_PAUSE_DONE_REASONS = set()
# §543 低监督 pause_origin 节流 {(reason,stage): monotonic}
_PAUSE_ORIGIN_LAST = {}

_HOTKEY_ID = 1
_VK_F11 = 0x7A
_WM_HOTKEY = 0x0312


def _log(action, ok, **kwargs):
    try:
        from custom.core.coin_actions import _log as _coin_log

        _coin_log(action, ok, **kwargs)
    except Exception:
        pass


def _pause_origin():
    """§323 暂停立刻原因:首个 pause.py 外帧=叫停函数,附调用栈。

    none_pause/note_bounded_failure 在本文件内转调 inspect_pause,
    跳过本文件帧后 origin 仍是真实消费点,不被中央出口吞掉。
    路径只留 custom/ 后相对段,log 一眼可读。"""
    frames=[]
    try:
        for fr in _inspect.stack()[1:]:
            fn=fr.filename.replace("\\","/")
            if fn.endswith("custom/core/pause.py") or fn.endswith("/core/pause.py"):
                continue
            rel=fn.split("/custom/",1)[-1] if "/custom/" in fn else fn.rsplit("/",1)[-1]
            frames.append(f"{rel}:{fr.lineno}:{fr.function}")
            if len(frames)>=8:
                break
    except Exception:
        pass
    return {"pause_caller": frames[0] if frames else None,
            "pause_stack": frames}


def _log_pause_origin(reason, detail=None):
    """截图/阻塞前先落 pause_origin:瞬间可答哪个函数叫停。"""
    origin=_pause_origin()
    d=dict(detail or {})
    _log("pause_origin", True, reason=reason, **origin,
         label=d.get("label"), error=str(d.get("error"))[:200] if d.get("error") else None,
         stage=d.get("stage"),
         # §527 证据字段进 payload：低监督不落 inspect_pause
         # log，shot/option/cards 只在 detail 里会被吞。
         shot=d.get("shot"), option=d.get("option"),
         cards=d.get("cards"))
    return origin


def _on_f11():
    """F11 回调（消息泵线程）：暂停/恢复切换 + 防抖。"""
    global _LAST_TOGGLE
    try:
        now = time.monotonic()
        if now - _LAST_TOGGLE < _DEBOUNCE_S:
            return
        _LAST_TOGGLE = now
        from utils.pause import pause_ctl

        if not pause_ctl.enabled:
            _log("loop_hotkey", False, reason="pause_ctl_disabled")
            return
        if pause_ctl.is_paused():
            pause_ctl.request_resume()
            _JUST_RESUMED.set()
            _sync_command_file(pause_ctl, "resume")
            _log("loop_resume", True, via="f11", direction="resume")
        else:
            pause_ctl.request_pause()
            _sync_command_file(pause_ctl, "pause")
            _log_pause_origin("f11")
            _log("loop_pause", True, via="f11", direction="pause",
                 **_pause_origin())
    except Exception as exc:
        _log("loop_hotkey", False, error=repr(exc)[:200])


def _sync_command_file(pause_ctl, command):
    """把本次切换同步写入控制文件（2026-11-29 F11 实锤 bug 的修法）。

    只调 request_pause()/request_resume() 不够：那两个调用只改控制器
    的内存状态（`_resume_event` / `_last_command`），不写控制文件；
    watcher 线程每 0.3 秒轮询控制文件，文件里仍是启动时 reset_files
    写的 "resume"，与 `_last_command`（刚被置为 "pause"）不一致，
    就会把暂停又改回恢复——暂停活不过 0.3 秒。live 实锤：用户连按
    7 次 F11 全是 `loop_pause`、一次 `loop_resume` 都没有，loop 一直
    在跑；`.control` 文件始终是 `{"command": "resume"}`，`.state`
    每次都在按键时刻被 watcher 写回 "running"。
    把命令写进文件后 watcher 读到的一致，不再回滚（回归测试
    `test_f11_hold.py`：无修复时按一次 1.2 秒后 `is_paused()` 变回
    False；有修复时保持 True、再按恢复）。
    写文件失败时静默跳过（只剩内存态调用，行为退回修前，不炸 loop）。
    """
    try:
        from utils.pause import write_command

        path = getattr(pause_ctl, "_control_path", None)
        if path:
            write_command(path, command)
    except Exception:
        pass


def inspection_pause_done():
    """§59 临时探针是否已触发过（本进程只停一次）。"""
    return _INSPECTION_PAUSE_DONE


def _low_supervision_disposition(reason, detail=None):
    """§359 低监督模式处置：开则按处置表返回动作（永不弃局），
    关则返 None 走原暂停路径（主线零变更）。"""
    try:
        from custom.core import low_supervision
        if not low_supervision.enabled():
            return None
        return low_supervision.disposition(reason, detail)
    except Exception as exc:
        if getattr(exc, "_m7a_paused", False):
            raise
        return None


def pause_for_inspection(reason, /, **detail):
    """§59 临时探针：请求暂停并阻塞在 checkpoint，直到恢复/停止。

    调用方须在详情仍打开时调用（identify_item_at 成功读名后、关详情前），
    这样暂停期间屏上留着物品描述。先同步写控制文件再 request_pause：
    若反过来，watcher 可能在 checkpoint 前把暂停回滚成 resume，
    checkpoint 直接放行、探针停不住。pause_ctl 未启用时不阻塞，
    只记 log。停止指令下 checkpoint 抛 RunStopRequested，透传不吞。
    """
    global _INSPECTION_PAUSE_DONE
    if _INSPECTION_PAUSE_DONE:
        return False
    _INSPECTION_PAUSE_DONE = True
    if _low_supervision_disposition(reason, detail) is not None:
        return False
    from utils.pause import pause_ctl

    if not pause_ctl.enabled:
        _log("temp_inspect_pause", False, reason=reason,
             pause_reason="pause_ctl_disabled", **detail)
        return False
    origin = _log_pause_origin(reason, detail)
    _log("temp_inspect_pause", True, reason=reason, **origin, **detail)
    _sync_command_file(pause_ctl, "pause")
    pause_ctl.request_pause()
    _log("loop_pause", True, via="temp_inspect", reason=reason, **origin)
    pause_ctl.checkpoint()
    _clear_intents_after_resume(reason)
    return True


def inspection_pause_done_for(reason):
    """§66：该 reason 的检查暂停是否已触发过（本进程每 reason 只停一次）。"""
    return reason in _INSPECTION_PAUSE_DONE_REASONS


def pause_for_inspection_once(reason, /, **detail):
    """§66：按 reason 锁存的检查暂停（pause_for_inspection 的多 reason 版）。

    语义与 pause_for_inspection 相同（详情仍打开时调用，先同步写控制文件
    再 request_pause，阻塞在 checkpoint 直到恢复/停止），只多一层锁存：
    同一 reason 本进程只停一次；已停过返回 False（调用方自行记事件 log，
    不再重复记 temp_inspect_pause）。不同 reason 互不干扰；§59 的全局
    单次锁存（_INSPECTION_PAUSE_DONE）不受影响。

    恢复=继续执行调用方动作（如买入），停 loop=不执行——巡查核实后若是
    误认（OCR 错读人物名），应停 loop 并报规则修正，而不是恢复。
    """
    if reason in _INSPECTION_PAUSE_DONE_REASONS:
        return False
    _INSPECTION_PAUSE_DONE_REASONS.add(reason)
    if _low_supervision_disposition(reason, detail) is not None:
        return False
    from utils.pause import pause_ctl

    if not pause_ctl.enabled:
        _log("temp_inspect_pause", False, reason=reason,
             pause_reason="pause_ctl_disabled", **detail)
        return False
    origin = _log_pause_origin(reason, detail)
    _log("temp_inspect_pause", True, reason=reason, **origin, **detail)
    _sync_command_file(pause_ctl, "pause")
    pause_ctl.request_pause()
    _log("loop_pause", True, via="temp_inspect", reason=reason, **origin)
    pause_ctl.checkpoint()
    _clear_intents_after_resume(reason)
    return True


_INSPECT_PAUSE_DONE = set()


# §531 reason positional-only：调用方 detail 带 reason= 键
# （显式或 **detail）落 detail_reason，不再 multiple values 崩溃
def inspect_pause(reason, /, shot_tag=None, game=None, **detail):
    """宁可暂停：截图+log+trace包(带图)+阻塞暂停。

    没有替代动作、没有续跑分支。pause_ctl 未启用时只记
    log+发包不阻塞。返回是否真的暂停过。
    §323:第一件事记 pause_origin(caller/stack),截图前落 log。
    §359 低监督模式:不阻塞,按处置表 auto_default/continue_safe
    返回 False(调用方按恢复后安全收尾续跑),永不弃局。
    """
    if _low_supervision_disposition(reason, detail) is not None:
        # §543 低监督 pause_origin 同因同 stage 120 秒节流
        # 只记首条（与 §542 暂停截图节流对齐，防活锁刷
        # log）；处置计数上面已记，不受节流影响。主线
        # 阻塞暂停不节流，首条证据照常全记。
        _key = (reason, detail.get("stage"))
        _now = time.monotonic()
        if _now - _PAUSE_ORIGIN_LAST.get(_key, -1e9) >= 120.0:
            _PAUSE_ORIGIN_LAST[_key] = _now
            _log_pause_origin(reason, detail)
        return False
    origin = _log_pause_origin(reason, detail)
    shot = None
    try:
        from custom.core.coin_actions import _save_fail_shot
        shot = _save_fail_shot(shot_tag or ("pause_" + reason))
    except Exception:
        pass
    detail_out = dict(detail)
    for _rk531 in ("reason", "shot_tag", "game"):
        if _rk531 in detail_out:
            detail_out["detail_" + _rk531] = detail_out.pop(_rk531)
    if shot:
        detail_out["shot"] = shot
    try:
        from custom.core import trace as _trace
        _trace.emit_inspect_pause(
            "pause:" + reason, {"reason": reason, **detail_out},
            image_path=_shot_abs(shot), game=game)
    except Exception:
        pass
    _INSPECT_PAUSE_DONE.add(reason)
    from utils.pause import pause_ctl
    if not pause_ctl.enabled:
        _log("inspect_pause", False, reason=reason,
             pause_reason="pause_ctl_disabled", **origin, **detail_out)
        return False
    _log("inspect_pause", True, reason=reason, **origin, **detail_out)
    _log("temp_inspect_pause", True, reason="inspect:" + reason,
         **origin, **detail_out)
    _sync_command_file(pause_ctl, "pause")
    pause_ctl.request_pause()
    _log("loop_pause", True, via="inspect", reason=reason, **origin)
    pause_ctl.checkpoint()
    _clear_intents_after_resume(reason, game=game)
    return True




def fallback_pause(reason, /, **detail):
    """§548 unknown_page 硬闩锁：tasks _observe 退避仍未知时调用。

    此前本函数不存在，tasks 导入失败被 except 吞掉，未知帧直接
    放行原生 recover 乱点出对局（2026-12-25 14:02 朋友号
    1-2 挑战失败→主页面→优势布局→对局记录→大世界→登录页）。
    口径：主线/低监督一律阻塞暂停留现场（低监督禁盲点、禁
    continue_safe 放行未知页），截图判页+旁支页登记
    （core/side_page）供巡查退回；恢复后调用方重感知，
    仍未知再次闩锁。detail 可带 labels 做旁支页分类入 log。
    """
    side = None
    try:
        from custom.core.side_page import classify_side_page
        side = classify_side_page(detail.get("labels") or ())
    except Exception:
        pass
    origin = _log_pause_origin(reason, detail)
    shot = detail.get("shot")
    if not shot:
        try:
            from custom.core.coin_actions import _save_fail_shot
            shot = _save_fail_shot("pause_" + str(reason))
        except Exception:
            pass
    _log("unknown_page_latched_pause", True, reason=reason,
         direction="pause", shot=shot, side_page=side,
         stage=detail.get("stage"), **origin)
    from utils.pause import pause_ctl
    if not pause_ctl.enabled:
        _log("loop_pause", False, via="unknown_page_latch",
             direction="pause", reason=reason,
             pause_reason="pause_ctl_disabled")
        return False
    _sync_command_file(pause_ctl, "pause")
    pause_ctl.request_pause()
    _log("loop_pause", True, via="unknown_page_latch",
         direction="pause", reason=reason, **origin)
    pause_ctl.checkpoint()
    _clear_intents_after_resume(reason)
    return True


def none_pause(reason, /, game=None, **detail):
    """§101 第二块：一切 None 读数在 custom 消费点 fail-closed。

    记 none_unknown（ok:false，detail 带 unknown/absent 区分由调用方
    以 kind= 传入）+ inspect_pause（截图+log+trace包+暂停）。
    恢复后调用方按安全值收尾本轮（不买/不刷/不卖），下一轮重读；
    永不静默跳过。退避 2/4/8 可行的消费点先退避重读、仍 None 才调
    本函数。返回 inspect_pause 的结果。"""
    _d531 = dict(detail)
    if "reason" in _d531:
        _d531["detail_reason"] = _d531.pop("reason")
    _log("none_unknown", False, reason=reason, **_d531)
    return inspect_pause("none_unknown:" + reason, game=game, **detail)


def note_bounded_failure(counts, key, limit, reason, /, game=None, **detail):
    """§101 第二块有界重试计数：达限 → inspect_pause + 计数清零。

    supersede 全部拉黑语义（§71 装备名字级/identify 点位/wrench/
    stuff/点位/shop deferred/deployment deferred）：计数本身
    保留作重试有界，删的是「达限后整节点/整局跳过」——恢复后同一
    目标照常重试，永不放弃、永不静默跳过。counts 为调用方持有的
    dict（state 字段或 gate 内部），key 为计数键。达限并已 pause
    返 True，未达限返 False。"""
    n = counts.get(key, 0) + 1
    if n >= limit:
        counts[key] = 0
        _d531 = dict(detail)
        if "reason" in _d531:
            _d531["detail_reason"] = _d531.pop("reason")
        _log("bounded_retry_exhausted", False, reason=reason,
             key=str(key), fails=n, limit=limit, **_d531)
        inspect_pause(reason, game=game, key=str(key), fails=n,
                       limit=limit, **detail)
        return True
    counts[key] = n
    return False

def _shot_abs(shot):
    if not shot:
        return None
    try:
        from pathlib import Path
        p = Path(shot)
        if p.is_absolute():
            return str(p)
        # shot 为 custom/data/... 相对仓库根
        root = Path(__file__).resolve().parent.parent.parent
        return str(root / shot)
    except Exception:
        return None


def _pump_thread():
    """消息泵线程：注册 F11 全局热键并收 WM_HOTKEY。

    RegisterHotKey(hwnd=None) 是线程级热键，WM_HOTKEY 进本线程的消息
    队列——注册与收消息必须是同一线程，故放这里做，不放主线程。
    """
    try:
        user32 = ctypes.windll.user32
        if not user32.RegisterHotKey(None, _HOTKEY_ID, 0, _VK_F11):
            _log("loop_hotkey", False, error="RegisterHotKey failed")
            return
        _REGISTERED.set()
        msg = wintypes.MSG()
        while True:
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:
                break
            if msg.message == _WM_HOTKEY:
                _on_f11()
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    except Exception as exc:
        _log("loop_hotkey", False, error=repr(exc)[:200])
    finally:
        try:
            ctypes.windll.user32.UnregisterHotKey(None, _HOTKEY_ID)
        except Exception:
            pass


def ensure_listener():
    """启动 F11 全局热键监听（幂等；失败记 log，不影响主流程）。

    等注册完成事件最多 2 秒才返回，确保返回 True 时热键已生效
    （调用方按 F11 不会撞上「还没注册好」的窗口）。
    """
    global _LISTENER_STARTED
    if _LISTENER_STARTED:
        return True
    with _LISTENER_LOCK:
        if _LISTENER_STARTED:
            return True
        try:
            t = threading.Thread(target=_pump_thread,
                                 name="M7AF11Hotkey", daemon=True)
            t.start()
            if not _REGISTERED.wait(2.0):
                _log("loop_hotkey", False, error="RegisterHotKey timeout")
                return False
            _LISTENER_STARTED = True
            _log("loop_hotkey", True, key="f11")
            return True
        except Exception as exc:
            _log("loop_hotkey", False, error=repr(exc)[:200])
            return False


def reset_transient(game=None):
    """§111 总重置：pause 瞬态清（just_resumed/暂停记账）。
    inspection 锁存不清：用户确认记录，清了恢复即再停死循环。"""
    _JUST_RESUMED.clear()
    _INSPECT_PAUSE_DONE.clear()


def _clear_intents_after_resume(reason, game=None):
    """§111：暂停恢复即清意图集，恢复后对新鲜感知重算，
    不续暂停前的旧计划。清场失败只 log 不二次打断恢复。"""
    try:
        from custom.core.reset import clear_intents
        clear_intents(game, reason="resume:" + reason)
    except Exception as exc:
        _log("intent_reset", False, reason="resume:" + reason,
             error=repr(exc)[:200])


def consume_just_resumed():
    """取走「刚恢复」标志（elation_cycle_step 每轮入口调用一次）。"""
    was = _JUST_RESUMED.is_set()
    _JUST_RESUMED.clear()
    return was


def resume_reread(game, frame, board, state):
    """F11 恢复彻底重读（在 elation_cycle_step 入口、perceive 之前调）。

    1. 重新 perceive()（统一入口；board 已读过就复用，不重读棋盘详情）。
    2. 全清 _IDENTIFY_CACHE（背包点位→名字映射已过期）。
    3. 丢弃进行中的部署计划（stage=None 迫使 _next_deployment 下次
       调用走复位路径重算）。
    不碰：worn/owned_emblems（星徽记账，每轮重扫）、
    有界重试计数（§101 第二块：计数只作重试有界，达限 pause+清零，
    无拉黑跳过语义，supersede §71 装备拉黑保守方向）。
    §520：持币者重扫/coin 相重置随挤币删除。
    """
    _clear_intents_after_resume("f11", game=game)
    try:
        from custom.core import coin_actions
        from custom.core.perception import perceive

        perceive(game, frame, board, state)
        try:
            coin_actions.clear_identify_cache()
        except Exception:
            pass
        try:
            game.deployment_moves = ()
            game.held_deployment = None
            game.deployment_stage = None
        except Exception:
            pass
        coin_actions._log(
            "loop_resume_reread", True,
            stage=getattr(board, "stage", None))
    except Exception as exc:
        _log("loop_resume_reread", False, error=repr(exc)[:200])
