# Windows Steam 版游戏接入调研

[子票 #3](https://github.com/wozhendeshifwa/ai_queyang/issues/3) · 2026-12-14

本机可编译 KMod。普通挖掘、施工蓝图、全图观测和沙盒改写各有可调用入口。**尚未验证运行时行为**。仅检查安装文件、程序集元数据和方法 IL，临时编译自写类库。未启动游戏、加载 Mod、访问玩家存档、修改设置或执行任何保存。下一步先证明实验进程的文件、偏好和云端隔离，再进入新档流程。

## 证据和复核方法

下文括号内的十六进制数是该构建的 .NET 元数据令牌，`+` 后是方法内 IL 偏移。默认来源为游戏安装目录 `OxygenNotIncluded_Data\Managed\Assembly-CSharp.dll`，`F` 表示同目录 `Assembly-CSharp-firstpass.dll`。可用 `System.Reflection.PortableExecutable.PEReader` 与 `System.Reflection.Metadata.PEReaderExtensions.GetMetadataReader / GetMethodBody` 按类型名、方法名和令牌复核。令牌只用于定位证据，升级后须重新检查。

| 第一手材料 | 本机结果 |
| --- | --- |
| Steam `steamapps\appmanifest_457140.acf` 的 `buildid`，`KleiVersion.ChangeList` 与 `KMod.Mod.GetMostSuitableArchive` 的筛选函数（`0600CD45`） | Steam Build `27244950`，游戏变更号 `766861`。Mod 的 `minimumSupportedBuild` 比较后者。 |
| `Get-FileHash -Algorithm SHA256` | `Assembly-CSharp.dll` 为 `CBA727D58FBF6DEB267BAE45FA79F00F1138C24B594902308DA1EE90794EF9E5`，`Assembly-CSharp-firstpass.dll` 为 `1D90137AFE1B61BA2C195FF53B0FB622AD6DBBF5615D24BCC775A3D2A7772154`。 |
| `0Harmony.dll` 文件版本、Framework64 `csc.exe /help`、本地编译 | Harmony `2.4.2.0`，编译器 `14.8.10001.0` 支持 C# 5。临时 `Check.cs` 使用下列加载、读取、命令、前端及沙盒接口，严格编译通过，产物 18,432 字节。没有运行该类库。 |

编译时令 `$managed` 指向上面的 Managed 目录，`$scratch` 指向仅含自写探针源码的临时目录。以下是本次编译参数，源码与产物均未纳入仓库。分发时只交付自写代码，游戏程序集只作本机引用。

```powershell
$refs = 'Assembly-CSharp','Assembly-CSharp-firstpass','0Harmony','UnityEngine',
  'UnityEngine.CoreModule','UnityEngine.UI','UnityEngine.UIModule','netstandard',
  'mscorlib','System','System.Core' | ForEach-Object { "/reference:$managed\$_.dll" }
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:library /noconfig /nostdlib+ /warnaserror+ "/out:$scratch\Check.dll" $refs "$scratch\Check.cs"
```

`KMod.KModUtil.GetHeader`（`060087CE`）读 `mod.yaml` 的 `staticID/title/description`。`KMod.Mod.GetModInfoForFolder`（`0600881D`）、`ScanContent`（`0600881B+0256`）和 `PackagedModInfo` 表明 `mod_info.yaml` 的 DLL 需要 `APIVersion: 2`。本构建可用 `minimumSupportedBuild: 766861`，按兼容范围填写 `requiredDlcIds`、`forbiddenDlcIds` 和版本，`supportedContent` 已弃用。`DLLLoader.LoadDLLs`（`060087C5+023B`）调用 `KMod.UserMod2.OnLoad(HarmonyLib.Harmony)`，基类（`060087C0`）已执行 `PatchAll`，重写时调用一次 `base.OnLoad(h)` 即可。

## 新档与隔离

**不能直接在玩家环境测试。** `WorldGenScreen.OnSpawn`（`060081E2+0033–006E`）把活动路径设为 null，经 `SaveLoader.SetActiveSaveFilePath`（`06005A3F`）写入 `KPlayerPrefs`，并在旧 `WORLDGEN_SAVE_FILENAME` 存在时尝试删除它，再调用 `OfflineWorldGen.Generate`。后者会检查能否加载现有文件（`06008203–04`）。`WattsonMessage.StartInitialSave`（`0600694F`）→ `Game.StartDelayedInitialSave`（`060048CA`）→ 协程（`0600AF63+00FF`）→ `SaveLoader.InitialSave`（`06005A4E`）→ `Save`。`GameClock.AddTime / DoAutoSave`（`060048EB/060048F8`）另有自动保存路径。只更换殖民地名称或关闭周期自动保存仍会留下写入风险。

建议仅在独立、可丢弃且已验证的测试环境中启动。玩家资料、偏好、Mod 目录、世界生成临时文件、本地与云存档都要隔离，确认无云同步、无自动续档，记录写入范围。任何路径或进程身份无法确认时停止。`MainMenu.OnSpawn`（`0600723E`）存在自动续档分支，`ColonyDestinationSelectScreen.RefreshCloudSavePref`（`06006D66`）会按偏好重设云选项，进主菜单后再补隔离已经太晚。

1. **入口**。主菜单的 `NewGame` 是私有方法（`06007247`）。可编译的等价入口依次为 `ProcGenGame.WorldGen.WaitForPendingLoadSettings()`、`MainMenu.Instance.GetComponent<NewGameFlow>().BeginFlow()`。`BeginFlow/ActivateCurrentScreen`（`060075BF/060075C3`）按运行时屏幕列表前进。跟随当前激活界面，避免硬编码屏幕索引。
2. **选项**。`ModeSelectScreen.OnClickSurvival`、`ClusterCategorySelectionScreen.OnClickOption`、`ColonyDestinationSelectScreen.LaunchClicked`（`0600756D/06006B32/06006D6A`）为私有事件回调。优先触发真实可用控件，`KButton.isInteractable` 和 `SignalClick(KKeyCode.Mouse0)`（F `0600039D/060003A4`）仅适用于已定位的 KButton。模式选择有 MultiToggle，需按该实际控件操作。勿用私有回调跳过验证。
3. **固定场景**。目的地界面初始化、洗牌后，使用 `CustomGameSettings.Instance.SetQualitySetting(config, value)`。`Klei.CustomSettings.CustomGameSettingConfigs`（`0600891A`）包含 `ClusterLayout`、`WorldgenSeed`、`SandboxMode`、`FastWorkersMode`、`SaveToCloud`。读取实际可用布局，种子传十进制字符串，普通档后三项均选 `Disabled`，实验档仅沙盒选 `Enabled`。用 `GetCurrentWorldgenSeed()`、`GetCurrentQualitySettingLevelId(config)`、`GetSettingsCoordinate()` 回读，另记 DLC、故事、混合设置与初始复制人。设置坐标只编码部分条件（`0600434A–4E/0600436C/06004375`），相同种子不能证明全程相同。
4. **开局**。`OfflineWorldGen.DoWorldGenInitialize`（`0600820E`）消费种子与设置。等生成成功，在 `MinionSelectScreen` 确认三名复制人及可继续状态，经界面进入 `OnProceed`（`0600683B`）、`NewBaseScreen.SpawnMinions`（`0600685A`）。已加载旧档、意外弹窗、世界生成错误或超时均拒绝下令。所有界面步骤和首次保存时序待实测。

## 观测、暂停与恢复

建议在 `Game.Update` 的 Harmony 后置补丁中按帧处理有界请求，工作线程只处理复制出的值。用 `Game.Instance.GameStarted()`、`!Game.Instance.IsLoading()`、`Grid.IsInitialized()`、世界、时钟及界面实例做就绪检查，新档再核对 `!SaveLoader.Instance.loadedFromSave`。切换场景时清空队列和旧引用（`060048A1/060048A9/060048B4/060048B7/06004B0C/06005A1F`）。暂停时补丁能否持续收包需要实测。

| 目标 | 入口、约束和证据 |
| --- | --- |
| 全图 | 枚举 `0 <= c < Grid.CellCount`，先查 `Grid.IsWorldValidCell(c)`，排除世界号 255，按 `Grid.WorldIdx[c]` 和 `Grid.CellToXY(c)` 分组。`Grid.Element[c]` 取 `id/IsGas`，`Grid.Mass[c]`、`Grid.Temperature[c]` 记录 kg、K，另存 `Grid.Solid[c]`、`Foundation[c]`、`Visible[c]`。`Grid.IsVisible(c)` 受迷雾开关影响，保留原始值，不用可见性过滤全图。质量、温度索引器直接读指针，越界或卸载后不可读（`06004B26–28/06004B35/06004B56/0600B0AE/0600B0B0`，`GameUtil` 单位枚举 `040089D8/040089DA`）。未生成或未加载区域不能据此补全。 |
| 复制人 | `Components.LiveMinionIdentities.GetWorldItems(world.id,false)` → `Grid.PosToCell(m)`，读取 `m.GetComponent<KPrefabID>().InstanceID` 和可选的 `OxygenBreather.IsLowOxygen()`。作用域限本次运行，缺组件时保留未知（`04002860/0600AA97/06004B24/0600546E`，F `04000664`）。 |
| 研究、库存 | `Research.Instance.GetActiveResearch()/GetResearchQueue()`，`Db.Get().Techs.TryGetTechForTechItem(id)` → `GetTechInstance(tech.Id)` → `IsComplete()/GetTotalPercentageComplete()`。实例可能为空，进度为分项平均，非有限值记未知（`0600585C/06005861/06005870/0600589B/0600589E/06008651`）。`world.worldInventory.HasValidCount` 后再查 `GetAmount(tag,false)`，按本世界可达量扣需求并下限归零。`true` 走关联世界汇总，`def.MaterialsAvailable(tags,world)` 正用此口径，不能保证本地可送达（`0600650E/06006516/0600651A/06004438`）。 |
| 暂停与时间 | `SpeedControlScreen.Instance.Pause(false,false)` 增加计数，`Unpause(false)` 减一次，`IsPaused` 为计数大于零（`06007FEE/06007FF7/06007FF8`）。仅在未暂停时申请一次，记录归属，仅释放自己持有的一次。用户接管或所有权不明时停止自动恢复，禁止循环解暂停。`GameClock.Instance.GetTimeAsDouble()` 为原始周期 × 600 加周期内秒数，`GameUtil.GetCurrentCycle()` 为 `GetCycle()+1`（`060048F0/060048F3/060049C5`）。用连续帧的模拟时间验证停止和恢复，另设墙钟超时。 |

## 普通指令与施工证据

只接受当前活动世界的有效格。普通档拒绝 `SaveGame.Instance.sandboxEnabled`、`Game.Instance.SandboxModeActive`、`FastWorkersModeActive`、`DebugHandler.InstantBuildMode`。`PlanScreen.TechRequirementsMet` 在沙盒或调试即建时可直接通过（`06007775`）。实验写入从普通指令集合移除。

- **挖掘**。`DigTool.OnDragTool`（`06004D39`）分派 `InterfaceTool.ActiveConfig.DigAction`。只接受 `Klei.Input.MarkCellDigAction`（`06008B7E`），排除 `ImmediateDigAction` 和 `ClearCellDigAction`。先验 `Grid.Solid[c] && !Grid.Foundation[c]`、`Diggable.IsDiggable(c)`、`!Diggable.Undiggable(Grid.Element[c])`，确认 `DigTool.Instance.IsActiveLayer(ToolParameterMenu.FILTERLAYERS.TILES)` 且无已有标记。调用一次 `DigTool.PlaceDig(c,0)`，按需给返回对象的 `Prioritizable` 设置 `new PrioritySetting(PriorityScreen.PriorityClass.basic,5)`。现有标记可能被重设，过滤器、背墙和在建物会改变结果（`06004D3A/06004D80/060025B6–BA/060028C4`）。回读 `Diggable.GetDiggable(c)` 的 `WillDigTile()/Reachable/GetPercentComplete()`，标记消失后再比对原格元素与固体变化，区分完成、取消与塌方。
- **选材与解锁**。`Assets.GetBuildingDef(id)`。`BedConfig.ID` 为 `Bed`，2×2、地板支撑、200 kg 原矿物或木材。`GasPermeableMembraneConfig.ID` 为 `GasPermeableMembrane`，1×1、100 kg 金属类，`PressureManagement` 解锁。`MeshTile` 是另一种砖（`060000CD/06000D1C/0600112A/0600CD67/0600864A+04A9–04E1`）。使用实时定义。核对 `Game.IsCorrectDlcActiveForCurrentSave(def)`、`def.IsAvailable()`、`def.ShouldShowInBuildMenu()`、`PlanScreen.Instance.IsDefBuildable(def)` 与已知科技状态。`IsValidDLC()` 已触发 CS0612。`IsTechItemComplete(id)` 找不到条目时也返回真，不能单独作准入依据（`060048DF/06004401–02/0600773A/06007779/06008644`）。菜单未就绪或未注册时停止。单材料槽用 `MaterialSelector.GetValidMaterials(new Tag(def.MaterialCategory[0]),true)` 验证具体材料，再取 `def.DefaultElementsWithPrimary(material)` 并查库存（`060073DC/06004407/06004438`）。
- **蓝图**。对 `o=def.InitialOrientation` 检查 `def.IsValidPlaceLocation(null,c,o,false,out reason,true)` 和 `def.IsValidBuildLocation(null,c,o,false,out reason)`。后者是保守的即时施工检查，可能拒绝尚未清障或无支撑的可排队位置。通过后只调用一次 `def.TryPlace(null,Grid.CellToPosCBC(c,Grid.SceneLayer.Building),o,tags)`。普通工具使用预览对象，游戏内 `Scenario.Builder` 有传 null 的先例（`06004CDE+00E5/0600E69A+0027`），床和砖仍须实测。`TryPlace` 只检查放置条件并实例化 `BuildingUnderConstruction`，不负责科技与库存，失败不回退到直接 `Build` 或替换砖（`0600440A–0C/0600440F/0600441E/06004422`）。
- **回读**。按运行、世界、占格、定义、方向和请求号去重。查 `Grid.Objects[c,(int)def.ObjectLayer]`、`BuildingUnderConstruction` 和 `Constructable`，读取 `SelectedElementsTags/isDiggingRequired/GetWorker()/GetPercentComplete()`。`Workable.GetPercentComplete` 可返回 −1，表示不宜按百分比解释。结合 `Navigator.CanReach(c,work.GetOffsets(c))` 查施工站位。完工须在 `Components.BuildingCompletes.GetWorldItems(world.id,false)` 找到对应 `Def.PrefabID` 与 `PlacementCells`。床的使用另查 `Sleepable.GetWorker()` 与使用者，分开记录蓝图、完工、实际使用（`0600247F/06002801/06002C3B–3C/06002C60/06003039/0400286C/060000CF`）。

## 沙盒实验与验证路线

仅在独立实验构建、隔离进程、明确实验场景及允许的格子范围中启用。`Game.OnSpawn`（`060048A8+01FD–0246`）把新局沙盒选项写入 `SaveGame.sandboxEnabled`，`Game.SandboxModeActive`（`06004898–99`）是另一状态。两者同时核验，已开启权限不等于工具已激活。实验端可按原生沙盒刷子的调用方式请求 `SimMessages.ReplaceElement(c,SimHashes.Oxygen,CellEventLogger.Instance.SandBoxTool,1.5f,293.15f,255,0,-1)`。参数依次是格子、元素、事件、质量、温度、病菌索引、病菌量和回调索引。该调用会覆盖原格，未提供沙盒权限校验，且不返回完成凭证。仅变温时保留元素、质量与病菌数据（`SandboxBrushTool.OnPaintCell` `06004DFC+01F5`，`SandboxHeatTool.OnPaintCell` `06004E4C+0129`，`SimMessages.ReplaceElement` `060069A9`）。

建议依次验证，任一环节失败即保留证据并停止扩大操作范围。

1. 隔离环境先跑空载新局，验证初始保存、跨周期保存和退出都只写隔离区。核对启动时未续档、普通世界无沙盒或即建能力。
2. 只读观测已知格与迷雾格，对照界面、质量温度单位与库存。校验连续帧稳定性、暂停期间指令响应、玩家暂停和人工接管。
3. 单格挖掘、单床、三人三床逐步验收。覆盖重复请求、缺料、无支撑、不可达、取消、未解锁透气砖等负例。超时先重读，避免重复下单。
4. 在独立沙盒中固定环境与起始时间，只改变一个变量，对照组保持原值。每批写后等待模拟推进并回读，记录实际生效时间、质量和温度的空间变化。重复运行、比较偏差，复核普通档无法调用实验命令。动态结果与性能均待实测。
