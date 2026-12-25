"""游戏状态机 `GameState`（状态机重构步骤 8，三层分离的中间层）。

`GameState` 是一个模型，不是决策者：每轮由感知重建，只回答“现在局面是
什么”，不回答“该怎么办”。分两面——**UI 状态**（现在哪个页面、开了什么
弹窗、当前选哪张卡）与**游戏数据状态**（stage、等级、金币、血量、队伍、
背包、持币、环境/策略）；两面都从同一帧来，数据面离不开 UI 面（无 API，
全从像素读），不是两台机器，是一个游戏状态的两个面。决策层两个面都要
读：数据面拿来做决策，UI 面拿来当门（能不能动手先看 UI 状态允不允许）。

快照语义（Guardrail）：`GameState` 必须是每轮由感知重建的快照，不能是
存下来慢慢改的状态（原则 4：感知是唯一状态来源）；`derive_game_state`
每次返回全新对象，只含不可变标量（字符串/数字/元组），不持有对局内可
变对象的引用（board.slots 只取 unit 名元组，不挂 slots 本身）。只有学
到的事实（合成失败计数、EQUIP_FAIL_LIMIT 这类）才显式地跨轮带——调用方以
`learned=` 显式传入，`derive_game_state` 只做浅拷贝进快照，不替调用方
记住（`learned` 的值请传不可变对象）。

零依赖：本模块不 import 任何模块（不 import custom、不 import 上游），
只读传入的 `game`/`frame`/`board` 对象的属性（全部 try/except 兜底，
读不到即 None）。页名用 `Page.value` 的中文串比对（见下常量，来源
`tasks/weekly/currency_wars_ui.py` 的 Page 枚举），不 import Page。
env/strategy/target 三处上下文（ChoiceMachine 的显式状态与
hooks.CURRENT_TARGET）只在 `derive_game_state` 内懒 import 读取，失败
即 None，不影响模块加载（懒 import）。

`derive_match_progress` 是组合框架的基础表（纯函数，读游戏状态定决策
状态）：page in (HOME, WEEKLY) → DONE；page in (NODE_RESULT,
MATCH_RESULT) → RESULT；stage == "3-7" → FINAL；stage in (None, "1-1")
且 target 未定 → OPENING；其余 → PLAYING；ui/data 任一面不知道 →
UNKNOWN。基础表不知道 abandon/stall/env/恢复的存在。
"""

# ---- 页名（Page.value 的中文串，来源 currency_wars_ui.py 的 Page 枚举）----
PAGE_UNKNOWN = "未知页面"
PAGE_CONFLICT = "识别冲突"
PAGE_HOME = "入画奇航首页"
PAGE_MODES = "模式选择"
PAGE_RANK = "职级选择"
PAGE_END_MATCH_CONFIRM = "结束旧对局确认"
PAGE_WEEKLY = "积分奖励"
PAGE_REWARD_RECEIPT = "奖励展示"
PAGE_REWARD_LIMIT = "助燃券容量提示"
PAGE_BOARD = "备战"
PAGE_EMPTY_FRONT = "前台未部署提示"
PAGE_BENCH_FULL = "备战席溢出"
PAGE_SHOP = "商店"
PAGE_TIMED_SHOP = "限时商店"
PAGE_RAIL_SHOP = "开拓商店"
PAGE_BLACK_MARKET = "黑市商店"
PAGE_DETAIL = "角色详情"
PAGE_PARTNER_DETAIL = "奇遇伙伴详情"
PAGE_EQUIPMENT = "装备推荐"
PAGE_CHOICE = "节点选择"
PAGE_TREASURY = "珠珠鱼宝库"
PAGE_DANCE = "梦境交织共舞"
PAGE_RANGER = "巡海游侠任命"
PAGE_SVAROG_MODIFICATION = "机心巧匠改装"
PAGE_DRAGON_CLEANSE = "苍龙濯世"
PAGE_GARDEN = "奇兽花园"
PAGE_HACK = "骇入效果"
PAGE_HALO = "主角光环"
PAGE_HALO_DETAIL = "主角光环角色详情"
PAGE_HALO_REPLACE = "替换已有光环提示"
PAGE_HALO_MENTOR = "从师"
PAGE_HALO_TIP = "重选光环提示"
PAGE_HALO_INFO = "主角光环与奇遇详情"
PAGE_TEA = "幕后茶歇"
PAGE_CONFIRM_FIGHT = "出战确认"
PAGE_REVEAL = "节点说明"
PAGE_OPENING_INTRO = "开局预览"  # §113 本场对局首领/本局奇遇/下一步
PAGE_BOSS_PREVIEW = "强敌来袭"  # §174 每面 boss 关前预告横幅（custom 合成状态）
PAGE_SYNTH_DIALOG = "合成确认"  # §175 合成确认弹窗模态子状态（覆盖层，不提升 page）
PAGE_BATTLE = "战斗"
PAGE_NODE_RESULT = "节点结算"
PAGE_MATCH_RESULT = "对局结算"
PAGE_DISCONNECTED = "云游戏中断"

# 已知页：Page 枚举的全部值，除去“未知页面”“识别冲突”（认不出是什么屏）。
KNOWN_PAGE_NAMES = frozenset({
    PAGE_HOME, PAGE_MODES, PAGE_RANK, PAGE_END_MATCH_CONFIRM, PAGE_WEEKLY,
    PAGE_REWARD_RECEIPT, PAGE_REWARD_LIMIT, PAGE_BOARD, PAGE_EMPTY_FRONT,
    PAGE_BENCH_FULL, PAGE_SHOP, PAGE_TIMED_SHOP, PAGE_RAIL_SHOP,
    PAGE_BLACK_MARKET, PAGE_DETAIL, PAGE_PARTNER_DETAIL, PAGE_EQUIPMENT,
    PAGE_CHOICE, PAGE_TREASURY, PAGE_DANCE, PAGE_RANGER,
    PAGE_SVAROG_MODIFICATION, PAGE_DRAGON_CLEANSE, PAGE_GARDEN, PAGE_HACK,
    PAGE_HALO, PAGE_HALO_DETAIL, PAGE_HALO_REPLACE, PAGE_HALO_MENTOR,
    PAGE_HALO_TIP, PAGE_HALO_INFO, PAGE_TEA, PAGE_CONFIRM_FIGHT,
    PAGE_REVEAL, PAGE_OPENING_INTRO, PAGE_BOSS_PREVIEW, PAGE_BATTLE,
    PAGE_NODE_RESULT, PAGE_MATCH_RESULT,
    PAGE_DISCONNECTED,
})

# 弹窗页：Page 枚举里以弹层/提示为主的页（主画面上的覆盖层，不是主屏）。
# “开了什么弹窗”只能从 page 推导（frame 上没有单独的弹窗属性），故以页
# 名判定；主屏（备战/商店/节点选择等）的 modal 为 None。
MODAL_PAGE_NAMES = frozenset({
    PAGE_DETAIL, PAGE_PARTNER_DETAIL, PAGE_EQUIPMENT, PAGE_EMPTY_FRONT,
    PAGE_BENCH_FULL, PAGE_END_MATCH_CONFIRM, PAGE_HALO_DETAIL,
    PAGE_HALO_REPLACE, PAGE_HALO_TIP, PAGE_HALO_MENTOR, PAGE_HALO_INFO,
    PAGE_REWARD_RECEIPT, PAGE_REWARD_LIMIT, PAGE_CONFIRM_FIGHT,
})

# §163 商店子状态进 UIState：页名定种类；普通商店面板开在备战页上时
# page 可能仍是备战，靠 frame.shop_open 补 normal。种类串是 UI status
# 的稳定词表，handler/巡查 log 共用，不再各处拿页名猜商店。
SHOP_NORMAL = "normal"
SHOP_TIMED = "timed"
SHOP_RAIL = "rail"
SHOP_BLACK_MARKET = "black_market"
SHOP_EQUIPMENT = "equipment"
SHOP_KIND_BY_PAGE = {
    PAGE_SHOP: SHOP_NORMAL,
    PAGE_TIMED_SHOP: SHOP_TIMED,
    PAGE_RAIL_SHOP: SHOP_RAIL,
    PAGE_BLACK_MARKET: SHOP_BLACK_MARKET,
    PAGE_EQUIPMENT: SHOP_EQUIPMENT,
}
SHOP_KINDS = frozenset(SHOP_KIND_BY_PAGE.values())

# §173 商店 provenance（来源）词表：商店开着本身不是异常，异常是
# 来源判定不了。游戏自发 UI 流动（打完/节点结算/选择/事件节点
# 完成之后自动展开普通或特殊商店，2026-12-15 17:23 1-2 命中局
# 长线利好实锤：1-1 收店→出战→过渡帧→1-2 普通商店自开、真珠
# 在店，§163 门首触发暂停）是预期转场；prepare 主动开店也是
# 预期。provenance 不从当前帧猜：转场节点完成时在 game 上武装
# 一次性预期（_shop_expectation，shop_status.arm_shop_expectation），
# 商店出现时按种类+stage 匹配消费；无匹配预期（重启接管落在
# 商店、误点、弹层串）即 unknown，维持 §163 暂停留现场。
SHOP_PROV_PREPARE_OPENED = "prepare_opened"
SHOP_PROV_AUTO_AFTER_BATTLE = "auto_after_battle"
SHOP_PROV_AUTO_AFTER_NODE_RESULT = "auto_after_node_result"
SHOP_PROV_AUTO_AFTER_CHOICE = "auto_after_choice"
SHOP_PROV_AUTO_AFTER_REVEAL = "auto_after_reveal"
SHOP_PROV_AUTO_AFTER_EVENT = "auto_after_event"
# §189 黑市是盖在备战/普通商店上的顶层弹层：关黑市后游戏
# 自发露出/重展开普通商店（02:07、02:12 两次同型暂停实锤），
# 这是 UI 层叠状态转移，来源记 black_market_close_reveal。
SHOP_PROV_BLACK_MARKET_CLOSE_REVEAL = "black_market_close_reveal"
# §335 位面转场（1-9->2-1 / 2-7->3-1）：先落下一面首节点备战、
# 普通商店延迟数秒自开（03:15:20 备战无店 -> 03:15:30 开店实锤），
# 原转场预期被一轮备战过期清掉。只认下一面首节点 normal、
# exact stage，且只多活一轮备战，见 shop_status/play_step。
SHOP_PROV_AUTO_AFTER_PLANE_TRANSITION = "auto_after_plane_transition"
NEXT_PLANE_FIRST_STAGE = {"1-9": "2-1", "2-7": "3-1"}
# §362 招募（补给阶段）完成转场（2026-12-19 19:20:59 2-3
# recruit_pick 选爻光 -> 19:21:01 2-4 普通商店自开
# provenance=unknown 暂停实锤）：招募在 prepare 轮内完成，
# 通用 auto_after_choice 预期被同轮 board 过期清除，下一
# 节点商店没人登记来源。窄预期只认下一节点 normal、
# exact stage、多活一轮备战，见 choice_machine/shop_status。
SHOP_PROV_AUTO_AFTER_RECRUIT = "auto_after_recruit"
# §394 战斗结算推进下一节点延迟开店（2026-12-20 14:51:28
# 3-5 败血100->74、结算落 3-6 备战收奖励一轮后普通商店
# 自开 provenance=unknown 暂停实锤）：通用转场预期被备战
# 一轮过期清除，商店随后才自开。结算落下一节点备战时
# 武装窄预期：只认该节点 normal、exact stage、多活一轮
# 备战，见 shop_status/play_step。
SHOP_PROV_AUTO_AFTER_BATTLE_RESULT = "auto_after_battle_result"
SHOP_PROV_UNKNOWN = "unknown"

# §174 强敌来袭预告 provenance：每面 boss 关（标准博弈
# 1-9/2-7/3-7）前游戏自发插入预告横幅（点击空白继续），
# 是预期状态转移不是异常（用户 2026-12-15 17:54 定）。
# 转场节点完成落 boss 节点/boss 前节点出发时武装一次性
# 预期（_boss_preview_expectation，boss_preview_page 武装/
# 消费）；重启接管落在横幅靠双锚定强证据 takeover 路。
BOSS_STAGES = frozenset({"1-9", "2-7", "3-7"})
PRE_BOSS_STAGE_BY_BOSS = {"1-9": "1-8", "2-7": "2-6", "3-7": "3-6"}
BOSS_STAGE_BY_PRE_BOSS = {v: k for k, v in PRE_BOSS_STAGE_BY_BOSS.items()}
BOSS_PREV_EXPECTED = "expected_before_boss"
BOSS_PREV_TAKEOVER = "takeover_double_anchor"


def _stage_key(stage):
    """'1-2' -> (1, 2)；读不到/形状不对返 None（不猜）。"""
    if not isinstance(stage, str):
        return None
    parts = stage.split("-")
    if len(parts) != 2:
        return None
    try:
        return (int(parts[0]), int(parts[1]))
    except ValueError:
        return None


def next_stage(stage):
    """下一节点 stage（1-9->2-1、2-7->3-1、3-7->None）；
    读不到/形状不对返 None（不猜）。"""
    key = _stage_key(stage)
    if key is None:
        return None
    plane, node = key
    last = {1: 9, 2: 7, 3: 7}.get(plane)
    if last is None or node < 1 or node > last:
        return None
    if node < last:
        return "%d-%d" % (plane, node + 1)
    if plane >= 3:
        return None
    return "%d-1" % (plane + 1)


def _stage_is_current_or_next(armed_stage, stage):
    """预期 stage 有效窗：武装时 stage 本身或紧邻下一节点
    （打完 1-1 商店在 1-2 自开；1-7→2-1 跨面同理）。
    任一读不到（None）不因 stage 否决——种类匹配仍要过，
    stage 缺失是感知读数问题不是来源证据。"""
    armed = _stage_key(armed_stage)
    current = _stage_key(stage)
    if armed is None or current is None:
        return True
    if current == armed:
        return True
    plane, node = armed
    # §291 节点序：一面 1-1..1-9、二面 2-1..2-7、三面
    # 3-1..3-7，boss 节点后跨面。旧口径 node<7 把
    # 1-7 下一误算 2-1，1-8 商店会被误判 unknown。
    last = {1: 9, 2: 7, 3: 7}.get(plane, 7)
    nxt = (plane, node + 1) if node < last else (plane + 1, 1)
    return current == nxt


def shop_provenance_for(game, kind, stage):
    """当前商店的 provenance 纯判定（peek，不消费预期）。

    无商店（kind None）返 None；有商店且 game 上一次性预期
    种类+stage 匹配返预期 source；否则 unknown。消费/清预期
    在 shop_status.gate_shop，derive 只读不改状态。"""
    if kind is None:
        return None
    exp = _attr(game, "_shop_expectation") if game is not None else None
    if isinstance(exp, dict):
        kinds = exp.get("kinds")
        # §189 exact_stage 预期（黑市关店露出）只认同 stage，
        # stage 读不到也不放行——露出转移发生在同一节点内，
        # 跨节点/读不到都不是这条证据链。
        stage_ok = (exp.get("stage") == stage if exp.get("exact_stage")
                    else _stage_is_current_or_next(exp.get("stage"), stage))
        if (isinstance(kinds, (set, frozenset, tuple, list))
                and kind in kinds and stage_ok):
            source = exp.get("source")
            if isinstance(source, str) and source:
                return source
    return SHOP_PROV_UNKNOWN


# §169 刷新子状态统一：千星刷新数字是免费次数（用户 2026-12-15
# 纠正 §168「12 金」误读），与免费刷新同为 kind=free/cost=0，
# 数字只记 free_remaining；普通刷新 kind=paid，数字是金价。
# 自动刷新 kind=auto、cost=None（不可手动点，执行层重感知等待）。
# 标签/数字读不到即 unknown（cost=None），执行层退避/暂停，不猜。
REFRESH_LABELS = ("千星刷新", "免费刷新", "自动刷新", "刷新")


def shop_refresh_status_for(label, number=None):
    """刷新按钮 (标签, 数字) -> 统一 UI status 纯推导。"""
    if label in ("千星刷新", "免费刷新"):
        return {"kind": "free", "cost": 0, "label": label,
                "free_remaining": number if isinstance(number, int) else None,
                "source": "qianxing" if label == "千星刷新" else "free"}
    if label == "自动刷新":
        return {"kind": "auto", "cost": None, "label": label,
                "free_remaining": number if isinstance(number, int) else None,
                "source": "auto"}
    if label == "刷新":
        return {"kind": "paid",
                "cost": number if isinstance(number, int) else None,
                "label": label, "free_remaining": 0, "source": "paid"}
    return {"kind": "unknown", "cost": None, "label": label,
            "free_remaining": None, "source": None}


def _enrich_paid_refresh_cost(frame, status):
    """§220 status 吸收窄区投票：付费且 cost 未知才投票。

    原生宽区含金币图标读价恒 miss（§107b），窄区三路投票是
    同一按钮的正确读法。投票结果进 status 本身（cost +
    price_source + price_votes），店内决策/catalog/debug 读
    同一真相，不再执行层各读一遍、catalog 再回填一遍。
    免费/自动/未知标签不投票：免费数字是次数，标签未知时
    数字 alone 不定价（可能是免费次数），不猜。"""
    if not isinstance(status, dict) or status.get("kind") != "paid" \
            or status.get("cost") is not None:
        return status
    try:
        from custom.core.refresh_price import paid_refresh_price_votes
    except ImportError:
        # 离线 stub 无 custom 包时按同目录文件加载（单点不变）。
        import importlib.util
        import pathlib
        _p = pathlib.Path(__file__).with_name("refresh_price.py")
        _spec = importlib.util.spec_from_file_location(
            "refresh_price", _p)
        _mod = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        paid_refresh_price_votes = _mod.paid_refresh_price_votes
    price, votes = paid_refresh_price_votes(frame)
    status = dict(status)
    status["price_votes"] = votes
    if price is not None:
        status["cost"] = price
        status["price_source"] = "narrow_vote"
    return status


def shop_refresh_status(frame):
    """从帧读统一刷新状态：原生 shop_refresh_status 优先，
    否则刷新区标签+数字文本推导（stub/旧原生兼容）。
    §220：付费 cost 未知时 status 内吸收窄区投票（见
    _enrich_paid_refresh_cost）。不缓存：帧对象可能被复用，
    感知每轮新鲜读，不拿旧 status 当当前事实。"""
    raw = _attr(frame, "shop_refresh_status")
    if isinstance(raw, dict) and raw.get("kind"):
        status = _enrich_paid_refresh_cost(frame, dict(raw))
    else:
        try:
            labels = frame.texts((1540, 451, 1700, 564))
        except Exception:
            labels = ()
        label = None; number = None
        for lb in labels or ():
            text = (getattr(lb, "text", None) or "").strip()
            if text in REFRESH_LABELS and label is None:
                label = text
            elif text.isdigit() and number is None:
                number = int(text)
        if label is None:
            return None
        status = _enrich_paid_refresh_cost(
            frame, shop_refresh_status_for(label, number))
    return status


def rail_status(frame):
    """§171 开拓商店子状态（UI status）：balance/0 代币启动项/
    catalog_ready。只读 frame 已有原生读数（rail_balance 属性、
    rail_launch() 已含价格==0 判定、rail_catalog_ready()），
    读不到记 None 不猜；非开拓商店页返 None。
    free_launch=True 即预期内 0 代币启动项在场（启动项标签在
    且余额读数在），路由直买不暂停；其余（目录态/读数未知）
    维持 §163 暂停留现场。"""
    if _page_name(frame) != PAGE_RAIL_SHOP:
        # §407 弹窗形态：原生 page 判备战、标题确知开拓
        # 商店盖前排，同样读子状态供 handler 直买关店；
        # 标题读不到维持非开拓页返 None 不猜。
        try:
            from custom.core.title_classify import \
                occluding_shop_kind
            if occluding_shop_kind(
                    frame, _page_name(frame)) != "rail_shop":
                return None
        except Exception:
            return None
    balance = _attr(frame, "rail_balance")
    if callable(balance):
        try:
            balance = balance()
        except Exception:
            balance = None
    if isinstance(balance, bool) or not isinstance(balance, int):
        balance = None
    launch = _attr(frame, "rail_launch")
    if callable(launch):
        try:
            launch = launch()
        except Exception:
            launch = None
    launch_name = None
    if launch is not None:
        text = getattr(launch, "text", None)
        launch_name = text if isinstance(text, str) and text else None
    catalog = _attr(frame, "rail_catalog_ready")
    if callable(catalog):
        try:
            catalog = catalog()
        except Exception:
            catalog = None
    catalog_ready = catalog if isinstance(catalog, bool) else None
    return {"balance": balance,
            "launch_name": launch_name,
            # rail_launch() 原生判定已含价格数字==0，标签在即 0 代币；
            # 标签不在价格未知记 None，不猜目录价。
            "launch_price": 0 if launch is not None else None,
            "catalog_ready": catalog_ready,
            "free_launch": launch is not None and balance is not None}


def shop_kind_for(page, shop_open=None):
    """商店种类纯推导：商店页名优先；非商店页但 shop_open 为真
    （普通商店面板叠在备战/未知页上）记 normal；其余 None。
    shop_open 读不到（None）不猜。"""
    kind = SHOP_KIND_BY_PAGE.get(page)
    if kind is not None:
        return kind
    if shop_open is True:
        return SHOP_NORMAL
    return None

# ---- 决策状态名（基础表的输出；MatchMachine 的类属性取同一批串）----
OPENING = "opening"
PLAYING = "playing"
FINAL = "final"
RESULT = "result"
RESTART = "restart"
UNKNOWN = "unknown"
RECOVERY = "recovery"
DONE = "done"

# 开局命中集兜底（pending_invites 读不到时用；千星猫币模式的三标题，
# §212 elation 另加次命中两标题）。生产环境 pending_invites 总能读到
# （custom 代码），兜底只在离线测试未 stub 时生效。
_MAIN_HIT_TITLES = frozenset({"千星商会邀请", "千星商会概念股", "长线利好"})
_ELATION_HIT_TITLES = _MAIN_HIT_TITLES | {"欢愉邀请", "幻月游戏邀请"}


class UIState:
    """UI 面：现在哪个页面、开了什么弹窗、当前选哪张卡、开着哪种商店。

    §163 起 shop/shop_open 是显式子状态：shop 为商店种类
    （normal/timed/rail/black_market/equipment 或 None），shop_open 为
    frame.shop_open 原始三态读数（True/False/读不到 None）。
    §173 起 shop_provenance 为商店来源（prepare_opened/
    auto_after_battle/auto_after_node_result/auto_after_choice/
    auto_after_reveal/auto_after_event/unknown；无商店 None）。
    §174 起 boss_preview 为强敌来袭子状态 dict（provenance/
    stage/三锚读数；非横幅帧 None），page 同步提升为
    PAGE_BOSS_PREVIEW。
    §175 起 synth_dialog 为合成确认弹窗子状态 dict
    （confirm/cancel 点位 + stage；无弹窗 None），覆盖层
    不提升 page，底层备战/商店状态不丢。
    §189 起 shop_underlying 为商店层叠子状态 dict（顶层
    黑市打开时记录的底层页/商店种类/stage；无层叠 None），
    关顶层露出底层商店的 provenance 由它派生。
    """

    def __init__(self, page=None, choice_title=None, modal=None,
                 shop=None, shop_open=None, shop_refresh=None,
                 rail=None, shop_provenance=None, boss_preview=None,
                 synth_dialog=None, shop_underlying=None, title=None):
        self.page = page
        self.choice_title = choice_title
        self.modal = modal
        self.shop = shop
        self.shop_open = shop_open
        self.shop_provenance = shop_provenance
        # §169 统一刷新状态 dict 或 None（非商店页/读不到）。
        self.shop_refresh = shop_refresh
        # §171 开拓商店子状态 dict 或 None（非开拓商店页）。
        self.rail = rail
        # §174 强敌来袭子状态 dict 或 None（非横幅帧）。
        self.boss_preview = boss_preview
        # §175 合成确认弹窗子状态 dict 或 None（无弹窗帧）。
        self.synth_dialog = synth_dialog
        self.shop_underlying = shop_underlying
        # §226 标题 OCR 分类 dict（title_text/title_kind/
        # source/confidence/agrees/conflict；无标题 kind=None）。
        self.title = title

    def __repr__(self):
        return (f"UIState(page={self.page!r}, "
                f"choice_title={self.choice_title!r}, modal={self.modal!r}, "
                f"shop={self.shop!r}, shop_open={self.shop_open!r}, "
                f"shop_provenance={self.shop_provenance!r}, "
                f"shop_refresh={self.shop_refresh!r}, "
                f"rail={self.rail!r}, "
                f"boss_preview={self.boss_preview!r}, "
                f"synth_dialog={self.synth_dialog!r}, "
                f"shop_underlying={self.shop_underlying!r}, "
                f"title={self.title!r})")


class DataState:
    """游戏数据面：stage、等级、金币、血量、队伍、背包、持币、环境/策略。

    `inventory`：`derive_game_state` 不填（None）。它
    要额外感知调用（背包扫描/持币扫描）才能读，`derive_game_state` 的入
    参（game, frame, board）里没有；决策机本步也不读它俩（策略只用
    stage/page/计数器），子机需要时自己读。见本文件顶部 Guardrail。
    """

    def __init__(self, stage=None, gold=None, hp=None, level=None, used=None,
                 capacity=None, team=None, inventory=None,
                 env=None, strategy=None, target=None,
                 target_undetermined=True):
        self.stage = stage
        self.gold = gold
        self.hp = hp
        self.level = level
        self.used = used
        self.capacity = capacity
        self.team = team
        self.inventory = inventory
        self.env = env
        self.strategy = strategy
        self.target = target
        self.target_undetermined = target_undetermined

    def __repr__(self):
        return (f"DataState(stage={self.stage!r}, gold={self.gold!r}, "
                f"hp={self.hp!r}, level={self.level!r}, "
                f"team={self.team!r}, env={self.env!r}, "
                f"target={self.target!r}, "
                f"target_undetermined={self.target_undetermined!r})")


class GameState:
    """一局某时刻的游戏状态快照（每轮重建，不存可变状态）。

    `ui_known` / `data_known`：两面各记可知与否。UI 不知道 = `page()`
    认不出是什么屏；数据不知道 = 知道是备战页但棋盘没读出来（board 为
    None，或 board/frame 都读不出 stage）。`learned`：调用方显式传入的
    学到的事实（浅拷贝进快照）；不传即 {}，快照自己不记任何跨轮事实。
    """

    def __init__(self, ui=None, data=None, ui_known=True, data_known=True,
                 learned=None):
        self.ui = ui if ui is not None else UIState()
        self.data = data if data is not None else DataState()
        self.ui_known = bool(ui_known)
        self.data_known = bool(data_known)
        self.learned = dict(learned) if learned else {}

    def __repr__(self):
        return (f"GameState(ui={self.ui!r}, data={self.data!r}, "
                f"ui_known={self.ui_known!r}, "
                f"data_known={self.data_known!r}, "
                f"learned={self.learned!r})")


def _page_name(frame):
    """frame.page 的中文名（Page.value；stub 帧可直接给字符串）。"""
    if frame is None:
        return None
    try:
        page = frame.page
    except Exception:
        return None
    if page is None:
        return None
    if isinstance(page, str):
        return page
    try:
        return getattr(page, "value", None) or str(page)
    except Exception:
        return None


def _attr(obj, name):
    """安全读属性：读不到/抛错即 None。"""
    if obj is None:
        return None
    try:
        return getattr(obj, name, None)
    except Exception:
        return None


def _str_attr(obj, name):
    value = _attr(obj, name)
    return value if isinstance(value, str) else None


def _int_attr(obj, name):
    value = _attr(obj, name)
    if isinstance(value, bool):
        return None
    return value if isinstance(value, int) else None


def _team_names(board):
    """board.slots 的 unit 名元组（只取不可变标量，不挂 slots 本身）。"""
    if board is None:
        return None
    try:
        slots = board.slots
    except Exception:
        return None
    if slots is None:
        return None
    try:
        names = []
        for slot in slots:
            unit = getattr(slot, "unit", None)
            name = getattr(unit, "name", None) if unit is not None else None
            names.append(name if isinstance(name, str) else None)
        return tuple(names)
    except Exception:
        return None


def _machine_env(game):
    """ChoiceMachine 的显式 env（机器不存在时 None，不抛）。"""
    try:
        from custom.core import choice_machine as _cm
        return _cm.machine_env(game)
    except Exception:
        pass
    try:
        machine = getattr(game, "_choice_machine", None)
        return getattr(machine, "env", None) if machine is not None else None
    except Exception:
        return None


def _machine_strategy(game):
    """ChoiceMachine 的显式 strategy（机器不存在时 None，不抛）。"""
    try:
        from custom.core import choice_machine as _cm
        return _cm.machine_strategy(game)
    except Exception:
        pass
    try:
        machine = getattr(game, "_choice_machine", None)
        return (getattr(machine, "strategy", None)
                if machine is not None else None)
    except Exception:
        return None


def _current_target(game):
    """hooks.CURRENT_TARGET（本局已定目标羁绊，未定即 None）。"""
    try:
        from custom import hooks as _hooks
        return _hooks.CURRENT_TARGET
    except Exception:
        pass
    try:
        return getattr(game, "current_target", None)
    except Exception:
        return None


def _hit_titles(game):
    """开局命中集（pending_invites 的标题集合）。"""
    try:
        from custom.core import data as _data
        return set(_data.pending_invites())
    except Exception:
        pass
    try:
        fn = getattr(game, "pending_invites", None)
        if callable(fn):
            return set(fn())
    except Exception:
        pass
    try:
        from custom.core.mode import elation_mode
        if elation_mode():
            return set(_ELATION_HIT_TITLES)
    except Exception:
        pass
    return set(_MAIN_HIT_TITLES)


def derive_game_state(game, frame, board=None, learned=None):
    """每轮重建 `GameState`（fresh 感知快照，不存可变状态）。

    `frame`：本轮帧（`game._observe()` 的 fresh 帧，或本轮 `_play_step`
    返回的帧）；`board`：本轮已读出的棋盘（`game.last_board`，即最近一次
    `_read_board` 的结果；未读出即 None）。stage 优先取 frame 的 fresh
    读数（board 可能是上个节点的旧快照），其余 board 字段（gold/hp/
    level/team）取 board。`learned`：调用方显式传入的学到的事实，浅拷
    贝进快照；不传即 {}。

    `data_known`：只在“备战页但棋盘没读出来”时为假（board 为 None，或
    board/frame 都读不出 stage）——这时数据路要重读棋盘。非备战页没有
    棋盘可读，`data_known` 为真（stage 取自 frame）。
    """
    page = _page_name(frame)
    # §100 结算页宽区识别：上游判 UNKNOWN/CONFLICT 但标题区含
    # 对局评价+胜负标题 → 对局结算（18:54 挑战失败实锤）。
    if page in (PAGE_UNKNOWN, PAGE_CONFLICT, None):
        try:
            from custom.core.settlement_page import is_settlement_page
            if is_settlement_page(frame):
                page = PAGE_MATCH_RESULT
        except Exception:
            pass
    # §113 开局预览显式状态：原生判 REVEAL（reveal_kind=开局预览）
    # 或 UNKNOWN 时三特征识别，提升为独立 UI 状态供路由/决策门。
    if page in (PAGE_REVEAL, PAGE_UNKNOWN, PAGE_CONFLICT, None):
        try:
            from custom.core.opening_intro_page import is_opening_intro
            if is_opening_intro(frame):
                page = PAGE_OPENING_INTRO
        except Exception:
            pass
    # §174 强敌来袭横幅显式状态：原生判 UNKNOWN/CONFLICT 时
    # 双锚定识别，提升为独立 UI 状态供路由点击空白。
    boss_preview = None
    if page in (PAGE_UNKNOWN, PAGE_CONFLICT, PAGE_REVEAL, None):
        try:
            from custom.core.boss_preview_page import boss_preview_status
            boss_preview = boss_preview_status(game, frame)
            if boss_preview is not None:
                page = PAGE_BOSS_PREVIEW
        except Exception:
            boss_preview = None
    # §175 合成确认弹窗模态子状态：双模板锚定（✓+✗ 几何），
    # 覆盖备战/商店/未知页都填，路由展开优先于页面节点。
    synth_dialog = None
    if page != PAGE_BATTLE:
        try:
            from custom.core.synth_dialog_page import synth_dialog_status
            synth_dialog = synth_dialog_status(frame)
        except Exception:
            synth_dialog = None
    # §226 标题 OCR 分类进 UI status：标题 kind 是浮层/
    # 选择页的稳定身份（stage 读数会跳变，标题不会）。
    # 原生 page 未知但标题确知武装箱时提升为节点选择
    # 路由（浮层本体清晰、只是 Page 瀑布漏判）；其余
    # kind 不提升 page，只记录 agrees/conflict 供消费方
    # fail-closed，感知层不静默选边。
    title = None
    try:
        try:
            from custom.core.title_classify import (
                classify_title, title_agrees)
        except ImportError:
            import importlib.util as _ilu
            import pathlib as _pl
            _spec = _ilu.spec_from_file_location(
                "title_classify",
                _pl.Path(__file__).with_name("title_classify.py"))
            _mod = _ilu.module_from_spec(_spec)
            _spec.loader.exec_module(_mod)
            classify_title, title_agrees = (
                _mod.classify_title, _mod.title_agrees)
        title = classify_title(frame)
        if page in (PAGE_UNKNOWN, PAGE_CONFLICT, None) and \
                str(title.get("title_kind") or "").startswith(
                    "armament_box"):
            page = PAGE_CHOICE
        # §245/§255 选择浮层标题强证据先于原生 page：投资/
        # 遭遇页盖住备战时原生判备战，标题确知即提升节点
        # 选择路由，棋盘星级门不得在选择浮层上跑。环境
        # 信息面板残留形态 page=备战不提升（见
        # title_classify）。
        try:
            from custom.core.title_classify import \
                choice_overlay_kind
        except ImportError:
            choice_overlay_kind = \
                _mod.choice_overlay_kind
        if choice_overlay_kind(frame, page) is not None \
                and page != PAGE_BATTLE:
            # §544 原生页已是该 kind 的专属页（标题相容且
            # 非备战/节点选择）时身份已确知，不提升：提升
            # 抹掉专属页名，与路由判定不同源（2-6 宝库
            # native=珠珠鱼宝库被提升成节点选择，
            # claim_treasury 前置 pages={宝库} 恒假活锁
            # 176 次）。备战被浮层盖住仍提升（相容集含
            # 备战的 kind 本就是盖棋盘形态）。
            if page in (PAGE_BOARD, PAGE_CHOICE) or \
                    title_agrees(title, page) is not True:
                title["native_page"] = page
                page = PAGE_CHOICE
        title["agrees"] = title_agrees(title, page)
    except Exception:
        title = None
    choice_title = _str_attr(frame, "choice")
    modal = page if page in MODAL_PAGE_NAMES else None
    ui_known = page in KNOWN_PAGE_NAMES

    stage = _str_attr(frame, "stage")
    if stage is None and board is not None:
        stage = _str_attr(board, "stage")
    gold = _int_attr(board, "gold") if board is not None else None
    hp = _int_attr(board, "hp") if board is not None else None
    level = _int_attr(board, "level") if board is not None else None
    used = _int_attr(board, "used") if board is not None else None
    capacity = _int_attr(board, "capacity") if board is not None else None
    team = _team_names(board)

    env = _machine_env(game)
    strategy = _machine_strategy(game)
    target = _current_target(game)
    hit_titles = _hit_titles(game)
    # target 未定：CURRENT_TARGET 为 None 且 machine_env 不在命中集。
    # （命中集读不到时 _hit_titles 给三标题兜底；env 已记但不在命中集
    # 时仍算未定——开局已命中 env 的局不在 OPENING，弃局策略不触发。）
    target_undetermined = target is None and env not in hit_titles

    # 数据路只在备战页需要棋盘：board 未读出，或 board/frame 都读不出
    # stage，即数据不知道（重读棋盘）。非备战页无棋盘可读，不算不知道。
    data_known = not (page == PAGE_BOARD and (board is None or stage is None))

    _shop_open_raw = _attr(frame, "shop_open")
    shop_open = _shop_open_raw if isinstance(_shop_open_raw, bool) else None
    _shop_kind = shop_kind_for(page, shop_open)
    _layer = _attr(game, "_ui_shop_layer") if game is not None else None
    ui = UIState(page=page, choice_title=choice_title, modal=modal,
                 shop=_shop_kind, shop_open=shop_open,
                 shop_refresh=shop_refresh_status(frame),
                 rail=rail_status(frame),
                 shop_provenance=shop_provenance_for(game, _shop_kind, stage),
                 boss_preview=boss_preview,
                 synth_dialog=synth_dialog,
                 shop_underlying=dict(_layer) if isinstance(_layer, dict) else None,
                 title=title)
    data = DataState(stage=stage, gold=gold, hp=hp, level=level, used=used,
                     capacity=capacity, team=team, inventory=None,
                     env=env, strategy=strategy,
                     target=target, target_undetermined=target_undetermined)
    return GameState(ui=ui, data=data, ui_known=ui_known,
                     data_known=data_known, learned=learned)


def derive_match_progress(game_state):
    """组合框架的基础表（纯函数，读游戏状态定决策状态）。

    顺序即优先级：ui/data 任一面不知道 → UNKNOWN；page in (HOME,
    WEEKLY) → DONE；page in (NODE_RESULT, MATCH_RESULT) → RESULT；
    stage == "3-7" → FINAL；stage in (None, "1-1") 且 target 未定 →
    OPENING；其余 → PLAYING。基础表不知道 abandon/stall/env/恢复的存在；
    RESTART/RECOVERY 是机器/策略置的状态，不由基础表产出。
    """
    if game_state is None:
        return UNKNOWN
    if not game_state.ui_known or not game_state.data_known:
        return UNKNOWN
    page = game_state.ui.page
    if page in (PAGE_HOME, PAGE_WEEKLY):
        return DONE
    if page in (PAGE_NODE_RESULT, PAGE_MATCH_RESULT):
        return RESULT
    if page == PAGE_OPENING_INTRO:
        return OPENING
    stage = game_state.data.stage
    if stage == "3-7":
        return FINAL
    if stage in (None, "1-1") and game_state.data.target_undetermined:
        return OPENING
    return PLAYING
