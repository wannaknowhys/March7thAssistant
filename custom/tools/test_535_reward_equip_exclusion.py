"""§535 装备栏误检排除+计数模块级持久。

2-7 点1598,236/1593,252、3-1 点1594,311/1609,316
截图实锤装备栏首列格内无球。验：排除区点不横扫、
区外真点照扫、计数跨 game 对象同 stage 累计闩锁、
stage 回退清零、主线照旧 pause。
"""
import sys, types
from pathlib import Path
_staging = Path(__file__).resolve().parent.parent
for _name, _path in [("custom", _staging), ("custom.core", _staging / "core")]:
    _m = types.ModuleType(_name); _m.__path__ = [str(_path)]
    sys.modules.setdefault(_name, _m)
from custom.core import reward_collect as rc
from custom.core import low_supervision as ls
import custom.core.coin_actions as ca
import custom.core.pause as pause_mod
logs = []
rc._log = lambda a, ok, **kw: logs.append((a, kw))
ca._save_fail_shot = lambda tag: "shots/" + tag + ".png"
pauses = []
pause_mod.inspect_pause = lambda reason, **kw: pauses.append(reason) or False

class Slot: occupied = False; blocked = False
class Frame:
    gold = 88; page = "备战"
    def __init__(self, pts): self.pts = pts
    def reward_orbs(self): return list(self.pts)
    def bench_slots(self): return [Slot()]
    def inventory_items(self): return []
    def has(self, *a, **kw): return False
class Game:
    def __init__(self): self.drags = 0
    def _drag_to(self, frame, sweep, done, msg, **kw):
        self.drags += 1; sweep(frame); return frame

# 装备栏误检点全过滤：不横扫直接 ready
ls.enabled = lambda: True
g = Game()
_, ready = rc.collect_rewards(g, Frame([(1598,236),(1594,311),(1609,316)]), "2-7")
assert ready and g.drags == 0, g.drags
# 区外真点照扫；计数跨 game 对象累计（重建不清零）
g1, g2 = Game(), Game()
rc.collect_rewards(g1, Frame([(1500,310)]), "3-1", max_sweeps=1)
assert rc._REWARD_STATE["3-1"]["count"] == 1
_, ready = rc.collect_rewards(g2, Frame([(1500,310)]), "3-1", max_sweeps=1)
assert ready and rc._REWARD_STATE["3-1"]["latch"]
assert any(kw.get("filtered") is not None for a,kw in logs
           if a == "reward_collect_unverified_evidence")
# stage 回退=新局清零不误闩
g3 = Game()
rc.collect_rewards(g3, Frame([(1500,310)]), "1-1", max_sweeps=1)
assert "3-1" not in rc._REWARD_STATE
# 主线不放宽：区外点照旧 pause
ls.enabled = lambda: False
pauses.clear()
rc.collect_rewards(Game(), Frame([(1500,310)]), "1-2", max_sweeps=1)
assert "reward_collect_unverified" in pauses
print("test_535 ok")
