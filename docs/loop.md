# 从选题到复盘

[实施票 #12](https://github.com/wozhendeshifwa/ai_queyang/issues/12) · 在仓库根目录运行。离线部分仅用 Python 3.12 标准库。示例终端为 PowerShell 7.2+。

## 一条命令看完整流程

```powershell
python -B -X utf8 -m oni_ai.loop demo
```

AI 根据用户预先授权作出的决定。用可复现的合成殖民地给出局势和复验顺序。规划器只看到当时的指标、可选任务、剩余额度、[公开资料的本地摘要](planning.md)和当时已登记的经验。隐藏的材料余量和气体交换系数留给[推演模型](simulation.md)。不调用生成模型。没有网络、游戏或模型也能完成这项演示。

| 观察什么 | 如何核对 |
| --- | --- |
| 问题和依据 | 供氧不足时优先用分支预演保留施工延迟，封闭通道积聚二氧化碳时选择独立沙盒。报告包含资料修订链接、预期方向和改善阈值。资料适用版本未知。 |
| 主动暂缓 | 11 号世界缺建材，施工未完成。同源再来时先查中断。13 号已经支持通风，再测同源也无法增加独立证据。 |
| 经验如何影响建议 | 固定 90 号世界的局势和候选，初始优先供氧。13、14 号支持通风后改选通风。15 号两路持平构成反例，暂停通风，16 号因此跳过。14、15 号的预测都在看到首份结果前冻结。 |
| 能否证明提升 | 最后一节另用[固定分组](simulation.md)和相同规划器，比较空库与训练库。每个未见世界只有一个候选或等待。默认 7 个世界中，5 个可比较且选择相同，2 个施工或采样未完成。结果不说明长期收益，也不回灌演示经验。 |
| 停手 | 90 号模拟人工接管，规划器返回 `stop`。离线流程从未派发游戏命令。真实接管要另验。 |

## 分进程复现预测与恢复

默认使用内存库。要保留进度，选择一个新的私有本地数据库。不要使用游戏、同步目录或其他任务的数据库。同一次演示只运行一个进程，始终沿用同一文件。

```powershell
$db = Join-Path $env:TEMP ("oni-learning-" + [guid]::NewGuid().ToString("N") + ".db")
python -B -X utf8 -m oni_ai.loop demo --database $db --steps 3
python -B -X utf8 -m oni_ai.loop review --database $db
python -B -X utf8 -m oni_ai.loop demo --database $db
python -B -X utf8 -m oni_ai.loop review --database $db --json
```

- `--steps` 仅限制这次进程可新增的成对结果数。传 0 可在首轮预测落盘后停下。传 3 时可见三份结果、两份待回读。重启后按原预测完成这两组。重跑已完成的演示只读回已有试验结果，单独的固定分组评测会重新运行。
- 研究初始预算为 6 组、720 模拟秒，每组预留 2 × 60 秒，未完成也不退回。示例预登记共 5 组，剩余 1 组、120 秒。复盘建议只比较一步，不下单。固定分组评测有单独的训练、评测成本和额度。
- 加 `--json` 查看详细报告。`decisions` 含当时可见的事件序号上限 `through`、决策前预算和选择依据。`pending` 是未决预测，`trials` 是已归档试验，`sequence` 可核对预测与结果的落盘先后。`replanning` 在同一未见局势下逐次重算优先级。`comparison` 提供分组摘要、逐世界两套选择、成本、误差和未完成项。
- `review` 只读，按当前有效记录重算同条件的独立来源。库中的 `source=game` 包括未完成的游戏预测。只有实测成对记录与同目录实验档案相符时才给出 `verified_game_pair=true`。撤回状态另列。该标记不负责核验账号、云同步或整个原生验收。用 [经验库命令](memory.md) 查看原事件与撤回原因。

## 切换到普通桥并验证停手

需要 Windows、.NET Framework 4.x 和本机兼容的游戏程序集。先用独立 C# 测试进程验证完整协议。下列命令仅构建与测试，不启动游戏或改玩家配置。

```powershell
$installation = Read-Host 'OxygenNotIncluded 安装目录'
$built = ./mod/build.ps1 -GameDir $installation -Test | ConvertFrom-Json
$managed = Join-Path $installation 'OxygenNotIncluded_Data\Managed'
python -B -X utf8 mod/tests/test_player.py --loop --managed $managed --harness $built.controlled_host --show
```

核对 `source=controlled`、同一任务从受理到完工、进程被中断后未重复投递、接管后无新单、零额度重启仍为零。测试进程使用合成世界。受控回执无法取得游戏实测资格。

要连接实机，先阅读[隔离决策](adr/0001-isolate-game-experiments.md)。仅在已获准丢弃本地进度的这台机器，按[一次性测试会话](local-session.md)备份配置、启动普通桥，核对游戏进程、会话、构建、世界、禁用沙盒及本地保存。其他环境默认保护正式进度，实验须有[独立环境](isolation.md)。有云同步冲突、账户异常或保存路径不明时停止。下例沿用已核对的普通会话 `$s`，可能实际施工。

```powershell
$endpoint = @('--session', $s.session, '--lineage', $s.lineage, '--source', 'game')
python -B -X utf8 -m oni_ai.loop player run @endpoint --map --actions 1 --seconds 120 --steps 180
```

在另一终端将 `$session` 设为同一会话号，执行以下命令。接管标记由桥在下一帧处理，已受理的蓝图仍可能继续施工。

```powershell
python -B -X utf8 -m oni_ai.loop player takeover --session $session
python -B -X utf8 -m oni_ai.loop player status --session $session
```

`player` 沿用[经营控制器](player.md)的全部参数和断点。重启须在 10 秒心跳期限内用同一会话，先收未决回执，再按任务号核实进度。动作在发送前扣除。看 `budget` 核对剩余额度，后续参数无法扩充原预算。未知回执、超时或接管后停止，不删标记、不换号重投。结束后按会话指南恢复配置。判断自动保存与继续目标的变化另需[轮换证据](rotation.md)。

## 在隔离的实验桥按观测选题

普通桥只发普通任务。以下接口可能启动额外的游戏进程。先按[实验桥指南](lab.md)完成独立工作区、保护范围、宿主和 `probe` 探测。使用那里的 `report`、`root`、`trial`、`lineage` 与 `host`，把手工选择第一处站位的步骤替换为以下调用。不要把普通会话、离线数据库或受控回执传给它。

```python
from oni_ai.loop import research

result = research(report, db_path=root / "memory.db", trial_id=trial,
                  lineage=lineage, host=host)
print(result["status"], result.get("reason"))
```

每个实验编号至多一对，各观察 60 模拟秒。沙盒从封闭通道上方一次读到二氧化碳的站位提出假设，结果用两个完整窗口的占比判定。分支由低氧局势触发，要求供电、藻类和可用站位，比较目标格终点氧气。条件欠缺、已有充分证据或反例时可能跳过。省略 `host` 可仅检查建议，有可行方案也返回 `blocked`。

沿用同一实测库，来自同一殖民地的副本始终用原谱系编号。只给独立新殖民地分配新谱系。每次另建受检工作区和试验号，规划器按来源、版本、条件和协议重估是否值得复验。普通桥未提供完整可比条件时，不把实验结论强套到当下施工。未见匹配的有效数据就保留未验证状态。

`run_pair` 负责冻结、核实起点、启动、采样、保护复核和归档。实际中断只用 [inspect_trial](lab.md) 核对原号，保留未决结果和现场，不把缺测算成反例。退出与恢复完成后再开始其他操作。可用 `loop review` 查看实测库，保留实验档案在库旁。不要公开本机路径、保存内容或完整原始日志。

## 回归

```powershell
python -B -X utf8 -m unittest discover -s tests
```

以上命令和受控测试都不能替代[原生验收](https://github.com/wozhendeshifwa/ai_queyang/issues/13)。实机还需单独核验完整地图、施工、接管、保存与重开、两类成对实验及跨世界复验。
