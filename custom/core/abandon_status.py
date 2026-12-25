"""§171 快速弃局判定节点（AST 递归展开：判定在 prepare 展开之前）。

用户 2026-12-15 16:35 定：快速跳过（弃局）应先生效，走到部署/
开拓商店之前。本局实锤链：opening.resolve 未命中只置 confirmed、
没置 opening，_maybe_abandon 要两旗齐才抛；match 策略见 opening
旗假又把 confirmed 清掉（§63 旧口径）；16:22 unknown_gate 先暂停、
16:30 重启 reset_all 清旗、takeover 因 already_checked 跳过，
错局被当正常局部署到开拓商店才停。

§312 用户定：除 1-1 外不弃局。本模块是弃局判定的单一重导点：stage 恰 1-1、target 未定、
machine_env 已知且不在命中集（_env_ok 三值 False）=> 确知错局，
opening+confirmed 双旗同置。env 未知（None）不猜——由 takeover
悬停读面板补证据；env 命中/target 已定/stage 非 1-1 不弃（1-2 起哪怕 env 错也打下去，
不误弃命中局与接管正常中局）。already_checked 不挡重导：checked 只记
「读过面板」，不是「判定已生效」。
"""

ABANDON_STAGES = ("1-1",)


def abandon_allowed(stage):
    """§312：只有确知 stage=1-1 才许弃局；None/其他一律不弃。"""
    return stage in ABANDON_STAGES


def clear_abandon_flags(game):
    """清弃局双旗+seen（stage 已过 1-1 时残旗不得跨关生效）。"""
    game._custom_abandon_opening = False
    game._custom_abandon_confirmed = False
    game._custom_abandon_seen = 0
    game._custom_prepare_abandon_seen = False


def rederive_abandon(game, stage, *, env=None, target="__read__",
                     env_ok=None):
    """从已知 env 重新导出弃局判定；确知错局置双旗返 True。

    env/target/env_ok 可注入（离线测试）；不注入时懒读
    choice_machine.machine_env / hooks.CURRENT_TARGET /
    coin_actions._env_ok。读不到即证据不足，返 False 不猜。
    """
    if stage not in ABANDON_STAGES:
        return False
    if target == "__read__":
        try:
            from custom import hooks as _hooks
            target = _hooks.CURRENT_TARGET
        except Exception:
            return False
    if target is not None:
        return False
    if env is None:
        try:
            from custom.core.choice_machine import machine_env
            env = machine_env(game)
        except Exception:
            return False
    if env is None:
        return False
    if env_ok is None:
        try:
            from custom.core.coin_actions import _env_ok
            env_ok = _env_ok(env, target)
        except Exception:
            return False
    if env_ok is not False:
        return False
    game._custom_abandon_opening = True
    game._custom_abandon_confirmed = True
    try:
        from custom.core.coin_actions import _log
        _log("abandon_rederive", True, stage=stage, env=env)
    except Exception:
        pass
    return True


def abandon_gate(game, stage):
    """§171 商店路由前判定门：返 "abandon"/"pending"/None。

    stage 恰 1-1 且 target 未定时，env 已知错局返
    "abandon"（双旗已置），env 未知返 "pending"（证据不足，
    先回棋盘 takeover 悬停补证据，不在商店里先买后判）；
    env 命中/target 已定/stage 非 1-1 返 None（正常处理）。
    """
    if stage not in ABANDON_STAGES:
        return None
    try:
        from custom import hooks as _hooks
        if _hooks.CURRENT_TARGET is not None:
            return None
    except Exception:
        return "pending"
    try:
        from custom.core.choice_machine import machine_env
        env = machine_env(game)
    except Exception:
        env = None
    if env is None:
        return "pending"
    if rederive_abandon(game, stage, env=env, target=None):
        return "abandon"
    try:
        from custom.core.coin_actions import _env_ok
        return None if _env_ok(env, None) is True else "pending"
    except Exception:
        return "pending"
