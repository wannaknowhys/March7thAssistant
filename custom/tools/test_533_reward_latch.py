"""§533 奖励球低监督闩锁。

朋友 elation 3-7 orbs=7 point=1500,310（原1593,310§535证装备栏误检） 横扫无证据
unverified 12 秒一轮 8+ 次。验：低监督连续 2 次闩锁
留球、闩锁后入口直接 ready 不再横扫、异 stage 不误闩、
主线（低监督关）照旧 inspect_pause 不闩锁。
"""
import sys
import types
from pathlib import Path

_staging = Path(__file__).resolve().parent.parent
for _name, _path in [("custom", _staging),
                     ("custom.core", _staging / "core")]:
    _m = types.ModuleType(_name)
    _m.__path__ = [str(_path)]
    sys.modules.setdefault(_name, _m)
from custom.core import reward_collect as rc
from custom.core import low_supervision as ls
import custom.core.coin_actions as ca
import custom.core.pause as pause_mod

logs = []
rc._log = lambda a, ok, **kw: logs.append((a, kw))
ca._save_fail_shot = lambda tag: "shots/" + tag + ".png"
pauses = []
pause_mod.inspect_pause = lambda reason, **kw: pauses.append(
    (reason, kw)) or False


class Slot:
    occupied = False
    blocked = False


class Frame:
    gold = 88
    page = "备战"

    def reward_orbs(self):
        return [(1500, 310)] * 7

    def bench_slots(self):
        return [Slot()]

    def inventory_items(self):
        return []

    def has(self, *a, **kw):
        return False


class Game:
    def __init__(self):
        self.drags = 0

    def _drag_to(self, frame, sweep, done, msg, **kw):
        self.drags += 1
        sweep(frame)
        return frame  # 无任何变化证据


# 低监督开：2 次无证据闩锁，第三次入口跳过
ls.enabled = lambda: True
g, f = Game(), Frame()
_, ready = rc.collect_rewards(g, f, "3-7")
assert ready and g.drags == 2, g.drags
assert rc._REWARD_STATE["3-7"]["latch"]
assert any(a == "reward_collect_latched" for a, _ in logs)
assert any(kw.get("shot") for a, kw in logs
           if a == "reward_collect_unverified_evidence")
_, ready = rc.collect_rewards(g, f, "3-7")
assert ready and g.drags == 2  # 闩锁后不再横扫
# 异 stage 不误闩
g2 = Game()
rc.collect_rewards(g2, f, "3-6")
assert g2.drags == 2
print("test_533 low_supervision latch ok")

# 主线关：照旧 pause、不闩锁（max_sweeps=2 限轮）
ls.enabled = lambda: False
g3 = Game()
pauses.clear()
rc.collect_rewards(g3, f, "3-7", max_sweeps=2)
assert g3.drags == 2
assert not rc._REWARD_STATE["3-7"]["latch"]
assert [r for r, _ in pauses].count(
    "reward_collect_unverified") == 2
assert pauses[-1][0] == "reward_collect_sweep_limit"
print("test_533 mainline pause ok")
print("test_533 all ok")
