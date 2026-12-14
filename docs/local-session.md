# 本机一次性测试会话

[第 15 票](https://github.com/wozhendeshifwa/ai_queyang/issues/15) 的命令只准备文件、核对进程并还原配置。使用 Windows、PowerShell 7.2+ 和 Python 3.12，在仓库根目录运行。限 [ADR 0001](adr/0001-isolate-game-experiments.md) 允许的本机可丢弃存档，其他环境沿用[独立实验区](isolation.md)要求。

## 准备

先退出游戏和重启器。确认文档目录只在本机，现有配置可读，测试期间无人改配置或另开游戏。若使用了自定义同步、云映射或有待处理的平台冲突，停止。工具不会修改 Steam、关闭账户同步、复制云档或启动游戏。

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
| 普通新档 | 如上准备。按[普通桥协议](game-bridge.md)仅给专用游戏子进程传 `ONI_AI_SESSION=$s.session` 与 `ONI_AI_LINEAGE=$s.lineage`。普通通道目录已创建。选全新本地殖民地，关闭沙盒、即时施工和快速施工。 |
| 独立沙盒 | 构建脚本改为 `./mod/lab/build.ps1`，传 `--mode lab --new`。游戏进程由实验执行器接管，仅传它给出的实验环境变量。核对新建沙盒、实验身份与条件。 |
| 同源分支 | 将 `--new` 换成 `--copy $snapshot --lineage $lineage`。只认[独立实验区](isolation.md)的 `control/snapshot.sav` 或 `variant/snapshot.sav`，两份起点须仍完整，沿用来源的 32 位小写十六进制代号。显式加载该副本，拒绝自动续档。分支走普通玩法，实验执行器负责匹配 `ONI_LAB_COPY`、会话与世界。 |

## 运行时核查

生成前在目的地界面确认本地保存、云保存关闭。进入世界后另行回读 `SaveToCloud=Disabled` 和活动保存路径，拒绝云路径及错误世界。不可用配置备份、命令成功或入口标志替代这些观测。留存游戏进程对象 `$p`，把核实完成的本地档绝对路径赋给 `$saveFile`。在游戏运行期间执行

```powershell
python -B -X utf8 -m oni_ai.local_session check --profile $profileDir --session $s.session --game $installation --pid $p.Id --save $saveFile
```

此命令核对单个进程的路径、PID 和启动时间、构建和模组。新档须位于 `save_files`，写入时间不得早于进程启动。指定副本须仍匹配原起点。成功只记录本机文件摘要，`guest_verified=false` 和 `cloud_verified=false` 保留。工具不证明桥已加载、自动保存轮换、Steam 同步状态或独立来宾隔离。不可把这些文件当作实验放行依据。

## 退出与恢复

正常退出并等待进程结束。执行

```powershell
python -B -X utf8 -m oni_ai.local_session restore --profile $profileDir --session $s.session
if ($LASTEXITCODE) { throw '保留现场，检查恢复失败原因' }
```

已有会话时不要重复准备。丢失终端可从 `$profileDir/.oni-ai-session/prepared.json` 读取 `session`。恢复会核对备份、桥目录与包内文件，保存退出时的两份配置，移走本次安装并恢复原始配置。中途退出后先核实进程和文件，再用同一会话恢复。发现陌生文件、备份损坏、目录或 DLL 被替换时保留现场，勿强删、覆盖或自动重试。仅有 `.oni-ai-pending-*` 时尚未启用模组。

恢复证据与私有备份留在 `$profileDir/.oni-ai-restored-<session>`。测试存档、IPC 和运行日志独立保留，均不得上传。还原范围限上述配置与桥，不撤销可丢弃本地存档的自然变化。工具假定受信任的本地操作者，进程检查是时间点采样，无法防御并发篡改。

## 临时样本复验

```powershell
python -B -X utf8 -m unittest discover -s tests -p test_local_session.py -v
```

测试只用临时配置和替代进程探测。真实启动、保存、云开关和游戏表现由[第 13 票](https://github.com/wozhendeshifwa/ai_queyang/issues/13)独立取证。
