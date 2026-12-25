"""上游适配层（R5）：custom 对上游私有函数的唯一访问点。

上游更新改名/改签名时只改这里。全部惰性 import（与抽取前 bond_farm
函数内 import 一致），避免模块加载期循环依赖。
"""


def _S():
    from tasks.weekly import currency_wars_strategy as S

    return S


def _ui():
    from tasks.weekly import currency_wars_ui as ui

    return ui


def costs():
    return _S().COSTS


def slot_priority(board, unit, zone):
    return _S().slot_priority(board, unit, zone)


def can_deploy_to(board, unit, zone):
    return _S()._can_deploy_to(board, unit, zone)


def progress(board):
    return _S()._progress(board)


def stronger_bench_copy(board, deployed, *, preserve_gear=True):
    # override 第 1 步 B1（2026-11-27）：改指 custom/core/move_rules 版
    # （strategy.py 原体已删）。preserve_gear 透传（_disassemble_for_upgrade
    # 用 preserve_gear=False）。
    from custom.core import move_rules

    return move_rules.stronger_bench_copy(board, deployed, preserve_gear=preserve_gear)


def can_move(board, src, tgt, *, replacing_same_name=False):
    # override 第 1 步 B3（2026-11-27）：改指 custom/core/move_rules 版
    # （strategy.py 原体已删）。
    from custom.core import move_rules

    return move_rules.can_move(board, src, tgt, replacing_same_name=replacing_same_name)


def anaxa_front_cover(board):
    # override 第 1 步 B2（2026-11-27）：改指 custom/core/move_rules 版
    # （strategy.py 原体已删）。
    from custom.core import move_rules

    return move_rules.anaxa_front_cover(board)


# §286 防炸别名：原生 currency_wars.py（current.patch 侧）仍以
# 旧名 _upstream.anaxa_front_fallback 调用，§276 删 fallback 字样
# 只改了 custom 侧、漏了原生调用点，_finish_preparation 一达该
# 分支即 AttributeError 进 recover_play_step 反复炸（15:54 实锤）。
# 平时不炸因该分支须 default_strategy 假+held_deployment None+
# 部署未 deferred 才达，custom 部署求解器通常先行。别名是 API
# 兼容不是 fallback 路径；原生侧改名同步后可删，test_286 扫描
# current.patch 的 _upstream.* 引用须全在 upstream 有定义。
anaxa_front_fallback = anaxa_front_cover


def deployment(board):
    # 状态机重构步骤 2（2026-11-29）：规划器重算经上游分发（与原
    # _next_deployment 调 strategy.deployment(board) 同一入口；wrapper
    # 内经 bond_farm 分发 coin/非 coin，并回填 _log_deploy 事件）。
    return _S().deployment(board)


def empty(slot):
    return _S()._empty(slot)


def high_anaxa_lineup():
    from tasks.weekly.currency_wars_strategy import HIGH_ANAXA, LINEUPS

    return LINEUPS[HIGH_ANAXA]


def investment_centers():
    return _ui().INVESTMENT_CENTERS


def label(text, point):
    return _ui().Label(text, point)
