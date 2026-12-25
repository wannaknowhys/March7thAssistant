"""低监督版导出（§359，§521 导出必须改）：master 单线绿软 zip。

组成：原生 March7thAssistant 固定基线 d791580（src 树，剔
.git/tests/website/docs）+ current.patch 按字节应用 + custom/
（源码+数据库+模板+design 文档，剔 archive/temp/check_*/
debug_*/test_*/截图/log/*.bak*/运行时账号态）+ 启动 bat +
README-低监督版.md + VERSION.txt。
注入低监督默认配置：low_supervision 开（无 pass_all_unknown/
disable_synthesis 等临时键）、strategy_mode=qianxing_elation/
rank_target=43（A6-1 最高命名档，§539 用户定以后一直跑最高难度冲分；§521 曾 A0-1 先跑通）、
bond_targets 重置干净模板（不带自号链路进度）。
log 上传/watch 系统不在仓库内，天然不带。

用法（VM 上）：
  python3 tools/export_low_supervision.py \
    --native ../src/March7thAssistant --patch ../current.patch \
    --out ~/workspace/m7a-low_supervision-export
产物 m7a-low_supervision-<日期>-<staging短hash>.zip + .sha256。
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

STAGING = Path(__file__).resolve().parent.parent

NATIVE_EXCLUDE_DIRS = {".git", "tests", "website", "docs",
                       "__pycache__", ".venv", "venv", "logs",
                       "config", "settings", "temp", ".pytest_cache"}
NATIVE_EXCLUDE_FILES = {"config.yaml"}
# §521 design 文档打包进产物（朋友是程序员，文档即共识面）
CUSTOM_EXCLUDE_DIRS = {"archive", "temp", "__pycache__", ".git",
                       "equip_fail_shots", "failures", "marks"}
CUSTOM_EXCLUDE_FILES = {
    "context_snapshot.json", "task_state.json", "coin_log.jsonl",
    "proc_history.jsonl", "low_supervision_candidates.jsonl",
    "match_state.json", "debug_state.json", "rank_state.json",
    "portrait_coverage.json",
}
CUSTOM_EXCLUDE_PREFIX = ("check_", "debug_", "test_")


def _ignore_native(_dir, names):
    return [n for n in names
            if n in NATIVE_EXCLUDE_DIRS or n in NATIVE_EXCLUDE_FILES
            or ".bak" in n]


def _ignore_custom(_dir, names):
    out = []
    for n in names:
        if n in CUSTOM_EXCLUDE_DIRS or n in CUSTOM_EXCLUDE_FILES:
            out.append(n)
        elif n.startswith(CUSTOM_EXCLUDE_PREFIX) and n.endswith(".py"):
            out.append(n)
        elif n.endswith((".pyc", ".log", ".jsonl")) or ".bak" in n:
            out.append(n)
    return out


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _clean_bond_targets(src):
    """§521 bond_targets 干净模板：保留 need/queue 结构，进度全清。"""
    raw = json.loads(Path(src).read_text(encoding="utf-8"))
    targets = {}
    for name, spec in (raw.get("targets") or {}).items():
        targets[name] = {"need": spec.get("need"),
                         "status": "pending",
                         "fail_count": 0, "history": []}
    return {
        "version": raw.get("version", 1),
        "note": "羁绊链路目标追踪注册表（低监督版干净模板，"
                "默认 enabled=false 不追踪；开追踪改 true 并设 "
                "current/queue）。need 为最高档含大师之路。",
        "enabled": False,
        "rank_target": 43,
        "difficulty": "A6-1",
        "current": None,
        "queue": list(raw.get("queue") or []),
        "targets": targets,
        "completed": {},
    }


README = r"""# m7a 低监督版部署手册（货币战争自动化）

这份 README 是写给**部署 agent** 看的：逐步照做、每步验判据、
不要跳步猜。源码明文 Python，解压即用，随便改。设计文档在
`custom/design/`（入口 `00-纲领/路由卡.md`），排障先读它。

一句话语义：低监督模式已开，无人值守不暂停——首遇新选项按
默认表自动选/跳过并记候选，感知未知续跑重读，任何暂停类都
跳过/硬推进，**永不半途弃局**（开局 1-1 刷开局照常）。

## 0. 前置条件（逐项确认，缺一停下报告）

- Windows 10/11；游戏《崩坏：星穹铁道》**简体中文**界面。
- 游戏**窗口化 1920x1080** 运行：游戏设置里显示模式选「窗口」、
  分辨率选 1920x1080。**高分屏（2K/4K）尤其不要全屏原生
  分辨率跑**，窗口化固定 1920x1080 即可，桌面分辨率不用改。
  DPI 缩放 100%，不要拖动缩放窗口。感知模板/坐标按
  1920x1080 标定，换分辨率全错，这是最大兼容风险。
  判据：游戏设置里显示模式=窗口、分辨率=1920x1080。
- Python **3.12+**（3.12/3.13/3.14 均可）。判据：管理员
  PowerShell 里 `py -3.12 --version` 或 `python --version`
  输出 3.12 以上。没有就先装 python.org 官方版，勾
  "Add python.exe to PATH"。
- **管理员权限 + UAC**：游戏自动化要管理员输入通道，非管理员
  启动 bat 会明确提示并退出（这是预期行为，不是故障）。
  正确姿势：右键 `启动货币战争.bat` →「以管理员身份运行」→
  UAC 弹窗点「是」。agent 部署时提醒用户：UAC 弹窗需要人
  在屏幕前点一次，agent 点不了；没点「是」进程不会启动。
  症状对照：bat 窗口一闪而过/提示不是管理员 = 没提权；
  游戏在跑但鼠标键盘毫无动作 = 提权没成功或游戏窗口没在前台。
- 账号已解锁货币战争，入口可达；首次部署需联网装依赖。

## 1. 首次手动准备（启动脚本前，人先做完）

1. 手动进游戏，把局外对话、剧情、红点引导点完；「优势布局
   也更新了，记得激活」这类气泡点进对应页面再返回消掉
   （脚本不处理局外引导，气泡挡入口会卡在大厅进不去）。
   优势布局天赋点不点、点什么由用户自己决定，脚本不管。
2. 手动进过一次货币战争（到大厅即可），确认入口、难度、
   职级都已解锁，顺手把游戏设成窗口化 1920x1080（高分屏
   不要全屏原生分辨率）。
3. 教学局主角光环节点第一次出现时建议手动选一次处置，
   之后同类节点按默认表自动选；选完再放无人值守。

## 2. 安装（逐步 + 验证判据）

解压 zip 到任意目录（路径尽量纯英文、无空格，如 `D:\m7a\`）。
**推荐用 uv 安装**（项目带 `pyproject.toml`+`uv.lock`，uv 会
自动建 `.venv` 并按锁文件装依赖，不用先装 Python）。在该目录
管理员 PowerShell 逐步执行：

```powershell
# 没装 uv 先装（已装跳过）
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
uv sync
```

- uv 判据：`uv --version` 有输出；`uv sync` 结束无红色 ERROR，
  `.venv\Scripts\python.exe` 存在。依赖多（PySide6/selenium/
  openvino 等），首次安装慢且需联网，耐心等，不要中途关窗口；
  装不上先查网络/代理，重跑 `uv sync` 可续装。
- 编译判据：`uv run python -m compileall -q custom tasks`
  无输出、退出码 0。
- 备选（无 uv 时 pip 法）：`py -3.12 -m venv .venv` 后
  `.venv\Scripts\python.exe -m pip install -r requirements.txt`，
  判据同上（`Successfully installed ...`）。
- 配置判据（三个文件内容应为）：
  - `custom\data\strategy_mode.json` =
    `{"mode": "qianxing_elation", "elation_profile": "qianxing", "rank_target": 43}`
    （千星优先、A6-1 最高命名档难度一直跑；拨盘可选最高
    即选最高，段位低不影响拨档）
  - `custom\data\low_supervision.json` =
    `{"low_supervision": true, "same_reason_limit": 3}`
    （不要加 pass_all_unknown/disable_synthesis 临时键）
  - `custom\data\bond_targets.json` 里 `"enabled": false`
    （羁绊链路追踪默认关，不用管）

## 3. 启动与暂停

- 启动：游戏先进到大厅或货币战争内，右键
  `启动货币战争.bat` 以管理员身份运行，UAC 点「是」。
  bat 循环启动 `main.py currencywarsloop`：进程异常退出
  10 秒后自动重启接管续当前局（不结算、不弃局）；连续异常
  退出 10 次停机并提示看 log。
- **F11 暂停/恢复**：按一次暂停（画面停住、log 记
  `pause_origin reason=f11`），再按一次恢复。用户手动玩时
  先 F11 暂停或关 bat 窗口，不要与脚本抢鼠标。
- 停机：关 bat 窗口即可；下次启动自动接管当前局续跑。

## 4. 正常运行长什么样（log 判读）

主 log：`custom\data\coin_log.jsonl`（每行一个 JSON，
`ts` 时间、`action` 动作、`stage` 关卡如 `1-1`/`2-4`/`3-7`）。
原生 log：`logs\<日期>.log`。正常形态：

- 开局刷：1-1 环境/投资卡没命中目标时会放弃重开，log 出现
  「1-1 开局未刷到目标星徽，放弃重开」+ 新局环境选择，
  每轮约 1 分钟，连刷多次属正常（命中集宽，通常几轮内进局）。
- 推进：stage 从 1-1 往 3-7 走，coin_log 持续有
  intent/shop/deploy 类 action，ts 不断刷新；备战/商店/
  战斗交替，血量金币在截图 overlay 左上/右下可见。
- 局终：coin_log 出现 `game_end_status`，summary 含
  通关/失败、stage、HP、金、Lv、千星成员；随后自动开新局。
- 低监督处置：出现 `low_supervision_disposition` =
  首遇/未知被默认处置续跑，正常；`pause_origin` 后紧跟
  disposition 也是正常（记了暂停点但没真停）。

## 5. 低监督语义（别误判为故障）

- 首遇新选项：按默认表自动选/跳过（神迹库外不买、黑市未知
  跳过、投资选已知最优全未知选第一张、茶歇选左、光环/
  控制台选偏序极大元无偏序选第一项），并记进
  `custom\data\low_supervision_candidates.jsonl`。
- 感知未知：重读/跳过该步硬推进，不停机等人工。
- **永不半途弃局**：只有 1-1 开局刷会放弃重开；局中任何
  异常都不结算、不重置，重启也是接管续当前局。
- 连续异常退出 10 次 bat 停机：这是真故障，看第 7 节。

## 6. agent 巡查建议（频率不限，靠证据判断）

巡查不用高频，任意时刻按这三件套判断死活：

1. log 时间戳：`coin_log.jsonl` 尾行 `ts` 距现在几分钟内
   = 在跑；超过 10 分钟没新行 = 疑似卡死/停机，看 bat 窗口
   是否还在、进程是否在。
2. 进程单例：任务管理器/PowerShell
   `Get-CimInstance Win32_Process -Filter "Name='python.exe'"`
   应只有一组 `main.py currencywarsloop`（父+子两个 python
   属正常一组）；两组以上先停 bat 再重启，不要叠跑。
3. 截图：截全屏看 stage/血/金与 log 尾是否对得上；画面停在
   对话/气泡/结算页而 log 不动 = 局外引导挡路，手动点掉。
- 暂停三段信息在哪：coin_log 里 `pause_origin` 行含
  reason/stage/调用栈，`low_supervision_disposition` 行含
  处置动作；截图在 `custom\data\equip_fail_shots\`。
  汇报故障带上：症状（画面+stage）、log 尾 50 行、截图。

## 7. 常见故障表

| 症状 | 原因 | 处置 |
|---|---|---|
| bat 提示不是管理员/一闪而过 | 没提权 | 右键以管理员身份运行，UAC 点「是」 |
| 游戏在跑但鼠标不动 | 提权失败/窗口没前台 | 确认管理员启动，点一下游戏窗口置前 |
| 卡在大厅进不去货币战争 | 局外对话/优势布局气泡挡入口 | 手动点完对话、进优势布局页返回消气泡 |
| 当前界面：未知反复刷 | 悬停 tooltip/弹窗遮挡 | 鼠标移到角落或点空白处，截图确认 |
| 合成少合一件 | 合成预览识别不成取消该对并抑制重试 | 已知问题，不活锁，不用管 |
| 爻光计数偶有偏差 | 详情 OCR 把「爻光」截成「光」按未知不误卖 | 已知感知欠账，不用管 |
| uv sync 装不上 | 网络/代理 | 换网或配代理，重跑 `uv sync` 续装；或走 pip 备选法 |
| 连续异常退出 10 次停机 | 真故障 | 带 coin_log 尾+截图回传定位 |
| 开局连刷很多轮 | 环境卡没命中 | 正常，命中集宽，耐心等；超 30 轮回传 log |

## 猫（赛飞儿）口径

没有猫时商店见到且买得起就早早买首张（不为她刷商店、副本
不主动买、自然合并可接受）；高优先级维持在场上后排，普通
outsider 挤不下；卖出保护到 3-7，终局可卖换金/腾位；装备
不优先给她（主力先、富余顺其自然）；星徽佩戴候选正常轮到
就给。挤币机制已删除，不再产币。

## 已知问题

- 合成预览：部分装备对预览识别做不成时取消该对合成并抑制
  重试（不会活锁），表现为少合一件，不影响整局。
- 爻光残名：见故障表。
- 经济未校准：A0-1 金币/利息节奏未经实机校准，首局跑完
  回传 coin_log 尾部以便校准。
- 依赖首次安装慢且需联网（见第 2 节）。

## 更新与回传

- 更新：新 zip 整包覆盖解压。先备份你改过的
  `custom\data\*.json` 配置与
  `low_supervision_candidates.jsonl`，覆盖后放回；
  数据库/模板生长（custom\data 下头像/模板目录）覆盖前
  一并备份保留，不要被新包旧库冲掉。VERSION.txt 记
  staging commit 与导出日期，对版本先看它。
- 回传：`custom\data\coin_log.jsonl` 尾部（或整文件）、
  `low_supervision_candidates.jsonl`、故障截图
  `custom\data\equip_fail_shots\` 最新几张。候选登记回传
  可反哺登记库，下个版本首遇就不用默认选了。
"""

BAT = """@echo off
chcp 65001 >nul
pushd %~dp0
net session >nul 2>&1
if %errorlevel% neq 0 (
  echo [m7a] 当前不是管理员权限. 游戏自动化需要管理员输入通道,
  echo [m7a] 请右键 启动货币战争.bat 选择 以管理员身份运行.
  pause
  popd
  exit /b 1
)
set M7A_LOW_SUPERVISION=1
if not exist .venv\\Scripts\\python.exe (
  echo 首次运行: 用 uv 建 venv 装依赖, 需联网, 可能较慢请勿关窗口...
  where uv >nul 2>&1 && uv sync
  if not exist .venv\\Scripts\\python.exe (
    echo 未找到 uv, 改走 pip 备选法...
    py -3.12 -m venv .venv || python -m venv .venv
    .venv\\Scripts\\python.exe -m pip install --upgrade pip
    .venv\\Scripts\\python.exe -m pip install -r requirements.txt
  )
)
set /a FAILS=0
:loop
.venv\\Scripts\\python.exe main.py currencywarsloop --non-interactive
set CODE=%ERRORLEVEL%
echo [m7a] 进程退出 code=%CODE%
if %CODE%==0 goto done
set /a FAILS+=1
if %FAILS% GEQ 10 (
  echo [m7a] 连续异常退出 10 次, 停机. 看 custom\\data\\coin_log.jsonl 尾部.
  pause
  goto done
)
echo [m7a] 10 秒后重启接管...
timeout /t 10 /nobreak >nul
goto loop
:done
popd
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--native", required=True)
    ap.add_argument("--patch", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    native = Path(args.native).resolve()
    patch = Path(args.patch).resolve()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    try:
        head = subprocess.run(
            ["git", "-C", str(STAGING), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True).stdout.strip() or "unknown"
    except Exception:
        head = "unknown"
    stamp = time.strftime("%Y%m%d")
    name = f"m7a-low_supervision-{stamp}-{head}"
    build = out / "build" / name
    if build.exists():
        shutil.rmtree(build)
    build.mkdir(parents=True)
    shutil.copytree(native, build, ignore=_ignore_native,
                    dirs_exist_ok=True)
    # patch 按字节应用（CR 敏感，§341/§521 教训）
    r = subprocess.run(["git", "apply", "--whitespace=nowarn",
                        str(patch)], cwd=build,
                       capture_output=True, text=True)
    if r.returncode != 0:
        print("patch apply failed:\n", r.stdout, r.stderr)
        return 1
    shutil.copytree(STAGING, build / "custom",
                    ignore=_ignore_custom, dirs_exist_ok=True)
    # 注入低监督默认配置（§521：rank 1、bond 干净、无临时键）
    data = build / "custom" / "data"
    (data / "low_supervision.json").write_text(json.dumps(
        {"low_supervision": True, "same_reason_limit": 3},
        ensure_ascii=False), encoding="utf-8")
    (data / "strategy_mode.json").write_text(json.dumps(
        {"mode": "qianxing_elation",
         "elation_profile": "qianxing", "rank_target": 43},
        ensure_ascii=False), encoding="utf-8")
    (data / "bond_targets.json").write_text(json.dumps(
        _clean_bond_targets(STAGING / "data" / "bond_targets.json"),
        ensure_ascii=False, indent=1), encoding="utf-8")
    for junk in CUSTOM_EXCLUDE_FILES:
        p = data / junk
        if p.exists():
            p.unlink()
    shots = data / "equip_fail_shots"
    if shots.exists():
        shutil.rmtree(shots)
    (build / "README-低监督版.md").write_text(README, encoding="utf-8")
    (build / "启动货币战争.bat").write_text(BAT, encoding="utf-8")
    (build / "VERSION.txt").write_text(
        f"staging_commit={head}\nexported={time.strftime('%Y-%m-%d %H:%M')}\n"
        f"native_baseline=d791580\npatch={patch.name} "
        f"sha256={_sha256(patch)}\n", encoding="utf-8")
    zip_path = out / f"{name}.zip"
    files = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED,
                         compresslevel=6) as z:
        for p in sorted(build.rglob("*")):
            if p.is_file():
                z.write(p, f"{name}/{p.relative_to(build)}")
                files += 1
    digest = _sha256(zip_path)
    (out / f"{name}.zip.sha256").write_text(
        f"{digest}  {name}.zip\n", encoding="utf-8")
    print(json.dumps({"zip": str(zip_path), "files": files,
                      "bytes": zip_path.stat().st_size,
                      "sha256": digest, "build": str(build)},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
