"""§538 deploy_verify 低监督闩锁：同移动达限跳过先开战，主线暂停不变。"""
import sys, types
from pathlib import Path
_staging = Path(__file__).resolve().parent.parent
for _n,_p in [("custom",_staging),("custom.core",_staging/"core")]:
    _m=types.ModuleType(_n); _m.__path__=[str(_p)]; sys.modules.setdefault(_n,_m)
from custom.core import deployment as dep
from custom.core import low_supervision as ls
import custom.core.pause as pause_mod
logs=[]; dep._coin_log=lambda a,ok,**kw: logs.append((a,kw))
dep._save_fail_shot=lambda tag:"shots/x.png"
pauses=[]; pause_mod.inspect_pause=lambda r,**kw: pauses.append(r) or False

class U:
    def __init__(s,n,st=1): s.name,s.stars=n,st
class Slot:
    def __init__(s,z,i,u=None): s.zone,s.index,s.unit=z,i,u; s.occupied=u is not None
class Board:
    stage="2-2"; capacity=8; front_count=4; used=7; lineup=True; core=None
    def __init__(s): s.slots=[Slot("bench",1,U("爻光")),Slot("back",2)]
class Game:
    deployment_stage="2-2"; deployment_moves=(); held_deployment=None; deployment_history=set()
    def _deployment_layout(s,b): return "L"
dep.upstream.deployment=lambda b: ((b.slots[0],b.slots[1]),)
dep.upstream.can_move=lambda b,s,d: True

for enabled,expect_pause in [(True,0),(False,1)]:
    ls._CACHE.update(loaded=True,enabled=enabled,config={})
    pauses.clear(); logs.clear()
    pl=dep.DeploymentPlanner(); g=Game(); b=Board()
    for _ in range(2):  # 两次返回同移动、验证均失败（before=after）
        mv=pl.next(g,b); assert mv is not None, (enabled,mv)
    # 达限后重算：低监督闩锁返 None 开战；主线暂停后照常再试
    mv=pl.next(g,b)
    assert len(pauses)==expect_pause,(enabled,pauses)
    if enabled:
        assert mv is None and pl.latched
        assert any(a=="deploy_verify_latched_skip" for a,_ in logs)
        assert pl.next(g,b) is None  # 不活锁
    else:
        assert mv is not None and not pl.latched
print("test_538 OK")
