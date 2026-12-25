"""§220 刷新价感知单点（custom/core/refresh_price.py）。

最终形态：刷新价只有一个感知真相。原生宽区裁剪含金币图标，
local OCR 读成「?」致 cost=None（§107b 实锤），窄区三路投票
是同一按钮的正确读法，不是执行层兜底补丁——故从 shop.py
抽到感知单点，game_state.shop_refresh_status 吸收投票结果，
店内决策 / catalog / debug 读同一 status，不再各读各的。

口径不变：两窄区 number + 原生区 recognition_only 三路，
≥2 路一致且无冲突才接受；冲突/单路返 None 走退避/暂停，
不猜。本模块只服务普通付费刷新；免费/千星数字是免费次数，
由 status 定 cost=0，绝不在此定价。
"""


def paid_refresh_price_votes(frame):
    """付费刷新价三路投票，返回 (price, votes)。

    实锤（§107b）：原生 SHOP_REFRESH_COST 裁剪 (1594,505,1670,558)
    含金币图标，local OCR 读成「?」；窄区 (1626,505,1670,558) 与
    (1610,505,1670,558) 均读 1，原生区 recognition_only 读 1。
    2026-12-16 23:14 暂停同型：三路全票 1 却因 catalog 回填
    被 frozen dataclass 拒绝且异常被吞，状态链断在回填——
    感知本身一直是对的，§220 把它提升为 status 单一真相。
    """
    votes = {}
    for area in ((1626, 505, 1670, 558), (1610, 505, 1670, 558)):
        try:
            votes[str(area)] = frame.number(area, 99, local=True)
        except Exception as exc:
            votes[str(area)] = "error:" + repr(exc)[:80]
    try:
        raw = frame.read_local((1594, 505, 1670, 558),
                               recognition_only=True)
        votes["native_recog"] = (int(raw) if raw is not None
                                 and raw.isdigit() and int(raw) <= 99
                                 else None)
    except Exception as exc:
        votes["native_recog"] = "error:" + repr(exc)[:80]
    vals = [v for v in votes.values() if isinstance(v, int)]
    if len(vals) >= 2 and len(set(vals)) == 1:
        return vals[0], votes
    return None, votes
