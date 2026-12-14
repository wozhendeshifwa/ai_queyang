# 一次性世界里的成对实验

[#11](https://github.com/wozhendeshifwa/ai_queyang/issues/11) 使用单独的 `OniAiLab.dll`。普通游戏桥不编译实验代码。实验控制器没有接收外部结果并提升为游戏证据的命令。

AI 根据用户预先授权作出的决定。用户允许丢弃本机《缺氧》本地存档，因此在这台机器上增加一次性 Steam 进程入口。每组用一个独立进程，临时配置由[本机测试会话](local-session.md)备份和恢复。其他机器仍遵循[独立实验区](isolation.md)要求。本机结果无法证明独立来宾隔离或平台没有同步。不要更改 Steam 账户、上传存档或处理云冲突。

## 先做受控复验

Windows、PowerShell 7.2+、.NET Framework 4.x、Python 3.12。在仓库根目录执行。两条测试命令都不会启动游戏、安装模组或打开玩家存档。

```powershell
$installation = Read-Host '本机 OxygenNotIncluded 安装目录'
python -B -X utf8 -m unittest discover -s tests -p test_lab.py -v
$build = (./mod/lab/build.ps1 -GameDir $installation -Test | ConvertFrom-Json).artifact
```

构建引用游戏 766861 版真实程序集，在临时目录生成实验 DLL、清单并核对 7 个 Harmony 目标。另编译独立 C# 测试进程，运行与实验 DLL 相同的文件交接、控制和计时逻辑。通风样例对照在 300 段内始终为二氧化碳，候选占 60 段。制氧样例终点分别为 0 和 1250 克。另测迟到的 PID、接管、工位断线、电路过载、无可用电力、设备休眠及实际产氧速率为零。它们是测试输入，标为 `controlled`。替身即使被送进本机实测入口也不能取得结果授权。

## 原生入口

以下步骤实际启动游戏，依赖 #15 的 `oni_ai.local_session`。只在获准的本机一次性环境中执行。先退出游戏和重启器，核实没有其他测试会话、待处理的云冲突或文档目录同步程序。Steam 需已有有效许可。读取 [#15 的限制与恢复说明](local-session.md)，不要手工启用其他模组。

Steam 客户端和游戏库可以分盘。默认从当前用户的 Steam 登记路径查找客户端，也可向 `disposable_host` 传入 `steam_exe` 指定可信客户端的绝对路径。需要窗口化时再传 `windowed=True`，只在本次实验备份后临时调整 `kplayerprefs.yaml` 的全屏、宽度与高度三个已有整数，目标为 1366×768。退出后按 #15 恢复原文件。未写注册表。

在同一 PowerShell 会话准备参数。实验记录目录和保护范围应互不包含。保护范围填写要复核的独立、稳定、非同步本地文件或目录，排除配置工具需要临时改写的目录。手动副本和自动档会走不同的继续目标规则，分支使用已停写的普通本地手动导出。实验不从玩家存档目录直接取源。建议在距下次自动保存超过 60 个模拟秒时导出，给读档与施工留出余量。若自动保存向副本目录添加文件，工作区复核将中止这一组，不能移走新文件后沿用原编号。

```powershell
$env:LAB_GAME = $installation
$env:LAB_BUILD = $build
$env:LAB_PROFILE = Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'Klei/OxygenNotIncluded'
$env:LAB_DIR = Read-Host '已存在的专用本地实验记录目录'
$env:LAB_SCOPE = Read-Host '需保持不变的非空本地保护范围'
$env:LAB_LINEAGE = Read-Host '原殖民地代号（32 位小写十六进制，同源永远沿用）'
$env:LAB_ID = Read-Host '新实验号，例如 lab001'
$env:LAB_MODE = Read-Host 'sandbox 或 branch'
if ($env:LAB_MODE -eq 'branch') { $env:LAB_EXPORT = Read-Host '已完成的独立本地手动导出 .sav' }
python -B -X utf8
```

在 Python 中依次执行。保留本机的会话号、运行记录和保护证据，不公开导出路径或原始内容。

```python
import os
from pathlib import Path
from oni_ai.isolation import prepare_experiment, fingerprint_protected
from oni_ai.lab import Workspace, disposable_host, probe, run_pair, inspect_trial

env = os.environ
root, trial = Path(env["LAB_DIR"]), env["LAB_ID"]
mode, lineage = env["LAB_MODE"], env["LAB_LINEAGE"]
scope = (Path(env["LAB_SCOPE"]),)
export = Path(env["LAB_EXPORT"]) if mode == "branch" else None
before = fingerprint_protected(scope)
pair = prepare_experiment(root / "imports", run_id=trial, mode=mode, source=export, protected=scope)
workspace = Workspace(pair["manifest"], scope, before, export)
host = disposable_host(workspace=workspace, game_dir=env["LAB_GAME"],
                       build=env["LAB_BUILD"], profile=env["LAB_PROFILE"], lineage=lineage)
report = probe(host, mode=mode, fresh=(mode == "sandbox"))
print(report)
```

- `probe` 读取游戏版本、起点摘要、设置坐标、当前资源和候选站位，不会下实验命令。沙盒起点摘要来自真实设置坐标。分支起点摘要来自活动副本字节。要检查全新普通档的资源，用空白 sandbox 工作区、`probe(host, mode="branch", fresh=True)`。
- 每次沙盒启动进入新世界，选择相同坐标、设置和复制人，选择本地保存、启用沙盒并打开沙盒工具。禁止快速施工、调试即建、云保存。等待完成首次保存和解除初始暂停。分支由主菜单钩子调用 `LoadScreen.DoLoad`，只加载同一个起点的指定 `control/snapshot.sav` 或 `variant/snapshot.sav`，核对实际路径、存档摘要、非沙盒与禁云状态。
- 实验启动标记一旦出现，主菜单就禁止自动续档。即使参数冲突、PID 文件尚未发布或已接管，也不会放行续档。主菜单最多等 180 秒，只验证一次已发布的绑定。未指定实验启动标记的普通启动沿用游戏原行为。
- 有 `reason` 时先检查原因。若 `state.missing` 提示 `no_power`、`insufficient_algae`、`no_diffuser_site`、`no_powered_diffuser_site` 或 `no_measurement_site`，保留未完成记录，换用具备条件的新快照和新编号。
- AI 根据用户预先授权作出的决定。本机 766861 分支要求至少 33 kg 可用藻类、200 kg 可用金属和一处复制人可达的 1×2 空位。底格必须已有接通的普通电线，且同一电路上至少有一台通电的耗电设备。探测与开测时均核对线路安全负载、现有峰值、制氧机新增的 120 W，以及电池余量或实际发电。详见候选的 `supply`。电池有余量不能保证能撑过整个窗口，建议在工作时段准备闲置施工者和就近材料。
- 沙盒继续使用纵向三格。制氧分支的 `build_cell` 是底格，`gas_cell` 为其正上方实际出气口。通道与下层气体取同一邻列的上下两格，分别为 `barrier_cell` 和 `lower_cell`。探测优先列出出气口气体质量较低的候选。原生设备在局部气压过高时可能休眠。

下例采用第一处真实候选，实际研究也可直接传入规划器选出的相应 `kind=experiment` 决策。只执行有完整证据和预算的方案。

```python
def start_pair(report):
    state = report["state"]
    if state["missing"]:
        return dict(status="blocked", reason=state["missing"])
    place = state["sites"][0]
    airflow = mode == "sandbox"
    decision = dict(kind="experiment", topic="airflow" if airflow else "oxygen",
                    mode=mode, horizon=60, reason="与维持原样的对照核验目标格气体变化",
                    sources=["observation:site"], context=place["context"],
                    metric="co2_fraction" if airflow else "oxygen_g",
                    direction="lower" if airflow else "higher",
                    min_delta=0.1 if airflow else 50.0,
                    intervention="airflow_tile" if airflow else "oxygen_diffuser")
    return run_pair(decision, trial_id=trial, lineage=lineage, version=report["version"],
                    site=place["site"], start_hash=report["start_hash"],
                    # 沙盒预留 60 至 120 个模拟秒，在相同的游戏时刻检查两组起点。
                    start_tick=(report["tick"] // 300 + 2) * 300 if airflow else None,
                    db_path=root / "memory.db", host=host)

if "state" in report:
    print(start_pair(report))
```

## 运行、失败与恢复

1. `run_pair` 在数据库旁独占建立实验目录，先写预测。游戏预测还要先提交至经验库。每次建立进程前后和观测中复核 #5 工作区、两份副本、来源及保护范围。读档时只锁住导出并复核保护范围，让游戏能独占打开指定副本。读档后锁住该副本并复验摘要。启动器先执行 #15 的准备，再传 `-applaunch 457140 -oniLabSession <随机会话号>`，用 Win32 进程命令行、真实 PID、路径和进程句柄绑定。IPC 目录独占新建于本机临时目录，PID 文件第二行只在分支时带绝对副本路径。重复参数、普通会话标识或实验环境变量与命令行混用都会拒绝。
2. 两组依次完成。核对程序集、桥模块标识、世界、进程、起点、版本、条件、指定格及初始 tick。即使沙盒设置坐标相同，实际起点差异也会中断。候选组只改变预定因素。沙盒只清空指定可挖天然阻隔格，等模拟确认后放置透气砖。普通分支只通过普通游戏桥的施工检查下制氧机蓝图。两者均回读实际成品。制氧候选还要核对窗口终点该机的接线、通电、运行状态和氧气输出速率，留存于 `measurements.final.production`。未找到设备、断线、失电、休眠和未测得正产氧速率分别记作 `diffuser_missing`、`diffuser_disconnected`、`diffuser_unpowered`、`diffuser_idle` 和 `no_oxygen_output`。这些结果不能充当反例。对照维持原样。
3. 每组观察 60 个模拟秒，每秒 5 个 tick。上格二氧化碳按上一采样覆盖下一段计数，制氧看该格终点纯氧克数。连续缺一个 tick 即中断。施工受阻、到期未完成、未知、急情、人工暂停、断联、保护变化、世界切换或租约超时均不产生反例。控制器约每半秒续租，桥每帧核对，超过 4 秒失效。人工接管可在本地临时目录 `oni-lab-<会话号>` 创建 `takeover` 文件。
4. 探测或完成回执核对成功后，桥收到确认才请求本次游戏正常退出。已验证身份的观测期拒绝也可确认退出，仍记为未完成。接管、身份存疑、保护失效时不发这个确认。启动器等待退出并调用 #15 恢复。无回执、异常退出或配置变化时，先查现场，保持失败证据。超时不强杀进程。保留 `error.json` 和失败报告，`reason` 为最初拒绝原因，`cleanup.control` 或 `cleanup.variant` 分别列出退出与恢复结果。无法恢复时先确认进程退出，再按 #15 的同一会话号恢复。
5. 查 `inspect_trial(root / "memory.db", trial, source="game")`。原始观测与保护复核分别保留在该次实验目录。重放同号不再启动，未确定结果保留 `pending`。仅两组齐全并通过复核才写成对结果。无授权时用离线推演。受控进程、临时文件样本、编译成功均不能替代 #13 原生验收。该方案信任本机操作者、构建来源和私有临时目录，不能抵御同一用户下恶意进程协同篡改。
