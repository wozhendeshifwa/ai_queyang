# 成对离线推演与学习前后对照

[实施票 #9](https://github.com/wozhendeshifwa/ai_queyang/issues/9) · 模型 `offline-gas-v2`，Python 3.12 标准库。全部输入为合成统计，命令在本机临时目录使用独立 SQLite 经验库，退出时清理。全程无需游戏、存档、网络或模型服务。结果只适用于离线假设检验。

在仓库根目录用 PowerShell 运行。命令输出 UTF-8 JSON，输入无效时以非零状态退出。

```powershell
python -B -X utf8 -m oni_ai.simulate --topic airflow --mode sandbox --seed 13
python -B -X utf8 -m oni_ai.simulate --topic airflow --lower-co2 high
python -B -X utf8 -m oni_ai.simulate --topic oxygen --mode branch --seed 21
python -B -X utf8 -m oni_ai.simulate --topic oxygen --material-kg 0
python -B -X utf8 -m oni_ai.simulate --topic oxygen --sensor-ticks 8
python -B -X utf8 -m oni_ai.benchmark
python -B -X utf8 -m oni_ai.benchmark --cohort 1
```

## 一次预测与两条路线

`scenario(seed, ...)` 返回可序列化起点。相同非负种子标识同一合成殖民地，更改入口参数并重跑也只算一个来源。独立沙盒和分支预演各自从冻结的 JSON 起点解出两份互不共享的状态，核对 SHA-256、期限、原始谱系、版本和来源。`observe(state)` 返回规划器可用的观测副本，隐藏阻隔系数、实际材料余量与传感器寿命。气体交换、工期和供电仅按下述规则建模。

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from oni_ai.memory import Memory
from oni_ai.simulate import observe, scenario, trial

with TemporaryDirectory() as work:
    db = Path(work) / "offline.db"
    with Memory(db) as memory:
        decision = {"topic": "airflow"}  # 也可以传入规划器给出的 experiment
        for seed in (51, 52):
            pair = trial(scenario(seed), decision, memory)
            print(pair["outcome"], pair["variant"]["costs"])
        obs = observe(scenario(53))
        query = dict(topic="airflow", context=obs["context"], version=obs["version"], source="offline")
        print(memory.assess(**query)["status"])  # supported
    with Memory(db) as memory:
        blocked = scenario(53, conductance=0)
        pair = trial(blocked, decision, memory, trial_id="obstruction")
        assert trial(blocked, decision, memory, trial_id="obstruction") == pair
        print(memory.assess(**query)["status"])  # suspended
```

如需跨进程保留记录，把例子中的 `db` 设为专用实验目录中独占的[经验库](memory.md)。`trial(state, decision, memory, *, trial_id=None)` 先调用 `predict` 提交事前预测，再推进两个分支。默认编号取完整预测的摘要。已归档的预测重放时直接回读结果，包括原耗时。相同编号的新内容、过期条件、游戏来源和撤回记录会被拒绝。中断后仅有未决预测时，允许从同一冻结起点重新计算确定性的离线结果。

| 课题 | 比较指标、阈值与默认模式 | 每秒的简化规则 |
| --- | --- | --- |
| `airflow` | `co2_fraction` 降低至少 0.1，默认 `sandbox` | 床边 CO₂ 占用概率每秒向下方储气区靠拢，交换比例为 0.12 乘 `conductance`。通路已开放或透气砖生效时才交换。下方低浓度取 0 至 0.06，高浓度取 0.9 至 1，由种子生成。将概率逐秒累加，满 1 记一次 CO₂ 读数，保留余量。 |
| `oxygen` | `oxygen_g` 平均升高至少 50 克/格，默认 `branch` | 30 格目标区，每人每秒消耗 100 克。新增扩散器在氧气低于 1800 克/格、有电且藻类足够时，每秒耗藻 550 克、耗电 120 焦耳、供氧 500 克。其他秒停机。 |

- 对照维持现状。可用 `decision.mode` 明确指定任一模式。独立沙盒立即改变一个因素。分支预演从同一快照起步，候选需 100 千克合成建材、5 秒施工及至少 1 秒建成后观测。每秒一个 tick，默认 60，允许 1 至 600。沙盒、分支及不同期限的证据分别累计。
- `control`、`variant` 分别给出 `start_hash`、`horizon`、`value`、`measurements`、`costs`。完整读数可用 CO₂ 出现秒数 `co2_ticks` 或逐秒平均氧气质量之和 `oxygen_sum_g` 除以采样数 `samples` 复算。`elapsed_ns` 用单调时钟量取两路实际推演耗时，不含经验库读写。它随机器负载变化。
- 离线通风预测指定 `aggregation=co2_ticks_per_sample`。经验库先核对两路计数、样本数、期限和读数，再用原始分数比较阈值。比如 60 秒内从 20 次降到 14 次，降幅正好是 0.1。旧版记录仍可回查，版本变化后要重新复验。
- 达标为 `support`，完整但未达标为 `counterexample`，包括持平和退化。建成后因断电而未供氧仍可评估供氧目标。施工未完成或采样不全为 `incomplete`，`failure` 分别为 `construction` 或 `missing`，不用于证明或推翻机制。期限恰为 5 秒时，完工已消耗材料，但缺少建成后的观测，归为缺测。中断记录用中文原因和定长字段的 JSON 摘要保留样本、耗时和成本。

## 冻结世界上的学习对照

`oni_ai.benchmark.benchmark(*, policy=None, worlds=None)` 先冻结训练组和未见组，按种子拒绝重复谱系。默认组有 5 个训练起点及 7 个未见起点。`frozen_worlds(cohort=1)` 可导出另一组互斥种子，保留相同条件设计。也可在运行前提供 `{"train": [...], "unseen": [...]}`，每项为 `{"topic": "airflow", "state": scenario(51)}` 这类对象。报告中的 `split_hash` 标识全部输入。

同一策略分别只读空库和训练库，每次只看到本组的目标施工候选，预算均为一次行动、60 tick、零追加实验。默认策略仅在同条件、同方案跨两个独立殖民地复验通过后采用候选。所有未见组决策先确定，再在第三个库逐组预登记两份选择和判据，测量一次对照与一次候选。即使两套策略都选择等待，也保留实际干预的对照读数以识别错失。未见组的目标是普通施工，两种课题都按分支预演核算工期和资源。未见组结果不回灌。

可注入确定性、无副作用的本地策略 `policy(observation, *, memory, budget)`，返回含 `reason` 的 `wait` 或带原样 `action` 的 `act`。回调应只用传入观测、只读经验与事先冻结的知识。集成规划器后可运行以下对照。

```python
from oni_ai.benchmark import benchmark, frozen_worlds
from oni_ai.planner import decide

report = benchmark(policy=decide, worlds=frozen_worlds())
print(report["totals"])
```

- `training` 按起点给出课题、实验类型、试验编号、结果、失败类型、候选额外消耗与成对耗时。通风训练在独立沙盒中完成，供氧训练用分支预演。这些开销与未见组分列。
- `unseen` 列出每个世界的双路推演读数、两套选择、理由、适用证据、资源和误差。`comparison` 按学习策略相对空库的有利方向计算，达到阈值为 `gain`，反向达到阈值为 `loss`，其余为 `no_gain`。相同选择的增益为零。资源单独列出，避免混合克数、时间和行动次数。
- 二元决策误差 `error` 统计选择未达阈值的候选或错过达标候选，各记 1，其他记 0。它只衡量干预选择，不代表模型的概率校准。未完成单列，增益和误差均为 `null`。`totals` 按课题报告可比较的组数 `measured`、各类结果、错误数与累计开销。成本取所选路线，等待不扣行动，候选每次尝试记 1 次行动，包含失败和缺测中的实际开销。
- 默认组使用只采用复验建议的策略时，7 个未见世界中有 2 个增益、3 个无增益、2 个未完成。若注入的规划器在没有实验预算时已能按局势直接施工，两组可能全部做出相同选择。应结合 `reason` 和实际消耗解释零提升。
- 固定公开组仅用于回归。种子影响局部气体和传感器相位，相同供氧输入可能产生相同氧气轨迹。新组号也不能证明独立的游戏内泛化。该对照只检验单步条件经验，不覆盖完整选题、长期生存或安全隔离，更不能凭离线结论获得游戏权限。

```powershell
python -B -X utf8 -m unittest discover -s tests -p "test_simulate*.py"
python -B -X utf8 -m unittest discover -s tests -p "test_benchmark*.py"
```
