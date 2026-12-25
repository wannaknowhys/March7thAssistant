"""猫币原语（B 阶段）：买卡 / 穿装 / 合成 / 投影仪 / 扳手 / 出售 / 读充能。

依据 2026-11-21/22 freerun 侦察局实测（见《猫币千星模式-freerun探索.md》）。
全部动作原语 (game, frame, ...) -> (frame, ok)。§101 第二块：
决策 hook 异常不再吞错落回原生——inspect_pause 后 raise；
None 读数在消费点 none_pause fail-closed；有界重试达限
pause+清零（去拉黑，supersede §71/§三十七）。观测层 log 通道
except 保留（§100 丢失计数）。拖拽一律走 drag_action（game._action
确认生效），attempts>=2，吸取 freerun 2-5 起拖拽失败教训。
坐标均为 1920x1080 像素（m7a frame 口径），freerun 归一化坐标已换算。
模板（coin.png / projector.png）C 阶段用真实帧种子，缺失时对应 finder
返回 None，策略按「无此资源」处理。
"""

import json
import os
import time
from collections import deque
from pathlib import Path

from custom.core.actions import drag_action, swap_cover
from custom.core.contracts import (
    Intent, IntentContractError, IntentPreconditionError, run_intent)
from custom.core.logging import dumps as _json_dumps
from custom.core.move_rules import is_action_exempt
from custom.core.unknown_gate import equipment_reading

# §207 穿币名字集（与 core/move_rules、core/intents 同集，
# test_207 守；本地复述避免扩大 move_rules import 面）。
AHA_NAMES = frozenset(("星神★阿哈", "星神☆阿哈"))
PARTNER_NAMES = frozenset(("杨叔", "佩佩", "姵姵", "叽米"))


# §179 执行器拆碎（coin_actions 节）：本文件一切直接输入（裸 _tap /
# _click_to / pyautogui / _dispatch_input / _action / _open_detail /
# _close_detail）一律构造 Intent 过 contracts.run_intent——status
# 前置符合才发输入，act 只发输入，sense 取 fresh 帧派生新 status，
# postcondition 验原效果谓词。经 drag_action / swap_cover /
# execute_tap 的输入不在本节（actions/execute 节迁移），其内部
# 输入由那边的意图覆盖，本文件不重复包（嵌套会撞互斥锁）。
#
# 形状约定（保持各原语签名/返回）：
# - status 是普通 dict 快照：{"frame", "page", ...感知字段}，由
#   sense 从 fresh 帧派生；pre/postcondition 只读 status。
# - 中间重试步（identify 补点、sell 首开详情、audit toggle 等原
#   代码靠下一轮感知判定成败的步）postcondition = 已感知 fresh
#   状态（输入已发、status 已更新）；终端步 postcondition = 原
#   效果谓词（详情打开/合成消耗/备战位腾空/弹层关闭等）。重试
#   退避与有界计数机制原样保留，不因拆碎被单步硬门打断。
# - 契约不符时 run_intent 已 log+inspect_pause+抛
#   IntentContractError；_run_coin_intent 捕获后把 sense 到的帧
#   交回调用方走原软失败路径（log/计数/返 False/unknown），签名
#   与返回不变，代价是终端契约失败现在先暂停再软返回（§99/§100
#   口径）。act 本身抛的异常（上游 _click_to/_action 超时等）不
#   捕获，照原 except 路径走。


def _status(frame, **fields):
    """status 快照：fresh 帧 + 页 + 感知字段（普通数据）。"""
    status = {"frame": frame, "page": getattr(frame, "page", None)}
    status.update(fields)
    return status


def _page_in(status, pages):
    """precondition 页门：pages 为 None（Page 读不到）时不设门，
    否则 status 页须在集合内（页读不到即不符，fail-closed）。"""
    if pages is None:
        return True
    page = status.get("page") if isinstance(status, dict) else getattr(
        status, "page", None)
    return page in pages


def _run_coin_intent(kind, label, *, status, precondition, act, sense,
                     postcondition, game=None, detail=None, nested=False):
    """构造 Intent 并过 run_intent。返 (frame, after, receipt, error)。

    成功 error=None；契约失败（前置/后置/互斥，run_intent 内已
    pause）error=IntentContractError，frame/after 为 sense 到的
    快照（前置失败未 sense 时为 None），调用方据此走原软路径。
    act/sense 抛的非契约异常照常上抛（原 except 语义不变）。"""
    holder = {}

    def _sense():
        frame, after = sense()
        holder["frame"] = frame
        holder["after"] = after
        return frame, after

    intent = Intent(kind, label, precondition=precondition, act=act,
                    sense=_sense, postcondition=postcondition,
                    detail=detail)
    try:
        frame, after, receipt = run_intent(
            intent, status, game=game, nested=nested)
        return frame, after, receipt, None
    except IntentContractError as exc:
        _log("coin_intent_soft_fail", False, kind=kind, label=label,
             error=repr(exc)[:200])
        return holder.get("frame"), holder.get("after"), None, exc


def _exempt_name(slot):
    """§116 伙伴/SPECIAL 全豁免：slot 单位命中豁免集返名字，否则 None。

    通用动作 choke point（wrench/projector/sell/strippable）共用，
    候选层另显式排除，双层防漏。equip 例外不走本函数：
    阿哈件放行阿哈（_equip_exempt_name）。"""
    name = slot.unit.name if getattr(slot, "unit", None) else None
    return name if is_action_exempt(name) else None




def _equip_exempt_name(slot, kind):
    """equip choke point 豁免：伙伴一切装备不拖；阿哈只放行
    阿哈件，普通装备/骰子/财富宝钻仍豁免（§520 翻飞之币
    例外已删）。"""
    name = slot.unit.name if getattr(slot, "unit", None) else None
    if name in PARTNER_NAMES:
        return name
    if name in AHA_NAMES and kind not in (
            "aha_simple", "aha_advanced"):
        return name
    return None

def _equip_ledger():
    """§140 装备账本入口：hooks.state.equip_ledger（单例状态）。
    取不到返 None，调用方只记 log 不猜账。"""
    try:
        from custom import hooks
        return hooks.state.equip_ledger
    except Exception:
        return None


def _bag_count(frame):
    try:
        return len(frame.inventory_items()) + len(
            frame.spare_inventory_items())
    except Exception:
        return None


def _eq_transition(kind, slot, item_name, before, after, expect):
    """§140 source/dst 双侧转移验证 + [EQ] log。返 ok。"""
    from custom.core import equip_tracking as _et
    ok, detail = _et.verify_transition(kind, before, after, expect)
    _log("equip_transition", ok, tag="[EQ]",
         slot=slot.zone + str(slot.index),
         name=slot.unit.name if getattr(slot, "unit", None) else None,
         item=item_name, **detail)
    return ok


PROJECTOR_TEMPLATE = Path("custom/assets/projector.png")
SYNTH_CONFIRM_TEMPLATE = Path("custom/assets/synth_confirm.png")
SYNTH_CANCEL_TEMPLATE = Path("custom/assets/synth_cancel.png")
# 点读落地模板（2026-11-27 用户令）：点开详情 OCR 认出名后，把背包
# 图标裁图（原始点 48x48 → 40x40）存为模板，下次同件直接模板命中，
# 不再点详情。只存 JSON 已验名，防 OCR 误读污染；文件已存在不覆写。
EQUIP_TEMPLATE_DIR = Path("custom/assets/equip_templates")
EQUIP_TEMPLATE_INDEX = EQUIP_TEMPLATE_DIR / "index.json"
_SAVED_TEMPLATES = None  # {name: 40x40 RGB np.ndarray}，懒加载 + 保存时增补
_AHA_TEMPLATES = {}  # §342 {name: (tag, 64x64 整格含角标模板)}
_AHA_BADGE = None  # §342 角标模板灰度缓存（False=缺失）
AHA_BADGE_PATH = Path("custom/assets/aha_badge.png")
_AHA_LOCK = None  # §343 横幅锁槽模板灰度缓存（False=缺失）
AHA_LOCK_PATH = Path("custom/assets/aha_slot_locked.png")
AHA_BANNER_SLOT_CENTERS = ((482, 345), (522, 345), (562, 345))
# 备战席肖像模板库（§57，2026-12-04）：备战席原尺寸肖像（slot_mark 裁图
# [1:47, 6:54]，46x48），按角色名 key；场上脸模板跨尺寸/跨取景匹配备战席
# 最高 0.67（离线扫尺度实锤），备战席原生模板互匹配 0.982。index.json 记
# 角色名→ASCII 文件名（§48 同款：imencode/imdecode 存取，中文名不直接
# 做文件名）；文件已存在不覆写，首版为准。
BENCH_PORTRAIT_DIR = Path("custom/data/bench_portraits")
BENCH_PORTRAIT_INDEX = BENCH_PORTRAIT_DIR / "index.json"
BENCH_PORTRAIT_THRESHOLD = 0.70  # 与 slot_portrait_matches / 七尺度同阈值，不降
_BENCH_PORTRAITS = None  # {name: 46x48 RGB np.ndarray}，懒加载 + 保存时增补
SYNTH_DIALOG_AREA = (1450, 150, 1920, 950)
TOOL_AREA = (1500, 90, 1910, 230)
# §233 C：合成确认/取消锚点回退已删——只点 §175 双锚定感知给的
# ✓/✗ 点，无弹窗不发确认点击（假 ✓ (1728,323) 构造上不可达）。
# 上游 _inventory_column 在追踪条检测失败时 start=248，实际图标中心在 271 起
# （2026-11-22 freeuse 实测：271/348/502/579 拖拽成功，248 系点偏高 23px 拖空）。
INV_Y_OFFSET = 23
COIN_LOG = Path("custom/data/coin_log.jsonl")
_LAST_DIAG = 0.0

# 完整 call history（2026-11-25 用户要求）：猫币关键原语的调用序列，
# 失败时随 log 一起打出，免得只看一条 error 猜不到前因。deque 上限 80，
# 每条 (ts, func, compact detail)。_call_log 由原语与策略层调用；
# recent_call_history(n) 供失败日志附带。
_CALL_HISTORY = deque(maxlen=80)

# §136 A1 吞异常埋点（批 A 第一步，只 log 不改行为）：coin_actions
# 141 处 except 逐处定级（清单见 design §136），97 处 A-silent
# 静默降级在此计数。log 标记约定（用户令 [] 好搜索）：
#   grep -F "[EXC]" coin_log.jsonl        全部吞异常
#   grep -F "[A1-" coin_log.jsonl         本文件 A1 埋点
#   grep -F "[A1-042]" coin_log.jsonl     单个 site
# 节流：每 site 首发 + 每 50 次发一条，count 字段是真总数，
# 防热循环 site（模板匹配/逐格扫描）刷爆 log；频率看 count
# 差值，不看条数。A3 转 guarded 时按清单 site 逐组摘埋点。
_A1_EXC_COUNTS = {}


def _a1_note(site, exc, explicit=False):
    """A1 计数 log：永不抛（自身失败 stderr 明示，B 级）。
    §332 删原生改显式 log：explicit=True 的 site 每次都记
    （真实发生过的 A1-017/021 详情打开超时），不再节流
    伪装 absent；其余 site 首发+每 50 次防刷爆。"""
    try:
        n = _A1_EXC_COUNTS.get(site, 0) + 1
        _A1_EXC_COUNTS[site] = n
        if explicit or n == 1 or n % 50 == 0:
            _log("exception_swallowed", False, tag="[EXC]", site=site,
                 msg=f"[EXC]{site}", count=n, error=repr(exc)[:200])
    except Exception as _exc_log:
        import sys as _sys
        print(f"[EXC]a1_note_log_failed site={site} "
              f"error={_exc_log!r}", file=_sys.stderr)


def none_pause(reason, /, game=None, **detail):
    """core/pause.none_pause 的本地入口（旧离线 stub 只有
    inspect_pause 时退化为同义 pause，log 仍记 none_unknown）。"""
    try:
        from custom.core.pause import none_pause as _np
        return _np(reason, game=game, **detail)
    except ImportError:
        _log("none_unknown", False, reason=reason, **detail)
        from custom.core.pause import inspect_pause
        return inspect_pause("none_unknown:" + reason, game=game,
                              **detail)


def note_bounded_failure(counts, key, limit, reason, game=None, **detail):
    """core/pause.note_bounded_failure 本地入口（stub 退化同上）。

    §517：合成类 exhausted 且低监督模式开 → 登记抑制该对
    （low_supervision.note_synth_pair_exhausted），否则计数清零
    后选对层原样再选、continue_safe 活锁。主线不登记。"""
    try:
        from custom.core.pause import note_bounded_failure as _nb
        exhausted = _nb(counts, key, limit, reason, game=game,
                        **detail)
    except ImportError:
        n = counts.get(key, 0) + 1
        if n >= limit:
            counts[key] = 0
            _log("bounded_retry_exhausted", False, reason=reason,
                 key=str(key), fails=n, limit=limit, **detail)
            from custom.core.pause import inspect_pause
            inspect_pause(reason, game=game, key=str(key), fails=n,
                           limit=limit, **detail)
            exhausted = True
        else:
            counts[key] = n
            exhausted = False
    if exhausted and str(reason).startswith("synth_"):
        try:
            from custom.core import low_supervision as _fm517
            _fm517.note_synth_pair_exhausted(
                detail.get("names"), reason=reason)
        except Exception:
            pass
    return exhausted


class PausedError(RuntimeError):
    """已 inspect_pause 过的失败：外层 handler 见此直接 raise，
    不重复 pause、不落回原生（§101 第二块）。"""

    _m7a_paused = True


def hook_pause_raise(reason, exc, game=None, **detail):
    """§101 第二块：决策 hook 吞错落回原生处改 pause+raise。
    §354 catch-all 落 traceback 末帧行号（只 repr 无行号
    定位不到出错调用，16:57 实锤）。"""
    from custom.core.pause import inspect_pause
    tb = None
    try:
        import traceback
        frames = traceback.extract_tb(exc.__traceback__)
        if frames:
            fr = frames[-1]
            tb = (f"{fr.filename.rsplit('/', 1)[-1].rsplit(chr(92), 1)[-1]}"
                  f":{fr.lineno} {fr.name}")
    except Exception:
        tb = None
    inspect_pause(reason, game=game, error=repr(exc)[:200],
                  error_tb=tb, **detail)
    # §359 低监督模式:处置已在 inspect_pause 内完成(处置已完成
    # 永不弃局),不再 raise PausedError 杀 loop,调用方续跑。
    try:
        from custom.core import low_supervision
        if low_supervision.enabled():
            return
    except Exception as _fe:
        if getattr(_fe, "_m7a_paused", False):
            raise
    raise PausedError(reason) from exc


def none_pause_raise(reason, /, game=None, **detail):
    """None 读数 none_pause 后 raise PausedError（不落回原生）。
    §359 低监督模式处置后不 raise,调用方按安全收尾续跑。"""
    none_pause(reason, game=game, **detail)
    try:
        from custom.core import low_supervision
        if low_supervision.enabled():
            return
    except Exception as _fe:
        if getattr(_fe, "_m7a_paused", False):
            raise
    raise PausedError("none_unknown:" + reason)
_PROC_HISTORY = Path("custom/data/proc_history.jsonl")


def _call_log(func, **detail):
    try:
        entry = {"ts": time.strftime("%H:%M:%S"), "fn": func, **detail}
        _CALL_HISTORY.append(entry)
        try:
            from custom.core import trace as _trace
            _trace.record("call", func, detail)
        except Exception:
            pass
        _PROC_HISTORY.parent.mkdir(parents=True, exist_ok=True)
        with _PROC_HISTORY.open("a", encoding="utf-8") as f:
            f.write(_json_dumps(entry) + "\n")
    except Exception:
        pass


def recent_call_history(n=15):
    try:
        return list(_CALL_HISTORY)[-n:]
    except Exception:
        return []

# bwiki 装备数据（2026-11-24 用户定为准绳）：simples 8 / advanced 38 / recipes 36。
_EQUIP_DATA = None  # (simples set, advanced set, recipes [(inputs tuple, output)], shorthand dict)
_EQUIP_DATA_PATH = Path("custom/data/currency_wars_equipment.json")
# 点读识别节流：同一背包点 180 秒内不重复点开详情（避免反复弹层）。
_IDENTIFY_COOLDOWN = {}
_IDENTIFY_COOLDOWN_S = 15
# 点读结果缓存（§178 三层分离，2026-12-15 21:08 实锤 supersede
# 「同局内背包物品不挪位」假设）：穿走一件后背包自动压缩补位，
# (1766,579) 闪光手榴弹穿走、猫币上移补位，坐标缓存 180s TTL 把
# 猫币读成手榴弹连拖三败暂停。坐标不是身份，缓存不得跨背包状态
# 转移存活。
# - 感知层 inventory_kinds：只读新鲜帧；缓存条目绑定背包状态版本
#   + 背包件数签名，版本/件数任一对不上即判状态已转移、全清后
#   新鲜点读（外部拾取/奖励/黑市买入等未走本文件动作的转移靠
#   件数签名兜底检出）。
# - 执行层 equip/synthesize/wrench/projector/sell：只产出效果证据
#   （ok / 不确定失败），不直接维护坐标身份。
# - 状态层 note_bag_transition：收到证据即递增版本 + 全清坐标
#   缓存与点读节流（补位可多格换位，只清一格不够）；下一轮感知
#   重新展开。TTL 只作同状态内加速上限，不再是身份有效期。
# 条目：point -> (name, kind, ts, bag_version, bag_count)。
_IDENTIFY_CACHE = {}
_IDENTIFY_CACHE_TTL_S = 180
_BAG_VERSION = 0


def bag_version():
    """当前背包状态版本（状态转移递增；感知缓存绑定此版本）。"""
    return _BAG_VERSION


def _note_identify_cache(point, name, kind, bag_count):
    """§370 点读认名写坐标缓存的单点入口。

    identify_item_at 只交 (name, kind)，不写缓存——缓存条目
    须绑 bag_version+件数签名，只有调用方知道当前背包总件数。
    此前只有 inventory_kinds(game) 路径写缓存，synthesize
    §364 直调点读认名后不写，重拍快照模板仍不过门
    （21:12 斩首行动 0.911/特权 0.901，点读 OCR 已认名
    仍 unknown=1 暂停）。一切直调点读认名的调用方都走
    这里登记，感知账单点真相。"""
    if name:
        _IDENTIFY_CACHE[tuple(point)] = (
            name, kind, time.time(), _BAG_VERSION, bag_count)


def note_bag_transition(reason, *, uncertain=False):
    """§178 状态层入口：背包内容已变（或可能已变）→ 版本+1、全清
    坐标识别缓存与点读节流。执行层一切改变背包的成功动作、以及
    结果不确定的失败（拖拽已发、效果未确认）都必须报到这里；
    宁可多点读一次，不许拿旧坐标身份继续拖。返回新版本。"""
    global _BAG_VERSION
    _BAG_VERSION += 1
    cleared = len(_IDENTIFY_CACHE)
    _IDENTIFY_CACHE.clear()
    _IDENTIFY_COOLDOWN.clear()
    _log("identify_cache_cleared", True, scope="bag_transition",
         reason=reason, uncertain=bool(uncertain),
         bag_version=_BAG_VERSION, cleared=cleared)
    return _BAG_VERSION


def clear_identify_cache():
    """全清坐标缓存（F11 恢复/合成弹窗处理完等外部状态不明时）：
    同样走状态转移（版本递增），旧条目即使被别处引用也对不上。"""
    return note_bag_transition("external_clear", uncertain=True)


def _invalidate_identify_cache(*points):
    """合成路径旧入口（§22 只清两点）：§178 起合成同样压缩补位、
    产物入包，多格换位，只清两点不够——全清走状态转移。points
    仅保留签名兼容，不再决定清理范围。"""
    return note_bag_transition("synthesize", uncertain=False)


# 点读识别已禁用（2026-11-24）：identify_item_at 点开详情后
# _close_detail 关不掉弹层（equip_identify_close 连续 4 次 ok=false），
# 弹层挡棋盘致 loop 在 1-9 反复 currencywars_unavailable（3 次）。
# unknown 物品暂按 unknown 处理（永不算进阶），待关详情机制修好再开。
# 2026-11-24 用户定：关详情改点棋盘左侧安全位 (500,550)（见
# identify_item_at finally），点读识别重新开启。
_IDENTIFY_CLICK_ENABLED = True

# 点读失败有界重试（§101 第二块，supersede §三十七点位拉黑）：
# 同一点击点累计失败达 IDENTIFY_FAIL_LIMIT → inspect_pause +
# 计数清零，恢复后照常点读，永不整局跳过该点。计数记在
# MatchState 字段并由 reset_match 清理。
IDENTIFY_FAIL_LIMIT = 3
SYNTH_FAIL_LIMIT = 3  # §101 第二块：合成同对失败有界重试
# §470 预览错配/未知有界计数（调用方未给 fail_counts 时用，
# 如钻链；同对连续达 SYNTH_FAIL_LIMIT 暂停拿证据不无限拖）。
_PREVIEW_FAIL_COUNTS = {}


def _note_identify_fail(state, key, game=None):
    """记一次点读失败（只在详情打不开/无匹配时调）；达限 pause+
    清零。成功时调 _clear_identify_fail 清零。返回是否已 pause。"""
    if state is None or not key:
        # 无 state 无法计数：名字 None 本身即 unknown，pause 不跳过。
        none_pause("equip_identify_name", game=game, kind="unknown",
                   point=list(key) if key else None, counted=False)
        return True
    counts = getattr(state, "identify_fail_counts", None)
    if counts is None:
        counts = state.identify_fail_counts = {}
    return note_bounded_failure(
        counts, key, IDENTIFY_FAIL_LIMIT, "equip_identify_exhausted",
        game=game, point=list(key), fail_reason="detail_no_match")


def _clear_identify_fail(state, key):
    """点读成功即清零该点失败记数。"""
    if state is None or not key:
        return
    counts = getattr(state, "identify_fail_counts", None)
    if counts:
        counts.pop(key, None)


_JUNK_NAMES = None


def _junk_names():
    """垃圾档装备名（JSON junk 键），如垃圾袋；不入简易/进阶，不用于猫币链。"""
    global _JUNK_NAMES
    if _JUNK_NAMES is not None:
        return _JUNK_NAMES
    try:
        with _EQUIP_DATA_PATH.open(encoding="utf-8") as f:
            raw = json.load(f)
        _JUNK_NAMES = set(raw.get("junk") or [])
    except Exception as exc:
        # §101 第二块：装备名表读不到不静默空集（空集会把已知物
        # 全判 unknown 反复点读），pause 后 raise。
        hook_pause_raise("equip_name_table_unreadable", exc,
                         table="junk")
    return _JUNK_NAMES


_EMBLEM_NAMES = None
_OTHER_NAMES = None


def _emblem_names():
    """星徽名（JSON emblems 键，图鉴 52-72 共 21 枚）。认作 emblem，不入
    简易/进阶，identify 读到即跳过，不再反复点读（2026-11-27 小小巨人
    星徽连着 6 次 no_match 的根因：星徽不在旧 JSON 里）。"""
    global _EMBLEM_NAMES
    if _EMBLEM_NAMES is not None:
        return _EMBLEM_NAMES
    try:
        with _EQUIP_DATA_PATH.open(encoding="utf-8") as f:
            raw = json.load(f)
        _EMBLEM_NAMES = set(raw.get("emblems") or [])
    except Exception as exc:
        # §101 第二块：装备名表读不到不静默空集（空集会把已知物
        # 全判 unknown 反复点读），pause 后 raise。
        hook_pause_raise("equip_name_table_unreadable", exc,
                         table="emblems")
    return _EMBLEM_NAMES


def _other_names():
    """其他已知物品名（JSON misc 键：杂项 53）。认作 other，不入简易/
    进阶，identify 读到即跳过，不再反复点读。特权不归这里：特权已并
    入 advanced（2026-11-27 用户定，可当进阶穿）。"""
    global _OTHER_NAMES
    if _OTHER_NAMES is not None:
        return _OTHER_NAMES
    try:
        with _EQUIP_DATA_PATH.open(encoding="utf-8") as f:
            raw = json.load(f)
        _OTHER_NAMES = set(raw.get("misc") or [])
    except Exception as exc:
        # §101 第二块：装备名表读不到不静默空集（空集会把已知物
        # 全判 unknown 反复点读），pause 后 raise。
        hook_pause_raise("equip_name_table_unreadable", exc,
                         table="misc")
    return _OTHER_NAMES


def _expand_shorthand(name, shorthand):
    """shorthand 单字展开（章→生命之花等）；已是全名则原样返回。"""
    if isinstance(name, str) and len(name) == 1 and name in shorthand:
        return shorthand[name]
    return name


def equipment_data():
    """bwiki 装备数据（JSON 为准绳），返回 (simples, advanced, recipes, shorthand)。

    recipes 为 [(inputs tuple, output)]，inputs 已按 shorthand 展开为全名。
    加载失败时 inspect_pause 后 raise（§101 第二块，不落回上游
    老数据）；结果缓存。
    """
    global _EQUIP_DATA
    if _EQUIP_DATA is not None:
        return _EQUIP_DATA
    try:
        with _EQUIP_DATA_PATH.open(encoding="utf-8") as f:
            raw = json.load(f)
        simples = set(raw.get("simples") or [])
        # 特权 = 进阶的强化版，可当进阶穿（2026-11-27 用户定）；不能靠
        # 合成获得，故不在 recipes 里，只并入 advanced 参与穿戴。
        advanced = set(raw.get("advanced") or []) | set(raw.get("privilege") or [])
        shorthand = dict(raw.get("shorthand") or {})
        recipes = []
        for r in raw.get("recipes") or []:
            inputs = [_expand_shorthand(x, shorthand) for x in (r.get("inputs") or [])]
            output = r.get("output")
            if len(inputs) == 2 and output:
                recipes.append((tuple(inputs), output))
        if not simples or not advanced or not recipes:
            raise ValueError("equipment json incomplete")
        _EQUIP_DATA = (simples, advanced, recipes, shorthand)
        return _EQUIP_DATA
    except Exception as exc:
        _log("equip_data_unreadable", False, error=repr(exc)[:200])
        # §101 第二块：装备数据读不到不落回上游老数据，pause+raise。
        hook_pause_raise("equip_data_unreadable", exc)


def _classify_equip(name):
    """按图鉴 JSON 分类：simple / advanced / junk / emblem / other / unknown。

    name 为 None 或不在诸表里 → unknown（不许当进阶用）。
    junk（垃圾袋）不入简易/进阶，认出来就不反复点读。
    emblem（星徽）与 other（杂项，含翻飞之币——§520 coin
    kind 已删）同理：认出来即跳过，不当进阶穿、不反复点读。
    特权已并入 advanced（用户定：可当进阶穿，只是更强、
    不能合成获得）。
    """
    simples, advanced, _recipes, _sh = equipment_data()
    # §342 阿哈件显示名带后缀，本体类别决定 aha_simple/advanced；
    # 本体不在表内 = unknown_aha，绝不退回普通件。
    if name and name.endswith("·阿哈版"):
        base = name[:-len("·阿哈版")]
        if base in simples:
            return "aha_simple"
        if base in advanced:
            return "aha_advanced"
        return "unknown_aha"
    if name in simples:
        return "simple"
    if name in advanced:
        return "advanced"
    if name in _junk_names():
        return "junk"
    if name in _emblem_names():
        return "emblem"
    if name in _other_names():
        return "other"
    return "unknown"


def _levenshtein(a, b):
    """字符级编辑距离（Levenshtein）。中文按字算，骰→般这类一字错读距离为 1。"""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (0 if ca == cb else 1)))
        prev = cur
    return prev[len(b)]


def _fuzzy_match_name(ocr_text, all_names, max_dist=1):
    """OCR 一字错读时，找编辑距离<=max_dist 的唯一候选名。

    有且仅有 1 个候选才返回；0 个或 >=2 个（有歧义）返回 None，不猜。
    """
    candidates = [name for name in all_names if _levenshtein(ocr_text, name) <= max_dist]
    if len(candidates) == 1:
        return candidates[0]
    return None


def _read_detail_name(frame, all_names, areas):
    """在详情名区 OCR 匹配全部装备名，返回匹配到的名字（无匹配返回 None）。

    用 matching（不是 find）避免多匹配时返回 None；多命中时取置信度最高者。
    精确匹配失败时退到模糊匹配（2026-11-27：OCR 骰→般一字错读，实锤）：
    对名区 OCR 文本做编辑距离<=1 的唯一候选匹配；有歧义不认。
    """
    for area in areas:
        try:
            matches = frame.matching(all_names, area)
        except Exception as _a1_exc:
            _a1_note("[A1-012]", _a1_exc)
            matches = ()
        if matches:
            best = max(matches, key=lambda lb: getattr(lb, "confidence", 0))
            if best.text in all_names:
                return best.text
    # 模糊匹配：精确匹配全失败时，对名区原始 OCR 文本逐条试一字容错。
    for area in areas:
        try:
            labels = frame.texts(area)
        except Exception as _a1_exc:
            _a1_note("[A1-013]", _a1_exc)
            labels = ()
        for lb in labels:
            text = getattr(lb, "text", "") or ""
            if not text or text in all_names or len(text) < 4:
                continue
            cand = _fuzzy_match_name(text, all_names, max_dist=1)
            if cand:
                _log("equip_identify_fuzzy", True, ocr_text=text, name=cand)
                return cand
    return None


def _maybe_pause_for_temp_inspect(name, point):
    """§59 临时探针（2026-12-09 用户令）：点读出「随便骰子·特权」时，
    趁详情还开着截图并暂停 loop，看清内容描述再定穿装规则。
    只停一次/进程（latch 在 core/pause.py）；定规则后整段删除。"""
    if name != "随便骰子·特权":
        return
    from custom.core import pause as _pause

    if _pause.inspection_pause_done():
        return
    shot = _save_fail_shot("dice_privilege_detail")
    _pause.pause_for_inspection(
        "dice_privilege", name=name, point=list(point), shot=shot)


def identify_item_at(game, frame, point, state=None):
    """点背包格弹出详情读装备名（bwiki JSON 为准绳），返回 (name|None, kind)。

    流程：点该格 → 等详情弹出 → 在详情名区 OCR 匹配 JSON 全部装备名
    → 返回 (name, kind)。一次没匹配上按 2s/4s/8s 退避换新帧重读；
    重试耗尽仍无匹配记 unknown。始终尝试关详情，不抛异常。

    §三十七：主循环四轮仍打不开详情时，raw 点（去掉 +23 精修偏移）
    再点一次；详情打不开/无匹配的失败按点位记数，达
    IDENTIFY_FAIL_LIMIT 时 inspect_pause+清零（§101 第二块去拉黑；
    state 传 None 时无法计数，名字 None 直接 none_pause）。
    成功清零该点记数。

    UI 假设（待实机验证）：点背包格弹出右上详情弹层，名在详情名区
    （角色详情同款 DETAIL_NAME (1480,199,1806,251)，放宽区为
    (1300,150,1900,350)）；关详情走 game._close_detail（点左上 (12,12)
    回 BOARD）。若点格不弹详情或名区读不到，返回 (None, "unknown")。
    """
    try:
        from tasks.weekly.currency_wars_ui import DETAIL_NAME, Page
    except Exception as _a1_exc:
        _a1_note("[A1-014]", _a1_exc)
        DETAIL_NAME = (1480, 199, 1806, 251)
        Page = None
    simples, advanced, _recipes, _sh = equipment_data()
    junk = _junk_names()
    emblems = _emblem_names()
    other = _other_names()
    all_names = sorted(simples | advanced | junk | emblems | other | {n + "·阿哈版" for n in (simples | advanced)})  # §342
    # §196（2026-12-16 用户令）：删除 2026-11-28 加的主角光环待选
    # 识别守卫。旧守卫在备战按钮为“选择主角”或 halo_preview 为真时
    # 静默返回 unknown、不点背包，依据是当时一格 no_match、一格
    # “点开不可靠”；2026-12-16 13:33 现场截图实证按钮为“选择主角”
    # 时背包详情能点开（碎星斩舰刀详情开着），守卫过宽且静默无痕，
    # 还经 inventory_kinds 冷却记成 equip_identify 假失败。先删了试：
    # 点不开就走下方正常点读失败路径（退避/raw 重试/计数/截图/达限
    # 暂停），反向撞墙时以那次 log+截图定性，不预先加容错。
    # synthesize 入口的同款守卫证据较硬（三次合成失败），本节不动。
    # 点读落地（2026-11-27 用户令）：先抓原始点背包裁图，OCR 认出名后
    # 存为模板。point 是 _refine_point 给的拖拽点（+23），原始点须 -23。
    # 裁图取自传入的 BOARD 帧（点读前），与点击的是同一帧同一格。
    _raw_crop = None
    try:
        rx, ry = point[0], point[1] - INV_Y_OFFSET
        _raw_crop = frame.crop((rx - 24, ry - 24, rx + 24, ry + 24))
    except Exception as _a1_exc:
        _a1_note("[A1-016]", _a1_exc)
        _raw_crop = None
    # 装备详情名区（2026-11-25 实测右置面板 + 2026-12-02 左置面板）：
    # 详情弹层的名字行 y≈140-172，但面板有两种横向位置——右置时名在
    # x≈1455-1750（now_1311.png），左置时名在 x≈1248-1348
    # （identify_miss_20261202-110628.png，亮像素列扫）。旧
    # EQUIP_DETAIL_NAME (1440,130,1850,185) 从左置名右缘往右 92px 起框，
    # 名带里零亮像素，恒 no_match；DETAIL_NAME (y 199-251) 框住的是
    # “进阶装备”副标题；放宽区 (1300,150,1900,350) 左缘 x=1300 把左置
    # 名前两个字切掉。加宽后名区覆盖两个位置，装备名区放最前，余下作回退。
    EQUIP_DETAIL_NAME = (1240, 130, 1900, 190)
    name_areas = [EQUIP_DETAIL_NAME, DETAIL_NAME, (1240, 140, 1900, 350)]
    detail_open = False
    # 页面已变标志（2026-11-27 实锤，见下方）：点读决策用的帧是遭遇页
    # 出现前的 BOARD 帧，点落到已变的 CHOICE 遭遇页上 → no_match 假
    # 失败；且 finally 的 (500,550) 关详情点落在遭遇其一卡左缘，有误
    # 选卡风险。置位时立即中止，不记失败、不存截图、不关详情。
    page_changed = False
    # §179 点读意图前置页集：与下方 page_changed 中止口径同一集合
    # （可点背包页）。快照页不在集内 = 意图已过期，不发输入。
    _allowed_pages = None if Page is None else (
        Page.BOARD, Page.DETAIL, Page.SHOP, Page.TIMED_SHOP,
        Page.RAIL_SHOP, Page.BLACK_MARKET, Page.UNKNOWN)
    try:
        for attempt, wait_s in enumerate((0, 2, 4, 8)):
            if attempt == 0:
                # 点背包格直至详情打开：用上游 _click_to（带重试，直至
                # page==DETAIL），不用单次 _tap。2026-11-25 实锤：单次
                # _tap 常点不开详情（detail_open=false），重试补点也
                # 救不回来；_click_to 是 _open_detail 同款，稳。
                # §179：中间步意图——前置=可点背包页，act 只点，
                # sense fresh 帧，后置=已感知（详情开没开由本循环
                # 下方判定 + 补点/raw 终端步兜底）。
                _before = frame
                _act_frame = [frame]

                def _open_act():
                    if Page is not None and hasattr(game, "_click_to"):
                        _act_frame[0] = game._click_to(
                            _before, lambda f: point,
                            lambda f: f.page == Page.DETAIL,
                            "未打开背包物品详情", seconds=6, attempts=2)
                    else:
                        _act_frame[0] = game._tap(_before, point)
                        time.sleep(1.0)
                    return _act_frame[0]

                def _open_sense():
                    fresh = _fresh_frame(game, 0)
                    sensed = fresh if fresh is not None else _act_frame[0]
                    return sensed, _status(
                        sensed, point=list(point), attempt=attempt,
                        sensed=fresh is not None)

                try:
                    _sensed, _after, _rc, _err = _run_coin_intent(
                        "identify_open", "attempt0",
                        status=_status(frame, point=list(point)),
                        precondition=lambda s: _page_in(
                            s, _allowed_pages),
                        act=_open_act, sense=_open_sense,
                        postcondition=lambda b, a: (
                            a.get("frame") is not None),
                        game=game,
                        detail={"point": list(point), "attempt": 0})
                    if _sensed is not None:
                        frame = _sensed
                except Exception as _a1_exc:
                    _a1_note("[A1-017]", _a1_exc, explicit=True)
                    # _click_to 未打开详情 → 走重试循环（补点）。
                    fresh = _fresh_frame(game, 0)
                    if fresh is not None:
                        frame = fresh
            else:
                # 重试：详情未开时补点一次（2026-11-25 实锤：首点点歪/
                # 未注册时，重试只等不等、永久 no_match；背包 4 件连读
                # 失败即此因。详情已开时不补点，免得点掉弹层）。
                # §179：补点同为中间步意图，前置=可点页且详情未开，
                # sense 按退避 wait_s 取 fresh 帧（取不到照原 break）。
                if Page is not None and frame.page != Page.DETAIL:
                    _before = frame
                    _act_frame = [frame]

                    def _retap_act():
                        _act_frame[0] = game._tap(_before, point)
                        time.sleep(1.0)
                        return _act_frame[0]

                    def _retap_sense():
                        fresh = _fresh_frame(game, wait_s)
                        sensed = (fresh if fresh is not None
                                  else _act_frame[0])
                        return sensed, _status(
                            sensed, point=list(point), attempt=attempt,
                            sensed=fresh is not None)

                    try:
                        _sensed, _after, _rc, _err = _run_coin_intent(
                            "identify_open", f"attempt{attempt}",
                            status=_status(frame, point=list(point)),
                            precondition=lambda s: (
                                _page_in(s, _allowed_pages)
                                and s.get("page") != Page.DETAIL),
                            act=_retap_act, sense=_retap_sense,
                            postcondition=lambda b, a: (
                                a.get("frame") is not None),
                            game=game,
                            detail={"point": list(point),
                                    "attempt": attempt})
                        if _after is not None and not _after.get(
                                "sensed"):
                            break
                        if _sensed is not None:
                            frame = _sensed
                        else:
                            # 前置不符（页已变）：不补点，取 fresh 帧
                            # 交下方 page_changed 判定中止。
                            fresh = _fresh_frame(game, wait_s)
                            if fresh is None:
                                break
                            frame = fresh
                    except Exception as _a1_exc:
                        _a1_note("[A1-018]", _a1_exc)
                        fresh = _fresh_frame(game, wait_s)
                        if fresh is None:
                            break
                        frame = fresh
                else:
                    fresh = _fresh_frame(game, wait_s)
                    if fresh is None:
                        break
                    frame = fresh
            if Page is not None:
                try:
                    if frame.page == Page.DETAIL:
                        detail_open = True
                except Exception as _a1_exc:
                    _a1_note("[A1-019]", _a1_exc)
                    pass
            # 页面已变中止（2026-11-27 实锤）：新帧若不在可点背包页
            # （BOARD/DETAIL/各商店/UNKNOWN），说明点读期间页面已变
            # （如遭遇选择页 CHOICE 弹开），背包已不可点。立即中止，
            # 不重试、不记失败，交给主循环处理新页面。
            if Page is not None:
                try:
                    if frame.page not in (Page.BOARD, Page.DETAIL, Page.SHOP,
                                          Page.TIMED_SHOP, Page.RAIL_SHOP,
                                          Page.BLACK_MARKET, Page.UNKNOWN):
                        page_changed = True
                        break
                except Exception as _a1_exc:
                    _a1_note("[A1-020]", _a1_exc)
                    pass
            name = _read_detail_name(frame, all_names, name_areas)
            if name:
                detail_open = True
                kind = _classify_equip(name)  # §342
                # 名来自 _read_detail_name 对 all_names 的匹配，已是 JSON
                # 已验名；点读落地只存这类名，防 OCR 误读污染模板库。
                saved = _save_equip_template(name, _raw_crop, frame=frame, point=point)  # §342
                _clear_identify_fail(state, tuple(point))
                _log("equip_identify", True, point=list(point), name=name,
                     kind=kind, via="click", attempt=attempt,
                     template_saved=saved)
                _maybe_pause_for_temp_inspect(name, point)
                return name, kind
        if page_changed:
            # 页面已变（见上）：不是识别失败，不记 log、不存截图。
            return None, "unknown"
        # §三十七 raw 点重试：精修点 (+23) 落在图标下沿时详情打不开
        # （[1688,656] 金徽章实锤），raw 点（去掉 +23）更近图标中心，
        # 再点一次；只在详情打不开时重试（详情已开但名读不到是 OCR/
        # 模板问题，重试点没用）。
        retried_raw = False
        retry_detail_open = False
        retry_point = None
        if not detail_open:
            retried_raw = True
            retry_point = (point[0], point[1] - INV_Y_OFFSET)
            # §179 终端步意图：前置=可点背包页，后置=原效果谓词
            # （详情已打开，或页面已变走下方中止路径）；名读不到
            # 是感知问题不算输入契约失败。_click_to 抛超时照原
            # except 走有界计数；返回帧但详情未开则契约失败先
            # pause，再落回下方计数/日志软路径。
            _before = frame
            _act_frame = [frame]

            def _raw_act():
                if Page is not None and hasattr(game, "_click_to"):
                    _act_frame[0] = game._click_to(
                        _before, lambda f: retry_point,
                        lambda f: f.page == Page.DETAIL,
                        "未打开背包物品详情", seconds=6, attempts=2)
                else:
                    _act_frame[0] = game._tap(_before, retry_point)
                    time.sleep(1.0)
                return _act_frame[0]

            def _raw_sense():
                fresh = _fresh_frame(game, 0)
                sensed = fresh if fresh is not None else _act_frame[0]
                page = getattr(sensed, "page", None)
                return sensed, _status(
                    sensed, point=list(retry_point), attempt="raw",
                    sensed=fresh is not None,
                    detail_open=(Page is not None
                                 and page == Page.DETAIL),
                    page_changed=(Page is not None
                                  and page not in _allowed_pages))

            try:
                _sensed, _after, _rc, _err = _run_coin_intent(
                    "identify_open", "raw_retry",
                    status=_status(frame, point=list(retry_point)),
                    precondition=lambda s: _page_in(s, _allowed_pages),
                    act=_raw_act, sense=_raw_sense,
                    postcondition=lambda b, a: (
                        Page is None or a.get("detail_open")
                        or a.get("page_changed")),
                    game=game,
                    detail={"point": list(retry_point),
                            "attempt": "raw"})
                if _sensed is not None:
                    frame = _sensed
            except Exception as _a1_exc:
                _a1_note("[A1-021]", _a1_exc, explicit=True)
                fresh = _fresh_frame(game, 0)
                if fresh is not None:
                    frame = fresh
            # 重试点期间页面变了：同主循环，不记失败。
            if Page is not None:
                try:
                    if frame.page not in (Page.BOARD, Page.DETAIL, Page.SHOP,
                                          Page.TIMED_SHOP, Page.RAIL_SHOP,
                                          Page.BLACK_MARKET, Page.UNKNOWN):
                        page_changed = True
                except Exception as _a1_exc:
                    _a1_note("[A1-022]", _a1_exc)
                    pass
            if page_changed:
                return None, "unknown"
            if Page is not None:
                try:
                    if frame.page == Page.DETAIL:
                        detail_open = True
                        retry_detail_open = True
                except Exception as _a1_exc:
                    _a1_note("[A1-023]", _a1_exc)
                    pass
            name = _read_detail_name(frame, all_names, name_areas)
            if name:
                detail_open = True
                kind = _classify_equip(name)
                saved = _save_equip_template(name, _raw_crop, frame=frame, point=point)  # §342
                _clear_identify_fail(state, tuple(point))
                _log("equip_identify", True, point=list(point), name=name,
                     kind=kind, via="click_raw_retry", attempt="raw",
                     retry_point=list(retry_point), template_saved=saved)
                _maybe_pause_for_temp_inspect(name, point)
                return name, kind
        if not detail_open:
            # §218 C 证据分级：详情从未打开且双帧新鲜棋盘上
            # 该 raw 点已不在占用集 = 入口过渡帧假点，absent
            # 不计数、不达限暂停；新鲜帧取不到则照常计数。
            _fresh_board = _fresh_board_frame(game)
            _fresh_raws = None
            if _fresh_board is not None:
                try:
                    _fresh_raws = _inv_points(_fresh_board)
                except Exception:
                    _fresh_raws = None
            if _inventory_occupancy_recheck(
                    (point[0], point[1] - INV_Y_OFFSET),
                    _fresh_raws) is False:
                _clear_identify_fail(state, tuple(point))
                _log("equip_identify", True, point=list(point),
                     name=None, kind="absent", via="absent_recheck",
                     detail_open=False)
                return None, "absent"
        _note_identify_fail(state, tuple(point), game=game)
        _log("equip_identify", False, point=list(point), name=None,
             kind="unknown", via="click", reason="no_match",
             detail_open=detail_open,
             retried_raw=retried_raw,
             retry_point=list(retry_point) if retry_point else None,
             retry_detail_open=retry_detail_open,
             shot=_save_fail_shot("identify_miss"))
        return None, "unknown"
    except Exception as exc:
        _log("equip_identify", False, point=list(point), name=None,
             kind="unknown", via="click", error=repr(exc)[:200],
             shot=_save_fail_shot("identify_error"))
        return None, "unknown"
    finally:
        # 详情若已打开则关掉，不让弹层挡住棋盘。
        # 2026-11-25 根因：此前只在 detail_open 时才关；垃圾袋等未知
        # 物品（不在 JSON 46 名内）名匹配不上、页面又判 UNKNOWN 而非
        # DETAIL，detail_open 恒 False，弹层永不关、loop 在 1-9
        # currencywars_unavailable（error_2026-11-25_00-00-42）。
        # 现改为：只要点过背包格就无条件关（点棋盘左侧安全位 (500,550)
        # 是空棋盘，未开弹层时点它也无害，不会误触按钮）。
        # 2026-11-24 用户定：关详情不用 _close_detail（点 (12,12) 等 BOARD，
        # 在 loop 里关不掉，equip_identify_close 连续 4 次 ok=false），
        # 直接点棋盘左侧安全位（空棋盘）把弹层点掉；关后验证，未关重试，
        # 最多 3 次。安全位 (500,550)：前排 y≈405、后排 y≈666 之间，
        # 左侧空棋盘，不在角色/按钮上。
        # 2026-11-24 用户再定：_tap 是瞬移点击不带动鼠标（用户亲眼见
        # 鼠标没动），游戏不认；须先把鼠标移到安全位、等 0.5s 再点。
        # 2026-11-24 REPL 实锤：auto.move_mouse 是瞬移（pyautogui.moveTo
        # 无 duration），不产生连续移动事件，游戏不认；freeuse 实测
        # pyautogui.moveTo(500,550,duration=0.8) 慢移 + 等 0.5s + 点
        # 能关掉弹层（两次确认）。故改用 pyautogui 慢移。
        # 2026-11-24 再修：慢移 + game._tap 在 loop 里仍关不掉
        # （和平手枪 equip_identify_close 又两次 ok=false），
        # _tap 经 auto.find_element/_dispatch_input 可能另有问题；
        # 改为慢移 + pyautogui.click 全程走 pyautogui（freeuse 实测
        # 完全一致的组合），不再经 game._tap。
        # 页面已变时跳过（2026-11-27）：无详情可关，且 (500,550) 在
        # 遭遇页上落在遭遇其一卡左缘，误点会提前选卡。
        # §59：暂停期间收到 stop 时 checkpoint 抛 RunStopRequested，
        # finally 不再点安全位——停止后不发键鼠，详情留屏无妨。
        _stop_requested = False
        try:
            from utils.pause import pause_ctl as _pause_ctl

            _stop_requested = bool(_pause_ctl.stop_requested)
        except Exception as _a1_exc:
            _a1_note("[A1-025]", _a1_exc)
            pass
        closed = False
        for _close_attempt in range(
                0 if (page_changed or _stop_requested) else 3):
            # §179 关详情意图：前置=快照页仍在可点集（已知页已变
            # 时不往 (500,550) 盲点），act=pyautogui 慢移点击
            # （失败照原 auto+_tap 兜底，同属 act 输入），sense=
            # 等 0.8s 取 fresh 帧判弹层是否已关；末试后置=原
            # 谓词（回 BOARD 或名区读不到名），前两试后置=已感知。
            _before = frame
            _act_frame = [frame]

            def _close_act():
                try:
                    import pyautogui
                    pyautogui.moveTo(500, 550, duration=0.8)
                    time.sleep(0.5)
                    pyautogui.click()
                except Exception as _a1_exc:
                    _a1_note("[A1-026]", _a1_exc)
                    try:
                        from module.automation import auto as _auto
                        _auto.move_mouse((500 / 1920, 550 / 1080))
                        time.sleep(0.5)
                        _act_frame[0] = game._tap(_before, (500, 550))
                    except Exception as _a1_exc:
                        _a1_note("[A1-027]", _a1_exc)
                        pass
                return _act_frame[0]

            def _close_sense():
                time.sleep(0.8)
                fresh = _fresh_frame(game, 0)
                sensed = fresh if fresh is not None else _act_frame[0]
                # 弹层已关 = 回到 BOARD 页；名区读不到名也算关
                # （垃圾袋等未知名不入 all_names，名区永远读不到，
                # 不能只认名区）。
                try:
                    if Page is not None and sensed.page == Page.BOARD:
                        _closed = True
                    else:
                        _closed = _read_detail_name(
                            sensed, all_names, name_areas) is None
                except Exception as _a1_exc:
                    _a1_note("[A1-028]", _a1_exc)
                    _closed = True
                return sensed, _status(
                    sensed, point=[500, 550],
                    attempt=_close_attempt, closed=_closed)

            _sensed, _after, _rc, _err = _run_coin_intent(
                "identify_close", f"attempt{_close_attempt}",
                status=_status(frame, point=[500, 550]),
                precondition=lambda s: _page_in(s, _allowed_pages),
                act=_close_act, sense=_close_sense,
                postcondition=lambda b, a: (
                    a.get("closed") if _close_attempt == 2
                    else a.get("frame") is not None),
                game=game,
                detail={"point": [500, 550],
                        "attempt": _close_attempt})
            if _sensed is not None:
                frame = _sensed
            if _after is not None and _after.get("closed"):
                closed = True
                break
            if isinstance(_err, IntentPreconditionError):
                # 已知页已变：不再重试盲点（原 page_changed 跳过
                # 的同款保护，只是现在由前置门在发输入前拦下）。
                break
        if not page_changed and not _stop_requested:
            _log("equip_identify_close", closed, point=list(point))


def audit_slot_equipment(game, frame, slot):
    """§140 详情审计一格：开角色详情→三装备格粗感知→逐占用格
    点开装备详情 OCR 读名→账本重建→关详情。恢复/对账不一致时
    检查用。占用格读不到名记 unknown_items+stale 并 log，
    不猜。返回 (frame, entry|None)。"""
    from custom.core import equip_tracking as _et
    key = _et.slot_key(slot)
    name = slot.unit.name if getattr(slot, "unit", None) else None
    stars = slot.unit.stars if getattr(slot, "unit", None) else None
    try:
        from tasks.weekly.currency_wars_ui import Page as _Page
    except Exception:
        _Page = None
    # §179 开详情意图：前置=帧/格齐备，后置=详情页（DETAIL/
    # PARTNER_DETAIL）；act 抛错照原 equip_audit 失败返回，契约
    # 失败（返回帧非详情页）先 pause 再走同一软返回。
    _act_frame = [frame]

    def _open_act():
        _act_frame[0] = game._open_detail(
            frame, slot, check_portrait=True)
        return _act_frame[0]

    def _open_sense():
        return _act_frame[0], _status(_act_frame[0], slot=key)

    try:
        detail, _after, _rc, _err = _run_coin_intent(
            "audit_open_detail", key,
            status=_status(frame, slot=key, name=name),
            precondition=lambda s: (
                s.get("frame") is not None and s.get("slot")),
            act=_open_act, sense=_open_sense,
            postcondition=lambda b, a: (
                _Page is None or a.get("page") in (
                    _Page.DETAIL, _Page.PARTNER_DETAIL)),
            game=game, detail={"slot": key, "name": name})
        if _err is not None:
            _log("equip_audit", False, tag="[EQ]", slot=key, name=name,
                 error=f"intent:{repr(_err)[:120]}",
                 shot=_save_fail_shot("equip_audit"))
            return frame, None
    except Exception as exc:
        _log("equip_audit", False, tag="[EQ]", slot=key, name=name,
             error=repr(exc)[:160], shot=_save_fail_shot("equip_audit"))
        return frame, None
    slots = _et.parse_detail_slots(detail)
    simples, advanced, _r, _sh = equipment_data()
    all_names = sorted(simples | advanced | _junk_names()
                       | _emblem_names() | _other_names())
    items = []
    for ds in slots:
        if ds["state"] == "empty":
            continue
        if ds["state"] == "unknown":
            items.append(None)
            continue
        item_name = None
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            cx, cy = ds["center"]
            # §179 toggle 开/关意图：前置=该装备格占用（ds 状态），
            # act=pyautogui 慢移点击，sense=fresh 帧；后置=已感知
            # ——读不到名记 unknown/stale 是审计设计，不是输入
            # 契约失败，不在此 pause。
            def _toggle_act(_dur, _pre_wait, _wait):
                def _act():
                    pyautogui.moveTo(cx, cy, duration=_dur)
                    time.sleep(_pre_wait)
                    pyautogui.click()
                    time.sleep(_wait)
                    return detail
                return _act

            def _toggle_sense():
                fresh = _fresh_frame(game, 0)
                sensed = fresh if fresh is not None else detail
                return sensed, _status(
                    sensed, slot=key, index=ds["index"],
                    sensed=fresh is not None)

            _sensed, _after, _rc, _err = _run_coin_intent(
                "audit_toggle_open", f"{key}:{ds['index']}",
                status=_status(detail, slot=key, index=ds["index"],
                               ds_state=ds["state"]),
                precondition=lambda s: s.get("ds_state") not in (
                    "empty", "unknown"),
                act=_toggle_act(0.7, 0.6, 1.0), sense=_toggle_sense,
                postcondition=lambda b, a: a.get("frame") is not None,
                game=game,
                detail={"slot": key, "index": ds["index"]})
            if _sensed is not None:
                detail = _sensed
            item_name = _read_detail_name(
                detail, all_names, [_et.EQUIP_PANEL_NAME_AREA])
            # 关装备面板：再点同格（toggle）；关不掉由下方
            # _close_detail 兜底关角色详情。
            _sensed, _after, _rc, _err = _run_coin_intent(
                "audit_toggle_close", f"{key}:{ds['index']}",
                status=_status(detail, slot=key, index=ds["index"],
                               ds_state=ds["state"]),
                precondition=lambda s: s.get("frame") is not None,
                act=_toggle_act(0.5, 0.5, 0.8), sense=_toggle_sense,
                postcondition=lambda b, a: a.get("frame") is not None,
                game=game,
                detail={"slot": key, "index": ds["index"]})
            if _sensed is not None:
                detail = _sensed
        except Exception as exc:
            _log("equip_audit_slot", False, tag="[EQ]", slot=key,
                 index=ds["index"], error=repr(exc)[:160])
        items.append(item_name)
    ledger = _equip_ledger()
    entry = None
    if ledger is not None:
        entry = _et.record_audit(ledger, key, name, stars, items)
    _log("equip_audit", entry is not None, tag="[EQ]", slot=key,
         name=name, stars=stars, items=items,
         slots=slots, stale=bool(entry and entry["stale"]))
    # §179 关详情意图：后置=已离详情页；act 抛错照原兜底返
    # detail 帧，契约失败先 pause 再返 sense 帧。
    _act_frame = [detail]

    def _close_act():
        _act_frame[0] = game._close_detail(detail)
        return _act_frame[0]

    def _close_sense():
        return _act_frame[0], _status(_act_frame[0], slot=key)

    try:
        frame, _after, _rc, _err = _run_coin_intent(
            "audit_close_detail", key,
            status=_status(detail, slot=key),
            precondition=lambda s: s.get("frame") is not None,
            act=_close_act, sense=_close_sense,
            postcondition=lambda b, a: (
                _Page is None or a.get("page") not in (
                    _Page.DETAIL, _Page.PARTNER_DETAIL)),
            game=game, detail={"slot": key})
        if frame is None:
            frame = detail
    except Exception:
        frame = detail
    return frame, entry



def _env_ok(env, target):
    """§55b 环境正确性（target 感知，三值）。

    env：本局环境标题（ChoiceMachine 显式状态，经 machine_env 取）；
    target：开局命中羁绊（hooks.CURRENT_TARGET，开局 resolve 置）。

    返 True / False / None：
    - env 为 None（不明）→ None（不弃，调用方记 env_unknown 并重读）；
    - target 非空 → `pending_invites().get(env) == target` 即相符（True），
      不等即不符（False）；
    - target 为空 → 退回命中集检查（`env in pending_invites()`）。
    读表异常时返 None 并记 env_unknown（unknown 非 absent，不弃局；
    消费点按不明 pause/重读）。
    恢复后检查点与 cycle_step 进关检查点共用（§54 的二值 `_env_ok(state)`
    已按 §55b 改为三值，旧调用点同步改）。
    """
    try:
        from custom.core.data import pending_invites
        if env is None:
            return None
        invites = pending_invites()
        if target is not None:
            return invites.get(env) == target
        return env in invites
    except Exception as exc:
        _log("env_unknown", False, kind="unknown", env=env,
             error=repr(exc)[:160])
        return None


def _log(*args, **detail):
    # §354 防御：调用方 detail 含 action/ok 同名键（如
    # _log("investment_decide", True, action=...)）不许
    # TypeError 打暂停业务——同名键改名 detail_action/
    # detail_ok 落盘。日志函数永不抛错。
    action = args[0] if args else detail.pop("action", "unknown")
    ok = args[1] if len(args) > 1 else detail.pop("ok", True)
    if "action" in detail:
        detail["detail_action"] = detail.pop("action")
    if "ok" in detail:
        detail["detail_ok"] = detail.pop("ok")
    try:
        # 动作类日志带调用方（2026-11-22 用户要求：装备为啥装的要能从
        # log 直接看出是哪一步装的）：栈 [..., 策略函数, 原语, _log]，
        # 取原语的调用方。
        if action in ("equip", "wrench", "wrench_already_stripped", "synthesize", "projector", "sell"):
            import traceback
            stack = traceback.extract_stack()
            if len(stack) >= 3:
                fr = stack[-3]
                detail["caller"] = f"{fr.filename.rsplit('/', 1)[-1].rsplit(chr(92), 1)[-1]}:{fr.lineno} {fr.name}"
        COIN_LOG.parent.mkdir(parents=True, exist_ok=True)
        with COIN_LOG.open("a", encoding="utf-8") as f:
            # §319 每行带 pid：多代 loop 并存时 log 必须能归属到进程，
            # 否则暂停/继续交错出现时分不清是谁干的。
            f.write(_json_dumps({"ts": time.strftime("%H:%M:%S"), "action": action,
                                 "ok": ok, "pid": os.getpid(), **detail}) + "\n")
        try:
            from custom.core import trace as _trace
            _trace.record("coin", action, {"ok": ok, **detail})
        except Exception:
            pass
    except Exception as exc:
        # §100 log 通道失败累积计数（巡查查 log_loss.json）
        try:
            from custom.core.logging import note_log_loss
            note_log_loss("coin_log", exc)
        except Exception:
            pass


_FAIL_SHOT_DIR = Path("custom/data/equip_fail_shots")


def _sanitize_shot_tag(tag):
    """§102 截图文件名 sanitize：冒号等 Windows 非法字符替换下划线。
    实锤：pause_none_unknown:board_reading 含冒号落成 NTFS 备用
    数据流，主文件 0 字节截图差点找不回来。"""
    import re
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(tag)).strip(" .")
    return clean or "shot"


def _save_fail_shot(tag, ts=None):
    """失败截图落盘（2026-11-27 用户令：equip/identify 失败时留屏）。
    返回相对路径（供 coin_log 记 shot 字段），失败返回 None。截图走
    pyautogui（loop 内实测可靠），不经框架截图。只留最近 100 张，
    避免长期跑把盘塞满。ts 可传（§四十九：与拖前帧同一时间戳成对）。"""
    try:
        import pyautogui
        _FAIL_SHOT_DIR.mkdir(parents=True, exist_ok=True)
        if ts is None:
            ts = time.strftime("%Y%m%d-%H%M%S")
        tag = _sanitize_shot_tag(tag)
        path = _FAIL_SHOT_DIR / f"{tag}_{ts}.png"
        n = 2
        while path.exists():
            path = _FAIL_SHOT_DIR / f"{tag}_{ts}_{n}.png"
            n += 1
        pyautogui.screenshot(str(path))
        try:
            shots = sorted(_FAIL_SHOT_DIR.glob("*.png"),
                           key=lambda p: p.stat().st_mtime)
            for old in shots[:-100]:
                old.unlink(missing_ok=True)
        except Exception:
            pass
        return str(path)
    except Exception:
        return None


def _save_frame_png(frame, tag, ts=None):
    """把内存里的 Frame 存成 PNG（§四十九：拖前帧与失败截图成对）。
    用 frame.image（PIL），不走 pyautogui 重截——拖前帧是过去的画面，
    重截只能得到现在的。返回相对路径，失败返回 None。"""
    try:
        _FAIL_SHOT_DIR.mkdir(parents=True, exist_ok=True)
        if ts is None:
            ts = time.strftime("%Y%m%d-%H%M%S")
        tag = _sanitize_shot_tag(tag)
        path = _FAIL_SHOT_DIR / f"{tag}_{ts}.png"
        n = 2
        while path.exists():
            path = _FAIL_SHOT_DIR / f"{tag}_{ts}_{n}.png"
            n += 1
        frame.image.save(str(path))
        return str(path)
    except Exception:
        return None


def _save_sell_fail_pair(pre_frame):
    """§四十九：sell 终端失败，拖前帧 + 失败截图同一 ts 成对落盘。
    返回 (shot, shot_before)，任一失败返回 None。拖前帧先存、失败截图
    后存（后者的 100 张轮转会把两者一起计入）。"""
    ts = time.strftime("%Y%m%d-%H%M%S")
    before = (_save_frame_png(pre_frame, "sell_move_before", ts)
              if pre_frame is not None else None)
    shot = _save_fail_shot("sell_move_miss", ts)
    return shot, before


def _read_difficulty_level(frame, area):
    """OCR 读遭遇卡难度级别（2026-11-27 用户定：图片匹配不可靠，必须 OCR 文字）。

    area 为卡内标题行区域 (x0,y0,x1,y1)（2026-11-27 17:10 改：难度数字
    在标题「遭遇其X」里，不在难度行——难度行只有「·难度·」标签 + chevron
    图标，无数字文本，旧区域四次读空）；在该区域的 OCR 文本里找难度
    级别：优先认「遭遇其X」（其一=1、其二=2……），其次认「其X」（防 OCR
    把标题拆成两片），其次认「难度」+ 数字（难度1/难度 1/难度：1），
    其次认独立数字（阿拉伯 1-9 或中文一-九）。返回 int，未读到返回 None。
    """
    import re as _re
    try:
        labels = frame.texts(area)
    except Exception as _a1_exc:
        _a1_note("[A1-036]", _a1_exc)
        return None
    _CN = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
           "六": 6, "七": 7, "八": 8, "九": 9}
    _pat_title = _re.compile(r"遭遇其\s*([1-9一二三四五六七八九])")
    _pat_qi = _re.compile(r"其\s*([1-9一二三四五六七八九])")
    _pat_diff = _re.compile(r"难度\s*[：: ]?([1-9一二三四五六七八九])")
    _pat_lv = _re.compile(r"[Ll][Vv]\.?\s*([1-9])")
    for lab in labels:
        text = (lab.text or "").strip()
        if not text:
            continue
        m = (_pat_title.search(text) or _pat_qi.search(text)
             or _pat_diff.search(text) or _pat_lv.search(text))
        if m:
            tok = m.group(1)
            return int(tok) if tok.isdigit() else _CN.get(tok)
        if len(text) == 1 and (text.isdigit() or text in _CN):
            n = int(text) if text.isdigit() else _CN[text]
            if 1 <= n <= 9:
                return n
    return None


def click_point(point, settle=0.8, label=None, *, intent=None,
                status=None, game=None, nested=False):
    """§62 机制原语：慢移 + 等 0.5s + 点击 + settle（Windows 操作规矩）。

    §106 回执：返回 {"ok", "point", "label", "error"}，异常不再
    吞掉——记 click_point ok:false log 并回执 ok=False，调用方
    关键动作据回执停/暂停，不再靠事后画面猜点击发没发出。
    ok=True 只证明点击已发出，不证明游戏接受（正证据仍归调用方
    fresh 验证：closed/selected/扣费等）。

    §179：无 game/frame 上下文的机制原语也过 run_intent。默认
    内部构造最小 status（point/label），前置=点位为二维数值，
    act=pyautogui 慢移点击，sense=sent 状态，后置=sent 且点位
    一致。调用方有真实 status 时可传 intent（自带前置/后置，
    act 须为本次点击）+ status + game；嵌套在父意图内调用须
    显式 nested=True，否则互斥门先 pause 再回执 ok=False。
    choice handler 等既有调用处不改签名，默认路径即意图路径。
    """
    receipt = {"ok": False, "point": tuple(point), "label": label,
               "error": None}
    try:
        if intent is not None:
            run_intent(intent, status if status is not None else {
                "point": receipt["point"], "label": label},
                game=game, nested=nested)
        else:
            _sent = [False]

            def _click_act():
                import pyautogui
                pyautogui.moveTo(point[0], point[1], duration=0.8)
                time.sleep(0.5)
                pyautogui.click()
                _sent[0] = True
                time.sleep(settle)
                return None

            def _click_sense():
                return None, {"point": receipt["point"],
                              "label": label, "sent": _sent[0]}

            _frame, _after, _rc, _err = _run_coin_intent(
                "click_point", label or "click",
                status=status if status is not None else {
                    "point": receipt["point"], "label": label},
                precondition=lambda s: (
                    isinstance(s.get("point"), (tuple, list))
                    and len(s["point"]) == 2
                    and all(isinstance(v, (int, float))
                            for v in s["point"])),
                act=_click_act, sense=_click_sense,
                postcondition=lambda b, a: (
                    a.get("sent") is True
                    and tuple(a.get("point") or ()) == receipt["point"]),
                game=game, nested=nested,
                detail={"point": list(receipt["point"]),
                        "label": label})
            if _err is not None:
                raise _err
        receipt["ok"] = True
    except Exception as exc:
        receipt["error"] = repr(exc)[:200]
        _log("click_point", False, point=list(receipt["point"]),
             label=label, error=receipt["error"])
    return receipt


def choice_decision(has_cards, has_pick, pick_point):
    """§62 选择页纯决策：无卡/无选/选无点位/可点。

    挑选本身在中层（supply_pick / _choice_option），这里只定分支。
    investment 读卡只记 log，调用方传 has_cards=True 保持旧行为。
    """
    if not has_cards:
        return {"action": "no_cards"}
    if not has_pick:
        return {"action": "no_pick"}
    if pick_point is None:
        return {"action": "pick_no_point"}
    return {"action": "pick"}


def encounter_decision(left_n, right_n, *, stage=None, refreshed_stage=None):
    """§61 encounter 纯策略：只吃标量难度，不碰帧/不执行。

    规则（2026-11-27 用户定）：最低难度优先；最低>=2 且本 stage 未刷过
    先刷新一次；同难度选左；左>右是 OCR 读错（左按游戏规则一定更低），
    标记 assert 由调用方记 log+截图，兜底选左；双读不到不硬猜。
    返回 {"action", "lo", "assert_left_gt_right"}，action ∈
    unreadable/refresh/pick_left/pick_right。
    """
    if left_n is None and right_n is None:
        return {"action": "unreadable", "lo": None,
                "assert_left_gt_right": False}
    lo = min(x for x in (left_n, right_n) if x is not None)
    if lo >= 2 and refreshed_stage != stage:
        return {"action": "refresh", "lo": lo,
                "assert_left_gt_right": False}
    if left_n is not None and right_n is not None:
        if left_n > right_n:
            return {"action": "pick_left", "lo": lo,
                    "assert_left_gt_right": True}
        return {"action": "pick_left" if left_n <= right_n else "pick_right",
                "lo": lo, "assert_left_gt_right": False}
    return {"action": "pick_right" if right_n is not None else "pick_left",
            "lo": lo, "assert_left_gt_right": False}


def handle_encounter(game, frame, stage=None, state=None):
    """遭遇节点选择（2026-11-27 用户定）：最低难度优先；最低为难度2
    时刷新一次再选；越低越好。同难度选左卡。

    检测「遭遇节点」+「遭遇其一/其二」；读左右卡难度（OCR 读「难度」
    文字，2026-11-27 用户定：图片匹配数 chevron 不可靠，曾把右卡
    漏读成 0 级而误选右卡，改 OCR 文字）；
    最低>=2 且本 stage 未刷过时点刷新（锚点 ~(700,900)，剩余次数旁
    的 circular arrow），等 1.5s 重读难度；选最低难度卡（左优先），
    点「选择」确认。返回 (frame, True) 表示已处理；(frame, False)
    表示未检测到遭遇页；处理失败 inspect_pause 后 raise
    PausedError（§101 第二块，不落回上游）。state 用于记已刷新
    stage（防同一节点反复刷）。
    """
    try:
        # §320 转场帧重读：choice_machine 已凭标题把本页判为
        # 遭遇，但首帧常在卡片文字渲染前（00:32 2-5 实锤：
        # handler 无 encounter_difficulty log 直接返 False，
        # 上层见标题仍在场判 not_handled 暂停，暂停截图文字
        # 已齐）。检测不到先有界取新鲜帧重读（1.5s×3），
        # 仍读不到才返 False 暂停拿证据，不盲选。
        import re as _re
        _enc_pat = _re.compile(r"遭遇其[一二三四五六七八九1-9]")
        has_title = has_opt = False
        for _attempt in range(4):
            try:
                has_title = frame.has("遭遇节点")
                # 检测放宽（2026-11-27）：卡号不限其一/其二，
                # 任一「遭遇其X」即算遭遇页。
                has_opt = any(
                    _enc_pat.fullmatch(lab.text)
                    for lab in frame.texts())
            except Exception as _a1_exc:
                _a1_note("[A1-038]", _a1_exc)
                has_title = has_opt = False
            if has_title and has_opt:
                break
            _log("encounter_detect_miss", False, stage=stage,
                 attempt=_attempt, has_title=bool(has_title),
                 has_opt=bool(has_opt))
            if _attempt < 3:
                _fresh = _fresh_frame(game, 1.5)
                if _fresh is not None:
                    frame = _fresh
        if not (has_title and has_opt):
            return frame, False
        # 标题行（2026-11-27 17:10 改）：难度数字在卡名「遭遇其X」里，
        # 不在难度行（难度行只有「·难度·」标签 + chevron，无数字文本）。
        left_area = (600, 340, 820, 420)
        right_area = (1130, 340, 1350, 420)
        left_n = _read_difficulty_level(frame, left_area)
        right_n = _read_difficulty_level(frame, right_area)
        _log("encounter_difficulty", True, stage=stage,
             left=left_n, right=right_n, via="ocr")
        # §61：策略与执行分离，决策全在 encounter_decision 纯函数。
        refreshed = getattr(state, "_encounter_refreshed", None) if state is not None else None
        decision = encounter_decision(left_n, right_n, stage=stage,
                                      refreshed_stage=refreshed)
        # 读不到难度（双 None=unknown，非 absent）：none_pause 后
        # raise，不回退上游默认选左（§101 第二块）。
        if decision["action"] == "unreadable":
            _log("encounter", False, stage=stage, error="difficulty_unreadable",
                 shot=_save_fail_shot("encounter_diff_miss"))
            none_pause_raise("encounter_difficulty", game=game,
                             kind="unknown", stage=stage)
        if decision["action"] == "refresh":
            # 刷新一次（剩余次数旁的 circular arrow），再重读难度。
            _rc = click_point((700, 900), settle=1.5,
                              label="encounter_refresh")
            if not _rc["ok"]:
                _log("encounter", False, stage=stage,
                     error="refresh_click_failed", click=_rc,
                     shot=_save_fail_shot("encounter_refresh_click"))
                none_pause_raise("encounter_refresh_click", game=game,
                                 kind="unknown", stage=stage)
            if state is not None:
                try:
                    state._encounter_refreshed = stage
                except Exception as _a1_exc:
                    _a1_note("[A1-039]", _a1_exc)
                    pass
            fresh = _fresh_frame(game, 1)
            if fresh is not None:
                frame = fresh
            left_n = _read_difficulty_level(frame, left_area)
            right_n = _read_difficulty_level(frame, right_area)
            _log("encounter_difficulty", True, stage=stage,
                 left=left_n, right=right_n, after_refresh=True, via="ocr")
            # 刷新后重决策；refreshed 已置 stage，不会二次刷新。刷新后
            # 双读不到时旧行为是兜底选左，unreadable 在此同样落选左。
            decision = encounter_decision(left_n, right_n, stage=stage,
                                          refreshed_stage=stage)
        # 软断言（2026-11-27 用户定）：左>右即 OCR 读错，不炸 loop，
        # 记 log + 存失败截图，兜底选左（策略已标 assert）。
        if decision["assert_left_gt_right"]:
            _log("encounter_assert", False, stage=stage,
                 left=left_n, right=right_n, error="left_gt_right",
                 shot=_save_fail_shot("encounter_left_gt_right"))
            # §99 拆雷：遭遇兜底选左前暂停+截图+log（不吞 stop）。
            from custom.core.pause import inspect_pause
            inspect_pause("encounter_assert_left_gt_right", game=game,
                           stage=stage, left=left_n, right=right_n)
        pick_left = decision["action"] != "pick_right"
        # 卡名按 OCR 实测取（2026-11-27）：右卡可能是其三（其一/其三页），
        # 写死「遭遇其二」取不到；按 x 排，左取最小、右取最大，回退点保留。
        label = None
        try:
            import re as _re2
            _enc_pat2 = _re2.compile(r"遭遇其[一二三四五六七八九1-9]")
            _opts = sorted(
                (lab for lab in frame.texts()
                 if _enc_pat2.fullmatch(lab.text)),
                key=lambda lab: lab.point[0])
            if _opts:
                label = (_opts[0] if pick_left else _opts[-1]).text
        except Exception as _a1_exc:
            _a1_note("[A1-040]", _a1_exc)
            label = None
        if label is None:
            label = "遭遇其一" if pick_left else "遭遇其二"
        point = None
        try:
            found = frame.find(label)
            if found is not None:
                point = (found.point[0], found.point[1]) if hasattr(found, "point") else tuple(found)[:2]
        except Exception as _a1_exc:
            _a1_note("[A1-041]", _a1_exc)
            point = None
        if point is None:
            point = (707, 390) if pick_left else (1237, 390)
        _rc_pick = click_point(point, settle=0.8, label="encounter_pick")
        fresh = _fresh_frame(game, 1)
        if fresh is not None:
            frame = fresh
        # 点「选择」确认（OCR 定位，回退上游锚点 (1083,900)）。
        confirm = None
        try:
            found = frame.find("选择")
            if found is not None:
                confirm = (found.point[0], found.point[1]) if hasattr(found, "point") else tuple(found)[:2]
        except Exception as _a1_exc:
            _a1_note("[A1-042]", _a1_exc)
            confirm = None
        if confirm is None:
            confirm = (1083, 900)
        _rc_confirm = click_point(confirm, settle=1.0,
                                  label="encounter_confirm")
        fresh = _fresh_frame(game, 1)
        if fresh is not None:
            frame = fresh
        closed = True
        try:
            closed = not frame.has("遭遇节点")
        except Exception as _a1_exc:
            _a1_note("[A1-043]", _a1_exc)
            pass
        _log("encounter", closed and _rc_pick["ok"]
             and _rc_confirm["ok"], stage=stage, pick=label,
             click_pick=_rc_pick, click_confirm=_rc_confirm,
             left=left_n, right=right_n,
             shot=None if closed else _save_fail_shot("encounter_miss"))
        return frame, closed
    except PausedError:
        raise
    except Exception as exc:
        _log("encounter", False, stage=stage, error=repr(exc)[:200],
             shot=_save_fail_shot("encounter_error"))
        hook_pause_raise("encounter_handler_error", exc, game=game,
                         stage=stage)


def handle_recruit(game, frame, board=None, state=None):
    """补给 5 选 1 招募处理（2026-11-29 用户定）：读 5 人、按补给优先级
    挑、点卡+确认；挑不到回上游（不擅自跳过）。

    背景：招募页在识别层叫"节点选择"（Page.CHOICE，title"补给阶段"），
    上游 _choose→_choice_option→supply_pick 的链路存在，但 2-3 实锤
    没走出选择（_prepare 在旧帧上做棋盘动作、没及时让位给 _choose），
    5 人全程 0/1 未选、游戏直接到 2-4。改由 custom 在此显式处理。
    流程：取 fresh 帧确认仍是补给阶段 → 读 supply_cards() 取 5 卡 →
    调当前策略 supply_pick（§66 按模式分发）按补给优先级选 → 有选则点卡 (x,566)
    验 supply_selection() 到 (1,1) 再点确认（SUPPLY_CONFIRM 区找
    "确认"，回退 (1692,984)）→ 验页面离开 CHOICE。返回 (frame, True)
    表示已处理且离开招募页；(frame, False) 表示未检测到招募页或
    无选（no_pick 仍回上游打分，§82 最糟选已在 cat 内收口）；
    处理失败/卡名费用 None inspect_pause 后 raise（§101 第二块，
    不落回上游瞎选）。board/state 供 supply_pick 算持有/星级。
    """
    try:
        from tasks.weekly.currency_wars_ui import Page
    except Exception as exc:
        hook_pause_raise("recruit_ui_import_error", exc, game=game)
    try:
        stage = None
        try:
            stage = getattr(board, "stage", None) or frame.stage
        except Exception as _a1_exc:
            _a1_note("[A1-047]", _a1_exc)
            stage = None
        # 取 fresh 帧确认仍是补给阶段（传入帧可能是在棋盘上取的旧帧）。
        fresh = _fresh_frame(game, 0)
        if fresh is not None:
            frame = fresh
        try:
            is_recruit = (frame.page == Page.CHOICE
                          and frame.choice == "补给阶段")
        except Exception as _a1_exc:
            _a1_note("[A1-048]", _a1_exc)
            is_recruit = False
        if not is_recruit:
            try:
                is_recruit = (frame.has("补给阶段")
                              and frame.supply_selection() is not None)
            except Exception as _a1_exc:
                _a1_note("[A1-049]", _a1_exc)
                is_recruit = False
        if not is_recruit:
            return frame, False
        # 读 5 卡（名字+装备+前后排）。卡名 None=unknown（非
        # absent）：2/4/8 退避重读，仍缺名 none_pause+raise，
        # 不硬猜不落回上游（§101 第二块）。
        cards, names, layout = (), [], None
        for _wait in (0, 2, 4, 8):
            if _wait:
                fresh = _fresh_frame(game, _wait)
                if fresh is not None:
                    frame = fresh
            try:
                layout = frame.supply_layout
            except Exception as _a1_exc:
                _a1_note("[A1-050]", _a1_exc)
                layout = None
            try:
                cards = frame.supply_cards(layout)
            except Exception as _a1_exc:
                _a1_note("[A1-051]", _a1_exc)
                cards = ()
            names = []
            try:
                names = [c[0].text for c in cards
                         if c and c[0] is not None]
            except Exception as _a1_exc:
                _a1_note("[A1-052]", _a1_exc)
                names = []
            if cards and len(names) == len(cards) and all(names):
                break
        if not cards:
            _log("recruit_skip", False, stage=stage, reason="no_cards",
                 kind="unknown",
                 shot=_save_fail_shot("recruit_no_cards"))
            none_pause_raise("supply_cards", game=game, kind="unknown",
                             stage=stage)
        if len(names) != len(cards) or not all(names):
            _log("recruit_skip", False, stage=stage,
                 reason="card_name_none", kind="unknown", names=names,
                 shot=_save_fail_shot("recruit_name_none"))
            none_pause_raise("supply_card_name", game=game,
                             kind="unknown", stage=stage, names=names)
        # 按补给优先级选（当前策略 supply_pick 按模式分发）。
        pick = None
        if cards:
            try:
                # supply_pick 按模式分发（§520：elation 基座
                # 直分发，余者 bond_farm）。分发失败 pause+raise，
                # 不静默落回（§101 第二块）。
                from custom.core.mode import strategy_name as _sn
                _strategy_name = _sn() or "bond_farm"
                import importlib as _il
                _qc = _il.import_module(
                    "custom.strategies." + _strategy_name)
                # §82 补给刷新线（2026-12-14 用户定）：五卡无想要的
                # （阿哈未拥有/缺的成员或<3星副本）就点刷新，
                # 直到刷出想要的或次数用完；已有成员副本即停刷。
                # 刷新按钮右下圆箭头 ~(1308,982)，旁「剩余次数：N」
                # （recruit_miss_20261214-114833 截图定位，原生无感知）。
                # 剩余读不到时上限 3 次防死循环；刷后五卡不变即停。
                for _refresh_try in range(3):
                    if not hasattr(_qc, "supply_has_wanted") or \
                            _qc.supply_has_wanted(cards, board, state):
                        break
                    remaining = None
                    try:
                        import re as _re82
                        for _lab in frame.texts((1240, 940, 1560, 1030)):
                            _m = _re82.search(r"剩余次数[:：]?(\d+)",
                                              _lab.text)
                            if _m:
                                remaining = int(_m.group(1))
                                break
                    except Exception as _a1_exc:
                        _a1_note("[A1-053]", _a1_exc)
                        remaining = None
                    if remaining is not None and remaining <= 0:
                        break
                    _log("recruit_refresh", True, stage=stage,
                         cards=names, remaining=remaining,
                         attempt=_refresh_try + 1)
                    _rc = click_point((1308, 982), settle=1.2,
                                      label="recruit_refresh")
                    fresh = _fresh_frame(game, 1)
                    if fresh is not None:
                        frame = fresh
                    try:
                        layout = frame.supply_layout
                    except Exception as _a1_exc:
                        _a1_note("[A1-054]", _a1_exc)
                        layout = None
                    try:
                        new_cards = frame.supply_cards(layout)
                    except Exception as _a1_exc:
                        _a1_note("[A1-055]", _a1_exc)
                        new_cards = ()
                    new_names = [c[0].text for c in new_cards
                                 if c and c[0] is not None]
                    if not new_cards or new_names == names:
                        _log("recruit_refresh", False, stage=stage,
                             cards=names, remaining=remaining,
                             click=_rc,
                             reason="click_failed" if not _rc["ok"]
                             else "no_change")
                        break
                    cards, names = new_cards, new_names
                pick = _qc.supply_pick(frame, board, state, layout)
            except PausedError:
                raise
            except Exception as exc:
                hook_pause_raise("recruit_supply_pick_error", exc,
                                 game=game, stage=stage)
        try:
            pick_name = pick.text
            pick_point = (pick.point[0], pick.point[1])
        except Exception as _a1_exc:
            _a1_note("[A1-058]", _a1_exc)
            pick_name = None
            pick_point = None
        # §62：分支决策纯函数化。
        action = choice_decision(bool(cards), pick is not None,
                                 pick_point)["action"]
        if action == "no_cards":
            _log("recruit_skip", False, stage=stage, reason="no_cards",
                 kind="unknown",
                 shot=_save_fail_shot("recruit_no_cards"))
            none_pause_raise("supply_cards", game=game, kind="unknown",
                             stage=stage)
        if action == "no_pick":
            # 无选：回上游逻辑（不擅自跳过，见优先级"其他回上游"）。
            _log("recruit_skip", True, stage=stage, reason="no_pick",
                 cards=names)
            return frame, False
        if action == "pick_no_point":
            _log("recruit_pick", False, stage=stage, error="pick_no_point",
                 shot=_save_fail_shot("recruit_no_point"))
            none_pause_raise("supply_pick_point", game=game,
                             kind="unknown", stage=stage,
                             name=pick_name)
        # 点卡（慢移+等 0.5s 再点，Windows 操作规矩），验已选到 (1,1)。
        selected = False
        for _attempt in range(2):
            _rc_pick = click_point(pick_point, settle=0.8,
                                   label="recruit_pick")
            fresh = _fresh_frame(game, 1)
            if fresh is not None:
                frame = fresh
            try:
                count = frame.supply_selection()
            except Exception as _a1_exc:
                _a1_note("[A1-059]", _a1_exc)
                count = None
            if count is not None and count[0] >= count[1] >= 1:
                selected = True
                break
        if not selected:
            _log("recruit_pick", False, stage=stage, name=pick_name,
                 error="not_selected",
                 shot=_save_fail_shot("recruit_not_selected"))
            none_pause_raise("supply_selection", game=game,
                             kind="unknown", stage=stage,
                             name=pick_name)
        # 点确认（SUPPLY_CONFIRM 区找"确认"，回退 (1692,984)）。
        confirm = None
        try:
            from tasks.weekly.currency_wars_ui import SUPPLY_CONFIRM as _SC
            found = frame.find("确认", area=_SC)
            if found is not None:
                confirm = (found.point[0], found.point[1])
        except Exception as _a1_exc:
            _a1_note("[A1-060]", _a1_exc)
            confirm = None
        if confirm is None:
            confirm = (1692, 984)
        _rc_confirm = click_point(confirm, settle=1.0,
                                  label="recruit_confirm")
        # §118：确认后过渡帧仍可能读 CHOICE/补给阶段（2026-12-15
        # 00:38 实锤：选真珠成功已进 2-4 备战+合并光晕，单帧判
        # closed=False → choice_pause 暂停，3星换位/买阿哈全堵）。
        # 2/4 秒退避取新鲜帧重验，耗尽仍在补给页才判未关。
        closed = False
        _closed_detail = []
        for _wait in (1, 2, 4):
            fresh = _fresh_frame(game, _wait)
            if fresh is not None:
                frame = fresh
            try:
                _page = str(frame.page)
                _choice = frame.choice
                closed = not (frame.page == Page.CHOICE
                              and _choice == "补给阶段")
            except Exception as _exc:
                _a1_note("[A1-061]", _exc)
                _page, _choice = None, repr(_exc)[:80]
                closed = False
            _closed_detail.append(
                {"wait": _wait, "page": _page, "choice": _choice,
                 "closed": closed})
            if closed:
                break
        _log("recruit_pick", closed and _rc_confirm["ok"],
             stage=stage, name=pick_name, click_confirm=_rc_confirm,
             cards=names, closed_detail=_closed_detail,
             shot=None if closed else _save_fail_shot("recruit_miss"))
        if closed:
            # §496 招募确认转场预期单点武装：确认关闭即跨
            # 下一节点自开商店，武装 auto_after_recruit
            # exact 下一节点覆盖旧 battle_result。不管调用
            # 方是 ChoiceMachine 还是 strategy cycle_step
            # 守卫（后者此前绕过武装，00:56:47 1-5→1-6
            # 商店 unknown 暂停实锤）。
            from custom.core.shop_status import \
                arm_shop_after_recruit
            arm_shop_after_recruit(
                game, base_stage=stage,
                out_stage=getattr(frame, "stage", None))
        return frame, closed
    except PausedError:
        raise
    except Exception as exc:
        _log("recruit_pick", False, stage=stage,
             error=repr(exc)[:200],
             shot=_save_fail_shot("recruit_error"))
        hook_pause_raise("recruit_handler_error", exc, game=game,
                         stage=stage)


def _investment_mode():
    """当前 mode 名（target_priority 分档键）；读不到按 bond_farm。"""
    try:
        from custom.core.mode import phantom_mode, strategy_name
        if phantom_mode():
            return "phantom_farm"  # §416 投资分档键仍认 phantom
        return strategy_name() or "bond_farm"
    except Exception as _a1_exc:
        _a1_note("[A1-064]", _a1_exc)
        return "bond_farm"


def _investment_pause(reason, stage, cards_detail, **detail):
    from custom.core.pause import inspect_pause

    inspect_pause("investment_" + reason, stage=stage,
                   cards=cards_detail, **detail)


def _investment_refresh_absent(frame, pts):
    """§499 无刷新呈现判定：三列刷新计数全 None 且三处
    刷新区像素确证无 UI（11:18:40 2-6 后投资页首例，
    画面卡下无刷新按钮/「刷新次数」字样，区内近纯
    背景 bright_frac<=0.0004）才认 counts=[0,0,0]。
    任一区有亮像素（刷新文字/图标）或读不到裁片返
    False，维持 refresh_count_unknown 暂停不猜——
    单列 OCR 漏读不触发本判定。"""
    if len(pts) < 3:
        return False
    try:
        import numpy as _np
        for _pt in pts[:3]:
            _x, _y = int(_pt[0]), int(_pt[1])
            _crop = _np.asarray(
                frame.crop((_x + 18, _y - 31, _x + 176, _y + 31)))
            if _crop.size == 0:
                return False
            _bright = float(
                (_crop.max(axis=2) > 180).mean())
            if _bright >= 0.002:
                return False
    except Exception:
        return False
    return True


def _investment_title(frame):
    """§245 投资页身份：原生 choice 或标题 OCR 强证据。

    投资策略页盖住备战时原生 page/choice 可能仍判备战
    （02:41 3-2），标题确知即认投资页；环境信息面板
    page=备战不认（title_classify 口径）。返标题串或
    None。"""
    try:
        from tasks.weekly.currency_wars_ui import \
            INVESTMENT_CHOICES as _IC
        title = frame.choice
        if title == "投资环境" or title in _IC:
            return title
    except Exception:
        pass
    try:
        from custom.core.title_classify import \
            investment_overlay_kind
        page = getattr(frame, "page", None)
        page = getattr(page, "value", page)
        kind = investment_overlay_kind(frame, page)
        if kind == "investment_strategy":
            return "请选择投资策略"
        if kind == "investment_env":
            return "投资环境"
    except Exception:
        pass
    return None


def handle_investment(game, frame, board=None, state=None):
    """投资环境/投资策略三选一处理（§101 投资卡数据库接管）。

    流程：fresh 帧确认投资页 → 三选项读数 identify 入库
    （investment_seen log；未知标题建候选；live 帧有图裁模板）
    → db decide（blacklist/restriction 硬否决 >
    target_priority[mode] > generic_priority）→ 点卡 →
    确认按钮实找（frame.find「确认」于 INVESTMENT_CONFIRM 区，
    找不到 inspect_pause，绝不盲点上游 investment_confirm
    的 (960,984) 回退点）→ 验页面离开 CHOICE（closed 读数
    异常 fail-closed：暂停重读，不当已关）。

    pause 语义（§100 无限制）：三卡全未知/黑名单疑似无合格卡/
    全否决/确认找不到/closed 异常时 inspect_pause，恢复后
    重读帧再判——用户手动选完则页面已关直接收尾，候选入库后
    未知变已知可继续选；不恢复处理就一直停，不盲点、不落回
    上游瞎选。

    §354 上游打分已删：decide 覆盖邀请序（opening_hit_order）/
    关键词档（含星徽档）/评级档/prefer 条件优先/环境首张
    已知兜底；ranked 空（negative/未评级候选）直接 pause
    带 cards_detail 等评级，不转上游。env 邀请 pick 后
    opening.note_pick 记星徽+定目标（原上游副作用）。
    开局页仍由 ChoiceMachine OPENING 门委托上游，不进这里。
    返回 (frame, handled)；非投资页 (frame, False)。
    """
    stage = None
    try:
        from tasks.weekly.currency_wars_ui import Page
    except Exception as _a1_exc:
        _a1_note("[A1-065]", _a1_exc)
        return frame, False
    try:
        from custom.core import investment_db as _idb

        try:
            stage = getattr(board, "stage", None) or frame.stage
        except Exception as _a1_exc:
            _a1_note("[A1-066]", _a1_exc)
            stage = None
        fresh = _fresh_frame(game, 0)
        if fresh is not None:
            frame = fresh
        mode = _investment_mode()
        _not_closed_attempts = 0
        while True:
            title = _investment_title(frame)
            is_invest = title is not None
            if not is_invest:
                return frame, False
            kind = "env" if title == "投资环境" else "strategy"
            try:
                paired = bool(getattr(frame, "paired_investment", False))
            except Exception as _a1_exc:
                _a1_note("[A1-068]", _a1_exc)
                paired = False
            # 三选项读数：标题 + 效果文本 + 卡位点。
            titles, texts, points = [], [], []
            for _i in range(3):
                _t = frame.investment_card_title(_i)
                titles.append(_t.text if _t is not None else None)
                texts.append("".join(
                    _lab.text
                    for _lab in frame.investment_card_texts(_i)))
                try:
                    points.append(tuple(frame.investment_card_point(_i)))
                except Exception as _a1_exc:
                    _a1_note("[A1-069]", _a1_exc)
                    points.append(
                        (_idb.centers(paired)[_i],
                         420 if paired else 393 if kind == "env" else 490))
            try:
                identified = _idb.identify(
                    titles, texts, kind=kind, mode=mode)
                seen = _idb.record_seen(
                    identified, kind=kind, frame=frame, paired=paired)
            except Exception as exc:
                # 库读/写失败不拿空库盲选：暂停，恢复后重读重试。
                _log("investment_seen", False, stage=stage,
                     error=repr(exc)[:200], cards=titles)
                _investment_pause("db_unavailable", stage, titles,
                                  error=repr(exc)[:200])
                fresh = _fresh_frame(game, 0)
                if fresh is not None:
                    frame = fresh
                continue
            cards_detail = [{
                "index": c["index"], "title": c["title"],
                "known": c["known"], "confirmed": c["confirmed"],
                "blacklist": c["blacklist"],
                "restriction": c["restriction"],
                "suspect_blacklist": c["suspect_blacklist"],
                "generic_priority": c["generic_priority"],
                "target_priority": c["target_priority"],
                "user_rating": c.get("user_rating"),
                "prefer_if": c.get("prefer_if"),
            } for c in identified]
            _log("investment_seen", True, stage=stage, kind=kind,
                 mode=mode, paired=paired, cards=cards_detail,
                 added_candidates=seen["added_candidates"],
                 templates_saved=seen["templates_saved"])
            # §376 一次性全刷新令：精确集命中优先于 decide
            # （用户明说全刷新，即使卡已评级进 ranked 也不选）；
            # 逐列验刷新次数=1 才点、点后新鲜帧验该列标题换，
            # 任一不成立 pause 不盲点；刷完消费令回环重判新集。
            _order = _idb.one_off_refresh_titles()
            if kind == "strategy" and _idb.refresh_order_matches(
                    titles, _order):
                _refreshed = []
                for _col in range(3):
                    _pts = frame.investment_refresh_points
                    _pt = tuple(_pts[_col])
                    _cnt = frame.investment_refresh_count(_pt)
                    if _cnt != 1:
                        _log("investment_one_off_refresh", False,
                             stage=stage, col=_col, count=_cnt,
                             titles=titles)
                        _investment_pause(
                            "refresh_unavailable", stage, cards_detail,
                            col=_col, count=_cnt)
                        break
                    _rc_r = click_point(
                        _pt, settle=0.8,
                        label="investment_refresh_%d" % _col)
                    if not _rc_r["ok"]:
                        _log("investment_one_off_refresh", False,
                             stage=stage, col=_col,
                             error="refresh_click_failed",
                             click=_rc_r)
                        _investment_pause(
                            "refresh_click_failed", stage,
                            cards_detail, col=_col, click=_rc_r)
                        break
                    _fresh_r = _fresh_frame(game, 1)
                    if _fresh_r is not None:
                        frame = _fresh_r
                    _new_t = frame.investment_card_title(_col)
                    _new_title = _new_t.text if _new_t else None
                    if _idb.normalize_title(_new_title) == \
                            _idb.normalize_title(titles[_col]):
                        _log("investment_one_off_refresh", False,
                             stage=stage, col=_col,
                             error="title_unchanged",
                             old=titles[_col], new=_new_title)
                        _investment_pause(
                            "refresh_title_unchanged", stage,
                            cards_detail, col=_col,
                            old=titles[_col], new=_new_title)
                        break
                    _refreshed.append(_new_title)
                    _log("investment_one_off_refresh_card", True,
                         stage=stage, col=_col,
                         old=titles[_col], new=_new_title)
                else:
                    _consumed = _idb.consume_one_off_refresh()
                    _log("investment_one_off_refresh", True,
                         stage=stage, old=titles,
                         new=_refreshed, consumed=_consumed)
                    fresh = _fresh_frame(game, 0)
                    if fresh is not None:
                        frame = fresh
                    continue
                fresh = _fresh_frame(game, 0)
                if fresh is not None:
                    frame = fresh
                continue
            # §354 条件优先事实：备战帧采集缓存（hooks），同
            # stage 才用；缺失/过期条件不成立按本档，不暂停。
            _cond_cache = getattr(game, "_investment_conditions",
                                  None) or {}
            _conditions = (_cond_cache.get("conditions") or {}
                           if _cond_cache.get("stage") == stage
                           else {})
            _invite_order = ()
            if kind == "env":
                try:
                    from custom.core.data import opening_hit_order
                    _invite_order = opening_hit_order()
                except Exception as _a1_exc:
                    _a1_note("[A1-071]", _a1_exc)
            # §445 投资策略单卡刷新迭代（用户定）：判定当前
            # 最高，除了最高的都刷新，直到除了最高都 0，
            # 最多浪费一次；全没好的最后一个也刷新。
            # 一次只刷最差的非最高列，刷完回环新鲜帧重判
            # （新卡可能变最高，旧最高随之进刷新集）；次数
            # 读不到暂停不猜。一次性指定选卡令命中时不刷
            # （刷掉精确集令即失效，用户指定优先）。
            _pick_order = _idb.one_off_pick_order()
            if kind == "strategy" and not (
                    _pick_order and _idb.refresh_order_matches(
                        titles, _pick_order["titles"])):
                _pts445 = list(
                    getattr(frame, "investment_refresh_points", ())
                    or ())
                _counts445 = [
                    frame.investment_refresh_count(tuple(_pt))
                    if _i < len(_pts445) else None
                    for _i, _pt in enumerate(_pts445[:3])]
                while len(_counts445) < 3:
                    _counts445.append(None)
                # §499 无刷新呈现：全 None 且刷新区像素确证
                # 无 UI 才按 [0,0,0] 交 decide；有 UI 漏读
                # 维持 refresh_count_unknown 暂停。
                if all(_c is None for _c in _counts445) and \
                        _investment_refresh_absent(frame, _pts445):
                    _log("investment_refresh_absent", True,
                         stage=stage, titles=titles)
                    _counts445 = [0, 0, 0]
                _plan445 = _idb.refresh_plan(
                    identified, _counts445, mode=mode,
                    paired=paired, conditions=_conditions)
                _log("investment_refresh_plan",
                     _plan445["action"] != "pause", stage=stage,
                     titles=titles, counts=_counts445,
                     order=_plan445["order"],
                     keep_index=_plan445["keep_index"],
                     refresh_index=_plan445["refresh_index"],
                     plan_action=_plan445["action"],
                     top_good=_plan445.get("top_good"),
                     reason=_plan445["reason"])
                if _plan445["action"] == "pause":
                    _investment_pause(
                        _plan445["reason"], stage, cards_detail,
                        counts=_counts445, titles=titles)
                    fresh = _fresh_frame(game, 0)
                    if fresh is not None:
                        frame = fresh
                    continue
                if _plan445["action"] == "refresh":
                    _col445 = _plan445["refresh_index"]
                    _rc445 = click_point(
                        tuple(_pts445[_col445]), settle=0.8,
                        label="investment_refresh_%d" % _col445)
                    if not _rc445["ok"]:
                        _log("investment_refresh_card", False,
                             stage=stage, col=_col445,
                             error="refresh_click_failed",
                             click=_rc445)
                        _investment_pause(
                            "refresh_click_failed", stage,
                            cards_detail, col=_col445,
                            click=_rc445)
                        fresh = _fresh_frame(game, 0)
                        if fresh is not None:
                            frame = fresh
                        continue
                    _fresh445 = _fresh_frame(game, 1)
                    if _fresh445 is not None:
                        frame = _fresh445
                    _new445 = frame.investment_card_title(_col445)
                    _new_title445 = _new445.text if _new445 else None
                    _new_count445 = frame.investment_refresh_count(
                        tuple(_pts445[_col445]))
                    if _new_count445 != 0 or \
                            _idb.normalize_title(_new_title445) == \
                            _idb.normalize_title(titles[_col445]):
                        _log("investment_refresh_card", False,
                             stage=stage, col=_col445,
                             error="refresh_unverified",
                             old=titles[_col445],
                             new=_new_title445,
                             count_before=_counts445[_col445],
                             count_after=_new_count445)
                        _investment_pause(
                            "refresh_unverified", stage,
                            cards_detail, col=_col445,
                            old=titles[_col445],
                            new=_new_title445,
                            count_after=_new_count445)
                    else:
                        _log("investment_refresh_card", True,
                             stage=stage, col=_col445,
                             old=titles[_col445],
                             new=_new_title445,
                             keep_index=_plan445["keep_index"],
                             keep_title=titles[
                                 _plan445["keep_index"]],
                             order=_plan445["order"],
                             counts=_counts445)
                    fresh = _fresh_frame(game, 0)
                    if fresh is not None:
                        frame = fresh
                    continue
            decision = _idb.decide(identified, mode=mode,
                                   paired=paired,
                                   conditions=_conditions,
                                   env_invite_order=_invite_order)
            # §387 一次性指定选卡令：精确集命中覆盖 decide
            # （同档关键词档压指定卡时用户本次指定优先）；
            # pick 被否决/读不到 pause，不盲选别卡；令在
            # 选定关页后消费（见 investment_pick log 前）。
            if kind == "strategy" and _pick_order and \
                    _idb.refresh_order_matches(
                        titles, _pick_order["titles"]):
                _pick_idx = next(
                    (c["index"] for c in identified
                     if _idb.normalize_title(c["title"])
                     == _idb.normalize_title(_pick_order["pick"])),
                    None)
                _pick_card = (identified[_pick_idx]
                              if _pick_idx is not None else None)
                if _pick_card is None or _pick_card["vetoed"] \
                        or not _pick_card["known"]:
                    _log("investment_one_off_pick", False,
                         stage=stage, titles=titles,
                         pick=_pick_order["pick"],
                         error="pick_unavailable")
                    _investment_pause(
                        "one_off_pick_unavailable", stage,
                        cards_detail, pick=_pick_order["pick"])
                    fresh = _fresh_frame(game, 0)
                    if fresh is not None:
                        frame = fresh
                    continue
                decision = {**decision, "action": "pick",
                            "index": _pick_idx,
                            "title": titles[_pick_idx],
                            "reason": "one_off_pick"}
                _log("investment_one_off_pick", True, stage=stage,
                     titles=titles, pick=titles[_pick_idx],
                     index=_pick_idx)
            _log("investment_decide", True, stage=stage,
                 decision_action=decision["action"],
                 reason=decision["reason"],
                 index=decision["index"], title=decision["title"],
                 ranked=decision["ranked"],
                 conditions=_conditions,
                 prefer_met=decision.get("prefer_met"))
            if decision["action"] != "pick":
                # §354 上游打分已删：ranked 空直接 pause 等评级
                # （decide 已覆盖邀请序/关键词/评级/条件优先/
                # 环境兜底，剩余情形本就该暂停）。
                decision = {**decision, "action": "pause"}
                _investment_pause(decision["reason"], stage,
                                  cards_detail, kind=kind, mode=mode)
                fresh = _fresh_frame(game, 0)
                if fresh is not None:
                    frame = fresh
                continue
            pick_index = decision["index"]
            pick_via = decision["reason"]
            pick_name = titles[pick_index]
            pick_point = points[pick_index]
            # 点卡（慢移+等 0.5s 再点，Windows 操作规矩），等 0.8s。
            _rc_pick = click_point(pick_point, settle=0.8,
                                   label="investment_pick")
            if not _rc_pick["ok"]:
                _log("investment_pick", False, stage=stage,
                     name=pick_name, error="pick_click_failed",
                     click=_rc_pick,
                     shot=_save_fail_shot("investment_pick_click"))
                _investment_pause("pick_click_failed", stage,
                                  cards_detail, name=pick_name,
                                  click=_rc_pick)
            fresh = _fresh_frame(game, 0)
            if fresh is not None:
                frame = fresh
            # 确认按钮实找：找不到 pause 不盲点 (960,984)；
            # 恢复后重读，按钮出现再点，页面已关（手动选完）收尾。
            while True:
                try:
                    from tasks.weekly.currency_wars_ui import (
                        INVESTMENT_CONFIRM as _CONFIRM_AREA)
                    still_invest = \
                        _investment_title(frame) is not None
                except Exception as _a1_exc:
                    _a1_note("[A1-074]", _a1_exc)
                    still_invest = True
                if not still_invest:
                    break
                confirm = None
                try:
                    found = frame.find("确认", area=_CONFIRM_AREA)
                    if found is not None:
                        confirm = (found.point[0], found.point[1])
                except Exception as _a1_exc:
                    _a1_note("[A1-075]", _a1_exc)
                    confirm = None
                if confirm is not None:
                    _rc_confirm = click_point(
                        confirm, settle=1.0, label="investment_confirm")
                    if not _rc_confirm["ok"]:
                        _log("investment_pick", False, stage=stage,
                             name=pick_name,
                             error="confirm_click_failed",
                             click=_rc_confirm,
                             shot=_save_fail_shot(
                                 "investment_confirm_click"))
                        _investment_pause(
                            "confirm_click_failed", stage,
                            cards_detail, name=pick_name,
                            click=_rc_confirm)
                    break
                _log("investment_pick", False, stage=stage,
                     name=pick_name, error="confirm_not_found",
                     cards=titles,
                     shot=_save_fail_shot("investment_confirm_miss"))
                _investment_pause("confirm_not_found", stage,
                                  cards_detail, name=pick_name)
                fresh = _fresh_frame(game, 0)
                if fresh is not None:
                    frame = fresh
            # 验关：closed 异常 fail-closed（暂停重读，不当已关）。
            while True:
                fresh = _fresh_frame(game, 1)
                if fresh is not None:
                    frame = fresh
                try:
                    closed = _investment_title(frame) is None
                    break
                except Exception as exc:
                    _log("investment_pick", False, stage=stage,
                         name=pick_name, error="closed_unknown",
                         detail=repr(exc)[:200], cards=titles,
                         shot=_save_fail_shot("investment_closed_unknown"))
                    _investment_pause("closed_unknown", stage,
                                      cards_detail, name=pick_name,
                                      error=repr(exc)[:200])
            if closed and pick_name and pick_name != "投资卡牌":
                # §55：选定并确认后记机器显式状态（环境 env/策略
                # strategy；L2 _choose_investment 是另一条记路）。
                try:
                    from custom.core import choice_machine as _cm55
                    if title == "投资环境":
                        _cm55.note_env(game, pick_name)
                        # §354 原上游 set_target 副作用改走
                        # opening.note_pick（邀请记星徽+定目标，
                        # 只认 pending 命中集）。
                        from custom import opening as _op354
                        _op354.note_pick(pick_name, stage)
                    else:
                        _cm55.note_strategy(game, pick_name)
                except Exception as _a1_exc:
                    _a1_note("[A1-077]", _a1_exc)
                    pass
            _pick_consumed = bool(
                closed and pick_via == "one_off_pick"
                and _idb.consume_one_off_pick())
            _log("investment_pick", closed, stage=stage,
                 name=pick_name, via=pick_via, cards=titles,
                 one_off_pick_consumed=_pick_consumed,
                 shot=None if closed
                 else _save_fail_shot("investment_miss"))
            if closed:
                return frame, True
            # §446 投资页状态恢复：点卡+确认后页未关（2026-12-21
            # 17:54 点淘金客+确认、F11 打断，18:25 恢复验关仍在
            # 投资页）不返 False 让 choice 机 choice_pause——页还
            # 在就重读三卡重判再点（恢复落在投资页直接继续）；
            # 连 3 次未关才暂停拿证据，恢复后继续重试，不盲点
            # 页外、不落原生。
            _not_closed_attempts += 1
            _log("investment_not_closed_retry", False, stage=stage,
                 name=pick_name, cards=titles,
                 attempt=_not_closed_attempts)
            if _not_closed_attempts >= 3:
                _investment_pause("not_closed", stage, cards_detail,
                                  name=pick_name,
                                  attempt=_not_closed_attempts)
                _not_closed_attempts = 0
            fresh = _fresh_frame(game, 1)
            if fresh is not None:
                frame = fresh
            continue
    except PausedError:
        raise
    except Exception as exc:
        _log("investment_pick", False, stage=stage,
             error=repr(exc)[:200],
             shot=_save_fail_shot("investment_error"))
        hook_pause_raise("investment_handler_error", exc, game=game,
                         stage=stage)


def _is_dream_weave_dialog(frame):
    """§60：梦境交织共舞弹层唯一判定口径。

    全屏「梦境交织」+「确认选择」不够：左侧羁绊列表常驻「梦境交织」，
    任意弹窗的确认按钮即可拼成假阳性（2026-12-09 银狼骇入二选一实锤）。
    认 Page.DANCE，或标题 + 共舞副标题 + 确认按钮三者齐全。
    """
    try:
        page = getattr(frame, "page", None)
        if getattr(page, "value", page) == "梦境交织共舞":
            return True
    except Exception as _a1_exc:
        _a1_note("[A1-080]", _a1_exc)
        pass
    try:
        return bool(
            frame.has("梦境交织")
            and frame.has("选择2个角色进行共舞", "选择2名角色进行共舞",
                          contains=True)
            and frame.has("确认选择"))
    except Exception as _a1_exc:
        _a1_note("[A1-081]", _a1_exc)
        return False


def _match_in_area(frame, template_path, area, threshold):
    """在 area 内模板匹配（仿 perception.find_furnace）；模板缺失返回 None。"""
    if not template_path.exists():
        return None
    try:
        import cv2

        template = cv2.imread(str(template_path))
        if template is None:
            return None
        template = template[:, :, ::-1]  # imread 为 BGR，frame 为 RGB
        crop = frame.crop(area)
        if crop.shape[0] < template.shape[0] or crop.shape[1] < template.shape[1]:
            return None
        result = cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED)
        _, score, _, loc = cv2.minMaxLoc(result)
        if score < threshold:
            return None
        h, w = template.shape[:2]
        return (area[0] + loc[0] + w // 2, area[1] + loc[1] + h // 2)
    except Exception as _a1_exc:
        _a1_note("[A1-084]", _a1_exc)
        return None


def find_projector(frame):
    """在右上工具区找员工投影仪图标；模板缺失/未命中返回 None。"""
    return _match_in_area(frame, PROJECTOR_TEMPLATE, TOOL_AREA, 0.82)


def _inv_points(frame):
    """背包图标原始点（上游口径，拖拽/识别前须经 _refine_point 修正）。"""
    return list(frame.inventory_items()) + list(frame.spare_inventory_items())


def _inv_point_groups(frame):
    """§218 背包点分拆：(主列点, spare 点)，均归一 tuple。

    上游 spare 列原本只供逐件比对，边框判据会把过渡帧/场景纹理
    报成占用；调用方须在新鲜帧复核后才把 spare 点当真占用。
    """
    return ([tuple(p) for p in frame.inventory_items()],
            [tuple(p) for p in frame.spare_inventory_items()])


def _inventory_occupancy_recheck(raw_point, fresh_raw_points):
    """§218 纯判据：入口点在新鲜帧点集内=True（仍占用）；
    不在=False（absent）；新鲜点集读不到=None（unknown，不猜）。"""
    if fresh_raw_points is None:
        return None
    return tuple(raw_point) in {tuple(p) for p in fresh_raw_points}


def _load_saved_templates():
    """懒加载落地模板：{name: 40x40 RGB np.ndarray}。index.json 记
    文件名→原名；无 index 的文件用文件名反推（仅兜底）。加载失败
    返回 {}，不影响主流程。"""
    global _SAVED_TEMPLATES
    if _SAVED_TEMPLATES is not None:
        return _SAVED_TEMPLATES
    templates = {}
    try:
        import cv2

        index = {}
        if EQUIP_TEMPLATE_INDEX.exists():
            try:
                index = json.loads(EQUIP_TEMPLATE_INDEX.read_text(encoding="utf-8"))
            except Exception as _a1_exc:
                _a1_note("[A1-085]", _a1_exc)
                index = {}
        if EQUIP_TEMPLATE_DIR.exists():
            for path in sorted(EQUIP_TEMPLATE_DIR.glob("*.png")):
                try:
                    # cv2.imread 在 Windows 上读不了中文路径（§四十八：乱码
                    # 文件名连 imread 自己都打不开），走字节解码（同
                    # perception.find_furnace 的模式）。
                    import numpy as np

                    tpl = cv2.imdecode(
                        np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
                    if tpl is None:
                        continue
                    tpl = tpl[:, :, ::-1]  # imread 为 BGR，frame 为 RGB
                    _entry = index.get(path.name) or path.stem
                    if isinstance(_entry, dict):
                        # §342 带 tag 模板：整格 64x64（含角标），
                        # 只进阿哈模板池，不进普通匹配池。
                        # §478 先判 dict 再缩放：旧序先压 40 再放大
                        # 回 64，角标细节两次重采样丢失，整图路径
                        # log 尾部 0 命中。原生 64 直用。
                        _tpl64 = tpl if tpl.shape[:2] == (64, 64) \
                            else cv2.resize(
                                tpl, (64, 64),
                                interpolation=cv2.INTER_LINEAR)
                        _AHA_TEMPLATES[_entry["name"]] = (
                            _entry.get("tag"), _tpl64)
                        continue
                    if tpl.shape[:2] != (40, 40):
                        tpl = cv2.resize(tpl, (40, 40), interpolation=cv2.INTER_AREA)
                    name = _entry
                    templates[name] = tpl
                except Exception as _a1_exc:
                    _a1_note("[A1-086]", _a1_exc)
                    continue
    except Exception as _a1_exc:
        _a1_note("[A1-087]", _a1_exc)
        templates = {}
    _SAVED_TEMPLATES = templates
    return _SAVED_TEMPLATES


def _match_saved_template_scored(mark, wide=None):
    """落地模板双尺度匹配，返回 (name|None, best, second)。

    §345：模板池两种来源两种尺度——点读落地模板是 48 裁图缩
    40（同尺寸比），图鉴种子模板图标尺度对应约 60 裁图（欢愉
    星徽实测：48 同尺寸 0.754 不过 0.85 门、60→50 滑动
    0.953 领先第二名 0.339；旧单尺度下每次缓存失效都走
    退避 1/2/4s+点读详情约 30s，近 20000 行 log 点读 92 次
    全场最高）。两尺度逐模板取最高分，阈值不降：最高分
    >=0.85 且领先第二名 >=0.10 才认名，否则 None 点读。
    wide 为同中心 60x60 裁图，缺省只跑 48 尺度。"""
    try:
        import cv2

        templates = _load_saved_templates()
        if not templates:
            return None, 0.0, 0.0
        if min(mark.shape[:2]) < 12 or mark.std(axis=(0, 1)).max() < 24:
            return None, 0.0, 0.0
        samples = [cv2.resize(mark, (40, 40),
                               interpolation=cv2.INTER_AREA)]
        if wide is not None and min(wide.shape[:2]) >= 48:
            samples.append(cv2.resize(wide, (50, 50),
                                       interpolation=cv2.INTER_AREA))
        scores = []
        for name, tpl in templates.items():
            if tpl.shape[:2] != (40, 40):
                continue
            score = max(
                float(cv2.matchTemplate(s, tpl,
                                        cv2.TM_CCOEFF_NORMED).max())
                for s in samples)
            scores.append((score, name))
        if not scores:
            return None, 0.0, 0.0
        scores.sort(reverse=True)
        best = scores[0]
        second = scores[1] if len(scores) > 1 else (0.0, None)
        if best[0] >= 0.85 and best[0] - second[0] >= 0.10:
            return best[1], best[0], second[0]
        # §364 同基名对（基名/·特权同图标、只底色异）间隔
        # 天然小：斩首行动实拍 best 1.000、特权第二 0.938，
        # 间隔 0.062 恒过不了 0.10，未知点读后仍 unknown。
        # best>=0.95 且第二名恰为其基名/特权变体时，底色
        # 已定胜负，认 best；非同对/低分照旧 unknown。
        if best[0] >= 0.95 and second[1] is not None and (
                second[1] == best[1] + "·特权"
                or best[1] == second[1] + "·特权"):
            return best[1], best[0], second[0]
        return None, best[0], second[0]
    except Exception as _a1_exc:
        _a1_note("[A1-088]", _a1_exc)
        return None, 0.0, 0.0


def _template_top_candidates(mark, wide=None, top=2):
    """§364 模板最高分候选（不认名）：[(name, score)] 降序。

    未知件暂停 log 用——只报候选与分数供定性，认名门仍是
    _match_saved_template_scored 的 0.85/0.10，不降阈值。"""
    try:
        import cv2

        templates = _load_saved_templates()
        if not templates or min(mark.shape[:2]) < 12:
            return []
        samples = [cv2.resize(mark, (40, 40),
                               interpolation=cv2.INTER_AREA)]
        if wide is not None and min(wide.shape[:2]) >= 48:
            samples.append(cv2.resize(wide, (50, 50),
                                       interpolation=cv2.INTER_AREA))
        scores = []
        for name, tpl in templates.items():
            if tpl.shape[:2] != (40, 40):
                continue
            scores.append((max(
                float(cv2.matchTemplate(s, tpl,
                                        cv2.TM_CCOEFF_NORMED).max())
                for s in samples), name))
        scores.sort(reverse=True)
        return [(name, round(score, 3))
                for score, name in scores[:top]]
    except Exception as _a1_exc:
        _a1_note("[A1-088b]", _a1_exc)
        return []


def _unknown_slot_details(frame):
    """§364 背包未知件槽位明细：[{point, candidates}]。

    point 为拖拽点（与 inventory_kinds 同口径）；candidates
    为模板最高分候选（只定性不认名）。读失败返 []。"""
    details = []
    try:
        for point, name, _kind in inventory_kinds(frame):
            if name:
                continue
            x, y = point[0], point[1] - INV_Y_OFFSET
            details.append({
                "point": [point[0], point[1]],
                "candidates": _template_top_candidates(
                    frame.crop((x - 24, y - 24, x + 24, y + 24)),
                    frame.crop((x - 30, y - 30, x + 30, y + 30))),
            })
    except Exception as _a1_exc:
        _a1_note("[A1-088c]", _a1_exc)
    return details


def _match_saved_template(mark, wide=None):
    return _match_saved_template_scored(mark, wide)[0]


def _save_equip_template(name, crop48, frame=None, point=None):
    """点读落地：把 48x48 背包裁图缩成 40x40 存为模板。
    只存 JSON 已验名（调用方保证）；文件已存在且与新样本
    相关 >=0.85 不覆写（首版为准，防坏裁图污染）；已有模板
    对已验名新样本 <0.85 说明首版已失效（§425 反重力皮靴
    badge_ambiguous 点读认名、模板永不命中），生长覆写。
    同步写 index.json（文件名→原名）并增补内存
    缓存（loop 无热重载，新模板须对本进程立即可见）。返回 True/False。"""
    try:
        import cv2

        if crop48 is None or min(crop48.shape[:2]) < 12:
            return False
        if crop48.std(axis=(0, 1)).max() < 24:
            return False  # 空白/低方差裁图不存
        fname = "".join(c if c not in '<>:"/\\|?*' else "_" for c in name) + ".png"
        EQUIP_TEMPLATE_DIR.mkdir(parents=True, exist_ok=True)
        path = EQUIP_TEMPLATE_DIR / fname
        _is_aha = name.endswith("·阿哈版")  # §342
        if _is_aha and frame is not None and point is not None:
            _rx, _ry = point[0], point[1] - INV_Y_OFFSET
            _cell = frame.crop((_rx - 38, _ry - 38, _rx + 38, _ry + 38))
            sample = cv2.resize(_cell, (64, 64),
                                interpolation=cv2.INTER_AREA)
        else:
            sample = cv2.resize(crop48, (40, 40),
                                interpolation=cv2.INTER_AREA)
        if path.exists() and not _is_aha:
            _old = _load_saved_templates().get(name)
            if _old is not None and _old.shape[:2] == (40, 40):
                _score = float(cv2.matchTemplate(
                    sample, _old, cv2.TM_CCOEFF_NORMED).max())
                if _score >= 0.85:
                    return False
                _log("equip_template_grow", True, name=name,
                     old_score=round(_score, 3))
            else:
                return False
        elif path.exists():
            return False
        # sample 为 RGB；imwrite 要 BGR。cv2.imwrite 在 Windows 上写不了
        # 中文路径（§四十八：文件名会写坏成乱码），改 imencode + 字节写
        #（Path.write_bytes 走 Unicode API，中文路径没问题）。
        ok, buf = cv2.imencode('.png', sample[:, :, ::-1])
        if not ok:
            return False
        path.write_bytes(buf.tobytes())
        index = {}
        if EQUIP_TEMPLATE_INDEX.exists():
            try:
                index = json.loads(EQUIP_TEMPLATE_INDEX.read_text(encoding="utf-8"))
            except Exception as _a1_exc:
                _a1_note("[A1-089]", _a1_exc)
                index = {}
        index[fname] = ({"name": name,
                         "tag": _classify_equip(name)}
                        if _is_aha else name)  # §342
        EQUIP_TEMPLATE_INDEX.write_text(
            json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
        global _SAVED_TEMPLATES
        if _SAVED_TEMPLATES is None:
            _SAVED_TEMPLATES = {}
        if _is_aha:
            _AHA_TEMPLATES[name] = (
                _classify_equip(name), sample)
        else:
            _SAVED_TEMPLATES[name] = sample
        # §478 生长同轮写登记，登记不再靠人工对齐漂移。
        try:
            from custom.core.recognition_registry import update_entry
            if not update_entry(
                    name, "equip",
                    f"assets/equip_templates/{fname}",
                    "live_point_read", "点读详情OCR验名生长",
                    tag=(_classify_equip(name)
                         if _is_aha else None)):
                _log("recognition_registry_update_failed", False,
                     kind="equip", name=name)
        except Exception as _a1_exc:
            _a1_note("[A1-478a]", _a1_exc)
        return True
    except Exception as _a1_exc:
        _a1_note("[A1-090]", _a1_exc)
        return False


def _load_bench_portraits():
    """懒加载备战席肖像库：{name: 46x48 RGB np.ndarray}。index.json 记
    角色名→ASCII 文件名；无 index / 文件缺失时返回已加载的部分，不影响
    主流程。非 46x48 的条目跳过（几何必须与离线验证一致）。"""
    global _BENCH_PORTRAITS
    if _BENCH_PORTRAITS is not None:
        return _BENCH_PORTRAITS
    portraits = {}
    try:
        import cv2
        import numpy as np

        index = {}
        if BENCH_PORTRAIT_INDEX.exists():
            try:
                index = json.loads(BENCH_PORTRAIT_INDEX.read_text(encoding="utf-8"))
            except Exception as _a1_exc:
                _a1_note("[A1-091]", _a1_exc)
                index = {}
        try:
            from custom.core.data import known_unit_names as _kun518
            _known518 = _kun518()
        except Exception:
            _known518 = set()
        for name, fname in index.items():
            if _known518 and name not in _known518:
                continue  # §518 残名条目（光）惰性化，不参与匹配
            try:
                path = BENCH_PORTRAIT_DIR / fname
                if not path.exists():
                    continue
                tpl = cv2.imdecode(
                    np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
                if tpl is None:
                    continue
                tpl = tpl[:, :, ::-1]  # BGR→RGB，与 frame.crop 口径一致
                if tpl.shape[:2] != (46, 48):
                    continue
                portraits[name] = tpl
            except Exception as _a1_exc:
                _a1_note("[A1-092]", _a1_exc)
                continue
    except Exception as _a1_exc:
        _a1_note("[A1-093]", _a1_exc)
        portraits = {}
    _BENCH_PORTRAITS = portraits
    return _BENCH_PORTRAITS


def _save_bench_portrait(name, template, *, stars=None, score=None,
                         source=None):
    """§57 grow：把 46x48 备战席肖像存入库（key=角色名，星级不进 key）。
    只存可信源（调用方保证：详情页姓名核对一致，或多尺度命中）；
    同 key 已有则跳过（首版为准，防坏裁图污染）；文件名按名字哈希取
    ASCII（index 记名→文件）。同步写 index.json 并增补内存缓存
    （loop 无热重载，新模板须对本进程立即可见）。返回 True/False。"""
    global _BENCH_PORTRAITS
    try:
        import hashlib

        import cv2

        if not name or template is None:
            return False
        try:
            from custom.core.data import known_unit_names as _kun518
            if name not in _kun518():
                _log("bench_portrait_reject_unknown_name", False,
                     name=name, source=source)
                return False  # §518 残名不入库
        except Exception:
            pass
        if template.shape[:2] != (46, 48):
            return False
        if template.std() < 12:
            return False  # 空白/低方差裁图不存（沿用肖像门）
        portraits = _load_bench_portraits()
        if name in portraits:
            return False
        fname = hashlib.sha256(name.encode("utf-8")).hexdigest()[:12] + ".png"
        BENCH_PORTRAIT_DIR.mkdir(parents=True, exist_ok=True)
        path = BENCH_PORTRAIT_DIR / fname
        if not path.exists():
            # 模板为 RGB；imwrite 要 BGR。§48 同款：imencode + 字节写
            #（Path.write_bytes 走 Unicode API，中文路径没问题）。
            ok, buf = cv2.imencode('.png', template[:, :, ::-1])
            if not ok:
                return False
            path.write_bytes(buf.tobytes())
        index = {}
        if BENCH_PORTRAIT_INDEX.exists():
            try:
                index = json.loads(BENCH_PORTRAIT_INDEX.read_text(encoding="utf-8"))
            except Exception as _a1_exc:
                _a1_note("[A1-094]", _a1_exc)
                index = {}
        index[name] = fname
        BENCH_PORTRAIT_INDEX.write_text(
            json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
        if _BENCH_PORTRAITS is None:
            _BENCH_PORTRAITS = {}
        _BENCH_PORTRAITS[name] = template
        try:
            from custom.core.recognition_registry import update_entry
            if not update_entry(
                    name, "portrait_bench",
                    f"data/bench_portraits/{fname}",
                    "live_grow", f"备战席肖像生长 source={source}"):
                _log("recognition_registry_update_failed", False,
                     kind="portrait_bench", name=name)
        except Exception as _a1_exc:
            _a1_note("[A1-478b]", _a1_exc)
        _log("bench_portrait_saved", True, name=name, stars=stars,
             score=(round(score, 2) if score is not None else None),
             source=source)
        # §85 大头像库增长统一 log（详情页姓名确认入库）。
        _log("portrait_db_grow", True, kind="bench", name=name,
             samples=1, source=source)
        return True
    except Exception as _a1_exc:
        _a1_note("[A1-095]", _a1_exc)
        return False


def _bench_portrait_crop(frame, point):
    """备战席格肖像裁图：slot_mark 口径 (x-30, y-31, x+30, y+30) 的
    [1:47, 6:54] 子裁（46x48，与离线验证 bench_native_test.py 一致）。
    裁图异常/尺寸不对返回 None。"""
    try:
        x, y = point
        mark = frame.crop((x - 30, y - 31, x + 30, y + 30))
        if mark is None or mark.shape[0] < 47 or mark.shape[1] < 54:
            return None
        return mark[1:47, 6:54]
    except Exception as _a1_exc:
        _a1_note("[A1-096]", _a1_exc)
        return None


def _match_bench_portrait(frame, point, name):
    """库查一格：用库里 name 的备战席肖像在该格搜索区
    (x-55, y-67, x+55, y+48) 内单尺度 1.0 匹配，返回最高分；
    库里无此名/裁图异常/无 cv2 返回 None。阈值由调用方判。"""
    try:
        import cv2

        if not name:
            return None
        portraits = _load_bench_portraits()
        template = portraits.get(name)
        if template is None:
            return None
        x, y = point
        area = frame.crop((x - 55, y - 67, x + 55, y + 48))
        if (area.shape[0] < template.shape[0]
                or area.shape[1] < template.shape[1]):
            return None
        return float(cv2.matchTemplate(area, template,
                                       cv2.TM_CCOEFF_NORMED).max())
    except Exception as _a1_exc:
        _a1_note("[A1-097]", _a1_exc)
        return None


# §101 卖人复核门槛：非常高（详情页姓名是第二道复核，肖像门
# 只认无歧义命中；不够不拒卖，点开详情复核，详情名不符/None
# 才拒卖暂停）。
SELL_VERIFY_THRESHOLD = 0.85
SELL_VERIFY_LEAD = 0.15


def verify_expected_portrait(frame, point, expected, *, scorer=None,
                             names=None,
                             threshold=SELL_VERIFY_THRESHOLD,
                             lead=SELL_VERIFY_LEAD):
    """卖人前肖像复核（§101）：bench 格用 _match_bench_portrait
    对库内全名逐一打分（仿 portrait_db.match_detailed 的
    top/second 领先检查），期望名须为最高分、≥threshold 且
    领先第二名 ≥lead 才 ok。

    返回 dict：{ok, expected, score, second_name, second_score,
    lead, reason}。期望名不在库/分数读不到/异常一律 ok=False
    （reason=no_template/score_none/error），由调用方记
    sell_verify_low 并走详情页姓名复核，不在此拒卖。
    scorer/names 可注入（离线测试）。"""
    result = {"ok": False, "expected": expected, "score": None,
              "second_name": None, "second_score": None,
              "lead": None, "reason": "error"}
    try:
        if not expected:
            result["reason"] = "no_expected_name"
            return result
        if names is None:
            names = list(_load_bench_portraits().keys())
        if expected not in names:
            result["reason"] = "no_template"
            return result
        score_fn = scorer or _match_bench_portrait
        scored = []
        for name in names:
            score = score_fn(frame, point, name)
            if score is not None:
                scored.append((float(score), name))
        if not scored or all(n != expected for _s, n in scored):
            result["reason"] = "score_none"
            return result
        scored.sort(reverse=True)
        top_score, top_name = scored[0]
        second_score, second_name = (
            scored[1] if len(scored) > 1 else (-1.0, None))
        expected_score = next(s for s, n in scored if n == expected)
        result.update({
            "score": round(expected_score, 3),
            # §371 最高分身份一并带出：卖出目标过期判定靠它
            # （second_name 在 not_top 时是第二名、不是占格者）。
            "top_name": top_name,
            "top_score": round(top_score, 3),
            "second_name": second_name,
            "second_score": round(second_score, 3),
            "lead": round(expected_score - second_score, 3),
        })
        if top_name != expected:
            result["reason"] = "not_top"
        elif expected_score < threshold:
            result["reason"] = "below_threshold"
        elif expected_score - second_score < lead:
            result["reason"] = "lead_too_small"
        else:
            result["ok"] = True
            result["reason"] = "ok"
        return result
    except Exception as _a1_exc:
        _a1_note("[A1-098]", _a1_exc)
        return result


def _sell_verify_log(frame, point, expected, phase):
    """跑一遍 verify_expected_portrait，不够记 sell_verify_low。
    返回复核 dict（ok 与否都不在此拒卖，详情名是最终门）。"""
    verdict = verify_expected_portrait(frame, point, expected)
    if not verdict["ok"]:
        _log("sell_verify_low", False, phase=phase, name=expected,
             score=verdict["score"],
             top_name=verdict.get("top_name"),
             top_score=verdict.get("top_score"),
             second_name=verdict["second_name"],
             second_score=verdict["second_score"],
             lead=verdict["lead"], reason=verdict["reason"])
    return verdict


def _sell_pending_deferred(game, board, slot):
    """§371 sell_card 入口统一 §194 门：目标是待验证部署
    落点（或场上同名）本轮不卖，记 sell_deferred_pending_
    verify 返 True。21:46:15 实锤：一条无门卖人路径先于
    DEPLOY 验证把待验证落点卖掉，验证 settle 对空格重读
    星级全 None 暂停。门收进 sell_card 单点，
    所有卖人路径同口径；验证清 pending 后下一轮照常卖。"""
    if slot is None:
        return False
    from custom.core.deployment import pending_move
    pending = pending_move(game)
    if not pending or pending.get("stage") != getattr(
            board, "stage", None):
        return False
    dst = pending.get("dst")
    target = (slot.zone, slot.index)
    name = slot.unit.name if getattr(slot, "unit", None) else None
    hit = target == dst or (
        slot.zone in ("front", "back") and name is not None
        and name == pending.get("name"))
    if not hit:
        return False
    _log("sell_deferred_pending_verify", True,
         stage=getattr(board, "stage", None), path="sell_card",
         target=list(target), name=name,
         pending_src=list(pending["src"]) if pending.get("src")
         else None,
         pending_dst=list(dst) if dst else None,
         pending_name=pending.get("name"),
         pending_stars=pending.get("stars"))
    return True


def _sell_target_stale(verdict, expected):
    """§371 bench 卖出目标身份过期判定（纯函数）：新鲜帧
    肖像最高分是别人、≥0.85 且领先期望名 ≥0.15，确证
    占格者已不是要卖的人（board 快照过期），返 True 由
    调用方记 sell_target_stale 后重算意图；读数含糊
    （最高分不够/领先不够/期望即最高）返 False，照旧走
    详情页姓名最终门，不在此拒卖。"""
    if not verdict or not expected:
        return False
    top_name = verdict.get("top_name")
    top_score = verdict.get("top_score")
    score = verdict.get("score")
    if not top_name or top_name == expected:
        return False
    if top_score is None or score is None:
        return False
    return (top_score >= SELL_VERIFY_THRESHOLD
            and top_score - score >= SELL_VERIFY_LEAD)



def _aha_badge_score(frame, raw_point):
    """§342 先匹配右下角标：整格右下区 vs 角标种子 NCC。

    返回分数或 None（模板缺失/裁图不可用）。None 不当无角标：
    调用方按 unknown 处理，fail-closed。"""
    global _AHA_BADGE
    try:
        import cv2
        import numpy as np
        from custom.core.equipment_tag import badge_ncc
        if _AHA_BADGE is None:
            if not AHA_BADGE_PATH.exists():
                _AHA_BADGE = False
            else:
                tpl = cv2.imdecode(
                    np.fromfile(AHA_BADGE_PATH, dtype=np.uint8),
                    cv2.IMREAD_GRAYSCALE)
                _AHA_BADGE = tpl if tpl is not None else False
        if _AHA_BADGE is False:
            return None
        x, y = raw_point
        cell = frame.crop((x - 38, y - 38, x + 38, y + 38))
        gray = cv2.cvtColor(cell, cv2.COLOR_RGB2GRAY)
        return badge_ncc(gray, _AHA_BADGE)
    except Exception as _a1_exc:
        _a1_note("[A1-342]", _a1_exc)
        return None


def aha_banner_slots(frame):
    """§343 读阿哈横幅三装备槽三态（filled/locked/empty/
    unknown）。容量=未锁槽，第三槽锁定时拖第三件必被游戏
    拒绝（toast 不符合穿戴条件），意图层据此 defer 不拖。
    模板缺失/裁图失败返 None，调用方 fail-closed 暂停。"""
    global _AHA_LOCK
    try:
        import cv2
        import numpy as np
        from custom.core.equipment_tag import (
            classify_aha_banner_slot)
        if _AHA_LOCK is None:
            if not AHA_LOCK_PATH.exists():
                _AHA_LOCK = False
            else:
                tpl = cv2.imdecode(
                    np.fromfile(AHA_LOCK_PATH, dtype=np.uint8),
                    cv2.IMREAD_GRAYSCALE)
                _AHA_LOCK = tpl if tpl is not None else False
        if _AHA_LOCK is False:
            return None
        out = []
        for cx, cy in AHA_BANNER_SLOT_CENTERS:
            cell = frame.crop((cx - 17, cy - 17, cx + 17, cy + 17))
            gray = cv2.cvtColor(cell, cv2.COLOR_RGB2GRAY)
            lock = float(cv2.matchTemplate(
                gray, _AHA_LOCK, cv2.TM_CCOEFF_NORMED).max())
            center = cell[7:28, 7:28].astype(float)
            out.append(classify_aha_banner_slot(
                lock, float(center.mean()), float(center.std())))
        return out
    except Exception as _a1_exc:
        _a1_note("[A1-343]", _a1_exc)
        return None


def _match_aha_template(frame, raw_point):
    """§342 tag 内整图判定：整格 64x64（含角标）只比阿哈模板池。

    最高分 >=0.85 且领先第二名 >=0.10 返回 (name, tag, score)，
    否则 None（本体名兜底在 _refine_point，仍带 aha tag）。"""
    try:
        import cv2
        _load_saved_templates()
        if not _AHA_TEMPLATES:
            return None
        x, y = raw_point
        cell = frame.crop((x - 38, y - 38, x + 38, y + 38))
        sample = cv2.resize(cell, (64, 64),
                            interpolation=cv2.INTER_AREA)
        scores = []
        for name, (tag, tpl) in _AHA_TEMPLATES.items():
            score = float(cv2.matchTemplate(
                sample, tpl, cv2.TM_CCOEFF_NORMED).max())
            scores.append((score, name, tag))
        scores.sort(reverse=True)
        best = scores[0]
        second = scores[1][0] if len(scores) > 1 else 0.0
        if best[0] >= 0.85 and best[0] - second >= 0.10:
            return best[1], best[2], best[0]
        return None
    except Exception as _a1_exc:
        _a1_note("[A1-342]", _a1_exc)
        return None


def _refine_point(frame, point):
    """背包点修正：拖拽点一律 +23（图标真实中心，freeuse 实测 271 系），
    装备名先试原始点裁图、再试 +23 裁图。

    上游图鉴模板按 248 系裁图构建，对 +23 裁图反而读不到名（2026-11-22
    实跑：+23 裁图全 unknown、原始裁图全读对），而拖拽落点在 248 系会
    落在图标上沿外拖空。名字与拖拽点必须分开取。返回 (拖拽点, name|None)。
    落地模板（2026-11-27）先于图鉴 atlas 查原始点裁图，命中即返回。"""
    from tasks.weekly.currency_wars_ui import equipment_name
    from custom.core.equipment_tag import (
        BADGE_AMBIGUOUS, BADGE_HIT)

    x, y = point
    drag = (x, y + INV_Y_OFFSET)
    # §342 第一步：先匹配右下角标分 tag。角标证据在本体名之前，
    # 普通模板池永远看不到阿哈件（旧 bug：本体图标命中普通
    # 电磁弹射器 → advanced → 拖给普通角色被游戏拒绝）。
    badge = _aha_badge_score(frame, point)
    if badge is not None and badge >= BADGE_HIT:
        # 第二步：tag 内带角标整图模板判定具体装备。
        hit = _match_aha_template(frame, point)
        if hit is not None:
            name, tag, whole = hit
            _log("equipment_tagged", True, point=list(drag),
                 name=name, tag=tag, badge=round(badge, 3),
                 whole=round(whole, 3), via="aha_whole_template")
            return drag, name, tag
        # 整图未命中：本体名只定 base，tag 仍是阿哈；本体也定
        # 不了 = unknown_aha 点读认名，绝不退回普通件。
        raw_crop = frame.crop((x - 24, y - 24, x + 24, y + 24))
        wide_crop = frame.crop((x - 30, y - 30, x + 30, y + 30))
        base = (_match_saved_template(raw_crop, wide_crop)
                or equipment_name(raw_crop))
        kind = _classify_equip(
            (base + "·阿哈版") if base else None)
        name = (base + "·阿哈版") if kind in (
            "aha_simple", "aha_advanced") else None
        _log("equipment_tagged", name is not None, point=list(drag),
             name=name, tag=kind, badge=round(badge, 3),
             via="aha_badge_base")
        return drag, name, kind
    if badge is None or badge >= BADGE_AMBIGUOUS:
        # §432 角标中分带先查已生长模板：模板由点读已验名
        # 样本生长、裁图含角标区，强命中（>=0.85 领先
        # >=0.10，门不降）即同件同角标证据。反重力皮靴
        # 星核猎手角标对阿哈面具 0.566 中分，模板已生长
        # 两次却被本门挡在匹配前，点读反复 template_saved
        # =false（已相似不覆写）。无强命中照旧 unknown。
        if badge is not None:
            _raw = frame.crop((x - 24, y - 24, x + 24, y + 24))
            _wide = frame.crop((x - 30, y - 30, x + 30, y + 30))
            _name, _best, _second = _match_saved_template_scored(
                _raw, _wide)
            if _name:
                _log("equipment_tagged", True, point=list(drag),
                     name=_name, tag=None, badge=round(badge, 3),
                     score=round(_best, 3),
                     second=round(_second, 3),
                     via="badge_ambiguous_template")
                return drag, _name, None
        # 角标证据不足/模板缺失：unknown，不猜普通（fail-closed）。
        _log("equipment_tagged", False, point=list(drag), name=None,
             tag="unknown",
             badge=(round(badge, 3) if badge is not None else None),
             via="badge_ambiguous")
        return drag, None, "unknown"
    raw_crop = frame.crop((x - 24, y - 24, x + 24, y + 24))
    wide_crop = frame.crop((x - 30, y - 30, x + 30, y + 30))
    name, _best, _second = _match_saved_template_scored(
        raw_crop, wide_crop)
    if name:
        _log("equip_template_match", True, point=list(drag),
             name=name, score=round(_best, 3),
             second=round(_second, 3))
    if not name:
        name = equipment_name(raw_crop)
        if name and name not in _load_saved_templates():
            # §353 图鉴 atlas 确知命中即生长落地模板：简易装备
            # 此前靠 atlas 认名、从不进 unknown 点读，模板永远
            # 缺（轮滑鞋/折叠小刀等 5 件）；身份已由 atlas 确知，
            # 采集无监督，首版为准不覆写（_save 内门）。
            _save_equip_template(name, raw_crop, frame=frame,
                                 point=drag)
    if not name:
        name = equipment_name(frame.crop((x - 24, y + INV_Y_OFFSET - 24,
                                          x + 24, y + INV_Y_OFFSET + 24)))
    return drag, name, None



def _fresh_frame(game, wait_s):
    """等 wait_s 秒后取一帧新截图（OCR null 退避重读用）；取不到返回 None。"""
    try:
        time.sleep(wait_s)
        return game._wait(lambda f: True, 1)
    except Exception as _a1_exc:
        _a1_note("[A1-100]", _a1_exc)
        return None


def _fresh_board_frame(game):
    """入口重读加重（2026-12-01 §四十二 D）：连续两帧新截图都读 BOARD 才认，
    单帧 OCR 闪断（商店面板开着时一帧误读 BOARD）不再放行。第二帧前等 0.3s。
    任一帧非 BOARD 或取不到帧即返回 None——调用方按未确认处理（fail-closed，
    不用过期帧兜底）。"""
    try:
        from tasks.weekly.currency_wars_ui import Page

        first = _fresh_frame(game, 0)
        if first is None or first.page != Page.BOARD:
            return None
        second = _fresh_frame(game, 0.3)
        if second is None or second.page != Page.BOARD:
            return None
        return second
    except Exception as _a1_exc:
        _a1_note("[A1-101]", _a1_exc)
        return None


def inventory_kinds(frame, game=None, state=None):
    """背包物品分类：[(point, name|None, kind)]，kind in simple/advanced/junk/emblem/other/unknown。

    分类以图鉴 JSON 为准绳（simples 8 / advanced 36+特权 36 / emblems 21 / misc 53，2026-11-27 图鉴全表；特权已并入 advanced）；name 为 None
    或不在诸表里 → unknown（不许当进阶用）。传 game 时，读不到名的物品
    按 1/2/4 秒指数退避换新帧重读（用户 2026-11-22 定：一切 OCR null
    加指数退避）；退避耗尽仍 unknown 时，点读识别其中 1 件（每点 60 秒
    节流，identify_item_at 内 2s/4s/8s 退避），确认是进阶才改 kind。
    模板命中与点读命中都记 equip_identify（点读必记；模板重读解析出
    的名记一条；首轮模板命中随 inv_diag 诊断限流记录）。
    §101 第二块 unknown/absent 区分：非 BOARD 页返 [] 是 absent
    （log kind=absent）；BOARD 上读数异常是 unknown，pause+raise
    不返 [] 冒充空背包；名 None 的 unknown 件记 inventory_unknown，
    点读失败计数达限 pause+清零（去拉黑，恢复后照常点读）。
    """
    try:
        from tasks.weekly.currency_wars_ui import Page

        if frame.page != Page.BOARD:
            _log("inventory_kinds", True, kind="absent",
                 page=str(getattr(frame, "page", None)))
            return []
        raws = [tuple(p) for p in _inv_points(frame)]
        try:
            _main_raws, _spare_raws = _inv_point_groups(frame)
        except Exception:
            _main_raws, _spare_raws = [], []
        _absent_indices = set()
        result = []
        for raw in raws:
            point, name, _tag = _refine_point(frame, raw)
            result.append([point, name, _tag or _classify_equip(name)])
        if game is not None and any(
                n is None and k == "unknown" for _, n, k in result):
            # §218 复核排在缓存之前：假点命中坐标缓存会以已知
            # 身份留在结果里，比 unknown 更危险。双帧新鲜棋盘
            # 点集不含入口 raw 点即 absent；取不到帧不判 absent。
            _fresh_board = _fresh_board_frame(game)
            _fresh_raws = None
            if _fresh_board is not None:
                frame = _fresh_board
                try:
                    _fresh_raws = _inv_points(frame)
                except Exception:
                    _fresh_raws = None
            for i, (point, name, kind) in enumerate(result):
                if name is not None or kind != "unknown":
                    continue
                if _inventory_occupancy_recheck(
                        raws[i], _fresh_raws) is False:
                    _absent_indices.add(i)
                    _clear_identify_fail(state, tuple(point))
                    _IDENTIFY_COOLDOWN.pop(tuple(point), None)
                    _log("equip_identify", True, point=list(point),
                         name=None, kind="absent",
                         via="absent_recheck", raw_point=list(raws[i]),
                         main_n=len(_main_raws),
                         spare_n=len(_spare_raws))
        # §184 识别缓存无条件查：点读识别结果（§178 版本+
        # 件数签名绑定）是感知状态，不该只在传 game 的调用
        # 里生效——cycle 顶/prepare 现读不传 game，财富宝钻
        # 模板匹配不过时每轮读 unknown、意图永不成立，识别
        # 后又被商店瀑布拖住（00:13/00:21 实锤）。签名不符
        # 照 §178 全清不拿旧身份覆盖新帧。
        for i, (point, name, kind) in enumerate(result):
            if i in _absent_indices or name is not None or kind != "unknown":
                continue
            cached = _IDENTIFY_CACHE.get(tuple(point))
            if cached is None:
                continue
            if (len(cached) < 5 or cached[3] != _BAG_VERSION
                    or cached[4] != len(result) - len(_absent_indices)):
                note_bag_transition(
                    "bag_signature_mismatch", uncertain=True)
                break
            if time.time() - cached[2] < _IDENTIFY_CACHE_TTL_S:
                result[i] = [point, cached[0], cached[1]]
                _log("equip_identify", True, point=list(point),
                     name=cached[0], kind=cached[1], via="cache",
                     cached=True, bag_version=_BAG_VERSION)
        if game is not None:
            pending = [i for i, (_, n, k) in enumerate(result)
                       if i not in _absent_indices
                       and n is None and k in ("unknown", "unknown_aha")]  # §342
            for wait_s in (1, 2, 4):
                if not pending:
                    break
                fresh = _fresh_frame(game, wait_s)
                if fresh is None:
                    break
                frame = fresh
                still = []
                # §218 退避新鲜帧先复核占用：入口过渡帧的 spare
                # 假点在干净帧消失即 absent，不进点读队列、不计数。
                _fresh_raws = None
                if getattr(frame, "page", None) == Page.BOARD:
                    try:
                        _fresh_raws = _inv_points(frame)
                    except Exception:
                        _fresh_raws = None
                for i in pending:
                    if _inventory_occupancy_recheck(
                            raws[i], _fresh_raws) is False:
                        _absent_indices.add(i)
                        _clear_identify_fail(state, tuple(result[i][0]))
                        _IDENTIFY_COOLDOWN.pop(tuple(result[i][0]), None)
                        _log("equip_identify", True,
                             point=list(result[i][0]), name=None,
                             kind="absent", via="absent_recheck",
                             raw_point=list(raws[i]),
                             main_n=len(_main_raws),
                             spare_n=len(_spare_raws))
                        continue
                    point, name, _tag = _refine_point(frame, raws[i])
                    if name:
                        result[i] = [point, name, _tag or _classify_equip(name)]
                        _log("equip_identify", True, point=list(point), name=name,
                             kind=result[i][2], via="template_retry")
                    else:
                        still.append(i)
                pending = still
            # 点读识别：退避耗尽仍 unknown 时，点开详情读名（每点 15 秒
            # 节流，2026-11-25 由 60 秒下调）。只认 JSON 里的名；不在
            # JSON 里仍记 unknown。2026-11-25 补：此前每 call 只识别
            # 1 件（break），绝对热量等模板认不出的进阶长期 unknown、
            # ready 计数波动、找不到它穿。现一次识别全部 pending。
            if pending and _IDENTIFY_CLICK_ENABLED:
                now = time.time()
                for i in pending:
                    point = result[i][0]
                    key = tuple(point)
                    # §218 点读前双帧新鲜棋盘复核占用。假 spare
                    # 点 absent：不点击、不写冷却、不计数；新鲜帧
                    # 取不到/非 BOARD：unknown defer，同样不点击
                    # 不计数，下轮重推导。真 spare 点仍在交集，
                    # 照常点读（反击星徽样本不误杀）。
                    _fresh_board = _fresh_board_frame(game)
                    if _fresh_board is None:
                        _log("equip_identify", False, point=list(point),
                             name=None, kind="unknown",
                             via="occupancy_recheck_defer",
                             raw_point=list(raws[i]))
                        continue
                    frame = _fresh_board
                    try:
                        _fresh_raws = _inv_points(frame)
                    except Exception:
                        _fresh_raws = None
                    _occupied = _inventory_occupancy_recheck(
                        raws[i], _fresh_raws)
                    if _occupied is False:
                        _absent_indices.add(i)
                        _clear_identify_fail(state, key)
                        _IDENTIFY_COOLDOWN.pop(key, None)
                        _log("equip_identify", True, point=list(point),
                             name=None, kind="absent",
                             via="absent_recheck",
                             raw_point=list(raws[i]),
                             main_n=len(_main_raws),
                             spare_n=len(_spare_raws))
                        continue
                    if _occupied is None:
                        _log("equip_identify", False, point=list(point),
                             name=None, kind="unknown",
                             via="occupancy_recheck_defer",
                             raw_point=list(raws[i]))
                        continue
                    if len(_main_raws) < 6 and i >= len(_main_raws):
                        _log("inventory_structure_suspect", True,
                             point=list(point), raw_point=list(raws[i]),
                             main_n=len(_main_raws),
                             spare_n=len(_spare_raws),
                             occupied=True)
                    # 缓存命中（180s 内）：直接用点读结果，不再点详情。
                    # 步骤 1：命中显式标注 cached=True 落 log（策略层不得
                    # 仅凭 cached 做转移决策；§22 清除见 synthesize）。
                    cached = _IDENTIFY_CACHE.get(key)
                    if cached is not None and (
                            len(cached) < 5
                            or cached[3] != _BAG_VERSION
                            or cached[4] != len(result) - len(_absent_indices)):
                        # §178 感知层检出状态转移：版本/件数签名与
                        # 新鲜帧对不上（外部拾取/补位未报转移），
                        # 全清后本轮新鲜点读，不拿旧身份覆盖新帧。
                        note_bag_transition(
                            "bag_signature_mismatch", uncertain=True)
                        cached = None
                    if cached is not None and now - cached[2] < _IDENTIFY_CACHE_TTL_S:
                        result[i] = [point, cached[0], cached[1]]
                        _log("equip_identify", True, point=list(point),
                             name=cached[0], kind=cached[1], via="cache",
                             cached=True, bag_version=_BAG_VERSION)
                        continue
                    # §101 第二块去拉黑：失败达限已 pause+清零，此处
                    # 不再按点跳过；只剩 15s 节流（有界等待，记 log
                    # 区分 unknown 暂缓 vs absent）。
                    if now - _IDENTIFY_COOLDOWN.get(key, 0) < _IDENTIFY_COOLDOWN_S:
                        _log("equip_identify", False, point=list(point),
                             name=None, kind="unknown",
                             via="cooldown_defer")
                        continue
                    _IDENTIFY_COOLDOWN[key] = now
                    name, kind = identify_item_at(game, frame, point, state)
                    if kind == "absent":
                        _absent_indices.add(i)
                        _IDENTIFY_COOLDOWN.pop(key, None)
                        continue
                    if name:
                        result[i] = [point, name, kind]
                        _note_identify_cache(
                            key, name, kind,
                            len(result) - len(_absent_indices))
        if _absent_indices:
            result = [r for i, r in enumerate(result)
                      if i not in _absent_indices]
            # §218 缓存件数签名按复核后真件数收口，避免假点
            # 移除本身触发下一轮 bag_signature_mismatch 全清。
            for point, _name, _kind in result:
                _cached = _IDENTIFY_CACHE.get(tuple(point))
                if _cached is not None and len(_cached) >= 5:
                    _IDENTIFY_CACHE[tuple(point)] = (
                        _cached[0], _cached[1], _cached[2],
                        _cached[3], len(result))
        result = [tuple(r) for r in result]
        # call history 摘要：背包构成（供决策回溯）。
        try:
            _call_log("inventory_kinds",
                      adv=[n for _, n, k in result if k == "advanced"],
                      simple_n=sum(1 for _, _, k in result if k == "simple"),
                      unknown_n=sum(1 for _, _, k in result if k == "unknown"))
        except Exception as _a1_exc:
            _a1_note("[A1-102]", _a1_exc)
            pass
        # 诊断：有 unknown 时限流记录（区分真图鉴外物品 vs 偏移读不到名）
        global _LAST_DIAG
        unknown_items = [[list(pt), n, k] for pt, n, k in result
                         if k == "unknown"]
        if unknown_items and time.time() - _LAST_DIAG > 120:
            _LAST_DIAG = time.time()
            _log("inventory_unknown", False, kind="unknown",
                 items=unknown_items)
            _log("inv_diag", False,
                 items=[[list(pt), n, k] for pt, n, k in result],
                 main_n=len(_main_raws), spare_n=len(_spare_raws),
                 absent_n=len(_absent_indices),
                 page=str(getattr(frame, "page", None)))
        return result
    except PausedError:
        raise
    except Exception as exc:
        hook_pause_raise("inventory_read_error", exc, game=game,
                         kind="unknown")


def buy_named_card(game, frame, name, *, stars=None):
    """商店页按名买卡（仿上游 _shop 的 locate/buy/sold 谓词）。

    主路径仍是策略 shop_purchase 决策；此原语供需要在商店页直接买卡的
    场景（如产币期补猫）。非商店页/无此卡（absent）/金币不足返回
    (frame, False)；gold/cost None（unknown）none_pause 后返 False。
    """
    try:
        from tasks.weekly.currency_wars_ui import Page

        if frame.page != Page.SHOP:
            return frame, False
        offer = next((o for o in frame.offers
                      if o.name == name and (stars is None or o.stars == stars)), None)
        if offer is None:
            _log("buy_named_card", True, name=name, kind="absent")
            return frame, False
        if frame.gold is None or getattr(offer, "cost", None) is None:
            none_pause("buy_named_gold_cost", game=game, kind="unknown",
                       name=name, gold=frame.gold,
                       cost=getattr(offer, "cost", None))
            return frame, False
        if frame.gold < offer.cost:
            return frame, False
        before = frame
        minimum_gold = before.gold - offer.cost

        # §133 执行解耦：点感知帧卡面位置，校验看栏位/金币。
        from custom.core.execute import TapPlan, execute_tap

        def sold(f):
            return (f.page == Page.SHOP and f.shop_changed(before, offer.column)
                    and (f.gold == minimum_gold or f.shop_slot_empty(offer.column)))

        frame, _rc = execute_tap(
            game, frame, TapPlan(offer.point, "buy_named:" + str(name)),
            lambda f: f.page != Page.SHOP or sold(f),
            f"购买{name}后未确认扣费和商店卡位变化",
            seconds=8, attempts=1, game_for_pause=game)
        _bought = sold(frame)
        # §187 翡翠买到暂停已删：按名买卡与普通卡同路返回。
        return frame, _bought
    except PausedError:
        raise
    except Exception as exc:
        hook_pause_raise("buy_named_card_error", exc, game=game,
                         name=name)


def _item_name_at(frame, item_point):
    """按拖拽点反查物品名（equip 日志补物品名，2026-11-22 补 log）。"""
    try:
        best = None
        for point, name, _kind in inventory_kinds(frame):
            dist = abs(point[0] - item_point[0]) + abs(point[1] - item_point[1])
            if best is None or dist < best[0]:
                best = (dist, name)
        return best[1] if best and best[0] <= 40 else None
    except Exception:
        return None


def _equipment_diag(frame, slot):
    """bench 装备读数诊断（§139 wide/span/center_off）随行证据。

    原生 card_equipment bench 分支把诊断挂 frame._bench_equip_diag，
    但 equip 失败 log 此前不带它：23:48 bench0 读数 None 只剩
    unknown_gate 一句，center_off 到底偏多少无从对证（下一帧
    23:48:17 已读回 3，瞬时性只能靠时间线推断）。读数相关
    log 一律带 diag，阈值（center_off>12 判 None）不凭单样本
    放宽，先留证。"""
    try:
        store = getattr(frame, "_bench_equip_diag", None) or {}
        diag = store.get("bench:%d" % slot.index)
        return dict(diag) if isinstance(diag, dict) else diag
    except Exception:
        return None


def _equipment_settled(game, frame, slot, reason, waits=(2, 4)):
    """装备件数读数：None 先停鼠标退避重读，耗尽仍 None 才未知。

    §182（2026-12-15 23:48 案）：bench0 猫第二件进阶实际穿上
    2→3，验证帧 card_equipment 返 None（bench 分支唯一 None
    来源是图标组中心偏移 >12px，拖拽落点动画/hover 扰动下
    瞬时偏移），equipment_reading 立即抛 unknown_gate 把成功
    记失败；1 秒后 equip_reconcile 已读回 board=3。读数瞬时
    None 是感知未 settle，不是确知未知：同 §105/§106 星级
    口径先 park 鼠标（hover 上抬扰动不移鼠换帧等于白等），
    再 2/4 秒退避取 fresh 帧重读；重读到值 log healed 带
    首次 diag，耗尽 log exhausted 带末次 diag 后返 None，
    调用方照旧 fail-closed（对账/pending/有界计数 pause），
    不猜件数、不放宽 center_off 阈值。返 (frame, value|None)。"""
    try:
        value = frame.card_equipment(slot)
    except Exception:
        value = None
    if value is not None:
        return frame, value
    first_diag = _equipment_diag(frame, slot)
    try:
        from custom.core import pointer as _pointer
        _pointer.park(game, getattr(frame, "stage", None),
                      reason="equipment_reading:" + reason)
    except Exception as _a1_exc:
        _a1_note("[A1-182]", _a1_exc)
    for wait_s in waits:
        fresh = _fresh_frame(game, wait_s)
        if fresh is None:
            continue
        frame = fresh
        try:
            value = frame.card_equipment(slot)
        except Exception:
            value = None
        if value is not None:
            _log("equipment_reading_reread", True,
                 slot=slot.zone + str(slot.index), reason=reason,
                 wait_s=wait_s, value=value, first_diag=first_diag,
                 diag=_equipment_diag(frame, slot))
            return frame, value
    _log("equipment_reading_reread", False,
         slot=slot.zone + str(slot.index), reason=reason,
         waits=list(waits), value=None, first_diag=first_diag,
         diag=_equipment_diag(frame, slot))
    return frame, None


def _equip_reconcile_evidence(before_eq, after_eq, bag_before, bag_after,
                              item_before, item_after):
    """§181 equip 验证失败后的效果对账判据（纯函数）。

    验证路径失败（unknown_gate:equipment_reading 读数 None /
    drag 回执超时 / changed 谓词未认出）不等于没穿上：
    2026-12-15 23:48 bench0 猫第二件进阶实际穿上 2→3，
    after 读数 None 抛错把成功吞成失败、账本没记、
    对满格重试耗尽 pause。对账认成功须双侧证据齐：
    背包侧该物品件数减少（名字确知时按名数；名字未知退
    背包总件数减少）且目标侧装备数确知增加。任一侧读数
    None/未变/矛盾 → False，照旧计失败（真塞失败仍有界
    计数 pause，不许容错放行）。"""
    if before_eq is None or after_eq is None:
        return False
    # 件数证据：恰增 1；或拖前已读满 3（bench 误读/真满同形，
    # §137）且拖后仍满 3，区分靠背包物品消失。
    if not (after_eq == before_eq + 1
            or (before_eq >= 3 and after_eq >= 3)):
        return False
    if item_before is not None and item_after is not None:
        return item_after < item_before
    if bag_before is not None and bag_after is not None:
        return bag_after < bag_before
    return False


def _chip_reconcile_evidence(worn, bag_before, bag_after,
                             item_before, item_after):
    """§237 芯片对账判据（与 core/chip.equip_evidence
    同口径，本地复述供纯函数测试抽取）：该芯片恰减 1
    且背包恰减 1/不变（更换回包）且图标不确知不在，
    或图标确知佩戴且背包减少。普通装备数不参与。
    01:16 LV.1 图标 0.773 unknown 带、背包 6->5、
    芯片 1->0 是成功实锤；worn False 不认消失。"""
    if worn is False:
        return False
    if item_before is not None and item_after is not None \
            and bag_before is not None and bag_after is not None:
        return (item_after == item_before - 1
                and bag_after in (bag_before - 1, bag_before))
    return (worn is True
            and bag_before is not None and bag_after is not None
            and bag_after < bag_before)


def _chip_evidence_on(frame, slot, item_name, bag_before,
                      item_before):
    """一帧芯片效果证据 dict + ok（§237）。"""
    from custom.core.chip import read_worn
    worn, score = read_worn(frame, slot)
    bag_after = _bag_count(frame)
    item_after = None
    if item_name:
        try:
            item_after = sum(
                1 for _p, _n, _k in inventory_kinds(frame)
                if _n == item_name)
        except Exception:
            item_after = None
    evidence = {"chip_worn": worn, "chip_score": score,
                "bag_before": bag_before, "bag_after": bag_after,
                "item_before": item_before,
                "item_after": item_after}
    return evidence, _chip_reconcile_evidence(
        worn, bag_before, bag_after, item_before, item_after)


def _chip_reconcile_settled(game, frame, slot, item_name,
                            bag_before, item_before, reason,
                            waits=(2, 4)):
    """§237 芯片对账退避：证据不齐先 park+2/4 秒新鲜帧
    重读（背包 unknown 跳变/图标动画帧不误判），耗尽
    返末次证据 fail-closed。返 (frame, evidence, ok)。"""
    evidence, ok = _chip_evidence_on(
        frame, slot, item_name, bag_before, item_before)
    if ok:
        return frame, evidence, True
    try:
        from custom.core import pointer as _pointer
        _pointer.park(game, getattr(frame, "stage", None),
                      reason="chip_reconcile:" + reason)
    except Exception as _a1_exc:
        _a1_note("[A1-237]", _a1_exc)
    for wait_s in waits:
        fresh = _fresh_frame(game, wait_s)
        if fresh is None:
            continue
        frame = fresh
        evidence, ok = _chip_evidence_on(
            frame, slot, item_name, bag_before, item_before)
        if ok:
            _log("chip_reconcile_reread", True,
                 slot=slot.zone + str(slot.index),
                 item=item_name, reason=reason, wait_s=wait_s,
                 **evidence)
            return frame, evidence, True
    _log("chip_reconcile_reread", False,
         slot=slot.zone + str(slot.index), item=item_name,
         reason=reason, waits=list(waits), **evidence)
    return frame, evidence, False


def _special_item_reconcile_evidence(bag_before, bag_after,
                                     item_before, item_after):
    """§227/§228 无图标特殊件对账：该件恰消失 1，且背包
    总数 -1（旧件消失/并存）或不变（更换时旧件回包）。
    总数增加或该件未消失不认成功。"""
    return (item_before is not None and item_after is not None
            and item_after == item_before - 1
            and bag_before is not None and bag_after is not None
            and bag_after in (bag_before - 1, bag_before))


_copier_reconcile_evidence = _special_item_reconcile_evidence


def _note_equip_attempt(game, **fields):
    """§183 equip 尝试证据标记（game._m7a_last_equip_attempt）。

    真满格消解须区分「拖拽真发出仍未确认」与
    「入口拒绝根本没拖」：前者 drag_sent 由 send 回调
    真发计数（≥1），后者恒 0。标记只记事实不做判定，
    调用方读它作消解证据；写失败不影
    响穿戴本身（game 可能是只读 stub）。"""
    try:
        attempt = getattr(game, "_m7a_last_equip_attempt", None)
        if not isinstance(attempt, dict):
            attempt = {}
            game._m7a_last_equip_attempt = attempt
        attempt.update(fields)
    except Exception as _a1_exc:
        _a1_note("[A1-183]", _a1_exc)


def equip_item_to(game, frame, item_point, slot, *, kind=None, allow_full=False,
                  verified_name=None):
    """拖背包物品到角色卡穿戴；闭环验证：只认目标卡装备数增加。

    2026-11-24 用户实见：给猫穿装备时拖拽划歪一次、命中一次。
    此前 changed 谓词把“背包变化”也算成功，物品拖歪/落到别处也
    可能误判 ok。现改为只认目标卡装备数增加才算成功，失败重试
    最多 3 次，每次记 before/after 件数，3 次都失败记 bad 点。

    2026-11-27 死命令（入口硬门）：调用方须传 kind，只认
    ("advanced", "simple")；junk/unknown/other/emblem/旧 coin
    一律拒绝、不拖拽（垃圾袋实锤：unknown 进候选被拖向核心卡）。
    kind=None 时放行（历史调用方未传 kind 时的兼容口径）。
    """
    # §181 对账上下文：异常路径也要能取到拖前证据。
    _drag_attempted = False
    _before_count = None
    _inv_before_n = None
    _item_name_ctx = None
    _bag_item_before = None
    _verified_channel = False
    # §183 尝试标记入口重置：旧标记不许冒充本次尝试。
    try:
        game._m7a_last_equip_attempt = {
            "slot": slot.zone + str(slot.index), "kind": kind,
            "item_point": list(item_point), "item": None,
            "drag_sent": 0, "ok": None, "error": None,
            "before_eq": None, "after_eq": None}
    except Exception as _a1_exc:
        _a1_note("[A1-183]", _a1_exc)
    try:
        from tasks.weekly.currency_wars_ui import Page

        # 2026-11-27：入口取新帧验页（过期 BOARD 帧上调用、实际屏幕已切走
        # 时静默返回，不记 not_board 失败）；与 identify_item_at 同款。
        # 2026-12-01 §四十二 D：入口重读加重（双帧确认 BOARD），未确认即静默返回。
        fresh = _fresh_board_frame(game)
        if fresh is None:
            _note_equip_attempt(game, ok=False,
                                error="fresh_board_frame_none")
            return frame, False
        frame = fresh
        # 死命令硬门：种类未确认的一律不拖。
        # §180 例外：kind="gem" 只认财富宝钻一件——misc 类整体仍
        # 拒绝（垃圾袋/扳手等不许拖），放行须在 fresh 帧上按点
        # 复读名字精确等于「财富宝钻」，读不到/对不上即拒
        # （fail-closed，调用方后置契约不符 pause 留现场）。
        if kind == "chip":
            # §213/§227 控制台特殊件（破解芯片/数据拷贝仪）只给
            # 适配角色银狼LV.999：fresh 帧复读名字须为特殊件
            # LV.1-3 且目标正是 999，否则拒拖。
            _chip_name = _item_name_at(frame, item_point)
            _target = slot.unit.name if slot.unit else None
            _allowed = ("破解芯片LV.1", "破解芯片LV.2",
                        "破解芯片LV.3",
                        "数据拷贝仪LV.1", "数据拷贝仪LV.2",
                        "数据拷贝仪LV.3",
                        "炫酷墨镜LV.1", "炫酷墨镜LV.2",
                        "炫酷墨镜LV.3",
                        "扑满病毒", "扑满病毒+")
            # §355 模板读不出名（墨镜 badge_ambiguous 实锤）
            # 时，本轮顶层点读 OCR 已验名是更强身份证据：
            # verified_name 在允许集、fresh 帧该点仍有背包
            # 件、且模板未读出异名，才放行。模板读出异名
            # = 背包已变，照拒不猜。
            _verified_ok = (
                _chip_name is None
                and verified_name in _allowed
                and any(abs(_p[0] - item_point[0]) <= 6
                        and abs(_p[1] - item_point[1]) <= 40
                        for _p, _n, _k in inventory_kinds(frame)))
            if _verified_ok:
                _log("equip_chip_verified_name", True,
                     kind=kind, item=verified_name,
                     point=list(item_point),
                     slot=slot.zone + str(slot.index),
                     name=_target)
                _chip_name = verified_name
                _verified_channel = True
            if _chip_name not in _allowed \
                    or _target != "银狼LV.999":
                _log("equip_kind_deny", False, kind=kind,
                     reason="chip_target_unverified", item=_chip_name,
                     point=list(item_point),
                     slot=slot.zone + str(slot.index), name=_target)
                _note_equip_attempt(game, ok=False,
                                    error="chip_target_unverified",
                                    item=_chip_name)
                return frame, False
        elif kind == "gem":
            _gem_name = _item_name_at(frame, item_point)
            if _gem_name != "财富宝钻":
                _log("equip_kind_deny", False, kind=kind,
                     reason="gem_name_unverified", item=_gem_name,
                     point=list(item_point),
                     slot=slot.zone + str(slot.index))
                _note_equip_attempt(game, ok=False,
                                    error="gem_name_unverified",
                                    item=_gem_name)
                return frame, False
        elif kind in ("aha_simple", "aha_advanced"):
            # §342 阿哈件只穿阿哈：fresh 帧复读须为阿哈版名且
            # 目标正是阿哈，否则拒拖（普通角色永不收到阿哈件）。
            _aha_name = _item_name_at(frame, item_point)
            _target = slot.unit.name if slot.unit else None
            if not (_aha_name or "").endswith("·阿哈版") \
                    or _target not in AHA_NAMES:
                _log("equip_kind_deny", False, kind=kind,
                     reason="aha_target_unverified",
                     item=_aha_name, point=list(item_point),
                     slot=slot.zone + str(slot.index),
                     name=_target)
                _note_equip_attempt(
                    game, ok=False,
                    error="aha_target_unverified", item=_aha_name)
                return frame, False
        elif kind is not None and kind not in ("advanced", "simple"):
            _log("equip_kind_deny", False, kind=kind,
                 point=list(item_point),
                 slot=slot.zone + str(slot.index))
            _note_equip_attempt(game, ok=False, error="kind_deny")
            return frame, False
        # §116 equip 豁免 choke point：伙伴一切装备不拖；
        # 阿哈只放行阿哈件，骰子/简易/进阶/宝钻仍不拖
        # （候选层已同口径排除，此为兜底硬门）。
        if _equip_exempt_name(slot, kind):
            _log("equip_exempt_skip", True, kind=kind,
                 point=list(item_point),
                 slot=slot.zone + str(slot.index),
                 name=slot.unit.name)
            _note_equip_attempt(game, ok=False, error="exempt_skip")
            return frame, False
        # §182 拖前读数 None 先 park+退避重读（感知未 settle），
        # 耗尽仍 None 才 unknown_gate，未发拖拽不计 equip 失败。
        frame, _before_raw = _equipment_settled(
            game, frame, slot, "equip_before")
        before_count = equipment_reading(_before_raw, slot)
        _before_count = before_count
        _note_equip_attempt(game, before_eq=before_count)
        _call_log("equip_item_to", point=list(item_point),
                  slot=slot.zone + str(slot.index),
                  name=slot.unit.name if slot.unit else None,
                  before=before_count)
        # 2026-11-29 §二十六：守卫挪进 choke point。目标已满 3 件时
        # 直接拒掉，不拖、不重试、不存截图。before_count 读自 fresh 帧，
        # 与拖拽用的是同一份快照——策略函数里旧帧上的守卫拦不住的那种
        # 满格（守卫读 <3 放行、这里读 3）在这里拦。独立动作
        # equip_target_full 与 equip 失败区分开（cron 只认八类，不报）。
        # 身上合成不增件数，满格也能合，用 allow_full=True 绕过。
        # §137：备战卡 card_equipment 带落到底部 UI 系统性误读 3，
        # 满格守卫只对场上卡生效；备战目标照常拖，成败由背包件
        # 是否消失校验（见 changed），不拿误读 3 拒绝执行。
        # §217 芯片不占普通装备条：满格守卫不拦芯片。
        if kind != "chip" and not allow_full and before_count >= 3 \
                and slot.zone in ("front", "back"):
            _call_log("equip_item_to:full",
                      slot=slot.zone + str(slot.index),
                      name=slot.unit.name if slot.unit else None,
                      before=before_count)
            _log("equip_target_full", False,
                 slot=slot.zone + str(slot.index),
                 name=slot.unit.name if slot.unit else None,
                 point=list(item_point), before=before_count)
            _note_equip_attempt(game, ok=False,
                                error="equip_target_full",
                                after_eq=before_count)
            return frame, False

        def available(f):
            pts = f.inventory_items() + f.spare_inventory_items()
            # 背包点两态都认：refined（p+23≈物品点，
            # inventory_kinds 的 _refine_point 口径）或 raw
            # （p≈物品点）。拖拽起点用调用方给的点。
            return (item_point, slot.point)

        _inv_before = len(frame.inventory_items()) \
            + len(frame.spare_inventory_items())
        _inv_before_n = _inv_before
        _item_name = _item_name_at(frame, item_point)
        # §388 verified_name 通道首样本（2026-12-20 1-6
        # 墨镜LV.1 badge_ambiguous）：入口点读验名放行后，
        # 后段又模板读名得 None，件数证据恒空、changed/
        # 对账恒假，实际戴上仍 contract_fail 暂停。验名
        # 身份贯穿全程；件数按具名+unknown 计（该件在包
        # 时模板读不出名只计 unknown，拖失败回包 unknown
        # 不减、拖成功 unknown 消失，不误认）。
        if not _item_name and _verified_channel:
            _item_name = verified_name
        _item_name_ctx = _item_name
        _note_equip_attempt(game, item=_item_name)

        def _item_count(f):
            return sum(
                1 for _p, _n, _k in inventory_kinds(f)
                if _n == _item_name
                or (_verified_channel and _n is None))

        if _item_name:
            try:
                _bag_item_before = _item_count(frame)
            except Exception:
                _bag_item_before = None

        def changed(f):
            # 场上只认目标卡装备数增加；背包变化不算（拖歪也可能
            # 动背包）。备战装备读数误读 3 不可作证据（§137），
            # 改认背包件消失：拖拽落点是感知给的备战猫卡面点，
            # 件被消耗且备战格仍占用即穿上；拖偏落空件回背包。
            if kind == "chip":
                # §228 墨镜/拷贝仪无图标模板：该件消失且背包
                # 总数 -1/不变（更换回包）即 changed，避免
                # 成功后因芯片图标不认而重复拖拽。
                if (_item_name or "").startswith(
                        ("数据拷贝仪", "炫酷墨镜", "扑满病毒")):
                    try:
                        _now_item = _item_count(f)
                        _now_bag = len(f.inventory_items()) \
                            + len(f.spare_inventory_items())
                        return _special_item_reconcile_evidence(
                            _inv_before, _now_bag,
                            _bag_item_before, _now_item)
                    except Exception:
                        return False
                # §237 芯片成功=效果谓词单点（图标确知，或
                # 该芯片恰-1+背包-1/不变且图标不确知不在）；
                # 普通装备数 0->0 不作证据也不作反证。背包
                # 不稳定帧件数不恰减自然不认，继续等下一帧。
                try:
                    _ev, _ok = _chip_evidence_on(
                        f, slot, _item_name, _inv_before,
                        _bag_item_before)
                    return _ok
                except Exception:
                    return False
            if kind in ("aha_simple", "aha_advanced"):
                # §343 阿哈装备图标在左横幅、不在场上卡下，
                # card_equipment 恒 0 不是证据；认背包该件消失
                # （拖偏/被拒件回背包，件数不变）。
                try:
                    _now_item = sum(
                        1 for _p, _n, _k in inventory_kinds(f)
                        if _n == _item_name)
                except Exception:
                    return False
                return (_bag_item_before is not None
                        and _now_item < _bag_item_before)
            if allow_full:
                # §380 身上合成成功谓词：搭档件从背包消失且
                # 目标件数不增（合成进阶图标替换简易）。旧谓词
                # 场上要求件数增加，合成成功恒判失败重试 3 次，
                # cat_body_synth 历史 10 条全 ok=false 无一实锤。
                try:
                    _now_item = sum(
                        1 for _p, _n, _k in inventory_kinds(f)
                        if _n == _item_name)
                    _now_eq = f.card_equipment(slot)
                except Exception:
                    return False
                return (_bag_item_before is not None
                        and _now_item < _bag_item_before
                        and _now_eq is not None
                        and _now_eq <= before_count
                        and f.slot_occupied(slot.point))
            if slot.zone == "bench":
                now = len(f.inventory_items()) \
                    + len(f.spare_inventory_items())
                return now < _inv_before and f.slot_occupied(slot.point)
            # §182 场上读数 None=感知未 settle，不抛 unknown_gate
            # 中断回执轮询：返 False 让 _action 继续等下一帧，
            # 超时后走 §181 对账（内含退避重读），不猜成功。
            try:
                _now_eq = f.card_equipment(slot)
            except Exception:
                _now_eq = None
            return _now_eq is not None and _now_eq > before_count

        def _record_success(f, after_count):
            if kind == "chip":
                # §217 芯片不进普通装备账本（等级记账在
                # intents.note_equipped）；只记转移 log，
                # dst 普通装备数不变是预期不是 mismatch。
                _log("chip_transition", True, tag="[EQ]",
                     slot=slot.zone + str(slot.index),
                     name=slot.unit.name if slot.unit else None,
                     item=_item_name, bag_before=_inv_before,
                     bag_after=_bag_count(f),
                     dst_eq_before=before_count,
                     dst_eq_after=after_count)
                return
            # §140 source(背包-1)/dst(目标+1) 双侧验证+账本。
            # allow_full 身上合成件数不增：dst_delta=0。
            _eq_transition(
                "equip", slot, _item_name,
                {"bag": _inv_before, "dst": before_count},
                {"bag": _bag_count(f), "dst": after_count},
                {"bag_delta": -1,
                 "dst_delta": 0 if allow_full else 1})
            _ledger = _equip_ledger()
            if _ledger is not None:
                from custom.core import equip_tracking as _et
                _et.apply_equip(
                    _ledger, _et.slot_key(slot),
                    slot.unit.name if slot.unit else None,
                    slot.unit.stars if slot.unit else None,
                    _item_name)

        def _reconcile(f, reason):
            """§181 新鲜帧效果对账：返 (frame, after_count|None)。
            双侧证据齐（见 _equip_reconcile_evidence）才认成功；
            不齐 log equip_reconcile_insufficient 返 None。"""
            fresh = _fresh_frame(game, 0)
            if fresh is not None:
                f = fresh
            # §182 对账读数 None 先 park+2/4s 退避重读再判证据，
            # 瞬时偏移（23:48 案 1 秒自愈）不把成功对账成不足。
            f, after_eq = _equipment_settled(
                game, f, slot, "equip_reconcile:" + reason)
            bag_after = _bag_count(f)
            item_after = None
            if _item_name:
                try:
                    item_after = _item_count(f)
                except Exception:
                    item_after = None
            evidence = {
                "slot": slot.zone + str(slot.index),
                "name": slot.unit.name if slot.unit else None,
                "item": _item_name, "reason": reason,
                "before_eq": before_count, "after_eq": after_eq,
                "diag": _equipment_diag(f, slot),
                "bag_before": _inv_before, "bag_after": bag_after,
                "item_before": _bag_item_before,
                "item_after": item_after}
            if kind == "chip":
                if (_item_name or "").startswith(
                        ("数据拷贝仪", "炫酷墨镜", "扑满病毒")):
                    from custom.core.chip import read_worn
                    _worn, _score = read_worn(f, slot)
                    evidence["chip_worn"] = _worn
                    evidence["chip_score"] = _score
                    _evidence_ok = _special_item_reconcile_evidence(
                        _inv_before, bag_after,
                        _bag_item_before, item_after)
                else:
                    # §237 证据不齐 park+2/4s 新鲜帧重读。
                    f, _chip_ev, _evidence_ok = \
                        _chip_reconcile_settled(
                            game, f, slot, _item_name,
                            _inv_before, _bag_item_before, reason)
                    evidence.update(_chip_ev)
                    bag_after = evidence["bag_after"]
            else:
                _evidence_ok = (
                    # §343 阿哈件目标侧图标在横幅，卡下件数恒 0，
                    # 对账只认背包该件恰消失。
                    (_bag_item_before is not None
                     and item_after is not None
                     and item_after < _bag_item_before)
                    if kind in ("aha_simple", "aha_advanced")
                    else _equip_reconcile_evidence(
                        before_count, after_eq, _inv_before, bag_after,
                        _bag_item_before, item_after))
            if _evidence_ok:
                _log("equip_reconciled", True, **evidence)
                return f, after_eq
            _log("equip_reconcile_insufficient", False, **evidence)
            return f, None

        def _send_drag(f, start, end, *, mark_sent):
            # §183 真发计数：前置不符/available 空时 send
            # 不被调用，drag_sent 恒 0，不冒充尝试证据。
            _attempt = getattr(game, "_m7a_last_equip_attempt", None)
            if isinstance(_attempt, dict):
                _attempt["drag_sent"] = \
                    (_attempt.get("drag_sent") or 0) + 1
            return game._drag(f, start, end, mark_sent=mark_sent)

        _drag_attempted = True
        frame = drag_action(game, frame, available, changed,
                            "穿装备未确认", seconds=8, attempts=3,
                            send=_send_drag)
        ok = changed(frame)
        # §178 执行→状态：拖拽已发。成功=背包少一件且补位；
        # 失败=效果不确定（可能已消耗/移位而谓词没认出）。两种都
        # 报状态转移全清坐标缓存，下一轮新鲜感知。
        note_bag_transition("equip_ok" if ok else "equip_fail",
                            uncertain=not ok)
        # §181 after 读数 None 不再抛 unknown_gate 吞掉已成功
        # 的拖拽（23:48 案）：读不到/changed 未认出都先新鲜帧
        # 双侧对账，证据齐认成功并补账本，不齐照旧失败。
        try:
            after_count = equipment_reading(
                frame.card_equipment(slot), slot)
        except Exception:
            after_count = None
        if allow_full and after_count is None:
            # §182 身上合成不走对账（件数不增），读数 None 同样
            # 先 park+退避重读，不把瞬时未知记进转移账本。
            frame, after_count = _equipment_settled(
                game, frame, slot, "equip_allow_full_after")
        if not allow_full and (not ok or after_count is None):
            frame, _rec_after = _reconcile(
                frame, "verify_failed" if not ok
                else "equipment_reading_unknown")
            if _rec_after is not None:
                ok = True
                after_count = _rec_after
            elif ok:
                # changed 认了（bench 背包件消失）但目标件数
                # 始终读不到：证据不齐 fail-closed 记失败，
                # pending 下轮再对账，不猜成功。
                ok = False
        _call_log("equip_item_to:done", ok=bool(ok),
                  slot=slot.zone + str(slot.index),
                  before=before_count, after=after_count)
        shot = _save_fail_shot("equip_miss") if not ok else None
        _log("equip", ok, slot=slot.zone + str(slot.index),
             name=slot.unit.name if slot.unit else None,
             item=_item_name,
             before=before_count, after=after_count,
             **({"shot": shot} if shot else {}))
        if ok:
            _record_success(frame, after_count)
        _note_equip_attempt(game, ok=bool(ok),
                            after_eq=after_count,
                            error=None if ok else "verify_failed")
        return frame, ok
    except Exception as exc:
        # §178 异常路径拖拽可能已发、背包可能已变：不确定转移。
        note_bag_transition("equip_error", uncertain=True)
        _call_log("equip_item_to:fail", error=repr(exc)[:120])
        # §181 异常路径（unknown_gate:equipment_reading/回执
        # 超时/契约后置不符）先新鲜帧双侧对账：拖已发且背包
        # 该件消失+目标件数增加 = 实际穿上，补账本认成功；
        # 证据不齐落回下面失败路径照旧计数。未发拖拽的异常
        # （入口/硬门）不对账。allow_full 件数不增不适用。
        if _drag_attempted and not allow_full \
                and _before_count is not None:
            try:
                _fresh181 = _fresh_frame(game, 0)
                if _fresh181 is not None:
                    frame = _fresh181
                # §182 异常对账读数同走 park+退避重读（见 _reconcile）。
                frame, _after181 = _equipment_settled(
                    game, frame, slot, "equip_exception_reconcile")
                _bag_after181 = _bag_count(frame)
                _item_after181 = None
                if _item_name_ctx:
                    try:
                        _item_after181 = _item_count(frame)
                    except Exception:
                        _item_after181 = None
                _evidence181 = {
                    "slot": slot.zone + str(slot.index),
                    "name": slot.unit.name if slot.unit else None,
                    "item": _item_name_ctx,
                    "reason": "exception:" + repr(exc)[:120],
                    "before_eq": _before_count, "after_eq": _after181,
                    "diag": _equipment_diag(frame, slot),
                    "bag_before": _inv_before_n,
                    "bag_after": _bag_after181,
                    "item_before": _bag_item_before,
                    "item_after": _item_after181}
                if kind == "chip":
                    if (_item_name_ctx or "").startswith(
                            ("数据拷贝仪", "炫酷墨镜", "扑满病毒")):
                        from custom.core.chip import \
                            read_worn as _rw181
                        _worn181, _score181 = _rw181(frame, slot)
                        _evidence181["chip_worn"] = _worn181
                        _evidence181["chip_score"] = _score181
                        _evidence_ok181 = \
                            _special_item_reconcile_evidence(
                                _inv_before_n, _bag_after181,
                                _bag_item_before, _item_after181)
                    else:
                        # §237 异常对账同走退避重读。
                        frame, _chip_ev181, _evidence_ok181 = \
                            _chip_reconcile_settled(
                                game, frame, slot,
                                _item_name_ctx, _inv_before_n,
                                _bag_item_before,
                                "exception_reconcile")
                        _evidence181.update(_chip_ev181)
                        _bag_after181 = _evidence181["bag_after"]
                else:
                    _evidence_ok181 = (
                        (_bag_item_before is not None
                         and _item_after181 is not None
                         and _item_after181 < _bag_item_before)
                        if kind in ("aha_simple", "aha_advanced")
                        else _equip_reconcile_evidence(
                            _before_count, _after181, _inv_before_n,
                            _bag_after181, _bag_item_before,
                            _item_after181))
                if _evidence_ok181:
                    _log("equip_reconciled", True, **_evidence181)
                    if kind == "chip":
                        _log("chip_transition", True, tag="[EQ]",
                             slot=slot.zone + str(slot.index),
                             name=slot.unit.name
                             if slot.unit else None,
                             item=_item_name_ctx,
                             bag_before=_inv_before_n,
                             bag_after=_bag_after181,
                             dst_eq_before=_before_count,
                             dst_eq_after=_after181)
                    else:
                        _eq_transition(
                            "equip", slot, _item_name_ctx,
                            {"bag": _inv_before_n,
                             "dst": _before_count},
                            {"bag": _bag_after181,
                             "dst": _after181},
                            {"bag_delta": -1, "dst_delta": 1})
                        _ledger181 = _equip_ledger()
                        if _ledger181 is not None:
                            from custom.core import \
                                equip_tracking as _et181
                            _et181.apply_equip(
                                _ledger181, _et181.slot_key(slot),
                                slot.unit.name
                                if slot.unit else None,
                                slot.unit.stars
                                if slot.unit else None,
                                _item_name_ctx)
                    _log("equip", True,
                         slot=slot.zone + str(slot.index),
                         name=slot.unit.name if slot.unit else None,
                         item=_item_name_ctx, before=_before_count,
                         after=_after181, reconciled=True)
                    _note_equip_attempt(
                        game, ok=True, after_eq=_after181,
                        error="exception:" + repr(exc)[:120])
                    return frame, True
                _log("equip_reconcile_insufficient", False,
                     **_evidence181)
            except Exception as _a1_exc181:
                _a1_note("[A1-181]", _a1_exc181)
        # 2026-11-29 §二十八：拖拽超时后复读目标装备数。若已满 3 件，
        # 说明拖已落（假超时）或目标本就满格——记 equip_target_full
        # （诊断，不进 cron 八类），不记 equip 失败、不存截图、不触发
        # 调用方的 bad 点/名（调用方 _equip_target_full 同款复读）。
        # card_equipment 已修总跨度口径（L2），复读可信；商店变暗时
        # 复读仍返 0，落回正常失败路径，无害。
        try:
            _fresh = _fresh_frame(game, 0)
            if _fresh is not None:
                frame = _fresh
            if kind != "chip" and slot.zone in ("front", "back") and (
                    equipment_reading(frame.card_equipment(slot), slot)) >= 3:
                _log("equip_target_full", False,
                     slot=slot.zone + str(slot.index),
                     name=slot.unit.name if slot.unit else None,
                     point=list(item_point),
                     before=locals().get("before_count"))
                _note_equip_attempt(
                    game, ok=False, error="equip_target_full")
                return frame, False
        except Exception as _a1_exc:
            _a1_note("[A1-109]", _a1_exc)
            pass
        _log("equip", False, error=repr(exc)[:200],
             shot=_save_fail_shot("equip_error"),
             history=recent_call_history())
        _note_equip_attempt(game, ok=False,
                            error=repr(exc)[:200])
        return frame, False


def _bag_snapshot(frame):
    """§233 B 全背包名多重集快照：(名 Counter, unknown 件数, 总件数)。

    inventory_kinds 全列（主列+spare，不传 game、不点读）；名字读不到
    的件只计 unknown，不猜名。非 BOARD/读失败返 (空, 0, 0)，调用方
    diff 判 unknown，不冒充空背包成功。"""
    from collections import Counter

    names = Counter()
    unknown = 0
    total = 0
    try:
        kinds = inventory_kinds(frame)
    except Exception as _a1_exc:
        _a1_note("[A1-110]", _a1_exc)
        return names, 0, 0
    for _point, name, _kind in kinds:
        total += 1
        if name:
            names[name] += 1
        else:
            unknown += 1
    return names, unknown, total


def _synth_diff(before, after, names=None, expected_product=None):
    """§233 B 合成唯一对账：拖前拖后全背包多重集 diff 纯函数。

    before/after 为 _bag_snapshot 三元组。返 dict：
    verdict exact/mismatch/pending/unknown + removed/added 名单 +
    unknown_delta/total_delta。exact=总数-1、removed 恰预期两件、
    added 恰预期产物、unknown 不变（names None 时 removed2+added1
    即 exact）；mismatch=合成形状成立但 removed/added 与预期配方
    不符（合了另一对）；pending=多重集无变化；其余 unknown，
    显式不猜。"""
    from collections import Counter

    b_names, b_unknown, b_total = before
    a_names, a_unknown, a_total = after
    removed = b_names - a_names
    added = a_names - b_names
    detail = {
        "removed": sorted(removed.elements()),
        "added": sorted(added.elements()),
        "unknown_delta": a_unknown - b_unknown,
        "total_delta": a_total - b_total,
    }
    if (not removed and not added and detail["unknown_delta"] == 0
            and detail["total_delta"] == 0):
        detail["verdict"] = "pending"
        return detail
    # §235 产物名读不到：总数-1、removed 恰两件、added 名义 0、
    # unknown +1（00:24:24 折叠小刀+量产型装甲→信心注入器，
    # 模板缺件、快照不点读）。removed 恰为预期两件时合成发生
    # 确知、只是产物名未感知——verdict exact_unknown_product，
    # 契约成功与产物登记分离，不按配方猜名登记；removed 与
    # 预期不符仍 mismatch 实锤合错对。产物名待装备流点读
    # identify 补模板（inventory_kinds 传 game 路径）。
    # §311 产物未认名+既有件重标叠加（21:06:59 和平手枪+
    # 以太钻头→斩首行动，信心注入器/墨镜移位后翻 unknown，
    # u=+2 removed=3）：unknown 增量 = 产物 1 + 重标件数，
    # removed 须含预期两件且多出件数恰 = u-1。合错对时
    # removed 不含预期两件，仍 mismatch，不放宽。
    if (detail["total_delta"] == -1
            and detail["unknown_delta"] >= 1
            and not added
            and sum(removed.values())
            == 2 + detail["unknown_delta"] - 1):
        if names is None or len(names) != 2:
            detail["verdict"] = "exact_unknown_product"
        elif all(removed[n] >= c
                 for n, c in Counter(names).items()):
            detail["verdict"] = "exact_unknown_product"
        else:
            detail["verdict"] = "mismatch"
        return detail
    # §233d unknown↔named 重标容差：星徽等件帧间命名翻转
    # （23:34:11 unknown_delta=-1 使 exact 误判 unknown）。
    # 重标 extras 须恰被 unknown_delta 解释：u<0 时 added 多
    # -u 件（unknown 变 named）、removed 无多；u>0 反之。
    u = detail["unknown_delta"]
    extra_removed = sum(removed.values()) - 2
    extra_added = sum(added.values()) - 1
    shape = (detail["total_delta"] == -1
             and extra_removed == max(u, 0)
             and extra_added == max(-u, 0))
    if not shape:
        detail["verdict"] = "unknown"
        return detail
    if names is None or len(names) != 2:
        detail["verdict"] = "exact"
        return detail
    core_removed = removed - Counter(names)
    core_added = (added - Counter({expected_product: 1})
                  if expected_product else added)
    if (sum(core_removed.values()) == extra_removed
            and sum(core_added.values()) == extra_added
            and all(removed[n] >= c
                    for n, c in Counter(names).items())
            and (expected_product is None
                 or added[expected_product] >= 1)):
        detail["verdict"] = "exact"
    else:
        detail["verdict"] = "mismatch"
    return detail


def _synth_confirm_effect(after):
    """§290 合成确认效果谓词：确认点击的后置只认效果分类，
    不盯弹窗代理量。consumed（diff exact）为成功；diff 已
    分类 mismatch/unknown 交 pause_diff 暂停定性；弹窗消失
    且 diff pending 交 no_dialog 有界失败。任一成立契约不
    误暂停（16:16:57 假锚点 (1807,323) 落背包列、点击无
    效果、diff 未 exact 曾 intent_contract_fail 误暂停）。
    after 为 sense status dict，缺字段不成立不猜。"""
    if after.get("consumed") is True:
        return True
    diff = after.get("diff") or {}
    if diff.get("verdict") in ("mismatch", "unknown"):
        return True
    return after.get("dialog_gone") is True


def _recipe_output(names):
    """配方查产物：给两件输入名，返产物名；查不到返 None（§五十六）。"""
    if names is None or len(names) != 2:
        return None
    try:
        _simples, _advanced, recipes, _sh = equipment_data()
    except Exception as _a1_exc:
        _a1_note("[A1-111]", _a1_exc)
        return None
    # §333 用户定性：红蓝/红红/蓝蓝任意两钻合成财富宝钻，
    # 图鉴 recipes 未登此对，配方真相以用户令为准显式登记。
    if all(n in ("红钻", "蓝钻") for n in names):
        return "财富宝钻"
    # §428/§462 钻+简易=星徽公式全表（emblem_demand 单点）。
    from custom.core.emblem_demand import EMBLEM_FORMULA
    for _bond, (_diamond, _base) in EMBLEM_FORMULA.items():
        if _diamond and sorted(names) == sorted([_diamond, _base]):
            return _bond + "星徽"
    key = tuple(sorted(names))
    for inputs, output in recipes:
        if output and tuple(sorted(inputs)) == key:
            return output
    return None


def _sell_price(name, stars):
    """§233 D 预期售价：1 星=cost、2 星=3*cost-1（3 费 cost3
    2 星卖 8 金 2026-12-17 实锤）；其余星级未实证返 None，
    不编公式，调用方金币腿降为任意增加。"""
    if not name or stars not in (1, 2):
        return None
    try:
        from custom.core.data import _load
        cost = (_load("characters.json")["characters"]
                .get(name) or {}).get("cost")
    except Exception as _a1_exc:
        _a1_note("[A1-112]", _a1_exc)
        return None
    if not isinstance(cost, (int, float)) or cost <= 0:
        return None
    return int(cost) if stars == 1 else int(3 * cost - 1)


def _sell_evidence(before, after):
    """§233 D 卖出效果证据纯函数：三腿任一成立返腿名，否则 None。

    before/after dict：name_count（被卖者名场上+备战计数）、
    bench_chars（备战角色数）、gold、price（预期售价或 None）。
    腿：name_gone 计数减少 / bench_minus_one 备战角色减 1 /
    gold_up 金币恰增售价（售价未知时任意增加）。读数 None 的腿
    不成立，不猜。"""
    if (before.get("name_count") is not None
            and after.get("name_count") is not None
            and after["name_count"] < before["name_count"]):
        return "name_gone"
    if (before.get("bench_chars") is not None
            and after.get("bench_chars") is not None
            and after["bench_chars"] == before["bench_chars"] - 1):
        return "bench_minus_one"
    if before.get("gold") is not None and after.get("gold") is not None:
        delta = after["gold"] - before["gold"]
        price = before.get("price")
        if price is not None and delta == price:
            return "gold_up"
        if price is None and delta > 0:
            return "gold_up"
    return None


def _synth_drop_point(point_b):
    """§489 合成拖拽落点：目标格心左偏 46px。

    游戏落点登记相对光标右偏（拖拽幽灵锚点）：21:06
    左列鞋 (1766,502) 格心落点三连登记右邻折叠小刀，
    预览鞋+刀 mismatch 取消 3 次暂停；历史成功样本
    全为右列 x=1844（右偏仍在右列内）。手动探针落点
    (1720,502) 登记左列鞋、鞋+鞋合成反重力皮靴。
    拾取点不偏（1766 拾鞋正确），只偏落点。"""
    return (point_b[0] - 46, point_b[1])


def _clear_preview_fail(names, fail_counts):
    if names and len(names) == 2:
        key = tuple(sorted(names))
        _PREVIEW_FAIL_COUNTS.pop(key, None)
        if fail_counts is not None:
            fail_counts.pop(key, None)


def _synth_preview_gate(frame, names, expected_product):
    """§470 弹窗预览门单点：返 (verdict, read, points)。

    无弹窗 points=None、verdict=unknown（调用方按无弹窗旧
    口径处理，不在此猜）。有弹窗才读预览判定。"""
    from custom.core.synth_dialog_page import (
        dialog_points, preview_grow_step, preview_read)
    points = dialog_points(frame)
    if points is None:
        return "unknown", None, None
    read = preview_read(frame, points)
    # §478 预览 grow 单点（candidate 存/转正，不自证）
    read, verdict, _grow = preview_grow_step(
        frame, points, read, names, expected_product,
        stage=getattr(frame, "stage", None))
    return verdict, read, points


def synthesize(game, frame, point_a, point_b, names=None, fail_counts=None,
               state=None):
    """拖简易 A 到简易 B 合成进阶（§233 B+C）。

    唯一对账=拖前拖后全背包名多重集 diff（_synth_diff）：exact
    才算成功；合了另一对 mismatch 双帧稳定后 log+暂停定性；
    unknown 显式暂停不猜。弹窗门：拖后先 diff 分类，再 §175
    双锚定判弹窗——无弹窗 pending 是拖拽真失败，不发确认/cancel
    点击（大区域单模板假 ✓ 与锚点回退已删，18:09:48 (1728,323)
    背包格间假阳性构造上不可达）；弹窗在场只点感知 ✓ 点。
    拖前核对点位名、失败有界计数、跳过不记入等旧口径不变。
    """
    try:
        from module.automation import auto
        from tasks.weekly.currency_wars_ui import Page

        # §175 入口先查合成确认弹窗：残留框走合成下半段确认节点。
        _entry = _fresh_frame(game, 0)
        if _entry is not None:
            from custom.core.synth_dialog_page import (
                handle_synth_dialog, is_synth_dialog)
            if is_synth_dialog(_entry):
                # §470 残留弹窗先核预览：与预期材料/产物一致
                # 才确认，mismatch/unknown 取消回背包重判。
                _vo = {}
                _done = handle_synth_dialog(
                    game, _entry, names=names,
                    expected_product=_recipe_output(names),
                    verdict_out=_vo)
                _ok = _vo.get("verdict") == "confirm"
                _log("synthesize", _ok, via="leftover_dialog",
                     names=names, verdict=_vo.get("verdict"),
                     preview=_vo.get("read"),
                     shot=(None if _ok else _save_fail_shot(
                         "synth_preview_cancel")))
                if not _ok and names and len(names) == 2:
                    _counts = (fail_counts if fail_counts is not None
                               else _PREVIEW_FAIL_COUNTS)
                    note_bounded_failure(
                        _counts, tuple(sorted(names)),
                        SYNTH_FAIL_LIMIT, "synth_preview_exhausted",
                        game=game, names=names,
                        verdict=_vo.get("verdict"),
                        preview=_vo.get("read"),
                        expected_product=_recipe_output(names))
                note_bag_transition("synthesize_leftover_dialog",
                                    uncertain=not _ok)
                return _done, _ok
        # §517 低监督模式已抑制对入口拒绝（残留弹窗已在上方
        # 处理）：选对层排除为主，此处兜 hooks 钻链等直调，
        # 不拖不点、返 False 让调用方落其他推进。
        try:
            from custom.core import low_supervision as _fm517e
            if _fm517e.synthesis_disabled():
                _log("synthesize", False,
                     via="low_supervision_synthesis_disabled", names=names)
                return frame, False
            if _fm517e.synth_pair_skipped(names):
                _log("synthesize", False, via="low_supervision_pair_skipped",
                     names=names)
                return frame, False
        except Exception:
            pass
        fresh = _fresh_board_frame(game)
        if fresh is None:
            return frame, False
        frame = fresh
        if frame.has("返回遭遇选择"):
            return frame, False
        try:
            _adv = frame.board_advance if hasattr(frame, "board_advance") else None
            if _adv is not None and getattr(_adv, "text", None) == "选择主角":
                return frame, False
            if hasattr(frame, "halo_preview") and frame.halo_preview():
                return frame, False
        except Exception as _a1_exc:
            _a1_note("[A1-113]", _a1_exc)
            pass

        # §233 B 拖前全背包多重集快照（唯一对账基线）。
        before_snap = _bag_snapshot(frame)
        before = before_snap[2]
        if before < 2:
            return frame, False
        # §286 背包未知拦合成（用户批准）：快照有 unknown 件或
        # 预期两件不在快照名多重集，拖后 diff 必然 unknown、
        # 确认契约 consumed 恒假，合成真成功也会误暂停
        # （15:55 幸运星+量产型装甲实锤：7 件全 unknown、
        # before=3、点确认后 intent_contract_fail，截图合成
        # 其实已成）。未知进执行前暂停拿证据，不拖、不点确认；
        # 感知端补名（点读 identify）后恢复重判。
        _snap_names, _snap_unknown, _snap_total = before_snap
        if _snap_unknown > 0:
            # §364 未知先逐件点读补感知账再判暂停：spare 点集
            # 帧间闪烁时未知件可能没进过 inventory_kinds(game)
            # 的点读队列（19:38 斩首行动实锤：点集
            # 8 件、合成快照 11 件，未知件从未点读直接暂停）。
            # 点读是顶层意图（本栈无外层 intent mutex），
            # 认名后重取快照；仍未知才暂停，log 带槽位与
            # 模板最高分候选。决策层不给未知件例外。
            for _slot in _unknown_slot_details(frame):
                _pt = tuple(_slot["point"])
                _log("synthesize_unknown_identify", True,
                     point=list(_pt),
                     candidates=_slot["candidates"])
                _id_name, _id_kind = identify_item_at(
                    game, frame, _pt, state)
                # §370 点读认名必须登记坐标缓存，否则重拍快照
                # 模板不过门仍 unknown（21:12 斩首行动实锤）。
                _note_identify_cache(
                    _pt, _id_name, _id_kind, _snap_total)
                _log("synthesize_unknown_identify", bool(_id_name),
                     point=list(_pt), identified=_id_name,
                     kind=_id_kind)
                _fresh = _fresh_board_frame(game)
                if _fresh is not None:
                    frame = _fresh
            before_snap = _bag_snapshot(frame)
            before = before_snap[2]
            _snap_names, _snap_unknown, _snap_total = before_snap
        _names_missing = (
            names is not None and len(names) == 2 and any(
                _snap_names.get(n, 0) < list(names).count(n)
                for n in set(names)))
        if _snap_unknown > 0 or _names_missing:
            _unknown_slots = _unknown_slot_details(frame)
            _log("synthesize_inventory_unknown", False, names=names,
                 unknown=_snap_unknown, total=_snap_total,
                 snap_names=dict(_snap_names),
                 unknown_slots=_unknown_slots)
            from custom.core.pause import inspect_pause
            inspect_pause("synthesize_inventory_unknown", game=game,
                          names=names, unknown=_snap_unknown,
                          total=_snap_total,
                          unknown_slots=_unknown_slots)
            return frame, False
        expected_product = _recipe_output(names)

        def diff_of(f):
            return _synth_diff(before_snap, _bag_snapshot(f),
                               names, expected_product)

        def consumed(f):
            # §235 exact_unknown_product 同为契约成功（产物名
            # 未感知单独 log，不猜名登记）。
            return diff_of(f)["verdict"] in (
                "exact", "exact_unknown_product")

        # 拖前核对点位名（2026-11-28 6 连败）：名字对不上跳过本轮
        # 并记合成失败计数（名 None 记 unknown 区分）。
        if names is not None and len(names) == 2:
            # §333 点读已认名的件模板未必认得出（红/蓝钻
            # 02:58:12 read=[null,null] 实锤）：先查背包
            # 点位->名映射（含 identify 缓存），模板兜底。
            _inv_names = {tuple(pt): n for pt, n, _k
                          in inventory_kinds(frame)}
            _na = _inv_names.get(tuple(point_a)) or _refine_point(
                frame, (point_a[0], point_a[1] - INV_Y_OFFSET))[1]
            _nb = _inv_names.get(tuple(point_b)) or _refine_point(
                frame, (point_b[0], point_b[1] - INV_Y_OFFSET))[1]
            if _na is None or _nb is None or {_na, _nb} != {names[0], names[1]}:
                _log("synthesize", False, names=names,
                     read=[_na, _nb],
                     kind="unknown" if (_na is None or _nb is None)
                     else "mismatch")
                if fail_counts is not None:
                    note_bounded_failure(
                        fail_counts, tuple(sorted(names)),
                        SYNTH_FAIL_LIMIT, "synth_pair_exhausted",
                        game=game, names=names)
                note_bag_transition("synthesize_name_mismatch",
                                    uncertain=True)
                return frame, False

        src = (point_a[0] / 1920, point_a[1] / 1080)
        _drop = _synth_drop_point(point_b)
        dst = (_drop[0] / 1920, _drop[1] / 1080)

        def drag():
            delivered = auto.drag_mouse(src, dst, duration=1.5,
                                        end_pause=0.3, take_screenshot=False)
            if delivered is not False:
                auto.move_mouse((60 / 1920, 60 / 1080))
            return delivered

        def tap_point(point):
            game._dispatch_input(
                auto.click_element_with_pos,
                ((point[0], point[1]), (point[0], point[1])))

        def pause_diff(sensed, diff):
            """mismatch/unknown 双帧复核稳定后暂停定性。返 (frame, handled)。

            第二帧 verdict 变 exact/pending 则不暂停，交回主流程
            按新 verdict 处理（handled=False 时 diff 为第二帧读数）。"""
            fresh2 = _fresh_frame(game, 0.5)
            if fresh2 is not None:
                diff2 = diff_of(fresh2)
                if diff2["verdict"] != diff["verdict"]:
                    return fresh2, diff2, False
                sensed = fresh2
            reason = ("synth_recipe_mismatch"
                      if diff["verdict"] == "mismatch"
                      else "synth_diff_unknown")
            _log(reason, False, names=names,
                 expected_product=expected_product, **diff)
            from custom.core.pause import inspect_pause
            inspect_pause(reason, game=game, names=names,
                           expected_product=expected_product, **diff)
            note_bag_transition(reason, uncertain=True)
            _invalidate_identify_cache(point_a, point_b)
            return sensed, diff, True

        # 自愈：上一轮若残留确认框，先点感知 ✓ 完成它再继续。
        # 后置=通用 diff exact（removed2+added1+总数-1，不认预期对）。
        from custom.core.synth_dialog_page import dialog_points as _dp
        _pts = _dp(frame)
        leftover = _pts[0] if _pts is not None else None
        if leftover is not None:
            # §470 预览门：不一致/未知点 ✗ 取消，不盲点 ✓。
            _verdict, _read, _ = _synth_preview_gate(
                frame, names, expected_product)
            _log("synth_dialog_preview", _verdict == "confirm",
                 verdict=_verdict, names=names,
                 expected_product=expected_product, preview=_read,
                 via="leftover")
            if _verdict != "confirm":
                tap_point(_pts[1])
                _log("synthesize", False, via="leftover_preview_cancel",
                     names=names, verdict=_verdict, preview=_read,
                     shot=_save_fail_shot("synth_preview_cancel"))
                if names and len(names) == 2:
                    note_bounded_failure(
                        fail_counts if fail_counts is not None
                        else _PREVIEW_FAIL_COUNTS,
                        tuple(sorted(names)), SYNTH_FAIL_LIMIT,
                        "synth_preview_exhausted", game=game,
                        names=names, verdict=_verdict,
                        preview=_read,
                        expected_product=expected_product)
                note_bag_transition("synthesize_preview_cancel",
                                    uncertain=True)
                return frame, False
            def _leftover_sense():
                waited = game._wait(
                    lambda f: _synth_diff(
                        before_snap, _bag_snapshot(f))["verdict"]
                    in ("exact", "exact_unknown_product"), 3)
                sensed = waited if waited is not None else frame
                return sensed, _status(
                    sensed, before=before,
                    consumed=waited is not None,
                    diff=_synth_diff(before_snap,
                                     _bag_snapshot(sensed)),
                    dialog_gone=_dp(sensed) is None)

            _sensed, _after, _rc, _err = _run_coin_intent(
                "synthesize_confirm", "leftover",
                status=_status(frame, before=before,
                               point=list(leftover)),
                precondition=lambda s: s.get("point") is not None,
                act=lambda: tap_point(leftover),
                sense=_leftover_sense,
                postcondition=lambda b, a: _synth_confirm_effect(a),
                game=game,
                detail={"point": list(leftover), "before": before,
                        "names": names})
            waited = (_sensed if _err is None and (_after or {}).get(
                "consumed") is True else None)
            _log("synthesize", waited is not None, via="leftover",
                 before=before, names=names, verify="diff",
                 cache_cleared=waited is not None)
            if waited is not None:
                _invalidate_identify_cache(point_a, point_b)
            return (_sensed or frame), waited is not None

        # §179 拖拽意图：sense 等 exact diff 2s，未等到截帧分类。
        def _drag_sense():
            waited = game._wait(consumed, 2)
            if waited is not None:
                return waited, _status(waited, before=before,
                                       waited=True)
            captured = (game._capture()
                        if hasattr(game, "_capture") else frame)
            return captured, _status(captured, before=before,
                                     waited=False)

        _sensed, _after, _rc, _err = _run_coin_intent(
            "synthesize_drag", "drag",
            status=_status(frame, before=before, names=names),
            precondition=lambda s: (
                _page_in(s, (Page.BOARD,)) and s.get("before", 0) >= 2),
            act=lambda: game._dispatch_input(drag),
            sense=_drag_sense,
            postcondition=lambda b, a: a.get("frame") is not None,
            game=game,
            detail={"a": list(point_a), "b": list(point_b),
                    "drop": list(_drop),
                    "before": before, "names": names})
        frame = _sensed if _sensed is not None else frame
        diff = diff_of(frame)
        # §233b 顺序：弹窗开着时背包名大面积读不到（23:29:29
        # unknown_delta=15），diff unknown 不是合成异常——先过
        # 弹窗门确认，mismatch/unknown 暂停只在无弹窗时判。
        if diff["verdict"] in ("mismatch", "unknown") \
                and _dp(frame) is None:
            frame, diff, handled = pause_diff(frame, diff)
            if handled:
                return frame, False
        if diff["verdict"] in ("exact", "exact_unknown_product"):
            if diff["verdict"] == "exact_unknown_product":
                _log("synth_product_unknown", True, names=names,
                     expected_product=expected_product, **diff)
            # exact 后仍可能残留确认框：双锚定在场才点感知 ✓。
            _pts2 = _dp(frame)
            # §470 residual 亦过预览门：diff 已 exact，预览
            # 不一致/未知点 ✗ 清框，合成成功结论不变。
            _rverdict, _rread, _ = _synth_preview_gate(
                frame, names, expected_product)
            residual = (_pts2[0] if _rverdict == "confirm"
                        else _pts2[1]) if _pts2 is not None else None
            if residual is not None:
                _log("synth_dialog_preview",
                     _rverdict == "confirm", verdict=_rverdict,
                     names=names,
                     expected_product=expected_product,
                     preview=_rread, via="residual")
                def _residual_sense():
                    fresh3 = _fresh_frame(game, 0)
                    sensed = fresh3 if fresh3 is not None else frame
                    try:
                        gone = _dp(sensed) is None or consumed(sensed)
                    except Exception:
                        gone = False
                    return sensed, _status(sensed, dialog_gone=gone)

                _run_coin_intent(
                    "synthesize_confirm", "residual",
                    status=_status(frame, point=list(residual)),
                    precondition=lambda s: s.get("point") is not None,
                    act=lambda: tap_point(residual),
                    sense=_residual_sense,
                    postcondition=lambda b, a: (
                        a.get("dialog_gone") is True),
                    game=game,
                    detail={"point": list(residual), "names": names})
                _log("synthesize", True, via="direct+dialog",
                     before=before, names=names, verify="diff",
                     **diff, cache_cleared=True)
            else:
                _log("synthesize", True, via="direct", before=before,
                     names=names, verify="diff", **diff,
                     cache_cleared=True)
            _invalidate_identify_cache(point_a, point_b)
            _clear_preview_fail(names, fail_counts)
            return frame, True

        # pending/弹窗期 unknown：§233 C 弹窗门——双锚定判弹窗，
        # 无弹窗不点确认（mismatch/unknown 已在上方暂停）。
        _pts3 = _dp(frame)
        if _pts3 is None:
            if fail_counts is not None and names is not None and len(names) == 2:
                note_bounded_failure(
                    fail_counts, tuple(sorted(names)), SYNTH_FAIL_LIMIT,
                    "synth_pair_exhausted", game=game, names=names)
            _log("synthesize", False, before=before,
                 a=list(point_a), b=list(point_b), names=names,
                 via="no_dialog_no_diff", **diff,
                 shot=_save_fail_shot("synthesize_miss"),
                 cache_cleared=True)
            _invalidate_identify_cache(point_a, point_b)
            return frame, False

        confirm, cancel_point = _pts3
        via = "dialog"
        # §470 预览门（用户批准）：点 ✓ 前读弹窗材料/产物，
        # 一致才确认；mismatch/unknown 点 ✗ 取消，材料回
        # 背包，错配不真消耗。有界计数同对连续达限暂停。
        _verdict, _read, _ = _synth_preview_gate(
            frame, names, expected_product)
        _log("synth_dialog_preview", _verdict == "confirm",
             verdict=_verdict, names=names,
             expected_product=expected_product, preview=_read,
             confirm=list(confirm), cancel=list(cancel_point),
             a=list(point_a), b=list(point_b), via=via)
        if _verdict != "confirm":
            tap_point(cancel_point)
            _log("synthesize", False, via="preview_cancel",
                 before=before, a=list(point_a), b=list(point_b),
                 names=names, verdict=_verdict, preview=_read,
                 expected_product=expected_product,
                 shot=_save_fail_shot("synth_preview_cancel"),
                 cache_cleared=True)
            if names and len(names) == 2:
                note_bounded_failure(
                    fail_counts if fail_counts is not None
                    else _PREVIEW_FAIL_COUNTS,
                    tuple(sorted(names)), SYNTH_FAIL_LIMIT,
                    "synth_preview_exhausted", game=game,
                    names=names, verdict=_verdict, preview=_read,
                    expected_product=expected_product)
            note_bag_transition("synthesize_preview_cancel",
                                uncertain=True)
            _invalidate_identify_cache(point_a, point_b)
            return frame, False

        def _confirm_sense():
            waited = game._wait(consumed, 4)
            if waited is not None:
                return waited, _status(waited, before=before,
                                       consumed=True,
                                       diff=diff_of(waited),
                                       dialog_gone=_dp(waited) is None)
            captured = (game._capture()
                        if hasattr(game, "_capture") else frame)
            return captured, _status(captured, before=before,
                                     consumed=False,
                                     diff=diff_of(captured),
                                     dialog_gone=_dp(captured) is None)

        _sensed, _after, _rc, _err = _run_coin_intent(
            "synthesize_confirm", via,
            status=_status(frame, before=before,
                           point=list(confirm)),
            precondition=lambda s: s.get("point") is not None,
            act=lambda: tap_point(confirm),
            sense=_confirm_sense,
            postcondition=lambda b, a: _synth_confirm_effect(a),
            game=game,
            detail={"point": list(confirm), "via": via,
                    "before": before, "names": names})
        frame = _sensed if _sensed is not None else frame
        diff = (_after or {}).get("diff") or diff_of(frame)
        if _err is None and diff["verdict"] in (
                "exact", "exact_unknown_product"):
            if diff["verdict"] == "exact_unknown_product":
                _log("synth_product_unknown", True, names=names,
                     expected_product=expected_product, **diff)
            _log("synthesize", True, via=via, before=before,
                 a=list(point_a), b=list(point_b), names=names,
                 verify="diff", **diff, cache_cleared=True)
            _invalidate_identify_cache(point_a, point_b)
            _clear_preview_fail(names, fail_counts)
            return frame, True
        if diff["verdict"] in ("mismatch", "unknown"):
            frame, diff, handled = pause_diff(frame, diff)
            if handled:
                return frame, False
            if diff["verdict"] in ("exact",
                                   "exact_unknown_product"):
                if diff["verdict"] == "exact_unknown_product":
                    _log("synth_product_unknown", True, names=names,
                         expected_product=expected_product, **diff)
                _log("synthesize", True, via=via, before=before,
                     names=names, verify="diff", **diff,
                     cache_cleared=True)
                _invalidate_identify_cache(point_a, point_b)
                _clear_preview_fail(names, fail_counts)
                return frame, True
        # 点 ✓ 后仍 pending：弹窗仍双锚定在场才点感知 ✗ 关框。
        _pts4 = _dp(frame)
        if _pts4 is not None:
            cancel = _pts4[1]

            def _cancel_sense():
                fresh4 = _fresh_frame(game, 0)
                sensed = fresh4 if fresh4 is not None else frame
                return sensed, _status(sensed, point=list(cancel))

            _run_coin_intent(
                "synthesize_cancel", "cancel",
                status=_status(frame, point=list(cancel)),
                precondition=lambda s: s.get("point") is not None,
                act=lambda: tap_point(cancel),
                sense=_cancel_sense,
                postcondition=lambda b, a: a.get("frame") is not None,
                game=game,
                detail={"point": list(cancel), "names": names})
        if fail_counts is not None and names is not None and len(names) == 2:
            note_bounded_failure(
                fail_counts, tuple(sorted(names)), SYNTH_FAIL_LIMIT,
                "synth_pair_exhausted", game=game, names=names)
        _log("synthesize", False, before=before, a=list(point_a),
             b=list(point_b), names=names, via=via, **diff,
             shot=_save_fail_shot("synthesize_miss"),
             cache_cleared=True)
        _invalidate_identify_cache(point_a, point_b)
        return frame, False
    except Exception as exc:
        _log("synthesize", False, error=repr(exc)[:200],
             shot=_save_fail_shot("synthesize_error"))
        _invalidate_identify_cache(point_a, point_b)
        return frame, False


def use_projector_on(game, frame, slot):
    """拖员工投影仪到角色卡复制同名 1 星（币随复制）；以投影仪消耗确认。"""
    # §116 伙伴/SPECIAL 全豁免：投影仪不复制伙伴。
    if _exempt_name(slot):
        _log("projector_exempt_skip", True,
             slot=slot.zone + str(slot.index), name=slot.unit.name)
        return frame, False
    try:
        from tasks.weekly.currency_wars_ui import Page

        if frame.page != Page.BOARD or find_projector(frame) is None:
            return frame, False
        face = frame.slot_mark(slot.point)

        def available(f):
            point = find_projector(f)
            if (point is None or not f.slot_occupied(slot.point)
                    or not f.slot_portrait_matches(slot.point, face)):
                return None
            return (point, slot.point)

        def changed(f):
            return find_projector(f) is None

        frame = drag_action(game, frame, available, changed,
                            "投影仪使用未确认", seconds=8, attempts=2)
        ok = changed(frame)
        note_bag_transition("projector_ok" if ok else "projector_fail",
                            uncertain=not ok)
        shot = _save_fail_shot("projector_miss") if not ok else None
        _log("projector", ok, slot=slot.zone + str(slot.index),
             name=slot.unit.name if slot.unit else None,
             **({"shot": shot} if shot else {}))
        return frame, ok
    except Exception as exc:
        note_bag_transition("projector_error", uncertain=True)
        _log("projector", False, error=repr(exc)[:200],
             shot=_save_fail_shot("projector_error"))
        return frame, False


def strippable_equipment(frame, slot):
    """可剥装备数：card_equipment 读数（§520 持币扣减已删）。"""
    # §116 伙伴/SPECIAL 装备恒不可剥（佩佩携带装备特殊角色无法
    # 拆除）：可剥数恒 0，剥候选自动不算伙伴。
    if _exempt_name(slot):
        return 0
    eq = equipment_reading(frame.card_equipment(slot), slot)
    return max(0, eq)


def use_wrench_on(game, frame, slot):
    """拖拆装扳手到角色卡剥全部装备回背包（仿 hooks.swap_sustain_gear）。
    可剥数为 0 视为已剥完、返 True 不拖。"""
    # §116 伙伴/SPECIAL 全豁免：扳手永不拖向伙伴，返 True（无事
    # 可剥语义，调用方清记账推进，不记失败不暂停）。
    if _exempt_name(slot):
        _log("wrench_exempt_skip", True,
             slot=slot.zone + str(slot.index), name=slot.unit.name)
        return frame, True
    try:
        from tasks.weekly.currency_wars_ui import Page

        # 2026-11-27 扳手过期帧假失败：在过期 BOARD 帧上调用，
        # 实际屏幕已是补给选择页，positions 在新帧上拒拖、却记成失败。
        # 入口先取新帧验页，非 BOARD 静默返回（不记失败、不存截图）。
        # 2026-12-01 §四十二 D：入口重读加重（双帧确认 BOARD），未确认即静默返回。
        fresh = _fresh_board_frame(game)
        if fresh is None:
            return frame, False
        frame = fresh
        tool_origin = frame.disassembly_tool()
        if tool_origin is None:
            return frame, False
        _bag_before = _bag_count(frame)
        _dst_before = equipment_reading(frame.card_equipment(slot), slot)
        _strip_before = strippable_equipment(frame, slot)
        # §三十六：可剥数为 0（无装备）即视为已剥完，返 True
        # 不拖（调用方清记账、不再重复剥同一人）；无扳手工具才返 False。
        if strippable_equipment(frame, slot) == 0:
            return frame, True
        face = frame.slot_mark(slot.point)

        def positions(f):
            tool = f.disassembly_tool()
            if (tool is not None
                    and max(abs(a - b) for a, b in zip(tool, tool_origin)) <= 5
                    and f.slot_occupied(slot.point)
                    and f.slot_portrait_matches(slot.point, face)
                    and strippable_equipment(f, slot) > 0):
                return tool, slot.point
            return None

        def transferred(f):
            return (f.page == Page.BOARD
                    and f.slot_portrait_matches(slot.point, face)
                    and strippable_equipment(f, slot) == 0)

        frame = drag_action(game, frame, positions, transferred,
                            "拆装未确认", seconds=8, attempts=2,
                            retry_after=4, track_control=False)
        ok = transferred(frame)
        # §178 扳手成功=装备回背包增件+补位；失败不确定同理全清。
        note_bag_transition("wrench_ok" if ok else "wrench_fail",
                            uncertain=not ok)
        shot = _save_fail_shot("wrench_miss") if not ok else None
        _log("wrench", ok, slot=slot.zone + str(slot.index),
             name=slot.unit.name if slot.unit else None,
             **({"shot": shot} if shot else {}))
        if ok:
            _eq_transition(
                "wrench", slot, None,
                {"bag": _bag_before, "dst": _dst_before},
                {"bag": _bag_count(frame),
                 "dst": equipment_reading(
                     frame.card_equipment(slot), slot)},
                {"bag_delta": _strip_before,
                 "dst_delta": -_strip_before})
            _ledger = _equip_ledger()
            if _ledger is not None:
                from custom.core import equip_tracking as _et
                _et.apply_wrench(_ledger, _et.slot_key(slot))
        return frame, ok
    except Exception as exc:
        # §三十三：超时后复读可剥数（2026-11-29 实锤：12:51 两次扳手失败截图上
        # 目标格装备已是 0，`transferred` 因 page/肖像未满足而超时，并非装备
        # 没剥掉；§三十六：复读认可剥数）。复读为 0 即记
        # `wrench_already_stripped`（诊断，不算失败，返 True 让调用方
        # 清掉该人的 worn 记账、不再重复剥同一人）；仍 >0 才是真失败，
        # 记 wrench + slot/name + 截图。
        try:
            _fresh = _fresh_frame(game, 0)
            if _fresh is not None:
                frame = _fresh
            _eq = strippable_equipment(frame, slot)
        except Exception as _a1_exc:
            _a1_note("[A1-122]", _a1_exc)
            _eq = None
        _slot = slot.zone + str(slot.index)
        _name = slot.unit.name if slot.unit else None
        if _eq == 0:
            _log("wrench_already_stripped", True, slot=_slot, name=_name,
                 error=repr(exc)[:200])
            note_bag_transition("wrench_already_stripped")
            return frame, True
        note_bag_transition("wrench_error", uncertain=True)
        _log("wrench", False, slot=_slot, name=_name, error=repr(exc)[:200],
             shot=_save_fail_shot("wrench_error"))
        return frame, False


def _bench_portrait_matches(frame, point, face, *, name=None):
    """备战席肖像确认：§57 库单尺度 1.0 先行（name 已知且库里有时，
    只认期望角色，不认任意入库角色）；miss 再单尺度快路径、7 尺度兜底。

    与 sell_card 重建块同款尺度/阈值/裁图（0.70–1.0，≥0.70，
    模板 face[1:47, 6:54]，搜索区 (x-55, y-67, x+55, y+48)）：
    场上肖像比备战席大，单尺度在确认谓词上漏认
    （2026-12-01 04:17 move_drag_timeout 实锤：拖已落位，
    moved 8 秒×3 次始终没认出备战席的卡）。
    moved 每帧调用，不打 log（成败由调用方记）。
    """
    # §57：库优先。
    try:
        lib_score = _match_bench_portrait(frame, point, name)
        if lib_score is not None and lib_score >= BENCH_PORTRAIT_THRESHOLD:
            return True
    except Exception as _a1_exc:
        _a1_note("[A1-123]", _a1_exc)
        pass
    if frame.slot_portrait_matches(point, face):
        return True
    try:
        import cv2

        template = face[1:47, 6:54]
        if template.std() < 12:
            return False
        x, y = point
        area = frame.crop((x - 55, y - 67, x + 55, y + 48))
        for scale in (0.70, 0.75, 0.80, 0.85, 0.90, 0.95, 1.0):
            tpl = cv2.resize(template, None, fx=scale, fy=scale)
            if tpl.shape[0] > area.shape[0] or tpl.shape[1] > area.shape[1]:
                continue
            if float(cv2.matchTemplate(area, tpl,
                                       cv2.TM_CCOEFF_NORMED).max()) >= 0.70:
                return True
    except Exception as _a1_exc:
        _a1_note("[A1-124]", _a1_exc)
        pass
    return False


def _find_bench_card(frame, bench_slots, face, *, name=None, stars=None):
    """在备战席按肖像找回卡（sell_card 移卡循环用，§四十六抽出）：§57 库
    单尺度 1.0 先行（name 已知且库里有时）；认不出再单尺度肖像匹配；
    再 7 尺度模板匹配逐格重建（场上肖像比备战席大，单尺度漏认，
    2026-12-01 04:17 实锤；12×12 缩略对比已实测无效：同角色跨尺寸
    差 35，与不同角色 32–82 重叠，固定裁图取到的画面内容不同；改用上游
    deployed_copy 同款多尺度匹配）。返回 (hit, via, score, best)：best
    是最优（分，格），低于阈值 0.70 也返回（§四十九：找不到时凭
    best 判是“差一点就认出”还是“根本不在备战席”）；单尺度命中时
    best 为 None，模板太平且库无命中时 best 也为 None。找不到返回
    (None, None, None, best)。多尺度命中时记 sell_rebuild 诊断 log。
    库命中时 via="bench_lib"，score=库分数，best=(分数, slot)。"""
    hit = None
    hit_via = None
    hit_score = None
    best = None
    # §57：库先行（只认期望角色）：每格单尺度 1.0，命中即返；未命中也
    # 记下库最优分，供 best 诊断（§四十九）。
    lib_best = None
    if name:
        try:
            for s in bench_slots:
                try:
                    if not frame.slot_occupied(s.point):
                        continue
                    lib_score = _match_bench_portrait(frame, s.point, name)
                    if lib_score is None:
                        continue
                    if lib_best is None or lib_score > lib_best[0]:
                        lib_best = (lib_score, s)
                except Exception as _a1_exc:
                    _a1_note("[A1-125]", _a1_exc)
                    continue
        except Exception as _a1_exc:
            _a1_note("[A1-126]", _a1_exc)
            lib_best = None
        if lib_best is not None and lib_best[0] >= BENCH_PORTRAIT_THRESHOLD:
            return lib_best[1], "bench_lib", lib_best[0], lib_best
    for s in bench_slots:
        try:
            if (frame.slot_occupied(s.point)
                    and frame.slot_portrait_matches(s.point, face)):
                return s, "portrait", None, None
        except Exception as _a1_exc:
            _a1_note("[A1-127]", _a1_exc)
            continue
    try:
        import cv2

        # slot_portrait_score 同款子裁图与搜索区。
        template = face[1:47, 6:54]
        if template.std() >= 12:
            for s in bench_slots:
                try:
                    if not frame.slot_occupied(s.point):
                        continue
                    x, y = s.point
                    area = frame.crop(
                        (x - 55, y - 67, x + 55, y + 48))
                    score = 0.0
                    for scale in (0.70, 0.75, 0.80, 0.85,
                                  0.90, 0.95, 1.0):
                        tpl = cv2.resize(
                            template, None, fx=scale, fy=scale)
                        if (tpl.shape[0] > area.shape[0]
                                or tpl.shape[1] > area.shape[1]):
                            continue
                        cur = float(cv2.matchTemplate(
                            area, tpl,
                            cv2.TM_CCOEFF_NORMED).max())
                        score = max(score, cur)
                    if best is None or score > best[0]:
                        best = (score, s)
                except Exception as _a1_exc:
                    _a1_note("[A1-128]", _a1_exc)
                    continue
        # §57：库最优分（<0.70 才到这里）并入 best 诊断——与模板平不平
        # 无关，best 只表示“离认出最近的一次尝试”。
        if lib_best is not None and (best is None
                                     or lib_best[0] > best[0]):
            best = lib_best
        if best is not None and best[0] >= 0.70:
            hit, hit_via, hit_score = best[1], "multiscale", best[0]
    except Exception as _a1_exc:
        _a1_note("[A1-129]", _a1_exc)
        pass
    if hit is not None and hit_via == "multiscale":
        _log("sell_rebuild", True, via="multiscale",
             score=round(hit_score, 2) if hit_score is not None else None,
             name=name)
        # §57 (b)：多尺度命中且库里尚无该 key → 保存该格备战席肖像。
        # （_save_bench_portrait 内判重，同 key 已有直接跳过。）
        if name:
            _save_bench_portrait(
                name, _bench_portrait_crop(frame, hit.point),
                stars=stars, score=hit_score, source="multiscale")
    return hit, hit_via, hit_score, best


def sell_card(game, frame, board, slot, *, swap_partner=None):
    """出售角色（可带装备）：场上先拖回备战席，再开详情点出售。

    与上游 _sell_reserve 的区别：不拒绝带装备卡（卖 2 星猫时 3 件进阶
    全数回背包，freerun 实锤）；只做姓名一致性安全检查。

    swap_partner（§四十 Phase 1）：备战席搭档格。场上卡拖回备战席
    时备战席满（bench_full）且给了搭档时，用 swap_cover 把搭档换到
    该场上格、再从备战席卖（搭档须在备战席；场上搭档换上来目标卡仍
    在场上，无用）。一轮只 swap 一次；swap 失败即按原失败路径返
    False。None 时行为与今天完全一致。搭档合法性由调用方保证
    （策略 pick_swap_partner）。
    """
    # §116 伙伴/SPECIAL 全豁免 choke point：目标或 swap 搭档命中
    # 豁免集一律拒卖（候选层保护集已排除，此为兜底硬门）。
    for _s in (slot, swap_partner):
        if _s is not None and _exempt_name(_s):
            _log("sell_exempt_skip", True,
                 slot=_s.zone + str(_s.index), name=_s.unit.name)
            return frame, False
    # §532 残名/未知卡不进 sell 意图：入口硬门拒卖不契约失败
    try:
        from custom.core.unknown_gate import sellable_name as _sn532
        if slot is not None and slot.unit is not None \
                and not _sn532(slot.unit.name):
            _log("sell_residual_name_blocked", True,
                 slot=slot.zone + str(slot.index),
                 name=slot.unit.name,
                 stage=getattr(board, "stage", None))
            return frame, False
    except Exception:
        pass
    # §371 待验证部署落点不卖（单点门，见 helper 注释）。
    if _sell_pending_deferred(game, board, slot):
        return frame, False
    try:
        import tasks.weekly.currency_wars_ui as ui
        from tasks.weekly.currency_wars import BOARD_PAGES
        from tasks.weekly.currency_wars_ui import Page

        # 2026-12-01 §四十二 D：入口重读加重（双帧确认 BOARD），未确认即静默返回。
        fresh = _fresh_board_frame(game)
        if fresh is None:
            return frame, False
        frame = fresh
        target = slot
        # §101 入口肖像复核：bench 格全名打分（0.85/领先 0.15），
        # 不够记 sell_verify_low 并继续走详情页姓名复核，不在此
        # 拒卖；场上格无 bench 模板口径，拖回备战席后在
        # _open_detail 前复核（见下）。
        if slot.zone == "bench":
            _expected371 = slot.unit.name if slot.unit else None
            # §371 卖前新鲜感知复核：board 快照可能已过期
            # （21:43:52 实锤：coin 段先卖掉丹恒·饮月，
            # prepare SELL 段仍按旧 board 卖 bench8 空格，
            # _open_detail 尝试 0 次抛 ActionUnready）。
            # 新鲜帧确证空格/占格者已换人即记 log 返 False，
            # 调用方 attempted 后下轮重算意图；占用读数
            # 异常是 unknown 不是 absent，照旧走详情门。
            try:
                _occupied371 = frame.slot_occupied(slot.point)
            except Exception:
                _occupied371 = None
            if _occupied371 is False:
                _log("sell_target_gone", True,
                     stage=getattr(board, "stage", None),
                     slot=slot.zone + str(slot.index),
                     name=_expected371)
                return frame, False
            _verdict371 = _sell_verify_log(
                frame, slot.point, _expected371, "entry")
            if _occupied371 and _sell_target_stale(
                    _verdict371, _expected371):
                _log("sell_target_stale", True,
                     stage=getattr(board, "stage", None),
                     slot=slot.zone + str(slot.index),
                     name=_expected371,
                     top_name=_verdict371.get("top_name"),
                     top_score=_verdict371.get("top_score"),
                     score=_verdict371.get("score"))
                return frame, False
        # §四十 Phase 1：一轮只 swap 一次（bench_full 对换腾位）。
        swapped = False
        if slot.zone != "bench":
            # 2026-11-27 11:48 实锤：拖回备战席发 1 次即 ReceiptTimeout，
            # 卡已到备战席但 moved（只认预期的空备战格）没认出；且
            # drag_action 的 attempts=3 在此无效——首发后场上源格已空，
            # positions 返回 None，上游 _action 无法重定位再发。改在
            # sell_card 层重试 3 次：每轮取新帧，先按肖像在备战席逐格
            # 找回已落位的卡（直接续卖），找不到再重找当前空备战格
            # （以帧为准，不认过期 board 快照的 unit）重拖。
            face = frame.slot_mark(slot.point)
            target = None
            # §四十九：跨轮保留的诊断量——重查最优分（及其备战格）与最近
            # 一次拖前的棋盘帧；只在终端失败时落盘/记 log。
            bench_best = None
            bench_best_slot = None
            pre_drag_frame = None
            for _move_attempt in range(3):
                fresh = _fresh_board_frame(game)
                if fresh is None:
                    return frame, False
                frame = fresh
                bench_slots = [s for s in board.slots if s.zone == "bench"]
                # 卡是否已在备战席（上轮拖拽已落位但确认失败时）。
                hit, _, _, _best = _find_bench_card(
                    frame, bench_slots, face,
                    name=slot.unit.name if slot.unit else None,
                    stars=slot.unit.stars if slot.unit else None)
                if _best is not None:
                    bench_best, bench_best_slot = _best[0], _best[1].point
                if hit is not None:
                    target = hit
                    break
                # 重找当前空备战格（以帧为准）。
                empty_bench = None
                for s in bench_slots:
                    try:
                        if not frame.slot_occupied(s.point):
                            empty_bench = s
                            break
                    except Exception as _a1_exc:
                        _a1_note("[A1-130]", _a1_exc)
                        continue
                if empty_bench is None:
                    # §四十 Phase 1：备战席满且给了搭档时，对换腾位再卖
                    # （搭档须在备战席——对换后目标卡落备战席才能卖）。
                    # swap 前置检查全在 swap_cover 内（zone/双占/SPECIAL/
                    # 前场/页面/光环），此处不复写、不放宽；swap 失败
                    # （swap_cover 自带 ok:false + 截图并抛错）即按原
                    # 失败路径返 False，不再试第二次 swap。
                    if (swap_partner is not None and not swapped
                            and swap_partner.zone == "bench"):
                        try:
                            frame = swap_cover(game, frame, board,
                                               swap_partner, slot)
                        except Exception as _swap_exc:
                            _log("sell_swap", False,
                                 error=f"swap_cover:{repr(_swap_exc)[:120]}",
                                 name=slot.unit.name if slot.unit else None)
                            return frame, False
                        swapped = True
                        _log("sell_swap", True,
                             name=slot.unit.name if slot.unit else None,
                             partner=(swap_partner.unit.name
                                      if swap_partner.unit else None))
                        # 下一轮循环先按肖像在备战席找回已落位的目标卡
                        # （swap 后目标卡在搭档原备战格），直接续卖。
                        continue
                    _log("sell", False, error="bench_full",
                         name=slot.unit.name if slot.unit else None)
                    return frame, False
                # 源格须仍占着且肖像一致，否则本轮无法定位。
                # （2026-12-03 §四十五：lost 门加一次 fresh 重读确认——
                # 单帧读数可能误读（01:49 实锤：门判 lost 时实屏卡仍在
                # 场上），门判失败先取一帧新帧再判一次；仍失败才记 lost，
                # 判过则回下一轮（新帧重找空备战格、重走整轮）。
                # 2026-12-03 §四十六：重读确认时先在新帧上重搜一次备战席
                # （04:40:50 实锤：卡已落备战席但本轮重建漏认，门判源格
                # 已空是对的；新帧上找到直接续卖，不再判门）。）
                try:
                    if not (frame.slot_occupied(slot.point)
                            and frame.slot_portrait_matches(slot.point, face)):
                        _refreshed = _fresh_board_frame(game)
                        _rechecked = False
                        if _refreshed is not None:
                            frame = _refreshed
                            _rechecked = True
                            _re_hit, _, _, _re_best = _find_bench_card(
                                frame, bench_slots, face,
                                name=slot.unit.name if slot.unit else None,
                                stars=slot.unit.stars if slot.unit else None)
                            if _re_best is not None:
                                bench_best, bench_best_slot = (
                                    _re_best[0], _re_best[1].point)
                            if _re_hit is not None:
                                target = _re_hit
                                break
                        if (frame.slot_occupied(slot.point)
                                and frame.slot_portrait_matches(slot.point, face)):
                            _log("sell_gate_recheck", True,
                                 name=slot.unit.name if slot.unit else None)
                            continue
                        _shot, _shot_before = _save_sell_fail_pair(
                            pre_drag_frame)
                        _log("sell", False, error="move_to_bench_lost",
                             name=slot.unit.name if slot.unit else None,
                             rechecked=_rechecked,
                             src_zone=slot.zone,
                             src_point=slot.point,
                             bench_best=(round(bench_best, 2)
                                         if bench_best is not None else None),
                             bench_best_slot=bench_best_slot,
                             shot=_shot, shot_before=_shot_before)
                        return frame, False
                except Exception as _a1_exc:
                    _a1_note("[A1-132]", _a1_exc)
                    pass

                def positions(f, _slot=slot, _empty=empty_bench):
                    if (f.slot_occupied(_slot.point)
                            and f.slot_portrait_matches(_slot.point, face)
                            and not f.slot_occupied(_empty.point)):
                        return _slot.point, _empty.point
                    return None

                def moved(f, _empty=empty_bench):
                    return (f.slot_occupied(_empty.point)
                            and _bench_portrait_matches(
                                f, _empty.point, face,
                                name=slot.unit.name if slot.unit else None))

                # §四十九：拖前记下当前棋盘帧（仅内存引用，不写盘），终端
                # 失败时与失败截图成对落盘。
                pre_drag_frame = frame
                try:
                    frame = drag_action(game, frame, positions, moved,
                                        "场上卡拖回备战席未确认", seconds=8, attempts=3)
                except Exception as _drag_exc:
                    # 拖拽超时不直接炸掉重试循环：下轮先按肖像在备战席
                    # 找回已落位的卡（假超时），找不到再重找空位重拖。
                    # §四十九：只记源格与目标格（重试中途，不存截图）。
                    _log("sell", False, error=f"move_drag_timeout:{repr(_drag_exc)[:120]}",
                         name=slot.unit.name if slot.unit else None,
                         src_zone=slot.zone,
                         src_point=slot.point,
                         dst_point=empty_bench.point)
                    continue
                if moved(frame):
                    target = empty_bench
                    break
            if target is None:
                _shot, _shot_before = _save_sell_fail_pair(pre_drag_frame)
                _log("sell", False, error="move_to_bench_fail",
                     name=slot.unit.name if slot.unit else None,
                     src_zone=slot.zone,
                     src_point=slot.point,
                     bench_best=(round(bench_best, 2)
                                 if bench_best is not None else None),
                     bench_best_slot=bench_best_slot,
                     shot=_shot, shot_before=_shot_before)
                return frame, False
        # 卖的目标名以要卖的卡为准（target 可能是备战席重建找回的格，
        # 其 unit 来自过期快照、可能为空或不对；详情页姓名校验靠它兜底）。
        name = (slot.unit.name if slot.unit else None) or (
            target.unit.name if target.unit else None)
        # §57 (a)：详情开名前记下备战席格肖像候选（详情页姓名核对一致后
        # 才入库；frame 此时是开详情前的棋盘帧）。
        _bench_crop = _bench_portrait_crop(frame, target.point)
        _bench_stars = ((slot.unit.stars if slot.unit else None)
                        or (target.unit.stars if target.unit else None))
        # §101 _open_detail 前肖像复核（target 已在备战席；场上卡
        # 拖回后在此补入口复核）。不够记 sell_verify_low，点开
        # 详情复核姓名，详情名不符/None 才拒卖暂停（见下）。
        _portrait_verdict = _sell_verify_log(
            frame, target.point, name, "pre_detail")
        _bag_before = _bag_count(frame)
        _dst_before = equipment_reading(
            frame.card_equipment(target), target)
        # §233 D 卖前效果快照：被卖者名全集计数/备战角色数/金币/
        # 预期售价。备战角色数按卖前实态修正：备战卡=board 读数；
        # 场上卡拖回（或已在备战被找回）+1；swap 对换不变。
        _sell_before = {
            "name_count": sum(
                1 for _s in board.slots
                if _s.unit and _s.unit.name == name) if name else None,
            "bench_chars": sum(
                1 for _s in board.slots
                if _s.zone == "bench" and _s.unit) + (
                0 if (slot.zone == "bench" or swapped) else 1),
            "gold": (getattr(frame, "gold", None)
                     if getattr(frame, "gold", None) is not None
                     else getattr(board, "gold", None)),
            "price": _sell_price(name, _bench_stars),
        }

        # §179 sell 详情开/关意图：首开为中间步（后置=已感知，
        # 失败照原 0.8s 后重试一次），重试为终端步（后置=详情
        # 页原谓词）；关详情后置=回 BOARD_PAGES。契约失败先
        # pause 再走原软返回；act 抛错照原 except。
        def _open_detail_intent(base_frame, label, final):
            _holder = [base_frame]

            def _act():
                _holder[0] = game._open_detail(
                    base_frame, target, check_portrait=True)
                return _holder[0]

            def _sense():
                return _holder[0], _status(
                    _holder[0], name=name,
                    target_point=list(target.point))

            return _run_coin_intent(
                "sell_open_detail", label,
                status=_status(base_frame, name=name,
                               target_point=list(target.point)),
                precondition=lambda s: s.get("frame") is not None,
                act=_act, sense=_sense,
                postcondition=lambda b, a: (
                    a.get("page") in (Page.DETAIL, Page.PARTNER_DETAIL)
                    if final else a.get("frame") is not None),
                game=game,
                detail={"name": name,
                        "target_point": list(target.point)})

        def _close_detail_intent(detail_frame, label):
            _holder = [detail_frame]

            def _act():
                _holder[0] = game._close_detail(detail_frame)
                return _holder[0]

            def _sense():
                return _holder[0], _status(_holder[0], name=name)

            _sensed, _after, _rc, _err = _run_coin_intent(
                "sell_close_detail", label,
                status=_status(detail_frame, name=name),
                precondition=lambda s: s.get("frame") is not None,
                act=_act, sense=_sense,
                postcondition=lambda b, a: (
                    a.get("page") in BOARD_PAGES),
                game=game, detail={"name": name})
            return _sensed if _sensed is not None else detail_frame

        detail, _after, _rc, _err = _open_detail_intent(
            frame, "first", final=False)
        if detail.page != Page.DETAIL and detail.page != Page.PARTNER_DETAIL:
            # 2026-12-01（§四十二 C）：开详情失败后等 0.5–1 秒取新帧重试一次
            # （刚拖过去的卡落位动画未稳、肖像校验不过是常见原因），仍失败再记
            # detail_not_open。PARTNER_DETAIL 不重试（页类型不对，重试无用）。
            time.sleep(0.8)
            _retry = _fresh_frame(game, 0)
            if _retry is not None:
                try:
                    _sensed, _after, _rc, _err = _open_detail_intent(
                        _retry, "retry", final=True)
                    if _sensed is not None:
                        detail = _sensed
                except Exception as _a1_exc:
                    _a1_note("[A1-134]", _a1_exc)
                    pass
            if detail.page != Page.DETAIL and detail.page != Page.PARTNER_DETAIL:
                _log("sell", False, error="detail_not_open",
                     name=name, shot=_save_fail_shot("sell_detail_miss"))
                return detail, False
        if detail.page == Page.PARTNER_DETAIL:
            _log("sell", False, error="partner_detail",
                 name=name, shot=_save_fail_shot("sell_detail_miss"))
            return _close_detail_intent(detail, "partner"), False

        # §101 详情页姓名最终门 + §534 读名修复：首读不符先
        # 新帧重试一次；仍残名/读空/未知走 §531 详情证据融合
        # （名区 label/羁绊+站位+费用唯一交集，头像复核 verdict
        # 随 log）定全名，解析名与期望一致才过门。读到别的
        # 已知全名是真不符，融合不覆盖、照旧拒卖暂停；期望名
        # 本身缺失同样拒。log 透传 detail_name 实际原读数。
        def _read_detail_raw(_f):
            try:
                return _f.employee_name(local=True)
            except Exception as _a1_exc:
                _a1_note("[A1-135]", _a1_exc)
                return None

        _raw_first = _read_detail_raw(detail)
        _current = _raw_first
        _detail_source = "employee_name" if _current == name else None
        if name and _current != name:
            _fresh534 = _fresh_frame(game, 0.5)
            if _fresh534 is not None and _fresh534.page == Page.DETAIL:
                detail = _fresh534
                _current = _read_detail_raw(detail)
                if _current == name:
                    _detail_source = "employee_name_retry"
            if _current != name:
                try:
                    from custom.core.residual_name import (
                        resolve_detail_name as _resolve534)
                    _raw_fused, _resolved, _src = _resolve534(
                        detail, name)
                except Exception as _a1_exc:
                    _a1_note("[A1-534]", _a1_exc)
                    _raw_fused, _resolved, _src = _current, None, None
                if _resolved == name and _src != "employee_name":
                    _log("sell_detail_name_fused", True, name=name,
                         detail_name=_raw_fused,
                         detail_name_first=_raw_first,
                         resolved=_resolved, source=_src,
                         portrait_top=_portrait_verdict.get("top_name"),
                         portrait_score=_portrait_verdict.get("score"),
                         portrait_ok=_portrait_verdict.get("ok"))
                    _current = _resolved
                    _detail_source = _src
                else:
                    _current = _raw_fused
                    _detail_source = _src
        if not name or not _current or _current != name:
            _log("sell", False, error="detail_name_mismatch",
                 name=name, detail_name=_current,
                 detail_name_first=_raw_first,
                 detail_source=_detail_source,
                 shot=_save_fail_shot("sell_detail_name_mismatch"))
            from custom.core.pause import inspect_pause

            inspect_pause("sell_detail_name_mismatch", name=name,
                           detail_name=_current,
                           detail_name_first=_raw_first,
                           detail_source=_detail_source)
            return _close_detail_intent(detail, "name_mismatch"), False

        # §57 (a)：sell 闭包顺带记下详情页读到的名（入库核对用）。
        _detail_name = [_current]
        _fused_logged = [_detail_source not in (
            "employee_name", "employee_name_retry")]

        def sell(f):
            current = _read_detail_raw(f)
            # §534 内层复读同口径：残名/读空走证据融合，
            # 别的已知全名照旧拒卖（§101 不放宽）。
            if name and current != name:
                try:
                    from custom.core.residual_name import (
                        resolve_detail_name as _resolve534)
                    _raw_in, _resolved_in, _src_in = _resolve534(
                        f, name)
                except Exception:
                    _raw_in, _resolved_in, _src_in = current, None, None
                if _resolved_in == name:
                    if not _fused_logged[0]:
                        _fused_logged[0] = True
                        _log("sell_detail_name_fused", True,
                             name=name, detail_name=_raw_in,
                             resolved=_resolved_in, source=_src_in,
                             phase="sell_closure")
                    current = _resolved_in
            _detail_name[0] = current
            if not name or not current or current != name:
                return None
            point = ui.point(f.find("出售", area=ui.DETAIL_SELL))
            return (point,) if point is not None else None

        def cleared(f):
            # §233 D 轻量谓词：回 BOARD 页且（target 格空辅助腿，
            # 或金币腿成立）。聘用书左移补位时格位占用恒真，
            # 金币腿先认出卖成功（18:08:36 62+8=70）。
            if f.page not in BOARD_PAGES:
                return False
            if not f.slot_occupied(target.point):
                return True
            return _sell_evidence(
                _sell_before,
                {"name_count": None, "bench_chars": None,
                 "gold": getattr(f, "gold", None)}) == "gold_up"

        def tap(f, point, *, mark_sent):
            # §179：_tap 是下方出售意图 act（_action）内部的输入
            # 通道，不单独包意图——嵌套 run_intent 会撞互斥锁；
            # 整个 _action（locate 姓名复核+tap+cleared 等待）是
            # 一个意图的 act。
            return game._tap(f, point, mark_sent=mark_sent)

        if not sell(detail):
            _log("sell", False, error="sell_button_not_found",
                 name=name, shot=_save_fail_shot("sell_button_miss"))
            return _close_detail_intent(detail, "no_sell_button"), False
        # §57 (a)：详情页姓名与期望名一致 → 备战席肖像入库（可信源）。
        if name and _detail_name[0] and _detail_name[0] == name:
            _save_bench_portrait(name, _bench_crop, stars=_bench_stars,
                                 score=None, source="detail_name")
        # §179/§233 D 出售终端意图：act=_action 发出售点击；
        # _action 超时不直接炸外层——sense 阶段读盘对账三腿
        # （名计数减少/备战角色减1/金币增加），任一成立即成功；
        # 全不成立才契约失败暂停。ok 与后置同源读对账证据。
        _act_frame = [detail]
        _act_error = [None]
        _sell_ok = [False]
        _sell_leg = [None]

        def _sell_act():
            try:
                _act_frame[0] = game._action(
                    detail, sell, tap, cleared,
                    f"出售{name}后未确认卖出效果",
                    seconds=8, attempts=3)
            except Exception as _sell_exc:
                _act_error[0] = _sell_exc
                _fresh = _fresh_frame(game, 0)
                if _fresh is not None:
                    _act_frame[0] = _fresh
            return _act_frame[0]

        def _sell_sense():
            sensed = _act_frame[0]
            leg = None
            if cleared(sensed):
                leg = ("slot_empty"
                       if not sensed.slot_occupied(target.point)
                       else "gold_up")
            else:
                # 对账读盘：fresh 帧 + _read_board 核名/备战/金币。
                try:
                    _fresh = _fresh_frame(game, 0)
                    base = _fresh if _fresh is not None else sensed
                    if base.page in BOARD_PAGES:
                        _rframe, _rboard = game._read_board(base)
                        sensed = _rframe
                        _act_frame[0] = sensed
                        after = {
                            "name_count": sum(
                                1 for _s in _rboard.slots
                                if _s.unit and _s.unit.name == name)
                            if name else None,
                            "bench_chars": sum(
                                1 for _s in _rboard.slots
                                if _s.zone == "bench" and _s.unit),
                            "gold": (getattr(sensed, "gold", None)
                                     if getattr(sensed, "gold", None)
                                     is not None
                                     else getattr(_rboard, "gold", None)),
                        }
                        leg = _sell_evidence(_sell_before, after)
                        if leg is not None:
                            _log("sell_reconciled", True, name=name,
                                 leg=leg, before=_sell_before,
                                 after=after,
                                 act_error=repr(_act_error[0])[:120]
                                 if _act_error[0] else None)
                except Exception as _a1_exc:
                    _a1_note("[A1-139]", _a1_exc)
            _sell_leg[0] = leg
            _sell_ok[0] = leg is not None
            return sensed, _status(
                sensed, name=name, cleared=_sell_ok[0], leg=leg)

        _sensed, _after, _rc, _err = _run_coin_intent(
            "sell_card", name or "sell",
            status=_status(detail, name=name,
                           target_point=list(target.point)),
            precondition=lambda s: (
                s.get("page") == Page.DETAIL
                and sell(detail) is not None),
            act=_sell_act, sense=_sell_sense,
            postcondition=lambda b, a: a.get("cleared") is True,
            game=game,
            detail={"name": name,
                    "target_point": list(target.point)})
        frame = _sensed if _sensed is not None else detail
        ok = _sell_ok[0]
        # §178 卖出成功=装备回背包；失败=出售点击已发、可能已卖
        # 而谓词没认出。不确定同样全清。
        note_bag_transition("sell_ok" if ok else "sell_fail",
                            uncertain=not ok)
        shot = _save_fail_shot("sell_miss") if not ok else None
        _log("sell", ok, name=slot.unit.name if slot.unit else None,
             stars=slot.unit.stars if slot.unit else None,
             leg=_sell_leg[0],
             **({"shot": shot} if shot else {}))
        if ok:
            # §140 source(目标腾空 dst-件数)/dst(装备回背包+N)。
            _eq_transition(
                "sell", slot, None,
                {"bag": _bag_before, "dst": _dst_before},
                {"bag": _bag_count(frame), "dst": 0},
                {"bag_delta": _dst_before,
                 "dst_delta": -_dst_before})
            _ledger = _equip_ledger()
            if _ledger is not None:
                from custom.core import equip_tracking as _et
                _et.apply_sell(_ledger, _et.slot_key(slot))
                _et.apply_sell(_ledger, _et.slot_key(target))
        return frame, ok
    except Exception as exc:
        note_bag_transition("sell_error", uncertain=True)
        # §517 补对象名：contract fail 跳过卖出时 log 可定性
        _log("sell", False,
             name=slot.unit.name if slot and slot.unit else None,
             error=repr(exc)[:200],
             shot=_save_fail_shot("sell_error"))
        return frame, False


def sell_with_swap_cover(game, frame, board, slot, *, swap_partner=None):
    """卖场上卡（bench_full 时 swap 兜底，§四十 Phase 1）：先正常 sell_card；
    备战席满且给了 swap_partner 时，用 swap_cover 把搭档换到该场上格、
    再从备战席卖。swap_partner 为 None 时与 sell_card 完全一致。
    swap 只在 sell_card 内部的 bench_full 分支触发，调用点不必先调
    一次 plain sell_card 再调本函数（sell_card 的返回值 (frame, ok)
    区分不出 bench_full 与其他失败，两调写法会在非 bench_full 失败
    时也多跑一轮）。搭档合法性由调用方保证。
    返回 (frame, ok)。"""
    return sell_card(game, frame, board, slot, swap_partner=swap_partner)
