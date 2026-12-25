"""§462 羁绊链路领奖执行器（用户定自动领取）。

通关达成目标（pending_claim）后、新局进场前：主界面 OCR
找「羁绊链路」入口点击→链路页确认（阵营/流派页签）→
找目标羁绊卡（找不到横向拖列表，最多 3 次）→卡列内
红点奖励图标逐个点击（§473 实机：无「领取」按钮，
奖励图标右上红点即待领）→验证红点全消失→返回主界面→注册表
mark_completed 换下一个目标。任一步感知不到：截图+
inspect_pause（bond_target_claim_unknown），不盲点。
§473 首样本：守护卡 4 图标红点，旧版找「领取」暂停。
"""


def _find(frame, needle):
    for lab in frame.texts() or ():
        text = getattr(lab, "text", "") or ""
        if needle in text:
            return lab
    return None


def _find_card(frame, bond):
    """卡标题精确匹配优先（激活3守护等行文本含羁绊名，
    子串首命中会点错行）；无精确取最短包含者。"""
    cands = [lab for lab in frame.texts() or ()
             if bond in (getattr(lab, "text", "") or "")]
    if not cands:
        return None
    exact = [c for c in cands if c.text.strip() == bond]
    return exact[0] if exact else min(cands, key=lambda c: len(c.text))


def red_dot_icons(image, cx, half_width=210):
    """卡列内奖励红点 → 图标点击点列表（纯函数，§473 样本
    校准：红点中心约图标右上，图标中心=红点+(-25,+25)；
    红判据 R>180,G/B<110,R-G>90，聚类间距 40，簇像素>=50
    才算红点，防图标本身红色误报）。"""
    import numpy as np
    im = np.asarray(image.convert("RGB")).astype(int)
    r, g, b = im[:, :, 0], im[:, :, 1], im[:, :, 2]
    mask = (r > 180) & (g < 110) & (b < 110) & (r - g > 90)
    ys, xs = np.where(mask)
    pts = [(int(x), int(y)) for x, y in zip(xs, ys)
           if 350 < y < 850 and abs(x - cx) <= half_width]
    clusters = []
    for x, y in pts:
        for c in clusters:
            if abs(x - c[0] / c[2]) < 40 and abs(y - c[1] / c[2]) < 40:
                c[0] += x; c[1] += y; c[2] += 1
                break
        else:
            clusters.append([x, y, 1])
    icons = [(int(c[0] / c[2]) - 25, int(c[1] / c[2]) + 25)
             for c in clusters if c[2] >= 50]
    return sorted(icons, key=lambda p: (p[1], p[0]))


def _pause(game, step, **detail):
    from custom.core.pause import inspect_pause
    inspect_pause("bond_target_claim_unknown", game=game,
                  step=step, **detail)


def claim_pending(game, frame):
    """pending_claim 时执行领奖；返 (frame, acted)。
    非 pending 返 (frame, False) 不动。"""
    from custom.core import coin_actions as _ca
    from custom.core.bond_targets import (current_target,
                                          mark_completed)
    target = current_target()
    if not target or target.get("status") != "pending_claim":
        return frame, False
    bond = target["bond"]
    _ca._log("bond_claim_start", True, bond=bond)
    frame = _ca._fresh_frame(game, 1.0) or frame
    entry = None if (_find(frame, "阵营羁绊")
                     or _find(frame, "流派羁绊")) \
        else _find(frame, "羁绊链路")
    if entry is None and not (_find(frame, "阵营羁绊")
                              or _find(frame, "流派羁绊")):
        _pause(game, "entry_not_found", bond=bond,
               texts=[getattr(l, "text", "") for l in
                      (frame.texts() or ())][:30])
        return frame, True
    if entry is not None:
        _ca.click_point(entry.point, label="羁绊链路入口", game=game)
        frame = _ca._fresh_frame(game, 1.5) or frame
    if not (_find(frame, "阵营羁绊") or _find(frame, "流派羁绊")):
        _pause(game, "linkage_page_not_confirmed", bond=bond)
        return frame, True
    # 目标卡定位：页签按类别切，找不到横拖列表
    from custom.core.bond_targets import bond_category
    tab = bond_category(bond)
    if tab and _find(frame, tab):
        _ca.click_point(_find(frame, tab).point, label=tab,
                        game=game)
        frame = _ca._fresh_frame(game, 1.0) or frame
    card = _find_card(frame, bond)
    drags = 0
    while card is None and drags < 3:
        _drag_list_left(game)
        drags += 1
        frame = _ca._fresh_frame(game, 1.0) or frame
        card = _find_card(frame, bond)
    if card is None:
        _pause(game, "target_card_not_found", bond=bond,
               drags=drags)
        return frame, True
    # §473：不点卡（列表页点标题无详情），直接点卡列内
    # 红点奖励图标，逐个点+新鲜帧验证红点数严格递减；
    # 弹窗若出现「领取/确认」先点它再继续数红点。
    cx = card.point[0]
    icons = red_dot_icons(frame.image, cx)
    if not icons:
        _pause(game, "claim_red_dots_not_found", bond=bond,
               card_point=list(card.point))
        return frame, True
    _ca._log("bond_claim_red_dots", True, bond=bond,
             count=len(icons), icons=[list(i) for i in icons])
    for _ in range(len(icons) + 2):
        icons = red_dot_icons(frame.image, cx)
        if not icons:
            break
        before = len(icons)
        _ca.click_point(icons[0], label="领取奖励图标", game=game)
        frame = _ca._fresh_frame(game, 1.5) or frame
        popup = _find(frame, "领取") or _find(frame, "确认")
        if popup is not None and red_dot_icons(frame.image, cx):
            # 弹窗遮挡时红点仍在；点弹窗钮后重数
            _ca.click_point(popup.point, label="领取确认", game=game)
            frame = _ca._fresh_frame(game, 1.5) or frame
        after = len(red_dot_icons(frame.image, cx))
        _ca._log("bond_claim_click", after < before, bond=bond,
                 before=before, after=after)
        if after >= before:
            _pause(game, "claim_red_dot_not_cleared", bond=bond,
                   before=before, after=after)
            return frame, True
    if red_dot_icons(frame.image, cx):
        _pause(game, "claim_red_dots_remain", bond=bond,
               count=len(red_dot_icons(frame.image, cx)))
        return frame, True
    nxt = mark_completed(
        bond, log=lambda a, ok, **d: _ca._log(a, ok, **d))
    _ca._log("bond_claim_done", True, bond=bond, next=nxt)
    # 返回主界面：找返回/关闭，找不到 ESC，验证入口再现
    back = _find(frame, "返回") or _find(frame, "关闭")
    rule = _find(frame, "规则说明")
    if back is not None:
        _ca.click_point(back.point, label="返回", game=game)
    elif rule is not None:
        # §473 样本：返回箭头图标在「规则说明」右侧约 135px
        _ca.click_point((rule.point[0] + 135, rule.point[1]),
                        label="返回箭头", game=game)
    else:
        _press_esc()
    frame = _ca._fresh_frame(game, 1.5) or frame
    if _find(frame, "羁绊链路") is None:
        _pause(game, "return_main_not_verified", bond=bond,
               next=nxt)
    return frame, True


def _drag_list_left(game):
    """横向拖列表（内容左移露出右侧卡），慢拖带 lag。"""
    import time
    import pyautogui
    pyautogui.moveTo(1500, 540, duration=0.5)
    time.sleep(0.5)
    pyautogui.dragTo(500, 540, duration=1.0, button="left")
    time.sleep(0.8)


def _press_esc():
    import time
    import pyautogui
    pyautogui.press("esc")
    time.sleep(0.8)
