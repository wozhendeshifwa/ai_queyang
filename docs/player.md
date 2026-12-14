# 从游戏观测到施工回读

[第 10 票](https://github.com/wozhendeshifwa/ai_queyang/issues/10) · Windows、Python 3.12 标准库。命令在仓库根目录的 PowerShell 7.2 以上版本运行。控制器只连接[普通游玩桥](game-bridge.md)，不安装模组、不启动游戏、不改玩家配置，也没有沙盒入口。

## 先在受控宿主复现

将 `$installation` 设为本机 Steam 游戏安装目录。需要本机 .NET Framework 4.x 的 64 位编译器。

```powershell
$built = ./mod/build.ps1 -GameDir $installation -Test | ConvertFrom-Json
$managed = Join-Path $installation 'OxygenNotIncluded_Data\Managed'
$hostArgs = @('--managed', $managed, '--harness', $built.controlled_host)
python -B -X utf8 mod/tests/test_player.py @hostArgs
python -B -X utf8 mod/tests/test_player.py @hostArgs --show PlayerTests.test_legal_bed_then_new_controller_reads_completion_before_replanning
```

第二条 Python 命令显示控制器的实际输出。第一次运行发现一名复制人没有床，复核第 8 格，在砂岩库存可用时提交床铺。宿主注入完工后，另一个 Python 进程读取同一 `task_id` 的 `completed`。两条结果都带 `source=controlled`。删去末尾测试名可查看所有场景，包括挖掘、缺料、不可达、停滞、紧急暂停、人工接管、超时和发送进程被终止后的回执核实。这里运行了真实 C# 协议，Unity 世界由受控数据代替。

## 连接普通游戏会话

先按宿主验收流程确认允许操作的测试世界、进程、构建、保存与云同步边界。实验室会话不能接入。已经由本地会话工具准备好通道时，直接用它返回的 `session` 和 `lineage`，不要再建另一个通道。

单独测试协议可用以下命令新建空通道。复验同一殖民地要传 `--lineage` 沿用原代号。

```powershell
$ids = python -B -X utf8 -m oni_ai.player prepare | ConvertFrom-Json
```

宿主和控制器使用相同的本机私有临时目录。普通桥的输入方式二选一。

- 宿主子进程环境量 `ONI_AI_SESSION`、`ONI_AI_LINEAGE`。
- Steam 另起进程时，可在 `-applaunch 457140` 后加 `-oniAiSession <session> -oniAiLineage <lineage>`。传值各一次，均为 32 位小写十六进制。命令行可能进入游戏日志，只使用无身份的随机代号，不公开原始日志。

启动参数和环境量混用、重复、不成对或混入实验室标识都会拒绝。两个代号只能匹配会话，不能证明游戏已隔离。

下文的 `$ids` 指本次实际交给普通桥的那一对代号。等游戏完成加载，关掉开局弹窗，确认当前没有玩家暂停。用 `status` 确认 `ready=true`，再启动经营。首次握手前已经解除的暂停不影响控制，当前仍暂停时拒绝申请。握手后出现外部暂停变化将永久交还控制。

```powershell
python -B -X utf8 -m oni_ai.player status --session $ids.session
$endpoint = @('--session', $ids.session, '--lineage', $ids.lineage, '--source', 'game')
python -B -X utf8 -m oni_ai.player run @endpoint --map --actions 1 --seconds 180 --steps 200 --interval 0.5
```

- `--map` 先逐页核对已加载地图，含迷雾。摘要给出扫描起止时刻、格子数、迷雾样例和逐页格子内容摘要。多页不是同一时刻的快照。扫描后重新观察并规划。已有在途施工或紧急情况时优先处理现场。单独的 `map @endpoint` 只读地图。
- [规划器](planning.md)从最新普通候选中选择目标。控制器只允许一个在途任务，再查目标格，核对世界、可见度、可达性、库存和候选。游戏端下单时还要检查位置、材料和科技。默认不自行拆挖地形。可重复传入 `--dig-target 12` 等明确允许的目标，仍须出现在游戏给出的可挖候选中。可选 `--database` 只读现有经验库。此入口不运行实验。
- 每步输出一行 UTF-8 JSON。先看 `source`、`world_id`、`version`、`tick` 和预算，再看观测指标、`decision` 中的预期与依据、任务编号和 `event`。保存本地复盘时可用 PowerShell 的 `Tee-Object` 将输出另存到新的私有文件。来源 `game` 还需独立核实进程与运行条件。
- `--steps` 默认 1，仅限制本次调用的观测轮数。每轮间隔默认 0.5 秒。游戏桥在首个握手后连续 10 秒收不到新观测或地图请求会停手。连续运行优先用同一条 `run` 命令，重启控制器时须在心跳失效前重新观测。

### 随时接管

在另一终端使用相同会话号。即使控制器还在等待回执，也能写入接管标记。

```powershell
python -B -X utf8 -m oni_ai.player takeover --session $ids.session
python -B -X utf8 -m oni_ai.player status --session $ids.session
```

`takeover_requested` 表示已放置标记。游戏桥在主线程下一帧处理，已受理的蓝图仍在。也可以由玩家在游戏中改变暂停状态。接管后不会自动恢复、撤销蓝图或重新授权。

`pause @endpoint` 和 `resume @endpoint` 是控制器空闲时显式发出的命令。仅在已核对自己持有暂停且危急状态解除时允许恢复，恢复后再次读取暂停状态。紧急缺氧或失能请求暂停，暂停、失联或接管后保留现场给玩家。

### 施工反馈与恢复

| 事件 | 下一步 |
| --- | --- |
| `accepted`、`working` | 蓝图或标记已受理。继续回读同一编号，不重复发令。 |
| `completed` | 已见成品或清空的格子。下一轮按最新局势重新规划。 |
| `await_material` | 保留原蓝图，等待库存和送达量恢复。 |
| `check_route` | 暂停新单，检查工位通路，等待可达。 |
| `stalled` | 结束本轮，检查工人和优先级。进度、送达量或施工状态变化后可继续核实。 |
| `budget_exhausted` | 不再派发任务。已受理任务仍可回读。 |
| `stop` | 命令以非零状态退出。核查失败原因，禁止根据超时或未见回执重新提交。 |

AI 根据用户预先授权作出的决定。首次 `run` 默认最多投递一次施工，经营预算 120 秒。模拟时间按 5 tick/秒折算，和本机单调时钟取经过时间较长者。重启不能增加原预算，后续可收紧。投递前扣减次数，结果未知也不退回。停滞阈值默认 300 模拟 tick，首次运行可传 `--stall-ticks`。暂停不增长模拟时刻。单包等待 `--timeout` 默认 2 秒。

控制器在通道内独占写入，提交前原子保存 `player.json`，收到回执后先保存结果再取走回执。重启同一条命令时，先查上次未决回执，再从新观测核实任务。等待中断、回执不符或未知结果会保留现场并交还控制。`status` 只读本地记录，`ready` 文件本身不证明游戏仍在线。不要删标记、改检查点或拿另一会话重投未知任务。失效后先由玩家核实施工现场。

## 验收范围

本票验证编译、受控协议和本机多进程交接。游戏弹窗是否触发补丁、地图实际覆盖、材料统计、复制人施工与现场接管均须另行进行[原生验收](https://github.com/wozhendeshifwa/ai_queyang/issues/13)。
