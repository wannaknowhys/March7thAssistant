"""§325 自定义收获奖励外围（砸原生 _collect_preparation_rewards）。

保留：鼠标横扫晶矿（reward_orbs 感知 + _drag_to 横扫，
球体漂移每扫取最新坐标——原生 _gather 的扫描部分）。
删除/不调用：原生 _free_slot_for_orbs/_free_reward_slot
外围——满席时在收获链里调 deployment 部署、买经验、
disposable_bench 卖人腾位，腾不出抛 BenchBlocked 进
recover（§324 unknown_gate 亦源于此链先于感知）。
新外围：纯感知状态机。逐球横扫+新鲜验证（球数减/金增/
背包增/备战占用增/弹层/满席横幅）；满席横幅=该球装角色，
记 blocked 位置（stage 内），先收其余球（装备/金币球满席
可收）；剩余全 blocked 时 log reward_collect_deferred
（disposition=leave_orb_battle，§326 用户拍板留球开战）
并返回 ready 交 prepare 主循环——部署/卖出/升等级/商店
意图在主循环腾位，下一轮 prepare 再收；腾不出位不暂停
不开战闸，留球开战。不卖人、不买经验、
不部署、不暂停、不炸。横扫无任何可确认变化=感知欠账，
inspect_pause 拿证据（宁可暂停不要 fallback）。
§328:逐扫 log reward_collect_sweep;原生 _drag_to 回执
超时抛错曾使 unverified 暂停不可达、进 recover 静默重试
(01:38:44-01:39:51 两轮),现超时先新鲜帧复核 done 证据,
仍无证据才 inspect_pause,不再静默 recover。
§533:低监督同 stage 连续 2 次横扫无证据闩锁留球开战
（03:35-03:37 朋友 elation 3-7 orbs=7 point=1593,310
unverified 12 秒一轮 8+ 次，continue_safe 原样重试到
sweep_limit 下轮再来）；主线照旧 inspect_pause 不放宽。
暂停证据截图落 equip_fail_shots，log 带横扫端点/球数。
§535:2-7/3-1 unverified 点位 1593-1609,236-316
截图实锤落在右侧装备栏首列格内（绿卡/电池图标），
原生搜索区 (1275,202,1624,465) 右界覆盖装备栏首列
（格心 x≈1610），Hough 圆把装备图标误检成球；
§533「球真实存在」定性随之修正。装备栏排除区
x>=1572 且 y 在原生区内点位过滤不横扫，log 带
orbs_raw/filtered 证据。计数/闩锁改模块级 stage
状态，game 对象重建不清零；stage 回退（新局）
全清防跨局误闩。主线 inspect_pause 不放宽。
武装箱不在本模块：备战开启物由 prepare 轮顶
_open_bench_openables 自定义处理（§159），收获只管晶矿；
§326 用户定武装箱开装备不受人物栏满影响、照开还能
腾格子，不加满席延后门。
"""
from custom.core.coin_actions import _log

# §535 装备栏排除区：右侧背包格首列格心 x≈1610、
# 左缘 x≈1572，原生 reward_orbs 搜索区右界 1624
# 覆盖首列，装备图标（绿卡/电池/星）被 Hough 圆
# 误检成奖励球（2-7 点 1598,236/1593,252、3-1 点
# 1594,311/1609,316 截图实锤格内无球）。排除区内
# 点位不横扫；真球心落入此区则留球不收（不暂停
# 循环），log filtered 证据可查。
_EQUIP_GRID_X_MIN = 1572
_ORB_AREA_Y = (202, 465)

# §535 计数/闩锁模块级 stage 状态：game 对象重建
# （重启接管/恢复重建）不清零。stage 回退=新局全清，
# 防上一局闩锁误闩下一局同 stage。
_REWARD_STATE = {}
_REWARD_MAX_STAGE = [None]


def _stage_key(stage):
    try:
        a, b = str(stage).split("-")
        return int(a), int(b)
    except Exception:
        return None


def _reward_state(stage):
    key = _stage_key(stage)
    if key is not None:
        top = _REWARD_MAX_STAGE[0]
        if top is not None and key < top:
            _REWARD_STATE.clear()
        if top is None or key > top:
            _REWARD_MAX_STAGE[0] = key
    return _REWARD_STATE.setdefault(
        stage, {"count": 0, "latch": None})


def _split_orbs(points):
    kept, filtered = [], []
    for p in points or ():
        x, y = p
        if x >= _EQUIP_GRID_X_MIN and \
                _ORB_AREA_Y[0] <= y <= _ORB_AREA_Y[1]:
            filtered.append((x, y))
        else:
            kept.append((x, y))
    return tuple(kept), tuple(filtered)


def _blocked_banner(frame):
    try:
        return frame.has("备战席已满", area=(440, 275, 1480, 327),
                         contains=True)
    except Exception:
        return False


def _bench_free(frame):
    try:
        return any(not s.occupied and not s.blocked
                   for s in frame.bench_slots())
    except Exception:
        return True


def collect_rewards(game, frame, stage, *, blocked=None,
                    max_sweeps=18):
    """返 (frame, ready)。ready=False=已转弹层/换页交路由；
    ready=True=收完或满席延后（主循环腾位后下轮再收）。"""
    if blocked is None:
        blocked = game.__dict__.setdefault(
            "_reward_blocked_orbs", {}).setdefault(stage, [])

    from custom.core import low_supervision as _ls533
    _state535 = _reward_state(stage)
    _filtered535 = [()]

    def orbs(f):
        try:
            raw = tuple(f.reward_orbs() or ())
        except Exception:
            raw = ()
        kept, filtered = _split_orbs(raw)
        _filtered535[0] = filtered
        return kept

    if _ls533.enabled() and _state535["latch"]:
        _st533 = _state535["latch"]
        if not orbs(frame):
            # 球已消失（收走/换页）：闩锁失效清零，
            # 不把旧闩锁带进后续同 stage 局面。
            _state535["latch"] = None
            _state535["count"] = 0
        else:
            if not _st533.get("skip_logged"):
                _st533["skip_logged"] = True
                _log("reward_collect_latched_skip", True,
                     stage=stage, point=_st533.get("point"),
                     orbs=_st533.get("orbs"),
                     filtered=[list(p) for p in _filtered535[0]],
                     disposition="leave_orb_battle")
            return frame, True

    def near(point):
        return any(abs(point[0]-x) <= 40 and abs(point[1]-y) <= 40
                   for x, y in blocked)

    for _ in range(max_sweeps):
        found = orbs(frame)
        if not found:
            if blocked:
                blocked.clear()
            return frame, True
        free = _bench_free(frame)
        collectable = found if (free or not blocked) else tuple(
            p for p in found if not near(p))
        if not collectable:
            # §331 被动新东西触发腾格：满席留球交主循环，
            # prepare 紧张腾格段消费此触发（有机会就跑）。
            game._slot_passive_trigger = "reward_deferred"
            _log("reward_collect_deferred", True, stage=stage,
                 blocked=len(blocked), orbs=len(found),
                 reason="bench_full_character_orbs",
                 disposition="leave_orb_battle")
            return frame, True
        gold = getattr(frame, "gold", None)
        try:
            items = len(frame.inventory_items())
        except Exception:
            items = None
        try:
            bench = sum(s.occupied for s in frame.bench_slots())
        except Exception:
            bench = None
        swept = {}

        def sweep(f):
            cur = orbs(f)
            cur = cur if (_bench_free(f) or not blocked) else tuple(
                p for p in cur if not near(p))
            if not cur:
                return None
            swept["point"] = x, y = cur[0]
            return (max(1275, x-86), y), (min(1638, x+88), y)

        def done(f):
            if _blocked_banner(f):
                return True
            page = getattr(getattr(f, "page", None), "value",
                           getattr(f, "page", None))
            if page not in (None, "备战", "BOARD", "board"):
                return True
            if len(orbs(f)) < len(found):
                return True
            if gold is not None and getattr(f, "gold", None) is not None \
                    and f.gold > gold:
                return True
            if items is not None:
                try:
                    if len(f.inventory_items()) > items:
                        return True
                except Exception:
                    pass
            if bench is not None:
                try:
                    if sum(s.occupied for s in f.bench_slots()) > bench:
                        return True
                except Exception:
                    pass
            return False

        _px533, _py533 = collectable[0]
        _log("reward_collect_sweep", True, stage=stage,
             orbs=len(found),
             orbs_raw=len(found) + len(_filtered535[0]),
             filtered=[list(p) for p in _filtered535[0]],
             blocked=len(blocked),
             point=list(collectable[0]),
             sweep_from=[max(1275, _px533-86), _py533],
             sweep_to=[min(1638, _px533+88), _py533])
        try:
            frame = game._drag_to(
                frame, sweep, done, "拖动后未确认收集节点奖励",
                seconds=4, attempts=1, track_control=False)
        except Exception as exc:
            # §328:原生 _drag_to 回执超时直接抛错,§325 设计的
            # unverified 暂停分支不可达,异常进 recover 静默重试
            # 两轮各约35秒(01:38:44-01:39:51 实锤),用户看就是
            # 不动。超时先新鲜帧复核:横幅/换页/球减等 done
            # 证据成立照常走下行;仍无证据才 inspect_pause。
            if type(exc).__name__ != "CurrencyWarsReceiptTimeout":
                raise
            _log("reward_collect_drag_timeout", False, stage=stage,
                 orbs=len(found),
                 point=list(swept.get("point") or ()))
            frame = game._expect(
                lambda f: True, 3, "收获横扫超时后重读备战界面")
        page = getattr(getattr(frame, "page", None), "value",
                       getattr(frame, "page", None))
        if _blocked_banner(frame):
            point = swept.get("point")
            if point is not None and not near(point):
                blocked.append(point)
            _log("reward_orb_blocked_bench_full", True, stage=stage,
                 point=list(point) if point else None,
                 blocked=len(blocked))
            frame = game._expect(
                lambda f: not _blocked_banner(f), 7,
                "备战席满提示后未识别备战界面")
            continue
        if page not in (None, "备战", "BOARD", "board"):
            return frame, False
        if not done(frame):
            # §330 吃格子工具 collect_character_orb：备战满席时
            # 横扫无证据（横幅已过期/球未扫中，02:00:19 实锤
            # 4 球 banner blocked 后第 5 球 timeout 无横幅暂停）
            # 按满了留球开战延后，不暂停；有空位仍 unverified
            # 暂停拿证据（感知欠账不放宽）。
            from custom.core.slot_tools import plan_slot
            _plan = plan_slot(
                empty_bench=(0 if not _bench_free(frame) else 1),
                eat_tool="collect_character_orb")
            if _plan["action"] == "defer_eat":
                point = swept.get("point")
                if point is not None and not near(point):
                    blocked.append(point)
                _log("slot_eat_deferred", True, stage=stage,
                     tool="collect_character_orb",
                     tags=["吃格子"], plan=_plan,
                     point=list(point) if point else None,
                     blocked=len(blocked))
                continue
            _shot533 = None
            if _ls533.enabled():
                try:
                    from custom.core.coin_actions import (
                        _save_fail_shot)
                    _shot533 = _save_fail_shot(
                        "reward_collect_unverified")
                except Exception:
                    _shot533 = None
            _state535["count"] += 1
            _log("reward_collect_unverified_evidence", False,
                 stage=stage, orbs=len(found),
                 orbs_raw=len(found) + len(_filtered535[0]),
                 filtered=[list(p) for p in _filtered535[0]],
                 point=list(swept.get("point") or ()),
                 consecutive=_state535["count"], shot=_shot533)
            if _ls533.enabled() and _state535["count"] >= 2:
                _state535["latch"] = {
                    "point": list(swept.get("point") or ()),
                    "orbs": len(found)}
                game._slot_passive_trigger = "reward_deferred"
                _log("reward_collect_latched", True, stage=stage,
                     orbs=len(found),
                     filtered=[list(p)
                               for p in _filtered535[0]],
                     point=list(swept.get("point") or ()),
                     consecutive=_state535["count"],
                     shot=_shot533,
                     disposition="leave_orb_battle")
                return frame, True
            from custom.core.pause import inspect_pause
            inspect_pause("reward_collect_unverified", game=game,
                          stage=stage, orbs=len(found),
                          shot=_shot533,
                          point=list(swept.get("point") or ()))
            continue
        _state535["count"] = 0
        # §331 收球成功=非主动入账新东西，触发主循环紧张腾格。
        game._slot_passive_trigger = "passive_new_item"
        point = swept.get("point")
        if point is not None:
            blocked[:] = [p for p in blocked
                          if abs(point[0]-p[0]) > 40
                          or abs(point[1]-p[1]) > 40]
    if not _bench_free(frame):
        # §331 一律留：满席扫到上限也不暂停，留球开战。
        game._slot_passive_trigger = "reward_deferred"
        _log("reward_collect_deferred", True, stage=stage,
             blocked=len(blocked), sweeps=max_sweeps,
             reason="bench_full_sweep_limit",
             disposition="leave_orb_battle")
        return frame, True
    if _ls533.enabled():
        _state535["latch"] = {"point": None,
                              "orbs": len(orbs(frame))}
        _log("reward_collect_latched", True, stage=stage,
             orbs=len(orbs(frame)), sweeps=max_sweeps,
             reason="sweep_limit",
             disposition="leave_orb_battle")
        return frame, True
    from custom.core.pause import inspect_pause
    inspect_pause("reward_collect_sweep_limit", game=game,
                  stage=stage, sweeps=max_sweeps)
    return frame, True
