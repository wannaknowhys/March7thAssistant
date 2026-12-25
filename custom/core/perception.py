"""custom 感知层（R3 自 hooks 抽出）：面板解析 / 背包星徽扫描 / 冶金炉查找 / 标题重读。

纯 frame->数据（scan_emblems 的模板自动生长会写 PNG 模板文件，与抽取前一致）；
状态经参数传入（MatchState），不依赖 hooks 全局。
§101 第二块 unknown/absent 区分：非 BOARD 页返空 = absent；
BOARD 上读数异常 = unknown，记 perception_unknown log（消费点
none_pause fail-closed），不把 unknown 冒充 absent。
"""

import json
import re
import time
from pathlib import Path

import numpy as np


_KNOWN_TITLES = None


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



def _perc_log(action, ok, **detail):
    try:
        from custom.core import coin_actions as _ca
        _ca._log(action, ok, **detail)
    except Exception:
        pass  # log 通道保留（§100 丢失计数在 coin_log 侧）


def _known_env_titles():
    """已知投资环境标题集：env_titles.json（BWIKI 全表）∪ pending 羁绊邀请/概念股。

    进程内缓存一次；pending 只随任务完成收缩，缓存超集无害。
    """
    global _KNOWN_TITLES
    if _KNOWN_TITLES is None:
        known = set()
        try:
            data = json.loads(Path("custom/data/env_titles.json").read_text(encoding="utf-8"))
            known.update(data.get("titles", ()))
        except Exception as exc:
            _perc_log("perception_unknown", False, kind="unknown",
                      source="env_titles", error=repr(exc)[:160])
        try:
            from custom.core.data import pending_invites

            known.update(pending_invites())
        except Exception as exc:
            _perc_log("perception_unknown", False, kind="unknown",
                      source="pending_invites", error=repr(exc)[:160])
        _KNOWN_TITLES = known
    return _KNOWN_TITLES


def read_titles_with_retry(game, frame):
    """读投资环境标题；三标题须全部命中已知环境表才算读成功，否则按 2/4/8 秒退避重读。

    2026-11-21 改：原判据 any(titles) 会把入场动画期的 OCR 碎片（如 "V"）当成功，
    导致误判未命中 + 整组刷新被跳过。退避耗尽后退回原始标题，表外新环境不误杀；
    已知集为空（表文件缺失）时退化为「全非空」判据。
    """
    known = _known_env_titles()

    def ok(ts):
        if known:
            return len(ts) == 3 and all(t in known for t in ts)
        return all(ts)

    titles = frame.investment_titles()
    for wait_s in (2, 4, 8):
        if ok(titles):
            break
        new_frame = game._wait(lambda f: ok(f.investment_titles()), wait_s)
        if new_frame is None:
            break
        frame = new_frame
        titles = frame.investment_titles()
    return frame, titles


def parse_panel(frame, state):
    """解析左侧羁绊面板：每行羁绊名 + 阈值串，亮字最高值 = 已激活档位。

    链路最高档需求都是阈值本身，故「激活档 >= 需求」等价于「计数 >= 需求」。
    返回 {羁绊: 激活档}。非 BOARD 返 {} = absent；异常返 {} =
    unknown 并记 perception_unknown。
    """
    try:
        from tasks.weekly.currency_wars_ui import Page

        if frame.page != Page.BOARD:
            _perc_log("parse_panel", True, kind="absent",
                      page=str(getattr(frame, "page", None)))
            return {}
        labels = frame.texts((0, 150, 330, 950))
        bonds = {}
        try:
            bonds = json.loads(Path("custom/data/bonds.json").read_text(encoding="utf-8"))["bonds"]
        except Exception:
            pass
        panel = {}
        for lab in labels:
            # §212 幻月变体感知：标签「幻月游戏·愿力/经验/唱名」后缀
            # 即变体；只认三变体原文，读不到/异文不覆盖已有证据。
            if lab.text.startswith("幻月游戏·"):
                variant = lab.text.split("·", 1)[1].strip()
                if variant in ("愿力", "经验", "唱名"):
                    if getattr(state, "phantom_variant", None) != variant:
                        state.phantom_variant = variant
                        _perc_log("phantom_variant", True,
                                  variant=variant)
            name = lab.text.split("·")[0]
            if name not in bonds:
                continue
            thr = None
            for other in labels:
                if other is lab:
                    continue
                if 10 <= other.point[1] - lab.point[1] <= 50 and "/" in other.text:
                    thr = other
                    break
            if thr is None:
                continue
            thresholds = bonds[name].get("thresholds") or []
            expected = "/".join(str(t) for t in thresholds)
            text = thr.text
            center_x = thr.point[0]
            # 未达首档时面板显示「当前数/首档」，计数即分子
            m = re.fullmatch(r"(\d+)/(\d+)", text)
            if m and thresholds and int(m.group(2)) == thresholds[0] and text != expected:
                panel[name] = 0
                state.last_panel_counts[name] = int(m.group(1))
                continue
            # OCR 被遮挡只读到后缀时，按完整阈值串对齐（中心左移）
            if expected and expected.endswith(text) and text != expected:
                center_x = thr.point[0] - (len(expected) - len(text)) * 11 // 2
                text = expected
            n = len(text)
            best = None
            for char_w in (10, 11, 12, 13):
                w = char_w * n
                for dx in (-6, -3, 0, 3, 6):
                    x0 = int(center_x - w / 2) + dx
                    y0 = int(thr.point[1] - 11)
                    crop = frame.crop((x0, y0, x0 + w, y0 + 22))
                    gray = crop.mean(axis=2)
                    bright = []
                    for i, ch in enumerate(text):
                        if not ch.isdigit():
                            continue
                        seg = gray[:, int(i * w / n):int((i + 1) * w / n)]
                        bright.append((int(ch), bool(seg.size and float(seg.max()) > 180)))
                    # 激活档是前缀：亮在前、暗在后；违例越少越可信
                    seen_dim = False
                    violations = 0
                    activated = 0
                    for d, is_bright in bright:
                        if is_bright:
                            if seen_dim:
                                violations += 1
                            activated = max(activated, d)
                        else:
                            seen_dim = True
                    cand = (violations, -activated, activated)
                    if best is None or cand < best:
                        best = cand
            panel[name] = best[2] if best else 0
        if panel:
            state.last_panel.clear()
            state.last_panel.update(panel)
        return panel
    except Exception as exc:
        _perc_log("perception_unknown", False, kind="unknown",
                  source="parse_panel", error=repr(exc)[:160])
        return {}


FURNACE_TEMPLATE = Path("custom/assets/furnace.png")
TOOL_AREA = (1500, 90, 1910, 230)


def find_furnace(frame):
    """在右上工具区模板匹配冶金炉图标；模板缺失/未命中返回 None
    = absent（资源不在场），匹配异常 = unknown 记 log。"""
    if not FURNACE_TEMPLATE.exists():
        _perc_log("find_furnace", True, kind="absent",
                  reason="template_missing")
        return None
    try:
        import cv2

        template = cv2.imread(str(FURNACE_TEMPLATE))
        if template is None:
            return None
        template = template[:, :, ::-1]  # imread 为 BGR，frame 为 RGB
        area = frame.crop(TOOL_AREA)
        if area.shape[0] < template.shape[0] or area.shape[1] < template.shape[1]:
            return None
        result = cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED)
        _, score, _, loc = cv2.minMaxLoc(result)
        if score < 0.82:
            return None
        h, w = template.shape[:2]
        return (TOOL_AREA[0] + loc[0] + w // 2, TOOL_AREA[1] + loc[1] + h // 2)
    except Exception as exc:
        _perc_log("perception_unknown", False, kind="unknown",
                  source="find_furnace", error=repr(exc)[:160])
        return None


EMBLEM_TPL_DIR = Path("custom/assets/emblems")
_TPL_CACHE = None


def _suspect_emblems():
    """§353 登记表 suspect 星徽（洗白）摘出匹配池：漏认走
    unknown 点读闭环，不拿洗白图凑合匹配。登记表读不到
    记 log 并按无 suspect 处理（质量扫描会再报）。"""
    try:
        import json as _json
        reg = _json.loads((Path("custom/data")
                           / "recognition_registry.json")
                          .read_text(encoding="utf-8"))
        return {e["name"] for e in reg.get("entries", [])
                if e.get("kind") == "emblem"
                and e.get("status") == "suspect"}
    except Exception as exc:
        _perc_log("emblem_registry_unavailable", False,
                  error=repr(exc)[:160])
        return set()


def _emblem_templates():
    global _TPL_CACHE
    if _TPL_CACHE is None:
        import cv2

        _TPL_CACHE = {}
        suspect = _suspect_emblems()
        if EMBLEM_TPL_DIR.is_dir():
            for p in EMBLEM_TPL_DIR.glob("*.png"):
                if p.stem in suspect:
                    continue
                # cv2.imread 在 Windows 上读不了中文路径，走字节解码
                tpl = cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
                if tpl is not None:
                    _TPL_CACHE[p.stem] = cv2.resize(tpl, (48, 48))
    return _TPL_CACHE


def scan_emblems(frame, state):
    """扫描背包：未识别物品逐个与星徽模板库匹配。

    返回 (identified: {point: bond}, unknown_points: [point])。
    模板库随记账积累（custom/assets/emblems/<羁绊>.png）。
    """
    import cv2

    from tasks.weekly.currency_wars_ui import Page, equipment_name

    if frame.page != Page.BOARD:
        _perc_log("scan_emblems", True, kind="absent",
                  page=str(getattr(frame, "page", None)))
        return {}, []

    templates = _emblem_templates()
    identified = {}
    unknown = []
    known_equip = []
    # 主列 + 溢出列（物品超过六件时向左扩列，星徽常被挤到溢出列）
    points = list(frame.inventory_items()) + list(frame.spare_inventory_items())
    for point in points:
        x, y = point
        if equipment_name(frame.crop((x - 24, y - 24, x + 24, y + 24))) is not None:
            continue
        mark = frame.crop((x - 24, y - 24, x + 24, y + 24))[:, :, ::-1]
        best_bond, best_score = None, 0.0
        for bond, tpl in templates.items():
            res = cv2.matchTemplate(mark, tpl, cv2.TM_CCOEFF_NORMED)
            score = float(res.max())
            if score > best_score:
                best_bond, best_score = bond, score
        if best_bond and best_score >= 0.8:
            identified[point] = best_bond
        else:
            # §353 unknown 分 kind：装备模板池确知是装备的
            # 不算星徽未知（简易装备缺星徽模板拖 emblem_needed
            # 未知计数），只剩真未知进 unknown。
            equip_name = None
            try:
                from custom.core.coin_actions import (
                    _match_saved_template)
                wide = frame.crop((x - 30, y - 30, x + 30, y + 30))
                equip_name = _match_saved_template(
                    frame.crop((x - 24, y - 24, x + 24, y + 24)),
                    wide)
            except Exception:
                equip_name = None
            if equip_name:
                known_equip.append(point)
            else:
                unknown.append(point)
    # 模板自动生长：刚记账获得一枚无模板星徽时，背包里恰好多出一个
    # 未识别物品，则它就是该星徽，裁 48x48 存为模板。
    try:
        new_points = [p for p in unknown if p not in state.last_unknown_points]
        if state.pending_template and not state.last_unknown_points:
            pass  # 尚无基线扫描，先建基线，pending 保留到下一次扫描
        elif state.pending_template and len(new_points) == 1:
            # §478 生长门：羁绊名须已知、裁图不洗白，才落盘；
            # 否则不存坏图污染池（能量洗白/垃圾名实锤），
            # unknown 保留走点读闭环。落盘同轮写登记。
            from custom.core.recognition_registry import (
                is_washed_array, known_bonds, update_entry)
            x, y = new_points[0]
            mark = frame.crop((x - 24, y - 24, x + 24, y + 24))[:, :, ::-1]
            if state.pending_template not in known_bonds():
                _perc_log("emblem_template_grow_rejected", False,
                          bond=state.pending_template,
                          reason="unknown_bond")
            elif is_washed_array(mark):
                _perc_log("emblem_template_grow_rejected", False,
                          bond=state.pending_template,
                          reason="washed")
            else:
                EMBLEM_TPL_DIR.mkdir(parents=True, exist_ok=True)
                ok, buf = cv2.imencode(".png", mark)
                if ok:
                    (EMBLEM_TPL_DIR / f"{state.pending_template}.png").write_bytes(buf.tobytes())
                    _emblem_templates()[state.pending_template] = mark
                    identified[new_points[0]] = state.pending_template
                    unknown.remove(new_points[0])
                    if not update_entry(
                            state.pending_template, "emblem",
                            f"assets/emblems/{state.pending_template}.png",
                            "live_grow", "记账差分生长"):
                        _perc_log(
                            "recognition_registry_update_failed",
                            False, kind="emblem",
                            name=state.pending_template)
            state.pending_template = None
        elif state.pending_template and len(new_points) > 1:
            state.pending_template = None
        state.last_unknown_points = set(unknown)
    except Exception:
        pass
    state.last_scan["identified"] = {b: list(identified.values()).count(b) for b in set(identified.values())}
    state.last_scan["unknown"] = len(unknown)
    state.last_scan["unknown_equip"] = len(known_equip)
    return identified, unknown


# ---------------------------------------------------------------------------
# 步骤 1 统一感知入口（状态机重构，2026-11-29）
# ---------------------------------------------------------------------------

def _page_value(frame):
    """frame.page 的 value（与 hooks._page_name 同款；失败返回 None）。"""
    try:
        page = frame.page
        return getattr(page, "value", None) or str(page)
    except Exception:
        return None


def _unknown_state(ts, state):
    """感知失败时的 PerceivedState：page UNKNOWN、board None（原则 4：
    感知失败不许按旧状态继续；machine_log 里这轮 top 即 UNKNOWN）。"""
    return {
        "ts": ts,
        "page": "UNKNOWN",
        "board": None,
        "stage": None,
        "field": [],
        "used": None,
        "capacity": None,
        "bench": [],
        "gold": None,
        "level": None,
        "phase": getattr(state, "spend_phase", None) if state is not None else None,
        "equipment": {},
        "silver_wolf_chip": {"worn": None, "level": None,
                             "score": None, "slot": None},
    }


def perceive(game, frame, board, state):
    """统一感知入口：每调一次返回一份带时间戳的新 PerceivedState（dict，
    形状见 plan §3.4），不许跨轮复用、不许把缓存的旧状态当当前状态。

    - board：用调用方本轮已读的 board（_prepare 的 snapshot_board 刚读过，
      就是本轮的感知）；board 为 None 时才调 game._read_board(frame) 现读。
      _read_board 本身重（逐格开详情、可抛错），不在热路径上重复调。
      返回 dict 里的 "board" 是 presence flag（True/None），不是 board
      对象本身——machine_log 要 json.dumps，board 对象进不了 json；
      需要 board 的调用方继续用自己手里的 board 引用。
    - equipment：逐槽现读 frame.card_equipment（收进感知层；同时写回
      state._equip_counts 供 debug_history 用，读失败则不更新、不崩）。
      §185：bench diag 同步写 state._equip_diag（新鲜状态，形状
      {"bench:<idx>": diag}，供判定层签名谓词消费）；
      读失败清表不留陈旧 diag 冒充本轮证据。
    - 感知失败（截图/OCR/读盘异常）：返回 UNKNOWN 态（board None）。
    """
    ts = time.time()

    def _clear_equip_diag():
        # §185 本轮没读到装备 diag = 无新鲜证据，清陈旧表。
        if state is not None:
            state._equip_diag = {}

    try:
        if board is None:
            if game is None:
                _clear_equip_diag()
                return _unknown_state(ts, state)
            frame, board = game._read_board(frame)
            if board is None:
                _clear_equip_diag()
                return _unknown_state(ts, state)
        snap = {
            "ts": ts,
            "page": _page_value(frame),
            "board": True,
            "stage": getattr(board, "stage", None),
            "field": [],
            "used": getattr(board, "used", None),
            "capacity": getattr(board, "capacity", None),
            "bench": [],
            "gold": getattr(board, "gold", None),
            "level": getattr(board, "level", None),
            "phase": getattr(state, "spend_phase", None) if state is not None else None,
            "equipment": {},
            "silver_wolf_chip": {"worn": None, "level": None,
                                 "score": None, "slot": None},
        }
        try:
            snap["field"] = [s.unit.name for s in board.field if s.unit]
        except Exception as exc:
            snap["field"] = None  # unknown，非 absent 空场
            _perc_log("perception_unknown", False, kind="unknown",
                      source="perceive_field", error=repr(exc)[:160])
        try:
            snap["bench"] = [s.unit.name for s in board.slots
                             if s.zone == "bench" and s.unit]
        except Exception as exc:
            snap["bench"] = None
            _perc_log("perception_unknown", False, kind="unknown",
                      source="perceive_bench", error=repr(exc)[:160])
        # 装备数逐槽现读（收进感知层）。
        try:
            counts = {(s.zone, s.index): frame.card_equipment(s)
                      for s in board.slots if s.unit}
            if state is not None:
                state._equip_counts = counts
            snap["equipment"] = {"%s:%d" % (zone, idx): n
                                 for (zone, idx), n in counts.items()}
            # §139 备战装备新感知诊断（宽簇/跨度/中心偏移，bench 槽位
            # card_equipment 挂 frame；None 读数=遮挡未知，证据随行）。
            # §185 diag 不再只进 snap/log：同步写 state._equip_diag
            # 供判定层签名谓词消费（深拷贝内层防 frame 侧改写串扰；
            # 无 diag 写空表，不留上一轮陈旧签名）。
            diag = getattr(frame, "_bench_equip_diag", None)
            fresh_diag = {
                k: dict(v) if isinstance(v, dict) else v
                for k, v in diag.items()} if diag else {}
            if state is not None:
                state._equip_diag = fresh_diag
            snap["equipment_diag"] = fresh_diag or None
        except Exception as exc:
            _clear_equip_diag()
            snap["equipment"] = None  # unknown，非 absent 无装备
            _perc_log("perception_unknown", False, kind="unknown",
                      source="perceive_equipment",
                      error=repr(exc)[:160])
        # §217 芯片佩戴感知：图标三态对账记账等级（core/chip
        # 单点）；异常=unknown 不覆盖证据、不崩感知主链。
        try:
            from custom.core.chip import perceive_chip

            snap["silver_wolf_chip"] = perceive_chip(
                frame, board, state)
        except Exception as exc:
            if getattr(exc, "_m7a_paused", False):
                raise
            snap["silver_wolf_chip"] = {
                "worn": None,
                "level": getattr(state, "silver_wolf_chip_level",
                                 None) if state is not None else None,
                "score": None, "slot": None}
            _perc_log("perception_unknown", False, kind="unknown",
                      source="perceive_chip",
                      error=repr(exc)[:160])
        if snap["page"] is None:
            _clear_equip_diag()
            _perc_log("perception_unknown", False, kind="unknown",
                      source="perceive_page")
            return _unknown_state(ts, state)
        return snap
    except Exception as exc:
        from custom.core import coin_actions as _ca
        if getattr(exc, "_m7a_paused", False):
            raise
        _clear_equip_diag()
        _perc_log("perception_unknown", False, kind="unknown",
                  source="perceive", error=repr(exc)[:160])
        return _unknown_state(ts, state)
