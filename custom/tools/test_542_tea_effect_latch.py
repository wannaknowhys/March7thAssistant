"""§542 茶歇奖励开启优先+效果不匹配低监督闩锁+截图节流。

1-8 巧兔行动/物资就交给你挑选了效果不匹配 continue_safe
活锁 854 次刷截图。验：①perceive 开启钮+登记 header
先于 option 判 claim（标题残缺）；②option 态开启候选
先点开启不进效果校验；③低监督不匹配首试点选项框、
再试点返回+stage 排除父卡，无暂停；④主线不匹配照旧
暂停；⑤同因暂停截图 120 秒节流只落首张。
"""
import os, sys, tempfile, types
from pathlib import Path
from types import SimpleNamespace as NS
_staging = Path(__file__).resolve().parent.parent
for _n, _p in [("custom", _staging), ("custom.core", _staging / "core")]:
    _m = types.ModuleType(_n); _m.__path__ = [str(_p)]
    sys.modules.setdefault(_n, _m)
os.environ["M7A_LOW_SUPERVISION"] = "1"
_tmp = tempfile.mkdtemp(prefix="m7a542_")
try:
    os.symlink(_staging, Path(_tmp) / "custom")
except FileExistsError:
    pass
os.chdir(_tmp)
from custom.core import tea_machine as tm
from custom.core import low_supervision as ls
_orig_perceive = tm.perceive

def lb(t, x, y):
    return NS(text=t, point=(x, y))

class Frame:
    def texts(self, area):
        if area == tm.HEADER_AREA:
            return [lb("巧兔行动", 960, 165)]
        if area == tm.STAGE_AREA:
            return [lb("1-8", 840, 70)]
        if area == tm.CLAIM_BUTTON_AREA:
            return [lb("开启", 960, 970)]
        if area == tm.PANEL_AREA:
            return [lb("物资就交给你挑选了", 1150, 625),
                    lb("返回", 1150, 815)]
        return []

# ① 奖励态优先于 option 效果校验
p = _orig_perceive(Frame())
assert p["state"] == "claim" and p["claim_button"], p

OPTION = {"state": "option", "stage": "1-8", "header": "巧兔行动",
          "cards": [], "suboption": "物资就交给你挑选了",
          "suboptions": ["物资就交给你挑选了"], "unknown_gain_n": 0,
          "option_title": {"text": "物资就交给你挑选了",
                           "point": [1150, 625]},
          "panel": [{"text": "物资就交给你挑选了", "point": [1150, 625]},
                    {"text": "效果读不到", "point": [1150, 675]},
                    {"text": "返回", "point": [1150, 815]}],
          "texts": ["物资就交给你挑选了", "返回"]}
EXIT = {"state": "unknown", "stage": "1-8", "header": None,
        "cards": [], "panel": [], "texts": []}

def run(first, seq):
    queue = list(seq); pauses, logs, clicks = [], [], []
    tm.perceive = lambda frame: first
    tm.handle_tea(object(), Frame(),
        click_fn=lambda point, label: clicks.append((list(point), label)) or True,
        fresh_fn=lambda: (Frame(), queue.pop(0)),
        pause_fn=lambda r, g, pr, **d: pauses.append(r),
        log_fn=lambda a, ok, **d: logs.append((a, d)))
    return pauses, logs, clicks

# ② option 态开启候选先领取
opt_claim = dict(OPTION, claim_button_candidate={"text": "开启", "point": [900, 970]})
pauses, logs, clicks = run(opt_claim, [EXIT])
assert clicks == [([960, 970], "tea_claim_open")], clicks
assert not pauses, pauses

# ③ 低监督不匹配：首试点框（fresh 仍 option 无确认）-> 点返回排除
tm._TEA_EFFECT_LATCH.clear(); tm._TEA_STAGE_EXCLUDED.clear()
pauses, logs, clicks = run(OPTION, [OPTION] + [EXIT]*5)
assert [c[1] for c in clicks] == ["tea_option_box", "tea_option_return"], clicks
assert not pauses, pauses
assert ("1-8", "巧兔行动") in tm._TEA_STAGE_EXCLUDED
assert any(a == "tea_effect_mismatch_latched_click" for a, _ in logs)
assert any(a == "tea_effect_mismatch_latched_return" for a, _ in logs)

# ④ 主线照旧暂停
os.environ["M7A_LOW_SUPERVISION"] = "0"; ls._CACHE.update(loaded=False)
pauses, logs, clicks = run(OPTION, [])
assert pauses == ["tea_option_effect_text_mismatch"], pauses
assert not clicks, clicks

# ⑤ 截图节流：低监督同因连暂停只落首张
os.environ["M7A_LOW_SUPERVISION"] = "1"; ls._CACHE.update(loaded=False)
tm._TEA_PAUSE_SHOT_LAST.clear()
shots = []
import custom.core.coin_actions as ca
orig_shot = getattr(ca, "_save_fail_shot", None)
ca._save_fail_shot = lambda tag: shots.append(tag) or "shots/x.png"
import custom.core.pause as pause_mod
orig_pause = pause_mod.inspect_pause
details = []
pause_mod.inspect_pause = lambda r, **kw: details.append(kw)
try:
    for _ in range(3):
        tm._pause("tea_option_effect_text_mismatch", object(),
                  dict(OPTION), option="物资就交给你挑选了")
finally:
    pause_mod.inspect_pause = orig_pause
    if orig_shot:
        ca._save_fail_shot = orig_shot
assert len(shots) == 1, shots
assert [d.get("shot_throttled") for d in details] == [False, True, True], details
print("test_542 OK")
