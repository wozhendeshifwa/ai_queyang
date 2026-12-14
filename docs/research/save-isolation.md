# 《缺氧》离线实验怎样保护正式进度

[调研票 #4](https://github.com/wozhendeshifwa/ai_queyang/issues/4) · 2026-12-14 · Windows Steam 版 457140 · Build 27244950

**当前机器拒绝启动实验。** 可以继续准备离线样本和验收流程。只有先证明游戏进程、玩家资料和云同步三者都隔离，才能在独立系统中启动。AI 可自主选择实验、查看全图，但不得在正式游戏进程里试错再回档。游戏内的沙盒玩法也不提供文件或账户隔离。

这是 AI 根据用户预先授权作出的方案选择。以下是只读调查和待执行的验收方案。本次没有启动游戏、调用读写档接口、读取玩家存档或改动任何设置。

## 本机能确认什么

- **版本。** 本地 Steam 的 `steamapps/appmanifest_457140.acf` 中 `buildid` 和 `TargetBuildID` 均为 `27244950`。游戏可执行文件的产品版本为 Unity `6000.3.17f1`。下文的“程序集”指从安装包静态读取的公开成员、常量与字符串元数据，“文案”指同版本的英文资源。两者都不能证明具体写入顺序。
- **系统。** 本机 `Win32_OperatingSystem` 返回 Windows 11 家庭中文版、SKU 99、10.0.26300。只读检查时有 `vmcompute` 服务，未找到 `WindowsSandbox.exe`、WindowsSandbox 应用包、`vmms` 或 `vmconnect.exe`。常见程序目录、卸载项和命令路径未见 VMware Workstation、VirtualBox 或 QEMU，无法据此排除自定义安装。微软明确说明家庭版不支持 [Windows Sandbox](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/) 和 [Hyper-V 角色](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/get-started/install-hyper-v)。未验证其他可用来宾、授权、图形能力或离线启动。
- **可选路径。** 程序集有 `Util.GetKleiRootPath()`、`SaveLoader.GetSavePrefix()`、`GetCloudSavePrefix()` 及 `SetActiveSaveFilePath(path)`。在所查公开成员、选项字符串和 [Unity 6000.3 启动参数](https://docs.unity3d.com/6000.3/Documentation/Manual/PlayerCommandLineArguments.html) 中，未找到能同时重定向所有存档、偏好和云端身份的受支持参数。`-logFile` 仅指定日志位置。切换工作目录、复制游戏目录、改文件名、同一用户再开一个进程或只改活动档路径均不满足隔离条件。

## 哪些操作会碰到正式状态

| 操作 | 第一手证据与风险 |
| --- | --- |
| 启动、新建、加载副本 | [Klei Windows 指南](https://support.klei.com/hc/en-us/articles/360029555392-Logs-and-Useful-Information-for-Bug-Reports) 和 [DLC 指南](https://support.klei.com/hc/en-us/articles/360052993772-Oxygen-Not-Included-DLCs-Logs-and-Useful-Information-for-Bug-Reports) 把本地档、云档分别放在文档已知文件夹下的 `Klei\OxygenNotIncluded\save_files`、`cloud_save_files`，最新档可能在 `auto_save`。程序集有 `GetSavePrefixAndCreateFolder`、`InitialSave`、`StartDelayedInitialSave`。从启动前就需隔离，不能等第一次手动保存。 |
| 自动保存、轮换 | [Klei 更新 442154，Steam 官方公告 API](https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/?appid=457140&count=1&enddate=1606348800&feeds=steam_community_announcements) 说明一殖民地一目录，每个殖民地最多保留 10 个自动档。现版 `SaveLoader.MAX_AUTOSAVE_FILES=10`，`AUTOSAVE_FOLDER=auto_save`。文案 86563–86579、88159 说明频率按档设置、可设为从不、旧自动档会被删除。同一目录内另存可能挤掉旧档。实际频率、删除时机和例外须复测。 |
| 另存、保存退出、继续游戏 | `SaveLoader.Save` 与 `Game.StartDelayedSave` 均有 `filename, isAutoSave, updateSavePointer` 参数，另有 `SaveAndQuitRoutine`、`GetLatestSaveForCurrentDLC`、`MainMenu.AutoResumeSaveFileKey` 和 `RefreshResumeButton`。文案 88663–88689、89673 涉及周期、继续、保存退出与覆盖。仅保护原文件仍可能改变继续目标。尚未确认选择算法、持久化位置或先后顺序。 |
| 改默认值、转换或迁移 | 文案 87549–87579、87963–87969、88224–88289、88334–88364 区分新档默认值和单殖民地云选项，转换会移动该殖民地全部存档，迁移也可能移动自动档或部分失败。上述 442154 公告还说明批量转换会改变默认值。拒绝在正式环境转换、迁移或接受冲突覆盖。 |
| 离线后再联网 | [Steam Cloud 文档](https://partner.steamgames.com/doc/features/cloud?l=english) 说明已纳入同步的文件可能在启动前下载、退出后上传，另有[账户与应用两级开关](https://partner.steamgames.com/doc/api/ISteamRemoteStorage#IsCloudEnabledForAccount)。[Klei 故障指南](https://support.klei.com/hc/en-us/articles/360029880551-Oxygen-Not-Included-Troubleshooting-Guide) 还举例说明文档目录可位于 OneDrive。游戏内选择本地、Steam 离线或临时断网，单独使用均无法排除其他同步渠道或日后回传。未核实玩家开关及当前 Steam 匹配规则。 |
| 设置、日志和崩溃重启 | 程序集有 `KPlayerPrefs.Save`、`KPrivacyPrefs.Save`、`KMod.Manager.GetDirectory` 及 `kplayerprefs.yaml`、`kprivacyprefs.yaml` 字符串。[Unity 偏好文档](https://docs.unity3d.com/6000.3/Documentation/ScriptReference/PlayerPrefs.html) 还列出 Windows 的 HKCU 注册表。[Klei Windows 指南](https://support.klei.com/hc/en-us/articles/360029555392-Logs-and-Useful-Information-for-Bug-Reports) 列出 LocalLow 下的 `Player.log` 和本地临时目录下的崩溃文件，建议重启前保留日志。整个用户配置及平台数据都要隔离，具体写点待追踪。 |

## 可执行路线

1. **先备好独立系统。** 优先用已获许可、可还原的独立 Windows 来宾，或没有正式资料的专用离线设备。使用独立本地用户、独立游戏安装、独立 Steam 客户端数据和有合法许可的非玩家平台身份。不得拷贝玩家 Steam 配置、凭据、缓存或整个用户目录。[Steam 离线模式](https://help.steampowered.com/en/faqs/view/0E18-319B-E34B-B2C8) 可能要求先联网完成安装和首次启动，必要准备只能在无正式资料、无实验样本的独立环境完成。缺少授权或依赖在线登录时停止。
2. **切断回传路径。** 冷关机后建立干净基线，每次实验从基线生成独占可写磁盘和独立游戏进程。移除来宾网络、共享盘、目录映射、剪贴板、设备重定向和同步客户端，不挂宿主用户盘或正式 Steam 库。只用来宾内控制器。用宿主配置和来宾观测交叉证明无外发路径，覆盖游戏、Steam、重启器、崩溃处理及其子进程。实验盘永不重联网。若另有支持 [Windows Sandbox 的系统](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-configure-using-wsb-file)，注意其默认联网且共享剪贴板，关闭即丢弃内容，不能据此证明跨会话恢复。
3. **先用合成样本。** 首轮只在来宾中新建本地殖民地。后续仅接收经授权、已停写且确认完整的离线导出副本，由只读介质导入到来宾本地新文件后卸载介质。不得让实验程序自行读取正式档。保留只读母本，每个实验从母本独立复制，禁止硬链接、重解析点、网络路径和跨轮共用可写目录。按实际运行身份解析[文档目录](https://learn.microsoft.com/en-us/windows/win32/api/shlobj_core/nf-shlobj_core-shgetknownfolderpath)，核对[句柄最终路径](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-getfinalpathnamebyhandlew)、[链接数](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/ns-fileapi-by_handle_file_information)和[卷号及文件 ID](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_id_info)。文件 ID 仅在同一系统内比较，跨系统以独立磁盘和无映射为准。
4. **先证明隔离再执行。** 启动前就记录宿主和来宾的挂载、网络及进程边界。来宾用 [Process Monitor](https://learn.microsoft.com/en-us/sysinternals/downloads/procmon) 或等效工具覆盖文件、注册表、进程事件，另行核对网络、Steam 云日志及同步队列。宿主只查隔离配置和越界事件，不读正式档或为验证而启动正式游戏。运行前后比对来宾样本清单、散列、设置与继续目标。仅保留脱敏结论和样本标识，原始轨迹留在隔离区。

## 最小验收矩阵

以下全部待测。以 A、B 表示从同一合成母本生成的两套独立环境，另备一个同名、不同周期的对照殖民地。先证明没有宿主映射，再允许测试保存。

| 样本 | 操作与通过条件 |
| --- | --- |
| 两进程独立 | A、B 各用新进程，记录构建、DLC、模组、实验号、卷和进程身份。在 A 新建、另存、保存退出，记录首次写入、临时文件、替换及删除。B 停机期间其磁盘与母本不变。B 启动后只能看到自己的对照档，设置与继续目标符合预记录。 |
| 真实轮换 | 在 A 检查本地档和实际自动保存间隔，经过至少 11 次**成功的自然自动保存**，逐次记录周期、最终文件和淘汰对象，验证同殖民地轮删、手动档及对照档未被误删。用新进程显式加载最新与最早保留的自动档，核对殖民地和周期。仅经过 11 周期、模拟回调或手动另存不能代替。 |
| 崩溃和重开 | 分别从干净副本测试正常退出、完成一次自动保存后异常终止，以及写入或替换期间中断。中断只限一次性来宾。重启前封存来宾日志和文件清单，先核对“继续游戏”的名称和周期，再在可丢弃分支验证实际加载目标。损坏、半写、意外自动继续或目标不明时停止，只允许在新的隔离副本显式恢复最后已验证的完整档。未捕获写入窗口就记为未覆盖。 |
| 失败和清场 | 用合成样本验证目录只读、空间不足、重解析路径、云目录、意外共享或网络配置会触发拒绝。危险配置只测启动前检查，不带样本联网。退出后再次确认无宿主写入、无上传及待同步实验文件、无残留进程。保留脱敏审计摘要后废弃实验盘，下一轮从干净基线开始。 |

**拒绝策略。** 路径、目标、授权、版本、网络、隔离设施或证据覆盖任一不明，拒绝启动或立即停止发指令，保持离线并隔离现场，禁止自动重试、恢复联网、写回正式目录或处理玩家云冲突。不以改权限、关闭玩家云同步或“出问题再还原”作为补救。当前下一步是取得合规独立环境并跑合成样本，未通过前不接收玩家档。

## 本地证据复核

相对游戏安装目录 `OxygenNotIncluded_Data`，以下 SHA-256 只针对程序与公开资源。更换构建后须重新核对。

| 文件 | SHA-256 |
| --- | --- |
| `Managed/Assembly-CSharp.dll` | `CBA727D58FBF6DEB267BAE45FA79F00F1138C24B594902308DA1EE90794EF9E5` |
| `Managed/Assembly-CSharp-firstpass.dll` | `1D90137AFE1B61BA2C195FF53B0FB622AD6DBBF5615D24BCC775A3D2A7772154` |
| `StreamingAssets/strings/strings_template.pot` | `5C024E10265AB19BEE362464969872755763F44163C0051E86FFDADF23CA125A` |
