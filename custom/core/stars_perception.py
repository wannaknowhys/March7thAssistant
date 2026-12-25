"""§124 星级感知 settle + 诊断（2026-12-15 用户批准五项）。

根因（front3 知更鸟 02:28 unknown_gate）：静态截图 glow/plain
恒读 3 星、余量大，失败帧是刚落位的动画帧——星标逐个弹出/
光晕合并时连通块合并超窗（null）或只亮一部分（1/2）。感知
交货不带 settle 证明，gate/deploy_verify 固定 2/4 秒盲等，
动画+读盘耗时超窗即误暂停；失败 log 无连通块证据，下次仍
分不清合并/sliver/部分亮起。

修法（不放宽 ROI/阈值）：
1. settle 判据替代盲等：星标 ROI 帧间差分判稳。校准（五张
   front3 截图两两差分）：星标 ROI 静态差恒 0.000，脸部 idle
   动画差 4–14——差分只看星标 ROI（与原生 card_stars 同
   ROI：x±39、front y+18..y+51 / 其余 y+30..y+51），阈值
   mean<=0.5 且 frac>10<=0.001。两帧间隔 0.6 秒，连续两帧
   差分达标且星级读数一致（有期望值时须等于期望）才算
   settle 交货；上限 8 秒。帧已稳但读数恒 null/恒错（连续
   3 个稳帧同读数）提前判 settled_wrong，不烧满预算——那是
   真感知失败，调用方照常 pause，诊断证据随行。
2. card_stars_diag：gold/blue 连通块 (area,w,h,cx,cy,kept)
   两口径（glow/plain）全记，口径逐字复刻原生 card_stars
   （半径/色地板/过滤窗），星级值本身仍以 frame.card_stars
   为准（glow→plain，§105），诊断只作证据不作判定。
5. pending 期望：gate 对部署 pending 目标格用期望星级作
   settle 成功判据（§123 同款），两套重读不互相截胡；
   deployment 入口未知只剩 pending 目标星级时放行给 verify
   （missing_only_pending_dst），其余未知照常 assert_known。
"""

import time

# settle 参数：采样间隔/预算/差分阈值（校准见模块 docstring）。
SETTLE_INTERVAL_S = 0.6
SETTLE_BUDGET_S = 8.0
SETTLE_DIFF_MEAN_MAX = 0.5
SETTLE_DIFF_FRAC_MAX = 0.001
# 帧稳但读数恒错的提前判负样本数（稳帧计数）。
SETTLED_WRONG_SAMPLES = 3


def star_roi_box(slot):
    """原生 card_stars glow 口径 ROI（currency_wars_ui.card_stars）。"""
    x, y = slot.point
    top = y + (18 if slot.zone == "front" else 30)
    return (x - 39, top, x + 39, y + 51)


def _components(mask):
    """连通块全量（含被过滤的）：[{area,w,h,cx,cy,kept}]。

    kept = 过原生过滤窗（21<=area<=140、5<=w<=20、5<=h<=18）。
    排序按 cx，cx/cy 保留一位小数（ROI 内坐标）。"""
    import numpy as np

    try:
        import cv2
        _, _, stats, centers = cv2.connectedComponentsWithStats(
            mask.astype(np.uint8))
        rows = [(w, h, area, cx, cy)
                for (_, _, w, h, area), (cx, cy)
                in zip(stats[1:], centers[1:])]
    except ImportError:
        rows = _components_numpy(mask)
    out = []
    for (w, h, area, cx, cy) in rows:
        out.append({
            "area": int(area), "w": int(w), "h": int(h),
            "cx": round(float(cx), 1), "cy": round(float(cy), 1),
            "kept": bool(21 <= area <= 140 and 5 <= w <= 20
                         and 5 <= h <= 18),
        })
    out.sort(key=lambda c: c["cx"])
    return out


def _components_numpy(mask):
    """cv2 缺失时纯 numpy 连通块（ROI 小，BFS 足够；live 有 cv2）。"""
    import numpy as np

    seen = np.zeros(mask.shape, dtype=bool)
    rows = []
    ys, xs = np.nonzero(mask)
    pts = set(zip(ys.tolist(), xs.tolist()))
    while pts:
        seed = pts.pop()
        stack, comp = [seed], [seed]
        seen[seed] = True
        while stack:
            y, x = stack.pop()
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    q = (y + dy, x + dx)
                    if q in pts:
                        pts.discard(q)
                        stack.append(q)
                        comp.append(q)
        arr = np.array(comp, dtype=float)
        rows.append((int(arr[:, 1].max() - arr[:, 1].min() + 1),
                     int(arr[:, 0].max() - arr[:, 0].min() + 1),
                     len(comp), float(arr[:, 1].mean()),
                     float(arr[:, 0].mean())))
    return rows


def card_stars_diag(frame, slot):
    """星级诊断证据：两口径 gold/blue 连通块 + 两口径读数。

    口径逐字复刻原生 card_stars：glow radius39/红地板232/
    绿地板183，plain radius34/223/171，blue 恒 b>228,g>202,
    b-r>35。读数调 frame.card_stars（权威），诊断不另判星级。
    任何一路抛错记 error 字段，不吞成空证据。"""
    diag = {"slot": "%s%s" % (slot.zone, slot.index)}
    x, y = slot.point
    top = y + (18 if slot.zone == "front" else 30)
    for mode, radius, red_floor, green_floor, glow in (
            ("glow", 39, 232, 183, True),
            ("plain", 34, 223, 171, False)):
        entry = {}
        try:
            img = frame.crop(
                (x - radius, top, x + radius, y + 51)).astype("int16")
            r, g, b = img.transpose(2, 0, 1)
            gold = (r > red_floor) & (g > green_floor) & (g - b > 17)
            blue = (b > 228) & (g > 202) & (b - r > 35)
            entry["gold"] = _components(gold)
            entry["blue"] = _components(blue)
        except Exception as exc:
            entry["error"] = repr(exc)[:200]
        try:
            entry["stars"] = frame.card_stars(
                slot, separate_glow=glow) if glow else \
                frame.card_stars(slot)
        except Exception as exc:
            entry["stars"] = None
            entry["stars_error"] = repr(exc)[:200]
        diag[mode] = entry
    return diag


def read_stars(frame, slot):
    """glow→plain 兜底读星（§105 口径，与 actions._read_stars 同）。"""
    try:
        stars = frame.card_stars(slot, separate_glow=True)
    except Exception:
        stars = None
    if stars is None:
        stars = frame.card_stars(slot)
    return stars


def _roi_diff(frame_a, frame_b, slot):
    """星标 ROI 帧间差分 (mean, frac>10)；取不到帧返 None。"""
    import numpy as np

    box = star_roi_box(slot)
    a = frame_a.crop(box).astype("int16")
    b = frame_b.crop(box).astype("int16")
    if a.shape != b.shape:
        return None
    d = np.abs(a - b)
    return float(d.mean()), float((d > 10).mean())


def settle_read_stars(game, slot, *, expect=None,
                      budget_s=SETTLE_BUDGET_S,
                      interval_s=SETTLE_INTERVAL_S,
                      sleep_fn=time.sleep, now_fn=time.monotonic,
                      observe_fn=None):
    """settle 后读星：动画帧不交货（§124 修法 1）。

    每 interval_s 取一帧（game._observe），星标 ROI 与上一帧
    差分达标 = 稳帧。成功：连续两个稳帧读数一致且非 None
    （expect 给定时须等于 expect）。帧稳但读数恒 null/恒错
    达 SETTLED_WRONG_SAMPLES 个稳帧 → settled_wrong 提前返。
    预算耗尽仍不稳 → timeout。observe 抛错记样本 error 继续，
    不静默耗尽（修法 4 同口径）。
    返回 {ok, stars, reason, samples:[{t,stars,diff_mean,
    diff_frac,error?}], diag（失败时最后一帧诊断）, frame}。
    frame 为最后一帧（调用方 fresh 读盘可用）。"""
    if observe_fn is None:
        observe_fn = game._observe
    start = now_fn()
    samples = []
    prev_frame = None
    stable_readings = []
    last_frame = None
    last_stars = None
    while True:
        elapsed = now_fn() - start
        try:
            frame = observe_fn()
            stars = read_stars(frame, slot)
            diff = (_roi_diff(prev_frame, frame, slot)
                    if prev_frame is not None else None)
            sample = {"t": round(elapsed, 2), "stars": stars,
                      "diff_mean": (round(diff[0], 3)
                                    if diff else None),
                      "diff_frac": (round(diff[1], 4)
                                    if diff else None)}
            prev_frame = frame
            last_frame, last_stars = frame, stars
            stable = diff is not None \
                and diff[0] <= SETTLE_DIFF_MEAN_MAX \
                and diff[1] <= SETTLE_DIFF_FRAC_MAX
            if stable:
                stable_readings.append(stars)
                if len(stable_readings) >= 2 \
                        and stable_readings[-1] == stable_readings[-2] \
                        and stars is not None \
                        and (expect is None or stars == expect):
                    samples.append(sample)
                    return {"ok": True, "stars": stars,
                            "reason": "settled", "samples": samples,
                            "frame": frame}
                if len(stable_readings) >= SETTLED_WRONG_SAMPLES \
                        and len(set(stable_readings
                                    [-SETTLED_WRONG_SAMPLES:])) == 1:
                    samples.append(sample)
                    return {"ok": False, "stars": stars,
                            "reason": "settled_wrong",
                            "samples": samples, "frame": frame,
                            "diag": card_stars_diag(frame, slot)}
            else:
                stable_readings = []
        except Exception as exc:
            sample = {"t": round(elapsed, 2), "stars": None,
                      "error": repr(exc)[:200]}
            stable_readings = []
            prev_frame = None
        samples.append(sample)
        if now_fn() - start >= budget_s:
            diag = (card_stars_diag(last_frame, slot)
                    if last_frame is not None else None)
            return {"ok": False, "stars": last_stars,
                    "reason": "timeout", "samples": samples,
                    "frame": last_frame, "diag": diag}
        sleep_fn(interval_s)


def pending_expect(game, miss):
    """gate 修法 5：miss 里有部署 pending 目标格星级未知时，
    返回 {(zone,index): 期望星级}，settle 以期望为成功判据。"""
    planner = getattr(game, "_deployment_planner", None)
    pending = getattr(planner, "pending", None) if planner else None
    if not pending or pending.get("stars") is None:
        return {}
    dst = tuple(pending["dst"])
    want = "%s%s" % dst
    for m in miss or ():
        if m.get("kind") == "stars" and m.get("slot") == want \
                and m.get("name") == pending.get("name"):
            return {dst: pending["stars"]}
    return {}


def missing_only_pending_dst(missing, pending):
    """deployment 入口修法 5：未知清单非空且全部是 pending
    目标格星级（名字对上）时 True——放行给 verify 的 settle
    重读/pause，不被 assert_known 先截胡。其余一律 False。"""
    if not missing or not pending:
        return False
    want = "%s%s" % tuple(pending["dst"])
    return all(m.get("kind") == "stars" and m.get("slot") == want
               and m.get("name") == pending.get("name")
               for m in missing)
