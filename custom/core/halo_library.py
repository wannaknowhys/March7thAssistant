"""§229 主角光环选项库：名字+效果+匹配条件，只记录
不决策。用户定（2026-12-17）：不刷新、找光环与人物
匹配的配对、有配对选这对、无配对暂停；名字和效果
记录在库，慢慢看确定偏序。本模块只做库的读/记出现
次数；匹配自动选暂不实施——卡面适配角色行是头像
小图、效果原文无 OCR 通道，匹配判定现在做不干净，
新选项仍首遇暂停、截图核实后人工入库效果原文。
"""

import json
from pathlib import Path

LIBRARY_PATH = (Path(__file__).resolve().parent.parent
                / "data" / "halo_options.json")
_CACHE = {"signature": None, "library": None}


def load_library(path=None):
    """签名缓存读库；缺失/损坏返 None（调用方不猜）。"""
    path = Path(path) if path is not None else LIBRARY_PATH
    try:
        stat = path.stat()
        signature = (str(path), stat.st_mtime_ns, stat.st_size)
        if _CACHE["signature"] == signature:
            return _CACHE["library"]
        library = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(library, dict) \
                or not isinstance(library.get("options"), dict):
            return None
        _CACHE.update(signature=signature, library=library)
        return library
    except Exception:
        return None


def known_names(path=None):
    library = load_library(path)
    return set(library["options"]) if library else set()


def record_seen(names, stage=None, path=None):
    """记一次出现：已知选项 occurrences+1；未知选项
    建 pending 条目（效果待截图核实后人工补），返回
    未知名单。写失败返 None 不抛（记录失败不挡暂停
    门本身，但调用方 log）。"""
    path = Path(path) if path is not None else LIBRARY_PATH
    try:
        library = json.loads(path.read_text(encoding="utf-8"))
        options = library.setdefault("options", {})
        unknown = []
        for name in names or []:
            name = str(name or "").strip()
            if not name:
                continue
            entry = options.get(name)
            if entry is None:
                options[name] = {
                    "effect": None, "tags": [],
                    "match_condition": None,
                    "adapted_characters": [],
                    "first_seen_stage": stage,
                    "occurrences": 1, "pending": True}
                unknown.append(name)
            else:
                entry["occurrences"] = \
                    int(entry.get("occurrences") or 0) + 1
        tmp = path.with_suffix(path.suffix + ".tmp229")
        tmp.write_text(json.dumps(library, ensure_ascii=False,
                                  sort_keys=True) + "\n",
                       encoding="utf-8")
        tmp.replace(path)
        _CACHE.update(signature=None, library=None)
        return unknown
    except Exception:
        return None
