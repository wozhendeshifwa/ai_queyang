# 自主选题和普通游玩建议

[第 8 票](https://github.com/wozhendeshifwa/ai_queyang/issues/8) · Python 3.12 标准库。在仓库根目录运行。以下示例使用合成观测，不启动游戏，不下单，不写经验库。

## 离线复现

```powershell
python -B -X utf8 -m oni_ai.planner --help
python -B -X utf8 -m oni_ai.planner --demo airflow
python -B -X utf8 -m oni_ai.planner --demo oxygen
python -B -X utf8 -m oni_ai.planner --demo mixed --ticks 119
python -B -X utf8 -m oni_ai.planner --demo bed
python -B -X utf8 -m oni_ai.planner --demo bed --proposal '{"tick":11,"version":"demo-v1","world_id":"demo","action_id":"bed-16"}'
python -B -X utf8 -m oni_ai.planner --demo takeover
```

前两个场景分别建议独立沙盒和分支预演。混合场景缺少跑完两路的时间，选择等待。缺床时先选第 8 格，合法提案可偏好第 16 格。把提案中的 `tick` 改成 10 后回到第 8 格。接管时停手。可选 `--database` 指向已有的本地[经验库](memory.md)，默认使用空的内存库。

## 资料检索

```powershell
python -B -X utf8 -m oni_ai.planner --lookup 透气砖
python -B -X utf8 -m oni_ai.planner --lookup oxygen --refresh
```

第二条命令显式联网。本次进程只向公开 Wiki 的两个固定页面发送 HTTPS GET，无论场景或查询词如何都请求同一组路径。使用标准证书验证，禁止跟随重定向，连接和套接字操作超时 8 秒，每页最多 512 KiB。只在标题、修订号和原机制描述可识别时更新内存中的引用。页面改写、超时或离线时标记 `updated=false`，保留上一次可读引用。重启后用内置的简要机制说明。修订号不说明游戏版本，适用构建和 DLC 仍为 `unknown`。

| 可核查资料 | 用来生成的问题 |
| --- | --- |
| [透气砖，修订 71808](https://oxygennotincluded.wiki.gg/wiki/Airflow_Tile?oldid=71808) | 允许气体通过，在当前条件下换砖能否降低目标格二氧化碳占比？ |
| [氧气扩散器，修订 73281](https://oxygennotincluded.wiki.gg/wiki/Oxygen_Diffuser?oldid=73281) | 供电、供料足够时每秒耗藻 550 g、产氧 500 g。本局能否使目标区域的平均氧气增加？ |

2026-12-14 实际执行上述更新，两个页面分别返回 71808、73281。机制是否在本局产生所预测的收益仍需实测。

可用 `--local .\note.txt --local-version demo-v1` 为任一命令增加本地资料。文件应在受信任的本地目录中，UTF-8 的 txt、srt 或 vtt，单个最多 512 KiB。比如文件含“反对氧气扩散器”，`--demo mixed` 会优先提议沙盒核对供氧机制。省略版本时记为未知。资料保留内容 SHA-256、匹配行号和版本，不回显原文与路径。用 `--lookup` 可检查异议及不适用版本。检索按中英文别名和同一行的态度词粗筛，不能理解所有条件或否定句。原文不参与指令解析，资料数量不增加独立复验数。

## 接入

```python
from oni_ai.knowledge import Knowledge
from oni_ai.memory import Memory
from oni_ai.planner import decide

library = Knowledge()
print(library.search("供氧", version="demo-v1"))
obs = dict(world_id="w", lineage="colony-1", source="offline", version="demo-v1",
           tick=11, cycle=1, paused=False, emergency=False, takeover=False,
           metrics=dict(oxygen_g=650, co2_fraction=0.5, algae_kg=95, power_ok=True,
                        dupes=3, beds=3, food_kcal=6000),
           context=dict(passage="closed", lower_co2="low"), actions=[])
budget = dict(experiments_left=1, ticks_left=120, actions_left=1)
with Memory(":memory:") as memory:
    print(decide(obs, memory=memory, budget=budget, knowledge=library))
```

`decide(observation, *, memory, budget, knowledge=None, proposal=None, through=None)` 只读。默认离线资料可用 `Knowledge(include_public=False)` 禁用。调用方可显式 `add_local(path, version=...)` 或 `refresh("airflow")`。决策过程不联网。`through` 为经验库事件序号上限，用于复现当时的判断。

- 接管、失联（`connected=false`）、过期（`stale=true`）、身份不明或施工状态不明返回 `stop`。紧急标记或复制人平均氧气低于 100 g/格返回 `pause`。定点扫描保留 `target`，单格的气体数据不代表全殖民地呼吸状况。待核查、缺观测、预算不足或无值得尝试的问题返回 `wait`。暂停归属与恢复由控制器确认。
- `act` 仅返回原始 `planned` 候选之一。按气体需要处理制氧和通风，其余考虑缺床或明确列入 `dig_targets` 的格号。接受 `Bed`、`MineralDeoxidizer`、`GasPermeableMembrane` 和普通挖掘。单次只建议一项。已有任务受理时等待回读，已完成或受阻的同格不重复提交。普通动作不能获得实验权限。调用方仍须按[游戏桥协议](game-bridge.md)重新检查合法性和时序。
- 可选 `proposal` 是最多 2048 字节的 JSON 字符串，严格限于示例中的字段。观测含 `session` 时还要求同一会话。只调整同类可行候选的顺序，无法设置坐标、操作、预算或实验参数。拒绝重复键、未知字段和错误类型，失效时沿用本地规划。不调用模型服务。
- `experiment` 提供指标、方向、最小改善、观察期、完整条件、引用、收益、代价与停止条件。由宿主先核实隔离与实际成本，再补全来源、版本、谱系、同起点哈希及试验编号，调用 `Memory.predict`。预算扣减、执行、完工回读和结果归档都由调用方完成。建议不代表隔离或可运行的证明。

## 取舍依据

以下是工程选择，数值并非游戏规则或已证实结论。

- 实验要求已知且完整的条件，至少有 `passage=open/closed` 和 `lower_co2=low/high`。条件未知仍可按独立观测建议床铺、挖掘或供氧。默认离线有两种模式，`game` 默认无实验环境，可通过 `budget["modes"]` 声明可供建议的模式列表。受控桥 `controlled` 不使用游戏经验，也不进行实验。
- 比较两组各 60 模拟秒。规划预算的 `ticks_left` 按模拟秒计，至少 120，桥时钟另行换算。通道封闭且二氧化碳占比达到 0.2 时，优先在独立沙盒单独换透气砖，期望相对维持原样降低至少 0.1。常规换砖还要求下方二氧化碳为低。制氧以 1000 g/格为目标，缺口至少 50 g/格才值得验证。需供电与至少 33 kg 藻类，可再用 `max_algae_kg` 限制消耗。优先从同一起点分支预演以保留地形、供料和排程。模式不可用时考虑另一个可用环境。
- 通风紧迫度取二氧化碳占比，制氧取相对目标的氧气缺口。资料冲突优先检查单一机制，研究优先级增加 0.2，暂停对应普通建议。其他版本的资料不参与选择。无可用引用时跳过该课题。
- 同一来源类型、版本、条件、干预、模式、观察期和改善阈值下，按独立复验支持数给紧迫度加权。采用均匀先验，权重为 `(n + 1) / (n + 2)`，独立支持不足两个时保持 `n = 0`。已经支持的课题优先考虑对应普通操作，单一殖民地的副本不重复复验。切换实验模式也不能重复同一殖民地的相同干预，待决或中断的同源试验须先核查。只要同条件方案出现有效反例，两种环境都暂停该建议，撤回后重算。相反方向的证据保留编号，不跨实验模式合计正向支持。
- 例如同一未见局面有两种合法施工，二氧化碳占比 0.5，氧气 600 g/格。无实验额度且没有证据时，通风 0.25 高于制氧 0.20。独立复验两次支持制氧后，制氧变为 0.30，选择制氧。出现反例则恢复通风。该例仅说明选择可变，不声称改善了实际局面。

```powershell
python -B -X utf8 -m unittest discover -s tests -p "test_planner*.py"
python -B -X utf8 -m unittest discover -s tests -p "test_knowledge*.py"
```
