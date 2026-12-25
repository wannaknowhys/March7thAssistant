"""§344 备战席「开启」物开启结果三态（tagged union）。

14:21:29 实锤：3-5 备战席两张「开启」卡，旧 _opened
谓词「页变 OR 武装箱 OR 标签消失」在点击前就空真
（execute_receipt sent=False verified=True），点击根本
没发，box=None 又无条件误标 hire_ticket_open_inspect
暂停，截图两张卡原样还在。病根是三态压成 bool：
未知页/标签读不到被当「已开启」，非武装箱被当「聘用书」。

本模块只做感知分类，返 tagged dict，调用方按 tag 分发：
- armament_box：武装箱浮层确知（parse_box_overlay）。
- choice_overlay：选择浮层确知（标题 kind，如 hire_ticket
  招募书/补给），交主路由 handler，不在此盲选。
- opened_board：仍备战页、目标位「开启」标签确知消失
  且备战区 OCR 锚点在场（另一「开启」标签或任意备战区
  文本），即直开入账（角色/装备直接落位）。
- still_closed：备战页且目标位标签仍在，点击未生效。
- unknown：未知页/标签读不到且无锚点，感知欠账，
  绝不当已开启（None 不是 absent）。
verify 谓词只认前三态，still_closed/unknown 为 False，
原生 _action 才会真发点击并等待，而不是空真跳过。
"""

BENCH_REGION = (350, 800, 1500, 1000)
OPEN_STATES = ("armament_box", "choice_overlay", "opened_board")


def _page_name(frame):
    if frame is None:
        return None
    page = getattr(frame, "page", None)
    if page is None:
        return None
    if isinstance(page, str):
        return page
    return getattr(page, "value", None) or str(page)


def _bench_texts(frame):
    try:
        return list(frame.texts(BENCH_REGION) or [])
    except Exception:
        return None


def _open_labels(frame):
    texts = _bench_texts(frame)
    if texts is None:
        return None
    return [lb for lb in texts
            if (getattr(lb, "text", "") or "").strip() == "开启"]


def classify(frame, point, box_fn=None, overlay_fn=None):
    """开启后帧 -> {state, ...证据}。point=被点标签点。"""
    if box_fn is None:
        from custom.core.armament_box import parse_box_overlay \
            as box_fn
    box = box_fn(frame)
    if box is not None:
        return {"state": "armament_box", "box": box}
    page = _page_name(frame)
    if overlay_fn is None:
        from custom.core.title_classify import \
            choice_overlay_kind as overlay_fn
    kind = overlay_fn(frame, page)
    if kind:
        return {"state": "choice_overlay", "kind": kind,
                "page": page}
    if page != "备战":
        # 未知页/转场帧不是已开启证据；确知非备战页也
        # 不是招募书身份，交 unknown 暂停拿证据。
        return {"state": "unknown", "page": page,
                "reason": "page_not_board"}
    texts = _bench_texts(frame)
    if texts is None:
        return {"state": "unknown", "page": page,
                "reason": "bench_texts_unreadable"}
    labels = [lb for lb in texts
              if (getattr(lb, "text", "") or "").strip() == "开启"]
    at_point = [lb for lb in labels
                if abs(lb.point[0] - point[0]) <= 20
                and abs(lb.point[1] - point[1]) <= 20]
    if at_point:
        return {"state": "still_closed", "page": page,
                "labels": [list(lb.point) for lb in labels]}
    # 标签消失须有 OCR 锚点才算确知：备战区还有别的文本
    # （另一开启标签/角色名/购买经验等）证明不是整区读空。
    anchors = [(getattr(lb, "text", "") or "").strip()
               for lb in texts
               if (getattr(lb, "text", "") or "").strip()]
    if not anchors:
        return {"state": "unknown", "page": page,
                "reason": "label_gone_no_anchor"}
    return {"state": "opened_board", "page": page,
            "labels": [list(lb.point) for lb in labels],
            "anchors": anchors[:8]}


def is_opened(verdict):
    return bool(verdict) and verdict.get("state") in OPEN_STATES
