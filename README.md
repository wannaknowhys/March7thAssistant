# ⚠️ 特殊用途个人改造版 — 误入请去上游原版

> **这不是三月七小助手原版。** 这是个人特殊用途改造版：只做
> 《崩坏：星穹铁道》「货币战争」自动化，默认低监督无人值守
> 硬推进（首遇自动选、感知未知续跑、永不半途弃局），
> 千星优先、A0-1 起步。找原版/通用功能/官方支持的，
> 请去上游：**https://github.com/moesnow/March7thAssistant**
>
> **本仓 Issues 已关闭，不受理问题、不承诺支持。**
> 货币战争以外的问题请去上游提。
>
> 许可：GPL-3.0（见 LICENSE）。本仓 fork 自
> moesnow/March7thAssistant（基线 d791580），改动标注：
> 新增 `custom/` 目录（货币战争策略/感知/登记库/低监督模式）、
> 原生代码少量 hunks、默认配置改为低监督开+
> qianxing_elation 千星优先+rank_target=43（A6-1最高难度）。
> 子模块 3rdparty/ 为指针引用（Auto_Simulated_Universe
> AGPL-3.0、Fhoe-Rail GPL-3.0），未平铺其代码。
>
> 免责：自动化违反游戏用户协议，可能导致账号处罚；
> 仅供学习研究，使用后果自负，不提供任何担保。
> 游戏截图/模板素材版权归 miHoYo。

---

# m7a 低监督版部署手册（货币战争自动化）

这份 README 是写给**部署 agent** 看的：逐步照做、每步验判据、
不要跳步猜。源码明文 Python，解压即用，随便改。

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

clone 本仓到任意目录（路径尽量纯英文、无空格，如 `D:\m7a\`），并初始化子模块：`git submodule update --init`。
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

- 更新：`git pull` 后重新初始化子模块。先备份你改过的
  `custom\data\*.json` 配置与
  `low_supervision_candidates.jsonl`，覆盖后放回；
  数据库/模板生长（custom\data 下头像/模板目录）覆盖前
  一并备份保留，不要被新包旧库冲掉。VERSION.txt 记
  staging commit 与导出日期，对版本先看它。
- 回传：`custom\data\coin_log.jsonl` 尾部（或整文件）、
  `low_supervision_candidates.jsonl`、故障截图
  `custom\data\equip_fail_shots\` 最新几张。候选登记回传
  可反哺登记库，下个版本首遇就不用默认选了。
