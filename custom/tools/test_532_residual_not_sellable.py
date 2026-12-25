"""§532 残名/未知卡不进 sell 意图。

2-7 残名光被 sell_outsider 选中卖、契约失败；3-1 bench2
残名详情修复失败闩锁放过后 sell_gate 放行，候选层须逐卡
过滤。验 sellable_name + AST 各卖出候选路径引用过滤。
"""
import ast
import sys
import types
from pathlib import Path

_staging = Path(__file__).resolve().parent.parent
for _name, _path in [("custom", _staging),
                     ("custom.core", _staging / "core"),
                     ("custom.strategies", _staging / "strategies")]:
    _m = types.ModuleType(_name)
    _m.__path__ = [str(_path)]
    sys.modules.setdefault(_name, _m)
from custom.core import data as _data
_data.DATA = _staging / "data"
from custom.core.unknown_gate import sellable_name

assert sellable_name("爻光") and sellable_name("刃")
assert not sellable_name("光")
assert not sellable_name("未知占用1")
assert not sellable_name(None) and not sellable_name("")
print("test_532 sellable_name ok")

for _fp, _min in [("strategies/qianxing_elation.py", 4),
                  ("strategies/bond_farm.py", 2),
                  ("core/prepare.py", 1),
                  ("core/coin_actions.py", 1)]:
    _src = (_staging / _fp).read_text(encoding="utf-8")
    _tree = ast.parse(_src)
    _calls = [n for n in ast.walk(_tree)
              if isinstance(n, ast.Call)
              and getattr(n.func, "id", getattr(n.func, "attr", ""))
              in ("sellable_name", "_sn532")]
    assert len(_calls) >= _min, (_fp, len(_calls))
    print("test_532", _fp, len(_calls), "filters ok")
print("test_532 all ok")
