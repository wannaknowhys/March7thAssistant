"""§142 黑市商店框架：出现走处理，需要时点入口图标重开。

实测（2026-12-15 05:08-05:10，3-7 备战，loop 暂停）：
- 入口是棋盘左侧羁绊栏「黑市主理人」文字右侧的金色小图标，
  本局第一行中心 (245,262)；行位随羁绊排序变，坐标不写死
  y，按文字标签位置推导（图标中心 ≈ 标签中心 + (83,17)，
  x 恒 245）。
- 点击方式是病根：pyautogui.click() 瞬时 down/up 点对位置
  面板瞬间出现又消失（用户目击）；mouseDown 按住 0.8s 面板
  不开（开在 up）；down/up 间隔 0.075s（原生 CLICK_HOLD
  口径）单次点击面板正常打开并停留。框架一律走
  execute_tap → game._tap（原生 press_duration=0.075），
  禁 click_point 的 pyautogui.click() 瞬时点击开黑市。
- coin_log 05:05:07 loop_pause 后无新条目，消失不是原生
  代码在点，是瞬时点击的 down/up 被游戏当开+关两次。

框架（§143 策略、§144 收紧、§151 变格感知）：
- 面板出现（自动弹出或入口重开）→ perceive_goods 四路一致
  感知商品（深紫框宽定轮换格数 N∈{1,2,3}、区段标签中心定
  格中心、卡矩形边/空有货双判据、详情按钮归属；任一路
  不一致抛 LayoutUncertain，退避重读后暂停，宁可暂停不误判，
  不回退旧写死坐标、不沿用上一帧 N）→ log black_market_seen
  带 goods → decide() 只买招牌卖血类（signature 且以血
  付款），买到游戏拒绝为止；绝对热量、经验及一切轮换商品
  不买。未知商品仍入库后暂停定性，不猜效果。
- open_black_market：棋盘帧定位入口图标 → TapPlan 无脑点
  → 感知校验 page==黑市商店；定位不到/校验失败 log+暂停，
  不猜坐标盲点。
- §152 刷新轮换：旧 2 格截图（05:05 有货 / 05:19 全空）
  根本没有刷新按钮，不是收费；新 3 格截图有白色胶囊
  「刷新轮换商品」，按钮上未标价。轮换无想要内容（无未知
  待定性、无可买招牌卖血）且按钮在场时点刷新，点后校验
  商品变化与金/血变化：收费或刷新上限耗尽暂停定性，
  商品不变判拒绝不再刷，按钮缺失照旧关闭。
- §153 商品库扩充：用户定一点点扩充库、买啥不买啥由用户
  逐件定。每件商品 buy_policy：buy=买、never=永不买、
  pending=已入库待用户定（在场暂停定性，不买、不刷新
  刷走）。梦幻体验 30 金轮换入库；§154 用户定性为得
  2 个徽章，当前刷猫策略 never（将来别的任务极度需求
  徽章时再考虑、也不一定）；6金币 buy、绝对热量/8经验
  never。未知新商品
  入库即 candidate+pending，首遇暂停后下次仍暂停等用户
  定政策，不再被当已知放行/刷走。
- §155 刷新后三件新商品（2026-12-15 14:28 免费刷新实测）：
  「10小队生命值」5 金轮换，用户定性两种情况都买——刷钱
  （5 金买 10 血、招牌 10 血卖 6 金，净 +1 金/轮）与困难
  模式要死了买血抢救，buy_policy=buy；「员工投影仪」9 金
  角标 3、「和平手枪」6 金效果未定性，pending 入库暂停等
  用户逐件定。同轮灰区事故：员工投影仪卡底色偏暗，暗像素
  占比 0.404 刚过旧有货门槛 0.4 被判 card_empty_state_gray
  ——坏在图片像素判据不在文字（名字/价格/详情画面清晰）；
  实测空槽暗占比 0.991-0.992、图标 B 30-32，有货暗占比
  0.053-0.404、图标 B 47.7-154.5，间隔巨大，有货暗门槛
  改 0.65（灰区 0.65-0.8 仍暂停）。另修四处布局不确定
  inspect_pause(reason=...) 与位置参数 reason 冲突抛
  TypeError、暂停根本没执行无限重读的 bug，详情键改
  layout_reason。成功购买后清 exhausted：拒绝是旧金/血
  状态下的结论，资源变化后（如买血后卖血）须可重试。
- §156 用户逐件定性：员工投影仪、和平手枪是俩装备，
  当前刷猫策略不买，buy_policy=never。黑市同场不再因
  pending 暂停，先买「10小队生命值」5 金得 10 血，再卖
  招牌 10 血得 6 金币刷钱；两件装备可被刷新刷走。
- §157 套利后免费刷新出三件未知商品并自动暂停入库
  （2026-12-15 14:38）：「武器宗师」30 金角标 3、
  「4次免费刷新」画面价 4 金（入库 OCR 漏读价格记
  null）、「很硬的甲」画面价 12 金（入库金币图标被
  OCR 误读成 9、记成 912）。用户定性都不买、入库再刷：
  三件 buy_policy=never，库价改回画面真价，效果未定性
  不猜。价格门分级：never 商品名字精确命中即确知，
  价格读数异议只记 price_dissent 证据不判未知——永不买
  的商品价格误读不可能导致误买，挡住只会反复暂停；
  buy/pending 商品价格异议仍判未知暂停（价格门保护
  购买决策，宁可暂停不要误判）。
- §158 再刷出三件未知并自动暂停入库（2026-12-15
  14:42）：「完美投影仪」画面价 9 金角标 3、「5费
  聘用书」5 金、「折叠小刀」画面价 6 金（两件装备
  入库 OCR 漏读价格记 null）。用户定性：5费聘用书
  5 金可买、最糟平价卖掉，buy_policy=buy；完美投影仪、
  折叠小刀是俩装备不买，buy_policy=never，库价改回
  画面真价。买了开了卖了的代码核查：买走通用 buy 路
  （点中间方块+金/血/商品消失校验）；卖走备战席
  off_roster 自动卖（非成员不保留直接卖、成员留用、
  三星后多余副本 §120 直接卖）；开无专门代码——假设
  购买直接给随机 5 费角色到备战席（同王牌新人神迹
  口径），若实为背包消耗品需手动开，live 首样本以
  购买后备战/背包变化为准，暴露即暂停定性不猜。
- §159 再刷出三件未知并自动暂停入库（2026-12-15
  14:46）：「光能电池」「以太钻头」「轮滑鞋」画面价
  均 6 金（入库 OCR 漏读价格记 null）。用户定性都不
  买：三件 buy_policy=never，库价改回 6 金。聘用书
  live 首样本证伪直接给角色假设：买下后以金色票据落
  备战席第 1 格、格下写「开启」，须点击开启。prepare
  轮顶读盘前找备战区唯一「开启」标签点击（多义暂停
  不猜），校验标签消失/页面变化后首样本暂停看开启界
  面（随机给角色还是出选择界面无样本，不猜）；开出
  角色后卖路同 §158（非成员平价卖、成员留用）。
- §177 一格轮换 + 装备入库不买（2026-12-15 19:00 3-4
  Lv.7 金130 血100 暂停样本，用户 20:58 定类别政策）：
  轮换只有 1 格「光能电池」6 金、招牌「6金币」10 血、无
  刷新按钮，深框宽 255=252*1+3、招牌标签距轮换标签
  278.5=126+152.5，§151 公式对 N=1 成立，只是已知档
  只认 {2,3} 才 deep_box_pair_not_unique 暂停。已知档扩
  {1,2,3}，四路证据与阈值全保留，N=4 仍未知暂停。
  类别政策：未知/pending 商品名字精确命中装备图鉴
  simples/advanced/privilege → 模板入库 + buy_policy=
  never + log black_market_equipment_auto_never，不暂停
  逐件定性（现有 pending 装备同路转 never，已 never 不
  重复，显式 buy 不覆盖）；misc/emblems/junk 不算装备
  自动类，非装备未知/pending 照旧入库 pending 暂停；
  装备表读不到 log 后 fail-closed 走原暂停，不静默。
- §203 两帧坐标抖动容差（2026-12-16 15:49 3-4 暂停
  样本，用户令放宽）：1 轮换「光能电池」+ 招牌「经验」
  两帧语义全同，唯招牌中心 x 1179↔1178 差 1px，
  旧签名逐像素相等判 two_frames_disagree，2/4 秒退避
  后暂停。标签中心取整本身可让同一真中心两帧各偏
  1px，故商品/刷新点每轴差 ≤2px 视为同一布局；格数、
  区段、空有货、名字、价格与刷新按钮有无仍须严格
  一致，坐标差 >2px 照旧退避后暂停。
"""

import hashlib
import json
import re
import time
from pathlib import Path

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

    run_intent(Intent(kind, label, precondition=_pre, act=_act,
                      sense=_sense, postcondition=_post,
                      detail=detail),
               frame_status(game, frame), game=game)
    return box["result"]


# 入口图标：x 恒定，y 由「黑市主理人」标签推导。
ENTRY_X = 245
ENTRY_DY = 17
ENTRY_LABEL_AREA = (40, 180, 280, 780)
# 本局实测中心（第一行时），仅作 sanity 参考不写死。
ENTRY_POINT_FIRST_ROW = (245, 262)

# §151 变格几何（离线实测旧 2+1 / 新 3+1 两档，§177 补
# 19:00 暂停样本 1+1 一档）：深紫轮换框宽 W≈252N+3
# （1 格 255、2 格 506-508、3 格 758，残差±1）；「轮换
# 商品」标签中心恒为轮换区中心，格距 252；招牌标签中心
# 与招牌卡中心严格对齐，距轮换标签 126N+152.5（N=1 为
# 278.5，画面轮换中心约 900、招牌约 1178）。
# 浅紫面板宽恒定不随格数变，禁用。N 只认已知档 {1,2,3}，
# 未知宽度档（如 N=4）首次出现暂停定性，不外推套用。
SLOT_PITCH = 252
KNOWN_ROTATING_COUNTS = (1, 2, 3)
ICON_HALF = 42
ICON_DY = 126          # 图标/点击中心 = 区段标签 y + 126
NAME_DY = 261          # 名字/价格行中心 = 标签 y + 261
DETAIL_DY = 322        # 详情按钮中心 = 标签 y + 322
CARD_HALF_W = 109      # 卡左右边 = 格中心 ±109
REFRESH_DY = 370       # 刷新按钮中心 = 区段标签 y + 370（3 格实测）
REFRESH_CAP = 20       # 单次进店刷新上限，耗尽暂停不无限刷


class LayoutUncertain(Exception):
    """黑市布局四路证据不一致：带证据暂停，不猜格数/坐标。"""
    def __init__(self, reason, **evidence):
        super().__init__(reason)
        self.reason = reason
        self.evidence = evidence
DB_PATH = Path("custom/data/black_market_goods.json")
TEMPLATE_DIR = Path("custom/data/black_market_templates")
# §177 装备图鉴：simples/advanced/privilege 精确命中即
# 装备自动入库 never；misc/emblems/junk 不算自动类。
EQUIPMENT_PATH = Path("custom/data/currency_wars_equipment.json")
EQUIPMENT_CATEGORIES = ("simples", "advanced", "privilege")
_DB_CACHE = None
_DB_CACHE_KEY = None  # (path, mtime_ns, size)；§188 外部改库即失效
_EQUIP_CACHE = None  # (path, mtime_ns, size, {name: category})

_seen_this_process = False


def _log(action, ok=True, **detail):
    try:
        from custom.core import coin_actions
        coin_actions._log(action, ok, **detail)
    except Exception:
        pass


def _page_name(frame):
    page = getattr(frame, "page", None)
    if page is None or isinstance(page, str):
        return page
    return getattr(page, "value", None) or str(page)


def entry_point(frame):
    """入口图标坐标：按「黑市主理人」标签推导，定位不到返 None。

    标签须在左侧羁绊栏唯一命中；多义/缺失返 None，调用方
    暂停留样本，不拿第一行写死坐标猜（行位随排序变）。"""
    try:
        label = frame.find("黑市主理人", area=ENTRY_LABEL_AREA)
    except Exception:
        label = None
    if label is None:
        return None
    return (ENTRY_X, label.point[1] + ENTRY_DY)


def _pixels(frame):
    px = getattr(frame, "pixels", None)
    if px is not None:
        return px
    image = getattr(frame, "image", None)
    if image is None:
        return None
    try:
        import numpy as np
        return np.asarray(image.convert("RGB"))
    except Exception:
        return None


def _section_labels(frame):
    try:
        labels = frame.texts((350, 100, 1700, 220))
    except Exception:
        labels = ()
    rot = [lb for lb in labels if (lb.text or "").strip() == "轮换商品"]
    sig = [lb for lb in labels if (lb.text or "").strip() == "招牌商品"]
    if len(rot) != 1 or len(sig) != 1:
        raise LayoutUncertain("section_labels_not_unique",
                              rotating=len(rot), signature=len(sig))
    rot, sig = rot[0], sig[0]
    if abs(rot.point[1] - sig.point[1]) > 3 or sig.point[0] <= rot.point[0]:
        raise LayoutUncertain("section_labels_misaligned",
                              rotating=list(rot.point),
                              signature=list(sig.point))
    return rot, sig


def _deep_box_count(px, label_y, label_cx):
    """深紫框左右竖边（标签下 14-34px 扫描带）定轮换格数。

    候选边对须恰好一对：宽满足 |W-(252N+3)|<=10、N∈{1,2,3}、
    框中心距轮换标签中心<=6、边阶跃强度>=15。"""
    import numpy as np
    band = px[label_y + 14:label_y + 34].astype(float)
    if band.shape[0] < 10:
        raise LayoutUncertain("deep_box_band_missing")
    edge = np.abs(band[:, 1:] - band[:, :-1]).mean(axis=(0, 2))
    raw = [x + 1 for x in range(400, 1650) if edge[x] >= 15]
    peaks = []  # 相邻强边聚成一簇，取最强峰（框边有 2-3px 过渡）
    for x in raw:
        if peaks and x - peaks[-1][-1] <= 6:
            peaks[-1].append(x)
        else:
            peaks.append([x])
    peaks = [max(cluster, key=lambda x: edge[x - 1]) for cluster in peaks]
    pairs = []
    for left in peaks:
        for right in peaks:
            width = right - left
            for n in KNOWN_ROTATING_COUNTS:
                if (abs(width - (SLOT_PITCH * n + 3)) <= 10
                        and abs((left + right) / 2 - label_cx) <= 6):
                    pairs.append((n, left, right, width))
    uniq = {(n, left, right): (n, left, right, width)
            for n, left, right, width in pairs}
    if len(uniq) != 1:
        raise LayoutUncertain("deep_box_pair_not_unique",
                              candidates=sorted(uniq.values()))
    return next(iter(uniq.values()))


def _card_state(px, cx, label_y):
    """卡矩形校验 + 空/有货双判据（暗像素占比 + 图标区 B 均值）。

    实测（§155 全样本复算）：空黑格 darkfrac 0.991-0.992、
    图标 B 30-32；有货 darkfrac 0.053-0.404（员工投影仪卡
    底色偏暗为最高）、图标 B 47.7-154.5。两类间隔巨大，
    有货暗门槛取 0.65、空门槛 0.8，中间灰区与双判据矛盾/
    卡边缺失一律 LayoutUncertain 暂停，不误判。"""
    import numpy as np
    band = px[label_y + 50:label_y + 230].astype(float)
    edge = np.abs(band[:, 1:] - band[:, :-1]).mean(axis=(0, 2))
    borders = []
    for bx in (cx - CARD_HALF_W, cx + CARD_HALF_W):
        window = edge[bx - 7:bx + 6]
        borders.append(round(float(window.max()), 1) if len(window) else 0.0)
    if min(borders) < 20:
        raise LayoutUncertain("card_border_missing", center=cx,
                              borders=borders)
    icon = px[label_y + 84:label_y + 168, cx - 42:cx + 42]
    card = px[label_y + 40:label_y + 260, cx - 100:cx + 100]
    icon_b = round(float(icon[:, :, 2].mean()), 1)
    dark = round(float((card.max(axis=2) < 60).mean()), 3)
    if dark > 0.8 and icon_b < 35:
        empty = True
    elif dark < 0.65 and icon_b > 36:
        # §160 20次免费刷新 icon_b 39.4 贴旧门槛 40 误灰；
        # 空槽 icon_b 30-32、dark 0.99，有货 dark<0.65 双判据
        # 已分离，icon 门槛 36 留间隔，灰区仍暂停。
        empty = False
    else:
        raise LayoutUncertain("card_empty_state_gray", center=cx,
                              icon_b=icon_b, dark_frac=dark)
    return empty, {"borders": borders, "icon_b": icon_b, "dark_frac": dark}


def perceive_layout(frame):
    """四路一致布局感知，返回槽位表；不一致抛 LayoutUncertain。"""
    px = _pixels(frame)
    if px is None or px.shape[:2] != (1080, 1920):
        raise LayoutUncertain("frame_not_1920x1080",
                              shape=list(px.shape) if px is not None else None)
    rot, sig = _section_labels(frame)
    label_y = rot.point[1]
    n, box_left, box_right, box_width = _deep_box_count(
        px, label_y, rot.point[0])
    # 标签中心定格中心 + 招牌距离校验（第二条 N 证据）
    centers = [round(rot.point[0] + (i - (n - 1) / 2) * SLOT_PITCH)
               for i in range(n)]
    sig_cx = sig.point[0]
    expected_dist = 126 * n + 152.5
    if abs((sig_cx - rot.point[0]) - expected_dist) > 8:
        raise LayoutUncertain("signature_label_distance_mismatch",
                              rotating_n=n, distance=sig_cx - rot.point[0],
                              expected=expected_dist)
    slots = [(cx, "rotating") for cx in centers] + [(sig_cx, "signature")]
    goods = []
    for index, (cx, section) in enumerate(slots):
        empty, evidence = _card_state(px, cx, label_y)
        goods.append({"index": index, "section": section, "name": None,
                      "price": None, "detail_point": None, "empty": empty,
                      "point": [cx, label_y + ICON_DY],
                      "layout_evidence": evidence})
    # 名字/价格/详情按最近格中心归属，落空隙/重复/与空有货矛盾暂停
    try:
        labels = frame.texts((centers[0] - 140, label_y + 200,
                              sig_cx + 140, label_y + 380))
    except Exception:
        labels = ()
    for lb in labels:
        text = (lb.text or "").strip()
        x, y = lb.point
        index = min(range(len(slots)), key=lambda i: abs(slots[i][0] - x))
        if abs(slots[index][0] - x) > 118:
            raise LayoutUncertain("label_in_gap", text=text,
                                  point=list(lb.point))
        good = goods[index]
        if abs(y - (label_y + DETAIL_DY)) <= 30:
            if text != "详情":
                continue
            if good["detail_point"] is not None:
                raise LayoutUncertain("detail_duplicate", index=index)
            good["detail_point"] = list(lb.point)
        elif abs(y - (label_y + NAME_DY)) <= 30:
            if re.fullmatch(r"\d+", text):
                if good["price"] is not None:
                    raise LayoutUncertain("price_duplicate", index=index)
                good["price"] = int(text)
            elif text not in ("轮换商品", "招牌商品", "刷新轮换商品"):
                if good["name"] is not None:
                    raise LayoutUncertain("name_duplicate", index=index,
                                          names=[good["name"], text])
                good["name"] = text
    for good in goods:
        if good["empty"]:
            if good["name"] or good["price"] is not None \
                    or good["detail_point"] is not None:
                raise LayoutUncertain("empty_slot_has_labels",
                                      index=good["index"], name=good["name"])
        elif good["detail_point"] is None:
            raise LayoutUncertain("occupied_slot_no_detail",
                                  index=good["index"], name=good["name"])
    # §152 刷新按钮：旧 2 格无此按钮（None 照常关闭）；新 3 格
    # 白色胶囊居中于轮换区下方。标签须唯一且位置对齐轮换
    # 中心/预期 y，错位或多义暂停，不猜点击点。
    try:
        refresh_labels = [lb for lb in frame.texts(
            (350, label_y + 330, 1700, label_y + 410))
            if (lb.text or "").strip() == "刷新轮换商品"]
    except Exception:
        refresh_labels = []
    refresh_point = None
    if len(refresh_labels) > 1:
        raise LayoutUncertain("refresh_label_not_unique",
                              count=len(refresh_labels))
    if refresh_labels:
        rx, ry = refresh_labels[0].point
        if abs(rx - rot.point[0]) > 12 or abs(ry - (label_y + REFRESH_DY)) > 25:
            raise LayoutUncertain("refresh_label_misaligned",
                                  point=list(refresh_labels[0].point),
                                  expected=[rot.point[0],
                                            label_y + REFRESH_DY])
        refresh_point = [rx, ry]
    return {"rotating_n": n, "box": [box_left, box_right, box_width],
            "label_y": label_y, "goods": goods,
            "refresh_point": refresh_point}


def perceive_goods(frame):
    """变格商品感知：四路一致才返回槽位表（含空槽），否则抛
    LayoutUncertain。空槽 name/price/detail 均为 None。"""
    return perceive_layout(frame)["goods"]


def _layout_signature(layout):
    goods = layout["goods"]
    return (tuple((g["index"], g["section"], tuple(g["point"]),
                   g.get("empty"), g.get("name"), g.get("price"))
                  for g in goods),
            tuple(layout["refresh_point"]) if layout.get("refresh_point")
            else None)


# §203 标签中心取整可让同一真中心两帧各偏 1px；坐标每轴
# 差 ≤2px 是同一布局的抖动，不是布局变化。语义字段不放宽。
_LAYOUT_POINT_TOLERANCE = 2


def _points_agree(first, second):
    if first is None or second is None:
        return first is None and second is None
    return (len(first) == len(second) == 2
            and abs(first[0] - second[0]) <= _LAYOUT_POINT_TOLERANCE
            and abs(first[1] - second[1]) <= _LAYOUT_POINT_TOLERANCE)


def _layout_signatures_agree(first, second):
    first_goods, first_refresh = first
    second_goods, second_refresh = second
    if len(first_goods) != len(second_goods):
        return False
    for a, b in zip(first_goods, second_goods):
        if (a[0], a[1], a[3], a[4], a[5]) != \
                (b[0], b[1], b[3], b[4], b[5]):
            return False
        if not _points_agree(a[2], b[2]):
            return False
    return _points_agree(first_refresh, second_refresh)


def _perceive_two_frames(game, frame, stage):
    """两帧语义一致、坐标抖动 ≤2px 才放行；不一致/布局
    不确定 2/4 秒退避重读，仍不一致抛 LayoutUncertain
    由调用方暂停。"""
    last = None
    for attempt, delay in enumerate((0, 2, 4)):
        if delay:
            time.sleep(delay)
            frame = game._observe()
            if _page_name(frame) != _gs.PAGE_BLACK_MARKET:
                return frame, None
        try:
            layout = perceive_layout(frame)
            frame2 = game._observe()
            if _page_name(frame2) != _gs.PAGE_BLACK_MARKET:
                return frame2, None
            layout2 = perceive_layout(frame2)
        except LayoutUncertain as exc:
            last = exc
            _log("black_market_layout_reread", False, stage=stage,
                 attempt=attempt, reason=exc.reason,
                 evidence=exc.evidence)
            continue
        if _layout_signatures_agree(_layout_signature(layout),
                                    _layout_signature(layout2)):
            return frame2, layout2
        last = LayoutUncertain("two_frames_disagree",
                               first=str(_layout_signature(layout)),
                               second=str(_layout_signature(layout2)))
        _log("black_market_layout_reread", False, stage=stage,
             attempt=attempt, reason=last.reason)
        frame = frame2
    raise last


def _db_signature():
    try:
        st = DB_PATH.stat()
        return (str(DB_PATH), st.st_mtime_ns, st.st_size)
    except Exception:
        return None


def load_db():
    """黑市数据库（泛指）：JSON 名/价/货币/效果 + 中间方块模板。

    §188 缓存按文件签名（path/mtime/size）失效：暂停期间外部
    定性改库（pending→never）后恢复，enrich 必须读到新库，
    不能拿进程内旧缓存再 pause 一次。签名不变才用缓存。"""
    global _DB_CACHE, _DB_CACHE_KEY
    key = _db_signature()
    if _DB_CACHE is not None and _DB_CACHE_KEY is None:
        return _DB_CACHE  # 测试注入的内存库
    if _DB_CACHE is None or key != _DB_CACHE_KEY:
        try:
            _DB_CACHE = json.loads(DB_PATH.read_text(encoding="utf-8"))
        except Exception:
            _DB_CACHE = {"version": 1, "goods": []}
        _DB_CACHE_KEY = key
    return _DB_CACHE


def _icon_crop(frame, good):
    cx, cy = good["point"]
    try:
        return frame.crop((cx - ICON_HALF, cy - ICON_HALF,
                           cx + ICON_HALF, cy + ICON_HALF))
    except Exception:
        return None


def _sim(a, b):
    try:
        import cv2
        import numpy as np
        if a is None or b is None:
            return None
        a = cv2.resize(a, (84, 84)).astype(float).ravel()
        b = cv2.resize(b, (84, 84)).astype(float).ravel()
        a -= a.mean(); b -= b.mean()
        d = float((a @ a) ** .5 * (b @ b) ** .5)
        return float(a @ b / d) if d else None
    except Exception:
        return None


def template_score(frame, good, entry):
    crop = _icon_crop(frame, good)
    fname = entry.get("template")
    if crop is None or not fname:
        return None
    try:
        import cv2
        import numpy as np
        tpl = cv2.imdecode(np.fromfile(TEMPLATE_DIR / fname, dtype=np.uint8),
                           cv2.IMREAD_COLOR)
        return _sim(crop, tpl[:, :, ::-1] if tpl is not None else None)
    except Exception:
        return None


def _equipment_categories():
    """装备图鉴 name->category（simples/advanced/privilege）。

    读不到/结构坏返 None 并 log，调用方 fail-closed 走原
    未知/pending 暂停（§177），不静默当「不是装备」放行。
    按 (path, mtime, size) 缓存，暂停期间修好文件下次即生效。"""
    global _EQUIP_CACHE
    try:
        st = EQUIPMENT_PATH.stat()
        key = (str(EQUIPMENT_PATH), st.st_mtime_ns, st.st_size)
        if _EQUIP_CACHE is not None and _EQUIP_CACHE[:3] == key:
            return _EQUIP_CACHE[3]
        data = json.loads(EQUIPMENT_PATH.read_text(encoding="utf-8"))
        cats = {}
        for cat in EQUIPMENT_CATEGORIES:
            names = data[cat]
            if not isinstance(names, list) or not names or \
                    not all(isinstance(n, str) and n for n in names):
                raise ValueError(f"equipment category {cat} malformed")
            for n in names:
                cats.setdefault(n, cat)
        _EQUIP_CACHE = key + (cats,)
        return cats
    except Exception as exc:
        _log("black_market_equipment_table_unreadable", False,
             path=str(EQUIPMENT_PATH), error=repr(exc))
        return None


def _write_template(frame, good):
    """中间方块模板落盘，返文件名；失败返 None（调用方暂停）。"""
    crop = _icon_crop(frame, good)
    if crop is None or not good.get("name"):
        return None
    fname = hashlib.sha256(good["name"].encode()).hexdigest()[:12] + "_0.png"
    try:
        TEMPLATE_DIR.mkdir(parents=True, exist_ok=True)
        try:
            import cv2
            ok, buf = cv2.imencode(".png", crop[:, :, ::-1])
            if not ok:
                return None
            (TEMPLATE_DIR / fname).write_bytes(buf.tobytes())
        except ImportError:
            # 离线环境无 cv2：PIL 直写 RGB 裁剪，像素同源。
            from PIL import Image
            Image.fromarray(crop).save(TEMPLATE_DIR / fname)
        try:
            from custom.core.recognition_registry import update_entry
            update_entry(good["name"], "black_market",
                         f"data/black_market_templates/{fname}",
                         "live_candidate", "首遇入库生长")
        except Exception:
            pass
        return fname
    except Exception:
        return None


def _save_db(db):
    global _DB_CACHE, _DB_CACHE_KEY
    DB_PATH.write_text(json.dumps(db, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
    _DB_CACHE = db
    _DB_CACHE_KEY = _db_signature()


def _auto_never_equipment(frame, good, entry, category):
    """§177 装备入库不买：模板入库 + buy_policy=never。

    entry 为 None 是未知首遇，非 None 是 pending/无 policy
    旧条目转 never。价格保留观测价（无观测保留库价），货币
    不猜（新条目 null、旧条目保留原值）。模板/库写失败 log
    并返 None，调用方回落原未知/pending 暂停；库写失败回滚
    内存缓存，不假装已入库。"""
    global _DB_CACHE, _DB_CACHE_KEY
    fname = _write_template(frame, good)
    if fname is None:
        _log("black_market_equipment_auto_never_failed", False,
             name=good.get("name"), category=category,
             reason="template_write_failed")
        return None
    db = load_db()
    snapshot = json.dumps(db, ensure_ascii=False)
    effect = (f"装备（图鉴 {category} 精确命中）。用户 2026-12-15 "
              f"定：装备入库不买，buy_policy=never（§177 类别政策）。")
    if entry is None:
        entry = {"name": good["name"], "section": good["section"],
                 "price": good.get("price"), "currency": None,
                 "effect": effect, "template": fname, "samples": 1,
                 "buy_policy": "never",
                 "first_seen": "§177 装备图鉴精确命中自动入库"}
        db["goods"].append(entry)
        converted_from = "unknown"
    else:
        converted_from = entry.get("buy_policy") or "no_policy"
        entry.update(section=good["section"], effect=effect,
                     template=fname, buy_policy="never",
                     samples=int(entry.get("samples") or 0) + 1)
        if good.get("price") is not None:
            entry["price"] = good["price"]
        entry.setdefault("currency", None)
        entry.pop("status", None)
    try:
        _save_db(db)
    except Exception as exc:
        _DB_CACHE = json.loads(snapshot)
        _DB_CACHE_KEY = _db_signature()
        _log("black_market_equipment_auto_never_failed", False,
             name=good.get("name"), category=category,
             reason="db_write_failed", error=repr(exc))
        return None
    _log("black_market_equipment_auto_never", True,
         name=good["name"], category=category,
         section=good["section"], price=entry.get("price"),
         currency=entry.get("currency"),
         converted_from=converted_from, template=fname)
    return entry


def policy_kind(entry):
    """§349 buy_policy tagged 解析：字符串 buy/never/pending
    照旧；dict {"buy_if": 条件名} 是条件购买（只在条件
    成立时买，如星徽秘典 buy_if=emblem_needed，用户定
    只在需要星徽时才买）；其余形状返 (None, None)，
    candidate 按 pending、非 candidate 按无 policy 兼容路。
    条件名未知不在此猜，handler 判定处暂停。"""
    raw = entry.get("buy_policy") if entry else None
    if raw in ("buy", "never", "pending"):
        return raw, None
    if isinstance(raw, dict) and set(raw) == {"buy_if"}:
        return "conditional", raw.get("buy_if")
    return None, None


def enrich_goods(frame, goods):
    """名+价命中数据库才确知身份；中间方块模板分只记证据/对账。
    buy_policy 随库条目带出（buy/never/pending，§153）：
    candidate 条目缺 policy 时按 pending（待用户定买不买），
    不当已知放行。未知商品入库模板并标 unknown，调用方暂停
    定性，不猜效果。
    §157 价格门分级：never 商品名字精确命中即确知，价格读数
    与库价不一致只记 price_dissent 证据（很硬的甲画面 12 金、
    金币图标被 OCR 误读成 9 读出 912）；永不买的商品价格
    误读不可能导致误买。buy/pending 价格异议仍判未知暂停。
    §177 装备入库不买：未知/pending 商品名字精确命中装备
    图鉴 simples/advanced/privilege → 模板入库 + never +
    log，当场 known+never 放行不暂停；显式 buy 不覆盖
    （价格异议仍未知暂停），已 never 不重复；misc/emblems/
    junk 非装备自动类照旧 pending 暂停；装备表读不到 log
    后 fail-closed 走原未知/pending 路径。"""
    db = load_db(); by_name = {g["name"]: g for g in db.get("goods", [])}
    for g in goods:
        entry = by_name.get(g.get("name")) if g.get("name") else None
        price_ok = entry and g.get("price") in (None, entry.get("price"))
        kind, condition = policy_kind(entry)
        is_pending = bool(entry) and (
            kind == "pending"
            or (kind is None and entry.get("status") == "candidate"))
        never_dissent = (entry and not price_ok and kind == "never")
        if entry and (price_ok or never_dissent) and not is_pending:
            if never_dissent:
                g["price_dissent"] = g.get("price")
            g["price"] = entry.get("price")
            g.update(currency=entry.get("currency"), effect=entry.get("effect"),
                     known=True, buy_policy=kind,
                     buy_condition=condition,
                     skip_once=bool(entry.get("skip_once")),
                     status=entry.get("status"),
                     template_score=(
                         round(template_score(frame, g, entry), 3)
                         if template_score(frame, g, entry) is not None else None))
            continue
        # 未知（无条目/价格异议）或 pending：先走 §177 装备
        # 类别政策。显式 buy/conditional 价格异议不进此路，
        # 价格门继续保护购买决策，条件政策不被自动 never 覆盖。
        if g.get("name") and kind in (None, "pending"):
            cats = _equipment_categories()
            category = cats.get(g["name"]) if cats else None
            if category is not None:
                auto = _auto_never_equipment(frame, g, entry, category)
                if auto is not None:
                    by_name[g["name"]] = auto
                    g["price"] = auto.get("price")
                    g.update(currency=auto.get("currency"),
                             effect=auto.get("effect"), known=True,
                             buy_policy="never", status=None,
                             equipment_category=category,
                             template_score=(
                                 round(template_score(frame, g, auto), 3)
                                 if template_score(frame, g, auto)
                                 is not None else None))
                    continue
        if is_pending and price_ok:
            # 非装备 pending（或装备表读不到/入库失败）：
            # known+pending，decide 暂停等用户逐件定性。
            g["price"] = entry.get("price")
            g.update(currency=entry.get("currency"),
                     effect=entry.get("effect"), known=True,
                     buy_policy="pending", status=entry.get("status"),
                     template_score=(
                         round(template_score(frame, g, entry), 3)
                         if template_score(frame, g, entry) is not None
                         else None))
        else:
            g.update(currency=None, effect=None, known=False,
                     buy_policy=None, status=None, template_score=None)
    return goods


def ingest_unknown(frame, good):
    """未知商品：中间方块模板入库 + JSON 候选（效果待定性）。

    §177 装备类未知已在 enrich_goods 自动 never，不走到
    这里；走到这里的是非装备未知（或装备表读不到/入库
    失败的 fail-closed 回落），照旧 candidate+pending。"""
    fname = _write_template(frame, good)
    if fname is None:
        return False
    try:
        db = load_db()
        if good["name"] not in {g["name"] for g in db["goods"]}:
            db["goods"].append({"name": good["name"], "section": good["section"],
                "price": good.get("price"), "currency": None,
                "effect": None, "template": fname, "samples": 1,
                "status": "candidate", "buy_policy": "pending"})
            _save_db(db)
        return True
    except Exception:
        return False


NEVER_BUY = frozenset({"绝对热量", "8经验"})

# §349 条件购买已知条件名：判定事实由调用方备战帧采集
# （emblem_needed 走 emblem_demand 纯函数，hooks 采集），
# 黑市代码不写商品专属 if。未知条件名暂停不猜。
# §399 furnace_needed：冶金炉需要（无炉+有非需要星徽可刷+
# 需求缺口，hooks 备战帧同 investment 条件事实采集）
KNOWN_CONDITIONS = frozenset({"emblem_needed", "furnace_needed", "pistol_needed"})


def evaluate_conditions(game, goods, stage, condition_context=None,
                        evaluated=None):
    """§349 条件商品判定：给 conditional 商品填
    condition_met True/False/None（None=未知暂停）。
    skip_once（用户本次明确不买）优先于条件判定，跳过
    本次且不暂停，关店时消费标记。emblem_needed 上下文
    取调用方传入或 game 缓存（须同 stage，备战帧采集）；
    无上下文/过期/needed=None 均未知暂停，不在黑市帧猜
    场上状态。evaluated 缓存防每轮重复判定与 log 刷屏。"""
    if evaluated is None:
        evaluated = {}
    for good in goods:
        if good.get("buy_policy") != "conditional" \
                or not good.get("known"):
            continue
        key = (good.get("section"), good.get("name"))
        if key in evaluated:
            good.update(evaluated[key])
            continue
        condition = good.get("buy_condition")
        if good.get("skip_once"):
            verdict = {"condition_met": False,
                       "condition_reason": "user_skip_once",
                       "condition_detail": {"condition": condition}}
        elif condition not in KNOWN_CONDITIONS:
            verdict = {"condition_met": None,
                       "condition_reason": "unknown_condition",
                       "condition_detail": {"condition": condition}}
        else:
            context = (condition_context or {}).get(condition)
            if context is None and condition == "furnace_needed":
                _ic = getattr(game, "_investment_conditions", None) or {}
                if _ic.get("stage") == stage:
                    _fn = ((_ic.get("detail") or {})
                           .get("furnace_needed"))
                    context = {"stage": stage, "needed": _fn,
                               "reason": "furnace_needed"
                               if _fn else "furnace_not_needed",
                               "detail": _ic.get("detail")}
            if context is None:
                cached = getattr(game, "_emblem_needed_context", None)
                if cached and cached.get("stage") == stage:
                    context = cached
            if context is None and condition == "pistol_needed":
                cached = getattr(game, "_emblem_needed_context", None)
                if cached and cached.get("stage") == stage:
                    _d = (cached.get("detail") or {}).get("diamond") or {}
                    context = {"stage": stage,
                               "needed": _d.get("pistol_needed"),
                               "reason": "pistol_needed" if _d.get("pistol_needed") else "pistol_not_needed",
                               "detail": _d}
            if context is None and condition == "emblem_needed":
                # §352 内存上下文缺失：读落地快照验证同一局
                # （关卡>=记录、人员/装备一致率>=75%）才用，
                # 不过走关店采集重开（condition_context_unknown）
                from custom import hooks as _hk352
                from custom.core.context_snapshot import (
                    load_verified_context)
                context, _vdetail = load_verified_context(
                    stage, getattr(game, "last_board", None),
                    _hk352.state)
                _log("context_snapshot_verify",
                     context is not None, stage=stage,
                     **_vdetail)
                if context is not None:
                    game._emblem_needed_context = context
            if not context or context.get("needed") is None:
                verdict = {
                    "condition_met": None,
                    "condition_reason": "condition_context_unknown",
                    "condition_detail": {
                        "condition": condition,
                        "context_stage": (context or {}).get("stage"),
                        "context_reason": (context or {}).get("reason"),
                    }}
            else:
                verdict = {
                    "condition_met": bool(context["needed"]),
                    "condition_reason": context.get("reason"),
                    "condition_detail": context.get("detail")}
        good.update(verdict)
        evaluated[key] = verdict
        _log("black_market_condition_decide",
             verdict["condition_met"] is not None,
             stage=stage, name=good.get("name"),
             condition=condition, met=verdict["condition_met"],
             reason=verdict["condition_reason"],
             detail=verdict["condition_detail"])
    return evaluated


def consume_skip_once(names):
    """§349 skip_once 关店消费：用户本次不买已执行，删标记
    使未来同商品走条件判定。写库失败 log 不假装消费。"""
    if not names:
        return
    try:
        db = load_db()
        changed = []
        for entry in db.get("goods", []):
            if entry.get("name") in names and entry.pop(
                    "skip_once", None):
                changed.append(entry["name"])
        if changed:
            _save_db(db)
        _log("black_market_skip_once_consumed", True, names=changed)
    except Exception as exc:
        _log("black_market_skip_once_consume_failed", False,
             names=sorted(names), error=repr(exc)[:160])


HP_GOOD = "10小队生命值"
HP_FULL = 100
_HP_UNSET = object()


def decide(goods, *, gold=None, hp=_HP_UNSET, exhausted=(),
           refresh_available=False, refresh_count=0):
    """按商品库 buy_policy 决策（§153，用户逐件定买啥不买啥）。

    优先级：未知商品 inspect 暂停 > pending（已入库待用户定
    买不买）inspect 暂停，不买、不刷新刷走 > buy 与条件
    成立的 conditional 商品买（买到游戏拒绝为止，不自设
    钱/血线）> 无想要内容且刷新按钮在场 refresh > close。
    never 永不买。§349 conditional 商品须由 handler 预先
    判定 condition_met（True 买/False 本次跳过不暂停/
    None 或缺失=条件未知 inspect 暂停不猜，如未知条件名、
    无需求上下文）。
    §177 装备类未知/pending 已在 enrich_goods 转 never，
    不进 inspect；非装备 pending 仍 inspect。
    无 buy_policy 的旧条目保留 §144 旧口径：只买招牌卖血类
    （signature 且以血付款、非 NEVER_BUY），其余不买——库里
    现有三件已显式标 policy，此路只作兼容。
    §350 满血不买血（用户定：有血自然不买）：hp>=100 时
    10小队生命值跳过不点（16:05 满血点买被拒 toast 压暗
    卡面致 layout 灰区暂停）；hp 显式传 None（handler 无
    血量事实）且该商品在场 inspect 暂停不猜；hp 未传
    （旧调用兼容）不启用本门。未满保留套利+抢救 buy。
    §350 买不起不点：gold 确知且金价商品 price>gold 跳过
    （点必被拒且 toast 污染感知）；gold 未知不猜照旧。"""
    live = [g for g in goods if g.get("name") and g["index"] not in exhausted
            and (g.get("section"), g.get("name")) not in exhausted]
    if any(not g.get("known") for g in live):
        return ("inspect", "black_market_unknown_good")
    if any(g.get("buy_policy") == "pending" for g in live):
        return ("inspect", "black_market_buy_policy_pending")
    # §350 买不起条件商品不做条件判定：金确知且 price>gold
    # 时判定结果无行动后果，本次跳过不暂停，下次金够再判；
    # 金够且条件事实未知仍 inspect 暂停不猜。
    def _unaffordable(g):
        return gold is not None and g.get("currency") == "gold" \
            and g.get("price") is not None and g["price"] > gold

    if any(g.get("buy_policy") == "conditional"
           and g.get("condition_met") is None
           and not _unaffordable(g) for g in live):
        return ("inspect", "black_market_condition_unknown")
    if hp is None and any(
            g.get("name") == HP_GOOD
            and g.get("buy_policy") == "buy"
            and not _unaffordable(g) for g in live):
        return ("inspect", "black_market_hp_unknown")

    def _buyable(g):
        if g.get("name") == HP_GOOD and hp is not _HP_UNSET \
                and hp is not None and hp >= HP_FULL:
            return False
        if gold is not None and g.get("currency") == "gold" \
                and g.get("price") is not None \
                and g["price"] > gold:
            return False
        return True

    order = [g for g in live
             if _buyable(g) and (
                 g.get("buy_policy") == "buy"
                 or (g.get("buy_policy") == "conditional"
                     and g.get("condition_met") is True)
                 or (g.get("buy_policy") is None
                     and g.get("section") == "signature"
                     and g.get("currency") == "hp"
                     and g.get("name") not in NEVER_BUY))]
    if order:
        return ("buy", order[0]["index"])
    if refresh_available and refresh_count < REFRESH_CAP:
        return ("refresh", None)
    return ("close", None)


def _rotating_signature(goods):
    return tuple((g.get("empty"), g.get("name"), g.get("price"))
                 for g in goods if g.get("section") == "rotating")


def refresh_outcome(before_goods, after_goods, gold_before, gold_after,
                    hp_before, hp_after):
    """刷新点击结果分类：cost=金/血减少（收费，暂停定性）；
    refused=商品与资源全不变（游戏拒绝/无次数，不再刷）；
    refreshed=商品已变且未见收费。金/血任一读不到时不拿
    缺失当免费证据，仍按商品变化分类并在 log 里留原值。"""
    cost = {}
    if gold_before is not None and gold_after is not None \
            and gold_after < gold_before:
        cost["gold"] = gold_before - gold_after
    if hp_before is not None and hp_after is not None \
            and hp_after < hp_before:
        cost["hp"] = hp_before - hp_after
    if cost:
        return "cost", cost
    if _rotating_signature(before_goods) == _rotating_signature(after_goods):
        return "refused", cost
    return "refreshed", cost


def open_black_market(game, frame):
    """需要时点入口图标重开黑市，感知校验进黑市页。

    定位不到入口/点击校验失败：log + inspect_pause + 抛，
    不盲点、不静默返 False。"""
    point = entry_point(frame)
    if point is None:
        _log("black_market_entry_missing", False,
             stage=getattr(frame, "stage", None))
        from custom.core.pause import inspect_pause
        inspect_pause("black_market_entry_missing", game=game,
                       stage=getattr(frame, "stage", None))
        raise RuntimeError("black_market_entry_missing")
    from custom.core.execute import TapPlan, execute_tap
    # §189 记录层叠底层（打开前帧页/商店种类），关店露出
    # 普通商店时 provenance 由层叠转移派生，不猜当前帧。
    # §204 provenance=prepare_opened：主动开是预期来源，
    # 关店落地备战后延迟露出的普通商店也可武装 reveal。
    try:
        from custom.core.shop_status import note_black_market_opened
        note_black_market_opened(
            game, frame, provenance=_gs.SHOP_PROV_PREPARE_OPENED)
    except Exception:
        pass
    _log("black_market_open_click", True, point=list(point),
         stage=getattr(frame, "stage", None))
    out, _receipt = execute_tap(
        game, frame, TapPlan(point, "black_market_entry"),
        lambda f: _page_name(f) == _gs.PAGE_BLACK_MARKET,
        "点击黑市入口后未确认进入黑市商店",
        seconds=8, attempts=1)
    return out


def handle_black_market(game, frame, hist_fn=None, provenance=None,
                        expected_stage=None, condition_context=None):
    """§189 层叠包装：进入记顶层、离开黑市记关闭转移。

    自动弹出/重启接管时底层未观测（frame_before=None），
    主动打开时 open_black_market 已记底层不覆盖。handle
    正常返回且落地非黑市页时 note_black_market_closed：
    同 stage 露出普通商店武装 reveal 预期，gate 不再
    unknown 暂停；异常不武装（转移未观测完整）。
    §204 provenance：黑市自身来源，play_step 路由在
    gate 消费转场预期前 peek 传入（auto_* 预期来源 /
    unknown 来源不明）；未传时此处 peek 现有预期兜底
    （prepare 主动开已由 open_black_market 登记
    prepare_opened，不覆盖）。延迟露店武装只认预期
    来源，unknown/接管落地备战不武装。
    §209 expected_stage：黑市帧 stage 读不到时用转场
    预期 / prepare 已知 stage 兜底登记 layer（只填缺失，
    记 stage_source=expected），证据接线不猜帧。"""
    try:
        from custom.core.shop_status import (
            note_black_market_opened, peek_provenance_and_stage)
        layer = getattr(game, "_ui_shop_layer", None)
        if layer is None:
            if provenance is None:
                provenance, peeked_stage = \
                    peek_provenance_and_stage(game, frame)
                if expected_stage is None:
                    expected_stage = peeked_stage
            note_black_market_opened(
                game, None, stage=getattr(frame, "stage", None),
                provenance=provenance, expected_stage=expected_stage)
        elif isinstance(layer, dict):
            if layer.get("provenance") is None \
                    and provenance is not None:
                layer["provenance"] = provenance
            if layer.get("stage") is None \
                    and expected_stage is not None:
                layer["stage"] = expected_stage
                layer["stage_source"] = "expected"
    except Exception:
        pass
    result = _handle_black_market_inner(
        game, frame, hist_fn, condition_context=condition_context)
    try:
        from custom.core.shop_status import note_black_market_closed
        note_black_market_closed(
            game, result, stage=getattr(frame, "stage", None))
    except Exception:
        pass
    return result


def _perceive_goods_backoff(game, frame, stage, context):
    """买/刷新后单帧感知退避重读（§350）：拒买 toast 横幅
    压暗卡面致 card_empty_state_gray（16:05 实锤 icon_b
    45.1→35.2），toast 是瞬态，2/4 秒新鲜帧重读，仍不
    确定才抛 LayoutUncertain 由调用方暂停。返 (frame,
    goods)；离黑市页 goods=None。"""
    last = None
    for attempt, delay in enumerate((0, 2, 4)):
        if delay:
            time.sleep(delay)
            frame = game._observe()
            if _page_name(frame) != _gs.PAGE_BLACK_MARKET:
                return frame, None
        try:
            return frame, perceive_goods(frame)
        except LayoutUncertain as exc:
            last = exc
            _log("black_market_layout_reread", False,
                 stage=stage, attempt=attempt,
                 reason=exc.reason, evidence=exc.evidence,
                 context=context)
    raise last


def _handle_black_market_inner(game, frame, hist_fn=None,
                               condition_context=None):
    """出现走处理：招牌卖血买到游戏不让买，再关闭验回备战。

    每买一件：点中间方块位置（原生 hold）→ 新鲜帧感知校验
    金/血变化或商品消失；无变化=游戏拒绝（钱不够/血临界/已售罄），
    该栏 exhausted，继续其余栏。未知商品模板入库后暂停定性。"""
    global _seen_this_process
    stage = getattr(frame, "stage", None)
    exhausted = set(); bought = []
    evaluated = {}; skip_once_names = set()
    refresh_count = 0; refresh_disabled = False
    refresh_cap_paused = False
    # §350 血量事实：黑市帧 hp 读不到（面板遮挡），取
    # prepare 备战帧 condition_context 传入值，次选同
    # stage last_board；都无=None，decide 对买血商品
    # inspect 暂停不猜。店内买/卖血后本地跟踪增减。
    hp_tracked = None
    if isinstance(condition_context, dict):
        hp_tracked = condition_context.get("hp")
    if hp_tracked is None:
        _lb = getattr(game, "last_board", None)
        if _lb is not None and getattr(_lb, "stage", None) == stage:
            hp_tracked = getattr(_lb, "hp", None)
    _skip_logged = set()
    for _ in range(100):
        try:
            frame, layout = _perceive_two_frames(game, frame, stage)
        except LayoutUncertain as exc:
            _log("black_market_layout_uncertain", False, stage=stage,
                 reason=exc.reason, evidence=exc.evidence)
            from custom.core.pause import inspect_pause
            inspect_pause("black_market_layout_uncertain", game=game,
                           stage=stage, layout_reason=exc.reason,
                           evidence=exc.evidence)
            frame = game._observe()
            if _page_name(frame) != _gs.PAGE_BLACK_MARKET:
                return frame
            continue
        if layout is None:
            return frame
        goods = enrich_goods(frame, layout["goods"])
        evaluate_conditions(game, goods, stage, condition_context,
                            evaluated)
        skip_once_names.update(
            g["name"] for g in goods
            if g.get("skip_once")
            and g.get("condition_reason") == "user_skip_once")
        refresh_point = layout.get("refresh_point")
        gold = getattr(frame, "gold", None); hp = getattr(frame, "hp", None)
        _log("black_market_seen", True, stage=stage, gold=gold,
             hp=hp_tracked,
             goods=goods, refresh_point=refresh_point,
             refresh_count=refresh_count,
             exhausted=sorted(str(e) for e in exhausted), bought=bought)
        for g in goods:
            _skip_reason = None
            if g.get("name") == HP_GOOD \
                    and g.get("buy_policy") == "buy" \
                    and hp_tracked is not None \
                    and hp_tracked >= HP_FULL:
                _skip_reason = "hp_full"
            elif gold is not None \
                    and g.get("currency") == "gold" \
                    and g.get("price") is not None \
                    and g["price"] > gold and (
                        g.get("buy_policy") == "buy"
                        or g.get("buy_policy") == "conditional"):
                _skip_reason = "unaffordable"
            if _skip_reason and (g.get("section"), g.get("name"),
                                 _skip_reason) not in _skip_logged:
                _skip_logged.add((g.get("section"), g.get("name"),
                                  _skip_reason))
                _log("black_market_buy_skip", True, stage=stage,
                     name=g.get("name"), section=g.get("section"),
                     price=g.get("price"), gold=gold,
                     hp=hp_tracked, reason=_skip_reason)
        action, arg = decide(
            goods, gold=gold, hp=hp_tracked, exhausted=exhausted,
            refresh_available=bool(refresh_point) and not refresh_disabled,
            refresh_count=refresh_count)
        if action == "inspect" and arg in (
                "black_market_condition_unknown",
                "black_market_hp_unknown"):
            # §350 接管/自动弹出无备战帧上下文：不猜条件、
            # 不死暂停——关店回备战，prepare 采集上下文后
            # 主动重开再判（§349 残留的恢复路）。未知条件名
            # 与上下文 needed=None 仍走下方 inspect 暂停：
            # 只有上下文整体缺失才关店采集。
            _ctx_missing = arg == "black_market_hp_unknown" or any(
                g.get("condition_reason")
                == "condition_context_unknown" for g in goods)
            if _ctx_missing:
                _log("black_market_close_for_context", True,
                     stage=stage, reason=arg, gold=gold,
                     hp=hp_tracked)
                break
        if action == "inspect":
            # §145 未知商品先退避重读再暂停：05:18:35 8经验一时
            # price/currency/effect 全 null 判未知暂停，05:19:36
            # 又自恢复 known——感知一时漏读不该直接暂停。2/4 秒
            # 新鲜帧重读，仍未知才入库暂停定性，不猜效果。
            recovered = False
            # pending 是库政策待用户定，确定性状态，重读救不了，
            # 直接暂停；只有未知（感知一时漏读可能）才退避重读。
            for delay in ((2, 4) if arg == "black_market_unknown_good"
                          else ()):
                time.sleep(delay)
                frame = game._observe()
                if _page_name(frame) != _gs.PAGE_BLACK_MARKET:
                    return frame
                try:
                    frame, layout = _perceive_two_frames(game, frame, stage)
                except LayoutUncertain as exc:
                    _log("black_market_layout_uncertain", False,
                         stage=stage, reason=exc.reason,
                         evidence=exc.evidence)
                    from custom.core.pause import inspect_pause
                    inspect_pause("black_market_layout_uncertain",
                                   game=game, stage=stage,
                                   layout_reason=exc.reason,
                                   evidence=exc.evidence)
                    frame = game._observe()
                    if _page_name(frame) != _gs.PAGE_BLACK_MARKET:
                        return frame
                    recovered = True
                    break
                if layout is None:
                    return frame
                goods = enrich_goods(frame, layout["goods"])
                evaluate_conditions(game, goods, stage,
                                    condition_context, evaluated)
                skip_once_names.update(
                    g["name"] for g in goods
                    if g.get("skip_once")
                    and g.get("condition_reason") == "user_skip_once")
                refresh_point = layout.get("refresh_point")
                gold = getattr(frame, "gold", None)
                hp = getattr(frame, "hp", None)
                _log("black_market_unknown_reread", True, stage=stage,
                     delay=delay, goods=goods)
                action, arg = decide(
                    goods, gold=gold, hp=hp_tracked, exhausted=exhausted,
                    refresh_available=bool(refresh_point)
                    and not refresh_disabled,
                    refresh_count=refresh_count)
                if action != "inspect":
                    recovered = True
                    break
            if recovered:
                continue
            for g in goods:
                if g.get("name") and not g.get("known"):
                    ingest_unknown(frame, g)
            from custom.core.pause import inspect_pause
            inspect_pause(arg, game=game, stage=stage, gold=gold, hp=hp,
                           goods=goods)
            continue
        if action == "refresh":
            # §160 聘用书票据在备战席待开启时不连刷：关店回
            # 备战先开启（prepare 轮顶点击），黑市可再入口重开。
            try:
                _ticket = [lb for lb in frame.texts((350, 800, 1500, 1000))
                           if (lb.text or "").strip() == "开启"]
            except Exception:
                _ticket = []
            if _ticket:
                game._black_market_close_for_ticket = True
                _log("black_market_close_for_hire_ticket", True,
                     stage=stage, point=list(_ticket[0].point))
                action = "close"
            else:
                _log("black_market_refresh_click", True, stage=stage,
                 point=refresh_point, refresh_count=refresh_count,
                 gold=gold, hp=hp, goods=goods)
                _sensed = {}
                _intent_call(
                    game, frame, "black_market", "refresh",
                    lambda: game._tap(frame, tuple(refresh_point)),
                    pages={_gs.PAGE_BLACK_MARKET}, stage=stage,
                    sense=lambda _r: (time.sleep(0.8),
                                      game._observe())[1],
                    sensed=_sensed,
                    detail={"stage": stage,
                            "refresh_count": refresh_count})
                frame = _sensed["frame"]
                if _page_name(frame) != _gs.PAGE_BLACK_MARKET:
                    _log("black_market_refresh_left_market", True,
                         stage=stage, refresh_count=refresh_count)
                    return frame
                try:
                    after_layout = perceive_layout(frame)
                except LayoutUncertain as exc:
                    _log("black_market_layout_uncertain", False, stage=stage,
                         reason=exc.reason, evidence=exc.evidence,
                         after_refresh=True)
                    from custom.core.pause import inspect_pause
                    inspect_pause("black_market_layout_uncertain", game=game,
                                   stage=stage, layout_reason=exc.reason,
                                   evidence=exc.evidence)
                    frame = game._observe()
                    if _page_name(frame) != _gs.PAGE_BLACK_MARKET:
                        return frame
                    continue
                gold_after = getattr(frame, "gold", None)
                hp_after = getattr(frame, "hp", None)
                outcome, cost = refresh_outcome(
                    goods, after_layout["goods"], gold, gold_after, hp, hp_after)
                _log("black_market_refresh_result", outcome != "cost",
                     stage=stage, outcome=outcome, cost=cost,
                     refresh_count=refresh_count,
                     gold_before=gold, gold_after=gold_after,
                     hp_before=hp, hp_after=hp_after,
                     goods_before=goods, goods_after=after_layout["goods"],
                     refresh_point_after=after_layout.get("refresh_point"))
                if outcome == "cost":
                    # 按钮未标价却收费：停刷暂停定性，不连刷未知价。
                    refresh_disabled = True
                    from custom.core.pause import inspect_pause
                    inspect_pause("black_market_refresh_cost", game=game,
                                   stage=stage, cost=cost,
                                   gold_before=gold, gold_after=gold_after,
                                   hp_before=hp, hp_after=hp_after,
                                   goods=after_layout["goods"])
                    frame = game._observe()
                    if _page_name(frame) != _gs.PAGE_BLACK_MARKET:
                        return frame
                elif outcome == "refused":
                    refresh_disabled = True
                else:
                    refresh_count += 1
                continue
        if action == "close":
            if refresh_point and not refresh_disabled \
                    and refresh_count >= REFRESH_CAP \
                    and not refresh_cap_paused:
                refresh_cap_paused = True
                _log("black_market_refresh_cap_exhausted", False,
                     stage=stage, refresh_count=refresh_count, goods=goods)
                from custom.core.pause import inspect_pause
                inspect_pause("black_market_refresh_cap_exhausted",
                               game=game, stage=stage,
                               refresh_count=refresh_count, goods=goods)
                frame = game._observe()
                if _page_name(frame) != _gs.PAGE_BLACK_MARKET:
                    return frame
                continue
            consume_skip_once(skip_once_names)
            break
        good = goods[arg]; before = (gold, hp, good.get("name"))
        _log("black_market_buy_click", True, stage=stage, good=good,
             gold=gold, hp=hp)
        _sensed = {}
        _intent_call(
            game, frame, "black_market", "buy",
            lambda: game._tap(frame, tuple(good["point"])),
            pages={_gs.PAGE_BLACK_MARKET}, stage=stage,
            sense=lambda _r: (time.sleep(0.8), game._observe())[1],
            sensed=_sensed,
            detail={"stage": stage, "name": good.get("name"),
                    "section": good.get("section")})
        frame = _sensed["frame"]
        if _page_name(frame) != _gs.PAGE_BLACK_MARKET:
            bought.append(good["name"])
            _log("black_market_bought", True, stage=stage, good=good,
                 gold_before=gold, hp_before=hp_tracked,
                 gold_after=getattr(frame, "gold", None),
                 hp_after=getattr(frame, "hp", None), left_market=True)
            return frame
        # §350 拒绝横幅识别：满血点买血横幅「小队生命值
        # 已满」横贯卡面，OCR 读到即判 refused 记 exhausted
        # 继续决策（关店/其余商品），不进布局感知暂停。
        _banner = None
        try:
            for lb in frame.texts((400, 200, 1520, 420)):
                if "已满" in (lb.text or ""):
                    _banner = lb.text.strip()
                    break
        except Exception:
            _banner = None
        if _banner:
            exhausted.add((good["section"], good["name"]))
            _log("black_market_buy_refused", True, stage=stage,
                 good=good, gold=gold, hp=hp_tracked,
                 reason="refusal_banner", banner=_banner)
            continue
        try:
            frame, after_goods = _perceive_goods_backoff(
                game, frame, stage, "after_buy")
        except LayoutUncertain as exc:
            _log("black_market_layout_uncertain", False, stage=stage,
                 reason=exc.reason, evidence=exc.evidence,
                 after_buy=good.get("name"))
            from custom.core.pause import inspect_pause
            inspect_pause("black_market_layout_uncertain", game=game,
                           stage=stage, layout_reason=exc.reason,
                           evidence=exc.evidence,
                           after_buy=good.get("name"))
            frame = game._observe()
            if _page_name(frame) != _gs.PAGE_BLACK_MARKET:
                return frame
            continue
        if after_goods is None:
            return frame
        after_name = (after_goods[arg].get("name")
                      if arg < len(after_goods)
                      and after_goods[arg]["point"] == good["point"]
                      else None)
        after = (getattr(frame, "gold", None), getattr(frame, "hp", None),
                 after_name)
        if after != before:
            bought.append(good["name"])
            # §155 资源已变，旧拒绝结论作废：买血后卖血、卖血
            # 后买血都须可重试，不被 exhausted 锁死本轮进店。
            exhausted.clear()
            # §350 店内血量跟踪：买血 +10 封顶 100、卖血
            # （currency=hp）-price，满血门下一轮即生效。
            if hp_tracked is not None:
                if good.get("name") == HP_GOOD:
                    hp_tracked = min(HP_FULL, hp_tracked + 10)
                elif good.get("currency") == "hp" \
                        and good.get("price"):
                    hp_tracked = max(0, hp_tracked - good["price"])
            _log("black_market_bought", True, stage=stage, good=good,
                 gold_before=gold, hp_before=hp,
                 gold_after=after[0], hp_after=hp_tracked)
        else:
            exhausted.add((good["section"], good["name"]))
            _log("black_market_buy_refused", True, stage=stage, good=good,
                 gold=gold, hp=hp_tracked,
                 reason="no_resource_or_goods_change")
    _seen_this_process = True
    _log("black_market_dismiss_click", True, stage=stage, point=[12, 12],
         bought=bought, exhausted=sorted(str(e) for e in exhausted))
    return _intent_call(
        game, frame, "black_market", "close",
        lambda: game._dismiss_event_overlay(
            frame, lambda f: (12, 12),
            lambda f: _page_name(f) in _prep_overlay_names()
                or _page_name(f) == _gs.PAGE_BOARD,
            "关闭黑市商店后未确认返回备战"),
        pages={_gs.PAGE_BLACK_MARKET}, stage=stage,
        target_pages=_prep_overlay_names() | {_gs.PAGE_BOARD},
        detail={"stage": stage, "bought": list(bought)})


def _prep_overlay_names():
    from custom.core.play_step import PREP_OVERLAY_NAMES
    return PREP_OVERLAY_NAMES - {_gs.PAGE_BLACK_MARKET}
