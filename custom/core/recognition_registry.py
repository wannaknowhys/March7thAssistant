"""§478 识别登记表单点更新（数据库化阶段 0）。

审计实锤：运行时生长路径只写模板+index、从不写
data/recognition_registry.json，登记靠人工对齐，于是
live 生长 19 件 sha 过期 + 109 件 staging 缺失。本模块
给所有生长路径一个单点入口：模板落盘后同轮更新登记
（sha/size/quality 现算、原子写），登记不再漂移。

路径口径：live 在 March7thAssistant 根下跑，资产在
custom/；staging 工具在 custom-staging 根下跑，资产在
./。base_dir() 按 custom/data 是否存在判定，调用方
也可显式传 root（测试用）。
"""
import hashlib
import json
import os
from pathlib import Path

# 洗白门（与 tools/recognition_scan.py 同口径）：正常星徽
# std>=47，能量洗白 std 9.5/white 0.698，间隔宽。
WASHED_STD = 25
WASHED_WHITE = 0.55


def base_dir(root=None):
    if root is not None:
        return Path(root)
    if Path("custom/data").is_dir():
        return Path("custom")
    return Path(".")


def registry_path(root=None):
    return base_dir(root) / "data" / "recognition_registry.json"


def quality_of(path):
    """{mean,std,white_frac,verdict,size} 或 None（读不到）。"""
    try:
        from PIL import Image
        import numpy as np
        img = Image.open(path).convert("L")
        a = np.asarray(img, dtype=float)
        mean, std = float(a.mean()), float(a.std())
        white = float((a > 240).mean())
        verdict = "washed" if std < WASHED_STD \
            and white > WASHED_WHITE else "ok"
        return {"mean": round(mean, 1), "std": round(std, 1),
                "white_frac": round(white, 3),
                "verdict": verdict, "size": list(img.size)}
    except Exception:
        return None


def is_washed_array(arr):
    """ndarray 裁图洗白判定（生长落盘前门，通道序无关）。"""
    try:
        import numpy as np
        a = np.asarray(arr, dtype=float)
        gray = a.mean(axis=2) if a.ndim == 3 else a
        return bool(gray.std() < WASHED_STD
                    and (gray > 240).mean() > WASHED_WHITE)
    except Exception:
        return False


def known_bonds(root=None):
    """已知羁绊名集（data/bonds.json bonds 键）；读不到返空集。

    星徽生长身份门：详情 OCR 文本以「星徽」结尾不等于
    羁绊名（「用于合成阵营星徽」垃圾模板实锤），不在
    已知集不生长。"""
    try:
        data = json.loads((base_dir(root) / "data" / "bonds.json")
                          .read_text(encoding="utf-8"))
        return set(data.get("bonds") or {})
    except Exception:
        return set()


def update_entry(name, kind, file, source, evidence,
                 status="confirmed", tag=None, root=None):
    """登记表单条 upsert，返 True/False（失败不抛，调用方 log）。

    匹配键：file 非空按 (kind,file)，否则 (kind,name,None)。
    sha/size/quality 按落盘文件现算；washed 且 status=
    confirmed 自动降 suspect（摘池口径不被生长绕过）。
    section/version 保留现值（节号由离线扫描维护）。"""
    try:
        base = base_dir(root)
        path = registry_path(root)
        reg = {"version": 1, "section": None, "entries": []}
        if path.exists():
            reg = json.loads(path.read_text(encoding="utf-8"))
        entries = reg.get("entries") or []
        p = base / file if file else None
        q = quality_of(p) if p is not None and p.exists() else None
        if q and q["verdict"] == "washed" and status == "confirmed":
            status = "suspect"
        entry = {
            "name": name, "kind": kind, "tag": tag, "file": file,
            "sha256": hashlib.sha256(p.read_bytes()).hexdigest()
            if p is not None and p.exists() else None,
            "size": q["size"] if q else None,
            "source": source, "evidence": evidence,
            "quality": q, "status": status,
        }

        def _same(e):
            if e.get("kind") != kind:
                return False
            if file:
                return e.get("file") == file
            return e.get("name") == name and not e.get("file")

        entries = [e for e in entries if not _same(e)]
        entries.append(entry)
        reg["entries"] = entries
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def remove_entry(kind, file, root=None):
    """删除 (kind,file) 登记条目（candidate 转正后清候选行）。"""
    try:
        path = registry_path(root)
        if not path.exists():
            return False
        reg = json.loads(path.read_text(encoding="utf-8"))
        entries = reg.get("entries") or []
        kept = [e for e in entries
                if not (e.get("kind") == kind
                        and e.get("file") == file)]
        if len(kept) == len(entries):
            return False
        reg["entries"] = kept
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        os.replace(tmp, path)
        return True
    except Exception:
        return False
