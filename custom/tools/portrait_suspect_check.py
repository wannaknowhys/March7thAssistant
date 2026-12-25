"""§100 头像入库 suspect 离线检查（.98 venv python 跑）。

读 coin_log portrait_grow_suspect + 头像库两两相似，区分：
- 天然相似对：同基名变体（知更鸟/知更鸟·晴歌、砂金/砂金·戏浪、
  银狼/银狼LV.999 等，基名互为前缀或去·后缀同名）→ 预期高相似，
  不算错标。
- 疑似错标：非天然对高相似 / suspect log 命中非天然对 → 列出待查。
用法: python tools/portrait_suspect_check.py [coin_log路径]
"""
import json
import sys
from pathlib import Path


def base(name):
    return (name or "").split("·")[0].split("LV.")[0].strip()


def natural_pair(a, b):
    if a == b:
        return True
    ba, bb = base(a), base(b)
    return bool(ba and bb and (ba == bb or a.startswith(bb)
                               or b.startswith(ba)))


def main():
    log_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(
        "custom/data/coin_log.jsonl")
    suspects = []
    if log_path.exists():
        for line in log_path.read_text(encoding="utf-8",
                                       errors="ignore").splitlines():
            if "portrait_grow_suspect" not in line:
                continue
            try:
                suspects.append(json.loads(line))
            except Exception:
                pass
    print(f"suspect log: {len(suspects)} 条")
    for s in suspects:
        kind = "天然相似" if natural_pair(s.get("name"), s.get("hit")) \
            else "疑似错标"
        print(f"  [{kind}] 入库={s.get('name')} 命中={s.get('hit')} "
              f"score={s.get('score')} stage={s.get('stage')} "
              f"ts={s.get('ts')}")
    # 库内两两相似（非天然对高相似列出）
    try:
        from custom.core import portrait_db as pdb
        lib = pdb._load()
        import cv2
        names = sorted(lib)
        print(f"头像库: {len(names)} 角色")
        flagged = 0
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                best = max(
                    float(cv2.matchTemplate(x, y,
                                            cv2.TM_CCOEFF_NORMED).max())
                    for x in lib[a] for y in lib[b]
                    if x.shape == y.shape)
                if best >= 0.85:
                    kind = "天然相似" if natural_pair(a, b) else "疑似错标"
                    if kind == "疑似错标":
                        flagged += 1
                    print(f"  [{kind}] {a} vs {b} sim={best:.3f}")
        print(f"非天然高相似对: {flagged}")
    except Exception as exc:
        print(f"库内检查跳过: {exc!r}")


if __name__ == "__main__":
    main()
