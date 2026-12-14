# 可复验的经验库

[子票 #6](https://github.com/wozhendeshifwa/ai_queyang/issues/6) · Python 3.12 标准库，在仓库根目录运行。

## 用两个独立殖民地复验

下面的数字只用于演示。第一个殖民地的副本不会提高独立来源数。第二个殖民地也达到预测后可以复用该方案。随后发生的反例会暂停建议，撤回误录后再按剩余记录重算。

```python
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from oni_ai.memory import Memory

query = dict(topic="airflow", context={"passage": "closed", "lower_co2": "low"},
             version="demo-v1", source="offline")
protocol = dict(mode="branch", horizon=60, min_delta=0.1, intervention="airflow_tile")


def measure(memory, trial_id, lineage, after):
    # 示例用合成起点。实际应用应对两条分支各自的真实初始状态计算摘要。
    digest = sha256(lineage.encode()).hexdigest()
    memory.predict(dict(**query, **protocol, trial_id=trial_id, lineage=lineage,
                        metric="co2_fraction", direction="lower", start_hash=digest,
                        reason="换透气砖后床边二氧化碳占比应降低", sources=["guide:airflow"]))
    # 必须在预测成功提交后才开始两次试验。此处用合成观测代替。
    memory.record(trial_id, dict(
        source="offline", version="demo-v1", lineage=lineage,
        control=dict(start_hash=digest, horizon=60, value=0.4, evidence_id=trial_id + "-C"),
        variant=dict(start_hash=digest, horizon=60, value=after, evidence_id=trial_id + "-V"),
    ))
    print(memory.assess(**query, **protocol)["status"])


with TemporaryDirectory() as work:
    db = Path(work) / "evidence.db"
    with Memory(db) as memory:
        measure(memory, "one", "alpha", 0.3)         # candidate
        measure(memory, "copy", "alpha", 0.2)        # candidate
        measure(memory, "two", "beta", 0.25)         # supported
        measure(memory, "misread", "gamma", 0.42)   # suspended
        memory.withdraw("misread", "误选测量格，保留原始记录")
    with Memory(db, read_only=True) as memory:
        assert memory.assess(**query)["status"] == "supported"
        assert memory.assess(**query, through=8)["status"] == "suspended"
        print(memory.history()[-1])
```

## 使用约定

- `Memory(db_path)` 接受字符串或 `Path`。指定专用本地目录中独占的 SQLite 文件，目录须已存在。用 `with` 或 `close()` 关闭。仅需回查时用 `read_only=True`。路径不能经过重定向或使用硬链接。调用者负责保持目录受信、隔离且不被其他进程替换。
- 每轮先调用 `predict(plan)`，只在确认提交成功后启动试验。必填字段见示例，`sources` 和 `intervention` 可省略。课题明确约定对照维持原样。版本应包含实际构建和 DLC 组合。`lineage` 是所有副本共享的原始殖民地代号，独立计数时忽略大小写。同来源中一个起点摘要不能同时登记在两个殖民地下。`context` 是非空条件字典，值限已知字符串、布尔值或有限数。已知的 `passage` 取 `open/closed`，`lower_co2` 取 `low/high`。未知条件不能作为预测依据。
- `record(trial_id, result)` 接收一次完整对照与候选结果，必填 `source/version/lineage` 和两条独立观测 `control/variant`。各自带有小写十六进制 SHA-256 `start_hash`、正整数 `horizon` 与有限数值 `value`，两条观测必须符合冻结的起点和观察期。可以附带 `costs/measurements` 保存成本或其他统计，或重述条件、版本等已冻结字段以供逐项核对。`evidence_id` 若提供，必须成对、不同且全库不重复。撤回不会释放这些编号。
- 操作成功返回这一轮的当前记录。相同编号和相同内容重放不会新增事件。重放 `predict` 可能读回已有结果，控制器须核对未决任务和宿主状态，不能据重放再次开工。冲突、不完整或非法数据抛出 `ValueError`，磁盘与 SQLite 故障会抛出相应异常。提交状态不明时先重开核对 `history()`。输入拒绝后原预测保留。施工未完成、观测缺失或中断时用 `interrupt(trial_id, reason)` 归档，禁止再补写为成功或反例。
- `withdraw(trial_id, reason)` 在误录后追加撤回依据。原记录、判定和原因可查，当前评估排除该轮。如需纠错，使用新编号、事前预测及新观测。中断和撤回不能用来挑选有利样本。
- `history()` 按预测顺序回查 `trial_id/plan/result/outcome/reason/withdrawal/sequence`。结论包括 `pending`、`incomplete`、`support`、`counterexample`。用 `review()` 单查未决、中断和反例，其中已撤回项保留撤回标记。全库事件序号 `sequence` 记录每次写入先后。`history(through=N)` 和 `assess(..., through=N)` 只看截至第 N 个事件的记录，便于重现当时的判断。

## 判断与适用范围

| 课题 | 默认干预方案 | 主指标与最小改善量 |
| --- | --- | --- |
| `airflow` | `airflow_tile` 换透气砖 | `co2_fraction` 在 0 到 1 之间，`lower`，对照减候选至少为 `min_delta` |
| `oxygen` | `oxygen_diffuser` 增加制氧设备 | `oxygen_g` 非负，`higher`，候选减对照至少为 `min_delta` 克 |

`assess(*, topic, context, version, source, mode=None, horizon=None, min_delta=None, intervention=None, through=None)` 要求课题、完整条件、版本和来源精确一致。条件键的顺序无关。实验模式 `sandbox/branch`、观察期、正的最小改善量和干预方案也必须一致才能合计。不同施工方案应用不同的 `intervention` 标识。未指定筛选且匹配多套方案时，返回可选 `protocols`，不合计来源，保守返回 `unknown`。如有匹配反例则优先返回 `suspended`。

返回 `status`、`reason`、独立支持数 `lineages`、参与判断的试验编号 `evidence`、反例编号 `counterexamples` 和方案列表 `protocols`。没有可用观测时为 `unknown`，仅一个殖民地支持时为 `candidate`，至少两个独立殖民地支持且没有反例时为 `supported`。未达到目标的完整观测，包括平局，都会暂停该条件下的方案。支持数表示本地复验门槛，不能据此推断普遍规律。

## 信任与验证范围

`offline` 和 `game` 分开累计。只有受信的隔离宿主能给 `Memory(db_path, game_verifier=verify_pair)` 注入核验函数。新游戏结果必须有两个观测编号，且 `verify_pair(plan, result)` 对照独立采集的原始证据后明确返回 `True`。核验应覆盖事前时序、来源、起点、隔离、两路身份、施工完成、观察期和数值。回调只应读取独立证据，不应在记账事务中执行游戏动作。缺少核验器时拒绝新增游戏结果。只读查询命令没有导入入口。

经验库不能凭空辨认重新命名的伪造来源，也不防范本机程序直接篡改数据库或伪造回调。只接收受信采集器生成的无身份代号和摘要，不接收玩家资料、路径、密钥或任意外部数据库。测试使用临时目录、合成观测和受控校验函数，尚无原生实测结论。

```powershell
python -B -X utf8 -m oni_ai.memory --help
python -B -X utf8 -m oni_ai.memory .\evidence.db --review
python -B -X utf8 -m unittest discover -s tests -p "test_memory*.py"
```

第二条命令要求已存在的经验库。省略 `--review` 可以查看全部历史。
