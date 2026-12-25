"""§175 合成确认弹窗 UI 状态节点（合成下半段抽出）。

2026-12-15 18:00 首样本：1-9 备战合成确认框（轮滑鞋 +
折叠小刀 = 投影仪，✓/✗ 压住出战按钮）开着，页面判
UNKNOWN，18:00:23 unknown_page_detail_feature 暂停。合成
下半段确认处理其实早就存在——coin_actions.synthesize()
里的 leftover/residual 点 ✓ 自愈——但埋在 synthesize()
内部，前置双帧 BOARD 门 + 拖前名字核对之后：弹窗一在
页面判 UNKNOWN，顶层路由先暂停、prepare/gather 进不去，
synthesize() 根本不会被调用，下半段不可达。log 里无
synthesize 条目实锤（18:00 前后只有 inventory_kinds
absent + unknown 暂停）。

用户 2026-12-15 18:20 定：合成弹窗应该走合成的下半段
处理确认。口径（AST 递归展开，§169）：弹窗是模态子状态
节点，展开优先于页面节点——感知双锚定认出即展开确认
子节点，点 ✓ 后感知校验弹窗消失且落已知页，父节点
（备战/商店/未知）下一轮重新感知判定。

- 感知双锚定：✓ 模板 + ✗ 模板同时命中（SYNTH_DIALOG_AREA
  内 0.8，同 synthesize 口径）且几何成立（✓ 在 ✗ 右侧
  80–140px、纵差 ≤12px；18:00 现场图离线实测
  ✓(1807,707) 0.987 / ✗(1695,707) 0.983）。单锚不认，
  维持未知暂停，不放宽成「见 ✓ 就点」。
- UI status：UIState.synth_dialog 每轮 derive 填
  （confirm/cancel 点位 + stage；无弹窗 None）。弹窗是
  覆盖层不提升 page——底层备战/商店状态不丢。
- 动作只点感知给的 ✓ 点位（位置计划无身份复核，§133），
  _click_to 验弹窗消失 + 落已知页（attempts=2，点位每
  次由新鲜帧重导）；校验不过 play_step wrapper
  pause+raise，不盲点第二下、不点 ✗ 猜取消。
- synthesize() 入口先查弹窗：残留确认框直接走本节点
  确认（下半段），不再等拖前核对之后才自愈；其内部
  leftover/residual 两处同走 dialog_points 双锚定。
- 原生两处窄豁免（tasks/weekly/currency_wars.py，同
  §174）：_observe UNKNOWN streak/暂停前先双锚定认弹窗，
  认出返帧交 play_step；_tap 只在弹窗双锚定且点位恰为
  ✓ 锚点时放行 UNKNOWN 输入，其余仍拒。
"""

from custom.core import game_state as _gs

# §179 意图契约本地入口：status 前置（路由页/stage/来源门）→
# act 原调用无脑执行 → sense 返回帧 derive（无返回帧则 _observe，
# 或调用方 sense 闭包复用原等待/观察序列）→ postcondition 页/
# stage/效果（after 帧非空且页已知、或与 before 不同、或目标页；
# 不恒真）。签名/返回值/act 异常原样透传；前置/后置不符由
# run_intent log+pause+抛 IntentContractError（_m7a_paused）。
# 复合回调执行器（_choose/_play/_restart_match 等内含子意图）与
# 他文件执行器（execute_tap/drag_action/click_point）不在此包裹，
# 否则单意图互斥必冲突——见 §179 子任务3 报告清单。
def _intent_call(game, frame, kind, label, act, *, pages=None,
                 stage=None, target_pages=None, detail=None,
                 sense=None, precondition=None, postcondition=None,
                 sensed=None):
    from custom.core.contracts import (Intent, frame_status,
                                       run_intent, status_page)
    from custom.core.game_state import KNOWN_PAGE_NAMES
    box = {}

    def _result_frame(result):
        if (isinstance(result, tuple) and result
                and hasattr(result[0], "page")):
            return result[0]
        return result if hasattr(result, "page") else None

    def _act():
        box["result"] = act()
        return _result_frame(box["result"])

    def _sense():
        if sense is not None:
            sensed_frame = sense(box.get("result"))
        else:
            sensed_frame = _result_frame(box.get("result"))
            if sensed_frame is None:
                sensed_frame = game._observe()
        box["sensed_frame"] = sensed_frame
        if sensed is not None:
            sensed["frame"] = sensed_frame
        return sensed_frame, frame_status(game, sensed_frame)

    def _pre(status):
        if frame is None or status is None:
            return False
        if pages is not None and status_page(status) not in pages:
            return False
        if stage is not None:
            data = getattr(status, "data", None)
            st = getattr(data, "stage", None) if data is not None \
                else status.get("stage") \
                if isinstance(status, dict) else None
            if st is not None and st != stage:
                return False
        return precondition(status) if precondition is not None else True

    def _post(before, after):
        if box.get("sensed_frame") is None or after is None:
            return False
        page = status_page(after)
        if page is None:
            return False
        if postcondition is not None:
            return bool(postcondition(before, after))
        if target_pages is not None:
            return page in target_pages
        return (page in KNOWN_PAGE_NAMES
                or page != status_page(before))

    # §233c 弹窗是模态子节点，恒在父意图（match/prepare/coin）
    # act 内展开，须 nested=True，否则互斥门暂停死循环
    # （23:30:31 enter_with_recovery 内 synth_dialog 实锤）。
    run_intent(Intent(kind, label, precondition=_pre, act=_act,
                      sense=_sense, postcondition=_post,
                      detail=detail),
               frame_status(game, frame), game=game, nested=True)
    return box["result"]


# 几何门：✓✗ 同行、✓ 在右（现场 dx=112、dy=0）。
DX_MIN, DX_MAX, DY_MAX = 80, 140, 12


def dialog_points(frame):
    """双锚定读数 (confirm, cancel) 或 None（纯读不判定外）。"""
    if frame is None:
        return None
    try:
        from custom.core import coin_actions as _ca
        confirm = _ca._match_in_area(
            frame, _ca.SYNTH_CONFIRM_TEMPLATE,
            _ca.SYNTH_DIALOG_AREA, 0.8)
        if confirm is None:
            return None
        cancel = _ca._match_in_area(
            frame, _ca.SYNTH_CANCEL_TEMPLATE,
            _ca.SYNTH_DIALOG_AREA, 0.8)
        if cancel is None:
            return None
    except Exception:
        return None
    dx = confirm[0] - cancel[0]
    if not (DX_MIN <= dx <= DX_MAX):
        return None
    if abs(confirm[1] - cancel[1]) > DY_MAX:
        return None
    return (tuple(confirm), tuple(cancel))


def is_synth_dialog(frame):
    """双锚定识别：✓+✗ 同时命中且几何成立。"""
    return dialog_points(frame) is not None


def synth_dialog_status(frame):
    """UI status 子状态 dict 或 None（无弹窗帧）。"""
    points = dialog_points(frame)
    if points is None:
        return None
    return {"confirm": points[0], "cancel": points[1],
            "stage": getattr(frame, "stage", None)}


# §470 弹窗预览核对（用户 2026-12-22 批准）：弹窗版式
# [材料A] + [材料B] = [产物]，下方 ✗/✓。样本
# synth_dialog_preview_20261222-023232（装甲+装甲=很硬的甲，
# confirm(1807,476)）：三框中心相对 confirm 偏移如下，装备
# 模板池滑动多尺度（40/48/56）实测 A 0.961/B 0.943/
# 产物 0.958，领先第二名均 >0.44。认名门同 §345 不降：
# >=0.85 且领先 >=0.10，否则 unknown fail-closed 不确认。
PREVIEW_OFFSETS = {"material_a": (-189, -74),
                   "material_b": (-87, -74),
                   "product": (45, -74)}
PREVIEW_CROP = 96
PREVIEW_SCALES = (40, 48, 56)
# §476 预览专用模板变体：背包点读生长模板是中心放大裁图
# （反重力皮靴含星核猎手角标、靴填满画面），与弹窗产物
# 整图小图呈现不一致，实测 best 0.723 过不了 0.85 门
# （材料框同池 0.975/0.964 正常，配方表图鉴核对无误）。
# 变体只收人工核实过的弹窗裁图（原生尺寸，文件名=装备名），
# 与装备模板同池竞争、同一认名门，不放宽阈值。
from pathlib import Path as _Path

PREVIEW_TEMPLATE_DIR = (_Path(__file__).resolve().parent.parent
                        / "assets" / "preview_templates")
_PREVIEW_VARIANTS = None


def _preview_variants():
    """{name: tpl} 预览变体模板（懒加载，失败返 {}）。"""
    global _PREVIEW_VARIANTS
    if _PREVIEW_VARIANTS is not None:
        return _PREVIEW_VARIANTS
    variants = {}
    try:
        import cv2
        import numpy as np

        if PREVIEW_TEMPLATE_DIR.exists():
            for path in sorted(PREVIEW_TEMPLATE_DIR.glob("*.png")):
                tpl = cv2.imdecode(
                    np.fromfile(path, dtype=np.uint8),
                    cv2.IMREAD_COLOR)
                if tpl is None:
                    continue
                variants[path.stem] = tpl[:, :, ::-1]
    except Exception:
        variants = {}
    _PREVIEW_VARIANTS = variants
    return variants


def _preview_box_read(frame, center, templates):
    """单框模板认名：返 (name|None, best, second, best_name, via)。

    templates 为 {name: [(tpl, via), ...]}，同名多模板取最高分；
    每模板在 PREVIEW_SCALES 与原生尺寸上滑动匹配。"""
    import cv2

    x, y = center
    h = PREVIEW_CROP // 2
    crop = frame.crop((x - h, y - h, x + h, y + h))
    if crop is None or min(crop.shape[:2]) < 56:
        return None, 0.0, 0.0, None, None, None
    if crop.std(axis=(0, 1)).max() < 24:
        return None, 0.0, 0.0, None, None, None
    scores = []
    for name, tpls in templates.items():
        best_score, best_via = 0.0, None
        for tpl, via in tpls:
            native = tpl.shape[0]
            if tpl.shape[0] != tpl.shape[1] or native > PREVIEW_CROP:
                continue
            for s in set(PREVIEW_SCALES) | {native}:
                resized = (tpl if s == native else cv2.resize(
                    tpl, (s, s), interpolation=cv2.INTER_LINEAR))
                score = float(cv2.matchTemplate(
                    crop, resized, cv2.TM_CCOEFF_NORMED).max())
                if score > best_score:
                    best_score, best_via = score, via
        if best_via is not None:
            scores.append((best_score, name, best_via))
    if not scores:
        return None, 0.0, 0.0, None, None, None
    scores.sort(reverse=True)
    best, second = scores[0], (scores[1] if len(scores) > 1
                               else (0.0, None, None))
    name = (best[1] if best[0] >= 0.85
            and best[0] - second[0] >= 0.10 else None)
    return (name, round(best[0], 3), round(second[0], 3),
            best[1], best[2], second[1])


def preview_read(frame, points=None):
    """读弹窗预览三框。返 dict 或 None（无弹窗/感知失败）。

    每框 {name, score, second, best_name, center}；name 为
    过门认名，None=unknown 不猜。"""
    if points is None:
        points = dialog_points(frame)
    if points is None:
        return None
    try:
        from custom.core import coin_actions as _ca
        pool = {}
        for name, tpl in _ca._load_saved_templates().items():
            if tpl.shape[:2] == (40, 40):
                pool.setdefault(name, []).append(
                    (tpl, "equip_template"))
        for name, tpl in _preview_variants().items():
            pool.setdefault(name, []).append(
                (tpl, "preview_template"))
        if not pool:
            return None
        confirm = points[0]
        read = {}
        for key, (dx, dy) in PREVIEW_OFFSETS.items():
            center = (confirm[0] + dx, confirm[1] + dy)
            (name, score, second, best_name, via,
             second_name) = _preview_box_read(
                 frame, center, pool)
            read[key] = {"name": name, "score": score,
                         "second": second, "best_name": best_name,
                         "second_name": second_name,
                         "via": via, "center": list(center)}
        return read
    except Exception:
        return None


def preview_verdict(read, names, expected_product):
    """预览判定纯函数：confirm / mismatch / unknown。

    names 为预期材料对（2 件）；expected_product 可 None
    （配方未登记时材料对验明即确认，产物由游戏决定）。
    names 未知（残留弹窗无预期）一律 unknown：不盲点 ✓，
    取消后材料回背包由策略重判。任一框 unknown 且无实锤
    不一致时 unknown；已认名框与预期冲突即 mismatch。"""
    if read is None or not names or len(names) != 2:
        return "unknown"
    mats = [read["material_a"]["name"],
            read["material_b"]["name"]]
    product = read["product"]["name"]
    known_mats = [m for m in mats if m is not None]
    if known_mats:
        rest = list(names)
        for m in known_mats:
            if m in rest:
                rest.remove(m)
            else:
                return "mismatch"
    if (expected_product is not None and product is not None
            and product != expected_product):
        return "mismatch"
    if any(m is None for m in mats):
        return "unknown"
    if expected_product is not None and product is None:
        return "unknown"
    return "confirm"


# §478 预览 grow 自动化（阶段 1，用户批准）：材料双框
# 确知与预期一致、期望产物已知、产物框 best_name=期望
# 但未过认名门时，自动存产物框 56 裁图为 candidate
# 变体（assets/preview_templates/candidate/，不进匹配
# 池）；本次照旧 unknown 取消，不自证。下次同合成再
# 撞同一 unknown 时，先拿 candidate 对新帧产物框验：
# >=0.85 且领先第二名 >=0.10 才转正进变体池并重读
# 判定；不过门保留 candidate、照旧取消、有界计数
# 照常累积。不放宽 0.85/领先 0.10 门。
PREVIEW_VARIANT_SIZE = 56


def preview_grow_eligible(read, names, expected_product):
    """grow 资格纯判定：材料双框确知=预期、产物 best=
    期望但未过认名门（<0.85 或领先 <0.10）。
    §504 扩领先不足：2026-12-24 轮滑鞋+幸运星=
    追逐星辰产物 0.911、第二名 0.849 领先 0.062，
    同基座特权变体模板挤占领先差，旧口径不收
    candidate 致三连取消暂停死结。材料确知+配方
    期望是身份双证，candidate 下一帧独立验门
    （>=0.85 且领先 >=0.10）不自证，门不降。"""
    if read is None or not names or len(names) != 2 \
            or not expected_product:
        return False
    mats = [read["material_a"]["name"],
            read["material_b"]["name"]]
    if any(m is None for m in mats) \
            or sorted(mats) != sorted(names):
        return False
    product = read["product"]
    return (product["name"] is None
            and product["best_name"] == expected_product)


def _preview_candidate_path(product):
    return PREVIEW_TEMPLATE_DIR / "candidate" / f"{product}.png"


def _preview_registry_root():
    return PREVIEW_TEMPLATE_DIR.parent.parent


def _save_preview_candidate(frame, read, names, expected_product,
                            stage):
    import json as _json
    import time as _time

    import cv2

    center = read["product"]["center"]
    h = PREVIEW_VARIANT_SIZE // 2
    crop = frame.crop((center[0] - h, center[1] - h,
                       center[0] + h, center[1] + h))
    if crop is None or crop.shape[:2] != (PREVIEW_VARIANT_SIZE,
                                          PREVIEW_VARIANT_SIZE):
        return False
    if crop.std(axis=(0, 1)).max() < 24:
        return False
    path = _preview_candidate_path(expected_product)
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".png", crop[:, :, ::-1])
    if not ok:
        return False
    path.write_bytes(buf.tobytes())
    evidence = {
        "names": list(names), "expected_product": expected_product,
        "stage": stage, "score": read["product"]["score"],
        "second": read["product"]["second"],
        "via": read["product"]["via"],
        "ts": _time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    path.with_suffix(".json").write_text(
        _json.dumps(evidence, ensure_ascii=False, indent=1),
        encoding="utf-8")
    try:
        from custom.core.recognition_registry import update_entry
        update_entry(
            expected_product, "equip_preview",
            f"assets/preview_templates/candidate/{expected_product}.png",
            "live_dialog_candidate",
            f"预览grow候选 材料{names} best分{evidence['score']}",
            status="candidate", root=_preview_registry_root())
    except Exception:
        pass
    _log("synth_preview_candidate_saved", True, stage=stage,
         names=names, expected_product=expected_product,
         score=evidence["score"], second=evidence["second"])
    return True


def _try_promote_preview_candidate(frame, read, names,
                                   expected_product, stage):
    """candidate 对新帧产物框验门；过门转正返 True。"""
    import cv2
    import numpy as np

    path = _preview_candidate_path(expected_product)
    tpl = cv2.imdecode(np.fromfile(path, dtype=np.uint8),
                       cv2.IMREAD_COLOR)
    if tpl is None:
        return False
    tpl = tpl[:, :, ::-1]
    center = read["product"]["center"]
    h = PREVIEW_CROP // 2
    crop = frame.crop((center[0] - h, center[1] - h,
                       center[0] + h, center[1] + h))
    if crop is None or min(crop.shape[:2]) < 56:
        return False
    native = tpl.shape[0]
    cand_score = 0.0
    for s in set(PREVIEW_SCALES) | {native}:
        resized = tpl if s == native else cv2.resize(
            tpl, (s, s), interpolation=cv2.INTER_LINEAR)
        cand_score = max(cand_score, float(cv2.matchTemplate(
            crop, resized, cv2.TM_CCOEFF_NORMED).max()))
    second = read["product"]["second"]
    if cand_score < 0.85 or cand_score - second < 0.10:
        _log("synth_preview_candidate_miss", False, stage=stage,
             names=names, expected_product=expected_product,
             candidate_score=round(cand_score, 3), second=second)
        return False
    dest = PREVIEW_TEMPLATE_DIR / f"{expected_product}.png"
    if dest.exists():
        # 已有 confirmed 变体不覆写；candidate 冗余清掉。
        path.unlink(missing_ok=True)
        path.with_suffix(".json").unlink(missing_ok=True)
        return False
    path.replace(dest)
    path.with_suffix(".json").unlink(missing_ok=True)
    global _PREVIEW_VARIANTS
    if _PREVIEW_VARIANTS is not None:
        _PREVIEW_VARIANTS[expected_product] = tpl
    try:
        from custom.core.recognition_registry import (
            remove_entry, update_entry)
        remove_entry(
            "equip_preview",
            f"assets/preview_templates/candidate/{expected_product}.png",
            root=_preview_registry_root())
        update_entry(
            expected_product, "equip_preview",
            f"assets/preview_templates/{expected_product}.png",
            "live_dialog_verified",
            f"预览grow candidate下次同合成命中{cand_score:.3f}转正",
            root=_preview_registry_root())
    except Exception:
        pass
    _log("synth_preview_candidate_promoted", True, stage=stage,
         names=names, expected_product=expected_product,
         candidate_score=round(cand_score, 3), second=second)
    return True


def preview_grow_step(frame, points, read, names, expected_product,
                      stage=None):
    """预览判定+grow 单点：返 (read, verdict, action)。

    action: None / candidate_saved / promoted /
    candidate_miss。candidate_saved 时 verdict 仍 unknown
    （不自证）；promoted 时已重读 read/verdict。"""
    verdict = preview_verdict(read, names, expected_product)
    if verdict != "unknown" or not preview_grow_eligible(
            read, names, expected_product):
        return read, verdict, None
    try:
        if _preview_candidate_path(expected_product).exists():
            if _try_promote_preview_candidate(
                    frame, read, names, expected_product, stage):
                read = preview_read(frame, points)
                return read, preview_verdict(
                    read, names, expected_product), "promoted"
            return read, verdict, "candidate_miss"
        if _save_preview_candidate(
                frame, read, names, expected_product, stage):
            return read, verdict, "candidate_saved"
    except Exception as exc:
        _log("synth_preview_grow_error", False, stage=stage,
             names=names, expected_product=expected_product,
             error=repr(exc)[:160])
    return read, verdict, None


def _log(action, ok, **detail):
    try:
        from custom.core.coin_actions import _log as _coin_log
        _coin_log(action, ok, **detail)
    except Exception:
        pass


def handle_synth_dialog(game, frame, hist_fn=None, names=None,
                        expected_product=None, verdict_out=None):
    """合成下半段：§470 先核预览，confirm 才点 ✓，mismatch/
    unknown 点 ✗ 取消（材料回背包），验弹窗消失落已知页。
    verdict_out 可选 dict，回填 verdict/read 供调用方记账。"""
    points = dialog_points(frame)
    if points is None:
        raise ValueError("synth_dialog_not_present")
    stage = getattr(frame, "stage", None)
    read = preview_read(frame, points)
    read, verdict, grow_action = preview_grow_step(
        frame, points, read, names, expected_product, stage=stage)
    if verdict_out is not None:
        verdict_out["verdict"] = verdict
        verdict_out["read"] = read
        verdict_out["grow_action"] = grow_action
    _log("synth_dialog_preview", verdict == "confirm",
         stage=stage, verdict=verdict, names=names,
         expected_product=expected_product, preview=read,
         grow_action=grow_action,
         confirm=list(points[0]), cancel=list(points[1]))
    _log("synth_dialog_confirm" if verdict == "confirm"
         else "synth_dialog_cancel", True, stage=stage,
         verdict=verdict,
         confirm=list(points[0]), cancel=list(points[1]))
    if hist_fn is not None:
        try:
            hist_fn("synth_dialog", stage=stage)
        except Exception:
            pass

    def confirmed(f):
        if is_synth_dialog(f):
            return False
        page = getattr(f, "page", None)
        name = page if isinstance(page, str) else getattr(
            page, "value", None)
        return name in _gs.KNOWN_PAGE_NAMES

    def point(f):
        pts = dialog_points(f)
        if pts is None:
            return None
        return pts[0] if verdict == "confirm" else pts[1]

    frame = _intent_call(
        game, frame, "synth_dialog",
        "confirm" if verdict == "confirm" else "cancel",
        lambda: game._click_to(frame, point, confirmed,
                               "合成弹窗处理后未消失或未落已知页",
                               seconds=16, attempts=2),
        stage=stage,
        precondition=lambda s: getattr(
            getattr(s, "ui", None), "synth_dialog", None) is not None,
        target_pages=_gs.KNOWN_PAGE_NAMES,
        detail={"stage": stage, "verdict": verdict})
    _log("synth_dialog_confirmed" if verdict == "confirm"
         else "synth_dialog_cancelled", True,
         stage=getattr(frame, "stage", None), verdict=verdict)
    if verdict == "confirm":
        # §22：合成已完成，两点物品已消耗，识别缓存全清
        # （弹窗来源点位未知，只清两点不够）。
        try:
            from custom.core import coin_actions as _ca
            _ca.clear_identify_cache()
        except Exception:
            pass
    return frame
