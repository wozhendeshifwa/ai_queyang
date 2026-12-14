# 观察一次性本地新档的自然轮换

[第 16 票](https://github.com/wozhendeshifwa/ai_queyang/issues/16) 仅采集文件证据。AI 根据用户预先授权作出的决定。采用两次只读扫描，每轮间隔至少 200 毫秒核对文件列表、身份、长度、修改时间与 SHA-256。只给相邻的稳定样本计算变化。Windows 读取时允许游戏继续写入和删除。

## 运行

先按[本机测试会话](local-session.md)核实新档、本地保存、活动世界及测试范围。仅观察本机已核对的 `$saveFile`，路径须为 `…/Klei/OxygenNotIncluded/save_files/<测试殖民地>/<主档>.sav`。只额外读取该殖民地 `auto_save` 目录直接包含的 `.sav`。不要使用同步、映射或多人修改的目录。记录写入另一个本机私有目录。以下在仓库根目录用 PowerShell 和 Python 3.12 运行。

```powershell
$log = Join-Path $env:TEMP ("oni-files-" + [guid]::NewGuid().ToString("N") + ".jsonl")
python -B -X utf8 -m oni_ai.rotation --save $saveFile --log $log --interval 5 --samples 600
```

每轮落盘后等 5 秒，600 轮后自行结束，默认只采一次。可以让采集器跨游戏进程持续运行。重启采集器时复用原日志和主档的完整路径，只重跑第二行。拒绝错误目标、已替换的殖民地目录、并发采集器、链接、已知同步目录及不完整的历史行，返回码 2。发生拒绝时保留原件，核实原因后按需另起新日志。不得把断掉的两段拼成完整观察。日志含相对文件名及摘要，留在本机。

## 判读

```powershell
Get-Content -LiteralPath $log | ForEach-Object { $_ | ConvertFrom-Json } |
    Where-Object { $_.status -ne 'unchanged' } |
    Select-Object seq, time_ns, status, gap, added, removed, rewritten, turnover
```

- 每行有序号、采集器运行标识和 Unix 纳秒时间。稳定行的 `files` 保留主档和所有观察到的自动档摘要。初见的文件只进基线。相邻样本按相对名比较新增、消失和同名内容改写。单纯时间变化不算新保存。
- `turnover=true` 仅表示两次可比较的扫描之间恰好新增和消失各一个自动档，且两者的内容摘要不同。同内容改名只记录文件名变化。无法知道中间的次序、操作原因或更短暂的变化。分两轮观察到新增与消失时各自留痕，不自动配对。
- 读取失败、空文件或两次扫描不一致会记一行 `status=gap`。下个稳定样本重建基线。重启、自动档目录消失或更换、时钟倒退或间隔超过设定值加 1 秒时也标记 `gap`，不跨缺口计算轮换。退出码 0 只代表采集流程已结束。
- 时间线不能证明存档可读、游戏恢复、云端隔离、施工或进程退出方式。实测须另记游戏进程和界面，在正常退出及中断重开后分别核对活动世界与进度，交由[第 13 票](https://github.com/wozhendeshifwa/ai_queyang/issues/13)汇总。

临时样本复验用 `python -B -X utf8 -m unittest discover -s tests -p test_rotation.py -v`，不访问玩家资料。
