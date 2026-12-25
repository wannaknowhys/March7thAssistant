"""§548 对局外旁支页登记：截图判页+退回路径（只登记不盲点）。

2026-12-25 14:02 朋友号 1-2 挑战失败结算后页面判 UNKNOWN，
fallback_pause 函数不存在（tasks 导入失败被吞），未知帧放行
原生 recover 乱点：货币战争主页面→优势布局→对局记录→大世界
→登录页。旁支页身份靠画面标签确知，退回路径写明供巡查/
恢复时按明确提示操作；代码层永不据此盲点（闩锁暂停汇报）。
"""

# kind: (必需标签任一命中组, 退回路径)
# 标签组为元组：组内全命中才认该页，长/具体优先排前。
SIDE_PAGES = (
    ("login_start", (("开始游戏", "星穹列车"),),
     "点开始游戏进大厅，关弹窗后重进货币战争"),
    ("match_record", (("对局记录",),),
     "点返回/关闭回货币战争主页面"),
    ("advantage_layout", (("优势布局",),),
     "点返回/关闭回货币战争主页面，不分配天赋"),
    ("season_advantage", (("赛季优势",),),
     "点关闭/返回，不兑换"),
    ("lost_crystal", (("遗失晶块",),),
     "点关闭/返回，不兑换不消费"),
    ("nameless_gift", (("无名客赠礼",),),
     "点关闭/返回，不领取不消费"),
    ("achievement_reward", (("成就奖励",),),
     "点关闭/返回，不领取"),
    ("currency_wars_home", (("入画奇航", "优势布局"), ("货币战争", "入画奇航")),
     "点开始货币战争（最高难度档）重进"),
    ("challenge_fail", (("挑战失败", "小队生命值"),),
     "结算页点空白/确认回货币战争主页面"),
    ("overworld_entry", (("货币战争", "请前往"),),
     "大世界按 F 提示进货币战争"),
)


def classify_side_page(texts):
    """标签集合 -> (kind, retreat) 或 None。多页同命中取表序首个
    （具体页排在主页面前，如优势布局页含主页面标签不误认）。"""
    have = {str(t) for t in (texts or ())}
    for kind, groups, retreat in SIDE_PAGES:
        for group in groups:
            if all(any(g in t for t in have) for g in group):
                return {"kind": kind, "retreat": retreat}
    return None
