"""§85 商店小头像库：人物数据库增长 + 模板匹配证据。

入库条件（调用方保证）：名字+报价+边框色三路一致通过，
避免头像自证循环。每角色限 MAX_SAMPLES 张。裁片为
shop_card_image (201x107) 缩到 100x53 存，匹配同尺寸
相关系数，阈值 0.70 且领先第二名 0.10（bench_lib 口径）。
大头像库沿用 §57 bench_portraits（详情页姓名确认入库）。
"""

import hashlib
import json
from pathlib import Path

SHOP_PORTRAIT_DIR = Path("custom/data/shop_portraits")
SHOP_PORTRAIT_INDEX = SHOP_PORTRAIT_DIR / "index.json"
MAX_SAMPLES = 3
MATCH_THRESHOLD = 0.70
MATCH_LEAD = 0.10
_SIZE = (100, 53)  # (w, h)
_CACHE = None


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


def _load():
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    lib = {}
    try:
        import cv2
        import numpy as np

        index = {}
        if SHOP_PORTRAIT_INDEX.exists():
            index = json.loads(
                SHOP_PORTRAIT_INDEX.read_text(encoding="utf-8"))
        for name, fnames in index.items():
            samples = []
            for fname in fnames:
                path = SHOP_PORTRAIT_DIR / fname
                if not path.exists():
                    continue
                tpl = cv2.imdecode(
                    np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
                if tpl is None:
                    continue
                samples.append(tpl[:, :, ::-1])  # BGR→RGB
            if samples:
                lib[name] = samples
    except Exception as exc:
        # §101 第二块：库加载失败不空库缓存续跑，pause 后 raise。
        from custom.core import coin_actions as _ca
        _hook_pause_raise("portrait_db_load_failed", exc)
    _CACHE = lib
    return lib


def library_state():
    lib = _load()
    return {"characters": len(lib),
            "samples": sum(len(v) for v in lib.values())}


def coverage(chars):
    """§90 覆盖率：全角色集 vs 库内样本（纯读）。"""
    lib = _load()
    counts = {name: len(lib.get(name, ())) for name in chars}
    covered = sorted(n for n, c in counts.items() if c > 0)
    missing = sorted(n for n, c in counts.items() if c == 0)
    return {"total": len(chars), "covered": covered, "missing": missing,
            "counts": counts,
            "samples": sum(counts.values())}


def _prep(crop):
    import cv2

    if crop is None or getattr(crop, "shape", (0, 0))[0] < 20:
        return None
    return cv2.resize(crop, _SIZE)


def match_detailed(crop):
    """返回 (name, score, second_score)；不套阈值，§88 高度 match 用。

    库空/读不到返回 (None, None, None)；第二名不存在时 second=-1。
    """
    lib = _load()
    if not lib:
        return None, None, None
    try:
        import cv2

        img = _prep(crop)
        if img is None:
            return None, None, None
        scored = []
        for name, samples in lib.items():
            if not samples:
                continue
            best = max(
                float(cv2.matchTemplate(img, s, cv2.TM_CCOEFF_NORMED).max())
                for s in samples if s.shape == img.shape)
            scored.append((best, name))
        scored.sort(reverse=True)
        top, name = scored[0]
        second = scored[1][0] if len(scored) > 1 else -1.0
        return name, round(top, 3), round(second, 3)
    except Exception:
        return None, None, None


def normalize_brightness(crop):
    """§297 亮度归一化：买不起卡整卡压暗（白露裁片亮度
    61 对模板 155，比值 0.40），右上图标不压暗方差占比
    暴涨拖低相关分。裁片均值拉到模板量级（140）再截断，
    实测白露 0.771→0.952。只在原始分将触发否决/票不足
    时由调用方触发，happy path 不算。"""
    import numpy as np

    img = _prep(crop)
    if img is None:
        return None
    mean = float(img.mean())
    if mean <= 1.0:
        return img
    scale = 140.0 / mean
    if scale <= 1.05:  # 本来就亮，归一化无意义原样返
        return img
    return np.clip(img.astype(np.float32) * scale, 0, 255).astype(
        np.uint8)


def match_detailed_normalized(crop):
    """亮度归一化后重匹配，返 (name, score, second) 同口径。"""
    img = normalize_brightness(crop)
    if img is None:
        return None, None, None
    return match_detailed(img)


def match(crop):
    """返回 (name, score) 或 (None, best_score)；库空弃权 (None, None)。"""
    name, top, second = match_detailed(crop)
    if name is None:
        return None, top
    if top >= MATCH_THRESHOLD and top - second >= MATCH_LEAD:
        return name, top
    return None, top


def _sim(cv2, a, b):
    if a.shape != b.shape:
        return -1.0
    return float(cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED).max())


def grow(name, crop, *, stage=None, source="live"):
    """入库一张样本；已满换冗余/低方差/错标 sanity 跳过。

    §90：已有样本时新图高度命中其他角色拒入（防错标污染）；
    满 MAX_SAMPLES 时新样本更能拉开最小距离才替换最冗余样本。
    §100：sanity 高度命中其他角色不拒入，记 suspect log 离线查。
    返回样本总数或 None。"""
    try:
        import cv2

        if not name:
            return None
        try:
            from custom.core.data import known_unit_names
            if name not in known_unit_names():
                return None  # §518 残名不入库
        except Exception:
            pass
        img = _prep(crop)
        if img is None or img.std() < 12:
            return None
        lib = _load()
        # §100 用户定：高度命中其他角色不禁止入库（新鸟老鸟等天然
        # 相似对会误拒），打 portrait_grow_suspect log 离线检查区分
        # 天然相似 vs 错标（tools/portrait_suspect_check.py）。
        hit, score, second = match_detailed(crop)
        if (hit and hit != name and score is not None
                and score >= 0.85 and score - (second or -1) >= 0.15):
            try:
                from custom.core import coin_actions
                coin_actions._log("portrait_grow_suspect", True,
                                  name=name, hit=hit, score=score,
                                  second=second, stage=stage,
                                  source=source)
            except Exception:
                pass
        samples = lib.setdefault(name, [])
        # 与已有样本太像不重复存。
        sims = [_sim(cv2, img, s) for s in samples]
        if sims and max(sims) > 0.97:
            return None
        replace_idx = None
        if len(samples) >= MAX_SAMPLES:
            # 现集合最小距离（最大两两相似）与换入后比较。
            def worst(pool):
                return max((_sim(cv2, pool[i], pool[j])
                            for i in range(len(pool))
                            for j in range(i + 1, len(pool))),
                           default=-1.0)
            cur = worst(samples)
            best_gain = None
            for i in range(len(samples)):
                cand = samples[:i] + samples[i + 1:] + [img]
                w = worst(cand)
                if w < cur and (best_gain is None or w < best_gain):
                    best_gain, replace_idx = w, i
            if replace_idx is None:
                return None
        SHOP_PORTRAIT_DIR.mkdir(parents=True, exist_ok=True)
        ok, buf = cv2.imencode(".png", img[:, :, ::-1])
        if not ok:
            return None
        index = {}
        if SHOP_PORTRAIT_INDEX.exists():
            index = json.loads(
                SHOP_PORTRAIT_INDEX.read_text(encoding="utf-8"))
        fnames = index.setdefault(name, [])
        if replace_idx is not None and replace_idx < len(fnames):
            fname = fnames[replace_idx]
            samples[replace_idx] = img
        else:
            fname = (hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]
                     + f"_{len(samples)}.png")
            fnames.append(fname)
            samples.append(img)
        (SHOP_PORTRAIT_DIR / fname).write_bytes(buf.tobytes())
        try:
            from custom.core.recognition_registry import update_entry
            update_entry(name, "portrait_shop",
                         f"data/shop_portraits/{fname}",
                         "live_grow", "三路一致生长")
        except Exception:
            pass
        SHOP_PORTRAIT_INDEX.write_text(
            json.dumps(index, ensure_ascii=False, indent=1),
            encoding="utf-8")
        try:
            from custom.core import coin_actions

            coin_actions._log("portrait_db_grow", True, kind="shop",
                              name=name, samples=len(samples), stage=stage,
                              source=source)
        except Exception:
            pass
        return len(samples)
    except Exception:
        return None
