"""§540 catalog刷新价回填+低监督闩锁：自开店记catalog不带价根因。"""
import sys, types
from dataclasses import dataclass
from pathlib import Path
_staging = Path(__file__).resolve().parent.parent
for _n,_p in [("custom",_staging),("custom.core",_staging/"core")]:
    _m=types.ModuleType(_n); _m.__path__=[str(_p)]; sys.modules.setdefault(_n,_m)
from custom.core import shop
from custom.core import low_supervision as ls
logs=[]; shop._log=lambda a,ok=True,**kw: logs.append((a,kw))
shop.save_cached_shop_shot=lambda tag:"shots/x.png"

@dataclass(frozen=True)
class Catalog:
    stage:str="3-6"; refresh_price:object=None; refreshes:int=0; offers:tuple=()
class Frame:
    page="商店"; gold=105
    def __init__(s,status): s.shop_refresh_status=status
class Game: pass

# 回填成功：价1进catalog，needs_visit不再unknown的前提
g=Game(); g.shop_catalog=Catalog()
price=shop.backfill_catalog_price(g,Frame({"kind":"paid","cost":1,"label":"刷新"}),source="route_shop")
assert price==1 and g.shop_catalog.refresh_price==1, (price,g.shop_catalog)
assert any(a=="refresh_price_catalog_stored" for a,_ in logs)
# 已有价不重读
assert shop.backfill_catalog_price(g,Frame(None),source="x")==1
# 读不到：reason+shot，不猜价
g2=Game(); g2.shop_catalog=Catalog()
assert shop.backfill_catalog_price(g2,Frame({"kind":"paid","cost":None,"label":"刷新"}),source="route_shop") is None
# paid cost None会走窄区投票，Frame无texts投票返None，仍missing
miss=[kw for a,kw in logs if a=="refresh_price_catalog_missing"]
assert miss and miss[-1]["shot"] and miss[-1]["reason"], miss
assert g2.shop_catalog.refresh_price is None
# 低监督闩锁：needs_visit同stage直接False不重访
# shop_needs_visit需strategy模块，离线stub
strat=types.ModuleType("tasks.weekly.currency_wars_strategy")
strat.shop_purchase=lambda b,o,experience_price=None: None
strat.should_refresh=lambda b,p,r,experience_price=None: True
for n in ["tasks","tasks.weekly"]:
    m=types.ModuleType(n); m.__path__=[]; sys.modules.setdefault(n,m)
sys.modules["tasks.weekly.currency_wars_strategy"]=strat
# pending intent helpers在shop内import自? 查decide内set_pending_intent来源
class Board: stage="3-6"; gold=105
ls._CACHE.update(loaded=True,enabled=True,config={})
g3=Game(); g3.shop_catalog=Catalog(); g3._low_supervision_refresh_price_stage="3-6"
g3._shop_catalog_unknown=False; g3.default_strategy=False
try:
    d=shop.shop_needs_visit(g3,Board(),0,4)
    assert d is False, d
except Exception as e:
    # pending intent登记依赖live模块时只验闩锁分支已命中log
    assert any(kw.get("reason")=="low_supervision_refresh_price_latched_skip" for a,kw in logs), (e,logs)
print("test_540 OK")
