"""部署规划器（状态机重构步骤 2，= override 第 2 步）。

把上游 `_next_deployment`（currency_wars.py 2972–3012）整体搬进 custom，
改成显式规划器，状态 IDLE / PLANNING / EXECUTING / VERIFYING。

四份状态的 backing store 仍在 task 对象上（`deployment_moves` /
`held_deployment` / `deployment_history` / `deployment_stage`）——
`_prepare`（3457/3470/3474）、`_move`（1550/1567）、
`_recover_deployment`、`reset`（5582–5585）仍读写同一份，规划器每调
fresh 读，不另建副本（防 legacy 恢复写与规划器脱节）。规划器自有状态
只有 `pending`（待验证移动 + 执行前布局指纹）与本节点失败集（stage
换即清）。

调用约定：上游 `_next_deployment(self, board)` 只做委托：
`return deployment.next_deployment(self, board)`。`game` 即 task 对象，
`board` 是 `_prepare` 本轮 `_read_board` 的 fresh 结果（与 `perceive()`
同轮同帧，不另抓图）。

转移（每调一次 `next()` 走一遍）：
- IDLE →（有 pending）VERIFYING：对 fresh board 验上一轮返回的移动。
  expect 由执行器参数唯一推定（§3.7）：目标格持有该卡（同名，星级按
  `same_unit` 规则）+ 源格不再持有该卡。源格被同轮 `elation_cycle_step`
  买卖填了不算失败（备战席会变），其余格位变化只记 `extra_changed`
  不判失败——整盘严格差分在本轮会被买卖误报（见 plan §4 步骤 2 实施注）。
  验证通过 → 清 pending → IDLE；验证失败 → 记 `deploy_verify`、
  整条计划作废（`moves=()`），重算（同一移动可再返回一次 = 重试，
  §3.5「重试 1 次」）。星级不一致专属失败（名字对上、源格不再持有、
  唯独目标星级读错/null——落位动画/hover 扰动帧的典型签名，§123
  2026-12-15 用户令，supersede 2026-11-30 容错通过）不立即判失败：
  park 鼠标后星标 ROI 差分判 settle 重读（§124，上限 8 秒），读对即严格通过；仍不一致
  记 `deploy_verify_fail` + inspect_pause，不容错、不猜。其他失败
  一律原逻辑。星级跳变签名（§195，2026-12-16 用户令「加避退重试，
  还不行才暂停」：源格仍持有同名卡但星级≠计划期望、目标格未持有
  该卡——计划生成帧把 1 星误读成 3 星的典型签名，拖拽零发送）先
  park 移开鼠标等满 2 秒、再等满 4 秒各取新鲜帧重读：任一档验证
  通过按 retry 严格通过；两档新鲜帧都稳定读到源格同一异星级，
  证明计划前提是误读帧，记 `deploy_verify_premise_invalidated`、
  整条计划作废按新鲜盘重算、不计失败次数；源格读回期望星级而
  目标仍空是真移动失败、读不到盘/变成别的失败一律原逻辑计数，
  达限 inspect_pause。
- PLANNING：缓存计划校验（原 segment 2 语义逐字搬：`same_unit` +
  `can_move` + 核心/备战规则；已执行消化；失效整条作废重算）→
  暂存拦截（原 segment 3）→ 历史去重（原 segment 4：同节点已部署过
  的布局不再重复换位）→ 重算（原 segment 5：`strategy.deployment`）。
- EXECUTING：返回一手移动，记 `pending`（移动 + 执行前布局指纹）。
- 同一移动有界重试 2 次（首次 + 1 次重试）；第 2 次验证失败记
  `deploy_verify_fail`（ok:false，带失败截图 + before/after 布局
  快照）+ inspect_pause + 计数清零，恢复后同一移动照常重试
  （§101 第二块去 deferred 拉黑，supersede §3.5 本节点不再试）。

日志（coin_log，`deploy_*` 不在 cron 八类监控内，不误报）：
- `deploy_plan`（ok:true）：event=new/cached/consumed/invalidated/
  dedup/held，附 state 与移动；
- `deploy_verify`（ok:true/false）：验证结果，附 expect/actual/
  src_state/extra_changed；另附 verify_mode（strict/retry/
  star_reread_exhausted）与 retry_attempts（重读次数，0=首轮即过）；
- `deploy_verify_fail`（ok:false）：2 次验证失败终判，附 shot 与
  before/after；
- `deploy_planner_error`（ok:false）：规划器自身异常，
  inspect_pause 后 raise（§101 第二块，不返 None 静默跳过部署）。

不碰的东西：步骤 1 的 perceive()/cached=True、
F11（core/pause.py）、§37 identify 逻辑、已删的 charge。
守门（`_finish_preparation` 3660–3673）是步骤 3 的事，本步只读不改。
"""

from custom.core import upstream
from custom.core.coin_actions import _log as _coin_log
from custom.core.coin_actions import _save_fail_shot

import time

# 同一移动每节点最多返回次数：首次 + 1 次重试（§3.5「重试 1 次」）。
MAX_MOVE_ATTEMPTS = 2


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



def _slot_key(slot):
    return (slot.zone, slot.index)


def _move_key(move):
    """移动的稳定键：源格（区/序号/名/星）+ 目标格（区/序号）。

    用名/星而不用 slot 对象——缓存计划里的 slot 是规划时 board 的对象，
    下一轮 board 是新读的对象，键必须跨 board 稳定。
    """
    src, dst = move
    unit = src.unit
    return ((src.zone, src.index, unit.name if unit else None,
             unit.stars if unit else None),
            (dst.zone, dst.index))


def _fingerprint(board):
    """布局快照（JSON 友好）：每格 [区, 序号, 占位, 名, 星]，按格排序。

    用于 before/after 对照与 `extra_changed` 差分。不含 hp/金币等
    与部署无关的量（`_deployment_layout` 的指纹另作历史去重用）。
    """
    return sorted(
        [[s.zone, s.index, bool(s.occupied),
          s.unit.name if s.unit else None,
          s.unit.stars if s.unit else None]
         for s in board.slots],
        key=lambda r: (r[0], r[1]))


def _changed_keys(before, after):
    """before/after 指纹里（占位/名/星）变化的格键。"""
    b = {(r[0], r[1]): (r[2], r[3], r[4]) for r in before}
    a = {(r[0], r[1]): (r[2], r[3], r[4]) for r in after}
    return sorted(k for k in set(b) | set(a) if b.get(k) != a.get(k))


class DeploymentPlanner:
    """`_next_deployment` 的显式规划器。"""

    def __init__(self):
        self.state = "IDLE"
        # 待验证移动：{stage, key, src, dst, name, stars, before}。
        self.pending = None
        # 本节点失败计数：move_key -> 验证失败次数（stage 换即清；
        # 达限 pause+清零，无 deferred 跳过集）。
        self.failed = {}
        # §538 低监督同移动达限闩锁集（stage 换即清）：跳过该
        # 移动先开战，防达限清零→重算同移动 20 秒活锁。
        self.latched = set()
        # 已记过 log 的去重键：(stage, layout)。
        self.dedup_logged = set()

    # -- 小工具 ------------------------------------------------------

    @staticmethod
    def _same_unit(board, original, slot):
        """原 `_next_deployment` 的 same_unit 闭包，语义逐字搬。

        暂存核心前重新从当前棋盘确认两张卡；补位时核对原计划的星级。
        """
        return (slot.unit and slot.unit.name == original.unit.name
                and (not board.lineup and original.unit.name != board.core
                     or original.unit.stars is None
                     or slot.unit.stars == original.unit.stars))

    def _log_plan(self, board, event, move=None, **extra):
        _coin_log("deploy_plan", True, stage=board.stage, state=self.state,
                  event=event,
                  move=_move_key(move) if move is not None else None,
                  **extra)

    def _set_pending(self, board, move, key):
        """记下刚返回的移动，待下一轮验证。无源卡时拒记（fail-closed）。"""
        if move[0].unit is None:
            return False
        self.pending = {
            "stage": board.stage,
            "key": key,
            "src": _slot_key(move[0]),
            "dst": _slot_key(move[1]),
            "name": move[0].unit.name,
            "stars": move[0].unit.stars,
            "before": _fingerprint(board),
        }
        return True

    def _verify(self, board, pending):
        """VERIFYING：对 fresh board 验 pending 移动。

        ok 当且仅当：目标格持有该卡（同名，星级按 same_unit 规则）
        且源格不再持有该卡。源格空或被别的卡占都算「不再持有」
        （同轮 elation_cycle_step 买卖可能填备战格）。
        返回 (ok, detail)。
        """
        slots = {_slot_key(s): s for s in board.slots}
        src = slots.get(pending["src"])
        dst = slots.get(pending["dst"])
        name, stars = pending["name"], pending["stars"]
        after = _fingerprint(board)
        extra = [list(k) for k in _changed_keys(pending["before"], after)
                 if k != pending["src"] and k != pending["dst"]]
        if src is None or dst is None:
            return False, {
                "reason": "slot_missing",
                "expect": {"dst": list(pending["dst"]), "name": name,
                           "stars": stars},
                "actual_dst": None, "src_state": "missing",
                "extra_changed": extra,
                "before": pending["before"], "after": after}

        def _holds(slot):
            return (slot.unit is not None and slot.unit.name == name
                    and (stars is None or slot.unit.stars == stars))

        dst_ok = _holds(dst)
        src_holds = _holds(src)
        if src_holds:
            src_state = "holds_unit"
        elif src.unit is not None and src.unit.name == name:
            # §195：同名在源格但星级对不上期望（_holds 为假）——
            # 不是「别的卡」，单独命名供星级跳变签名判读。
            src_state = "holds_name_star_mismatch"
        elif not src.occupied:
            src_state = "empty"
        else:
            src_state = "other:" + (src.unit.name if src.unit else "?")
        detail = {
            "expect": {"dst": list(pending["dst"]), "name": name,
                       "stars": stars},
            "actual_dst": ([dst.unit.name, dst.unit.stars]
                           if dst.unit else None),
            "actual_src": ([src.unit.name, src.unit.stars]
                           if src.unit else None),
            "src_state": src_state,
            "extra_changed": extra,
            # §123 星级不一致专属失败（名字对上、源格不再持有、唯独
            # 目标星级读错/null）：落位动画/hover 扰动帧的典型签名，
            # park+退避重读（见 _verify_with_retry）。期望星级 None 时
            # _holds 已放行星级，stars is not None 是显式 guard。
            "stars_mismatch_only": bool(
                stars is not None
                and dst.unit is not None
                and dst.unit.name == name
                and dst.unit.stars != stars
                and not src_holds),
            # §195 星级跳变签名：源格同名异星（星级读数已知）、
            # 目标格未持有该卡。期望/源星级任一 None 是未知，
            # 不进退避（未知门另管），不猜。
            "star_jump_signature": bool(
                stars is not None
                and src.unit is not None
                and src.unit.name == name
                and src.unit.stars is not None
                and src.unit.stars != stars
                and not (dst.unit is not None
                         and dst.unit.name == name)),
        }
        if dst_ok and not src_holds:
            return True, detail
        detail["reason"] = "dst_mismatch" if not dst_ok else "src_still_holds"
        detail["before"] = pending["before"]
        detail["after"] = after
        return False, detail

    def _read_fresh_board(self, game, stage):
        """fresh 截图重读一盘：`_observe` 取新帧 + `_read_board` 现读。

        与 `_prepare` 本轮读盘同一入口（`_read_board` 用 slot_cache，
        目标格身份首轮已认过，重读命中缓存不开详情）。读不到（截图/
        读盘异常、board None、节点变了）返回 None。
        """
        try:
            frame = game._observe()
            _, board = game._read_board(frame)
        except Exception:
            return None
        if board is None or getattr(board, "stage", None) != stage:
            return None
        return board

    def _verify_star_jump_backoff(self, game, board, pending, detail):
        """§195 星级跳变签名 2/4 秒退避重读（用户令：加避退重试，
        还不行才暂停）。

        每档先 park 移开鼠标（hover 高光是持续扰动，§192 同病）、
        等满时长、取新鲜帧整盘重验：
        - 任一档严格通过 → (True, retry)。
        - 两档新鲜帧都仍是跳变签名且源格星级与首帧同一读数 →
          计划前提（期望星级）被三帧稳定读数证伪，是规划帧误读，
          (False, premise_invalidated=True)，调用方作废计划按
          新鲜盘重算、不计失败次数。
        - 源格读回期望星级而目标仍未持有（真移动失败）、变成
          别的失败、或新鲜盘读不到凑不齐两档确认 → 原失败返回，
          调用方照常计数、达限暂停。不降判据、不容错通过。
        """
        from custom.core import pointer as _pointer
        stable_src_stars = detail["actual_src"][1]
        samples = [{"wait_s": 0,
                    "actual_src": detail.get("actual_src"),
                    "actual_dst": detail.get("actual_dst")}]
        parks = []
        confirmations = 0
        last_detail = detail
        last_fresh = None
        for wait_s in (2, 4):
            parks.append(_pointer.park(
                game, pending["stage"],
                reason="deploy_verify_star_jump",
                missing={f"{pending['src'][0]}{pending['src'][1]}:"
                         f"{pending['name']}"}))
            time.sleep(wait_s)
            fresh = self._read_fresh_board(game, pending["stage"])
            if fresh is None:
                samples.append({"wait_s": wait_s, "board": None})
                continue
            ok, detail2 = self._verify(fresh, pending)
            samples.append({"wait_s": wait_s,
                            "actual_src": detail2.get("actual_src"),
                            "actual_dst": detail2.get("actual_dst")})
            if ok:
                detail2.update(verify_mode="retry",
                               retry_attempts=len(parks),
                               retry_park=parks,
                               star_jump_samples=samples)
                return True, detail2
            if (detail2.get("star_jump_signature")
                    and detail2["actual_src"][1] == stable_src_stars):
                confirmations += 1
                last_detail = detail2
                last_fresh = fresh
                continue
            # 真移动失败/别的失败形态：不再退避，原逻辑计数。
            detail2.update(verify_mode="star_jump_backoff_failed",
                           retry_attempts=len(parks),
                           retry_park=parks,
                           star_jump_samples=samples)
            return False, detail2
        last_detail.update(retry_park=parks,
                           star_jump_samples=samples,
                           retry_attempts=len(parks))
        if confirmations == 2:
            last_detail["verify_mode"] = \
                "star_jump_premise_invalidated"
            last_detail["premise_invalidated"] = True
            # 新鲜盘只供调用方重算，不进 log（调用方 pop）。
            last_detail["_fresh_board"] = last_fresh
        else:
            last_detail["verify_mode"] = "star_jump_backoff_exhausted"
        return False, last_detail

    def _verify_with_retry(self, game, board, pending):
        """VERIFYING：先按 `_verify` 验一次；星级不一致专属失败时
        settle 重读（§124 修法 1，supersede §123 的 2/4 秒盲等）。

        - 严格通过：verify_mode="strict"，retry_attempts=0。
        - park 后星标 ROI 差分判 settle（上限 8 秒，期望星级为
          成功判据）→ fresh 读盘严格通过：verify_mode="retry"，
          settle_samples 记每帧读数/差分。
        - settle 判 settled_wrong（帧稳读数恒错）/timeout：
          verify_mode="star_reread_exhausted" + stars_diag 连通
          块证据，调用方 inspect_pause，不容错、不猜（§123
          用户令：重读验证，不行该 pause 就 pause）。
        - 其他失败（名字不对、源格仍持有、格位缺失、settle 后
          fresh 盘变成别的失败）原样返回，不再重读。
        返回 (ok, detail)。"""
        ok, detail = self._verify(board, pending)
        if ok:
            detail["verify_mode"] = "strict"
            detail["retry_attempts"] = 0
            return True, detail
        if detail.get("star_jump_signature"):
            return self._verify_star_jump_backoff(
                game, board, pending, detail)
        if not detail.get("stars_mismatch_only"):
            return False, detail
        from custom.core import pointer as _pointer
        from custom.core import stars_perception as _sp
        park_ok = _pointer.park(
            game, pending["stage"],
            reason="deploy_verify_star_reread",
            missing={f"{pending['dst'][0]}{pending['dst'][1]}:"
                     f"{pending['name']}"})
        dst_slot = next(
            (s for s in board.slots
             if (s.zone, s.index) == tuple(pending["dst"])), None)
        if dst_slot is None:
            detail["verify_mode"] = "star_reread_exhausted"
            detail["retry_attempts"] = 0
            detail["retry_park"] = [park_ok]
            detail["settle_reason"] = "dst_slot_missing"
            return False, detail
        # §384 首读证据：首验读数/源格/额外变化 + 墙钟，
        # settle 前一帧星标裁剪连通块分数（diag）随行，
        # 下次首读误读可直接对裁剪证据定性，不必回翻截图。
        detail["first_read"] = {
            "actual_dst": detail.get("actual_dst"),
            "actual_src": detail.get("actual_src"),
            "src_state": detail.get("src_state"),
            "extra_changed": detail.get("extra_changed"),
            "wall_ts": round(time.time(), 3),
        }
        try:
            _frame0 = game._observe()
            detail["first_reread_diag"] = _sp.card_stars_diag(
                _frame0, dst_slot)
            detail["first_reread_wall_ts"] = round(time.time(), 3)
        except Exception as _exc384:
            detail["first_reread_diag"] = {
                "error": repr(_exc384)[:200]}
        res = _sp.settle_read_stars(game, dst_slot,
                                    expect=pending["stars"])
        detail["retry_park"] = [park_ok]
        detail["settle_reason"] = res["reason"]
        detail["settle_samples"] = res["samples"]
        detail["retry_stars"] = [s.get("stars")
                                 for s in res["samples"]]
        if res["ok"]:
            fresh = self._read_fresh_board(game, pending["stage"])
            if fresh is not None:
                ok, detail2 = self._verify(fresh, pending)
                detail2.update(
                    retry_park=detail["retry_park"],
                    settle_reason=res["reason"],
                    settle_samples=res["samples"],
                    retry_stars=detail["retry_stars"],
                    first_read=detail["first_read"],
                    first_reread_diag=detail.get(
                        "first_reread_diag"))
                detail = detail2
                if ok:
                    detail["verify_mode"] = "retry"
                    detail["retry_attempts"] = 1
                    return True, detail
                if not detail.get("stars_mismatch_only"):
                    detail["retry_attempts"] = 1
                    return False, detail
            else:
                detail["settle_reason"] = "settled_no_board"
                # §384 settle 已多次一致读=期望（03:36:16
                # 翡翠 bench1 1星->back3 首读 2 星、settle
                # [1,1,1]，黑市浮层开着 fresh 读盘 None，
                # 旧逻辑落 star_reread_exhausted 误暂停）：
                # 首验已确认身份/位置（stars_mismatch_only=
                # dst 同名、src 不再持有）且无额外格变化时，
                # 多次一致重读=期望即接受成功，浮层挡住
                # 整盘重读不推翻已齐的落位证据。额外变化/
                # 一致次数不足照旧走下面暂停，星级门不放宽。
                _consistent = [s for s in detail["retry_stars"]
                               if s == pending["stars"]]
                if (len(_consistent) >= 2
                        and not detail.get("extra_changed")):
                    detail["verify_mode"] = "retry"
                    detail["verify_accept"] = \
                        "settled_consistent_no_board"
                    detail["accepted_stars"] = pending["stars"]
                    detail["retry_attempts"] = 1
                    return True, detail
        # §366 移动中合成/规划帧星级低读：settle 稳定读数
        # 高于期望、源格已空、无其它格变化——移动本身已
        # 落位，期望星级前提被证伪（20:11:44 知更鸟
        # back1 1星->bench0 实读 2星、src empty、extra []
        # 暂停实锤）。新鲜盘复验同签名才作废计划重算，
        # 不计失败；读数低于期望/源格未空/有额外变化
        # 照旧 star_reread_exhausted 暂停，校验门不放宽。
        fresh = self._read_fresh_board(game, pending["stage"])
        if fresh is not None:
            _ok2, detail2 = self._verify(fresh, pending)
            actual = detail2.get("actual_dst") or [None, None]
            if (detail2.get("stars_mismatch_only")
                    and actual[1] is not None
                    and pending["stars"] is not None
                    and actual[1] > pending["stars"]
                    and detail2.get("src_state") == "empty"
                    and not detail2.get("extra_changed")):
                detail2.update(
                    retry_park=detail["retry_park"],
                    settle_reason=res["reason"],
                    settle_samples=res["samples"],
                    retry_stars=detail["retry_stars"],
                    first_read=detail.get("first_read"),
                    verify_mode="merge_premise_invalidated",
                    premise_invalidated=True,
                    retry_attempts=1,
                    _fresh_board=fresh)
                return False, detail2
            # §371 落位后消失：首验盘 dst 已是同名高星、
            # src 空、无额外变化（移动落位证据齐），settle
            # 期间该卡被卖/合并走，新鲜盘 dst/src 双空且
            # 无额外变化——21:46:25 实锤 bench0 赛飞儿1->
            # back2 实读 2 星，coin 段卖掉后 settle 重读
            # 空格星级全 None，§366 新鲜盘同签名要求落空
            # 而暂停。前提（期望星级/落点仍在）已被首验
            # 证据证伪，作废计划按新鲜盘重算；dst 换别人/
            # 有额外变化照旧暂停，校验门不放宽。
            _first_actual = detail.get("actual_dst") or [None, None]
            if (detail.get("stars_mismatch_only")
                    and _first_actual[1] is not None
                    and pending["stars"] is not None
                    and _first_actual[1] > pending["stars"]
                    and detail.get("src_state") == "empty"
                    and not detail.get("extra_changed")
                    and detail2.get("actual_dst") is None
                    and detail2.get("src_state") == "empty"
                    and not detail2.get("extra_changed")):
                detail2.update(
                    retry_park=detail["retry_park"],
                    settle_reason=res["reason"],
                    settle_samples=res["samples"],
                    retry_stars=detail["retry_stars"],
                    first_read=detail.get("first_read"),
                    verify_mode="merge_premise_invalidated",
                    premise_reason="dst_gone_after_landing",
                    premise_invalidated=True,
                    retry_attempts=1,
                    _fresh_board=fresh)
                return False, detail2
        # §384 浮层遮挡延后验证：settle 未确认（ROI 被盖/
        # 读数恒错待整盘复验）且 fresh 整盘读不到（黑市等
        # 浮层开着），首验身份/位置已确认、无额外变化时
        # 不误判暂停——保留 pending 延后到浮层关闭后下轮
        # 重验，有界 3 次，超限照旧 exhausted 暂停。
        if (fresh is None
                and detail.get("stars_mismatch_only")
                and not detail.get("extra_changed")
                and int(pending.get("defer_count") or 0) < 3):
            detail["verify_mode"] = "verify_deferred_no_board"
            detail["verify_deferred"] = True
            detail["retry_attempts"] = 1
            if res.get("diag") is not None:
                detail["stars_diag"] = res["diag"]
            return False, detail
        detail["verify_mode"] = "star_reread_exhausted"
        detail["retry_attempts"] = 1
        if res.get("diag") is not None:
            detail["stars_diag"] = res["diag"]
        return False, detail

    # -- 主入口 ------------------------------------------------------

    def next(self, game, board):
        """一轮部署决策。返回 (source, destination) 或 None。"""
        if board is None:
            from custom.core import coin_actions as _ca
            _none_pause("deployment_board", game=game,
                           kind="unknown")
            return None
        if getattr(board, "capacity", None) is None:
            from custom.core import coin_actions as _ca
            _none_pause("board_capacity", game=game, kind="unknown",
                           stage=getattr(board, "stage", None))
            return None

        # 段 1：节点切换（原 segment 1 语义 + 规划器自有状态清零）。
        if game.deployment_stage != board.stage:
            game.deployment_stage = board.stage
            game.deployment_moves = ()
            game.held_deployment = None
            self.pending = None
            self.failed = {}
            self.latched = set()
            self.dedup_logged = set()
            self.state = "IDLE"

        # VERIFYING：验证上一轮返回的移动。
        if self.pending is not None:
            pending = self.pending
            if pending["stage"] != board.stage:
                # 节点已变（段 1 本应已清；防御）：旧移动无意义，不记失败。
                self.pending = None
            else:
                self.state = "VERIFYING"
                ok, detail = self._verify_with_retry(game, board, pending)
                key = pending["key"]
                fresh_board = detail.pop("_fresh_board", None)
                if detail.get("premise_invalidated"):
                    # §195：期望星级被 2/4 秒两档新鲜帧稳定证伪，
                    # 计划前提是误读帧——作废整条计划、按新鲜盘
                    # 重算，不计失败次数、不暂停。
                    _coin_log("deploy_verify_premise_invalidated", True,
                              stage=board.stage, state=self.state,
                              move=key,
                              attempts=self.failed.get(key, 0),
                              **detail)
                    game.deployment_moves = ()
                    self.pending = None
                    self.state = "IDLE"
                    if fresh_board is not None:
                        board = fresh_board
                elif detail.get("verify_deferred"):
                    # §384 浮层遮挡延后：pending 原样保留
                    # （defer_count 有界递增），本轮不规划
                    # 新移动，等浮层关闭下轮重验同一落位。
                    pending["defer_count"] = int(
                        pending.get("defer_count") or 0) + 1
                    _coin_log("deploy_verify_deferred", True,
                              stage=board.stage, state=self.state,
                              move=key,
                              defer_count=pending["defer_count"],
                              **detail)
                    self.state = "VERIFYING"
                    return None
                elif ok:
                    _coin_log("deploy_verify", True, stage=board.stage,
                              state=self.state, move=key, **detail)
                    self.pending = None
                    self.state = "IDLE"
                else:
                    self.failed[key] = self.failed.get(key, 0) + 1
                    attempts = self.failed[key]
                    shot = _save_fail_shot("deploy_verify")
                    if detail.get("verify_mode") == "star_reread_exhausted":
                        # §123：park+2/4 重读仍星级不一致，直接 pause，
                        # 不等第二次移动尝试、不容错通过。
                        _coin_log("deploy_verify_fail", False,
                                  stage=board.stage, state=self.state,
                                  move=key, attempts=attempts, shot=shot,
                                  **detail)
                        self.failed[key] = 0
                        from custom.core.pause import inspect_pause
                        inspect_pause("deploy_verify_star_mismatch",
                                       game=game, stage=board.stage,
                                       move=str(key),
                                       attempts=attempts, shot=shot,
                                       # §371 暂停自带角色/槽位/
                                       # 期望与感知星级，巡查不
                                       # 必回翻 deploy_verify_fail。
                                       name=pending.get("name"),
                                       src=list(pending["src"]),
                                       dst=list(pending["dst"]),
                                       expect=detail.get("expect"),
                                       actual_dst=detail.get("actual_dst"),
                                       actual_src=detail.get("actual_src"),
                                       verify_mode=detail.get(
                                           "verify_mode"),
                                       retry_stars=detail.get("retry_stars"),
                                       settle_reason=detail.get(
                                           "settle_reason"),
                                       stars_diag=detail.get(
                                           "stars_diag"))
                    elif attempts >= MAX_MOVE_ATTEMPTS:
                        _coin_log("deploy_verify_fail", False,
                                  stage=board.stage, state=self.state,
                                  move=key, attempts=attempts, shot=shot,
                                  **detail)
                        # §101 第二块：达限 pause+清零，恢复后同
                        # 一移动在下面重算中照常重试，不 deferred。
                        self.failed[key] = 0
                        # §538 低监督：同移动连续达限闩锁跳过
                        # 先开战，不再 pause→重算同移动活锁
                        # （05:24 爻光 bench1->back2 拖拽未
                        # 落位 6 连败 before=after、第 7 次
                        # 成功，非感知误判；验证门不放宽）。
                        # 主线照旧 inspect_pause。
                        from custom.core import low_supervision as _ls538
                        if _ls538.enabled():
                            self.latched.add(key)
                            _coin_log("deploy_verify_latched_skip",
                                      True, stage=board.stage,
                                      move=key, attempts=attempts,
                                      shot=shot)
                        else:
                            from custom.core.pause import inspect_pause
                            inspect_pause(
                                "deploy_verify_exhausted",
                                game=game, stage=board.stage,
                                move=str(key),
                                attempts=attempts, shot=shot,
                                expect=detail.get("expect"),
                                actual_src=detail.get("actual_src"),
                                actual_dst=detail.get("actual_dst"),
                                verify_mode=detail.get("verify_mode"),
                                star_jump_samples=detail.get(
                                    "star_jump_samples"))
                    else:
                        _coin_log("deploy_verify", False, stage=board.stage,
                                  state=self.state, move=key,
                                  attempts=attempts, shot=shot,
                                  retry="replan", **detail)
                    # 计划失效整条作废（不修补残缺计划），落到下面重算；
                    # 达限已 pause+清零，重算可再返回同一移动重试。
                    game.deployment_moves = ()
                    self.pending = None
                    self.state = "IDLE"

        # PLANNING：缓存计划校验（原 segment 2 语义逐字搬）。
        self.state = "PLANNING"
        slots = {_slot_key(s): s for s in board.slots}
        while game.deployment_moves:
            original, target = game.deployment_moves[0]
            source = slots.get(_slot_key(original))
            destination = slots.get(_slot_key(target))
            key = _move_key((original, target))
            if key in self.latched:
                self._log_plan(board, "latched_skip",
                               move=(original, target))
                self.state = "IDLE"
                return None
            if source is not None and destination is not None:
                if (self._same_unit(board, original, source)
                        and upstream.can_move(board, source, destination)
                        and (original.unit.name != board.core
                             and not board.lineup
                             or destination.zone != "bench")):
                    self.state = "EXECUTING"
                    if not self._set_pending(board, (source, destination),
                                             key):
                        game.deployment_moves = ()
                        self._log_plan(board, "invalidated",
                                       move=(source, destination),
                                       reason="no_unit")
                        self.state = "IDLE"
                        return None
                    self._log_plan(board, "cached",
                                   move=(source, destination))
                    return source, destination
                if (not source.occupied
                        and self._same_unit(board, original, destination)):
                    # 页面遮罩可能先到，回到棋盘后只根据实际落位消化这一条。
                    game.deployment_moves = game.deployment_moves[1:]
                    if not game.deployment_moves:
                        game.held_deployment = None
                    self._log_plan(board, "consumed",
                                   move=(original, target))
                    continue
            self._log_plan(board, "invalidated", move=(original, target),
                           reason="slot_changed")
            game.deployment_moves = ()

        # 暂存拦截（原 segment 3）。
        if game.held_deployment is not None:
            self._log_plan(board, "held", move=game.held_deployment)
            self.state = "IDLE"
            return None

        # 历史去重（原 segment 4）：同节点已从这套阵容成功执行过部署。
        if (board.front_count and board.used <= board.capacity
                and game._deployment_layout(board)
                in game.deployment_history):
            layout_key = (board.stage, game._deployment_layout(board))
            if layout_key not in self.dedup_logged:
                self.dedup_logged.add(layout_key)
                self._log_plan(board, "dedup")
            self.state = "IDLE"
            return None

        # 重算（原 segment 5：与原调用点同一入口 strategy.deployment）。
        moves = upstream.deployment(board)
        game.deployment_moves = moves
        if not moves:
            self.state = "IDLE"
            return None
        key = _move_key(moves[0])
        if key in self.latched:
            self._log_plan(board, "latched_skip", move=moves[0])
            self.state = "IDLE"
            return None
        self.state = "EXECUTING"
        if not self._set_pending(board, moves[0], key):
            game.deployment_moves = ()
            self._log_plan(board, "invalidated", move=moves[0],
                           reason="no_unit")
            self.state = "IDLE"
            return None
        self._log_plan(board, "new", move=moves[0], plan_len=len(moves))
        return moves[0]


def pending_move(game):
    """§194 只读查询待验证部署移动（status 一等字段）。

    pending 的写入/清除仍只在 DeploymentPlanner 内；这里只把
    {stage, src, dst, name, stars} 副本交给其他意图的前置条件
    读取，不建第二份真相。planner 不存在或 pending 为空返 None。
    """
    planner = getattr(game, "_deployment_planner", None)
    pending = getattr(planner, "pending", None) if planner else None
    if not pending:
        return None
    return {
        "stage": pending.get("stage"),
        "src": tuple(pending["src"]) if pending.get("src") else None,
        "dst": tuple(pending["dst"]) if pending.get("dst") else None,
        "name": pending.get("name"),
        "stars": pending.get("stars"),
    }


def next_deployment(game, board):
    """上游 `_next_deployment` 的唯一委托入口。

    规划器挂在 task 对象上（`game._deployment_planner`），与四份
    backing store 同寿命；task 重建即重建规划器，stage 键防旧状态串局。
    规划器自身异常时记 `deploy_planner_error` + inspect_pause 后
    raise（§101 第二块，不返 None 静默跳过部署）。
    """
    try:
        # §117 部署入口门兜底（prepare 轮顶已 settle 门）；
        # §124 修法 5：未知只剩 pending 目标格星级时放行给
        # verify 的 settle 重读/pause，不被入口门先截胡。
        from custom.core.unknown_gate import (assert_known,
                                              unknown_readings)
        from custom import hooks as _hooks117
        _planner0 = getattr(game, "_deployment_planner", None)
        _pending0 = getattr(_planner0, "pending", None) \
            if _planner0 else None
        _missing0 = unknown_readings(board, _hooks117.state)
        from custom.core.stars_perception import \
            missing_only_pending_dst
        if _missing0 and not missing_only_pending_dst(
                _missing0, _pending0):
            assert_known(board, _hooks117.state,
                         where="next_deployment")
        planner = getattr(game, "_deployment_planner", None)
        if planner is None:
            planner = DeploymentPlanner()
            game._deployment_planner = planner
        return planner.next(game, board)
    except Exception as error:
        from custom.core import coin_actions as _ca
        if getattr(error, "_m7a_paused", False):
            raise
        _coin_log("deploy_planner_error", False,
                  stage=getattr(board, "stage", None),
                  error=repr(error)[:200])
        _hook_pause_raise("deploy_planner_error", error, game=game,
                             stage=getattr(board, "stage", None))
