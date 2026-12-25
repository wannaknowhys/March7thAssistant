"""§536 overflow 未知稳定重试+暂停截图。

3-2 三卡全 null 暂停 shot=null。验：pause_unknown
3 新鲜帧复核全未知才暂停、任一帧转非未知返该帧、
暂停截图落盘透传 shot、认名门不降（decide 不动）。
"""
import sys, types
from pathlib import Path
_staging = Path(__file__).resolve().parent.parent
for _name, _path in [("custom", _staging), ("custom.core", _staging / "core")]:
    _m = types.ModuleType(_name); _m.__path__ = [str(_path)]
    sys.modules.setdefault(_name, _m)
from custom.core import overflow_sell as ov
import custom.core.coin_actions as ca
import custom.core.pause as pause_mod
import custom.core.one_buy_level as obl

logs, pauses = [], []
ca._log = lambda a, ok, **kw: logs.append((a, kw))
ca._save_fail_shot = lambda tag: "shots/" + tag + ".png"
pause_mod.inspect_pause = lambda reason, **kw: pauses.append((reason, kw)) or False
ov._choice_overlay_fresh = lambda game, log: None
ov.save_candidates = lambda cards, log: None
ov._try_one_buy_level = lambda game, frame, log: None
card = {"name": None, "center": (1223, 755), "std": 80.0,
        "score": 0.3, "second": 0.2}
ov.perceive = lambda frame: [dict(card)] * 3
ov.decide = lambda cards: ("pause_unknown", cards[0])

class Game:
    def __init__(self): self.observes = 0
    def _observe(self):
        self.observes += 1
        return object()

class Frame: capacity = (6, 6)

g = Game()
ov.handle_one(g, Frame())
assert g.observes == 3, g.observes
assert pauses and pauses[0][0] == "overflow_card_unknown"
assert pauses[0][1]["shot"] == "shots/overflow_card_unknown.png"
assert pauses[0][1]["cards"] == [None, None, None]
assert [kw["attempt"] for a, kw in logs
        if a == "overflow_unknown_recheck"] == [1, 2, 3]

# 第二帧转非未知：返该帧不暂停
pauses.clear(); logs.clear()
seq = iter([("pause_unknown", card), ("none", card)])
ov.decide = lambda cards: next(seq) if cards else ("none", card)
# 首帧 decide 先消费一个 pause_unknown，复核帧 decide 给 none
g2 = Game()
out = ov.handle_one(g2, Frame())
assert out is not None and not pauses
print("test_536 ok")
