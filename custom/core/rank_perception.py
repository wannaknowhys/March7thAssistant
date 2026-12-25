"""§127 rank 感知端读取（2026-12-15 用户指路）。

病根（§126）：rank 不是每轮感知状态，是开局职级页一次性写内存的
事件记录，重启接管中途对局恒 None，守卫恒关。§126 的落盘/配置
推导只是过渡——推导不许冒充证据（用户纲领：未知在感知端消灭）。

感知路径（用户实拍）：备战页顶部关卡进度条的节点圆圈可点，
点开节点详情面板，面板左下角一条写明
「标准博弈 | A0 黑铁1 | 敌人难度 1」——职级就在画面上。
已过去的关卡无法再次点击，只能点当前/未来节点；进度条末端
boss 节点恒为当前（终局）或未来（其余时候），故恒点末端节点
(1355,63)（3-1 备战截图实测 boss 圆心，亮像素 bbox
x1332-1378/y40-86），不依赖当前 stage 在进度条上的位置，
也不依赖本位面节点数（7/9 端点不变）。

原子契约：单意图（读 rank）+ 单输入（点节点）+ 正证据
（面板 OCR 三件齐：标准博弈 + A<档> + 敌人难度<数>）+
有界退避（2/4 秒新鲜帧重读面板，面板开着不重复点）；
读到后关面板并验关，关不掉/读不到一律 inspect_pause +
截图，不猜、不落回推导。

§128 freerun 实机修正（2026-12-15 02:59 首跑三处全错）：
① OCR 把 A0 读成 AO（字母 O），解析须认 AO=0 档；
② 点节点开的是整页「位面详情」，再点节点/点空白都关不掉，
关法是右上角 X (1855,63)；
③ fresh 帧不能走 _fresh_frame(_wait->_observe)：详情页
Page.UNKNOWN 会触发未知页退避+pause，感知中途自停。fresh
直走 CurrencyWars._capture() 绕开页面分类，只取 OCR 文本。
每进程首个 BOARD 轮读一次，写入 game._custom_rank 后
resolve_rank 走 observed 并落盘（落盘自此只是观测缓存，
不再是恢复来源——重启必重读画面）。
"""

import re
import time

# 末端 boss 节点圆心（实测，见模块头）。当前/未来恒可点。
NODE_POINT = (1355, 63)
# 面板左下角职级条在下半屏；OCR 读下半屏全部文本再解析，
# 不写死职级条 ROI（面板布局随节点类型变，文本锚点不变）。
PANEL_AREA = (0, 480, 1920, 1080)
# 关面板落点：位面详情页右上角 X（§128 实机：再点节点与
# 点空白 (960,170) 均关不掉，整页详情只有 X 能关）。
CLOSE_POINT = (1855, 63)

_PAT_TIER = re.compile(r"A\s*([0-9O])\b")  # §128: AO 即 A0 的 OCR 误读
_PAT_ENEMY = re.compile(r"敌人难度\s*[:：]?\s*([0-9]{1,2})")
_PAT_SUB = re.compile(r"(黑铁|青铜|白银|黄金|铂金|钻石|大师|宗师|王者|冰钛)\s*([0-9])")
# §515 新赛季面板职级条只写「标准博弈 冰钛1」，无 A 档/敌人难度
# （2026-12-24 朋友号 1-1 位面详情截图实证）。档名->档号只收
# 已证：黑铁=A0（§127 面板原文）、冰钛=A4（截图+职级表核对）；
# 其余档名首遇仍 pause 拿证据再加，不猜。敌人难度画面没给记
# None，不编造（resolve_rank 接受 tier-only 观测）。
_TIER_BY_SUB = {"黑铁": 0, "冰钛": 4}


def parse_rank_texts(texts):
    """面板 OCR 文本 -> (rank_tier, enemy_rank, detail) 或 None。

    三件齐才认：标准博弈（面板身份）+ A<档>（职级档）+
    敌人难度<数>（守卫与拨档口径的 enemy_rank）。黑铁1 之类
    段位小级只记 detail 不参与判定（档与难度都直读，不靠
    段位名映射编造）。任一缺失返 None，调用方退避/暂停。
    """
    joined = " ".join(str(t or "") for t in texts)
    if "标准博弈" not in joined:
        return None
    detail = {"raw": joined[:200]}
    m_sub = _PAT_SUB.search(joined)
    if m_sub:
        detail["sub_rank"] = m_sub.group(1) + m_sub.group(2)
    m_tier = _PAT_TIER.search(joined)
    m_enemy = _PAT_ENEMY.search(joined)
    if m_tier and m_enemy:
        tier_tok = m_tier.group(1)
        return (0 if tier_tok == "O" else int(tier_tok),
                int(m_enemy.group(1)), detail)
    # §515 档名形态：标准博弈 + 已证档名<小级>，enemy=None。
    if m_sub and m_sub.group(1) in _TIER_BY_SUB:
        return (_TIER_BY_SUB[m_sub.group(1)], None, detail)
    return None


def _panel_texts(frame):
    try:
        return [getattr(lab, "text", "") or ""
                for lab in frame.texts(PANEL_AREA)]
    except Exception:
        return []


def _panel_open(frame):
    return any("标准博弈" in t for t in _panel_texts(frame))


def _capture_fresh(game, wait_s):
    """新鲜帧直走 _capture（§128）：详情页 UNKNOWN 不进
    _observe 的未知页退避/pause 链，只取 OCR 文本证据。"""
    try:
        time.sleep(wait_s)
        from tasks.weekly.currency_wars import CurrencyWars
        return CurrencyWars._capture()
    except Exception:
        return None


def perceive_rank(game, frame, stage, click=None, fresh=None,
                  log=None, pause=None, sleep=None):
    """点末端节点读 rank -> (tier, enemy, closed_frame)。

    失败（点击未发出/面板读不到/关不掉）一律 pause 后抛
    RuntimeError，绝不返回推导值。click/fresh/log/pause/sleep
    可注入供离线测试；live 缺省走 click_point 回执、
    _capture_fresh 新鲜帧、_log、inspect_pause。
    """
    if click is None or log is None:
        from custom.core import coin_actions as _ca
        click = click or _ca.click_point
        log = log or _ca._log
    if fresh is None:
        fresh = _capture_fresh
    if pause is None:
        from custom.core.pause import inspect_pause as pause
    sleep = sleep or time.sleep

    def _fail(reason, **detail):
        log("rank_perceive", False, stage=stage, reason=reason, **detail)
        pause("rank_perceive_" + reason, game=game, stage=stage, **detail)
        raise RuntimeError("rank_perceive_" + reason)

    # §179 不包裹：click 是注入的 click_point（他文件执行器，
    # 内含子意图）；本文件无裸 game._tap/_action/上游域执行器。
    # 面板读出+关面板复核即本层后置契约，失败 pause+抛不变。
    receipt = click(NODE_POINT, settle=1.0, label="rank_node")
    if not receipt.get("ok"):
        _fail("click_failed", point=list(NODE_POINT),
              error=receipt.get("error"))

    parsed = None
    panel = None
    for wait_s in (0, 2, 4):
        if wait_s:
            sleep(wait_s)
        panel = fresh(game, 0)
        if panel is None:
            continue
        parsed = parse_rank_texts(_panel_texts(panel))
        if parsed is not None:
            break
        log("rank_perceive_reread", False, stage=stage, wait_s=wait_s,
            texts=[t for t in _panel_texts(panel) if t][:12])
    if parsed is None:
        _fail("panel_unreadable", point=list(NODE_POINT))
    tier, enemy, detail = parsed

    # 关面板并验关：点右上角 X -> 新鲜帧无面板文本才算关；
    # 仍开再点一次 X 再验；两次关不掉 pause（详情页盖着
    # 棋盘继续跑等于盲跑）。关掉后交回关闭帧，调用方为准。
    closed = None
    for point, label in ((CLOSE_POINT, "rank_panel_close"),
                         (CLOSE_POINT, "rank_panel_close_retry")):
        receipt = click(point, settle=1.0, label=label)
        if not receipt.get("ok"):
            continue
        cand = fresh(game, 0)
        if cand is not None and not _panel_open(cand):
            closed = cand
            break
        log("rank_panel_close_retry", False, stage=stage,
            point=list(point))
    if closed is None:
        _fail("panel_close_failed", rank_tier=tier, enemy_rank=enemy)

    log("rank_perceive", True, stage=stage, rank_tier=tier,
        enemy_rank=enemy, sub_rank=detail.get("sub_rank"),
        point=list(NODE_POINT))
    return (tier, enemy, closed)
