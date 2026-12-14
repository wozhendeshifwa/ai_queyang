# 本机一次性测试会话

[第 15 票](https://github.com/wozhendeshifwa/ai_queyang/issues/15) 的命令只准备文件、核对进程并还原配置。使用 Windows、PowerShell 7.2+ 和 Python 3.12，在仓库根目录运行。限 [ADR 0001](adr/0001-isolate-game-experiments.md) 允许的本机可丢弃存档，其他环境沿用[独立实验区](isolation.md)要求。

## 准备

以下示例准备普通桥。运行实验桥请直接看下方“本机 Steam 启动”，实验执行器会自动准备和恢复，勿提前安装。先退出游戏和重启器。确认文档目录只在本机，现有配置可读，测试期间无人改配置或另开游戏。若使用了自定义同步、云映射或有待处理的平台冲突，停止。工具不会修改 Steam、关闭账户同步、复制云档或启动游戏。

```powershell
$installation = Read-Host '本机 OxygenNotIncluded 安装目录'
$profileDir = Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'Klei/OxygenNotIncluded'
$artifact = (./mod/build.ps1 -GameDir $installation -Test | ConvertFrom-Json).artifact
$s = python -B -X utf8 -m oni_ai.local_session prepare --game $installation --profile $profileDir --build $artifact --mode ordinary --new --disposable | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $s.ok) { throw "准备失败 $($s.reason)" }
```

仅使用当前仓库刚编译的可信产物。工具检查 766861 版可执行文件和游戏程序集的 SHA-256、DLL 名称和模组入口、两份清单及模组配置。静态检查无法鉴定来源。备份 `mods/mods.json` 和 `kplayerprefs.yaml`，临时清空其他模组的启用项，在 `mods/Local` 只添加所选桥。原版和《眼冒金星！》分别用空字符串及 `EXPANSION1_ID`。已有任一桥、会话未恢复、同名游戏或重启器运行时停止。

| 场景 | 选择和启动前核对 |
| --- | --- |
| 普通新档 | 如上准备。普通通道目录已创建。选全新本地殖民地，关闭沙盒、即时施工和快速施工。 |
| 独立沙盒 | 构建脚本改为 `./mod/lab/build.ps1`，传 `--mode lab --new`。由实验执行器创建通道并启动专用进程。核对新建沙盒、实验身份与条件。 |
| 同源分支 | 将 `--new` 换成 `--copy $snapshot --lineage $lineage`。只认[独立实验区](isolation.md)的 `control/snapshot.sav` 或 `variant/snapshot.sav`，两份起点须仍完整，沿用来源的 32 位小写十六进制代号。显式加载该副本，拒绝自动续档。分支走普通玩法，实验执行器负责匹配副本位置、进程、会话与世界。 |

## 本机 Steam 启动

普通桥推荐通过 Steam 传参。首次启动若由 Steam 另起进程，父进程的环境变量可能丢失。只在已合入支持下列参数的普通桥上使用。先确认 `$s.ok` 且 `$s.mode` 为 `ordinary`。不要同时设置会话环境变量、重复传参或混入实验参数。

```powershell
$steam = Read-Host '本机 steam.exe 完整路径'
if (-not $s.ok -or $s.mode -ne 'ordinary') { throw '普通会话未就绪' }
& $steam -applaunch 457140 -oniAiSession $s.session -oniAiLineage $s.lineage
```

等游戏启动稳定后核对实际游戏进程。不要把启动器的 PID 用作游戏 PID。

```powershell
$games = @(Get-Process -Name OxygenNotIncluded -ErrorAction Stop)
if ($games.Count -ne 1 -or $games[0].Path -ne (Join-Path $installation 'OxygenNotIncluded.exe')) { throw '游戏进程不明' }
$p = $games[0]
```

进入专用世界后，按[普通桥协议](game-bridge.md)核对本次通道的 `ready` 和 `hello` 回执。若用明确继承环境的专用子进程，可改用 `ONI_AI_SESSION` 和 `ONI_AI_LINEAGE` 两个子进程变量。启动后未能确认本次通道、出现冲突提示或意外续档时停手，不重复启动。

实验桥使用 `./mod/lab/build.ps1 -GameDir $installation -Test` 的产物，先按[独立实验区](isolation.md)准备工作区，再在合入[实验执行器](https://github.com/wozhendeshifwa/ai_queyang/issues/11)的版本使用 `oni_ai.lab.disposable_host(workspace=..., game_dir=..., build=..., profile=..., lineage=...)`。每组自动准备和恢复，勿额外执行上面的 `prepare`。用 `probe(host, mode="sandbox")` 或 `probe(host, mode="branch", fresh=False)` 核对站位和条件，按已冻结的预测调用 `run_pair`。

执行器为每组另分配一次性标识，通过 `-applaunch 457140 -oniLabSession <实验标识>` 启动，核对实际游戏 PID，通过该会话的本地通道绑定副本路径。勿混用普通参数或把配置恢复用的 `$s.session` 当成实验标识。

## 运行时核查

生成前在目的地界面确认本地保存、云保存关闭。进入世界后另行回读 `SaveToCloud=Disabled` 和活动保存路径，拒绝云路径及错误世界。不可用配置备份、命令成功或入口标志替代这些观测。留存游戏进程对象 `$p`，把核实完成的本地档绝对路径赋给 `$saveFile`。在游戏运行期间执行

```powershell
python -B -X utf8 -m oni_ai.local_session check --profile $profileDir --session $s.session --game $installation --pid $p.Id --save $saveFile
```

此命令核对单个进程的路径、PID 和启动时间、构建和模组。新档须位于 `save_files`，写入时间不得早于进程启动。指定副本须仍匹配原起点。成功只记录本机文件摘要，`guest_verified=false` 和 `cloud_verified=false` 保留。工具不证明桥已加载、自动保存轮换、Steam 同步状态或独立来宾隔离。不可把这些文件当作实验放行依据。

### 为什么本地模组会要求重启

本机构建 766861 的 `KMod.Local.Subscribe`（`060087D5+002D`）把模组目录名的 Mono 字符串哈希写入 `label.version`。程序集 `mscorlib` 的 `String.GetLegacyNonRandomizedHashCode`（`06000500`）给出的普通桥值是 `1448576279`，实验桥值是 `316492735`。普通桥值也和游戏实际回写一致。清单里的语义版本另有用途。

预填零值会触发 `KMod.Manager.Subscribe`（`06008851+00F9`）的版本变化判断。启用中的桥可能被标为待重装（`status=3`），需要重启。工具按当前目录名计算版本，运行核查要求 `status=1` 且无待重装路径。若仍弹出更新提示，先停手，恢复后核查内容变化、版本和模组冲突，不沿用旧 PID。

## 退出与恢复

正常退出并等待进程结束。执行

```powershell
python -B -X utf8 -m oni_ai.local_session restore --profile $profileDir --session $s.session
if ($LASTEXITCODE) { throw '保留现场，检查恢复失败原因' }
```

已有会话时不要重复准备。丢失终端可从 `$profileDir/.oni-ai-session/prepared.json` 读取 `session`。恢复会核对备份、桥目录与包内文件，保存退出时的两份配置，移走本次安装并恢复原始配置。返回的 `after` 保留游戏退出时的摘要，`restored` 是恢复后重新读取的摘要，须与准备时的 `before` 一致。中途退出后先核实进程和文件，再用同一会话恢复。发现陌生文件、备份损坏、目录或 DLL 被替换时保留现场，勿强删、覆盖或自动重试。仅有 `.oni-ai-pending-*` 时尚未启用模组。

恢复证据与私有备份留在 `$profileDir/.oni-ai-restored-<session>`。测试存档、IPC 和运行日志独立保留，均不得上传。还原范围限上述配置与桥，不撤销可丢弃本地存档的自然变化。工具假定受信任的本地操作者，进程检查是时间点采样，无法防御并发篡改。

## 临时样本复验

```powershell
python -B -X utf8 -m unittest discover -s tests -p test_local_session.py -v
```

测试只用临时配置和替代进程探测。中断测试在还原第一份配置后终止临时子进程，确认下一次恢复能还原第二份配置，并保留退出时的原始摘要。真实启动、保存、云开关和游戏表现由[第 13 票](https://github.com/wozhendeshifwa/ai_queyang/issues/13)独立取证。
