# 本机游戏桥

[第 7 票](https://github.com/wozhendeshifwa/ai_queyang/issues/7) 交付 Windows Steam 版的普通游玩入口。模组默认停手。以下构建和测试都不启动游戏、不进入玩家目录、不安装模组。实际游戏内表现仍需在已验证隔离的一次性新档中核实。

## 一条命令复验

在仓库根目录用 Windows PowerShell 7.2 以上版本、.NET Framework 4.x 的 64 位 `csc.exe` 和 Python 3.12 运行。将 `$installation` 设为本地 `OxygenNotIncluded` 安装根目录。

```powershell
./mod/build.ps1 -GameDir $installation -Test
```

脚本直接引用 `OxygenNotIncluded_Data\Managed` 中的程序集，以 C# 5 严格编译。输出 JSON 的 `artifact` 是新建临时目录，只含自写 DLL 和两份模组清单。加 `-Test` 时，脚本只读 PE 元数据，比较实际 DLL 中的 Harmony 补丁与目标程序集的方法，检查名称和唯一性。再单独编译 `controlled_host` 并运行 [Python 协议测试](../mod/tests/test_bridge.py)。测试程序运行相同的 C# 文件交接、请求解析、会话和任务记录代码，仅读取本机 Newtonsoft.Json 作为 JSON 依赖，以可控数据代替 Unity。临时目录的寿命取决于宿主。

本机核对过的构建号为 766861，`Assembly-CSharp.dll` 的 SHA-256 为 `CBA727D58FBF6DEB267BAE45FA79F00F1138C24B594902308DA1EE90794EF9E5`。升级后重跑并复核接口含义。通过编译和方法检查无法证明补丁已在游戏内执行。

## 受控样例和接入

连接 Python 控制器、查看回读证据与跨进程恢复见[经营循环](player.md)。

[完整样例](../mod/tests/sample.json) 含 5 次真实受控交接。握手后申请控制、下床铺蓝图、回读完工，最后交还控制。测试逐包复放此样例。样例中的 `event` 是在该请求前注入测试宿主的外部事件，不属于请求。样例标识只用于示例。

下游可执行 `controlled_host`，唯一参数为本机 `Managed` 目录，按下述规则准备子进程环境。标准输出 `ready` 表示可投递。标准输入每行 `frame` 模拟一次主线程更新，输出 `done`。也可写入 `advance_one_tick`、`advance_far`、`co2`、`player_pause`、`player_resume`、`emergency`、`disconnect`、`reload`、`sandbox`、`locked`、`unreachable`、`lost_resources`、`uncertain`、`removed` 或 `completed` 来演练状态变化。输入 `bed_gap` 模拟可扩建床位，`liquid_above`、`support_above`、`missing_floor`、`wet_side` 或 `unknown` 模拟不能安全扩建。关闭标准输入退出。受控宿主使用手动时钟，所有回执标记 `source=controlled`，不能作为游戏证据。

1. 仅在受信任的本地进程之间使用。两端配置相同的本机私有临时目录，Windows 的 `TEMP`、`TMP` 和 Python 的 `tempfile.gettempdir()` 应一致。调用方用 `secrets.token_hex(16)` 生成一次性会话标识。子进程环境提供 `ONI_AI_SESSION` 与 `ONI_AI_LINEAGE`，均为 32 位小写十六进制。后者为调用方分配的无身份殖民地代号，同一来源的分支共用。不要设置为系统全局变量。若由 Steam 另起进程，可以只传 `-oniAiSession <session> -oniAiLineage <lineage>` 两个启动参数。环境量和参数不能混用，重复、缺失、混入实验室标识均拒绝。
2. 调用方独占新建 `%TEMP%\oni-ai-<session>` 空目录，并等待 `ready` 文件。路径须在本地固定盘，目录链不含重解析点。标记让同一目录无法直接重开。若环境标识缺失、目录被占用或普通游戏条件不满足，则没有可用通道。此协议依赖目录权限，不能防御能够同步篡改目录的同权限进程。会话号不证明隔离或身份。
3. 同一目录写好临时请求，关闭后用 `Path.rename` 移为 `request.json`，一次只投递一条。桥读取并消费该文件，先写 `writing` 再原子改名为 `reply.json`。调用方核对并取走回执后才能继续。必须设置等待期限。超时、I/O 异常或结果不明时停止，先核实现场，禁止盲重投。
4. 实际模组每次 `Game.Update` 后最多处理一条请求，只在主线程使用 Unity 对象。实际来源为 `game`，来源标识本身不能证明环境或为实验授权。

### 嵌入式 Mono 参数检查

`-Test` 另开本地 Python 子进程，只装入安装包的 Mono 运行时、标准库和自写受控宿主。直接调用其入口，模拟宿主没有为托管 `Main` 注册参数的情形。用真实 `Exchange.Open` 确认启动参数能在指定私有目录创建 `ready`，并拒绝重复与实验室混用。该检查不启动 Unity，也不读写游戏进程。

本机已在这种嵌入方式下复现命令行含两个标识、`Environment.GetCommandLineArgs()` 却返回空数组，导致 `session_invalid_or_missing`。同一宿主读到固定盘且临时目录一致。仅在 Windows 托管参数数组为空时，用 `GetCommandLineW` 和 `CommandLineToArgvW` 读取并解析本进程的参数。标识检查、普通与实验互斥、私有空目录要求保持不变。原生游戏中未生成 `ready` 的原因仍需用阶段码和实际握手复验。

### 通道未就绪时

先核对[本机一次性测试会话](local-session.md)的构建、实际 PID、保存和启用模组。只查看本地游戏日志中以 `[OniBridge]` 标识的固定阶段码。不要上传原始日志、命令行、路径或代号。

| 最后出现的阶段 | 现场检查 |
| --- | --- |
| `on_load`、`loaded` | 模组开始或完成装载。未出现 `first_frame` 时，确认已进入专用世界并检查补丁是否触发。 |
| `first_frame`、`wait_*` | 正等待加载、网格、存档、世界、时钟或速度控制就绪。 |
| `sandbox_save`、`sandbox_active`、`fast_workers`、`instant_build` | 当前世界不符合普通游玩入口条件。 |
| `world_ready` | 世界检查通过。随后应有 `identity_arguments` 或 `identity_environment`。标识缺失、无效、重复或冲突时会记录对应的拒绝原因。 |
| `drive_*`、`channel_*` | 检查宿主实际识别的磁盘类型、目录是否存在、重解析点和占用。仅固定盘上的私有空目录可用。 |
| `channel_ready` | 已写入 `ready`。若控制器看不到，核对两个进程的本地临时目录是否一致。 |
| `stopped_exception` | 桥处理异常，停手核查。不要删除记录或重发未决任务。 |

### 请求和回执

请求是至多 2048 字节的 UTF-8 无 BOM 单层 JSON 对象。只接受规定字段，标识符使用字母、数字、点、下划线和短横线。数值为非负十进制整数，最多 15 位。重复键、布尔代替整数、扩展参数、嵌套和转义均拒绝。

```json
{"op":"hello","session":"1234567890abcdef1234567890abcdef","seq":1}
```

之后每包均使用同一 `session`，并回填上份回执的 `world_id`、`tick` 和 `seq+1`。例如受控样例中的第三包是

```json
{"op":"build","session":"1234567890abcdef1234567890abcdef","seq":3,"world_id":"test-world","tick":100,"cell":8,"building":"Bed","material":"SandStone"}
```

回执始终包含 `ok`、`reason`、`source`、`seq`、`session`、`world_id`、`tick`、`status`。会话状态为 `idle`、`armed` 或 `stopped`。格式、会话、世界、序号或时刻不符不消耗序号。通过这些检查的包即使业务拒绝也消耗序号，以实际回执为准。游戏时刻取模拟秒数乘 5 后向下取整，允许正常跨帧。下单、暂停和恢复要求最近一次成功观测距今不超过 25 个模拟 tick 和 5 秒墙钟。

| op | 附加字段 | 结果与边界 |
| --- | --- | --- |
| `hello` | 首包无世界和时刻 | 只建立会话并返回 `observation`。 |
| `observe` | 可选 `cell` | 当前世界观测。指定格必须已加载且属于当前世界，候选仅针对此格。 |
| `map` | `cursor` 从 0 开始 | 每页扫描最多 1024 个格号，跨已加载世界返回 `cells`。沿 `next_cursor` 直至 null，即使该页为空也照常前进。不同页在各自回执时刻读取。 |
| `observe` 指定线段 | `cell`、`end_cell` | 从左向右核查同排 2 至 6 格普通电线，返回 `wire` 和可用候选。 |
| `connect_wire` | `cell`、`end_cell`、`material` | 仅限上次明确查询的既有线段，按原生工具接通。 |
| `arm` | 无 | 明确申请普通控制，已有人工暂停或接管时拒绝。 |
| `pause`、`resume` | 无 | 仅未暂停时申请一次暂停，仅释放自己持有的一次。 |
| `dig` | `cell`，可选 `purpose=bed` | 只走普通挖掘标记，拒绝基底、不可挖、重复标记或非普通工具状态。指定扩建床铺时在下单前额外复查 `bed_clearance` 所需的地面、通路和占用。 |
| `build` | `cell`、`building`、`material` | 只接受 `Bed`、`GasPermeableMembrane`、`MineralDeoxidizer`。材料为游戏提供的具体材料名。 |
| `takeover` | 无 | 永久交还控制。无需最新回执也能直接在会话目录创建空文件 `takeover`。 |

`hello`、`observe`、`map` 成功时刷新心跳。握手前已经解除的暂停不记为接管，当前暂停仍拒绝申请。握手后 10 秒墙钟无心跳、外部改变暂停、撤去 `ready` 或接管后不可重新申请控制。停止后可继续只读观测，桥不解暂停、不撤销游戏已受理的任务。读档、场景销毁、活动世界切换、时钟倒退或沙盒、即建、快速施工模式出现会使当前会话失效，返回 `world_changed` 或中断。恢复需新进程和新会话。

### 观测和施工回读

- `world_id` 仅识别本次加载，`active_world` 是当前世界的数字编号。版本含游戏变更号和已启用 DLC。复制人只用运行时编号。记录可得的生命、呼吸、床位使用和耗电设备状态。紧急缺氧或失能时禁止施工和恢复，可暂停。
- 逐格报告坐标、世界、元素、气态、质量 kg、温度 K、固体、基底、通行标记和原始可见度。未知区域不补值，迷雾格不因不可见而过滤。`resources_kg` 是本地藻类和候选建材的可用量。食物按游戏口粮统计换算为 kcal。只有存在耗电设备时才汇总 `power_ok`，含义为所有观测到的耗电设备均报告有电。
- `oxygen_g` 默认是复制人所在格平均纯氧质量。指定目标格时，改用该格气体或真空中的氧气质量。连续逐 tick 采样同一格时，按上一时刻的气体覆盖下一段时间，计算 `co2_fraction` 与 `co2_window_ticks`。换格、漏采或遇非气体固液格则重起。目标相邻站位可达性见 `target.reachable`。`passage` 描述目标格是否为固体阻挡。下方气格二氧化碳达到 1 kg 时标为 `lower_co2=high`，同时保留质量。该阈值是便于分组的工程选择。
- 默认最多查看复制人附近 64 个格子并列出 24 个候选，可用目标格查询其他位置。只把最新 `actions` 的 `kind` 转为 `op`，携带所需字段，不转发 `id` 或 `status`。候选为 `planned`。下单前复核当前世界、可见度、相邻站位、占格、DLC、科技、菜单许可、具体材料、本地库存、支撑和游戏放置规则。普通挖掘和新建只调用 `DigTool.PlaceDig` 或 `BuildingDef.TryPlace`，不做即时生成、清障、替换已有砖或沙盒改写。
- 受理回执的 `task_id` 是请求序号，`task.status=accepted`。每次新下单前重新观测。根据 `observation.tasks` 的同一编号读取 `accepted`、`blocked`、`completed` 或 `unknown`。施工用已送达量和本世界可达总量判断缺料，避免重复扣除物料预留。路径和库存均为瞬时信号，运送中的材料仍可能产生短暂误差。完工须见对应定义、方向、材料和位置的成品。挖掘须见标记消失且原格已实际清空。证据丢失会停手。单次会话最多记录 128 个已受理任务。

### 挖掘结束时的回读

本机构建 766861 的 `Diggable.OnSolidChanged` 会先清掉挖格标志。若工作仍在进行，原标记可能到 `OnStopWork` 时才销毁。实机曾出现挖掘进度约 98% 后立即误报标记变更，受控复演覆盖这个时序。

只有原标记仍相同、挖格标志已解除、原格已确实清空时，桥返回 `accepted/await_mark_removal`。AI 根据用户预先授权作出的决定。最多等待原标记滞留 10 个模拟 tick，仍未消失则停手。换标记、撤销但地形未清空或变回待挖状态均不算完成。只有回读到标记已消失且原格已清空才确认完工。受控宿主按 `dig_near`、`dig_finishing`、`completed` 复演，也可用 `dig_replaced`、`dig_cancelled` 检查拒绝。

建造仍按成品核验。本机构建的 `Constructable.FinishConstruction` 先请求建造成品，后删除蓝图。仅看见蓝图消失不能证明成品已注册。

## 已有供氧线的接通和回读

[第 17 票](https://github.com/wozhendeshifwa/ai_queyang/issues/17) 处理相邻六格电线分别建成、各格仍断开的情形。AI 根据用户预先授权作出的决定。普通经营默认不接线。仅在[已核实的本地普通测试会话](local-session.md)使用单独命令。先退出当前操作工具，保持游戏运行，按[经营循环](player.md)准备 `$endpoint`。下面两行按需选一行执行。第一行只读。第二行自行复核后最多提交一次，再只读等待成网和负载。连续调用须留意 10 秒心跳。

```powershell
python -B -X utf8 -m oni_ai.wire @endpoint --cell 126694 --end-cell 126699
python -B -X utf8 -m oni_ai.wire @endpoint --cell 126694 --end-cell 126699 --world 0 --at 130 199 --connect Cuprite --seconds 180
```

示例坐标来自一次性世界，格号等于横坐标加上纵坐标乘地图宽度。本例宽度为 636。执行时核对起点、世界、材料、发电机、电池和一台扩散器的真实电力端口。桥复查原有成品、可见性、可达性、工具状态、研究与施工菜单。拒绝断点、已有连接或支线、异材质、替换、故障和待拆线段。构建 766861 的普通 `UtilityBuildTool` 在 `BaseUtilityBuildTool.BuildPath` 中先双向检查连接，再处理既有成品。桥临时提供路径及材料，调用原生路径检查和该方法，最后恢复工具输入。其他构建拒绝。桥不写电网、不给电、不新建线段。实验桥未编入该适配器。

- `survey` 逐格给出坐标、材质、左右连接、故障、有效电路编号和所接设备。未知电路记为 `null`。`accepted` 仅表示工具调用返回，沿用已有动作、时间预算与编号回执。中断后先核对原回执，失联、接管或结果不确定时停手。
- 仅相邻双方方向匹配且整段在同一有效电路时才确认任务完成。方向正确后至多给网络 25 个模拟 tick 刷新。`connected` 另要求三个设备端口也属于该电路。`powered` 还要求扩散器报告已供电、可工作、正在运行且 `watts_used` 大于零。电池能量见 `joules`。若扩散器因气压或缺料空闲，可能只看到已接通和设备的 `powered` 字段。超时记录未证实原因，不自动重试。
- 复验时运行本页的 `-Test`，再按[经营循环](player.md)运行 `test_player.py @hostArgs -k wire --show`。受控场景用第 24 至 29 格依次模拟断线、成网和耗电。测试与编译均不能证明实际设备运行。

## 独立实验与未验收项

普通入口排除沙盒和即时建造，协议没有任意路径、反射、执行程序、读档或模拟改写命令。独立实验宿主可在自己的独立构建中引用 `mod/core`，通过 `IWorld` 接入另一个适配器。对于已由宿主确认加载、安全且在 Unity 主线程上的场景，可复用 `NativeWorld.Inspect` 和 `Observe` 采集原始数据。普通入口的 `Current` 和 `Ready()` 限制保留。实验能力、隔离证明、载入与后验核验由独立宿主负责。

目前仅验证真实程序集编译、补丁方法静态存在及受控协议。实际暂停时是否持续收包、施工位置和回执时序、游戏内各项读数以及跨世界切换仍要在有隔离证据的一次性环境复核。禁止拿受控样例替代原生验收。
