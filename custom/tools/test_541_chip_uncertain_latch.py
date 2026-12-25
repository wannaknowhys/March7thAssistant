"""§541 芯片 uncertain 低监督闩锁：防火墙未学语义不活锁，主线暂停不变。"""
import sys, types
from pathlib import Path
_staging = Path(__file__).resolve().parent.parent
for _n, _p in [("custom", _staging), ("custom.core", _staging / "core")]:
    _m = types.ModuleType(_n); _m.__path__ = [str(_p)]
    sys.modules.setdefault(_n, _m)
from custom.core import intents
from custom.core import low_supervision as ls
import custom.core.pause as pause_mod
pauses = []
pause_mod.inspect_pause = lambda r, **kw: pauses.append(r) or False
logs = []
log = lambda a, ok, **kw: logs.append((a, kw))


class Board:
    stage = "2-1"; slots = ()


class State:
    coin_inventory = [["病毒防火墙LV.1", "other"]]
    _chip_defer_key = None


for enabled in (True, False):
    ls._CACHE.update(loaded=True, enabled=enabled, config={})
    ls.reset_counts(); pauses.clear(); logs.clear()
    b, s = Board(), State()
    # uncertain 意图成立并抢占（仲裁口径）
    assert intents.silver_wolf_chip_pending(b, s)["uncertain"] == \
        "unhandled_special_firewall"
    out = intents.maybe_equip_silver_wolf_chip(
        None, "FRAME", b, s, log, [])
    if enabled:
        assert out is None and not pauses, (out, pauses)
        assert any(a == "silver_wolf_chip_latched_skip"
                   for a, _ in logs)
        # 闩锁后 pending 不抢占、消费点返 None，不活锁
        assert intents.silver_wolf_chip_pending(b, s) is None
        assert intents.maybe_equip_silver_wolf_chip(
            None, "FRAME", b, s, log, []) is None
        assert not pauses
    else:
        assert out == "FRAME"
        assert pauses == ["silver_wolf_chip_uncertain"], pauses
        assert intents.silver_wolf_chip_pending(b, s) is not None
print("test_541 OK")
