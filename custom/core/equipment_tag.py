"""§342 装备 tagged union：先右下角标分 tag，再 tag 内整图定名。

2026-12-19 实锤：阿哈版电磁弹射器右下有白色面具角标，旧识别只
匹配本体图标，读成普通 advanced 并反复拖给普通角色，游戏弹「当前
装备不符合穿戴条件」。本模块是纯判定层（无 IO、无输入）：

- tag 集：normal_simple / normal_advanced / aha_simple /
  aha_advanced / emblem / junk / other / unknown /
  unknown_aha（§520 coin tag 已删，旧清单 coin kind 落
  tag_not_equippable 不拖）。背包清单的 kind 字段即 tag 的
  对外投影：普通件沿用 simple/advanced（既有消费方零改动），
  阿哈件 kind=aha_simple/aha_advanced，天然不进普通
  simple/advanced 池（合成、武备箱普通池、普通穿装意图
  全按 kind 精确过滤）。
- 判定顺序（用户令）：先匹配右下角标 → 分 tag → 再在该 tag 内
  用带角标的整格模板判定具体装备。角标高分但整图模板/本体名都
  定不了名 = unknown_aha（点读认名，不许退回普通件猜）。
- 角标中分（0.40–0.65）= 证据不足，unknown，不猜普通也不猜阿哈。
  实测分离：阿哈格 1.000，其余八格 ≤0.294（2026-12-19 截图）。
- 显示名：阿哈件 = 本体名 + 「·阿哈版」（与武备箱 §222 记账名
  「杀红眼·阿哈版」同口径）；base_name 剥后缀。
"""

from dataclasses import dataclass

BADGE_HIT = 0.65
BADGE_AMBIGUOUS = 0.40
AHA_SUFFIX = "·阿哈版"

NORMAL_TAGS = ("normal_simple", "normal_advanced")
AHA_TAGS = ("aha_simple", "aha_advanced")


@dataclass(frozen=True)
class EquipmentItem:
    """一件装备的 tagged union 值：tag 决定它能进哪些池/穿给谁。"""

    tag: str
    base_name: str | None
    badge_score: float | None = None
    whole_score: float | None = None

    @property
    def name(self):
        if self.base_name is None:
            return None
        if self.tag in AHA_TAGS:
            return self.base_name + AHA_SUFFIX
        return self.base_name

    @property
    def kind(self):
        """背包清单 kind 投影：普通件 simple/advanced，其余即 tag。"""
        return {"normal_simple": "simple",
                "normal_advanced": "advanced"}.get(self.tag, self.tag)

    @property
    def is_aha(self):
        return self.tag in AHA_TAGS

    @property
    def is_normal_equip(self):
        return self.tag in NORMAL_TAGS


def base_name_of(name):
    """剥阿哈后缀得本体名；非阿哈名原样返回。"""
    if name and name.endswith(AHA_SUFFIX):
        return name[:-len(AHA_SUFFIX)]
    return name


def tag_for(base_kind, badge_score):
    """角标分 + 本体类别 → tag。base_kind: simple/advanced/其他。

    角标证据优先于本体类别：高分且本体是 simple/advanced 才分
    aha_*；高分但本体定不了 = unknown_aha；中分 = unknown。
    """
    if badge_score is not None and badge_score >= BADGE_HIT:
        if base_kind in ("simple", "advanced"):
            return "aha_" + base_kind
        return "unknown_aha"
    if badge_score is not None and badge_score >= BADGE_AMBIGUOUS:
        return "unknown"
    if base_kind in ("simple", "advanced"):
        return "normal_" + base_kind
    return base_kind or "unknown"


def classify(name, base_kind, badge_score=None, whole_score=None):
    """名字+本体类别+角标证据 → EquipmentItem。

    name 已带阿哈后缀时本体类别按剥后缀后的表判定（调用方给
    base_kind），tag 直接 aha_*，不依赖角标分（点读 OCR 名本身
    就是 tag 证据）。
    """
    if name and name.endswith(AHA_SUFFIX):
        tag = ("aha_" + base_kind if base_kind in ("simple", "advanced")
               else "unknown_aha")
        return EquipmentItem(tag, base_name_of(name), badge_score,
                             whole_score)
    tag = tag_for(base_kind, badge_score)
    return EquipmentItem(tag, name, badge_score, whole_score)


def from_inventory_entry(name, kind):
    """背包清单 [name, kind] → EquipmentItem（game status 升级口）。

    kind 已是 tag 投影：aha_* 还原 tag，simple/advanced 还原
    normal_*，其余原样。旧账本里普通名+advanced 不会被误升阿哈。
    """
    if kind in AHA_TAGS:
        return EquipmentItem(kind, base_name_of(name))
    if kind in ("simple", "advanced"):
        return EquipmentItem("normal_" + kind, name)
    return EquipmentItem(kind or "unknown", name)


def can_equip_to(item, target_name, aha_names, partner_names):
    """穿戴硬门纯判定：(allowed, reason)。

    阿哈件只穿阿哈；普通件不穿阿哈；伙伴一切不穿；
    unknown/unknown_aha/emblem/junk/other/旧 coin 不拖。
    """
    if target_name in partner_names:
        return False, "partner_exempt"
    if item.tag in AHA_TAGS:
        if target_name in aha_names:
            return True, "aha_to_aha"
        return False, "aha_item_normal_target"
    if item.tag in NORMAL_TAGS:
        if target_name in aha_names:
            return False, "normal_item_aha_target"
        return True, "normal_to_normal"
    return False, "tag_not_equippable:" + item.tag


def badge_ncc(cell_gray, badge_gray):
    """整格灰度图右下区与角标模板的滑动 NCC 最高分（纯 numpy）。

    搜索区 = 格右下半（x>=40%, y>=40%），容忍角标位置小漂移；
    返回 None 表示输入不可用（调用方 fail-closed，不当无角标）。
    """
    try:
        import numpy as np

        cell = np.asarray(cell_gray, dtype=np.float64)
        badge = np.asarray(badge_gray, dtype=np.float64)
        if cell.ndim != 2 or badge.ndim != 2:
            return None
        ch, cw = cell.shape
        bh, bw = badge.shape
        if bh > ch or bw > cw or bh < 4 or bw < 4:
            return None
        b = badge - badge.mean()
        bnorm = float(np.sqrt((b * b).sum()))
        if bnorm == 0:
            return None
        best = -1.0
        y0 = int(ch * 0.4)
        x0 = int(cw * 0.4)
        for y in range(y0, ch - bh + 1):
            for x in range(x0, cw - bw + 1):
                patch = cell[y:y + bh, x:x + bw]
                p = patch - patch.mean()
                pnorm = float(np.sqrt((p * p).sum()))
                if pnorm == 0:
                    continue
                score = float((p * b).sum() / (pnorm * bnorm))
                if score > best:
                    best = score
        return best if best > -1.0 else None
    except Exception:
        return None


def classify_aha_banner_slot(lock_score, center_mean, center_std):
    """§343 阿哈横幅装备槽三态：filled/locked/empty/unknown。

    实锤（2026-12-19 3-4 截图）：阿哈 2 星横幅三槽 = 已穿
    轮滑鞋/和平手枪（aha 角标）+ 第三槽锁图标；拖第三件到
    场上阿哈卡弹「当前装备不符合穿戴条件」。容量不是 3，
    是横幅未锁槽数。lock 模板 NCC 锁槽 1.000、已穿槽
    ≤0.378；已穿槽中心 mean≥74。empty 无样本：只认极暗
    低方差（mean<45 且 std<25），中间带 unknown 暂停不猜。
    """
    if lock_score is None or center_mean is None \
            or center_std is None:
        return "unknown"
    if lock_score >= 0.80:
        return "locked"
    if lock_score >= 0.55:
        return "unknown"
    if center_mean >= 65:
        return "filled"
    if center_mean < 45 and center_std < 25:
        return "empty"
    return "unknown"


def aha_banner_empty_n(slots):
    """横幅槽列表 → 空槽数；含 unknown/空列表返 None（不猜）。"""
    if not slots or "unknown" in slots:
        return None
    return sum(1 for s in slots if s == "empty")
