"""§353/§478 识别库质量扫描+单一登记表生成（数据库化）。

§478 重写（模板审计后）：旧版不扫 preview/overflow/
assets 根图标、section 硬编码 §364、investment 孤儿
处理与磁盘脱节，重跑 --write 会删 §476 手工条目。
新版口径：
- 全资产面扫描：emblem/equip/equip_preview(+candidate)/
  portrait_shop/bench/overflow/miracle/black_market/
  investment/asset_icon，孤儿文件 candidate 登记，
  *.bak* 备份文件不登记。
- 保留人工条目：既有登记的 source/evidence/status/tag
  按 (kind,file) 继承；文件已消失的人工条目降 candidate
  保留不删（防重跑冲条目）。
- 星徽错图 suspect 按坏图 sha 锁定（SUSPECT_BAD_SHA）：
  文件还是那张坏图就 suspect 摘池；生长换了新图
  （sha 变）自动恢复 confirmed。
- section 由 --section 显式给，不再硬编码；不给则
  保留登记表现值并警告。
运行时生长写登记走 core/recognition_registry.py，
本工具只做离线全量对账。

用法：python3 tools/recognition_scan.py [--write] [--section §478]
"""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "data" / "recognition_registry.json"
sys.path.insert(0, str(ROOT))
from core.recognition_registry import quality_of  # noqa: E402

# §478 星徽错图坏 sha（审计实锤，肉眼+跨池相关）：
# 奇兽花园模板图实为红钻、追击实为蓝钻、能量洗白。
# sha 不变=还是坏图 suspect 摘池；生长换图 sha 变=
# 新样本，恢复 confirmed 由质量门再判。
SUSPECT_BAD_SHA = {
    "奇兽花园": "d52cf3fdd39d8f788850b024632766a6e6279a16131cd240db9bcbfd332d1cf6",
    "追击": "3c3043568ecece27105899d8a29150e80e7b3d3133710dbf7d6bdecbec22bb9f",
    "能量": "2076038557ee0340fe736181c7d8a5a63d8f2d17b2f1238b0b945a593a1b8a20",
}
SUSPECT_EVIDENCE = {
    "奇兽花园": "§478 审计：模板图实为红钻，suspect 摘池待点读生长换图",
    "追击": "§478 审计：模板图实为蓝钻，suspect 摘池待点读生长换图",
    "能量": "§478 审计：模板洗白，suspect 摘池待点读生长换图",
}


def _is_bak(name):
    return ".bak" in name


def entry(name, kind, file, source, evidence, status="confirmed",
          tag=None):
    p = ROOT / file if file else None
    q = quality_of(p) if p and p.exists() and p.suffix == ".png" \
        else None
    sha = hashlib.sha256(p.read_bytes()).hexdigest() \
        if p and p.exists() else None
    if kind == "emblem" and SUSPECT_BAD_SHA.get(name) == sha:
        status = "suspect"
        evidence = SUSPECT_EVIDENCE[name]
    elif q and q["verdict"] == "washed" and status == "confirmed":
        status = "suspect"
    return {
        "name": name, "kind": kind, "tag": tag, "file": file,
        "sha256": sha, "size": q["size"] if q else None,
        "source": source, "evidence": evidence,
        "quality": q, "status": status,
    }


def _index_entries(kind, dirname, source, evidence):
    """名->文件 index 三库+overflow；孤儿 candidate。"""
    out = []
    d = ROOT / "data" / dirname
    idx = json.loads((d / "index.json").read_text("utf-8"))
    refs = set()
    for name, files in sorted(idx.items()):
        for f in files if isinstance(files, list) else [files]:
            refs.add(f)
            out.append(entry(name, kind, f"data/{dirname}/{f}",
                             source, evidence))
    for p in sorted(d.iterdir()):
        if p.is_file() and p.name not in refs \
                and p.name != "index.json" and not _is_bak(p.name):
            out.append(entry(p.name, kind,
                             f"data/{dirname}/{p.name}",
                             source, "孤儿文件待裁决",
                             status="candidate"))
    return out


def build_registry():
    entries = []
    # 星徽扫描模板（文件名=羁绊名）
    for p in sorted((ROOT / "assets/emblems").glob("*.png")):
        entries.append(entry(p.stem, "emblem",
                             f"assets/emblems/{p.name}",
                             "live_grow", "记账差分/回同步"))
    # 装备落地模板（index 文件名->名或 {name,tag}）
    index = json.loads((ROOT / "assets/equip_templates"
                        / "index.json").read_text("utf-8"))
    for p in sorted((ROOT / "assets/equip_templates").glob("*.png")):
        v = index.get(p.name, p.stem)
        if isinstance(v, dict):
            entries.append(entry(v["name"], "equip",
                                 f"assets/equip_templates/{p.name}",
                                 "live_point_read", "详情OCR+图鉴",
                                 tag=v.get("tag")))
        else:
            entries.append(entry(v, "equip",
                                 f"assets/equip_templates/{p.name}",
                                 "live_point_read", "详情OCR+图鉴"))
    # 合成预览变体（§476 人工核实 / §478 candidate 队列）
    preview = ROOT / "assets/preview_templates"
    if preview.is_dir():
        for p in sorted(preview.glob("*.png")):
            entries.append(entry(
                p.stem, "equip_preview",
                f"assets/preview_templates/{p.name}",
                "live_dialog_verified", "弹窗产物框核实裁图"))
        cand = preview / "candidate"
        if cand.is_dir():
            for p in sorted(cand.glob("*.png")):
                entries.append(entry(
                    p.stem, "equip_preview",
                    f"assets/preview_templates/candidate/{p.name}",
                    "live_dialog_candidate",
                    "预览grow候选，待下次同合成命中转正",
                    status="candidate"))
    # assets 根图标（币/合成✓✗/阿哈角标等代码引用模板）
    for p in sorted((ROOT / "assets").glob("*.png")):
        entries.append(entry(p.stem, "asset_icon",
                             f"assets/{p.name}",
                             "live_grow", "代码引用图标模板"))
    # 名->文件 index 库
    entries += _index_entries("portrait_shop", "shop_portraits",
                              "live_grow", "三路一致/姓名核对")
    entries += _index_entries("portrait_bench", "bench_portraits",
                              "live_grow", "详情姓名/多尺度命中")
    entries += _index_entries("portrait_overflow",
                              "overflow_portraits",
                              "live_grow", "离线登记样本")
    entries += _index_entries("miracle", "miracle_templates",
                              "live_grow", "定性确认/已知复现")
    # 黑市商品模板 + 孤儿
    goods = json.loads((ROOT / "data/black_market_goods.json")
                       .read_text("utf-8"))["goods"]
    refs = set()
    for g in goods:
        if g.get("template"):
            refs.add(g["template"])
            entries.append(entry(
                g["name"], "black_market",
                f"data/black_market_templates/{g['template']}",
                "live_candidate", "首遇入库"))
    bm = ROOT / "data/black_market_templates"
    for p in sorted(bm.glob("*.png")):
        if p.name not in refs:
            entries.append(entry(p.stem, "black_market",
                                 f"data/black_market_templates/{p.name}",
                                 "live_candidate", "孤儿文件待裁决",
                                 status="candidate"))
    # 投资卡模板（文件名 hash，名在 investment_cards 登记；
    # 未被引用的是旧 layout 裁片，candidate 保留不删）
    cards = json.loads((ROOT / "data/investment_cards.json")
                       .read_text("utf-8"))["cards"]
    tpl_name = {}
    for c in cards:
        for f in (c.get("templates") or {}).values():
            if f:
                tpl_name[f] = c["title"]
    for p in sorted((ROOT / "data/investment_templates")
                    .glob("*.png")):
        entries.append(entry(tpl_name.get(p.name, p.stem),
                             "investment",
                             f"data/investment_templates/{p.name}",
                             "live_candidate", "首遇入库",
                             status="confirmed"
                             if p.name in tpl_name else "candidate"))
    # 图鉴有模板缺候选队列
    have = {e["name"] for e in entries if e["kind"] == "equip"}
    if "狠戾的甲" not in have:
        entries.append(entry("狠戾的甲", "equip", None, "codex",
                             "图鉴有模板缺（与很硬的甲两名并存）",
                             status="candidate"))
    return entries


def merge_manual(entries, old_entries):
    """继承既有人工 source/evidence/status/tag；文件消失的
    人工条目降 candidate 保留（.bak 备份条目除外，清理）。"""
    old_by_file = {(e.get("kind"), e.get("file")): e
                   for e in old_entries if e.get("file")}
    old_by_name = {(e.get("kind"), e.get("name")): e
                   for e in old_entries if not e.get("file")}
    seen = set()
    for e in entries:
        old = old_by_file.get((e["kind"], e["file"])) if e["file"] \
            else old_by_name.get((e["kind"], e["name"]))
        if old is None:
            continue
        seen.add(id(old))
        # 人工证据/来源优先于扫描硬编码；status 以扫描
        # 质量门+坏 sha 判定为准，但人工 suspect 不被
        # 扫描 confirmed 覆盖（同 sha 时）。
        if old.get("evidence") and old.get("source") not in (
                "live_grow", "live_point_read", "live_candidate"):
            e["source"] = old["source"]
            e["evidence"] = old["evidence"]
        if old.get("tag") and not e.get("tag"):
            e["tag"] = old["tag"]
        if old.get("status") == "suspect" \
                and old.get("sha256") == e.get("sha256") \
                and e["status"] == "confirmed":
            e["status"] = "suspect"
    for old in old_entries:
        if id(old) in seen:
            continue
        if old.get("file") and _is_bak(old["file"]):
            continue  # 备份文件条目清理
        if old.get("file") and (ROOT / old["file"]).exists():
            continue  # 已被扫描覆盖（kind 改名等）
        kept = dict(old)
        kept["status"] = "candidate"
        kept["evidence"] = (old.get("evidence") or "") \
            + "（文件缺失，保留候选）"
        entries.append(kept)
    return entries


def report(entries):
    from collections import Counter
    print("entries", len(entries))
    print("by kind", dict(Counter(e["kind"] for e in entries)))
    print("by status", dict(Counter(e["status"] for e in entries)))
    for e in entries:
        if e["status"] != "confirmed":
            print(e["status"], e["kind"], e["name"], e["file"],
                  (e["quality"] or {}).get("verdict"))
    eq = json.loads((ROOT / "data/currency_wars_equipment.json")
                    .read_text("utf-8"))
    have = {e["name"] for e in entries if e["kind"] == "equip"
            and e["status"] == "confirmed"}
    for k in ("simples", "advanced", "privilege", "emblems",
              "junk", "misc"):
        names = eq[k]
        print(f"coverage {k} {sum(n in have for n in names)}/{len(names)}",
              "missing", [n for n in names if n not in have][:12])


def main():
    old = {"version": 1, "section": None, "entries": []}
    if REGISTRY.exists():
        old = json.loads(REGISTRY.read_text("utf-8"))
    entries = merge_manual(build_registry(), old.get("entries") or [])
    report(entries)
    if "--write" in sys.argv:
        section = None
        if "--section" in sys.argv:
            section = sys.argv[sys.argv.index("--section") + 1]
        if section is None:
            section = old.get("section")
            print("WARN no --section, keep", section)
        REGISTRY.write_text(json.dumps(
            {"version": 1, "section": section, "entries": entries},
            ensure_ascii=False, indent=1), encoding="utf-8")
        print("wrote", REGISTRY, len(entries), section)


if __name__ == "__main__":
    main()
