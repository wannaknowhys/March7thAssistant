"""§547 菇菇嘎嘎双框误判 reward 修复。

1-8 HP32 双框①我的肚子就拜托你了（补给提前）②紫奶酪
咖啡（2 随机 4 费-5 血）未登记，误判 reward 几何暂停
活锁 1139 次。验：①两选项登记 known+跨类偏序肚子>
紫奶酪（用户定）+咖啡序螺丝钉(-4)>紫奶酪(-5)>亮晶晶
(-8)>智慧果(-10)；②perceive 实证面板判 option 选肚子；
③未登记双框形态（改名）不判 reward；④单奖励框仍判
reward；⑤低监督 undecided 默认最上落真动作、主线暂停。
"""
import os, sys, tempfile, types
from pathlib import Path
from types import SimpleNamespace as NS
_staging = Path(__file__).resolve().parent.parent
for _n, _p in [("custom", _staging), ("custom.core", _staging / "core")]:
    _m = types.ModuleType(_n); _m.__path__ = [str(_p)]
    sys.modules.setdefault(_n, _m)
os.environ["M7A_LOW_SUPERVISION"] = "1"
_tmp = tempfile.mkdtemp(prefix="m7a547_")
try:
    os.symlink(_staging, Path(_tmp) / "custom")
except FileExistsError:
    pass
os.chdir(_tmp)
from custom.core import tea_machine as tm

lib = tm.load_library()
subs = lib["dialogue_suboptions"]
assert subs["我的肚子就拜托你了"]["status"] == "known"
assert subs["紫奶酪咖啡"]["status"] == "known"
assert subs["紫奶酪咖啡"]["hp_cost"] == 5
for pair in (["我的肚子就拜托你了", "紫奶酪咖啡"],
             ["螺丝钉咖啡", "紫奶酪咖啡"],
             ["紫奶酪咖啡", "亮晶晶咖啡"],
             ["紫奶酪咖啡", "智慧果咖啡"]):
    assert pair in lib["partial_order"], pair
assert tm.decide_suboptions(
    ["紫奶酪咖啡", "我的肚子就拜托你了"], lib) == \
    "我的肚子就拜托你了"
assert tm.decide_suboptions(
    ["亮晶晶咖啡", "紫奶酪咖啡"], lib) == "紫奶酪咖啡"
assert tm.decide_suboptions(
    ["紫奶酪咖啡", "螺丝钉咖啡"], lib) == "螺丝钉咖啡"

def lb(t, x, y):
    return NS(text=t, point=(x, y))

def frame(header, rows):
    class Frame:
        def texts(self, area):
            if area == tm.HEADER_AREA:
                return [lb(header, 960, 165)]
            if area == tm.STAGE_AREA:
                return [lb("1-8", 840, 70)]
            if area == tm.PANEL_AREA:
                return [lb(t, 1150, y) for t, y in rows]
            return []
    return Frame()

# ② log 实证面板（13:33:40 texts 原样）
p = tm.perceive(frame("菇菇嘎嘎", [
    ("大变活兔！", 400),
    ("我的肚子就拜托你了！", 500),
    ("使二、三位面的补给阶段提前到对应位面开始。", 550),
    ("紫奶酪咖啡", 650),
    ("获得2个随机4费角色，失去5生命值。", 700),
    ("返回", 815)]))
assert p["state"] == "option", p
assert p["suboption"] == "我的肚子就拜托你了", p
assert p["unknown_gain_n"] == 0, p

# ③ 未登记双框（标题改名）不判 reward
p2 = tm.perceive(frame("菇菇嘎嘎", [
    ("大变活兔！", 400),
    ("未知选项甲！", 500),
    ("使二、三位面的补给阶段提前到对应位面开始。", 550),
    ("未知选项乙", 650),
    ("获得2个随机4费角色，失去5生命值。", 700),
    ("返回", 815)]))
assert p2["state"] != "reward", p2
# 双「获得」双框亦不判 reward
p3 = tm.perceive(frame("醒香猫语", [
    ("未知咖啡甲", 500),
    ("获得随机星徽，失去8生命值。", 550),
    ("未知咖啡乙", 650),
    ("获得20经验，失去10生命值。", 700),
    ("返回", 815)]))
assert p3["state"] != "reward", p3

# ④ 单奖励框（标题+获得+返回）仍判 reward
p4 = tm.perceive(frame("三人成行", [
    ("三人成行", 500),
    ("获得2星【三月七】", 550),
    ("返回", 815)]))
assert p4["state"] == "reward", p4

# ⑤ 低监督 undecided 默认最上；主线暂停
EXIT = {"state": "unknown", "stage": "1-8", "header": None,
        "cards": [], "panel": [], "texts": []}
CONFIRM = dict(p, panel=[
    {"text": "我的肚子就拜托你了！", "point": [1150, 500]},
    {"text": "确认", "point": [1150, 700]},
    {"text": "返回", "point": [1150, 815]}],
    texts=["我的肚子就拜托你了！", "确认", "返回"])

def run(first, seq):
    queue = list(seq); pauses, logs, clicks = [], [], []
    orig = tm.perceive
    tm.perceive = lambda frame: first
    try:
        tm.handle_tea(object(), frame("菇菇嘎嘎", []),
            click_fn=lambda point, label: clicks.append(
                (list(point), label)) or True,
            fresh_fn=lambda: (frame("菇菇嘎嘎", []),
                              queue.pop(0)),
            pause_fn=lambda r, g, pr, **d: pauses.append(r),
            log_fn=lambda a, ok, **d: logs.append((a, d)))
    finally:
        tm.perceive = orig
    return pauses, logs, clicks

undecided = dict(p, suboption=None, option_title=None)
pauses, logs, clicks = run(dict(undecided), [CONFIRM, EXIT])
assert not pauses, pauses
assert [c[1] for c in clicks] == \
    ["tea_option_box", "tea_option_confirm"], clicks
assert clicks[0][0] == [1170, 500], clicks
assert any(a == "tea_low_supervision_option_default"
           and d["option"] == "我的肚子就拜托你了"
           for a, d in logs), logs

os.environ["M7A_LOW_SUPERVISION"] = "0"
# low_supervision.enabled 读 env 须无缓存文件干扰：直接验
# _low_supervision_enabled 随 env 切换（构造注入 undecided）
if tm._low_supervision_enabled():
    tm._low_supervision_enabled = lambda: False
pauses, logs, clicks = run(dict(undecided), [])
assert pauses == ["tea_option_undecided"], pauses
assert not clicks, clicks
print("test_547 OK")
