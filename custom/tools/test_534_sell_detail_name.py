"""§534 sell 详情读名修复回归测。

朋友 elation 2-5 卖爻光：详情面板明写爻光、employee_name
没读回，sell_detail_name_mismatch 暂停。验：①残名/读空走
§531 证据融合（label 拼接/羁绊+站位+费用唯一交集）定全名；
②读到别的已知全名融合不覆盖、照旧不符；③证据不足返原
读数不猜；④coin_actions 姓名门先新帧重试再融合、log 透传
detail_name 原读数（AST）。"""
import ast
import os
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
os.chdir(_staging.parent)

from custom.core import data as _data534
_data534.DATA = _staging / "data"
from custom.core import residual_name as rn


class Detail:
    def __init__(self, name, labels=()):
        self._name = name
        self._labels = labels

    def employee_name(self, local=False):
        return self._name

    def texts(self, area):
        return [types.SimpleNamespace(text=t) for t in self._labels]


_yao_labels = ("光", "3", "后台", "辅助", "千星商会", "欢愉")
# ① 残名光 + 羁绊/站位/费用唯一交集 -> 爻光
raw, resolved, source = rn.resolve_detail_name(
    Detail("光", _yao_labels), "爻光")
assert (raw, resolved) == ("光", "爻光"), (raw, resolved, source)
assert source == "bonds_role_cost", source
# ① 读空同融合
raw, resolved, source = rn.resolve_detail_name(
    Detail(None, _yao_labels), "爻光")
assert raw is None and resolved == "爻光", (raw, resolved, source)
# ① 名区 label 拼接含全名 -> detail_labels
raw, resolved, source = rn.resolve_detail_name(
    Detail("光", ("爻", "光", "3", "后台")), "爻光")
assert resolved == "爻光" and source == "detail_labels", (
    raw, resolved, source)
# ② 别的已知全名不覆盖
raw, resolved, source = rn.resolve_detail_name(
    Detail("知更鸟·晴歌", _yao_labels), "爻光")
assert (raw, resolved, source) == (
    "知更鸟·晴歌", "知更鸟·晴歌", "employee_name"), (
    raw, resolved, source)
# ③ 证据不足返原读数
raw, resolved, source = rn.resolve_detail_name(
    Detail("光", ("光",)), "爻光")
assert (raw, resolved, source) == ("光", "光", None), (
    raw, resolved, source)
print("test_534 resolve_detail_name ok")

# ④ AST：姓名门新帧重试在融合前、log 透传原读数
_src = (_staging / "core" / "coin_actions.py").read_text(
    encoding="utf-8")
assert "_fresh_frame(game, 0.5)" in _src
assert _src.index("_fresh_frame(game, 0.5)") < _src.index(
    "sell_detail_name_fused")
assert "detail_name_first=_raw_first" in _src
assert "detail_name=_current" in _src
_tree = ast.parse(_src)
_sell = [n for n in ast.walk(_tree)
         if isinstance(n, ast.FunctionDef) and n.name == "sell_card"]
assert len(_sell) == 1
print("test_534 coin_actions gate ok")
