"""§90 freerun 头像回填工具（.98 仓库根运行，幂等可重跑）。

通路：①用户定性暂停截图按确认名入库（边框 sanity）；
②equip_fail_shots 全部截图离线重解析（module.ocr + Frame.offers
与 live 同口径），名字∈角色集∧报价==图鉴价∧边框==基础费用∧
无 conflict 的栏位 grow。防自证：入库证据不含头像路。
写 custom/data/portrait_coverage.json 并打印覆盖率/缺样本。
用法：.venv\\Scripts\\python.exe custom\\tools\\portrait_backfill.py
"""
import json
import sys
from pathlib import Path

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT))

# 用户定性（最高证据）：(截图文件名, 栏位) -> 确认名
CONFIRMED = {
    ("cat_miracle_seen_20261214-140927.png", 2): "银狼LV.999",
    ("cat_miracle_seen_20261214-140146.png", 2): "银狼LV.999",
    ("cat_miracle_seen_20261214-131830.png", 1): "白露",
    ("cat_miracle_seen_20261214-140553.png", 4): "飞霄",
}
SHOTS = ROOT / "custom/data/equip_fail_shots"
EXTRA_SHOTS = ROOT / "custom/data/temp/local_shots"


def main():
    from PIL import Image
    from module.ocr import ocr
    from tasks.weekly import currency_wars_ui as ui
    from custom.core import portrait_db as pdb

    chars = json.loads(
        (ROOT / "custom/data/characters.json").read_text(
            encoding="utf-8"))["characters"]
    before = pdb.coverage(chars)
    print(f"before covered={len(before['covered'])}/{before['total']} "
          f"samples={before['samples']}")
    stats = {"shots": 0, "confirmed_grow": 0, "backfill_grow": 0,
             "confirmed_reject": [], "errors": 0}
    paths = sorted(SHOTS.glob("*.png"))
    if EXTRA_SHOTS.exists():
        paths += sorted(EXTRA_SHOTS.glob("*.png"))
    for path in paths:
        try:
            img = Image.open(path).convert("RGB")
            if img.size != (1920, 1080):
                continue
            res = ocr.run(img)
            frame = ui.Frame.from_ocr(img, ocr.convert_format(res))
            offers = frame.offers
        except Exception as e:
            stats["errors"] += 1
            print("ERR", path.name, type(e).__name__, e)
            continue
        stats["shots"] += 1
        by_col = {o.column: o for o in offers}
        # ① 定性入库
        for (fname, col), name in CONFIRMED.items():
            if fname != path.name:
                continue
            offer = by_col.get(col)
            border = getattr(offer, "border", None) if offer else None
            if border is not None and border != chars[name].get("cost"):
                stats["confirmed_reject"].append(
                    [fname, col, name, border])
                continue
            if pdb.grow(name, frame.shop_card_image(col),
                        source="confirmed"):
                stats["confirmed_grow"] += 1
        # ② 历史三路一致回填
        for offer in offers:
            name = offer.name
            if name not in chars:
                continue
            cost = chars[name].get("cost")
            expected = cost * (3 ** (offer.stars - 1)) if cost else None
            if (offer.cost == expected and offer.border == cost
                    and not offer.conflict):
                if pdb.grow(name, frame.shop_card_image(offer.column),
                            source="backfill"):
                    stats["backfill_grow"] += 1
    after = pdb.coverage(chars)
    bench_index = ROOT / "custom/data/bench_portraits/index.json"
    bench = {}
    if bench_index.exists():
        try:
            bench = json.loads(bench_index.read_text(encoding="utf-8"))
        except Exception:
            bench = {}
    report = {"before": {k: before[k] for k in ("total", "samples")},
              "before_covered": len(before["covered"]),
              "after_covered": len(after["covered"]),
              "total": after["total"], "samples": after["samples"],
              "missing": after["missing"], "counts": after["counts"],
              "bench_characters": len(bench), "stats": stats}
    (ROOT / "custom/data/portrait_coverage.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1),
        encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
