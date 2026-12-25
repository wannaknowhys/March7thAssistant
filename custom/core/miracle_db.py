"""§94 神迹模板库：类证据（是不是神迹卡）+ 身份分积累。

§93 实测：异神迹互比 0.861–0.963，神迹 vs 角色卡 ≤0.157，
vs 武装箱（红卡非神迹）≤0.624——类判别阈值 ≥0.80 宽裕。
身份判别（哪张神迹）同卡 0.998 vs 异卡最高 0.963，1-p 口径
差约 18 倍；用户 2026-12-14 定：先积累跨局样本，log 分开记
同卡/异卡最高分，若同卡恒 >0.996、异卡恒 <0.97 再议 0.99
身份门。身份分只记 log 不作门。

入库：定性确认截图（首遇暂停经用户确认）与已知神迹 live
复现帧，裁片同 §85 口径 shop_card_image 缩 100×53，
每神迹限 MAX_SAMPLES 张，去重阈值拉高（>0.997）保留跨局
方差样本供身份门评估。
"""

import hashlib
import json
from pathlib import Path

MIRACLE_DIR = Path("custom/data/miracle_templates")
MIRACLE_INDEX = MIRACLE_DIR / "index.json"
MAX_SAMPLES = 3
CLASS_THRESHOLD = 0.80
_DEDUPE = 0.997
_SIZE = (100, 53)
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
        if MIRACLE_INDEX.exists():
            index = json.loads(MIRACLE_INDEX.read_text(encoding="utf-8"))
        for name, fnames in index.items():
            samples = []
            for fname in fnames:
                path = MIRACLE_DIR / fname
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
        _hook_pause_raise("miracle_db_load_failed", exc)
    _CACHE = lib
    return lib


def library_state():
    lib = _load()
    return {"miracles": len(lib),
            "samples": sum(len(v) for v in lib.values())}


def _prep(crop):
    import cv2

    if crop is None or getattr(crop, "shape", (0, 0))[0] < 20:
        return None
    return cv2.resize(crop, _SIZE)


def _sim(cv2, a, b):
    # 展平相关系数（§93 口径）：cv2 多通道 matchTemplate 分数
    # 系统性偏低（异神迹 0.456 vs 展平 0.861），不用。
    if a.shape != b.shape:
        return -1.0
    import numpy as np

    x = a.astype(float).ravel()
    y = b.astype(float).ravel()
    x = x - x.mean()
    y = y - y.mean()
    denom = float((x @ x) ** 0.5 * (y @ y) ** 0.5)
    return float(x @ y / denom) if denom else -1.0


def score(crop, name=None):
    """类证据与身份分。§106 三态：is_miracle_class True/False 只在
    真打过分时给出；库空/crop 读不到/无可比样本/异常 = None
    （无法判定），绝不冒充 False 反证——反证器瞎了不许自动通过。

    class_score=max 对任一神迹模板（类 tag 证据，§134 图片
    只定类）；same_score=对 name 模板最高分（name 无样本为
    None）；other_score=对其他神迹最高分；scores=逐名全表
    （§134 身份门 other 只算报价相容对手，须全表逐名算，
    top-other 摘要不够）。
    """
    out = {"class_score": None, "best": None, "best_score": None,
           "same_score": None, "other_name": None, "other_score": None,
           "scores": None, "is_miracle_class": None}
    lib = _load()
    if not lib:
        return out
    try:
        import cv2

        img = _prep(crop)
        if img is None:
            return out
        per_name = {}
        for mname, samples in lib.items():
            sims = [_sim(cv2, img, s) for s in samples
                    if s.shape == img.shape]
            if sims:
                per_name[mname] = max(sims)
        if not per_name:
            return out
        out["scores"] = {n: round(s, 3) for n, s in per_name.items()}
        ranked = sorted(per_name.items(), key=lambda kv: -kv[1])
        out["best"], out["best_score"] = ranked[0][0], round(ranked[0][1], 3)
        out["class_score"] = out["best_score"]
        out["is_miracle_class"] = ranked[0][1] >= CLASS_THRESHOLD
        if name is not None and name in per_name:
            out["same_score"] = round(per_name[name], 3)
        others = [(n, s) for n, s in ranked if n != name]
        if others:
            out["other_name"] = others[0][0]
            out["other_score"] = round(others[0][1], 3)
        return out
    except Exception:
        return out


def grow(name, crop, *, stage=None, source="live"):
    """入库一张定性确认/已知神迹复现样本；返回样本数或 None。"""
    try:
        import cv2

        if not name:
            return None
        img = _prep(crop)
        if img is None or img.std() < 12:
            return None
        lib = _load()
        samples = lib.setdefault(name, [])
        sims = [_sim(cv2, img, s) for s in samples]
        if sims and max(sims) > _DEDUPE:
            return None
        if len(samples) >= MAX_SAMPLES:
            return None
        MIRACLE_DIR.mkdir(parents=True, exist_ok=True)
        ok, buf = cv2.imencode(".png", img[:, :, ::-1])
        if not ok:
            return None
        index = {}
        if MIRACLE_INDEX.exists():
            index = json.loads(MIRACLE_INDEX.read_text(encoding="utf-8"))
        fnames = index.setdefault(name, [])
        fname = (hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]
                 + f"_{len(samples)}.png")
        fnames.append(fname)
        samples.append(img)
        (MIRACLE_DIR / fname).write_bytes(buf.tobytes())
        try:
            from custom.core.recognition_registry import update_entry
            update_entry(name, "miracle",
                         f"data/miracle_templates/{fname}",
                         "live_grow", "定性确认/已知复现生长")
        except Exception:
            pass
        MIRACLE_INDEX.write_text(
            json.dumps(index, ensure_ascii=False, indent=1),
            encoding="utf-8")
        try:
            from custom.core import coin_actions

            coin_actions._log("miracle_template_grow", True, name=name,
                              samples=len(samples), stage=stage,
                              source=source)
        except Exception:
            pass
        return len(samples)
    except Exception:
        return None
