"""§226 标题 OCR UI 分类：顶部标题是页面身份的强证据。

用户 2026-12-17 定：所有商店/选择页顶部都有自己的标题
（简易武装箱、黑市主理人、补给阶段、投资环境……），
感知/UI status 应加标题 OCR 判 UI 分类，不再只靠原生
Page 瀑布一个名字定全屏。

事故样本（2026-12-17 04:26:05，1-9 简易武装箱）：
原生 page=节点选择、标题=简易武装箱都读对了，但执行层
_action 的 action_context=(page, stage, choice) 里 stage
在入口帧读成 None、轮询帧读成 1-9，same_context 恒假，
locate 永不执行，8 秒 sent=0 超时暂停。同 stage 第一只箱
04:25:40 stage=1-9 稳定就成功。标题 kind 才是这类浮层
的稳定身份，stage 读数跳变不代表浮层换了。

口径：
- 标题区复用原生 CHOICE_TITLE=(555,38,1370,215)：实测
  样本标题全落此区（武装箱 y~60、黑市主理人 y~70、
  银狼控制台 y~75+副标题 y~140、投资环境 y~100、
  补给阶段 y~155）。区外同名标签（左侧羁绊栏
  「黑市主理人」x~180）不入区，不误认。
- 映射表单一来源在本文件，标题文本归一后按长名优先
  子串命中；多 kind 同现=冲突，kind 记 None 不选边。
- 标题读不到返 kind=None，维持现有 Page 分类路径，
  不降级误判；标题确知但与 Page 期望冲突时只记录
  conflict 供消费方 fail-closed，不在感知层静默选边。
- 普通商店/限时商店无顶部标题（2026-12-17 商店截图
  实测只有面板），不在映射表，靠既有 shop_open/
  provenance 路径，标题分类不冒充覆盖。
"""

import re

TITLE_REGION = (555, 38, 1370, 215)

TITLE_KINDS = (
    ("阿哈简易武装箱", "armament_box_aha_simple"),
    ("阿哈完整武装箱", "armament_box_aha_full"),
    ("阿哈进阶武装箱", "armament_box_aha_advanced"),
    ("阿哈特权武装箱", "armament_box_aha_privilege"),
    ("简易武装箱", "armament_box_simple"),
    ("完整武装箱", "armament_box_full"),
    ("进阶武装箱", "armament_box_advanced"),
    ("特权武装箱", "armament_box_privilege"),
    ("武装箱", "armament_box"),
    ("选择1件简易装备", "armament_box_aha_simple"),
    ("黑市主理人", "black_market"),
    ("请选择一个骇入效果", "silver_wolf_console"),
    ("请选择骇入效果", "silver_wolf_console"),
    ("我来当策划", "silver_wolf_console"),
    ("珠珠鱼的幸运宝库", "treasury"),
    ("珠珠鱼宝库", "treasury"),
    ("开拓商店", "rail_shop"),
    ("补给阶段", "supply"),
    ("请选择投资策略", "investment_strategy"),
    ("投资策略", "investment_strategy"),
    ("投资环境", "investment_env"),
    ("遭遇节点", "encounter"),
    ("奇兽花园", "garden"),
    ("机心巧匠改装", "svarog_modification"),
    ("苍龙濯世", "dragon_cleanse"),
    ("梦境交织共舞", "dream_weave"),
    ("梦境交织", "dream_weave"),
    ("巡海游侠任命", "ranger_appointment"),
    # §340 裸词「巡海游侠」是羁绊名不是标题：商店卡
    # （不死途）羁绊文案在标题区命中，普通商店误判
    # 任命页首遇暂停（13:21:57 实锤），只认全称。
    ("主角光环与奇遇详情", "halo_info"),
    ("选择主角光环", "halo"),
    ("请选择主角", "halo"),
    ("主角光环", "halo"),
    ("幕后茶歇", "tea"),
    ("从师", "halo_mentor"),
    ("员工招募书", "hire_ticket"),
    ("员工聘用书", "hire_ticket"),
    ("专家邀请函", "hire_ticket"),
    ("奇遇伙伴", "partner_choice"),
    ("选择奇遇", "partner_choice"),
    ("奇遇效果", "partner_choice"),
    ("星徽秘典", "emblem_codex"),
    ("选择装备", "equipment_reward"),
    # §486 双龙吟羁绊选择：只认副标题全称，不认裸词
    # 「双龙吟」（羁绊名，商店卡文案/左栏同名，§340
    # 巡海游侠同类误判前科）；副标题落标题区 y~125。
    ("请选择一个羁绊加入", "bond_choice"),
)

KIND_PAGES = {
    "armament_box_simple": {"节点选择", "备战"},
    "armament_box_aha_simple": {"节点选择", "备战"},
    "armament_box_full": {"节点选择", "备战"},
    "armament_box_aha_full": {"节点选择", "备战"},
    "armament_box_advanced": {"节点选择", "备战"},
    "armament_box_aha_advanced": {"节点选择", "备战"},
    "armament_box_privilege": {"节点选择", "备战"},
    "armament_box_aha_privilege": {"节点选择", "备战"},
    "armament_box": {"节点选择", "备战"},
    "black_market": {"黑市商店"},
    "silver_wolf_console": {"骇入效果"},
    "treasury": {"珠珠鱼宝库"},
    "rail_shop": {"开拓商店"},
    "supply": {"节点选择"},
    "investment_strategy": {"节点选择"},
    "investment_env": {"节点选择"},
    "encounter": {"节点选择", "备战"},
    "garden": {"奇兽花园"},
    "svarog_modification": {"机心巧匠改装"},
    "dragon_cleanse": {"苍龙濯世"},
    "dream_weave": {"梦境交织共舞"},
    "ranger_appointment": {"巡海游侠任命"},
    "halo": {"主角光环", "节点选择"},
    "halo_info": {"主角光环与奇遇详情"},
    "halo_mentor": {"从师"},
    "tea": {"幕后茶歇"},
    "hire_ticket": {"节点选择"},
    "partner_choice": {"节点选择"},
    "emblem_codex": {"节点选择"},
    "equipment_reward": {"节点选择"},
    "bond_choice": {"备战", "节点选择"},
}


def normalize_title(text):
    return re.sub(r"[\s·•・:：?？()（）【】「」『』]", "",
                  str(text or ""))


def kind_for_title(text):
    """单个标题文本 -> kind 或 None（长名优先子串）。"""
    norm = normalize_title(text)
    if not norm:
        return None
    if re.fullmatch(r"[1-5]费聘用书", norm):
        return "hire_ticket"
    for pattern, kind in TITLE_KINDS:
        if pattern in norm:
            return kind
    return None


def classify_title(frame):
    """帧 -> 标题分类 dict（感知单一来源）。

    返 {title_text, title_kind, source, confidence, point,
    raw_texts, conflict}。读不到标题 title_kind=None、
    source=None；多 kind 同现 conflict=[kind...] 且
    title_kind=None，不选边。frame.choice 是原生已读的
    标题，标题区 OCR 无命中时作第二路（source 标明）。
    """
    result = {"title_text": None, "title_kind": None,
              "source": None, "confidence": None,
              "point": None, "raw_texts": [], "conflict": []}
    if frame is None:
        return result
    try:
        labels = list(frame.texts(TITLE_REGION) or [])
    except Exception:
        labels = []
    hits = []
    for lb in labels:
        text = str(getattr(lb, "text", "") or "").strip()
        if not text:
            continue
        result["raw_texts"].append(text)
        kind = kind_for_title(text)
        if kind:
            hits.append((kind, text, lb))
    if not hits:
        choice = getattr(frame, "choice", None)
        if isinstance(choice, str) and choice:
            kind = kind_for_title(choice)
            if kind:
                result.update(title_text=choice, title_kind=kind,
                              source="frame_choice")
        return result
    kinds = sorted({k for k, _t, _lb in hits})
    if len(kinds) > 1:
        result["conflict"] = kinds
        result["source"] = "title_ocr_conflict"
        return result
    kind, text, lb = hits[0]
    result.update(
        title_text=text, title_kind=kind, source="title_ocr",
        confidence=getattr(lb, "confidence", None),
        point=list(lb.point) if getattr(lb, "point", None)
        else None)
    return result


def title_agrees(title, page):
    """标题分类与原生 page 是否相容。

    无标题 kind（含冲突）返 None（无证据，不判）；page
    未知/冲突返 None；相容 True；确知冲突 False。"""
    if not isinstance(title, dict):
        return None
    kind = title.get("title_kind")
    if not kind or page in (None, "未知页面", "识别冲突"):
        return None
    pages = KIND_PAGES.get(kind)
    if pages is None:
        return None
    return page in pages


# §308 模态选择浮层集：标题确知即浮层盖住棋盘，棋盘
# 星级门不得在其上跑（20:01 1-3 银狼控制台盖前排、
# 原生 page 判备战，front3 星级不可读误触发
# unknown_gate）。只收有专用 handler 路由的 kind；
# 黑市/开拓商店是商店 provenance 路、光环详情/从师
# 非选择浮层，不入。投资环境残留形态单列下。
MODAL_OVERLAY_KINDS = frozenset({
    "investment_strategy", "encounter", "silver_wolf_console",
    "garden", "halo", "emblem_codex", "supply",
    "partner_choice", "hire_ticket", "equipment_reward",
    "svarog_modification", "dragon_cleanse", "dream_weave",
    "ranger_appointment", "treasury", "bond_choice",
})


def choice_overlay_kind(frame, page=None):
    """§245/§255/§308 选择浮层强证据单点：标题 kind 定
    身份，先于原生 page。

    模态浮层均无棋盘信息面板残留形态，标题确知即浮层
    在场，原生 page 判备战也算（02:41 投资、12:27 遭遇、
    20:01 控制台三度盖住棋盘误触发 unknown_gate）。
    投资环境有棋盘信息面板残留形态（原生注释实测），
    page=备战时不认浮层，其余页标题确知才认。冲突/
    读不到返 None，不猜。"""
    kind = classify_title(frame).get("title_kind")
    # §340 原生页确知商店时标题区被商店卡文案污染
    # （羁绊名/卡名），标题 kind 与商店页不相容不覆盖
    # 路由；相容 kind（KIND_PAGES 含商店）才认。
    if page == "商店" and "商店" not in KIND_PAGES.get(kind, set()):
        return None
    if kind in MODAL_OVERLAY_KINDS:
        return kind
    if str(kind or "").startswith("armament_box"):
        return kind
    if kind == "investment_env" and page != "备战":
        return kind
    return None


# §407 商店弹窗遮棋盘集：开拓/黑市商店以弹窗形态盖住
# 前排时原生 page 仍判备战（19:38:24 3-5 开拓商店 0
# 代币弹窗盖前排，front1 千冶·刃星级不可读误触发
# unknown_gate）。§308 时因 provenance 路不入模态集，
# 但星级门同样不得在其上跑：标题确知即先路由商店
# handler 处理/关店，新鲜无遮挡帧再跑星级门（延后
# 重读，不跳槽、不放宽阈值）。
OCCLUDING_SHOP_KINDS = frozenset({"rail_shop", "black_market"})


def occluding_shop_kind(frame, page=None):
    """商店弹窗盖棋盘强证据：标题 kind 为开拓/黑市商店
    即返 kind。page=商店时标题区被卡文案污染不认
    （§340 同口径）；冲突/读不到返 None 不猜。"""
    kind = classify_title(frame).get("title_kind")
    if page == "商店":
        return None
    if kind in OCCLUDING_SHOP_KINDS:
        return kind
    return None


def investment_overlay_kind(frame, page=None):
    """§245 兼容包装：只认投资两类浮层，遭遇不入。

    handle_investment 身份判定仍只问投资页；路由/守卫/
    星级门统一走 choice_overlay_kind 单点。"""
    kind = choice_overlay_kind(frame, page)
    if kind in ("investment_strategy", "investment_env"):
        return kind
    return None


def same_title_kind(frame, kind):
    """执行 same_view 谓词：当前帧标题 kind 仍是 kind。

    浮层身份只认标题，不认 stage 读数（§226 事故：
    stage None->1-9 跳变使 action_context 恒不一致）。
    标题读不到/冲突返 False，执行层等下一帧不盲点。"""
    if not kind:
        return False
    return classify_title(frame).get("title_kind") == kind
